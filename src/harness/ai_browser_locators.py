# -*- coding: utf-8 -*-
r"""AI 浏览器脚本工具的定位引擎：Playwright 语法的选择器 → 页面里的元素。

模型在脚本里写 page.getByRole('button', { name: '登录' })、page.locator('#save')、page.waitForSelector('text=完成')
这类定位器，每一步最后都落到这里：把选择器交给页面里的一份 Playwright 注入脚本（vendor/playwright-injected，
只借它解析选择器、查元素），拿回元素句柄，再交给 ai_browser_refs 的可操作性引擎去等、去点。

分工与边界：
  · 注入脚本放在快照引用用的那个隔离世界（ai_browser_refs._WORLD）里：页面自己的脚本看不到它；放在同一个世界
    还为了自定义引擎 ref= 能直接读快照的引用表（globalThis.__fcRefs）。页面导航后世界没了，这里跟着重建；
  · 严格模式在这里判（与 Playwright 的 strict 同义）：除 count / all* 之外，匹配到多个就报错并列出前几个——
    脚本一步做错地方比报错更糟；
  · 这里只管「哪个元素、它现在什么状态、等它到某个状态」。动作（点击、输入……）仍然走 ai_browser 的端点原函数
    和 ai_browser_refs.act：真实输入、可见操作、离屏检测都不绕；
  · 页内执行点（page.evaluate 取值、locator.evaluate、waitForFunction）一律套离屏检测（打基线 → 执行 → 比对），
    与 browser_eval 同一套，不让它们成为侧门。轮询的只打一次基线、结束时比对一次。

动作落点用 Target 交给 ai_browser_refs.act：节点被页面换掉时按选择器重新查，不按角色加名字猜替身。

自定义引擎（Playwright 本身没有的写法）：ref=e12 读快照引用表；label= / placeholder= / alt= / title= 是
getByLabel / getByPlaceholder / getByAltText / getByTitle 那几个定位器的选择器写法，转给 Playwright 的
internal:label / internal:attr 引擎去做。"""
import json
import os
import re

from src import app_state as _st
from . import ai_browser as _ab
from . import ai_browser_refs as _refs
from .devtools_cdp import CdpError

_ASSET = ("playwright-injected", "injectedScript.js")   # vendor 下：注入脚本的原文
_PW_GLOBAL = "__fcPw"          # 注入脚本实例在隔离世界里的名字
_LOC_GLOBAL = "__fcLoc"        # 它上面这一层薄壳（本模块的页面函数 GLUE_FN）的名字
VALUE_MAX = 1000000            # 一次页内取值的 JSON 上限（字符）：过了带回截断标记，不让一个超大结果撑爆管道
TRUNCATED = "__fc_truncated"
WAIT_DEFAULT = 3.0             # 定位器与页面等待的默认秒数
WAIT_MAX = 30.0                # 单次等待的上限（秒）
ALL_MAX = 5000                 # all* 一次最多带回多少个元素
ARG_MAX = 1000000              # 页面函数的参数（JSON）上限（字符），与取值的上限对称
_STATES = ("attached", "visible", "enabled", "hidden", "detached")
_source_cache = {"key": None, "src": ""}

# 注入的建法与自定义引擎靠的是上游这几处结构（导出的方式、构造函数、自定义引擎的注册循环、label= /
# placeholder= 那几个定位器转过去的内部引擎、动作引擎用到的查询与状态方法）。上游换了名字，inject_expression
# 就建不起来或静默查不到东西——vendor/playwright-injected/manifest.json 的 markers 必须把它们都列上，
# 资产守卫拿这份清单去对
REQUIRED_MARKERS = (
    "var InjectedScript = class {",
    "module.exports = __toCommonJS(injectedScript_exports)",
    "for (const { name, source } of options.customEngines)",
    'this._engines.set("internal:role", createRoleEngine(true))',
    'this._engines.set("internal:label", this._createInternalLabelEngine())',
    'this._engines.set("internal:attr", this._createNamedAttributeEngine())',
    "parseSelector(selector) {",
    "querySelectorAll(selector, root) {",
    "elementState(node, state) {",
    "expectHitTarget(hitPoint, targetElement) {",
    "strictModeViolationError(selector, matches) {",
)


