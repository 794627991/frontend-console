# -*- coding: utf-8 -*-
"""注释里的来历坐标只许减少。

为什么：注释是讲「现在的规则」的。本工程的版本号、提交号、日期、审计与评审的轮次、
内部编号是改动经过的坐标——读者不会去查某个版本号是什么，想知道哪次改的，git 给的
答案更准；它们还让同一个地方的注释按版本往上叠，现在的规则要读者自己拼。规则与
处置见 docs/规范/代码注释规范.md。

认什么：Python 按 token 认行注释与 docstring（AST 判定，普通字符串字面量不算）；
JS / JSX / CSS / HTML / NSIS 认注释——整行的与行尾的都算，引号里的不算。写 JSX 的模块源在 .jsx，
它的转译产物 .js 里注释已经被剥掉：只扫产物等于这些模块的注释不设防，所以 .jsx 自己扫。
JSX 的 `{/* … */}` 以 `/*` 起头，按块注释认。

tests/comment_hygiene_baseline.json 是还没梳理的存量（{文件: {类别: 处数}}），必须与
扫描结果完全对上：新增即红；清掉之后要收紧基线——
    python tests/test_comment_hygiene.py --update-baseline
"""
import ast
import io
import json
import os
import re
import sys
import tokenize

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = os.path.join(ROOT, "tests", "comment_hygiene_baseline.json")
SCAN_DIRS = ("src", "tools", "web", "electron")
SKIP_DIRS = {"__pycache__", "node_modules", "vendor", ".temp", ".git"}
EXTS = (".py", ".js", ".jsx", ".mjs", ".css", ".html", ".nsh")
HOW_TO_FIX = ("讲现在的规则，不记改动经过；哪次改的看 git。"
              "细则与对照示例见 docs/规范/代码注释规范.md")

# 任意位置：命中一处算一处
_RULES = [
    ("提交号", re.compile(r"(?<![A-Za-z0-9_])a\d{3,4}[A-Z]?(?![A-Za-z0-9_])")),
    ("版本号", re.compile(r"(?<![A-Za-z0-9_])v\d+\.\d+")),
    ("日期", re.compile(r"(?<![\d.])20\d\d[-./]\d{1,2}(?:[-./]\d{1,2})?(?![\d.])")),
    ("内部编号", re.compile(r"(?<![A-Za-z0-9_])D\d{2}(?![0-9A-Za-z_])"
                            r"|(?<![A-Za-z0-9_])P[0-3][-－]\d{1,2}(?!\d)"
                            r"|设计\s*\d+(?:\.\d+)+")),
]
# 只认一条注释的起始行、去掉注释符之后：「审计 P2：…」「对抗审 P1（…）」「轻审 R2-2：…」
# 这类轮次开头
_HEAD = ("评审轮次", re.compile(r"^[\s*#\"'（(]*(?:第[一二三四五六七八九十\d]+轮)?"
                                r"(?:对抗审|对抗审计|审计|复审|复核|回炉|轻审|全审|补审|自审|终审|全诊案"
                                r"|评审|终局评审)"
                                r"\s*(?:[（(]|P[0-3]|R\d|[:：])"))
_LEAD = re.compile(r"^(?://|/\*+|<!--|[#;]+)\s*")      # 注释符：判轮次开头、展示样本时先去掉
# 任意位置：括号里的轮次——「（第八轮审计 R8-3）」「（复核问题三）」「（复审#5）」
_INLINE = re.compile(r"[（(]\s*(?:第[一二三四五六七八九十\d]+轮|复核问题[一二三四五六七八九十\d]+"
                     r"|复审\s*#?\s*\d+|轻审\s*R\d|R-FAIL\d+)")


def _py_comments(path, src):
    """[(行号, 注释文本, 是不是一条注释的起始行)]：行注释 + docstring 的每一行。

    源码里有带 UTF-8 BOM 的文件：读取必须用 utf-8-sig，否则 ast.parse 报 U+FEFF。
    解析失败不能静默跳过——那等于整个文件不设防。"""
    try:
        tree = ast.parse(src, filename=path)
    except SyntaxError as e:
        raise AssertionError("守卫读不懂这个文件，不能跳过（否则它不设防）："
                             "%s\n%s" % (path, e)) from None
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                seg = ast.get_source_segment(src, body[0]) or ""
                out.extend((body[0].lineno + k, t, k == 0) for k, t in enumerate(seg.splitlines()))
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            out.append((tok.start[0], tok.string, True))
    return sorted(out)


