# -*- coding: utf-8 -*-
"""冷启动探针：静态服务 repo 根 + headless Chrome CDP，验证 module 加载/顶层执行。

不依赖运行中的应用、不耗 CLI 额度。模板占位符在内存中替换（不改仓库文件）。

全盘模块化阶段 3 之后：index.html 只引一个入口（web/js/main.js），模块导出不再上
window。探针以回归模式（?regression=1）打开页面——入口据此动态 import
web/js/regress.js，把回归取用的名字挂回 window；就绪判据是两个标志：
window.__FC_BOOTED__（入口模块图求值完成）与 window.__FC_REGRESS_READY__。
就绪后再逐个核回归名单（regress.js 的 LIVE 数组）在 window 上可达——名字对不上
（源码改了导出名、regress.js 没重新生成）在这里就是 FAIL，不用等 L2 连真应用。

cdp_lib.Page（L1/L2 的 headless 页）与 L1 的运行期检查复用本文件的 READY 与
regress_names：探针跑得通，即证明那两处在真实页面上可达。
"""
import http.server
import json
import os
import re
import socket
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
REGRESS_JS = os.path.join(ROOT, "web", "js", "regress.js")

# 测试产物不落 C 盘（2026-11-26 用户令）。本文件不导入 app_state（不依赖后端），
# 直接 `python` 跑时测试隔离不生效——Chrome 的 profile 目录自己钉进工程内
# .temp\，要另指位置用 FC_TEST_TMP（与 app_state._fc_test_isolation 同口径）。
# cdp_lib.Page（L1/L2 的 headless 页）经 tmp_base() 用同一个根
_TMP_BASE = os.environ.get("FC_TEST_TMP") or os.path.join(ROOT, ".temp")
_NT = os.name == "nt"       # 按进程号杀整棵树的写法只在 Windows 上有；测试里换成 True / False 把两条分支都走一遍


def tmp_base():
    """本套回归脚本的临时目录根（一定在工程内，绝不回退系统临时目录）。"""
    try:
        os.makedirs(_TMP_BASE, exist_ok=True)
        if not os.access(_TMP_BASE, os.W_OK):
            raise OSError("不可写")
    except OSError as _e:
        raise RuntimeError("回归脚本的临时目录建不出来：%s（%s）" % (_TMP_BASE, _e))
    return _TMP_BASE


def kill_tree(proc):
    """收掉自己起的 headless 浏览器：按进程号杀整棵进程树。

    只终止启动器不够：浏览器是多进程的，启动器退了、渲染 / GPU / crashpad 子进程会留着，profile 目录被占着删不掉。
    taskkill /T 顺着父子关系找子进程——启动器先退了这条关系就查不到（它报「没有找到进程」，子进程原样留着），
    所以先杀树、再等退出。启动器已经退了就不再按号动：树已经查不到，这个号还可能已经分给了别的进程。
    本函数只对**自己 Popen 出来的** proc 调用——不按名字扫，绝不碰用户的浏览器。"""
    if proc is None:
        return
    if not _NT:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass
        return
    if proc.poll() is None:
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]
REPL = [("__HG_VER__", "reg"), ("__HG_WBASE__", ""),
        ("__HG_WFAMFLAG__", ""), ("__HG_DBGF__", "0")]
READY = "!!(window.__FC_BOOTED__ && window.__FC_REGRESS_READY__)"
# 非回归页（正常使用形态）的就绪判据：只有入口模块图求值完成这一个标志
BOOTED = "!!window.__FC_BOOTED__"
MOUNTS = ("JSON.stringify({booted:!!window.__FC_BOOTED__,regress:!!window.__FC_REGRESS_READY__,"
          "ver:window._HG_VER||'',swHead:String(window.switchTab).slice(0,120)})")

