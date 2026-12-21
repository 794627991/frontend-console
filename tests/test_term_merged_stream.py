# -*- coding: utf-8 -*-
"""终端实时流的合并订阅（/api/stream 不带 port_id）：开多个 SSH 不再撞浏览器同源连接上限。

用户实锤「ssh 开启超过 4 个，必定出问题，4 个所有 ssh 都无法使用；关掉只剩两个又能用」。
根因：每条终端（每个串口 / SSH / Telnet / shell）各开一条 EventSource `/api/stream?port_id=…`，
占用额度随连接数线性涨；Chromium 同源 HTTP/1.1 只有 6 条连接，额度是「AI 流 1 条 + harness 流
1～2 条 + 每个终端 1 条」，开到第 3～4 个 SSH 就占满，之后所有请求（包括终端自身与 API）静默
排队——全部失联。
修法：前端只保留一条共用 EventSource（不带 port_id），后端把每条连接的 raw / screenctl /
connstate 同时推给它，前端按帧里的 item.port 分发。连接数与同时打开的 SSH 数无关。

本文件测后端这一半：
  · 合并订阅队列的登记 / 注销，三种事件都投给合并队列，单连接订阅不受影响，多线程并发投递
    不丢订阅者；
  · 队列满了丢谁：输出风暴只丢自己的旧输出，别的终端已经排上的帧不动，中途才开始输出的终端
    能占到一半，connstate / screenctl 不参与丢弃（丢一条前端就停在旧状态上）——每条都带
    「只丢队头」的对照；
  · 路由：不带 port_id 回 200 且第一帧是握手，断开后队列回收，响应在生成器启动之前就被丢弃
    也回收（关闭回调兜底，带「兜底不登记」的对照），带不存在的 port_id 仍 404；/api/status 的
    clients 计入合并订阅数，且对所有端口只取一次。
前端只建一条流、按代次丢弃旧连接迟到帧的行为由 tests/js/term-stream.test.mjs 覆盖（带变异
对照）。"""
import contextlib
import json
import os
import queue
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from src.term import base_conn  # noqa: E402
from src.term.base_conn import BaseConnection  # noqa: E402


def _conn(port_id="ssh:10.0.0.1:22"):
    c = BaseConnection.__new__(BaseConnection)
    c.port_id = port_id
    c.port = port_id
    c.clients = []
    c.clients_lock = threading.Lock()
    return c


def _drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


@pytest.fixture(autouse=True)
def _clean_all_clients():
    saved = list(base_conn._all_clients)
    base_conn._all_clients.clear()
    yield
    base_conn._all_clients[:] = saved


class _HeadDropQueue(queue.Queue):
    """对照用：队列满了一律丢队头，不分这帧是谁的（每条连接各有一条队列时的老办法，搬到
    共用队列上就是这样）。"""

    def put_nowait(self, item):
        try:
            super().put_nowait(item)
        except queue.Full:
            try:
                super().get_nowait()
                super().put_nowait(item)
            except queue.Full:
                pass


@contextlib.contextmanager
def _merged(maxsize=20, factory=None):
    """开一条合并订阅（上限 maxsize）给用例推帧；factory 给了就按它造队列（对照用）。"""
    old_max = base_conn._CLIENT_Q_MAX
    base_conn._CLIENT_Q_MAX = maxsize
    try:
        q = factory(maxsize) if factory else base_conn.add_all_client()
        base_conn._all_clients[:] = [q]
        yield q
    finally:
        base_conn._CLIENT_Q_MAX = old_max
        base_conn._all_clients.clear()


# ---------------------------------------------------------------- 登记、投递、注销
def test_all_client_receives_raw_screenctl_and_connstate():
    c = _conn()
    q = base_conn.add_all_client()
    c._push_raw("hello")
    c._emit_screen_control("enter")
    c._emit_conn_state("down", "boom")
    got = [q.get_nowait() for _ in range(3)]
    assert [x["kind"] for x in got] == ["raw", "screenctl", "connstate"]
    assert all(x["port"] == "ssh:10.0.0.1:22" for x in got)
    assert got[0]["data"] == "hello" and got[1]["state"] == "enter" and got[2]["detail"] == "boom"
    assert len(base_conn._all_clients) == 1
    base_conn.remove_all_client(q)
    assert base_conn._all_clients == []


