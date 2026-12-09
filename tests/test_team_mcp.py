# -*- coding: utf-8 -*-
"""Agent Teams 给模型用的工具层：team/mcp.py，以及挂着它的 ask_mcp.py、askmcp.py。

不起任何进程、不连后端：HTTP 发送函数换成记录器，时钟换成假的。钉住：

  · 按角色给工具——负责人 7 个；成员 5 个（没有 reassign / spawn / send / wait）；
    没开团队 0 个。工具定义里的枚举与 types / archetypes 的定义一致（跨模块契约）
  · 结果紧凑化——list 不带说明全文；等来的任务带结论与汇报；closed 传得到模型
  · team_wait 是一次次短请求（单次最多 4 秒，短于后端请求看门狗的转储线）：有事件
    就回、超时如实回 timeout、后端连不上三次报不可达（不许编造任务板内容）
  · ask_mcp：按 HARNESS_TEAM_ROLE 列工具、HARNESS_ASK=0 时不给 ask_user；团队模块
    导入失败不把 ask_user 一起带没；不在本角色清单里的工具名不执行
  · --mcp-config 文件：角色写进 env；成员会话不提供 ask_user
"""
import io
import json
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness import ask_mcp as AM        # noqa: E402
from src.harness import askmcp as AK         # noqa: E402
from src.harness.team import archetypes as A  # noqa: E402
from src.harness.team import mcp as M        # noqa: E402
from src.harness.team import types as T      # noqa: E402

LEAD = ["team_task_create", "team_task_list", "team_task_get", "team_task_update",
        "team_spawn", "team_send", "team_wait"]
MEMBER = ["team_task_create", "team_task_list", "team_task_get", "team_task_update",
          "team_report"]


def _by_name(tools):
    return {t["name"]: t for t in tools}


def _text(res):
    """工具返回值里给模型看的文本。"""
    return res["content"][0]["text"]


def _j(res):
    return json.loads(_text(res))


def _cj(text):
    """compact 的输出是给模型看的 JSON 文本。"""
    return json.loads(text)


# ---------------------------------------------------------------- 工具清单

def test_lead_gets_seven_tools_member_gets_five_without_the_lead_only_ones():
    assert M.tool_names("lead") == LEAD
    assert M.tool_names("member") == MEMBER
    for lead_only in ("team_spawn", "team_send", "team_wait"):
        assert lead_only not in M.tool_names("member"), lead_only
    assert "team_report" not in M.tool_names("lead")


@pytest.mark.parametrize("role", [None, "", "worker", "LEAD", " lead"])
def test_no_tools_unless_the_role_is_exactly_lead_or_member(role):
    assert M.tools_for(role) == [] and M.tool_names(role) == []


def test_tools_list_returns_copies_not_the_definitions():
    a = M.tools_for("lead")
    a[0]["name"] = "改名了"
    assert M.tools_for("lead")[0]["name"] == "team_task_create"


def test_every_tool_has_a_description_a_schema_and_known_required_fields():
    for t in M.tools_for("lead") + M.tools_for("member"):
        assert t["description"].strip(), t["name"]
        sch = t["inputSchema"]
        assert sch["type"] == "object"
        for key in sch["required"]:
            assert key in sch["properties"], "%s 的必填项 %s 不在 properties 里" % (t["name"], key)
        assert M.is_team_tool(t["name"])


def test_create_tool_states_the_review_rule_the_way_design_4_1_does():
    """审核任务：建任务的同时建、说明里写明审什么与 PASS / FAIL（设计 4.1）。
    工具说明是模型每次都看到的那一份，与负责人引导词同口径。"""
    d = {t["name"]: t for t in M.tools_for("lead")}["team_task_create"]["description"]
    for must in ("建它的同时", "blocked_by 填那个任务", "审什么、按什么标准", "PASS / FAIL"):
        assert must in d, must
    assert "做完后" not in d, "审核任务不是做完后才建"


