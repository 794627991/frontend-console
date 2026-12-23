# -*- coding: utf-8 -*-
"""Agent Teams 给模型用的工具：定义、按角色裁剪、结果紧凑化。

不自带进程：挂在每个会话都有的 harness MCP server 里（ask_mcp.py，原本只
提供交互式提问 ask_user）。不另起进程的理由有两条——每会话少一个 Python
进程；src/main.py 不必再登记一个子进程入口（组装根守卫只许缩小）。工具名
因此是 mcp__harness__team_task_create 这种形态。

身份不在这里判：server 只按 HARNESS_TEAM_ROLE 决定列哪些工具（Lead 版 /
成员版），真正的鉴权在后端——请求带着这个 server 所属会话的 sid，后端按
「它是团队负责人还是登记在册的成员」放行。

本模块顶层只有标准库，不 import 工程：后端地址、会话 sid、HTTP 发送函数都由
ask_mcp 在调用时传入，所以可以脱开整个后端单独测。
"""
import copy
import json
import time

WAIT_MAX = 900            # team_wait 单次最长等多少秒（15 分钟，同 ask_user）
WAIT_DEFAULT = 600
POLL_WAIT = 4             # 单次轮询请求最多挂多少秒——必须短于后端请求看门狗的
                          # 5 秒转储线（超过 15 秒的请求会被看门狗打断）
POLL_GAP = 0.2            # 两次请求之间的下限间隔（后端立刻就回时不许空转狂打）
# team_wait 向宿主声明的单次调用上限（毫秒），随工具定义的 _meta 交给宿主。宿主对
# MCP 工具的单次调用默认 30 秒就掐断，不声明的话「等成员」必死在中途。取 WAIT_MAX
# 再加首尾两次请求的超时余量；宿主认可的范围是 1 秒到 30 分钟，超出被截到上限。
WAIT_TIMEOUT_MS = (WAIT_MAX + 100) * 1000

_now = time.time         # 取当前时间。测试替换这一个名字来拨时钟——不动进程级的 time.time

_REQ = {"type": "string"}
_OPT_STR = {"type": "string"}


