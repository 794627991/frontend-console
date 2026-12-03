# -*- coding: utf-8 -*-
"""L0 静态门禁：模块图完整性 / 动态取用不回潮 / 存取器 / 依赖图门禁。

不依赖运行中的应用；纯源码扫描，每次提交必跑（秒级）。

全盘模块化阶段 3 之后（2026-12-03）各条的语义——原先是「window 挂载矩阵」时代的
规矩，模块导出不再上 window 后前提变了，钉的东西跟着变：

  M01  原「动态取用名 ⊆ window 挂载名」。挂载与动态取用（_g('x') / window['x']）
       都已不存在——现在钉的是**不回潮**（纯正则，不需要 node）：业务代码里不许
       再有这两种形态，也不许再往全局对象上挂模块导出，只留几处有名有姓的例外。
       全局对象的写入口全部认：window / globalThis / 一层直接别名（`const root =
       window`、`… ? window : globalThis`）的属性赋值，Object.assign /
       defineProperty / defineProperties、Reflect.set / Reflect.defineProperty。
       （2026-12-03 对抗审计 D：第一版只认 `window.X =`。）`self` 不在正则里——
       `var self = this` 太常见，逐行正则分不清局部；它归 M11 的 AST 检查
  M02  原「v4bridge 内 _g 调用点全部有字面量名」。_g 已删——钉 v4bridge.js 里没有它。
  M03  原「defineProperty 存取器成对且带 configurable」。window 上的存取器只剩
       回归受控入口 regress.js——钉它的定义模板 get/set/configurable 齐全，且
       别处不再有。
  M05  module 内无未声明写入、无白名单外自由引用、无给 import 绑定赋值。
  M07  原「modules.txt ↔ index.html 一致」。modules.txt 的职责被 import 图取代——
       钉 index.html 只引一个入口、磁盘上的模块全部从入口可达、import 的名字在
       目标文件真的导出了。
  M09  依赖图门禁（tools/check_graph）。
  M10  域间环 / 文件级环不新增（基线与 tests/test_module_exports 同一份）。
  M11  core/ 不依赖业务域；壳桥唯一入口 core/shell.js；没有顶层 await；外部全局
       名单里没有工程导出名。
  M12  tab 类型扩展点配对：extendTabKind('x', …) 的 x 都有 registerTabKind('x', …)
       （循环变量登记的清单会展开）。

M05 / M07 / M09 / M10 / M11 / M12 的数据来自同一份分析器输出（tools/js_graph.analyze，
AST 级）；node 不可用时它们记 SKIP（M01 / M02 / M03 是纯正则，照跑）。
"""
import functools
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
sys.path.insert(0, _HERE)
from cdp_lib import result          # noqa: E402,F401

