# -*- coding: utf-8 -*-
"""Agent Teams 任务板的服务层：八个动作、权限矩阵、比较并交换、成员登记、流水。

身份在这里是「认出来」的：caller 由路由从会话对象构造（Lead 会话 / 登记在册的
成员会话），本文件直接构造 caller，不拉起任何会话。
"""
import os
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness.team import service as SV   # noqa: E402
from src.harness.team import store as S      # noqa: E402
from src.harness.team import types as T      # noqa: E402

LEAD = {"sid": "root1", "lead": True}


def _member(sid, name):
    return {"sid": sid, "lead": False, "name": name}


@pytest.fixture
def td(tmp_path, monkeypatch):
    d = str(tmp_path / "team")
    monkeypatch.setattr(S, "board_dir", lambda: d)
    return d


@pytest.fixture
def board(td):
    """一块板，三个成员已登记：实施者 / 审核者 / 探查者各一。"""
    SV.add_member("root1", LEAD, "s-w", "worker")
    SV.add_member("root1", LEAD, "s-r", "reviewer")
    SV.add_member("root1", LEAD, "s-x", "explorer")
    return {"W": _member("s-w", "worker#1"),
            "R": _member("s-r", "reviewer#1"),
            "X": _member("s-x", "explorer#1")}


def _err(code):
    """断言抛出指定错误码的 TeamError，并把异常交回去核对细节。"""
    class _Ctx:
        exc = None

        def __enter__(self):
            return self

        def __exit__(self, et, ev, tb):
            assert et is not None, "应当抛 TeamError（%s）" % code
            assert issubclass(et, T.TeamError), et
            assert ev.code == code, "错误码不对：要 %s，得到 %s（%s）" % (code, ev.code, ev.message)
            _Ctx.exc = ev
            return True
    return _Ctx()


def _task(tid="task-1", **kw):
    return SV.create("root1", LEAD, kw.pop("subject", "任务 " + tid),
                     kw.pop("description", "说明"), **kw)


# ---- 建任务 ----

def test_create_starts_pending_unowned_revision_one(board):
    v = _task(write_scopes=["src/a.py"], archetype="worker")
    assert v["id"] == "task-1" and v["revision"] == 1
    assert v["status"] == "pending" and v["owner"] is None and v["ready"] is True
    assert v["blocked_by"] == [] and v["write_scopes"] == ["src/a.py"]
    assert v["archetype"] == "worker" and v["result"] == "" and v["reports"] == []
    assert v["created_at"] > 0 and v["started_at"] == 0 and v["completed_at"] == 0
    assert v["review"] == "none" and v["verdict"] == ""
    ov = SV.overview("root1")
    assert ov["summary"] == {"total": 1, "pending": 1, "in_progress": 0,
                             "completed": 0, "unreviewed": 0}
    ev = ov["events"][-1]
    assert (ev["kind"], ev["actor"], ev["task"], ev["text"]) == ("create", "lead", "task-1", "任务 task-1")


def test_create_numbers_tasks_in_order_and_keeps_archetype_optional(board):
    a, b = _task(), _task("task-2", archetype="reviewer")
    assert (a["id"], b["id"]) == ("task-1", "task-2")
    assert a["archetype"] is None and b["archetype"] == "reviewer"


def test_create_validates_subject_and_description(board):
    for kw in ({"subject": "  "}, {"subject": "x" * (T.SUBJECT_MAX + 1)},
               {"subject": None}, {"description": ""},
               {"description": "d" * (T.DESCRIPTION_MAX + 1)}):
        with _err("TEAM_INVALID_ARGUMENT"):
            SV.create("root1", LEAD, kw.get("subject", "标题"), kw.get("description", "说明"))
    assert SV.overview("root1")["tasks"] == [], "被拒的建任务不能留下半条"


def test_create_rejects_unknown_archetype(board):
    with _err("TEAM_INVALID_ARGUMENT"):
        _task(archetype="optimizer")
    assert SV.overview("root1")["tasks"] == []


def test_create_rejects_missing_dependency(board):
    with _err("TEAM_TASK_NOT_FOUND"):
        _task(blocked_by=["task-9"])


def test_create_rejects_cycle_through_candidate(board):
    a = _task()
    with _err("TEAM_TASK_DEPENDENCY_CYCLE"):
        SV.update("root1", LEAD, "task-1", a["revision"], "set_dependencies",
                  blocked_by=["task-1"])


