# -*- coding: utf-8 -*-
"""后台登记表契约（后台子代理 / 后台命令的登记、摘除、巡检）。

直测 HarnessSession 的 _bg_tasks/_bg_shells 两张登记表：登记/注销/kill 清表/
monitor 常驻。后台子代理在飞不再 hold 大回合——主回合的终态照常收口，登记表
只服务 bg_busy（闲置回收、热更续命这些路认「后台还有活在跑」）与前端胶囊。
CONFIG_FILE 由夹具逐用例钉进本模块自己的临时目录（见 _own_config_file）。
起真会话的用例走 wired 夹具：start() 走真的，基座那头是替身
（tests/helpers/fake_zcode.py，写法同 test_zcode_translate.py）。"""
import contextlib
import json
import os
import sys
import tempfile
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import src.app_state as _st   # noqa: E402
from src.harness.session import HarnessSession   # noqa: E402

WSID = "c3d4e5f60718293a4b5c6d7e8f90a1b2"

_U = {"inputTokens": 120, "outputTokens": 2, "cacheReadTokens": 100, "cacheWriteTokens": 0}


def _own_cfg_file():
    """在本模块自己的临时目录里造一个空 config.json，返回路径。"""
    d = tempfile.mkdtemp(prefix="bg_hold_test_")
    cfg = os.path.join(d, "config.json")
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump({}, f)
    return cfg


@pytest.fixture(autouse=True)
def _own_config_file(monkeypatch):
    """CONFIG_FILE 每条用例期间钉进本模块自己的临时目录，用例结束由
    monkeypatch 还原。改写不得放在模块导入期：那是进程级的一改不还，
    同一 pytest 进程收集到的其他测试文件（拿 st.CONFIG_FILE 当基准做
    沙箱自证的）跟着被改走——单跑绿、同批必红。"""
    monkeypatch.setattr(_st, "CONFIG_FILE", _own_cfg_file())


def _mk_session():
    s = HarnessSession.__new__(HarnessSession)
    s.sid = "t"
    s.emit = lambda o: None
    s._bg_tasks = {}
    s._bg_mon_started = False
    s.last_active = int(time.time() * 1000)
    return s


@pytest.fixture
def wired(tmp_path, monkeypatch, capability_table, fake_zcode):
    """会话的 start() 走真的，基座那头是替身（tests/helpers/fake_zcode.py）。"""
    from src.harness import claude_default as cd
    from src.harness import session as sm
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    # 会话启动会给基座拼文档环境：离线资源的落点指进沙箱，不碰用户真实的工具目录
    from src.doc import doc_tools as dt
    monkeypatch.setattr(dt, "runtime_root", lambda: str(tmp_path / "offline_runtime"))
    made = fake_zcode.install(monkeypatch, home, default_model="glm-5.3-flash")
    made.sessions = []

    def _session(**kw):
        kw.setdefault("model", "glm-5.3-flash")
        s = sm.HarnessSession(WSID, cwd=str(work), **kw)
        made.sessions.append(s)
        return s

    made.session = _session
    yield made
    from src.harness.meta import _meta, _meta_lock
    for s in made.sessions:
        if s.alive:
            sm.HarnessSession.kill_proc(s)            # 假客户端的看守线程随它停
    with _meta_lock:
        _meta.pop(WSID, None)


class _Seq(object):
    """按实跑记录的形态造一条 app-server 的事件流（精简版：本文件用到的几类帧）。
    没有 start / finish 这类边界帧，末尾没有进程级 result 行。"""

    def __init__(self, sid="sess_app_min", t0=1797956227576):
        self.sid, self.seq, self.t0, self.n = sid, 0, t0, 0
        self.rows = []

    def ev(self, typ, payload, turn=None, **extra):
        self.n += 1
        o = {"eventId": "ev-%s-%d" % (self.sid, self.n), "sessionId": self.sid,
             "seq": self.n, "timestamp": self.t0 + self.n * 10, "type": typ,
             "payload": payload}
        if turn:
            o["turnId"] = turn
        o.update(extra)
        self.rows.append(o)
        return o

    def turn(self, turn, text, **extra):
        p = {"turnNumber": 0, "input": text, "messageId": "msg_u_" + turn,
             "foregroundExecutionId": "runtime_command_1",
             "executionStartedAt": float(self.t0 + self.n * 10)}
        p.update(extra)
        return self.ev("turn.started", p, turn)

    def request(self, turn, model=("zhipu", "glm-5.3-flash"), iteration=0, source="main_turn"):
        pid, mid = model
        return self.ev("session.updated", {"baseURL": "https://example.invalid/anthropic",
                                           "maxAttempts": 11, "providerId": pid, "modelId": mid,
                                           "querySource": source, "iteration": iteration}, turn)

    def complete(self, turn, content, msg_usage, window=1048576, **extra):
        p = {"content": content, "contextWindow": window, "querySource": "main_turn",
             "stopReason": "stop", "usage": msg_usage, "toolCallCount": 0}
        p.update(extra)
        return self.ev("session.updated", p, turn)


