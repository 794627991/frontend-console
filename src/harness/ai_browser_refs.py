# -*- coding: utf-8 -*-
"""AI 浏览器的页面快照与可操作性引擎。

模型读页面靠这里的快照：一份带缩进的语义文本，能操作的节点各带一个引用号（e1、e2…）。动作按引用号
找到节点，**先等它真的能操作再发输入**——在文档里、看得见、没禁用、（要输入的）能输、滚进视野、位置
连着两轮没变、中心点上就是它（没被别的盖住）。每 50 毫秒查一轮，3 秒内成了立刻动手，到点还不行就报错，
报错里写清是哪一条不成立、下一步该做什么。

不这么做的后果是点偏：页面刚打开、还在动、上面还盖着浮层、按钮还没启用的时候按坐标点下去，点到的
不是它。靠固定睡一会儿去赌页面稳定，赌不准还得让模型反复重试。

快照在页面里跑脚本算：每个节点的角色、名字、状态都从 DOM 现算，不用 Chromium 的可访问性树——
那棵树要浏览器自己决定建不建，窗口不可见时常常只有一个根节点（实测）。引用表放在页面的**隔离世界**里：
页面自己的脚本看不到、改不了，也不往页面的元素上塞属性。节点按引用号对到元素本身，不按位置数——
「第几个」会漂，漂了就点错。页面把节点整个换掉时按角色加名字重新找一次（框架重渲染常这样）。

动作的落点除了引用号，还可以是定位目标（脚本工具的选择器，见 ai_browser_locators.Target）：同一套
可操作性检查，区别只在节点没了之后怎么找——按选择器重新查，不按角色加名字猜替身。"""
import json
import re
import threading
import time

from .devtools_cdp import CdpError

MAX_NODES = 400          # 一份快照最多列这么多条
ACT_TIMEOUT = 3.0        # 一个动作等「能操作」的预算（秒）：预算内的轮询就是全部重试
POLL = 0.05              # 每轮之间的间隔（秒）
_GONE_GRACE = 0.3        # 节点没了之后还找不回替身，再等这么久就报（秒）
ALIGN = ("center", "end", "start", "nearest")   # 滚动对齐：被吸顶的头挡住时换个滚动位置再试
_BLOCKED_ROUNDS = 3       # 同一种对齐连续被挡这么多轮，就换下一种
_VALUE_MAX = 80
_OPTION_MAX = 20         # 一个下拉框最多列这么多项
_WORLD = "fc-aibr-refs"  # 隔离世界的名字
_GROUP = "fc-aibr"       # 远程对象组：换快照时整组释放
# 能操作的节点才给引用号。不在表里的（标题、图片、单元格、分组…）只列出来看
INTERACTIVE = frozenset((
    "button", "link", "textbox", "searchbox", "combobox", "listbox",
    "checkbox", "radio", "switch", "slider", "spinbutton", "menuitem", "menu",
    "menuitemcheckbox", "menuitemradio", "tab", "treeitem", "textfield",
))
# 每种动作要等哪几项成立。输入类不等位置稳定、也不查中心点命中：一直在动的输入框永远「不稳定」
NEEDS = {
    "click": ("visible", "enabled", "stable", "hit"),
    "hover": ("visible", "stable", "hit"),
    "fill": ("visible", "enabled", "editable"),
    "press": ("visible", "enabled"),
    "select": ("visible", "enabled"),
    "scroll": ("visible",),
}
# 文档级的竞态：导航中执行上下文换了、节点被换掉——这一轮不算数，重新解析接着轮询，不当失败
_RACE = re.compile(
    r"Cannot find context|Execution context was destroyed|Could not find object|"
    r"Result object not found|No node with given id|No such node|navigated or closed|"
    r"Cannot find default context|object cannot be found|Invalid objectId|Argument 'objectId'|"
    r"match a Context|not found",
    re.I)


class PageError(ValueError):
    """页面那一侧出的问题：页面函数自己抛了异常、页面正在导航建不了隔离环境、引用指向的节点
    已经不在了。不是调用方参数错——报给模型时不套「参数错误」。"""


class Timeout(Exception):
    """预算内没等到「能操作」。message 即给模型看的说明；reason 是卡在哪一条（NEEDS 里的那一项、
    detached、missing、covered…），没查出来是 unknown。调用方按它分类，不必去解析文案。"""

    def __init__(self, text, reason="unknown"):
        Exception.__init__(self, text)
        self.reason = reason


_lock = threading.Lock()
_refs = {}               # 引用号 → {"role": 角色, "name": 名字}（只留最近一份快照）
_ctx = {"id": None}     # 隔离世界的执行上下文号（换页面就没了）


