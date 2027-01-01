# -*- coding: utf-8 -*-
"""harness.session —— 会话对象：常驻 app-server 的进程生命周期、输入账本与自动泵、事件层，以及会话级的容量判定与上下文窗口口径。"""
import contextlib
import json
import os
import re
import threading
import time
import logging
from collections import deque
log = logging.getLogger(__name__)
from .bridges import (TOKEN_RULES, LANGUAGE_RULES, RENEW_NOTE_PREFIX, _bridge_fp,
                      ai_browser_bridge_text, ask_bridge_text, bash_desc_bridge_text,
                      confirm_bridge_text)
from .consts import _sessions, _sessions_lock
from ..eventlog.log import SessionEventLog
from ..eventlog.types import new_turn_id
from .meta import _meta, _meta_load, _meta_lock, _meta_save
from .models import available_models
from .transcript import (INTERRUPTED_TEXT, TURN_ERROR_BRIEF, _sysnote_of,
                        _trace_append, renew_turn_text, re_title)
from .zcode_translate import ZcodeTranslator, bare_model as _bare_model, sel_ref as _sel_ref
from .zcode_translate import CH_STREAM as ZC_STREAM, CH_EMIT as ZC_EMIT, \
    CH_ACT as ZC_ACT, CH_SUB as ZC_SUB
from .zcode_store import CLAUDE, ZCODE, engine_of
from src.core import capability as _capability


# harness_ask 目录里属于本模块的启动文件：<会话号前 16 位>_launch.json（--settings 覆盖
# 文件），以及写了一半的 .tmp。_agents.json 是已退役的角色定义
# 文件，不再产生——清扫规则留着，把上次运行遗留的清掉。同目录里 askmcp 的
# <会话号前 16 位>.json 不在其中
_LAUNCH_FILE_RE = re.compile(r"^[0-9a-f]{16}_(launch|agents)\.json(\.\d+\.\d+\.tmp)?$")
_PROC_BOOT = time.time()     # 本进程起跑时刻（模块导入即取）：比它早的文件不是本进程写的

# 发消息被基座以「已有回合在跑」拒绝时最多重试几次、每次等多久：回合终态事件到达后，
# 基座那头的活动锁要再过一下才释放，排队泵紧接着发出的那一条会撞上
_SEND_TRIES = 20
_SEND_WAIT_S = 0.15
_COMMAND_WAIT_S = 30.0         # 斜杠命令那一回合等终态的上限（回退是毫秒级，留足余量）
_NOLOCK = contextlib.nullcontext()   # 只借个别方法的会话替身没有命令锁时用（见 zcode_command）
# 请基座停掉回合之后，等它把「已取消」推回来最多等多久；等不到就收掉进程
_STOP_WAIT_S = 10.0
# 模型经基座原生提问时等用户作答的上限。与 ask_user 工具的等待上限同值（那是另一个
# 进程里的常量，改一处要同步另一处）：超过就回绝、让模型自己往下走，不把整轮挂死
_ASK_WAIT_S = 15 * 60
_ASK_POLL_S = 1.0
# 基座原生提问（内置 AskUserQuestion）的请求号前缀；MCP 工具那边的提问不带它
_ZCODE_ASK = "zq-"
# 提问卡连第一问的短标签都没有时的标题
_ASK_FALLBACK_TITLE = "模型需要你拍板"
# 原生提问没答就收场时给基座的说法，键是它为什么收场。基座把 reason 原样交给模型，所以要
# 如实：用户叫停不能说成「没人答、你自行继续」——那等于替用户把没确认的事放行了。cancel 与
# decline 在基座那头同样落成「工具被拒」，区别只在语义，取准确的那个
_UNANSWERED_NEXT = "不要替用户做选择，等用户的下一条指令。"
_ZCODE_UNANSWERED = {
    "stopped": ("cancel", "用户中止了本轮操作，这个问题没有作答。" + _UNANSWERED_NEXT),
    "failed": ("cancel", "本轮操作出错收场，这个问题没有作答。" + _UNANSWERED_NEXT),
    "closed": ("cancel", "这一轮交互已经结束，这个问题没有作答。" + _UNANSWERED_NEXT),
    "replaced": ("decline", "这个问题已经被新的提问取代，没有作答；以新的提问为准。"),
}
# 建会话时叫基座别自动起标题：那要多发一次模型请求，而侧栏标题用的是会话档案里的用户首句
# （用户拍板「不需要基座改标题」）。只在建会话的参数里带——续会话的参数表是严格的，多这一个键
# 整条请求被拒，并进两处共用的那一底参数续会话就起不来
_ZCODE_NO_TITLE = {"titleGenerationEnabled": False}
# 插话与停止单个后台工作都走基座的命令面（v4/command）：信封里自报的客户端名，基座记在命令的 intent 里
_CMD_CLIENT = "frontend-console"
_CMD_TIMEOUT_S = 20.0
# 收场的提问最多留这么多条原因：同一时刻在等的最多两三条（被换掉的那条还没醒）
_ASK_RETIRED_KEEP = 32
# 消息在交给基座的路上时，停止最多等它多久落地（发送被拒后的重试上限是 20 × 0.15 秒，
# 留了余量）；等不到就收进程
_SEND_SETTLE_S = 5.0


def _zcode_is_activity(method, params, session_id):
    """基座的一条通知算不算这个会话的活动——活跃时刻（闲置回收的判据、会话列表的
    活跃时间）只认算的。基座进程只要活着就一直发进程级的采样与遥测（资源采样每 60 秒
    一帧），拿它们刷新的话闲置 15 分钟的阈值永远到不了、闲置会话一律显示「刚刚」。
    按方法给名单，名单之外的一律不算：以后基座新加的遥测漏不进来；回合、工具、文本流、
    子代理这些真实活动都走会话事件流，不会漏出去。"""
    if method == "session/event":
        return True                # 子会话的事件也在里面：子代理是本会话派出的
    if method != "state.updated" or not isinstance(params, dict) or not params.get("reason"):
        return False               # 回合起止这类状态变化才带 reason；整块同步的不算
    sid = params.get("sessionId")
    return not sid or sid == session_id


def _start_error_spelled_out(e):
    """会话起不来的那个异常自己把原因说清楚了没有。启动路径上写给用户看的那几类——找不到
    基座或 node、不是 fork 构建、方案配置备不齐（都是 RuntimeError / ValueError）、协议调用
    失败——消息本身就是原因，日志里有一行就够；别的（KeyError、OSError 这类）多半是本工程
    的毛病，连栈一起记才查得下去。"""
    from .zcode_proto import ZcodeProtoError
    return isinstance(e, (RuntimeError, ValueError, ZcodeProtoError))


def _ask_title(params, questions):
    """提问卡的标题。原生提问的反向请求里没有 title，自建 ask_user 的那个 title 参数在这条
    路上也没了；取第一问的短标签（header）当标题，多题时标出题数。连 header 都没有才退回
    一句泛称。"""
    title = str((params or {}).get("title") or "").strip()
    if title:
        return title
    first = questions[0] if questions else {}
    head = str((first or {}).get("header") or "").strip()
    if not head:
        return _ASK_FALLBACK_TITLE
    return head[:40] if len(questions) == 1 else "%s 等 %d 题" % (head[:40], len(questions))


def _resume_means_gone(err):
    """续会话被拒，是不是在说「这条会话续不上了」。有两种说法：
      · 会话库被清过：回 -32004，或文案带 not found；
      · -32603 project.session-lineage-invalid：基座认不出这条会话所属的血统。
    后一种在基座里有两个来处——库里没有这条会话（建了会话还没发过消息就被收掉的：建会话时
    基座只发会话号、不落会话行，第一条消息到了才落），或者会话在库里、但归属的工作目录对不上。
    这里按同一种办（另开一条、旧号记进血统链）：前一种没有上下文可丢；后一种会丢掉还在库里
    的上下文，可本工程到不了它——会话的工作目录只在建对象时定一次，之后不改，恢复出来的
    会话带着它原来的目录。哪天工作目录可以改，这一支要先核实库里确实没有这个会话号再回退。
    别的错误码不算：基座一时出错时会话其实还在。"""
    code = getattr(err, "code", None)
    msg = str(getattr(err, "message", "") or "").lower()
    return code == -32004 or "not found" in msg or \
        (code == -32603 and "session-lineage-invalid" in msg)


def _brief_of(e):
    """给用户看的一句原因：异常的原话压成一行、截短。"""
    return re.sub(r"\s+", " ", str(e) or type(e).__name__).strip()[:160]


class MigrateError(Exception):
    """旧会话的历史带不成基座（迁移前的备份没写成、基座不肯收）。没有历史可带不算——那是
    与另开新会话没有区别，走不带历史的办法起，不经过这里。"""


def _message_text(text, image_paths, file_paths):
    """发给基座的消息全文：正文 + 附件附录。基座的发送入口只收一段文本，图片与文件
    一样以路径给出，模型用读文件的工具去看。"""
    full_text = text or ""
    att = [str(p) for p in (list(image_paths or []) + list(file_paths or [])) if p]
    if att:
        full_text = (full_text + "\n\n" if full_text else "") + \
            "[附件，可用 Read 工具读取]\n" + "\n".join(att)
    return full_text


def sweep_launch_files():
    """清掉不再有活会话的启动文件（--settings 覆盖文件、旧版遗留的角色定义文件、写了一半
    的 .tmp）。返回删掉的个数。

    这个文件正常随 start 覆写、kill 时删（_launch_files_cleanup）；进程被强杀 /
    崩溃 / 关机时就留在数据目录里——覆盖文件里有这一家的密钥（直连形态）或入口
    令牌，会话删了也没人来删。每次 worker 起跑扫一遍（lifecycle._gc_loop 起线程时
    调）：只删**本进程起跑之前**就在的文件——那时的进程全没了，不可能还有谁在用；
    本进程写的一个不动，也就不必跟会话启动赛跑。"""
    from src import app_state as _st
    d = os.path.join(_st.STATE_DIR, "harness_ask")
    try:
        names = os.listdir(d)
    except OSError:
        return 0
    n = 0
    for name in names:
        if not _LAUNCH_FILE_RE.match(name):
            continue
        p = os.path.join(d, name)
        try:
            if not os.path.isfile(p) or os.path.getmtime(p) >= _PROC_BOOT:
                continue
            os.remove(p)
            n += 1
        except OSError:
            pass
    return n


def _stable_json(obj):
    """方案记录怎么比、怎么进指纹：键序固定、认不了的类型按字符串写。启动指纹与「方案记录变没变」
    的比对都用它，两处才是同一个口径。"""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)


def _profile_for_conn(conn, cached=True):
    """一个会话该用哪一家方案。conn 是会话选的方案名：没选过（空）或选的正是默认那一家
    = 默认方案，它的 env 以全局 settings.json 现值为准（用户手改过 settings 还没存方案时，
    默认方案的会话跟着现值走——与旧行为一致）；别的方案用自己的快照。找不到返回 None
    （conn 指着一个已被删除的方案）。cached 只给界面轮询用；起进程前现读。
    只认 conn、不要会话对象：界面问一个不在内存的会话时，按档案里记的 conn 算，
    不必把档案加载成会话对象。"""
    from . import launch_cfg as _lc
    name = conn or ""
    if name and not _lc.is_default_conn(name, cached):
        return _lc.find_profile(name, cached)
    prof = _lc.find_profile(_lc.active_name(cached), cached)
    if prof is None:
        return prof
    live = _read_live_env()
    if live:
        prof = dict(prof, settings=dict(prof.get("settings") or {}, env=live))
    return prof


class _NoStateScope(object):
    """子代理状态的启动保护没建起来时的替身：什么都不锁，只带一句原因。"""
    locked = False

    def __init__(self, error):
        self.error = error

    def release(self):
        pass


@contextlib.contextmanager
def _null_state_scope(error):
    yield _NoStateScope(error)


# 后台预起的线程里为 True（warmup 那一趟）：start 据此让启动保护给前台让路。记在线程上而不是走参数——
# 这一层只为后台预起存在，revive_if_dead 的调用方与测试替身都不必知道它
_warmup_thread = threading.local()


def _in_warmup_thread():
    return getattr(_warmup_thread, "on", False)


def _nonneg_int(v):
    """档案里读出来的整数：坏值当 0——档案里一项写坏了不该让整条会话打不开。"""
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


