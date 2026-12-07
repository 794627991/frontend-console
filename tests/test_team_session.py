# -*- coding: utf-8 -*-
"""Agent Teams 在会话对象上的那一半：机器消息走收件箱、「当前在干什么」、身份随档案。

纯内存：不起进程（send_message 换成记录器），会话档案的读写换成内存字典。事件流是
真的（落在测试隔离的沙箱里）。钉住：

  · 机器条目（团队通知）与用户输入共用一本账、同一个泵，但对用户不可见：不进队列
    视图、不发 admitted / promoted / discarded、不能删不能插队，拖动排序时钉在原槽位
    ——落盘的账本里它必须在（重启后不丢）
  · 同 key 合并成一条；超长丢最早的并说明省略过
  · 泵发机器条目时 boundary=False（不算用户边界），发用户条目照旧
  · 「当前在干什么」：记主链的工具调用、返回即摘、回合终结清空；子代理的不算
  · _is_machine_note：只认团队通知这一种前缀（审计续发随审计退役，不再产生）
  · 团队开关与成员身份随 to_meta 落、由 lifecycle._get_or_create 恢复
"""
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness import bridges as B                     # noqa: E402
from src.harness import lifecycle as LC                  # noqa: E402
from src.harness import session as S                     # noqa: E402
from src.harness.team import archetypes as A             # noqa: E402
from src.harness.team import mcp as M                    # noqa: E402

HarnessSession = S.HarnessSession


@pytest.fixture
def mem(monkeypatch):
    """会话档案只写内存字典；用例后 monkeypatch 原样恢复。"""
    store = {}
    monkeypatch.setattr(S, "_meta", store)
    monkeypatch.setattr(S, "_meta_load", lambda: None)
    monkeypatch.setattr(S, "_meta_save", lambda: None)
    return store


def _mk(sid="team-s1", **kw):
    return HarnessSession(sid, cwd=ROOT, **kw)


def kinds(s):
    return [e.get("kind") for e in s.log.store.snapshot()]


def _texts(entries):
    return [e["text"] for e in entries]


def _user(s, text, eid=None):
    eid = s.queue_admit(text, eid=eid)
    return eid


def _ids(s):
    return [e["id"] for e in s.queue_list()]


def _all(s):
    return s._inbox_snapshot()[0]


# ---------------------------------------------------------------- 身份与提示词

def test_team_role_is_lead_member_or_none():
    assert _mk()._team_role() == "lead", "默认开团队：负责人"
    assert _mk(team=False)._team_role() is None, "关了团队：什么都不带"
    m = _mk(team=False, team_root="root-1", team_name="worker#1")
    assert m._team_role() == "member" and m.team is True, "是成员就一定是团队会话"
    v = _mk()
    v.is_vision = True
    assert v._team_role() is None, "识图后台会话永远不是团队成员"


def test_member_flags_are_normalised():
    s = _mk(team_root="  root-9  ", team_name="  worker#1 ", team_archetype=" reviewer ")
    assert s.team_root == "root-9" and s.team_name == "worker#1" and s.team_archetype == "reviewer"
    assert _mk(team_root="   ").team_root is None and _mk(team_name="").team_name is None
    assert _mk(team=None).team is True and _mk(team=0).team is False


def test_lead_text_names_the_tools_the_lead_actually_has():
    text = _mk()._team_text()
    assert text == B.team_lead_bridge_text()
    for tool in M.tool_names("lead"):
        assert tool in text, "负责人提示词要提到它有的工具：%s" % tool
    for arch in A.archetype_names():
        assert arch in text
    assert _mk(team=False)._team_text() == ""


@pytest.mark.parametrize("arch, persona", [("reviewer", A.REVIEWER_PERSONA),
                                           ("designer", A.DESIGNER_PERSONA),
                                           ("explorer", A.EXPLORER_PERSONA),
                                           ("worker", A.WORKER_PERSONA)])