def test_enums_match_the_definitions_elsewhere():
    """工具说明里的枚举不是手抄的另一份：改了原型或动作清单，工具定义跟着变。"""
    lead = _by_name(M.tools_for("lead"))
    member = _by_name(M.tools_for("member"))
    create = lead["team_task_create"]["inputSchema"]["properties"]["archetype"]["enum"]
    assert create == list(A.archetype_names())
    spawn = lead["team_spawn"]["inputSchema"]["properties"]["archetype"]["enum"]
    assert spawn == list(A.archetype_names())
    assert lead["team_task_update"]["inputSchema"]["properties"]["action"]["enum"] == list(T.ACTIONS)
    member_update = member["team_task_update"]["inputSchema"]["properties"]["action"]["enum"]
    assert [a for a in member_update if a not in T.LEAD_ONLY_ACTIONS] == member_update
    assert set(member_update) == set(T.ACTIONS) - set(T.LEAD_ONLY_ACTIONS)
    status = lead["team_task_list"]["inputSchema"]["properties"]["status"]["enum"]
    assert status == [s for s in T.STATUSES if s != "deleted"]


def test_is_team_tool():
    assert M.is_team_tool("team_send") and M.is_team_tool("team_report")
    assert not M.is_team_tool("ask_user") and not M.is_team_tool("")


# ---------------------------------------------------------------- 紧凑化

def _task(**extra):
    d = {"id": "task-1", "revision": 3, "subject": "标题", "description": "很长的说明" * 50,
         "status": "in_progress", "owner": "worker#1", "blocked_by": [], "ready": True,
         "archetype": "worker", "write_scope_warnings": [], "verdict": None,
         "review": {"review": "none"}, "result": "做完了", "reports": [{"text": "汇报"}]}
    d.update(extra)
    return d


def test_list_drops_the_full_text_but_keeps_what_you_need_to_decide():
    out = _cj(M.compact("team_task_list", {"tasks": [_task()], "unreviewed": 2,
                                           "next_cursor": 50}))
    t = out["tasks"][0]
    assert "description" not in t and "result" not in t and "reports" not in t
    assert t["id"] == "task-1" and t["revision"] == 3 and t["ready"] is True
    assert out["unreviewed"] == 2 and out["next_cursor"] == 50
    assert "next_cursor" not in _cj(M.compact("team_task_list", {"tasks": []}))


@pytest.mark.parametrize("name", ["team_task_create", "team_task_get", "team_task_update"])
def test_single_task_results_carry_the_full_text(name):
    t = _cj(M.compact(name, _task()))
    assert t["description"].startswith("很长") and t["result"] == "做完了" and t["reports"]


def test_a_task_taken_by_a_post_as_it_was_created_tells_the_lead_who_took_it():
    """建好就被岗位接走了：返回的是接走之后的样子，另带是谁接的。"""
    t = _cj(M.compact("team_task_create", _task(taken_by="审核", owner="审核", revision=2)))
    assert t["taken_by"] == "审核" and (t["owner"], t["revision"]) == ("审核", 2)
    assert "taken_by" not in _cj(M.compact("team_task_create", _task())), "没人接的不带这个字段"
    assert "taken_by" not in _cj(M.compact("team_task_get", _task(taken_by="审核"))), \
        "只有建任务那一下有"


def test_the_lead_sees_dispatches_and_the_users_direct_messages_in_wait_results():
    r = {"timeout": False, "seq": 13, "events": [
        {"seq": 10, "kind": "dispatch", "actor": "system", "task": "task-1", "member": "审核",
         "text": "「审核」岗自动接了这个任务", "at": 1},
        {"seq": 11, "kind": "dispatch_blocked", "actor": "system", "task": "task-2", "member": "审核",
         "text": "「审核」岗没能接下这个任务：任务 task-2 已被别人改过", "at": 1},
        {"seq": 12, "kind": "direct", "actor": "user", "text": "→ 「审核」：看一下", "at": 1},
        {"seq": 13, "kind": "reply", "actor": "审核", "member": "审核", "text": "答复了用户：没有越界",
         "at": 1, "extra": "丢掉"}],
        "tasks": [], "unreviewed": 0}
    out = _cj(M.compact("team_wait", r))
    assert out["events"] == [
        {"seq": 10, "kind": "dispatch", "actor": "system", "task": "task-1", "text": "「审核」岗自动接了这个任务",
         "member": "审核"},
        {"seq": 11, "kind": "dispatch_blocked", "actor": "system", "task": "task-2",
         "text": "「审核」岗没能接下这个任务：任务 task-2 已被别人改过", "member": "审核"},
        {"seq": 12, "kind": "direct", "actor": "user", "text": "→ 「审核」：看一下"},
        {"seq": 13, "kind": "reply", "actor": "审核", "text": "答复了用户：没有越界", "member": "审核"}]