class LocatorError(Exception):
    """定位引擎这边的失败，message 即给模型看的说明。code 给脚本工具归类：selector（写法不对）、strict
    （严格模式命中多个）、not-found（没等到元素）、timeout（等状态超时）、page（页面那一侧的问题）、
    asset（注入脚本读不到）。"""

    def __init__(self, code, text):
        Exception.__init__(self, text)
        self.code = code


class WithNote(object):
    """动作的返回值外加一句给模型看的提示（离屏检测的警告、检测没完成）：脚本拿值，提示进日志。"""

    def __init__(self, value, note):
        self.value, self.note = value, note


def with_note(value, soft, det):
    notes = []
    if soft:
        notes.append("注意：本次新建的元素中这些不可见——%s。如果那是你创建的，请改成用户看得见的形式。" % soft)
    if det:
        notes.append("（离屏检测未完成：%s。若你把元素藏到了屏幕外，请自行改成用户可见。）" % det)
    return WithNote(value, " ".join(notes)) if notes else value


# ---- 注入 ----

# 自定义引擎的源码：在隔离世界里求值成一个 { queryAll(root, body) } 对象。求值发生在注入脚本构造的时候，
# 所以引擎函数里不许直接碰 __fcPw / __fcLoc（那时它们还没挂上 globalThis），查的时候再取
_ENGINE_REF = r"""({
  queryAll: function (root, body) {
    var el = globalThis.__fcRefs ? globalThis.__fcRefs[String(body).trim()] : null;
    return el && el.isConnected && root.contains(el) ? [el] : [];
  }
})"""
_ENGINE_TEXT = r"""({
  queryAll: function (root, body) {
    var L = globalThis.__fcLoc;
    return L.pw.querySelectorAll(L.pw.parseSelector('internal:label=' + L.text(body)), root);
  }
})"""


def _engine_attr(attr):
    return (r"""({
  queryAll: function (root, body) {
    var L = globalThis.__fcLoc;
    return L.pw.querySelectorAll(L.pw.parseSelector('internal:attr=[%s=' + L.attr(body) + ']'), root);
  }
})""" % attr)


_CUSTOM_ENGINES = (("ref", _ENGINE_REF), ("label", _ENGINE_TEXT), ("placeholder", _engine_attr("placeholder")),
                   ("alt", _engine_attr("alt")), ("title", _engine_attr("title")))

# 页面函数：放在注入脚本实例上面的薄壳，隔离世界里叫 globalThis.__fcLoc。pick / stat / all 都先过
# parseSelector——选择器写法不对在这里抛，Python 那边按 selector 归类。
# pick 的三种结局靠返回值的形状分（一次往返）：单个元素 → 元素句柄；没有 → {__fcMiss}；多个 → {__fcStrict}
# text / attr 把 label= / placeholder= 这类写法等号后面的原文翻成 Playwright 内部引擎认的引号体：
# 不带引号、双引号都是子串匹配不分大小写（尾码 i），单引号是精确匹配区分大小写（尾码 s）——与 text= 引擎同口径
GLUE_FN = r"""function (pw) {
  function unquote(body) {
    body = String(body == null ? '' : body).trim();
    var m;
    if ((m = /^'((?:[^'\\]|\\.)*)'$/.exec(body)))
      return { v: m[1].replace(/\\(['\\])/g, '$1'), exact: true };
    if ((m = /^"((?:[^"\\]|\\.)*)"$/.exec(body))) {
      try { return { v: JSON.parse(body), exact: false }; } catch (e) { return { v: m[1], exact: false }; }
    }
    return { v: body, exact: false };
  }
  function visible(el) {
    var r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden';
  }
  function enabled(el) {
    if (el.matches(':disabled')) return false;
    for (var e = el; e; e = e.parentElement ||
         (e.getRootNode() instanceof ShadowRoot ? e.getRootNode().host : null)) {
      if (e.getAttribute && e.getAttribute('aria-disabled') === 'true') return false;
    }
    return true;
  }
  function desc(el) {
    var name = String(el.getAttribute('aria-label') || el.getAttribute('placeholder') ||
                      el.getAttribute('alt') || el.getAttribute('title') || el.innerText ||
                      el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 40);
    var id = el.id ? '#' + el.id : '';
    return '<' + el.tagName.toLowerCase() + id + (name ? ' "' + name + '"' : '') + '>' +
      (visible(el) ? '' : '（不可见）');
  }
  // 查询的根必须给：这个方法的第二个参数缺省是 undefined，它一进来就读根上的方法，不给整次落点都抛
  function query(sel) { return pw.querySelectorAll(pw.parseSelector(sel), document); }
  return {
    pw: pw,
    text: function (body) { var u = unquote(body); return JSON.stringify(u.v) + (u.exact ? 's' : 'i'); },
    attr: function (body) {
      var u = unquote(body);
      return '"' + String(u.v).replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"' + (u.exact ? 's' : 'i');
    },
    stat: function (sel) {
      var els = query(sel), vis = 0, en = 0, i;
      for (i = 0; i < els.length; i++) {
        if (visible(els[i])) vis++;
        if (enabled(els[i])) en++;
      }
      return { n: els.length, vis: vis, en: en, sample: els.slice(0, 5).map(desc) };
    },
    pick: function (sel) {
      var els = query(sel);
      if (els.length === 1) return els[0];
      if (els.length === 0) return { __fcMiss: 1 };
      return { __fcStrict: { n: els.length, sample: els.slice(0, 5).map(desc) } };
    },
    all: function (sel) { return query(sel); }
  };
}"""