def _outside_strings(line, markers):
    """这一行里第一个不在引号内的标记的位置；没有返回 -1。只看单行：跨行的模板字符串
    与正则字面量里的引号会扰乱判断，后果只是漏看这一行的行尾注释，不会误报。"""
    quote = None
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        else:
            for m in markers:
                if line.startswith(m, i):
                    return i
        i += 1
    return -1


def _c_like(src, line_markers, block_start, block_end):
    """[(行号, 注释文本, 是不是起始行)]：块注释里的行整行算（只有第一行是起始行）；
    其余的行取第一个注释起点到行尾。"""
    out, in_block = [], False
    marks = tuple(m for m in line_markers if m) + ((block_start,) if block_start else ())
    for i, l in enumerate(src.split("\n"), 1):
        if in_block:
            out.append((i, l, False))
            if block_end in l:
                in_block = False
            continue
        pos = _outside_strings(l, marks)
        if pos < 0:
            continue
        rest = l[pos:]
        out.append((i, rest, True))
        if block_start and rest.startswith(block_start) and block_end not in rest[len(block_start):]:
            in_block = True
    return out


def _comments(path, src):
    """按扩展名挑注释的认法。不认的扩展名返回 None（调用方不扫它）。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        return _py_comments(path, src)
    if ext in (".js", ".jsx", ".mjs"):
        return _c_like(src, ("//",), "/*", "*/")
    if ext == ".css":
        return _c_like(src, (), "/*", "*/")
    if ext == ".html":
        return _c_like(src, (), "<!--", "-->")
    if ext == ".nsh":
        return _c_like(src, (";", "#"), None, None)
    return None


def scan(root):
    """{相对路径(正斜杠): [(行号, 注释文本, 命中的类别元组), …]}——只读，不改任何文件。"""
    found = {}
    for sub in SCAN_DIRS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dp, dns, fns in os.walk(base):
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".")]
            for fn in sorted(fns):
                if os.path.splitext(fn)[1].lower() not in EXTS:
                    continue                # 先按扩展名筛：目录里还有图标这类二进制文件
                path = os.path.join(dp, fn)
                with open(path, encoding="utf-8-sig") as f:
                    try:
                        src = f.read()
                    except UnicodeDecodeError as e:
                        raise AssertionError("守卫读不懂这个文件的编码（只认 UTF-8），不能跳过"
                                             "（否则它不设防）：%s\n%s" % (path, e)) from None
                comments = _comments(path, src)
                if comments is None:
                    continue
                hits = []
                for lineno, text, is_head in comments:
                    kinds = tuple(name for name, rx in _RULES if rx.search(text))
                    if _HEAD[0] not in kinds and (
                            (is_head and _HEAD[1].search(_LEAD.sub("", text)))
                            or _INLINE.search(text)):
                        kinds = kinds + (_HEAD[0],)
                    if kinds:
                        hits.append((lineno, text, kinds))
                if hits:
                    rel = os.path.relpath(path, root).replace("\\", "/")
                    found[rel] = hits
    return found


def _counts(found):
    """{文件: {类别: 处数}}。按处数比：梳理时注释的文字会变，按片段比对没法用。"""
    out = {}
    for path, hits in found.items():
        c = out.setdefault(path, {})
        for _lineno, _text, kinds in hits:
            for k in kinds:
                c[k] = c.get(k, 0) + 1
    return out


def _diff(base, got):
    """(新增的, 已消失的)——两边都是 {文件: {类别: 处数}}。"""
    new, gone = {}, {}
    for path, kinds in got.items():
        for k, n in kinds.items():
            extra = n - base.get(path, {}).get(k, 0)
            if extra > 0:
                new.setdefault(path, {})[k] = extra
    for path, kinds in base.items():
        for k, n in kinds.items():
            less = n - got.get(path, {}).get(k, 0)
            if less > 0:
                gone.setdefault(path, {})[k] = less
    return new, gone


def _fmt(d):
    return "\n".join("  %s：%s" % (p, "、".join("%s +%d" % (k, n) for k, n in sorted(v.items())))
                     for p, v in sorted(d.items()))


def _samples(found, new, per=4):
    """新增的文件里，每一类抽几行原文（去掉注释符），方便定位是哪一句。"""
    rows = []
    for path, kinds in sorted(new.items()):
        for k in sorted(kinds):
            got = [(ln, _LEAD.sub("", " ".join(t.split()))[:48])
                   for ln, t, ks in found.get(path, []) if k in ks][:per]
            more = kinds[k] - len(got)
            rows.append("  %s【%s】%s%s" % (path, k, "；".join("%d:%s" % g for g in got),
                                           " …" if more > 0 else ""))
    return "\n".join(rows)


def _load_baseline():
    with open(BASELINE, encoding="utf-8") as f:
        return json.load(f)


def _write_baseline(counts):
    ordered = {p: dict(sorted(v.items())) for p, v in sorted(counts.items())}
    with open(BASELINE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(ordered, f, ensure_ascii=False, indent=1)
        f.write("\n")


# ---- 守卫本体 ----

def test_no_new_provenance_markers_in_comments():
    found = scan(ROOT)
    new, gone = _diff(_load_baseline(), _counts(found))
    assert not new, ("注释里新增了来历坐标（版本号 / 提交号 / 日期 / 评审轮次 / 内部编号）：\n%s\n%s\n%s"
                     % (_fmt(new), _samples(found, new), HOW_TO_FIX))
    assert not gone, ("这些来历坐标已经清掉了，基线要收紧——"
                      "python tests/test_comment_hygiene.py --update-baseline\n%s" % _fmt(gone))


# ---- 变异自检：扫描器在沙箱样本上「该报的报、不该报的不报」 ----

def _put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _kinds(found, rel):
    """{行号: {类别}}——比集合，不比顺序。"""
    return {ln: set(ks) for ln, _t, ks in found.get(rel, [])}


def test_scan_catches_every_spelling(tmp_path):
    """各扩展名的注释、每个类别的几种写法，都要抓到，行号落在注释所在的那一行。"""
    _put(tmp_path / "src" / "a.py", '''# -*- coding: utf-8 -*-
"""模块说明。开头带版本号：v3.5.36 做了什么。

