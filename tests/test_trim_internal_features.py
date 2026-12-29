# -*- coding: utf-8 -*-
"""内网功能可裁剪：把 lanzi（Lanzi 专栏 + HikLink 机器人）前后端目录摘掉之后，其余照常；
以及发行版开关（打包.bat 选 3 = 对外发布版本）。

2026-12-05 用户定性：「纯内网的比如 lanzi 和海康机器人相关的，对外发必须去掉，也是
我们模块化的一个收益点」；裁剪方式用户选的是**发行版开关**，触发方式用户令「打包脚本
加 3，对外发布版本」。同日第二轮用户令：「对外发布的，所有内网的必须一个不留，然后
还要保证其他功能正常，否则我模块化不白做了」——残留登记不算做完。后端「移走一个域、
其余照常起」已由 tests/test_role_degrade.py 守着；这个文件钉的是：

1. 前端入口静态 import 了 Lanzi 面板——目录一删，整张模块图不求值、页面不可操作。
   现在 web/js/main.js 把它列进 OPTIONAL_MODULES 动态加载（目录在就加载、不在就跳过）。
2. 底座 / harness / net 里原先写死的内网东西，都改成「域自己登记、底座只认登记」：
   机器人自恢复（启动后置钩子 registry.register_boot_hook）、worker 关闭收尾（能力表）、
   凭据文件名（各域 data_files.json 清单）、数据目录迁移的补绑（app_state 的登记）、
   内网网关缺省值（lanzi/gateway.py，查不到用 Claude 官方端点）。
3. PyInstaller 清单点名了 lanzi 域里的非 .py 文件——源文件不在时整条打包链失败。
   现在「源文件在才带」。
4. 发行版开关（裁哪些、对外版守卫查什么，唯一声明在 tools/editions.py）：
   「一处声明」处处一致（前端可选模块 / 注册表的可裁剪域 / 打包裁剪路径 / Cython 进包
   的源集合）、帮助手册按声明剔除、打包脚本第 3 项的结构、对外版壳配置、build.py 的
   接线，以及**源码树预演**：按打包规则推算对外版包里会有哪些工程文件，里面**不许有
   任何内网标识**（零容忍，没有登记放行；真包的同一道守卫在 build.py 的
   _check_internal_markers，打包时跑）。
5. 小写的代号 lanzi 是发行版开关自身的接线（能力表的键 / 可选模块 id / 接口前缀），
   留在包里；但它只许出现在接线处——注释、文档串、别的字符串里出现都算底座又认识了
   内网域（test_codename_only_in_wiring）。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_JS = os.path.join(ROOT, "web", "js")
ENTRY = os.path.join(WEB_JS, "main.js")

# 静态 import / 再导出的说明符。动态 import( … ) 的括号紧跟在 import 后，不匹配这条
_STATIC_IMPORT = re.compile(
    r"""^[ \t]*(?:import|export)\s+(?:[\w*{}\s,]*?\bfrom\s+)?['"]([^'"\n]+)['"]""", re.M)
_DYNAMIC_IMPORT = re.compile(r"""import\s*\(\s*['"]([^'"\n]+)['"]\s*\)""")


def _read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def optional_dirs(entry_src):
    """入口 OPTIONAL_MODULES 里列的目录（取自动态 import 的字面量 `./<目录>/…`）。

    清单空了、或某条的 import 不是 `./<目录>/` 形态，都报——前者守卫恒绿（没有可选
    目录就没有「够得到」这回事），后者说明加载写法变了、下面的静态闭包检查对不上。"""
    i = entry_src.find("const OPTIONAL_MODULES = [")
    assert i >= 0, "web/js/main.js 里找不到 OPTIONAL_MODULES 清单——可选功能模块的加载机制被改坏了"
    body = entry_src[i:entry_src.index("];", i)]
    dirs = set()
    for spec in _DYNAMIC_IMPORT.findall(body):
        m = re.match(r"^\./([^/.]+)/", spec)
        assert m, "OPTIONAL_MODULES 里的加载必须写成 import('./<目录>/…') 的字面量，收到 %r" % spec
        dirs.add(m.group(1))
    assert dirs, "OPTIONAL_MODULES 是空的——纯内网功能（lanzi）必须列在里面，否则它又会被静态 import 回来"
    return dirs


def static_closure(entry):
    """从 entry 出发、只走静态 import 能到的全部文件（绝对路径，正斜杠）。"""
    seen, stack = set(), [entry]
    while stack:
        path = stack.pop()
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        for spec in _STATIC_IMPORT.findall(_read(path)):
            if spec.startswith("."):
                stack.append(os.path.normpath(os.path.join(os.path.dirname(path), spec)))
    return seen


def _module_count(stdout):
    """模块图分析器输出首行的「模块 N 个」。"""
    m = re.search(r"模块 (\d+) 个", stdout)
    assert m, "分析器输出里没有模块计数——输出格式变了，沙箱对照的断言要跟着改：\n" + stdout
    return int(m.group(1))


def _first_dir(spec):
    """相对说明符 `./lanzi/panel.js` / `../core/x.js` 的第一个目录名（去掉前导的 ./ 与 ../）。"""
    parts = [p for p in spec.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    return parts[0] if parts else ""


def static_imports_into(entry, dirs):
    """[(文件, 静态 import 的说明符)]：入口的静态闭包里伸进 dirs 目录的 import。只看说明符、
    不看目标在不在——目录已经被裁掉的情形正是要抓的。"""
    out = []
    for path in sorted(static_closure(entry)):
        for spec in _STATIC_IMPORT.findall(_read(path)):
            if spec.startswith(".") and _first_dir(spec) in dirs:
                out.append((path, spec))
    return out


# ---- 1. 前端入口 ----

def test_entry_static_imports_do_not_reach_optional_modules():
    """入口的静态导入闭包里，一个文件都不许在可选功能目录下——静态 import 一条，目录
    被裁掉时整页不可操作（2026-12-05 盘点：唯一一条就是 main.js → lanzi/panel.js）。"""
    dirs = optional_dirs(_read(ENTRY))
    assert "lanzi" in dirs, "lanzi（Lanzi 专栏与 HikLink 机器人，纯内网）不在可选功能清单里"
    bad = static_imports_into(ENTRY, dirs)
    assert not bad, ("这些静态 import 伸进了可选功能目录——对外发行版把目录裁掉后整页不可操作；"
                     "改成由 main.js 的 OPTIONAL_MODULES 动态加载：\n%s"
                     % "\n".join("  %s：import '%s'" % (os.path.relpath(p, ROOT), s) for p, s in bad))


def test_closure_check_catches_a_static_import_in_a_sandbox(tmp_path):
    """对照：在沙箱里造一条静态 import，检查必须报；动态加载不报；清单空了要报。
    另验闭包是真的沿着 import 走（隔了两层的也抓得到）。"""
    def put(rel, text):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
    entry = str(tmp_path / "main.js")
    manifest = "const OPTIONAL_MODULES = [\n  { id: 'lanzi', load: () => import('./lanzi/panel.js') },\n];\n"
    # 清单里动态加载 lanzi，静态闭包只到 core：不该报
    put("main.js", manifest + "import './core/a.js';\n")
    put("core/a.js", "import './b.js';\n")
    put("core/b.js", "")
    assert optional_dirs(_read(entry)) == {"lanzi"}
    assert static_imports_into(entry, {"lanzi"}) == []
    reached = {os.path.basename(p) for p in static_closure(entry)}
    assert reached == {"main.js", "a.js", "b.js"}, reached       # 闭包真的沿着 import 走到了第二层
    # 隔了两层的静态 import：抓得到（目标文件不在也抓得到——目录被裁掉正是这种情形）
    put("core/b.js", "import { q } from '../lanzi/panel.js';\n")
    hit = static_imports_into(entry, {"lanzi"})
    assert [(os.path.basename(p), s) for p, s in hit] == [("b.js", "../lanzi/panel.js")]
    # 入口自己静态 import：抓得到
    put("core/b.js", "")
    put("main.js", "import './lanzi/panel.js';\nimport './core/a.js';\n")
    assert [s for _p, s in static_imports_into(entry, {"lanzi"})] == ["./lanzi/panel.js"]
    # 清单空了 / 找不到清单 / 写法不是 ./<目录>/…：都要报
    with pytest.raises(AssertionError, match="OPTIONAL_MODULES 是空的"):
        optional_dirs("const OPTIONAL_MODULES = [\n];\n")
    with pytest.raises(AssertionError, match="找不到 OPTIONAL_MODULES"):
        optional_dirs("const OTHER = 1;\n")
    with pytest.raises(AssertionError, match="字面量"):
        optional_dirs("const OPTIONAL_MODULES = [\n  { id: 'x', load: () => import('/abs/x.js') },\n];\n")


def _web(*parts):
    return _read(os.path.join(ROOT, "web", *parts))


# 可选模块样式表（web/style/lanzi.css）里类的名字前缀；它不带前缀的只有状态修饰符与借用的
# 通用按钮类；带前缀的类里只有 px-rank-ago 是基础样式（代理面板的通用用量页也在用）
_LZ_CSS_PREFIXES = ("lz-", "px-quota", "px-q-", "px-rank", "px-load", "px-eye", "hg-login", "hg-loads")
_LZ_CSS_PLAIN = {"err", "idle", "off", "on", "wait", "lv-btn"}
_LZ_CSS_SHARED = {"px-rank-ago"}


def test_frontend_core_knows_no_optional_module():
    """前端：属于可选功能模块的界面东西由它自己在模块求值时登记，核心文件里没有它的
    痕迹——页签分组的标题 / 图标 / 组序 / 单例、整组关闭的类型清单、harness 侧栏的入口
    按钮与状态轮询、技能中文说明、常见问题条目、样式规则，都不在 core / harness / net /
    sys 的文件与基础样式表里；核心只提供登记接口。"""
    tabs, util = _web("js", "core", "tabs.js"), _web("js", "core", "util.js")
    editor, hmain = _web("js", "editor", "editor.js"), _web("js", "harness", "main.js")
    shell, chatctl = _web("js", "harness", "shell.js"), _web("js", "harness", "chatctl.js")
    settings = _web("js", "sys", "settings.js")
    for name, text in (("core/tabs.js", tabs), ("core/util.js", util), ("editor/editor.js", editor),
                       ("harness/main.js", hmain), ("harness/shell.js", shell),
                       ("harness/chatctl.js", chatctl), ("sys/settings.js", settings)):
        low = text.lower()
        assert "lanzi" not in low and "hiklink" not in low and "hikvision" not in low and "海康" not in text, (
            "%s 里又出现了内网功能的东西——可选模块的界面归它自己登记" % name)
        assert "data-hg-login" not in text, "%s 里还有侧栏入口按钮的标记（归可选模块的 bot-button.js）" % name
    assert "['hex', 'diff', 'bindiff', 'office', 'vcs', 'proxy', 'bitcalc']" in editor, (
        "编辑器族的通用关闭清单不该点名可选模块——那种模块自己 registerTabKind")
    assert "hgLoginRefresh" not in shell and "hgLoginRefresh" not in hmain, "侧栏按钮的状态轮询归可选模块自己"
    # 样式：可选模块的规则全在它自己的样式表里，类名都带下面这些前缀之一（基础样式表里
    # 不许出现）。清单从那份样式表里抽、不手抄：那边新出现一个不带前缀的类就报——样式表
    # 是整份被裁的，类名不带前缀就可能被核心借用，裁掉后核心的界面跟着坏
    lz_classes = set(re.findall(r"\.([A-Za-z_][\w-]*)", re.sub(r"/\*.*?\*/", "", _web("style", "lanzi.css"), flags=re.S)))
    plain = sorted(c for c in lz_classes if not c.startswith(_LZ_CSS_PREFIXES))
    assert set(plain) <= _LZ_CSS_PLAIN, (
        "web/style/lanzi.css 里新出现了不带模块前缀的类 %s——要么给它加前缀并登记进 _LZ_CSS_PREFIXES"
        "（同时把 _LZ_CSS_PLAIN 收紧）" % (sorted(set(plain) - _LZ_CSS_PLAIN),))
    assert len(lz_classes) - len(plain) >= 30, (
        "web/style/lanzi.css 里只认出 %d 个带前缀的类，抽取方式失效了" % (len(lz_classes) - len(plain)))
    pat = re.compile(r"\.((?:%s)[\w-]*)" % "|".join(re.escape(p) for p in _LZ_CSS_PREFIXES))
    for css in (_web("style", "base.css"), _web("style", "harness.css"), _web("style", "misc.css")):
        left = sorted(set(pat.findall(css)) - _LZ_CSS_SHARED)
        assert not left, "基础样式表里还有可选模块的样式类 %s（归 web/style/lanzi.css）" % left
    assert "lanzi.css" not in _web("index.html") and "lanz.png" not in _web("index.html")
    # 核心只提供登记接口 / 槽位
    for name, text, must in (
            ("core/tabs.js", tabs, ("export { registerTabKind, registerTabGroup,", "const _groupMeta = new Map();",
                                    "function registerTabGroup(kind, meta)", "registerSortBucket(kind + ':', m.order)",
                                    "_groupMeta.get(k) || {}).label", "_groupMeta.get(k) || {}).icon",
                                    "(_groupMeta.get(kind) || {}).single")),
            ("core/util.js", util, ("function registerSortBucket(prefix, bucket)", "const _sortBuckets = new Map();",
                                    "_sortBuckets.get(pid.slice(0, ci + 1))")),
            ("harness/shell.js", shell, ("export { _harnessClose, addSideExtras, mountSideExtras,",
                                         "function mountSideExtras(wrap)")),
            ("harness/main.js", hmain, ("mountSideExtras(wrap);",)),
            ("harness/page/frame.jsx", _web("js", "harness", "page", "frame.jsx"),
             ('<div className="hg-side-extras" data-hg-side-extras></div>',)),
            ("harness/chatctl.js", chatctl, ("function registerSkillZh(map)", "newChat, registerSkillZh };")),
            ("sys/settings.js", settings, ("export function addFaqItem(text)",)),
            ("sys/settings-panes.jsx", _web("js", "sys", "settings-panes.jsx"),
             ("(faq || []).map((t, i) => <span key={i}>{t}<br /></span>)",))):
        for m in must:
            assert m in text, "%s 缺：%r" % (name, m)
    assert ".hg-side-extras { display: contents; }" in _web("style", "harness.css")
    # 可选模块逐项登记（它自己的文件里）
    panel = _web("js", "lanzi", "panel.js")
    for m in ("registerTabGroup('lanzi',", "registerTabKind('lanzi',", "addFaqItem(", "registerSkillZh(",
              "import './style.js';", "import './bot-button.js';", "styleReady();"):
        assert m in panel, "web/js/lanzi/panel.js 缺：%r" % m
    bot = _web("js", "lanzi", "bot-button.js")
    assert "addSideExtras((" in bot and "/api/lanzi/bot_status" in bot and "setInterval(refresh, 30000)" in bot
    assert "[data-hg-side-extras]" in bot, "模块晚于 harness 面板加载时要自己往已有的槽位里补"
    assert "/web/style/lanzi.css" in _web("js", "lanzi", "style.js")


@pytest.mark.skipif(not shutil.which("node"), reason="本机没有 node")
def test_frontend_module_graph_boots_without_the_optional_dir(tmp_path):
    """「摘掉内网域后其余照常」的前端一半：把 web/js 拷进沙箱、删掉 lanzi 目录，跑真家伙的
    模块图分析器（node tools/js-tooling/run.mjs analyze）必须 PASS——模块图完整、导出都
    解析得到。自检（空结果必须证明会报）：沙箱里让一个核心文件静态 import 内网域，分析器
    必须报（目录一删那条 import 就断）。不碰真实工程。
    「删掉它」要真的删了东西：不带那几个目录的沙箱，模块数必须正好少掉被删目录下的
    .js 文件数（分析器的「模块 N 个」）。"""
    dirs = optional_dirs(_read(ENTRY))

    def sandbox(keep):
        dst = tmp_path / ("sb_" + ("with" if keep else "without"))
        shutil.copytree(os.path.join(ROOT, "web", "js"), dst / "web" / "js")
        for f in ("index.html", "screenshot.html"):
            shutil.copy2(os.path.join(ROOT, "web", f), dst / "web" / f)
        removed = 0
        if not keep:
            for d in sorted(dirs):
                removed += sum(1 for _r, _dd, fs in os.walk(dst / "web" / "js" / d)
                               for f in fs if f.endswith(".js"))
                shutil.rmtree(dst / "web" / "js" / d)
        return dst, removed

    def analyze(sb):
        env = dict(os.environ)
        env["FC_FE_ROOT"] = str(sb)
        env.pop("FC_EDITION", None)
        return subprocess.run(["node", "tools/js-tooling/run.mjs", "analyze"], cwd=ROOT, env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)

    sb, removed = sandbox(keep=False)
    assert removed >= 1, "沙箱里没删掉任何模块文件——「摘掉内网域」成了空操作"
    assert not (sb / "web" / "js" / "lanzi").exists() and (sb / "web" / "js" / "core" / "tabs.js").exists()
    r = analyze(sb)
    assert r.returncode == 0 and "结论: PASS" in r.stdout, "删掉 lanzi 目录后模块图分析没过：\n" + r.stdout + r.stderr
    n_without = _module_count(r.stdout)
    assert "lanzi" not in r.stdout.lower(), "分析结果里不该再出现被裁的域"
    # 自检：核心文件静态 import 被裁的域 → 分析器必须报
    victim = sb / "web" / "js" / "core" / "dialog.js"
    victim.write_text(victim.read_text(encoding="utf-8") + "\nimport { buildLanziTab } from '../lanzi/panel.js';\n",
                      encoding="utf-8")
    r = analyze(sb)
    assert r.returncode != 0 and "结论: FAIL" in r.stdout, "目录被裁 + 核心静态 import 它，分析器没报：\n" + r.stdout
    # 对照：带 lanzi 目录的副本（= 内部版 / 源码形态）同样 PASS，且模块数正好多出被删的那些
    full, _ = sandbox(keep=True)
    assert (full / "web" / "js" / "lanzi" / "panel.js").exists()
    r = analyze(full)
    assert r.returncode == 0 and "结论: PASS" in r.stdout, r.stdout + r.stderr
    n_with = _module_count(r.stdout)
    assert n_with - n_without == removed, (
        "不带内网域的沙箱模块数与带的之差不是被删的文件数：%d vs %d（删了 %d 个 .js）"
        % (n_without, n_with, removed))


# ---- 2. worker 的关闭收尾 ----

def _wire(monkeypatch, shutdown_calls):
    """把收尾链上会碰外部东西的两处换成替身：代理模块（真模块导入期有副作用）与会话表
    （pytest 进程里可能留着别的用例的会话对象，kill_proc 是真杀进程）。"""
    import threading

    fake_proxy = types.ModuleType("src.net.proxy")
    fake_proxy.proxy_shutdown = lambda *a, **k: shutdown_calls.append("proxy_shutdown")
    monkeypatch.setitem(sys.modules, "src.net.proxy", fake_proxy)
    fake_consts = types.ModuleType("src.harness.consts")
    fake_consts._sessions = {}
    fake_consts._sessions_lock = threading.Lock()
    monkeypatch.setitem(sys.modules, "src.harness.consts", fake_consts)


def test_worker_shutdown_finishes_without_the_bot_domain(capability_table, monkeypatch):
    """lanzi 不在：收尾链照样走完——代理回滚被调、最后 exit(0)。原先是收尾线程第一行的
    裸 import，域不在时当场抛，这两步都不执行。"""
    from src.core import capability
    import src.worker_app as wa

    calls = []
    _wire(monkeypatch, calls)
    capability.reset()                       # 一张空表 = lanzi 域被裁掉
    exits = []
    wa._shutdown_fin(exit=exits.append)
    assert exits == [0], "收尾没有走到 exit"
    assert calls == ["proxy_shutdown"], "代理地址回滚（可靠性关键）没有被调"


def test_worker_shutdown_stops_the_bot_when_the_domain_is_there(capability_table, monkeypatch):
    """对照：lanzi 在的时候机器人照常被停——查表不是把这一步删掉了。"""
    from src.core import capability
    import src.worker_app as wa

    calls, exits = [], []
    _wire(monkeypatch, calls)

    class _Bot:
        def __init__(self):
            self.stopped = 0

        def ensure_stopped(self):
            self.stopped += 1

    bot = _Bot()
    capability.reset()
    capability.provide("lanzi", "bot", bot, owner="lanzi")
    wa._shutdown_fin(exit=exits.append)
    assert (bot.stopped, exits, calls) == (1, [0], ["proxy_shutdown"])


# ---- 3. 打包清单 ----

def test_pack_spec_brings_the_bot_asset_only_when_the_file_is_there():
    """spec 点名 lanzi 域里的二进制资产：必须带「源文件在才带」的守卫——PyInstaller 遇到
    datas 里的缺失文件会直接报错、整条打包链失败（对外发布版本裁 lanzi 裁的是包，源码树
    里文件还在；这里防的是源码树里没有它们的时候 spec 还能用）。spec 是 Python 脚本，
    顺手验它还能编译。"""
    spec = _read(os.path.join(ROOT, "前端控制台.spec"))
    compile(spec, "前端控制台.spec", "exec")            # 只编译不执行（执行会跑 PyInstaller）
    for name in ("_hiklink_his.blob", "data_files.json"):
        key = "('src/lanzi/%s', 'src/lanzi')" % name
        assert spec.count(key) == 1, "spec 的 datas 里应当恰好一条 src/lanzi/%s" % name
        tail = spec[spec.index(key) + len(key):spec.index(key) + len(key) + 200]
        assert "if os.path.isfile(os.path.join(SPECPATH, 'src', 'lanzi', '%s'))" % name in tail, (
            "spec 里 lanzi 的 %s 没有带「源文件在才带」的守卫——裁掉 lanzi 后打包会失败" % name)
        assert "else []" in tail
    for name in ("_hiklink_his.blob", "data_files.json"):
        assert os.path.isfile(os.path.join(ROOT, "src", "lanzi", name)), name


# ---- 2b. 启动后置钩子：机器人自恢复不再写在组装根里 ----

def test_boot_hooks_run_each_in_its_own_thread_and_isolate_failures(capability_table, monkeypatch):
    """registry 的启动后置钩子：每个钩子一条守护线程（带自己的延迟，互不拖延）；单个钩子
    抛错只记日志，不影响其余；同名重复登记 = 覆盖；非可调用对象拒绝；同一个进程里
    start_boot_hooks 对每个钩子只起一次（重复调用不重起，重新登记过的除外）。"""
    import logging
    import threading
    import time
    from src.core import registry

    # 只清本用例自己登记的：别的模块导入时登记的钩子（lanzi 的自恢复）原样还回去，
    # 不让这个用例的清理泄漏给后面的用例
    saved = registry.boot_hooks()
    registry.clear_boot_hooks()
    try:
        ran, names = [], []

        def _ok(tag, sleep):
            if sleep:
                time.sleep(sleep)
            ran.append((tag, threading.current_thread().name))

        def _boom():
            raise RuntimeError("钩子坏了")

        registry.register_boot_hook("b-slow", lambda: _ok("slow", 0.4), delay=0.4)
        registry.register_boot_hook("a-boom", _boom)
        registry.register_boot_hook("c-fast", lambda: _ok("fast", 0), delay=-3)   # 负延迟按 0
        assert [h[0] for h in registry.boot_hooks()] == ["b-slow", "a-boom", "c-fast"]
        assert registry.boot_hooks()[2][2] == 0
        with pytest.raises(TypeError):
            registry.register_boot_hook("x", "不是函数")
        logging.disable(logging.WARNING)                  # 钩子失败的告警不刷测试输出
        try:
            started = registry.start_boot_hooks()
        finally:
            logging.disable(logging.NOTSET)
        assert started == ["b-slow", "a-boom", "c-fast"]
        # 没睡的那个先跑完，没被睡着的（合计 0.8 秒）拖延
        deadline = time.time() + 5
        while not ran and time.time() < deadline:
            time.sleep(0.01)
        assert ran[0] == ("fast", "boot-c-fast"), ran          # 没睡的那个先跑完
        deadline = time.time() + 5
        while len(ran) < 2 and time.time() < deadline:
            time.sleep(0.02)
        assert [r[0] for r in ran] == ["fast", "slow"] and ran[1][1] == "boot-b-slow"
        # 只起一次：同一个进程里再调 start_boot_hooks，已起过的不重起（返回里没有）——
        # 组装根被重复调用时，带副作用的钩子（拉起外部进程、登录）会跑两遍
        logging.disable(logging.WARNING)
        try:
            again = registry.start_boot_hooks()
        finally:
            logging.disable(logging.NOTSET)
        assert again == [], again
        # 同名覆盖 = 重新登记：只有它再起一次（线程名仍是 boot-<名字>）
        registry.register_boot_hook("c-fast", lambda: _ok("fast2", 0))
        assert [h[0] for h in registry.boot_hooks()] == ["b-slow", "a-boom", "c-fast"]
        assert registry.start_boot_hooks() == ["c-fast"]
        deadline = time.time() + 5
        while len(ran) < 3 and time.time() < deadline:
            time.sleep(0.02)
        assert ran[2:] == [("fast2", "boot-c-fast")], ran
        # 对照（「只起一次」的断言不是恒真）：把记账换成空转的，同样的调用就重起——
        # 没了记账，b-slow / a-boom / c-fast 各再起一条线程
        class _NoLedger(set):
            def add(self, _name):
                pass

        monkeypatch.setattr(registry, "_BOOT_HOOKS_RUN", _NoLedger())
        logging.disable(logging.WARNING)
        try:
            undone = registry.start_boot_hooks()
        finally:
            logging.disable(logging.NOTSET)
        assert undone == ["b-slow", "a-boom", "c-fast"], undone
        deadline = time.time() + 5
        while len(ran) < 5 and time.time() < deadline:
            time.sleep(0.02)
        assert sorted(r[0] for r in ran[3:]) == ["fast2", "slow"], ran
    finally:
        registry.clear_boot_hooks()
        for name, fn, delay in saved:
            registry.register_boot_hook(name, fn, delay)


def test_assembly_roots_start_hooks_but_know_no_domain():
    """两个组装根都改成「起已登记的钩子」，不再各写一段机器人自恢复：结构断言——
    server.py 只在单进程形态且 FC_APP_BOOT=1 时起（a558：临时实例不起，免得互踢），
    worker_app 在 main 里起；两处都不许再出现内网域名号以外的按名调用。"""
    srv = "\n".join(l for l in _read(os.path.join(ROOT, "src", "server.py")).splitlines()
                    if not l.lstrip().startswith("#"))
    wa = "\n".join(l for l in _read(os.path.join(ROOT, "src", "worker_app.py")).splitlines()
                   if not l.lstrip().startswith("#"))
    for code in (srv, wa):
        assert "_bot_restore" not in code and "启动自恢复" not in code, (
            "组装根里又出现了按域名写的启动代码——改成各域向 registry.register_boot_hook 登记")
        assert "start_boot_hooks()" in code
    i = next(k for k, l in enumerate(srv.splitlines()) if "start_boot_hooks()" in l)
    assert srv.splitlines()[i - 2].strip().startswith("if not CLAUDE_OFFLOAD and os.environ.get(\"FC_APP_BOOT\") == \"1\":"), (
        "server.py 的启动钩子必须留在 FC_APP_BOOT 门内")
    i = next(k for k, l in enumerate(wa.splitlines()) if "start_boot_hooks()" in l)
    assert any("def main():" in l for l in wa.splitlines()[:i])


def test_bot_domain_registers_its_own_restore_hook(monkeypatch):
    """内网域自己登记自恢复钩子（延迟 8 秒），并且**自己**判该不该在当前进程跑：测试 /
    临时实例（没有 CLAUDE_WORKER_PORT、也没带 FC_APP_BOOT）什么都不做——原先是组装根
    无条件起线程、由调用方的门挡着，现在门随钩子走，谁起钩子都安全。"""
    from src.core import registry
    import src.lanzi.bot as bot

    hooks = {name: (fn, delay) for name, fn, delay in registry.boot_hooks()}
    assert "lanzi-bot-restore" in hooks and hooks["lanzi-bot-restore"][1] == 8.0
    assert hooks["lanzi-bot-restore"][0] is bot._boot_restore
    calls = []
    monkeypatch.setattr(bot, "ensure_started", lambda: (calls.append("ensure") or (True, "ok")))
    monkeypatch.setattr(bot, "is_manual_mode", lambda: True)
    for env in ({}, {"FC_APP_BOOT": "1"}, {"CLAUDE_INLINE": "1"}, {"CLAUDE_WORKER_PORT": "", "FC_APP_BOOT": "1"}):
        for k in ("FC_APP_BOOT", "CLAUDE_INLINE", "CLAUDE_WORKER_PORT"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        bot._boot_restore()
    assert calls == [], "不该起的进程里起了自恢复：%r" % calls
    # 对照：worker 进程 / 带 FC_APP_BOOT 的单进程形态 → 起
    for env in ({"CLAUDE_WORKER_PORT": "37777"}, {"CLAUDE_INLINE": "1", "FC_APP_BOOT": "1"}):
        for k in ("FC_APP_BOOT", "CLAUDE_INLINE", "CLAUDE_WORKER_PORT"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        bot._boot_restore()
    assert calls == ["ensure", "ensure"]


def test_web_bridge_boot_hook_decides_on_its_own_whether_this_process_runs_it(monkeypatch):
    """网页模型桥接的启动钩子（延迟 1.5 秒）已登记，并且**自己**判该不该在当前进程跑
    （同机器人那道门）：测试 / 临时实例（没有 CLAUDE_WORKER_PORT、也没带 FC_APP_BOOT）
    什么都不做——门一旦回潮，pytest 会在真端口上起服务、往测试数据目录写令牌文件。
    worker 进程与带 FC_APP_BOOT 的单进程形态才起；起的时候出错只记日志，不许穿出
    钩子线程。"""
    from src.core import registry
    from src.lanzi import api

    hooks = {name: (fn, delay) for name, fn, delay in registry.boot_hooks()}
    assert hooks.get("lanzi-web-bridge") == (api._web_bridge_boot, 1.5)
    calls = []
    monkeypatch.setattr(api, "ensure_web_bridge", lambda: calls.append("ensure"))
    for env in ({}, {"FC_APP_BOOT": "1"}, {"CLAUDE_INLINE": "1"},
                {"CLAUDE_WORKER_PORT": "", "FC_APP_BOOT": "1"}):
        for k in ("FC_APP_BOOT", "CLAUDE_INLINE", "CLAUDE_WORKER_PORT"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        api._web_bridge_boot()
    assert calls == [], "不该起的进程里起了桥接：%r" % calls
    # 对照：worker 进程 / 带 FC_APP_BOOT 的单进程形态 → 起
    for env in ({"CLAUDE_WORKER_PORT": "37777"}, {"CLAUDE_INLINE": "1", "FC_APP_BOOT": "1"}):
        for k in ("FC_APP_BOOT", "CLAUDE_INLINE", "CLAUDE_WORKER_PORT"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        api._web_bridge_boot()
    assert calls == ["ensure", "ensure"]

    def _boom():
        raise RuntimeError("端口起不来")

    monkeypatch.setattr(api, "ensure_web_bridge", _boom)
    api._web_bridge_boot()                    # 门开着、起桥接抛错：只记日志，不穿出


def test_a_bridge_that_failed_to_start_is_not_rebuilt_until_the_retry_window_passes(monkeypatch):
    """桥接起不来（端口被占等）之后 WEB_BRIDGE_RETRY_SECS 秒内再有人来要（额度面板的每次
    操作都会走到这里）不重建实例、不重复告警；过了窗口才再试一次。启动时抛异常同样
    退避，并且不把实例留下来。"""
    from src.lanzi import api, webbridge

    made, warned = [], []

    class _Fake:
        def __init__(self, *args, **kw):
            made.append(kw.get("audit_path"))
            self.running = False

        def start(self):
            if kw_start["raise"]:
                raise OSError("绑定失败")
            return False

        def status(self):
            return {"running": False, "start_error": "桥接端口 17891 不可用"}

    kw_start = {"raise": False}
    monkeypatch.setattr(webbridge, "WebBridge", _Fake)
    monkeypatch.setattr(api, "_web_bridge", None)
    monkeypatch.setattr(api, "_web_bridge_retry_at", 0.0)
    monkeypatch.setattr(api, "load_web_bridge_token", lambda: "t" * 48)
    monkeypatch.setattr(api.log, "warning", lambda msg, *a: warned.append(msg % a if a else msg))

    b = api.ensure_web_bridge()
    assert b is not None and len(made) == 1
    assert warned == ["网页模型桥接启动失败：桥接端口 17891 不可用"], warned
    for _ in range(3):                        # 窗口内：来几次都不重建、不再告警
        assert api.ensure_web_bridge() is b
    assert len(made) == 1 and len(warned) == 1
    assert api._web_bridge_retry_at > 0, "退避时刻记下了"
    monkeypatch.setattr(api, "_web_bridge_retry_at", 0.0)   # 等价于窗口已过
    api.ensure_web_bridge()
    assert len(made) == 2 and len(warned) == 2, "过了窗口再试一次、再告警一次"
    # 启动时抛异常：不留实例、同样退避
    monkeypatch.setattr(api, "_web_bridge", None)
    monkeypatch.setattr(api, "_web_bridge_retry_at", 0.0)
    kw_start["raise"] = True
    assert api.ensure_web_bridge() is None
    assert api._web_bridge is None
    assert warned[-1].startswith("网页模型桥接启动异常：") and api._web_bridge_retry_at > 0
    n = len(made)
    assert api.ensure_web_bridge() is None and len(made) == n, "抛过异常之后窗口内同样不重建"


# ---- 2c. 底座不写死域的数据文件名（各域 data_files.json）----

def test_domain_data_files_come_from_each_domain_manifest(tmp_path, monkeypatch):
    """app_state.domain_data_files 读各域 data_files.json（只读文件、不 import 域）：
    真实工程里 lanzi 的三栏读得出来；域目录不在时为空；清单坏了告警并跳过那一份
    （不拖垮启动）；栏目名写错直接抛；判据函数先拿已知会变的样本证明它认得。"""
    import src.app_state as st
    import src.sys.cred_mirror as cm

    user = st.domain_data_files("user_data")
    assert {"hiklink_session.json", "lanz_credentials.json", "lanz_login_marks.json"} <= set(user)
    assert set(st.domain_data_files("credentials")) == {
        "hiklink_session.json", "hiklink_session.json.bak", "lanz_credentials.json"}
    assert set(st.domain_data_files("mirror")) >= set(st.domain_data_files("credentials")) | {"lanz_login_marks.json"}
    # 用它的两处底座功能确实吃到了清单（内部版：凭据进备份名单、旧目录里的凭据被认出）
    for name in st.domain_data_files("mirror"):
        assert name in cm._MIRROR_FILES, name
    assert set(cm._CRED_FILES) == set(st.domain_data_files("credentials"))
    with pytest.raises(ValueError, match="不认识栏目"):
        st.domain_data_files("no_such_kind")

    # 沙箱里的假 src：对照「清单在 / 不在 / 坏了」三种结果
    fake = tmp_path / "src"
    (fake / "alpha").mkdir(parents=True)
    (fake / "beta").mkdir()
    (fake / "core").mkdir()                                 # 没有清单的域
    (fake / "alpha" / "data_files.json").write_text(
        json.dumps({"user_data": ["a.json"], "mirror": ["a.json", "a.json.bak"],
                    "credentials": ["a.json"]}), encoding="utf-8")
    monkeypatch.setattr(st, "BASE_DIR", str(tmp_path))        # 各域目录的父目录 = 项目根/src
    assert st.domain_data_files("mirror") == ("a.json", "a.json.bak")
    d = tmp_path / "d"
    d.mkdir()
    assert st._looks_like_user_data(str(d)) is False        # 空目录：先证明它会报 False
    (d / "a.json").write_text("{}", encoding="utf-8")
    assert st._looks_like_user_data(str(d)) is True         # 域声明的文件名被认出
    # 坏清单：告警并跳过那一份，其余域照常
    (fake / "beta" / "data_files.json").write_text('{"user_data": ["../evil.json"]}', encoding="utf-8")
    import logging
    logger = logging.getLogger("app_state")
    class _Cap(logging.Handler):
        def __init__(self):
            super().__init__()
            self.msgs = []
        def emit(self, record):
            self.msgs.append(record.getMessage())
    cap = _Cap()
    logger.addHandler(cap)
    try:
        assert st.domain_data_files("user_data") == ("a.json",)   # ../evil.json 不算
    finally:
        logger.removeHandler(cap)
    assert cap.msgs and "beta" in cap.msgs[0], cap.msgs
    (fake / "beta" / "data_files.json").unlink()
    assert st.domain_data_files("user_data") == ("a.json",)       # 域目录在、清单不在：没有条目
    # 域被裁掉 = 目录连同清单一起不在：那些文件名就一并不在（对外版的情形）
    (d / "a.json").unlink()
    for fn in os.listdir(fake / "alpha"):
        os.remove(fake / "alpha" / fn)
    os.rmdir(fake / "alpha")
    assert st.domain_data_files("user_data") == ()
    assert st._looks_like_user_data(str(d)) is False


def _data_files_no_marker_covers(manifests, markers):
    """这几栏 data_files.json 里登记的文件名，哪些没有被任何一个内网标识覆盖（标识
    不分大小写地出现在文件名里就算覆盖）。"""
    low = [m.lower() for m in markers]
    names = sorted({n for files in manifests for n in files})
    return [n for n in names if not any(m in n.lower() for m in low)]


def test_every_declared_data_file_is_covered_by_an_internal_marker():
    """对外版零残留靠 INTERNAL_MARKERS 按字节搜。各域 data_files.json 登记的数据文件
    （凭据、登录标记、桥接令牌）会被手写进文案（「数据目录的 xxx.json」），每一个都
    必须被至少一个标识覆盖：清单漏一个，那个文件名就被带进对外版包，而对外版守卫
    对它正好是盲区——搜的就是这份清单。新增数据文件、没同步标识时这里红。"""
    from tools import editions
    import src.app_state as st
    kinds = ("user_data", "mirror", "credentials")
    manifests = [st.domain_data_files(k) for k in kinds]
    declared = {n for files in manifests for n in files}
    assert {"lanz_credentials.json", "lanz_web_bridge.json", "hiklink_session.json.bak"} <= declared, declared
    missing = _data_files_no_marker_covers(manifests, editions.INTERNAL_MARKERS)
    assert missing == [], "这些数据文件名没有对应的内网标识（tools/editions.py 的 INTERNAL_MARKERS）：%s" % missing
    # 自检（空结果必须证明会报）：清单里多一个没登记标识的文件名
    assert _data_files_no_marker_covers([["secret_widget.json"], [], []],
                                        editions.INTERNAL_MARKERS) == ["secret_widget.json"]
    # 真去掉一个标识，真实清单就报出对应的文件——守卫认得真实工程里的每一个
    without = tuple(m for m in editions.INTERNAL_MARKERS if m != "lanz_web_bridge")
    assert _data_files_no_marker_covers(manifests, without) == ["lanz_web_bridge.json"]
    without = tuple(m for m in editions.INTERNAL_MARKERS if m != "hiklink")
    assert "hiklink_session.json" in _data_files_no_marker_covers(manifests, without)


def test_data_dir_rebind_is_registered_by_the_domain(monkeypatch, tmp_path):
    """数据目录迁移的补绑走 app_state 的登记：lanzi 的两个模块导入时登记了自己的回调；
    回调里失败的只告警、不影响其余（与原先逐条 try/except 同语义）。"""
    import logging
    import src.app_state as st
    import src.lanzi.state as lz
    import src.lanzi.bot as bot

    fns = [fn for fn in st._DATA_DIR_REBINDS]
    assert lz._rebind_data_dir in fns and bot._rebind_data_dir in fns
    new = str(tmp_path / "moved")
    keep = (lz.CRED_PATH, lz.MARKS_PATH, bot.DATA_DIR, bot.SESSION_PATH)
    try:
        st.run_data_dir_rebinds(new)
        assert (lz.CRED_PATH, lz.MARKS_PATH) == (
            os.path.join(new, "lanz_credentials.json"), os.path.join(new, "lanz_login_marks.json"))
        assert (bot.DATA_DIR, bot.SESSION_PATH) == (new, os.path.join(new, "hiklink_session.json"))
    finally:
        lz.CRED_PATH, lz.MARKS_PATH, bot.DATA_DIR, bot.SESSION_PATH = keep
    # 一个失败不影响其余
    def _boom(_target):
        raise RuntimeError("补绑坏了")
    st.register_data_dir_rebind(_boom)
    logging.disable(logging.WARNING)
    try:
        done, failed = st.run_data_dir_rebinds(str(tmp_path / "again"))
    finally:
        logging.disable(logging.NOTSET)
        st._DATA_DIR_REBINDS.remove(_boom)
        lz.CRED_PATH, lz.MARKS_PATH, bot.DATA_DIR, bot.SESSION_PATH = keep
    assert len(failed) == 1 and failed[0][0] == "_boom" and done == len(fns)
    with pytest.raises(TypeError):
        st.register_data_dir_rebind(None)
    # 迁移实现不再直接 import 内网域
    code = "\n".join(l for l in _read(os.path.join(ROOT, "src", "res", "data_routes.py")).splitlines()
                     if not l.lstrip().startswith("#"))
    assert "import src.lanzi" not in code and "run_data_dir_rebinds(target)" in code


# ---- 2d. 内网网关缺省值：域给得出就用，给不出用通用缺省 ----

def test_gateway_defaults_follow_the_domain(monkeypatch, capability_table):
    """有内网域：缺省 base_url 与模型名映射来自 lanzi/gateway.py（内部版行为不变）；
    没有内网域：缺省端点是 Claude 官方端点、不写模型名，通用项照旧。两处（harness 的
    方案体系 / net 的代理兜底）同一个口径；代理核心不再内置任何上游。"""
    from src.core import capability
    import src.net.proxy as px
    import src.net.proxy_core as pc
    from src.harness import claude_default as cd
    from src.lanzi import gateway

    capability.reset()
    capability.provide("lanzi", "gateway", gateway, owner="lanzi")
    assert cd.default_base_url() == gateway.BASE_URL == px._default_direct_url()
    env = cd._default_settings()["env"]
    assert env["ANTHROPIC_BASE_URL"] == gateway.BASE_URL
    for k, v in gateway.MODELS.items():
        assert env[k] == v
    assert env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "256000" and env["ANTHROPIC_AUTH_TOKEN"] == ""
    assert cd._default_settings()["permissions"]["defaultMode"] == "auto"
    a, b = cd._default_settings(), cd._default_settings()
    assert a is not b, "每次要给新对象"
    assert (a["permissions"] is not cd._SETTINGS_TEMPLATE["permissions"]
            and a["permissions"]["allow"] is not cd._SETTINGS_TEMPLATE["permissions"]["allow"]), (
        "子字典 / 列表不与模块级模板共享——原先浅拷贝：补进用户 settings 的 permissions "
        "就是模板那个对象，别处一改就污染模板")
    assert a == b
    # 对照（「不共享子字典」的断言不是恒真）：换成浅拷贝，同一个判断就落在模板那个对象上
    import copy
    with monkeypatch.context() as mp:
        mp.setattr(copy, "deepcopy", lambda obj: obj)
        assert cd._default_settings()["permissions"] is cd._SETTINGS_TEMPLATE["permissions"]
    assert px._upstream_of("http://127.0.0.1:9/x")[0] == "127.0.0.1"
    # 没有内网域（对外版）
    capability.reset()
    assert cd.default_base_url() == px._default_direct_url() == pc.PUBLIC_BASE_URL == "https://api.anthropic.com"
    env = cd._default_settings()["env"]
    assert env["ANTHROPIC_BASE_URL"] == pc.PUBLIC_BASE_URL
    assert not [k for k in env if k.startswith("ANTHROPIC_DEFAULT_") or k == "ANTHROPIC_MODEL"], env
    assert {"ANTHROPIC_AUTH_TOKEN", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE",
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW", "CLAUDE_CODE_MAX_CONTEXT_TOKENS"} <= set(env)
    assert set(cd._default_settings()) - {"env"} == set(cd._SETTINGS_TEMPLATE)
    assert px._upstream_of("")[0] == "api.anthropic.com"
    # 代理核心：上游必给
    with pytest.raises(ValueError, match="必须指定上游"):
        pc.create_server()
    with pytest.raises(ValueError, match="必须指定上游"):
        pc.create_server(upstream="")
    srv, _stats, _stop = pc.create_server("127.0.0.1", 0, ("api.example.com", 443, "https"))
    try:
        assert (srv.upstream_host, srv.upstream_port, srv.upstream_scheme) == ("api.example.com", 443, "https")
    finally:
        srv.server_close()


def test_gateway_constants_are_pinned():
    """内网网关的地址与模型名映射钉字面值：上面那个用例拿 gateway 自己比自己（验的是
    接线对不对），值本身抄错 / 被改坏时不会红。这里钉的是搬进 lanzi/gateway.py 之前
    写在 harness/claude_default.py 与 net/proxy.py 里的原值（迁移不改行为）。"""
    import ast
    from src.lanzi import gateway
    assert gateway.BASE_URL == "http://lanz.hikvision.com/v3/anthropic/model"
    # 2026-12-07 用户令：网关上真实的中间档是 Lanz-Medium-V（带 -V），与用户
    # 方案表里配对的一致；旧值 "Lanz-Medium" 在网关上不存在。引脚随用户实测的正确值
    # 更新——这条守卫的目的是「值不许被悄悄改坏」，改值要显式过这里。
    assert gateway.MODELS == {
        "ANTHROPIC_DEFAULT_FLASH_MODEL": "Lanz-Flash",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "Lanz-Medium-V",
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "Lanz-Auto",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "Lanz-Medium-V",
        "ANTHROPIC_MODEL": "Lanz-Auto",
    }
    # 纯常量：不 import 域内任何模块（底座经能力表取它要取得起、取得快）
    imports = [n for n in ast.walk(ast.parse(_read(os.path.join(ROOT, "src", "lanzi", "gateway.py"))))
               if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not imports, "gateway.py 必须保持零 import：%r" % imports


def test_proxy_status_survives_a_failing_facade(capability_table, monkeypatch):
    """代理 status 并入内网域门面的字段（面板命脉，1s 轮询）：门面正常时字段来自它；
    门面抛错时拿它自己声明的 FALLBACK_STATUS 兜底（前端显示「额度不可用」，不是整轮
    500 / 面板冻结）；门面没声明兜底时不炸、只是没有那些字段；域不在（对外版）同样
    没有这些字段。真门面的兜底字段名与它正常返回的字段对得上（否则前端读不到）。
    _ctl 换成替身：真的会去敲本机固定端口（用户正在跑的代理）。"""
    from src.core import capability
    import src.net.proxy as px
    from src.lanzi import api as lapi

    class _Ctl:                                   # 不敲端口、不判活
        running = False
        server = None

        def snapshot(self):
            return None

        def port_in_use(self):
            return False

    monkeypatch.setattr(px, "_ctl", _Ctl())
    monkeypatch.setattr(px, "_liveness_cache", {"ts": 0.0, "already": False, "busy": False})
    keys = ("has_credentials", "model_loads_supported", "lanz_active")

    def facade_fields(d):
        return [k for k in keys if k in d]

    class _Good:
        @staticmethod
        def status_payload():
            return {"has_credentials": True, "quota_marker": "from-facade"}

    class _Boom:
        FALLBACK_STATUS = {"has_credentials": False, "model_loads_supported": False,
                           "lanz_active": False}

        @staticmethod
        def status_payload():
            raise RuntimeError("门面坏了")

    class _BoomNoFallback:
        @staticmethod
        def status_payload():
            raise RuntimeError("门面坏了，且没声明兜底字段")

    def use(impl):
        capability.reset()                        # 换门面 = 换一张表（同名不同对象不许重复登记）
        if impl is not None:
            capability.provide("lanzi", "api", impl, owner="lanzi")
        return px._status_payload()

    d = use(None)                                  # 域不在（对外版）：没有这些字段
    assert d["ok"] is True and d["status"] == "STOPPED" and not facade_fields(d)
    d = use(_Good)
    assert d["has_credentials"] is True and d["quota_marker"] == "from-facade"
    for bad, want in ((_Boom, list(keys)), (_BoomNoFallback, [])):
        d = use(bad)
        assert d["ok"] is True and d["status"] == "STOPPED", d     # 面板命脉没被拖死
        assert d.get("quota_marker") is None                       # 不留上一个门面的值
        assert facade_fields(d) == want, (bad.__name__, facade_fields(d))
        assert d.get("has_credentials") is (False if bad is _Boom else None)
    # 真门面：兜底字段 = 它正常返回里也有的字段
    assert lapi.FALLBACK_STATUS == _Boom.FALLBACK_STATUS
    assert set(lapi.FALLBACK_STATUS) <= set(lapi.status_payload()), lapi.FALLBACK_STATUS


def test_provision_defaults_on_a_fresh_machine_without_the_gateway(monkeypatch, capability_table, tmp_path):
    """对外版全新机器首装：铺出来的 settings.json 只补通用项 + 官方端点，不写内网模型名；
    用户已有的 base_url 不被覆盖。真走 provision_defaults——它的落盘全在 ~/.claude 下，
    把那个目录与三个会碰 ~/.claude.json / 本机命令的步骤都换成沙箱与替身。"""
    from src.core import capability
    from src.harness import claude_default as cd

    capability.reset()
    claude_dir = tmp_path / "claude"
    monkeypatch.setattr(cd, "_claude_dir", lambda: str(claude_dir))
    # 双保险：provision 里凡经 expanduser("~") 找用户目录的（没走 _claude_dir 的那些）
    # 也落沙箱——测试隔离管不到 expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda _p: str(claude_dir))
    monkeypatch.setattr(cd, "_register_self_mcp", lambda: [])
    monkeypatch.setattr(cd, "_register_codegraph_mcp", lambda: [])
    monkeypatch.setattr(cd, "_preaccept_onboarding", lambda: None)
    monkeypatch.setattr(cd.shutil, "which", lambda _name: None)      # statusLine：不找本机 python
    ok, notes = cd.provision_defaults()
    assert ok is True, notes
    p = str(claude_dir / "settings.json")
    env = json.load(open(p, encoding="utf-8"))["env"]
    assert env["ANTHROPIC_BASE_URL"] == "https://api.anthropic.com"
    assert not [k for k in env if k.startswith("ANTHROPIC_DEFAULT_") or k == "ANTHROPIC_MODEL"], env
    assert "ANTHROPIC_AUTH_TOKEN" not in env, "token 留给用户填"
    assert os.path.isfile(str(claude_dir / "statusline.py")), "statusline.py 没有铺"
    # 用户自己配过的端点：只补缺不覆盖
    env["ANTHROPIC_BASE_URL"] = "https://relay.example.com"
    json.dump({"env": env}, open(p, "w", encoding="utf-8"))
    cd.provision_defaults()
    assert json.load(open(p, encoding="utf-8"))["env"]["ANTHROPIC_BASE_URL"] == "https://relay.example.com"
    # 对照：内网域在的时候缺省端点就是它（内部版行为不变）
    from src.lanzi import gateway
    capability.provide("lanzi", "gateway", gateway, owner="lanzi")
    os.remove(p)
    cd.provision_defaults()
    env = json.load(open(p, encoding="utf-8"))["env"]
    assert env["ANTHROPIC_BASE_URL"] == gateway.BASE_URL
    assert all(env[k] == v for k, v in gateway.MODELS.items())


def test_bot_session_title_comes_from_the_domain():
    """harness 的会话列表按内网域给的常量判定机器人会话——标题字面量只在 lanzi 域里。"""
    import src.lanzi.bot as bot
    routes = _read(os.path.join(ROOT, "src", "harness", "routes.py"))
    # 字面值钉死（= 原先写在 harness/routes.py 会话列表里的那一个，迁移不改行为）：下面
    # 只验「经能力表取」，标题被改掉时不会红——而平台侧已有的会话按旧标题存着
    assert bot.SESSION_TITLE == "前端小助手（HikLink）"
    assert bot.SESSION_TITLE in _read(os.path.join(ROOT, "src", "lanzi", "bot.py"))
    assert "title=SESSION_TITLE" in _read(os.path.join(ROOT, "src", "lanzi", "bot.py"))
    assert bot.SESSION_TITLE not in routes and "_bot_title" in routes, (
        "harness/routes.py 里不许写死机器人会话的标题——经能力表取 lanzi 域的 SESSION_TITLE")


# ---- 4. 发行版声明（tools/editions.py）----

def test_edition_switch_reads_env_and_rejects_typos(monkeypatch):
    from tools import editions
    monkeypatch.delenv("FC_EDITION", raising=False)
    assert editions.current() == "internal" and not editions.is_public()
    assert editions.trimmed_rel_paths() == ()                 # 内部版什么都不裁
    monkeypatch.setenv("FC_EDITION", " Public ")
    assert editions.current() == "public" and editions.is_public()
    assert editions.trimmed_rel_paths() == (
        "src/lanzi", "web/js/lanzi", "ico/lanz.png", "web/style/lanzi.css")
    for rel in editions.trimmed_rel_paths("public"):
        if not rel.startswith(("src/", "web/js/")):          # 域目录之外的散文件必须真实存在（写错路径 = 静默不裁）
            assert os.path.exists(os.path.join(ROOT, rel)), rel
    # 拼错不许静默当成内部版——那会打出一个带内网功能的「对外版」
    monkeypatch.setenv("FC_EDITION", "publci")
    with pytest.raises(ValueError, match="不认识"):
        editions.current()


def test_trim_readme_removes_what_is_declared(monkeypatch):
    """帮助手册按声明剔除：整节（连同目录里那一行）、表格行、常见问题的一问一答、逐字替换；
    围栏代码块里的 # 行不当标题；切口不多出连续空行；内部版原样返回（连替换也不做）。"""
    from tools import editions
    monkeypatch.setattr(editions, "README_INTERNAL", {
        "sections": ("## 二、乙", "### 1.2 乙"), "rows": ("b.json",), "faq": ("内网问题",),
        "replace": (("[甲](#甲)", "[甲（改）](#甲)"), ("内网专用措辞", "通用措辞"))})
    doc = "\n".join([
        "## 目录", "", "1. [甲](#甲)", "2. [乙（内网）](#乙内网)", "3. [丙](#丙)", "",
        "## 一、甲", "", "内网专用措辞", "", "### 1.1 留", "", "留", "",
        "### 1.2 乙（内网）", "", "去", "", "### 1.3 留", "", "留2", "",
        "## 二、乙（内网）", "", "去2", "", "```", "# 不是标题，不该把这一节截断", "```", "",
        "去3", "", "---", "", "## 三、丙", "",
        "| 数据 | 位置 |", "|---|---|", "| 公开 | a |", "| 内网 | b.json |", "| 公开2 | c |", "",
        "**Q：公开问题？**", "答", "", "**Q：内网问题？**", "答2", "", "**Q：又一个？**", "答3", ""])
    assert editions.trim_readme(doc, "internal") == doc
    got = editions.trim_readme(doc, "public")
    assert got == "\n".join([
        "## 目录", "", "1. [甲（改）](#甲)", "3. [丙](#丙)", "",
        "## 一、甲", "", "通用措辞", "", "### 1.1 留", "", "留", "",
        "### 1.3 留", "", "留2", "",
        "## 三、丙", "",
        "| 数据 | 位置 |", "|---|---|", "| 公开 | a |", "| 公开2 | c |", "",
        "**Q：公开问题？**", "答", "", "**Q：又一个？**", "答3", ""])
    # 声明对不上 README 时必须抛（README 改了标题 / 删了那一行 / 改了替换原文，不许悄悄漏剔）
    for broken, why in ((doc.replace("## 二、乙（内网）", "## 二、丁"), "章节标题改了"),
                        (doc.replace("| 内网 | b.json |", ""), "表格行删了"),
                        (doc.replace("**Q：内网问题？**", "**Q：问题？**"), "问句改了"),
                        (doc.replace("内网专用措辞", "别的措辞"), "替换原文改了")):
        assert broken != doc, why
        with pytest.raises(ValueError, match="README_INTERNAL"):
            editions.trim_readme(broken, "public")


