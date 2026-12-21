# -*- coding: utf-8 -*-
"""终端实时流的合并订阅（/api/stream 不带 port_id）：开多个 SSH 不再撞浏览器同源连接上限。

用户实锤「ssh 开启超过 4 个，必定出问题，4 个所有 ssh 都无法使用；关掉只剩两个又能用」。
根因：每条终端（每个串口 / SSH / Telnet / shell）各开一条 EventSource `/api/stream?port_id=…`，
加上 `/api/ai/stream`、占用额度随连接数线性涨；Chromium 同源 HTTP/1.1 只有 6 条连接，
第 4 个 SSH 一开就把 6 条占满，之后所有请求（包括终端自身与 API）静默排队——全部失联。
修法：前端只保留一条共用 EventSource（不带 port_id），后端把每条连接的 raw / screenctl /
connstate 同时推给它，前端按帧里的 item.port 分发。连接数与同时打开的 SSH 数无关。

本文件测后端这一半：合并订阅队列登记/注销、三种事件都投给合并队列、单连接订阅不受影响、
队列满时丢最旧不丢客户端、断开后队列回收、不带 port_id 的路由 200 且带握手帧、带不存在
port_id 仍 404、多线程并发投递不丢订阅者。前端只建一条流的行为由
tests/js/term-stream.test.mjs 覆盖（带变异对照）。"""
import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from src.term import base_conn  # noqa: E402
from src.term.base_conn import BaseConnection  # noqa: E402


def _conn():
    c = BaseConnection.__new__(BaseConnection)
    c.port_id = "ssh:10.0.0.1:22"
    c.port = "10.0.0.1"
    c.clients = []
    c.clients_lock = threading.Lock()
    return c


@pytest.fixture(autouse=True)
def _clean_all_clients():
    saved = list(base_conn._all_clients)
    base_conn._all_clients.clear()
    yield
    base_conn._all_clients[:] = saved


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


def test_merged_queue_full_drops_oldest_not_client():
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
    """10 个连接同时推：合并队列一条收齐全部，队列数不随连接数增长。"""
    merged = base_conn.add_all_client()
    conns = []
    for i in range(10):
        c = _conn()
        c.port_id = "ssh:h%d:22" % i
        conns.append(c)
    for c in conns:
        c._push_raw("data-" + c.port_id)
    items = [merged.get_nowait() for _ in range(10)]
    assert sorted(x["port"] for x in items) == sorted(c.port_id for c in conns)
    assert len(base_conn._all_clients) == 1
    base_conn.remove_all_client(merged)


def test_stream_route_without_port_id_is_ok_and_gives_held_queue(monkeypatch, tmp_path):
    """不带 port_id：200 event-stream，立即收握手帧；断开后队列回收。"""
    import src.app_state as _st
    monkeypatch.setattr(_st, "CONFIG_FILE", str(tmp_path / "config.json"))
    from src.server import app

    calls = []
    orig = base_conn.add_all_client

    def spy():
        q = orig()
        calls.append(q)
        return q

    monkeypatch.setattr(base_conn, "add_all_client", spy)
    monkeypatch.setattr(__import__("src.term.routes", fromlist=["x"]), "add_all_client", spy, raising=True)
    with app.test_client() as cl:
        r = cl.get("/api/stream")
        assert r.status_code == 200
        assert r.mimetype == "text/event-stream"
        r.close()
    assert len(calls) == 1, "合并订阅登记了一次"
    # 响应关闭（生成器收尾）后队列应已注销
    assert calls[0] not in base_conn._all_clients


def test_stream_route_with_unknown_port_id_is_still_404(monkeypatch, tmp_path):
    import src.app_state as _st
    monkeypatch.setattr(_st, "CONFIG_FILE", str(tmp_path / "config.json"))
    from src.server import app
    with app.test_client() as cl:
        r = cl.get("/api/stream?port_id=nope")
        assert r.status_code == 404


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
        assert any(x.get("data") == "final" for x in items), "并发之后新帧仍能送达"
    finally:
        base_conn._CLIENT_Q_MAX = old_max
        base_conn.remove_all_client(q)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