def _evs(s):
    return s.log.store.snapshot()


def _kinds(s):
    return [e.get("kind") for e in _evs(s)]


def test_kill_clears_the_bg_tables():
    """进程被杀：两张登记表清空（后台子代理同进程必死，登记不清 bg_busy
    就谎报在跑），摘要缓存一并清。"""
    s = _mk_session()
    s._bg_tasks = {"t1": {"t0": time.time(), "desc": "", "aid": "a1", "task_id": ""}}
    s._bg_shells = {"bs1": {"t0": 1700000000000, "desc": "盯网络", "cmd": "ping"}}
    s._bg_tool_desc = {"bs1": {"desc": "盯网络", "cmd": "ping"}}
    s.bg_in_flight_clear()
    assert s._bg_tasks == {} and s._bg_shells == {} and s._bg_tool_desc == {}
    print("kill clears bg tables PASS")


class _StopLoop(Exception):
    pass


@contextlib.contextmanager
def _no_real_threads(monkeypatch, started):
    """把 threading.Thread 换成只记不建的替身：巡检线程常驻不退，真起的话会在 pytest 进程里
    留一条空转的 daemon 线程。started 收下每一条被要求建的线程的循环体。"""
    from src.harness import session as sm

    class _FakeThread(object):
        def __init__(self, target=None, daemon=False):
            started.append(target)

        def start(self):
            pass
    with monkeypatch.context() as mp:
        mp.setattr(sm.threading, "Thread", _FakeThread)
        yield mp, sm


def test_monitor_thread_persistent(monkeypatch):
    """巡检线程常驻——_bg_mon_started 置位后二次 ensure 不新建线程。循环体里每一跳都跑巡检，跳与跳
    之间不自退；已删会话（_closed）才退。巡检那一跳直接跑：两张登记表里超过一天的条目摘掉，
    没超的不动。"""
    started = []
    s = _mk_session()
    ticks, sleeps = [], []
    s._bg_monitor_tick = lambda: ticks.append(1)

    def _sleep(_secs):
        sleeps.append(1)
        if len(sleeps) >= 2:
            raise _StopLoop()
    with _no_real_threads(monkeypatch, started) as (mp, sm):
        mp.setattr(sm.time, "sleep", _sleep)
        s._bg_monitor_ensure()
        s._bg_monitor_ensure()
        assert len(started) == 1, "闩锁置位后二次 ensure 不新建线程"
        with pytest.raises(_StopLoop):
            started[0]()               # 手动跑循环体：第一跳的巡检跑完、走到第二次睡眠才被拦下——中间不自退
        assert ticks == [1] and len(sleeps) == 2, "跑完一跳才回到睡眠：没退、也没空转"
        s._closed = True
        sleeps.clear()
        started[0]()                   # 已删会话：睡完那一跳就退，不再巡检
        assert ticks == [1] and len(sleeps) == 1
    now = time.time()
    s._bg_tasks = {"old": {"t0": now - 25 * 3600, "desc": "x"}, "new": {"t0": now - 60, "desc": "y"}}
    s._bg_shells = {"sh_old": {"t0": int((now - 25 * 3600) * 1000), "desc": "d", "cmd": "c"},
                    "sh_new": {"t0": int((now - 60) * 1000), "desc": "d", "cmd": "c"}}
    got = []
    s.emit = got.append
    HarnessSession._bg_monitor_tick(s)
    assert list(s._bg_tasks) == ["new"], "超过一天的后台子代理登记摘掉，没超的不动"
    assert list(s._bg_shells) == ["sh_new"], "后台命令同理"
    assert [e["kind"] for e in got] == ["bg_shell_done"] and got[0]["tid"] == "sh_old", got
    print("monitor persistent PASS")


