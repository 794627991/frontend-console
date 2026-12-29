# -*- coding: utf-8 -*-
"""Agent Teams 的 HTTP 面（/api/harness/team/*）：工具的后端、面板数据、团队开关。

三类调用方：
- 会话里的 MCP server（ask_mcp.py 转来的 team_* 工具调用）：POST /call、POST /poll
- 任务管理面板（前端定时轮询）：GET /overview
- 输入卡上的团队开关：POST /mode

身份怎么认：请求带 sid——它写在会话的 MCP 配置文件里（askmcp._ask_mcp_cfg_path，
由后端生成，会话改不了），MCP server 进程的环境变量 HARNESS_SID 就是它。这里按
内存里的会话对象认出「它是负责人还是哪个成员」，service 再核对它与板上的登记
对不对得上。所以只在内存的会话表里找，不从档案重建：发请求的 MCP server 是某个
活会话的子进程，那个会话的对象一定在内存里；找不到的 sid 不认。

通信（成员 → 负责人）有三条路，按负责人此刻在干什么选：
- 负责人正挂在 team_wait 里（POST /poll）：什么都不投递，poll 每 0.4 秒读一次板，
  自己会看到；
- 负责人在忙（回合在跑，但没在等）：通知并进它的收件箱（session.queue_machine，
  同类合并），回合结束由泵发出；
- 负责人空闲：直接发一条机器消息（TEAM_NOTE_PREFIX 前缀：不画气泡、不算用户边界）。

用户点过「停止」的负责人（session._team_halt）不会被叫醒：通知压在会话里，不复活、
不投递，等用户再开口后补投——否则「停止」按了还会被成员的完成拉起来。

前两条路的交界不丢事件的依据：poll 返回前先撤「正在等」的标记、再读最后一次板。
标记还在的时候成员写入不投递——那一刻 poll 的最后一次读一定发生在这次写入之后。

编队与岗位（岗位表在 team/roster.py，用户在界面上配）：开团队时全编队就位（用户拍板
「开团队时自动拉起全编队」）。团队开关默认开，所以「开团队」落在三个时刻：用户手动开
开关、负责人动用团队干活（建任务 / 拉成员 / 指派）、用户 @ 岗位。前两个补齐缺的岗位，
后一个只补被点名的。点名必应：任务指派给岗位名、team_spawn 点名岗位，岗位没有成员
就先按编队建一个。

用户 @ 岗位（POST /direct）：负责人输入框里行首写「@岗位 正文」，工具直接投给成员，不经
负责人的模型转达（规则只有 roster.parse_direct 一份）。这件事不叫醒负责人：负责人空闲时不发、
在忙时不入账、在 team_wait 里也不推给它——那是用户跟那个成员说的，不是对负责人说的；负责人
会话流里画一行、板上有这笔账，它主动看板时读得到。成员对用户的答复仍走上面三条路让负责人
知道（用户拍板「要知情」），回显的文字另落在负责人会话流里。

岗位自动接（_auto_dispatch）：编队里触发方式是「自动接」的岗位，在板上出现标了它原型
的待处理任务（依赖齐、没人持有）时自己接走。每次改板之后看一眼，不加轮询器；范围只
限用户在编队里授权的岗位，其余任务照旧就绪也不开始（用户拍板「任务板是账本不是调度器」）。

这个模块不进 team/ 子包：它要碰 HarnessSession，子包顶层不 import session。
"""
import logging
import threading
import time
import uuid

from flask import Blueprint, jsonify, request

from .bridges import TEAM_NOTE_PREFIX
from .consts import _sessions, _sessions_lock
from .lifecycle import _get_or_create
from .session import HarnessSession, _profile_for_conn
from .team import graph as _G
from .team import marks as _MARKS
from .team import mcp as _M
from .team import roster as _R
from .team import service as _SVC
from .team import store as _STORE
from .team import types as _T
from .team.archetypes import ARCHETYPES, clean_archetype

log = logging.getLogger(__name__)

team_bp = Blueprint("harness_team", __name__, url_prefix="/api/harness/team")

MAX_ACTIVE_MEMBERS = 6      # 同时在干活的成员上限（每个成员是一个 CLI 进程加它的 MCP 子进程）
MAX_LIVE_MEMBERS = 12       # 活着的成员进程上限：超过就先回收闲置的（上下文保留，续聊时复活）
POLL_SLEEP = 0.4            # poll 两次读板之间睡多少秒
POLL_MAX_WAIT = 4.0         # 单次 poll 最多挂多久——必须短于后端请求看门狗的转储线
BACKGROUND_MAX = 2000       # 岗位就位时带给它的负责人会话背景（原文摘录）的总字数上限
DIRECT_TEXT_MAX = 20000     # 用户 @ 成员的一条消息的长度上限（附件路径行不计）
REPLY_ECHO_MAX = 4000       # 成员答复回显到负责人会话流的字数上限（完整过程在成员的页签里）
TELL_LEAD_DIRECT = True     # 成员对用户的答复要不要走三条路让负责人知道（用户拍板「要知情」）；
                            # 用户的直达不走这三条路，不受它管

_wait_lock = threading.Lock()
_waiting = {}       # root_sid -> 此刻挂着几个 team_wait（成员写入时不投递，见模块说明）
_delivered = {}     # root_sid -> 已经交到负责人手里的流水水位（team_wait 第一次不带 since_seq 时从这里起）
_win_cache = {}     # sid -> (时间, 窗口)：面板两秒一轮，窗口不必每次现算
_muster_lock = threading.Lock()      # 就位串行做：同一岗位被两个请求同时建，靠它不撞
_dispatch_lock = threading.Lock()    # 自动接也串行：两个触发点同时看上同一个任务，后到的会拿旧 revision 撞出一条假的「没接成」
_muster_noted = {}   # root_sid -> 已经为「没就位成」记过事件的岗位 id（同一个岗位不刷屏）
# 负责人动了这些工具，就算团队开工了：编队里缺的岗位补上
_MUSTER_TOOLS = ("team_task_create", "team_spawn")

_now = time.time    # 取当前时间。测试替换这一个名字来拨时钟——不动进程级的 time.time


# ---- 身份与运行态 ----

def _peek(sid):
    """内存里的会话对象；不在就 None。"""
    with _sessions_lock:
        return _sessions.get(sid)


def _meta_of(sid):
    from .meta import _meta, _meta_load, _meta_lock
    with _meta_lock:
        _meta_load()
        m = _meta.get(sid)
        return dict(m) if isinstance(m, dict) else {}


def _known_session(sid):
    """这个 sid 是不是一个真的会话：在内存里，或者在档案里。不认调用者的入口
    （面板的 overview）只放行真的会话——请求里的串不往下传当板名用：板名会进
    文件路径，拿它去读一块「不存在的板」就会碰到别人的文件。"""
    return _peek(sid) is not None or bool(_meta_of(sid))


def _lead_team_on(root):
    """负责人的团队开关。对象不在内存（闲置回收 / worker 重启过）就看档案。"""
    s = _peek(root)
    if s is not None:
        return bool(getattr(s, "team", True))
    return bool(_meta_of(root).get("team", True))


def _resolve(sid):
    """把请求里的 sid 认成调用者。返回 (会话对象, 板的 root_sid, caller, 错误)；
    认不出时前三个是 None，错误是 (错误码, 给人看的话)。caller 的形状见
    service._authorize。"""
    sid = str(sid or "").strip()
    if not sid:
        return None, None, None, ("TEAM_CALLER_UNKNOWN", "认不出调用者（没有会话标识）")
    s = _peek(sid)
    if s is None or getattr(s, "_closed", False):
        return None, None, None, ("TEAM_CALLER_UNKNOWN", "认不出调用者（会话不在运行）")
    root = getattr(s, "team_root", None)
    if root:
        name = getattr(s, "team_name", None) or ""
        if not name:
            return None, None, None, ("TEAM_MEMBER_NOT_FOUND", "这个会话没有登记为团队成员")
        if not _lead_team_on(root):
            return None, None, None, ("TEAM_DISABLED", "团队已关闭（负责人关掉了团队模式）")
        return s, root, {"sid": sid, "lead": False, "name": name}, None
    if not getattr(s, "team", True):
        return None, None, None, ("TEAM_DISABLED", "这个会话没有开启团队")
    return s, sid, {"sid": sid, "lead": True}, None


def _err(code, msg, data=None, status=200):
    return jsonify(dict({"ok": False, "code": code, "err": msg}, **({"data": data} if data else {}))), status