def test_member_text_is_the_member_rules_plus_the_archetype_persona(arch, persona):
    text = _mk(team_root="root-1", team_name="x#1", team_archetype=arch)._team_text()
    assert text == B.team_member_bridge_text() + "\n\n" + persona


def test_member_without_a_known_archetype_gets_the_worker_persona():
    s = _mk(team_root="root-1", team_name="x#1")
    assert s._team_text() == B.team_member_bridge_text() + "\n\n" + A.WORKER_PERSONA
    s.team_archetype = "没有这个原型"
    assert s._team_text() == B.team_member_bridge_text() + "\n\n" + A.WORKER_PERSONA


def test_member_rules_tell_the_member_how_to_work_through_the_board():
    text = B.team_member_bridge_text()
    for must in ("team_report", 'team_task_update(action="complete")',
                 'team_task_update(action="release")', "TEAM_TASK_STALE_REVISION",
                 "不 git commit / push", "不直接和用户对话"):
        assert must in text, must
    lead = B.team_lead_bridge_text()
    for must in ("team_wait", "team_spawn", "team_send", "审核约定", "共享文件"):
        assert must in lead, must


# ---------------------------------------------------------------- 档案

def test_to_meta_carries_the_team_fields(mem):
    s = _mk(team_root="root-1", team_name="worker#1", team_archetype="worker")
    s.sync_meta()
    m = mem["team-s1"]
    assert (m["team"], m["team_root"], m["team_name"], m["team_archetype"]) == (
        True, "root-1", "worker#1", "worker")
    off = _mk("team-off", team=False)
    off.sync_meta()
    assert mem["team-off"]["team"] is False and mem["team-off"]["team_root"] is None


def test_get_or_create_restores_the_team_fields(mem, monkeypatch):
    """成员会话被闲置回收、worker 重启后重建的对象还要认得回负责人。"""
    monkeypatch.setattr(LC, "_meta", mem)
    monkeypatch.setattr(LC, "_meta_load", lambda: None)
    monkeypatch.setattr(HarnessSession, "_bg_monitor_ensure", lambda self: None)
    mem["root-1"] = {"sid": "root-1", "cwd": ROOT, "team": True}
    mem["mem-1"] = {"sid": "mem-1", "cwd": ROOT, "team": True, "team_root": "root-1",
                    "team_name": "worker#2", "team_archetype": "worker"}
    mem["off-1"] = {"sid": "off-1", "cwd": ROOT, "team": False}
    try:
        lead, member, off = (LC._get_or_create(x) for x in ("root-1", "mem-1", "off-1"))
        assert (member.team_root, member.team_name, member.team_archetype) == (
            "root-1", "worker#2", "worker") and member.team is True
        assert member._team_role() == "member"
        assert lead.team is True and lead.team_root is None and lead._team_role() == "lead"
        assert off.team is False and off._team_role() is None
    finally:
        with LC._sessions_lock:
            for x in ("root-1", "mem-1", "off-1"):
                LC._sessions.pop(x, None)


def test_old_meta_without_team_fields_is_a_lead_with_the_team_on(mem, monkeypatch):
    """升级前落的档案没有这几项：按默认（开团队、不是成员）认，不能当成成员。"""
    monkeypatch.setattr(LC, "_meta", mem)
    monkeypatch.setattr(LC, "_meta_load", lambda: None)
    monkeypatch.setattr(HarnessSession, "_bg_monitor_ensure", lambda self: None)
    mem["old-1"] = {"sid": "old-1", "cwd": ROOT}
    try:
        s = LC._get_or_create("old-1")
        assert s.team is True and s.team_root is None and s._team_role() == "lead"
    finally:
        with LC._sessions_lock:
            LC._sessions.pop("old-1", None)


# ---------------------------------------------------------------- 当前在干什么

def _use(tid, name="Edit", **inp):
    return {"message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def _res(tid):
    return {"message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": "ok"}]}}


