# -*- coding: utf-8 -*-
"""建连接口不等建连：立即回「连接中」，结果经合并流与查询接口给出。

用户要求「ssh等不能有上限，不能让我链接阻塞」。同步等建连时，同一时刻发起 3 个以上慢速 SSH 建连，
后面的 /api/connect 在浏览器里排队（同一来源只给 6 条连接，额度里已有 AI 流、harness 流与终端
合并流），请求根本没发出去，前端的倒计时却照走。

钉的是：
  · 四种连接的接口都在建连完成之前回话，响应带端口 ID 与连接代次，代次就是连接对象用的那个；
  · 结果（成了 / 没成 + 原因）作为一帧连接状态投给合并流，带代次；查询接口 pending → 终态；
  · 等结果的一方放弃（取消、整页刷新）：后台那次建连建成的第一时间被关掉，不进连接表、不留会话；
  · 20 个慢速建连同时发起：没有请求等建连，20 条同时在跑（不排队、没有线程池上限）；
  · 端口 ID 的形态与建成后的响应体和同步等建连时一模一样（最近打开、MCP 工具、日志文件名都认它）。
每条带对照：把接口换回「建完再回」的同步写法，断言必红。

全部用假的连接类与假的合并流订阅，不碰真实设备、不联网、不起子进程；路由用例的 CONFIG_FILE
指进 tmp_path。"""
import os
import socket
import sys
import threading
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.term import base_conn  # noqa: E402
from src.term import routes as TR  # noqa: E402

SSH_BODY = {"kind": "ssh", "host": "9.9.9.9", "port": 22, "username": "u", "password": "p"}
SSH_PID = "ssh:9.9.9.9:22"


class _Gate:
    """一次假建连的指挥：构造走到这里就停，等测试放行；error 不为空时放行后抛它。"""

    def __init__(self, error=None):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.error = error


class _FakeConn:
    """路由那头看到的连接对象：按指挥阻塞 / 抛异常，记下收到的连接代次与关闭次数。"""
    made = []               # 建成的连接，按先后
    gates = {}              # 端口 ID -> _Gate；没登记的立即建成

    def __init__(self, *a, port_id=None, gen=None, **k):
        self.port_id = port_id
        self.gen = gen
        self.closed = 0
        self.sent = []      # 发过的原始字节（串口建成后那一下回车）
        self.shell_name = "命令提示符"
        self.cwd = "D:\\w"
        gate = _FakeConn.gates.get(port_id)
        if gate is not None:
            gate.entered.set()
            if gate.error is not None:        # 指定要失败的：不等放行，当场抛
                raise gate.error
            gate.release.wait(5)              # 测试不放行也不会把线程挂死
        _FakeConn.made.append(self)

    def send_raw(self, data):
        self.sent.append(bytes(data))

    def close(self):
        self.closed += 1


