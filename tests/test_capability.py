# -*- coding: utf-8 -*-
"""积木 2.0 第 1 批：域间能力表（src/core/capability.py + Plugin.provides）。

机制（capability.py / plugin.py）与契约（真实 src）分开验，关键断言都带反向自检：
  A. 表本身：查表不 import、幂等与冲突、两段式登记、require 的缺失文案
  B. 挂载自动登记（临时假包）：插件起来能力才在；提供方缺席时消费方降级不崩；
     声明错误不留半截
  C. 真实 src 的契约：
     - provides ⊆ EXPORTS，且不重复声明
     - 消费点：字面量、在函数体内、不是孤儿（名字必须在某插件的 provides 里）
     - 消费点所在的进程：能力表按进程隔离，查表点必须在它「可能执行的每一个进程」里
       都有插件提供。「会跑在哪些进程」沿真实调用链传播（含跨文件、经 import 的调用），
       不是按文件归属——doc 域的模块会被 worker 的 session.py 调用（2026-12-03 审计 P1）
     - 域间直接 import 基线（tests/cap_cross_import_baseline.json）：只许缩小。
       实际与基线必须完全相等——多了是新债，少了是改完没同步基线；失败信息里
       直接给出当前实况的 JSON，粘贴即可
     - 基线上保留的域间直接 import：函数内的必须能接住 ImportError，顶层的必须登记
       并有 requires
  D. 变异自检（内存注入，零副本）：证实上面几条守卫真能变红，也证实它们不误报。
     行为级的对应物在 tests/test_doc_tools.py（worker 形态的能力表下文档环境注入）

与 test_no_deep_import.py 的分工：那边管「域外不许导入对方没导出的私有模块」；
这边管「导出了也不许直接 import——域间调用一律走能力表」。
"""
import ast
import collections
import functools
import json
import os
import re
import sys
import textwrap
import threading

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
BASELINE = os.path.join(ROOT, "tests", "cap_cross_import_baseline.json")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.core import capability as cap  # noqa: E402
from src.core import registry  # noqa: E402
from src.core.plugin import Plugin, mounted_names, register  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_table(capability_table):
    # 本文件的用例要把表当成空的来测（夹具 fake / 注入都从零登记）。真实能力由
    # conftest 的 real_capabilities 在会话开头登记，别的测试文件靠它——所以动表
    # 必须在副本上动（capability_table 用例后还原），不能把真实表 reset 掉
    cap.reset()
    yield
    cap.reset()


# ================================================================ A. 表本身

def test_lookup_require_and_withdraw():
    obj = object()
    assert cap.lookup("alpha", "thing") is None
    assert cap.lookup("alpha", "thing", "dft") == "dft"
    cap.provide("alpha", "thing", obj, owner="alpha")
    assert cap.lookup("alpha", "thing") is obj
    assert cap.require("alpha", "thing") is obj          # 拿到的就是登记的那个对象
    assert cap.provided() == {"alpha/thing": obj}
    assert cap.owners() == {"alpha/thing": "alpha"}
    with pytest.raises(ValueError):
        cap.provide("alpha", "thing", obj, owner="other")   # 别的插件不许顶名
    assert cap.withdraw("alpha", "thing", owner="other") == 0        # 提供者对不上：不删
    assert cap.withdraw("alpha", "thing", owner="alpha") == 1
    assert cap.provided() == {}


def test_require_raises_with_actionable_message():
    cap.provide("alpha", "one", object(), owner="alpha")
    with pytest.raises(cap.CapabilityMissing) as ei:
        cap.require("alpha", "thing")
    e = ei.value
    assert (e.domain, e.module) == ("alpha", "thing")      # 可编程取用
    msg = str(e)
    assert "alpha/thing" in msg and "provides=('thing',)" in msg
    assert "alpha 域当前提供：one" in msg                   # 顺手告诉你它提供了什么
    with pytest.raises(cap.CapabilityMissing) as ei2:
        cap.require("nowhere", "thing")
    assert "当前提供" not in str(ei2.value)                 # 整个域都不在：没有可列的


def test_provide_is_idempotent_but_rival_impl_rejected():
    a, b = object(), object()
    cap.provide("alpha", "thing", a, owner="alpha")
    cap.provide("alpha", "thing", a, owner="alpha")         # 同对象：幂等
    with pytest.raises(ValueError) as ei:
        cap.provide("alpha", "thing", b, owner="alpha2")    # 别的对象抢名：拒绝
    assert "alpha2" in str(ei.value) and "alpha" in str(ei.value)
    assert cap.require("alpha", "thing") is a                # 表没被覆盖


def test_provide_all_is_all_or_nothing():
    a, b, c = object(), object(), object()
    cap.provide("alpha", "one", a, owner="alpha")
    with pytest.raises(ValueError):
        cap.provide_all([("alpha", "two", b), ("alpha", "one", c)], owner="beta")
    assert cap.provided() == {"alpha/one": a}               # 整批没写，不留半截
    cap.provide_all([("beta", "x", b), ("beta", "y", c)], owner="beta")
    assert cap.withdraw(owner="beta") == 2                   # 按提供者整批撤
    assert cap.provided() == {"alpha/one": a}


def test_withdraw_guards_and_bad_names():
    cap.provide("alpha", "one", object(), owner="alpha")
    assert cap.withdraw() == 0                               # 什么都不给：不清表
    with pytest.raises(ValueError):
        cap.withdraw("alpha")                                # 只给域：没有安全用法
    assert cap.provided()
    for bad in (("a.b", "x"), ("alpha", "x.y"), ("", "x"), ("alpha", 1)):
        with pytest.raises(ValueError):
            cap.provide(bad[0], bad[1], object())


def test_lookup_never_imports():
    """查表永不 import——这是它与「函数内延迟 import」的本质区别。"""
    before = set(sys.modules)
    assert cap.lookup("no_such_domain_xyz", "nope") is None
    with pytest.raises(cap.CapabilityMissing):
        cap.require("no_such_domain_xyz", "nope")
    assert set(sys.modules) == before


