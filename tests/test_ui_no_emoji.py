# -*- coding: utf-8 -*-
"""UI 禁 emoji 铁律的自动防线（AGENTS.md，用户 2026-11-05 设定）。

铁律原文：前端控制台**渲染到界面的文本**绝对禁止彩色 emoji（⚠❌✅🟢 等）；
边界条款：✓ ✗ ⟳ ▾ 等单色文本字形是工程既有风格，允许；代码注释不受限。

2026-11-23 总审计实锤这道铁律一直在漏：a684 新写的两条告警用了 ⚠，
web-panel.js 的密码管理里还各有一处 ❌ 和 🔑——四处的共同点是没人拦。
本文件把它变成测试：

  1. 前端（web/js、web/*.html、web/css）**非注释位置**不得出现：
       · 铁律点名的四个：⚠ ❌ ✅ 🟢
       · 辅助平面 emoji 区 U+1F000~U+1FAFF 全部（🔑 🔧 📷 …——这些码位在
         Windows 上只有 Segoe UI Emoji 一种呈现，恒彩色，没有单色文本形式）
       · 变体选择符 U+FE0F（显式要求 emoji 呈现）
  2. 后端 `jsonify({...})` 里直接回给界面的文案键（err/info/msg/…）同上
     （日志类 say()/log() 文本是另一回事，不在此列）

**不在守卫内的**：▶ ↔ ⬆ ⏹ ⚙ ✳ ⏎ ↩ ↕ 这类 BMP 符号——它们在工程里早已
大量使用，属「单色文本字形」还是「默认彩色呈现」交用户裁定；裁定前不拿
它们当硬失败，免得守卫一上来把几十处既有按钮标红。

注释里的 emoji 允许（边界条款）。JS 注释识别按行进行、先判字符串再判
`//`：拿不准的情形（多行模板串跨行等）一律按「不是字符串」处理——
守卫宁可漏报，不可误报。
"""
import ast
import glob
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 铁律点名的四个（BMP）
NAMED = {0x26A0, 0x274C, 0x2705, 0x1F7E2}
VS16 = 0xFE0F
UI_TEXT_KEYS = {"err", "error", "info", "msg", "message", "tip", "warn",
                "warning", "label", "title", "text", "detail", "reason"}


def _banned(ch):
    o = ord(ch)
    return (o in NAMED or o == VS16 or 0x1F000 <= o <= 0x1FAFF
            or o == 0x20E3)                       #Combining Enclosing Keycap


_HEX = "0123456789abcdefABCDEF"


def _js_escape_cp(line, i):
    """i 指向反斜杠：认 \\u{...} / \\uXXXX（含代理对）/ \\UXXXXXXXX / \\xXX。
    返回 (码点, 消耗长度) 或 None（不是这几样转义）。"""
    if line.startswith("\\u{", i):
        j = line.find("}", i + 3)
        if j > i + 3 and all(ch in _HEX for ch in line[i + 3:j]):
            v = int(line[i + 3:j], 16)
            return (v, j - i + 1) if v <= 0x10FFFF else None
        return None
    if line.startswith("\\u", i) and i + 6 <= len(line) and all(ch in _HEX for ch in line[i + 2:i + 6]):
        v = int(line[i + 2:i + 6], 16)
        if (0xD800 <= v <= 0xDBFF and line.startswith("\\u", i + 6)
                and i + 12 <= len(line) and all(ch in _HEX for ch in line[i + 8:i + 12])):
            lo = int(line[i + 8:i + 12], 16)
            if 0xDC00 <= lo <= 0xDFFF:
                return (0x10000 + ((v - 0xD800) << 10) + (lo - 0xDC00), 12)
        return (v, 6)
    if line.startswith("\\U", i) and i + 10 <= len(line) and all(ch in _HEX for ch in line[i + 2:i + 10]):
        v = int(line[i + 2:i + 10], 16)
        return (v, 10) if v <= 0x10FFFF else None
    if line.startswith("\\x", i) and i + 4 <= len(line) and all(ch in _HEX for ch in line[i + 2:i + 4]):
        return (int(line[i + 2:i + 4], 16), 4)
    return None


_CSS_HEX = re.compile(r"\\([0-9a-fA-F]{1,6})(?:\s|$|[^0-9a-fA-F])")


def _css_escapes(text):
    """CSS 里的十六进制转义（content: "\\1F514" 这种）。返回 [(行号, 字符)]。"""
    hits = []
    for m in _CSS_HEX.finditer(text):
        v = int(m.group(1), 16)
        if v <= 0x10FFFF and _banned(chr(v)):
            hits.append((text[:m.start()].count("\n") + 1, chr(v)))
    return hits