@pytest.fixture
def app(monkeypatch, tmp_path):
    """隔离的路由环境：四种连接类全换成替身，模块级状态从空的开始。"""
    import src.app_state as _st
    monkeypatch.setattr(_st, "CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))     # 本地终端留空工作目录时解析主目录
    from src import server as S
    from src.term import shell_conn, telnet_conn
    del _FakeConn.made[:]
    _FakeConn.gates = {}
    for name, fake in (("SSHConnection", _FakeConn), ("SerialPort", _FakeConn)):
        monkeypatch.setattr(TR, name, fake)
    monkeypatch.setattr(telnet_conn, "TelnetConnection", _FakeConn)
    monkeypatch.setattr(shell_conn, "ShellConnection", _FakeConn)
    monkeypatch.setattr(TR, "_get_paramiko", lambda: object())
    monkeypatch.setattr(TR, "_ssh_disc_patch", lambda: None)
    monkeypatch.setattr(TR, "_ports", {})
    monkeypatch.setattr(TR, "_ports_lock", threading.Lock())
    monkeypatch.setattr(TR, "_connecting_locks", {})
    monkeypatch.setattr(TR, "_cancelled_tokens", {})
    monkeypatch.setattr(TR, "_conn_token_ports", {})
    monkeypatch.setattr(TR, "_connect_jobs", {})
    monkeypatch.setattr(TR, "_connect_by_token", {})
    saved = list(base_conn._all_clients)
    base_conn._all_clients.clear()
    q = base_conn.add_all_client()
    yield S.app
    for g in _FakeConn.gates.values():
        g.release.set()
    base_conn.remove_all_client(q)
    base_conn._all_clients[:] = saved


def _drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def _states(q):
    """合并流上到现在为止的连接状态帧：(state, detail, gen)。"""
    return [(x.get("state"), x.get("detail"), x.get("gen"))
            for x in _drain(q) if x.get("kind") == "connstate"]


def _job(gen):
    with TR._connect_jobs_lock:
        job = TR._connect_jobs.get(gen)
    assert job is not None, "建连表里没有这次建连"
    return job


def _settled(gen, timeout=5):
    job = _job(gen)
    assert job.done.wait(timeout), "建连没有结束"
    return job


def _sync_spawn(monkeypatch):
    """对照用：把接口换回同步写法——不起线程，就在请求线程里把建连跑完再回话。"""
    monkeypatch.setattr(TR, "_connect_spawn", lambda job: TR._connect_run(job))


def q_of(app):
    """这个路由环境登记的那条合并流订阅（夹具清空后加的，是最后一条）。"""
    return base_conn._all_clients[-1]


# ---------------------------------------------------------------- 接口立即回「连接中」
_CASES = [
    ({"kind": "ssh", "host": "9.9.9.9", "port": 22, "username": "u", "password": "p"}, SSH_PID),
    ({"kind": "telnet", "host": "9.9.9.9", "port": 23}, "telnet:9.9.9.9:23"),
    ({"kind": "shell", "shell": "cmd"}, "shell:cmd:1"),
    ({"kind": "serial", "port": "COM7", "baud": 115200}, "COM7"),
]


@pytest.mark.parametrize("body,want_pid", _CASES, ids=[b["kind"] for b, _ in _CASES])
def test_connect_answers_pending_before_the_build_finishes(app, body, want_pid):
    client = app.test_client()
    gate = _FakeConn.gates[want_pid] = _Gate()
    r = client.post("/api/connect", json=dict(body, conn_token="ct-1"))
    assert r.status_code == 200, r.get_json()
    j = r.get_json()
    assert j["ok"] is True and j["pending"] is True, "接口回的是「连接中」，不是结果"
    assert j["port_id"] == want_pid and j["kind"] == body["kind"]
    assert j["gen"], "连接代次在建连之前就定了，随「连接中」一起给"
    assert gate.entered.wait(2), "建连已经在后台跑起来了"
    assert not gate.release.is_set() and not _FakeConn.made, "连接还没建成，接口已经回话"
    gate.release.set()
    job = _settled(j["gen"])
    assert job.state == "up"
    assert _FakeConn.made[-1].gen == j["gen"], "连接对象用的就是响应里给的那个代次"


def test_contrast_a_route_that_waits_for_the_build_answers_after_it(app, monkeypatch):
    """对照：接口改成建完再回——同一个断言必红（回话时连接已经建成）。"""
    client = app.test_client()
    gate = _FakeConn.gates["COM7"] = _Gate()
    _sync_spawn(monkeypatch)
    threading.Timer(0.2, gate.release.set).start()
    r = client.post("/api/connect", json={"kind": "serial", "port": "COM7", "baud": 115200})
    assert r.status_code == 200
    assert len(_FakeConn.made) == 1, "同步写法下回话时连接已经建成——「回话时还没建成」必红"


# ---------------------------------------------------------------- 结果走合并流与查询接口
def test_the_result_reaches_the_merged_stream_as_a_connstate_frame_with_the_gen(app):
    client = app.test_client()
    gate = _FakeConn.gates[SSH_PID] = _Gate()
    j = client.post("/api/connect", json=SSH_BODY).get_json()
    assert gate.entered.wait(2)
    assert _states(q_of(app)) == [], "建连还没出结果：合并流上没有帧"
    gate.release.set()
    job = _settled(j["gen"])
    assert _states(q_of(app)) == [("up", "已连接 u@9.9.9.9:22", j["gen"])], "一帧 up，带端口 ID 与代次"


def test_contrast_without_the_frame_the_stream_stays_silent(app, monkeypatch):
    """对照：把「落结果时发帧」拿掉，同一个场景合并流上一帧都没有——上面那条不是恒真。"""
    client = app.test_client()
    _FakeConn.gates[SSH_PID] = _Gate()
    monkeypatch.setattr(TR, "push_conn_state", lambda *a, **k: None)
    j = client.post("/api/connect", json=SSH_BODY).get_json()
    _FakeConn.gates[SSH_PID].release.set()
    assert _settled(j["gen"]).state == "up"
    assert _states(q_of(app)) == []


def test_a_failed_build_says_why_on_the_frame_and_to_the_query(app):
    client = app.test_client()
    _FakeConn.gates["COM8"] = _Gate(error=RuntimeError("串口被占用"))
    j = client.post("/api/connect", json={"kind": "serial", "port": "COM8", "baud": 9600}).get_json()
    job = _settled(j["gen"])
    assert job.state == "failed" and job.result == {"ok": False, "err": "串口被占用"}
    assert _states(q_of(app)) == [("failed", "串口被占用", j["gen"])], "没建成：一帧 failed，原因在帧里"
    r = client.get("/api/connect/result", query_string={"port_id": "COM8", "gen": j["gen"]}).get_json()
    assert r["state"] == "failed" and r["result"] == {"ok": False, "err": "串口被占用"}
    assert "COM8" not in TR._ports
    # 占位已释放：同一个口可以再连
    _FakeConn.gates.clear()
    again = client.post("/api/connect", json={"kind": "serial", "port": "COM8", "baud": 9600}).get_json()
    assert again.get("pending") and _settled(again["gen"]).state == "up"


def test_the_query_says_pending_then_the_final_state(app):
    client = app.test_client()
    gate = _FakeConn.gates["telnet:9.9.9.9:23"] = _Gate()
    j = client.post("/api/connect", json={"kind": "telnet", "host": "9.9.9.9", "port": 23}).get_json()
    qs = {"port_id": j["port_id"], "gen": j["gen"]}
    r = client.get("/api/connect/result", query_string=qs)
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "port_id": j["port_id"], "gen": j["gen"], "state": "pending"}
    gate.release.set()
    job = _settled(j["gen"])
    got = client.get("/api/connect/result", query_string=qs).get_json()
    assert got["state"] == "up" and got["result"] == job.result
    assert got["result"]["port_id"] == j["port_id"] and got["result"]["gen"] == j["gen"]


