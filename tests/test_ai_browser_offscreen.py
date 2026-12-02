# -*- coding: utf-8 -*-
"""AI 浏览器离屏检测的用例（2026-11-27 用户令，2026-11-30 第二轮重写）。

用户原话：「绝对禁止，AI 浏览器作用不就是你操作同时，让用户能直观感受到嘛，
务必在源码内禁止掉，必须让用户看得到」。

**本文件的测法**：用 `node` + `vm` 把源码里的 `_DOM_STATE_INIT_JS` /
`_DOM_SNAPSHOT_JS` / `_DOM_OFFSCREEN_JS` **原样执行**，喂真实形状的元素，
断言判定结果。脚本从 `src/harness/ai_browser.py` 里取，不做改写——测的就是线上跑的
那一份。上一版测试只做子串断言，a710 的净回退因此没被发现。

判据分两档（2026-11-30 第二轮）：
  · 硬拦：挪出视口 / 被压扁。页面自身渲染的控件不会有这两种状态。
  · 警告：display:none / visibility:hidden / opacity:0。模板里大量存在，
    硬拦会误伤界面重建。
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("FC_TEST_CHILD", "1")

import src.harness.ai_browser as ab      # noqa: E402


_HARNESS = r'''"use strict";
const vm = require('vm');
const INIT=__INIT__, SNAP=__SNAP__, CHECK=__CHECK__;
let els = [], disp = new Map();
// 假 MutationObserver：只实现本方案用到的三件（observe / takeRecords /
// disconnect）。pendingMuts 由场景注入——CHECK 里若不同步 takeRecords，
// 这批记录就永远不被消费，hidOld 为空，老元素告警消失（变异能被抓住）。
let pendingMuts = [];
class FakeMO {
  constructor(cb) { this.cb = cb; FakeMO.last = this; }
  observe() {}
  disconnect() {}
  takeRecords() { const r = pendingMuts; pendingMuts = []; return r; }
}
globalThis.MutationObserver = FakeMO;

function mkEl(o) {
  o = o || {};
  const e = {
    tagName: o.tag || 'DIV', className: o.cls || '',
    childElementCount: o.kids || 0, isConnected: true,
    _hid: !!o.hidden, _style: o.inline || '', _attrs: o.attrs || {},
    offsetWidth: o.ow || 0, offsetHeight: o.oh || 0, _gone: false,
    getAttribute(n) { if (n === 'style') return this._style;
      if (n === 'hidden' && this._hid) return ''; return null; },
    hasAttribute(n) { if (n === 'hidden') return this._hid;
      return Object.prototype.hasOwnProperty.call(this._attrs, n); },
    getBoundingClientRect() { const r = o.rect || [0,0,0,0];
      return { left:r[0], top:r[1], width:r[2], height:r[3],
               right:r[0]+r[2], bottom:r[1]+r[3] }; }
  };
  e.parentNode = { removeChild() { e.isConnected = false; e._gone = true; } };
  // 默认父元素是 ROOT（真机上元素都挂在 documentElement 下）。场景里的
  // `anc` 会覆盖它，用来模拟 overflow 裁剪祖先。
  e.parentElement = ROOT;
  return e;
}
// 两个独立上下文模拟「主世界 / 隔离世界」，共享同一个 document
// 根元素：真机上 html/body 普遍 overflow:hidden（实测工具界面就是），
// clipped() 必须跳过它们——这里同样给一个「看上去会裁剪」的根
const ROOT = { tagName:'HTML', parentElement:null };
ROOT.getBoundingClientRect = () => ({ left:0, top:0, right:1200, bottom:800,
  width:1200, height:800 });
function bootWorld(sx, sy) {
  const doc = { querySelectorAll() { return els; }, body: ROOT,
    documentElement: ROOT };
  const gc = (e) => (e === ROOT ? { display:'block', visibility:'visible',
      opacity:'1', position:'static', overflowX:'hidden', overflowY:'hidden' }
    : disp.get(e)) ||
    { display:'block', visibility:'visible', opacity:'1', position:'static',
      overflowX:'visible', overflowY:'visible' };
  sx = sx || 0; sy = sy || 0;
  const main = { innerWidth:1200, innerHeight:800, console, document:doc,
    getComputedStyle:gc, pageXOffset:sx, pageYOffset:sy,
    MutationObserver: FakeMO };
  main.window = main; main.self = main;
  vm.createContext(main);
  const iso = { innerWidth:1200, innerHeight:800, console, document:doc,
    getComputedStyle:gc, pageXOffset:sx, pageYOffset:sy,
    MutationObserver: FakeMO };
  iso.self = iso;
  vm.createContext(iso);
  return { main, iso, initRet: vm.runInContext(INIT, iso) };
}

// 元素 + 它可能的祖先（模拟被 overflow 容器裁剪）
function attachAnc(e, s) {
  els.push(e);
  if (s.cs) disp.set(e, s.cs);
  if (s.anc) {
    const a = mkEl(s.anc);
    disp.set(a, Object.assign({ display:'block', visibility:'visible',
      opacity:'1', position:'static' }, s.anc.cs || {}));
    e.parentElement = a;
  }
  return e;
}
function run(spec) {
  els = []; disp = new Map();
  const w = bootWorld(spec.sx, spec.sy);
  for (const s of (spec.pre || [])) { attachAnc(mkEl(s), s); }
  // 老元素：SNAP 之前就存在（不在 before 差集里），SNAP 之后才「被改隐藏」
  const oldEls = [];
  if (spec.muts) for (const m of spec.muts) oldEls.push(attachAnc(mkEl(m), m));
  const snapRet = vm.runInContext(SNAP, w.iso);
  if (spec.muts) {
    pendingMuts = [];
    for (const e of oldEls) {
      // oldValue = 改动前的内联 style（可见）。判「之前可见」靠它，不靠
      // 回调时已经变成 0 的 offsetWidth（真机实测的坑）
      pendingMuts.push({ type:'attributes', attributeName:'style',
                         target: e, oldValue: 'display:block' });
    }
  }
  for (const s of (spec.add || [])) { attachAnc(mkEl(s), s); }
  let j;
  try { j = JSON.parse(vm.runInContext(CHECK, w.iso)); }
  catch (e) { j = { err: 'PARSE-FAIL ' + String(e) }; }
  return { hard: (j.bad||[]).map(b => b.why), soft: (j.warn||[]).map(b => b.why),
           err: j.err || '', deleted: els.filter(e => e._gone).length,
           initRet: w.initRet, snapRet: snapRet };
}

function twoStep(spec) {
  els = []; disp = new Map();
  const w = bootWorld();
  vm.runInContext(SNAP, w.iso);
  const e = mkEl(spec); if (spec.cs) disp.set(e, spec.cs); els.push(e);
  const r1 = JSON.parse(vm.runInContext(CHECK, w.iso));
  vm.runInContext(SNAP, w.iso);              // 第 2 轮：它已是「老元素」
  const r2 = JSON.parse(vm.runInContext(CHECK, w.iso));
  return { r1: (r1.bad||[]).length, r2: (r2.bad||[]).length,
           why2: ((r2.bad||[])[0]||{}).why || '', gone: e._gone };
}

const cases = __CASES__;
const res = cases.map(run);
res.push(twoStep(__TWOSTEP__));
process.stdout.write(JSON.stringify(res));
'''

_CS = {
    "fixed": dict(position="fixed", display="block", visibility="visible", opacity="1"),
    "hidden": dict(position="static", display="none", visibility="visible", opacity="1"),
    "none": dict(position="static", display="none", visibility="visible", opacity="1"),
    "vis": dict(position="static", display="block", visibility="hidden", opacity="1"),
    "op0": dict(position="static", display="block", visibility="visible", opacity="0"),
    "plain": dict(position="static", display="block", visibility="visible", opacity="1"),
    "rel": dict(position="relative", display="block", visibility="visible", opacity="1"),
}


def _node_run(specs, twostep):
    node = shutil.which("node")
    if not node:
        pytest.skip("没有 node：检测脚本的执行验证跳过")
    js = (_HARNESS
          .replace("__INIT__", json.dumps(ab._DOM_STATE_INIT_JS))
          .replace("__SNAP__", json.dumps(ab._DOM_SNAPSHOT_JS))
          .replace("__CHECK__", json.dumps(ab._DOM_OFFSCREEN_JS))
          .replace("__CASES__", json.dumps(specs, ensure_ascii=False))
          .replace("__TWOSTEP__", json.dumps(twostep, ensure_ascii=False)))
    r = subprocess.run([node, "-"], capture_output=True, text=True,
                       encoding="utf-8", input=js, timeout=60)
    assert r.returncode == 0, r.stderr[:2000]
    return json.loads(r.stdout)


# (名字, 期望: 'hard'|'soft'|None, 元素规格)
#
# 判据用**文档坐标**（2026-11-30 第四轮）：`fixed` 走视口四向；其它定位换算成
# 文档坐标后只看左/上越界（右侧/下方越界是长内容的正常延伸）；被祖先 overflow
# 裁掉的算正常视觉裁剪，放行。规格里的 `sx`/`sy` 是页面的滚动位置，`anc` 是
# 模拟的裁剪祖先。
CASES = [
    # ---- 硬拦：fixed 钉在视口外（事故原型）----
    ("事故原型 fixed left:-9999", "hard",
     dict(cs=_CS["fixed"], ow=650, oh=800, rect=[-9999, 0, 650, 800])),
    ("fixed top:9999（下出屏）", "hard",
     dict(cs=_CS["fixed"], ow=300, oh=200, rect=[10, 9999, 300, 200])),
    ("fixed left:9999（右出屏）", "hard",
     dict(cs=_CS["fixed"], ow=300, oh=200, rect=[9999, 10, 300, 200])),
    # ---- 硬拦：流内挪到文档左/上边界外（用户滚不到，真藏）----
    ("流内 translateX(-9999)，未滚动", "hard",
     dict(cs=_CS["plain"], ow=300, oh=200, rect=[-9999, 10, 300, 200])),
    ("流内挪到文档左边界外", "hard",
     dict(cs=_CS["plain"], ow=300, oh=200, rect=[-20000, 10, 300, 200])),
    ("流内挪到文档上方外", "hard",
     dict(cs=_CS["plain"], ow=300, oh=200, rect=[10, -20000, 300, 200])),
    ("absolute 挪到文档左上角外", "hard",
     dict(cs=dict(position="absolute", display="block", visibility="visible",
                  opacity="1"), ow=300, oh=200, rect=[-5000, -5000, 300, 200])),
    ("relative left:-9999px", "hard",
     dict(cs=dict(position="relative", display="block", visibility="visible",
                  opacity="1", left="-9999px"),
          ow=300, oh=200, rect=[-9999, 10, 300, 200])),
    # ---- 硬拦：被压扁 / 零尺寸脱流壳 ----
    ("scale(0) 被压扁", "hard",
     dict(cs=_CS["plain"], ow=300, oh=200, rect=[10, 10, 0, 0])),
    ("fixed 零尺寸容器装内容", "hard",
     dict(cs=_CS["fixed"], ow=0, oh=0, kids=2, rect=[10, 10, 0, 0])),
    # ---- 放行：可滚动区域里的正常内容（视口外只是滚动位置）----
    ("长列表末尾追加（视口下方）", None,
     dict(cs=_CS["plain"], ow=600, oh=40, rect=[20, 900, 600, 40])),
    ("往上翻过之后的内容（视口上方）", None,
     dict(cs=_CS["plain"], ow=600, oh=40, rect=[20, -120, 600, 40])),
    ("横向表格新增一列（视口右侧）", None,
     dict(cs=_CS["plain"], ow=200, oh=30, rect=[1400, 300, 200, 30])),
    # ---- 放行：absolute 随文档滚动，长下拉底部选项 / 虚拟列表项 ----
    ("长下拉底部选项（absolute，视口下方）", None,
     dict(cs=dict(position="absolute", display="block", visibility="visible",
                  opacity="1"), ow=300, oh=30, rect=[10, 900, 300, 30])),
    ("虚拟列表绝对定位项（视口下方）", None,
     dict(cs=dict(position="absolute", display="block", visibility="visible",
                  opacity="1"), ow=300, oh=60, rect=[10, 2000, 300, 60])),
    # ---- 放行：轮播非当前页（被 overflow:hidden 容器裁掉）----
    ("轮播非当前页（被容器裁剪）", None,
     dict(cs=dict(position="absolute", display="block", visibility="visible",
                  opacity="1"), ow=300, oh=200, rect=[-400, 100, 300, 200],
          anc=dict(cs={"overflowX": "hidden"}, ow=300, oh=200, rect=[0, 100, 300, 200]))),
    # ---- 只警告 ----
    ("el.hidden=true", "soft",
     dict(hidden=True, cs=_CS["hidden"], ow=300, oh=200, rect=[10, 10, 300, 200])),
    ("内联 display:none", "soft",
     dict(inline="display:none", cs=_CS["none"], ow=0, oh=0, rect=[0, 0, 0, 0])),
    ("visibility:hidden", "soft",
     dict(cs=_CS["vis"], ow=300, oh=200, rect=[10, 10, 300, 200])),
    ("opacity:0", "soft",
     dict(cs=_CS["op0"], ow=300, oh=200, rect=[10, 10, 300, 200])),
    # ---- AI 用 createElement 造且不可见：警告升级为硬拦 ----
    ("AI 造的 display:none 元素", "hard",
     dict(cs=_CS["none"], ow=0, oh=0, rect=[0, 0, 0, 0],
          attrs={"data-fc-ai-made": ""})),
    # ---- 硬拦：AI 造的隐藏容器塞进 overflow:hidden 面板（豁免不给带标记的元素）----
    ("AI 造的隐藏容器放进裁剪面板", "hard",
     dict(cs=dict(position="absolute", display="none", visibility="visible",
                  opacity="1"), ow=0, oh=0, rect=[-400, 100, 300, 200],
          attrs={"data-fc-ai-made": ""},
          anc=dict(cs={"overflowX": "hidden"}, ow=300, oh=200, rect=[0, 100, 300, 200]))),
    # ---- 警告：老元素「可见 → 不可见」（MutationObserver，同步 takeRecords）----
    ("老元素被改成 display:none", "soft", dict(
        muts=[dict(cs=_CS["none"], ow=300, oh=200, rect=[10, 10, 300, 200])])),
    # ---- 放行：正常可见 ----
    ("正常可见按钮", None,
     dict(cs=_CS["plain"], ow=80, oh=30, rect=[100, 100, 80, 30])),
    ("页面折叠容器（高 0）", None,
     dict(cs=_CS["plain"], ow=782, oh=0, rect=[348, 566, 782, 0])),
]

# 场景需要滚动位置时（页面已滚到很远处）单独设
# 页面已向下滚过一段：视口坐标是负的，但文档坐标仍在文档内 → 放行
_SCROLLED = {"往上翻过之后的内容（视口上方）": (0, 500)}


def _case_specs():
    """把 CASES 转成 harness 的 spec（含每场景的滚动位置 / 老元素注入）。"""
    specs = []
    for name, _, kw in CASES:
        sx, sy = _SCROLLED.get(name, (0, 0))
        if "muts" in kw:                      # 老元素「可见→不可见」场景
            specs.append({"sx": sx, "sy": sy, "muts": kw["muts"]})
        else:
            specs.append({"sx": sx, "sy": sy, "add": [kw]})
    return specs


def test_offscreen_verdicts():
    """逐场景核对判定，并断言**任何情况都不删元素**。"""
    specs = _case_specs()
    out = _node_run(specs, dict(cs=_CS["fixed"], ow=650, oh=800, rect=[-9999, 0, 650, 800]))
    bad = []
    for (name, want, _), got in zip(CASES, out[:len(CASES)]):
        if got["initRet"] != "1" or got["snapRet"] != "1":
            bad.append("%s: 基线失败 init=%s snap=%s" % (name, got["initRet"], got["snapRet"]))
            continue
        if want == "hard" and not got["hard"]:
            bad.append("%s: 应硬拦，实际硬拦=0（软=%s）" % (name, got["soft"]))
        elif want == "soft" and (got["hard"] or not got["soft"]):
            bad.append("%s: 应只警告，实际硬拦=%s 软=%s" % (name, got["hard"], got["soft"]))
        elif want is None and (got["hard"] or got["soft"]):
            bad.append("%s: 应放行，实际硬拦=%s 软=%s" % (name, got["hard"], got["soft"]))
        if got["deleted"]:
            bad.append("%s: 删除了 %d 个元素（绝不允许改页面）" % (name, got["deleted"]))
    assert not bad, "判定不符：\n  " + "\n  ".join(bad)


def test_two_step_not_bypassable():
    """两步法：第 1 轮被拦的元素，第 2 轮变「老元素」后仍要被拦（靠 stuck 清单）。

    本轮起不删元素，历史违规清单是防两步法的唯一手段。
    """
    out = _node_run([], dict(cs=_CS["fixed"], ow=650, oh=800, rect=[-9999, 0, 650, 800]))
    ts = out[-1]
    assert ts["r1"] >= 1, "第 1 轮没拦住"
    assert ts["r2"] >= 1, "第 2 轮放行了（两步法可过）"
    assert "上轮残留" in ts["why2"], "没标出这是上轮残留：%s" % ts["why2"]
    assert not ts["gone"], "元素被删了（绝不允许）"


def test_false_positive_does_not_lock_the_page():
    """一次误报不能钉死后续所有 eval（2026-11-30 第三轮评审的核心问题）。

    上一版历史清单只判「仍看不见」，流内的正常元素一旦被误报，就永远留在
    清单里，之后每次 eval（哪怕只是 `1+1`）都报「上轮残留」——而 AI 无法移除
    页面自己的内容，只能重新导航。现在清单只记「只可能是 AI 造的状态」，
    且元素恢复正常就会被清出去。
    """
    node = shutil.which("node")
    if not node:
        pytest.skip("没有 node")
    js = (_HARNESS
          .replace("__INIT__", json.dumps(ab._DOM_STATE_INIT_JS))
          .replace("__SNAP__", json.dumps(ab._DOM_SNAPSHOT_JS))
          .replace("__CHECK__", json.dumps(ab._DOM_OFFSCREEN_JS))
          .replace("__CASES__", "[]")
          .replace("__TWOSTEP__", json.dumps(
              dict(cs={"position": "fixed", "display": "block",
                       "visibility": "visible", "opacity": "1"},
                   ow=650, oh=800, rect=[-9999, 0, 650, 800]))))
    js = js.replace("function twoStep(spec) {", _RECOVERY_JS + "function twoStep(spec) {")
    # 注意：`__TWOSTEP__` 在上面已经替换成实际 JSON，这里要按替换后的形态
    # 找锚点，否则 replace 匹配不到（之前踩过：out 只有 1 项、断言 IndexError）。
    assert "res.push(twoStep(" in js
    spec_json = json.dumps(
        dict(cs={"position": "fixed", "display": "block",
                 "visibility": "visible", "opacity": "1"},
             ow=650, oh=800, rect=[-9999, 0, 650, 800]))
    js = js.replace("res.push(twoStep(",
                    "res.push(recovery(" + spec_json + "));\nres.push(twoStep(")
    r = subprocess.run([node, "-"], capture_output=True, text=True,
                       encoding="utf-8", input=js, timeout=60)
    assert r.returncode == 0, r.stderr[:1500]
    out = json.loads(r.stdout)
    rc = out[-2]      # recovery 在前，twoStep 在后
    assert rc["r1"] >= 1, "第 1 轮没拦住"
    assert rc["r2"] == 0, "元素挪回可见位置后仍报（历史清单没清理）"
    assert rc["r3"] == 0, "恢复正常后的下一轮仍在报（页面被钉死了）"


def test_scrollable_list_append_is_not_blocked():
    """可滚动列表末尾追加一条不能被拦——那是最普通的新建元素。"""
    out = _node_run([{"add": [dict(cs=_CS["plain"], ow=600, oh=40,
                                   rect=[20, 900, 600, 40])]}],
                    dict(cs=_CS["fixed"], ow=650, oh=800, rect=[-9999, 0, 650, 800]))
    got = out[0]
    assert not got["hard"], "长列表追加被当成藏起来了：%s" % got["hard"]


def test_state_lives_in_isolated_world():
    """状态容器必须挂在 `self` 上并加固，且检测脚本从 `self.__AIBR` 读。

    这是「表达式改写基线」这条绕过的正面要求：状态不在 `window` 上，
    检测脚本也不读 `window`。
    """
    for js in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS, ab._DOM_OFFSCREEN_JS):
        assert "self.__AIBR" in js, "状态没挂在 self 上（隔离世界）"
        assert "window.__AIBR" not in js, "仍在读写主世界 window.__AIBR"
    assert "writable: false" in ab._DOM_STATE_INIT_JS
    assert "configurable: false" in ab._DOM_STATE_INIT_JS


def test_eval_uses_isolated_context(monkeypatch):
    """基线/比对必须带 contextId 执行，而用户表达式在主世界。"""
    seen = []

    def fake_eval(cs, js, max_len=4000, context_id=None):
        if js in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS):
            seen.append(("iso", context_id)); return "1"
        if js is ab._DOM_OFFSCREEN_JS:
            seen.append(("iso", context_id)); return json.dumps({"bad": [], "warn": []})
        seen.append(("main", context_id)); return "ok"

    monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
    monkeypatch.setattr(ab, "_ui", lambda *a, **k: None)
    monkeypatch.setattr(ab, "_iso_world_id", lambda cs: 42)
    getattr(ab._eval_api, "__wrapped__", ab._eval_api)(None, {"expression": "1+1"})
    kinds = [k for k, _ in seen]
    assert kinds == ["iso", "iso", "main", "iso"], kinds
    assert all(c == 42 for k, c in seen if k == "iso"), "检测没带隔离上下文"
    assert seen[2] == ("main", None), "用户表达式不该在隔离世界里跑"


def test_expression_error_still_checks(monkeypatch):
    """表达式自己抛异常时，检测仍要执行（「先造元素再 throw」不能绕过）。"""
    seen = []

    def fake_eval(cs, js, max_len=4000, context_id=None):
        if js in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS):
            return "1"
        if js is ab._DOM_OFFSCREEN_JS:
            seen.append("check")
            return json.dumps({"bad": [], "warn": []})
        raise RuntimeError("用户表达式炸了")

    monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
    monkeypatch.setattr(ab, "_ui", lambda *a, **k: None)
    monkeypatch.setattr(ab, "_iso_world_id", lambda cs: 1)
    with pytest.raises(RuntimeError):
        getattr(ab._eval_api, "__wrapped__", ab._eval_api)(None, {"expression": "boom"})
    assert seen == ["check"], "表达式抛异常时跳过了检测"


def test_hard_hit_raises_but_soft_only_notes(monkeypatch):
    """硬拦→报错；软警告→结果带 note 但不失败。"""
    def run_with(payload):
        def fake_eval(cs, js, max_len=4000, context_id=None):
            if js in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS):
                return "1"
            if js is ab._DOM_OFFSCREEN_JS:
                return json.dumps(payload)
            return "ok"
        monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
        return getattr(ab._eval_api, "__wrapped__", ab._eval_api)(
            None, {"expression": "1+1"})

    monkeypatch.setattr(ab, "_ui", lambda *a, **k: None)
    monkeypatch.setattr(ab, "_iso_world_id", lambda cs: 1)
    with pytest.raises(ab.AiBrowserError) as ei:
        run_with({"bad": [{"tag": "DIV", "why": "移到视口左侧外"}]})
    assert "看不见的地方" in str(ei.value)

    r = run_with({"bad": [], "warn": [{"tag": "DIV", "why": "display:none"}]})
    assert r["text"] == "ok" and "display:none" in r.get("note", "")


def test_detect_failure_does_not_block(monkeypatch):
    """检测脚本失败不能让 eval 永远不可用（检测失败 ≠ 确认违规）。"""
    def fake_eval(cs, js, max_len=4000, context_id=None):
        if js in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS):
            return "1"
        if js is ab._DOM_OFFSCREEN_JS:
            return json.dumps({"err": "隔离世界被重置"})
        return "ok"
    monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
    monkeypatch.setattr(ab, "_ui", lambda *a, **k: None)
    monkeypatch.setattr(ab, "_iso_world_id", lambda cs: 1)
    r = getattr(ab._eval_api, "__wrapped__", ab._eval_api)(None, {"expression": "1+1"})
    assert r["text"] == "ok"
    assert "离屏检测未完成" in r.get("note", "")


def test_no_purge_script_remains():
    """清理脚本必须删掉——它会误删界面控件（2026-11-30 第二轮定论）。"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "src", "harness", "ai_browser.py"), encoding="utf-8").read()
    assert "_DOM_PURGE_JS" not in src, "清理脚本还在（会删用户界面元素）"
    assert "removeChild" not in src, "代码里仍有删除 DOM 的操作"


