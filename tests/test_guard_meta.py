# -*- coding: utf-8 -*-
"""元测试：证明「空转自检」自己不是样子工程。

2026-12-02 用户令：阶段 0 是基石，必须真能拦住问题，不许是样子工程。
对抗审计已证明我先前写的守卫有多个空壳。这个文件的做法是——

**对每一处空转自检，真的把它的扫描根指向一个不存在的目录，断言它变红。**

为什么要独立成文件、而不是写在各自的守卫里：空转自检的价值就是「扫不到
文件时不许绿」。如果它自己不测「扫空会不会红」，它本身又是一层样子工程。
这里用 monkeypatch 改各模块的 ROOT / 扫描根，观察守卫函数的返回值/异常。

注意：本文件只调**纯函数**（不跑 pytest 收集的 test_*），避开 fixture 与
副作用；对脚本型守卫（tools/*.py）用子进程或直接调其内部函数。
"""
import importlib
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tools") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tools"))

BAD_ROOT = os.path.join(ROOT, ".temp", "__nonexistent_for_meta__")


def _red(fn):
    """fn() 必须抛 AssertionError（或返回 False/非 OK）——表示「扫空确实变红」。"""
    try:
        fn()
    except AssertionError:
        return True
    except SystemExit:
        return True
    except RuntimeError:
        return True
    return False


def _expect_red(name, fn):
    assert _red(fn), (
        "%s 的空转自检失效：扫描根指向不存在目录却仍然通过——"
        "这正是「样子工程」的定义" % name)


def test_no_undefined_names_scan_is_empty_goes_red():
    mod = importlib.import_module("tests.test_no_undefined_names")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_no_undefined_names", mod.test_scan_is_not_empty)
    finally:
        mod.ROOT = old


def test_module_exports_scan_is_empty_goes_red():
    mod = importlib.import_module("tests.test_module_exports")
    old = mod.WEB
    try:
        mod.WEB = BAD_ROOT
        _expect_red("test_module_exports", mod.test_scan_is_not_empty)
    finally:
        mod.WEB = old


def test_p4_cleanup_scan_is_empty_goes_red():
    mod = importlib.import_module("tests.test_p4_cleanup")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_p4_cleanup", mod.test_scan_is_not_empty)
    finally:
        mod.ROOT = old


def test_ai_browser_walk_scan_is_empty_goes_red():
    mod = importlib.import_module("tests.test_ai_browser")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_ai_browser", mod.test_src_walk_scan_is_not_empty)
    finally:
        mod.ROOT = old


def test_serial_log_scan_is_empty_goes_red():
    mod = importlib.import_module("tests.test_serial_log_no_auto_delete")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_serial_log_no_auto_delete", mod.test_scan_is_not_empty)
    finally:
        mod.ROOT = old


def test_module_graph_scan_is_empty_goes_red():
    mod = importlib.import_module("tests.test_module_graph")
    old = mod.SRC
    try:
        mod.SRC = BAD_ROOT
        _expect_red("test_module_graph", mod.test_scan_is_not_empty)
    finally:
        mod.SRC = old


def test_ui_no_emoji_backend_scan_is_empty_goes_red():
    mod = importlib.import_module("tests.test_ui_no_emoji")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_ui_no_emoji.backend",
                    mod.test_no_banned_emoji_in_backend_ui_messages)
    finally:
        mod.ROOT = old


def test_function_length_scan_is_empty_goes_red():
    """函数长度守卫的空转对照是单独一步（_scan_all）：单独验它，免得被「基线比扫描
    结果多」那条红盖过去、看不出空转自检有没有在工作。"""
    mod = importlib.import_module("tests.test_function_length")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_function_length._scan_all", mod._scan_all)
    finally:
        mod.ROOT = old


def test_lifecycle_guards_scan_is_empty_goes_red():
    """生命周期四条守卫共用一步空转对照（_scan_all，每个扫描器单独验文件数）：单独验它。"""
    mod = importlib.import_module("tests.test_lifecycle_guards")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_lifecycle_guards._scan_all", mod._scan_all)
    finally:
        mod.ROOT = old


def test_state_guards_scan_is_empty_goes_red():
    """状态层三条守卫共用一步空转对照（_scan_all，每个扫描器单独验文件数）：单独验它。"""
    mod = importlib.import_module("tests.test_state_guards")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_state_guards._scan_all", mod._scan_all)
    finally:
        mod.ROOT = old


