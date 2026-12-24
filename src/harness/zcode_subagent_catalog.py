# -*- coding: utf-8 -*-
"""基座的子代理目录：向 app-server 问 session/subagents，归一成投影认得的样子。只读、不落盘。

为什么另开一路：会话库给得出派发、回执、通知和过程内容，但「此刻在不在跑、是哪一种在跑、上一代运行时留下的
算什么」只有基座自己知道——判据是它内存里的任务登记表和运行时投影，不落盘，只能问。库里的「在跑」是从持久
事实加进程活性推出来的，运行时被回收后重建（进程还活着、登记表空了）时推不准：停在半路的子代理会被子会话
最后一条回复带成完成。所以这两样以目录为准，库里的事实负责名字、轮数、结论原文这些它更全的东西。

问回来的形状（协议的严格 schema，多一个键都会被拒）：
    请求  {sessionId, endedCursor?, endedLimit?}      已结束的一页最多 100 条，缺省 20
    结果  {revision, childSessionIds[], running[], ended:{total, items[], nextCursor?}}
在跑的 status 是 running / waiting / blocked（停在半路等自己的后台工作也报 running），已结束的是 success /
failed / cancelled / lost。每项带 childSessionId、agentId（可缺）、toolCallId（可缺）、subagentType、title。
revision 是会话状态的修订号，子代理起停不改它——不能拿它判目录变没变。没有「目录变了」的通知：子代理的
起停与后台任务状态只以事件的形式经过父会话的事件流（session.updated，不落库），什么时候来问由调用方按节流定。

拿不到分两种，调用方的处置不同：这版基座没有这个方法（unsupported，换客户端之前不用再问）；一时拿不到
（超时、进程退出、会话不在库里、回来的形状不对——unavailable）。骨架对不上整份不用：半份目录当权威，比没有
更坏；单项里用不上的只跳过它（代理号合不上本工程认的形态），可选字段类型不对当它没有。
"""
import logging
import time

from .subagent_projection import _looks_id
from .zcode_subagents import agent_id_of

log = logging.getLogger(__name__)

METHOD = "session/subagents"
TIMEOUT_S = 1.5            # 一次请求最多等多久：它排在基座的普通请求队列里，等久了拖慢 /agents 那一拍
PAGE = 100                 # 已结束的一页取多少（基座的上限）
MAX_PAGES = 5              # 最多翻几页：只为把这一拍要裁定的条目取全，不为把历史翻完
BUDGET_S = 1.0             # 翻页总共最多花这么久才去取下一页：这一路持着读模型的锁，/agents 那一拍在等
UNSUPPORTED = -32601       # 基座回「没有这个方法」
RUNNING = ("running", "waiting", "blocked")
ENDED = ("success", "failed", "cancelled", "lost")
_MAX_BRIEF = 200


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _opt_str(v):
    return v.strip() if isinstance(v, str) and v.strip() else None


def _item(it, statuses):
    """目录里的一项 → (归一后的行, 骨架对不对)。骨架不对整页作废；行是 None 表示这一项用不上、跳过它。
    代理号没给时从子会话号上剥（子会话号是 sess_subagent_ 加代理号）。"""
    if (not isinstance(it, dict) or it.get("status") not in statuses):
        return None, False
    child = _opt_str(it.get("childSessionId"))
    if child is None:
        return None, False
    aid = _opt_str(it.get("agentId")) or agent_id_of(child)
    if not _looks_id(aid):
        return None, True
    return {"aid": aid, "child": child, "status": it["status"],
            "tid": _opt_str(it.get("toolCallId")) or ""}, True


