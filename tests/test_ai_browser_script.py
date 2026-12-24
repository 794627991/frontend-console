# -*- coding: utf-8 -*-
"""AI 浏览器脚本工具（browser_script）的单测：资产、定位引擎、动作的两条落点路径、脚本驱动、运行器。

钉住的行为：
1. vendor/playwright-injected 的三份文件与清单逐项相符，本机有上游包时重新解码能逐字节复现；注入表达式在
   node 的空上下文里建得起来、认得各种选择器写法
2. 定位引擎（ai_browser_locators）：每个世界注入一次、页面换文档后重放；严格模式；选择器写错归成 selector；
   落点每一轮按选择器现查；页内执行点一律套离屏检测
3. 动作落点是定位目标时与引用号走同一个引擎（ai_browser_refs.act），卡在哪一条原样带出来（ActError.reason）
4. 驱动（ai_browser_script.driver）：预算到点杀进程、步数超限、结果与失败现场、参数夹限、运行器的环境变量
   白名单与启动开关
5. 真 node 进程：协议跑通、同步死循环自己被打断、await 之后停不下来由预算杀、import() 被拒
6. 工具表、技能、引导段与后端的数字对得上；调用摘要里不放脚本原文
7. 隔离端到端（本机有 Electron 才跑）：从不显示的独立壳里一个真实网页视图——登记的三道校验、定位、可信输入、
   严格模式与遮挡的错误、引用号、失败现场，在真 Chromium 上各验一遍

前 6 类不连真实 CDP（沿用 test_ai_browser 的替身）。写盘只在测试沙箱里；起的 node / Electron 进程跑完即退。
"""
import base64
import hashlib
import io
import inspect
import itertools
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import types
from unittest import mock
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

sys.path.insert(0, '.')

import flask
import pytest

import src.harness.ai_browser as ab
import src.harness.ai_browser_locators as loc
import src.harness.ai_browser_refs as refs
import src.harness.devtools_cdp as cdp
import src.harness.mcp_server as mcp
from src.harness.ai_browser_script import driver
from src.harness.zcode_conn import find_node
from tests.test_ai_browser import env, _method  # noqa: E402,F401  env 是夹具
import conftest as _cf  # noqa: E402  测试可以落盘的根（与隔离闸门同一个口径）


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """本文件起真实的 node 子进程（运行器）：走 conftest 的隔离闸门自证沙箱在 .temp 内、不在 C 盘。"""
    yield


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSET = os.path.join(ROOT, "vendor", "playwright-injected")
CS = object()                  # 驱动交给每条动作的会话对象：断言它原样传到端点函数


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _node(args, stdin=None):
    node = find_node()
    if not node:
        pytest.skip("本机没有 Node.js")
    return subprocess.run([node] + args, input=stdin.decode("utf-8") if isinstance(stdin, bytes) else stdin,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, cwd=ROOT)


# ---------- 1. 资产 ----------

def _manifest():
    with open(os.path.join(ASSET, "manifest.json"), encoding="utf-8") as f:
        return json.load(f)


