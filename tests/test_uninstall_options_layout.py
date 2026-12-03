# -*- coding: utf-8 -*-
"""卸载选项页（卸载向导第一页：两个「删除」勾选框）的布局守卫。

2026-12-03 用户实锤「太靠下了」：提示标签排到 134u+40u=174u，而 nsDialogs::Create 1018
建出的内层对话框只有 300×140 对话单位——最后一行被裁掉，还和主框架左下角的版本
文字叠在一起；同时说明标签占了 56u 高、文字只有两行，中间空出一大块。

300×140 这个数不是查文档抄的，是从刚打出的安装包的界面模板里读出来的
（electron/build/installer.nsh 的 customUnWelcomePage 注释有记录）：NSIS 3.0.4 默认
界面，简体中文·宋体 9pt。

这里钉三件事（只做静态解析；能不能编译由
tests/test_installer_dir_rule.py::test_uninstall_options_page_compiles 管）：
  1. 每个控件的矩形都在 300u × 140u 以内；
  2. 最下面的控件离底边至少留 4u（贴底就是压着版本文字）；
  3. 自上而下相邻的控件不上下重叠（只看横向范围有交集的）。
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NSH = os.path.join(ROOT, "electron", "build", "installer.nsh")

INNER_W, INNER_H = 300, 140          # 内层对话框，对话单位
BOTTOM_MARGIN = 4                    # 最下面的控件离底边的最小距离

_CTRL = re.compile(r"\$\{NSD_Create(\w+)\}\s+(\d+)u\s+(\d+)u\s+(\d+)u\s+(\d+)u")


def page_rects(text):
    """customUnWelcomePage 宏体里的控件矩形 [(种类, x, y, cx, cy)]，按源码顺序。
    注释行（以 ; 开头）不算——宏外有一段讲「字符串不能跨行」的注释举了带坐标的例子。"""
    a = text.index("!macro customUnWelcomePage")
    body = text[a:text.index("!macroend", a)]
    out = []
    for line in body.splitlines():
        if line.lstrip().startswith(";"):
            continue
        m = _CTRL.search(line)
        if m:
            out.append((m.group(1), int(m.group(2)), int(m.group(3)),
                        int(m.group(4)), int(m.group(5))))
    return out


def violations(rects):
    out = []
    for kind, x, y, cx, cy in rects:
        if x < 0 or y < 0 or x + cx > INNER_W or y + cy > INNER_H:
            out.append("%s (%d,%d %dx%d) 超出内层对话框 %dx%du：右边界 %d、下边界 %d"
                       % (kind, x, y, cx, cy, INNER_W, INNER_H, x + cx, y + cy))
    if rects:
        bottom = max(y + cy for _k, _x, y, _cx, cy in rects)
        if INNER_H - bottom < BOTTOM_MARGIN:
            out.append("最下面的控件下边界 %du，离底边不足 %du（下面就是版本文字）"
                       % (bottom, BOTTOM_MARGIN))
    for (ka, xa, ya, cxa, cya), (kb, xb, yb, cxb, cyb) in zip(rects, rects[1:]):
        if xa < xb + cxb and xb < xa + cxa and ya + cya > yb:
            out.append("%s 与 %s 上下重叠" % (ka, kb))
    return out


def test_uninstall_options_page_fits_the_inner_dialog():
    with open(NSH, encoding="utf-8-sig") as f:
        rects = page_rects(f.read())
    assert [r[0] for r in rects] == ["Label", "CheckBox", "CheckBox", "Label"], rects
    assert violations(rects) == [], "\n  ".join(["卸载选项页的布局越界："] + violations(rects))


def test_layout_detector_catches_the_original_overflow(tmp_path):
    """对照：把出事时的那套坐标喂给检测器，必须点名「提示标签超出」；顺手确认检测器
    认得注释里的示例不算控件、新坐标放行（证明上面那条不是空转）。"""
    old = """
!macro customUnWelcomePage
  Function un.fcOptsShow
    ; ${NSD_CreateLabel} 0u 0u 300u 56u "注释里的例子不算"
    ${NSD_CreateLabel} 0u 0u 300u 56u "说明"
    ${NSD_CreateCheckBox} 6u 60u 290u 30u "删除用户数据"
    ${NSD_CreateCheckBox} 6u 96u 290u 30u "删除离线资源包"
    ${NSD_CreateLabel} 6u 134u 290u 40u "提示"
  FunctionEnd
!macroend
"""
    rects = page_rects(old)
    assert len(rects) == 4, rects
    bad = violations(rects)
    assert any("Label (6,134 290x40)" in b and "下边界 174" in b for b in bad), bad
    # 新坐标：放行
    new = old.replace("300u 56u", "300u 26u").replace("6u 60u 290u 30u", "6u 32u 290u 26u") \
             .replace("6u 96u 290u 30u", "6u 62u 290u 26u").replace("6u 134u 290u 40u", "6u 96u 290u 40u")
    assert violations(page_rects(new)) == []
    # 没超出但贴底：也要报
    edge = old.replace("6u 134u 290u 40u", "6u 108u 290u 30u")     # 下边界 138，离底 2u
    assert any("离底边不足" in b for b in violations(page_rects(edge)))
    # 上下重叠：要报
    lap = old.replace("6u 96u 290u 30u", "6u 70u 290u 30u")        # 说明 0~56 与它不重叠，
    lap = lap.replace("300u 56u", "300u 80u")                       # 说明改成 0~80 就压住它了
    assert any("上下重叠" in b for b in violations(page_rects(lap)))