def test_bg_shell_not_registered():
    """直调 _emit_task_mirror：后台 shell（subagent_type 空）不进子代理登记表；
    真子代理登记。"""
    s = _mk_session()
    s.emit = lambda o: None
    s._bg_monitor_ensure = lambda: None   # 桩掉线程拉起
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "t9",
                         "subagent_type": "", "is_backgrounded": True,
                         "description": "sleep"})
    assert s._bg_tasks == {}, "后台 shell 不进子代理登记表"
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "t10",
                         "subagent_type": "designer", "is_backgrounded": True,
                         "description": "设计"})
    assert "t10" in s._bg_tasks, "真子代理应登记"
    # 注销：notification 到达即出表
    s._emit_task_mirror({"subtype": "task_notification", "tool_use_id": "t10"})
    assert "t10" not in s._bg_tasks
    print("bg shell excluded PASS")


def test_bg_shell_registered_for_ui():
    """后台 Bash 要**另外**登记一份给前端胶囊看——subagent_type 空 +
    is_backgrounded = 后台命令，进 _bg_shells 并发 bg_shell_started/done；
    真子代理不进 _bg_shells。命门：这东西只喂 UI，**不得**混进
    _bg_tasks 的子代理登记（上面那条已钉）。"""
    s = _mk_session()
    s._bg_shells = {}
    s._bg_tool_desc = {}
    events = []
    s.emit = lambda o: events.append(o)
    s._bg_monitor_ensure = lambda: None
    # tool_use 先到（真源：description/command 在这里，task_started 帧没有）
    s._tool_track({"message": {"content": [
        {"type": "tool_use", "id": "bs1", "name": "Bash",
         "input": {"command": "ping 1.2.3.4", "description": "盯网络",
                   "run_in_background": True}}]}})
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "bs1",
                         "subagent_type": "", "is_backgrounded": True})
    assert "bs1" in s._bg_shells, "后台命令应登记给 UI"
    assert s._bg_shells["bs1"]["desc"] == "盯网络", "描述应从 tool_use 补"
    assert s._bg_shells["bs1"]["cmd"] == "ping 1.2.3.4"
    assert s._bg_shells["bs1"]["t0"] > 0
    assert s._bg_tasks == {}, "登记 UI 不得顺带动子代理登记表"
    starts = [e for e in events if e.get("kind") == "bg_shell_started"]
    assert len(starts) == 1 and starts[0]["tid"] == "bs1"
    assert starts[0]["desc"] == "盯网络"
    # 结束通知：出表 + 发 bg_shell_done，动作为止、不进子代理收口
    before = len(events)
    s._emit_task_mirror({"subtype": "task_notification", "tool_use_id": "bs1",
                         "status": "completed", "summary": "done"})
    assert "bs1" not in s._bg_shells
    dones = [e for e in events[before:] if e.get("kind") == "bg_shell_done"]
    assert len(dones) == 1 and dones[0]["ok"] is True
    assert dones[0]["dur_ms"] >= 0
    # 真子代理（subagent_type 非空）不得进 _bg_shells
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "ag1",
                         "subagent_type": "designer", "is_backgrounded": True,
                         "description": "设计"})
    assert "ag1" not in s._bg_shells, "子代理不该混进后台命令清单"
    assert "ag1" in s._bg_tasks, "子代理登记照旧"
    print("bg shell registry PASS")


def test_a_background_bash_carries_the_base_work_id_so_it_can_be_stopped(wired):
    """后台命令的登记带基座给的号：停止键画不画、停不停得了都看它。现行基座下后台命令只经翻译器的
    bg_shell_started 登记（session.updated 载荷的 taskId 就是 cancelBackgroundWork 要的 workId）；
    _emit_task_mirror 处理的是旧 CLI 行协议的帧，这条路走不到它。"""
    s = wired.session()
    s.start()
    seq = _Seq(sid=s.session_id)
    s._zc.push(seq.ev("session.updated", {"taskKind": "bash", "taskId": "work_abc", "toolCallId": "bs2",
                                          "status": "running", "command": "sleep 600",
                                          "description": "长跑"}, "t1"))
    assert s._bg_shells["bs2"]["task_id"] == "work_abc", "号没带上"
    # 停止凭据清单里有它：前端照这份清单画停止键
    assert "bs2" in s.stop_handles()["bash"], "停止凭据清单里没有这条后台命令"
    # 对照：真子代理不走这条（它的清单在 subagent 那格）
    assert s.stop_handles()["subagent"] == []
    # 停它的命令带的就是这个号
    s._zc.script["v4/command"] = {"commandId": "x", "status": "accepted"}
    s._zc.calls.clear()
    assert s.stop_work("bash", "bs2") == (True, None, None)
    cmd = [p for m, p in s._zc.calls if m == "v4/command"]
    assert [(c.get("type"), c.get("payload")) for c in cmd] == [("cancelBackgroundWork", {"workId": "work_abc"})]