class HarnessSession:
    """一个 harness 会话（kind='harness'）。

    元数据（sid/title/model/cwd/session_id）持久化；进程是易耗品——
    闲置被回收、切回自动复活（续同一个会话）。port_id 稳定 =
    harness:<sid8>，前端 tab 与后端会话一一对应。
    """

    kind = "harness"

    def __init__(self, sid, cwd=None, model=None, session_id=None, title="", name=None,
                 permission=None, think=None, lineage=None, conn=None,
                 engine=None, migrated_at=0, migrated_dropped=0, migrated_cut=0):
        self.sid = sid
        self.port_id = "harness:" + sid[:8]
        self.cwd = cwd or os.path.expanduser("~")
        self.model = model or None
        # 多方案并存：会话选的模型属于哪个方案。模型名是各家私有的（同名模型也可能
        # 两家都有），光记模型名定不了端点。空 = 默认方案（写在那份全局 settings.json
        # 里的那一家）——升级前的会话与没选过模型的新会话都是这样，零迁移
        self.conn = (str(conn or "").strip() or None)
        self.session_id = session_id or None    # 基座那头的会话号（续会话用）
        # 来源（engine）：记过就以记的为准，没记过按会话号现认（见 engine 属性）
        self._engine = engine or None
        # 旧会话的历史带给基座的时刻（毫秒）；0 = 没迁过（本来就是基座会话的也是 0）
        self.migrated_at = int(migrated_at or 0)
        # 迁移时按名额丢了几轮、保留下来的第一条在哪一刻（毫秒）：被丢的轮次界面还从旧转写回放，
        # 以这个时刻为界（transcript_lines）。没丢都是 0
        self.migrated_dropped = _nonneg_int(migrated_dropped)
        self.migrated_cut = _nonneg_int(migrated_cut)
        # 血统链（用户铁律「续命/重开可以，历史回放不能丢」）：超窗续命等场景换过的
        # 新会话 session_id 依序记录，transcript_for 按链把新旧会话串起来渲染
        # ——用户视角回放永远完整。
        self.lineage = list(lineage) if lineage else []
        self.title = title or ""
        self.name = name or None    # 会话名（随元数据保存；基座没有按名寻址的对应物，不下发）
        # 权限模式（auto=现状自动执行；confirm=写操作前 ask_user 确认）与思考等级
        # （None=不指定，用方案的默认档；给了就是基座的档位名，全集见 zcode_launch_cfg.THOUGHT_LEVELS，
        # 模型没有那一档时落到哪由起进程时按模型算）。都随会话持久化，新会话 connect 时指定。
        # 这里只收全集里的名字：档案、接口都从这里进，活会话里当场切得的档位，新开、
        # 重启、找回之后也要原样留着
        self.permission = permission if permission in ("auto", "confirm") else "auto"
        from .zcode_launch_cfg import THOUGHT_LEVELS
        self.think = think if think in THOUGHT_LEVELS else None
        self.created = int(time.time() * 1000)
        self.last_active = self.created
        self._init_runtime_state()

    def _init_runtime_state(self):
        """运行时状态（进程相关，不持久化）：新建对象与按档案重建都从这里起步。"""
        self._proc = None
        # 常驻 app-server 的协议客户端与它的事件翻译器。client 自带读线程，会话的事件
        # 经 _on_zcode_event 进来；两者同进同退，当代进程认 _zc
        self._zc = None
        self._ztr = None
        # app-server 报了「上一回合已收、可以发下一条」。回合终态事件到达时它那头的
        # 活动锁还没释放，紧接着发会被拒——发送前等这个
        self._zcode_idle = True
        # 发送路径为本回合声明的来源：回合起跑事件可能抢在发送的应答之前到，
        # 那一刻开回合要用的就是它，而不是按事件猜的（_zcode_turn_begin 取用）
        self._pending_origin = None
        # 发送落地时回合的单槽被后台回合占着，这条消息的气泡先留在这里，等它自己的起跑到了
        # 再画（_zcode_turn_begin 取用）
        self._pending_input = None
        # 消息还在交给基座的路上（置忙之后、回合开起来之前）：这一段里点的停止不许
        # 当作「没有回合可停」放过去——见 _stop_async
        self._sending = False
        # 最近一次复活起不来的原因，起得来就清（revive_if_dead 写）。_revive_told 是已经
        # 在会话流里说过的那一个：同一个原因不重复说（排队泵隔几秒就会再试一次）
        self.revive_error = None
        self._revive_told = None
        # 已经在会话流里说过的那一个「历史带不成」的原因：带不成是定局的话每次起进程都会再听见
        # 同一个原因，只说一次（_migrate_give_up 写；迁成了清）
        self._migrate_told = None
        # 当前 CLI 进程代锚点（ms，Popen 落笔）——子代理投影的静默判死用它做代次
        # 判别：本代派发的代理生死随本进程，进程活即活（守望/长静默工具型转写可
        # 静默小时级）；前代派发（跨代残影）不豁免
        self._proc_started_ms = 0
        # stderr 取证环形缓冲——_on_zcode_stderr 逐行写入（良性过滤之前，全量留痕），
        # 进程死亡取证（_proc_exit 的退出日志）快照末尾
        self._stderr_tail = deque(maxlen=64)
        # kill/revive 原子段锁（RLock——热更路径 kill_proc→revive_if_dead 重入同锁）。
        # 规则：任何「查 alive → start()」序列必须持本锁，防并发复活双 Popen
        # （threaded=True 下双 /send 同穿 alive=False 检查窗）
        self._start_lock = threading.RLock()
        # 后台预起的在途标记（见 warmup）。自己的锁：预起要持 _start_lock 好几秒，标记的读写
        # 不能排在它后面——那是打开会话的请求在等，等就等于卡住打开
        self._warm_lock = threading.Lock()
        self._warming = False
        # 上一次起进程失败那一刻的配置样子：后台预起失败之后不再自动重试，直到它变了
        # （warmup / _warm_gate）；用户发消息那一路起得来就清（revive_if_dead）
        self._warm_failed = None
        # 发下一条消息之前，基座的事件不进会话流（见 zcode_command）：回退命令自己算一个回合，
        # 那一回合的帧画到界面上就是一条「已回退」的回复
        self._mute_until_send = False
        # 正在等结果的斜杠命令：终态到了没有（Event）与那一帧的载荷（zcode_command）
        self._command_done = None
        self._command_result = None
        # 命令锁（RLock，路由那头持着它包住整次回退，这里再拿一次）：回退的忙闲检查与发命令
        # 之间不许插进另一个回退。拿它时不再拿 _start_lock，所以不进下面那条锁序
        self._command_lock = threading.RLock()
        # busy/busy_since 与泵事务锁（RLock——_run 重入 send_message 的 CAS 段、
        # _turn_end 重入 _queue_pump 都靠重入）。全局锁序（防死锁单向序）：
        # _sessions_lock > _start_lock > _busy_lock > _meta_lock > _inbox_lock；
        # _inbox_lock 是纯叶——锁内只允许纯内存操作，禁 emit/sync_meta/任何 IO
        self._busy_lock = threading.RLock()
        self._inbox_lock = threading.Lock()
        self.alive = False
        self.busy = False
        self.busy_since = None   # 本轮处理计时起点 ms（busy 时有效，供前端恢复计时）
        self.bridge_fp = None    # 注入时的引导词指纹（send 前热更检测，见 start()）
        # 本进程启动时注入的**网关配置指纹**（BASE_URL/TOKEN/模型映射/窗口键）。
        # env 是启动时快照——切 API 方案后活进程仍揣旧 token 打新网关（401/405）、
        # 拿旧模型名（glm-* vs DeepSeek-*）打新网关（400 model not found）。
        # send 前比对，变了就 kill+resume 换新配置。随元数据落盘：进程被回收重建后
        # 仍能判出「这个进程启动时是哪套配置」
        self._env_fp = None
        # 会话模型的来源——"user"（用户 /model 手选）/ "scheme"（自动对齐方案）/
        # None（升级前旧会话）。同方案内改窗口等配置时不强切手选模型；
        # 跨方案仍强切（否则新网关 400 不可用）。
        self.model_origin = None
        # 本会话见过的最大网关实报窗口——判坏数据用，切方案不清
        # （大窗会话切小窗后 450K 不是坏数据，是真装得下过）
        self._win_hwm = 0
        # _session_ctx_used 的取值来源（"jsonl"/"lastResult"/"none"），
        # /ctx 回传给前端区分「合法超窗」与「累计口径坏数据」
        self._ctx_used_source = "none"
        self.renewed_at = 0      # 最近一次超窗续命的事件位点（HikLink 等待基准用）
        # CLI 实报模型名（assistant 事件 message.model）。窗口判定以它为准
        # ——settings 默认名（如 glm-5.3-flash[1M]）与实跑名（glm-5.3）会错位
        self.live_model = None
        # 交互式提问：MCP 工具调用发起的待答问题
        #   {req_id, title, questions, answer, done, ts}
        self.ask = None
        self.ask_lock = threading.Lock()
        # 没答就收场的提问：{请求号: 为什么收场}（_ask_retire），等答的那一头据此回话
        self._ask_retired = {}
        # 事件溯源：events/_seq/clients 三件套都在 SessionEventLog（信封注入/
        # 锁内 seq/epoch 断点续传/协议截断/投影归约，见 src/eventlog/）。
        # 旧属性 _seq 保留为只读属性（to_meta/续命位点读）。
        self.log = SessionEventLog(self.sid)
        self._turn_id = None       # 当前回合 id（turn_* 事件与信封 turn 字段用）
        # durable 输入账本：busy 期排队输入的服务端真源。条目带世代 gen——
        # /rewind 换代即作废旧代条目（回退后的世界线里它们失去意义）。
        # 随 meta 落盘跨重启/回收。
        self._inbox = []
        self._gen = 0
        self._pump_timer = None    # 回合终结自动泵的延迟器（防重入）
        self._closed = False       # 会话已删除——泵链/复活闸
        self._pumpFailN = 0        # 泵连续失败计数（退避闸）
        # 多方案并存：本进程启动时用的配置（_launch_plan 的结果；None = 没有方案，
        # 进程读全局 settings.json）。send 前重算一遍与它比，变了就换新进程
        self._launch = None
        # 建会话运行时那一段的子代理状态账（zcode_launch_cfg.subagent_state_scope 的对象）：
        # 基座给这条会话建好了运行时时要靠它放锁。只在 start 与运行时被卸载后的重新续会话里非空
        self._zcode_scope = None
        # 基座是不是卸了这一条会话的运行时（卸了、正在停、出错）：进程还活着，但在飞的子代理同样
        # 全没了。子代理状态的判定链把它当「进程不在」办——没有这一项，目录拿不到的那一拍会把
        # 已经死了的子代理画成在跑。见 _zcode_lifecycle
        self._zcode_runtime_gone = False
        # 这一袋运行时建起来的时刻：卸过再续上等于换了一代，旧运行时里在飞的子代理必死。判定链
        # 把它当进程代锚点用（与进程启动时刻取晚的），续上之后没有新事实的旧条目翻不回在跑
        self._zcode_runtime_started_ms = 0
        # 攒着待说进会话流的提示。启动那一段在启动锁里，而往会话流发帧不与启动锁交叉
        # （锁序），所以先记着，由锁外的入口说：建会话、切回会话、发消息、切模型
        self._pending_notes = []
        self._notes_lock = threading.Lock()
        # 本进程的 --settings 启动覆盖文件（多方案并存：端点、密钥、档位与窗口都写在
        # 里面）。start 时写、kill 与进程自然退出时删，见 _launch_files_cleanup
        self._launch_file_path = None
        # 后台子代理在飞登记表。回合不因它挂着——主回合出结果照常收口，后台子代理跑完由基座
        # 自己开结果回合（用户令「改成和zcode原版一样，不锁死大回合」）；表只给闲置回收、切模型、
        # 超窗续命这几条路认「后台还有活在跑」（bg_busy），别把会话当闲置杀掉。
        # 登记项同时存 aid 与 task_id，收口的通知缺 tid 时按 aid 摘——只摘一条会让续派链留下另一条，
        # 表就永远不空，闲置回收永远不收这个会话。
        self._bg_tasks = {}      # tid → {"t0","desc","aid","task_id","exec_id"}
        # 本进程登记过的真子代理 tid 集——后台 Bash 的 task_notification 也走
        # 同一分支，靠它区分，防止把 Bash 工具行当子代理收口（会误标工具行终态）。
        self._sub_tids = set()
        # 后台 Bash（run_in_background）在飞登记表（用户拍板「后台任务执行时，
        # 我得知道有几个后台在执行、运行多久了」）。CLI 对后台 Bash 也发
        # task_started/task_notification，但 subagent_type 为空——与真子代理靠
        # 这一个字段天然分开，所以被 _emit_task_mirror 刻意排除。这里只**另外**登记一份
        # 给前端看，不碰 _bg_tasks/_sub_tids 那套子代理的登记。desc 从 tool_use 输入补
        # （实测 task_started 帧不带 description，tool_use 里有）。
        self._bg_shells = {}      # tid → {"t0","desc","cmd","task_id"}
        self._bg_tool_desc = {}   # tool_use_id → {"desc","cmd"}（tool_use 到达时记）
        self._bg_mon_started = False
        self.last_result = None
        # 此刻上下文有多大 = 最近一次**主链请求**的输入侧（_track_ctx_usage 随流记）。
        # 读不了转写时给 _session_ctx_used 兜底、给会话卡的便宜读数用——单次请求
        # 口径，与 jsonl 同源。不取 last_result.usage：那是整回合各次请求的累加值
        self.ctx_used_live = 0
        # 上下文最近一次被整体换过（CLI 自动压缩开始、超窗续命换代）的时刻，毫秒；0 = 这个进程里没发生过。
        # 转写里早于这一刻的读数行都是压缩前的（见 _session_ctx_used）
        self.ctx_reset_at = 0
        # 会话创建时的 API 方案名（前端标注用，不是拦截依据）。切方案会换网关/
        # 模型映射/上下文窗口；None=升级前的旧会话（无标记），新会话起才打标。
        self.scheme = None

    # ---- 元数据同步 ----
    @property
    def _seq(self):
        """只读兼容属性：事件序号真源在 log.store（分配在锁内）。"""
        return self.log.last_seq

    @property
    def engine(self):
        """这条会话归哪个基座管（取值见 zcode_store.engine_of）。它决定读历史、量容量、回退各走哪
        一套：zcode 的在会话库里，claude 的在转写 jsonl 里。没显式记过就按会话号现认——档案里
        没有这一键的老条目、用例里直接改会话号的替身，都不必先补这一项。"""
        return getattr(self, "_engine", None) or engine_of(self.session_id)

    @engine.setter
    def engine(self, value):
        self._engine = str(value or "").strip() or None

    def needs_migration(self):
        """这条会话的历史还在旧转写里、没带进基座（起进程时要先带——_zcode_open_migrated）。两种：
        旧会话（归 CLI 管）；已经是基座的会话号却没迁成——没记迁移时刻、血统链上有旧会话号。
        后一种原先被当成定局、永远不再迁移：换基座之前的版本对旧会话发过消息的，旧号被换成了
        一个空的基座会话、旧号只留在血统链上，模型从此不知道前面的内容；带不成另开的也落成这副
        形状。现在起进程时照样带：旧转写的全部轮次加上这个基座会话里已经聊过的几轮（store_rounds）。"""
        if self.engine == CLAUDE:
            return True
        return not self.migrated_at and any(engine_of(x) == CLAUDE for x in (self.lineage or []))

    def to_meta(self):
        _inbox, _gen = self._inbox_snapshot()   # 单临界取二元组（快照与世代原子）
        return {"sid": self.sid, "title": self.title, "model": self.model,
                "cwd": self.cwd, "session_id": self.session_id,
                "engine": self.engine,
                "migrated_at": self.migrated_at,
                "migrated_dropped": self.migrated_dropped, "migrated_cut": self.migrated_cut,
                "lineage": self.lineage, "live_model": self.live_model,
                "name": self.name,
                "permission": self.permission, "think": self.think,
                "created": self.created, "last_active": self.last_active,
                # 事件序号随元数据落盘——会话对象被重建（闲置回收/重启后
                # _get_or_create）时续号。否则 _seq 归零重计，新事件序号全部小于
                # 前端快照里的旧 seq，被防重放守卫整批吞掉，会话看起来活着、
                # 事件永远不来
                "seq": self.log.last_seq,
                # 日志代际随元数据落盘——GC 重建沿用（可 resume），/rewind 换代
                # （客户端旧水位作废，只能 reset 重建）
                "epoch": self.log.epoch,
                # v4 投递序号高水位——必须跨重启持久化，否则新 feed 起点低于
                # 旧客户端游标 → 静默丢历史（详见 v4feed._claim_base 的注释）
                "wseq": getattr(self.log, "wseq_hwm", 0),
                # durable 输入账本 + 世代号——重启/闲置回收后队列不丢；gen 让
                # /rewind 后作废旧代条目的判定可跨重启
                "inbox": _inbox,
                "gen": _gen,
                # 会话方案名随元数据落盘（GC/重启后标注不失忆）
                "scheme": self.scheme,
                "conn": self.conn,       # 多方案并存：会话选的模型属于哪个方案（空 = 默认方案）
                # 进程启动时注入的网关配置指纹随元数据落盘——进程被闲置回收/重启
                # 后重建的对象仍能判出「启动时是哪套配置」，否则 _env_fp=None 会让
                # 热更判定失效（旧 token 打新网关）。值只是 16 位 sha256 摘要，
                # 不含 token 明文（见 _live_config_fp）
                "env_fp": self._env_fp or None,
                # 模型来源跨 GC/重启保留（否则回收后手选标记丢失，下次同方案改
                # 配置会把用户手选的模型静默改回默认）
                "model_origin": self.model_origin,
                # 上下文被整体换过的时刻随档案落盘——只在内存里的话，闲置回收、重启之后重建的对象
                # 没有它，压缩边界早被挤出转写尾部 1MB 的会话切回去看到的又是压缩前的旧读数
                "ctx_reset_at": int(getattr(self, "ctx_reset_at", 0) or 0)}

    def sync_meta(self):
        """落一份会话元数据，返回落盘成没成（写失败返回假，不抛）。bump_epoch(on_prepare=…)
        按「返回假 = meta 没落成」判要不要把旧代日志作废。"""
        with _meta_lock:
            _meta_load()
            _meta[self.sid] = self.to_meta()
        try:
            return bool(_meta_save())
        except Exception:
            return False

    # ---- 多方案并存：这个进程该用哪一家（配置在 launch_cfg，这里只管取与落文件）----

    def _session_profile(self, cached=True):
        """会话所属方案（算法见 _profile_for_conn）。cached 只给界面轮询用（窗口账本
        每几秒读一次）；起进程前现读。"""
        return _profile_for_conn(self.conn, cached)

    def _launch_plan(self):
        """本进程该用的配置：env 覆盖、入口形态、指纹、所属方案。
        没有方案（从没建过方案、直接手填 settings.json 的机器）返回 None——进程照旧
        读全局 settings.json。
        端点：常态经本机重试代理（入口带方案标签，429/5xx 重试与用量统计对所有方案
        生效）；代理给不出入口（没起来 / 端口被占 / 用户手动停了）就直连这一家，原因
        记在 why 里给用户看。压缩层（bili 链）只给默认方案的会话——它是给那一家配的。"""
        from . import launch_cfg as _lc
        prof = self._session_profile(cached=False)
        if prof is None:
            return None
        entry, why = None, ""
        try:
            proxy = _capability.lookup("net", "proxy")
        except Exception:
            proxy = None
        if proxy is not None:
            # 标签取方案自己存的那个：它不随方案改名变，所以改名之后这个会话算出来
            # 的入口地址、指纹都与改名前一样——不用重启进程，在跑的回合也不断
            entry, why = proxy.route_entry(_lc.profile_tag(prof), _lc.resolve_route,
                                           allow_bili=_lc.is_default_conn(self.conn))
        via = "route" if entry else "direct"
        env = _lc.launch_env(prof, self.model, via, entry)
        return {"env": env, "via": via,
                "why": "" if entry else (why or "重试代理不可用"),
                "name": str(prof.get("name") or ""),
                "profile": prof, "fp": _lc.env_fp(env)}

    # ---- 常驻 app-server 的启动 ----
    def _zcode_route(self, prof):
        """这个会话此刻的请求走哪条路：(via, entry), why。
        via="route"：经本机重试代理——入口地址带这条会话所属方案的标签（/r/<标签>），代理逐请求换成这一家
        的端点与密钥，429 / 5xx 的重试与用量统计因此对所有方案生效；entry=(入口地址, 入口令牌)。
        via="direct"：代理给不出入口，直连这一家——功能照常，只是没有自动重试，原因在 why 里（给用户看）。
        代理入口由 route_entry 保证在跑（没起就起，毫秒级；用户在面板手动停过的不替他拉起），这里不自己
        判代理活没活。压缩层（bili 链）不走：它是给终端那一家配的，与基座的压缩策略没有验证过兼容。
        没有方案就没有入口可谈。"""
        from . import launch_cfg as _lc
        if prof is None:
            return ("direct", None), ""
        try:
            proxy = _capability.lookup("net", "proxy")
        except Exception:
            proxy = None
        if proxy is None:
            return ("direct", None), "重试代理不可用"
        # 标签取方案自己存的那个：它不随方案改名变，所以改名之后这个会话算出来的入口地址、指纹
        # 都与改名前一样——不用重启进程，在跑的回合也不断
        try:
            entry, why = proxy.route_entry(_lc.profile_tag(prof), _lc.resolve_route, allow_bili=False)
        except Exception:
            log.warning("取重试代理入口失败，这个会话直连 sid=%s", self.sid, exc_info=True)
            entry, why = None, "取重试代理入口失败"
        if entry:
            return ("route", entry), ""
        return ("direct", None), (why or "重试代理不可用")

    def _zcode_plan(self, prof=None, route=None):
        """这个会话此刻该用的那一家：方案、方案名、配置指纹。指纹取方案快照与会话的
        模型 / 档位——方案改了密钥或模型表、会话切了模型，指纹就变；也取走哪条路（经代理的
        入口地址与入口令牌，或直连）——代理起来 / 停了、入口令牌换了，进程手里的 provider
        配置就与此刻该用的不一样，指纹跟着变，下一条消息前换新进程。发送前每次比对；值是
        摘要，不含明文（随元数据落盘）。没有方案返回 None。
        这里不写会话的任何东西，但取路不是纯计算：走 route_entry，它自带 ensure——代理没起
        会在这儿被拉起（首次还会把入口令牌写进代理自己的状态文件），用户在面板手动停过的
        不拉起。
        备配置的那一路把手上那份方案传进来（prof）：同一次决定只读一遍方案表，写出的配置
        文件与记下的指纹才出自同一份快照。
        route：这一次取路的结论 ((via, entry), why)。给了就不再取一遍——按某一次取路写好的配置
        文件要记指纹时把它传进来，文件与指纹才出自同一次取路。"""
        from . import launch_cfg as _lc
        if prof is None:
            prof = self._session_profile(cached=False)
        if prof is None:
            return None
        raw = _stable_json({"conn": self.conn or "", "model": self.model or "",
                            "think": self.think or "", "profile": prof})
        if route is None:
            route = self._zcode_route(prof)
        (via, entry), why = route
        return {"fp": _lc.env_fp({"zcode": raw, "via": via, "entry": list(entry) if entry else None}),
                "via": via, "entry": entry, "why": why,
                "name": str(prof.get("name") or ""), "profile": prof}

    def _zcode_prepare(self, prof, model_id):
        """按会话此刻该走的那条路备齐 ZCode 要的一切：provider 配置经代理就是入口地址加入口令牌
        （重试交给代理，基座自己不重试），直连就是这一家的端点与密钥。起进程与同一家方案的当场换
        模型共用它——两处写出的配置文件与记下的启动指纹出自同一次决定，不会一个说经代理、
        文件里却是直连。返回 (prepared, plan)；plan 算不出来是 None——这时照直连备，指纹这里
        没给（None 里没有），起进程那一步会另算一份记下，那一次取路未必还是直连。"""
        from .zcode_launch_cfg import prepare_session
        try:
            plan = self._zcode_plan(prof)
        except Exception:
            log.warning("算不出会话此刻该用的配置，按直连备 sid=%s", self.sid, exc_info=True)
            plan = None
        via = plan["via"] if plan is not None else "direct"
        entry = plan.get("entry") if plan is not None else None
        prepared = prepare_session(self.sid, self.cwd, profile=prof, model_id=model_id or None,
                                   thought=self.think, via=via, entry=entry)
        return prepared, plan

    def _zcode_prompt_text(self):
        """写进会话私有 home 的 AGENTS.md 的系统提示词。基座没有追加系统提示的入口，
        用户级指令文件以用户上下文的形式进入每一轮。"""
        parts = [LANGUAGE_RULES,
                 TOKEN_RULES,
                 ask_bridge_text(),
                 ai_browser_bridge_text(),
                 bash_desc_bridge_text()]   # 常驻功能：每条会话都带（无开关）
        if self.permission == "confirm":
            parts.append(confirm_bridge_text())
        return "\n\n".join(p for p in parts if p)

    def _zcode_session_extra(self):
        """建会话 / 恢复会话时随带的可选参数：MCP server。取不到就整个不带——
        取不到不该挡住会话起来。"""
        from . import askmcp as _am
        extra = {}
        try:
            servers = _am.zcode_mcp_servers(self.sid, self.permission)
            if servers:
                extra["mcpServers"] = servers
        except Exception:
            log.warning("取 harness 的 MCP 挂载清单失败，这个会话不带 MCP sid=%s",
                        self.sid, exc_info=True)
        return extra

    def start(self, strict=False):
        """拉起常驻的 app-server 并接上会话：有会话号的续同一个（resume），没有的建新的。
        历史还在旧转写里的会话（needs_migration）起的时候先把历史带给基座、迁移成基座会话
        （_zcode_open_migrated）。接不上就抛，头一回起的新会话顺手把它刚铺的会话目录清掉
        （_zcode_dir_forget）。strict：历史带不成就整个不起（后台预起用——见 warmup）。
        在后台预起的线程里调（见 _in_warmup_thread）：拿启动保护时给前台让路。
        请求走哪条路（经本机重试代理 / 直连）见 _zcode_route；直连的原因在启动锁外说进会话流。"""
        from .zcode_conn import resolve_zcode
        argv, _note = resolve_zcode()
        model_id = re.sub(r"\[[^\]]+\]$", "", self.model or "")
        # 算不出方案就没有方案：备不齐配置在这里抛，会话起不来、原因直接给用户看
        prof = self._session_profile(cached=False)
        # 这一次起进程之前走的是哪条路：从经代理变成直连的那一下要说一声（下面）
        was_via = (getattr(self, "_launch", None) or {}).get("via")
        prepared, plan = self._zcode_prepare(prof, model_id)
        had_session = bool(self.session_id)
        scope = None
        try:
            # 基座给内置子代理定模型的那个文件所有会话共用，基座在给这条会话建运行时才读它：起进程前把
            # 它换成这条会话的内容（按手设登记，见 zcode_launch_cfg.merge_subagent_state），建会话回来了
            # （_zcode_release_state）才轮到别的会话。没换成也不挡启动
            with self._subagent_state_scope(prof, _in_warmup_thread()) as scope:
                self._zcode_scope = scope
                try:
                    self._zcode_boot(argv, prepared, migrate=self.needs_migration(),
                                     strict=strict, plan=plan)
                finally:
                    self._zcode_scope = None
        except BaseException:
            if scope is not None and scope.error:
                self._note(scope.error)    # 没换成、或者状态文件没能撤回：会话起不来也要说得出这一句
            self._zcode_dir_forget(had_session)
            raise
        if scope.error:
            self._note(scope.error)
        # 重试代理给不出入口，这一次直连：没有自动重试，用户该知道。上一次也是直连的就不重复说
        if plan is not None and plan["via"] == "direct" and plan["why"] and was_via != "direct":
            self._note("[重试代理] %s——这个会话暂时直连，没有自动重试；代理恢复后自动接回"
                       % plan["why"])
        self.sync_meta()

    def _subagent_state_scope(self, prof, background=False):
        """start 里围着起进程的那一段（见 zcode_launch_cfg.subagent_state_scope）。那边进入作用域之前的
        每一步各自兜住了，能落到这儿的只有造这个上下文管理器时的异常：兜成一句提示，内置子代理的
        配置应用不上，主会话照常要能起来。background 是后台预起：只有它才带这个记号过去。"""
        from .zcode_launch_cfg import subagent_state_scope
        try:
            if background:
                return subagent_state_scope(prof, background=True)
            return subagent_state_scope(prof)
        except Exception as e:
            log.warning("子代理状态的启动保护没建起来 sid=%s", self.sid, exc_info=True)
            return _null_state_scope(str(e))

    def _note(self, text):
        """记一句要告诉用户的话，锁外再说（flush_pending_notes）。同一个原因只记一次。"""
        lock = getattr(self, "_notes_lock", None)
        if lock is None:
            return
        with lock:
            if text not in self._pending_notes:
                self._pending_notes.append(text)
        log.warning("会话 %s：%s", self.sid, text)

    def flush_pending_notes(self):
        """把攒着的提示说进会话流，返回说了几句。只能在启动锁外面调（往会话流发帧不与
        启动锁交叉）。斜杠命令的静默期（_mute_until_send）里不说：那一段基座推的东西都不进会话流，
        这时冒出一条提示，时机与正在做的事对不上——照旧攒着、返回 0，静默解除时补说（解除的两处：
        命令没执行成的收尾、下一条消息发出之前）。"""
        lock = getattr(self, "_notes_lock", None)
        if lock is None or getattr(self, "_mute_until_send", False):
            return 0
        with lock:
            todo = list(self._pending_notes)
            self._pending_notes = []
        for text in todo:
            self.emit({"kind": "sysnote", "text": text})
        return len(todo)

    def _zcode_dir_forget(self, had_session):
        """接不上会话之后收拾刚铺的会话目录。只收拾头一回起的：之前没有基座会话号、也没进
        档案——这种会话起不来就哪儿都找不到它，没人能删，而目录里有这一家的明文密钥、
        用户凭据文件的复制件、指进用户 .ssh 的联接。续不上的老会话不动：它的目录里是
        会话库（历史）。删走 remove_session_dir（先拆链接再删树，不顺着联接进用户目录）：
        会话目录之外，存储目录里按基座会话号归档的东西也靠它清，建出来的会话号（连同
        血统链里的）一并交给它。它不抛；哪天签名变了，这里也只告警、不挡原始的启动错误。"""
        if had_session:
            return
        try:
            with _meta_lock:
                _meta_load()
                known = self.sid in _meta
        except Exception:
            return                  # 档案读不了：拿不准是不是头一回，不删
        if known:
            return
        try:
            from .zcode_launch_cfg import remove_session_dir
            used = [s for s in dict.fromkeys([self.session_id] + list(self.lineage)) if s]
            left = remove_session_dir(self.sid, base_session_ids=used)
            log.info("ZCode 会话起不来，清掉它的会话目录 sid=%s 基座会话号=%s 没删干净=%s",
                     self.sid, used, bool(left))
        except Exception:
            log.warning("ZCode 会话起不来，清它的会话目录也没成 sid=%s", self.sid, exc_info=True)

    def _zcode_boot(self, argv, prepared, migrate=False, strict=False, plan=None):
        """拉起进程并把会话接上去（start 的后半段）：备环境、写指令文件、起协议客户端、
        建会话或续会话（旧会话先迁历史，strict 见 _zcode_open）。哪一步抛出去，会话目录都留给
        start 收拾。plan 是这一次按哪条路备的配置（_zcode_prepare 的那一份）：记下它的指纹，
        发送前与现值比对；没给就现算。"""
        from .zcode_launch_cfg import sync_skills_config, write_agents_md
        from .zcode_proto import ZcodeClient
        if plan is not None:
            self._launch = plan
        else:
            try:
                self._launch = self._zcode_plan()
            except Exception:
                self._launch = None
        env = self._doc_env(dict(prepared["env"]))
        env.setdefault("TERM", "dumb")
        # 铺会话环境时算过一份「ZCode 不该当技能加载」的清单，那是在内置技能同步之前：同步
        # 刚落下的暂存、旧副本目录不在里面，基座会把它们当成技能扫出来。内置技能是上一步
        # 刚同步的，这里对着同一个私有 home 再对一次。幂等、毫秒级；没对上不挡会话启动
        sync_skills_config(prepared["home"])
        # 记注入时的引导词指纹：指令文件是启动时写的，活会话不会因代码升级换新词，
        # 发送前对指纹热更
        self.bridge_fp = _bridge_fp()
        write_agents_md(prepared["home"], self._zcode_prompt_text())
        # 本进程启动时用的配置指纹：发送前与现值比对，变了就换新进程
        self._env_fp = (self._launch["fp"] if self._launch is not None else None)
        # 回调靠它认代际：旧进程的残帧不许记到新一轮上
        holders = []

        def _on_event(method, params, _h=holders):
            self._on_zcode_event(_h[0] if _h else None, method, params)

        def _on_user_input(params, rid, _h=holders):
            return self._zcode_user_input(_h[0] if _h else None, params, rid)
        client = ZcodeClient(list(argv) + ["app-server", "--stdio"], env, self.cwd,
                             on_event=_on_event, on_stderr=self._on_zcode_stderr,
                             on_user_input=_on_user_input)
        self._ztr = ZcodeTranslator()
        try:
            client.start()
        except Exception:
            self._ztr = None
            raise
        holders.append(client)
        self._zc = client
        # 进程句柄是基座的 node 子进程本体：本体 MCP 工具按父进程链认会话，读的就是它的 pid
        self._proc = client.proc
        self.reader = None
        self._zcode_prepared = prepared     # 运行时被卸载后重新续会话要用同一份参数
        # 回合状态随新进程清零。alive 等会话接上（下面 _zcode_open）才置：进程起来了、会话
        # 还没接上的这一段里，发消息、回收、叫醒都不能当它在跑——后台预起旧会话时这一段
        # 要把历史带给基座，有好几秒；只看 alive 的入口在它为假时都会去 revive_if_dead 排队等
        self.busy = False
        self._zcode_idle = True
        self._pending_origin = None
        self._pending_input = None
        self._sending = False
        self._mute_until_send = False
        self._proc_started_ms = int(time.time() * 1000)   # 进程代锚点
        self.last_active = int(time.time() * 1000)
        threading.Thread(target=self._zcode_watch, args=(client, strict), daemon=True,
                         name="zcode-watch").start()
        try:
            self._zcode_open(client, prepared, migrate, strict)
        except Exception:
            self._zcode_drop(client)
            raise
        self.alive = True

    def _zcode_release_state(self):
        """基座给这条会话建好了运行时（建会话 / 续会话回来了）：它读完了共享的子代理状态文件，
        放锁让别的会话启动。没换成状态文件（没有方案、没轮到锁）时没有可放的，不多这一步。
        只许在建会话成功之后调——之前基座还没读。"""
        scope = self._zcode_scope
        if scope is not None:
            scope.release()

    def _zcode_open(self, client, prepared, migrate=False, strict=False):
        """建会话或续会话、对齐模型、订阅事件。会话号落进 session_id（复活按它续）。
        订阅与绑定认的是 self.session_id，不认进来时取的那一个：续会话被拒另开的会话，
        号是在里面换掉的，拿着旧的号去订阅，订阅就发给了那个续不上的会话。
        migrate：历史还在旧转写里，先带给基座。带不成（MigrateError）分两种办——strict 整个不起
        （后台预起：用户还没发消息，不替他把这条会话换成没有历史的）；不带 strict 的照「续会话
        被拒另开」的原路接着办，消息照常发得出去，只是新会话里没有旧历史。没有可带的对话
        （没聊过、转写已经不在了）也走这一条，不算带不成。
        基座读共享的子代理状态文件就在建会话 / 续会话这一步里，所以走到底了才放锁
        （_zcode_release_state）；哪一步抛出去都不放，外面的作用域把文件撤回去。"""
        extra = self._zcode_session_extra()
        base = {"workspace": {"workspacePath": self.cwd, "workspaceKey": self.cwd},
                "thoughtLevel": prepared["thought_level"]}
        res, fallback_note = None, None
        if migrate:
            try:
                res = self._zcode_open_migrated(client, prepared, base, extra, notify=not strict)
            except MigrateError:
                if strict:
                    raise
                # 带不成：前台那一次已经往会话流里明说过为什么，另开时不再说「原来的会话找不到了」
                fallback_note = ""
        if res is not None:
            # 带着历史建会话，回来时模型是空的：基座把历史写进库之后重建了运行时，模型选择
            # 没有跟着落下去，第一回合会以「没有选模型」失败。这里不比对、直接落实
            self._zcode_align_model(client, res, prepared, force=True)
        else:
            self._zcode_open_plain(client, prepared, base, extra, fallback_note)
        # 运行时已经建起来了，标志与代锚点现在就记（子代理状态的判定看它们，见 _zcode_lifecycle）——
        # 不等订阅：订阅请求在基座那头排队、也可能失败，等它回来再记，订阅失败的那条会话标志
        # 留在「已卸」、之后派出的子代理一出现就被判死；排上队的锚点晚于本代头几次派发，同样判成前代
        self._zcode_runtime_gone = False
        self._zcode_runtime_started_ms = int(time.time() * 1000)
        client.call("session/subscribe", {"sessionId": self.session_id,
                                          "deliveryKind": "desktop-continuous"})
        if self._ztr is not None:
            self._ztr.bind(self.session_id)
        self._zcode_release_state()

    def _zcode_open_plain(self, client, prepared, base, extra, fallback_note=None):
        """没有会话号的建新会话；有的续同一个，续不上（判据见 _resume_means_gone）就另开一个。
        返回建会话 / 续会话的快照。开出来的都是基座会话，来源记下。fallback_note 是另开时往
        会话流里说的那一句：None 用原来的「原来的会话在基座里已经找不到了」，空串不说。
        模型只在续上之后落实：另开的会话建的时候就带上了。"""
        if not self.session_id:
            # 免确认一律放行普通工具与 MCP 工具（与原先的预授权同一个语义）
            res = client.call("session/create",
                              dict(base, mode="yolo", model=prepared["model"],
                                   **_ZCODE_NO_TITLE, **extra))
            sid = str(((res or {}).get("session") or {}).get("sessionId") or "")
            if not sid:
                raise RuntimeError("ZCode 基座建了会话却没有给会话号")
            self.session_id = sid
        else:
            try:
                res = client.call("session/resume",
                                  dict(base, sessionId=self.session_id, **extra))
            except Exception as e:
                # 续不上另开的会话建的时候就把模型带上了，不用再落实
                res = self._zcode_resume_fallback(client, e, prepared, base, extra, fallback_note)
            else:
                self._zcode_align_model(client, res, prepared)
        self.engine = "zcode"
        return res

    def _migrate_sources(self):
        """这次迁移要带的：旧转写认哪几个会话号、这个基座会话库里已经聊过的几轮。旧会话（还没进过
        基座）带整个血统链；补迁移的（已经是基座会话号）只认血统链上的旧会话号，当前这个基座
        会话里的几轮从库里读出来一起带——库读不了就当它没聊过（读不到的按没有办，读源的规矩）。"""
        from . import zcode_store
        if self.engine == CLAUDE:
            return [x for x in list(self.lineage or []) + [self.session_id] if x], []
        olds = [x for x in (self.lineage or []) if engine_of(x) == CLAUDE]
        try:
            return olds, zcode_store.messages(self.sid, self.session_id)
        except Exception:
            log.warning("读这个基座会话已有的几轮失败，补迁移时不带它们 sid=%s", self.sid, exc_info=True)
            return olds, []

    def _zcode_open_migrated(self, client, prepared, base, extra, notify=True):
        """历史还在旧转写里的会话被打开（用户拍板「惰性迁移」、迁移放在首次打开会话的加载过程中完成）：
        把它在 CLI 转写里的对话压成文本，经基座的导入口（session/create 的 importedHistory）建成
        ZCode 会话——从此这条会话就是基座会话，接着聊时模型看得到之前说过什么。标题、目录、模型
        都是这条会话原有的，界面上什么都不变；转写文件只读不动。

        返回建会话的快照。没有可带的对话返回 None（没聊过、只有工具结果、转写已经不在了——
        与另开新会话没有区别，调用方按不带历史的办法起）。带不成抛 MigrateError：转写读不出来
        （在，本可以带——不当「没有」）、迁移前的备份没写成（没有备份不动档案）、基座不肯收。
        notify：带不成时往会话流里明说一声——后台预起不说（用户还没发消息，这次不成下次发消息时
        还会再试），前台那一次不成就是定了。丢了轮的话档案里记下丢了几轮、保留段从哪一刻开始
        （migrated_dropped / migrated_cut）：被丢的轮次界面还从旧转写回放，以它为界。"""
        from . import zcode_migrate as zm
        ids, store = self._migrate_sources()
        old = self.session_id
        try:
            imp, stats = zm.build_import(ids, title=self.title, window=_session_ctx_window(self),
                                         store_msgs=store)
        except zm.TranscriptUnreadable as e:
            log.warning("旧会话的转写读不出来，这次不迁移 sid=%s：%s", self.sid, e.path)
            self._migrate_give_up(notify, "旧会话的转写读不出来（%s）" % os.path.basename(e.path))
        except Exception as e:
            log.warning("读旧会话的历史时出错，这次不迁移 sid=%s", self.sid, exc_info=True)
            self._migrate_give_up(notify, "读旧会话的历史时出错（%s）" % _brief_of(e))
        if not imp:
            return None
        why = self._migrate_backup()
        if why:
            log.warning("旧会话迁移前的备份没写成，这次不迁移 sid=%s", self.sid)
            self._migrate_give_up(notify, why)
        try:
            res = client.call("session/create",
                              dict(base, mode="yolo", model=prepared["model"],
                                   importedHistory=imp, **_ZCODE_NO_TITLE, **extra))
            sid = str(((res or {}).get("session") or {}).get("sessionId") or "")
            if not sid:
                raise RuntimeError("ZCode 基座建了会话却没有给会话号")
        except Exception as e:
            log.warning("旧会话的历史没能带给基座 sid=%s：%s", self.sid, _brief_of(e))
            self._migrate_give_up(notify, "基座不肯收这段历史（%s）" % _brief_of(e))
        # 当前这个会话号（旧会话号，或者补迁移时那个基座会话号——它的几轮已经并进导入段）进血统链
        chain = list(self.lineage or [])
        if old and old not in chain:
            chain.append(old)
        self.lineage = chain
        self.session_id = sid
        self.engine = ZCODE
        self.migrated_at = int(time.time() * 1000)
        self.migrated_dropped = int(stats.get("dropped_turns") or 0)
        self.migrated_cut = int(stats.get("kept_from") or 0)
        self._migrate_told = None
        # 换了会话：旧会话的读数不再说明此刻的上下文有多大（它顺带落一次盘），再落一次——
        # 从这一刻起档案里记的就是新会话，后面哪一步失败，下次都是直接续它、不会再迁移一遍
        self._note_context_reset()
        self.sync_meta()
        dropped, cut = self.migrated_dropped, self.migrated_cut
        try:
            zm.backup(self.sid, "after", old_session_id=old, session_id=sid,
                      turns=int(stats.get("turns") or 0),
                      dropped_turns=dropped, kept_from=cut)
        except Exception:
            log.warning("旧会话迁移的结果没记进备份 sid=%s", self.sid, exc_info=True)
        log.info("旧会话已迁移成基座会话 sid=%s 旧会话号=%s 新会话号=%s %s", self.sid, old, sid, stats)
        return res

    def _migrate_backup(self):
        """迁移前把整条档案原样留一份（回滚靠它）。写成返回 None，没写成返回原因——没有备份
        不动档案。"""
        from . import zcode_migrate as zm
        try:
            zm.backup(self.sid, "before", meta=self.to_meta())
            return None
        except Exception as e:
            return "迁移前的备份没写成（%s）" % _brief_of(e)

    def _migrate_give_up(self, notify, why):
        """历史带不成：前台（notify）往会话流里明说，随后调用方另开一个不带历史的会话把这条
        消息发出去；后台预起不说、整个不起。同一个原因只说一次——带不成是定局的话这条会话之后
        每次起进程都会再试一遍（needs_migration），每发一条消息都听见同一句就成了噪音。"""
        if notify:
            if getattr(self, "_migrate_told", None) != why:
                self._migrate_told = why
                self.emit({"kind": "sysnote",
                           "text": "旧会话的历史没能带给基座，接着用的会话里没有它们（%s）" % why})
        raise MigrateError(why)

    def _zcode_resume_fallback(self, client, err, prepared, base, extra, note=None):
        """续会话被拒、说的是这条会话续不上了（判据与它的两个来处见 _resume_means_gone）：开一个
        新的接着聊，旧会话号记进血统链。别的错照抛——基座一时出错时会话其实还在，这时候另开
        一条就把上下文丢了。note 是往会话流里说的那一句（见 _zcode_open_plain）。"""
        if not _resume_means_gone(err):
            raise err
        log.warning("会话 %s 续不上，改开新会话 sid=%s", self.session_id, self.sid)
        self.lineage = list(getattr(self, "lineage", None) or []) + [self.session_id]
        self._note_context_reset()
        self.session_id = None
        res = client.call("session/create",
                          dict(base, mode="yolo", model=prepared["model"],
                               **_ZCODE_NO_TITLE, **extra))
        sid = str(((res or {}).get("session") or {}).get("sessionId") or "")
        if not sid:
            raise RuntimeError("ZCode 基座建了会话却没有给会话号")
        self.session_id = sid
        text = note if note is not None else "原来的会话在基座里已经找不到了，这一条是接着开的新会话"
        if text:
            self.emit({"kind": "sysnote", "text": text})
        return res

    def _zcode_align_model(self, client, res, prepared, force=False):
        """续会话不改基座里存着的模型选择：会话此刻选的模型与它不一样时落下去。快照里没有
        当前选择时同样要落实——那不是「不用对齐」：基座恢复不了这条会话原来存的选择时（那一家的
        provider 不在这次写出的配置里），会把运行时的当前选择置空，之后的发送仍按旧选择解析，
        一发就报「Provider Registry 中不存在 Model」。
        force：不看快照里现在的选择，直接落实（带着历史建会话之后用——那时的快照里没有选择）。"""
        settings = (res or {}).get("settings") if isinstance(res, dict) else None
        cur = (settings or {}).get("model") or {}
        cur = cur.get("current") if isinstance(cur, dict) else cur
        # 基座快照里档位在 settings.thoughtLevel.current（session-mapper 的映射）；拿不到时当「不同」照发
        tl = (settings or {}).get("thoughtLevel") if isinstance(settings, dict) else None
        cur_level = tl.get("current") if isinstance(tl, dict) else None
        if cur_level is None and isinstance(cur, dict):
            cur_level = (cur.get("options") or {}).get("reasoningLevel")
        want, level = _sel_ref(prepared["model"]), prepared["thought_level"]
        # 模型与档位都相同才跳过：只改档位（模型没变）也要发 setThoughtLevel，不然续上的会话沿用
        # 基座持久化的旧档位跑
        if not want or (not force and _sel_ref(cur) == want and cur_level == level):
            return
        try:
            client.call("session/setModel", {"sessionId": self.session_id,
                                             "model": prepared["model"]})
            client.call("session/setThoughtLevel", {"sessionId": self.session_id,
                                                    "thoughtLevel": level})
        except Exception:
            log.warning("续会话后落实模型失败 sid=%s model=%s", self.sid, want, exc_info=True)
            was = _sel_ref(cur)
            # 提示里写模型名本身：want / was 是「供应方/模型名」的比对写法，供应方标识是内部记号
            if was:
                # 界面上这个会话标着新模型、基座里却还是旧模型在答：说一声，别让人对着标错的模型猜
                text = "续会话后没能把模型切到 %s，这条会话仍在用 %s" % (_bare_model(want), _bare_model(was))
            else:
                # 基座里这条会话原来存的选择已经用不了，现在没有可用的模型：不落实就发不出消息
                text = ("续会话后没能把模型落实为 %s：基座里这条会话原来的模型选择已经用不了，"
                        "现在没有可用的模型，发消息会失败" % _bare_model(want))
            self.emit({"kind": "sysnote", "text": text})

    def switch_model(self, target, target_conn, prof, think=None):
        """把会话换到「方案 target_conn 的模型 target」；think 给了（空串 = 方案默认）就一并换档位。
        返回给用户的提示（None = 没什么要说的）。

        进程活着、目标还在同一家方案：不重启，直接让基座换（setModel + setThoughtLevel）——上下文、
        后台任务、挂着的提问都在。跨方案、或者还没有基座会话号可切：收掉进程重开。跨方案非重启不可：
        这一家 provider 的配置要换一份，内置子代理的模型覆盖也固化在这条会话的运行时里。启动之后
        方案记录变了的，换模型同样重开（_profile_drifted）。重开那条路上对齐模型的是
        _zcode_align_model。进程本来就不在：只记账；换了模型且有会话号的照旧拉起来，拉不起来给
        一句提示，只换档位不为一趟档位把进程拉起来。直切没成（基座拒了、没应答）就退回重启这一条；
        两条都没成只记一句提示，下一条消息发送前还会再起。"""
        target_conn = (str(target_conn or "").strip() or None)
        from . import launch_cfg as _lc
        note = None
        with self._start_lock:
            model_changed = (not _lc.same_model(self.model, target)
                             or (self.conn or "") != (target_conn or ""))
            self.model, self.conn = target, target_conn
            if think is not None:
                self.think = think or None
            if model_changed:
                self.model_origin = "user"      # 记来源——用户手选
                self.live_model = None          # 旧实报随模型切换作废，等基座按新模型实报
                # 旧模型的窗口与用量一并作废：坏数据阈值与「没配时的显示分母」不能沿用
                self.last_result = None
            was_alive = self.alive
            # 后台任务在跑时不重启：kill 会把承载它们的进程一起杀掉（用户令「子代理后台
            # 执行时，主会话不能被杀导致子代理无法正常返回」）——记账先行，进程留到后台
            # 任务跑完后的下一条消息再按配置指纹热更换新
            _bg = self.bg_busy()
            _skipped = False
            if not was_alive:
                if model_changed:
                    note = self._zcode_relaunch(was_alive)
            elif self.session_id and getattr(self, "_zc", None) is not None                     and self._same_provider(prof) and not (model_changed and self._profile_drifted()):
                try:
                    self._zcode_switch_live(prof, target, model_changed)
                except Exception:
                    log.warning("会话 %s 让基座当场换模型没成，改走重启 sid=%s", self.sid,
                                self.session_id, exc_info=True)
                    if _bg:
                        _skipped = True
                    else:
                        note = self._zcode_relaunch(was_alive)
            else:
                if _bg:
                    _skipped = True
                else:
                    note = self._zcode_relaunch(was_alive)
            if _skipped:
                note = "后台任务运行中，模型切换将在后台任务结束后发下一条消息时生效"
        return note

    def _profile_drifted(self):
        """这个进程启动（上一次重开）之后，方案记录变没变——只看方案记录本身；走哪条路变了不算，
        那个当场换模型时换得过去（_zcode_switch_live 按现值重写配置）。
        变了就不让基座当场换模型：provider 配置与内置子代理的模型覆盖都固化在这条会话的运行时里，
        当场换换不了；而直切完记下的指纹是新的，下一条消息前那次「配置变了」的重启就看不出来——
        活着的会话一直按旧配置走。重开一次全都换上。现读方案失败也算变了：直切那一步同样
        要现读，读不了本来就换不成。"""
        booted = (getattr(self, "_launch", None) or {}).get("profile")
        if not booted:
            return False
        try:
            return _stable_json(booted) != _stable_json(self._session_profile(cached=False))
        except Exception:
            log.warning("比对方案记录变没变失败，按变了办 sid=%s", self.sid, exc_info=True)
            return True

    def _same_provider(self, prof):
        """目标方案与这个进程启动时那一家是不是同一家 provider（providerId 相同）。启动时那一家
        取启动指纹里存的方案，不看会话此刻的 conn——切方案时 conn 已经先改成目标了，按它比
        永远是同一家。算不出来当不是：宁可多重启一次，也不让揣着别家配置的进程去切。"""
        try:
            from .zcode_launch_cfg import provider_id
            booted = (getattr(self, "_launch", None) or {}).get("profile")
            return bool(prof) and bool(booted) and provider_id(prof) == provider_id(booted)
        except Exception:
            return False

    def _zcode_switch_live(self, prof, target, model_changed):
        """进程活着、同一家方案：让基座当场换。配置文件跟着重写一份（盘上的默认模型与实际一致；
        方案刚加进来的模型也靠这次重写进注册表），再让基座重读注册表、换模型、换档位。
        换完把启动指纹一并更新：指纹里有模型与档位，不更新的话下一条消息发送前会被当成「配置变了」
        白白重启一次。抛出去表示没换成，调用方退回重启。"""
        model_id = re.sub(r"\[[^\]]+\]$", "", target or "")
        # 方案按会话此刻该用的那一家现读（conn 已先改成目标），与起进程、发送前的热更同源：调用方
        # 手上那份只用来判「是不是同一家」，它不带默认方案的现值套层，拿它记指纹会与现值对不上、
        # 下一条消息前白白重启
        prepared, plan = self._zcode_prepare(self._session_profile(cached=False), model_id)
        client = self._zc
        # 每声都卡着调用方的启动锁（switch_model），而停止 / 中断收进程也要那把锁：等协议默认的
        # 时限，基座僵死时停止会被钉住三份默认时限。正常时毫秒级就回，10 秒足够；等不到就抛出去，
        # 由调用方退回重启那一条
        if model_changed:
            client.call("provider/refreshRegistry", {"reason": "model-switch"}, timeout=10.0)
            client.call("session/setModel", {"sessionId": self.session_id, "model": prepared["model"]},
                        timeout=10.0)
        client.call("session/setThoughtLevel", {"sessionId": self.session_id,
                                                "thoughtLevel": prepared["thought_level"]}, timeout=10.0)
        self._zcode_prepared = prepared      # 运行时被卸载后重新续会话要用同一份参数
        # 记下的那一份只换模型 / 档位，方案记录仍是进程启动时的那一份，不吸收它的变化：当场换只换得
        # 动 provider 配置，固化在运行时里的东西（内置子代理的模型）没换，指纹若按现值记，之后就看
        # 不出方案记录变了。换模型的直切，调用方进这儿之前判过方案记录没变，所以它与现值对得上，
        # 不会白白重启；只切档位不判，指纹照按启动时那一份记，方案记录真变了，由下一条消息发送前
        # 那次「配置变了」的重启换上。
        # 取路沿用写配置文件的那一次，不取第二遍：两次之间代理恰好起停的话，文件按入口写、指纹按
        # 直连记，下一条消息前比对指纹看不出变化，进程就一直按已经不在的入口发请求，不会自愈
        route = ((plan["via"], plan["entry"]), plan["why"]) if plan is not None else None
        try:
            self._launch = self._zcode_plan((self._launch or {}).get("profile"), route)
        except Exception:
            self._launch = plan
        self._env_fp = (self._launch["fp"] if self._launch is not None else None)

    def _zcode_relaunch(self, was_alive):
        """收掉进程重开（切模型的重启那一条）。返回没起成时的提示，None = 换好了。调用方持启动锁。"""
        if was_alive:
            self.kill_proc(quiet=True)       # 吞 exit：计划内重启不弹「进程已结束」
        if was_alive or self.session_id:
            if not self.revive_if_dead(fresh=True):
                return ("模型与档位已记下，但会话进程没能按新配置拉起来（%s）——下一条消息发送时再试"
                        % (getattr(self, "revive_error", None) or "原因未知"))
        return None

    def _zcode_drop(self, client):
        """把一个客户端从会话上摘掉并收掉它的进程（建会话失败、闲置回收都走这里）。
        先摘后关：关闭期间基座还会推几条通知（卸载运行时、回合被停），计划内的关闭
        不该再往会话流里写东西。摘掉之后不发「进程已结束」。
        返回摘之前翻出来的插话作废信封——调用方拿去发；调用方持启动锁时必须出了锁再发。"""
        # 这一代进程收掉，它手里等着吸收的插话不会再有下文（基座重启不保留它们）：摘翻译器之前先翻成
        # 「没插入」——这是我们自己合成的帧，不是基座的通知；摘掉之后就没有人认得它们了
        pending = self._steers_drop()
        if getattr(self, "_proc", None) is client.proc:
            self._proc = None
        self._zc, self._ztr = None, None
        self.alive = False
        try:
            # 请基座卸掉这个会话的运行时、保留持久化历史（之后还能续）；关不掉不强求
            client.call("session/close", {"sessionId": self.session_id}, timeout=5.0)
        except Exception:
            pass
        try:
            client.close()
        except Exception:
            log.warning("关闭 ZCode 基座进程失败 sid=%s", self.sid, exc_info=True)
        return pending

    def _zcode_watch(self, client, quiet=False):
        """看守常驻进程：它退出（崩溃、被外部结束、闲置回收）时在这里收尾。协议客户端
        没有退出回调，轮询它的存活；发现得晚半秒以内。quiet：这一趟是后台预起，进程在
        会话接上之前就退了（没起成）——只收尾、不往会话流里说，用户还没发消息。"""
        while client is getattr(self, "_zc", None) and client.alive:
            time.sleep(0.5)
        was_busy = self.busy
        self._proc_exit(client.proc, was_busy, quiet=quiet and not self.alive)

    def _on_zcode_stderr(self, line):
        """基座 stderr 的一行（它的日志通道）：良性提示不进会话流，其余给用户看——给用户
        看之前先不让这段会话手里的重试代理入口露出来（_entry_shown）；取证缓冲留的是原行。"""
        if not self.alive:
            return
        try:
            self._stderr_tail.append(line)
        except Exception:
            pass
        if self._stderr_benign(line):
            return
        self.emit({"kind": "raw", "text": self._entry_shown(line)[:2000]})

    def _entry_shown(self, text):
        """给用户看的一段文字里不让出现重试代理的入口。基座连不上 API 时把整份请求连请求
        地址打到 stderr：地址是入口（带这条会话所属方案的标签，/r/<标签>），请求头里是入口
        令牌——入口不是哪一家的地址，界面上有地址的地方永远是上游的真实地址（用户拍板
        「baseurl 永远必须显示正确的上游 baseurl，不能是重试代理的」）。地址换成上游的，换不
        出来（方案表读不了、这一家没有模板地址）就不给地址；令牌抹掉。
        只换入口的整串：错误里单说本机端口的那半句（connect ECONNREFUSED 127.0.0.1:端口）是
        基座的原话，说的是哪一次连接被拒，照留。进程手里的入口就是此刻记下的这一份——发
        每条消息之前都比对过指纹，入口变了就先换了进程。"""
        text = text or ""
        entry = (self._launch or {}).get("entry")
        if not entry:
            return text
        try:
            from . import launch_cfg as _lc
            base = str(_lc.real_base_url((self._launch or {}).get("profile")) or "").rstrip("/")
        except Exception:
            log.warning("还原上游的真实地址失败，这段文字里不给地址 sid=%s", self.sid, exc_info=True)
            base = ""
        text = text.replace(str(entry[0]), base or "重试代理入口")
        token = str(entry[1]) if len(entry) > 1 and entry[1] else ""
        if token:
            text = text.replace(token, "[入口令牌]")
        return text

    @staticmethod
    def _stderr_benign(line):
        """子进程 stderr 里不该给用户看的行。unrecognized_model 是 CLI 对非内置模型名
        的提醒，模型实际回退默认照常跑；带 warning 的 claude-code 行同理。
        原样 emit 成 raw 事件会在界面显示红字，用户会误以为是模型失效；真失效走
        回合终态（已有独立提示）。"""
        txt = line or ""
        return ("unrecognized_model" in txt
                or ("claude-code:" in txt and "warning" in txt.lower()))

    # ---- 基座的事件进来之后 ----
    def _on_zcode_event(self, client, method, params):
        """协议客户端的派发线程递来的一条通知。只认当代客户端：摘掉的那一代的残帧
        （关闭期间的卸载通知、旧回合的终态）不许落到会话流里。"""
        if client is not None and client is not self._zc:
            return
        # 子代理的起停与状态变化（停在半路、被挡）只以事件的形式经过这里、不落库：记一笔，
        # /agents 下一拍去问基座的子代理目录。放在静默分支之前——静默期间事件照来
        try:
            from .subagent_readmodel import note_catalog_event
            note_catalog_event(self.sid, method, params, self.session_id)
        except Exception:
            pass
        if getattr(self, "_mute_until_send", False):
            self._note_command_event(method, params)
            return
        tr = self._ztr
        if tr is None:
            return
        if _zcode_is_activity(method, params, self.session_id):
            self.last_active = int(time.time() * 1000)
        try:
            tr.on_event(method, params)
        except Exception:
            log.exception("翻译基座事件出错 sid=%s %s", self.sid, method)
            return
        for ch, payload in tr.drain():
            self._zcode_take(ch, payload)

    def _note_command_event(self, method, params):
        """静默期间只留心一件事：等着的斜杠命令那一回合的终态到了没有（事件可能抢在发送的
        应答之前到，所以先于发送备好）。"""
        done = getattr(self, "_command_done", None)
        if done is None or done.is_set() or method != "session/event":
            return
        p = params if isinstance(params, dict) else {}
        if p.get("sessionId") and self.session_id and p["sessionId"] != self.session_id:
            return
        kind = str(p.get("type") or "")
        if kind in ("turn.completed", "turn.failed"):
            self._command_wake(kind, p.get("payload") if isinstance(p.get("payload"), dict) else {})

    def _command_wake(self, kind, payload=None):
        """叫醒等着的斜杠命令：终态到了、或者基座进程没了（那它的终态不会再来）。只认第一条。"""
        done = getattr(self, "_command_done", None)
        if done is not None and not done.is_set():
            self._command_result = (kind, payload or {})
            done.set()

    def _zcode_take(self, ch, payload):
        """翻译器的一路输出：流式帧进时间窗，数据帧与会话动作进事件流，子会话的行进子投影。"""
        try:
            if ch == ZC_STREAM:
                self._on_stream_event({"type": "stream_event", "event": payload[0]},
                                      at_ms=payload[1])
                return
            # 攒着的流式帧先冲进投影：定稿帧与回合边界都不能抢在自己的流式帧前面
            self._flush_stream()
            if ch == ZC_EMIT:
                self._zcode_emit(payload)
            elif ch == ZC_ACT:
                self._zcode_act(*payload)
            elif ch == ZC_SUB:
                from . import v4hub
                v4hub.v4_sub_ingest(self.sid, payload[0], payload[1])
        except Exception:
            log.exception("接基座事件出错 sid=%s 通道=%s", self.sid, ch)

    def _zcode_emit(self, item):
        """翻译器给的一帧：数据帧走读线程同一个入口（记账、镜像、收口），其余是现成的信封。"""
        data = item.get("data") if item.get("kind") == "event" else None
        if isinstance(data, dict):
            timing = item.get("timing")
            self._dispatch_frame(data, extra={"timing": timing} if timing else {})
        else:
            self.emit(item)

    def _zcode_act(self, name, *args):
        """翻译器认出的会话动作。回合的起止只在这里发：要带回合号、管忙闲，不能当
        一条数据帧发出去。"""
        if name == "turn_start":
            self._zcode_turn_begin(args[0])
        elif name == "turn_stopped":
            self._zcode_turn_stopped()
        elif name == "turn_failed":
            self._zcode_turn_failed(*args)
        elif name == "idle":
            self._zcode_idle = True      # 基座报上一回合已收，下一条可以发了
        elif name == "lifecycle":
            self._zcode_lifecycle(*args)
        elif name == "subagent_started":
            self.note_sub_started(args[0])
        elif name == "subagent_result":
            self.note_sub_result(args[0])
        elif name == "bg_shell_started":
            env = args[0]
            self.note_bg_started(env.get("tid"), env.get("desc") or "",
                                 env.get("cmd") or "", env.get("t0") or 0,
                                 env.get("task_id") or "")
        elif name == "bg_shell_done":
            env = args[0]
            state = "completed" if env.get("ok") else \
                ("stopped" if env.get("stopped") else "failed")
            self.note_bg_done(env.get("tid"), state, env.get("brief"))

    def _zcode_turn_begin(self, origin):
        """基座开了一个回合。本条消息发送时声明的来源只给本条消息自己的那一条起跑：事件说它是
        用户说的（origin 是 userInput）才拿得到——超窗续接是用户口径发出去的，事件分不出它，
        得靠声明。基座自己开的回合（后台子代理完成的通知、子代理回话叫醒的）不碰声明，按事件的
        来源补置忙、开回合，它和用户发的回合一样照常收口。单槽已经被占着就开不了（基座在忙时
        嵌套开回合），声明与等着画的气泡都留着——前一个回合正常收口时替它开（见 _turn_end）。"""
        if not self.alive:
            return
        if self._turn_id:
            return
        if origin != "userInput" and self._pending_origin is not None:
            # 后台结果的起跑抢在本条消息的发送应答之前（或者落地之后、本条消息的起跑还没到）：
            # 不拿声明——拿了就把结果回合开成用户回合，本条消息的气泡落到别的回合里
            self._adopt_turn(origin)
            return
        declared, self._pending_origin = self._pending_origin, None
        self._adopt_turn(declared or origin)
        self._flush_pending_input()

    def _flush_pending_input(self):
        """把发送落地时留下的气泡画出来（那时回合的单槽被后台回合占着，画了会落进别人的回合）。"""
        pending, self._pending_input = self._pending_input, None
        if pending:
            self._announce_turn_input(*pending)

    def _zcode_turn_stopped(self):
        """基座报回合被取消（用户点了停止）：没有结论，按「已停止」收口。进程不死；
        只停前台这一个回合，后台子代理照跑。"""
        self._flush_stream()
        self.ask_withdraw(_ZCODE_ASK)
        with self._busy_lock:
            self.busy = False
        self._zcode_turn_close(stopped=True)

    def _zcode_turn_failed(self, brief, res):
        """回合以出错收场：结果帧照常记账（下游读 is_error 与原因），收口时把基座的
        原话带上；这一回合里没答的提问跟着撤掉。"""
        self._flush_stream()
        self._dispatch_frame(res, close=False)
        self.ask_withdraw(_ZCODE_ASK, why="failed")
        with self._busy_lock:
            self.busy = False
        self._zcode_turn_close(err=True, brief=brief)

    def _zcode_turn_close(self, **kw):
        """收口的公共几步：回合还在才留痕迹，不在就是终态事件抢先把回合收了。"""
        if kw.get("stopped") and self._turn_id is not None:
            self.emit({"kind": "interrupted", "text": INTERRUPTED_TEXT})
            _trace_append(self.sid, "interrupted", INTERRUPTED_TEXT)
        self._turn_end(**kw)

    def _zcode_lifecycle(self, state, last_error):
        """基座卸了这一条会话的运行时：进程还在、会话历史还在，下一条消息前会重新续上；
        出错的运行时说一声。"""
        if not self.alive:
            return
        log.info("ZCode 基座会话运行时状态变更 sid=%s session=%s state=%s err=%s",
                 self.sid, self.session_id, state, last_error)
        # 翻译器只在卸了 / 正在停 / 出错这三种状态上报动作，到这里就是运行时没了：在飞的子代理
        # 随之全停，下一条消息前会重新续上（_zcode_open 续上 / 建成时清回 False、记下新运行时的时刻）。
        # 子代理状态的判定链读它——基座卸了运行时之后目录也问不到，只凭「进程还活着」会把死了
        # 的画成在跑；续上之后靠新运行时的时刻当一代的锚点，旧条目照样翻不回在跑
        self._zcode_runtime_gone = True
        if state == "faulted":
            self.emit({"kind": "sysnote", "text": "ZCode 基座的会话运行时出错：%s"
                       % (last_error or state)})

    def _zcode_user_input(self, client, params, rid):
        """基座反向请求：模型要用户拍板（内置的 AskUserQuestion）。转成同一张提问卡片，
        等用户作答后把答案交回去；其余走这条通道的（计划审批、MCP 表单）宿主接不了，
        一律回绝——不回的话回合永远卡在这里，这一条没有超时。"""
        from .zcode_proto import USER_INPUT_DECLINED
        if client is None or client is not self._zc:
            return ("result", dict(USER_INPUT_DECLINED))
        tool = str(params.get("toolName") or "")
        questions = params.get("questions")
        if tool != "AskUserQuestion" or not isinstance(questions, list) or not questions:
            return ("result", {"action": "decline", "reason": "宿主不支持这一类交互：%s" % tool})
        req_id = _ZCODE_ASK + str(params.get("requestId") or rid)
        self.ask_open(req_id, _ask_title(params, questions), questions)
        answer = None
        end = time.time() + _ASK_WAIT_S
        while time.time() < end:
            time.sleep(_ASK_POLL_S)
            found, done, ans = self.ask_poll(req_id)
            if not found or (done and isinstance(ans, dict) and ans.get("_cancelled")):
                return self._zcode_unanswered(req_id)   # 被撤（回合停了/收口了）、被新的提问换掉
            if done:
                answer = ans
                break
        return self._zcode_answer(answer)

    def _zcode_unanswered(self, req_id):
        """提问没答就收场了：按它收场的原因给基座一个准确的说法。原因没登记过的按超时办。"""
        with self.ask_lock:
            why = (getattr(self, "_ask_retired", None) or {}).get(req_id)
        act, reason = _ZCODE_UNANSWERED.get(why or "", (None, None))
        if act is None:
            return self._zcode_answer(None)
        return ("result", {"action": act, "reason": reason})

    def _zcode_answer(self, answer):
        """把前端的答案（{问题原文: 选项}）包成基座的应答；等满时限没人答的回绝并说明原因。"""
        if isinstance(answer, dict) and answer:
            return ("result", {"action": "accept", "content": {"answers": answer}})
        # 超时文案按权限模式区分：confirm 下绝不能引导模型「自行继续」执行本该确认的写操作
        if self.permission == "confirm":
            reason = ("用户长时间未作答，未获得确认。不要执行任何会产生写入/修改/删除效果的"
                      "操作；改为说明需要用户确认什么，等待用户回复。")
        else:
            reason = "用户长时间未作答，请自行按最优方案继续，并在回复中说明你的选择。"
        return ("result", {"action": "decline", "reason": reason})

    def _launch_files_cleanup(self):
        """本对象上要是还挂着旧式启动覆盖文件（--settings，里面有这一家的密钥）的路径，
        删掉文件并清引用。现在的进程不带这种文件，这里只是兜底：挂上了就说明有人写过，
        不删就随每次死亡-复活泄漏一个。收进程与进程自然退出两条路都调。"""
        _p = getattr(self, "_launch_file_path", None)
        if _p:
            self._launch_file_path = None
            try:
                os.remove(_p)
            except Exception:
                pass

    def kill_proc(self, quiet=False):
        """收掉常驻进程、保元数据与事件缓冲（闲置回收 / 复活前清理 / 关会话用）。
        quiet=True 吞掉随之而来的「进程已结束」：会话内切模型重启进程是计划内动作，
        不该弹「会话进程已结束」吓人。进程已死透（收尾早已做过）时不设
        _suppress_exit——标志位无人消费会残留，吞掉下一次真正的意外退出。
        整体持 _start_lock：kill 是 revive 的前置清理，两段各自持锁会在间隙漏进
        并发 start（关进程的等待有上限，可入锁）。"""
        with self._start_lock:
            self.alive = False
            # 进程没了，网页转 PDF 的令牌跟着作废——不只 close() 要撤，
            # 闲置回收、切模型杀进程之后旧令牌也不能继续有效
            try:
                from src.doc import doc_tools as _dt
                _dt.revoke_token(self.sid, urgent=True)
                self._doc_token = None
            except Exception:
                pass
            with self._busy_lock:      # 锁序 _start_lock > _busy_lock（单向）
                self.busy = False
                self._sending = False
            self.bg_in_flight_clear()   # 进程没了=后台全灭，两张登记表同步清
            self._launch_files_cleanup()
            client = getattr(self, "_zc", None)
            if quiet and client is not None and client.alive:
                self._suppress_exit = True
            self.ask_cancel()       # 别让 MCP 侧的提问继续空转等
            self._zcode_idle = True
            self._pending_origin = None
            self._pending_input = None
            pending = []
            if client is not None:
                pending = self._zcode_drop(client)
        # 进程没了，它派出的子代理也都停了，等着吸收的插话也作废了。放在启动锁之外——那把锁里不碰投影
        for env in pending:
            self.emit(env)
        self._sub_finish_all()

    def _sub_finish_all(self):
        """进程没了，它派出的子代理随之全部停下，转写里不会再有它们的结论行：还没结稿的子投影当场结稿。
        计划内的结束（kill_proc）与意外死亡（读线程收尾）都走这里——两处都只认当代进程，不会重复推，
        也不会把新拉起的进程的子代理结稿。"""
        try:
            from . import v4hub
            n = v4hub.v4_sub_finish_all(self.sid)
            if n:
                log.info("会话进程结束，%d 个没结稿的子代理当场结稿 sid=%s", n, self.sid)
        except Exception:
            log.warning("子代理结稿失败 sid=%s", self.sid, exc_info=True)

    def _doc_env(self, env):
        """给 AI 子进程的环境加上文档运行时与内置技能：PATH 前置 docenv 与资源包
        里的工具、NODE_PATH、共享脚本的位置，以及网页转 PDF 要用的后端地址与本
        会话的令牌。只注入到这个子进程，不改系统 PATH。任何一步失败都不能挡
        会话启动。

        分成互相独立的三段，各自兜住——捆在一个 try 里时一段抛异常，令牌和环境
        整体跳过，AI 拿到的会话里 PATH、NODE_PATH、FC_DOC_ENV 全没有，却没人
        知道为什么：
          同步   测试身份下没给落点会主动拒绝（doc_tools.SyncRefused），是预期的
          令牌   经主进程登记——harness 在 worker 进程，校验令牌的路由在主进程
          环境   哪怕前两步都没成也照常注入
        抽成方法是为了能直接测（tests/test_doc_tools.py），不必真的拉起子进程。"""
        try:
            from src.doc import doc_tools as _dt
        except Exception:
            _dt = None
        if _dt is not None:
            try:
                _dt.sync_skills()
            except _dt.SyncRefused:
                pass                    # 测试身份：不写用户真实的技能目录
            except Exception as e:
                log.warning("内置技能同步失败：%s", e)
            try:
                _dt.push_sync_status(_dt.sync_status())
            except Exception:
                pass
            try:
                self._doc_token = _dt.register_token(self.sid) or None
            except Exception as e:
                log.warning("网页转 PDF 的令牌登记失败：%s", e)
                self._doc_token = None
            try:
                env.update(_dt.build_env(token=self._doc_token, base_env=env))
            except Exception as e:
                log.warning("文档运行时的环境注入失败：%s", e)
            # 主进程给的内部密钥只能留在 worker 自己手里，不能传给 AI 的脚本
            env.pop(_dt.SECRET_ENV, None)
        return env

    def close(self):
        # 会话关了，网页转 PDF 的令牌跟着作废，它名下的页面一并关掉
        try:
            from src.doc import doc_tools as _dt
            _dt.revoke_token(self.sid)
            self._doc_token = None
        except Exception:
            pass
        # 先取消泵重试链——close 后 3s 重试链到点会把已删会话的 inbox 回插+
        # sync_meta 复活进账本。cancel 后链即断，_run 到点也见 timer 被换不复活
        try:
            with self._inbox_lock:
                self._closed = True   # in-flight _run 的 revive/挂链闸
                if self._pump_timer:
                    self._pump_timer.cancel()
                    self._pump_timer = None
        except Exception:
            pass
        self.kill_proc()
        try:
            if getattr(self, "reader", None) and self.reader.is_alive():
                self.reader.join(timeout=1.0)
        except Exception:
            pass

    def _reconcile_vendor(self, notify=True):
        """会话用的方案已经不在了（被用户删了）→ 回到默认方案，并告诉用户：前端出一条分割线。
        返回被换掉的旧模型名，没换是 None。两处调用：发送前的配置检查（进程活着）、
        revive_if_dead（进程不在了的闲置会话）。
        notify=False：只改账（改 model/conn），不发帧不落盘——调用方持 _start_lock 时用来躲开
        锁内 emit（落盘 / 喂投影），出锁后自己调 _notify_vendor_swapped。"""
        _old_conn = (self.conn or "").strip()
        try:
            _swapped = _reconcile_model_with_live(self)
        except Exception:
            return None
        if _swapped and notify:
            self._notify_vendor_swapped(_swapped, _old_conn)
        return _swapped

    def _notify_vendor_swapped(self, swapped, old_conn=""):
        """_reconcile_vendor 改完账之后的告知（锁外）：分割线 + 落盘。"""
        try:
            from .claude_default import active_scheme_name
            _new_conn = active_scheme_name()
        except Exception:
            _new_conn = ""
        # 分割线写「方案-模型」：回落前后的方案各是哪家都写清楚
        _old = ("%s-%s" % (old_conn, swapped)) if old_conn else swapped
        _new = ("%s-%s" % (_new_conn, self.model)) if _new_conn else self.model
        self.emit({"kind": "model_switched",
                   "text": "%s → %s（这个会话用的方案已被删除，"
                           "回落默认方案）" % (_old, _new)})
        try:
            self.sync_meta()
        except Exception:
            pass

    def revive_if_dead(self, fresh=False, quiet=False, strict=False):
        """已死会话复活（有基座的会话号才续得上原上下文）。返回能否用。
        整体持 _start_lock 且锁内复查 alive（双检）——与 kill_proc 同锁原子，
        并发复活只允许一个 start() 胜出。
        fresh=True：没有 session_id 也起（没有可续的上下文，就开个新的）。给「配置
        变了、进程是我们自己 kill 的」那几处热更用——进程是我们杀的，就得由我们拉
        回来。接口层用户主动发消息的那几处不带：那是会话自己死的，没有上下文可续
        时如实报失效（不悄悄开一个新会话把消息发出去）。
        起不来的原因不吞：写日志、留在 revive_error 上。接口层对这一条路只回一句固定
        的「会话已失效」，所以不带 fresh 的复活（用户发消息、切回会话那几处）还往会话流
        里说一声，同一个原因只说一次。带 fresh 的几处在启动锁里调它，往会话流里发帧
        不与启动锁交叉，不说——启动时攒下的提示（flush_pending_notes）也留给它们出锁后说；
        随后用户一发消息就走到不带 fresh 的这一路。
        quiet：起不来也不往会话流里说（后台预起用）。strict 交给 start。
        闲置会话（进程不在了）先核一遍它用的方案还在不在：发送前那段配置检查只在
        进程活着时做，这里不核的话，拉起来的进程读全局 settings.json、命令行里却
        还带着已删方案的模型名。"""
        if not self.alive:
            self._reconcile_vendor()          # 锁外：emit 走事件投影，不与 _start_lock 交叉
        tell, ok = False, False
        with self._start_lock:
            if self.alive:
                ok = True
            elif self.session_id or fresh:
                try:
                    if strict:
                        self.start(strict=True)
                    else:
                        self.start()
                except Exception as e:
                    self.revive_error = str(e).strip() or type(e).__name__
                    log.warning("会话起不来 sid=%s：%s", self.sid, self.revive_error,
                                exc_info=not _start_error_spelled_out(e))
                    # 起不来：后台预起从此不再自动重试（warmup），直到方案表变了；用户发消息这一路
                    # 每次都照常再起
                    self._warm_failed = self._warm_gate()
                    tell = (not fresh and not quiet
                            and getattr(self, "_revive_told", None) != self.revive_error)
                    if tell:
                        self._revive_told = self.revive_error   # 说不说在锁里定，帧在锁外发
                else:
                    self.revive_error = self._revive_told = None
                    self._warm_failed = None
                    ok = True
        if tell:
            self.emit({"kind": "sysnote", "text": "会话进程拉不起来：%s" % self.revive_error})
        # 启动时攒下的提示（内置子代理的配置没应用上之类）在这里说。带 fresh 的几处调用方自己就在
        # 启动锁里（切模型、热更重开）：那里不发帧，由它们出锁后说
        if not fresh and not quiet:
            self.flush_pending_notes()
        return ok

    def _warm_gate(self):
        """失败那一刻的配置长什么样：方案表文件，加上这条会话选的模型与方案。后台预起起不来之后
        要等它们变了才再自动试——方案表里补回了它的模型、或者用户给它换了个模型，都算变了。"""
        from .launch_cfg import profiles_stamp
        return (profiles_stamp(), self.model or "", self.conn or "")

    def warmup(self):
        """用户刚打开一条历史还在旧转写里的会话（needs_migration）：后台把它起起来，顺带把历史带给
        基座（用户令「迁移放在首次打开会话的加载过程中完成」）。等用户打完字发消息时会话已经
        就绪，看不出这里多了一步；迁移比加载慢也不挡着看历史——完成之前回放照旧读旧转写。
        这一次带不成只记日志、会话原样留着：用户还没发消息，不替他把这条会话换成没有历史
        的新会话；下次发消息时前台再带一次，那时不成才另开并明说。
        只在进程不在时起；已经在起就不重复起。上一次预起失败之后不再自动起——否则用户在这条
        会话里每翻一页历史，后端就起一个基座进程重试迁移再收掉；直到方案表变了（revive_if_dead
        记下失败那一刻的样子）、或者用户发消息时前台起成过，才恢复自动预起。返回这次有没有起线程。
        这一趟是后台的：拿启动保护时给前台让路（_in_warmup_thread）——有别的会话正等着启动就晚一步，
        不让主动点开会话的用户排在历史迁移导入的后面。"""
        if self.alive or not self.needs_migration():
            return False
        failed = getattr(self, "_warm_failed", None)
        if failed is not None and failed == self._warm_gate():
            return False
        with self._warm_lock:
            if self._warming:
                return False
            self._warming = True
        threading.Thread(target=self._warmup_run, daemon=True, name="zcode-warmup").start()
        return True

    def _warmup_run(self):
        _warmup_thread.on = True
        try:
            self.revive_if_dead(quiet=True, strict=True)
        except Exception:
            log.warning("后台预起旧会话出错 sid=%s", self.sid, exc_info=True)
        finally:
            _warmup_thread.on = False
            self._warming = False

    # ---- 输入 ----
    def _is_remote_bot_session(self):
        """本会话是否机器人专属会话（远程通道，无人在场）。
        判定：机器人单例（可裁剪域）记着的 harness sid 就是本会话（controller 在但
        sid 对不上=GUI 会话，不能静默换会话）。"""
        try:
            hb = _capability.lookup("lanzi", "bot")
            ctl = hb._controller
            return bool(ctl and ctl._sid and ctl._sid == self.sid)
        except Exception:
            return False

    def _eff_model(self):
        """有效模型名——CLI 实报（live_model）优先于会话 model
        优先于 settings 默认。上下文窗口判定走这里：实报名才是真正在跑的模型
        （settings 名经网关映射后可能完全不同）。"""
        return self.live_model or self.model or available_models().get("default")

    def _tool_track(self, o):
        """记下主链这一次发出的后台 Bash 调用的命令摘要，按 tool_use id 记着，等 task_started 帧到了
        按 tid 补——真源就是 tool_use 输入（实测 task_started 帧不含 description，而这里的
        input.description 一直接着）；给它看的是前端的「N 个后台命令」胶囊。只记内存、零盘 IO。
        子代理事件不算。message 可能不是对象（legacy 形态是字符串）——自己兜住。"""
        if not isinstance(o, dict) or o.get("parent_tool_use_id"):
            return
        _om = o.get("message")
        blocks = _om.get("content") if isinstance(_om, dict) else None
        if not isinstance(blocks, list):
            return
        for b in blocks:
            if not (isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id")):
                continue
            name = str(b.get("name") or "")
            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
            if name != "Bash" or not inp.get("run_in_background"):
                continue
            _tid_tu = str(b.get("id") or "")
            _desc_tu = str(inp.get("description") or "")[:120]
            _cmd_tu = str(inp.get("command") or "")[:200]
            # 旧实例/测试构造（__new__ 不跑 __init__）缺属性时惰性补——
            # 与 _emit_task_mirror 里的处理一致
            if getattr(self, "_bg_tool_desc", None) is None:
                self._bg_tool_desc = {}
            self._bg_tool_desc[_tid_tu] = {"desc": _desc_tu, "cmd": _cmd_tu}
            if len(self._bg_tool_desc) > 256:   # 防无界增长
                self._bg_tool_desc.pop(next(iter(self._bg_tool_desc)))
            # 若 task_started **先于** tool_use 到达，登记那一刻取不到描述
            # （_bg_tool_desc 还是空，条目 desc 恒空、此后再无回填路径）。
            # 这里反查一次在飞的登记，命中就补上。
            _shell = (getattr(self, "_bg_shells", None) or {}).get(_tid_tu)
            if _shell is not None and not _shell.get("desc"):
                _shell["desc"] = _desc_tu
                _shell["cmd"] = _shell.get("cmd") or _cmd_tu

    def _note_task_notification(self, o):
        """<task-notification> 的 user 行 → 一条 sysnote（与转写重建同一判据 transcript._sysnote_of：
        去掉首尾空白、完整开闭标签对才认、截 8000 字）。实时只发这一种；其余注入行实时不产。"""
        if o.get("parent_tool_use_id"):
            return
        _om = o.get("message")
        if o.get("isMeta") or (isinstance(_om, dict) and _om.get("isMeta")):
            return      # 重建侧 isMeta 的纯文本走 skill-doc 弱化行，不算任务通知
        c = _om.get("content") if isinstance(_om, dict) else None
        if isinstance(c, str):
            text = c
        elif isinstance(c, list):
            text = "".join(b.get("text", "") for b in c
                           if isinstance(b, dict) and b.get("type") == "text")
        else:
            return
        _sn = _sysnote_of(text, "")
        if _sn and _sn.get("kind") == "task-notification":
            self.emit({"kind": "sysnote", "text": _sn["text"]})

    def _autorenew_on_overflow(self, text, image_paths, file_paths,
                               used, mwin, eff_model):
        """超窗自动续命（仅机器人这类远程无人在场会话）。
        旧会话上下文已超当前模型窗口（切 API 方案模型变小所致）——拒发的话
        手机侧永远收不到回复。做法：导出旧对话主干注入新会话首条消息，
        self 改指新 claude session_id（对外 sid 不变，用户无感），
        再把本条消息作为正常轮次发出。返回 True=已续命并已发送。
        失败路径返回 False 走原有拒发提示（别把用户消息吞了）。
        后台任务在跑时不续命：换代要 kill 旧进程，子代理全陪葬（用户令「子代理后台
        执行时，主会话不能被杀导致子代理无法正常返回」）——等它们跑完再试。"""
        if self.bg_busy():
            return False
        try:
            from src.harness.claude_sessions import export_session_transcript
            lines, _cwd = export_session_transcript(self.session_id)
        except Exception:
            return False
        if not lines:
            return False   # 导不出历史（文件没了/空）→ 没有可迁移的东西
        # 历史注入首条消息：远超窗口的完整历史没法塞，按轮次收尾的对话主干
        # 足够新会话延续任务记忆。角色对齐精简格式，长块截断防超窗复发。
        parts = []
        for ln in lines:
            role = {"user": "用户", "assistant": "助手",
                    "tool": "（工具）", "system": "（摘要）"}.get(ln.get("role"), "（其他）")
            parts.append("%s：%s" % (role, (ln.get("text") or "").strip()))
        hist = "\n".join(parts)
        # 旧历史压缩到新窗口的 ~60%（给回复/工具留余量），超长从头截断保最近
        budget = int(mwin * 0.6)
        if len(hist) > budget:
            hist = "……（更早历史已截断）\n" + hist[-budget:]
        old_title = self.title
        # 换新 claude 会话：杀旧进程（元数据保留）、清 session_id 全新 start。
        # 不能走 revive_if_dead——它要求 session_id 非空（--resume 语义），
        # 这里恰恰是开新会话，必须裸 start。
        # 旧 session_id 记入血统链——transcript_for 按链串接历代 jsonl，历史回放
        # 不丢（用户铁律「重开可以，回放不能丢」）。kill+换代+start 整体持
        # _start_lock：对象已发布进 _sessions，锁外间隙并发 revive_if_dead 会双 Popen
        with self._start_lock:
            if self.bg_busy():
                return False     # 入口检查到拿锁之间刚登记后台任务：不杀
            self.kill_proc(quiet=True)
            if self.session_id:
                self.lineage = list(getattr(self, "lineage", None) or []) + [self.session_id]
            self._note_context_reset()      # 换了会话，旧会话的读数不再说明此刻的上下文有多大
            self.session_id = None
            self.title = None           # 让首条真实消息重新定标题
            try:
                self.start()
            except Exception as e:
                log.warning("超窗续命：新会话启动失败 %s", e)
                return False
        seed = (RENEW_NOTE_PREFIX + "，自动重开。以下是此前"
                "对话历史记录，请据此延续原有任务脉络：\n\n%s\n\n[系统] 历史结束。"
                % hist)
        ok, err = HarnessSession.send_message(self, seed)
        if not ok:
            log.warning("超窗续命：历史注入失败 %s", err)
            return False
        # 等注入轮完成再发用户本条（不并发写 stdin）
        deadline = time.time() + 600
        while time.time() < deadline and self.busy:
            time.sleep(1)
        if self.busy:
            return False   # 注入轮 10 分钟没跑完，放弃（消息原样走拒发）
        self.title = old_title or self.title
        self.sync_meta()
        # 续命位点：调用方（HikLink _run_cmd）据此把等待基准挪到用户本条
        # turn——注入轮的 result 不算数，否则推空「没有文本回复」
        self.renewed_at = self._seq
        ok, err = HarnessSession.send_message(self, text or "", image_paths, file_paths)
        if not ok:
            log.warning("超窗续命：重发用户消息失败 %s", err)
            return False   # 用户消息没发出去 → 走拒发提示，别静默吞
        return True

    def send_message(self, text, image_paths=None, file_paths=None,
                     cmd=None, skip_capacity=False):
        """发消息：文本 + 可选图片与文件路径（都作为路径附录给，模型用读文件的工具看）。
        返回 (ok, err)。

        skip_capacity=True：跳过容量判定。仅供**已按安全余量裁剪过转写**的
        调用方使用（/rescue 的自动续跑）。注意裁剪不会改变 _session_ctx_used
        的读数（它取 jsonl 尾部最后一条 assistant usage），不跳过的话
        「越需要救援的场景越救不回来」。"""
        # 发送前的容量判定（用户拍板：跨方案不按方案名硬拦，只按上下文容量）——
        # 1M 会话切到小窗方案后发消息必 400 prompt is too long（实测
        # 267112 > 262144），拦在发送前并给出路。3% 余量：prompt 除历史外还有
        # system/工具定义等固定开销；/compact 后 _session_ctx_used 撞压缩边界
        # 归零，即可继续发。规则：
        #   · 小窗会话 → 切大窗方案：永远放行（容量只增不减）；
        #   · 大窗会话 → 切小窗方案：已用 ≤ 小窗安全线则放行，超了才拦；
        #   · 判定用当前方案窗口现算，不信"会话创建时的方案名"（方案名
        #     相同的两个方案窗口也可能不同；方案名不同的也可能一样大）。
        # 老会话（升级前无 scheme 标记）同样只走容量判定，天然兼容。
        try:
            eff_model = self._eff_model()
            if _should_run_capacity_check(eff_model, self.session_id, skip_capacity):
                used, _w, _c = _session_ctx_used(self)
                # 窗口走候选链（配置名后缀优先）——实报裸名无 [1M] 信息，
                # 单看它 1M 会话会被判成 256K 误拒（用户实锤）
                mwin = _session_ctx_window(self)
                # 跨方案判定用**当前方案**的窗口，不回落 last_result 实报
                # （那是旧方案旧网关报的，切方案后不成立）
                _lwin = live_ctx_window(self) or mwin
                # 处置判据抽成 _capacity_verdict：纯函数，测试直接喂值验行为。
                _verdict = _capacity_verdict(
                    used, _lwin, text, self._is_remote_bot_session(), True)
                if _verdict == "renew":
                    if self._autorenew_on_overflow(text, image_paths, file_paths,
                                                   used, _lwin, eff_model):
                        return True, None
                    # 续命失败：落回容量拦截（别把用户消息静默吞了）
                _cap = _scheme_capacity_block(self, used, _lwin, text)
                if _cap:
                    return False, _cap
                # 这里不加第二段拦截：_over 与 _scheme_capacity_block 的最后一条
                # 判据是同一条线（used >= int(win*0.97)），非 /compact 时上面必先
                # return；唯一逃过的是 _lwin<=0 的病态态（0K 窗口文案），那种情况
                # 更该放行而不是拒发——两套口径并存只会日后漂移。
        except Exception:
            pass   # 检测自身失败不拦发送（读不到用量时维持原行为）
        # 进程活着、空闲：发送前核一遍引导词与配置有没有变（_reload_before_send）
        if self.alive and not self.busy:
            _stale = self._reload_before_send()
            if _stale:
                return False, _stale
            # 启动那一段攒下的提示（启动锁里不能往会话流发帧），到这儿说
            self.flush_pending_notes()
        client = getattr(self, "_zc", None)
        if client is None or not self.alive:
            return False, "会话进程已退出"
        # CAS + 发消息整体入 _busy_lock——否则检查与置位之间仍可换线程（两条消息
        # 交叠发进同一个回合）。busy_since 随置位（被拒的并发 send 不再重置
        # 在飞回合的前端计时基准）。per-session 锁，跨会话零影响。泵改造后已无
        # 持锁重入路径，RLock 保守保留——勿依赖重入语义新增持锁调用
        with self._busy_lock:
            if self.busy:
                return False, "AI 正在回复中，请稍候"
            self.busy = True
            self.busy_since = int(time.time() * 1000)   # 处理计时起点（前端切会话回来显示真实已跑时长）
            full_text = _message_text(text, image_paths, file_paths)
            if not full_text:
                self.busy = False
                return False, "消息为空"
            # 回合起跑事件可能抢在发送的应答之前到：先把这一回合的来源记下，
            # 那一刻开回合用的是它，而不是按事件猜的
            self._zcode_idle = False
            self._sending = True        # 到回合开起来为止，这一段里点的停止要等它（_stop_async）
            self._pending_origin = ("renew" if (text or "").lstrip().startswith(RENEW_NOTE_PREFIX)
                                    else "userInput")
            self._pending_input = None  # 上一条等自己起跑的气泡不再等（它等不到了）
            sent_turn = self._turn_id   # 发送之前就占着槽的那一个（没有就 None）
        # ---- 锁外发给基座 ----
        # 基座不读 stdin 时写管道会无限阻塞——发发生在 _busy_lock 内会把锁永久钉死：
        # interrupt / kill / rewind / close 全部排队挂起。锁外发：kill 可及，发失败
        # 回滚 busy。busy 已占位，并发 send 在锁内即被「正在回复中」挡下，语义不变
        ok, err = self._zcode_send(client, full_text)
        if not ok:
            with self._busy_lock:
                self.busy = False
                self._sending = False
            self._pending_origin = None
            return False, err
        with self._busy_lock:
            self.last_active = int(time.time() * 1000)
            _renew = (text or "").lstrip().startswith(RENEW_NOTE_PREFIX)
            if (self._turn_id is not None and self._turn_id != sent_turn
                    and self._pending_origin is not None):
                # 发送在途期间被基座自己开的回合占了位（后台结果抢跑，见 _zcode_turn_begin）：本条
                # 消息的回合排在它后面。单槽被占现在开不了，开了气泡也落进别人的回合——声明与
                # 气泡都留着，等本条消息自己的起跑事件到了一起办。只认在途期间新开的那个回合：
                # 收进程之后旧回合号不清，发送之前就在的那个不算占位
                self._pending_input = (text, _renew, image_paths, file_paths, cmd)
                self._sending = False
                if not self.title and text:
                    self.title = re_title(text)
                    self.sync_meta()
                return True, None
            # 消息交出去即回合起跑（turn_started 先于 user_echo/renew，
            # 信封 turn 字段从本回合第一条事件起生效）。开回合时声明来源：
            # 超窗续接的回合自成一段，不并进上一个用户回合（用户拍板「独立回合，带来源头」）
            self._turn_start("renew" if _renew else "userInput")
            # 声明值到这儿用完了就清：留着的话，之后基座自己开的回合（后台叫醒的）会错拿成
            # userInput（发送被接受却没等到起跑事件时，起跑事件那一头取不走它）
            self._pending_origin = None
            self._sending = False       # 回合开起来了：之后的停止走「等终态」那一路
            # 首条消息定标题（微信式：会话标题=首句）
            if not self.title and text:
                self.title = re_title(text)
                self.sync_meta()
            self._announce_turn_input(text, _renew, image_paths, file_paths, cmd)
        return True, None

    # ---- 发送前后的几步（都抽出来是为了能直接测，不必起进程）----

    def _reload_before_send(self):
        """进程活着、空闲：发送前核一遍引导词与配置有没有变，变了就重启进程换新
        （续同一个会话，上下文保留），本条消息照常发。返回要报给用户的错误；
        None = 可以接着发。"""
        # 后台任务在跑时不重启进程（用户令「子代理后台执行时，主会话不能被杀导致子代理
        # 无法正常返回」）：热更是 kill+resume，一杀后台任务全陪葬——等它们跑完（bg_busy
        # 落）后的下一条消息再换，本条消息先照常发进旧进程。每一处 kill 前都在 _start_lock
        # 内复检 bg_busy（判定与拿到锁之间读线程可能刚登记了后台任务）。
        # 引导词过期热更——指令文件是启动时写的，代码升级后活会话仍揣旧词。
        if self.bridge_fp is not None and _bridge_fp() != self.bridge_fp:
            with self._start_lock:
                if self.bg_busy() or self.busy:
                    return None      # 后台在跑/正在回复：跳过，下一条消息再换
                self.kill_proc(quiet=True)
                ok = self.revive_if_dead(fresh=True)
            self.flush_pending_notes()
            return None if ok else "会话进程已退出（引导词已更新，请重发）"
        try:
            plan = self._zcode_plan()
        except Exception:
            return None          # 探测失败不产生副作用
        fp_now = plan["fp"] if plan is not None else None
        if not fp_now:
            return None          # 读不到：整段跳过，不落盘
        if fp_now == self._env_fp:
            return None
        first = self._env_fp is None
        if first:
            # 启动那一刻没记下指纹（那时读不到方案）：补记 + 重启一次自证配置——
            # 不重启的话进程可能是揣着旧密钥起的，之后指纹恒等，401 永远暴露不出来
            log.info("配置指纹首次落定，重启进程自证配置")
        else:
            log.info("会话配置已变，重启进程换新配置")
        _swapped, _old_conn = None, ""
        with self._start_lock:
            if self.bg_busy() or self.busy:
                # 跳过重启时不写指纹：写了之后下一条消息指纹恒等，热更永不触发；
                # 也先不 reconcile / 改 scheme——进程还没换，先改徽章会与实跑进程不符
                return None
            self._env_fp = fp_now
            if not first:
                # 唯一还要动模型的情况：会话用的方案已被删除 → 回落默认方案。
                # 锁内只改账；分割线 emit 在锁外（锁内 emit 会拖住要拿 _start_lock 的路径）
                _old_conn = (self.conn or "").strip()
                _swapped = self._reconcile_vendor(notify=False)
            self.kill_proc(quiet=True)
            ok = self.revive_if_dead(fresh=True)
        if _swapped:
            self._notify_vendor_swapped(_swapped, _old_conn)
        self.flush_pending_notes()      # 锁外：上一行在启动锁里，攒着的提示由这里说
        if not ok:
            return "会话进程已退出（API 配置已重新加载，请重发）"
        # scheme = 会话此刻实际在跑的方案名（会话卡徽章用）
        _now_name = (self._launch or {}).get("name")
        if _now_name and _now_name != self.scheme:
            self.scheme = _now_name
        self.sync_meta()
        return None

    def _zcode_send(self, client, full_text):
        """把消息交给基座。返回 (ok, err)。发消息解除斜杠命令留下的静默，静默期里攒下的提示
        在交给基座之前补说（flush_pending_notes）。"""
        self._mute_until_send = False
        self.flush_pending_notes()
        _res, err = self._zcode_submit(client, full_text)
        return (True, None) if err is None else (False, "发送失败：%s" % err)

    def _zcode_submit(self, client, content):
        """把一条内容交给基座（消息与斜杠命令同一通道），只管到「收下了」。回合刚收尾时它那头的
        活动锁可能还没释放，紧接着发会被拒——等它报了「可以发」再试，有限次。会话的运行时被
        基座卸了（闲置太久）就重新续上再发一次。返回 (基座的应答, 最后一次的异常)：应答不是
        None 就是收下了——收下了不等于执行了，执行结果在随后那一回合的事件里。"""
        last, reopened = None, False
        for _ in range(_SEND_TRIES):
            try:
                return client.call("session/send", {"sessionId": self.session_id, "content": content}), None
            except Exception as e:
                last = e
                code = getattr(e, "code", None)
                if code == -32004 and not reopened:
                    reopened = True
                    self._zcode_reopen(client)
                    continue
                if code != -32010:
                    break
                self._zcode_wait_idle(client, _SEND_WAIT_S)
        return None, last

    def zcode_command(self, text):
        """往基座发一条斜杠命令、等它执行的结果（回退用）。session/send 应答的只是「收下了」，
        命令执行成没成写在它那一回合的终态事件里，所以等的是那个事件。这一条在基座那头算一个
        回合，从发出到下一条消息之前基座推的事件都不进会话流——界面上回退之后不该多出一条
        「已回退」的回复，被回退掉的后台任务的收尾通知也不该再冒出来。
        返回 (ok, 回应文本或原因)；没执行成时取消静默，静默期里攒下的提示跟着补说。"""
        with getattr(self, "_command_lock", None) or _NOLOCK:
            return self._zcode_command_locked(text)

    def _zcode_command_locked(self, text):
        client = getattr(self, "_zc", None)
        if client is None or not self.session_id:
            return False, "会话进程不在"
        done = threading.Event()
        self._command_done, self._command_result = done, None
        self._mute_until_send = True
        ok = False
        try:
            res, err = self._zcode_submit(client, text)
            if err is not None:
                return False, _brief_of(err)
            if isinstance(res, dict) and res.get("accepted") is False:
                return False, str(res.get("reason") or res.get("error") or "基座没收下这条命令")
            if not done.wait(_COMMAND_WAIT_S):
                return False, "基座没有报这条命令的结果"
            ok, why = self._command_verdict()
            return ok, why
        finally:
            if not ok:
                self._mute_until_send = False
                self.flush_pending_notes()      # 静默期里攒下的提示，解除后补说

    def _command_verdict(self):
        """命令那一回合的终态 → (ok, 回应文本或原因)。"""
        kind, p = self._command_result or ("", {})
        if kind == "turn.failed":
            err = p.get("error") if isinstance(p.get("error"), dict) else {}
            return False, str(err.get("message") or err.get("underlyingErrorMessage") or "命令没执行成功")
        if kind != "turn.completed":
            return False, "基座进程在命令执行中间退出了"
        rt = str(p.get("resultType") or "success")
        text = str(p.get("response") or "").strip()
        if rt == "success":
            return True, text
        return False, text or "命令没执行成功（%s）" % rt

    def _zcode_reopen(self, client):
        """基座卸了这一条会话的运行时：重新续上（库里连会话都没了就照续会话被拒的办法开一个新的）。
        续会话会让基座重新给这条会话建运行时——它又读一遍共享的子代理状态文件，而盘上现在是最后
        一个建运行时的会话的投影。所以照起进程那一段的规矩：先把文件换成这条会话的、拿着锁续，续上
        了再放（_subagent_state_scope）。方案取这个进程启动时那一份：重续用的参数（_zcode_prepared）
        就是按它备的，发送前的配置检查又保证它还是现值。这一段不在启动锁里：启动保护留下的提示
        交给 flush_pending_notes 说——经斜杠命令来的那一次正处在静默期，攒着，解除后补说。
        续不上不抛——调用方会拿到发送失败的原始原因。"""
        prepared = getattr(self, "_zcode_prepared", None)
        if prepared is None:
            return
        scope = None
        try:
            prof = (getattr(self, "_launch", None) or {}).get("profile")
            with self._subagent_state_scope(prof) as scope:
                self._zcode_scope = scope
                try:
                    self._zcode_open(client, prepared)
                finally:
                    self._zcode_scope = None
        except Exception:
            log.warning("重新续上会话失败 sid=%s", self.sid, exc_info=True)
        if scope is not None and scope.error:
            self._note(scope.error)
        self.flush_pending_notes()

    def _zcode_wait_idle(self, client, timeout):
        """等基座报「上一回合已收」。进程换了、死了，或等满时限就返回，调用方自己看。"""
        end = time.monotonic() + timeout
        while not self._zcode_idle and time.monotonic() < end \
                and client is getattr(self, "_zc", None) and client.alive:
            time.sleep(0.05)

    def _announce_turn_input(self, text, renew, image_paths, file_paths, cmd):
        """消息已经交给进程：按它是哪一种发这一回合开头的事件。超窗续命的 [系统] 历史注入不推原文——
        几十万 token 刷满消息流（用户定调"后台化"），改推 renew 分割线事件，前端一行带过；
        用户的消息照常回显。"""
        if renew:
            rounds = sum(1 for _ln in text.splitlines()
                         if _ln.startswith(("用户：", "助手：")))
            self.emit({"kind": "renew", "text": renew_turn_text(rounds)})
        else:
            self.emit({"kind": "user_echo", "text": text or "",
                       "images": list(image_paths or []), "files": list(file_paths or []),
                       "cmd": cmd or ""})   # overlay 对账锚（前端 store reconcile）

    def _v4_command(self, cmd_type, payload):
        """往基座的命令面发一条命令，返回它的应答。基座没应答、断了线都抛出来，怎么翻译给用户由调用方定；
        基座收下了回 status=accepted，没收下回 status=rejected / failed 并带 reasonCode。"""
        import uuid as _uuid
        client = getattr(self, "_zc", None)
        if client is None or not self.alive or not self.session_id:
            raise RuntimeError("基座不在运行")
        return client.call("v4/command", {
            "workspace": {"workspacePath": self.cwd, "workspaceKey": self.cwd},
            "commandId": str(_uuid.uuid4()), "clientId": _CMD_CLIENT,
            "sessionId": self.session_id, "type": cmd_type, "payload": payload,
            "issuedAt": int(time.time() * 1000),
        }, timeout=_CMD_TIMEOUT_S)

    def stop_handles(self):
        """此刻停得了的后台工作：本次运行派出的后台子代理（代理号）与基座给了号的后台命令（调用号）。
        别的停不了——停止命令要凭基座给这一次执行的号，号只在登记表里；前端照这份清单决定画不画停止键。"""
        subs = sorted({str(v.get("task_id") or "") for v in dict(getattr(self, "_bg_tasks", None) or {}).values()
                       if v and v.get("task_id") and v.get("exec_id")})
        shells = sorted(k for k, v in dict(getattr(self, "_bg_shells", None) or {}).items()
                        if (v or {}).get("task_id"))
        return {"subagent": subs, "bash": shells}

    def stop_work(self, kind, ident):
        """停一个后台子代理 / 一条后台命令（用户令「后台任务或者子代理都要有专门的停止，让用户能够按需
        停下来」）。主停止只停前台，后台工作要靠这里。只停得了本次运行派出的：停止命令要凭基座给这一次
        执行的号，登记表里有。
        在跑还是结束始终以基座为准，这里不合成终态：基座收下之后由它推终态事件；基座回「它已经不在
        跑了」的那一种说明它的终态事件早来过或者丢了，只把登记摘掉。两条路上都让读模型紧跟的那一次
        查询去问目录（poke_catalog）——面板上那一行由目录挪到已结束，停止键跟着清单消失。
        返回 (ok, err, note)：基座说它已经停了也按成功回、note 带一句——用户要的结果已经在了。
        ident：子代理给代理号（调用号也认），后台命令给调用号。"""
        kind = str(kind or "").strip()
        ident = str(ident or "").strip()
        key = None
        if kind == "subagent":
            # 同一个代理号在表里有两条（上一轮的终态事件丢了、之后又被续派）时取最新的那条：旧的说的是
            # 上一轮的执行，拿它的号去停基座回「不在跑」，在跑的那一轮却没停。有执行号的优先
            hits = [(k, v) for k, v in dict(getattr(self, "_bg_tasks", None) or {}).items()
                    if v and (k == ident or v.get("aid") == ident or v.get("task_id") == ident)]
            if not hits:
                return False, "这个子代理停不了：只有本次运行派出的后台子代理才有停止的凭据", None
            key, row = max(hits, key=lambda kv: (bool(kv[1].get("exec_id")),
                                                float(kv[1].get("t0") or 0)))
            if not (row.get("task_id") and row.get("exec_id")):
                return False, "基座没给这个子代理的执行号，停不了", None
            cmd_type, payload = "stopSubagent", {"taskId": row["task_id"], "executionId": row["exec_id"]}
        elif kind == "bash":
            key, row = ident, (getattr(self, "_bg_shells", None) or {}).get(ident)
            if row is None:
                return False, "这条后台命令不在运行", None
            if not row.get("task_id"):
                return False, "基座没给这条后台命令的号，停不了", None
            cmd_type, payload = "cancelBackgroundWork", {"workId": row["task_id"]}
        else:
            return False, "不认识要停的东西", None
        try:
            ack = self._v4_command(cmd_type, payload)
        except Exception as e:
            return False, "基座没应答（%s）" % e, None
        ack = ack if isinstance(ack, dict) else {}
        status = str(ack.get("status") or "")
        code = str(ack.get("reasonCode") or "")
        if status == "accepted":
            self._catalog_poke()
            return True, None, None
        if code.endswith("not_running") or code.endswith("not_found"):
            table = self._bg_tasks if kind == "subagent" else getattr(self, "_bg_shells", None)
            if table is not None:
                table.pop(key, None)
            self._catalog_poke()
            return True, None, "它已经停了"
        words = str(ack.get("message") or "")
        return False, ("%s：%s" % (code, words) if code and words else
                       words or code or status or "没说原因"), None

    def _catalog_poke(self):
        """停止命令有了结果（收下 / 已经停了）：让这一条会话的读模型下一次查询一定去问目录。"""
        from .subagent_readmodel import poke_catalog
        poke_catalog(self.sid)

    def steer_message(self, text):
        """插话：回合进行中把一段纯文本交给当前回合，基座在下一次调模型前吸收它，不开新回合。
        返回 (ok, err, how)：how="steer" 基座收下了（条目随后由 steer 事件画出，不在这里出——
        应答与那条事件谁先到没有保证）；"queue" 基座没收下、已改排进本工程的队列（err 带原因，
        这一回合结束后发出）；None 什么都没发（err 是原因）。
        只收纯文本、只对活着的忙碌会话：基座的命令面空闲时会要求处置它自己那套挂起队列，本工程
        不碰那套队列（排队只走 _inbox）；斜杠命令不从这里走（它有自己的通道 zcode_command）。
        那套挂起队列有一个来历就是插话：回合被停止时没吸收的插话，基座把它们改投进自己的队列并
        挂起、不发任何 steer 事件（本工程只按「没插入」画，那条文本从此躺在基座的队列里，这里看不见
        也发不出去）。基座为什么没收下（没有活动回合、这一回合不可插话、队列挂起…）不猜，原话带给出。"""
        text = str(text or "").strip()
        if not text:
            return False, "消息为空", None
        if text.startswith("/"):
            return False, "斜杠命令不能插话，等这一回合结束再发", None
        client = getattr(self, "_zc", None)
        if client is None or not self.alive or not self.busy or not self.session_id:
            return self._steer_fallback(text, "当前没有进行中的回复")
        try:
            ack = self._v4_command("sendText", {
                "text": text, "requestedDelivery": "guide"})
        except Exception as e:
            return self._steer_fallback(text, "基座没应答（%s）" % e)
        ack = ack if isinstance(ack, dict) else {}
        if str(ack.get("status") or "") == "accepted":
            return True, None, "steer"
        # 理由码与人话都带上：码稳定、方便对着查，话给人看
        code, words = str(ack.get("reasonCode") or ""), str(ack.get("message") or "")
        why = ("%s：%s" % (code, words) if code and words else
               words or code or str(ack.get("status") or "") or "没说原因")
        return self._steer_fallback(text, why)

    def _steers_drop(self):
        """翻译器里还等着吸收的插话全部翻成「没插入」，返回这些信封（回合收口的汇点 _turn_end 调，先于
        终态帧；摘客户端时 _zcode_drop 也调）。基座丢弃它们时不发事件，不经基座终态的收场也没有人来
        翻——不翻的话条目永远写着「等下一次调模型」。这里在会话线程上跑，不经翻译器的输出队列
        （那个归协议读线程，从别的线程取会把读线程还没取走的输出一并拿走）。翻不成当没有：这只是
        条目的收尾，不许挡住终态帧、不许挡住摘客户端。"""
        tr = getattr(self, "_ztr", None)
        if tr is None:
            return []
        try:
            return tr._drop_waiting_steers()
        except Exception:
            log.exception("作废等待中的插话失败 sid=%s", self.sid)
            return []

    def _steer_fallback(self, text, why):
        """基座没收下插话：改排进本工程的队列，原因原话带上。已删除的会话不排——排了也没有人来发，
        只往账本里写。"""
        if self._closed:
            return False, "会话已删除", None
        self.queue_admit(text)
        return True, "这条插话没被接受（%s），已改为排队，这一回合结束后发出" % why, "queue"

    def interrupt(self):
        """中断当前回复：请基座停掉这一回合，进程不死、会话接着用；基座不听才收掉进程
        （事件缓冲保留，下次发送自动复活续上下文）。用户点「停止」与队列的「立即发送」
        都走这里。"""
        if not self.alive or not self.busy:
            return False, "当前没有进行中的回复"
        stopping = getattr(self, "_zc", None) is not None
        threading.Thread(target=self._stop_async if stopping else self._interrupt_async,
                         daemon=True).start()
        return True, None

    def _stop_async(self):
        """请基座停掉当前回合，等它把「已取消」的回合终态推回来——收口由那条事件驱动
        （见 _zcode_turn_stopped）。只停前台这一个回合：后台子代理照跑，要停它们走各自的停止。
        一种情形不等终态、当场收进程：消息还在路上时点的停止（这一拍多半发在回合起跑之前）。
        等不到终态也一样收：中断必须停。"""
        client = getattr(self, "_zc", None)
        if client is not None:
            self._zcode_stop_call(client)
            if self._wait_send_settled():
                # 停止点落在「消息还在路上」那一段：实跑里 send 的应答比 turn.started 早到
                # 几十毫秒，落地之后补一拍也未必赶得上回合起跑。回合开起来了（或者发送
                # 卡着没落地）就收进程；发失败的没有回合可停，什么都不用做
                if self._turn_id is not None or self._sending:
                    self._interrupt_async()
                return
            end = time.monotonic() + _STOP_WAIT_S
            while self._turn_id is not None and client.alive and time.monotonic() < end:
                time.sleep(0.05)
            if self._turn_id is None:
                return                # 已经按「已停止」收口了
        self._interrupt_async()

    def _zcode_stop_call(self, client):
        try:
            client.call("session/stop", {"sessionId": self.session_id}, timeout=10.0)
        except Exception:
            log.warning("请基座停掉回合没发出去 sid=%s", self.sid, exc_info=True)

    def _wait_send_settled(self):
        """消息还在交给基座的路上时等它落地（回合开起来，或者发失败回滚）。返回 True =
        等过发送在途这一段。等满时限它还没落地就不等了——调用方往下走会收掉进程。"""
        if not self._sending:
            return False
        end = time.monotonic() + _SEND_SETTLE_S
        while self._sending and time.monotonic() < end:
            time.sleep(0.02)
        return True

    def _interrupt_async(self):
        # 收掉进程的中断（基座不听「停」的时候）：回合当场按「已停止」收尾
        self.kill_proc()
        # 回合还在才留中断痕迹：终态事件抢先把回合收了的话，再发就是多一条标记
        if self._turn_id is not None:
            self.emit({"kind": "interrupted", "text": INTERRUPTED_TEXT})
            _trace_append(self.sid, "interrupted", INTERRUPTED_TEXT)   # 痕迹持久化（重启后回放可见）
        self._turn_end(stopped=True)

    # ---- durable 输入账本 ----
    def queue_admit(self, text, image_paths=None, file_paths=None, eid=None):
        """busy 期输入入队（服务端真源）。事件流同步 input_admitted，前端
        队列 UI 与本地状态由事件驱动——连接在别的设备也能看到同一条队列。
        eid：客户端预生成 id（POST 与 SSE 事件赛跑的防双画锚点），合法即
        采用；缺省/非法由服务端发号。"""
        import uuid as _uuid
        if not (isinstance(eid, str) and 6 <= len(eid) <= 32
                and all(c in "0123456789abcdefghijklmnopqrstuvwxyz"
                        for c in eid.lower())):
            eid = _uuid.uuid4().hex[:12]
        with self._inbox_lock:         # 纯叶锁：只改内存，emit/sync_meta 在锁外。
            # gen 读取随 append 同临界——锁外构造时 bump 插中间会让条目挂旧代
            # 成永不泵发的僵尸
            entry = {"id": eid,
                     "text": text or "",
                     "images": [str(p) for p in (image_paths or [])],
                     "files": [str(p) for p in (file_paths or [])],
                     "gen": self._gen, "ts": int(time.time() * 1000)}
            self._inbox.append(entry)
        self.emit({"kind": "input_admitted", "id": entry["id"],
                   "text": (text or "")[:200], "gen": self._gen,
                   "att": len(entry["images"]) + len(entry["files"]),
                   "queue": self._inbox_user_view()})   # 全量快照（A 区队列投影驱动）
        self.sync_meta()
        return entry["id"]

    def _inbox_user_view(self):
        """给前端的队列视图：账本里每一条的拷贝（调用方在别的线程用，不共用条目对象）。"""
        with self._inbox_lock:
            return [dict(e) for e in self._inbox]

    def queue_list(self):
        return self._inbox_user_view()

    def _inbox_snapshot(self):
        """to_meta 用的队列快照。to_meta 在 _meta_lock 下嵌套取 _inbox_lock——
        锁序 _meta_lock > _inbox_lock 单向，合法短临界。快照与 gen 合一单临界：
        两段锁间穿插 bump 会落盘 {gen: N+1, inbox: [旧代条目]}，重启恢复出永不
        泵发的僵尸条目。"""
        with self._inbox_lock:
            return [dict(e) for e in self._inbox], self._gen

    def queue_discard(self, eid, reason="user"):
        found = False
        with self._inbox_lock:
            for i, e in enumerate(self._inbox):
                if e.get("id") == eid:
                    self._inbox.pop(i)
                    found = True
                    break
        if found:
            self.emit({"kind": "input_discarded", "id": eid,
                       "reason": reason, "queue": self._inbox_user_view()})
            self.sync_meta()
        return found

    # 泵延迟做成类属性：测试覆写实例属性即可秒级驱动泵链路，不必真等 800ms
    _PUMP_DELAY = 0.8     # 回合终结 → 泵发首条的留窗（result 收尾/用户中断）
    _PUMP_RETRY = 3.0     # busy 期/瞬态失败的泵重试周期

    def queue_to_head(self, eid):
        """「立即发送」：条目提到队首，随后中断当前回合 → 回合终结泵自然
        先发它。条目不存在返回 False（已在队首也算存在，返回 True）。"""
        found = moved = False
        with self._inbox_lock:
            for i, e in enumerate(self._inbox):
                if e.get("id") == eid:
                    found = True
                    if i:
                        self._inbox.insert(0, self._inbox.pop(i))
                        moved = True
                    break
        # 提队首也是顺序变更，落 meta（锁外——既有锁序 meta→inbox，锁内反取会
        # 构成 inbox→meta 的 AB-BA 死锁风险）；已在队首不动不落；
        # _closed 守卫——不复活刚删会话
        if moved and not self._closed:
            self.sync_meta()
        return found

    def queue_order(self, ids):
        """拖拽排序：按 ids 重排账本。重复 id 首现生效；未列出的条目按原相对序
        追加尾部不丢；落账后 sync_meta（_closed 守卫随行）。返回落账后的权威
        id 序——前端按它重建本地缓存，写响应即对账（收窄「order 在途被回合
        终结对账弹回旧序」的视觉窗口）。"""
        seen = set()
        ordered = []
        for i in (ids or []):
            i = str(i or "").strip()
            if i and i not in seen:
                seen.add(i)
                ordered.append(i)
        with self._inbox_lock:
            by = {e.get("id"): e for e in self._inbox}
            new = [by[i] for i in ordered if i in by]
            new += [e for e in self._inbox if e.get("id") not in seen]
            self._inbox = new
            out = [e.get("id") for e in self._inbox]
        if not self._closed:   # 锁外（锁序 meta→inbox）；不复活刚删会话
            self.sync_meta()
        return out

    def bump_generation(self, reason="rewind"):
        """分支世代：/rewind 后调用。旧代排队输入全部作废（事件显式通知，
        前端队列同步清空），世代号自增——此后入队条目都挂新代。"""
        with self._inbox_lock:
            self._gen += 1
            stale = [dict(e) for e in self._inbox if e.get("gen") != self._gen]
            if stale:
                self._inbox = [e for e in self._inbox if e.get("gen") == self._gen]
        for e in stale:
            self.emit({"kind": "input_discarded", "id": e.get("id"),
                       "reason": reason, "gen": e.get("gen")})
        self.sync_meta()
        return len(stale)

    def _queue_pump(self):
        """回合终结自动泵：800ms 延迟给 result 收尾/用户中断留窗口，再把当前
        世代队首真发（复用 send_message 全套守卫）。
        _run **不持 _busy_lock 包 send**——泵线程持 B 进 send 热更段取
        _start_lock，与 kill_proc（持 S 取 B）构成 AB-BA 死锁。双泵互斥由
        pop 的 _inbox_lock 原子争夺天然闭合：拿到条目者发、拿不到者让位；
        busy 竞争由 send_message 自身的 CAS（_busy_lock）裁决，被拒即回插，
        消息保命。_arm 统一挂 timer（_inbox_lock 内 CAS——None→t 窗口里
        双链不合并的竞态由此收口）。"""
        def _arm(delay):
            # CAS 挂 timer：已有挂起 timer 即让位（不叠链）；已删会话不挂
            with self._inbox_lock:
                if self._closed or self._pump_timer:
                    return
                t = threading.Timer(delay, _run)
                t.daemon = True
                t.start()
                self._pump_timer = t

        def _run():
            with self._inbox_lock:
                self._pump_timer = None
            try:
                if self.busy:
                    # busy 期不静默放弃（用户实锤「排队消息永不发送」）——泵到点
                    # 恰逢下一回合已起（CLI 自发续跑/新消息竞速）是常态，一次错过
                    # 即滞留。3s 周期重试至 busy 翻 false；inbox 无当前代条目则
                    # 不挂（空转消散）
                    with self._inbox_lock:
                        _pending = any(e.get("gen") == self._gen
                                       for e in self._inbox)
                    if _pending:
                        _arm(self._PUMP_RETRY)
                    return
                with self._inbox_lock:
                    if not self._inbox:
                        return
                    idx = next((i for i, e in enumerate(self._inbox)
                                if e.get("gen") == self._gen), None)
                    if idx is None:
                        return
                    e = dict(self._inbox.pop(idx))
                _txt = e.get("text") or ""
                self.emit({"kind": "input_promoted", "id": e.get("id"),
                           "queue": self._inbox_user_view()})
                ok, _err = self.send_message(_txt, e.get("images"), e.get("files"))
                if self._closed:
                    # pop 后 close 竞速——条目随删作废，不 revive/不挂链/不回写
                    # 账本（已删会话的 sync_meta 是复活写点）
                    return
                if not ok and self.session_id:
                    # 「立即发送」走 interrupt→kill→进程死，send_message 必拒发
                    # （"会话进程已退出"）——回插后无重试=永滞。先 revive（有
                    # session_id 可续上下文）再试一次；revive 持 _start_lock 与
                    # 本线程无外层锁，安全
                    try:
                        if self.revive_if_dead():
                            ok, _err = self.send_message(_txt, e.get("images"), e.get("files"))
                    except Exception:
                        pass
                if not ok:
                    # 失败回插队首 + 重发 admitted 事件——前端把条目加回队列 UI
                    # （可见可删）；不 emit input_discarded（「作废」语义会在竞态
                    # 下吞消息）。世代校验：泵发送期间恰逢 /rewind 换代，旧代条目
                    # 按换代作废语义显式 discard
                    if e.get("gen") != self._gen:
                        self.emit({"kind": "input_discarded", "id": e.get("id"),
                                   "reason": "rewind", "gen": e.get("gen")})
                    else:
                        with self._inbox_lock:
                            self._inbox.insert(0, e)
                        self.emit({"kind": "input_admitted", "id": e.get("id"),
                                   "text": (e.get("text") or "")[:200],
                                   "gen": e.get("gen"),
                                   "att": len(e.get("images") or [])
                                   + len(e.get("files") or [])})
                        # 仅瞬态失败挂 3s 重试——超窗类持久拒发（_err 含「窗口」）
                        # 不挂（每 3s 事件/落盘/UI 闪烁无限循环+GC 杀拉锯战），
                        # 静默等用户 /rewind、/compact 或下回合终结再试；连续
                        # 失败 ≥5 次也停挂（未知持久错兜底），成功发送即清零
                        self._pumpFailN += 1
                        _errS = str(_err or "")
                        if ('窗口' not in _errS) and self._pumpFailN < 5:
                            _arm(self._PUMP_RETRY)
                if ok:
                    self._pumpFailN = 0
                if not self._closed:   # 已删会话不回写账本
                    self.sync_meta()
            except Exception:
                pass

        _arm(self._PUMP_DELAY)

    # ---- 子代理镜像事件 ----
    def _rm_aid(self, tid):
        """冷查询缓存投影的 tid→agentId（镜像事件附 aid 用）。readmodel
        状态源在磁盘，此处只读缓存——不做 refresh（镜像路径零盘 IO，
        /agents 2s Sync 是刷新主通道）。防御：任何异常回空串。"""
        try:
            from .subagent_readmodel import get_model
            return get_model(self.sid).tid_to_aid(tid)
        except Exception:
            return ""

    def _aid_to_tid(self, aid):
        """agentId → 派发 tid（停止通知缺 tool-use-id 时的反查）。
        与 _rm_aid 同纪律：只读缓存不 refresh，异常回空串。"""
        try:
            from .subagent_readmodel import get_model
            return get_model(self.sid).aid_to_tid(aid)
        except Exception:
            return ""

    def _emit_task_mirror(self, o):
        """CLI 杂讯 → 干净生命周期事件。前端 handleEvent 的 20 段 Task
        解析（协作包装/转交线/段壳）保持不动——镜像事件只喂 reducer 投影
        （新进程面板与回合摘要行），live/重放共用同一份干净契约。"""
        sub = o.get("subtype")
        # 嵌套 system 帧（owned_by_subagent/parent_task_id，实测 local_bash 形态）
        # 不做镜像——给嵌套工具行发 subagent_result 镜像=投影污染（aid 空壳）
        if o.get("owned_by_subagent") or o.get("parent_task_id")                 or o.get("parent_tool_use_id") or o.get("agent_id"):
            return
        tid = str(o.get("tool_use_id") or "")
        _aid_raw = str(o.get("task_id") or "")
        if not tid:
            # 停止子代理的 task-notification **没有 tool-use-id**，只有
            # <task-id>（=agentId）。agentId→tid 反查有天然空洞：续派链里
            # agentId 对应多个 tid（最早/最新），且 task-id 未必是 agentId
            # （实测有短 id 反例）。**正解是让 agentId 作为一等身份直达投影层**
            # （v4feed 按 childTopic 归并），反查只作兜底：反查命中就用 tid，
            # 否则 tid 留空、让 aid 承载。
            if sub != "task_notification":
                return
            if not _aid_raw:
                return
            tid = self._aid_to_tid(_aid_raw)
        if sub == "task_started":
            # 只镜像**真子代理**（subagent_type 非空，与 _bg_tasks 登记同判据）
            # ——CLI 对 run_in_background 的 Bash 也发 task_started，镜像进投影
            # 后前端 F5/切回按 proj 真源补种会把后台命令混进子代理目录/胶囊
            # （live 路径 _shBg 早有此过滤，投影路径补齐同口径）
            if not str(o.get("subagent_type") or "").strip():
                # subagent_type 空 + is_backgrounded = 后台 Bash（用户需求
                # 「后台任务可视化」）。不进子代理镜像（上面那条铁律不变），
                # 单独登记并发 bg_shell_started 给胶囊用。
                if o.get("is_backgrounded") and tid:
                    # 旧实例/测试构造缺属性时惰性补（同 _sub_tids 的处理）
                    if getattr(self, "_bg_tool_desc", None) is None:
                        self._bg_tool_desc = {}
                    _bd = self._bg_tool_desc.pop(tid, None) or {}
                    # 号照带：这种帧是旧 CLI 行协议的，现行基座下走不到这里（后台命令只经翻译器的
                    # bg_shell_started 登记，见 _zcode_act）；真来了的话停它要这个号
                    self.note_bg_started(tid, _bd.get("desc") or "", _bd.get("cmd") or "", 0,
                                         task_id=_aid_raw)
                return
            # 冷查询：镜像事件附 aid（readmodel 缓存投影的 tidMap 归一）——前端
            # 收到即更新 tidMap，live 帧归一零延迟；缓存未含该 tid（ACK/meta 未
            # flush 窗口）返回空串，2s Sync 收敛
            self.note_sub_started({"kind": "subagent_started", "tid": tid,
                                   "agent_type": o.get("subagent_type") or "Task",
                                   "desc": str(o.get("description") or "")[:200],
                                   "bg": bool(o.get("is_backgrounded")),
                                   "task_id": str(o.get("task_id") or ""),
                                   "aid": self._rm_aid(tid)})
        elif sub == "task_notification":
            # 判据是**身份**不是有无 task_id：真实转写 133 条通知**全部带
            # <task-id>**，「有 task_id 就算子代理」恒真——后台 Bash 的通知照样
            # 放行，v4feed 会把 Bash 工具行改写成「✅ Background command …
            # completed」，真实输出被覆盖。三条判据：
            #   ① 本进程见过它的 task_started 且登记为真子代理（_sub_tids）
            #   ② tid 在 readmodel 的 tidMap 里（跨进程重启仍有效）
            #   ③ 通知自带 subagent_type
            # task_id 单独出现不作为放行依据（它就是 Bash 也有的）。
            #
            # 后台 Bash 的结束通知先在这里摘登记（后台任务可视化）。它不该走下面
            # 的子代理收口（_known_sub 判据保持原样），只是让胶囊知道「N 个后台
            # 命令」少了一个、并把命令行状态说清楚。
            if tid and tid in (getattr(self, "_bg_shells", None) or {}):
                self.note_bg_done(tid, o.get("status"), o.get("summary"))
                return
            _aid_notify = self._rm_aid(tid)
            _known_sub = bool(tid) and (
                tid in getattr(self, "_sub_tids", ())
                or bool(_aid_notify)
                or bool(str(o.get("subagent_type") or "").strip()))
            if not _known_sub:
                # 无 tid 的停止通知（停止子代理形态）仍要往下走——它靠
                # agentId 归并，v4feed 侧按 childTopic 找行，不会误标工具行
                # （空 tid 不参与 tool 行回填）。
                if tid:
                    return
                if not _aid_raw:
                    return
            usage = o.get("usage") or {}
            st = str(o.get("status") or "")
            # 停止子代理的 notification <status>=stopped（cancelled 同族）不是
            # 失败——ok 只认 completed/success 会把它判成「不正常结束」。
            # 这里显式区分三态：正常完成 / 被停（用户主动，非错误） / 失败。
            _st_l = st.strip().lower()
            _stopped = _st_l in ("stopped", "cancelled", "canceled",
                                 "interrupted", "killed")
            _t_final = tid or ""
            self.note_sub_result({"kind": "subagent_result", "tid": _t_final,
                                  "ok": (_st_l in ("", "completed", "success")),
                                  # stopped：被停≠失败（目录/行卡按它画「已停止」而非
                                  # 红叉）。旧消费者忽略未知键不受伤。
                                  "stopped": _stopped,
                                  "brief": str(o.get("summary") or "")[:200],
                                  "tokens": usage.get("total_tokens") or 0,
                                  "tool_n": usage.get("tool_uses") or 0,
                                  "task_id": _aid_raw,
                                  "aid": _aid_raw or self._rm_aid(tid)})

    # ---- 子代理与后台命令的登记（行协议的镜像与基座的事件共用）----
    def note_sub_started(self, env):
        """一个子代理开跑：记下它（收口时按它认身份），发镜像事件。env 是现成的镜像信封。
        后台的才登记进在飞表（闲置回收、切模型这几条路靠它认后台还有活）；登记项同时存 aid 与
        task_id，收口的通知缺 tid 时按 aid 摘——只摘一条会让续派链留下另一条，表就永远不空，
        闲置回收永远不收这个会话。"""
        tid = str(env.get("tid") or "")
        if tid:
            if getattr(self, "_sub_tids", None) is None:
                self._sub_tids = set()   # 旧实例/测试构造缺属性时惰性补
            self._sub_tids.add(tid)
        if env.get("bg"):
            aid = str(env.get("aid") or "")
            if getattr(self, "_bg_tasks", None) is None:
                self._bg_tasks = {}
            # 同一个代理号只留最新的一轮：续派（恢复）时基座给新的执行号、再写一条同形的起跑；上一轮
            # 那条靠它自己的终态事件摘，事件丢了就会留在这里——留着的话停止时可能拿它的号去停这一轮
            if aid:
                for _k, _v in list(self._bg_tasks.items()):
                    if (_v or {}).get("aid") == aid:
                        self._bg_tasks.pop(_k, None)
            self._bg_tasks[tid] = {"t0": time.time(), "desc": str(env.get("desc") or "")[:80],
                                   "aid": aid, "task_id": str(env.get("task_id") or ""),
                                   # 基座给这一次执行的号：停它要 taskId + executionId 两个都带
                                   "exec_id": str(env.get("exec_id") or "")}
            self._bg_monitor_ensure()
        self.emit(env)

    def note_sub_result(self, env):
        """一个子代理停下：摘登记、发镜像事件。带调用号的终态只摘它自己那一条：同一个代理号的上一轮
        登记在续派进来时已经摘了，它的终态事件晚到时精确命中不上——这时候不能按代理号摘，会把在跑的
        那一轮也摘掉，闲置回收到点就把还在干活的会话收掉。只有不带调用号的通知才按代理号摘全部
        （通知缺 tool-use-id 的形态：同一 agentId 的续派链在通知到达时已整体结束）。"""
        tid = str(env.get("tid") or "")
        aid = str(env.get("task_id") or env.get("aid") or "")
        if tid and getattr(self, "_sub_tids", None):
            self._sub_tids.discard(tid)
        if tid:
            self._bg_tasks.pop(tid, None)
        elif aid:
            for _k, _v in list(self._bg_tasks.items()):
                if ((_v or {}).get("aid") == aid or (_v or {}).get("task_id") == aid):
                    self._bg_tasks.pop(_k, None)
        self.emit(env)

    def note_bg_started(self, tid, desc, cmd, t0, task_id=""):
        """一条后台命令开跑：进后台命令表（胶囊计数、闲置回收的判据），发事件。task_id 是基座给
        这条后台工作的号（停它要用）；基座没给号的话给空，那条命令就停不了。"""
        if getattr(self, "_bg_shells", None) is None:
            self._bg_shells = {}
        t0 = t0 or int(time.time() * 1000)
        self._bg_shells[tid] = {"t0": t0, "desc": desc or "", "cmd": cmd or "",
                                "task_id": task_id or ""}
        self._bg_monitor_ensure()   # 谁往登记表里写谁拉起巡检：超时兜底对两张表都要在
        self.emit({"kind": "bg_shell_started", "tid": tid, "desc": desc or "",
                   "cmd": cmd or "", "t0": t0})

    def note_bg_done(self, tid, status, brief):
        """一条后台命令结束：出表并发事件，把命令行与跑了多久一并带上。status 是完成
        状态（completed / stopped / …），空串按正常完成算。没登记过就不发——胶囊上
        没有它，发出去只会多出一条无处落的事件。"""
        info = (getattr(self, "_bg_shells", None) or {}).pop(tid, None)
        if info is None:
            return False
        st = str(status or "").strip().lower()
        t0 = int(info.get("t0") or 0)
        self.emit({"kind": "bg_shell_done", "tid": tid,
                   "desc": info.get("desc") or "", "cmd": info.get("cmd") or "",
                   "t0": t0, "dur_ms": max(0, int(time.time() * 1000) - t0),
                   "ok": st in ("", "completed", "success"),
                   "stopped": st in ("stopped", "cancelled", "canceled",
                                     "interrupted", "killed"),
                   "brief": str(brief or "")[:200]})
        return True

    # ---- 事件层 ----

    # ---- 后台登记表的巡检 ----
    _BG_SHELL_STALE_S = 24 * 3600   # 后台命令表项超时：超过一天没等到结果通知就摘除

    def _bg_shells_sweep(self, now_ms):
        """后台命令表项的超时兜底。唯一正常出表点是结果通知命中 tid；通知缺
        tool-use-id（CLI 收割形态带不带无实证）时条目常驻——bg_busy 拿这张表当
        闲置回收判据之后，泄漏从「胶囊计数不落」放大成「会话永不回收」。真跑超过
        一天的后台命令也不该再挡回收：一律摘除并照被停口径
        发 bg_shell_done，让胶囊落表。"""
        for tid, info in list((getattr(self, "_bg_shells", None) or {}).items()):
            if now_ms - int(info.get("t0") or 0) > self._BG_SHELL_STALE_S * 1000:
                self._bg_shells.pop(tid, None)
                self.emit({"kind": "bg_shell_done", "tid": tid,
                           "desc": info.get("desc") or "",
                           "cmd": info.get("cmd") or "",
                           "t0": info.get("t0") or 0,
                           "dur_ms": max(0, now_ms - int(info.get("t0") or 0)),
                           "ok": False, "stopped": True,
                           "brief": "超过一天没等到结果通知，已从面板摘除"})

    def bg_busy(self):
        """只读：后台子代理或后台命令是否有任何一个还在跑。闲置回收（GC）用它：
        两类后台任务都不占 busy——主对话一安静 busy 就落了——只看 busy 会把「后台还在
        干活」的会话当闲置杀掉，进程一死后台任务全陪葬（用户实锤「长后台任务跑不完就被
        回收杀掉」）。"""
        return bool(self._bg_tasks) or bool(getattr(self, "_bg_shells", None))

    def _bg_monitor_ensure(self):
        # 监视线程**常驻不退**，别改成「自退+下次登记拉起」——_bg_mon_started 是
        # 一次性闩锁，线程自退后 ensure 永远早退，第二个含后台任务的回合起兜底全缺席。
        # daemon 空转 30s 一跳成本可忽略，常驻换确定性
        if self._bg_mon_started:
            return
        self._bg_mon_started = True

        def _loop():
            while True:
                time.sleep(30)
                # 已删会话（close 后 _sessions 已摘除）不再有新 bg 登记——
                # monitor 自退防线程+session 对象永久泄漏
                if getattr(self, "_closed", False):
                    return
                try:
                    self._bg_monitor_tick()
                except Exception:
                    pass
        threading.Thread(target=_loop, daemon=True).start()

    _BG_TASK_STALE_S = 24 * 3600   # 后台子代理登记超时：超过一天没等到完成通知就摘除（防 bg_busy 永真）

    def _bg_tasks_sweep(self, now_s):
        """后台子代理登记的超时兜底：正常出表点是 task_notification；通知丢失时条目常驻
        → bg_busy 永真（热更/续命/回收全被挡）。超过一天一律摘除（只摘登记，不发
        subagent_result——真实终态仍以基座的通知/目录为准）。now_s 是秒——
        与登记写入的 t0（time.time()）和 _bg_monitor_tick 的 dur 计算同一口径。"""
        for tid, info in list((getattr(self, "_bg_tasks", None) or {}).items()):
            if now_s - float(info.get("t0") or 0) > self._BG_TASK_STALE_S:
                if self._bg_tasks.pop(tid, None) is not None:
                    log.warning("后台子代理登记超过一天未收到完成通知，已摘除 tid=%s sid=%s",
                                tid, self.sid)

    def _bg_monitor_tick(self):
        """巡检的一跳：两张后台登记表的超时兜底。单独成方法是为了能直接跑一跳——线程里
        那一跳前面是 30 秒的睡眠，用例等不起。"""
        now = time.time()
        try:
            self._bg_shells_sweep(int(now * 1000))
        except Exception:
            pass
        try:
            self._bg_tasks_sweep(now)
        except Exception:
            pass

    def bg_in_flight_clear(self):
        """进程死亡/kill 路径的登记表清理（后台子代理同进程必死，幂等）。"""
        self._bg_tasks = {}
        # 后台命令清单也必须清：它的唯一正常出表点是收到 task_notification，而
        # 中断（_interrupt_async → kill_proc）、切模型重启、闲置 15 分钟回收、
        # 基座进程崩溃这四条路径**都不会**再等到 notification——进程/子进程已经
        # 死了，通知永远不会来。不在这里一并清掉，胶囊就会永久显示「N 个后台
        # 命令 · 已运行 1h」并把「就绪」一直压住，正好与用户「我得知道有几个
        # 后台在跑」的诉求相反（谎报在跑）。
        self._bg_shells = {}
        self._bg_tool_desc = {}

    def _track_ctx_usage(self, o):
        """随 CLI 事件流维护 ctx_used_live（此刻上下文有多大）。

        · 主链 assistant 行：取这次请求 usage 的输入侧。子代理镜像行不算（判据与
          v4feed._is_sub_mirror 同款）。
        · 自动压缩开始（system/status compacting）：压缩前的读数作废，清零——从
          压缩到下一次请求之间，读数宁可没有也不能是压缩前的旧值。
        · 压缩没成（收尾帧上带 compact=failed，只有 ZCode 基座的翻译层出）：上下文
          没换，压缩前清掉的读数原样还回来。

        用户实锤「容量卡 1.0M/1M（96%）假满」：读数只认单次请求口径。result 帧
        的 usage 是整个回合各次请求的累加（v4feed._settle_result_usage 记着本机
        CLI 的字段说明原文），读它当兜底/便宜读数的话，有工具调用的回合一结束，
        读数就是真值的两倍上下。"""
        typ = o.get("type")
        if typ == "system":
            if o.get("subtype") == "status":
                if o.get("status") == "compacting":
                    self._ctx_before_compact = (getattr(self, "ctx_reset_at", 0),
                                                getattr(self, "ctx_used_live", 0))
                    self._note_context_reset()
                elif o.get("compact") == "failed":
                    self._restore_context_after_failed_compact()
            return
        if o.get("parent_tool_use_id") or o.get("isSidechain") or o.get("isMeta"):
            return
        m = o.get("message")
        from .v4feed import usage_input_side
        v = usage_input_side(m.get("usage") if isinstance(m, dict) else None)
        if v > 0:
            self.ctx_used_live = v

    def _note_context_reset(self):
        """上下文被整体换过（CLI 自动压缩开始、超窗续命换代）：此前的读数全部过期。
        记下这一刻——转写里的读数行带着它自己的时间，比这一刻早的都是压缩前的（见 _session_ctx_used）。
        记下的同时落盘：闲置回收、工具重启之后重建的对象靠档案带着它。"""
        self.ctx_used_live = 0
        self.ctx_reset_at = int(time.time() * 1000)
        sync = getattr(self, "sync_meta", None)     # 只借这一个方法的测试替身不带它
        if sync is None:
            return
        try:
            sync()
        except Exception:
            log.warning("上下文重置时刻落盘失败 sid=%s", self.sid, exc_info=True)

    def _restore_context_after_failed_compact(self):
        """压缩没成：上下文没换，压缩开始那一刻清掉的读数与重置时刻原样还回来（见 _track_ctx_usage）。
        没见过压缩开始（重建的对象跨进程接到收尾帧）就没得还，保持现状。"""
        before = getattr(self, "_ctx_before_compact", None)
        if before is None:
            return
        self._ctx_before_compact = None
        self.ctx_reset_at, self.ctx_used_live = int(before[0] or 0), int(before[1] or 0)
        sync = getattr(self, "sync_meta", None)
        if sync is None:
            return
        try:
            sync()
        except Exception:
            log.warning("上下文读数还原落盘失败 sid=%s", self.sid, exc_info=True)

    def invalidate_ctx_usage(self):
        """上下文被改写（回退 / 超窗救援裁剪）后调用：网关实报与实时读数一并作废，
        等下一次请求重新校准。切模型、方案被删**不**调它——上下文没变，读数仍然
        准，只有网关实报的窗口要作废（那两处仍只清 last_result）。"""
        self.last_result = None
        self.ctx_used_live = 0

    def context_breakdown(self):
        """上下文组成的分类占比（估算）：问常驻基座这条会话的上下文由哪些部分组成，整成七类带回占比。
        只问、不拉起进程——进程不在、会话没接上时回空态，卡上写「发送一条消息后可看」：占比不是发消息的
        前提，为看它去拉起一个进程不划算。能不能问与问子代理目录同一条判据（会话接上了、进程是它的、
        进程还在）。拿不到的几种由 view 收成空态，这里只转交；只有真读失败才留一条日志——基座版本
        没有这个方法是正常的能力缺席，开一次卡记一次就成了噪音。"""
        from . import zcode_context_breakdown as _bd
        client = getattr(self, "_zc", None)
        proc = getattr(self, "_proc", None)
        if (not self.session_id or client is None or not getattr(self, "alive", False)
                or not client.alive or proc is None or proc is not client.proc):
            return _bd.view(self.sid, res=None)
        res = err = None
        try:
            res = client.call(_bd.METHOD, {"sessionId": self.session_id}, timeout=_bd.TIMEOUT_S)
        except Exception as e:
            err = e
        out = _bd.view(self.sid, res=res, err=err)
        if out.get("why") == "failed":
            log.warning("上下文组成读不到 sid=%s: %r", self.sid, err)
        return out

    def _reader_loop(self):
        """读子进程 stdout 上的行协议，一行一帧。常驻基座的事件不走这里（协议客户端的
        读线程经 _on_zcode_event 递进来），两条路在 _dispatch_frame 汇合。"""
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line_b in proc.stdout:
                if not self.alive:
                    break
                line = line_b.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                self.last_active = int(time.time() * 1000)
                try:
                    o = json.loads(line)
                except Exception:
                    self.emit({"kind": "raw", "text": line})
                    continue
                self._read_frame(o)
        except Exception:
            pass
        finally:
            was_busy = self.busy    # 进程死时回合是否仍在进行（下方日志与收尾用）
            self._proc_exit(proc, was_busy)

    def _read_frame(self, o):
        """行协议的一帧：心跳与流式帧在这里分流，其余交给 _dispatch_frame。"""
        typ = o.get("type")
        # thinking_tokens 进度心跳不转发——CLI 思考期间逐条推
        # 「已思考约 N tokens」（每秒 1~3 条），前端零消费（活动指示条
        # 计时是前端自算），但每条都要 SSE 推送+前端 parse+分派再丢弃，
        # 且刷爆 4000 条事件缓冲把有价值的重放事件挤出去（实测单会话
        # 缓冲 495 条全是它）。思考内容（thinking 块）/回复文本（text
        # 块）走完全不同的事件，不受影响。
        if typ == "system" and o.get("subtype") == "thinking_tokens":
            return
        if typ == "stream_event":
            # 逐字流式帧（思考 / 正文流出中的片段）一秒几十条，不进事件日志：
            # 条条落盘、广播会把日志刷满，它只在投影上逐字显示
            self._on_stream_event(o)
            return
        # 攒着的流式帧先冲进投影再处理别的帧。定稿帧尤其不能抢在自己的流式帧
        # 前面：晚了的话定稿另起一行，迟到的新量再建一行
        self._flush_stream()
        if typ == "system" and o.get("session_id") and o.get("subtype") == "init":
            self._on_cli_init(o)
        # 主链 assistant 事件到达而 busy 仍 False = 一条我们没观察到起点
        # 的回合正在跑（init 丢失/旧版 CLI 无续 init）——同样补置。子代理
        # 事件（带 parent_tool_use_id）不算：后台子代理跑活时主会话本就
        # 空闲、可以收新消息。
        if typ == "assistant" and not o.get("parent_tool_use_id") \
                and self.alive and not self.busy:
            self._adopt_turn()
        self._dispatch_frame(o)

    def _dispatch_frame(self, o, extra=None, close=True):
        """一帧数据进会话流：记上下文用量、记账、镜像，落事件日志；result 帧收口回合。
        close=False 时 result 帧只记账不收口（出错的回合由调用方带着原因收）。"""
        typ = o.get("type")
        # 此刻上下文有多大：随流记（主链 assistant 行 / 压缩事件）。自身失败
        # 不影响后面的处理
        if typ == "assistant" or typ == "system":
            try:
                self._track_ctx_usage(o)
            except Exception:
                pass
        if typ == "result":
            with self._busy_lock:      # 回落同步入锁（sync_meta 锁外）
                self.busy = False
            self.last_result = o
            # 回合结束落一次盘——last_active 平时只更新内存，重启工具后
            # meta 停在旧时刻会话排序/时间倒退（回合粒度写盘，频次可接受；
            # 每行写则太频）
            try:
                self.sync_meta()
            except Exception:
                pass
        if typ == "user":
            # 后台任务完成的通知（CLI 注入的 <task-notification> user 行）：重建时它是
            # sysnote 行（transcript._sysnote_of），实时也补发一条同口径的系统提示——
            # 被叫醒那一回合的标题才实时就写得出任务摘要
            try:
                self._note_task_notification(o)
            except Exception:
                pass
        if typ == "assistant":
            # 记录 CLI 实报模型名——窗口判定的第一依据（settings 名会与
            # 实跑名错位，见 _eff_model）。只记录不打断
            _om = o.get("message")
            if not isinstance(_om, dict):
                _om = {}   # legacy 形态 message 为字符串时防崩
            lm = _om.get("model")
            if lm and lm != self.live_model:
                self.live_model = lm
                self.sync_meta()
            # 记下后台 Bash 的命令摘要（等 task_started 帧到了给后台命令登记补描述）
            try:
                self._tool_track(o)
            except Exception:
                pass
        # Task 生命周期系统事件 → 干净镜像事件（reducer/新面板用）
        if typ == "system" and o.get("subtype") in ("task_started",
                                                    "task_notification"):
            try:
                self._emit_task_mirror(o)
            except Exception:
                pass
        self._emit_cli(o, extra)
        if typ == "result" and close:
            # 真收口：它名下的提问跟着作废（没人会再答），turn_complete 是前端的落忙标记
            self.ask_withdraw(_ZCODE_ASK, why="closed")
            self.emit({"kind": "turn_complete"})
            self._turn_end()

    def _proc_exit(self, proc, was_busy, quiet=False):
        """进程输出到头之后的收尾（自然退出、崩溃、被外部结束）。身份校验只认当代
        进程：计划内重启的旧进程、已经摘掉的那一代只留日志，不碰会话状态。
        quiet：不往会话流里发「进程已结束」、不留痕迹（后台预起没起成）。"""
        self._hand_over_stream(proc)
        # 进程死亡取证（用户实测「claude 进程 3 秒猝死，死因无据可查」）——
        # exit code + stderr 尾部随 exit 落日志。stderr 由独立线程持续排空
        # 入环形缓冲（防 PIPE 满憋死），此处快照最后 2KB
        try:
            _rc = proc.poll()
            _err_tail = ""
            try:
                _err = getattr(self, "_stderr_tail", None)
                if _err:
                    _err_tail = "".join(list(_err)[-20:])[-2000:]
                # 缓冲里留的是原行：经代理的会话连不上 API 时，基座把入口地址连请求打到 stderr。日志
                # 与会话流走同一个清洗（_entry_shown）——用户把日志贴出去时不带出方案标签。
                # 清洗不成就不写尾巴，不冒带出入口的险
                _err_tail = self._entry_shown(_err_tail) if _err_tail else ""
            except Exception:
                _err_tail = ""
            log.warning("会话进程退出 sid=%s rc=%s was_busy=%s stderr尾=%r",
                        self.session_id, _rc, was_busy, _err_tail)
        except Exception:
            pass
        # 身份校验：kill+立即 revive（切模型/base_url 自愈/引导词热更都
        # 是同线程 kill 后马上 start）时，旧 reader 排空剩余 stdout 可能
        # 晚于新 start() 完成——不校验会把新进程的 alive/busy 打死，下一
        # 次 send 又 revive，多 spawn 一个孤儿进程
        if proc is self._proc:
            # 进程意外死亡（崩溃、被外部结束）不走 kill_proc：它派出的子代理同样全停了，没结稿的在这里
            # 结稿。先结稿再宣告进程已死——复活的路径看到「已死」时，子投影已经是终态
            self._sub_finish_all()
            self.alive = False
            with self._busy_lock:      # 置位同步入锁
                self.busy = False
            self.ask_cancel()          # 进程没了，在途的提问不会再有人答：与收进程那条路一样撤掉
            self._command_wake("process_exited")   # 等着结果的斜杠命令同理，别让它等到超时
            self.bg_in_flight_clear()   # 进程死=后台全灭，登记表同步清
        # 自然死亡不走 kill_proc——启动覆盖文件在这条路径也要清（否则 revive 覆写
        # 引用后旧文件泄漏，见方法注释）
        self._launch_files_cleanup()
        # 计划内重启（会话内切模型）吞掉 exit——只吞一次，
        # 防止标志位残留吞掉真正的意外退出
        if getattr(self, "_suppress_exit", False):
            self._suppress_exit = False
        elif quiet:
            log.info("后台预起没起成，进程已退出 sid=%s，不提示", self.sid)
        else:
            # 回合进行中进程死掉（崩溃/被杀）——回合要收尾。was_busy 在 busy 复位前取：
            # kill_proc 会先把 busy 清掉，正常 result 后的进程退出不算「回合中断」。
            # 收尾只认当代 reader——kill 时进程已死透（_suppress_exit 未设）
            # 且旧 reader 排空跨越 revive+新回合的窄窗里，旧 reader 会拿新回合
            # 的 was_busy 误发 turn_error；exit 行保持原位（GC 裸杀仍有提示）
            if was_busy and proc is self._proc:
                self._turn_end(err=True)
            self.emit({"kind": "exit", "text": "会话进程已结束（发送消息将自动恢复）"})
            _trace_append(self.sid, "exit",
                          "会话进程已结束（发送消息将自动恢复）")   # 同上
        client = getattr(self, "_zc", None)
        if client is not None and client.proc is proc:
            # 当代的基座客户端随进程一起摘掉（放在收尾之后：上面几处身份校验还要靠
            # 它认当代）。之后它排空前的残帧不再进会话流，父进程链也不再认到已死的进程
            self._zc, self._ztr = None, None
            self._proc = None

    def _hand_over_stream(self, proc):
        """读线程退出前把攒着的流式帧交给投影（死前最后一窗的逐字文本不丢），赶在回合收尾之前——收尾会把流出的
        行定稿。只认当代读线程：旧进程的残帧不许记到新一轮的行上。"""
        if proc is not self._proc:
            return
        try:
            self._flush_stream()
        except Exception:
            pass

    # ---- 交互式提问 ----
    def ask_open(self, req_id, title, questions):
        """登记一个待答问题并广播 harness_ask 事件（前端渲染可点卡片）。

        同一会话同时只允许一个待答问题：模型是串行调用的，若旧的还没答
        又来一个，说明旧的那个已经没意义了（工具调用已被中断等），直接换掉。
        """
        with self.ask_lock:
            old = self.ask
            if old and not old.get("done"):
                self._ask_retire(str(old.get("req_id") or ""), "replaced")
            self.ask = {"req_id": req_id, "title": title,
                        "questions": questions, "answer": None,
                        "done": False, "ts": int(time.time() * 1000)}
        self.emit({"kind": "ask", "req_id": req_id, "title": title,
                   "questions": questions})
        return True

    def _ask_retire(self, req_id, why):
        """记下一条提问为什么没答就收场（收场的原因见 _ZCODE_UNANSWERED 的键）：还在等
        它的那一头只知道「提问没了」，要靠这条记录回一个准确的说法。调用方持 ask_lock。
        只留最近的一些——同一时刻在等的最多两三条（被换掉的那条还没醒）。"""
        box = getattr(self, "_ask_retired", None)
        if box is None:
            box = self._ask_retired = {}
        box.pop(req_id, None)
        box[req_id] = why
        while len(box) > _ASK_RETIRED_KEEP:
            del box[next(iter(box))]

    def ask_answer(self, req_id, answer):
        """用户提交答案：记下并唤醒长轮询中的 MCP 工具调用。"""
        with self.ask_lock:
            a = self.ask
            if not a or a.get("req_id") != req_id:
                return False
            a["answer"] = answer
            a["done"] = True
        self.emit({"kind": "ask_done", "req_id": req_id, "answer": answer})
        return True

    def ask_poll(self, req_id):
        """MCP 侧长轮询：返回 (found, done, answer)。

        req_id 为空 = 前端快照语义——返回当前待答问题的完整快照（含 questions
        题面）。冷开/transcript 重建路 seq 已跳过 ask 帧（不重放），前端靠此拉回
        面板。MCP 侧恒传 req_id，行为不变。
        """
        with self.ask_lock:
            a = self.ask
            if not a or a.get("req_id") != req_id:
                return False, False, None
            return True, bool(a.get("done")), a.get("answer")

    def ask_snapshot(self):
        """待答问题全量快照（前端 _hgAskSync 冷开恢复用）：(found, dict|None)。

        返回的 dict 含 req_id/title/questions/done/answer——已答的也返回
        （done=True），供他窗已答场景走 askDone 收面板；无待答记录返回
        (False, None)。"""
        with self.ask_lock:
            a = self.ask
            if not a:
                return False, None
            return True, {"req_id": a.get("req_id"), "title": a.get("title"),
                          "questions": a.get("questions") or [],
                          "done": bool(a.get("done")), "answer": a.get("answer")}

    def ask_cancel(self):
        """会话进程结束/被中断：让还在等的 MCP 调用立刻拿到「用户未作答」，
        不要继续空转轮询。"""
        with self.ask_lock:
            a = self.ask
            if a and not a.get("done"):
                a["answer"] = {"_cancelled": True}
                a["done"] = True
                self._ask_retire(str(a.get("req_id") or ""), "closed")
            self.ask = None

    def ask_withdraw(self, prefix, why="stopped"):
        """回合被停掉或出错收口：撤掉这一回合里还没答的提问（请求号带 prefix 的）。不撤的话
        等答的那一头要空转到时限，卡片挂在已经收口的回合上，会话列表照样报「待回答」。
        撤成了往会话流发一条 ask_done——前端据它收卡，重连重建时也不会把一张作废的卡再
        画出来。只认带前缀的：别的提问（MCP 工具发起的）跟着它那次工具调用走，不在这里撤。
        why 是撤的原因（用户叫停 / 出错收口 / 回合结束），等答的那一头回话时要用。
        返回撤没撤。"""
        with self.ask_lock:
            a = self.ask
            if not a or a.get("done") or not str(a.get("req_id") or "").startswith(prefix):
                return False
            a["answer"] = {"_cancelled": True}
            a["done"] = True
            self.ask = None
            self._ask_retire(str(a.get("req_id") or ""), why)
        self.emit({"kind": "ask_done", "req_id": a["req_id"], "answer": a["answer"]})
        return True

    # ---- 回合边界 ----
    # 回合显式化：起跑（send 占位/CLI 自发回合）与收尾（result/中断/
    # 退出）都发 turn_* 事件，信封 turn 字段随行；前端未知类型静默跳过，
    # reducer 已消费。
    def _turn_start(self, origin="userInput"):
        """开一个新回合，并声明它由谁触发（词表见 v4feed.TURN_ORIGINS）。"""
        if self._turn_id:
            return
        self._turn_id = new_turn_id()
        self.emit({"kind": "turn_started", "origin": origin})

    def _turn_end(self, err=False, stopped=False, brief=None):
        # 注：_interrupt_async 在 reader 线程之外调；_run 泵事务持锁重入 _turn_end
        # 的路径已随泵改造移除（防 AB-BA 死锁），RLock 保守保留——勿依赖重入
        # 语义新增持锁调用
        # stopped 是用户叫停：叫停不算出错，回合按「已停止」记（用户拍板「点击停止后，状态头显示已停止，
        # 和zcode保持一致」）。事件仍是 turn_error——这一轮没有结论，收尾要做的事与出错相同；多带一个
        # stopped 标记，投影据它把回合头记成已停止。出错的原因写在 brief 上：投影读的是它
        had = bool(self._turn_id)
        if had:
            # 这一回合等着吸收的插话没等到：先翻成「没插入」，信封归这一回合。基座自己报终态的收场在
            # 翻译器里已经翻过、表是空的；这里兜的是不经基座终态的那些——进程被收、发送被拒回滚
            for env in self._steers_drop():
                self.emit(env)
            if stopped:
                self.emit({"kind": "turn_error", "stopped": True})
            elif err:
                # brief：基座把出错原因给了就带原话，没给用通用文案
                self.emit({"kind": "turn_error", "brief": brief or TURN_ERROR_BRIEF})
            else:
                self.emit({"kind": "turn_complete", "text": ""})
            self._turn_id = None
            if not err and not stopped and self._pending_input is not None and not self._sending:
                # 前一个回合正常收口：替等着的本条消息开回合（发送落地时单槽被它占着，见 send_message）。
                # 基座先结束当前回合才执行排队的消息，这时候开是安全的，本条消息自己的起跑随后到了
                # 只是不重开；不开的话起跑一旦不来（嵌套开回合、事件丢），用户这条消息就没有回显。
                # 被停止、出错的收口不替它开：排队的那条会不会跟着取消没有保证，声明与气泡留给它自己的起跑
                declared, self._pending_origin = self._pending_origin, None
                self._adopt_turn(declared or "userInput")
                self._flush_pending_input()
        # 收尾落一次盘：事件序号与投递高水位只在内存里长着，重建的会话对象（闲置回收 / 重启）从
        # meta 续号——被停、出错的回合没有 result 帧，不在这一拍落盘的话序号停在上一回合。
        # had 才写：无回合纯查询不动盘面
        if had:
            try:
                self.sync_meta()
            except Exception:
                pass
        # 回合终结 → 自动泵排队输入（延迟 800ms，见 _queue_pump）。泵调用放在
        # _turn_id 早退之外——turn_id 单槽在回合交错（A result 迟到清掉 B 的 id /
        # B 终结时已为 None）时，真正该泵的那次会被早退跳过、泵永不触发（用户实锤
        # 「排队消息永不发送」）。幂等：timer 单例+空 inbox+busy 检查三重守卫，
        # 重复调用无害
        try:
            self._queue_pump()
        except Exception:
            pass

    def _on_cli_init(self, o):
        """CLI 的 init 帧：认下会话号；第 2 个起说明 CLI 自己开了一个回合。"""
        if o.get("session_id") != self.session_id:
            self.session_id = o.get("session_id")
            self.sync_meta()
        # CLI 自发回合（后台任务完成通知等）不经 send()，
        # busy 从未被置起——事件流里模型在干活、会话列表却报空闲，前端
        # 5s 自愈轮询据此把运行态徽章摘掉（用户实锤「AI 还在执行运行
        # 状态没了」），排队泵还会提前把队列消息打进正在跑的回合。
        # stream-json 实测（stdin 保持打开）：每回合起跑都发一条
        # system/init，首个 init 是进程待机（不能置，否则空转进程永远
        # 挂「回复中」），第 2 个起即新回合——此刻补置 busy，回合终结
        # 的 result 照常回落。revive/热更重启的「新进程首 init」不置：
        # 该路径随后必有 send() 占位，不靠这里。
        self._init_n = getattr(self, "_init_n", 0) + 1
        if self._init_n > 1 and self.alive and not self.busy:
            self._adopt_turn()

    def _adopt_turn(self, origin="backgroundResult"):
        """事件流里模型在干活、会话却报空闲（这一回合的起点没观察到）：补置忙、
        开回合。origin 是这一回合由谁触发（词表见 v4feed.TURN_ORIGINS）。"""
        with self._busy_lock:      # 置位同步入锁
            self.busy = True
            self.busy_since = int(time.time() * 1000)
        self._turn_start(origin)

    # ---- 逐字流式（--include-partial-messages）----
    # 时间窗：读线程攒满一个窗口才进一次投影，块边界不等。时钟单独一个名字，用例只换它
    STREAM_TICK = 0.05

    @staticmethod
    def _s_now():
        return time.monotonic()

    def _on_stream_event(self, o, at_ms=None):
        """逐字流式帧：记下各个块从什么时候开始、到什么时候停止流出，攒进时间窗。
        子代理的帧不进主投影；会话报空闲说明回合的起点没观察到，照 assistant 帧
        的办法补置。空转心跳（ping）没有内容，直接丢。
        at_ms 是这一帧发生的时刻：基座的事件自带时间戳，行协议的取到达时刻。"""
        if o.get("parent_tool_use_id") or o.get("isSidechain") or o.get("isMeta"):
            return
        if not self.alive:
            return
        if not self.busy:
            self._adopt_turn()
        now = at_ms if at_ms is not None else int(time.time() * 1000)
        ev = o.get("event")
        if not isinstance(ev, dict):
            return
        et = ev.get("type")
        if et == "ping":
            return
        if et == "message_start":
            self._stream_ms = {}       # 新的一条消息：上一条没等到定稿的作废
        elif et == "content_block_delta":
            d = ev.get("delta") or {}
            if d.get("thinking") or d.get("text"):
                ms = getattr(self, "_stream_ms", None)
                if ms is None:
                    ms = self._stream_ms = {}
                # 首片的时刻：时长从第一个字起算
                ms.setdefault(ev.get("index"), [now, 0])
        elif et == "content_block_stop":
            span = getattr(self, "_stream_ms", {}).get(ev.get("index"))
            if span:
                span[1] = now
        q = getattr(self, "_sq", None)
        if q is None:
            q = self._sq = []
        q.append((ev, now))
        if et != "content_block_delta" \
                or self._s_now() - getattr(self, "_s_at", 0.0) >= self.STREAM_TICK:
            self._flush_stream()

    def _flush_stream(self):
        """把攒着的流式帧交给投影。没人订阅时枢纽直接丢弃——读线程这边只做了
        追加和比时钟。"""
        q = getattr(self, "_sq", None)
        if not q:
            return
        self._sq = []
        self._s_at = self._s_now()
        try:
            from . import v4hub
            v4hub.v4_stream_main(self, q, self._turn_id)
        except Exception:
            pass                      # 投影失败不伤会话（枢纽自己记日志）

    def _emit_cli(self, o, extra=None):
        """CLI 的一帧进事件日志。定稿的助手消息把它各个块逐字流出过的起止毫秒
        一并记下（timing）：思考持续了多久只有实时看得到，不随帧落盘的话刷新、
        重启之后又只能估。
        extra=None 按这里记下的流式起止算；给了就直接用（基座的事件自带时间戳，
        翻译时已经算好——它的工具帧与正文帧分开发，各算各的才不会串）。"""
        item = {"kind": "event", "data": o}
        if extra is None:
            if o.get("type") == "assistant" and not o.get("parent_tool_use_id"):
                ms, self._stream_ms = getattr(self, "_stream_ms", None), {}
                if ms:
                    now = int(time.time() * 1000)
                    item["timing"] = {str(k): [v[0], v[1] or now]
                                      for k, v in ms.items()}
        elif extra:
            item.update(extra)
        self.emit(item)

    def emit(self, item):
        """事件唯一出口：截断→锁内盖章→落 store→广播（对照 ZCode「先落
        eventStore 再广播 eventSinks」）。seq 分配在 store 锁内——reader/HTTP
        并发 emit 不会同号乱序。落账后喂投影 feed（v4hub 唯一挂接点，
        persist-before-publish——前端 v4 管线只消费投影）。"""
        item = self.log.emit(item, turn=self._turn_id)
        try:
            from . import v4hub
            v4hub.v4_ingest_main(self, item)
        except Exception:
            pass                                  # 投影失败不伤旧链路
        return item

    def get_events_after(self, after_seq=0, limit=500):
        return self.log.events_after(after_seq, limit=limit)


# ---- 上下文用量与窗口口径 ----


def _ctx_window_hwm(s):
    """本会话见过的**最大**网关实报窗口（进程内 hwm，切方案不清）。

    判坏数据要用「这个会话真实能达到的最大窗口」——大窗会话切到小窗方案后，
    last_result 兜底的 450K 不该被当前 256K 判成坏数据（那是真的装得下过的量）；
    而 1.3M 级的累计口径若来自 1M 模型，仍会大于 hwm 被正确归零。取不到返回 0。"""
    try:
        cur = _ctx_reported_window(s)
        hwm = int(getattr(s, "_win_hwm", 0) or 0)
        if cur > hwm:
            hwm = cur
            s._win_hwm = hwm
        return hwm
    except Exception:
        return 0


def _ctx_reported_window(s):
    """网关实报的模型真实能力窗口（last_result.modelUsage[].contextWindow）。
    仅用于「用量超窗即判坏数据」的阈值，不参与显示分母（显示走
    _session_ctx_window，settings 优先）。取不到返回 0。"""
    try:
        mu = (getattr(s, "last_result", None) or {}).get("modelUsage") or {}
        best = 0
        for k in mu:
            w = (mu[k] or {}).get("contextWindow") or 0
            if w and int(w) > best:
                best = int(w)
        return best
    except Exception:
        return 0


def _read_live_env():
    """当前 settings.json 的 env 节（活配置真源：切方案后随之变化）。
    读失败返回 {}——调用方按「未知」处理，不拦发送。"""
    try:
        p = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
        with open(p, "r", encoding="utf-8") as f:
            env = (json.load(f) or {}).get("env") or {}
        return env if isinstance(env, dict) else {}
    except Exception:
        return {}


def _session_model_window(s):
    """会话当前模型的上下文窗口——按模型下发的那一个（launch_cfg.model_window）。

    多方案并存：窗口是每个模型自己的属性，不是「当前方案」的。多个会话各用各家、
    各家各模型，全局 settings.json 里的窗口键只代表默认方案——账本（圆环分母、
    容量拦截、切换预检）必须按会话自己的模型算。没有方案（从没建过方案、直接手填
    settings.json 的机器）返回 0，调用方走原来的链。"""
    try:
        from . import launch_cfg as _lc
        prof = s._session_profile()
        if prof is None:
            return 0
        model = s.model or _lc.default_model(prof) or ""
        return int(_lc.model_window(prof, model) or 0)
    except Exception:
        return 0


def live_ctx_window(s=None):
    """会话此刻该按多大的上下文窗口算（tokens）。

    多方案并存起第一优先级是「会话当前模型的窗口」（_session_model_window，按模型
    下发、与进程实际拿到的窗口键同源）；没有方案时走原来的链：settings 的
    MAX_CONTEXT_TOKENS / AUTO_COMPACT_WINDOW → 当前模型映射里的 [1M] 后缀 → 网关实报
    （传入 s 时，作为“模型确实更大”的证据）→ 兜底 256K。返回 0 = 完全未知。

    与 _session_ctx_window 的区别：后者优先用会话 last_result 的网关实报，
    那是**旧模型旧网关**报的，切了就不成立；容量判定必须只看现在的配置。
    但不能因此把 s 参数省掉——没有窗口键的旧格式方案 / 删过键的配置，若不回落
    实报就会一律按 256K 兜底，把「小窗切大窗」误判成超窗。"""
    if s is not None:
        try:
            _mw = _session_model_window(s)
            if _mw > 0:
                return _mw
        except Exception:
            pass
    env = _read_live_env()
    for key in ("CLAUDE_CODE_MAX_CONTEXT_TOKENS", "CLAUDE_CODE_AUTO_COMPACT_WINDOW"):
        v = str(env.get(key) or "").strip()
        if v.isdigit() and int(v) > 0:
            return int(v)
    for k in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
              "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
              "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_DEFAULT_FLASH_MODEL"):
        n = str(env.get(k) or "").lower()
        if "[1m]" in n or n.endswith("1m"):
            return _CTX_WINDOW_1M
    # 无显式窗口键时，用网关实报兜底（比盲猜 256K 准）。实报只在**同一方案内**
    # 可信；跨方案时调用方仍会以这里的返回为准——但方案切换必改 BASE_URL/TOKEN，
    # 指纹热更会重启进程并刷新 last_result，短暂沿用旧实报的风险远小于
    # 「大窗被误判 256K 直接拒发」。
    if s is not None:
        try:
            _rep = _ctx_reported_window(s)
            if _rep > 0:
                return _rep
        except Exception:
            pass
    return _CTX_WINDOW_DEFAULT


