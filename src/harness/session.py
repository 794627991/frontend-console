# -*- coding: utf-8 -*-
"""harness.session —— v3.0 重构自 src/claude_harness.py(机械切割,见 tools/_split_gen.py)"""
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
from .bridges import (TOKEN_RULES, LANGUAGE_RULES, TEAM_NOTE_PREFIX, _bridge_fp, ai_browser_bridge_text,
                      ask_bridge_text, confirm_bridge_text, doc_bridge_text, team_lead_bridge_text,
                      team_member_bridge_text, vision_bridge_text)
from .consts import _sessions, _sessions_lock
from ..eventlog.log import SessionEventLog
from ..eventlog.types import new_turn_id
from .meta import _meta, _meta_load, _meta_lock, _meta_save
from .models import available_models
from .team.archetypes import WORKER_PERSONA, disallowed_tools
from .transcript import _notice_log_append, _tool_summary, _trace_append, re_title
from .vision import _cleanup_peer_reg, _model_vision_mode_dual, _vision_load
from src.core import capability as _capability


# harness_ask 目录里属于本模块的启动文件：<会话号前 16 位>_launch.json（--settings 覆盖
# 文件），以及写了一半的 .tmp（_write_launch_file）。_agents.json 是三角色时代的角色定义
# 文件——三角色 2026-12-07 退役后不再产生，清扫规则留着，把上次运行遗留的清掉。同目录里
# askmcp 的 <会话号前 16 位>.json 不在其中
_LAUNCH_FILE_RE = re.compile(r"^[0-9a-f]{16}_(launch|agents)\.json(\.\d+\.\d+\.tmp)?$")
_PROC_BOOT = time.time()     # 本进程起跑时刻（模块导入即取）：比它早的文件不是本进程写的


def sweep_launch_files():
    """清掉不再有活会话的启动文件（--settings 覆盖文件、旧版遗留的角色定义文件、写了一半
    的 .tmp）。返回删掉的个数。

    对抗审计（2026-12-06）SES-P2：这个文件正常随 start 覆写、kill 时删
    （_launch_files_cleanup）；进程被强杀 / 崩溃 / 关机时就留在数据目录里——覆盖文件
    里有这一家的密钥（直连形态）或入口令牌，会话删了也没人来删。每次 worker 起跑扫
    一遍（lifecycle._gc_loop 起线程时调）：只删**本进程起跑之前**就在的文件——那时的
    进程全没了，不可能还有谁在用；本进程写的一个不动，也就不必跟会话启动赛跑。"""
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


