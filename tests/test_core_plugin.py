# -*- coding: utf-8 -*-
"""积木底座的机制测试：src/core/plugin.py + src/core/registry.py。

与 test_plugin_contract.py 的分工：这里用临时假包验证「机制本身对」
（校验 / 解析 / 拓扑 / 发现 / 挂载）；那边针对真实 src 验证「各域声明合法、
引用可解析、边界没破」。

每条关键断言都带反向自检（2026-12-02 用户令：阶段 0 不许是样子工程）——
尤其 has_plugin_module 必须认得打包形态的 plugin.<ABI标签>.pyd：第一版用
isfile("plugin.py") 判断，源码形态全绿、打包版所有蓝图静默消失。
"""
import os
import sys
import textwrap

import pytest
from flask import Blueprint, Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.core import registry  # noqa: E402
from src.core.plugin import Plugin, register, resolve_ref  # noqa: E402


# ---------------- Plugin 声明期校验 ----------------

def test_plugin_rejects_bad_declarations():
    with pytest.raises(ValueError):
        Plugin(name="")
    with pytest.raises(ValueError):
        Plugin(name="x", process="gpu")
    # 字符串引用必须是「模块路径:属性名」——写错在 import plugin.py 时就暴露
    with pytest.raises(ValueError):
        Plugin(name="x", blueprints=("no.colon.here",))
    with pytest.raises(ValueError):
        Plugin(name="x", setup="no.colon.here")


def test_plugin_normalizes_lists_and_lists_refs():
    p = Plugin(name="x", blueprints=["m:a", "m:b", "m:a"], actions=["act"],
               requires=["dep"], setup="m:setup")
    assert p.blueprints == ("m:a", "m:b", "m:a")
    assert p.actions == ("act",) and p.requires == ("dep",)
    assert p.refs() == ("m:a", "m:b", "m:setup")      # 去重、保声明顺序


def test_resolve_ref_object_passes_through_and_bad_attr_is_import_error():
    obj = object()
    assert resolve_ref(obj) is obj
    assert resolve_ref("src.core.plugin:Plugin") is Plugin
    with pytest.raises(ImportError) as ei:
        resolve_ref("src.core.plugin:NO_SUCH_ATTR")
    assert "src.core.plugin:NO_SUCH_ATTR" in str(ei.value)   # 报错里带完整引用串
    with pytest.raises(ImportError):
        resolve_ref("src.no_such_module_xyz:thing")
    with pytest.raises(ValueError):
        resolve_ref("bad-format")


# ---------------- ordered：拓扑 / 缺失 / 环 ----------------

def _p(name, requires=(), process="main"):
    return Plugin(name=name, requires=requires, process=process)


def test_ordered_is_topological_and_deterministic():
    got = [p.name for p in registry.ordered([
        _p("net"), _p("proxy", ["net"]), _p("alpha", ["proxy"]), _p("zeta")])]
    assert got == ["net", "proxy", "alpha", "zeta"]        # 依赖在前，同层字典序


def test_ordered_reports_missing_dependency_and_cycle_path():
    with pytest.raises(ValueError) as ei:
        registry.ordered([_p("a", ["ghost"])])
    assert "ghost" in str(ei.value)
    with pytest.raises(ValueError) as ei:
        registry.ordered([_p("a", ["c"]), _p("b", ["a"]), _p("c", ["b"])])
    msg = str(ei.value)
    assert "环" in msg and "a" in msg and "b" in msg and "c" in msg


def test_cross_process_requires_is_not_missing_and_filter_is_by_process():
    """guest(worker) 依赖 host(main)：全集上校验不判缺失；过滤仍各归各进程。"""
    plugins = [_p("host", process="main"), _p("guest", ["host"], process="worker"),
               _p("both", process="both")]
    # 全集上校验不判缺失；both 无依赖按字典序在最前，host 必须先于依赖它的 guest
    assert [p.name for p in registry.ordered(plugins)] == ["both", "host", "guest"]
    main = [p.name for p in plugins if p.process in ("main", "both")]
    worker = [p.name for p in plugins if p.process in ("worker", "both")]
    assert main == ["host", "both"] and worker == ["guest", "both"]


def test_load_all_rejects_bad_process():
    with pytest.raises(ValueError):
        registry.load_all(process="gpu")


# ---------------- 发现机制（临时假包） ----------------

HEADER = "from src.core.plugin import Plugin\n"