_PARSE_ERR = re.compile(r"while parsing selector|Unknown engine|Malformed selector|Error while parsing|"
                        r"Invalid selector|Role must not be empty|is not supported|Unexpected end of selector",
                        re.I)


def _asset_path():
    return os.path.join(_st.VENDOR_DIR, *_ASSET)


def _source():
    """注入脚本的原文（按文件的大小与改动时刻缓存）。读不到抛 LocatorError：没有它一条选择器都解析不了。"""
    p = _asset_path()
    try:
        st = os.stat(p)
        key = (p, st.st_size, st.st_mtime_ns)
        if _source_cache["key"] == key:
            return _source_cache["src"]
        with open(p, "r", encoding="utf-8") as f:
            src = f.read()
    except OSError as e:
        raise LocatorError("asset", "读不到 Playwright 注入脚本（%s）：%s——脚本里的定位器用不了。安装包可能"
                              "不完整，或 vendor\\playwright-injected 被动过" % (p, e))
    _source_cache.update(key=key, src=src)
    return src


def inject_expression():
    """在隔离世界里建起注入脚本与薄壳的表达式（已有的话什么都不做）。求值结果恒为 '1'。
    与 ZCode 桌面端同一个建法：const module = {}; <脚本原文>; new (module.exports.InjectedScript())(globalThis, 选项)。"""
    opts = {"browserName": "chromium", "customEngines": [], "isUnderTest": False, "sdkLanguage": "javascript",
            "stableRafCount": 1, "testIdAttributeName": "data-testid"}
    opts["customEngines"] = [{"name": n, "source": s} for n, s in _CUSTOM_ENGINES]
    # 脚本原文用拼接不用 % 格式化：它里面有成千上万个百分号
    return ("(function () {\n  var G = globalThis;\n  if (G.%s && G.%s) return '1';\n  var module = { exports: {} };\n"
            "%s\n  G.%s = new (module.exports.InjectedScript())(G, %s);\n"
            "  G.%s = (%s)(G.%s);\n  return '1';\n})()" % (
                _PW_GLOBAL, _LOC_GLOBAL, _source(), _PW_GLOBAL, json.dumps(opts),
                _LOC_GLOBAL, GLUE_FN, _PW_GLOBAL))


def _selector_error(e, what):
    """页面里的脚本报的错是不是「选择器写法不对」：是就转成 LocatorError(selector)，不是原样往上抛。"""
    text = str(e)
    if _PARSE_ERR.search(text):
        return LocatorError("selector", "选择器写法不对：%s（%s）" % (what, text.split("：", 1)[-1][:200]))
    return e


def _call_loc(cs, fn, *args, by_value=True):
    """在隔离世界里调薄壳的一个方法，交回 CDP 的 result 对象（按值取时值在它的 value 下；按句柄取时是 objectId）。
    页面说选择器写错了转成 LocatorError(selector)；引擎不在（这一趟里世界被重建过）就放进去重来一次。"""
    expr = ("(function(){var L=globalThis.%s;if(!L)throw new Error('__fcNoEngine');"
            "return L.%s(%s);})()" % (_LOC_GLOBAL, fn, ", ".join(
                json.dumps(a, ensure_ascii=False) for a in args)))
    for attempt in (0, 1):
        _ensure(cs)
        try:
            return _refs._eval_in(cs, expr, by_value=by_value)
        except _refs.PageError as e:
            if "__fcNoEngine" not in str(e):
                raise _selector_error(e, args[0] if args else fn)
            _injected["ctx"] = None
            if attempt:
                raise LocatorError("page", "定位引擎没能在页面里建起来（放了两次都不在）——页面可能正在导航")
    raise LocatorError("page", "定位引擎没能在页面里建起来")


