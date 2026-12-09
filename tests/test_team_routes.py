# -*- coding: utf-8 -*-
"""Agent Teams 的接口层：/api/harness/team/*（工具后端、面板数据、开关）与删会话的级联。

不起任何进程、不发任何消息：会话对象是替身（记下对它做的每件事），拉起成员时
HarnessSession 换成返回替身的工厂。任务板落在 pytest 的临时目录（测试身份下是
工程内 .temp）。拨时钟只换模块里取时间的那一个名字、睡眠走 conftest 的 own_sleep
——进程级的 time 不动（它会让常驻线程空转，2026-12-07 这么失控过一次）。钉住：

  · 身份：请求里的 sid 是谁——负责人、哪个成员、还是谁都不是；成员的身份要与板上
    登记对得上；负责人关了团队，成员的工具跟着失效；工具清单按角色挡（服务端再挡一次）
  · 八个动作经 HTTP 走得通，「没给」的字段不当成给了空
  · 成员动了之后负责人怎么知道：在等（poll）→ 不投递；在忙 → 并进收件箱；空闲 →
    直接发一条机器消息
  · 用户点过「停止」的负责人：成员完成时不复活、不发（通知交给会话压着）；关团队时
    收件箱里的通知一并忘掉。「停止」是叫停，「立即发送」不是
  · poll：成员的事件立刻回、负责人自己的不算、等不到如实回 timeout、撤标记与最后一次
    读板的先后（两条路的交界上不丢事件）
  · team_spawn：登记、拉起、指派、首条说明；任何一步失败都撤回前面留下的东西
  · team_send、面板数据、开关（在跑的成员要先确认）、删会话的级联、会话列表
"""
import json
import os
import sys
import threading
import time
import types

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness import claude_default as CD                # noqa: E402
from src.harness import meta as META                        # noqa: E402
from src.harness import routes as RT                        # noqa: E402
from src.harness import session as SM                       # noqa: E402
from src.harness import team_routes as TR                   # noqa: E402
from src.harness.team import roster as R                     # noqa: E402
from src.harness.team import service as SVC                 # noqa: E402
from src.harness.team import store as ST                    # noqa: E402

LEAD_SID, MEM_SID = "lead-session-0001", "member-session-01"
MEM2 = "member-session-02"
BASE = "/api/harness/team"
LEAD = {"sid": LEAD_SID, "lead": True}
NOTE = SM.TEAM_NOTE_PREFIX


class FakeSession:
    """会话替身：只有 team_routes 会摸到的那些属性，方法都记账。"""

    def __init__(self, sid, **kw):
        self.sid = sid
        self.team_locked = kw.get("team_locked", False)
        self.team = False if self.team_locked else kw.get("team", True)
        self.team_root = kw.get("team_root")
        self.team_name = kw.get("team_name")
        self.team_archetype = kw.get("team_archetype")
        self.is_vision = kw.get("is_vision", False)
        self._closed = False
        self.alive = kw.get("alive", True)
        self.busy = kw.get("busy", False)
        self.busy_since = 111 if self.busy else None
        self.model = kw.get("model", "glm-5.3")
        self.conn = kw.get("conn")
        self.live_model = None
        self.title = kw.get("title", "")
        self.cwd = kw.get("cwd", "D:/work/proj")
        self.permission = kw.get("permission", "auto")
        self.think = kw.get("think")
        self.scheme = "默认"
        self.last_active = kw.get("last_active", 0)
        self._bg_shells = dict(kw.get("bg_shells") or {})
        self.ctx_used_live = kw.get("ctx_used_live", 0)
        self._tool = kw.get("tool")
        self.machine, self.inbox, self.sent = [], [], []
        self._gen = 0                    # 世代号：/queue 入账的响应带上它
        self.killed, self.revives, self.starts = [], [], 0
        self._team_halt = False          # 用户叫停过；叫停、中断各记一笔（halts / interrupts）
        self.halts, self.interrupts = [], []
        self.send_ok, self.send_err = kw.get("send_ok", True), kw.get(
            "send_err", "claude 正在回复中，请稍候")
        self.revive_ok = kw.get("revive_ok", True)
        self.start_error = kw.get("start_error")
        self._start_lock = threading.RLock()

    def start(self):
        self.starts += 1
        if self.start_error is not None:
            raise self.start_error
        self.alive = True

    def tool_now(self):
        return dict(self._tool) if self._tool else None

    def queue_machine(self, text, key="team"):
        self.machine.append((text, key))
        return "m%d" % len(self.machine)

    def queue_admit(self, text, image_paths=None, file_paths=None, eid=None,
                    machine=False, key=None):
        self.inbox.append(text)
        return "u%d" % len(self.inbox)

    def send_message(self, text, image_paths=None, file_paths=None, boundary=True,
                     cmd=None, skip_capacity=False):
        self.sent.append((text, boundary))
        if not self.send_ok:
            return False, self.send_err
        self.busy, self.busy_since = True, 222
        return True, None

    def kill_proc(self, quiet=False):
        self.killed.append(quiet)
        self.alive, self.busy = False, False

    def revive_if_dead(self, fresh=False):
        self.revives.append(fresh)
        if self.revive_ok:
            self.alive = True
        return self.revive_ok

    def sync_meta(self):
        pass

    def team_halt(self, forget=False):
        self.halts.append(forget)
        self._team_halt = not forget

    def interrupt(self, halt=False):
        self.interrupts.append(halt)
        return True, None

    def queue_to_head(self, eid):
        return True

    def _queue_pump(self):
        pass

    def close(self):
        self._closed = True


@pytest.fixture
def env(tmp_path, monkeypatch):
    """板目录、会话表、模块级的几个表、窗口读数、建会话的入口都换成测试自己的。"""
    box = types.SimpleNamespace(sids=[], made=[])
    monkeypatch.setattr(ST, "board_dir", lambda: str(tmp_path / "team"))
    monkeypatch.setattr(TR, "_window_of", lambda s: 200000)
    monkeypatch.setattr(TR, "POLL_SLEEP", 0.01)
    monkeypatch.setattr(TR, "_waiting", {})
    monkeypatch.setattr(TR, "_delivered", {})
    monkeypatch.setattr(TR, "_win_cache", {})
    # 编队默认打成空的：这些用例钉的是没有岗位时的行为（岗位相关的用例自己设编队）。
    # 不桩的话读的是真实的 config.json，且默认编队会让负责人建任务时去拉四个岗位成员
    monkeypatch.setattr(TR, "_roster", lambda: [])
    monkeypatch.setattr(TR, "_muster_noted", {})
    monkeypatch.setattr(CD, "active_scheme_name", lambda: "默认")
    # 会话档案只写这一个内存字典：meta / routes / session / lifecycle 四个模块绑的名字
    # 指向同一个对象（与真实情况一致——sync_meta 写进去的，/sessions 读得出来）
    store = {}
    for mod in (META, RT, SM):
        monkeypatch.setattr(mod, "_meta", store)
        monkeypatch.setattr(mod, "_meta_load", lambda: None)
        monkeypatch.setattr(mod, "_meta_save", lambda: None)
    monkeypatch.setattr(RT, "_meta_tombstones", set())

    def put(s):
        with SM._sessions_lock:
            SM._sessions[s.sid] = s
        box.sids.append(s.sid)
        return s

    def make(sid, **kw):
        s = FakeSession(sid, **kw)
        box.made.append(s)
        return s

    box.make = make               # 个别用例会换成别的工厂
    box.put = put
    monkeypatch.setattr(TR, "HarnessSession", lambda sid, **kw: box.make(sid, **kw))
    monkeypatch.setattr(TR, "_get_or_create", lambda sid: SM._sessions.get(sid))
    yield box
    with SM._sessions_lock:
        for sid in box.sids + [m.sid for m in box.made]:
            SM._sessions.pop(sid, None)


@pytest.fixture
def app(env):
    app = Flask(__name__)
    app.register_blueprint(TR.team_bp)
    app.register_blueprint(RT.harness_bp)
    app.config["TESTING"] = True
    return app.test_client()


def _post(c, path, **body):
    return c.post(BASE + path, json=body).get_json()


def _call(c, sid, tool, **args):
    return c.post(BASE + "/call", json={"sid": sid, "tool": tool, "args": args}).get_json()


def _lead(env, sid=LEAD_SID, **kw):
    return env.put(FakeSession(sid, title="负责人的会话", **kw))


def _member(env, sid=MEM_SID, name="worker#1", lead_sid=LEAD_SID, **kw):
    """在负责人的板上登记一个成员，并放一个它的会话进会话表。"""
    if SM._sessions.get(lead_sid) is None:
        _lead(env, lead_sid)
    SVC.add_member(lead_sid, {"sid": lead_sid, "lead": True}, sid, "worker", name)
    return env.put(FakeSession(sid, team_root=lead_sid, team_name=name,
                               team_archetype="worker", title=name, **kw))


def _task(n=1, **kw):
    """负责人建 n 个任务，返回 id 列表。kw 原样给每个任务（blocked_by 传列表的列表）。"""
    out = []
    for i in range(n):
        blocked = kw["blocked_by"][i] if "blocked_by" in kw else None
        r = SVC.create(LEAD_SID, LEAD, "任务%d" % (i + 1), "把这件事做完", blocked,
                       kw.get("write_scopes"), kw.get("archetype"))
        out.append(r["id"])
    return out


def _claim(c, sid, tid):
    r = _call(c, sid, "team_task_update", task_id=tid, expected_revision=1, action="claim")
    assert r["ok"], r
    return r


def _complete(c, sid, tid, result="做完了", revision=2):
    return _call(c, sid, "team_task_update", task_id=tid, expected_revision=revision,
                 action="complete", result=result)


def _board(sid=LEAD_SID):
    return ST.load(sid)


def _sessions():
    with SM._sessions_lock:
        return dict(SM._sessions)


def _code(r):
    return (r.get("ok"), r.get("code"))


# ================================================================ 身份

@pytest.mark.parametrize("sid", ["", "no-such-session"])
def test_a_sid_that_is_not_a_live_session_is_refused(env, app, sid):
    assert _code(_call(app, sid, "team_task_list")) == (False, "TEAM_CALLER_UNKNOWN")
    r = app.post(BASE + "/call", json={"tool": "team_task_list", "args": {}}).get_json()
    assert _code(r) == (False, "TEAM_CALLER_UNKNOWN")


def test_a_closed_session_is_refused(env, app):
    _lead(env)._closed = True
    assert _code(_call(app, LEAD_SID, "team_task_list")) == (False, "TEAM_CALLER_UNKNOWN")


def test_a_session_with_the_team_off_cannot_use_team_tools(env, app):
    _lead(env, team=False)
    for tool in ("team_task_list", "team_task_create", "team_spawn"):
        assert _code(_call(app, LEAD_SID, tool)) == (False, "TEAM_DISABLED"), tool


def test_a_vision_session_is_never_a_team_member(env, app):
    env.put(FakeSession("vision-1", is_vision=True, hidden=True, team_root=LEAD_SID))
    assert _code(_call(app, "vision-1", "team_task_list")) == (False, "TEAM_DISABLED")


def test_member_identity_comes_from_the_session_not_from_the_request(env, app):
    """成员调工具不用报自己是谁：后端按会话对象认。参数里就算写了别的名字也没用。"""
    _lead(env)
    _member(env)
    tid = _task()[0]
    r = _call(app, MEM_SID, "team_task_update", task_id=tid, expected_revision=1,
              action="claim", name="别人")
    assert r["ok"] and r["owner"] == "worker#1"


def test_a_member_whose_registration_does_not_match_is_refused(env, app):
    """会话说自己是 worker#1，但板上登记的不是这个 sid → 拒。"""
    _lead(env)
    SVC.add_member(LEAD_SID, LEAD, "some-other-sid", "worker", "worker#1")
    env.put(FakeSession(MEM_SID, team_root=LEAD_SID, team_name="worker#1"))
    assert _code(_call(app, MEM_SID, "team_task_list")) == (False, "TEAM_MEMBER_NOT_FOUND")


def test_a_session_with_a_root_but_no_name_is_not_a_member(env, app):
    _lead(env)
    env.put(FakeSession(MEM_SID, team_root=LEAD_SID, team_name=None))
    assert _code(_call(app, MEM_SID, "team_task_list")) == (False, "TEAM_MEMBER_NOT_FOUND")


def test_members_lose_their_tools_when_the_lead_switches_the_team_off(env, app):
    _lead(env, team=False)
    _member(env)
    assert _code(_call(app, MEM_SID, "team_task_list")) == (False, "TEAM_DISABLED")
    assert _code(_call(app, MEM_SID, "team_report", task_id="task-1", text="x"))[1] == "TEAM_DISABLED"


def test_lead_team_switch_is_read_from_the_meta_when_the_lead_is_not_in_memory(env, app):
    _member(env)
    with SM._sessions_lock:
        SM._sessions.pop(LEAD_SID)
    META._meta[LEAD_SID] = {"sid": LEAD_SID, "team": False}
    assert _code(_call(app, MEM_SID, "team_task_list"))[1] == "TEAM_DISABLED"
    META._meta[LEAD_SID]["team"] = True
    assert _call(app, MEM_SID, "team_task_list")["ok"]


@pytest.mark.parametrize("sid, tool, code", [
    (MEM_SID, "team_spawn", "TEAM_LEAD_REQUIRED"),
    (MEM_SID, "team_send", "TEAM_LEAD_REQUIRED"),
    (MEM_SID, "team_wait", "TEAM_LEAD_REQUIRED"),
    (LEAD_SID, "team_report", "TEAM_TOOL_UNKNOWN"),
    (LEAD_SID, "ask_user", "TEAM_TOOL_UNKNOWN"),
    (LEAD_SID, "team_task_remove", "TEAM_TOOL_UNKNOWN"),
    (LEAD_SID, "", "TEAM_TOOL_UNKNOWN"),
])
def test_tools_outside_the_roles_list_are_refused_by_the_server(env, app, sid, tool, code):
    """server 端按角色裁剪 tools/list 只是省 token；真要挡在这儿。"""
    _lead(env)
    _member(env)
    assert _code(_call(app, sid, tool)) == (False, code), (sid, tool)


def test_a_member_cannot_reassign_even_through_the_update_tool(env, app):
    _lead(env)
    _member(env)
    tid = _task()[0]
    r = _call(app, MEM_SID, "team_task_update", task_id=tid, expected_revision=1,
              action="reassign", owner="worker#1")
    assert _code(r) == (False, "TEAM_LEAD_REQUIRED")
    assert _board()["tasks"][0]["owner"] is None