def reset():
    """页面导航过：旧引用作废，隔离世界也要重建。"""
    with _lock:
        _refs.clear()
        _ctx["id"] = None


def entry(ref):
    """引用号在最近一份快照里的登记项；不在返回 None。"""
    try:
        with _lock:
            return _refs.get(str(ref or "").strip())
    except Exception:
        return None


def describe(ref):
    """「button "登录"」：报错里指代这个节点。给的是定位目标（见 act）就用它的名字。"""
    if not isinstance(ref, str):
        return str(getattr(ref, "label", "") or ref)
    e = entry(ref)
    if not e:
        return "引用 %s" % ref
    return "%s%s" % (e["role"], ' "%s"' % e["name"] if e["name"] else "")


# 在页面的隔离世界里算一份快照。每个元素：显式 role 优先，没有就按标签和类型推；名字按可访问名的算法
# 简化（aria-label → aria-labelledby → 关联的 label → 自身文字 → placeholder / title）。
# 只列有角色或有名字的元素，纯排版容器压平（子节点顶到它的位置上）；看不见的整棵跳过。
SNAP_FN = r"""function (MAX, ACT, OPT_MAX) {
  var NATIVE = /^(A|BUTTON|INPUT|SELECT|TEXTAREA|IFRAME|SUMMARY)$/;
  var SKIP = /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|HEAD|META|LINK|TITLE|SVG|PATH)$/;
  // 容器类角色：自己的文字是把孩子拼起来的，不当名字；没名字也占一行，孩子挂在它下面（行不占行的话单元格
  // 平铺到表格下面，多行表格分不清哪几个是一行）。分组太常见，不占行
  var BOXED = /^(navigation|main|dialog|list|table|row|rowgroup|tree|grid|tablist|menubar|toolbar)$/;
  var NOOWN = /^(combobox|listbox|group)$/;
  function norm(s) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim(); }
  function roleOf(e) {
    var r = (e.getAttribute('role') || '').toLowerCase().split(/\s+/)[0];
    if (r === 'presentation' || r === 'none') return '';    // 显式说「什么都不是」：不再按标签、可点、可编辑往回推
    if (r) return r;
    var t = e.tagName, ty = (e.getAttribute('type') || '').toLowerCase();
    if (t === 'A') return e.hasAttribute('href') ? 'link' : '';
    if (t === 'BUTTON') return 'button';
    if (t === 'INPUT') {
      if (ty === 'checkbox') return 'checkbox';
      if (ty === 'radio') return 'radio';
      if (/^(button|submit|reset|image)$/.test(ty)) return 'button';
      if (ty === 'range') return 'slider';
      if (ty === 'number') return 'spinbutton';
      if (/^(hidden|file)$/.test(ty)) return '';
      return e.hasAttribute('list') ? 'combobox' : 'textbox';
    }
    if (t === 'TEXTAREA') return 'textbox';
    if (t === 'SELECT') return e.multiple ? 'listbox' : 'combobox';
    if (t === 'OPTION') return 'option';
    if (t === 'IMG') return 'img';
    if (/^H[1-6]$/.test(t)) return 'heading';
    if (t === 'UL' || t === 'OL') return 'list';
    if (t === 'LI') return 'listitem';
    if (t === 'NAV') return 'navigation';
    if (t === 'MAIN') return 'main';
    if (t === 'DIALOG') return 'dialog';
    if (t === 'TABLE') return 'table';
    if (t === 'TR') return 'row';
    if (t === 'TD' || t === 'TH') return 'cell';
    if (t === 'SUMMARY') return 'button';
    if (t === 'PROGRESS') return 'progressbar';
    if (t === 'METER') return 'meter';
    if (t === 'P') return 'paragraph';
    if (e.isContentEditable) return 'textbox';
    if (e.hasAttribute('onclick') && !NATIVE.test(t)) return 'button';
    return '';
  }
  function nameOf(e, role) {
    var s = e.getAttribute('aria-label');
    if (s && norm(s)) return norm(s);
    var lb = e.getAttribute('aria-labelledby'), parts = [];
    if (lb) lb.split(/\s+/).forEach(function (id) { var el = document.getElementById(id); if (el) parts.push(el.textContent); });
    if (parts.length && norm(parts.join(' '))) return norm(parts.join(' '));
    if (e.labels && e.labels.length && norm(e.labels[0].textContent)) return norm(e.labels[0].textContent);
    if (role === 'img') return norm(e.getAttribute('alt'));
    if (role === 'button' && e.tagName === 'INPUT') return norm(e.getAttribute('value'));   // 提交 / 重置按钮：名字是按钮上的字
    if (NOOWN.test(role) || BOXED.test(role)) return '';    // 容器与下拉框自己的文字是把孩子拼起来，不是名字
    var t = norm(e.textContent);
    if (t) return t;
    s = e.getAttribute('placeholder'); if (s && norm(s)) return norm(s);
    s = e.getAttribute('title'); if (s && norm(s)) return norm(s);
    return '';
  }
  function ownText(e) {
    var s = '';
    for (var c = e.firstChild; c; c = c.nextSibling) if (c.nodeType === 3) s += c.nodeValue;
    return norm(s);
  }
  function lineOf(e, role, name, ref) {
    var b = ['- ' + role];
    if (name) b.push(JSON.stringify(name.slice(0, 120)));
    if (ref) b.push('[ref=' + ref + ']');
    if (role === 'heading' && /^H[1-6]$/.test(e.tagName)) b.push('[level=' + e.tagName.slice(1) + ']');
    var ctl = /^(INPUT|SELECT|TEXTAREA|BUTTON)$/.test(e.tagName);
    if (ctl && (e.disabled || e.getAttribute('aria-disabled') === 'true')) b.push('[disabled]');
    if (ctl && (e.required || e.getAttribute('aria-required') === 'true')) b.push('[required]');
    var ar = e.getAttribute('aria-checked'), ck = 'checked' in e ? !!e.checked : null;
    if (ck === true || ar === 'true') b.push('[checked]'); else if (ar === 'mixed') b.push('[checked=mixed]');
    ['expanded', 'selected', 'pressed'].forEach(function (k) {
      var v = e.getAttribute('aria-' + k); if (v === 'true') b.push('[' + k + ']'); });
    if (e.getAttribute('aria-invalid') === 'true') b.push('[invalid]');
    if (role === 'link' && e.hasAttribute('href')) {
      var h = e.getAttribute('href'); if (h.length > 80) h = h.slice(0, 80) + '…'; b.push('[href=' + h + ']'); }
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName) && e.value != null && e.value !== '' &&
        !/^(button|checkbox|radio|submit|reset)$/.test((e.getAttribute('type') || '').toLowerCase()))
      b.push('= ' + JSON.stringify(String(e.value).slice(0, 80)));
    return b.join(' ');
  }
  var out = [], refs = {}, meta = {}, n = 0, cut = false;
  function emit(depth, s) { if (out.length >= MAX) { cut = true; return; } out.push(new Array(depth + 1).join('  ') + s); }
  function walk(node, depth) {
    if (out.length >= MAX) { cut = true; return; }
    var kids = node.children, opts = 0;
    for (var i = 0; i < kids.length && out.length < MAX; i++) {
      var e = kids[i];
      if (SKIP.test(e.tagName) || e.hidden || e.getAttribute('aria-hidden') === 'true') continue;
      var st = getComputedStyle(e);
      if (st.display === 'none' || st.visibility === 'hidden') continue;
      var r = e.getBoundingClientRect(), shown = r.width > 0 || r.height > 0;
      if (!shown && !e.children.length) continue;      // 自己看不见又没孩子：没东西可列
      var role = roleOf(e), name = role ? nameOf(e, role).slice(0, 120) : '';
      if (role === 'option' && ++opts > OPT_MAX) continue;
      var ref = '';
      // 自己看不见的不发引用号：行不列，引用号也不占——头部「可操作的 N 条」就是模型在行里找得到的数
      if (role && shown && ACT.indexOf(role) >= 0) { ref = 'e' + (++n); refs[ref] = e; meta[ref] = {role: role, name: name}; }
      var line = null;
      if (ref) line = lineOf(e, role, name, ref);
      else if (role && name) line = lineOf(e, role, name, '');
      else if (role && BOXED.test(role)) line = '- ' + role + ':';
      if (line && !shown) line = null;                  // 自己看不见（尺寸为 0）：不列自己，孩子照看
      // 关联着控件的 label：它的文字已经是控件的名字，不再当正文列一遍（包在它里面的控件照看）
      var lab = e.tagName === 'LABEL' && !!(document.getElementById(e.getAttribute('for') || '')
                                           || e.querySelector('input,select,textarea'));
      if (line) emit(depth, line);
      else if (shown && !lab && ownText(e)) emit(depth, '- text: ' + JSON.stringify(ownText(e).slice(0, 160)));
      if (e.shadowRoot) walk(e.shadowRoot, line ? depth + 1 : depth);
      walk(e, line ? depth + 1 : depth);
    }
  }
  globalThis.__fcRefs = refs;
  var root = document.body || document.documentElement;
  walk(root, 0);
  return {lines: out, meta: meta, refs: n, cut: cut, title: document.title || '', url: location.href};
}"""


