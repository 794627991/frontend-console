# -*- coding: utf-8 -*-
"""前端 JS 工具链的自检（a644；全盘模块化阶段 3.4 重写）。

这套工具链管前端的静态质量：ESLint 门禁 + 模块图分析器 + 清单生成器 + node
单元测试。本测保证「工具本身没坏」，而不是去测前端业务逻辑（那在 tests/js/*.test.mjs）。

全盘模块化之后（2026-12-03）工具链的分工：
  analyze-modules.mjs      模块图分析器（AST 级），守卫与下面各工具的数据源
  gen-regress.mjs          回归受控入口 web/js/regress.js 的生成器
  js_script_manifest.py    loaded / modules / orphans 三份清单（分析器结果的快照）
  js_dep_graph.py          tests/js/dep-graph.json（import 图快照）
  js_collect_globals.py    tests/js/app-globals.json（window 上合法的工程属性）
  check_graph.py           依赖图门禁（L0 的 M09）
  eslint_gate.py           ESLint 基线门禁

钉住：
1. 清单与磁盘一致（快照过期 = 有人在源码改了结构却没重跑工具）
2. ESLint 配置能真的拦住未定义引用与给 import 绑定赋值（变异验证，不是空跑）
3. 回归入口 regress.js 与回归名单一致；名单里没有失效脚本的取用；回归脚本对界面
   函数的裸名取用（classic 时代的写法）一个都不漏——没导出的会被点名报错（沙箱变异）
4. node 单元测试全绿，且 tests/js/*.test.mjs 磁盘清单与登记名单一致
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
needs_node = pytest.mark.skipif(not HAS_NODE, reason="本机没有 node")


def _tools(name):
    """按文件加载 tools/<name>.py（tools 不是包）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _node(args, env=None):
    e = dict(os.environ)
    e.pop("FC_FE_ROOT", None)
    e.pop("FC_FE_EXTRA_GLOBALS", None)
    if env:
        e.update(env)
    return subprocess.run(["node"] + args, cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300, env=e)


# ---------------------------------------------------------------------
# 1. 清单与磁盘一致
# ---------------------------------------------------------------------

@needs_node
def test_script_manifest_lists_match_disk():
    """入库的清单是分析器结果的快照——与重新算出的逐字节一致（有人改了结构没重跑
    工具就会红）；index.html 的引用与孤儿情况用算出的数据断言。

    用工具的 --check（只比对、不写文件）。原来直接调 main() 重新生成再比较：清单
    过期时测试是红了，但磁盘上的清单同时被悄悄改成新内容，下次跑就绿——过期只红
    一次（2026-12-03 对抗审计 D）。

    只读入库的清单（modules.txt）。loaded / orphans 不入库（.gitignore 忽略）——改成
    --check 后这里一度还在直接读 tests/js/loaded.txt，本机一直有那份产物所以全绿，
    干净检出上必红（2026-12-03 提交前核对忽略项时发现）。"""
    jsm = _tools("js_script_manifest")
    out = os.path.join(ROOT, "tests", "js")
    assert "modules.txt" in jsm.TRACKED, "入库的 modules.txt 没被比对"
    before = {n: open(os.path.join(out, n), "rb").read() for n in jsm.TRACKED}
    stale, data = jsm.check()
    assert stale == [], "tests/js/%s 过期了，重新生成：python tools/js_script_manifest.py" % " ".join(stale)
    assert {n: open(os.path.join(out, n), "rb").read() for n in before} == before, "check() 改写了清单"
    loaded = data["loaded"]
    assert loaded == ["js/workerbase.js", "js/main.js"], loaded       # 单入口 + 一个同步 classic
    for n in loaded:                                                  # 引用的脚本必须都存在
        assert os.path.isfile(os.path.join(ROOT, "web", n)), "index.html 引用了不存在的 %s" % n
    modules = before["modules.txt"].decode("utf-8").split()
    assert len(modules) >= 80 and "js/main.js" in modules
    assert "js/workerbase.js" not in modules                          # classic 不按 ESM 解析
    assert data["orphans"] == [], "磁盘上有谁都不引的 js"
    # 退役的 CLI 版 Claude 文件不许回来（2026-12-01 用户令）
    assert "js/claude.js" not in modules and not os.path.isfile(os.path.join(ROOT, "web", "js", "claude.js"))