def _t(name, description, properties, required=(), meta=None):
    """一条工具定义。meta 是随 tools/list 原样交给宿主的 _meta——只有长等待的
    team_wait 用它声明超时，其余工具走宿主默认。"""
    tool = {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": list(required)}}
    if meta:
        tool["_meta"] = dict(meta)
    return tool


_TASK_FIELDS = {
    "subject": _OPT_STR,
    "description": _OPT_STR,
    "blocked_by": {"type": "array", "items": _REQ},
    "write_scopes": {"type": "array", "items": _REQ},
}

_LEAD_TOOLS = [
    # 审核任务的时机与说明要求（与负责人引导词里的「审核约定」同口径）
    _t("team_task_create",
       "在共享任务板上建一个任务（待认领、无负责人）。会产生代码改动的任务，建它的同时再建一条"
       "审核任务（archetype 填 reviewer，blocked_by 填那个任务，description 写明审什么、"
       "按什么标准、PASS / FAIL 各怎么判），审核通过前不要向用户交付。标了 archetype 的任务："
       "编队里有同原型、自动接任务的岗位时，它一就绪就被那个岗位接走，返回里 taken_by "
       "告诉你接走的是哪个岗位——不用再为它 team_spawn。",
       dict(_TASK_FIELDS, archetype={"type": "string", "enum": ["reviewer", "designer",
                                                                "explorer", "worker"]}),
       ("subject", "description")),
    _t("team_task_list",
       "列出共享任务（不含已删除的）：状态、负责人、是否就绪、revision、依赖、写范围冲突提示。"
       "用法是 list → get → 带当前 revision 改。",
       {"status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
        "owner": {"type": "string", "description": "只看某个负责人名下的；不能与 unowned 同用"},
        "unowned": {"type": "boolean", "description": "只看没有负责人的；不能与 owner 同用"},
        "ready": {"type": "boolean", "description": "按是否就绪筛"},
        "cursor": {"type": "integer", "description": "偏移，默认 0"},
        "limit": {"type": "integer", "description": "每页条数，1~100，默认 50"}}),
    _t("team_task_get",
       "读一个任务的完整说明与当前 revision。改任务、领任务之前先读它。",
       {"task_id": _REQ}, ("task_id",)),
    _t("team_task_update",
       "改一个任务。带上次读到的 revision，不一致会报 TEAM_TASK_STALE_REVISION（被别人先改了），"
       "重新 get 再来。action：claim 认领 / complete 完成（result 写结论）/ release 放回待认领 / "
       "reopen 重新打开 / edit 改说明或写范围 / set_dependencies 改依赖（给完整列表）/ "
       "reassign 指派或取消指派（只有你能用）/ delete 删除。",
       dict(_TASK_FIELDS, task_id=_REQ,
            expected_revision={"type": "integer", "description": "上次读到的 revision"},
            action={"type": "string", "enum": ["claim", "release", "edit", "set_dependencies",
                                               "complete", "reopen", "reassign", "delete"]},
            owner={"type": "string", "description": "reassign 用：成员名；不给 = 取消指派"},
            result={"type": "string", "description": "complete 用：做了什么、自测结果、遗留问题"}),
       ("task_id", "expected_revision", "action")),
    _t("team_spawn",
       "拉起一个团队成员（独立会话）去干活。brief 是给它的完整说明：目标、背景与约束、相关文件、"
       "验收标准——它看不到这段对话，上下文要给足。可以同时把几个任务指派给它：依赖还没完成的"
       "会列在 deferred（已告诉它先别做），等依赖完成后用 team_send 让它认领。"
       "post 点名编队里的岗位（用户配的角色，成员名就是岗位名）：它用岗位的原型与模型；岗位已经"
       "有成员时不要再用它建——派任务用 team_task_update 的 reassign，续话用 team_send。"
       "task_ids 点到的任务已经被岗位接走时报告 TEAM_TASK_TAKEN_BY_POST，不悄悄改派。"
       "同时最多 6 个成员在干活；成员共享同一个工作目录。",
       {"archetype": {"type": "string", "enum": ["reviewer", "designer", "explorer", "worker"],
                      "description": "成员原型（不点岗位时必填）：reviewer 只读审核 / designer 只出方案 / "
                                     "explorer 只读探查 / worker 实施"},
        "post": {"type": "string",
                 "description": "编队里的岗位名。给了就以岗位为准（原型、成员名、方案与模型）"},
        "brief": _OPT_STR,
        "task_ids": {"type": "array", "items": _REQ, "description": "一并指派给它的任务 id"},
        "name": {"type": "string", "description": "成员名，不给就按原型自动起；岗位名是保留的，临时成员不能用"},
        "model": {"type": "string",
                  "description": "成员用的模型，不给就跟编队 / 负责人的一样。岗位在编队里配了模型时不许给"
                                 "（那是用户定的）；没配时只能是你当前这个方案模型表里的"}},
       ("brief",)),
    _t("team_send",
       "给一个成员续话（它保留着上下文）：让它复审、追加指示、回答它的提问。"
       "它在忙时这条会排到它当前回合结束之后。",
       {"member": _REQ, "text": _OPT_STR}, ("member", "text")),
    _t("team_wait",
       "等成员：一直等到任务有变化或有新汇报（最长 timeout_s 秒），返回这期间发生的事和相关任务的"
       "现状（带完成结论与汇报）。派出成员后、给用户最终答复之前必须用它等齐。"
       "返回 closed 表示团队已经关闭，不要再调团队工具。",
       {"task_ids": {"type": "array", "items": _REQ,
                     "description": "只关心这几个任务；不给 = 全部"},
        "timeout_s": {"type": "integer", "description": "最长等多少秒（5~900，默认 600）"}},
       meta={"timeoutMs": WAIT_TIMEOUT_MS}),
]

_MEMBER_UPDATE_DESC = (
    "改一个任务。带上次读到的 revision，不一致会报 TEAM_TASK_STALE_REVISION（被别人先改了），"
    "重新 team_task_get 再来。action：claim 认领 / complete 完成（result 写结论：做了什么、"
    "自测结果、遗留问题；审核类任务首行必须是 PASS 或 FAIL）/ release 放回待认领 / "
    "reopen 重新打开 / edit 改说明或写范围 / set_dependencies 改依赖（给完整列表）/ delete 删除。")

_MEMBER_TOOLS = [
    _LEAD_TOOLS[0],
    _LEAD_TOOLS[1],
    _LEAD_TOOLS[2],
    _t("team_task_update", _MEMBER_UPDATE_DESC,
       dict(_TASK_FIELDS, task_id=_REQ,
            expected_revision={"type": "integer", "description": "上次读到的 revision"},
            action={"type": "string", "enum": ["claim", "release", "edit", "set_dependencies",
                                               "complete", "reopen", "delete"]},
            result={"type": "string", "description": "complete 用：做了什么、自测结果、遗留问题"}),
       ("task_id", "expected_revision", "action")),
    _t("team_report",
       "向团队负责人汇报：阶段性结论、遇到的阻塞、需要它拿主意的事。负责人可能正在等你，"
       "有结论就报，不要憋到最后。",
       {"task_id": _REQ, "text": _OPT_STR}, ("task_id", "text")),
]

_BY_NAME = {t["name"]: t for t in _LEAD_TOOLS}
_BY_NAME.update({t["name"]: t for t in _MEMBER_TOOLS})


def tools_for(role):
    """按角色给工具清单：lead 负责人版；member 成员版；其它（没开团队）不给。
    给的是深拷贝——工具定义是模块级的一份，拿到手的人改坏了会波及所有会话。"""
    src = _LEAD_TOOLS if role == "lead" else (_MEMBER_TOOLS if role == "member" else None)
    return copy.deepcopy(src) if src else []


def tool_names(role):
    return [t["name"] for t in tools_for(role)]


def is_team_tool(name):
    return name in _BY_NAME


# ---- 结果紧凑化：模型只看它要用的字段 ----

_LIST_KEYS = ("id", "revision", "subject", "status", "owner", "blocked_by", "ready",
              "archetype", "write_scope_warnings", "verdict", "review")
_FULL_KEYS = _LIST_KEYS + ("description", "result", "reports")
_WAIT_TASK_KEYS = _LIST_KEYS + ("result", "reports")     # 等来的任务带结论与汇报，不带说明全文


def _pick(d, keys):
    return {k: d[k] for k in keys if k in d}


def _strip(events):
    out = []
    for e in events:
        x = {k: e[k] for k in ("seq", "kind", "actor", "task", "text") if k in e}
        if e.get("member"):
            x["member"] = e["member"]
        out.append(x)
    return out


def _dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def compact(name, r):
    """把后端返回压成给模型看的文本。list 不带任务全文（省 token，要全文自己 get）。"""
    if not isinstance(r, dict):
        return json.dumps(r, ensure_ascii=False)
    if name == "team_task_list":
        out = {"tasks": [_pick(t, _LIST_KEYS) for t in r.get("tasks") or []],
               "unreviewed": r.get("unreviewed", 0)}
        if "next_cursor" in r:
            out["next_cursor"] = r["next_cursor"]
        return _dumps(out)
    if name in ("team_task_create", "team_task_get", "team_task_update"):
        out = _pick(r, _FULL_KEYS)
        if name == "team_task_create" and "taken_by" in r:
            out["taken_by"] = r["taken_by"]      # 建好就被岗位接走了：告诉负责人是谁
        return _dumps(out)
    if name == "team_wait":
        out = {"timeout": bool(r.get("timeout")), "seq": r.get("seq"),
               "events": _strip(r.get("events") or []),
               "tasks": [_pick(t, _WAIT_TASK_KEYS) for t in r.get("tasks") or []],
               "unreviewed": r.get("unreviewed", 0)}
        if r.get("closed"):
            out["closed"] = True      # 负责人把团队关了（或这个会话不再是负责人）
        return _dumps(out)
    keep = ("member", "sid", "archetype", "tasks", "deferred", "sent", "reclaimed",
            "note", "queued", "task", "seq")
    return _dumps({k: r[k] for k in keep if k in r})


def _result(text, is_error=False):
    r = {"content": [{"type": "text", "text": text}]}
    if is_error:
        r["isError"] = True
    return r


def _fail(r):
    code = r.get("code") or "TEAM_ERROR"
    return _result("失败（%s）：%s" % (code, r.get("err") or "未知原因"), is_error=True)


def _unreachable():
    return _result("无法连接前端控制台后端，团队工具暂时不可用。请如实告诉用户，不要编造任务板内容。",
                   is_error=True)


def clamp_timeout(value):
    try:
        return max(5, min(WAIT_MAX, int(value)))
    except (TypeError, ValueError):
        return WAIT_DEFAULT


def _wait(args, sid, post):
    """短轮询直到有事件或超时。单次请求只挂 POLL_WAIT 秒——后端看门狗会打断超过
    15 秒的请求，超时等待只能拆成一次次短请求。"""
    timeout = clamp_timeout(args.get("timeout_s", WAIT_DEFAULT))
    since = args.get("since_seq")
    task_ids = args.get("task_ids") if isinstance(args.get("task_ids"), list) else None
    deadline = _now() + timeout
    misses = 0
    while True:
        t0 = _now()
        r = post("/api/harness/team/poll",
                 {"sid": sid, "since_seq": since, "task_ids": task_ids, "wait_s": POLL_WAIT},
                 timeout=POLL_WAIT + 8)
        if r is None:
            misses += 1
            if misses >= 3:
                return _unreachable()
        elif not r.get("ok"):
            return _fail(r)
        else:
            misses = 0
            since = r.get("seq", since)
            if r.get("events") or r.get("closed"):
                return _result(compact("team_wait", r))
        left = deadline - _now()
        if left <= 0:
            if r is not None and r.get("ok"):
                return _result(compact("team_wait", dict(r, timeout=True)))
            return _result(_dumps({"timeout": True, "note": "等待期间后端不可达"}))
        # 后端的 poll 自己会挂到 wait_s 秒；它要是立刻就回了（异常路径、wait_s 被钳成
        # 0），这里补足一个下限间隔——否则到超时前这一圈会空转狂打后端
        spent = _now() - t0
        if spent < POLL_GAP:
            time.sleep(POLL_GAP - spent)


def call(name, args, sid, post):
    """工具分派。post(路径, 请求体, 超时秒) → 后端返回的 dict（连不上给 None）。"""
    args = args if isinstance(args, dict) else {}
    if name == "team_wait":
        return _wait(args, sid, post)
    r = post("/api/harness/team/call", {"sid": sid, "tool": name, "args": args}, timeout=20)
    if r is None:
        return _unreachable()
    if not r.get("ok"):
        return _fail(r)
    return _result(compact(name, r))