_injected = {"ctx": None}      # 注入脚本所在世界的上下文号；换了世界（导航过）就是 None


def _ensure(cs):
    """注入脚本在不在当前的隔离世界里；不在就放进去。页面导航后世界换了，跟着重放一遍。"""
    ctx = _refs._world(cs)
    if _injected["ctx"] == ctx:
        return ctx
    res = _refs._eval_in(cs, inject_expression(), by_value=False)
    if (res or {}).get("value") != "1":
        raise LocatorError("page", "Playwright 注入脚本没能在页面里建起来——页面可能正在导航，稍后重试")
    _injected["ctx"] = ctx
    return ctx


# ---- 落点 ----

class Target(object):
    """动作落点是一个选择器。给 ai_browser_refs.act 当目标用（鸭子类型：find 与 label）：
    find 每一轮按选择器现查——节点被页面换掉、或还没渲染出来，都靠它找回来。"""

    def __init__(self, selector, label=None):
        self.selector = str(selector)
        self.label = str(label or self.selector)[:80]

    def __str__(self):
        return self.selector

    def __repr__(self):
        return "Target(%r)" % self.selector

    def find(self, cs):
        """此刻匹配的唯一元素 → 它的句柄；没有匹配 → None（引擎按「节点还没来」接着等）。
        选择器写法不对、匹配到多个抛 LocatorError。"""
        res = _call_loc(cs, "pick", self.selector, by_value=False)
        oid = (res or {}).get("objectId")
        if not oid:
            raise LocatorError("page", "定位引擎没有交回可用的句柄（选择器 %s）" % self.selector)
        if (res or {}).get("subtype") == "node":
            return oid
        info = None
        try:
            info = _refs.call(cs, oid, "function () { return this.__fcStrict || null; }")
        except CdpError as e:
            if not _refs._RACE.search(str(e)):
                raise
        if isinstance(info, dict):
            raise LocatorError("strict", strict_text(self, info))
        return None


def strict_text(target, info):
    sample = "、".join(info.get("sample") or []) or "（没取到）"
    return ("选择器 %s 匹配到 %s 个元素（前几个：%s）——换一个更具体的写法：加上它所在的范围，"
            "或用 .first() / .nth(i) 指明是哪一个；拿不准就先 page.snapshot() 看清楚" % (
                target, info.get("n"), sample))


def stat(cs, selector):
    """{n, vis, en, sample}：匹配数、其中可见的、启用的、前几个的简述。"""
    res = _call_loc(cs, "stat", str(selector))
    r = res.get("value") if isinstance(res, dict) else None
    if not isinstance(r, dict) or not isinstance(r.get("n"), int):
        raise LocatorError("page", "定位引擎交回了无法识别的结果（选择器 %s）" % selector)
    return r


def _loads(raw):
    """页面交回的值统一成 Python 值：call() 见到像 JSON 的字符串会自己解开，其余的原样。"""
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def _timeout(d):
    """等待秒数：给了夹到 0.05–WAIT_MAX，没给、给错了用缺省。"""
    raw = d.get("timeout")
    if raw is None:
        return WAIT_DEFAULT
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return WAIT_DEFAULT
    return min(WAIT_MAX, max(0.05, v)) if v == v else WAIT_DEFAULT


def _poll(deadline):
    """还没到截止时刻就小睡一轮，返回剩余秒数（到点是非正数）。时钟走 refs 的：测试里换成假的。"""
    remain = deadline - _refs.time.time()
    if remain > 0:
        _refs.time.sleep(min(_refs.POLL, remain))
    return deadline - _refs.time.time()


def _wait_one(cs, target, timeout):
    """等到选择器匹配到恰好一个元素，返回句柄。严格模式：一出现多个立刻报，不等预算。"""
    deadline = _refs.time.time() + timeout
    while True:
        oid = target.find(cs)
        if oid:
            return oid
        if _poll(deadline) <= 0:
            raise LocatorError("not-found", "等了 %.0f 秒，没有找到 %s（选择器 %s）。别原样重试：先在脚本里"
                                           " page.snapshot() 看页面现在什么样，按快照里的事实重建定位器。" % (
                                               timeout, target.label, target))