@needs_node
def test_script_manifest_check_holds_on_a_clean_checkout(tmp_path):
    """清单守卫在干净检出上必须成立：那里没有 tests/js/loaded.txt 与 orphans.txt
    （.gitignore 忽略的本地产物），只有入库的 modules.txt。

    2026-12-03 提交前核对忽略项时发现：--check 改成不写文件之后，它仍把那两份不入库
    的产物当快照比对，测试也直接读——本机一直有，全量全绿；干净检出必红。
    对照：同一个目录里把 modules.txt 改旧，check 必须点名它（证明上面不是空转）。"""
    jsm = _tools("js_script_manifest")
    # TRACKED 里的每一份都得真的入库，否则干净检出上就没有它
    if shutil.which("git"):
        p = subprocess.run(["git", "ls-files", "--", "tests/js"], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        on_git = {os.path.basename(x) for x in p.stdout.split() if x.endswith(".txt")}
        assert set(jsm.TRACKED) <= on_git, \
            "TRACKED 里有没入库的清单（干净检出上不存在，check 必红）：%s" % \
            sorted(set(jsm.TRACKED) - on_git)
    good = {n: open(os.path.join(ROOT, "tests", "js", n), "rb").read() for n in jsm.TRACKED}
    old_out = jsm.OUT
    try:
        for n in jsm.TRACKED:                 # 只带入库的清单：另两份产物不存在
            (tmp_path / n).write_bytes(good[n])
        jsm.OUT = str(tmp_path)
        stale, _data = jsm.check()
        assert stale == [], stale
        for n in jsm.TRACKED:                 # 对照：入库的清单改旧
            (tmp_path / n).write_bytes(b"js/not-there.js\n")
        stale, _data = jsm.check()
        assert stale == list(jsm.TRACKED), stale
    finally:
        jsm.OUT = old_out


@needs_node
def test_dep_graph_snapshot_matches_disk():
    """tests/js/dep-graph.json 是 import 图的快照，与重新生成的结果一致。"""
    jdg = _tools("js_dep_graph")
    with open(jdg.OUT, encoding="utf-8") as f:
        disk = json.load(f)
    assert jdg.build() == disk, "tests/js/dep-graph.json 过期了：python tools/js_dep_graph.py"
    assert len(disk["files"]) >= 80 and disk["entry"] == ["js/main.js"]
    # 图是精确的 import 关系：扇出 = 静态 import 的目标数（含副作用 import），
    # imports 只列具名 import 的名字，所以 imports 的键集 ⊆ 扇出
    for f, info in disk["files"].items():
        assert len(info["imports"]) <= disk["fanout"][f], f
        for target, names in info["imports"].items():
            assert names and all(n == "default" or n in disk["files"][target]["exports"]
                                 for n in names), (f, target, names)
    # 单入口形态的实质：入口直接 import 了 80+ 个模块（按原 index.html 的标签序）
    assert disk["fanout"]["js/main.js"] >= 80 and disk["fanin"].get("js/main.js", 0) == 0


@needs_node
def test_window_mount_list_is_minimal():
    """app-globals.json：正常运行时 window 上属于本工程的属性只有页面级全局与
    几处有名有姓的例外；没有任何模块导出经别的方式上 window。"""
    jcg = _tools("js_collect_globals")
    with open(jcg.OUT, encoding="utf-8") as f:
        disk = json.load(f)
    built = jcg.build()
    assert built == disk, "tests/js/app-globals.json 过期了：python tools/js_collect_globals.py"
    assert built["exports_leaked_to_window"] == []
    for name in ("__FC_BOOTED__", "MonacoEnvironment", "openSettingsPanel"):
        assert name in built["window_names"], "%s 是有意保留在 window 上的" % name
    # 原守卫点过名的跨文件函数：现在是模块导出，不在 window 上（只经回归入口挂回）
    for name in ("closeEditorTab", "openFileSmart", "apiPost", "refreshSessions"):
        assert name not in built["window_names"], "%s 不该再挂在 window 上" % name
    assert "closeEditorTab" in built["regress_only"] or "openFileSmart" in built["regress_only"]


# ---------------------------------------------------------------------
# 2. ESLint 门禁（变异验证）
# ---------------------------------------------------------------------

def _with_mutation(tmp_path, target_rel, extra):
    """在**沙箱副本**上往目标文件尾追加一段代码，跑 ESLint 门禁，返回新增的 error。
    不就地改真实源码（原来备份到同目录再还原）：并行会话、构建、同一时刻的另一个
    工具调用都可能读到改坏的那份。eslint 入口与配置用本工程的，被扫的 web/js 指向副本。"""
    sb = tmp_path / "sb"
    shutil.copytree(os.path.join(ROOT, "web", "js"), sb / "web" / "js")
    with open(sb / target_rel, "a", encoding="utf-8") as f:
        f.write("\n" + extra + "\n")
    return _tools("eslint_gate").new_errors(str(sb))[0]


@pytest.mark.skipif(not HAS_NODE_TOOLING,
                    reason="未跑 npm install（node_modules 不存在）")
def test_eslint_gate_blocks_undefined_reference(tmp_path):
    """门禁必须真的能拦住新增的未定义引用（不是空跑）。"""
    new = _with_mutation(tmp_path, "web/js/core/util.js",
                         "function _gateProbe(){ return _definitelyNotDefined(1); }")
    assert [r for _f, _l, r, _m in new] == ["no-undef"] and "_definitelyNotDefined" in new[0][3], new[:5]


@pytest.mark.skipif(not HAS_NODE_TOOLING,
                    reason="未跑 npm install（node_modules 不存在）")
def test_eslint_gate_blocks_import_assign(tmp_path):
    """给 import 绑定赋值运行期抛 TypeError（ESM 的 import 绑定只读）——门禁要拦。
    变异用已导出的名字与未使用的形参名，保证命中的只会是 no-import-assign。"""
    new = _with_mutation(tmp_path, "web/js/core/a11y.js",
                         "import { esc as __gateProbe } from './util.js';\n"
                         "function _gateProbeFn(){ __gateProbe = 1; return __gateProbe; }")
    assert [r for _f, _l, r, _m in new] == ["no-import-assign"], new[:5]


@pytest.mark.skipif(not HAS_NODE_TOOLING,
                    reason="未跑 npm install（node_modules 不存在）")
def test_eslint_clean_against_baseline():
    """当前代码相对基线无新增 error。"""
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "eslint_gate.py")],
        cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---------------------------------------------------------------------
# 3. 回归受控入口
# ---------------------------------------------------------------------

