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
# Node 内置模块与进仓库的那份转译器（tools/js-tooling/vendor/esbuild），没装 eslint 的机器上照跑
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
    # 入口直接 import 着一大批模块。这一条只是粗筛：真守单入口的是上面「入口只有 js/main.js 一个」和这里「入口没有被
    # 别人 import」两条，所以下限留得宽
    assert disk["fanout"]["js/main.js"] >= 60 and disk["fanin"].get("js/main.js", 0) == 0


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


_SNAPSHOT_OLD_S = 1000000000     # 沙箱里快照的时间安成一个很旧的值：被重写过，时间就不是它了


def _aged(path, content):
    """往沙箱里放一份快照，时间安成很旧的值——工具动没动它，看内容与时间两样。"""
    path.write_bytes(content)
    os.utime(str(path), (_SNAPSHOT_OLD_S, _SNAPSHOT_OLD_S))


def _untouched(path, content):
    return path.read_bytes() == content and path.stat().st_mtime_ns == _SNAPSHOT_OLD_S * 10 ** 9


def _diff_lines(said, mark):
    """差异里真正的内容行（减号 / 加号开头的），不算 --- / +++ 两个文件头。"""
    return [ln for ln in said.splitlines() if ln.startswith(mark) and not ln.startswith(mark * 3)]


