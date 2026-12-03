# -*- coding: utf-8 -*-
"""前端模块图在 Python 侧的唯一入口：跑分析器、给出基线。

分析器本体是 tools/js-tooling/analyze-modules.mjs（AST 级，espree + eslint-scope，
与 ESLint 共用同一份外部全局名单）。守卫（tests/test_module_exports.py）、
L0 静态门禁（tests/regression/test_l0_static.py）、tools/check_graph.py、
tools/js_dep_graph.py 都经这里取同一份 JSON，不在各处各写一套解析。

全盘模块化阶段 3.4（2026-12-03）之前的职责划分是：js_collect_globals 收全局名
清单、js_dep_graph 用正则猜引用、L0 M01 查「动态取用 ⊆ window 挂载」。模块导出
不再上 window 之后，这些前提都没了——现在只有一张图：import / export。
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANALYZER = os.path.join(ROOT, "tools", "js-tooling", "analyze-modules.mjs")
NODE = shutil.which("node")

# ---- 基线：只许缩小。消掉一组环之后回来把它删掉（守卫会先变红提醒你）----
# 域间环（域 = web/js 下的一级目录；根目录的文件算 root）
DOMAIN_CYCLES_BASELINE = {frozenset(("doc", "harness", "net")), frozenset(("editor", "term"))}
# 文件级环只许 harness 域内部那一簇（它本来就是稠密互调的一组）
FILE_CYCLE_DOMAIN = "harness"
# L0 M01（纯正则兜底，node 不可用时也跑）认可的全局对象写入名 = 分析器
# WINDOW_WRITE_OK 的 assign 名单。放在这里而不放在 tests/regression/ 下：回归名单
# 生成器会扫 tests/regression/*.py 的字符串字面量，把 'V4P' 当成回归脚本对界面函数
# 的取用。两份名单是否一致由 tests/test_module_exports.py::
# test_regex_and_ast_window_whitelists_agree 钉着
WINDOW_WRITE_NAMES = frozenset({"__FC_BOOTED__", "MonacoEnvironment", "openSettingsPanel", "_HG_VER", "V4P"})
# 分析器认定的硬性问题类别——新增类别时不许悄悄不查
HARD_PROBLEMS = {
    "parse", "indexEntry", "orphan", "dangling", "missingExport", "undefinedExport",
    "duplicateExport", "importForm", "topLevelAwait", "windowWrites", "fcShellRefs", "dynRefs",
    "importWrites", "freeRefs", "implicitWrites", "coreLeaks", "externalShadow",
    "tabKindExt",       # tab 类型扩展点没配对（2026-12-03 对抗审计 A）
    "windowExportRef",  # 读 window.<模块导出名>——导出不上 window，读到的是 undefined（审计 D）
}


def available():
    return bool(NODE)


def cycle_domains(cyc):
    """一个文件级环涉及的**全部**域（分析器 fileCycles 的一项）。

    2026-12-03 对抗审计 D：三处守卫（test_module_exports / L0 M10 / check_graph）原来
    都只看 `domain`——排序后首文件的域。harness 之后的域的文件（net/proxy-panel.js）
    并进 harness 大环，首文件还是 harness，到处全绿。判定一律用这个函数：环里有
    任何成员不在 FILE_CYCLE_DOMAIN 里就算「harness 外的文件级环」。"""
    return set(cyc.get("domains") or [cyc.get("domain")])


def foreign_cycle_members(cyc):
    """文件级环里不在允许域内的成员（报错时点名用）。"""
    return [f for f in cyc.get("files", []) if f.split("/")[1] != FILE_CYCLE_DOMAIN]


def analyze(web_root=None, extra_globals=None):
    """跑一次分析器，返回它的 JSON；本机没有 node 返回 None。

    web_root：另一个工程根（其下有 web/）——变异自检的沙箱；不传就是本工程。
    extra_globals：往分析器的外部全局名单里追加的逗号分隔名字（只有变异自检用）。
    临时产物：无（分析器只读）。"""
    if not NODE:
        return None
    env = dict(os.environ)
    env.pop("FC_FE_ROOT", None)
    env.pop("FC_FE_EXTRA_GLOBALS", None)
    if web_root is not None:
        env["FC_FE_ROOT"] = str(web_root)
    if extra_globals:
        env["FC_FE_EXTRA_GLOBALS"] = extra_globals
    code = "import(%s).then((m) => process.stdout.write(JSON.stringify(m.default)))" \
        % json.dumps(Path(ANALYZER).as_uri())
    r = subprocess.run([NODE, "-e", code], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("前端模块图分析器没跑起来：\n" + (r.stderr or "")[-3000:])
    return json.loads(r.stdout)


def cycles_of(r):
    return {frozenset(c) for c in r.get("domainCycles", [])}


def fmt_problems(problems):
    return "\n".join("  %s: %s" % (k, json.dumps(v, ensure_ascii=False))
                     for k, v in sorted(problems.items()))