def test_marker_hits():
    """标识按字节搜、不区分大小写（Lanz 要区分大小写：首字母大写才是品牌名 / 网关模型名，
    小写 lanz 是别的词）；同一文件同一标识只报一次、结果排序。守卫拿它当违规清单——
    非空即禁止出包，没有登记表。"""
    from tools import editions
    items = [("a.js", b"x HIKVISION y"), ("b.js", "海康 Lanzi lanz Lanz-Medium-V".encode("utf-8")),
             ("c.py", b"# hikvision\ns = 'MOAREST'")]
    hits = editions.marker_hits(items)
    assert hits == [("a.js", "hikvision"), ("b.js", "Lanz"), ("b.js", "海康"),
                    ("c.py", "MOAREST"), ("c.py", "hikvision")]
    assert editions.marker_hits([("ok.js", b"hello world")]) == []
    assert editions.marker_hits([("x.js", b"lanz")]) == [], "小写 lanz 不是品牌名，不该报"
    assert editions.marker_hits([("x.js", b"lanz Lanz")]) == [("x.js", "Lanz")]
    assert not hasattr(editions, "KNOWN_RESIDUAL") and not hasattr(editions, "residual_violations"), (
        "对外版守卫是零容忍——不许再加回「登记了就可以留」的口子（2026-12-05 用户令）")


