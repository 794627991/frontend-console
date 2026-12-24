# -*- coding: utf-8 -*-
"""MCP 的建连工具（connect_serial / connect_ssh）在后端改成「接口不等建连」之后仍是同步语义：
AI 调完就能接着发命令——工具自己等到建连有结果再回，等不到就取消那次建连。

后端进程与 MCP 进程是两个进程，这里只换掉 MCP 进程那一头的三个依赖：发请求（_post）、查结果
（_get_status）、时钟（mcp_server 模块里的 time：单调时钟与睡眠都走它，不真等）。不联网、不起
子进程、不写盘。"""
import inspect
import io
import os
import sys
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import mcp_server as M  # noqa: E402

URL = "http://127.0.0.1:1"
PENDING = {"ok": True, "port_id": "ssh:h:22", "gen": "G1", "state": "pending"}
UP = {"ok": True, "port_id": "ssh:h:22", "gen": "G1", "state": "up",
      "result": {"ok": True, "port_id": "ssh:h:22", "gen": "G1", "kind": "ssh", "msg": "已连接 u@h:22"}}
DOWN = {"ok": True, "port_id": "ssh:h:22", "gen": "G1", "state": "failed",
        "result": {"ok": False, "err": "认证失败：用户名或密码/密钥错误"}}
GONE = {"ok": False, "err": "没有这次建连的记录（后端可能已重启过）"}


class _Clock:
    """假时钟：单调时钟只在这里推进，睡眠不真睡。"""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _Backend:
    """假后端：记下发来的每个请求；查询结果按 results 依次回，用完重复最后一个。"""
    def __init__(self):
        self.posts = []            # (路径, 请求体, 超时)
        self.queries = []          # (路径, 参数, 超时)
        self.cancelled = []        # 取消路由收到的令牌
        self.results = [UP]
        self.query_errors = []     # 依次在查询时抛出（后端通信失败）
        self.refusal = None        # 设了就让建连接口当场回绝
        self.clock = _Clock()

    def post(self, url, path, body, timeout=30):
        self.posts.append((path, body, timeout))
        if path == "/api/connect":
            if self.refusal is not None:
                return self.refusal
            return {"ok": True, "pending": True, "kind": body["kind"],
                    "port_id": "COM7" if body["kind"] == "serial" else "ssh:h:22", "gen": "G1"}
        if path == "/api/connect/cancel":
            self.cancelled.append(body["conn_token"])
            return {"ok": True}
        raise AssertionError("没料到的请求：" + path)

    def get_status(self, url, path, params, timeout=30):
        self.queries.append((path, params, timeout))
        if self.query_errors:
            err = self.query_errors.pop(0)
            if err is not None:
                raise err
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


@pytest.fixture
def backend(monkeypatch):
    bk = _Backend()
    monkeypatch.setattr(M, "_post", bk.post)
    monkeypatch.setattr(M, "_get_status", bk.get_status)
    monkeypatch.setattr(M, "time", bk.clock)
    return bk


# ---------------------------------------------------------------- 等到结果再回
def test_connect_ssh_answers_only_after_the_build_has_a_result(backend):
    backend.results = [PENDING, PENDING, UP]
    out = M.tool_connect_ssh(URL, "h", "u", password="p")
    assert out == "已连接 u@h:22（port_id=ssh:h:22）"
    assert [q[0] for q in backend.queries] == ["/api/connect/result"] * 3, "前两次还在建：接着查"
    assert backend.queries[0] == ("/api/connect/result", {"port_id": "ssh:h:22", "gen": "G1"}, M._CONNECT_HTTP)
    assert backend.cancelled == [], "有结果就不取消"
    # 建成之后多一条同屏弹出请求（/api/ai_term/show）；建连本身只发了一次
    conn_posts = [p for p in backend.posts if p[0] == "/api/connect"]
    assert len(conn_posts) == 1 and backend.posts[0][0] == "/api/connect"
    assert backend.posts[-1][0] == "/api/ai_term/show" and backend.posts[-1][1] == {"port_id": "ssh:h:22"}
    token = conn_posts[0][1]["conn_token"]
    assert token.startswith("mcp-"), "发起时带令牌：等不到结果时靠它取消"
    assert conn_posts[0][1]["kind"] == "ssh" and conn_posts[0][1]["password"] == "p"


def test_connect_serial_answers_with_the_port_id_once_connected(backend):
    backend.results = [{"ok": True, "port_id": "COM7", "gen": "G1", "state": "up",
                        "result": {"ok": True, "port_id": "COM7", "gen": "G1", "kind": "serial",
                                   "msg": "已连接 COM7@115200"}}]
    assert M.tool_connect_serial(URL, "COM7") == "已连接 COM7@115200（port_id=COM7）"
    assert backend.queries[0][1] == {"port_id": "COM7", "gen": "G1"}


def test_contrast_posting_once_mistakes_connecting_for_connected(backend, monkeypatch):
    """对照：换回「只发一次建连请求、拿到什么回什么」的旧写法——同一个场景（建连还没完成）
    就报了「已连接」。上面「问到结果才回」在这里必红。"""
    monkeypatch.setattr(M, "_connect_wait_result",
                        lambda url, body: M._post(url, "/api/connect", body))
    backend.results = [PENDING, PENDING, UP]
    out = M.tool_connect_ssh(URL, "h", "u", password="p")
    assert "已连接" in out and backend.queries == [], "旧写法：一次都没查，就把「连接中」当成了"


def test_connect_ssh_reports_why_the_build_failed(backend):
    backend.results = [DOWN]
    assert M.tool_connect_ssh(URL, "h", "u", password="p") == "SSH 连接失败: 认证失败：用户名或密码/密钥错误"
    assert backend.cancelled == []