def _live_config_fp():
    """活配置指纹：决定 claude 进程 env 的键集合（网关/token/模型映射/
    窗口）。env 是启动时注入的，切方案或手改设置后指纹变 → 活进程揣着
    旧 token 打新网关必 401/405，必须静默重启续上下文。返回 "" 表示读不到
    （不触发重启）。

    **只返回 16 位 hex 摘要，不含任何明文**：本值随元数据落盘
    （claude_harness.json 每个会话一份），若直接存 AUTH_TOKEN 等于把凭据
    抄进另一个文件。sha256 足以判断"配置有没有变"，且不可逆。"""
    env = _read_live_env()
    if not env:
        return ""
    keys = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY",
            "ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
            "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
            "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_DEFAULT_FLASH_MODEL",
            "CLAUDE_CODE_MAX_CONTEXT_TOKENS", "CLAUDE_CODE_AUTO_COMPACT_WINDOW")
    raw = "\x1f".join("%s=%s" % (k, env.get(k) or "") for k in keys)
    try:
        import hashlib
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    except Exception:
        return ""


def _should_run_capacity_check(eff_model, session_id, skip_capacity):
    """本条消息是否进入容量判定。

    纯函数：调用方直接喂值即可测（含 /rescue 裁剪重发的 skip_capacity 分支），
    不必起进程。
    """
    return bool(eff_model and session_id and not skip_capacity)