# ---- 启动壳退场 vs 界面可用（2026-12-03 对抗审计 B）----
# 启动壳的 uiOk 兜底超时必须从 load 起算：全盘模块化后入口不阻塞解析，壳脚本在
# HTML 解析到 body 尾就开始计时，按 t0+3s 退场会抢在界面真正可用之前（每请求
# 150ms 时余量只剩 21~102ms，慢机器 / 满载下用户面对一段按钮无响应的静态界面）。
# 观测脚本在文档创建前注入（Page.addScriptToEvaluateOnNewDocument），记两个时刻
# （性能轴，相对文档起点）：界面可用（fc-ui-ready 事件）与壳开始退场（html 加上
# fc-ui-ready 类）。
BOOT_SPLASH_WATCH = (
    "(function(){var s=window.__probeSplash={};"
    "window.addEventListener('fc-ui-ready',function(){s.uiReadyAt=performance.now();});"
    "new MutationObserver(function(){if(s.exitAt==null&&document.documentElement"
    "&&document.documentElement.classList.contains('fc-ui-ready'))s.exitAt=performance.now();})"
    ".observe(document,{subtree:true,attributes:true,attributeFilter:['class']});})();")
BOOT_SPLASH_DONE = "!!(window.__probeSplash&&window.__probeSplash.exitAt!=null)"
BOOT_SPLASH_STATE = "JSON.stringify(window.__probeSplash||{})"

# ---- 模块图失败时的可见提示（2026-12-03 对抗审计 B）----
# 入口只有一个模块图：任一模块加载失败或求值期抛错，后面的模块（含 init.js）都不
# 执行，整页不可操作——原来 81 个标签各自独立，同样的故障只坏一个功能。index.html
# 的自愈脚本重载一次仍失败时必须给出 #fcBootError（原来是静默死页）。
BOOT_ERROR = "!!document.getElementById('fcBootError')"
BOOT_ERROR_STATE = ("JSON.stringify({booted:!!window.__FC_BOOTED__,"
                    "text:((document.getElementById('fcBootError')||{}).textContent||''),"
                    "retry:!!document.getElementById('fcBootRetry'),"
                    "reloaded:sessionStorage.getItem('__fc_boot_reload')==='1'})")


def _regress_block(name, root=None):
    """从 regress.js 里切出 `const <name> = [ … ];` 或 `= { … };` 那一块的文本。

    默认读模块级的 REGRESS_JS（tests/test_guard_meta.py 把它指到不存在的目录，验证
    读不到名单时探针会红）；root 给了（沙箱）就读那个工程根下的。"""
    try:
        # 运行期取模块全局：上面那条元测试替换的正是它
        path = os.path.join(root, "web", "js", "regress.js") if root else REGRESS_JS
        with open(path, encoding="utf-8") as f:
            src = f.read()
        head = "const %s = " % name
        a = src.index(head)
        close = "];" if src[a + len(head)] == "[" else "};"
        return src[a:src.index(close, a)]
    except (OSError, ValueError) as e:
        # 读不到 / 切不出统一报 RuntimeError：名单是 L1/L2/L3 与本探针的共同前提
        raise RuntimeError("读不到 web/js/regress.js 的 %s（%r）——回归名单不可用" % (name, e))


def regress_names(root=None):
    """web/js/regress.js 挂回 window 的回归名单（它的 LIVE 数组）。

    回归脚本（L1/L2/L3）与探针共用这一份，不另抄名单。root：另一个工程根（沙箱）。"""
    names = re.findall(r"'([^']+)'", _regress_block("LIVE", root))
    if len(names) < 20:
        raise RuntimeError("regress.js 的回归名单只有 %d 个名字——文件可能坏了" % len(names))
    return names


def regress_lazy(root=None):
    """回归名单里的**惰性状态**（regress.js 的 WRITABLE 表：原来是全局 let / 存取器，
    面板构建后才有值）。空后端的探针页上它们就是 undefined——不算挂不上。"""
    return set(re.findall(r"([A-Za-z_$][\w$]*)\s*:\s*set_", _regress_block("WRITABLE", root)))


_EXPORTS = {}