def _put(root, rel, data):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return p


def test_source_items_follow_packaging_rules(tmp_path, monkeypatch):
    """源码树预演 = 按打包规则推算进包的工程文件：.py 去注释留字符串、发布机专用模块不进、
    被裁的域整个不进、第三方目录与字节码缓存不扫、帮助手册先按声明剔除、壳的源码按**发行版
    对应的打包配置**的 files 清单记在 electron/ 下（通配展开；对外版那份不带 internal/）；
    .py 解析失败必须报；清单里的条目对不上文件、出现本函数不认识的写法，都要报。"""
    from tools import editions
    monkeypatch.setattr(editions, "README_INTERNAL", {
        "sections": (), "rows": ("hiklink_session.json",), "faq": (), "replace": ()})
    t = tmp_path
    _put(t, "src/a.py", "# hikvision 只是注释\nS = 'lanz_credentials'\n")
    _put(t, "src/build.py", "X = 'hikvision'\n")
    _put(t, "src/__pycache__/a.cpython-314.pyc", b"hikvision")
    _put(t, "src/lanzi/bot.py", "Y = 'hiklink'\n")
    _put(t, "src/lanzi/_x.blob", b"hiklink")
    _put(t, "src/lanzi/data_files.json", b'{"mirror": ["hiklink_session.json"]}')
    _put(t, "web/js/core/a.js", "/* Lanzi */\n")
    _put(t, "web/js/lanzi/panel.js", "/* Lanzi */\n")
    _put(t, "web/style/lanzi.css", "/* Lanzi */\n")
    _put(t, "web/vendor/lib.js", "hikvision\n")
    _put(t, "ico/lanz.png", b"\x89PNG hiklink")
    _put(t, "ico/app.ico", b"\x00\x00\x01\x00")
    readme = "## 手册\n\n| 数据 | 位置 |\n|---|---|\n| 公开 | a |\n| 内网 | `hiklink_session.json` |\n\n海康\n"
    _put(t, "README.md", readme)
    _put(t, "electron/main.js", "const a = 'Lanzi';\n")
    _put(t, "electron/internal/tray-extra.js", "/* Lanzi */\n")
    _put(t, "electron/package.json", json.dumps({"build": {"files": ["main.js", "internal/**"]}}))
    _put(t, "electron/electron-builder.public.json", json.dumps({"files": ["main.js"]}))
    internal = dict(editions.source_items(str(t), "internal"))
    public = dict(editions.source_items(str(t), "public"))
    pj = {"src/a.py", "web/js/core/a.js", "ico/app.ico", "README.md", "electron/main.js", "electron/package.json"}
    assert set(internal) == pj | {"src/lanzi/bot.py", "src/lanzi/_x.blob", "src/lanzi/data_files.json",
                                  "web/js/lanzi/panel.js", "web/style/lanzi.css", "ico/lanz.png",
                                  "electron/internal/tray-extra.js"}
    assert set(public) == pj
    # electron/package.json 不看 files 清单、无条件带上（electron-builder 总会把它放进 asar）：
    # 两个发行版带的是同一份；它的元数据里有内网标识时预演必须报
    assert public["electron/package.json"] == internal["electron/package.json"] == json.dumps(
        {"build": {"files": ["main.js", "internal/**"]}}).encode("utf-8")
    _put(t, "electron/package.json", json.dumps({"description": "hikvision 内部工具", "build": {"files": ["main.js"]}}))
    assert [h for h in editions.marker_hits(editions.source_items(str(t), "public")) if h[0] == "electron/package.json"] == [
        ("electron/package.json", "hikvision")]
    _put(t, "electron/package.json", json.dumps({"build": {"files": ["main.js", "internal/**"]}}))
    assert b"hikvision" not in public["src/a.py"], "注释没去掉"
    assert b"lanz_credentials" in public["src/a.py"], "字符串常量被误删"
    assert b"hiklink" in internal["src/lanzi/bot.py"] and b"hiklink" in internal["src/lanzi/data_files.json"]
    assert internal["README.md"] == readme.encode("utf-8"), "内部版手册必须原样"
    assert b"hiklink_session.json" not in public["README.md"] and "海康" in public["README.md"].decode("utf-8")
    assert public["electron/main.js"] == b"const a = 'Lanzi';\n"
    assert internal["electron/internal/tray-extra.js"] == b"/* Lanzi */\n"
    # 壳清单对不上文件 / 出现不认识的条目写法：都要报（跳过 = 那些文件不设防）
    _put(t, "electron/electron-builder.public.json", json.dumps({"files": ["main.js", "missing.js"]}))
    with pytest.raises(ValueError, match="missing.js"):
        editions.source_items(str(t), "public")
    _put(t, "electron/electron-builder.public.json", json.dumps({"files": [{"from": "x", "to": "y"}]}))
    with pytest.raises(ValueError, match="不是本函数认识的字符串通配写法"):
        editions.source_items(str(t), "public")
    _put(t, "src/bad.py", "def (:\n")
    _put(t, "electron/electron-builder.public.json", json.dumps({"files": ["main.js"]}))
    with pytest.raises(ValueError, match="bad.py .*解析失败"):
        editions.source_items(str(t), "public")


