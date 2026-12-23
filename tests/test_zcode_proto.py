# -*- coding: utf-8 -*-
"""ZCode app-server 协议客户端（src/harness/zcode_proto.py）的定点测试。

不连网、不起真的 zcode：被驱动的「app-server」是本文件内嵌的一段假服务（python 子进程，
按同一套 NDJSON 线格式应答）。走真管道、真线程——分帧、反向请求在途并发应答、重发去重、
超时、进程退出、收尾杀树，这些只有真进程才测得出来。落盘只在测试隔离的临时目录里。
"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time

import pytest

os.environ.setdefault("FC_TEST_CHILD", "1")     # 起子进程的测试文件：子进程要认得出测试身份

from src.harness import zcode_proto as zp  # noqa: E402

# 假的 app-server：一条主循环按 method 应答。收不到 id 的帧（通知、宿主对反向请求的应答）
# 记进 NOTES，fake/collected 取回。argv[1] 为 ignore_eof 时 stdin 关了也不退出（测强杀）。
_FAKE = r'''
import json, os, queue, subprocess, sys, threading, time
IGNORE_EOF = len(sys.argv) > 1 and sys.argv[1] == "ignore_eof"
q, NOTES = queue.Queue(), []
AFTER_EOF = []                  # stdin 关了之后还要往 stdout 写的帧（fake/reverse_resend_after_eof 登记）
def reader():
    while True:
        b = sys.stdin.buffer.readline()
        if not b:
            q.put(None); return
        try: q.put(json.loads(b.decode("utf-8")))
        except Exception: q.put({"__bad__": True})
threading.Thread(target=reader, daemon=True).start()
def send(obj):
    sys.stdout.buffer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()
def nxt(timeout=None):
    try: return q.get(timeout=timeout)
    except queue.Empty: return None
def answer(rid, result=None, error=None):
    send({"id": rid, "result": result} if error is None else {"id": rid, "error": error})
def collect(seconds, stop=None):
    end, got = time.time() + seconds, []
    while True:
        left = end - time.time()
        if left <= 0: break
        r = nxt(left)
        if r is None: break
        got.append(r)
        if stop and stop(r): break
    return got
def is_answer(rid):
    return lambda g: isinstance(g, dict) and g.get("id") == rid and "method" not in g
while True:
    req = nxt()
    if req is None:
        for obj in AFTER_EOF:
            send(obj)
        break                                   # stdin EOF
    if not isinstance(req, dict) or req.get("__bad__"):
        continue
    if "method" not in req or "id" not in req:     # 宿主的通知、对反向请求的应答
        NOTES.append(req); continue
    m, p = req["method"], req.get("params") or {}
    if m == "fake/echo":
        answer(req["id"], {"req": req})
    elif m == "fake/ctx":
        answer(req["id"], {"cwd": os.getcwd(), "env": {k: os.environ.get(k) for k in p.get("keys", [])}})
    elif m == "fake/error":
        answer(req["id"], error={"code": p.get("code", -32010), "message": p.get("message", "boom"), "data": {"k": 1}})
    elif m == "fake/sleep":
        time.sleep(p.get("sec", 0.5)); answer(req["id"], {"slept": True})
    elif m == "fake/hang":
        pass
    elif m == "fake/die":
        os._exit(p.get("code", 0))
    elif m == "fake/notify":
        for i in range(p.get("n", 3)):
            send({"method": p.get("method", "fake/event"), "params": {"i": i}})
        answer(req["id"], {"n": p.get("n", 3)})
    elif m == "fake/big":
        text = "甲" * p.get("size", 1000) + "\u2028\u2029\"quote\"\n/tab\t" + "乙" * p.get("size", 1000)
        send({"method": "fake/event", "params": {"text": text}})
        answer(req["id"], {"len": len(text)})
    elif m == "fake/garbage":
        sys.stdout.buffer.write(b"this is not json\n\n   \n" + b"x" * 10 + b"\n"); sys.stdout.buffer.flush()
        answer(req["id"], {"ok": True})
    elif m == "fake/stderr":
        for i in range(p.get("n", 3)):
            sys.stderr.buffer.write(("log line %d\n" % i).encode("utf-8"))
        sys.stderr.buffer.flush()
        answer(req["id"], {"n": p.get("n", 3)})
    elif m == "fake/stderr_flood":
        for i in range(p.get("mb", 4)):
            sys.stderr.buffer.write(b"x" * (1024 * 1024)); sys.stderr.buffer.flush()
        answer(req["id"], {"mb": p.get("mb", 4)})
    elif m == "fake/collected":
        answer(req["id"], {"notes": list(NOTES)})
    elif m == "fake/reverse":
        rid = p.get("rid", "server-1")
        send({"id": rid, "method": p["method"], "params": p.get("rparams", {})})
        got = collect(p.get("wait", 5), is_answer(rid))
        answer(req["id"], {"answers": [g for g in got if is_answer(rid)(g)]})
    elif m == "fake/reverse_resend":
        got = []
        for i in range(p.get("times", 3)):
            rid = "server-%d" % (p.get("start", 1) + i)
            send({"id": rid, "method": p["method"],
                  "params": dict(p.get("rparams", {}), requestId=p.get("requestId", "req-1"))})
            got += collect(p.get("gap", 0.15))
        got += collect(p.get("wait", 1.5))
        answer(req["id"], {"answers": [g for g in got if isinstance(g, dict) and "method" not in g]})
    elif m == "fake/reverse_resend_after_eof":
        # 发一条交互类反向请求、等宿主答；登记「stdin 关了之后：同一条换个 id 再发一次，后面跟一条通知」
        rid = p.get("rid", "server-9")
        send({"id": rid, "method": p["method"],
              "params": dict(p.get("rparams", {}), requestId=p.get("requestId", "req-1"))})
        got = collect(p.get("wait", 5), is_answer(rid))
        AFTER_EOF.append({"id": p.get("rid2", "server-10"), "method": p["method"],
                          "params": dict(p.get("rparams", {}), requestId=p.get("requestId", "req-1"))})
        AFTER_EOF.append({"method": "fake/event", "params": {"i": "after-eof"}})
        answer(req["id"], {"answers": [g for g in got if is_answer(rid)(g)]})
    elif m == "fake/spawn_child":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(45)"])
        answer(req["id"], {"child": child.pid})
    else:
        answer(req["id"], error={"code": -32601, "message": "Method not found: " + str(m)})
if IGNORE_EOF:
    time.sleep(120)
'''


def _argv(*flags):
    return [sys.executable, "-u", "-c", _FAKE, *flags]


@pytest.fixture
def clients(tmp_path):
    """造客户端的工厂；每个造出来的客户端在用例结束后一律收尾，不留子进程。"""
    made = []

    def make(flags=(), env=None, **kw):
        cwd = tmp_path / ("wd%d" % len(made))
        cwd.mkdir()
        c = zp.ZcodeClient(_argv(*flags), dict(os.environ if env is None else env), str(cwd), **kw)
        made.append(c)
        return c
    yield make
    for c in made:
        c.close(5.0)


def _until(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def _pid_alive(pid):
    """只读探测：这个进程号上还有没有活着的进程（Windows，按句柄等 0 毫秒）。"""
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k32.OpenProcess(0x00100000, False, int(pid))       # SYNCHRONIZE
    if not h:
        return False
    try:
        return k32.WaitForSingleObject(h, 0) == 0x102      # WAIT_TIMEOUT = 还活着
    finally:
        k32.CloseHandle(h)


def _reverse(c, method, rparams=None, wait=5.0):
    """让假服务发一条 method 的反向请求，返回宿主实际发回去的应答帧列表。"""
    out = c.call("fake/reverse", {"method": method, "rparams": rparams or {}, "wait": wait}, timeout=15)
    return out["answers"]


# ---------------------------------------------------------------- 基本收发

def test_call_roundtrip_and_frame_shape(clients):
    c = clients()
    c.start()
    assert c.alive and c.pid
    out = c.call("fake/echo", {"a": 1, "中": "文"})
    assert out["req"] == {"id": 1, "method": "fake/echo", "params": {"a": 1, "中": "文"}}
    out = c.call("fake/echo")                       # params=None：整帧不带 params 键
    assert out["req"] == {"id": 2, "method": "fake/echo"}
    assert c.returncode is None


def test_notify_frame_has_no_id(clients):
    c = clients()
    c.start()
    c.notify("fake/note", {"x": 1})
    c.notify("fake/note2")
    notes = c.call("fake/collected")["notes"]
    assert notes[:2] == [{"method": "fake/note", "params": {"x": 1}}, {"method": "fake/note2"}]


def test_spawn_gets_argv_env_cwd(clients):
    env = dict(os.environ, ZC_FAKE_PROBE="是的")
    c = clients(env=env)
    c.start()
    out = c.call("fake/ctx", {"keys": ["ZC_FAKE_PROBE", "ZC_NOPE"]})
    assert os.path.normcase(os.path.realpath(out["cwd"])) == \
        os.path.normcase(os.path.realpath(c.cwd))
    assert out["env"] == {"ZC_FAKE_PROBE": "是的", "ZC_NOPE": None}


def test_error_frame_raises_proto_error(clients):
    c = clients()
    c.start()
    with pytest.raises(zp.ZcodeProtoError) as ei:
        c.call("fake/error", {"code": -32010, "message": "A prompt is already running"})
    e = ei.value
    assert (e.code, e.message, e.data, e.method) == \
        (-32010, "A prompt is already running", {"k": 1}, "fake/error")
    assert "fake/error" in str(e) and "[-32010]" in str(e)


def test_server_side_method_not_found(clients):
    c = clients()
    c.start()
    with pytest.raises(zp.ZcodeProtoError) as ei:
        c.call("no/suchMethod")
    assert ei.value.code == -32601 and "Method not found" in ei.value.message


def test_not_json_lines_are_keptaside_and_stream_survives(clients):
    c = clients()
    c.start()
    assert c.call("fake/garbage")["ok"] is True
    _until(lambda: len(c.bad_lines) >= 2)
    assert len(c.bad_lines) == 2                 # 空行、纯空白行不算帧
    assert c.call("fake/echo")["req"]["id"] == 2


# ---------------------------------------------------------------- 通知

def test_events_in_order_without_loss(clients):
    got, done = [], threading.Event()

    def on_event(method, params):
        got.append((method, params))
        if len(got) == 3000:
            done.set()
    c = clients(on_event=on_event)
    c.start()
    for _ in range(30):
        assert c.call("fake/notify", {"n": 100})["n"] == 100
    assert done.wait(20)
    assert got == [("fake/event", {"i": i % 100}) for i in range(3000)]
    assert not c.event_errors


def test_big_line_keeps_unicode_line_separators_intact(clients):
    got = []
    c = clients(on_event=lambda m, p: got.append(p["text"]))
    c.start()
    size = 300_000
    want = "甲" * size + "\u2028\u2029\"quote\"\n/tab\t" + "乙" * size
    assert c.call("fake/big", {"size": size})["len"] == len(want)
    assert _until(lambda: len(got) == 1) and got[0] == want


def test_on_event_may_call_back_into_client(clients):
    res = {}

    def on_event(method, params):
        if params.get("i") == 0:
            res["echo"] = c.call("fake/echo", {"from": "event"}, timeout=15)   # 派发线程里再发请求
            c.notify("fake/note_from_event")
    c = clients(on_event=on_event)
    c.start()
    c.call("fake/notify", {"n": 1})
    assert c.wait_flushed(10)
    assert res["echo"]["req"]["params"] == {"from": "event"}
    assert c.call("fake/collected")["notes"][0] == {"method": "fake/note_from_event"}
    assert not c.event_errors


def test_on_event_exception_does_not_stop_dispatch(clients):
    got = []

    def on_event(method, params):
        got.append(params["i"])
        if params["i"] == 1:
            raise ValueError("boom")
    c = clients(on_event=on_event)
    c.start()
    c.call("fake/notify", {"n": 3})
    assert c.wait_flushed(10)
    assert got == [0, 1, 2]
    assert len(c.event_errors) == 1 and "boom" in c.event_errors[0]
    assert c.call("fake/echo")["req"]["id"] == 2


def test_close_flushes_queued_events(clients):
    got = []

    def on_event(method, params):
        time.sleep(0.002)                         # 派发得比收慢，收尾时队列里一定还压着
        got.append(params["i"])
    c = clients(on_event=on_event)
    c.start()
    c.call("fake/notify", {"n": 400})
    c.close(10.0)
    assert c.returncode == 0
    assert got == list(range(400))


def test_a_request_resent_after_close_does_not_break_the_reader(clients):
    """已经答过的交互，CLI 在客户端关了之后又换个 id 重发了一次：补发不出去也不许打断读线程
    ——排在它后面的通知照样派发完（close 说好的「把还排着的通知派发完」）。"""
    seen = []
    c = clients(on_event=lambda m, p: seen.append((m, p.get("i"))))
    c.start()
    out = c.call("fake/reverse_resend_after_eof", {
        "method": "interaction/requestPermission",
        "rparams": {"requestId": "req-eof", "toolName": "Bash"}}, timeout=20)
    (first,) = out["answers"]
    assert first["id"] == "server-9" and first["result"] == {"decision": "allow"}   # 首发已经答过
    c.close(10.0)                                   # 关 stdin：假服务随即重发一条、再推一条通知
    assert c.returncode == 0
    assert ("fake/event", "after-eof") in seen      # 重发帧后面的通知没丢
    assert not c.event_errors and not c.bad_lines


# ---------------------------------------------------------------- 反向请求

def test_reverse_request_answered_while_call_pending(clients):
    """反向请求藏在一次没返回的 call 里：读线程必须就地把它答掉，否则这次 call 死等。"""
    c = clients()
    c.start()
    (ans,) = _reverse(c, "session/requestRuntimePreferences")
    assert ans == {"id": "server-1", "result": zp.RUNTIME_PREFS}
    assert ans["result"]["askUserQuestionAutoResolutionEnabled"] is False
    assert ans["result"]["nativeSearchEnhancementsEnabled"] is True


def test_runtime_prefs_are_the_agreed_shape_and_copied_per_call():
    assert zp.RUNTIME_PREFS == {
        "askUserQuestionAutoResolutionEnabled": False,
        "nativeSearchEnhancementsEnabled": True,
        "memoryEnabled": False,
        "toolSearchMode": "off",
        "totalTokensReminderEnabled": False,
        "agentAlwaysBackgroundEnabled": True,
        "modelContextBudgetStrategy": "preflight-v1",
    }
    prefs = zp.default_handlers()["session/requestRuntimePreferences"]
    prefs({})[1]["memoryEnabled"] = True          # 改到的是副本
    assert prefs({})[1]["memoryEnabled"] is False
    over = zp.default_handlers(runtime_prefs={"toolSearchMode": "on"})
    assert over["session/requestRuntimePreferences"]({})[1]["toolSearchMode"] == "on"
    assert over["session/requestRuntimePreferences"]({})[1]["memoryEnabled"] is False


@pytest.mark.parametrize("method,rparams,kind,body", [
    ("session/requestRuntimePreferences", {"scope": "runtime-materialization"}, "result", zp.RUNTIME_PREFS),
    ("session/readReplyLanguage", {}, "error", -32601),
    ("interaction/requestPermission", {"toolName": "Write", "requestId": "perm-1"}, "result",
     {"decision": "allow"}),
    ("interaction/requestCredentialCipher", {"requestId": "c-1"}, "error", -32601),
    ("interaction/requestProviderRuntimeHeaders", {}, "error", -32601),
    ("interaction/requestOfficialMcpAuthHeaders", {}, "error", -32601),
    ("interaction/browserList", {}, "error", -32601),
    ("subagents/readRuntimeConfig", {}, "error", -32601),
    ("no/suchMethod", {}, "error", -32601),
])
def test_default_reverse_answers(clients, method, rparams, kind, body):
    c = clients()
    c.start()
    (ans,) = _reverse(c, method, rparams)
    assert ans["id"] == "server-1"
    if kind == "result":
        assert "error" not in ans and ans["result"] == body
    else:
        assert "result" not in ans
        assert ans["error"]["code"] == body and isinstance(ans["error"]["message"], str)


def test_user_input_declined_without_callback(clients):
    """没接提问回调：必须按「明确拒答」的形状应答——不应答的话回合永久挂住。"""
    c = clients()
    c.start()
    (ans,) = _reverse(c, "interaction/requestUserInput",
                      {"requestId": "u-1", "toolName": "AskUserQuestion", "questions": []})
    assert ans["id"] == "server-1"
    assert ans["result"]["action"] == "decline"
    assert set(ans["result"]) <= {"action", "reason", "content"}       # strict schema 只认这三个键


def test_user_input_callback_gets_params_and_rid(clients):
    seen = []

    def on_user_input(params, rid):
        seen.append((params, rid))
        return ("result", {"action": "accept", "content": {"answers": {"Q?": "A"}}})
    c = clients(on_user_input=on_user_input)
    c.start()
    (ans,) = _reverse(c, "interaction/requestUserInput", {"requestId": "u-2", "toolName": "AskUserQuestion"})
    assert seen == [({"requestId": "u-2", "toolName": "AskUserQuestion"}, "server-1")]
    assert ans["result"] == {"action": "accept", "content": {"answers": {"Q?": "A"}}}


def test_user_input_callback_plain_dict_and_error_tuple(clients):
    answers = [{"action": "cancel"}, ("error", -32602, "nope")]
    c = clients(on_user_input=lambda params: answers.pop(0))
    c.start()
    (a,) = _reverse(c, "interaction/requestUserInput", {"requestId": "u-3"})
    assert a["result"] == {"action": "cancel"}
    (b,) = _reverse(c, "interaction/requestUserInput", {"requestId": "u-4"})
    assert b == {"id": "server-1", "error": {"code": -32602, "message": "nope"}}


def test_user_input_deferred_then_replied_and_resent_gets_same_answer(clients):
    seen = {}

    def on_user_input(params, rid):
        seen["rid"] = rid
        return None                                # 这次先不答，稍后 reply()
    c = clients(on_user_input=on_user_input)
    c.start()
    assert _reverse(c, "interaction/requestUserInput", {"requestId": "u-5"}, wait=1.0) == []
    c.reply(seen["rid"], result={"action": "cancel"})
    # CLI 在收到应答前又换 id 重发了一次：同一份应答要补发给新 id
    out = c.call("fake/reverse_resend", {"method": "interaction/requestUserInput", "requestId": "u-5",
                                         "times": 1, "start": 2, "wait": 1.5}, timeout=15)
    assert out["answers"] == [{"id": "server-2", "result": {"action": "cancel"}}]


def test_resent_interaction_runs_handler_once_and_answers_latest_id(clients):
    calls = []

    def handler(params, rid):
        calls.append(rid)
        time.sleep(0.6)                             # 比重发间隔久：处理期间重发会到
        return ("result", {"decision": "deny", "reason": "probe"})
    c = clients(handlers={"interaction/requestPermission": handler})
    c.start()
    out = c.call("fake/reverse_resend", {"method": "interaction/requestPermission", "requestId": "perm-9",
                                         "times": 3, "gap": 0.15, "wait": 2.0}, timeout=20)
    assert calls == ["server-1"]                    # 同一 requestId 只起一个处理器
    assert out["answers"] == [{"id": "server-3", "result": {"decision": "deny", "reason": "probe"}}]


def test_custom_handler_overrides_default(clients):
    c = clients(handlers={"session/readReplyLanguage": lambda p: ("result", {"language": None})})
    c.start()
    assert _reverse(c, "session/readReplyLanguage") == \
        [{"id": "server-1", "result": {"language": None}}]


def test_handler_none_means_do_not_answer(clients):
    c = clients(handlers={"session/requestRuntimePreferences": None})
    c.start()
    assert _reverse(c, "session/requestRuntimePreferences", wait=1.0) == []


def test_handler_exception_is_answered_with_internal_error(clients):
    def boom(params):
        raise RuntimeError("x")
    c = clients(handlers={"session/readReplyLanguage": boom})
    c.start()
    (ans,) = _reverse(c, "session/readReplyLanguage")
    assert ans["error"]["code"] == zp.HOST_HANDLER_FAILED and "RuntimeError" in ans["error"]["message"]


def test_reply_error_shapes(clients):
    c = clients()
    c.start()
    c.reply("server-1", error=(-32601, "nope"))
    c.reply("server-2", error=-32602)
    c.reply("server-3", error={"code": -32603, "message": "m", "data": {"a": 1}})
    c.reply("server-4")
    c.reply("server-5", result={"ok": True})
    assert c.call("fake/collected")["notes"] == [
        {"id": "server-1", "error": {"code": -32601, "message": "nope"}},
        {"id": "server-2", "error": {"code": -32602, "message": "Host error"}},
        {"id": "server-3", "error": {"code": -32603, "message": "m", "data": {"a": 1}}},
        {"id": "server-4", "result": None},
        {"id": "server-5", "result": {"ok": True}},
    ]


# ---------------------------------------------------------------- 超时 / 退出 / 收尾

def test_call_timeout_then_client_still_usable(clients):
    c = clients()
    c.start()
    t0 = time.monotonic()
    with pytest.raises(zp.ZcodeProtoError) as ei:
        c.call("fake/sleep", {"sec": 0.6}, timeout=0.2)     # 响应会来，只是晚了
    assert (ei.value.code, ei.value.method) == ("timeout", "fake/sleep")
    assert time.monotonic() - t0 < 5
    assert c.call("fake/echo")["req"]["id"] == 2     # 在途表里清掉了，后面照常
    assert _until(lambda: len(c.late_responses) == 1)
    assert c.late_responses[0]["id"] == 1            # 迟到的响应留着备查，不乱配给别的请求


def test_process_death_fails_pending_call_at_once(clients):
    c = clients()
    c.start()
    t0 = time.monotonic()
    with pytest.raises(zp.ZcodeProtoError) as ei:
        c.call("fake/die", {"code": 7}, timeout=30)
    assert ei.value.code == "closed"
    assert time.monotonic() - t0 < 10
    assert _until(lambda: not c.alive)            # 输出流先关、进程对象晚一点才 signaled
    with pytest.raises(zp.ZcodeProtoError) as ei2:
        c.call("fake/echo")
    assert ei2.value.code in ("closed", "write")


def test_close_exit_code_zero_and_idempotent(clients):
    c = clients()
    c.start()
    c.call("fake/echo")
    c.close(5.0)
    assert c.returncode == 0 and not c.alive
    c.close(1.0)
    assert c.returncode == 0
    with pytest.raises(zp.ZcodeProtoError):
        c.notify("fake/note")                        # 关了之后不能再发


def test_close_kills_process_that_ignores_eof(clients):
    c = clients(flags=("ignore_eof",))
    c.start()
    c.call("fake/echo")
    t0 = time.monotonic()
    c.close(1.5)
    assert not c.alive and c.returncode not in (None, 0)
    assert time.monotonic() - t0 < 20


@pytest.mark.skipif(os.name != "nt", reason="按进程树杀只在 Windows 上有单独的路径")
def test_close_kills_the_whole_tree(clients):
    """CLI 会拉起 MCP / 插件子进程：只杀父进程的话它们成孤儿。孙进程最多活 45 秒自退，
    这条万一红了也不留长期残留。"""
    c = clients(flags=("ignore_eof",))
    c.start()
    child = c.call("fake/spawn_child")["child"]
    assert _pid_alive(child)
    c.close(1.5)
    assert not c.alive
    assert _until(lambda: not _pid_alive(child), 10), "子进程的子进程成了孤儿"


def test_stderr_is_drained_tailed_and_forwarded(clients):
    lines = []
    c = clients(on_stderr=lines.append)
    c.start()
    assert c.call("fake/stderr", {"n": 5})["n"] == 5
    assert _until(lambda: len(lines) == 5)
    assert list(c.stderr_tail)[-5:] == ["log line %d" % i for i in range(5)]


def test_stderr_flood_does_not_deadlock(clients):
    """stderr 没人读的话管道写满就把子进程憋死：灌 8MB 之后它的应答必须照常回来。"""
    c = clients()
    c.start()
    assert c.call("fake/stderr_flood", {"mb": 8})["mb"] == 8
    assert c.call("fake/echo")["req"]["id"] == 2


def test_not_started(tmp_path):
    c = zp.ZcodeClient(_argv(), dict(os.environ), str(tmp_path))
    assert not c.alive and c.pid is None and c.returncode is None and c.proc is None
    with pytest.raises(zp.ZcodeProtoError) as ei:
        c.call("fake/echo")
    assert ei.value.code == "not_started"
    with pytest.raises(zp.ZcodeProtoError):
        c.notify("x")
    c.close()                                       # 没起过：空操作
    c.close()


def test_proc_is_the_live_popen_object(clients):
    """会话层要拿它当自己的进程（别的进程靠父进程链认会话）：是 Popen 本体、只读、退出后还在。"""
    import subprocess
    c = clients()
    c.start()
    assert isinstance(c.proc, subprocess.Popen) and c.proc.pid == c.pid and c.proc.poll() is None
    with pytest.raises(AttributeError):
        c.proc = None                               # property 没有 setter
    c.close(5.0)
    assert c.proc is not None and c.proc.returncode == c.returncode == 0 and not c.alive


def test_spawn_failure_and_double_start(tmp_path):
    c = zp.ZcodeClient([str(tmp_path / "nope.exe")], dict(os.environ), str(tmp_path))
    with pytest.raises(zp.ZcodeProtoError) as ei:
        c.start()
    assert ei.value.code == "spawn" and not c.alive
    c.close()
    c2 = zp.ZcodeClient(_argv(), dict(os.environ), str(tmp_path))
    c2.start()
    try:
        with pytest.raises(zp.ZcodeProtoError) as ei2:
            c2.start()
        assert ei2.value.code == "started"
    finally:
        c2.close(5.0)


def test_bad_cwd_is_a_spawn_error(tmp_path):
    c = zp.ZcodeClient(_argv(), dict(os.environ), str(tmp_path / "no-such-dir"))
    with pytest.raises(zp.ZcodeProtoError) as ei:
        c.start()
    assert ei.value.code == "spawn"


def test_concurrent_calls_do_not_cross(clients):
    c = clients()
    c.start()
    errs = []

    def worker(k):
        for i in range(15):
            try:
                out = c.call("fake/echo", {"k": k, "i": i}, timeout=30)
                if out["req"]["params"] != {"k": k, "i": i}:
                    errs.append((k, i, out))
            except Exception as e:                  # noqa: BLE001
                errs.append((k, i, repr(e)))
    ts = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert errs == []
    assert not c.late_responses
    ids = {c.call("fake/echo")["req"]["id"]}
    assert ids == {8 * 15 + 1}                      # 120 条请求 id 各不相同


def test_close_from_inside_on_event(clients):
    """派发线程自己调 close 不能死锁（等队列排空的那个等待会等自己）。"""
    got, box = [], {}

    def on_event(method, params):
        got.append(params["i"])
        if params["i"] == 1:
            box["c"].close(5.0)
    c = box["c"] = clients(on_event=on_event)
    c.start()
    c.call("fake/notify", {"n": 3})
    assert _until(lambda: not c.alive and len(got) == 3)
    assert got == [0, 1, 2] and c.returncode == 0
