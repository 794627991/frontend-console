# -*- coding: utf-8 -*-
"""文件服务改端口起不来的时候：端口不许被记成没起成的那个。

运行中把 HTTP 下载改到一个被占用的端口——先记端口、后绑定的话，绑定失败之后状态接口照旧把
新端口报出去，界面跟着显示成没起成的端口，用户照着它去连会连不上。这里钉的是：起不来端口
留在原值、不留半截状态；起得来才记下新端口；端口号无效同样不动；已经在运行时再 start 不重绑、
照旧回「已在运行」。绑定换成假的，不开真端口。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("FC_TEST_CHILD", "1")

import src.net.httpfile as H


class _FakeServer:
    def __init__(self, port):
        self.port = port

    def serve_forever(self):
        pass


def _fake_bind(monkeypatch, reject=()):
    """把「绑定端口」换成假的：reject 里的端口一律拒绝；起好的服务器按顺序记下来。"""
    made = []

    def bind(addr, handler):
        if addr[1] in reject:
            raise OSError(98, "Address already in use")
        made.append(_FakeServer(addr[1]))
        return made[-1]

    monkeypatch.setattr(H, "_ThreadingHTTPServer", bind)
    return made


def test_start_failure_keeps_previous_port(monkeypatch):
    made = _fake_bind(monkeypatch, reject={9090})
    hfs = H.HttpFileServer(port=8081)
    ok, msg = hfs.start(9090)
    assert ok is False and "9090" in msg
    assert made == [], "没绑成：没有起服务器"
    assert hfs.port == 8081, "起不来就不算数：端口留在原值"
    assert hfs.status()["port"] == 8081 and hfs.status()["running"] is False
    assert hfs.server is None and hfs.running is False


def test_start_success_records_new_port(monkeypatch):
    made = _fake_bind(monkeypatch)
    hfs = H.HttpFileServer(port=8081)
    ok, msg = hfs.start(9090)
    assert ok is True and "9090" in msg
    assert [s.port for s in made] == [9090]
    assert hfs.port == 9090 and hfs.running is True
    assert hfs.status()["port"] == 9090 and hfs.status()["running"] is True


def test_invalid_port_changes_nothing(monkeypatch):
    made = _fake_bind(monkeypatch)
    hfs = H.HttpFileServer(port=8081)
    assert hfs.start(70000)[0] is False
    assert hfs.start("abc")[0] is False
    assert made == [] and hfs.port == 8081


def test_starting_again_while_running_keeps_the_running_port(monkeypatch):
    """已经在运行时再 start：不重绑，照旧回成功并说明「已在运行」——请求的端口被忽略。"""
    made = _fake_bind(monkeypatch)
    hfs = H.HttpFileServer(port=8081)
    assert hfs.start(9090)[0] is True
    ok, msg = hfs.start(7000)
    assert ok is True and "已在运行" in msg and "9090" in msg
    assert [s.port for s in made] == [9090], "没有再起一台"
    assert hfs.port == 9090 and hfs.status()["port"] == 9090 and hfs.status()["running"] is True