def _load_l0():
    import importlib.util
    p = os.path.join(ROOT, "tests", "regression", "test_l0_static.py")
    spec = importlib.util.spec_from_file_location("_l0_meta", p)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(p))
    spec.loader.exec_module(mod)
    return mod


def test_l0_static_m01_and_m03_go_red_on_empty_scan():
    """L0 的两条纯正则门禁：扫描根指空必须 FAIL。"""
    mod = _load_l0()
    old = mod.JS_DIR
    try:
        mod.JS_DIR = BAD_ROOT
        for fn_name in ("m01_mount_matrix", "m03_accessor_matrix"):
            r = getattr(mod, fn_name)()
            assert r["status"] == "FAIL", (
                "%s 在空目录下仍为 %r（应为 FAIL）——空转自检失效"
                % (fn_name, r["status"]))
    finally:
        mod.JS_DIR = old


def test_l0_static_graph_backed_gates_go_red_on_empty_graph():
    """L0 里靠分析器下结论的六条（M05 / M07 / M10 / M11 / M12 + M09 经 check_graph）：
    图是空的时候必须 FAIL 或 SKIP，不许 PASS。

    全盘模块化阶段 3 之后这些门禁的数据源是模块图——web/js 搬走时分析器照样
    返回一份「零问题」的空图，不设防就是假绿。"""
    mod = _load_l0()
    real = mod._graph
    for empty in ({"files": 0, "problems": {}, "domainCycles": [], "fileCycles": []},
                  None):                                   # None = 本机没有 node
        mod._graph = lambda e=empty: e
        try:
            for fn_name in ("m05_strict_no_implicit", "m07_module_list_sync",
                            "m10_cycles_baseline", "m11_core_pure_and_shell_bridge",
                            "m12_tab_kind_extension_pairing"):
                r = getattr(mod, fn_name)()
                assert r["status"] in ("FAIL", "SKIP"), (
                    "%s 对空图 %r 仍为 %r" % (fn_name, empty, r["status"]))
        finally:
            mod._graph = real


