# -*- coding: utf-8 -*-
"""前端依赖图守卫（全盘模块化阶段 3.4）——原「跨文件函数必须挂 window」守卫的后继。

背景（原守卫的由来，2026-12-01 用户实测「MCP 根本点不开」）：当时只有个别文件是
ES module，里面新加的函数没挂 window，别的文件裸调就 ReferenceError。那条规矩
（顶层函数被别的文件引用就必须 window.X =）随着全盘模块化作废——现在 web/js
全部是真 ES module、单入口 main.js，跨文件引用一律静态 import / export，模块
导出不再上 window。

同病的根因没变：**没有编译器，名字对不上要到运行期才炸**；而且那次的单测把
函数从源码里切出来放进 vm 执行，绕过了模块作用域。所以这条守卫在**真实模块图**
上做 AST 级体检——分析器是 tools/js-tooling/analyze-modules.mjs（与 ESLint 共用
同一份外部全局名单），Python 侧经 tools/js_graph 取它的 JSON，这里只钉基线。

钉住：
  · 图是完整的：index.html 只引一个入口；磁盘上的模块都从入口可达；每个 import
    的名字在目标文件真的导出了；没有悬空的说明符
  · 没有白名单外的自由引用（漏写 import / 拼错名字）、没有对未声明名字的写入、
    没有给 import 绑定赋值
  · 模块导出不再上 window（只剩有名有姓的几处例外）；业务代码不裸摸 window.fcShell；
    classic 时代的动态取用（_g('x') / window['x']）不回潮；也不读 window.<导出名>
  · 没有顶层 await（那次让整张图互相等待、入口永不求值且无异常）
  · core/ 不依赖业务域
  · 外部全局名单里没有工程自己的导出名
  · 域间环、文件级环不新增（基线只许缩小；缩小后要回来更新基线）。文件级环看
    **整个环**的域集合——只看首文件时别的域并进 harness 大环不会报

每一条都有变异自检（下方「变异自检」一节）：把 web/ 拷进工程内的沙箱、改坏一处，
确认分析器报对应类别。「空结果必须自检」——分析器要是瞎了，上面所有断言都是空转。
主守卫的判定另有一条元测试：对改坏的沙箱它必须抛（2026-12-03 对抗审计 D：把主守卫
的断言改成恒真，全套照样全绿）。
"""
import functools
import glob
import importlib.util
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
TOOLS = os.path.join(ROOT, "tools")
REG = os.path.join(ROOT, "tests", "regression")
for _p in (TOOLS, REG):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import js_graph  # noqa: E402

needs_node = pytest.mark.skipif(not js_graph.available(), reason="本机没有 node")