def test_a_non_object_args_is_treated_as_empty(env, app):
    _lead(env)
    r = app.post(BASE + "/call", json={"sid": LEAD_SID, "tool": "team_task_list",
                                       "args": "不是对象"}).get_json()
    assert r["ok"] and r["tasks"] == []


def test_an_unexpected_crash_is_reported_as_an_error_result(env, app, monkeypatch):
    _lead(env)

    def _bad(*a, **k):
        raise RuntimeError("板读不出来")

    monkeypatch.setattr(SVC, "list_tasks", _bad)
    r = _call(app, LEAD_SID, "team_task_list")
    assert _code(r) == (False, "TEAM_INTERNAL") and "板读不出来" in r["err"]
    assert "Traceback" not in json.dumps(r, ensure_ascii=False)


# ================================================================ 八个动作经 HTTP

def test_create_get_claim_complete_list_over_http(env, app):
    lead = _lead(env)
    _member(env, busy=True)            # 成员在干活：它调工具不影响负责人
    r = _call(app, LEAD_SID, "team_task_create", subject="登录接口", description="补上登录",
              write_scopes=["src\\api\\login.py"], archetype="worker")
    assert r["ok"] and r["id"] == "task-1" and r["status"] == "pending" and r["revision"] == 1
    assert r["write_scopes"] == ["src/api/login.py"] and r["archetype"] == "worker"
    g = _call(app, LEAD_SID, "team_task_get", task_id="task-1")
    assert g["ok"] and g["description"] == "补上登录"
    assert _claim(app, MEM_SID, "task-1")["status"] == "in_progress"
    lead.busy = False                  # 负责人空闲了
    d = _complete(app, MEM_SID, "task-1", "做完了，自测通过")
    assert d["ok"] and d["status"] == "completed" and d["result"] == "做完了，自测通过"
    lst = _call(app, LEAD_SID, "team_task_list", status="completed")
    assert [t["id"] for t in lst["tasks"]] == ["task-1"] and lst["unreviewed"] == 1
    # 认领太轻不叫负责人；完成叫了——负责人空闲，直接发一条机器消息
    assert lead.sent == [(NOTE + "worker#1 完成了任务 task-1：做完了，自测通过", False)]


def test_fields_that_are_not_given_are_not_taken_as_given(env, app):
    """建任务不给依赖 / 写范围 / 原型就是默认值；改任务没给的字段不动。"""
    _lead(env)
    r = _call(app, LEAD_SID, "team_task_create", subject="只给标题", description="说明")
    assert r["ok"] and r["blocked_by"] == [] and r["write_scopes"] == []
    assert r["archetype"] is None and r["result"] == "" and r["reports"] == []
    r = _call(app, LEAD_SID, "team_task_update", task_id="task-1", expected_revision=1,
              action="edit", subject="改了标题")
    assert r["ok"] and r["subject"] == "改了标题" and r["description"] == "说明"
    r = _call(app, LEAD_SID, "team_task_update", task_id="task-1", expected_revision=2,
              action="edit")
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT"), "edit 至少给一个字段"
    r = _call(app, LEAD_SID, "team_task_update", task_id="task-1", expected_revision=3,
              action="不存在的动作")
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT")
    r = _call(app, LEAD_SID, "team_task_update", task_id="task-1", expected_revision=3)
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT"), "不给 action 也不炸"
    r = _call(app, LEAD_SID, "team_task_create", description="没有标题")
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT")
    assert _board()["tasks"][0]["subject"] == "改了标题", "板上只有那一次成功的改动"


def test_stale_revision_carries_the_current_one_back(env, app):
    _lead(env)
    _task()
    r = _call(app, LEAD_SID, "team_task_update", task_id="task-1", expected_revision=7,
              action="edit", subject="x")
    assert _code(r) == (False, "TEAM_TASK_STALE_REVISION")
    assert r["data"] == {"task_id": "task-1", "current_revision": 1}


def test_list_filters_are_passed_through(env, app):
    _lead(env)
    t1, t2 = _task(2)
    _call(app, LEAD_SID, "team_task_update", task_id=t2, expected_revision=1,
          action="reassign", owner="lead")
    lst = lambda **kw: [t["id"] for t in _call(app, LEAD_SID, "team_task_list", **kw)["tasks"]]  # noqa: E731
    assert lst(unowned=True) == [t1] and lst(owner="lead") == [t2]
    assert lst(status="in_progress") == [t2]
    assert lst(ready=True) == [t1], "就绪 = 待认领且依赖都完成了；进行中的不算"
    p = _call(app, LEAD_SID, "team_task_list", limit=1)
    assert [t["id"] for t in p["tasks"]] == [t1] and p["next_cursor"] == 1
    assert [t["id"] for t in _call(app, LEAD_SID, "team_task_list", limit=1, cursor=1)["tasks"]] == [t2]
    assert _code(_call(app, LEAD_SID, "team_task_list", owner="lead", unowned=True))[1] == (
        "TEAM_INVALID_ARGUMENT")


# ================================================================ 成员动了，负责人怎么知道

def test_a_free_lead_gets_one_machine_message(env, app):
    lead = _lead(env)
    _member(env)
    _task()
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1", "做完了，自测通过")["ok"]
    assert lead.sent == [(NOTE + "worker#1 完成了任务 task-1：做完了，自测通过", False)]
    assert lead.machine == [] and lead.inbox == []


def test_a_busy_lead_gets_the_notes_folded_into_its_inbox(env, app):
    lead = _lead(env, busy=True)
    _member(env)
    _task(2)
    _claim(app, MEM_SID, "task-1")
    _complete(app, MEM_SID, "task-1", "做完了")
    _claim(app, MEM_SID, "task-2")
    _complete(app, MEM_SID, "task-2", "也做完了")
    assert lead.sent == [], "负责人在回复：不抢它的回合"
    assert lead.machine == [("worker#1 完成了任务 task-1：做完了", "team"),
                            ("worker#1 完成了任务 task-2：也做完了", "team")], \
        "两次都并进收件箱（同 key 合并由会话做）"


def test_nothing_is_delivered_while_the_lead_is_waiting_in_team_wait(env, app):
    lead = _lead(env, busy=True)
    _member(env)
    _task()
    with TR._wait_lock:
        TR._waiting[LEAD_SID] = 1
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1")["ok"]
    assert lead.sent == [] and lead.machine == [], "在等的人由 poll 自己看到"
    with TR._wait_lock:
        assert TR._waiting == {LEAD_SID: 1}, "别人挂着的标记不归这次调用清"


def test_claiming_is_too_small_to_wake_the_lead(env, app):
    lead = _lead(env)
    _member(env)
    _task()
    assert _claim(app, MEM_SID, "task-1")["ok"]
    assert lead.sent == []
    assert [e["kind"] for e in _board()["events"]] == ["spawn", "create", "claim"], \
        "但流水里有，等的人看得到"


def test_a_member_creating_a_task_wakes_the_lead(env, app):
    lead = _lead(env)
    _member(env)
    _task()
    r = _call(app, MEM_SID, "team_task_create", subject="我拆出来的子任务", description="d")
    assert r["ok"] and r["id"] == "task-2"
    assert lead.sent == [(NOTE + "worker#1 新建了任务 task-2：我拆出来的子任务", False)]


@pytest.mark.parametrize("action, args, expect", [
    ("release", {}, "worker#1 把任务 task-1 放回了待认领：任务1"),
    ("reopen", {}, "worker#1 重新打开了任务 task-1：任务1"),
    ("edit", {"subject": "改名"}, "worker#1 改了任务 task-1：改名"),
    ("set_dependencies", {"blocked_by": []}, "worker#1 改了任务 task-1 的依赖：任务1"),
    ("delete", {}, "worker#1 删除了任务 task-1：任务1"),
])
def test_every_member_write_except_claim_wakes_the_lead(env, app, action, args, expect):
    lead = _lead(env)
    _member(env)
    _task()
    _claim(app, MEM_SID, "task-1")
    if action == "reopen":               # 已完成的任务才能重新打开
        _complete(app, MEM_SID, "task-1", "x")
        lead.sent.clear()
        lead.busy = False                 # 上一次通知把负责人算作在回复：放它空闲
    r = _call(app, MEM_SID, "team_task_update", task_id="task-1",
              expected_revision=_board()["tasks"][0]["revision"], action=action, **args)
    assert r["ok"], r
    assert lead.sent == [(NOTE + expect, False)]


def _review_pair(app):
    """一个实施任务 + 一个指向它的审核任务；实施任务已由成员做完，审核任务可以认领了。"""
    SVC.create(LEAD_SID, LEAD, "实现登录", "d")
    SVC.create(LEAD_SID, LEAD, "审核登录实现", "d", ["task-1"], None, "reviewer")
    _claim(app, MEM_SID, "task-1")
    _complete(app, MEM_SID, "task-1", "实现完了")


def test_a_review_verdict_is_worded_as_a_verdict_and_names_the_reviewed_task(env, app):
    lead = _lead(env)
    _member(env)
    _review_pair(app)
    _claim(app, MEM_SID, "task-2")
    lead.sent.clear()
    lead.busy = False
    _complete(app, MEM_SID, "task-2", "FAIL\nsrc/a.py:12 空指针")
    assert lead.sent == [(NOTE + "worker#1 对 task-1 的审核结论：FAIL", False)]


def test_a_review_whose_first_line_is_not_pass_or_fail_says_so(env, app):
    lead = _lead(env)
    _member(env)
    _review_pair(app)
    _claim(app, MEM_SID, "task-2")
    lead.sent.clear()
    lead.busy = False
    _complete(app, MEM_SID, "task-2", "看过了，没什么问题")
    assert lead.sent == [(NOTE + "worker#1 对 task-1 的审核结论：见任务（结论首行没写 PASS / FAIL）",
                          False)]


def test_a_report_wakes_the_lead_with_its_text(env, app):
    lead = _lead(env)
    _member(env)
    _task()
    r = _call(app, MEM_SID, "team_report", task_id="task-1", text="接口返回的格式文档里没写，需要你定")
    assert r["ok"] and (r["task"], r["seq"]) == ("task-1", 3)
    assert lead.sent == [(NOTE + "worker#1 汇报 task-1：接口返回的格式文档里没写，需要你定", False)]
    assert _board()["tasks"][0]["reports"][0]["text"] == "接口返回的格式文档里没写，需要你定"
    assert _board()["tasks"][0]["revision"] == 1, "汇报是附注，不改任务的 revision"


def test_a_lead_whose_process_was_collected_is_revived_before_the_note_is_sent(env, app):
    lead = _lead(env, alive=False)
    _member(env)
    _task()
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1")["ok"]
    assert lead.revives == [False]
    assert lead.sent == [(NOTE + "worker#1 完成了任务 task-1：做完了", False)]


def test_a_lead_that_cannot_be_revived_is_left_alone_and_the_event_stays_on_the_board(env, app):
    lead = _lead(env, alive=False, revive_ok=False)
    _member(env)
    _task()
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1")["ok"]
    assert lead.revives == [False] and lead.sent == [] and lead.machine == []
    assert _board()["tasks"][0]["status"] == "completed", "负责人回来后 team_wait 看得到"


def test_a_lead_that_refuses_the_note_keeps_it_in_its_inbox(env, app):
    lead = _lead(env, send_ok=False)
    _member(env)
    _task()
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1")["ok"]
    assert len(lead.sent) == 1 and len(lead.machine) == 1, "发不出去就并进收件箱，不丢"


def test_a_closed_lead_is_left_alone(env, app):
    lead = _lead(env)
    lead._closed = True
    _member(env)
    _task()
    assert _claim(app, MEM_SID, "task-1")["ok"]
    assert _complete(app, MEM_SID, "task-1")["ok"]
    assert lead.sent == [] and lead.machine == []


def test_the_note_names_the_member_that_moved(env, app):
    lead = _lead(env, busy=True)
    _member(env, name="worker#1")
    _member(env, sid=MEM2, name="reviewer#1")
    _task()
    _claim(app, MEM2, "task-1")
    _complete(app, MEM2, "task-1", "ok")
    assert lead.machine == [("reviewer#1 完成了任务 task-1：ok", "team")]


def test_a_failed_member_write_wakes_nobody(env, app):
    lead = _lead(env)
    _member(env)
    _task()
    r = _call(app, MEM_SID, "team_task_update", task_id="task-1", expected_revision=9,
              action="complete", result="x")
    assert _code(r)[1] == "TEAM_TASK_STALE_REVISION"
    assert lead.sent == [] and lead.machine == []


# ---- 用户点过「停止」的负责人：不被成员的完成拉起来 ----

def test_a_lead_the_user_stopped_is_not_revived_or_sent_anything(env, app):
    """停止之后负责人的进程是被杀的、不忙：成员完成本来会走「复活 + 直接发」那条路。"""
    lead = _lead(env, alive=False)
    lead._team_halt = True
    _member(env)
    _task()
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1", "做完了")["ok"]
    assert lead.revives == [] and lead.sent == [], "不复活、不发：通知不是拉起它的理由"
    assert lead.machine == [("worker#1 完成了任务 task-1：做完了", "team")], \
        "交给会话压着（真会话里它不进收件箱，见 test_team_session）"
    assert TR._delivered[LEAD_SID] == _board()["seq"], "水位照旧推进，同负责人在忙那条路"


def test_a_lead_the_user_speaks_to_again_is_woken_as_usual(env, app):
    lead = _lead(env, alive=False)
    lead._team_halt = True
    _member(env)
    _task(2)
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1", "做完了")["ok"]
    assert lead.revives == [] and lead.sent == []
    lead._team_halt = False                     # 用户又开口了
    _claim(app, MEM_SID, "task-2")
    assert _complete(app, MEM_SID, "task-2", "也做完了")["ok"]
    assert lead.revives == [False]
    assert lead.sent == [(NOTE + "worker#1 完成了任务 task-2：也做完了", False)], \
        "对照：叫停一解除，同样的完成照常把负责人叫起来"


def test_a_stopped_lead_is_held_even_while_its_old_wait_flag_is_still_up(env, app):
    """停止的那一下负责人可能还挂在 team_wait 里（标记要等 poll 自己返回才撤）：那个回合
    已经被杀了，交给 poll 等于丢掉——照旧压着。"""
    lead = _lead(env, alive=False)
    lead._team_halt = True
    _member(env)
    _task()
    with TR._wait_lock:
        TR._waiting[LEAD_SID] = 1
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1", "做完了")["ok"]
    assert lead.machine == [("worker#1 完成了任务 task-1：做完了", "team")], "压给会话，不交给 poll"
    assert lead.revives == [] and lead.sent == []


