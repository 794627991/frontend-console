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
    """落点判据收敛成一份（editor 与日志查看器共用同一个 `_dropZoneOf`）。

    旧实现三处各写一套选择器，其中一处写成不存在的 `.dv-open-pane`，
    于是「拖入右边打开文件区」仍被 claude 抢成附件。
    全盘模块化阶段 3：判据迁入 core/util.js，以 `_dropZoneOf`（别名导出
    `fcDropZoneOf`）供各处 import，不再挂 window。
    """
    found = []
    for base in ("web/js",):
        for r, _ds, fs in os.walk(os.path.join(ROOT, base)):
            for f in fs:
                if not f.endswith(".js"):
                    continue
                txt = _read(os.path.relpath(os.path.join(r, f), ROOT))
                if "fcDropZoneOf" in txt or "_dropZoneOf" in txt:
                    found.append((os.path.relpath(os.path.join(r, f), ROOT), txt))
    assert found, "找不到 _dropZoneOf——判据被拆回各处了"
    # 定义必须唯一：函数声明只出现在一个文件；且不再挂 window
    defs = [(p, t) for p, t in found if re.search(r"^\s*function _dropZoneOf\s*\(", t, re.M)]
    assert len(defs) == 1, "_dropZoneOf 被定义了 %d 次：%s" % (
        len(defs), [p for p, _ in defs])
    assert not [(p, t) for p, t in found if re.search(r"window\.(fcDropZoneOf|_dropZoneOf)\s*=", t)], \
        "落点判据不许再挂 window（经 import 取用）"
    # 真实类名必须在**判据用的选择器常量 / 函数体里**（a706 点过：原先断言取
    # 整个文件，注释里提到也算数，等于什么都没钉）。真实值在 editor.js 的
    # `DOC_DROP_SEL` 里，`_dropZoneOf` 直接用它。
    pred = defs[0][1]
    m = re.search(r"const DOC_DROP_SEL\s*=[\s\S]{0,600}?;", pred)
    body = (m.group(0) if m else "") + \
        (re.search(r"function _dropZoneOf\([\s\S]{0,1600}?\n\}", pred).group(0)
         if re.search(r"function _dropZoneOf\([\s\S]{0,1600}?\n\}", pred) else "")
    assert body, "找不到 DOC_DROP_SEL / _dropZoneOf"
    code_only = "\n".join(line for line in body.splitlines()
                          if not line.lstrip().startswith("//"))
    assert "hg-docopen-msgs" in code_only or "hg-docopen-pane" in code_only, \
        "落点判据里没有真实类名 hg-docopen-msgs / hg-docopen-pane"
    assert ".dv-open-pane" not in code_only, \
        "落点判据还在用不存在的 .dv-open-pane"
    assert "DOC_DROP_SEL" in pred, "_dropZoneOf 没有用统一的选择器常量"


def test_cdp_allowlist_only_ai_browser():
    """`devtools_cdp` 的调用方白名单只留 `ai_browser`（12.6 铁律）。

    加回 mcp_server 就等于把「AI 直接操作工具本体」的口子开回来。
    """
    src = _read("src/harness/devtools_cdp.py")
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
        txt = _read("web/js/doc/view/%s.js" % name)
        assert re.search(r"^\s{4}zoom\s*\(", txt, re.M), \
            "doc/view/%s.js 缺少 zoom()" % name
    xlsx = _read("web/js/doc/view/xlsx.js")
    assert "setZoomScale" in xlsx, "xlsx 的缩放要用真实接口 setZoomScale"
    assert not re.search(r"\bc\.setZoom\s*\(", xlsx), \
        "xlsx 还在调不存在的 controller.setZoom"