def test_a_background_bash_without_a_work_id_is_reported_unstoppable(wired):
    """对照：基座给了号位、号是空的——登记在、如实说停不了，不发停止命令（号是凭据，不能编）。
    （载荷连 taskId 这个键都没有的话，翻译器不把它当后台任务，压根不登记。）"""
    s = wired.session()
    s.start()
    seq = _Seq(sid=s.session_id)
    s._zc.push(seq.ev("session.updated", {"taskKind": "bash", "taskId": "", "toolCallId": "bs3",
                                          "status": "running", "command": "sleep 1"}, "t1"))
    assert s._bg_shells["bs3"]["task_id"] == ""
    assert s.stop_handles()["bash"] == []
    s._zc.calls.clear()
    assert s.stop_work("bash", "bs3") == (False, "基座没给这条后台命令的号，停不了", None)
    assert not [m for m, _p in s._zc.calls if m == "v4/command"]

def test_bg_shells_cleared_when_process_dies():
    """_bg_shells 必须随进程死亡/kill 清空。

    它的唯一正常出表点是 task_notification，而中断、切模型重启、闲置回收、
    CLI 崩溃这四条路径**都等不到**通知（进程已死）。不清就会永久显示
    「N 个后台命令 · 已运行 1h」并把「就绪」压住，与需求本意相反。
    bg_in_flight_clear 是 kill_proc 与 reader 自然死亡共用的清理点。"""
    s = _mk_session()
    s._bg_shells = {"bs1": {"t0": 1700000000000, "desc": "盯网络",
                            "cmd": "ping 1.2.3.4"}}
    s._bg_tool_desc = {"bs1": {"desc": "盯网络", "cmd": "ping 1.2.3.4"}}
    s.bg_in_flight_clear()
    assert s._bg_shells == {}, "进程死了后台命令还挂着 = 谎报在跑"
    assert s._bg_tool_desc == {}, "摘要缓存也应一并清（防跨进程残留）"
    assert s._bg_tasks == {}, "子代理登记一并清"
    print("bg shells cleared on death PASS")


def test_bg_shell_desc_backfilled_when_tool_use_arrives_late():
    """task_started 先到、tool_use 后到时，描述必须能补上。原实现只在
    task_started 那一刻取一次 desc，倒序到达就永远空着（用户看到
    「后台命令 #bs1」而不是真实描述）。"""
    s = _mk_session()
    s._bg_shells = {}
    s._bg_tool_desc = {}
    s.emit = lambda o: None
    s._bg_monitor_ensure = lambda: None
    # 倒序：先 task_started（此时没有 tool_use 信息可选）
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "bs9",
                         "subagent_type": "", "is_backgrounded": True})
    assert s._bg_shells["bs9"]["desc"] == ""
    # tool_use 迟到 —— 应回填
    s._tool_track({"message": {"content": [
        {"type": "tool_use", "id": "bs9", "name": "Bash",
         "input": {"command": "rsync -a x y", "description": "同步目录",
                   "run_in_background": True}}]}})
    assert s._bg_shells["bs9"]["desc"] == "同步目录", "迟到描述没回填"
    assert s._bg_shells["bs9"]["cmd"] == "rsync -a x y"
    print("bg shell desc backfill PASS")


def test_bg_chain_cleared_by_aid_notification():
    """续派链同 aid 多条登记，无 tid 停止通知必须全清。

    原实现按 aid 扫描命中第一条就 break → 留下的登记项让
    bg_busy 永真——闲置回收、热更续命全被挡。"""
    s = _mk_session()
    s.emit = lambda o: None
    s._bg_monitor_ensure = lambda: None
    s._rm_aid = lambda tid: ""      # 反查落空（冷启动窗口）
    for tid in ("tuE1", "tuE2"):
        s._emit_task_mirror({"subtype": "task_started", "tool_use_id": tid,
                             "subagent_type": "designer",
                             "is_backgrounded": True, "task_id": "aE",
                             "description": "续派链"})
    assert "tuE1" in s._bg_tasks and "tuE2" in s._bg_tasks
    # 无 tool_use_id 的停止通知，只带 task_id=aE
    s._emit_task_mirror({"subtype": "task_notification",
                         "tool_use_id": "", "task_id": "aE",
                         "status": "stopped"})
    assert s._bg_tasks == {}, \
        "续派链残留 %r → bg_busy 永真（回收/续命全被挡）" % (s._bg_tasks,)
    assert not s._bg_tasks
    print("bg chain cleared PASS")


