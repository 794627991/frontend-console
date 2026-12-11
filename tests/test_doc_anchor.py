# -*- coding: utf-8 -*-
"""doc_anchor 的规则单测。

与 tests/js/docview-anchor.test.mjs **用同一组用例**（AC-3.10：Python 版和
JS 版跑同一批输入，结果必须相同）。改任何一边都要同步改另一边。
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.doc.doc_anchor import (  # noqa: E402
    parse_locator, format_locator, parse_anchor, split_anchor, kind_of_path,
    column_name, parse_cell, format_cell, format_sheet, parse_xlsx,
    HINTS, KIND_DOCX, KIND_PDF, KIND_PPTX, KIND_XLSX, KIND_MD, KIND_TEXT, EXT_KIND,
)


def test_docx_locators():
    assert parse_locator("docx", "p:14") == {"kind": "docx", "paragraph": 14}
    assert parse_locator("docx", "p:3-9") == {"kind": "docx", "paragraphs": {"from": 3, "to": 9}}
    assert parse_locator("docx", "t:2") == {"kind": "docx", "table": 2}
    assert parse_locator("docx", "t:2/r3c1") == {"kind": "docx", "table": 2, "cell": {"row": 3, "col": 1}}
    # 大小写与空白容忍
    assert parse_locator("docx", "  P : 7 ") == {"kind": "docx", "paragraph": 7}


def test_docx_rejects():
    for bad in ["", "p:", "p:0", "p:9-3", "p:abc", "t:2/r3", "t:0", "x:3",
                "p:1-", "p:1000001"]:
        assert parse_locator("docx", bad) is None, "应拒绝 %r" % bad


def test_pdf_locators():
    assert parse_locator("pdf", "page:5") == {"kind": "pdf", "page": 5}
    assert parse_locator("pdf", "page:2-4") == {"kind": "pdf", "pages": {"from": 2, "to": 4}}
    assert parse_locator("pdf", "page:0") is None
    assert parse_locator("pdf", "p:5") is None


def test_pdf_locator_full_prefix_range():
    """`page:2-page:4`——两段都带前缀的范围写法（2026-11-27 用户令）。

    ZCode 有这条官方用例，AI 照工具提示写全两段很常见。旧码只认省略第二段
    前缀的 `page:2-4`，AI 写全就整条定位失败。两种写法现在必须等价。
    """
    want = {"kind": "pdf", "pages": {"from": 2, "to": 4}}
    assert parse_locator("pdf", "page:2-page:4") == want
    assert parse_locator("pdf", "page: 2 - page: 4") == want
    # 上下界相同 → 退化成单页
    assert parse_locator("pdf", "page:2-page:2") == {"kind": "pdf", "page": 2}
    # 反向 / 多段 一律拒绝
    assert parse_locator("pdf", "page:4-page:2") is None
    assert parse_locator("pdf", "page:2-page:4-page:5") is None


def test_pptx_locators():
    assert parse_locator("pptx", "slide:3") == {"kind": "pptx", "slide": 3}
    assert parse_locator("pptx", "slide:2-4") == {"kind": "pptx", "slides": {"from": 2, "to": 4}}
    assert parse_locator("pptx", "slide:3/shape:7") == {"kind": "pptx", "slide": 3, "shape": 7}
    # 形状只能落在单张上
    assert parse_locator("pptx", "slide:2-4/shape:7") is None


def test_xlsx_locators():
    assert parse_locator("xlsx", "Revenue") == {"kind": "xlsx", "sheet": "Revenue"}
    assert parse_locator("xlsx", "Revenue!B2") == {
        "kind": "xlsx", "sheet": "Revenue",
        "range": {"from": {"row": 2, "col": 2}, "to": {"row": 2, "col": 2}}}
    assert parse_locator("xlsx", "Revenue!B2:F9") == {
        "kind": "xlsx", "sheet": "Revenue",
        "range": {"from": {"row": 2, "col": 2}, "to": {"row": 9, "col": 6}}}
    # 反向范围归一成左上到右下
    assert parse_locator("xlsx", "Revenue!F9:B2")["range"] == {
        "from": {"row": 2, "col": 2}, "to": {"row": 9, "col": 6}}
    # 表名带空格要单引号；内部单引号写两个
    assert parse_locator("xlsx", "'Q3 data'!A1")["sheet"] == "Q3 data"
    assert parse_locator("xlsx", "'It''s'!A1")["sheet"] == "It's"
    # 绝对引用
    assert parse_locator("xlsx", "S!$B$2")["range"]["from"] == {"row": 2, "col": 2}
    # 引号没闭合 / 列超限
    assert parse_locator("xlsx", "'Q3 data!A1") is None
    assert parse_locator("xlsx", "S!XFE1") is None


def test_xlsx_sheet_name_quote_edge_matches_js():
    """畸形引号的处理必须与 `web/js/doc/view/anchor.js` 逐字一致（2026-11-27）。

    评审 P2 点出的分歧：`'x''!A1` 这一串里，两个连续单引号按 Excel 规则是
    一个字面单引号，于是收尾引号被吃光——整个表名畸形。Python 一直拒绝，
    JS 旧版靠「最后一个字符是不是引号」判断闭合，恰好误判为合法并返回
    `x'`。同一份文档 AI 定位时前端开得了、后端索引对不上。

    正确写法是 `'x'''!A1`（开头 1 + 转义 2 + 收尾 1）。
    """
    assert parse_locator("xlsx", "'x''!A1") is None
    assert parse_locator("xlsx", "'x'''!A1")["sheet"] == "x'"
    # 只有开头一个引号、没有任何内容也是畸形
    assert parse_locator("xlsx", "'!A1") is None
    assert parse_locator("xlsx", "''!A1") is None   # 空表名 → 无意义，拒


def test_format_locator():
    assert format_locator({"kind": "docx", "paragraphs": {"from": 3, "to": 9}}) == "p:3-9"
    assert format_locator({"kind": "pdf", "pages": {"from": 2, "to": 4}}) == "page:2-4"
    assert format_locator({"kind": "pptx", "slides": {"from": 2, "to": 4}}) == "slide:2-4"
    assert format_locator({"kind": "pptx", "slide": 3, "shape": 7}) == "slide:3/shape:7"
    assert format_locator({"kind": "docx", "table": 2, "cell": {"row": 3, "col": 1}}) == "t:2/r3c1"
    assert format_locator({"kind": "xlsx", "sheet": "Q3 data"}) == "'Q3 data'"
    assert format_locator({"kind": "xlsx", "sheet": "S",
                           "range": {"from": {"row": 2, "col": 2}, "to": {"row": 9, "col": 6}}}) == "S!B2:F9"
    assert format_locator({"kind": "xlsx", "sheet": "S",
                           "range": {"from": {"row": 2, "col": 2}, "to": {"row": 2, "col": 2}}}) == "S!B2"


def test_roundtrip():
    cases = [("docx", "p:14"), ("docx", "p:3-9"), ("docx", "t:2"), ("docx", "t:2/r3c1"),
             ("pdf", "page:5"), ("pdf", "page:2-4"),
             ("pptx", "slide:3"), ("pptx", "slide:2-4"), ("pptx", "slide:3/shape:7"),
             ("xlsx", "Revenue"), ("xlsx", "Revenue!B2"), ("xlsx", "Revenue!B2:F9"),
             ("xlsx", "'Q3 data'!A1")]
    for k, raw in cases:
        assert format_locator(parse_locator(k, raw)) == raw, "往返失败：%s|%s" % (k, raw)


def test_columns():
    assert column_name(1) == "A"
    assert column_name(26) == "Z"
    assert column_name(27) == "AA"
    assert column_name(16384) == "XFD"
    assert parse_cell("AA10") == {"row": 10, "col": 27}
    assert format_cell({"row": 10, "col": 27}) == "AA10"
    assert format_sheet("Revenue") == "Revenue"
    assert format_sheet("Q3 data") == "'Q3 data'"
    assert format_sheet("It's") == "'It''s'"


def test_split_anchor():
    assert split_anchor("D:\\docs\\报告.docx#p:3") == ("D:\\docs\\报告.docx", "p:3")
    assert split_anchor("/a/b.pdf") == ("/a/b.pdf", "")
    # .bak 不在扩展名表里，不能被当成切点
    assert split_anchor("D:\\a\\my.docx.bak") == ("D:\\a\\my.docx.bak", "")
    assert split_anchor("D:\\a\\x.PPTX#slide:2") == ("D:\\a\\x.PPTX", "slide:2")


def test_parse_anchor():
    kind, path, at, loc = parse_anchor("D:\\docs\\报告.docx#p:3-9")
    assert kind == "docx"
    assert path == "D:\\docs\\报告.docx"
    assert loc == {"kind": "docx", "paragraphs": {"from": 3, "to": 9}}
    # 锚点写错：loc 为 None，但路径与 kind 仍给出
    kind2, path2, at2, loc2 = parse_anchor("a.pdf#page:0")
    assert kind2 == "pdf"
    assert loc2 is None


def test_kind_of_path():
    assert kind_of_path("a/b.docx") == "docx"
    assert kind_of_path("a/b.DOCX") == "docx"
    assert kind_of_path("a/b.docx#p:3") == "docx"
    assert kind_of_path("a/b.png") == "image"
    assert kind_of_path("a/b.log") is None
    assert kind_of_path("a/b") is None
    assert kind_of_path("a/b.docx:12") == "docx"


def test_hints_present():
    for k in (KIND_DOCX, KIND_PDF, KIND_PPTX, KIND_XLSX, KIND_MD, KIND_TEXT):
        assert HINTS[k]


# ---------------- 文本类：md / txt / json（2026-12-04 用户令）----------------
# 用户原话：「AI文件无法打开，md 这个是不是特别不应该？」——AI 在工具内产出最多的就是
# md，面板却整类不认。与 tests/js/docview-anchor.test.mjs 是同一组用例（AC-3.10）。

def test_text_locators():
    for k in (KIND_MD, KIND_TEXT):
        assert parse_locator(k, "p:14") == {"kind": k, "paragraph": 14}
        assert parse_locator(k, "p:3-9") == {"kind": k, "paragraphs": {"from": 3, "to": 9}}
        # 表格不是文本类的写法：t:2 不认（doc_api 据此提示「这是 docx 的写法」）
        for bad in ["t:2", "page:5", "slide:3", "p:0", "p:9-3", "p:abc", "p:1000001", ""]:
            assert parse_locator(k, bad) is None, "应拒绝 %r" % bad


def test_text_format_and_roundtrip():
    assert format_locator({"kind": "md", "paragraph": 14}) == "p:14"
    assert format_locator({"kind": "text", "paragraphs": {"from": 3, "to": 9}}) == "p:3-9"
    assert format_locator({"kind": "md", "table": 2}) == ""       # 表格定位器不是文本类的
    for k, raw in [("md", "p:14"), ("md", "p:3-9"), ("text", "p:1"), ("text", "p:2-5")]:
        assert format_locator(parse_locator(k, raw)) == raw, "往返失败：%s|%s" % (k, raw)


# ---------------- Office 的宏启用 / 模板 / 放映变体 ----------------
# 用户原话：「允许打开xlsm 以及其他类似的拓展文件」。它们与基础格式同构，按基础格式的 kind
# 走同一条只读渲染链，锚点语法也跟着基础格式。与 tests/js/docview-anchor.test.mjs 是同一组
# 用例（AC-3.10）。

OFFICE_VARIANTS = {
    "docm": KIND_DOCX, "dotx": KIND_DOCX, "dotm": KIND_DOCX,
    "xlsm": KIND_XLSX, "xltx": KIND_XLSX, "xltm": KIND_XLSX,
    "pptm": KIND_PPTX, "potx": KIND_PPTX, "potm": KIND_PPTX,
    "ppsx": KIND_PPTX, "ppsm": KIND_PPTX,
}


def test_office_variants_follow_their_base_kind():
    for ext, kind in OFFICE_VARIANTS.items():
        assert EXT_KIND[ext] == kind, ext
        assert kind_of_path("a/b." + ext) == kind, ext
        assert kind_of_path("a/b." + ext.upper()) == kind, ext
        assert kind_of_path("a/b." + ext + "#p:3") == kind, ext
    # 二进制的旧格式与 .xlsb：渲染引擎读不了，认了就是一句「打开失败」
    for ext in ("xlsb", "xlt", "dot", "pot", "pps"):
        assert ext not in EXT_KIND, ext
        assert kind_of_path("a/b." + ext) is None, ext


def test_office_variants_split_and_locate_like_their_base_kind():
    assert split_anchor("D:\\docs\\book.xlsm#明细!B2") == ("D:\\docs\\book.xlsm", "明细!B2")
    assert split_anchor("D:\\a\\deck.PPTM#slide:3") == ("D:\\a\\deck.PPTM", "slide:3")
    assert split_anchor("D:\\a\\notes.docm#p:3-9") == ("D:\\a\\notes.docm", "p:3-9")
    # 变体后面还跟着别的字符的不算切点
    assert split_anchor("D:\\a\\my.xlsm.bak") == ("D:\\a\\my.xlsm.bak", "")
    assert split_anchor("D:\\a\\my.pptm1") == ("D:\\a\\my.pptm1", "")
    kind, path, _at, loc = parse_anchor("D:\\docs\\book.xlsm#明细!B2")
    assert kind == "xlsx" and path == "D:\\docs\\book.xlsm"
    assert loc == {"kind": "xlsx", "sheet": "明细",
                   "range": {"from": {"row": 2, "col": 2}, "to": {"row": 2, "col": 2}}}
    kind, _path, _at, loc = parse_anchor("deck.pptm#slide:3/shape:7")
    assert kind == "pptx" and loc == {"kind": "pptx", "slide": 3, "shape": 7}


def test_text_paths_and_anchors():
    assert kind_of_path("a/b.md") == "md"
    assert kind_of_path("a/README.MD#p:3") == "md"
    assert kind_of_path("a/b.txt") == "text"
    assert kind_of_path("a/b.json:12") == "text"
    assert split_anchor("D:\\docs\\报告.md#p:3") == ("D:\\docs\\报告.md", "p:3")
    assert split_anchor("a/b.json#p:3-9") == ("a/b.json", "p:3-9")
    # 扩展名后面紧跟别的字符的不算：a.md5 不是 md，x.jsonl 不是 json
    assert split_anchor("D:\\a\\a.md5") == ("D:\\a\\a.md5", "")
    assert kind_of_path("a/b.jsonl") is None
    assert kind_of_path("a/b.md5") is None
    kind, _path, _at, loc = parse_anchor("D:\\docs\\报告.md#p:3-9")
    assert kind == "md" and loc == {"kind": "md", "paragraphs": {"from": 3, "to": 9}}
    assert parse_anchor("a.md#t:2")[3] is None     # 锚点写错：loc 为 None


# ---------------- 名单一致性守卫 ----------------
# 「文档面板认哪些扩展名」散落在六处**手写**的名单里，不从同一份底表派生：
#   ① doc_anchor.EXT_KIND 的键（后端一切的底表）
#   ② doc_anchor.split_anchor 的正则（「路径#锚点」在哪切开）
#   ③ web/js/doc/view/anchor.js 的 EXT_KIND（前端 kindOfPath——面板手动打开的第一道闸）
#   ④ anchor.js 的 splitAnchor 正则
#   ⑤ web/js/doc/view/linkify.js 的 EXT（聊天流与面板正文里的路径可点）
#   ⑥ office_routes 里 /api/office/read 各分支的白名单（面板真的去读文件的那一步）
# 加一种类型漏改任何一处，表现都是静默的：②④ 漏了 → `a.md#p:3` 整串被当成路径报
# 「文件不存在」；③ 漏了 → 面板提示「不支持的文件类型」；⑤ 漏了 → AI 回复里的路径点不了；
# ⑥ 漏了 → 面板「打开失败：文件读取失败（HTTP 400）」。加 md / txt / json 时这些是逐个
# 找出来的——这里把它们钉在一起。
# 另有两处名单不要求与底表相等，只要求盖住三族 Office 文档（docx / xlsx / pptx）：
#   ⑦ web/js/doc/office-viewer.js 的 _OFFICE_EXTS（主界面文件树双击进哪个查看器）
#   ⑧ editor/editor_files.py 的 _EXT_BIN（编辑器拒写的结构文件）
# ⑦ 漏了 → 双击落到编辑器、弹出「选择打开方式」；⑧ 漏了 → 另存时把 zip 包写成文本，文件就毁了。
# 还有一对名单要求彼此相等，与查看名单无关：
#   ⑨ web/js/doc/office-viewer.js 的 _DS_EDIT_EXTS（给不给「全功能编辑」按钮）
#      与 office_routes.py 的 api_office_ds_config 里认得出类型的扩展名
# ⑨ 两边不一致 → 前端多一种点了就报错，后端多一种能编辑的文件不给按钮。

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PY = os.path.join(_ROOT, "src", "doc", "doc_anchor.py")
_ANCHOR_JS = os.path.join(_ROOT, "web", "js", "doc", "view", "anchor.js")
_LINKIFY_JS = os.path.join(_ROOT, "web", "js", "doc", "view", "linkify.js")
_OFFICE_ROUTES = os.path.join(_ROOT, "src", "doc", "office_routes.py")
_VIEW_INDEX_JS = os.path.join(_ROOT, "web", "js", "doc", "view", "index.js")
_OFFICE_VIEWER_JS = os.path.join(_ROOT, "web", "js", "doc", "office-viewer.js")
_EDITOR_FILES = os.path.join(_ROOT, "src", "editor", "editor_files.py")


def _read(path):
    with open(path, encoding="utf-8-sig") as f:       # 仓库里有带 BOM 的文件
        return f.read()


def _py_dict_keys(src, name="EXT_KIND"):
    """`EXT_KIND = { "docx": KIND_DOCX, … }` 的键，按 AST 认。"""
    import ast
    for node in ast.parse(src).body:
        targets = node.targets if isinstance(node, ast.Assign) else (
            [node.target] if isinstance(node, ast.AnnAssign) else [])
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return {k.value for k in node.value.keys}
    raise AssertionError("源码里找不到 %s 的赋值" % name)


def _py_set_items(src, name="_EXT_BIN"):
    """`_EXT_BIN = { ".exe", … }` 的元素（带着点，原样），按 AST 认。认不出就报，不许静默返回空。"""
    import ast
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == name for t in node.targets):
            assert isinstance(node.value, ast.Set) and node.value.elts, \
                "%s 不是有元素的集合字面量（写法变了要同步这个守卫）" % name
            return {e.value for e in node.value.elts}
    raise AssertionError("源码里找不到 %s 的赋值" % name)


def _js_object_keys(src, name="EXT_KIND"):
    """`const EXT_KIND = { docx: KIND_DOCX, … }` 的键。认不出就报，不许静默返回空。"""
    m = re.search(r"\b%s\s*=\s*\{([^{}]*)\}" % re.escape(name), src)
    assert m, "源码里找不到 %s 的对象字面量" % name
    # 整行的注释先剥掉：紧跟在注释后面的那个键，前面不是逗号
    body = re.sub(r"(?m)^[ \t]*//[^\n]*", "", m.group(1))
    keys = set(re.findall(r"(?:^|,)\s*([a-z0-9]+)\s*:", body))
    assert keys, "%s 的对象字面量里一个键都没认出来（写法变了要同步这个守卫）" % name
    return keys


def _js_set_items(src, name):
    """`const NAME = new Set([ 'docx', … ]);` 的元素。认不出就报，不许静默返回空。"""
    m = re.search(r"\b%s\s*=\s*new Set\(\[([^)]*)\]\)" % re.escape(name), src)
    assert m, "源码里找不到 %s 的集合字面量" % name
    items = set(re.findall(r"'([a-z0-9]+)'", m.group(1)))
    assert items, "%s 的集合字面量里一个元素都没认出来（写法变了要同步这个守卫）" % name
    return items


def _ds_config_doc_types(src):
    """api_office_ds_config 里 `doc_type = {…}.get(ext)` 那张表的键（OnlyOffice 认得出、能编辑的
    扩展名），按 AST 认。认不出就报。"""
    import ast
    fn = next((n for n in ast.walk(ast.parse(src))
               if isinstance(n, ast.FunctionDef) and n.name == "api_office_ds_config"), None)
    assert fn is not None, "源码里找不到 api_office_ds_config"
    for node in ast.walk(fn):
        value = node.value if isinstance(node, ast.Assign) else None
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) \
                and value.func.attr == "get" and isinstance(value.func.value, ast.Dict):
            return {k.value for k in value.func.value.keys}
    raise AssertionError("api_office_ds_config 里认不出 doc_type 那张表（写法变了要同步这个守卫）")


def _alternation_names(text):
    """交替名单 `docx|doc|…|jpe?g|…` 里的扩展名；`jpe?g` 这种带可选字符的展开成两个。"""
    assert text, "扩展名交替是空的"
    out = set()
    for part in text.split("|"):
        assert re.fullmatch(r"[a-z0-9?]+", part), "认不了的交替项：%r" % part
        pre, hit, post = part.partition("?")
        out.add(pre + post)
        if hit:
            out.add(pre[:-1] + post)
    return out


def test_extension_lists_agree_everywhere():
    truth = _py_dict_keys(_read(_PY))
    assert truth == set(EXT_KIND)                         # 提取函数认的就是被测的那张表
    assert {"md", "txt", "json"} <= truth                 # 这次加的三种真的在底表里
    assert _js_object_keys(_read(_ANCHOR_JS)) == truth    # ③
    m = re.search(r'ext\s*=\s*"\(\?:([a-z0-9?|]+)\)"', _read(_PY))
    assert m, "doc_anchor.split_anchor 的扩展名正则认不出来（写法变了要同步这个守卫）"
    assert _alternation_names(m.group(1)) == truth        # ②
    m = re.search(r"const ext = '\(\?:([a-z0-9?|]+)\)'", _read(_ANCHOR_JS))
    assert m, "anchor.js splitAnchor 的扩展名正则认不出来"
    assert _alternation_names(m.group(1)) == truth        # ④
    m = re.search(r"const EXT = '([a-z0-9?|]+)'", _read(_LINKIFY_JS))
    assert m, "linkify.js 的 EXT 认不出来"
    assert _alternation_names(m.group(1)) == truth        # ⑤
    assert _route_read_exts(_read(_OFFICE_ROUTES)) == truth   # ⑥


def test_office_kinds_are_covered_by_the_viewer_and_refused_by_the_editor():
    """三族 Office 文档（docx / xlsx / pptx）的每个扩展名：文件树双击要进只读查看器（⑦），
    编辑器要拒写（⑧；csv 除外——它是文本，本来就能编辑）。"""
    office = {e for e, k in EXT_KIND.items() if k in ("docx", "xlsx", "pptx")}
    assert office == {"docx", "doc", "xlsx", "xls", "csv", "pptx", "ppt"} | set(OFFICE_VARIANTS)
    assert office <= _js_object_keys(_read(_OFFICE_VIEWER_JS), "_OFFICE_EXTS")    # ⑦
    refused = {e.lstrip(".") for e in _py_set_items(_read(_EDITOR_FILES))}        # ⑧（元素带点）
    assert office - {"csv"} <= refused


def test_the_edit_button_list_is_the_backend_editor_list():
    """前端给不给「全功能编辑」按钮的那份扩展名（⑨），与后端编辑配置认的必须是同一份：前端多
    一种，点了就是报错；后端多一种，能编辑的文件白白不给按钮。变体在查看名单里、不在这份里。"""
    both = {"docx", "doc", "xlsx", "xls", "csv", "pptx", "ppt"}
    front = _js_set_items(_read(_OFFICE_VIEWER_JS), "_DS_EDIT_EXTS")
    back = _ds_config_doc_types(_read(_OFFICE_ROUTES))
    assert front == both, "前端给按钮的名单变了"
    assert back == both, "后端编辑配置认的名单变了"
    assert not (set(OFFICE_VARIANTS) & (front | back)), "变体只读查看，哪一边都不许认"


def test_list_guards_catch_a_name_missing_from_any_single_list(monkeypatch):
    """守卫自己要证明会报：①～⑧ 任何一处少一种扩展名、或底表多一种而别处没跟上，上面的守卫
    必须红。在内存里改文本（不碰源码）：每处拿掉一个名字，逐个跑守卫，至少要有一个报；
    两个守卫各自都得报过——有一个从头到尾没报，它就是空的。"""
    import tests.test_doc_anchor as me
    real = _read
    xlsx_row = '"xlsm": KIND_XLSX, "xltx": KIND_XLSX, "xltm": KIND_XLSX,'
    cases = [
        ("① 底表少 xlsm", _PY, xlsx_row, ""),
        ("② 切锚点的正则少 xlsm", _PY, "|xlsm|xltx|xltm|", "|xltx|xltm|"),
        ("③ 前端类型表少 xlsm", _ANCHOR_JS, "  xlsm: KIND_XLSX, xltx: KIND_XLSX, xltm: KIND_XLSX,\n", ""),
        ("④ 前端切锚点的正则少 xlsm", _ANCHOR_JS, "|xlsm|xltx|xltm|", "|xltx|xltm|"),
        ("⑤ 路径可点的名单少 pptm", _LINKIFY_JS, "|pptm|potx|potm|ppsx|ppsm|", "|potx|potm|ppsx|ppsm|"),
        ("⑥ 读文件接口少 pptm", _OFFICE_ROUTES,
         '"pptm", "potx", "potm", "ppsx", "ppsm")', '"potx", "potm", "ppsx", "ppsm")'),
        ("⑦ 查看器的名单少 xlsm", _OFFICE_VIEWER_JS,
         "  xlsm: 'excel', xltx: 'excel', xltm: 'excel',\n", ""),
        ("⑧ 编辑器拒写的名单少 .xlsm", _EDITOR_FILES,
         '".xlsm", ".xltx", ".xltm",', '".xltx", ".xltm",'),
        ("底表多一种（xlsb）、别处没跟上", _PY, xlsx_row, xlsx_row + ' "xlsb": KIND_XLSX,'),
    ]
    guards = [me.test_extension_lists_agree_everywhere,
              me.test_office_kinds_are_covered_by_the_viewer_and_refused_by_the_editor]
    fired = [set(), set()]
    for label, path, old, new in cases:
        text = real(path)
        assert text.count(old) == 1, "%s：要改的那一处没找到或不唯一（源码写法变了要同步这个用例）" % label
        for gi, guard in enumerate(guards):
            def fake(p, _path=path, _new=text.replace(old, new)):
                return _new if os.path.abspath(p) == os.path.abspath(_path) else real(p)
            monkeypatch.setattr(me, "_read", fake)
            try:
                guard()
            except AssertionError:
                fired[gi].add(label)
        assert any(label in f for f in fired), "%s：两个守卫都没报" % label
    assert len(fired[0]) >= 7 and len(fired[1]) >= 2, fired    # 两个守卫都真的报过


def _route_read_exts(src):
    """/api/office/read 里 `_ext in (…)` / `_ext not in (…)` 各分支的元组元素并集，按 AST 认。
    认不出就报，不许静默返回空——空集合等于那一处完全不设防。"""
    import ast
    fn = next((n for n in ast.walk(ast.parse(src))
               if isinstance(n, ast.FunctionDef) and n.name == "api_office_read"), None)
    assert fn is not None, "源码里找不到 api_office_read"
    out = set()
    for node in ast.walk(fn):
        if not (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name)
                and node.left.id == "_ext"):
            continue
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, (ast.In, ast.NotIn)) and isinstance(comp, ast.Tuple):
                out.update(e.value for e in comp.elts)
    assert out, "api_office_read 里一个 `_ext in (…)` 都没认出来（写法变了要同步这个守卫）"
    return out


def _js_kinds(src):
    """anchor.js 里 `export const KIND_X = 'xxx';` 的值。"""
    out = set(re.findall(r"export const KIND_[A-Z0-9_]+\s*=\s*'([a-z0-9]+)'", src))
    assert out, "anchor.js 里一个 KIND 常量都没认出来"
    return out


def _js_registered_renderers(src):
    """index.js 里 `registerRenderer('xxx', …)` 的第一参。"""
    out = set(re.findall(r"\bregisterRenderer\(\s*'([a-z0-9]+)'\s*,", src))
    assert out, "index.js 里一处 registerRenderer 都没认出来"
    return out


def test_every_kind_has_a_renderer_and_the_two_sides_agree():
    """底表的每个 kind 都要有渲染器，且前后端两版的 kind 名字相同。少登记一种，那种
    文件在面板里只有一句「打开失败」，没有任何别处会报：后端按 kind 给类型名与写法提示，
    前端按 kind 找渲染器——名字对不上同样是静默的。"""
    kinds = set(EXT_KIND.values())
    assert kinds == {"docx", "pdf", "pptx", "xlsx", "image", KIND_MD, KIND_TEXT}
    assert _js_kinds(_read(_ANCHOR_JS)) == kinds
    assert _js_registered_renderers(_read(_VIEW_INDEX_JS)) == kinds
    # 每个 kind 都有锚点写法提示与类型名（工具描述与报错都从这里取）
    assert set(HINTS) == kinds
    import src.doc.doc_api as api
    assert set(api._KIND_NAME) == kinds


def test_extension_list_extractors_are_not_vacuous():
    """提取函数自己要证明会报：漏了一种类型的名单必须与完整的对不上；可选字符的展开
    要两个都给；认不出要抛，不许静默返回空集合——空集合等于那个文件完全不设防。"""
    full = {"docx", "pdf", "md", "txt", "json"}
    missing = _alternation_names("docx|pdf|txt|json")
    assert missing != full and "md" not in missing
    assert _alternation_names("jpe?g") == {"jpeg", "jpg"}
    for bad in ("", "docx|pdf|xlsx)(", "docx|pdf|x.py"):
        with pytest.raises(AssertionError):
            _alternation_names(bad)
    assert _js_object_keys("const EXT_KIND = {\n  docx: KIND_DOCX,\n  md: KIND_MD,\n};") == {"docx", "md"}
    # 紧跟在整行注释后面的键也要认出来（它的前面不是逗号）
    assert _js_object_keys("const X = {\n  a: 1,\n  // 说明\n  b: 2,\n};", "X") == {"a", "b"}
    with pytest.raises(AssertionError):
        _js_object_keys("const EXT_KIND = Object.create(null);")
    assert _py_dict_keys("EXT_KIND = {'pdf': 'pdf', 'md': 'md'}\n") == {"pdf", "md"}
    with pytest.raises(AssertionError):
        _py_dict_keys("KIND_X = {}\n")
    # 编辑器拒写的名单：漏一种就与完整的对不上；空集合、换了写法、名字不对都要报
    assert _py_set_items('_EXT_BIN = {".exe", ".zip"}\n') == {".exe", ".zip"}
    assert _py_set_items('_EXT_BIN = {".exe"}\n') != _py_set_items('_EXT_BIN = {".exe", ".zip"}\n')
    for bad in ('_EXT_BIN = set()\n', 'KIND_X = {".exe"}\n', '_EXT_BIN = [".exe"]\n'):
        with pytest.raises(AssertionError):
            _py_set_items(bad)
    # /api/office/read 的分支白名单：in / not in 都认，并集；漏一种就与完整的对不上
    route = ("def api_office_read():\n    if _ext in ('md', 'pdf'):\n        return 1\n"
             "    if _ext not in ('docx',):\n        return 2\n"
             "    return request.args.get('aspdf') and _ext in ('ppt', 'docx')\n")
    assert _route_read_exts(route) == {"md", "pdf", "docx", "ppt"}
    assert _route_read_exts(route) != _py_dict_keys(_read(_PY))
    for bad in ("def api_office_read():\n    if _ext == 'md':\n        return 1\n",     # 写法变了
                "def other():\n    if _ext in ('md',):\n        return 1\n"):            # 函数没了
        with pytest.raises(AssertionError):
            _route_read_exts(bad)
    assert _js_registered_renderers("registerRenderer('docx', a);\nregisterRenderer('md', b);\n") \
        == {"docx", "md"}
    with pytest.raises(AssertionError):
        _js_registered_renderers("registerRenderer(kind, a);\n")
    assert _js_kinds("export const KIND_DOCX = 'docx';\nconst KIND_X = 'x';\n") == {"docx"}


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