def test_the_stop_button_is_a_halt_but_send_now_is_not(env, app):
    stop = _lead(env, "lead-session-0002", busy=True)
    assert app.post("/api/harness/interrupt", json={"sid": stop.sid}).get_json() == {"ok": True}
    assert stop.interrupts == [True], "「停止」告诉会话：叫停团队"
    now = _lead(env, "lead-session-0003", busy=True)
    r = app.post("/api/harness/queue_act",
                 json={"sid": now.sid, "id": "u1", "act": "now"}).get_json()
    assert r == {"ok": True} and now.interrupts == [False], "「立即发送」是换一条发，不是叫停"


def test_with_a_real_session_a_stopped_lead_is_neither_revived_nor_pumped(
        env, app, tmp_path, monkeypatch):
    """真会话走一遍：在忙时入账 → 用户停止 → 进程被杀 → 成员又完成 → 用户再开口。"""
    lead = env.put(SM.HarnessSession(LEAD_SID, cwd=str(tmp_path)))
    sent, revives = [], []

    def _send(text, images=None, files=None, boundary=True, cmd=None, skip_capacity=False):
        sent.append((text, boundary))
        return True, None

    monkeypatch.setattr(lead, "send_message", _send)
    monkeypatch.setattr(lead, "revive_if_dead",
                        lambda fresh=False: revives.append(fresh) or True)
    _member(env)
    _task(2)
    lead.busy = True                      # 负责人在回复：通知进收件箱
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1", "做完了")["ok"]
    assert sent == [] and [e["text"] for e in lead._inbox_snapshot()[0]] == [
        "worker#1 完成了任务 task-1：做完了"]

    lead.team_halt()                      # 用户点「停止」：进程被杀，不忙了
    lead.alive, lead.busy = False, False
    assert lead._inbox_snapshot()[0] == [], "账本里没有它了"
    lead._PUMP_DELAY = 0.01
    lead._queue_pump()
    time.sleep(0.05)
    assert sent == [], "回合终结的泵跑了：账本里没有通知，发不出东西"

    _claim(app, MEM_SID, "task-2")
    assert _complete(app, MEM_SID, "task-2", "也做完了")["ok"]
    assert revives == [] and sent == [], "停止之后成员完成：不复活负责人、不发通知"

    lead.busy = True                      # 用户又开口了（这一回合在跑）
    lead._team_resume()
    assert [e["text"] for e in lead._inbox_snapshot()[0] if e.get("machine")] == [
        "worker#1 完成了任务 task-1：做完了\nworker#1 完成了任务 task-2：也做完了"], \
        "压下的两条并成一条，等这一回合结束时补投"


# ================================================================ poll

def _poll(app, **body):
    return app.post(BASE + "/poll", json=body).get_json()


def test_poll_returns_member_events_right_away_with_the_tasks_they_touch(env, app):
    _lead(env)
    _member(env)
    _task()
    _claim(app, MEM_SID, "task-1")
    _call(app, MEM_SID, "team_report", task_id="task-1", text="进行中")
    r = _poll(app, sid=LEAD_SID, wait_s=0, since_seq=0)
    assert r["ok"] and r["timeout"] is False and r["seq"] == 4
    assert [(e["kind"], e["actor"], e["task"]) for e in r["events"]] == [
        ("claim", "worker#1", "task-1"), ("report", "worker#1", "task-1")]
    assert [t["id"] for t in r["tasks"]] == ["task-1"]
    t = r["tasks"][0]
    assert t["status"] == "in_progress" and t["reports"][0]["text"] == "进行中"
    assert "description" in t, "现状是整份任务视图"
    assert r["unreviewed"] == 0
    # 汇报刚才已经直接交给空闲的负责人了：不带起点再来，从水位起，不重复给
    assert _poll(app, sid=LEAD_SID, wait_s=0)["timeout"] is True


def test_poll_does_not_count_the_leads_own_actions(env, app):
    _lead(env)
    _task(3)
    r = _poll(app, sid=LEAD_SID, wait_s=0)
    assert r["ok"] and r["timeout"] is True and r["events"] == [] and r["tasks"] == []
    assert r["seq"] == 3, "板上的流水号照给"


def test_poll_starts_from_the_water_mark_when_since_is_not_given(env, app):
    _lead(env)
    _member(env)
    _task()
    assert _board()["seq"] == 2
    _claim(app, MEM_SID, "task-1")
    with TR._wait_lock:
        TR._delivered[LEAD_SID] = _board()["seq"]        # 这些已经交到负责人手里了
    assert _poll(app, sid=LEAD_SID, wait_s=0)["events"] == []
    r = _poll(app, sid=LEAD_SID, wait_s=0, since_seq=0)
    assert [e["kind"] for e in r["events"]] == ["claim"]
    r = _poll(app, sid=LEAD_SID, wait_s=0, since_seq="abc")
    assert r["ok"] and [e["kind"] for e in r["events"]] == ["claim"], "坏起点按 0 算"


def test_poll_waits_until_something_happens_or_the_time_runs_out(env, app):
    _lead(env)
    _member(env)
    _task()
    t0 = time.time()
    r = _poll(app, sid=LEAD_SID, wait_s=0.3)
    assert r["timeout"] is True and 0.25 <= time.time() - t0 <= 1.5, "等不到就等满，不早回也不拖"

    def _later():
        time.sleep(0.15)
        _claim(app, MEM_SID, "task-1")

    th = threading.Thread(target=_later)
    th.start()
    t0 = time.time()
    r = _poll(app, sid=LEAD_SID, wait_s=2)
    th.join(3)
    assert r["timeout"] is False and [e["kind"] for e in r["events"]] == ["claim"]
    assert time.time() - t0 < 1.2, "有事件就立刻回，不等满"


def test_poll_is_marked_as_waiting_while_it_blocks_and_not_afterwards(env, app):
    _lead(env)
    _member(env)
    _task()
    seen = {}

    def _watch():
        time.sleep(0.1)
        with TR._wait_lock:
            seen["waiting"] = dict(TR._waiting)

    th = threading.Thread(target=_watch)
    th.start()
    assert _poll(app, sid=LEAD_SID, wait_s=0.4)["timeout"] is True
    th.join(3)
    assert seen["waiting"] == {LEAD_SID: 1}
    assert TR._waiting == {}


def test_the_waiting_flag_is_cleared_even_when_the_poll_crashes(env, app, monkeypatch):
    _lead(env)

    def _boom(*a, **k):
        raise RuntimeError("板读不出来")

    monkeypatch.setattr(SVC, "changes_since", _boom)
    with pytest.raises(RuntimeError):
        app.post(BASE + "/poll", json={"sid": LEAD_SID, "wait_s": 1})
    assert TR._waiting == {}, "标记不清的话，之后成员的完成永远不会投递"


def test_a_write_while_the_lead_is_still_marked_as_waiting_is_taken_only_by_the_poll(
        env, app, monkeypatch):
    """循环里的读板时成员写了（标记还在）：不投递，poll 自己带走。"""
    _lead(env)
    _member(env)
    _task()
    real = SVC.changes_since
    state = {"n": 0}

    def _read(root, since):
        state["n"] += 1
        if state["n"] == 1:
            with TR._wait_lock:
                assert TR._waiting == {LEAD_SID: 1}
            _claim(app, MEM_SID, "task-1")
            _complete(app, MEM_SID, "task-1", "done")
        return real(root, since)

    monkeypatch.setattr(SVC, "changes_since", _read)
    r = _poll(app, sid=LEAD_SID, wait_s=0)
    assert [e["kind"] for e in r["events"]] == ["claim", "complete"]
    assert _sessions()[LEAD_SID].sent == [], "在等的人由 poll 带：不投递"


def test_a_write_between_dropping_the_flag_and_the_last_read_is_not_lost(
        env, app, monkeypatch):
    """撤标记之后、最后一次读板之前成员写了：poll 读得到，成员那边也投递——两条路
    都到。重复一次无害，丢一次不行。"""
    _lead(env)
    _member(env)
    _task()
    real = SVC.changes_since
    state = {"n": 0}

    def _read(root, since):
        state["n"] += 1
        if state["n"] == 2:
            with TR._wait_lock:
                assert TR._waiting == {}, "此刻标记已经撤了"
            _claim(app, MEM_SID, "task-1")
            _complete(app, MEM_SID, "task-1", "done")
        return real(root, since)

    monkeypatch.setattr(SVC, "changes_since", _read)
    r = _poll(app, sid=LEAD_SID, wait_s=0)
    assert [e["kind"] for e in r["events"]] == ["claim", "complete"]
    assert _sessions()[LEAD_SID].sent == [(NOTE + "worker#1 完成了任务 task-1：done", False)]


def test_a_write_after_the_last_read_goes_down_the_delivering_path(env, app, monkeypatch):
    """最后一次读完了才写：poll 没看到，但标记已撤——成员那边的通知发得出去。"""
    _lead(env)
    _member(env)
    _task()
    real = SVC.changes_since
    state = {"n": 0}

    def _read(root, since):
        state["n"] += 1
        out = real(root, since)
        if state["n"] == 2:
            _claim(app, MEM_SID, "task-1")
            _complete(app, MEM_SID, "task-1", "done")
        return out

    monkeypatch.setattr(SVC, "changes_since", _read)
    r = _poll(app, sid=LEAD_SID, wait_s=0)
    assert r["timeout"] is True and r["events"] == [], "poll 没看到（读在写之前）"
    assert _sessions()[LEAD_SID].sent == [(NOTE + "worker#1 完成了任务 task-1：done", False)], \
        "两条路总有一条到：这一条走的是投递"


def test_poll_advances_the_water_mark_only_when_it_returns_events(env, app):
    _lead(env)
    _member(env)
    _task()
    assert _poll(app, sid=LEAD_SID, wait_s=0)["timeout"] is True
    assert TR._delivered == {}
    _claim(app, MEM_SID, "task-1")
    r = _poll(app, sid=LEAD_SID, wait_s=0)
    assert r["events"] and TR._delivered[LEAD_SID] == r["seq"]
    assert _poll(app, sid=LEAD_SID, wait_s=0)["timeout"] is True, "下一次从水位起：不重复给"


def test_poll_filters_by_task_but_keeps_team_wide_events(env, app):
    _lead(env)
    _member(env)
    t1, t2 = _task(2)
    _claim(app, MEM_SID, t2)
    r = _poll(app, sid=LEAD_SID, wait_s=0, task_ids=[t1])
    assert r["timeout"] is True and [t["id"] for t in r["tasks"]] == [t1], \
        "点名要的任务现状照给，别处的动静不吵"
    assert r["tasks"][0]["status"] == "pending"
    SVC.remove_member(LEAD_SID, "worker#1")
    r = _poll(app, sid=LEAD_SID, wait_s=0, task_ids=[t1])
    assert [e["kind"] for e in r["events"]] == ["member_removed"], "整队的事与任务无关，照报"


@pytest.mark.parametrize("who", ["member", "stranger", "off", "closed"])
def test_poll_answers_closed_for_anyone_who_is_not_a_lead(env, app, who):
    lead = _lead(env, team=(who != "off"))
    _member(env)
    lead._closed = (who == "closed")
    sid = {"member": MEM_SID, "stranger": "no-such"}.get(who, LEAD_SID)
    assert _poll(app, sid=sid, wait_s=2) == {"ok": True, "closed": True}


def test_wait_s_is_capped_at_four_seconds(env, app, own_sleep, monkeypatch):
    """单次 poll 至多挂 4 秒（后端看门狗的转储线在 5 秒）；坏值退回默认；负数与 0 不挂。"""
    _lead(env)
    box = types.SimpleNamespace(now=1000.0)
    own_sleep(lambda s: setattr(box, "now", box.now + s))
    monkeypatch.setattr(TR, "_now", lambda: box.now)
    monkeypatch.setattr(TR, "POLL_SLEEP", 0.5)
    assert TR.POLL_MAX_WAIT == 4
    assert _poll(app, sid=LEAD_SID, wait_s=999)["timeout"] is True
    assert 3.5 <= box.now - 1000.0 <= TR.POLL_MAX_WAIT + TR.POLL_SLEEP, "要 999 秒也只挂 4 秒"
    box.now = 1000.0
    _poll(app, sid=LEAD_SID, wait_s="abc")
    assert 3.5 <= box.now - 1000.0 <= TR.POLL_MAX_WAIT + TR.POLL_SLEEP, "坏值退回默认"
    box.now = 1000.0
    _poll(app, sid=LEAD_SID, wait_s=-3)
    assert box.now == 1000.0, "负数不挂"
    assert _poll(app, sid=LEAD_SID, wait_s=0)["timeout"] is True and box.now == 1000.0, "0 就是不挂"


# ================================================================ team_spawn

def _spawn(app, **args):
    return _call(app, LEAD_SID, "team_spawn", **args)


def test_spawn_registers_the_member_and_starts_its_session(env, app):
    _lead(env, model="kimi-k3", conn="Kimi", permission="confirm", think="high")
    r = _spawn(app, archetype="worker", brief="把登录接口补上，验收：跑通 tests/test_login.py")
    assert r["ok"], r
    assert (r["member"], r["archetype"], r["sent"]) == ("worker#1", "worker", True)
    assert (r["tasks"], r["deferred"], r["note"], r["reclaimed"]) == ([], [], "", [])
    m = _board()["members"][0]
    assert (m["name"], m["sid"], m["archetype"]) == ("worker#1", r["sid"], "worker")
    ms = _sessions()[r["sid"]]
    assert isinstance(ms, FakeSession) and ms.starts == 1
    assert (ms.team_root, ms.team_name, ms.team_archetype) == (LEAD_SID, "worker#1", "worker")
    assert (ms.cwd, ms.model, ms.conn, ms.permission, ms.think) == (
        "D:/work/proj", "kimi-k3", "Kimi", "confirm", "high"), "默认跟负责人"
    assert ms.title == "worker#1" and ms.scheme == "Kimi"
    assert ms.sent == [("把登录接口补上，验收：跑通 tests/test_login.py", True)]
    assert [e["kind"] for e in _board()["events"]] == ["spawn"]


def test_spawn_assigns_the_tasks_and_tells_the_member_about_them(env, app):
    _lead(env)
    t1, t2 = _task(2)
    r = _spawn(app, archetype="worker", brief="去做", task_ids=[t1, t2, t1])
    assert r["ok"] and r["tasks"] == [t1, t2]
    assert [(t["owner"], t["status"]) for t in _board()["tasks"]] == [("worker#1", "in_progress")] * 2
    text = _sessions()[r["sid"]].sent[0][0]
    assert text.startswith("去做\n\n【负责人分配给你的任务】")
    assert "- task-1：任务1" in text and "- task-2：任务2" in text
    assert text.count("- task-1：") == 1
    assert "team_task_get" in text and "PASS 或 FAIL" in text