class FakePkg:
    """在 tmp_path 里造一个可导入的假包，按域写文件。"""

    def __init__(self, tmp_path, monkeypatch, name="fc_fake_pkg_for_plugin_test"):
        self.root = tmp_path
        self.name = name
        self.dir = tmp_path / name
        self.dir.mkdir()
        (self.dir / "__init__.py").write_text("", encoding="utf-8")
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setattr(registry, "report_load_error", self._report)
        self.errors = []

    def _report(self, where, exc):
        self.errors.append((where, exc))

    def write(self, rel, body=""):
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(HEADER + textwrap.dedent(body), encoding="utf-8")
        return p

    def domain(self, d):
        """只建一个空包（没有 plugin 模块）。"""
        self.write(d + "/__init__.py")

    def cleanup(self):
        for k in [k for k in sys.modules if k == self.name or k.startswith(self.name + ".")]:
            del sys.modules[k]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    fp = FakePkg(tmp_path, monkeypatch)
    yield fp
    fp.cleanup()


def _names(plugins):
    return [p.name for p in plugins]


def _reported(fake):
    return sorted(w for w, _e in fake.errors)


def test_discover_finds_plugin_domains_and_skips_others(fake):
    fake.domain("plain")                     # 没有 plugin 模块：正常，静默跳过
    fake.domain("alpha")
    fake.domain("beta")
    fake.domain("_private")
    fake.write("alpha/plugin.py", "PLUGIN = Plugin(name='alpha')\n")
    fake.write("beta/plugin.py",
               "PLUGINS = [Plugin(name='beta1', requires=['alpha']), "
               "Plugin(name='beta2', process='worker')]\n")
    fake.write("_private/plugin.py", "raise AssertionError('下划线开头的域不参与发现')\n")
    (fake.dir / "not_a_dir.py").write_text("", encoding="utf-8")
    got = registry.discover(fake.name)
    assert _names(got) == ["alpha", "beta1", "beta2"]    # 已拓扑排序
    assert fake.errors == []


def test_has_plugin_module_recognizes_packaged_pyd_names(tmp_path):
    """反向自检：打包形态的文件名是 plugin.<ABI标签>.pyd，不是 plugin.py。

    第一版 isfile("plugin.py") 在这里返回 False——源码形态永远测不出来。
    只查找不导入，所以放空文件即可。
    """
    def domain(tag, files=(), dirs=()):
        dom = tmp_path / tag
        dom.mkdir()
        for f in files:
            (dom / f).write_bytes(b"")
        for dname in dirs:
            (dom / dname).mkdir()
        return registry.has_plugin_module(str(dom))

    assert domain("empty") is False
    assert domain("src_form", ["__init__.py", "plugin.py"]) is True
    assert domain("packaged", ["__init__.cp314-win_amd64.pyd",
                               "plugin.cp314-win_amd64.pyd"]) is True     # 正包
    assert domain("bytecode", ["plugin.pyc"]) is True
    assert domain("other", ["pluginx.py", "plugin.old", "helper.py"]) is False
    assert domain("dir_named_plugin", dirs=["plugin"]) is False
    assert registry.has_plugin_module(str(tmp_path / "no_such_domain")) is False


def test_discover_never_runs_init_of_domains_without_plugin(fake, monkeypatch):
    """没接入的域：它的 __init__ 绝不能被执行（进程隔离）。

    反向验证在下半段：把「先查文件」换成「每个域都试导入」，哨兵立刻被打到。
    """
    fake.write("plain/__init__.py", "raise AssertionError('未接入域的 __init__ 被执行了')\n")
    fake.domain("alpha")
    fake.write("alpha/plugin.py", "PLUGIN = Plugin(name='alpha')\n")
    assert _names(registry.discover(fake.name)) == ["alpha"]
    assert (fake.name + ".plain") not in sys.modules
    assert fake.errors == []

    monkeypatch.setattr(registry, "has_plugin_module", lambda d: True)
    with pytest.raises(AssertionError):
        registry.discover(fake.name, strict=True)


def test_discover_reports_broken_plugins_and_strict_raises(fake):
    fake.domain("alpha")
    fake.write("alpha/plugin.py", "PLUGIN = Plugin(name='alpha')\n")
    fake.write("broken/plugin.py", "import no_such_module_xyz\n")
    fake.write("nop/plugin.py", "")                         # 没定义 PLUGIN
    fake.write("badref/plugin.py", "PLUGIN = 'not a plugin'\n")
    fake.write("dupe/plugin.py", "PLUGIN = Plugin(name='alpha')\n")   # 重名
    got = registry.discover(fake.name)
    assert _names(got) == ["alpha"]                         # 坏的跳过，好的照常
    reported = _reported(fake)
    for mod in ("broken", "nop", "badref", "dupe"):
        assert "%s.%s.plugin" % (fake.name, mod) in reported, reported

    # strict：按域名字母序第一个坏域（badref）就抛，后面的不再看
    with pytest.raises(TypeError):
        registry.discover(fake.name, strict=True)


