# -*- coding: utf-8 -*-
"""模块化回归测试公共库：CDP 连接、求值、错误收集、等待、截图。

依赖项目自带 src/harness/devtools_cdp.py（无第三方向依赖）。
前置：前端控制台应用运行中，`endpoint.json` 里有它的地址。

**不直连工具的 CDP 口**（a706 评审 B1-2）：原来 `PORT` 默认 9222、
`_app_url()` 第一步就是 `dc.list_targets(9222)`，既绕过调用方白名单去碰真实
工具，又把「应用每次启动随机端口」的约束写死成 9222。现在一律从锚点
`endpoint.json` 取后端地址；`REGRESSION_CDP_PORT` 只在**显式设置**时才用，
且被当成独立实验实例的端口（不读 9222 默认值）。

**回归取用名**（全盘模块化阶段 3）：模块导出不再上 window。默认的 headless 模式
以 `?regression=1` 打开页面，入口据此加载 web/js/regress.js，把回归脚本取用的
名字挂回 window（名单见该文件）；就绪判据是 boot_probe.READY（入口求值完成 +
回归入口挂好）。`real` 模式（显式端口）连的是用户正在用的窗口——它没带回归
参数，回归名字不可用，只适合纯 DOM 的只读检查。
"""
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import shutil
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.harness import devtools_cdp as dc          # noqa: E402
import boot_probe as _bp                             # noqa: E402

# 页面就绪判据与冷启动探针是同一个字符串：探针（静态服务 + headless）跑得通，
# 即证明它在真实页面上可达。原来是 `typeof connections==='object'`——那是
# classic 时代的全局词法绑定，现在 connections 是 core/util.js 的模块导出、
# 不是全局，照原样判永远不就绪。
READY = _bp.READY
regress_names = _bp.regress_names
regress_lazy = _bp.regress_lazy
types_expr = _bp.types_expr
unreachable = _bp.unreachable

# 只有显式给了端口才用；不给就是 None（headless 模式自己起 Chrome 时另分配）
_raw_port = os.environ.get("REGRESSION_CDP_PORT") or ""
PORT = int(_raw_port) if _raw_port.isdigit() else None
MODE = os.environ.get("REGRESSION_CDP_MODE", "headless")   # headless|real
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]


def _find_chrome():
    for p in CHROME_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def _free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _app_url():
    """用户窗口的地址（headless 用同一后端）。

    **只从锚点 endpoint.json 取**（a706 评审 B1-2）：显式给的
    `REGRESSION_CDP_PORT` 是独立实验实例；默认不去碰任何 9222。
    """
    if PORT:
        try:
            for t in dc.list_targets(PORT):
                if t.get("type") == "page" and t.get("url", "").startswith("http"):
                    return t["url"]
        except Exception:
            pass
    try:
        # 锚点 = 固定公式（与 app_state._anchor_dir 同步；FC_STATE_DIR 覆盖口）。
        # 2026-11-23 总审计 a686-A9：原还有「找不到就看 ~/.serialconsole_pro」
        # 的旧目录兜底——该目录 a686 已退役，用户令「不看历史位置、不做兼容」。
        #
        # **测试自隔离会把 FC_STATE_DIR 改到沙箱**（app_state._fc_test_isolation），
        # 沙箱里没有真实应用写的 endpoint.json——这是回归套件的第二道阻断
        # （2026-11-30 评审 P1-1 后半）：守卫不再误拦了，但地址解析拿不到。
        # 真跑回归时用的是**用户正在运行的那个应用**，它的锚点在真实位置；
        # 所以这里在沙箱形态下回落到真实锚点（与 app_state 同一公式，只是不带
        # FC_STATE_DIR 覆盖）。**只读**，不写任何东西。
        _cand = []
        _fs = os.environ.get("FC_STATE_DIR")
        if _fs:
            _cand.append(os.path.join(_fs, "endpoint.json"))
        _cand.append(os.path.join(
            os.environ.get("APPDATA") or os.path.expanduser("~"),
            "frontend-console-shell", "backend", "endpoint.json"))
        ep = next((p for p in _cand if os.path.isfile(p)), _cand[0])
        with open(ep, encoding="utf-8") as f:
            u = (json.load(f) or {}).get("url") or ""
        if u.startswith("http"):
            return u
    except Exception:
        pass
    return os.environ.get("REGRESSION_APP_URL", "")
ARTIFACTS = os.path.join(_HERE, "artifacts")


