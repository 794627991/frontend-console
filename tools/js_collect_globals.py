# -*- coding: utf-8 -*-
"""window 上合法的工程属性清单 → tests/js/app-globals.json（提交入库）。

全盘模块化阶段 3.4（2026-12-03）之前，本工具收集全部顶层声明喂给 ESLint 的
globals（classic script 的顶层声明自动成为全局，不喂就满屏假 no-undef）。
模块导出不再上 window 之后那份清单没有消费者了：ESLint 直接对全部模块开
no-undef，工程名一律走 import。

现在它回答另一个问题：**正常运行时，window 上属于本工程的属性有哪些**——
只有两类：
  · index.html 经典内联脚本**顶层**声明的名字与它挂到 window 上的属性（页面级全局）；
  · 模块里有意写全局对象的几处（启动标志、壳托盘入口、MonacoEnvironment、
    harness 版本号、V4P），与分析器的 windowWrites 白名单是同一份。
外加一份 regress_only：只在回归页（?regression=1）由 web/js/regress.js 挂回去的
回归取用名（含它的就绪标志）——正常运行时它们**不在** window 上。

两类名字都取自模块图分析器的输出（pageGlobals / allowedWindowWrites），这里不再
自己解析源码。2026-12-03 对抗审计 D：原来模块侧的名单是手抄的三个名字（漏了
_HG_VER 与 V4P），页面级全局用宽正则连内联脚本 IIFE 里的局部变量（now / el /
wkOk / uiOk）都收了进来。

清单是分析器结果的文本快照；「模块导出不许上 window」的机械门禁在
tests/test_module_exports.py（分析器的 windowWrites）。用它的地方：排查
「某个名字怎么在 window 上」，以及 tests/test_js_tooling.py 钉着它与分析器一致。

用法：python tools/js_collect_globals.py            →  tests/js/app-globals.json
      python tools/js_collect_globals.py --check    →  只比对、不写任何文件：清单与重新
                                                     算出的逐字节一致，静默退出 0；不一致
                                                     打印差异退出 2（没有 node 时没法比对，
                                                     同样退出 2 并写明原因——不算一致）
"""
import difflib
import json
import os
import re
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import js_graph  # noqa: E402

ROOT = js_graph.ROOT
OUT = os.path.join(ROOT, "tests", "js", "app-globals.json")
REGRESS_JS = os.path.join(ROOT, "web", "js", "regress.js")
REGRESS_KEY = "js/regress.js"          # 分析器里回归入口的键（相对 web/）
REGRESS_READY = "__FC_REGRESS_READY__"  # 回归入口的就绪标志：回归页上有，正常运行没有
_DIFF_LINES = 40       # --check 报差异时最多打印的行数：整份差异动辄上百行，头几行就够定位


def regress_names():
    """web/js/regress.js 的回归名单（它的 LIVE 数组）——独立于分析器的第二份口径。"""
    with open(REGRESS_JS, encoding="utf-8") as f:
        src = f.read()
    a = src.index("const LIVE = [")
    return set(re.findall(r"'([^']+)'", src[a:src.index("];", a)]))