def test_regress_names_parser_goes_red_when_entry_missing():
    """回归名单（web/js/regress.js 的 LIVE 数组）是 L1/L2/L3 与冷启动探针的共同
    前提：文件读不到必须抛，不许静默返回空名单（空名单 = 「全部可达」的假绿）。"""
    import importlib.util
    p = os.path.join(ROOT, "tests", "regression", "boot_probe.py")
    spec = importlib.util.spec_from_file_location("_bp_meta", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    old = mod.REGRESS_JS
    try:
        mod.REGRESS_JS = os.path.join(BAD_ROOT, "regress.js")
        _expect_red("boot_probe.regress_names", mod.regress_names)
    finally:
        mod.REGRESS_JS = old
    # 名单太短同样算坏（正常 20+ 个；LIVE 块被截断时只剩几个）
    d = tempfile.mkdtemp(prefix="regress-meta-")
    try:
        with open(os.path.join(d, "regress.js"), "w", encoding="utf-8") as f:
            f.write("const LIVE = [\n  'a',\n  'b',\n];\nconst WRITABLE = {\n};\n")
        mod.REGRESS_JS = os.path.join(d, "regress.js")
        _expect_red("boot_probe.regress_names(太短)", mod.regress_names)
    finally:
        mod.REGRESS_JS = old
        shutil.rmtree(d, ignore_errors=True)


def test_check_graph_empty_scan_goes_red():
    mod = importlib.import_module("tools.check_graph")
    old = mod._build_graph
    try:
        mod._build_graph = lambda: {}
        r = mod.run()
        assert r["ok"] is False, "check_graph 空图仍然 ok=True"
        assert any(f.get("kind") == "empty-scan" for f in r["fail"]), r["fail"]
    finally:
        mod._build_graph = old


def test_architecture_check_empty_scan_goes_red():
    mod = importlib.import_module("tools.architecture_check")
    old_walk = mod.os.walk
    old_argv = list(sys.argv)
    try:
        mod.os.walk = lambda *a, **k: iter(())
        sys.argv = ["architecture_check"]
        rc = mod.main()
        assert rc == 1, "architecture_check 空扫描退出码 %r（应为 1）" % rc
    finally:
        mod.os.walk = old_walk
        sys.argv = old_argv


def test_eslint_gate_empty_scan_goes_red():
    mod = importlib.import_module("tools.eslint_gate")
    old = mod.subprocess.run

    class _R:
        stdout = b"[]"

    try:
        mod.subprocess.run = lambda *a, **k: _R()
        _expect_red("eslint_gate", mod._run_lint)
    finally:
        mod.subprocess.run = old


def test_js_script_manifest_empty_scan_goes_red():
    """清单工具的扫空自检：读不到 index.html / web/js 下文件太少时 collect() 必须
    抛 SystemExit，不许产出空清单后正常返回。

    2026-12-03 对抗审计 D（B22）：原来这里是 `assert hasattr(mod, "main") or True`
    外加两条源码字符串存在性——把工具改成「扫空也照常返回」全绿。"""
    mod = importlib.import_module("tools.js_script_manifest")
    old_web, old_out = mod.WEB, mod.OUT
    try:
        mod.WEB = os.path.join(BAD_ROOT, "web")              # 根本不存在
        mod.OUT = os.path.join(BAD_ROOT, "tests", "js")
        _expect_red("js_script_manifest.collect（读不到 index.html）", mod.collect)
        # 目录在、index.html 在，但 web/js 下只有两个文件（搬家搬了一半）
        d = tempfile.mkdtemp(prefix="manifest-meta-")
        try:
            os.makedirs(os.path.join(d, "web", "js"))
            with open(os.path.join(d, "web", "index.html"), "w", encoding="utf-8") as f:
                f.write('<script type="module" src="web/js/main.js"></script>')
            for n in ("main.js", "a.js"):
                with open(os.path.join(d, "web", "js", n), "w", encoding="utf-8") as f:
                    f.write("export const x = 1;\n")
            mod.WEB = os.path.join(d, "web")
            _expect_red("js_script_manifest.collect（只扫到 2 个 .js）", mod.collect)
        finally:
            shutil.rmtree(d, ignore_errors=True)
    finally:
        mod.WEB, mod.OUT = old_web, old_out
    # 对照：真实工程上 collect() 正常返回三份非空清单（上面变红确实是因为扫空）
    data = mod.collect()
    assert len(data["modules"]) >= 80 and data["loaded"] == ["js/workerbase.js", "js/main.js"], data["loaded"]


def test_core_plugin_discover_empty_goes_red():
    """积木发现机制空转（一个 plugin 模块都没找到）必须红。

    等价物是 has_plugin_module 恒 False——打包形态下文件名判错就是这个表现
    （第一版 isfile("plugin.py") 对 plugin.<ABI标签>.pyd 恰好返回 False）。
    """
    mod = importlib.import_module("tests.test_core_plugin")
    reg = importlib.import_module("src.core.registry")
    old = reg.has_plugin_module
    n_err = len(reg.LOAD_ERRORS)          # 这条会真的触发一次「未发现任何插件」的报错
    try:
        reg.has_plugin_module = lambda d: False
        _expect_red("test_core_plugin.test_real_src_discovers_the_adopted_domains",
                    mod.test_real_src_discovers_the_adopted_domains)
    finally:
        reg.has_plugin_module = old
        del reg.LOAD_ERRORS[n_err:]       # 进程级列表：测完还原，别留给别的断言


def test_import_targets_scan_empty_goes_red():
    mod = importlib.import_module("tests.test_import_targets_exist")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_import_targets_exist", mod.test_scan_is_not_empty)
    finally:
        mod.ROOT = old


def test_no_deep_import_scan_empty_goes_red():
    mod = importlib.import_module("tests.test_no_deep_import")
    old = mod.SRC
    try:
        mod.SRC = BAD_ROOT
        _expect_red("test_no_deep_import", mod.test_scan_is_not_empty)
    finally:
        mod.SRC = old


def test_server_is_pure_assembly_scan_empty_goes_red():
    """组装根守卫（积木 2.0 的 B3）的扫空自检：组装根读不到任何一个都必须抛，不许产出
    「零例外」的假绿——那等于组装根重新开始直接 import 业务域也没人报。"""
    mod = importlib.import_module("tests.test_server_is_pure_assembly")
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_server_is_pure_assembly", mod.test_scan_is_not_empty)
    finally:
        mod.ROOT = old
    # 清单被清空同样是空转：三个组装根的名字必须写死在清单里
    old_roots = mod.ASSEMBLY_ROOTS
    try:
        mod.ASSEMBLY_ROOTS = ()
        _expect_red("test_server_is_pure_assembly（清单被清空）", mod.test_scan_is_not_empty)
    finally:
        mod.ASSEMBLY_ROOTS = old_roots
    # 对照：真实工程上三个组装根都被扫到（上面变红确实是因为读不到）
    assert sorted(mod.scan(mod.ROOT)["files"]) == sorted(mod.ASSEMBLY_ROOTS)