def test_the_query_needs_the_port_id_and_the_gen_together(app):
    client = app.test_client()
    assert client.get("/api/connect/result").status_code == 400
    assert client.get("/api/connect/result", query_string={"port_id": "COM7"}).status_code == 400
    j = client.post("/api/connect", json={"kind": "serial", "port": "COM7", "baud": 115200}).get_json()
    _settled(j["gen"])
    # 代次不认、或端口 ID 与代次不是一对：都是 404——端口 ID 会被下一次建连复用，代次不会
    stranger = client.get("/api/connect/result", query_string={"port_id": "COM7", "gen": "no-such-gen"})
    assert stranger.status_code == 404 and stranger.get_json()["ok"] is False
    crossed = client.get("/api/connect/result", query_string={"port_id": "COM9", "gen": j["gen"]})
    assert crossed.status_code == 404


# ---------------------------------------------------------------- 放弃：不留会话
def test_giving_up_while_the_build_is_running_closes_the_connection_once_built(app):
    """前端到点放弃：建连还卡在握手里。取消之后它建成的第一时间就被关掉，不进连接表。"""
    client = app.test_client()
    gate = _FakeConn.gates[SSH_PID] = _Gate()
    body = dict(SSH_BODY, conn_token="ct-giveup")
    j = client.post("/api/connect", json=body).get_json()
    assert gate.entered.wait(2)
    r = client.post("/api/connect/cancel", json={"conn_token": "ct-giveup"})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert TR._was_cancelled("ct-giveup") is True
    gate.release.set()                       # 握手这时才返回：连接建成了
    job = _settled(j["gen"])
    assert job.state == "failed" and job.result["err"] == "已取消"
    assert _FakeConn.made[-1].closed == 1, "建成的连接被关掉"
    assert SSH_PID not in TR._ports, "没进连接表"
    assert TR._was_cancelled("ct-giveup") is False, "标记已消费"
    assert _states(q_of(app)) == [("failed", "已取消", j["gen"])]
    # 占位释放：同一个目标可以再连
    _FakeConn.gates.clear()
    again = client.post("/api/connect", json=SSH_BODY).get_json()
    assert again["port_id"] == SSH_PID and _settled(again["gen"]).state == "up"


def test_contrast_without_the_cancel_the_same_build_lands(app):
    """对照：同样的慢速建连，不取消——连接留下、进了连接表。上一条的「被关掉」不是恒真。"""
    client = app.test_client()
    gate = _FakeConn.gates[SSH_PID] = _Gate()
    j = client.post("/api/connect", json=SSH_BODY).get_json()
    assert gate.entered.wait(2)
    gate.release.set()
    assert _settled(j["gen"]).state == "up"
    assert _FakeConn.made[-1].closed == 0 and TR._ports.get(SSH_PID) is _FakeConn.made[-1]