def _capacity_verdict(used, lwin, text, is_remote_bot, renew_ok):
    """本条消息的容量处置：'pass' / 'renew' / 'block:<文案>'。

    纯函数，测试直接喂值验行为，不需要起进程。
    次序：超窗时**远程机器人先续命**，续命成功即放行；续命失败/非机器人会话才落
    容量拦截（skip_capacity 在调用方短路，不进本函数）。/compact 永远放行——
    它是超窗唯一出口。
    """
    try:
        used = int(used or 0)
        lwin = int(lwin or 0)
    except Exception:
        return "pass"
    if used <= 0 or lwin <= 0:
        return "pass"
    if (text or "").lstrip().startswith("/compact"):
        return "pass"
    over = used >= int(lwin * 0.97)
    if not over:
        return "pass"
    if is_remote_bot and renew_ok:
        return "renew"
    return "block"


def _scheme_capacity_block(s, used, cur_win, text=""):
    """跨方案发送的**唯一**拦截依据：已用上下文放不进当前窗口才拦。

    （用户拍板）智谱与某些网关的模型映射不兼容是事实，但"能不能继续"的物理判据
    只有容量——按方案名硬拒会连"小窗切大窗也被拦"。
    规则：
      · used <=0（读不到用量）→ 放行（fail-open，不能因探测失败锁死会话）；
      · cur_win <=0（读不到当前窗口）→ 放行；
      · `/compact` 无条件放行——它是超窗唯一出口，拦了就把会话锁死；
      · used + 固定开销 <= 当前窗口安全线 → 放行（小→大、大→小皆然）；
      · 否则 → 拦截并给出该方案下的具体出路（/compact / /rescue / 换大窗
        方案 / 新建会话）。
    固定开销（system + 工具 schema）按窗口 3% 估，与既有超窗守卫同口径。
    与压缩线的关系：CLI 的自动压缩线在窗口的 90%（launch_cfg 下发时按窗口换算，
    model_table.compact_pct），这条兜底线定在 97%、高于压缩线——到了 90% CLI 自己会
    压缩，这里只在压缩没发生时（关了自动压缩、压缩失败）才拦。别把它压到与压缩线
    相同：那会在 CLI 动手之前先拦住，自动压缩永远轮不上。
    返回拦截文案或 None。"""
    try:
        used = int(used or 0)
        cur_win = int(cur_win or 0)
    except Exception:
        return None
    if used <= 0 or cur_win <= 0:
        return None
    if (text or "").lstrip().startswith("/compact"):
        return None
    if used < int(cur_win * 0.97):
        return None
    # 多方案并存：窗口是会话自己那个模型的，不再是「当前方案」的——文案点名模型。
    # 数字写成常规档位（256K / 1M），与前端会话卡同一个口径
    from . import model_table as _mt
    model = (getattr(s, "model", None) or "").strip() or "默认模型"
    return ("本会话已用上下文约 %s tokens，放不进模型「%s」的 %s 窗口。"
            "可：/compact 压缩后继续、/rescue 裁剪中部大回合、换一个大窗口的模型、"
            "或新建会话（历史消息仍可在列表中回看）"
            % (_mt.window_tag(used), model, _mt.window_tag(cur_win)))