def test_pptx_text_comes_from_vendor_index_not_dom():
    """pptx 的 units 必须来自 library 的文本索引，不能读 DOM（a706 评审 B3）。

    列表模式只有视口附近的幻灯片挂载了内容，读 `innerText` 拿不到首屏之外的
    文本。回退成 DOM 取文本必须变红。
    """
    txt = _read("web/js/doc/view/pptx.js")
    assert "getTextIndex" in txt, "pptx 没有用 vendor 的 getTextIndex 取文本"
    code = "\n".join(l for l in txt.splitlines()
                     if not l.lstrip().startswith("//"))
    assert "innerText" not in code, \
        "pptx 仍在读 DOM 的 innerText 取文本（首屏之外必然为空）"
    # 形状锚点不能假报成功
    assert "loc.shape" in txt, "pptx 的 probe 没有区分形状级锚点"


def test_report_view_checks_active_tab():
    """`_reportView` 必须只由激活标签上报（a706 评审 P2）。

    多标签时非激活的那个也会跑 _updatePos，谁最后防抖到期谁覆盖全局视图
    状态——get_view 会随机返回用户没在看的文档。
    """
    txt = _read("web/js/doc/view/core.js")
    m = re.search(r"\n  _reportView\(\)\s*\{", txt)
    assert m, "找不到 _reportView 的定义"
    seg = txt[m.start():m.start() + 1400]
    assert "_active === false" in seg, \
        "_reportView 没检查 _active，非激活标签会覆盖 get_view"


def test_load_into_guards_reentry():
    """`_loadInto` 要防重入（a706 评审 P2）：`_loaded` 在 await 前置位
    却防不住并发，两个调用方会 mount 两次、先完成的实例泄漏。"""
    txt = _read("web/js/doc/view/harness-pane.js")
    i = txt.find("async function _loadInto")
    assert i > 0
    seg = txt[i:i + 2600]
    assert "_loadP" in seg, "_loadInto 缺少在途 Promise 去重（_loadP）"


def test_restore_keeps_tid():
    """切回会话恢复要按原 tid 重建（a706 评审 P2）：按 1..n 重新编号会让
    保存的 activeTid 对不上，激活到别的标签。"""
    txt = _read("web/js/doc/view/harness-pane.js")
    i = txt.find("export function restoreForSession")
    assert i > 0
    seg = txt[i:i + 1800]
    assert "u.tid" in seg, "restoreForSession 没用保存的 tid"
    assert "DOCU_PREFIX + (i + 1) + '__'" not in seg, \
        "restoreForSession 仍在按下标重新编号"


def test_late_highlight_not_gated_by_seq():
    """迟到高亮不能因 `seq == null` 被丢弃（a706 评审 B7）。

    `show_in_viewer` 的 schema 没有 `seq`，AI 正常调用时它是 null。原来
    `if (seq == null) this._lateRanges = null` 把正常路径的高亮全丢了。
    """
    txt = _read("web/js/doc/view/core.js")
    m = re.search(r"\n  reveal\(targets, note, seq\)\s*\{", txt)
    assert m, "找不到 reveal 的定义"
    seg = txt[m.start():m.start() + 4000]
    code = "\n".join(l for l in seg.splitlines()
                     if not l.lstrip().startswith("//"))
    assert "seq == null" not in code, \
        "reveal 仍按 seq == null 清 _lateRanges（正常路径的迟到高亮会丢）"
    assert "_lateTimer" in code, "reveal 没有 _lateTimer 兜底清理"


def test_agent_open_keeps_pane_after_turn():
    """AI 打开的文档回合结束后保留（2026-11-26 用户拍板 / a706 评审 B4）。

    `_subEnd` 的规则是 `!_sub.manual` 就 `display:none`。AI 打开时必须把
    `manual` 置真，否则「弹出来一会又收回去」。"""
    txt = _read("web/js/doc/view/harness-pane.js")
    for fn in ("agentOpen", "agentShow"):
        i = txt.find("export async function " + fn)
        assert i > 0, "找不到 %s" % fn
        seg = txt[i:i + 1200]
        code = "\n".join(l for l in seg.splitlines()
                         if not l.lstrip().startswith("//"))
        assert "manual = true" in code, \
            "%s 没把 _sub.manual 置真，回合结束面板会被收回" % fn