def test_per_connection_subscription_still_works_alongside_merged():
    c = _conn()
    per = c.add_client()
    merged = base_conn.add_all_client()
    c._push_raw("x")
    assert per.get_nowait()["data"] == "x"
    assert merged.get_nowait()["data"] == "x"
    c.remove_client(per)
    base_conn.remove_all_client(merged)


def test_merged_queue_full_drops_the_oldest_frame_and_keeps_the_subscriber():
    c = _conn()
    old_max = base_conn._CLIENT_Q_MAX
    base_conn._CLIENT_Q_MAX = 2
    try:
        q = base_conn.add_all_client()
        for ch in "abc":
            c._push_raw(ch)
        got = [q.get_nowait() for _ in range(2)]
        assert [x["data"] for x in got] == ["b", "c"], "满时丢最旧一条，客户端仍在"
        assert base_conn._all_clients == [q], "投递失败不该把订阅者删掉"
    finally:
        base_conn._CLIENT_Q_MAX = old_max
        base_conn.remove_all_client(q)


def test_unregistered_merged_queue_stops_receiving():
    c = _conn()
    q = base_conn.add_all_client()
    base_conn.remove_all_client(q)
    c._push_raw("after")
    assert q.empty()


def test_many_conns_share_one_merged_queue():
    """10 个连接同时推：合并队列一条收齐全部，每帧恰好一次，各连接自己名下没有多出订阅。"""
    merged = base_conn.add_all_client()
    conns = []
    for i in range(10):
        c = _conn("ssh:h%d:22" % i)
        conns.append(c)
    for c in conns:
        c._push_raw("data-" + c.port_id)
    items = [merged.get_nowait() for _ in range(10)]
    assert sorted(x["port"] for x in items) == sorted(c.port_id for c in conns)
    assert merged.empty(), "一帧只投一次：没有重复"
    assert all(c.clients == [] for c in conns), "合并流不给每个连接另开订阅"
    base_conn.remove_all_client(merged)
    assert base_conn._all_clients == []


def test_the_queue_blocks_waits_and_times_out_like_a_plain_queue():
    """路由的生成器只拿它当 queue.Queue 用：空了等、到点抛 Empty、按到达顺序出。"""
    q = base_conn.add_all_client()
    with pytest.raises(queue.Empty):
        q.get(timeout=0.05)
    with pytest.raises(queue.Empty):
        q.get_nowait()
    a, b = _conn("ssh:a:22"), _conn("ssh:b:22")
    a._push_raw("1")
    b._emit_conn_state("down", "x")
    b._push_raw("2")
    assert [q.get(timeout=1)["kind"] for _ in range(3)] == ["raw", "connstate", "raw"], "到达顺序"
    assert q.empty() and q.qsize() == 0
    # 阻塞中的 get 由另一线程的投递叫醒
    got = []
    t = threading.Thread(target=lambda: got.append(q.get(timeout=2)["data"]))
    t.start()
    time.sleep(0.05)
    a._push_raw("3")
    t.join(2)
    assert got == ["3"]


# ---------------------------------------------------------------- 满了丢谁
def test_storm_from_one_port_keeps_what_other_ports_already_queued():
    """A 疯狂输出把合并队列撑满：B 早就排上的 5 帧一帧不少，丢的全是 A 自己的旧输出。"""
    storm, quiet = _conn("ssh:a:22"), _conn("ssh:b:22")
    with _merged() as q:
        for i in range(10):
            storm._push_raw("a-%d" % i)
        for i in range(5):
            quiet._push_raw("b-%d" % i)
        for i in range(10, 200):
            storm._push_raw("a-%d" % i)
        got = _drain(q)
    b = [x["data"] for x in got if x["port"] == "ssh:b:22"]
    a = [x["data"] for x in got if x["port"] == "ssh:a:22"]
    assert b == ["b-%d" % i for i in range(5)], "别的终端已经排上的帧不许被挤掉"
    assert len(got) == 20, "队列总长不超上限"
    assert a == ["a-%d" % i for i in range(185, 200)], "风暴的终端留下自己最新的帧"
    assert [x["data"] for x in got] == b + a, "到达顺序不变"