def _run_state(s):
    """面板上一个会话的运行态。s 为 None（不在内存）= 没在跑。读数都拷一份——
    调用方在请求线程，会话的 reader 线程在改那些结构。"""
    if s is None:
        return {"alive": False, "busy": False, "busy_since": None, "tool": None,
                "bg_shells": [], "ctx_used": 0, "ctx_window": 0, "model": None,
                "direct": False, "direct_text": ""}
    try:
        shells = [dict(x) for x in list(dict(getattr(s, "_bg_shells", {})).values())[:20]]
    except Exception:
        shells = []
    used = 0
    try:
        from .session import _live_ctx_used
        used = int(_live_ctx_used(s) or 0)
    except Exception:
        used = 0
    win = _window_of(s)
    return {"alive": bool(s.alive), "busy": bool(s.busy),
            "busy_since": (s.busy_since if s.busy else None),
            "tool": s.tool_now(), "bg_shells": shells,
            "ctx_used": used if 0 < used <= win else 0, "ctx_window": win,
            "model": s.live_model or s.model or None,
            # 这一轮是用户 @ 出来的（用户直接下的指示不在任务板上，卡片标题另有来处）
            "direct": bool(getattr(s, "team_direct_turn", False)),
            "direct_text": str(getattr(s, "team_direct_text", "") or "")}


def _window_of(s):
    """会话窗口（成员卡的用量条用）。面板两秒一轮，算一次缓存 10 秒。"""
    now = _now()
    hit = _win_cache.get(s.sid)
    if hit and now - hit[0] < 10:
        return hit[1]
    win = 0
    try:
        from .session import _session_ctx_window
        win = int(_session_ctx_window(s) or 0)
    except Exception:
        win = 0
    if len(_win_cache) > 256:
        _win_cache.clear()
    _win_cache[s.sid] = (now, win)
    return win


def _is_busy(sid):
    s = _peek(sid)
    return bool(s) and bool(s.busy)


def _bg_busy(s):
    """会话上有没有后台任务在飞（子代理/后台命令）；替身缺这个方法的按无。"""
    try:
        return bool(s.bg_busy())
    except Exception:
        return False


def _reclaim_idle(members):
    """拉新成员之前：活着的成员进程到上限了，就先回收闲置最久的几个（只杀进程，
    上下文与登记都保留，续聊时自动复活）。返回回收掉的名字。后台子代理/后台命令
    还在跑的成员不算闲置：kill 会把它们一起杀掉（用户令「子代理后台执行时，主会话
    不能被杀导致子代理无法正常返回」）。"""
    idle = []
    for m in members:
        s = _peek(m["sid"])
        if s is not None and s.alive and not s.busy and not _bg_busy(s):
            idle.append((getattr(s, "last_active", 0), m["name"], s))
    idle.sort(key=lambda x: x[0])
    out = []
    live = 0
    for m in members:
        x = _peek(m["sid"])
        if x is not None and x.alive:
            live += 1
    while live >= MAX_LIVE_MEMBERS and idle:
        _, name, s = idle.pop(0)
        try:
            with s._start_lock:
                # 锁内复检：选入 idle 后、kill 前读线程可能刚登记后台子代理
                if _bg_busy(s) or s.busy:
                    continue
                s.kill_proc(quiet=True)
            live -= 1
            out.append(name)
        except Exception:
            pass
    return out


# ---- 负责人怎么知道成员动了 ----

def _wake_lead(root, text):
    """成员动了（完成任务 / 汇报）之后叫负责人。返回 sent / queued / waiting /
    gone。见模块说明的三条路。"""
    s = _peek(root)
    if s is None or getattr(s, "_closed", False):
        return "gone"
    if not getattr(s, "team", True):
        return "gone"
    # 用户叫停过（「停止」按钮）：不复活、不投递。通知并进会话压着的那一段，等用户再开口
    # 后补投。水位照旧推进——它记的是「这些动态交给会话了」，与负责人在忙那条路一样。
    # 排在「正在等」前面：停止的那一下 team_wait 的标记还没撤（要等 poll 自己返回），
    # 而那个回合已经被杀了——交给 poll 等于丢掉
    if getattr(s, "_team_halt", False):
        s.queue_machine(text)
        return "queued"
    with _wait_lock:
        waiting = bool(_waiting.get(root))
    if waiting:
        return "waiting"
    if s.busy:
        s.queue_machine(text)
        return "queued"
    if not s.alive and not s.revive_if_dead():
        return "gone"
    ok, _ = s.send_message(TEAM_NOTE_PREFIX + text, boundary=False)
    if not ok:
        s.queue_machine(text)
        return "queued"
    return "sent"


def _mark_delivered(root):
    """这些动态已经交到负责人手里（通知发出或入队了）：team_wait 下一次从这里起。"""
    try:
        _delivered[root] = _STORE.load(root)["seq"]
    except Exception:
        pass


def _change_text(who, action, r):
    """成员改了任务 → 给负责人的一句通知。"""
    tid = r.get("id") or ""
    subj = r.get("subject") or ""
    if action == "create":
        return "%s 新建了任务 %s：%s" % (who, tid, subj)
    if action == "claim":
        return "%s 认领了任务 %s：%s" % (who, tid, subj)
    if action == "complete":
        if r.get("archetype") == "reviewer":
            return "%s 对 %s 的审核结论：%s%s" % (
                who, "/".join(r.get("blocked_by") or []) or tid,
                (r.get("verdict") or "").upper() or "见任务",
                "" if r.get("verdict") else "（结论首行没写 PASS / FAIL）")
        return "%s 完成了任务 %s：%s" % (who, tid, (r.get("result") or "")[:300])
    if action == "release":
        return "%s 把任务 %s 放回了待认领：%s" % (who, tid, subj)
    if action == "reopen":
        return "%s 重新打开了任务 %s：%s" % (who, tid, subj)
    if action == "delete":
        return "%s 删除了任务 %s：%s" % (who, tid, subj)
    if action == "set_dependencies":
        return "%s 改了任务 %s 的依赖：%s" % (who, tid, subj)
    return "%s 改了任务 %s：%s" % (who, tid, subj)


def _relevant(events, task_ids):
    """team_wait 该叫醒负责人的流水：负责人自己的操作不算（它等的是成员）；用户 @ 成员也不算
    （用户拍板「我让审核审计代码，负责人也开始了审计！这是明显的错误」——那是用户跟那个成员
    说的，推给负责人就是让它以为这句话是对它说的）；给了 task_ids 就只留这些任务的，外加与
    任务无关的整队事件（成员来了走了、板坏过、岗位没接成任务、成员答复用户）。"""
    out = []
    for e in events:
        if e.get("actor") == _T.LEAD or e.get("kind") == "direct":
            continue
        if task_ids:
            if e.get("task"):
                if e["task"] not in task_ids:
                    continue
            elif e.get("kind") not in ("spawn", "member_removed", "corrupt",
                                       "dispatch_blocked", "reply"):
                continue
        out.append(e)
    return out


def _wait_view(root, events, task_ids):
    """事件里出现的任务 + 点名要的任务，现状各一份（带完整结论与汇报——负责人等的
    就是这个，不必再逐个 get）。"""
    board = _STORE.load(root)
    want = set(task_ids or [])
    for e in events:
        if e.get("task"):
            want.add(e["task"])
    views = [_G.task_view(t, board["tasks"]) for t in board["tasks"]
             if t["id"] in want and t["status"] != "deleted"]
    views.sort(key=_T.task_number)
    return views, _G.unreviewed_count(board["tasks"])


# ---- 编队与岗位 ----

def _roster():
    """当前编队（岗位列表）。没配过、读不出来、不合法都给默认编队——读路径不写盘。"""
    from .claude_default import _team_roster_raw
    return _R.roster_from(_team_roster_raw())


def _post_launch_now(scheme, want):
    """岗位配的方案与模型此刻解析成什么 → {"scheme", "model", "ok", "why"}。
    没配（跟负责人）时 ok 为 True、两项为空。"""
    if not scheme and not want:
        return {"scheme": "", "model": "", "ok": True, "why": ""}
    prof = _profile_for_conn(scheme) if scheme else None
    if prof is None:
        return {"scheme": scheme, "model": want, "ok": False,
                "why": "方案「%s」已经不存在" % scheme}
    from .model_table import catalog_entry, default_model
    mid = want or default_model(prof)
    ent = catalog_entry(prof, mid) if mid else None
    if ent is None:
        return {"scheme": scheme, "model": mid, "ok": False,
                "why": "模型「%s」不在方案「%s」的模型表里" % (mid, prof.get("name") or scheme)}
    return {"scheme": scheme, "model": ent["id"], "ok": True, "why": ""}


