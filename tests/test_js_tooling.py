# -*- coding: utf-8 -*-
"""前端 JS 工具链的自检（a644）。

这套工具链是新增的：ESLint 静态检查 + node 单元测试 + 全局名清单生成。
本测保证「工具本身没坏」，而不是去测前端业务逻辑（那在 tests/js/*.test.mjs）。

钉住：
1. globals 收集器能覆盖 IIFE 内的缩进声明（曾因只认行首漏掉 hgModal 等，
   导致 800+ 条假 no-undef）
2. index.html 与实际 js 文件一致（无孤儿脚本、无引用不存在的文件）
3. eslint 配置能真的拦住未定义引用（用临时注入验证门禁）
"""
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, '.')

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE_MODULES = os.path.join(ROOT, "tools", "js-tooling", "node_modules")
HAS_NODE = bool(shutil.which("node"))
# ESLint 要 node_modules（由用户 npm install，AI 不装）；下面的 node 单元测试只依赖
# Node 内置模块——原先整条用例也被 node_modules 挡着，没装 eslint 的机器上这些
# 行为测试一个都不跑（2026-11-30 自审 G-16）
HAS_NODE_TOOLING = os.path.isdir(NODE_MODULES) and HAS_NODE


def test_globals_collector_handles_indented_declarations():
    """IIFE 里的缩进声明也要收——否则跨文件调用全被误报未定义。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "jc", os.path.join(ROOT, "tools", "js_collect_globals.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    names = mod.scan(os.path.join(ROOT, "web", "js", "harness", "modal.js"))
    assert "hgModal" in names, "IIFE 内缩进两格的 hgModal 未被收集"
    # async 前缀也要认
    harness_sessions = mod.scan(
        os.path.join(ROOT, "web", "js", "harness", "sessions.js"))
    assert "refreshSessions" in harness_sessions
    assert "switchTo" in harness_sessions


def test_globals_file_covers_known_cross_file_calls():
    """生成好的 app-globals.json 必须包含真实存在的跨文件函数名。"""
    p = os.path.join(ROOT, "tests", "js", "app-globals.json")
    assert os.path.isfile(p), "先跑 python tools/js_collect_globals.py"
    with open(p, encoding="utf-8") as f:
        names = set(json.load(f))
    for must in ("closeEditorTab", "openFileSmart", "apiPost",
                 "hgModal", "refreshSessions"):
        assert must in names, "%s 不在全局清单里（no-undef 会误报）" % must


def test_no_orphan_scripts():
    """index.html 引用的脚本必须都存在，磁盘上的 js 也必须都被引用。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "jm", os.path.join(ROOT, "tools", "js_script_manifest.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    loaded = os.path.join(ROOT, "tests", "js", "loaded.txt")
    orphans = os.path.join(ROOT, "tests", "js", "orphans.txt")
    assert mod.main() == 0
    with open(loaded, encoding="utf-8") as f:
        names = [x for x in f.read().split("\n") if x]
    assert names, "index.html 没引用任何脚本？"
    for n in names:
        assert os.path.isfile(os.path.join(ROOT, "web", n)), \
            "index.html 引用了不存在的 %s" % n
    with open(orphans, encoding="utf-8") as f:
        assert [x for x in f.read().split("\n") if x] == [], \
            "磁盘上有 js 没被 index.html 引用（确认是否死文件）"


@pytest.mark.skipif(not HAS_NODE_TOOLING,
                    reason="未跑 npm install（node_modules 不存在）")
def test_eslint_gate_blocks_undefined_reference():
    """门禁必须真的能拦住新增的未定义引用（不是空跑）。"""
    target = os.path.join(ROOT, "web", "js", "util.js")
    backup = target + ".gatetest"
    shutil.copy2(target, backup)
    try:
        with open(target, "a", encoding="utf-8") as f:
            f.write("\nfunction _gateProbe(){ return _definitelyNotDefined(1); }\n")
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "tools", "eslint_gate.py")],
            cwd=ROOT, capture_output=True, text=True)
        assert proc.returncode == 1, "门禁没拦住新增的 no-undef"
        assert "_definitelyNotDefined" in proc.stdout
    finally:
        shutil.move(backup, target)


