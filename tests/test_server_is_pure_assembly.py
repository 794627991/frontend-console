# -*- coding: utf-8 -*-
"""组装根不直接 import 业务域的静态守卫（积木 2.0 的 B3）。

组装根 = src/server.py（主进程）、src/worker_app.py（worker）、src/main.py（入口分派）。
它们是「把各域装到一起」的那一层。积木 2.0 的验收判据——「物理删掉任意一个非底座域
目录、不改其他文件、整台工具照常起、其余域照常跑」——前提是组装根在导入期不依赖
任何业务域，运行期的依赖也都有降级。

两条规则：

1. **模块顶层一条都不许有**。顶层 = 模块体里导入期会执行到的语句（不含函数 / lambda
   体，类体算）。两处是设计明文保留的形态，整块不算：
   - ``if __name__ == "__main__":`` 块——脚本直跑才执行；
   - 顶层 ``if not CLAUDE_OFFLOAD:`` 块——单进程形态专属。能力表按进程隔离，这一块里的
     依赖改成函数内查表会被判成「offload 形态的主进程里查不到」（tests/test_capability.py
     的进程传播规则），所以它保留直接 import，归规则 2 登记。

2. **其余位置（函数体内、上面两块里）的逐条登记**在 tests/assembly_roots_baseline.json
   （{文件: {语句: 处数}}），必须与扫描结果完全一致：新增即红；改掉之后也要收紧基线::

       python tests/test_server_is_pure_assembly.py --update-baseline

   每一条都必须在 ``_notes`` 里写清为什么还留着（{文件: {语句: 原因}}）——登记例外是
   判定记录，没有原因的登记不算数。

认的写法：``import src.x.y`` / ``from src.x.y import …`` / ``from src import x, y`` /
相对导入（组装根在 src 根下，一律按 src 根解读：``from .x import`` 依赖 ``src.x``，
``from . import x`` 等价 ``from src import x``）/ ``importlib.import_module("src.x…")`` /
``__import__("src…")`` 的字面量参数（含给 importlib / import_module 起别名后的调用）。
不算业务域的：``src.core.*``、``src.app_state``、组装根彼此的引用（server / worker_app /
main / build）。
"""
import ast
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = os.path.join(ROOT, "tests", "assembly_roots_baseline.json")
# 三个组装根。build.py 是打包工具链，不是运行时的组装根，不在此列。
ASSEMBLY_ROOTS = ("src/server.py", "src/worker_app.py", "src/main.py")
# src 下不算业务域的：底座（app_state）、框架（core）、组装根彼此
NON_BUSINESS = {"core", "app_state", "server", "worker_app", "main", "build"}
_INLINE_GUARDS = {"not CLAUDE_OFFLOAD"}      # ast.unparse 的写法；与 test_capability 同款
HOW_TO_FIX = ("组装根不直接 import 业务域：同进程、按声明可达的，在函数体内经能力表取"
              "（capability.lookup(\"域\", \"子模块\")，提供方插件在它的 plugin.py 里补 provides）；"
              "单进程形态专属的放顶层 `if not CLAUDE_OFFLOAD:` 块；确属跨进程 / 入口分派的"
              "直接 import 写进基线，并在 _notes 里写明原因")


def _is_main_guard(node):
    """顶层 `if __name__ == "__main__":`（两种比较顺序都算）。"""
    if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
            and len(node.test.ops) == 1 and isinstance(node.test.ops[0], ast.Eq)):
        return False
    sides = [node.test.left] + list(node.test.comparators)
    names = [s.id for s in sides if isinstance(s, ast.Name)]
    consts = [s.value for s in sides if isinstance(s, ast.Constant)]
    return names == ["__name__"] and consts == ["__main__"]


def _is_exempt_block(node):
    return isinstance(node, ast.If) and (
        _is_main_guard(node) or ast.unparse(node.test) in _INLINE_GUARDS)