def test_discover_reports_when_nothing_found(fake):
    fake.domain("plain")
    assert registry.discover(fake.name) == []
    assert len(fake.errors) == 1 and "未发现任何插件" in str(fake.errors[0][1])
    with pytest.raises(RuntimeError):
        registry.discover(fake.name, strict=True)


# ---------------- register：挂载语义（真实 Flask） ----------------

class _FakeDomain:
    """一个可被字符串引用的假域：一个蓝图 + 一个 setup（塞进 sys.modules）。"""

    def __init__(self, fake, name="alpha"):
        self.bp = Blueprint(name, __name__)
        self.setup_calls = []

        def setup(app):
            self.setup_calls.append(sorted(app.blueprints))
        self.setup = setup
        sys.modules["%s.%s" % (fake.name, name)] = self


@pytest.fixture
def flask_app():
    return Flask("fc_plugin_test")


def _mounted(app):
    return getattr(app, "extensions", {}).get("fc_plugins", set())


def test_register_mounts_setup_then_blueprints_and_is_idempotent(fake, flask_app):
    dom = _FakeDomain(fake)
    p = Plugin(name="alpha", blueprints=("%s.alpha:bp" % fake.name,),
               setup="%s.alpha:setup" % fake.name)
    assert register(flask_app, p) is True
    assert "alpha" in flask_app.blueprints
    # setup 先于蓝图挂载：它看到的 app 上还没有本插件的蓝图
    assert dom.setup_calls == [[]]
    assert "alpha" in _mounted(flask_app)
    n_rules = len(list(flask_app.url_map.iter_rules()))
    assert register(flask_app, p) is False                  # 幂等
    assert len(list(flask_app.url_map.iter_rules())) == n_rules
    assert dom.setup_calls == [[]]                          # setup 没有重跑


def test_register_failure_leaves_app_untouched(fake, flask_app):
    dom = _FakeDomain(fake)
    before_bps = dict(flask_app.blueprints)
    # 蓝图引用解析失败（属性不存在）：setup 不得被调用、app 不得被改动
    p = Plugin(name="alpha", blueprints=("%s.alpha:NO_SUCH_BP" % fake.name,),
               setup="%s.alpha:setup" % fake.name)
    with pytest.raises(ImportError):
        register(flask_app, p)
    assert flask_app.blueprints == before_bps
    assert dom.setup_calls == []
    assert "alpha" not in _mounted(flask_app)
    # setup 自己抛异常：蓝图还没挂、也不记为已挂载（修好后可重试）
    dom.setup = lambda app: (_ for _ in ()).throw(RuntimeError("boom"))
    p2 = Plugin(name="alpha", blueprints=("%s.alpha:bp" % fake.name,),
                setup="%s.alpha:setup" % fake.name)
    with pytest.raises(RuntimeError):
        register(flask_app, p2)
    assert flask_app.blueprints == before_bps
    assert "alpha" not in _mounted(flask_app)


# ---------------- 容错隔离（2026-12-02 审计 P1-2 / P1-3） ----------------

def test_load_all_non_strict_isolates_broken_worker_domain_from_main(fake):
    """worker 专属域（harness）损坏导致同进程下游（lanzi）悬空时，主进程 load_all('main')
    不得受牵连抛错；worker 侧非 strict 也只跳过悬空的 lanzi 并记错。"""
    fake.domain("alpha")
    fake.domain("wbase")
    fake.domain("wchild")
    fake.write("alpha/plugin.py", "PLUGIN = Plugin(name='alpha', process='main')\n")
    fake.write("wbase/plugin.py", "raise RuntimeError('worker 域损坏')\n")
    fake.write("wchild/plugin.py",
               "PLUGIN = Plugin(name='wchild', requires=['wbase'], process='worker')\n")

    # 主进程：不受 worker 悬空依赖影响，健康返回 alpha
    got_main = registry.load_all(process="main", package=fake.name, strict=False)
    assert _names(got_main) == ["alpha"]
    # worker 进程：wchild 因依赖 wbase 缺失被跳过并记错，不崩溃
    got_worker = registry.load_all(process="worker", package=fake.name, strict=False)
    assert got_worker == []
    assert any(w == "wchild" for w, _e in fake.errors), fake.errors

    # strict=True：全集严格报错（发现期先抛出）
    with pytest.raises(RuntimeError):
        registry.load_all(process="main", package=fake.name, strict=True)


