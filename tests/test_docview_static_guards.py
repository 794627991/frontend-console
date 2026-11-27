# -*- coding: utf-8 -*-
"""文档预览链路的静态守卫（2026-11-27，a704 评审 B9）。

评审说文档 12.3 自述「15 个 bug 都已修，带回归测试」，但逐条对照只有 3.5 条
真有测试。前端渲染器的行为没法在 pytest 里跑（要 DOM + pdf.js + wasm），
但**修法本身**是可以静态钉住的——回退成旧写法就会红。这里钉四条：

1. `docview.css` 的 `[hidden] { display: none !important; }` 兜底还在
   （bug：横幅关不掉、缩放按钮点了没反应）
2. `window.fcDropZoneOf` 的落点判据只有一份，且用的是真实类名
   （bug：写错类名 → 右侧拖入仍被当附件）
3. `devtools_cdp` 的调用方白名单只留 `ai_browser`
   （bug：`target="app"` 直连工具本体）
4. 四个渲染器都实现了 `zoom()`，且 xlsx 用的是真实接口名 `setZoomScale`
   （bug：Ctrl+滚轮完全无反应）
"""
import io
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _read(rel):
    p = os.path.join(ROOT, rel)
    with io.open(p, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def test_hidden_attribute_baseline_still_exists():
    """`[hidden]` 必须被 `display: none !important` 兜底。

    HTML 的 hidden 属性只设 `display: none`，作者样式表里的 `display: flex`
    优先级更高——去掉这行，「文件已在磁盘上更改」横幅就再也关不掉。
    """
    css = _read("web/style/docview.css")
    m = re.search(r"\[hidden\]\s*\{[^}]*display\s*:\s*none\s*!important", css)
    assert m, "docview.css 里的 [hidden] { display: none !important; } 兜底被删了"


def test_drop_zone_predicate_has_one_definition_and_real_class_names():
    """落点判据收敛成 `window.fcDropZoneOf` 一份。

    旧实现三处各写一套选择器，其中一处写成不存在的 `.dv-open-pane`，
    于是「拖入右边打开文件区」仍被 claude 抢成附件。
    """
    found = []
    for base in ("web/js",):
        for r, _ds, fs in os.walk(os.path.join(ROOT, base)):
            for f in fs:
                if not f.endswith(".js"):
                    continue
                txt = _read(os.path.relpath(os.path.join(r, f), ROOT))
                if "fcDropZoneOf" in txt:
                    found.append((os.path.relpath(os.path.join(r, f), ROOT), txt))
    assert found, "找不到 fcDropZoneOf——判据被拆回各处了"
    # 定义必须唯一（`window.fcDropZoneOf =` 只出现一次）
    defs = [(p, t) for p, t in found if re.search(r"window\.fcDropZoneOf\s*=", t)]
    assert len(defs) == 1, "fcDropZoneOf 被定义了 %d 次：%s" % (
        len(defs), [p for p, _ in defs])
    # 真实类名必须在判据里（写错的 .dv-open-pane 不该再出现**在代码里**；
    # 注释里提到它是「别再写成它」的背景说明，不算）
    pred = defs[0][1]
    assert "hg-docopen-msgs" in pred or "hg-docopen-pane" in pred, \
        "fcDropZoneOf 里没有真实类名 hg-docopen-msgs / hg-docopen-pane"
    code_only = "\n".join(line for line in pred.splitlines()
                          if not line.lstrip().startswith("//"))
    assert ".dv-open-pane" not in code_only, \
        "fcDropZoneOf 的代码还在用不存在的 .dv-open-pane"


def test_cdp_allowlist_only_ai_browser():
    """`devtools_cdp` 的调用方白名单只留 `ai_browser`（12.6 铁律）。

    加回 mcp_server 就等于把「AI 直接操作工具本体」的口子开回来。
    """
    src = _read("src/devtools_cdp.py")
    m = re.search(r"_ALLOWED_CALLERS\s*=\s*\(([^)]*)\)", src)
    assert m, "找不到 _ALLOWED_CALLERS"
    names = re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))
    assert names == ["ai_browser"], \
        "_ALLOWED_CALLERS 只允许 ['ai_browser']，实际是 %s" % (names,)


def test_all_renderers_implement_zoom():
    """四个渲染器都要有 zoom()，xlsx 用真实接口名 setZoomScale。

    用户实测「ctrl+滚轮完全没效果」：docx/pptx 当时压根没有 zoom()，
    xlsx 调的是不存在的 controller.setZoom。
    """
    for name, kind in (("docx", "docx"), ("pdf", "pdf"), ("xlsx", "xlsx"), ("pptx", "pptx")):
        txt = _read("web/js/docview/%s.js" % name)
        assert re.search(r"^\s{4}zoom\s*\(", txt, re.M), \
            "docview/%s.js 缺少 zoom()" % name
    xlsx = _read("web/js/docview/xlsx.js")
    assert "setZoomScale" in xlsx, "xlsx 的缩放要用真实接口 setZoomScale"
    assert not re.search(r"\bc\.setZoom\s*\(", xlsx), \
        "xlsx 还在调不存在的 controller.setZoom"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