def test_tool_track_keeps_the_latest_running_call_and_clears_it_on_return():
    s = _mk()
    assert s.tool_now() is None
    s._tool_track(_use("t1", file_path="src/a.py"))
    first = s.tool_now()
    assert first == {"name": "Edit", "brief": "src/a.py", "at": first["at"]}
    s._tool_track(_use("t2", "Bash", command="pytest -q"))
    assert s.tool_now()["name"] == "Bash" and s.tool_now()["brief"] == "pytest -q"
    s._tool_track_result(_res("t2"))
    assert s.tool_now()["name"] == "Edit", "后发先回：前一个还在跑，照旧显示"
    s._tool_track_result(_res("t1"))
    assert s.tool_now() is None
    assert set(s._cur_tools) == set(), "返回的条目从表里摘掉"


def test_tool_track_ignores_subagent_events_and_odd_payloads():
    s = _mk()
    s._tool_track(dict(_use("sub1"), parent_tool_use_id="p1"))
    s._tool_track_result(dict(_res("sub1"), parent_tool_use_id="p1"))
    assert s.tool_now() is None
    for odd in ({}, {"message": "legacy"}, {"message": None}, {"message": {"content": "x"}},
                {"message": {"content": [{"type": "tool_use", "name": "NoId"}]}},
                "不是字典", None, _use("t9", "Read", file_path=12345)):
        s._tool_track(odd)
    now = s.tool_now()
    assert now == {"name": "Read", "brief": "12345", "at": now["at"]}
    for odd in ({}, {"message": None}, {"message": {"content": [{"type": "tool_result"}]}},
                "不是字典", None, {"message": "legacy"}):
        s._tool_track_result(odd)
    assert s.tool_now()["name"] == "Read", "对不上的返回不摘"


def test_tool_now_is_a_copy_and_the_brief_is_capped():
    s = _mk()
    s._tool_track(_use("t1", file_path="x" * 500))
    now = s.tool_now()
    assert len(now["brief"]) == 200
    now["name"] = "改不动"
    assert s.tool_now()["name"] == "Edit"


def test_turn_end_clears_running_tools_even_when_there_was_no_turn():
    s = _mk()
    s._tool_track(_use("t1"))
    s._turn_end()
    assert s.tool_now() is None


def test_turn_end_clears_running_tools_at_the_end_of_a_real_turn(mem):
    s = _mk()
    s._turn_start()
    s._tool_track(_use("t1"))
    assert s.tool_now() is not None
    s._turn_end()
    assert s.tool_now() is None and "turn_complete" in kinds(s)


def test_process_death_clears_running_tools():
    s = _mk()
    s._tool_track(_use("t1"))
    s.bg_in_flight_clear()
    assert s.tool_now() is None


def test_tool_track_caps_the_table_when_results_never_come():
    s = _mk()
    for i in range(70):
        s._tool_track(_use("t%d" % i, file_path="f%d" % i))
    assert len(s._cur_tools) == 64
    assert s.tool_now()["brief"] == "f69" and "t5" not in s._cur_tools and "t6" in s._cur_tools, \
        "淘汰最早进的六条（t0~t5）"
    s._tool_track_result(_res("t69"))
    assert s.tool_now()["brief"] == "f68"


# ---------------------------------------------------------------- 机器消息的判定与合并

@pytest.mark.parametrize("text, want", [
    ("[审计] 本回合检测到:直改 300 行", False),      # 审计已退役：不再是机器消息
    ("[团队] worker#1 完成了任务 task-3", True),
    ("  \n [团队] 前面有空白", True),
    ("[团队]", False),                      # 没有那个空格
    ("用户说：[团队] 这不是前缀", False),
    ("[系统] 别的方括号前缀", False),
    ("", False), (None, False),
])
def test_is_machine_note(text, want):
    assert S._is_machine_note(text) is want
    assert S.TEAM_NOTE_PREFIX == "[团队] " and B.TEAM_NOTE_PREFIX == "[团队] "