def test_spawn_leaves_tasks_that_are_not_ready_alone_and_says_so(env, app):
    _lead(env)
    t1, t2 = _task(2, blocked_by=[None, ["task-1"]])
    r = _spawn(app, archetype="worker", brief="去做", task_ids=[t1, t2])
    assert r["ok"] and r["tasks"] == [t1] and len(r["deferred"]) == 1
    assert r["deferred"][0].startswith("task-2（") and "依赖" in r["deferred"][0]
    t = _board()["tasks"][1]
    assert (t["owner"], t["status"], t["revision"]) == (None, "pending", 1), "没指派成功的不动它"
    text = _sessions()[r["sid"]].sent[0][0]
    assert "- task-2（" in text and "现在还轮不到你，先别做" in text


def test_spawn_with_a_task_that_does_not_exist_leaves_no_member_behind(env, app):
    _lead(env)
    _task()
    r = _spawn(app, archetype="worker", brief="去做", task_ids=["task-1", "task-9"])
    assert _code(r) == (False, "TEAM_TASK_NOT_FOUND")
    assert _board()["members"] == [] and env.made == [], "校验在拉进程之前"


def test_spawn_names_the_member_after_the_archetype_and_honours_a_given_name(env, app):
    _lead(env)
    names = [_spawn(app, archetype=arch, brief="x", **kw)["member"]
             for arch, kw in (("reviewer", {}), ("reviewer", {}), ("worker", {"name": "我自己起的名"}))]
    assert names == ["reviewer#1", "reviewer#2", "我自己起的名"]
    assert _code(_spawn(app, archetype="worker", brief="做", name="reviewer#1"))[1] == "TEAM_NAME_TAKEN"
    assert _code(_spawn(app, archetype="worker", brief="做", name="lead"))[1] == "TEAM_INVALID_ARGUMENT"
    assert [m["name"] for m in _board()["members"]] == names


@pytest.mark.parametrize("args", [
    {},
    {"archetype": "worker"},
    {"archetype": "worker", "brief": "   "},
    {"archetype": "没有这个原型", "brief": "x"},
])
def test_spawn_validates_its_arguments_before_doing_anything(env, app, args):
    _lead(env)
    r = _spawn(app, **args)
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT"), r
    assert _board()["members"] == [] and env.made == []


def test_spawn_without_an_archetype_gives_a_general_member(env, app):
    """工具定义里原型是必填；模型要是没给，拉起的是一个不带身份说明的通用成员。"""
    _lead(env)
    r = _spawn(app, brief="做点杂事")
    assert r["ok"] and r["archetype"] is None and r["member"] == "member#1"
    assert _board()["members"][0]["archetype"] is None


LEAD_SCHEME = {"name": "Kimi", "models": [{"id": "kimi-k3", "ctx": 256000},
                                         {"id": "kimi-k2.6", "ctx": 1000000}]}
OTHER_SCHEME = {"name": "智谱", "models": [{"id": "glm-5.3", "ctx": 200000}]}


def _schemes(monkeypatch, default=LEAD_SCHEME):
    """方案表替身：只认这两个名字；默认方案（conn 空）由 default 给（None = 读不到）。
    真实的方案表在隔离沙箱里是空的，不给替身的话「读不到负责人的方案」那条路永远走不到别的分支。"""
    table = {"Kimi": LEAD_SCHEME, "智谱": OTHER_SCHEME}
    if default is not None:
        table[""] = default
    monkeypatch.setattr(TR, "_profile_for_conn",
                        lambda conn, cached=True: table.get(str(conn or "")) or None)


def test_spawn_keeps_members_on_the_leads_scheme(env, app, monkeypatch):
    """成员一律用负责人的方案（用户拍板 2026-12-08）：工作目录交给哪家服务商，由用户在
    负责人的模型菜单里定，负责人不该替用户决定。model 还是可以给，但只认负责人这个方案
    模型表里的；conn 点了别的方案就拒。"""
    _lead(env, model="kimi-k3", conn="Kimi")
    _schemes(monkeypatch)
    # 换档位：在负责人的方案里挑，成员的方案仍是负责人的
    r = _spawn(app, archetype="explorer", brief="查", model="kimi-k2.6")
    assert r["ok"], r
    ms = _sessions()[r["sid"]]
    assert (ms.model, ms.conn, ms.scheme) == ("kimi-k2.6", "Kimi", "Kimi")
    # 点名负责人的方案：收（等价于不给）
    r = _spawn(app, archetype="worker", brief="做", conn="Kimi")
    assert r["ok"], r
    assert _sessions()[r["sid"]].conn == "Kimi"
    # 别家才有的模型：拒——别的方案里有它也不去别家找
    r = _spawn(app, archetype="worker", brief="做", model="glm-5.3")
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT") and "Kimi" in r["err"], r
    # 点名别的方案：拒；连模型一起给也拒
    for args in ({"conn": "智谱"}, {"model": "kimi-k3", "conn": "智谱"}, {"conn": "没有这个方案"}):
        r = _spawn(app, archetype="worker", brief="做", **args)
        assert _code(r) == (False, "TEAM_INVALID_ARGUMENT") and "负责人的方案" in r["err"], (args, r)
    assert len(env.made) == 2 and len(_board()["members"]) == 2, "出错不留登记、不起进程"


def test_spawn_refuses_a_model_it_cannot_check(env, app, monkeypatch):
    """负责人的方案读不出来（配置坏了）时给了 model / conn：拒——不核对就把模型名下发，
    等于回到按模型名到处找。都不给照旧跟负责人一样。"""
    _lead(env, model="kimi-k3", conn="Kimi")
    monkeypatch.setattr(TR, "_profile_for_conn", lambda conn, cached=True: None)    # 方案表读不出来
    r = _spawn(app, archetype="worker", brief="做", model="kimi-k3")
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT") and env.made == [], r
    r = _spawn(app, archetype="worker", brief="做", conn="Kimi")
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT") and env.made == [], r
    r = _spawn(app, archetype="worker", brief="做")
    assert r["ok"], r
    ms = _sessions()[r["sid"]]
    assert (ms.model, ms.conn) == ("kimi-k3", "Kimi")


def test_spawn_on_the_default_scheme_accepts_its_name_and_refuses_others(env, app, monkeypatch):
    """负责人没选过方案（conn 空 = 默认方案）：点名默认方案的名字算同一家，成员记的仍是
    负责人的 conn；点了别的方案还是拒。"""
    _lead(env, model="kimi-k3")
    _schemes(monkeypatch)
    r = _spawn(app, archetype="worker", brief="做", model="kimi-k2.6", conn="Kimi")
    assert r["ok"], r
    assert (_sessions()[r["sid"]].model, _sessions()[r["sid"]].conn) == ("kimi-k2.6", None)
    r = _spawn(app, archetype="worker", brief="做", conn="智谱")
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT") and "负责人的方案" in r["err"], r
    assert len(env.made) == 1, "被拒的那次没起进程"


def test_six_members_can_work_at_once_not_seven(env, app):
    _lead(env)
    for _ in range(TR.MAX_ACTIVE_MEMBERS):
        r = _spawn(app, archetype="worker", brief="做")
        _sessions()[r["sid"]].busy = True
    r = _spawn(app, archetype="worker", brief="做")
    assert _code(r) == (False, "TEAM_SPAWN_LIMIT")
    assert len(r["data"]["active"]) == TR.MAX_ACTIVE_MEMBERS and "上限" in r["err"]
    assert len(_board()["members"]) == TR.MAX_ACTIVE_MEMBERS, "被拒的那次不留登记"
    first = _board()["members"][0]["sid"]
    _sessions()[first].busy = False
    assert _spawn(app, archetype="worker", brief="做")["ok"], "有人干完了：名额放出来"
    assert TR.MAX_ACTIVE_MEMBERS == 6


def _spawn_idle(app, **args):
    """拉起一个成员并让它干完活闲下来（收到 brief 后它本来在跑回合）。"""
    r = _spawn(app, **args)
    assert r["ok"], r
    SM._sessions[r["sid"]].busy = False
    return r


def test_an_idle_member_process_is_reclaimed_when_too_many_are_alive(env, app, monkeypatch):
    monkeypatch.setattr(TR, "MAX_LIVE_MEMBERS", 3)
    _lead(env)
    sids = [_spawn_idle(app, archetype="worker", brief="做")["sid"] for _ in range(3)]
    for i, sid in enumerate(sids):
        SM._sessions[sid].last_active = 100 * (i + 1)      # 第一个闲置最久
    r = _spawn(app, archetype="worker", brief="做")
    assert r["ok"] and r["reclaimed"] == ["worker#1"]
    assert SM._sessions[sids[0]].killed == [True]
    assert SM._sessions[sids[1]].alive and len(_board()["members"]) == 4, \
        "只回收闲置的：登记、上下文都留着，续聊时自动复活"


def test_a_busy_member_is_never_reclaimed_to_make_room(env, app, monkeypatch):
    monkeypatch.setattr(TR, "MAX_LIVE_MEMBERS", 2)
    _lead(env)
    a = _spawn(app, archetype="worker", brief="做")["sid"]            # 在干活
    b = _spawn_idle(app, archetype="worker", brief="做")["sid"]
    SM._sessions[a].last_active, SM._sessions[b].last_active = 1, 2  # a 更久没动，但它在忙
    r = _spawn(app, archetype="worker", brief="做")
    assert r["ok"] and r["reclaimed"] == ["worker#2"]
    assert SM._sessions[a].killed == []


def test_nothing_is_reclaimed_while_everyone_is_busy(env, app, monkeypatch):
    monkeypatch.setattr(TR, "MAX_LIVE_MEMBERS", 1)
    _lead(env)
    a = _spawn(app, archetype="worker", brief="做")["sid"]
    r = _spawn(app, archetype="worker", brief="做")
    assert r["ok"] and r["reclaimed"] == [] and SM._sessions[a].killed == []
    assert len(_board()["members"]) == 2, "没有闲置的可回收就照常拉起（上限只约束闲置的）"


def test_a_failed_start_takes_the_registration_back(env, app):
    _lead(env)
    real_make = env.make
    env.make = lambda sid, **kw: real_make(sid, start_error=OSError("claude 不在"), **kw)
    r = _spawn(app, archetype="worker", brief="做")
    assert _code(r) == (False, "TEAM_SPAWN_FAILED") and "claude 不在" in r["err"]
    assert _board()["members"] == []
    assert all(sid != m.sid for sid in _sessions() for m in env.made), "没进会话表"
    assert env.made[0]._closed is True and env.made[0].sent == []
    assert [e["kind"] for e in _board()["events"]] == ["spawn", "member_removed"], \
        "账本如实记下拉起过又撤回；成员表里没有它"


def test_a_failed_meta_save_takes_the_registration_back_too(env, app):
    """落档案失败也算没起来：进程起来了但档案里没有它，工具认不出这个成员——
    与拉起失败同样撤回（撤登记、关进程、不进会话表、不发首条说明）。"""
    _lead(env)
    real_make = env.make

    def _make(sid, **kw):
        m = real_make(sid, **kw)

        def _boom():
            raise OSError("档案被占用（测试替身）")
        m.sync_meta = _boom
        return m

    env.make = _make
    r = _spawn(app, archetype="worker", brief="做")
    assert _code(r) == (False, "TEAM_SPAWN_FAILED") and "档案被占用" in r["err"]
    assert _board()["members"] == []
    assert all(sid != m.sid for sid in _sessions() for m in env.made), "没进会话表"
    assert env.made[0]._closed is True and env.made[0].sent == []


def test_a_first_message_that_does_not_go_out_is_reported_not_hidden(env, app):
    _lead(env)
    real_make = env.make
    env.make = lambda sid, **kw: real_make(sid, send_ok=False, send_err="会话进程已退出", **kw)
    r = _spawn(app, archetype="worker", brief="做")
    assert r["ok"] and r["sent"] is False
    assert "team_send 重发" in r["note"] and "会话进程已退出" in r["note"]
    assert len(_board()["members"]) == 1, "成员在，只是首条说明没发出去"


def test_members_cannot_spawn(env, app):
    _lead(env)
    _member(env)
    r = _call(app, MEM_SID, "team_spawn", archetype="worker", brief="做")
    assert _code(r) == (False, "TEAM_LEAD_REQUIRED") and env.made == []


# ================================================================ team_send

def _send(app, **args):
    return _call(app, LEAD_SID, "team_send", **args)


def test_send_to_an_idle_member_sends(env, app):
    _lead(env)
    m = _member(env)
    assert _send(app, member="worker#1", text="复审一下 task-2") == {
        "ok": True, "member": "worker#1", "queued": False}
    assert m.sent == [("复审一下 task-2", True)]


def test_send_to_a_busy_member_queues_it_where_the_member_can_see(env, app):
    _lead(env)
    m = _member(env, busy=True)
    r = _send(app, member="worker#1", text="接着做")
    assert r["queued"] is True and m.inbox == ["接着做"] and m.sent == []


def test_send_revives_a_member_whose_process_was_collected(env, app):
    _lead(env)
    m = _member(env, alive=False)
    assert _send(app, member="worker#1", text="续聊")["ok"]
    assert m.revives == [False] and m.sent == [("续聊", True)]


def test_send_to_a_member_that_cannot_be_revived_says_so(env, app):
    _lead(env)
    m = _member(env, alive=False, revive_ok=False)
    r = _send(app, member="worker#1", text="续聊")
    assert _code(r) == (False, "TEAM_MEMBER_UNAVAILABLE") and m.sent == []


def test_send_rejects_unknown_members_and_empty_text(env, app):
    _lead(env)
    _member(env)
    assert _code(_send(app, member="没人", text="x")) == (False, "TEAM_MEMBER_NOT_FOUND")
    assert _code(_send(app, member="worker#1", text="  ")) == (False, "TEAM_INVALID_ARGUMENT")
    assert _sessions()[MEM_SID].sent == []


def test_send_reports_when_the_member_refuses_the_message(env, app):
    _lead(env)
    _member(env, send_ok=False, send_err="上下文已超窗")
    r = _send(app, member="worker#1", text="x")
    assert _code(r) == (False, "TEAM_SEND_FAILED") and "上下文已超窗" in r["err"]