def _member_launch(s, arch, post_id=None, model=None):
    """成员该用哪个方案与模型 → (conn, model)。顺序：编队（点名的岗位，其次同原型第一个
    配了的岗位）→ 负责人给的 model（限负责人方案内）→ 跟负责人。
    编队里配了的排在负责人给的前面：工作目录和代码交给哪家由用户定（用户拍板
    「成员一律用负责人的方案」，防的是负责人的模型替用户挑服务商；编队是用户自己配的
    入口）。岗位配了却用不了的报 TEAM_POST_LAUNCH_INVALID，不回落到负责人——回落等于
    把活交给另一家，用户没同意。"""
    scheme, want, rule, post = _R.launch_choice(_roster(), arch, post_id)
    if rule:
        if model:
            raise _T.TeamError(
                "「%s」岗的方案与模型是用户在编队里定的，你不用也不能另给 model" % post["name"],
                "TEAM_INVALID_ARGUMENT", {"lead_scheme": scheme})
        got = _post_launch_now(scheme, want)
        if not got["ok"]:
            raise _T.TeamError(
                "编队里「%s」岗配的%s——请用户到「任务管理 → 编队」里改一下，或把它清空"
                "（清空 = 跟负责人）" % (post["name"], got["why"]),
                "TEAM_POST_LAUNCH_INVALID", {"post": post["name"]})
        return scheme, got["model"]
    if model:
        lead_prof = _profile_for_conn(s.conn)
        if lead_prof is None:
            raise _T.TeamError("读不到你当前用的方案，没法核对成员的模型——model / conn 先别给，"
                               "成员会跟你用同一个", "TEAM_INVALID_ARGUMENT")
        lead_name = str(lead_prof.get("name") or "")
        from .model_table import catalog_entry
        ent = catalog_entry(lead_prof, model)
        if ent is None:
            raise _T.TeamError(
                "模型「%s」不在你这个方案「%s」的模型表里——成员只能用负责人的方案里的模型"
                % (model, lead_name), "TEAM_INVALID_ARGUMENT", {"lead_scheme": lead_name})
        model = ent["id"]
    return s.conn, (model or s.model)


def _check_active(root):
    board = _STORE.load(root)
    active = [m["name"] for m in board["members"] if _is_busy(m["sid"])]
    if len(active) >= MAX_ACTIVE_MEMBERS:
        raise _T.TeamError(
            "已有 %d 个成员在干活，到了上限（%d）——等它们完成，或用 team_send 让现成的成员接着做"
            % (len(active), MAX_ACTIVE_MEMBERS), "TEAM_SPAWN_LIMIT", {"active": active})


def _start_member(s, root, caller, arch, name, conn, model, post=None):
    """登记一个成员并把它的会话起起来。任何一步失败都把前面的撤回。
    返回 (成员登记, 会话对象, 为了腾地方回收掉的闲置成员名)。"""
    posts = _roster()
    new_sid = uuid.uuid4().hex
    m = _SVC.add_member(root, caller, new_sid, arch, name,
                        post=post, reserved=_R.reserved_names(posts))
    try:
        ms = HarnessSession(new_sid, cwd=s.cwd, model=model, conn=conn,
                            permission=s.permission, think=s.think, title=m["name"],
                            team_root=root, team_name=m["name"], team_archetype=arch)
    except Exception as e:
        # 登记在先、建对象在后：对象没建出来，登记也得撤——留着的登记认得出、却没有
        # 会话可找（档案也没落），这个岗位从此 @ 不到、也建不了
        _SVC.remove_member(root, m["name"])
        raise _T.TeamError("成员会话没起来：%s" % e, "TEAM_SPAWN_FAILED")
    # 到这里才算真的要拉进程：活着的成员进程到上限了，先回收几个闲置的
    reclaimed = _reclaim_idle(list(_STORE.load(root)["members"]))
    try:
        from .claude_default import active_scheme_name
        ms.scheme = (conn or active_scheme_name()) or None
    except Exception:
        ms.scheme = s.scheme
    try:
        ms.start()
        ms.sync_meta()       # 落档案失败也算没起来：进程已起但档案里没有它，工具认不出这个成员
    except Exception as e:
        _SVC.remove_member(root, m["name"])
        try:
            ms.close()
        except Exception:
            pass
        raise _T.TeamError("成员会话没起来：%s" % e, "TEAM_SPAWN_FAILED")
    with _sessions_lock:
        _sessions[new_sid] = ms
    return m, ms, reclaimed


def _background_text(s):
    """岗位就位时带给它的背景：负责人会话最近的几条用户与负责人消息原文，从尾部摘到
    总字数上限为止。只摘原文、不调模型做摘要（摘要要多花一轮，还会走样）。
    系统性的前缀（[系统说明…] 这类）不是对话内容，跳过。读不到转写给空串。"""
    try:
        from .transcript import transcript_for
        rows = transcript_for(s) or []
    except Exception:
        return ""
    picked, used = [], 0
    for row in reversed(rows):
        role = row.get("role") if isinstance(row, dict) else None
        if role not in ("user", "assistant"):
            continue
        text = str(row.get("text") or "").strip()
        if not text or text.startswith(("[系统", "[团队] ")):
            continue
        text = text[:600]
        if used + len(text) > BACKGROUND_MAX and picked:
            break
        picked.append("%s：%s" % ("用户" if role == "user" else "负责人", text))
        used += len(text)
        if used >= BACKGROUND_MAX:
            break
    return "\n".join(reversed(picked))


def _standup_text(s, post, standby=True, background=None):
    """席位成员的就位说明：它是哪个岗位、岗位的常设交代、负责人的背景，以及现在该
    干什么。standby：还没有具体任务，让它回一句就待命。background：负责人会话的背景
    摘录（_background_text）；一轮补位里几个岗位共用同一份时由调用方摘好了传进来。"""
    title = ARCHETYPES[post["archetype"]]["title"]
    lines = ["【就位说明】你是本团队「%s」岗的成员（原型：%s），这个岗位由用户在编队里配置。"
             % (post["name"], title)]
    if post["brief"]:
        lines += ["", "岗位的常设交代（用户写给这个岗位的，每次都算数）：", post["brief"]]
    if background is None:
        background = _background_text(s)
    if background:
        lines += ["", "【背景】你看不到负责人和用户的对话。下面是负责人会话最近的几条消息原文，"
                      "供你了解当前在做什么（只摘了最近的一部分，需要更多就 team_task_list 看板、"
                      "或直接读代码）：", background]
    if standby:
        lines += ["", "【现在做什么】你暂时没有具体任务。回复一句「已就位」即可，不要调用工具、"
                      "不要开始任何工作。之后任务板上指派给你的任务会送到这里。"]
    return "\n".join(lines)


def _seat(root, s, caller, post, first_text, images=None, files=None):
    """让一个岗位就位，返回 (成员登记, 会话对象, 是不是新建的, 首条消息没发出去的原因)。
    板上已有它的席位成员就直接返回那个、不发首条消息（调用方按「不是新建的」自己走
    投递）——会话对象可能不在内存（闲置回收了），用的时候再复活。images / files：首条
    消息带的附件（用户 @ 一个还没就位的岗位时）。"""
    m = _SVC.member_on_post(_STORE.load(root), post["id"])
    if m is not None:
        return m, _peek(m["sid"]), False, None
    _check_active(root)
    conn, model = _member_launch(s, post["archetype"], post_id=post["id"])
    try:
        m, ms, _ = _start_member(s, root, caller, post["archetype"], post["name"],
                                 conn, model, post=post["id"])
    except _T.TeamError as e:
        if e.code != "TEAM_POST_TAKEN":
            raise
        m = _SVC.member_on_post(_STORE.load(root), post["id"])   # 另一个请求先建成了
        if m is None:
            raise
        return m, _peek(m["sid"]), False, None
    _muster_noted.get(root, set()).discard(post["id"])
    _SVC.note(root, "muster", "「%s」岗已就位" % post["name"], member=post["name"])
    first_err = None
    if first_text:
        ok, err = ms.send_message(first_text, images, files)
        if not ok:
            first_err = err
            log.warning("岗位「%s」已就位，但就位说明没发出去：%s", post["name"], err)
    return m, ms, True, first_err


def _muster_allowed(root, s):
    """后台补岗位时负责人会话还在不在、团队还开没开：中途被删或关了就停手。"""
    cur = _peek(root)
    return (cur is s and cur is not None and not getattr(cur, "_closed", False)
            and getattr(cur, "team", True))