def test_contrast_dropping_the_queue_head_takes_the_quiet_ports_frames():
    """对照：同一个场景换成「满了丢队头」，B 的 5 帧全被 A 的风暴挤掉——上面的断言不是恒真。"""
    storm, quiet = _conn("ssh:a:22"), _conn("ssh:b:22")
    with _merged(factory=_HeadDropQueue) as q:
        for i in range(10):
            storm._push_raw("a-%d" % i)
        for i in range(5):
            quiet._push_raw("b-%d" % i)
        for i in range(10, 200):
            storm._push_raw("a-%d" % i)
        got = _drain(q)
    assert [x["data"] for x in got if x["port"] == "ssh:b:22"] == [], "对照：丢队头会把 B 的帧挤光"
    assert len(got) == 20


def test_a_port_that_starts_outputting_mid_storm_still_gets_half_the_queue():
    """队列已经被 A 占满之后 B 才开始输出：两家各留自己最新的 10 帧，B 不至于只剩最后一条。"""
    storm, late = _conn("ssh:a:22"), _conn("ssh:b:22")
    with _merged() as q:
        for i in range(40):
            storm._push_raw("a-%d" % i)
        for i in range(40):
            late._push_raw("b-%d" % i)
        got = _drain(q)
    a = [x["data"] for x in got if x["port"] == "ssh:a:22"]
    b = [x["data"] for x in got if x["port"] == "ssh:b:22"]
    assert a == ["a-%d" % i for i in range(30, 40)], "先来的终端不被后来的整个挤光"
    assert b == ["b-%d" % i for i in range(30, 40)], "后到的终端占到一半"
    assert [x["data"] for x in got] == a + b


def test_contrast_dropping_the_queue_head_lets_the_late_port_take_everything():
    """对照：换成「满了丢队头」，后到的 B 把 A 的帧全挤光、自己独占 20 个位置。"""
    storm, late = _conn("ssh:a:22"), _conn("ssh:b:22")
    with _merged(factory=_HeadDropQueue) as q:
        for i in range(40):
            storm._push_raw("a-%d" % i)
        for i in range(40):
            late._push_raw("b-%d" % i)
        got = _drain(q)
    assert [x["port"] for x in got] == ["ssh:b:22"] * 20, "对照：丢队头时 A 一帧不剩"


def test_storm_never_evicts_connstate_or_screenctl():
    """B 的「重连成功」「进入全屏」排在队列里，A 的风暴再猛也挤不掉它们——丢一条前端就停在
    旧状态上（断连遮罩撤不掉）。"""
    storm, quiet = _conn("ssh:a:22"), _conn("ssh:b:22")
    with _merged() as q:
        for i in range(15):
            storm._push_raw("a-%d" % i)
        quiet._emit_conn_state("up", "重连成功")
        quiet._emit_screen_control("enter")
        for i in range(15, 200):
            storm._push_raw("a-%d" % i)
        got = _drain(q)
    assert len(got) == 20, "队列总长不超上限"
    states = [(x["kind"], x["state"]) for x in got if x["port"] == "ssh:b:22"]
    assert states == [("connstate", "up"), ("screenctl", "enter")], "控制帧都在，次序不变"
    assert len([x for x in got if x["port"] == "ssh:a:22"]) == 18, "腾位置的是 A 的旧输出"


def test_contrast_dropping_the_queue_head_loses_the_connstate_frame():
    """对照：换成「满了丢队头」，B 的「重连成功」被挤掉——新终端的断连遮罩从此撤不掉。"""
    storm, quiet = _conn("ssh:a:22"), _conn("ssh:b:22")
    with _merged(factory=_HeadDropQueue) as q:
        for i in range(15):
            storm._push_raw("a-%d" % i)
        quiet._emit_conn_state("up", "重连成功")
        quiet._emit_screen_control("enter")
        for i in range(15, 200):
            storm._push_raw("a-%d" % i)
        got = _drain(q)
    assert [x["port"] for x in got] == ["ssh:a:22"] * 20, "对照：两条控制帧都被挤掉了"


