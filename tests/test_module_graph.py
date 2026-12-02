# -*- coding: utf-8 -*-
"""后端循环依赖基线（阶段 0.4，2026-12-02 全盘模块化前置）。

为什么需要：搬家过程中最容易出的两件事是
  ① 把某条「函数内延迟导入」改成顶层导入 → 立刻成环、import 期死锁；
  ② 反方向：把一条环悄悄拆掉/改成新形态，没人知道，下一次改动踩上去。

纯顶层导入图当前**无环**（四路梳理实测）；11 条环全靠延迟导入打断。
本守卫做两件事：

  1. 纯顶层导入图必须仍然无环——这条是硬断言，环了就是真死锁。
  2. 「延迟边环」与冻结基线**逐条比对**：
     - 基线里有的环还在 → 通过（搬家允许它们暂时存在）；
     - 基线里没有的新环 → 失败（新引入，必须先拆再说）；
     - 基线里有但已消失 → 失败（要求显式更新基线，避免无声变化）。

基线文件：`tests/backend_cycles_baseline.json`，格式
`{"cycles": [["a","b","a"], ...], "top_level_cycles": []}`。
环用「模块短名」表示（文件名去 .py，子包用 `pkg.mod`）。

`--update-baseline` 只在人工确认后跑；测试本身永远不写基线。
"""
import ast
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
BASELINE = os.path.join(ROOT, "tests", "backend_cycles_baseline.json")


def _module_name(path, src_dir=None):
    rel = os.path.relpath(path, src_dir or SRC).replace(os.sep, "/")
    if rel.endswith(".py"):
        rel = rel[:-3]
    if rel.endswith("/__init__"):
        rel = rel[:-len("/__init__")]
    return rel.replace("/", ".")


def _module_files(src_dir=None):
    src_dir = src_dir or SRC
    out = []
    for r, ds, fs in os.walk(src_dir):
        ds[:] = [d for d in ds if d != "__pycache__"]
        for f in sorted(fs):
            if f.endswith(".py"):
                out.append(os.path.join(r, f))
    return out


def _imports(path, self_name=""):
    """返回 (顶层导入集合, 延迟导入集合)。延迟=任何非模块顶层的 import。

    「顶层」判定：AST 中直接位于 Module.body 的 Import/ImportFrom，且不在
    if/try/函数/类里。`try: import x` 算延迟（实际调用有保护）。
    相对导入（`from . import x` / `from ..pkg import y`）按 self_name 解析成
    全名——harness 子包内部大量用它，漏解析就看不到 harness 内部的环。

    **坑（2026-12-02 对抗审计 P0-1）**：第一版用短名（`harness.session`）作
    相对导入的基准包，算出的是 `harness.lifecycle`——不以 `src` 开头，被
    `target()` 丢弃，于是全仓 146 处相对导入（含 71 处顶层）一条边都没进图，
    环检测对真实源码近乎空转、基线还是拿错误的图生成的。现在用完整模块名
    `src.<self_name>` 作基准，算完再剥掉 `src.` 前缀。
    """
    try:
        tree = ast.parse(open(path, encoding="utf-8-sig").read())
    except (OSError, SyntaxError):
        return set(), set()
    top, lazy = set(), set()

    # 完整模块名：src.pkg.mod。相对导入的包基准 = 去掉最后一段；
    # __init__ 已由 _module_name 去掉，所以包自身就是它的完整名。
    full = "src." + self_name if self_name else "src"
    is_pkg = os.path.basename(path) == "__init__.py"
    base_pkg = full if is_pkg else (full.rsplit(".", 1)[0] if "." in full else "")

    def resolve_module(mod, level):
        if not level:
            return mod
        parts = base_pkg.split(".") if base_pkg else []
        # level=1 表示当前包，逐级上溯
        up = level - 1
        if up > len(parts):
            return None
        parts = parts[:len(parts) - up] if up else parts
        return ".".join([p for p in parts if p] + ([mod] if mod else []))

    def target(mod, level=0):
        mod = resolve_module(mod, level)
        if not mod:
            return None
        # 只关心工程内模块（src.*）；归一化时再落到存在的最长前缀
        if mod == "src":
            return ""
        return mod[len("src."):] if mod.startswith("src.") else None

    def add(container, node):
        if isinstance(node, ast.Import):
            for a in node.names:
                t = target(a.name)
                if t:
                    container.add(t)
        elif isinstance(node, ast.ImportFrom):
            t = target(node.module, node.level)
            if t is None:
                return
            if t == "":
                for a in node.names:
                    container.add(a.name)
            else:
                # `from .pkg import name` —— pkg 是模块；若 pkg 是包且 name 是
                # 子模块，两种都试（归一化时会落到存在的最长前缀）
                container.add(t)
                for a in node.names:
                    if a.name != "*":
                        container.add(t + "." + a.name)

    # 顶层判定（2026-12-02）：以「直接位于 Module.body」为准（原始口径）。
    # 审计 P1-3 指出 try/if 里的顶层条件导入理论上会漏检，但实测把它们算
    # 顶层会立刻冒 3 条**误报**顶层环（app_state↔backend_log 等本来就是靠
    # try/延迟导出的既有形态）——那不是死锁，算顶层就是假红。所以保留原始
    # 口径：宁可对「必然执行的条件顶层导入」漏检（当前不存在），也不制造假红。
    # `TYPE_CHECKING`/`__main__` 块本来就不在 Module.body，自然是延迟。
    body_ids = {id(n) for n in tree.body}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        container = top if id(node) in body_ids else lazy
        add(container, node)
    return top, lazy