def _handle(cs, target):
    """此刻匹配的句柄，不等待（isVisible 这类不等的读取用）。没有匹配返回 None。"""
    return target.find(cs)


READ_FN = r"""function (what, arg) {
  var el = this;
  if (!el || !el.isConnected) return { gone: 1 };
  function visible() { var r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden'; }
  function enabled() {
    if (el.matches(':disabled')) return false;
    for (var e = el; e; e = e.parentElement ||
         (e.getRootNode() instanceof ShadowRoot ? e.getRootNode().host : null))
      if (e.getAttribute && e.getAttribute('aria-disabled') === 'true') return false;
    return true; }
  var t = el.tagName;
  if (what === 'textContent') return el.textContent;
  if (what === 'innerText') return 'innerText' in el ? el.innerText : el.textContent;
  if (what === 'getAttribute') return el.getAttribute(arg);
  if (what === 'visible') return visible();
  if (what === 'enabled') return enabled();
  if (what === 'isChecked') {
    if ('checked' in el) return !!el.checked;
    var a = el.getAttribute('aria-checked');
    return a === 'true' || a === 'mixed';
  }
  if (what === 'inputValue') {
    if (t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT') return el.value;
    return { err: '这个元素不是输入框（是 <' + t.toLowerCase() + '>），读不了输入值' };
  }
  if (what === 'optionValue') {
    if (t !== 'SELECT' || !el.options || arg < 0 || arg >= el.options.length)
      return { err: '这个元素不是下拉框，或没有第 ' + (arg + 1) + ' 项' };
    return el.options[arg].value;
  }
  return { err: '不认识的读取项：' + what };
}"""
READS = ("textContent", "innerText", "getAttribute", "inputValue", "isChecked", "visible", "enabled")


def _read_on(cs, target, oid, what, arg):
    """在节点上读一项。节点在读的前一刻没了（页面换了文档）按「还没来」重找。"""
    try:
        r = _refs.call(cs, oid, READ_FN, (what, arg))
    except CdpError as e:
        if not _refs._RACE.search(str(e)):
            raise
        return _GONE
    if isinstance(r, dict) and r.get("gone"):
        return _GONE
    if isinstance(r, dict) and r.get("err"):
        raise LocatorError("page", "%s（%s）" % (r["err"], target.label))
    return r


_GONE = object()


# 在节点上执行脚本传来的页面函数并取值：节点既是 this 也是第一个参数（给数组时是元素数组）——
# Playwright 的页面函数按第一个参数拿元素（el => el.value、els => els.map(...)），只靠 this 的话这些写法全抛。
# 跑在隔离世界里，与可操作性引擎的页面函数同一个世界；createElement 标记的包法与 _arm 同一个方案——在 finally 里
# 还原，还原放在异步函数里面：函数体里过了第一个 await 再造的元素也带着标记
EVAL_ON_FN = r"""function (fnSrc, argJson, maxLen) {
  var self = this, D = document, orig = D.createElement, armed = true;
  function disarm() { if (armed) { armed = false; D.createElement = orig; } }
  D.createElement = function () {
    var el = orig.apply(D, arguments);
    try { el.setAttribute('data-fc-ai-made', ''); } catch (e) {}
    return el;
  };
  try {
    var fn = (0, eval)('(' + fnSrc + ')');
    return (async function () {
      try {
        var s = JSON.stringify(await fn.call(self, self, argJson === null ? undefined : JSON.parse(argJson)));
        if (typeof s === 'string' && s.length > maxLen)
          return JSON.stringify({ __fc_truncated: true, total: s.length, head: s.slice(0, maxLen) });
        return s;
      } finally { disarm(); }
    })();
  } catch (e) { disarm(); throw e; }
}"""

# 在页面主世界里取值的包法：结果一律 JSON 化成字符串（undefined 除外），过长的换成截断标记——
# 调用方 json.loads 之后拿到的是原样的值，不是 browser_eval 那种分不清「字符串 123」与「数字 123」的文本
_VALUE_WRAP = ("(async function () {\n"
               "  var __s = JSON.stringify(await (%s));\n"
               "  if (typeof __s === 'string' && __s.length > %d) {\n"
               "    return JSON.stringify({ __fc_truncated: true, total: __s.length, head: __s.slice(0, %d) });\n"
               "  }\n"
               "  return __s;\n"
               "})()")


