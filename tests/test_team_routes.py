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
  · 用户 @ 岗位（POST /direct）：不经负责人的模型直投成员；没就位的先补建；一个岗位
    用不了整条拒、起不来逐项报；负责人怎么知道（三条路）与成员答复的回显
  · 岗位自动接：哪些任务接、被谁接、放回的与取消指派的不接回、叫停期间不接、指派不了
    记在板上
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
from src.harness.team import marks as M                     # noqa: E402
from src.harness.team import roster as R                     # noqa: E402
from src.harness.team import service as SVC                 # noqa: E402
from src.harness.team import store as ST                    # noqa: E402
from src.harness.team import types as T                     # noqa: E402

LEAD_SID, MEM_SID = "lead-session-0001", "member-session-01"
MEM2 = "member-session-02"
BASE = "/api/harness/team"
LEAD = {"sid": LEAD_SID, "lead": True}
NOTE = SM.TEAM_NOTE_PREFIX
# 成员答复的知情通知后面跟着的那一段：说清这是回显、不是给负责人的任务
ECHO_NOTE = "（这是回显给你知情的，不是给你的任务：用户在直接跟它说，不要替它做、不要复述，等用户的下一条）"
REAL_MUSTER_LATER = TR._muster_later     # _set_roster 会把它桩掉：要走真后台线程的用例从这里取回去


class FakeSession:
    """会话替身：只有 team_routes 会摸到的那些属性，方法都记账。"""

    def __init__(self, sid, **kw):
        self.sid = sid
        self.team_locked = kw.get("team_locked", False)
        self.team = False if self.team_locked else kw.get("team", True)
        self.team_root = kw.get("team_root")
        self.team_name = kw.get("team_name")
        self.team_archetype = kw.get("team_archetype")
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
        self._bg_tasks = dict(kw.get("bg_tasks") or {})
        self.ctx_used_live = kw.get("ctx_used_live", 0)
        self._tool = kw.get("tool")
        self.machine, self.inbox, self.sent = [], [], []
        self.direct_flags = []           # 与 inbox 对齐：入队的每一条是不是用户 @ 的直达
        self.direct_notes = []           # 与 inbox 对齐：入队的直达条目带的摘要（卡片标题用）
        self.admitted = []               # 与 inbox 对齐：入队时带的 (图片, 文件)
        self.sent_args = []              # 发消息时带的 (图片, 文件)——附件跟着直达走
        self.team_direct_turn = False
        self.emitted = []                # emit 出去的事件（负责人会话流里的行）
        self._gen = 0                    # 世代号：/queue 入账的响应带上它
        self.killed, self.revives, self.starts = [], [], 0
        self._team_halt = False          # 用户叫停过；叫停、中断各记一笔（halts / interrupts）
        self.halts, self.interrupts = [], []
        self.send_ok, self.send_err = kw.get("send_ok", True), kw.get(
            "send_err", "claude 正在回复中，请稍候")
        self.revive_ok = kw.get("revive_ok", True)
        self.start_error = kw.get("start_error")
        self._start_lock = threading.RLock()

    def emit(self, item):
        self.emitted.append(dict(item))
        return item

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
                    machine=False, key=None, direct=False, direct_note=""):
        self.inbox.append(text)
        self.direct_flags.append(bool(direct))     # 这条是不是用户 @ 给它的
        self.direct_notes.append(direct_note)
        self.admitted.append((list(image_paths or []), list(file_paths or [])))
        return "u%d" % len(self.inbox)

    def send_message(self, text, image_paths=None, file_paths=None, boundary=True,
                     cmd=None, skip_capacity=False):
        self.sent.append((text, boundary))
        self.sent_args.append((list(image_paths or []), list(file_paths or [])))
        if not self.send_ok:
            return False, self.send_err
        self.busy, self.busy_since = True, 222
        return True, None

    def kill_proc(self, quiet=False):
        self.killed.append(quiet)
        self.alive, self.busy = False, False

    def bg_busy(self):
        return bool(self._bg_tasks) or bool(self._bg_shells)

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


def test_a_member_with_background_subagents_is_never_reclaimed(env, app, monkeypatch):
    """用户令「子代理后台执行时，主会话不能被杀导致子代理无法正常返回」：成员主回合
    已结束（busy=False）但后台子代理/后台命令还在跑（bg_busy=True）不算闲置——
    回收 kill 会把它们一起杀掉。"""
    monkeypatch.setattr(TR, "MAX_LIVE_MEMBERS", 2)
    _lead(env)
    a = _spawn_idle(app, archetype="worker", brief="做")["sid"]
    b = _spawn_idle(app, archetype="worker", brief="做")["sid"]
    SM._sessions[a].last_active, SM._sessions[b].last_active = 1, 2   # a 最久没动
    SM._sessions[a]._bg_tasks = {"tu1": {"t0": time.time(), "desc": "审计",
                                         "aid": "", "task_id": ""}}
    r = _spawn(app, archetype="worker", brief="做")
    assert r["ok"] and r["reclaimed"] == ["worker#2"], r
    assert SM._sessions[a].killed == [], "带着后台子代理的成员不许回收"
    assert SM._sessions[b].killed == [True]


def test_reclaim_rechecks_bg_busy_before_kill(env, app, monkeypatch):
    """P2-3：选入 idle 之后、kill 之前读线程刚登记后台子代理——回收前锁内复检拦住。"""
    monkeypatch.setattr(TR, "MAX_LIVE_MEMBERS", 2)
    _lead(env)
    a = _spawn_idle(app, archetype="worker", brief="做")["sid"]
    b = _spawn_idle(app, archetype="worker", brief="做")["sid"]
    SM._sessions[a].last_active, SM._sessions[b].last_active = 1, 2
    sa = SM._sessions[a]
    # 模拟「选出 idle 后、拿到锁前刚登记后台子代理」：peek 进 idle 时 bg_busy 假、
    # kill 前锁内复检时真
    calls = {"n": 0}
    real = sa.bg_busy

    def late_bg(self_):
        if self_ is sa:
            calls["n"] += 1
            return calls["n"] >= 2
        return real()
    for sess in (sa, SM._sessions[b]):
        sess.bg_busy = types.MethodType(late_bg, sess)
    r = _spawn(app, archetype="worker", brief="做")
    assert r["ok"] and r["reclaimed"] == ["worker#2"], r
    assert sa.killed == [], "锁内复检见到后台子代理：不杀"
    assert SM._sessions[b].killed == [True]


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
    assert mem.get("direct") is False and mem.get("direct_text") == "", "这一轮不是用户 @ 出来的：面板数据里照旧"
    assert r["lead"].get("direct") is False, "负责人没有「用户直接指示」这一说"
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