def test_package_items_reads_only_project_owned_roots(tmp_path):
    """真包扫描：只读 _internal 下工程自己的那几处，外加应用根下的主程序 exe（入口脚本编在
    里面）；pyd 的 ABI 标签去掉（与预演同一个键）。"""
    from tools import editions
    app = tmp_path / "app"
    _put(app, "_internal/src/harness/plugin.cp314-win_amd64.pyd", b"MZ")
    _put(app, "_internal/src/app_state.cp314-win_amd64.pyd", b"MZ")
    _put(app, "_internal/web/js/a.js", b"x")
    _put(app, "_internal/web/vendor/big.js", b"x" * 10)
    _put(app, "_internal/flask/app.py", b"x")              # 第三方：不扫
    _put(app, "_internal/docenv/python/python312.dll", b"MZ")   # 文档运行时：不扫
    _put(app, "_internal/docenv/python/python.exe", b"MZ hikvision")   # 同上：不是主程序
    _put(app, "_internal/README.md", b"# manual")
    _put(app, "README.md", b"# root copy")                  # 应用根：不算（扫的是 _internal）
    _put(app, "uninstall.exe", b"MZ")                       # 应用根下的 exe 一律当主程序级：都扫
    keys = [rel for rel, _ in editions.package_items(str(app))]
    assert keys == ["README.md", "src/app_state.py", "src/harness/plugin.py", "uninstall.exe", "web/js/a.js"]
    # 主程序 exe 里的入口脚本字符串常量是 UTF-8 明文：真包守卫要能扫出来
    _put(app, "前端控制台.exe", b"MZ\x00" + "S = 'lanz.hikvision.com'".encode("utf-8"))
    items = editions.package_items(str(app))
    assert [rel for rel, _ in items if rel.endswith(".exe")] == ["uninstall.exe", "前端控制台.exe"]
    assert editions.marker_hits(items) == [("前端控制台.exe", "hikvision")]