def test_members_can_create_tasks_too(board):
    v = SV.create("root1", board["W"], "成员建的任务", "说明")
    assert v["id"] == "task-1" and v["revision"] == 1
    assert SV.overview("root1")["events"][-1]["actor"] == "worker#1"


def test_task_limit_counts_only_undeleted(board, monkeypatch):
    monkeypatch.setattr(T, "MAX_TASKS", 2)
    a, b = _task(), _task()
    with _err("TEAM_TASK_LIMIT"):
        _task()
    SV.update("root1", LEAD, "task-2", b["revision"], "delete")
    c = _task()
    assert c["id"] == "task-3", "删掉的不占名额，编号不复用"


# ---- 读任务 ----

def test_list_filters_and_pagination(board):
    a = _task("task-1", subject="甲")
    b = _task("task-2", subject="乙", archetype="reviewer", blocked_by=["task-1"])
    c = _task("task-3", subject="丙")
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    SV.update("root1", board["X"], "task-3", c["revision"], "claim")
    r = SV.list_tasks("root1", LEAD)
    assert [t["id"] for t in r["tasks"]] == ["task-1", "task-2", "task-3"]
    assert "next_cursor" not in r and r["unreviewed"] == 0
    assert [t["id"] for t in SV.list_tasks("root1", LEAD, status="in_progress")["tasks"]] \
        == ["task-1", "task-3"]
    assert [t["id"] for t in SV.list_tasks("root1", LEAD, unowned=True)["tasks"]] == ["task-2"]
    assert [t["id"] for t in SV.list_tasks("root1", LEAD, owner="explorer#1")["tasks"]] == ["task-3"]
    # 三条都不就绪：两条在开工，一条被没完成的依赖卡着
    assert [t["id"] for t in SV.list_tasks("root1", LEAD, ready=True)["tasks"]] == []
    assert [t["id"] for t in SV.list_tasks("root1", LEAD, ready=False)["tasks"]] \
        == ["task-1", "task-2", "task-3"]
    p1 = SV.list_tasks("root1", LEAD, cursor=0, limit=2)
    assert [t["id"] for t in p1["tasks"]] == ["task-1", "task-2"] and p1["next_cursor"] == 2
    p2 = SV.list_tasks("root1", LEAD, cursor=p1["next_cursor"], limit=2)
    assert [t["id"] for t in p2["tasks"]] == ["task-3"] and "next_cursor" not in p2
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.list_tasks("root1", LEAD, owner="x", unowned=True)
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.list_tasks("root1", LEAD, limit=0)
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.list_tasks("root1", LEAD, limit=101)
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.list_tasks("root1", LEAD, cursor=-1)
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.list_tasks("root1", LEAD, status="deleted")
    SV.update("root1", LEAD, "task-3", SV.get("root1", LEAD, "task-3")["revision"], "delete")
    assert [t["id"] for t in SV.list_tasks("root1", LEAD)["tasks"]] == ["task-1", "task-2"]


def test_get_rejects_missing_and_deleted(board):
    a = _task()
    assert SV.get("root1", board["W"], "task-1")["subject"] == a["subject"]
    with _err("TEAM_TASK_NOT_FOUND"):
        SV.get("root1", LEAD, "task-9")
    SV.update("root1", LEAD, "task-1", a["revision"], "delete")
    with _err("TEAM_TASK_DELETED"):
        SV.get("root1", LEAD, "task-1")


# ---- 认领 ----

def test_member_claim_sets_owner_and_starts_clock(board):
    _task()
    v = SV.update("root1", board["W"], "task-1", 1, "claim")
    assert v["status"] == "in_progress" and v["owner"] == "worker#1"
    assert v["revision"] == 2 and v["started_at"] > 0 and v["ready"] is False


def test_claim_blocked_until_every_dependency_completed(board):
    a = _task()
    b = _task(blocked_by=["task-1"])
    assert b["ready"] is False
    with _err("TEAM_TASK_BLOCKED"):
        SV.update("root1", board["W"], "task-2", b["revision"], "claim")
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    with _err("TEAM_TASK_BLOCKED"):
        SV.update("root1", board["W"], "task-2", b["revision"], "claim")   # 依赖只是开工，没完成
    SV.update("root1", board["W"], "task-1", 2, "complete", result="做完了")
    assert SV.update("root1", board["W"], "task-2", b["revision"], "claim")["owner"] == "worker#1"