# ---- from claude_harness.py:1036 (HarnessSession) ----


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
        # 用户令（2026-12-06，多方案并存）：会话选的模型属于哪个方案。模型名是各家私有的
        # （同名模型也可能两家都有），光记模型名定不了端点。空 = 默认方案（写在那份全局
        # settings.json 里的那一家）——升级前的会话与没选过模型的新会话都是这样，零迁移
        self.conn = (str(conn or "").strip() or None)
        self.session_id = session_id or None    # claude 侧真实会话 id（复活用）
        # v2.27.18 血统链（用户铁律：续命/重开可以，历史回放不能丢）：
        # 超窗续命等场景换过的新会话 session_id 依序记录。transcript_for
        # 按链把新旧 jsonl 串起来渲染——用户视角回放永远完整。
        self.lineage = list(lineage) if lineage else []
        self.title = title or ""
        self.name = name or None    # --name：peer 网络里别人按它寻址
        # v2.20：权限模式（auto=现状自动执行；confirm=写操作前 ask_user 确认）
        # 与思考等级（None=CLI 自主；low/medium/high/max → MAX_THINKING_TOKENS）。
        # 都随会话持久化，新会话 connect 时指定。
        self.permission = permission if permission in ("auto", "confirm") else "auto"
        self.think = think if think in ("low", "medium", "high", "max") else None
        self.hidden = False         # 识图后台会话：不进用户会话列表（不 sync_meta）
        self.is_vision = False      # 识图会话：start() 时用固定的基础提示词
        self.created = int(time.time() * 1000)
        self.last_active = self.created
        # ---- 运行时（进程相关，不持久化）----
        self._proc = None
        # a397：当前 CLI 进程代锚点（ms，Popen 落笔）——子代理投影的静默
        # 判死用它做代次判别：本代派发的代理生死随本进程，进程活即活
        # （守望/长静默工具型转写可静默小时级）；前代派发（跨代残影）不豁免
        self._proc_started_ms = 0
        # a63（补全）：stderr 取证环形缓冲——_drain_stderr 逐行写入（良性
        # 过滤之前，全量留痕），进程死亡取证（_reader_loop finally 的退出
        # 日志）快照末尾
        self._stderr_tail = deque(maxlen=64)
        # v3.4.54：kill/revive 原子段锁（RLock——热更路径 kill_proc→revive_if_dead
        # 重入同锁）。规则：任何「查 alive → start()」序列必须持本锁，防并发
        # 复活双 Popen（threaded=True 下双 /send 同穿 alive=False 检查窗）
        self._start_lock = threading.RLock()
        # v3.4.54：busy/busy_since 迁移与泵事务锁（RLock——_run 重入
        # send_message 的 CAS 段、_turn_end 重入 _queue_pump 都靠重入）。
        # 全局锁序（防死锁单向序）：_sessions_lock > _start_lock >
        # _busy_lock > _meta_lock > _inbox_lock；_inbox_lock 是纯叶——
        # 锁内只允许纯内存操作，禁 emit/sync_meta/任何 IO
        self._busy_lock = threading.RLock()
        self._inbox_lock = threading.Lock()
        self.alive = False
        self.busy = False
        self.busy_since = None   # 本轮处理计时起点 ms（busy 时有效，供前端恢复计时）
        self.bridge_fp = None    # 注入时的识图引导词指纹（send 前热更检测，见 start()）
        # v4.1.0-a590：本进程启动时注入的**网关配置指纹**（BASE_URL/TOKEN/模型映射/
        # 窗口键）。env 是启动时快照——切 API 方案后活进程仍揣旧 token 打
        # 新网关（401/405）、拿旧模型名（glm-* vs DeepSeek-*）打新网关
        # （400 model not found）。send 前比对，变了就 kill+resume 换新配置。
        # 随元数据落盘：进程被回收重建后仍能判出「这个进程启动时是哪套配置」
        self._env_fp = None
        # v4.1.0-a590（审计 P2-6）：会话模型的来源——"user"（用户 /model 手选）/
        # "scheme"（自动对齐方案）/ None（升级前旧会话）。同方案内改窗口等
        # 配置时不强切手选模型；跨方案仍强切（否则新网关 400 不可用）。
        self.model_origin = None
        # v4.1.0-a590（审计 P2-4）：本会话见过的最大网关实报窗口——判坏数据用，
        # 切方案不清（大窗会话切小窗后 450K 不是坏数据，是真装得下过）
        self._win_hwm = 0
        # v4.1.0-a590：_session_ctx_used 的取值来源（"jsonl"/"lastResult"/"none"），
        # /ctx 回传给前端区分「合法超窗」与「累计口径坏数据」
        self._ctx_used_source = "none"
        self.renewed_at = 0      # v2.27.15：最近一次超窗续命的事件位点（HikLink 等待基准用）
        # v3.5.286：切模型后的首条消息前置口径声明（set_model 写入；真正的
        # 上下文注入点——emit sysnote 只进前端事件流，CLI 模型上下文=jsonl
        # 转写，只有发进 stdin 的消息才进）。发送即清（一次性）
        self._model_switch_note = None
        # v2.27.21：CLI 实报模型名（assistant 事件 message.model）。引导词/
        # 窗口判定以它为准——settings 默认名（如 glm-5.3-flash[1M]）与实跑名
        # （glm-5.3）会错位，三态分类按 settings 名算会把 MCP 类模型判成
        # inline/转交（用户实锤：切方案后仍转交识图会话，白等 7m44s）
        self.live_model = None
        # v2.27.20：peer 回传扫描态。_tr_sid 记路径归属的 session_id（续命/
        # resume 换代后旧路径作废重找）；_tr_lock 防 reader 线程与回传兜底
        # 轮询线程并发扫同一文件（偏移竞争会重复 emit peer 气泡）
        self._tr_sid = None
        self._tr_lock = threading.Lock()
        # v2.17 交互式提问：MCP 工具调用发起的待答问题
        #   {req_id, title, questions, answer, done, ts}
        self.ask = None
        self.ask_lock = threading.Lock()
        # v3.0 事件溯源：events/_seq/clients 三件套收编为 SessionEventLog
        #（信封注入/锁内 seq/epoch 断点续传/协议截断/投影归约，见
        #  src/eventlog/）。旧属性 _seq 保留为只读属性（to_meta/续命位点读）。
        self.log = SessionEventLog(self.sid)
        self._turn_id = None       # 当前回合 id（turn_* 事件与信封 turn 字段用）
        # v3.1（#10/#14）durable 输入账本：busy 期排队输入的服务端真源（此前
        # 纯前端本地队列，刷新即丢）。条目带世代 gen——/rewind 换代即作废旧
        # 代条目（回退后的世界线里它们失去意义）。随 meta 落盘跨重启/回收。
        self._inbox = []
        self._gen = 0
        self._pump_timer = None    # 回合终结自动泵的延迟器（防重入）
        self._closed = False       # v3.4.76R2：会话已删除——泵链/复活闸（R1）
        self._pumpFailN = 0        # v3.4.76R2：泵连续失败计数（R2 退避闸）
        # 多方案并存：本进程启动时用的配置（_launch_plan 的结果；None = 没有方案，
        # 进程读全局 settings.json）。send 前重算一遍与它比，变了就换新进程
        self._launch = None
        # 本进程的 --settings 启动覆盖文件（多方案并存：端点、密钥、档位与窗口都写在
        # 里面）。start 时写、kill 与进程自然退出时删，见 _launch_files_cleanup
        self._launch_file_path = None
        # v3.5.123（用户口径「子代理在飞不许结束大回合」）：后台子代理在飞
        # 登记表 + hold 旗——主链 result 到达但仍有 is_backgrounded 任务在跑
        # 时：busy 保持、回合不收（defer 到真终点）、前端 turn_hold 保持
        # 工作中；三级温和探活兜底见 _bg_monitor（分级提示/集空闲置/■中断）——v3.5.182 硬顶退役
        # v3.5.317：slow 键死字段清除（v3.5.183 三档探活改用 p30/p45/p60 后
        # 全仓零读取）
        self._bg_tasks = {}      # tid → {"t0","desc","aid","task_id"}
        # v4.0.4：本进程登记过的真子代理 tid 集——后台 Bash 的
        # task_notification 也走同一分支，靠它区分，防止把 Bash 工具行当
        # 子代理收口（会误标工具行终态）。
        self._sub_tids = set()
        # 2026-12-01（用户需求「后台任务执行时，我得知道有几个后台在执行、
        # 运行多久了」）：后台 Bash（run_in_background）在飞登记表。
        # CLI 对后台 Bash 也发 task_started/task_notification，但
        # subagent_type 为空——与真子代理靠这一个字段天然分开，所以它一直
        # 被 _emit_task_mirror 刻意排除（见注释：fire-and-forget shell 不该
        # 锁大回合）。这里只**另外**登记一份给前端看，不碰 _bg_tasks/
        # _sub_tids 那套保活语义。desc 从 tool_use 输入补（实测 task_started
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
        # v3.5.98：会话创建时的 API 方案名（跨方案发消息拦截依据）。切方案
        # 会换网关/模型映射/上下文窗口，旧会话续发必然错位（上下文大小不一
        # 致/模型名不被新网关认）。None=升级前的旧会话（无标记），按用户拍板
        # 放行不拦；仅新会话起打标强制。
        self.scheme = None
        # 2026-12-04：文档监视（AI 生成的文档自动在右侧面板打开）——惰性建，见 _doc_watch
        self._doc_watch_inst = None
        # ---- Agent Teams（2026-12-03 用户令：三角色不要，整体换成 Agent Teams）----
        # team：团队模式开关，会话级、默认开（2026-12-07 用户拍板）。只对负责人会话有
        #   意义：开着就带团队工具与负责人版协作约定。识图后台会话、机器人会话关。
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
                # v2.35.2：事件序号随元数据落盘——会话对象被重建（闲置回收/
                # 重启后 _get_or_create）时续号。否则 _seq 归零重计，新事件
                # 序号全部小于前端快照里的旧 seq，被防重放守卫整批吞掉，
                # 会话看起来活着、事件永远不来（切不活跃会话场景的主害之一）
                "seq": self.log.last_seq,
                # v3.0：日志代际随元数据落盘——GC 重建沿用（可 resume），
                # /rewind 换代（客户端旧水位作废，只能 reset 重建）
                "epoch": self.log.epoch,
                # a116 十四次全审：v4 投递序号高水位——必须跨重启持久化，
                # 否则新 feed 起点低于旧客户端游标 → 静默丢历史（详见
                # v4feed._claim_base 的注释）
                "wseq": getattr(self.log, "wseq_hwm", 0),
                # v3.1（#10/#14）：durable 输入账本 + 世代号——重启/闲置回收
                # 后队列不丢；gen 让 /rewind 后作废旧代条目的判定可跨重启
                "inbox": _inbox,
                "gen": _gen,
                # v3.5.98：会话方案名随元数据落盘（GC/重启后标注不失忆）
                "scheme": self.scheme,
                "conn": self.conn,       # 多方案并存：会话选的模型属于哪个方案（空 = 默认方案）
                # v4.1.0-a590：进程启动时注入的网关配置指纹随元数据落盘——进程被
                # 闲置回收/重启后重建的对象仍能判出「启动时是哪套配置」，
                # 否则 _env_fp=None 会让热更判定失效（旧 token 打新网关）。
                # 值只是 16 位 sha256 摘要，不含 token 明文（见 _live_config_fp）
                "env_fp": self._env_fp or None,
                # v4.1.0-a590：模型来源跨 GC/重启保留（否则回收后手选标记丢失，
                # 下次同方案改配置会把用户手选的模型静默改回默认）
                "model_origin": self.model_origin,
                # Agent Teams：团队开关与成员身份随档案落盘——成员会话被闲置回收、
                # worker 重启后重建对象，靠这几项认回它是谁
                "team": bool(getattr(self, "team", True)),
                "team_locked": bool(getattr(self, "team_locked", False)),
                "team_root": getattr(self, "team_root", None) or None,
                "team_name": getattr(self, "team_name", None) or None,
                "team_archetype": getattr(self, "team_archetype", None) or None,
                # v3.5.154：大回合保活标记随元数据落盘——进程死亡（任务/回传
                # 全丢）后，重启的新进程据此识别「上一回合的 turn_hold 未收尾」，
                # 切回会话/重连订阅时补发 turn_complete 解前端挂死
                "held": bool(self._held)}

    def sync_meta(self):
        if getattr(self, "hidden", False):
            return          # 识图后台会话不出现在用户会话列表
        with _meta_lock:
            _meta_load()
            _meta[self.sid] = self.to_meta()
        _meta_save()

    # ---- 多方案并存：这个进程该用哪一家（配置在 launch_cfg，这里只管取与落文件）----

    def _session_profile(self, cached=True):
        """会话所属方案（算法见 _profile_for_conn）。cached 只给界面轮询用（窗口账本
        每几秒读一次）；起进程前现读。"""
        return _profile_for_conn(self.conn, cached)

    # ---- Agent Teams：本会话在团队里是谁 ----

    def _team_role(self):
        """本会话的团队身份：member = 团队成员；lead = 团队负责人且团队开着；
        None = 没开团队（或识图后台会话）。决定 MCP 配置里带哪版团队工具、
        系统提示里带哪段协作约定。"""
        if getattr(self, "is_vision", False):
            return None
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
        if not self.hidden and not self.is_vision:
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
        argv += ["-p",
                 "--input-format", "stream-json",
                 "--output-format", "stream-json",
                 "--verbose",
                 "--permission-mode", "auto"]
        # 多方案并存（用户令 2026-12-06）：本进程该用哪一家先算出来（端点、密钥、
        # 档位、窗口），后面的引导词都按它来。任何失败都不阻塞启动——
        # 算不出来就是「没有方案」，进程照旧读全局 settings.json
        _before_via = (getattr(self, "_launch", None) or {}).get("via")   # 上一次启动走的那条路
        self._launch = None
        try:
            self._launch = self._launch_plan()
        except Exception:
            self._launch = None
        # Agent Teams 的成员会话：不带交互提问引导、按原型硬禁写工具（身份说明在团队
        # 提示里，见 _team_text）。识图后台会话永远不是成员
        _is_member = (not self.is_vision) and bool(getattr(self, "team_root", None))
        # v2.17：注册交互式提问 MCP（ask_user）。--permission-mode auto 下任何
        # 未预授权的工具都会被权限系统拦下并自动拒绝（headless 没有提示通道），
        # 所以必须用 --allowedTools 预授权，否则 ask_user 调用直接失败。
        # --mcp-config 是追加式的（实测：内置 codegraph/headroom 等仍在），
        # 不会覆盖用户已有的 MCP。
        if not self.is_vision:
            # v3.5.36（用户拍板「多模态模型 MCP 直接不启用；非多模态默认启用」）：
            # vision server（本地兜底 analyze_image）按主会话模型形态注入——
            # inline（多模态直读）连 server 都不配，analyze_image 从工具列表
            # 彻底消失（模型连尝试入口都没有，比不预授权更干净）；非多模态
            # 默认注入（那是它唯一的看图通道）。ask_user 始终在（交互提问
            # 与识图无关）。
            # v3.5.126（内网实锤缺陷1）：双名判定——实报名（网关动态路由
            # 别名，会轮转）与配置名（用户亲手选）任一判 inline 即 inline
            _inline_mm = _model_vision_mode_dual(self._eff_model(), self.model) == "inline"
            # Agent Teams：团队工具挂在 harness server 里，按本会话的身份给——成员会话
            # 给成员版，开了团队的负责人会话给负责人版，没开的不带（省 token）
            _team_role = self._team_role()
            _cfg = _ask_mcp_cfg_path(self.sid, self.permission,
                                     include_vision=not _inline_mm, team_role=_team_role)
            if _cfg:
                argv += ["--mcp-config", _cfg]
                # allowedTools 与 server 注入同步：vision server 没配时两个
                # 识图工具名也不预授权（网关主通道名同理——inline 时模型
                # 不该看到任何识图入口）
                # 成员会话没有 ask_user（见 askmcp._ask_mcp_cfg_path）；团队工具
                # 全名从清单出，不手抄
                _tools = [] if _team_role == "member" else ["mcp__harness__ask_user"]
                _tools += ["mcp__harness__" + _n for _n in team_tool_names(_team_role)]
                if _vision_load()["enabled"] and not _inline_mm:
                    # v3.5.104：本地工具升主通道。
                    # v3.5.126（内网实锤缺陷3）：4_5v 是幽灵授权——除 BigModel
                    # 网关外无 server 注册，列进 allowedTools 只是每次会话的
                    # 无效项；移除（提示词兜底阶梯的「网关内建工具」措辞已
                    # 允许不存在，不受影响）
                    _tools += ["mcp__vision__analyze_image"]
                argv += ["--allowedTools", ",".join(_tools)]
        # v2.14：识图后台会话用固定基础提示词；普通会话走用户提示词体系 +
        # 识图转交引导（主会话默认不知道有识图同伴，必须显式告知）。
        if self.is_vision:
            sys_prompt = (_vision_load().get("prompt") or "").strip()
            self.bridge_fp = None   # 识图会话自身不参与引导词热更
        else:
            # v2.20：model=None 的会话实际跑 settings 默认模型——多模态判定
            # 必须按实际模型来，否则默认多模态模型也被教去转交识图会话
            # v2.27.21：实报名（live_model）优先——revive 换词重启时按真实
            # 在跑模型注入（settings 名与实报名错位是转交 bug 的真根因）
            eff_model = self._eff_model()
            parts = [LANGUAGE_RULES,
                     TOKEN_RULES,
                     self._team_text(),
                     vision_bridge_text(eff_model, self.model),
                     "" if _is_member else ask_bridge_text(),
                     ai_browser_bridge_text(),   # 常驻功能：每条会话都带（无开关）
                     doc_bridge_text()]          # 边做边看（2026-12-04 用户令，常驻）
            if self.permission == "confirm":
                parts.append(confirm_bridge_text())
            sys_prompt = "\n\n".join(p for p in parts if p)
            # v2.27.13：记注入时的引导词指纹——系统提示是进程启动参数，
            # 活会话不会因代码升级/名单调整换新词（用户实锤：MCP 类模型
            # 揣着旧「转交版」绕识图会话白等 1m20s）。send 前对指纹热更。
            self.bridge_fp = _bridge_fp(eff_model, self.model,
                                        team_text=self._team_text())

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
        # 身份说明里的约束硬；识图后台会话与负责人会话不禁
        _dis = disallowed_tools(getattr(self, "team_archetype", None)) if _is_member else []
        if _dis:
            argv += ["--disallowedTools", ",".join(_dis)]
        if sys_prompt:
            argv += ["--append-system-prompt", sys_prompt]
        if self.name:
            argv += ["--name", self.name]     # peer 寻址名（识图会话靠它被找到）
        # 复活：claude 侧已有真实 session_id → --resume 续上下文
        if self.session_id:
            argv += ["--resume", self.session_id]
        if self.model:
            # a634（用户实锤「claude 进程退出 unrecognized_model deepseek-flash[1m]」
            # 会话直接死亡）：CLI 新版校验模型注册表，自定义网关模型带 [1m]/[1M]
            # 上下文后缀被拒收→进程退出→会话死。argv 剥后缀（网关本就不认，
            # 剥离先例 routes.py:2549）；self.model 保留全名——上下文窗口账本
            # （session.py:2502 族）仍读后缀定 1M 档
            argv += ["--model", re.sub(r"\[[^\]]+\]$", "", self.model)]
        env = self._doc_env(dict(os.environ))
        env.setdefault("TERM", "dumb")
        # v2.20：思考等级 → CLI 的 MAX_THINKING_TOKENS（透传到网关/模型侧
        # 的 thinking budget；不支持时被忽略，无害）
        if self.think:
            env["MAX_THINKING_TOKENS"] = str(
                {"low": 4096, "medium": 10240, "high": 20480, "max": 31999}[self.think])
        _trust_workspace(self.cwd)
        # v4.1.0-a590：记录本进程启动时注入的网关配置指纹（与 env 注入同源）。
        # send 前与 settings.json 现值比对，变了就换新进程——否则切方案后
        # 旧进程拿旧 token/旧模型名打新网关必 401/405/400。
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
            # v4.0.6（复审实锤）：Popen 失败时（cwd 不存在/权限/解释器缺失）
            # 临时 settings 文件已经写盘但没有任何 cleanup 路径 → 每次失败
            # 泄漏一个 claude_audit_*.json 到 %TEMP%（实测已积 14 个）。
            # 这里补一次清理再原样抛出。
            self._launch_files_cleanup()
            raise
        # 2026-12-04：文档监视换新的（旧的先叫停——见 _doc_watch_reset）。close() 叫停过
        # 旧监视（复活后的会话不许再用一个已停的）；回合状态也该随新进程清零
        self._doc_watch_reset()
        self.alive = True
        self.busy = False
        self._proc_started_ms = int(time.time() * 1000)   # a397：进程代锚点
        # v2.35：本进程实例已见的 init 事件数——第 2 个起是「新回合起跑」
        # （CLI 自发回合：后台任务完成通知/协作回传续跑），据此补置 busy
        self._init_n = 0
        self.last_active = int(time.time() * 1000)
        self.reader = threading.Thread(target=self._reader_loop, daemon=True)
        self.reader.start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        # 重试代理没了（被停 / 端口被占）：这个会话这一轮直连，没有自动重试——用户该知道。
        # 只在「上一次不是直连」（含第一次启动）的那一下说一次。放在这里而不是只放在
        # 配置热更那一处：会话第一次起来就是直连时，原先谁都不说
        # （对抗审计 2026-12-06 SES-P3）
        try:
            _L = self._launch
            if _L and _L["via"] == "direct" and _L["why"] \
                    and _before_via != "direct" and not self.is_vision:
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
        v2.14：强杀会让 claude 来不及清理 peer 注册条目（~/.claude/sessions/
        <pid>.json），残留条目指向死 pid —— 下次 ListAgents 会看到幽灵会话。
        所以杀完主动清理自己那条注册。
        v2.20：quiet=True 吞掉随之而来的 exit 事件——会话内切模型重启进程
        是计划内动作，不该弹「会话进程已结束」吓人。
        v2.25：进程已死透（reader loop 早已收尾）时不设 _suppress_exit——
        标志位无人消费会残留，吞掉下一次真正的意外退出（两次切模型且
        中间进程已自然退出的触发链）。
        v3.4.54：整体持 _start_lock——kill 是 revive 的前置清理，两段各自
        持锁会在间隙漏进并发 start（proc.kill/wait ≤2s 有界 IO，可入锁）。"""
        with self._start_lock:
            self.alive = False
            # 进程没了，网页转 PDF 的令牌跟着作废（2026-11-30 自审 R-P3：原来
            # 只在 close() 里撤，闲置回收、切模型杀进程之后旧令牌继续有效）
            try:
                from src.doc import doc_tools as _dt
                _dt.revoke_token(self.sid, urgent=True)
                self._doc_token = None
            except Exception:
                pass
            with self._busy_lock:      # 锁序 _start_lock > _busy_lock（单向）
                self.busy = False
            self.bg_in_flight_clear()   # v3.5.123：kill=子代理全灭，保活状态同步清
            self._launch_files_cleanup()
            if quiet:
                proc_alive = bool(self._proc and self._proc.poll() is None)
                if proc_alive:
                    self._suppress_exit = True
            self.ask_cancel()       # v2.17：别让 MCP 侧的提问继续空转等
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

    def _doc_env(self, env):
        """给 AI 子进程的环境加上文档运行时与内置技能（D08、D11、D12；设计
        6.8.3、6.11.4）：PATH 前置 docenv 与资源包里的工具、NODE_PATH、共享脚本
        的位置，以及网页转 PDF 要用的后端地址与本会话的令牌。只注入到这个
        子进程，不改系统 PATH。任何一步失败都不能挡会话启动。

        分成互相独立的三段，各自兜住（2026-11-30 自审 R-3：原来捆在一个 try
        里，同步一抛异常，令牌和环境就整体跳过了，AI 拿到的会话里 PATH、
        NODE_PATH、FC_DOC_ENV 全没有，却没人知道为什么）：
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
        # 2026-12-04：文档监视跟着会话关——它的打开线程握着会话对象，不叫停的话整个
        # 会话回收不掉（线程空闲够久也会自己退，这里是确定的那一条）
        try:
            w = getattr(self, "_doc_watch_inst", None)
            if w is not None:
                w.close()
        except Exception:
            pass
        # 会话关了，网页转 PDF 的令牌跟着作废，它名下的页面一并关掉（设计 6.7.6）
        try:
            from src.doc import doc_tools as _dt
            _dt.revoke_token(self.sid)
            self._doc_token = None
        except Exception:
            pass
        # v3.4.76R（复核问题四）：先取消泵重试链——close 后 3s 链到点会把
        # 已删会话的 inbox 回插+sync_meta 复活进账本（窗口 0.8s→3.8s 被重试
        # 机制放大）。cancel 后链即断，_run 到点也见 timer 被换不复活
        try:
            with self._inbox_lock:
                self._closed = True   # in-flight _run 的 revive/挂链闸（R1）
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
        """会话用的方案已经不在了（被用户删了）→ 回到默认方案，并告诉用户：前端出一条
        分割线，下一条消息前置新模型的识图口径（进 CLI 上下文的唯一通道）。
        返回被换掉的旧模型名，没换是 None。两处调用：发送前的配置检查（进程活着）、
        revive_if_dead（进程不在了的闲置会话）。"""
        try:
            _swapped = _reconcile_model_with_live(self)
        except Exception:
            return None
        if _swapped:
            # v4.1.0-a590（审计 P2-5）：_model_switch_note 是唯一进 jsonl 上下文的通道
            # （emit 只到前端）。否则新模型看不到识图口径，会模仿历史里旧工具的
            # analyze_image/Read 惯性（v3.5.285 用户铁令）
            self._model_switch_note = _vision_note_for(self.model)
            self.emit({"kind": "model_switched",
                       "text": "%s → %s（这个会话用的方案已被删除，"
                               "回落默认方案）" % (_swapped, self.model)})
            try:
                self.sync_meta()
            except Exception:
                pass
        return _swapped

    def revive_if_dead(self, fresh=False):
        """已死会话复活（有 claude session_id 才能续上下文）。返回能否用。
        v3.4.54：整体持 _start_lock 且锁内复查 alive（双检）——与 kill_proc
        同锁原子，并发复活只允许一个 start() 胜出。
        fresh=True：没有 session_id 也起（没有可续的上下文，就开个新的）。给「配置
        变了、进程是我们自己 kill 的」那几处热更用——进程是我们杀的，就得由我们拉
        回来。对抗审计（2026-12-06）SES-P2：原来那几处 kill 完一律不带 fresh，刚起来
        还没拿到 session_id 的会话救不回：报「请重发」，重发又被接口层以「会话已失效」
        挡回，只能新建。接口层用户主动发消息的那几处仍不带：那是会话自己死的，
        没有上下文可续时如实报失效（不悄悄开一个新会话把消息发出去）。
        闲置会话（进程不在了）先核一遍它用的方案还在不在（收尾审计 2026-12-06）：
        发送前那段配置检查只在进程活着时做，这里不核的话，拉起来的进程读全局
        settings.json、命令行里却还带着已删方案的模型名。"""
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
        """v2.27.21：有效模型名——CLI 实报（live_model）优先于会话 model
        优先于 settings 默认。识图三态/上下文窗口判定统一走这里：实报名
        才是真正在跑的模型（settings 名经网关映射后可能完全不同，实测
        flash 名义 inline vs 实跑 glm-5.3 应为 mcp，错位导致错误引导词）。"""
        return self.live_model or self.model or available_models().get("default")

    # ---- 文档监视：AI 生成的文档自动在右侧面板打开（2026-12-04 用户令）----
    def _doc_panel_hook(self):
        """文档监视要的三样东西：(自动打开认的扩展名, 其中图片的扩展名, 打开入口)。

        扩展名取 doc_tools.AUTO_OPEN_EXTS——面板能显示、但一律不自动打开的类型（txt /
        json，用户令 2026-12-06「太容易误报」）不在其中，监视从抽路径到扫目录都不会
        认它们；面板本身照样能显示它们（AI 要给人看就自己调 open_document）。

        跨进程按需导入 doc_tools，**不走能力表**：本模块在 worker、doc 的插件在主
        进程侧，查表必然落空（同 doc_tools._res_boot 的说明）。doc 域不在时返回
        空与 None，监视随之整块关闭（harness/doc_watch.py 文件头）。打开入口是下面
        的闭包 panel_opener——**文档监视**对 doc 域的直接依赖只此一处（会话里另外
        几处——_doc_env、close、kill_proc——是网页转 PDF 的令牌与环境那一路的）。"""
        try:
            from src.doc import doc_tools as dt
        except ImportError:
            return (), (), None

        def panel_opener(path):
            """打开入口：由监视在它的打开线程里调（不在请求上下文内，见 open_in_panel）。"""
            return dt.open_in_panel(path, sid=self.sid)

        return (tuple(dt.AUTO_OPEN_EXTS), tuple(dt.AUTO_OPEN_IMAGE_EXTS), panel_opener)

    def _doc_watch_reset(self):
        """进程重新拉起时换一个新监视：旧的先叫停——它的打开线程还握着旧回合的状态，
        留着不关就是两条线程各自往面板推，「后到的换掉先到的」不再有保证。"""
        w = getattr(self, "_doc_watch_inst", None)
        if w is not None:
            try:
                w.close()
            except Exception:
                _doc_watch_note("旧监视的关闭")
        self._doc_watch_inst = None

    def _doc_watch(self):
        """本会话的文档监视，首次事件到达才建（那时才知道 doc 域在不在）。旧实例 /
        测试构造（__new__ 不跑 __init__）缺属性时惰性补——与 _emit_task_mirror 同款。"""
        w = getattr(self, "_doc_watch_inst", None)
        if w is None:
            from .doc_watch import DocWatch
            exts, images, opener = self._doc_panel_hook()
            w = self._doc_watch_inst = DocWatch(self.cwd, exts, images, opener)
        return w

    @staticmethod
    def _doc_watch_blocks(o):
        """事件 message.content 的块列表；legacy 形态（message 为字符串 / 不是对象）
        → 空列表，与事件循环里的 a667 防崩同一个口径。"""
        msg = o.get("message") if isinstance(o, dict) else None
        blocks = msg.get("content") if isinstance(msg, dict) else None
        return blocks if isinstance(blocks, list) else []

    def _doc_watch_tool_use(self, o):
        """assistant 事件里的 tool_use 块交给监视。子代理的事件一样算——文档是谁
        生成的都要打开（审计那边排除子代理是因为只追主会话的纪律）。"""
        w = self._doc_watch()
        for b in self._doc_watch_blocks(o):
            if not (isinstance(b, dict) and b.get("type") == "tool_use"):
                continue
            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
            # input 整个交给监视抽字符串值：嵌套的也算（MultiEdit 的正文在 edits[] 里，
            # 只取顶层会整段漏掉）
            fp = str(inp.get("file_path") or inp.get("notebook_path") or "")
            w.on_tool_use(str(b.get("id") or ""), str(b.get("name") or ""), inp,
                          script_dir=os.path.dirname(fp) if fp else None)

    def _doc_watch_tool_result(self, o):
        """user 事件里的 tool_result 块交给监视（只取其中的文本块）。一个事件一批：
        并行调用的几个结果同时返回时，会话目录只扫一次。
        **返回文本为空的块也要交**：Bash 没有输出时 tool_result 的内容就是空串，
        按内容非空才交的话，这次调用在监视那里永远收不了尾——登记不清、按调用
        起点的目录扫描不做，那次运行里落的盘只能等回合兜底。"""
        items = []
        for b in self._doc_watch_blocks(o):
            if not (isinstance(b, dict) and b.get("type") == "tool_result"):
                continue
            c = b.get("content")
            if isinstance(c, list):
                c = "\n".join(str(x.get("text") or "") for x in c
                              if isinstance(x, dict) and x.get("type") == "text")
            items.append((str(b.get("tool_use_id") or ""), c if isinstance(c, str) else ""))
        if items:
            self._doc_watch().on_tool_results(items)

    def _doc_watch_result(self, o):
        """result 事件：回合兜底——AI 最终回复里给出的路径，这一回合没打开过的补开。"""
        t = o.get("result") if isinstance(o, dict) else None
        if isinstance(t, str) and t:
            self._doc_watch().on_result_text(t)

    def _doc_watch_boundary(self):
        """用户消息边界（回合以用户的消息为界）。还没建过监视就不建。
        自己兜住异常：它排在 stdin 写成功之后，抛了会跳过后面定标题、画面气泡那一段。"""
        try:
            w = getattr(self, "_doc_watch_inst", None)
            if w is not None:
                w.on_boundary()
        except Exception:
            _doc_watch_note("回合边界")

    # ---- Agent Teams：会话级「当前在干什么」----
    def _tool_track(self, o):
        """记下主链这一次发出的工具调用（任务管理面板上成员卡的「当前在干什么」）。
        子代理事件不算。只记内存、零盘 IO；工具返回到达时摘掉（_tool_track_result），
        回合终结整表清空（_turn_end）。
        message 可能不是对象（legacy 形态是字符串）——自己兜住。
        顺带记后台 Bash 的命令摘要（2026-12-01：它的真源就是 tool_use 输入——实测
        task_started 帧不含 description，而这里的 input.description 一直接着。按
        tool_use id 记下，等 task_started 帧到了按 tid 补；给它看的是前端的
        「N 个后台命令」胶囊）。"""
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
                # 与 _emit_task_mirror 里的处理一致（对抗审 P3）
                if getattr(self, "_bg_tool_desc", None) is None:
                    self._bg_tool_desc = {}
                self._bg_tool_desc[_tid_tu] = {"desc": _desc_tu, "cmd": _cmd_tu}
                if len(self._bg_tool_desc) > 256:   # 防无界增长
                    self._bg_tool_desc.pop(next(iter(self._bg_tool_desc)))
                # 对抗审 P2：若 task_started **先于** tool_use 到达，登记那一刻
                # 取不到描述（_bg_tool_desc 还是空，条目 desc 恒空、此后再无
                # 回填路径）。这里反查一次在飞的登记，命中就补上。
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
        退役（2026-12-07 用户令）；现在只有后台保活的探活提示（_bg_monitor_ensure）
        在用。v4 消息流不落保活卡（a93S：监控噪音不进消息流），实时与存档仍有。"""
        self.emit({"kind": "audit", "text": text[:4000]})
        _notice_log_append(self.sid, text)

    def _autorenew_on_overflow(self, text, image_paths, file_paths,
                               used, mwin, eff_model):
        """超窗自动续命（v2.27.15，仅机器人这类远程无人在场会话）。
        旧会话上下文已超当前模型窗口（切 API 方案模型变小所致）——拒发的话
        手机侧永远收不到回复。做法：导出旧对话主干注入新会话首条消息，
        self 改指新 claude session_id（对外 sid 不变，用户无感），
        再把本条消息作为正常轮次发出。返回 True=已续命并已发送。
        失败路径返回 False 走原有拒发提示（别把用户消息吞了）。"""
        if getattr(self, "is_vision", False):
            return False   # 识图配角会话不续命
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
        # v2.27.18：旧 session_id 记入血统链——transcript_for 按链串接历代
        # jsonl，历史回放不丢（用户铁律：重开可以，回放不能丢）。
        # v3.4.54R（全审回炉）：kill+换代+start 整体持 _start_lock——对象已
        # 发布进 _sessions，锁外间隙并发 revive_if_dead 会双 Popen
        with self._start_lock:
            self.kill_proc(quiet=True)
            if self.session_id:
                self.lineage = list(getattr(self, "lineage", None) or []) + [self.session_id]
            self.session_id = None
            self.title = None           # 让首条真实消息重新定标题
            try:
                self.start()
            except Exception as e:
                log.warning("超窗续命：新会话启动失败 %s", e)
                return False
        seed = ("[系统] 上一会话上下文已超当前模型窗口，自动重开。以下是此前"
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

    def send_message(self, text, image_paths=None, file_paths=None, boundary=True,
                     cmd=None, skip_capacity=False):
        """发消息：文本 + 可选图片（base64 块，实测网关透传）+ 文件路径（文本
        附录，任何模型都能用 Read 读）。返回 (ok, err)。

        skip_capacity=True：跳过容量判定。仅供**已按安全余量裁剪过转写**的
        调用方使用（/rescue 的自动续跑）。注意裁剪不会改变 _session_ctx_used
        的读数（它取 jsonl 尾部最后一条 assistant usage），不跳过的话
        「越需要救援的场景越救不回来」（v4.1.0-a590 审计 P1）。"""
        # 上下文超窗拒发（用户定调）：切 API 方案会把模型强制跟着切小窗
        # （快照带模型映射），1M 会话攒超 256K 后发消息必 400 prompt is
        # too long（实测 267112 > 262144）——直接拦在发送前并给出路。
        # 3% 余量：prompt 除历史外还有 system/工具定义等固定开销。
        # /compact 后 _session_ctx_used 撞压缩边界归零，即可继续发。
        # v4.1.0-a590（用户拍板推翻 v3.5.98 的方案名硬拦）：跨方案不再无条件拒发，
        # 改为**只按上下文容量判定**——智谱与内网网关之间模型映射不兼容，但
        # 「能不能继续」的物理依据只有一条：本会话已用 tokens 放不放得进
        # **当前方案**的窗口。规则：
        #   · 小窗会话 → 切大窗方案：永远放行（容量只增不减）；
        #   · 大窗会话 → 切小窗方案：已用 ≤ 小窗安全线则放行，超了才拦；
        #   · 判定用当前方案窗口现算，不信"会话创建时的方案名"（方案名
        #     相同的两个方案窗口也可能不同；方案名不同的也可能一样大）。
        # 老会话（升级前无 scheme 标记）同样只走容量判定，天然兼容。
        try:
            eff_model = self._eff_model()
            if _should_run_capacity_check(eff_model, self.session_id, skip_capacity):
                used, _w, _c = _session_ctx_used(self)
                # v2.27.22：窗口走候选链（配置名后缀优先）——实报裸名无 [1M]
                # 信息，单看它 1M 会话会被判成 256K 误拒（用户实锤）
                mwin = _session_ctx_window(self)
                # v4.1.0-a590：跨方案判定用**当前方案**的窗口，不回落 last_result
                # 实报（那是旧方案旧网关报的，切方案后不成立）
                _lwin = live_ctx_window(self) or mwin
                # a591：处置判据抽成 _capacity_verdict（纯函数，可测）——
                # 原 20 行 if 里的 P0 续命次序与 /compact 豁免一条测试都没有。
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
                # a591：这里原来还有一段 `if _over: ... return False, 文案`。
                # 它不可达——_over 与 _scheme_capacity_block 的最后一条判据
                # 是同一条线（used >= int(win*0.97)），非 /compact 时上面
                # 必先 return。唯一逃过的是 _lwin<=0 的病态态（0K 窗口文案），
                # 那种情况更该放行而不是拒发。删掉可防两套口径日后漂移。
        except Exception:
            pass   # 检测自身失败不拦发送（读不到用量时维持原行为）
        # base_url 死代理自愈的第二时机（用户实锤）：start 里的自愈只在起
        # 进程时跑——claude 启动时代理还活着、之后代理被停，进程不死就永远
        # 不走 start，消息全打进死端口。发送前发现 base_url 已恢复直连，
        # 就重启进程换新配置（有 session_id 则复活续上下文，本条照常发）。
        if self.alive and not self.busy:
            try:
                ensure_direct_if_proxy_down = _capability.lookup("net", "proxy").ensure_direct_if_proxy_down
                if ensure_direct_if_proxy_down("claude_send"):
                    with self._start_lock:      # kill+revive 原子对（重入子调用同锁）
                        self.kill_proc(quiet=True)
                        if not self.revive_if_dead(fresh=True):
                            return False, "会话进程已退出（base_url 已恢复直连，请重发）"
            except Exception:
                pass
            # v2.27.13：识图引导词过期热更——系统提示是进程启动参数，代码升级
            # / mm_mcp 名单调整后活会话仍揣旧词（用户实锤：MCP 类模型被旧
            # 「转交版」带去绕识图会话白等）。指纹变了就 kill+resume 静默换新
            # （与切模型同款，上下文保留），本条消息照常发。
            if self.alive and self.bridge_fp is not None:
                try:
                    eff_model = self._eff_model()
                    # 团队开关、成员身份也在指纹里（team_text）：开关一切、或成员
                    # 被换了原型，活进程同样揣着旧词旧工具，下一条消息前换新
                    if _bridge_fp(eff_model, self.model,
                                  team_text=self._team_text()) != self.bridge_fp:
                        with self._start_lock:  # kill+revive 原子对（重入子调用同锁）
                            self.kill_proc(quiet=True)
                            if not self.revive_if_dead(fresh=True):
                                return False, "会话进程已退出（识图引导词已更新，请重发）"
                except Exception:
                    pass
            # v4.1.0-a590：网关配置指纹热更（切 API 方案的兜底）——env 是启动时注入
            # 的，切方案后活进程仍揣旧 token/旧模型名。指纹变了就**先对齐
            # 模型名**（旧网关私有名新网关不认，400 model not found）再
            # kill+resume 换新配置，上下文与 session_id 全保留（与切模型同款）。
            # 放在 base_url 自愈与 bridge_fp 之后：那两路已先重启过的进程指纹已新。
            #
            # v4.1.0-a590（审计 P2-7/P2-8）：`_fp_now` 为空（settings 读不到）时
            # **整段跳过**——探测失败不该产生副作用（否则每回合多一次全量
            # 元数据落盘，且永远补不上基线）。
            # `alive and _env_fp is None` 只可能来自「start 那刻 settings 读
            # 不到」：此时活进程可能是揣着旧 token 起的，若只补记不重启，
            # 后续指纹恒等 → 401 永不暴露 → 会话死锁到 GC。故补记 + 重启一次。
            if self.alive:
                try:
                    # 用户令（2026-12-06，多方案并存）：会话该用的配置 = 它自己的「方案 ·
                    # 模型」算出来的那份（_launch_plan）。与进程启动时那份的指纹不同就换
                    # 新进程：代理起来 / 停了、这一家换了密钥或改了模型表、会话切了模型，
                    # 都会走到这。**模型不动**——会话的模型自带方案，「设为默认」、改别的
                    # 方案的配置都不再改写已有会话的模型（原实现按「当前方案」强切，
                    # 那是全局只有一家的时代的逻辑）
                    _plan = self._launch_plan()
                    _fp_now = _plan["fp"] if _plan is not None else _live_config_fp()
                    if not _fp_now:
                        _fp_now = None          # 读不到：整段跳过，不落盘
                    if _fp_now and self._env_fp is None:
                        log.info("配置指纹首次落定（升级/启动期未记录），重启进程自证配置")
                        self._env_fp = _fp_now
                        self.sync_meta()
                        with self._start_lock:   # kill+revive 原子对
                            self.kill_proc(quiet=True)
                            if not self.revive_if_dead(fresh=True):
                                return False, "会话进程已退出（API 配置已重新加载，请重发）"
                    elif _fp_now and _fp_now != self._env_fp:
                        log.info("会话配置已变（%s），重启进程换新配置",
                                 (_plan or {}).get("why") or "方案或代理状态变了")
                        # 唯一还要动模型的情况：会话用的方案已被删除 → 回落默认方案
                        self._reconcile_vendor()
                        with self._start_lock:   # kill+revive 原子对
                            self.kill_proc(quiet=True)
                            if not self.revive_if_dead(fresh=True):
                                return False, "会话进程已退出（API 配置已更新，请重发）"
                        # scheme = 会话此刻实际在跑的方案名（会话卡徽章用）
                        _now_name = self._launch["name"] if self._launch else None
                        if _now_name and _now_name != self.scheme:
                            self.scheme = _now_name
                            self.sync_meta()
                        # 「重试代理没了、这个会话暂时直连」的提示由 start() 统一发（它比的是
                        # 上一次与这一次各走哪条路）：这里不必再发一遍
                except Exception:
                    pass
        if not self._proc or not self.alive:
            return False, "会话进程已退出"
        # v3.4.54：CAS+stdin 写+回合起跑整体入 _busy_lock——此前检查与置位
        # 之间仍可换线程（两条 NDJSON 交叠写管道）。busy_since 随置位（被拒
        # 的并发 send 不再重置在飞回合的前端计时基准）。贴图 base64 读盘
        # 可能慢，正是要的串行化语义（per-session 锁，跨会话零影响）。
        # 注：泵 _run 曾持本锁重入此处（v3.4.54R 泵改造移除该路径——防
        # AB-BA 死锁）；RLock 保守保留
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
            # v3.5.286（高级模型复查 v3.5.285 缺口）：切模型后的首条消息
            # 前置口径声明——随用户消息进 stdin=jsonl=模型上下文，新模型
            # 第一次被唤起就看到（盖掉 resume 历史里旧模型时代的
            # analyze_image 调用惯性）。一次性，发完即清。
            # v4.1.0-a590（审计 P2-5 副产）：斜杠命令**不消耗**这条声明——加了
            # 前缀就再也不以 "/" 开头，CLI 侧不再当命令识别（/compact 失效）。
            # 声明留给下一条真人消息。
            # a591：判据抽成 _should_inject_switch_note（纯函数），测试按行为
            # 验证而不是对源码做字符串 grep（后者重构即碎、行为改烂照样绿）。
            if _should_inject_switch_note(text, getattr(self, "_model_switch_note", None)):
                full_text = ("[系统说明：本会话已切换模型。识图口径：%s]\n\n"
                             % self._model_switch_note) + full_text
                self._model_switch_note = None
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
        # ---- 锁外写 stdin（a238 P2-2 第5轮A3）----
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
            # v2.34.2（R1）：机器续发的消息（_is_machine_note：Agent Teams 的团队通知）
            # 不定标题、不画用户气泡（团队通知不是用户说的）。前缀带方括号加句式，
            # 用户正常聊天不会这么开头
            _machine = _is_machine_note(text)
            # a144R（对抗审 P0 修正）：机器续发指令——先发 machine_turn 标记
            # 再 _turn_start，v4feed 据此把即将开始的回合并回上一组头
            # （用户铁律「闸不得拆分回合」）。标记先于 turn_started 到达 feed
            if _machine:
                self.emit({"kind": "machine_turn"})
            # v3.0：stdin 写成功即回合起跑（turn_started 先于 user_echo/renew，
            # 信封 turn 字段从本回合第一条事件起生效）
            self._turn_start()
            # 2026-12-04：文档监视的回合同一个边界（回合以用户的消息为界）。机器
            # 续发的消息（boundary=False）不是用户边界，不清——Agent Teams 的
            # 团队通知就是这样一条：它触发的回合仍在用户上一条消息的回合里
            if boundary:
                self._doc_watch_boundary()
                # 用户开口了，叫停解除：压着的团队通知放回收件箱，这一回合结束时补投
                self._team_resume()
            # 首条消息定标题（微信式：会话标题=首句）
            if not self.title and text and not _machine:
                self.title = re_title(text)
                self.sync_meta()
            # v2.27.23：超窗续命的 [系统] 历史注入不推原文——几十万 token 刷满
            # 消息流（用户定调"后台化"）。改推 renew 分割线事件，前端一行带过。
            if _machine:
                pass
            elif (text or "").lstrip().startswith("[系统] 上一会话上下文已超当前模型窗口"):
                rounds = sum(1 for _ln in text.splitlines()
                             if _ln.startswith(("用户：", "助手：")))
                self.emit({"kind": "renew",
                           "text": "上下文超窗，已自动重开会话（%d 轮历史已后台迁移）" % rounds})
            else:
                self.emit({"kind": "user_echo", "text": text or "",
                           "images": list(image_paths or []), "files": list(file_paths or []),
                           "cmd": cmd or ""})   # v4：overlay 对账锚（前端 store reconcile）
        return True, None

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
        # v2.25：去掉 stdin 空写探活——0 字节写对部分 CLI 会被当作 EOF/空行
        # 事件（审计 §三.10），且探活结果无人消费，紧随的 kill 已覆盖停机语义
        self.kill_proc()
        self.emit({"kind": "interrupted", "text": "已中断回复"})
        _trace_append(self.sid, "interrupted", "已中断回复")   # v3.4.87：痕迹持久化（重启后回放可见）
        self._turn_end(err=True)

    # ---- durable 输入账本（#10/#14，v3.1）----
    def queue_admit(self, text, image_paths=None, file_paths=None, eid=None,
                    machine=False, key=None):
        """busy 期输入入队（服务端真源）。事件流同步 input_admitted，前端
        队列 UI 与本地状态由事件驱动——连接在别的设备也能看到同一条队列。
        eid：客户端预生成 id（POST 与 SSE 事件赛跑的防双画锚点），合法即
        采用；缺省/非法由服务端发号。
        machine / key：机器消息（Agent Teams 的团队通知）——同一个账本、同一个
        泵，但不发 input_admitted、不进给前端的队列视图（用户没排过它，见
        _inbox_user_view）。要「同 key 合并」用 queue_machine。"""
        import uuid as _uuid
        if not (isinstance(eid, str) and 6 <= len(eid) <= 32
                and all(c in "0123456789abcdefghijklmnopqrstuvwxyz"
                        for c in eid.lower())):
            eid = _uuid.uuid4().hex[:12]
        with self._inbox_lock:         # 纯叶锁：只改内存，emit/sync_meta 在锁外。
            # v3.4.54R：gen 读取随 append 同临界——锁外构造时 bump 插中间
            # 会让条目挂旧代成永不泵发的僵尸
            entry = {"id": eid,
                     "text": text or "",
                     "images": [str(p) for p in (image_paths or [])],
                     "files": [str(p) for p in (file_paths or [])],
                     "gen": self._gen, "ts": int(time.time() * 1000)}
            if machine:
                entry["machine"] = True
                entry["key"] = key or "machine"
            self._inbox.append(entry)
        if not machine:    # 机器条目不进队列界面：不发 admitted
            self.emit({"kind": "input_admitted", "id": entry["id"],
                       "text": (text or "")[:200], "gen": self._gen,
                       "att": len(entry["images"]) + len(entry["files"]),
                       "queue": self._inbox_user_view()})   # v4：全量快照（A 区队列投影驱动）
        self.sync_meta()
        return entry["id"]

    def queue_machine(self, text, key="team"):
        """机器消息入队（Agent Teams：负责人正忙时成员的完成与汇报）。与用户输入
        共用账本与泵——回合终结由同一个泵发出；发送时不画气泡、不算用户边界
        （entry.machine，见 send_message 的 boundary）。账本里已有同 key 的条目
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

    def _inbox_user_view(self):
        """给前端的队列视图：只列用户输入。机器条目（团队通知）与用户输入共用
        账本和泵，但用户没排过它——不进队列界面，也不参与拖动排序。"""
        with self._inbox_lock:
            return [dict(e) for e in self._inbox if not e.get("machine")]

    def queue_list(self):
        return self._inbox_user_view()

    def _inbox_snapshot(self):
        """to_meta 用的队列快照（v3.4.54：to_meta 在 _meta_lock 下嵌套取
        _inbox_lock——锁序 _meta_lock > _inbox_lock 单向，合法短临界）。
        v3.4.54R：快照与 gen 合一单临界——两段锁间穿插 bump 会落盘
        {gen: N+1, inbox: [旧代条目]}，重启恢复出永不泵发的僵尸条目。
        全量（含机器条目）：落盘用，机器条目重启后也要在。"""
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

    # v3.5.109（designer F3）：泵延迟可注入——测试覆写实例属性即可秒级驱动
    # 泵链路，根治「sleep 1.6s 等 800ms 泵」的时序 flaky 类（test_ledger 实锤）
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
        # v3.5.106：提队首也是顺序变更，落 meta（锁外——既有锁序 meta→inbox，
        # 锁内反取会构成 inbox→meta 的 AB-BA 死锁风险）；已在队首不动不落
        # v3.5.108（轻审低3）：_closed 守卫——不复活刚删会话
        if moved and not self._closed:
            self.sync_meta()
        return found

    def queue_order(self, ids):
        """拖拽排序：按 ids 重排账本（v3.5.109 自 routes 内联下沉——designer
        F2，归位 session 层、解锁测试直连；路由只剩薄调用）。重复 id 首现
        生效（v3.5.108）；未列出的条目按原相对序追加尾部不丢；落账后
        sync_meta（v3.5.106，_closed 守卫随行）。返回落账后的权威 id 序
        ——前端按它重建本地缓存，写响应即对账（designer 方案 D，收窄
        「order 在途被回合终结对账弹回旧序」的视觉窗口）。"""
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
        """#14 分支世代：/rewind 后调用。旧代排队输入全部作废（事件显式通
        知，前端队列同步清空），世代号自增——此后入队条目都挂新代。"""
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
        """回合终结自动泵（#10）：800ms 延迟给 result 收尾/用户中断留窗
        口，再把当前世代队首真发（复用 send_message 全套守卫）。
        v3.4.54R（全审回炉）：_run **不再持 _busy_lock 包 send**——泵线程
        持 B 进 send 热更段取 _start_lock，与 kill_proc（持 S 取 B）构成
        AB-BA 死锁（reviewer 实证复现）。双泵互斥改由 pop 的 _inbox_lock
        原子争夺天然闭合：拿到条目者发、拿不到者让位；busy 竞争由
        send_message 自身的 CAS（_busy_lock）裁决，被拒即回插，消息保命。
        v3.4.76R：_arm 统一挂 timer（_inbox_lock 内 CAS——复核问题三的
        None→t 窗口双链不合并竞态收口）。"""
        def _arm(delay):
            # CAS 挂 timer：已有挂起 timer 即让位（不叠链）；已删会话不挂（R1）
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
                    # v3.4.76（用户实锤「排队消息永不发送」）：busy 期不再静默
                    # 放弃——泵到点恰逢下一回合已起（CLI 自发续跑/新消息竞速）
                    # 是常态，旧实现一次错过即滞留。3s 周期重试至 busy 翻
                    # false；inbox 无当前代条目则不挂（空转消散——复核问题二）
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
                if not _mach:
                    self.emit({"kind": "input_promoted", "id": e.get("id"),
                               "queue": self._inbox_user_view()})
                ok, _err = self.send_message(e.get("text") or "",
                                             e.get("images"), e.get("files"),
                                             boundary=not _mach)
                if self._closed:
                    # R1：pop 后 close 竞速——条目随删作废，不 revive/不挂链/
                    # 不回写账本（复核 RES：已删会话的 sync_meta 是复活写点）
                    return
                if not ok and self.session_id:
                    # v3.4.76R（复核问题一·用户实锤路径）：「立即发送」走
                    # interrupt→kill→进程死，send_message 必拒发（"会话进程
                    # 已退出"）——旧失败路径回插后无重试=永滞。先 revive（有
                    # session_id 可续上下文）再试一次；revive 持 _start_lock
                    # 与本线程无外层锁，安全
                    try:
                        if self.revive_if_dead():
                            ok, _err = self.send_message(
                                e.get("text") or "", e.get("images"),
                                e.get("files"), boundary=not _mach)
                    except Exception:
                        pass
                if not ok:
                    # 失败回插队首 + 重发 admitted 事件——前端把条目加回
                    # 队列 UI（可见可删）；不 emit input_discarded（原「作废」
                    # 语义曾在竞态下吞消息）。世代校验：泵发送期间恰逢 /rewind
                    # 换代，旧代条目按换代作废语义显式 discard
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
                        # v3.4.76R2（R2 分类闸）：仅瞬态失败挂 3s 重试——
                        # 超窗类持久拒发（_err 含「窗口」）不挂（每 3s 事件/
                        # 落盘/UI 闪烁无限循环+GC 杀拉锯战），静默等用户
                        # /rewind、/compact 或下回合终结再试；连续失败 ≥5 次
                        # 也停挂（未知持久错兜底），成功发送即清零
                        self._pumpFailN += 1
                        _errS = str(_err or "")
                        if ('窗口' not in _errS) and self._pumpFailN < 5:
                            _arm(self._PUMP_RETRY)
                if ok:
                    self._pumpFailN = 0
                if not self._closed:   # 复核 RES：已删会话不回写账本
                    self.sync_meta()
            except Exception:
                pass

        _arm(self._PUMP_DELAY)

    # ---- 子代理镜像事件（#12，v3.1）----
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
        """v4.0.3：agentId → 派发 tid（停止通知缺 tool-use-id 时的反查）。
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
        # 418（全诊案4 附带）：嵌套 system 帧（owned_by_subagent/parent_task_id，
        # 实测 local_bash 形态）不做镜像——给嵌套工具行发 subagent_result 镜像
        # =投影污染（aid 空壳）
        if o.get("owned_by_subagent") or o.get("parent_task_id")                 or o.get("parent_tool_use_id") or o.get("agent_id"):
            return
        tid = str(o.get("tool_use_id") or "")
        _aid_raw = str(o.get("task_id") or "")
        if not tid:
            # v4.0.3/v4.0.4（用户实锤「已停止的子代理胶囊还显示运行中」）：
            # 停止子代理的 task-notification **没有 tool-use-id**，只有
            # <task-id>（=agentId）。v4.0.3 的修法是 agentId→tid 反查，但
            # 反查有天然空洞：续派链里 agentId 对应多个 tid（最早/最新），
            # 且 task-id 未必是 agentId（实测有短 id 反例）。**正解是让
            # agentId 作为一等身份直达投影层**（v4feed 按 childTopic 归并），
            # 反查只作兜底：反查命中就用 tid，否则 tid 留空、让 aid 承载。
            if sub != "task_notification":
                return
            if not _aid_raw:
                return
            tid = self._aid_to_tid(_aid_raw)
        if sub == "task_started":
            # v3.5.322（复审#1）：只镜像**真子代理**（subagent_type 非空，与
            # 1183 行 _bg_tasks 登记同判据）——CLI 对 run_in_background 的
            # Bash 也发 task_started（v3.4.43 实锤），镜像进投影后前端 F5/
            # 切回按 proj 真源补种会把后台命令混进子代理目录/胶囊（live 路
            # 径 _shBg 早有此过滤，投影路径补齐同口径）
            if not str(o.get("subagent_type") or "").strip():
                # 2026-12-01（用户需求：后台任务可视化）：subagent_type 空 +
                # is_backgrounded = 后台 Bash。不进子代理镜像（上面那条铁律不变），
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
                return
            if getattr(self, "_sub_tids", None) is None:
                self._sub_tids = set()   # 旧实例/测试构造缺属性时惰性补
            self._sub_tids.add(tid)
            # 冷查询（提交3翻转）：镜像事件附 aid（readmodel 缓存投影的
            # tidMap 归一）——前端收到即更新 tidMap，live 帧归一零延迟；
            # 缓存未含该 tid（ACK/meta 未 flush 窗口）返回空串，2s Sync 收敛
            _aid = self._rm_aid(tid)
            self.emit({"kind": "subagent_started", "tid": tid,
                       "agent_type": o.get("subagent_type") or "Task",
                       "desc": str(o.get("description") or "")[:200],
                       "bg": bool(o.get("is_backgrounded")),
                       "task_id": str(o.get("task_id") or ""),
                       "aid": _aid})
            # v3.5.123：后台子代理登记（回合保活——在飞时不许结束大回合）
            # v3.5.124（全审P6）：只登记**真子代理**（subagent_type 非空）——
            # CLI 对 run_in_background 的 Bash 也发 is_backgrounded=true
            # （v3.4.43 实锤），fire-and-forget shell 不该锁大回合至硬顶
            if o.get("is_backgrounded") and str(o.get("subagent_type") or "").strip():
                # v4.0.4：登记项同时存 aid/task_id——notify 缺 tid 时按 aid
                # 双键 pop（否则登记项永久残留 → _bg_hold_release 的「集空但
                # hold 未放」永不触发 → 大回合 hold 挂到 60 分钟强催）。
                self._bg_tasks[tid] = {"t0": time.time(),
                                       "desc": str(o.get("description") or "")[:80],
                                       "aid": _aid,
                                       "task_id": str(o.get("task_id") or "")}
                self._bg_monitor_ensure()
        elif sub == "task_notification":
            # v4.0.6（复审实锤·三选一失效）：真实转写 133 条通知**全部带
            # <task-id>**，所以「有 task_id 就算子代理」恒真 = 后台 Bash 的
            # 通知照样放行，v4feed 会把 Bash 工具行改写成「✅ Background
            # command … completed」，真实输出被覆盖。
            # 正确判据是**身份**不是有无 task_id：
            #   ① 本进程见过它的 task_started 且登记为真子代理（_sub_tids）
            #   ② tid 在 readmodel 的 tidMap 里（跨进程重启仍有效）
            #   ③ 通知自带 subagent_type
            # task_id 单独出现**不再**作为放行依据（它就是 Bash 也有的）。
            #
            # 2026-12-01（后台任务可视化）：后台 Bash 的结束通知先在这里摘登记。
            # 它不该走下面的子代理收口（_known_sub 判据保持原样），只是让胶囊
            # 知道「N 个后台命令」少了一个、并把命令行状态说清楚。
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
            # v4.0.3（用户实锤「已停止的子代理胶囊还显示运行中」）：停止
            # 子代理的 notification <status>=stopped（cancelled 同族）——
            # 原 ok 判据只认 completed/success，stopped 被判成「不正常结束」
            # 但**仍走 ok=False**，语义上会被当失败。这里显式区分三态：
            # 正常完成 / 被停（用户主动，非错误） / 失败。
            _st_l = st.strip().lower()
            _stopped = _st_l in ("stopped", "cancelled", "canceled",
                                 "interrupted", "killed")
            _t_final = tid or ""
            if _t_final and getattr(self, "_sub_tids", None):
                self._sub_tids.discard(_t_final)
            # v4.0.4：注销保活——精确 tid 优先，缺 tid（停止通知）按 aid 兜底。
            # v4.0.6（复审实锤）：只 pop 一条会让续派链留下另一条 →
            # `_bg_hold_release` 的「集空」永假 → hold 挂到 60min 强催。
            # 故：精确 tid 命中就只删它；否则**删掉该 aid 的全部登记项**
            # （同一 agentId 的续派链在通知到达时已整体结束）。
            if not (tid and self._bg_tasks.pop(tid, None) is not None) \
                    and _aid_raw:
                for _k, _v in list(self._bg_tasks.items()):
                    if ((_v or {}).get("aid") == _aid_raw
                            or (_v or {}).get("task_id") == _aid_raw):
                        self._bg_tasks.pop(_k, None)
            self.emit({"kind": "subagent_result", "tid": _t_final,
                       "ok": (_st_l in ("", "completed", "success")),
                       # v4.0.3：新字段——被停≠失败（目录/行卡按它画
                       # 「已停止」而非红叉）。旧消费者忽略未知键不受伤。
                       "stopped": _stopped,
                       "brief": str(o.get("summary") or "")[:200],
                       "tokens": usage.get("total_tokens") or 0,
                       "tool_n": usage.get("tool_uses") or 0,
                       "task_id": _aid_raw,
                       "aid": _aid_raw or self._rm_aid(tid)})

    # ---- 事件层 ----

    # ---- v3.5.123 后台子代理保活（回合在飞守卫）----
    # v3.5.183（用户定调「前端提示全去，对内对 CLI 探活，30/45/60 加大力度催」）：
    # 三档探活检查点——探活=CLI 进程存活+子代理转写落盘活跃度（mtime 增长）
    # 双信号；结论只在 30min 起进工作区审计卡（前端 banner 退役），60min 加大
    # 力度。永不清表不合成收尾（活着的只催不杀，硬顶已退役）
    _BG_PROBE30 = 1800       # 30min：首探——探活结论入工作区
    _BG_PROBE45 = 2700       # 45min：再探——停滞则建议介入
    _BG_PROBE60 = 3600       # 60min：强催——红牌+探活详情，强烈建议催促
    _BG_IDLE_RELEASE = 120   # hold 中且集合已空且进程闲置 >120s：合成收尾（防唤醒回合缺席）

    def _bg_alive_probe(self):
        """对内探活（v3.5.183）：CLI 进程存活 + 子代理转写落盘活跃度。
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
        """只读：后台子代理是否在飞（机器人等待判定用）。"""
        return bool(self._bg_tasks)

    def _bg_monitor_ensure(self):
        # v3.5.124（全审P1）：监视线程**常驻不退**——旧「自退+下次登记拉起」
        # 被 _bg_mon_started 一次性闩锁击穿（线程自退后 ensure 永远早退，第二
        # 个含后台任务的回合起三层兜底全部缺席=僵尸任务可锁死大回合）。
        # daemon 空转 30s 一跳成本可忽略，常驻换确定性
        if self._bg_mon_started:
            return
        self._bg_mon_started = True

        def _loop():
            while True:
                time.sleep(30)
                # v3.5.125（复核R1）：已删会话（close 后 _sessions 已摘除）不再
                # 有新 bg 登记——monitor 自退防线程+session 对象永久泄漏
                if getattr(self, "_closed", False):
                    return
                try:
                    now = time.time()
                    # v3.5.154（用户定调「不接受切走再切回解锁，必须自行处
                    # 理孤儿」）：跨进程残留 hold 对账挂进常驻巡检——进程起
                    # 30s 后自动补发收尾，不依赖用户切会话触发
                    try:
                        self.stale_hold_repair()
                    except Exception:
                        pass
                    for tid, info in list(self._bg_tasks.items()):
                        dur = now - info.get("t0", now)
                        # v3.5.183：30/45/60 三档对内探活，力度递进；永不清
                        # 表不合成收尾（僵尸由 CLI 死亡的 turn_error 路径与
                        # stale_hold_repair 兜，活着的只催不杀）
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
                    if self._held and not self._bg_tasks:
                        # 集空但 hold 未放（notification 到了而唤醒回合缺席）
                        idle = now - (self.last_active / 1000.0
                                      if self.last_active else now)
                        if idle > self._BG_IDLE_RELEASE:
                            self._bg_hold_release("bg_idle")
                except Exception:
                    pass
        threading.Thread(target=_loop, daemon=True).start()

    def _bg_hold_release(self, reason):
        """hold 强制/合成收尾：busy 落 + turn_end（泵队列）。
        CAS 进 _busy_lock（与 send busy 拒发同锁）；已在收尾竞态中则让位。"""
        with self._busy_lock:
            if not self._held:
                return
            self._held = False
            self.busy = False
        self._turn_end()

    def bg_in_flight_clear(self):
        """进程死亡/kill 路径的保活状态清理（子代理同进程必死，幂等）。"""
        held = self._held
        self._bg_tasks = {}
        self._held = False
        # 2026-12-01（对抗审 P1）：后台命令清单也必须清。它的唯一正常出表
        # 点是收到 task_notification，而中断（_interrupt_async → kill_proc）、
        # 切模型重启、闲置 15 分钟回收、CLI 进程崩溃这四条路径**都不会**再
        # 等到 notification——进程/子进程已经死了，通知永远不会来。不在这里
        # 一并清掉，胶囊就会永久显示「N 个后台命令 · 已运行 1h」并把「就绪」
        # 一直压住，正好与用户「我得知道有几个后台在跑」的诉求相反（谎报在跑）。
        self._bg_shells = {}
        self._bg_tool_desc = {}
        self._cur_tools = {}      # Agent Teams：「在跑的工具」随进程一起清（同上四条路径）
        if held:
            # v3.5.158（轻审 R1 对偶）：kill 路径也同步清 meta.held（否则
            # 重启后 repair 注入一条冗余 turn_complete——前端幂等消化无害，
            # 但盘面该干净就干净）
            try:
                self.sync_meta()
            except Exception:
                pass

    def stale_hold_repair(self):
        """v3.5.154（用户实锤「孤儿 SendMessage 导致大回合结束不了」）：跨进程
        残留 hold 对账修复。机理：上一进程在后台任务（如续派 reviewer）在飞时
        emit 过 turn_hold 并把 held 标记落 meta（to_meta "held":true），随后
        进程死亡（任务与回传全丢）；重启后新进程内存全空（busy/_held/_turn_id
        均 falsy=后端真相是无回合在跑），事件 store 纯内存也拿不到旧 turn_hold
        ——前端以 resume 重连拿空重放，永远等不到 turn_complete → hold 永久
        挂死（胶囊计时/排队提示/孤儿 SendMessage 转交线全不消失），后端
        _BG_IDLE_RELEASE 也救不了（新进程 _held=false，monitor 判定不触发）。
        切回会话/重连订阅时对账：后端无回合在跑 且 meta 里上一进程遗留
        held=true → 补发一条真实 turn_complete（落 store，seq 正常递增）并清
        meta 标记，前端收尾链（含 peer 转交线核实）自然走完。幂等：修复后
        meta.held=false，不再触发。持久真源在 meta 不在内存事件流（store 纯
        内存，跨进程无证据——v3.5.154 轻审问题1 实证）。"""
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
        """跨会话回传检测（v2.27.4）：CLI 收到 peer 消息只写转写 jsonl，
        不往 stdout 流吐 user 事件（实测事件缓冲里 495 条 system 全是
        thinking_tokens，零 peer 信号）——前端永远看不到回传。这里在回合
        有输出（assistant/result 事件）时增量扫转写尾部，新出现的 peer
        行（origin.kind=peer）先于该事件下发 kind:'peer'，前端渲染📥气泡。
        首次调用只建立偏移基线（跳过历史），之后每次只读新增字节。"""
        try:
            if not self.session_id:
                return
            # v2.27.20：reader 线程与回传兜底轮询线程都会进来——锁住防偏移
            # 竞争重复 emit（两线程同时读同一段增量，peer 气泡画两份）。
            # v2.3.2 审计 P7：换代重置（_tr_sid 比对+三字段清空）也挪进锁内——
            # 原在锁外，线程 B 清空 _tr_off 后，锁内读到一半的线程 A 用
            # f.tell() 把 None 覆写回旧文件偏移，旧偏移对着新文件用（错位/漏行）
            with self._tr_lock:
                # v2.27.20：session_id 变了（超窗续命换代 / resume 分叉）——缓存
                # 的转写路径还指着旧文件，新文件的 peer 行永远扫不到（换代后
                # 回传"凭空消失"的第二个根因）。归属不符即作废重找、重立基线。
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
                    # v2.27.20：转写文件被清理（外部清缓存等）——清缓存下轮
                    # 重找，别每 5s 抛一次被吞的异常空转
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
                # a79：hand-back 检查必须前置——注入文本不含 "Another Claude
                # session…" 标记，放在下方 :1488 过滤之后永不可达（a72 误放
                # 位置实测残留：摘要恒元数据）。emit 专用事件供 v4 feed 回填
                # 子代理行卡摘要（notification 元数据非真结论）
                if isinstance(t, str) and "[Subagent hand-back]" in t:
                    # F1 修复（a116）：①`"tid": tid` 引用未定义变量——tid 在本
                    # 函数任何路径都无赋值，NameError 被函数尾 except 吞掉且
                    # _tr_off 已推进 → hand-back 事件永不 emit + 同 chunk 后续
                    # peer 行一并丢。feed 侧 _reduce_peer 已有 childTopic/aid
                    # 三级兜底，删掉该字段即可。②aid 正则与真实形态
                    # `from=\"xxx\"` 不符（旧口径 `from "x"` 命中 0/1173），
                    # 与 v4feed.HB_AID_RE 同源。
                    from .v4feed import HB_AID_RE as _HB_RE
                    _aid_m = _HB_RE.search(t)
                    self.emit({"kind": "peer", "name": "subagent-handback",
                               "text": t[:12000],
                               "aid": _aid_m.group(1) if _aid_m else ""})
                    continue
                # v2.3.2 两形态（用户实锤「模型收到了前台没显示」）：
                # 独立行=空闲期到达，origin.kind=peer、正文以标记开头（原逻辑）；
                # 内嵌行=busy 期到达被 CLI 排队，回合结束注入进下一轮用户消息
                # （system-reminder 包装，origin 是 human）——此前检测不到，
                # 模型收到了但前端永远无气泡。走到这里的含标记 user/str 统一解析
                # （内嵌型须带 <cross-session-message 标签收窄，防用户手打误报）。
                if not isinstance(t, str) or \
                        "Another Claude session sent a message" not in t:
                    continue
                if (o.get("origin") or {}).get("kind") != "peer" and \
                        "<cross-session-message" not in t:
                    continue
                # v2.3.2 审计 1a 误报收窄：非 peer origin（内嵌型）还须 system-reminder
                # 壳在标记之前——CLI 排队注入的固定形态；用户手贴回传原文/贴原始
                # jsonl 排查问题时通常不带这层壳，不再弹假回传气泡
                if "[Subagent hand-back]" in t:
                    continue   # a79：已在上方前置分支 emit（防御性保留，理论不达）
                _mp = t.find("Another Claude session sent a message")
                if (o.get("origin") or {}).get("kind") != "peer" and _mp > 0:
                    if t.find("<system-reminder") < 0 or \
                            t.find("<system-reminder") > _mp:
                        continue
                nm = re.search(r'from-name="([^"]*)"', t)
                body = re.search(r"<cross-session-message[^>]*>(.*)</cross-session-message>",
                                 t, re.S)
                # v2.27.5：peer 消息会触发自动回合，但没走 harness send()——
                # busy 从未被置起，活动指示条不亮（用户实锤）。这里补置，
                # result 事件照常回落；前端 5s 轮询据此亮指示条+计时。
                # v2.27.19：只在进程活着时置——死会话（回传兜底轮询扫到的）
                # 没有 result 来回落，置了会永远挂「回复中」
                if self.alive:
                    with self._busy_lock:      # v3.4.54：置位同步入锁
                        self.busy = True
                        self.busy_since = int(time.time() * 1000)
                    self._turn_start()
                self.emit({"kind": "peer",
                           "name": nm.group(1) if nm else "其他会话",
                           "text": ((body.group(1) if body else t).strip())[:8000]})
        except Exception:
            log.exception("_check_peer_lines 失败（hand-back/peer 行可能丢失）")

    def _relay_vision_reply(self, o):
        """v2.3.2：识图会话回传代播——它的 assistant 事件流里出现 SendMessage
        tool_use 时，把结论（input.message）直接广播给所有主会话（emit kind='peer'
        附 to=收件人 peer 名）。主会话 busy 时 CLI 运行时注入不留 jsonl 痕迹，
        这是唯一可靠的观测点。前端按转交线收件人名匹配渲染，错发无污染。"""
        try:
            blocks = (o.get("message") or {}).get("content") or []
            if not isinstance(blocks, list):
                return
            for b in blocks:
                if not (isinstance(b, dict) and b.get("type") == "tool_use"
                        and b.get("name") == "SendMessage"):
                    continue
                inp = b.get("input") or {}
                to = str(inp.get("to") or "")
                msg = str(inp.get("message") or "").strip()
                if not msg:
                    continue
                name = getattr(self, "name", None) or "识图会话"
                with _sessions_lock:
                    targets = [s for s in _sessions.values()
                               if not getattr(s, "is_vision", False)]
                for s in targets:
                    s.emit({"kind": "peer", "name": name, "to": to,
                            "text": msg[:8000]})
        except Exception:
            pass

    def _track_ctx_usage(self, o):
        """随 CLI 事件流维护 ctx_used_live（此刻上下文有多大）。

        · 主链 assistant 行：取这次请求 usage 的输入侧。子代理镜像行不算（判据与
          v4feed._is_sub_mirror 同款）。
        · 自动压缩开始（system/status compacting）：压缩前的读数作废，清零——从
          压缩到下一次请求之间，读数宁可没有也不能是压缩前的旧值。

        2026-12-06 用户实锤「容量卡 1.0M/1M（96%）假满」：读数只认单次请求口径。
        result 帧的 usage 是整个回合各次请求的累加（v4feed._settle_result_usage
        记着本机 CLI 的字段说明原文与实测数字），原先读不了转写时的兜底、会话卡
        的便宜读数两处都读它——有工具调用的回合一结束，读数就是真值的两倍上下。"""
        typ = o.get("type")
        if typ == "system":
            if o.get("subtype") == "status" and o.get("status") == "compacting":
                self.ctx_used_live = 0
            return
        if o.get("parent_tool_use_id") or o.get("isSidechain") or o.get("isMeta"):
            return
        m = o.get("message")
        from .v4feed import usage_input_side
        v = usage_input_side(m.get("usage") if isinstance(m, dict) else None)
        if v > 0:
            self.ctx_used_live = v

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
                # v2.3.0：thinking_tokens 进度心跳不转发——CLI 思考期间逐条推
                # 「已思考约 N tokens」（每秒 1~3 条），前端零消费（活动指示条
                # 计时是前端自算），但每条都要 SSE 推送+前端 parse+分派再丢弃，
                # 且刷爆 4000 条事件缓冲把有价值的重放事件挤出去（实测单会话
                # 缓冲 495 条全是它）。思考内容（thinking 块）/回复文本（text
                # 块）走完全不同的事件，不受影响。
                if typ == "system" and o.get("subtype") == "thinking_tokens":
                    continue
                if typ == "system" and o.get("session_id") and o.get("subtype") == "init":
                    if o.get("session_id") != self.session_id:
                        self.session_id = o.get("session_id")
                        self.sync_meta()
                    # v2.35（P0-1 根因修复）：CLI 自发回合（后台任务完成通知、
                    # 协作回传续跑等）不经 send()，busy 从未被置起——事件流里
                    # 模型在干活、会话列表却报空闲，前端 5s 自愈轮询据此把运行
                    # 态徽章摘掉（用户实锤「AI 还在执行运行状态没了」），排队泵
                    # 还会提前把队列消息打进正在跑的回合。stream-json 实测
                    # （stdin 保持打开）：每回合起跑都发一条 system/init，首个
                    # init 是进程待机（不能置，否则空转进程永远挂「回复中」），
                    # 第 2 个起即新回合——此刻补置 busy，回合终结的 result 照常
                    # 回落。revive/热更重启的「新进程首 init」不置：该路径随后
                    # 必有 send() 占位，不靠这里。
                    self._init_n = getattr(self, "_init_n", 0) + 1
                    if self._init_n > 1 and self.alive and not self.busy:
                        with self._busy_lock:  # v3.4.54：置位同步入锁
                            self.busy = True
                            self.busy_since = int(time.time() * 1000)
                        self._turn_start()
                # 此刻上下文有多大：随流记（主链 assistant 行 / 压缩事件）。自身失败
                # 不影响后面的处理
                if typ == "assistant" or typ == "system":
                    try:
                        self._track_ctx_usage(o)
                    except Exception:
                        pass
                # v2.35（P0-1 兜底）：主链 assistant 事件到达而 busy 仍 False =
                # 一条我们没观察到起点的回合正在跑（init 丢失/旧版 CLI 无续
                # init）——同样补置。子代理事件（带 parent_tool_use_id）不算：
                # 后台子代理跑活时主会话本就空闲、可以收新消息。
                if typ == "assistant" and not o.get("parent_tool_use_id") \
                        and self.alive and not self.busy:
                    with self._busy_lock:      # v3.4.54：置位同步入锁
                        self.busy = True
                        self.busy_since = int(time.time() * 1000)
                    self._turn_start()
                if typ == "result":
                    # v3.5.124（全审P3）：hold 期 busy 维持 True——busy=False 会让
                    # ■中断闸（interrupt 要求 busy）失效、send CAS 放行（HikLink
                    # 排队分支变死代码+边界清零抹 defer 账本）、队列泵提前放行。
                    # busy 保持=手动退场/排队语义/审计 defer 在 hold 窗口全部成立
                    _hold_now = bool(self._bg_tasks)
                    if not _hold_now:
                        with self._busy_lock:      # v3.4.54：回落同步入锁（sync_meta 锁外）
                            self.busy = False
                    self.last_result = o
                    # 2026-12-04（用户令「AI 生成的文档必须在侧边栏打开」）：回合兜底
                    # ——最终回复里给出的路径、后台任务在回合内落盘的产物。中间 result
                    # 帧（hold 期）也走：多开一次无害，同一版不会重复开
                    try:
                        self._doc_watch_result(o)
                    except Exception:
                        _doc_watch_note("回合结束")
                    # v2.2.1：回合结束落一次盘——last_active 平时只更新内存，
                    # 重启工具后 meta 停在旧时刻会话排序/时间倒退（回合粒度
                    # 写盘，频次可接受；每行写则太频）
                    try:
                        self.sync_meta()
                    except Exception:
                        pass
                if typ == "user":
                    # 2026-12-04（用户令「AI 生成的文档必须在侧边栏打开」）：工具返回
                    # 是文档落盘的第一时机。只记录不打断：自动打开失败不许影响会话
                    try:
                        self._doc_watch_tool_result(o)
                    except Exception:
                        _doc_watch_note("工具返回")
                    # Agent Teams：工具返回到达 → 这条调用不再算在跑（面板读数）
                    try:
                        self._tool_track_result(o)
                    except Exception:
                        pass
                if typ == "assistant":
                    # v2.27.21：记录 CLI 实报模型名——引导词热更/窗口判定
                    # 的第一依据（settings 名会与实跑名错位，见 _eff_model）。
                    # 只记录不打断：若与注入词的三态分类不一致，下一次 send
                    # 前的 bridge_fp 热更自然发现指纹变化并换词重启
                    _om = o.get("message")
                    if not isinstance(_om, dict):
                        _om = {}   # a667：legacy 形态 message 为字符串时防崩
                    lm = _om.get("model")
                    if lm and lm != self.live_model:
                        self.live_model = lm
                        self.sync_meta()
                    # v2.3.2 第三形态（用户实锤「识图跑完回传没显示」）：目标
                    # 会话 busy 时，CLI 把回传以运行时通知直接注入其当前回合，
                    # **jsonl 零痕迹**——主会话侧扫盘永远无解。改在识图会话侧
                    # 截获：它发出的 SendMessage tool_use（input.to/message 现成）
                    # → 向全部非 vision 会话广播 kind='peer'（带 to 字段），前端
                    # 按转交线上的收件人名对号入座渲染，无污染。
                    if getattr(self, "is_vision", False):
                        self._relay_vision_reply(o)
                    # 2026-12-04：文档监视——记下这次调用的起点与输入里的候选路径
                    try:
                        self._doc_watch_tool_use(o)
                    except Exception:
                        _doc_watch_note("工具调用")
                    # Agent Teams：记下这次工具调用（面板上「当前在干什么」）
                    try:
                        self._tool_track(o)
                    except Exception:
                        pass
                if typ in ("assistant", "result"):
                    self._check_peer_lines()   # 回合有输出 → 先补发新到的 peer 回传
                # v3.1（#12）：Task 生命周期系统事件 → 干净镜像事件（reducer/新面板用）
                if typ == "system" and o.get("subtype") in ("task_started",
                                                            "task_notification"):
                    try:
                        self._emit_task_mirror(o)
                    except Exception:
                        pass
                # v3.5.124（全审P4）：turn_hold 必须先于 result 帧到达前端——
                # 后发则前端首 hold 守卫（hold 未立时 result 落 busy）永不命中
                if typ == "result" and _hold_now:
                    # v3.5.125（复核R2）：分流与 busy 维持统一用 _hold_now
                    # 单次快照（1426 读）——旧再读 _bg_tasks 与 monitor 硬顶
                    # pop 有微秒 TOCTOU（busy 卡 True 变体）
                    self._held = True
                    with self._busy_lock:
                        self.busy = True   # P3 同临界：busy 维持 True
                    self.emit({"kind": "turn_hold", "n": len(self._bg_tasks)})
                    # v3.5.154：held 标记随 meta 落盘（进程死亡后重启的新进程
                    # 据此识别未收尾的 turn_hold——stale_hold_repair 持久真源）
                    try:
                        self.sync_meta()
                    except Exception:
                        pass
                self.emit({"kind": "event", "data": o})
                # v3.5.123（用户口径「子代理在飞不许结束大回合」）：仍有后台
                # 子代理在飞 → hold：busy 保持，回合不收（defer 到真终点
                # ——bg 集空后的唤醒回合 result 才真收尾）
                if typ == "result" and not _hold_now:
                    # turn_complete：真收尾标记（前端据此清 turn_hold 旗——
                    # hold 期所有中间 result 帧前端都不落 busy，等这一帧才落）
                    # v3.5.125（复核R2）：与 hold 分支同用 _hold_now 单次快照
                    # ——缝隙闭合（monitor 硬顶 pop 卡进两读之间不再可能）
                    self.emit({"kind": "turn_complete"})
                    with self._busy_lock:
                        self._held = False   # v3.5.124（全审P2）：真收尾清 hold——防 120s 后幽灵二次 settle/turn_end
                    # v3.5.154：held 标记随 meta 清除（与 turn_hold 落盘对偶）
                    try:
                        self.sync_meta()
                    except Exception:
                        pass
                    self._turn_end()
        except Exception:
            pass
        finally:
            was_busy = self.busy    # 进程死时回合是否仍在进行（下方日志与收尾用）
            # a63（用户实测「claude 进程 3 秒猝死，死因无据可查」）：进程死亡
            # 取证——exit code + stderr 尾部随 exit 落日志。stderr 由独立线程
            # 持续排空入环形缓冲（防 PIPE 满憋死），此处快照最后 2KB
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
                self.alive = False
                with self._busy_lock:      # v3.4.54：置位同步入锁
                    self.busy = False
                self.bg_in_flight_clear()   # v3.5.123：进程死=子代理全灭，保活状态同步清
            # 自然死亡不走 kill_proc——启动覆盖文件在这条路径也要清（否则 revive 覆写
            # 引用后旧文件泄漏，见方法注释）
            self._launch_files_cleanup()
            # v2.20：计划内重启（会话内切模型）吞掉 exit——只吞一次，
            # 防止标志位残留吞掉真正的意外退出
            if getattr(self, "_suppress_exit", False):
                self._suppress_exit = False
            else:
                # 回合进行中进程死掉（崩溃/被杀）——回合要收尾。was_busy 在 busy 复位前取：
                # kill_proc 会先把 busy 清掉，正常 result 后的进程退出不算「回合中断」。
                # v3.4.54R（全审回炉）：收尾只认当代 reader——kill 时进程已
                # 死透（_suppress_exit 未设）且旧 reader 排空跨越 revive+新
                # 回合的窄窗里，旧 reader 会拿新回合的 was_busy 误发 turn_error；
                # exit 行保持原位（GC 裸杀仍有提示）
                if was_busy and proc is self._proc:
                    self._turn_end(err=True)
                self.emit({"kind": "exit", "text": "会话进程已结束（发送消息将自动恢复）"})
                _trace_append(self.sid, "exit",
                              "会话进程已结束（发送消息将自动恢复）")   # v3.4.87：同上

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
                # a63（补全）：取证环形缓冲写入（良性过滤之前，全量留痕）
                try:
                    self._stderr_tail.append(txt)
                except Exception:
                    pass
                # v2.13：CLI stderr 良性日志过滤——unrecognized_model 是 CLI
                # 对非内置名（Lanz-*）的提醒，模型实际回退默认照常跑（实测 rc=0
                # 输出正常）；原样 emit 成 raw 事件会在界面显示红字，用户实测
                # 误以为是模型失效。真失效走 API 400（result 事件已有独立提示）。
                if "unrecognized_model" in txt or "claude-code:" in txt and "warning" in txt.lower():
                    continue
                self.emit({"kind": "raw", "text": txt})
        except Exception:
            pass

    # ---- 交互式提问（v2.17）----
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

        v3.4.61：req_id 为空 = 前端快照语义——返回当前待答问题的完整
        快照（含 questions 题面）。冷开/transcript 重建路 seq 已跳过 ask
        帧（不重放），前端靠此拉回面板。MCP 侧恒传 req_id，行为不变。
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

    # ---- v3.0 回合边界 ----
    # turn 的显式化：此前回合边界靠 data.type=='result' 隐式判定（前端
    # _hgTurnEnd / 后端 busy 旗各自补），是「事件不完整导致的补丁」典型。
    # 现在起跑（send 占位/CLI 自发回合/peer 续跑）与收尾（result/中断/退出）
    # 都发 turn_* 事件；信封 turn 字段随行。前端本期忽略（未知类型静默跳过），
    # reducer 已消费。
    def _turn_start(self):
        if self._turn_id:
            return
        self._turn_id = new_turn_id()
        self.emit({"kind": "turn_started"})

    def _turn_end(self, err=False):
        # 注：_interrupt_async 在 reader 线程之外调；_run 泵事务持锁重入
        # _turn_end 的路径已随 v3.4.54R 泵改造移除（防 AB-BA 死锁），RLock
        # 保守保留——勿依赖重入语义新增持锁调用
        had = bool(self._turn_id)
        if had:
            self.emit({"kind": "turn_error" if err else "turn_complete",
                       "text": "回合异常收尾" if err else ""})
            self._turn_id = None
        # Agent Teams：回合终结，「在跑的工具」整表清空——返回永远不来的调用（进程被
        # 杀/工具被拒）不许在面板上一直挂着。有没有 turn_id 都清：CLI 退出这类
        # 没有回合编号的收尾路径同样意味着在飞的调用不会再回来了
        try:
            self._cur_tools = {}
        except Exception:
            pass
        # v3.5.158（轻审 R1 对偶）：全部收尾路径同步清 meta.held——原仅 1534
        # 真收尾分支清，CLI 死亡(turn_error+exit)/idle 释放/kill quiet 清
        # _held 却留 meta.held=true → 下次 transcript/stream 注入一条冗余
        # turn_complete（前端幂等消化，无害但脏）。had 才写：无回合纯查询
        # 不动盘面
        if had:
            try:
                self.sync_meta()
            except Exception:
                pass
        # v3.1（#10）：回合终结 → 自动泵排队输入（延迟 800ms，见 _queue_pump）
        # v3.4.76（用户实锤「排队消息永不发送」）：泵调用移出 _turn_id 早退
        # ——turn_id 单槽在回合交错（A result 迟到清掉 B 的 id / B 终结时
        # 已为 None）时真正该泵的那次早退，泵永不触发。幂等：timer 单例+
        # 空 inbox+busy 检查三重守卫，重复调用无害
        try:
            self._queue_pump()
        except Exception:
            pass

    def emit(self, item):
        """事件唯一出口：截断→锁内盖章→落 store→广播（对照 ZCode「先落
        eventStore 再广播 eventSinks」）。seq 分配在 store 锁内——修 v2.x
        reader/HTTP/peer 轮询并发 emit 的同号乱序竞态。
        v4 归一重构：落账后喂投影 feed（v4hub 唯一挂接点，persist-
        before-publish——前端 v4 管线只消费投影）。"""
        item = self.log.emit(item, turn=self._turn_id)
        try:
            from . import v4hub
            v4hub.v4_ingest_main(self, item)
        except Exception:
            pass                                  # 投影失败不伤旧链路
        return item

    def get_events_after(self, after_seq=0, limit=500):
        return self.log.events_after(after_seq, limit=limit)


