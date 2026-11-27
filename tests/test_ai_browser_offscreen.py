# -*- coding: utf-8 -*-
"""AI 浏览器离屏拦截的用例（2026-11-27 用户令）。

用户原话：「绝对禁止，AI 浏览器作用不就是你操作同时，让用户能直观感受到嘛，
务必在源码内禁止掉，必须让用户看得到」。

起因：AI 用 `position:fixed; left:-9999px` 造验证容器，eval 全成功、用户屏幕上
什么都没发生——AI 的「已验证」无法被复核。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("FC_TEST_CHILD", "1")

from src.ai_browser import _offscreen_reason, _reject_offscreen, AiBrowserError  # noqa: E402


@pytest.mark.parametrize("expr", [
    "box.style.cssText='position:fixed;left:-9999px;top:0;'",
    'el.style.left = "-9999px"',
    "d.style.top=-99999",
    "el.style.transform='translateX(-9999px)'",
    "x.style.marginLeft='-2000px'",
    "x.style.marginLeft = '-2000px'",
    "e.style.right = -12000",
    "o = {left: -9999, top: 0}",
    "s.style.visibility='hidden'",
    "s.style.opacity = 0",
    "s.style.opacity='0.0'",
])
def test_offscreen_is_detected(expr):
    assert _offscreen_reason(expr), "没识别出离屏写法：%r" % expr
    with pytest.raises(AiBrowserError) as ei:
        _reject_offscreen(expr)
    msg = str(ei.value)
    assert "用户令" in msg and "能看见" in msg, "报错要讲清为什么、怎么改"


@pytest.mark.parametrize("expr", [
    "document.querySelector('.office-body').clientWidth",
    "const mid = br.top + box.clientHeight/2",
    "el.style.left = '12px'",
    "el.style.opacity = 1",
    "el.style.top = 40",
    "const t = el.getBoundingClientRect().left - 5",
    "el.offsetWidth - 24",
    "fetch('/api/doc/stat?path=' + encodeURIComponent(p))",
])
def test_normal_probes_pass(expr):
    assert _offscreen_reason(expr) == "", "正常探测被误拦：%r" % expr
    _reject_offscreen(expr)     # 不抛


def test_no_bypass_switch():
    """用户令是「务必在源码内禁止掉」——不能留环境变量 / 参数开关来绕过。"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "src", "ai_browser.py"), encoding="utf-8").read()
    i = src.find("def _reject_offscreen")
    assert i > 0
    seg = src[i:i + 900]
    code = "\n".join(l for l in seg.splitlines()
                     if not l.lstrip().startswith("#"))
    for bad in ("environ", "getenv", "disable", "skip_check", "force"):
        assert bad not in code, "_reject_offscreen 里出现了绕过开关（%s）" % bad