def _l0():
    """加载 L0 静态门禁模块（不收集它的 test_*；环基线判定的三处之一在那里）。"""
    spec = importlib.util.spec_from_file_location("_l0_static_for_cycle_guard",
                                                  os.path.join(REG, "test_l0_static.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_scan_is_not_empty():
    """空转自检（tests/test_guard_meta.py 会把 WEB 指到不存在的目录，这条必须红）。

    当前 web/js 下 107 个 .js；下限取 80——前端搬目录后先跑这一条，否则分析器
    扫不到文件时「零问题 = 通过」。"""
    n = len(glob.glob(os.path.join(WEB, "js", "**", "*.js"), recursive=True))
    assert n >= 80, "web/js 下只扫到 %d 个 .js —— 路径可能搬走了，依赖图守卫会空转" % n


_analyze = functools.lru_cache(maxsize=1)(lambda: js_graph.analyze())
DOMAIN_CYCLES_BASELINE = js_graph.DOMAIN_CYCLES_BASELINE
_fmt = js_graph.fmt_problems


# =====================================================================
# 主守卫：真实模块图
# =====================================================================

def assert_graph_clean(r):
    """主守卫的判定本体：一次模块图体检必须 ok、零问题、硬性类别清单与分析器一致。

    抽成可对**任何**分析结果调用的纯函数——下面的元测试拿改坏的沙箱调它，必须
    抛。2026-12-03 对抗审计 D：判定写在 test_* 函数体里时，把断言改成恒真全套照样
    全绿，没有任何测试会发现。"""
    assert r["ok"] is True, "模块图体检未通过：\n" + _fmt(r["problems"])
    assert not r["problems"], _fmt(r["problems"])
    # 分析器认定的硬性问题类别——新增类别时不许悄悄不查
    assert set(r["hard"]) == js_graph.HARD_PROBLEMS, r["hard"]


@needs_node
def test_module_graph_has_no_structural_problems():
    assert_graph_clean(_analyze())


@needs_node
def test_single_entry_and_everything_reachable():
    r = _analyze()
    assert r["entry"] == ["js/main.js"], "index.html 的 type=\"module\" 标签应只有入口 main.js：%r" % r["entry"]
    assert r["classicTags"] == ["js/workerbase.js"], \
        "index.html 里 web/js 的同步 classic 标签应只有 workerbase：%r" % r["classicTags"]
    assert r["files"] >= 80 and r["reachable"] == r["files"], \
        "磁盘上 %d 个模块，从入口可达 %d 个" % (r["files"], r["reachable"])
    assert r["skipped"] == ["js/workerbase.js"]


@needs_node
def test_core_does_not_import_business_domains():
    r = _analyze()
    assert set(r["domainEdges"].get("core", {})) <= {"core"}, \
        "core/ 依赖了业务域：%r" % r["domainEdges"].get("core")


@needs_node
def test_domain_cycles_do_not_grow():
    got = js_graph.cycles_of(_analyze())
    assert got == DOMAIN_CYCLES_BASELINE, (
        "域间环变了：多出 %r，少了 %r（消掉一组环是好事——回来把基线收紧）"
        % (sorted(map(sorted, got - DOMAIN_CYCLES_BASELINE)),
           sorted(map(sorted, DOMAIN_CYCLES_BASELINE - got))))


FILE_CYCLE_BASELINE = (
    frozenset((
        "js/harness/chips.js", "js/harness/flow/convhost.js",
        "js/harness/fx.js", "js/harness/panel.js", "js/harness/registry.js",
        "js/harness/sessions.js", "js/harness/subpane.js", "js/harness/teampanel.js", "js/harness/v4main.js",
        "js/harness/v4paint.js",
    )),
    frozenset(("js/harness/chatctl.js", "js/harness/main.js", "js/harness/shell.js")),
)


def assert_file_cycles_only_harness(r):
    """文件级环基线的判定本体（test_* 版本与元测试共用）。

    文件级环是强连通分量。只在 harness 域里；分几簇、每簇有谁钉在 FILE_CYCLE_BASELINE 里——只许缩小
    （簇变小、拆开、消失都要回来收紧基线），不许变大、不许把两簇并回去、不许多出新的。
    看整个环的域集合与全部成员。2026-12-03 对抗审计 D：原来只看 `domain`——排序后
    首文件的域——harness 之后的域的文件并进 harness 大环，首文件还是 harness，
    test_module_exports / L0 M10 / check_graph 三处全绿；成员还会被截到 12 个。"""
    cyc = r["fileCycles"]
    for c in cyc:
        assert js_graph.cycle_domains(c) == {"harness"}, \
            "文件级环越出 harness：环涉及域 %s，混进来的成员 %s" % (
                sorted(js_graph.cycle_domains(c)), js_graph.foreign_cycle_members(c))
        assert c["files"] and len(c["files"]) == c["size"], \
            "环成员没有完整列出（%d 个 / size %d）" % (len(c["files"]), c["size"])
        assert all(f.startswith("js/harness/") for f in c["files"]), c["files"]
    # 簇数与每一簇的大小都要对上基线：少了、变小了是好事——回来把基线收紧；多了、变大了都不行
    got = sorted((frozenset(c["files"]) for c in cyc), key=len, reverse=True)
    sizes = [len(x) for x in got]
    assert sizes == [len(b) for b in FILE_CYCLE_BASELINE], (
        "文件级环变了：现在是 %s 个文件的一簇，基线是 %s（拆开、变小、消失要回来收紧 FILE_CYCLE_BASELINE；"
        "多出新的、并回去都不行）：%s" % (sizes, [len(b) for b in FILE_CYCLE_BASELINE],
                                   json.dumps(sorted(map(sorted, got)), ensure_ascii=False)))
    for x, b in zip(got, FILE_CYCLE_BASELINE):
        assert x <= b, "文件级环多出基线之外的成员 %s：%s" % (sorted(x - b), sorted(x))


@needs_node
def test_file_cycles_only_the_harness_cluster():
    """文件级环只许 harness 域内部那一簇（它本来就是稠密互调的一组）。

    doc/view/index.js ↔ pdf.js 那个环是转 ES module 时引入的（pdf.js 一条从诞生起
    就执行不到的兜底分支回依赖入口），已删；别的域再出现文件级环都要解释。"""
    assert_file_cycles_only_harness(_analyze())


@needs_node
def test_external_globals_list_is_consistent_with_real_references():
    """外部全局名单（eslint.config.mjs 的 EXTERNAL）与实际引用一致。

    · 不许混进工程自己的导出名（externalShadow，上面主守卫已要求为空）；
    · 名单里不该留没人引用的死条目——名单越长，漏写 import 越容易从 no-undef
      眼皮下溜过去。"""
    r = _analyze()
    assert r["problems"].get("externalShadow") in (None, []), r["problems"]["externalShadow"]
    assert r["externalUnused"] == [], "外部名单里有没被任何模块引用的条目：%r" % r["externalUnused"]


@needs_node
def test_mcp_popup_functions_are_imported():
    """直接钉住当年出事的那两个名字（2026-12-01「MCP 根本点不开」）。

    规矩变了、教训没变：跨文件用的名字必须真 export、真 import。import 与导出
    两件事用**模块图数据**断言（不是在源码里找子串——注释里写一行也能骗过子串）；
    调用点另查一次源码。"""
    r = _analyze()
    need = {"mcpPoll", "mcpPopOpen", "mcpStateRefresh"}
    got = set(r["graph"]["js/harness/main.js"]["imports"].get("js/harness/mcp-pop.js", []))
    assert need <= got, "harness/main.js 从 mcp-pop.js 实际 import 到的是 %r，缺 %r" % (sorted(got), sorted(need - got))
    exp = set(r["graph"]["js/harness/mcp-pop.js"]["exports"])
    assert need <= exp, "mcp-pop.js 的导出里缺 %r：%r" % (sorted(need - exp), sorted(exp))
    main = open(os.path.join(WEB, "js", "harness", "main.js"), encoding="utf-8").read()
    assert "mcp: (el) => mcpPopOpen(el)," in main, "交给 composerMount 的那张表里没有 MCP 弹层"
    # 子串断言挡不住回潮：`window.mcpPopOpen(e.currentTarget);` 也包含上面那个子串
    # （2026-12-03 对抗审计 D，M14——HEAD 版钉的是完整语句，改写成子串反而更弱）。
    # 这里显式钉反向；AST 层由 windowExportRef（读 window.<导出名>）拦
    assert "window.mcpPopOpen" not in main and "window.mcpStateRefresh" not in main, \
        "MCP 弹层的入口回潮成了 window.mcpPopOpen——模块导出不上 window"


@needs_node
def test_known_shape_export_objects_have_no_misspelled_members():
    """导出对象的方法名不许拼错：`ResPanel.installX(…)`、`FC_UPDATE.mountX(…)` 运行期才
    TypeError，此前全链路全绿（2026-12-03 对抗审计 D，M20 / M20c）——对象字面量的方法名
    与 import 名同病，import 名有 missingExport 兜着，对象成员什么都没有。

    分析器只查「形状已知」的导出对象：对象字面量、键全静态、只有一处整体赋值、
    没有任何地方往上面挂成员。本工程「定义后再补成员」很常见（DocView 的分屏方法
    是分屏模块加载后补的），这类对象静态看不出最终形状，不查——所以这一类有残余
    盲区（经别名 / 变量动态挂成员的查不到），钉的是当前为零 + 检查范围不空。"""
    r = _analyze()
    assert not r["problems"].get("memberRefs"), _fmt(r["problems"])
    ms = r["memberShapes"]
    assert len(ms["known"]) >= 10 and ms["accessChecked"] >= 50, "检查范围空了：%r" % (ms["accessChecked"],)
    for k in ("js/res/resources.js::ResPanel", "js/sys/updater-ui.js::FC_UPDATE", "js/net/downloads.js::DL",
              "js/harness/ai-browser.js::AI_BR", "js/harness/v4main.js::V4Main"):
        assert k in ms["known"], "形状已知的导出对象 %s 退出了检查范围（有人往它上面挂成员了？确认是有意的）" % k
    assert "js/doc/view/index.js::DocView" in ms["open"], "DocView 的分屏方法是后补的，应归入不封闭的一类"


@needs_node
def test_mutation_misspelled_member_of_a_known_shape_object_is_reported(sandbox):
    """把导出对象的方法名拼错（审计 D 的 M20 / M20c）→ memberRefs 必须点名；
    两条对照证明它不是见着成员就报。"""
    base = js_graph.analyze(str(sandbox.parent))
    ms = base["memberShapes"]
    assert {"js/res/resources.js::ResPanel", "js/sys/updater-ui.js::FC_UPDATE"} <= set(ms["known"]), ms["known"]
    assert ms["accessChecked"] >= 50 and not base["problems"].get("memberRefs"), _fmt(base["problems"])
    assert "js/doc/view/index.js::DocView" in ms["open"]
    # 设置页拆分区后：安装/升级调用点分别在 res-ctl 与 misc-ctl 控制器里
    settings = sandbox / "js" / "sys" / "settings-res-ctl.js"
    misc = sandbox / "js" / "sys" / "settings-misc-ctl.js"
    _rewrite(settings, "ResPanel.install(Object.assign(", "ResPanel.installX(Object.assign(")
    _rewrite(misc, "FC_UPDATE.mount($p('upResult'),", "FC_UPDATE.mountX($p('upResult'),")
    got = {(x[0], x[2]) for x in js_graph.analyze(str(sandbox.parent))["problems"].get("memberRefs", [])}
    assert {("js/sys/settings-res-ctl.js", "ResPanel.installX"), ("js/sys/settings-misc-ctl.js", "FC_UPDATE.mountX")} <= got, got
    # 对照一：不封闭的对象（分屏方法加载后补）不查——它的最终形状静态看不出
    _append(sandbox, "sys/settings.js", "import { DocView as __DocViewProbe } from '../doc/view/index.js';\n"
               "console.log(typeof __DocViewProbe.noSuchMemberAtAll);")
    p = js_graph.analyze(str(sandbox.parent))["problems"]
    assert not any("DocView.noSuchMemberAtAll" in x[2] for x in p.get("memberRefs", [])), _fmt(p)
    # 对照二：形状已知的对象一旦有人往上面挂成员，就退出检查范围（连同上面的 installX）
    _append(sandbox, "sys/settings-res-ctl.js", "ResPanel.addedLater = () => 1;")
    r = js_graph.analyze(str(sandbox.parent))
    assert "js/res/resources.js::ResPanel" in r["memberShapes"]["open"], r["memberShapes"]["open"]
    assert not any(x[2].startswith("ResPanel.") for x in r["problems"].get("memberRefs", [])), _fmt(r["problems"])
    assert any(x[2] == "FC_UPDATE.mountX" for x in r["problems"].get("memberRefs", []))


@needs_node
def test_regex_and_ast_window_whitelists_agree():
    """L0 M01 是纯正则的兜底层（node 不可用时也跑），名单与分析器各抄一份——两份
    必须一致：分析器放行了、正则名单里没有的名字，M01 会误报；M01 豁免文件
    （workerbase / regress.js）必须恰好是分析器不当作模块的两类文件。
    顺带钉住页面级全局名单是 AST 取的顶层声明：index.html 里 IIFE 的局部变量
    （now / el / wkOk / uiOk）不再是「页面级全局」（2026-12-03 对抗审计 D）。"""
    r = _analyze()
    l0 = _l0()
    ast_names = {n for f, names in r["allowedWindowWrites"].items() if f != "js/regress.js" for n in names}
    assert ast_names, "分析器没有报出任何被放行的 window 写入——加强后它漏掉了全部合法写入？"
    assert l0.M01_WINDOW_OK == ast_names, (
        "L0 M01 的正则名单 %r 与分析器放行的写入 %r 不一致" % (sorted(l0.M01_WINDOW_OK), sorted(ast_names)))
    assert l0.M01_SKIP_FILES == {"workerbase.js", "regress.js"} and r["skipped"] == ["js/workerbase.js"]
    for page in ("__FC_REGRESSION", "__fcHardReload", "_HG_VER", "__HG_WORKER__"):
        assert page in r["pageGlobals"], "%s 是 index.html 内联脚本顶层定义的页面级全局" % page
    for local in ("uiOk", "wkOk", "now", "el", "tryExit", "t0"):
        assert local not in r["pageGlobals"], "%s 是 index.html 内联脚本 IIFE 里的局部变量，不是页面级全局" % local


# =====================================================================
# 变异自检：把 web/ 拷进工程内沙箱、改坏一处，分析器必须报
# =====================================================================

@pytest.fixture
def sandbox(tmp_path):
    """web/js + web/index.html 的副本。pytest 身份下 tmp_path 落在工程内的 .temp
    （app_state 的测试自隔离钉的），不碰 C 盘、不碰真实源码。"""
    web = tmp_path / "web"
    shutil.copytree(os.path.join(WEB, "js"), web / "js")
    shutil.copy2(os.path.join(WEB, "index.html"), web / "index.html")
    return web


def _append(web, rel, code):
    with open(web / "js" / rel, "a", encoding="utf-8") as f:
        f.write("\n" + code + "\n")


def _rewrite(p, old, new):
    """把文件里的第一处 old 改成 new；找不到就明说（定位文本变了，变异没施加上）。"""
    src = p.read_text(encoding="utf-8")
    assert old in src, "%s 里找不到要改坏的文本 %r" % (p, old)
    p.write_text(src.replace(old, new, 1), encoding="utf-8")


@needs_node
def test_mutation_cocktail_is_reported(sandbox):
    """一次分析同时报出十类问题（都堆在 core/a11y.js 与 core/util.js 上）。

    修了其中一类却让它变成空转（比如遍历错作用域——import 写入检测的第一版就是这样，
    恒报 0），这条会红。"""
    # core/a11y.js：本来是零导入零导出的叶子，往它身上堆坏代码
    _append(sandbox, "core/a11y.js", "\n".join([
        "console.log(__noSuchNameAtAll);",                       # freeRefs
        "__anotherUndeclared = 1;",                              # implicitWrites
        "import { esc as __escProbe } from './util.js';",        # （给下一行一个 import 绑定）
        "__escProbe = 1;",                                       # importWrites
        "window.__probeMount = () => 1;",                        # windowWrites
        "console.log(window.fcShell);",                          # fcShellRefs
        "console.log(window['__probeDyn']);",                    # dynRefs
        "await Promise.resolve(1);",                              # topLevelAwait
        "import './no-such-file.js';",                           # dangling
        "import '../term/terminal-core.js';",                    # coreLeaks
    ]))
    # core/util.js：删掉一个被几十个文件 import 的导出 → missingExport
    _rewrite(sandbox / "js" / "core" / "util.js", "export { esc, showBanner,", "export { showBanner,")
    # 磁盘上多一个谁都不引的模块 → orphan
    (sandbox / "js" / "orphan-probe.js").write_text("export const x = 1;\n", encoding="utf-8")
    # index.html 多引一个入口 → indexEntry
    _rewrite(sandbox / "index.html", "</body>",
             '<script type="module" src="web/js/core/a11y.js"></script></body>')

    p = js_graph.analyze(str(sandbox.parent))["problems"]

    def hit(kind, pred):
        return [x for x in p.get(kind, []) if pred(x)]
    assert hit("freeRefs", lambda x: x[0] == "js/core/a11y.js" and "__noSuchNameAtAll" in x[1]), _fmt(p)
    assert hit("implicitWrites", lambda x: x[0] == "js/core/a11y.js" and x[1] == "__anotherUndeclared"), _fmt(p)
    assert hit("importWrites", lambda x: x[0] == "js/core/a11y.js" and x[1] == "__escProbe"), _fmt(p)
    assert hit("windowWrites", lambda x: x[0] == "js/core/a11y.js" and x[2] == "__probeMount"), _fmt(p)
    assert hit("fcShellRefs", lambda x: x[0] == "js/core/a11y.js"), _fmt(p)
    assert hit("dynRefs", lambda x: x[0] == "js/core/a11y.js" and "__probeDyn" in x[2]), _fmt(p)
    assert hit("topLevelAwait", lambda x: x[0] == "js/core/a11y.js"), _fmt(p)
    assert hit("dangling", lambda x: x == ["js/core/a11y.js", "./no-such-file.js"]), _fmt(p)
    assert hit("coreLeaks", lambda x: x == ["js/core/a11y.js", "js/term/terminal-core.js"]), _fmt(p)
    assert p.get("missingExport") and all(x[2] == "js/core/util.js" and x[1] == "esc" for x in p["missingExport"]), _fmt(p)
    assert hit("orphan", lambda x: x == ["js/orphan-probe.js"]), _fmt(p)
    assert p.get("indexEntry") and "实际 2" in p["indexEntry"][0][0] and "js/core/a11y.js" in p["indexEntry"][0][0], _fmt(p)


@needs_node
def test_mutation_legacy_dynamic_accessor_is_reported(sandbox):
    """`_g('x')`（classic 时代的全局取用器）回来 → dynRefs；
    回归受控入口 regress.js 自己按名字挂 window，是唯一例外（不许被误报）。"""
    _append(sandbox, "harness/legacy-probe.js", "console.log(_g('esc'));")
    p = js_graph.analyze(str(sandbox.parent))["problems"]
    assert [x for x in p.get("dynRefs", []) if x[0] == "js/harness/legacy-probe.js"], _fmt(p)
    assert not [x for x in p.get("dynRefs", []) if x[0] == "js/regress.js"], _fmt(p)


@needs_node
def test_mutation_external_list_carrying_an_export_name_is_reported():
    """往外部名单里塞一个工程导出名（等于把「漏写 import」合法化）→ externalShadow。

    不拷沙箱：名单经环境变量追加，源码不动。"""
    p = js_graph.analyze(extra_globals="esc")["problems"]
    assert p.get("externalShadow") == [["esc"]], _fmt(p)


@needs_node
def test_mutation_orphan_tab_kind_extension_is_reported(sandbox):
    """tab 类型扩展点：extendTabKind('x', …) 的 x 没有宿主的 registerTabKind → tabKindExt。

    宿主没登记时扩展永远滞留在 core/tabs.js 的 _pendingExt 里、tabKindApi 取到
    null、打开那类文件时抛 TypeError——此前没有任何测试会报（2026-12-03 对抗
    审计 A）。两个方向各验一次：
      · 新增一个没有宿主的扩展；
      · 把 editor.js 循环清单（`for (const _k of […]) registerTabKind(_k, …)`）里的
        'hex' 删掉——hex 的宿主登记只来自那个循环，删掉后必须报。只看字面量的
        工具看不到循环变量，这一条证明清单真的被展开了。"""
    # 对照：两侧清单都收到了（扩展 5 个，宿主含循环清单展开出的 8 个编辑器族），配对无问题
    base = js_graph.analyze(str(sandbox.parent))
    assert base["tabKinds"]["extended"] == ["bindiff", "diff", "editor", "hex", "log"], base["tabKinds"]
    assert set(base["tabKinds"]["hosted"]) >= {
        "hex", "diff", "bindiff", "office", "vcs", "proxy", "bitcalc", "lanzi"}, base["tabKinds"]
    assert not base["problems"].get("tabKindExt"), _fmt(base["problems"])

    _append(sandbox, "editor/hex-viewer.js", "extendTabKind('zzz', 'viewer', {});")
    p = js_graph.analyze(str(sandbox.parent))["problems"]
    assert any(x[0] == "js/editor/hex-viewer.js" and "zzz" in x[2] for x in p.get("tabKindExt", [])), _fmt(p)

    _rewrite(sandbox / "js" / "editor" / "editor.js",
             "for (const _k of ['hex', 'diff', 'bindiff',", "for (const _k of ['diff', 'bindiff',")
    p = js_graph.analyze(str(sandbox.parent))["problems"]
    assert any("'hex'" in x[2] for x in p.get("tabKindExt", [])), _fmt(p)


@needs_node
def test_mutation_new_domain_cycle_is_reported(sandbox):
    """让 res 与 vcs 互相 import → 域间环多出一组。"""
    _append(sandbox, "res/resources.js", "import '../vcs/vcs-panel.js';")
    _append(sandbox, "vcs/vcs-panel.js", "import '../res/resources.js';")
    got = js_graph.cycles_of(js_graph.analyze(str(sandbox.parent)))
    assert frozenset(("res", "vcs")) in got and got != DOMAIN_CYCLES_BASELINE, \
        "新增的 res ↔ vcs 环没被报出来：%r" % sorted(map(sorted, got))


@needs_node
def test_mutation_new_file_cycle_is_reported(sandbox):
    """两个互相 import 的新模块（经入口可达）→ 文件级环多一个，且不在 harness。"""
    (sandbox / "js" / "tools").mkdir(exist_ok=True)
    (sandbox / "js" / "tools" / "loop-a.js").write_text(
        "import './loop-b.js';\nexport const a = 1;\n", encoding="utf-8")
    (sandbox / "js" / "tools" / "loop-b.js").write_text(
        "import { a } from './loop-a.js';\nexport const b = a;\n", encoding="utf-8")
    _append(sandbox, "main.js", "import './tools/loop-a.js';")
    cyc = js_graph.analyze(str(sandbox.parent))["fileCycles"]
    extra = [c for c in cyc if js_graph.cycle_domains(c) != {"harness"}]
    assert len(cyc) == len(FILE_CYCLE_BASELINE) + 1 and len(extra) == 1 and set(extra[0]["files"]) == {
        "js/tools/loop-a.js", "js/tools/loop-b.js"}, json.dumps(cyc, ensure_ascii=False)


@needs_node
def test_mutation_two_harness_clusters_merging_back_is_reported(sandbox):
    """harness 里两簇并回一簇（哪个文件开始回依赖另一簇里的模块就会这样）→ 必须报。
    现实中的形态：会话清单的模块又开始直接调列表那一头的入口（会话清单 → 会话页的入口 → 侧栏 →
    删除 / 改名 → 又回到会话清单，一路把两簇之间的文件也兜进来）。"""
    _append(sandbox, "harness/sessions.js", "import './chatctl.js';")
    r = js_graph.analyze(str(sandbox.parent))
    cyc = r["fileCycles"]
    assert all(js_graph.cycle_domains(c) == {"harness"} for c in cyc), "这个变异不该把环带出 harness"
    assert len(cyc) == 1, json.dumps(cyc, ensure_ascii=False)[:300]
    assert {"js/harness/sessions.js", "js/harness/chatctl.js"} <= set(cyc[0]["files"]), "两簇各自的成员没有并到一起"
    assert len(cyc[0]["files"]) > max(len(b) for b in FILE_CYCLE_BASELINE), "并回去之后应比基线里最大的一簇还大"
    with pytest.raises(AssertionError, match="文件级环变了"):
        assert_file_cycles_only_harness(r)
    # 对照：只看「越出 harness」的两处（L0 M10、check_graph）对这种并回去不报——所以这一条守卫要在这儿
    _d, _files = _l0()._cycle_extra(r)[1:]
    assert not _d and not _files


@needs_node
def test_mutation_foreign_file_joining_the_harness_cycle_is_reported(sandbox):
    """外域的文件并进 harness 大环 → 三处判定都必须报（2026-12-03 对抗审计 D）。

    让 net/proxy-panel.js import harness/chatctl.js（大环成员），再让 harness/main.js
    import proxy-panel——于是 main → proxy-panel → chatctl → main 成环，大环多了
    一个 net 的文件（现实中不用人手制造：哪个域的文件开始回依赖 harness 大环里的
    模块就会这样）。环的**首文件**还是 harness 的——旧判定（只看 `domain`）正是被
    这种形态骗过的；现在要看整个环的域集合。同时验证 test_module_exports /
    L0 M10 / check_graph 三处用的是同一个判定。"""
    _append(sandbox, "net/proxy-panel.js", "import '../harness/chatctl.js';")
    _append(sandbox, "harness/main.js", "import '../net/proxy-panel.js';")
    r = js_graph.analyze(str(sandbox.parent))
    big = [c for c in r["fileCycles"] if "js/harness/main.js" in c["files"]]
    assert len(big) == 1, r["fileCycles"]
    assert "js/net/proxy-panel.js" in big[0]["files"], "变异没有把 proxy-panel 并进大环：%r" % big[0]
    assert big[0]["domain"] == "harness", "这个变异的前提是首文件仍在 harness（旧判定看不到）"
    assert js_graph.cycle_domains(big[0]) == {"harness", "net"}, sorted(js_graph.cycle_domains(big[0]))

    # 对照：没改坏的沙箱里三处都通过
    clean = _analyze()
    assert_file_cycles_only_harness(clean)
    _d, _files = _l0()._cycle_extra(clean)[1:]
    assert not _d and not _files, (_d, _files)
    with pytest.raises(AssertionError, match="越出 harness"):
        assert_file_cycles_only_harness(r)

    l0 = _l0()
    got, extra_domains, extra_files = l0._cycle_extra(r)
    # 变异把 net 并进 harness 环：文件级环与它带来的域间环都该被报出
    assert len(extra_files) == 1 and [sorted(x) for x in extra_domains] == [["doc", "harness", "net"]], \
        (extra_domains, extra_files)

    import check_graph
    real = check_graph._build_graph
    try:
        check_graph._build_graph = lambda: r
        res = check_graph.run()
    finally:
        check_graph._build_graph = real
    kinds = [f["kind"] for f in res["fail"]]
    assert "file-cycle" in kinds and res["ok"] is False, res["fail"]
    assert not [f for f in check_graph.run()["fail"] if f["kind"] == "file-cycle"], \
        "真实工程上 check_graph 不该报文件级环"


@needs_node
def test_main_guard_judgement_goes_red_on_broken_sandbox(sandbox):
    """主守卫的判定本体对改坏的沙箱必须抛（2026-12-03 对抗审计 D：判定写在 test_*
    函数体里，被改成恒真后全套照样全绿——没有任何测试会发现）。

    先对干净副本调一次不抛（对照），再逐类改坏：每改坏一处，判定必须抛，且异常
    文案里点名那一类。"""
    assert_graph_clean(js_graph.analyze(str(sandbox.parent)))            # 对照：不抛
    for code, kind in (("window.__probeMount = () => 1;", "windowWrites"),
                       ("console.log(window.esc);", "windowExportRef"),
                       ("import { esc as __p } from './util.js'; function __f() { __p = 1; }", "importWrites"),
                       ("for await (const __x of []) {}", "topLevelAwait")):
        _append(sandbox, "core/a11y.js", code)
        with pytest.raises(AssertionError, match=kind) as ei:
            assert_graph_clean(js_graph.analyze(str(sandbox.parent)))
        assert kind in str(ei.value) and "模块图体检未通过" in str(ei.value), str(ei.value)[:300]


# 往全局对象上挂东西的形态：AST 层（分析器 windowWrites）与 L0 M01 的正则兜底层
# 拿同一批喂——两层必须看到同样的东西。第二项是期望报出的名字
_WRITE_FORMS = [
    ("globalThis.__w1 = 1;", "__w1", True),
    ("const __root = window; __root.__w2 = 2;", "__w2", True),                        # 一层别名
    ("const __rt = typeof window !== 'undefined' ? window : globalThis; __rt.__w3 = 3;", "__w3", True),
    ("Object.assign(window, { __w4: 4 });", "__w4", False),
    ("Object.assign(window, {}, { __w5: 5 });", "__w5", False),                        # 第二个源对象
    ("Object.defineProperty(window, '__w6', { value: 6 });", "__w6", False),
    ("Object.defineProperties(window, { __w7: { value: 7 } });", "__w7", False),
    ("Reflect.set(window, '__w8', 8);", "__w8", False),
    ("Reflect.defineProperty(window, '__w9', {});", "__w9", False),
    ("window['__w10'] = 10;", "__w10", False),                                        # 字面量下标
    ("const __k = '__w11'; window[__k] = 11;", "<动态键>", False),                    # 变量键
    ("const __nm = 'x'; Object.defineProperty(window, __nm, {});", "<动态键>", False),
    ("[window.__w12, window.__w13] = [12, 13];", "__w12", True),                     # 数组解构
    ("[window.__w12, window.__w13] = [12, 13];", "__w13", True),
    ("({ x: window.__w14 } = { x: 14 });", "__w14", True),                           # 对象解构
    ("function __f() { window.__w15 = 15; }", "__w15", True),                        # 函数体内
    ("window.__w16++;", "__w16", True),
    ("window.__w19 += 19;", "__w19", True),                                          # 复合赋值
    ("for (window.__w17 of [1]) {}", "__w17", True),                                 # for…of 的目标
    ("window.__w18 ??= 18;", "__w18", True),                                         # 逻辑赋值
    ("window.__FC_REGRESSION = 1;", "__FC_REGRESSION", True),                        # 页面级全局：模块也不许写
]
# 对照：这些都不是写全局对象，两层都不许报
_WRITE_HARMLESS = [
    "function __g(self, root) { self.localA = 1; root.localB = 2; }",        # 形参遮蔽
    "function __h() { var root = { x: 1 }; root.y = 2; return root; }",       # 局部变量
    "console.log(window._HG_VER, window.__HG_WORKER__);",                     # 读页面级全局合法
    "if (window.innerWidth === 0 || window.name == '') console.log(1);",      # 比较不是赋值
    "window.setTimeout(() => window.scrollTo(0, 0), 10);",                    # 调用方法不是写
    "window.location.hash = 'x';",                                            # 写的是 location 的属性
    "const __r = window.innerWidth >= 1 ? window.innerWidth : 0;",            # >= 不是写
]


@needs_node
def test_mutation_every_window_write_form_is_reported(sandbox):
    """往全局对象上挂东西的全部形态都必须报 windowWrites（2026-12-03 对抗审计 D：
    第一版只认 `window.X =` 与自增——globalThis / 别名 / Object.assign /
    Reflect.set / 变量键 / 解构全是绿的，只剩 `window.X =` 一种写法会被拦）。

    每条形态单独断言名字：报出「有 windowWrites」不够，要确认是这一行、这个名字。
    对照（不许误报）：局部变量 / 形参恰好叫 self、root 的不是全局对象。"""
    _append(sandbox, "core/a11y.js", "\n".join(code for code, _, _ in _WRITE_FORMS) + "\n" + "\n".join(_WRITE_HARMLESS))
    # regress.js 豁免的是「按名字挂回」（defineProperty），不是任意赋值
    _append(sandbox, "regress.js", "window['__probeSneak'] = 1;")
    p = js_graph.analyze(str(sandbox.parent))["problems"]
    got = [x[2] for x in p.get("windowWrites", []) if x[0] == "js/core/a11y.js"]
    for code, name, _named in _WRITE_FORMS:
        assert name in got, "这一形态没被报出来：%r（期望 windowWrites %r）\n%s" % (code, name, _fmt(p))
    for bad in ("localA", "localB", "y", "hash", "innerWidth", "name", "setTimeout", "scrollTo"):
        assert bad not in got, "把不是写全局对象的东西报了：%r\n%s" % (bad, _fmt(p))
    assert any(x[0] == "js/regress.js" and x[2] == "__probeSneak" for x in p.get("windowWrites", [])), _fmt(p)


def test_regex_backstop_sees_the_same_write_forms():
    """L0 M01 是 node 不可用时唯一的一道（纯正则）——同一批形态喂它的判定函数，
    每条都必须报，对照组一条都不许报。不需要 node。

    2026-12-03 对抗审计 D：原正则只认 `window.X =`，其余形态在 node 不可用时
    全部放行，而没有任何测试喂过它。"""
    l0 = _l0()
    for code, name, named in _WRITE_FORMS:
        bad = l0.m01_violations(l0._code(code), "probe.js")
        assert bad, "M01 的正则没看到这一形态：%r" % code
        # 属性赋值类要点名；库函数 / 变量键 / 字面量下标正则拿不稳名字，只报行
        if named:
            assert any(name in b for b in bad), "M01 报了别的东西（%r），没点名 %r" % (bad, name)
    assert l0.m01_violations(l0._code("\n".join(_WRITE_HARMLESS)), "probe.js") == [], \
        "M01 的正则把对照组成违规报了"
    # 合法的几处（白名单名字）在正则层同样放行
    for code in ("window.__FC_BOOTED__ = true;", "window.MonacoEnvironment = {};",
                 "const root = typeof window !== 'undefined' ? window : globalThis; root.V4P = {};"):
        assert l0.m01_violations(l0._code(code), "probe.js") == [], code


@needs_node
def test_mutation_scope_and_export_reads_are_reported(sandbox):
    """四类只在特定写法下出现的问题（2026-12-03 对抗审计 D，第一版全是绿的）：

      · 读 window.<导出名>（windowExportRef）：导出不上 window，读到的是 undefined；
      · 函数体内 / 解构 / 复合赋值 / for…of 给 import 绑定赋值（importWrites）：
        第一版只看模块顶层；
      · 顶层 `for await`（topLevelAwait）：第一版只认 await 表达式；
      · 动态 import 的命名空间上取不存在的成员（missingExport）。
    对照：读页面级全局、取真实存在的成员、import 语句在模块顶层之外的位置——
    都不许报。"""
    bad = [
        ("console.log(window.esc, globalThis.esc);", "windowExportRef"),
        ("import { esc as __ip } from './util.js';", None),
        ("function __g1() { __ip = 1; }", "importWrites"),
        ("[__ip] = [1];", "importWrites"),
        ("__ip += 1;", "importWrites"),
        ("for (__ip of [1]) {}", "importWrites"),
        ("({ x: __ip } = { x: 1 });", "importWrites"),
        ("for await (const __x of []) {}", "topLevelAwait"),
        ("import('./util.js').then((p) => console.log(p.noSuchExport));", "missingExport"),
    ]
    ok = "\n".join([
        "console.log(window._HG_VER, window.__HG_WFAM__);",                 # 页面级全局
        "import('./util.js').then((p) => console.log(p.esc));",              # 真实存在的成员
        "import { esc as __iq } from './util.js';",
        "function __g2(v) { const esc = v; esc.x = 1; }",                   # 局部同名，不是 import 绑定
    ])
    _append(sandbox, "core/a11y.js", "\n".join(code for code, _ in bad) + "\n" + ok)
    p = js_graph.analyze(str(sandbox.parent))["problems"]
    f = "js/core/a11y.js"

    def mine(kind):
        return [x for x in p.get(kind, []) if x[0] == f]
    assert len(mine("windowExportRef")) == 2 and all(x[2] == "esc" for x in mine("windowExportRef")), _fmt(p)
    assert len(mine("importWrites")) >= 5 and {x[1] for x in mine("importWrites")} == {"__ip"}, _fmt(p)
    assert mine("topLevelAwait"), _fmt(p)
    assert [x[1] for x in mine("missingExport")] == ["noSuchExport"] \
        and mine("missingExport")[0][2] == "js/core/util.js", _fmt(p)


@needs_node
def test_untouched_copy_is_clean(sandbox):
    """对照：沙箱里什么都不改坏时分析器同样 PASS——上面几条变红确实是因为改坏了，
    不是因为沙箱本身跑不起来。"""
    r = js_graph.analyze(str(sandbox.parent))
    assert r["ok"] is True and not r["problems"], _fmt(r["problems"])
    assert r["files"] == _analyze()["files"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