# ---- 5. 「一处声明」处处一致 ----

def test_one_declaration_agrees_everywhere():
    """裁哪些域只在 tools/editions.py 声明一次：前端可选模块清单、注册表的可裁剪域、
    打包裁剪路径都从它来——任何一处单独改了都会红。"""
    from tools import editions
    from src.core import registry
    doms = set(editions.spec("public")["trim_domains"])
    assert doms, "对外版没有裁任何域——发行版开关被改空了"
    assert doms == optional_dirs(_read(ENTRY)), "入口 OPTIONAL_MODULES 与发行版声明不一致"
    assert doms == set(registry.TRIMMABLE_PLUGINS), "注册表的可裁剪域与发行版声明不一致"
    # 内部版源码树里这些域的前后端目录必须真的在：「裁掉它」得有东西可裁，沙箱对照
    # （删目录后模块数变少）才不是空操作
    for d in sorted(doms):
        for rel in ("src/" + d, "web/js/" + d):
            assert os.path.isdir(os.path.join(ROOT, *rel.split("/"))), (
                "源码树里没有 %s（发行版声明里的可裁剪域）" % rel)
    assert editions.trimmed_rel_paths("public") == tuple(
        p for d in sorted(doms) for p in ("src/" + d, "web/js/" + d)) + editions.spec("public")["trim_files"]
    # 可裁剪域的插件名是真的插件，且没混进「每个发行版都必须在」的清单
    names = {p.name for p in registry.discover("src", strict=True)}
    assert set(registry.TRIMMABLE_PLUGINS.values()) <= names
    assert set(registry.KNOWN_PLUGINS).isdisjoint(registry.TRIMMABLE_PLUGINS.values())


