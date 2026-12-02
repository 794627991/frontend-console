# -*- coding: utf-8 -*-
"""后端跨域出口守卫（module-info 风格，2026-12-02 全盘模块化）。

每个已接入积木框架的后端域（src/<域>/plugin.py）都必须声明：
    EXPORTS = ("公开子模块1", ...)   # 完全自封闭的域写 EXPORTS = ()

为什么走 plugin.py 的 EXPORTS 而不是 __init__.py re-export：
  registry.discover() 加载每个域的 plugin.py 前必须执行它的 __init__.py；
  若在 __init__.py 里 re-export 业务模块，主进程就会在 discover 时把 worker
  专属的模块（如 net.proxy）拖进来，破坏 v4.0.0 进程隔离（CLAUDE_OFFLOAD）。
  因此 __init__.py 保持零导入，跨域边界由本守卫静态强制。

强制四条铁律：
  1. 每个有 plugin.py 的域都必须显式声明合法的 EXPORTS 元组，且每项真实存在；
  2. 域外代码（含 src/ 根与其他域，含函数内延迟导入）只许导入目标域 EXPORTS
     里的子模块——未导出的内部文件（如 net.proxy_core / net.tftp / vcs.api）
     一律禁止跨域直接导入；
  3. src/core/ 底座纯净：不得导入任何业务域子包；
  4. 变异自检（零副本）：注入三条越界导入，证实本守卫真能变红而非空壳。
"""
import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _default_read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def _parse_exports(plugin_path, read_fn=_default_read):
    """从 plugin.py 的顶层 AST 解析 EXPORTS（不执行模块，纯静态）。"""
    tree = ast.parse(read_fn(plugin_path), filename=plugin_path)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "EXPORTS":
                    return ast.literal_eval(node.value)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "EXPORTS":
                if node.value is not None:
                    return ast.literal_eval(node.value)
    return None


def collect_exports(src_dir=None, read_fn=_default_read):
    """扫描 src/<域>/plugin.py，返回 (exports_map, decl_problems)。"""
    src_dir = src_dir or SRC
    exports_map = {}
    problems = []
    if not os.path.isdir(src_dir):
        return exports_map, problems
    for entry in sorted(os.listdir(src_dir)):
        dom_dir = os.path.join(src_dir, entry)
        plugin_py = os.path.join(dom_dir, "plugin.py")
        if not os.path.isdir(dom_dir) or not os.path.isfile(plugin_py):
            continue
        val = _parse_exports(plugin_py, read_fn=read_fn)
        if val is None:
            problems.append(f"src/{entry}/plugin.py 缺少顶层 EXPORTS 声明（自封闭域请写 EXPORTS = ()）")
            continue
        if not isinstance(val, tuple) or not all(isinstance(x, str) and x for x in val):
            problems.append(f"src/{entry}/plugin.py 的 EXPORTS 必须是非空字符串元组，实际为 {val!r}")
            continue
        if len(val) != len(set(val)):
            problems.append(f"src/{entry}/plugin.py 的 EXPORTS 含重复项：{val!r}")
        for name in val:
            # 业务域的 plugin.py 只给 registry.discover 动态加载，不对外暴露；
            # core 域的 plugin.py 是框架契约本体（Plugin/register），例外允许导出。
            if name == "__init__" or (name == "plugin" and entry != "core") or "." in name:
                problems.append(f"src/{entry}/plugin.py 的 EXPORTS 含非法模块名 {name!r}")
                continue
            py_f = os.path.join(dom_dir, name + ".py")
            pkg_f = os.path.join(dom_dir, name, "__init__.py")
            if not (os.path.isfile(py_f) or os.path.isfile(pkg_f)):
                problems.append(f"src/{entry}/plugin.py 的 EXPORTS 指向不存在的子模块：{name!r}")
        exports_map[entry] = frozenset(val)
    return exports_map, problems


def _extract_src_targets(tree, caller_rel):
    """提取文件内所有指向 src 子包的导入，返回 [(lineno, target_dom, submod_or_star), ...]。"""
    # caller_rel 形如 "server.py" 或 "net/proxy.py" 或 "harness/sub/x.py"
    parts = caller_rel.split("/")
    caller_pkg_parts = ["src"] + parts[:-1]  # 该文件所在包的路径段
    hits = []

    def _record_abs(lineno, mod_path, imported_names=None):
        segs = mod_path.split(".")
        if len(segs) < 2 or segs[0] != "src":
            return
        dom = segs[1]
        if len(segs) >= 3:
            hits.append((lineno, dom, segs[2]))
        elif imported_names:
            for name in imported_names:
                hits.append((lineno, dom, name))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _record_abs(node.lineno, alias.name)
        elif isinstance(node, ast.ImportFrom):
            names = [a.name for a in node.names]
            if node.level == 0:
                if node.module:
                    _record_abs(node.lineno, node.module, names)
            else:
                # 解析相对导入：level=1 相对当前包，level=2 上一级包…
                up = node.level - 1
                if up <= len(caller_pkg_parts):
                    base = caller_pkg_parts[: len(caller_pkg_parts) - up]
                    if node.module:
                        full = ".".join(base + node.module.split("."))
                    else:
                        full = ".".join(base)
                    _record_abs(node.lineno, full, names)
    return hits