_TOOLS = os.path.join(ROOT, "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
import js_graph  # noqa: E402

JS_DIR = os.path.join(ROOT, "web", "js")
V4BRIDGE = os.path.join(JS_DIR, "harness", "v4bridge.js")
REGRESS = os.path.join(JS_DIR, "regress.js")

# M01：整文件豁免。workerbase 是 head 里最先执行的同步 classic（fetch / EventSource
# 重写基座，本来就要往 window 上放东西，且不按 ESM 解析）；regress.js 是回归受控
# 入口（模块导出回到 window 的唯一出口，生成物）
M01_SKIP_FILES = {"workerbase.js", "regress.js"}
# M01：模块里有意写全局对象的名字 = js_graph.WINDOW_WRITE_NAMES（分析器 WINDOW_WRITE_OK
# 的 assign 名单；_HG_VER 是 index.html 内联脚本定义的页面级全局，harness 启动后更新它；
# V4P 经别名 root 写）。名单本体在 tools/js_graph.py——这里写字符串字面量会被回归
# 名单生成器当成回归脚本的取用
M01_WINDOW_OK = js_graph.WINDOW_WRITE_NAMES
_G_RE = re.compile(r"\b_g\s*\(")
# 写运算符：赋值（=，排除 == / ===；`=>` 也不是写）、逻辑赋值、复合赋值、自增自减
_WRITE_OP = r"(?:\?\?=|\|\|=|&&=|\*\*=|<<=|>>>?=|(?:[+\-*/%&|^])=|=(?![=>])|\+\+|--)"
_GLOBAL = r"(?:window|globalThis)"
WIN_IDX_RE = re.compile(r"\b(?:window|globalThis)\s*\[\s*['\"]")
# 变量下标写入：window[k] = v（字面量下标由 WIN_IDX_RE 报；读 window[k] 不算）
WIN_VARIDX_RE = re.compile(r"(?<![\w$.])(?:window|globalThis)\s*\[\s*[A-Za-z_$][\w$.]*\s*\]\s*%s" % _WRITE_OP)
# 全局对象的一层直接别名：`const root = window;` / `const root = typeof x !== 'undefined' ? window : globalThis;`
ALIAS_RE = re.compile(
    r"(?<![\w$.])(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:%s\s*;|typeof\s+[\w$.]+\s*!==?\s*['\"]undefined['\"]\s*\?\s*%s\s*:\s*%s\s*;)"
    % (_GLOBAL, _GLOBAL, _GLOBAL))
# 存取器 / 属性描述符挂到全局对象（M03：只许回归入口这么干）
DP_WIN_RE = re.compile(
    r"(?<![\w$.])(?:Object|Reflect)\s*\.\s*definePropert(?:y|ies)\s*\(\s*(?:window|globalThis)\b")
# 经库函数写全局对象：Object.assign / defineProperty / defineProperties、Reflect.set / Reflect.defineProperty
LIB_WIN_RE = re.compile(
    r"(?<![\w$.])(?:Object\s*\.\s*(?:assign|defineProperty|defineProperties)|Reflect\s*\.\s*(?:set|defineProperty))\s*\(\s*(?:window|globalThis)\b")
# 解构赋值的目标行：[window.a, window.b] = … / ({ x: window.c } = …)——行内全局对象的每个属性都算写入
DESTRUCT_RE = re.compile(r"^\s*[\[(].*[\])}]\s*%s" % _WRITE_OP)
BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")


def _mount_res(text):
    """「全局对象或它的一层别名」的三个匹配器：属性写入、任意属性访问、for…of / in 的目标。

    别名的名字取自本文件（逐文件扫）。"""
    names = sorted(set(ALIAS_RE.findall(text)) | {"window", "globalThis"},
                   key=lambda s: (-len(s), s))        # 长名在前：别名恰好是另一名的前缀时不被截胡
    g = r"(?<![\w$.])(?:%s)" % "|".join(map(re.escape, names))
    return (re.compile(r"%s\s*\.\s*([A-Za-z_$][\w$]*)\s*%s" % (g, _WRITE_OP)),
            re.compile(r"%s\s*\.\s*([A-Za-z_$][\w$]*)" % g),
            re.compile(r"\bfor\s*\(\s*(?:%s)\s*\.\s*([A-Za-z_$][\w$]*)\s+(?:of|in)\b" % g))


def _js_files():
    out = []
    for base, _dirs, files in os.walk(JS_DIR):
        for f in files:
            if f.endswith(".js"):
                out.append(os.path.join(base, f).replace(os.sep, "/"))
    return sorted(out)


def _read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def _code(src):
    """去掉块注释与整行 // 注释（行尾注释与字符串原样保留：宁可多报一处可疑）。"""
    src = BLOCK_COMMENT_RE.sub("", src)
    return "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("//"))


def m01_violations(text, rel):
    """一段（已去注释的）模块源码里违反 M01 的位置——纯正则、纯函数。

    tests/test_module_exports.py 拿同一批写入形态喂它：AST 层（M11）与这一层必须
    看到同样的东西，否则 node 不可用时这道兜底形同虚设（2026-12-03 对抗审计 D：
    原正则只认 `window.X =`）。"""
    bad = []
    mount_re, prop_re, for_re = _mount_res(text)
    for i, ln in enumerate(text.splitlines(), 1):
        if _G_RE.search(ln) or WIN_IDX_RE.search(ln) or WIN_VARIDX_RE.search(ln) or LIB_WIN_RE.search(ln):
            bad.append("%s:%d" % (rel, i))
        names = [m.group(1) for m in mount_re.finditer(ln)]
        if DESTRUCT_RE.match(ln):
            names += [m.group(1) for m in prop_re.finditer(ln)]
        else:
            names += for_re.findall(ln)
        for name in names:
            if name not in M01_WINDOW_OK:
                bad.append("%s:%d 全局对象挂载 %s=" % (rel, i, name))
    return bad


def m01_mount_matrix():
    """M01 静态：动态取用与全局对象挂载不回潮。"""
    files = _js_files()
    bad = []
    for p in files:
        base = os.path.basename(p)
        if base in M01_SKIP_FILES:
            continue
        rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
        bad += m01_violations(_code(_read(p)), rel)
    n = len(files)
    # 空转自检（2026-12-02 全盘模块化前置）：web/js 搬走后 files=0 → bad=[] → PASS
    if n < 20:
        return result("M01", "动态取用 / window 挂载不回潮", "L0", "P0", "FAIL",
                      "web/js 只扫到 %d 个 .js —— 路径可能搬走了，本门禁会空转" % n)
    return result("M01", "动态取用 / window 挂载不回潮", "L0", "P0",
                  "PASS" if not bad else "FAIL",
                  "扫 %d 个文件，违规 %d 处：%s" % (n, len(bad), bad[:10]))


def m02_dynamic_refs_source():
    """M02 静态：v4bridge.js 里不再有 _g（classic 时代的全局取用器）。"""
    text = _code(_read(V4BRIDGE)) if os.path.isfile(V4BRIDGE) else None
    if text is None:
        return result("M02", "v4bridge 无 _g 取用器", "L0", "P1", "FAIL", "找不到 web/js/harness/v4bridge.js")
    hits = [i for i, ln in enumerate(text.splitlines(), 1) if _G_RE.search(ln)]
    return result("M02", "v4bridge 无 _g 取用器", "L0", "P1",
                  "PASS" if not hits else "FAIL",
                  "残留行 %s" % hits[:5])


def m03_accessor_matrix():
    """M03 静态：window 上的存取器只剩回归受控入口，且模板齐全。"""
    files = _js_files()
    elsewhere, template = [], {"configurable": 0, "get": 0, "set": 0}
    for p in files:
        text = _code(_read(p))
        if not DP_WIN_RE.search(text):
            continue
        rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
        if os.path.basename(p) != "regress.js":
            elsewhere.append(rel)
    if os.path.isfile(REGRESS):
        src = _read(REGRESS)
        a = src.find("Object.defineProperty(window, name, {")
        block = src[a:src.find("});", a)] if a >= 0 else ""
        template = {"configurable": block.count("configurable: true"),
                    "get": block.count("get:"), "set": block.count("set:")}
    ok = not elsewhere and all(v == 1 for v in template.values())
    # 空转自检：files 扫空时同样判失败
    if len(files) < 20:
        ok = False
        elsewhere.append("web/js 只扫到 %d 个 .js（路径可能搬走了，本门禁会空转）" % len(files))
    return result("M03s", "window 存取器只剩回归入口", "L0", "P0",
                  "PASS" if ok else "FAIL",
                  "regress.js 模板 configurable=%d get=%d set=%d；别处定义=%s"
                  % (template["configurable"], template["get"], template["set"], elsewhere[:5]))


@functools.lru_cache(maxsize=1)
def _graph():
    return js_graph.analyze()


def _from_graph(cid, name, pri, kinds, note):
    """从分析器输出取若干问题类别下结论；node 不可用记 SKIP。

    空转自检：图里文件节点太少（web/js 搬走 / 分析器坏了）直接判 FAIL——
    「没检查」不是「没问题」。"""
    r = _graph()
    if not r:
        return result(cid, name, "L0", pri, "SKIP", "node 不可用，分析器跑不了")
    if r.get("files", 0) < 20:
        return result(cid, name, "L0", pri, "FAIL",
                      "依赖图只有 %s 个文件节点（应 >=20）——路径可能搬走了，本门禁会空转"
                      % r.get("files"))
    bad = {k: v for k, v in (r.get("problems") or {}).items() if k in kinds}
    detail = note + "；" + js_graph.fmt_problems(bad) if bad else note
    return result(cid, name, "L0", pri, "PASS" if not bad else "FAIL", detail[:600])


def m05_strict_no_implicit():
    """M05 静态：module 内无未声明写入 / 无白名单外自由引用 / 无给 import 绑定赋值。"""
    return _from_graph("M05", "module 内无未声明写入", "P1",
                       ("implicitWrites", "freeRefs", "importWrites"), "AST 级（eslint-scope）")


def m07_module_list_sync():
    """M07：index.html 单入口；磁盘模块全部可达；import 的名字在目标文件真的导出。"""
    r = _graph()
    if not r:
        return result("M07", "入口 ↔ 磁盘模块 ↔ import 名一致", "L0", "P1", "SKIP",
                      "node 不可用，分析器跑不了")
    return _from_graph("M07", "入口 ↔ 磁盘模块 ↔ import 名一致", "P1",
                       ("indexEntry", "orphan", "dangling", "missingExport", "undefinedExport",
                        "duplicateExport", "importForm", "parse"),
                       "入口 %s；模块 %s 个，可达 %s"
                       % (r.get("entry"), r.get("files"), r.get("reachable")))


def m09_graph_gate():
    """M09：依赖图门禁（tools/check_graph：分析器硬性问题 + 环基线 + 空转自检）。"""
    try:
        import check_graph
        res = check_graph.run()
    except Exception as e:
        return result("M09", "依赖图门禁", "L0", "P0", "SKIP", repr(e))
    fails = res.get("fail") or []
    return result("M09", "依赖图门禁", "L0", "P0",
                  "PASS" if not fails else "FAIL",
                  "fail=%s warn=%d" % (fails[:5], len(res.get("warn") or [])))


def _cycle_extra(r):
    """环基线的越界项（纯函数：沙箱里分析出来的图也能调，tests/test_module_exports 的
    变异自检靠它证明 M10 对「外域文件并入 harness 大环」会报）。

    文件级环看整个环的域集合（tools/js_graph.cycle_domains）：只看首文件时，别的域的
    文件并进 harness 大环不会报（2026-12-03 对抗审计 D）。"""
    got = js_graph.cycles_of(r)
    extra_domains = sorted(map(sorted, got - js_graph.DOMAIN_CYCLES_BASELINE))
    extra_files = [c for c in r.get("fileCycles", []) if js_graph.cycle_domains(c) != {js_graph.FILE_CYCLE_DOMAIN}]
    return got, extra_domains, extra_files


def m10_cycles_baseline():
    """M10：域间环 / 文件级环不新增。"""
    r = _graph()
    if not r:
        return result("M10", "环基线（域间 / 文件级）", "L0", "P1", "SKIP", "node 不可用，分析器跑不了")
    if r.get("files", 0) < 20:
        return result("M10", "环基线（域间 / 文件级）", "L0", "P1", "FAIL",
                      "依赖图只有 %s 个文件节点（应 >=20）——本门禁会空转" % r.get("files"))
    got, extra_domains, extra_files = _cycle_extra(r)
    return result("M10", "环基线（域间 / 文件级）", "L0", "P1",
                  "PASS" if not extra_domains and not extra_files else "FAIL",
                  "域间环 %d 组（基线 %d）；新增域间环=%s；越出 harness 的文件级环=%s"
                  % (len(got), len(js_graph.DOMAIN_CYCLES_BASELINE), extra_domains,
                     [{"环涉及域": sorted(js_graph.cycle_domains(c)),
                       "混进来的成员": js_graph.foreign_cycle_members(c)[:8]} for c in extra_files]))


def m11_core_pure_and_shell_bridge():
    """M11：core 纯净 / 壳桥唯一入口 / 无顶层 await / 外部名单不含工程导出名 /
    模块导出不上 window（写与读两个方向）。"""
    return _from_graph("M11", "core 纯净 + 壳桥收口 + 无顶层 await", "P0",
                       ("coreLeaks", "fcShellRefs", "topLevelAwait", "externalShadow", "windowWrites", "dynRefs",
                        "windowExportRef"),
                       "AST 级")


def m12_tab_kind_extension_pairing():
    """M12：tab 类型扩展点配对——extendTabKind 的每个 kind 都有宿主的 registerTabKind。

    2026-12-03 对抗审计 A：宿主登记有一处是循环变量（editor.js 的 8 个编辑器族
    kind），只看字面量的工具看不到。扩展只登记、宿主没登记时它永远滞留在
    core/tabs.js 的 _pendingExt 里，tabKindApi 取到 null，打开那类文件时抛
    TypeError——此前没有任何测试会报。"""
    return _from_graph("M12", "tab 类型扩展点配对", "P1", ("tabKindExt",),
                       "AST 级（循环清单展开）")


def run():
    return [m01_mount_matrix(), m02_dynamic_refs_source(),
            m03_accessor_matrix(), m07_module_list_sync(),
            m05_strict_no_implicit(), m09_graph_gate(),
            m10_cycles_baseline(), m11_core_pure_and_shell_bridge(),
            m12_tab_kind_extension_pairing()]


if __name__ == "__main__":
    import json as _j
    print(_j.dumps(run(), ensure_ascii=False, indent=2))