def test_expected_plugins_follows_the_directory(monkeypatch):
    """打包自检用的「应有插件清单」按目录在不在算：内部版（目录在）= 实际发现的全部；
    对外版（目录被裁掉）= 必有清单，不多不少。"""
    from src.core import registry
    real = {p.name for p in registry.discover("src", strict=True)}
    assert registry.expected_plugins() == real
    assert set(registry.TRIMMABLE_PLUGINS.values()) <= real
    orig = registry.has_plugin_module
    monkeypatch.setattr(registry, "has_plugin_module",
                        lambda d: False if os.path.basename(d) in registry.TRIMMABLE_PLUGINS else orig(d))
    assert registry.expected_plugins() == set(registry.KNOWN_PLUGINS)
    assert registry.expected_plugins() == real - set(registry.TRIMMABLE_PLUGINS.values())


def test_edition_py_sources_only_decides_what_enters_the_package(monkeypatch):
    """Cython：编译缓存始终按全量维护（不许因打对外版清掉内网域的 pyd），进包的源集合才按发行版裁。"""
    from tools import cythonize_build as cb
    full = cb._py_sources()
    assert any(f.replace("\\", "/") == "lanzi/bot.py" for f in full), "全量源集合里没有 lanzi"
    monkeypatch.delenv("FC_EDITION", raising=False)
    assert cb.edition_py_sources() == full
    monkeypatch.setenv("FC_EDITION", "public")
    part = cb.edition_py_sources()
    assert part == [f for f in full if f.replace("\\", "/").split("/")[0] != "lanzi"]
    assert len(part) < len(full)


