# -*- coding: utf-8 -*-
"""SSE 建连握手帧的契约（2026-11-27 用户实测）。

现象：代理一直在跑，侧栏徽标长期显示「未运行」。
根因：后端三条 SSE 端点建连时发的都是**命名事件** `event: hello`，而前端
只挂 `EventSource.onmessage`（默认事件）——那条信号从来没被收到过。于是
徽标只在页面加载那一刻拉一次 `/api/proxy/status`；只要那一次早了或失败了，
之后没有任何机制能把它纠正回来（`_proxy_notify()` 只在代理被本工具启停时
才发）。

修法：握手帧改成普通 `data: {"type":"hello"}`，消费方显式识别并丢弃；
另外前端补 hello 监听 + 30s 兜底轮询 + 失败退避重试。
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with io.open(os.path.join(ROOT, rel), encoding="utf-8-sig") as f:
        return f.read()


def test_no_named_hello_event_in_sse_endpoints():
    """三条 SSE 端点都不能再用 `event: hello`（命名事件，onmessage 收不到）。"""
    for rel in ("src/proxy.py", "src/server.py"):
        src = _read(rel)
        code = "\n".join(l for l in src.splitlines()
                         if not l.lstrip().startswith("#"))
        assert 'event: hello' not in code, \
            "%s 还在发命名事件 hello（前端 onmessage 收不到）" % rel


def test_hello_frame_uses_plain_data_with_type():
    """握手帧必须是普通 data 消息，且带 type=hello 供消费方识别。"""
    for rel in ("src/proxy.py", "src/server.py"):
        src = _read(rel)
        assert '"type": "hello"' in src, "%s 的握手帧没有 type 字段" % rel


def test_frontend_listens_for_hello():
    """前端必须显式监听 hello（后端改格式后仍要对得上）。"""
    txt = _read("web/js/harness/shell.js")
    assert "addEventListener('hello'" in txt, \
        "shell.js 没有监听 hello，徽标仍可能停在旧值"


def test_proxy_badge_has_fallback_poll():
    """徽标要有兜底轮询：SSE 只在启停时推，外部因素不覆盖。"""
    txt = _read("web/js/harness/shell.js")
    assert "setInterval" in txt and "hgProxyRefreshState" in txt
    assert "visibilitychange" in txt, "切回页面时没有补一次"


def test_proxy_status_failure_not_silent():
    """状态拉取失败不能静默吞掉——原来 `catch (_) {}` 让徽标一直停在旧值。"""
    txt = _read("web/js/harness/shell.js")
    i = txt.find("function hgProxyRefreshState")
    assert i > 0
    seg = txt[i:i + 2000]
    code = "\n".join(l for l in seg.splitlines()
                     if not l.lstrip().startswith("//"))
    assert "catch (_) {}" not in code, "失败仍是静默（catch (_) {}）"
    assert "状态未知" in code, "失败时应标成「状态未知」而不是假装确定"
    assert "_retry" in code, "失败后没有退避重试"


def test_sense_drops_hello_frame():
    """`/api/ai/stream` 的握手帧不能被当成业务事件分发。"""
    txt = _read("web/js/sense.js")
    assert "type === 'hello'" in txt or 'type === "hello"' in txt, \
        "sense.js 没丢弃 hello 帧，会落进业务分支"
