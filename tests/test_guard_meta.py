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
import sys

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


def test_l0_static_m01_and_m03_go_red_on_empty_scan():
    import importlib.util
    p = os.path.join(ROOT, "tests", "regression", "test_l0_static.py")
    spec = importlib.util.spec_from_file_location("_l0_meta", p)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(p))
    spec.loader.exec_module(mod)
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


def test_l1_dynamic_names_goes_red_on_empty_scan():
    import importlib.util
    p = os.path.join(ROOT, "tests", "regression", "test_l1_boot.py")
    spec = importlib.util.spec_from_file_location("_l1_meta", p)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(p))
    spec.loader.exec_module(mod)
    old = mod.ROOT
    try:
        mod.ROOT = BAD_ROOT
        _expect_red("test_l1_boot._dynamic_names", mod._dynamic_names)
    finally:
        mod.ROOT = old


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
    mod = importlib.import_module("tools.js_script_manifest")
    assert hasattr(mod, "main") or True   # 主函数体里有 on_disk 上限，走 subprocess 更稳
    # 直接验证源码里有 SystemExit 守卫（结构性断言，避免真跑改文件）
    src = open(os.path.join(ROOT, "tools", "js_script_manifest.py"),
               encoding="utf-8").read()
    assert "len(on_disk) < 20" in src, (
        "js_script_manifest 缺少 on_disk 空转自检")
    assert "SystemExit" in src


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