def _reconcile_model_with_live(s):
    """会话用的方案已经不在了（被用户删了）→ 回落到默认方案的默认模型。

    多方案并存：会话的模型自带方案。「设为默认」、改别的方案的配置都不改写已有
    会话的模型。只有一种情况必须动模型：它所属的方案没了，那个端点再也找不到，
    带着旧模型名发给别家必是 400 model not found。

    规则：
      · 会话用的是默认方案（没选过，或选的正是默认那一家）→ 不动；
      · 它的方案还在 → 不动；
      · 方案没了 → conn 清空回到默认方案；旧模型名恰好在默认方案的模型表里就留着
        （同名可用，不该无谓切换），否则换成默认方案的默认模型。
    返回被换掉的旧模型名（发生了切换）或 None。调用方负责告知用户。"""
    try:
        from . import launch_cfg as _lc
        name = (getattr(s, "conn", None) or "").strip()
        if _lc.is_default_conn(name) or _lc.find_profile(name):
            return None
        old = s.model
        s.conn = None
        dflt_prof = _lc.find_profile(_lc.active_name())
        # 旧模型名默认方案里也有：留着（同名可用，不该无谓切换）
        if old and dflt_prof is not None and _lc.catalog_entry(dflt_prof, old) is not None:
            return None
        target = _lc.default_model(dflt_prof) if dflt_prof else ""
        if target and not _lc.same_model(old, target):
            s.model = target
            s.model_origin = "scheme"     # 记录来源：非用户手选，后续可再自动切
            s.live_model = None        # 旧实报随模型切换作废
            s.last_result = None       # 旧窗口/用量口径作废（容量判定不沿用旧网关实报）
            log.info("方案「%s」已被删除：会话模型 %s 回落默认方案的 %s", name, old, target)
            return old
    except Exception:
        return None
    return None