def test_merge_note_dedups_lines_and_keeps_the_order_of_arrival():
    a = "worker#1 完成了任务 task-1：做完了"
    b = "worker#1 完成了任务 task-1：做完了\nreviewer#1 对 task-1 的审核结论：FAIL"
    c = "worker#1 认领了任务 task-2：标题"
    assert S._merge_note("", a) == a
    assert S._merge_note(a, b) == b
    assert S._merge_note(S._merge_note(a, b), c) == b + "\n" + c
    assert S._merge_note(a, "   \n\n") == a, "空行不算"


def test_merge_note_drops_the_oldest_lines_when_too_long_and_says_so():
    lines = ["第%d条动态" % i + "字" * 995 for i in range(6)]     # 每条 1000 字
    text = ""
    seen_omitted_at = None
    for i, line in enumerate(lines):
        text = S._merge_note(text, line)
        if text.startswith(S._NOTE_OMITTED) and seen_omitted_at is None:
            seen_omitted_at = i + 1        # 第几条进来时开始放不下
    assert seen_omitted_at == 3, "三条各 1000 字加两个换行 = 3002，超了：第三条进来时开始丢"
    assert text.startswith(S._NOTE_OMITTED + "\n")
    body = text.split("\n", 1)[1]
    assert len(body) <= S._NOTE_MERGE_MAX
    assert body.split("\n") == lines[-2:], "放得下的最新的几条留着，最早的丢掉"


def test_merge_note_does_not_repeat_or_count_the_omitted_line():
    assert S._merge_note(S._NOTE_OMITTED + "\n最新一条", "又一条") == (
        S._NOTE_OMITTED + "\n最新一条\n又一条")
    assert S._merge_note(S._NOTE_OMITTED + "\n" + S._NOTE_OMITTED, "新的") == (
        S._NOTE_OMITTED + "\n新的"), "省略说明本身不算一条动态"
    # 新来的把放不下的旧长条挤掉：留最新的一条，省略说明仍在
    assert S._merge_note(S._NOTE_OMITTED + "\n" + "长" * S._NOTE_MERGE_MAX, "新的") == (
        S._NOTE_OMITTED + "\n新的")
    # 对照：都放得下就不出现省略说明
    assert "省略" not in S._merge_note("旧一\n旧二", "新") and S._merge_note("旧一\n旧二", "新") == (
        "旧一\n旧二\n新")


# ---------------------------------------------------------------- 队列：机器条目

def test_machine_entry_is_in_the_ledger_but_not_in_the_queue_view(mem):
    s = _mk()
    eid = s.queue_machine("worker#1 完成了任务 task-1")
    assert isinstance(eid, str) and eid
    assert s.queue_list() == [] and s._inbox_user_view() == []
    assert _texts(_all(s)) == ["worker#1 完成了任务 task-1"]
    assert kinds(s).count("input_admitted") == 0, "用户没排过它：不发 admitted"
    assert [e["text"] for e in mem["team-s1"]["inbox"]] == ["worker#1 完成了任务 task-1"], \
        "落盘的账本里必须在（重启后不丢）"


def test_machine_entries_with_the_same_key_merge_into_one(mem):
    s = _mk()
    a = s.queue_machine("第一条", key="team")
    b = s.queue_machine("第二条", key="team")
    assert a == b and len(_all(s)) == 1
    assert _all(s)[0]["text"] == "第一条\n第二条"
    assert s.queue_machine("第二条", key="team") == a and _all(s)[0]["text"] == "第一条\n第二条"


def test_machine_entries_with_different_keys_stay_apart():
    s = _mk()
    s.queue_machine("甲", key="team")
    s.queue_machine("乙", key="other")
    assert _texts(_all(s)) == ["甲", "乙"] and {e["key"] for e in _all(s)} == {"team", "other"}
    s.queue_machine("丙")                    # 不给 key 就是 team：并进「甲」那条
    assert _texts(_all(s)) == ["甲\n丙", "乙"]
    assert all(e.get("machine") is True for e in _all(s))
    assert s.queue_machine("", key="team") == _all(s)[0]["id"] and _texts(_all(s)) == ["甲\n丙", "乙"]