def test_send_rebuilds_a_member_that_was_collected_from_its_meta(env, app, monkeypatch):
    _lead(env)
    _member(env)
    with SM._sessions_lock:
        SM._sessions.pop(MEM_SID)
    rebuilt = FakeSession(MEM_SID, team_root=LEAD_SID, team_name="worker#1")
    asked = []

    def _goc(sid):
        asked.append(sid)
        return rebuilt

    monkeypatch.setattr(TR, "_get_or_create", _goc)
    assert _send(app, member="worker#1", text="续聊")["ok"]
    assert asked == [MEM_SID] and rebuilt.sent == [("续聊", True)]


def test_members_cannot_send(env, app):
    _lead(env)
    _member(env)
    assert _code(_call(app, MEM_SID, "team_send", member="worker#1", text="x"))[1] == (
        "TEAM_LEAD_REQUIRED")


# ================================================================ 面板数据

def _overview(app, sid):
    return app.get(BASE + "/overview" + ("?sid=" + sid if sid else "")).get_json()


def test_overview_gives_the_board_the_lead_and_its_members(env, app):
    _lead(env, tool={"name": "Edit", "brief": "src/a.py", "at": 1},
          bg_shells={"t1": {"t0": 5, "desc": "pytest", "cmd": "pytest -q"}}, ctx_used_live=50000)
    _member(env, busy=True, tool={"name": "Bash", "brief": "npm test", "at": 2},
            bg_shells={"t2": {"t0": 6, "desc": "build", "cmd": "npm run build"}})
    _task()
    r = _overview(app, LEAD_SID)
    assert r["ok"] and r["board"]["root_sid"] == LEAD_SID and len(r["board"]["tasks"]) == 1
    assert r["board"]["summary"]["total"] == 1 and r["board"]["events"]
    assert (r["lead"]["sid"], r["lead"]["team"], r["lead"]["title"]) == (
        LEAD_SID, True, "负责人的会话")
    assert r["lead"]["alive"] is True and r["lead"]["busy"] is False
    assert (r["lead"]["tool"]["name"], r["lead"]["ctx_used"], r["lead"]["ctx_window"],
            r["lead"]["model"]) == ("Edit", 50000, 200000, "glm-5.3")
    mem = r["members"][0]
    assert (mem["name"], mem["sid"], mem["archetype"]) == ("worker#1", MEM_SID, "worker")
    assert mem["busy"] is True and mem["busy_since"] == 111 and mem["tool"]["brief"] == "npm test"
    assert r["bg_shells"] == [{"t0": 5, "desc": "pytest", "cmd": "pytest -q"},
                              {"t0": 6, "desc": "build", "cmd": "npm run build",
                               "member": "worker#1"}], "后台任务聚合负责人与成员的"
    assert [a["id"] for a in r["archetypes"]] == ["reviewer", "designer", "explorer", "worker"]
    assert all(set(a) == {"id", "title", "brief"} for a in r["archetypes"]), "不带整段身份说明"
    assert r["limits"] == {"active": 6, "live": 12}


def test_overview_for_a_member_shows_its_leads_board(env, app):
    _lead(env)
    _member(env)
    _task()
    r = _overview(app, MEM_SID)
    assert r["board"]["root_sid"] == LEAD_SID and r["lead"]["sid"] == LEAD_SID


def test_overview_without_a_sid_is_not_a_board(env, app):
    """/overview 只认真的会话：没有 sid 不是「一块空板」，是 404（面板在没选会话时
    不发这个请求）。"""
    r = app.get(BASE + "/overview")
    assert r.status_code == 404 and r.get_json()["code"] == "TEAM_CALLER_UNKNOWN"
    assert not os.path.exists(ST.board_dir()), "被拒的请求不落盘"


def test_overview_reads_the_lead_switch_and_title_from_meta_when_not_in_memory(env, app):
    _member(env)
    with SM._sessions_lock:
        SM._sessions.pop(LEAD_SID)
    META._meta[LEAD_SID] = {"sid": LEAD_SID, "team": False, "title": "档案里的标题"}
    r = _overview(app, LEAD_SID)
    assert r["lead"]["team"] is False and r["lead"]["title"] == "档案里的标题"
    with SM._sessions_lock:
        SM._sessions.pop(MEM_SID)
    r = _overview(app, LEAD_SID)
    assert r["members"][0]["alive"] is False and r["members"][0]["busy"] is False, \
        "不在内存的成员：没在跑"


def test_overview_never_writes_the_board(env, app):
    _lead(env)
    _task()
    before = json.dumps(_board(), sort_keys=True, ensure_ascii=False)
    for sid in ("", LEAD_SID, "no-such"):
        _overview(app, sid)
    assert json.dumps(_board(), sort_keys=True, ensure_ascii=False) == before
    assert app.post(BASE + "/overview", json={"sid": LEAD_SID}).status_code == 405, "只读"


def _files(d):
    """目录里每个文件的名字与字节内容（没这个目录就是空）。断言「没被动过」之前它
    自己先被验过（test_files_helper_notices_a_change）。"""
    out = {}
    for dp, _dn, fn in os.walk(d):
        for n in fn:
            p = os.path.join(dp, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, d)] = f.read()
    return out


def test_files_helper_notices_a_change(tmp_path):
    """比对函数自检：没动要报相同；改一个字节、多一个文件都要报不同。"""
    (tmp_path / "a.json").write_bytes(b"1")
    a = _files(tmp_path)
    assert _files(tmp_path) == a, "没动的时候要报相同"
    (tmp_path / "a.json").write_bytes(b"2")
    b = _files(tmp_path)
    assert b != a, "内容变了要报不同"
    (tmp_path / "b.json").write_bytes(b"1")
    assert _files(tmp_path) != b, "多出文件要报不同"


_FORGED_SIDS = ["..\\config", "../config", "..", ".", "a/b", "a\\b", "..\\..\\x",
                "lead-session-0001\\..\\..\\config", "", "no-such-session"]


def test_overview_refuses_sids_that_are_not_sessions_and_touches_nothing(env, app, tmp_path):
    """读接口不许把请求里的串当板名用（板名会进文件路径）。伪造的 sid：404；板目录
    里外不多出文件，它想碰的那两个 .json 一个字节都不动。"""
    _lead(env)
    _task()
    sibling = tmp_path / "config.json"                 # 板目录的兄弟：..\\config 指向它
    sibling.write_text('{"theme": "dark"}', encoding="utf-8")
    outside = tmp_path.parent / (tmp_path.name + "-victim")
    outside.mkdir()
    (outside / "victim.json").write_text('{"owner": "someone"}', encoding="utf-8")
    forged = _FORGED_SIDS + [str(outside / "victim"), str(outside / "victim").replace("\\", "/")]
    before = (_files(tmp_path), _files(outside))
    for sid in forged:
        r = app.get(BASE + "/overview", query_string={"sid": sid})
        assert r.status_code == 404, sid
        assert r.get_json()["code"] == "TEAM_CALLER_UNKNOWN", sid
    assert (_files(tmp_path), _files(outside)) == before, "被拒的请求不许动任何文件、不许多出文件"
    # 对照：同一个接口对真的会话照常回数据——上面那些 404 不是接口坏了
    assert _overview(app, LEAD_SID)["ok"] is True
    assert (_files(tmp_path), _files(outside)) == before


def test_even_past_the_entry_a_forged_root_cannot_reach_other_files(env, tmp_path):
    """第二道防线：就算有人把请求串原样当板名传进来（入口校验被绕过、或别的调用方
    没校验——修好之前 /overview 对不认识的 sid 正是这么做的），store 也只认会话 sid
    的样子，读不到板目录外面的任何文件。名字合法但会话不存在的不归它管：那是
    「没有板」，读回空板（入口负责回 404）。"""
    (tmp_path / "config.json").write_text('{"theme": "dark"}', encoding="utf-8")
    before = _files(tmp_path)
    shapes = [s for s in _FORGED_SIDS if s != "no-such-session"]
    for root in shapes + [str(tmp_path / "config"), "..\\config.json"]:
        with pytest.raises(ST._T.TeamError) as ei:
            SVC.overview(root)
        assert ei.value.code == "TEAM_INVALID_ARGUMENT", root
    assert SVC.overview("no-such-session")["tasks"] == [], "对照：合法的名字只是没有板"
    assert _files(tmp_path) == before, "坏的是「把它当坏件改名、再写一块空板」这条路"
    assert not (tmp_path / "team").exists()


def test_delete_skips_the_team_cascade_for_a_forged_sid(env, app, tmp_path):
    """/delete 的请求体里那个 sid 也会流进团队级联：不像会话标识的直接跳过。"""
    (tmp_path / "config.json").write_text('{"theme": "dark"}', encoding="utf-8")
    before = _files(tmp_path)
    for sid in _FORGED_SIDS[:8] + [str(tmp_path / "config")]:
        assert app.post("/api/harness/delete", json={"sid": sid}).status_code == 200, sid
    assert _files(tmp_path) == before, "删会话不许删到板目录外面的文件"
    assert not (tmp_path / "team").exists()


# ================================================================ 开关

def _mode(app, sid=LEAD_SID, **body):
    return app.post(BASE + "/mode", json=dict(body, sid=sid)).get_json()


def test_switching_off_relaunches_an_idle_live_process(env, app):
    lead = _lead(env)
    r = _mode(app, on=False)
    assert (r["ok"], r["on"], r["stopped"]) == (True, False, [])
    assert lead.team is False and lead.killed == [True] and lead.revives == [True]
    assert _code(_call(app, LEAD_SID, "team_task_list"))[1] == "TEAM_DISABLED"


def test_switching_on_after_off_relaunches_too(env, app):
    lead = _lead(env, team=False)
    assert _mode(app, on=True)["on"] is True
    assert lead.team is True and lead.killed == [True] and lead.revives == [True]


def test_switching_off_keeps_the_board_and_the_members(env, app):
    _lead(env)
    _member(env)
    _task()
    before = json.dumps(_board(), sort_keys=True, ensure_ascii=False)
    assert _mode(app, on=False)["ok"]
    assert json.dumps(_board(), sort_keys=True, ensure_ascii=False) == before
    assert _mode(app, on=True)["ok"]
    assert _call(app, MEM_SID, "team_task_list")["ok"], "再打开：成员的工具回来了"


def test_switching_off_asks_first_when_a_member_is_working(env, app):
    lead = _lead(env)
    m = _member(env, busy=True)
    r = app.post(BASE + "/mode", json={"sid": LEAD_SID, "on": False})
    assert r.status_code == 409
    j = r.get_json()
    assert (j["ok"], j["confirm"], j["running"]) == (False, True, ["worker#1"])
    assert "确定关闭" in j["err"]
    assert lead.team is True and m.killed == [], "没确认之前什么都不动"


def test_switching_off_with_force_stops_the_working_members(env, app):
    _lead(env)
    m = _member(env, busy=True)
    idle = _member(env, sid=MEM2, name="worker#2")
    r = _mode(app, on=False, force=True)
    assert (r["ok"], r["stopped"]) == (True, ["worker#1"])
    assert m.killed == [False] and m.busy is False, "不吞 exit：成员的事件流里看得到被打断"
    assert idle.killed == [], "空闲的成员进程留着（用户可能正看着它的记录）"
    assert _sessions()[LEAD_SID].team is False


def test_switching_off_does_not_start_a_process_that_is_not_there(env, app):
    lead = _lead(env, alive=False)
    assert _mode(app, on=False)["ok"]
    assert lead.killed == [] and lead.revives == [], "闲置会话不替用户起进程"


def test_switching_while_the_lead_is_replying_waits_for_the_reply(env, app):
    lead = _lead(env, busy=True)
    assert _mode(app, on=False)["ok"]
    assert lead.team is False and lead.killed == [] and lead.revives == [], \
        "回复完之前不换进程（下一条消息发送前自动换）"


def test_switching_off_forgets_the_team_notes_that_were_waiting(env, app):
    """负责人在回复时成员完成了（通知在收件箱里排着），用户关了团队。"""
    lead = _lead(env, busy=True)
    _member(env)
    _task(2)
    _claim(app, MEM_SID, "task-1")
    assert _complete(app, MEM_SID, "task-1", "做完了")["ok"]
    assert len(lead.machine) == 1
    assert _mode(app, on=False)["ok"]
    assert lead.halts == [True], "关团队：压着的和排着的团队通知一并忘掉"
    assert _mode(app, on=True)["ok"] and lead.halts == [True], "再打开不算叫停"
    _claim(app, MEM_SID, "task-2")
    assert _complete(app, MEM_SID, "task-2", "也做完了")["ok"]
    assert len(lead.machine) == 2, "再打开后通知照常"


@pytest.mark.parametrize("body", [{"on": "yes"}, {"on": 1}, {}])
def test_switch_needs_a_real_true_or_false(env, app, body):
    _lead(env)
    r = app.post(BASE + "/mode", json=dict(body, sid=LEAD_SID))
    assert r.status_code == 400 and r.get_json()["code"] == "TEAM_INVALID_ARGUMENT"
    assert _sessions()[LEAD_SID].team is True, "缺省不当成「关」"


def test_the_switch_is_locked_on_sessions_that_cannot_lead(env, app):
    """建档时 team_locked 的会话（如机器人会话：远程没人看着，成员的产出没人核对）：
    开关打不开。它与「用户关了团队的普通会话」在 team 上看不出区别，认的是这个标记。
    对照：同样是 team=False、没上锁的会话照常能开。"""
    s = _lead(env, team=False, team_locked=True, alive=False)
    r = app.post(BASE + "/mode", json={"sid": LEAD_SID, "on": True})
    assert r.status_code == 400 and r.get_json()["code"] == "TEAM_LOCKED"
    assert s.team is False and s.killed == [] and s.revives == [], "拒绝的时候什么都不动"
    assert _code(_call(app, LEAD_SID, "team_task_list"))[1] == "TEAM_DISABLED", "工具也不给"
    env.put(FakeSession("ordinary-off", team=False))
    assert _mode(app, "ordinary-off", on=True)["on"] is True


def test_switch_is_idempotent(env, app):
    lead = _lead(env)
    assert _mode(app, on=True) == {"ok": True, "on": True}
    assert lead.killed == [] and lead.revives == []
    lead.team = False
    assert _mode(app, on=False)["ok"] and lead.killed == []