def _arg_json(arg):
    """页面函数的参数 → JSON 字面量。有上限：脚本把整页数据攒成一个对象传进来，这个对象要走 CDP → 页面再来一遍。"""
    text = json.dumps(arg, ensure_ascii=False)
    if len(text) > ARG_MAX:
        raise LocatorError("argument", "evaluate 的参数太大了（%d 个字符，上限 %d）——只传用得到的字段，别把整页数据传进来"
                           % (len(text), ARG_MAX))
    return text


def _fn_expression(d):
    """脚本传来的页面函数 → 主世界表达式：fn 是函数原文，arg 按 JSON 字面量嵌进去；没给 arg 就不带参数调。"""
    fn = str(d.get("fn") or "")
    if not fn.strip():
        raise LocatorError("page", "evaluate 要给一个函数")
    arg = d.get("arg")
    call = "(%s)()" % fn if arg is None else "(%s)(%s)" % (fn, _arg_json(arg))
    return _VALUE_WRAP % (call, VALUE_MAX, VALUE_MAX)


def _expr_expression(d):
    """脚本传来的表达式 → 主世界表达式。"""
    expr = str(d.get("expr") or "")
    if not expr.strip():
        raise LocatorError("page", "evaluate 要给一个表达式或函数")
    return _VALUE_WRAP % (expr, VALUE_MAX, VALUE_MAX)


def _eval_line(d):
    """给界面状态条看的短文案：页面函数或表达式的头一行。"""
    return str(d.get("fn") or d.get("expr") or "").strip().split("\n")[0][:60]


def op_page_eval(cs, d):
    """page.evaluate：在页面主世界里求值，返回原样的值。套完整的离屏检测。"""
    expr = _fn_expression(d) if d.get("fn") is not None else _expr_expression(d)
    _ab._ui("ai_browser_op", op="eval", text=_eval_line(d))
    ctx = _ab._offscreen_begin(cs)
    out, err = _ab._eval_armed(cs, expr, VALUE_MAX + 200)
    soft, det = _ab._offscreen_judge(cs, ctx, err)
    if err is not None:
        raise err
    return with_note(_loads(out) if out else None, soft, det)


def op_loc_eval(cs, d):
    """locator.evaluate / evaluateAll：在元素（或整批元素）上执行页面函数并取值，跑在隔离世界里。
    看得到 DOM，看不到页面脚本挂在元素或 window 上的 JS 属性——要读那些用 page.evaluate。"""
    target = Target(d.get("selector"), d.get("label"))
    if not str(d.get("fn") or "").strip():
        raise LocatorError("page", "evaluate 要给一个函数")
    arg = d.get("arg")
    arg_json = None if arg is None else _arg_json(arg)     # 参数过大：先报这个，不去页面上找元素、不占离屏基线
    _ab._ui("ai_browser_op", op="eval", text="%s 上：%s" % (target.label, _eval_line(d)))
    if d.get("all"):
        res = _call_loc(cs, "all", target.selector, by_value=False)
        oid = (res or {}).get("objectId")
        if not oid:
            raise LocatorError("page", "定位引擎没有交回可用的句柄（选择器 %s）" % target.selector)
    else:
        oid = _wait_one(cs, target, _timeout(d))
    ctx = _ab._offscreen_begin(cs)
    err = None
    try:
        raw = _refs.call(cs, oid, EVAL_ON_FN, (str(d.get("fn")), arg_json, VALUE_MAX))
    except (_refs.PageError, CdpError) as e:
        err = e
    soft, det = _ab._offscreen_judge(cs, ctx, err)
    if err is not None:
        if isinstance(err, CdpError) and _refs._RACE.search(str(err)):
            raise LocatorError("not-found", "%s 在执行前一刻不在页面上了（页面换了文档）——重新定位再试" % target.label)
        raise err
    return with_note(_loads(raw), soft, det)


# ---- 读 ----

def op_loc_count(cs, d):
    """locator.count()：此刻匹配几个（不等待、不严格）。"""
    return stat(cs, d.get("selector")).get("n")