def _world(cs):
    """隔离世界的执行上下文号；没有就建一个。页面导航之后旧的那个就没了，由 reset() 清、这里重建。"""
    if _ctx["id"] is not None:
        return _ctx["id"]
    try:
        cs.send("Runtime.releaseObjectGroup", {"objectGroup": _GROUP}, timeout=5)
    except Exception:
        pass
    fid = (((cs.send("Page.getFrameTree", timeout=5) or {}).get("frameTree") or {})
           .get("frame") or {}).get("id")
    r = cs.send("Page.createIsolatedWorld", {"frameId": fid, "worldName": _WORLD,
                                             "grantUniveralAccess": False}, timeout=5) or {}
    ctx = r.get("executionContextId")
    if not ctx:
        raise PageError("页面上建不了隔离环境（页面可能正在导航）——稍后重新取快照")
    _ctx["id"] = ctx
    return ctx


def _eval_in(cs, expr, by_value=True):
    """在隔离世界里求值，返回 result。上下文没了（页面导航过）就重建世界再来一次。"""
    for attempt in range(2):
        try:
            r = cs.send("Runtime.evaluate", {"expression": expr, "contextId": _world(cs),
                                             "returnByValue": by_value, "awaitPromise": True,
                                             "objectGroup": _GROUP}, timeout=15) or {}
        except CdpError as e:
            if attempt or not _RACE.search(str(e)):
                raise PageError(str(e))
            _ctx["id"] = None
            continue
        if r.get("exceptionDetails"):
            ed = r["exceptionDetails"]
            raise PageError("页面里的脚本出错了：%s" % (
                (ed.get("exception") or {}).get("description") or ed.get("text") or "未知异常"))
        return r.get("result") or {}
    raise PageError("Cannot find context with specified id")