def _muster(root, s, only=None):
    """让编队里的岗位就位，缺谁补谁。only 给了只管这几个岗位 id。一个岗位没就位成不
    影响别的：记一条系统事件，同一个岗位在编队再变之前只记一次。到了「在干活的成员」
    上限就停（那是全局的，后面的岗位也进不来）。返回这一轮新就位了几个。"""
    posts = _roster()
    if only is not None:
        posts = [p for p in posts if p["id"] in only]
    caller = {"sid": root, "lead": True}
    noted = _muster_noted.setdefault(root, set())
    done = 0
    # 背景要整份读负责人的转写才摘得出来：一轮里有几个岗位要就位也只读一次。先看这个
    # 岗位用不用补，再读——负责人每次动团队都会跑到这里，岗位都在的那一轮不该读
    background = None
    with _muster_lock:
        for post in posts:
            if not _muster_allowed(root, s):
                break
            try:
                if _SVC.member_on_post(_STORE.load(root), post["id"]) is not None:
                    continue
                if background is None:
                    background = _background_text(s)
                _m, _ms, created, _ = _seat(
                    root, s, caller, post, _standup_text(s, post, background=background))
            except _T.TeamError as e:
                if e.code == "TEAM_SPAWN_LIMIT":
                    if "_limit" not in noted:
                        _SVC.note(root, "muster_blocked",
                                  "编队没能全就位（在干活的成员到了上限）：%s" % e.message)
                        noted.add("_limit")
                    break
                if post["id"] not in noted:
                    _SVC.note(root, "muster_blocked",
                              "「%s」岗没能就位：%s" % (post["name"], e.message), member=post["name"])
                    noted.add(post["id"])
                continue
            except Exception:
                log.exception("岗位「%s」就位时出错", post["name"])
                continue
            if created:
                done += 1
                noted.discard("_limit")     # 有岗位就位了：下次再撞上限要重新说一声
    return done


def _muster_later(root, s, only=None, then_dispatch=False):
    """后台线程里让岗位就位：起进程要好几秒，不能拖在工具调用的请求里。编队是空的
    就什么都不做。then_dispatch：补完接着看板上有没有该由岗位自动接的任务（岗位刚才
    不在才没接成的，现在能接了）。"""
    if not _roster():
        return

    def _run():
        try:
            _muster(root, s, only)
            if then_dispatch:
                _auto_dispatch(root, s)
        except Exception:
            log.exception("编队就位时出错")

    threading.Thread(target=_run, daemon=True).start()


def _seat_named_post(root, s, caller, name, task=None, expected_revision=None):
    """reassign 的 owner 是编队里的岗位名时，保证这个岗位有成员（点名必应），返回
    (它实际的成员名——岗位改过名的话老成员还是旧名, 任务有没有随就位说明一并告诉它)。
    不是岗位名就原样返回、没告诉。"""
    post = _R.post_by_name(_roster(), name)
    if post is None:
        return name, False
    m = _SVC.member_on_post(_STORE.load(root), post["id"])
    if m is not None:
        return m["name"], False
    # 岗位还没有成员、这次点名又带着任务：任务说明并进它的就位说明——先说「你暂时没有
    # 任务」、紧跟着再派一个任务，是自相矛盾的两条消息。任务先读出来：读不到（不存在、
    # 已删）、指派不了（依赖没齐、已经完成、revision 旧了）就停在建成员之前——建完才
    # 发现指派不了，成员已经被那句「派给你了」叫起来干活了
    note = _task_note(_SVC.check_assignable(root, caller, task, expected_revision)) if task else ""
    first = _standup_text(s, post, standby=not note)
    if note:
        first += "\n\n" + note
    m, _ms, _created, _ = _seat(root, s, caller, post, first)
    return m["name"], bool(note)


def _post_of_member(s):
    """一个成员会话占的是哪个岗位 id；不占（临时成员、不是成员）返回 None。
    席位的唯一依据是板上的登记，会话对象自己不存。"""
    root = getattr(s, "team_root", None)
    name = getattr(s, "team_name", None)
    if not root or not name:
        return None
    try:
        return (_SVC.member_named(root, name) or {}).get("post")
    except Exception:
        return None


# ---- 工具后端 ----

def _spawn(s, root, caller, args):
    """team_spawn：登记成员、拉起它的会话、把任务指过去、把 brief 发给它。
    任何一步失败都把前面的撤回，不留半截登记。
    post 点名了编队里的岗位时，这个成员占那个岗位的席位：成员名、原型、方案与模型
    都取岗位的（用户配的），brief 照旧由负责人给。"""
    post, post_id = None, None
    raw_post = str(args.get("post") or "").strip()
    if raw_post:
        post = _R.post_by_name(_roster(), raw_post)
        if post is None:
            raise _T.TeamError("编队里没有叫「%s」的岗位" % raw_post, "TEAM_POST_UNKNOWN",
                               {"post": raw_post})
    try:
        arch = clean_archetype(args.get("archetype"))
    except ValueError as e:
        raise _T.TeamError(str(e), "TEAM_INVALID_ARGUMENT")
    if post is not None:
        arch, post_id = post["archetype"], post["id"]
        if _SVC.member_on_post(_STORE.load(root), post_id) is not None:
            raise _T.TeamError(
                "岗位「%s」已经有成员了：派任务用 team_task_update 的 reassign，续话用 team_send"
                % post["name"], "TEAM_POST_TAKEN", {"post": post["name"]})
    brief = str(args.get("brief") or "").strip()
    if not brief:
        raise _T.TeamError("brief 不能为空：成员看不到这段对话，目标、背景与验收标准要写全",
                           "TEAM_INVALID_ARGUMENT")
    raw = args.get("task_ids")
    task_ids = []
    for x in (raw if isinstance(raw, list) else []):
        t = str(x or "").strip()
        if t and t not in task_ids:
            task_ids.append(t)
    model = str(args.get("model") or "").strip() or None
    conn_arg = str(args.get("conn") or "").strip() or None

    _check_active(root)
    # 点名的任务先验一遍：拉起之后才发现任务不存在，就成了没人管的成员
    subjects, revisions = {}, {}
    for tid in task_ids:
        t = _SVC.get(root, caller, tid)
        holder = _SVC.member_named(root, t.get("owner") or "")
        if holder is not None and holder.get("post"):
            # 不悄悄改派：任务已经在岗位成员手上（多半是它自动接的），负责人未必知道
            raise _T.TeamError(
                "任务 %s 已经在岗位「%s」手上——要改派，先 team_task_update 的 reassign "
                "不带 owner 取消指派，再派给别人" % (tid, holder["name"]),
                "TEAM_TASK_TAKEN_BY_POST", {"task_id": tid, "post": holder["name"]})
        subjects[tid] = t["subject"]
        revisions[tid] = t["revision"]
    # conn 只在就是负责人的方案时才收：负责人不能把成员派到别的方案（要在别的方案下
    # 干活，由用户在编队里给岗位配）。校验排在登记成员与拉进程之前：出错不留半截
    if conn_arg:
        lead_prof = _profile_for_conn(s.conn)
        if lead_prof is None:
            raise _T.TeamError("读不到你当前用的方案，没法核对成员的模型——model / conn 先别给，"
                               "成员会跟你用同一个", "TEAM_INVALID_ARGUMENT")
        lead_name = str(lead_prof.get("name") or "")
        given = _profile_for_conn(conn_arg)
        if given is None or str(given.get("name") or "") != lead_name:
            raise _T.TeamError(
                "成员只能用负责人的方案：你用的是「%s」，不能把成员派到「%s」——要在别的"
                "方案下干活，请用户在编队里给岗位配" % (lead_name, conn_arg),
                "TEAM_INVALID_ARGUMENT", {"lead_scheme": lead_name})
    conn, model = _member_launch(s, arch, post_id=post_id, model=model)
    m, ms, reclaimed = _start_member(
        s, root, caller, arch, post["name"] if post is not None else args.get("name"),
        conn, model, post=post_id)

    assigned, deferred = [], []
    for tid in task_ids:
        try:
            _SVC.update(root, caller, tid, revisions[tid], "reassign", owner=m["name"])
            assigned.append(tid)
        except _T.TeamError as e:
            deferred.append("%s（%s）" % (tid, e.message))

    lines = ([_standup_text(s, post, standby=False), ""] if post is not None else []) + [brief]
    if assigned or deferred:
        lines += ["", "【负责人分配给你的任务】先用 team_task_get 读完整说明；做完用 "
                  "team_task_update 的 complete 写结论（审核类任务结论首行写 PASS 或 FAIL）。"]
        for tid in assigned:
            lines.append("- %s：%s" % (tid, subjects[tid]))
        for d in deferred:
            lines.append("- %s：现在还轮不到你，先别做" % d)
    ok, _err = ms.send_message("\n".join(lines))
    return {"member": m["name"], "sid": ms.sid, "archetype": arch,
            "tasks": assigned, "deferred": deferred, "sent": bool(ok),
            "reclaimed": reclaimed, "post": post["name"] if post is not None else None,
            "note": "" if ok else "成员已拉起但首条说明没发出去（%s）——用 team_send 重发" % _err}