def _ts_ms(v):
    """转写行的时间戳 → epoch 毫秒（CLI 写的是 ISO-8601，Z 结尾）。读不了返回 0——调用方据此不判。"""
    s = str(v or "").strip()
    if not s:
        return 0
    try:
        import datetime
        return int(datetime.datetime.fromisoformat(
            s.replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return 0


def _live_ctx_used(s):
    """此刻上下文有多大——实时链记下的最近一次主链请求输入侧（_track_ctx_usage），
    不读转写。会话卡的「窗口快满了」预警（列表 10 秒一轮，读盘的权威值另走
    /ctx 与发送前的守卫）和 _session_ctx_used 的兜底共用。读不到、不是正数一律 0。"""
    try:
        v = int(getattr(s, "ctx_used_live", 0) or 0)
    except (TypeError, ValueError):
        return 0
    return v if v > 0 else 0


def _session_ctx_used(s):
    """会话已用上下文 tokens（/ctx 与 set_model 窗口预检共用）。
    读数按会话归哪个基座管分两路：旧会话倒扫转写尾部（_jsonl_ctx_scan）；基座会话读会话库
    （_store_ctx_scan）——库里的用量跨进程重启都在，不随会话对象重建归零。两路都读不到时用实时链
    记下的最近一次主链请求输入侧兜底（_live_ctx_used）。last_result 只贡献窗口
    （contextWindow）。返回 (used, window, compacted)。"""
    used, window = _live_ctx_used(s), 0
    lr = getattr(s, "last_result", None) or {}
    try:
        mu = lr.get("modelUsage") or {}
        for k in mu:
            w = (mu[k] or {}).get("contextWindow") or 0
            window = max(window, int(w))
    except Exception:
        pass
    reset_at = int(getattr(s, "ctx_reset_at", 0) or 0)
    store = (getattr(s, "engine", None) or engine_of(getattr(s, "session_id", ""))) == ZCODE
    found, scan, compacted = (_store_ctx_scan(s, reset_at) if store
                              else _jsonl_ctx_scan(s, reset_at))
    if found or compacted:
        used = scan
    # 兜底读数（!found）超窗判坏归零（用户实锤「1.3M/500.0K 假 100%」：累计口径
    # 的假读数不画在 500K 分母上，前端显示「首轮回复后统计」，下轮 jsonl 校准
    # 自愈）。兜底值本就不取 result 帧的 usage（整回合各次请求的累加，见
    # _track_ctx_usage），单次请求的真实用量物理不可能超窗，超窗即坏数据。
    # 阈值用**历史最大实报窗口 hwm**（每次 result 到达时更新、切方案不清）：
    # 跨方案后 used 可能**合法地**超过当前方案窗口（大窗会话切小窗）——那是必须
    # 被容量判定拦下的真实值，绝不能当坏数据归零（归零=放行→打进小窗网关 400）；
    # 「1M 会话切 256K 后 last_result 兜底 450K」也不该被当前 256K 误杀，而 1.3M
    # 级累计口径仍大于 1M 被归零。hwm 只在进程内存（进程重启后 last_result 也没了，
    # used 只能来自 jsonl 或 0，安全）。jsonl 真值（found）一律保留，超窗就是超窗，
    # 交给 _scheme_capacity_block 拦。
    if not found:
        try:
            _hwm = max(_ctx_window_hwm(s), _ctx_reported_window(s) or 0,
                       live_ctx_window(s) or 0)
            if _hwm and used > _hwm:
                used = 0
        except Exception:
            pass
    # 把取值来源带给调用方（/ctx 据此让前端区分「合法超窗」与「累计口径坏数据」）。
    # jsonl / store=权威真值；lastResult=兜底值
    s._ctx_used_source = ("store" if store else "jsonl") if found else ("lastResult" if used else "none")
    return used, window, compacted


def _jsonl_ctx_scan(s, reset_at):
    """旧会话的容量读数：转写尾部倒扫最新非零 usage（跳过子代理行）。撞压缩边界归零——/compact
    后旧值全部过期；进程里记着压缩时刻的，倒扫到的读数行早于它同样归零——尾部 1MB 里找不到边界
    不等于没压缩过。返回 (found, used, compacted)。"""
    import glob as _glob
    path = None
    proj = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    for cand in _glob.glob(os.path.join(proj, "*", s.session_id + ".jsonl")):
        path = cand
        break
    found = False
    compacted = False
    used = 0
    if path:
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 1048576))     # 尾部 1MB（大行/多附件保险）
                tail = f.read().decode("utf-8", errors="replace")
            for raw in reversed(tail.splitlines()):
                raw = raw.strip()
                if '"isCompactSummary":true' in raw:
                    if not found:
                        compacted = True
                        used = 0
                    break
                if '"type":"assistant"' not in raw or '"usage"' not in raw:
                    continue
                if '"isSidechain":true' in raw:
                    continue
                try:
                    o = json.loads(raw)
                except Exception:
                    continue          # 块首半行被截断，跳过
                uu = (o.get("message") or {}).get("usage") or {}
                v = (uu.get("input_tokens") or 0) + (uu.get("cache_read_input_tokens") or 0) \
                    + (uu.get("cache_creation_input_tokens") or 0)
                if isinstance(v, int) and v > 0:
                    if reset_at and 0 < _ts_ms(o.get("timestamp")) < reset_at:
                        # 这条读数在最近一次压缩之前。压缩之后主链在等后台子代理的那段时间里，转写照样
                        # 被子代理的行撑大，压缩边界早被挤出尾部这 1MB——按「撞到边界才归零」就把压缩前
                        # 的读数当成当前值报回去（用户实测「切到会话a，上下文一直显示86%」）
                        compacted = True
                        used = 0
                        break
                    used = v
                    found = True
                    break
        except OSError:
            pass
    return found, used, compacted


