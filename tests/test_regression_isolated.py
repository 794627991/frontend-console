# -*- coding: utf-8 -*-
"""回归套件里**不依赖运行中应用**的两块，拉进全量 pytest 常跑。

`tests/regression/` 整体被全量 pytest `--ignore`——L1（连后端的部分）/ L2 / L3 会
连正在运行的应用、建会话发消息，只能由用户发起。但其中有两块本来就不碰应用：

  L0 静态门禁（test_l0_static.run）        模块图完整性、动态取用不回潮、环基线…
  L1 的 M04 冷启动探针 + M04b CDP 路径      headless Chrome + 静态服务（/api/ 全返回
                                           假 JSON），不读真实锚点、不耗额度

全盘模块化阶段 3 之后回归脚本取界面函数的整条链（回归受控入口 web/js/regress.js →
就绪判据 → cdp_lib.Page）只在这里能得到不依赖应用的端到端验证，所以值得常跑。
需要 node（L0 靠分析器）与 Chrome/Edge（探针）；缺了就 skip 并说明。
临时产物落工程内：pytest 身份下 app_state 把临时目录钉进 .temp，headless 的
profile 经 boot_probe.tmp_base() 也在 .temp。
"""
import importlib.util
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REG = os.path.join(ROOT, "tests", "regression")
for p in (REG, os.path.join(ROOT, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

HAS_NODE = bool(shutil.which("node"))


def _load(name):
    spec = importlib.util.spec_from_file_location("_reg_" + name[:-3], os.path.join(REG, name))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.skipif(not HAS_NODE, reason="本机没有 node（L0 靠模块图分析器）")
def test_l0_static_gates_all_pass():
    rows = _load("test_l0_static.py").run()
    bad = [(r["id"], r["status"], r.get("detail", "")) for r in rows if r["status"] != "PASS"]
    skipped = [r["id"] for r in rows if r["status"] == "SKIP"]
    assert not bad, "\n".join("%s %s：%s" % b for b in bad)
    assert not skipped, "L0 有条目被跳过（分析器没跑起来？）：%s" % skipped
    assert len(rows) >= 8


def _chrome():
    return _load("boot_probe.py")._find_chrome()


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_l1_boot_without_backend():
    """L1 的 M04（冷启动探针）、M04b（CDP 库路径）、M04c（模块图失败时的可见提示）、
    M04d（启动壳不早于界面可用退场）——都不读真实锚点、不连应用。"""
    mod = _load("test_l1_boot.py")
    rows = {r["id"]: r for r in (mod.m04_boot_clean(), mod.m04b_cdp_paths_without_backend(),
                                 mod.m04c_boot_fault_shows_error(), mod.m04d_splash_waits_for_ui())}
    for cid in ("M04", "M04b", "M04c", "M04d"):
        r = rows[cid]
        assert r["status"] == "PASS", "%s %s：%s" % (cid, r["status"], r.get("detail"))


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_probe_catches_an_export_mounted_outside_the_regress_list(tmp_path):
    """变异自检（2026-12-03 对抗审计 D，B1n–B4n）：把**不在回归名单里**的导出挂回
    window——原来 M04b 只查回归名单，四种写法全绿；静态检查当时只认 `window.X =`。
    现在 M04b 查全部导出名且与写法无关：沙箱副本上各挂一个，必须全部被点名。
    副本落工程内 .temp，不碰真实源码、不读真实锚点。"""
    web = tmp_path / "web"
    shutil.copytree(os.path.join(ROOT, "web", "js"), web / "js")
    shutil.copy2(os.path.join(ROOT, "web", "index.html"), web / "index.html")
    mod = _load("test_l1_boot.py")
    base = mod.m04b_cdp_paths_without_backend(root=str(tmp_path))
    assert base["status"] == "PASS", "对照：没改坏的副本 M04b 应通过：%s" % base.get("detail")
    for rel, code in (
            ("sys/updater-ui.js", "globalThis.FC_UPDATE = FC_UPDATE;"),                    # B1n
            ("tools/bit-calc.js", "const _w = window; _w.buildBitCalcTab = buildBitCalcTab;"),   # B2n 别名
            ("net/proxy-panel.js", "Object.assign(window, { buildProxyTab });"),           # B3n
            ("editor/editor.js", "const _k = 'openFileSmart'; window[_k] = openFileSmart;")):   # B4n 变量键
        with open(web / "js" / rel, "a", encoding="utf-8") as f:
            f.write("\n" + code + "\n")
    r = mod.m04b_cdp_paths_without_backend(root=str(tmp_path))
    assert r["status"] == "FAIL", "四个名单外导出挂回了 window，M04b 仍 %s：%s" % (r["status"], r.get("detail"))
    for name in ("FC_UPDATE", "buildBitCalcTab", "buildProxyTab", "openFileSmart"):
        assert name in (r.get("detail") or ""), "M04b 没点名 %s：%s" % (name, r.get("detail"))