def test_mount_all_isolates_register_failure_and_skips_dependents(fake, flask_app):
    """单个插件挂载期抛错（坏引用或 setup 异常）不得拖死其余健康插件；
    但依赖该坏插件的下游插件须同步跳过并记错。"""
    _FakeDomain(fake, "good_mod")
    _FakeDomain(fake, "dep_mod")
    fake.domain("good")
    fake.domain("bad")
    fake.domain("dep_on_bad")
    fake.write("good/plugin.py",
               "PLUGIN = Plugin(name='good', blueprints=('%s.good_mod:bp',))\n" % fake.name)
    fake.write("bad/plugin.py",
               "PLUGIN = Plugin(name='bad', blueprints=('%s.good_mod:NO_SUCH_BP',))\n" % fake.name)
    fake.write("dep_on_bad/plugin.py",
               "PLUGIN = Plugin(name='dep_on_bad', requires=('bad',), "
               "blueprints=('%s.dep_mod:bp',))\n" % fake.name)

    mounted = registry.mount_all(flask_app, process="main", package=fake.name, strict=False)
    assert _names(mounted) == ["good"]
    assert "good_mod" in flask_app.blueprints
    assert "dep_mod" not in flask_app.blueprints
    reported = _reported(fake)
    assert "bad" in reported and "dep_on_bad" in reported, reported

    # strict=True：挂载期异常直接抛出
    with pytest.raises(ImportError):
        registry.mount_all(Flask("strict_app"), process="main", package=fake.name, strict=True)


def test_register_rejects_non_plugin(flask_app):
    with pytest.raises(TypeError):
        register(flask_app, object())


def test_register_rejects_same_named_blueprint_that_is_another_object(fake, flask_app):
    """同名蓝图、却是另一个对象：必须报错，不能静默跳过。

    静默跳过 = 插件被记为「已挂载」、app 上挂的却不是它的蓝图（审查时发现，
    原实现比 Flask 自己的断言还宽松）。同一个对象重复挂载仍然跳过。
    """
    dom = _FakeDomain(fake)
    other = Blueprint("alpha", __name__)              # 同名、不同对象
    flask_app.register_blueprint(other)
    before = dict(flask_app.blueprints)
    p = Plugin(name="alpha", blueprints=("%s.alpha:bp" % fake.name,))
    with pytest.raises(ValueError) as ei:
        register(flask_app, p)
    assert "不是同一个对象" in str(ei.value)
    assert flask_app.blueprints == before and "alpha" not in _mounted(flask_app)
    # 同一个对象：幂等跳过
    flask_app2 = Flask("fc_plugin_test_2")
    register(flask_app2, p)
    assert register(flask_app2, p) is False
    assert flask_app2.blueprints["alpha"] is dom.bp


def test_plugin_gives_readable_errors_for_common_mistakes():
    with pytest.raises(ValueError) as ei:             # 漏了逗号：blueprints="a:b"
        Plugin(name="x", blueprints="a:b")
    assert "blueprint=" in str(ei.value)
    with pytest.raises(ValueError):                   # 属性只支持一级
        Plugin(name="x", blueprints=("m:a.b",))


def test_load_errors_are_kept_regardless_of_logging_facilities(monkeypatch):
    """加载错误进进程内列表：不依赖 stderr（GUI 形态为 None）与 backend_log
    （未 install 时 log() 直接丢弃）——这两条在打包形态下都可能失效。"""
    import src.core.registry as reg
    before = len(reg.LOAD_ERRORS)
    monkeypatch.setattr(reg.sys, "stderr", None)
    reg.report_load_error("fake.x.plugin", RuntimeError("boom"))
    got = reg.load_errors()
    assert len(got) == before + 1
    assert "fake.x.plugin" in got[-1] and "boom" in got[-1]
    del reg.LOAD_ERRORS[before:]                      # 进程级列表：测完还原


def test_real_src_discovers_the_adopted_domains():
    """空转自检 + 接线事实：真实 src 上至少发现本阶段已接入的三个域。"""
    names = set(_names(registry.discover("src", strict=True)))
    assert {"net", "vcs", "term"} <= names, names