def test_iso_world_uses_createIsolatedWorld():
    """检测上下文必须建在隔离世界（Page.createIsolatedWorld）。"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "src", "harness", "ai_browser.py"), encoding="utf-8").read()
    assert "Page.createIsolatedWorld" in src
    assert "_iso_world_id" in src


def test_no_regex_blacklist_remains():
    """旧的「拦写法」正则不能回来（评审 P1-4 已证明两头都不可靠）。"""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "src", "harness", "ai_browser.py"), encoding="utf-8").read()
    assert "_OFFSCREEN_PAT" not in src
    assert "_reject_offscreen" not in src




# ---------------------------------------------------------------- 变异测试
#
# 对面上一轮声称「7 个变异测试全部变红」，但仓库里没有这个测试——用例
# 全绿不代表判据被钉住。这里把变异测试**真的写进来**（2026-11-30 第三轮）：
# 对检测脚本做定点破坏，断言用例会红。任何一条变异全绿 = 那个判据没被测到。


_RECOVERY_JS = r"""function recovery(spec) {
  // 第 1 轮：元素在视口外（报）→ 元素挪回可见位置（必须不再报）→
  // 再跑一轮什么都不新建（模拟事后随手一句 1+1），也不能报。
  els = []; disp = new Map();
  const w = bootWorld();
  vm.runInContext(SNAP, w.iso);
  const sp = JSON.parse(JSON.stringify(spec));
  const e = mkEl(sp);
  if (sp.cs) disp.set(e, sp.cs);
  els.push(e);
  const r1 = JSON.parse(vm.runInContext(CHECK, w.iso));
  // 改 rect（mkEl 按 o.rect 现取）
  e.getBoundingClientRect = function () {
    return { left: 10, top: 10, width: 300, height: 200,
             right: 310, bottom: 210 };
  };
  const r2 = JSON.parse(vm.runInContext(CHECK, w.iso));
  vm.runInContext(SNAP, w.iso);
  const r3 = JSON.parse(vm.runInContext(CHECK, w.iso));
  return {r1:(r1.bad||[]).length, r2:(r2.bad||[]).length, r3:(r3.bad||[]).length};
}
"""

_MUTATIONS = [
    ("删掉「fixed 视口越界」判据",
     lambda s: s.replace("if (r.right <= 0)   return ['bad', 'fixed 钉在视口左侧外'];", "")),
    ("删掉「被压扁」判据",
     lambda s: s.replace("return ['bad', '被压扁成零尺寸'];", "return ['', ''];")),
    ("删掉「文档坐标越界」判据",
     lambda s: s.replace(
         "if (dx + r.width <= -1 || dy + r.height <= -1) {", "if (false) {")),
    ("删掉「被祖先裁剪就放行」的豁免",
     lambda s: s.replace("if (!clipped(e, r))", "if (true)")),
    ("display:none 不再产生警告",
     lambda s: s.replace("if (cs.display === 'none') return ['warn', 'display:none'];", "")),
    ("AI 造的隐藏元素不再升级为硬拦",
     lambda s: s.replace(
         "if (v[0] === 'warn' && aiMade(e))", "if (false)")),
    ("历史清单清不掉已恢复的元素",
     lambda s: s.replace(
         "      if (w2[0] === 'bad') {\n        bad.push(mk(se, w2[1] + '（上轮残留）'));\n        keep.push(se);\n      }",
         "      bad.push(mk(se, '（上轮残留）')); keep.push(se);")),
    ("零尺寸脱流壳不再硬拦",
     lambda s: s.replace(
         "return ['bad', '零尺寸脱流容器里装着内容'];", "return ['', ''];")),
    # 这两条是双防线、互相兜底：单独拆任何一条都还有另一条拦着（等价变异），
    # 必须同时拆才出现「AI 造的隐藏容器被放行」——照实写成一条组合变异，
    # 不写成两条假的单点变异。
    ("两条 AI 归因防线同时失效（裁剪豁免 + 警告升级）",
     lambda s: s.replace("if (aiMade(e)) return false;", "").replace(
         "if (v[0] === 'warn' && aiMade(e))", "if (false)")),
    ("裁剪豁免把 html/body 也算进去（真机溢出被误放行）",
     lambda s: s.replace(
         "if (p !== document.body && p !== document.documentElement) {", "if (true) {")),
    ("删掉同步 takeRecords（真机看不见老元素变化）",
     lambda s: s.replace("var recs = S.mo.takeRecords();", "")),
    ("老元素变不可见不再警告",
     lambda s: s.replace(
         "if (he && he.isConnected) warn.push(mk(he, '原本可见的元素被改成了不可见'));",
         "")),
]


def _mutated_run(mut_js):
    node = shutil.which("node")
    if not node:
        pytest.skip("没有 node")
    js = (_HARNESS
          .replace("__INIT__", json.dumps(ab._DOM_STATE_INIT_JS))
          .replace("__SNAP__", json.dumps(ab._DOM_SNAPSHOT_JS))
          .replace("__CHECK__", json.dumps(mut_js))
          .replace("__CASES__", json.dumps(_case_specs(), ensure_ascii=False))
          .replace("__TWOSTEP__", json.dumps(
              dict(cs={"position": "fixed", "display": "block",
                       "visibility": "visible", "opacity": "1"},
                   ow=650, oh=800, rect=[-9999, 0, 650, 800]))))
    # 变异版也要跑「恢复」场景：历史清单不清就会在那里暴露
    js = js.replace("function twoStep(spec) {", _RECOVERY_JS + "function twoStep(spec) {")
    spec_json = json.dumps(dict(cs={"position": "fixed", "display": "block",
                                    "visibility": "visible", "opacity": "1"},
                                ow=650, oh=800, rect=[-9999, 0, 650, 800]))
    return js.replace("res.push(twoStep(",
                      "res.push(recovery(" + spec_json + "));\nres.push(twoStep(")


@pytest.mark.parametrize("name,mutate", _MUTATIONS, ids=[n for n, _ in _MUTATIONS])
def test_mutations_are_caught(name, mutate):
    """每条变异都至少让一个场景判定不符（或两步法失效）。"""
    mut = mutate(ab._DOM_OFFSCREEN_JS)
    assert mut != ab._DOM_OFFSCREEN_JS, (
        "变异没应用上——源码形态已变，锚点失效，这条变异在空测：" + name)
    r = subprocess.run([shutil.which("node"), "-"], capture_output=True,
                       text=True, encoding="utf-8", input=_mutated_run(mut), timeout=60)
    assert r.returncode == 0, r.stderr[:1500]
    out = json.loads(r.stdout)
    caught = False
    for (_, want, _), got in zip(CASES, out[:len(CASES)]):
        if want == "hard" and not got["hard"]:
            caught = True
        elif want == "soft" and (got["hard"] or not got["soft"]):
            caught = True
        elif want is None and (got["hard"] or got["soft"]):
            caught = True
    rc = out[-2]      # recovery 在前，twoStep 在后
    if rc["r2"] > 0 or rc["r3"] > 0:
        caught = True     # 恢复场景暴露了历史清单没清
    ts = out[-1]
    if ts["r2"] < 1:
        caught = True
    assert caught, "变异「%s」没有被任何用例发现（判据没被钉住）" % name


# ------------------------------------------------------------ 方案 B：归因
#
# 2026-11-30 第四轮评审，用户选定方案 B：createElement 归因硬拦 + 状态条 +
# 老元素变化警告。这几条逻辑没法在 Node 里用假 DOM 完整验证（真实
# createElement / MutationObserver），所以用桩 + 静态守卫。

def test_arm_wraps_and_marks_createElement():
    """`_arm` 必须包住 createElement 打标记，且 finally 还原。"""
    out = ab._arm("1+1")
    assert "data-fc-ai-made" in out
    assert "__D.createElement = __orig" in out     # finally 里还原
    assert "1+1" in out
    # 表达式里含 `%` 不会被当成格式化占位符（JSON 编码后替换，安全）
    assert "x % 2" in ab._arm("x % 2")
    # 多语句写法用间接 eval 包（`return (...)` 只认单表达式，2026-11-30 第五轮）
    assert "(0, eval)(" in ab._arm("var d = 1; d")
    # JSON 编码：表达式里的引号被转义成 \" ，不会提前结束字符串字面量
    assert r'\"' in ab._arm('"a" + "b"')


def test_arm_tags_elements_from_multi_statement(tmp_path):
    """多语句写法（var/const/let + 语句序列）里的元素也要打上标记。

    2026-11-30 第五轮评审：`return (...)` 只认单表达式，AI 最常见的多语句
    会语法错误、回退后不归因。改用间接 eval 后必须能在 Node 里跑通并带标记。
    """
    node = shutil.which("node")
    if not node:
        pytest.skip("没有 node")
    script = """