def _deliver(ms, text, name=None, images=None, files=None, direct=False, direct_note=""):
    """把一条消息交给成员：在忙就排进它的收件箱（它看得见这条队列）；进程被回收了
    先复活；否则直接发。返回 "queued" / "sent"；续不上、发不出去抛 TeamError。
    direct：这条是用户 @ 给它的——在成员会话上记一笔，这一轮结束时的最终文字回显给
    用户（排队的记在账本条目上，泵发出时带过来）。direct_note：用户那句话的摘要，
    任务面板的卡片标题用；它同样记在条目上——连着 @ 两条，成员在答前一条的时候
    卡片上不能是后一条的摘要。"""
    who = name or getattr(ms, "team_name", None) or "成员"
    if ms.busy:
        ms.queue_admit(text, images, files, direct=direct, direct_note=direct_note)
        return "queued"
    if not ms.alive and not ms.revive_if_dead():
        raise _T.TeamError("成员 %s 的会话续不上了（没有可恢复的上下文）" % who,
                           "TEAM_MEMBER_UNAVAILABLE")
    ok, err = ms.send_message(text, images, files)
    if direct and ok:
        # 发出去才算：这一回合已经起了，收尾时回显。发之前就记的话，没发出去的那次
        # 会把这个标记留给成员的下一个回合——那一轮的话就被当成「答复用户」回显了
        ms.team_direct_turn = True
        ms.team_direct_text = direct_note
    if not ok:
        raise _T.TeamError("发给 %s 没发出去：%s" % (who, err), "TEAM_SEND_FAILED")
    return "sent"


def _member_session(root, name):
    """按成员名取它的登记与会话对象（被闲置回收过就从档案重建）；取不到抛对应的错。"""
    m = _SVC.member_named(root, name)
    if m is None:
        raise _T.TeamError("成员 %s 不存在（team_spawn 拉起的才算）" % (name or "?"),
                           "TEAM_MEMBER_NOT_FOUND", {"member": name})
    ms = _get_or_create(m["sid"])
    if ms is None or getattr(ms, "_closed", False):
        raise _T.TeamError("成员 %s 的会话已经不在了" % name, "TEAM_MEMBER_UNAVAILABLE")
    return m, ms


def _send(root, args):
    """team_send：负责人给成员续话。"""
    name = str(args.get("member") or "").strip()
    text = str(args.get("text") or "").strip()
    if not text:
        raise _T.TeamError("text 不能为空", "TEAM_INVALID_ARGUMENT")
    _m, ms = _member_session(root, name)
    return {"member": name, "queued": _deliver(ms, text, name) == "queued"}


def _task_note(task):
    """「这个任务指派给你了」的一句话（给席位成员的消息）。"""
    extra = "；审核类任务的结论首行写 PASS 或 FAIL" if task.get("archetype") == "reviewer" else ""
    return ("【岗位任务】%s《%s》已指派给你。用 team_task_get 读完整说明后开始%s；"
            "做不了就 team_task_update(action=\"release\") 放回。"
            % (task["id"], task.get("subject") or "", extra))


def _tell_task(root, task):
    """任务指派给了席位成员：告诉它一声——成员不会盯着板看，不告诉它就一直闲着。
    发不出去只记日志：任务已经在它名下，负责人用 team_send 补一句也行。"""
    m = _SVC.member_named(root, task.get("owner") or "")
    if not m or not m.get("post"):
        return None
    try:
        _m, ms = _member_session(root, m["name"])
        return _deliver(ms, _task_note(task), m["name"])
    except _T.TeamError as e:
        log.warning("任务 %s 指派给了 %s，但没能通知它：%s", task.get("id"), m["name"], e.message)
        return None


_UNSET = _SVC.UNSET     # 「这个字段没给」：改任务靠它区分没给与给了空

# 每次改板之后要看一眼有没有该由岗位自动接的任务的工具（汇报不改任务状态，不用看）
_DISPATCH_AFTER = ("team_task_create", "team_task_update", "team_spawn")


def _assign_to_post(root, caller, post, member, task_id):
    """把任务指派给岗位的席位成员（自动接）。指派是板事务，当场做完任务就「有人持有」
    了，不会被重复触发；告诉成员的那条消息放后台——触发的时机常常是成员调工具完成了
    一件任务，发消息要碰它的会话，不能拖在那次工具调用的请求里。指派不成就记一条
    dispatch_blocked，任务留在待处理，下一次改板重试。返回指派后的任务，没成返回 None。"""
    try:
        cur = _SVC.get(root, caller, task_id)
        r = _SVC.update(root, caller, task_id, cur["revision"], "reassign", owner=member)
    except _T.TeamError as e:
        _SVC.note(root, "dispatch_blocked",
                  "「%s」岗没能接下这个任务：%s" % (post["name"], e.message),
                  member=post["name"], task=task_id)
        return None
    _SVC.note(root, "dispatch", "「%s」岗自动接了这个任务" % post["name"],
              member=member, task=task_id)
    threading.Thread(target=_tell_task, args=(root, r), daemon=True).start()
    return r


def _auto_dispatch(root, s=None):
    """板上有该由岗位自动接的任务就接走，返回 [(岗位, 指派后的任务)]。
    判定是 roster.due_posts（纯函数）。岗位有席位成员的当场指派；还没有的交给后台补建，
    建成了再指派（补建失败它自己会记 muster_blocked，这里不重复记）。负责人被用户点了
    「停止」期间不触发——用户再开口后补一遍（session 的 team_resume 钩子）。
    s 是负责人的会话对象，不给就用负责人此刻在内存里的那个；后台线程里给触发那一刻
    捕获的那个——负责人会话换了对象（删了重建）就停手。"""
    if s is None:
        s = _peek(root)
    posts = _roster()
    if not posts or getattr(s, "_team_halt", False) or not _muster_allowed(root, s):
        return []
    with _dispatch_lock:
        board = _STORE.load(root)
        sids = {m["name"]: m["sid"] for m in board["members"]}

        def is_busy(name):        # due_posts 按成员名问「忙不忙」
            return _is_busy(sids.get(name))
        plan = _R.due_posts(board, posts, is_busy)
        if not plan:
            return []
        caller = {"sid": root, "lead": True}
        done, later = [], []
        for post, task in plan:
            m = _SVC.member_on_post(_STORE.load(root), post["id"])
            if m is None:
                later.append(post["id"])
                continue
            r = _assign_to_post(root, caller, post, m["name"], task["id"])
            if r is not None:
                done.append((post, r))
    if later:
        _muster_later(root, s, only=later, then_dispatch=True)
    return done


def _dispatch(s, root, caller, name, args):
    def a(key):          # 改任务的字段：没给 = 不动
        return args[key] if key in args else _UNSET

    def o(key):          # 建任务 / 筛选的字段：没给 = 空
        return args[key] if key in args else None

    if name == "team_task_create":
        r = _SVC.create(root, caller, o("subject"), o("description"), o("blocked_by"),
                        o("write_scopes"), o("archetype"))
        if not caller["lead"]:
            _after_member_change(root, caller, "create", r)
            return r
        # 建好的任务可能当场被岗位接走：返回接走之后的样子，另带是谁接的
        for post, taken in _auto_dispatch(root, s):
            if taken["id"] == r["id"]:
                return dict(taken, taken_by=post["name"])
        return r
    if name == "team_task_list":
        return _SVC.list_tasks(root, caller, status=o("status"), owner=o("owner"),
                               unowned=o("unowned"), ready=o("ready"), cursor=o("cursor"),
                               limit=o("limit"))
    if name == "team_task_get":
        return _SVC.get(root, caller, o("task_id"))
    if name == "team_task_update":
        action = o("action")
        owner = a("owner")
        told = False
        # owner 是编队里的岗位名：岗位没有成员就先按编队建一个（点名必应）
        if action == "reassign" and owner is not _UNSET and owner:
            owner, told = _seat_named_post(root, s, caller, str(owner), task=o("task_id"),
                                           expected_revision=a("expected_revision"))
        r = _SVC.update(root, caller, a("task_id"), a("expected_revision"), action,
                        subject=a("subject"), description=a("description"),
                        blocked_by=a("blocked_by"), write_scopes=a("write_scopes"),
                        owner=owner, result=a("result"))
        if not caller["lead"]:
            _after_member_change(root, caller, action, r)
        elif action == "reassign" and r.get("owner") and not told:
            _tell_task(root, r)     # 席位成员不会盯着板看：指派给了它就说一声
        return r
    if name == "team_report":
        r = _SVC.report(root, caller, o("task_id"), o("text"))
        _wake_lead(root, "%s 汇报 %s：%s" % (caller["name"], r["task"],
                                            str(o("text") or "").strip()[:300]))
        _mark_delivered(root)
        return r
    if name == "team_spawn":
        return _spawn(s, root, caller, args)
    if name == "team_send":
        return _send(root, args)
    raise _T.TeamError("工具 %s 不走这条路" % name, "TEAM_INVALID_ARGUMENT")