def test_stage_src_pyd_skips_trimmed_domains(tmp_path, monkeypatch):
    """摆包：裁掉的域，其 pyd 与域里的资源文件都不进 _internal/src/；不裁时全量都拷（对照）。
    不真编译——build_all 换成空转。"""
    from tools import cythonize_build as cb
    from tools import encrypt_pkg as ep
    out, proj = tmp_path / "out", tmp_path / "proj"
    for rel in ("lanzi/bot.cp314-win_amd64.pyd", "lanzi/state.cp314-win_amd64.pyd",
                "harness/session.cp314-win_amd64.pyd"):
        _put(out, rel, b"MZ" + rel.encode())
    _put(proj, "src/lanzi/_x.blob", b"blob")
    _put(proj, "src/lanzi/bot.py", "x = 1\n")            # .py 不是资源扩展名，本就不拷
    _put(proj, "src/harness/notes.md", "n")
    _put(proj, "src/harness/ai_browser_script/worker.cjs", "// runner")
    monkeypatch.setattr(cb, "build_all", lambda: (3, []))
    monkeypatch.setattr(cb, "OUT", str(out))

    def staged(app):
        return sorted(os.path.relpath(os.path.join(r, f), app).replace("\\", "/")
                      for r, _d, fs in os.walk(app) for f in fs)
    app = tmp_path / "app_public"
    assert ep._stage_src_pyd(str(app), str(proj), skip_dirs=("lanzi",)) == 1
    assert staged(app) == ["_internal/src/harness/ai_browser_script/worker.cjs",
                           "_internal/src/harness/notes.md",
                           "_internal/src/harness/session.cp314-win_amd64.pyd"]
    app = tmp_path / "app_internal"
    assert ep._stage_src_pyd(str(app), str(proj)) == 3
    assert "_internal/src/lanzi/_x.blob" in staged(app) and "_internal/src/lanzi/bot.py" not in staged(app)
    assert "_internal/src/harness/ai_browser_script/worker.cjs" in staged(app)


# ---- 6. 对外版守卫：源码树预演（针对真实工程，全量测试里跑）----

def test_encrypt_pkg_carries_and_encrypts_the_browser_script_worker(tmp_path, monkeypatch):
    """AI browser script runner worker.cjs must go into the package and be encrypted: it is not a
    .py and is not Cython-compiled, so without .cjs in the resource extension table the installed
    build has no runner and browser_script is wholly unusable. Runs encrypt_pkg's encrypting step
    for real (Crypto available; _stage_src_pyd stubbed to skip compiling)."""
    import json
    from tools import encrypt_pkg as ep
    app = tmp_path / "app"
    _put(app, "_internal/src/harness/ai_browser_script/worker.cjs", "// runner")
    _put(app, "_internal/web/a.js", "1")
    monkeypatch.setattr(ep, "_stage_src_pyd", lambda *a, **k: 0)
    n = ep.encrypt_pkg(str(app), str(tmp_path))
    assert n == 2
    w = app / "_internal/src/harness/ai_browser_script/worker.cjs"
    assert not w.exists() and (w.parent / "worker.cjs.enc").is_file()
    files = json.loads((app / "_internal/.fcenc").read_text(encoding="utf-8"))["files"]
    assert "src/harness/ai_browser_script/worker.cjs.enc" in files


def test_public_edition_dry_run_has_no_internal_markers():
    """按打包规则推算，对外发布版本的包里工程自己的文件**不许有任何内网标识**（零容忍，
    没有登记放行——2026-12-05 用户令「所有内网的必须一个不留」）。真包的同一道守卫在
    build.py 的 _check_internal_markers（打包时跑）。"""
    from tools import editions
    items = editions.source_items(ROOT, "public")
    rels = [rel for rel, _ in items]
    for must in ("src/core/registry.py", "web/js/main.js", "README.md", "electron/main.js"):
        assert must in rels, "预演没扫到 %s" % must
    assert not [r for r in rels if r.startswith("electron/internal/")], "对外版的壳清单不许带 internal/"
    hits = editions.marker_hits(items)
    assert not hits, ("对外发布版本的包里有内网标识——是内网功能就裁掉，或挪进被裁的域 / 由域在运行时"
                      "登记；缺省值换成对外的通用写法（tools/editions.py 的说明）：\n  "
                      + "\n  ".join("%s：%s" % h for h in hits))
    # 自检（空结果必须证明会报）：
    # ① 扫描本身拿已知该报的样本过一遍，必须报
    probe = editions.marker_hits([("probe.py", "x = 'lanz.hikvision.com'".encode("utf-8")),
                                  ("probe2.js", "Lanz-Medium-V".encode("utf-8"))])
    assert probe == [("probe.py", "hikvision"), ("probe2.js", "Lanz")], probe
    # ② 对外版的零命中是「裁掉了」而不是「没扫到」。source_items 自己就是按
    #    trimmed_rel_paths 剔文件的，拿它的输出证「被裁的路径不在」恒真——这里拿两份
    #    清单对账：对外版预演必须恰好等于「内部版预演去掉被裁路径下的文件」，且被裁的
    #    那批文件在内部版里真的在、真的有命中
    trimmed = editions.trimmed_rel_paths("public")
    inside = editions.source_items(ROOT, "internal")
    inside_cut = [(rel, data) for rel, data in inside
                  if any(rel == t or rel.startswith(t + "/") for t in trimmed)]
    assert len(inside_cut) >= 20 and len(editions.marker_hits(inside_cut)) >= 10, (
        "内部版预演里被裁路径下的文件太少或零命中——对照不成立")
    # 壳的源码不走 trimmed_rel_paths，走两份打包配置的 files 清单：差集必须恰好是那一个文件
    shell_int = {"electron/" + rel for rel, _ in editions.shell_files(ROOT, "internal")}
    shell_pub = {"electron/" + rel for rel, _ in editions.shell_files(ROOT, "public")}
    assert shell_int - shell_pub == {rel for rel in shell_int if rel.startswith("electron/internal/")} == {
        "electron/internal/tray-extra.js"}
    assert {rel for rel, _ in inside} - set(rels) == {rel for rel, _ in inside_cut} | (shell_int - shell_pub), (
        "对外版预演与内部版预演的差集不是恰好「被裁路径下的文件 + 壳的 internal/」")


def test_public_manual_has_no_internal_wording():
    """对外版手册：除了内网标识，连「内网 / SSO / 额度 / 专栏 / 机器人」这类只在内网才说得通
    的词也不许剩（标识清单管不到它们，这里按词表兜住）。内部版手册原样不动。"""
    from tools import editions
    src = _read(os.path.join(ROOT, "README.md"))
    assert editions.trim_readme(src, "internal") == src, "内部版手册必须原样"
    out = editions.trim_readme(src, "public")
    words = ("内网", "SSO", "额度", "专栏", "Lanzi", "Lanz", "HikLink", "hiklink", "海康", "hikvision",
             "lanz_credentials", "App ID", "App Secret", "机器人收不到", "MOAREST")
    left = sorted({w for w in words if w in out})
    assert not left, "对外版手册里还剩这些只在内网才说得通的说法：%s" % left
    # 自检：词表对内部版手册必须报（否则这份词表是空的）
    assert {"内网", "SSO", "额度", "专栏"} <= {w for w in words if w in src}


# 小写的代号 lanzi 是发行版开关自身的接线，允许留在包里——但只许出现在下面这些形态里。
# 别处出现（代码 / 字符串 / 文档串 / 注释都算）= 底座又认识了内网域
_WIRING = (
    # 能力表的键："域/子模块"，查表点必须是字面量
    re.compile(r"""(?:_cap|_capability)\.(?:lookup|require)\(\s*["']lanzi["']\s*,"""),
    # 注册表的可裁剪域清单（tools/editions.py 的「一处声明」与它钉一致）
    re.compile(r"""^\s*(?:TRIMMABLE_PLUGINS\s*=\s*\{)?["']lanzi["']\s*:\s*["']lanzi["']\s*\}?,?\s*$"""),
    # 接口前缀：主进程 307 兜底重定向的规则、前端 worker 直连的改写前缀
    re.compile(r"""["']/api/lanzi(?:/[^"']*)?["']"""),
    # 入口的可选功能模块清单（动态 import 它的面板）
    re.compile(r"""\{\s*id:\s*['"]lanzi['"]\s*,\s*load:\s*\(\)\s*=>\s*import\(['"]\./lanzi/panel\.js['"]\)\s*\}"""),
)


def codename_offenders(items, read_raw=None):
    """[(文件, 行号, 行)]：非内网文件里出现在接线形态之外的代号 lanzi——代码与注释
    一起查（注释随明文文件进包，「底座不认识内网域」要连注释一起成立）。
    read_raw(rel) 给 .py 的原始文本：预演文件集里的 .py 是去过注释的，要查注释得读原文。"""
    out = []
    for rel, data in items:
        if rel.endswith(".py") and read_raw is not None:
            text = read_raw(rel).replace("\r\n", "\n")
        else:
            text = data.decode("utf-8", "replace").replace("\r\n", "\n")
        for n, line in enumerate(text.split("\n"), 1):
            if "lanzi" in line and not any(p.search(line) for p in _WIRING):
                out.append((rel, n, line.strip()[:120]))
    return out


def test_codename_only_in_wiring():
    """非内网代码里，代号 lanzi 只许出现在接线处（能力表的键 / 可裁剪域清单 / 接口前缀 /
    可选模块清单）。对外版预演文件集与注释一起查：注释里也不写它——注释随明文文件进包，
    「底座不认识内网域」要连注释一起成立。"""
    from tools import editions
    items = editions.source_items(ROOT, "public")
    raw = {rel: _read(os.path.join(ROOT, *rel.split("/"))) for rel, _ in items
           if rel.endswith(".py")}
    assert raw, "预演里没有 .py 文件——守卫空转"
    bad = codename_offenders(items, lambda rel: raw[rel])
    assert not bad, ("非内网代码在接线形态之外用到了内网域的代号——底座不许认识内网域：改成登记接口"
                     "（能力表 / register_* / data_files.json），注释里也别写它：\n  "
                     + "\n  ".join("%s:%d  %s" % b for b in bad))
    # 自检：好的坏的都是别的话，这个守卫必须分得出来（注释里写了同样算坏）
    good = [("a.py", 'x = _cap.lookup("lanzi", "bot")\n'),
            ("r.py", 'TRIMMABLE_PLUGINS = {"lanzi": "lanzi"}\n'),
            ("s.py", 'if p.startswith("/api/lanzi/"):\n'),
            ("w.js", "var PRE = ['/api/harness', '/api/lanzi'];\n"),
            ("m.js", "  { id: 'lanzi', load: () => import('./lanzi/panel.js') },\n")]
    good = [(rel, text.encode("utf-8")) for rel, text in good]
    assert codename_offenders(good, lambda rel: dict(good)[rel].decode()) == []
    bad = [("x.py", 'title = "lanzi"\n'),
           ("y.py", '"""内网网关模块（lanzi/gateway.py）。"""\n'),
           ("z.py", 'log = logging.getLogger("lanzi.bot")   # 行尾注释\n'),
           ("c.py", "# lanzi 域不在时 None\n"),                 # 整行注释里写了也算
           ("j.js", "// 这是 lanzi 域的面板\n"),
           ("v.js", "const k = 'lanzi'; // 行尾注释\n"),
           ("u.js", "const id = 'lanzi';\n")]
    bad = [(rel, text.encode("utf-8")) for rel, text in bad]
    got = codename_offenders(bad, lambda rel: dict(bad)[rel].decode())
    assert [f for f, _n, _s in got] == ["x.py", "y.py", "z.py", "c.py", "j.js", "v.js", "u.js"], got


# ---- 7. 打包入口与接线 ----

def _pack_bat_text():
    raw = open(os.path.join(ROOT, "打包.bat"), "rb").read()
    assert b"\r\r\n" not in raw and raw.count(b"\n") == raw.count(b"\r\n"), "打包.bat 必须是纯 CRLF"
    return raw.decode("gbk")