def test_concurrent_provide_and_lookup():
    objs = [object() for _ in range(50)]
    errors = []

    def writer(i):
        try:
            for n in range(200):
                cap.provide("alpha", "m%d" % i, objs[i], owner="w")
        except Exception as e:        # pragma: no cover
            errors.append(e)

    def reader():
        # 线程里的 assert 失败不会传回主线程——必须记到 errors 里由主线程断言
        for _ in range(2000):
            m = cap.lookup("alpha", "m7")
            if not (m is None or m is objs[7]):
                errors.append(AssertionError("读到了不是登记对象的值: %r" % (m,)))
                return

    ts = [threading.Thread(target=writer, args=(i,)) for i in range(50)]
    ts += [threading.Thread(target=reader) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors, errors
    assert len(cap.provided()) == 50


# ================================================================ B. 挂载自动登记（临时假包）

HEADER = "from src.core.plugin import Plugin\n"


class _FakePkg:
    def __init__(self, tmp_path, monkeypatch, name="fc_fake_pkg_for_cap_test"):
        self.name = name
        self.dir = tmp_path / name
        self.dir.mkdir()
        (self.dir / "__init__.py").write_text("", encoding="utf-8")
        monkeypatch.syspath_prepend(str(tmp_path))
        self.errors = []
        monkeypatch.setattr(registry, "report_load_error",
                            lambda where, exc: self.errors.append((where, exc)))

    def write(self, rel, body=""):
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(HEADER + textwrap.dedent(body), encoding="utf-8")

    def drop(self):
        for k in [k for k in sys.modules if k == self.name or k.startswith(self.name + ".")]:
            del sys.modules[k]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    fp = _FakePkg(tmp_path, monkeypatch)
    yield fp
    fp.drop()


ALPHA_PLUGIN = '''
    EXPORTS = ("greeter",)
    PLUGIN = Plugin(name="alpha", title="alpha", provides=("greeter",), process="both")
'''
GREETER = '''
    def hello():
        return "hi from alpha"
'''
ROUTES = '''
    from flask import Blueprint
    from src.core import capability as cap
    bp = Blueprint("beta", __name__)

    @bp.route("/hi")
    def hi():
        %s
'''
HARD = 'return cap.require("alpha", "greeter").hello()'
SOFT = ('g = cap.lookup("alpha", "greeter")\n'
        '        return "degraded" if g is None else g.hello()')   # 多行：续行自带相对缩进


def _mount(fp, consumer=HARD, alpha=ALPHA_PLUGIN, strict=True):
    fp.write("beta/__init__.py")
    fp.write("beta/plugin.py", '''
        EXPORTS = ()
        PLUGIN = Plugin(name="beta", title="beta", blueprints=("%s.beta.routes:bp",), process="both")
    ''' % fp.name)
    fp.write("beta/routes.py", ROUTES % consumer)
    if alpha is not None:
        fp.write("alpha/__init__.py")
        fp.write("alpha/plugin.py", alpha)
        fp.write("alpha/greeter.py", GREETER)
    app = Flask("cap_test_app")
    registry.mount_all(app, process="both", package=fp.name, strict=strict)
    return app


def test_mount_registers_capabilities_and_consumer_gets_the_module(fake):
    app = _mount(fake)
    assert set(cap.provided()) == {"alpha/greeter"}
    assert cap.owners() == {"alpha/greeter": "alpha"}
    mod = cap.require("alpha", "greeter")
    assert mod is sys.modules[fake.name + ".alpha.greeter"]     # 就是那个模块对象
    assert mod.hello() == "hi from alpha"
    rv = app.test_client().get("/hi")
    assert rv.status_code == 200 and "hi from alpha" in rv.get_data(as_text=True)


def test_absent_provider_degrades_instead_of_crashing(fake):
    """提供方整个域不存在（= 目录被删）：消费方走降级分支，进程照常服务。
    这就是积木 2.0 的验收判据在机制层的形态。"""
    app = _mount(fake, consumer=SOFT, alpha=None)
    assert cap.provided() == {}
    rv = app.test_client().get("/hi")
    assert rv.status_code == 200 and rv.get_data(as_text=True) == "degraded"


def test_failed_provider_is_skipped_and_recorded(fake):
    """提供方插件挂载失败（provides 写错）：只跳过它并记错，消费方降级，其余照常。"""
    bad = '''
        EXPORTS = ("greeter",)
        PLUGIN = Plugin(name="alpha", title="alpha", provides=("nope",), process="both")
    '''
    app = _mount(fake, consumer=SOFT, alpha=bad, strict=False)
    assert "alpha" not in mounted_names(app) and "beta" in mounted_names(app)
    assert any("alpha" in w for w, _e in fake.errors), fake.errors
    assert cap.provided() == {}
    assert app.test_client().get("/hi").get_data(as_text=True) == "degraded"


def test_bad_provides_leaves_app_untouched(fake):
    """provides 不在 EXPORTS / 子模块不存在：register 抛错，且 app 一个蓝图都没挂、
    能力一个都没登记——「失败不留半截」。"""
    for exports, provides, exc in ((('greeter',), ('nope',), ValueError),
                                   (('greeter', 'ghost'), ('ghost',), ImportError)):
        cap.reset()
        fake.drop()         # 上一轮 import 过的假包模块还留在 sys.modules，不清会拿到旧声明
        fake.write("alpha/__init__.py")
        fake.write("alpha/greeter.py", GREETER)
        fake.write("alpha/routes.py", '''
            from flask import Blueprint
            bp = Blueprint("alpha_bp", __name__)
        ''')
        fake.write("alpha/plugin.py", '''
            EXPORTS = %r
            PLUGIN = Plugin(name="alpha", title="alpha",
                            blueprints=("%s.alpha.routes:bp",), provides=%r)
        ''' % (exports, fake.name, provides))
        p = [x for x in registry.load_all(package=fake.name, strict=True) if x.name == "alpha"][0]
        assert p.domain == fake.name + ".alpha" and p.capability_domain() == "alpha"
        app = Flask("untouched")
        with pytest.raises(exc) as ei:
            register(app, p)
        assert "EXPORTS" in str(ei.value) or "ghost" in str(ei.value), str(ei.value)
        assert app.blueprints == {} and mounted_names(app) == set()
        assert cap.provided() == {}


def test_provides_without_domain_is_rejected_at_register():
    p = Plugin(name="solo", provides=("a",))          # 声明期允许（discover 稍后会填）
    assert p.domain == "" and p.provides == ("a",)
    app = Flask("x")
    with pytest.raises(ValueError) as ei:
        register(app, p)
    assert "domain" in str(ei.value)
    assert mounted_names(app) == set() and app.blueprints == {}


def test_declares_bad_provides_names():
    assert Plugin(name="x", provides=["a", "b"]).provides == ("a", "b")   # list 归一
    for bad in ("abc", ("a.b",), ("plugin",), ("__init__",), ("",)):
        with pytest.raises(ValueError):
            Plugin(name="x", provides=bad)
    with pytest.raises(ValueError):
        Plugin(name="x", domain="src..bad")


def test_discover_fills_domain_on_real_plugins():
    plugins = registry.load_all(strict=True)
    assert plugins
    for p in plugins:
        assert p.domain.startswith("src.") and "." not in p.capability_domain(), p
        assert p.domain == "src." + p.capability_domain()
        p.provided_modules()                           # 不抛：声明了的能力都真实存在


# ================================================================ C. 真实 src 的契约（静态）

DOMAINS = sorted(d for d in os.listdir(SRC)
                 if os.path.isdir(os.path.join(SRC, d))
                 and not d.startswith((".", "_")) and d != "__pycache__")
BUSINESS = [d for d in DOMAINS if d != "core"]
CAP_CALLS = {"require", "lookup"}


def _read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


_SCANS = {}       # 真实源码：文件 → (tree, _scan 的结果)。源码在测试进程里不会变


def _scanned(read_fn, full):
    """(tree, parent, owner_of, funcs, classes, imports, calls, names, tries)——每个文件只
    解析、扫描一次。没被本次注入修改的文件一律用真实源码的缓存（变异自检每次只改一个
    文件，原先每次注入都把全部源码重新扫一遍）；被改的文件缓存在 _inject 闭包上。
    tree 只读使用，没有任何守卫往节点上挂东西。"""
    k = os.path.normcase(full)
    if read_fn is not _read and k in getattr(read_fn, "_fc_changed", ()):
        cache = read_fn._fc_scans
        if k not in cache:
            tree = ast.parse(read_fn(full), filename=full)
            cache[k] = (tree,) + _scan(tree)
        return cache[k]
    if k not in _SCANS:
        tree = ast.parse(_read(full), filename=full)
        _SCANS[k] = (tree,) + _scan(tree)
    return _SCANS[k]


def _dotted(node):
    """Attribute 链 → 点分名字（`a.b.c`），链尾是 Name 才算；别的形态返回 None。"""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _node_targets(node, rel):
    """一条 import 语句涉及的模块全名列表（含相对导入的解析）。"""
    pkg = ["src"] + rel.split("/")[:-1]
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if node.level:
        up = node.level - 1
        base = pkg[:len(pkg) - up] if up <= len(pkg) else []
        mod = ".".join(base + ([node.module] if node.module else []))
    else:
        mod = node.module or ""
    if not mod:
        return [a.name for a in node.names]
    if mod.count(".") == 1:             # from src.<域> import X → 目标是 X
        return [".".join(mod.split(".") + [a.name]) for a in node.names]
    return [mod]


def _is_cross_domain(mod, dom):
    """mod 指向别的业务域的子模块时返回 (目标域, 目标子模块)；否则 None。"""
    segs = mod.split(".")
    if len(segs) < 3 or segs[0] != "src" or segs[1] == dom or segs[1] not in BUSINESS:
        return None
    return segs[1], segs[2]


def _py_files():
    roots = [os.path.join(SRC, f) for f in sorted(os.listdir(SRC)) if f.endswith(".py")]
    out = list(roots)
    for dom in DOMAINS:
        for r, ds, fs in os.walk(os.path.join(SRC, dom)):
            ds[:] = [d for d in ds if not d.startswith(("_", "."))]
            out += [os.path.join(r, f) for f in sorted(fs) if f.endswith(".py")]
    return sorted(out)


def cross_domain_imports(read_fn=_read):
    """{("域/文件.py", "src.<目标域>.<子模块>"): 次数}——业务域 → 别的业务域的直接 import。
    指向 core / app_state（底座）与本域内的不算；组装根（server.py 等）的进度由
    拆 server.py 那一批另看，不进这份基线。"""
    out = collections.Counter()
    for full in _py_files():
        rel = os.path.relpath(full, SRC).replace(os.sep, "/")
        if "/" not in rel or rel.split("/")[0] not in BUSINESS:
            continue
        dom = rel.split("/")[0]
        imports = _scanned(read_fn, full)[5]
        for n in imports:
            for mod in _node_targets(n, rel):
                segs = mod.split(".")
                if len(segs) < 3 or segs[0] != "src":
                    continue
                if segs[1] == dom or segs[1] not in BUSINESS:
                    continue
                out[(rel, ".".join(segs[:3]))] += 1
    return out


def _grouped(counter):
    g = collections.defaultdict(dict)
    for (rel, target), n in sorted(counter.items()):
        g[rel][target] = n
    return {k: g[k] for k in sorted(g)}


def _diff_against_baseline(got):
    base = json.loads(_read(BASELINE))
    new = {(f, t): n for f, d in got.items() for t, n in d.items()
           if t not in base.get(f, {})}
    gone = {(f, t): n for f, d in base.items() for t, n in d.items()
            if t not in got.get(f, {})}
    changed = {(f, t): (base[f][t], got[f][t]) for f, d in got.items() for t, n in d.items()
               if t in base.get(f, {}) and base[f][t] != n}
    return new, gone, changed


def test_cross_domain_imports_match_baseline():
    got = _grouped(cross_domain_imports())
    new, gone, changed = _diff_against_baseline(got)
    total = sum(n for d in got.values() for n in d.values())
    assert total >= 1, "基线还剩 %d 处，实际一处都没扫到——扫描器坏了" % total
    assert not new and not gone and not changed, (
        "域间直接 import 与基线不一致（基线只许缩小；改完要同步 %s）：\n"
        "  新增（不许，域间调用走 capability）：%r\n"
        "  基线里有、实际已没有（改完没同步基线）：%r\n"
        "  次数变了：%r\n当前实况（可直接粘贴）：\n%s"
        % (os.path.basename(BASELINE), sorted(new), sorted(gone), sorted(changed.items()),
           json.dumps(got, indent=1, ensure_ascii=False)))


def declared_capabilities(read_fn=_read):
    """(能力集合 {(域, 子模块)}, 问题列表)：静态解析各域 plugin.py 的 provides 与 EXPORTS。"""
    caps, problems = set(), []
    for dom in BUSINESS:
        pp = os.path.join(SRC, dom, "plugin.py")
        if not os.path.isfile(pp):
            continue
        tree = ast.parse(read_fn(pp), filename=pp)
        exports = None
        owner_of = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "EXPORTS" for t in stmt.targets):
                exports = ast.literal_eval(stmt.value)
        for stmt in tree.body:
            for n in ast.walk(stmt):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                        and n.func.id == "Plugin"):
                    continue
                kw = {k.arg: k.value for k in n.keywords}
                if "provides" not in kw:
                    continue
                try:
                    provides = ast.literal_eval(kw["provides"])
                except (ValueError, TypeError):
                    problems.append("src/%s/plugin.py:%d provides 必须是字面量元组" % (dom, n.lineno))
                    continue
                for m in provides:
                    if exports is None or m not in exports:
                        problems.append("src/%s/plugin.py:%d provides 含 %r，但 EXPORTS 没有导出它"
                                        % (dom, n.lineno, m))
                    if m in owner_of:
                        problems.append("src/%s/plugin.py:%d 子模块 %r 已在第 %d 行声明过 provides"
                                        % (dom, n.lineno, m, owner_of[m]))
                    owner_of[m] = n.lineno
                    caps.add((dom, m))
    return caps, problems