# ---- 文档监视的接线点（2026-12-04 用户令：AI 生成的文档必须在侧边栏打开）----
# 接线点自己不该抛；真抛了不能一声不吭——自动打开失败本身不打断会话，但监视内部
# 若有持续性的异常，功能就静默失效、无迹可查。每个接线点在一个时间窗内报前几次
# （带栈），窗口过了重新计。计数是进程级的（worker 里所有会话共用一份）：只按次数
# 封顶的话，头一个会话就能把额度用光，之后任何会话的同类异常都永远静默——那正是
# 这里要防的「静默失效」（2026-12-04 对抗审计）。
_DOC_WATCH_ERR_WINDOW = 3600.0        # 时间窗（秒）
_DOC_WATCH_ERR_MAX = 3                # 一个时间窗内每个接线点最多报几次
_doc_watch_errs = {}                  # 接线点 → [窗口起点（单调时钟）, 已报次数]
_doc_watch_now = time.monotonic       # 单独一个名字：用例只换它，不去动全局的 time


def _doc_watch_note(where):
    now = _doc_watch_now()
    slot = _doc_watch_errs.setdefault(where, [now, 0])
    if now - slot[0] >= _DOC_WATCH_ERR_WINDOW:
        slot[0], slot[1] = now, 0
    slot[1] += 1
    if slot[1] <= _DOC_WATCH_ERR_MAX:
        log.warning("文档监视处理%s时出错（本时间窗第 %d 次，一个窗口内最多报 %d 次）",
                    where, slot[1], _DOC_WATCH_ERR_MAX, exc_info=True)


