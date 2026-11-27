# -*- coding: utf-8 -*-
"""AI 浏览器离屏拦截的用例（2026-11-27 用户令）。

用户原话：「绝对禁止，AI 浏览器作用不就是你操作同时，让用户能直观感受到嘛，
务必在源码内禁止掉，必须让用户看得到」。

起因：AI 用 `position:fixed; left:-9999px` 造验证容器，eval 全成功、用户屏幕上
什么都没发生——AI 的「已验证」无法被复核。

**判据是结果不是写法**（2026-11-27 评审 P1-4 后的方向）：eval 之后比对 DOM，
看本次新建的元素有没有真的看不见。正则拦写法的方案已废弃——它拦不住
`el.hidden=true` / `display:none` / `scale(0)`，还会误伤 `marginLeft:'-200px'`
和 `chart.options.opacity=0`。这里直接测那段检测 JS 本身的行为。
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("FC_TEST_CHILD", "1")

import src.ai_browser as ab      # noqa: E402


def _raw_eval():
    """取 @_op 未包装的原函数（装饰器要 Flask 请求上下文）。"""
    return getattr(ab._eval_api, "__wrapped__", ab._eval_api)


def test_snapshot_and_detect_scripts_exist():
    """基线快照与比对脚本必须都在，且都带异常兜底（页面随时可能抛）。"""
    assert "new Set(document.querySelectorAll" in ab._DOM_SNAPSHOT_JS
    assert "__aibrBefore" in ab._DOM_SNAPSHOT_JS
    assert "__aibrBefore" in ab._DOM_OFFSCREEN_JS
    for js in (ab._DOM_SNAPSHOT_JS, ab._DOM_OFFSCREEN_JS):
        assert "try" in js and "catch" in js, "脚本要有兜底，页面异常时不能炸"


def test_detect_covers_hide_methods():
    """检测脚本必须覆盖三家：display:none / visibility:hidden / opacity:0 / 负坐标。"""
    js = ab._DOM_OFFSCREEN_JS
    for needle in ("display", "visibility", "opacity",
                   "getBoundingClientRect", "right <= 0", "bottom <= 0"):
        assert needle in js, "检测脚本漏了 %s" % needle
    # 关键：只看**本次新建**的元素，老的不管
    assert "before.has(e)" in js, "没有跳过老元素，会把页面原有隐藏元素也报上来"


def test_offscreen_after_parses_and_formats(monkeypatch):
    """`_offscreen_after` 把 JS 返回的 JSON 变成中文描述。"""
    bad = [{"tag": "DIV", "cls": "probe", "x": -9999, "y": 0, "w": 650,
            "h": 800, "why": "moved offscreen"}]
    monkeypatch.setattr(ab._cdp, "eval_on",
                        lambda cs, js, max_len=4000: json.dumps(bad))
    out = ab._offscreen_after(None)
    assert "DIV" in out and "probe" in out and "-9999" in out


def test_offscreen_after_clean_returns_empty(monkeypatch):
    monkeypatch.setattr(ab._cdp, "eval_on", lambda cs, js, max_len=4000: "[]")
    assert ab._offscreen_after(None) == ""


def test_offscreen_after_survives_bad_output(monkeypatch):
    """页面返回空串 / 非 JSON 时不能抛（否则一次 eval 失败变成工具崩）。"""
    for junk in ("", "not json", "null"):
        monkeypatch.setattr(ab._cdp, "eval_on",
                            lambda cs, js, max_len=4000, _j=junk: _j)
        assert ab._offscreen_after(None) == ""


def test_eval_takes_snapshot_before_and_checks_after(monkeypatch):
    """顺序必须是「先打基线、再执行、最后比对」。顺序反了就测不出新建元素。"""
    calls = []

    def fake_eval(cs, js, max_len=4000):
        if js is ab._DOM_SNAPSHOT_JS:
            calls.append("snapshot")
        elif js is ab._DOM_OFFSCREEN_JS:
            calls.append("check")
        else:
            calls.append("expr")
        return "[]" if js is ab._DOM_OFFSCREEN_JS else "ok"

    monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
    monkeypatch.setattr(ab, "_ui", lambda *a, **k: None)
    _raw_eval()(None, {"expression": "1+1"})
    assert calls == ["snapshot", "expr", "check"], "顺序错了：%r" % calls


def test_eval_raises_when_new_element_hidden(monkeypatch):
    """新建元素不可见 → 报错，且报错里写清理由与改法。"""
    bad = [{"tag": "DIV", "cls": "probe", "x": 0, "y": 0, "w": 10,
            "h": 10, "why": "display:none"}]

    def fake_eval(cs, js, max_len=4000):
        return json.dumps(bad) if js is ab._DOM_OFFSCREEN_JS else "ok"

    monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
    monkeypatch.setattr(ab, "_ui", lambda *a, **k: None)
    with pytest.raises(ab.AiBrowserError) as ei:
        _raw_eval()(None, {"expression": "1+1"})
    msg = str(ei.value)
    assert "用户令" in msg and "能看见" in msg


def test_no_regex_blacklist_remains():
    """旧的「拦写法」正则不能回来（评审 P1-4 已证明两头都不可靠）。"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "src", "ai_browser.py"), encoding="utf-8").read()
    assert "_OFFSCREEN_PAT" not in src, "拦写法的正则还在"
    assert "_reject_offscreen" not in src, "事后检测取代了事前拦截，旧函数该删了"