def _js_code_hits(src):
    """[(行号, 字符)]：JS 源码里出现在**非注释**位置的禁用字符（含 \\u{...} / \\uXXXX /
    代理对 / \\UXXXXXXXX / \\xXX 转义形态）。”"""
    hits = []
    in_block = False
    for no, line in enumerate(src.split("\n"), 1):
        i, n, q, esc = 0, len(line), None, False
        while i < n:
            c = line[i]
            if in_block:
                j = line.find("*/", i)
                if j < 0:
                    break                          # 块注释延续到下一行
                in_block = False
                i = j + 2
                continue
            if q:
                if esc:
                    esc = False
                    i += 1
                    continue
                if c == "\\":
                    ev = _js_escape_cp(line, i)
                    if ev is not None:
                        ch = chr(ev[0])
                        if _banned(ch):
                            hits.append((no, ch))
                        i += ev[1]
                        continue
                    esc = True
                    i += 1
                    continue
                if c == q:
                    q = None
                elif _banned(c):
                    hits.append((no, c))
                i += 1
                continue
            if c in "\"'`":
                q = c
            elif c == "/" and line.startswith("//", i):
                break                             # 行注释：余下不看
            elif c == "/" and line.startswith("/*", i):
                in_block = True
                i += 2
                continue
            elif _banned(c):
                hits.append((no, c))
            i += 1
    return hits


def _frontend_files():
    """前端源文件：`.jsx` 是源、同名 `.js` 是转译产物，有 `.jsx` 的只扫 `.jsx`；样式在 `web/style`。"""
    pats = ["web/js/**/*.js", "web/js/**/*.jsx", "web/*.html", "web/style/*.css"]
    out = []
    for pat in pats:
        out.extend(glob.glob(os.path.join(ROOT, pat), recursive=True))
    names = set(out)
    out = [p for p in out if not (p.endswith(".js") and p[:-3] + ".jsx" in names)]
    return sorted(set(out))


def _file_hits(path):
    with io.open(path, encoding="utf-8") as f:
        src = f.read()
    if path.endswith((".js", ".jsx")):
        return _js_code_hits(src)
    # html / css：没有行注释，剥掉块注释后整篇查
    pat = r"<!--.*?-->" if path.endswith(".html") else r"/\*.*?\*/"
    body = re.sub(pat, "", src, flags=re.S)
    hits = [(body[:k].count("\n") + 1, ch) for k, ch in enumerate(body)
            if _banned(ch)]
    if path.endswith(".css"):
        hits.extend(_css_escapes(body))
    return hits


def test_no_banned_emoji_in_frontend_ui_text():
    bad = []
    files = _frontend_files()
    assert len(files) > 50, "前端文件枚举异常（%d 个）" % len(files)
    for p in files:
        for no, ch in _file_hits(p):
            bad.append("%s:%d U+%04X" % (os.path.relpath(p, ROOT), no, ord(ch)))
    assert bad == [], ("界面文本出现铁律禁用的 emoji（改用 ICO16 图标或纯文字；"
                       "注释里不受限）：\n  " + "\n  ".join(bad))


def test_no_banned_emoji_in_backend_ui_messages():
    bad = []
    files = sorted(glob.glob(os.path.join(ROOT, "src", "**", "*.py"), recursive=True))
    # 空转自检（2026-12-02 对抗审计 P1-2）：src 扫空 → bad=[] → 恒绿。
    # 前端那条已有 len>50 兜底，后端这条原先没有。
    assert len(files) >= 20, "src 下只扫到 %d 个 .py —— 路径可能搬走了，emoji 守卫会空转" % len(files)
    for p in files:
        with io.open(p, encoding="utf-8-sig") as f:
            try:
                tree = ast.parse(f.read())
            except SyntaxError as e:
                bad.append("%s 解析失败：%s" % (os.path.relpath(p, ROOT), e))
                continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "jsonify"):
                continue
            for a in node.args:
                if not isinstance(a, ast.Dict):
                    continue
                for k, v in zip(a.keys, a.values):
                    if (isinstance(k, ast.Constant) and isinstance(k.value, str)
                            and k.value in UI_TEXT_KEYS
                            and isinstance(v, ast.Constant) and isinstance(v.value, str)):
                        for ch in sorted({c for c in v.value if _banned(c)}):
                            bad.append("%s:%d %s 含 U+%04X" % (
                                os.path.relpath(p, ROOT), v.lineno, k.value, ord(ch)))
    assert bad == [], "回给界面的文案出现铁律禁用的 emoji：\n  " + "\n  ".join(bad)


# ---------------------------------------------------------------- 守卫自检

_JS_SAMPLE = r"""
const ok1 = '✓ 完成：' + n;                 // 单色文本字形：允许
// 注释里随便写：⚠ ❌ ✅ 🟢 🔑 🔧 📷
/* 块注释 ⚠ ❌ 也算注释 */
const bad1 = '⚠ 本次有 ' + n + ' 个子树';
const bad2 = '❌ ' + (j && j.err);
const bad3 = '（再点一次 🔑 重试）';
const bad4 = '✅ 已启用', bad5 = '🟢 在线';
const ok2 = 'http://example.com/' + '✓';    // 字符串里的 // 不是注释
const ok3 = "it's " + '▸';                  // 转义引号后状态不乱
const bad6 = '⚠<VS16>' ;                   // 变体选择符本身也禁
""".replace("<VS16>", chr(0xFE0F))      # 样本里要放真正的 U+FE0F，不是转义序列