def test_claim_rejects_task_owned_by_another_member(board):
    _task()
    SV.update("root1", board["W"], "task-1", 1, "claim")
    with _err("TEAM_TASK_ALREADY_CLAIMED"):
        SV.update("root1", board["R"], "task-1", 2, "claim")


def test_claim_on_own_in_progress_task_is_idempotent(board):
    """成员会话被闲置回收后复活，会重新认领自己的任务：必须成功，且不改账。"""
    _task()
    SV.update("root1", board["W"], "task-1", 1, "claim")
    before = SV.overview("root1")
    again = SV.update("root1", board["W"], "task-1", 2, "claim")
    after = SV.overview("root1")
    assert again["status"] == "in_progress" and again["owner"] == "worker#1"
    assert again["revision"] == 2
    assert (after["rev"], after["seq"]) == (before["rev"], before["seq"])


def test_claim_on_completed_task_is_blocked(board):
    _task()
    SV.update("root1", board["W"], "task-1", 1, "claim")
    SV.update("root1", board["W"], "task-1", 2, "complete")
    with _err("TEAM_TASK_BLOCKED"):
        SV.update("root1", board["W"], "task-1", 3, "claim")


def test_lead_can_claim_for_itself(board):
    _task()
    v = SV.update("root1", LEAD, "task-1", 1, "claim")
    assert v["owner"] == "lead"
    assert [t["id"] for t in SV.list_tasks("root1", LEAD, owner="lead")["tasks"]] == ["task-1"]


# ---- 比较并交换 ----

def test_stale_revision_is_rejected_with_the_current_one(board):
    a = _task()
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    with _err("TEAM_TASK_STALE_REVISION"):
        SV.update("root1", board["R"], "task-1", a["revision"], "release")


def test_stale_revision_carries_current_revision(board):
    _task()
    SV.update("root1", board["W"], "task-1", 1, "claim")
    with _err("TEAM_TASK_STALE_REVISION") as c:
        SV.update("root1", board["W"], "task-1", 1, "release")
    assert c.exc.data == {"task_id": "task-1", "current_revision": 2}
    assert "revision 1" in c.exc.message and "现在是 2" in c.exc.message


def test_revision_must_be_an_integer(board):
    _task()
    for bad in (None, "1", 1.0, True):
        with _err("TEAM_INVALID_ARGUMENT"):
            SV.update("root1", board["W"], "task-1", bad, "claim")


def test_unknown_action_is_rejected(board):
    _task()
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.update("root1", board["W"], "task-1", 1, "approve")
    assert SV.get("root1", LEAD, "task-1")["revision"] == 1, "被拒的调用不能动账"


def test_update_on_missing_task(board):
    with _err("TEAM_TASK_NOT_FOUND"):
        SV.update("root1", LEAD, "task-9", 1, "claim")


# ---- 负责人或 Lead 才能做的五个动作 ----

@pytest.mark.parametrize("action,extra", [
    ("release", {}), ("edit", {"subject": "改"}),
    ("set_dependencies", {"blocked_by": []}), ("complete", {}), ("reopen", {}),
])
def test_only_owner_or_lead_can_mutate(board, action, extra):
    a = _task()
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    cur = SV.get("root1", LEAD, "task-1")
    if action == "reopen":
        cur = SV.update("root1", board["W"], "task-1", cur["revision"], "complete")
    with _err("TEAM_TASK_UNAUTHORIZED"):
        SV.update("root1", board["R"], "task-1", cur["revision"], action, **extra)   # 无关成员
    assert SV.get("root1", LEAD, "task-1")["revision"] == cur["revision"]
    by_owner = SV.update("root1", board["W"], "task-1", cur["revision"], action, **extra)
    assert by_owner["revision"] == cur["revision"] + 1


def test_lead_can_mutate_any_task(board):
    a = _task()
    cur = SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    cur = SV.update("root1", LEAD, "task-1", cur["revision"], "release")
    assert cur["status"] == "pending" and cur["owner"] is None and cur["started_at"] == 0


# ---- 各动作的转移规则 ----

def test_release_only_from_in_progress(board):
    """状态不对与权限不够是两回事：用 Lead 调用才测得到「只有进行中的任务能放回」。"""
    a = _task()
    with _err("TEAM_TASK_INVALID_TRANSITION"):
        SV.update("root1", LEAD, "task-1", a["revision"], "release")


def test_release_clears_owner_and_clock(board):
    a = _task()
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    v = SV.update("root1", board["W"], "task-1", 2, "release")
    assert v["status"] == "pending" and v["owner"] is None and v["ready"] is True


