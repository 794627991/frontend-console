# -*- coding: utf-8 -*-
"""壳桥守卫：window.fcShell 的两侧必须对齐，调用点必须调到真实的成员。

window.fcShell 由 electron/preload.js 的 contextBridge.exposeInMainWorld 注入；
业务代码只能经 web/js/core/shell.js 转调（analyze-modules.mjs 的 fcShellRefs 钉着
没有别处裸摸它，tests/test_module_exports.py 消费）。两侧没有编译器帮忙对齐，所以：

  · 方法清单一致：preload 加了方法而壳桥没加，调用方 `shell.has('newThing')` 永远
    false、功能静默缺席；壳桥多出的成员转调一个不存在的方法，同样是无声空转
  · 同步 / 异步形态一致：preload 里走 ipcRenderer.invoke 的，壳桥必须用 invoke
    （无壳时返回已解决的 Promise，调用方的 .then / await 不必判空）；其余用 call
  · 壳桥成员转调的名字就是自己（抄错名字 = 转调到别的方法上）
  · **调用点**（2026-12-03 对抗审计 D）：业务代码里 `shell.X` 的 X 必须是壳桥成员，
    `shell.has('X')` 的 X 必须是 preload 的方法，桥对象一层别名
    （`const sh = shell.raw`）上的成员名同样要存在，web/screenshot.html 内联脚本里的
    `fcShell.X` 也是。原来只对照两侧的定义——`shell.pwSiteListX()` 照样全绿：
    `shell.xxx` 的安全空转把拼错的名字吞得一点声音都没有

数据来自 tools/js-tooling/shell-bridge.mjs（AST 级，两侧与调用点都从源码读）。壳桥
自身的运行期行为（无壳 / 有壳 / 版本不匹配 / 不吞错）在 tests/js/shell-bridge.test.mjs
里真跑源码验证。

变异自检一律在**沙箱副本**上做（web/js + web/screenshot.html + electron/preload.js
拷进工程内 .temp，经 FC_FE_ROOT 指给工具）——不就地改真实源码：并行会话与构建随时
可能在读它。pytest 身份下 tmp_path 落在工程内，不碰 C 盘。
"""
import json
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "js-tooling", "shell-bridge.mjs")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="本机没有 node")


def _bridge(root=None):
    """跑一次壳桥对照；root 给了就对那个工程根（沙箱）跑。"""
    env = dict(os.environ)
    env.pop("FC_FE_ROOT", None)
    if root is not None:
        env["FC_FE_ROOT"] = str(root)
    r = subprocess.run([NODE, TOOL, "--json"], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=env)
    assert r.returncode in (0, 1), "壳桥对照工具没跑起来：\n" + (r.stderr or "")[-2000:]
    return json.loads(r.stdout)


@pytest.fixture
def sandbox(tmp_path):
    """web/js、web/screenshot.html、electron/preload.js 的副本。"""
    web = tmp_path / "web"
    shutil.copytree(os.path.join(ROOT, "web", "js"), web / "js")
    shutil.copy2(os.path.join(ROOT, "web", "screenshot.html"), web / "screenshot.html")
    (tmp_path / "electron").mkdir()
    shutil.copy2(os.path.join(ROOT, "electron", "preload.js"), tmp_path / "electron" / "preload.js")
    return tmp_path


def _append(root, rel, code):
    with open(root / rel, "a", encoding="utf-8") as f:
        f.write("\n" + code + "\n")


@needs_node
def test_both_sides_expose_the_same_methods():
    b = _bridge()
    diff = {k: b[k] for k in ("onlyPre", "onlyBridge", "kindMismatch", "targetMismatch")}
    assert b["ok"] is True, json.dumps(diff, ensure_ascii=False)
    # 空转自检：两侧都读出实质数量的方法才下结论（解析坏了会得到两个空集、恰好相等）
    assert len(b["preload"]) >= 30 and len(b["preload"]) == len(b["bridge"]), (
        len(b["preload"]), len(b["bridge"]))
    assert b["marks"] == ["isShell"], "preload 的 fcShell 上非函数成员只应是 isShell 标记位"
    assert sorted(b["base"]) == ["available", "has", "raw"], b["base"]
    assert b["rawDecl"] is True


@needs_node
def test_kind_follows_ipc_semantics():
    """preload 走 invoke（有返回值）的必须是壳桥的 invoke；订阅 / send / 同步取值是 call。"""
    b = _bridge()
    inv = sorted(n for n, k in b["preload"].items() if k == "invoke")
    assert len(inv) >= 10, "preload 里 ipcRenderer.invoke 太少——解析可能坏了"
    for must in ("saveAs", "getState", "htmlToPdfCall", "dlCancel", "pwFill", "aiBrowserAttach"):
        assert must in inv and b["bridge"][must]["kind"] == "invoke", "%s 应走 invoke" % must
    for must in ("winCtl", "onState", "onOpenFile", "onUpdateFailed", "pathForFile", "dlRefresh"):
        assert b["preload"][must] != "invoke" and b["bridge"][must]["kind"] == "call", must