def _after_member_change(root, caller, action, r):
    """成员的写操作成功之后叫负责人（认领这种轻动作不叫：负责人在等的时候 poll 自己
    会看到，不在等的时候一条「谁认领了什么」只会打扰）。"""
    if action == "claim":
        return
    _wake_lead(root, _change_text(caller["name"], action, r))
    _mark_delivered(root)


def _starts_team(name, args):
    """负责人这次的工具调用算不算「团队开工」：建任务、拉成员、指派。编队里缺的岗位
    在这之后补上（用户拍板「开团队时自动拉起全编队」——开关默认开，所以开工落在
    这些动作上，而不是落在拨开关上）。"""
    if name in _MUSTER_TOOLS:
        return True
    return (name == "team_task_update" and isinstance(args, dict)
            and args.get("action") == "reassign")


@team_bp.route("/call", methods=["POST"])
def team_call():
    """MCP server 转来的工具调用。body: {sid, tool, args}。成功 {ok, …工具结果}，
    失败 {ok:false, code, err, data?}。"""
    data = request.get_json(force=True, silent=True) or {}
    s, root, caller, err = _resolve(data.get("sid"))
    if err:
        return _err(*err)
    name = str(data.get("tool") or "")
    args = data.get("args") if isinstance(data.get("args"), dict) else {}
    role = "lead" if caller["lead"] else "member"
    if name not in _M.tool_names(role):
        code = "TEAM_LEAD_REQUIRED" if name in _M.tool_names("lead") else "TEAM_TOOL_UNKNOWN"
        return _err(code, "%s 不能用工具 %s" % ("团队负责人" if role == "member" else "这个会话", name))
    try:
        r = _dispatch(s, root, caller, name, args)
    except _T.TeamError as e:
        return jsonify(e.to_dict())
    except Exception as e:      # 不把 traceback 交给模型，但日志里要有
        log.exception("团队工具 %s 出错", name)
        return _err("TEAM_INTERNAL", "团队工具 %s 出错：%s" % (name, e))
    # 改了板：看一眼有没有该由岗位自动接的任务。负责人建任务那条路在 _dispatch 里已经
    # 看过（它的返回要带上「被谁接走」），不在这里重复；其余（成员建任务、有人完成了
    # 被审的任务）照旧走这里——看的是负责人的会话，不是调用方这个成员的
    if name in _DISPATCH_AFTER and not (name == "team_task_create" and caller["lead"]):
        try:
            _auto_dispatch(root)
        except Exception:
            log.exception("岗位自动接时出错")
    if caller["lead"] and _starts_team(name, args):
        _muster_later(root, s, then_dispatch=True)
    return jsonify(dict(r, ok=True))


@team_bp.route("/poll", methods=["POST"])
def team_poll():
    """team_wait 的一步：等板上有新流水，最多挂 wait_s 秒（≤4）。body:
    {sid, since_seq?, task_ids?, wait_s?}。返回 {ok, timeout, seq, events, tasks,
    unreviewed}；负责人把团队关了返回 closed。"""
    data = request.get_json(force=True, silent=True) or {}
    s, root, caller, err = _resolve(data.get("sid"))
    if err or not caller["lead"]:
        return jsonify({"ok": True, "closed": True})
    raw_wait = data.get("wait_s")
    try:
        # 0 就是 0（调用方要求立刻返回），只有没给才用默认
        wait_s = max(0.0, min(POLL_MAX_WAIT, float(POLL_MAX_WAIT if raw_wait is None else raw_wait)))
    except (TypeError, ValueError):
        wait_s = POLL_MAX_WAIT
    since = data.get("since_seq")
    with _wait_lock:
        if since is None:
            since = _delivered.get(root, 0)
    try:
        since = int(since or 0)
    except (TypeError, ValueError):
        since = 0
    raw = data.get("task_ids")
    task_ids = [str(x).strip() for x in raw if str(x or "").strip()] if isinstance(raw, list) else None
    with _wait_lock:
        _waiting[root] = _waiting.get(root, 0) + 1
    try:
        deadline = _now() + wait_s
        while True:
            ch = _SVC.changes_since(root, since)
            evs = _relevant(ch["events"], task_ids)
            if evs:
                break
            if _now() >= deadline:
                break
            time.sleep(POLL_SLEEP)
    finally:
        # 先撤标记、再读最后一次板：标记撤掉之后发生的写入会走投递路径，之前的被
        # 下面这一次读到——两条路交界上的事件不丢
        with _wait_lock:
            n = _waiting.get(root, 0) - 1
            if n > 0:
                _waiting[root] = n
            else:
                _waiting.pop(root, None)
    ch = _SVC.changes_since(root, since)
    evs = _relevant(ch["events"], task_ids)
    tasks, unreviewed = _wait_view(root, evs, task_ids)
    if evs:
        with _wait_lock:
            _delivered[root] = ch["seq"]
    return jsonify({"ok": True, "timeout": not evs, "seq": ch["seq"], "events": evs,
                    "tasks": tasks, "unreviewed": unreviewed})


# ---- 面板 ----

def _root_of(sid):
    """这个会话属于哪块板：成员 → 它的负责人；其余是自己。不在内存的会话看档案。"""
    s = _peek(sid)
    if s is not None:
        return getattr(s, "team_root", None) or sid
    return _meta_of(sid).get("team_root") or sid


@team_bp.route("/overview")
def team_overview():
    """任务管理面板的数据（只读，不认调用者——改板只能走工具）。?sid= 当前会话。
    每隔两秒轮询一次，所以只读内存与小文件、不动盘（store.load 读到坏板也不写）。
    sid 必须是一个真的会话，否则 404。"""
    sid = str(request.args.get("sid") or "").strip()
    if not _known_session(sid):
        return _err("TEAM_CALLER_UNKNOWN", "会话不存在", status=404)
    root = _root_of(sid)
    ov = _SVC.overview(root)
    lead_s = _peek(root)
    members = []
    for m in ov["members"]:
        members.append(dict(m, **_run_state(_peek(m["sid"]))))
    lead = dict(_run_state(lead_s), sid=root, team=_lead_team_on(root),
                title=(getattr(lead_s, "title", None) or _meta_of(root).get("title") or ""))
    shells = list(lead["bg_shells"])
    for m in members:
        shells += [dict(x, member=m["name"]) for x in m["bg_shells"]]
    seated = {m.get("post"): m["name"] for m in ov["members"] if m.get("post")}
    return jsonify({"ok": True, "board": ov, "lead": lead, "members": members,
                    "bg_shells": shells[:40],
                    "archetypes": [{"id": k, "title": v["title"], "brief": v["brief"]}
                                   for k, v in ARCHETYPES.items()],
                    # 编队里的岗位，以及这个团队里谁占着它（没人占为 null）
                    "posts": [dict(_R.public_post(p), member=seated.get(p["id"]))
                              for p in _roster()],
                    "limits": {"active": MAX_ACTIVE_MEMBERS, "live": MAX_LIVE_MEMBERS}})


@team_bp.route("/roster", methods=["GET"])
def team_roster_get():
    """编队（岗位表）：全局一份，不需要 sid。每个岗位带 resolved——此刻解析出来的方案
    与模型，以及配了的方案 / 模型还用不用得了（用不了 ok 为 false、why 写原因），
    界面据此标红。"""
    return jsonify({"ok": True, "posts": _roster_view(_roster()),
                    "defaults": [_R.public_post(p) for p in _R.default_roster()],
                    "archetypes": [{"id": k, "title": v["title"], "brief": v["brief"]}
                                   for k, v in ARCHETYPES.items()]})


def _roster_view(posts):
    out = []
    for p in posts:
        got = _post_launch_now(p["scheme"], p["model"])
        out.append(_R.public_post(p, got))
    return out