@needs_node
def test_regress_entry_matches_names():
    """web/js/regress.js 是生成物：与「回归脚本取用 ∩ 模块导出名」一致。"""
    r = _node(["tools/js-tooling/run.mjs", "regress", "--check"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "与名单一致" in r.stdout


@needs_node
def test_regress_entry_check_goes_red_when_stale(tmp_path):
    """regress.js 被手改 / 过期时 --check 必须退出 1（否则上面那条是空转）。

    在沙箱副本上做，不就地改真实的 web/js/regress.js——并行会话与构建随时在读它
    （原来备份到同目录再还原，进程被强杀就留下改坏的那份）。"""
    sb = _regress_sandbox(tmp_path)
    assert _regress(sb).returncode == 0, "对照：没改坏的副本 --check 应通过"
    with open(sb / "web" / "js" / "regress.js", "a", encoding="utf-8") as f:
        f.write("\n// 手改痕迹\n")
    r = _regress(sb)
    assert r.returncode == 1, r.stdout
    assert "不一致" in r.stderr + r.stdout
    with open(sb / "web" / "js" / "regress.js", encoding="utf-8") as f:
        assert "手改痕迹" in f.read(), "--check 改写了 regress.js（它应当只比对）"


@needs_node
def test_regress_entry_excludes_retired_tools_and_keeps_the_essentials():
    """名单里有 L2/L3 真正取用的名字；已失效脚本（docstring 声明「已失效」）的
    取用不进名单——它们运行即退出，挂上去只是噪音。"""
    sys.path.insert(0, os.path.join(ROOT, "tests", "regression"))
    import boot_probe
    names = set(boot_probe.regress_names())
    for must in ("switchTab", "switchTo", "newChat", "closeEditorTab", "openFileSmart",
                 "VCS", "_HG", "_hgFlow", "connections",
                 # 裸名取用的那几个（2026-12-03 对抗审计 C：第一版名单只扫 `window.X` 字面，
                 # 它们漏在外面——回归页上是 undefined，VCS-4/5/6/7 从没打开过弹窗）
                 "_vcsHistOpen", "_vcsHistClose", "_vcsActivate",
                 "_vcsBranchDialog", "_vcsStashDialog", "_vcsTagsDialog"):
        assert must in names, "%s 不在回归名单里（L2/L3 取用它）" % must
    assert "renderAsst" not in names, "已失效的 render_audit 的取用不该进名单"
    assert boot_probe.regress_lazy() == {"_hgFlow", "_hgInput"}
    # Python 字典键 / 文件路径撞上的全小写短名不是取用，不许混进名单
    assert "shell" not in names and "esc" not in names


def _regress_sandbox(tmp_path):
    """回归名单生成器的全部输入的副本：web/js、web/index.html、tests/regression/*.py。
    pytest 身份下 tmp_path 落在工程内的 .temp（app_state 的测试自隔离钉的）。"""
    shutil.copytree(os.path.join(ROOT, "web", "js"), tmp_path / "web" / "js")
    shutil.copy2(os.path.join(ROOT, "web", "index.html"), tmp_path / "web" / "index.html")
    reg = tmp_path / "tests" / "regression"
    os.makedirs(reg)
    for f in os.listdir(os.path.join(ROOT, "tests", "regression")):
        if f.endswith(".py"):
            shutil.copy2(os.path.join(ROOT, "tests", "regression", f), reg / f)
    return tmp_path


def _regress(sb, check=True):
    """在沙箱根上跑生成器（FC_FE_ROOT 与分析器同一个变量）。"""
    return _node(["tools/js-tooling/run.mjs", "regress"] + (["--check"] if check else []),
                 env={"FC_FE_ROOT": str(sb)})


def _append_py(sb, name, code):
    with open(sb / "tests" / "regression" / name, "a", encoding="utf-8") as f:
        f.write("\n" + code + "\n")


@needs_node
def test_regress_bare_name_scan_goes_red_on_unexported_use(tmp_path):
    """回归脚本裸名取用了一个**没导出**的模块内函数——生成器必须点名报错。

    2026-12-03 对抗审计 C：第一版只扫 `window.X` 字面，test_l2_vcs.py 里
    `if(typeof _vcsHistOpen==='function')_vcsHistOpen()` 这种 classic 时代的裸名调用
    全漏了，回归页上它们是 undefined，VCS-7 的「快速开关历史弹窗 ×3 无残留」
    从没打开过弹窗却恒报 PASS。两种形态各验一次：直接写出的、经 Python 变量
    拼接进去的（VCS-4/5/6 的写法）。"""
    sb = _regress_sandbox(tmp_path)
    base = _regress(sb)
    assert base.returncode == 0, "沙箱基线不该红：" + base.stdout + base.stderr
    # 直接写出：typeof + 调用
    _append_py(sb, "test_l2_vcs.py",
               'pg.ev("(function(){if(typeof _vcsDlgClose===\'function\')_vcsDlgClose();return 1;})()")')
    r = _regress(sb)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "_vcsDlgClose" in r.stderr and "vcs-git-ops.js" in r.stderr, r.stderr
    assert "没导出" in r.stderr, r.stderr
    # 拼接：函数名是一个纯名字字符串，经 %s 进 JS
    _append_py(sb, "test_l2_vcs.py",
               'for cid, fn in [("X", "_vcsDiscardSelected", "x")]:\n'
               '    pg.ev("(function(){if(typeof %s===\'function\')%s();return 1;})()" % (fn, fn))')
    r = _regress(sb)
    assert r.returncode == 1 and "_vcsDiscardSelected" in r.stderr, r.stderr
    assert "_vcsDlgClose" in r.stderr, "两处漏报要一起列出"


@needs_node
def test_regress_bare_name_of_exported_enters_the_list(tmp_path):
    """裸名取用的是已导出的名字——它必须进名单（regress.js 跟着变，--check 报不一致）。"""
    sb = _regress_sandbox(tmp_path)
    assert _regress(sb).returncode == 0
    # typeof 形态
    _append_py(sb, "test_l2_extra.py",
               'pg.ev("(function(){if(typeof _vcsReloadLog===\'function\')_vcsReloadLog();return 1;})()")')
    r = _regress(sb)
    assert r.returncode == 1 and "不一致" in r.stderr and "_vcsReloadLog" in r.stderr, r.stderr
    # 属性访问形态（对象型导出）
    _append_py(sb, "test_l2_extra.py", 'pg.ev("VCS_OPS.branchDialog && 1")')
    r = _regress(sb)
    assert r.returncode == 1 and "VCS_OPS" in r.stderr, r.stderr
    # 重新生成后名单带上这两个，--check 复绿
    gen = _regress(sb, check=False)
    assert gen.returncode == 0, gen.stdout + gen.stderr
    text = (sb / "web" / "js" / "regress.js").read_text(encoding="utf-8")
    assert "'_vcsReloadLog'," in text and "'VCS_OPS'," in text
    assert _regress(sb).returncode == 0


@needs_node
def test_regress_docstring_is_not_a_use(tmp_path):
    """说明文字（docstring）里写到函数名不算取用——2026-12-03 给 L0 的一条门禁写了
    「extendTabKind('x', …) 的 x 都有 registerTabKind('x', …)」，两个注册表函数就
    混进了回归名单。作为表达式的三引号字符串（pg.ev(r\"\"\"…\"\"\")）照扫。"""
    sb = _regress_sandbox(tmp_path)
    assert _regress(sb).returncode == 0
    # 函数 docstring 里写一句带调用的说明
    p = sb / "tests" / "regression" / "test_l2_extra.py"
    src = p.read_text(encoding="utf-8")
    p.write_text(src + (
        '\n\ndef _probe():\n'
        '    """调用 extendTabKind(\'x\', \'viewer\', {}) 之前先 registerTabKind(\'x\', {})。"""\n'
        '    return 1\n'), encoding="utf-8")
    r = _regress(sb)
    assert r.returncode == 0, "docstring 里的函数名被当成了取用：" + r.stderr
    # 对照：同样的话作为表达式传给 pg.ev（r 三引号）——是真取用，要进名单
    _append_py(sb, "test_l2_extra.py",
               'pg.ev(r"""(function(){return typeof extendTabKind===\'function\';})()""")')
    r = _regress(sb)
    assert r.returncode == 1 and "不一致" in r.stderr and "extendTabKind" in r.stderr, r.stderr
    assert "registerTabKind" not in r.stderr, r.stderr


@needs_node
def test_regress_window_literal_in_docstring_is_not_a_use(tmp_path):
    """`window.X` 字面同样只在字符串字面量里找。2026-12-03 实锤：给冷启动探针的函数
    docstring 写了一句「`window.tabs` 就是带 id 的元素」，tabs（core/util.js 的导出）
    混进了回归名单——这一形态原来是对整份源码做正则，docstring 与 # 注释都算。"""
    sb = _regress_sandbox(tmp_path)
    assert _regress(sb).returncode == 0
    _append_py(sb, "test_l2_extra.py",
               '\n\ndef _probe():\n'
               '    """说明：带 id 的元素会自动成为 window.tabs 这种命名属性。"""\n'
               '    # 注释里的 window.tabs 同理\n'
               '    return 1\n')
    r = _regress(sb)
    assert r.returncode == 0, "docstring / 注释里的 window.X 被当成了取用：" + r.stderr
    # 对照：同样的写法放进真正发给页面的表达式里——是真取用，要进名单
    _append_py(sb, "test_l2_extra.py", 'pg.ev("typeof window.tabs")')
    r = _regress(sb)
    assert r.returncode == 1 and "不一致" in r.stderr and " tabs " in r.stderr, r.stderr


@needs_node
def test_regress_lowercase_weak_hit_only_warns(tmp_path):
    """全小写短名的弱形态命中（纯名字字符串）只提示、不进名单——回归脚本把页面
    求值结果按键名取值（x.get("esc")）不是取用界面函数；强形态（真调用）照样进名单。"""
    sb = _regress_sandbox(tmp_path)
    assert _regress(sb).returncode == 0
    _append_py(sb, "test_l2_extra.py", 'KIND = "esc"')
    r = _regress(sb)
    assert r.returncode == 0, "纯名字字符串的全小写命中不该阻断：" + r.stderr
    assert "esc" in r.stderr, "新出现的弱命中要在 stderr 提示（确认是误撞后登记 BARE_IGNORE）"
    _append_py(sb, "test_l2_extra.py", 'pg.ev("esc(\'<\')")')
    r = _regress(sb, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "'esc'," in (sb / "web" / "js" / "regress.js").read_text(encoding="utf-8"), \
        "全小写导出名的真调用没进名单"


# ---------------------------------------------------------------------
# 4. node 单元测试
# ---------------------------------------------------------------------

# node 单元测试文件清单（一个文件一次跑；tests/js/ 磁盘清单必须与它一致——
# 新增文件忘了登记会永久不跑，见 test_node_test_files_match_disk）
NODE_TEST_FILES = [
    "tests/js/log-viewer-scroll.test.mjs",
    # 2026-12-07 用户令「16进制要全16进制」：程序员计算器的整数求值链——裸字面量
    # 按当前模式的主进制解析，位运算语义一并钉住
    "tests/js/bit-calc-radix.test.mjs",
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
    # 处理）、指令总线的分派顺序、缓存命中的打开不回传、无窗控桥的页面不发旧窗控路由
    "tests/js/doc-dispatch.test.mjs",
    # 2026-11-30 评审：安装任务的跟随轮询器（一直没登记进这份清单——2026-12-01
    # 补上）；2026-12-05 小白化后同一文件还测首启自动准备的发起入口
    "tests/js/res-follow.test.mjs",
    # 2026-12-05 小白化（用户令：所有资源首启自动装）：自动准备状态卡的视图模型
    # 与「没装成的原因」的翻译（只翻译看不懂的英文异常原文）
    "tests/js/auto-prepare.test.mjs",
    # 小白化：「连接 AI」向导卡（防重复提交、跳过验证如实说、提醒只在真弹了之后才记）
    "tests/js/api-connect.test.mjs",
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
    # 2026-12-03 全盘模块化阶段 3：壳桥（web/js/core/shell.js）在无壳 / 有壳 /
    # preload 版本不匹配下的行为，与不吞错
    "tests/js/shell-bridge.test.mjs",
    # 2026-12-03 对抗审计 A：tab 类型注册表的运行期语义（求值先后无关、同 key
    # 合并、配对失败时扩展滞留——静态一侧由分析器的 tabKindExt 钉着）
    "tests/js/tab-registry.test.mjs",
    # 2026-12-06 多方案并存（用户令）：模型菜单哪一行是「当前」（同名模型好几家都有
    # 时看会话选的方案）、会话卡徽章何时预警、窗口标签
    "tests/js/model-menu.test.mjs",
    # 多方案并存：设置页方案卡的模型表——窗口写法认不认、默认模型落空取谁、
    # 哪一行有问题指不指得出来
    "tests/js/profile-models.test.mjs",
    # 2026-12-07 用户实锤「Bash 输出框的滚动条位置错乱」：渐隐滚动条挂在会滚动的锚点
    # （展开的工具卡卡体）里时，位置要把锚点自己的滚动量补回去
    "tests/js/fade-sb-anchor-scroll.test.mjs",
    # 2026-12-07 设置页方案卡「点方案名改名」：切换轮询不冲掉正在改名的输入框、
    # 模型表有没保存的修改时先问、方案名是个按钮（没有内联事件属性）
    "tests/js/profile-rename.test.mjs",
    # 2026-12-07 用户令「开着的侧边切回不消失，除非手动关闭」：分屏按会话记忆——
    # 清场前记下侧边的样子、切回后原样恢复（纯函数 + 两个接线函数体真跑 + AI
    # 浏览器的重建入口）
    "tests/js/side-memo.test.mjs",
    # 2026-12-07 用户实锤「点开的看图被 AI 浏览器挡住了」：舞台挂在主区域里（与会
    # 话页的弹层同一个层叠上下文），不挂 body
    "tests/js/aibr-stage-host.test.mjs",
    # 2026-12-07 最后审计：程序员计算器 HEX 模式的输入规则——括号 / 移位 / 取反
    # 键盘与点按键盘同一套（纯函数按键序列）、DEC 负数与超宽取补码、粘贴认 0b/0o、
    # 点按退格与正负号不看光标；接线段配假输入框真跑
    "tests/js/bit-calc-hex.test.mjs",
    # 2026-12-07 用户令「三角色不要，完全升级成 Agent Teams」：任务管理面板与标题行成员
    # tab 条的视图模型（纯函数 + 变异对照），分屏伪 tab 的四个接缝、左栏不列成员、
    # 切会话即刷、团队开关的确认与 force、轮询只在看得见时发；画布的拖或点配真的拖动器真跑
    "tests/js/team-panel.test.mjs",
    # 团队编队：岗位表编辑器的行视图、保存前的检查、收集（纯函数 + 变异对照），渲染层的
    # 转义逐处盯；读编队 → 编辑 → 保存、取消不写、打字不重画的接线读源码钉住
    "tests/js/team-roster.test.mjs",
    # 用户 @ 岗位（用户拍板「@ 就是给该角色发消息」）：@ 候选、发送分流的结果提示、负责人
    # 消息流里的两行（纯函数 + 变异对照）；投影行 → 消息行 → entries → 渲染、点击委托、
    # 发送分流的次序读源码钉住
    "tests/js/team-direct.test.mjs",
    # a734 审计整改：子代理模型面板问后端「按哪一家方案算」——还没发消息的新会话按它在
    # 模型菜单里预选的方案（纯函数真跑 + 变异对照；入口接线读源码钉住）
    "tests/js/subagent-panel.test.mjs",
    # 模型名与方案名的配对（建会话带哪个方案、新建会话保留上次选的方案）与子代理段头
    # 带模型名——纯函数真跑 + 变异对照；入口接线读源码钉住
    "tests/js/scheme-pairing.test.mjs",
    # 拖分屏分隔条：分隔条自己的事（宽度钳在 25%~75%、记忆只在松手时写、body 的样式类成对、
    # 前后发信号；切出来配真的拖动器真跑）与拖动期间 PPT 宿主宽度的冻结；主模块的调用、
    # 样式、宿主的记账读源码钉住
    "tests/js/split-drag.test.mjs",
    # 输入框的着色镜像层：决定文字排版的属性与输入框同出一条规则（各写各的，底色块就和
    # 文字错开）、岗位记号的底线是文字的装饰线；读真实样式表，每条带变异对照
    "tests/js/input-overlay.test.mjs",
    # md 预览：布局偏好记在后端（本地存储的端口一变就读不到；偏好晚到补套、用户手选优先，
    # 这段逻辑从 editor.js 切出来真跑）、只显示预览时预览占剩下的宽度并收得住（读真实样式）
    "tests/js/md-preview.test.mjs",
    # 会话投影落到界面的两个交接点：子代理终态帧就地建档（有真身直接回放、拿不到真身才
    # 标幻影走解析）与回合 hold 旗（增量帧、快照两条路）——从 v4bridge.js / subpane.js
    # 切出来真跑，每条带变异对照
    "tests/js/v4-bridge.test.mjs",
    # 指针拖动器（web/js/core/drag.js）：监听只在拖动期间存在、合帧、四条收尾路只收一次、
    # 死区与方向、销毁信号；默认动作拦在 mousedown 不拦 pointerdown；capture: false 与 movedPx。
    # 直接按 ES 模块加载真的它来测（helpers/load-web.mjs），不剪源码；每条关键行为带变异对照
    "tests/js/drag.test.mjs",
    # 纵向分隔条（core/splitter.js）：往上拖变高、钳制范围、onMove / onEnd 的时机、销毁信号
    "tests/js/splitter.test.mjs",
    # 标签页的销毁信号与出册（core/tabs.js 的 tabSignal / runTabDisposed / removeConn）：钩子先跑、
    # 信号后作废，关闭后不再发新信号，同一个连接只通知一次，出册之前一定通知过；从源码切出
    # 那一段真跑，带变异对照
    "tests/js/tab-signal.test.mjs",
    # 随宿主消失的定时器（core/timers.js）：信号作废即停 / 取消、已作废的不排、跑完不留监听
    "tests/js/timers.test.mjs",
    # 日志查看器接入生命周期三件套的接线：分隔条走公共封装（真跑，用的是真的分隔条与拖动器）、
    # 轮询器挂销毁信号（定时器换成假的观察）、关闭走统一通知且在移除 DOM 之前（读源码钉住）
    "tests/js/log-viewer-wiring.test.mjs",
    # 其余面板接入公共拖动器的接线：编辑器查找分栏、Markdown 分栏、串口搜索分栏、侧栏分隔条、
    # 后端日志浮动面板、TFTP 面板分隔条——各自的几何与判定切出来配真的拖动器真跑；四条关闭链
    # 怎么收口读源码钉住。每条关键行为带变异对照
    "tests/js/drag-wiring.test.mjs",
    # 周期性向后端要数据的公共轮询器（core/poll.js）：第一拍同步发、在途不叠、看门狗、可见才发、
    # 停与销毁信号、过期的那一拍不作数（乱序）、poke。直接加载真的它来测，定时器换成假的
    # （helpers/fake-clock.mjs）；每条保护带变异对照
    "tests/js/poll.test.mjs",
    # 会话页的周期请求（harness/hgpoll.js）与它的接线：五条各按各的间隔、页面藏着时不发、忙闲
    # 自愈只在该跑的时候发且过期不作数、关标签页全停（关一次开一次不叠加，带变异对照）；建页
    # 函数里只起一次且在连接入册之后读源码钉住，接线那一段切出来配上假的依赖真跑
    "tests/js/hg-poll.test.mjs",
    # 带序号的状态推进（core/seqstate.js）：快照落账、增量只在区间衔接时才落（断档转为不可信）、
    # 序号严格前进（重复与落后丢弃）、先落状态后走游标。直接加载真的它来测，每条规矩带变异对照
    "tests/js/seqstate.test.mjs",
    # 会话投影仓库（harness/v4store.js）接入公共件：帧落不落、断线重订阅带不带水位（三项条件：
    # 有代次、有游标、不在等快照）、冷启动垫片、命令对账的看门狗、强制重对齐。连接换成假的事件流、
    # 定时器换成假的来真跑，断言只用可观察的行为；每条关键行为带变异对照
    "tests/js/v4-store.test.mjs",
    # 会话页的派发管线（harness/reducer.js + store.js）：十二种现役事件各归约出什么、渲染调到谁、
    # 行游标怎么防重、没人派发的十一种类型与工具计数事件什么都不做、副作用当场执行不排动画帧。
    # 归约与派发用真的、渲染函数换成记录器来真跑；两条新断言带变异对照
    "tests/js/hg-dispatch.test.mjs",
    # 窗口控制（core/win-controls.js）：有壳时三钮走壳桥、壳推来的窗态与初态落到界面；没有壳的
    # 页面（AI 浏览器、网页标签里打开的工具界面）什么都不绑、不发请求；页面与样式里不许回潮旧
    # 形态的窗缘热区与最大化越界补偿，三钮与顶栏拖拽区只在壳形态下生效。纯副作用模块，直接
    # 加载真的它来测；每条关键行为带变异对照（先验模块确实重新执行过）
    "tests/js/win-controls.test.mjs",
    # 代次凭据的接入（editor/logs-modal.js、editor/notes-nav.js、harness/sessions.js、editor/log-viewer.js）：
    # 从真实源码切出那一段，配上可控的假请求真跑「乱序回来」——后发先到时界面是后发那趟的结果、
    # 先发那趟迟到不覆盖（成功与失败两个分支）、最新那趟失败照常提示；日志全文搜索另钉「只作废、
    # 不取号」（revoke()）：清空输入复位之后在途的那趟不动界面，过期的那趟不许顺手摘掉「搜索中」；
    # 每处带变异对照
    "tests/js/guard-wiring.test.mjs",
    # 补上的三处过期保护（net/proxy-usage.js 连点档位、tools/bit-calc-hash.js 连拖两个文件、harness/
    # skills.js 连点榜单标签）：从真实源码来被测的那一段（切出来、整模块去掉 import、或整个模块
    # 直接加载），配上可控的假请求真跑「乱序回来」——先发那趟迟到不覆盖（成功、算失败、请求异常
    # 三种回来）、最新那趟失败照常提示、一次回来再发下一次照常、标签页关了之后回来的不动界面；
    # 每处带变异对照。哈希面板模块依赖的 core/util.js 顶层碰界面，经 load-web.mjs 的 stubWeb
    # 换成替身
    "tests/js/guard-gaps.test.mjs",
    # 代次凭据的迁移——编辑器域（editor/editor.js 大纲渲染、file-tree.js 文件树定位、tree-search.js 文件树搜索）：
    # 从真实源码切出那一段真跑「乱序回来」，每处带变异对照。大纲渲染的成功结果、解析失败、标签页关了
    # 之后回来，这三种都要认凭据
    "tests/js/guard-editor.test.mjs",
    # 代次凭据的迁移——文档面板域（doc/view/core.js 文档查找、harness-pane.js 分屏文档标签）；查找结果
    # 回来后「等一帧再滚」的那一帧同样认凭据
    "tests/js/guard-doc.test.mjs",
    # 代次凭据的迁移——会话页域（chatctl.js 切模型、sessions.js 排队对账、registry.js 注册表取回、
    # teampanel.js 面板轮询、readonly.js 只读视图与抽屉）；每处带变异对照
    "tests/js/guard-harness.test.mjs",
    # 代次凭据的迁移——导航域（editor/nav.js）：跳转历史入栈；目录选择弹层里的「推荐分析」是独立函数
    # _scopeRecommend，直接调用它测「重新推荐在途时又点一次、全部清除、关闭弹层」，关闭那一段从弹层
    # 函数里切出来真跑；每处带变异对照
    "tests/js/guard-nav.test.mjs",
    # 代次凭据的迁移——网页控件（net/web-panel.js 阅读模式取正文）：凭据之外叠「阅读态还在不在」，
    # 并绑标签页的销毁信号（标签页关了之后回来不写）
    "tests/js/guard-net.test.mjs",
    # 代次凭据的迁移——版本面板（vcs/vcs-panel.js）的四套号：提交历史弹窗取数（关窗只作废）、提交详情
    # （凭据建在弹窗对象上，之外叠「选中的还是不是它」与「窗口还是不是这个」）、日志回补（与弹窗取数
    # 互斥）、改动扫描（每条链取号，写操作成功与切工程只作废，之外叠工程根）；带变异对照
    "tests/js/guard-vcs.test.mjs",
    # 代次凭据的迁移——后端日志面板（core/backend-log.js）：拉日志的那一趟属于哪一次「会话」（关闭再
    # 打开、点了清空都换一次）；面板搭界面那一段没法单独跑，清空按钮的两处换会话按形态认；带变异对照
    "tests/js/guard-backend-log.test.mjs",
    # 代次凭据的迁移——设置页外部依赖分区（sys/settings.js）：分区每重建一次换一代，安装进度的界面回调与
    # 接回进行中任务是两个模块级函数（依赖经上下文对象传入），同一代里交出去的几套都有效；带变异对照
    "tests/js/guard-settings.test.mjs",
    # 会话页域四处补「异步回来认过期 / 在途挡住」：建会话的请求在途时共用同一趟（chatctl.js）、@ 下拉
    # 同一个 @ 上连着敲先发的后到不许盖掉后发的（input-fx.js）、附件还在上传时按了回车等它传完再发
    # （input-fx.js + chatctl.js）、技能详情连点两个与等详情时回了首页（skills.js）；每处带变异对照
    "tests/js/guard-harness-gaps.test.mjs",
    # 编辑器域四处补「异步回来认过期 / 在途没挡住」：打开方式弹窗第二次打开之后点关闭键这一趟也要有始有终
    # （editor.js）、十六进制查看器大文件搜索换词重搜先发的后到不许动界面、同词连按共用一趟不重复全扫、
    # 关搜索栏与标签页关了之后回来不动（hex-viewer.js）、转到定义与查找引用连着按两次先查的后到不许把
    # 编辑器带走（nav.js）；每处带变异对照
    "tests/js/guard-editor-gaps.test.mjs",
    # 三处「失败被当成成功 / 用户的东西无声丢失」：命令库加载失败不缓存、没加载成功不许保存、没存上不清输入
    # （term/cmd-lib.js）；文件服务改端口等起的结果回来再提示、起不来退回原值（net/tftp.js）；后端拒了建会话
    # 时话与附件放回输入卡、并发失败接在后面、行首 @ 等后端判定的这会儿再按回车不重复发（chatctl.js）；
    # 每处带变异对照
    "tests/js/gaps-failure-handling.test.mjs",
    # 代次凭据（core/guard.js）：新的一趟开始旧的那趟过期、只作废不取号（不发号、不是永久作废、
    # 取号才解除）、按代取（同一代里取到的都作数、作废即换代）、宿主销毁即全不作数（销毁前取的与
    # 销毁后取的都一样）、没取过凭据时什么都不作数、停了不可逆。直接加载真的它来测，每条规矩带
    # 变异对照
    "tests/js/guard.test.mjs",
    # 等渲染帧（core/raf.js）：下一帧跑一次、隔一帧跑一次、宿主销毁即撤销且之后不再排不再调、同一帧里
    # 排在前面的回调销毁了宿主也照拦、跑完不在信号上留监听；槽的合帧、取消、fn 里再排。帧函数换成假的，
    # 每条规矩带变异对照
    "tests/js/raf.test.mjs",
    # 等渲染帧的接入：挂在标签页连接上的十处原生排帧（core/tabs.js 切标签页、term/terminal-core.js 打开
    # 与窗口恢复、term/search.js 搜索栏、editor/log-viewer.js 激活、editor/editor.js 激活聚焦与 Markdown
    # 预览的三条同步）——帧到之前宿主销毁那一帧不做，没销毁时序不变；另钉日志回放面板（term/replay.js）
    # 等元信息 / 等定位时关了面板、回来不许再起帧链，连着打开两个日志先发的迟到不盖后发的；带对照
    "tests/js/raf-wiring.test.mjs",
    # 页面与 worker 进程的直连层（web/js/workerbase.js，页面头部的普通脚本）：worker 比页面晚就绪时
    # 轮询等到为止、之后请求恢复直连；未分离时不白等；问就绪的请求失败不算数；不归 worker 的请求
    # 不改写。定时器由测试推进；带变异对照
    "tests/js/worker-base.test.mjs",
    # 会话页顶栏的代理状态徽标（harness/shell.js）：worker 还没就绪时接口回 503，徽标标「启动中」
    # 并 2 秒后再问，不照着 503 的应答显示「未运行」；请求失败标「状态未知」、正常回答显示未运行；
    # 带变异对照
    "tests/js/proxy-badge.test.mjs",
    # 自绘滚动条的拇指拖动（core/scroll-thumb.js，底下是 dragable）：位移按轨道可拖范围换算成
    # 视图滚动量、范围为 0 不动、视图没了不发起、拖完解绑、宿主销毁即解绑、横竖两个方向；
    # 另钉会话页侧栏与终端滚动条接的是它。每条规矩带变异对照
    "tests/js/scroll-thumb.test.mjs",
    # 会话页五条轮询回来落地（harness/sessions.js 列表、harness/fx.js 会话上下文、harness/managers.js
    # 识图按钮）：过期的那一拍不落地、不重画、不写按钮，关了标签页回来不写；直接加载真的它们来测，
    # 每处带变异对照
    "tests/js/hg-poll-landing.test.mjs",
    # 日志回放面板（term/replay.js）：打开失败与关了面板不再停在「加载中…」、新日志的元信息没到手前
    # 不留上一份的时间轴、连着打开两个日志先发的迟到不盖后发的、分页回来认「还是不是这个日志、
    # 面板还开着没」、定位迟到不挪播放头。每条带变异对照
    "tests/js/replay-gaps.test.mjs",
    # 技能面板的技能库弹层（harness/skills.js）：定时续跑与在途结果认「弹层还开着没」——开着照常续跑、
    # 关了不再往下跑、关了再开或标签页关了之后不写、在途的「已安装」回来不补译；带变异对照
    "tests/js/skills-close.test.mjs",
    # 标签栏右上的「全部标签」按钮（core/tabs.js 的 checkOverflow）：两种模式下有标签就显示、数字是
    # 打开的标签数、数字没变不重写内容；它和旁边两个按钮的尺寸同出一条规则（读真实的样式表）
    "tests/js/tab-overflow.test.mjs",
    # 文档查看器的「全功能编辑」按钮（doc/office-viewer.js）：只给 OnlyOffice 真能编辑的格式，
    # 宏启用 / 模板 / 放映的变体不给；带变异对照
    "tests/js/office-viewer-edit.test.mjs",
]


def test_node_test_files_match_disk():
    """磁盘上 tests/js/*.test.mjs 必须全部登记进 NODE_TEST_FILES（审计 P2）。"""
    import glob
    disk = sorted(os.path.basename(p) for p in
                  glob.glob(os.path.join(ROOT, "tests", "js", "*.test.mjs")))
    listed = sorted(os.path.basename(f) for f in NODE_TEST_FILES)
    assert listed == disk, "磁盘清单与登记名单不一致：多出 %r，缺少 %r" % (
        set(disk) - set(listed), set(listed) - set(disk))


@needs_node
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


# ---------------------------------------------------------------------
# 5. 恒真 import 守卫阻断（2026-12-03 分三批清零后防回潮）
# ---------------------------------------------------------------------

# 跳过条件是 HAS_NODE_TOOLING 而不是 needs_node（2026-12-03 审计 P3）：guards 跟
# analyze / regress 一样要跑分析器，分析器依赖 tools/js-tooling 的 node_modules
# （espree / eslint-scope / globals）。沙箱实证——把工具链拷到没有 node_modules 的
# 目录里跑 `guards --check`，退出码 1（Cannot find package 'globals'），按
# needs_node 写会在没装依赖的机器上红。

@pytest.mark.skipif(not HAS_NODE_TOOLING,
                    reason="未跑 npm install（node_modules 不存在）")
def test_dead_guards_zero_and_check_passes():
    """全仓恒真 import 守卫已清零，--check 必须退出 0。"""
    r = _node(["tools/js-tooling/run.mjs", "guards", "--check"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PASS" in r.stdout
    j = _node(["tools/js-tooling/run.mjs", "guards", "--json"])
    assert j.returncode == 0 and json.loads(j.stdout) == [], j.stdout


@pytest.mark.skipif(not HAS_NODE_TOOLING,
                    reason="未跑 npm install（node_modules 不存在）")
def test_dead_guards_check_blocks_regression_and_spares_let(tmp_path):
    """变异自检（沙箱副本，不碰真实源码）：
    1. 对 function / const 导出写 typeof / ! 守卫 → --check 必须退出 1 并列出两处
    2. 对 let 导出（如 state.js 的 _hgFlow）写 ! / typeof 判空 → 属于真判空，不误报"""
    sb = tmp_path / "sb"
    shutil.copytree(os.path.join(ROOT, "web", "js"), sb / "web" / "js")
    shutil.copy2(os.path.join(ROOT, "web", "index.html"), sb / "web" / "index.html")
    env = {"FC_FE_ROOT": str(sb)}
    base = _node(["tools/js-tooling/run.mjs", "guards", "--check"], env=env)
    assert base.returncode == 0, "沙箱基线不该红：" + base.stdout + base.stderr

    # 1) 注入两条死守卫：esc（function）+ ICO16（const）
    target = sb / "web" / "js" / "harness" / "readonly.js"
    orig = target.read_text(encoding="utf-8")
    target.write_text(
        orig + "\nfunction _dgProbeDead() { return (typeof esc === 'function') && !ICO16; }\n",
        encoding="utf-8")
    r_chk = _node(["tools/js-tooling/run.mjs", "guards", "--check"], env=env)
    assert r_chk.returncode == 1, "死守卫回潮未被 --check 拦下：" + r_chk.stdout
    r_json = _node(["tools/js-tooling/run.mjs", "guards", "--json"], env=env)
    hits = {(o["name"], o["form"]) for o in json.loads(r_json.stdout)}
    assert ("esc", "typeof === function") in hits and ("ICO16", "!X") in hits, hits

    # 2) 对照：还原后给 let 导出 _hgFlow 写判空——必须放行（2026-12-03 识别器修正回归）
    target.write_text(
        orig + "\nfunction _dgProbeLet() { return !_hgFlow || typeof _hgFlow === 'undefined'; }\n",
        encoding="utf-8")
    r_let = _node(["tools/js-tooling/run.mjs", "guards", "--check"], env=env)
    assert r_let.returncode == 0, "let 真判空被误报成死守卫：" + r_let.stdout + r_let.stderr