def test_a_member_session_cannot_switch_and_an_unknown_one_is_404(env, app):
    _lead(env)
    m = _member(env)
    r = app.post(BASE + "/mode", json={"sid": MEM_SID, "on": False})
    assert r.status_code == 400 and r.get_json()["code"] == "TEAM_NOT_LEAD"
    assert m.team is True
    r = app.post(BASE + "/mode", json={"sid": "no-such", "on": False})
    assert r.status_code == 404 and r.get_json()["code"] == "TEAM_CALLER_UNKNOWN"


# ================================================================ 删会话的级联

def _delete(app, sid):
    return app.post("/api/harness/delete", json={"sid": sid}).get_json()


def _in_table(sid):
    return sid in _sessions()


def test_deleting_the_lead_deletes_its_members_and_the_board(env, app):
    _lead(env)
    m1 = _member(env)
    m2 = _member(env, sid=MEM2, name="worker#2")
    _task()
    with TR._wait_lock:
        TR._delivered[LEAD_SID] = 3
    assert _delete(app, LEAD_SID) == {"ok": True}
    assert not _in_table(LEAD_SID) and not _in_table(MEM_SID) and not _in_table(MEM2)
    assert m1._closed and m2._closed
    assert not ST.exists(LEAD_SID), "板随负责人删"
    assert TR._delivered == {} and TR._waiting == {}


def test_deleting_a_member_withdraws_its_registration_and_frees_its_tasks(env, app):
    _lead(env)
    m = _member(env)
    t1, t2 = _task(2)
    _claim(app, MEM_SID, t1)
    _claim(app, MEM_SID, t2)
    assert _delete(app, MEM_SID)["ok"]
    assert [x["name"] for x in _board()["members"]] == [] and m._closed
    assert _in_table(LEAD_SID) and ST.exists(LEAD_SID), "负责人的板留着"
    assert [(t["status"], t["owner"], t["revision"]) for t in _board()["tasks"]] == [
        ("pending", None, 3), ("pending", None, 3)], "它名下进行中的任务回到待认领"
    assert _call(app, LEAD_SID, "team_task_list")["ok"]


def test_deleting_an_ordinary_session_touches_nothing(env, app):
    env.put(FakeSession("ordinary-1"))
    assert _delete(app, "ordinary-1")["ok"]
    assert not _in_table("ordinary-1") and not ST.exists("ordinary-1")
    assert TR.delete_cascade("no-such-session") == []


def test_a_members_registration_is_withdrawn_even_if_it_is_not_in_memory(env, app):
    _lead(env)
    _member(env)
    with SM._sessions_lock:
        SM._sessions.pop(MEM_SID)
    RT._meta[MEM_SID] = {"sid": MEM_SID, "team_root": LEAD_SID, "team_name": "worker#1"}
    assert _delete(app, MEM_SID)["ok"]
    assert [x["name"] for x in _board()["members"]] == []


def test_a_cascade_failure_never_blocks_the_delete(env, app, monkeypatch):
    """板删不掉（真实失败路径：store 抛异常）——级联自己吞掉，会话照样删。"""
    lead = _lead(env)
    _member(env)

    def _boom(root):
        raise RuntimeError("板删不掉")

    monkeypatch.setattr(TR._STORE, "remove", _boom)
    assert _delete(app, LEAD_SID)["ok"]
    assert not _in_table(lead.sid) and lead._closed


def test_a_hook_that_blows_up_never_blocks_the_delete(env, app, monkeypatch):
    """钩子自己没兜住的异常也不挡删会话（routes.harness_delete 逐个兜）。"""
    lead = _lead(env)

    def _boom(sid):
        raise RuntimeError("钩子炸了")

    monkeypatch.setattr(RT, "_delete_hooks", [_boom])
    assert _delete(app, LEAD_SID)["ok"]
    assert not _in_table(lead.sid) and lead._closed


def test_the_cascade_is_registered_with_the_delete_route_once(env, app, monkeypatch):
    """级联经登记口挂进 /delete，routes 不 import team_routes（否则函数内 import 成环，
    守卫 tests/test_module_graph.py 会红）。登记不叠加：再登记两次还是同一条。"""
    assert TR.delete_cascade in RT._delete_hooks
    n = len(RT._delete_hooks)
    TR._register_delete_hook()
    TR._register_delete_hook()
    assert len(RT._delete_hooks) == n
    with open(os.path.join(ROOT, "src", "harness", "routes.py"), encoding="utf-8-sig") as f:
        src = f.read()
    assert "team_routes import" not in src and "import team_routes" not in src, \
        "routes 不许 import team_routes"
    # 依赖只有登记方 → routes 这一个方向
    assert "from .routes import register_delete_hook" in open(
        os.path.join(ROOT, "src", "harness", "team_routes.py"), encoding="utf-8-sig").read()
    # 没登记任何钩子时 /delete 只删它自己（登记方不在时的行为）
    monkeypatch.setattr(RT, "_delete_hooks", [])
    _member(env)
    assert _delete(app, MEM_SID)["ok"]
    assert not _in_table(MEM_SID) and ST.exists(LEAD_SID)


def test_a_member_that_is_only_in_the_meta_is_deleted_with_its_lead(env, app):
    _lead(env)
    SVC.add_member(LEAD_SID, LEAD, "gone-sid", "worker", "worker#9")
    RT._meta[LEAD_SID] = {"sid": LEAD_SID}
    RT._meta["gone-sid"] = {"sid": "gone-sid"}
    assert _delete(app, LEAD_SID)["ok"]
    assert not ST.exists(LEAD_SID) and RT._meta == {}, "不在内存的成员会话档案也一并删掉"


def test_deleting_the_lead_whose_board_is_corrupt_keeps_the_evidence_and_the_members(env, app):
    """板文件坏了的时候删负责人：坏件先改名留档（读路径不隔离，它一直原样在盘上，
    不能直接销毁）；成员清单拿档案补——这时读到的是重建的空板，只认板的话成员会话
    留下来，成为左栏看不见、界面上也删不掉的孤儿。"""
    _lead(env)
    m = _member(env)                    # 内存里有会话对象；板上的登记随后被坏件盖掉
    RT._meta[MEM_SID] = {"sid": MEM_SID, "team_root": LEAD_SID, "team_name": "worker#1"}
    RT._meta["ghost-1"] = {"sid": "ghost-1", "team_root": LEAD_SID, "team_name": "worker#ghost"}
    p = os.path.join(ST.board_dir(), LEAD_SID + ".json")
    with open(p, "wb") as f:
        f.write(b'{"\xff')
    assert [x["sid"] for x in _board()["members"]] == [], "前提：坏板读出来是没有成员的"
    assert _delete(app, LEAD_SID)["ok"]
    assert not _in_table(LEAD_SID) and not _in_table(MEM_SID) and m._closed
    assert RT._meta == {}, "成员的档案也一并删掉（含只在档案里的那个）"
    assert not ST.exists(LEAD_SID)
    bad = [n for n in os.listdir(ST.board_dir()) if ".json.bad-" in n]
    assert len(bad) == 1, bad
    with open(os.path.join(ST.board_dir(), bad[0]), "rb") as f:
        assert f.read() == b'{"\xff', "留档的是原来的坏件"


# ================================================================ 会话列表

def test_sessions_list_carries_the_team_fields(env, app):
    """档案由真实的 sync_meta 写（to_meta），列表接口读出来还是那几项——前端靠它们
    不把成员会话列进左栏、把它们放到标题行的成员 tab 条上。"""
    lead = SM.HarnessSession(LEAD_SID, cwd="D:/work/proj", title="负责人的会话")
    member = SM.HarnessSession(MEM_SID, cwd="D:/work/proj", title="worker#1",
                               team_root=LEAD_SID, team_name="worker#1", team_archetype="worker")
    off = SM.HarnessSession("plain-1", cwd="D:/work/proj", title="关了团队", team=False)
    locked = SM.HarnessSession("locked-1", cwd="D:/work/proj", title="开关不可改的会话",
                               team_locked=True)
    for s in (lead, member, off, locked):
        s.sync_meta()
    RT._meta["old-1"] = {"sid": "old-1", "title": "升级前落的档案", "last_active": 2}
    rows = {r["sid"]: r for r in app.get("/api/harness/sessions").get_json()["sessions"]}
    assert rows[LEAD_SID]["team"] is True and rows[LEAD_SID]["team_root"] == ""
    assert (rows[MEM_SID]["team"], rows[MEM_SID]["team_root"], rows[MEM_SID]["team_name"],
            rows[MEM_SID]["team_archetype"]) == (True, LEAD_SID, "worker#1", "worker")
    assert rows["plain-1"]["team"] is False
    # 开关不可改的会话：同样是 team=False，靠 team_locked 与「用户关了团队的普通会话」区分
    assert (rows["locked-1"]["team"], rows["locked-1"]["team_locked"]) == (False, True)
    assert rows["plain-1"]["team_locked"] is False and rows[LEAD_SID]["team_locked"] is False
    assert rows["old-1"]["team"] is True and rows["old-1"]["team_root"] == "" and \
        rows["old-1"]["team_locked"] is False, "升级前的档案没有这几项：按默认认（开团队、不是成员、没上锁）"


# ================================================================ 用户直接跟成员会话说话

def test_the_user_cannot_type_into_a_members_session(env, app):
    """成员会话由负责人派活、续聊（team_send 走 send_message，不经 /send）：用户在它的
    输入卡里发消息，后端拒绝——前端把输入卡置灰是表现，这里是兜底。"""
    _member(env)
    r = app.post("/api/harness/send", json={"sid": MEM_SID, "text": "你顺便把那个也改了"})
    assert r.status_code == 400 and r.get_json()["ok"] is False
    assert "负责人" in r.get_json()["err"]
    assert SM._sessions[MEM_SID].sent == []


def test_refusing_a_members_session_does_not_revive_its_process(env, app):
    """拒收要排在复活之前：成员进程被闲置回收后，误点一次发送不该把它拉起来
    （成员带 Bash 与自动执行权限，还占活进程名额）。对照：同一个接口对普通会话
    照常先复活再发。"""
    m = _member(env, alive=False)
    r = app.post("/api/harness/send", json={"sid": MEM_SID, "text": "顺手改一下"})
    assert r.status_code == 400 and "负责人" in r.get_json()["err"]
    assert m.revives == [] and m.sent == [] and m.alive is False, "拒收不许顺手把进程拉起来"
    plain = env.put(FakeSession("ordinary-revive", alive=False))
    r = app.post("/api/harness/send", json={"sid": plain.sid, "text": "开始吧"})
    assert r.status_code == 200 and plain.revives == [False] and len(plain.sent) == 1


def test_the_queue_refuses_a_member_too(env, app):
    """排队接口同样拒收成员会话：排队的条目由后端泵在回合终结时直接 send_message，
    不经过 /send——成员干活时（前端这时把发送与「重发」改成排队）点一次，用户的话
    就排进了成员的上下文。团队通知走 queue_machine，不经这个接口，照常入队。"""
    m = _member(env, alive=False)
    r = app.post("/api/harness/queue", json={"sid": MEM_SID, "text": "你顺便把那个也改了", "id": "qmember001"})
    assert r.status_code == 400 and "负责人" in r.get_json()["err"]
    assert m.inbox == [] and m.revives == [] and m.alive is False, "不许入账，也不许顺手把进程拉起来"
    # 对照：负责人与普通会话照常入账
    lead = _lead(env)
    plain = env.put(FakeSession("ordinary-queue"))
    for s in (lead, plain):
        r = app.post("/api/harness/queue", json={"sid": s.sid, "text": "开始吧", "id": "qordinary01"})
        assert r.status_code == 200 and r.get_json()["ok"] is True, s.sid
    assert (lead.inbox, plain.inbox) == (["开始吧"], ["开始吧"])


def test_a_members_scheme_cannot_be_changed_through_the_model_switch_api(env, app, monkeypatch):
    """成员一律用负责人的方案（用户拍板 2026-12-08）：界面上成员的模型按钮是置灰的，
    /set_model 是接口直调的口子——成员只能在本方案内换模型；点名别的方案、或不给方案而
    模型解析到别家，都报 400，什么都没动。负责人自己照常切。"""
    lead = _lead(env, model="kimi-k3", conn="Kimi")
    m = _member(env, model="kimi-k3", conn="Kimi")
    for s in (lead, m):                      # 替身只补这两样：切换流程的后半段会摸到
        s.session_id, s.emit = None, (lambda ev: None)

    def _pick(conn, model):
        return {"name": conn or ("智谱" if model.startswith("glm") else "Kimi")}, {"id": model}, ""

    monkeypatch.setattr(RT, "_pick_model", _pick)

    def _set(s, model, conn=None):
        return app.post("/api/harness/set_model",
                        json={"sid": s.sid, "model": model, "conn": conn}).get_json()

    r = _set(m, "kimi-k2.6", "Kimi")
    assert r["ok"] and (m.model, m.conn) == ("kimi-k2.6", "Kimi"), "在本方案内换模型：照常"
    for conn in ("智谱", None):
        r = _set(m, "glm-5.3", conn)
        assert r["ok"] is False and "负责人的那一家方案" in r["err"], (conn, r)
    assert (m.model, m.conn) == ("kimi-k2.6", "Kimi"), "被拒的请求一个字都没写"
    r = _set(lead, "glm-5.3", "智谱")
    assert r["ok"] and (lead.model, lead.conn) == ("glm-5.3", "智谱"), "负责人自己照常切"
    # 成员在默认方案（没选过）：点名默认方案的名字算同一家
    m2 = _member(env, MEM2, "worker#2", model="glm-5.3")
    m2.session_id, m2.emit = None, (lambda ev: None)
    r = _set(m2, "glm-5.4", "默认")
    assert r["ok"] and m2.model == "glm-5.4", r
    r = _set(m2, "kimi-k3", "Kimi")
    # （上一步成功后 conn 记成了默认方案的名字——两种记法都算默认方案）
    assert r["ok"] is False and (m2.model, m2.conn) == ("glm-5.4", "默认"), r


def test_the_lead_and_ordinary_sessions_still_take_user_messages(env, app):
    lead = _lead(env)
    plain = env.put(FakeSession("ordinary-1"))
    bot = env.put(FakeSession("bot-1", team=False))
    for s in (lead, plain, bot):
        r = app.post("/api/harness/send", json={"sid": s.sid, "text": "开始吧"})
        assert r.status_code == 200 and r.get_json() == {"ok": True}, s.sid
    assert [len(s.sent) for s in (lead, plain, bot)] == [1, 1, 1]


# ================================================================ 编队与岗位