def test_docx_render_opts_page_and_tabs():
    """docx 的分页与制表位选项组合不能回退（2026-11-27 用户实测两次）。

    · `ignoreLastRenderedPageBreak: true` → 22 页的文档合成 1 页（没页码）。
    · `experimental: true` → 制表位 span 被写内联 `word-spacing: 393pt`
      （计算值 524px），再叠上段落的 justify，目录整行被拉开（用户图 2）。
    两者互不影响，必须都是 false——与主界面 office-viewer 一致。
    """
    txt = _read("web/js/doc/view/docx.js")
    i = txt.find("const RENDER_OPTS")
    assert i > 0
    seg = txt[i:i + 2200]
    code = "\n".join(l for l in seg.splitlines()
                     if not l.lstrip().startswith("//"))
    assert "ignoreLastRenderedPageBreak: false" in code, \
        "docx 的 ignoreLastRenderedPageBreak 必须是 false，否则整篇合成一页"
    assert "experimental: false" in code, \
        "docx 的 experimental 必须是 false，否则目录的制表位 word-spacing 会把行撑开"
    assert "experimental: true" not in code


def test_position_uses_scroll_viewport():
    """位置提示要用**滚动视口**的中线（2026-11-27 用户实测：翻页时页码不变）。

    pptx 旧码用 `host.getBoundingClientRect()`——那是整个内容的高度，中线
    恒落在全部幻灯片正中，23 张永远显示第 12 张。pdf 旧码读
    `pagesEl.scrollTop`，而 pagesEl 自己不滚（滚的是 .dv-body），恒为 0。
    """
    for name in ("pptx", "pdf", "docx"):
        txt = _read("web/js/doc/view/%s.js" % name)
        assert "function scrollParent" in txt, \
            "doc/view/%s.js 缺少 scrollParent（位置计算要用滚动祖先）" % name
    pptx = _read("web/js/doc/view/pptx.js")
    i = pptx.find("position() {")
    seg = pptx[i:i + 1600]
    code = "\n".join(l for l in seg.splitlines()
                     if not l.lstrip().startswith("//"))
    assert "scrollParent(host)" in code, \
        "pptx 的 position 仍用宿主矩形算中线（23 张会恒显示第 12 张）"


def test_xlsx_no_ctrl_wheel_zoom():
    """xlsx 不接 Ctrl+滚轮（2026-11-27 用户令）。

    「excel 的 ctrl+鼠标滚轮，导致直接显示异常 … excel 的 ctrl+鼠标滚轮去掉！」
    """
    core = _read("web/js/doc/view/core.js")
    i = core.find("this._onWheel = (e) => {")
    assert i > 0
    seg = core[i:i + 900]
    assert "xlsx" in seg, "core 的 wheel 处理没有排除 xlsx"
    ov = _read("web/js/doc/office-viewer.js")
    j = ov.find("function _ovEngineBindZoom")
    assert j > 0
    seg2 = ov[j:j + 1200]
    assert "kind === 'excel'" in seg2, "主界面的引擎缩放没有排除 excel"


def test_xlsx_refetches_controller_per_sheet():
    """xlsx 每张表都要现取 controller（2026-11-27 真机实测）。

    `getController()` 每次返回**不同对象**，切表后旧对象的 activeSheetIndex
    恒为旧值、getCellDisplayValue 永远读旧表——7 张表全读到同一张的内容。
    """
    txt = _read("web/js/doc/view/xlsx.js")
    i = txt.find("const buildUnits = async () => {")
    assert i > 0
    seg = txt[i:i + 3200]
    # **按剔除注释后的代码数**（2026-11-30 评审 P3）：原来数的是含注释的
    # `seg`，注释里写一句「ctrl()」就能让计数过关。
    code = "\n".join(l for l in seg.splitlines()
                     if not l.lstrip().startswith("//"))
    assert code.count("ctrl()") >= 3, \
        "buildUnits 里 ctrl() 调用次数过少——多半又只取了一次快照"


