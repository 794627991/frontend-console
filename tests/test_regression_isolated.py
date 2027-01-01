# -*- coding: utf-8 -*-
"""回归套件里**不依赖运行中应用**的两块，拉进全量 pytest 常跑。

`tests/regression/` 整体被全量 pytest `--ignore`——L1（连后端的部分）/ L2 / L3 会
连正在运行的应用、建会话发消息，只能由用户发起。但其中有两块本来就不碰应用：

  L0 静态门禁（test_l0_static.run）        模块图完整性、动态取用不回潮、环基线…
  L1 的 M04 冷启动探针 + M04b CDP 路径      headless Chrome + 静态服务（/api/ 全返回
                                           假 JSON），不读真实锚点、不耗额度
  L1 的 M04e 超大会话探针                   同一条路上把合成的那份超大会话喂给真实页面
                                           （订阅流、补页、注册表三条接口有桩，其余照旧），量新画法的会话流；
                                           再一步一步推增量帧，核实时到达的帧在会话页落下的账，后半逐字流出、
                                           量到达那一帧贴底与每拍的开销

全盘模块化阶段 3 之后回归脚本取界面函数的整条链（回归受控入口 web/js/regress.js →
就绪判据 → cdp_lib.Page）只在这里能得到不依赖应用的端到端验证，所以值得常跑。
需要 node（L0 靠分析器）与 Chrome/Edge（探针）；缺了就 skip 并说明。
临时产物落工程内：pytest 身份下 app_state 把临时目录钉进 .temp，headless 的
profile 经 boot_probe.tmp_base() 也在 .temp。
"""
import importlib.util
import json
import os
import re
import shutil
import sys
import time

import pytest