@needs_node
def test_dep_graph_check_compares_without_writing(tmp_path, capsys, monkeypatch):
    """js_dep_graph.py --check 只比对、不写盘：快照与重新算出的逐字节一致就静默退出 0；过期打印
    差异退出 2，过期的那一份原样留着（守卫不改它看守的对象）；快照不在也算对不上。
    这个形参原先没人认：带着它来核对快照的人，跑一回快照就被重写一回。
    一致样本由分析器现算，不看入库的那一份——它过没过期是上面两条用例的事，这里只看比对与写盘。"""
    jdg = _tools("js_dep_graph")
    g = jdg.build()
    monkeypatch.setattr(jdg, "build", lambda: g)      # 下面各步只看比对与写盘，不再跑分析器
    good = jdg.render(g).encode("utf-8")
    out, old_out = tmp_path / "dep-graph.json", jdg.OUT
    try:
        jdg.OUT = str(out)
        _aged(out, good)
        assert jdg.main(["--check"]) == 0
        assert capsys.readouterr().out == "" and _untouched(out, good), "一致：不说话、不动文件"
        victim = sorted(g["files"])[len(g["files"]) // 2]
        stale = dict(g, fanin=dict(g["fanin"]), fanout=dict(g["fanout"]), files=dict(g["files"]))
        stale["fanin"][victim] += 1000                  # 扇入数不对
        for sect in ("fanout", "files"):                # 整个文件节点没了
            stale[sect].pop(victim)
        _aged(out, jdg.render(stale).encode("utf-8"))
        before = out.read_bytes()
        assert jdg.main(["--check"]) == 2
        said = capsys.readouterr().out
        assert "过期了" in said, said
        # 扇入数那一行新旧各一条，都点名这个文件：差异是真的 diff，不是一句「过期了」
        assert any(victim in ln for ln in _diff_lines(said, "-")) \
            and any(victim in ln for ln in _diff_lines(said, "+")), said
        assert _untouched(out, before), "过期的快照原样留着——--check 不许把它改成新内容"
        # 逐字节：只有换行符不同（混进了 CRLF）也算对不上，同样不动它
        _aged(out, good.replace(b"\n", b"\r\n"))
        crlf = out.read_bytes()
        assert jdg.main(["--check"]) == 2, "换行符不同也算对不上"
        assert "换行符" in capsys.readouterr().out
        assert _untouched(out, crlf), "--check 不许把它改成新内容"
        out.unlink()
        assert jdg.main(["--check"]) == 2, "快照不在：没法说它一致"
        assert "读不出来" in capsys.readouterr().out
        # 对照：不带 --check 才重写落盘
        _aged(out, before)
        assert jdg.main([]) == 0
        assert out.read_bytes() == good and not _untouched(out, before), "不带 --check 照旧重写"
    finally:
        jdg.OUT = old_out


@needs_node
def test_window_list_check_compares_without_writing(tmp_path, capsys, monkeypatch):
    """js_collect_globals.py --check 同上：只比对、不写盘，一致静默退出 0，过期打印差异退出 2
    且不动过期的那一份，清单不在也算对不上；不带 --check 照旧重写落盘。一致样本同样由分析器现算。"""
    jcg = _tools("js_collect_globals")
    data = jcg.build()
    monkeypatch.setattr(jcg, "build", lambda: data)
    good = jcg.render(data).encode("utf-8")
    out, old_out = tmp_path / "app-globals.json", jcg.OUT
    try:
        jcg.OUT = str(out)
        _aged(out, good)
        assert jcg.main(["--check"]) == 0
        assert capsys.readouterr().out == "" and _untouched(out, good), "一致：不说话、不动文件"
        stale = dict(data, page_globals=list(data["page_globals"]))
        gone = data["page_globals"][0]
        stale["page_globals"][0] = "staleName"          # 磁盘上记着一个页面上早就没了的名字
        _aged(out, jcg.render(stale).encode("utf-8"))
        before = out.read_bytes()
        assert jcg.main(["--check"]) == 2
        said = capsys.readouterr().out
        assert "过期了" in said, said
        assert any(gone in ln for ln in _diff_lines(said, "+")) \
            and any("staleName" in ln for ln in _diff_lines(said, "-")), said
        assert _untouched(out, before), "过期的清单原样留着——--check 不许把它改成新内容"
        # 逐字节：只有换行符不同（混进了 CRLF）也算对不上，同样不动它
        _aged(out, good.replace(b"\n", b"\r\n"))
        crlf = out.read_bytes()
        assert jcg.main(["--check"]) == 2, "换行符不同也算对不上"
        assert "换行符" in capsys.readouterr().out
        assert _untouched(out, crlf), "--check 不许把它改成新内容"
        out.unlink()
        assert jcg.main(["--check"]) == 2, "清单不在：没法说它一致"
        assert "读不出来" in capsys.readouterr().out
        # 对照：不带 --check 才重写落盘
        _aged(out, before)
        assert jcg.main([]) == 0
        assert out.read_bytes() == good and not _untouched(out, before), "不带 --check 照旧重写"
    finally:
        jcg.OUT = old_out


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
    # 侧栏 / 文件树 / 文件操作层 / 日志库弹窗 / 感知面板的装配、组件结构与接线
    "tests/js/batch3-react.test.mjs",
    "tests/js/log-viewer-scroll.test.mjs",
    # 日志查看器控制器行为、组件 SSR 结构与 buildLogViewer 装配
    "tests/js/log-viewer-react.test.mjs",
    # 2026-12-07 用户令「16进制要全16进制」：程序员计算器的整数求值链——裸字面量
    # 按当前模式的主进制解析，位运算语义一并钉住
    "tests/js/bit-calc-radix.test.mjs",
    # 程序员计算器控制器纯函数与行为、组件结构与 buildBitCalcTab 装配
    "tests/js/bit-calc-react.test.mjs",
    # 传输与下载（net/tftp、net/downloads）的纯函数、控制器行为、组件 SSR 结构与事件接线
    "tests/js/net-react.test.mjs",
    # 内置网页（net/web-panel）的纯函数、WebPane 组件 SSR 结构与事件接线、控制器快照/收藏自愈/地址提交
    "tests/js/web-panel-react.test.mjs",
    # 代理与方案（net/proxy-*、sys/api-connect*、sys/profile-models*）的纯函数、控制器行为、
    # 组件 SSR 结构与事件接线、装配（buildProxyTab / mountConnectWizard / mountProfileModels）
    "tests/js/proxy-react.test.mjs",
    # 更新与资源（sys/updater-*、res/resources-*、res/auto-prepare-*）的纯函数、控制器行为、
    # 组件 SSR 结构与事件接线
    "tests/js/res-react.test.mjs",
    # 终端共用 SSE（term/terminal-core.js 的单条 /api/stream 流）：多开连接只建一条、帧按 port 分发、
    # 断流重连与关连接收尾、旧流迟到错误不动新流、旧连接的迟到帧按连接代次丢弃（带变异对照）
    "tests/js/term-stream.test.mjs",
    # 终端域的接线（term/sidebar.jsx 的关闭入口 / 行数回写 / 行快照 / 四条建连，terminal-core.js 的建终端收尾与
    # xterm 按键处理）：关流登记一定撤销、行数回到原值时文本纠正、目录名转义、连接代次透传、BREAK 吞键（带变异对照）
    "tests/js/term-wiring.test.mjs",
    # 终端域 React 迁移（term-shell-view / analyze-view / cmd-lib-view / replay-view）：仓库初值、挂载登记、
    # SSR 骨架与受控项（工具栏按钮 / 搜索分栏默认隐藏 / 命中行 / 计数 / 回放面板 show）
    "tests/js/term-react.test.mjs",
    # 终端域 React 迁移的控制器行为：工具栏动作写仓库（暂停 / 时间戳）、搜索分栏开合写仓库、命中点击写 active、
    # 分析面板写 cards / listKw / items、命令面板写 lib / recent（无仓库回退 DOM）
    "tests/js/term-ctl.test.mjs",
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
    # AI 同屏终端：按会话分流（别的会话发起的只后台建左侧 tab）、当前会话展开分屏、tid 复用
    "tests/js/ai-term.test.mjs",
    # 2026-12-07 最后审计：程序员计算器 HEX 模式的输入规则——括号 / 移位 / 取反
    # 键盘与点按键盘同一套（纯函数按键序列）、DEC 负数与超宽取补码、粘贴认 0b/0o、
    # 点按退格与正负号不看光标；接线段配假输入框真跑
    "tests/js/bit-calc-hex.test.mjs",
    # 会话列表侧栏：分组、搜索、折叠的键（纯函数 + 变异对照），列表与搜索框对着样本渲染
    # （后端来的值当文本画），删除 / 重命名两个动作真跑，点击之后的接线与关对话页时的状态复位钉住
    "tests/js/side-list.test.mjs",
    # 任务管理三栏面板（harness/taskpane/model.js 的视图模型与 pane.jsx 渲染）：子智能体 /
    # 待办任务 / 后台任务三栏的排序、折叠、展开、状态点与优先级徽标；取数时机与凭据；
    # 旧团队机制残留不渲染；纯函数与组件都按 ES 模块加载来测，带变异对照
    "tests/js/task-panel.test.mjs",
    "tests/js/agentdefs.test.mjs",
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
    # 直达取页与缺口：导轨点窗口外的回合直接取包含目标行的那一页（v4store 的 loadPage / fillGap、
    # convmodel 的 jumpTo），中间没取的历史登记成缺口、在行序上画成一条（model 的 buildUnits 认缺口）；
    # 有缺口时重订阅不带已有的第一行。连接与取页换成假的，每条关键行为带变异对照
    "tests/js/v4-jump.test.mjs",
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
    # teampanel.js 面板轮询）；每处带变异对照
    "tests/js/guard-harness.test.mjs",
    # 代次凭据的迁移——导航域（editor/nav.js）：跳转历史入栈；目录选择弹层里的「推荐分析」是独立函数
    # _scopeRecommend，直接调用它测「重新推荐在途时又点一次、全部清除、关闭弹层」，关闭那一段从弹层
    # 函数里切出来真跑；每处带变异对照
    "tests/js/guard-nav.test.mjs",
    # 代次凭据的迁移——网页控件（net/web-panel-ctl.js 阅读模式取正文）：凭据之外叠「阅读态还在不在」，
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
    # 设置页 React 迁移（批 09）：纯逻辑 / 外壳控制器 / 组件 SSR 骨架 / 渲染层约束
    "tests/js/settings-react.test.mjs",
    # 版本管理 React 迁移（批 10）：纯逻辑片段 / 仓库与 SSR 骨架 / 渲染层约束
    "tests/js/vcs-react.test.mjs",
    # 版本管理 React 迁移（批 10）：控制器数据流（面板 / 历史弹窗壳 / 提交弹窗 / SSH 远端弹窗 / 对话框关闭）
    "tests/js/vcs-ctl.test.mjs",
    # 版本管理 React 迁移（批 10）：对话框动作条 / 图标 dangerouslySetInnerHTML 对象引用在重渲染时稳定
    "tests/js/vcs-wiring.test.mjs",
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
    # （term/cmd-lib.js）；文件服务改端口等起的结果回来再提示、起不来退回原值（net/tftp-ctl.js）；后端拒了建会话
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
    # 代理面板统计卡的失败数口径（net/proxy-pure.js 的 statsCards）：护栏拒掉的请求
    # （total_body_refused）不是放弃、不计入失败，成功率分母也剔除；带变异对照
    "tests/js/proxy-panel.test.mjs",
    # 自绘滚动条的拇指拖动（core/scroll-thumb.js，底下是 dragable）：位移按轨道可拖范围换算成
    # 视图滚动量、范围为 0 不动、视图没了不发起、拖完解绑、宿主销毁即解绑、横竖两个方向；
    # 另钉会话页侧栏与终端滚动条接的是它。每条规矩带变异对照
    "tests/js/scroll-thumb.test.mjs",
    # 会话页四条轮询回来落地（harness/sessions.js 列表、harness/fx.js 会话上下文、harness/hgpoll.js 的
    # 忙态自愈与子代理巡检）：过期的那一拍不落地、不重画，关了标签页回来不写；直接加载真的它们来测，
    # 每处带变异对照
    "tests/js/hg-poll-landing.test.mjs",
    # 日志回放面板（term/replay.js）：打开失败与关了面板不再停在「加载中…」、新日志的元信息没到手前
    # 不留上一份的时间轴、连着打开两个日志先发的迟到不盖后发的、分页回来认「还是不是这个日志、
    # 面板还开着没」、定位迟到不挪播放头。每条带变异对照
    "tests/js/replay-gaps.test.mjs",
    # 技能面板的技能库弹层（harness/skills.js）：定时续跑与在途结果认「弹层还开着没」——开着照常续跑、
    # 关了不再往下跑、关了再开或标签页关了之后不写、在途的「已安装」回来不补译；带变异对照
    "tests/js/skills-close.test.mjs",
    # 技能仓库面板的 React 化（harness/skills/ 的 model.js 与各组件）：视图模型纯函数（首字母色块、
    # 状态条灯色、卡片角标、话题过滤、详情装配、离线包预览）与组件渲染出来的样子（data-sk-* 与
    # 类名、markdown 渲染出口上屏、空态与失败占位）；带变异对照
    "tests/js/skills-react.test.mjs",
    # 输入卡的弹层（harness/pop/ 与 composer/overlay.jsx）：视图模型（模型菜单、编队规则、容量卡数字、
    # @ 下拉与输入框衬底的切分）、各弹层与两个模态按界面状态画出来的样子、弹层贴锚点的位置、
    # 打开 / 关闭与点选入口、斜杠菜单的按键；纯函数与切出来的真函数都做变异对照
    "tests/js/pop-layer.test.mjs",
    # 会话内切思考档位（harness/chatctl.js 的 applyThink）：只发 { sid, think }、被拒回滚并提示、快速连切后发先到、
    # 在途时切走会话不回滚、没能当场生效照后端的 note 提示、会话没建时记下当建会话的参数；切出来的真函数配上
    # 假的请求真跑；带变异对照
    "tests/js/think-switch.test.mjs",
    # 右侧分屏的 tab 条与壳本体（harness/subpane.js 的 _subTabsView / _subTabsPaint / _subShow / _subRestoreActive、
    # subpane/tabs.jsx、main.js 的 subTabPick / subTabClose、teampanel.js 的 _paneShown、subpane.js / panel.js 的宿主入口）：
    # 画序与类名 / 图标 / 悬浮说明、没变不换引用、组件渲染与点击事件、入口与壳本体行为真跑；关键断言带变异对照
    "tests/js/sub-tabs.test.mjs",
    # 标签栏右上的「全部标签」按钮（core/tabs.js 的 checkOverflow）：两种模式下有标签就显示、数字是
    # 打开的标签数、数字没变不重写内容；它和旁边两个按钮的尺寸同出一条规则（读真实的样式表）
    "tests/js/tab-overflow.test.mjs",
    # 文档查看器的「全功能编辑」按钮（doc/office-viewer.js）：只给 OnlyOffice 真能编辑的格式，
    # 宏启用 / 模板 / 放映的变体不给；带变异对照
    # 文档查看器（批 11）React 迁移：core-view.jsx / pane-view.jsx 的 SSR 骨架、仓库初值、控制器约束
    "tests/js/doc-react.test.mjs",
    # 文档实例控制器（DocInstance）：挂 React 壳、查找计数 / 说明条、滚动合帧、Ctrl+滚轮、destroy 收尾
    "tests/js/doc-ctl.test.mjs",
    # 文档查看器 React 迁移（批 11）：真挂壳行为（core-view / pane-view 经记录器根展开、快照驱动、回滚变异对照）
    "tests/js/doc-wiring.test.mjs",
    # 「打开文件」伪 tab 控制器（harness-pane.js）：挂 React 根、拖放监听、警告恢复定时器、onDestroy 收尾与失败回滚
    "tests/js/doc-pane.test.mjs",
    # 编辑器（批 12）React 迁移：editor-view / diff-viewer-view / hex-viewer-view / hex-diff-view 的 SSR 骨架、仓库初值、控制器约束
    "tests/js/editor-react.test.mjs",
    # 编辑器控制器：搜索分栏开合写仓库、二进制对比「只看差异」走仓库与紧凑槽位高度
    "tests/js/editor-ctl.test.mjs",
    # 编辑器控制器接线：真挂壳顺序、hex-diff 工具条委托、diff 方式弹窗宿主（show 类 / Esc / 重入）、diff/hex 失败回滚卸壳
    "tests/js/editor-wiring.test.mjs",
    # 文件对比 A→B 同步与保存 B：读入基线（编码 / BOM / 换行 / mtime）、同步只改 model、保存走 /api/ed/save（含 409 确认、失败保脏、Ctrl+S）
    "tests/js/diff-sync-save.test.mjs",
    "tests/js/office-viewer-edit.test.mjs",
    # 回合头的来源（harness/turnsource.js）：被叫醒的回合（团队通知、后台任务完成、续命）带来源行，
    # 用户开口的不带；每个来源有文案与图标库里的图标。接线读源码钉住：会话流的展示模型只走这一个
    # 判据、旧消息流回放入画时按回合边界处理。每条带变异对照
    "tests/js/turnsource.test.mjs",
    # 会话流的展示模型（harness/flow/ 的 model / toolmeta / text）：投影行怎么归成回合与散段、
    # 工作段默认开不开、哪些工具压成统计组、各状态写什么文案。直接按 ES 模块加载真的它们来测，
    # 每条带变异对照
    "tests/js/flow-model.test.mjs",
    # 会话页里「按会话存的东西」怎么回收、启动停在哪一页（harness/sessions.js 的 dropSessionRecords /
    # dropFreshSession 与 harness/main.js 的启动段）：没开口的新会话上改设置、删会话的四个入口都走同一处回收、
    # 启动停在欢迎界面不自动选中会话。回收的两个函数从源码里切出来配上假的请求真跑，接线读源码钉住；带变异对照
    "tests/js/session-records.test.mjs",
    # 会话流的按钮与公共点击委托之间的契约（harness/main.js 的委托源码原样切出来跑 ↔ harness/flow/ 的 React
    # 组件渲染出来的节点）：复制 / 重新发送 / 编辑后重发 / 回滚 / 附件图片靠沿用的类名与数据位接上；会话流自己的
    # 按钮不带旧委托认的类名。委托认的选择器与数据位从源码里读、不手抄。带变异对照
    "tests/js/flow-delegate.test.mjs",
    # 排队浮层底下的留白（harness/sessions.js 的 _qsRoll）：内容高从内容列的盒子底量、不从 scrollHeight 量，内容
    # 放得下时不留；从 scrollHeight 量的写法是对照（内容不满一屏时每量一次翻一次）。从源码里切出来跑，带变异对照
    "tests/js/queue-pad.test.mjs",
    # 会话流的展示模型仓库（harness/flow/convmodel.js）：投影的帧怎么变成展示单元的快照、最后一轮里的逐字追加
    # 不重算、做完的回合迟来的整行只重装那一个回合、开头被截断的回合自动补齐、取页的单飞与状态、空快照防御、
    # 压缩提示与跨天。store 换成假的。带变异对照
    "tests/js/conv-model.test.mjs",
    # 回合导航轨（harness/flow/ 的 railmodel、rail 与展示模型给的刻度）：刻度从快照带的回合清单来（窗口之外的回合也在，
    # 不为画刻度取页）、之后新到的提问补一枚且没变不换对象、此刻高亮哪一枚、点一枚去哪儿（在手里的现在跳、最后一轮贴底、
    # 窗口之外的那一枚先把历史取到它的第一行）、等历史取回来每一步做什么（趟数有上限）、落点的每帧校准、时间线交给
    # 导轨的能力是数据源、刻度画出来是什么样。带变异对照
    "tests/js/flow-rail.test.mjs",
    # 会话流的跟随状态（harness/flow/follow.js）：用户往上翻不跟随、翻回底部重新跟随、内容自己变高不算翻上去、
    # 滚轮与按键在滚动发生之前就撒手、贴底、销毁后摘监听。滚动容器与窗口换成假的。带变异对照
    "tests/js/follow.test.mjs",
    # 用户点开的那颗按钮按在原位（harness/flow/ 的 press.js）：判挪不挪、跟不跟的纯函数，落到页面上的那一层，各处接线；
    # 公共粘底标志只许跟随状态写。每条带变异对照
    "tests/js/flow-press.test.mjs",
    # 会话流的测高与前插 / 取页的滚动判定（harness/flow/ 的 measure、scrolling）：高度记在节点自己带的回合号上
    # （往前取页后序号整体后移也不记错）、一批行重量的返回值、头一帧的位置怎么估、前插之后滚动位置只挪插进来的
    # 那一段、哪一行量出新高度要按住视口。带上超长会话的形态（一个回合一万四千像素、首屏从它中间截断）。带变异对照
    "tests/js/flow-measure.test.mjs",
    # 读到的位置怎么回去（harness/flow/landing.js）：回到那儿之前一直留着、结构变了重新对；回合在页外的先滚过去
    # 让它挂上；不在手里的往前取页、连着取不到才不回；换了一份快照把回合换掉不算完；页在途不算稳；最多回这么久。
    # 带上超长会话切回来的形态。带变异对照
    "tests/js/flow-landing.test.mjs",
    # 子代理窗格（harness/flow/ 的 subshape、agentfile 与宿主里两侧的接线）：子代理的投影怎么翻成会话流的行形态
    # （一条派发消息一个回合、回合开头补头、结论补成最后一条正文、同一行永远翻成同一个对象、续派之后上一轮的结论
    # 从记着的补回来、主窗告知的终态）、带翻译层的展示模型仓库、子窗格这一侧（空窗格的说明、实况上交、看门狗、
    # 主窗说它结束了）、会话流这一侧把子代理的起跑与终态交出去、子代理档案的落定、画出来是什么样。
    # 宿主里碰界面的依赖换成替身，Markdown 用 vendor 里真的渲染器。带变异对照
    "tests/js/flow-sub.test.mjs",
    # 回合中插话的前端：插话行怎么归位（留在发出的位置上单独成行、不进过程段）、三态与折叠画出来是什么样、只读不设撤回；
    # 输入卡底栏那颗「回车：插话 / 排队」与 ⋯ 菜单里的同一项（静态渲染 + 真点）；回合在跑时 send() 的回车分支；
    # sessions.js 的 steerPush / setSteerMode。带变异对照
    "tests/js/flow-steer.test.mjs",
    # 会话页的派生账（harness/flow/ledger.js）与子代理的续派（agentfile.js 的 resumeAgent）：最近工具记成什么、
    # 子智能体目录的回放档怎么并、待办清单取哪一份、回合收尾记成哪一种（含点过「停止」的不记第二遍）、谁已经结束；
    # 外加接线：panel.js 的 agentHost（从源码里切出来真跑）必须齐档案层要的每一个入口。纯函数按 ES 模块加载真的它们
    # 来测，每条带变异对照
    "tests/js/flow-ledger.test.mjs",
    # 会话流的宿主交给会话页的几笔（harness/flow/convhost.js 的 createMainSide）：工具起跑与收尾、回合收尾、会话收场、
    # 快照与取页里的派生账、档案换了之后重新对「谁已经结束」；实况那份登记（agtlive.js）与 React 的子代理条目读它
    # （items.jsx，变异后走产品用的转译器）；点「停止」的本地收尾不往新画法的消息区放东西（chatctl.js 的 stopGen）；
    # 注册表同步完给回放档补代理号、告诉视图（registry.js）；回合收尾收掉子代理之后也告诉（panel.js）。
    # 后三处从源码里切出来真跑。带变异对照
    "tests/js/flow-live.test.mjs",
    # 超大会话的形态等价合成件（tests/helpers/big_session.py 生成，固定种子）走会话流的全链：合成帧自检、
    # 整份快照落成视图模型、每一行都有着落、开头自动补齐、从首屏起逐页补到回合窗的第一行、逐字帧不重算、
    # 定格回合迟来的行、带垫片的冷连接、一路取到某一行在手里为止、翻一页、垫片写盘、导轨的刻度与点了窗口之外的那一枚、
    # 新的一问补刻度、逐回合渲染与耗时上界；整份会话照子代理投影的形态再走一遍（翻译层逐回合对得上、展示模型与
    # 组件、在跑时每条增量重算多贵）。
    # 真渲染（react-dom/server 的服务端渲染 + 真 markdown-it），投影仓库 / 事件流 / 取页接口 / 时钟换成假的。
    # 这台机器没有 python 时整份跳过（skipped 必须为 0 才算过）。带对照
    "tests/js/big-session.test.mjs",
    # 会话流的视图记忆（harness/flow/viewmem.js 与 memory.js）：按会话各存一份、超了上限挤掉最久没看的；段、思考、
    # 工具详情、查阅组、待办的开合规则与默认值；变了才通知；订阅者抛错不伤。直接按 ES 模块加载真的它来测，带变异对照
    "tests/js/flow-viewmem.test.mjs",
    # 读到哪儿了（harness/flow/reading.js）：贴着底的不记，读在中间记「视口顶落在哪个回合里、它的顶边离视口顶多远」，
    # 切回来怎么找回那一个回合。纯函数直接加载来测，带变异对照
    "tests/js/flow-reading.test.mjs",
    # 头像的表情与徽标（harness/flow/face.js）：名字定色、表情跟状态走、状态没变不重起、做完定格；「减少动画」、
    # 信号作废、行被摘掉时不排动作。带变异对照
    "tests/js/face.test.mjs",
    # 会话投影里的会话状态怎么落到会话页（harness/v4paint.js）：忙闲、hold 旗、提问、排队、模型名、压缩提示；
    # 子窗格那一侧不交。依赖换成只记调用的替身，每条带变异对照
    "tests/js/v4-paint.test.mjs",
    # harness 迁 React 的第一批：排队条（composer/queue.jsx 的组件、composer/model.js 的分桶键 / 文案 / 落点 / 松手下标 /
    # 这一桶的样子、sessions.js 的量高交接与排序提交、main.js 的三个动作、拖动换 core/drag.js 的公共拖动器）；「回到最新」钮
    # 与回底收口（composer/jumpbtm.jsx、scrollbtm.js 的 toBottom、七个调用方、「最多追 8 帧」退役）；提问卡（ask/model.js 的
    # 草稿与作答、ask/host.js 的状态流转含收起的 240 毫秒、ask/card.jsx 的画法、组合输入的回车）；会话动态胶囊（capsule/
    # model.js 的视图模型、capsule/capsule.jsx、capsuleDirty 与 capsuleClick、分屏开合的受管字段、main.js 的界面计时）。
    # 纯函数与组件按 ES 模块加载真的来测，宿主里碰界面的从源码里切出来真跑，收起的定时器走 node 的 mock.timers。每条带变异对照
    "tests/js/queue-bar.test.mjs",
    "tests/js/jump-btm.test.mjs",
    "tests/js/ask-card.test.mjs",
    "tests/js/capsule.test.mjs",
    # 会话流里改动类工具的 diff（harness/flow/diff.js）：先裁公共前后缀再逐行比对、超限走锚点切段、大文件只画
    # 开头一段、折叠掉与没画出来的行照推行号、没定位到起始行的不编行号、整份写出大文件与出错的编辑各长什么样。
    # 纯函数，多数条带变异对照
    "tests/js/flow-diff.test.mjs",
    # 会话流里的工具行（harness/flow/work.jsx 的 ToolRow / ToolDetail / GroupRow）：一行摘要写什么、详情体点开才建
    # 且默认开合怎么定、各类详情体长什么样、被截过的输入怎么说明、查阅统计组怎么汇总与去重。React 组件经
    # helpers/flow-rig.mjs 渲染成 HTML 串，每条带变异对照
    "tests/js/flow-tools.test.mjs",
    # 会话流的一个回合画出来是什么样（harness/flow/ 的 turn.jsx、items.jsx、work.jsx、bits.jsx、conv.jsx）：运行指示、
    # 思考行、过程段的折叠头、用户气泡、正文行与操作栏、待办、子代理条目、被叫醒回合的标题头、分割线、空会话。
    # 每条带变异对照
    "tests/js/flow-turn.test.mjs",
    # 结论下方的附件卡片：抽取与门控、上限与存在性缓存、标记出卡的正文行、画出来的结构
    "tests/js/flow-cards.test.mjs",
    # 流出中的正文按块稳定（harness/flow/ 的 mdstream.js）：用 vendor 的 Markdown-it 当解析器与渲染器，拼起来与整段渲染
    # 一样（各种形态、几种步长、一拍跨几个块、没闭合的围栏、行尾、换了文本）；每条带变异对照
    "tests/js/flow-md.test.mjs",
    # 会话流的宿主里不碰界面的两段（harness/flow/convhost.js 的 compactPaint 与时间线里的压缩提示行）：压缩开始 /
    # 结束时会话页的公共状态怎么置、「先压缩再切」的接力怎么交出去。时刻与定时器走 node 的 mock.timers，带变异对照
    "tests/js/conv-host.test.mjs",
    # 测试用的极简 DOM（tests/js/helpers/minidom.mjs）自己那一层：解析与查询、监听带销毁信号、选择器认逗号分开的
    # 几个候选、认不出的写法报错并指出位置。它自带自检，这一份是给自检本身立的对照
    "tests/js/minidom.test.mjs",
    # 子智能体目录里点一行（harness/subpane.js 的 _subDirRowClick）：有真身的直接回放、幻影档案走解析漏斗、档案
    # 缺了的去重开、在跑的各走各的路、回放档的条目按档上记的真身开。从源码里切出来真跑，每条带变异对照
    "tests/js/sub-dir-click.test.mjs",
    # 状态仓库（web/js/core/store.js）：改状态只有 set 一个口且是浅合并、哪个键的值没变就不算改（不换快照、不通知）、
    # 换了就换一份新的而旧快照留着、订阅者抛错不拖垮同批其余的、这一趟通知到谁不随订阅者在回调里的增减而变、认销毁
    # 信号。直接按 ES 模块加载真的它来测，每条带变异对照
    "tests/js/core-store.test.mjs",
    # 顶栏（harness/composer/topbar.jsx）与它盯着的界面状态（harness/base.js 的 _UI、_HG 上受管的字段）：受管字段读写都落到
    # 仓库、值没变不算改、没受管的字段照旧是普通属性；左块（项目目录、标题）与右块（状态词）画出来是什么样，
    # data-hg-* 与类名逐个钉住。组件渲染成 HTML 串，每条带变异对照
    "tests/js/topbar.test.mjs",
    # 输入卡底部一行里交给 React 画的那些（harness/composer/foot.jsx 的发送 / 停止键）：忙 / 闲 × 是不是成员会话四种样
    # 子（stop 类、提示、aria-disabled）、图标与 data-hg-*；置灰的样式、槽不占盒子；底部一行里没有活动条（早已看不见，
    # 随元素与定时器一起删）。接线读源码钉住，每条带变异对照；真实页面上的点击在超大会话探针的实时趟里
    "tests/js/composer.test.mjs",
    # AI 浏览器的页面内脚本（src/harness/ai_browser_refs.py 的 *_FN、ai_browser.py 的 _SELECT_FN）：从 Python 源码里切出
    # 来，在手写的最小假 DOM 上真跑——快照的引用号 / 层级 / 压平 / 不可见跳过 / 状态 / 名字的次序 / 角色推断，可操作性
    # 检查的各项判定与遮挡描述，按角色加名字重找、聚焦、勾选状态、能不能输、等条件、键盘探针、下拉框选项。每条带变异对照
    "tests/js/ai-browser-refs.test.mjs",
    # AI 浏览器脚本工具的运行器（src/harness/ai_browser_script/worker.cjs）：真跑 node:vm——脚本里有哪些全局、上下文里
    # 拿不到任何一个宿主函数、定位器只拼选择器串、每个动作发给后端的参数形状、等待压在预算以内、失败的错带 code / step、
    # 给模型的栈里没有运行器自己、语法错误的行号指回脚本；另按真实开关起一个真进程核 import() 被拒。每条带变异对照
    "tests/js/ai-browser-worker.test.mjs",
    # AI 浏览器按会话分流（用户实测「并行会话开起AI浏览器，在本会话弹出来了」）：别的会话发起的 open / op
    # 只建后台态的舞台，不切页、不在当前会话的分屏里建面板；当前会话的照旧展开，帧不带会话号（后端认不出
    # 发起者）的照旧。从真实源码里切出来真跑，带变异对照
    "tests/js/ai-browser-session.test.mjs",
    # 模型负载悬浮卡（lanzi/loads-tip.js）：悬停出卡收卡；判过「当前上游不支持」后上游切回
    # lanzi 不刷新页面仍能恢复出卡，结果回来前不闪空卡、移出后迟到结果不画
    "tests/js/lanzi-loads-tip.test.mjs",
    # 会话页骨架（page/frame.jsx）与第三块迁出来的几件（欢迎页 / 系统卡 / 右键引用菜单 / 恢复会话模态）、节点表
    # domrefs.js、只剩非 DOM 共享状态的 state.js、pageOn.node 分派与右键引用入口、回归页别名、流挂宿主只摘 .fl-root
    "tests/js/page-shell.test.mjs",
    # /mcp 的结果卡（harness/chatctl.js 的 _hgMcpCard）：从真实源码切出那一个函数，配上可控的假请求
    # 真跑——请求带上发起时的会话、卡片如实并按第一个冒号拆两列、后端失败与网络异常给「查询失败」
    # 卡、等结果的这会儿换了会话回来不画；每处带变异对照（对切出来的片段做变异）
    "tests/js/mcp-list-card.test.mjs",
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
    """node 单元测试（纯函数）必须全绿。只依赖 Node 内置模块与进仓库的转译器，不需要 node_modules。"""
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
    2. 对 let 导出（如 state.js 的 _hgConn）写 ! / typeof 判空 → 属于真判空，不误报"""
    sb = tmp_path / "sb"
    shutil.copytree(os.path.join(ROOT, "web", "js"), sb / "web" / "js")
    shutil.copy2(os.path.join(ROOT, "web", "index.html"), sb / "web" / "index.html")
    env = {"FC_FE_ROOT": str(sb)}
    base = _node(["tools/js-tooling/run.mjs", "guards", "--check"], env=env)
    assert base.returncode == 0, "沙箱基线不该红：" + base.stdout + base.stderr

    # 1) 注入两条死守卫：esc（function）+ ICO16（const）
    target = sb / "web" / "js" / "harness" / "subpane.js"
    orig = target.read_text(encoding="utf-8")
    target.write_text(
        orig + "\nfunction _dgProbeDead() { return (typeof esc === 'function') && !ICO16; }\n",
        encoding="utf-8")
    r_chk = _node(["tools/js-tooling/run.mjs", "guards", "--check"], env=env)
    assert r_chk.returncode == 1, "死守卫回潮未被 --check 拦下：" + r_chk.stdout
    r_json = _node(["tools/js-tooling/run.mjs", "guards", "--json"], env=env)
    hits = {(o["name"], o["form"]) for o in json.loads(r_json.stdout)}
    assert ("esc", "typeof === function") in hits and ("ICO16", "!X") in hits, hits

    # 2) 对照：还原后给 let 导出 _hgConn 写判空——必须放行（2026-12-03 识别器修正回归）
    target.write_text(
        orig + "\nfunction _dgProbeLet() { return !_hgConn || typeof _hgConn === 'undefined'; }\n",
        encoding="utf-8")
    r_let = _node(["tools/js-tooling/run.mjs", "guards", "--check"], env=env)
    assert r_let.returncode == 0, "let 真判空被误报成死守卫：" + r_let.stdout + r_let.stderr