def _store_ctx_scan(s, reset_at):
    """基座会话的容量读数：会话库里最近一次主链请求的输入侧。上下文整体换过（压缩、迁移、回退）
    之后的读数才算数；换了之后还没发过请求的，按「刚换过」报零。返回 (found, used, compacted)。"""
    from . import zcode_store
    try:
        used, compacted = zcode_store.context_used(s.sid, s.session_id, reset_at)
    except Exception:
        log.warning("读会话库里的容量读数失败 sid=%s", getattr(s, "sid", None), exc_info=True)
        return False, 0, False
    return used > 0, used, bool(compacted)


def store_ctx_used(s):
    """会话库里此刻的容量读数（基座会话用；token 数，读不到是 0）。上下文换过之前的读数不算——
    重建会话对象时给进程内存里的实时读数垫上第一笔，会话卡的「窗口快满了」预警只看那一笔，
    不垫的话重启后要等下一次请求才亮。"""
    try:
        return int(_store_ctx_scan(s, int(getattr(s, "ctx_reset_at", 0) or 0))[1] or 0)
    except Exception:
        return 0


# 网关模型上下文窗口（tokens）：模型名带 [1M] 后缀 = 1M 窗口变体，
# 其余默认 256K（实测报错原文 maximum context length 262144）。
# 1M 是 Claude Code 自己认的十进制 1000000（= model_table.WINDOW_1M；它对窗口有硬上限，
# 见那里的 CLI_WINDOW_MAX）——tests/test_scheme_capacity.py 钉着两处一致
_CTX_WINDOW_1M = 1000000