def _page(res):
    """一次请求的结果 → {"running": [行], "ended": [行], "next": 下一页游标或空}；骨架不对回 None。"""
    if not isinstance(res, dict):
        return None
    run, ended = res.get("running"), res.get("ended")
    if (not _is_int(res.get("revision")) or not isinstance(res.get("childSessionIds"), list)
            or not isinstance(run, list) or not isinstance(ended, dict)):
        return None
    rows = []
    for it in run:
        row, ok = _item(it, RUNNING)
        if not ok:
            return None
        if row is not None:
            rows.append(row)
    if not _is_int(ended.get("total")) or not isinstance(ended.get("items"), list):
        return None
    out = []
    for it in ended["items"]:
        row, ok = _item(it, ENDED)
        if not ok:
            return None
        if row is None:
            continue
        at, brief = it.get("endedAt"), it.get("summary")
        out.append(dict(row, doneAt=at if _is_int(at) else 0,
                        brief=(brief if isinstance(brief, str) else "")[:_MAX_BRIEF]))
    return {"running": rows, "ended": out, "next": _opt_str(ended.get("nextCursor")) or ""}


def _merge(pages):
    """几页合成一份目录。同一个代理既在已结束的又在在跑的里（翻页之间它被续上了）：按在跑算。"""
    cat = {"at": int(time.time() * 1000), "running": {}, "ended": {}, "by_tool": {},
           "complete": not pages[-1]["next"]}
    for pg in pages:
        for row in pg["ended"]:
            cat["ended"].setdefault(row["aid"], row)
        for row in pg["running"]:
            cat["ended"].pop(row["aid"], None)
            cat["running"][row["aid"]] = row
    for aid, row in list(cat["running"].items()) + list(cat["ended"].items()):
        if row["tid"]:
            cat["by_tool"].setdefault(row["tid"], aid)
    return cat


def _covered(cat, need):
    """这一拍要裁定的条目是不是都已经在目录里了。"""
    if not need:
        return True
    have = set(cat["running"]) | set(cat["ended"])
    return not ((need.get("tids") or set()) - set(cat["by_tool"])
                or (need.get("aids") or set()) - have)


def _why(e):
    return "unsupported" if getattr(e, "code", None) == UNSUPPORTED else "unavailable"


def fetch(client, session_id, need=None):
    """问基座要这条会话的子代理目录。返回 (目录, 结果)：拿不到时目录是 None、结果是 unsupported 或
    unavailable。need 是这一拍必须裁定到的调用号与代理号（{"tids", "aids"}）：已结束的分页里还没覆盖到
    它们就接着翻；覆盖到了、翻完了、到上限、或者前面的页已经花完了时间就停。停下来的时候 complete 是假，
    没覆盖到的条目这一拍没有目录可依（跳回只凭库判），下一拍接着翻。

    目录：{"at": 取回时刻, "running": {代理号: {tid, child, status}},
           "ended": {代理号: {tid, child, status, doneAt, brief}}, "by_tool": {调用号: 代理号},
           "complete": 已结束的是否取全}。"""
    started = time.monotonic()
    pages = []
    for _ in range(MAX_PAGES):
        if pages and time.monotonic() - started >= BUDGET_S:
            break
        params = {"sessionId": session_id, "endedLimit": PAGE}
        if pages and pages[-1]["next"]:
            params["endedCursor"] = pages[-1]["next"]
        try:
            res = client.call(METHOD, params, timeout=TIMEOUT_S)
        except Exception as e:
            return None, _why(e)
        pg = _page(res)
        if pg is None:
            log.warning("基座回的子代理目录骨架对不上，这一份不用 sid=%s", session_id)
            return None, "unavailable"
        pages.append(pg)
        if not pg["next"] or _covered(_merge(pages), need):
            break
    return _merge(pages), "ok"


def key(cat):
    """目录里会影响投影的那部分，给缓存签名用：只看内容，不看取回时刻。没有目录是 None。"""
    if not cat:
        return None
    return (tuple(sorted((a, r["status"]) for a, r in cat["running"].items())),
            tuple(sorted((a, r["status"], r["doneAt"], r["brief"]) for a, r in cat["ended"].items())),
            tuple(sorted(cat["by_tool"].items())), cat["complete"])