def test_queue_admit_with_the_machine_flag_hides_the_entry_too(mem):
    s = _mk()
    _user(s, "用户的消息")
    eid = s.queue_admit("机器的", machine=True, key="k")
    assert s.queue_list() == [e for e in _all(s) if not e.get("machine")]
    assert _texts(s.queue_list()) == ["用户的消息"] and len(_all(s)) == 2
    assert kinds(s).count("input_admitted") == 1
    assert s.queue_admit("没给 key 的机器条目", machine=True)
    assert _all(s)[2]["key"] == "machine"


def test_machine_entries_cannot_be_discarded_or_moved_to_head():
    s = _mk()
    _user(s, "用户的消息")
    mid = s.queue_machine("机器的")
    uid = _ids(s)[0]
    assert s.queue_discard(mid) is False and len(_all(s)) == 2
    assert s.queue_to_head(mid) is False
    assert [e["text"] for e in _all(s)] == ["用户的消息", "机器的"]
    assert "input_discarded" not in kinds(s)
    # 对照：用户条目照旧能删能动——证明上面的 False 不是函数坏了
    assert s.queue_to_head(uid) is True
    _user(s, "第二条")
    assert s.queue_discard(_ids(s)[-1]) is True and len(_all(s)) == 2


def test_queue_order_keeps_machine_entries_in_their_slots():
    s = _mk()
    a = _user(s, "甲")
    s.queue_machine("机器的")
    b = _user(s, "乙")
    c = _user(s, "丙")
    out = s.queue_order([c, a, b])
    assert out == [c, a, b], "返回的权威序只有用户条目"
    assert [e["text"] for e in _all(s)] == ["丙", "机器的", "甲", "乙"], \
        "机器条目钉在原槽位，用户条目的槽位按新序填"
    assert _texts(s.queue_list()) == ["丙", "甲", "乙"]
    out2 = s.queue_order([b])                       # 没列出的按原相对序追加
    assert out2 == [b, c, a] and [e["text"] for e in _all(s)] == ["乙", "机器的", "丙", "甲"]
    assert s.queue_order([a, "机器的 id 不在这里传也没用"]) == [a, b, c]


def test_bump_generation_drops_stale_machine_entries_silently():
    s = _mk()
    _user(s, "用户的消息")
    s.queue_machine("机器的")
    before = len(kinds(s))
    assert s.bump_generation("rewind") == 2, "两条旧代条目都作废"
    assert s._inbox == []
    after = s.log.store.snapshot()[before:]
    assert [e.get("kind") for e in after] == ["input_discarded"], \
        "用户的条目作废要通知，机器条目不通知——前端那里没有它"
    assert after[0].get("reason") == "rewind"
    # 对照：两个用户条目就是两条通知——证明上面的「只有一条」不是因为机制没报
    u = _mk("team-user")
    _user(u, "甲")
    _user(u, "乙")
    ub = len(kinds(u))
    u.bump_generation("rewind")
    assert [e.get("kind") for e in u.log.store.snapshot()[ub:]] == ["input_discarded"] * 2


def test_queue_drop_machine_drops_only_that_key(mem, monkeypatch):
    saves = []
    monkeypatch.setattr(S, "_meta_save", lambda: saves.append(1))
    s = _mk()
    _user(s, "用户的消息")
    s.queue_machine("甲", key="team")
    s.queue_machine("乙", key="other")
    assert s.queue_drop_machine("team") == 1 and _texts(_all(s)) == ["用户的消息", "乙"]
    assert len(saves) >= 1, "真丢了条目才落盘"
    n = len(saves)
    assert s.queue_drop_machine("team") == 0 and len(saves) == n, "没东西可丢就不落盘"
    assert s._inbox_user_view() == s.queue_list()