def _module_level(tree):
    """(顶层节点 id 集合)。顶层 = 模块体里导入期会执行到的语句：不含函数 / lambda 体
    （运行到才执行）；类体在导入期执行，算。两个豁免块整块不算（见文件头）。"""
    top = set()

    def walk(n):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return                         # 运行到才执行：整个函数体不算顶层
        top.add(id(n))
        for c in ast.iter_child_nodes(n):
            walk(c)

    for stmt in tree.body:
        if _is_exempt_block(stmt):
            continue
        walk(stmt)
    return top


def _imports(tree):
    """[(节点, 涉及的 src.* 模块名)]——全文件所有 import 语句，外加 importlib.import_module
    / __import__ 的字面量参数（含给 importlib / import_module 起过别名的调用）。一条语句
    可以涉及几个名字（``from src import a, b``、``from . import a, b``）。"""
    # 导入相关名字的别名表：import importlib as il → il 指向 importlib；
    # from importlib import import_module as im → im 指向 importlib.import_module。
    # 别名之后的调用（il.import_module("src.x") / im("src.x")）同样是导入
    alias = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    alias[a.asname] = a.name
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.asname:
                    alias[a.asname] = (node.module + "." if node.module else "") + a.name
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.extend((node, a.name) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                mods = [node.module or ""]
                if node.module == "src":
                    mods += ["src." + a.name for a in node.names]
            else:
                # 相对导入一律按「组装根在 src 根下」解读：from .x import y 依赖的是
                # src.x 这个包，记它即可（不展开 y——它可能是子模块也可能是别的名字）。
                # 没有 x 的 from . import a, b 与 from src import a, b 等价，逐个名字记。
                # 层级再往上（from ..x）在 src 根下运行期就会报错，但文件将来下沉一层
                # 它就是 src.x——同样按 src.x 记，宁可多报
                base = "src"
                if node.module:
                    base += "." + node.module
                mods = [base]
                if not node.module:
                    mods += ["src." + a.name for a in node.names]
            out.extend((node, m) for m in mods)
        elif isinstance(node, ast.Call):
            f = node.func
            # 内建 __import__ 的裸名；import_module 的裸名或别名（from importlib import
            # import_module [as im]）；<叫 importlib 的名字或它的别名>.import_module(…)。
            # 别的对象上同名的方法不是导入（静态上认不出它导的是什么，不猜）
            is_dynamic = (
                isinstance(f, ast.Name) and (
                    f.id in ("import_module", "__import__")
                    or alias.get(f.id) in ("import_module", "__import__", "importlib.import_module"))
                or (isinstance(f, ast.Attribute) and f.attr == "import_module"
                    and isinstance(f.value, ast.Name)
                    and (f.value.id == "importlib" or alias.get(f.value.id) == "importlib")))
            a0 = node.args[0] if node.args else None
            if (is_dynamic and isinstance(a0, ast.Constant) and isinstance(a0.value, str)):
                out.append((node, a0.value))
    return out


def _is_business(mod):
    parts = mod.split(".")
    return len(parts) >= 2 and parts[0] == "src" and parts[1] not in NON_BUSINESS


def scan(root):
    """{"files": [扫到的组装根], "top": {文件: [(行号, 语句)]}, "all": {文件: [(行号, 语句)]}}
    ——只读扫描，不改任何文件。三个组装根一个都读不到就报：跳过等于它不设防。

    源码里有带 UTF-8 BOM 的文件：读取用 utf-8-sig，否则 BOM 留在首字符、ast.parse 报
    U+FEFF；解析失败同样不能静默跳过。"""
    out = {"files": [], "top": {}, "all": {}}
    for rel in ASSEMBLY_ROOTS:
        path = os.path.join(root, *rel.split("/"))
        if not os.path.isfile(path):
            raise AssertionError("组装根 %s 读不到——守卫不能跳过它（否则它不设防）" % rel)
        with open(path, encoding="utf-8-sig") as f:
            src = f.read()
        try:
            tree = ast.parse(src, filename=path)
        except SyntaxError as e:
            raise AssertionError("守卫读不懂这个文件，不能跳过（否则它不设防）："
                                 "%s\n%s" % (path, e)) from None
        out["files"].append(rel)
        top = _module_level(tree)
        for node, mod in _imports(tree):
            if not _is_business(mod):
                continue
            item = (node.lineno, ast.unparse(node))
            out["all"].setdefault(rel, []).append(item)
            if id(node) in top:
                out["top"].setdefault(rel, []).append(item)
        # 没有就明写空列表：「扫到了、确实没有」与「没扫到」要分得开
        out["all"][rel] = sorted(out["all"].get(rel, []))
        out["top"][rel] = sorted(out["top"].get(rel, []))
    return out


def _counts(found):
    """{文件: {去空白的语句: 处数}}——比行号稳：行号随编辑漂移，语句不漂。"""
    out = {}
    for path, hits in found.items():
        c = out.setdefault(path, {})
        for _lineno, seg in hits:
            k = " ".join(seg.split())
            c[k] = c.get(k, 0) + 1
    return out


def _diff(base, got):
    """(新增的, 已消失的)——两边都是 {文件: {语句: 处数}}。基线里 `_` 开头的键是注解
    （_notes），不参与比较。"""
    new, gone = {}, {}
    for path, segs in got.items():
        for seg, n in segs.items():
            extra = n - base.get(path, {}).get(seg, 0)
            if extra > 0:
                new.setdefault(path, {})[seg] = extra
    for path, segs in base.items():
        if path.startswith("_"):
            continue
        for seg, n in segs.items():
            less = n - got.get(path, {}).get(seg, 0)
            if less > 0:
                gone.setdefault(path, {})[seg] = less
    return new, gone


def _missing_notes(base, got):
    """[(文件, 语句)]：扫描到了、基线里也登记了，但没有写原因的。"""
    notes = base.get("_notes", {})
    return [(path, seg) for path, segs in got.items() for seg in segs
            if not notes.get(path, {}).get(seg)]


def _fmt(d):
    return "\n".join("  %s：%s" % (p, "、".join("`%s`×%d" % (s, n) for s, n in sorted(v.items())))
                     for p, v in sorted(d.items()))


def _load_baseline():
    with open(BASELINE, encoding="utf-8") as f:
        return json.load(f)


def _write_baseline(counts):
    """按扫描结果重写基线的计数部分。`_notes`（人工写的「这条为什么还留着」）原样带
    过去，只丢掉已经改掉的语句的注解——注解是判定记录，不能被更新冲掉。"""
    try:
        old_notes = _load_baseline().get("_notes", {})
    except (OSError, ValueError):
        old_notes = {}
    if not isinstance(old_notes, dict):
        old_notes = {}
    ordered = {p: dict(sorted(v.items())) for p, v in sorted(counts.items())}
    notes = {"_notes": {p: {s: why for s, why in sorted(v.items()) if s in ordered.get(p, {})}
                        for p, v in sorted(old_notes.items()) if p in ordered}}
    with open(BASELINE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(dict(notes, **ordered), f, ensure_ascii=False, indent=1)
        f.write("\n")


# ---- 守卫本体 ----

def test_module_top_level_has_no_business_import():
    bad = {p: v for p, v in scan(ROOT)["top"].items() if v}
    assert not bad, (
        "组装根的模块顶层出现了对业务域的 import——删掉那个域目录，导入期就崩，"
        "「删掉任意一个业务域目录、不改其他文件、整台工具照常起」就不成立：\n%s\n%s"
        % (_fmt({p: {s: 1 for _ln, s in v} for p, v in bad.items()}), HOW_TO_FIX))


def test_no_new_business_imports_in_assembly_roots():
    base = _load_baseline()
    got = _counts(scan(ROOT)["all"])
    new, gone = _diff(base, got)
    assert not new, ("组装根里新增了对业务域的直接 import：\n%s\n%s" % (_fmt(new), HOW_TO_FIX))
    assert not gone, ("这些直接 import 已经改掉了，基线要收紧——"
                      "python tests/test_server_is_pure_assembly.py --update-baseline\n%s"
                      % _fmt(gone))
    missing = _missing_notes(base, got)
    assert not missing, ("登记的例外必须写原因（tests/assembly_roots_baseline.json 的 "
                         "_notes：{文件: {语句: 原因}}）：\n%s"
                         % "\n".join("  %s：`%s`" % m for m in missing))


def test_scan_is_not_empty():
    """三个组装根都真的被扫到，清单自己也不许被清空——扫空不是「没有例外」：清单空了
    守卫会永远绿，组装根重新开始直接 import 业务域也没人报。"""
    assert {"src/server.py", "src/worker_app.py", "src/main.py"} <= set(ASSEMBLY_ROOTS)
    assert sorted(scan(ROOT)["files"]) == sorted(ASSEMBLY_ROOTS)


# ---- 变异自检：扫描器在沙箱样本上「该报的报、不该报的不报」 ----

def _put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _sandbox(path, **files):
    """在 path 下铺三个组装根；没给的写成一个空文件。files 的键是文件名（不含 src/）。"""
    for name in ASSEMBLY_ROOTS:
        base = os.path.basename(name)
        _put(path / "src" / base, files.get(base, "x = 1\n"))


def test_scan_catches_every_spelling(tmp_path):
    """import / from…import / from src import x / 相对导入（含 `from . import x`）/ 动态导入
    （含起别名之后的调用），在函数体内也要抓到。"""
    _sandbox(tmp_path, **{
        "server.py": '''
import src.app_state as st
from src.core.registry import mount_all
def f():
    from src.res import data_hygiene
    import src.harness.snip as snip
    from src import lanzi
    m = importlib.import_module("src.doc.doc_store")
    n = __import__("src.vcs")
    from . import lanzi as lz
    import importlib as il
    p = il.import_module("src.term.ai_api")
    from importlib import import_module as im
    q = im("src.eventlog.ui_routes")
    import importlib.import_module as im2
    r = im2("src.doc.office_routes")
    return m, n, p, q, r
''',
        "worker_app.py": '''
if not CLAUDE_OFFLOAD:
    from src.net.proxy import proxy_module_init
if SOME_FLAG:
    from src.term.routes import bp
try:
    from src.lanzi import bot
except Exception:
    pass
class A:
    from src.doc import x
def g():
    from .sys import cred_mirror
    import src
    from . import server, lanzi
    from ..lanzi import bot as bot2
''',
        "main.py": '''
if __name__ == "__main__":
    from src.harness import mcp_server
def h():
    import importlib.import_module as _im   # 名字像，不是调用
''',
    })
    got = scan(str(tmp_path))
    assert sorted(got["files"]) == sorted(ASSEMBLY_ROOTS)

    def stmts(rel, part="all"):
        return sorted(s for _ln, s in got[part][rel])

    # server.py：全在函数体内 → 顶层为空，其余 9 条
    assert got["top"]["src/server.py"] == []
    assert stmts("src/server.py") == sorted([
        'from src.res import data_hygiene', 'import src.harness.snip as snip',
        'from src import lanzi', "importlib.import_module('src.doc.doc_store')",
        "__import__('src.vcs')", 'from . import lanzi as lz', "il.import_module('src.term.ai_api')",
        "im('src.eventlog.ui_routes')", "im2('src.doc.office_routes')"])
    # worker_app.py：inline 块豁免；别的顶层 if / try 块、类体都算顶层；函数内的不算顶层，
    # `import src` 没有子模块、不算业务域；`from . import server, lanzi` 里只有 lanzi 是
    # 业务域、`from ..lanzi` 按 src.lanzi 记——都算一条
    assert stmts("src/worker_app.py", "top") == [
        'from src.doc import x', 'from src.lanzi import bot', 'from src.term.routes import bp']
    assert stmts("src/worker_app.py") == sorted([
        'from src.net.proxy import proxy_module_init', 'from src.term.routes import bp',
        'from src.lanzi import bot', 'from src.doc import x', 'from .sys import cred_mirror',
        'from . import server, lanzi', 'from ..lanzi import bot as bot2'])
    # main.py：__main__ 块豁免；函数里那条只是给名字起别名、不是调用，不重复计
    assert got["top"]["src/main.py"] == []
    assert stmts("src/main.py") == ['from src.harness import mcp_server']
    # 行号是那条语句所在的行（worker_app.py 第 5 行的 term.routes）
    where = dict((s, ln) for ln, s in got["all"]["src/worker_app.py"])
    assert where['from src.term.routes import bp'] == 5


def test_scan_spares_non_business_and_look_alikes(tmp_path):
    """底座、框架、组装根彼此、长得像的，一个都不许报。"""
    _sandbox(tmp_path, **{
        "server.py": '''
# 注释里写 src.harness/foo.py 不算
"""模块说明里提到 src.doc 也不算。"""
import src
import src.core.registry as _reg
from src.core import capability as _cap
from src.app_state import DATA_DIR
from src import server, worker_app
import importlib
import os as my2
def f(name):
    m = importlib.import_module(name)          # 变量：判不了，不猜
    n = importlib.import_module("tests.helpers.x")
    o = import_module("os.path")
    p = my.import_module("src.harness.snip")   # 不是 importlib 的那个：对象属性上的同名方法
    q = __imported__("src.lanzi")
    r = "src.harness.version"
    s = my2.import_module("src.harness.snip")  # 别名指向的不是 importlib
    t = il.import_module("src.lanzi")          # 没登记过的名字：不猜
    from . import core
    from . import server, worker_app
    from .core import registry as _r2
    from .app_state import DATA_DIR as _d2
    return m, n, o, p, q, r, s, t
''',
    })
    got = scan(str(tmp_path))
    assert got["top"] == {"src/server.py": [], "src/worker_app.py": [], "src/main.py": []}
    assert got["all"] == {"src/server.py": [], "src/worker_app.py": [], "src/main.py": []}


def test_scan_reads_files_with_a_bom_and_refuses_to_skip_broken_or_missing_ones(tmp_path):
    """带 UTF-8 BOM 的文件照样要扫；读不懂的、读不到的不许静默跳过。"""
    _sandbox(tmp_path, **{"server.py": "def f():\n    from src.lanzi import bot\n"})
    p = tmp_path / "src" / "server.py"
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
    assert [s for _ln, s in scan(str(tmp_path))["all"]["src/server.py"]] == ['from src.lanzi import bot']
    _put(tmp_path / "src" / "worker_app.py", "def f(:\n")
    with pytest.raises(AssertionError, match="不能跳过"):
        scan(str(tmp_path))
    _put(tmp_path / "src" / "worker_app.py", "x = 1\n")       # 还原，再测「读不到」
    (tmp_path / "src" / "main.py").unlink()
    with pytest.raises(AssertionError, match="读不到"):
        scan(str(tmp_path))
    _put(tmp_path / "src" / "main.py", "x = 1\n")
    scan(str(tmp_path))                              # 还原后照常


def test_diff_reports_both_directions():
    base = {"src/a.py": {"from src.x import y": 2}, "src/gone.py": {"import src.x.z": 1}}
    got = {"src/a.py": {"from src.x import y": 1, "import src.x.q": 1}}
    new, gone = _diff(base, got)
    assert new == {"src/a.py": {"import src.x.q": 1}}
    assert gone == {"src/a.py": {"from src.x import y": 1}, "src/gone.py": {"import src.x.z": 1}}
    assert _diff({}, {}) == ({}, {})                 # 两边都空：没有差异（空转的对照在下面）


def test_notes_travel_with_the_baseline_and_missing_notes_go_red(tmp_path, monkeypatch):
    """`_notes` 是人工写的判定记录：不参与比较、更新基线时原样带过去，只丢掉已经改掉的
    语句的注解；登记了却没写原因的，守卫本体必须红。"""
    monkeypatch.setattr(sys.modules[__name__], "BASELINE", str(tmp_path / "b.json"))
    base = {"_notes": {"src/a.py": {"import src.x": "为什么还留着",
                                    "import src.gone": "已改掉的语句的注解"},
                       "src/gone.py": {"import src.x.z": "已改掉的文件的注解"}},
            "src/a.py": {"import src.x": 1, "import src.gone": 1},
            "src/gone.py": {"import src.x.z": 1}}
    with open(tmp_path / "b.json", "w", encoding="utf-8") as f:
        json.dump(base, f, ensure_ascii=False)
    _write_baseline({"src/a.py": {"import src.x": 1}})
    back = _load_baseline()
    assert list(back)[0] == "_notes"
    assert back["_notes"] == {"src/a.py": {"import src.x": "为什么还留着"}}
    assert back["src/a.py"] == {"import src.x": 1}
    assert _missing_notes(back, {"src/a.py": {"import src.x": 1}}) == []
    assert _missing_notes(back, {"src/a.py": {"import src.x": 1, "import src.q": 1}}) == [
        ("src/a.py", "import src.q")]


def test_guard_fails_on_a_new_import_in_a_sandbox(tmp_path, monkeypatch):
    """对照：在沙箱副本里新增一处直接 import、或在模块顶层写一条、或少写原因，守卫
    本体必须红（证明不是空转）；改掉之后绿回来。"""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "BASELINE", str(tmp_path / "b.json"))
    _sandbox(tmp_path, **{
        "server.py": "def f():\n    from src.lanzi import bot\n",
        "worker_app.py": "if not CLAUDE_OFFLOAD:\n    from src.net.proxy import proxy_module_init\n",
    })
    with open(tmp_path / "b.json", "w", encoding="utf-8") as f:
        json.dump({"_notes": {"src/server.py": {"from src.lanzi import bot": "入口分派"},
                              "src/worker_app.py": {
                                  "from src.net.proxy import proxy_module_init": "单进程形态专属"}},
                   "src/server.py": {"from src.lanzi import bot": 1},
                   "src/worker_app.py": {"from src.net.proxy import proxy_module_init": 1}},
                  f, ensure_ascii=False)
    test_module_top_level_has_no_business_import()          # 原样：绿
    test_no_new_business_imports_in_assembly_roots()
    _put(tmp_path / "src" / "main.py", "def g():\n    import src.vcs\n")
    with pytest.raises(AssertionError, match="新增了对业务域的直接 import"):
        test_no_new_business_imports_in_assembly_roots()
    test_module_top_level_has_no_business_import()          # 在函数体内：不触发顶层那条
    _put(tmp_path / "src" / "main.py", "import src.vcs\n")
    with pytest.raises(AssertionError, match="模块顶层出现了对业务域的 import"):
        test_module_top_level_has_no_business_import()
    _put(tmp_path / "src" / "main.py", "x = 1\n")           # 改掉：两条都绿回来
    test_module_top_level_has_no_business_import()
    test_no_new_business_imports_in_assembly_roots()
    _put(tmp_path / "src" / "server.py", "x = 1\n")         # 治理掉一条：基线要收紧
    with pytest.raises(AssertionError, match="基线要收紧"):
        test_no_new_business_imports_in_assembly_roots()
    with open(tmp_path / "b.json", "w", encoding="utf-8") as f:   # 登记了却没写原因
        json.dump({"src/worker_app.py": {"from src.net.proxy import proxy_module_init": 1}},
                  f, ensure_ascii=False)
    with pytest.raises(AssertionError, match="必须写原因"):
        test_no_new_business_imports_in_assembly_roots()


if __name__ == "__main__":
    if "--update-baseline" in sys.argv:
        _write_baseline(_counts(scan(ROOT)["all"]))
        print("基线已更新：%s" % BASELINE)
        sys.exit(0)
    sys.exit(pytest.main([__file__, "-q"] + [a for a in sys.argv[1:]]))