def test_a_cancel_that_arrives_after_the_build_landed_closes_that_connection_only(app):
    """取消到得比建连的收尾还晚：按端口 ID + 代次把那一条关掉；同一个 ID 上的别的一代不动。"""
    client = app.test_client()
    j = client.post("/api/connect", json=dict(SSH_BODY, conn_token="ct-late2")).get_json()
    built = _FakeConn.made[-1]
    _settled(j["gen"])
    TR._unbind_token_port("ct-late2")            # 建连线程的收尾已经走完：令牌映射解除了
    # 同一个端口 ID 上若是别的一代（关掉重开过），不许关它
    other = _FakeConn.__new__(_FakeConn)
    other.gen, other.closed = "someone-else", 0
    other.close = lambda: setattr(other, "closed", other.closed + 1)   # noqa: E731
    TR._ports[SSH_PID] = other
    r = client.post("/api/connect/cancel", json={"conn_token": "ct-late2"})
    assert r.status_code == 200
    assert other.closed == 0 and TR._ports.get(SSH_PID) is other, "别的一代不受影响"
    assert TR._was_cancelled("ct-late2") is False, "没人会来消费的标记当场擦掉"
    assert built.closed == 0


def test_a_late_cancel_closes_the_connection_it_built(app):
    client = app.test_client()
    j = client.post("/api/connect", json=dict(SSH_BODY, conn_token="ct-late3")).get_json()
    _settled(j["gen"])
    TR._unbind_token_port("ct-late3")
    r = client.post("/api/connect/cancel", json={"conn_token": "ct-late3"})
    assert r.status_code == 200
    assert SSH_PID not in TR._ports and _FakeConn.made[-1].closed == 1
    assert "ssh:9.9.9.9:22" in r.get_json()["closed"]


def test_reload_disconnect_cancels_builds_still_running(app):
    """整页刷新 = 全部断开：还在建的那几次建成了也不许留下，带不带令牌都一样。"""
    client = app.test_client()
    gate = _FakeConn.gates[SSH_PID] = _Gate()
    j = client.post("/api/connect", json=SSH_BODY).get_json()       # 没带令牌
    assert gate.entered.wait(2)
    assert client.post("/api/reload_disconnect").status_code == 200
    gate.release.set()
    job = _settled(j["gen"])
    assert job.state == "failed" and job.result["err"] == "已取消"
    assert _FakeConn.made[-1].closed == 1 and not TR._ports


def test_contrast_without_reload_the_untokened_build_lands(app):
    """对照：同样不带令牌的建连，不整页清场——连接留下。"""
    client = app.test_client()
    gate = _FakeConn.gates[SSH_PID] = _Gate()
    j = client.post("/api/connect", json=SSH_BODY).get_json()
    assert gate.entered.wait(2)
    gate.release.set()
    assert _settled(j["gen"]).state == "up" and SSH_PID in TR._ports


# ---------------------------------------------------------------- 建连线程里没有调用方接异常：任何一步炸了都要落终态
def test_a_result_that_cannot_be_delivered_does_not_leave_the_build_hanging(app, monkeypatch):
    """连接建成了、结果却没能拼出来（读连接对象的字段时炸了）：连接收回去、落一个失败——
    等结果的一方不许只能等到超时，那条连接也不许成了没人认领的会话。"""
    def boom(*a, **k):
        raise RuntimeError("字段炸了")

    client = app.test_client()
    monkeypatch.setattr(TR, "_connected", boom)
    j = client.post("/api/connect", json={"kind": "serial", "port": "COM6", "baud": 115200}).get_json()
    job = _settled(j["gen"])
    assert job.state == "failed" and "字段炸了" in job.result["err"]
    assert _FakeConn.made[-1].closed == 1 and "COM6" not in TR._ports
    again = client.post("/api/connect", json={"kind": "serial", "port": "COM6", "baud": 115200}).get_json()
    assert _settled(again["gen"]).state == "failed", "占位已释放：同一个口能再发起（结果照旧落不下来）"


def test_a_failure_whose_wording_explodes_still_settles_with_the_original_error(app, monkeypatch):
    def boom(e, host, port):
        raise RuntimeError("分类炸了")

    client = app.test_client()
    monkeypatch.setattr(TR, "_ssh_error_text", boom)
    _FakeConn.gates[SSH_PID] = _Gate(error=OSError("原始原因"))
    j = client.post("/api/connect", json=SSH_BODY).get_json()
    job = _settled(j["gen"])
    assert job.state == "failed" and job.result == {"ok": False, "err": "原始原因"}


# ---------------------------------------------------------------- 同时很多个：不排队、不设上限
N_SLOW = 20


