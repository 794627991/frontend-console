# -*- coding: utf-8 -*-
"""单个函数的长度守卫：150 行以内是常规，弹性到 200 行，再长不许（用户拍板「函数行数
上限取 150，弹性到 200 都可以，再长就不行」）。

为什么盯函数不盯文件：前端最长的一个函数两千多行——整个对话页就是一个函数，里面又
套着一百多个小函数；后端最长的一千三百多行。这种函数里的东西外面够不着，测试只能把
源码文字剪一段出来单独跑（剪出来的片段和真实页面里跑的不是同一份调用关系），改一个
小功能要在两千行里找上下文。文件可以长——一个大文件里全是小函数没有问题，函数不行。

扫 src、tools、tests 下的 Python（按语法树）与 web/js、electron 下的 JS 和 JSX 源（.js / .jsx / .cjs / .mjs）、src 下的
node 脚本（.js / .cjs / .mjs，都调 tools/js-tooling/fn-length.mjs；写 JSX 的模块量的是 .jsx 源，它的转译产物
.js 不量）。行数 = 函数首行到末行，含注释与空行；函数名带父链，同一个外层里同名的加序号。

tests/function_length_baseline.json 是超线的存量（{文件: {函数: 行数}}），必须与扫描
结果一致：新增或变长即红；缩短或拆掉之后要收紧基线——
    python tests/test_function_length.py --update-baseline
基线文件不存在时这条命令是初始化（登记现存的全部超线函数）；存在时只收紧——只会让
基线变小，新冒出来的超线函数不会被它收进基线（那是守卫本体该报的）。看现状用
    python tests/test_function_length.py --report
"""
import ast
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = os.path.join(ROOT, "tests", "function_length_baseline.json")
JS_TOOL = os.path.join(ROOT, "tools", "js-tooling", "fn-length.mjs")
PY_DIRS = ("src", "tools", "tests")
SKIP_DIRS = {"__pycache__", "node_modules", "vendor", ".temp", ".git"}
SOFT, HARD = 150, 200
# 扫描器空转的对照，两道：每个根目录读到的文件数、各语言的函数总数。真实工程里 src / tests /
# web/js 都有上百个文件，tools 与 electron 只有几个到十几个；突然少到下限以下说明路径搬走了
# 或解析坏了——那时「没有超线函数」不是结论。目录整个不在了同样要报，不许悄悄跳过它。
# src(js) 是 src 下的 node 脚本（扫描脚本单独记这一项，不和 Python 的 src 混在一起数）
MIN_FILES = {"src": 50, "tools": 8, "tests": 50, "web/js": 60, "electron": 4, "src(js)": 1}
MIN_PY_FUNCTIONS, MIN_JS_FUNCTIONS = 2000, 4000
HOW_TO_FIX = ("把要改的那一段从超线函数里搬出来：成独立的小函数（依赖显式传参、能直接"
              "调用和测试），原处只留一次调用；新写的函数超过 %d 行就拆。只是改了名字、"
              "行数没变：手工把基线里的旧名换成新名，提交信息里写明" % SOFT)


def _py_functions(path, src):
    """[(函数键, 行数)]。父链记外层函数与类；装饰器那一行不算进函数。"""
    tree = ast.parse(src, filename=path)
    out = []
    seen = {}

    def visit(node, trail):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                base = trail + "/" + child.name if trail else child.name
                if isinstance(child, ast.ClassDef):
                    visit(child, base)
                    continue
                n = seen.get(base, 0)
                seen[base] = n + 1
                out.append((base + ("#%d" % (n + 1) if n else ""),
                            child.end_lineno - child.lineno + 1))
                visit(child, base)
            else:
                visit(child, trail)

    visit(tree, "")
    return out


def scan_python(root):
    """({相对路径(正斜杠): {函数键: 行数}}, 函数总数, {目录: 读到的文件数})——只读扫描，不改
    任何文件。目录不在也记 0：空转对照据此把它报出来。

    源码里有带 UTF-8 BOM 的文件：读取必须用 utf-8-sig；解析失败不能静默跳过——那等于
    整个文件不设防。"""
    found = {}
    total = 0
    files = {}
    for sub in PY_DIRS:
        base = os.path.join(root, sub)
        files[sub] = 0
        if not os.path.isdir(base):
            continue
        for dp, dns, fns in os.walk(base):
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".")]
            for fn in sorted(fns):
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dp, fn)
                files[sub] += 1
                with open(path, encoding="utf-8-sig") as f:
                    src = f.read()
                try:
                    items = _py_functions(path, src)
                except SyntaxError as e:
                    raise AssertionError("守卫读不懂这个文件，不能跳过（否则它不设防）："
                                         "%s\n%s" % (path, e)) from None
                total += len(items)
                if items:
                    found[os.path.relpath(path, root).replace("\\", "/")] = dict(items)
    return found, total, files


