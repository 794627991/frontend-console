# -*- coding: utf-8 -*-
"""前端脚本清单：index.html 引用的脚本 ↔ 磁盘上的模块，落成三份文本清单。

    tests/js/loaded.txt     index.html 按 document 顺序引用的脚本（相对 web/）
    tests/js/orphans.txt    磁盘上有、但从入口不可达的（疑似死文件）
    tests/js/modules.txt    从入口可达的 ES 模块（相对 web/），不含同步 classic

全盘模块化阶段 3 之后 index.html 只有两个 web/js 标签：同步 classic 的
workerbase.js（必须在 head 里最先执行）与唯一入口 main.js（type="module"）。
其余模块全在 main.js 的 import 图里——所以「可达」由分析器
（tools/js_graph.analyze()）给出，不再用正则扫 import 语句。

这些清单是分析器结果的**文本快照**，给人读、给 diff 看；机械门禁在
tests/test_module_exports.py（同一份数据，带变异自检）。模块化一期时
modules.txt 还是 eslint sourceType 与全局名清单的单一真源——那两个消费者
已经没了（全部模块按 ESM 解析、全局名清单退役）。

    python tools/js_script_manifest.py            # 重新生成三份清单
    python tools/js_script_manifest.py --check    # 只比对磁盘上的清单，不写任何文件；
                                                  # 不一致退出 1（tests/test_js_tooling.py 用）

`--check` 的由来（2026-12-03 对抗审计 D）：守卫测试原来直接调 main() 重新生成再
比较——清单过期时测试是红了，但磁盘上的清单同时被悄悄改成新内容，下次跑就绿，
过期这件事只红一次。守卫不该改它看守的对象。

`--check` 只比对**入库**的清单（TRACKED）。loaded / orphans 是本地产物——.gitignore
里有 /tests/js/loaded.txt 与 /tests/js/orphans.txt（2026-11-18 起），仓库里从来没有
这两份。改成 --check 之后测试还在直接读 tests/js/loaded.txt：本机一直有那份产物，
全量全绿；干净检出上文件不存在，必红（2026-12-03 提交前核对忽略项时发现——原来
调 main() 的写法会自己先生成再读，所以从没暴露）。它们的断言用 check() 返回的 data。
"""
import os
import re
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import js_graph  # noqa: E402

ROOT = js_graph.ROOT
OUT = os.path.join(ROOT, "tests", "js")
WEB = os.path.join(ROOT, "web")
FILES = (("loaded.txt", "loaded"), ("orphans.txt", "orphans"), ("modules.txt", "modules"))
# 入库的快照只有 modules.txt；--check / 守卫只比对它（见文件头）
TRACKED = ("modules.txt",)


def parse_script_tags(html):
    """返回 [(src, is_module)]，按文档顺序。src 为 index.html 原始引用
    （含 ?v= 查询串），is_module 由标签是否带 type="module" 判定。"""
    out = []
    for tag in re.findall(r"<script\b[^>]*>", html):
        m = re.search(r'src="([^"]+)"', tag)
        if m:
            out.append((m.group(1), 'type="module"' in tag))
    return out


def _on_disk():
    """磁盘上 web/js 下的全部 .js（相对 web/，正斜杠）。"""
    out = set()
    for root, _dirs, files in os.walk(os.path.join(WEB, "js")):
        for fn in files:
            if fn.endswith(".js"):
                out.add(os.path.relpath(os.path.join(root, fn), WEB).replace(os.sep, "/"))
    return out


def _render(name, lines):
    return "\n".join(lines) + "\n"


def collect():
    """算出三份清单（不写文件）。扫空 / 读不到就 SystemExit——绝不产出空清单。"""
    try:
        with open(os.path.join(WEB, "index.html"), encoding="utf-8") as f:
            html = f.read()
    except OSError as e:
        raise SystemExit("读不到 %s/web/index.html（%r）——不算清单" % (WEB, e))
    loaded, entries, classics = [], [], []
    for src, is_module in parse_script_tags(html):
        src = src.split("?")[0]
        if not src.startswith("web/"):
            continue
        rel = os.path.relpath(src, WEB).replace(os.sep, "/")
        loaded.append(rel)
        (entries if is_module else classics).append(rel)
    on_disk = _on_disk()

    # 空转自检（2026-12-02 对抗审计 P1-2）：web/js 扫空时三份清单都会被写成
    # 空的且 return 0。扫空必须报错而不是产出空清单。
    if len(on_disk) < 20:
        raise SystemExit(
            "web/js 只扫到 %d 个 .js（应 >=20）——路径可能搬走了，"
            "不生成清单" % len(on_disk))

    r = js_graph.analyze()
    if not r:
        raise SystemExit("本机没有 node：分析器跑不了，算不出可达集合，不生成清单")
    # 可达集合的口径 = 模块图里的全部模块（分析器已判「磁盘上不可达的」为 orphan）
    # ∪ index.html 的 classic 标签（它们不按 ESM 解析，不在图里）。键都是相对 web/
    reach = set(r["graph"])
    reachable = reach | set(r["classicTags"])
    return {"loaded": loaded, "orphans": sorted(on_disk - reachable), "modules": sorted(reach),
            "entries": entries, "classics": classics, "on_disk": len(on_disk)}


def check():
    """磁盘上入库的清单（TRACKED）与重新算出的逐字节一致 → 返回过期的清单名
    （空 = 一致）。不写文件。返回的 data 另带 loaded / orphans 的算出值，断言用它，
    不读那两份不入库的产物。"""
    data = collect()
    stale = []
    for fname, key in FILES:
        if fname not in TRACKED:
            continue
        p = os.path.join(OUT, fname)
        try:
            with open(p, encoding="utf-8", newline="") as f:
                disk = f.read()
        except OSError:
            disk = None
        if disk != _render(fname, data[key]):
            stale.append(fname)
    return stale, data


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check" in argv:
        stale, data = check()
        print("index.html 引用 %d 个脚本（入口 %s；classic %s）；磁盘 %d 个 js；模块图 %d 个；未引用 %d 个"
              % (len(data["loaded"]), ", ".join(data["entries"]), ", ".join(data["classics"]),
                 data["on_disk"], len(data["modules"]), len(data["orphans"])))
        if stale:
            print("清单过期：%s——重新生成：python tools/js_script_manifest.py" % " ".join(stale))
            return 1
        print("入库的清单（%s）与磁盘一致" % " ".join(TRACKED))
        return 0
    data = collect()
    os.makedirs(OUT, exist_ok=True)
    for fname, key in FILES:
        with open(os.path.join(OUT, fname), "w", encoding="utf-8", newline="") as f:
            f.write(_render(fname, data[key]))
    print("index.html 引用 %d 个脚本（入口 %s；classic %s）；磁盘 %d 个 js；"
          "模块图 %d 个；未引用 %d 个"
          % (len(data["loaded"]), ", ".join(data["entries"]), ", ".join(data["classics"]),
             data["on_disk"], len(data["modules"]), len(data["orphans"])))
    for o in data["orphans"]:
        print("  未被入口引用：" + o)
    return 0


if __name__ == "__main__":
    sys.exit(main())