def all_export_names(root=None):
    """全部模块导出名（不含 default）。正常运行时它们**一个都不该**在 window 上。

    L1 的运行期检查原来只查回归名单里的几十个（2026-12-03 对抗审计 D：名单外的导出
    经 globalThis / 别名 / Object.assign 挂回 window，静态检查当时不认这些写法，
    探针层也全绿）。名单现取：有 node 就跑模块图分析器；没有就读快照
    tests/js/dep-graph.json（只对本工程有效——沙箱必须现场分析）。"""
    root = os.path.abspath(root or ROOT)
    if root not in _EXPORTS:
        r = None
        try:
            _tools = os.path.join(ROOT, "tools")
            if _tools not in sys.path:
                sys.path.insert(0, _tools)
            import js_graph
            r = js_graph.analyze(root)
        except Exception:
            r = None
        if not r or not r.get("graph"):
            if root != os.path.abspath(ROOT):
                raise RuntimeError("沙箱里的导出名清单取不到（没有 node，快照只对本工程有效）")
            with open(os.path.join(ROOT, "tests", "js", "dep-graph.json"), encoding="utf-8") as f:
                r = {"graph": json.load(f).get("graph", {})}
        names = set()
        for info in r["graph"].values():
            names.update(info.get("exports") or ())
        names.discard("default")
        if len(names) < 100:
            raise RuntimeError("模块导出名只有 %d 个——分析器 / 快照可能坏了，这项检查会空转" % len(names))
        _EXPORTS[root] = names
    return _EXPORTS[root]


def export_leak_expr(names):
    """在页面上求值的表达式：给定名字里，出现在 window 上、但**不出现在干净浏览器
    全局上**的 → {名字: typeof}。

    基线取自一个 about:blank 的隐藏 iframe（没有任何页面脚本跑过的全局对象）——导出
    名里有与 window 内建同名的（直接看 typeof 会把它们算成泄漏）。与挂上去的写法
    无关：赋值 / 别名 / Object.assign / Reflect.set / defineProperty 全都查得到。
    另一类假阳性也要排：带 id 的元素自动成为 window 的命名属性（`window.tabs` 就是
    `<div id="tabs">`）——导出名恰好与某个 id 同名时（portList / tabs / termArea），
    值是该元素本身的算命名访问，不算泄漏。"""
    return ("(function(){var names=%s;var f=document.createElement('iframe');f.style.display='none';"
            "document.body.appendChild(f);var base=f.contentWindow;var out={};"
            "for(var i=0;i<names.length;i++){var n=names[i];var v=window[n];var t=typeof v;"
            "if(t==='undefined'||typeof base[n]!=='undefined')continue;"
            "if(v instanceof Element&&v.id===n)continue;out[n]=t;}f.remove();"
            "return JSON.stringify(out);})()" % json.dumps(sorted(names)))


def types_expr(names, lazy=()):
    """在页面上求值的表达式：回归名单里每个名字在 window 上的 typeof。

    惰性状态只报属性在不在（'present' / 'absent'）——它们的值本来就要等面板构建。"""
    return ("JSON.stringify(Object.fromEntries(%s.map(function(n){return [n,%s.includes(n)"
            "?(Object.getOwnPropertyDescriptor(window,n)?'present':'absent')"
            ":typeof window[n]];})))" % (json.dumps(names), json.dumps(sorted(lazy))))


def unreachable(types):
    """没挂上的名字：惰性状态要求属性存在，其余要求 typeof 是 function / object。"""
    return sorted(n for n, t in types.items()
                  if t not in ("function", "object", "present"))


def reply_error(msg, method):
    """调试口对一条请求回的是错误包（上下文没了、目标被导走了之类）时，返回说得出是哪条请求、什么错的一句话；
    正常应答返回 None。错误包里没有结果：当空结果往下走的话，等就绪的那一段只会哑等到超时，说不出出了什么事。"""
    if "error" not in msg:
        return None
    return "%s 回了错误：%s" % (method, json.dumps(msg["error"], ensure_ascii=False)[:300])


def _free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


class _Server(socketserver.ThreadingTCPServer):
    """探针的桩。监听队列放大（库里默认 5，Windows 上实际装得下十二条在等的连接）：页面加载高峰几十条连接
    同时到、接连接的线程排在几十个刚起的处理线程后面抢不到解释器锁时，等着的连接一满，后来的就被回绝
    （页面报 net::ERR_CONNECTION_REFUSED）或握手请求被丢（net::ERR_CONNECTION_TIMED_OUT，等满重传才报）。"""

    request_queue_size = 256
    daemon_threads = True