def test_overview_says_when_a_member_is_working_on_a_users_direct_message(env, app, monkeypatch):
    """用户 @ 成员下的指示不在任务板上：面板的卡片不能因为它名下没有任务就说「还没有分到任务」
    （用户：「审核者一直显示还没有分到任务——我明明@了」）。"""
    ms = _review_team(env, monkeypatch)
    assert _direct(app, "@审核 审计一下登录页有没有越权")["results"][0]["sent"] is True
    mem = _overview(app, LEAD_SID)["members"][0]
    assert (mem["name"], mem["busy"]) == ("审核", True), "它确实在干活"
    assert mem.get("direct") is True, "面板数据要认得出：这一轮是用户 @ 出来的，不是名下的任务"
    assert mem.get("direct_text") == "审计一下登录页有没有越权", "带上用户那句话，卡片上有东西可写"
    ms.team_direct_turn = False                                 # 这一轮收尾了
    assert _overview(app, LEAD_SID)["members"][0]["direct"] is False
    # 成员正忙、这句话排进了它的收件箱：还没轮到它，不算在处理
    busy = _review_team(env, monkeypatch)
    busy.busy = True
    assert _direct(app, "@审核 排着的那一句")["results"][0]["queued"] is True
    assert _overview(app, LEAD_SID)["members"][0]["direct"] is False
    # 很长的一句话只带前面 80 个字，一个不多一个不少；换行压成空格（卡片标题是一行）
    _review_team(env, monkeypatch)
    _direct(app, "@审核 " + "长" * 300)
    assert _overview(app, LEAD_SID)["members"][0]["direct_text"] == "长" * 80
    _review_team(env, monkeypatch)
    _direct(app, "@审核 第一行\n第二行")
    assert _overview(app, LEAD_SID)["members"][0]["direct_text"] == "第一行 第二行"


def test_the_card_summary_rides_on_each_direct_message_instead_of_sitting_on_the_member(env, app, monkeypatch):
    """摘要记在每一条消息上，不是投递时写到成员会话上就完：成员在答前一条的时候又排进
    后一条，卡片上不能是后一条的摘要；排着的几条也各带各的，等泵发出去再用。"""
    ms = _review_team(env, monkeypatch)
    assert _direct(app, "@审核 第一句")["results"][0]["sent"] is True
    assert (ms.team_direct_turn, ms.team_direct_text) == (True, "第一句")
    assert _direct(app, "@审核 第二句")["results"][0]["queued"] is True, "替身发完消息算在忙"
    assert ms.team_direct_text == "第一句", "它还在答第一句：摘要不许被排着的第二条冲掉"
    assert ms.direct_notes == ["第二句"], "第二条带着自己的摘要在排着"
    _direct(app, "@审核 排着的第三句")
    _direct(app, "@审核 排着的第四句")
    assert ms.direct_notes == ["第二句", "排着的第三句", "排着的第四句"], "各带各的"
    assert ms.team_direct_text == "第一句", "排着几条都不动它：卡片上仍是它正在答的那一句"
    ms.team_direct_text = ""                            # 当它还没答过直达：纯排着的几条不留摘要
    _direct(app, "@审核 排着的第五句")
    assert ms.team_direct_text == "", "都还没轮到：会话上不留摘要"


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


def test_deleting_the_lead_takes_its_cards_with_it(env, app):
    """负责人会话流里那两张卡的持久记录随会话删（它们是给这个会话流看的）。"""
    _lead(env)
    assert M.record(LEAD_SID, "team_reply", {"kind": "team_reply", "text": "x"}, {"ts": 5})
    assert os.path.exists(M.path(LEAD_SID))
    assert _delete(app, LEAD_SID) == {"ok": True}
    assert not os.path.exists(M.path(LEAD_SID))


def test_deleting_a_member_leaves_the_leads_cards_alone(env, app):
    _lead(env)
    _member(env)
    M.record(LEAD_SID, "team_reply", {"kind": "team_reply", "text": "x"}, {"ts": 5})
    assert _delete(app, MEM_SID)["ok"]
    assert [r["text"] for r in M.load(LEAD_SID)] == ["x"]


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
    monkeypatch.setattr(TR, "_muster_later", lambda root, s, only=None, then_dispatch=False: None)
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


def test_the_leads_transcript_is_read_once_per_muster_round_and_not_at_all_when_everyone_is_seated(
        env, app, monkeypatch):
    """背景要整份读负责人的转写才摘得出来：一轮补位里有几个岗位要就位也只读一次；岗位
    都在的那一轮（负责人每次动团队都会跑一遍）一次都不读。"""
    _lead(env)
    _set_roster(monkeypatch)
    import src.harness.transcript as TX
    reads = []

    def transcript_for(s):
        reads.append(s.sid)
        return [{"role": "user", "text": "把登录页改一下"}]
    monkeypatch.setattr(TX, "transcript_for", transcript_for)
    assert TR._muster(LEAD_SID, _lead_s()) == 4
    assert reads == [LEAD_SID]
    for m in _board()["members"]:
        assert "用户：把登录页改一下" in _sessions()[m["sid"]].sent[0][0]
    assert TR._muster(LEAD_SID, _lead_s()) == 0 and reads == [LEAD_SID], "都就位了：不读转写"


def test_building_a_task_or_dispatching_work_is_what_starts_the_team(env, app, monkeypatch):
    """团队开关默认开，所以「开团队」落在负责人的动作上：建任务、拉成员、指派算开工；
    只看板不算；成员建任务也不算（用户拍板「开团队时自动拉起全编队」）。"""
    _set_roster(monkeypatch)
    _lead(env)
    calls = []
    monkeypatch.setattr(TR, "_muster_later", lambda root, s, only=None, then_dispatch=False: calls.append((root, s.sid, only)))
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
    monkeypatch.setattr(TR, "_muster_later", lambda root, s, only=None, then_dispatch=False: calls.append(root))
    r = _call(app, LEAD_SID, "team_task_create", subject="缺说明")
    assert not r["ok"] and calls == []


def test_the_muster_runs_in_a_thread_and_the_empty_roster_starts_none(env, monkeypatch):
    _lead(env)
    done, ran = threading.Event(), []
    monkeypatch.setattr(TR, "_roster", lambda: [])
    monkeypatch.setattr(TR, "_muster", lambda root, s, only=None, then_dispatch=False: ran.append((root, only)) or done.set())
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


def test_the_lead_process_is_not_restarted_by_the_team_toggle_while_background_tasks_run(env, app, monkeypatch):
    """关/开团队本来要 kill+revive 负责人进程换引导词；后台子代理/后台命令在飞时不杀
    （用户令「子代理后台执行时，主会话不能被杀导致子代理无法正常返回」）。"""
    _lead(env, team=True)
    s = _lead_s()
    s._bg_shells = {"b1": {"t0": 0, "desc": "盯网络", "cmd": "ping"}}
    monkeypatch.setattr(TR, "_muster_later", lambda root, s, only=None, then_dispatch=False: None)
    r = _mode(app, LEAD_SID, on=False)
    assert r["ok"] and s.killed == [], "后台命令在飞时开关团队不重启负责人进程"
    s._bg_shells.clear()
    r = _mode(app, LEAD_SID, on=True)
    assert r["ok"] and s.killed == [True] and s.revives == [True], "后台任务跑完后恢复 kill+revive"


def test_turning_the_team_on_triggers_the_muster_and_turning_it_off_does_not(env, app, monkeypatch):
    _set_roster(monkeypatch)
    _lead(env, team=False)
    calls = []
    monkeypatch.setattr(TR, "_muster_later",
                        lambda root, s, only=None, then_dispatch=False: calls.append((only, then_dispatch)))
    assert _mode(app, LEAD_SID, on=True)["ok"] and calls == [(None, True)], "开团队：补齐全编队，再看板上攒下的任务"
    assert _mode(app, LEAD_SID, on=False)["ok"] and calls == [(None, True)]
    assert _mode(app, LEAD_SID, on=True)["ok"] and calls == [(None, True)] * 2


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
    assert "放回的、和你取消指派的，不会自己再被接走" in text
    assert "任务板上 actor 是 user 的 direct 事件" in text
    # 用户 @ 成员被负责人抢着做过（用户拍板「我让审核审计代码，负责人也开始了审计！这是明显的错误」）：
    # 引导词把「那是用户对那个成员说的」写明
    assert "那是用户对那个成员说的，不是对你说的" in text
    assert "不要替它做、不要重复转达、不要插手" in text
    assert "它不会叫醒你" in text
    member = B.team_member_bridge_text()
    assert "例外是消息开头带【用户直接指示】" in member and "不是负责人转述" in member
    assert "照常 team_report" in member, "它仍然知道有事要报给负责人"


