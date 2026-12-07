# -*- coding: utf-8 -*-
"""串口工具「发 BREAK 信号」的接口契约（2026-12-07 新增的功能，原先没有任何测试）。

BREAK 是链路层的带外信号（物理串口把 TX 拉低一段时长、Telnet 发 IAC BRK），给
U-Boot / 内核的 magic key 中断用——不是发 0x03 的 Ctrl-C。三种连接各走各的：
  · 串口：pyserial 的 send_break；
  · Telnet：IAC BRK，且与用户数据写、关闭同一把发送锁（不插进一次写的中间）；
  · SSH / 本地 shell：没有实现，路由如实回「该连接类型不支持 BREAK」。
全部用假串口 / 假 socket，不碰真实设备、不联网、不起线程以外的任何进程。"""
import os
import re
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.term import routes                     # noqa: E402
from src.term.base_conn import BaseConnection   # noqa: E402
from src.term.serial_conn import SerialPort     # noqa: E402
from src.term.telnet_conn import BRK, IAC, TelnetConnection   # noqa: E402


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8-sig") as f:
        return f.read()


# ---------------------------------------------------------------- 串口
class _FakeSerial:
    """pyserial 串口的替身：只记 send_break 的调用。"""

    def __init__(self):
        self.breaks = []

    def send_break(self, duration=0.25):
        self.breaks.append(duration)


def _serial(ser):
    s = SerialPort.__new__(SerialPort)       # 绕过 __init__：它会开线程、打开真串口
    s.lock = threading.Lock()
    s.ser = ser
    return s


def test_serial_break_is_the_real_line_break_not_a_ctrl_c_byte():
    ser = _FakeSerial()
    s = _serial(ser)
    s.send_break()
    assert ser.breaks == [0.25], "串口 BREAK 走 pyserial 的 send_break（TX 拉低 0.25 秒）"
    # 与发字节是两条路：send_break 期间不走 send_raw（发 0x03 的是 /api/send_raw）
    assert BaseConnection.send_raw is not BaseConnection.send_break
    assert s.send_break.__func__ is BaseConnection.send_break, "子类只实现 _io_break，入口在基类"


def test_serial_break_on_a_closed_port_says_so():
    with pytest.raises(RuntimeError) as ei:
        _serial(None).send_break()
    assert "串口未连接" in str(ei.value)