def scan_js(root):
    """同 scan_python 的口径；JS 靠 node 解析。没有 node、脚本不在、脚本报错、跑不完都直接
    抛——不许退成「没扫到」。"""
    if not shutil.which("node"):
        raise AssertionError("找不到 node：函数长度守卫要靠它解析 JS，不能跳过")
    if not os.path.isfile(JS_TOOL):
        raise AssertionError("找不到 JS 扫描脚本，不能跳过：" + JS_TOOL)
    try:
        proc = subprocess.run(["node", JS_TOOL, "--root", os.path.abspath(root)],
                              capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise AssertionError("JS 函数长度扫描超时（180 秒），不能跳过") from None
    if proc.returncode != 0:
        raise AssertionError("JS 函数长度扫描失败，不能跳过：\n%s"
                             % proc.stderr.decode("utf-8", "replace")[:2000])
    data = json.loads(proc.stdout.decode("utf-8"))
    return data["result"], data["functions"], data["fileCounts"]


def _over(found):
    """只留超过绝对上限的。"""
    out = {}
    for path, fns in found.items():
        kept = {k: n for k, n in fns.items() if n > HARD}
        if kept:
            out[path] = kept
    return out


def _diff(base, got):
    """(新增或变长的, 该收紧的)。该收紧的记 [基线里的行数, 现在的行数或 None]。
    基线里 `_` 开头的键是注解，不参与比较。"""
    new, gone = {}, {}
    for path, fns in got.items():
        for key, n in fns.items():
            old = base.get(path, {}).get(key)
            if old is None or n > old:
                new.setdefault(path, {})[key] = (n, old)
    for path, fns in base.items():
        if path.startswith("_"):
            continue
        for key, old in fns.items():
            now = got.get(path, {}).get(key)
            if now is None or now < old:
                gone.setdefault(path, {})[key] = [old, now]
    return new, gone


def _tighten(base, got):
    """收紧后的基线：只留还在的条目，行数取更小的那个。新出现的、变长的一律不收。"""
    out = {}
    for path, fns in base.items():
        if path.startswith("_"):
            continue
        kept = {key: min(old, got[path][key]) for key, old in fns.items()
                if key in got.get(path, {})}
        if kept:
            out[path] = kept
    return out


def _fmt_new(d):
    return "\n".join("  %s：%s" % (p, "、".join(
        "`%s` %d 行%s" % (k, n, "（基线 %d 行，变长了）" % old if old is not None else "")
        for k, (n, old) in sorted(v.items()))) for p, v in sorted(d.items()))


def _fmt_gone(d):
    return "\n".join("  %s：%s" % (p, "、".join(
        "`%s` 基线 %d 行%s" % (k, old, "，现在 %d 行" % now if now is not None else "，已不在超线名单里")
        for k, (old, now) in sorted(v.items()))) for p, v in sorted(d.items()))


def _load_baseline():
    with open(BASELINE, encoding="utf-8") as f:
        return json.load(f)


def _write_baseline(counts):
    """按给定内容重写基线。`_notes`（人工写的「这个函数为什么暂时不拆」）原样带过去，
    只丢掉已经不在名单里的文件的注解。"""
    try:
        old_notes = _load_baseline().get("_notes", {})
    except (OSError, ValueError):
        old_notes = {}
    if not isinstance(old_notes, dict):
        old_notes = {}
    ordered = {p: dict(sorted(v.items())) for p, v in sorted(counts.items())}
    notes = {"_notes": {p: why for p, why in sorted(old_notes.items()) if p in ordered}}
    with open(BASELINE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(dict(notes, **ordered), f, ensure_ascii=False, indent=1)
        f.write("\n")


# ---- 守卫本体 ----

def _assert_not_idle(py, js):
    """空转对照：每个根目录读到的文件数、各语言的函数总数都要过下限——守卫本体与 --report
    共用这一道，现状一览也不许在空转的结果上出数。"""
    counts = dict(py[2])
    counts.update(js[2])
    low = ["%s（%d 个）" % (sub, counts.get(sub, 0))
           for sub, want in sorted(MIN_FILES.items()) if counts.get(sub, 0) < want]
    assert not low, ("扫描器空转：这些目录读到的文件太少或整个不在——%s——"
                     "路径搬走了还是解析坏了？这时「没有超线函数」不是结论" % "、".join(low))
    n_py, n_js = py[1], js[1]
    assert n_py >= MIN_PY_FUNCTIONS and n_js >= MIN_JS_FUNCTIONS, (
        "扫描器空转：Python 只数到 %d 个函数、JS 只数到 %d 个（应不少于 %d / %d）——"
        "路径搬走了还是解析坏了？这时「没有超线函数」不是结论"
        % (n_py, n_js, MIN_PY_FUNCTIONS, MIN_JS_FUNCTIONS))


def _scan_all():
    """全量扫描里超过绝对上限的那部分，先过空转对照。"""
    py, js = scan_python(ROOT), scan_js(ROOT)
    _assert_not_idle(py, js)
    return _over(dict(py[0], **js[0]))


def test_no_function_grows_past_the_limit():
    new, gone = _diff(_load_baseline(), _scan_all())
    assert not new, ("有函数超过 %d 行（新写的，或者存量变长了）：\n%s\n%s"
                     % (HARD, _fmt_new(new), HOW_TO_FIX))
    assert not gone, ("这些超线函数已经拆短或不在名单里了，基线要收紧——"
                      "python tests/test_function_length.py --update-baseline\n%s"
                      % _fmt_gone(gone))


# ---- 变异自检：扫描器在沙箱样本上「该报的报、不该报的不报」 ----

def _put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _lines(head, body, times, tail=""):
    """拼一个函数：首行 + 重复的体 + 收尾，返回 (源码, 函数行数)。"""
    return head + body * times + tail, 1 + times + (1 if tail else 0)


def test_python_scan_counts_each_function_on_its_own(tmp_path):
    """类的方法、嵌套函数各算各的；装饰器那一行不算；同名嵌套函数加序号。"""
    _put(tmp_path / "src" / "a.py",
         "import functools\n"
         "class A:\n"
         "    @functools.cache\n"                   # 装饰器：不算进函数
         "    def big(self):\n"                      # big：1 + 205 + 13 + 2 + 1
         + "        x = 1\n" * 205
         + "        def inner():\n"                  # 第一个 inner：13 行
         + "            return 2\n" * 12
         + "        def inner():\n"                  # 第二个 inner：2 行
         "            pass\n"
         "        return inner\n"
         "\n"
         "def small():\n"
         "    pass\n")
    found, total, files = scan_python(str(tmp_path))
    assert found == {"src/a.py": {"A/big": 222, "A/big/inner": 13, "A/big/inner#2": 2,
                                  "small": 2}}
    assert total == 4
    assert files == {"src": 1, "tools": 0, "tests": 0}, "不在的目录记 0，不悄悄跳过"


def test_python_scan_reads_bom_and_refuses_to_skip_unparsable_ones(tmp_path):
    """带 UTF-8 BOM 的照扫；读不懂的文件不许静默跳过；依赖与缓存目录里的不扫。"""
    p = tmp_path / "src" / "bom.py"
    _put(p, "def f():\n    pass\n")
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
    _put(tmp_path / "src" / "node_modules" / "k" / "z.py", "def h():\n    pass\n")
    _put(tmp_path / "tests" / "__pycache__" / "y.py", "def i():\n    pass\n")
    found, total, files = scan_python(str(tmp_path))
    assert found == {"src/bom.py": {"f": 2}} and total == 1
    assert files == {"src": 1, "tools": 0, "tests": 0}, "依赖与缓存目录里的不读"
    _put(tmp_path / "tools" / "broken.py", "def f(:\n")
    with pytest.raises(AssertionError, match="不能跳过"):
        scan_python(str(tmp_path))


def test_js_scan_counts_every_kind_of_function(tmp_path):
    """声明的、箭头的、对象里的、类方法、原型上挂的都算，名字带父链（含类名）；
    vendor 不扫。"""
    arrow, n_arrow = _lines("  const arrow = () => {\n", "    x += 1;\n", 12, "  };\n")
    _put(tmp_path / "web" / "js" / "a.js",
         "function outer() {\n  let x = 0;\n" + arrow
         + "  const obj = { onX() { return 1; } };\n"
           "  class K { method() { return 2; } }\n"
           "  X.prototype.y = function () {};\n"
           "  return obj;\n}\n"
           "function dup() { return 1; }\n{ function dup() { return 2; } }\n")   # 块级同名：加序号
    _put(tmp_path / "web" / "js" / "vendor" / "lib.js",
         "function v() {\n" + "  return 1;\n" * 300 + "}\n")
    found, total, files = scan_js(str(tmp_path))
    assert total == 7
    assert files == {"web/js": 1, "electron": 0, "src(js)": 0}, "vendor 不读；不在的目录记 0"
    assert found["web/js/a.js"] == {
        "outer": 7 + n_arrow, "outer/arrow": n_arrow, "outer/onX": 1,
        "outer/K/method": 1, "outer/X.prototype.y": 1, "dup": 1, "dup#2": 1}


def test_js_scan_refuses_to_run_without_the_tool(tmp_path, monkeypatch):
    """JS 这一半不许退成「没扫到」：脚本不在、脚本读不懂文件，都要报。"""
    _put(tmp_path / "web" / "js" / "a.js", "function f() {}\n")
    monkeypatch.setattr(sys.modules[__name__], "JS_TOOL", str(tmp_path / "nope.mjs"))
    with pytest.raises(AssertionError, match="找不到 JS 扫描脚本"):
        scan_js(str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "JS_TOOL",
                        os.path.join(ROOT, "tools", "js-tooling", "fn-length.mjs"))
    _put(tmp_path / "electron" / "bad.js", "function f( {\n")
    with pytest.raises(AssertionError, match="不能跳过"):
        scan_js(str(tmp_path))


def test_js_scan_measures_the_jsx_source_and_skips_its_build_output(tmp_path):
    """写 JSX 的模块量的是 .jsx 源：同名 .js 是转译产物，注释被剥掉，同一个函数量出来短一大截。
    带产物标记头的 .js 不量（同一个函数不计两遍）；JSX 属性里的箭头函数也量。"""
    body = "    x += 1;\n"
    _put(tmp_path / "web" / "js" / "panel.jsx",
         "export function Wide({ a }) {\n" + "  // 为什么这么写\n" * 120 + body * 200
         + "  return <div className=\"x\" onClick={() => a + 1}>{a}</div>;\n}\n"
         "export const Box = () => (\n  <>\n    {/* 一段说明 */}\n    <i />\n  </>\n);\n")
    _put(tmp_path / "web" / "js" / "panel.js",
         "// 转译产物：源是同目录的 panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs\n"
         "export function Wide({ a }) {\n" + body * 200 + "  return null;\n}\n")
    found, total, files = scan_js(str(tmp_path))
    assert files == {"web/js": 2, "electron": 0, "src(js)": 0}, "源与产物各算一个读到的文件"
    assert list(found) == ["web/js/panel.jsx"], "产物不量：量的只有 .jsx 源"
    assert found["web/js/panel.jsx"] == {"Wide": 323, "Wide/(匿名)": 1, "Box": 6}
    assert total == 3


def test_js_scan_measures_node_scripts_under_src(tmp_path, monkeypatch):
    """src 下的 node 脚本也在扫描面里（随包的脚本运行器是 CommonJS）：.cjs / .js 按脚本解析、.mjs 按模块解析，
    vendor 与 node_modules 里的不读；读不懂的照样报，不许因为它是 .cjs 就悄悄跳过。"""
    long = "function run(cfg, io) {\n  let x = 0;\n" + "  x += 1;\n" * HARD + "}\n"     # HARD + 3 行
    _put(tmp_path / "src" / "harness" / "w" / "worker.cjs",
         "'use strict';\n// 头注里有一段说明\nconst vm = require('node:vm');\n"
         "module.exports = { run, setup: function (o) { return o; } };\n" + long)
    _put(tmp_path / "src" / "harness" / "w" / "table.mjs", "export const pick = (a) => a;\n")
    _put(tmp_path / "src" / "node_modules" / "k" / "dep.cjs", long)
    found, total, files = scan_js(str(tmp_path))
    assert files == {"web/js": 0, "electron": 0, "src(js)": 2}, "依赖目录里的不读；不在的目录记 0"
    assert found == {"src/harness/w/worker.cjs": {"run": HARD + 3, "setup": 1},
                     "src/harness/w/table.mjs": {"pick": 1}}
    assert total == 3
    # 守卫本体：src 下的脚本里冒出一个超线函数，要红，报的路径是这个脚本
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "BASELINE", str(tmp_path / "b.json"))
    monkeypatch.setattr(mod, "MIN_PY_FUNCTIONS", 0)
    monkeypatch.setattr(mod, "MIN_JS_FUNCTIONS", 0)
    monkeypatch.setattr(mod, "MIN_FILES", {"src(js)": 2})
    _write_baseline({})
    with pytest.raises(AssertionError, match=r"src/harness/w/worker\.cjs：`run` %d 行" % (HARD + 3)):
        test_no_function_grows_past_the_limit()
    _write_baseline(_scan_all())                                   # 登记之后：这一个不再报
    test_no_function_grows_past_the_limit()
    _put(tmp_path / "src" / "harness" / "w" / "broken.cjs", "function f( {\n")
    with pytest.raises(AssertionError, match="不能跳过"):
        _scan_all()
    os.remove(tmp_path / "src" / "harness" / "w" / "broken.cjs")
    os.remove(tmp_path / "src" / "harness" / "w" / "table.mjs")      # 少到一个：空转对照报出来
    with pytest.raises(AssertionError, match=r"src\(js\)（1 个）"):
        _scan_all()


def test_js_scan_measures_node_scripts_under_web_and_electron(tmp_path, monkeypatch):
    """扩展名的口径三个目录一致：web/js 与 electron 下的 .cjs / .mjs 同样在扫描面里（.cjs 按脚本、.mjs 按模块）。
    这两个目录里现在还没有 node 脚本——谁放一个进去，里面冒出超线函数照样要红。"""
    long = "function run(cfg, io) {\n  let x = 0;\n" + "  x += 1;\n" * HARD + "}\n"     # HARD + 3 行
    _put(tmp_path / "web" / "js" / "harness" / "helper.cjs",
         "'use strict';\nmodule.exports = { run, setup: function (o) { return o; } };\n" + long)
    _put(tmp_path / "electron" / "tools" / "table.mjs", "export const pick = (a) => a;\n")
    found, total, files = scan_js(str(tmp_path))
    assert files == {"web/js": 1, "electron": 1, "src(js)": 0}, "不在的目录记 0"
    assert found == {"web/js/harness/helper.cjs": {"run": HARD + 3, "setup": 1}, "electron/tools/table.mjs": {"pick": 1}}
    assert total == 3
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "BASELINE", str(tmp_path / "b.json"))
    monkeypatch.setattr(mod, "MIN_PY_FUNCTIONS", 0)
    monkeypatch.setattr(mod, "MIN_JS_FUNCTIONS", 0)
    monkeypatch.setattr(mod, "MIN_FILES", {"web/js": 1, "electron": 1})
    _write_baseline({})
    with pytest.raises(AssertionError, match=r"web/js/harness/helper\.cjs：`run` %d 行" % (HARD + 3)):
        test_no_function_grows_past_the_limit()