# ================================================================ 用户 @ 岗位

def _direct(app, text="@审核 看一下登录页", sid=LEAD_SID, **body):
    return app.post(BASE + "/direct", json=dict({"sid": sid, "text": text}, **body)).get_json()


def _seated(post_id="reviewer"):
    """已经就位的岗位：返回 (成员登记, 会话替身)。"""
    m = next(m for m in _board()["members"] if m.get("post") == post_id)
    return m, _sessions()[m["sid"]]


def _review_team(env, monkeypatch, posts=None):
    """默认编队全员就位（posts 可换成别的岗位表），四个成员都改成空闲——替身收到
    就位说明后算在忙。返回第一个岗位的会话。"""
    _lead(env)
    _set_roster(monkeypatch, posts)
    TR._muster(LEAD_SID, _lead_s())
    for m in _board()["members"]:
        _sessions()[m["sid"]].busy = False
    return _sessions()[_board()["members"][0]["sid"]]


def _wait_until(cond, timeout=5.0):
    """等后台线程（告诉成员「任务派给你了」、后台补岗位）把事做完。"""
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.005)
    return bool(cond())


def _owner(tid):
    return SVC.get(LEAD_SID, LEAD, tid)["owner"]


# ---- 投给谁、怎么投 ----

def test_a_message_that_starts_with_a_post_name_goes_straight_to_that_member(env, app, monkeypatch):
    """不经负责人的模型转达：用户在负责人输入框里写「@审核 …」，工具直接投给审核。"""
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    r = _direct(app, "@审核 登录页有没有越权？帮我看一下")
    assert r == {"ok": True, "direct": True, "results": [
        {"post": "审核", "member": "审核", "sid": ms.sid, "created": False, "queued": False,
         "sent": True}]}
    assert ms.sent[-1] == ("【用户直接指示】\n\n登录页有没有越权？帮我看一下", True)
    assert ms.team_direct_turn is True, "这一轮结束时的最终文字要回显给用户"
    # 用户 @ 成员的事不叫醒负责人（用户拍板「责任人竟然被唤醒了 … 这是明显的错误」）：负责人
    # 会话流里有一行、板上有这笔账，负责人自己看板时读得到
    row = {"kind": "team_direct", "text": "登录页有没有越权？帮我看一下", "to": ["审核"],
           "results": r["results"], "n_images": 0, "files": []}
    assert lead.emitted[-1] == row
    ev = _board()["events"][-1]
    assert (ev["kind"], ev["actor"], ev["text"]) == (
        "direct", "user", "→ 「审核」：登录页有没有越权？帮我看一下")
    assert lead.sent == [] and lead.machine == [], "空闲的负责人没有被叫醒：这句话不是对它说的"