def test_wait_results_carry_results_and_reports_but_not_descriptions():
    r = {"timeout": False, "seq": 9, "events": [
        {"seq": 9, "kind": "complete", "actor": "worker#1", "task": "task-1",
         "text": "做完了", "at": 1, "extra": "丢掉"},
        {"seq": 8, "kind": "spawn", "actor": "lead", "text": "worker#1", "member": "worker#1"}],
        "tasks": [_task()], "unreviewed": 0}
    out = _cj(M.compact("team_wait", r))
    assert out["timeout"] is False and out["seq"] == 9 and out["unreviewed"] == 0
    t = out["tasks"][0]
    assert t["result"] == "做完了" and t["reports"] == [{"text": "汇报"}]
    assert "description" not in t
    assert out["events"][0] == {"seq": 9, "kind": "complete", "actor": "worker#1",
                                "task": "task-1", "text": "做完了"}
    assert out["events"][1]["member"] == "worker#1"
    assert "closed" not in out


def test_wait_result_tells_the_model_when_the_team_is_closed():
    out = _cj(M.compact("team_wait", {"timeout": False, "seq": 3, "events": [], "tasks": [],
                                     "unreviewed": 0, "closed": True}))
    assert out["closed"] is True


def test_spawn_send_report_results_keep_their_own_fields():
    out = _cj(M.compact("team_spawn", {"member": "worker#1", "sid": "s9", "archetype": "worker",
                                      "tasks": ["task-1"], "deferred": [], "sent": True,
                                      "reclaimed": ["old#1"], "note": "", "junk": 1}))
    assert out == {"member": "worker#1", "sid": "s9", "archetype": "worker",
                   "tasks": ["task-1"], "deferred": [], "sent": True, "reclaimed": ["old#1"],
                   "note": ""}
    assert _cj(M.compact("team_send", {"member": "worker#1", "queued": True})) == {
        "member": "worker#1", "queued": True}
    assert _cj(M.compact("team_report", {"task": "task-1", "seq": 4, "at": 1})) == {
        "task": "task-1", "seq": 4}


def test_compact_passes_through_what_is_not_a_dict():
    assert json.loads(M.compact("team_task_get", [1, 2])) == [1, 2]


# ---------------------------------------------------------------- 分派

class _Post:
    """后端替身：按顺序给出返回值（None = 连不上），记下每次请求。"""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, path, body, timeout=10):
        self.calls.append((path, dict(body), timeout))
        return self.answers.pop(0) if self.answers else {"ok": True}


def test_call_posts_to_the_tool_endpoint_and_returns_the_compacted_result():
    post = _Post({"ok": True, "id": "task-1", "revision": 1, "subject": "标题",
                  "description": "说明", "result": "", "reports": []})
    res = M.call("team_task_get", {"task_id": "task-1"}, "sid-1", post)
    assert post.calls == [("/api/harness/team/call",
                           {"sid": "sid-1", "tool": "team_task_get",
                            "args": {"task_id": "task-1"}}, 20)]
    assert not res.get("isError")
    assert _j(res)["description"] == "说明"


def test_call_normalises_a_non_dict_argument():
    post = _Post({"ok": True, "tasks": [], "unreviewed": 0})
    M.call("team_task_list", "不是对象", "sid-1", post)
    assert post.calls[0][1]["args"] == {}