def test_the_build_mark_the_scanner_skips_is_the_one_the_builder_writes():
    """扫描脚本凭首行的产物标记跳过转译产物，标记手写在两处：转译那边改了、扫描这边没跟上，产物就被
    当成手写源来量（同一个函数计两遍，量的还是剥了注释的那一份）。两处必须逐字相等；提取不到就报，
    不许因为没读到而碰巧「相等」。"""
    import re

    def literal(path, name):
        with open(path, encoding="utf-8-sig") as f:
            m = re.search(r"^const %s = '(.*)';$" % name, f.read(), re.M)
        assert m, "%s 里找不到 %s 的定义（写法变了要同步这个用例）" % (os.path.basename(path), name)
        return m.group(1)

    scanner = literal(JS_TOOL, "BUILD_MARK")
    builder = literal(os.path.join(ROOT, "tools", "web-build", "build.mjs"), "MARK")
    assert scanner == builder, (scanner, builder)
    assert scanner, "标记是空串：空的 startsWith 永远为真，所有 .js 都不被量"


def test_diff_and_tighten_report_both_directions():
    base = {"_notes": {"a.py": "为什么暂时不拆"},
            "a.py": {"build": 300, "old": 250}, "gone.py": {"x": 220}}
    got = {"a.py": {"build": 320, "old": 240, "fresh": 201}}
    new, gone = _diff(base, got)
    assert new == {"a.py": {"build": (320, 300), "fresh": (201, None)}}
    assert gone == {"a.py": {"old": [250, 240]}, "gone.py": {"x": [220, None]}}
    assert _diff({}, {}) == ({}, {})      # 两边都空：没有差异（空转的对照在下面）
    assert _tighten(base, got) == {"a.py": {"build": 300, "old": 240}}