def _is_submodule(src_dir, dom, name):
    """`from src.<dom> import <name>` 的 name 是不是磁盘上的子模块（X.py / X/ 包）。
    不是的话就是在导入包里定义的名字（__init__ 的常量/函数），不按子模块清单判。"""
    d = os.path.join(src_dir, dom, name)
    return os.path.isfile(d + ".py") or os.path.isdir(d)


def scan_violations(src_dir=None, exports_map=None, read_fn=_default_read):
    """扫描 src_dir 内所有 .py，返回 (scanned_files, violations)。"""
    src_dir = src_dir or SRC
    if exports_map is None:
        exports_map, _ = collect_exports(src_dir, read_fn=read_fn)
    if not os.path.isdir(src_dir):
        return 0, []
    all_subpkgs = {
        e for e in os.listdir(src_dir)
        if os.path.isdir(os.path.join(src_dir, e)) and not e.startswith((".", "_"))
    }
    scanned = 0
    violations = []
    for r, ds, fs in os.walk(src_dir):
        ds[:] = [d for d in ds if not d.startswith((".", "_"))]
        for f in sorted(fs):
            if not f.endswith(".py"):
                continue
            full = os.path.join(r, f)
            rel = os.path.relpath(full, src_dir).replace(os.sep, "/")
            caller_dom = rel.split("/")[0] if "/" in rel else None
            scanned += 1
            tree = ast.parse(read_fn(full), filename=full)
            for lineno, tgt_dom, sub in _extract_src_targets(tree, rel):
                if tgt_dom == caller_dom:
                    continue
                # 铁律 3：src/core/ 不得依赖任何业务域子包（导入包级名字也算依赖）
                if caller_dom == "core" and tgt_dom in all_subpkgs:
                    violations.append(
                        f"src/{rel}:{lineno} 底座 src/core/ 禁止依赖业务域 src.{tgt_dom}.{sub}"
                    )
                    continue
                # 铁律 2：已声明 EXPORTS 的域，域外只能导入其导出子模块。
                # `from src.<域> import X` 的 X 若不是子模块，是在导入包里定义的名字
                # （如版本常量）——不按子模块清单判；名字存不存在由
                # tests/test_import_targets_exist.py 兜底。
                if tgt_dom in exports_map:
                    over = (sub == "*" or
                            (_is_submodule(src_dir, tgt_dom, sub)
                             and sub not in exports_map[tgt_dom]))
                    if over:
                        allowed = ", ".join(sorted(exports_map[tgt_dom])) or "(无，域内自封闭)"
                        violations.append(
                            f"src/{rel}:{lineno} 越界导入私有模块 src.{tgt_dom}.{sub}"
                            f"（src/{tgt_dom}/plugin.py EXPORTS 允许：{allowed}）"
                        )
    return scanned, violations


# ---------------- 测试用例 ----------------

def test_scan_is_not_empty():
    exports_map, _ = collect_exports()
    assert len(exports_map) >= 4, f"至少应扫到 core/vcs/term/net 四个已接入域，实际：{sorted(exports_map)}"
    scanned, _ = scan_violations(exports_map=exports_map)
    assert scanned >= 50, f"扫描的 src 文件数过少：{scanned}"


