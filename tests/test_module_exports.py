# -*- coding: utf-8 -*-
"""ES module 的顶层函数，只要别的文件在引用，就必须挂到 window 上。

背景（2026-12-01 用户实测「MCP 根本点不开」）：`web/js/sense.js` 是 ES module，
里面新加的 `mcpPopOpen` / `mcpStateRefresh` 没挂 window，harness/main.js 用
`window.mcpPopOpen(...)` 调不到、init.js 裸调 `mcpStateRefresh` 直接
ReferenceError。当时两道检查都没管到：
  · L0 的 M01 只查 `window[expr]` 这种**动态**取用是否在挂载清单里；
  · 我的单测把函数从源码里切出来放进 vm 执行，绕过了模块作用域。

模块里的顶层函数不会自动成为全局；传统脚本（非 module）的会。所以规则是：
某个 module 文件里有顶层 `function X`，没有任何地方 `window.X =`，而**别的文件**
用 `window.X` 或裸调 `X(`，并且 X 也不是某个传统脚本的顶层函数——那就是漏挂。

刻意收窄，宁可漏报不误报（存量代码必须零命中）：
  · 只看 function 声明，不看 const/let（变量名撞车太多）；
  · 定义行本身（`function X(`、对象方法 `X(...) {`）不算引用；
  · 引用方自己声明了同名函数/变量的不算（那是它自己的那份）；
  · 注释行不算。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
sys.path.insert(0, os.path.join(ROOT, "tools"))


def _rel(path):
    return os.path.relpath(path, WEB).replace(os.sep, "/")


def _all_js():
    out = []
    for dp, _d, fs in os.walk(os.path.join(WEB, "js")):
        for f in fs:
            if f.endswith(".js"):
                out.append(_rel(os.path.join(dp, f)))
    return sorted(out)


def _code_lines(rel):
    """去掉整行注释。带块注释的行原样保留（保守：多算一行引用也只是多一处候选）。"""
    with open(os.path.join(WEB, rel), encoding="utf-8", errors="replace") as f:
        out = []
        for ln in f.read().splitlines():
            s = ln.strip()
            if s.startswith("//") or s.startswith("/*") or s.startswith("*"):
                continue
            out.append(ln)
        return out


def _module_files():
    p = os.path.join(ROOT, "tests", "js", "modules.txt")
    with open(p, encoding="utf-8") as f:
        return {ln.strip() for ln in f if ln.strip()}


TOP_FN = re.compile(r"^(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(")
ANY_DECL = re.compile(r"\b(?:function\s+|(?:const|let|var)\s+)([A-Za-z_$][\w$]*)")
MOUNT = re.compile(r"window\.([A-Za-z_$][\w$]*)\s*=(?!=)")
DEFINE_PROP = re.compile(r"Object\.defineProperty\(\s*window\s*,\s*['\"]([\w$]+)['\"]")
DEF_LINE = re.compile(r"^(?:async\s+)?(?:function\s+)?[A-Za-z_$][\w$]*\s*\([^)]*\)\s*\{\s*$")
# 裸引用的两种形态：
#   · 调用 `X(`；
#   · **当回调传入**：`setInterval(X, 30000)` / `.then(X)` 这类注册回调的位置上
#     第一个实参是裸函数名（后面不带括号）。只认调用的话，`setInterval(mcpStateRefresh, …)`
#     这种漏挂就全靠别处碰巧带括号才抓得到。
# 刻意**不**泛化成「任何当值传递」：试过，通用名（sid / sub / state / open）在别的
# 文件里是形参或局部变量，立刻冒出 4 处误报。要彻底分辨得靠语法树的作用域分析
# （L0 的 M05 已经在做，将来可复用它的自由引用表），这里不做。
BARE_REF = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(")
CALLBACK_REF = re.compile(
    r"\b(?:setInterval|setTimeout|requestAnimationFrame|requestIdleCallback)\(\s*"
    r"([A-Za-z_$][\w$]*)\s*,"
    r"|\baddEventListener\(\s*['\"][^'\"]+['\"]\s*,\s*([A-Za-z_$][\w$]*)\s*[,)]")
WIN_REF = re.compile(r"\bwindow\.([A-Za-z_$][\w$]*)")


def unmounted_module_functions():
    files = _all_js()
    mods = _module_files()
    src = {p: _code_lines(p) for p in files}
    # 每个文件的声明表只算一次
    decls = {p: set(sum((ANY_DECL.findall(ln) for ln in lines), []))
             for p, lines in src.items()}

    mounted, classic_top = set(), set()
    # 引用索引：名字 -> 引用了它的文件集合（裸调用 / window.取用）。
    # **扫一遍全部文件建索引**，不要拿每个候选名字去扫全部文件——后者几千个名字 ×
    # 三万行，要半分钟；这样不到一秒。
    bare_ref, dotted_ref = {}, {}
    for p, lines in src.items():
        for ln in lines:
            if "window." in ln:
                mounted.update(MOUNT.findall(ln))
                mounted.update(DEFINE_PROP.findall(ln))
                for name in WIN_REF.findall(ln):
                    dotted_ref.setdefault(name, set()).add(p)
            if p not in mods and (ln.startswith("function ") or ln.startswith("async function ")):
                m = TOP_FN.match(ln)               # 传统脚本：顶层函数是真全局
                if m:
                    classic_top.add(m.group(1))
            s = ln.strip()
            if s.startswith(("function ", "async function ")) or DEF_LINE.match(s):
                continue                            # 定义行不是引用
            for name in BARE_REF.findall(ln):
                bare_ref.setdefault(name, set()).add(p)
            for a, b in CALLBACK_REF.findall(ln):
                bare_ref.setdefault(a or b, set()).add(p)

    findings = []
    for p in sorted(mods):
        if p not in src:
            continue
        for ln in src[p]:
            m = TOP_FN.match(ln)
            if not m:
                continue
            x = m.group(1)
            if x in mounted or x in classic_top:
                continue
            users = {q for q in (dotted_ref.get(x, set()) | bare_ref.get(x, set()))
                     if q != p and x not in decls[q]}   # 引用方自己声明了同名的不算
            if users:
                findings.append((p, x, sorted(users)))
    return findings


def test_scan_is_not_empty():
    """空转自检（2026-12-02 全盘模块化前置）。

    `_all_js()` 扫 `web/js` 扫不到文件时，`unmounted_module_functions()` 返回空
    → 主守卫「零命中=通过」。这里钉文件数下限（当前 99 个，取 20 留余量）。
    前端搬目录后先跑这一条。"""
    n = len(_all_js())
    assert n >= 20, "web/js 下只扫到 %d 个 .js —— 路径可能搬走了，漏挂守卫会空转" % n


def test_module_functions_used_across_files_are_mounted():
    bad = unmounted_module_functions()
    assert bad == [], "\n".join(
        "%s 里的顶层函数 %s 被别的文件引用，却没有 window.%s = 挂载（ES module 的顶层函数"
        "不会自动成为全局）：被 %s 引用" % (p, x, x, ", ".join(u)) for p, x, u in bad)


def test_mcp_popup_functions_are_mounted():
    """直接钉住这次出事的那两个名字。"""
    sense = "\n".join(_code_lines("js/sense.js"))
    assert "window.mcpPopOpen = mcpPopOpen;" in sense
    assert "window.mcpStateRefresh = mcpStateRefresh;" in sense
    main = "\n".join(_code_lines("js/harness/main.js"))
    assert "window.mcpPopOpen(e.currentTarget);" in main
    assert "else if (k === 'mcp') window.mcpPopOpen(_hgMoreBtn);" in main