def op_loc_all(cs, d):
    """allTextContents / allInnerTexts：此刻每个匹配的文字（不等待、不严格）。"""
    what = d.get("what")
    if what not in ("textContent", "innerText"):
        raise LocatorError("page", "allTextContents 只认 textContent / innerText")
    res = _call_loc(cs, "all", str(d.get("selector")), by_value=False)
    oid = (res or {}).get("objectId")
    if not oid:
        raise LocatorError("page", "定位引擎没有交回可用的句柄（选择器 %s）" % d.get("selector"))
    try:
        out = _refs.call(cs, oid, ALL_TEXT_FN, (what, ALL_MAX, ALL_TOTAL))
    except _refs.PageError as e:
        raise _selector_error(e, d.get("selector"))
    if isinstance(out, dict) and isinstance(out.get("list"), list):
        return WithNote(out["list"], "这批文字合计超过了 %d 个字符的上限，只带回前 %d 个匹配的——要更多就收窄定位器，"
                                    "或分批取" % (ALL_TOTAL, len(out["list"])))
    return out if isinstance(out, list) else []


# 一批文字加起来的上限（字符）。单个元素另有一万字符的截断：大列表页上不让几十 MB 经 CDP → 本进程 → 管道 → 运行器
ALL_TOTAL = 200000
ALL_TEXT_FN = r"""function (what, max, total) {
  var out = [], used = 0, cut = false;
  for (var i = 0; i < this.length && out.length < max && !cut; i++) {
    var e = this[i];
    if (!e || !e.isConnected) continue;
    var s = what === 'innerText' ? ('innerText' in e ? e.innerText : e.textContent) : e.textContent;
    s = String(s == null ? '' : s);
    if (s.length > 10000) s = s.slice(0, 10000) + '…（已截断，全长 ' + s.length + ' 字符）';
    if (used + s.length > total) { cut = true; break; }
    used += s.length;
    out.push(s);
  }
  return cut ? { list: out } : out;
}"""


def op_loc_read(cs, d):
    """locator 的一次读取（文本、属性、输入值、勾选、可见、启用）。除 visible 不等待，其余先等到元素出现。"""
    what = d.get("what")
    if what not in READS:
        raise LocatorError("page", "不认识的读取项：%s（可用：%s）" % (what, " / ".join(READS)))
    target = Target(d.get("selector"), d.get("label"))
    arg = d.get("arg")
    timeout = _timeout(d)
    deadline = _refs.time.time() + timeout
    while True:
        oid = _handle(cs, target)
        if oid:
            v = _read_on(cs, target, oid, what, arg)
            if v is not _GONE:
                return v
            if what == "visible":
                return False
        if what == "visible" and oid is None:
            return False
        if _poll(deadline) <= 0:
            raise LocatorError("not-found", "等了 %.0f 秒，没有找到 %s（选择器 %s）" % (
                timeout, target.label, target))


def op_option(cs, d):
    """selectOption({ index }) 的第一步：下拉框第 index 项的值。"""
    target = Target(d.get("selector"), d.get("label"))
    index = int(d.get("index"))
    v = _read_on(cs, target, _wait_one(cs, target, _timeout(d)), "optionValue", index)
    if v is _GONE:
        raise LocatorError("not-found", "%s 在读选项的前一刻不在页面上了" % target.label)
    return v


def op_url(cs, d):
    """page.url()。"""
    return _ab._cdp.eval_on(cs, "location.href", max_len=2000)


def op_title(cs, d):
    """page.title()。"""
    return _ab._cdp.eval_on(cs, "document.title || ''", max_len=1000)


# ---- 等 ----

def _state_ok(st, state):
    n, vis, en = st.get("n") or 0, st.get("vis") or 0, st.get("en") or 0
    if state == "attached":
        return n >= 1
    if state == "visible":
        return vis >= 1
    if state == "enabled":
        return en >= 1
    if state == "hidden":
        return n == 0 or vis == 0
    return n == 0           # detached


_STATE_TEXT = {"attached": "出现", "visible": "变成可见", "enabled": "变成启用",
               "hidden": "隐藏起来", "detached": "从页面上移除"}