带日期：2026-12-04、2026-11-30、2026.12.4 各算一处。
"""
import os

X = "v3.5.36 不是注释"          # 这一行尾有：a375R 与 a206A


def f():
    """a570 的做法。"""
    return os.sep  # 设计 6.11.4 与 D29、P2-4
''')
    _put(tmp_path / "tools" / "b.mjs", "// v4.1.0-a590：说明\n/* 审计 P1（同日）：块注释以轮次开头 */\n"
         "export const a = 1  // 行尾：2026-12-08\n")
    _put(tmp_path / "web" / "style" / "c.css", "/* a452（审计 P1）：… */\n.x{color:red} /* v3.4 */\n")
    _put(tmp_path / "web" / "d.html", "<!-- a244：说明 -->\n<div></div> <!-- 2026-11-24 用户令 -->\n")
    _put(tmp_path / "electron" / "e.nsh", "; 2026-11-23 用户令：保住数据\nName \"x\" ; 行尾 P1-2\n")
    # jsx：行注释、JSX 花括号里的块注释、行尾注释都认；属性字符串里的不算
    _put(tmp_path / "web" / "js" / "f.jsx", '''// v4.1.0-a590：说明
import { jsx } from "react/jsx-runtime";
export const A = () => (
  <div>{/* 审计 P1（同日）：JSX 里的注释 */}</div>
);
export const B = () => jsx("i", { "data-x": "{/* 不是注释 */}" });  // 行尾：2026-12-08
''')
    found = scan(str(tmp_path))
    k = _kinds(found, "src/a.py")
    assert k[2] == {"版本号"} and k[4] == {"日期"}
    assert k[8] == {"提交号"}, "行尾注释也要扫"
    assert k[12] == {"提交号"} and k[13] == {"内部编号"}      # docstring 首行、行尾注释
    assert _kinds(found, "tools/b.mjs") == {1: {"版本号", "提交号"}, 2: {"评审轮次"}, 3: {"日期"}}
    assert _kinds(found, "web/style/c.css") == {1: {"提交号"}, 2: {"版本号"}}, \
        "括号里的「审计」不是轮次开头：只认以轮次开头的"
    assert _kinds(found, "web/d.html") == {1: {"提交号"}, 2: {"日期"}}
    assert _kinds(found, "electron/e.nsh") == {1: {"日期"}, 2: {"内部编号"}}
    assert _kinds(found, "web/js/f.jsx") == {1: {"版本号", "提交号"}, 4: {"评审轮次"}, 6: {"日期"}}, \
        "jsx 花括号里的块注释从 /* 起认，属性字符串里的 /* */ 不算注释"


def test_scan_spares_what_is_not_provenance(tmp_path):
    """长得像但不是来历坐标的，一个都不许报：引号里的、代码里的、工具指令、标记注释、
    块中间提到的「审计」、外部事物的版本。"""
    _put(tmp_path / "src" / "ok.py", '''# -*- coding: utf-8 -*-
"""请求看门狗：卡住的请求到点转储。"""
import os  # noqa: E402
VERSION = "3.5.36"
TEAM = "a570"
URL = "http://127.0.0.1:8080/a570/v3.5/x?d=2026-12-04"
MULTI = """
这不是 docstring 的多行字符串：v3.5.36 与 2026-12-04 不算
"""
# Python 3.14 起这行输出变了；Node 20.11 同理；HTTP/1.1、IPv4、v4 feed 都不是版本号
# 审计卡降级成系统提示行（块首提到审计，但不是轮次）
# 下面的 D 盘路径与十六进制不是编号：D:\\x、0xD12、a1b2、a12、a12345
''')
    _put(tmp_path / "web" / "js" / "ok.js", '''// <team-panel>
/* eslint-disable no-unused-vars */
/** @type {number} */
export const a = 1;
const url = "http://x//v3.5";   // 字符串里的 // 不算注释起点
const re = /["']/;
// 评审要留给用户看（块首是「评审」但后面不是括号 / 编号）
''')
    _put(tmp_path / "web" / "js" / "ok.jsx", '''// <panel>
{/* 模块说明：评审要留给用户看 */}
const url = "http://x//v3.5";
export const A = ({ p }) => <a href={p} title="a /* b */">{p}</a>;
''')
    _put(tmp_path / "web" / "ok.html", '<div data-x="<!-- v3.5 -->"></div>\n')
    _put(tmp_path / "electron" / "ok.nsh", 'Name "前端控制台" ; 注释里没有坐标\n'
         'DetailPrint "颜色 #FFFFFF；分号;也算字符串"\n')
    assert scan(str(tmp_path)) == {}


def test_the_head_rule_strips_every_comment_sign(tmp_path):
    """「以轮次开头」要先去掉注释符再判：注释符有好几种，漏掉一种，那种文件里以轮次开头的
    注释就抓不到（真实副本上的变异抓到过 HTML 这种）；jsx 花括号里的块注释从 /* 起认。"""
    _put(tmp_path / "src" / "h.py", "# 审计 P2：说明\nx = 1  # 轻审 R2-2：说明\n")
    _put(tmp_path / "web" / "js" / "h.js", "// 对抗审 P1：说明\n/* 复核（问题一）：说明 */\n")
    _put(tmp_path / "web" / "js" / "h.jsx", "{/* 对抗审 P1：说明 */}\n// 复核（问题一）：说明\n")
    _put(tmp_path / "web" / "style" / "h.css", "/* 评审 P3：说明 */\n")
    _put(tmp_path / "web" / "h.html", "<!-- 复核 R3：说明 -->\n")
    _put(tmp_path / "electron" / "h.nsh", "; 终审 P1（同日）：说明\n")
    found = scan(str(tmp_path))
    assert _kinds(found, "src/h.py") == {1: {"评审轮次"}, 2: {"评审轮次"}}
    assert _kinds(found, "web/js/h.js") == {1: {"评审轮次"}, 2: {"评审轮次"}}
    assert _kinds(found, "web/js/h.jsx") == {1: {"评审轮次"}, 2: {"评审轮次"}}
    assert _kinds(found, "web/style/h.css") == {1: {"评审轮次"}}
    assert _kinds(found, "web/h.html") == {1: {"评审轮次"}}
    assert _kinds(found, "electron/h.nsh") == {1: {"评审轮次"}}
    # 括号里的轮次不在行首也要抓：「第 N 轮」说的是评审，不是别的轮次——样例里的都是真的
    _put(tmp_path / "src" / "i.py", "x = 1  # 光靠它挡不住（第七轮 R7-1 实测：隔离完全失效）\n"
                                    "y = 2  # 定时器登记到当前段（复审#5：随段删）\n"
                                    "z = 3  # 这是在说回合：第 3 轮对话结束后清空，没有括号也不算\n")
    assert _kinds(scan(str(tmp_path)), "src/i.py") == {1: {"评审轮次"}, 2: {"评审轮次"}}