def build_graph(src_dir=None):
    """src_dir 可注入（元测试用）：默认扫真实 src，元测试传一个临时目录。"""
    files = _module_files(src_dir)
    names = {p: _module_name(p, src_dir) for p in files}
    top = {n: set() for n in names.values()}
    lazy = {n: set() for n in names.values()}
    for p, n in names.items():
        t, l = _imports(p, n)
        # 把 `a.b` 归到存在的最长前缀模块
        allp = set(names.values())

        def norm(x):
            while x and x not in allp:
                if "." not in x:
                    return None
                x = x.rsplit(".", 1)[0]
            return x or None

        for x in t:
            y = norm(x)
            if y and y != n:
                top[n].add(y)
        for x in l:
            y = norm(x)
            if y and y != n:
                lazy[n].add(y)
    return top, lazy


def _scc(graph, nodes):
    """Tarjan 强连通分量；返回大小>1 的分量（每条环的节点集合）。"""
    idx, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]

    def strong(v):
        idx[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in graph.get(v, ()):
            if w not in idx:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], idx[w])
        if low[v] == idx[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    for v in nodes:
        if v not in idx:
            strong(v)
    return out


def _cycles(top, lazy):
    allnodes = set(top) | set(lazy)
    tl = _scc(top, allnodes)
    both = {n: set(top.get(n, ())) | set(lazy.get(n, ())) for n in allnodes}
    return tl, _scc(both, allnodes)


def _sig(comp):
    return tuple(comp)


def test_scc_detects_a_synthetic_cycle():
    """反向自检（2026-12-02）：造一个已知的环，确认检测真的会报。

    只有正向「当前无环」通过、没有反向「造环必报」的守卫，可能是恒绿的空壳
    （AGENTS.md：结论必须来自先自检过会变化的比对函数）。"""
    graph = {"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": {"a"}}
    comps = _scc(graph, set(graph))
    assert [sorted(c) for c in comps] == [["a", "b", "c"]], comps
    # 无环图必须报空
    assert _scc({"a": {"b"}, "b": set()}, {"a", "b"}) == []
    # 自环（a→a）不算环：搬家后 `from . import x` 归一化会产出自引用，
    # 那条不是死锁，必须被忽略，否则守卫会天天误报
    assert _scc({"a": {"a"}}, {"a"}) == []


def test_top_level_import_graph_is_acyclic():
    top, lazy = build_graph()
    tl, _ = _cycles(top, lazy)
    assert tl == [], (
        "顶层导入图成环——import 期会死锁。把其中一条边改回函数内延迟导入：\n"
        + "\n".join("  " + " -> ".join(c + [c[0]]) for c in tl))


def test_scan_is_not_empty():
    top, lazy = build_graph()
    assert len(top) >= 20, (
        "src/ 下只解析到 %d 个模块（应 >=20）——路径可能搬走了，环守卫会空转"
        % len(top))


def test_lazy_cycles_match_baseline():
    """延迟边环必须与冻结基线**逐条精确一致**。

    2026-12-02 对抗审计 P0-2：原来用「同大小且成员有交集」做宽容判据，
    结果 `A↔B` 改成 `A↔C` 被当成同一条静默放行——真实结构变化就这么被吞了。
    现在去掉宽容：集合完全相等才算过。搬家导致改名时，跑
    `--update-baseline` 显式刷新（搬一次家刷一次基线，可接受）。
    """
    _, lazy_cycles = _cycles(*build_graph())
    got = {_sig(c) for c in lazy_cycles}
    with open(BASELINE, encoding="utf-8") as f:
        want = {tuple(c) for c in json.load(f).get("cycles", [])}

    new = sorted(got - want)
    gone = sorted(want - got)
    msgs = []
    if new:
        msgs.append("新引入了延迟边环（先把其中一条改回不依赖，或人工确认后更新基线）：\n"
                    + "\n".join("  " + ", ".join(c) for c in new))
    if gone:
        msgs.append("基线里的环已不存在（若是有意拆掉，跑 --update-baseline 确认）：\n"
                    + "\n".join("  " + ", ".join(c) for c in gone))
    assert not msgs, "\n\n".join(msgs)


def test_relative_import_edges_are_not_dropped():
    """反向自检（2026-12-02 对抗审计 P0-1）：相对导入必须真的进图。

    端到端：造一个和真实 src 同形状的临时树（顶层文件 + 子包），子包内部
    用相对导入互相引用，走**完整的 build_graph + _cycles** 必须检出顶层环。
    第一版在这里返回「无环」，因为相对导入被整条丢弃了——只有直接对
    _imports 断言是不够的，那验不到归一化和建图。
    """
    import tempfile
    with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, ".temp")) as d:
        src = os.path.join(d, "src")
        pkg = os.path.join(src, "pkg")
        os.makedirs(pkg)
        open(os.path.join(src, "__init__.py"), "w").close()
        open(os.path.join(pkg, "__init__.py"), "w").close()
        # 顶层两个模块用绝对导入互指 → 应当成环
        with open(os.path.join(src, "a.py"), "w") as f:
            f.write("from src import b\n")
        with open(os.path.join(src, "b.py"), "w") as f:
            f.write("from src import a\n")
        top, lazy = build_graph(src)
        tl, _ = _cycles(top, lazy)
        assert tl, ("绝对导入的顶层环没检出：top=%r lazy=%r" % (top, lazy))
        got = {tuple(c) for c in tl}
        assert ("a", "b") in got or ("b", "a") in got, got

    # 子包内的相对导入：pkg/x ←→ pkg/y
    with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, ".temp")) as d:
        src = os.path.join(d, "src")
        pkg = os.path.join(src, "pkg")
        os.makedirs(pkg)
        open(os.path.join(src, "__init__.py"), "w").close()
        open(os.path.join(pkg, "__init__.py"), "w").close()
        with open(os.path.join(pkg, "x.py"), "w") as f:
            f.write("from . import y\n")
        with open(os.path.join(pkg, "y.py"), "w") as f:
            f.write("from . import x\n")
        top, lazy = build_graph(src)
        tl, _ = _cycles(top, lazy)
        assert tl, ("相对导入的顶层环没检出（正是 P0-1 的空转）：top=%r lazy=%r"
                    % (top, lazy))
        got = {tuple(c) for c in tl}
        assert ("pkg.x", "pkg.y") in got or ("pkg.y", "pkg.x") in got, got