def snapshot(cs):
    """取当前页面的快照文本。cs 是 CDP 会话。"""
    info = _eval_in(cs, "(%s)(%d, %s, %d)" % (
        SNAP_FN, MAX_NODES, json.dumps(sorted(INTERACTIVE)), _OPTION_MAX)).get("value") or {}
    lines = info.get("lines") or []
    with _lock:
        _refs.clear()
        _refs.update(info.get("meta") or {})
    head = "（页面快照：%s%d 条，其中可操作的 %d 条带引用号；点它、输它都用 [ref=…]）" % (
        "「%s」 " % info["title"] if info.get("title") else "",
        len(lines), info.get("refs") or len(_refs))
    tail = "" if not info.get("cut") else \
        "\n（快照只列了前 %d 条，页面更长——想看某一部分用 browser_eval）" % MAX_NODES
    return head + "\n" + "\n".join(lines) + tail


def call(cs, oid, fn, args=()):
    """在节点上跑一段页面函数（this 是那个节点），返回它交回的结果：对象 / 数组 / 布尔原样给，
    字符串看着像 JSON 的解开。页面函数自己抛的异常转成 PageError；文档级竞态（导航中、节点被换）
    抛 CdpError，由调用方决定怎么处理。"""
    res = cs.send("Runtime.callFunctionOn", {
        "objectId": oid, "functionDeclaration": fn, "returnByValue": True,
        "awaitPromise": True, "objectGroup": _GROUP,
        "arguments": [{"value": a} for a in args]}, timeout=10)
    if (res or {}).get("exceptionDetails"):
        ed = res["exceptionDetails"]
        raise PageError("页面里的脚本出错了：%s" % (
            (ed.get("exception") or {}).get("description") or ed.get("text") or "未知异常"))
    v = ((res or {}).get("result") or {}).get("value")
    if isinstance(v, str) and v[:1] in "{[":
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def resolve(cs, ref):
    """引用号 → 隔离世界里那个元素的句柄（objectId）。元素不在了（导航过、被换掉）抛 PageError。"""
    res = _eval_in(cs, "globalThis.__fcRefs ? globalThis.__fcRefs[%s] : null" % json.dumps(str(ref)),
                   by_value=False)
    oid = res.get("objectId")
    if not oid or res.get("subtype") == "null":
        raise PageError("No node with given id")
    return oid