def test_block_comments_span_lines(tmp_path):
    """跨行的块注释：中间的行整行算注释，块结束后面的代码行不再算。"""
    _put(tmp_path / "web" / "js" / "x.js", "/* 第一行\n * 第二行：v3.5\n */\nconst a = 1\n")
    _put(tmp_path / "web" / "y.html", "<!-- 第一行\n 第二行：a570\n -->\n<p></p>\n")
    k = _kinds(scan(str(tmp_path)), "web/js/x.js")
    assert list(k) == [2] and k[2] == {"版本号"}
    assert _kinds(scan(str(tmp_path)), "web/y.html") == {2: {"提交号"}}


def test_scan_reads_files_with_a_bom_and_refuses_to_skip_unparsable_ones(tmp_path):
    """带 UTF-8 BOM 的文件照样要扫；读不懂的 Python 文件不许静默跳过。"""
    p = tmp_path / "src" / "bom.py"
    _put(p, '"""v3.5.223 模块说明。"""\n')
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
    assert _kinds(scan(str(tmp_path)), "src/bom.py") == {1: {"版本号"}}
    _put(tmp_path / "tools" / "broken.py", "def f(:\n")
    with pytest.raises(AssertionError, match="不能跳过"):
        scan(str(tmp_path))
    p = tmp_path / "src" / "zz_gbk.js"           # 放在 src 下：它排在 tools 前面扫，先轮到它
    p.write_bytes("// 老文件不是 UTF-8\n".encode("gbk"))
    with pytest.raises(AssertionError, match="只认 UTF-8"):
        scan(str(tmp_path))


