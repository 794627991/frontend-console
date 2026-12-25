# -*- coding: utf-8 -*-
"""依赖图门禁（L0 的 M09 消费）：前端模块图的结构校验。

用法：
    python tools/check_graph.py            # 人读输出，FAIL 退出码 1
    python tools/check_graph.py --json     # 机器可读
    python tools/check_graph.py --update-baseline
    python tools/check_graph.py --help     # 只显示用法，不跑分析

全盘模块化阶段 3.4 之后图只有一张：import / export。本工具不再自己解析源码，
拿 tools/js_graph.analyze()（分析器的 JSON）下结论。

检查项（硬规则，FAIL 阻断；防御性——正常迭代应恒 0）：
  1. 分析器报出的全部硬性问题（解析失败 / 入口不唯一 / 孤儿模块 / 悬空说明符 /
     import 的名字在目标文件没导出 / 顶层 await / 模块导出上 window / 业务代码
     裸摸 window.fcShell / 给 import 绑定赋值 / 白名单外的自由引用 / 对未声明
     名字的写入 / core 依赖业务域 / 外部名单混进工程导出名）。
  2. 域间环、文件级环不新增（基线在 tools/js_graph：只许缩小）。文件级环看的是
     **整个环**的域集合——只看首文件时别的域并进 harness 大环不会报。
  3. 空转自检：图里文件节点 < 20 直接判失败——「没检查」不是「没问题」。

趋势项（WARN，不阻断）：扇出 / 扇入相对基线的变化（记录结构演进，供人工审视）。

原版本靠 js_dep_graph 的全词正则猜引用，规则 1「悬挂引用」的判定也来自那份
启发式；真正拦「漏挂载 / 未声明引用」的是 AST 级检查——现在那份检查就是本工具
的数据源，两层合成一层。
"""
import json
import os
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import js_graph  # noqa: E402

ROOT = js_graph.ROOT
BASELINE = os.path.join(ROOT, "tests", "js", "dep-graph-baseline.json")


def _build_graph():
    """当前模块图（分析器的 JSON）；本机没有 node 时是 None。"""
    return js_graph.analyze()


def run():
    r = _build_graph()
    fail, warn = [], []

    # 0) 空转自检：web/js 搬走或分析器没跑起来 →
    # 下面所有规则零命中 → PASS。这不是「没问题」，是「没检查」。直接判失败。
    if not r or r.get("files", 0) < 20:
        n = (r or {}).get("files", 0)
        return {"ok": False,
                "fail": [{"kind": "empty-scan",
                          "detail": "web/js 只生成 %s 个文件节点（应 >=20）——"
                                    "路径可能搬走了或 node 不可用，依赖图门禁会空转"
                                    % (n if r else "0（分析器没有输出）")}],
                "warn": warn, "files": n, "fanout": {}, "fanin": {}}

    # 1) 分析器的硬性问题，一项一条
    for kind, items in sorted((r.get("problems") or {}).items()):
        fail.append({"kind": kind, "count": len(items),
                     "detail": json.dumps(items[:8], ensure_ascii=False)[:400]})

    # 2) 环：域间环与文件级环不新增
    got_cycles = js_graph.cycles_of(r)
    extra = got_cycles - js_graph.DOMAIN_CYCLES_BASELINE
    if extra:
        fail.append({"kind": "domain-cycle",
                     "detail": "新增域间环（基线只许缩小）：%s" % sorted(map(sorted, extra))})
    for c in r.get("fileCycles", []):
        # 看整个环的域集合，不是排序后首文件的域（tools/js_graph.cycle_domains）
        if js_graph.cycle_domains(c) != {js_graph.FILE_CYCLE_DOMAIN}:
            fail.append({"kind": "file-cycle", "detail": "文件级环越出 %s（环涉及域 %s；混进来的成员 %s）：%s" % (
                js_graph.FILE_CYCLE_DOMAIN, sorted(js_graph.cycle_domains(c)),
                js_graph.foreign_cycle_members(c)[:6],
                json.dumps(c.get("files"), ensure_ascii=False)[:300])})

    # 3) 趋势：扇出/扇入 vs 基线
    fan, fin = r.get("fanout") or {}, r.get("fanin") or {}
    if os.path.isfile(BASELINE):
        try:
            with open(BASELINE, encoding="utf-8") as fh:
                base = json.load(fh)
            bfan, bfin = base.get("fanout") or {}, base.get("fanin") or {}
            for f, n in sorted(fan.items()):
                if f in bfan and abs(n - bfan[f]) >= 3:
                    warn.append({"kind": "fanout-change", "file": f,
                                 "before": bfan[f], "after": n})
            for f, n in sorted(fin.items()):
                if f in bfin and abs(n - bfin[f]) >= 3:
                    warn.append({"kind": "fanin-change", "file": f,
                                 "before": bfin[f], "after": n})
        except Exception as e:
            warn.append({"kind": "baseline-read", "err": repr(e)})
    else:
        warn.append({"kind": "baseline-missing", "path": BASELINE})

    return {"ok": not fail, "fail": fail, "warn": warn,
            "files": r["files"], "fanout": fan, "fanin": fin}


def update_baseline(res):
    payload = {"generated_note": "check_graph --update-baseline 生成；扇出/扇入趋势基线",
               "fanout": res["fanout"], "fanin": res["fanin"]}
    os.makedirs(os.path.dirname(BASELINE), exist_ok=True)
    with open(BASELINE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1, sort_keys=True)


def main():
    if "--help" in sys.argv or "-h" in sys.argv:
        print("用法: python tools/check_graph.py [--json | --update-baseline | --help]")
        print("  --json            输出机器可读结果")
        print("  --update-baseline 重刷扇出/扇入趋势基线")
        print("  --help            显示本帮助（不跑依赖图分析）")
        return 0
    res = run()
    if "--update-baseline" in sys.argv:
        update_baseline(res)
        print("基线已更新: %s" % os.path.relpath(BASELINE, ROOT))
        return 0
    if "--json" in sys.argv:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print("依赖图门禁：%d 文件" % res["files"])
        for x in res["fail"]:
            print("  FAIL", json.dumps(x, ensure_ascii=False)[:400])
        for x in res["warn"]:
            print("  WARN", json.dumps(x, ensure_ascii=False)[:200])
        print("结论:", "PASS" if res["ok"] else "FAIL")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