def test_edit_needs_at_least_one_field_and_only_touches_given_ones(board):
    a = _task("task-1", subject="原标题", description="原说明", write_scopes=["src/a"])
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.update("root1", LEAD, "task-1", a["revision"], "edit")
    v = SV.update("root1", LEAD, "task-1", a["revision"], "edit", subject="新标题")
    assert v["subject"] == "新标题" and v["description"] == "原说明"
    assert v["write_scopes"] == ["src/a"]
    v = SV.update("root1", LEAD, "task-1", v["revision"], "edit",
                  write_scopes=["src\\b\\c.py", "src/b/c.py"])
    assert v["write_scopes"] == ["src/b/c.py"]


def test_set_dependencies_replaces_the_whole_list(board):
    _task("task-1")
    b = _task("task-2", blocked_by=["task-1"])
    _task("task-3")
    v = SV.update("root1", LEAD, "task-2", b["revision"], "set_dependencies", blocked_by=["task-3"])
    assert v["blocked_by"] == ["task-3"], "整表替换，不是追加"
    with _err("TEAM_TASK_NOT_FOUND"):
        SV.update("root1", LEAD, "task-2", v["revision"], "set_dependencies", blocked_by=["task-9"])
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.update("root1", LEAD, "task-2", v["revision"], "set_dependencies")
    # 成环：现在 task-2 → task-3，再把 task-3 改成依赖 task-2 就绕回来了
    t3 = SV.get("root1", LEAD, "task-3")
    with _err("TEAM_TASK_DEPENDENCY_CYCLE"):
        SV.update("root1", LEAD, "task-3", t3["revision"], "set_dependencies", blocked_by=["task-2"])
    assert SV.get("root1", LEAD, "task-3")["blocked_by"] == [], "被拒的改动不落账"


def test_complete_only_from_in_progress_and_stores_result(board):
    a = _task()
    with _err("TEAM_TASK_INVALID_TRANSITION"):
        SV.update("root1", LEAD, "task-1", a["revision"], "complete")
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    v = SV.update("root1", board["W"], "task-1", 2, "complete", result="  做完了，自测通过  ")
    assert v["status"] == "completed" and v["result"] == "做完了，自测通过"
    assert v["completed_at"] > 0 and v["owner"] == "worker#1"
    long = "x" * (T.RESULT_MAX + 500)
    w = _task("task-2")
    SV.update("root1", board["W"], "task-2", w["revision"], "claim")
    got = SV.update("root1", board["W"], "task-2", 2, "complete", result=long)
    assert len(got["result"]) == T.RESULT_MAX, "完成结论超长截断，不拒"


def test_reopen_clears_owner_result_and_clock(board):
    a = _task()
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    cur = SV.update("root1", board["W"], "task-1", 2, "complete", result="结论")
    v = SV.update("root1", board["W"], "task-1", cur["revision"], "reopen")
    assert v["status"] == "pending" and v["owner"] is None and v["result"] == ""
    assert v["started_at"] == 0 and v["completed_at"] == 0 and v["ready"] is True
    with _err("TEAM_TASK_INVALID_TRANSITION"):
        SV.update("root1", LEAD, "task-1", v["revision"], "reopen")


def test_delete_is_blocked_while_something_depends_on_it(board):
    a = _task()
    b = _task(blocked_by=["task-1"])
    with _err("TEAM_TASK_HAS_DEPENDENTS"):
        SV.update("root1", LEAD, "task-1", a["revision"], "delete")
    SV.update("root1", LEAD, "task-2", b["revision"], "set_dependencies", blocked_by=[])
    assert SV.update("root1", LEAD, "task-1", a["revision"], "delete")["status"] == "deleted"


def test_deleted_dependent_no_longer_blocks(board):
    """墓碑的依赖边不算数：依赖方自己删了以后，被依赖的任务就能删。"""
    a = _task()
    b = _task(blocked_by=["task-1"])
    SV.update("root1", LEAD, "task-2", b["revision"], "delete")
    assert SV.update("root1", LEAD, "task-1", a["revision"], "delete")["status"] == "deleted"


# ---- 重新指派（仅 Lead）----

def test_reassign_is_lead_only(board):
    a = _task()
    with _err("TEAM_LEAD_REQUIRED"):
        SV.update("root1", board["W"], "task-1", a["revision"], "reassign", owner="worker#2")


