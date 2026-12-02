# -*- coding: utf-8 -*-
"""静态守卫：src/ 下不许有「函数体内用了、但哪都没定义」的名字。

为什么需要（2026-12-01）：`_install_electron` 从 a683 换壳重构起就是半成品——函数体用
上了 force，签名却还是老约定的。Python 运行时只有走到「已装」那一行才 NameError，
测试没覆盖到；直到 release 打包被 Cython 拦下（「undeclared name not builtin: force」）
才发现。同一天同一个扫描还抓到 `_build_offline_fcpk` 用了没导入的 json——NameError
被外层 except 吞掉，「三项版本号进包」一直静默失效。

做法是纯 AST 的作用域分析，模拟 Cython 的那条检查：按作用域栈走，进函数/类/lambda
新开作用域，声明与检查都不越过嵌套作用域的边界；装饰器、默认参数、基类在定义处的
外层作用域求值；`global` 声明的名字属于模块。`from x import *` 的模块没法分析，放行。

只读，不写盘。
"""
import ast
import builtins
import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMPLICIT = {"__file__", "__name__", "__doc__", "__package__", "__spec__", "__loader__",
            "__builtins__", "__path__", "__debug__", "__class__", "__dict__", "__module__",
            "__qualname__", "__annotations__", "__cached__", "__warningregistry__"}
SCOPE = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def walk_shallow(node):
    """先序遍历 node 的子树，但碰到函数/类/lambda 只交出它本身、不进去。
    起点自己就是作用域节点时同样只交出它——否则从一条顶层 def 出发会把它的参数
    都算成模块级的名字（写这个检查时踩过：所有函数的参数全成了模块级名字，
    什么都报不出来）。"""
    if isinstance(node, SCOPE):
        yield node
        return
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        for child in ast.iter_child_nodes(n):
            if isinstance(child, SCOPE):
                yield child
            else:
                stack.append(child)


def bound_in(node):
    """node 子树（不进嵌套作用域）里绑定的名字。"""
    out = set()
    for n in walk_shallow(node):
        if isinstance(n, SCOPE):
            out.add(getattr(n, "name", ""))
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, ast.arg):
            out.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
        elif isinstance(n, ast.Import):
            out |= {(a.asname or a.name).split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            out |= {(a.asname or a.name).split(".")[0] for a in n.names if a.name != "*"}
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            out |= set(n.names)
        elif isinstance(n, ast.MatchAs) and n.name:       # match 的捕获：case [a, b]
            out.add(n.name)
        elif isinstance(n, ast.MatchStar) and n.name:     # case [*rest]
            out.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:  # case {'k': v, **rest}
            out.add(n.rest)
    return out


def globals_in(node):
    """node 子树（不进嵌套作用域）里 global 语句声明的名字。"""
    return {x for n in walk_shallow(node) if isinstance(n, ast.Global) for x in n.names}


def star_imported(node):
    return any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names)
               for n in walk_shallow(node))


class Checker:
    def __init__(self, path, issues):
        self.path, self.issues = path, issues
        self.scopes = [set()]           # 索引 0 恒为模块作用域
        self.star = False

    def where(self, n):
        return "%s:%d" % (os.path.relpath(self.path, ROOT), n.lineno)

    def resolve(self, name):
        return (name in IMPLICIT or name in dir(builtins)
                or any(name in s for s in self.scopes))

    def run(self, stmts):
        for s in stmts:
            self.scopes[-1].update(bound_in(s))
            self.star = self.star or star_imported(s)
        for s in stmts:
            self.check(s)

    def check(self, node):
        for n in walk_shallow(node):
            if isinstance(n, SCOPE):
                if isinstance(n, ast.Lambda):
                    # lambda 体里的绑定（推导式目标、海象赋值）也算它的局部
                    self.scopes.append(set(bound_in(n.args)) | bound_in(n.body))
                    self.check(n.body)
                    self.scopes.pop()
                    continue
                self.scopes.append(set())
                args = getattr(n, "args", None)
                if args is not None:
                    self.scopes[-1].update(bound_in(args))
                    for d in list(getattr(args, "defaults", [])) + \
                            [x for x in getattr(args, "kw_defaults", []) if x]:
                        self.check_in_enclosing(d)        # 默认值在定义处的外层作用域求值
                for d in getattr(n, "decorator_list", []):
                    self.check_in_enclosing(d)
                if isinstance(n, ast.ClassDef):
                    for b in getattr(n, "bases", []) + list(getattr(n, "keywords", [])):
                        self.check_in_enclosing(b)
                # 函数/类体：先声明后检查——只看绑定、不看先后（条件导入等写法很常见）
                body = getattr(n, "body", None) or []
                was_star = self.star
                self.star = self.star or any(star_imported(s) for s in body)
                for s in body:
                    self.scopes[-1].update(bound_in(s))
                    # global 声明的名字属于模块：模块级的装饰器可能用到它
                    self.scopes[0].update(globals_in(s))
                for s in body:
                    self.check(s)
                self.star = was_star
                self.scopes.pop()
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                if not self.resolve(n.id) and not self.star:
                    self.issues.append("%s  未声明的名字 %s" % (self.where(n), n.id))

    def check_in_enclosing(self, expr):
        """在定义处的外层作用域里检查一个表达式——装饰器、默认参数、基类。
        刚为这个函数新开的那个空作用域不算。"""
        saved = list(self.scopes)
        self.scopes = saved[:-1]
        try:
            self.check(expr)
        finally:
            self.scopes = saved