# 节点被页面换掉之后按角色加名字重新找：只认看得见的、唯一的那个
FIND_FN = r"""function (role, name) {
  var SEL = {
    button: 'button,[role="button"],input[type="button"],input[type="submit"],input[type="reset"],[onclick]',
    link: 'a[href],[role="link"]',
    textbox: 'input:not([type]),input[type="text"],input[type="search"],input[type="email"],input[type="url"],input[type="tel"],input[type="password"],input[type="number"],textarea,[role="textbox"],[contenteditable=""],[contenteditable="true"]',
    searchbox: 'input[type="search"],[role="searchbox"]',
    combobox: 'select,[role="combobox"],input[list]',
    checkbox: 'input[type="checkbox"],[role="checkbox"]',
    radio: 'input[type="radio"],[role="radio"]',
    switch: '[role="switch"]', tab: '[role="tab"]', menuitem: '[role="menuitem"]',
    slider: 'input[type="range"],[role="slider"]', spinbutton: 'input[type="number"],[role="spinbutton"]'
  };
  function norm(s) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim(); }
  function labelOf(e) {
    var s = norm(e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.getAttribute('title'));
    if (!s && e.labels && e.labels.length) s = norm(e.labels[0].textContent);
    if (!s) s = norm(e.textContent);
    return s;
  }
  function vis(e) { var r = e.getBoundingClientRect(), st = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none'; }
  var out = [], all = document.querySelectorAll(SEL[role] || ('[role="' + role + '"]'));
  for (var i = 0; i < all.length; i++) {
    var e = all[i];
    if (labelOf(e) !== norm(name) || !vis(e)) continue;
    out.push(e);
  }
  return out.length === 1 ? out[0] : null;
}"""


def _rediscover(cs, ref):
    """引用指向的元素已经不在页面上了：按角色加名字找它的替身。找到就改写隔离世界里的引用表，返回新句柄。"""
    e = entry(ref)
    if not e or not e.get("name"):
        return None
    try:
        res = _eval_in(cs, "(function(){var f=%s;var el=f(%s,%s);if(el){globalThis.__fcRefs[%s]=el;return el;}return null;})()" % (
            FIND_FN, json.dumps(e["role"]), json.dumps(e["name"]), json.dumps(str(ref))), by_value=False)
    except Exception:
        return None
    oid = res.get("objectId")
    return oid if oid and res.get("subtype") != "null" else None


# 一轮可操作性检查，在页面里跑（this 是那个节点）。o.needs 是要查的几项，o.align 是这一轮的滚动对齐
# 一轮可操作性检查，在页面里跑（this 是那个节点）。o.needs 是要查的几项，o.align 是这一轮的滚动对齐。
# 只做同步检查：位置稳不稳不在这里等（页面在后台时帧和定时器都靠不住），由 act 拿连续两轮的位置比
PROBE_FN = r"""function (o) {
  var el = this;
  if (el && el.tagName === 'OPTION') el = el.parentElement.closest ? el.parentElement.closest('select') || el : el;
  if (!el || !el.isConnected) return {actionable: false, reason: 'detached'};
  var box = function () { return el.getBoundingClientRect(); };
  var visible = function () { var r = box(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden'; };
  var enabled = function () {
    if (el.matches(':disabled')) return false;
    for (var e = el; e; e = e.parentElement || (e.getRootNode() instanceof ShadowRoot ? e.getRootNode().host : null))
      if (e.getAttribute && e.getAttribute('aria-disabled') === 'true') return false;
    return true; };
  var editable = function () { return el.isContentEditable ||
    (/^(INPUT|TEXTAREA)$/.test(el.tagName) && !el.readOnly &&
     !/^(button|checkbox|radio|file|hidden|image|range|color|submit|reset)$/.test(el.type || '')); };
  var need = o.needs;
  if (need.visible && !visible()) return {actionable: false, reason: 'hidden'};
  if (need.enabled && !enabled()) return {actionable: false, reason: 'disabled'};
  if (need.editable && !editable()) return {actionable: false, reason: 'not-editable'};
  el.scrollIntoView({block: o.align, inline: o.align, behavior: 'instant'});
  if (need.visible && !visible()) return {actionable: false, reason: 'hidden'};
  if (need.enabled && !enabled()) return {actionable: false, reason: 'disabled'};
  var r = box(), x = r.left + r.width / 2, y = r.top + r.height / 2;
  var rect = [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
  if (!need.hit) return {actionable: true, x: x, y: y, rect: rect};
  if (!(r.width > 0 && r.height > 0 && x >= 0 && y >= 0 && x <= innerWidth && y <= innerHeight))
    return {actionable: false, reason: 'outside-viewport', rect: rect};
  var hit = document.elementFromPoint(x, y), top = hit;
  while (top && top.shadowRoot) { var s = top.shadowRoot.elementFromPoint(x, y); if (!s || s === top) break; top = s; }
  if (top) { for (var n2 = top; n2; n2 = n2.parentElement ||
      (n2.getRootNode() instanceof ShadowRoot ? n2.getRootNode().host : null)) if (n2 === el) {
    return {actionable: true, x: x, y: y, rect: rect}; } }
  var d = function (e) { return e ? '<' + e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + '> ' +
    String(e.getAttribute('aria-label') || e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 60) : ''; };
  return {actionable: false, reason: 'covered', rect: rect,
    obstruction: !top ? '' : hit.contains(el) ? '自己收不到指针事件（落到了外层 ' + d(top) + ' 上）' : d(top)};
}"""