def artifact_dir():
    """本次运行的产物目录（tests/regression/artifacts/<ts>）。"""
    import datetime
    d = os.path.join(ARTIFACTS, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(d, exist_ok=True)
    return d


class Page(object):
    """一个常驻 CDP 页会话（测试期间复用，减少建连抖动）。"""

    def __init__(self, port=None, mode=None, regression=True):
        """mode: headless（默认，独立 Chrome，不碰用户窗口）| real（显式端口）。
        regression: headless 页是否带 ?regression=1（默认带——回归取用名只在回归页
        可达）。False 时是正常使用形态的页面：模块导出不在 window 上，用于 L1 的
        「不上 window」运行期验证。"""
        self._proc = None
        self._profile = None
        self.regression = bool(regression)
        m = mode or MODE
        if m == "real":
            self.port = port or PORT
            if not self.port:
                raise RuntimeError("real 模式需要显式 REGRESSION_CDP_PORT（不默认 9222）")
            targets = dc.list_targets(self.port)
            pages = [t for t in targets if t.get("type") == "page"]
            if not pages:
                raise RuntimeError("CDP 端口 %d 无 page target（应用未运行？）" % self.port)
            self.target = pages[0]
        else:
            self._start_headless()
        self.cs = dc.CdpSession(self.port, self.target["id"], timeout=10)
        self.cs.__enter__()
        self._hook_errors()

    def _start_headless(self):
        chrome = _find_chrome()
        if not chrome:
            raise RuntimeError("未找到 Chrome/Edge，无法 headless")
        url = _app_url()
        if not url:
            raise RuntimeError("无法解析应用地址（endpoint.json / REGRESSION_CDP_PORT / REGRESSION_APP_URL 均不可用）")
        # headless 冷启动偶发失败（新 profile 被杀软扫描/首次启动慢），
        # 重试自愈；每次用全新端口与 profile，绝不复用半死进程。
        last_err = None
        for attempt in range(1, 4):
            try:
                self._start_headless_once(chrome, url)
                return
            except Exception as e:
                last_err = e
                self._cleanup_proc()
                if self._profile:
                    shutil.rmtree(self._profile, ignore_errors=True)
                    self._profile = None
                if attempt < 3:
                    time.sleep(0.8)
        raise RuntimeError("headless 启动失败（3 次）：%r" % last_err)

    def _start_headless_once(self, chrome, url):
        # 测试模式标记：页面据此禁用 pagehide 断开真实连接、禁用 recent 落盘；
        # 全盘模块化阶段 3 起它还决定入口是否加载回归受控入口（web/js/regress.js）
        if self.regression:
            url += ("&" if "?" in url else "?") + "regression=1"
        ready = READY if self.regression else _bp.BOOTED
        self.port = _free_port()
        # profile 落工程内（与 boot_probe.tmp_base 同口径，不进 C 盘系统临时目录）
        self._profile = tempfile.mkdtemp(prefix="reg-hl-", dir=_bp.tmp_base())
        try:
            self._proc = subprocess.Popen(
                [chrome, "--headless=new", "--remote-debugging-port=%d" % self.port,
                 "--user-data-dir=%s" % self._profile, "--disable-gpu",
                 "--no-first-run", "--no-default-browser-check", url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            end = time.time() + 30
            last = None
            while time.time() < end:
                try:
                    pages = [t for t in dc.list_targets(self.port)
                             if t.get("type") == "page"]
                    if pages:
                        self.target = pages[0]
                        break
                except Exception as e:
                    last = e
                time.sleep(0.3)
            else:
                raise RuntimeError("headless CDP 连接失败（最后一次：%r）" % last)
        except Exception:
            self._cleanup_proc()
            raise
        # 等待页面就绪（全盘模块化阶段 3）：入口模块图求值完成（回归页还要等回归
        # 入口挂好）——判据是 boot_probe.READY / BOOTED（见文件头）。原来要求
        # `typeof window._HG==='object' && typeof connections==='object'`：后者是
        # classic 时代的全局词法绑定，现在 connections 是模块导出、不是全局，
        # 照原样判永远不就绪。
        end = time.time() + 25
        state = None
        while time.time() < end:
            try:
                cs = dc.CdpSession(self.port, self.target["id"], timeout=5)
                cs.__enter__()
                try:
                    r = cs.send("Runtime.evaluate", {
                        "expression": ready,
                        "returnByValue": True}, timeout=5)
                    if (r.get("result") or {}).get("value") is True:
                        cs.__exit__(None, None, None)
                        # 就绪后留一拍：首屏异步回调与 regress.js 之后的微任务跑完
                        time.sleep(1.0)
                        return
                    # 没就绪：记下页面自己怎么说（没启动完，还是已经报了启动错误）——超时时报出来，
                    # 不然「副本缺了入口模块图的依赖」这类原因全被一句「未就绪」盖住
                    st = cs.send("Runtime.evaluate", {
                        "expression": _bp.BOOT_ERROR_STATE, "returnByValue": True}, timeout=5)
                    state = (st.get("result") or {}).get("value")
                finally:
                    try:
                        cs.__exit__(None, None, None)
                    except Exception:
                        pass
            except Exception:
                pass
            time.sleep(0.5)
        raise RuntimeError("headless 页面未就绪（%s）；页面状态=%s" % (url, state))

    # ---- 回归取用名（只在回归页有意义）----
    def regress_types(self):
        """回归名单里每个名字在 window 上的状态（boot_probe.types_expr 的结果）。"""
        return json.loads(self.ev(types_expr(regress_names(), regress_lazy())) or "{}")

    def regress_unreachable(self):
        return unreachable(self.regress_types())

    def regress_writable_roundtrip(self):
        """回归名单里的可写名字（regress.js 的 WRITABLE）读出来再写回去不抛。
        返回 [(name, 错误描述)]，空表全部正常。"""
        bad = []
        for n in sorted(regress_lazy()):
            try:
                r = self.ev(
                    "(function(){var v=window[%s];try{window[%s]=v;}catch(e){return 'set:'+e.message;}"
                    "return 'ok';})()" % (json.dumps(n), json.dumps(n)))
                if r != "ok":
                    bad.append((n, r))
            except Exception as e:
                bad.append((n, repr(e)))
        return bad

    # ---- 求值 ----
    def ev(self, expr, timeout=30.0, await_promise=False):
        r = self.cs.send("Runtime.evaluate", {
            "expression": expr, "returnByValue": True,
            "awaitPromise": await_promise}, timeout=timeout)
        res = r.get("result") or {}
        if res.get("subtype") == "error":
            raise RuntimeError("页面求值异常: %s" % (res.get("description") or res))
        return res.get("value")

    def ev_obj(self, expr, timeout=30.0, await_promise=False):
        v = self.ev(expr, timeout, await_promise)
        return json.loads(v) if isinstance(v, str) else v

    def wait_until(self, expr, timeout=15.0, interval=0.3, timeout_msg=None):
        """轮询布尔 JS 表达式直至为 true；超时返回 False。"""
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self.ev(expr, timeout=10):
                    return True
            except Exception:
                pass
            time.sleep(interval)
        return False

    # ---- 错误收集 ----
    def _hook_errors(self):
        self.ev(r"""(function(){
          if (window.__regHooked) return 'already';
          window.__regHooked = 1; window.__regErrs = [];
          window.addEventListener('error', function(e){
            window.__regErrs.push({t:'error', m:String(e.message||''),
              f:String(e.filename||''), l:e.lineno||0,
              stack:String((e.error&&e.error.stack)||'').slice(0,1200), ts:Date.now()});
          });
          window.addEventListener('unhandledrejection', function(e){
            window.__regErrs.push({t:'rejection',
              m:String((e.reason && e.reason.message) || e.reason || ''),
              stack:String((e.reason&&e.reason.stack)||'').slice(0,1200), ts:Date.now()});
          });
          return 'hooked';
        })()""")

    def drain_errs(self):
        try:
            errs = self.ev_obj("JSON.stringify(window.__regErrs || [])")
            self.ev("window.__regErrs = []")
            return errs
        except Exception:
            return []

    def clear_errs(self):
        try:
            self.ev("window.__regErrs = []")
        except Exception:
            pass

    # ---- 截图 ----
    def shot(self, out_dir, name):
        try:
            os.makedirs(out_dir, exist_ok=True)
            r = self.cs.send("Page.captureScreenshot", {"format": "png"}, timeout=20)
            p = os.path.join(out_dir, name + ".png")
            with open(p, "wb") as f:
                f.write(base64.b64decode(r["data"]))
            return p
        except Exception as e:
            return "截图失败: %r" % (e,)

    def _cleanup_proc(self):
        # 整棵进程树一起收（启动器先退时子进程会留着，见 boot_probe.kill_tree）
        _bp.kill_tree(self._proc)
        self._proc = None
        if self._profile:
            try:
                shutil.rmtree(self._profile, ignore_errors=True)
            except Exception:
                pass
            self._profile = None

    def close(self):
        try:
            self.cs.__exit__(None, None, None)
        except Exception:
            pass
        self._cleanup_proc()


# ---- 已知噪声过滤（第三方库/测试自身快速操作的固有报错）----
NOISE_PATTERNS = (
    "AbstractContextKeyService has been disposed",   # Monaco dispose 竞态（D3）
)


def filter_known_noise(errs):
    """返回 (真实异常, 已知噪声)。

    噪声白名单必须精确：导入脚本中止仅在「monaco worker + failed to load」
    组合下放行（R2 快速开关 test 场景）；其余 worker 错误（含 D4 回归）
    必须 FAIL。
    """
    kept, noise = [], []
    for e in errs or []:
        sig = str(e.get("m") or "") + str(e.get("stack") or "")
        known = any(p in sig for p in NOISE_PATTERNS) or (
            "importScripts" in sig and "vendor/monaco" in sig
            and "failed to load" in sig)
        (noise if known else kept).append(e)
    return kept, noise


# ---- 结果容器 ----
def result(cid, name, layer, priority, status, detail=""):
    """status: PASS / FAIL / SKIP / CHECK"""
    return {"id": cid, "name": name, "layer": layer,
            "priority": priority, "status": status, "detail": detail}


def summarize(results):
    from collections import Counter
    c = Counter(r["status"] for r in results)
    return dict(c)