def test_queue_machine_on_a_closed_session_does_not_resurrect_it(mem):
    s = _mk()
    s._closed = True
    s.queue_machine("晚了")
    assert "team-s1" not in mem, "已删会话不回写档案（那是复活写点）"


# ---------------------------------------------------------------- 泵

def _pumpable(s, ok=True):
    """让这个会话可以被泵：延迟缩到 10 毫秒，send_message 换成记录器。"""
    s._PUMP_DELAY = 0.01
    s._PUMP_RETRY = 0.01
    s._closed = False
    s.busy = False
    s.session_id = None
    p = Recorder(ok)
    s.send_message = p
    return p


class Recorder:
    """send_message 的替身：记下 (文本, boundary)，返回成功或「正在回复中」。"""

    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def __call__(self, text, images=None, files=None, boundary=True, cmd=None,
                 skip_capacity=False):
        self.sent.append((text, boundary))
        return (self.ok, None if self.ok else "claude 正在回复中，请稍候")


def _settle():
    time.sleep(0.08)        # 让最后一圈泵的收尾（回插 / 落盘）走完


def _pump_once(s):
    s._queue_pump()
    _settle()


def _pump_until(s, p, want, limit=3.0):
    """触发一次泵，等替身发到 want 条（失败重试链是泵自己往下挂的）。"""
    s._queue_pump()
    deadline = time.time() + limit
    while len(p.sent) < want and time.time() < deadline:
        time.sleep(0.01)
    _settle()


def test_pump_sends_the_machine_entry_without_any_user_facing_event(mem):
    s = _mk()
    s.queue_machine("worker#1 完成了任务 task-1")
    _user(s, "用户的消息")
    before = len(kinds(s))
    p = _pumpable(s)
    _pump_once(s)
    assert p.sent == [("worker#1 完成了任务 task-1", False)], \
        "一回合只发一条：机器条目 boundary=False（不算用户边界）"
    assert [e.get("kind") for e in s.log.store.snapshot()[before:]] == [], \
        "机器条目被泵发时界面上什么都不出现"
    _pump_once(s)
    assert p.sent[1] == ("用户的消息", True), "用户条目照旧：boundary=True"
    new = s.log.store.snapshot()[before:]
    assert [e.get("kind") for e in new] == ["input_promoted"], \
        "只有用户条目被提升时才发 promoted"
    assert [e.get("queue") for e in new] == [[]], "队列视图里从来没有机器条目"
    assert s._inbox == []


def test_pump_order_follows_the_ledger_whether_machine_or_user(mem):
    s = _mk()
    s.queue_machine("先到的通知")
    _user(s, "后到的用户消息")
    p = _pumpable(s)
    _pump_once(s)
    _pump_once(s)
    assert p.sent == [("先到的通知", False), ("后到的用户消息", True)]
    q = _mk("team-2")
    _user(q, "先到的用户消息")
    q.queue_machine("后到的通知")
    p2 = _pumpable(q)
    _pump_once(q)
    _pump_once(q)
    assert p2.sent == [("先到的用户消息", True), ("后到的通知", False)], \
        "账本的先后决定谁先发，与是机器条目还是用户条目无关"


def test_failed_machine_entry_goes_back_silently_and_waits(mem):
    s = _mk()
    s.queue_machine("worker#1 完成了任务 task-1")
    before = len(kinds(s))
    p = _pumpable(s, ok=False)
    _pump_until(s, p, 5)
    assert set(p.sent) == {("worker#1 完成了任务 task-1", False)} and len(p.sent) == 5, \
        "每次都 boundary=False；重试五次后停"
    assert _texts(_all(s)) == ["worker#1 完成了任务 task-1"], "发不出去回插，不丢"
    assert [e.get("kind") for e in s.log.store.snapshot()[before:]] == [], \
        "机器条目不进队列界面，发失败也不往界面里加"
    assert s.queue_list() == []