@pytest.mark.skipif(not HAS_NODE_TOOLING,
                    reason="未跑 npm install（node_modules 不存在）")
def test_eslint_clean_against_baseline():
    """当前代码相对基线无新增 error。"""
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "eslint_gate.py")],
        cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# node 单元测试文件清单（一个文件一次跑；tests/js/ 磁盘清单必须与它一致——
# 新增文件忘了登记会永久不跑，见 test_node_test_files_match_disk）
NODE_TEST_FILES = [
        "tests/js/log-viewer-scroll.test.mjs",
        # 2026-11-26 Step 2：docview 的纯函数层
        "tests/js/docview-anchor.test.mjs",
        "tests/js/docview-docx-parse.test.mjs",
        "tests/js/docview-linkify.test.mjs",
        # Step 4（设计 6.7）：网页转 PDF——壳的隐藏窗口代码段、前端中继、
        # 页面对象。只依赖 Node 内置模块
        "tests/js/html2pdf-shell.test.mjs",
        # 2026-11-30 自审：外部依赖页的勾选规则、红条文案
        "tests/js/res-pick-rules.test.mjs",
        # 2026-11-30 工具内 AI 实测：文档面板请求的分发（只有带壳的主界面
        # 处理）、缓存命中的打开不回传、无窗控桥的页面不发旧窗控路由
        "tests/js/doc-dispatch.test.mjs",
        # 2026-11-30 评审：安装任务的跟随轮询器、两个自动安装串行（一直没登记进
        # 这份清单——2026-12-01 补上）
        "tests/js/res-follow.test.mjs",
        # 2026-12-01：壳的在线升级代码段——识别升级请求、「先收尾再拉起安装器」
        # 的顺序、失败不退出
        "tests/js/shell-update.test.mjs",
        # 2026-12-01 用户令：内嵌终端那种打开方式退役，顶栏 Claude 固定开 harness；
        # 「最近」里的遗留 claude 条目丢掉
        "tests/js/claude-entry.test.mjs",
        # 2026-12-01：MCP 子页从终端助手的 Claude 页签迁到 harness 输入卡的弹层
        "tests/js/mcp-pop.test.mjs",
        # 2026-12-01 用户需求：AI 浏览器前台态自动缩放（占位框比 1280 窄时）
        "tests/js/ai-browser-scale.test.mjs",
]


def test_node_test_files_match_disk():
    """磁盘上 tests/js/*.test.mjs 必须全部登记进 NODE_TEST_FILES（审计 P2）。"""
    import glob
    disk = sorted(os.path.basename(p) for p in
                  glob.glob(os.path.join(ROOT, "tests", "js", "*.test.mjs")))
    listed = sorted(os.path.basename(f) for f in NODE_TEST_FILES)
    assert listed == disk, "磁盘清单与登记名单不一致：多出 %r，缺少 %r" % (
        set(disk) - set(listed), set(listed) - set(disk))


@pytest.mark.skipif(not HAS_NODE, reason="本机没有 node")
def test_node_unit_tests_pass():
    """node 单元测试（纯函数）必须全绿。只依赖 Node 内置模块，不需要 node_modules。"""
    files = NODE_TEST_FILES
    # 一个文件一次：Node 24 的 TAP 输出是扁平的（每条用例一行，不带文件名），
    # 几个文件一起跑分不清哪个文件跑了、哪个没跑
    for f in files:
        proc = subprocess.run(
            ["node", "--test", "--test-reporter=tap", f],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=300)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, f + "\n" + out[-3000:]
        # 只看退出码不够：Node 24 的 --test 不把超时的用例计入 fail，汇总里会是
        # fail 0。每个文件都得真的跑出「全部通过」，没有失败、取消或跳过
        def count(key, lines=out.splitlines()):
            return next((int(l.split(key)[1]) for l in lines
                         if l.startswith("# %s " % key)), -1)
        assert count("tests") >= 1 and count("pass") == count("tests"), f
        for key in ("fail", "cancelled", "skipped", "todo"):
            assert count(key) == 0, "%s：Node 测试汇总里 %s 不是 0" % (f, key)