def test_guard_fails_on_a_new_or_grown_function_in_a_sandbox(tmp_path, monkeypatch):
    """对照：在沙箱里新增一个超线函数、让存量变长、把存量拆短，守卫本体都要有反应
    （证明不是空转）。"""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "BASELINE", str(tmp_path / "b.json"))
    monkeypatch.setattr(sys.modules[__name__], "MIN_PY_FUNCTIONS", 0)
    monkeypatch.setattr(sys.modules[__name__], "MIN_JS_FUNCTIONS", 0)
    monkeypatch.setattr(sys.modules[__name__], "MIN_FILES", {}, raising=False)
    src, n = _lines("def f():\n", "    x = 1\n", 220)
    assert n > HARD
    _put(tmp_path / "src" / "a.py", src)
    _write_baseline(_over(scan_python(str(tmp_path))[0]))
    assert _load_baseline() == {"_notes": {}, "src/a.py": {"f": n}}
    test_no_function_grows_past_the_limit()                      # 原样：绿（存量在基线里）

    just_under, _ = _lines("def g():\n", "    y = 1\n", HARD - 1)
    _put(tmp_path / "src" / "new.py", just_under)                 # 正好 200 行：弹性区内
    test_no_function_grows_past_the_limit()
    _put(tmp_path / "src" / "new.py", just_under + "    z = 1\n")
    with pytest.raises(AssertionError, match="新写的，或者存量变长了"):
        test_no_function_grows_past_the_limit()
    _put(tmp_path / "src" / "new.py", "def g():\n    return 1\n")
    test_no_function_grows_past_the_limit()

    _put(tmp_path / "src" / "a.py", src + "    x = 2\n")         # 存量变长
    with pytest.raises(AssertionError, match="`f` %d 行（基线 %d 行，变长了）" % (n + 1, n)):
        test_no_function_grows_past_the_limit()
    _put(tmp_path / "src" / "a.py", src)

    js = "function h() {\n  let z = 0;\n" + "  z += 1;\n" * HARD + "}\n"   # JS 这一半同样拦
    _put(tmp_path / "web" / "js" / "k.js", js)
    with pytest.raises(AssertionError, match="web/js/k.js"):
        test_no_function_grows_past_the_limit()
    _put(tmp_path / "web" / "js" / "k.js", "function h() {}\n")
    test_no_function_grows_past_the_limit()

    _put(tmp_path / "src" / "k.cjs",                                 # src 下的 node 脚本同样拦
         "'use strict';\nfunction h() {\n  let z = 0;\n" + "  z += 1;\n" * HARD + "}\nmodule.exports = { h };\n")
    with pytest.raises(AssertionError, match="src/k.cjs"):
        test_no_function_grows_past_the_limit()
    _put(tmp_path / "src" / "k.cjs", "'use strict';\nmodule.exports = { h: () => 1 };\n")
    test_no_function_grows_past_the_limit()

    _put(tmp_path / "src" / "a.py", "def f():\n" + "    x = 1\n" * 100)   # 存量拆到线下
    with pytest.raises(AssertionError, match="基线要收紧"):
        test_no_function_grows_past_the_limit()
    _write_baseline(_tighten(_load_baseline(), _scan_all()))
    assert _load_baseline() == {"_notes": {}}, "收紧之后基线是空的"
    test_no_function_grows_past_the_limit()                      # 收紧之后回到绿

    # JSX 源里注释撑高的超线函数：报的是 .jsx 源的行数；同名产物自己也超线，但不量、不重复报
    _put(tmp_path / "web" / "js" / "panel.jsx",
         "export function Wide({ a }) {\n" + "  // 为什么这么写\n" * 120 + "    x += 1;\n" * 200
         + "  return <div className=\"x\">{a}</div>;\n}\n")
    _put(tmp_path / "web" / "js" / "panel.js",
         "// 转译产物：源是同目录的 panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs\n"
         "export function Wide({ a }) {\n" + "    x += 1;\n" * 200 + "  return null;\n}\n")
    # （条目后只对「存量变长了」带括注；新写的函数在标题里说）
    with pytest.raises(AssertionError, match=r"web/js/panel\.jsx：`Wide` 323 行") as e:
        test_no_function_grows_past_the_limit()
    assert "panel.js'" not in str(e.value) and "panel.js：" not in str(e.value), \
        "产物不量：同一个函数只按 .jsx 源报一次"


