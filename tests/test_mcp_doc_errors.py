# -*- coding: utf-8 -*-
"""MCP 文档工具的错误透传（a706 评审第八节第 6 项）。

评审原话：文档工具被 `@_dt_wrap` 包着，`except Exception` 先把 `HTTPError`
截住，返回「失败：未知错误 HTTPError()」，`_doc()` 里读 `err` 的分支不可达。
AI 拿不到「文件不存在」「无法识别位置」「面板没有响应」里的任何一个。

这里用一个**假 urlopen** 造出真实的 `HTTPError`（带响应体），断言 AI 侧
拿到的是后端写的中文 `err`，而不是异常类名。
"""
import io
import os
import sys
import urllib.error

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.harness.mcp_server as m        # noqa: E402


class _FakeResp(object):
    def __init__(self, payload):
        self._b = payload.encode("utf-8")

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(status, body):
    return urllib.error.HTTPError(
        "http://x/api/doc/open", status, "Bad Request", {},
        io.BytesIO(body.encode("utf-8")))


def _patch(monkeypatch, exc):
    def fake_urlopen(req, timeout=None):
        raise exc
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)


TOOLS = [
    ("open_document", lambda: m.tool_open_document("http://x", {"path": "D:\\a.docx"})),
    ("show_in_viewer", lambda: m.tool_show_in_viewer(
        "http://x", {"targets": [{"anchor": "p:3"}]})),
    ("search_document", lambda: m.tool_search_document(
        "http://x", {"path": "D:\\a.docx", "query": "x"})),
    ("read_document", lambda: m.tool_read_document("http://x", {"anchor": "p:3"})),
    ("get_view", lambda: m.tool_get_view("http://x", {})),
]


@pytest.mark.parametrize("name,fn", TOOLS, ids=[t[0] for t in TOOLS])
def test_http_error_message_reaches_ai(monkeypatch, name, fn):
    """六个工具里覆盖到的五个（doc_tools_status 走另一个端点）都要把
    后端的中文 err 原样交给 AI。"""
    _patch(monkeypatch, _http_error(
        400, '{"ok": false, "code": "not_found", "err": "文件不存在：D:\\\\a.docx"}'))
    out = fn()
    assert out.startswith("失败："), out
    assert "文件不存在" in out, "AI 拿不到后端的中文原因（评审 B5）"
    assert "HTTPError" not in out, "异常类名泄漏到工具返回值"


def test_http_error_without_json_body_still_readable(monkeypatch):
    """响应体不是 JSON 时退回原文，且仍带状态码兜底。"""
    _patch(monkeypatch, _http_error(504, "Gateway Timeout"))
    out = m.tool_read_document("http://x", {"anchor": "p:3"})
    assert out.startswith("失败：") and "Gateway Timeout" in out


def test_ok_false_returns_backend_reason(monkeypatch):
    """后端回 200 但 ok=false（超时这类）也要把 err 交出去。"""
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda req, timeout=None: _FakeResp(
                            '{"ok": false, "err": "文档面板没有响应。请确认 AI 会话页处于打开状态"}'))
    out = m.tool_open_document("http://x", {"path": "D:\\a.docx"})
    assert "文档面板没有响应" in out


# ---------------- 参数限制（评审 B5：path / anchor 原先没上限）----------------

def test_oversized_path_rejected():
    out = m.tool_open_document("http://x", {"path": "D:\\" + "a" * 5000 + ".docx"})
    assert "过长" in out and "path" in out


def test_oversized_anchor_rejected():
    out = m.tool_read_document("http://x", {"anchor": "D:\\a.docx#" + "p:" + "1" * 6000})
    assert "过长" in out


def test_show_in_viewer_drops_undeclared_seq(monkeypatch):
    """`seq` 是 schema 没声明的暗道——不转发（评审 B5）。"""
    seen = {}

    def fake_urlopen(req, timeout=None):
        import json
        seen.update(json.loads(req.data.decode("utf-8")))
        return _FakeResp('{"ok": true, "text": "Opened"}')
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    m.tool_show_in_viewer("http://x", {"targets": [{"anchor": "p:3"}], "seq": 7})
    assert "seq" not in seen


def test_read_document_absolutizes_relative_path(monkeypatch):
    """`read_document("docs/a.docx#p:3")` 的路径部分要按本进程 cwd 补全。"""
    seen = {}

    def fake_urlopen(req, timeout=None):
        import json
        seen.update(json.loads(req.data.decode("utf-8")))
        return _FakeResp('{"ok": true, "text": "x"}')
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    m.tool_read_document("http://x", {"anchor": "docs/a.docx#p:3"})
    assert os.path.isabs(seen["anchor"].split("#")[0])
    assert seen["anchor"].endswith("#p:3")


def test_read_document_keeps_bare_anchor(monkeypatch):
    """纯位置锚点（p:14）不是路径，原样传（后端按当前视图解析）。"""
    seen = {}

    def fake_urlopen(req, timeout=None):
        import json
        seen.update(json.loads(req.data.decode("utf-8")))
        return _FakeResp('{"ok": true, "text": "x"}')
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    m.tool_read_document("http://x", {"anchor": "p:14"})
    assert seen["anchor"] == "p:14"


def test_mcp_does_not_import_devtools_cdp():
    """MCP 进程不碰 CDP（a706 评审 P3）：`DevtoolsError` 是本地占位类。"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "src", "harness", "mcp_server.py"), encoding="utf-8").read()
    assert "from src.harness.devtools_cdp import" not in src
    assert "from devtools_cdp import" not in src


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