# ---- from claude_harness.py:2842 (_session_ctx_used) ----


def _ctx_window_hwm(s):
    """本会话见过的**最大**网关实报窗口（进程内 hwm，切方案不清）。

    v4.1.0-a590（审计 P2-4）：判坏数据要用「这个会话真实能达到的最大窗口」——
    大窗会话切到小窗方案后，last_result 兜底的 450K 不该被当前 256K 判成
    坏数据（那是真的装得下过的量）。而 a255 的 1.3M 累计口径若来自 1M 模型，
    仍会大于 hwm 被正确归零。取不到返回 0。"""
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

    用户令（2026-12-06，多方案并存）：窗口是每个模型自己的属性，不是「当前方案」的。
    多个会话各用各家、各家各模型，全局 settings.json 里的窗口键只代表默认方案——
    账本（圆环分母、容量拦截、切换预检）必须按会话自己的模型算。
    没有方案（从没建过方案、直接手填 settings.json 的机器）返回 0，调用方走原来的链。"""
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
    但不能因此把 s 参数省掉（v4.1.0-a590 审计 P1）——没有窗口键的旧格式方案 /
    删过键的配置，若不回落实报就会一律按 256K 兜底，把「小窗切大窗」
    误判成超窗。"""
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
    # v4.1.0-a590：无显式窗口键时，用网关实报兜底（比盲猜 256K 准）。实报只在
    # **同一方案内**可信；跨方案时调用方仍会以这里的返回为准——但方案切换
    # 必改 BASE_URL/TOKEN，指纹热更会重启进程并刷新 last_result，短暂
    # 沿用旧实报的风险远小于「大窗被误判 256K 直接拒发」。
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

    a591：抽出纯函数——P1（/rescue 裁剪重发的 skip_capacity）此前零覆盖，
    若要测它只能 grep 源码，那是签名比对不是行为测试。
    """
    return bool(eff_model and session_id and not skip_capacity)


def _capacity_verdict(used, lwin, text, is_remote_bot, renew_ok):
    """本条消息的容量处置：'pass' / 'renew' / 'block:<文案>'。

    从 send_message 抽出（a591）：原逻辑散在 20 行 if 里，且 P0 续命与
    P1 skip_capacity 两条最要害的路径一条测试都没有。抽成纯函数后测试
    直接喂值验行为，不需要起进程。

    次序（v4.1.0-a590 审计 P0）：超窗时**远程机器人先续命**，续命成功即放行；
    续命失败/非机器人会话才落容量拦截（v4.1.0-a590 P1 的 skip_capacity 在调用方
    短路，不进本函数）。/compact 永远放行——它是超窗唯一出口。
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
    """这条消息是不是机器续发的（不画用户气泡、不定标题、发 machine_turn）。
    现在只有一种：Agent Teams 的团队通知（负责人不在 team_wait 里时，成员的完成与
    汇报从收件箱泵进来）。用户手打同样前缀的消息也会命中——前缀带方括号加句式，
    正常聊天不会这么开头。
    旧会话转写里的审计续发行（「[审计] 本回合检测到:」开头）不再产生；回放时不出
    user 行的判定在 transcript（只读兼容）。"""
    t = (text or "").lstrip()
    return t.startswith(TEAM_NOTE_PREFIX)


