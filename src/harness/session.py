# -*- coding: utf-8 -*-
"""harness.session —— stream-json 会话对象：进程生命周期、输入账本与自动泵、事件层，以及会话级的容量判定与上下文窗口口径。"""
import base64
import json
import os
import re
import subprocess
import threading
import time
import logging
from collections import deque
log = logging.getLogger(__name__)
from src.harness.claude_conn import _resolve_claude_exe, _trust_workspace
from .askmcp import _ask_mcp_cfg_path, team_tool_names
from .bridges import (TOKEN_RULES, LANGUAGE_RULES, RENEW_NOTE_PREFIX, TEAM_NOTE_PREFIX, _bridge_fp,
                      ai_browser_bridge_text,
                      ask_bridge_text, confirm_bridge_text, team_lead_bridge_text,
                      team_member_bridge_text)
from .consts import _sessions, _sessions_lock
from ..eventlog.log import SessionEventLog
from ..eventlog.types import new_turn_id
from .meta import _meta, _meta_load, _meta_lock, _meta_save
from .models import available_models
from .team.archetypes import WORKER_PERSONA, disallowed_tools
from .transcript import (INTERRUPTED_TEXT, TURN_ERROR_BRIEF, _notice_log_append, _sysnote_of,
                        _tool_summary, _trace_append, renew_turn_text, re_title, _cap_note)
from src.core import capability as _capability


# harness_ask 目录里属于本模块的启动文件：<会话号前 16 位>_launch.json（--settings 覆盖
# 文件），以及写了一半的 .tmp（_write_launch_file）。_agents.json 是已退役的角色定义
# 文件，不再产生——清扫规则留着，把上次运行遗留的清掉。同目录里 askmcp 的
# <会话号前 16 位>.json 不在其中
_LAUNCH_FILE_RE = re.compile(r"^[0-9a-f]{16}_(launch|agents)\.json(\.\d+\.\d+\.tmp)?$")
_PROC_BOOT = time.time()     # 本进程起跑时刻（模块导入即取）：比它早的文件不是本进程写的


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


def _profile_for_conn(conn, cached=True):
    """一个会话该用哪一家方案。conn 是会话选的方案名：没选过（空）或选的正是默认那一家
    = 默认方案，它的 env 以全局 settings.json 现值为准（用户手改过 settings 还没存方案时，
    默认方案的会话跟着现值走——与旧行为一致）；别的方案用自己的快照。找不到返回 None
    （conn 指着一个已被删除的方案）。cached 只给界面轮询用；起进程前现读。
    只认 conn、不要会话对象：子代理模型面板问一个不在内存的会话时，按档案里记的 conn
    算（routes.harness_subagent_model_info），不必把档案加载成会话对象。"""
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
    # 默认方案的通用子代理模型在全局 config（子代理模型面板写的就是那里）——以现值为准，
    # 不用方案快照里那份（它只在面板保存 / 存方案时才同步）
    try:
        prof = dict(prof, harness_roles={"subagent_model": _lc.global_subagent_model()})
    except Exception:
        pass
    return prof