def test_call_reports_backend_errors_with_their_code():
    res = M.call("team_task_update", {}, "sid-1", _Post({"ok": False, "code": "TEAM_TASK_STALE_REVISION",
                                                         "err": "已被别人改过"}))
    assert res["isError"] and res["content"][0]["text"] == "失败（TEAM_TASK_STALE_REVISION）：已被别人改过"


def test_call_says_so_when_the_backend_is_unreachable():
    res = M.call("team_task_list", {}, "sid-1", _Post(None))
    assert res["isError"] and "无法连接" in _text(res)


@pytest.mark.parametrize("timeout, want", [(None, 600), (5, 5), (1, 5), (900, 900), (5000, 900),
                                           ("30", 30), ("abc", 600), ("4.2", 600),
                                           (2.7, 5), (7.9, 7)])
def test_wait_timeout_is_clamped(timeout, want):
    assert M.clamp_timeout(timeout) == want
    assert M.WAIT_MAX == 900 and M.POLL_WAIT <= 4


def _clock(own_sleep, monkeypatch, start=1000.0):
    """假时钟：只换 mcp 模块取时间用的那一个名字（M._now），睡眠走 conftest 的
    own_sleep——只认本线程。进程级的 time.time / time.sleep 一概不动：常驻线程
    （请求看门狗 2 秒一醒）拿到假时钟会空转，2026-12-07 这么失控过一次。"""
    box = {"now": start, "sleeps": 0}

    def _fake(seconds):
        box["sleeps"] += 1
        box["now"] += seconds

    own_sleep(_fake)
    monkeypatch.setattr(M, "_now", lambda: box["now"])
    return box


def test_wait_returns_as_soon_as_there_is_an_event(own_sleep):
    slept = []
    own_sleep(lambda s: slept.append(s))
    post = _Post({"ok": True, "timeout": True, "seq": 7, "events": []},
                 {"ok": True, "timeout": False, "seq": 8,
                  "events": [{"seq": 8, "kind": "complete", "actor": "worker#1",
                              "task": "task-1", "text": "做完了"}],
                  "tasks": [_task(result="做完了")], "unreviewed": 0})
    res = M.call("team_wait", {"task_ids": ["task-1"], "timeout_s": 60}, "sid-1", post)
    out = _j(res)
    assert out["timeout"] is False and out["seq"] == 8 and out["tasks"][0]["result"] == "做完了"
    first, second = [c[1] for c in post.calls]
    # 第一次不带起点；之后每次带上一次拿到的 seq；单次请求只挂 POLL_WAIT 秒
    assert first == {"sid": "sid-1", "since_seq": None, "task_ids": ["task-1"],
                     "wait_s": M.POLL_WAIT}
    assert second["since_seq"] == 7 and second["wait_s"] == M.POLL_WAIT
    assert all(c[2] == M.POLL_WAIT + 8 for c in post.calls)
    assert len(slept) == 1 and 0 < M.POLL_GAP - slept[0] < 0.01, "两次请求之间只补一次下限间隔"


def test_wait_times_out_honestly_when_nothing_happens(own_sleep, monkeypatch):
    box = _clock(own_sleep, monkeypatch)
    post = _Post(*[{"ok": True, "timeout": True, "seq": 3, "events": [], "tasks": [],
                    "unreviewed": 0}] * 50)
    res = M.call("team_wait", {"timeout_s": 5}, "sid-1", post)
    out = _j(res)
    assert out["timeout"] is True and out["events"] == [] and out["seq"] == 3
    assert len(post.calls) == 26 and box["sleeps"] == 25, "5 秒 = 每圈至少 0.2 秒，问 26 次"
    assert all(c[1]["since_seq"] == 3 for c in post.calls[1:]), "起点跟着上一次的 seq 走"