def test_control_frames_are_replaced_only_when_the_queue_holds_nothing_else():
    """控制帧自己也会满（队列里一条输出都没有）：这时同端口同类型的旧状态让位给新的。"""
    c = _conn()
    with _merged(maxsize=3) as q:
        c._emit_conn_state("down", "第一次")
        c._emit_conn_state("retrying", "还在试")
        c._emit_conn_state("up", "好了")
        c._emit_conn_state("down", "又断了")
        got = _drain(q)
        assert [(x["state"], x["detail"]) for x in got] == [
            ("retrying", "还在试"), ("up", "好了"), ("down", "又断了")], "最旧的状态被新的覆盖"
        # 队列里有输出时，控制帧来了丢的是输出，不是别的控制帧
        for text in ("r1", "r2", "r3"):
            c._push_raw(text)
        c._emit_conn_state("up", "再连上")
        got = _drain(q)
    assert [(x["kind"], x.get("data") or x.get("state")) for x in got] == [
        ("raw", "r2"), ("raw", "r3"), ("connstate", "up")], "让位的是最旧的一条输出"
    assert q.empty()


def test_screen_control_on_a_full_queue_keeps_the_subscriber_and_the_frame():
    """全屏提示的控制帧撞上满队列：订阅者不被移出订阅表，这一帧自己也不丢——丢的是最旧的
    输出。单连接订阅与合并订阅两条队列都验。"""
    c = _conn()
    old_max = base_conn._CLIENT_Q_MAX
    base_conn._CLIENT_Q_MAX = 4
    try:
        per = c.add_client()
        merged = base_conn.add_all_client()
        for ch in "abcd":
            c._push_raw(ch)                 # 两条队列都满了
        c._emit_screen_control("enter")
        want = [("raw", "b"), ("raw", "c"), ("raw", "d"), ("screenctl", "enter")]
        for q in (per, merged):
            got = _drain(q)
            assert [(x["kind"], x.get("data") or x.get("state")) for x in got] == want
        assert c.clients == [per], "单连接订阅者还在"
        assert base_conn._all_clients == [merged], "合并订阅者还在"
    finally:
        base_conn._CLIENT_Q_MAX = old_max
        c.remove_client(per)
        base_conn.remove_all_client(merged)