def _probe(cs, kind, align, oid):
    """一轮：在节点上跑检查。返回 (结果 dict, 这一轮用的句柄)。句柄失效了（页面导航过、节点被
    换掉）结果是 detached、句柄是 None，由 act 按角色加名字重找。"""
    try:
        r = call(cs, oid, PROBE_FN, ({"needs": dict((k, True) for k in NEEDS[kind]), "align": align},))
        return (r if isinstance(r, dict) else {"actionable": False, "reason": "unknown"}), oid
    except CdpError as e:
        # 竞态只来自协议层（上下文没了、找不到节点或对象）。页面函数自己抛的异常由 call 转成
        # PageError 往上走：页面脚本报一句「… not found」不是节点没了，不能当成 detached 去重找
        if not _RACE.search(str(e)):
            raise
        return {"actionable": False, "reason": "detached"}, None


def act(cs, target, kind, perform, timeout=ACT_TIMEOUT):
    """等 target 指向的节点能做 kind 这个动作，成了调 perform(x, y, oid) 发输入并返回那一轮的结果
    （oid 是节点在页面里的句柄，perform 里还要在它上面跑页面函数时用）。

    target 是引用号（字符串），或定位目标（ai_browser_locators.Target，有 find(cs) 与 label）。
    引用号走原路：节点被页面换掉时每一轮按角色加名字找替身，找不回、且过了宽限，就不等预算
    直接报。定位目标每一轮按选择器重新查——选择器本身就是「替身怎么找」的答案，所以没匹配到
    之前一直查到预算用完，不走那条宽限（刚跳转过去、元素还没渲染出来是常态，不是节点没了）。

    预算内 50 毫秒一轮。要「位置稳」的动作连续两轮位置没变才动手；同一种滚动对齐连续被挡三轮就换
    下一种（被吸顶的头挡住时换个滚动位置），换到能操作的那一种就一直用它。预算尽抛 Timeout
    （message 是给模型看的说明：卡在哪一条、下一步做什么；reason 是卡在哪一条）。"""
    loc = None if isinstance(target, str) else target
    ref = target if loc is None else None
    if loc is None and entry(ref) is None:
        raise Timeout("引用 %s 不在最近一份快照里——页面变了，或还没取过快照：先用 browser_snapshot 取一份"
                      % ref, reason="not-found")
    if kind not in NEEDS:
        raise ValueError("没有这种动作：%s" % kind)
    steady = "stable" in NEEDS[kind]
    started = time.time()
    deadline = started + timeout
    oid = None
    prev = None              # 上一轮可操作时的位置：这一轮还是它才算稳
    blocked = 0              # 用当前对齐连续被挡的轮数
    align_i = 0              # 当前用的滚动对齐的下标
    gone_since = None        # 节点头一回「不在了」的时刻
    last = {"reason": "unknown"}
    while True:
        if not oid:
            if loc is not None:
                oid = loc.find(cs)
                if not oid:
                    # 定位目标查不到就是「没有匹配的」——不管是一直没有还是有过又没了：选择器本身就是答案，
                    # 模型要看的是「这个选择器现在匹配不到东西」，而不是「节点没了」
                    last = {"reason": "missing"}
            else:
                try:
                    oid = resolve(cs, ref)
                except Exception:
                    last = {"reason": "detached"}
                    oid = _rediscover(cs, ref)
                    if gone_since is None:
                        gone_since = time.time()
        if oid:
            last, oid = _probe(cs, kind, ALIGN[align_i], oid)
            if last.get("actionable"):
                gone_since = None
                if not steady or last.get("rect") == prev:
                    perform(float(last["x"]), float(last["y"]), oid)
                    return last
                prev = last.get("rect")
                blocked = 0
                last = {"reason": "not-stable"}
            elif last.get("reason") == "detached":
                if gone_since is None:
                    gone_since = time.time()
                prev = None
                oid = loc.find(cs) if loc is not None else _rediscover(cs, ref)
            else:
                gone_since = None
                prev = None
                blocked += 1
                if blocked >= _BLOCKED_ROUNDS and align_i < len(ALIGN) - 1:
                    # 对齐单独记、不拿 blocked 推：可操作的那一轮会把 blocked 清零，下一轮要是又按
                    # 最先那种对齐滚回去，刚躲开的遮挡又盖上来，「连续两轮位置相同」永远凑不齐
                    align_i += 1
                    blocked = 0
        # 节点确实没了（替身也找不回）、且过了宽限：不等预算。只对引用号成立，定位目标见上面的说明
        if loc is None and oid is None and last.get("reason") == "detached" and gone_since is not None \
                and time.time() - gone_since > _GONE_GRACE:
            break
        remain = deadline - time.time()
        if remain <= 0:
            break
        time.sleep(min(POLL, remain))
    raise Timeout(timeout_text(target, kind, last.get("reason"), last.get("obstruction"),
                               time.time() - started), reason=last.get("reason") or "unknown")