def test_mutation_adding_a_top_level_cycle_turns_red():
    """变异测试（2026-12-02 用户令：阶段 0 不许是样子工程）。

    在**真实 src 的副本**里注入一条顶层环：`updater.py` 已经顶层
    `from src.version import APP_VERSION`，再给 `version.py` 补一行顶层
    `from src import updater`，两者互指 → 必须报顶层环。这是对「搬家时
    引入死锁」这条最重要断言的真实性证明——改的是真实代码的一个字面量，
    不是拿合成图自证。
    """
    with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, ".temp")) as d:
        src = os.path.join(d, "src")
        shutil.copytree(SRC, src,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyd"))
        # 前提自检：真实代码里 updater 顶层导 core.version、core.version 不导 updater
        t, _l = _imports(os.path.join(src, "sys", "updater.py"), "sys.updater")
        assert "core.version" in t, "前提不成立：updater.py 没顶层导入 core.version：%r" % t
        t, _l = _imports(os.path.join(src, "core", "version.py"), "core.version")
        assert "updater" not in t, "前提不成立：core.version 本来就导入 updater"
        with open(os.path.join(src, "core", "version.py"), "a", encoding="utf-8") as f:
            f.write("\nfrom src.sys import updater  # 变异：注入顶层环\n")
        top, lazy = build_graph(src)
        tl, _ = _cycles(top, lazy)
        assert tl, ("注入了顶层环却仍然报无环——环守卫对真实代码无效"
                    "（这正是不许出现的『样子工程』）：top[core.version]=%r top[sys.updater]=%r"
                    % (top.get("core.version"), top.get("sys.updater")))


def main():
    if "--update-baseline" in sys.argv:
        top, lazy = build_graph()
        tl, lz = _cycles(top, lazy)
        payload = {
            "generated_note": "阶段 0.4 循环依赖基线；--update-baseline 生成",
            "cycles": [list(c) for c in lz],
            "top_level_cycles": [list(c) for c in tl],
        }
        os.makedirs(os.path.dirname(BASELINE), exist_ok=True)
        # newline="\n"：仓库 .gitattributes 是 eol=lf，Windows 文本模式默认写出 CRLF，
        # 每次 --update-baseline 都会制造一次纯行尾的脏 diff
        with open(BASELINE, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print("基线已更新：%d 条延迟边环，%d 条顶层环"
              % (len(lz), len(tl)))
        return 0
    top, lazy = build_graph()
    tl, lz = _cycles(top, lazy)
    print("顶层环 %d 条，延迟边环 %d 条" % (len(tl), len(lz)))
    for c in tl:
        print("  [顶层] " + " -> ".join(c + [c[0]]))
    for c in lz:
        print("  [延迟] " + ", ".join(c))
    return 0 if not tl else 1


if __name__ == "__main__":
    sys.exit(main())