def test_concurrent_fanout_keeps_subscriber_and_never_raises():
    """多线程同时向满队列 fanout：不抛、订阅者不被踢掉、终态仍收得到新帧。"""
    c = _conn()
    old_max = base_conn._CLIENT_Q_MAX
    base_conn._CLIENT_Q_MAX = 4
    try:
        q = base_conn.add_all_client()
        errs = []

        def push(tag):
            try:
                for i in range(60):
                    c._push_raw("%s-%d" % (tag, i))
            except Exception as e:     # pragma: no cover
                errs.append(e)

        ts = [threading.Thread(target=push, args=("t%d" % n,)) for n in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        assert not errs, errs
        assert base_conn._all_clients == [q], "并发满队列投递把订阅者丢了"
        c._push_raw("final")
        items = []
        while not q.empty():
            items.append(q.get_nowait())
        assert len(items) == 4, "并发投递之后队列仍然有界"
        assert items[-1].get("data") == "final", "并发之后新帧仍能送达，而且在队尾"
    finally:
        base_conn._CLIENT_Q_MAX = old_max
        base_conn.remove_all_client(q)


# ---------------------------------------------------------------- 路由
def _stream_app(monkeypatch, tmp_path):
    import src.app_state as _st
    monkeypatch.setattr(_st, "CONFIG_FILE", str(tmp_path / "config.json"))
    from src.server import app
    return app


def test_stream_route_without_port_id_answers_200_with_a_hello_frame_and_releases_the_queue(monkeypatch, tmp_path):
    """不带 port_id：200 event-stream，第一帧就是握手 {"type":"hello"}；断开后队列回收。"""
    app = _stream_app(monkeypatch, tmp_path)

    calls = []
    orig = base_conn.add_all_client

    def spy():
        q = orig()
        calls.append(q)
        return q

    monkeypatch.setattr(base_conn, "add_all_client", spy)
    monkeypatch.setattr(__import__("src.term.routes", fromlist=["x"]), "add_all_client", spy, raising=True)
    with app.test_client() as cl:
        r = cl.get("/api/stream", buffered=False)
        assert r.status_code == 200
        assert r.mimetype == "text/event-stream"
        first = next(iter(r.response))
        r.close()
    assert json.loads(first.decode("utf-8").removeprefix("data: ")) == {"type": "hello"}, \
        "握手帧是普通 data 消息、带 type=hello（命名事件 onmessage 收不到）"
    assert len(calls) == 1, "合并订阅登记了一次"
    # 响应关闭（生成器收尾）后队列应已注销
    assert calls[0] not in base_conn._all_clients


def test_stream_dropped_before_the_first_frame_still_releases_the_queue(monkeypatch, tmp_path):
    """响应在生成器启动之前就被丢掉（服务器写响应头时发现客户端已经断开，直接关掉 app_iter）：
    生成器的 finally 根本不会执行，注销靠挂在响应上的关闭回调。"""
    from werkzeug.test import EnvironBuilder
    from werkzeug.wrappers.response import Response
    app = _stream_app(monkeypatch, tmp_path)

    def open_and_drop_without_iterating():
        app_iter = app(EnvironBuilder(path="/api/stream").get_environ(), lambda *a, **k: None)
        assert len(base_conn._all_clients) == 1, "处理请求时登记了合并订阅"
        app_iter.close()
        return list(base_conn._all_clients)

    assert open_and_drop_without_iterating() == [], "一帧都没取就关掉：队列照样注销"

    # 对照：关闭回调不登记（等于去掉兜底）时，同一条路径会把队列留在订阅表里
    monkeypatch.setattr(Response, "call_on_close", lambda self, fn: fn)
    left = open_and_drop_without_iterating()
    assert len(left) == 1, "对照：没有关闭回调，没启动过的生成器不走 finally，队列留了下来"
    base_conn.remove_all_client(left[0])


def test_stream_route_with_unknown_port_id_is_still_404(monkeypatch, tmp_path):
    app = _stream_app(monkeypatch, tmp_path)
    with app.test_client() as cl:
        r = cl.get("/api/stream?port_id=nope")
        assert r.status_code == 404


def test_status_counts_merged_subscribers_once_for_all_ports(monkeypatch, tmp_path):
    """/api/status 的 clients = 自己的订阅数 + 合并流的订阅数。合并流的订阅数对所有端口是
    同一个数：只取一次，不随端口数各取一遍。"""
    from src.term import routes as TR
    app = _stream_app(monkeypatch, tmp_path)
    taken = []
    real = base_conn._snapshot_all_clients

    def counted():
        taken.append(1)
        return real()

    monkeypatch.setattr(TR, "_snapshot_all_clients", counted)
    ports = {}
    for pid in ("ssh:a:22", "ssh:b:22", "COM7"):
        c = _conn(pid)
        c.buf, c.baud, c.recording, c.log_path, c.cmd_history = [], None, True, None, []
        ports[pid] = c
    per = ports["ssh:a:22"].add_client()
    monkeypatch.setattr(TR, "_ports", ports)
    monkeypatch.setattr(TR, "_ports_lock", threading.Lock())
    merged1, merged2 = base_conn.add_all_client(), base_conn.add_all_client()

    info = app.test_client().get("/api/status").get_json()["ports"]
    assert sorted(info) == ["COM7", "ssh:a:22", "ssh:b:22"]
    assert info["ssh:a:22"]["clients"] == 3, "自己的 1 条 + 合并流 2 条"
    assert info["ssh:b:22"]["clients"] == 2 and info["COM7"]["clients"] == 2
    assert len(taken) == 1, "三个端口只取了一次合并订阅数"
    ports["ssh:a:22"].remove_client(per)
    base_conn.remove_all_client(merged1)
    base_conn.remove_all_client(merged2)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
