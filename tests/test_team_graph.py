# -*- coding: utf-8 -*-
"""Agent Teams 任务板：依赖图与派生视图的纯函数。

对位 DSH 的 task-graph.ts / task-view.ts：依赖的四条拒绝规则（不存在 / 重复 /
自引用 / 成环）每次都全量重扫；就绪 = 依赖全部完成；写范围重叠只对进行中的
任务提示。另有本工程加的审核进度推导。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness.team import graph as G   # noqa: E402
from src.harness.team import types as T   # noqa: E402


def _t(tid, blockers=(), status="pending", **kw):
    d = T.new_task(tid, "标题", "说明", list(blockers), [], None, now=1)
    d["status"] = status
    d.update(kw)
    return d


# ---- 就绪 ----

def test_ready_needs_every_blocker_completed():
    a, b, c = _t("task-1"), _t("task-2"), _t("task-3", ["task-1", "task-2"])
    board = [a, b, c]
    assert G.task_ready(board, a) is True                  # 没有依赖 = 就绪
    assert G.task_ready(board, c) is False
    a["status"] = "completed"
    assert G.task_ready(board, c) is False                 # 只完成一个不够
    b["status"] = "completed"
    assert G.task_ready(board, c) is True


def test_ready_treats_missing_blocker_as_not_done():
    c = _t("task-3", ["task-9"])
    assert G.task_ready([c], c) is False


# ---- 依赖校验（check_dependencies）----

def test_check_dependencies_dedups_and_keeps_order():
    tasks = [_t("task-1"), _t("task-2")]
    assert G.check_dependencies(["task-2", "task-1"], tasks) == ["task-2", "task-1"]
    assert G.check_dependencies(None, tasks) == []


def test_check_dependencies_rejects_missing_and_deleted():
    tasks = [_t("task-1"), _t("task-2", status="deleted")]
    for bad in ("task-9", "task-2", ""):
        try:
            G.check_dependencies([bad], tasks)
        except T.TeamError as e:
            assert e.code == "TEAM_TASK_NOT_FOUND", (bad, e.code)
        else:
            raise AssertionError("应当拒绝：%r" % bad)


def test_check_dependencies_rejects_duplicate():
    try:
        G.check_dependencies(["task-1", "task-1"], [_t("task-1")])
    except T.TeamError as e:
        assert e.code == "TEAM_INVALID_ARGUMENT"
    else:
        raise AssertionError("重复依赖应当拒绝")


def test_check_dependencies_rejects_self_reference():
    try:
        G.check_dependencies(["task-1"], [_t("task-1")], self_id="task-1")
    except T.TeamError as e:
        assert e.code == "TEAM_TASK_DEPENDENCY_CYCLE"
    else:
        raise AssertionError("自引用应当拒绝")


# ---- 整图校验（assert_graph / assert_graph_all）----

def test_assert_graph_accepts_valid_chain():
    tasks = [_t("task-1"), _t("task-2", ["task-1"]), _t("task-3", ["task-2", "task-1"])]
    G.assert_graph_all(tasks)                               # 不抛即通过


def test_assert_graph_detects_two_node_cycle():
    tasks = [_t("task-1", ["task-2"]), _t("task-2", ["task-1"])]
    try:
        G.assert_graph_all(tasks)
    except T.TeamError as e:
        assert e.code == "TEAM_TASK_DEPENDENCY_CYCLE"
    else:
        raise AssertionError("两节点成环应当拒绝")


def test_assert_graph_detects_long_cycle_without_recursion():
    """256 条任务的深链，末端绕回起点：必须报成环，且不能顶到递归上限。"""
    n = 256
    tasks = [_t("task-%d" % i, ["task-%d" % (i - 1)] if i > 1 else []) for i in range(1, n + 1)]
    G.assert_graph_all(tasks)                               # 深链本身合法
    tasks[0] = _t("task-1", ["task-%d" % n])
    try:
        G.assert_graph_all(tasks)
    except T.TeamError as e:
        assert e.code == "TEAM_TASK_DEPENDENCY_CYCLE"
    else:
        raise AssertionError("长链成环应当拒绝")


def test_assert_graph_candidate_replaces_old_version():
    """改依赖时把「将要写入的那条」替换旧版本一起验：新版本成环才拒，旧版本的边不算。"""
    tasks = [_t("task-1", ["task-2"]), _t("task-2")]
    new2 = _t("task-2", ["task-1"])
    try:
        G.assert_graph(tasks, new2)
    except T.TeamError as e:
        assert e.code == "TEAM_TASK_DEPENDENCY_CYCLE"
    else:
        raise AssertionError("新版本成环应当拒绝")
    G.assert_graph(tasks, _t("task-2"))                     # 新版本去掉依赖 = 合法


def test_assert_graph_ignores_edges_of_deleted_tasks():
    """已删除的任务是墓碑：它自己的依赖边不算数（否则删任务会被自己的旧依赖卡住）。"""
    tasks = [_t("task-1", ["task-1"], status="deleted"), _t("task-2")]
    G.assert_graph_all(tasks)                               # 墓碑自引用不报
    tasks = [_t("task-1", ["task-1"]), _t("task-2")]
    try:
        G.assert_graph_all(tasks)
    except T.TeamError as e:
        assert e.code == "TEAM_TASK_DEPENDENCY_CYCLE"
    else:
        raise AssertionError("未删除的自引用应当拒绝")


def test_assert_graph_reports_missing_and_duplicate():
    try:
        G.assert_graph_all([_t("task-1", ["task-7"])])
    except T.TeamError as e:
        assert e.code == "TEAM_TASK_NOT_FOUND"
    else:
        raise AssertionError("依赖不存在应当拒绝")
    try:
        G.assert_graph_all([_t("task-1"), _t("task-2", ["task-1", "task-1"])])
    except T.TeamError as e:
        assert e.code == "TEAM_INVALID_ARGUMENT"
    else:
        raise AssertionError("依赖重复应当拒绝")


# ---- 写范围 ----

def test_scopes_overlap():
    assert G.scopes_overlap("src/a.py", "src/a.py")
    assert G.scopes_overlap("src", "src/a/b.py")
    assert G.scopes_overlap("src/a/b.py", "src")
    assert not G.scopes_overlap("src", "tests")
    assert not G.scopes_overlap("src/app", "src/app2")      # 前缀相同但不是下级路径


def test_write_scope_warnings_only_against_in_progress():
    a = _t("task-1", ["task-2"], status="in_progress", write_scopes=["src/x"])
    b = _t("task-2", status="pending", write_scopes=["src/x/y.py"])
    c = _t("task-3", status="in_progress", write_scopes=["tests"])
    assert G.write_scope_warnings([a, b, c], a) == []       # b 还没开工、c 范围不重叠
    b["status"] = "in_progress"
    assert G.write_scope_warnings([a, b, c], a) == ["写范围与 task-2 重叠"]
    assert G.write_scope_warnings([a, b, c], c) == []
    d = _t("task-4", status="in_progress")                  # 没写范围 = 不参与比对
    assert G.write_scope_warnings([a, b, d], d) == []


# ---- 审核结论与审核进度 ----

def test_verdict_reads_first_line_of_reviewer_result():
    def rv(status="completed", result="", archetype="reviewer"):
        return G.verdict_of(_t("task-9", status=status, archetype=archetype, result=result))
    assert rv(result="PASS\n- 查了 A、B") == "pass"
    assert rv(result="  **PASS** —— 全部维度已过") == "pass"
    assert rv(result="通过：没有发现问题") == "pass"
    assert rv(result="FAIL\n- src/a.py:3 空指针") == "fail"
    assert rv(result="不通过：缺边界处理") == "fail"
    assert rv(result="FAIL：某某情况通过不了") == "fail"      # 否定结论优先
    assert rv(result="查了一遍，没问题") == ""               # 没写结论
    assert rv(status="in_progress", result="PASS") == ""    # 没完成不算
    assert rv(result="PASS", archetype="worker") == ""      # 非审核任务不算


def test_review_state_and_unreviewed_count():
    impl = _t("task-1", status="completed", archetype="worker")
    tasks = [impl]
    assert G.review_state(tasks, impl) == {"review": "none", "review_task": None}
    assert G.unreviewed_count(tasks) == 1                   # 做完了但没人审
    rev = _t("task-2", ["task-1"], archetype="reviewer")
    tasks.append(rev)
    assert G.review_state(tasks, impl) == {"review": "waiting", "review_task": "task-2"}
    assert G.unreviewed_count(tasks) == 1
    rev["status"], rev["result"] = "completed", "FAIL\n- 有问题"
    assert G.review_state(tasks, impl) == {"review": "fail", "review_task": "task-2"}
    assert G.unreviewed_count(tasks) == 0                   # 审完了（哪怕结论是 FAIL）
    rev["result"] = "查完了"
    assert G.review_state(tasks, impl)["review"] == "done"  # 审完但没写结论
    impl["status"] = "pending"                              # 打回重做：不再计入未审核
    assert G.unreviewed_count(tasks) == 0
    assert G.unreviewed_count([rev]) == 0                   # 审核任务自己不用被审


def test_task_view_adds_derived_fields_and_keeps_data():
    a = _t("task-1", status="in_progress")
    b = _t("task-2", ["task-1"])
    v = G.task_view(b, [a, b])
    assert v["id"] == "task-2" and v["subject"] == "标题" and v["description"] == "说明"
    assert v["ready"] is False and v["verdict"] == "" and v["review"] == "none"
    assert v["write_scope_warnings"] == []
    a["status"] = "completed"
    assert G.task_view(b, [a, b])["ready"] is True
