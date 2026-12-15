#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DevTools CDP 基础设施——Chromium 调试协议直连客户端。

由 Electron 主进程常开 9222（`app.commandLine.appendSwitch`）；
网页 tab 是主窗 `<webview>` guest，挂在 9222
target 列表里（9223 是旧 WebView2 控件形态的遗留端口，仅作回落）。

设计（designer 方案定稿）：
- 无连接池、无常驻、用完即弃：每次调用 = /json/list 现查 target → 新建
  WS → 执行 → close。页面刷新 targetId 会变，缓存连接必踩 stale；
  建连 ~10ms 可忽略，无状态天然自愈。
- websocket-client 懒导入（函数级 try/except，照抄机器人模块（可裁剪域）的 HAS_WS
  模式）——已随 exe 打包（前端控制台.spec hiddenimports），源码模式
  机器人在用（它所在的域在时）；不用 devtools 工具就零导入开销。
- CDP 端口常开（调试能力常开，main.py 固定带
  --remote-debugging-port=9222）。端口仅绑
  127.0.0.1。网页 tab 另有 9223（见 web_tabs）。
"""
import collections
import json
import os
import sys
import threading
import time
import urllib.request

from src import app_state as _st
ENDPOINT_FILE = os.path.join(_st.HOME_DIR, "endpoint.json")


# ---- 调用方白名单（用户令）--------------------
# 用户令：「裸连 CDP 必须禁用……所有工具验证也必须走 AI 浏览器！
# 不允许直接操作工具本体！」
# 用户令（最终版）：
#   「禁用，永远不允许直接操作工具，必须只能使用 AI 浏览器，任何 CDP 操作
#    都必须用浏览器完成。」
#
# 红线：「工具本体的 CDP 直连」不能当正规通道留着——AI 拿它
# eval / reload / 派发事件就是直接改用户的界面（实锤：AI 曾用
# target="app" 执行 location.reload() 重载了用户的工具窗口）。
# 那不是「读诊断」，是操作本体。
#
# 最终约束：本模块的「发现/执行」类入口**只对同目录的 ai_browser（src.harness.ai_browser）开放**。
# 工具本体就是一个 http://127.0.0.1:<port>/ 网页，AI 浏览器能直接打开并操作
# 它（browser_navigate 到那个地址即可）——所有 CDP 操作从此只有一条路，
# 就是 AI 浏览器。target="app" 已从工具面删除。
# tests/ 下跑在隔离 CDP 口（FC_CDP_PORT）的契约测试是唯一豁免。
_ALLOWED_CALLERS = ("ai_browser",)

# 真实壳固定的 CDP 端口。隔离豁免必须**明确指向别的端口**才算数——
# 指向 9222 就等于在操作真实的工具本体。
_DEFAULT_CDP_PORT = 9222


def _isolated_port_set(port=None):
    """**这次调用实际要连的端口**是不是隔离端口。

    按**实际端口**判：调用方给了 `port` 就用它，没给才退回 `_DEBUG_PORT`
    （`find_cdp` 没有端口参数，它连的就是 `_DEBUG_PORT`）。只看环境变量
    `FC_CDP_PORT` 会与实际连接脱钩——`list_targets(cdp_port)` /
    `CdpSession(cdp_port, ...)` 连的是调用方传进来的参数。后果两面：
      · 回归套件 headless 模式连自己起的 Chrome 随机端口，被整体拒绝；
      · 反过来，只要 `FC_CDP_PORT` 不是 9222，传 9222 也能过闸。
    """
    if port is None:
        try:
            p = _DEBUG_PORT
        except NameError:      # 模块尚未完成初始化（理论不可达）
            return False
    else:
        p = port
    return isinstance(p, int) and 0 < p <= 65535 and p != _DEFAULT_CDP_PORT


def _caller_allowed(port=None):
    """当前调用栈里是否有合法调用方。

    放行条件（**两条路径，命中其一即可**）：
      A. 测试隔离豁免：进程处于测试身份（PYTEST_CURRENT_TEST 或导入过 pytest，
         或入口脚本是本仓库 tests/ 下的文件）**且**这次实际要连的端口不是 9222
         （`port` 由调用方传入真实端口，见 `_isolated_port_set`）；
      B. 调用栈里有 ai_browser 的帧（含 `python src/harness/ai_browser.py` 的
         __main__ 帧，按绝对路径认，见 _frame_allowed）。
    都不命中 → 拒绝。这条不追求密码学强度（同机同用户，真要绕总能绕），
    目的是让「随手写个脚本裸连」在**第一次尝试就报错**，把默认行为掰到
    合法通道上。
    """
    if _isolated_port_set(port) and _is_test_process():
        return True
    allow = set()
    f = sys._getframe(1)
    depth = 0
    while f is not None and depth < 40:
        if _frame_allowed(f):
            allow.add(str(f.f_globals.get("__name__") or ""))
        f = f.f_back
        depth += 1
    return bool(allow)


def _is_test_process():
    """进程是不是在跑测试。入口脚本的判定收窄到**本仓库**的 tests/ 目录。"""
    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        return True
    mainf = str(getattr(sys.modules.get("__main__"), "__file__", "") or "")
    mf = mainf.replace("\\", "/").lower()
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    repo_tests = os.path.join(root, "tests").replace("\\", "/").lower()
    return mf.startswith(repo_tests + "/")


# 合法调用方的**真实文件路径**（__main__ 帧按它认，见 _frame_allowed）
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_ALLOWED_PATHS = tuple(
    os.path.normcase(os.path.join(_THIS_DIR, n + ".py")) for n in _ALLOWED_CALLERS)


def _frame_allowed(f):
    """这一帧是不是合法调用方的代码。

    只看 ai_browser（用户令：工具本体不允许直连，AI 浏览器能打开
    工具页，所有 CDP 操作都走它）。**mcp_server 不放行**——它只是把请求转给
    AI 浏览器（HTTP），自己不该碰 CDP。

    __main__ 的帧：ai_browser.py 被当脚本运行时模块名是 __main__，按**绝对
    路径**认（只比 basename 的话，脚本改名 `ai_browser.py` 放在任意目录
    就过闸）。

    **用 `f_code.co_filename` 判，不看 `__name__` / `__file__`**：那两个是
    模块 globals 里的可写属性，调用方一行
    `g["__file__"] = ".../ai_browser.py"` 就能伪造。`co_filename` 是编译时
    写进 code object 的，改它要替换整帧。
    """
    # 帧的代码来自哪个文件——编译期写进 code object，伪造要替换整帧
    fn = str(getattr(f.f_code, "co_filename", "") or "")
    if not fn:
        return False
    fn = os.path.normcase(os.path.abspath(fn))
    # ① 直接来自 ai_browser.py（按包导入或当脚本跑，文件都是同一个）
    if fn in _ALLOWED_PATHS:
        return True
    # ② 模块名兜底：ai_browser 内部再 import 出来的短函数（如 _cdp.eval_on
    #    的闭包）帧文件名仍是 ai_browser.py，上面那条已覆盖；这里保留模块名
    #    判据只为兼容 `exec(compile(...))` 形态（文件信息不可靠）。
    g = f.f_globals
    mod = str(g.get("__name__") or "")
    if mod == "__main__":
        return False          # __main__ 且文件名不是 ai_browser → 假的
    return mod.split(".")[-1] in _ALLOWED_CALLERS


def _guard_caller(what, port=None):
    """过了 guard 才继续。`port` 是**这次实际要连的端口**——测试隔离豁免
    按它判（只看 `_DEBUG_PORT` 会与实际连接脱钩）。"""
    if not _caller_allowed(port):
        raise DevtoolsError(
            "禁止裸连 CDP（2026-11-26 用户令）：%s 只能由 src.harness.ai_browser 调用。"
            "**不允许直接操作工具本体**——工具界面就是一个 http://127.0.0.1:<port>/ "
            "网页，用 browser_navigate 打开它再用 browser_* 操作；"
            "操作其它网页同样只走 AI 浏览器（browser_*）。" % what)


# 主 UI CDP 端口（常开，electron/main.js 固定 appendSwitch 9222）。
# FC_CDP_PORT 仅供隔离验证改指别的端口（AI 浏览器端到端验证用独立实验壳，
# 绝不能碰真实壳的 9222），生产环境不设。抽成函数是为了能直接测——别在测试里
# reload 本模块：reload 后 CdpError 等异常类是新类，ai_browser / mcp_server 用
# from-import 持有的还是旧类，之后真实会话抛的异常会穿过 except 落成「未知错误」
def _resolve_debug_port(raw):
    """FC_CDP_PORT 的值 → 端口；空 / 0 / 非整数 / 超出端口范围一律 9222
    （配错了就当没配：不能让后端导入期崩，也不能连到一个怪端口）。"""
    try:
        v = int(raw or 0)
    except ValueError:
        return _DEFAULT_CDP_PORT
    return v if 0 < v <= 65535 else _DEFAULT_CDP_PORT


_DEBUG_PORT = _resolve_debug_port(os.environ.get("FC_CDP_PORT"))
_WEBTAB_PORT = 9223         # 网页 tab 独立 CDP 端口（web_tabs._ensure_env）

_ws = None                  # 懒导入缓存（websocket 模块）


def _load_ws():
    """websocket-client 懒导入；缺失抛 WsMissing（MCP 侧映射安装指引）。"""
    global _ws
    if _ws is None:
        try:
            import websocket          # noqa: F401  websocket-client
        except ImportError:
            raise WsMissing()
        _ws = websocket
    return _ws


class DevtoolsError(Exception):
    """CDP 调用基类——message 即用户可读中文文案。"""


class WsMissing(DevtoolsError):
    def __init__(self):
        super().__init__("websocket-client 未安装——源码模式请 pip install "
                         "websocket-client；exe 分发不应出现此错误")


class CdpUnavailable(DevtoolsError):
    def __init__(self):
        # CDP 端口常开（启动即带 --remote-debugging-port=9222）。
        # 仍探不到 = 端口被占或进程异常，指向排查方向而非「去开开关」。
        super().__init__("CDP 端口连不上（9222）。可能原因：端口被其他进程"
                         "占用，或工具启动失败。可用 netstat -ano | findstr "
                         "9222 检查后重启工具")


class CdpError(DevtoolsError):
    def __init__(self, msg, code="generic"):
        super().__init__(msg)
        self.code = code        # "expr"=页面表达式异常 | "generic"=传输/协议


def find_cdp(timeout=1.0):
    """探活 CDP 端口：调试模式固定 9222。返回端口或抛 CdpUnavailable。"""
    _guard_caller("find_cdp")
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/json/version" % _DEBUG_PORT,
                timeout=timeout) as r:
            if r.status == 200:
                return _DEBUG_PORT
    except Exception:
        pass
    raise CdpUnavailable()


def _list_targets_raw(cdp_port, timeout=3.0):
    """GET /json/list，**不做调用方检查**。只给本模块内部用（调用方已经
    过了 guard）；对外一律走 `list_targets`。"""
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/json/list" % cdp_port,
                timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        raise CdpError("读取 target 列表失败: %r" % e)


def list_targets(cdp_port, timeout=3.0):
    """GET /json/list → 全部 target 列表（dict）。

    **也要过 guard**：这是唯一一条能直接打到任意 CDP 口的公开函数——
    `tests/regression/cdp_lib.py` 就靠它读真实工具的 9222。
    有 guard 的只有 find_cdp / CdpSession，漏了这条等于铁律在发现层留了正门。
    """
    _guard_caller("list_targets", cdp_port)
    return _list_targets_raw(cdp_port, timeout)


class CdpSession(object):
    """单次 CDP WS 会话（上下文管理器，用完即弃）。
    send 按 id 匹配响应，途中事件帧喂 collector（无则丢弃）——
    这是「事件与响应交错」的正解；collect = 订阅窗口。"""

    def __init__(self, cdp_port, target_id, timeout=3.0):
        _guard_caller("CdpSession", cdp_port)
        self._ws_mod = _load_ws()
        self._url = "ws://127.0.0.1:%d/devtools/page/%s" % (cdp_port, target_id)
        self._timeout = timeout
        self._ws = None
        self._mid = 0
        self._collector = None        # collect 期间的事件回调 fn(evt)

    def __enter__(self):
        ws_mod = self._ws_mod
        try:
            self._ws = ws_mod.create_connection(
                self._url, timeout=self._timeout,
                suppress_origin=True)
        except ws_mod.WebSocketBadStatusException as e:
            raise CdpError("WS 握手被拒 (%s)——页面可能刚刷新（target 已换），"
                           "直接重试即可" % e)
        except Exception as e:
            raise CdpError("WS 连接失败: %r——页面可能刚刷新，直接重试即可" % e)
        return self

    def __exit__(self, *exc):
        try:
            if self._ws is not None:
                self._ws.close()
        except Exception:
            pass
        self._ws = None
        return False

    def send(self, method, params=None, timeout=10.0):
        """同步命令：发 method 等匹配 id 的响应，返回 result dict。
        途中事件帧喂 collector（在订阅窗口内）或丢弃。超时/断连抛 CdpError。"""
        if self._ws is None:
            raise CdpError("WS 未连接")
        self._mid += 1
        mid = self._mid
        try:
            self._ws.send(json.dumps({"id": mid, "method": method,
                                      "params": params or {}}))
        except Exception as e:
            raise CdpError("WS 发送失败: %r——页面可能刚刷新，直接重试即可" % e)
        deadline = time.time() + timeout
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                raise CdpError("页面无响应（%s 超时 %.0fs）——可能导航中或忙，"
                               "重试或先 devtools_screenshot 看状态"
                               % (method, timeout))
            try:
                # 单次 recv 的 socket 超时对齐剩余等待时间。建连超时（_timeout，
                # 默认 3s）只该管握手——留在 socket 上会让 send(timeout=15/20)
                # 名存实亡：截图、导航这类慢命令 3 秒就被判「WS 读取失败」
                self._ws.settimeout(max(0.05, remain))
                raw = self._ws.recv()
            except Exception as e:
                if time.time() >= deadline:
                    raise CdpError("页面无响应（%s 超时 %.0fs）——可能导航中或忙，"
                                   "重试或先 devtools_screenshot 看状态"
                                   % (method, timeout))
                raise CdpError("WS 读取失败: %r——页面可能刚刷新，直接重试即可" % e)
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("id") == mid:
                if msg.get("error"):
                    raise CdpError("CDP 错误: %s" % json.dumps(
                        msg["error"], ensure_ascii=False)[:300], code="expr")
                return msg.get("result") or {}
            if msg.get("method") and self._collector:
                try:
                    self._collector(msg)
                except Exception:
                    pass
            # 其余事件（非订阅期）丢弃

    def collect(self, seconds, on_event, stop=None):
        """订阅窗口：seconds 内收到的事件喂 on_event（阻塞至 deadline）。
        stop（可选）：每次 socket 超时（0.5s）问一次，返回真即提前收手——
        ai_browser 监听线程用它发现「登记的 target 已换」。
        返回 "done"（窗口走完）/ "stopped"（stop 叫停）/ "closed"（断连）。"""
        prev = self._collector
        self._collector = on_event
        closed = False
        why = "done"
        try:
            ws_mod = self._ws_mod
            deadline = time.time() + max(0.5, min(60.0, seconds))
            while time.time() < deadline:
                try:
                    self._ws.settimeout(0.5)
                    raw = self._ws.recv()
                except ws_mod.WebSocketTimeoutException:
                    if stop is not None and stop():
                        why = "stopped"
                        break   # 调用方要求收手（登记的 target 已换）
                    continue          # 窗口内正常超时，续等
                except Exception:
                    # 断连（页面刷新/关闭）不空转到 deadline
                    closed = True
                    why = "closed"
                    break
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if msg.get("method"):
                    try:
                        on_event(msg)
                    except Exception:
                        pass
        finally:
            if closed:
                try:
                    on_event({"method": "_cdp_disconnected", "params": {}})
                except Exception:
                    pass
            self._collector = prev
            try:
                self._ws.settimeout(self._timeout)
            except Exception:
                pass
        return why

    def wait_event(self, names, timeout=20.0):
        """等指定事件出现（names：方法名字符串或集合）。返回事件 dict；超时
        返回 None；断连抛 CdpError。途中别的事件喂 collector（无则丢弃）。
        ai_browser 用它等 Page.loadEventFired——collect 只会空转到 deadline。"""
        want = {names} if isinstance(names, str) else set(names)
        ws_mod = self._ws_mod
        if self._ws is None:
            raise CdpError("WS 未连接")
        deadline = time.time() + timeout
        try:
            while True:
                remain = deadline - time.time()
                if remain <= 0:
                    return None
                try:
                    self._ws.settimeout(min(0.5, max(0.05, remain)))
                    raw = self._ws.recv()
                except ws_mod.WebSocketTimeoutException:
                    continue
                except Exception as e:
                    raise CdpError("WS 读取失败: %r——页面可能已关闭，稍后重试" % e)
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not msg.get("method"):
                    continue           # 响应帧：等事件期间到的命令回包一律丢弃
                if msg["method"] in want:
                    return msg
                if self._collector:
                    try:
                        self._collector(msg)
                    except Exception:
                        pass
        finally:
            # 必须恢复：把 0.5s 留在 socket 上，同一会话随后的命令（navigate 之后
            # 还要读网址和标题）只要回包稍慢就被截断成「WS 读取失败」
            try:
                self._ws.settimeout(self._timeout)
            except Exception:
                pass


def eval_on(cs, js_expression, timeout=10.0, max_len=4000, context_id=None):
    """在已连的 CdpSession 上 Runtime.evaluate（awaitPromise+returnByValue）
    → 结果文本（截断）。devtools_cdp.evaluate 与 ai_browser 共用这一段。

    `context_id`：在指定的执行上下文里求值（隔离世界）。AI 浏览器的离屏检测
    用它把状态放进 `Page.createIsolatedWorld` 的独立 global——页面里改全局
    变量/原型链都看不到那份状态。
    """
    params = {"expression": js_expression,
              "returnByValue": True, "awaitPromise": True}
    if context_id:
        params["contextId"] = context_id
    try:
        res = cs.send("Runtime.evaluate", params, timeout=timeout)
    except CdpError as e:
        if getattr(e, "code", "") == "expr":
            raise CdpError("表达式异常: %s" % e)
        raise
    if res.get("exceptionDetails"):
        ed = res["exceptionDetails"]
        txt = (ed.get("exception", {}).get("description")
               or ed.get("text") or "未知异常")
        raise CdpError("表达式异常: %s" % txt[:500])
    r = res.get("result", {})
    if r.get("subtype") == "unserializable":
        out = str(r.get("description", ""))
    else:
        v = r.get("value")
        out = v if isinstance(v, str) else json.dumps(
            v, ensure_ascii=False, default=str)
    if len(out) > max_len:
        out = out[:max_len] + "\n…（已截断，全长 %d 字符）" % len(out)
    return out


class CdpLive(object):
    """常驻 CDP WS 会话：接收线程常驻，响应按 id 交给等待者，事件进有界队列。

    与 CdpSession 的分工：那边一次一条命令、用完即弃，给 devtools 面板与回归探针
    这种偶发调用；这边连接跨操作保留——AI 浏览器每个动作都要发好几条命令，每次
    重新握手、重新 enable 是白花的往返，控制台与网络事件也只有常驻连接才收得全。
    send 可多线程并发（各等各的 id）；连接断了，所有等待者立刻抛 CdpError。
    CDP 的响应与事件在同一连接上交错到达，所以任何时刻只能有一个线程在收——
    就是这里常驻的接收线程，别的线程只等结果。"""

    _EVENT_MAX = 600

    def __init__(self, cdp_port, target_id, timeout=3.0, on_event=None):
        """on_event(msg)：每条事件到达时在接收线程里被调一次（它抛异常不影响收发）；
        不传就只能靠 next_event / drain 事后取。"""
        _guard_caller("CdpLive", cdp_port)
        self._ws_mod = _load_ws()
        self._cdp_port = cdp_port
        self._target_id = target_id
        self._timeout = timeout
        self._on_event = on_event
        self._ws = None
        self._mid = 0
        self._pending = {}                   # id → [结果 dict 或 None, CdpError 或 None]
        self._events = collections.deque(maxlen=self._EVENT_MAX)
        self._cv = threading.Condition()     # 管 _pending 与 _closed
        self._ev_cv = threading.Condition()  # 管 _events
        self._send_lock = threading.Lock()   # websocket-client 的 send 不是线程安全的
        self._closed = False
        self._thread = None

    def __enter__(self):
        ws_mod = self._ws_mod
        try:
            self._ws = ws_mod.create_connection(
                "ws://127.0.0.1:%d/devtools/page/%s" % (self._cdp_port, self._target_id),
                timeout=self._timeout, suppress_origin=True)
        except ws_mod.WebSocketBadStatusException as e:
            raise CdpError("WS 握手被拒 (%s)——页面可能刚刷新（target 已换），"
                           "直接重试即可" % e)
        except Exception as e:
            raise CdpError("WS 连接失败: %r——页面可能刚刷新，直接重试即可" % e)
        self._thread = threading.Thread(target=self._recv_loop, name="cdp-live", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    @property
    def closed(self):
        with self._cv:
            return self._closed

    def close(self):
        with self._cv:
            self._closed = True
            self._fail_all()
            self._cv.notify_all()
        with self._ev_cv:
            self._ev_cv.notify_all()
        try:
            if self._ws is not None:
                self._ws.close()
        except Exception:
            pass

    def _fail_all(self):
        # 调用方持有 _cv
        for mid in self._pending:
            self._pending[mid] = (None, CdpError("连接已断开——页面可能刚刷新，直接重试即可"))

    def _recv_loop(self):
        ws_mod = self._ws_mod
        ws = self._ws
        while True:
            try:
                ws.settimeout(0.5)
                raw = ws.recv()
            except ws_mod.WebSocketTimeoutException:
                with self._cv:
                    if self._closed:
                        return
                continue
            except Exception:
                break
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("id") is not None and not msg.get("method"):
                self._land(msg)
            elif msg.get("method"):
                with self._ev_cv:
                    self._events.append(msg)
                    self._ev_cv.notify_all()
                if self._on_event is not None:
                    try:
                        self._on_event(msg)
                    except Exception:
                        pass
        with self._cv:
            if not self._closed:
                self._closed = True
                self._fail_all()
            self._cv.notify_all()

    def _land(self, msg):
        mid = msg["id"]
        err = None
        res = None
        if msg.get("error"):
            err = CdpError("CDP 错误: %s" % json.dumps(
                msg["error"], ensure_ascii=False)[:300], code="expr")
        else:
            res = msg.get("result") or {}
        with self._cv:
            if mid in self._pending:
                self._pending[mid] = (res, err)
            self._cv.notify_all()

    def send(self, method, params=None, timeout=10.0):
        """同步命令：发 method 等匹配 id 的响应，返回 result dict。
        超时 / 断连 / 协议错误抛 CdpError（文案与 CdpSession 同口径）。"""
        with self._send_lock:
            with self._cv:
                if self._closed or self._ws is None:
                    raise CdpError("WS 未连接")
                self._mid += 1
                mid = self._mid
                self._pending[mid] = [None, None]
            try:
                self._ws.send(json.dumps({"id": mid, "method": method,
                                          "params": params or {}}))
            except Exception as e:
                with self._cv:
                    self._pending.pop(mid, None)
                raise CdpError("WS 发送失败: %r——页面可能刚刷新，直接重试即可" % e)
        deadline = time.time() + timeout
        with self._cv:
            while True:
                slot = self._pending.get(mid)
                if slot is not None and (slot[1] is not None or slot[0] is not None):
                    del self._pending[mid]
                    if slot[1] is not None:
                        raise slot[1]
                    return slot[0]
                remain = deadline - time.time()
                if remain <= 0:
                    # 迟到的响应没人等了：登记一并撤掉，到了直接丢
                    self._pending.pop(mid, None)
                    raise CdpError("页面无响应（%s 超时 %.0fs）——可能导航中或忙，"
                                   "重试或先截图看状态" % (method, timeout))
                self._cv.wait(remain)

    def fire(self, method, params=None):
        """只发不等：回执到了没人接，直接丢。给「同一个动作里连着发几条输入事件」用——
        中间几条的回执没有信息，等它们只是白等；要确认动作已处理，等最后一条（用 send）。"""
        with self._send_lock:
            if self._closed or self._ws is None:
                raise CdpError("WS 未连接")
            self._mid += 1
            try:
                self._ws.send(json.dumps({"id": self._mid, "method": method,
                                          "params": params or {}}))
            except Exception as e:
                raise CdpError("WS 发送失败: %r——页面可能刚刷新，直接重试即可" % e)

    def next_event(self, timeout=0.0):
        """取一条事件（没有就等，最多 timeout 秒）；队列空且等满返回 None。"""
        deadline = time.time() + timeout
        with self._ev_cv:
            while True:
                if self._events:
                    return self._events.popleft()
                remain = deadline - time.time()
                if remain <= 0 or self._closed:
                    return None
                self._ev_cv.wait(remain)

    def drain(self):
        """把队列里现有的事件一次取空（不等待）。"""
        with self._ev_cv:
            out = list(self._events)
            self._events.clear()
            return out


