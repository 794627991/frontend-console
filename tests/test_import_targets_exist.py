# -*- coding: utf-8 -*-
"""导入目标存在性守卫（2026-12-02 全盘模块化·搬家守卫，静态）。

抓什么：任何指向**不存在**的工程内模块/名字的引用——
  - import 语句（模块顶层、函数内、try/except 里一视同仁）
  - "src.xxx.yyy" 形态的字符串引用（importlib.import_module、sys.modules.get、
    monkeypatch 用的模块名、热加载清单……）

为什么必须有这一条：test_backend_import_all 只能证明「模块能导入」；函数内的
延迟导入要到调用时才执行，而本工程大量延迟导入包在 `try/except Exception`
里——路径写错不报错，功能静默失效（代理挂了不回退直连、父亡自杀不回滚
base_url、Lanz 上游判定恒为空……）。搬家改路径时这类点最容易漏，且没有任何
运行期信号。这里不导入任何东西，纯 AST。

「模块导出了某名字」怎么判（provides）：模块自己定义的（def/class/赋值…）
→ 是；导入进来的（from X import y）→ 追到 X 再判，带环检测——
src/eventlog/__init__.py 那种 re-export 靠这一条成立；而模块「自己导自己」
（a.py 里写 from src.a import nope）会成环、判否（反向自检抓到过：第一版把
模块导入进来的名字一律当成它导出的，这条坏引用就被放过了）。

只扫 src/ tests/ tools/ 三个目录；带反向自检（临时小树里好坏引用各放几个，
好的一条不许报、坏的一条不许漏）。
"""
import ast
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = "src"
SCAN_DIRS = ("src", "tests", "tools")
# 整串就是一个点号模块名：src、src.x、src.x.y（不含路径分隔符、不带 .py）
MODULE_STR_RE = re.compile(r"^src(\.[A-Za-z_][A-Za-z0-9_]*)+$")

# 允许指向不存在模块的字符串引用。显式白名单、逐条写理由；不要为了消警告往里加
STRING_REF_ALLOW = {
    "src.no_such_module_xyz":
        "tests/test_data_dir_migrate_guard.py 故意用假模块名验证「导入失败」分支",
    "src.claude_harness":
        "src/harness/routes.py 的 Flask Blueprint import_name——v3.0 拆分时有意写死的"
        "原值（Flask 只用它定位资源根目录，本工程不从蓝图资源目录读文件；模块本体"
        "早已拆成 src/harness/ 包）",
    "src.bin":
        "tests/test_fcpk.py 里 os.path.join(d, \"src.bin\") 的临时文件名，恰好形如模块名",
}

# 允许 os.path.join(..., "src", ..., "*.py") 指向运行时生成/历史兼容文件的白名单
PATH_JOIN_ALLOW = {
    "src/res/_fcpk_key.py": "gitignored 运行期生成密钥，新检出仓库尚未打包时不存在",
    "src/_fcpk_key.py": "build._ensure_fcpk_key 的旧位置兼容迁移探针（只读探查，不存在是常态）",
}


def _py_files(root):
    for sub in SCAN_DIRS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dp, ds, fs in os.walk(base):
            ds[:] = sorted(d for d in ds if d != "__pycache__")
            for f in sorted(fs):
                if f.endswith(".py"):
                    yield os.path.join(dp, f)


def module_index(root):
    """src 下全部模块：点号名 → 文件路径。"""
    src_dir = os.path.join(root, SRC)
    idx = {}
    if not os.path.isdir(src_dir):
        return idx
    for dp, ds, fs in os.walk(src_dir):
        ds[:] = sorted(d for d in ds if d != "__pycache__")
        for f in sorted(fs):
            if not f.endswith(".py"):
                continue
            p = os.path.join(dp, f)
            parts = os.path.relpath(p, src_dir)[:-3].split(os.sep)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            idx[".".join([SRC] + parts)] = p
    return idx


def _target_names(node):
    """赋值/循环/with 等目标里的裸名字。"""
    return {x.id for x in ast.walk(node) if isinstance(x, ast.Name)}


def _resolve_from(node, pkg):
    """ImportFrom 的来源包（点号名的各段列表）；工程外的返回 None。

    pkg = 本文件所在目录的各段（__init__.py 的所在目录恰好就是它代表的包）。
    相对导入越过了工程根时抛 ValueError。
    """
    if node.level == 0:
        if not (node.module == SRC or (node.module or "").startswith(SRC + ".")):
            return None                                  # stdlib / 三方
        return node.module.split(".")
    # 相对导入只对 src/ 下的模块按 src 索引解析；tests/ 或 tools/ 里的相对导入
    # 不指向 src/（除非显式越级进 src），避免非 src 目录误报「模块不存在」。
    if not pkg or pkg[0] != SRC:
        return None
    up = node.level - 1
    if up > len(pkg):
        raise ValueError("相对导入越过了工程根")
    return pkg[:len(pkg) - up] + (node.module.split(".") if node.module else [])