def _wait_state(cs, target, state, strict, timeout):
    """等选择器到了某个状态。strict：一匹配到多个就报严格模式错（locator.waitFor 的口径）；
    不 strict 只看有没有任何一个到了（page.waitForSelector 的口径）。"""
    if state not in _STATES:
        raise LocatorError("page", "state 只认 %s（给了 %s）" % (" / ".join(_STATES), state))
    deadline = _refs.time.time() + timeout
    while True:
        st = stat(cs, target.selector)
        if strict and st["n"] > 1:
            raise LocatorError("strict", strict_text(target, st))
        if _state_ok(st, state):
            return None
        if _poll(deadline) <= 0:
            raise LocatorError("timeout", "等了 %.0f 秒，%s 一直没有%s（此刻匹配 %d 个，其中可见 %d 个、启用 %d 个）。"
                                           "别干等：先在脚本里 page.snapshot() 看页面现在什么样" % (
                                               timeout, target.label, _STATE_TEXT[state], st["n"], st["vis"], st["en"]))


def op_loc_wait(cs, d):
    """locator.waitFor({ state })：严格模式。"""
    state = str(d.get("state") or "visible")
    target = Target(d.get("selector"), d.get("label"))
    _wait_state(cs, target, state, True, _timeout(d))
    return None


def op_wait_selector(cs, d):
    """page.waitForSelector(sel, { state })：不严格，任何一个匹配到了就算。"""
    state = str(d.get("state") or "visible")
    target = Target(d.get("selector"), d.get("label"))
    _wait_state(cs, target, state, False, _timeout(d))
    return None


def op_wait_function(cs, d):
    """page.waitForFunction(fn, arg)：在主世界里轮询页面函数直到它返回真值，返回那个真值。
    基线只打一次、结束比对一次：轮询的每一次都走 _eval_armed（带着 createElement 标记）。"""
    expr = _fn_expression(d)
    _ab._ui("ai_browser_op", op="wait", text=_eval_line(d))
    timeout = _timeout(d)
    deadline = _refs.time.time() + timeout
    ctx = _ab._offscreen_begin(cs)
    err = hit = None
    while True:
        out, err = _ab._eval_armed(cs, expr, VALUE_MAX + 200)
        if err is not None:
            break
        hit = _loads(out) if out else None
        if hit:
            break
        if _poll(deadline) <= 0:
            break
    soft, det = _ab._offscreen_judge(cs, ctx, err)
    if err is not None:
        raise err
    if not hit:
        raise LocatorError("timeout", "等了 %.0f 秒，条件函数一直没有返回真值：%s" % (timeout, _eval_line(d)))
    return with_note(hit, soft, det)


def op_wait_url(cs, d):
    """page.waitForURL(url)：网址变成它，带 * 当通配。比较与轮询用 ai_browser_refs.wait_for。"""
    pat = str(d.get("url") or "")
    if not pat:
        raise LocatorError("page", "waitForURL 要给网址（带 * 当通配）")
    try:
        _refs.wait_for(cs, {"url": pat}, _timeout(d))
    except _refs.Timeout as e:
        raise LocatorError("timeout", str(e))
    return None


def op_wait_load(cs, d):
    """page.waitForLoadState(state)：load 等 readyState 到 complete，domcontentloaded 等它离开 loading。
    networkidle 不支持（这上面没有「网络空闲」的可靠判据），报出来别让脚本白等。"""
    state = str(d.get("state") or "load")
    if state not in ("load", "domcontentloaded"):
        raise LocatorError("page", "waitForLoadState 只认 load / domcontentloaded（networkidle 这里不支持）")
    deadline = _refs.time.time() + _timeout(d)
    while True:
        try:
            ready = str(_ab._cdp.eval_on(cs, "document.readyState", max_len=20)).strip()
        except Exception:
            ready = ""
        done = ready == "complete" if state == "load" else (ready != "" and ready != "loading")
        if done:
            return None
        if _poll(deadline) <= 0:
            raise LocatorError("timeout", "等了 %.0f 秒，页面一直没到 %s（readyState 是 %r）" % (
                _timeout(d), state, ready))


OPS = {"goto": _ab._goto, "url": op_url, "title": op_title,
       "page_eval": op_page_eval, "page_wait_function": op_wait_function,
       "page_wait_url": op_wait_url, "page_wait_load": op_wait_load,
       "page_wait_selector": op_wait_selector,
       "loc_count": op_loc_count, "loc_all": op_loc_all, "loc_read": op_loc_read,
       "loc_eval": op_loc_eval, "loc_wait": op_loc_wait, "loc_option": op_option}