def _set_roster(monkeypatch, posts=None):
    """这些用例自己的编队（None = 默认四个岗位），返回归一后的岗位列表。后台就位一律
    打桩：用例要么直接调 _muster 看同步结果，要么只关心「有没有被触发」。"""
    clean = R.default_roster() if posts is None else R.clean_roster(posts)
    monkeypatch.setattr(TR, "_roster", lambda: [dict(p) for p in clean])
    monkeypatch.setattr(TR, "_muster_later", lambda root, s, only=None: None)
    return clean


def _launch_schemes(monkeypatch):
    """方案表替身：方案A（负责人用的）有 m-a、m-a2；方案B 只有 m-b。"""
    table = {"方案A": {"name": "方案A", "models": [{"id": "m-a"}, {"id": "m-a2"}],
                       "default_model": "m-a"},
             "方案B": {"name": "方案B", "models": [{"id": "m-b"}], "default_model": "m-b"}}
    monkeypatch.setattr(TR, "_profile_for_conn",
                        lambda conn, cached=True: table.get(str(conn or "")) or None)


def _lead_s():
    return SM._sessions[LEAD_SID]


def _kinds(sid=LEAD_SID):
    return [e["kind"] for e in _board(sid)["events"]]


def _review_on_b(**kw):
    """默认编队，审核岗配到方案B。kw 并进审核岗。"""
    return [dict(p, **kw) if p["id"] == "reviewer" else p for p in R.default_roster()]


# ---- 拉起与启动参数 ----

def test_spawn_into_a_post_seats_that_post(env, app, monkeypatch):
    _lead(env, model="m-lead", conn="方案A")
    _set_roster(monkeypatch)
    r = _spawn(app, post="审核", brief="把 task-1 审一遍")
    assert r["ok"] and (r["member"], r["archetype"], r["post"]) == ("审核", "reviewer", "审核")
    assert (r["tasks"], r["sent"]) == ([], True)
    m = _board()["members"][0]
    assert (m["name"], m["archetype"], m["post"]) == ("审核", "reviewer", "reviewer")
    ms = _sessions()[r["sid"]]
    assert (ms.team_name, ms.team_archetype, ms.title) == ("审核", "reviewer", "审核")
    assert (ms.model, ms.conn) == ("m-lead", "方案A"), "岗位没配：跟负责人"
    text = ms.sent[0][0]
    assert text.startswith("【就位说明】你是本团队「审核」岗的成员（原型：审核者）")
    assert text.endswith("\n\n把 task-1 审一遍") and "【现在做什么】" not in text
    assert _kinds() == ["spawn"], "负责人自己拉的，不记系统事件"


def test_a_post_configured_with_a_scheme_and_model_launches_on_them(env, app, monkeypatch):
    _lead(env, model="m-a", conn="方案A")
    _launch_schemes(monkeypatch)
    _set_roster(monkeypatch, _review_on_b(scheme="方案B", model="m-b"))
    r = _spawn(app, post="审核", brief="审")
    assert r["ok"], r
    ms = _sessions()[r["sid"]]
    assert (ms.model, ms.conn, ms.scheme) == ("m-b", "方案B", "方案B"), "用的是岗位配的那一家"


def test_a_post_with_only_a_scheme_gets_that_schemes_default_model(env, app, monkeypatch):
    _lead(env, model="m-a", conn="方案A")
    _launch_schemes(monkeypatch)
    _set_roster(monkeypatch, _review_on_b(scheme="方案B"))
    r = _spawn(app, post="审核", brief="审")
    assert (_sessions()[r["sid"]].model, _sessions()[r["sid"]].conn) == ("m-b", "方案B")


def test_spawning_by_archetype_uses_the_model_configured_for_that_archetypes_post(env, app, monkeypatch):
    """负责人多半只写原型不点名岗位：用户给审核配的模型不能因此被绕过去。只取模型，不占席位。"""
    _lead(env, model="m-a", conn="方案A")
    _launch_schemes(monkeypatch)
    _set_roster(monkeypatch, _review_on_b(scheme="方案B", model="m-b"))
    r = _spawn(app, archetype="reviewer", brief="审")
    assert r["ok"] and (r["member"], r["post"]) == ("reviewer#1", None)
    assert "post" not in _board()["members"][0], "不占席位"
    ms = _sessions()[r["sid"]]
    assert (ms.model, ms.conn) == ("m-b", "方案B")
    assert ms.sent == [("审", True)], "临时成员的首条说明照旧，不带就位说明"


def test_a_post_that_is_not_configured_leaves_the_lead_model_rule_as_it_was(env, app, monkeypatch):
    _lead(env, model="m-a", conn="方案A")
    _launch_schemes(monkeypatch)
    _set_roster(monkeypatch)
    r = _spawn(app, post="审核", brief="审", model="m-a2")
    assert r["ok"] and _sessions()[r["sid"]].model == "m-a2", "岗位没配：负责人仍能在自己方案内换档位"


def test_the_lead_cannot_override_a_model_the_user_set_for_a_post(env, app, monkeypatch):
    _lead(env, model="m-a", conn="方案A")
    _launch_schemes(monkeypatch)
    _set_roster(monkeypatch, _review_on_b(scheme="方案B", model="m-b"))
    for how in ({"post": "审核"}, {"archetype": "reviewer"}):
        r = _spawn(app, brief="审", model="m-a", **how)
        assert _code(r) == (False, "TEAM_INVALID_ARGUMENT") and "编队" in r["err"], (how, r)
    assert env.made == [] and _board()["members"] == []


@pytest.mark.parametrize("how", [{"post": "审核"}, {"archetype": "reviewer"}])
@pytest.mark.parametrize("kw", [{"scheme": "没有这个方案", "model": "m"},
                                {"scheme": "方案B", "model": "表里没有的"}])
def test_a_post_whose_launch_is_unusable_refuses_instead_of_falling_back(env, app, monkeypatch, how, kw):
    """配了却用不了（方案被删、模型被移出表）不回落到负责人——回落等于把活交给另一家。"""
    _lead(env, model="m-a", conn="方案A")
    _launch_schemes(monkeypatch)
    _set_roster(monkeypatch, _review_on_b(**kw))
    r = _spawn(app, brief="审", **how)
    assert _code(r) == (False, "TEAM_POST_LAUNCH_INVALID"), r
    assert "「审核」岗" in r["err"] and "编队" in r["err"] and "清空" in r["err"]
    assert env.made == [] and _board()["members"] == []