def test_failed_user_entry_is_still_re_admitted_to_the_queue_ui(mem):
    """对照：同一条泵、同样发不出去，用户条目照旧加回队列界面（可见可删）。"""
    s = _mk()
    _user(s, "用户的消息")
    before = len(kinds(s))
    p = _pumpable(s, ok=False)
    _pump_until(s, p, 5)
    new = s.log.store.snapshot()[before:]
    seq = [e.get("kind") for e in new]
    assert seq[:2] == ["input_promoted", "input_admitted"] and seq.count("input_admitted") == 5
    assert {e.get("text") for e in new if e.get("kind") == "input_admitted"} == {"用户的消息"}
    assert _texts(s.queue_list()) == ["用户的消息"]


def test_pump_retries_transient_failures_but_stops_after_five(mem):
    s = _mk()
    s.queue_machine("通知")
    p = _pumpable(s, ok=False)
    _pump_until(s, p, 5)
    time.sleep(0.2)
    assert len(p.sent) == 5 and s._pumpFailN == 5, "连续失败 5 次就停挂"
    assert _texts(_all(s)) == ["通知"]


def test_machine_entry_sent_after_a_revive_keeps_boundary_false(mem):
    s = _mk()
    s.queue_machine("通知")
    calls = []
    p = _pumpable(s, ok=False)
    s.session_id = "claude-session-1"          # 有会话号：发送失败会先复活再试一次

    def _revive(fresh=False):
        calls.append(fresh)
        p.ok = True
        return True

    s.revive_if_dead = _revive
    _pump_once(s)
    assert calls == [False] and p.sent == [("通知", False), ("通知", False)], \
        "复活后重发的那一次也不算用户边界"
    assert s._inbox == []


def test_machine_entry_dropped_by_a_generation_change_is_not_announced(mem):
    s = _mk()
    s.queue_machine("通知")
    before = len(kinds(s))
    p = _pumpable(s, ok=False)

    def _bump(text, images=None, files=None, boundary=True, cmd=None, skip_capacity=False):
        p.sent.append((text, boundary))
        s.bump_generation("rewind")            # 发送期间用户回退了：换代
        return False, "会话进程已退出"

    s.send_message = _bump
    _pump_once(s)
    assert [e.get("kind") for e in s.log.store.snapshot()[before:]] == [], \
        "旧代机器条目按换代作废，但不发 discarded——前端没有这一条"
    assert s._inbox == []
    # 对照：用户条目在同样情况下会收到一条 discarded，证明这个机制自己会报
    u = _mk("team-user")
    _user(u, "用户的消息")
    ub = len(kinds(u))
    up = _pumpable(u, ok=False)

    def _bump_user(text, images=None, files=None, boundary=True, cmd=None, skip_capacity=False):
        up.sent.append((text, boundary))
        u.bump_generation("rewind")
        return False, "会话进程已退出"

    u.send_message = _bump_user
    _pump_once(u)
    assert [e.get("kind") for e in u.log.store.snapshot()[ub:]] == ["input_promoted",
                                                                    "input_discarded"], \
        "对照：用户条目在同样情况下先被提升、再收到一条作废通知——这个机制自己会报"
    assert u._inbox == []


# ---------------------------------------------------------------- 引导词指纹

def test_bridge_fp_changes_with_the_team_text():
    base = B._bridge_fp("glm-5.3", "glm-5.3")
    assert base == B._bridge_fp("glm-5.3", "glm-5.3", team_text="")
    assert base != B._bridge_fp("glm-5.3", "glm-5.3", team_text=B.team_lead_bridge_text())
    assert (B._bridge_fp("glm-5.3", "glm-5.3", team_text=B.team_lead_bridge_text())
            != B._bridge_fp("glm-5.3", "glm-5.3", team_text=B.team_member_bridge_text()))
    assert (B._bridge_fp("glm-5.3", "glm-5.3", team_text="甲")
            == B._bridge_fp("glm-5.3", "glm-5.3", team_text="甲")), "同样的词同一个指纹"