def _should_inject_switch_note(text, note):
    """本条消息是否该被加上「已切换模型」前缀。

    a591：从 send_message 内联条件抽出来——斜杠命令必须以 "/" 原样到达 CLI，
    加了前缀它就不再被当命令识别（/compact 等全废）。抽成纯函数是为了让
    测试按**行为**覆盖，而不是 grep 源码字符串。
    note 为空 → 不加（没有待注入的声明）。
    """
    if not note:
        return False
    return not (text or "").lstrip().startswith("/")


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


def _scheme_capacity_block(s, used, cur_win, text=""):
    """跨方案发送的**唯一**拦截依据：已用上下文放不进当前窗口才拦。

    v4.1.0-a590（用户拍板）：智谱与某些网关的模型映射不兼容是事实，但"能不能继续"
    的物理判据只有容量——旧规则按方案名硬拒导致"小窗切大窗也被拦"。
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


def _vision_note_for(model):
    """模型切换时注入的识图口径声明（进 jsonl 上下文的唯一通道）。

    v4.1.0-a590：与 routes.py::harness_set_model 共用同一套文案口径——两处若各写
    一份，迟早漂移（一处改了另一处忘改，模型收到的口径与工具列表不符）。
    计算失败返回空串（不阻断发送）。"""
    try:
        from .vision import _model_vision_mode_dual
        _mm = _model_vision_mode_dual(model, model)
    except Exception:
        return ""
    if _mm == "inline":
        return ("多模态直读：看图一律用 Read 工具直读图片路径；当前工具列表"
                "中没有 analyze_image 类识图工具，历史里出现过的此类调用属于"
                "旧模型时代，禁止模仿")
    return ("MCP 识图通道：看图必须调用 mcp__vision__analyze_image（传图片"
            "路径/链接）；对话历史里出现过的 Read 直读图片记录属于旧多模态"
            "模型时代——你无法通过 Read 获得图片内容（只会拿到无意义的二进制/"
            "编码文本），禁止模仿，看图一律走识图工具")


def _reconcile_model_with_live(s):
    """会话用的方案已经不在了（被用户删了）→ 回落到默认方案的默认模型。

    用户令（2026-12-06，多方案并存）：会话的模型自带方案。「设为默认」、改别的方案的
    配置都不再改写已有会话的模型——原实现按「当前方案的模型表」强切，那是全局只有
    一家的时代的逻辑。现在只有一种情况必须动模型：它所属的方案没了，那个端点再也
    找不到，带着旧模型名发给别家必是 400 model not found。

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
    取值顺序：jsonl 尾部倒扫最新非零 usage（跳过子代理行；撞压缩边界
    归零——/compact 后旧值全部过期）→ 读不到转写时用实时链记下的最近一次
    主链请求输入侧兜底（_live_ctx_used）。last_result 只贡献窗口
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
                    used = v
                    found = True
                    break
        except OSError:
            pass
    # a255（用户实锤「1.3M/500.0K 假 100%」）：兜底读数超窗即坏数据，归零（前端
    # 显示「首轮回复后统计」，下轮 jsonl 校准自愈），不再把 1.3M 画在 500K 分母上。
    # 2026-12-06 起兜底值不再取 result 帧的 usage（整回合各次请求的累加，见
    # _track_ctx_usage），这一步只留作防线：单次请求的真实用量物理不可能超窗。
    # v4.1.0-a590：跨方案后 used 可能**合法地**超过当前方案窗口（大窗会话切小窗）
    # ——那是必须被容量判定拦下的真实值，绝不能当坏数据归零（归零=放行
    # → 打进小窗网关 400）。故：
    #   · jsonl 真值（found）：一律保留，超窗就是超窗，交给
    #     _scheme_capacity_block 拦；
    #   · last_result 兜底（!found）：超窗判坏归零（a255 原意，留作防线）。
    # v4.1.0-a590（审计 P2-4）：判坏阈值改用**历史最大实报窗口 hwm**（每次 result
    # 到达时更新、切方案不清）——「1M 会话切 256K 后 last_result 兜底 450K」
    # 不该被当前 256K 误杀；而 a255 的 1.3M 仍大于 1M 被归零。hwm 只在进程
    # 内存（进程重启后 last_result 也没了，used 只能来自 jsonl 或 0，安全）。
    if not found:
        try:
            _hwm = max(_ctx_window_hwm(s), _ctx_reported_window(s) or 0,
                       live_ctx_window(s) or 0)
            if _hwm and used > _hwm:
                used = 0
        except Exception:
            pass
    # v4.1.0-a590：把取值来源带给调用方（/ctx 据此让前端区分「合法超窗」与
    # 「累计口径坏数据」）。jsonl=权威真值；lastResult=兜底值
    s._ctx_used_source = "jsonl" if found else ("lastResult" if used else "none")
    return used, window, compacted