def test_binary_files_are_never_read_as_text(tmp_path):
    """扫描目录里混着图标、字体这类二进制文件：按扩展名筛掉，不许拿去按文本读。"""
    d = tmp_path / "electron" / "build"
    d.mkdir(parents=True)
    (d / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x9c\x9c")
    (d / "font.woff2").write_bytes(b"wOF2\x00\x9c")
    _put(d / "installer.nsh", "; 2026-11-23 用户令\n")
    assert list(scan(str(tmp_path))) == ["electron/build/installer.nsh"]


def test_diff_reports_both_directions():
    base = {"a.py": {"提交号": 2, "日期": 1}, "gone.py": {"版本号": 1}}
    got = {"a.py": {"提交号": 1, "版本号": 3}}
    new, gone = _diff(base, got)
    assert new == {"a.py": {"版本号": 3}}
    assert gone == {"a.py": {"提交号": 1, "日期": 1}, "gone.py": {"版本号": 1}}
    assert _diff({}, {}) == ({}, {})      # 两边都空：没有差异（空转的对照在下面）


def test_guard_fails_on_a_new_marker_in_a_sandbox(tmp_path, monkeypatch):
    """对照：在沙箱副本里新增一处来历坐标，守卫本体必须红（证明不是空转）。"""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "BASELINE", str(tmp_path / "b.json"))
    _put(tmp_path / "src" / "a.py", "# v3.5：存量\nx = 1\n")
    with open(tmp_path / "b.json", "w", encoding="utf-8") as f:
        json.dump({"src/a.py": {"版本号": 1}}, f)
    test_no_new_provenance_markers_in_comments()               # 原样：绿
    _put(tmp_path / "web" / "new.js", "// 2026-12-08 用户令\n")
    with pytest.raises(AssertionError, match="新增了来历坐标") as e:
        test_no_new_provenance_markers_in_comments()
    assert "web/new.js【日期】1:2026-12-08" in str(e.value), "报错要指出是哪个文件哪一行"
    _put(tmp_path / "web" / "new.js", "// 用户令：讲规则不带日期\n")
    test_no_new_provenance_markers_in_comments()               # 清掉：绿回来
    _put(tmp_path / "web" / "new.jsx", "// 2026-12-08 用户令\n")
    with pytest.raises(AssertionError, match="新增了来历坐标") as e:
        test_no_new_provenance_markers_in_comments()           # jsx 源同样设防（它的产物里注释已被剥掉）
    assert "web/new.jsx【日期】1:2026-12-08" in str(e.value)
    _put(tmp_path / "web" / "new.jsx", "// 用户令：讲规则不带日期\n")
    test_no_new_provenance_markers_in_comments()               # 清掉：绿回来
    _put(tmp_path / "src" / "a.py", "x = 1\n")                  # 存量也清了：基线要收紧
    with pytest.raises(AssertionError, match="基线要收紧"):
        test_no_new_provenance_markers_in_comments()
    _write_baseline(_counts(scan(str(tmp_path))))               # 收紧之后回到绿
    assert _load_baseline() == {}
    test_no_new_provenance_markers_in_comments()


if __name__ == "__main__":
    import pytest
    if "--update-baseline" in sys.argv:
        _write_baseline(_counts(scan(ROOT)))
        print("基线已更新：%s" % BASELINE)
        sys.exit(0)
    sys.exit(pytest.main([__file__, "-q"] + [a for a in sys.argv[1:]]))