def test_wait_never_hammers_the_backend_when_it_answers_at_once(own_sleep, monkeypatch):
    """后端的 poll 本该自己挂 4 秒；它要是立刻就回（异常路径），两次请求之间仍有
    下限间隔。2026-12-07 实锤：没有这个间隔时，一个立刻就回的替身让循环空转到
    内存涨满。"""
    box = _clock(own_sleep, monkeypatch)
    post = _Post(*[{"ok": True, "timeout": True, "seq": 1, "events": []}] * 200)
    M.call("team_wait", {"timeout_s": 20}, "sid-1", post)
    assert len(post.calls) == 101, "20 秒 ÷ 每圈至少 0.2 秒 = 101 次，不是几万次"
    assert box["now"] >= 1020 - 1e-6, "时钟被推进到超时为止，不是原地空转"


def test_wait_task_ids_that_are_not_a_list_mean_everything(own_sleep, monkeypatch):
    _clock(own_sleep, monkeypatch)
    post = _Post(*[{"ok": True, "timeout": True, "seq": 1, "events": []}] * 40)
    M.call("team_wait", {"task_ids": "task-1", "timeout_s": 5}, "sid-1", post)
    assert post.calls[0][1]["task_ids"] is None


def test_wait_gives_up_after_three_unreachable_requests(own_sleep, monkeypatch):
    box = _clock(own_sleep, monkeypatch)
    post = _Post(None, None, None, {"ok": True, "timeout": True, "seq": 1, "events": []})
    res = M.call("team_wait", {"timeout_s": 900}, "sid-1", post)
    assert res["isError"] and "无法连接" in _text(res)
    assert len(post.calls) == 3 and box["sleeps"] == 2, "连不上三次就如实报，不编造也不空转"
    assert "不要编造" in _text(res)


def test_wait_counts_consecutive_misses_not_scattered_ones(own_sleep, monkeypatch):
    """断一次、通一次不算连不上三次。"""
    _clock(own_sleep, monkeypatch)
    post = _Post({"ok": True, "timeout": True, "seq": 1, "events": []}, None, None,
                 {"ok": True, "timeout": True, "seq": 1, "events": []}, None, None, None)
    assert M.call("team_wait", {"timeout_s": 900}, "sid-1", post)["isError"]
    assert len(post.calls) == 7


def test_wait_says_unreachable_in_the_timeout_result_when_the_last_request_failed(own_sleep, monkeypatch):
    box = _clock(own_sleep, monkeypatch)
    calls = []

    def post(path, body, timeout=10):
        calls.append(body)
        # 第 26 次正好是超时的那一圈，这一次连不上
        return None if len(calls) == 26 else {"ok": True, "timeout": True, "seq": 1,
                                              "events": []}

    res = M.call("team_wait", {"timeout_s": 5}, "sid-1", post)
    out = _j(res)
    assert out == {"timeout": True, "note": "等待期间后端不可达"}
    assert len(calls) == 26 and box["now"] >= 1005 - 1e-6


def test_wait_returns_closed_right_away():
    post = _Post({"ok": True, "closed": True, "seq": 1, "events": []})
    out = _j(M.call("team_wait", {}, "sid-1", post))
    assert out["closed"] is True and len(post.calls) == 1


def test_wait_reports_a_backend_refusal():
    res = M.call("team_wait", {}, "sid-1", _Post({"ok": False, "code": "TEAM_DISABLED",
                                                  "err": "团队已关闭"}))
    assert res["isError"] and "TEAM_DISABLED" in _text(res)


def test_wait_never_goes_through_the_tool_endpoint(own_sleep, monkeypatch):
    _clock(own_sleep, monkeypatch)
    post = _Post(*[{"ok": True, "timeout": True, "seq": 1, "events": []}] * 40)
    M.call("team_wait", {"timeout_s": 5}, "sid-1", post)
    assert post.calls and {c[0] for c in post.calls} == {"/api/harness/team/poll"}


# ---------------------------------------------------------------- ask_mcp