# ---- from claude_harness.py:2901 (_CTX_WINDOW_1M) ----


# 网关模型上下文窗口（tokens）：模型名带 [1M] 后缀 = 1M 窗口变体，
# 其余默认 256K（实测报错原文 maximum context length 262144）。
# 1M 是 Claude Code 自己认的十进制 1000000（= model_table.WINDOW_1M；它对窗口有硬上限，
# 见那里的 CLI_WINDOW_MAX）——tests/test_scheme_capacity.py 钉着两处一致
_CTX_WINDOW_1M = 1000000

# ---- from claude_harness.py:2906 (_CTX_WINDOW_DEFAULT) ----
_CTX_WINDOW_DEFAULT = 262144

# ---- from claude_harness.py:2907 (_session_ctx_window) ----


def _session_ctx_window(s):
    """窗口判定优先级链。**用户设置优先**（用户实锤：切过 API 后模型名/
    网关实报仍带 1M，而 CLI 实际按 settings 的 500K 压缩——显示必须与
    实际压缩线一致，否则 50% 的环已经是压缩线了）。取值顺序，第一个可用生效：
      1. 用户设置：settings.json 的 CLAUDE_CODE_MAX_CONTEXT_TOKENS /
         CLAUDE_CODE_AUTO_COMPACT_WINDOW —— CLI 就按它压，显示必须对齐
      2. 网关实报：last_result.modelUsage[].contextWindow（未配置时用）
      3. 模型名 [1M] 后缀（v2.27.22 语义保留）
      4. 兜底 262144
    a264（用户定调）：config 按模型映射与容量卡选择器一并退役——窗口不该
    让用户选，只走自动链。

    多方案并存（用户令 2026-12-06）：最前面加一档「会话当前模型的窗口」——多个会话
    各用各家各模型，下面第 1 档读的全局 settings.json 只代表默认方案。"""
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