def _asset_problems(asset_dir):
    """资产目录与清单逐项核对，交回问题列表（空 = 通过）。能单独调，是为了拿弄坏的副本证明空结果是真的查过。"""
    out = []
    try:
        with open(os.path.join(asset_dir, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        names = set(os.listdir(asset_dir))
    except (OSError, ValueError) as e:
        return ["清单或目录读不出来：%s" % e]
    up, files = m.get("upstream") or {}, m.get("files") or {}
    if up.get("package") != "playwright-core" or not re.match(r"^\d+\.\d+\.\d+$", str(up.get("version"))):
        out.append("上游的包名或版本号不对")
    if up.get("license") != "Apache-2.0" or up.get("file") != "lib/generated/injectedScriptSource.js":
        out.append("上游的许可或来源文件不对")
    extra, missing = names - set(files) - {"manifest.json"}, set(files) - names
    if extra or missing:
        out.append("目录里的文件与清单不一致：多出 %r，缺少 %r" % (sorted(extra), sorted(missing)))
    blobs = {}
    for name, item in files.items():
        try:
            with open(os.path.join(asset_dir, name), "rb") as f:
                data = f.read()
        except OSError as e:
            out.append("%s 读不出来：%s" % (name, e))
            continue
        blobs[name] = data
        if b"\r" in data:                       # 仓库按 LF 存文本：带着 CRLF 入库会被换掉，哈希就对不上了
            out.append("%s 带 CRLF" % name)
        if len(data) != item.get("bytes"):
            out.append("%s 的大小 %d 与清单 %s 不符" % (name, len(data), item.get("bytes")))
        if _sha(data) != item.get("sha256"):
            out.append("%s 的 sha256 与清单不符" % name)
    lic = (files.get("LICENSE") or {})
    crlf = blobs.get("LICENSE", b"").replace(b"\n", b"\r\n")
    if _sha(crlf) != lic.get("upstream_sha256") or len(crlf) != lic.get("upstream_bytes"):
        out.append("LICENSE 换回 CRLF 后不是清单记的上游原样字节")
    marks = [str(x).strip() for x in (m.get("markers") or [])]
    script = blobs.get("injectedScript.js", b"").decode("ascii", "replace")
    for mark in marks:
        if mark not in script:
            out.append("注入脚本里找不到标记：%s" % mark)
    # 清单必须列全注入的建法所依赖的那几处结构：清单里少列一条，上面那句检查就少查一处
    for mark in loc.REQUIRED_MARKERS:
        if mark.strip() not in marks:
            out.append("清单漏了必需的标记：%s" % mark)
    if len(marks) < 10:
        out.append("清单里的标记太少：%d 条" % len(marks))
    if b"Apache License" not in blobs.get("LICENSE", b"") or not blobs.get("NOTICE"):
        out.append("LICENSE 不是 Apache-2.0 的原文，或 NOTICE 是空的")
    return out


def test_playwright_asset_matches_its_manifest():
    """三份文件的大小与 sha256 逐项对清单；目录里没有清单之外的散落文件；一律 LF；上游是哪个包的哪个版本。"""
    assert _asset_problems(ASSET) == []
    m = _manifest()
    assert set(m["files"]) == {"injectedScript.js", "LICENSE", "NOTICE"}
    assert set(mark.strip() for mark in m["markers"]) > set(loc.REQUIRED_MARKERS)    # 除了必需的，还多列了 aria 快照那条


def test_asset_check_reports_every_way_a_copy_can_be_wrong(tmp_path):
    """空结果要能报：拷一份到沙箱，逐个弄坏一处，校验必须把那一处报出来。原样的副本先过一遍——对照不是恒红。"""
    import shutil
    assert any(_cf._under(r, str(tmp_path)) for r in _cf.allowed_temp_roots()), tmp_path   # 要写盘：先自证落点
    copy = os.path.join(str(tmp_path), "playwright-injected")
    shutil.copytree(ASSET, copy)
    assert _asset_problems(copy) == []
    m = _manifest()
    names = ("injectedScript.js", "NOTICE", "manifest.json")
    orig = {}
    for n in names:
        with open(os.path.join(copy, n), "rb") as f:
            orig[n] = f.read()

    def put(n, data):
        with open(os.path.join(copy, n), "wb") as f:
            f.write(data)

    def damaged(n, data, expect):
        """换成弄坏的内容 → 查到那一处 → 还原 → 又是干净的。"""
        put(n, data)
        try:
            got = _asset_problems(copy)
        finally:
            put(n, orig[n])
        assert any(expect in x for x in got), (expect, got)
        assert _asset_problems(copy) == []

    js = orig["injectedScript.js"]
    damaged("injectedScript.js", js[:-1] + b" ", "injectedScript.js 的 sha256 与清单不符")
    damaged("injectedScript.js", js[:100] + b"\r\n" + js[102:], "injectedScript.js 带 CRLF")
    damaged("NOTICE", orig["NOTICE"] + b"x", "NOTICE 的大小 %d 与清单 %d 不符" % (
        len(orig["NOTICE"]) + 1, len(orig["NOTICE"])))
    raw = orig["manifest.json"].decode("utf-8")
    for old, new, expect in (
            ('"version": "%s"' % m["upstream"]["version"], '"version": "latest"', "版本号不对"),
            ('"upstream_sha256": "%s"' % m["files"]["LICENSE"]["upstream_sha256"],
             '"upstream_sha256": "%s"' % ("0" * 64), "LICENSE 换回 CRLF 后不是清单记的上游原样字节"),
            ('"%s",' % m["markers"][2], "", "清单漏了必需的标记：" + m["markers"][2].strip())):
        assert old in raw, old
        damaged("manifest.json", raw.replace(old, new).encode("utf-8"), expect)
    # 上游换了方法名：即使哈希那一关被放过，标记这一关也要报
    renamed = js.replace(b"parseSelector(selector) {", b"parseSelector_x(selector) {")
    assert renamed != js
    damaged("injectedScript.js", renamed, "注入脚本里找不到标记：parseSelector(selector) {")
    with open(os.path.join(copy, "stray.txt"), "w", encoding="utf-8") as f:
        f.write("散落文件")
    try:
        assert any("多出 ['stray.txt']" in x for x in _asset_problems(copy))
    finally:
        os.remove(os.path.join(copy, "stray.txt"))
    assert _asset_problems(copy) == []

def test_playwright_asset_is_the_decoded_upstream_and_parses():
    """注入脚本是纯 ASCII、node 能解析、清单里的标记都在（标记没了说明上游换了结构，注入建法要跟着看）。"""
    m = _manifest()
    with open(os.path.join(ASSET, "injectedScript.js"), "rb") as f:
        data = f.read()
    assert data.isascii() and len(m["markers"]) >= 10
    text = data.decode("ascii")
    for mark in m["markers"]:
        assert mark in text, mark
    assert "sourceMappingURL" not in text[-300:]
    r = _node(["--check", os.path.join(ASSET, "injectedScript.js")])
    assert r.returncode == 0, r.stderr


def _upstream_file(name):
    """本机的 playwright-core 包里的一个文件（FC_PLAYWRIGHT_CORE 指向包目录或解出来的目录，或仓库的
    node_modules）。没有返回 None，调用方如实跳过。"""
    for root in (os.environ.get("FC_PLAYWRIGHT_CORE") or "",
                 os.path.join(ROOT, "node_modules", "playwright-core")):
        if root and os.path.isdir(root):
            for rel in (os.path.join("lib", "generated", name), name):
                p = os.path.join(root, rel)
                if os.path.isfile(p):
                    return p
    return None


# 与清单 extract 一节同一个做法：切出 const source = 后面的字符串字面量，在空上下文里只求这一个字面量
_DECODE_JS = r"""
const fs = require('fs'), vm = require('vm');
const raw = fs.readFileSync(process.argv[1], 'utf8');
const m = /const source\s*=\s*/.exec(raw);
const start = m.index + m[0].length, quote = raw[start];
let escaped = false, end = -1;
for (let i = start + 1; i < raw.length; i++) {
  const c = raw[i];
  if (escaped) { escaped = false; continue; }
  if (c === '\\') { escaped = true; continue; }
  if (c === quote) { end = i + 1; break; }
}
process.stdout.write(vm.runInNewContext(raw.slice(start, end), Object.create(null), { timeout: 1000 }));
"""


def test_playwright_asset_redecodes_from_the_local_upstream_package():
    """本机有上游包时：上游文件的哈希对清单，版本号对得上，重新解码一遍与仓库里的注入脚本逐字节相同。"""
    src = _upstream_file("injectedScriptSource.js")
    if not src:
        pytest.skip("本机没有 playwright-core 包（设 FC_PLAYWRIGHT_CORE 指向它可启用）")
    up = _manifest()["upstream"]
    with open(src, "rb") as f:
        raw = f.read()
    assert len(raw) == up["file_bytes"] and _sha(raw) == up["file_sha256"]
    r = _node(["-e", _DECODE_JS, src])
    assert r.returncode == 0, r.stderr
    with open(os.path.join(ASSET, "injectedScript.js"), "rb") as f:
        assert f.read() == r.stdout.encode("utf-8")
    d = os.path.dirname(src)
    while not os.path.isfile(os.path.join(d, "package.json")) and os.path.dirname(d) != d:
        d = os.path.dirname(d)
    with open(os.path.join(d, "package.json"), encoding="utf-8") as f:
        pkg = json.load(f)
    assert (pkg["name"], pkg["version"], pkg["license"]) == (up["package"], up["version"], up["license"])


_BUILD_JS = r"""
const vm = require('vm'), fs = require('fs');
const expr = fs.readFileSync(0, 'utf8');
const ctx = vm.createContext(Object.create(null));
// 空上下文里没有 DOM：注入脚本的构造函数一上来就挂事件监听、建 MutationObserver，给它几个空壳；
// 再摆一份最小的文档（认得 * / #id / 标签 / [属性] / [属性="值"] 几种查询），薄壳的 pick / stat / all 才有东西可查
ctx.addEventListener = function () {}; ctx.removeEventListener = function () {};
ctx.dispatchEvent = function () { return true; };
ctx.MutationObserver = function () { this.observe = function () {}; this.disconnect = function () {}; };
ctx.ShadowRoot = function () {};
ctx.getComputedStyle = function () { return { visibility: 'visible' }; };
function node(id, tag, attrs) {
  return { nodeType: 1, nodeName: tag, tagName: tag, id: id, isConnected: true,
           getAttribute: function (n) { return (attrs || {})[n] || null; },
           getBoundingClientRect: function () { return { width: 100, height: 20 }; },
           matches: function () { return false; }, getRootNode: function () { return null; },
           innerText: '', textContent: '' };
}
const nodes = [node('a', 'INPUT', { placeholder: '请输入' }), node('b', 'BUTTON'), node('', 'BUTTON')];
function simple(s) {
  const id = /^#([\w-]+)$/.exec(s), attr = /^\[(\w+)="(.*)"\]$/.exec(s), has = /^\[(\w+)\]$/.exec(s);
  if (s === '*') return nodes.slice();
  if (id) return nodes.filter(n => n.id === id[1]);
  if (attr) return nodes.filter(n => n.getAttribute(attr[1]) === attr[2]);
  if (has) return nodes.filter(n => n.getAttribute(has[1]) !== null);
  return nodes.filter(n => n.tagName === s.toUpperCase());
}
ctx.document = { nodeType: 9, querySelectorAll: simple, contains: function (n) { return nodes.indexOf(n) >= 0; },
                 querySelector: function (s) { return simple(s)[0] || null; } };
ctx.__fcRefs = { e7: nodes[0] };
const out = {};
try {
  out.built = vm.runInContext(expr, ctx, { timeout: 5000 });
  const L = ctx.__fcLoc, pw = L.pw, ok = [], bad = [];
  for (const s of ['css=button', '#a.b[c=d]', 'text=登录', 'text="登录"s', 'role=button[name="登录"i]',
                   'role=checkbox[checked=true]', 'internal:role=link', 'id=main', 'data-testid=x', 'xpath=//div',
                   'div >> nth=0', 'li >> visible=true', 'a >> internal:has-text="更多"i', 'ref=e12', 'label=用户名',
                   'placeholder=搜索', 'internal:attr=[placeholder="搜索"i]', 'internal:label="用户名"i',
                   'internal:testid=[data-testid="x"s]', 'button:hover', '[aria-label="x"] >> span', 'e12 >> nth=1']) {
    try { pw.parseSelector(s); ok.push(s); } catch (e) { bad.push(s + ' → ' + String(e.message).split('\n')[0]); }
  }
  out.ok = ok; out.bad = bad;
  out.text = [L.text('登录'), L.text("'精确'"), L.text('"登录"')];
  out.attr = [L.attr('搜索'), L.attr("'精确'"), L.attr('a"b\\c')];
  out.glue = { pick: L.pick('css=#a') === nodes[0], miss: L.pick('css=#zzz'), strict: L.pick('css=button'),
               stat: L.stat('css=#a'), all: L.all('css=button').length,
               placeholder: L.pick('placeholder="请输入"') === nodes[0], ref: L.pick('ref=e7') === nodes[0],
               refGone: L.pick('ref=e404') };
} catch (e) { out.error = String(e && e.message).split('\n')[0]; }
process.stdout.write(JSON.stringify(out));
"""


def test_inject_expression_really_builds_in_an_empty_context():
    """在 node 的空上下文里真建一遍：引擎认得各种选择器写法（含自定义的 ref= / label= / placeholder=）；
    薄壳的 text / attr 把等号后面的原文翻成引号体（单引号是精确匹配，其余是子串匹配不分大小写）。"""
    r = _node(["-e", _BUILD_JS], stdin=loc.inject_expression().encode("utf-8"))
    assert r.returncode == 0, r.stderr[-800:]
    got = json.loads(r.stdout)
    assert got["built"] == "1" and "error" not in got, got
    assert got["bad"] == [], got["bad"]
    assert len(got["ok"]) == 22
    assert got["text"] == ['"登录"i', '"精确"s', '"登录"i']
    assert got["attr"] == ['"搜索"i', '"精确"s', '"a\\"b\\\\c"i']


def test_the_glue_and_the_custom_engines_query_with_a_root():
    """薄壳的 pick / stat / all 把文档当查询的根交给注入脚本，占位符与引用号引擎把根接着传下去，三种结局
    （一个、没有、多个）与状态表都来自查到的元素。少传根的话注入脚本一进来就抛——真页面上整次落点失败，
    而假 CDP 的用例走不到这一行。变异对照：把薄壳的根拿掉，同一个查询必须抛。"""
    expr = loc.inject_expression()
    good = json.loads(_node(["-e", _BUILD_JS], stdin=expr.encode("utf-8")).stdout)
    assert good.get("built") == "1" and "error" not in good, good
    assert good["glue"] == {
        "pick": True, "miss": {"__fcMiss": 1},
        "strict": {"__fcStrict": {"n": 2, "sample": ['<button#b>', "<button>"]}},
        "stat": {"n": 1, "vis": 1, "en": 1, "sample": ['<input#a "请输入">']},
        "all": 2, "placeholder": True, "ref": True, "refGone": {"__fcMiss": 1}}, good["glue"]
    needle = "pw.querySelectorAll(pw.parseSelector(sel), document)"
    assert expr.count(needle) == 1
    mutated = expr.replace(needle, "pw.querySelectorAll(pw.parseSelector(sel))")
    bad = json.loads(_node(["-e", _BUILD_JS], stdin=mutated.encode("utf-8")).stdout)
    assert "reading 'querySelectorAll'" in bad.get("error", ""), bad


# ---------- 2. 注入与定位引擎（假 CDP） ----------

_INJECT_HEAD = "(function () {\n  var G = globalThis;\n  if (G.__fcPw"
_GLUE_RE = re.compile(r"return L\.(\w+)\((.*)\);\}\)\(\)$", re.S)


class LocPage:
    """隔离世界里的薄壳与节点上函数的桩。matches：选择器 → 此刻匹配几个；stat：选择器 → 状态表；
    reads：(句柄, 读取项) → 值或异常；detached：可操作性检查头几轮报「节点没了」；
    answers：页面表达式 → 回值（离屏检测的三段脚本默认「成功、无问题」）；
    all_text：一批文字的页面函数交回的东西（默认整批都带得回来）。"""

    def __init__(self, e):
        self.e = e
        self.matches, self.stat, self.reads, self.bad, self.answers = {}, {}, {}, set(), {}
        self.engine, self.injected, self.glue_calls, self.node_calls = True, 0, [], []
        self.world_ids = itertools.count(100)
        self.all_text = ["一", "二"]
        self.detached, self.probe = 0, {"actionable": True, "x": 10.0, "y": 20.0, "rect": [0, 15, 20, 10]}
        self.sample = ['<button "#a"> "登录">']
        self.js(**{ab._DOM_STATE_INIT_JS: "1", ab._DOM_SNAPSHOT_JS: "1",
                   ab._DOM_OFFSCREEN_JS: json.dumps({"bad": [], "warn": []})})
        e.replies["Page.createIsolatedWorld"] = lambda p: {"executionContextId": next(self.world_ids)}
        e.replies["Runtime.evaluate"] = self.evaluate
        e.replies["Runtime.callFunctionOn"] = self.on_node

    def js(self, **by_expr):
        """页面表达式 → 回值。包装版（套了 createElement 标记的）一并登记。"""
        for k, v in by_expr.items():
            self.answers[k] = v
            if k not in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS, ab._DOM_OFFSCREEN_JS):
                self.answers.setdefault(ab._arm(k), v)

    def evaluate(self, p):
        expr = str(p.get("expression", ""))
        if expr.startswith(_INJECT_HEAD):
            self.injected += 1
            return {"result": {"value": "0" if not self.engine else "1"}}
        if "globalThis.__fcLoc" in expr and "return L." in expr:
            return self.glue(expr)
        if "__fcKeys" in expr:
            return {"result": {"value": ["Shift"]}}
        v = self.answers.get(expr)
        if isinstance(v, Exception):
            raise v
        return {"result": {"value": v}} if v is not None else {"result": {"value": None}}

    def glue(self, expr):
        if not self.engine:
            return {"exceptionDetails": {"exception": {"description": "Error: __fcNoEngine"}}}
        fn, raw = _GLUE_RE.search(expr).group(1, 2)
        sel = json.loads("[" + raw + "]")[0]
        self.glue_calls.append((fn, sel))
        if sel in self.bad:
            return {"exceptionDetails": {"exception": {"description":
                'Error: Error while parsing selector "%s" >> Unknown engine "foo"' % sel}}}
        n = self.matches.get(sel, 0)
        if fn == "pick":
            if n == 1:
                return {"result": {"type": "object", "subtype": "node", "objectId": "N:" + sel}}
            return {"result": {"type": "object", "objectId": "MISS" if n == 0 else "STRICT:%d" % n}}
        if fn == "stat":
            return {"result": {"value": dict({"n": n, "vis": 0, "en": 0, "sample": []}, **self.stat.get(sel, {}))}}
        if fn == "all":
            return {"result": {"type": "object", "subtype": "array", "objectId": "ARR:" + sel}}
        raise AssertionError("薄壳上没有这个方法：" + fn)

    def on_node(self, p):
        oid, fn = p["objectId"], p["functionDeclaration"].strip()
        args = [a.get("value") for a in p.get("arguments", [])]
        self.node_calls.append((oid, fn[:32], args))
        if oid.startswith("STRICT:"):
            n = int(oid[7:])
            return {"result": {"value": {"n": n, "sample": self.sample * min(n, 5)}}}
        if oid == "MISS":
            return {"result": {"value": None}}
        if fn.startswith("function (what, arg)"):                    # READ_FN
            v = self.reads.get((oid, args[0]), "read:" + str(args[0]))
            if isinstance(v, Exception):
                raise v
            return {"result": {"value": v}}
        if fn.startswith("function (what, max, total)"):            # ALL_TEXT_FN
            return {"result": {"value": self.all_text}}
        if fn.startswith("function (fnSrc, argJson, maxLen)"):       # EVAL_ON_FN
            return {"result": {"value": json.dumps({"on": oid, "arg": args[1]})}}
        if fn.startswith("function (o)"):                            # PROBE_FN
            if self.detached > 0:
                self.detached -= 1
                raise cdp.CdpError("Could not find object with given id")
            return {"result": {"value": dict(self.probe)}}
        return {"result": {"value": True}}                           # 聚焦、勾选状态……

    def ops(self):
        return [i for _t, i in self.e.sent if i.get("action") == "ai_browser_op"]


@pytest.fixture
def page(env):
    """定位引擎的页面桩 + 一个常驻会话。每个用例的引擎状态从零起步。"""
    ab._live_close()
    loc._injected["ctx"] = None
    p = LocPage(env)
    p.cs = ab._cdp.CdpLive(9222, "T1", on_event=ab._on_evt)
    return p


def test_inject_expression_builds_the_engine_once_per_world(page):
    """第一次用到时注入，之后复用；页面换文档（隔离世界重建）后跟着重放一次；建不起来报 page 错。"""
    expr = loc.inject_expression()
    assert expr.startswith("(function () {\n  var G = globalThis;\n  if (G.__fcPw && G.__fcLoc) return '1';\n  var module")
    assert "new (module.exports.InjectedScript())(G, {" in expr and "G.__fcLoc = (" in expr
    with open(os.path.join(ASSET, "injectedScript.js"), encoding="utf-8") as f:
        assert f.read() in expr                                      # 原文整段拼接，不走 % 格式化
    t = page.cs
    assert loc._ensure(t) == 100 and page.injected == 1
    assert loc._ensure(t) == 100 and page.injected == 1              # 同一个世界不重放
    refs.reset()                                                    # 换页面了：世界重建
    assert loc._ensure(t) == 101 and page.injected == 2
    opts = json.loads(re.search(r"\(G, (\{.*?\})\);\n  G\.", expr, re.S).group(1))
    assert opts["browserName"] == "chromium" and opts["testIdAttributeName"] == "data-testid"
    assert opts["customEngines"] == [{"name": n, "source": s} for n, s in loc._CUSTOM_ENGINES]
    page.engine = False
    refs.reset()
    with pytest.raises(loc.LocatorError) as e:
        loc._ensure(t)
    assert e.value.code == "page" and "没能在页面里建起来" in str(e.value)


def test_engine_queries_run_in_the_isolated_world(page):
    """注入与每次查询都带着隔离世界的上下文号（页面自己的脚本看不到那一份）；注入脚本读不到时一条选择器
    都解析不了，报 asset 而不是崩。"""
    page.matches["#a"] = 1
    loc.stat(page.cs, "#a")
    evals = [p for m, p, _ in page.e.calls if m == "Runtime.evaluate"]
    assert [p["contextId"] for p in evals] == [100, 100]
    assert evals[0]["returnByValue"] is False and evals[0]["awaitPromise"] is True
    assert "return L.stat(" in evals[1]["expression"] and "globalThis.__fcLoc" in evals[1]["expression"]
    page.e.calls.clear()
    loc._injected["ctx"] = None                                     # 新的世界：要重新注入
    loc._source_cache["key"] = None
    gone = os.path.join(ROOT, "vendor", "playwright-injected", "not-there.js")
    with pytest.raises(loc.LocatorError) as e:
        with mock.patch.object(loc, "_asset_path", lambda: gone):
            loc.stat(page.cs, "#a")
    assert e.value.code == "asset" and "读不到 Playwright 注入脚本" in str(e.value)
    assert page.e.calls == []                                       # 没有引擎就不去页面里查


def test_parse_errors_are_classified_as_selector_errors(page):
    """写法不对 → selector（文案带上是哪个选择器）；引擎不在那次不算写法错。"""
    page.bad.add("foo=")
    with pytest.raises(loc.LocatorError) as e:
        loc.stat(page.cs, "foo=")
    assert e.value.code == "selector" and "选择器写法不对：foo=" in str(e.value)
    assert "Unknown engine" in str(e.value)
    assert isinstance(e.value, Exception)


def test_target_find_returns_the_one_match_none_or_a_strict_error(page):
    page.matches.update({"#a": 1, "#b": 0, "#c": 3})
    assert loc.Target("#a").find(page.cs) == "N:#a"
    assert loc.Target("#b").find(page.cs) is None
    with pytest.raises(loc.LocatorError) as e:
        loc.Target("#c", "按钮「c」").find(page.cs)
    assert e.value.code == "strict"
    assert "选择器 #c 匹配到 3 个元素（前几个：" in str(e.value)
    assert ".first() / .nth(i)" in str(e.value) and "page.snapshot()" in str(e.value)
    page.e.replies["Runtime.evaluate"] = lambda p: {"result": {}}
    with pytest.raises(loc.LocatorError) as e2:
        loc.Target("#a").find(page.cs)
    assert e2.value.code == "page" and "没有交回可用的句柄" in str(e2.value)
    assert loc.Target("#a").label == "#a" and loc.Target("#a", "x" * 100).label == "x" * 80


def test_engine_missing_in_a_fresh_world_is_reinjected_once(page):
    """世界被页面重建过（世界里还没有引擎）：放进去重来一次；两次都不在如实报 page。"""
    real_glue, calls = page.glue, []

    def flaky(expr):
        calls.append(1)
        if len(calls) == 1:
            return {"exceptionDetails": {"exception": {"description": "Error: __fcNoEngine"}}}
        return real_glue(expr)
    page.glue = flaky
    loc._injected["ctx"] = 0
    assert loc.Target("#a").find(page.cs) is None
    assert page.injected == 2 and len(calls) == 2                   # 放进去、发现不在、再放一次
    page.glue = lambda expr: {"exceptionDetails": {"exception": {"description": "Error: __fcNoEngine"}}}
    with pytest.raises(loc.LocatorError) as e:
        loc.Target("#a").find(page.cs)
    assert e.value.code == "page" and "放了两次都不在" in str(e.value)


def test_locator_reads_wait_and_count(page):
    page.matches.update({"#a": 1, "li": 2})
    page.stat["li"] = {"n": 2, "vis": 1, "en": 1}
    page.reads[("N:#a", "textContent")] = " 你好 "
    page.reads[("N:#a", "getAttribute")] = "https://x.test/"
    page.reads[("N:#a", "inputValue")] = {"err": "这个元素不是输入框（是 <button>），读不了输入值"}
    t = page.cs
    assert loc.op_loc_count(t, {"selector": "li"}) == 2              # 不等待、不严格
    assert loc.op_loc_count(t, {"selector": "#none"}) == 0
    assert loc.op_loc_read(t, {"selector": "#a", "what": "textContent"}) == " 你好 "
    assert loc.op_loc_read(t, {"selector": "#a", "what": "getAttribute", "arg": "href"}) == "https://x.test/"
    with pytest.raises(loc.LocatorError) as e:
        loc.op_loc_read(t, {"selector": "#a", "what": "inputValue"})
    assert e.value.code == "page" and "读不了输入值" in str(e.value)
    assert loc.op_loc_read(t, {"selector": "#none", "what": "visible"}) is False       # 不等待：看不见就是 false
    with pytest.raises(loc.LocatorError) as e2:
        loc.op_loc_read(t, {"selector": "#none", "what": "textContent", "timeout": 0.1})
    assert e2.value.code == "not-found" and "等了 0 秒" in str(e2.value)
    with pytest.raises(loc.LocatorError) as e3:
        loc.op_loc_read(t, {"selector": "#a", "what": "bogus"})
    assert e3.value.code == "page" and "不认识的读取项" in str(e3.value)
    # 读取的前一刻节点没了（页面换了文档）：按「还没来」重找，到点报没找到
    page.e.replies["Runtime.callFunctionOn"] = lambda p: (
        {"result": {"value": {"gone": 1}}} if p["functionDeclaration"].startswith("function (what, arg)")
        else page.on_node(p))
    with pytest.raises(loc.LocatorError) as e4:
        loc.op_loc_read(t, {"selector": "#a", "what": "textContent", "timeout": 0.1})
    assert e4.value.code == "not-found"
    page.e.replies["Runtime.callFunctionOn"] = page.on_node
    # selectOption({ index }) 的第一步：读第 index 项的值
    page.reads[("N:#a", "optionValue")] = "opt-2"
    assert loc.op_option(t, {"selector": "#a", "index": 2}) == "opt-2"


def test_locator_wait_is_strict_and_page_wait_selector_is_not(page):
    page.matches["li"] = 2
    page.stat["li"] = {"n": 2, "vis": 1, "en": 1}
    t = page.cs
    with pytest.raises(loc.LocatorError) as e:                      # locator.waitFor：匹配到多个立刻报
        loc.op_loc_wait(t, {"selector": "li", "state": "visible", "timeout": 0.2})
    assert e.value.code == "strict"
    assert loc.op_wait_selector(t, {"selector": "li", "state": "visible"}) is None
    assert loc.op_wait_selector(t, {"selector": "#none", "state": "hidden"}) is None
    assert loc.op_wait_selector(t, {"selector": "li", "state": "attached"}) is None
    page.stat["li"] = {"n": 2, "vis": 1, "en": 0}
    with pytest.raises(loc.LocatorError) as e2:
        loc.op_wait_selector(t, {"selector": "li", "state": "enabled", "timeout": 0.1})
    assert e2.value.code == "timeout"
    assert "一直没有变成启用（此刻匹配 2 个，其中可见 1 个、启用 0 个）" in str(e2.value)
    with pytest.raises(loc.LocatorError) as e3:
        loc.op_wait_selector(t, {"selector": "li", "state": "networkidle"})
    assert e3.value.code == "page" and "state 只认" in str(e3.value)


def test_all_text_contents_reads_every_match_without_strict_mode(page):
    page.matches["li"] = 2
    out = loc.op_loc_all(page.cs, {"selector": "li", "what": "innerText"})
    assert out == ["一", "二"] and type(out) is list              # 整批带得回来：就是列表本身，没有提示
    with pytest.raises(loc.LocatorError) as e:
        loc.op_loc_all(page.cs, {"selector": "li", "what": "html"})
    assert e.value.code == "page"
    page.all_text = {"list": ["一"]}                                  # 页面函数说：到上限了，只带回前一部分
    cut = loc.op_loc_all(page.cs, {"selector": "li", "what": "innerText"})
    assert isinstance(cut, loc.WithNote) and cut.value == ["一"]
    assert "合计超过了 %d 个字符的上限，只带回前 1 个匹配的" % loc.ALL_TOTAL in cut.note
    assert page.node_calls[-1][2] == ["innerText", loc.ALL_MAX, loc.ALL_TOTAL]


# 在 node 里真跑 ALL_TEXT_FN：this 是元素数组
_ALL_JS = r"""
const FN = (%s);
const el = (t) => ({ isConnected: true, textContent: t, innerText: t });
const rows = [el('a'.repeat(30)), el('b'.repeat(30)), el('c'.repeat(30))];
const out = { plain: FN.call(rows, 'textContent', 5000, 200000),
  cut: FN.call(rows, 'textContent', 5000, 75),
  one: FN.call(rows, 'innerText', 1, 200000),
  long: FN.call([el('x'.repeat(12000))], 'textContent', 5000, 200000),
  gone: FN.call([null, { isConnected: false }, el('ok')], 'textContent', 5000, 200000) };
process.stdout.write(JSON.stringify(out));
"""


def test_all_text_function_stops_at_the_total_limit():
    """一批文字加起来有上限：到了就停下、告诉后端「只带回了一部分」，后端给脚本列表、给模型一句提示；
    单个元素过长的截断、已离开文档的跳过。假 CDP 的用例只看得到交下去的参数，所以放在 node 里真跑。
    变异对照：总量那道判断拿掉，同一批越过了上限还当成整批交回。"""
    def run(src):
        r = _node(["-e", _ALL_JS % src])
        assert r.returncode == 0, r.stderr[-600:]
        return json.loads(r.stdout)

    a, b = "a" * 30, "b" * 30
    out = run(loc.ALL_TEXT_FN)
    assert out["plain"] == [a, b, "c" * 30]                          # 没到上限：就是整批
    assert out["cut"] == {"list": [a, b]}                            # 第三项放不下了：停下并说明
    assert out["one"] == [a] and type(out["one"]) is list            # 个数上限到了不算截断
    assert out["long"] == ["x" * 10000 + "…（已截断，全长 12000 字符）"]
    assert out["gone"] == ["ok"]
    needle = "if (used + s.length > total) { cut = true; break; }"
    assert loc.ALL_TEXT_FN.count(needle) == 1
    bad = run(loc.ALL_TEXT_FN.replace(needle, "if (false) { cut = true; break; }"))
    assert bad["cut"] == [a, b, "c" * 30]


def test_a_page_function_argument_has_a_size_limit(page, monkeypatch):
    """页面函数的参数有上限：脚本把整页数据攒成对象传进来时报参数错（脚本接得住），不发给页面；
    上限以内的照传，page.evaluate 与 locator.evaluate 同一个上限。"""
    monkeypatch.setattr(loc, "ARG_MAX", 1000)
    assert '(o) => o.n)({"n": 1})' in loc._fn_expression({"fn": "(o) => o.n", "arg": {"n": 1}})
    assert len(loc._arg_json("x" * 998)) == 1000                        # 正好到上限：放行
    big = "x" * 1000
    for d in ({"fn": "(o) => o.n", "arg": big}, {"fn": "(o) => o.n", "arg": {"rows": [big]}}):
        with pytest.raises(loc.LocatorError) as e:
            loc._fn_expression(d)
        assert e.value.code == "argument" and "evaluate 的参数太大了（%d 个字符，上限 1000）" % len(json.dumps(d["arg"])) in str(e.value)
        assert driver._classify(e.value, 2, "page_eval")["code"] == "argument"
    page.matches["li"] = 1
    for go in (lambda: loc.op_loc_eval(page.cs, {"selector": "li", "fn": "el => 1", "arg": big}),
               lambda: loc.op_page_eval(page.cs, {"fn": "(o) => o.n", "arg": big})):
        n = len(page.e.calls)
        with pytest.raises(loc.LocatorError) as e:                      # 定位器上的 evaluate 同一个上限
            go()
        assert e.value.code == "argument" and len(page.e.calls) == n     # 没碰页面（连离屏基线都没打）


def test_locator_evaluate_without_a_function_is_an_argument_error_before_touching_the_page(page):
    """locator.evaluate 没给函数：先报这个好修的参数错，不去页面上找元素。"""
    page.matches["li"] = 1
    n = len(page.e.calls)
    for d in ({"selector": "li"}, {"selector": "li", "fn": "  "}):
        with pytest.raises(loc.LocatorError) as e:
            loc.op_loc_eval(page.cs, d)
        assert e.value.code == "page" and "evaluate 要给一个函数" in str(e.value)
    assert len(page.e.calls) == n and page.ops() == []


def test_wait_function_polls_with_one_baseline(page):
    """轮询到真值为止，交回那个真值；基线只打一次；一直不成立报 timeout。"""
    expr = loc._fn_expression({"fn": "() => window.ready", "arg": None})
    page.js(**{expr: "false", ab._arm(expr): "false"})            # 一直是假（到点报超时）
    real = page.evaluate
    hits = iter(["false", "0", '{"ok": true}'])

    def evaluate(p):
        if p.get("expression") in (expr, ab._arm(expr)):
            return {"result": {"value": next(hits, "false")}}     # 第三次才给真值，之后一直是假
        return real(p)
    page.e.replies["Runtime.evaluate"] = evaluate
    r = loc.op_wait_function(page.cs, {"fn": "() => window.ready", "timeout": 2})
    assert r == {"ok": True} and len(list(hits)) == 0
    baselines = [1 for m, p, _t in page.e.calls if m == "Runtime.evaluate"
                 and p["expression"] == ab._DOM_STATE_INIT_JS]
    assert len(baselines) == 1
    polls = [1 for m, p, _t in page.e.calls if m == "Runtime.evaluate"
             and p["expression"] in (expr, ab._arm(expr))]
    assert len(polls) == 3                                        # 轮询了三次才命中
    page.e.calls.clear()
    with pytest.raises(loc.LocatorError) as e:
        loc.op_wait_function(page.cs, {"fn": "() => window.ready", "timeout": 0.3})
    assert e.value.code == "timeout" and "条件函数一直没有返回真值：() => window.ready" in str(e.value)


def test_wait_function_that_hides_an_element_is_stopped_by_the_offscreen_check(page):
    """page.waitForFunction 的条件函数里把已有元素挪出视口：等到了真值也要被离屏比对拦下，报 offscreen——
    「等到了」不等于「没问题」；新建的不可见元素只记一句提示，值照给。
    基线在轮询之前、比对在轮询之后（走真实的判定：页面桩交回的 bad / warn 各是什么就判成什么）。
    变异对照：结束时的比对不做了，同一个条件函数就「等到了」。"""
    hide = "() => { document.querySelector('#x').style.left = '-9999px'; return true; }"
    expr = loc._fn_expression({"fn": hide, "arg": None})
    page.js(**{expr: "true"})
    page.js(**{ab._DOM_OFFSCREEN_JS: json.dumps({"bad": [{"tag": "div", "cls": "x", "why": "挪出视口",
                                                           "x": -9999, "y": 0, "w": 10, "h": 10}], "warn": []})})
    with pytest.raises(ab.OffscreenError) as e:
        loc.op_wait_function(page.cs, {"fn": hide, "timeout": 1})
    assert "<div class=x> 挪出视口" in str(e.value)
    assert driver._classify(e.value, 1, "page_wait_function")["code"] == "offscreen"
    sent = [p["expression"] for m, p, _t in page.e.calls if m == "Runtime.evaluate"]
    assert sent[0] == ab._DOM_STATE_INIT_JS and sent[1] == ab._DOM_SNAPSHOT_JS    # 基线在前
    assert ab._arm(expr) in sent and sent.index(ab._arm(expr)) < sent.index(ab._DOM_OFFSCREEN_JS)
    page.e.calls.clear()
    page.js(**{ab._DOM_OFFSCREEN_JS: json.dumps({"bad": [], "warn": [{"tag": "div", "cls": "new", "why": "display:none",
                                                                      "x": 0, "y": 0, "w": 1, "h": 1}]})})
    r = loc.op_wait_function(page.cs, {"fn": hide, "timeout": 1})
    assert isinstance(r, loc.WithNote) and r.value is True and "注意：本次新建的元素中这些不可见" in r.note
    # 对照：结束时的比对换成「没问题」——同一个条件函数等到真值就回来了
    page.js(**{ab._DOM_OFFSCREEN_JS: json.dumps({"bad": [{"tag": "div", "cls": "x", "why": "挪出视口",
                                                           "x": -9999, "y": 0, "w": 10, "h": 10}], "warn": []})})
    with mock.patch.object(ab, "_offscreen_judge", lambda cs, ctx, err: ("", "")):
        assert loc.op_wait_function(page.cs, {"fn": hide, "timeout": 1}) is True


# ---------- 3. 动作的两条落点路径 ----------

def test_click_with_a_target_goes_through_the_engine_and_sends_real_input(page):
    page.matches["#a"] = 1
    r = ab._click.__wrapped__(page.cs, {"ref": loc.Target("#a", "按钮「a」"), "button": "right", "timeout": 7})
    ev = [p for m, p, _ in page.e.calls if m == "Input.dispatchMouseEvent"]
    assert [p["type"] for p in ev] == ["mouseMoved", "mousePressed", "mouseReleased"]
    assert ev[1]["button"] == ev[2]["button"] == "right" and all((p["x"], p["y"]) == (10.0, 20.0) for p in ev)
    assert r["label"] == "按钮「a」" and "已点击 按钮「a」" in r["text"]
    assert ab._live["last_ref"] is not None and ab._live["last_ref"].label == "按钮「a」"
    assert [c for c in page.node_calls if c[1].startswith("function (o)")][0][0] == "N:#a"
    assert [c for c in page.glue_calls if c[0] == "pick"]                           # 落点按选择器现查
    assert [(i.get("op"), i.get("label")) for i in page.ops()] == [("click", "按钮「a」")]


def test_act_with_a_target_keeps_looking_by_selector_when_the_node_is_replaced(page):
    """节点被页面换掉：定位目标每一轮按选择器重查，找回来就接着做；引用号找不回替身时过宽限就报。"""
    page.matches["#a"] = 1
    page.detached = 5                                               # 头几轮旧句柄都失效
    done = []
    refs.act(page.cs, loc.Target("#a"), "click", lambda x, y, oid: done.append(oid))
    assert done == ["N:#a"]
    # 一直找不到：等满预算，卡在「没有匹配的元素」上（不走引用号那条宽限——刚跳转过去、元素还没渲染是常态）
    page.matches["#a"] = 0
    started = page.e.clock.time()
    with pytest.raises(refs.Timeout) as e:
        refs.act(page.cs, loc.Target("#a", "按钮「a」"), "click", lambda x, y, oid: None)
    assert e.value.reason == "missing" and page.e.clock.time() - started >= 2.9
    assert "等了 3 秒" in str(e.value) and "按钮「a」" in str(e.value)
    assert "没有匹配的元素" in str(e.value)
    assert "先在脚本里 page.snapshot()" in str(e.value)              # 下一步的说法跟着落点走
    # 引用号路径：节点没了、替身也找不回，过宽限就报，不等满预算
    with refs._lock:
        refs._refs["e9"] = {"role": "button", "name": "旧按钮"}
    started = page.e.clock.time()
    with pytest.raises(refs.Timeout) as e2:
        refs.act(page.cs, "e9", "click", lambda x, y, oid: None)
    assert page.e.clock.time() - started < 1.0 and "别原样重试同一个引用" in str(e2.value)
    with pytest.raises(refs.Timeout, match="不在最近一份快照里") as e3:
        refs.act(page.cs, "e404", "click", lambda x, y, oid: None)
    assert e3.value.reason == "not-found"


def test_act_error_carries_the_reason_and_the_next_step_text(page):
    page.matches["#a"] = 1
    page.probe = {"actionable": False, "reason": "disabled"}
    with pytest.raises(ab.ActError) as e:
        ab._click.__wrapped__(page.cs, {"ref": loc.Target("#a", "按钮「a」")})
    assert e.value.reason == "disabled" and "一直是禁用状态" in str(e.value)
    assert isinstance(e.value, ab.AiBrowserError)                    # 走端点时仍是 {ok: False, err} 的口径
    page.probe = {"actionable": False, "reason": "covered", "obstruction": "<div#mask> 遮罩"}
    with pytest.raises(ab.ActError) as e2:
        ab._click.__wrapped__(page.cs, {"ref": loc.Target("#a", "按钮「a」")})
    assert e2.value.reason == "covered" and "<div#mask> 遮罩" in str(e2.value)
    with pytest.raises(ab.AiBrowserError, match="需要 ref") as e3:
        ab._click.__wrapped__(page.cs, {"ref": " "})
    assert not isinstance(e3.value, ab.ActError)
    # 定位目标一个都没匹配到：说的是「没有匹配的」，不是「节点没了」（那是引用号节点被换掉的说法）
    page.matches["#a"] = 0
    with pytest.raises(ab.ActError) as e4:
        ab._click.__wrapped__(page.cs, {"ref": loc.Target("#a", "按钮「a」")})
    assert e4.value.reason == "missing" and "没有匹配的元素" in str(e4.value)
    assert driver._classify(e4.value, 3, "click")["code"] == "not-found"


def test_action_timeout_is_passed_to_the_engine_only_when_the_script_gives_one(page, monkeypatch):
    page.matches["#a"] = 1
    seen = []

    def act(cs, target, kind, perform, timeout=refs.ACT_TIMEOUT):    # 与单步工具一直以来的调用形状一致
        seen.append(timeout)
        perform(1.0, 2.0, "O1")
        return {"x": 1.0, "y": 2.0, "rect": [0, 0, 1, 1]}
    monkeypatch.setattr(refs, "act", act)
    t = page.cs
    ab._click.__wrapped__(t, {"x": 1, "y": 2})
    assert seen == []                                                 # 坐标点击不进引擎
    ab._click.__wrapped__(t, {"ref": loc.Target("#a")})
    ab._click.__wrapped__(t, {"ref": loc.Target("#a"), "timeout": 900})
    ab._click.__wrapped__(t, {"ref": loc.Target("#a"), "timeout": "x"})
    ab._type.__wrapped__(t, {"ref": loc.Target("#a"), "text": "hi", "clear": False, "timeout": 2})
    assert seen == [refs.ACT_TIMEOUT, 30.0, refs.ACT_TIMEOUT, 2.0]


# ---------- 4. 导航与页内执行点 ----------

def test_goto_waits_for_dom_by_default_and_returns_at_once_for_same_document(page):
    e = page.e
    e.replies["Page.navigate"] = {"frameId": "MAIN", "loaderId": "L2"}
    page.js(**{"document.readyState": "complete", "location.href": "https://x.test/a",
               "document.title || ''": "标题"})
    t = page.cs
    assert ab._goto(t, {"url": "https://x.test/a"}) == {"url": "https://x.test/a", "title": "标题", "loaded": True}
    assert [i.get("text") for i in page.ops()] == ["https://x.test/a"]          # 状态条：正在打开
    assert _method(e, "Page.navigate") == [{"url": "https://x.test/a"}]
    assert e.clock.slept == 0                                            # 没等：load 事件在导航回执里就到了
    # 同文档导航（只改了 hash）：没有新文档，立刻返回，引用不作废
    e.replies["Page.navigate"] = {}
    with refs._lock:
        refs._refs["e1"] = {"role": "button", "name": "登录"}
    assert ab._goto(t, {"url": "https://x.test/a#top"})["loaded"] is True
    assert refs.entry("e1") == {"role": "button", "name": "登录"}
    # 跨文档：引用作废（上一份快照指向旧页面的节点）
    e.replies["Page.navigate"] = {"frameId": "MAIN", "loaderId": "L3"}
    ab._goto(t, {"url": "https://x.test/b"})
    assert refs.entry("e1") is None
    # 打不开：nav 错，文案带网址与原因
    e.replies["Page.navigate"] = {"errorText": "net::ERR_NAME_NOT_RESOLVED"}
    with pytest.raises(ab.NavError, match="打不开 https://x.test/b：net::ERR_NAME_NOT_RESOLVED"):
        ab._goto(t, {"url": "https://x.test/b"})
    assert isinstance(ab.NavError("x"), ab.AiBrowserError)


def test_goto_only_takes_http_and_known_wait_until(page):
    t = page.cs
    for bad in ("file:///C:/Windows/win.ini", "javascript:1", "data:text/html,x", "ftp://x", "about:srcdoc"):
        # 协议不对也是导航失败：脚本按 e.code === 'nav' 接（不是笼统的 page 错）
        with pytest.raises(ab.NavError, match="只接受 http/https") as e:
            ab._goto(t, {"url": bad})
        assert driver._classify(e.value, 1, "goto")["code"] == "nav"
    assert _method(page.e, "Page.navigate") == []                        # 一个都没发出去
    assert [i.get("op") for i in page.ops()] == []                       # 状态条上也没说「正在打开」
    with pytest.raises(ab.AiBrowserError, match="waitUntil 只认"):
        ab._goto(t, {"url": "https://x.test", "waitUntil": "networkidle"})
    page.e.replies["Page.navigate"] = {"loaderId": "L9"}
    page.js(**{"location.href": "https://x.test/", "document.title || ''": ""})
    assert ab._goto(t, {"url": "https://x.test/", "waitUntil": "commit"})["loaded"] is True
    ab._goto(t, {"url": "about:blank", "waitUntil": "load"})
    assert _method(page.e, "Page.navigate")[-1] == {"url": "about:blank"}


def test_goto_reports_when_the_document_did_not_finish_in_time(page):
    e = page.e
    t = page.cs
    e.replies["Page.navigate"] = {"loaderId": "L9"}
    page.js(**{"location.href": "https://x.test/", "document.title || ''": ""})
    e.load_ok = [False]                                              # load 事件一直不来
    assert ab._goto(t, {"url": "https://x.test/", "waitUntil": "load", "timeout": 0.5})["loaded"] is False
    assert e.clock.slept >= 0.5                                      # 等满了预算
    page.js(**{"document.readyState": "loading"})                     # 新文档的 DOM 一直解析不完
    e.clock.slept = 0
    assert ab._goto(t, {"url": "https://x.test/", "timeout": 0.5})["loaded"] is False
    assert e.clock.slept >= 0.5


def test_navigation_forgets_the_last_target(page, monkeypatch):
    """换页面之后上一次操作过的落点一起作废。它可能是脚本给的选择器（定位目标）——留着的话，之后不带 ref 的
    按键 / 输入会拿这个旧选择器在新页面上另找一个元素点一下来夺焦点。单步的导航、脚本里的 goto、重载
    走同一个出口；同文档导航页面没换，落点留着。
    变异对照：出口只作废引用表、不清落点——导航之后不带 ref 的按键就拿旧选择器到新页面上找了。"""
    monkeypatch.setattr(ab, "_wait_load", lambda cs, s: True)
    page.e.replies["Page.navigate"] = {"frameId": "MAIN", "loaderId": "L2"}
    page.js(**{"location.href": "https://x.test/", "document.title || ''": ""})
    page.matches["#old"] = 1                  # 新页面上碰巧也有一个合这个旧选择器的元素
    t = page.cs
    moves = {"navigate": lambda: ab._navigate.__wrapped__(t, {"url": "https://x.test/a"}),
             "goto": lambda: ab._goto(t, {"url": "https://x.test/b"}),
             "reload": lambda: ab._reload.__wrapped__(t, {})}
    for name, move in moves.items():
        ab._live["last_ref"] = loc.Target("#old", "旧页面的按钮")
        page.glue_calls.clear()
        move()
        assert ab._live["last_ref"] == "" and ab._last_oid(t) is None, name
        assert ("pick", "#old") not in page.glue_calls, name
    page.e.replies["Page.navigate"] = {}
    ab._live["last_ref"] = loc.Target("#old", "旧页面的按钮")
    ab._goto(t, {"url": "https://x.test/b#top"})                       # 同文档导航：页面没换，落点还在
    assert ab._last_oid(t) == "N:#old"
    # 对照：出口只作废引用表
    with mock.patch.object(ab, "_forget_refs", refs.reset):
        page.e.replies["Page.navigate"] = {"frameId": "MAIN", "loaderId": "L3"}
        ab._live["last_ref"] = loc.Target("#old", "旧页面的按钮")
        page.glue_calls.clear()
        ab._goto(t, {"url": "https://x.test/c"})
        found = ab._last_oid(t)                                         # 不带 ref 的按键就是从这里找回旧选择器的
        assert found == "N:#old" and ("pick", "#old") in page.glue_calls


def test_reload_caps_its_wait_like_goto(page, monkeypatch):
    """page.reload 等加载的上限认 timeout（驱动把它压到脚本剩下的预算以内），夹到 0.2–10 秒；
    没给、给错了用缺省。重载不用 Page.navigate（同后退 / 前进：走 location.reload()）。"""
    waits = []
    monkeypatch.setattr(ab, "_wait_load", lambda cs, s: waits.append(("load", s)) or True)
    monkeypatch.setattr(ab, "_wait_dom", lambda cs, s: waits.append(("dom", s)) or True)
    t = page.cs
    for d, want in (({}, ("load", ab._SLOW_LOAD)), ({"timeout": 2.5}, ("load", 2.5)),
                    ({"timeout": 999}, ("load", ab._SLOW_LOAD)), ({"timeout": 0.01}, ("load", 0.2)),
                    ({"timeout": "abc"}, ("load", ab._SLOW_LOAD)),
                    ({"waitUntil": "domcontentloaded", "timeout": 1.5}, ("dom", 1.5))):
        assert ab._reload.__wrapped__(t, d)["loaded"] is True and waits[-1] == want, d
    assert _method(page.e, "Page.navigate") == [] and _method(page.e, "Page.reload") == []
    assert len([1 for m, p, _t in page.e.calls if p.get("expression") == "location.reload()"]) == 6


def test_a_ref_that_is_neither_a_reference_nor_a_target_is_an_argument_error(page):
    """ref / to_ref 给了数字、列表这类既不是引用号、也不是定位目标的东西：报参数错（说清要什么），
    不带着它进动作引擎、不发鼠标事件。"""
    sent = len([1 for m, _p, _t in page.e.calls if m == "Input.dispatchMouseEvent"])
    for bad in (12, ["e1"], True, 3.5, {"selector": 1}):
        with pytest.raises(ab.AiBrowserError, match="ref 要是快照里的引用号（如 e12）：先 browser_snapshot"):
            ab._click.__wrapped__(page.cs, {"ref": bad})
    with pytest.raises(ab.AiBrowserError, match="to_ref 要是快照里的引用号（如 e12）：先 browser_snapshot"):
        ab._drag.__wrapped__(page.cs, {"ref": "e1", "to_ref": 7})
    assert page.glue_calls == []
    assert len([1 for m, _p, _t in page.e.calls if m == "Input.dispatchMouseEvent"]) == sent


def test_wait_dom_waits_for_the_new_document_before_reading_ready_state(page):
    """Page.navigate 回来时旧文档可能还在：先等主框架提交了新文档，再读 readyState。"""
    page.js(**{"document.readyState": "complete"})
    ab._clear_nav()
    assert ab._wait_dom(page.cs, 0.4) is False                       # 一直没提交新文档：等到上限
    ab._clear_nav()
    assert ab._on_evt({"method": "Page.frameNavigated", "params": {"frame": {"id": "MAIN"}}}) is None
    assert ab._wait_dom(page.cs, 0.4) is True                        # 提交了，新文档也解析完了
    ab._clear_nav()
    ab._on_evt({"method": "Page.frameNavigated", "params": {"frame": {"id": "child", "parentId": "MAIN"}}})
    assert ab._wait_dom(page.cs, 0.1) is False                       # 子框架导航不算这一页换了文档
    ab._clear_nav()
    ab._on_evt({"method": "Page.domContentEventFired"})
    assert ab._wait_dom(page.cs, 0.4) is True
    # 提交之后读不到 readyState（执行上下文还没好）：按还在加载算
    page.js(**{"document.readyState": cdp.CdpError("Cannot find context")})
    ab._clear_nav()
    ab._on_evt({"method": "Page.frameNavigated", "params": {"frame": {"id": "MAIN"}}})
    assert ab._wait_dom(page.cs, 0.2) is False


def test_page_eval_is_wrapped_in_the_offscreen_check(page, monkeypatch):
    """page.evaluate：主世界求值、原样的值回去；前后套离屏检测（基线 → 执行 → 比对），与 browser_eval 同一套。"""
    e = page.e
    expr = loc._fn_expression({"fn": "() => 1 + 2", "arg": None})
    page.js(**{expr: "3"})
    assert loc.op_page_eval(page.cs, {"fn": "() => 1 + 2"}) == 3       # 数字就是数字，不是 "3"
    sent = [p["expression"] for m, p, _ in e.calls if m == "Runtime.evaluate"]
    assert sent[0] == ab._DOM_STATE_INIT_JS and sent[1] == ab._DOM_SNAPSHOT_JS   # 基线在前
    assert ab._arm(expr) in sent and sent[-1] == ab._DOM_OFFSCREEN_JS            # 比对在后
    assert [i.get("text") for i in page.ops()] == ["() => 1 + 2"]
    assert page.injected == 0                                           # 不需要选择器引擎
    # 软警告：值照给，提示随结果带回（驱动把提示写进日志）；状态条上也看得到
    monkeypatch.setattr(ab, "_offscreen_after",
                        lambda cs, ctx=None: ("", "<div class=x> display:none（x=0 y=0 1x1）", ""))
    r = loc.op_page_eval(page.cs, {"fn": "() => 1 + 2"})
    assert isinstance(r, loc.WithNote) and r.value == 3 and "注意：本次新建的元素中这些不可见" in r.note
    assert [i.get("offscreen") for i in page.ops() if i.get("offscreen")] == ["<div class=x> display:none（x=0 y=0 1x1）"]
    # 硬拦
    monkeypatch.setattr(ab, "_offscreen_after", lambda cs, ctx=None: ("<div class=x> 挪出视口", "", ""))
    with pytest.raises(ab.OffscreenError, match="挪到了用户看不见的地方"):
        loc.op_page_eval(page.cs, {"fn": "() => 1 + 2"})
    # 检测自己没跑完：不拦，提示一句
    monkeypatch.setattr(ab, "_offscreen_after", lambda cs, ctx=None: ("", "", "离屏检测没能执行"))
    r = loc.op_page_eval(page.cs, {"fn": "() => 1 + 2"})
    assert r.value == 3 and "离屏检测未完成" in r.note
    assert loc.with_note(1, "", "") == 1


def test_page_eval_expression_form_and_bad_arguments(page):
    expr = loc._expr_expression({"expr": "document.title"})
    page.js(**{expr: '"标题"'})
    assert loc.op_page_eval(page.cs, {"expr": "document.title"}) == "标题"
    for d in ({}, {"fn": "  "}, {"expr": ""}):
        with pytest.raises(loc.LocatorError) as e:
            loc.op_page_eval(page.cs, d)
        assert e.value.code == "page" and "evaluate 要给一个" in str(e.value)
    bad = loc._expr_expression({"expr": "nope()"})
    page.js(**{bad: cdp.CdpError("表达式异常: ReferenceError: nope")})
    with pytest.raises(cdp.CdpError, match="ReferenceError: nope"):
        loc.op_page_eval(page.cs, {"expr": "nope()"})               # 页面里抛的异常原样往上走


def test_wait_load_and_wait_url(page):
    page.js(**{"document.readyState": "complete"})
    assert loc.op_wait_load(page.cs, {"state": "load"}) is None
    page.js(**{"document.readyState": "interactive"})
    assert loc.op_wait_load(page.cs, {"state": "domcontentloaded"}) is None
    with pytest.raises(loc.LocatorError) as e:
        loc.op_wait_load(page.cs, {"state": "load", "timeout": 0.1})
    assert e.value.code == "timeout" and "readyState 是 'interactive'" in str(e.value)
    with pytest.raises(loc.LocatorError) as e2:
        loc.op_wait_load(page.cs, {"state": "networkidle"})
    assert e2.value.code == "page" and "networkidle" in str(e2.value)
    page.js(**{"location.href": "https://x.test/a?b=1", "document.title || ''": "T"})
    assert loc.op_url(page.cs, {}) == "https://x.test/a?b=1" and loc.op_title(page.cs, {}) == "T"


def test_wait_url_matches_wildcards_and_times_out(page):
    page.js(**{"location.href": "https://x.test/list"})
    assert loc.op_wait_url(page.cs, {"url": "**/list", "timeout": 0.2}) is None
    assert loc.op_wait_url(page.cs, {"url": "https://x.test/*", "timeout": 0.2}) is None
    with pytest.raises(loc.LocatorError) as e:
        loc.op_wait_url(page.cs, {"url": "**/never", "timeout": 0.1})
    assert e.value.code == "timeout"
    with pytest.raises(loc.LocatorError) as e2:
        loc.op_wait_url(page.cs, {})
    assert e2.value.code == "page" and "waitForURL 要给网址" in str(e2.value)


def test_loc_eval_runs_on_the_node_in_the_isolated_world(page):
    page.matches.update({"#a": 1, "li": 2})
    r = loc.op_loc_eval(page.cs, {"selector": "#a", "label": "a", "fn": "el => el.innerText", "arg": 7})
    assert r == {"on": "N:#a", "arg": "7"}                           # arg 按 JSON 交进去
    call = [c for c in page.node_calls if c[0] == "N:#a"][-1]
    assert call[1].startswith("function (fnSrc, argJson, maxLen") and call[2][0] == "el => el.innerText"
    assert call[2][2] == loc.VALUE_MAX
    assert [i.get("text") for i in page.ops()][-1] == "a 上：el => el.innerText"
    r = loc.op_loc_eval(page.cs, {"selector": "li", "fn": "els => els.length", "all": True})
    assert r["on"] == "ARR:li"
    page.bad.add("foo=")
    with pytest.raises(loc.LocatorError) as e:
        loc.op_loc_eval(page.cs, {"selector": "foo=", "fn": "el => 1"})
    assert e.value.code == "selector"


# 在 node 里真跑 EVAL_ON_FN：节点（元素数组）既是 this 也是页面函数的第一个参数
_EVAL_JS = r"""
const FN = (%s);
const el = { value: 'v1', tagName: 'INPUT', isConnected: true };
globalThis.document = { createElement: function () { return { setAttribute: function () {} }; } };
(async function () {
  const run = function (self, fnSrc, arg) {
    return FN.call(self, fnSrc, arg === undefined ? null : JSON.stringify(arg), 4000);
  };
  const out = [];
  out.push(await run(el, 'el => el.value + "!"'));
  out.push(await run(el, '(el, n) => el.tagName.repeat(n)', 2));
  out.push(await run(el, 'function () { return this.value; }'));
  out.push(await run([1, 2, 3], 'els => els.length'));
  out.push(await run(el, 'async el => (await Promise.resolve(el.value)).toUpperCase()'));
  process.stdout.write(JSON.stringify(out));
})().catch(function (e) {
  process.stdout.write(JSON.stringify({ error: String(e && e.message).split('\n')[0] }));
});
"""


def test_node_functions_get_the_element_as_their_first_argument():
    """locator.evaluate / evaluateAll 的页面函数：节点（或元素数组）既是 this 也是第一个参数——Playwright 的
    页面函数按第一个参数拿元素（el => el.value、els => els.length），只靠 this 的话这些写法全抛。
    假 CDP 的用例只看得到交下去的参数，所以放在 node 里真跑。变异对照：只当 this 传，必须抛。"""
    src = loc.EVAL_ON_FN
    assert src.count("fn.call(self, self, ") == 1

    def run(fn_src):
        r = _node(["-e", _EVAL_JS % fn_src])
        assert r.returncode == 0, r.stderr[-600:]
        return json.loads(r.stdout)

    assert run(src) == ['"v1!"', '"INPUTINPUT"', '"v1"', '3', '"V1"']
    bad = run(src.replace("fn.call(self, self, ", "fn.call(self, "))
    assert "reading 'value'" in bad.get("error", ""), bad


# ---------- 5. 驱动（假运行器） ----------

def _fake_worker(msgs, code=0, stderr=(), eof=True, exit_wait=0.0):
    """驱动眼里的运行器：消息按序交回，末尾是 EOF（None）。send 走真实实现（写线程没起，答复留在队列里）。
    exit_wait：kill() 之后「进程退出」要等这么久——超过调用方给的时限就像真 Popen.wait 一样抛超时。"""
    w = driver._Worker.__new__(driver._Worker)
    w.q = queue.Queue()
    for m in list(msgs) + ([None] if eof else []):
        w.q.put(None if m is None else json.dumps(m).encode("utf-8"))

    def wait(timeout=5):
        w.wait_timeouts.append(timeout)
        if exit_wait > timeout:
            time.sleep(timeout)
            raise subprocess.TimeoutExpired("node", timeout)
        time.sleep(exit_wait)
        return w.proc.exit
    w.wait_timeouts = []
    w.writes, w.stderr, w.dead = queue.Queue(), deque(list(stderr), maxlen=20), False
    w.held, w.seen, w.node = None, False, None
    w.proc = types.SimpleNamespace(
        stdin=io.BytesIO(), stdout=io.BytesIO(), stderr=io.BytesIO(), killed=False, exit=code,
        poll=lambda: w.proc.exit, wait=wait, kill=lambda: setattr(w.proc, "killed", True))
    return w


def _sent(w):
    out = []
    while not w.writes.empty():
        item = w.writes.get_nowait()
        if item is not None:
            out.append(json.loads(item.decode("utf-8")))
    return out


def _fake_ops(record, errors=None):
    def mk(op):
        def fn(cs, d):
            record.append((op, d, cs))
            if op in (errors or {}):
                raise errors[op]
            return {"text": "did " + op}
        return fn
    return {op: mk(op) for op in ("url", "title", "click", "goto", "screenshot", "snapshot", "wait")}


def _rig(monkeypatch, w=None, ops=None):
    """驱动的外部依赖换成假的：运行器（给了才换）、动作表、失败现场。"""
    record = []
    if w is not None:
        monkeypatch.setattr(driver, "_start", lambda script, budget, max_len, skip=(): w)
    monkeypatch.setattr(driver, "ops", lambda: ops if ops is not None else _fake_ops(record))
    scenes = []
    monkeypatch.setattr(driver, "_scene", lambda cs, started, budget: scenes.append(cs) or "现场：按钮「登录」 [e5]")
    return record, scenes


def test_driver_drives_the_worker_and_assembles_the_result(monkeypatch):
    w = _fake_worker([{"type": "log", "level": "log", "text": "第一步"},
                      {"type": "call", "id": 1, "op": "url", "params": {}},
                      {"type": "junk"}, {"type": "call", "id": True, "op": "url"},
                      {"type": "call", "id": 2, "op": "title", "params": {"x": 1}},
                      {"type": "done", "ok": True, "result": "{\"n\": 2}", "steps": 2}])
    record, scenes = _rig(monkeypatch, w)
    r = driver.run_script(CS, "return 1;", 10.0, 4000)
    assert r["ok"] is True and r["ran"] is True and r["result"] == {"n": 2}
    assert r["logs"] == ["[log] 第一步"] and r["images"] == []
    assert r["n_steps"] == 2 and [s["op"] for s in r["steps"]] == ["url", "title"] and all(s["ok"] for s in r["steps"])
    assert r["error"] is None and r["scene"] is None and scenes == []   # 跑成了不取现场
    assert r["budget"] == 10.0 and 0 <= r["elapsed"] < 5
    assert [(op, cs) for op, _d, cs in record] == [("url", CS), ("title", CS)]   # 坏消息、布尔序号都不执行
    assert [s["id"] for s in _sent(w)] == [1, 2]
    assert w.proc.killed is True                                     # 跑完杀干净


def test_driver_turns_a_failed_action_into_a_structured_error_the_script_can_catch(monkeypatch):
    w = _fake_worker([{"type": "call", "id": 3, "op": "click", "params": {"ref": {"selector": "#a", "label": "a"}}},
                      {"type": "done", "ok": True, "result": "null", "steps": 1}])
    err = ab.ActError("等了 3 秒", "disabled")
    _rig(monkeypatch, w, {"click": lambda cs, d: (_ for _ in ()).throw(err)})
    r = driver.run_script(CS, "await page.click('#a');", 10.0, 4000)
    rep = _sent(w)[0]
    assert rep["id"] == 3 and rep["ok"] is False
    assert rep["err"]["code"] == "disabled" and rep["err"]["step"] == 3
    assert rep["err"]["op"] == "click" and rep["err"]["message"] == "等了 3 秒"
    assert r["ran"] is True and r["n_steps"] == 1 and r["steps"][0]["ok"] is False   # 脚本接住了，照常结束
    # 不认识的动作：参数错交回去，脚本接得住
    w = _fake_worker([{"type": "call", "id": 1, "op": "nope", "params": {}},
                      {"type": "done", "ok": True, "result": "null"}])
    record, _ = _rig(monkeypatch, w)
    driver.run_script(CS, "x", 10.0, 4000)
    rep = _sent(w)[0]
    assert rep["err"]["code"] == "argument" and "没有这种动作：nope" in rep["err"]["message"]
    assert record == []


def test_driver_classifies_exceptions_for_the_script(monkeypatch):
    cases = [
        (loc.LocatorError("strict", "s"), "strict", "BrowserError"),
        (ab.ActError("d", "disabled"), "disabled", "BrowserError"),
        (ab.ActError("c", "covered"), "blocked", "BrowserError"),
        (ab.ActError("o", "outside-viewport"), "blocked", "BrowserError"),
        (ab.ActError("h", "hidden"), "not-found", "BrowserError"),
        (ab.ActError("x", "detached"), "not-found", "BrowserError"),
        (ab.ActError("m", "missing"), "not-found", "BrowserError"),
        (ab.ActError("n", "not-found"), "not-found", "BrowserError"),
        (ab.ActError("t", "unknown-ish"), "timeout", "BrowserError"),
        (ab.ActError("u", "timeout"), "timeout", "BrowserError"),
        (ab.NavError("n"), "nav", "BrowserError"),
        (ab.OffscreenError("o"), "offscreen", "BrowserError"),
        (ab.AiBrowserError("a"), "page", "BrowserError"),
        (refs.PageError("p"), "page", "PageError"),
        (cdp.CdpError("c"), "cdp", "CdpError"),
        (cdp.DevtoolsError("d"), "cdp", "CdpError"),
        (ValueError("v"), "argument", "ValueError"),
        (KeyError("k"), "page", "KeyError"),
    ]
    for exc, code, name in cases:
        got = driver._classify(exc, 5, "click")
        assert (got["code"], got["name"], got["step"], got["op"]) == (code, name, 5, "click"), exc
        assert got["message"] == str(exc) or "AI 浏览器操作失败" in got["message"], exc
    # 对照：「没有匹配的」没登记进归类表的话会落进兜底的 timeout——脚本里 if (e.code === 'not-found') 就接不到
    monkeypatch.setattr(driver, "_REASONS", {k: v for k, v in driver._REASONS.items() if k != "missing"})
    assert driver._classify(ab.ActError("m", "missing"), 5, "click")["code"] == "timeout"


def test_driver_prepares_params_and_caps_waits_to_the_remaining_budget():
    d = driver._prepare("click", {"ref": {"selector": "#a", "label": "a"}, "timeout": 30000}, 12.0)
    assert set(d) == {"ref", "timeout"} and isinstance(d["ref"], loc.Target)
    assert d["timeout"] == 12.0                                      # 等待压到剩余预算
    assert d["ref"].find is not None and d["ref"].label == "a"       # ai_browser 的动作只认 ref
    d = driver._prepare("loc_count", {"ref": {"selector": "#b"}, "timeout": None}, 12.0)
    assert "timeout" not in d and d["label"] == "#b" and d["selector"] == "#b"
    d = driver._prepare("drag", {"ref": {"selector": "#a"}, "to_ref": {"selector": "#c", "label": "c"}}, 12.0)
    assert isinstance(d["to_ref"], loc.Target) and d["to_ref"].selector == "#c" and "selector" not in d
    assert driver._prepare("goto", {"timeout": 999}, 40.0)["timeout"] == 40.0
    assert driver._prepare("goto", {}, 40.0)["timeout"] == 10.0     # 没给：缺省，但不超过剩余
    assert driver._prepare("goto", {}, 4.0)["timeout"] == 4.0
    assert driver._prepare("reload", {}, 40.0)["timeout"] == 10.0   # 重载也压：脚本压到剩余预算以内
    assert driver._prepare("reload", {"timeout": 999}, 4.0)["timeout"] == 4.0
    assert driver._prepare("click", {"timeout": "abc"}, 4.0)["timeout"] == "abc"   # 给错了的值不动，那一步自己报
    assert driver._prepare("click", {}, 4.0)["timeout"] == 3.0      # 动作没给等待：缺省 3 秒，没超过剩余
    assert driver._prepare("click", {}, 2.0)["timeout"] == 2.0      # 同样压到剩余以内
    assert driver._prepare("click", {"timeout": 0.001}, 40.0)["timeout"] == 0.05   # 给得太小：抬到下限
    assert driver._prepare("click", {}, 0.001)["timeout"] == 0.001    # 剩余比下限还小：就按剩余
    assert driver._prepare("console", {"live_seconds": 99}, 40.0)["live_seconds"] == 30.0
    assert driver._prepare("console", {}, 40.0)["live_seconds"] == 0.0
    assert driver._prepare("downloads", {"wait": 99}, 40.0)["wait"] == 40.0
    assert driver._prepare("wait", {"ms": 99999}, 4.0)["ms"] == 4000.0
    assert driver._prepare("wait", {"ms": 500}, 4.0)["ms"] == 500.0
    assert driver._prepare("snapshot", None, 4.0) == {}
    assert driver._prepare("snapshot", "junk", 4.0) == {}
    assert driver._prepare("click", {"ref": "e12"}, 4.0)["ref"] == "e12"          # 裸引用号原样给端点
    # 单步工具的 navigate 不在脚本的动作表里：脚本用的是 page.goto（动作名 goto），不发 navigate
    assert "goto" in loc.OPS and "navigate" not in driver.ops() and "navigate" not in driver._WAIT_SPECS


def test_driver_stops_at_the_step_limit_with_a_fatal_reply(monkeypatch):
    monkeypatch.setattr(driver, "MAX_STEPS", 3)
    msgs = [{"type": "call", "id": i, "op": "url", "params": {}} for i in range(1, 6)]
    msgs.append({"type": "done", "ok": False, "error": {"code": "steps", "message": "超了", "step": 4, "op": "url"}})
    w = _fake_worker(msgs)
    record, scenes = _rig(monkeypatch, w)
    r = driver.run_script(CS, "x", 10.0, 4000)
    reps = _sent(w)
    assert [x["id"] for x in reps] == [1, 2, 3, 4]                     # 第 5 条不执行（之后来的都丢）
    assert reps[3]["fatal"] is True and reps[3]["err"]["code"] == "steps"
    assert "动作超过 3 条的上限，已做 3 步" in reps[3]["err"]["message"]
    assert len(record) == 3
    assert r["ran"] is False and r["error"]["code"] == "steps" and r["error"]["step"] == 4
    assert r["scene"] == "现场：按钮「登录」 [e5]" and scenes == [CS]


def test_driver_kills_the_worker_when_the_budget_runs_out(monkeypatch):
    w = _fake_worker([{"type": "call", "id": 1, "op": "url", "params": {}},
                      {"type": "call", "id": 2, "op": "title", "params": {}}], eof=False)    # 之后它再不出声
    record, _ = _rig(monkeypatch, w)
    t0 = time.monotonic()
    r = driver.run_script(CS, "x", 0.25, 4000)
    assert time.monotonic() - t0 < 5
    assert len(record) == 2
    assert r["ran"] is False and r["error"]["code"] == "budget"
    assert re.search(r"脚本超时（预算 \d+ 秒），已做 2 步，最后一步是 title", r["error"]["message"])
    assert "页面留在当时的状态、没有回滚" in r["error"]["message"] and r["error"]["step"] is None
    assert r["n_steps"] == 2 and r["scene"] == "现场：按钮「登录」 [e5]"    # 带回已完成的步骤与现场
    assert w.proc.killed is True


def test_driver_reports_a_worker_that_died_or_failed_to_start(monkeypatch):
    real_start = driver._start
    w = _fake_worker([], code=1, stderr=["SyntaxError: 坏了", "    at x (y:1:1)"])
    _rig(monkeypatch, w)
    r = driver.run_script(CS, "x", 10.0, 4000)
    assert r["ran"] is False and r["error"]["code"] == "runner"
    assert "运行器意外退出（退出码 1）：SyntaxError: 坏了；    at x (y:1:1)" in r["error"]["message"]
    assert r["scene"] is None and w.proc.killed is True
    # 起不来：找不到 node、运行器文件不在、拉不起进程——都是能照着做的人话
    monkeypatch.setattr(driver, "_start", real_start)
    monkeypatch.setattr(driver, "node_candidates", lambda: ())            # 工具目录里也没有：只剩 PATH 这一个来源
    monkeypatch.setattr(driver, "find_node", lambda: "")
    r = driver.run_script(CS, "x", 10.0, 4000)
    assert r["error"]["code"] == "runner" and "找不到能用的 Node.js" in r["error"]["message"] and r["n_steps"] == 0
    assert "不认识运行器" not in r["error"]["message"]                  # 一个都没试过：不说「不认识开关」
    monkeypatch.setattr(driver, "find_node", lambda: "node")
    monkeypatch.setattr(driver, "worker_path", lambda: os.path.join(ROOT, "no-such-worker.cjs"))
    r = driver.run_script(CS, "x", 10.0, 4000)
    assert "脚本运行器的文件不在" in r["error"]["message"]
    monkeypatch.setattr(driver, "worker_path", lambda: __file__)
    monkeypatch.setattr(driver, "_spawn", lambda *a: (_ for _ in ()).throw(OSError("拒绝访问")))
    r = driver.run_script(CS, "x", 10.0, 4000)
    assert "拉不起脚本运行器：拒绝访问" in r["error"]["message"]


def test_driver_shrinks_results_and_keeps_the_tail_of_the_logs(monkeypatch):
    logs = driver._Logs()
    for i in range(250):
        logs.add("行 %d" % i)
    all_ = logs.all()
    assert all_[0] == "（更早的 50 行已省略）" and len(all_) == 201 and all_[-1] == "行 249"
    logs = driver._Logs()
    for i in range(20):
        logs.add("x" * 1900)                                        # 行数没到上限，字符数先到
    text = logs.all()
    assert "已省略" in text[0] and sum(len(t) for t in text[1:]) <= driver.LOG_BYTES
    one = driver._Logs()
    one.add("y" * 99999)
    assert len(one.all()[0]) == driver.LOG_LINE_MAX
    images, logs = [], driver._Logs()
    r = driver._shrink({"path": "D:/shot.png", "image": "AAAA", "text": "已保存"}, logs, images)
    assert r == {"path": "D:/shot.png", "text": "已保存"} and images == [{"path": "D:/shot.png", "image": "AAAA"}]
    for _ in range(driver.IMAGE_MAX + 2):
        driver._shrink({"image": "B"}, logs, images)
    assert len(images) == driver.IMAGE_MAX                            # 图有上限，文本照给
    r = driver._shrink({"text": "t", "note": "提示一句"}, logs, images)
    assert r == {"text": "t", "note": "提示一句"} and logs.all() == ["【提示】提示一句"]
    assert driver._shrink(loc.WithNote(3, "离屏检测未完成：x"), logs, images) == 3
    assert logs.all()[-1] == "【提示】离屏检测未完成：x"
    assert driver._shrink("纯文本", logs, images) == "纯文本"


def test_result_value_shapes():
    assert driver._result_of({"result": "{\"a\": 1}"}) == {"a": 1}
    assert driver._result_of({"result": "[1, 2]"}) == [1, 2]
    assert driver._result_of({"result": "\"s\""}) == "s"
    assert driver._result_of({"result": "不是 JSON"}) == "不是 JSON"
    assert driver._result_of({"result": "null"}) is None and driver._result_of({}) is None
    assert driver._result_of({"truncated": {"total": 90000, "head": "[1,2"}}) == {
        loc.TRUNCATED: True, "total": 90000, "head": "[1,2"}
    assert driver._parse(b"not json") is None and driver._parse(b"[1]") is None and driver._parse(b"null") is None


def test_an_unclassified_error_from_the_runner_is_a_thrown_script_error(monkeypatch):
    w = _fake_worker([{"type": "done", "ok": False, "steps": 0, "error": {
        "name": "TypeError", "message": "x is not a function", "stack": "TypeError: x is not a function\n    at script.js:2:3",
        "code": None, "step": None, "op": None}}])
    _rig(monkeypatch, w, _fake_ops([]))
    r = driver.run_script(CS, "x()", 10.0, 4000)
    assert r["ran"] is False and r["error"]["code"] == "throw" and r["error"]["name"] == "TypeError"
    assert r["n_steps"] == 0 and r["scene"] is None                    # 一步都没做：不取现场


def test_ops_table_is_the_endpoint_functions_plus_the_locator_engine():
    ops = driver.ops()
    assert set(ops) == {n for n, _a in driver._BASE_OPS} | set(loc.OPS) | {"downloads", "screenshot"}
    assert ops["click"] is ab._click.__wrapped__ and ops["snapshot"] is ab._snapshot.__wrapped__
    assert ops["downloads"] is ab._downloads_text and ops["goto"] is ab._goto
    assert ops["loc_count"] is loc.op_loc_count and "run" not in ops and "script" not in ops
    for name, attr in driver._BASE_OPS:
        assert ops[name] is getattr(ab, attr).__wrapped__, name
    assert ops["screenshot"] is driver._shot                     # 脚本里的截图替脚本把图要回来（见下一条）
    assert driver.ops() is ops                                         # 只建一次


def test_a_screenshot_in_a_script_brings_the_image_back(monkeypatch):
    """脚本里截的图随结果的 images 回模型。端点函数只在 attach 时把图放进返回值——动作表替脚本带上；
    图不交给脚本（返回值里只剩路径与说明）。变异对照：动作表里放端点原函数，图留在后端、结果里没有。"""
    def endpoint(cs, d):
        out = {"path": "D:/box/shot.png", "text": "已保存"}
        if d.get("attach"):
            out["image"] = "iVBORw0K"
        return out
    monkeypatch.setattr(ab, "_screenshot", mock.Mock(__wrapped__=endpoint))
    msgs = lambda: [{"type": "call", "id": 1, "op": "screenshot", "params": {"full": True}},
                    {"type": "done", "ok": True, "result": "null"}]

    def rig_with(shot_fn):
        record = []
        _rig(monkeypatch, _fake_worker(msgs()), ops=dict(_fake_ops(record), screenshot=shot_fn))
        return record
    record = rig_with(driver._shot)
    r = driver.run_script(CS, "await page.screenshot({ full: true }); return 1;", 10.0, 4000)
    assert r["ran"] is True and r["n_steps"] == 1 and record == []       # 假运行器不算返回值：result 为空
    assert r["images"] == [{"path": "D:/box/shot.png", "image": "iVBORw0K"}]
    record2 = rig_with(ab._screenshot.__wrapped__)
    r2 = driver.run_script(CS, "await page.screenshot({ full: true }); return 1;", 10.0, 4000)
    assert r2["ran"] is True and r2["images"] == [] and record2 == []


def test_run_clamps_arguments_and_pushes_the_op_frame(env, monkeypatch):
    seen = []
    monkeypatch.setattr(driver, "run_script", lambda cs, script, budget, max_len: seen.append(
        (script, budget, max_len)) or "R")
    for bad in ({}, {"script": ""}, {"script": "   \n"}, {"script": 123}, {"script": ["x"]}):
        r = driver.run(CS, bad)
        assert r["ok"] is True and r["ran"] is False and r["error"]["code"] == "argument"
        assert "缺少必填参数 script" in r["error"]["message"] and r["n_steps"] == 0
    r = driver.run(CS, {"script": "x" * (driver.SCRIPT_MAX + 1)})
    assert "脚本太长（上限 64 KB，给了 65 KB）" in r["error"]["message"]
    r = driver.run(CS, {"script": "字" * (driver.SCRIPT_MAX // 2)})      # 多字节按 UTF-8 字节算：已经超了
    assert "脚本太长（上限 64 KB，给了 96 KB）" in r["error"]["message"] and seen == []
    seen.clear()
    for args, want in (({}, (120.0, 4000)), ({"timeout": 999, "max_len": 99999}, (300.0, 20000)),
                       ({"timeout": 1, "max_len": 1}, (5.0, 500)), ({"timeout": "abc", "max_len": "x"}, (120.0, 4000)),
                       ({"timeout": float("nan")}, (120.0, 4000)), ({"timeout": "42", "max_len": "1500"}, (42.0, 1500)),
                       ({"timeout": 12.5, "max_len": 12.9}, (12.5, 500))):
        r = driver.run(CS, dict({"script": "return 1;"}, **args))
        assert r == "R" and seen[-1][1:] == want, args
    assert seen[0][0] == "return 1;"
    # 每次调用推一帧（展开分屏用），帧上不带脚本内容
    assert len(seen) == 7 and [(i.get("op"), i.get("text")) for i in env.ops()] == [("script", "")] * 7
    # 经 HTTP 端点（套 _op：操作锁、认会话、错误转换）：结果原样并在 ok 后面
    monkeypatch.setattr(driver, "run_script", lambda cs, script, budget, max_len: {"ran": True, "result": 1})
    assert env.attach()["ok"]
    r = env.post("/api/ai_browser/script", {"script": "return 1;"})
    assert r == {"ok": True, "ran": True, "result": 1}
    r = env.post("/api/ai_browser/script", {})
    assert r["ok"] is True and r["ran"] is False and r["error"]["code"] == "argument"


def test_worker_environment_is_a_whitelist(monkeypatch):
    for k in ("NODE_OPTIONS", "NODE_PATH", "FC_STATE_DIR", "FC_CDP_PORT", "ANTHROPIC_API_KEY", "HTTP_PROXY", "PATH"):
        monkeypatch.setenv(k, "必须不带过去")
    got = driver.worker_env()
    assert set(got) <= set(driver._ENV_KEEP)
    assert not set(got) & {"NODE_OPTIONS", "NODE_PATH", "FC_STATE_DIR", "FC_CDP_PORT", "ANTHROPIC_API_KEY",
                           "HTTP_PROXY", "PATH"}
    monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
    assert driver.worker_env()["SYSTEMROOT"] == r"C:\Windows"


def test_worker_command_line_and_first_message(monkeypatch):
    """按固定开关起运行器；第一行是配置；跑完（或出错）一定杀。"""
    got = []
    real_worker = driver.worker_path()

    def spawn(argv, env, cwd):
        got.append((argv, env, cwd))
        return types.SimpleNamespace(
            stdin=io.BytesIO(), stdout=io.BytesIO(), stderr=io.BytesIO(),
            kill=lambda: got.append("kill"), wait=lambda timeout=5: 0)
    monkeypatch.setattr(driver, "_spawn", spawn)
    monkeypatch.setattr(driver, "find_node", lambda: "D:/node/node.exe")
    monkeypatch.setattr(driver, "worker_path", lambda: real_worker)
    w = driver._start("return 1;", 5.0, 1500)
    argv, env, cwd = got[0]
    assert argv == ["D:/node/node.exe", "--permission", *driver.WORKER_FLAGS, real_worker]
    assert cwd == os.path.dirname(real_worker) and env == driver.worker_env()
    node_test = _read("tests", "js", "ai-browser-worker.test.mjs")
    for flag in driver.WORKER_FLAGS:                                # node 测试里真起进程用的是同一串
        assert "'%s'" % flag in node_test, flag
    assert "--permission" in node_test and "--allow" not in node_test
    assert "const SYNC_MS = %d;" % (int(driver.SYNC_MAX * 1000) - 1000) in _read(
        "src", "harness", "ai_browser_script", "worker.cjs")
    w.send({"id": 1, "ok": True, "result": "null"})
    proc = w.proc
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and proc.stdin.getvalue().count(b"\n") < 2:
        time.sleep(0.01)                                            # 等写线程把两条写进去
    items = [json.loads(line) for line in proc.stdin.getvalue().decode("utf-8").splitlines()]
    assert items == [{"script": "return 1;", "budgetMs": 5000, "maxLen": 1500}, {"id": 1, "ok": True, "result": "null"}]
    w.kill()
    assert "kill" in got and w.dead is True
    left = w.writes.qsize()
    assert w.send({"x": 1}) is None and w.writes.qsize() == left    # 死了之后再 send 是空操作
    assert os.path.isfile(real_worker) and real_worker.endswith(os.path.join("ai_browser_script", "worker.cjs"))


def _mutated(module, name, *pairs):
    """某个函数的变异版：源码按 (原文, 替换) 逐对替换后在它所在模块的全局里求值，拿来当对照——
    每一对都必须命中恰好一次，没命中说明源码变了、对照已经不成立。"""
    src = inspect.getsource(getattr(module, name))
    for old, new in pairs:
        assert src.count(old) == 1, (name, old)
        src = src.replace(old, new)
    ns = dict(vars(module))
    exec(src, ns)
    return ns[name]


def test_worker_send_survives_a_lone_surrogate_and_unprintable_values():
    """页面文本里被截断的 emoji 带着孤代理字符：交给运行器的答复照发得出（一律写成转义），不抛——
    一抛，已完成的步骤与日志就跟着丢了。转不成 JSON 的值字串化，也不抛。
    手段自检：照原样按 UTF-8 编码确实会炸；变异对照：send 改回不转义，同一个答复就抛。"""
    bad = "\ud83d页面"
    with pytest.raises(UnicodeEncodeError):
        json.dumps({"result": bad}, ensure_ascii=False).encode("utf-8")
    w = _fake_worker([])
    w.send({"id": 1, "ok": True, "result": bad, "extra": object()})
    raw = w.writes.get_nowait()
    got = json.loads(raw.decode("utf-8"))
    assert got["id"] == 1 and got["result"] == bad and "object at" in got["extra"]
    assert b"\\ud83d" in raw                                       # 写成了转义，不是原样的坏字节
    plain = lambda self, obj: self.writes.put((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
    with mock.patch.object(driver._Worker, "send", plain), pytest.raises(UnicodeEncodeError):
        w.send({"id": 2, "ok": True, "result": bad})


def test_the_worker_is_killed_whatever_breaks_after_it_was_started(monkeypatch):
    """进程拉起来之后出岔子（配置发不进去、驱动自己炸了）：都先把它杀掉，带着已做的步骤收尾，
    不留给调用方一个还活着的 node。变异对照：主循环外面那层兜底拿掉，异常直接抛给调用方。"""
    procs = []

    def spawn(argv, env, cwd):
        p = types.SimpleNamespace(killed=0, stdin=io.BytesIO(), stdout=io.BytesIO(), stderr=io.BytesIO())
        p.kill = lambda: setattr(p, "killed", p.killed + 1)
        p.wait = lambda timeout=5: 0
        procs.append(p)
        return p
    monkeypatch.setattr(driver, "_spawn", spawn)
    monkeypatch.setattr(driver, "worker_path", lambda: __file__)
    monkeypatch.setattr(driver, "find_node", lambda: "node")
    monkeypatch.setattr(driver, "node_candidates", lambda: ())
    broken = lambda self, obj: (_ for _ in ()).throw(OSError("管道断了"))
    with mock.patch.object(driver._Worker, "send", broken), pytest.raises(OSError):
        driver._start("return 1;", 5.0, 1500)
    assert [p.killed for p in procs] == [1] and not driver._alive
    # 驱动自己炸了：已做的一步照常带回，运行器被杀
    msgs = lambda: [{"type": "call", "id": 1, "op": "url", "params": {}},
                    {"type": "call", "id": 2, "op": "title", "params": {}}]
    real = driver._prepare

    def prepare(op, params, remain):
        if op == "title":
            raise RuntimeError("驱动内部炸了")
        return real(op, params, remain)
    monkeypatch.setattr(driver, "_prepare", prepare)
    w = _fake_worker(msgs())
    record, _ = _rig(monkeypatch, w)
    r = driver.run_script(CS, "x", 10.0, 4000)
    assert r["ok"] is True and r["ran"] is False and r["error"]["code"] == "runner"
    assert r["error"]["name"] == "RuntimeError" and "脚本驱动出了问题（RuntimeError：驱动内部炸了）" in r["error"]["message"]
    assert r["n_steps"] == 1 and [s["op"] for s in r["steps"]] == ["url"] and [op for op, _d, _c in record] == ["url"]
    assert w.proc.killed is True and w.dead is True
    # 对照：兜底拿掉
    w2 = _fake_worker(msgs())
    monkeypatch.setattr(driver, "_start", lambda script, budget, max_len, skip=(): w2)
    no_net = _mutated(driver, "run_script", ("except Exception as e:", "except ZeroDivisionError as e:"))
    with pytest.raises(RuntimeError):
        no_net(CS, "x", 10.0, 4000)
    assert w2.proc.killed is True                                        # 抛给调用方之前进程也已经杀了


def test_driver_keeps_the_return_value_when_the_last_step_crosses_the_deadline(monkeypatch):
    """最后一步在预算内开始、做完已经过了截止线：脚本其实做完了——运行器排着的日志与结束消息照常收下，
    返回值带回去，不报超时。收不到结束（它再不出声 / 下一条又是动作 / 它死了）才按各自的结局收尾。
    变异对照：过线之后不等运行器交回、直接按超时收尾，同一个脚本的返回值就丢了。"""
    monkeypatch.setattr(driver, "SETTLE_MAX", 0.3)
    call = {"type": "call", "id": 1, "op": "url", "params": {}}
    tail = [{"type": "log", "level": "log", "text": "做完了"},
            {"type": "done", "ok": True, "result": '{"n": 1}', "steps": 1}]

    def run(msgs, eof=True):
        record = []

        def slow(cs, d):
            record.append(("url", d, cs))
            time.sleep(0.35)                                  # 这一步做完已经过了截止线（预算 0.2 秒）
            return {"text": "did url"}
        w = _fake_worker(msgs, eof=eof)
        _rig(monkeypatch, w, dict(_fake_ops(record), url=slow))
        t0 = time.monotonic()
        return driver.run_script(CS, "await page.url(); log('做完了'); return {n: 1};", 0.2, 4000), w, record, t0
    r, w, record, t0 = run([call] + tail)
    assert r["ran"] is True and r["result"] == {"n": 1} and r["logs"] == ["[log] 做完了"]
    assert r["error"] is None and r["n_steps"] == 1 and r["scene"] is None    # 做完了：不取现场
    assert time.monotonic() - t0 >= 0.35 and w.proc.killed is True
    # 之后它再不出声：等完宽限按超时收尾，带回已做的那一步
    r, _w, record, t0 = run([call], eof=False)
    assert r["ran"] is False and r["error"]["code"] == "budget" and r["n_steps"] == 1 and r["result"] is None
    assert 0.35 + 0.3 - 0.05 <= time.monotonic() - t0 < 3 and [op for op, _d, _c in record] == ["url"]
    # 宽限里等到的是下一条动作：放回去，按超时收尾（那一条不做了）
    r, _w, record, _t = run([call, dict(call, id=2, op="title")], eof=False)
    assert r["error"]["code"] == "budget" and r["n_steps"] == 1 and [op for op, _d, _c in record] == ["url"]
    # 宽限里它死了：意外退出
    r, _w, _record, _t = run([call])
    assert r["error"]["code"] == "runner" and "意外退出" in r["error"]["message"]
    # 对照：不等运行器交回
    with mock.patch.object(driver, "_settle", lambda *a: None):
        r, _w, _record, _t = run([call] + tail)
    assert r["ran"] is False and r["error"]["code"] == "budget" and r["result"] is None and r["logs"] == []


def test_a_slow_start_is_not_mistaken_for_a_stuck_script(monkeypatch):
    """随包 node 冷启动、杀毒软件首次扫描 node.exe：运行器头几秒没有任何输出。这段不算「脚本不出声」——
    只受启动上限管，第一条输出到了才起算。一直起不来、预算内没等到第一条，各报各的，都不说成死循环。
    变异对照：不出声从拉起运行器那一刻起算，同一个慢启动就被报成 sync-loop。"""
    monkeypatch.setattr(driver, "SYNC_MAX", 0.3)
    monkeypatch.setattr(driver, "START_MAX", 2.0)

    def late(msgs, delay):
        w = _fake_worker([], eof=False)
        t = threading.Timer(delay, lambda: [w.q.put(json.dumps(m).encode("utf-8")) for m in msgs])
        t.daemon = True
        t.start()
        return w
    w = late([{"type": "done", "ok": True, "result": "1"}], 0.7)       # 比不出声上限的两倍还久
    _rig(monkeypatch, w)
    r = driver.run_script(CS, "return 1;", 10.0, 4000)
    assert r["ran"] is True and r["result"] == 1 and r["error"] is None
    # 一直不出声：到启动上限就收尾（不等预算），说的是「没启动」
    w = _fake_worker([], eof=False)
    _rig(monkeypatch, w)
    t0 = time.monotonic()
    r = driver.run_script(CS, "return 1;", 10.0, 4000)
    assert 2.0 <= time.monotonic() - t0 < 5
    assert r["ran"] is False and r["error"]["code"] == "runner" and r["n_steps"] == 0
    assert "脚本运行器 2 秒里没有启动（机器太忙，或 node 被安全软件拦住了）——稍后重试；还是不行就把" in r["error"]["message"]
    # 预算比启动上限还短、一直没等到第一条：还是「没能开始」（运行器的错，不是脚本超时）
    w = _fake_worker([], eof=False)
    _rig(monkeypatch, w)
    r = driver.run_script(CS, "return 1;", 0.5, 4000)
    assert r["error"]["code"] == "runner" and "脚本没能开始：0.5 秒的预算内运行器没有启动" in r["error"]["message"]
    # 对照：不出声从拉起那一刻起算
    from_start = _mutated(driver, "_drive", ("    quiet_since = None", "    quiet_since = time.monotonic()"))
    w = late([{"type": "done", "ok": True, "result": "1"}], 0.7)
    now = time.monotonic()
    r = from_start(CS, w, now + 10.0, now, [], driver._Logs(), [], 10.0)
    assert r["error"]["code"] == "sync-loop"


def test_a_node_that_rejects_the_flags_moves_the_run_to_the_next_candidate(monkeypatch):
    """PATH 上的 node 太旧、不认运行器的开关（起来就退、退出码 9）：一步都没做，换下一个候选重来；
    都不认时给一句照着做能解决的话。堆超限是另一种死法，各说各的，不换 node。
    变异对照：不认开关的退出当成「运行器意外退出」，不换 node。"""
    procs, picked = [], []

    def spawn(argv, env, cwd):
        old = "old" in argv[0]
        p = types.SimpleNamespace(
            stdin=io.BytesIO(), killed=0,
            stdout=io.BytesIO(b"" if old else b'{"type":"done","ok":true,"result":"1"}\n'),
            stderr=io.BytesIO(b"node: bad option: --permission\n" if old else b""))
        p.kill = lambda: setattr(p, "killed", p.killed + 1)
        p.wait = lambda timeout=5: 0
        p.poll = lambda: 9 if old else None
        procs.append(p)
        return p

    def pick(skip):
        picked.append(list(skip))
        return next((n for n in ("D:/old/node.exe", "D:/new/node.exe") if n not in skip), "")
    monkeypatch.setattr(driver, "_spawn", spawn)
    monkeypatch.setattr(driver, "_pick_node", pick)
    monkeypatch.setattr(driver, "worker_path", lambda: __file__)
    r = driver.run_script(CS, "return 1;", 10.0, 4000)
    assert r["ran"] is True and r["result"] == 1 and r["n_steps"] == 0
    assert picked == [[], ["D:/old/node.exe"]] and [p.killed for p in procs] == [1, 1]
    assert not driver._alive
    # 唯一的候选也不认：说清楚是版本的事
    picked.clear()
    monkeypatch.setattr(driver, "_pick_node",
                        lambda skip: picked.append(list(skip)) or ("" if skip else "D:/old/node.exe"))
    r = driver.run_script(CS, "return 1;", 10.0, 4000)
    assert r["ran"] is False and r["error"]["code"] == "runner" and r["n_steps"] == 0
    assert ("这台机器上的 Node.js 不认识运行器要用的开关（--permission），请换成 24 或更高的版本"
            in r["error"]["message"])
    assert picked == [[], ["D:/old/node.exe"]]
    # 堆超限：脚本自己的事，说清楚怎么办，不换 node
    picked.clear()
    monkeypatch.setattr(driver, "_spawn", lambda argv, env, cwd: types.SimpleNamespace(
        stdin=io.BytesIO(), stdout=io.BytesIO(), killed=0,
        stderr=io.BytesIO(b"FATAL ERROR: Reached heap limit\nJavaScript heap out of memory\n"),
        kill=lambda: None, wait=lambda timeout=5: 0, poll=lambda: 134))
    monkeypatch.setattr(driver, "_pick_node", lambda skip: picked.append(list(skip)) or "D:/node.exe")
    r = driver.run_script(CS, "while (true) {}", 10.0, 4000)
    assert r["error"]["code"] == "runner" and picked == [[]]
    assert "脚本占的内存超过了上限（%d MB）" % driver.WORKER_HEAP_MB in r["error"]["message"]
    # 死因的判定：退出码与 stderr 两头都要对得上
    assert _fake_worker([], code=1, stderr=["x"]).why_dead() is None
    assert _fake_worker([], code=9, stderr=[]).why_dead() is None
    assert _fake_worker([], code=9, stderr=["node: bad option: --permission"]).why_dead() == "option"
    assert _fake_worker([], code=134, stderr=["JavaScript heap out of memory"]).why_dead() == "heap"
    # 对照：认不出「不认开关」——当成意外退出，不换 node
    picked.clear()
    monkeypatch.setattr(driver, "_spawn", spawn)
    monkeypatch.setattr(driver, "_pick_node", pick)
    with mock.patch.object(driver._Worker, "why_dead", lambda self: None):
        r = driver.run_script(CS, "return 1;", 10.0, 4000)
    assert r["error"]["code"] == "runner" and "意外退出（退出码 9）" in r["error"]["message"]
    assert picked == [[]]
    # 交回过消息之后才退出、退出码与 stderr 又长得像「不认开关」：做过的步骤照带、按意外退出说明，不换 node 重来
    # （重来一遍就是把做过的动作再做一遍）。对照：不看做没做过就重来
    looks = dict(code=9, stderr=["node: bad option: --permission"])
    _rig(monkeypatch)
    w = _fake_worker([], **looks)
    w.seen = False
    with pytest.raises(driver._Retry):
        driver._runner_died(w, time.monotonic(), [], driver._Logs(), [], 10.0, CS)
    w.seen = True
    r = driver._runner_died(w, time.monotonic(), [{"id": 1, "op": "url", "ok": True}], driver._Logs(), [], 10.0, CS)
    assert r["error"]["code"] == "runner" and "意外退出（退出码 9）：node: bad option: --permission" in r["error"]["message"]
    assert "不认识运行器" not in r["error"]["message"] and r["n_steps"] == 1
    always = _mutated(driver, "_runner_died", ('if why == "option" and not w.seen:', 'if why == "option":'))
    with pytest.raises(driver._Retry):
        always(w, time.monotonic(), [], driver._Logs(), [], 10.0, CS)
    # 经 run_script 走一遍：只起一个进程，结果是「意外退出、已做 1 步」。对照：不看做没做过就重来——起了两次
    starts = []
    w = _fake_worker([{"type": "call", "id": 1, "op": "url", "params": {}}], **looks)
    monkeypatch.setattr(driver, "_start", lambda script, budget, max_len, skip=(): starts.append(list(skip)) or w)
    _rig(monkeypatch)
    r = driver.run_script(CS, "return 1;", 10.0, 4000)
    assert starts == [[]] and r["error"]["code"] == "runner" and r["n_steps"] == 1 and r["steps"][0]["op"] == "url"
    assert "意外退出（退出码 9）" in r["error"]["message"] and "不认识运行器" not in r["error"]["message"]
    monkeypatch.setattr(driver, "_runner_died", always)
    w = _fake_worker([{"type": "call", "id": 1, "op": "url", "params": {}}], **looks)
    starts.clear()
    r = driver.run_script(CS, "return 1;", 2.0, 4000)
    assert starts == [[], [None]]


class CdpBoom(Exception):
    pass


def test_the_scene_is_skipped_when_the_call_has_already_run_too_long(monkeypatch):
    """失败现场是一份快照，自己最坏还要几十秒。最后一步做完时这次调用已经拖过「预算 + 一分钟」就不再取——
    再取下去调用方先超时；没过线的照取，取不到如实说。
    变异对照：门槛拿掉，拖了很久的那次也去取现场。"""
    shots = []
    good = mock.Mock(__wrapped__=lambda cs, d: shots.append(cs) or {"text": "按钮 [e5]"})
    monkeypatch.setattr(ab, "_snapshot", good)
    now = time.monotonic()
    late = driver._scene(CS, now - (10.0 + driver.SCENE_LATEST + 1.0), 10.0)
    assert late.startswith("（现场没取：这次调用已经用了") and late.endswith("用 page.snapshot() 自己看一眼页面现在什么样）")
    assert shots == []
    assert driver._scene(CS, now - 1.0, 10.0) == "按钮 [e5]" and shots == [CS]

    def boom(cs, d):
        raise CdpBoom("页面正忙")
    monkeypatch.setattr(ab, "_snapshot", mock.Mock(__wrapped__=boom))
    assert driver._scene(CS, now, 10.0) == "（现场没取到：页面正忙）"
    # 对照：门槛拿掉——拖了很久的那次也去取
    monkeypatch.setattr(ab, "_snapshot", good)
    with mock.patch.object(driver, "SCENE_LATEST", 1e9):
        assert driver._scene(CS, now - 1000.0, 10.0) == "按钮 [e5]"
    assert shots == [CS, CS]


def test_leftover_workers_are_killed_when_this_process_exits(tmp_path):
    """后端不经 main.py 起的形态（排障、测试进程）里还活着的运行器：本进程正常退出时一并杀掉。
    （产品形态下整棵进程树都在 main.py 的作业对象里，主进程被强杀也跟着走——那一层不归本模块。）
    起一个真的 Python 子进程来验：它登记一个运行器、另造一个没登记的，然后正常退出，看哪个被杀。
    子进程自己报告状态目录与临时目录：不在测试沙箱里就不认它的结论。"""
    assert any(_cf._under(r, str(tmp_path)) for r in _cf.allowed_temp_roots()), tmp_path   # 要写盘：先自证落点
    mark = os.path.join(str(tmp_path), "killed.txt")
    code = "\n".join([
        "import io, json, os, queue, sys, tempfile, types",
        "from src.harness.ai_browser_script import driver",
        "def make(name):",
        "    def kill():",
        "        with open(%r, 'a', encoding='utf-8') as f:" % mark,
        "            f.write(name + chr(10))",
        "    return types.SimpleNamespace(kill=kill, stdin=io.BytesIO(), stdout=io.BytesIO(), stderr=io.BytesIO(),",
        "                                 wait=lambda timeout=5: 0)",
        "def worker(p):",
        "    w = driver._Worker.__new__(driver._Worker)",
        "    w.proc, w.dead, w.writes = p, False, queue.Queue()",
        "    return w",
        "driver._alive.add(worker(make('registered')))",
        "loose = worker(make('loose'))",
        "sys.stdout.write(json.dumps({'state': os.environ.get('FC_STATE_DIR'), 'tmp': tempfile.gettempdir()}))",
    ])
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=dict(os.environ, FC_TEST_CHILD="1"),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    seen = json.loads(r.stdout.strip().splitlines()[-1])
    for p in (seen["state"], seen["tmp"]):                              # 被测进程自报：都在测试沙箱里
        assert p and any(_cf._under(root, p) for root in _cf.allowed_temp_roots()), seen
    with open(mark, encoding="utf-8") as f:
        assert f.read().split() == ["registered"]                       # 登记过的被杀；没登记的没人管


# ---------- 6. 真运行器（node 子进程） ----------

need_node = pytest.mark.skipif(not find_node(), reason="本机没有 Node.js")


@need_node
def test_real_worker_round_trip(monkeypatch):
    record = []
    _rig(monkeypatch, None, _fake_ops(record))
    r = driver.run_script(CS, "const u = await page.url(); log('拿到', u.text); return {u: u.text, n: await page.title()};",
                          20.0, 4000)
    assert r["ran"] is True and r["result"] == {"u": "did url", "n": {"text": "did title"}}
    assert r["logs"] == ["[log] 拿到 did url"] and r["n_steps"] == 2 and r["error"] is None
    assert [op for op, _d, _cs in record] == ["url", "title"]


@need_node
def test_real_worker_breaks_a_sync_loop_and_keeps_the_sandbox_closed(monkeypatch):
    record = []
    _rig(monkeypatch, None, _fake_ops(record))
    t0 = time.monotonic()
    r = driver.run_script(CS, "while (true) {}", 30.0, 4000)
    assert r["ran"] is False and r["error"]["code"] == "sync-loop" and time.monotonic() - t0 < 10
    assert r["n_steps"] == 0 and record == []
    script = ("try { await import('node:fs'); return '进来了'; } catch (e) { return [e.code, e.message]; }")
    r = driver.run_script(CS, script, 20.0, 4000)
    assert r["ran"] is True and r["result"][0] == "scope" and "不能 import()" in r["result"][1]
    # 被拒的错得是沙箱自己的：原型属于沙箱的 Error，顺着它的 constructor.constructor 出不去（真进程里验一遍）；
    # 栈里只有沙箱那一帧，不带运行器的
    script = ("try { await import('node:fs'); return '进来了'; } catch (e) {"
              "  let esc; try { esc = typeof e.constructor.constructor('return process')(); } catch (x) { esc = 'threw ' + x.name; }"
              "  return [e.constructor === Error, e instanceof Error, esc, e.stack === 'Error: ' + e.message]; }")
    r = driver.run_script(CS, script, 20.0, 4000)
    assert r["ran"] is True and r["result"] == [True, True, "threw ReferenceError", True], r["result"]
    r = driver.run_script(CS, "return [typeof require, typeof process, typeof fetch, typeof Buffer];", 20.0, 4000)
    assert r["ran"] is True and r["result"] == ["undefined"] * 4


@need_node
def test_real_worker_is_killed_when_the_script_never_finishes(monkeypatch):
    """await 之后再停不下来：运行器自己打断不了，由预算到点杀进程；带回已完成的步骤与现场。"""
    record = []
    _rig(monkeypatch, None, _fake_ops(record))
    started = []
    real_start = driver._start

    def start(script, budget, max_len, skip=()):
        started.append(real_start(script, budget, max_len, skip))
        return started[-1]
    monkeypatch.setattr(driver, "_start", start)
    monkeypatch.setattr(driver, "SYNC_MAX", 1.5)
    t0 = time.monotonic()
    r = driver.run_script(CS, "await page.url(); while (true) {}", 30.0, 4000)
    assert time.monotonic() - t0 < 15                                  # 没等预算（30 秒）
    assert r["ran"] is False and r["error"]["code"] == "sync-loop" and r["n_steps"] == 1 and r["scene"]
    assert [op for op, _d, _cs in record] == ["url"]
    w = started[0]
    assert w.dead and w.proc.poll() is not None                  # 进程真的没了


@need_node
def test_real_worker_reports_a_syntax_error_with_the_script_line(monkeypatch):
    _rig(monkeypatch, None, _fake_ops([]))
    r = driver.run_script(CS, "\n\nreturn (", 20.0, 4000)
    assert r["ran"] is False and r["error"]["code"] == "syntax" and r["error"]["name"] == "SyntaxError"
    assert r["error"]["stack"].startswith("script.js:3\nreturn (")
    assert "到最后一句还没有结束" in r["error"]["message"] and r["n_steps"] == 0 and r["scene"] is None


# ---------- 7. 与 MCP、技能、引导段对拍 ----------

def test_mcp_timeout_covers_the_backend_worst_case():
    """MCP 的 HTTP 超时盖过后端最坏耗时（等锁 + 会话重建 + 脚本总预算 + 预算用完后两条路取其长 + 杀进程 +
    余量），又压在本体 server 的单次上限之内——两头都是调用方先放弃、后端把操作做完。
    预算用完之后的两条路：慢的最后一步（截图）做完就收尾、不取现场；最后一步不慢时取一次失败现场。"""
    slow_step = ab.RUN_STEP_WORST                                   # 做完就收尾：不再取现场
    with_scene = driver.SCENE_LATEST + driver.SCENE_WORST           # 取了现场的那条
    worst = (ab._OP_QUEUE_WAIT + ab.SESSION_REBUILD_WORST + driver.MAX_BUDGET + max(slow_step, with_scene)
             + driver.KILL_WAIT)
    assert slow_step > driver.SCENE_LATEST                          # 慢的那条过了门槛：做完直接收尾，不再叠一个现场
    assert mcp._SCRIPT_HTTP_TIMEOUT >= worst + 20.0 and mcp._SCRIPT_HTTP_TIMEOUT < worst + 60.0
    server_max = int(re.search(r"^TOOL_SERVER_TIMEOUT_MS = (\d+)",
                               _read("src", "harness", "askmcp.py"), re.M).group(1)) / 1000.0
    assert mcp._SCRIPT_HTTP_TIMEOUT < server_max


def test_tool_schema_and_docs_agree_with_the_driver():
    from src.harness import bridges
    t = next(t for t in mcp._TOOLS if t["name"] == "browser_script")
    props = t["inputSchema"]["properties"]
    assert t["inputSchema"]["required"] == ["script"] and set(props) == {"script", "timeout", "max_len"}
    assert (props["timeout"]["minimum"], props["timeout"]["maximum"], props["timeout"]["default"]) == (
        driver.MIN_BUDGET, driver.MAX_BUDGET, driver.DEFAULT_BUDGET)
    assert (props["max_len"]["minimum"], props["max_len"]["maximum"], props["max_len"]["default"]) == (
        driver.RESULT_MIN, driver.RESULT_MAX, driver.RESULT_DEFAULT)
    desc = t["description"] + "".join(p["description"] for p in props.values())
    for text in (desc, _read("skills", "ai-browser", "SKILL.md")):
        assert "%d 条" % driver.MAX_STEPS in text and "%d KB" % (driver.SCRIPT_MAX // 1024) in text
        assert "%d 秒" % int(driver.DEFAULT_BUDGET) in text and str(int(driver.MAX_BUDGET)) in text
    assert "默认等 3 秒" in desc and "至多 30 秒" in desc and "fc-ai-browser" in desc
    brief = bridges.ai_browser_bridge_text()
    assert "用 script" in brief and "fc-ai-browser" in brief and "browser_run" not in brief
    assert "多步流程" in brief and "script" in brief


def test_call_summary_never_shows_the_script_text():
    script = "await page.getByLabel('密码').fill('口令-abc123');\nawait page.keyboard.press('Enter');"
    s = mcp._args_summary({"script": script, "timeout": 30})
    assert "口令-abc123" not in s and "getByLabel" not in s
    assert '"script": "脚本，2 行"' in s and '"timeout": 30' in s
    assert mcp._args_summary({"script": "x"}) == '{"script": "脚本，1 行"}'
    # 序列化不了（参数里有转不成 JSON 的东西、参数根本不是字典）走回退分支：逐项字串化，打码照做
    secrets = {"password": "p@ss-明文", "script": "口令-abc123", "key_path": "D:/k.pem", "x": object()}
    assert "p@ss-明文" in str(secrets)                                    # 手段自检：直接字串化会露出来
    s = mcp._args_summary(secrets)
    for leak in ("p@ss-明文", "口令-abc123", "D:/k.pem"):
        assert leak not in s, s
    assert "'password': '***'" in s and "'script': '脚本，1 行'" in s and "'key_path': '***'" in s
    s = mcp._args_summary([{"password": "p@ss-明文"}, object()])
    assert "p@ss-明文" not in s and "'password': '***'" in s and "object at" in s
    assert mcp._args_summary(None) == "{}" and mcp._args_summary({}) == "{}"
    # 对照：回退分支直接字串化、不打码——口令就露出来了
    leaky = _mutated(mcp, "_args_summary", ("str(_plain_args(args))", "str(args)"))
    assert "口令-abc123" in leaky(secrets) and "p@ss-明文" in leaky(secrets)


def test_mcp_output_survives_a_lone_surrogate(monkeypatch):
    """MCP 出口写 JSON-RPC 消息：页面文本里被截断的 emoji 带着孤代理字符，照原样按 UTF-8 写会抛异常、
    整条结果丢失——写出前换成「?」。手段自检：不处理确实会炸。"""
    bad = "昵称\ud83d"
    with pytest.raises(UnicodeEncodeError):
        (json.dumps({"result": bad}, ensure_ascii=False) + "\n").encode("utf-8")
    assert mcp._utf8_text("a\ud83db\udc68c") == "a?b?c" and mcp._utf8_text("正常") == "正常"
    assert mcp._utf8_text("\U0001f600") == "\U0001f600"                    # 成对的 emoji 原样
    out = io.StringIO()

    class Stdout(object):
        def write(self, s):
            return out.write(s)

        def flush(self):
            pass
    monkeypatch.setattr(mcp.sys, "stdout", Stdout())
    mcp._send({"jsonrpc": "2.0", "id": 1, "result": {"text": bad}})
    line = out.getvalue()
    assert line.endswith("\n") and json.loads(line) == {"jsonrpc": "2.0", "id": 1, "result": {"text": "昵称?"}}


def test_browser_run_leaves_no_entry_points():
    for text in (_read("src", "harness", "ai_browser.py"), _read("src", "harness", "mcp_server.py"),
                 _read("src", "harness", "bridges.py"), _read("skills", "ai-browser", "SKILL.md")):
        assert "browser_run" not in text and "/api/ai_browser/run" not in text
    assert "| `script` |" in _read("skills", "ai-browser", "SKILL.md")
    routes = [r for rows in json.loads(_read("tests", "route_inventory.json")).values() for r in rows]
    assert [r[0] for r in routes if r[0] == "/api/ai_browser/script"] == ["/api/ai_browser/script"]
    assert not [r for r in routes if r[0] == "/api/ai_browser/run"]


# ---------- 8. 隔离端到端：真实 Chromium 网页视图 ----------
# 本机装着 Electron（electron/node_modules）才跑。壳是一个从不显示的独立 Electron（tests/js/ai-browser-e2e-host.cjs），
# 带自己的调试口与沙箱里的用户数据目录——不碰产品壳，也不碰产品壳的调试口。

ELECTRON = os.path.join(ROOT, "electron", "node_modules", "electron", "dist", "electron.exe")
E2E_HOST = os.path.join(ROOT, "tests", "js", "ai-browser-e2e-host.cjs")
_PAGES = {
    "/": """<!doctype html><meta charset="utf-8"><title>端到端</title>
<style>#after{display:none}#after.on{display:block}
#box{position:relative;height:60px;width:220px}.cover{position:absolute;inset:0;background:rgba(0,0,0,.35)}</style>
<form id="f">
<label for="u">用户名</label><input id="u" placeholder="请输入用户名" autocomplete="off">
<label for="p">密码</label><input id="p" type="password" placeholder="请输入密码">
<button id="ok" type="submit">登录</button><button id="ok2" type="button">登录</button>
</form>
<div id="after">欢迎回来</div>
<label><input type="checkbox" id="cb" checked> 记住我</label>
<select id="sel"><option value="a">甲</option><option value="b">乙</option></select>
<table><tbody id="rows"></tbody></table>
<button id="next">下一页</button><span id="page"></span>
<div id="box"><button id="under">被盖住的按钮</button><div class="cover"></div></div>
<div id="cards">
<div class="card" data-testid="card-a"><a href="/a">甲</a></div>
<div class="card" hidden><a href="/b">乙</a></div>
<div class="card"><a href="/c">丙</a></div>
</div>
<img alt="标志图片" width="8" height="8">
<input id="q" value="v1" data-x="xy">
<div id="t"> 文本 <b>加粗</b> </div>
<input id="cb2" type="checkbox"><input id="r1" type="radio" name="r"><input id="r2" type="radio" name="r">
<div style="height:3000px"></div>
<button id="far" title="提示">远处的按钮</button>
<script>
window.__hits = [];
for (const t of ['click', 'input', 'change']) {
  document.addEventListener(t, e => window.__hits.push([t, e.target.id, e.isTrusted]), true);
}
document.addEventListener('dblclick', () => { window.__dbl = (window.__dbl || 0) + 1; }, true);
window.addEventListener('wheel', e => { (window.__wheel = window.__wheel || []).push(e.isTrusted); },
                        { passive: true });
console.log('页面日志-xy');
document.getElementById('f').addEventListener('submit', e => {
  e.preventDefault();
  document.getElementById('after').classList.add('on');
});
let pageNo = 1;
function draw() {
  document.getElementById('rows').innerHTML =
    [1, 2, 3].map(i => '<tr><td>第' + pageNo + '页第' + i + '行</td></tr>').join('');
  document.getElementById('page').textContent = String(pageNo);
  document.getElementById('next').disabled = pageNo >= 3;
}
document.getElementById('next').addEventListener('click', () => { pageNo += 1; draw(); });
draw();
</script>""",
    "/next.html": """<!doctype html><meta charset="utf-8"><title>第二页</title><h1 id="h">第二页的标题</h1>""",
}
_E2E_SCRIPT = r"""
const out = {goto: await page.goto('__BASE__')};
out.title = await page.title();
out.url = await page.url();
out.visibility = await page.evaluate(() => document.visibilityState);
await page.getByLabel('用户名').fill('demo');
await page.getByPlaceholder('请输入密码').fill('pw');
try {
  await page.getByRole('button', { name: '登录' }).click();
  out.strict = '没报错';
} catch (e) { out.strict = e.code; }
await page.locator('#ok').click();
await page.waitForSelector('#after', { state: 'visible' });
out.welcome = await page.locator('#after').innerText();
out.typed = (await page.locator('#u').inputValue()) + '/' + (await page.locator('#p').inputValue());
await page.locator('#cb').uncheck();
out.checked = await page.locator('#cb').isChecked();
await page.locator('#sel').selectOption({ label: '乙' });
out.selected = await page.locator('#sel').inputValue();
const rows = [];
for (let i = 0; i < 5; i++) {
  rows.push(...await page.locator('#rows tr').allInnerTexts());
  if (!(await page.locator('#next').isEnabled())) break;
  await page.locator('#next').click();
  await page.waitForFunction(n => document.getElementById('page').textContent === String(n), i + 2, { timeout: 5000 });
}
out.rows = rows;
out.hits = await page.evaluate(() => window.__hits);
try {
  await page.locator('#under').click({ timeout: 1500 });
  out.blocked = '没报错';
} catch (e) { out.blocked = e.code; }
const snap = await page.snapshot();
out.snapRef = /[^\n]*用户名[^\n]*\[ref=(e\d+)\]/.exec(snap)?.[1] || null;
if (out.snapRef) {
  await page.locator(out.snapRef).fill('by-ref');
  out.byRef = await page.locator('#u').inputValue();
}
console.log('e2e-log');
return out;
"""
_FAIL_SCRIPT = """
await page.goto('__BASE__next.html');
await page.locator('#missing').click({ timeout: 1000 });
return '到不了这里';
"""


def _image_pids(image):
    """这个可执行文件名当前的进程号集合（只读查询 tasklist）。"""
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % image, "/FO", "CSV", "/NH"], capture_output=True,
                         creationflags=subprocess.CREATE_NO_WINDOW).stdout
    pids = set()
    for line in out.decode("mbcs", "replace").splitlines():
        parts = line.split('","')
        if len(parts) > 1 and parts[0].strip('"') == image:
            pids.add(int(parts[1]))
    return pids


def _listening(port):
    """本机有没有进程在这个端口上听：只看 netstat 的监听表，不去连它。"""
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                         creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return any(re.search(r":%d\s+\S+\s+LISTENING\s" % port, line)
               for line in out.decode("mbcs", "replace").splitlines())


def _tail(path):
    try:
        with open(path, "rb") as f:
            return f.read()[-600:].decode("utf-8", "replace")
    except OSError:
        return "（没有输出）"


class _PageHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = _PAGES.get(urlsplit(self.path).path, "").encode("utf-8")
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, *a):
        pass


class _PageServer:
    """测试页：只听本机回环的一个空闲端口。"""

    def __init__(self):
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _PageHandler)
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)

    @property
    def base(self):
        return "http://127.0.0.1:%d/" % self._srv.server_address[1]

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


class _Host:
    """隔离的 Electron 宿主：起、等它自报、收尾。子进程的环境变量只有运行必需的那几项，
    用户目录与临时目录全指到沙箱里。"""

    def __init__(self, box, url):
        self.box, self.url = box, url
        self.report = os.path.join(box, "report.json")
        self.err = os.path.join(box, "host.err")
        self.proc = None
        self.leftover = set()
        self._before = _image_pids("electron.exe")

    def start(self):
        user = os.path.join(self.box, "user")
        os.makedirs(user)
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT") if os.environ.get(k)}
        for k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "TEMP", "TMP"):
            env[k] = os.path.join(self.box, "env", k.lower())
            os.makedirs(env[k])
        argv = [ELECTRON, E2E_HOST, json.dumps({"userData": user, "url": self.url, "report": self.report})]
        with open(self.err, "wb") as err:
            self.proc = subprocess.Popen(argv, env=env, cwd=self.box, creationflags=subprocess.CREATE_NO_WINDOW,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
        deadline = time.monotonic() + 45.0
        while time.monotonic() < deadline:
            rep = self._read_report()
            if rep is not None:
                assert "error" not in rep, "隔离宿主起不来：%s" % rep.get("error")
                return rep
            if self.proc.poll() is not None:
                break
            time.sleep(0.1)
        raise AssertionError("隔离宿主没起来（退出码 %s）：%s" % (self.proc.poll(), _tail(self.err)))

    def _read_report(self):
        try:
            with open(self.report, encoding="utf-8") as f:
                return json.loads(f.read())
        except (OSError, ValueError):       # 还没写出来，或者正写到一半
            return None

    def stop(self):
        """结束宿主并等它的进程全退；没退的记进 leftover，由夹具断言。"""
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        deadline = time.monotonic() + 10.0
        while True:
            self.leftover = _image_pids("electron.exe") - self._before
            if not self.leftover or time.monotonic() >= deadline:
                break
            time.sleep(0.2)


class _E2E:
    """端到端夹具交出的东西：宿主的自报、测试页基址、套着真实路由的 Flask 客户端、推给前端的帧。"""


@pytest.fixture
def guest(tmp_path, monkeypatch):
    """真实的网页视图。起任何进程之前先自证落点在沙箱里；收尾时核对没有留下进程、调试口没被动过。"""
    assert any(_cf._under(r, str(tmp_path)) for r in _cf.allowed_temp_roots()), tmp_path
    if not (os.path.isfile(ELECTRON) and os.path.isfile(E2E_HOST)):
        pytest.skip("本机没有 Electron 运行时（electron/node_modules 未安装）")
    pages = _PageServer().start()
    host = _Host(str(tmp_path), pages.base)
    listening = _listening(9222)
    try:
        rep = host.start()
        # 隔离由被测进程自己报：用户数据目录就是沙箱里那一个，它看到的用户目录与临时目录都在沙箱里，
        # 调试口是它自选的，窗口从没显示过
        box = os.path.normcase(os.path.realpath(str(tmp_path)))

        def inside(p):
            return os.path.normcase(os.path.realpath(str(p))).startswith(box + os.sep)

        assert inside(os.path.join(box, "user")) and not inside(os.path.dirname(box))   # 判定函数自己会报「不在内」
        assert inside(rep["userData"]) and os.path.basename(os.path.normpath(rep["userData"])) == "user", rep
        assert set(rep["seen"]) == {"homedir", "tmpdir", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "TEMP", "TMP", "HOME"}
        assert all(inside(p) for p in rep["seen"].values()), rep
        assert rep["port"] != 9222 and rep["guestUrl"] == pages.base, rep
        assert rep["visible"] is False and rep["focused"] is False, rep
        monkeypatch.setenv("FC_CDP_PORT", str(rep["port"]))
        monkeypatch.setattr(cdp, "_DEBUG_PORT", rep["port"])
        assert cdp.find_cdp() == rep["port"]
        frames = []
        monkeypatch.setattr(ab, "_broadcast_to_ai", frames.append)
        _forget_guest()
        app = flask.Flask("e2e")
        app.register_blueprint(ab.ai_browser_bp)
        g = _E2E()
        g.report, g.base, g.client, g.frames = rep, pages.base, app.test_client(), frames
        yield g
    finally:
        _forget_guest()
        host.stop()
        pages.stop()
        assert _listening(9222) == listening, "端到端跑完，9222 的监听状态变了"
        assert not host.leftover, "隔离宿主留下了进程：%s" % sorted(host.leftover)


def _forget_guest():
    ab._live_close()
    with ab._lock:
        ab._state.update(target_id=None, wc_id=None, ts=0.0)
    ab._refs.reset()


def _attach(g, body):
    return g.client.post("/api/ai_browser/attach", json=body).get_json()


def _script(g, text):
    return g.client.post("/api/ai_browser/script", json={"script": text.replace("__BASE__", g.base),
                                                        "timeout": 90}).get_json()


@need_node
def test_end_to_end_on_a_real_webview(guest):
    """真实网页视图上：登记的三道校验、按标签 / 占位符 / 角色定位、可信输入、严格模式、遮挡、引用号。"""
    g, rep = guest, guest.report
    host_page = next(t["id"] for t in cdp.list_targets(rep["port"]) if t.get("type") == "page")
    assert "partition" in _attach(g, {"wc_id": rep["wcId"], "target_id": rep["targetId"],
                                      "partition": "persist:webtabs"})["err"]
    assert "type=webview" in _attach(g, {"wc_id": 1, "target_id": host_page,
                                         "partition": "persist:fc-ai-browser"})["err"]
    assert _attach(g, {"wc_id": rep["wcId"], "target_id": rep["targetId"],
                       "partition": "persist:fc-ai-browser"}) == {"ok": True}
    r = _script(g, _E2E_SCRIPT)
    assert r["ok"] is True and r["ran"] is True, r
    v = r["result"]
    assert v["goto"] == {"url": g.base, "title": "端到端", "loaded": True}
    assert (v["title"], v["url"]) == ("端到端", g.base)
    assert v["typed"] == "demo/pw" and v["welcome"] == "欢迎回来"
    assert v["strict"] == "strict" and v["blocked"] == "blocked"
    assert v["checked"] is False and v["selected"] == "b"
    assert v["rows"] == ["第%d页第%d行" % (p, i) for p in (1, 2, 3) for i in (1, 2, 3)]
    assert v["byRef"] == "by-ref" and v["snapRef"].startswith("e")
    # 可信输入：鼠标与键盘触发的每一记页面都记成 isTrusted。下拉框改值走的是设值（页面收到的是脚本派发的
    # 事件）——如实钉住它不是可信事件，不混进上面那一句
    hits = {(t, i): trusted for t, i, trusted in v["hits"]}
    assert hits[("click", "ok")] and hits[("input", "u")] and hits[("input", "p")]
    assert hits[("change", "cb")]
    assert [trusted for t, i, trusted in v["hits"] if (t, i) == ("click", "next")] == [True, True]
    assert all(trusted for (_t, i), trusted in hits.items() if i != "sel"), v["hits"]
    assert hits[("change", "sel")] is False
    # 从没显示过的窗口里网页视图仍按可见算：输入走的是与产品壳最小化时同一条路
    assert v["visibility"] == "visible"
    assert "[log] e2e-log" in r["logs"] and r["images"] == [] and r["error"] is None
    assert r["n_steps"] == len(r["steps"]) == 31 and r["elapsed"] < 30.0
    ops = [f["op"] for f in g.frames if f.get("action") == "ai_browser_op"]
    assert ops[:2] == ["script", "navigate"] and {"click", "type", "select", "wait"} <= set(ops)


@need_node
def test_end_to_end_failure_brings_back_the_scene(guest):
    """动作等不到：带回错误码、第几步、只有脚本自己的 JS 栈，和失败之后页面的现场。"""
    g, rep = guest, guest.report
    assert _attach(g, {"wc_id": rep["wcId"], "target_id": rep["targetId"],
                       "partition": "persist:fc-ai-browser"}) == {"ok": True}
    r = _script(g, _FAIL_SCRIPT)
    assert r["ran"] is False and r["result"] is None
    e = r["error"]
    assert e["code"] == "not-found" and e["op"] == "click" and e["step"] == 2, e
    assert "#missing" in e["message"] and "没有匹配的元素" in e["message"]
    assert "第二页的标题" in r["scene"]
    assert "script.js" in e["stack"] and "worker" not in e["stack"], e.get("stack")


_BREADTH_SCRIPT = r"""
const out = {};
const cards = page.locator('.card');
out.count = await cards.count();
out.filter = [await cards.filter({ visible: true }).count(), await cards.filter({ hasText: '丙' }).count(),
              await cards.filter({ has: page.locator('a[href="/b"]') }).count()];
out.picks = [await cards.first().locator('a').innerText(), await cards.nth(1).locator('a').innerText(),
             await cards.last().locator('a').innerText()];
out.texts = await cards.locator('a').allTextContents();
out.reads = [await page.locator('#t').textContent(), await page.locator('#t').innerText(),
             await page.locator('#q').getAttribute('data-x'), await page.locator('#q').getAttribute('data-none'),
             await cards.nth(1).isVisible(), await page.locator('#q').isVisible(), await cards.nth(1).isEnabled()];
out.evalOn = await page.locator('#q').evaluate(el => el.value + '!');
out.evalArg = await page.locator('#q').evaluate((el, n) => el.tagName.repeat(n), 2);
out.evalAll = await cards.locator('a').evaluateAll(els => els.map(e => e.getAttribute('href')));
out.entries = [await page.getByRole('link').count(), await page.getByText('加粗').count(),
               await page.getByTitle('提示').count(), await page.getByAltText('标志图片').count(),
               await page.getByTestId('card-a').count(), await page.getByRole('button', { name: '登录' }).count()];
await page.locator('#cb2').check();
await page.locator('#r2').check();
out.checked = [await page.locator('#cb2').isChecked(), await page.locator('#r1').isChecked(),
               await page.locator('#r2').isChecked()];
await page.locator('#q').press('End');
await page.keyboard.type('99');
out.typedKey = await page.locator('#q').inputValue();
await page.keyboard.press('Shift+Tab');
out.focus = await page.evaluate(() => document.activeElement.getAttribute('href'));
await page.locator('#ok2').hover();
out.hover = await page.evaluate(() => document.querySelector('#ok2').matches(':hover'));
await page.locator('#ok2').dblclick();
await page.locator('#far').scrollIntoViewIfNeeded();
out.scrollY = await page.evaluate(() => Math.round(window.scrollY));
await page.mouse.move(400, 300);
await page.mouse.wheel(0, -400);
await page.waitForTimeout(150);
out.wheel = await page.evaluate(() => [Math.round(window.scrollY), window.__wheel, window.__dbl]);
await page.mouse.click(5, 5);
out.hiddenWait = await page.waitForSelector('#after', { state: 'hidden' }).then(() => 'ok', e => e.code);
out.visibleWait = await page.waitForSelector('#after', { state: 'visible', timeout: 800 }).then(() => 'ok', e => e.code);
await page.waitForTimeout(30);
await page.waitForLoadState('load');
out.console = await page.console({ tail: 20 });
out.goto2 = await page.goto('__BASE__next.html');
await page.back();
out.backUrl = (await page.waitForURL('__BASE__', { timeout: 5000 }), await page.url());
await page.forward();
out.forwardUrl = (await page.waitForURL('**/next.html', { timeout: 5000 }), await page.url());
await page.reload();
out.reloadTitle = await page.title();
out.network = await page.network({ seconds: 30 });
return out;
"""


@need_node
def test_end_to_end_reads_filters_navigation_and_keys(guest):
    """真页面上把读取项、过滤与挑序号、入口定位器、勾选、按键、悬停、双击、滚动、等待与前进后退各过一遍。"""
    g, rep = guest, guest.report
    assert _attach(g, {"wc_id": rep["wcId"], "target_id": rep["targetId"],
                       "partition": "persist:fc-ai-browser"}) == {"ok": True}
    r = _script(g, _BREADTH_SCRIPT)
    assert r["ran"] is True, r
    v = r["result"]
    assert v["count"] == 3 and v["filter"] == [2, 1, 1]
    assert v["picks"] == ["甲", "乙", "丙"] and v["texts"] == ["甲", "乙", "丙"]
    assert v["reads"] == [" 文本 加粗 ", "文本 加粗", "xy", None, False, True, True]
    assert (v["evalOn"], v["evalArg"]) == ("v1!", "INPUTINPUT") and v["evalAll"] == ["/a", "/b", "/c"]
    assert v["entries"] == [2, 1, 1, 1, 1, 2]
    assert v["checked"] == [True, False, True] and v["typedKey"] == "v199" and v["focus"] == "/c"
    assert v["hover"] is True and v["scrollY"] > 2000
    # 滚轮滚在鼠标刚挪到的地方，页面收到的是可信的 wheel 事件；双击到了页面
    assert v["wheel"][0] < v["scrollY"] and v["wheel"][1] == [True] and v["wheel"][2] == 1
    assert (v["hiddenWait"], v["visibleWait"]) == ("ok", "timeout")
    assert "页面日志-xy" in v["console"] and "next.html" in v["network"]
    assert v["goto2"] == {"url": g.base + "next.html", "title": "第二页", "loaded": True}
    assert v["backUrl"] == g.base and v["forwardUrl"] == g.base + "next.html"
    assert v["reloadTitle"] == "第二页" and r["error"] is None


@need_node
def test_end_to_end_screenshot_brings_the_image_back(guest):
    """真页面上截一张：图随结果的 images 回模型，文件落在数据目录的 ai_browser 下；脚本只拿到路径与说明。
    这里不做导航——窗口不可见期间导航过的页面截不出图，那是产品壳记在案的已知限制。"""
    g, rep = guest, guest.report
    assert _attach(g, {"wc_id": rep["wcId"], "target_id": rep["targetId"],
                       "partition": "persist:fc-ai-browser"}) == {"ok": True}
    r = _script(g, "const shot = await page.screenshot(); return { shot, hasImage: 'image' in shot };")
    assert r["ran"] is True and r["error"] is None, r
    v = r["result"]
    assert v["hasImage"] is False and set(v["shot"]) == {"path", "text"}
    assert len(r["images"]) == 1 and r["images"][0]["path"] == v["shot"]["path"]
    shot = os.path.realpath(v["shot"]["path"])
    assert _cf._under(os.environ["FC_STATE_DIR"], shot) and os.path.basename(os.path.dirname(shot)) == "ai_browser"
    png = b"\x89PNG\r\n\x1a\n"
    with open(shot, "rb") as f:
        assert f.read(8) == png
    assert base64.b64decode(r["images"][0]["image"])[:8] == png and len(r["images"][0]["image"]) > 1000


@need_node
def test_end_to_end_same_document_navigation_returns_at_once_and_keeps_refs(guest):
    """只改 hash 的导航：真 Chromium 的回执里没有 loaderId——脚本立刻拿到手往下走，上一份快照的引用号照常能用；
    file / javascript / data 这类协议的网址进不来，页面停在原地，脚本拿到的是 nav 错（按 e.code 分支）。"""
    g, rep = guest, guest.report
    assert _attach(g, {"wc_id": rep["wcId"], "target_id": rep["targetId"],
                       "partition": "persist:fc-ai-browser"}) == {"ok": True}
    r = _script(g, """
const snap = await page.snapshot();
const ref = /[^\\n]*用户名[^\\n]*\\[ref=(e\\d+)\\]/.exec(snap)[1];
const t = Date.now();
const nav = await page.goto('__BASE__#frag');
const ms = Date.now() - t;
await page.locator(ref).fill('hash-nav');
const blocked = [];
for (const bad of ['file:///C:/Windows/win.ini', 'javascript:void(0)', 'data:text/html,hi']) {
  blocked.push(await page.goto(bad).then(() => '没报错', e => e.code + ' ' + e.message.slice(0, 17)));
}
return { nav, ms, blocked, url: await page.url(), typed: await page.locator('#u').inputValue() };
""")
    assert r["ran"] is True and r["error"] is None, r
    v = r["result"]
    assert v["nav"] == {"url": g.base + "#frag", "title": "端到端", "loaded": True}
    assert v["ms"] < 2000 and v["typed"] == "hash-nav", v
    assert v["blocked"] == ["nav 只接受 http/https 网址"] * 3, v
    assert v["url"] == g.base + "#frag"


@need_node
def test_end_to_end_offscreen_detection_cannot_be_bypassed_from_a_script(guest):
    """离屏造物：脚本经 page.evaluate 或定位器上的 evaluate 把元素藏到视口外，都会被拦下并报 offscreen
    ——脚本工具不开绕过去的口子。"""
    g, rep = guest, guest.report
    assert _attach(g, {"wc_id": rep["wcId"], "target_id": rep["targetId"],
                       "partition": "persist:fc-ai-browser"}) == {"ok": True}
    hidden = "const d = document.createElement('div'); d.className = 'stashed'; " \
             "d.style.cssText = 'position:fixed;left:-9999px;top:0;width:60px;height:20px'; " \
             "d.textContent = '藏起来的东西'; %s.appendChild(d); return 'made';"
    r = _script(g, "const out = {};\n"
                   "const caught = p => p.then(() => '没报错', e => e.code);\n"
                   "out.visible = await page.evaluate(() => {\n"
                   "  const d = document.createElement('div'); d.textContent = '看得见的';\n"
                   "  document.getElementById('f').appendChild(d); return 'made';\n"
                   "}).then(() => '没报错', e => e.code);\n"
                   "out.read = await page.evaluate(() => document.querySelector('#f').lastChild.textContent)\n"
                   "  .then(v => v, e => e.code);\n"
                   "out.pageEval = await page.evaluate(() => { %s })\n"
                   "  .then(() => '没报错', e => [e.code, e.message]);\n"
                   "out.locEval = await caught(page.locator('#f').evaluate(el => { %s }));\n"
                   "out.left = await page.locator('.stashed').count();\n"
                   "out.stillHidden = await caught(page.evaluate(() => 1));\n"
                   "await page.locator('#u').fill('still-works');\n"
                   "out.typed = await page.locator('#u').inputValue();\n"
                   "return out;\n" % (hidden % "document.body", hidden % "el"))
    assert r["ran"] is True and r["error"] is None, r
    v = r["result"]
    # 在看得见的地方建元素、读页面：不碍事
    assert v["visible"] == "没报错" and v["read"] == "看得见的", v
    assert v["pageEval"][0] == "offscreen" and v["locEval"] == "offscreen", v
    assert "用户看不见的地方" in v["pageEval"][1] and "不会自动撤销" in v["pageEval"][1], v
    # 藏起来的两个留在页面上（检测只报错、不替脚本回滚）：之后每次页内执行都带着「上轮残留」继续被拦，
    # 真实输入的动作不受影响
    assert v["left"] == 2 and v["stillHidden"] == "offscreen" and v["typed"] == "still-works", v