def test_a_refusal_on_the_spot_is_answered_without_polling(backend):
    backend.refusal = {"ok": False, "err": "COM7 正在连接中，请稍候"}
    assert M.tool_connect_serial(URL, "COM7") == "连接失败: COM7 正在连接中，请稍候"
    assert backend.queries == [] and backend.cancelled == []


# ---------------------------------------------------------------- 等不到：取消那次建连
def test_connect_ssh_gives_up_after_the_wait_and_cancels_the_build(backend):
    backend.results = [PENDING]
    out = M.tool_connect_ssh(URL, "h", "u", password="p")
    assert "SSH 连接失败" in out and "超时" in out
    assert len(backend.cancelled) == 1
    assert backend.cancelled[0] == backend.posts[0][1]["conn_token"], "取消的就是自己发起的那一次"
    assert backend.clock.now - 1000.0 >= M._CONNECT_WAIT, "等满了上限才放弃"
    assert len(backend.queries) > 2


def test_connect_ssh_fails_when_the_result_record_is_gone(backend):
    backend.results = [GONE]
    out = M.tool_connect_ssh(URL, "h", "u", password="p")
    assert "SSH 连接失败: 查不到这次建连的结果" in out
    assert len(backend.cancelled) == 1, "查不到不等于没建成：照旧取消"


def test_connect_ssh_cancels_the_build_when_the_query_cannot_get_through(backend):
    """查到一半后端通信断了：异常照抛给主循环，走之前先把建连取消——不留会话。"""
    backend.results = [PENDING]
    backend.query_errors = [None, urllib.error.URLError("down")]
    with pytest.raises(urllib.error.URLError):
        M.tool_connect_ssh(URL, "h", "u", password="p")
    assert len(backend.cancelled) == 1


def test_connect_ssh_cancels_the_build_when_the_request_itself_cannot_get_through(backend, monkeypatch):
    """发起建连的请求就没拿到回话（HTTP 超时、断连）：后端可能已经受理并起了建连线程——
    异常照抛给主循环，走之前照样取消。不取消的话它随后建成，设备上多一条没人用的会话。"""
    def post(url, path, body, timeout=30):
        if path == "/api/connect":
            backend.posts.append((path, body, timeout))
            raise TimeoutError("timed out")
        return backend.post(url, path, body, timeout)

    monkeypatch.setattr(M, "_post", post)
    with pytest.raises(TimeoutError):
        M.tool_connect_ssh(URL, "h", "u", password="p")
    assert backend.cancelled == [backend.posts[0][1]["conn_token"]], "取消的就是没拿到回话的那一次"
    assert backend.queries == [], "没拿到「连接中」，没有结果可查"
    # 对照：发起请求挪回 try 之外——同样的超时，那次建连没人取消
    src = inspect.getsource(M._connect_wait_result)
    inside = ('    settled = False\n    try:\n'
              '        # 发起请求也在 try 里：它超时、断连时后端可能已经受理并起了建连线程，同样要取消\n'
              '        j = _post(url, "/api/connect", dict(body, conn_token=token), timeout=_CONNECT_HTTP)\n')
    assert inside in src, "变异没有命中"
    outside = ('    j = _post(url, "/api/connect", dict(body, conn_token=token), timeout=_CONNECT_HTTP)\n'
               '    settled = False\n    try:\n')
    ns = dict(M.__dict__)
    exec(compile(src.replace(inside, outside), "<mutant>", "exec"), ns)
    monkeypatch.setattr(M, "_connect_wait_result", ns["_connect_wait_result"])
    backend.posts.clear()
    backend.cancelled.clear()
    with pytest.raises(TimeoutError):
        M.tool_connect_ssh(URL, "h", "u", password="p")
    assert backend.cancelled == [], "变异体：发起请求失败时那次建连没人取消"


def test_contrast_without_the_cancel_a_timed_out_build_is_left_behind(backend, monkeypatch):
    """对照：把「没等到结果就取消」拆掉（内存里改一份源码，不动真文件）——同样超时，那次建连
    没人取消。上面几条的「取消了」不是恒真。"""
    backend.results = [PENDING]
    src = inspect.getsource(M._connect_wait_result)
    assert "if not settled:" in src, "变异没有命中"
    ns = dict(M.__dict__)
    exec(compile(src.replace("if not settled:", "if False:"), "<mutant>", "exec"), ns)
    monkeypatch.setattr(M, "_connect_wait_result", ns["_connect_wait_result"])
    out = M.tool_connect_ssh(URL, "h", "u", password="p")
    assert "超时" in out and backend.cancelled == [], "变异体：超时后那次建连没人取消"


# ---------------------------------------------------------------- 查结果时 4xx 也把响应体交回来
def test_get_status_hands_back_the_json_body_of_a_4xx(monkeypatch):
    err = urllib.error.HTTPError(URL + "/api/connect/result", 404, "Not Found", {},
                                 io.BytesIO(b'{"ok": false, "err": "no record"}'))

    def fail(req, timeout=None):
        raise err

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    assert M._get_status(URL, "/api/connect/result", {"port_id": "p", "gen": "g"}) == {"ok": False, "err": "no record"}


def test_get_status_sends_the_query_with_the_self_mark(monkeypatch):
    seen = {}

    class _Resp:
        def read(self):
            return b'{"ok": true}'

    def ok(req, timeout=None):
        seen.update(url=req.full_url, timeout=timeout)
        return _Resp()

    monkeypatch.setattr(urllib.request, "urlopen", ok)
    assert M._get_status(URL, "/api/connect/result", {"port_id": "p", "gen": "g"}, timeout=7) == {"ok": True}
    assert "/api/connect/result?port_id=p&gen=g" in seen["url"] and seen["timeout"] == 7


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