def _bat_code(block):
    """批处理块去掉 rem / :: 注释行。「命令在位」的断言必须对着它做：一行
    `rem  用法：call :check_msvc` 就能把「子程序被调用过」的断言蒙过去。"""
    return "\r\n".join(l for l in block.split("\r\n")
                       if not (l.lstrip().lower().startswith(("rem ", "rem\t", "::"))
                               or l.strip().lower() == "rem"))


def test_pack_bat_has_the_public_edition_branch():
    """打包.bat 选 3：走正式包的加密管线（MSVC 检查 → 后端 → selftest → electron-builder →
    asar 守卫），设 FC_EDITION=public，输出到 _public 目录，不发布、不出资源包、不开调试开关。
    MSVC 检查是正式包与对外版共用的子程序（不复制一份）。"""
    txt = _pack_bat_text()
    code = _bat_code(txt)
    assert 'if /i "%~1"=="/public" set "MODE=3"' in code
    assert 'if "%MODE%"=="3" goto step_python' in code and 'if "%MODE%"=="3" goto body_public' in code
    assert "3 = 对外发布版本" in txt and "请输入 1、2 或 3 后回车" in txt
    i_rel = txt.index(":body_release\r\n")
    i_dbg = txt.index(":body_debug\r\n")
    # :check_msvc 作为标签只出现一次，`call :check_msvc` 另有两次——按行首找标签
    i_pub = txt.index(":body_public\r\n")
    i_msvc = re.search(r"(?m)^:check_msvc\r?$", txt).start()
    i_setup = txt.index(":build_setup\r\n")
    assert i_rel < i_dbg < i_pub < i_msvc < i_setup, "对外版分支必须在调试分支之后（既有守卫按 release→debug 取块）"
    rel_block, pub_block, msvc_block = txt[i_rel:i_dbg], txt[i_pub:i_msvc], txt[i_msvc:i_setup]
    rel_code, pub_code = _bat_code(rel_block), _bat_code(pub_block)
    # 每种包开头先摆正两个开关：本脚本不 setlocal，上一个包（或用户自己 set 过的）留在
    # 环境里的值会被这一个包继承——发行版 / 明文开关错了，打出来的就是另一种包
    for name, blk, keep in (("正式包", rel_code, None), ("调试包", _bat_code(txt[i_dbg:i_pub]), "HG_NO_ENCRYPT"),
                            ("对外版", pub_code, "FC_EDITION")):
        for var in ("FC_EDITION", "HG_NO_ENCRYPT"):
            if var == keep:
                continue                      # 自己要用的那个由本分支设
            assert 'set "%s="' % var in blk, "%s 分支没有清掉上一个包留下的 %s" % (name, var)
    # 对外版分支（命令在位：对着去注释后的代码查）
    assert 'set "FC_EDITION=public"' in pub_code
    assert "call :check_msvc" in pub_code
    assert pub_code.index("[1/2]") < pub_code.index("--selftest") < pub_code.index("[2/2]")
    for must in (r'"dist\前端控制台_public\前端控制台\前端控制台.exe" --selftest',
                 r'if not exist "dist\前端控制台_public\前端控制台\selftest_result.txt"',
                 'findstr /C:"selftest FAIL"', 'findstr /C:"selftest PASS"',
                 'call :build_setup electron_setup_public "--config electron-builder.public.json"',
                 r"call :check_asar dist\electron_setup_public\win-unpacked\resources\app.asar"):
        assert must in pub_code, "对外版分支缺：%r" % must
    for must_not in ("--publish", "HG_NO_ENCRYPT=1", "body_release"):
        assert must_not not in pub_code, "对外版分支不该有：%s" % must_not
    # 正式包：MSVC 检查改为调用共用子程序，自己不再留一份
    assert "call :check_msvc" in rel_code and "cl.exe" not in rel_code
    assert rel_code.index("[1/3]") < rel_code.index("--selftest") < rel_code.index("[2/3]")
    assert "--publish" in rel_code, "正式包的发布步骤不许被顺手改掉"
    # 共用的 MSVC 子程序：内容还在
    assert "cl.exe" in msvc_block and "Windows Kits" in msvc_block and "vswhere.exe" in msvc_block
    # internal 目录守卫（托盘的内部功能扩展）：内部版 / 调试包的 asar 里必须在（1），对外版的
    # asar 里必须不在（0）；子程序本体按「在 / 不在」两种结果各自分支
    dbg_block = txt[i_dbg:i_pub]
    for block, out_tmp, mode in ((rel_code, "fc_asar_int.txt", "1"), (_bat_code(dbg_block), "fc_asar_int_dbg.txt", "1"),
                                 (pub_code, "fc_asar_int_public.txt", "0")):
        line = 'call :check_tray_internal dist\\'
        assert line in block, "%s 分支没有调 internal 目录守卫" % out_tmp
        call = block[block.index(line):].split("\r\n", 1)[0]
        assert call.endswith(" " + mode) and out_tmp in call and "app.asar" in call, call
        assert block[block.index(call) + len(call):].startswith("\r\nif errorlevel 1 exit /b 1"), (
            "internal 目录守卫的调用之后必须紧跟 if errorlevel 1 exit /b 1：%r" % call)
    i_int = txt.index(":check_tray_internal\r\n")
    int_code = _bat_code(txt[i_int:])
    assert "tray-extra.js" in int_code and "npx asar list" in int_code
    assert 'if "%~3"=="1" (' in int_code and "else (" in int_code
    assert "FC_INT_HIT=%errorlevel%" in int_code
    assert int_code.count("exit /b 1") == 2 and int_code.rstrip().endswith("exit /b 0")
    # 每个分支 / 子程序都以返回收尾：块内最后一个 exit /b 之后只许跟注释与空行——否则
    # （比如子程序忘了写返回）会一路落进下一个分支 / 子程序
    for name, blk in (("正式包", rel_block), ("调试包", dbg_block), ("对外版", pub_block), ("MSVC 检查", msvc_block)):
        block = _bat_code(blk)
        assert "exit /b" in block, "%s 分支里没有 exit /b" % name
        last, tail = block[block.rindex("exit /b"):].split("\r\n", 1)
        assert last == "exit /b 0", "%s 分支的最后一个返回不是 exit /b 0：%r" % (name, last)
        strays = [l for l in tail.split("\r\n") if l.strip()]
        assert not strays, "%s 分支最后一个 exit /b 之后还有命令（会落进下一个分支）：%r" % (name, strays)
    labels = [m.start() for m in re.finditer(
        r"(?m)^:(body_release|body_debug|body_public|check_msvc|build_setup|check_asar|check_tray_internal)\r?$", txt)]
    assert len(labels) == 7, "标签数不对（重复标签 / 多了没登记的子程序）：%d" % len(labels)
    for a, b in zip(labels, labels[1:] + [len(txt)]):
        assert "exit /b" in txt[a:b], "从 %s 起到下一个标签之前没有 exit /b" % txt[a:a + 20].strip()


def test_public_electron_config_mirrors_the_debug_one():
    """对外版的壳构建配置：与调试版那份只差输出目录、后端来源、安装包文件名，以及 files
    清单里少一条 internal/**（内部功能模块的源码，对外版不进包）——appId、产品名、NSIS
    选项、extraResources 过滤项完全一致（与内部版同一套安装行为）。预演里查的壳源码
    清单就是这两份配置的 files（通配展开），不是另抄一份。"""
    from tools import editions
    load = lambda rel: json.load(open(os.path.join(ROOT, "electron", rel), encoding="utf-8"))
    debug, public, formal = load("electron-builder.debug.json"), load("electron-builder.public.json"), load("package.json")["build"]
    assert public["directories"]["output"] == "../dist/electron_setup_public"
    assert public["extraResources"][0]["from"] == "../dist/前端控制台_public/前端控制台"
    assert public["extraResources"][0]["to"] == "backend"
    assert public["nsis"]["artifactName"] == "前端控制台对外版-Setup-${version}.exe"
    assert public["files"] == [f for f in debug["files"] if not f.startswith("internal/")]
    assert formal["files"] == debug["files"], "正式包与调试包的壳源码清单必须一致"
    assert "internal/**" in debug["files"], "内部版的壳清单必须带 internal/**（托盘的内部功能扩展）"
    a, b = json.loads(json.dumps(debug)), json.loads(json.dumps(public))
    for d in (a, b):
        d["files"], d["directories"]["output"] = None, None
        d["extraResources"][0].pop("from")
        d["nsis"].pop("artifactName")
    assert a == b
    # 预演按配置展开壳源码：对外版一个 internal/ 下的文件都没有；内部版带 internal/tray-extra.js
    pub_names = [rel for rel, _ in editions.shell_files(ROOT, "public")]
    int_names = [rel for rel, _ in editions.shell_files(ROOT, "internal")]
    # package.json 不在 files 清单里但总会进 asar：两份清单都无条件带上它
    assert pub_names == sorted(public["files"] + ["package.json"]) == sorted(set(pub_names))
    assert int_names == sorted(set(int_names)) and "package.json" in int_names
    assert {n for n in int_names if n.startswith("internal/")} == {"internal/tray-extra.js"}
    assert set(pub_names) <= set(int_names)
    main_js = _read(os.path.join(ROOT, "electron", "main.js"))
    assert "require('./internal/tray-extra.js')" in main_js and "fs.existsSync(" in main_js[
        main_js.index("const trayExtra"):main_js.index("require('./internal/tray-extra.js')")], (
        "main.js 必须先判 internal/tray-extra.js 在不在再 require（对外版没有那个文件）")
    extra = _read(os.path.join(ROOT, "electron", "internal", "tray-extra.js"))
    assert "module.exports = { jobs, tooltip, menu }" in extra
    assert "/api/lanzi" not in main_js, "内部功能的接口地址不许写在壳的主文件里（归 internal/）"


def test_build_py_wires_the_edition_switch():
    """build.py：发行版拼错即停、对外版与调试开关互斥、按本版源集合核对 pyd、摆包跳过裁剪域、
    清理与标识守卫只在对外版跑；标识守卫零容忍（命中即停，没有登记表）。结构性断言
    （build.py 导入期有副作用，不导入）。"""
    code = "\n".join(l for l in _read(os.path.join(ROOT, "src", "build.py")).splitlines()
                     if not l.lstrip().startswith("#"))
    for must in ("from tools import editions", "editions.current()",
                 "verify_staged(_src_dir, edition_py_sources())",
                 'skip_dirs=tuple(editions.spec()["trim_domains"])',
                 "editions.trim_readme(_f.read())", "_trim_edition_paths(app_dir)",
                 "_check_internal_markers(app_dir)", "shutil.rmtree(p)",
                 "hits = editions.marker_hits(editions.package_items(app_dir))",
                 "if hits:", "raise SystemExit("):
        assert must in code, "build.py 缺：%r" % must
    assert "residual_violations" not in code and "KNOWN_RESIDUAL" not in code, (
        "真包守卫必须零容忍——不许按登记表放行")
    lines = code.splitlines()
    for call in ("_trim_edition_paths(app_dir)", "_check_internal_markers(app_dir)"):
        # 按整行精确找调用：只有定义（def …）不算接线
        hits = [k for k, l in enumerate(lines) if l.strip() == call]
        assert hits, "build.py 里找不到调用行 %r（只有函数定义不算）" % call
        for i in hits:
            assert lines[i - 1].strip() == "if public:", "%s 必须只在对外版跑" % call
    hits = [k for k, l in enumerate(lines) if "_probs = verify_staged(_src_dir, edition_py_sources())" in l]
    assert hits, "build.py 里找不到 verify_staged(_src_dir, edition_py_sources()) 的调用"
    for i in hits:
        assert lines[i - 1].strip() == "_src_dir = os.path.join(app_dir, \"_internal\", \"src\")"