def test_guard_catches_banned_and_ignores_comments():
    hits = _js_code_hits(_JS_SAMPLE)
    lines = sorted({no for no, _ch in hits})
    named = sorted({ch for _no, ch in hits})
    # 样本行号：1 空行 / 2 ok1 / 3 行注释 / 4 块注释 / 5~8 bad1~bad5 /
    # 9 ok2 / 10 ok3 / 11 bad6。恰好报 5 行 6 个字符；ok 行与注释行一行都不报
    assert lines == [5, 6, 7, 8, 11], lines
    assert named == sorted(["⚠", "❌", "🔑", "✅", "🟢", chr(0xFE0F)]), named


def test_guard_catches_html_and_css_comments_are_exempt():
    d = os.path.join(ROOT, "tests", "_emoji_guard_tmp")
    html = os.path.join(d, "a.html"); css = os.path.join(d, "b.css")
    os.makedirs(d, exist_ok=True)
    try:
        with io.open(html, "w", encoding="utf-8") as f:
            f.write("<!-- ✅ 🟢 注释 -->\n<div>⚠ 提示</div>\n")
        with io.open(css, "w", encoding="utf-8") as f:
            f.write("/* ❌ */\n.x::after { content: '🔑' }\n")
        assert [no for no, _c in _file_hits(html)] == [2]
        assert [no for no, _c in _file_hits(css)] == [2]
    finally:
        for p in (html, css):
            if os.path.exists(p):
                os.remove(p)
        if os.path.isdir(d):
            os.rmdir(d)


def test_guard_catches_escaped_emoji_and_scans_sources_not_build_output():
    """码点转义形态（\\u{...} / \\uXXXX / 代理对 / CSS 十六进制转义）与非注释位置的 .jsx 都要报；
    注释里的转义不报。"""
    src = ("const a = '\\u{1F514}';\n"            # 1 花括号形态
           "const b = '\\u26A0';\n"                # 2 BMP 点名
           "const c = '\\ud83d\\udd14';\n"         # 3 代理对
           "const d = '\\uD83D\\uDE00';\n"         # 4 代理对（✅ 在上面另一行）
           "// 注释 '\\u{1F514}'\n"               # 5 注释不报
           "const ok = '\\u2713';\n")              # 6 ✓ 允许
    hits = _js_code_hits(src)
    assert [no for no, _ch in hits] == [1, 2, 3, 4], hits
    assert [ch for _no, ch in hits] == ["🔔", "⚠", "🔔", "😀"], hits
    d = os.path.join(ROOT, "tests", "_emoji_guard_tmp")
    css = os.path.join(d, "c.css")
    os.makedirs(d, exist_ok=True)
    try:
        with io.open(css, "w", encoding="utf-8") as f:
            f.write("/* \\1F514 */\n.x::after { content: '\\1F514 提醒' }\n.y::after { content: '\\2713' }\n")
        assert [no for no, _c in _file_hits(css)] == [2]
    finally:
        if os.path.exists(css):
            os.remove(css)
        if os.path.isdir(d):
            os.rmdir(d)
    # 扫描面：有同名 .jsx 的只扫 .jsx（转译产物不重复扫）；样式目录 web/style 在册；.jsx 真被列进来
    files = _frontend_files()
    rels = [os.path.relpath(p, ROOT).replace("\\", "/") for p in files]
    assert "web/style/harness.css" in rels and "web/js/harness/flow/items.jsx" in rels, rels[:3]
    assert "web/js/harness/flow/items.js" not in rels, "同名 .js 是转译产物，不重复扫"


def test_guard_reports_backend_message():
    sample = ("from flask import jsonify\n"
              "def a():\n"
              "    return jsonify({'ok': False, 'err': '密码管理在 🔑 菜单'})\n"
              "def b():\n"
              "    return jsonify({'ok': True, 'err': '正常文案'})\n")
    bad = []
    for node in ast.walk(ast.parse(sample)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "jsonify" and node.args
                and isinstance(node.args[0], ast.Dict)):
            for k, v in zip(node.args[0].keys, node.args[0].values):
                if (isinstance(k, ast.Constant) and k.value in UI_TEXT_KEYS
                        and isinstance(v, ast.Constant)
                        and any(_banned(c) for c in v.value)):
                    bad.append(v.lineno)
    assert bad == [3]


if __name__ == "__main__":
    import pytest as _pt
    sys.exit(_pt.main([__file__, "-q"]))