class HarnessSession:
    """一个 stream-json harness 会话（kind='harness'）。

    元数据（sid/title/model/cwd/session_id）持久化；进程是易耗品——
    闲置被回收、切回自动复活（--resume 续上下文）。port_id 稳定 =
    harness:<sid8>，前端 tab 与后端会话一一对应。
    """

    kind = "harness"

    def __init__(self, sid, cwd=None, model=None, session_id=None, title="", name=None,
                 permission=None, think=None, lineage=None, conn=None,
                 team=None, team_root=None, team_name=None, team_archetype=None,
                 team_locked=False):
        self.sid = sid
        self.port_id = "harness:" + sid[:8]
        self.cwd = cwd or os.path.expanduser("~")
        self.model = model or None
        # 多方案并存：会话选的模型属于哪个方案。模型名是各家私有的（同名模型也可能
        # 两家都有），光记模型名定不了端点。空 = 默认方案（写在那份全局 settings.json
        # 里的那一家）——升级前的会话与没选过模型的新会话都是这样，零迁移
        self.conn = (str(conn or "").strip() or None)
        self.session_id = session_id or None    # claude 侧真实会话 id（复活用）
        # 血统链（用户铁律「续命/重开可以，历史回放不能丢」）：超窗续命等场景换过的
        # 新会话 session_id 依序记录，transcript_for 按链把新旧 jsonl 串起来渲染
        # ——用户视角回放永远完整。
        self.lineage = list(lineage) if lineage else []
        self.title = title or ""
        self.name = name or None    # --name：peer 网络里别人按它寻址
        # 权限模式（auto=现状自动执行；confirm=写操作前 ask_user 确认）与思考等级
        # （None=CLI 自主；low/medium/high/max → MAX_THINKING_TOKENS）。都随会话
        # 持久化，新会话 connect 时指定。
        self.permission = permission if permission in ("auto", "confirm") else "auto"
        self.think = think if think in ("low", "medium", "high", "max") else None
        self.created = int(time.time() * 1000)
        self.last_active = self.created
        # ---- 运行时（进程相关，不持久化）----
        self._proc = None
        # 当前 CLI 进程代锚点（ms，Popen 落笔）——子代理投影的静默判死用它做代次
        # 判别：本代派发的代理生死随本进程，进程活即活（守望/长静默工具型转写可
        # 静默小时级）；前代派发（跨代残影）不豁免
        self._proc_started_ms = 0
        # stderr 取证环形缓冲——_drain_stderr 逐行写入（良性过滤之前，全量留痕），
        # 进程死亡取证（_reader_loop finally 的退出日志）快照末尾
        self._stderr_tail = deque(maxlen=64)
        # kill/revive 原子段锁（RLock——热更路径 kill_proc→revive_if_dead 重入同锁）。
        # 规则：任何「查 alive → start()」序列必须持本锁，防并发复活双 Popen
        # （threaded=True 下双 /send 同穿 alive=False 检查窗）
        self._start_lock = threading.RLock()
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
        # peer 回传扫描态。_tr_sid 记路径归属的 session_id（续命/resume 换代后
        # 旧路径作废重找）；_tr_lock 防 reader 线程与回传兜底轮询线程并发扫同一
        # 文件（偏移竞争会重复 emit peer 气泡）
        self._tr_sid = None
        self._tr_lock = threading.Lock()
        # 交互式提问：MCP 工具调用发起的待答问题
        #   {req_id, title, questions, answer, done, ts}
        self.ask = None
        self.ask_lock = threading.Lock()
        # 事件溯源：events/_seq/clients 三件套都在 SessionEventLog（信封注入/
        # 锁内 seq/epoch 断点续传/协议截断/投影归约，见 src/eventlog/）。
        # 旧属性 _seq 保留为只读属性（to_meta/续命位点读）。
        self.log = SessionEventLog(self.sid)
        self._turn_id = None       # 当前回合 id（turn_* 事件与信封 turn 字段用）
        self._turn_msg_ids = set() # 本回合已见的主链助手消息号（result 归属判定用）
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
        # 本进程的 --settings 启动覆盖文件（多方案并存：端点、密钥、档位与窗口都写在
        # 里面）。start 时写、kill 与进程自然退出时删，见 _launch_files_cleanup
        self._launch_file_path = None
        # 后台子代理在飞登记表（用户拍板「子代理允许在后台自行执行，前台主会话可以
        # 继续进行新的对话」）：主链 result 到达即正常收回合（不 hold、busy 落），
        # 子代理在后台自己跑；登记表供胶囊/探活与防杀判定（bg_busy——自动重启/回收
        # 路径见到它就跳过，免得杀掉唯一承载子代理的进程）
        self._bg_tasks = {}      # tid → {"t0","desc","aid","task_id"}
        # 本进程登记过的真子代理 tid 集——后台 Bash 的 task_notification 也走
        # 同一分支，靠它区分，防止把 Bash 工具行当子代理收口（会误标工具行终态）。
        self._sub_tids = set()
        # 后台 Bash（run_in_background）在飞登记表（用户拍板「后台任务执行时，
        # 我得知道有几个后台在执行、运行多久了」）。CLI 对后台 Bash 也发
        # task_started/task_notification，但 subagent_type 为空——与真子代理靠
        # 这一个字段天然分开，所以被 _emit_task_mirror 刻意排除（fire-and-forget
        # shell 不该单独登记为子代理）。这里只**另外**登记一份给前端看，不碰 _bg_tasks/
        # _sub_tids 那套在飞登记。desc 从 tool_use 输入补（实测 task_started
        # 帧不带 description，tool_use 里有）。
        self._bg_shells = {}      # tid → {"t0","desc","cmd"}
        self._bg_tool_desc = {}   # tool_use_id → {"desc","cmd"}（tool_use 到达时记）
        self._held = False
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
        # ---- Agent Teams（用户拍板「三角色不要，整体换成 Agent Teams」）----
        # team：团队模式开关，会话级、默认开（用户拍板）。只对负责人会话有意义：
        #   开着就带团队工具与负责人版协作约定。机器人会话关。
        # team_root：本会话是团队成员时记负责人（Lead）会话的 sid；None = 不是成员。
        #   成员是独立会话（用户拍板）：身份随 MCP 配置文件走、可靠；能自动压缩、
        #   闲置回收后能续聊、可以有自己的模型与方案。
        # team_name / team_archetype：成员在任务板上的名字与原型。
        self.team = True if team is None else bool(team)
        self.team_root = (str(team_root).strip() or None) if team_root else None
        self.team_name = str(team_name or "").strip() or None
        self.team_archetype = str(team_archetype or "").strip() or None
        # team_locked：这个会话的团队开关不可改。谁建的会话谁定（如机器人会话——远程
        # 没人看着，成员的产出没人核对）；锁着的一律算关，开关接口拒绝、界面不画开关
        self.team_locked = bool(team_locked)
        if self.team_locked:
            self.team = False
        if self.team_root:
            self.team = True
        # 会话级「还没返回的工具调用」：tool_use_id → {name, brief, at}。任务管理
        # 面板上「当前在干什么」读它（负责人与成员共用）；空 = 此刻没有在跑的
        # 工具（思考中 / 空闲）。只记主链，子代理事件不算
        self._cur_tools = {}
        # 用户叫停过（点了「停止」）：之后团队通知不许再把这个会话拉起来，直到用户再开口。
        # _team_held：叫停期间压下的团队通知（合并成一段），用户再开口时放回收件箱补投。
        # 只在内存里，不随档案落盘——重启后通知恢复照常驱动（那时成员进程也不在了）
        self._team_halt = False
        self._team_held = ""
        # 用户 @ 了这个成员（团队：用户直接下达）：这一回合是那条消息触发的，收尾时把
        # 最终文字回显给用户。只在内存里。team_direct_text 是那句话的摘要（任务面板的卡片
        # 标题用：用户直接下的指示不在任务板上，名下没任务也别说它「还没有分到任务」）
        self.team_direct_turn = False
        self.team_direct_text = ""

    # ---- 元数据同步 ----
    @property
    def _seq(self):
        """只读兼容属性：事件序号真源在 log.store（分配在锁内）。"""
        return self.log.last_seq

    def to_meta(self):
        _inbox, _gen = self._inbox_snapshot()   # 单临界取二元组（快照与世代原子）
        return {"sid": self.sid, "title": self.title, "model": self.model,
                "cwd": self.cwd, "session_id": self.session_id,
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
                # Agent Teams：团队开关与成员身份随档案落盘——成员会话被闲置回收、
                # worker 重启后重建对象，靠这几项认回它是谁
                "team": bool(getattr(self, "team", True)),
                "team_locked": bool(getattr(self, "team_locked", False)),
                "team_root": getattr(self, "team_root", None) or None,
                "team_name": getattr(self, "team_name", None) or None,
                "team_archetype": getattr(self, "team_archetype", None) or None,
                # 旧盘面残留的大回合 hold 标记（升级前的进程写过 meta.held=true）：
                # 重启的新进程据此补发 turn_complete 解前端挂死，见 stale_hold_repair。
                # 现在不再置 hold，本字段对新会话恒 False
                "held": bool(self._held),
                # 上下文被整体换过的时刻随档案落盘——只在内存里的话，闲置回收、重启之后重建的对象
                # 没有它，压缩边界早被挤出转写尾部 1MB 的会话切回去看到的又是压缩前的旧读数
                "ctx_reset_at": int(getattr(self, "ctx_reset_at", 0) or 0)}

    def sync_meta(self):
        """落一份会话元数据，返回落盘成没成（meta 写失败返回假，不抛）。"""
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

    # ---- Agent Teams：本会话在团队里是谁 ----

    def _team_role(self):
        """本会话的团队身份：member = 团队成员；lead = 团队负责人且团队开着；
        None = 没开团队。决定 MCP 配置里带哪版团队工具、
        系统提示里带哪段协作约定。"""
        if getattr(self, "team_root", None):
            return "member"
        if getattr(self, "team", True):
            return "lead"
        return None

    def _team_text(self):
        """本会话的团队提示全文：成员 = 成员版协作约定 + 它那个原型的身份说明；
        负责人且团队开着 = 负责人版协作约定；其余空串。系统提示与引导词指纹
        （bridges._bridge_fp）都从这里取——两处同源，开关一变指纹就变。"""
        role = self._team_role()
        if role == "lead":
            return team_lead_bridge_text()
        if role == "member":
            from .team.archetypes import ARCHETYPES
            persona = (ARCHETYPES.get(getattr(self, "team_archetype", None) or "", {})
                       .get("persona") or WORKER_PERSONA)
            return team_member_bridge_text() + "\n\n" + persona
        return ""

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

    def _write_launch_file(self, kind, data):
        """把本进程的启动文件写进数据目录（按会话 + 类型命名，每次 start 覆写，kill 时
        随 _launch_files_cleanup 删）：kind 现在只有 "launch"（--settings 覆盖文件）。覆盖
        文件的内容含这一家的密钥——它和方案表、settings.json 一样是本机明文配置，落在
        同一个数据目录里，不放系统临时目录。返回正斜杠路径（cmd shim 会吞反斜杠转义）；
        写不了返回 None（调用方不传那个参数：--settings 缺了进程退回读全局
        settings.json）。"""
        from src import app_state as _st
        try:
            d = os.path.join(_st.STATE_DIR, "harness_ask")
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, "%s_%s.json" % (self.sid[:16], kind))
            tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            _st.replace_retry(tmp, p, budget=_st.REPLACE_WAIT)
            return p.replace("\\", "/")
        except Exception:
            return None

    # ---- 进程生命周期 ----
    def start(self):
        # 起进程前自愈：base_url 若指向自家代理但代理没在跑（上次强杀残留），
        # claude 读到死端口会全部请求失败——先恢复直连再 Popen（幂等，直连零开销）
        try:
            ensure_direct_if_proxy_down = _capability.lookup("net", "proxy").ensure_direct_if_proxy_down
            ensure_direct_if_proxy_down("claude_start")
        except Exception:
            pass
        exe, is_shim = _resolve_claude_exe()
        argv = (["cmd.exe", "/c", exe] if is_shim else [exe])
        # 思考 / 正文逐字流出：定稿的整条消息仍随后到达、以它为准，流式帧只推进
        # 投影、不进事件日志（见 _on_stream_event）
        argv += ["-p",
                 "--input-format", "stream-json",
                 "--output-format", "stream-json",
                 "--verbose",
                 "--include-partial-messages",
                 "--permission-mode", "auto"]
        # 多方案并存：本进程该用哪一家先算出来（端点、密钥、档位、窗口），后面的
        # 引导词都按它来。任何失败都不阻塞启动——算不出来就是「没有方案」，
        # 进程照旧读全局 settings.json
        _before_via = (getattr(self, "_launch", None) or {}).get("via")   # 上一次启动走的那条路
        self._launch = None
        try:
            self._launch = self._launch_plan()
        except Exception:
            self._launch = None
        # Agent Teams 的成员会话：不带交互提问引导、按原型硬禁写工具（身份说明在团队
        # 提示里，见 _team_text）
        _is_member = bool(getattr(self, "team_root", None))
        # 注册交互式提问 MCP（ask_user）。--permission-mode auto 下任何未预授权的
        # 工具都会被权限系统拦下并自动拒绝（headless 没有提示通道），所以必须用
        # --allowedTools 预授权，否则 ask_user 调用直接失败。--mcp-config 是追加式
        # 的（实测：内置 codegraph/headroom 等仍在），不会覆盖用户已有的 MCP。
        # Agent Teams：团队工具挂在 harness server 里，按本会话的身份给——成员会话
        # 给成员版，开了团队的负责人会话给负责人版，没开的不带（省 token）
        _team_role = self._team_role()
        _cfg = _ask_mcp_cfg_path(self.sid, self.permission, team_role=_team_role)
        if _cfg:
            argv += ["--mcp-config", _cfg]
            # 成员会话没有 ask_user（见 askmcp._ask_mcp_cfg_path）；团队工具
            # 全名从清单出，不手抄
            _tools = [] if _team_role == "member" else ["mcp__harness__ask_user"]
            _tools += ["mcp__harness__" + _n for _n in team_tool_names(_team_role)]
            argv += ["--allowedTools", ",".join(_tools)]
        parts = [LANGUAGE_RULES,
                 TOKEN_RULES,
                 self._team_text(),
                 "" if _is_member else ask_bridge_text(),
                 ai_browser_bridge_text()]   # 常驻功能：每条会话都带（无开关）
        if self.permission == "confirm":
            parts.append(confirm_bridge_text())
        sys_prompt = "\n\n".join(p for p in parts if p)
        # 记注入时的引导词指纹——系统提示是进程启动参数，活会话不会因代码
        # 升级换新词。send 前对指纹热更。
        self.bridge_fp = _bridge_fp(team_text=self._team_text())

        # --settings 启动覆盖文件 = 本会话的端点、密钥、档位与窗口（launch_cfg：会话的
        # 模型自带方案）。一个进程一个文件、每次 start 覆写、kill 时删
        # （_launch_files_cleanup）。任何失败都不阻塞启动——写不了覆盖文件的会话退回
        # 「读全局 settings.json」的旧行为
        cfg = {}
        if self._launch is not None:
            cfg["env"] = self._launch["env"]
        if cfg:
            _p = self._write_launch_file("launch", cfg)
            if _p:
                self._launch_file_path = _p
                argv += ["--settings", _p]
        # Agent Teams：成员按原型硬禁工具（审核者、探查者只读）。走启动参数比写在
        # 身份说明里的约束硬；负责人会话不禁
        _dis = disallowed_tools(getattr(self, "team_archetype", None)) if _is_member else []
        if _dis:
            argv += ["--disallowedTools", ",".join(_dis)]
        if sys_prompt:
            argv += ["--append-system-prompt", sys_prompt]
        if self.name:
            argv += ["--name", self.name]     # peer 网络里的寻址名
        # 复活：claude 侧已有真实 session_id → --resume 续上下文
        if self.session_id:
            argv += ["--resume", self.session_id]
        if self.model:
            # 用户实锤「claude 进程退出 unrecognized_model deepseek-flash[1m]」
            # 会话直接死亡：CLI 新版校验模型注册表，自定义网关模型带 [1m]/[1M]
            # 上下文后缀被拒收→进程退出→会话死。argv 剥后缀（网关本就不认）；
            # self.model 保留全名——上下文窗口账本仍读后缀定 1M 档
            argv += ["--model", re.sub(r"\[[^\]]+\]$", "", self.model)]
        env = self._doc_env(dict(os.environ))
        env.setdefault("TERM", "dumb")
        # 关掉 CLI 对后台 shell 的「闲置+内存吃紧」收割（官方开关，CLI 自述只在
        # 进程环境里设置才生效）——CLI 判闲置只看主对话，后台命令一跑主对话必然
        # 安静，内存一紧张长任务就被它杀了（用户拍板「注入」）。超时限那档收割
        # 不归这个开关管，发生时通知里会如实写原因
        env["CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP"] = "1"
        # 思考等级 → CLI 的 MAX_THINKING_TOKENS（透传到网关/模型侧的 thinking
        # budget；不支持时被忽略，无害）
        if self.think:
            env["MAX_THINKING_TOKENS"] = str(
                {"low": 4096, "medium": 10240, "high": 20480, "max": 31999}[self.think])
        _trust_workspace(self.cwd)
        # 记录本进程启动时注入的网关配置指纹（与 env 注入同源）。send 前与
        # settings.json 现值比对，变了就换新进程——否则切方案后旧进程拿旧
        # token/旧模型名打新网关必 401/405/400。
        try:
            self._env_fp = (self._launch["fp"] if self._launch is not None
                            else _live_config_fp() or None)
        except Exception:
            self._env_fp = None
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._proc = subprocess.Popen(
                argv, cwd=self.cwd, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=flags)
        except Exception:
            # Popen 失败时（cwd 不存在/权限/解释器缺失）临时 settings 文件已经
            # 写盘且没有别的清理路径 → 每次失败泄漏一个 claude_audit_*.json 到
            # %TEMP%。这里补一次清理再原样抛出。
            self._launch_files_cleanup()
            raise
        # 回合状态随新进程清零
        self.alive = True
        self.busy = False
        self._proc_started_ms = int(time.time() * 1000)   # 进程代锚点
        # 本进程实例已见的 init 事件数——第 2 个起是「新回合起跑」
        # （CLI 自发回合：后台任务完成通知/协作回传续跑），据此补置 busy
        self._init_n = 0
        self.last_active = int(time.time() * 1000)
        self.reader = threading.Thread(target=self._reader_loop, daemon=True)
        self.reader.start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        # 重试代理没了（被停 / 端口被占）：这个会话这一轮直连，没有自动重试——用户该知道。
        # 只在「上一次不是直连」（含第一次启动）的那一下说一次。放在这里而不是只放在
        # 配置热更那一处：会话第一次起来就是直连时也要有人说
        try:
            _L = self._launch
            if _L and _L["via"] == "direct" and _L["why"] \
                    and _before_via != "direct":
                self.emit({"kind": "sysnote",
                           "text": "[重试代理] %s——这个会话暂时直连，没有自动重试；"
                                   "代理恢复后自动接回" % _L["why"]})
        except Exception:
            pass

    def _launch_files_cleanup(self):
        """删本进程的 --settings 启动覆盖文件并清引用（claude 启动时已读完；revive 重启
        会重建新文件）。kill_proc 与 reader loop 自然死亡路径（finally 不走 kill_proc）都
        要调——漏后者的话 revive 的 start() 覆写 _launch_file_path，旧文件每次死亡-复活
        泄漏一个（覆盖文件里有这一家的密钥）。"""
        _p = getattr(self, "_launch_file_path", None)
        if _p:
            self._launch_file_path = None
            try:
                os.remove(_p)
            except Exception:
                pass

    def kill_proc(self, quiet=False):
        """只杀进程保元数据与事件缓冲（闲置回收/复活前清理用）。
        强杀会让 claude 来不及清理 peer 注册条目（~/.claude/sessions/<pid>.json），
        残留条目指向死 pid——下次 ListAgents 会看到幽灵会话，所以杀完主动清理
        自己那条注册。
        quiet=True 吞掉随之而来的 exit 事件：会话内切模型重启进程是计划内动作，
        不该弹「会话进程已结束」吓人。进程已死透（reader loop 早已收尾）时不设
        _suppress_exit——标志位无人消费会残留，吞掉下一次真正的意外退出。
        整体持 _start_lock：kill 是 revive 的前置清理，两段各自持锁会在间隙漏进
        并发 start（proc.kill/wait ≤2s 有界 IO，可入锁）。"""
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
            self.bg_in_flight_clear()   # kill=子代理全灭，在飞登记同步清
            self._launch_files_cleanup()
            if quiet:
                proc_alive = bool(self._proc and self._proc.poll() is None)
                if proc_alive:
                    self._suppress_exit = True
            self.ask_cancel()       # 别让 MCP 侧的提问继续空转等
            proc, self._proc = self._proc, None
            if proc is not None:
                pid = None
                try:
                    pid = proc.pid
                    if proc.poll() is None:
                        proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass
                if pid or self.session_id:
                    _cleanup_peer_reg(pid, self.session_id)
        # 进程没了，它派出的子代理也都停了。放在启动锁之外——那把锁里不碰投影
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

    def _reconcile_vendor(self):
        """会话用的方案已经不在了（被用户删了）→ 回到默认方案，并告诉用户：前端出一条分割线。
        返回被换掉的旧模型名，没换是 None。两处调用：发送前的配置检查（进程活着）、
        revive_if_dead（进程不在了的闲置会话）。"""
        _old_conn = (self.conn or "").strip()
        try:
            _swapped = _reconcile_model_with_live(self)
        except Exception:
            return None
        if _swapped:
            try:
                from .claude_default import active_scheme_name
                _new_conn = active_scheme_name()
            except Exception:
                _new_conn = ""
            # 分割线写「方案-模型」：回落前后的方案各是哪家都写清楚
            _old = ("%s-%s" % (_old_conn, _swapped)) if _old_conn else _swapped
            _new = ("%s-%s" % (_new_conn, self.model)) if _new_conn else self.model
            self.emit({"kind": "model_switched",
                       "text": "%s → %s（这个会话用的方案已被删除，"
                               "回落默认方案）" % (_old, _new)})
            try:
                self.sync_meta()
            except Exception:
                pass
        return _swapped

    def revive_if_dead(self, fresh=False):
        """已死会话复活（有 claude session_id 才能续上下文）。返回能否用。
        整体持 _start_lock 且锁内复查 alive（双检）——与 kill_proc 同锁原子，
        并发复活只允许一个 start() 胜出。
        fresh=True：没有 session_id 也起（没有可续的上下文，就开个新的）。给「配置
        变了、进程是我们自己 kill 的」那几处热更用——进程是我们杀的，就得由我们拉
        回来。接口层用户主动发消息的那几处不带：那是会话自己死的，没有上下文可续
        时如实报失效（不悄悄开一个新会话把消息发出去）。
        闲置会话（进程不在了）先核一遍它用的方案还在不在：发送前那段配置检查只在
        进程活着时做，这里不核的话，拉起来的进程读全局 settings.json、命令行里却
        还带着已删方案的模型名。"""
        if not self.alive:
            self._reconcile_vendor()          # 锁外：emit 走事件投影，不与 _start_lock 交叉
        with self._start_lock:
            if self.alive:
                return True
            if not self.session_id and not fresh:
                return False
            try:
                self.start()
                return True
            except Exception:
                return False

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

    # ---- Agent Teams：会话级「当前在干什么」----
    def _tool_track(self, o):
        """记下主链这一次发出的工具调用（任务管理面板上成员卡的「当前在干什么」）。
        子代理事件不算。只记内存、零盘 IO；工具返回到达时摘掉（_tool_track_result），
        回合终结整表清空（_turn_end）。
        message 可能不是对象（legacy 形态是字符串）——自己兜住。
        顺带记后台 Bash 的命令摘要（真源就是 tool_use 输入——实测 task_started 帧
        不含 description，而这里的 input.description 一直接着。按 tool_use id 记下，
        等 task_started 帧到了按 tid 补；给它看的是前端的「N 个后台命令」胶囊）。"""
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
            if name == "Bash" and inp.get("run_in_background"):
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
            brief = str(_tool_summary(name, b.get("input")) or "")
            # 旧实例/测试构造（__new__ 不跑 __init__）缺属性时惰性补（与上面同款）
            if getattr(self, "_cur_tools", None) is None:
                self._cur_tools = {}
            self._cur_tools[str(b["id"])] = {"name": name, "brief": brief[:200],
                                             "at": int(time.time() * 1000)}
            if len(self._cur_tools) > 64:     # 防无界增长（返回永远不来的调用）
                self._cur_tools.pop(next(iter(self._cur_tools)))

    def _note_task_notification(self, o):
        """<task-notification> 的 user 行 → 一条 sysnote（与转写重建同一判据 transcript._sysnote_of：
        去掉首尾空白、完整开闭标签对才认、超长时截到 8000 字并保住闭合标签）。实时只发这一种；其余注入行实时不产。"""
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

    def _note_task_frame(self, o):
        """实时 CLI 只发 system/task_notification 帧、不重放转写里那条 <task-notification> user 行，
        读线程 _note_task_notification 收不到它（实测 live 流 0 条这种 user 帧）。从帧字段拼回同形
        文本补一条 sysnote——被叫醒回合的标题才实时写得出任务摘要，与重建同口径；不补的话标题
        只能落兜底文案，刷新重建后才对。"""
        _tn = self._task_notify_text(o)
        if _tn:
            self.emit({"kind": "sysnote", "text": _tn})

    @staticmethod
    def _task_notify_text(o):
        """system/task_notification 帧 → 转写里那条 <task-notification> 同形文本（缺字段即空串）。
        实时流不发那条 user 行，只有这帧——按帧的字段拼回，让前端的 bgNoteTitle 与重建读同一形态。
        与转写路径同一规则（transcript._cap_note：超长时截到 8000 字并保住闭合标签），两边形态一致。不保证
        逐字相等：宿主写进转写的字段值若带 HTML 实体，这里是裸字符（前端 tagText 会还原，标题不受影响）。"""
        status = str(o.get("status") or "").strip()
        summary = str(o.get("summary") or "").strip()
        if not status and not summary:
            return ""
        parts = ["<task-notification>"]
        for tag in ("task_id", "tool_use_id"):
            v = str(o.get(tag) or "").strip()
            if v:
                parts.append("<%s>%s</%s>" % (tag.replace("_", "-"), v, tag.replace("_", "-")))
        if status:
            parts.append("<status>%s</status>" % status)
        if summary:
            parts.append("<summary>%s</summary>" % summary)
        parts.append("</task-notification>")
        return _cap_note("\n".join(parts))

    def _tool_track_result(self, o):
        """工具返回到达 → 这条调用不再算在跑。"""
        cur = getattr(self, "_cur_tools", None)
        if not cur or not isinstance(o, dict) or o.get("parent_tool_use_id"):
            return
        _om = o.get("message")
        blocks = _om.get("content") if isinstance(_om, dict) else None
        if not isinstance(blocks, list):
            return
        for b in blocks:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                cur.pop(str(b.get("tool_use_id") or ""), None)

    def tool_now(self):
        """面板读数：此刻在跑的主链工具调用里最新的那一条 {name, brief, at}，
        没有则 None。返回的是拷贝——调用方在别的线程。"""
        cur = getattr(self, "_cur_tools", None) or {}
        try:
            return dict(cur[next(reversed(cur))])
        except (StopIteration, RuntimeError):
            return None

    # ---- 警示卡 ----
    def _notice_card(self, text):
        """发一张警示卡：进事件流（kind='audit'，前端按红色提示卡渲染）并落盘（刷新 /
        切会话后回放还在）。事件名是历史遗留——它原是回合结算审计的出口，审计随三角色
        退役；现在只有后台保活的探活提示（_bg_monitor_ensure）在用。v4 消息流不落
        保活卡（监控噪音不进消息流），实时与存档仍有。"""
        self.emit({"kind": "audit", "text": text[:4000]})
        _notice_log_append(self.sid, text)

    def _autorenew_on_overflow(self, text, image_paths, file_paths,
                               used, mwin, eff_model):
        """超窗自动续命（仅机器人这类远程无人在场会话）。
        旧会话上下文已超当前模型窗口（切 API 方案模型变小所致）——拒发的话
        手机侧永远收不到回复。做法：导出旧对话主干注入新会话首条消息，
        self 改指新 claude session_id（对外 sid 不变，用户无感），
        再把本条消息作为正常轮次发出。返回 True=已续命并已发送。
        失败路径返回 False 走原有拒发提示（别把用户消息吞了）。
        后台子代理在跑时不续命：换代要 kill 旧进程，子代理全陪葬（用户令「子代理
        后台执行时，主会话不能被杀导致子代理无法正常返回」）——等它们跑完再试。"""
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
                return False     # 入口检查到拿锁之间刚登记后台子代理：不杀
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
        ok, err = HarnessSession.send_message(self, seed, boundary=False)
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

    def _hot_reload_before_send(self):
        """发送前热更三路（base_url 死代理自愈 / 引导词指纹 / 网关配置指纹）：该换进程就
        kill+resume 换新（上下文保留），本条消息照常发。返回 (ok, err)。
        后台子代理在跑时不重启进程（用户令「子代理后台执行时，主会话不能被杀导致子代理
        无法正常返回」）：热更是 kill+resume，一杀子代理全陪葬——等子代理跑完（bg_busy
        落）后的下一条消息再换，本条消息先照常发进旧进程。每一处 kill 前都在 _start_lock
        内复检 bg_busy（判定与拿到锁之间读线程可能刚登记了后台子代理）。"""
        # base_url 死代理自愈的第二时机：start 里的自愈只在起进程时跑——claude
        # 启动时代理还活着、之后代理被停，进程不死就永远不走 start，消息全打进
        # 死端口。发送前发现 base_url 已恢复直连，就重启进程换新配置
        # （有 session_id 则复活续上下文，本条照常发）。
        if self.alive and not self.busy:
            try:
                ensure_direct_if_proxy_down = _capability.lookup("net", "proxy").ensure_direct_if_proxy_down
                if ensure_direct_if_proxy_down("claude_send"):
                    with self._start_lock:      # kill+revive 原子对（重入子调用同锁）
                        if not self.bg_busy() and not self.busy:
                            self.kill_proc(quiet=True)
                            if not self.revive_if_dead(fresh=True):
                                return False, "会话进程已退出（base_url 已恢复直连，请重发）"
            except Exception:
                pass
            # 引导词过期热更——系统提示是进程启动参数，代码升级后活会话仍揣旧词。
            # 指纹变了就 kill+resume 静默换新（与切模型同款，上下文保留），本条消息照常发。
            if self.alive and self.bridge_fp is not None:
                try:
                    # 团队开关、成员身份也在指纹里（team_text）：开关一切、或成员
                    # 被换了原型，活进程同样揣着旧词旧工具，下一条消息前换新
                    if _bridge_fp(team_text=self._team_text()) != self.bridge_fp:
                        with self._start_lock:  # kill+revive 原子对（重入子调用同锁）
                            if not self.bg_busy() and not self.busy:
                                self.kill_proc(quiet=True)
                                if not self.revive_if_dead(fresh=True):
                                    return False, "会话进程已退出（引导词已更新，请重发）"
                except Exception:
                    pass
            # 网关配置指纹热更（切 API 方案的兜底）——env 是启动时注入的，切方案
            # 后活进程仍揣旧 token/旧模型名。指纹变了就**先对齐模型名**（旧网关
            # 私有名新网关不认，400 model not found）再 kill+resume 换新配置，
            # 上下文与 session_id 全保留（与切模型同款）。放在 base_url 自愈与
            # bridge_fp 之后：那两路已先重启过的进程指纹已新。
            #
            # `_fp_now` 为空（settings 读不到）时**整段跳过**——探测失败不该产生
            # 副作用（否则每回合多一次全量元数据落盘，且永远补不上基线）。
            # `alive and _env_fp is None` 只可能来自「start 那刻 settings 读不到」：
            # 此时活进程可能是揣着旧 token 起的，若只补记不重启，后续指纹恒等
            # → 401 永不暴露 → 会话死锁到 GC。故补记 + 重启一次。
            if self.alive:
                try:
                    # 多方案并存：会话该用的配置 = 它自己的「方案 · 模型」算出来的那份
                    # （_launch_plan）。与进程启动时那份的指纹不同就换新进程：代理起来 /
                    # 停了、这一家换了密钥或改了模型表、会话切了模型，都会走到这。
                    # **模型不动**——会话的模型自带方案，「设为默认」、改别的方案的配置
                    # 都不改写已有会话的模型
                    _plan = self._launch_plan()
                    _fp_now = _plan["fp"] if _plan is not None else _live_config_fp()
                    if not _fp_now:
                        _fp_now = None          # 读不到：整段跳过，不落盘
                    if _fp_now and self._env_fp is None:
                        log.info("配置指纹首次落定（升级/启动期未记录），重启进程自证配置")
                        with self._start_lock:   # kill+revive 原子对
                            if not self.bg_busy() and not self.busy:
                                # 跳过重启时不写指纹：写了之后下一条消息指纹恒等，
                                # 热更永不触发；留着旧值（None）下一条消息补做
                                self._env_fp = _fp_now
                                self.sync_meta()
                                self.kill_proc(quiet=True)
                                if not self.revive_if_dead(fresh=True):
                                    return False, "会话进程已退出（API 配置已重新加载，请重发）"
                    elif _fp_now and _fp_now != self._env_fp:
                        log.info("会话配置已变（%s），重启进程换新配置",
                                 (_plan or {}).get("why") or "方案或代理状态变了")
                        # 后台任务在飞/正在回复：跳过重启，也先别 reconcile / 改
                        # scheme——进程还没换，先改界面徽章会与实跑进程不符；下一条
                        # 消息再补做
                        if not (self.bg_busy() or self.busy):
                            # 唯一还要动模型的情况：会话用的方案已被删除 → 回落默认方案
                            self._reconcile_vendor()
                            _restarted = False
                            with self._start_lock:   # kill+revive 原子对
                                if not self.bg_busy() and not self.busy:
                                    self.kill_proc(quiet=True)
                                    if not self.revive_if_dead(fresh=True):
                                        return False, "会话进程已退出（API 配置已更新，请重发）"
                                    _restarted = True
                            # scheme = 会话此刻实际在跑的方案名（会话卡徽章用）
                            _now_name = self._launch["name"] if self._launch else None
                            if _restarted and _now_name and _now_name != self.scheme:
                                self.scheme = _now_name
                                self.sync_meta()
                        # 「重试代理没了、这个会话暂时直连」的提示由 start() 统一发（它比的是
                        # 上一次与这一次各走哪条路）：这里不必再发一遍
                except Exception:
                    pass
        return True, None

    def send_message(self, text, image_paths=None, file_paths=None, boundary=True,
                     cmd=None, skip_capacity=False):
        """发消息：文本 + 可选图片（base64 块，实测网关透传）+ 文件路径（文本
        附录，任何模型都能用 Read 读）。返回 (ok, err)。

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
        ok, err = self._hot_reload_before_send()
        if not ok:
            return False, err
        if not self._proc or not self.alive:
            return False, "会话进程已退出"
        # CAS+stdin 写+回合起跑整体入 _busy_lock——否则检查与置位之间仍可换线程
        # （两条 NDJSON 交叠写管道）。busy_since 随置位（被拒的并发 send 不再重置
        # 在飞回合的前端计时基准）。贴图 base64 读盘可能慢，正是要的串行化语义
        # （per-session 锁，跨会话零影响）。泵改造后已无持锁重入路径，RLock
        # 保守保留——勿依赖重入语义新增持锁调用
        with self._busy_lock:
            if self.busy:
                return False, "claude 正在回复中，请稍候"
            self.busy = True
            self.busy_since = int(time.time() * 1000)   # 处理计时起点（前端切会话回来显示真实已跑时长）
            content = []
            for p in (image_paths or []):
                try:
                    with open(p, "rb") as f:
                        data = base64.b64encode(f.read()).decode()
                    ext = os.path.splitext(p)[1].lower().lstrip(".") or "png"
                    media = "image/" + ("jpeg" if ext in ("jpg", "jpeg") else ext)
                    content.append({"type": "image",
                                    "source": {"type": "base64", "media_type": media, "data": data}})
                except Exception:
                    continue
            full_text = text or ""
            att = list(image_paths or []) + list(file_paths or [])
            if att:
                att_lines = "\n".join(att)
                full_text = (full_text + "\n\n" if full_text else "") + \
                    "[附件，可用 Read 工具读取]\n" + att_lines
            if not full_text and not content:
                self.busy = False
                return False, "消息为空"
            if not full_text and content:
                full_text = "请查看图片"
            if content:
                content.append({"type": "text", "text": full_text})
            else:
                content = full_text
            payload = {"type": "user", "message": {"role": "user", "content": content}}
        # ---- 锁外写 stdin ----
        # 挂死的 CLI 不读 stdin 时管道写无限阻塞（>64KB 即触）——写发生在
        # _busy_lock 内会把锁永久钉死：interrupt/kill/rewind/close 全部排队
        # 挂起，会话只能重启进程解。锁外写：kill 可及，写失败回滚 busy。
        # busy 已占位，并发 send 在锁内即被「正在回复中」挡下，语义不变
        try:
            self._proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            self._proc.stdin.flush()
        except Exception as e:
            with self._busy_lock:
                self.busy = False
            return False, "发送失败：%s" % e
        with self._busy_lock:
            self.last_active = int(time.time() * 1000)
            # 机器续发的消息（_is_machine_note：Agent Teams 的团队通知）不定标题、
            # 不画用户气泡（团队通知不是用户说的）。前缀带方括号加句式，用户正常
            # 聊天不会这么开头
            _machine = _is_machine_note(text)
            _renew = (not _machine
                      and (text or "").lstrip().startswith(RENEW_NOTE_PREFIX))
            # stdin 写成功即回合起跑（turn_started 先于 user_echo/renew，
            # 信封 turn 字段从本回合第一条事件起生效）。开回合时声明来源：
            # 团队通知叫醒的回合、超窗续接的回合都自成一段，不并进上一个用户
            # 回合（用户拍板「独立回合，带来源头」）
            self._turn_start("team_notice" if _machine
                             else ("renew" if _renew else "userInput"))
            # 用户开口了，叫停解除：压着的团队通知放回收件箱，这一回合结束时补投。
            # 机器续发的消息（boundary=False）不是用户开口——Agent Teams 的团队通知就是这样一条
            if boundary:
                self._team_resume()
            # 首条消息定标题（微信式：会话标题=首句）
            if not self.title and text and not _machine:
                self.title = re_title(text)
                self.sync_meta()
            self._announce_turn_input(text, _machine, _renew, image_paths, file_paths, cmd)
        return True, None

    def _announce_turn_input(self, text, machine, renew, image_paths, file_paths, cmd):
        """消息已经交给进程：按它是哪一种发这一回合开头的事件。机器续发的（团队通知）不画用户气泡、
        只留一行；超窗续命的 [系统] 历史注入不推原文——几十万 token 刷满消息流（用户定调"后台化"），
        改推 renew 分割线事件，前端一行带过；用户的消息照常回显。"""
        if machine:
            # 不画用户气泡，但要留一行：哪个成员、因为什么叫醒了这一回合（前端画成回合头下面
            # 那一句摘要）。长度上限与转写里的系统提示行相同
            # 与转写回放同一口径（transcript._sysnote_of：先去掉首尾空白再截断）
            self.emit({"kind": "sysnote", "text": (text or "").strip()[:8000]})
        elif renew:
            rounds = sum(1 for _ln in text.splitlines()
                         if _ln.startswith(("用户：", "助手：")))
            self.emit({"kind": "renew", "text": renew_turn_text(rounds)})
        else:
            self.emit({"kind": "user_echo", "text": text or "",
                       "images": list(image_paths or []), "files": list(file_paths or []),
                       "cmd": cmd or ""})   # overlay 对账锚（前端 store reconcile）

    def interrupt(self, halt=False):
        """中断当前回复：kill 进程（claude 中断语义无 stdin 通道，杀进程即停），
        事件缓冲保留，下次发送自动复活续上下文。
        halt：用户点的是「停止」——叫停期间团队通知不再拉起这个会话（team_halt）。
        队列的「立即发送」也靠这里中断当前回合，那不是叫停，不传。"""
        if not self.alive or not self.busy:
            return False, "当前没有进行中的回复"
        if halt:
            try:
                self.team_halt()
            except Exception:
                pass            # 叫停没记上不许挡住中断本身
        threading.Thread(target=self._interrupt_async, daemon=True).start()
        return True, None

    def _interrupt_async(self):
        # 别在这里加 stdin 空写探活：0 字节写对部分 CLI 会被当作 EOF/空行事件，
        # 且探活结果无人消费，紧随的 kill 已覆盖停机语义
        self.kill_proc()
        self.emit({"kind": "interrupted", "text": INTERRUPTED_TEXT})
        _trace_append(self.sid, "interrupted", INTERRUPTED_TEXT)   # 痕迹持久化（重启后回放可见）
        self._turn_end(stopped=True)

    # ---- durable 输入账本 ----
    def queue_admit(self, text, image_paths=None, file_paths=None, eid=None,
                    machine=False, key=None, direct=False, direct_note=""):
        """busy 期输入入队（服务端真源）。事件流同步 input_admitted，前端
        队列 UI 与本地状态由事件驱动——连接在别的设备也能看到同一条队列。
        eid：客户端预生成 id（POST 与 SSE 事件赛跑的防双画锚点），合法即
        采用；缺省/非法由服务端发号。
        machine / key：机器消息（Agent Teams 的团队通知）——同一个账本、同一个
        泵，但不发 input_admitted、不进给前端的队列视图（用户没排过它，见
        _inbox_user_view）。要「同 key 合并」用 queue_machine。
        direct：这条是用户 @ 成员时给的——泵发出它时在会话上记一笔，那一回合的最终
        文字回显给用户（见 _turn_end）。direct_note：用户那句话的摘要，跟着这条走——
        排着几条时，泵发出的那一条带哪句，面板卡片上就是哪句。"""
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
            if machine:
                entry["machine"] = True
                entry["key"] = key or "machine"
            if direct:
                entry["direct"] = True
                entry["direct_note"] = str(direct_note or "")
            self._inbox.append(entry)
        if not machine:    # 机器条目不进队列界面：不发 admitted
            self.emit({"kind": "input_admitted", "id": entry["id"],
                       "text": (text or "")[:200], "gen": self._gen,
                       "att": len(entry["images"]) + len(entry["files"]),
                       "queue": self._inbox_user_view()})   # 全量快照（A 区队列投影驱动）
        self.sync_meta()
        return entry["id"]

    def queue_machine(self, text, key="team"):
        """机器消息入队（Agent Teams：负责人正忙时成员的完成与汇报）。与用户输入
        共用账本与泵——回合终结由同一个泵发出；发出时泵会给它补上团队通知的
        前缀，send_message 据此不画用户气泡、不算用户边界（entry.machine，
        见 send_message 的 boundary）。账本里已有同 key 的条目
        就并进那条：负责人回合结束后一次处理完，不为每条通知各起一个回合。
        用户叫停期间不进账本，并进压着的那一段（team_halt），返回 None。
        返回条目 id。"""
        import uuid as _uuid
        text = str(text or "")
        with self._inbox_lock:
            # 叫停期间账本里不许有团队通知：账本里的条目回合一终结就被泵出，那正是叫停要拦的
            if self._team_halt:
                self._team_held = _merge_note(self._team_held, text)
                return None
            old = next((e for e in self._inbox
                        if e.get("machine") and e.get("key") == key), None)
            if old is not None:
                old["text"] = _merge_note(old.get("text") or "", text)
                eid = old.get("id")
            else:
                eid = _uuid.uuid4().hex[:12]
                self._inbox.append({"id": eid, "text": text, "images": [], "files": [],
                                    "gen": self._gen, "ts": int(time.time() * 1000),
                                    "machine": True, "key": key})
        if not getattr(self, "_closed", False):
            self.sync_meta()
        return eid

    def team_halt(self, forget=False):
        """用户点了「停止」；forget=True 是用户关了团队开关。

        收件箱里排着的团队通知要摘出来：留着的话回合一终结就被泵发出、进程被复活
        再开一个回合——用户明明按了停。停止把摘出的通知压进 _team_held，连同叫停
        期间新到的一起等用户再开口后补投（_team_resume）；关团队没有「再开口」，
        直接忘掉。用户自己排队的条目不动。"""
        with self._inbox_lock:
            self._team_halt = not forget
            notes, kept = ("" if forget else self._team_held), []
            for e in self._inbox:
                if e.get("machine"):
                    if not forget:
                        notes = _merge_note(notes, e.get("text") or "")
                else:
                    kept.append(e)
            self._inbox, self._team_held = kept, notes
        if not getattr(self, "_closed", False):
            self.sync_meta()

    def _team_resume(self):
        """用户又开口了：解除叫停，压下的团队通知并成一条放回收件箱——这一回合结束时
        泵照常把它发出。"""
        held = self._team_held
        self._team_halt, self._team_held = False, ""
        if held:
            self.queue_machine(held)
        if _TEAM_RESUME_HOOK is not None:
            try:
                _TEAM_RESUME_HOOK(self)
            except Exception:
                log.exception("负责人解除叫停之后的团队处理失败")

    def _inbox_user_view(self):
        """给前端的队列视图：只列用户输入。机器条目（团队通知）与用户输入共用
        账本和泵，但用户没排过它——不进队列界面，也不参与拖动排序。"""
        with self._inbox_lock:
            return [dict(e) for e in self._inbox if not e.get("machine")]

    def queue_list(self):
        return self._inbox_user_view()

    def _inbox_snapshot(self):
        """to_meta 用的队列快照。to_meta 在 _meta_lock 下嵌套取 _inbox_lock——
        锁序 _meta_lock > _inbox_lock 单向，合法短临界。快照与 gen 合一单临界：
        两段锁间穿插 bump 会落盘 {gen: N+1, inbox: [旧代条目]}，重启恢复出永不
        泵发的僵尸条目。全量（含机器条目）：落盘用，机器条目重启后也要在。"""
        with self._inbox_lock:
            return [dict(e) for e in self._inbox], self._gen

    def queue_discard(self, eid, reason="user"):
        found = False
        with self._inbox_lock:
            for i, e in enumerate(self._inbox):
                if e.get("id") == eid:
                    if e.get("machine"):
                        return False     # 机器条目不归用户管（界面上也看不到）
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
                    if e.get("machine"):
                        return False     # 机器条目不归用户管（界面上也看不到）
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
            # Agent Teams：机器条目（团队通知）钉在原槽位，只重排用户条目——它对
            # 用户不可见，顺序由到达先后定；「未列出的追加尾部」不能把它也挪走
            by = {e.get("id"): e for e in self._inbox if not e.get("machine")}
            new_user = [by[i] for i in ordered if i in by]
            new_user += [e for e in self._inbox
                         if not e.get("machine") and e.get("id") not in seen]
            _it = iter(new_user)
            self._inbox = [e if e.get("machine") else next(_it) for e in self._inbox]
            out = [e.get("id") for e in self._inbox if not e.get("machine")]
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
            if e.get("machine"):
                continue           # 机器条目作废不通知——前端那里没有这一条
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
                # Agent Teams：机器条目（团队通知）对用户不可见——不发 promoted /
                # admitted / discarded，发送时不算用户边界
                _mach = bool(e.get("machine"))
                _txt = e.get("text") or ""
                if _mach and not _txt.lstrip().startswith(TEAM_NOTE_PREFIX):
                    # 账本里的通知是正文：入队时不带前缀，几条合并后开头还可能是「更早的已省略」。
                    # send_message 按前缀认机器消息（不画用户气泡、回合来源记 team_notice，回放也按它认）——
                    # 不补的话负责人正忙时收到的成员回报会被画成「用户说的」，刷新后回放又不画
                    _txt = TEAM_NOTE_PREFIX + _txt
                if not _mach:
                    self.emit({"kind": "input_promoted", "id": e.get("id"),
                               "queue": self._inbox_user_view()})
                ok, _err = self.send_message(_txt,
                                             e.get("images"), e.get("files"),
                                             boundary=not _mach)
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
                            ok, _err = self.send_message(
                                _txt, e.get("images"),
                                e.get("files"), boundary=not _mach)
                    except Exception:
                        pass
                # 用户 @ 过这个成员的那条：发出去才算它触发的回合，收尾时最终文字回显给
                # 用户。没发出去就没有这一回合——标记不能留给它的下一个
                self.team_direct_turn = bool(e.get("direct")) and bool(ok)
                if self.team_direct_turn:
                    # 摘要跟着发出去的这一条走：排着的几条里，别的条的不能留到这一轮的卡片上
                    self.team_direct_text = str(e.get("direct_note") or "")
                if not ok:
                    # 失败回插队首 + 重发 admitted 事件——前端把条目加回队列 UI
                    # （可见可删）；不 emit input_discarded（「作废」语义会在竞态
                    # 下吞消息）。世代校验：泵发送期间恰逢 /rewind 换代，旧代条目
                    # 按换代作废语义显式 discard
                    if e.get("gen") != self._gen:
                        if not _mach:
                            self.emit({"kind": "input_discarded", "id": e.get("id"),
                                       "reason": "rewind", "gen": e.get("gen")})
                    else:
                        with self._inbox_lock:
                            self._inbox.insert(0, e)
                        if not _mach:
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
                    if getattr(self, "_bg_shells", None) is None:
                        self._bg_shells = {}
                    if getattr(self, "_bg_tool_desc", None) is None:
                        self._bg_tool_desc = {}
                    _bd = self._bg_tool_desc.pop(tid, None) or {}
                    self._bg_shells[tid] = {
                        "t0": int(time.time() * 1000),
                        "desc": _bd.get("desc") or "",
                        "cmd": _bd.get("cmd") or ""}
                    self.emit({"kind": "bg_shell_started", "tid": tid,
                               "desc": _bd.get("desc") or "",
                               "cmd": _bd.get("cmd") or "",
                               "t0": self._bg_shells[tid]["t0"]})
                    # 监视线程也要拉起来：它是 _bg_shells_sweep 唯一的运行者，只跑
                    # 后台命令、从未登记真子代理的全新会话不拉的话，缺通知的条目
                    # 永不摘除 → bg_busy 永真 → 新消息一直跳过热更、GC 永不回收
                    self._bg_monitor_ensure()
                return
            if getattr(self, "_sub_tids", None) is None:
                self._sub_tids = set()   # 旧实例/测试构造缺属性时惰性补
            self._sub_tids.add(tid)
            # 冷查询：镜像事件附 aid（readmodel 缓存投影的 tidMap 归一）——前端
            # 收到即更新 tidMap，live 帧归一零延迟；缓存未含该 tid（ACK/meta 未
            # flush 窗口）返回空串，2s Sync 收敛
            _aid = self._rm_aid(tid)
            self.emit({"kind": "subagent_started", "tid": tid,
                       "agent_type": o.get("subagent_type") or "Task",
                       "desc": str(o.get("description") or "")[:200],
                       "bg": bool(o.get("is_backgrounded")),
                       "task_id": str(o.get("task_id") or ""),
                       "aid": _aid})
            # 后台子代理登记（子代理在后台跑、主会话可继续新对话——登记只供探活与
            # bg_busy 防杀判定，不锁大回合）。只登记**真子代理**（subagent_type 非空）
            # ——CLI 对 run_in_background 的 Bash 也发 is_backgrounded=true，
            # fire-and-forget shell 进 _bg_shells 给胶囊看，不进这张表
            if o.get("is_backgrounded") and str(o.get("subagent_type") or "").strip():
                # 登记项同时存 aid/task_id——通知缺 tid 时按 aid 双键 pop（否则
                # 登记项永久残留：bg_busy 一直为真，GC 不回收、自动重启跳过、探活
                # 卡催到 60 分钟）
                self._bg_tasks[tid] = {"t0": time.time(),
                                       "desc": str(o.get("description") or "")[:80],
                                       "aid": _aid,
                                       "task_id": str(o.get("task_id") or "")}
                self._bg_monitor_ensure()
        elif sub == "task_notification":
            self._note_task_frame(o)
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
                _bs = self._bg_shells.pop(tid)
                _bst = str(o.get("status") or "").strip().lower()
                self.emit({"kind": "bg_shell_done", "tid": tid,
                           "desc": _bs.get("desc") or "",
                           "cmd": _bs.get("cmd") or "",
                           "t0": _bs.get("t0") or 0,
                           "dur_ms": max(0, int(time.time() * 1000)
                                         - int(_bs.get("t0") or 0)),
                           "ok": _bst in ("", "completed", "success"),
                           "stopped": _bst in ("stopped", "cancelled",
                                               "canceled", "interrupted", "killed"),
                           "brief": str(o.get("summary") or "")[:200]})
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
            if _t_final and getattr(self, "_sub_tids", None):
                self._sub_tids.discard(_t_final)
            # 注销在飞登记：精确 tid 优先，缺 tid（停止通知）按 aid 兜底。同一
            # agentId 的续派链在通知到达时已整体结束——精确 tid 命中就只删它；
            # 否则**删掉该 aid 的全部登记项**（残留会让 bg_busy 永真）
            if not (tid and self._bg_tasks.pop(tid, None) is not None) \
                    and _aid_raw:
                for _k, _v in list(self._bg_tasks.items()):
                    if ((_v or {}).get("aid") == _aid_raw
                            or (_v or {}).get("task_id") == _aid_raw):
                        self._bg_tasks.pop(_k, None)
            self.emit({"kind": "subagent_result", "tid": _t_final,
                       "ok": (_st_l in ("", "completed", "success")),
                       # stopped：被停≠失败（目录/行卡按它画「已停止」而非
                       # 红叉）。旧消费者忽略未知键不受伤。
                       "stopped": _stopped,
                       "brief": str(o.get("summary") or "")[:200],
                       "tokens": usage.get("total_tokens") or 0,
                       "tool_n": usage.get("tool_uses") or 0,
                       "task_id": _aid_raw,
                       "aid": _aid_raw or self._rm_aid(tid)})

    # ---- 事件层 ----

    # ---- 后台子代理在飞登记（探活 + bg_busy 防杀判定；不再锁大回合）----
    # 三档探活检查点（用户定调「前端提示全去，对内对 CLI 探活，30/45/60 加大
    # 力度催」）——探活=CLI 进程存活+子代理转写落盘活跃度（mtime 增长）双信号；
    # 结论只在 30min 起进工作区审计卡，60min 加大力度。永不清表不合成收尾
    # （活着的只催不杀）
    _BG_PROBE30 = 1800       # 30min：首探——探活结论入工作区
    _BG_PROBE45 = 2700       # 45min：再探——停滞则建议介入
    _BG_PROBE60 = 3600       # 60min：强催——红牌+探活详情，强烈建议催促
    _BG_SHELL_STALE_S = 24 * 3600   # 后台命令表项超时：超过一天没等到结果通知就摘除

    _BG_TASK_STALE_S = 24 * 3600   # 后台子代理登记超时：超过一天没等到完成通知就摘除（防 bg_busy 永真）

    def _bg_tasks_sweep(self, now_ms):
        """后台子代理登记的超时兜底：正常出表点是 task_notification；通知丢失时条目常驻
        → bg_busy 永真，GC/热更/切模型/回收/续命全被挡。超过一天一律摘除（只摘登记，
        不发 subagent_result——真实终态仍以 CLI 通知/转写为准）。"""
        for tid, info in list((getattr(self, "_bg_tasks", None) or {}).items()):
            if now_ms - int(info.get("t0") or 0) > self._BG_TASK_STALE_S * 1000:
                if self._bg_tasks.pop(tid, None) is not None:
                    log.warning("后台子代理登记超过一天未收到完成通知，已摘除 tid=%s sid=%s",
                                tid, self.sid)

    def _bg_shells_sweep(self, now_ms):
        """后台命令表项的超时兜底。唯一正常出表点是结果通知命中 tid；通知缺
        tool-use-id（CLI 收割形态带不带无实证）时条目常驻——bg_busy 拿这张表当
        闲置回收判据之后，泄漏从「胶囊计数不落」放大成「会话永不回收」。真跑超过
        一天的后台命令也不该再挡回收：一律摘除并照被停口径
        发 bg_shell_done，让胶囊落表。"""
        for tid, info in list((getattr(self, "_bg_shells", None) or {}).items()):
            if now_ms - int(info.get("t0") or 0) > self._BG_SHELL_STALE_S * 1000:
                if self._bg_shells.pop(tid, None) is None:
                    continue        # 快照之后已被结果通知正常摘除：别再补发一条「被摘除」
                self.emit({"kind": "bg_shell_done", "tid": tid,
                           "desc": info.get("desc") or "",
                           "cmd": info.get("cmd") or "",
                           "t0": info.get("t0") or 0,
                           "dur_ms": max(0, now_ms - int(info.get("t0") or 0)),
                           "ok": False, "stopped": True,
                           "brief": "超过一天没等到结果通知，已从面板摘除"})

    def _bg_alive_probe(self):
        """对内探活：CLI 进程存活 + 子代理转写落盘活跃度。
        返回 (proc_alive, recent_write, stall_min)——recent_write=最近
        120s 内 Temp claude 下任意 tasks/*.output 有增长（子代理/后台任务
        仍在干活）；stall_min=最近一次落盘距 now 的分钟数（无文件=None）。
        tid→agentId 映射后端不可知（CLI 内部调度），故取全局最近写判定
        「子代理体系是否在动」；tid 全局唯一不歧义。"""
        proc_alive = bool(self._proc is not None and self._proc.poll() is None)
        recent = False
        newest = None
        try:
            import glob as _g
            la = os.environ.get("LOCALAPPDATA")
            if la:
                now = time.time()
                for p in _g.glob(os.path.join(la, "Temp", "claude",
                                              "*", "*", "tasks", "*.output")):
                    try:
                        mt = os.path.getmtime(p)
                    except OSError:
                        continue
                    if newest is None or mt > newest:
                        newest = mt
                    if now - mt < 120:
                        recent = True
                        break
        except Exception:
            pass
        stall_min = (int((time.time() - newest) // 60)
                     if newest is not None else None)
        return proc_alive, recent, stall_min

    def bg_in_flight(self):
        """只读：后台子代理是否在飞（机器人/诊断查在飞登记用；主回合收尾不再看它）。"""
        return bool(self._bg_tasks)

    def bg_busy(self):
        """只读：后台子代理或后台命令是否有任何一个还在跑。闲置回收（GC）与自动重启/
        回收路径用它：两类后台任务都不锁 busy（主对话一安静 busy 就落），只看 busy 会把
        还带着后台任务的会话当闲置杀掉，CLI 进程一死后台任务全陪葬（用户实锤「长后台
        任务跑不完就被回收杀掉」）；用户令「子代理后台执行时，主会话不能被杀导致子代理
        无法正常返回」——切模型/热更这类会自动重启进程的路径见 bg_busy 跳过、推迟到
        子代理跑完后的下一回合再做。"""
        return bool(getattr(self, "_bg_tasks", None)) or bool(getattr(self, "_bg_shells", None))

    def _bg_monitor_ensure(self):
        # 监视线程**常驻不退**，别改成「自退+下次登记拉起」——_bg_mon_started 是
        # 一次性闩锁，线程自退后 ensure 永远早退，第二个含后台任务的回合起三档探活
        # 全部缺席（停滞的后台子代理没人催）。daemon 空转 30s 一跳成本可忽略，
        # 常驻换确定性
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
                    now = time.time()
                    # 跨进程残留 hold 对账挂进常驻巡检（用户定调「不接受切走再
                    # 切回解锁，必须自行处理孤儿」）——进程起 30s 后自动补发收尾，
                    # 不依赖用户切会话触发
                    try:
                        self.stale_hold_repair()
                    except Exception:
                        pass
                    try:
                        self._bg_shells_sweep(int(now * 1000))
                    except Exception:
                        pass
                    try:
                        self._bg_tasks_sweep(int(now * 1000))
                    except Exception:
                        pass
                    for tid, info in list(self._bg_tasks.items()):
                        dur = now - info.get("t0", now)
                        # 30/45/60 三档对内探活，力度递进；永不清表不合成收尾
                        # （僵尸由 CLI 死亡的 turn_error 路径与 stale_hold_repair
                        # 兜，活着的只催不杀）
                        if dur > self._BG_PROBE60 and not info.get("p60"):
                            info["p60"] = True
                            pa, rw, stall = self._bg_alive_probe()
                            self._notice_card(
                                "[保活·强催] 后台子代理「%s」已运行 %d 分钟。"
                                "探活：%s。强烈建议催促其输出结果或自行介入"
                                "（保活继续，不会自动结束）。"
                                % (info.get("desc") or tid, int(dur // 60),
                                   "CLI 活着，转写仍在增长（在干活）" if rw else
                                   "CLI %s，转写已 %s 分钟无增长（疑似停滞）"
                                   % ("活着" if pa else "已退出",
                                      stall if stall is not None else "?")))
                        elif dur > self._BG_PROBE45 and not info.get("p45"):
                            info["p45"] = True
                            pa, rw, _st = self._bg_alive_probe()
                            if not rw:
                                self._notice_card(
                                    "[保活] 后台子代理「%s」已运行 %d 分钟，"
                                    "转写无增长（疑似停滞）——建议介入核查。"
                                    % (info.get("desc") or tid, int(dur // 60)))
                        elif dur > self._BG_PROBE30 and not info.get("p30"):
                            info["p30"] = True
                            pa, rw, _st = self._bg_alive_probe()
                            self._notice_card(
                                "[保活] 后台子代理「%s」已运行 30 分钟。探活：%s。"
                                % (info.get("desc") or tid,
                                   "在干活（转写持续增长），继续等待" if rw else
                                   "CLI %s，转写暂无增长（可能整段思考未落盘）"
                                   % ("活着" if pa else "已退出")))
                except Exception:
                    pass
        threading.Thread(target=_loop, daemon=True).start()

    def bg_in_flight_clear(self):
        """进程死亡/kill 路径的保活状态清理（子代理同进程必死，幂等）。"""
        held = self._held
        self._bg_tasks = {}
        self._held = False
        # 后台命令清单也必须清：它的唯一正常出表点是收到 task_notification，而
        # 中断（_interrupt_async → kill_proc）、切模型重启、闲置 15 分钟回收、
        # CLI 进程崩溃这四条路径**都不会**再等到 notification——进程/子进程已经
        # 死了，通知永远不会来。不在这里一并清掉，胶囊就会永久显示「N 个后台
        # 命令 · 已运行 1h」并把「就绪」一直压住，正好与用户「我得知道有几个
        # 后台在跑」的诉求相反（谎报在跑）。
        self._bg_shells = {}
        self._bg_tool_desc = {}
        self._cur_tools = {}      # Agent Teams：「在跑的工具」随进程一起清（同上四条路径）
        if held:
            # 旧盘面 hold 标记同步清（否则重启后 repair 注入一条冗余 turn_complete）
            try:
                self.sync_meta()
            except Exception:
                pass

    def stale_hold_repair(self):
        """跨进程残留 hold 对账修复（用户实锤「孤儿 SendMessage 导致大回合
        结束不了」）。机理：升级前的进程在后台子代理在飞时 emit 过 turn_hold
        并把 held 标记落 meta（to_meta "held":true），随后进程死亡；重启后新
        进程内存全空（busy/_held/_turn_id 均 falsy=后端真相是无回合在跑），
        事件 store 纯内存拿不到旧 turn_hold——前端以 resume 重连拿空重放，
        永远等不到 turn_complete。现在不再置 hold（主回合结束不等子代理），
        本对账只服务旧盘面残留：切回会话/重连订阅时，后端无回合在跑 且 meta
        里上一进程遗留 held=true → 补发一条真实 turn_complete 并清 meta 标记。
        幂等：修复后 meta.held=false，不再触发。持久真源在 meta 不在内存事件
        流（store 纯内存，跨进程无证据）。"""
        with self._busy_lock:
            if self.busy or self._turn_id or self._held:
                return False   # 真实回合在跑/收尾竞态——绝不注入
            try:
                with _meta_lock:
                    _meta_load()
                    entry = _meta.get(self.sid) or {}
                if not entry.get("held"):
                    return False
                self.emit({"kind": "turn_complete", "text": ""})
            except Exception:
                return False
        try:
            self.sync_meta()   # held 标记清除（to_meta 持 _held=False）
        except Exception:
            pass
        return True

    def _check_peer_lines(self):
        """跨会话回传检测：CLI 收到 peer 消息只写转写 jsonl，
        不往 stdout 流吐 user 事件（实测事件缓冲里 495 条 system 全是
        thinking_tokens，零 peer 信号）——前端永远看不到回传。这里在回合
        有输出（assistant/result 事件）时增量扫转写尾部，新出现的 peer
        行（origin.kind=peer）先于该事件下发 kind:'peer'，前端渲染📥气泡。
        首次调用只建立偏移基线（跳过历史），之后每次只读新增字节。"""
        try:
            if not self.session_id:
                return
            # reader 线程与回传兜底轮询线程都会进来——锁住防偏移竞争重复 emit
            # （两线程同时读同一段增量，peer 气泡画两份）。换代重置（_tr_sid 比对
            # +三字段清空）也在锁内做：重置与读增量并发时，会把旧文件偏移对着
            # 新文件用（错位/漏行）
            with self._tr_lock:
                # session_id 变了（超窗续命换代 / resume 分叉）——缓存的转写路径
                # 还指着旧文件，新文件的 peer 行永远扫不到。归属不符即作废重找、
                # 重立基线。
                if getattr(self, "_tr_sid", None) != self.session_id:
                    self._tr_sid = self.session_id
                    self._tr_path = None
                    self._tr_off = None
                if not getattr(self, "_tr_path", None):
                    import glob as _g
                    for cand in _g.glob(os.path.join(os.path.expanduser("~"),
                                         ".claude", "projects", "*", self.session_id + ".jsonl")):
                        self._tr_path = cand
                        break
                path = getattr(self, "_tr_path", None)
                if not path:
                    return
                try:
                    size = os.path.getsize(path)
                except OSError:
                    # 转写文件被清理（外部清缓存等）——清缓存下轮重找，
                    # 别每 5s 抛一次被吞的异常空转
                    self._tr_path = None
                    return
                off = getattr(self, "_tr_off", None)
                if off is None:            # 基线：从文件末尾起，历史 peer 不重放
                    self._tr_off = size
                    return
                if size < off:             # 截断/轮转 → 重扫全量
                    off = 0
                if size == off:
                    return
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(off)
                    chunk = f.read()
                    self._tr_off = f.tell()
            for ln in chunk.splitlines():
                ln = ln.strip()
                if not ln or ("Another Claude" not in ln and '"peer"' not in ln):
                    continue
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                if o.get("type") != "user":
                    continue
                t = (o.get("message") or {}).get("content")
                # hand-back 检查必须前置——注入文本不含 "Another Claude
                # session…" 标记，放在下方标记过滤之后永不可达。emit 专用事件
                # 供 v4 feed 回填子代理行卡摘要（notification 元数据非真结论）
                if isinstance(t, str) and "[Subagent hand-back]" in t:
                    # 这里不发 tid 字段：本函数任何路径都没有 tid 可赋值，
                    # v4feed._reduce_peer 已有 childTopic/aid 三级兜底；aid 正则
                    # 用 v4feed.HB_AID_RE，与真实形态 `from=\"xxx\"` 同源。
                    from .v4feed import HB_AID_RE as _HB_RE
                    _aid_m = _HB_RE.search(t)
                    self.emit({"kind": "peer", "name": "subagent-handback",
                               "text": t[:12000],
                               "aid": _aid_m.group(1) if _aid_m else ""})
                    continue
                # peer 回传两形态（用户实锤「模型收到了前台没显示」）：
                # 独立行=空闲期到达，origin.kind=peer、正文以标记开头；
                # 内嵌行=busy 期到达被 CLI 排队，回合结束注入进下一轮用户消息
                # （system-reminder 包装，origin 是 human）。走到这里的含标记
                # user/str 统一解析（内嵌型须带 <cross-session-message 标签收窄，
                # 防用户手打误报）。
                if not isinstance(t, str) or \
                        "Another Claude session sent a message" not in t:
                    continue
                if (o.get("origin") or {}).get("kind") != "peer" and \
                        "<cross-session-message" not in t:
                    continue
                # 非 peer origin（内嵌型）还须 system-reminder 壳在标记之前——
                # CLI 排队注入的固定形态；用户手贴回传原文/贴原始 jsonl 排查问题
                # 时通常不带这层壳，防弹假回传气泡
                if "[Subagent hand-back]" in t:
                    continue   # 已在上方前置分支 emit（防御性保留，理论不达）
                _mp = t.find("Another Claude session sent a message")
                if (o.get("origin") or {}).get("kind") != "peer" and _mp > 0:
                    if t.find("<system-reminder") < 0 or \
                            t.find("<system-reminder") > _mp:
                        continue
                nm = re.search(r'from-name="([^"]*)"', t)
                body = re.search(r"<cross-session-message[^>]*>(.*)</cross-session-message>",
                                 t, re.S)
                # peer 消息会触发自动回合，但没走 harness send()——busy 从未被
                # 置起，活动指示条不亮。这里补置，result 事件照常回落；前端 5s
                # 轮询据此亮指示条+计时。只在进程活着时置：死会话（回传兜底轮询
                # 扫到的）没有 result 来回落，置了会永远挂「回复中」
                if self.alive:
                    with self._busy_lock:      # 置位同步入锁
                        self.busy = True
                        self.busy_since = int(time.time() * 1000)
                    self._turn_start("backgroundResult")
                self.emit({"kind": "peer",
                           "name": nm.group(1) if nm else "其他会话",
                           "text": ((body.group(1) if body else t).strip())[:8000]})
        except Exception:
            log.exception("_check_peer_lines 失败（hand-back/peer 行可能丢失）")

    def _track_ctx_usage(self, o):
        """随 CLI 事件流维护 ctx_used_live（此刻上下文有多大）。

        · 主链 assistant 行：取这次请求 usage 的输入侧。子代理镜像行不算（判据与
          v4feed._is_sub_mirror 同款）。
        · 自动压缩开始（system/status compacting）：压缩前的读数作废，清零——从
          压缩到下一次请求之间，读数宁可没有也不能是压缩前的旧值。

        用户实锤「容量卡 1.0M/1M（96%）假满」：读数只认单次请求口径。result 帧
        的 usage 是整个回合各次请求的累加（v4feed._settle_result_usage 记着本机
        CLI 的字段说明原文），读它当兜底/便宜读数的话，有工具调用的回合一结束，
        读数就是真值的两倍上下。"""
        typ = o.get("type")
        if typ == "system":
            if o.get("subtype") == "status" and o.get("status") == "compacting":
                self._note_context_reset()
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

    def invalidate_ctx_usage(self):
        """上下文被改写（回退 / 超窗救援裁剪）后调用：网关实报与实时读数一并作废，
        等下一次请求重新校准。切模型、方案被删**不**调它——上下文没变，读数仍然
        准，只有网关实报的窗口要作废（那两处仍只清 last_result）。"""
        self.last_result = None
        self.ctx_used_live = 0

    def _reader_loop(self):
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
                typ = o.get("type")
                # thinking_tokens 进度心跳不转发——CLI 思考期间逐条推
                # 「已思考约 N tokens」（每秒 1~3 条），前端零消费（活动指示条
                # 计时是前端自算），但每条都要 SSE 推送+前端 parse+分派再丢弃，
                # 且刷爆 4000 条事件缓冲把有价值的重放事件挤出去（实测单会话
                # 缓冲 495 条全是它）。思考内容（thinking 块）/回复文本（text
                # 块）走完全不同的事件，不受影响。
                if typ == "system" and o.get("subtype") == "thinking_tokens":
                    continue
                if typ == "stream_event":
                    # 逐字流式帧（思考 / 正文流出中的片段）一秒几十条，不进事件日志：
                    # 条条落盘、广播会把日志刷满，它只在投影上逐字显示
                    self._on_stream_event(o)
                    continue
                # 攒着的流式帧先冲进投影再处理别的帧。定稿帧尤其不能抢在自己的流式帧
                # 前面：晚了的话定稿另起一行，迟到的新量再建一行
                self._flush_stream()
                if typ == "system" and o.get("session_id") and o.get("subtype") == "init":
                    self._on_cli_init(o)
                # 此刻上下文有多大：随流记（主链 assistant 行 / 压缩事件）。自身失败
                # 不影响后面的处理
                if typ == "assistant" or typ == "system":
                    try:
                        self._track_ctx_usage(o)
                    except Exception:
                        pass
                # 主链 assistant 事件到达而 busy 仍 False = 一条我们没观察到起点
                # 的回合正在跑（init 丢失/旧版 CLI 无续 init）——同样补置。子代理
                # 事件（带 parent_tool_use_id）不算：后台子代理跑活时主会话本就
                # 空闲、可以收新消息。
                if typ == "assistant" and not o.get("parent_tool_use_id") \
                        and not o.get("isSidechain") and not o.get("isMeta"):
                    if self.alive and not self.busy:
                        self._adopt_turn()
                    try:
                        _mid = ((o.get("message") or {}).get("id")
                                if isinstance(o.get("message"), dict) else None)
                        if _mid:
                            _s = getattr(self, "_turn_msg_ids", None)
                            if _s is None:
                                _s = self._turn_msg_ids = set()
                            _s.add(_mid)
                    except Exception:
                        pass
                _sub_result = (typ == "result" and (
                    o.get("parent_tool_use_id") or o.get("isSidechain")
                    or o.get("isMeta")))
                # 主链 result 仍要论归属：后台唤醒回合的 result 不带镜像字段，
                # 用户新回合 busy 时到达不能把当前回合提前收尾（begun_message_ids
                # 与当前回合助手消息号有交集才算本回合；缺字段按属于）
                _foreign_result = (typ == "result" and not _sub_result
                                   and not self._result_is_ours(o))
                if typ == "result" and not _sub_result and not _foreign_result:
                    # 主回合结束即落 busy（用户拍板「不要在死等子代理返回后才结束
                    # 回合」）：后台子代理在飞不拦收尾，会话回到空闲、可接新对话；
                    # 子代理自己跑完由通知帧与唤醒回合收账。子代理镜像 result
                    # （parent_tool_use_id/isSidechain/isMeta）不归主回合——用户
                    # 新回合进行中时它不能把新回合提前收尾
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
                    # Agent Teams：工具返回到达 → 这条调用不再算在跑（面板读数）
                    try:
                        self._tool_track_result(o)
                    except Exception:
                        pass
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
                    # Agent Teams：记下这次工具调用（面板上「当前在干什么」）
                    try:
                        self._tool_track(o)
                    except Exception:
                        pass
                if typ in ("assistant", "result"):
                    self._check_peer_lines()   # 回合有输出 → 先补发新到的 peer 回传
                # Task 生命周期系统事件 → 干净镜像事件（reducer/新面板用）
                if typ == "system" and o.get("subtype") in ("task_started",
                                                            "task_notification"):
                    try:
                        self._emit_task_mirror(o)
                    except Exception:
                        pass
                self._emit_cli(o)
                # 主链 result 才是回合收尾（主回合结束不等后台子代理——子代理在后台
                # 自己跑，不锁大回合、不发 turn_hold）；子代理镜像 result 照常
                # _emit_cli 走投影过滤，不收尾
                if typ == "result" and not _sub_result and not _foreign_result:
                    self.emit({"kind": "turn_complete"})
                    with self._busy_lock:
                        self._held = False
                    # held 标记随 meta 清除（旧盘面 hold 标记对账）
                    try:
                        self.sync_meta()
                    except Exception:
                        pass
                    self._turn_end()
        except Exception:
            pass
        finally:
            was_busy = self.busy    # 进程死时回合是否仍在进行（下方日志与收尾用）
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
                except Exception:
                    pass
                log.warning("claude 进程退出 sid=%s rc=%s was_busy=%s stderr尾=%r",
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
                self.bg_in_flight_clear()   # 进程死=子代理全灭，在飞登记同步清
            # 自然死亡不走 kill_proc——启动覆盖文件在这条路径也要清（否则 revive 覆写
            # 引用后旧文件泄漏，见方法注释）
            self._launch_files_cleanup()
            # 计划内重启（会话内切模型）吞掉 exit——只吞一次，
            # 防止标志位残留吞掉真正的意外退出
            if getattr(self, "_suppress_exit", False):
                self._suppress_exit = False
            else:
                # 回合进行中进程死掉（崩溃/被杀）——回合要收尾。was_busy 在 busy 复位前取：
                # kill_proc 会先把 busy 清掉，正常 result 后的进程退出不算「回合中断」。
                # 收尾只认当代 reader——kill 时进程已死透（_suppress_exit 未设）
                # 且旧 reader 排空跨越 revive+新回合的窄窗里，旧 reader 会拿新回合
                # 的 was_busy 误发 turn_error；exit 行保持原位（GC 裸杀仍有提示）
                if was_busy and proc is self._proc:
                    self._turn_end(err=True)
                self.emit({"kind": "exit", "text": "会话进程已结束（发送消息将自动恢复）"})
                if proc is self._proc:      # 旧代 reader 晚到的 exit 痕迹会晚于回滚区间右端、被并回保留段
                    _trace_append(self.sid, "exit",
                                  "会话进程已结束（发送消息将自动恢复）")   # 同上

    def _hand_over_stream(self, proc):
        """读线程退出前把攒着的流式帧交给投影（死前最后一窗的逐字文本不丢），赶在回合收尾之前——收尾会把流出的
        行定稿。只认当代读线程：旧进程的残帧不许记到新一轮的行上。"""
        if proc is not self._proc:
            return
        try:
            self._flush_stream()
        except Exception:
            pass

    def _drain_stderr(self):
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                if not self.alive:
                    break
                txt = line.decode("utf-8", errors="replace").strip()
                if not txt:
                    continue
                # 取证环形缓冲写入（良性过滤之前，全量留痕）
                try:
                    self._stderr_tail.append(txt)
                except Exception:
                    pass
                # CLI stderr 良性日志过滤——unrecognized_model 是 CLI 对非内置名
                # （Lanz-*）的提醒，模型实际回退默认照常跑（实测 rc=0 输出正常）；
                # 原样 emit 成 raw 事件会在界面显示红字，用户会误以为是模型失效。
                # 真失效走 API 400（result 事件已有独立提示）。
                if "unrecognized_model" in txt or "claude-code:" in txt and "warning" in txt.lower():
                    continue
                self.emit({"kind": "raw", "text": txt})
        except Exception:
            pass

    # ---- 交互式提问 ----
    def ask_open(self, req_id, title, questions):
        """登记一个待答问题并广播 harness_ask 事件（前端渲染可点卡片）。

        同一会话同时只允许一个待答问题：模型是串行调用的，若旧的还没答
        又来一个，说明旧的那个已经没意义了（工具调用已被中断等），直接换掉。
        """
        with self.ask_lock:
            self.ask = {"req_id": req_id, "title": title,
                        "questions": questions, "answer": None,
                        "done": False, "ts": int(time.time() * 1000)}
        self.emit({"kind": "ask", "req_id": req_id, "title": title,
                   "questions": questions})
        return True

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
            self.ask = None

    # ---- 回合边界 ----
    # 回合显式化：起跑（send 占位/CLI 自发回合/peer 续跑）与收尾（result/中断/
    # 退出）都发 turn_* 事件，信封 turn 字段随行；前端未知类型静默跳过，
    # reducer 已消费。
    def _turn_start(self, origin="userInput"):
        """开一个新回合，并声明它由谁触发（词表见 v4feed.TURN_ORIGINS）。"""
        if self._turn_id:
            return
        self._turn_id = new_turn_id()
        try:
            self._turn_msg_ids = set()
        except Exception:
            pass
        self.emit({"kind": "turn_started", "origin": origin})

    def _turn_end(self, err=False, stopped=False):
        # 注：_interrupt_async 在 reader 线程之外调；_run 泵事务持锁重入 _turn_end
        # 的路径已随泵改造移除（防 AB-BA 死锁），RLock 保守保留——勿依赖重入
        # 语义新增持锁调用
        # 用户 @ 过这个成员：这一回合的最终文字回显给用户（被中断的那一轮没有文字）。
        # 排在收尾的最前面：回显只认这一回合的 result，晚一步 last_result 可能已经是
        # 下一回合的
        # stopped 是用户叫停：叫停不算出错，回合按「已停止」记（用户拍板「点击停止后，状态头显示已停止，
        # 和zcode保持一致」）。事件仍是 turn_error——这一轮没有结论，收尾要做的事与出错相同；多带一个
        # stopped 标记，投影据它把回合头记成已停止。出错的原因写在 brief 上：投影读的是它
        if getattr(self, "team_direct_turn", False):
            self.team_direct_turn = False
            if _TEAM_REPLY_HOOK is not None:
                try:
                    _TEAM_REPLY_HOOK(self, None if (err or stopped) else self.last_result)
                except Exception:
                    log.exception("成员答复的回显失败")
        had = bool(self._turn_id)
        if had:
            if stopped:
                self.emit({"kind": "turn_error", "stopped": True})
            elif err:
                self.emit({"kind": "turn_error", "brief": TURN_ERROR_BRIEF})
            else:
                self.emit({"kind": "turn_complete", "text": ""})
            self._turn_id = None
        # Agent Teams：回合终结，「在跑的工具」整表清空——返回永远不来的调用（进程被
        # 杀/工具被拒）不许在面板上一直挂着。有没有 turn_id 都清：CLI 退出这类
        # 没有回合编号的收尾路径同样意味着在飞的调用不会再回来了
        try:
            self._cur_tools = {}
        except Exception:
            pass
        # 全部收尾路径同步清 meta.held（旧盘面标记对账——否则 transcript/stream
        # 会注入一条冗余 turn_complete）。had 才写：无回合纯查询不动盘面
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
        # CLI 自发回合（后台任务完成通知、协作回传续跑等）不经 send()，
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

    def _adopt_turn(self):
        """事件流里模型在干活、会话却报空闲（这一回合的起点没观察到）：补置忙、
        开回合。"""
        with self._busy_lock:      # 置位同步入锁
            self.busy = True
            self.busy_since = int(time.time() * 1000)
        self._turn_start("backgroundResult")

    def _result_is_ours(self, o):
        """主链 result 是否属于当前回合：begun_message_ids 与当前回合已见的
        助手消息号有交集即本回合；缺字段或本回合无消息号（极短回合）按属于。"""
        try:
            b = o.get("begun_message_ids")
            if not isinstance(b, list) or not b:
                return True
            mine = getattr(self, "_turn_msg_ids", None)
            if not mine:
                return True
            return any(m in mine for m in b if m)
        except Exception:
            return True

    # ---- 逐字流式（--include-partial-messages）----
    # 时间窗：读线程攒满一个窗口才进一次投影，块边界不等。时钟单独一个名字，用例只换它
    STREAM_TICK = 0.05

    @staticmethod
    def _s_now():
        return time.monotonic()

    def _on_stream_event(self, o):
        """逐字流式帧：记下各个块从什么时候开始、到什么时候停止流出，攒进时间窗。
        子代理的帧不进主投影；会话报空闲说明回合的起点没观察到，照 assistant 帧
        的办法补置。空转心跳（ping）没有内容，直接丢。"""
        if o.get("parent_tool_use_id") or o.get("isSidechain") or o.get("isMeta"):
            return
        if not self.alive:
            return
        if not self.busy:
            self._adopt_turn()
        now = int(time.time() * 1000)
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

    def _emit_cli(self, o):
        """CLI 的一帧进事件日志。定稿的助手消息把它各个块逐字流出过的起止毫秒
        一并记下（timing）：思考持续了多久只有实时看得到，不随帧落盘的话刷新、
        重启之后又只能估。"""
        item = {"kind": "event", "data": o}
        if o.get("type") == "assistant" and not o.get("parent_tool_use_id"):
            ms, self._stream_ms = getattr(self, "_stream_ms", None), {}
            if ms:
                now = int(time.time() * 1000)
                item["timing"] = {str(k): [v[0], v[1] or now]
                                  for k, v in ms.items()}
        self.emit(item)

    def emit(self, item):
        """事件唯一出口：截断→锁内盖章→落 store→广播（对照 ZCode「先落
        eventStore 再广播 eventSinks」）。seq 分配在 store 锁内——reader/HTTP/
        peer 轮询并发 emit 不会同号乱序。落账后喂投影 feed（v4hub 唯一挂接点，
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


def _is_machine_note(text):
    """这条消息是不是机器续发的（不画用户气泡、不定标题；它拉起的回合来源记为
    team_notice）。
    现在只有一种：Agent Teams 的团队通知（负责人不在 team_wait 里时，成员的完成与
    汇报从收件箱泵进来）。用户手打同样前缀的消息也会命中——前缀带方括号加句式，
    正常聊天不会这么开头。
    旧会话转写里的审计续发行（「[审计] 本回合检测到:」开头）不再产生；回放时不出
    user 行的判定在 transcript（只读兼容）。"""
    t = (text or "").lstrip()
    return t.startswith(TEAM_NOTE_PREFIX)


# 同 key 的机器通知合并后的总长上限（字符）。负责人随时能用 team_wait 拿到整块板，
# 通知只是「有新动态」的提醒，不必无限长
_NOTE_MERGE_MAX = 3000
_NOTE_OMITTED = "（更早的团队动态已省略）"


def _merge_note(old, new):
    """把新到的机器通知并进账本里同 key 的那条：按行去重、保持到达顺序；总长
    超过上限就丢最早的几行，并在开头说明省略过。纯函数。"""
    raw = [x.strip() for x in str(old or "").split("\n") if x.strip()]
    dropped = any(x == _NOTE_OMITTED for x in raw)        # 以前就省略过
    parts = [x for x in raw if x != _NOTE_OMITTED]
    for line in str(new or "").split("\n"):
        line = line.strip()
        if line and line != _NOTE_OMITTED and line not in parts:
            parts.append(line)
    kept, total = [], 0
    for line in reversed(parts):
        if kept and total + len(line) > _NOTE_MERGE_MAX:
            dropped = True
            break
        kept.append(line)
        total += len(line) + 1
    kept.reverse()
    return (_NOTE_OMITTED + "\n" if dropped else "") + "\n".join(kept)


# ---- Agent Teams 的两个接线点 ----
# 都由 team_routes 经登记挂上来（它要碰会话对象，本模块不 import 它——方向只有它 → 这里）：
#   · 成员答复了用户 @ 它的那一轮（_turn_end 调）：(会话, 这一回合的 result) → 回显给用户
#   · 负责人被叫停之后用户又开口了（_team_resume 调）：(会话) → 叫停期间没做的补一遍
_TEAM_REPLY_HOOK = None
_TEAM_RESUME_HOOK = None


def register_team_reply_hook(fn):
    """登记「成员答复了用户」的回调；后登记的覆盖先登记的。"""
    global _TEAM_REPLY_HOOK
    if callable(fn):
        _TEAM_REPLY_HOOK = fn
    return fn


def register_team_resume_hook(fn):
    """登记「负责人解除叫停」的回调；后登记的覆盖先登记的。"""
    global _TEAM_RESUME_HOOK
    if callable(fn):
        _TEAM_RESUME_HOOK = fn
    return fn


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


def _peer_reg_path():
    return os.path.join(os.path.expanduser("~"), ".claude", "sessions")


def _cleanup_peer_reg(pid=None, session_id=None):
    """清理 claude 的 peer 注册条目（~/.claude/sessions/<pid>.json）。

    为什么需要：kill_proc 是强杀（proc.kill()），claude 来不及自己摘注册，
    残留条目指向死 pid —— 之后 ListAgents 会列出幽灵会话，主会话可能把
    协作消息发给一个不存在的 peer。所以要主动摘。

    匹配规则：已知 session_id 时只按 session_id 匹配，
    pid 不能再作为独立命中条件 —— 本机 _resolve_claude_exe() 走的是直连
    claude.exe（is_shim=False），proc.pid 就是 claude 自己的 pid，而 pid 会
    被系统复用。旧写法下「新会话恰好拿到刚死会话的 pid」时，新会话关停会把
    那条 *活着* 的注册删掉（_pid_alive 查的是条目自己的 pid，防不住这个），
    导致主会话 --resume 时 peer 身份被摘、或子代理结果送不回来。
    session_id 未知时才退回 pid 匹配（cmd.exe shim 场景），此时本会话注册
    条目本来也带 pid，能对上。
    删前先确认进程真的死了，避免误删尚在运行的会话注册。
    """
    d = _peer_reg_path()
    if not os.path.isdir(d):
        return
    try:
        names = os.listdir(d)
    except OSError:
        return
    for fn in names:
        if not fn.endswith(".json"):
            continue
        p = os.path.join(d, fn)
        try:
            with open(p, "r", encoding="utf-8") as f:
                o = json.load(f)
        except Exception:
            continue
        if not isinstance(o, dict):
            continue
        if session_id:
            hit = o.get("sessionId") == session_id
        else:
            hit = bool(pid) and o.get("pid") == pid
        if not hit:
            continue
        # 进程还活着就不动（防误删：pid 可能已被系统复用）
        if _pid_alive(o.get("pid")):
            continue
        try:
            os.remove(p)
        except OSError:
            pass


def _pid_alive(pid):
    """跨平台判活（只读探测，不发信号）。pid 无效返回 False。"""
    if not pid:
        return False
    try:
        pid = int(pid)
    except Exception:
        return False
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return False
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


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
    取值顺序：jsonl 尾部倒扫最新非零 usage（跳过子代理行；撞压缩边界归零——
    /compact 后旧值全部过期；进程里记着压缩时刻的，倒扫到的读数行早于它同样
    归零——尾部 1MB 里找不到边界不等于没压缩过）→ 读不到转写时用实时链记下的
    最近一次主链请求输入侧兜底（_live_ctx_used）。last_result 只贡献窗口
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
    import glob as _glob
    path = None
    proj = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    for cand in _glob.glob(os.path.join(proj, "*", s.session_id + ".jsonl")):
        path = cand
        break
    found = False
    compacted = False
    reset_at = int(getattr(s, "ctx_reset_at", 0) or 0)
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
    # jsonl=权威真值；lastResult=兜底值
    s._ctx_used_source = "jsonl" if found else ("lastResult" if used else "none")
    return used, window, compacted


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