from tests.helpers import web_copy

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
    M04d（启动壳不早于界面可用退场）、M04e（超大会话在新画法的会话流上）——都不读真实锚点、不连应用。"""
    mod = _load("test_l1_boot.py")
    rows = {r["id"]: r for r in (mod.m04_boot_clean(), mod.m04b_cdp_paths_without_backend(),
                                 mod.m04c_boot_fault_shows_error(), mod.m04d_splash_waits_for_ui(),
                                 mod.m04e_big_session())}
    for cid in ("M04", "M04b", "M04c", "M04d", "M04e"):
        r = rows[cid]
        assert r["status"] == "PASS", "%s %s：%s" % (cid, r["status"], r.get("detail"))
    # 合成的两种剧本都要在场；本会话真实的回合清单在的时候，M04e 必须连它一起跑了（用户令：所有测试面都带上这个会话）
    e = rows["M04e"]["detail"]
    real = os.path.isfile(_load("big_probe.py").REAL_TURNS)
    assert "合成 PASS：" in e and "合成·回合多 PASS：" in e and ("本会话 PASS：" in e) is real, e
    # 实时趟：在场的每个数据源都跑了十六步、都落定；自愈检查跑过之后窗格没被重开；逐字趟每一拍都画上了
    bp = _load("big_probe.py")
    for piece in ("实时趟 16 步、落定 16 步", "自愈检查跑过之后窗格共开过 1 次",
                  "逐字 %s 拍、画上 %s 拍" % (bp.STREAM_ROWS, bp.STREAM_ROWS)):
        assert e.count(piece) == (3 if real else 2), (piece, e)


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_probe_catches_an_export_mounted_outside_the_regress_list(tmp_path):
    """变异自检（2026-12-03 对抗审计 D，B1n–B4n）：把**不在回归名单里**的导出挂回
    window——原来 M04b 只查回归名单，四种写法全绿；静态检查当时只认 `window.X =`。
    现在 M04b 查全部导出名且与写法无关：沙箱副本上各挂一个，必须全部被点名。
    副本落工程内 .temp，不碰真实源码、不读真实锚点。副本要带上入口页 importmap 指到的文件
    （tests/helpers/web_copy.py）：入口模块图静态依赖它们，少了页面根本起不来。"""
    taken = web_copy.copy_web(tmp_path, ROOT)
    assert any(p.startswith("vendor/react/") for p in taken), "副本没带上入口模块图依赖的文件：%s" % taken
    mod = _load("test_l1_boot.py")
    base = mod.m04b_cdp_paths_without_backend(root=str(tmp_path))
    assert base["status"] == "PASS", "对照：没改坏的副本 M04b 应通过：%s" % base.get("detail")
    for rel, code in (
            ("sys/updater-ui.js", "globalThis.FC_UPDATE = FC_UPDATE;"),                    # B1n
            ("tools/bit-calc.js", "const _w = window; _w.buildBitCalcTab = buildBitCalcTab;"),   # B2n 别名
            ("net/proxy-panel.js", "Object.assign(window, { buildProxyTab });"),           # B3n
            ("editor/editor.js", "const _k = 'openFileSmart'; window[_k] = openFileSmart;")):   # B4n 变量键
        with open(tmp_path / "web" / "js" / rel, "a", encoding="utf-8") as f:
            f.write("\n" + code + "\n")
    r = mod.m04b_cdp_paths_without_backend(root=str(tmp_path))
    assert r["status"] == "FAIL", "四个名单外导出挂回了 window，M04b 仍 %s：%s" % (r["status"], r.get("detail"))
    for name in ("FC_UPDATE", "buildBitCalcTab", "buildProxyTab", "openFileSmart"):
        assert name in (r.get("detail") or ""), "M04b 没点名 %s：%s" % (name, r.get("detail"))


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_web_copy_without_importmap_files_cannot_boot(tmp_path):
    """变异自检：copy_web 带上入口页 importmap 指到的文件不是多余的。只拷 web/js 与入口页的副本，
    入口模块图少了解析裸名的那几个文件——冷启动探针必须报没就绪，并说出是哪个文件没加载上。"""
    shutil.copytree(os.path.join(ROOT, "web", "js"), tmp_path / "web" / "js")
    shutil.copy2(os.path.join(ROOT, "web", "index.html"), tmp_path / "web" / "index.html")
    r = _load("boot_probe.py").probe(root=str(tmp_path))
    assert r.get("ready") is False and (r.get("mounts") or {}).get("booted") is False, r.get("mounts")
    errs = r.get("module_errors") or []
    assert any("/vendor/react/" in e for e in errs), "没说出是哪个文件没加载上：%s" % errs


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_boot_probe_counts_a_console_error_as_a_failure(tmp_path):
    """变异自检：页面自己打的一条 console.error 也算失败——有的错误是被 catch 住之后报出来的，没抛到顶上，
    界面照常就绪，只有控制台里留着一条。沙箱副本的一个模块末尾追加一条 console.error（不抛异常），
    冷启动探针必须把它报成异常；没改坏的副本是零条。副本只带入口模块图依赖的文件，入口页引的 vendor 在它上面
    取不到——ok 另有原因不过，这里只看异常这一项。"""
    web_copy.copy_web(tmp_path, ROOT)
    bo = _load("boot_probe.py")
    base = bo.probe(root=str(tmp_path))
    assert base["ready"] is True and base["exceptions"] == [], "对照：没改坏的副本就绪、没有异常：%s" % base["exceptions"]
    with open(tmp_path / "web" / "js" / "sys" / "updater-ui.js", "a", encoding="utf-8") as f:
        f.write("\nconsole.error('boot_probe: injected console error');\n")
    bad = bo.probe(root=str(tmp_path))
    assert bad["ready"] is True, "前提：这一条不抛到顶上，界面照常就绪：%s" % bad.get("last_error")
    assert len(bad["exceptions"]) == 1, bad["exceptions"]
    assert "injected console error" in bad["exceptions"][0]["desc"], bad["exceptions"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_big_session_probe_catches_a_broken_feed_and_judges_each_rule():
    """超大会话探针（M04e 用的 big_probe）的变异自检：
      接口桩给坏两种（首屏帧是空的 / 补页接口一律回失败）——都必须 FAIL 并说出是哪一件；
      判据逐条——拿正常那一份每改坏一处，结论就多出那一处的话，没有一条判据是空转的（含导轨的：首屏这一拍照清单
      画齐、历史都在手里时逐枚点、只有一窗时点窗口之外的三枚）；
      桩自己——切页的取法与真后端相同、第一页的核对会报；
      子窗格——同一份会话按子代理投影的形态开在窗格里那一趟：判据逐条改坏、把全量投影翻成子代理形态的桩拿小样本核对；
      实时——手里只有一窗时一步一步推增量帧那一趟：判据逐条改坏；
      滚动——滚到底之后那一步确定性实验：上方一行长高时脚本滚动，脚本滚的量不许被盖掉；
      点开——贴着底与不贴底各点开几颗会改高度的按钮那一趟：判据逐条改坏；逐字趟里点开思考行之后留在原处、滚回底部重新跟着；
      正文——思考定稿之后正文行逐字流出那一趟：判据逐条改坏；
      子窗格——滚完之后激活 tab 再推来一行，流没有被停掉。
    另有用例在沙箱副本上验「向上滚不崩」「脚本刚滚的量被盖掉」「激活 tab 把窗格的流停掉」三条修复、在真实页面上验实时趟抓得住
    三笔被拿掉的接线；
    剧本与应答的小样本另有用例核（不依赖浏览器）。"""
    bp = _load("big_probe.py")
    # 基线用「回合多」剧本：滚动距离与回合数都得上得去——「从头滚到底不少于一百步」这条硬线是冲着它定的。「一整天」剧本
    # 做完的回合收进「已工作」之后全篇只剩十几屏、滚动趟二十来步，它的规模另有一条用例钉着
    base = bp.probe(script="many")
    assert base.get("skip") is None and base["ok"], base["problems"]
    m, sh = base["measured"], base["shape"]
    assert sh["rows"] >= 3000 and (sh["first"], sh["tail"]) == (1, 60), sh
    assert m["first_ms"] > 0 and m["pages"] >= 10 and m["scroll"]["bottom"] and m["scroll"]["steps"] >= 100, m
    assert m["scroll"]["mounted_max"] * 3 < sh["rows"] and m["scroll"]["units_max"] < 10, m["scroll"]
    # 滚到底之后那一步：四个高度上，同一帧里上方一行长高、脚本滚动，脚本滚的量都还在
    done = [one for one in m["race"]["runs"] if not one.get("skipped")]
    assert len(done) >= 2 and all(o["after"] == o["before"] + bp.RACE_SHIFT + bp.RACE_GROW for o in done), m["race"]
    row = _load("test_l1_boot.py").m04e_big_session({"many": base}, with_real=False)
    assert (row["id"], row["status"]) == ("M04e", "PASS") and "首屏" in row["detail"], row
    assert "合成 PASS：" in row["detail"] and "合成·回合多 PASS：" in row["detail"], row["detail"]
    for fault, words, ms in (("first", "时间线没画出来", 3000), ("older", "没取到头", 2000)):
        r = bp.probe(fault=(fault,), page_ms=ms)
        assert r["ok"] is False and any(words in p for p in r["problems"]), (fault, r["problems"])
    _assert_each_rule_catches(bp, base)
    _assert_live_rules_catch(bp, base)


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_a_day_long_session_folds_down_to_a_dozen_screens():
    """「一整天」剧本收起之后的规模：十几个大回合，做完的回合过程收进「已工作」（用户令「将中间所有执行过程全部收起，
    只保留已工作和最后的结论」）之后取到头全篇只剩十几屏，从头滚到底二十来步。原先那条变异自检的硬线「不少于一百步」
    是收起之前对着这一份定的，收起之后它天然不满足——那条硬线挪到「回合多」剧本上（基线换成它的那条用例），这里钉的是
    这一份在收起态下的真实规模：涨回六十步以上说明做完的回合没收起来，跌到二十步以下说明收起的范围越界、把该留在外面的
    也收进去了。"""
    r = _load("big_probe.py").probe()
    assert r.get("skip") is None and r["ok"], r["problems"]
    m, sh = r["measured"], r["shape"]
    assert sh["rows"] >= 3000 and (sh["first"], sh["tail"]) == (1, 60) and m["pages"] >= 10, (sh, m["pages"])
    sc = m["scroll"]
    assert sc["bottom"] and 20 <= sc["steps"] < 60, sc
    assert sc["mounted_max"] * 3 < sh["rows"] and sc["units_max"] < 10, sc


def _assert_each_rule_catches(bp, base):
    """拿正常那一份每改坏一处，结论就多出那一处的话——主窗、导轨、只有一窗时点的三枚、子窗格的判据没有一条是空转的。
    base 是探针跑出来没改坏的那一份（整份探针要半分钟，几段核对共用它）。"""
    m, sh = base["measured"], base["shape"]
    assert bp._verdict(sh, m, [], [])["problems"] == [], "对照：没改坏的这一份一条问题都没有"
    # 子窗格那一趟：同一份会话按子代理投影的形态开在窗格里，全量的轮一次到手
    s, want = m["subPane"], sh["subPane"]
    assert s["timeline"] and s["alive"] and s["open_ms"] > 0 and s["stick"] and s["stuckBottom"], s
    h = s["head"]
    assert (h["type"], h["desc"]) == (bp.SUB_LABEL, bp.SUB_DESC) and h["state"].startswith("已完成") and h["model"], s
    assert s["first"]["to"] == "s%d" % want["turns"] and s["top"]["reached"] and s["top"]["turn"] == "s1", s
    assert s["rows_max"] * 2 < want["rows"] and s["vitems_max"] * 2 < want["turns"] - 1, s
    assert s["last_text"] == want["final_row"] and want["turns"] >= 20 and want["rows"] >= 3000, (s, want)
    # 滚完之后点 tab 条上它自己那一格、再推来一行：流没有被激活 tab 停掉
    assert s["activate"]["tab"] and s["activate"]["got"], s["activate"]
    cases = (
        ("首屏投影是", lambda x: x["first"].update(proj=sh["tail"] + 1)),
        ("没停在尾部一窗", lambda x: x["first"].update(rows=0)),
        ("卡在第 %s 行之前" % (sh["tail0"] - 1), lambda x: x.update(stuck=sh["tail0"] - 1)),
        ("没取到头：投影第一行是 100", lambda x: x.update(top_row=100)),
        ("没取到头：投影第一行是 1、共 60 行", lambda x: x.update(rows=60)),
        ("没滚到底", lambda x: x["scroll"].update(bottom=False)),
        ("屏外的也挂在页面上", lambda x: x["scroll"].update(mounted_max=sh["rows"])),
        ("首屏用了", lambda x: x.update(first_ms=bp.MAX_FIRST_MS + 1)),
        ("取到头用了", lambda x: x.update(to_top_ms=bp.MAX_TOP_MS + 1)),
        ("滚动期间最长的长任务用了", lambda x: x["scroll"].update(longest_task_ms=bp.MAX_TASK_MS + 1)),
        ("时间线没画出来", lambda x: x.update(timeline=False)),
        ("会话面板没建出来", lambda x: x.update(noHost=True)),
        # 滚到底之后那一步：同一个帧回调里上方一行长高、脚本滚动——脚本滚的量不许被盖掉
        ("「上方一行长高时脚本滚动」这一步没跑", lambda x: x.update(race=None)),
        ("脚本刚滚的量被盖掉了", lambda x: [o.update(after=o["before"] + bp.RACE_GROW) for o in x["race"]["runs"] if not o.get("skipped")]),
        ("「上方一行长高时脚本滚动」没做成", lambda x: [o.update(grew=0) for o in x["race"]["runs"] if not o.get("skipped")]),
        ("「上方一行长高时脚本滚动」只有", lambda x: [o.update(skipped=True) for o in x["race"]["runs"][1:]]),
        # 导轨：首屏这一拍就照清单画齐、而手里只有尾部一窗；历史都在手里时逐枚点落点都对
        ("首屏这一拍导轨没出来", lambda x: x["rail_first"].update(shown=False)),
        ("刻度该照清单画齐", lambda x: x["rail_first"].update(ticks=1)),
        ("不是只有尾部一窗", lambda x: x["rail_first"].update(proj=sh["rows"])),
        ("导轨没出来", lambda x: x["rail"].update(shown=False)),
        ("枚点过去落点不对", lambda x: x["rail"].update(bad=[{"k": 3, "turn": "t", "off": 9, "top": 1}])),
        # 导轨自己：没有翻页钮、滚动条不露（原生条与全站渐隐条都不许有）、刻度大小统一（不带档位、不排密、一样大）、
        # 高亮那枚在可见范围里、轨上滚四下都停住、两头渐隐的类名跟着滚动位置走
        ("导轨自己那一段没跑", lambda x: x.update(rail_scroll=None)),
        ("导轨上还有", lambda x: x["rail_scroll"].update(pg=2)),
        ("导轨刻度区的滚动条露着", lambda x: x["rail_scroll"].update(bar="auto")),
        ("导轨刻度区挂上了全站的渐隐滚动条", lambda x: x["rail_scroll"].update(fade=2)),
        ("导轨刻度区挂上了全站的渐隐滚动条", lambda x: x["rail_scroll"].update(fade_host=True)),
        ("导轨刻度带了档位类名", lambda x: x["rail_scroll"].update(graded=5)),
        ("导轨外壳带「排密」的类名", lambda x: x["rail_scroll"].update(dense=True)),
        ("刻度画出来的大小不统一", lambda x: x["rail_scroll"].update(sizes_ok=False)),
        ("高亮的那一枚不在轨的可见范围里", lambda x: x["rail_scroll"].update(act_in0=False)),
        ("轨里的刻度装不下", lambda x: x["rail_scroll"].update(steps=[])),
        ("在轨上滚到", lambda x: x["rail_scroll"]["steps"][2].update(got=0)),
        ("轨滚到", lambda x: x["rail_scroll"]["steps"][1].update(dn=False)),
    )
    # 只有一窗时点的三枚（离窗口最近的、居中的、清单第一问）共用一套判据，各自记在 near / mid / first 里
    fx = m["rail_far"]
    near, mid, first = "点了窗口之外的第 %s 枚" % fx["k"], "点了居中的第 %s 枚" % fx["mid"]["k"], "点了清单里第一问那一枚"
    assert fx["near"]["ok"] and fx["mid"]["ok"] and fx["first"]["ok"], fx
    assert sh["turns"][0] == sh["first"] and fx["near"]["before"] > fx["near"]["f"], "这份样本点得到要取历史的那一枚"
    cases += (
        ("这一趟没跑", lambda x: x.update(rail_far=None)),
        ("没有窗口之外的刻度可点", lambda x: x["rail_far"].update(k=-1)),
        ("刻度与快照带的清单对不上号", lambda x: x["rail_far"].update(mismatch=True)),
        ("没点", lambda x: x["rail_far"].update(mid=None)),
        ("没记下取页落地后的首行", lambda x: x["rail_far"]["near"].pop("lands")),
        (near + "落点不对", lambda x: x["rail_far"]["near"].update(ok=False)),
        (mid + "落点不对", lambda x: x["rail_far"]["mid"].update(ok=False, off=-1707)),
        (first + "落点不对", lambda x: x["rail_far"]["first"].update(ok=False, turn="别的回合")),
        (near + "，那个回合没取到手里", lambda x: x["rail_far"]["near"].update(after=10 ** 7)),
        (mid + "：为它直达取的那一页取到", lambda x: x["rail_far"]["mid"].update(reach=-5)),
        (first + "：为它直达取的那一页取到", lambda x: x["rail_far"]["first"].update(
            before=x["rail_far"]["first"]["f"] + 500, reach=sh["first"] + 200)),
        (near + "等历史用了", lambda x: x["rail_far"]["near"].update(wait=10 ** 7)),
        (near + "校准用了", lambda x: x["rail_far"]["near"].update(cal=bp.MAX_JUMP_MS + 1)),
        (mid + "之后投影第一行是", lambda x: x["rail_far"]["mid"].update(older_after=not x["rail_far"]["mid"]["older_after"])),
    )
    # 子窗格那一趟：打开到画出来、头上写的是谁、轮数全在手里、屏外的不挂、滚到顶、结论、贴底
    cases += (
        ("子窗格这一趟没跑", lambda x: x.update(subPane=None)),
        ("子窗格没开出来", lambda x: x["subPane"].update(noPane=True)),
        ("子窗格里时间线没画出来", lambda x: x["subPane"].update(timeline=False)),
        ("窗格头上写的类型是", lambda x: x["subPane"]["head"].update(type="审核")),
        ("窗格头上的短题是", lambda x: x["subPane"]["head"].update(desc="别的活")),
        ("这份子代理是做完了的", lambda x: x["subPane"]["head"].update(state="工作中 · 3 秒")),
        ("窗格头上没写实跑的模型", lambda x: x["subPane"]["head"].update(model="")),
        ("子窗格里最后一轮是", lambda x: x["subPane"]["first"].update(to="s1")),
        ("子窗格打开之后没贴着底", lambda x: x["subPane"].update(stick=False)),
        ("屏外的也挂在窗格上", lambda x: x["subPane"].update(rows_max=sh["subPane"]["rows"])),
        ("子窗格滚到顶没滚到", lambda x: x["subPane"].update(top={"reached": False, "turn": "s1", "off": 0})),
        ("子窗格滚到顶，视口顶是", lambda x: x["subPane"].update(top={"reached": True, "turn": "s2", "off": 0})),
        ("结论该画在第", lambda x: x["subPane"].update(last_text=1)),
        ("子窗格滚完之后时间线不在了", lambda x: x["subPane"].update(alive=False)),
        ("子窗格滚回底没贴着底", lambda x: x["subPane"].update(stuckBottom=False)),
        ("子窗格打开到画出来用了", lambda x: x["subPane"].update(open_ms=bp.MAX_SUB_MS + 1)),
        ("子窗格滚动期间最长的长任务用了", lambda x: x["subPane"]["scroll"].update(longest_task_ms=bp.MAX_TASK_MS + 1)),
        ("激活 tab 那一步没做成", lambda x: x["subPane"].update(activate={"tab": False})),
        ("这个窗格的流被停了", lambda x: x["subPane"]["activate"].update(got=False)),
        # 点开那一趟：起步贴着底；那颗按钮留在原处；这一次变化不拽回底部、离底就是长出来的量；收起重新跟着；
        # 「展开过程」长出来的在按钮上方，滚动位置得跟着挪；点完马上往上翻的量不被按回；滚回底部重新跟着
        ("点开这一趟没跑", lambda x: x.update(press=None)),
        ("点开这一趟起步时没贴着底", lambda x: x["press"]["start"].update(stick=False)),
        ("视口里没找到可点的贴着底点开过程区的头", lambda x: x["press"]["seg"].update(found=False)),
        ("贴着底点开过程区的头点开之后那一轮没长高", lambda x: x["press"]["seg"]["open"].update(grew=0)),
        ("贴着底点开过程区的头点开之后那颗按钮挪了", lambda x: x["press"]["seg"]["open"].update(moved=-83)),
        ("贴着底点开过程区的头收起之后那颗按钮挪了", lambda x: x["press"]["seg"]["shut"].update(moved=83)),
        ("贴着底点开过程区的头点开之后还跟着底部", lambda x: x["press"]["seg"]["open"]["after"].update(stick=True)),
        ("贴着底点开过程区的头点开之后离底", lambda x: x["press"]["seg"]["open"]["after"].update(gap=0)),
        ("贴着底点开过程区的头、再收起之后底部回到了视口里，却没重新跟着", lambda x: x["press"]["seg"]["shut"]["after"].update(stick=False, gap=30)),
        ("视口里没找到可点的贴着底点开思考行", lambda x: x["press"]["think"].update(found=False)),
        ("贴着底点开思考行点开之后那颗按钮挪了", lambda x: x["press"]["think"]["open"].update(moved=-252)),
        ("视口里没找到可点的不贴底点开「展开过程」", lambda x: x["press"]["col"].update(found=False)),
        ("不贴底点开「展开过程」点开之后那颗按钮挪了", lambda x: x["press"]["col"]["open"].update(moved=400)),
        ("不贴底点开「展开过程」点开之后还跟着底部", lambda x: x["press"]["col"]["open"]["after"].update(stick=True)),
        ("不贴底点开「展开过程」点开之后滚动位置挪了", lambda x: x["press"]["col"]["open"]["before"].update(scrollTop=x["press"]["col"]["open"]["before"]["scrollTop"] + 500)),
        ("不贴底点开「展开过程」收起之后滚动位置挪了", lambda x: x["press"]["col"]["shut"]["after"].update(scrollTop=0)),
        ("不贴底点开「展开过程」点开之后滚动位置挪了", lambda x: x["press"]["col"]["open"].update(above=0)),
        ("视口里没找到可点的不贴底点开思考行", lambda x: x["press"]["think2"].update(found=False)),
        ("不贴底点开思考行点开之后那颗按钮挪了", lambda x: x["press"]["think2"]["open"].update(moved=3)),
        # 编辑行三步（用户报「任意编辑点击收起，再点击展开，直接跳底」）：贴着底起步的与不贴底起步的各一组
        ("视口里没找到可点的贴着底点开编辑行、收起、再点开里的编辑行", lambda x: x["press"]["editB"].update(found=False)),
        ("贴着底点开编辑行、收起、再点开：再点开之后那颗按钮挪了", lambda x: x["press"]["editB"]["again"].update(moved=-2000)),
        ("贴着底点开编辑行、收起、再点开：收起之后那颗按钮挪了", lambda x: x["press"]["editB"]["shut"].update(moved=120)),
        ("贴着底点开编辑行、收起、再点开：再点开之后还贴着底跟着走", lambda x: x["press"]["editB"]["again"]["after"].update(stick=True, gap=0)),
        ("贴着底点开编辑行、收起、再点开：再点开之后离底", lambda x: x["press"]["editB"]["again"]["after"].update(gap=0)),
        ("贴着底点开编辑行、收起、再点开：收起之后底部回到了视口里，却没重新贴着底",
         lambda x: x["press"]["editB"]["shut"]["after"].update(stick=False, gap=30)),
        ("贴着底点开编辑行、收起、再点开：再点开之后那一轮没长高", lambda x: x["press"]["editB"]["again"].update(grew=0)),
        ("视口里没找到可点的不贴底点开编辑行、收起、再点开里的编辑行", lambda x: x["press"]["editA"].update(found=False)),
        ("不贴底点开编辑行、收起、再点开：再点开之后还跟着底部（跳底了）", lambda x: x["press"]["editA"]["again"]["after"].update(stick=True)),
        ("不贴底点开编辑行、收起、再点开：收起之后滚动位置挪了",
         lambda x: x["press"]["editA"]["shut"]["after"].update(scrollTop=x["press"]["editA"]["shut"]["before"]["scrollTop"] + 900)),
        ("不贴底点开编辑行、收起、再点开：收起之后那颗按钮挪了", lambda x: x["press"]["editA"]["shut"].update(moved=900)),
        ("往上翻了一屏之后还跟着底部", lambda x: x["press"]["away"].update(stick=True)),
        ("点完马上往上翻那一步没测到", lambda x: x["press"].update(scrolled={"found": False})),
        ("点完马上往上翻：位置只变了", lambda x: x["press"]["scrolled"].update(by=83)),
        ("点完马上往上翻之后还跟着底部", lambda x: x["press"]["scrolled"].update(stick=True)),
        ("点开这一趟滚回底部之后没重新跟着", lambda x: x["press"]["rolled"].update(stick=False)),
        # 被续话隔开的后面几段「已工作」没有头：收着的时候不占行距
        ("收起不占行距这一项没测到", lambda x: x["press"].update(blank=None)),
        ("没有头、收着的那段「已工作」还占着", lambda x: x["press"].update(blank=12)),
    )
    for words, change in cases:
        x = json.loads(json.dumps(m))
        change(x)
        p = bp._verdict(sh, x, [], [])["problems"]
        assert p and any(words in q for q in p), (words, p)


def _assert_live_rules_catch(bp, base):
    """同上，实时趟、逐字趟与正文逐字趟的判据；外加取页与首页核对的小样本。"""
    m, sh = base["measured"], base["shape"]
    # 实时趟：十六步都落定；派出去的那段话、续派的那条消息都在窗格里（窗格关掉再开也还在）；自愈检查没重开窗格；
    # 终态之后 tab 不再标着运行中；点停止的本地收尾没替投影定稿；消息区只有会话流；会话在别处被打断之后在跑的子代理落定、
    # 被取消的回合头是第二个
    lv = m["live"]
    assert len(lv["steps"]) == 16 and all(x["ok"] for x in lv["steps"]), lv["steps"]
    assert (lv["s7"]["again"], lv["heal"]["opens"], len(lv["stream"]["beats"]), lv["stream"]["arrive"]["gap"]) == (True, 1, bp.STREAM_ROWS, 0), lv["heal"]
    # 正文逐字趟：两步都落定；每一拍该动的都画上了、不该动的没白重画、都贴着底；稳定下来的块够数、一个都没重画；
    # 定稿换成整段渲染：容器收成一个、高度不变、照旧贴着底
    bd = lv["body"]
    assert len(bd["steps"]) == 2 and all(x["ok"] for x in bd["steps"]), bd["steps"]
    assert [x["ok"] for x in bd["beats"]] == [True] * bp.BODY_ROWS, bd["beats"][:3]
    assert all(x["gap"] <= bp.AT_BOTTOM and not x["still"] and x["shell"] is not False for x in bd["beats"]), bd["beats"][:3]
    assert (len(bd["beats"][-1]["parts"]) - 1 >= bp.MIN_BODY_STABLE, bd["done"]["md"], bd["done"]["stream"],
            bd["done"]["gap"] <= bp.AT_BOTTOM, abs(bd["done"]["h"] - bd["beats"][-1]["h"]) <= bp.MAX_BODY_JUMP_PX) == (True, 1, 0, True, True), bd["done"]
    assert [lv["s2"]["ask"], lv["s7"]["msg"], lv["s5"]["tab"], lv["s8"]["host"], lv["s8a"]["head"],
            lv["s11"]["file"]["done"], lv["s11"]["interrupt"]] == [True, True, False, ["fl-root"], "running", True, 2], lv
    assert lv["s8a"]["host"] == lv["before"]["host"], "点停止那一拍消息区的孩子与开跑前一样"
    live_cases = (
        ("实时趟这一趟没跑", lambda x: x.update(live=None)),
        ("实时趟：会话面板没建出来", lambda x: x["live"].update(noHost=True)),
        ("实时趟记了 15 步，该是 16 步", lambda x: x["live"]["steps"].pop()),
        ("实时趟第 3 步没在", lambda x: x["live"]["steps"][2].update(ok=False)),
        ("回合起跑后会话还是闲的", lambda x: x["live"]["s1"].update(busy=False)),
        ("回合起跑后尾上没有运行指示", lambda x: x["live"]["s1"].update(live="")),
        ("回合起跑后发送键写的是", lambda x: x["live"]["s1"].update(send="发送（Enter）")),
        ("回合起跑后回合头是", lambda x: x["live"]["s1"].update(head="success")),
        ("工具起跑后投影里那条命令的行是", lambda x: x["live"]["s2"].update(bash={})),
        ("派出子代理后投影里那一行是", lambda x: x["live"]["s2"]["task"].update(done=True)),
        ("子代理起跑后档案是", lambda x: x["live"]["s2"].update(tidMap="")),
        ("子代理起跑后主窗里它那一行没在转", lambda x: x["live"]["s2"].update(row=None)),
        ("子代理起跑后窗格没自己亮起来", lambda x: x["live"]["s2"].update(pane="")),
        ("子代理起跑后窗格在 tab 条上没标着运行中", lambda x: x["live"]["s2"].update(tab=False)),
        ("派出去的那一段话没进窗格", lambda x: x["live"]["s2"].update(ask=False)),
        ("工具收尾后投影里那条命令的行是", lambda x: x["live"]["s3"].update(bash={})),
        ("工具收尾时把派出子代理的那一行也翻成做完了", lambda x: x["live"]["s3"]["task"].update(done=True)),
        ("注册表说它结束之后档案是", lambda x: x["live"]["s4"].update(file={})),
        ("注册表说它结束之后主窗里它那一行还在转", lambda x: x["live"]["s4"].update(row={"run": True})),
        ("回放档里那条没代理号的补成了", lambda x: x["live"]["s4"].update(back="")),
        ("注册表里那个老的子代理没进档案", lambda x: x["live"]["s4"].update(old=False)),
        ("投影的终态到了之后档案或那一行变了", lambda x: x["live"]["s5"].update(file={})),
        ("投影的终态到了之后窗格在 tab 条上还标着运行中", lambda x: x["live"]["s5"].update(tab=True)),
        ("回合收尾后回合头是", lambda x: x["live"]["s6"].update(turn={})),
        ("回合收尾后投影里回合头共", lambda x: x["live"]["s6"].update(n=0)),
        ("回合收尾后会话还是忙的", lambda x: x["live"]["s6"].update(busy=True)),
        ("续派之后档案是", lambda x: x["live"]["s7"].update(file={})),
        ("续派之后那条消息没进它的窗格", lambda x: x["live"]["s7"].update(msg=False)),
        ("窗格关掉再开之后", lambda x: x["live"]["s7"].update(again=False)),
        ("自愈检查跑过之后窗格被重开了", lambda x: x["live"]["heal"].update(opens=3)),
        ("点了停止之后会话是", lambda x: x["live"]["s8a"].update(busy=True)),
        ("点了停止之后投影里回合头共", lambda x: x["live"]["s8a"].update(n=5)),
        ("点了停止、中断帧还没到，回合头已经翻成", lambda x: x["live"]["s8a"].update(head="cancelled")),
        ("点了停止、中断帧还没到，消息区里是", lambda x: x["live"]["s8a"].update(host=["fl-root", "h-exit"])),
        ("中断的帧到了之后被取消的回合头有", lambda x: x["live"]["s8"].update(interrupt=2)),
        ("成功的回合头有", lambda x: x["live"]["s8"].update(ok=2)),
        ("中断的帧到了之后回合头是", lambda x: x["live"]["s8"].update(head="running")),
        ("中断之后在跑的子代理没落定", lambda x: x["live"]["s8"].update(file={})),
        ("中断之后主窗里它那一行还在转", lambda x: x["live"]["s8"].update(row={"run": True})),
        ("点了停止之后消息区里是", lambda x: x["live"]["s8"].update(host=["fl-root", "h-exit"])),
        ("压缩开始后流里的提示是", lambda x: x["live"].update(s9a="")),
        ("压缩提示的计时没在走", lambda x: x["live"].update(s9b=x["live"]["s9a"])),
        ("压完之后压缩提示没收走", lambda x: x["live"]["s9"].update(after="正在压缩上下文 · 已 3 秒")),
        ("实时趟第 13 步没在", lambda x: x["live"]["steps"][12].update(ok=False)),
        ("再续派之后会话是", lambda x: x["live"]["s10"].update(file={})),
        ("被别处打断之后会话还是忙的", lambda x: x["live"]["s11"].update(busy=True)),
        ("被别处打断之后会话还是忙的、运行指示没收走", lambda x: x["live"]["s11"].update(live=1)),
        ("被别处打断之后在跑的子代理没落定", lambda x: x["live"]["s11"].update(file={})),
        ("被别处打断之后回合头是", lambda x: x["live"]["s11"].update(head="running")),
        ("被别处打断之后被取消的回合头共", lambda x: x["live"]["s11"].update(interrupt=1)),
        # 逐字趟：四步、运行指示那一段、每一拍（贴底、动的范围、耗时）、长高的拍数、帧间隔、定稿、收尾
        ("逐字趟这一趟没跑", lambda x: x["live"].update(stream=None)),
        ("逐字趟记了 3 步，该是 4 步", lambda x: x["live"]["stream"]["steps"].pop()),
        ("逐字趟第 2 步没在", lambda x: x["live"]["stream"]["steps"][1].update(ok=False)),
        ("思考行出来的那一拍提交完没贴着底", lambda x: x["live"]["stream"].update(arrive={"gap": 28, "ms": 4})),
        ("页面里动了 2 处，其中 1 处不在运行指示里", lambda x: x["live"]["stream"]["timer"].update(n=2, live=1)),
        ("逐字趟记了 23 拍，该是 24 拍", lambda x: x["live"]["stream"]["beats"].pop()),
        ("逐字趟第 4 拍没在", lambda x: x["live"]["stream"]["beats"][3].update(ok=False)),
        ("逐字趟第 6 拍到达的那一帧没贴着底", lambda x: x["live"]["stream"]["beats"][5].update(gap=23)),
        ("逐字趟第 7 拍动的不止这一行", lambda x: x["live"]["stream"]["beats"][6].update(rows=["r1", "r2"])),
        ("展开的思考体只长高了 0 拍", lambda x: [b.update(h=300) for b in x["live"]["stream"]["beats"]]),
        ("逐字趟一拍从帧进仓库到下一帧开头最慢", lambda x: x["live"]["stream"]["beats"][8].update(frame=120)),
        ("逐字趟两帧之间最长隔了", lambda x: x["live"]["stream"]["frames"].update(max=260)),
        ("定稿之后这一行还写着", lambda x: x["live"]["stream"]["done"].update(word="正在思考")),
        # 逐字趟里点开思考行：留在原处、不再跟着底部；滚回底部重新跟着
        ("点开思考行之后那一行挪了", lambda x: x["live"]["stream"]["open"].update(moved=-40)),
        ("点开思考行之后还跟着底部", lambda x: x["live"]["stream"]["open"].update(stick=True)),
        ("点开思考行之后离底只有", lambda x: x["live"]["stream"]["open"].update(gap=0)),
        ("点开之后滚回底部还没重新跟着", lambda x: x["live"]["stream"]["rebound"].update(stick=False)),
        ("逐字趟的回合收尾之后会话还是忙的", lambda x: x["live"]["stream"]["after"].update(busy=True)),
        ("逐字趟的回合收尾之后会话还是闲的、运行指示没收走", lambda x: x["live"]["stream"]["after"].update(live=1)),
        # 正文逐字趟：两步、出来的那一拍、每一拍（该动的动了、不该动的没白重画、字在长、贴底、动的范围、容器不换、稳定的不
        # 重画）、稳定够数、耗时、定稿（容器、高度、逐块位置、贴底）、收尾
        ("正文逐字趟这一趟没跑", lambda x: x["live"].update(body=None)),
        ("正文逐字趟记了 1 步，该是 2 步", lambda x: x["live"]["body"]["steps"].pop()),
        ("正文逐字趟第 2 步没在", lambda x: x["live"]["body"]["steps"][1].update(ok=False)),
        ("正文行的第一批字符到了之后画面上没有字", lambda x: x["live"]["body"]["arrive"].update(chars=0)),
        ("正文行的第一批字符到了之后按块分的容器是 2 个", lambda x: x["live"]["body"]["arrive"].update(parts=[1, 2])),
        ("正文行出来的那一拍提交完没贴着底", lambda x: x["live"]["body"]["arrive"].update(gap=30)),
        ("正文逐字趟记了 36 拍，该是 37 拍", lambda x: x["live"]["body"]["beats"].pop()),
        ("正文逐字趟第 4 拍该动的没在", lambda x: x["live"]["body"]["beats"][3].update(ok=False)),
        ("正文逐字趟第 5 拍的帧没在", lambda x: x["live"]["body"]["beats"][4].update({"in": False})),
        ("正文逐字趟第 6 拍画面没变却重画了这一行", lambda x: x["live"]["body"]["beats"][5].update(change=False)),
        ("正文逐字趟第 7 拍画面上的字少了", lambda x: x["live"]["body"]["beats"][6].update(chars=0)),
        ("正文逐字趟第 8 拍到达的那一帧没贴着底", lambda x: x["live"]["body"]["beats"][7].update(gap=23)),
        ("正文逐字趟第 9 拍动的不止这一行", lambda x: x["live"]["body"]["beats"][8].update(rows=["r1", "r2"])),
        ("正文逐字趟第 10 拍还在长的那一个容器被换掉了",
         lambda x: x["live"]["body"]["beats"][9].update(parts=x["live"]["body"]["beats"][9]["parts"][:-1] + ["99"])),
        ("正文逐字趟第 11 拍稳定下来的容器被换掉了",
         lambda x: x["live"]["body"]["beats"][10].update(parts=x["live"]["body"]["beats"][10]["parts"][1:])),
        ("正文逐字趟第 12 拍动了已经稳定的块", lambda x: x["live"]["body"]["beats"][11].update(still=3)),
        ("正文逐字趟第 22 拍还在长的代码块没带壳", lambda x: x["live"]["body"]["beats"][21].update(shell=False)),
        ("正文逐字趟里代码块在长的拍只有", lambda x: [b.update(shell=None) for b in x["live"]["body"]["beats"]]),
        ("正文逐字趟只稳定下来", lambda x: [b.update(parts=b["parts"][-1:]) for b in x["live"]["body"]["beats"]]),
        ("正文逐字趟一拍从帧进仓库到下一帧开头最慢", lambda x: x["live"]["body"]["beats"][8].update(frame=120)),
        ("正文逐字趟两帧之间最长隔了", lambda x: x["live"]["body"]["frames"].update(max=260)),
        ("正文定稿之后整段的容器", lambda x: x["live"]["body"]["done"].update(stream=1)),
        ("正文定稿前后这一块的高度从", lambda x: x["live"]["body"]["done"].update(h=9999)),
        ("正文定稿前后第 1 块不在原来的位置上", lambda x: x["live"]["body"]["blocks"]["after"][0].__setitem__(1, 40)),
        ("正文定稿前后的块对不上", lambda x: x["live"]["body"]["blocks"].update(after=[])),
        ("正文定稿之后离底", lambda x: x["live"]["body"]["done"].update(gap=30)),
        ("正文逐字趟的回合收尾之后会话还是忙的", lambda x: x["live"]["body"]["after"].update(busy=True)),
        ("正文逐字趟的回合收尾之后会话还是闲的、运行指示没收走", lambda x: x["live"]["body"]["after"].update(live=1)),
        # 回合收尾自动收起：正文流出期间这一层还摊着；收尾之后收起、头写「已工作」、思考行不见、只留结论；点那颗头再点收起；
        # 这一层的样子照 ZCode（头里只有一枚折叠箭头、底下有分隔线；展开之后没有导线、与结论同缩进）
        ("回合收尾自动收起这一段没量到", lambda x: x["live"].update(fold=None)),
        ("正文流出期间结论之前的思考行没量到看得见", lambda x: x["live"]["fold"]["live"].update(think=False)),
        ("正文流出期间这一层是", lambda x: x["live"]["fold"]["live"].update(hist="fl-hist closed")),
        ("正文流出期间这一层是", lambda x: x["live"]["fold"]["live"].update(head="已工作")),
        ("回合收尾之后这一层是", lambda x: x["live"]["fold"]["done"].update(hist="fl-hist bare")),
        ("回合收尾之后这一层是", lambda x: x["live"]["fold"]["done"].update(head="")),
        ("回合收尾之后结论之前的思考行还看得见", lambda x: x["live"]["fold"]["done"].update(think=True)),
        ("回合收尾之后结论没留在外面", lambda x: x["live"]["fold"]["done"].update(final=False)),
        ("回合收尾之后结论的操作栏里有", lambda x: x["live"]["fold"]["done"].update(buttons=3)),
        ("点「已工作」的头之后没量到", lambda x: x["live"]["fold"].update(open=None)),
        ("再点收起之后没量到", lambda x: x["live"]["fold"].update(shut=None)),
        ("点「已工作」的头之后思考行没回来", lambda x: x["live"]["fold"]["open"].update(think=False)),
        ("点「已工作」的头之后那颗头挪了", lambda x: x["live"]["fold"]["open"].update(moved=17)),
        ("再点收起之后思考行还在", lambda x: x["live"]["fold"]["shut"].update(think=True)),
        ("再点收起之后那颗头挪了", lambda x: x["live"]["fold"]["shut"].update(moved=17)),
        ("点「已工作」的头之后还跟着底部", lambda x: x["live"]["fold"]["open"].update(stick=True)),
        ("再点收起之后底部回到了视口里，却没重新跟着", lambda x: x["live"]["fold"]["shut"].update(stick=False)),
        ("「已工作」的头里有 2 枚图形", lambda x: x["live"]["fold"]["done"]["face"].update(svgs=2)),
        ("「已工作」的头底下分隔线是 0 像素", lambda x: x["live"]["fold"]["done"]["face"].update(rule=0)),
        ("点开「已工作」之后展开体左侧的导线是 1 像素", lambda x: x["live"]["fold"]["open"]["face"].update(line=1)),
        ("点开「已工作」之后里面第一个条目与结论的左边差", lambda x: x["live"]["fold"]["open"]["face"].update(indent=8)),
    )
    for words, change in live_cases:
        x = json.loads(json.dumps(m))
        change(x)
        p = bp._verdict(sh, x, [], [])["problems"]
        assert p and any(words in q for q in p), (words, p)
    assert bp._live_problems(lv, sh) == [], "对照：没改坏的这一份一条问题都没有"
    assert bp._verdict(sh, None, [], [])["problems"] == ["页面里那一段没有报回结果"]
    assert bp._verdict(sh, m, [{"desc": "boom"}], [])["problems"] == ["页面异常：boom"]
    assert bp._verdict(sh, m, [], ["x.js 没加载上"])["problems"] == ["模块加载失败：x.js 没加载上"]
    world = {"epoch": "e", "head": {"seq": 7}, "rows": [{"rowId": i} for i in range(1, 6)]}
    assert ([r["rowId"] for r in bp._page(world, 5, 2)["rows"]], bp._page(world, 5, 2)["more"]) == ([3, 4], True)
    assert (bp._page(world, 5, 2)["atSeq"], bp._page(world, 5, 2)["epoch"]) == (7, "e"), "与真后端的取页同一套字段"
    assert ([r["rowId"] for r in bp._page(world, 2, 60)["rows"]], bp._page(world, 2, 60)["more"]) == ([1], False)
    wide = {"epoch": "e", "head": {"seq": 300}, "rows": [{"rowId": i} for i in range(1, 301)]}
    assert [len(bp._page(wide, 301, n)["rows"]) for n in (999, 200, 0)] == [200, 200, 60], "行数夹在 1~200，不给按 60"
    bp.check_first_page([3, 4], [3, 4])
    with pytest.raises(RuntimeError):
        bp.check_first_page([3, 4], [2, 3, 4])


def _full_web_copy(dst):
    """够起一个页面的前端副本（web_copy），再带上样式与页面惰性加载的那批库——探针要在与真实页面一样的页面上跑
    （少了 Markdown 渲染器，正文走的是另一条渲染路径）。跳过页面入口不加载的大块头：语法解析、表格引擎、两个二进制工具。"""
    web_copy.copy_web(dst, ROOT)
    shutil.copytree(os.path.join(ROOT, "web", "style"), os.path.join(str(dst), "web", "style"))
    for name in os.listdir(os.path.join(ROOT, "vendor")):
        if name in ("tree-sitter", "xlsx-engine", "rg", "ctags"):
            continue
        src, out = os.path.join(ROOT, "vendor", name), os.path.join(str(dst), "vendor", name)
        if os.path.isdir(src):
            shutil.copytree(src, out, dirs_exist_ok=True)
        else:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(src, out)


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_sub_pane_keeps_its_timeline_without_skip_layout_when_scrolling_up(tmp_path):
    """完整页面副本上把「屏外跳过排版」那条样式拿掉，再让子代理窗格向上滚：时间线还在、滚到顶、滚回底贴着底、页面零异常。
    那条样式只是减重——占位行的高度量的是布局高度、不随位移变（measure.js 的 heightOf），拿掉它也不会再出现「量一次
    变一次、重画一层层嵌下去、整棵时间线被放弃」。拿掉它之后正文逐字趟红在「定稿之后离底」上，另有待办，这里只看
    子窗格那一趟。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    css = os.path.join(str(tmp_path), "web", "style", "flow.css")
    with open(css, encoding="utf-8", newline="") as f:
        text = f.read()
    head = '.fl-root :is(.fl-vitem, .fl-vtail) :where(*) {'
    assert text.count(head) == 1, "样式里那条规则不在了，这个用例的前提失效了"
    i = text.index(head)
    with open(css, "w", encoding="utf-8", newline="") as f:
        f.write(text[:i] + text[text.index("}", i) + 1:])
    bare = bp.probe(root=str(tmp_path))
    assert bare.get("skip") is None and bare["measured"]["timeline"], bare["problems"]
    sp = bare["measured"]["subPane"]
    assert sp["alive"] and sp["top"]["reached"] and sp["stuckBottom"], sp
    assert bare["exceptions"] == [] and bare["module_errors"] == [], (bare["exceptions"], bare["module_errors"])


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_script_scroll_survives_a_resize_above_the_viewport(tmp_path):
    """变异自检（沙箱副本）：虚拟列表按过期的滚动位置补滚动、把脚本刚滚的量盖掉的那个缺陷。同一个帧回调里视口上方
    挂着的一行长高、脚本把滚动位置往下挪——滚动事件要到下一帧开头才派发，虚拟列表自己记的滚动位置还是旧的。副本是
    与真实页面一样的完整页面：带着修复时探针全绿；只拿掉它（写滚动位置改回交给虚拟列表），探针必须报出那一条。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    js = os.path.join(str(tmp_path), "web", "js", "harness", "flow", "timeline.js")
    with open(js, encoding="utf-8", newline="") as f:
        text = f.read()
    fix = "scrollEl.scrollTop += adj.current;"
    assert text.count(fix) == 1, "时间线里那条修复不在了，这个对照失效了"
    with open(js, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(fix, "return elementScroll(offset, opts, instance);"))
    bad = bp.probe(root=str(tmp_path))
    assert bad["ok"] is False and any("脚本刚滚的量被盖掉了" in p for p in bad["problems"]), bad["problems"]
    assert all("脚本刚滚的量被盖掉了" in p for p in bad["problems"]), bad["problems"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_sub_pane_keeps_its_stream_after_activating_its_tab(tmp_path):
    """变异自检（沙箱副本）：激活子代理 tab 时把这个窗格自己的流停掉的那个缺陷——激活 tab 传的是任务号，窗格的仓库只按
    代理号登记。副本是与真实页面一样的完整页面：带着修复时，点 tab 条上它自己那一格之后再推来的一行出现在窗格里；
    只拿掉修复（聚焦时不再认任务号），探针必须报出那一条。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    js = os.path.join(str(tmp_path), "web", "js", "harness", "v4main.js")
    with open(js, encoding="utf-8", newline="") as f:
        text = f.read()
    fix = "if (k === key || e.tid === key) {"
    assert text.count(fix) == 1, "会话页里那条修复不在了，这个对照失效了"
    with open(js, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(fix, "if (k === key) {"))
    bad = bp.probe(root=str(tmp_path))
    assert bad["ok"] is False and any("这个窗格的流被停了" in p for p in bad["problems"]), bad["problems"]
    assert all("这个窗格的流被停了" in p for p in bad["problems"]), bad["problems"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_conversation_survives_switching_tabs_away_and_back(tmp_path):
    """变异自检（沙箱副本）：切走标签页时对会话流的根做快照、清空，切回来再塞回静态页面的那段。会话流是 React 根，
    塞回来的节点不归它管。副本是与真实页面一样的完整页面：切走再切回，挂着的行、最上面那一轮与切走前一致，滚到顶、
    滚回底列表都跟着换；把那一段加回去，探针必须报出切回之后的问题。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    t = good["measured"].get("tabSwitch") or {}
    assert not t.get("skip") and t.get("away", {}).get("hidden"), t
    js = os.path.join(str(tmp_path), "web", "js", "harness", "shell.js")
    with open(js, encoding="utf-8", newline="") as f:
        text = f.read()
    guard = "    if (isHg !== wasHg) _hgPanelMode(isHg);\n"
    assert text.count(guard) == 1, "切换守卫里那一句不在了，这个对照失效了"
    old = ("    const _fe = document.querySelector('[data-hg-flow]');\n"
           "    if (wasHg && !isHg && !_HG.busy && _fe && _fe.innerHTML) { _HG.flowSnap = _fe.innerHTML; _fe.innerHTML = ''; }\n"
           "    else if (isHg && !wasHg && _HG.flowSnap && _fe) { _fe.innerHTML = _HG.flowSnap; _HG.flowSnap = ''; }\n")
    with open(js, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(guard, old + guard))
    bad = bp.probe(root=str(tmp_path))
    assert bad["ok"] is False, bad["problems"]
    # 这条要证明的是「拿掉修复，切标签页那一趟会报」：那一趟自己的判据至少报出一条就算；探针别处的问题各有自己的用例
    said = bp._tab_problems(bad["measured"].get("tabSwitch"))
    assert said and any(p in said for p in bad["problems"]), bad["problems"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_header_is_painted_by_the_composer_components(tmp_path):
    """变异自检（沙箱副本）：顶栏的标题、项目目录、状态词是 React 组件画的（composer/topbar.jsx），挂在模板留的两个槽里。
    副本是与真实页面一样的完整页面：三样都画出来、排在同一行里，标题是兜底的「会话」；把标题那一个节点从组件里拿掉，
    探针必须报出「顶栏的标题没画出来」。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    h = good["measured"].get("header") or {}
    assert h["title"]["text"] == "会话" and h["h"] <= bp.MAX_HEADER_PX, h
    js = os.path.join(str(tmp_path), "web", "js", "harness", "composer", "topbar.js")
    with open(js, encoding="utf-8", newline="") as f:
        text = f.read()
    line = '/* @__PURE__ */ jsx("span", { className: "hg-title", "data-hg-title": true, children: title })'
    assert text.count(line) == 1, "顶栏组件里标题那一个节点不在了，这个对照失效了"
    with open(js, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(line, "null"))
    bad = bp.probe(root=str(tmp_path))
    assert bad["ok"] is False and any("顶栏的标题没画出来" in p for p in bad["problems"]), bad["problems"]
    assert all(p.startswith("顶栏的标题没画出来") for p in bad["problems"]), bad["problems"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_ctx_ring_is_painted_from_the_ui_state(tmp_path):
    """变异自检（沙箱副本）：输入卡底部一行的上下文圆环是 React 组件画的（composer/foot.jsx），数据是界面状态里的
    ctxRing。探针的页面给不出会话的窗口，圆环只该有底轨。把底轨那一个节点从组件里拿掉，探针必须报出「里面没有底轨」。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    r = good["measured"].get("ring") or {}
    assert r.get("there") and r.get("track") and not r.get("pct") and not r.get("warn"), r
    js = os.path.join(str(tmp_path), "web", "js", "harness", "composer", "foot.js")
    with open(js, encoding="utf-8", newline="") as f:
        text = f.read()
    track = ('/* @__PURE__ */ jsx("circle", { cx: "12", cy: "12", r: "10", fill: "none", '
             'stroke: "var(--border)", strokeWidth: "3" })')
    assert text.count(track) == 1, "圆环组件里底轨那一个节点不在了，这个对照失效了"
    with open(js, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(track, "null"))
    bad = bp.probe(root=str(tmp_path))
    assert bad["ok"] is False and any("里面没有底轨" in p for p in bad["problems"]), bad["problems"]
    assert all(p.startswith("上下文圆环画出来了，可里面没有底轨") for p in bad["problems"]), bad["problems"]


def test_sub_form_follows_the_subagent_feed_rules():
    """把全量投影翻成子代理形态的那个桩（big_probe._sub_form，探针的子窗格趟喂的就是它），拿一份小样本核规则，
    不依赖浏览器：哪些行不进行流、怎么截断、哪一条开一轮、最后一轮没输出的不进这一份、结论不另补。"""
    bp = _load("big_probe.py")
    # 不进行流的用户消息、截断、压缩续接的总结不开轮：不进行流的用户消息、截断、压缩续接的总结不开轮、结论不另补
    feed = [{"rowId": 1, "kind": "turn_header"}, {"rowId": 2, "kind": "user_input", "text": "  <system-reminder>喂</system-reminder>  "},
            {"rowId": 3, "kind": "user_input", "text": "[handback-send-enforce] 交回"},
            {"rowId": 4, "kind": "user_input", "text": "  去改 a.py  " + "长" * 1300},
            {"rowId": 5, "kind": "assistant_text", "text": "正" * 2500}, {"rowId": 6, "kind": "reasoning", "text": "思" * 2500},
            {"rowId": 7, "kind": "subagent"}, {"rowId": 8, "kind": "marker"},
            {"rowId": 9, "kind": "user_input", "text": "This session is being continued from a previous conversation"},
            {"rowId": 10, "kind": "assistant_text", "text": "  结论全文  "}]
    f = bp._sub_form(feed)
    rows = f["snap"]["rows"]
    assert [r["rowId"] for r in rows] == [4, 5, 6, 9, 10] and all(r["turnId"] == "s" for r in rows), rows
    # 派发消息只去首尾空白（中间的照留）、截到一千二百字；正文与思考截到两千字
    assert rows[0]["text"] == ("去改 a.py  " + "长" * 1300)[:1200], rows[0]["text"][:12]
    assert len(rows[1]["text"]) == len(rows[2]["text"]) == 2000, rows[1:3]
    assert f["snap"]["state"] == {"done": True, "err": False, "final": "  结论全文  ", "_doneAt": 0}, f["snap"]["state"]
    assert (f["rounds"], f["snap"]["older"], f["snap"]["firstRowId"]) == ([[4, 5, 6, 9, 10]], False, 4), f
    # 结论就是最后一条正文的全文：没被截断的不另补
    assert (f["final_row"], bp._sub_shape(f)) == (10, {"rows": 5, "turns": 1, "final_row": 10}), bp._sub_shape(f)
    # 最后一条正文长过上限、行里只有截断的那一截：结论排在末行之后
    g = bp._sub_form(feed[:9] + [dict(feed[9], text="结" * 2500)])
    assert g["final_row"] == 10.25 and len(g["snap"]["state"]["final"]) == 2500, g["final_row"]
    assert [r["rowId"] for r in g["snap"]["rows"]] == [4, 5, 6, 9, 10] and g["snap"]["rows"][-1]["text"] == "结" * 2000
    # 最后一轮一个字都还没说的（只有派发消息）不进这一份
    h = bp._sub_form(feed + [{"rowId": 11, "kind": "user_input", "text": "再跑一趟"}])
    assert [r["rowId"] for r in h["snap"]["rows"]] == [4, 5, 6, 9, 10] and h["snap"]["state"] == f["snap"]["state"], h["snap"]["state"]


def test_live_script_follows_the_feed_rules():
    """实时趟的剧本（big_probe._live_script）照后端出帧的地方写，拿小样本核规则，不依赖浏览器：行号接在全量投影之后、
    整行更新带全字段、痕迹行没有回合号、每一步在推的那一刻才求时刻、待办清单每一步各给一份。另有注册表的一份应答，
    与「哪条订阅流的连接能拿走待推的帧」。"""
    bp = _load("big_probe.py")
    steps = bp._live_script(3097)
    n, m = bp.STREAM_ROWS, bp.BODY_ROWS
    assert len(steps) == 17 + n + m
    t0 = int(time.time() * 1000)
    out = [step() for step in steps]
    ats = [d["row"]["at"] for one in out for d in one if "row" in d]
    assert min(ats) >= t0 and max(ats) <= int(time.time() * 1000), "时刻是推的那一刻的"
    op = lambda i: [(d["op"], d.get("row", {}).get("rowId")) for d in out[i]]
    t1, t2 = bp.LIVE_TURNS[:2]
    # 新回合起跑：回合头、提问、置忙
    assert op(0) == [("row.appended", 3098), ("row.appended", 3099), ("state.updated", None)]
    head = out[0][0]["row"]
    assert (head["turnId"], head["kind"], head["state"], head["origin"], head["startedAt"]) == (t1, "turn_header", "running", "userInput", head["at"])
    assert out[0][2]["patch"] == {"busy": True, "curTurn": t1}
    # 两个工具起跑（其中一个是派出子代理）与子代理的镜像行
    assert op(1) == [("row.appended", 3100), ("row.appended", 3101), ("row.appended", 3102)]
    bash, task, sub = [d["row"] for d in out[1]]
    assert (bash["tid"], bash["tool"], bash["status"], bash["input"], bash["turnId"]) == ("probe-tool-1", "Bash", "running", {"command": "npm test --silent"}, t1)
    assert (task["tid"], task["tool"], task["input"]["description"], task["input"]["subagent_type"]) == ("probe-task-1", "Task", bp.LIVE_DESC, "Explore")
    assert (sub["kind"], sub["tid"], sub["status"], sub["childTopic"], sub["summary"]) == ("subagent", "probe-task-1", "running", "sub:" + bp.LIVE_AGENT, bp.LIVE_DESC)
    # 工具收尾、子代理终态、回合收尾：整行更新带全字段
    assert op(2) == [("row.upserted", 3100)] and op(3) == [("row.upserted", 3102)]
    done = out[2][0]["row"]
    assert (done["status"], done["output"], done["tid"], done["tool"], done["input"], done["endedAt"] >= done["startedAt"]) == ("success", "ok: 3 passed", "probe-tool-1", "Bash", bash["input"], True)
    fin = out[3][0]["row"]
    assert (fin["status"], fin["summary"], fin["childTopic"], fin["tid"]) == ("success", "看完了，没问题", "sub:" + bp.LIVE_AGENT, "probe-task-1")
    assert op(4) == [("row.upserted", 3098), ("state.updated", None)]
    assert (out[4][0]["row"]["state"], out[4][0]["row"]["activeMs"], out[4][0]["row"]["model"], out[4][1]["patch"]) == ("success", 4200, "probe-model", {"busy": False})
    # 第二个回合：续派、更新待办清单、置忙
    assert op(5) == [("row.appended", 3103), ("row.appended", 3104), ("row.appended", 3105), ("row.appended", 3106), ("state.updated", None)]
    send, todo = out[5][2]["row"], out[5][3]["row"]
    assert (send["tool"], send["tid"], send["input"], send["turnId"]) == ("SendMessage", "probe-send-1", {"to": bp.LIVE_AGENT, "message": "再看一眼"}, t2)
    assert (todo["tool"], todo["input"]["todos"], todo["turnId"]) == ("TodoWrite", list(bp.LIVE_TODOS), t2)
    assert [d["row"]["turnId"] for d in out[5] if "row" in d] == [t2] * 4 and out[5][4]["patch"] == {"busy": True, "curTurn": t2}
    # 用户点了停止之后后端的中断：痕迹行没有回合号、没定稿的回合头翻成被取消、置闲
    assert op(6) == [("row.appended", 3107), ("row.upserted", 3103), ("state.updated", None)]
    mark, cut = out[6][0]["row"], out[6][1]["row"]
    assert (mark["turnId"], mark["kind"], mark["mkind"]) == ("", "marker", "interrupted")
    assert (cut["state"], cut["turnId"], cut["model"], cut["startedAt"] <= cut["endedAt"]) == ("cancelled", t2, "probe-model", True)
    assert out[6][2]["patch"] == {"busy": False}
    # 压缩开始、结束
    assert out[7][0]["patch"]["compacting"] is True and out[7][0]["patch"]["compactT0"] >= t0
    # 剧本是探针自己拼的补丁，不过产品的出帧函数：产品在压缩结束那一拍还会落一条「上下文已压缩」的
    # 分界记号（v4feed 的出帧测试管那条），剧本里没有
    assert out[8] == [{"op": "state.updated", "patch": {"compacting": False}}]
    # 再续派一次，然后会话在别处被打断：没人做本地收尾，后端的退出痕迹行到了
    t3 = bp.LIVE_TURNS[2]
    assert op(9) == [("row.appended", 3108), ("row.appended", 3109), ("row.appended", 3110), ("state.updated", None)]
    assert (out[9][2]["row"]["tool"], out[9][2]["row"]["input"]["to"], out[9][0]["row"]["turnId"], out[9][3]["patch"]["curTurn"]) == ("SendMessage", bp.LIVE_AGENT, t3, t3)
    assert op(10) == [("row.appended", 3111), ("row.upserted", 3108), ("state.updated", None)]
    assert (out[10][0]["row"]["mkind"], out[10][0]["row"]["turnId"], out[10][1]["row"]["state"], out[10][2]["patch"]) == ("exit", "", "cancelled", {"busy": False})
    # 逐字趟：再开一个回合，一条思考行的第一批字符建行（带「流出中」的记号）、不占行号地一拍一拍追加、定稿换整行、回合收尾
    st = bp.STREAM_TURN
    assert op(11) == [("row.appended", 3112), ("row.appended", 3113), ("state.updated", None)]
    assert (out[11][0]["row"]["turnId"], out[11][0]["row"]["state"], out[11][1]["row"]["turnId"], out[11][2]["patch"]) == (
        st, "running", st, {"busy": True, "curTurn": st})
    assert op(12) == [("row.appended", 3114)]
    first = out[12][0]["row"]
    assert (first["kind"], first["turnId"], first["text"], first["streaming"]) == ("reasoning", st, bp.STREAM_FIRST, True)
    beat = [{"op": "row.delta", "rowId": 3114, "path": "text", "append": bp.STREAM_LINE}]
    assert all(one == beat for one in out[13:13 + n]), out[13:13 + n]
    fin = out[13 + n][0]["row"]
    assert (out[13 + n][0]["op"], fin["kind"], fin["turnId"], "streaming" in fin, fin["text"]) == (
        "row.upserted", "reasoning", st, False, bp.STREAM_FIRST + bp.STREAM_LINE * n)
    # 正文逐字趟：思考定稿之后正文行也逐字流出——第一批字符建行（带「流出中」的记号）、一拍一拍追加、定稿换整行；回合收尾
    assert op(14 + n) == [("row.appended", 3115)]
    body0 = out[14 + n][0]["row"]
    assert (body0["kind"], body0["turnId"], body0["text"], body0["streaming"], body0["model"]) == (
        "assistant_text", st, bp.BODY_FIRST, True, "probe-model")
    assert all(one == [{"op": "row.delta", "rowId": 3115, "path": "text", "append": part}]
               for one, part in zip(out[15 + n:15 + n + m], bp.BODY_PARTS)), "每一拍追加的是各自的那一段"
    body = out[15 + n + m][0]["row"]
    assert (out[15 + n + m][0]["op"], body["kind"], body["turnId"], "streaming" in body, body["text"]) == (
        "row.upserted", "assistant_text", st, False, bp.BODY_FIRST + "".join(bp.BODY_PARTS))
    assert op(16 + n + m) == [("row.upserted", 3112), ("state.updated", None)]
    assert (out[16 + n + m][0]["row"]["state"], out[16 + n + m][1]["patch"]) == ("success", {"busy": False})
    # 正文里段落、标题、两种列表、表格、引用、代码围栏、行内代码、粗体、链接都有；表格与围栏一行一拍、各不少于十拍
    whole = bp.BODY_FIRST + "".join(bp.BODY_PARTS)
    assert all(x in whole for x in ("## ", "### ", "- ", "1. ", "|---|---|---|", "> ", "```js\n", "`mdstream.js`", "**改完了**", "](")), whole
    assert (sum(1 for p in bp.BODY_PARTS if p.startswith("|")), sum(1 for p in bp.BODY_PARTS if "console.log" in p)) == (11, 14)
    # 追加的行号是连着的十八个
    added = sorted(d["row"]["rowId"] for one in out for d in one if d["op"] == "row.appended")
    assert added == list(range(3098, 3116)), added
    # 每一步在推的那一刻才求值；待办清单每一步各给一份
    time.sleep(0.006)
    again = steps[5]()
    assert again[0]["row"]["at"] > out[5][0]["row"]["at"] and again[3]["row"]["input"]["todos"] is not todo["input"]["todos"]
    # 注册表的一份应答：派出去的那个做完了、调用号桥到它的代理号，另一个是只在注册表里有的
    reg = json.loads(bp._reg_answer(t0))
    a, old = reg["agents"][bp.LIVE_AGENT], reg["agents"][bp.LIVE_OLD_AGENT]
    assert (reg["ok"], reg["tidMap"]) == (True, {"probe-task-1": bp.LIVE_AGENT, "toolu_old_1": bp.LIVE_OLD_AGENT})
    assert (a["status"], a["type"], a["desc"], a["tids"], a["doneAt"], a["t0"] < a["doneAt"]) == ("done", "Explore", bp.LIVE_DESC, ["probe-task-1"], t0, True)
    assert (old["status"], old["desc"], old["doneAt"]) == ("done", bp.LIVE_OLD_DESC, t0 - 50000)
    # 接口桩手里的三样：剧本的行号接在全量投影之后、序号接在快照之后、两个队列是空的
    w = {"rows": [{"rowId": 3}, {"rowId": 7}], "head": {"seq": 100}}
    bp._live_world(w)
    assert (w["liveBase"], w["liveSeq"], w["live"], w["regq"], len(w["script"]), bp._live_cfg(w)["base"],
            bp._live_cfg(w)["streamRows"], bp._live_cfg(w)["bodyRows"]) == (
            7, 100, [], [], 17 + bp.STREAM_ROWS + bp.BODY_ROWS, 7, bp.STREAM_ROWS, bp.BODY_ROWS)
    # 只有最新的那条主窗连接能拿走待推的帧；子代理的连接不能
    assert (bp._streamOwns({"streamN": 2}, 0), bp._streamOwns({"streamN": 2}, 1), bp._streamOwns({"streamN": 2}, 2)) == (False, False, True)
    assert bp._streamOwns({}, 1) is False, "对照：还没登记过的连接号什么都拿不走"


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_live_books_follow_the_feed_on_the_real_page(tmp_path):
    """变异自检（沙箱副本）：实时趟在真实页面上验的那几笔，拿掉任何一笔探针必须报出是哪一件——
      会话被别处打断的收场不交给会话页——在跑的子代理没人落定；
      点「停止」的本地收尾往会话流的消息区里放旧画法的行——多出游离的行；
      主代理续派的消息不交给子窗格——窗格里没有那条消息；
      旧层的自愈检查认不出会话流画的窗格——把它当成空壳重开；
      来向消息不记账——窗格关掉再开之后续派的那条消息没了；
      逐字的一拍画长了不在提交里贴底——提交完那一刻离着底。
    副本是与真实页面一样的完整页面。回合的账（哪个回合被取消、哪个成功）现在只在投影里，会话页不记——
    「停止之后才开的回合被当成重复吞掉」那一笔随记账机制一起退役，这里不再变异它。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    assert len(good["measured"]["live"]["steps"]) == 16, good["measured"]["live"]
    LOCAL = "      setBusy(false);\n      try { showBanner('中断' + why + '，已本地收尾', 3000); } catch (_) {}\n"
    for rel, a, b, words in (
            ("web/js/harness/flow/convhost.js", "      callHook(o.hooks.turnAbort, row);\n", "", "被别处打断之后在跑的子代理没落定"),
            # 点停止的本地收尾里塞一句往消息区放旧画法的行：消息区里就多出一个游离的孩子
            ("web/js/harness/chatctl.js", LOCAL,
             "      try { document.querySelector('[data-hg-flow]').insertAdjacentHTML('beforeend', "
             "'<div class=\"h-exit\">已停止</div>'); } catch (_) {}\n" + LOCAL, "多出来的是游离的行"),
            ("web/js/harness/v4main.js", "      try { e.render.note(t); } catch (err) {}\n", "      try { } catch (err) {}\n",
             "续派之后那条消息没进它的窗格"),
            # 窗格三态的判定与自愈里的「已挂着不重建」是串联的两道：三态判成 live 就不进自愈，进了也被后一道拦下——一起去掉才回到旧行为
            ("web/js/harness/subpane.js",
             [("    if (tb.conv) return 'live';\n", ""), ("    if (tb.conv) return tb;", "")], None,
             "自愈检查跑过之后窗格被重开了"),
            ("web/js/harness/v4main.js", "    _subNotes.put(key, t);\n", "", "窗格关掉再开之后"),
            ("web/js/harness/flow/timeline.js",
             "  useSource(model.live);\n  useLayoutEffect(() => {\n    if (hooks.following()) hooks.scrollBottom(false);\n  });\n",
             "  useSource(model.live);\n", "到达的那一帧没贴着底")):
        path = os.path.join(str(tmp_path), rel)
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        pairs = a if isinstance(a, list) else [(a, b)]
        changed = text
        for old, new in pairs:
            assert changed.count(old) == 1, "副本里找不到这一处，这个对照失效了：%s｜%r" % (rel, old[:60])
            changed = changed.replace(old, new)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(changed)
        bad = bp.probe(root=str(tmp_path))
        assert bad["ok"] is False and any(words in p for p in bad["problems"]), (rel, bad["problems"])
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_streaming_body_follows_the_feed_on_the_real_page(tmp_path):
    """变异自检（沙箱副本）：正文逐字流出那一趟在真实页面上验的那几笔，拿掉任何一笔探针必须报出是哪一件——
      流出中的正文条目不画——第一批字符到了之后一个容器都没有、每一拍该动的都没画上；
      永远不切稳定部分——只稳定下来 0 块；
      稳定部分每拍作废重来——动了已经稳定的块；
      刚定稿的那一次退回懒增强代码块——定稿之后离底留了空隙（离底取定稿那一步起这一块每变一次时的最大值：
      懒的那一路增强在提交之外的下一帧，长高要到再下一帧才被贴底兜回去，只在两帧之后读一次的话，读数落在那一帧里
      还是外面看帧的相位——整批跑的时候碰到过一次不报）；
      稳定下来的代码块不增强——定稿前后这一块的高度变了；还在长的代码块不套壳——那一拍没带壳。
    副本是与真实页面一样的完整页面。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    for rel, a, b, words in (
            ("web/js/harness/flow/turn.js",
             '    return /* @__PURE__ */ jsx(TextRow, { item: it, unit, isLast });\n  }\n  if (it.type === "user")',
             '    return it.streaming ? null : /* @__PURE__ */ jsx(TextRow, { item: it, unit, isLast });\n  }\n  if (it.type === "user")',
             "正文逐字趟第 1, 2, 3, 4, 5, 6, 7, 8… 拍该动的没在"),
            ("web/js/harness/flow/mdstream.js", "    if (starts.length >= 2) {\n", "    if (false) {\n",
             "正文逐字趟只稳定下来 0 块"),
            ("web/js/harness/flow/mdstream.js",
             "    if (done.length && !src.startsWith(head)) { cut = 0; head = ''; done = []; }\n",
             "    if (done.length) { cut = 0; head = ''; done = []; }\n",
             "动了已经稳定的块"),
            ("web/js/harness/flow/items.js", "  const [wasLive] = useState(streaming);\n", "  const [wasLive] = useState(false);\n",
             "正文定稿之后离底"),
            ("web/js/harness/flow/items.js",
             "    if (doneRef.current) codeBlockEnhance(doneRef.current);\n",
             "    if (false && doneRef.current) codeBlockEnhance(doneRef.current);\n",
             "正文定稿前后这一块的高度从"),
            ("web/js/harness/flow/items.js",
             "    if (ref.current) codeBlockEnhance(ref.current, true);\n",
             "    if (false && ref.current) codeBlockEnhance(ref.current, true);\n",
             "还在长的代码块没带壳")):
        path = os.path.join(str(tmp_path), rel)
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        assert text.count(a) == 1, "副本里找不到这一处，这个对照失效了：%s" % rel
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text.replace(a, b))
        bad = bp.probe(root=str(tmp_path))
        assert bad["ok"] is False and any(words in p for p in bad["problems"]), (rel, bad["problems"])
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)


def test_probe_session_says_what_the_debugger_answered():
    """探针的会话层：调试口回错误包要抛出来说明是哪条请求、什么错（原先当空结果还回去——等就绪只会哑等到超时，
    页面里那一段只会说「没报回结果」）。对照：正常应答与应答之前收到的事件照旧、等不到应答抛超时；等就绪时最后
    一次的回包 / 错误记进 note；两个探针用的是同一个判定。"""
    bp, bo = _load("big_probe.py"), _load("boot_probe.py")

    class WebSocketTimeoutException(Exception):
        pass

    class FakeWs(object):
        def __init__(self, replies):
            self.replies, self.sent = list(replies), []

        def send(self, text):
            self.sent.append(json.loads(text))

        def settimeout(self, t):
            pass

        def recv(self):
            if not self.replies:
                raise WebSocketTimeoutException()
            return json.dumps(self.replies.pop(0))

    err = {"id": 1, "error": {"code": -32000, "message": "Execution context was destroyed."}}
    s = bp._Session(FakeWs([{"method": "Runtime.executionContextDestroyed", "params": {}}, err]))
    with pytest.raises(RuntimeError) as info:
        s.send("Runtime.evaluate", {"expression": "1"})
    assert "Runtime.evaluate" in str(info.value) and "Execution context was destroyed" in str(info.value), info.value
    assert [e["method"] for e in s.events] == ["Runtime.executionContextDestroyed"], "应答之前收到的事件照留"
    # 对照：正常应答还回去的是 result 那一块；等不到应答抛超时
    ok = bp._Session(FakeWs([{"id": 1, "result": {"result": {"value": True}}}]))
    assert ok.send("Runtime.evaluate") == {"result": {"value": True}}
    assert (ok.ws.sent[0]["id"], ok.ws.sent[0]["method"]) == (1, "Runtime.evaluate")
    with pytest.raises(TimeoutError):
        bp._Session(FakeWs([])).send("Page.navigate", timeout=0.05)
    # 两个探针共用的判定：正常应答是 None，错误包一句话
    assert bo.reply_error({"id": 1, "result": {}}, "Page.navigate") is None
    assert bo.reply_error(err, "Runtime.evaluate") == 'Runtime.evaluate 回了错误：{"code": -32000, "message": "Execution context was destroyed."}'

    # 等就绪：等不到时最后一次的错记在 note 里；等到了记的是回包
    class Dead(object):
        def send(self, *a, **k):
            raise RuntimeError("Runtime.evaluate 回了错误：Execution context was destroyed.")

    class Live(object):
        def send(self, *a, **k):
            return {"result": {"value": True}}

    note = {}
    assert bp._wait(Dead(), "x", 0.1, note) is False
    assert "Execution context was destroyed" in note["last"], note
    note = {}
    assert bp._wait(Live(), "x", 1, note) is True
    assert "调试口回包" in note["last"], note
    assert bp._wait(Live(), "x", 1) is True, "不给 note 也行"
    assert bp._not_ready({}) == "页面没就绪时最后一次求值那头：一次都没求值"
    note = {"last": "求值没成：RuntimeError 调试口回了错误"}
    assert bp._not_ready(note) == "页面没就绪时最后一次求值那头：求值没成：RuntimeError 调试口回了错误"


def test_probe_retries_when_the_page_never_got_up_but_not_for_real_findings():
    """「页面没起来值得重来一次」：一拍都没量到、问题清单是「页面没就绪」加上跟着出来的那几句（没报回结果、
    最后一次求值那头的情况）——重来；量到了、或有人说页面哪里坏了（异常、模块没加载上）——是被测对象的结论，
    不重来。"""
    bp = _load("big_probe.py")
    assert not bp._never_got_up({"measured": {"first": 1}, "problems": []}), "量到了：正常结论"
    dead = {"measured": None, "problems": ["页面没就绪", "页面里那一段没有报回结果", "页面没就绪时最后一次求值那头：求值没成：x"],
            "exceptions": [], "module_errors": []}
    assert bp._never_got_up(dead)
    assert bp._never_got_up({"skip": "CDP 连接失败", "measured": None, "problems": []})
    assert not bp._never_got_up(dict(dead, measured={"first": 1})), "对照：量到了就不是没起来"
    assert not bp._never_got_up(dict(dead, problems=["页面里那一段没有报回结果"])), "对照：页面就绪了、是页面里那一段没报回——不是没起来"
    assert not bp._never_got_up(dict(dead, module_errors=["x.js 没加载上"])), "对照：模块没加载上是要报的结论"
    assert not bp._never_got_up(dict(dead, exceptions=[{"text": "boom"}])), "对照：页面抛了是要报的结论"


def test_probe_retries_once_when_the_page_never_got_up_and_keeps_what_the_first_try_said():
    """跑一遍，页面根本没起来就收拾浏览器配置重来一次，头一趟的问题留在 first_try。对照：第一次就是被测对象的
    结论不重来；连不上调试口也重来；两次都没起来封顶一次。"""
    bp = _load("big_probe.py")
    dead = {"measured": None, "problems": ["页面没就绪", "页面里那一段没有报回结果"], "exceptions": [], "module_errors": []}
    good = {"measured": {"first": 1}, "problems": [], "exceptions": [], "module_errors": []}
    calls, resets = [], []

    def run():
        calls.append(1)
        return dict(dead) if len(calls) == 1 else dict(good)

    out, retries = bp._retry(run, lambda: resets.append(1))
    assert (retries, out["first_try"], out["measured"], len(calls), len(resets)) == (
        1, ["页面没就绪", "页面里那一段没有报回结果"], {"first": 1}, 2, 1)
    calls.clear()
    out, retries = bp._retry(lambda: calls.append(1) or dict(good), lambda: resets.append(1))
    assert (retries, len(calls), "first_try" in out) == (0, 1, False), "对照：第一次就是结论，不重来"
    calls.clear()
    real = dict(dead, module_errors=["x.js 没加载上"])
    out, retries = bp._retry(lambda: calls.append(1) or dict(real), lambda: resets.append(1))
    assert (retries, len(calls), out["module_errors"]) == (0, 1, ["x.js 没加载上"]), "对照：模块没加载上是要报的结论"
    calls.clear()
    lost = {"skip": "CDP 连接失败", "measured": None, "problems": [], "exceptions": [], "module_errors": []}
    out, retries = bp._retry(lambda: calls.append(1) or (dict(lost) if len(calls) == 1 else dict(good)), lambda: None)
    assert (retries, out["first_try"], len(calls)) == (1, [], 2), "连不上调试口也重来一次"
    calls.clear()
    out, retries = bp._retry(lambda: calls.append(1) or dict(dead), lambda: None)
    assert (retries, len(calls)) == (1, 2), "两次都没起来：封顶一次"


def test_kill_tree_kills_the_whole_tree_while_the_launcher_is_still_alive(monkeypatch):
    """收掉自己起的浏览器：趁启动器还活着按父子关系杀整棵树，再等它退出；启动器已经退了就不再按号动（树查不到、
    号可能已经分给了别的进程）。顺序反过来（先等退出再杀树）的话启动器先退、子进程就留下了。打桩 taskkill，不真杀进程。"""
    bp = _load("boot_probe.py")
    calls = []

    class Proc(object):
        def __init__(self, state=None):
            self.pid, self.state = 4321, state      # state：None 还活着，0 已经退出

        def poll(self):
            return self.state

        def wait(self, timeout=None):
            calls.append("wait %s" % timeout)
            self.state = 0

        def terminate(self):
            calls.append("terminate")

        def kill(self):
            calls.append("kill")

    def fake_run(args, **kw):
        calls.append("taskkill " + " ".join(args[1:]))
        return "killed"

    monkeypatch.setattr(bp, "_NT", True)
    monkeypatch.setattr(bp.subprocess, "run", fake_run)
    assert bp.subprocess.run is fake_run, "前提：会杀进程的那一步已经换成桩"
    bp.kill_tree(Proc())
    assert calls == ["taskkill /PID 4321 /T /F", "wait 10"], "活着：先杀树、后等退出"
    calls.clear()
    bp.kill_tree(Proc(0))
    assert calls == ["wait 10"], "已经退了：不再按号动"
    calls.clear()
    assert bp.kill_tree(None) is None and calls == [], "没有进程就什么都不做"
    monkeypatch.setattr(bp, "_NT", False)
    bp.kill_tree(Proc())
    assert calls == ["terminate", "wait 5", "kill"], "不在 Windows 上：终止、等、强杀，不按号杀树"


def test_boot_failures_sorts_each_kind_of_report():
    """探针的归类函数直接喂事件：求值期抛错进异常；依赖文件没取到时浏览器不抛异常，只有网络层带文件
    地址的一条失败——必须算进模块加载失败；样式表的 404 不算；页面自己打的 console.error / console.assert
    也进异常（被 catch 住的错误只有这一条报法），console.warn / console.log 不算。"""
    f = _load("boot_probe.py")._boot_failures
    not_found = "Failed to load resource: the server responded with a status of 404 (File not found)"
    exc, mod = f([
        {"method": "Runtime.exceptionThrown",
         "params": {"exceptionDetails": {"text": "Uncaught", "exception": {"description": "Error: boom"}}}},
        {"method": "Log.entryAdded", "params": {"entry": {"source": "network", "level": "error",
                                                          "text": not_found, "url": "http://h/vendor/react/react.js"}}},
        {"method": "Log.entryAdded", "params": {"entry": {"source": "network", "level": "error",
                                                          "text": not_found, "url": "http://h/web/style/flow.css?v=reg"}}},
        {"method": "Log.entryAdded", "params": {"entry": {"source": "javascript", "level": "error",
                                                          "text": "Failed to load module script: boom"}}},
        {"method": "Runtime.consoleAPICalled", "params": {"type": "error", "args": [{"value": "取页失败"},
            {"type": "object", "description": "Error: boom\n    at loadOlder"}],
            "stackTrace": {"callFrames": [{"url": "http://h/web/js/harness/convmodel.js", "lineNumber": 120}]}}},
        {"method": "Runtime.consoleAPICalled", "params": {"type": "assert", "args": [{"type": "object", "description": "Assertion failed"}]}},
        {"method": "Runtime.consoleAPICalled", "params": {"type": "warning", "args": [{"value": "只是提醒"}]}},
        {"method": "Runtime.consoleAPICalled", "params": {"type": "log", "args": [{"value": "日志"}]}},
        {"method": "Page.loadEventFired", "params": {}},
    ])
    assert [e["desc"] for e in exc] == ["Error: boom", "取页失败 Error: boom\n    at loadOlder", "Assertion failed"]
    assert [exc[1]["text"], exc[1]["url"]] == ["console.error", "http://h/web/js/harness/convmodel.js"]
    assert exc[2]["text"] == "console.assert" and exc[2]["url"] == ""
    assert len(mod) == 2 and any("vendor/react/react.js" in e for e in mod), mod
    assert any(e.startswith("Failed to load module script") for e in mod), mod
    assert not any("flow.css" in e for e in mod), mod
    assert f([{"method": "Page.loadEventFired", "params": {}}]) == ([], [])      # 对照：没有失败的事件两样都空
    assert f([{"method": "Runtime.consoleAPICalled", "params": {"type": "warning", "args": [{"value": "提醒"}]}}]) == ([], [])


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_first_screen_is_read_the_moment_the_timeline_appears(tmp_path, monkeypatch):
    """首屏那一组读数（投影只有尾部一窗）取自时间线刚出现在页面上的那一刻，不靠定时器轮询。变异自检（沙箱副本）：
    slowpoll 把轮询间隔拉到 SLOW_POLL_MS 毫秒——那时开头被截断的回合早已自动补齐，读数必须仍是观察器取的那一份、仍是
    尾部一窗；再把观察器拿掉，同一个现场下探针必须报出「首屏的读数不是在时间线出现的那一刻取的」，并且读到的就是
    「首屏 + 一页」（间隔必须够长：轮询醒来时补页一定已经接上，不能看它恰好醒在补页之前还是之后）。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    slow = bp.probe(fault=("slowpoll",), root=str(tmp_path))
    assert slow["ok"], slow["problems"]
    m = slow["measured"]
    assert m["firstReadBy"] == "mutation", m["firstReadBy"]
    assert (m["first"]["proj"], m["first"]["from"]) == (slow["shape"]["tail"], slow["shape"]["tail0"]), m["first"]
    eye = "watching.observe(host, { childList: true, subtree: true });"
    assert bp._DRIVE.count(eye) == 1, "探针里盯消息区的那一只观察器不在了，这个对照失效了"
    drive = bp._drive
    # 首屏那一趟不指定剧本（用探针自己的 _DRIVE）：换成拿掉观察器的那一份；别的趟各自指定了剧本，原样
    monkeypatch.setattr(bp, "_drive",
                        lambda s, cfg, mode, problems, d=None: drive(s, cfg, mode, problems,
                                                                      bp._DRIVE.replace(eye, "") if d is None else d))
    bad = bp.probe(fault=("slowpoll",), root=str(tmp_path))
    assert bad["ok"] is False, bad["problems"]
    assert any("不是在时间线出现的那一刻取的" in p for p in bad["problems"]), bad["problems"]
    assert any("应该是尾部一窗" in p for p in bad["problems"]), bad["problems"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_bottom_row_is_painted_by_the_composer_component(tmp_path):
    """变异自检（沙箱副本）：输入卡的底部一行整行是 React 组件画的（composer/foot.jsx），挂在模板留的那一个槽里。
    副本是与真实页面一样的完整页面：⋯、各颗钮、圆环、思考、模型、发送按顺序都是这一行的直接子元素；把模型 chip
    从组件里拿掉，探针必须报出「模型没画出来」与顺序不对。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    f = good["measured"].get("foot") or {}
    assert f.get("order") == bp.FOOT_ORDER and f["model"]["text"] == "模型 ▾" and f["think"]["text"] == "默认 ▾", f
    js = os.path.join(str(tmp_path), "web", "js", "harness", "composer", "foot.js")
    with open(js, encoding="utf-8", newline="") as fh:
        text = fh.read()
    # 转译产物把 jsx( 的参数折成多行：按正则找（空白与换行都认），不钉单行写法
    chip = re.compile(r'/\* @__PURE__ \*/ jsx\(\s*"button",\s*\{\s*className: "hg-chip",\s*"data-hg-model": true,')
    hits = list(chip.finditer(text))
    assert len(hits) == 1, "底部一行组件里模型 chip 不在了（或不止一个），这个对照失效了"
    with open(js, "w", encoding="utf-8", newline="") as fh:
        fh.write(text[:hits[0].start()] + "null && " + text[hits[0].start():])
    bad = bp.probe(root=str(tmp_path))
    assert bad["ok"] is False and any("底部一行的模型没画出来" in p for p in bad["problems"]), bad["problems"]
    assert any("底部一行从左到右是" in p for p in bad["problems"]), bad["problems"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_more_menu_opens_and_closes_on_the_real_page(tmp_path):
    """变异自检（沙箱副本）：⋯ 菜单（输入卡底部一行的窄屏收纳）是 React 组件自己的开合状态。副本是与真实页面一样的
    完整页面：挤窄之后点 ⋯ 开出七项，再点、点外面、变宽都收起，点「权限」弹层贴着 ⋯。只拿掉「点外面关闭」的那一只
    监听，探针必须报出那一句；再拿掉「变宽就收起」那一条，必须报出那一句。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    x = good["measured"].get("menu") or {}
    assert (x.get("opened") or {}).get("items") == bp.MENU_ITEMS, x
    assert (x.get("pop") or {}).get("there") and x.get("popGone"), x
    js = os.path.join(str(tmp_path), "web", "js", "harness", "composer", "foot.js")
    with open(js, encoding="utf-8", newline="") as fh:
        text = fh.read()
    eye = '    document.addEventListener("click", outside);\n'
    wide = "if (!narrow) setMoreOpen(false);"
    assert text.count(eye) == 1 and text.count(wide) == 1, "菜单的关闭逻辑不在了，这个对照失效了"
    for line, instead, said in ((eye, "", "点了菜单外面之后菜单还开着"),
                                (wide, wide.replace("if (!narrow)", "if (false)"),
                                 "菜单开着的时候输入卡变宽了，菜单没收起来")):
        assert line != instead
        with open(js, "w", encoding="utf-8", newline="") as fh:
            fh.write(text.replace(line, instead))
        bad = bp.probe(root=str(tmp_path))
        assert bad["ok"] is False and any(said in p for p in bad["problems"]), (said, bad["problems"])


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_composer_upper_is_painted_by_the_composer_components(tmp_path):
    """变异自检（沙箱副本）：输入卡的头（项目目录 chip、成员说明）、附件条、引用条是 React 组件画的
    （composer/upper.jsx），挂在模板留的三个槽里。副本是与真实页面一样的完整页面：项目 chip 写着「选择项目 ▾」，
    成员说明、附件条、引用条不画；把项目 chip 找节点用的名字改掉，探针必须报出「项目 chip 没画出来」。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    u = good["measured"].get("upper") or {}
    assert (u.get("proj") or {}).get("text") == "选择项目 ▾" and not u.get("tag") and not u.get("atts"), u
    js = os.path.join(str(tmp_path), "web", "js", "harness", "composer", "upper.js")
    with open(js, encoding="utf-8", newline="") as fh:
        text = fh.read()
    chip = '"data-hg-proj": true,'
    assert text.count(chip) == 1, "输入卡头的组件里项目 chip 不在了，这个对照失效了"
    with open(js, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(chip, '"data-hg-proj-x": true,'))
    bad = bp.probe(root=str(tmp_path))
    assert bad["ok"] is False and any("项目 chip 没画出来" in p for p in bad["problems"]), bad["problems"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_composer_roots_do_not_push_the_first_timeline_behind_the_leading_fill(tmp_path):
    """变异自检（沙箱副本）：整页骨架的 React 根初次挂载同步做（page/host.js 的 flushSync）——骨架同步提交，后面
    的装配才拿得到原生节点（nodes.*；V4Main / _hgNarrowSync / teamMount 等）。先空跑一遍再跑被测的两遍（同一个进程里
    跑的第二遍起是「页面就绪后紧接着切会话、代码还没热」的现场）。副本带着同步挂载时探针全绿；拿掉同步（交回调度器：
    pageMount 返回时骨架还没提交，nodes.* 全是 null），后续装配直接抛错——探针必须报出「页面里那一段抛了」或
    「会话面板没建出来」（不再报旧的「首屏投影是 260 行」：每槽一个根的旧骨架退役后，现场变成整页骨架拿不到节点）。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    idle = bp.probe(root=str(tmp_path))
    assert idle["ok"], "空跑的那一遍探针自己红了：%s" % idle["problems"]
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    host = os.path.join(str(tmp_path), "web", "js", "harness", "page", "host.js")
    with open(host, encoding="utf-8", newline="") as fh:
        text = fh.read()
    imp, wrap = "import { flushSync } from 'react-dom';", "flushSync(() => _root.render("
    assert text.count(imp) == 1 and text.count(wrap) == 1 and text.count("_root.render(") == 1, "同步挂载不在了，这个对照失效了"
    with open(host, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(imp, "const flushSync = (fn) => fn();"))
    bad = bp.probe(root=str(tmp_path))
    assert bad["ok"] is False and any(("页面里那一段抛了" in p or "会话面板没建出来" in p) for p in bad["problems"]), bad["problems"]


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_rail_scrolls_on_its_own_on_the_real_page(tmp_path):
    """变异自检（沙箱副本，用「回合多」剧本——轨里 150 枚刻度装不下，才滚得动）：导轨在自己的滚动区里滚，滚动条不露、
    没有翻页钮；高亮的那一枚只在冒出可见范围时滚进来（用户报「还有滚动条，但是导轨本身滚动不了！」「向上的箭头也
    巨丑！」）。副本是与真实页面一样的完整页面：带着这套时探针全绿。改坏——滚动时每次都把高亮那枚拽回刻度区正中
    （用户报的那一种写法）：探针必须报出「在轨上滚到……轨的滚动位置被改回去了」。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path), script="many")
    assert good["ok"], good["problems"]
    rs = good["measured"]["rail_scroll"]
    assert rs["pg"] == 0 and rs["bar"] == "none" and rs["over"] > 4 and len(rs["steps"]) == 4, rs
    assert all(abs(s["got"] - s["want"]) <= 1 for s in rs["steps"]), rs["steps"]
    src = os.path.join(str(tmp_path), "web", "js", "harness", "flow", "rail.js")
    with open(src, encoding="utf-8", newline="") as fh:
        text = fh.read()
    old = '    el.classList.toggle("more-dn", sc.scrollTop + sc.clientHeight < sc.scrollHeight - 1);'
    assert text.count(old) == 1, "对照失效了：这一处不在了"
    # 直接查页面上高亮的那一枚，不取组件里那个索引：挂在滚动事件上的那个函数是首次渲染时捕获的，那一刻刻度清单还没到，
    # 索引是 −1——照索引写的话这段变异是死代码，报不报全看那一趟刻度先到还是监听先挂
    pull = ('\n    const hot = sc.querySelector(".fl-rail-t.act");'
            '\n    if (hot) sc.scrollTop = hot.offsetTop - sc.clientHeight / 2;')
    with open(src, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(old, old + pull))
    bad = bp.probe(root=str(tmp_path), script="many")
    missing = [w for w in ("在轨上滚到", "轨的滚动位置被改回去了") if not any(w in p for p in bad["problems"])]
    assert bad["ok"] is False and not missing, (missing, bad["problems"])


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_far_tick_on_a_slow_backend_waits_then_lands():
    """慢后端（接口桩的补页每个请求延迟 300 毫秒）下点窗口之外的刻度。用户点名的三件事只在更慢的机器上出，这里钉两样。
    产品：三枚都落到自己的回合上、为它取历史的那一趟只取到它第一行所在的那一页、等历史的时间不计进校准的账。
    探针：开头自动补齐没收尾不点——页间隔比稳定窗还长的时候，只看首行号稳多久会在两页之间判成稳了，点下去正赶上一页
    在途：记到的落地是自动补页的，离窗口最近却不在手里的那一枚会选成最后一轮；那一枚的头到了手里才算落定（贴着底时
    最后一轮的尾巴本来就在视口里）。两条上限各有对照。"""
    bp = _load("big_probe.py")
    slow = bp.probe(older_ms=300)
    assert slow.get("skip") is None and slow["ok"], slow["problems"]
    m, sh = slow["measured"], slow["shape"]
    fx = m["rail_far"]
    one = fx["near"]
    # 点的是倒数第二枚（最后一轮的头在手里，不用等历史）；点它那一刻它的头确实不在手里，跳完在
    assert fx["k"] == len(sh["turns"]) - 2 and one["f"] == sh["turns"][fx["k"]], (fx["k"], sh["turns"])
    assert one["before"] > one["f"] and one["after"] <= one["f"], one
    assert all(x["ok"] and x["off"] == 0 for x in (one, fx["mid"], fx["first"])), fx
    # 确实等过历史（一页 300 毫秒）；到了手里之后很快落定
    assert one["wait"] >= 300 and one["cal"] < 2000, one
    assert bp._verdict(sh, m, [], [])["problems"] == [], "对照：没改坏的这一份一条问题都没有"
    for words, key, val in (("等历史用了", "wait", 10 ** 7), ("校准用了", "cal", bp.MAX_JUMP_MS + 1)):
        bad = json.loads(json.dumps(m))
        bad["rail_far"]["near"][key] = val
        assert any(words in p for p in bp._verdict(sh, bad, [], [])["problems"]), (words, key)


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_pressing_a_row_keeps_it_where_it_was(tmp_path):
    """变异自检（沙箱副本）：用户点开一颗会改高度的按钮，它留在原处、这一次变化不拽回底部（flow/press.js）。副本是与
    真实页面一样的完整页面：带着这套时探针全绿。逐个拿掉——按下不记（等于没按过）：探针必须报出贴着底点开过程区的头
    「那颗按钮挪了」「还跟着底部」、不贴底点开「展开过程」「那颗按钮挪了」、点完马上往上翻的量被按回去、逐字趟里点开的
    思考行往上跑了；拿掉「跟着还是撒手」那一句：必须报出「还跟着底部」；贴底的门限放宽到 120 像素：同样必须报出。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    src = os.path.join(str(tmp_path), "web", "js", "harness", "flow", "press.js")
    with open(src, encoding="utf-8", newline="") as fh:
        text = fh.read()
    keep = "      if (el) p = Object.assign(startPress(topOf(el), scrollEl.scrollTop, performance.now()), { el });"
    follow = ("      setFollow(followAfterPress(scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight, atBottomPx));\n"
              "      if (d.drop) p = null;")
    stuck = "贴着底点开过程区的头点开之后还跟着底部"
    cases = (
        (keep, keep.replace("if (el) p =", "if (false) p ="),
         ("贴着底点开过程区的头点开之后那颗按钮挪了", stuck, "不贴底点开「展开过程」点开之后那颗按钮挪了",
          "点完马上往上翻：位置只变了", "点开思考行之后那一行挪了")),
        (follow, "      if (d.drop) p = null;", (stuck,)),
        ("  return gap <= atBottomPx;", "  return gap <= 120;", (stuck,)),
    )
    for i, (old, new, words) in enumerate(cases):
        assert text.count(old) == 1, "对照失效了：这一处不在了——" + old[:60]
        with open(src, "w", encoding="utf-8", newline="") as fh:
            fh.write(text.replace(old, new))
        bad = bp.probe(root=str(tmp_path))
        missing = [w for w in words if not any(w in p for p in bad["problems"])]
        assert bad["ok"] is False and not missing, (i, missing, bad["problems"])


@pytest.mark.skipif(_chrome() is None, reason="未找到 Chrome/Edge，起不了 headless")
def test_history_fold_looks_like_zcode_and_takes_no_room_when_shut(tmp_path):
    """变异自检（沙箱副本）：回合整体的「已工作」照 ZCode 的样子（用户令「zcode的已工作，前面没有笔状svg图标」
    「是和最后结论是同缩进的(同级别)，没有前面的指引线」「ZCode 的头下面有分隔线…保持一致，都保持一致」）——头里只有
    一枚折叠箭头、头底下有分隔线；展开之后不缩进、不带导线；被续话隔开的后面几段没有头，收着的时候不占行距。副本是与
    真实页面一样的完整页面：带着这套时探针全绿。逐个改坏——头里加回一枚图标、拿掉头底下的分隔线、展开体加上缩进和导线、
    拿掉「没有头的段收起时不占行距」：探针必须各报出那一句。"""
    _full_web_copy(tmp_path)
    bp = _load("big_probe.py")
    good = bp.probe(root=str(tmp_path))
    assert good["ok"], good["problems"]
    fold, press = good["measured"]["live"]["fold"], good["measured"]["press"]
    assert fold["done"]["face"] == {"svgs": 1, "rule": 1, "line": 0, "indent": 0}, fold
    assert fold["open"]["face"]["line"] == 0 and abs(fold["open"]["face"]["indent"]) <= 1, fold
    assert press["blank"] == 0, press["blank"]
    paths = {"js": os.path.join(str(tmp_path), "web", "js", "harness", "flow", "turn.js"),
             "css": os.path.join(str(tmp_path), "web", "style", "flow.css")}
    texts = {}
    for kind, p in paths.items():
        with open(p, encoding="utf-8", newline="") as fh:
            texts[kind] = fh.read()
    word = '/* @__PURE__ */ jsx("span", { className: "fl-segword", children: "已工作" }),'
    body = "html:root .fl-histbody > .fl-histin {\n  min-height: 0;\n  overflow: hidden;\n  margin-top: 20px;\n}"
    cases = (
        ("js", word, '/* @__PURE__ */ jsx("i", { dangerouslySetInnerHTML: { __html: "<svg></svg>" } }),\n          ' + word,
         ("「已工作」的头里有 2 枚图形",)),
        ("css", "  padding-bottom: 8px;\n  border-bottom: 1px solid var(--fl-border);\n}", "  padding-bottom: 8px;\n}",
         ("「已工作」的头底下分隔线是 0 像素",)),
        ("css", body, body[:-1] + "  margin-left: 8px;\n  padding-left: 16px;\n  border-left: 1px solid var(--fl-border);\n}",
         ("展开体左侧的导线是 1 像素", "里面第一个条目与结论的左边差")),
        ("css", "html:root .fl-turn > .fl-hist.closed:not(:has(> .fl-seghead)) { margin-top: 0; }\n", "",
         ("没有头、收着的那段「已工作」还占着",)),
    )
    for i, (kind, old, new, words) in enumerate(cases):
        assert texts[kind].count(old) == 1, "对照失效了：这一处不在了——" + old[:60]
        with open(paths[kind], "w", encoding="utf-8", newline="") as fh:
            fh.write(texts[kind].replace(old, new))
        bad = bp.probe(root=str(tmp_path))
        missing = [w for w in words if not any(w in p for p in bad["problems"])]
        with open(paths[kind], "w", encoding="utf-8", newline="") as fh:
            fh.write(texts[kind])
        assert bad["ok"] is False and not missing, (i, missing, bad["problems"])
