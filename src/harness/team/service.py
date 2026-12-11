# -*- coding: utf-8 -*-
"""Agent Teams 任务板的服务层：八个动作、权限、成员登记、操作流水。

调用者身份（caller）由 team_routes 从会话对象构造：{"sid": 会话 sid, "lead": 是否
团队负责人, "name": 成员名}。这里只认 caller 并核对它与板上登记对不对得上——
成员是独立会话，MCP server 携带的是它自己的会话 sid，身份在传输层就是可靠的，
不像同进程的 Task 子代理那样只能靠模型自报。

权限矩阵（照 DSH 的 task-board.ts）：
  create / claim                 任何人（Lead 与成员）
  release / edit / set_dependencies / complete / reopen / delete    负责人或 Lead
  reassign                        仅 Lead
比较并交换：update 必须带 expected_revision，不符报 TEAM_TASK_STALE_REVISION。

与 DSH 的两处有意不同：
- claim 幂等：重复认领自己正在进行中的任务直接成功，不增 revision、不记流水
  （成员会话被闲置回收后复活，会重新认领自己的任务）；
- 成员会话被删时，它名下进行中的任务回到待认领。DSH 不自动释放 owner，是因为
  它的成员还留在树上；我们这里是成员没了，不释放的话依赖它的审核任务永远等不到。
"""
from . import types as _T
from . import graph as _G
from . import store as _S
from . import archetypes as _A

TeamError = _T.TeamError
UNSET = object()      # 「这个字段没给」：update 靠它区分没给与给了空，路由层传它
_UNSET = UNSET


def _find(board, task_id):
    for t in board["tasks"]:
        if t["id"] == task_id:
            return t
    return None


def _member(board, name):
    for m in board["members"]:
        if m["name"] == name:
            return m
    return None


def _live(board):
    return [t for t in board["tasks"] if t["status"] != "deleted"]


def _authorize(board, caller):
    """把调用者认成 Lead 或某个登记在册的成员；认不出就拒。"""
    sid = str((caller or {}).get("sid") or "")
    if not sid:
        raise TeamError("认不出调用者（没有会话标识）", "TEAM_CALLER_UNKNOWN")
    if caller.get("lead"):
        if sid != board["root_sid"]:
            raise TeamError("只有团队负责人能做这个操作", "TEAM_LEAD_REQUIRED")
        return {"role": "lead", "name": _T.LEAD, "sid": sid}
    name = str(caller.get("name") or "")
    m = _member(board, name) if name else None
    if m is None or m["sid"] != sid:
        raise TeamError("你不是这个团队的成员，或身份与登记对不上", "TEAM_MEMBER_NOT_FOUND")
    return {"role": "member", "name": name, "sid": sid}


def _event(board, kind, actor, task=None, text=None, member=None):
    """记一条操作流水。有事件必有变化：板的 rev（等的人看它）与流水 seq 一起 +1。
    流水环形保留最近 EVENTS_MAX 条。member：事件涉及的那个成员（系统事件用——岗位
    就位、没就位成；成员自己动的时候 actor 就是它，不必再带）。"""
    board["rev"] += 1
    board["seq"] += 1
    ev = {"seq": board["seq"], "at": _T.now_ms(), "kind": kind, "actor": actor["name"]}
    if task:
        ev["task"] = task
    if text:
        ev["text"] = _T.clip_text(text, _T.EVENT_TEXT_MAX)
    if member:
        ev["member"] = member
    board["events"].append(ev)
    over = len(board["events"]) - _T.EVENTS_MAX
    if over > 0:
        del board["events"][:over]


def _event_text(action, task):
    """流水摘要：面板的流水区给人看的一句话。"""
    if action == "claim":
        return "由 %s 认领" % task["owner"]
    if action == "complete":
        return _T.clip_text(task["result"], 120) or "已完成"
    if action == "release":
        return "放回待认领"
    if action == "reopen":
        return "重新打开"
    if action == "reassign":
        return "指派给 %s" % (task["owner"] or "（取消指派）")
    if action == "delete":
        return "已删除"
    return ""


# ---- 读 ----

def find_member(root_sid, sid):
    """某会话是不是这块板的成员；是就返回成员登记，否则 None。"""
    for m in _S.load(root_sid)["members"]:
        if m["sid"] == str(sid):
            return m
    return None


def get(root_sid, caller, task_id):
    board = _S.load(root_sid)
    _authorize(board, caller)
    cur = _find(board, str(task_id or "").strip())
    if cur is None:
        raise TeamError("任务 %s 不存在" % task_id, "TEAM_TASK_NOT_FOUND")
    if cur["status"] == "deleted":
        raise TeamError("任务 %s 已删除" % task_id, "TEAM_TASK_DELETED")
    return _G.task_view(cur, board["tasks"])