def test_scan_goes_red_when_a_whole_directory_is_missing(tmp_path, monkeypatch):
    """对照：某个根目录整个不在了（一个文件都没读到）——扫描器要报空转，不能悄悄跳过它；
    补上之后不报。下限按沙箱的现状设：每个目录一个文件。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "MIN_PY_FUNCTIONS", 0)
    monkeypatch.setattr(mod, "MIN_JS_FUNCTIONS", 0)
    monkeypatch.setattr(mod, "MIN_FILES", {"src": 1, "tools": 1, "tests": 1, "web/js": 1, "electron": 1, "src(js)": 1},
                        raising=False)
    _put(tmp_path / "src" / "a.py", "def f():\n    pass\n")
    _put(tmp_path / "tests" / "t.py", "def g():\n    pass\n")
    _put(tmp_path / "web" / "js" / "a.js", "function h() {}\n")
    _put(tmp_path / "electron" / "main.js", "function i() {}\n")
    _put(tmp_path / "src" / "w" / "worker.cjs", "module.exports = { run: () => 1 };\n")
    with pytest.raises(AssertionError, match="tools（0 个）"):      # 只有 tools 没有
        _scan_all()
    _put(tmp_path / "tools" / "x.py", "def k():\n    pass\n")
    _scan_all()                                                     # 六个目录都读到了：不报
    os.remove(tmp_path / "electron" / "main.js")
    with pytest.raises(AssertionError, match="electron（0 个）"):
        _scan_all()
    _put(tmp_path / "electron" / "main.js", "function i() {}\n")
    os.remove(tmp_path / "src" / "w" / "worker.cjs")               # src 下的脚本一个不剩（搬走了、改了扩展名）
    with pytest.raises(AssertionError, match=r"src\(js\)（0 个）"):
        _scan_all()


def test_update_baseline_never_takes_in_a_new_one(tmp_path, monkeypatch):
    """更新基线只会变小：新增的超线函数不会被它收进去（收了就等于没有守卫）。"""
    monkeypatch.setattr(sys.modules[__name__], "BASELINE", str(tmp_path / "b.json"))
    base = {"_notes": {"a.py": "为什么暂时不拆"}, "a.py": {"f": 230}}
    _write_baseline(base)
    got = {"a.py": {"f": 250, "fresh": 400}, "b.py": {"g": 300}}
    _write_baseline(_tighten(_load_baseline(), got))
    assert _load_baseline() == {"_notes": {"a.py": "为什么暂时不拆"}, "a.py": {"f": 230}}


def _report():
    """现状一览：超线存量按行数从大到小，外加弹性区（常规上限到绝对上限之间）的数量。"""
    py, js = scan_python(ROOT), scan_js(ROOT)
    _assert_not_idle(py, js)
    n_py, n_js = py[1], js[1]
    allf = dict(py[0], **js[0])
    over = _over(allf)
    soft = sum(1 for m in allf.values() for n in m.values() if SOFT < n <= HARD)
    print("函数 %d 个（Python %d、JS %d）" % (n_py + n_js, n_py, n_js))
    print("超过 %d 行：%d 个；%d 到 %d 行（弹性区）：%d 个"
          % (HARD, sum(len(m) for m in over.values()), SOFT, HARD, soft))
    for n, key, path in sorted(((n, k, p) for p, m in over.items() for k, n in m.items()),
                               reverse=True):
        print("  %5d  %-46s %s" % (n, key[:46], path))


if __name__ == "__main__":
    import pytest
    if "--report" in sys.argv:
        _report()
        sys.exit(0)
    if "--update-baseline" in sys.argv:
        if os.path.exists(BASELINE):
            _write_baseline(_tighten(_load_baseline(), _scan_all()))
            print("基线已收紧：%s" % BASELINE)
        else:
            _write_baseline(_scan_all())
            print("基线已初始化（登记现存的超线函数）：%s" % BASELINE)
        sys.exit(0)
    sys.exit(pytest.main([__file__, "-q"] + [a for a in sys.argv[1:]]))