def test_a_post_that_already_has_a_member_refuses_a_second_spawn(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    assert _spawn(app, post="审核", brief="审")["ok"]
    r = _spawn(app, post="审核", brief="再审")
    assert _code(r) == (False, "TEAM_POST_TAKEN") and "reassign" in r["err"] and "team_send" in r["err"]
    assert len(_board()["members"]) == 1 and len(env.made) == 1


def test_spawning_a_post_that_is_not_in_the_roster_is_refused(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    r = _spawn(app, post="没有这个岗位", brief="审")
    assert _code(r) == (False, "TEAM_POST_UNKNOWN") and env.made == []


def test_a_temporary_member_cannot_take_a_post_name(env, app, monkeypatch):
    """席位名被临时成员占了，用户 @ 这个岗位时只能报错——所以一开始就不许用。"""
    _lead(env)
    _set_roster(monkeypatch)
    r = _spawn(app, archetype="worker", brief="做", name="执行")
    assert _code(r) == (False, "TEAM_NAME_RESERVED") and env.made == []
    assert _spawn(app, archetype="worker", brief="做", name="执行二")["ok"], "不是岗位名就行"
    assert _code(_spawn(app, archetype="worker", brief="做", name="user"))[1] == "TEAM_INVALID_ARGUMENT"


# ---- 开团队时全编队就位 ----

def test_the_whole_roster_is_seated_and_then_only_what_is_missing(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    assert TR._muster(LEAD_SID, _lead_s()) == 4
    assert [(m["name"], m["post"]) for m in _board()["members"]] == [
        ("审核", "reviewer"), ("设计", "designer"), ("执行", "worker"), ("探查", "explorer")]
    for m in _board()["members"]:
        text = _sessions()[m["sid"]].sent[0][0]
        assert text.startswith("【就位说明】你是本团队「%s」岗的成员" % m["name"])
        assert "【现在做什么】你暂时没有具体任务" in text and text.endswith("会送到这里。")
    assert [(e["kind"], e["actor"], e["member"]) for e in _board()["events"] if e["kind"] == "muster"] == [
        ("muster", "system", n) for n in ("审核", "设计", "执行", "探查")]
    assert TR._muster(LEAD_SID, _lead_s()) == 0, "都有人了：什么都不做"
    assert len(_board()["members"]) == 4 and _kinds().count("muster") == 4


def test_the_standup_note_carries_the_posts_brief_and_the_leads_recent_messages(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch, [{"name": "审核", "archetype": "reviewer", "brief": "看得细一点"}])
    import src.harness.transcript as TX
    rows = [{"role": "user", "text": "把登录页改一下"},
            {"role": "assistant", "text": "好的，我先看现有代码"},
            {"role": "tool", "text": "Read"},
            {"role": "thinking", "text": "……"},
            {"role": "user", "text": "[系统说明：本会话已切换模型。]"},
            {"role": "sysnote", "kind": "team-note", "text": "[团队] worker#1 完成了任务"},
            {"role": "assistant", "text": "改完了"}]
    monkeypatch.setattr(TX, "transcript_for", lambda s: rows)
    TR._muster(LEAD_SID, _lead_s())
    text = _sessions()[_board()["members"][0]["sid"]].sent[0][0]
    assert "岗位的常设交代（用户写给这个岗位的，每次都算数）：\n看得细一点" in text
    assert "用户：把登录页改一下\n负责人：好的，我先看现有代码\n负责人：改完了" in text
    assert "[系统说明" not in text and "[团队]" not in text and "Read" not in text, "只摘用户与负责人的话"


def test_the_background_keeps_the_newest_messages_within_the_cap(env, app, monkeypatch):
    """单条最多 600 字，从最新往前摘到总量上限为止：更早的不要。"""
    _lead(env)
    _set_roster(monkeypatch, [{"name": "审核", "archetype": "reviewer"}])
    import src.harness.transcript as TX
    rows = [{"role": "user", "text": c * 700} for c in "甲乙丙丁"] + [{"role": "user", "text": "最新一条"}]
    monkeypatch.setattr(TX, "transcript_for", lambda s: rows)
    TR._muster(LEAD_SID, _lead_s())
    text = _sessions()[_board()["members"][0]["sid"]].sent[0][0]
    background = text.split("【背景】")[1].split("【现在做什么】")[0]
    assert "最新一条" in background
    for kept in "乙丙丁":
        assert kept * 600 in background and kept * 601 not in background, kept
    assert "甲" not in background
    assert len(background) <= TR.BACKGROUND_MAX + 120, "只剩说明性的那几行字"


def test_a_seat_member_with_no_background_gets_no_background_section(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch, [{"name": "审核", "archetype": "reviewer"}])
    import src.harness.transcript as TX
    monkeypatch.setattr(TX, "transcript_for", lambda s: (_ for _ in ()).throw(OSError("转写读不了")))
    assert TR._muster(LEAD_SID, _lead_s()) == 1
    text = _sessions()[_board()["members"][0]["sid"]].sent[0][0]
    assert "【背景】" not in text and "【现在做什么】" in text


def test_building_a_task_or_dispatching_work_is_what_starts_the_team(env, app, monkeypatch):
    """团队开关默认开，所以「开团队」落在负责人的动作上：建任务、拉成员、指派算开工；
    只看板不算；成员建任务也不算（用户拍板「开团队时自动拉起全编队」）。"""
    _set_roster(monkeypatch)
    _lead(env)
    calls = []
    monkeypatch.setattr(TR, "_muster_later", lambda root, s, only=None: calls.append((root, s.sid, only)))
    _call(app, LEAD_SID, "team_task_list")
    _call(app, LEAD_SID, "team_task_create", subject="做", description="把登录页改一下")
    _call(app, LEAD_SID, "team_task_get", task_id="task-1")
    _call(app, LEAD_SID, "team_task_update", task_id="task-1", expected_revision=1,
          action="reassign", owner="lead")
    _call(app, LEAD_SID, "team_task_update", task_id="task-1", expected_revision=2,
          action="edit", subject="改名")
    assert calls == [(LEAD_SID, LEAD_SID, None)] * 2, "建任务、指派算开工；看板、改说明不算"
    _spawn(app, archetype="explorer", brief="查")
    assert len(calls) == 3
    _member(env)
    _call(app, MEM_SID, "team_task_create", subject="成员建的", description="d")
    assert len(calls) == 3, "成员建任务不算负责人开工"


def test_a_failed_tool_call_does_not_start_the_team(env, app, monkeypatch):
    _set_roster(monkeypatch)
    _lead(env)
    calls = []
    monkeypatch.setattr(TR, "_muster_later", lambda root, s, only=None: calls.append(root))
    r = _call(app, LEAD_SID, "team_task_create", subject="缺说明")
    assert not r["ok"] and calls == []


def test_the_muster_runs_in_a_thread_and_the_empty_roster_starts_none(env, monkeypatch):
    _lead(env)
    done, ran = threading.Event(), []
    monkeypatch.setattr(TR, "_roster", lambda: [])
    monkeypatch.setattr(TR, "_muster", lambda root, s, only=None: ran.append((root, only)) or done.set())
    TR._muster_later(LEAD_SID, _lead_s())
    assert ran == [], "编队是空的：连线程都不起"
    monkeypatch.setattr(TR, "_roster", lambda: R.default_roster())
    TR._muster_later(LEAD_SID, _lead_s(), only={"rev"})
    assert done.wait(5) and ran == [(LEAD_SID, {"rev"})]


def test_a_crash_inside_the_muster_thread_is_contained(env, monkeypatch):
    _lead(env)
    monkeypatch.setattr(TR, "_roster", lambda: R.default_roster())
    done = threading.Event()
    boom = RuntimeError("起进程时炸了")

    def _bad(root, s, only=None):
        done.set()
        raise boom
    monkeypatch.setattr(TR, "_muster", _bad)
    TR._muster_later(LEAD_SID, _lead_s())       # 不抛、不打断调用它的请求
    assert done.wait(5)


def test_turning_the_team_on_triggers_the_muster_and_turning_it_off_does_not(env, app, monkeypatch):
    _set_roster(monkeypatch)
    _lead(env, team=False)
    calls = []
    monkeypatch.setattr(TR, "_muster_later", lambda root, s, only=None: calls.append(root))
    assert _mode(app, LEAD_SID, on=True)["ok"] and calls == [LEAD_SID]
    assert _mode(app, LEAD_SID, on=False)["ok"] and calls == [LEAD_SID]
    assert _mode(app, LEAD_SID, on=True)["ok"] and calls == [LEAD_SID, LEAD_SID]


def test_a_post_that_cannot_launch_is_left_empty_and_said_once(env, app, monkeypatch):
    _lead(env, model="m-a", conn="方案A")
    _launch_schemes(monkeypatch)
    _set_roster(monkeypatch, _review_on_b(scheme="没有这个方案", model="m"))
    assert TR._muster(LEAD_SID, _lead_s()) == 3, "别的岗位照常就位"
    assert "审核" not in [m["name"] for m in _board()["members"]]
    blocked = [e for e in _board()["events"] if e["kind"] == "muster_blocked"]
    assert [(e["actor"], e["member"]) for e in blocked] == [("system", "审核")]
    assert blocked[0]["text"].startswith("「审核」岗没能就位：编队里「审核」岗配的方案「没有这个方案」已经不存在")
    assert TR._muster(LEAD_SID, _lead_s()) == 0
    assert _kinds().count("muster_blocked") == 1, "同一个岗位不刷屏"


def test_mustering_stops_at_the_active_limit_says_so_once_and_catches_up_later(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    busy = []
    for _ in range(TR.MAX_ACTIVE_MEMBERS - 2):
        r = _spawn(app, archetype="worker", brief="做")
        busy.append(r["sid"])                    # 收到 brief 的成员本来就在跑回合
    lead = _lead_s()
    assert TR._muster(LEAD_SID, lead) == 2, "只剩两个名额：排在前面的两个岗位就位"
    assert [m["post"] for m in _board()["members"] if m.get("post")] == ["reviewer", "designer"]
    blocked = [e for e in _board()["events"] if e["kind"] == "muster_blocked"]
    assert len(blocked) == 1 and blocked[0]["actor"] == "system" and "上限" in blocked[0]["text"]
    assert TR._muster(LEAD_SID, lead) == 0 and _kinds().count("muster_blocked") == 1, "到上限只说一次"
    for sid in busy[:2]:
        _sessions()[sid].busy = False          # 两个人干完了：名额放出来两个
    assert TR._muster(LEAD_SID, lead) == 2
    assert [m["post"] for m in _board()["members"] if m.get("post")] == [
        "reviewer", "designer", "worker", "explorer"], "后两个岗位补齐"
    assert _kinds().count("muster_blocked") == 1


def test_a_post_added_to_the_roster_later_is_seated_on_the_next_muster(env, app, monkeypatch):
    _lead(env)
    posts = _set_roster(monkeypatch, [{"name": "审核", "archetype": "reviewer"}])
    assert TR._muster(LEAD_SID, _lead_s()) == 1
    _set_roster(monkeypatch, posts + [{"name": "执行", "archetype": "worker"}])
    assert TR._muster(LEAD_SID, _lead_s()) == 1
    assert sorted(m["name"] for m in _board()["members"]) == ["审核", "执行"]


def test_mustering_stops_when_the_lead_is_gone_or_the_team_is_off(env, app, monkeypatch):
    _set_roster(monkeypatch)
    lead = _lead(env)
    lead.team = False
    assert TR._muster(LEAD_SID, lead) == 0 and _board()["members"] == []
    lead.team = True
    with SM._sessions_lock:
        SM._sessions.pop(LEAD_SID)
    assert TR._muster(LEAD_SID, lead) == 0 and _board()["members"] == [], "负责人会话没了：停手"


# ---- 点名必应 ----

def test_assigning_a_task_to_a_post_seats_it_with_the_task_in_its_first_message(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    tid = _task(archetype="reviewer")[0]
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid, expected_revision=1,
              action="reassign", owner="审核")
    assert r["ok"] and (r["owner"], r["status"]) == ("审核", "in_progress")
    m = _board()["members"][0]
    assert (m["name"], m["post"]) == ("审核", "reviewer")
    ms = _sessions()[m["sid"]]
    assert len(ms.sent) == 1, "就位说明与任务说明是同一条消息"
    text = ms.sent[0][0]
    assert text.startswith("【就位说明】你是本团队「审核」岗的成员") and "【现在做什么】" not in text
    assert text.endswith("【岗位任务】task-1《任务1》已指派给你。用 team_task_get 读完整说明后开始；"
                         "审核类任务的结论首行写 PASS 或 FAIL；做不了就 "
                         "team_task_update(action=\"release\") 放回。")
    assert _kinds() == ["create", "spawn", "muster", "reassign"]


def test_assigning_to_a_post_that_is_already_seated_just_tells_the_member(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    TR._muster(LEAD_SID, _lead_s())
    ms = next(_sessions()[m["sid"]] for m in _board()["members"] if m["post"] == "reviewer")
    ms.busy, before = False, len(ms.sent)
    tid = _task(2)
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid[0], expected_revision=1,
              action="reassign", owner="审核")
    assert r["ok"] and len(_board()["members"]) == 4 and len(env.made) == 4, "不重复建"
    assert len(ms.sent) == before + 1 and ms.sent[-1][0].startswith(
        "【岗位任务】task-1《任务1》已指派给你。")
    assert "PASS 或 FAIL" not in ms.sent[-1][0], "不是审核类任务，不提结论格式"
    ms.busy = True
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid[1], expected_revision=1,
              action="reassign", owner="审核")
    assert r["ok"] and len(ms.sent) == before + 1
    assert len(ms.inbox) == 1 and ms.inbox[0].startswith("【岗位任务】task-2"), "它在忙：排进收件箱"


def test_assigning_a_task_that_does_not_exist_to_a_post_seats_nobody(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    r = _call(app, LEAD_SID, "team_task_update", task_id="task-9", expected_revision=1,
              action="reassign", owner="审核")
    assert _code(r) == (False, "TEAM_TASK_NOT_FOUND") and _board()["members"] == []


def test_assigning_to_a_name_that_is_not_a_post_behaves_as_before(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    tid = _task()[0]
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid, expected_revision=1,
              action="reassign", owner="worker#1")
    assert _code(r) == (False, "TEAM_MEMBER_NOT_FOUND") and _board()["members"] == []


def test_assigning_to_a_temporary_member_does_not_message_it(env, app, monkeypatch):
    """临时成员照旧：任务板是账本，要它动得负责人自己 team_send。"""
    _lead(env)
    _member(env)
    tid = _task()[0]
    m = SM._sessions[MEM_SID]
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid, expected_revision=1,
              action="reassign", owner="worker#1")
    assert r["ok"] and m.sent == [] and m.inbox == []


def test_a_seat_member_whose_process_was_collected_is_told_when_revived(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    tid = _task()[0]
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid, expected_revision=1,
              action="reassign", owner="审核")
    ms = _sessions()[_board()["members"][0]["sid"]]
    ms.busy, ms.alive, ms.sent = False, False, []
    tid2 = _task()[0]
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid2, expected_revision=1,
              action="reassign", owner="审核")
    assert r["ok"] and ms.revives and ms.sent[0][0].startswith("【岗位任务】task-2"), "先复活再告诉它"


# ---- 面板数据、编队接口、切模型 ----

def test_overview_lists_the_roster_and_who_seats_each_post(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    r = _overview(app, LEAD_SID)
    assert [(p["name"], p["trigger"], p["member"]) for p in r["posts"]] == [
        ("审核", "task", None), ("设计", "task", None), ("执行", "named", None), ("探查", "task", None)]
    assert r["posts"][0]["configured"] is False and "resolved" not in r["posts"][0]
    _spawn(app, post="审核", brief="审")
    assert [p["member"] for p in _overview(app, LEAD_SID)["posts"]] == ["审核", None, None, None]


def test_the_roster_endpoint_gives_the_default_roster_when_nothing_is_configured(env, app, monkeypatch):
    monkeypatch.setattr(TR, "_roster", lambda: R.default_roster())
    r = app.get(BASE + "/roster").get_json()
    assert r["ok"] and [p["name"] for p in r["posts"]] == ["审核", "设计", "执行", "探查"]
    assert all(p["resolved"] == {"scheme": "", "model": "", "ok": True, "why": ""} for p in r["posts"])
    assert [p["id"] for p in r["defaults"]] == ["reviewer", "designer", "worker", "explorer"]
    assert [a["id"] for a in r["archetypes"]] == ["reviewer", "designer", "explorer", "worker"]


def test_the_roster_endpoint_flags_a_post_whose_launch_is_unusable(env, app, monkeypatch):
    _launch_schemes(monkeypatch)
    posts = R.clean_roster(_review_on_b(scheme="方案B", model="表里没有的")[:2])
    posts[1]["scheme"] = "方案B"
    monkeypatch.setattr(TR, "_roster", lambda: posts)
    r = app.get(BASE + "/roster").get_json()
    assert [p["resolved"] for p in r["posts"]] == [
        {"scheme": "方案B", "model": "表里没有的", "ok": False,
         "why": "模型「表里没有的」不在方案「方案B」的模型表里"},
        {"scheme": "方案B", "model": "m-b", "ok": True, "why": ""}]


def test_saving_the_roster_normalises_validates_and_stores_it(env, app, monkeypatch):
    written = []
    monkeypatch.setattr(CD, "_team_roster_write",
                        lambda posts: written.append([dict(p) for p in posts]))
    monkeypatch.setattr(TR, "_muster_noted", {LEAD_SID: {"rev"}})
    body = {"posts": [{"name": "审核", "archetype": "reviewer"},
                      {"name": "执行", "archetype": "worker", "trigger": "task"}]}
    r = app.post(BASE + "/roster", json=body)
    assert r.status_code == 200 and r.get_json()["ok"]
    assert [p["id"] for p in written[0]] == ["post-1", "post-2"]
    assert written[0][0]["trigger"] == "task" and written[0][1]["trigger"] == "task"
    assert TR._muster_noted == {}, "编队变了：之前没就位成的岗位可以再试"
    for bad, needle in (({"posts": [{"name": "lead", "archetype": "worker"}]}, "保留名"),
                        ({"posts": "不是列表"}, "岗位列表"), ({}, "岗位列表"),
                        ({"posts": [{"name": "审核", "archetype": "reviewer", "model": "m"}]}, "没给方案")):
        r = app.post(BASE + "/roster", json=bad)
        assert r.status_code == 400 and r.get_json()["code"] == "TEAM_ROSTER_INVALID", (bad, r)
        assert needle in r.get_json()["err"], (bad, r)
    assert len(written) == 1, "不合法的一律不写"


def test_saving_a_roster_whose_launch_is_unusable_is_refused(env, app, monkeypatch):
    _launch_schemes(monkeypatch)
    written = []
    monkeypatch.setattr(CD, "_team_roster_write", lambda posts: written.append(posts))
    r = app.post(BASE + "/roster", json={"posts": [
        {"name": "审核", "archetype": "reviewer", "scheme": "没有这个方案"},
        {"name": "设计", "archetype": "designer", "scheme": "方案B", "model": "表里没有的"}]})
    assert r.status_code == 400 and written == []
    assert r.get_json()["err"] == ("「审核」岗：方案「没有这个方案」已经不存在；"
                                   "「设计」岗：模型「表里没有的」不在方案「方案B」的模型表里")


def test_a_roster_that_cannot_be_written_is_reported_not_swallowed(env, app, monkeypatch):
    def _boom(posts):
        raise RuntimeError("config.json 暂时不可读，本次未写入")
    monkeypatch.setattr(CD, "_team_roster_write", _boom)
    r = app.post(BASE + "/roster", json={"posts": []})
    assert r.status_code == 500 and r.get_json()["code"] == "TEAM_ROSTER_SAVE_FAILED"
    assert "本次未写入" in r.get_json()["err"]


def test_resetting_the_roster_puts_the_default_four_back(env, app, monkeypatch):
    written = []
    monkeypatch.setattr(CD, "_team_roster_write", lambda posts: written.append(posts))
    r = app.post(BASE + "/roster", json={"reset": True})
    assert r.status_code == 200
    assert [p["name"] for p in written[0]] == ["审核", "设计", "执行", "探查"]
    assert all(p["scheme"] == "" for p in written[0])


def test_a_seated_post_member_cannot_switch_models_at_all(env, app, monkeypatch):
    """席位成员的方案与模型归编队管：在它的会话里切了，下次就位又按编队来，两头对不上。"""
    _lead(env, model="kimi-k3", conn="Kimi")
    _set_roster(monkeypatch)
    r = _spawn(app, post="审核", brief="审")
    m = _sessions()[r["sid"]]
    m.busy, m.session_id, m.emit = False, None, (lambda ev: None)
    monkeypatch.setattr(RT, "_pick_model", lambda conn, model: ({"name": conn or "Kimi"}, {"id": model}, ""))

    def _set(s, model, conn=None):
        return app.post("/api/harness/set_model",
                        json={"sid": s.sid, "model": model, "conn": conn}).get_json()

    r = _set(m, "kimi-k2.6", "Kimi")
    assert r["ok"] is False and "编队" in r["err"] and m.model == "kimi-k3", "同方案内也不许"
    assert _set(m, "kimi-k3", "Kimi")["ok"], "切回它正在用的：什么都没变，照常幂等放行"


def test_which_post_a_member_seats_comes_from_the_board(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    r = _spawn(app, post="审核", brief="审")
    t = _spawn(app, archetype="worker", brief="做")
    assert TR._post_of_member(_sessions()[r["sid"]]) == "reviewer"
    assert TR._post_of_member(_sessions()[t["sid"]]) is None
    assert TR._post_of_member(_lead_s()) is None
    assert TR._post_of_member(FakeSession("x", team_root=LEAD_SID)) is None


def test_the_lead_rules_name_the_posts_and_tell_the_lead_to_dispatch(env, monkeypatch):
    """用户拍板「负责人一直处理，从来不分派任务」：引导词开头就讲它是指挥的人。"""
    from src.harness import bridges as B
    posts = R.clean_roster(_review_on_b(scheme="方案A", model="m-a"))
    monkeypatch.setattr(B, "_roster_summary", lambda: R.lead_summary_text(posts))
    text = B.team_lead_bridge_text()
    assert "你是指挥的人" in text and "自己从头做到尾只限于小活" in text
    assert "- 审核（审核者）：方案A / m-a / 自动接任务" in text
    assert "- 执行（实施者）：跟负责人 / 点名才动" in text
    assert 'team_task_update(action="reassign", owner="岗位名")' in text
    assert 'team_spawn(post="岗位名", task_ids=[…])' in text
    assert "你不用也不能另给 model" in text
    assert "任务就绪不会自动开始" in text
    assert "不直接和用户对话" in B.team_member_bridge_text(), "成员版这一批没动"