def list_tasks(root_sid, caller, status=None, owner=None, unowned=None, ready=None,
               cursor=0, limit=50):
    """列任务（不含已删除）。owner 与 unowned 不能同时给；分页 cursor + limit(1~100)。"""
    board = _S.load(root_sid)
    _authorize(board, caller)
    if owner is not None and unowned is not None:
        raise TeamError("owner 与 unowned 不能同时给", "TEAM_INVALID_ARGUMENT")
    if status is not None and status not in _T.STATUSES[:-1]:
        raise TeamError("status 只能是 pending / in_progress / completed", "TEAM_INVALID_ARGUMENT")
    try:
        cursor = 0 if cursor is None else int(cursor)
        limit = 50 if limit is None else int(limit)
    except (TypeError, ValueError):
        raise TeamError("cursor / limit 必须是整数", "TEAM_INVALID_ARGUMENT")
    if cursor < 0 or not 1 <= limit <= 100:
        raise TeamError("cursor 不能为负，limit 是 1~100", "TEAM_INVALID_ARGUMENT")
    tasks = board["tasks"]
    out = []
    for t in tasks:
        if t["status"] == "deleted":
            continue
        if status is not None and t["status"] != status:
            continue
        if owner is not None and (t["owner"] or "") != str(owner).strip():
            continue
        if unowned is not None and (t["owner"] is None) != bool(unowned):
            continue
        v = _G.task_view(t, tasks)
        if ready is not None and v["ready"] != bool(ready):
            continue
        out.append(v)
    page = out[cursor:cursor + limit]
    res = {"tasks": page, "unreviewed": _G.unreviewed_count(tasks)}
    if cursor + limit < len(out):
        res["next_cursor"] = cursor + limit
    return res


def summary(board):
    tasks = board["tasks"]
    live = [t for t in tasks if t["status"] != "deleted"]
    return {"total": len(live),
            "pending": sum(1 for t in live if t["status"] == "pending"),
            "in_progress": sum(1 for t in live if t["status"] == "in_progress"),
            "completed": sum(1 for t in live if t["status"] == "completed"),
            "unreviewed": _G.unreviewed_count(tasks)}


def overview(root_sid):
    """整块板给面板（只读）：任务视图、成员登记、流水、计数。不认调用者——
    前端只看，改板只能走工具。板还不存在时给一块空板，面板照常渲染「暂无」。"""
    board = _S.load(root_sid)
    tasks = board["tasks"]
    return {"root_sid": board["root_sid"], "rev": board["rev"], "seq": board["seq"],
            "tasks": [_G.task_view(t, tasks) for t in tasks if t["status"] != "deleted"],
            "members": [dict(m) for m in board["members"]],
            "events": list(board["events"][-60:]),
            "summary": summary(board)}


def changes_since(root_sid, since_seq):
    """seq 比给定值新的流水，连同板当前的 rev / seq（team_wait 长轮询每次比这个）。"""
    board = _S.load(root_sid)
    try:
        since = int(since_seq or 0)
    except (TypeError, ValueError):
        since = 0
    return {"rev": board["rev"], "seq": board["seq"],
            "events": [e for e in board["events"] if e["seq"] > since]}


# ---- 写 ----

def create(root_sid, caller, subject, description, blocked_by=None, write_scopes=None,
           archetype=None):
    def _fn(board):
        actor = _authorize(board, caller)
        if len(_live(board)) >= _T.MAX_TASKS:
            raise TeamError("任务板已满（%d 条未删除任务）" % _T.MAX_TASKS, "TEAM_TASK_LIMIT")
        tid = "task-%d" % board["next_task_number"]
        if _find(board, tid) is not None:
            raise TeamError("任务编号已用尽", "TEAM_TASK_LIMIT")
        try:
            arch = _A.clean_archetype(archetype)
        except ValueError as e:
            raise TeamError(str(e), "TEAM_INVALID_ARGUMENT")
        task = _T.new_task(
            tid,
            _T.clean_text(subject, "subject（任务标题）", _T.SUBJECT_MAX),
            _T.clean_text(description, "description（任务说明）", _T.DESCRIPTION_MAX),
            _G.check_dependencies(blocked_by, board["tasks"]),
            _T.clean_scopes(write_scopes), arch)
        _G.assert_graph(board["tasks"], task)
        board["next_task_number"] += 1
        board["tasks"].append(task)
        _event(board, "create", actor, task=tid, text=task["subject"])
        return _G.task_view(task, board["tasks"])
    return _S.transact(root_sid, _fn)