def _parse(path):
    with open(path, encoding="utf-8-sig") as f:
        return ast.parse(f.read())


def exports(tree, pkg):
    """模块的 (自己定义的名字集合, {导入名: (来源模块点号名或 None, 原名)}, star 来源列表)。

    来源为 None 表示工程外的模块或 `import a.b` 这类绑定——无法也无需追。
    """
    defined, imported, stars = set(), {}, []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(n.name)
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                defined |= _target_names(t)
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign)):
            defined |= _target_names(n.target)
        elif isinstance(n, ast.Import):
            for a in n.names:
                imported[a.asname or a.name.split(".")[0]] = None
        elif isinstance(n, ast.ImportFrom):
            try:
                base = _resolve_from(n, pkg)
            except ValueError:
                base = None
            base_name = ".".join(base) if base else None
            for a in n.names:
                if a.name == "*":
                    if base_name:
                        stars.append(base_name)
                else:
                    imported[a.asname or a.name] = (base_name, a.name) if base_name else None
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            defined |= _target_names(n.target)
        elif isinstance(n, (ast.With, ast.AsyncWith)):
            for item in n.items:
                if item.optional_vars is not None:
                    defined |= _target_names(item.optional_vars)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            defined.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            defined.update(n.names)
        elif isinstance(n, getattr(ast, "NamedExpr", ())):
            defined.add(n.target.id)
        elif isinstance(n, getattr(ast, "TypeAlias", ())):     # 3.12+ type X = ...
            defined |= _target_names(n.name)
    return defined, imported, stars


class _Index:
    """模块索引 + 「某模块是否导出某名字」的递归判定（带环检测与缓存）。"""

    def __init__(self, root):
        self.root = root
        self.modules = module_index(root)
        self._ex = {}

    def _of(self, mod):
        if mod not in self._ex:
            path = self.modules.get(mod)
            try:
                tree = _parse(path)
                pkg = os.path.relpath(path, self.root).split(os.sep)[:-1]
                self._ex[mod] = exports(tree, pkg)
            except (OSError, SyntaxError):
                self._ex[mod] = (set(), {}, [])
        return self._ex[mod]

    def provides(self, mod, name, _seen=frozenset()):
        if mod + "." + name in self.modules:               # 子模块
            return True
        defined, imported, stars = self._of(mod)
        if name in defined:
            return True
        origin = imported.get(name, False)
        if origin is False:
            pass
        elif origin is None:
            return True                                    # 工程外/无法追：不制造误报
        else:
            src_mod, orig = origin
            key = (src_mod, orig)
            if key in _seen:
                return False                               # 环：模块自己导自己
            return self.provides(src_mod, orig, _seen | {key})
        for star in stars:                                 # from X import *
            key = (star, name)
            if key not in _seen and self.provides(star, name, _seen | {key}):
                return True
        return False