def test_reassign_to_member_starts_the_task(board):
    a = _task()
    v = SV.update("root1", LEAD, "task-1", a["revision"], "reassign", owner="reviewer#1")
    assert v["status"] == "in_progress" and v["owner"] == "reviewer#1" and v["started_at"] > 0


def test_reassign_to_missing_member_is_rejected(board):
    a = _task()
    with _err("TEAM_MEMBER_NOT_FOUND"):
        SV.update("root1", LEAD, "task-1", a["revision"], "reassign", owner="worker#9")


def test_reassign_obeys_readiness(board):
    a = _task()
    b = _task(blocked_by=["task-1"])
    with _err("TEAM_TASK_BLOCKED"):
        SV.update("root1", LEAD, "task-2", b["revision"], "reassign", owner="worker#1")
    SV.update("root1", LEAD, "task-2", b["revision"], "reassign")          # 取消指派不看就绪
    assert SV.get("root1", LEAD, "task-2")["status"] == "pending"


def test_reassign_without_owner_unassigns(board):
    a = _task()
    cur = SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    v = SV.update("root1", LEAD, "task-1", cur["revision"], "reassign")
    assert v["status"] == "pending" and v["owner"] is None


def test_reassign_accepts_lead_spelled_any_case(board):
    a = _task()
    assert SV.update("root1", LEAD, "task-1", a["revision"], "reassign", owner="LEAD")["owner"] == "lead"


def test_reassign_rejects_completed_task(board):
    a = _task()
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    cur = SV.update("root1", board["W"], "task-1", 2, "complete")
    with _err("TEAM_TASK_INVALID_TRANSITION"):
        SV.update("root1", LEAD, "task-1", cur["revision"], "reassign", owner="worker#1")


def test_check_assignable_refuses_what_reassign_would_refuse_without_changing_a_thing(board):
    """给「指派之前先要做事」的调用方看一眼用的：与 reassign 同一组条件，且只读。"""
    a = _task()
    b = _task("task-2", blocked_by=["task-1"], archetype="reviewer")
    for tid, rev, code in (("task-2", b["revision"], "TEAM_TASK_BLOCKED"),
                           ("task-2", 99, "TEAM_TASK_STALE_REVISION"),
                           ("task-2", "1", "TEAM_INVALID_ARGUMENT"),
                           ("task-9", 1, "TEAM_TASK_NOT_FOUND")):
        with _err(code):
            SV.check_assignable("root1", LEAD, tid, rev)
        assert SV.get("root1", LEAD, "task-2")["revision"] == b["revision"], "只读：不记流水、不增 revision"
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    cur = SV.update("root1", board["W"], "task-1", 2, "complete")
    with _err("TEAM_TASK_INVALID_TRANSITION"):
        SV.check_assignable("root1", LEAD, "task-1", cur["revision"])
    got = SV.check_assignable("root1", LEAD, "task-2", b["revision"])
    assert (got["id"], got["ready"]) == ("task-2", True), "依赖齐了：返回任务的当前视图"
    with _err("TEAM_MEMBER_NOT_FOUND"):          # 成员身份不在这块板上：与读任务同一道门
        SV.check_assignable("root1", _member("s-nobody", "nobody#1"), "task-2", b["revision"])


# ---- 汇报 ----

def test_report_appends_without_bumping_task_revision(board):
    a = _task()
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    before = SV.overview("root1")
    r = SV.report("root1", board["W"], "task-1", "做到一半：接口已定，缺验收标准")
    cur = SV.get("root1", LEAD, "task-1")
    assert cur["revision"] == 2, "汇报是附注，不改任务状态，成员手里的 revision 继续可用"
    assert cur["reports"] == [{"at": r["at"], "by": "worker#1", "text": "做到一半：接口已定，缺验收标准"}]
    assert cur["status"] == "in_progress"
    assert r["seq"] == before["seq"] + 1
    ev = SV.overview("root1")["events"][-1]
    assert (ev["kind"], ev["actor"], ev["task"]) == ("report", "worker#1", "task-1")
    # 成员汇报之后，用它原来拿到的 revision 直接完成——不该被判过期
    assert SV.update("root1", board["W"], "task-1", 2, "complete")["revision"] == 3


def test_report_keeps_only_the_most_recent_entries(board, monkeypatch):
    monkeypatch.setattr(T, "REPORTS_MAX", 3)
    _task()
    for i in range(5):
        SV.report("root1", board["W"], "task-1", "第 %d 条" % i)
    assert [r["text"] for r in SV.get("root1", LEAD, "task-1")["reports"]] \
        == ["第 2 条", "第 3 条", "第 4 条"]