def update(root_sid, caller, task_id, expected_revision, action,
           subject=_UNSET, description=_UNSET, blocked_by=_UNSET, write_scopes=_UNSET,
           owner=_UNSET, result=_UNSET):
    """比较并交换地改一个任务。八个动作里哪些字段有意义见 ARCHETYPES 旁的
    工具说明；没给的字段不动。"""
    # 在外层归一：内层的 _fn 只读它。内层若给它赋值，Python 会把它当成内层的
    # 局部变量，赋值前读取就是 UnboundLocalError
    task_id = str(task_id or "").strip()

    def _fn(board):
        actor = _authorize(board, caller)
        if action not in _T.ACTIONS:
            raise TeamError("不支持的动作 %r（可选：%s）" % (action, "、".join(_T.ACTIONS)),
                            "TEAM_INVALID_ARGUMENT")
        cur = _current(board, task_id, expected_revision)
        lead = actor["role"] == "lead"
        is_owner = cur["owner"] is not None and cur["owner"] == actor["name"]

        def _need_owner():
            if not (lead or is_owner):
                raise TeamError("只有任务的负责人或团队负责人能做这个操作",
                                "TEAM_TASK_UNAUTHORIZED")

        if action in _T.LEAD_ONLY_ACTIONS and not lead:
            raise TeamError("只有团队负责人能做这个操作", "TEAM_LEAD_REQUIRED")
        now = _T.now_ms()

        if action == "claim":
            if cur["owner"] == actor["name"] and cur["status"] == "in_progress":
                return _G.task_view(cur, board["tasks"])       # 幂等：不改 revision、不记流水
            if cur["owner"] is not None and cur["owner"] != actor["name"]:
                raise TeamError("任务 %s 已被 %s 认领" % (task_id, cur["owner"]),
                                "TEAM_TASK_ALREADY_CLAIMED", {"task_id": task_id})
            if cur["status"] != "pending" or not _G.task_ready(board["tasks"], cur):
                raise TeamError("任务 %s 现在不能认领（状态 %s，依赖未全部完成）"
                                % (task_id, cur["status"]), "TEAM_TASK_BLOCKED",
                                {"task_id": task_id, "status": cur["status"],
                                 "blocked_by": list(cur["blocked_by"])})
            nxt = dict(cur, status="in_progress", owner=actor["name"],
                       started_at=now, result="", completed_at=0)
        elif action == "release":
            _need_owner()
            if cur["status"] != "in_progress":
                raise TeamError("只有进行中的任务能放回", "TEAM_TASK_INVALID_TRANSITION")
            nxt = dict(cur, status="pending", owner=None, started_at=0)
        elif action == "edit":
            _need_owner()
            if subject is _UNSET and description is _UNSET and write_scopes is _UNSET:
                raise TeamError("edit 至少要给 subject / description / write_scopes 之一",
                                "TEAM_INVALID_ARGUMENT")
            nxt = dict(cur)
            if subject is not _UNSET:
                nxt["subject"] = _T.clean_text(subject, "subject（任务标题）", _T.SUBJECT_MAX)
            if description is not _UNSET:
                nxt["description"] = _T.clean_text(description, "description（任务说明）",
                                                   _T.DESCRIPTION_MAX)
            if write_scopes is not _UNSET:
                nxt["write_scopes"] = _T.clean_scopes(write_scopes)
        elif action == "set_dependencies":
            _need_owner()
            if blocked_by is _UNSET:
                raise TeamError("set_dependencies 必须给 blocked_by", "TEAM_INVALID_ARGUMENT")
            nxt = dict(cur, blocked_by=_G.check_dependencies(blocked_by, board["tasks"],
                                                             self_id=task_id))
        elif action == "complete":
            _need_owner()
            if cur["status"] != "in_progress":
                raise TeamError("只有进行中的任务能完成", "TEAM_TASK_INVALID_TRANSITION")
            nxt = dict(cur, status="completed", completed_at=now)
            if result is not _UNSET and result is not None:
                nxt["result"] = _T.clip_text(result, _T.RESULT_MAX)
        elif action == "reopen":
            _need_owner()
            if cur["status"] != "completed":
                raise TeamError("只有已完成的任务能重新打开", "TEAM_TASK_INVALID_TRANSITION")
            nxt = dict(cur, status="pending", owner=None, result="", started_at=0,
                       completed_at=0)
        elif action == "reassign":
            _check_in_play(cur)
            if owner is _UNSET or owner is None or not str(owner).strip():
                nxt = dict(cur, status="pending", owner=None, started_at=0)   # 不给 = 取消指派
            else:
                name = str(owner).strip()
                if name.lower() == _T.LEAD:
                    name = _T.LEAD
                elif _member(board, name) is None:
                    raise TeamError("成员 %s 不存在（team_spawn 拉起的成员才算）" % name,
                                    "TEAM_MEMBER_NOT_FOUND", {"member": name})
                _check_ready(board, cur)
                nxt = dict(cur, status="in_progress", owner=name, started_at=now)
        elif action == "delete":
            _need_owner()
            dep = next((t for t in board["tasks"]
                        if t["status"] != "deleted" and t["id"] != task_id
                        and task_id in t["blocked_by"]), None)
            if dep is not None:
                raise TeamError("任务 %s 还被 %s 依赖，先改掉那边的依赖再删"
                                % (task_id, dep["id"]), "TEAM_TASK_HAS_DEPENDENTS",
                                {"task_id": task_id, "dependent": dep["id"]})
            nxt = dict(cur, status="deleted")
        else:   # 上面已经校验过动作名，走不到这里；留着防以后加动作漏写分支
            raise TeamError("不支持的动作 %r" % action, "TEAM_INVALID_ARGUMENT")

        nxt["revision"] = cur["revision"] + 1
        _G.assert_graph(board["tasks"], nxt)
        board["tasks"][board["tasks"].index(cur)] = nxt
        _event(board, action, actor, task=task_id, text=_event_text(action, nxt))
        return _G.task_view(nxt, board["tasks"])
    return _S.transact(root_sid, _fn)