@needs_node
def test_call_sites_use_real_members():
    """调用点：`shell.X` / `shell.has('X')` / 桥对象别名 / screenshot.html 里的 X 都是真的。

    空转自检要看数量，不能只看「没有违规」——扫描一个文件都没进，违规列表同样是空的：
    至少 8 个模块经壳桥调用、成员访问几十处；窗控 / html2pdf 这类经 `shell.raw` 别名
    调的成员必须出现在调用点里（它们没有壳桥的安全空转，拼错直接 TypeError）；
    31 个壳桥成员每一个都有调用点。"""
    b = _bridge()
    assert b["ok"] is True, json.dumps({k: b[k] for k in ("unknownUses", "unknownHas", "oddUses", "screenshotUnknown")})
    assert len(b["callSites"]) >= 8, b["callSites"]
    n_calls = sum(len(v) for v in b["calls"].values())
    assert n_calls >= 40, n_calls
    # 经桥对象别名调的（core/win-controls.js 的 fcShell = shell.raw || null 等）
    for name in ("winCtl", "getState", "onState", "htmlToPdfCall"):
        assert b["calls"].get(name), "壳桥成员 %s 应有调用点（经 shell.raw 别名）" % name
    # 截图覆盖窗是独立页面：握手的几个成员只在那里调
    assert set(b["screenshotCalls"]) >= {"snipHello", "snipReady", "snipFail", "snipHwnds", "onSnipArm"}, b["screenshotCalls"]
    assert b["unused"] == [], "壳桥里有成员没有任何调用点：%s" % b["unused"]
    assert b["dynamicHas"] == [] and b["oddUses"] == [], (b["dynamicHas"], b["oddUses"])


@needs_node
def test_parser_goes_red_on_a_dropped_member(sandbox):
    """变异自检：把沙箱里壳桥的一个成员注释掉，对照必须报出来（否则上面几条是空转）。"""
    p = sandbox / "web" / "js" / "core" / "shell.js"
    src = p.read_text(encoding="utf-8")
    assert "  dlRefresh: () => call('dlRefresh')," in src
    p.write_text(src.replace("  dlRefresh: () => call('dlRefresh'),", "  // dlRefresh 被改坏"), encoding="utf-8")
    b = _bridge(sandbox)
    assert b["ok"] is False and b["onlyPre"] == ["dlRefresh"], b
    # 原来调它的那处调用点现在落在壳桥没有的成员上
    assert [x[2] for x in b["unknownUses"]] == ["dlRefresh"], b["unknownUses"]


@needs_node
def test_call_site_checks_go_red(sandbox):
    """变异自检（2026-12-03 对抗审计 D 的原发现）：两侧完全对齐时，调用点拼错成员名
    原来照样全绿。每一条都必须报，对照组一条都不许报。"""
    assert _bridge(sandbox)["ok"] is True                   # 对照：副本本身是绿的
    _append(sandbox, "web/js/net/web-panel-ctl.js", "\n".join([
        "shell.pwSiteListX('https://example.com');",                        # 壳桥没有的成员
        "if (shell.has('pwSiteListY')) console.log(1);",                   # has 的名字 preload 里没有
        "const { has: __destructuredHas } = shell;",                       # 约定只写 shell.xxx
        "const __bridge = shell.raw || null;",
        "if (__bridge) __bridge.winCtlXX('min');",                         # 桥对象别名上调了不存在的方法
        "function __shadow(shell) { shell.localThing(); }",                # 对照：形参遮蔽，不是壳桥
    ]))
    _append(sandbox, "web/screenshot.html", "<script>window.fcShell && fcShell.snipReadyX();</script>")
    b = _bridge(sandbox)
    got = {(x[0], x[2]) for x in b["unknownUses"]}
    assert ("js/net/web-panel-ctl.js", "pwSiteListX") in got, b["unknownUses"]
    assert ("js/net/web-panel-ctl.js", "winCtlXX") in got, "桥对象别名上的拼错成员没报：%r" % b["unknownUses"]
    assert not any(x[2] == "localThing" for x in b["unknownUses"]), b["unknownUses"]
    assert [x[2] for x in b["unknownHas"]] == ["pwSiteListY"], b["unknownHas"]
    assert len(b["oddUses"]) == 1 and b["oddUses"][0][0] == "js/net/web-panel-ctl.js", b["oddUses"]
    assert [x[1] for x in b["screenshotUnknown"]] == ["snipReadyX"], b["screenshotUnknown"]
    assert b["ok"] is False