@team_bp.route("/roster", methods=["POST"])
def team_roster_set():
    """保存编队：body {posts: [...]} 整份替换，或 {reset: true} 恢复默认。后端重新归一与
    校验；岗位配的方案 / 模型此刻必须用得了——不让一份用不了的配置被存成「已保存」。"""
    from .claude_default import _team_roster_write
    data = request.get_json(force=True, silent=True) or {}
    if data.get("reset"):
        posts = _R.default_roster()
    else:
        if not isinstance(data.get("posts"), list):
            return _err("TEAM_ROSTER_INVALID", "posts 必须是岗位列表", status=400)
        try:
            posts = _R.clean_roster({"posts": data["posts"]})
        except _T.TeamError as e:
            return jsonify(e.to_dict()), 400
        bad = []
        for p in posts:
            got = _post_launch_now(p["scheme"], p["model"])
            if not got["ok"]:
                bad.append("「%s」岗：%s" % (p["name"], got["why"]))
        if bad:
            return _err("TEAM_ROSTER_INVALID", "；".join(bad), status=400)
    try:
        _team_roster_write(posts)
    except Exception as e:
        log.exception("编队没有保存上")
        return _err("TEAM_ROSTER_SAVE_FAILED", "编队没有保存上：%s" % e, status=500)
    _muster_noted.clear()      # 编队变了：之前没就位成的岗位可以再试
    return jsonify({"ok": True, "posts": _roster_view(posts)})


# ---- 用户 @ 岗位 ----

# 用户 @ 成员时那条消息开头的一行标记；它的含义（不是负责人转述、优先级同用户的指示、
# 回答用户看得到）写在成员版协作约定里。这里只放一行：这条消息在成员的页签里是按用户
# 气泡画的，长篇说明会原样出现在那儿。还没就位的成员，它接在就位说明后面
DIRECT_TAG = "【用户直接指示】"
# 成员答复的知情通知后面跟着的那一段：说清这是回显、不是给负责人的任务——负责人被叫醒之后
# 读到的是成员对用户说的话，不说清它会当成自己要接的活
ECHO_NOTE = "（这是回显给你知情的，不是给你的任务：用户在直接跟它说，不要替它做、不要复述，等用户的下一条）"
DIRECT_NOTE_MAX = 80       # 任务面板的卡片标题上「处理用户的直接指示：…」带的那句摘要的上限


def _tell_lead(root, text):
    """成员对用户的答复让负责人知道（用户拍板「要知情」）：走三条路（在等 → 板上的流水它
    自己读到；在忙 → 入账；空闲 → 叫醒；叫停期间压着）。用户的直达不走它。"""
    if not TELL_LEAD_DIRECT:
        return
    _wake_lead(root, text)
    _mark_delivered(root)


def _paths(value):
    return [str(x).strip() for x in (value if isinstance(value, list) else []) if str(x).strip()]


def _member_replied(ms, result):
    """成员答复了用户 @ 它的那一轮（session 在回合收尾时调）：最终文字回显到负责人会话流，
    记一条流水，并让负责人知道。没有文字（被中断、只有工具调用）就如实说没有。"""
    root = getattr(ms, "team_root", None)
    name = getattr(ms, "team_name", None) or "成员"
    if not root:
        return
    text = ""
    if isinstance(result, dict) and not result.get("is_error"):
        text = str(result.get("result") or "").strip()
    try:
        lead = _peek(root)
        # 成员的会话号叫 msid：信封自带一个 sid（发事件的这个会话——负责人），
        # 同名的字段会被它盖掉
        card = {"kind": "team_reply", "member": name, "msid": ms.sid,
                "text": text[:REPLY_ECHO_MAX]}
        # 这张回显卡用户点名要留着（用户拍板「这个红框内的回来的通知卡我很喜欢，务必保留」）：
        # 它不进 CLI 转写，所以同时落一份持久记录——投影重建、后端重启之后靠它放回会话流。
        # 负责人不在内存时没法画进会话流，持久记录照落（见 team_direct）
        if lead is not None and not getattr(lead, "_closed", False):
            _MARKS.record(root, "team_reply", card, lead.emit(card))
        else:
            _MARKS.record(root, "team_reply", card)
        _SVC.note(root, "reply", "答复了用户：%s" % (text[:_T.EVENT_TEXT_MAX] or "（这一轮没有文字答复）"),
                  member=name, actor=name)
        _tell_lead(root, "「%s」答复了用户：%s%s" % (name, text[:300] or "（这一轮没有文字答复）", ECHO_NOTE))
    except Exception:
        log.exception("成员 %s 的答复没能回显给用户", name)


@team_bp.route("/direct", methods=["POST"])
def team_direct():
    """用户在负责人输入框里 @ 岗位：消息直接投给成员，不经负责人的模型转达。
    body: {sid: 负责人 sid, text: 整条原文（行首「@岗位 …」）, prefix?: 要接在正文前面的话
    （引用的消息）, images?: [路径], files?: [路径]}。
    第一个记号不是编队里的岗位 → {ok: true, direct: false}，前端照常发给负责人。
    是直达：先把每个目标岗位此刻的启动参数解析一遍，有一个用不了就整条拒、一个成员
    都不动；再逐个投递，这一步的失败逐项返回（这个岗位没起来不影响别的）。
    返回 {ok, direct: true, results: [{post, member, sid, created, queued, sent, err?}]}。"""
    data = request.get_json(force=True, silent=True) or {}
    s, root, caller, err = _resolve(data.get("sid"))
    if err:
        return _err(*err)
    if not caller["lead"]:
        return _err("TEAM_LEAD_REQUIRED", "只有团队负责人的输入框里能 @ 成员")
    text = str(data.get("text") or "")
    if len(text) > DIRECT_TEXT_MAX:
        return _err("TEAM_INVALID_ARGUMENT", "消息太长了（上限 %d 字）" % DIRECT_TEXT_MAX)
    images, files = _paths(data.get("images")), _paths(data.get("files"))
    targets, body = _R.parse_direct(text, _roster())
    if not targets:
        return jsonify({"ok": True, "direct": False})
    body = str(data.get("prefix") or "") + body
    if not body.strip() and not images and not files:
        return _err("TEAM_INVALID_ARGUMENT", "@ 了岗位，后面写上要对它说的话")
    # 任务面板用：这一轮是用户 @ 出来的，名下没有任务也不能显示成「还没有分到任务」。
    # 摘要记在消息上（_deliver）：成员在答哪一句，卡片上就是哪一句
    note = " ".join(body.split())[:DIRECT_NOTE_MAX]      # 卡片标题是一行：换行压成空格
    try:        # 先全部解析，再动手：配了却用不了的岗位在这里就报，不留半截
        for post in targets:
            _member_launch(s, post["archetype"], post_id=post["id"])
    except _T.TeamError as e:
        return jsonify(e.to_dict())
    results = []
    for post in targets:
        head = DIRECT_TAG
        others = [p["name"] for p in targets if p is not post]
        if others:
            head += "（这一条同时发给了：%s）" % "、".join(others)
        msg = head + "\n\n" + body if body.strip() else head
        try:
            m = _SVC.member_on_post(_STORE.load(root), post["id"])
            if m is not None:
                _m, ms = _member_session(root, m["name"])
                state = _deliver(ms, msg, m["name"], images, files, direct=True, direct_note=note)
                results.append({"post": post["name"], "member": m["name"], "sid": ms.sid,
                                "created": False, "queued": state == "queued", "sent": state == "sent"})
                continue
            m, ms, created, first_err = _seat(
                root, s, caller, post, _standup_text(s, post, standby=False) + "\n\n" + msg,
                images, files)
            if not created:       # 等到锁的时候别的请求已经把它建起来了：走投递
                _m, ms = _member_session(root, m["name"])
                state = _deliver(ms, msg, m["name"], images, files, direct=True, direct_note=note)
                results.append({"post": post["name"], "member": m["name"], "sid": ms.sid,
                                "created": False, "queued": state == "queued", "sent": state == "sent"})
            elif first_err:
                results.append({"post": post["name"], "member": m["name"], "sid": ms.sid,
                                "created": True,
                                "err": "成员已就位，但这句话没发出去（%s）——再 @ 一次" % first_err})
            else:
                ms.team_direct_turn = True
                ms.team_direct_text = note
                results.append({"post": post["name"], "member": m["name"], "sid": ms.sid,
                                "created": True, "sent": True})
        except _T.TeamError as e:
            results.append({"post": post["name"], "err": e.message, "code": e.code})
        except Exception as e:      # 意外错误：这个岗位报出来，别的照送
            log.exception("用户 @「%s」岗时出错", post["name"])
            results.append({"post": post["name"], "err": "这一条没送到（%s）" % e,
                            "code": "TEAM_SPAWN_FAILED"})
    told = "、".join("「%s」" % p["name"] for p in targets)
    # 用户在负责人会话里的记录要完整（CLI 没收到这条）：负责人会话流里画一行。这一行用户
    # 点名要留着（用户拍板「这个红框内的回来的通知卡我很喜欢，务必保留」）。它不进 CLI
    # 转写，所以同时落一份持久记录——投影被回收后重建、后端重启之后，靠它放回会话流
    line = {"kind": "team_direct", "text": body[:REPLY_ECHO_MAX],
            "to": [p["name"] for p in targets], "results": [dict(r) for r in results],
            "n_images": len(images), "files": list(files)}
    try:
        _MARKS.record(s.sid, "team_direct", line, s.emit(line))
    except Exception:
        log.exception("用户直达的那一行没能画进负责人会话流")
    _SVC.note(root, "direct", "→ %s：%s" % (told, body.strip()), actor=_T.USER)
    # 不叫醒负责人（用户拍板「我让审核审计代码，负责人也开始了审计！这是明显的错误」）：这句话
    # 是用户对那个成员说的，推给负责人的模型就是让它以为是对它说的。负责人会话流里上面那一行、
    # 板上这笔账就是它的知情，team_wait 也不把 direct 当成员的动态推给它（_relevant）
    return jsonify({"ok": True, "direct": True, "results": results})