def _current(board, task_id, expected_revision):
    """改任务之前先把它找出来并核对：在不在、调用方拿的 revision 是不是整数、旧没旧、
    删没删。先后顺序就是报错的优先级，别处要「先看一眼能不能改」也走这里。"""
    cur = _find(board, task_id)
    if cur is None:
        raise TeamError("任务 %s 不存在" % (task_id or "?"), "TEAM_TASK_NOT_FOUND")
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
        raise TeamError("expected_revision 必须是整数（改之前先 team_task_get 拿当前 revision）",
                        "TEAM_INVALID_ARGUMENT")
    if cur["revision"] != expected_revision:
        raise TeamError(
            "任务 %s 已被别人改过：你拿的是 revision %s，现在是 %d——重新读取后再改"
            % (task_id, expected_revision, cur["revision"]),
            "TEAM_TASK_STALE_REVISION",
            {"task_id": task_id, "current_revision": cur["revision"]})
    if cur["status"] == "deleted":
        raise TeamError("任务 %s 已删除" % task_id, "TEAM_TASK_DELETED")
    return cur


def _check_in_play(cur):
    if cur["status"] not in ("pending", "in_progress"):
        raise TeamError("只有待处理或进行中的任务能重新指派", "TEAM_TASK_INVALID_TRANSITION")


def _check_ready(board, cur):
    if not _G.task_ready(board["tasks"], cur):
        raise TeamError("任务 %s 的依赖还没全部完成，不能指派" % cur["id"], "TEAM_TASK_BLOCKED",
                        {"task_id": cur["id"]})


def check_assignable(root_sid, caller, task_id, expected_revision):
    """把任务指派给成员之前先看一眼能不能成：_current 的那几条，加上任务还在局里（待处理
    或进行中）、依赖齐了。条件与 update 的 reassign 分支是同一组函数，所以这里过了指派
    就成。返回任务的当前视图。给「指派之前先要做事」的调用方用——岗位没有成员时得先把
    成员建起来，建完才发现指派不了，成员就被白叫起来了。"""
    board = _S.load(root_sid)
    _authorize(board, caller)
    cur = _current(board, str(task_id or "").strip(), expected_revision)
    _check_in_play(cur)
    _check_ready(board, cur)
    return _G.task_view(cur, board["tasks"])


def report(root_sid, caller, task_id, text):
    """成员汇报：记一条流水并挂到任务的 reports 上。任务状态不变、revision 不增
    ——汇报是附注，不是任务状态的变更；等结果的 Lead 靠流水 seq 被唤醒。"""
    def _fn(board):
        actor = _authorize(board, caller)
        cur = _find(board, str(task_id or "").strip())
        if cur is None:
            raise TeamError("任务 %s 不存在" % (task_id or "?"), "TEAM_TASK_NOT_FOUND")
        if cur["status"] == "deleted":
            raise TeamError("任务 %s 已删除" % task_id, "TEAM_TASK_DELETED")
        body = _T.clip_text(text, _T.REPORT_MAX)
        if not body:
            raise TeamError("汇报内容不能为空", "TEAM_INVALID_ARGUMENT")
        now = _T.now_ms()
        cur["reports"] = (cur.get("reports") or [])[-(_T.REPORTS_MAX - 1):] + [
            {"at": now, "by": actor["name"], "text": body}]
        _event(board, "report", actor, task=cur["id"], text=body)
        return {"task": cur["id"], "seq": board["seq"], "at": now}
    return _S.transact(root_sid, _fn)