def _scan(source, filename):
    issues = []
    Checker(filename, issues).run(ast.parse(source, filename).body)
    return issues


def test_checker_catches_the_two_real_bugs_of_the_day():
    """今天的两个实例的形状：函数体用了签名里没有的参数；用了没导入的模块。"""
    src = (
        "import zipfile\n"
        "def _install_electron(reader, staging, say):\n"
        "    if os.path.isfile(staging) and not force:      # force 没声明\n"
        "        return False\n"
        "    with zipfile.ZipFile(staging) as z:\n"
        "        z.extractall(staging)\n"
        "    return True\n"
        "def _build_offline_fcpk():\n"
        "    import hashlib\n"
        "    try:\n"
        "        rec = json.load(open('x')) or {}        # json 没导入\n"
        "    except Exception:\n"
        "        rec = {}\n"
        "    return rec\n")
    # 第一行就用了 os——也没导入；为了只看关心的两处，先给它补上
    got = _scan("import os\n" + src, "x.py")
    assert [g.split("未声明的名字 ")[1] for g in got] == ["force", "json"], got
    assert "x.py:4" in got[0] and "x.py:12" in got[1]


def test_checker_is_quiet_on_legitimate_code():
    """合法的写法不许误报——每一条都是写这个检查时真踩过的误报。"""
    ok = [
        "import os\n"                                        # 模块级 import
        "from src.res import fcpk as _f\n"
        "MOD = 1\n"
        "make = print\n"
        "class Base:\n"
        "    pass\n"
        "aiosess = open\n"
        "app = None\n"
        "def late():\n"
        "    global app\n"                                   # global：属于模块
        "    app = make()\n"
        "@app.route('/x')\n"                                 # 装饰器用模块级的名字
        "def handler():\n"
        "    return [v for v in range(3) if v]\n"            # 推导式目标
        "def outer():\n"
        "    bp = 1\n"
        "    @bp.route\n"                                    # 嵌套函数的装饰器用外层的局部
        "    def inner(x=bp, *, k=None):\n"                  # 默认参数同样在外层求值
        "        f = lambda n, t: n + t\n"                   # lambda 的参数
        "        g = lambda: (_ for _ in ()).throw(ValueError('x'))\n"
        "        try:\n"
        "            import json\n"                          # 函数内 import
        "            with open('f') as fh:\n"                # with … as
        "                d = json.load(fh)\n"
        "        except (OSError, ValueError) as e:\n"       # except … as
        "            raise RuntimeError(str(e)) from None\n"
        "        return sorted(d, key=lambda kv: kv)\n"
        "class C(Base):\n"                                   # 基类在外层求值
        "    attr = MOD\n"
        "    def m(self):\n"
        "        for i in range(3):\n"
        "            pass\n"
        "        (y := 2)\n"                                 # 海象
        "        return self.attr + i + y + len(unknown := [])\n"
        "async def aio():\n"
        "    async with aiosess() as s:\n"                   # 异步
        "        pass\n"
        "    return s\n",
        "from os.path import *\n"                            # import *：没法分析，放行
        "def f(p):\n"
        "    return exists(p) and join(p, isfile(p))\n",
        "def f(x):\n"
        "    match x:\n"                                     # match 语句的捕获
        "        case [a, *rest]:\n"
        "            return a, rest\n"
        "        case {'k': v}:\n"
        "            return v\n"
        "        case _:\n"
        "            return None\n",
    ]
    for i, src in enumerate(ok):
        assert _scan(src, "ok%d.py" % i) == [], (i, _scan(src, "ok%d.py" % i))


def _src_py_files():
    out = []
    for r, ds, fs in os.walk(os.path.join(ROOT, "src")):
        ds[:] = [d for d in ds if d != "__pycache__"]
        for f in sorted(fs):
            if f.endswith(".py"):
                out.append(os.path.join(r, f))
    return out


def test_scan_is_not_empty():
    """空转自检（2026-12-02 全盘模块化前置）。

    `os.walk(src)` 一旦因为目录搬走/改名扫不到文件，下面的守卫会「零命中=通过」，
    防线静默消失——测试全绿但什么都没检查。这里钉死文件数下限（当前 92 个，
    取 20 留足余量）。**改 src 布局后先跑这一条，红了说明路径要同步。**"""
    files = _src_py_files()
    assert len(files) >= 20, (
        "src/ 下只扫到 %d 个 .py —— 路径可能搬走了，未声明名字守卫会空转" % len(files))


def test_no_undefined_names_anywhere_in_src():
    found = []
    for p in _src_py_files():
        found += _scan(io.open(p, encoding="utf-8-sig").read(), p)
    assert not found, ("这些名字在函数里用了，却不是参数、局部变量、模块级名字或内建——"
                       "运行时走到就是 NameError，进包的模块还会在 Cython 编译期被拦下"
                       "（release 打包失败）：\n" + "\n".join(found))
