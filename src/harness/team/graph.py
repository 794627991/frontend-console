# -*- coding: utf-8 -*-
"""任务板的纯推导：依赖图校验、就绪、写范围冲突、审核进度、任务视图。

全部是纯函数（吃任务列表，吐结论或抛 TeamError），不碰文件、不认调用者。
对位 DSH 的 task-graph.ts 与 task-view.ts。
"""
import re

from .types import TeamError


def _find(tasks, task_id):
    for t in tasks:
        if t["id"] == task_id:
            return t
    return None


def scopes_overlap(left, right):
    """两个写范围是否重叠：相同，或一个是另一个的下级路径。"""
    return (left == right or left.startswith(right + "/")
            or right.startswith(left + "/"))


def task_ready(tasks, task):
    """所有依赖都已完成。依赖指向的任务不在了按未完成算（图校验会拦住这种板）。"""
    for tid in task["blocked_by"]:
        t = _find(tasks, tid)
        if t is None or t["status"] != "completed":
            return False
    return True


def write_scope_warnings(tasks, task):
    """与其它进行中任务的写范围重叠。只提示，不拦——照 DSH：Bash、格式化工具、
    代码生成器都能绕过，靠 Lead 自己检查最终 diff。"""
    out = []
    scopes = task["write_scopes"]
    if not scopes:
        return out
    for other in tasks:
        if other["id"] == task["id"] or other["status"] != "in_progress":
            continue
        if any(scopes_overlap(a, b) for a in scopes for b in other["write_scopes"]):
            out.append("写范围与 %s 重叠" % other["id"])
    return out


def check_dependencies(blockers, tasks, self_id=None):
    """依赖列表逐项校验并去重（保持先后）：自引用 → 依赖成环；重复 → 参数错；
    指向不存在或已删除的任务 → 任务不存在。"""
    seen, out = set(), []
    for raw in (blockers or []):
        tid = str(raw or "").strip()
        if self_id is not None and tid == self_id:
            raise TeamError("任务不能依赖自己（%s）" % tid, "TEAM_TASK_DEPENDENCY_CYCLE")
        if tid in seen:
            raise TeamError("依赖重复：%s" % tid, "TEAM_INVALID_ARGUMENT")
        t = _find(tasks, tid)
        if t is None or t["status"] == "deleted":
            raise TeamError("依赖的任务 %s 不存在（或已删除）" % tid, "TEAM_TASK_NOT_FOUND")
        seen.add(tid)
        out.append(tid)
    return out


def _assert_acyclic(live, by_id):
    """迭代式三色标记找环。递归版在 256 条任务的深链上会顶到解释器的递归上限。"""
    color = {t["id"]: 0 for t in live}      # 0 未访问 / 1 在当前路径上 / 2 已定
    for start in by_id:
        if color[start] != 0:
            continue
        color[start] = 1
        stack = [(start, iter(by_id[start]["blocked_by"]))]
        while stack:
            node, it = stack[-1]
            advanced = False
            for nxt in it:
                if color[nxt] == 1:
                    raise TeamError("任务依赖成环（经过 %s → %s）" % (node, nxt),
                                    "TEAM_TASK_DEPENDENCY_CYCLE")
                if color[nxt] == 0:
                    color[nxt] = 1
                    stack.append((nxt, iter(by_id[nxt]["blocked_by"])))
                    advanced = True
                    break
            if not advanced:
                color[node] = 2
                stack.pop()


def assert_graph(tasks, candidate):
    """全量重扫整张依赖图，不是只验这次改动涉及的边。candidate 是将要写入的那条
    任务（替换同 id 的旧版本后一起验）。"""
    merged = [t for t in tasks if t["id"] != candidate["id"]] + [candidate]
    assert_graph_all(merged)


def assert_graph_all(tasks):
    """整张依赖图逐条验：自引用 / 依赖重复 / 依赖不存在，再找环。已删除的任务
    不参与（它的墓碑留着，边不算数）。任务板上限 256，全量重扫的代价可以忽略。"""
    live = [t for t in tasks if t["status"] != "deleted"]
    by_id = {t["id"]: t for t in live}
    for t in live:
        seen = set()
        for b in t["blocked_by"]:
            if b == t["id"]:
                raise TeamError("任务 %s 依赖自己" % t["id"], "TEAM_TASK_DEPENDENCY_CYCLE")
            if b in seen:
                raise TeamError("任务 %s 的依赖重复：%s" % (t["id"], b), "TEAM_INVALID_ARGUMENT")
            if b not in by_id:
                raise TeamError("任务 %s 依赖的 %s 不存在（或已删除）" % (t["id"], b),
                                "TEAM_TASK_NOT_FOUND")
            seen.add(b)
    _assert_acyclic(live, by_id)


def verdict_of(task):
    """审核类任务的结论：完成结论的首行是 PASS / FAIL（中文写法也认）。
    其它任务、或审核任务还没完成，返回空串。"""
    if task.get("archetype") != "reviewer" or task.get("status") != "completed":
        return ""
    text = str(task.get("result") or "").strip()
    if not text:
        return ""
    head = text.split("\n", 1)[0].lstrip("*#> \t").lower()
    # 先判 fail：「FAIL：某某情况通过不了」里两个词都有，否定结论优先
    if re.match(r"(fail\b|不通过|未通过|驳回)", head):
        return "fail"
    if re.match(r"(pass\b|通过)", head):
        return "pass"
    return ""


def review_state(tasks, task):
    """一个任务的审核进度：谁在审它（审核任务 = archetype 为 reviewer 且依赖里
    有它的任务）。返回 {"review": 状态, "review_task": 审核任务 id 或 None}。
      none      还没有审核任务
      waiting   有审核任务，但还没审完
      pass/fail 审核结论
      done      审完了，但结论没写 PASS / FAIL"""
    reviews = [t for t in tasks
               if t.get("archetype") == "reviewer" and t["status"] != "deleted"
               and task["id"] in t["blocked_by"]]
    if not reviews:
        return {"review": "none", "review_task": None}
    waiting = [t for t in reviews if t["status"] != "completed"]
    if waiting:
        return {"review": "waiting", "review_task": waiting[0]["id"]}
    done = reviews[-1]
    return {"review": verdict_of(done) or "done", "review_task": done["id"]}


def unreviewed_count(tasks):
    """已完成、却还没有审完的任务数（审核任务自己不算）。面板上的
    「N 个任务未审核」与 Lead 清单里的提醒都从这里来。"""
    n = 0
    for t in tasks:
        if t["status"] != "completed" or t.get("archetype") == "reviewer":
            continue
        if review_state(tasks, t)["review"] in ("none", "waiting"):
            n += 1
    return n


def task_view(task, tasks):
    """给工具与前端的派生视图：任务的全部字段 + ready / write_scope_warnings /
    verdict / review。模型看到的 owner 是名字（板上存的就是名字），没有会话 sid。"""
    v = dict(task)
    v["ready"] = task["status"] == "pending" and task_ready(tasks, task)
    v["write_scope_warnings"] = write_scope_warnings(tasks, task)
    v["verdict"] = verdict_of(task)
    v["review"] = review_state(tasks, task)["review"]
    return v