# ---- 成员登记 ----

def suggest_name(board, archetype):
    """自动取名：<原型>#<序号>，从 1 起找第一个没被占用的。"""
    base = archetype or "member"
    n = 1
    while _member(board, "%s#%d" % (base, n)) is not None:
        n += 1
    return "%s#%d" % (base, n)


def add_member(root_sid, caller, sid, archetype=None, name=None, post=None, reserved=()):
    """登记一个成员（仅 Lead）。name 不给就按原型自动取。会话的拉起在
    team_routes 里做——这里只管账本，先登记拿到名字，拉起失败再 remove_member。
    post：让它占编队里的某个岗位（席位成员，成员名就是岗位名）；一个岗位只有一个
    席位。reserved：编队里的岗位名，临时成员不许用——席位名被临时成员占了，
    用户 @ 这个岗位时只能报错。"""
    def _fn(board):
        actor = _authorize(board, caller)
        if actor["role"] != "lead":
            raise TeamError("只有团队负责人能拉起成员", "TEAM_LEAD_REQUIRED")
        try:
            arch = _A.clean_archetype(archetype)
        except ValueError as e:
            raise TeamError(str(e), "TEAM_INVALID_ARGUMENT")
        nm = _T.clean_name(name) if (name is not None and str(name).strip()) \
            else suggest_name(board, arch)
        if _member(board, nm) is not None:
            raise TeamError("成员名已被占用：%s" % nm, "TEAM_NAME_TAKEN")
        if post is None and nm in reserved:
            raise TeamError("「%s」是编队里的岗位名，留给岗位成员用——临时成员换个名字"
                            % nm, "TEAM_NAME_RESERVED", {"member": nm})
        if post is not None and any(m.get("post") == post for m in board["members"]):
            raise TeamError("这个岗位已经有成员了", "TEAM_POST_TAKEN", {"post": post})
        if any(m["sid"] == str(sid) for m in board["members"]):
            raise TeamError("这个会话已经是团队成员了", "TEAM_NAME_TAKEN")
        if len(board["members"]) >= _T.MAX_MEMBERS:
            raise TeamError("成员登记已满（%d）：先删掉不再需要的成员会话" % _T.MAX_MEMBERS,
                            "TEAM_MEMBER_LIMIT")
        m = _T.new_member(nm, sid, arch, post=post)
        board["members"].append(m)
        _event(board, "spawn", actor, text="%s（%s）" % (nm, arch or "通用"))
        return dict(m)
    return _S.transact(root_sid, _fn)


def member_on_post(board, post_id):
    """占着某个岗位的成员登记；没人占返回 None。"""
    pid = str(post_id or "")
    if not pid:
        return None
    return next((m for m in board["members"] if m.get("post") == pid), None)


def note(root_sid, kind, text, member=None, task=None, actor="system"):
    """记一条不是「谁改了任务」的流水：系统事件（岗位就位、没就位成、岗位自动接了
    任务）、用户直达（actor 是 user）、成员答复用户（actor 是那个成员的名字）。不改任何
    任务——只推进流水，面板的动态里看得见；负责人 team_wait 时读得到的是除用户直达
    以外的（那句话不是对它说的，不推给它）。task：事件说的是哪个任务（带了它，
    team_wait 的返回里才有这个任务的现状）。"""
    def _fn(board):
        _event(board, kind, {"name": str(actor or "system")}, task=task, text=text, member=member)
    return _S.transact(root_sid, _fn)


def member_named(root_sid, name):
    """按名字查成员登记；没有返回 None。"""
    return _member(_S.load(root_sid), str(name or "").strip())


def remove_member(root_sid, name):
    """成员会话被删时调：撤登记，它名下进行中的任务回到待认领（见模块说明）。"""
    def _fn(board):
        before = len(board["members"])
        board["members"] = [m for m in board["members"] if m["name"] != name]
        if len(board["members"]) == before:
            return False
        for i, t in enumerate(board["tasks"]):
            if t["owner"] == name and t["status"] == "in_progress":
                board["tasks"][i] = dict(t, status="pending", owner=None, started_at=0,
                                         revision=t["revision"] + 1)
        _event(board, "member_removed", {"name": "system"}, text=name)
        return True
    return _S.transact(root_sid, _fn)