def scan_consumers(read_fn=_read, declared=None):
    """(消费集合 {(域, 子模块)}, 消费点 [(文件, 行号, 域, 子模块)], 问题列表)：
    全 src 的 capability.require/lookup 调用。"""
    if declared is None:
        declared, decl_problems = declared_capabilities(read_fn)
    else:
        decl_problems = []
    uses, sites, problems = set(), [], []
    for full in _py_files():
        rel = os.path.relpath(full, SRC).replace(os.sep, "/")
        own = rel.split("/")[0] if "/" in rel else None
        _t, _p, owner_of, _f, _c, imports, calls, _n, _tr = _scanned(read_fn, full)
        # capability 模块的绑定名，几种 import 形态都要认（2026-12-03 审计：第一版漏了
        # 不带别名的 `import src.core.capability`——那时绑定的是顶层名字 src）：
        #   from src.core import capability [as c]      → c.require(...)
        #   import src.core.capability as c              → c.require(...)
        #   import src.core.capability                   → src.core.capability.require(...)
        #   from src import core [as c]                  → c.capability.require(...)
        # 另有 from src.core.capability import require [as r] → r(...)，记在 direct 里
        aliases, core_alias, direct = set(), set(), set()
        for n in imports:
            if isinstance(n, ast.ImportFrom) and n.module == "src.core":
                for al in n.names:
                    if al.name == "capability":
                        aliases.add(al.asname or "capability")
            elif isinstance(n, ast.ImportFrom) and n.module == "src":
                for al in n.names:
                    if al.name == "core":
                        core_alias.add(al.asname or "core")
            elif isinstance(n, ast.ImportFrom) and n.module == "src.core.capability":
                for al in n.names:
                    if al.name in CAP_CALLS:
                        direct.add(al.asname or al.name)
            elif isinstance(n, ast.Import):
                for al in n.names:
                    if al.name == "src.core.capability":
                        if al.asname:
                            aliases.add(al.asname)
                        else:
                            aliases.add("src.core")       # 无别名：调用写法是 src.core.capability.xxx
        for n in calls:
            d = _dotted(n.func)
            name = None
            if d:
                seg = d.split(".")
                if len(seg) == 2 and seg[0] in aliases and seg[1] in CAP_CALLS:
                    name = seg[1]                      # <capability 的别名>.require(...)
                elif (len(seg) == 4 and seg[0] == "src" and seg[1] == "core"
                      and seg[2] == "capability" and seg[3] in CAP_CALLS
                      and "src.core" in aliases):
                    name = seg[3]                      # src.core.capability.require(...)
                elif (len(seg) == 3 and seg[1] == "capability" and seg[2] in CAP_CALLS
                      and seg[0] in core_alias):
                    name = seg[2]                      # <core 的别名>.capability.require(...)
                elif len(seg) == 1 and seg[0] in direct:
                    name = seg[0]                      # 直接导入的 require / lookup
            if name is None:
                continue
            where = "src/%s:%d" % (rel, n.lineno)
            ok = (len(n.args) == 2 and not n.keywords and all(
                isinstance(a, ast.Constant) and isinstance(a.value, str) for a in n.args))
            if not ok:
                problems.append("%s capability.%s() 的两个参数必须是字符串字面量（守卫靠它查孤儿）"
                                % (where, name))
                continue
            dom, mod = (a.value for a in n.args)
            if owner_of[id(n)] in (_MODULE, _SCRIPT):     # 模块顶层（含类体、__main__ 块）
                problems.append("%s 模块顶层查表：capability.%s 只许写在函数 / 方法体内"
                                % (where, name))
            if (dom, mod) not in declared:
                problems.append("%s 孤儿消费：%s/%s 不在任何插件的 provides 里" % (where, dom, mod))
            if dom == own:
                problems.append("%s 查的是本域的 %s——域内直接 import 即可" % (where, mod))
            uses.add((dom, mod))
            sites.append((rel, n.lineno, dom, mod))
    return uses, sites, decl_problems + problems


