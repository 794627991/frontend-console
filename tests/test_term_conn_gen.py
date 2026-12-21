# -*- coding: utf-8 -*-
"""端口 ID 跨代复用时，旧连接的帧不许落到同 ID 的新终端上。

合并流（/api/stream 不带 port_id）按帧里的 port 路由；而 port_id 是「ssh:主机:端口」这种按目标
拼出来的 ID——一条连接关掉之后，同目标再开拿到的是同一个 ID。旧连接的读线程这时可能还堵在重连的
网络 IO 里（SSH 探测 10 秒、等 banner 最长 120 秒），close() 只等它 1 秒。它醒来后走到「重连
失败」：这一帧要是发出去，前端按 ID 找到的是刚建好的新终端，新终端被盖上「连接已断开（自动
重连中）」，而且不会再撤——旧连接随后就退出，不会再推 up。

两头都堵：
  · 后端：已关闭的连接不再发连接状态帧；每一帧带连接代次（连接对象构造时取，不重复），建连
    响应把代次带回给前端；
  · 前端：dispatchStreamItem 比对代次，对不上即丢（tests/js/term-stream.test.mjs）。

全部用假 IO，不碰真实设备、不联网、不起线程以外的任何进程。"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from src.term import base_conn  # noqa: E402
from src.term.base_conn import BaseConnection  # noqa: E402

SSH_ID = "ssh:10.0.0.1:22"


class _FakeConn(BaseConnection):
    """只有 IO 语义的连接：读一上来就断，重连按测试的指挥走。不调 start()：不开线程、不开日志。"""
    kind = "fake"

    def __init__(self, port_id=SSH_ID):
        super().__init__(port_id)
        self.in_reconnect = threading.Event()
        self.reconnect_gate = threading.Event()
        self.io_closes = 0

    def _io_read_chunk(self):
        raise EOFError("链路断了")

    def _io_close(self):
        self.io_closes += 1

    def _io_reconnect(self):
        self.in_reconnect.set()
        self.reconnect_gate.wait(5)        # 堵在网络 IO 里的重连
        return False


@pytest.fixture(autouse=True)
def _clean_all_clients():
    saved = list(base_conn._all_clients)
    base_conn._all_clients.clear()
    yield
    base_conn._all_clients[:] = saved


def _drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def _states(frames):
    return [(x["kind"], x.get("state")) for x in frames]


# ---------------------------------------------------------------- 判存活：关闭之后不再发
def test_reader_stuck_in_a_reconnect_sends_nothing_after_close():
    """旧连接的读线程堵在重连里时被关掉：它醒来后走到「重连失败」，这一帧不许再发。"""
    c = _FakeConn()
    q = base_conn.add_all_client()
    c._reconn_kick.set()                       # 省掉首次断连之后的 2 秒等待
    c.reader = threading.Thread(target=c._reader_loop, daemon=True)
    c.reader.start()
    assert c.in_reconnect.wait(2), "读线程没走到重连"
    assert _states(_drain(q)) == [("connstate", "down")], "关闭前：断连状态照常发出"
    c.close()                                  # 读线程还堵着：close 只等它 1 秒
    assert c.io_closes == 1 and not c.alive
    c.reconnect_gate.set()                     # 重连醒来：失败
    c.reader.join(3)
    assert not c.reader.is_alive(), "关闭之后的读线程要自己退出"
    assert _drain(q) == [], ("关闭之后不该再有任何帧——按端口 ID 路由的合并流会把它交给同 ID 的"
                             "新终端，新终端被盖上断连遮罩且等不到撤销")
    # 对照：同一条连接只要还活着，同一处的状态帧是发得出的——上面是空的，靠的是存活判断
    c.alive = True
    c._emit_conn_state("retrying", "对照")
    assert _states(_drain(q)) == [("connstate", "retrying")]


@pytest.mark.parametrize("state", ["down", "retrying", "up"])
def test_a_closed_connection_emits_no_conn_state_at_all(state):
    c = _FakeConn()
    q = base_conn.add_all_client()
    c.alive = False
    c._emit_conn_state(state, "x")
    assert q.empty(), "已关闭的连接不发 %s" % state
    c.alive = True
    c._emit_conn_state(state, "x")
    assert _states(_drain(q)) == [("connstate", state)], "对照组：活着就发得出"


# ---------------------------------------------------------------- 连接代次随帧走
def test_every_frame_carries_the_gen_of_the_connection_that_sent_it():
    first, second = _FakeConn(SSH_ID), _FakeConn(SSH_ID + "#2")
    assert first.gen and second.gen, "每条连接构造时取一个代次"
    assert first.gen != second.gen, "两条连接的代次不重复"
    q = base_conn.add_all_client()
    first._push_raw("a")
    first._emit_screen_control("enter")
    first._emit_conn_state("down", "x")
    second._push_raw("b")
    got = _drain(q)
    assert [x["kind"] for x in got] == ["raw", "screenctl", "connstate", "raw"]
    assert [x["gen"] for x in got] == [first.gen, first.gen, first.gen, second.gen]


def test_the_same_target_reopened_gets_a_different_gen():
    """关掉 h1 再开 h1：port_id 一模一样，代次必须不同——前端靠它分辨新旧连接的帧。"""
    old, new = _FakeConn(SSH_ID), _FakeConn(SSH_ID)
    assert old.port_id == new.port_id
    assert old.gen != new.gen


def test_a_connection_built_outside_the_constructor_still_emits_and_says_it_has_no_gen():
    """代次取不到时不许炸：帧照发，gen 如实为空，前端据此「无从判断、照常分发」。"""
    c = BaseConnection.__new__(BaseConnection)
    c.port_id = "COM9"
    c.clients = []
    c.clients_lock = threading.Lock()
    q = base_conn.add_all_client()
    c._push_raw("x")
    c._emit_conn_state("up", "y")
    assert [(x["kind"], x["gen"]) for x in _drain(q)] == [("raw", None), ("connstate", None)]


# ---------------------------------------------------------------- 建连响应把代次带回
class _RouteConn:
    """路由那头看到的连接对象：只带响应要读的几个字段，不碰任何设备。"""
    shell_name = "命令提示符"
    cwd = "D:\\w"
    made = []                # 按建连先后记下来，用例据此核对响应里的代次

    def __init__(self, *a, port_id=None, gen=None, **k):
        self.port_id = port_id
        self.gen = gen        # 路由定的代次随构造传进来，连接对象原样带着
        _RouteConn.made.append(self)

    def send_raw(self, data):
        pass

    def close(self):
        pass


def _settled(gen):
    """等后台那次建连结束，返回它的记录。"""
    from src.term import routes as TR
    with TR._connect_jobs_lock:
        job = TR._connect_jobs.get(gen)
    assert job is not None, "建连表里没有这次建连"
    assert job.done.wait(5), "建连没有结束"
    return job


@pytest.fixture
def connect_env(monkeypatch, tmp_path):
    import src.app_state as _st
    monkeypatch.setattr(_st, "CONFIG_FILE", str(tmp_path / "config.json"))
    from src import server as S
    from src.term import routes as TR, telnet_conn, shell_conn
    del _RouteConn.made[:]
    # 四种连接类全换成替身：不联网、不开串口、不起 shell
    monkeypatch.setattr(TR, "SSHConnection", _RouteConn)
    monkeypatch.setattr(TR, "SerialPort", _RouteConn)
    monkeypatch.setattr(telnet_conn, "TelnetConnection", _RouteConn)
    monkeypatch.setattr(shell_conn, "ShellConnection", _RouteConn)
    monkeypatch.setattr(TR, "_get_paramiko", lambda: object())
    monkeypatch.setattr(TR, "_ssh_disc_patch", lambda: None)
    monkeypatch.setattr(TR, "_ports", {})
    monkeypatch.setattr(TR, "_ports_lock", threading.Lock())
    # 建连在后台线程里跑：它的记录表、取消标记与占位锁也从空的开始，用例之间不串
    monkeypatch.setattr(TR, "_connect_jobs", {})
    monkeypatch.setattr(TR, "_connect_by_token", {})
    monkeypatch.setattr(TR, "_cancelled_tokens", {})
    monkeypatch.setattr(TR, "_conn_token_ports", {})
    monkeypatch.setattr(TR, "_connecting_locks", {})
    return S.app.test_client()


_CASES = [
    ({"kind": "ssh", "host": "9.9.9.9", "port": 22, "username": "u", "password": "p"}, "ssh:9.9.9.9:22"),
    ({"kind": "telnet", "host": "9.9.9.9", "port": 23}, "telnet:9.9.9.9:23"),
    ({"kind": "shell", "shell": "cmd"}, "shell:cmd:1"),
    ({"kind": "serial", "port": "COM7", "baud": 115200}, "COM7"),
]


@pytest.mark.parametrize("body,want_pid", _CASES,
                         ids=[b["kind"] for b, _ in _CASES])
def test_connect_response_hands_back_the_connections_gen(connect_env, body, want_pid):
    """接口不等建连：「连接中」的响应就带上代次，它也是后台建出来的那条连接的代次。"""
    r = connect_env.post("/api/connect", json=body)
    assert r.status_code == 200, r.get_json()
    j = r.get_json()
    assert j["ok"] is True and j["pending"] is True and j["port_id"] == want_pid
    assert j["gen"], "代次不能是空的——空的对前端等于没有"
    job = _settled(j["gen"])
    assert job.state == "up", job.result
    assert _RouteConn.made[-1].gen == j["gen"], "连接对象用的代次就是响应里给的那个"
    assert job.result["gen"] == j["gen"], "终态响应体带的是同一个"


def test_a_connection_that_ignores_the_gen_still_gets_one_in_the_pending_answer(connect_env, monkeypatch):
    """连接对象不收代次（别的来路构造的）：「连接中」照样带路由定的那个；终态响应体如实回空，不许 500。"""
    class _NoGen:
        def __init__(self, *a, **k):
            pass                    # 既不记、也不收代次

        def send_raw(self, d):
            pass

        def close(self):
            pass

    from src.term import routes as TR
    monkeypatch.setattr(TR, "SerialPort", _NoGen)
    r = connect_env.post("/api/connect", json={"kind": "serial", "port": "COM8", "baud": 9600})
    assert r.status_code == 200
    j = r.get_json()
    assert j["pending"] and j["gen"], "「连接中」的代次是路由定的，连接对象收不收都有"
    job = _settled(j["gen"])
    assert job.state == "up" and job.result["gen"] is None, "连接对象没有代次就如实回空"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