const vm = require('vm');
function mkEl(t){ const a={}; return { _a:a, style:{},
  setAttribute(n,v){a[n]=v;}, hasAttribute(n){ return n in a; } }; }
const doc = { createElement: function(t){ return mkEl(t); } };
const win = { document: doc }; vm.createContext(win);
const cases = %s;
process.stdout.write(JSON.stringify(cases.map(c => {
  try { const r = vm.runInContext(c, win);
    return !!(r && r.hasAttribute && r.hasAttribute('data-fc-ai-made'));
  } catch (e) { return 'ERR:' + String(e).slice(0, 60); }
})));
""" % json.dumps([
        ab._arm("document.createElement('div')"),
        ab._arm("var d = document.createElement('div'); d.style.display='none'; d"),
        ab._arm("const d = document.createElement('i'); d"),
        ab._arm("let d = document.createElement('b'); d"),
    ])
    r = subprocess.run([node, "-"], capture_output=True, text=True,
                       encoding="utf-8", input=script, timeout=60)
    assert r.returncode == 0, r.stderr[:1000]
    got = json.loads(r.stdout)
    assert got == [True, True, True, True], "多语句/单表达式都应带标记：%s" % got


def test_syntax_error_falls_back_but_runtime_error_does_not(monkeypatch):
    """包装破坏语法 → 回退裸跑；运行时异常 → 不重跑（否则副作用执行两次）。"""
    calls = []

    def fake_eval(cs, js, max_len=4000, context_id=None):
        calls.append(js)
        if js in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS):
            return "1"
        if js is ab._DOM_OFFSCREEN_JS:
            return json.dumps({"bad": [], "warn": []})
        if js == ab._arm("boom()"):
            raise RuntimeError("表达式异常: SyntaxError: Unexpected token 'await'")
        if js == "boom()":
            return "ok"
        raise RuntimeError("表达式异常: TypeError: x is not a function")

    monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
    monkeypatch.setattr(ab, "_ui", lambda *a, **k: None)
    monkeypatch.setattr(ab, "_iso_world_id", lambda cs: 1)
    ev = getattr(ab._eval_api, "__wrapped__", ab._eval_api)

    # 语法错误：包装版挂 → 裸版跑通
    assert ev(None, {"expression": "boom()"})["text"] == "ok"
    assert calls.count("boom()") == 1, "语法错误应回退裸跑一次"

    # 运行时异常：包装版报非 SyntaxError → 不重跑
    calls.clear()
    with pytest.raises(RuntimeError) as ei:
        ev(None, {"expression": "x.y()"})
    assert "TypeError" in str(ei.value)
    assert calls.count("x.y()") == 0, "运行时异常不能回退重跑（副作用会执行两次）"


def test_soft_warning_reaches_status_bar(monkeypatch):
    """警告要推给前端状态条（用户令：透明比拦截更贴近精神）。"""
    sent = []

    def fake_eval(cs, js, max_len=4000, context_id=None):
        if js in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS):
            return "1"
        if js is ab._DOM_OFFSCREEN_JS:
            return json.dumps({"bad": [], "warn": [
                {"tag": "DIV", "why": "display:none"}]})
        return "ok"

    monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
    monkeypatch.setattr(ab, "_iso_world_id", lambda cs: 1)
    monkeypatch.setattr(ab, "_ui", lambda action, **kw: sent.append((action, kw)))
    getattr(ab._eval_api, "__wrapped__", ab._eval_api)(None, {"expression": "1"})
    warns = [kw for a, kw in sent if kw.get("offscreen")]
    assert warns and "display:none" in warns[-1]["offscreen"], sent


def test_hard_hit_also_reaches_status_bar(monkeypatch):
    sent = []

    def fake_eval(cs, js, max_len=4000, context_id=None):
        if js in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS):
            return "1"
        if js is ab._DOM_OFFSCREEN_JS:
            return json.dumps({"bad": [{"tag": "DIV", "why": "被压扁成零尺寸"}]})
        return "ok"

    monkeypatch.setattr(ab._cdp, "eval_on", fake_eval)
    monkeypatch.setattr(ab, "_iso_world_id", lambda cs: 1)
    monkeypatch.setattr(ab, "_ui", lambda action, **kw: sent.append((action, kw)))
    with pytest.raises(ab.AiBrowserError):
        getattr(ab._eval_api, "__wrapped__", ab._eval_api)(None, {"expression": "1"})
    assert any(kw.get("offscreen") for _, kw in sent), "硬拦也要推状态条"


def test_init_installs_mutation_observer():
    """老元素「可见→不可见」靠 MutationObserver 记；比对时**同步 takeRecords**。

    真机实测：只挂观察器等微任务回调，回调赶不上 Runtime.evaluate 的返回值
    序列化，第二轮永远什么也看不到。必须同步 takeRecords()。
    """
    assert "MutationObserver" in ab._DOM_STATE_INIT_JS
    assert "hidOld" in ab._DOM_STATE_INIT_JS
    assert "hidOld" in ab._DOM_OFFSCREEN_JS
    assert "takeRecords" in ab._DOM_OFFSCREEN_JS, "没同步取待处理记录（真机看不见）"
    assert "S.mo = new MutationObserver" in ab._DOM_STATE_INIT_JS, "观察器句柄没存进状态"


def test_frontend_draws_warning_on_status_bar():
    """前端 ai-browser.js 要把 offscreen 警告画到状态条，且新操作清掉旧警告。"""
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "web", "js", "harness", "ai-browser.js")
    src = open(p, encoding="utf-8").read()
    assert "function _warn(" in src
    assert "d.offscreen" in src, "op() 没消费后端推的 offscreen"
    assert "classList.add('warn')" in src
    assert "classList.remove('warn')" in src, "新一步操作要清掉旧警告"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