@pytest.fixture
def role(monkeypatch):
    """设团队角色与 ask 开关（调 role("lead") / role("member", ask_on=False)），并把团队
    工具的分派换成记录器。返回的命名空间里 call 记着最近一次分派 (工具名, 参数, sid)。"""
    rec = types.SimpleNamespace(call=None)

    def _set(team_role, ask_on=True):
        monkeypatch.setattr(AM, "TEAM_ROLE", team_role)
        monkeypatch.setattr(AM, "ASK_ON", ask_on)
        rec.call = None
        return rec

    def _fake_call(name, args, sid, post):
        rec.call = (name, args, sid)
        return M._result("团队工具返回")

    monkeypatch.setattr(M, "call", _fake_call)
    _set("")          # 用例没设就是「没开团队」，不继承别的测试文件留在进程里的值
    return _set


def test_ask_mcp_lists_ask_user_and_the_lead_tools(role):
    role("lead")
    assert [t["name"] for t in AM._tools()] == ["ask_user"] + LEAD


def test_ask_mcp_member_session_has_no_ask_user(role):
    role("member", ask_on=False)
    assert [t["name"] for t in AM._tools()] == MEMBER


def test_ask_mcp_without_a_team_role_has_only_ask_user(role):
    role("")
    assert [t["name"] for t in AM._tools()] == ["ask_user"]


def test_ask_mcp_dispatches_team_tools_with_the_session_sid(role, monkeypatch):
    monkeypatch.setattr(AM, "SID", "sid-9")
    rec = role("lead")
    res = AM._call("team_task_get", {"task_id": "task-1"})
    assert res["content"][0]["text"] == "团队工具返回" and not res.get("isError")
    assert rec.call == ("team_task_get", {"task_id": "task-1"}, "sid-9")


def test_ask_mcp_refuses_tools_outside_this_roles_list(role):
    role("member", ask_on=False)
    res = AM._call("team_spawn", {"archetype": "worker", "brief": "x"})
    assert res["isError"] and res["content"][0]["text"] == "未知工具"
    res = AM._call("ask_user", {"questions": []})
    assert res["isError"] and res["content"][0]["text"] == "未知工具"
    res = AM._call("不存在的工具", {})
    assert res["isError"] and res["content"][0]["text"] == "未知工具"


def test_ask_mcp_refuses_team_tools_when_the_session_has_no_team(role):
    role("")
    res = AM._call("team_task_list", {})
    assert res["isError"] and res["content"][0]["text"] == "未知工具"


def test_ask_mcp_turns_a_team_tool_crash_into_an_error_result(role, monkeypatch):
    role("lead")

    def _boom(name, args, sid, post):
        raise RuntimeError("板读不出来")

    monkeypatch.setattr(M, "call", _boom)
    res = AM._call("team_task_list", {})
    assert res["isError"] and "团队工具调用失败：板读不出来" in res["content"][0]["text"]


def _run_main(monkeypatch, lines):
    """喂几行 stdin 给 ask_mcp 的主循环，收它的输出（每行一条 JSON-RPC 消息）。"""
    out = io.StringIO()
    monkeypatch.setattr(AM.sys, "stdin", io.StringIO("".join(l + "\n" for l in lines)))
    monkeypatch.setattr(AM.sys, "stdout", out)
    AM.main()
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_ask_mcp_main_answers_initialize_list_and_call(monkeypatch):
    monkeypatch.setattr(AM, "TEAM_ROLE", "member")
    monkeypatch.setattr(AM, "ASK_ON", False)
    monkeypatch.setattr(AM, "SID", "sid-1")
    seen = {}

    def _fake_call(name, args, sid, post):
        seen["x"] = (name, args, sid)
        return M._result("好的")

    monkeypatch.setattr(M, "call", _fake_call)
    msgs = _run_main(monkeypatch, [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
        "不是 json 的一行",
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "team_report", "arguments": {"task_id": "task-1",
                                                                   "text": "进展"}}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 4, "method": "别的方法"}),
    ])
    by_id = {m["id"]: m for m in msgs}
    assert by_id[1]["result"]["serverInfo"]["name"] == "harness-ask"
    assert [t["name"] for t in by_id[2]["result"]["tools"]] == MEMBER
    assert by_id[3]["result"]["content"][0]["text"] == "好的"
    assert seen["x"] == ("team_report", {"task_id": "task-1", "text": "进展"}, "sid-1")
    assert by_id[4]["result"] == {} and set(by_id) == {1, 2, 3, 4}, "没有 id 的通知不回"


