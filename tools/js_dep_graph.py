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

用法：python tools/js_dep_graph.py   →  tests/js/dep-graph.json + 摘要
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import js_graph  # noqa: E402

ROOT = js_graph.ROOT
OUT = os.path.join(ROOT, "tests", "js", "dep-graph.json")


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


def main():
    g = build()
    if not g:
        print("本机没有 node：分析器跑不了，不生成（保留现有快照）")
        return 2
    # 空转自检：图里文件节点太少说明路径搬了或分析器坏了，不拿空图覆盖快照
    if len(g["files"]) < 20:
        raise SystemExit("依赖图只有 %d 个文件节点（应 >=20）——不生成快照" % len(g["files"]))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(g, f, ensure_ascii=False, indent=1, sort_keys=True)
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