def scan(root):
    """返回 {"problems": [...], "refs": N, "modules": N}；root 可注入（反向自检用）。"""
    idx = _Index(root)

    problems, refs = [], 0

    def bad(path, node, ref, why):
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        problems.append("%s:%d: %s —— %s" % (rel, node.lineno, ref, why))

    def check_str(path, node, value):
        """字符串引用：「模块」或「模块.属性」。"""
        nonlocal refs
        if not MODULE_STR_RE.match(value) or value in STRING_REF_ALLOW:
            return
        refs += 1
        if value in idx.modules:
            return
        parts = value.split(".")
        k = len(parts)
        while k > 1 and ".".join(parts[:k]) not in idx.modules:
            k -= 1
        prefix = ".".join(parts[:k])
        if prefix not in idx.modules:
            bad(path, node, '"%s"' % value, "字符串引用的模块不存在")
        elif len(parts) - k >= 1 and not idx.provides(prefix, parts[k]):
            bad(path, node, '"%s"' % value,
                "模块 %s 没有导出名字 %s" % (prefix, parts[k]))

    def check_path_join(path, node):
        """审计 P1-C：检查 src/ 与 tools/ 里 os.path.join(..., 'src', ..., 'xxx.py')
        形态的常量拼接，防止 MCP 自注册那类死路径（src/mcp_server.py）再次漏网。"""
        nonlocal refs
        func = node.func
        is_join = ((isinstance(func, ast.Attribute) and func.attr == "join")
                   or (isinstance(func, ast.Name) and func.id == "join"))
        if not is_join or len(node.args) < 2:
            return
        strs = [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None
                for a in node.args]
        for i, seg in enumerate(strs):
            if seg != SRC:
                continue
            tail = strs[i + 1:]
            if not tail or any(x is None for x in tail):
                continue
            if not tail[-1].endswith(".py"):
                continue
            rel_py = "/".join([SRC] + [x.strip("/\\") for x in tail])
            if rel_py in PATH_JOIN_ALLOW:
                continue
            refs += 1
            disk = os.path.join(root, *rel_py.split("/"))
            if not os.path.isfile(disk):
                bad(path, node, 'path.join("%s")' % rel_py,
                    "拼接指向的工程文件不存在（模块搬家后漏改路径？）")

    for path in _py_files(root):
        try:
            tree = _parse(path)
        except (OSError, SyntaxError) as e:
            problems.append("%s —— 解析失败：%s" % (path, e))
            continue
        # 模块级 docstring（叙述里会提到模块名，不算引用）
        doc_ids = {id(n.value) for n in tree.body
                   if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
        pkg = os.path.relpath(path, root).split(os.sep)[:-1]
        in_prod = bool(pkg) and pkg[0] in ("src", "tools")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == SRC or a.name.startswith(SRC + "."):
                        refs += 1
                        if a.name not in idx.modules:
                            bad(path, node, "import " + a.name, "模块不存在")
            elif isinstance(node, ast.ImportFrom):
                shown = "from %s%s import ..." % ("." * node.level, node.module or "")
                try:
                    base = _resolve_from(node, pkg)
                except ValueError:
                    bad(path, node, shown, "相对导入越过了工程根")
                    continue
                if base is None:
                    continue                                # stdlib / 三方
                refs += 1
                base_name = ".".join(base)
                if base_name not in idx.modules:
                    bad(path, node, shown, "模块 %s 不存在" % base_name)
                    continue
                for a in node.names:
                    if a.name == "*":
                        continue
                    if not idx.provides(base_name, a.name):
                        bad(path, node, "from %s%s import %s" % ("." * node.level,
                                                                node.module or "", a.name),
                            "%s 既不是子模块、也不是 %s 导出的名字" % (
                                base_name + "." + a.name, base_name))
            elif isinstance(node, ast.Call) and in_prod:
                check_path_join(path, node)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) not in doc_ids:
                    check_str(path, node, node.value)
    return {"problems": problems, "refs": refs, "modules": len(idx.modules)}


def test_every_project_import_and_module_string_points_at_something_real():
    result = scan(ROOT)
    assert not result["problems"], (
        "有 %d 处引用指向不存在的模块/名字（搬家改路径漏改？延迟导入写错会被 "
        "try/except 吞掉、静默失效）：\n  %s"
        % (len(result["problems"]), "\n  ".join(result["problems"][:40])))


def test_scan_is_not_empty():
    """空转自检：引用数或模块数掉到阈值以下 = 路径整体搬走了，守卫在空转。"""
    result = scan(ROOT)
    assert result["modules"] >= 80, result["modules"]
    assert result["refs"] >= 300, result["refs"]


def test_scan_catches_bad_refs_and_spares_good_ones(tmp_path):
    """反向自检（AGENTS.md 铁律 3）：比对函数先拿已知的好/坏各比一次再采信。

    坏引用全部写成函数内 + try 包裹的形态——正是运行期没有任何信号、只能靠
    这条静态守卫抓的那一类。
    """
    src = tmp_path / "src"
    src.mkdir()
    (src / "__init__.py").write_text("", encoding="utf-8")
    (src / "b.py").write_text(
        "X = 1\n"
        "def h():\n"
        "    pass\n"
        "MISSING = 0\n",
        encoding="utf-8")
    (src / "a.py").write_text(
        "from src import a\n"                      # 好：子模块
        "from src.a import f\n"                    # 好：模块自己定义的函数
        "from . import a\n"                        # 好：包内相对
        "from .a import f as _f\n"                 # 好：包内相对 + 别名
        "from .b import X\n"                       # 好：别的模块定义的
        "REEXP = None\n"
        "from .b import h as REEXP\n"              # 好：re-export（导入名追到来源 b）
        "import src.a\n"                           # 好
        "import os.path\n"                         # 好：工程外不管
        "from os.path import join\n"               # 好：工程外不管
        "S = \"src.a\"\n"                          # 好：字符串引用
        "U = \"src.a.f\"\n"                        # 好：字符串是「模块.导出名」
        "T = \"src.nope_str\"\n"                   # 坏：字符串指向不存在的模块
        "V = \"src.a.nope_attr\"\n"                # 坏：字符串多出的那段模块没导出
        "W = \"src.a.nope_cls.method\"\n"          # 坏：多出两层后缀，首级属性也没导出
        "P_OK = os.path.join('/r', 'src', 'b.py')\n"     # 好：拼接指向存在的文件
        "P_BAD = os.path.join('/r', 'src', 'dead.py')\n" # 坏：拼接指向死路径（MCP P0 同款）
        "def f():\n"
        "    pass\n"
        "def g():\n"
        "    try:\n"
        "        from src import nope1\n"          # 坏：包里没有这个名字
        "        from src.a import nope2\n"        # 坏：模块「自己导自己」——成环判否
        "        from . import nope3\n"            # 坏：相对导入，包里没有
        "        import src.nope4\n"               # 坏：模块不存在
        "        from src.b import nope5\n"        # 坏：b 里没有这个名字
        "    except Exception:\n"
        "        pass\n"
        '"""docstring 里提到 src.nope_doc 不算引用"""\n',
        encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "t.py").write_text(
        "from src.a import f\n"
        "from . import helper_in_tests\n",         # 好：tests 内的相对导入不误判为 src
        encoding="utf-8")
    got = scan(str(tmp_path))
    assert got["refs"] == 20, got                  # 好 11 + 坏 9
    bad = sorted(p.split(": ", 1)[1].split(" ——")[0] for p in got["problems"])
    assert bad == ['"src.a.nope_attr"', '"src.a.nope_cls.method"', '"src.nope_str"',
                   "from . import nope3",
                   "from src import nope1", "from src.a import nope2",
                   "from src.b import nope5", "import src.nope4",
                   'path.join("src/dead.py")'], got["problems"]
    # 扫空必红：根下没有 src/ 时一条引用都收不到
    empty = tmp_path / "empty"
    empty.mkdir()
    assert scan(str(empty)) == {"problems": [], "refs": 0, "modules": 0}