def _find_chrome():
    for p in CHROME_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def _make_handler(port, fault=(), delay=0.0, inline_worker=False, root=None):
    """fault：这些模块（相对 web/，如 'js/harness/fx.js'）一律返回顶层抛错的脚本——
    模拟打包漏文件 / 被安全软件隔离之后剩下的半个模块图。delay：静态资源每个请求
    的额外延迟（秒），模拟慢加载。inline_worker：/api/worker_endpoint 回
    offload=false（未分离形态——启动壳不必等 worker，只等界面就绪）。
    root：静态服务的工程根（默认本工程；变异自检传沙箱副本）。"""
    root = root or ROOT

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=root, **kw)

        def log_message(self, *a):
            pass

        def _raw(self, body, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, body=b'{"ok": false}'):
            self._raw(body, "application/json")

        def do_GET(self):
            path = self.path.split("?")[0]
            if self.path.startswith("/api/"):
                if inline_worker and path == "/api/worker_endpoint":
                    return self._json(b'{"ok": true, "offload": false}')
                return self._json()
            if path in ("/", ""):
                with open(os.path.join(root, "web", "index.html"), encoding="utf-8") as f:
                    data = f.read()
                for k, v in REPL:
                    data = data.replace(k, v)
                return self._raw(data.encode("utf-8"), "text/html; charset=utf-8")
            if any(path == "/web/" + f for f in fault):
                # 200 + 合法的 JS：模块**加载成功**但求值期抛错（等价于文件半截 /
                # 被改写；404 的效果一样——依赖它的那一支整支不求值）
                return self._raw(b"throw new Error('boot_probe: injected top-level fault');",
                                 "text/javascript; charset=utf-8")
            if delay:
                time.sleep(delay)
            return super().do_GET()

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
            except Exception:
                pass
            return self._json()

    return H


def _boot_failures(events):
    """从 CDP 事件里挑出启动期的异常与模块加载失败，返回 (exceptions, module_errors)。

    模块加载失败有两种报法：模块求值期抛错（进 exceptions），与文件根本没取到。后一种浏览器**不抛异常**——
    入口模块图的某个依赖缺失时整张图链接失败、入口一行都不执行，只在网络层记一条带文件地址的失败。
    那一条也算模块加载失败，不然探针只能说「没就绪」，说不出是哪个文件没加载上。
    页面自己打的 console.error / console.assert 也算异常：有的错误是被 catch 住之后报出来的——没抛到顶上，
    界面照常就绪，只有控制台里留着一条，不看控制台就当没发生。页面正常时不打这两样（空跑是零条），所以全收、
    不作过滤；console.warn 不收——它是提醒，不是失败。"""
    exceptions, module_errors = [], []
    for ev in events:
        m = ev["method"]
        p = ev.get("params", {})
        if m == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails", {})
            exceptions.append({
                "text": d.get("text", ""),
                "desc": ((d.get("exception") or {}).get("description") or "")[:300],
                "url": d.get("url", "")})
        elif m == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
            # 参数各有各的给法：原始值在 value 里，对象与错误只有一段描述文字
            args = p.get("args") or []
            said = " ".join(str(a.get("value") if "value" in a else
                                (a.get("description") or a.get("type") or "")) for a in args)
            frame = ((p.get("stackTrace") or {}).get("callFrames") or [{}])[0]
            exceptions.append({"text": "console." + p.get("type"), "desc": said[:300],
                               "url": frame.get("url", "")})
        elif m == "Log.entryAdded":
            e = p.get("entry", {})
            txt = e.get("text", "") or ""
            low = txt.lower()
            if "module" in low and ("fail" in low or "error" in low):
                module_errors.append(txt[:200])
            elif e.get("source") == "network" and e.get("level") == "error" \
                    and str(e.get("url", "")).split("?")[0].endswith(".js"):
                module_errors.append(("%s %s" % (txt, e.get("url", "")))[:300])
    return exceptions, module_errors