def test_report_rejects_empty_missing_and_deleted(board):
    a = _task()
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.report("root1", board["W"], "task-1", "   ")
    with _err("TEAM_TASK_NOT_FOUND"):
        SV.report("root1", board["W"], "task-9", "x")
    SV.update("root1", LEAD, "task-1", a["revision"], "delete")
    with _err("TEAM_TASK_DELETED"):
        SV.report("root1", board["W"], "task-1", "x")


# ---- 身份 ----

def test_caller_without_sid_is_rejected(board):
    for caller in (None, {}, {"lead": True}, {"name": "worker#1"}):
        with _err("TEAM_CALLER_UNKNOWN"):
            SV.create("root1", caller, "标题", "说明")


def test_member_name_must_match_a_registered_session(board):
    with _err("TEAM_MEMBER_NOT_FOUND"):
        SV.create("root1", _member("s-w", "worker#2"), "标题", "说明")        # 名字没登记
    with _err("TEAM_MEMBER_NOT_FOUND"):
        SV.create("root1", _member("s-other", "worker#1"), "标题", "说明")   # 名字对、会话不对


def test_lead_flag_requires_being_the_root_session(board):
    for caller in (_member("s-w", "worker#1"), {"sid": "root2", "lead": True}):
        with _err("TEAM_LEAD_REQUIRED"):
            SV.add_member("root1", caller, "s-new", "worker")


def test_unknown_caller_cannot_even_read(board):
    _task()
    with _err("TEAM_MEMBER_NOT_FOUND"):
        SV.list_tasks("root1", _member("s-w", "ghost"))
    with _err("TEAM_CALLER_UNKNOWN"):
        SV.get("root1", None, "task-1")


# ---- 成员登记 ----

def test_member_names_follow_the_archetype_and_skip_taken_ones(td):
    m1 = SV.add_member("root1", LEAD, "s1", "reviewer")
    m2 = SV.add_member("root1", LEAD, "s2", "reviewer")
    m3 = SV.add_member("root1", LEAD, "s3", None)
    SV.remove_member("root1", "reviewer#1")
    m4 = SV.add_member("root1", LEAD, "s4", "reviewer")
    assert (m1["name"], m2["name"], m3["name"], m4["name"]) \
        == ("reviewer#1", "reviewer#2", "member#1", "reviewer#1")
    assert m3["archetype"] is None and m1["archetype"] == "reviewer"
    assert m1["created_at"] > 0 and m1["sid"] == "s1"


def test_member_registration_rejects_duplicates_and_bad_input(td):
    SV.add_member("root1", LEAD, "s1", "worker", name="甲")
    with _err("TEAM_NAME_TAKEN"):
        SV.add_member("root1", LEAD, "s2", "worker", name="甲")
    with _err("TEAM_NAME_TAKEN"):
        SV.add_member("root1", LEAD, "s1", "worker", name="乙")
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.add_member("root1", LEAD, "s3", "worker", name="lead")
    with _err("TEAM_INVALID_ARGUMENT"):
        SV.add_member("root1", LEAD, "s3", "no-such")
    _task("task-1")
    with _err("TEAM_MEMBER_NOT_FOUND"):
        SV.update("root1", LEAD, "task-1", 1, "reassign", owner="ghost")


def test_member_registration_has_a_hard_cap(board, monkeypatch):
    monkeypatch.setattr(T, "MAX_MEMBERS", 3)
    with _err("TEAM_MEMBER_LIMIT"):
        SV.add_member("root1", LEAD, "s4", "worker")
    SV.remove_member("root1", "explorer#1")
    assert SV.add_member("root1", LEAD, "s4", "worker")["name"] == "worker#2"


def test_find_member_by_session(board):
    assert SV.find_member("root1", "s-r")["name"] == "reviewer#1"
    assert SV.find_member("root1", "nope") is None
    assert SV.find_member("no-board", "s-r") is None