def test_ask_mcp_keeps_ask_user_when_the_team_module_fails_to_load(monkeypatch):
    """团队模块导入失败不能把 ask_user 一起带没。"""
    monkeypatch.setattr(AM, "TEAM_ROLE", "lead")
    monkeypatch.setattr(AM, "ASK_ON", True)

    def _boom(role):
        raise ImportError("team 包不在")

    monkeypatch.setattr(M, "tools_for", _boom)
    msgs = _run_main(monkeypatch, [
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})])
    assert [t["name"] for t in msgs[0]["result"]["tools"]] == ["ask_user"]


def test_ask_user_text_is_unchanged():
    assert AM._TOOLS[0]["name"] == "ask_user"
    assert "questions" in AM._TOOLS[0]["inputSchema"]["required"]


# ---------------------------------------------------------------- askmcp

def _cfg_file(sid, perm="auto", **kw):
    p = AK._ask_mcp_cfg_path(sid, perm, **kw)
    assert p and os.path.isfile(p), p
    with open(p, "rb") as f:
        return json.loads(f.read().decode("utf-8")), p


def test_mcp_config_names_the_lead_role():
    cfg, _ = _cfg_file("lead-session-0001", "auto", include_vision=False, team_role="lead")
    env = cfg["mcpServers"]["harness"]["env"]
    assert env["HARNESS_TEAM_ROLE"] == "lead"
    assert env["HARNESS_SID"] == "lead-session-0001" and env["HARNESS_PERM"] == "auto"
    assert "HARNESS_ASK" not in env


def test_mcp_config_member_role_drops_ask_user():
    cfg, _ = _cfg_file("member-session-01", "confirm", include_vision=False, team_role="member")
    env = cfg["mcpServers"]["harness"]["env"]
    assert env["HARNESS_TEAM_ROLE"] == "member" and env["HARNESS_ASK"] == "0"
    assert env["HARNESS_PERM"] == "confirm"


@pytest.mark.parametrize("role", [None, "", "worker", "LEAD"])
def test_mcp_config_without_a_team_role_has_no_team_variable(role):
    cfg, _ = _cfg_file("plain-session-01", "auto", include_vision=False, team_role=role)
    env = cfg["mcpServers"]["harness"]["env"]
    assert "HARNESS_TEAM_ROLE" not in env and "HARNESS_ASK" not in env
    assert "HARNESS_SID" in env


def test_mcp_config_stays_in_the_state_dir_and_uses_forward_slashes():
    """文件路径用正斜杠（cmd.exe shim 会吞反斜杠转义）；文件落在数据目录的
    harness_ask 下（测试身份下就是隔离沙箱）。"""
    from src import app_state as st
    cfg, p = _cfg_file("abcdef0123456789ffff", "auto", include_vision=False, team_role="lead")
    assert "\\" not in p
    assert os.path.normcase(os.path.dirname(p)) == os.path.normcase(
        os.path.join(st.STATE_DIR, "harness_ask"))
    assert cfg["mcpServers"]["harness"]["command"]
    assert os.path.basename(p) == "abcdef0123456789.json", "文件名取会话号前 16 位"
    with open(p, "rb") as f:
        assert json.loads(f.read().decode("utf-8")) == cfg


def test_mcp_config_returns_none_instead_of_raising_when_it_cannot_write(monkeypatch):
    """写不了（这里给一个带路径分隔符、落不进 harness_ask 的会话号）：返回 None，
    由调用方决定怎么办——不许抛，会话启动不能被它挡住。"""
    assert AK._ask_mcp_cfg_path("slash\\session-01", "auto", include_vision=False) is None


def test_team_tool_names_match_the_tool_definitions():
    assert AK.team_tool_names("lead") == LEAD and AK.team_tool_names("member") == MEMBER
    assert AK.team_tool_names(None) == [] and AK.team_tool_names("x") == []