# ---------------------------------------------------------------- Telnet
class _FakeSocket:
    """socket 的替身：把每次 sendall 劈成两半、中间让出一下，好让别的线程有机会插进来；
    按发出它的**线程**记名（tags：线程标识 → 名字）——不能在 socket 上放「当前发送者」，
    那是共享状态，另一个线程一改就把前一个线程的后一半记错。「卡住」用两个事件控制：
    数据写的第一半发完置 first_half、等 go——用来把一次写停在中间。"""

    def __init__(self, hold=False):
        self.halves = []                 # [(tag, bytes)]，按到达顺序
        self.closed = False
        self.tags = {}
        self.first_half = threading.Event()
        self.go = threading.Event()
        self._hold = hold

    def sendall(self, data):
        data = bytes(data)
        tag = self.tags.get(threading.get_ident(), "?")
        cut = max(1, len(data) // 2)
        self.halves.append((tag, data[:cut]))
        if self._hold and tag == "data":
            self._hold = False
            self.first_half.set()
            self.go.wait(2)
        else:
            time.sleep(0.005)
        self.halves.append((tag, data[cut:]))

    def close(self):
        self.closed = True


class _NoLock:
    """不互斥的锁：对照用（把发送锁换掉，看交错会不会出现）。"""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _telnet(sock, lock=None):
    t = TelnetConnection.__new__(TelnetConnection)
    t.lock = threading.Lock()
    t._send_lock = lock if lock is not None else threading.Lock()
    t._io_handle = sock
    return t


def test_telnet_break_is_iac_brk():
    sock = _FakeSocket()
    _telnet(sock).send_break()
    got = b"".join(chunk for _, chunk in sock.halves)
    assert got == bytes((IAC, BRK)) == b"\xff\xf3", "Telnet BREAK = IAC BRK（255 243），不做 IAC IAC 转义"
    assert IAC == 255 and BRK == 243


def test_telnet_break_on_a_closed_connection_says_so():
    with pytest.raises(RuntimeError) as ei:
        _telnet(None).send_break()
    assert "Telnet 未连接" in str(ei.value)


def test_telnet_write_escapes_255_in_the_payload():
    sock = _FakeSocket()
    _telnet(sock)._io_write(b"a\xffb")
    assert b"".join(c for _, c in sock.halves) == b"a\xff\xffb"


def _run_break_in_the_middle_of_a_write(t):
    """把一次用户写停在中间，这时从另一个线程发 BREAK。t 绑定的假 socket 必须是
    「会卡住」的那种（_FakeSocket(hold=True)）。返回 (两边的异常, socket)。"""
    sock = t._io_handle
    assert isinstance(sock, _FakeSocket) and sock._hold, "先给连接绑一个会卡在第一半的假 socket"
    out = {}

    def writer():
        sock.tags[threading.get_ident()] = "data"
        try:
            t._io_write(b"ABCD")
        except Exception as e:             # pragma: no cover
            out["write"] = e

    def breaker():
        sock.tags[threading.get_ident()] = "brk"
        try:
            t.send_break()
        except Exception as e:             # pragma: no cover
            out["break"] = e

    tw = threading.Thread(target=writer)
    tw.start()
    assert sock.first_half.wait(2), "写线程没走到一半"
    tb = threading.Thread(target=breaker)
    tb.start()
    tb.join(0.15)
    sock.go.set()
    tw.join(2)
    tb.join(2)
    return out, sock


def test_telnet_break_never_lands_in_the_middle_of_a_write():
    out, sock = _run_break_in_the_middle_of_a_write(_telnet(_FakeSocket(hold=True)))
    assert not out, out
    order = [tag for tag, _ in sock.halves]
    # 用户写是一次写、BRK 是另一次：BRK 在它前面或后面，绝不夹在中间
    assert order in (["data", "data", "brk", "brk"], ["brk", "brk", "data", "data"]), order
    assert b"".join(c for t, c in sock.halves if t == "data") == b"ABCD"
    assert b"".join(c for t, c in sock.halves if t == "brk") == bytes((IAC, BRK))


def test_without_the_send_lock_the_break_does_land_in_the_middle():
    """对照：把发送锁换掉，上面的断言就不成立——证明拦得住靠的是那把锁。"""
    out, sock = _run_break_in_the_middle_of_a_write(_telnet(_FakeSocket(hold=True), lock=_NoLock()))
    assert not out, out
    order = [tag for tag, _ in sock.halves]
    last_data = len(order) - 1 - order[::-1].index("data")
    assert order.index("brk") < last_data, order


def test_closing_waits_for_the_write_in_flight_then_refuses_further_sends():
    sock = _FakeSocket(hold=True)
    t = _telnet(sock)
    done = threading.Event()

    def writer():
        sock.tags[threading.get_ident()] = "data"
        t._io_write(b"ABCD")
        done.set()

    tw = threading.Thread(target=writer)
    tw.start()
    assert sock.first_half.wait(2)
    closer = threading.Thread(target=t._io_close)
    closer.start()
    closer.join(0.15)
    assert not sock.closed, "还有一次写在飞：关闭要先等它发完"
    sock.go.set()
    tw.join(2)
    closer.join(2)
    assert done.is_set() and sock.closed
    assert [tag for tag, _ in sock.halves] == ["data", "data"]
    with pytest.raises(RuntimeError) as ei:
        t.send_break()
    assert "Telnet 未连接" in str(ei.value)
    assert t._io_handle is None


# ---------------------------------------------------------------- 路由
class _Conn:
    """路由那头看到的连接对象：send_break 按给定的动作行事，并记调用次数。"""

    def __init__(self, action=None):
        self.action = action
        self.calls = 0

    def send_break(self):
        self.calls += 1
        if self.action:
            self.action()


@pytest.fixture
def client(monkeypatch, tmp_path):
    import src.app_state as _st
    monkeypatch.setattr(_st, "CONFIG_FILE", str(tmp_path / "config.json"))
    from src.server import app
    with app.test_client() as c:
        yield c


def _use_ports(monkeypatch, ports):
    monkeypatch.setattr(routes, "_ports", ports)
    monkeypatch.setattr(routes, "_ports_lock", threading.Lock())


def test_route_sends_break_to_the_connection(client, monkeypatch):
    conn = _Conn()
    _use_ports(monkeypatch, {"p1": conn})
    r = client.post("/api/break", json={"port_id": "p1"})
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert conn.calls == 1


def test_route_says_not_connected(client, monkeypatch):
    _use_ports(monkeypatch, {})
    r = client.post("/api/break", json={"port_id": "nope"})
    assert r.status_code == 500
    assert r.get_json()["err"] == "串口未连接"


def test_route_reports_a_driver_failure_as_is(client, monkeypatch):
    def boom():
        raise OSError("broken pipe")

    _use_ports(monkeypatch, {"p1": _Conn(boom)})
    r = client.post("/api/break", json={"port_id": "p1"})
    assert r.status_code == 500 and "broken pipe" in r.get_json()["err"]


def test_route_refuses_connections_that_cannot_break(client, monkeypatch):
    """SSH / 本地 shell 没有实现 BREAK：用它们真实的类（不靠桩）——回 400，文案说清原因。"""
    from src.term.shell_conn import ShellConnection
    from src.term.ssh_conn import SSHConnection
    for cls in (SSHConnection, ShellConnection):
        _use_ports(monkeypatch, {"p": cls.__new__(cls)})
        r = client.post("/api/break", json={"port_id": "p"})
        assert r.status_code == 400, cls.__name__
        assert r.get_json()["err"] == "该连接类型不支持 BREAK"


def test_route_falls_back_when_the_refusal_carries_no_message(client, monkeypatch):
    def bare():
        raise NotImplementedError()

    _use_ports(monkeypatch, {"p": _Conn(bare)})
    r = client.post("/api/break", json={"port_id": "p"})
    assert r.status_code == 400
    assert r.get_json()["err"] == "该连接类型不支持 BREAK"


# ---------------------------------------------------------------- 前端
def test_break_shortcut_and_toolbar_wiring():
    """xterm 的自定义按键处理：返回 false = 吞掉、true = 放行。BREAK 分支必须吞掉
    （不吞的话 xterm 会把 Pause 当普通字符发给设备），位置在 Ctrl+C 复制之后、
    各按键扩展之前；按钮与快捷键都走同一个 termSendBreak。"""
    src = _read("web", "js", "term", "terminal-core.js")
    a = src.index("conn.term.attachCustomKeyEventHandler(e => {")
    body = src[a:src.index("\n  });\n", a)]
    cond = "if (e.ctrlKey && (e.key === 'Break' || e.key === 'Pause' || e.code === 'Pause')) {"
    assert cond in body
    assert re.search(re.escape(cond) + r"\s*\n\s*termSendBreak\(portId\);\s*\n\s*return false;\s*\n\s*\}", body)
    at = body.index(cond)
    assert body.index("navigator.clipboard.writeText(sel)") < at < body.index("runTermKeyHooks(e, conn)")
    # 按钮：与 ^C / ^D 同一个工具栏、同一个类名前缀
    assert re.search(r'<button class="lv-btn term-tb-break" title="[^"]*BREAK[^"]*">BREAK</button>', src)
    assert "tb.brk.onclick = () => termSendBreak(portId);" in src
    assert re.search(r"fetch\('/api/break', \{method:'POST'", src)
    # connectSSE 的函数头单独一行（这批改动曾把它并到第一条语句上）
    assert "function connectSSE(portId, conn) {\n  conn.sse = new EventSource(" in src