def test_xlsx_keeps_default_toolbar_for_sheet_tabs():
    """xlsx **不能**关 `showDefaultToolbar`（2026-11-27 用户事故）。

    vendor 的 `DefaultToolbar` 里装着 sheet 选项卡（`tabs.length > 1` 时渲染
    SegmentedControl）以及缩放/下载按钮。关掉它 = 多表工作簿无法切页，
    主界面与 AI 面板同时失效。实测：关掉后连 BUTTON 都找不到；
    打开后 4 个 sheet 按钮可点，点击能把 activeSheetIndex 从 0 切到 2。
    """
    txt = _read("web/js/doc/office-engine.js")
    i = txt.find("const viewer = mod.createXlsxViewer")
    assert i > 0
    seg = txt[i:i + 1800]
    code = "\n".join(l for l in seg.splitlines()
                     if not l.lstrip().startswith("//"))
    assert "showDefaultToolbar: false" not in code, \
        "xlsx 关了 showDefaultToolbar，sheet 选项卡会一起消失（多表无法切页）"


def test_ppt_main_page_binds_real_scroller():
    """主界面 PPT 页码要挂到**真正能滚的元素**上（2026-11-27 用户实测）。

    `.office-body` 是 `overflow: hidden`（实测 sh === ch === 665），滚动的是
    引擎插进来的 `.ov-engine-host`（sh=11237）。原来监听 body 收不到 scroll，
    页码恒显示第 1 页。
    """
    txt = _read("web/js/doc/office-viewer.js")
    i = txt.find("function _ovPptBindPage")
    assert i > 0
    seg = txt[i:i + 3200]
    code = "\n".join(l for l in seg.splitlines()
                     if not l.lstrip().startswith("//"))
    assert "findScroller" in code, "没有找真正能滚的容器"
    assert "body.addEventListener('scroll'" not in code, \
        "仍在给 .office-body 挂 scroll（它是 overflow:hidden，收不到事件）"
    assert "addEventListener('scroll'" in code, "没有任何 scroll 监听"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))

def test_in_page_anchor_clicks_are_not_swallowed():
    """文档内锚点（`href="#_Toc…"`）的点击必须放给浏览器（2026-12-04 用户实锤）。

    Word 目录条目就是这种链接，书签由 docx-preview 渲染成 `<span id="_Toc…">`。
    全局链接拦截（init.js，捕获阶段）原来一律 preventDefault + stopPropagation
    → 目录条目全成死链，面板和主界面两份 docx 用的是同一个库、同时坏。
    纯锚点不出网、只在本文档内滚动，没有「把工具导航到错误页」的风险。
    """
    txt = _read("web/js/init.js")
    i = txt.find("全局链接导航拦截")
    assert i > 0, "init.js 的全局链接拦截段没了"
    seg = txt[i:i + 1800]
    code = "\n".join(l for l in seg.splitlines() if not l.lstrip().startswith("//"))
    m = re.search(r"if\s*\(\s*href\.charAt\(0\)\s*===\s*'#'[^\n]*\)\s*return;", code)
    assert m, ("全局链接拦截没有放行纯锚点——Word 目录点不动了。"
               "它必须出现在 preventDefault 之前")
    assert m.start() < code.find("preventDefault"), (
        "放行锚点的 if 写在 preventDefault 之后：那时点击已经被吞掉了")

    # 佐证锚点确实存在：docx-preview 把 bookmarkStart 渲染成带 id 的 span
    # （库的 renderBookmarkStart 实现），主界面靠它解析 TOC 跳转目标。
    lib = _read("vendor/docx-preview/docx-preview.min.js")
    assert "renderBookmarkStart" in lib, "docx-preview 换库了：先复测目录跳转"