_TIMEOUT_WHY = {
    "missing": "没有匹配的元素——核对选择器写没写对（文字、角色、范围），或者页面还没渲染出来",
    "detached": "指向的节点已经不在页面上了",
    "hidden": "在页面上看不见（没显示出来，或尺寸是 0）",
    "disabled": "一直是禁用状态——等它启用（browser_wait），或看页面上是不是还缺什么没填",
    "not-editable": "不是能输入的元素",
    "not-stable": "一直在动，等不到它停下来",
    "unknown": "还没准备好",
    "outside-viewport": "滚不进视野",
    "covered": "的中心一直被别的东西盖着：%s",
}
_TIMEOUT_WHAT = {"click": "要点的", "hover": "要悬停的", "fill": "要输入的", "press": "要按键的",
                 "select": "要选的", "scroll": "要滚到的"}


def timeout_text(ref, kind, reason, obstruction, spent):
    why = _TIMEOUT_WHY.get(reason)
    if why is None:
        why = "还没准备好（%s）" % reason
    elif reason == "covered":
        why = why % (obstruction or "别的元素")
    # 下一步的说法跟着落点走：引用号要重新取快照才有新的；定位目标在脚本里重新看一眼页面就能重建
    nxt = ("别原样重试同一个引用：先用 browser_snapshot 重新取一份快照，按快照里的事实重建操作。"
           if isinstance(ref, str) else
           "别原样重试：先在脚本里 page.snapshot() 看页面现在什么样，按快照里的事实重建定位器。")
    return "等了 %d 秒，%s元素 %s%s。%s" % (max(1, int(round(spent))), _TIMEOUT_WHAT.get(kind, "目标"),
                                         describe(ref), why, nxt)


# 键盘焦点探针：隔离世界里挂一个按键监听（页面自己的脚本看不到），发一个单独的 Shift 看它收没收到。
# 单独的修饰键在网页里、在宿主页上都不触发任何功能——探针落错了地方也没有后果
KEY_ARM_FN = r"""function () {
  globalThis.__fcKeys = [];
  if (!globalThis.__fcKeyArm) {
    globalThis.__fcKeyArm = true;
    window.addEventListener('keydown', function (e) { globalThis.__fcKeys.push(e.key); }, true);
  }
  return true;
}"""
KEY_TAKE_FN = r"""function () { var k = globalThis.__fcKeys || []; globalThis.__fcKeys = []; return k; }"""

# 能不能往里输：原生输入框、多行框（只读的、按钮类的不算）、可编辑区
EDITABLE_FN = r"""function () {
  var el = this;
  if (!el || !el.isConnected) return false;
  if (el.isContentEditable) return true;
  return /^(INPUT|TEXTAREA)$/.test(el.tagName) && !el.readOnly &&
    !/^(button|checkbox|radio|file|hidden|image|range|color|submit|reset)$/.test(el.type || '');
}"""

FIRST_EDITABLE_FN = r"""function () {
  var c = document.querySelectorAll('input:not([type=hidden]):not([disabled]),textarea:not([disabled]),[contenteditable=""],[contenteditable="true"]');
  for (var i = 0; i < c.length; i++) {
    var e = c[i], r = e.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && !e.readOnly &&
        !/^(button|checkbox|radio|file|hidden|image|range|color|submit|reset)$/.test((e.getAttribute('type') || '').toLowerCase()))
      return e;
  }
  return null;
}"""

# 滚进视野并取中心点
CENTER_FN = r"""function () {
  var el = this;
  if (!el || !el.isConnected) return null;
  el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  var r = el.getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2};
}"""


def has_key_focus(cs):
    """键盘事件现在会不会落到网页里。发探针，看网页自己的监听收没收到。"""
    try:
        _eval_in(cs, "(%s)()" % KEY_ARM_FN)
        for typ in ("rawKeyDown", "keyUp"):
            cs.send("Input.dispatchKeyEvent", {"type": typ, "key": "Shift", "code": "ShiftLeft",
                                               "windowsVirtualKeyCode": 16, "modifiers": 8}, timeout=5)
        deadline = time.time() + 0.15
        while time.time() < deadline:
            if _eval_in(cs, "(%s)()" % KEY_TAKE_FN).get("value"):
                return True
            time.sleep(0.02)
        return False
    except Exception:
        return False