def probe(timeout_s=10.0, fault=(), delay=0.0, splash=False, root=None):
    """返回 {ok, exceptions, module_errors, mounts, regress_total, regress_missing, chrome}。
    ok = 就绪 + 0 异常 + 0 模块加载失败 + 回归名单全部可达。

    root：静态服务的工程根（默认本工程；变异自检传沙箱副本）。

    fault / splash 是两条独立的检查（2026-12-03 对抗审计 B），各自换掉完成判据：
      fault   让指定模块返回顶层抛错的脚本，打开**非回归页**（回归页按设计不自动
              重载、不提示）。ok = 页面给出了 #fcBootError 与重试钮、确实没启动、
              确实重载过一次（sessionStorage 的标志还在）。
      splash  静态资源每个请求延迟 delay 秒、worker 视为就绪，观测启动壳的退场
              时刻与界面可用时刻（返回值 splash = {uiReadyAt, exitAt}，毫秒）。
              ok = 就绪 + 0 异常 + 壳不早于界面可用退场。"""
    chrome = _find_chrome()
    if not chrome:
        return {"ok": False, "skip": "未找到 Chrome/Edge", "exceptions": [], "module_errors": [],
                "regress_missing": []}
    port = _free_port()
    cdp_port = _free_port()
    srv = _Server(
        ("127.0.0.1", port), _make_handler(port, fault=tuple(fault), delay=delay,
                                           inline_worker=splash, root=root))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp(prefix="reg-profile-", dir=tmp_base())
    proc = None
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--remote-debugging-port=%d" % cdp_port,
         "--user-data-dir=%s" % profile, "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ws = None
    try:
        import websocket
        ws_url = None
        for _ in range(80):
            try:
                lst = json.load(urllib.request.urlopen(
                    "http://127.0.0.1:%d/json/list" % cdp_port, timeout=1))
                pages = [t for t in lst if t.get("type") == "page"]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            time.sleep(0.2)
        if not ws_url:
            return {"ok": False, "skip": "CDP 连接失败", "exceptions": [], "module_errors": [],
                    "regress_missing": []}
        ws = websocket.create_connection(ws_url, timeout=5)
        mid = [0]
        events = []

        def send(method, params=None, timeout=30):
            mid[0] += 1
            ws.send(json.dumps({"id": mid[0], "method": method, "params": params or {}}))
            end = time.time() + timeout
            ws.settimeout(0.4)
            while time.time() < end:
                try:
                    msg = json.loads(ws.recv())
                except websocket.WebSocketTimeoutException:
                    continue
                except Exception:
                    raise
                if msg.get("id") == mid[0]:
                    bad = reply_error(msg, method)
                    if bad:
                        raise RuntimeError(bad)
                    return msg.get("result") or {}
                if "method" in msg:
                    events.append(msg)      # 等应答期间收到的事件不能丢
            raise TimeoutError(method)

        send("Runtime.enable")
        send("Log.enable")
        send("Page.enable")
        if splash:
            # 观测脚本要在文档创建之前就位：对之后的每次导航（含自愈重载）都生效
            send("Page.addScriptToEvaluateOnNewDocument", {"source": BOOT_SPLASH_WATCH})
        # 两种检查都打开**非回归页**：回归页按设计不自动重载、不提示，启动壳也是
        # 直接摘掉的（见 index.html 壳脚本开头）
        send("Page.navigate", {"url": "http://127.0.0.1:%d/%s" % (port, "?regression=1" if not (fault or splash) else "")})
        done = BOOT_ERROR if fault else (BOOTED if splash else READY)
        end = time.time() + timeout_s
        ws.settimeout(0.4)
        ready_at = None
        splash_at = None          # 壳开始退场的那一刻（splash 模式）
        next_poll = time.time() + 1.0
        next_splash = 0.0
        fails = 0
        last_err = None         # 最后一次求值没成的原因（没就绪的报告里带着，省得只会说「没就绪」）
        while time.time() < end:
            try:
                msg = json.loads(ws.recv())
            except websocket.WebSocketTimeoutException:
                msg = None
            except Exception:
                break
            if msg is not None and "method" in msg:
                events.append(msg)
            now = time.time()
            if ready_at is None and now >= next_poll:
                next_poll = now + 0.5
                try:
                    r = send("Runtime.evaluate", {"expression": done, "returnByValue": True}, timeout=3)
                    fails = 0
                    if (r.get("result") or {}).get("value") is True:
                        ready_at = time.time()
                except Exception as e:
                    # fault 模式下页面会自愈重载：撞上导航的那一次求值失败是正常的，
                    # 接着等新文档；连续失败才当作页面 / 连接坏了
                    fails += 1
                    last_err = "%s %s" % (type(e).__name__, str(e)[:300])
                    if fails >= 4:
                        break
            if ready_at is not None:
                if splash and splash_at is None and now >= next_splash:
                    next_splash = now + 0.5
                    try:
                        r = send("Runtime.evaluate", {"expression": BOOT_SPLASH_DONE, "returnByValue": True}, timeout=3)
                        if (r.get("result") or {}).get("value") is True:
                            splash_at = time.time()
                    except Exception:
                        pass
                # 就绪后留一小段时间收集尾随异常（动态 import 的 regress.js、首屏异步
                # 回调）；splash 模式要等到壳真的退场（最短展示 3 秒）之后再留半秒。
                # 「就绪」判的是 worker（__FC_BOOTED__），早于界面可用——整份套件满载时
                # 界面可用可能十几秒才来，兜底要盖过它（配合 M04d 的 75 秒窗口）
                waited = now - ready_at
                if (not splash and waited > 1.5) or \
                        (splash and ((splash_at is not None and now - splash_at > 0.5) or waited > 30)):
                    break
        exceptions, module_errors = _boot_failures(events)

        def _state(expr):
            try:
                ev = send("Runtime.evaluate", {"expression": expr, "returnByValue": True})
            except (RuntimeError, TimeoutError):
                # 页面没起来的时候取不到状态是常态：报告照出，原因在 last_error 里
                return None
            return json.loads((ev.get("result") or {}).get("value") or "null")

        out = {"exceptions": exceptions, "module_errors": module_errors, "chrome": chrome,
               "ready": ready_at is not None, "regress_missing": [], "last_error": last_err}
        if fault:
            # 注入的 throw 本身会进 exceptions——这条检查的判据是「页面有没有把失败
            # 说出来」，不是「有没有异常」
            st = _state(BOOT_ERROR_STATE) or {}
            out["boot_error"] = st
            out["ok"] = bool(ready_at is not None and "界面脚本未能启动" in (st.get("text") or "")
                             and st.get("retry") and st.get("booted") is False
                             and st.get("reloaded") is True)
            return out
        mounts = _state(MOUNTS) or {}
        mounts["ready"] = ready_at is not None
        out["mounts"] = mounts
        if splash:
            sp = _state(BOOT_SPLASH_STATE) or {}
            out["splash"] = sp
            # 壳开始退场不许早于界面可用（留 10ms 给 MutationObserver 的微任务延迟）
            out["ok"] = bool(ready_at is not None and not exceptions and not module_errors
                             and sp.get("uiReadyAt") is not None and sp.get("exitAt") is not None
                             and sp["exitAt"] >= sp["uiReadyAt"] - 10)
            return out
        # 回归名单逐个核：挂不上就是 FAIL（原因写进 missing，不让人去猜）
        names = regress_names(root)
        try:
            missing = unreachable(_state(types_expr(names, regress_lazy(root))) or {})
        except ValueError:
            missing = names[:]
        out.update(regress_total=len(names), regress_missing=missing)
        out["ok"] = not exceptions and not module_errors and ready_at is not None and not missing
        return out
    finally:
        try:
            if ws is not None:
                ws.close()
        except Exception:
            pass
        kill_tree(proc)
        try:
            srv.shutdown()
        except Exception:
            pass
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    print(json.dumps(probe(), ensure_ascii=False, indent=2))