# ---- 开关 ----

@team_bp.route("/mode", methods=["POST"])
def team_mode():
    """团队开关（会话级，默认开）。body: {sid, on, force?}。
    关的时候有成员在干活：先回 409 让用户确认（confirm + running），带 force 才
    中断它们。开关是启动参数（工具清单、协作约定），所以空闲的活进程立刻换新；
    正在回复的等它回复完，下一条消息发送前自动换（见 send_message 的指纹热更）。
    任务板与成员登记都保留，再打开还在。"""
    data = request.get_json(force=True, silent=True) or {}
    sid = str(data.get("sid") or "").strip()
    s = _peek(sid)
    if s is None:
        return _err("TEAM_CALLER_UNKNOWN", "会话不在运行", status=404)
    if getattr(s, "team_root", None):
        return _err("TEAM_NOT_LEAD", "这是团队成员的会话，团队开关在负责人的会话上", status=400)
    # 开关不可改的会话（建档时 team_locked，如机器人会话：远程没人看着，成员的产出
    # 没人核对）——team=False 与「用户关了团队的普通会话」在开关上看不出区别，
    # 所以单独认这个标记，不按会话的来历（哪个域建的）判断
    if getattr(s, "team_locked", False):
        return _err("TEAM_LOCKED", "这个会话不能开团队", status=400)
    on = data.get("on")
    if not isinstance(on, bool):
        return _err("TEAM_INVALID_ARGUMENT", "on 必须是 true / false", status=400)
    if on == bool(s.team):
        return jsonify({"ok": True, "on": on})
    stopped = []
    if not on:
        running = [m["name"] for m in _SVC.overview(sid)["members"] if _is_busy(m["sid"])]
        if running and not data.get("force"):
            return jsonify({"ok": False, "confirm": True, "running": running,
                            "err": "有 %d 个成员正在干活（%s），关闭团队会打断它们。确定关闭？"
                                   % (len(running), "、".join(running))}), 409
        for m in _SVC.overview(sid)["members"]:
            ms = _peek(m["sid"])
            if ms is not None and ms.busy:
                try:
                    ms.kill_proc(quiet=False)     # 不吞 exit：成员的事件流里看得到被打断
                    stopped.append(m["name"])
                except Exception:
                    pass
    s.team = on
    if not on:
        # 收件箱里排着的团队通知一并忘掉：留着的话负责人回合一终结还会为它们再开一轮，
        # 而那时团队工具已经不在了
        try:
            s.team_halt(forget=True)
        except Exception:
            pass
    # 与切模型同款：进程是我们自己杀的，就得由我们拉回来；闲置会话不替用户起进程。
    # kill + revive 在同一把锁里（并发复活只许一个 start 胜出，见 revive_if_dead）。
    # 后台子代理/后台命令在跑时不重启：记账先行，进程留到它们跑完（用户令「子代理
    # 后台执行时，主会话不能被杀导致子代理无法正常返回」）
    if s.alive and not s.busy and not _bg_busy(s):
        with s._start_lock:
            # 锁内复检：判定与拿到锁之间读线程可能刚登记了后台子代理/用户刚发消息
            if not _bg_busy(s) and not s.busy:
                s.kill_proc(quiet=True)
                s.revive_if_dead(fresh=True)
    s.sync_meta()
    if on:
        # 开团队：编队里的岗位全部就位（用户拍板「开团队时自动拉起全编队」），顺带看一眼
        # 板上攒下的任务有没有该由岗位自动接的
        _muster_later(sid, s, then_dispatch=True)
    return jsonify({"ok": True, "on": on, "stopped": stopped})


# ---- 删会话的级联 ----

def _archived_members(root):
    """档案里团队身份指向 root 的会话号。删负责人时成员清单以板为准、再用它补：
    板损坏（读到的是重建的空板）或者板上没登记的成员会话，也要跟着负责人一起删，
    不留左栏看不见、界面上也删不掉的孤儿。"""
    from .meta import _meta, _meta_load, _meta_lock
    with _meta_lock:
        _meta_load()
        return [k for k, m in _meta.items() if isinstance(m, dict) and m.get("team_root") == root]


def delete_cascade(sid):
    """/api/harness/delete 删会话之前调（经 routes.register_delete_hook 登记，见文件
    末尾）。返回必须一并删掉的会话 sid（删负责人时是它的全部成员；其余是空表）。
    板的去留也在这里定：删负责人，板随它删；删成员，撤登记、它名下进行中的任务
    回到待认领（service.remove_member）。任何失败都不挡删会话本身——返回空表，
    日志里留痕。sid 来自请求体：不像会话标识的（带分隔符、盘符）直接跳过，不往
    板的路径上传。"""
    if not _STORE.valid_root(sid):
        log.warning("删会话 %r 的团队级联跳过：不是合法的会话标识", sid)
        return []
    try:
        s = _peek(sid)
        if s is not None:
            root = getattr(s, "team_root", None)
            name = getattr(s, "team_name", None)
        else:
            m = _meta_of(sid)
            root, name = m.get("team_root"), m.get("team_name")
        if root and root != sid:
            if name:
                _SVC.remove_member(root, name)
            return []
        # 成员清单：板上登记的，加上档案里指向它的——板损坏时读到的是重建的空板，
        # 只认板的话成员会话会留下来成为孤儿
        members = [m["sid"] for m in _SVC.overview(sid)["members"]]
        members += [x for x in _archived_members(sid) if x not in members]
        # 盘上是坏件时先改名留档再删（读路径是纯读的，坏件平时一直原样留在盘上）
        _STORE.discard(sid)
        _MARKS.drop(sid)          # 负责人会话流里那两张卡的持久记录随会话删
        _delivered.pop(sid, None)
        _win_cache.pop(sid, None)
        with _wait_lock:
            _waiting.pop(sid, None)
        return members
    except Exception:
        log.exception("删会话 %s 的团队级联失败", sid)
        return []


def _register_delete_hook():
    """把级联登记给 /api/harness/delete（routes.register_delete_hook）。依赖方向只有
    本模块 → routes：routes 不 import 本模块，否则两条延迟边成一个环。"""
    from .routes import register_delete_hook
    register_delete_hook(delete_cascade)


def _register_post_lookup():
    """同一个方向的另一样登记：「成员会话占的是哪个岗位」给 /set_model 用。"""
    from .routes import register_team_post_lookup
    register_team_post_lookup(_post_of_member)


def _lead_resumed(s):
    """负责人被用户叫停之后又开口了（session 在解除叫停时调）：叫停期间没做的岗位
    自动接补一遍。只管负责人会话。"""
    if getattr(s, "team_root", None) or not getattr(s, "team", True):
        return
    try:
        _auto_dispatch(s.sid, s)
    except Exception:
        log.exception("负责人恢复后岗位自动接时出错")


def _register_session_hooks():
    """同一个方向的第三样登记：成员答复了用户 @ 它的那一轮、负责人叫停后又开口了，
    都由 session 在那一刻回调这里（session 不 import 本模块）。"""
    from .session import register_team_reply_hook, register_team_resume_hook
    register_team_reply_hook(_member_replied)
    register_team_resume_hook(_lead_resumed)


_register_delete_hook()
_register_post_lookup()
_register_session_hooks()