def editable_of(cs, oids):
    """候选句柄里第一个能输入的；都不是、或没给候选，就取页面上第一个能输入的。都没有返回 None。"""
    for oid in oids:
        try:
            if oid and call(cs, oid, EDITABLE_FN):
                return oid
        except Exception:
            continue
    try:
        res = _eval_in(cs, "(%s)()" % FIRST_EDITABLE_FN, by_value=False)
        oid = res.get("objectId")
        return oid if oid and res.get("subtype") == "node" else None
    except Exception:
        return None


# 输入前的准备：聚焦这个节点。不点它——点击会触发控件自己的弹出层（日期、下拉）
FOCUS_FN = r"""function () {
  var el = this;
  if (!el || !el.isConnected) return null;
  el.focus();
  return document.activeElement === el || el.contains(document.activeElement);
}"""

# 按键前核一下焦点还在这个节点（或它的里面）上；不在就报是谁抢走了
FOCUS_OWNER_FN = r"""function () {
  var el = this, a = document.activeElement;
  if (!el || !el.isConnected) return {ok: false, why: 'detached'};
  if (a && (a === el || el.contains(a))) return {ok: true};
  return {ok: false, why: '被 <' + (a ? a.tagName.toLowerCase() : '?') + '> ' +
    String(a && (a.getAttribute('aria-label') || a.innerText || a.id) || '').slice(0, 40) + ' 抢走了'};
}"""

# 勾选类的当前状态：原生控件看 checked，其余（开关、自己画的）看 aria-checked
CHECKED_FN = r"""function () {
  var e = this;
  if (!e || !e.isConnected) return null;
  if ('checked' in e) return !!e.checked;
  var a = e.getAttribute('aria-checked');
  return a === 'true' || a === 'mixed';
}"""

# 等一个条件成立：文字出现 / 消失、加载状态。body 用 innerText（只含看得见的文字）
WAIT_FN = r"""function (o) {
  var t = document.body ? (document.body.innerText || '') : '';
  if (o.text) return t.indexOf(o.text) >= 0;
  if (o.text_gone) return t.indexOf(o.text_gone) < 0;
  if (o.load) return document.readyState !== 'loading';
  if (o.loaded) return document.readyState === 'complete';
  return true;
}"""


def _eval_json(cs, expr):
    """在页面里求一个表达式的值，交回 JSON 结果（returnByValue）。"""
    r = cs.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                     "awaitPromise": True}, timeout=10) or {}
    if r.get("exceptionDetails"):
        raise PageError("页面里的脚本出错了：%s" % (
            (r["exceptionDetails"].get("exception") or {}).get("description")
            or r["exceptionDetails"].get("text") or "未知异常"))
    return (r.get("result") or {}).get("value")


def wait_for(cs, want, timeout):
    """轮询到 want 里的条件成立（want 的键见 WAIT_FN；url 在这里比，带 * 当通配）。
    返回 None；到点抛 Timeout。导航中执行上下文换了的那一轮不算数，接着等。"""
    deadline = time.time() + timeout
    expr = "(function(){var f=%s;return f(%s);})()" % (WAIT_FN, json.dumps(want))
    while True:
        try:
            ok = _url_matches(cs, want["url"]) if want.get("url") else _eval_json(cs, expr)
        except Exception:
            ok = False
        if ok:
            return None
        remain = deadline - time.time()
        if remain <= 0:
            raise Timeout("等了 %.0f 秒，%s。别干等：用 browser_snapshot 看页面现在什么样。" % (
                timeout, _wait_what(want)), reason="timeout")
        time.sleep(min(POLL, remain))


def _url_matches(cs, pat):
    r = cs.send("Runtime.evaluate", {"expression": "location.href", "returnByValue": True},
                timeout=5) or {}
    href = str((r.get("result") or {}).get("value") or "")
    if "*" in pat:
        return re.match("^" + re.escape(pat).replace(r"\*", ".*") + "$", href) is not None
    return href == pat


def _wait_what(want):
    for k, w in (("text", "页面上没出现文字「%s」" % want.get("text")),
                 ("text_gone", "文字「%s」一直还在" % want.get("text_gone")),
                 ("url", "网址一直没变成 %s" % want.get("url")),
                 ("load", "页面一直是加载中"), ("loaded", "页面一直没加载完")):
        if want.get(k):
            return w
    return "条件没成立"
