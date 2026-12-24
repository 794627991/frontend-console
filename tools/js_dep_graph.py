# -*- coding: utf-8 -*-
"""前端依赖图快照：把分析器的结果落成 tests/js/dep-graph.json（提交入库）。

全盘模块化阶段 3.4（2026-12-03）之前，本工具靠「标识符全词出现」猜谁引用了谁
（不装 AST，分不清局部变量与跨文件调用）——那是 classic script 共享全局时代的
选料地图。现在跨文件引用只有 import / export 一种形态，图是精确的：

  imports        {目标文件: [import 的导出名]}（含再导出；动态 import 的字面量）
  exports        该模块的导出名
  fanout / fanin 扇出 / 扇入（静态 import 的条数）
  domainEdges    域级依赖矩阵（域 = web/js 下的一级目录；根目录文件算 root）
  domainCycles / fileCycles   域间环 / 文件级环（强连通分量）

数据来源与门禁、守卫是同一份：tools/js_graph.analyze()（分析器
tools/js-tooling/analyze-modules.mjs）。本工具只负责落盘，方便人读与 diff。

用法：python tools/js_dep_graph.py            →  tests/js/dep-graph.json + 摘要
      python tools/js_dep_graph.py --check    →  只比对、不写任何文件：快照与重新算出的
                                                 逐字节一致，静默退出 0；不一致打印差异
                                                 退出 2（没有 node 时没法比对，同样退出 2
                                                 并写明原因——不算一致）
"""
import difflib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import js_graph  # noqa: E402

ROOT = js_graph.ROOT
OUT = os.path.join(ROOT, "tests", "js", "dep-graph.json")
_DIFF_LINES = 40       # --check 报差异时最多打印的行数：整份差异动辄上千行，头几行就够定位


def build():
    """返回要写入的图快照；本机没有 node 返回 None。"""
    r = js_graph.analyze()
    if not r:
        return None
    return {
        "generated_note": "tools/js_dep_graph.py 生成，提交入库；数据来自 "
                          "tools/js-tooling/analyze-modules.mjs（AST 级 import 图）",
        "entry": r["entry"], "classicTags": r["classicTags"],
        "files": r["graph"],
        "domainEdges": r["domainEdges"],
        "domainCycles": r["domainCycles"],
        "fileCycles": r["fileCycles"],
        "fanout": r["fanout"], "fanin": r["fanin"],
    }


def render(g):
    """快照的文本形态。写盘与 --check 的比对共用它：格式只在这里定，比对问的才是「重跑会不会改文件」。"""
    return json.dumps(g, ensure_ascii=False, indent=1, sort_keys=True)


def stale_diff(text):
    """--check 的比对，只读：磁盘上的快照与 text 逐字节一致返回 None；否则返回要打印的差异
    （快照读不出来时是那一句原因）。"""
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
                "重新生成：python tools/js_dep_graph.py" % rel)
    out = ["%s 过期了（%d 行不同）——重新生成：python tools/js_dep_graph.py" % (rel, changed)]
    out += diff[:_DIFF_LINES]
    if len(diff) > _DIFF_LINES:
        out.append("…（后面还有 %d 行）" % (len(diff) - _DIFF_LINES))
    return "\n".join(out)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    checking = "--check" in argv
    g = build()
    if not g:
        print("本机没有 node：分析器跑不了，%s"
              % ("没法比对（不算一致）" if checking else "不生成（保留现有快照）"))
        return 2
    # 空转自检：图里文件节点太少说明路径搬了或分析器坏了，不拿空图覆盖快照
    if len(g["files"]) < 20:
        raise SystemExit("依赖图只有 %d 个文件节点（应 >=20）——不生成快照" % len(g["files"]))
    text = render(g)
    if checking:
        why = stale_diff(text)
        if why is None:
            return 0            # 一致：不说话
        print(why)
        return 2
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    fin = g["fanin"]
    leaves = sorted(f for f in g["files"] if not fin.get(f))
    print("图已写入 %s：%d 模块（入口 %s；classic %s）；域间环 %d 组；文件级环 %d 个"
          % (os.path.relpath(OUT, ROOT), len(g["files"]), ", ".join(g["entry"]),
             ", ".join(g["classicTags"]), len(g["domainCycles"]), len(g["fileCycles"])))
    # 无人 import 的模块（只有入口引它，或根本没人引）：结构演进时最先值得看
    print("零扇入的模块 %d 个：%s" % (len(leaves), ", ".join(leaves[:12])
                                       + (" …" if len(leaves) > 12 else "")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