def test_scan_catches_a_real_mutation_on_the_real_source(monkeypatch):
    """变异测试（阶段 0 的教训）：合成小树只证明算法对，证明不了对真实源码有效。

    把 editor/file_tree.py 里那处真实的「函数内 + try/except 包裹」延迟导入改坏一个
    字母——运行期它会被 except 吞掉（项目根列表恒少了历史 cwd），只有这条静态
    守卫能抓到。做法是在**读文件的那一步**替换内容：不复制仓库、不落任何副本
    （.temp 里出现过 src\\server.py 的副本会被火绒隔离），真实文件一个字节不动。

    样本 2026-12-03 换过一次：原用的是 lanzi/state.py 对 net.proxy 的延迟导入，积木
    2.0 把它改成了能力表查询（那一处不再是 import 语句）。这处是跨进程按需导入、
    保留直接 import（见 tests/test_capability.py 的保留清单），形态与原来那处相同。
    """
    import ast
    import importlib
    mod = importlib.import_module("tests.test_import_targets_exist")
    victim = os.path.normcase(os.path.join(ROOT, "src", "editor", "file_tree.py"))
    old, bad = "from src.harness import meta as _m", "from src.harness import metb as _m"
    real_parse = mod._parse
    seen = []

    def parse_with_mutation(path):
        if os.path.normcase(path) != victim:
            return real_parse(path)
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
        assert text.count(old) == 1               # 前提自检：变异点真实存在
        seen.append(1)
        return ast.parse(text.replace(old, bad))

    assert mod.scan(ROOT)["problems"] == []         # 前提：真实源码是干净的
    monkeypatch.setattr(mod, "_parse", parse_with_mutation)
    problems = mod.scan(ROOT)["problems"]
    assert seen, "变异点没有被读到——scan 不是经 _parse 取源的？"
    assert len(problems) == 1, problems
    assert "src/editor/file_tree.py" in problems[0] and "import metb" in problems[0], problems
    with open(victim, encoding="utf-8-sig") as f:   # 真实文件一个字节没动
        assert old in f.read() and bad not in f.read()


def test_every_src_directory_is_a_regular_package():
    """src 下每个装着 .py 的目录都必须有 __init__.py。

    src/term/ 第一版漏建——源码形态被当成命名空间包照样能跑、测试全绿，
    但打包链（Cython 镜像目录 / pyd 外置）对没有 __init__ 的目录不友好，
    而且 registry.has_plugin_module 的判断也以「目录是不是包」为前提。
    """
    src_dir = os.path.join(ROOT, SRC)
    dirs = set()
    for dp, ds, fs in os.walk(src_dir):
        ds[:] = [d for d in ds if d != "__pycache__"]
        if any(f.endswith(".py") for f in fs):
            cur = dp
            while True:
                dirs.add(cur)
                if os.path.normcase(cur) == os.path.normcase(src_dir):
                    break
                cur = os.path.dirname(cur)
    assert len(dirs) >= 8, sorted(dirs)            # 空转自检
    missing = sorted(os.path.relpath(d, ROOT).replace(os.sep, "/")
                     for d in dirs if not os.path.isfile(os.path.join(d, "__init__.py")))
    assert not missing, "这些目录装着 .py 却没有 __init__.py：%s" % missing