def test_a_busy_member_gets_it_queued_with_its_attachments(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    ms.busy = True
    r = _direct(app, "@审核 看一下这张图", images=["D:/shots/a.png"], files=["D:/docs/b.txt"])
    assert (r["results"][0]["queued"], r["results"][0]["sent"]) == (True, False)
    assert ms.inbox == ["【用户直接指示】\n\n看一下这张图"]
    assert ms.admitted == [(["D:/shots/a.png"], ["D:/docs/b.txt"])]
    assert ms.direct_flags[-1] is True and ms.team_direct_turn is False, "泵把它发出去时才标记这一回合"


def test_attachments_travel_with_a_direct_message(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    _direct(app, "@审核 看一下这些", images=["D:/shots/a.png", "D:/shots/b.png"], files=["D:/docs/c.txt"])
    assert ms.sent_args[-1] == (["D:/shots/a.png", "D:/shots/b.png"], ["D:/docs/c.txt"])


@pytest.mark.parametrize("state", ["busy", "halted", "waiting"])
def test_a_direct_message_never_reaches_the_lead_whatever_it_is_doing(env, app, monkeypatch, state):
    """用户 @ 成员是用户跟那个成员之间的事：负责人在忙、被叫停、在 team_wait 里等，都不为这一条
    动——不叫醒、不入账、不压着、也不经 team_wait 推给它（用户拍板「这是明显的错误」）。"""
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    since = _board()["seq"]
    if state == "busy":
        lead.busy = True
    elif state == "halted":
        lead.team_halt()
    else:
        with TR._wait_lock:
            TR._waiting[LEAD_SID] = 1
    _direct(app, "@审核 看一下")
    assert len(ms.sent) == 2 and ms.sent[-1][0] == "【用户直接指示】\n\n看一下"
    assert lead.sent == [] and lead.machine == [], "成员照常收到；负责人这边什么都不发"
    if state == "waiting":
        with TR._wait_lock:
            TR._waiting.pop(LEAD_SID, None)
        r = _poll(app, sid=LEAD_SID, wait_s=0, since_seq=since)
        assert r["events"] == [] and r["timeout"] is True, "用户 @ 成员不是成员的动态：team_wait 不为它返回"
        r = _poll(app, sid=LEAD_SID, wait_s=0, since_seq=since, task_ids=["task-1"])
        assert r["events"] == [], "不带 task_ids 也一样"
    assert _board()["events"][-1]["kind"] == "direct", "板上的账照记：负责人自己看板时读得到"


def test_a_direct_message_does_not_hide_the_members_later_activity_from_team_wait(env, app, monkeypatch):
    """用户的直达不推给负责人，但成员之后在板上的动作照常推：不能把水位一起带走。"""
    ms = _review_team(env, monkeypatch)
    since = _board()["seq"]
    _direct(app, "@审核 看一下")
    SVC.create(LEAD_SID, {"sid": ms.sid, "name": "审核"}, "成员自己建的任务", "d")   # actor 是成员名
    with TR._wait_lock:
        TR._waiting.pop(LEAD_SID, None)
    r = _poll(app, sid=LEAD_SID, wait_s=0, since_seq=since)
    assert [e["kind"] for e in r["events"]] == ["create"], "直达那一笔不推，成员建任务那一笔照常推"


def test_a_post_that_is_not_seated_yet_is_seated_first_with_the_message_in_its_first_turn(
        env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    r = _direct(app, "@审核 登录页有没有越权？", images=["D:/shots/a.png"], files=["D:/docs/b.txt"])
    got = r["results"][0]
    assert (r["direct"], got["created"], got["sent"]) == (True, True, True)
    assert [(m["name"], m["post"]) for m in _board()["members"]] == [("审核", "reviewer")], \
        "只补被点名的岗位，不全编队拉起"
    ms = _sessions()[got["sid"]]
    assert len(env.made) == 1 and len(ms.sent) == 1, "就位说明与这句话是同一条消息"
    text = ms.sent[0][0]
    assert text.startswith("【就位说明】你是本团队「审核」岗的成员（原型：审核者）")
    assert "【现在做什么】" not in text, "带着用户的话就位，不再说「你暂时没有具体任务」"
    assert text.endswith("\n\n【用户直接指示】\n\n登录页有没有越权？")
    assert ms.sent_args == [(["D:/shots/a.png"], ["D:/docs/b.txt"])]
    assert ms.team_direct_turn is True and _kinds() == ["spawn", "muster", "direct"]


def test_a_seated_member_whose_first_message_does_not_go_out_says_so_and_wakes_nobody(
        env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)

    def make(sid, **kw):
        s = FakeSession(sid, send_ok=False, **kw)
        env.made.append(s)
        return s
    env.make = make
    lead = _lead_s()
    r = _direct(app, "@审核 看一下")
    got = r["results"][0]
    assert (got["created"], "sent" in got, "queued" in got) == (True, False, False)
    assert got["err"] == "成员已就位，但这句话没发出去（claude 正在回复中，请稍候）——再 @ 一次"
    assert lead.sent == [] and lead.machine == [], "一个都没送到：不为这个叫醒负责人"
    assert lead.emitted[-1]["kind"] == "team_direct" and _kinds()[-1] == "direct", \
        "负责人会话里照样有这一行、板上有这笔账"
    assert _seated()[1].team_direct_turn is False


def test_a_message_that_does_not_start_with_a_post_name_is_not_a_direct_message(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    n, seq = len(ms.sent), _board()["seq"]
    assert _direct(app, "我觉得 @审核 说得对，帮我看下") == {"ok": True, "direct": False}
    assert _direct(app, "@没有这个岗位 看一下") == {"ok": True, "direct": False}
    assert _direct(app, "叫审核 看一下") == {"ok": True, "direct": False}, "没有 @ 就不是直达"
    assert (len(ms.sent), ms.inbox, lead.sent, lead.emitted) == (n, [], [], [])
    assert _board()["seq"] == seq, "一个字都没动：前端照常把它发给负责人"


def test_a_post_name_followed_straight_by_punctuation_is_still_a_direct_message(env, app, monkeypatch):
    """中文输入法的常态写法：名字后面不空格、直接跟标点。标点当分隔，不进正文。"""
    _review_team(env, monkeypatch)
    lead = _lead_s()

    def idle():          # 替身收到一条就算在忙、下一条入队：每句之前都拨回空闲，看的是「发出去了」
        for m in _board()["members"]:
            _sessions()[m["sid"]].busy = False
    idle()
    assert _direct(app, "@审核，看一下登录页")["results"][0]["sent"] is True
    assert _seated()[1].sent[-1][0] == "【用户直接指示】\n\n看一下登录页"
    assert lead.emitted[-1]["kind"] == "team_direct" and lead.emitted[-1]["text"] == "看一下登录页"
    idle()
    r = _direct(app, "@设计 @执行，接口按 v2 来")
    assert [x["post"] for x in r["results"]] == ["设计", "执行"]
    assert _seated("designer")[1].sent[-1][0] == "【用户直接指示】（这一条同时发给了：执行）\n\n接口按 v2 来"
    assert _seated("worker")[1].sent[-1][0] == "【用户直接指示】（这一条同时发给了：设计）\n\n接口按 v2 来"
    # 顿号后面不带 @ 的名字不是第二个目标：只有设计收到，正文原样带着它（那一行上看得见发给谁）
    idle()
    worker = _seated("worker")[1]
    n = len(worker.sent)
    r = _direct(app, "@设计、执行 接口按 v2 来")
    assert [x["post"] for x in r["results"]] == ["设计"]
    assert _seated("designer")[1].sent[-1][0] == "【用户直接指示】\n\n执行 接口按 v2 来"
    assert len(worker.sent) == n
    assert _code(_direct(app, "@审核：")) == (False, "TEAM_INVALID_ARGUMENT"), "只有名字和标点，没有正文"


def test_a_direct_message_to_a_post_that_cannot_launch_is_refused_before_anything_moves(
        env, app, monkeypatch):
    _lead(env, model="m-a", conn="方案A")
    _launch_schemes(monkeypatch)
    _set_roster(monkeypatch, _review_on_b(scheme="没有这个方案", model="m"))
    lead = _lead_s()
    r = _direct(app, "@审核 @设计 看一下")
    assert _code(r) == (False, "TEAM_POST_LAUNCH_INVALID")
    assert env.made == [] and _board()["members"] == [] and lead.sent == [] and lead.emitted == [], \
        "先全部解析再动手：一个岗位用不了，另一个也不动"


def test_one_post_that_cannot_start_does_not_stop_the_others(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)

    def make(sid, **kw):
        s = FakeSession(sid, **kw)
        s.start_error = RuntimeError("端口被占") if kw.get("title") == "审核" else None
        env.made.append(s)
        return s
    env.make = make
    r = _direct(app, "@审核 @设计 看一下")
    bad, good = r["results"]
    assert (bad["post"], bad["code"]) == ("审核", "TEAM_SPAWN_FAILED") and "成员会话没起来" in bad["err"]
    assert (good["post"], good["created"], good["sent"]) == ("设计", True, True)
    assert [(m["name"], m["post"]) for m in _board()["members"]] == [("设计", "designer")], \
        "没起来的撤回登记"
    assert _seated("designer")[1].sent[0][0].endswith(
        "【用户直接指示】（这一条同时发给了：审核）\n\n看一下"), "每个成员知道这一条还发给了谁"
    assert _lead_s().sent == [] and _lead_s().machine == [], "有一个送到了也不叫醒负责人"
    assert _seated("designer")[1].team_direct_text == "看一下", "面板用的摘要记在送到的那个成员名下"


def test_an_unexpected_error_on_one_post_is_reported_and_the_others_still_go(env, app, monkeypatch):
    _review_team(env, monkeypatch)
    real = TR._member_session

    def flaky(root, name):
        if name == "审核":
            raise RuntimeError("会话表读炸了")
        return real(root, name)
    monkeypatch.setattr(TR, "_member_session", flaky)
    r = _direct(app, "@审核 @设计 看一下")
    bad, good = r["results"]
    assert (bad["post"], bad["code"], bad["err"]) == ("审核", "TEAM_SPAWN_FAILED", "这一条没送到（会话表读炸了）")
    assert good["sent"] is True and len(env.made) == 4, "已经在位的成员不重复建"


def test_a_bare_mention_without_a_message_is_refused(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    n, seq = len(ms.sent), _board()["seq"]
    for text in ("@审核", "@审核   "):
        r = _direct(app, text)
        assert _code(r) == (False, "TEAM_INVALID_ARGUMENT") and "写上要对它说的话" in r["err"], repr(text)
    assert (len(ms.sent), ms.inbox, _board()["seq"]) == (n, [], seq)
    assert _direct(app, "@审核", images=["D:/shots/a.png"])["direct"] is True, "只带附件也算有话"


def test_a_direct_message_longer_than_the_cap_is_refused(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    n, lead = len(ms.sent), _lead_s()
    r = _direct(app, "@审核 " + "长" * TR.DIRECT_TEXT_MAX)
    assert _code(r) == (False, "TEAM_INVALID_ARGUMENT") and "太长" in r["err"]
    assert len(ms.sent) == n and ms.inbox == [] and lead.emitted == [] and lead.sent == []


def test_a_quoted_message_goes_in_front_of_the_body(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    quote = "> 引用负责人：登录页已经改完了\n\n"
    _direct(app, "@审核 这个呢", prefix=quote)
    assert ms.sent[-1][0] == "【用户直接指示】\n\n" + quote + "这个呢"
    assert _board()["events"][-1]["text"] == "→ 「审核」：" + quote.strip() + "\n\n这个呢"


@pytest.mark.parametrize("who, code", [("member", "TEAM_LEAD_REQUIRED"), ("stranger", "TEAM_CALLER_UNKNOWN"),
                                      ("team_off", "TEAM_DISABLED"), ("closed", "TEAM_CALLER_UNKNOWN")])
def test_only_the_lead_of_a_team_can_send_a_direct_message(env, app, monkeypatch, who, code):
    lead = _lead(env)
    _set_roster(monkeypatch)
    sid = LEAD_SID
    if who == "member":
        _member(env)
        sid = MEM_SID
    elif who == "stranger":
        sid = "no-such-session"
    elif who == "team_off":
        lead.team = False
    else:
        lead._closed = True
    assert _code(_direct(app, "@审核 看一下", sid=sid))[1] == code
    assert env.made == [] and lead.emitted == []


def test_a_direct_message_is_booked_whether_or_not_it_arrived_and_never_wakes_the_lead(
        env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    ms.send_ok = False
    lead = _lead_s()
    r = _direct(app, "@审核 看一下")
    assert r["results"][0]["code"] == "TEAM_SEND_FAILED" and "没发出去" in r["results"][0]["err"]
    assert ms.team_direct_turn is False, "没发出去就没有这一回合：标记不留给它的下一个回合"
    assert lead.sent == [] and lead.machine == [], "没送到的不叫醒：用户已经在这一行上看到原因了"
    assert _kinds()[-1] == "direct" and lead.emitted[-1]["kind"] == "team_direct"
    ms.send_ok = True
    assert _direct(app, "@审核 再看一下")["results"][0]["sent"] is True
    assert lead.sent == [] and lead.machine == [], "送到了也不叫醒：这句话不是对负责人说的"
    assert _kinds()[-1] == "direct", "板上的账照记"


def test_the_knowing_switch_now_only_governs_a_members_answer(env, app, monkeypatch):
    """开关原先同时管「用户的直达」与「成员的答复」；直达不再走叫醒那三条路，开关只剩答复这一头。"""
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    monkeypatch.setattr(TR, "TELL_LEAD_DIRECT", False)
    _direct(app, "@审核 看一下")
    TR._member_replied(ms, {"result": "没有越权", "is_error": False})
    assert lead.sent == [] and lead.machine == [], "关掉：答复也不叫醒"
    assert _board()["events"][-1]["kind"] == "reply", "板上的账照记"


# ---- 成员答复的回显与知情 ----

def test_a_members_answer_to_the_user_is_echoed_into_the_leads_stream(env, app, monkeypatch):
    """用户拍板「负责人流里回显一行，点一下切到成员页签看全程」。"""
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    TR._member_replied(ms, {"result": "登录页没有越权，但有一处没判空", "is_error": False})
    assert lead.emitted[-1] == {"kind": "team_reply", "member": "审核", "msid": ms.sid,
                                "text": "登录页没有越权，但有一处没判空"}
    ev = _board()["events"][-1]
    assert (ev["kind"], ev["actor"], ev["member"], ev["text"]) == (
        "reply", "审核", "审核", "答复了用户：登录页没有越权，但有一处没判空")
    assert lead.sent[-1] == (NOTE + "「审核」答复了用户：登录页没有越权，但有一处没判空" + ECHO_NOTE, False)


@pytest.mark.parametrize("result", [None, {"result": "", "is_error": False},
                                    {"result": "报错了", "is_error": True}])
def test_an_answer_with_no_text_says_so(env, app, monkeypatch, result):
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    TR._member_replied(ms, result)
    assert lead.emitted[-1]["text"] == ""
    assert _board()["events"][-1]["text"] == "答复了用户：（这一轮没有文字答复）"
    assert lead.sent[-1][0] == NOTE + "「审核」答复了用户：（这一轮没有文字答复）" + ECHO_NOTE


def test_a_long_answer_is_cut_for_the_echo_and_the_note(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    TR._member_replied(ms, {"result": "长" * 9000, "is_error": False})
    assert lead.emitted[-1]["text"] == "长" * TR.REPLY_ECHO_MAX, "完整过程在成员的页签里"
    assert _board()["events"][-1]["text"] == ("答复了用户：" + "长" * T.EVENT_TEXT_MAX)[:T.EVENT_TEXT_MAX]
    assert lead.sent[-1][0] == NOTE + "「审核」答复了用户：" + "长" * 300 + ECHO_NOTE


# ---- 两张卡的持久记录：发事件的同时落盘，投影重建、后端重启之后靠它放回会话流
#      （重建那头见 tests/test_team_marks.py）。用户拍板「这个红框内的回来的通知卡我很喜欢，
#      务必保留」「希望一直在」 ----

def test_a_direct_message_is_written_down_as_it_is_echoed(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    before = M.now_ms()
    _direct(app, "@审核 看一下这些", images=["D:/shots/a.png", "D:/shots/b.png"], files=["D:/docs/c.txt"])
    rows = M.load(LEAD_SID)
    assert [(r["kind"], r["text"], r["n_images"], r["files"]) for r in rows] == [
        ("team_direct", "看一下这些", 2, ["D:/docs/c.txt"])]
    assert [r["post"] for r in rows[0]["results"]] == ["审核"]
    assert before <= rows[0]["at"] <= M.now_ms(), "会话替身的 emit 不给信封：记下落盘的这一刻"


def test_a_members_answer_is_written_down_as_it_is_echoed(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    TR._member_replied(ms, {"result": "登录页没有越权", "is_error": False})
    assert [(r["kind"], r["text"], r["member"], r["msid"]) for r in M.load(LEAD_SID)] == [
        ("team_reply", "登录页没有越权", "审核", ms.sid)]


def test_an_answer_is_written_down_even_when_the_lead_is_not_in_memory(env, app, monkeypatch):
    """负责人不在内存时画不进会话流；持久记录照落——重建的时候它自己回来。"""
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    with SM._sessions_lock:
        SM._sessions.pop(LEAD_SID)
    TR._member_replied(ms, {"result": "做完了", "is_error": False})
    assert lead.emitted == []
    assert [(r["kind"], r["text"]) for r in M.load(LEAD_SID)] == [("team_reply", "做完了")]


@pytest.mark.parametrize("state", ["busy", "waiting", "halted", "gone"])
def test_how_the_lead_hears_of_the_answer_follows_the_same_three_paths(env, app, monkeypatch, state):
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    since = _board()["seq"]
    if state == "busy":
        lead.busy = True
    elif state == "halted":
        lead.team_halt()
    elif state == "waiting":
        with TR._wait_lock:
            TR._waiting[LEAD_SID] = 1
    else:
        with SM._sessions_lock:
            SM._sessions.pop(LEAD_SID)
    TR._member_replied(ms, {"result": "没有越权", "is_error": False})
    assert _board()["events"][-1]["kind"] == "reply", "板上的账照记"
    if state in ("busy", "halted"):
        assert lead.sent == [] and lead.machine == [("「审核」答复了用户：没有越权" + ECHO_NOTE, "team")]
    else:
        assert lead.sent == [] and lead.machine == []
    if state == "gone":
        assert lead.emitted == [], "负责人会话没了：无处回显，也不报错"
    else:
        assert lead.emitted[-1]["kind"] == "team_reply"
    if state == "waiting":
        # 它在 team_wait 里：那一轮轮询自己带着上次的 seq，读得到这条流水（入账的
        # 水位只管「下一次不带 since_seq 的 team_wait 从哪起」，管不到它）
        with TR._wait_lock:
            TR._waiting.pop(LEAD_SID, None)
        r = _poll(app, sid=LEAD_SID, wait_s=0, since_seq=since)
        assert [e["kind"] for e in r["events"]] == ["reply"], "在等的那一轮自己读到答复"
    if state == "busy":
        # 入账的那一句话就是它的知情：之后不带 since_seq 的 team_wait 从水位起，这条
        # 流水不再重复给一遍（带旧 seq 来问的照旧读得到——水位不删账）
        lead.busy = False
        r = _poll(app, sid=LEAD_SID, wait_s=0)
        assert r["events"] == [] and r["timeout"] is True
        r = _poll(app, sid=LEAD_SID, wait_s=0, since_seq=since)
        assert [e["kind"] for e in r["events"]] == ["reply"]


def test_the_session_calls_back_into_the_team_routes_at_the_right_moments():
    assert SM._TEAM_REPLY_HOOK is TR._member_replied
    assert SM._TEAM_RESUME_HOOK is TR._lead_resumed


def test_with_a_real_lead_session_resuming_calls_the_team_hook_once_it_is_no_longer_halted(env, monkeypatch):
    """真会话走一遍：用户点「停止」的那一下不补（用户还没开口）；再开口解除叫停时补。"""
    lead = env.put(SM.HarnessSession(LEAD_SID, cwd="D:/work/proj"))
    seen = []
    monkeypatch.setattr(SM, "_TEAM_RESUME_HOOK", lambda s: seen.append((s.sid, s._team_halt)))
    lead._team_resume()
    assert seen == [(LEAD_SID, False)]
    seen.clear()
    lead.team_halt()
    assert seen == [], "叫停的那一下不触发岗位自动接"
    lead._team_resume()
    assert seen == [(LEAD_SID, False)], "先解除叫停、再回调：回调里看到的已经是正常状态"


def test_resuming_only_catches_up_for_the_lead_of_a_team(monkeypatch):
    calls = []
    monkeypatch.setattr(TR, "_auto_dispatch", lambda root, s: calls.append((root, s.sid)))
    TR._lead_resumed(FakeSession(MEM_SID, team_root=LEAD_SID, team_name="worker#1"))
    TR._lead_resumed(FakeSession("plain-1", team=False))
    TR._lead_resumed(FakeSession(LEAD_SID))
    assert calls == [(LEAD_SID, LEAD_SID)]


def test_with_a_real_member_session_only_the_turn_a_direct_message_started_is_echoed(env, monkeypatch):
    """真会话走一遍：回显只认「用户 @ 触发的那一回合」的最终文字。"""
    ms = env.put(SM.HarnessSession("member-real-1", cwd="D:/work/proj", team_root=LEAD_SID,
                                   team_name="worker#1", team_archetype="worker"))
    ms.alive = True
    seen, sent = [], []
    ok = {"on": True}

    def _send(text, images=None, files=None, boundary=True, cmd=None, skip_capacity=False):
        sent.append(text)
        return (True, None) if ok["on"] else (False, "会话进程已退出")
    monkeypatch.setattr(ms, "send_message", _send)
    monkeypatch.setattr(SM, "_TEAM_REPLY_HOOK", lambda s, result: seen.append((s.sid, result)))

    def answer(text):
        ms.last_result = {"result": text, "is_error": False}
        ms._turn_end()

    answer("任务做完了")
    assert seen == [], "平时的回合（负责人派的活）不回显"
    assert TR._deliver(ms, "【用户直接指示】\n\n看一下", "worker#1", direct=True) == "sent"
    answer("看完了，没有问题")
    ms._turn_end()
    assert seen == [(ms.sid, {"result": "看完了，没有问题", "is_error": False})], "只回显一次"
    # 发不出去就没有这一回合：标记不留给它之后的回合
    ok["on"] = False
    with pytest.raises(T.TeamError):
        TR._deliver(ms, "【用户直接指示】\n\n再看一次", "worker#1", direct=True)
    answer("无关的回合")
    assert len(seen) == 1
    # 被中断的那一轮：如实说没有文字
    ok["on"] = True
    TR._deliver(ms, "【用户直接指示】\n\n第三问", "worker#1", direct=True)
    ms._turn_end(err=True)
    assert seen[-1] == (ms.sid, None)
    # 成员在忙时排队的那条：泵把它发出去之后才标记，这一轮结束照样回显
    ms.busy = True
    TR._deliver(ms, "【用户直接指示】\n\n排队的问", "worker#1", direct=True)
    ms.busy, ms._PUMP_DELAY = False, 0.01
    ms._queue_pump()
    assert _wait_until(lambda: len(sent) == 4 and ms.team_direct_turn), "发出去才标记这一回合"
    answer("排队的答")
    assert seen[-1] == (ms.sid, {"result": "排队的答", "is_error": False})
    # 排队的那条发不出去：条目回插队列，不标记，之后的回合不被当成答复
    ms.busy = True
    TR._deliver(ms, "【用户直接指示】\n\n发不出去的问", "worker#1", direct=True)
    ok["on"] = False
    ms.busy = False
    ms._queue_pump()
    assert _wait_until(lambda: len(sent) == 5 and ms._pumpFailN == 1), "泵试过了，没发出去"
    assert ms.team_direct_turn is False and len(ms._inbox) == 1
    assert ms._inbox[0]["text"] == "【用户直接指示】\n\n发不出去的问", "条目回插队列"
    n = len(seen)
    answer("又一个无关的回合")
    assert len(seen) == n, "没发出去的那条不算：这一轮不是对用户的答复"
    # 用例收尾：撤掉泵的重试链，别让它在本用例之外再跑
    with ms._inbox_lock:
        timer, ms._pump_timer = ms._pump_timer, None
    if timer is not None:
        timer.cancel()


def test_with_a_real_member_session_the_card_summary_is_the_message_being_answered(env, monkeypatch):
    """真会话走一遍：成员忙时连着 @ 两条，泵发出哪一条，面板数据里的摘要就是哪一句。"""
    ms = env.put(SM.HarnessSession("member-real-2", cwd="D:/work/proj", team_root=LEAD_SID,
                                   team_name="worker#2", team_archetype="worker"))
    ms.alive = True
    sent = []

    def _send(text, images=None, files=None, boundary=True, cmd=None, skip_capacity=False):
        sent.append(text)
        return True, None
    monkeypatch.setattr(ms, "send_message", _send)
    ms.busy = True
    TR._deliver(ms, "【用户直接指示】\n\n第一句", "worker#2", direct=True, direct_note="第一句")
    TR._deliver(ms, "【用户直接指示】\n\n第二句", "worker#2", direct=True, direct_note="第二句")
    assert (ms.team_direct_turn, ms.team_direct_text) == (False, ""), "都还没发出去：不算在处理，也没有摘要"
    ms.busy, ms._PUMP_DELAY = False, 0.01
    try:
        ms._queue_pump()
        assert _wait_until(lambda: len(sent) == 1), "泵发出了第一条"
        assert ms.team_direct_text == "第一句", "在答第一句：卡片上是第一句"
        assert ms._inbox[0]["direct_note"] == "第二句", "第二条带着它的摘要还在排着"
        ms._queue_pump()
        assert _wait_until(lambda: len(sent) == 2), "泵发出了第二条"
        assert ms.team_direct_text == "第二句", "轮到第二条：卡片上换成第二句"
        # 没带摘要的一条：宁可卡片上没有摘要，也不把上一条的留在那儿冒充
        ms.busy = True
        TR._deliver(ms, "【用户直接指示】\n\n没带摘要的", "worker#2", direct=True)
        ms.busy = False
        ms._queue_pump()
        assert _wait_until(lambda: len(sent) == 3), "泵发出了第三条"
        assert ms.team_direct_text == "", "没带摘要的那一条：不许把上一条的摘要留在卡片上"
    finally:
        # 用例收尾：撤掉泵的重试链，别让它在本用例之外再跑
        with ms._inbox_lock:
            timer, ms._pump_timer = ms._pump_timer, None
        if timer is not None:
            timer.cancel()


# ================================================================ 岗位自动接

def _create_review(app, subject="审登录页"):
    return _call(app, LEAD_SID, "team_task_create", subject=subject,
                 description="看有没有越权", archetype="reviewer")


def test_a_review_task_is_taken_by_the_review_post_as_soon_as_the_lead_creates_it(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    lead = _lead_s()
    n = len(ms.sent)
    r = _create_review(app)
    assert r["ok"] and (r["owner"], r["status"], r["taken_by"]) == ("审核", "in_progress", "审核")
    assert _kinds()[-3:] == ["create", "reassign", "dispatch"]
    ev = _board()["events"][-1]
    assert (ev["actor"], ev["member"], ev["task"], ev["text"]) == ("system", "审核", r["id"], "「审核」岗自动接了这个任务")
    assert _wait_until(lambda: len(ms.sent) == n + 1)
    assert ms.sent[n][0] == ("【岗位任务】%s《审登录页》已指派给你。用 team_task_get 读完整说明后开始；"
                             "审核类任务的结论首行写 PASS 或 FAIL；做不了就 "
                             "team_task_update(action=\"release\") 放回。" % r["id"])
    assert lead.sent == [] and lead.machine == [], "负责人自己建的：返回里已经告诉它是谁接的，不再叫醒"


def test_a_busy_reviewer_is_assigned_anyway_and_gets_the_note_through_its_queue(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    ms.busy = True
    r = _create_review(app)
    assert r["taken_by"] == "审核"
    assert _wait_until(lambda: len(ms.inbox) == 1)
    assert ms.inbox[0].startswith("【岗位任务】%s" % r["id"]) and len(ms.sent) == 1


def test_when_two_posts_can_take_it_the_one_that_is_free_gets_it(env, app, monkeypatch):
    _review_team(env, monkeypatch, [{"name": "复审甲", "archetype": "reviewer"},
                                    {"name": "复审乙", "archetype": "reviewer"}])
    a, b = _seated("post-1")[1], _seated("post-2")[1]
    a.busy = True
    first = _create_review(app, "第一件")
    assert first["taken_by"] == "复审乙", "甲在忙、乙空着：给乙"
    assert _call(app, b.sid, "team_task_update", task_id=first["id"],
                 expected_revision=first["revision"], action="complete", result="PASS")["ok"]
    a.busy = b.busy = True
    second = _create_review(app, "第二件")
    assert second["taken_by"] == "复审甲", "都在忙、手上都没活：给编队顺序最前的那个"
    assert _wait_until(lambda: a.inbox), "它在忙：任务说明排进它的收件箱"
    assert a.inbox[-1].startswith("【岗位任务】%s" % second["id"])


def test_a_post_without_a_member_is_seated_in_the_background_and_takes_the_task_afterwards(
        env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)
    monkeypatch.setattr(TR, "_muster_later", REAL_MUSTER_LATER)
    r = _create_review(app)
    assert r["ok"] and "taken_by" not in r and (r["owner"], r["status"]) == (None, "pending"), \
        "岗位还没就位：这次调用先回，补建在后台"
    assert _wait_until(lambda: _owner(r["id"]) == "审核" and len(_board()["members"]) == 4)
    assert [(m["name"], m["post"]) for m in _board()["members"]] == [
        ("审核", "reviewer"), ("设计", "designer"), ("执行", "worker"), ("探查", "explorer")], \
        "建任务也算开工：全编队顺带补齐"
    assert _kinds().count("dispatch") == 1, "两个后台线程都看到了这个任务：只指派一次"
    ms = _seated()[1]
    assert _wait_until(lambda: ms.inbox) and ms.inbox[-1].startswith("【岗位任务】%s" % r["id"])


def test_a_task_marked_for_a_post_that_only_moves_when_named_is_left_alone(env, app, monkeypatch):
    _review_team(env, monkeypatch)
    r = _call(app, LEAD_SID, "team_task_create", subject="改登录页", description="d", archetype="worker")
    assert r["ok"] and "taken_by" not in r and (r["owner"], r["status"]) == (None, "pending")
    assert _kinds()[-1] == "create" and len(env.made) == 4, "不接、也不拉人"


def test_a_task_the_member_put_back_is_not_taken_again_until_someone_touches_it(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    r = _create_review(app)
    tid, rev = r["id"], r["revision"]
    assert _wait_until(lambda: len(ms.sent) == 2), "前提：任务说明送到了它手上"
    r = _call(app, ms.sid, "team_task_update", task_id=tid, expected_revision=rev, action="release")
    assert r["ok"] and (r["owner"], r["status"], r["revision"]) == (None, "pending", rev + 1)
    assert _kinds().count("dispatch") == 1, "放回的不接回：不然它做不了、放回、又被接走，自己转圈"
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid, expected_revision=rev + 1,
              action="edit", description="补充：重点看空值")
    assert r["ok"] and _owner(tid) == "审核" and _kinds()[-3:] == ["edit", "reassign", "dispatch"], \
        "有人动过它（负责人改了说明）：重新算该接的。工具的返回是改完那一刻的样子，接走这件事下一轮 team_wait 看得到"


def test_a_task_the_lead_unassigns_is_not_taken_straight_back(env, app, monkeypatch):
    """不然「先取消指派、再 team_spawn 派给别人」这条路永远走不通。"""
    _review_team(env, monkeypatch)
    r = _create_review(app)
    r = _call(app, LEAD_SID, "team_task_update", task_id=r["id"], expected_revision=r["revision"],
              action="reassign", owner="")
    assert r["ok"] and (r["owner"], r["status"]) == (None, "pending")
    assert _kinds().count("dispatch") == 1, "取消指派的那一下不被接回去"
    made = len(env.made)
    sp = _spawn(app, archetype="worker", brief="按审核意见改", task_ids=[r["id"]])
    assert sp["ok"] and sp["tasks"] == [r["id"]] and len(env.made) == made + 1


def test_nothing_is_dispatched_while_the_lead_is_stopped_and_it_catches_up_when_the_user_speaks_again(
        env, app, monkeypatch):
    _review_team(env, monkeypatch)
    lead = _lead_s()
    _member(env)
    _task(1)
    tid = _task(1, archetype="reviewer", blocked_by=[["task-1"]])[0]
    lead.team_halt()
    assert _claim(app, MEM_SID, "task-1")["ok"]
    assert _complete(app, MEM_SID, "task-1")["ok"], "被审的任务做完了，审核任务就绪"
    assert "dispatch" not in _kinds() and _owner(tid) is None, "负责人被叫停期间不触发"
    lead._team_halt = False
    TR._lead_resumed(lead)
    assert _owner(tid) == "审核" and _kinds()[-2:] == ["reassign", "dispatch"]


def test_nothing_is_dispatched_when_the_team_is_off_or_the_lead_is_gone(env, app, monkeypatch):
    lead = _lead(env)
    _set_roster(monkeypatch)
    TR._muster(LEAD_SID, lead)
    for m in _board()["members"]:
        _sessions()[m["sid"]].busy = False
    tid = _task(1, archetype="reviewer")[0]
    lead.team = False
    assert TR._auto_dispatch(LEAD_SID, lead) == [] and _owner(tid) is None
    lead.team = True
    with SM._sessions_lock:
        SM._sessions.pop(LEAD_SID)
    assert TR._auto_dispatch(LEAD_SID, lead) == [] and _owner(tid) is None
    env.put(lead)
    assert [p["name"] for p, _ in TR._auto_dispatch(LEAD_SID, lead)] == ["审核"] and _owner(tid) == "审核", \
        "对照：负责人在、团队开着，同一个任务就被接走"


def test_spawning_a_member_onto_a_task_a_post_already_took_is_refused(env, app, monkeypatch):
    _review_team(env, monkeypatch)
    r = _create_review(app)
    made = len(env.made)
    sp = _spawn(app, archetype="worker", brief="做", task_ids=[r["id"]])
    assert _code(sp) == (False, "TEAM_TASK_TAKEN_BY_POST")
    assert sp["data"] == {"task_id": r["id"], "post": "审核"}
    assert len(env.made) == made and len(_board()["members"]) == 4, "不留成员"


def test_a_dispatch_that_fails_is_written_on_the_board_and_tried_again_later(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch)
    real = SVC.update
    tried = []

    def flaky(root, caller, task_id, rev, action, **kw):
        if action == "reassign":
            tried.append(task_id)
            if len(tried) == 1:
                raise T.TeamError("任务 %s 已被别人改过" % task_id, "TEAM_TASK_STALE_REVISION")
        return real(root, caller, task_id, rev, action, **kw)
    monkeypatch.setattr(SVC, "update", flaky)
    r = _create_review(app)
    assert r["ok"] and "taken_by" not in r and (r["owner"], r["status"]) == (None, "pending"), \
        "任务留在待处理"
    ev = _board()["events"][-1]
    assert (ev["kind"], ev["actor"], ev["member"], ev["task"], ev["text"]) == (
        "dispatch_blocked", "system", "审核", r["id"], "「审核」岗没能接下这个任务：任务 %s 已被别人改过" % r["id"])
    poll = _poll(app, sid=LEAD_SID, wait_s=0, since_seq=0, task_ids=[r["id"]])
    assert [e["kind"] for e in poll["events"]] == ["dispatch_blocked"], "负责人在 team_wait 里等得到这条"
    tid = r["id"]
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid, expected_revision=1,
              action="edit", subject="改个标题")
    assert r["ok"] and _owner(tid) == "审核" and tried == [tid] * 2, \
        "下一次改板（负责人改了标题）重试，这回成了"
    assert _wait_until(lambda: len(ms.sent) == 2)


def test_a_task_a_member_creates_is_dispatched_too(env, app, monkeypatch):
    _review_team(env, monkeypatch)
    _member(env)
    r = _call(app, MEM_SID, "team_task_create", subject="成员建的审核", description="d", archetype="reviewer")
    assert r["ok"] and "taken_by" not in r
    assert _owner(r["id"]) == "审核" and _kinds()[-2:] == ["reassign", "dispatch"]


def test_a_post_takes_one_task_at_a_time_and_the_next_one_when_it_is_done(env, app, monkeypatch):
    ms = _review_team(env, monkeypatch, [{"name": "审核", "archetype": "reviewer"}])
    first = _create_review(app, "第一件")
    second = _create_review(app, "第二件")
    assert first["taken_by"] == "审核" and "taken_by" not in second and second["status"] == "pending", \
        "它手上还有一件没做完：第二件等着"
    assert _wait_until(lambda: len(ms.sent) == 2)
    ms.busy = False
    assert _call(app, ms.sid, "team_task_update", task_id=first["id"],
                 expected_revision=first["revision"], action="complete", result="PASS")["ok"]
    assert _owner(second["id"]) == "审核" and _kinds().count("dispatch") == 2


def test_turning_the_team_on_seats_the_posts_and_dispatches_what_piled_up(env, app, monkeypatch):
    _lead(env, team=False)
    _set_roster(monkeypatch)
    monkeypatch.setattr(TR, "_muster_later", REAL_MUSTER_LATER)
    tid = _task(1, archetype="reviewer")[0]
    assert _mode(app, LEAD_SID, on=True)["ok"]
    assert _wait_until(lambda: _owner(tid) == "审核")
    assert [m["name"] for m in _board()["members"]] == ["审核", "设计", "执行", "探查"]


# ---- 点名指派之前先看一眼能不能成 ----

def test_assigning_a_task_that_cannot_be_assigned_seats_nobody(env, app, monkeypatch):
    """建完成员才发现指派不了（依赖没齐、已完成、revision 旧了），成员已经被那句
    「任务派给你了」叫起来干活了。"""
    _lead(env)
    _set_roster(monkeypatch)
    _task(1)
    tid = _task(1, archetype="reviewer", blocked_by=[["task-1"]])[0]
    for task_id, rev, code in ((tid, 1, "TEAM_TASK_BLOCKED"), ("task-1", 7, "TEAM_TASK_STALE_REVISION"),
                               ("task-1", "1", "TEAM_INVALID_ARGUMENT"), ("task-9", 1, "TEAM_TASK_NOT_FOUND")):
        r = _call(app, LEAD_SID, "team_task_update", task_id=task_id, expected_revision=rev,
                  action="reassign", owner="审核")
        assert _code(r) == (False, code) and env.made == [] and _board()["members"] == [], (task_id, rev)
    assert _claim(app, LEAD_SID, "task-1")["ok"]
    assert _complete(app, LEAD_SID, "task-1")["ok"]
    r = _call(app, LEAD_SID, "team_task_update", task_id="task-1", expected_revision=3,
              action="reassign", owner="审核")
    assert _code(r) == (False, "TEAM_TASK_INVALID_TRANSITION") and env.made == [], "已完成的任务指派不了"
    r = _call(app, LEAD_SID, "team_task_update", task_id=tid, expected_revision=1, action="reassign", owner="审核")
    assert r["ok"] and r["owner"] == "审核" and len(env.made) == 1, "依赖齐了：照旧建成员、把任务并进就位说明"
    assert _sessions()[env.made[0].sid].sent[0][0].endswith(
        "【岗位任务】%s《任务1》已指派给你。用 team_task_get 读完整说明后开始；"
        "审核类任务的结论首行写 PASS 或 FAIL；做不了就 team_task_update(action=\"release\") 放回。" % tid)


def test_a_member_whose_session_object_cannot_even_be_built_leaves_no_registration(env, app, monkeypatch):
    _lead(env)
    _set_roster(monkeypatch)

    def make(sid, **kw):
        raise RuntimeError("建会话对象时就炸了")
    env.make = make
    r = _spawn(app, post="审核", brief="审")
    assert _code(r) == (False, "TEAM_SPAWN_FAILED") and "成员会话没起来" in r["err"]
    assert _board()["members"] == [], "登记撤回：不留一个认得出、却找不着会话的席位（那个岗位从此建不了）"