def test_bg_shell_notification_does_not_emit_subagent_result():
    """后台 Bash 的通知不得当子代理收口。

    真实转写 133 条通知**全部带 <task-id>**，原「有 task_id 就算子代理」
    判据恒真 → Bash 工具行被改写成「✅ Background command … completed」，
    真实输出被覆盖。
    """
    s = _mk_session()
    got = []
    s.emit = lambda o: got.append(o)
    s._bg_monitor_ensure = lambda: None
    s._rm_aid = lambda tid: ""
    # 后台 Bash：无 subagent_type、tid 不在 _sub_tids
    s._emit_task_mirror({"subtype": "task_notification",
                         "tool_use_id": "call_bash", "task_id": "b70rl2xmr",
                         "status": "completed",
                         "summary": 'Background command "下载" completed'})
    assert not [x for x in got if x.get("kind") == "subagent_result"], \
        "后台 Bash 通知被当成子代理结果发出（会误标 Bash 工具行）"
    print("bg shell filtered PASS")


def test_registering_a_bg_shell_starts_the_watchdog_thread(monkeypatch):
    """谁往登记表里写谁拉起巡检线程：note_bg_started 之后 _bg_mon_started
    必须置位——超时兜底对两张登记表都要在（不然登记泄漏没人扫）。"""
    started = []
    s = _mk_session()
    assert s._bg_mon_started is False
    with _no_real_threads(monkeypatch, started):
        s.note_bg_started("t1", "desc", "cmd", 0)
    assert s._bg_mon_started is True and len(started) == 1, "登记后台命令没拉起巡检线程"
    assert "t1" in s._bg_shells, "登记本身要落表"
    print("bg watchdog started PASS")


def test_a_background_subagent_does_not_hold_the_turn(wired):
    """后台子代理在飞不锁大回合：主回合的终态到了照常收口（turn_complete、
    busy 落假、_turn_id 清空），用户随后能发新消息开新回合；登记表留着
    （bg_busy 认「后台还有活在跑」）。"""
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("派个子代理去查")
    seq = _Seq(sid=s.session_id)
    child = s.session_id + "::agent-1"
    c.push(seq.turn("t1", "派个子代理去查"), seq.request("t1"),
           seq.ev("session.updated", {"agentId": "agent-1", "childSessionId": child,
                                      "parentToolCallId": "call_sub", "agentType": "Explore",
                                      "description": "查资料", "background": True}, "t1"),
           seq.complete("t1", "已派出", _U),
           seq.ev("turn.completed", {"resultType": "success", "response": "已派出",
                                     "duration": 5, "usage": _U}, "t1"))
    assert "turn_complete" in _kinds(s) and "turn_hold" not in _kinds(s)
    assert s.busy is False and s._turn_id is None
    assert s._bg_tasks and s.bg_busy() is True
    # 大回合收口了：用户能开新回合
    assert s.send_message("再问一句")[0] is True


if __name__ == "__main__":
    # 直跑不走 pytest 夹具：CONFIG_FILE 自己钉、跑完还原（与 _own_config_file 同一隔离）。
    # wired 用例要夹具（tmp_path/monkeypatch），只能 pytest 跑
    _real_cfg = _st.CONFIG_FILE
    _st.CONFIG_FILE = _own_cfg_file()
    try:
        for f in (test_kill_clears_the_bg_tables,
                  test_monitor_thread_persistent,
                  test_bg_shell_not_registered,
                  test_bg_shell_registered_for_ui,
                  test_bg_shells_cleared_when_process_dies,
                  test_bg_shell_desc_backfilled_when_tool_use_arrives_late,
                  test_bg_chain_cleared_by_aid_notification,
                  test_bg_shell_notification_does_not_emit_subagent_result,
                  test_registering_a_bg_shell_starts_the_watchdog_thread):
            f()
            print(f.__name__, "PASS")
    finally:
        _st.CONFIG_FILE = _real_cfg