_CTX_WINDOW_DEFAULT = 262144


def _session_ctx_window(s):
    """窗口判定优先级链。**用户设置优先**（用户实锤：切过 API 后模型名/
    网关实报仍带 1M，而 CLI 实际按 settings 的 500K 压缩——显示必须与
    实际压缩线一致，否则 50% 的环已经是压缩线了）。取值顺序，第一个可用生效：
      1. 用户设置：settings.json 的 CLAUDE_CODE_MAX_CONTEXT_TOKENS /
         CLAUDE_CODE_AUTO_COMPACT_WINDOW —— CLI 就按它压，显示必须对齐
      2. 网关实报：last_result.modelUsage[].contextWindow（未配置时用）
      3. 模型名 [1M] 后缀
      4. 兜底 262144
    窗口不让用户选，只走自动链（用户定调：窗口选择器退役）。

    多方案并存：最前面加一档「会话当前模型的窗口」——多个会话各用各家各模型，
    下面第 1 档读的全局 settings.json 只代表默认方案。"""
    # 0. 会话当前模型的窗口（按模型下发、与进程实际拿到的窗口键同源）
    try:
        _mw = _session_model_window(s)
        if _mw > 0:
            return _mw
    except Exception:
        pass
    # 1. 用户设置（CLI 的实际压缩线，最高优先级）
    try:
        import json as _json
        _sp = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
        with open(_sp, "r", encoding="utf-8") as f:
            _env = (_json.load(f) or {}).get("env") or {}
        for key in ("CLAUDE_CODE_MAX_CONTEXT_TOKENS",
                    "CLAUDE_CODE_AUTO_COMPACT_WINDOW"):
            v = str(_env.get(key) or "").strip()
            if v.isdigit() and int(v) > 0:
                return int(v)
    except Exception:
        pass
    # 2. 网关实报
    try:
        mu = (getattr(s, "last_result", None) or {}).get("modelUsage") or {}
        for k in mu:
            w = (mu[k] or {}).get("contextWindow") or 0
            if w and int(w) > 0:
                return int(w)
    except Exception:
        pass
    # 3. 模型名 [1M] 后缀（显式选择）
    for n in (s.model, available_models().get("default"), s._eff_model()):
        n = (n or "").lower()
        if "[1m]" in n or n.endswith("1m"):
            return _CTX_WINDOW_1M
    # 4. 兜底
    return _CTX_WINDOW_DEFAULT