def _post_slow_builds(app, n):
    """同时发起 n 个慢速建连（各卡在自己的闸门上）。返回 (线程, 响应列表, 闸门)。"""
    gates = []
    for i in range(n):
        gate = _FakeConn.gates["ssh:10.0.0.%d:22" % (i + 1)] = _Gate()
        gates.append(gate)
    answers, lock = [], threading.Lock()

    def post(i):
        body = {"kind": "ssh", "host": "10.0.0.%d" % (i + 1), "port": 22,
                "username": "u", "password": "p"}
        r = app.test_client().post("/api/connect", json=body)
        with lock:
            answers.append(r.get_json())

    threads = [threading.Thread(target=post, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    return threads, answers, gates


def test_twenty_slow_builds_run_at_once_and_no_request_waits_for_a_build(app):
    """用户拍板「ssh等不能有上限，不能让我链接阻塞」：20 个慢速建连同时发起，每个请求都在建连
    还卡着的时候回话；20 条建连同时在跑——没有排队，也没有线程池上限。"""
    threads, answers, gates = _post_slow_builds(app, N_SLOW)
    for g in gates:
        assert g.entered.wait(5), "有建连没起来——被排队或被线程池上限挡住了"
    for t in threads:
        t.join(5)
        assert not t.is_alive(), "有请求在建连放行之前还没回话"
    assert len(answers) == N_SLOW and all(a.get("pending") for a in answers)
    assert len({a["gen"] for a in answers}) == N_SLOW, "每次建连一个代次"
    assert len({a["port_id"] for a in answers}) == N_SLOW
    assert not _FakeConn.made, "这时一个都还没建成"
    for g in gates:
        g.release.set()
    for a in answers:
        assert _settled(a["gen"]).state == "up"
    assert len(TR._ports) == N_SLOW and len(_FakeConn.made) == N_SLOW


def test_contrast_a_route_that_waits_for_the_build_holds_every_request(app, monkeypatch):
    """对照：接口换回同步写法，同样 20 个慢速建连——20 个请求全挂在建连上（浏览器里这就是排队）。
    上一条「放行之前都已回话」在这里必红。"""
    _sync_spawn(monkeypatch)
    threads, answers, gates = _post_slow_builds(app, N_SLOW)
    for g in gates:
        assert g.entered.wait(5), "同步写法下 20 条建连也都在跑（后端一个请求一个线程）——排队发生在浏览器"
    time.sleep(0.3)
    assert answers == [] and any(t.is_alive() for t in threads), "同步写法：没有一个请求回话"
    for g in gates:
        g.release.set()
    for t in threads:
        t.join(5)


# ---------------------------------------------------------------- 端口 ID 与响应体的形态不变
@pytest.mark.parametrize("body,want_pid,want_fields", [
    (SSH_BODY, SSH_PID, {"kind": "ssh", "msg": "已连接 u@9.9.9.9:22"}),
    ({"kind": "telnet", "host": "9.9.9.9", "port": 23}, "telnet:9.9.9.9:23",
     {"kind": "telnet", "msg": "已连接 9.9.9.9:23"}),
    ({"kind": "shell", "shell": "cmd"}, "shell:cmd:1",
     {"kind": "shell", "shell": "cmd", "cwd": "D:\\w", "msg": "已打开终端（命令提示符）"}),
    ({"kind": "serial", "port": "COM7", "baud": 115200}, "COM7", {"kind": "serial", "msg": "已连接 COM7@115200"}),
], ids=["ssh", "telnet", "shell", "serial"])
def test_the_final_result_is_what_the_sync_route_used_to_answer(app, body, want_pid, want_fields):
    client = app.test_client()
    j = client.post("/api/connect", json=body).get_json()
    job = _settled(j["gen"])
    assert j["port_id"] == want_pid
    want = dict(want_fields, ok=True, port_id=want_pid, gen=j["gen"])
    assert job.result == want, "终态响应体 = 同步等建连时回的那一个"
    got = client.get("/api/connect/result", query_string={"port_id": want_pid, "gen": j["gen"]}).get_json()
    assert got["result"] == want
    if body["kind"] == "serial":
        assert _FakeConn.made[-1].sent == [b"\r"], "串口建成后照旧发一下回车触发提示符"
    else:
        assert _FakeConn.made[-1].sent == []


def test_the_pending_answer_of_a_local_terminal_already_carries_its_working_dir(app):
    """本地终端留空工作目录 = 主目录：侧栏副行要显示它，不等终端起来。"""
    from src.term import shell_conn
    client = app.test_client()
    j = client.post("/api/connect", json={"kind": "shell", "shell": "cmd"}).get_json()
    assert j["cwd"] == shell_conn.resolve_cwd("") and j["cwd"].endswith("home")
    _settled(j["gen"])


def test_a_second_ssh_to_the_same_host_gets_its_own_instance_id(app):
    client = app.test_client()
    a = client.post("/api/connect", json=SSH_BODY).get_json()
    _settled(a["gen"])
    b = client.post("/api/connect", json=SSH_BODY).get_json()
    _settled(b["gen"])
    assert a["port_id"] == SSH_PID and b["port_id"] == SSH_PID + "#2"
    assert a["gen"] != b["gen"], "同一个端口 ID 上的两代，代次不同"
    # 关掉首连再开：拿回无后缀的 ID（旧记录、快捷重开认它），不跳到 #3
    assert client.post("/api/disconnect", json={"port_id": a["port_id"]}).status_code == 200
    c = client.post("/api/connect", json=SSH_BODY).get_json()
    _settled(c["gen"])
    assert c["port_id"] == SSH_PID


def test_two_local_terminals_opened_at_once_get_their_own_numbers(app):
    client = app.test_client()
    _FakeConn.gates["shell:cmd:1"] = _Gate()
    a = client.post("/api/connect", json={"kind": "shell", "shell": "cmd"}).get_json()
    b = client.post("/api/connect", json={"kind": "shell", "shell": "cmd"})
    assert a["port_id"] == "shell:cmd:1"
    assert b.status_code == 200 and b.get_json().get("pending"), "同时点开第二个：不报「正在打开中」"
    assert b.get_json()["port_id"] == "shell:cmd:2"


def test_the_same_target_is_refused_while_a_build_is_in_flight(app):
    client = app.test_client()
    gate = _FakeConn.gates["COM5"] = _Gate()
    body = {"kind": "serial", "port": "COM5", "baud": 115200}
    first = client.post("/api/connect", json=body).get_json()
    assert gate.entered.wait(2)
    again = client.post("/api/connect", json=body)
    assert again.status_code == 400 and "正在连接中" in again.get_json()["err"]
    gate.release.set()
    _settled(first["gen"])
    third = client.post("/api/connect", json=body)
    assert third.status_code == 400 and "已连接" in third.get_json()["err"]


@pytest.mark.parametrize("body,needle", [
    ({"kind": "ssh", "host": "", "username": "u"}, "need host and username"),
    ({"kind": "telnet", "host": ""}, "need host"),
    ({"kind": "shell", "shell": "powershell-evil"}, "不支持的 shell"),
    ({"kind": "shell", "shell": "cmd", "cwd": "relative\\dir"}, "绝对路径"),
    ({"kind": "serial", "port": "COM1"}, "need port and baud"),
], ids=["ssh-no-host", "telnet-no-host", "shell-not-allowed", "shell-rel-cwd", "serial-no-baud"])
def test_bad_parameters_are_still_refused_on_the_spot(app, body, needle):
    r = app.test_client().post("/api/connect", json=body)
    assert r.status_code == 400 and needle in r.get_json()["err"]
    assert not TR._connect_jobs and not _FakeConn.made, "当场回绝的不起建连"


# ---------------------------------------------------------------- 失败原因给用户看
@pytest.mark.parametrize("exc,needle", [
    (socket.timeout("timed out"), "超时"),
    (socket.gaierror(11001, "getaddrinfo failed"), "无法解析主机"),
    (ConnectionRefusedError("refused"), "拒绝连接"),
    (OSError("别的"), "别的"),
])
def test_telnet_failures_are_worded_for_the_user(exc, needle):
    assert needle in TR._telnet_error_text("h", 23)(exc)


@pytest.fixture
def fake_paramiko(monkeypatch):
    """paramiko 的异常类替身：错误分类只看 isinstance，用不上真库。"""
    mod = types.ModuleType("paramiko.ssh_exception")

    class SSHException(Exception):
        pass

    class AuthenticationException(SSHException):
        pass

    class BadHostKeyException(SSHException):
        pass

    class NoValidConnectionsError(OSError):
        def __init__(self, host):
            super().__init__("no")
            self.host = host

    mod.SSHException, mod.AuthenticationException = SSHException, AuthenticationException
    mod.BadHostKeyException, mod.NoValidConnectionsError = BadHostKeyException, NoValidConnectionsError
    pkg = types.ModuleType("paramiko")
    monkeypatch.setitem(sys.modules, "paramiko", pkg)
    monkeypatch.setitem(sys.modules, "paramiko.ssh_exception", mod)
    return types.SimpleNamespace(AuthenticationException=AuthenticationException,
                                 BadHostKeyException=BadHostKeyException,
                                 NoValidConnectionsError=NoValidConnectionsError,
                                 SSHException=SSHException)


@pytest.mark.parametrize("make,needle", [
    (lambda P, e: P.AuthenticationException("Authentication failed: transport shut down or saw EOF"),
     "认证阶段主动断开"),
    (lambda P, e: P.AuthenticationException("bad password"), "认证失败：用户名或密码/密钥错误"),
    (lambda P, e: P.BadHostKeyException("key changed"), "主机密钥校验失败"),
    (lambda P, e: P.NoValidConnectionsError(("1.2.3.4", 22)), "无法连接到 1.2.3.4:22"),
    (lambda P, e: P.SSHException("proto"), "SSH 协议错误"),
    (lambda P, e: e.timeout("timed out"), "超时"),
    (lambda P, e: e.gaierror(11001, "x"), "无法解析主机"),
    (lambda P, e: RuntimeError("别的"), "别的"),
], ids=["auth-disconnect", "auth-bad", "hostkey", "no-connection", "proto", "timeout", "dns", "other"])
def test_ssh_failures_are_worded_for_the_user(fake_paramiko, make, needle):
    assert needle in TR._ssh_error_text(make(fake_paramiko, socket), "1.2.3.4", 22)


def test_max_connections_is_not_reported_as_a_wrong_password(fake_paramiko):
    """用户实锤「实际是 Max connections 误报密码错」：服务端的断开原因要带进文案。"""
    exc = fake_paramiko.AuthenticationException("Authentication failed: transport shut down or saw EOF")
    TR._SSH_DISC_RECENT.append((time.time(), 11, "Too many logins: Max connections limit reached"))
    try:
        assert "连接数已达上限" in TR._ssh_error_text(exc, "h", 22)
    finally:
        TR._SSH_DISC_RECENT.clear()


def test_the_ssh_route_uses_that_wording_for_a_failed_build(app, fake_paramiko):
    client = app.test_client()
    boom = fake_paramiko.AuthenticationException("Authentication failed: transport shut down or saw EOF")
    _FakeConn.gates[SSH_PID] = _Gate(error=boom)
    j = client.post("/api/connect", json=SSH_BODY).get_json()
    job = _settled(j["gen"])
    assert job.state == "failed"
    assert "并非用户名或密码错误" in job.result["err"]
    assert _states(q_of(app)) == [("failed", job.result["err"], j["gen"])]


# ---------------------------------------------------------------- 建连表不跟着建连次数涨
def test_the_job_table_keeps_only_the_latest_finished_results(monkeypatch):
    # 结束时刻取相对当前的、都在保留期之内：这一步只验「超上限丢最早结束的」
    base = time.time() - 100
    jobs = {}
    for i in range(5):
        j = TR._ConnectJob("serial", "COM%d" % i, "", None, None, None)
        j.state, j.finished_at = "up", base + float(i)
        jobs[j.gen] = j
    running = TR._ConnectJob("serial", "COM9", "ct-run", None, None, None)
    jobs[running.gen] = running
    monkeypatch.setattr(TR, "_connect_jobs", jobs)
    monkeypatch.setattr(TR, "_CONNECT_JOBS_MAX", 2)
    with TR._connect_jobs_lock:
        TR._connect_jobs_prune()
    assert sorted(j.finished_at for j in jobs.values() if j.state == "up") == [base + 3, base + 4], \
        "留最近两条"
    assert running.gen in jobs, "还在建的不动"
    # 结束太久的结果清掉
    for j in list(jobs.values()):
        if j.state == "up":
            j.finished_at = time.time() - TR._CONNECT_RESULT_TTL - 1
    with TR._connect_jobs_lock:
        TR._connect_jobs_prune()
    assert list(jobs) == [running.gen]


def test_a_record_whose_end_time_is_not_written_yet_is_never_treated_as_expired(monkeypatch):
    """回收不认「状态已结束、结束时刻还是 0」的记录：落结果时先写时刻再翻状态，这种记录只可能是
    正写到一半的。当成过期项删掉的话，查询方拿到 404、把建好的终端当失败收掉，后端那条连接却留着。"""
    import inspect

    j = TR._ConnectJob("serial", "COM5", "ct-x", None, None, None)
    j.state, j.finished_at = "up", 0.0
    jobs = {j.gen: j}
    monkeypatch.setattr(TR, "_connect_jobs", jobs)
    with TR._connect_jobs_lock:
        TR._connect_jobs_prune()
    assert list(jobs) == [j.gen], "结束时刻还没写的：不算过期"
    # 对照：回收不认 0 这个条件拿掉，同一条记录就被当成「结束于 1970 年」的过期项
    pruned_src = inspect.getsource(TR._connect_jobs_prune)
    needle = "j.state != \"pending\" and j.finished_at\n"
    assert needle in pruned_src, "变异没有命中"
    ns = dict(TR.__dict__)
    exec(compile(pruned_src.replace(needle, "j.state != \"pending\"\n"), "<mutant>", "exec"), ns)
    monkeypatch.setattr(TR, "_connect_jobs_prune", ns["_connect_jobs_prune"])
    with TR._connect_jobs_lock:
        TR._connect_jobs_prune()
    assert jobs == {}, "变异体：刚结束、时刻未写的记录被当成过期项删了"


def test_cancel_marks_nobody_will_claim_are_capped_at_the_oldest_half(monkeypatch):
    """打在没人认领的令牌上的取消标记（请求根本没到后端）不会被任何人擦。积到上限时丢掉最旧的一半：
    表里留着的都是没人认领的，刚打上、等建连线程来认领的那个不动。"""
    monkeypatch.setattr(TR, "_cancelled_tokens", {})
    half = TR._CANCELLED_MAX // 2
    for i in range(TR._CANCELLED_MAX):
        TR._mark_cancelled("ct-orphan-%d" % i)
    assert len(TR._cancelled_tokens) == TR._CANCELLED_MAX, "没到上限：一个都不丢"
    assert all(TR._was_cancelled("ct-orphan-%d" % i) for i in range(TR._CANCELLED_MAX))
    TR._mark_cancelled("ct-fresh")                 # 再来一个：超了
    assert len(TR._cancelled_tokens) == half + 1
    assert [TR._was_cancelled("ct-orphan-%d" % i) for i in range(half)] == [False] * half, "最旧的一半丢了"
    assert all(TR._was_cancelled("ct-orphan-%d" % i) for i in range(half, TR._CANCELLED_MAX)), "较新的一半留着"
    assert TR._was_cancelled("ct-fresh") is True
    TR._clear_cancelled("ct-fresh")
    assert TR._was_cancelled("ct-fresh") is False and "ct-fresh" not in TR._cancelled_tokens
    # 对照：上限那一道拿掉——标记只增不减
    import inspect

    src = inspect.getsource(TR._mark_cancelled)
    cap = ("        if len(_cancelled_tokens) >= _CANCELLED_MAX:\n"
           "            oldest = sorted(_cancelled_tokens, key=_cancelled_tokens.get)[:_CANCELLED_MAX // 2]\n"
           "            for t in oldest:\n"
           "                del _cancelled_tokens[t]\n")
    assert src.count(cap) == 1, "变异锚点应当恰好出现一次"
    ns = dict(TR.__dict__)
    exec(compile(src.replace(cap, ""), "<mutant>", "exec"), ns)
    monkeypatch.setattr(TR, "_mark_cancelled", ns["_mark_cancelled"])
    for i in range(TR._CANCELLED_MAX):
        TR._mark_cancelled("ct-orphan-%d" % i)
    TR._mark_cancelled("ct-more")
    assert len(TR._cancelled_tokens) == TR._CANCELLED_MAX + 1, "变异体：没人认领的标记只增不减"


def test_a_build_requested_just_before_a_page_clear_is_still_cancelled(app, monkeypatch):
    """整页清场扫的是建连表的快照：请求已经进了处理、还没登记进建连表的那一小段里页面卸载了，扫不到它。
    登记时按「清场次数」认出来，建好也不留——否则页面已经没了，后端却多出一条没人用的连接。"""
    client = app.test_client()
    job, refused = TR._connect_job_ssh(dict(SSH_BODY, conn_token="ct-sweep"))
    assert refused is None
    TR.close_all_ports()                        # 请求处理到一半，页面卸载了
    TR._connect_spawn(job)
    done = _settled(job.gen)
    assert done.cancelled is True and done.state == "failed", (done.cancelled, done.state)
    assert SSH_PID not in TR._ports, "清场漏掉的这一次把连接留下了"
    assert _FakeConn.made[-1].closed == 1, "建好的那一下就关掉"
    assert TR._was_cancelled("ct-sweep") is False, "不靠令牌标记：收尾照常"
    # 没清过场的请求不受影响
    r = client.post("/api/connect", json=dict(SSH_BODY, host="9.9.9.10", conn_token="ct-keep"))
    assert r.get_json()["pending"] is True
    kept = _settled(r.get_json()["gen"])
    assert kept.cancelled is False and kept.state == "up"
    # 对照：登记时不看清场次数——同一条请求把连接留下了
    import inspect

    src = inspect.getsource(TR._connect_spawn)
    check = "        if job.epoch != _clear_epoch:\n            job.cancelled = True\n"
    assert src.count(check) == 1, "变异锚点应当恰好出现一次"
    ns = dict(TR.__dict__)
    exec(compile(src.replace(check, ""), "<mutant>", "exec"), ns)
    monkeypatch.setattr(TR, "_connect_spawn", ns["_connect_spawn"])
    job2, _ = TR._connect_job_ssh(dict(SSH_BODY, host="9.9.9.11", conn_token="ct-sweep2"))
    TR.close_all_ports()
    TR._connect_spawn(job2)
    done2 = _settled(job2.gen)
    assert done2.cancelled is False and job2.port_id in TR._ports, "变异体：清场漏掉的这一条把连接留下了"
    TR.close_all_ports()


def test_a_connection_object_without_a_gen_is_answered_as_having_none():
    assert TR._connected(object(), "COM1") == {"ok": True, "port_id": "COM1", "gen": None}


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