def test_every_plugin_declares_valid_exports():
    exports_map, problems = collect_exports()
    # 2026-12-02 后端全部模块化完成：11 个域全部接入（用户令「没有 claude」：
    # Claude 接入的七个模块并入 harness，不存在 claude 域）
    assert set(exports_map) == {"core", "doc", "editor", "eventlog", "harness",
                                "lanzi", "net", "res", "sys", "term", "vcs"}, sorted(exports_map)
    assert not os.path.exists(os.path.join(SRC, "claude")), (
        "用户令（2026-12-02）：没有 claude 域，Claude 接入的模块一律在 src/harness/ 下")
    assert not problems, "EXPORTS 声明有问题：\n  " + "\n  ".join(problems)
    # 确认封闭性：vcs 完全封闭；各域的内部实现不泄漏进 EXPORTS
    assert exports_map["vcs"] == frozenset()
    for priv in ("tftp", "httpfile", "web_proxy", "web_tabs", "proxy_core"):
        assert priv not in exports_map["net"], f"net 私有模块 {priv} 不应放进 EXPORTS"
    for priv in ("doc_api", "doc_anchor"):
        assert priv not in exports_map["doc"], f"doc 私有模块 {priv} 不应放进 EXPORTS"
    for priv in ("transcript", "v4hub", "v4feed", "v4proto", "bridges", "models", "prompts",
                 "vision", "askmcp", "audit", "subagent_projection", "subagent_readmodel",
                 "devtools_cdp"):          # CDP 闸门只放 ai_browser，不对外导出
        assert priv not in exports_map["harness"], f"harness 私有模块 {priv} 不应放进 EXPORTS"
    for priv in ("config", "sso", "worker", "quota", "menu"):
        assert priv not in exports_map["lanzi"], f"lanzi 私有模块 {priv} 不应放进 EXPORTS"
    # 每个域的每个子模块要么在 EXPORTS 里、要么是 plugin/__init__ 自己——清单之外
    # 不该有「既不导出又没人认领」的文件（空转自检：防止 EXPORTS 写错名字）
    for dom, exported in exports_map.items():
        on_disk = {f[:-3] for f in os.listdir(os.path.join(SRC, dom))
                   if f.endswith(".py") and f != "__init__.py"}   # core 的 plugin 是契约本体，算模块
        assert (on_disk & exported) or dom == "vcs", (dom, sorted(on_disk))
        assert exported <= on_disk, (dom, sorted(exported - on_disk))


def test_no_deep_cross_domain_imports_and_core_stays_pure():
    exports_map, problems = collect_exports()
    assert not problems, problems
    scanned, violations = scan_violations(exports_map=exports_map)
    assert scanned >= 50
    assert not violations, "发现跨域越界导入：\n  " + "\n  ".join(violations)


def test_mutation_guard_catches_real_deep_imports():
    """变异自检（零副本）：在内存中向真实源码注入越界导入，证实守卫真能拦住；
    再注入一条「包级名字」证实守卫不越权误报。"""
    exports_map, _ = collect_exports()
    srv_path = os.path.normcase(os.path.join(SRC, "server.py"))
    ver_path = os.path.normcase(os.path.join(SRC, "core", "version.py"))

    def _mutate(path, inject):
        src = _default_read(path)
        if os.path.normcase(path) == srv_path:
            return src + "\n" + inject + "\n"
        return src

    def _scan(inject):
        _, v = scan_violations(exports_map=exports_map, read_fn=lambda p: _mutate(p, inject))
        return v

    # 变异 1：server.py 越界导入 net 私有模块 proxy_core
    v1 = _scan("from src.net import proxy_core")
    assert any("src.net.proxy_core" in m for m in v1), f"未拦住越界导入 net.proxy_core：{v1}"

    # 变异 2：server.py 越界导入自封闭域 vcs.api（import 形态）
    v2 = _scan("import src.vcs.api")
    assert any("src.vcs.api" in m for m in v2), f"未拦住越界导入 vcs.api：{v2}"

    # 变异 3：harness 的私有子模块（`from 包 import 子模块` 形态，22 个模块的大域）
    v3 = _scan("from src.harness import transcript")
    assert any("src.harness.transcript" in m for m in v3), f"未拦住越界导入 harness.transcript：{v3}"

    # 变异 4：lanzi 的私有子模块
    v4 = _scan("from src.lanzi import sso")
    assert any("src.lanzi.sso" in m for m in v4), f"未拦住越界导入 lanzi.sso：{v4}"

    # 变异 5：星号导入——等于把整个域拖进来
    v5 = _scan("from src.net import *")
    assert any("src.net.*" in m for m in v5), f"未拦住星号导入：{v5}"

    # 反向（守卫不越权）：`from src.<域> import <名字>` 导入的是包里定义的名字、
    # 磁盘上没有同名子模块——不是「越界导入子模块」，不该由本守卫报
    # （名字存不存在由 test_import_targets_exist 兜底）
    v6 = _scan("from src.harness import SOME_PACKAGE_LEVEL_CONST")
    assert not any("SOME_PACKAGE_LEVEL_CONST" in m for m in v6), f"把包级名字误报成子模块：{v6}"

    # 变异 6：core 底座反向依赖业务域 net.proxy（即使 proxy 在 net.EXPORTS 里也不许！）
    def _mut_core(path):
        src = _default_read(path)
        if os.path.normcase(path) == ver_path:
            return src + "\nfrom src.net import proxy\n"
        return src

    _, v7 = scan_violations(exports_map=exports_map, read_fn=_mut_core)
    assert any("底座 src/core/" in m and "src.net.proxy" in m for m in v7), f"未拦住底座反向依赖：{v7}"