def test_remove_member_puts_its_in_progress_tasks_back(board):
    a = _task("task-1")
    b = _task("task-2")
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    SV.update("root1", board["W"], "task-2", b["revision"], "claim")
    SV.update("root1", board["W"], "task-2", 2, "complete", result="做完了")
    assert SV.remove_member("root1", "worker#1") is True
    t1 = SV.get("root1", LEAD, "task-1")
    assert t1["status"] == "pending" and t1["owner"] is None and t1["revision"] == 3
    t2 = SV.get("root1", LEAD, "task-2")
    assert t2["status"] == "completed" and t2["owner"] == "worker#1", "已完成的任务保留原负责人（账要留）"
    assert SV.remove_member("root1", "worker#1") is False
    assert SV.overview("root1")["events"][-1]["kind"] == "member_removed"


# ---- 并发 ----

def test_concurrent_claims_let_exactly_one_member_win(board):
    _task()
    out, errs = [], []

    def go(caller):
        try:
            out.append(SV.update("root1", caller, "task-1", 1, "claim"))
        except T.TeamError as e:
            errs.append(e.code)

    ts = [threading.Thread(target=go, args=(caller,))
          for caller in (board["W"], board["R"], board["X"]) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(out) == 1, "同一个 revision 只有一次认领能成功"
    assert len(errs) == len(ts) - 1
    assert set(errs) <= {"TEAM_TASK_ALREADY_CLAIMED", "TEAM_TASK_STALE_REVISION"}
    final = SV.get("root1", LEAD, "task-1")
    assert final["owner"] == out[0]["owner"] and final["revision"] == 2


def test_overlapping_write_scopes_are_flagged_in_views(board):
    a = _task("task-1", write_scopes=["src/auth"])
    b = _task("task-2", write_scopes=["src/auth/login.py"])
    c = _task("task-3", write_scopes=["tests"])
    assert SV.get("root1", LEAD, "task-2")["write_scope_warnings"] == []
    SV.update("root1", board["W"], "task-1", a["revision"], "claim")
    SV.update("root1", board["R"], "task-2", b["revision"], "claim")
    SV.update("root1", board["X"], "task-3", c["revision"], "claim")
    assert SV.get("root1", LEAD, "task-1")["write_scope_warnings"] == ["写范围与 task-2 重叠"]
    assert SV.get("root1", LEAD, "task-3")["write_scope_warnings"] == []


# ---- 审核流与给面板的整板视图 ----

def test_review_flow_end_to_end(board):
    impl = SV.create("root1", LEAD, "实现登录接口", "…", archetype="worker",
                     write_scopes=["src/auth"])
    rev = SV.create("root1", LEAD, "审核登录接口", "全审", blocked_by=["task-1"],
                    archetype="reviewer")
    assert SV.overview("root1")["summary"]["unreviewed"] == 0     # 还没做完，谈不上未审核
    # 审核任务依赖实施任务：实施没完成前审核成员认领不了
    with _err("TEAM_TASK_BLOCKED"):
        SV.update("root1", board["R"], "task-2", rev["revision"], "claim")
    cur = SV.update("root1", board["W"], "task-1", impl["revision"], "claim")
    cur = SV.update("root1", board["W"], "task-1", cur["revision"], "complete",
                    result="实现完毕，自测通过")
    assert cur["review"] == "waiting"
    assert SV.list_tasks("root1", LEAD)["unreviewed"] == 1
    assert SV.get("root1", LEAD, "task-2")["ready"] is True
    rv = SV.update("root1", board["R"], "task-2", rev["revision"], "claim")
    rv = SV.update("root1", board["R"], "task-2", rv["revision"], "complete",
                   result="FAIL\n- src/auth/login.py:12 空指针（严重）\n- 缺边界处理（一般）")
    assert rv["verdict"] == "fail"
    assert SV.get("root1", LEAD, "task-1")["review"] == "fail"
    assert SV.list_tasks("root1", LEAD)["unreviewed"] == 0   # 审完了（结论是 FAIL 也算审过）
    # 打回重做：Lead 重开实施任务 → 成员重做 → Lead 重开审核任务 → 复审通过
    cur = SV.update("root1", LEAD, "task-1", SV.get("root1", LEAD, "task-1")["revision"], "reopen")
    assert cur["owner"] is None
    cur = SV.update("root1", board["W"], "task-1", cur["revision"], "claim")
    cur = SV.update("root1", board["W"], "task-1", cur["revision"], "complete", result="已修")
    rv = SV.update("root1", LEAD, "task-2", SV.get("root1", LEAD, "task-2")["revision"], "reopen")
    assert rv["status"] == "pending" and rv["ready"] is True
    assert SV.get("root1", LEAD, "task-1")["review"] == "waiting"
    rv = SV.update("root1", board["R"], "task-2", rv["revision"], "claim")
    rv = SV.update("root1", board["R"], "task-2", rv["revision"], "complete", result="PASS\n- 已逐条验收")
    assert rv["verdict"] == "pass"
    assert SV.get("root1", LEAD, "task-1")["review"] == "pass"
    s = SV.overview("root1")["summary"]
    assert (s["completed"], s["unreviewed"]) == (2, 0)
    kinds = [e["kind"] for e in SV.overview("root1")["events"]]
    assert kinds[-1] == "complete" and "PASS" in SV.overview("root1")["events"][-1]["text"]


def test_overview_and_changes_since(board):
    assert SV.overview("no-such-root")["tasks"] == []
    base = SV.changes_since("root1", 0)["seq"]        # 夹具登记三个成员的三条流水
    _task("task-1")
    snapshot = SV.changes_since("root1", base)
    assert snapshot["seq"] == base + 1
    assert [e["kind"] for e in snapshot["events"]] == ["create"]
    SV.report("root1", LEAD, "task-1", "补充一句")
    newer = SV.changes_since("root1", snapshot["seq"])
    assert [e["kind"] for e in newer["events"]] == ["report"]
    assert SV.changes_since("root1", newer["seq"])["events"] == []
    assert len(SV.changes_since("root1", "不是数字")["events"]) == base + 2, "游标不合法按 0 处理"
    ov = SV.overview("root1")
    assert ov["root_sid"] == "root1"
    assert sorted(m["name"] for m in ov["members"]) == ["explorer#1", "reviewer#1", "worker#1"]
    assert ov["summary"]["total"] == 1


# ---- 编队里的岗位（席位成员）----

def test_a_seat_member_is_registered_with_its_post_and_only_one_can_hold_it(td):
    m = SV.add_member("root1", LEAD, "s-1", "reviewer", "审核", post="rev")
    assert (m["name"], m["archetype"], m["post"]) == ("审核", "reviewer", "rev")
    assert SV.member_on_post(S.load("root1"), "rev")["sid"] == "s-1"
    assert SV.member_on_post(S.load("root1"), "别的岗位") is None
    assert SV.member_on_post(S.load("root1"), None) is None
    with _err("TEAM_POST_TAKEN") as e:
        SV.add_member("root1", LEAD, "s-2", "reviewer", "审核2", post="rev")
    assert e.exc.data == {"post": "rev"}
    assert [x["name"] for x in S.load("root1")["members"]] == ["审核"], "被拒的不留登记"


def test_a_temporary_member_cannot_be_registered_under_a_post_name(td):
    with _err("TEAM_NAME_RESERVED") as e:
        SV.add_member("root1", LEAD, "s-1", "worker", "执行", reserved={"执行", "审核"})
    assert e.exc.data == {"member": "执行"} and S.load("root1")["members"] == []
    m = SV.add_member("root1", LEAD, "s-1", "worker", "执行", reserved={"执行"}, post="wk")
    assert m["post"] == "wk", "席位成员的名字本来就是岗位名：reserved 不管它"


def test_temporary_members_have_no_post_key_so_old_boards_read_back_unchanged(board):
    assert all("post" not in m for m in S.load("root1")["members"])


def test_a_bad_post_marker_makes_the_board_corrupt(td):
    SV.add_member("root1", LEAD, "s-1", "reviewer", "审核", post="rev")
    assert T.validate_board(S.load("root1")) == []
    for bad in (42, "", ["rev"]):
        d = S.load("root1")
        d["members"][0]["post"] = bad
        assert any("岗位标记" in p for p in T.validate_board(d)), bad
    d = S.load("root1")
    d["members"][0].pop("post")
    assert T.validate_board(d) == [], "没有这个键也合法"


def test_a_system_note_moves_the_log_but_touches_no_task(board):
    _task("task-1")
    before = S.load("root1")
    SV.note("root1", "muster", "「审核」岗已就位", member="审核")
    after = S.load("root1")
    ev = after["events"][-1]
    assert (ev["kind"], ev["actor"], ev["member"], ev["text"]) == (
        "muster", "system", "审核", "「审核」岗已就位")
    assert (after["seq"], after["rev"]) == (before["seq"] + 1, before["rev"] + 1)
    assert after["tasks"] == before["tasks"] and "task" not in ev
    newer = SV.changes_since("root1", before["seq"])["events"]
    assert [e["kind"] for e in newer] == ["muster"], "负责人 team_wait 读得到"