def build():
    """返回要写入的清单；本机没有 node 返回 None。"""
    r = js_graph.analyze()
    if not r:
        return None
    page = set(r.get("pageGlobals") or ())
    allowed = r.get("allowedWindowWrites") or {}
    if not page or REGRESS_KEY not in allowed:
        raise SystemExit("分析器输出里没有页面级全局名单 / 回归入口的放行写入"
                         "（pageGlobals=%r，allowedWindowWrites 的键=%r）" % (sorted(page)[:5], sorted(allowed)))
    module_names = {n for f, names in allowed.items() if f != REGRESS_KEY for n in names}
    # 交叉校验：分析器展开循环清单得出的回归名单，与 regress.js 源码的 LIVE 数组必须一致
    # ——两边各算各的，谁错了这里都会红（分析器那边是沿作用域找 `for (const name of LIVE)`）
    live = regress_names()
    extra = set(allowed[REGRESS_KEY]) - live
    if live - set(allowed[REGRESS_KEY]) or extra != {REGRESS_READY}:
        raise SystemExit("回归入口写到全局对象的名字与分析器展开出的不一致：只在 LIVE 里=%s，"
                         "只在分析器里=%s" % (sorted(live - set(allowed[REGRESS_KEY])), sorted(extra)))
    exports = set()
    for info in r["graph"].values():
        exports.update(info["exports"])
    window_names = page | module_names
    return {
        "generated_note": "tools/js_collect_globals.py 生成，提交入库；正常运行时 window 上"
                          "属于本工程的属性（页面级全局 + 模块里有意写全局对象的几处），"
                          "名单取自模块图分析器",
        # index.html 经典内联脚本的顶层声明与它挂到 window 的属性
        "page_globals": sorted(page),
        # 模块里有意写全局对象的名字（分析器白名单放行的全部写入，regress.js 除外）
        "module_window_names": sorted(module_names),
        "window_names": sorted(window_names),
        # 只在回归页由 web/js/regress.js 写到全局对象上的名字（回归取用名 + 就绪标志）
        "regress_only": sorted(live | {REGRESS_READY}),
        # 自检：window 上不许有任何模块导出名（regress_only 除外——那是受控入口）
        "exports_leaked_to_window": sorted(exports & window_names - live),
    }


def render(data):
    """清单的文本形态。写盘与 --check 的比对共用它：格式只在这里定，比对问的才是「重跑会不会改文件」。"""
    return json.dumps(data, ensure_ascii=False, indent=1)


def stale_diff(text):
    """--check 的比对，只读：磁盘上的清单与 text 逐字节一致返回 None；否则返回要打印的差异
    （清单读不出来时是那一句原因）。"""
    rel = os.path.relpath(OUT, ROOT)
    try:
        with open(OUT, encoding="utf-8", newline="") as f:    # 原文照读：混进 CRLF 也要报出来
            disk = f.read()
    except (OSError, UnicodeDecodeError) as e:
        return "%s 读不出来，没法比对：%r" % (rel, e)
    if disk == text:
        return None
    diff = list(difflib.unified_diff(disk.splitlines(), text.splitlines(),
                                     fromfile=rel + " (on disk)", tofile=rel + " (rebuilt)",
                                     lineterm="", n=1))
    changed = sum(1 for ln in diff[2:] if ln[:1] in "+-")
    if not changed:
        # 逐字节不同、逐行相同：换行符（混进了 CRLF）或文件头（BOM）之类，没有逐行的差异可画
        return ("%s 与重新算出的不逐字节一致，逐行却没有差异——多半是换行符或文件头不同。"
                "重新生成：python tools/js_collect_globals.py" % rel)
    out = ["%s 过期了（%d 行不同）——重新生成：python tools/js_collect_globals.py" % (rel, changed)]
    out += diff[:_DIFF_LINES]
    if len(diff) > _DIFF_LINES:
        out.append("…（后面还有 %d 行）" % (len(diff) - _DIFF_LINES))
    return "\n".join(out)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    checking = "--check" in argv
    data = build()
    if not data:
        print("本机没有 node：分析器跑不了，%s"
              % ("没法比对（不算一致）" if checking else "不生成（保留现有清单）"))
        return 2
    if data["exports_leaked_to_window"]:
        raise SystemExit("模块导出出现在 window 上（不走 regress.js）：%s"
                         % data["exports_leaked_to_window"])
    text = render(data)
    if checking:
        why = stale_diff(text)
        if why is None:
            return 0            # 一致：不说话
        print(why)
        return 2
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print("window 上属于本工程的属性 %d 个；只在回归页挂回的 %d 个 → %s"
          % (len(data["window_names"]), len(data["regress_only"]),
             os.path.relpath(OUT, ROOT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