# ---- 消费点所在的进程里必须真有插件提供它（能力表按进程隔离，写错了查表永远落空）----

def _load_host_side():
    """harness 域允许在主进程侧加载的模块清单（与进程隔离测试同一份，不另抄）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_fc_import_all_child_for_cap", os.path.join(ROOT, "tests", "helpers", "import_all_child.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return frozenset(mod.HOST_SIDE)


def _file_processes(rel):
    """该文件在 offload 形态下跑在哪些进程里。两插件的域按模块归属拆。"""
    parts = rel.split("/")
    if len(parts) == 1:
        return {"server.py": {"main"}, "worker_app.py": {"worker"}, "main.py": {"main"},
                "build.py": {"main"}}.get(rel)
    dom, modname = parts[0], parts[1][:-3]
    if dom == "harness":
        return {"main"} if ("src.harness." + modname) in _HOST_SIDE else {"worker"}
    if dom == "net" and modname in ("proxy", "proxy_usage"):
        return {"worker"}
    if dom == "lanzi":
        return {"worker"}
    return {"main"}                 # doc / editor / res / sys / term / vcs / net / eventlog


_HOST_SIDE = _load_host_side()


def _plugin_processes(p):
    return {"main": {"main"}, "worker": {"worker"}, "both": {"main", "worker"}}[p.process]


# ---- 进程沿真实调用链传播（2026-12-03 审计 P1 的教训）----
# 只按「文件属于哪个域」判进程不够。doc 域的 doc_tools.py 归主进程，但 harness/
# session.py 的 _doc_env()（worker 每条会话必经）导入并调用它的 sync_skills /
# build_env——那里的查表点在 worker 里执行，而能力表按进程隔离：主进程侧插件提供的
# res/res_boot、harness/skills_repo 在 worker 里查不到，查表必然落空（用户机器上
# 实锤：文档运行时环境注入失败、内置技能一个都不落位）。所以一个函数「会跑在哪些
# 进程」= 它所在文件的默认进程 ∪ 每个调用方（含跨文件、经 import 的调用方）的进程，
# 沿调用链传递到不动点；查表点必须在**其中每一个**进程里都有插件提供。

_MODULE = "<module>"
_SCRIPT = "<script>"      # 顶层 `if __name__ == "__main__":` 块：脚本直跑才执行
_INLINE = "<inline>"      # 顶层 `if not CLAUDE_OFFLOAD:` 块：单进程形态专属
_INLINE_TESTS = {"not CLAUDE_OFFLOAD"}     # ast.unparse 的写法
# 以角色专属参数启动时才走的入口函数：进程角色由启动参数决定，不是文件归属。
# main.py --claude-worker：同一个入口以 worker 角色启动（harness 会话等在此进程承载），
# 所以它和它的下游是 worker；调用它的 main() 是按 argv 分派的，不能把「主进程」传进去
_ROLE_ENTRIES = {("main.py", "_run_claude_worker_mode"): {"worker"}}


def _main_guard(node):
    """顶层 `if __name__ == "__main__":`（两种比较顺序都算）。"""
    if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
            and len(node.test.ops) == 1 and isinstance(node.test.ops[0], ast.Eq)):
        return False
    sides = [node.test.left] + list(node.test.comparators)
    names = [s.id for s in sides if isinstance(s, ast.Name)]
    consts = [s.value for s in sides if isinstance(s, ast.Constant)]
    return names == ["__name__"] and consts == ["__main__"]


def _inline_ids(tree):
    """模块顶层 inline 专属块内全部节点的 id。单进程形态下全部插件都挂在主进程、不存在
    错配；offload 形态根本不执行这块——两种形态都不会落空，所以这里的 import、以及经
    它建立的绑定发出的调用，不参与 offload 形态的进程传播（否则 server.py 的
    `from src.net.proxy import proxy_module_init` 会被算成主进程调用了它）。"""
    ids = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.If) and ast.unparse(stmt.test) in _INLINE_TESTS:
            ids.update(id(n) for n in ast.walk(stmt))
    return ids


def _scan(tree):
    """一次遍历收齐全部守卫要的东西（每个文件只走一遍——分几趟 ast.walk 曾占建图耗时的
    六成）：(父节点映射, {节点 id: 最外层封闭函数名}, 函数名, 类名, import 节点, 调用节点,
    Name 节点, try 节点)。
    封闭函数名：模块顶层（含类体）记 "<module>"；顶层 `if __name__ == "__main__":` 块内记
    "<script>"——那是脚本直跑才执行的部分，导入方进程走不到（主进程为了拿 _spawn_cmd 会
    import worker_app，不能因此把 worker_app.main() 之后的整条链都算成主进程）。"""
    parent, owner, funcs, classes = {}, {}, set(), set()
    imports, calls, names, tries = [], [], [], []
    stack = [(tree, None)]
    while stack:
        n, ow = stack.pop()
        if ow is None:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                ow = n.name
                funcs.add(n.name)
            elif _main_guard(n):
                ow = _SCRIPT
        owner[id(n)] = ow or _MODULE
        t = type(n)
        if t is ast.Import or t is ast.ImportFrom:
            imports.append(n)
        elif t is ast.Call:
            calls.append(n)
        elif t is ast.Name:
            names.append(n)
        elif t is ast.ClassDef:
            classes.add(n.name)
        elif t is ast.Try:
            tries.append(n)
        for ch in ast.iter_child_nodes(n):
            parent[id(ch)] = n
            stack.append((ch, ow))
    return parent, owner, funcs, classes, imports, calls, names, tries


@functools.lru_cache(maxsize=None)
def _module_rel(mod):
    """src.<...> → src 下的相对路径（X/m.py，或包的 X/__init__.py）；不是真实模块返回 None。"""
    parts = mod.split(".")
    if parts[0] != "src" or len(parts) < 2:
        return None
    base = os.path.join(SRC, *parts[1:])
    if os.path.isfile(base + ".py"):
        return "/".join(parts[1:]) + ".py"
    if os.path.isfile(os.path.join(base, "__init__.py")):
        return "/".join(parts[1:]) + "/__init__.py"
    return None


def _import_edges(n, rel):
    """一条 import 语句 → [(绑定名, 目标模块全名, 目标属性或 None)]，相对导入按 rel 解析。"""
    out = []
    if isinstance(n, ast.Import):
        for a in n.names:
            top = a.name.split(".")[0]
            out.append((a.asname or top, a.name if a.asname else top, None))
        return out
    pkg = ["src"] + rel.split("/")[:-1]
    if n.level:
        up = n.level - 1
        base = pkg[:len(pkg) - up] if up <= len(pkg) else []
        mod = ".".join(base + ([n.module] if n.module else []))
    else:
        mod = n.module or ""
    for a in n.names:
        full = (mod + "." + a.name) if mod else a.name
        if _module_rel(full) is not None:          # 导入的是子模块
            out.append((a.asname or a.name, full, None))
        else:                                      # 导入的是模块里的名字（函数 / 类 / 常量）
            out.append((a.asname or a.name, mod, a.name))
    return out


def _call_target(d, binds, local_funcs, classes, rel):
    """点分名字 → (目标文件, 目标函数, 目标是否 inline 专属)；解析不了返回 None（局部
    变量、第三方库、查表拿到的模块对象上的调用……那类调用的双方一定同进程，不需要
    传播）。"""
    parts = d.split(".")
    hit = next((k for k in range(len(parts), 0, -1) if ".".join(parts[:k]) in binds), None)
    if hit is None:
        # 本文件内的名字：g(...) / self.g(...) / cls.g(...) / 本文件的类名.g(...)
        tail = parts[1:] if (parts[0] in ("self", "cls") or parts[0] in classes) else parts
        return (rel, tail[0], False) if len(tail) == 1 and tail[0] in local_funcs else None
    mod, attr, inline = binds[".".join(parts[:hit])]
    rest = parts[hit:]
    if attr is not None:               # from X.m import g [as h]：h(...) 调的是 m 的 g
        f = _module_rel(mod) if not rest else None
        return (f, attr, inline) if f else None
    seg = mod.split(".") + rest        # 绑定到模块：目标是「模块全名 + 余下的第一段」
    for j in range(len(seg) - 1, 1, -1):
        f = _module_rel(".".join(seg[:j]))
        if f:
            return (f, seg[j], inline)
    return None


def _build_part(read_fn, full, rel):
    """单个文件的局部结果 (函数名, 边, {(行号): 调用点所在函数})。边 = (源节点, 目标节点)。"""
    _tree, parent, owner_of, funcs, classes, imports, calls, names, _tries = _scanned(read_fn, full)
    inline_of = _inline_ids(_tree)
    edges, func_at = [], {}
    binds = collections.defaultdict(dict)
    for n in imports:
        owner = owner_of[id(n)]
        # inline 专属块里的 import 在 offload 形态不执行：边从空进程节点发出 = 不传播
        inline = id(n) in inline_of
        src_node = (rel, _INLINE) if inline else (rel, owner)
        for name, mod, attr in _import_edges(n, rel):
            binds[owner][name] = (mod, attr, inline)
            if _module_rel(mod):
                edges.append((src_node, (_module_rel(mod), _MODULE)))
                seg = mod.split(".")
                for k in range(2, len(seg)):      # 导入子模块时各级父包的 __init__ 也执行
                    if _module_rel(".".join(seg[:k])):
                        edges.append((src_node, (_module_rel(".".join(seg[:k])), _MODULE)))
    visible_of = {}

    def visible(owner):                  # 每个函数的可见绑定只合成一次
        v = visible_of.get(owner)
        if v is None:
            v = dict(binds[_MODULE])
            v.update(binds[owner])       # 函数内的 import 遮蔽模块级的同名绑定
            visible_of[owner] = v
        return v

    def emit(n, d):                      # d 是调用 / 回调的点分名字；解析得到才连边
        owner = owner_of[id(n)]
        t = _call_target(d, visible(owner), funcs, classes, rel) if d else None
        if t:
            # 经 inline 专属绑定发出的调用同样只算 inline 形态的，不传播 offload 的进程
            edges.append((((rel, _INLINE) if t[2] else (rel, owner)), t[:2]))

    for n in calls:
        func_at[n.lineno] = owner_of[id(n)]
        emit(n, _dotted(n.func))
    for n in names:
        if n.id in funcs and isinstance(n.ctx, ast.Load):
            # 函数名当**回调**交给别人调用（Thread(target=f)、atexit.register(f)、路由
            # 登记……）才算会执行；存进容器字面量（_PROBES = {...: probe_x} 这种登记表）
            # 不算——否则一张表就让全部成员继承「导入方的进程」，全是误报
            p = parent.get(id(n))
            if ((isinstance(p, ast.Call) and any(ch is n for ch in p.args))
                    or (isinstance(p, ast.keyword) and p.value is n)):
                emit(n, n.id)
    return funcs, edges, func_at


_PARTS = {}          # 真实源码：文件 → 局部结果（源码在测试进程里不会变）


def _file_part(read_fn, full, rel):
    """局部结果按文件缓存。没被本次注入修改的文件一律用真实源码的缓存；被改的那一个
    缓存在 _inject 的闭包上（同一次注入被几个守卫扫到时只建一次）。"""
    k = os.path.normcase(full)
    mine = read_fn is not _read and k in getattr(read_fn, "_fc_changed", ())
    cache = read_fn._fc_parts if mine else _PARTS
    if k not in cache:
        cache[k] = _build_part(read_fn if mine else _read, full, rel)
    return cache[k]


def _call_graph(read_fn=_read):
    """({(文件, 函数): offload 形态下会跑在的进程集合}, {(文件, 行号): 调用点所在函数})。"""
    nodes, edges, func_at = {}, [], {}
    for full in _py_files():
        rel = os.path.relpath(full, SRC).replace(os.sep, "/")
        funcs, part_edges, part_at = _file_part(read_fn, full, rel)
        nodes[rel] = funcs
        edges += part_edges
        func_at.update({(rel, ln): f for ln, f in part_at.items()})
    procs = {(rel, f): set(_ROLE_ENTRIES.get((rel, f)) or _file_processes(rel) or ())
             for rel, fs in nodes.items() for f in fs | {_MODULE, _SCRIPT}}
    changed = True
    while changed:
        changed = False
        for src_node, dst_node in edges:
            if dst_node in _ROLE_ENTRIES:
                continue               # 角色专属入口：进程由启动参数定，不吃调用方的进程
            add = procs.get(src_node, set()) - procs.setdefault(dst_node, set())
            if add:
                procs[dst_node] |= add
                changed = True
    return procs, func_at


def consumer_process_violations(read_fn=_read, plugins=None):
    """查表点必须在它「可能执行的每一个进程」里都有插件提供。返回问题列表。"""
    plugins = plugins or {p.name: p for p in registry.load_all(strict=True)}
    _u, sites, problems = scan_consumers(read_fn)
    problems = list(problems)
    procs, func_at = _call_graph(read_fn)
    for rel, ln, dom, mod in sites:
        providers = [p for p in plugins.values()
                     if p.capability_domain() == dom and mod in p.provides]
        if not providers:
            continue                # 孤儿消费由 scan_consumers 报
        func = func_at.get((rel, ln), _MODULE)
        runs = procs.get((rel, func), set())
        have = set().union(*(_plugin_processes(p) for p in providers))
        if runs - have:
            problems.append(
                "src/%s:%d（%s()，会跑在 %s 进程）查 %s/%s，但提供它的插件 %s 只挂载到 %s"
                "——在 %s 里查表永远落空。跨进程的按需依赖保留直接 import + try/except ImportError"
                % (rel, ln, func, "/".join(sorted(runs)), dom, mod,
                   ", ".join(p.name for p in providers), "/".join(sorted(have)),
                   "/".join(sorted(runs - have))))
    return problems


# ---- 保留的域间直接 import：每一处都必须「提供方不在时降级」或「缺了就级联跳过」----

# 顶层保留的直接 import → 声明它的插件名。要求该插件 requires 了目标域的某个插件：
# 缺了对方，本域的蓝图模块根本导入不了——让失败发生在挂载期、由 registry 记成
# 「依赖缺失」并级联跳过，而不是运行到一半一个裸 ImportError
TOP_LEVEL_REQUIRED = {
    ("harness/session.py", "src.eventlog"): "harness",
    ("harness/ai_browser.py", "src.net"): "harness-browser",
    ("vcs/api.py", "src.editor"): "vcs",
}
_IMPORT_ERR_HANDLERS = {"Exception", "ImportError", "BaseException", "ModuleNotFoundError"}


def _catches_import_error(handler):
    if handler.type is None:
        return True                                  # 裸 except
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(x, ast.Name) and x.id in _IMPORT_ERR_HANDLERS for x in names)


def retained_import_violations(read_fn=_read, plugins=None):
    """(问题列表, 检查过的域间直接 import 数)。基线上每一处：
    函数内的 → 必须在能接住 ImportError 的 try 体里；顶层的 → 必须登记并有 requires。"""
    plugins = plugins or {p.name: p for p in registry.load_all(strict=True)}
    domain_plugins = collections.defaultdict(set)
    for p in plugins.values():
        domain_plugins[p.capability_domain()].add(p.name)
    problems, checked = [], 0
    for full in _py_files():
        rel = os.path.relpath(full, SRC).replace(os.sep, "/")
        if "/" not in rel or rel.split("/")[0] not in BUSINESS:
            continue
        dom = rel.split("/")[0]
        _t, _p, owner_of, _f, _c, imports, _calls, _names, tries = _scanned(read_fn, full)
        for n in imports:
            for mod in _node_targets(n, rel):
                cross = _is_cross_domain(mod, dom)
                if cross is None:
                    continue
                checked += 1
                where = "src/%s:%d → src.%s.%s" % (rel, n.lineno, cross[0], cross[1])
                if owner_of[id(n)] in (_MODULE, _SCRIPT):
                    owner = TOP_LEVEL_REQUIRED.get((rel, "src." + cross[0]))
                    p = plugins.get(owner or "")
                    if p is None or not (set(p.requires) & domain_plugins.get(cross[0], set())):
                        problems.append(
                            "%s 顶层直接 import：要么改走 capability，要么在 TOP_LEVEL_REQUIRED 登记"
                            "并给插件 %r 写 requires" % (where, owner))
                elif not any(any(ch is n for ch in t.body)
                             and any(_catches_import_error(h) for h in t.handlers) for t in tries):
                    problems.append(
                        "%s 函数内的域间直接 import 必须包在能接住 ImportError 的 try 体里"
                        "（提供方目录不在时降级，而不是抛）" % where)
    return problems, checked


def test_consumers_are_satisfiable_in_their_own_process():
    problems = consumer_process_violations()
    assert not problems, "\n  ".join(problems)


def test_retained_direct_imports_degrade_or_declare_requires():
    problems, checked = retained_import_violations()
    assert not problems, "\n  ".join(problems)
    base = json.loads(_read(BASELINE))
    total = sum(sum(d.values()) for d in base.values())     # 与检查器同口径：按出现次数
    assert checked == total, "检查了 %d 处，基线有 %d 处——有直接 import 没被这个守卫看到" % (
        checked, total)


def test_provides_are_declared_subset_of_exports():
    caps, problems = declared_capabilities()
    assert not problems, "\n  ".join(problems)
    assert all(d in BUSINESS and m for d, m in caps)
    # 与运行期互为表里：discover 出来的插件 provides 展开后就是这集合
    runtime = {(p.capability_domain(), m) for p in registry.load_all(strict=True)
               for m in p.provides}
    assert runtime == caps, (sorted(runtime), sorted(caps))


def test_consumers_are_literal_in_functions_and_not_orphans():
    uses, sites, problems = scan_consumers()
    assert not problems, "\n  ".join(problems)
    caps, _ = declared_capabilities()
    assert uses <= caps
    assert len(sites) >= 40, "消费点只有 %d 处——积木 2.0 批 2 改写了 50 多处，扫描器可能漏了" % len(sites)


# ================================================================ D. 变异自检（内存注入，零副本）

_RES_BOOT = os.path.normcase(os.path.join(SRC, "res", "res_boot.py"))
_DOC_PLUGIN = os.path.normcase(os.path.join(SRC, "doc", "plugin.py"))
_FILE_TREE = os.path.normcase(os.path.join(SRC, "editor", "file_tree.py"))
_DOC_TOOLS = os.path.normcase(os.path.join(SRC, "doc", "doc_tools.py"))
_META_IMPORT = "        from src.harness import meta as _m\n"     # 基线内的一条（跨进程保留）


_DT_HOOK_REQUIRE = "    rb = _res_boot()        # 直接 import，不走能力表——见 _res_boot 上方\n"
_DT_HOOK_LOOKUP = "                _sr = _skills_repo()     # 直接 import，不走能力表——见 _skills_repo 上方\n"


def _inject(res_tail="", res_top="", doc_provides=None, drop_meta=False, dt=None):
    """内存注入：res_boot.py 文件尾追加代码 / 文件头（app_state 导入之后）插顶层 import、
    doc 的 plugin.py 改 provides、editor/file_tree.py 删掉一条基线内的 import、
    doc_tools.py 的某个点改回查表（dt="require" 改 runtime_root，"lookup" 改 sync_skills）。"""
    def rf(path):
        s = _read(path)
        p = os.path.normcase(path)
        if p == _RES_BOOT and res_tail:
            s += "\n" + textwrap.dedent(res_tail)
        if p == _RES_BOOT and res_top:
            anchor = "from src import app_state as _st\n"
            assert anchor in s
            s = s.replace(anchor, anchor + res_top, 1)
        if p == _DOC_PLUGIN and doc_provides is not None:
            assert 'name="doc",' in s
            # doc 已有 provides 声明：先去掉，否则同一个 Plugin() 里出现两个同名关键字
            s = re.sub(r"\n\s*provides=\([^)]*\),[^\n]*", "", s, count=1)
            s = s.replace('name="doc",', 'name="doc", provides=%r,' % (doc_provides,), 1)
        if p == _FILE_TREE and drop_meta:
            assert _META_IMPORT in s
            s = s.replace(_META_IMPORT, "", 1)
        if p == _DOC_TOOLS and dt == "require":
            assert _DT_HOOK_REQUIRE in s
            s = s.replace(_DT_HOOK_REQUIRE,
                          "    from src.core import capability as _cap\n"
                          "    rb = _cap.require('res', 'res_boot')\n", 1)
        if p == _DOC_TOOLS and dt == "lookup":
            assert _DT_HOOK_LOOKUP in s
            s = s.replace(_DT_HOOK_LOOKUP,
                          "                from src.core import capability as _cap\n"
                          "                _sr = _cap.lookup('harness', 'skills_repo')\n", 1)
        return s
    # 同一次注入会被几个守卫反复扫到：没被改的文件一律用真实源码的缓存（_scanned /
    # _file_part 认 _fc_changed），被改的那几个缓存在闭包上，只解析、建图一次
    rf._fc_changed = {_RES_BOOT} if (res_tail or res_top) else set()
    rf._fc_changed |= {_DOC_PLUGIN} if doc_provides is not None else set()
    rf._fc_changed |= {_FILE_TREE} if drop_meta else set()
    rf._fc_changed |= {_DOC_TOOLS} if dt else set()
    rf._fc_scans, rf._fc_parts = {}, {}
    return rf


def test_mutation_baseline_guard_catches_new_and_unsynced():
    # 新增一条基线外的域间直接 import → 必须红
    new, gone, changed = _diff_against_baseline(_grouped(cross_domain_imports(
        _inject(res_tail="def _probe():\n    from src.lanzi import bot\n"))))
    assert [k for k in new if k == ("res/res_boot.py", "src.lanzi.bot")], new
    assert not gone and not changed
    # 删掉一条基线内的（= 改完没同步基线）→ 也必须红
    new, gone, changed = _diff_against_baseline(_grouped(cross_domain_imports(
        _inject(drop_meta=True))))
    assert [k for k in gone if k == ("editor/file_tree.py", "src.harness.meta")], gone
    assert not new and not changed
    # 对照：什么都没动 → 与基线一致（证明上面的红是注入造成的）
    new, gone, changed = _diff_against_baseline(_grouped(cross_domain_imports()))
    assert not new and not gone and not changed


def test_mutation_consumer_guard_catches_three_kinds_and_spares_legal():
    # 1) 模块顶层查表
    _u, _s, probs = scan_consumers(_inject(res_tail=(
        "from src.core import capability\n"
        "capability.require('harness', 'claude_setup')\n")))
    assert any("模块顶层查表" in p for p in probs), probs
    # 2) 孤儿消费（函数体内、名字没人提供）
    _u, _s, probs = scan_consumers(_inject(res_tail=(
        "def _probe():\n"
        "    from src.core import capability\n"
        "    return capability.require('ghost', 'nothing')\n")))
    assert any("孤儿消费" in p and "ghost/nothing" in p for p in probs), probs
    # 2b) 同一个孤儿换三种 import 写法也必须报。第一版只认 `from src.core import
    #     capability`——不带别名的 `import src.core.capability` 漏了（审计实测注入不报）
    for pre, call in (("import src.core.capability as cap\n", "cap.require"),
                      ("import src.core.capability\n", "src.core.capability.require"),
                      ("from src import core\n", "core.capability.require"),
                      ("from src import core as c\n", "c.capability.require")):
        _u, _s, probs = scan_consumers(_inject(res_tail=(
            pre + "def _probe():\n    return %s('ghost', 'nothing')\n" % call)))
        assert any("孤儿消费" in p and "ghost/nothing" in p for p in probs), (call, probs)
    # 3) 非字面量参数
    _u, _s, probs = scan_consumers(_inject(res_tail=(
        "def _probe(d, m):\n"
        "    from src.core import capability\n"
        "    return capability.lookup(d, m)\n")))
    assert any("字面量" in p for p in probs), probs
    # 4) provides 写了 EXPORTS 没有的名字
    _caps, probs = declared_capabilities(_inject(doc_provides=("doc_store", "not_exported")))
    assert any("not_exported" in p and "EXPORTS" in p for p in probs), probs
    # 反向（不误报）：doc 声明提供 doc_store（真实 plugin.py 里就是这么声明的，这里不动
    # 它——改窄了会让真实代码里查 doc_tools 的 3 处连带变孤儿），res 在函数体内查它——合法
    rf = _inject(res_tail=(
        "def _probe():\n"
        "    from src.core import capability\n"
        "    return capability.require('doc', 'doc_store')\n"))
    caps, probs = declared_capabilities(rf)
    assert ("doc", "doc_store") in caps and not probs, probs
    uses, sites, probs = scan_consumers(rf, declared=caps)
    assert ("doc", "doc_store") in uses and not probs, probs
    # 5) 进程守卫：res（主进程）在函数里查 harness 的 session——提供它的插件只在
    #    worker 挂载，查表永远落空 → 必须红
    probs = consumer_process_violations(_inject(res_tail=(
        "def _probe():\n    return _cap.require('harness', 'session')\n")))
    assert any("永远落空" in p and "harness/session" in p for p in probs), probs
    #    反向（不误报）：res（主进程）查 doc 的 doc_tools（doc 也是主进程插件）——合法
    probs = consumer_process_violations(_inject(
        res_tail="def _probe():\n    return _cap.require('doc', 'doc_tools')\n"))
    assert not probs, probs


def test_mutation_retained_import_guard_catches_bare_and_undeclared():
    import dataclasses
    real = {p.name: p for p in registry.load_all(strict=True)}
    bare = "def _probe():\n    from src.harness.meta import _meta_load\n"
    # 函数内、不在 try 里 → 必须红
    probs, _n = retained_import_violations(_inject(res_tail=bare))
    assert any("必须包在" in p and "src.harness.meta" in p for p in probs), probs
    # 在 try 里，但 except 接不住 ImportError → 必须红
    probs, _n = retained_import_violations(_inject(res_tail=(
        "def _probe():\n    try:\n        from src.harness.meta import _meta_load\n"
        "    except ValueError:\n        pass\n")))
    assert any("必须包在" in p for p in probs), probs
    # 顶层、没登记 → 必须红
    probs, _n = retained_import_violations(_inject(res_top="from src.doc import doc_store\n"))
    assert any("TOP_LEVEL_REQUIRED" in p for p in probs), probs
    # 登记了、但插件没有 requires（把 harness 的 requires 抹掉）→ 必须红
    stripped = dict(real)
    stripped["harness"] = dataclasses.replace(real["harness"], requires=())
    probs, _n = retained_import_violations(plugins=stripped)
    assert any("src.eventlog" in p and "'harness'" in p for p in probs), probs
    # 对照（不误报）：真实的保留项各就各位 → 零问题。26 = 基线里各处出现次数之和
    # （2026-12-04 加了 session._doc_panel_hook → doc_tools：worker 的文档监视取面板
    # 类型与打开入口，跨进程按需依赖，包在 try/except ImportError 里；同日批 3 又把
    # server.py 的迁移重绑批下沉进 res/data_routes.py——main 侧没有那些模块的能力
    # 登记的 7 处按「try 接住 ImportError」保留；对 main 侧能力表现成有的
    # editor/editor_files 与 harness/skills_repo 走查表，基线 19 → 28。2026-12-05
    # 对外版零残留：迁移函数不再直接 import lanzi（改走 app_state 的补绑登记），
    # 28 → 26——基线只许缩小）
    probs, checked = retained_import_violations()
    assert not probs and checked == 26, (probs, checked)


def test_mutation_process_guard_follows_the_real_call_chain(monkeypatch):
    """2026-12-03 审计 P1 的回归钉。doc_tools.py 属于 doc 域（主进程侧插件），但
    harness/session.py 的 _doc_env()（worker 每条会话必经）导入并调用它——按「文件归属」
    判进程的旧守卫看不见；批 2 把它改成查表后，真实 worker 里全部落空（文档运行时环境
    注入失败、8 个内置技能一个不落位），而单测全绿（conftest 给测试进程登记了全量能力）。
    守卫必须沿调用链把 worker 传给 doc_tools 的这几个函数。"""
    me = sys.modules[__name__]
    # 1) runtime_root 改回 require → 必须红，并点名 worker 与出问题的那个函数
    probs = consumer_process_violations(_inject(dt="require"))
    hit = [p for p in probs if "src/doc/doc_tools.py" in p and "res/res_boot" in p]
    assert hit, probs
    assert "runtime_root()" in hit[0] and "worker" in hit[0] and "永远落空" in hit[0], hit
    # 2) lookup 型同样要拦（P1 的另一半：sync_skills 查到 None，内置技能全部报错）
    probs = consumer_process_violations(_inject(dt="lookup"))
    hit = [p for p in probs if "src/doc/doc_tools.py" in p and "harness/skills_repo" in p]
    assert hit and "sync_skills()" in hit[0], probs
    # 3) 不误报：data_hygiene 也被 worker 的 routes.py 导入（cleanup_throttled），但它的
    #    查表点在 manual_clean / _dl_recycle 里、不在那条调用链上 → 真实代码零报告
    assert not consumer_process_violations()
    # 4) 三条「条件性入口」规则都得是在起作用的——各自清掉，真实代码立刻被误报。
    #    这同时证明它们不是恒真的空转：没有它们，proxy.py 会被算成跑在主进程
    orig = {k: getattr(me, k) for k in ("_ROLE_ENTRIES", "_inline_ids", "_main_guard")}

    def without(rule, stub):
        for k, v in orig.items():
            monkeypatch.setattr(me, k, stub if k == rule else v)
        monkeypatch.setattr(me, "_PARTS", {})       # 规则变了：真实源码的扫描与建图结果
        monkeypatch.setattr(me, "_SCANS", {})      # 要按新规则重建
        return consumer_process_violations()

    # main.py --claude-worker 是 worker 角色的入口，不能吃 main() 的主进程
    p = without("_ROLE_ENTRIES", {})
    assert any("proxy_shutdown()" in x and "main" in x for x in p), p
    # server.py 的 `if not CLAUDE_OFFLOAD:` 是单进程形态专属
    p = without("_inline_ids", lambda tree: set())
    assert any("proxy_module_init()" in x for x in p), p
    # worker_app.py 的 `if __name__ == "__main__":` 是脚本直跑才执行
    p = without("_main_guard", lambda n: False)
    assert any("proxy_shutdown()" in x for x in p), p
