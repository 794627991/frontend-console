# -*- coding: utf-8 -*-
"""AI 浏览器单测（2026-11-24 用户需求：AI 用 CDP 操作网页时，页面显示在 AI 会话
右侧分屏，用户看着 AI 操作）。

钉住的行为：
1. 总开关关闭 / 视图未就绪：中文报错；未就绪时推 ui_action: ai_browser_open
2. 壳登记（attach）与迟到的旧视图通知（detach 的 stale 判定）；只认网页视图
3. 导航白名单与等待夹限；点击 / 输入 / 按键发出的**真实 CDP 输入事件**序列；
   元素定位；窗口不可见时快速报清楚原因
4. wait / eval / dom / screenshot；console / network 环形缓冲；监听线程
5. MCP 进程侧：browser_* 转后端（失败文案不自相矛盾）；devtools_* 默认目标
   =AI 浏览器，target=app 才走工具自身界面（用户拍板）
6. devtools_cdp：eval_on / wait_event（含 socket 超时恢复）/ collect(stop) /
   send 的等待上限
7. 三端契约：分区名、IPC 通道、SSE 帧、路由——没有编译器帮忙，只能靠测试钉住

全程不连真实 CDP：CdpSession / find_cdp / list_targets / time 全部打桩。
对抗审计（2026-11-24）后补强：原先有恒真断言和「名字说测了其实没测」的用例，
逐条改成能真正失败的；三个判官指出的问题各配一条回归。
"""
import ast
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, '.')

import flask
import pytest

import src.harness.ai_browser as ab
import src.harness.devtools_cdp as cdp


def under_sandbox(p):
    """路径落在测试沙箱里（FC_STATE_DIR 之下）且不在 C 盘——要写盘的用例先过这一道。"""
    iso = os.environ.get("FC_STATE_DIR") or ""
    a = os.path.normcase(os.path.realpath(p))
    b = os.path.normcase(os.path.realpath(iso)) if iso else ""
    return bool(b) and (a == b or a.startswith(b + os.sep)) and not a.startswith("c:")
import src.net.downloads as dl
import src.harness.mcp_server as mcp


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """本文件有写盘用例（配置/AI 浏览器状态的读写）——走 conftest 的隔离闸门
    自证（审计 P2：2026-11-23 规则要求被测环境自报 FC_STATE_DIR 在 .temp 内）。"""
    yield

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


class FakeTime:
    """替身 time：sleep 不真等，但让时钟走过同样秒数（deadline 逻辑照常）；
    其余属性转给真实 time。slept 累计睡掉的总时长——「上限封顶」类断言靠它。"""

    def __init__(self):
        self._now = 1000.0
        self.slept = 0.0

    def time(self):
        return self._now

    def sleep(self, s):
        s = max(0.0, float(s))
        self._now += s
        self.slept += s

    def __getattr__(self, k):
        return getattr(time, k)


class _WsMod:
    WebSocketTimeoutException = type("WebSocketTimeoutException", (Exception,), {})


class FakeWs:
    """CdpSession.send / wait_event / collect 的底层桩：按脚本吐帧。
    timeouts 记录每一次 settimeout 的值（验证「超时有没有恢复 / 是否真的生效」）。
    clock 给了的话，抛超时前让时钟走过本次 socket 超时（贴近真实阻塞）；
    帧写成 (秒数, 内容) 表示「阻塞这么多秒后才收到这一帧」。"""

    def __init__(self, frames=(), exc=None, clock=None):
        self.frames = list(frames)
        self.exc = exc
        self.clock = clock
        self.timeouts = []
        self.sent = []

    def settimeout(self, t):
        self.timeouts.append(t)

    def send(self, s):
        self.sent.append(s)

    def recv(self):
        if self.exc:
            raise self.exc
        if self.frames:
            f = self.frames.pop(0)
            if isinstance(f, tuple):
                if self.clock:
                    self.clock.sleep(f[0])
                return f[1]
            if isinstance(f, Exception):
                if self.clock:
                    self.clock.sleep(self.timeouts[-1] if self.timeouts else 0)
                raise f
            return f
        if self.clock:
            self.clock.sleep(self.timeouts[-1] if self.timeouts else 0)
        raise _WsMod.WebSocketTimeoutException()

    def close(self):
        pass


class _NS:
    pass


@pytest.fixture
def env(monkeypatch):
    """干净状态 + 桩 CDP + 收集广播 + Flask test client。"""
    with ab._lock:
        ab._state.update(target_id=None, wc_id=None, ts=0.0, gen=0)
    ab._hist_clear()
    ab._live_close()                                   # 常驻会话：每个用例从「没连」起步
    ab._refs.reset()                                   # 引用表与隔离世界同样从零起步
    with dl._lock:
        dl._records.clear()
    # 下载类用例读写的数据目录：沙箱里专属的子目录，不用全局 DATA_DIR——它是模块导入时定下的值，
    # 别的测试在导入期改过 app_state 的路径它就指到别处（实测过下载目录因此落到沙箱外、被下面
    # _dl_wipe 的自证拦下）。各测试不许在模块顶层改路径，这里也不依赖那条纪律。
    # 没有隔离开关就直接失败：宁可整份全红，也不让任何一个用例碰真实的数据目录
    iso = os.environ.get("FC_STATE_DIR")
    assert iso, "测试自隔离未生效（FC_STATE_DIR 为空）——拒绝运行"
    monkeypatch.setattr(ab._st, "DATA_DIR", os.path.join(iso, "dl_test"))
    monkeypatch.setattr(ab, "_broadcast_to_ai", lambda item: None)   # 防漏：用例自己装收集器
    monkeypatch.setattr(dl, "_broadcast_to_ai", lambda item: None)   # 下载中心的 SSE 帧同理
    e = _NS()
    e.sent = []            # (时刻, _broadcast_to_ai 收到的帧)
    e.calls = []           # CdpSession.send 的 (method, params, 时刻)
    e.wait_timeouts = []   # CdpSession.wait_event 收到的 timeout
    e.replies = {          # method → result / 异常 / callable(params)
        # 离屏检测走隔离世界（2026-11-30）：拿主框架 id + 建隔离上下文，
        # 默认桩让不关心这层的用例不必逐个登记
        "Page.getFrameTree": {"frameTree": {"frame": {"id": "MAIN", "loaderId": "L"}}},
        "Page.createIsolatedWorld": {"executionContextId": 99},
        # 键盘焦点探针默认「网页收到了」：不关心这一层的用例不必逐个登记（它只认带回的按键表）
        "Runtime.evaluate": lambda p: ({"result": {"value": ["Shift"]}}
                                       if "__fcKeys" in str(p.get("expression", ""))
                                       else {"result": {"value": None}}),
    }
    e.targets = [{"id": "T1", "type": "webview"}]       # /json/list 桩
    e.load_ok = [True]     # wait_event("Page.loadEventFired") 是否等到
    e.clock = FakeTime()
    monkeypatch.setattr(ab, "time", e.clock)
    monkeypatch.setattr(ab._refs, "time", e.clock)      # 可操作性引擎的轮询也走假时钟
    monkeypatch.setattr(ab, "_broadcast_to_ai", lambda item: e.sent.append((e.clock.time(), item)))
    # 下载中心（src/net/downloads.py）与 AI 浏览器共用同一套桩：假时钟（否则「等下载结束」
    # 的用例会真等满 60 秒）与同一个帧收集器
    monkeypatch.setattr(dl, "time", e.clock)
    monkeypatch.setattr(dl, "_broadcast_to_ai", lambda item: e.sent.append((e.clock.time(), item)))
    # 等加载完成的信号换成假的：没人 set 时让假时钟走完这段等待（真 Event 会真等到超时）
    class FakeEvent:
        def __init__(self):
            self._set = False

        def set(self):
            self._set = True

        def clear(self):
            self._set = False

        def is_set(self):
            return self._set

        def wait(self, timeout=None):
            if self._set:
                return True
            e.clock.sleep(timeout or 0)
            return self._set

    monkeypatch.setattr(ab, "_load_evt", FakeEvent())
    e.config = {}     # 空配置起步（AI 浏览器的总开关 2026-12-03 退役，不再往里放键）
    monkeypatch.setattr(ab._st, "_load_config", lambda: dict(e.config))
    # 配置的保存也走内存：下载目录配置（config 的 download_dir）的用例读写闭环，
    # 不碰磁盘上的 config.json
    monkeypatch.setattr(ab._st, "_save_config",
                        lambda cfg: (e.config.clear(), e.config.update(cfg)))

    class FakeSession:
        def __init__(self, port, tid):
            self.tid = tid

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def send(self, method, params=None, timeout=10):
            e.calls.append((method, dict(params or {}), e.clock.time()))
            r = e.replies.get(method)
            if r is None:
                res = {}
            elif isinstance(r, Exception):
                raise r
            else:
                res = r(params) if callable(r) else r
            # 导航的回执到了，加载完成的事件跟着到（常驻连接上由 _on_evt 归档并点亮信号）；
            # 在网页内部重载（location.reload()）同理
            if (method == "Page.navigate" or (method == "Runtime.evaluate"
                                              and "location.reload()" in str((params or {}).get("expression", "")))) \
                    and e.load_ok[0] and getattr(self, "on_event", None):
                self.on_event({"method": "Page.loadEventFired", "params": {}})
            return res

        def wait_event(self, names, timeout=20):
            e.wait_timeouts.append(timeout)
            return {"method": "Page.loadEventFired", "params": {}} if e.load_ok[0] else None

        def collect(self, seconds, on_event, stop=None):
            return "done"

    class FakeLive(FakeSession):
        """常驻会话的桩：收发与记账同 FakeSession，另有常驻会话才有的接口。
        一次性会话的 wait_event / collect 在这里一律没有（真实 CdpLive 同样没有）：等事件靠
        on_event 点亮的信号。替身比真实类多出方法的话，单测绿、真机上报 AttributeError。"""
        closed = False
        wait_event = None
        collect = None

        def __init__(self, port, tid, timeout=3.0, on_event=None):
            FakeSession.__init__(self, port, tid)
            self.on_event = on_event
            self.queue = []              # 用例塞进来的事件，next_event / drain 从这里取

        def __enter__(self):
            return self

        def close(self):
            self.closed = True

        def fire(self, method, params=None):
            self.send(method, params)

        def next_event(self, timeout=0.0):
            if self.queue:
                return self.queue.pop(0)
            e.clock.sleep(max(0.0, timeout))      # 没事件可取：窗口等满（假时钟）
            return None

        def drain(self):
            # 取走现有的事件；用例登记的「窗口开始后才到」的事件这时候才进队
            out, self.queue = self.queue, list(e.later)
            e.later = []
            return out

    e.later = []                 # 实时窗口的用例：这些事件算「窗口开始后到达的」
    monkeypatch.setattr(ab._cdp, "CdpSession", FakeSession)
    monkeypatch.setattr(ab._cdp, "CdpLive", FakeLive)
    monkeypatch.setattr(ab._cdp, "find_cdp", lambda timeout=1.0: 9222)
    monkeypatch.setattr(ab._cdp, "list_targets", lambda port, timeout=3.0: list(e.targets))
    app = flask.Flask("aibr_test")
    app.register_blueprint(ab.ai_browser_bp)
    app.register_blueprint(dl.downloads_bp)       # 下载中心（2026-11-24 用户令起独立成模块）
    app.config["TESTING"] = True
    c = app.test_client()
    e.post = lambda p, body=None: c.post(p, json=body or {}).get_json()
    e.status = lambda p, body=None: c.post(p, json=body or {}).status_code
    e.get = lambda p: c.get(p).get_json()
    # 壳登记时带的三个字段（partition 是后端核对「确实是 AI 浏览器分区」的依据）
    e.attach = lambda: e.post("/api/ai_browser/attach",
                              {"wc_id": 7, "target_id": "T1", "partition": "persist:fc-ai-browser"})
    e.ops = lambda: [i for _t, i in e.sent if i.get("action") == "ai_browser_op"]
    e.op_times = lambda op: [t for t, i in e.sent
                             if i.get("action") == "ai_browser_op" and i.get("op") == op]
    return e


def _js(e, mapping):
    """Runtime.evaluate 桩：按表达式回值（没登记的表达式回 None）。

    离屏检测的三段脚本（init / 快照 / 比对）在这里统一回「成功 + 无问题」，
    免得每个用例都要自己登记（2026-11-30 评审 P0 之后 eval 前多了基线两步）。
    """
    m = dict(mapping)
    # eval 现在会把表达式包进 createElement 标记 IIFE（2026-11-30 方案 B）：
    # 桩按包装后的形态也登记一份，用例照旧按裸表达式写
    for k, v in list(mapping.items()):
        if k not in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS, ab._DOM_OFFSCREEN_JS):
            m.setdefault(ab._arm(k), v)
    m.setdefault(ab._DOM_STATE_INIT_JS, "1")
    m.setdefault(ab._DOM_SNAPSHOT_JS, "1")
    m.setdefault(ab._DOM_OFFSCREEN_JS, json.dumps({"bad": [], "warn": []}))
    e.replies["Runtime.evaluate"] = lambda p: (
        {"result": {"value": ["Shift"]}} if "__fcKeys" in p["expression"] else
        {"result": {"value": m.get(p["expression"])}} if p["expression"] in m
        else {"result": {"value": None}})


def _ready(env, refs=("e1",), x=10, y=20, **probe):
    """按引用操作的前置：引用表里有这些引用号；页面里找得到它们、而且已经能操作。
    probe 覆盖「能不能操作」的应答（reason、obstruction、rect…）。"""
    with ab._refs._lock:
        for ref in refs:
            ab._refs._refs[ref] = {"role": "button", "name": "按钮"}
    prev = env.replies.get("Runtime.evaluate")

    def evaluate(p):
        expr = str(p.get("expression", ""))
        if "__fcKeys" in expr:
            return {"result": {"value": ["Shift"]}}
        if "__fcRefs" in expr:
            return {"result": {"objectId": "O-" + expr[-8:], "subtype": "node"}}
        return prev(p) if callable(prev) else {"result": {"value": None}}
    env.replies["Runtime.evaluate"] = evaluate
    if "Runtime.callFunctionOn" not in env.replies:
        env.replies["Runtime.callFunctionOn"] = lambda p: {"result": {"value": dict(
            {"actionable": True, "x": x, "y": y, "rect": [x - 10, y - 5, 20, 10]}, **probe)}}


_HIST_JS = lambda can, how: ab._HIST_JS % (can, how)   # noqa: E731


def _method(env, name):
    return [p for m, p, _t in env.calls if m == name]


def _keys(env):
    """按过的键。去掉键盘焦点探针那一对 Shift：每次按键 / 输入前都先发它看网页收没收到，不是用例关心的键。"""
    return [p for m, p, _t in env.calls
            if m == "Input.dispatchKeyEvent" and p.get("key") != "Shift"]


def _sent_methods(env):
    return [m for m, _p, _t in env.calls]


# ---------- 1. 就绪 ----------

def test_stale_switch_value_in_config_does_not_disable(env, monkeypatch):
    """2026-12-03 用户令：AI 浏览器是常驻功能，不需要额外配置和控制——总开关退役。

    老配置里残留的 ai_browser_enabled=false 不再有任何代码看。以前这里是「关了就
    拒绝、文案点名这个键」的用例，现在钉相反的行为：操作照常往下走并成功。"""
    env.config["ai_browser_enabled"] = False
    def _late(*a, **k):
        env.clock.sleep(0.2)
        assert env.attach()["ok"]
        return 0
    monkeypatch.setattr(ab, "_ui", lambda action, **kw: _late())
    assert env.post("/api/ai_browser/navigate", {"url": "https://example.com"})["ok"]
    assert "enabled" not in env.get("/api/ai_browser/state")     # 状态接口不再有开关字段


def test_not_ready_opens_then_times_out(env, monkeypatch):
    monkeypatch.setattr(ab, "ATTACH_TIMEOUT", 0.3)
    r = env.post("/api/ai_browser/navigate", {"url": "https://example.com"})
    assert r["ok"] is False and "没有及时就绪" in r["err"]
    assert [i["action"] for _t, i in env.sent] == ["ai_browser_open"]
    assert env.calls == []                                     # 没就绪不发任何 CDP 命令


def test_not_ready_succeeds_once_shell_registers(env, monkeypatch):
    # 前端展开后壳来登记：等待循环应当放行（登记在 0.2s 后到达）
    def _late(*a, **k):
        env.clock.sleep(0.2)
        assert env.attach()["ok"]
        return 0
    monkeypatch.setattr(ab, "_ui", lambda action, **kw: _late())
    assert env.post("/api/ai_browser/navigate", {"url": "https://example.com"})["ok"]


def test_cdp_port_down_fails_fast(env, monkeypatch):
    def _boom(timeout=1.0):
        raise cdp.CdpUnavailable()
    monkeypatch.setattr(ab._cdp, "find_cdp", _boom)
    monkeypatch.setattr(ab, "ATTACH_TIMEOUT", 5.0)
    t0 = env.clock.time()
    r = env.post("/api/ai_browser/navigate", {"url": "https://example.com"})
    assert r["ok"] is False and "9222" in r["err"]
    assert env.clock.time() - t0 < 0.01 and env.sent == []     # 端口不通：不空等、不推展开


# ---------- 2. 登记 ----------

def test_attach_detach_and_stale_notice(env):
    assert env.get("/api/ai_browser/state")["attached"] is False
    assert env.post("/api/ai_browser/attach", {"wc_id": 7})["ok"] is False      # 缺 target_id
    assert env.attach()["ok"] is True
    st = env.get("/api/ai_browser/state")
    assert st == {"ok": True, "attached": True}
    assert env.post("/api/ai_browser/detach", {"wc_id": 6})["stale"] is True    # 旧视图的迟到通知
    assert env.get("/api/ai_browser/state")["attached"] is True
    env.post("/api/ai_browser/detach", {"wc_id": 7})
    assert env.get("/api/ai_browser/state")["attached"] is False


def test_attach_only_accepts_ai_browser_partition(env):
    # 对抗复审：用户自己开的网页 tab 也是 type=webview——只看类型拦不住。
    # 壳按分区名认视图，登记时带上分区名，后端按同一个名字再核一遍
    body = {"wc_id": 1, "target_id": "T1"}
    for bad in ({}, {"partition": ""}, {"partition": "persist:webtabs"},
                {"partition": "persist:fc-ai-browser "}, {"partition": None}):
        r = env.post("/api/ai_browser/attach", dict(body, **bad))
        assert r["ok"] is False and "partition" in r["err"], (bad, r)
    assert env.get("/api/ai_browser/state")["attached"] is False
    assert env.post("/api/ai_browser/attach", dict(body, partition="persist:fc-ai-browser"))["ok"] is True


def test_attach_only_accepts_existing_webview_targets(env, monkeypatch):
    # 对抗审计：任意非空 target_id 都能登记——把工具自己的主页面登记进来，
    # devtools_* 的默认目标就又变回工具界面（拍板②被绕过）
    env.targets = [{"id": "PAGE", "type": "page"}, {"id": "SW", "type": "service_worker"}]
    part = {"wc_id": 1, "partition": "persist:fc-ai-browser"}
    r = env.post("/api/ai_browser/attach", dict(part, target_id="PAGE"))
    assert r["ok"] is False and "网页视图" in r["err"]
    assert env.post("/api/ai_browser/attach", dict(part, target_id="SW"))["ok"] is False
    assert env.get("/api/ai_browser/state")["attached"] is False

    def _boom(timeout=1.0):
        raise cdp.CdpUnavailable()
    monkeypatch.setattr(ab._cdp, "find_cdp", _boom)
    r = env.post("/api/ai_browser/attach", dict(part, target_id="T1"))
    assert r["ok"] is False and "CDP 端口连不上" in r["err"]
    assert env.get("/api/ai_browser/state")["attached"] is False


def test_operation_queue_is_bounded(env, monkeypatch):
    # 对抗复审：两个 AI 并发时，后一个在操作锁上排队的时间不算在 MCP 的 HTTP
    # 超时里——等太久会变成「调用方先放弃报失败、后端拿到锁后照做」。
    # 等锁有上限，超了快速失败让 AI 稍后重试
    monkeypatch.setattr(ab, "_OP_QUEUE_WAIT", 0.05)

    def _reply(p):
        # 基线两步必须回 "1"（离屏检测要求），比对回空列表
        e = p["expression"]
        if e in (ab._DOM_STATE_INIT_JS, ab._DOM_SNAPSHOT_JS):
            return {"result": {"value": "1"}}
        if e == ab._DOM_OFFSCREEN_JS:
            return {"result": {"value": "[]"}}
        return {"result": {"value": "T"}}
    env.replies["Runtime.evaluate"] = _reply
    env.attach()
    assert env.post("/api/ai_browser/eval", {"expression": "1"})["ok"] is True   # 正常不排队
    assert ab._op_lock.acquire(timeout=1)                                     # 模拟另一个操作正占着锁
    try:
        r = env.post("/api/ai_browser/eval", {"expression": "1"})
    finally:
        ab._op_lock.release()
    assert r["ok"] is False and "还没结束" in r["err"] and "稍后重试" in r["err"], r
    # 锁一定被还回来了（没泄漏）：之后照常可用
    assert env.post("/api/ai_browser/eval", {"expression": "1"})["ok"] is True


def test_dead_target_triggers_reopen(env, monkeypatch):
    assert env.attach()["ok"] is True
    env.targets = []                                          # 壳重启 / guest 销毁
    monkeypatch.setattr(ab, "ATTACH_TIMEOUT", 0.2)
    r = env.post("/api/ai_browser/navigate", {"url": "https://example.com"})
    assert r["ok"] is False
    assert "ai_browser_open" in [i["action"] for _t, i in env.sent]


# ---------- 3. 导航 ----------

def test_navigate_ok_and_whitelist(env):
    env.attach()
    env.replies["Page.navigate"] = {"frameId": "F"}
    _js(env, {"location.href": "https://example.com/", "document.title || ''": "Example"})
    r = env.post("/api/ai_browser/navigate", {"url": "https://example.com"})
    assert r["ok"] and r["url"] == "https://example.com/" and r["title"] == "Example"
    assert r["loaded"] is True and r["text"] == "已打开：https://example.com/  «Example»"
    assert env.ops() == [{"kind": "ui_action", "action": "ai_browser_op",
                          "op": "navigate", "text": "https://example.com"}]
    for bad in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "ftp://x/y",
                "data:text/html,hi", "about:blank#x"):
        r = env.post("/api/ai_browser/navigate", {"url": bad})
        assert r["ok"] is False and "只接受" in r["err"], bad
    assert env.ops()[-1]["text"] == "https://example.com"   # 非法网址不推指示帧
    assert env.post("/api/ai_browser/navigate", {"url": "about:blank"})["ok"] is True


def test_navigate_error_and_slow_load(env):
    env.attach()
    env.replies["Page.navigate"] = {"frameId": "F", "errorText": "net::ERR_NAME_NOT_RESOLVED"}
    r = env.post("/api/ai_browser/navigate", {"url": "https://nope.invalid"})
    assert r["ok"] is False and "ERR_NAME_NOT_RESOLVED" in r["err"]
    env.replies["Page.navigate"] = {"frameId": "F"}
    env.load_ok[0] = False                                     # 没等到 load：不算失败
    r = env.post("/api/ai_browser/navigate", {"url": "https://slow.example"})
    assert r["ok"] is True and r["loaded"] is False and "10 秒内没等到加载完成" in r["text"]


def test_navigate_wait_is_clamped(env):
    # 对抗审计：AI 把秒当毫秒传（30000）且页面迟迟不 load，会一直占着操作锁和
    # 整个 MCP 进程（单线程——串口工具也跟着不响应）。夹到 1–60 秒
    env.attach()
    env.replies["Page.navigate"] = {"frameId": "F"}
    _js(env, {"location.href": "https://x/", "document.title || ''": ""})
    for given, want in ((30000, 60.0), (0.1, 1.0), (-5, 1.0), ("abc", 10.0), (None, 10.0), (7, 7.0)):
        env.load_ok[0] = False
        t0 = env.clock.time()
        r = env.post("/api/ai_browser/navigate", {"url": "https://x", "timeout": given})
        # 等加载的时长看假时钟走了多少（等到 / 等不满都由这一个时长决定）
        assert r["ok"] is True and abs(env.clock.time() - t0 - want) < 1e-6, (given, env.clock.time() - t0)
    env.load_ok[0] = False
    r = env.post("/api/ai_browser/navigate", {"url": "https://x", "timeout": 30000})
    assert "60 秒内没等到加载完成" in r["text"]               # 文案说的是夹限后的数


# ---------- 4. 点击 / 输入 / 按键：真实输入事件序列 ----------

def test_click_by_coords_and_right_button(env):
    env.attach()
    r = env.post("/api/ai_browser/click", {"x": 10, "y": 20.5, "button": "RIGHT"})
    assert r["ok"] and r["label"] == "(10, 20.5)" and r["x"] == 10 and r["y"] == 20.5
    assert _method(env, "Input.dispatchMouseEvent")[1]["button"] == "right"


def test_click_ref_missing_and_bad_args(env):
    env.attach()
    # 快照里没有的引用号：不猜着点，报错教模型重新取快照
    r = env.post("/api/ai_browser/click", {"ref": "e999"})
    assert r["ok"] is False and "e999" in r["err"] and "browser_snapshot" in r["err"], r
    # 既没有引用号也没有坐标
    r = env.post("/api/ai_browser/click", {"ref": " "})
    assert r["ok"] is False and "ref" in r["err"] and "x" in r["err"], r
    assert _method(env, "Input.dispatchMouseEvent") == []


def test_type_into_ref_focuses_clears_then_types(env):
    env.attach()
    _ready(env)
    r = env.post("/api/ai_browser/type", {"text": "hi", "ref": "e1"})
    assert r["ok"] and r["label"] == 'button "按钮"', r
    # 给了引用：聚焦它（不点击——点击会点开控件自带的弹出层），清空，再整段输入
    assert _method(env, "Input.dispatchMouseEvent") == []
    down = [p["key"] for p in _keys(env) if p["type"] != "keyUp"]
    assert down[:2] == ["a", "Delete"] and "Enter" not in down, down
    assert [p for p in _method(env, "Input.insertText")] == [{"text": "hi"}]
    # clear=false：不清空
    env.calls.clear()
    env.post("/api/ai_browser/type", {"text": "hi", "ref": "e1", "clear": False})
    assert [p["key"] for p in _keys(env)] == []
    # 引用不在快照里：报错，不悄悄改成输给当前焦点元素
    r = env.post("/api/ai_browser/type", {"text": "hi", "ref": "e999"})
    assert r["ok"] is False and "e999" in r["err"], r
    assert [p for p in _method(env, "Input.insertText")] == [{"text": "hi"}]


def test_type_without_selector_keeps_content_and_can_press_enter(env):
    env.attach()
    r = env.post("/api/ai_browser/type", {"text": "ok", "enter": True})
    assert r["ok"] and "（回车确认）" in r["text"]
    # 默认整段即时：正文是一次 insertText，回车照旧是按键；没给 selector：不点、不清空
    assert [(m, p) for m, p, _t in env.calls if m == "Input.insertText"] == [
        ("Input.insertText", {"text": "ok"})]
    keys = [(p["type"], p["key"], p["modifiers"]) for p in _keys(env)]
    assert keys == [("keyDown", "Enter", 0), ("keyUp", "Enter", 0)]
    assert _method(env, "Input.dispatchMouseEvent") == []
    # 对照：传 slow 才逐字键入。逐字路径也带物理键 code（与 _key 同口径；对抗复审指出原先不一致）
    env.post("/api/ai_browser/type", {"text": "ok", "enter": True, "slow": True})
    keys = [(p["type"], p["key"], p["modifiers"]) for p in _keys(env)][-6:]
    assert keys == [("keyDown", "o", 0), ("keyUp", "o", 0), ("keyDown", "k", 0),
                    ("keyUp", "k", 0), ("keyDown", "Enter", 0), ("keyUp", "Enter", 0)]
    assert [p["code"] for p in _keys(env)[-6:]] == [
        "KeyO", "KeyO", "KeyK", "KeyK", "Enter", "Enter"]
    env.post("/api/ai_browser/type", {"text": "a5,", "slow": True})
    assert [p["code"] for p in _keys(env)[-6:]] == [
        "KeyA", "KeyA", "Digit5", "Digit5", "Comma", "Comma"]


def test_type_unicode_or_long_uses_insert_text(env):
    env.attach()
    env.post("/api/ai_browser/type", {"text": "中文"})
    env.post("/api/ai_browser/type", {"text": "x" * 200})
    assert [p for p in _method(env, "Input.insertText")] == [
        {"text": "中文"}, {"text": "x" * 200}]
    assert _keys(env) == []
    assert env.post("/api/ai_browser/type", {"text": ""})["ok"] is False


def test_type_newline_becomes_enter(env):
    env.attach()
    # 默认整段即时：换行处照样是回车（分三段 insertText，中间两次按键）
    env.post("/api/ai_browser/type", {"text": "a\nb"})
    assert [p["text"] for m, p, _t in env.calls if m == "Input.insertText"] == ["a", "b"]
    keys = [(p["type"], p["key"]) for p in _keys(env)]
    assert keys == [("keyDown", "Enter"), ("keyUp", "Enter")]
    # 对照：逐字路径（slow）的换行也是回车
    env.post("/api/ai_browser/type", {"text": "a\nb", "slow": True})
    keys = [(p["type"], p["key"]) for p in _keys(env)]
    assert keys.count(("keyDown", "Enter")) == 2 and keys.count(("keyDown", "a")) == 1


def test_type_newline_becomes_enter_on_insert_text_path_too(env):
    # 非 ASCII / 长文本走 Input.insertText，换行如果只当文本塞进去，工具描述承诺的
    # 「换行处按回车」就只在逐字路径兑现了
    env.attach()
    env.post("/api/ai_browser/type", {"text": "第一行\n\n第三行"})
    enter = {"type": "keyDown", "key": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
             "modifiers": 0, "code": "Enter", "text": "\r", "unmodifiedText": "\r"}
    seq = [(m, p) for m, p, _t in env.calls
           if m == "Input.insertText" or (m == "Input.dispatchKeyEvent" and p["type"] != "keyUp"
                                          and p["key"] != "Shift")]
    assert seq == [("Input.insertText", {"text": "第一行"}),
                   ("Input.dispatchKeyEvent", enter), ("Input.dispatchKeyEvent", enter),
                   ("Input.insertText", {"text": "第三行"})]


def test_press_key_combos(env):
    env.attach()
    env.post("/api/ai_browser/press", {"key": "Control+a"})
    env.post("/api/ai_browser/press", {"key": "Shift+Tab"})
    env.post("/api/ai_browser/press", {"key": "x"})
    env.post("/api/ai_browser/press", {"key": " "})
    k = [p for p in _keys(env) if p["type"] != "keyUp"]
    assert k[0] == {"type": "rawKeyDown", "key": "a", "code": "KeyA",
                    "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65, "modifiers": 2}
    assert k[1]["modifiers"] == 8 and k[1]["key"] == "Tab" and "text" not in k[1]
    assert k[2] == {"type": "keyDown", "key": "x", "code": "KeyX", "text": "x",
                    "unmodifiedText": "x", "windowsVirtualKeyCode": 88,
                    "nativeVirtualKeyCode": 88, "modifiers": 0}
    assert k[3]["key"] == " " and k[3]["text"] == " " and k[3]["code"] == "Space"
    for bad, word in (({"key": "nope"}, "不认识的按键"), ({"key": "Foo+a"}, "不认识的修饰键"),
                      ({"key": ""}, "不能为空"), ({"key": "  "}, "不能为空"), ({"key": "+"}, "不能为空")):
        r = env.post("/api/ai_browser/press", bad)
        assert r["ok"] is False and word in r["err"], bad


def test_press_modifier_bits_follow_cdp_spec(env):
    # CDP Input.dispatchKeyEvent 的 modifiers：Alt=1、Ctrl=2、Meta/Command=4、Shift=8。
    # 对抗审计实锤：此前 Alt 误写成 4（那是 Meta）——Alt 快捷键全成了 Meta 快捷键
    env.attach()
    for combo, mods in (("Alt+ArrowLeft", 1), ("alt+F4", 1), ("Control+a", 2), ("Ctrl+a", 2),
                        ("Meta+a", 4), ("Cmd+a", 4), ("Command+a", 4), ("Win+a", 4),
                        ("Shift+Tab", 8), ("Control+Shift+a", 10), ("Alt+Shift+a", 9),
                        ("Ctrl+Alt+Delete", 3), ("Ctrl+Alt+Shift+a", 11)):
        before = len(_keys(env))
        assert env.post("/api/ai_browser/press", {"key": combo})["ok"] is True, combo
        got = [p for p in _keys(env)[before:] if p["type"] != "keyUp"]
        assert [p["modifiers"] for p in got] == [mods], (combo, got)
    assert ab._MODS["alt"] == 1 and ab._MODS["shift"] == 8


def test_press_shift_printable_types_shifted_character(env):
    # rawKeyDown 加 Shift 不产生文本：仅 Shift + 可打印字符要带 text（大写 / 上档符号）
    env.attach()
    for combo, key, text, code in (("Shift+a", "A", "A", "KeyA"), ("Shift+1", "!", "!", "Digit1"),
                                   ("Shift+,", "<", "<", "Comma"), ("Shift+Tab", "Tab", None, None)):
        before = len(_keys(env))
        env.post("/api/ai_browser/press", {"key": combo})
        got = [p for p in _keys(env)[before:] if p["type"] != "keyUp"]
        assert len(got) == 1 and got[0]["key"] == key and got[0]["modifiers"] == 8, combo
        assert got[0].get("text") == text, (combo, got[0])
        if code:
            assert got[0]["code"] == code


def test_press_function_keys_and_odd_characters(env):
    env.attach()
    for name, vk in (("F1", 112), ("f5", 116), ("F12", 123)):
        before = len(_keys(env))
        assert env.post("/api/ai_browser/press", {"key": name})["ok"] is True
        got = _keys(env)[before:]
        assert got[0]["windowsVirtualKeyCode"] == vk and got[0]["code"] == name.upper()
    # 大写后会变长的字符（ß → SS）：不能让 ord() 炸成「未知错误」
    before = len(_keys(env))
    for name in ("ß", "Space", "space"):
        r = env.post("/api/ai_browser/press", {"key": name})
        assert r["ok"] is True, (name, r)
    got = _keys(env)[before:]      # 每个按键两个事件：down、up
    # ß：虚拟键码取不到就不给；code 也不能硬拼成 "KeySS"（对抗复审指出）
    assert got[0]["windowsVirtualKeyCode"] == 0 and "code" not in got[0] and got[0]["text"] == "ß"
    assert got[2]["code"] == "Space" and got[4]["code"] == "Space"      # "Space" 与 "space" 都认
    assert got[4]["key"] == " "


def test_press_key_code_for_digits_and_punctuation(env):
    env.attach()
    for combo, code, text in (("5", "Digit5", "5"), ("Shift+5", "Digit5", "%"),
                              (",", "Comma", ","), ("Shift+,", "Comma", "<"),
                              ("?", "Slash", "?"), ("-", "Minus", "-")):
        before = len(_keys(env))
        assert env.post("/api/ai_browser/press", {"key": combo})["ok"] is True, combo
        got = _keys(env)[before:]
        assert [p["code"] for p in got] == [code, code] and got[0].get("text") == text, (combo, got)


def test_history_and_reload_run_inside_the_page(env):
    # 回归保护（端到端实锤）：不能用 CDP Page 域的导航命令——guest 的框架挂在宿主
    # 页面的框架树上，Page.reload 会把宿主页面（整个前端控制台界面）一起重载
    env.attach()
    _js(env, {_HIST_JS("Back", "back"): True, _HIST_JS("Forward", "Forward"): False,
              "location.reload()": None})
    assert env.post("/api/ai_browser/back")["text"] == "已后退"
    assert env.post("/api/ai_browser/forward")["text"] == "没有更靠后的页面"
    r = env.post("/api/ai_browser/reload", {})
    assert r["loaded"] is True and r["text"] == "已重新加载"
    sent = _sent_methods(env)
    for banned in ("Page.reload", "Page.navigateToHistoryEntry", "Page.getNavigationHistory"):
        assert banned not in sent, banned
    # 后退真走了才推指示帧（状态条：正在后退…）；没得退就不推
    assert [o["text"] for o in env.ops()] == ["后退", "重新加载"]
    # 页面立刻开始重载、location.reload() 的回包没等到：不算失败
    env.replies["Runtime.evaluate"] = lambda p: (_ for _ in ()).throw(
        cdp.CdpError("WS 读取失败: 页面可能已关闭"))
    env.load_ok[0] = False
    r = env.post("/api/ai_browser/reload", {})
    assert r["ok"] is True and r["loaded"] is False and "没等到加载完成" in r["text"]


def test_reloading_invalidates_the_old_snapshot_refs(env, monkeypatch):
    """重新加载也是换了页面：上一份快照的引用指向的是旧页面的节点，照样作废——与导航同一条
    规矩。不作废的话，AI 拿着重载前的引用去点，点的是另一份文档里的位置。回包没等到（页面
    立刻开始重载）也算换了页面。"""
    env.attach()
    _js(env, {"location.reload()": None})
    calls, real = [], ab._refs.reset
    monkeypatch.setattr(ab._refs, "reset", lambda: (calls.append(1), real()))
    assert env.post("/api/ai_browser/reload", {})["loaded"] is True
    assert calls == [1]
    env.replies["Runtime.evaluate"] = lambda p: (_ for _ in ()).throw(
        cdp.CdpError("WS 读取失败: 页面可能已关闭"))
    assert env.post("/api/ai_browser/reload", {})["ok"] is True
    assert calls == [1, 1]
    # 对照：不换页面的操作不作废引用（历史前进没得进，页面没动）
    env.replies["Runtime.evaluate"] = lambda p: {"result": {"value": None}}
    assert env.post("/api/ai_browser/forward", {})["text"] == "没有更靠后的页面" and calls == [1, 1]


def test_hidden_window_self_wakes_then_still_operates(env):
    # 2026-11-25 用户令「仿照 zcode：AI 浏览器要能后台 / 最小化 / 失焦下继续控制」。
    # 旧行为是 hidden 直接拒绝并报错——那等于把「后台可用」判了死刑。现在改为：
    # 先尝试唤醒（焦点模拟 + 生命周期 active + 强制视口），**仍不拒绝**，
    # 照常下发输入/截图，只在返回文案里如实提示风险。
    env.attach()
    png = b"\x89PNG" + b"0" * 30
    env.replies["Page.captureScreenshot"] = {"data": base64.b64encode(png).decode()}
    env.replies["Page.getLayoutMetrics"] = {"cssLayoutViewport":
                                            {"clientWidth": 1024, "clientHeight": 768}}
    _js(env, {"document.visibilityState": "hidden"})
    _ready(env)
    for path, body in (("click", {"ref": "e1"}), ("click", {"x": 1, "y": 2}),
                       ("type", {"text": "a"}), ("press", {"key": "Enter"}),
                       ("screenshot", {})):
        r = env.post("/api/ai_browser/" + path, body)
        assert r["ok"] is True, (path, r)
        assert "当前不可见（hidden）" in r["text"], (path, r)
    # 唤醒手段真的发了：焦点模拟 + 生命周期激活 + 强制视口。
    # 5 次操作各唤醒一次——**不可见时截图不重复跑**（每跑一遍最坏多 30s，
    # 会烧穿 MCP 的 100s HTTP 超时），所以正好是 5 次，不是 6 次。
    sent = _sent_methods(env)
    assert "Emulation.setFocusEmulationEnabled" in sent
    assert "Page.setWebLifecycleState" in sent
    assert [p["width"] for p in _method(env, "Emulation.setVisibleSize")] == [1024] * 5
    # 输入照常下发（hidden 不再是拦路虎）
    assert len(_method(env, "Input.dispatchMouseEvent")) >= 3
    assert [p for p in _keys(env) if p["type"] != "keyUp"]
    # 读页面内容的操作不受影响
    _js(env, {"document.visibilityState": "hidden", "document.title": "T"})
    assert env.post("/api/ai_browser/eval", {"expression": "document.title"})["text"] == "T"
    # 窗口可见时：不发任何唤醒命令、文案干净；也不改变别的报错
    env.calls.clear()
    _js(env, {"document.visibilityState": "visible"})
    r = env.post("/api/ai_browser/press", {"key": "Tab"})
    assert r["text"] == "已按键 Tab", r
    sent = _sent_methods(env)
    # 可见时不唤醒（按键前的焦点模拟不算唤醒）
    for wake in ("Page.setWebLifecycleState", "Emulation.setVisibleSize"):
        assert wake not in sent, wake
    # 引用不在快照里：不猜着点，报错教模型重新取快照
    assert "browser_snapshot" in env.post("/api/ai_browser/click", {"ref": "e999"})["err"]


def test_screenshot_falls_back_when_first_capture_fails(env):
    # 可见页面第一段截图失败（偶发超时）：退到「强制视口 → 再截」，成功就不碰离屏
    env.attach()
    png = b"\x89PNG" + b"0" * 30
    state = {"n": 0}

    def _shot(p):
        state["n"] += 1
        if state["n"] == 1:
            raise cdp.CdpError("页面无响应（Page.captureScreenshot 超时 20s）")
        return {"data": base64.b64encode(png).decode()}

    env.replies["Page.captureScreenshot"] = _shot
    env.replies["Page.getLayoutMetrics"] = {"cssLayoutViewport":
                                            {"clientWidth": 800, "clientHeight": 600}}
    _js(env, {"document.visibilityState": "visible"})
    r = env.post("/api/ai_browser/screenshot", {})
    assert r["ok"] is True and r["text"].startswith("已保存"), r
    shots = _method(env, "Page.captureScreenshot")
    assert len(shots) == 2 and shots[1].get("fromSurface") is None, shots
    assert [p["width"] for p in _method(env, "Emulation.setDeviceMetricsOverride")] == [800]
    assert _method(env, "Emulation.clearDeviceMetricsOverride") == [{}]


def test_screenshot_when_hidden_always_reissues_the_wake_chain(env):
    # 受控实验实锤（真实最小化 + WebView guest）：
    #   · 未唤醒的 hidden 页 captureScreenshot 会挂到超时
    #   · 焦点模拟 + setWebLifecycleState('active') 之后普通截图 66~86ms 出图
    #   · fromSurface:false 反而挂死（只能最后兜底）
    #   · **焦点模拟是粘性的**：做过一次页面就永远自报 visible，所以截图不能
    #     按 visibilityState 早退——必须每次强制重发唤醒链
    env.attach()
    png = b"\x89PNG" + b"0" * 30
    shots = []

    def _shot(p):
        shots.append(dict(p))
        if len(shots) == 1:
            raise cdp.CdpError("页面无响应（Page.captureScreenshot 超时 3s）")
        return {"data": base64.b64encode(png).decode()}

    env.replies["Page.captureScreenshot"] = _shot
    env.replies["Page.getLayoutMetrics"] = {"cssLayoutViewport":
                                            {"clientWidth": 760, "clientHeight": 520}}
    _js(env, {"document.visibilityState": "hidden"})
    r = env.post("/api/ai_browser/screenshot", {})
    assert r["ok"] is True and r["text"].startswith("已保存"), r
    sent = _sent_methods(env)
    assert "Emulation.setFocusEmulationEnabled" in sent
    assert "Page.setWebLifecycleState" in sent
    assert [p["width"] for p in _method(env, "Emulation.setDeviceMetricsOverride")] == [760]
    assert _method(env, "Emulation.clearDeviceMetricsOverride") == [{}]
    # 第二段是普通真帧（不是离屏）；离屏只在它也不成时才用
    assert len(shots) == 2 and shots[1].get("fromSurface") is None, shots
    # 全失败要报清每一步
    env.calls.clear()
    env.replies["Page.captureScreenshot"] = cdp.CdpError("就是不给帧")
    r = env.post("/api/ai_browser/screenshot", {})
    assert r["ok"] is False and "截图失败" in r["err"] and "就是不给帧" in r["err"], r
    assert len(_method(env, "Page.captureScreenshot")) == 3      # 原始 / 强制视口 / 离屏


def test_screenshot_visible_page_uses_the_real_frame_without_metrics(env):
    # 窗口可见时：真帧 66~86ms，不该强加 DeviceMetricsOverride（会改变页面视口，
    # 让后续布局/坐标与用户所见不一致）
    env.attach()
    png = b"\x89PNG" + b"0" * 30
    env.replies["Page.captureScreenshot"] = {"data": base64.b64encode(png).decode()}
    _js(env, {"document.visibilityState": "visible"})
    r = env.post("/api/ai_browser/screenshot", {})
    assert r["ok"] is True, r
    assert len(_method(env, "Page.captureScreenshot")) == 1
    assert _method(env, "Emulation.setDeviceMetricsOverride") == []


def test_wake_turns_page_visible_but_screenshot_still_reissues_wake_chain(env):
    # 端到端实锤的坑：焦点模拟是**粘性**的——做过一次页面就永远自报 visible，
    # 合成器却可能仍是 hidden。若按「现在 visible 了」早退，就会漏掉生命周期
    # 激活这一步，截图随即挂满超时。所以截图每次都强制重发唤醒链。
    env.attach()
    png = b"\x89PNG" + b"0" * 30
    vis = {"v": "hidden"}

    def _eval(p):
        expr = p.get("expression") or ""
        if expr == "document.visibilityState":
            return {"result": {"value": vis["v"]}}
        if expr == "document.readyState":
            return {"result": {"value": "complete"}}
        return {"result": {"value": ""}}

    env.replies["Runtime.evaluate"] = _eval
    env.replies["Emulation.setFocusEmulationEnabled"] = lambda p: (
        vis.update(v="visible"), {})[1]        # 焦点模拟让页面改口说 visible
    env.replies["Page.captureScreenshot"] = {"data": base64.b64encode(png).decode()}
    env.replies["Page.getLayoutMetrics"] = {"cssLayoutViewport":
                                            {"clientWidth": 900, "clientHeight": 700}}
    r = env.post("/api/ai_browser/screenshot", {})
    assert r["ok"] is True, r
    sent = _sent_methods(env)
    assert "Page.setWebLifecycleState" in sent, sent
    assert "Emulation.setFocusEmulationEnabled" in sent
    # 关键：第一次之后页面已经自报 visible。第二次截图**仍须**强制重发唤醒链
    # ——否则粘性焦点模拟会让它跳过生命周期激活，截图又挂满超时。
    env.calls.clear()
    assert vis["v"] == "visible"
    r2 = env.post("/api/ai_browser/screenshot", {})
    assert r2["ok"] is True, r2
    sent2 = _sent_methods(env)
    assert "Page.setWebLifecycleState" in sent2, sent2
    assert "Emulation.setFocusEmulationEnabled" in sent2, sent2


def test_unreadable_visibility_still_wakes_and_says_so(env):
    # 缺陷回归（对抗审计指出）：eval 抛异常（页面导航中/忙/超时）→ 原实现静默
    # 早退：一条唤醒命令都不发、提示为空，给 AI「一切正常」的假象。页面正忙恰是
    # 最需要唤醒的时刻。现在必须：照跑唤醒链，并如实说「这次没读到状态」。
    env.attach()
    env.replies["Runtime.evaluate"] = cdp.CdpError("页面无响应（Runtime.evaluate 超时 10s）")
    env.replies["Page.getLayoutMetrics"] = {"cssLayoutViewport":
                                            {"clientWidth": 800, "clientHeight": 600}}
    r = env.post("/api/ai_browser/click", {"x": 1, "y": 2})
    assert r["ok"] is True, r
    sent = _sent_methods(env)
    assert "Emulation.setFocusEmulationEnabled" in sent, "读不到状态也要唤醒"
    # 页面忙到读不到状态时不发按键（按键可能落错地方）：如实报错，不盲发
    kp = env.post("/api/ai_browser/press", {"key": "Tab"})
    assert kp["ok"] is False and "拿不到键盘焦点" in kp["err"], kp
    assert "Page.setWebLifecycleState" in sent
    assert "没读到页面可见性" in r["text"], r
    # 但不能谎称「窗口不可见」——那是没测准的事
    assert "当前不可见" not in r["text"], r


def test_click_when_clearly_visible_does_not_wake(env):
    # 可见时一条唤醒命令都不该发（省 CDP 往返，也不碰页面）
    env.attach()
    _js(env, {"document.visibilityState": "visible"})
    _ready(env)
    r = env.post("/api/ai_browser/click", {"ref": "e1"})
    assert r["ok"] is True and r["text"] == '已点击 button "按钮"', r
    sent = _sent_methods(env)
    for m in ("Emulation.setFocusEmulationEnabled", "Page.setWebLifecycleState",
              "Emulation.setVisibleSize"):
        assert m not in sent, (m, sent)


def test_wake_failures_are_reported_not_swallowed(env):
    # 唤醒命令失守时要能在返回文案里看见（原先全被 except: pass 吞掉，
    # 端到端排查时完全分不清「唤醒了但没用」和「唤醒命令根本没发出去」）
    env.attach()
    env.replies["Emulation.setFocusEmulationEnabled"] = cdp.CdpError("不支持该方法")
    _js(env, {"document.visibilityState": "hidden"})
    r = env.post("/api/ai_browser/press", {"key": "Tab"})
    assert r["ok"] is True, r
    assert "唤醒命令失败" in r["text"] and "focusEmu" in r["text"], r


# ---------- 5. wait / eval / dom / screenshot ----------

def test_wait_fixed_ms_is_capped(env):
    env.attach()
    r = env.post("/api/ai_browser/wait", {"ms": 500})
    assert r["ok"] is True and r["text"] == "已等待 500 毫秒"
    assert abs(env.clock.slept - 0.5) < 1e-6
    env.clock.slept = 0.0
    env.post("/api/ai_browser/wait", {"ms": 999999})          # 上限 10 秒
    assert abs(env.clock.slept - 10.0) < 1e-6
    assert _method(env, "Runtime.evaluate") == []             # 固定等待不查页面
    assert env.post("/api/ai_browser/wait", {})["ok"] is False


def test_wait_text_hit_and_timeout(env):
    env.attach()
    _js(env, {"(function(){var f=" + ab._refs.WAIT_FN + ";return f(" + json.dumps({"text": "好了"}) + ");})()": True})
    r = env.post("/api/ai_browser/wait", {"text": "好了"})
    assert r["ok"] is True and "等到了" in r["text"], r
    # 等不到：到点就报错，说明等的是什么，教模型去看快照
    t0 = env.clock.time()
    r = env.post("/api/ai_browser/wait", {"text": "不存在的话", "timeout": 2})
    assert r["ok"] is False and "没出现文字" in r["err"] and "browser_snapshot" in r["err"], r
    assert abs(env.clock.time() - t0 - 2.0) < 1e-6
    # 什么条件都没给、也没给 ms
    r = env.post("/api/ai_browser/wait", {})
    assert r["ok"] is False and "text" in r["err"], r


def test_eval_dom_screenshot(env, monkeypatch, tmp_path):
    env.attach()
    monkeypatch.setattr(ab._st, "DATA_DIR", str(tmp_path))    # 项目约定：数据目录只认 DATA_DIR
    _js(env, {"1+1": 2, "location.pathname": "/", "document.title": "T",
              "document.readyState": "complete"})
    assert env.post("/api/ai_browser/eval", {"expression": "1+1"})["text"] == "2"
    assert "缺少必填参数" in env.post("/api/ai_browser/eval", {})["err"]
    # 按 CSS 选择器列元素的那个端点退役了：读页面一律取快照
    assert env.post("/api/ai_browser/dom", {"selector": "div"}) is None      # 404：端点没了
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    env.replies["Page.captureScreenshot"] = {"data": base64.b64encode(png).decode()}
    r = env.post("/api/ai_browser/screenshot", {})
    assert r["ok"] and os.path.isfile(r["path"]) and r["path"].startswith(str(tmp_path))
    assert r["path"].startswith(os.path.join(str(tmp_path), "ai_browser")) and "已保存" in r["text"]
    with open(r["path"], "rb") as f:
        assert f.read() == png
    env.replies["Page.getLayoutMetrics"] = {"cssContentSize": {"width": 1200.5, "height": 3000}}
    env.post("/api/ai_browser/screenshot", {"full": True})
    shot = _method(env, "Page.captureScreenshot")[-1]
    assert shot["clip"]["width"] == 1200.5 and shot["captureBeyondViewport"] is True
    env.replies["Page.captureScreenshot"] = {"data": ""}
    assert "截图没有拿到数据" in env.post("/api/ai_browser/screenshot", {})["err"]


def test_screenshot_dir_follows_data_dir(env, monkeypatch, tmp_path):
    # 用户把数据目录迁走后，截图必须跟着走（不是钉死在工具目录）
    env.attach()
    moved = tmp_path / "别处" / "数据"
    monkeypatch.setattr(ab._st, "DATA_DIR", str(moved))
    env.replies["Page.captureScreenshot"] = {"data": base64.b64encode(b"\x89PNG" + b"0" * 30).decode()}
    r = env.post("/api/ai_browser/screenshot", {})
    assert r["ok"] and os.path.dirname(r["path"]) == os.path.join(str(moved), "ai_browser")


def test_expression_error_is_reported(env):
    env.attach()
    env.replies["Runtime.evaluate"] = {"result": {}, "exceptionDetails": {
        "exception": {"description": "ReferenceError: foo is not defined"}}}
    r = env.post("/api/ai_browser/eval", {"expression": "foo()"})
    assert r["ok"] is False and "表达式异常: ReferenceError" in r["err"]


def test_only_a_parse_time_syntax_error_triggers_the_unwrapped_rerun(env):
    """包装破坏了语法（顶层 await 在全局作用域里解析不过）：解析期就挂了、表达式没执行过，回退到
    裸表达式重跑一次。运行时异常哪怕文字里带「SyntaxError」（页面脚本 throw new Error("SyntaxError")）
    不重跑——那种表达式已经执行过，重跑会让带副作用的它执行第二次。"""
    env.attach()
    _js(env, {})                                   # 离屏检测的三段脚本走默认桩（无问题）
    prev = env.replies["Runtime.evaluate"]
    expr, seen = "await fetch('/x')", []

    def evaluate(p):
        e = str(p.get("expression", ""))
        if e == ab._arm(expr):
            return {"result": {}, "exceptionDetails": {"exception": {
                "description": "SyntaxError: await is only valid in async functions"}}}
        if e == expr:
            seen.append(e)
            return {"result": {"value": "done"}}
        return prev(p)
    env.replies["Runtime.evaluate"] = evaluate
    r = env.post("/api/ai_browser/eval", {"expression": expr})
    assert r["ok"] and r["text"] == "done" and seen == [expr], r        # 重跑了裸表达式，且只跑一次
    expr2 = "throw new Error('SyntaxError: fake')"

    def evaluate2(p):
        e = str(p.get("expression", ""))
        if e == ab._arm(expr2):
            return {"result": {}, "exceptionDetails": {"exception": {"description": "Error: SyntaxError: fake"}}}
        if e == expr2:
            seen.append(e)
            return {"result": {"value": "ran twice"}}
        return prev(p)
    env.replies["Runtime.evaluate"] = evaluate2
    r = env.post("/api/ai_browser/eval", {"expression": expr2})
    assert r["ok"] is False and "表达式异常: Error: SyntaxError: fake" in r["err"], r
    assert seen == [expr], seen                                         # 运行时异常：裸表达式一次都没跑


def test_every_operation_emits_an_indicator_frame(env):
    # 拍板③（操作可视化）+ 用户主动重开的入口：用户关掉分屏 tab 后，AI 的任何
    # 一步操作都会让「AI 浏览器」tab 重新出现——只有导航/点击才推帧的话，
    # AI 接着只读页面（eval / 截图 / console）时用户就没有入口把视图调回来
    env.attach()
    _js(env, {_HIST_JS("Back", "back"): True, "location.reload()": None,
              "document.title || ''": "", "location.href": "https://x/"})
    env.replies["Page.navigate"] = {"frameId": "F"}
    env.replies["Page.captureScreenshot"] = {"data": base64.b64encode(b"\x89PNG" + b"0" * 30).decode()}
    start = len(env.sent)
    for path, body in (("navigate", {"url": "https://x/"}), ("eval", {"expression": "1"}),
                       ("wait", {"ms": 1}),
                       ("screenshot", {}), ("console", {}), ("network", {}),
                       ("back", {}), ("forward", {}), ("reload", {}),
                       ("press", {"key": "Enter"}), ("type", {"text": "t"}),
                       ("click", {"x": 1, "y": 2})):
        assert env.post("/api/ai_browser/" + path, body)["ok"] is True, path
    got = [i.get("op") for _t, i in env.sent[start:] if i.get("action") == "ai_browser_op"]
    for op in ("navigate", "eval", "wait", "screenshot", "console", "network",
               "press", "type", "click"):
        assert op in got, op
    assert got.count("navigate") == 3                    # 导航 + 后退 + 重载
    by_op = {o["op"]: o for o in env.ops()}
    assert by_op["eval"]["text"] == "1" and by_op["wait"]["text"] == "1 ms"
    assert by_op["screenshot"]["text"] == "" and by_op["console"]["text"] == ""
    # 指示帧带的是给状态条用的短文案，不是整段脚本
    env.post("/api/ai_browser/eval", {"expression": "第一行();\n第二行();"})
    assert env.ops()[-1]["text"] == "第一行();"


# ---------- 6. console / network 缓冲 ----------

def _feed_console_and_net(env):
    now = env.clock.time()
    ab._on_evt({"method": "Runtime.consoleAPICalled", "params": {"type": "log", "args": [
        {"value": "hello"}, {"type": "string", "value": "world"},
        {"type": "object", "description": "Object"}]}})
    ab._on_evt({"method": "Runtime.consoleAPICalled", "params": {
        "type": "warning", "args": [{"value": 42}]}})
    ab._on_evt({"method": "Runtime.exceptionThrown", "params": {"exceptionDetails": {
        "exception": {"description": "TypeError: boom"}}}})
    ab._on_evt({"method": "Log.entryAdded", "params": {"entry": {
        "level": "error", "text": "Failed to load resource"}}})
    ab._on_evt({"method": "Network.requestWillBeSent", "params": {"requestId": "r1", "type": "Document", "request": {
        "url": "https://x/page", "method": "GET"}}})
    ab._on_evt({"method": "Network.responseReceived", "params": {"requestId": "r1", "response": {"status": 200}}})
    ab._on_evt({"method": "Network.loadingFinished", "params": {"requestId": "r1", "encodedDataLength": 4096}})
    ab._on_evt({"method": "Network.requestWillBeSent", "params": {"requestId": "r2", "type": "XHR", "request": {
        "url": "https://x/api/missing", "method": "POST"}}})
    ab._on_evt({"method": "Network.responseReceived", "params": {"requestId": "r2", "response": {"status": 404}}})
    ab._on_evt({"method": "Network.loadingFinished", "params": {"requestId": "r2", "encodedDataLength": 12}})
    ab._on_evt({"method": "Network.requestWillBeSent", "params": {"requestId": "r3", "type": "Script", "request": {
        "url": "https://x/api/down.js", "method": "GET"}}})
    ab._on_evt({"method": "Network.loadingFailed", "params": {"requestId": "r3", "errorText": "net::ERR_TIMED_OUT"}})
    ab._on_evt({"method": "Network.requestWillBeSent", "params": {"requestId": "r4", "type": "Fetch", "request": {
        "url": "https://x/api/stream", "method": "GET"}}})
    ab._on_evt({"method": "Page.frameNavigated", "params": {}})      # 无关事件：忽略
    return now


def test_console_history(env):
    env.attach()
    _feed_console_and_net(env)
    r = env.post("/api/ai_browser/console", {"tail": 50})
    lines = r["text"].split("\n")
    assert lines[0] == "统计: error 2, warn 1（缓冲起点=视图最近一次连接）"
    assert lines[1].endswith("[log] hello world Object")
    assert any(l.endswith("[warn] 42") for l in lines)
    assert any(l.endswith("[error] TypeError: boom") for l in lines)
    assert any(l.endswith("[error] Failed to load resource") for l in lines)
    r = env.post("/api/ai_browser/console", {"level": "error"})
    assert "TypeError: boom" in r["text"] and "hello world" not in r["text"]
    r = env.post("/api/ai_browser/console", {"level": "warn"})
    assert "[warn] 42" in r["text"] and "hello world" not in r["text"]
    r = env.post("/api/ai_browser/console", {"tail": 1})
    assert "（已省略最早 3 条，显示最新 1 条）" in r["text"]


def _once_in_history():
    with ab._hist_lock:
        return sum(1 for it in ab._console_buf if it["text"] == "once"), len(ab._console_buf)


def test_console_live_window_counts_only_what_arrives_in_it(env):
    # 事件只有一条来源：常驻连接的接收线程交给 _on_evt 即时归档。实时窗口只数窗口内到达的，
    # 不再写第二份（从前监听线程与临时会话各收一份，统计会翻倍）
    env.attach()
    _feed_console_and_net(env)
    r = env.post("/api/ai_browser/console", {})
    assert "实时窗口" not in r["text"]
    once = {"method": "Runtime.consoleAPICalled", "params": {"type": "error", "args": [], "executionContextId": 1}}
    later = {"method": "Runtime.consoleAPICalled", "params": {"type": "log", "args": [], "executionContextId": 1}}
    env.later.extend([once, later, {"method": "Page.loadEventFired", "params": {}}])
    before = _once_in_history()
    r = env.post("/api/ai_browser/console", {"live_seconds": 1})
    assert "实时窗口 1s 收到 2 条" in r["text"], r["text"]     # 第三条不是控制台事件
    assert _once_in_history() == before                       # 归档是接收线程回调的事，窗口自己不写


def test_console_rejects_nan_live_seconds(env):
    """live_seconds 给成 nan：min / max 拦不住它，原先算成上限、干等满 30 秒才回。现在当场报明原因。"""
    env.attach()
    r = env.post("/api/ai_browser/console", {"live_seconds": "nan"})
    assert r["ok"] is False and r["err"] == "live_seconds 不能是 nan", r


def test_network_window(env):
    env.attach()
    now = _feed_console_and_net(env)
    r = env.post("/api/ai_browser/network", {"seconds": 10})
    lines = r["text"].split("\n")
    assert lines[0] == "最近 10s，共 4 请求 | 失败 1 | 4xx/5xx 1"
    assert lines[1] == "  !! FAIL:net::ERR_TIMED_OUT https://x/api/down.js"   # 失败的排最前
    assert lines[2] == "  !! 404 https://x/api/missing"
    assert "200 GET https://x/page Document 4k" in lines
    assert "[stream] GET https://x/api/stream Fetch " in r["text"]
    # 时间窗口：只留最近 5 秒（把前两条拨到 8 秒前）
    with ab._hist_lock:
        for rid in ("r1", "r2"):
            ab._net_buf[rid]["t"] = now - 8
    r = env.post("/api/ai_browser/network", {"seconds": 5})
    assert "共 2 请求 | 失败 1 | 4xx/5xx 0" in r["text"] and "/page" not in r["text"]
    r = env.post("/api/ai_browser/network", {"seconds": 10, "filter": "api"})
    assert "共 3 请求" in r["text"] and "/page" not in r["text"]


def test_attach_new_view_clears_history(env):
    part = {"partition": "persist:fc-ai-browser"}
    env.attach()
    _feed_console_and_net(env)
    assert len(ab._console_buf) == 4
    env.post("/api/ai_browser/attach", dict(part, wc_id=7, target_id="T1"))      # 同一视图：不清
    assert len(ab._console_buf) == 4
    env.targets.append({"id": "T2", "type": "webview"})
    env.post("/api/ai_browser/attach", dict(part, wc_id=9, target_id="T2"))      # 换了视图：清
    assert len(ab._console_buf) == 0 and len(ab._net_buf) == 0


def test_console_item_ignores_other_events():
    assert ab._console_item({"method": "Page.loadEventFired"}) is None
    assert ab._console_item({"method": "Log.entryAdded", "params": {"entry": {
        "level": "warning", "text": "w"}}})["lv"] == "warn"


# ---------- 7. MCP 进程侧 ----------

def test_mcp_browser_tools_delegate_to_backend(monkeypatch):
    posted = []
    monkeypatch.setattr(mcp, "_post", lambda url, path, body, timeout=30: posted.append(
        (path, body, timeout)) or {"ok": True, "text": "T:" + path.rsplit("/", 1)[-1]})
    u = "http://backend"
    assert mcp.tool_browser_navigate(u, {"url": "https://x", "timeout": 3}) == "T:navigate"
    assert posted[-1][1] == {"url": "https://x", "timeout": 3.0}
    assert posted[-1][2] == 263                        # HTTP 超时 = 等待上限 3 秒 + 余量
    assert mcp.tool_browser_wait(u, {"text": "好了", "timeout": 2}) == "T:wait"
    assert posted[-1][1] == {"text": "好了", "timeout": 2} and posted[-1][2] == mcp._WAIT_HTTP_TIMEOUT   # 预算最多 10 秒，HTTP 超时另给
    # 对抗复审：AI 把秒当毫秒传——后端自己会夹，但 MCP 的 HTTP 超时按它算，也必须夹
    mcp.tool_browser_navigate(u, {"url": "https://x", "timeout": 30000})
    assert posted[-1][1] == {"url": "https://x", "timeout": 60.0} and posted[-1][2] == 320
    mcp.tool_browser_navigate(u, {"url": "https://x", "timeout": "abc"})   # 非数字：不传，后端用缺省
    assert posted[-1][1] == {"url": "https://x"} and posted[-1][2] == 260
    mcp.tool_browser_click(u, {"x": 0, "y": 5.5, "button": "right", "selector": None})
    assert posted[-1][1] == {"x": 0, "y": 5.5, "button": "right"}   # None 不传；0 照传
    mcp.tool_browser_click(u, {})
    assert posted[-1][1] == {}
    mcp.tool_browser_type(u, {"text": "hi", "enter": True})
    assert posted[-1][1] == {"text": "hi", "enter": True}
    mcp.tool_browser_console(u, {"live_seconds": 5, "level": "error"})
    assert posted[-1][2] == 265 and posted[-1][1] == {"live_seconds": 5, "level": "error"}
    assert mcp.tool_browser_screenshot(u, {"full": True}).startswith("T:screenshot\n用 Read")
    assert mcp.tool_browser_eval(u, {"expression": "1", "max_len": 9}) == "OK T:eval"
    mcp.tool_browser_network(u, {"seconds": 3})
    assert posted[-1][1] == {"seconds": 3}
    mcp.tool_browser_reload(u, {})
    assert posted[-1][1] == {} and posted[-1][0] == "/api/ai_browser/reload"
    assert mcp.tool_browser_back(u, {}) == "T:back"
    assert mcp.tool_browser_forward(u, {}) == "T:forward"
    mcp.tool_browser_press(u, {"key": "Control+a"})
    assert posted[-1][1] == {"key": "Control+a"} and posted[-1][2] == 260
    mcp.tool_browser_check(u, {"ref": "e3", "checked": False})
    assert posted[-1][0] == "/api/ai_browser/check" and posted[-1][1] == {"ref": "e3", "checked": False}
    mcp.tool_browser_drag(u, {"ref": "e1", "to_x": 5, "to_y": 6})
    assert posted[-1][1] == {"ref": "e1", "to_x": 5, "to_y": 6}
    mcp.tool_browser_script(u, {"script": "return 1;", "timeout": 30, "max_len": 1000})
    assert posted[-1][0] == "/api/ai_browser/script"
    assert posted[-1][1] == {"script": "return 1;", "timeout": 30, "max_len": 1000}
    assert posted[-1][2] == mcp._SCRIPT_HTTP_TIMEOUT     # 脚本的 HTTP 超时按后端最坏给，不跟着调用方的 timeout 走
    mcp.tool_browser_script(u, {"script": "return 1"})
    assert posted[-1][1] == {"script": "return 1"}       # timeout / max_len 没给就不传，后端用缺省
    # 下载记录打的是下载中心（src/net/downloads.py），不在 /api/ai_browser/* 之下
    assert mcp.tool_browser_downloads(u, {"wait": 30}) == "T:list"
    assert posted[-1][0] == "/api/downloads/list"
    assert posted[-1][1] == {"wait": 30.0} and posted[-1][2] == 105    # 30 秒预算 + 余量
    # 各工具各打各的 AI 浏览器路由（click / script 上面故意调了两次，所以按集合比）
    assert set(p for p, _b, _t in posted if p.startswith("/api/ai_browser/")) == set(
        "/api/ai_browser/" + r for r in ("navigate", "click", "type", "press", "wait",
                                         "screenshot", "eval", "console", "network",
                                         "check", "drag", "script", "back", "forward", "reload"))


def test_mcp_http_timeout_leaves_headroom_over_backend_worst_case(monkeypatch):
    """MCP 的 HTTP 超时必须盖过后端最坏耗时，否则调用方先报「后端通信失败」而后端把操作做完了——
    回报与副作用错位。后端最坏按「每次 CDP 调用都等满超时」算：等操作锁 _OP_QUEUE_WAIT + 会话重建
    （SESSION_REBUILD_WORST）+ 这一步自己最多跑多久（RUN_STEP_WORST，截图最长）
    + 这一步的等待。脚本多一项：最后一步开始之后预算就不再管它，它自己还能跑 RUN_STEP_WORST。"""
    posted = []
    monkeypatch.setattr(mcp, "_post", lambda url, path, body, timeout=30:
                        posted.append(timeout) or {"ok": True, "text": "T"})
    rebuild = ab.SESSION_REBUILD_WORST            # 认会话、找调试口、验活、等视图、握手、四个事件域
    assert rebuild == 41.0        # 1 + 1×2 + 3 + 12 + 3 + 5×4：各项取自调用链上那些函数的缺省超时
    assert ab.RUN_STEP_WORST >= 166.0     # 截图全链：读可见性 10 + Page.enable 10 + 整页量尺寸 10 + 唤醒链 70
                                          # + 三段尝试 36 + 量视口 / 改视口 / 还原 30（构成见常量的注释）
    fixed = ab._OP_QUEUE_WAIT + rebuild + ab.RUN_STEP_WORST            # 不含等待的单步最坏
    assert fixed + 25.0 <= mcp._AIBR_HTTP_SLACK                         # 余量：常量的构成见它的注释
    mcp.tool_browser_navigate("http://b", {"url": "https://x", "timeout": 30000})   # 等待 60 秒
    assert posted[-1] == 320 and posted[-1] >= fixed + 60.0
    mcp.tool_browser_click("http://b", {"ref": "e1"})                  # 不带等待的单步
    assert posted[-1] == 260 and posted[-1] >= fixed
    mcp.tool_browser_screenshot("http://b", {})                         # 截图：RUN_STEP_WORST 就是按它算的
    assert posted[-1] == 260 and posted[-1] >= fixed
    mcp.tool_browser_console("http://b", {"live_seconds": 30})         # 实时窗口最多 30 秒
    assert posted[-1] == 290 and posted[-1] >= fixed + 30.0
    mcp.tool_browser_wait("http://b", {"text": "x", "timeout": 999})   # 后端夹到 10 秒
    assert posted[-1] == 90.0 and posted[-1] >= ab._OP_QUEUE_WAIT + rebuild + 10.0
    # 脚本：多步的耗时在预算里叠加，单步公式盖不住；HTTP 超时按「等锁 + 会话重建 + 总预算 + 最后一步 + 余量」给
    from src.harness.ai_browser_script import driver
    mcp.tool_browser_script("http://b", {"script": "return 1", "timeout": 999})
    assert posted[-1] == mcp._SCRIPT_HTTP_TIMEOUT
    assert posted[-1] >= ab._OP_QUEUE_WAIT + rebuild + driver.MAX_BUDGET + ab.RUN_STEP_WORST + 25.0


def test_mcp_browser_script_text_brings_back_the_result_logs_and_where_it_failed(monkeypatch):
    """browser_script 的结果在后端没有 text：成败、返回值、日志、失败在哪一步与现场各是各的字段。
    MCP 这一层要都交给模型并结论在前：只回「OK」的话返回值拿不到（脚本省往返的核心用途就不成立），
    脚本没跑完模型也不知道、还以为全做成了。桩按后端的真实形态给（driver.run 的返回形状）。"""
    real = {}
    monkeypatch.setattr(mcp, "_post", lambda *a, **k: dict(real))
    base = {"ok": True, "result": None, "logs": [], "steps": [], "images": [], "n_steps": 0,
            "elapsed": 0.0, "budget": 120.0, "error": None, "scene": None}
    real.update(base, ran=True, result={"rows": 3, "sample": ["a"]}, n_steps=7, elapsed=4.5,
                logs=["[log] 第 1 页", "[log] 第 2 页"], steps=[{"op": "click", "ms": 12, "ok": True}] * 7)
    out = mcp.tool_browser_script("http://b", {"script": "return 1"})
    assert out == ("脚本完成：7 步、4.5 秒\n返回值：{\"rows\": 3, \"sample\": [\"a\"]}\n"
                   "日志（尾部 2 行）：\n[log] 第 1 页\n[log] 第 2 页"), out
    real.update(ran=False, result=None, n_steps=3, steps=[{"op": "goto", "ok": True}] * 2 + [{"op": "click", "ok": False}],
                logs=["[log] 填好了"], scene="按钮「登录」 [e5]\n链接「忘记密码」 [e6]", error={
                    "code": "timeout", "name": "BrowserError", "step": 3, "op": "click",
                    "message": "等了 3 秒「登录」还是不能点（被别的东西盖住）",
                    "stack": "BrowserError: 等了 3 秒\n    at click (script.js:5:9)\n    at script.js:12:3"})
    out = mcp.tool_browser_script("http://b", {"script": "return 1"})
    assert out == ("脚本失败：第 3 步（click）：等了 3 秒「登录」还是不能点（被别的东西盖住）（code=timeout）\n"
                   "已做完 3 步：goto、goto、click\n"
                   "现场（页面快照的前几十行）：\n按钮「登录」 [e5]\n链接「忘记密码」 [e6]\n"
                   "JS 栈：\nBrowserError: 等了 3 秒\n    at click (script.js:5:9)\n    at script.js:12:3\n"
                   "日志（尾部 1 行）：\n[log] 填好了"), out
    # 还没做动作就失败（语法错、缺参数、运行器起不来）：没有步号，说清楚是「还没开始」
    real.update(ran=False, n_steps=0, steps=[], scene=None, logs=[], error={
        "code": "syntax", "name": "SyntaxError", "step": None, "op": None, "message": "第 3 行少个右括号"})
    out = mcp.tool_browser_script("http://b", {"script": "("})
    assert out == "脚本失败：还没开始做动作：第 3 行少个右括号（code=syntax）", out
    # 中途出的事（参数错、脚本自己抛的错、预算用完）没有步号：位置按已做完的步数说——页面已经被改过，
    # 不能说成「还没开始」
    real.update(n_steps=2, steps=[{"op": "goto", "ok": True}, {"op": "click", "ok": True}], scene="页面现在这样", error={
        "code": "argument", "name": "BrowserError", "step": None, "op": "wait", "message": "wait 要给一个条件"})
    out = mcp.tool_browser_script("http://b", {"script": "x"})
    assert out == ("脚本失败：做完第 2 步之后：wait 要给一个条件（code=argument）\n已做完 2 步：goto、click\n"
                   "现场（页面快照的前几十行）：\n页面现在这样"), out
    real.update(n_steps=1, steps=[{"op": "url", "ok": True}], scene=None, error={
        "code": "throw", "name": "TypeError", "step": None, "op": None, "message": "x is not a function",
        "stack": "TypeError: x is not a function\n    at script.js:3:1"})
    out = mcp.tool_browser_script("http://b", {"script": "x()"})
    assert out == "脚本失败：做完第 1 步之后：x is not a function（code=throw）\n已做完 1 步：url\n" \
                  "JS 栈：\nTypeError: x is not a function\n    at script.js:3:1", out
    # 预算用完：同样按步数说位置
    real.update(n_steps=12, steps=[{"op": "click", "ok": True}] * 12, scene="页面现在这样", logs=[], error={
        "code": "budget", "name": "BrowserError", "step": None, "op": "click", "message": "脚本超时（预算 120 秒），已做 12 步"})
    out = mcp.tool_browser_script("http://b", {"script": "for(;;){}"})
    assert out.startswith("脚本失败：做完第 12 步之后：脚本超时（预算 120 秒），已做 12 步（code=budget）\n已做完 12 步："), out
    # 返回值是截断标记：说明全长并带上前面一截
    real.update(ran=True, result={"__fc_truncated": True, "total": 90000, "head": "[1,2,3"}, error=None,
                n_steps=1, steps=[], logs=[], elapsed=0.0, scene=None)
    assert mcp.tool_browser_script("http://b", {"script": "return 1"}) == (
        "脚本完成：1 步、0 秒\n返回值：（太长，已截断：全长 90000 字符）[1,2,3")
    # 脚本里截的图不进文本：走 MCP 的图片内容块
    real.update(result={"path": "D:/shot.png"}, images=[{"path": "D:/shot.png", "image": "AAAA"}])
    out = mcp.tool_browser_script("http://b", {"script": "return 1"})
    assert isinstance(out, mcp._WithImage) and "AAAA" not in out.text, out
    assert out.images == [("AAAA", "image/png")]
    # 后端整体拒绝（等锁超时、视图没就绪）：与别的工具同一句失败文案
    real.clear()
    real.update(ok=False, err="前一个浏览器操作还没结束（已等 20 秒）——稍后重试")
    assert mcp.tool_browser_script("http://b", {"script": "return 1"}) == "失败：前一个浏览器操作还没结束（已等 20 秒）——稍后重试"


def test_mcp_console_rejects_nan_live_seconds(monkeypatch):
    """live_seconds 给成 nan：拿它算出的 HTTP 超时也是 nan，调用会以一句「Invalid value NaN」失败，模型看不懂；
    在调后端之前就拒掉、说明白。解不出数字的照旧交给后端报参数错误（超时按 0 秒的实时窗口算）。"""
    posted = []
    monkeypatch.setattr(mcp, "_post", lambda url, path, body, timeout=30:
                        posted.append(timeout) or {"ok": True, "text": "T"})
    assert mcp.tool_browser_console("http://b", {"live_seconds": "nan"}) == "失败：live_seconds 不能是 nan"
    assert mcp.tool_devtools_console("http://b", {"live_seconds": float("nan")}) == "失败：live_seconds 不能是 nan"
    assert posted == []                                           # 没拿 nan 当超时去调后端
    mcp.tool_browser_console("http://b", {"live_seconds": "abc"})
    assert posted == [mcp._AIBR_HTTP_SLACK]
    mcp.tool_browser_console("http://b", {"live_seconds": 999})
    assert posted[-1] == mcp._AIBR_HTTP_SLACK + 30                 # 实时窗口后端夹到 30 秒
    mcp.tool_browser_console("http://b", {})
    assert posted[-1] == mcp._AIBR_HTTP_SLACK


def test_mcp_failure_text_is_consistent(monkeypatch):
    # 对抗审计：失败文案自相矛盾——eval 类回「OK 失败：…」，截图类回
    # 「失败：…\n用 Read 工具查看（图像）」
    monkeypatch.setattr(mcp, "_post", lambda *a, **k: {"ok": False, "err": "视图没有及时就绪"})
    u = "http://b"
    for name, text in (("eval", mcp.tool_browser_eval(u, {"expression": "1"})),
                       ("screenshot", mcp.tool_browser_screenshot(u, {})),
                       ("click", mcp.tool_browser_click(u, {"ref": "e1"})),
                       ("navigate", mcp.tool_browser_navigate(u, {"url": "https://x"})),
                       ("console", mcp.tool_browser_console(u, {})),
                       ("network", mcp.tool_browser_network(u, {})),
                       ("script", mcp.tool_browser_script(u, {"script": "return 1"}))):
        assert text == "失败：视图没有及时就绪", (name, text)
    monkeypatch.setattr(mcp, "_post", lambda *a, **k: {"ok": False})
    assert mcp.tool_browser_press(u, {"key": "Enter"}) == "失败：后端没有说明原因"
    # 后端回了无法识别的内容（不是 JSON 对象）：也要说人话，不能落成「未知错误」
    for junk in ([1, 2], "oops", None):
        monkeypatch.setattr(mcp, "_post", lambda *a, _j=junk, **k: _j)
        assert mcp.tool_browser_press(u, {"key": "Enter"}) == "失败：后端返回了无法识别的内容（不是 JSON 对象）"
        assert mcp.tool_browser_script(u, {"script": "return 1"}) == "失败：后端返回了无法识别的内容（不是 JSON 对象）"


def test_mcp_devtools_only_goes_through_ai_browser(monkeypatch):
    """2026-11-26 用户令：「禁用，永远不允许直接操作工具，必须只能使用 AI 浏览器，
    任何 CDP 操作都必须用浏览器完成。」

    历史：v3.5.187 时 devtools_* 直连工具本体；2026-11-24 改成缺省走 AI 浏览器、
    target="app" 才直连；2026-11-26 用户实锤 AI 拿 target="app" 执行
    location.reload() 重载了用户的工具窗口——那不是诊断，是操作本体。
    现在 target 参数整个删除，五个工具**只能**转给 AI 浏览器。

    工具界面怎么操作：它就是 http://127.0.0.1:<port>/ 网页，browser_navigate 打开它。
    """
    br = []
    monkeypatch.setattr(mcp, "_aibr", lambda url, path, body=None, timeout=None, http_timeout=None:
                        br.append((path, body)) or "BR")
    u = "http://backend"
    assert mcp.tool_devtools_eval(u, {"expression": "document.title"}) == "OK BR"
    assert br[-1][0] == "eval"
    assert mcp.tool_devtools_console(u, {"tail": 5, "live_seconds": 2}) == "BR"
    assert br[-1][0] == "console"
    assert mcp.tool_devtools_network(u, {"seconds": 4.7, "filter": "api"}) == "BR"
    assert br[-1] == ("network", {"seconds": 4, "filter": "api"})
    assert mcp.tool_devtools_screenshot(u, {}).startswith("BR")
    assert br[-1][0] == "screenshot"
    # 就算调用方硬塞 target="app"，也只会被无视（不再是路由开关）
    assert mcp.tool_devtools_eval(u, {"expression": "1", "target": "app"}) == "OK BR"
    assert br[-1][0] == "eval"

def test_mcp_devtools_has_no_target_switch():
    """target 参数已删除（2026-11-26 用户令）。残留的 target 只被无视，不作路由。"""
    for t in mcp._TOOLS:
        if t["name"].startswith("devtools_"):
            assert "target" not in t["inputSchema"]["properties"], t["name"]
    assert mcp.tool_devtools_eval("http://b", {}).startswith("失败：缺少必填参数")

def test_mcp_tool_table():
    names = [t["name"] for t in mcp._TOOLS]
    assert len(names) == len(set(names))
    assert sum(n.startswith("browser_") for n in names) == 20
    for t in mcp._TOOLS:
        if t["name"].startswith("devtools_"):
            # 2026-11-26 用户令：devtools_* 没有 target 开关了，只走 AI 浏览器
            assert "target" not in t["inputSchema"]["properties"], t["name"]
        if t["name"].startswith("browser_"):
            assert hasattr(mcp, "tool_" + t["name"])          # 每个工具都有实现
    nav = next(t for t in mcp._TOOLS if t["name"] == "browser_navigate")
    assert (nav["inputSchema"]["properties"]["timeout"]["minimum"],
            nav["inputSchema"]["properties"]["timeout"]["maximum"]) == (1, 60)   # 与后端夹限一致
    assert nav["inputSchema"]["required"] == ["url"]
    wait = next(t for t in mcp._TOOLS if t["name"] == "browser_wait")
    assert (wait["inputSchema"]["properties"]["timeout"]["minimum"],
            wait["inputSchema"]["properties"]["timeout"]["maximum"]) == (0.1, 10)
    # 工具描述必须把人往 AI 浏览器上引，且明确「工具界面怎么开」（2026-11-26
    # 用户令：target 参数已删除，唯一通道是 AI 浏览器；工具界面就是那个网页）
    for t in mcp._TOOLS:
        if t["name"].startswith("devtools_"):
            d = t["description"]
            assert "AI 浏览器" in d, t["name"]
            assert "browser_navigate" in d and "127.0.0.1" in d, t["name"]
            assert 'target="app"' not in d, t["name"]   # 别再把人往直连上引
    # 只读的才允许断连重试；有副作用的（点击/输入/导航/eval）不在列
    assert {"browser_screenshot", "browser_console", "browser_network",
            "browser_downloads"} <= mcp._RETRY_SAFE_TOOLS
    assert "browser_script" not in mcp._RETRY_SAFE_TOOLS         # 里面可能有点击 / 输入，断连不许重发
    # browser_downloads 的 wait 可为 0（不等于「用缺省」）；上限与后端夹限一致
    dl = next(t for t in mcp._TOOLS if t["name"] == "browser_downloads")
    wprop = dl["inputSchema"]["properties"]["wait"]
    assert (wprop["minimum"], wprop["maximum"], wprop["default"]) == (0, 60, 0)
    assert "download" in dl["description"] and "不要凭页面文案" in dl["description"]
    assert not {"browser_click", "browser_type", "browser_press", "browser_navigate",
                "browser_eval", "browser_wait", "browser_reload", "browser_back",
                "browser_forward"} & mcp._RETRY_SAFE_TOOLS
    assert "devtools_eval" not in mcp._RETRY_SAFE_TOOLS      # 既有口径不动


# ---------- 8. devtools_cdp ----------

def test_eval_on_value_shapes(monkeypatch):
    class Cs:
        def __init__(self, res):
            self.res, self.sent = res, []

        def send(self, method, params=None, timeout=10):
            self.sent.append((method, params, timeout))
            return self.res
    assert cdp.eval_on(Cs({"result": {"value": 3}}), "1+2") == "3"
    assert cdp.eval_on(Cs({"result": {"value": "raw"}}), "s") == "raw"
    assert cdp.eval_on(Cs({"result": {"subtype": "unserializable",
                                      "description": "NaN"}}), "NaN") == "NaN"
    assert cdp.eval_on(Cs({"result": {"value": None}}), "v") == "null"
    cs = Cs({"result": {"value": "x" * 50}})
    assert cdp.eval_on(cs, "v", timeout=7, max_len=10).startswith("xxxxxxxxxx\n…（已截断，全长 50")
    assert cs.sent[0][0] == "Runtime.evaluate" and cs.sent[0][2] == 7
    with pytest.raises(cdp.CdpError, match="表达式异常: ReferenceError: nope"):
        cdp.eval_on(Cs({"result": {}, "exceptionDetails": {
            "exception": {"description": "ReferenceError: nope"}}}), "nope")


def _bare_session(ws):
    cs = cdp.CdpSession.__new__(cdp.CdpSession)       # 不走 __init__：不碰 websocket 库
    cs._ws_mod, cs._ws, cs._mid, cs._collector, cs._timeout = _WsMod, ws, 0, None, 3.0
    return cs


def test_wait_event_returns_matching_event():
    ws = FakeWs(['garbage', '{"id":1,"result":{}}', '{"method":"Page.frameNavigated"}',
                 '{"method":"Page.loadEventFired","params":{"timestamp":1}}'])
    got = []
    cs = _bare_session(ws)
    cs._collector = got.append
    ev = cs.wait_event("Page.loadEventFired", timeout=1)
    assert ev["method"] == "Page.loadEventFired"
    assert [m["method"] for m in got] == ["Page.frameNavigated"]   # 途中的事件喂 collector
    assert cs.wait_event(["X", "Page.loadEventFired"], timeout=0.05) is None   # 超时 → None


def test_wait_event_restores_socket_timeout(monkeypatch):
    # 对抗审计实锤（真实 websocket-client 下测得残留 0.47s / 0.30s）：等事件期间
    # 用 0.5s 短超时轮询，返回时不恢复——同一会话随后的命令只要回包稍慢就被
    # 截断成「WS 读取失败」。navigate 之后还要读网址和标题，正是这种命令
    clock = FakeTime()
    monkeypatch.setattr(cdp, "time", clock)
    ws = FakeWs([], clock=clock)                       # 一直超时 → 等到上限返回 None
    cs = _bare_session(ws)
    assert cs.wait_event("Page.loadEventFired", timeout=2) is None
    assert all(0 < t <= 0.5 for t in ws.timeouts[:-1])     # 等待期间是短超时轮询
    assert ws.timeouts[-1] == cs._timeout == 3.0           # 返回时恢复建连超时
    ws2 = FakeWs(['{"method":"Page.loadEventFired"}'])
    cs2 = _bare_session(ws2)
    assert cs2.wait_event("Page.loadEventFired", timeout=5)["method"] == "Page.loadEventFired"
    assert ws2.timeouts[-1] == 3.0                        # 命中返回的路径也恢复
    ws3 = FakeWs([], exc=ConnectionError("gone"))
    with pytest.raises(cdp.CdpError, match="WS 读取失败"):
        _bare_session(ws3).wait_event("X", timeout=1)
    assert ws3.timeouts[-1] == 3.0                        # 异常退出的路径也恢复


def test_send_waits_the_full_timeout_not_the_connect_timeout(monkeypatch):
    # 建连超时（_timeout=3s）只该管握手：留在 socket 上会让 send(timeout=15/20)
    # 名存实亡——截图、导航这类慢命令 3 秒就被判「WS 读取失败」
    clock = FakeTime()
    monkeypatch.setattr(cdp, "time", clock)
    ws = FakeWs([], clock=clock)                       # 页面一直不回包
    cs = _bare_session(ws)
    t0 = clock.time()
    with pytest.raises(cdp.CdpError) as ei:
        cs.send("Page.captureScreenshot", timeout=7)
    assert "超时 7s" in str(ei.value) and "WS 读取失败" not in str(ei.value)
    assert clock.time() - t0 >= 7 - 1e-6               # 等满了 7 秒，没被 3 秒截断
    assert max(ws.timeouts) > cs._timeout
    # 页面在第 5 秒才回包（超过建连超时 3s）：照样收到
    ws2 = FakeWs([(5.0, '{"id":1,"result":{"v":7}}')], clock=clock)
    cs2 = _bare_session(ws2)
    assert cs2.send("Page.navigate", timeout=10) == {"v": 7}
    # 真断连（没到上限就抛非超时异常）：报「WS 读取失败」而不是「超时」
    with pytest.raises(cdp.CdpError, match="WS 读取失败"):
        _bare_session(FakeWs([], exc=ConnectionError("reset"))).send("X", timeout=10)


def test_collect_stop_and_closed(monkeypatch):
    seen = []
    assert _bare_session(FakeWs()).collect(5, seen.append, stop=lambda: True) == "stopped"
    assert seen == []
    r = _bare_session(FakeWs(exc=ConnectionError("gone"))).collect(5, seen.append)
    assert r == "closed" and seen[-1]["method"] == "_cdp_disconnected"   # 断连可感知
    # 断连必须如实报「closed」：报成「done」会让监听线程在同一条死连接上空转
    assert r != "done"


def test_cdp_port_resolution(monkeypatch):
    # 抽成纯函数来测（对抗复审：别在测试里 reload 真模块——reload 后 CdpError 等异常类
    # 是新类，ai_browser / mcp_server 用 from-import 持有的还是旧类，之后真实会话
    # 抛的异常会穿过 except 落成「未知错误」）。FC_CDP_PORT 仅供隔离验证改指别的
    # 端口；配错了（非整数 / 超出端口范围）不能让后端导入期崩，也不能连到一个怪端口
    for raw, want in (("9333", 9333), ("18766", 18766), ("abc", 9222), ("0", 9222),
                      ("", 9222), (None, 9222), (" 18766 ", 18766), ("-5", 9222), ("99999", 9222)):
        assert cdp._resolve_debug_port(raw) == want, raw
    # 模块常量确实由它算：同一份环境变量，重算一遍应与常量一致（不 reload）
    assert cdp._DEBUG_PORT == cdp._resolve_debug_port(os.environ.get("FC_CDP_PORT"))
    monkeypatch.setenv("FC_CDP_PORT", "9333")
    assert cdp._resolve_debug_port(os.environ["FC_CDP_PORT"]) == 9333


# ---------- 9. 三端契约 ----------

def _function_body(src, header):
    """取出顶层函数体（从函数头到第一个顶格的右花括号）。"""
    a = src.find(header)
    assert a >= 0, header
    b = src.find("\n}\n", a)
    assert b > a, header
    return src[a:b + 2]


def test_shell_keeps_guest_alive_in_background():
    """后台可用（2026-11-25 用户令：仿照 zcode，AI 浏览器要能后台 / 最小化 / 失焦
    下继续操作）。三条壳侧配置：
      1. Chromium 的两个 backgrounding 开关
      2. CalculateNativeWinOcclusion 关掉——Windows 上「被别的窗口盖住」= 判隐藏
      3. **只给 AI 浏览器视图**设 webPreferences.backgroundThrottling = false
    受控实验的取舍（见 AGENTS.md）：全局 disable-background-timer-throttling
    **故意不开**——它会把主界面 2s/5s/10s/30s 的轮询在最小化时全速跑起来；
    而只关 guest 这一条就足以让定时器正常运行，还能保持 visibilityState=visible。
    """
    sh = _read("electron", "main.js")
    body = sh[sh.index("app.commandLine.appendSwitch('remote-debugging-port'"):
              sh.index("// Chromium 日志只留 FATAL")]
    for sw in ("'disable-backgrounding-occluded-windows'",
               "'disable-renderer-backgrounding'"):
        assert "appendSwitch(%s)" % sw in body, sw
    assert "appendSwitch('disable-features', 'CalculateNativeWinOcclusion')" in body
    # 全局定时器节流开关**不该**出现（会连带节流主界面，白烧 CPU）
    assert "'disable-background-timer-throttling'" not in body, \
        "全局节流开关会连带主界面轮询全速跑；只给 guest 关节流即可（受控实验）"
    attach = _function_body(sh, "win.webContents.on('will-attach-webview', ")
    assert "if (aibrPending) webPreferences.backgroundThrottling = false;" in attach, \
        "只给 AI 浏览器视图关节流——普通网页标签页全关等于全都白烧 CPU"


def test_shell_keeps_guest_frames_while_minimized():
    """最小化期间的截图（2026-11-25 审查 a699 时实测补的）。

    a699 的三条配置让 guest 最小化后**定时器**照常、输入送达，但帧呈现不出来：窗口
    最小化后显示合成器不绘制，Page.captureScreenshot 等的那次呈现永远不来（窗口一被
    还原，挂着的截图立刻返回）。受控实验（真实最小化 + WebView guest，Electron 45.4.1
    / Chromium 156；隔离环境）：
      · a699 的唤醒链三步（焦点模拟 / 生命周期激活 / setVisibleSize）**都不产生帧**——
        最小化 5 秒后分别只发其中任意几步再截图，5 种组合全部 6 秒无回应；
      · 兜底的 setDeviceMetricsOverride 能让「还没点过」的页面出图，但每张先白等 3 秒
        超时；**点过页面之后**三条路全挂（最小化 30 秒后「点击 → 截图」31 秒，2/2 失败）；
      · 壳侧 beginFrameSubscription 之后截图 50~141ms。但订阅有活 / 死之分，约 60 轮统计
        只认一条：**订阅必须在那次隐藏之前就已经在**——最小化之前就挂 4/4 活；窗口藏下去
        之后才挂（minimize 事件当下 / +500ms；只订 AI 视图、订全部网页视图、连宿主页一起
        订）合计约三成活。所以不能「跟着最小化状态挂 / 摘」，只能常驻。
      · **已知限制**：窗口不可见期间 guest 一旦导航，截图就挂到窗口可见一次为止（最小化状态下
        导航后「点击 → 截图」31 秒失败；还原后再最小化即恢复）。重挂订阅、壳侧 capturePage、
        改订宿主页都救不回来——别再重复试。
    代价实测：被控页 570x342、约 62 帧/秒动画时主进程 +2~4% 单核，静止页面为 0。
    """
    sh = _read("electron", "main.js")
    reg = _function_body(sh, "function aibrRegister(gwc) {")
    # 挂载即挂、常驻：回调是空函数；登记 → 挂订阅 → 销毁回调，顺序如此
    assert "gwc.beginFrameSubscription(false, () => {});" in reg
    assert (reg.index("aibrIds.add(gwc.id);")
            < reg.index("gwc.beginFrameSubscription(false, () => {});")
            < reg.index("gwc.once('destroyed'"))
    # 只给 AI 浏览器 guest：整个壳里这一句只许出现在 aibrRegister 里（普通网页标签页不动）
    assert sh.count("beginFrameSubscription(") == 1
    # 常驻：没有「摘」的逻辑；也不能再有跟着最小化状态挂的那一套（事后挂约三成活，实测）
    assert "endFrameSubscription(" not in sh
    for banned in ("aibrSyncFrames", "aibrWatchWin", "aibrFrameSub"):
        assert banned not in sh, banned
    # 挂失败要记日志（否则最小化期间截图挂起时无从排查）
    assert "挂帧订阅失败" in reg
    # 同一个 guest 只挂一次：did-attach-webview 对同一个 guest 会触发不止一次（视图刚建出来
    # 时一次、随后又一次，id 相同但给的 webContents 是不同的 JS 包装），按 id 记；guest 销毁时清掉
    assert "if (!aibrFramed.has(gwc.id)) {" in reg
    assert "aibrFramed.add(gwc.id);" in reg
    assert "aibrFramed.has(gwc))" not in reg and "aibrFramed.add(gwc);" not in reg, "按对象记拦不住：两次事件给的是不同的 JS 包装（实测）"
    assert "const aibrFramed = new Set();" in sh
    assert "aibrFramed.delete(gwc.id);" in reg
    # 这个 Electron 里已经没有的接口（实测 is not a function）——代码里不许调
    assert "incrementCapturerCount(" not in sh and "decrementCapturerCount(" not in sh


def _check_settings_download_clean_literals():
    """设置页下载目录配置与「可清理项」文案（拆成独立函数，原测试函数不超长）。"""
    # 下载目录的配置（用户令：默认跟随数据目录，可手动指定）：设置页有入口，
    # 保存后让壳立刻重取
    settings = _read("web", "js", "sys", "settings-data-ctl.js")
    assert "import { DL } from '../net/downloads.js';" in settings
    assert "fetch('/api/downloads/config'" in settings and "shell.dlRefresh()" in settings
    assert "if (DL) DL.refresh();" in settings      # 开着的面板头部目录跟着换
    assert "window.DL" not in "\n".join(
        l for l in settings.splitlines() if not l.lstrip().startswith("//"))
    skel = _read("web", "js", "sys", "settings-panes.jsx")
    assert 'id="ddDlNew"' in skel and 'id="ddDlApply"' in skel  # 设置页骨架（路径只由可编辑输入框显示，不再另设只读路径行）
    # 下载的删除入口（2026-11-24 用户令）：统一在 设置→数据目录→「可清理项」里，
    # 且只在那里。后端把下载列进可清理目标；前端确认条对它不显示「按策略清理」
    # （工具不替用户判断），按天数按钮的文案跟着目标走；不再有单独的「只显示」行
    settings = _read("web", "js", "sys", "settings-pure.js") + _read("web", "js", "sys", "settings-data-ctl.js")

    def _object(src, head):
        a = src.index(head)
        return src[a:src.index("};", a)]
    assert "row('AI 浏览器下载'" not in settings
    assert "Object.entries(j.targets || {}).map(([k, u]) =>" in settings
    assert "downloads: '手动删除（按天数 / 全部清空）'" in _object(settings, "const POLICY = {")
    assert "const NO_POLICY = { logs: true, downloads: true, dlcache: true, ask: true };" in settings
    assert "pending === 'logs' ? '删除旧日志' : '删除旧文件'" in settings
    # 下载与在线安装的安装包缓存都走回收站；警告与成功提示按实际位置如实切换
    # （本地硬盘能找回 / 网络位置、U 盘不能）
    pure = _read("web", "js", "sys", "settings-pure.js")
    assert "if (k === 'downloads' || k === 'dlcache')" in pure and "function dangerFor(k, target)" in pure  # noqa
    assert "删除的文件会移入回收站，可以找回" in settings
    assert "不进回收站，删除后无法恢复" in settings
    assert "项移入回收站（" in settings and "downloads: '全部清空" not in settings


def _check_subpane_contract_literals(sub):
    """subpane.js 的伪标签契约：伪 tab 名与判据函数是 ES module 导出（不挂 window，harness/main.js
    经 import 取用）；判据函数 _subIsPseudo 存在、内置三类在里面，其余各点都改调它。
    只看代码行：注释里提到已退役的名字不算回潮。"""
    code = "\n".join(ln for ln in sub.splitlines() if not ln.lstrip().startswith("//"))
    assert "const _SUB_AIBR = '__aibr__';" in sub
    # 内置的伪标签现在三类：AI 浏览器、文档、任务管理（动态页与目录两个伪 tab 随旧消息流退役）
    for dead_tab in ("_SUB_DIR", "_SUB_DYN"):
        assert dead_tab not in code, "已退役的伪标签常量回潮：" + dead_tab
    assert re.search(r"export \{ _sub, _SUB_AIBR, [^}]*\b_subIsPseudo\b[^}]*\};", code), \
        "subpane.js 的导出里必须有 _sub、_SUB_AIBR 与 _subIsPseudo"
    assert "window._SUB_AIBR" not in sub and "window._subIsPseudo" not in sub
    # 逐个点名的判据收敛成 _subIsPseudo 一处：再加一类伪标签（文档标签）不必再去六个地方各补一个
    # !==。所以这里钉的是**新契约**——判据函数存在、内置三类在里面、其余各点都改调它（分屏的
    # 上限计数 / 逐出 / 残留清理 / 恢复认领 / 贴底滚动都豁免伪标签）。
    assert "function _subIsPseudo(t)" in code
    pseudo_fn = code[code.index("function _subIsPseudo(t)"):]
    pseudo_fn = pseudo_fn[:pseudo_fn.index("\n  }")]
    for k in ("_SUB_AIBR", "_SUB_DOCOPEN", "_SUB_TEAM"):
        assert k in pseudo_fn, "伪标签判据必须包含 " + k
    assert "tb.pseudo" in pseudo_fn, "文档标签靠档案上的 pseudo 字段判伪"
    for guard in ("_sub.order.filter(x => !_subIsPseudo(x)).length > 6",
                  "_sub.order.find(x => !_subIsPseudo(x))",
                  "!_subIsPseudo(t) && _sub.tabs[t])",
                  "if (_subIsPseudo(t)) return false;",
                  "if (!_subIsPseudo(tid)) _subScroll(tid);",
                  # AI 浏览器伪 tab 的图标取 ICO16.globe（取法与意图不变）
                  "t === _SUB_AIBR ? (ICO16.globe || '◈')"):
        assert guard in code, guard
    # 旧的硬编码判据必须已经绝迹（回归护栏：谁加回去就红）
    for dead in ("x !== _SUB_DIR && x !== _SUB_DYN && x !== _SUB_AIBR",
                 "tid !== _SUB_DYN && tid !== _SUB_AIBR) _subScroll(tid);"):
        assert dead not in code, "旧的硬编码判据残留：" + dead


def _assert_mcp_routes_exist_on_the_backend(py, mcp_py):
    """MCP 调的 19 条 AI 浏览器路由（经 _aibr 的 + 直接 _post 的 script / screenshot），后端都得有。"""
    routes_py = set(re.findall(r'@ai_browser_bp.route\("/api/ai_browser/([a-z]+)"', py))
    routes_mcp = set(re.findall(r'_aibr\(url, "([a-z]+)"', mcp_py))
    routes_mcp |= set(re.findall(r'_post\(url, "/api/ai_browser/([a-z]+)"', mcp_py))
    assert routes_mcp <= routes_py, ("MCP 调了后端没有的路由", sorted(routes_mcp - routes_py))
    assert len(routes_mcp) == 19, ("MCP 调的 AI 浏览器路由条数变了", sorted(routes_mcp))


def _assert_every_pushed_op_has_text(py, fe):
    """SSE 的 op 取值：后端推的每一种 op，前端都有文案分支（不能推了没人画）。脚本工具开头那一帧在它自己的
    驱动里推、定位引擎的动作（page.evaluate、waitForFunction……）在 ai_browser_locators 里推，都不在
    ai_browser.py，一起扫进来。"""
    driver_py = _read("src", "harness", "ai_browser_script", "driver.py")
    loc_py = _read("src", "harness", "ai_browser_locators.py")
    assert '_ui("ai_browser_op"' in loc_py                          # 扫描面没白扩：引擎里确实有它自己推的帧
    ops_py = set(re.findall(r'_ui\("ai_browser_op", op="([a-z]+)"', py + "\n" + driver_py + "\n" + loc_py))
    ops_fe = set(re.findall(r"d\.op === '([a-z]+)'", fe))
    assert ops_py == ops_fe and len(ops_py) >= 10, (sorted(ops_py - ops_fe), sorted(ops_fe - ops_py))


def test_cross_component_contract_literals():
    """三端必须对齐的字面量：分区名 / IPC 通道 / SSE 帧 / 路由 / 伪 tab 名。
    没有编译器帮忙，只能靠测试钉住（对抗审计：此前「三处对齐」只是口头约定，
    后端的 PARTITION 常量在它自己的文件里零引用）。"""
    py = _read("src", "harness", "ai_browser.py")
    sh = _read("electron", "main.js")
    pre = _read("electron", "preload.js")
    fe = _read("web", "js", "harness", "ai-browser.js")
    # 全盘模块化阶段 3（M2）：sense.js 的 if 链改为指令总线（core/sense.js）+
    # 各域登记处理者；AI 浏览器的两个 action 登记在 ai-browser.js 自己的文件尾
    sense = _read("web", "js", "core", "sense.js")
    mcp_py = _read("src", "harness", "mcp_server.py")
    part = "persist:fc-ai-browser"
    # 分区名：前端建 webview 用；壳凭它认视图（will-attach）并登记时上报；
    # 后端 attach 时核对；壳认领 guest 时比对其 session
    assert 'PARTITION = "%s"' % part in py and "!= PARTITION" in py
    assert sh.count("const AIBR_PARTITION = '%s';" % part) == 1
    assert fe.count("const AIBR_PARTITION = '%s';" % part) == 1
    assert fe.count("setAttribute('partition', AIBR_PARTITION)") == 1
    assert re.search(r"aibrPost\('/api/ai_browser/attach',\s*\{[^}]*partition: AIBR_PARTITION", sh), \
        "壳登记时必须带上分区名"
    assert "eSession.fromPartition(AIBR_PARTITION)" in sh
    # IPC 通道：preload 侧 invoke / on 的名字 == 壳侧 handle / send 的名字
    assert "invoke('fc:aibr-attach'" in pre and "ipcMain.handle('fc:aibr-attach'" in sh
    assert "on('fc:aibr-open-url'" in pre and "send('fc:aibr-open-url'" in sh
    assert "send('fc:webtab-open'" in sh                 # 既有通道仍在（别的 webview 用）
    # 壳：挂载即登记——认领判据不依赖两个事件的先后（首选分区判据，aibrPending 兜底）
    assert "params.partition === AIBR_PARTITION" in sh
    did_attach = _function_body(sh, "win.webContents.on('did-attach-webview', ")
    assert "byPartition === true" in did_attach and "byPartition === null && aibrPending" in did_attach
    assert "aibrRegister(gwc)" in did_attach
    # AI 浏览器视图不挂密码填充 preload：这个删除必须在「分区名命中」的分支里
    assert re.search(r"if \(aibrPending\) \{\s*delete webPreferences\.preload;", sh), \
        "delete preload 必须在 aibrPending 为真的分支内（否则会摘掉用户网页 tab 的 preload）"
    assert re.search(r"\} else \{\s*webPreferences\.preload = GUEST_PRELOAD;", sh)
    # attach 只认登记过的视图；登记失败不报成功
    assert "!aibrIds.has(n)" in sh
    assert "if (!r || r.ok !== true)" in sh and "r.ok === false) return" not in sh
    # SSE：后端推的 action，sense.js 都接；接到的都转给 AI_BR。现在钉的是登记
    # 形态——AI_BR 自己登记这两个 action（不再挂 window）；总线只对 ui_action
    # 信封按 action 查表（2026-12-03 对抗审计 C：第一版是「带 action 就查表、
    # 不看 kind」，比原 if 链宽，已改回；无 kind 的帧进感知流、不派发）
    for act in ("ai_browser_open", "ai_browser_op"):
        assert '_ui("%s"' % act in py or act in py
        assert "onUiAction('%s'" % act in fe
    assert "if (item.kind === 'ui_action') {" in sense
    assert "const h = item.action && _actions.get(item.action);" in sense and "if (h) h(item);" in sense
    assert "if (!item.kind) {" in sense, "无 kind 的帧必须先落感知流，不许再按 action 派发"
    assert "onUiAction('ai_browser_open', (it) => { if (AI_BR) AI_BR.open(it && it.sid); });" in fe
    assert "onUiAction('ai_browser_op', (it) => { if (AI_BR) AI_BR.op(it); });" in fe
    # 不再挂 window（注释里提到历史写法的不算）
    fe_code = "\n".join(l for l in fe.splitlines() if not l.lstrip().startswith("//"))
    assert "window.AI_BR" not in fe_code
    _assert_every_pushed_op_has_text(py, fe)
    # 导航类指示帧的三个固定词：后端原样推，前端原样认
    for w in ("重新加载", "后退", "前进"):
        assert '_ui("ai_browser_op", op="navigate", text="%s")' % w in py, w
        assert w in fe, w
    # 壳 POST 的 AI 浏览器路由，后端都得有
    for route in ("/api/ai_browser/attach", "/api/ai_browser/detach"):
        assert route in sh and '@ai_browser_bp.route("%s"' % route in py, route
    _assert_mcp_routes_exist_on_the_backend(py, mcp_py)
    # ---- 下载中心（2026-11-24 用户令）：独立成 src/net/downloads.py，AI 浏览器与普通
    # 网页标签页的下载共用。下面这些字面量把各端钉在一起 ----
    dls = _read("src", "net", "downloads.py")
    assert set(re.findall(r'@downloads_bp.route\("/api/downloads/([a-z]+)"', dls)) == {
        "report", "list", "config", "forget", "open"}
    # 蓝图经 net 域的插件声明挂载（2026-12-02 后端全部模块化：server.py 不再手写任何
    # register_blueprint，全部走 registry）。挂载事实由 test_plugin_contract 钉，这里
    # 钉的是声明本身：main 角色、指向下载中心的蓝图
    net_plugin = _read("src", "net", "plugin.py")
    assert '"src.net.downloads:downloads_bp"' in net_plugin
    from src.net.plugin import PLUGINS as _net_plugins
    assert any("src.net.downloads:downloads_bp" in p.blueprints and p.process == "main"
               for p in _net_plugins)
    assert "register_blueprint(downloads_bp)" not in _read("src", "server.py")
    # AI 浏览器模块不再有下载路由，只订阅下载中心（状态条显示）；状态条只认 AI 浏览器
    # 来源的下载——普通网页的下载若推 ai_browser_op，会把分屏给展开
    assert "/api/ai_browser/download" not in py and "_downloads.subscribe(_dl_status)" in py
    status = py[py.index("def _dl_status(rec, event):"):]
    assert 'rec.get("source") != "ai_browser" or event == "updated"' in status
    assert "else if (d.op === 'download') msg = text;" in fe
    # 壳：两个分区的 session 都挂 will-download——AI 浏览器与网页标签页（分区名与
    # web-panel.js 建标签页用的一致）。只挂前者 = 普通网页下载照旧弹保存框、没提示
    setup = _function_body(sh, "function dlSetup() {")
    assert "Object.keys(DL_SOURCES)" in setup
    assert "eSession.fromPartition(part).on('will-download'" in setup
    assert "DL_SOURCES[AIBR_PARTITION] = 'ai_browser';" in sh
    assert "DL_SOURCES['persist:webtabs'] = 'webtab';" in sh
    assert _read("web", "js", "net", "web-panel-ctl.js").count("setAttribute('partition', 'persist:webtabs')") == 1
    take = _function_body(sh, "function dlTakeOver(item, source) {")
    assert re.search(r"if \(!dlDir\) return;", take), "下载中心没给出可用目录必须不接管"
    assert "item.setSavePath(target)" in take                  # 设了保存路径 = 不弹保存框
    assert "const target = aibrDlPath(dlDir, name);" in take    # 只存进下载中心给的目录
    assert "aibrPost('/api/downloads/report'," in take and "id, source, filename:" in take
    assert "dlItems.set(id, item);" in take and "dlItems.delete(id);" in take
    # 进度帧不许按事件带的 state 字符串过滤：实测是 'progressing' 而非文档的 'in_progress'
    #（按后者写会把进度全吃掉，2026-11-24 实跑踩到）；「还没结束」以 dlItems 为准
    assert "state !== 'in_progress'" not in take and "if (!dlItems.has(id)) return;" in take
    # 目录只认下载中心 GET /api/downloads/config，且只有后端明确说「可用」才接管；
    # 登记响应不再带目录；后端地址一有就取一次；用户改了配置，界面让壳立刻重取
    fetch_body = _function_body(sh, "function dlFetchDir() {")
    assert "fetch(endpointUrl + '/api/downloads/config')" in fetch_body
    assert "j.usable === true" in fetch_body
    assert "download_dir" not in _function_body(sh, "async function aibrAttach(wcId) {")
    assert re.search(r"endpointUrl = url;\n\s*//[^\n]*\n\s*dlFetchDir\(\);", sh), "后端地址有了要先取下载目录"
    refresh_h = re.search(r"ipcMain\.on\('fc:dl-refresh', \(e\) => \{(.*?)\n\}\);", sh, re.S).group(1)
    assert "e.sender === win.webContents) dlFetchDir();" in refresh_h     # 只认主界面
    # 取消：只认主界面发来的，只对进行中的下载
    cancel_h = re.search(r"ipcMain\.handle\('fc:dl-cancel', \(e, id\) => \{(.*?)\n\}\);", sh, re.S).group(1)
    assert "e.sender !== win.webContents" in cancel_h and "dlItems.get(String(id))" in cancel_h
    assert "it.cancel()" in cancel_h
    assert "invoke('fc:dl-cancel'" in pre and "send('fc:dl-refresh'" in pre   # preload 与壳同名
    # 同名不覆盖：目录里已有的、另一个进行中的下载占着的路径都要跳过
    dl_path = _function_body(sh, "function aibrDlPath(dir, name) {")
    assert "fs.existsSync(p)" in dl_path and "aibrDlReserved.has(p)" in dl_path
    assert "base + ' (' + n + ')' + ext" in dl_path
    # 后端：「完成」要自己核实文件在下载目录里才给路径
    assert 'size, why = _verified(d.get("path"))' in dls
    # 两头的等待夹限数字必须一致；这条下限是 0（与 navigate/wait 的 1 不同）
    assert "min(_AIBR_WAIT_MAX, max(0.0, wait_s))" in mcp_py
    assert "min(WAIT_MAX, max(0.0, wait_s))" in dls
    assert "_AIBR_WAIT_MAX = 60.0" in mcp_py and "WAIT_MAX = 60.0" in dls
    # MCP 的下载记录打的是下载中心
    assert '_post(url, "/api/downloads/list", {"wait": wait_s}' in mcp_py
    # SSE：下载中心每个阶段都推 kind="download"；转给下载面板且不进感知流。
    # 全盘模块化阶段 3（M2）：sense.js 的 if 链改指令总线（core/sense.js）——下载
    # 中心自己登记 kind="download"，总线查表分派；「有 kind 但无人处理」不进感知流
    assert '_broadcast_to_ai(dict(rec, kind="download", event=event))' in dls
    dljs = _read("web", "js", "net", "downloads.js")
    assert "onStreamKind('download', (it) => { if (DL) DL.onEvent(it); });" in dljs
    assert "onStreamKind" in sense and "const k = _kinds.get(item.kind);" in sense
    assert "if (k) k(item);" in sense
    # 「有 kind 但无人处理」不进感知流：只有无 kind 的帧才落感知流
    assert "if (!item.kind) {" in sense and "if (item.kind) return;" not in sense
    # 下载面板（web/js/net/downloads.js）：入口在**网页标签页工具栏** + 浮层。
    # 它只「看」和打开 / 取消 / 移除记录——删文件只能在设置的「可清理项」里
    html = _read("web", "index.html")
    # 2026-11-25 用户令：入口移进网页工具栏（密码钥匙右边），顶栏钮已删
    # 全盘模块化阶段 3：DL 是模块导出（经 import 取用，不再挂 window）
    assert "DL = { onEvent, refresh, toggleFrom };" in dljs and "export { DL };" in dljs
    assert "document.getElementById('btnDownloads')" not in dljs, "顶栏入口已退役"
    assert html.count('id="btnDownloads"') == 0, "顶栏下载钮必须已删除"
    webtab = _read("web", "js", "net", "web-panel.jsx")
    assert 'data-web="dl"' in webtab, "下载入口必须在网页标签页工具栏"
    # 位置校验：dl 紧跟在 pw（密码钥匙）之后、read（阅读）之前
    assert re.search(r'data-web="pw".*?data-web="dl".*?data-web="read"',
                     webtab, re.S), "下载钮必须在密码钥匙右边、阅读左边"
    # 单入口形态：index.html 只有 main.js 一个 module 标签（注释里提到的不算），
    # 下载中心经它进模块图
    tags = re.findall(r'<script\b[^>]*type="module"[^>]*>', html)
    assert tags == ['<script type="module" src="web/js/main.js?v=__HG_VER__">'], tags
    assert "import './net/downloads.js';" in _read("web", "js", "main.js")
    for call in ("post('/api/downloads/list'", "post('/api/downloads/open'",
                 "post('/api/downloads/forget'", "shell.dlCancel(id)"):
        assert call in dljs, call
    assert "/api/data_dir/clean" not in dljs and "mode: 'all'" not in dljs, "面板不许删文件"
    # 2026-11-25 用户实锤「下载时没有弹出下载进度」：started 就自动弹面板
    assert "item.event === 'started'" in dljs, "下载开始必须自动弹面板"
    assert "item.event === 'done'" in dljs and "!_autoOpened" in dljs
    # 2026-11-25 审查 a698 时实测到的缺陷（端到端 15b + 探针对照），已修：
    # ① 自动弹出时下载钮不可见（用户停在别的标签页，而 AI 在会话里触发了下载）——
    #    钮的位置读出来是 0，照着摆会把面板盖在工具左上角（a698 版落在 left 8px /
    #    top 6px）。必须先判可见：可见才贴着钮摆，不可见就清掉行内定位、退回
    #    样式表里的右上默认位置
    assert "if (_isVisible(anchorBtn)) {" in dljs, "面板定位前必须先判下载钮是否可见"
    assert ("panel.style.left = panel.style.top = panel.style.right "
            "= panel.style.maxHeight = '';") in dljs, "钮不可见时必须清掉行内定位"
    # ② 基准钮随它所在的标签页一起被关掉之后要重新挑（isConnected），不能一直
    #    指着已经脱离文档的钮
    assert "if (!anchorBtn || !anchorBtn.isConnected) {" in dljs
    # ③ 「自动弹出过」的标记只在面板真的弹出来时才置位；show() 要把结果报出来
    #   （a698 版没有钮也照样把标记置上，之后不会自动收起）
    assert "if (!anchorBtn) return false;" in dljs and "_autoOpened = show();" in dljs
    # ④ 横幅文案：入口已经不在右上角（在网页标签页工具栏）
    assert "右上角「下载」" not in dljs and "网页标签页工具栏的「下载」" in dljs
    css = _read("web", "style", "base.css")
    assert '[data-web="dl"] { position: relative; }' in css
    assert ".dl-panel {" in css and ".dl-badge {" in css
    assert "#btnDownloads {" not in css, "顶栏钮的样式必须一起删"
    _check_settings_download_clean_literals()
    hygiene = _read("src", "res", "data_hygiene.py")
    assert '_CLEANABLE = ("uploads", "logs", "idx", "ask", "nav", "downloads", "dlcache")' in hygiene
    assert "if dl_default:" in hygiene and '"trash": _dl_recyclable(dl_dir),' in hygiene
    # 用户手动指定的目录：不进可清理项，清理入口也不认（那里面可能有用户自己的文件）
    clean_fn = hygiene[hygiene.index("def manual_clean("):hygiene.index("def cleanup_throttled(")]
    assert "if not st.download_dir_is_default():\n            return 0, 0" in clean_fn
    assert '"download_dir": {"path": dl_dir, "custom": not dl_default,' in hygiene
    assert "手动指定（不清理，要删请自己去文件夹）" in _read("web", "js", "sys", "settings-data-ctl.js")
    # 回收站实现沿用文件树的；积木 2.0 起经能力表取（editor 域登记 file_tree），
    # editor 域不在时查到 None → 不删、更不退回永久删除（_dl_recycle 的 except 接住）
    assert '_recycle_to_trash = _cap.lookup("editor", "file_tree")._recycle_to_trash' in hygiene
    assert "DOWNLOAD_AGE_OPTIONS = LOG_AGE_OPTIONS" in hygiene
    # 批 3：数据目录收纳的档位表下沉 res/data_routes.py（原 server.py）
    assert '"downloads": DOWNLOAD_AGE_OPTIONS}.get(target)' in _read("src", "res", "data_routes.py")
    # 前端伪 tab 名 == 分屏模块的常量
    assert "const AIBR_TID = '__aibr__';" in fe and "type: '__aibr__'" in fe
    sub = _read("web", "js", "harness", "subpane.js")
    _check_subpane_contract_literals(sub)
    # AI 浏览器的总开关已退役（2026-12-03 用户令：常驻功能，不需要额外配置和控制）
    # ——后端的读写与操作前拦截、设置页那一块一起删。三处都不许回潮。按裸子串查
    # （j.xxx / xxx: v 两种 JS 形态才都拦得住），所以源码注释里也别写这个键名
    for name, text in (("server.py", _read("src", "server.py")), ("ai_browser.py", py),
                       ("settings.js", _read("web", "js", "sys", "settings.js"))):
        assert "ai_browser_enabled" not in text, "AI 浏览器总开关回潮：" + name
    assert "tkAiBrowser" not in _read("web", "js", "sys", "settings.js")
    assert not hasattr(ab, "_enabled")
    # MCP 的等待上限夹限 == 后端的夹限（两头各自夹，数字必须一致）
    assert "min(_AIBR_WAIT_MAX, max(1.0, v))" in mcp_py and "min(60.0, max(1.0, wait_s))" in py


def test_the_stage_lives_inside_the_main_area_so_popups_can_cover_it():
    """AI 浏览器的舞台必须挂在主区域 .main 里（2026-12-07 用户实锤「点开的看图，被
    AI 浏览器挡住了」：看图层的遮罩把会话区压暗了，图片却被网页视图盖着看不见）。

    .main 是 position: relative + z-index: 1，自成层叠上下文——会话页里的弹层（看图层
    .hg-lightbox 200、模态遮罩 .hg-modal-ov 40、各面板 30 起）都挂在它里面，z-index
    只在它里面才算数。舞台原先挂 body，层级 8 压着整个 .main，那些弹层写多高都翻不过
    来。挂进 .main 之后：舞台 8 仍高于面板内容（harness 内不超过 6），低于一切弹层。

    两条前提一起钉：舞台确实挂 .main（经 _stageHost）；.main 确实自成层叠上下文。
    后者不成立了（有人改了 .main 的定位或层级）这条会红——那时要重新想弹层盖不盖
    得住网页视图，不是把这行删掉。"""
    fe = _read("web", "js", "harness", "ai-browser.js")
    base = _read("web", "style", "base.css")
    m = re.search(r"\n\s*\.main\s*\{([^}]*)\}", base)
    assert m, "base.css 里找不到 .main 的规则"
    assert re.search(r"position:\s*relative", m.group(1)) and re.search(r"z-index:\s*1\b", m.group(1)), \
        ".main 不再自成层叠上下文了：重新核对会话页弹层与 AI 浏览器舞台的层级"
    host = _function_body(fe, "function _stageHost() {")
    assert "document.querySelector('.main') || document.body" in host
    ensure = _function_body(fe, "function _ensureStage() {")
    assert "_stageHost().appendChild(stage)" in ensure, "舞台没有挂进主区域"
    assert "document.body.appendChild(stage)" not in fe, "舞台不许挂回 body"


def test_coming_back_to_a_session_restores_the_browser_pane():
    """切回会话时侧边恢复（2026-12-07 用户令「开着的侧边切回不消失」）：AI 浏览器
    的面板由它自己向分屏登记重建入口，登记的函数返回面板在不在。"""
    fe = _read("web", "js", "harness", "ai-browser.js")
    assert re.search(r"_subPseudoOnRebuild\(\s*AIBR_TID\s*,\s*restore\s*\)", fe), \
        "AI 浏览器没有向分屏登记切回会话时的重建入口"
    restore = _function_body(fe, "function restore() {")
    assert "_ensurePane()" in restore
    assert re.search(r"return false;", restore) and re.search(r"return true;", restore), \
        "restore 必须把面板在不在报给分屏（非壳形态 / 分屏 DOM 不在时建不出来）"
    assert "_subShow(" not in restore and "_subActivate(" not in restore, \
        "restore 只重建标签：展开不展开、激活谁由分屏的恢复入口统一决定"
    assert "AI_BR = { open, op, restore, state," in fe, "restore 要挂在模块导出上（隔离验证时可直接调）"


def test_frontend_module_guards_from_audit():
    fe = _read("web", "js", "harness", "ai-browser.js")
    css = _read("web", "style", "harness.css")
    # AI 自动展开不是用户动作：_subShow 不带用户动作标记（a638）。切回会话要不要恢复
    # 侧边另有一套记录（subpane._subReset 按切走那一刻窗格开没开记），不看这个标记
    assert re.search(r"_subShow\(\s*AIBR_TID\s*,\s*false\s*\)", fe), "AI 自动展开必须传 userIntent=false"
    assert re.search(r"_subShow\(\s*AIBR_TID\s*,\s*true", fe) is None, "AI 自动展开不许冒充用户动作"
    # 指示帧到达时舞台不在：先展开（展开请求可能丢在 SSE 断线期间）
    op_body = _function_body(fe, "function op(d) {")
    assert re.search(r"if \(!_S\.stage\) open\(d\.sid\);", op_body)
    # 取网页视图标识只能等 dom-ready（更早会抛错）：attach 只由 dom-ready / open 触发
    assert re.search(r"wv\.addEventListener\('dom-ready', \(\) => \{", fe)
    assert "addEventListener('did-attach'" not in fe       # 不在更早的事件里取标识
    assert fe.count("getWebContentsId()") == 1
    url_line = [ln for ln in fe.split("\n") if ".getURL()" in ln]
    assert len(url_line) == 1 and "try {" in url_line[0]        # getURL 在 try 里调
    # 拖分隔条期间舞台不吃鼠标；转后台态让网页失焦
    assert "closest('[data-hg-subres]')" in fe and "classList.add('hg-aibr-drag')" in fe
    assert ".hg-aibr-stage.hg-aibr-drag { pointer-events: none; }" in css
    sync_body = _function_body(fe, "function _sync() {")
    assert "_S.wv.blur()" in sync_body
    # 后台态是近乎透明而不是隐藏（display:none 时截图挂死）
    assert ".hg-aibr-stage.hg-aibr-bg { left: 0; top: 0; width: 1280px; height: 800px;" in css
    assert "opacity: .001; pointer-events: none; }" in css
    # 对抗复审 N1：舞台回收后重建时，尺寸观察器要重新挂上——做成幂等的「保证在盯
    # 占位框」，建舞台 / 面板已存在 / 面板新建三条路径都调
    assert "function _observeSlot() {" in fe and "_S.ro.observe(_S.slot);" in fe
    assert len(re.findall(r"^\s*_observeSlot\(\)", fe, re.M)) == 3
    teardown = _function_body(fe, "function _teardownStage(")
    assert "_S.ro.disconnect()" in teardown and "_S.ro = null;" in teardown
    # 对抗复审 N2：回收计时只在三处重置（转前台 / 转后台 / AI 的每一步操作）。
    # _sync 的触发源包括全应用任意一次界面过渡——在 _sync 末尾无条件续命，等于
    # 应用在用就永远不回收
    assert len(re.findall(r"_touchReap\(\);", fe)) == 4    # 别的会话只建后台态舞台时也要起回收（并行会话弹窗那条）
    assert sync_body.count("_touchReap();") == 2
    assert not sync_body.rstrip().endswith("_touchReap();\n}"), "_sync 末尾不许无条件续命"
    assert "_touchReap();" in op_body
    # 面板被整个移除时 ResizeObserver 不报告：另盯分屏 body 的子节点增删
    assert "new MutationObserver(_queueSync)" in fe and "observe(body, { childList: true })" in fe
    # 对抗复审 N3：网页渲染进程崩溃——自动重载一次；页面加载成功后标志复位；
    # 再打开时若仍处于崩溃态，先拆掉重建（节点还在但已是死的，不会自己换）
    assert re.search(r"addEventListener\('render-process-gone'", fe) and "wv.reload()" in fe
    dom_ready = fe[fe.index("wv.addEventListener('dom-ready'"):][:200]
    assert "_S.crashed = false;" in dom_ready, "dom-ready 必须复位崩溃标志"
    open_body = _function_body(fe, "function open(sid) {")
    assert "if (_S.stage && _S.crashed) _teardownStage();" in open_body


# ---------- 12. 下载（2026-11-24 用户令：不弹保存框，自动存到 数据目录\download）----------

def _real(p):
    return os.path.normcase(os.path.realpath(p))


def _dl_wipe():
    """清空下载目录里的文件。动手前先自证它在沙箱里——FC_STATE_DIR 没设（不是
    pytest 身份）时这里直接失败，绝不拿真实的数据目录练手。"""
    d = ab._st.download_dir(create=True)
    assert _real(d).startswith(_real(os.environ["FC_STATE_DIR"]) + os.sep), \
        "下载目录不在沙箱里，拒绝清理"
    for fn in os.listdir(d):
        p = os.path.join(d, fn)
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)               # 用例自己造的子文件夹
        else:
            os.remove(p)
    return d


def _dl_write(name, data=b"0123456789"):
    """模拟「壳把文件写进了下载目录」。"""
    p = os.path.join(ab._st.download_dir(create=True), name)
    with open(p, "wb") as f:
        f.write(data)
    return p


def _dl_report(env, did, **kw):
    # 默认按「AI 浏览器里的下载」上报（状态条的断言依赖来源）；普通网页标签页的用例自己传
    kw.setdefault("source", "ai_browser")
    kw.setdefault("filename", did + ".bin")
    return env.post("/api/downloads/report", dict(kw, id=did))


def _dl_rows(env, **kw):
    return env.post("/api/downloads/list", kw)["downloads"]


def _dl_row(env, did, **kw):
    return {r["id"]: r for r in _dl_rows(env, **kw)}[did]


def test_download_dir_follows_data_dir(env, monkeypatch):
    # 隔离自证（AGENTS.md 铁律）：目录由**被测进程自己**报出来看——必须在
    # FC_STATE_DIR 里。下载目录默认跟数据目录走（用户令），而数据目录在隔离态落沙箱
    # ——放数据目录下天然隔离（放工具目录下则不然：APP_DIR 不认隔离开关）
    iso = os.environ.get("FC_STATE_DIR")
    assert iso, "pytest 身份下测试自隔离必须生效，否则这个用例会碰真实数据目录"
    orig = ab._st.DATA_DIR
    probe = os.path.join(iso, "dlprobe")
    monkeypatch.setattr(ab._st, "DATA_DIR", probe)              # 仍在沙箱里
    want = os.path.join(probe, "download")
    assert ab._st.download_dir() == want and ab._st.download_dir_is_default()
    assert not os.path.isdir(probe), "不带 create：只算路径，不建目录"
    assert ab._st.download_dir(create=True) == want and os.path.isdir(want)
    # 目录建不了 → None：调用方据此不接管下载，而不是落到别处
    blocker = os.path.join(iso, "dlblocker")
    with open(blocker, "w") as f:          # 同名位置是个文件，makedirs 必失败
        f.write("x")
    monkeypatch.setattr(ab._st, "DATA_DIR", blocker)
    assert ab._st.download_dir(create=True) is None
    assert ab._st.download_dir() == os.path.join(blocker, "download")   # 只算路径时不报错
    monkeypatch.setattr(ab._st, "DATA_DIR", "")
    assert ab._st.download_dir(create=True) is None and ab._st.download_dir() is None
    # 回到沙箱里的真实数据目录。逐项改回而不用 monkeypatch.undo()：测试函数与夹具
    # 拿的是同一个 monkeypatch，undo 会把夹具装的全部桩一起撤掉——登记请求就会
    # 去连真实的 CDP 调试口
    monkeypatch.setattr(ab._st, "DATA_DIR", orig)
    d = ab._st.download_dir()
    assert _real(d).startswith(_real(iso) + os.sep), "下载目录不在沙箱里"
    # 不要求「下载目录不在仓库里」（2026-11-26 用户定调）：源码运行时数据目录本来就是
    # 工具目录\data，下载目录落在工程里是正常形态；测试沙箱自 2026-11-26 起也默认落
    # 工程内的 .temp\。要守的只是上面那句「在沙箱里」——落到沙箱外才是碰了真实数据
    assert _real(os.path.dirname(d)) == _real(ab._st.DATA_DIR) and os.path.basename(d) == "download"


def test_attach_does_not_hand_out_download_dir(env):
    # 下载目录不再随登记结果交给壳（2026-11-24 用户令：普通网页标签页的下载也走同一
    # 套，与登记无关）——壳统一向下载中心 GET /api/downloads/config 取
    assert env.attach() == {"ok": True}


def test_dir_config_reports_default_and_unusable_dir(env, monkeypatch, tmp_path):
    # 壳据这个接口决定接不接管下载：usable=false（目录建不出来）就不接管、退回弹保存框
    r = env.get("/api/downloads/config")
    assert r == {"ok": True, "dir": ab._st.download_dir(), "custom": False,
                 "default_dir": ab._st.download_dir(), "usable": True, "reason": None}
    bad = str(tmp_path / "nope")            # 同名位置是个文件：目录建不出来
    with open(bad, "w") as f:
        f.write("x")
    assert env.post("/api/downloads/config", {"dir": bad})["ok"] is False   # 配置阶段就拒绝
    # 目录「后来」失效（配置时是好的，之后那个位置被换成了文件）：如实报不可用
    env.config["download_dir"] = os.path.join(bad, "sub")
    r = env.get("/api/downloads/config")
    assert (r["ok"], r["usable"], r["custom"]) == (True, False, True)
    assert "保存框" in r["reason"]
    env.config.pop("download_dir")


def test_download_lifecycle_is_recorded_and_shown_on_the_status_bar(env):
    env.attach()
    _dl_wipe()
    assert _dl_report(env, "dl_a", event="started", filename="资源包.fcpk",
                      total=1827874558, url="https://x.example/y")["ok"]
    rec = _dl_rows(env)
    assert len(rec) == 1
    assert (rec[0]["id"], rec[0]["filename"], rec[0]["state"]) == ("dl_a", "资源包.fcpk", "in_progress")
    assert (rec[0]["total"], rec[0]["received"], rec[0]["path"], rec[0]["error"]) == (1827874558, 0, None, None)
    assert "url" not in rec[0]                                   # 来源地址不外露
    frames = env.ops()
    assert [(f["op"], f["text"]) for f in frames] == [("download", "开始下载：资源包.fcpk")]
    # 进度：只更新记录，不推状态条（否则大文件把状态条刷成流水）
    env.sent.clear()
    _dl_report(env, "dl_a", event="updated", received=900, total=1800)
    assert env.ops() == [] and _dl_row(env, "dl_a")["received"] == 900
    assert _dl_row(env, "dl_a")["total"] == 1800
    # 完成：文件确实在下载目录里 → 记完成，大小以磁盘为准
    p = _dl_write("资源包.fcpk")
    _dl_report(env, "dl_a", event="done", state="completed", received=999, path=p)
    rec = _dl_row(env, "dl_a")
    assert (rec["state"], rec["path"], rec["received"]) == ("completed", p, 10)
    assert env.ops()[-1]["text"] == "下载完成：资源包.fcpk（10 B）→ 已存到下载目录"
    # 取消 / 失败
    env.sent.clear()
    _dl_report(env, "dl_b", event="started", filename="b.zip")
    _dl_report(env, "dl_b", event="done", state="cancelled")
    assert env.ops()[-1]["text"] == "下载已取消：b.zip"
    _dl_report(env, "dl_c", event="started", filename="c.bin")
    _dl_report(env, "dl_c", event="done", state="interrupted", received=5)
    rec = _dl_row(env, "dl_c")
    assert (rec["state"], rec["error"], rec["path"]) == ("interrupted", "下载被中断", None)
    assert env.ops()[-1]["text"] == "下载失败：c.bin（下载被中断）"
    assert _dl_row(env, "dl_b")["path"] is None
    # 重复的 started（同一 id）：更新而不是再登记一条
    _dl_report(env, "dl_a", event="started", total=7)
    assert len(_dl_rows(env)) == 3 and _dl_row(env, "dl_a")["total"] == 7


def test_download_completed_is_verified_on_disk(env, tmp_path):
    # 对抗点：「完成」不能只信上报——AI 会照着路径去读文件。路径必须是下载目录里
    # 真实存在的文件，否则按失败处理，且不给路径
    env.attach()
    _dl_wipe()
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"abc")
    bad = [(str(outside), "文件不在下载目录里"),
           (os.path.join(ab._st.download_dir(), "nope.bin"), "文件不在磁盘上"),
           (ab._st.download_dir(), "文件不在下载目录里"),          # 目录本身
           ("", "文件不在下载目录里"), (None, "文件不在下载目录里"),
           (str(tmp_path), "文件不在下载目录里")]
    for i, (path, why) in enumerate(bad):
        did = "dl_v%d" % i
        _dl_report(env, did, event="started")
        _dl_report(env, did, event="done", state="completed", received=3, path=path)
        rec = _dl_row(env, did)
        assert (rec["state"], rec["error"], rec["path"]) == ("interrupted", why, None), (path, rec)
        assert env.ops()[-1]["text"].startswith("下载失败：")
    # 真在目录里：大小写 / 斜杠写法不同也算数（Windows 路径不区分这些）
    p = _dl_write("ok.bin", b"abcd")
    for i, variant in enumerate((p.upper(), p.replace("\\", "/"))):
        did = "dl_ok%d" % i
        _dl_report(env, did, event="started")
        _dl_report(env, did, event="done", state="completed", received=1, path=variant)
        rec = _dl_row(env, did)
        assert (rec["state"], rec["received"]) == ("completed", 4), (variant, rec)
        assert _real(rec["path"]) == _real(p)                   # 给 AI 的是壳报的原样路径
    # 声称的路径里夹带 ..：按规范化后的真实位置判——在目录里才算
    sneaky = os.path.join(ab._st.download_dir(), "..", "download", "ok.bin")
    _dl_report(env, "dl_dotdot", event="started")
    _dl_report(env, "dl_dotdot", event="done", state="completed", path=sneaky)
    assert _dl_row(env, "dl_dotdot")["state"] == "completed"


def test_download_report_validation(env):
    env.attach()
    assert env.post("/api/downloads/report", {"event": "started"})["ok"] is False   # 缺 id
    assert _dl_report(env, "!!!", event="started")["ok"] is False                      # 清洗后为空
    assert "event" in _dl_report(env, "dl_x", event="boom")["err"]
    assert env.post("/api/downloads/report", [1, 2])["ok"] is False                 # 不是对象
    # 后端重启过、壳还在报旧下载：没有起点记录——如实回 unknown，不凭空登记
    unknown = {"ok": True, "unknown": True}
    assert _dl_report(env, "dl_ghost", event="updated", received=1) == unknown
    assert _dl_report(env, "dl_ghost", event="done", state="completed") == unknown
    assert _dl_rows(env) == [] and env.ops() == []
    # 结束状态不认识：按失败处理并说明
    _dl_report(env, "dl_s", event="started", filename="s.bin")
    _dl_report(env, "dl_s", event="done", state="finished")
    rec = _dl_row(env, "dl_s")
    assert rec["state"] == "interrupted" and "未知的结束状态：finished" in rec["error"]
    # 字节数 / 文件名 / id 里的垃圾入参
    _dl_report(env, "dl../..\\z", event="started", filename="a\u0000b\n.bin" + "长" * 400,
               total="abc", received=-5)
    rec = _dl_row(env, "dlz")
    assert rec["total"] == 0 and rec["received"] == 0
    assert len(rec["filename"]) == 255
    for ch in ("\u0000", "\n", "\r"):
        assert ch not in rec["filename"]
    _dl_report(env, "dlz", event="updated", received=float("nan"), total=float("inf"))
    _dl_report(env, "dlz", event="done", state="cancelled", received="12")
    rec = _dl_row(env, "dlz")
    assert rec["received"] == 12 and rec["total"] == 0
    assert _dl_report(env, "dl_empty", event="started", filename="  \x07 ")["ok"]
    assert _dl_row(env, "dl_empty")["filename"] == "download"


def test_download_records_are_capped(env):
    env.attach()
    done = {"state": "completed", "received": 1, "total": 1, "path": "p", "error": None,
            "ts": 0, "source": "webtab"}
    with dl._lock:
        dl._records.clear()
        for i in range(60):
            dl._records["dl_%03d" % i] = dict(done, id="dl_%03d" % i, filename="f%d" % i)
    _dl_report(env, "dl_new", event="started", filename="new.bin")
    ids = [r["id"] for r in _dl_rows(env)]
    assert len(ids) == dl._RECORD_MAX == 50
    # 61 → 50 要淘汰 11 条：dl_000 … dl_010
    assert ids[-1] == "dl_new" and "dl_010" not in ids and "dl_011" in ids   # 淘汰最早已结束的
    with dl._lock:
        dl._records.clear()
        for i in range(50):
            dl._records["p_%03d" % i] = dict(done, id="p_%03d" % i, filename="p%d" % i,
                                               state="in_progress", path=None)
    _dl_report(env, "p_new", event="started")
    ids = [r["id"] for r in _dl_rows(env)]
    assert len(ids) == 50 and ids[-1] == "p_new"
    assert "p_000" not in ids and "p_001" in ids           # 全在进行中：只能挤掉最旧的


def test_download_done_invalidates_usage_cache(env, monkeypatch):
    from src.res import data_hygiene as dh
    calls = []
    monkeypatch.setattr(dh, "invalidate_usage_cache", lambda: calls.append(1))
    env.attach()
    _dl_report(env, "dl_c", event="started", filename="c.bin")
    _dl_report(env, "dl_c", event="updated", received=1)
    assert calls == []                               # 开始 / 进度不重扫：设置页下次打开自然重扫
    _dl_report(env, "dl_c", event="done", state="cancelled")
    assert calls == [1]                              # 结束后：设置页的存储占用要跟上


def test_fmt_bytes():
    f = dl._fmt_bytes
    got = [f(v) for v in (0, 1, 1023, 1024, 1536, 1048576, 1827874558, None, "abc", -5,
                          float("nan"), float("inf"))]
    assert got == ["0 B", "1 B", "1023 B", "1.00 KB", "1.50 KB", "1.00 MB", "1.70 GB",
                   "0 B", "0 B", "0 B", "0 B", "0 B"]


def test_downloads_query_text_is_latest_first(env):
    env.attach()
    _dl_wipe()
    ddir = ab._st.download_dir()
    r = env.post("/api/downloads/list", {})
    assert (r["ok"], r["dir"], r["downloads"]) == (True, ddir, [])
    assert r["text"] == "还没有下载记录。下载不弹保存窗口，文件自动存到：" + ddir
    p1 = _dl_write("one.bin")
    _dl_report(env, "dl_1", event="started", filename="one.bin")
    _dl_report(env, "dl_1", event="done", state="completed", path=p1)
    _dl_report(env, "dl_2", event="started", filename="two.bin", total=2000)
    _dl_report(env, "dl_2", event="updated", received=1000, total=2000)
    _dl_report(env, "dl_3", event="started", filename="three.bin")
    _dl_report(env, "dl_3", event="done", state="cancelled")
    _dl_report(env, "dl_4", event="started", filename="four.bin", total=4000)
    _dl_report(env, "dl_4", event="done", state="interrupted")
    assert env.post("/api/downloads/list", {})["text"].split("\n") == [
        "下载目录：" + ddir,
        "[失败] four.bin（下载被中断）",
        "[已取消] three.bin",
        "[进行中] two.bin  已收 1000 B（50%）",
        "[完成] one.bin  10 B  → " + p1,
    ]


def test_downloads_wait_blocks_until_finished_or_times_out(env, monkeypatch):
    env.attach()
    assert env.post("/api/downloads/list", {"wait": 30})["ok"]   # 没有进行中的：不等
    assert env.clock.slept == 0
    _dl_wipe()
    _dl_report(env, "dl_w", event="started", filename="w.bin")
    for wait in ({}, {"wait": "abc"}, {"wait": float("nan")}, {"wait": -3}):
        env.post("/api/downloads/list", wait)                    # 缺省 / 垃圾值 = 0：不等
    assert env.clock.slept == 0
    # 等到了：轮询期间下载结束（sleep 的副作用模拟壳报完成）
    plain_sleep = env.clock.sleep

    def _sleep_then_finish(s):
        plain_sleep(s)
        _dl_report(env, "dl_w", event="done", state="completed", path=_dl_write("w.bin"))
    monkeypatch.setattr(env.clock, "sleep", _sleep_then_finish)
    r = env.post("/api/downloads/list", {"wait": 10})
    assert 0 < env.clock.slept <= 10 and r["downloads"][-1]["state"] == "completed"
    # 等不到：夹到上限 60 秒后如实返回「还在进行中」
    monkeypatch.setattr(env.clock, "sleep", plain_sleep)
    _dl_report(env, "dl_w2", event="started", filename="w2.bin")
    env.clock.slept = 0
    r = env.post("/api/downloads/list", {"wait": 999})
    assert abs(env.clock.slept - 60.0) < 1e-6
    assert r["downloads"][-1]["state"] == "in_progress"
    env.clock.slept = 0
    env.post("/api/downloads/list", {"wait": 0.5})
    assert abs(env.clock.slept - 0.6) < 1e-6      # 0.2 秒一步：第三步越过 0.5


def _fake_trash(monkeypatch, where):
    """回收站替身：真调系统回收站会往用户的回收站里塞测试文件。替身把文件挪进一个
    临时目录并记下调用——要验证的是「走的是回收站这条路、失败就不删」。
    返回 (记录到的调用, 切换失败的开关)。"""
    from src.res import data_hygiene as dh
    where.mkdir(parents=True, exist_ok=True)
    calls, switch = [], [False]

    def recycle(p):
        calls.append(os.path.basename(p))
        if switch[0]:
            return False                          # 模拟回收站不可用 / 操作失败
        shutil.move(p, str(where / os.path.basename(p)))
        return True
    monkeypatch.setattr(dh, "_dl_recycle", recycle)
    return calls, switch


def test_downloads_are_deleted_only_from_the_settings_cleanup(env, tmp_path, monkeypatch):
    # 2026-11-24 用户令：下载的删除入口统一在 设置→数据目录→「可清理项」，且**只在
    # 这里**删。与串口日志同款：按策略不删、后台不删、AI 不删；只认用户的手动点击。
    # 删法是移入回收站（下载的是用户的文件，删错能找回）
    from src.res import data_hygiene as dh
    trash = tmp_path / "trash"
    calls, fail = _fake_trash(monkeypatch, trash)
    ddir = _dl_wipe()
    old = _dl_write("old.bin", b"o" * 1000)
    new = _dl_write("new.bin", b"n" * 300)
    going = os.path.join(ddir, "going.bin.crdownload")       # 进行中的下载
    with open(going, "wb") as f:
        f.write(b"g" * 5000)
    sub = os.path.join(ddir, "我的资料")                       # 用户自己建的子文件夹
    os.mkdir(sub)
    keep = os.path.join(sub, "keep.txt")
    with open(keep, "wb") as f:
        f.write(b"k" * 200)
    forty_days_ago = time.time() - 40 * 86400
    os.utime(old, (forty_days_ago, forty_days_ago))

    # 占用：口径 = 能删的（与清理共用 _download_files）——不含进行中的下载与子文件夹
    data = dh.usage_stats(force=True)
    t = data["targets"]["downloads"]
    assert "downloads" not in data                              # 旧的「只显示」独立行已撤
    assert (t["path"], t["bytes"], t["name"]) == (ddir, 1300, "下载文件")
    assert t["age_options"] == [7, 30, 90] and t["by_age"] == {"7": 1000, "30": 1000, "90": 0}
    assert t["trash"] is True and dh._dl_recyclable(ddir)      # 测试目录在本地硬盘上：删除可进回收站
    assert list(data["targets"])[0] == "downloads"              # 排在可清理项第一位
    assert "downloads" in dh._CLEANABLE

    # 按策略：不删任何东西（工具不替用户判断）
    assert dh.manual_clean("downloads", "policy") == (0, 0)
    assert os.path.isfile(old) and os.path.isfile(new) and calls == []
    # 按天数：只删超过 N 天的；天数只认白名单，否则抛错——不「假成功 0 项」
    assert dh.manual_clean("downloads", "older", days=30) == (1, 1000)
    assert calls == ["old.bin"]                                 # 走的是回收站这条路
    assert not os.path.exists(old) and (trash / "old.bin").read_bytes() == b"o" * 1000
    assert os.path.isfile(new)
    for bad in (0, 1, 31, "30", None):
        with pytest.raises(ValueError):
            dh.manual_clean("downloads", "older", days=bad)
    assert os.path.isfile(new) and len(calls) == 1              # 被拒的请求没删东西
    # 回收站不可用 / 操作失败：不删，也不计入成绩——绝不退回永久删除
    fail[0] = True
    assert dh.manual_clean("downloads", "all") == (0, 0)
    assert os.path.isfile(new) and os.path.isfile(keep) and os.path.isfile(going)
    fail[0] = False
    # 全部清空：只删下载目录第一层的普通文件；进行中的下载、子文件夹、目录本身都留着
    assert dh.manual_clean("downloads", "all") == (1, 300)
    assert sorted(os.listdir(ddir)) == ["going.bin.crdownload", "我的资料"]
    assert os.path.getsize(going) == 5000 and os.path.isfile(keep)
    assert sorted(p.name for p in trash.iterdir()) == ["new.bin", "old.bin"]
    # 目标名字写错一律拒绝：不删东西，也不报成功
    assert dh.manual_clean("download", "all") == (0, 0)
    assert dh.manual_clean("download_dir", "all") == (0, 0)
    assert os.path.isfile(keep) and os.path.isfile(going)
    # 清理之后占用缓存已失效：下一次统计是重扫的
    assert dh._usage_cache["ts"] == 0.0 and dh._dir_total_cache["ts"] == 0.0


def test_online_install_cache_is_cleaned_only_by_manual_empty(env, tmp_path, monkeypatch):
    """在线安装留下的安装包缓存（.fc_download/，装完约 440MB）：2026-12-01 评审补的
    清理入口，只在 设置→数据目录→「可清理项」。与下载文件同款——按策略、按天数都
    不删（重装、强制重装时免下载），只认「全部清空」；安装进行中拒绝（换源重试、
    下一项可能正要用它）；删法是移入回收站，回收站不可用就不删。只碰两个缓存目录
    各自第一层的普通文件。"""
    from src.res import data_hygiene as dh
    from src.res import res_api as ra
    from src.res import res_install as ri
    trash = tmp_path / "trash"
    calls, fail = _fake_trash(monkeypatch, trash)
    # 两个候选目录都指到测试目录里；从没建过的那个（回退目录）不该报错
    main_dir = os.path.join(str(tmp_path), "下载缓存")
    alt_dir = os.path.join(str(tmp_path), "从没用过的回退目录")
    monkeypatch.setattr(ri, "download_cache_dirs", lambda: (main_dir, alt_dir))
    os.makedirs(main_dir)

    def put(name, size):
        p = os.path.join(main_dir, name)
        with open(p, "wb") as f:
            f.write(b"x" * size)
        return p
    msi, msi2 = put("LibreOffice_x.msi", 350), put("node-x64.msi", 90)
    sub = os.path.join(main_dir, "子文件夹")               # 不在缓存口径里的东西不动
    os.mkdir(sub)
    keep = os.path.join(sub, "keep.txt")
    with open(keep, "wb") as f:
        f.write(b"k")

    # 占用：列在可清理项里，口径 = 能删的（第一层普通文件之和）
    t = dh.usage_stats(force=True)["targets"]["dlcache"]
    assert (t["path"], t["bytes"], t["name"]) == (main_dir, 440, "在线安装缓存")
    assert "dlcache" in dh._CLEANABLE
    # 按策略、按天数：都不删
    assert dh.manual_clean("dlcache", "policy") == (0, 0)
    assert dh.manual_clean("dlcache", "older", days=30) == (0, 0)
    assert calls == [] and os.path.isfile(msi) and os.path.isfile(msi2)
    # 安装进行中：拒绝，不删
    monkeypatch.setitem(ra._state, "running", True)
    with pytest.raises(ValueError, match="正在安装"):
        dh.manual_clean("dlcache", "all")
    monkeypatch.setitem(ra._state, "running", False)
    assert calls == [] and os.path.isfile(msi)
    # 回收站不可用：不删、不计成绩，绝不退回永久删除
    fail[0] = True
    assert dh.manual_clean("dlcache", "all") == (0, 0)
    assert os.path.isfile(msi) and os.path.isfile(msi2)
    fail[0] = False
    # 全部清空：两个安装包进回收站，子文件夹与目录本身留着
    assert dh.manual_clean("dlcache", "all") == (2, 440)
    assert os.listdir(main_dir) == ["子文件夹"] and os.path.isfile(keep)
    assert sorted(p.name for p in trash.iterdir()) == ["LibreOffice_x.msi", "node-x64.msi"]
    assert not os.path.exists(alt_dir)                     # 只读它，不建
    # 回退目录（%TEMP%）里也有包：两个路径都给出来（换行分开），字节数是两边之和
    with open(os.path.join(main_dir, "pandoc.zip"), "wb") as f:
        f.write(b"p" * 30)                               # 主目录里放回一个
    os.makedirs(alt_dir)
    with open(os.path.join(alt_dir, "git-x64.exe"), "wb") as f:
        f.write(b"y" * 70)
    t = dh.usage_stats(force=True)["targets"]["dlcache"]
    assert t["path"].split("\n") == [main_dir, alt_dir] and t["bytes"] == 100
    assert t["trash"] is True                              # 两个都在本地硬盘上
    # 有一个不在本地硬盘上（比如回退目录在网络位置）：不能对用户说「能找回」
    real = dh._dlcache_files
    monkeypatch.setattr(dh, "_dlcache_files",
                        lambda: real() + [(0, 5, "\\\\server\\share\\x\\y.msi")])
    t = dh.usage_stats(force=True)["targets"]["dlcache"]
    assert t["trash"] is False and t["path"].split("\n")[-1] == "\\\\server\\share\\x"
    assert t["bytes"] == 105
    monkeypatch.setattr(dh, "_dlcache_files", real)
    assert dh.manual_clean("dlcache", "all") == (2, 100)  # 两个目录里的都清得掉


def test_dl_recyclable_tells_the_truth_about_the_location(monkeypatch):
    # 只有本地固定硬盘才有回收站；网络位置 / U 盘上删了就是删了——界面据此如实警告
    import ctypes
    if not hasattr(ctypes, "windll"):
        pytest.skip("非 Windows：盘类型判断只在 Windows 上有意义")
    k32 = ctypes.windll.kernel32
    from src.res import data_hygiene as dh
    rec = dh._dl_recyclable
    assert rec(None) is False and rec("") is False
    assert rec(r"\\nas\share\download") is False               # UNC 路径
    monkeypatch.setattr(k32, "GetDriveTypeW", lambda root: 3)
    assert rec(r"D:\x\download") is True                       # DRIVE_FIXED
    for kind in (0, 1, 2, 4, 5, 6):                            # 未知 / 无根目录 / 可移动 / 网络 / 光盘 / RAM 盘
        monkeypatch.setattr(k32, "GetDriveTypeW", lambda root, k=kind: k)
        assert rec(r"D:\x\download") is False, kind

    def boom(root):
        raise OSError("判不出来")
    monkeypatch.setattr(k32, "GetDriveTypeW", boom)
    assert rec(r"D:\x\download") is False                      # 判不出来按「不能」说，不夸大


def test_dl_recycle_never_falls_back_to_permanent_delete(monkeypatch):
    # 真实的回收站调用沿用文件树删除的实现；这里只钉「失败就不删、不退回 os.remove」。
    # 替身换的是能力表里的那一项（data_hygiene 取回收站实现走能力表，查表拿到的
    # 是登记时的模块对象——塞 sys.modules 不生效）
    import types
    from src.core import capability as _cap
    from src.res import data_hygiene as dh
    assert _cap.lookup("editor", "file_tree") is not None, "真实能力没登记（见 conftest）"
    for answer, want in (((False, "系统回收站操作失败"), False), ((True, ""), True),
                         (OSError("boom"), False)):
        def _trash(p, a=answer):
            if isinstance(a, Exception):
                raise a
            return a
        monkeypatch.setitem(_cap._IMPL, "editor/file_tree",
                            types.SimpleNamespace(_recycle_to_trash=_trash))
        assert dh._dl_recycle(r"D:\ nowhere\a.bin") is want


def test_clean_route_accepts_downloads_only_with_whitelisted_days(env, tmp_path, monkeypatch):
    # 接口层同样只认 downloads + 7/30/90；别的目标仍不支持按天数
    import src.server as S
    _fake_trash(monkeypatch, tmp_path / "trash")              # 不往用户的回收站里放测试文件
    _dl_wipe()                                               # 别的用例留下的文件不算在这条里
    a = _dl_write("a.bin", b"a" * 10)
    c = S.app.test_client()

    def post(body):
        rv = c.post("/api/data_dir/clean", json=body)
        return rv.status_code, rv.get_json()

    assert post({"target": "downloads", "mode": "older", "days": 0})[0] == 400     # 0 天=绕过确认的全清
    assert post({"target": "downloads", "mode": "older", "days": "abc"})[0] == 400
    assert post({"target": "downloads", "mode": "older"})[0] == 400
    assert post({"target": "idx", "mode": "older", "days": 7})[0] == 400
    assert post({"target": "download", "mode": "all"})[0] == 400                    # 名字写错
    assert post({"target": "downloads", "mode": "wipe"})[0] == 400
    assert os.path.isfile(a)                                                         # 被拒的请求都没删东西
    assert post({"target": "downloads", "mode": "policy"}) == (200, {"ok": True, "removed": 0, "freed": 0})
    assert os.path.isfile(a)
    code, body = post({"target": "downloads", "mode": "older", "days": 7})
    assert code == 200 and body["ok"] is True and body["removed"] == 0               # 刚下载的，不够 7 天
    assert os.path.isfile(a)
    assert post({"target": "downloads", "mode": "all"}) == (200, {"ok": True, "removed": 1, "freed": 10})
    assert not os.path.exists(a)


_DL_DELETERS = {"os.remove", "os.unlink", "_try_rm", "shutil.rmtree",
                "remove", "unlink", "rmtree", "os.rmdir",
                # 安装器自己的删除函数（清半截的 .part、校验不符的坏包）——也是删除
                "_rm",
                # 「移入回收站」也是删除——守卫必须认得它
                "_dl_recycle", "_recycle_to_trash", "SHFileOperationW"}


def _calls_in(node):
    """函数体内所有被调用的函数名（点路径名 + 裸名）。"""
    names = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f, parts = n.func, []
            while isinstance(f, ast.Attribute):
                parts.append(f.attr)
                f = f.value
            if isinstance(f, ast.Name):
                parts.append(f.id)
            if parts:
                names.add(".".join(reversed(parts)))
                names.add(parts[0])
    return names


def _branch_calls(fn_node, target_name):
    """manual_clean 里 `if/elif target == "<target_name>":` 那个分支**自己**（含它里面的
    嵌套）调用的函数名。

    只看 body、不看 orelse：Python 的 elif 在语法树里是嵌套的——这个节点的 orelse
    里装着它后面的所有分支，整节点扫会把别的分支的调用也算进来（给安装包缓存加
    守卫时实测：dlcache 的「分支」里冒出了后面分支的删除调用，原先下载那条守卫
    也是这样多扫的，只是碰巧没踩到）。"""
    for n in ast.walk(fn_node):
        if not isinstance(n, ast.If) or not isinstance(n.test, ast.Compare):
            continue
        left, ops, right = n.test.left, n.test.ops, n.test.comparators
        if (isinstance(left, ast.Name) and left.id == "target" and len(ops) == 1
                and isinstance(ops[0], ast.Eq) and len(right) == 1
                and isinstance(right[0], ast.Constant) and right[0].value == target_name):
            out = set()
            for stmt in n.body:
                out |= _calls_in(stmt)
            return out
    return None


def test_src_walk_scan_is_not_empty():
    """空转自检（2026-12-02 全盘模块化前置）：下面两条删除类守卫都靠
    `os.walk(ROOT/src)`，目录搬走后扫不到文件 → 零 offenders → 恒绿。"""
    n = 0
    for r, _ds, fs in os.walk(os.path.join(ROOT, "src")):
        n += sum(1 for f in fs if f.endswith(".py"))
    assert n >= 20, "src/ 下只扫到 %d 个 .py —— 路径可能搬走了，删除类守卫会空转" % n


def test_no_code_deletes_downloads_outside_manual_clean():
    """静态守卫（2026-11-24 用户令：下载**只在**设置→数据目录→可清理项里删）：
    除 data_hygiene.manual_clean 外，src 下任何函数都不得「涉及下载目录且调用删除」。
    「涉及」取宽——调了 download_dir / _download_files，或函数里的字符串提到
    download：宁可多拦，新增一条删除路径时必须先过这一关。
    （照搬串口日志「后台永不删除」的守卫写法。）"""
    offenders = []
    for r, _ds, fs in os.walk(os.path.join(ROOT, "src")):
        for f in fs:
            if not f.endswith(".py"):
                continue
            p = os.path.join(r, f)
            with open(p, encoding="utf-8-sig", errors="replace") as fh:
                try:
                    tree = ast.parse(fh.read(), p)
                except SyntaxError:
                    continue
            mod = os.path.splitext(os.path.basename(p))[0]
            for n in ast.walk(tree):
                if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                strings = [s.value for s in ast.walk(n)
                           if isinstance(s, ast.Constant) and isinstance(s.value, str)]
                touches = bool(_calls_in(n) & {"download_dir", "_download_files"}) \
                    or any("download" in s for s in strings)
                if not touches or not (_calls_in(n) & _DL_DELETERS):
                    continue
                if (mod, n.name) == ("data_hygiene", "manual_clean"):
                    continue
                # 在线升级器的下载线程（2026-12-01）删的是自己刚下的半截安装包和校验
                # 不过的包——升级器自己的暂存目录，不是用户下载的文件。它只因函数里
                # 出现 "update-downloaded" 这个状态名才被「字符串提到 download」拦下
                if (mod, n.name) == ("updater", "_download"):
                    continue
                offenders.append("%s:%d %s()" % (os.path.relpath(p, ROOT), n.lineno, n.name))
    assert not offenders, "这些函数会删下载的文件，却不在唯一的手动清理入口里：\n" + "\n".join(offenders)
    # 守卫自检：白名单里那个函数确实是「涉及下载且会删」的——否则上面的扫描是空转
    hygiene = ast.parse(_read("src", "res", "data_hygiene.py"))
    mc = next(n for n in hygiene.body if isinstance(n, ast.FunctionDef) and n.name == "manual_clean")
    assert _calls_in(mc) & {"_download_files", "_try_rm"} == {"_download_files", "_try_rm"}
    # 下载那个分支只能走回收站（_dl_recycle），不许用直接删除（_try_rm）：下载的是
    # 用户的文件，删错要能找回；回收站失败就不删，不退回永久删除
    dl_branch = _branch_calls(mc, "downloads")
    assert dl_branch is not None and "_dl_recycle" in dl_branch and not (dl_branch & {"_try_rm", "os.remove"}), \
        sorted(dl_branch or [])
    assert _branch_calls(mc, "logs") & {"_try_rm"}            # 自检：取分支的函数确实取到了东西


def test_no_code_deletes_install_cache_outside_manual_clean():
    """同款静态守卫，对象换成在线安装的安装包缓存（.fc_download/、
    %TEMP%\\fc_online_install，2026-12-01 评审补的清理入口）：工具不自动删——重装、
    强制重装时免下载；只认用户在可清理项里的「全部清空」。「涉及」取宽：调了
    _dlcache_files / download_cache_dirs，或函数里的字符串提到这两个目录名。
    （install_online 调 download_cache_dirs 选目录，但删除都在它调用的安装器里，
    自己不删——所以它不被误报。）"""
    offenders = []
    for r, _ds, fs in os.walk(os.path.join(ROOT, "src")):
        for f in fs:
            if not f.endswith(".py"):
                continue
            p = os.path.join(r, f)
            with open(p, encoding="utf-8-sig", errors="replace") as fh:
                try:
                    tree = ast.parse(fh.read(), p)
                except SyntaxError:
                    continue
            mod = os.path.splitext(os.path.basename(p))[0]
            for n in ast.walk(tree):
                if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                strings = [s.value for s in ast.walk(n)
                           if isinstance(s, ast.Constant) and isinstance(s.value, str)]
                touches = bool(_calls_in(n) & {"_dlcache_files", "download_cache_dirs"}) \
                    or any(".fc_download" in s or "fc_online_install" in s for s in strings)
                if not touches or not (_calls_in(n) & _DL_DELETERS):
                    continue
                if (mod, n.name) == ("data_hygiene", "manual_clean"):
                    continue
                offenders.append("%s:%d %s()" % (os.path.relpath(p, ROOT), n.lineno, n.name))
    assert not offenders, "这些函数会删安装包缓存，却不在唯一的手动清理入口里：\n" + "\n".join(offenders)
    # 那个分支只能走回收站，不许用直接删除；它确实是「涉及缓存且会删」的——否则扫描是空转
    mc = next(n for n in ast.parse(_read("src", "res", "data_hygiene.py")).body
              if isinstance(n, ast.FunctionDef) and n.name == "manual_clean")
    cache_branch = _branch_calls(mc, "dlcache")
    assert "_dlcache_files" in cache_branch and "_dl_recycle" in cache_branch
    assert not (cache_branch & {"_try_rm", "os.remove", "os.unlink", "rmtree"}), sorted(cache_branch)


def test_settings_install_banner_comes_before_the_panel_check():
    """设置页手动安装的收尾（2026-12-01 评审；同日对抗审更正）：页面已经不在（切到
    别的分区；或分区重建过、新实例还没接管）时，原先第一行就 return——装完、取消、
    失败都没有任何提示。现在先弹横幅再 return。

    对抗审的更正：中间曾加过「分区重建过就 return」，理由是防横幅弹两次——但轮询器
    一被接管旧回调就不再触发，能走到这里的都是没人接管的，那行恰好堵住了唯一需要
    横幅的窗口。收尾那一段的行为由 tests/js/guard-settings.test.mjs 测、「被接管后旧回调
    不再触发」由 tests/js/res-follow.test.mjs 测，这里只钉顺序和那行不许回来。"""
    s = _read("web", "js", "sys", "settings-res-ctl.js")
    body = s[s.index("// 先弹横幅，再管界面"):][:3000]
    a = body.index("if (!alive()) {")              # 先判「页面还在不在」
    c = body.index("showBanner(")                  # 弹横幅
    d = body.index("loadStatus(false);")           # 最后才更新界面
    assert a < c < d
    assert "if (myGen !== _rsGen) return;" not in s, "「代变了就直接 return」不许回来（见 docstring）"
    for want in ("'资源安装完成'", "'已取消安装'", "'安装失败：'", "r.lost"):
        assert want in body[:d], want
    # 连接断了不说成安装失败：resources.js 给 onDone 带 lost 标记，设置页据此改口——
    # 页面不在、页面在这两条路各一处（行为在 tests/js/guard-settings.test.mjs）
    r = _read("web", "js", "res", "resources-ctl.js")
    assert "_safe(onDone, { ok: false, err: '轮询失败：' + e, lost: true });" in r
    assert body[:d].count("showBanner(lostMsg") == 2 and "errEl.textContent = lost ? lostMsg" in body


def test_mcp_downloads_wait_is_clamped_and_zero_is_sent(monkeypatch):
    posted = []
    monkeypatch.setattr(mcp, "_post", lambda url, path, body, timeout=30: posted.append(
        (body, timeout)) or {"ok": True, "text": "T"})
    u = "http://backend"
    for arg, want, http in ((None, 0.0, 100), (0, 0.0, 100), ("12", 12.0, 100), (5, 5.0, 100),
                            (60, 60.0, 135), (999, 60.0, 135), (30000, 60.0, 135),
                            ("abc", 0.0, 100), (float("nan"), 0.0, 100), (-3, 0.0, 100)):
        mcp.tool_browser_downloads(u, {} if arg is None else {"wait": arg})
        assert posted[-1] == ({"wait": want}, http), (arg, posted[-1])


def test_shell_download_helpers_run_in_node():
    """壳的两个纯函数用 Node 真执行（字面量只能证明「写成了这样」）：文件名清洗与
    同名不覆盖。函数体从磁盘上的 electron/main.js 原样取出，不手抄。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("没有 node：壳的下载辅助函数的执行验证跳过（字面量断言已覆盖）")
    sh = _read("electron", "main.js")
    cases = ["资源包.fcpk", "..\\..\\evil.exe", 'a/b:c*d?e"f<g>h|i', "...", "  ", "", None,
             "file.  ", ".gitignore", "CON.txt", "nul", "com1.bin", "console.txt",
             "x" * 300 + ".bin", "a\u0000b\u001f.bin"]
    js = "\n".join([
        "const path = require('path');",
        "var existing = " + json.dumps([r"D:\dl\a.bin", r"D:\dl\a (1).bin"]) + ";",
        "var reserved = " + json.dumps([r"D:\dl\a (2).bin"]) + ";",
        "const fs = { existsSync: function (p) { return existing.indexOf(p) >= 0; } };",
        "const aibrDlReserved = new Set(reserved);",
        "const AIBR_WIN_RESERVED = "
        + re.search(r"const AIBR_WIN_RESERVED = (.*?);\n", sh).group(1) + ";",
        _function_body(sh, "function aibrSafeName(name) {"),
        _function_body(sh, "function aibrDlPath(dir, name) {"),
        "var names = " + json.dumps(cases) + ".map(function (c) { return aibrSafeName(c); });",
        "var dir = " + json.dumps(r"D:\dl") + ";",
        "var paths = ['a.bin', 'README', 'b.bin'].map(function (n) {",
        "  return path.basename(aibrDlPath(dir, n)); });",
        "process.stdout.write(JSON.stringify({ names: names, paths: paths }));",
    ])
    r = subprocess.run([node, "-e", js], capture_output=True, text=True, encoding="utf-8",
                       input="", timeout=20)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    # 清洗：去路径分隔符与非法字符、去尾随的点/空格、空名兜底、避开保留设备名；
    # 以点开头的正常文件名（.gitignore）保留——只挡 "." / ".."
    assert out["names"] == ["资源包.fcpk", ".._.._evil.exe", "a_b_c_d_e_f_g_h_i", "download",
                            "download", "download", "download", "file", ".gitignore", "_CON.txt",
                            "_nul", "_com1.bin", "console.txt", "x" * 180, "a_b_.bin"], out["names"]
    for name in out["names"]:
        assert name not in (".", "..") and "/" not in name and "\\" not in name
    # 同名不覆盖：已有的 a.bin、a (1).bin 与另一个进行中下载占着的 a (2).bin 都跳过
    assert out["paths"] == ["a (3).bin", "README", "b.bin"], out["paths"]


# ---------- 13. 下载中心：目录配置 / 打开 / 来源（2026-11-24 用户令）----------

def test_custom_download_dir_redirects_downloads_and_is_never_cleaned(env, monkeypatch, tmp_path):
    # 用户令：下载目录默认跟随数据目录，可手动另行指定。手动指定的目录工具只往里
    # 存、不提供清理——那里面可能有用户自己的文件
    from src.res import data_hygiene as dh
    _dl_wipe()
    custom = os.path.join(os.environ["FC_STATE_DIR"], "my-downloads")     # 仍在沙箱里
    r = env.post("/api/downloads/config", {"dir": custom})
    assert (r["ok"], r["custom"], r["usable"]) == (True, True, True) and _real(r["dir"]) == _real(custom)
    assert os.path.isdir(custom) and env.config["download_dir"] == custom
    assert _real(env.get("/api/downloads/config")["dir"]) == _real(custom)    # 壳看到的就是它
    # 新下载落到这里
    _dl_report(env, "dl_c1", event="started")
    p = os.path.join(custom, "c1.bin")
    with open(p, "wb") as f:
        f.write(b"c" * 77)
    _dl_report(env, "dl_c1", event="done", state="completed", path=p)
    assert _dl_row(env, "dl_c1")["state"] == "completed"
    assert _real(_dl_row(env, "dl_c1")["path"]) == _real(p)
    assert _real(env.post("/api/downloads/list", {})["dir"]) == _real(custom)
    # 落在旧默认目录里的文件不再算「下载」：声称完成也不给路径
    old_default = ab._st.download_default_dir()
    os.makedirs(old_default, exist_ok=True)
    old_file = os.path.join(old_default, "old.bin")
    with open(old_file, "wb") as f:
        f.write(b"o")
    _dl_report(env, "dl_o", event="started")
    _dl_report(env, "dl_o", event="done", state="completed", path=old_file)
    assert _dl_row(env, "dl_o")["state"] == "interrupted"
    # 可清理项里没有它；清理入口的三个挡位也都不认
    calls, _fail = _fake_trash(monkeypatch, tmp_path / "trash")
    data = dh.usage_stats(force=True)
    assert "downloads" not in data["targets"]
    assert data["download_dir"]["custom"] is True and _real(data["download_dir"]["path"]) == _real(custom)
    assert data["download_dir"]["bytes"] == 77
    for mode, days in (("all", None), ("policy", None), ("older", 7)):
        assert dh.manual_clean("downloads", mode, days=days) == (0, 0)
    assert calls == [] and os.path.isfile(p) and os.path.isfile(old_file)
    # 恢复默认：空串 = 跟随数据目录；清理入口随之回来
    r = env.post("/api/downloads/config", {"dir": ""})
    assert (r["ok"], r["custom"]) == (True, False) and env.config["download_dir"] == ""
    assert _real(r["dir"]) == _real(old_default) and ab._st.download_dir_is_default()
    assert "downloads" in dh.usage_stats(force=True)["targets"]


def test_custom_download_dir_is_validated(env, tmp_path):
    # 校验不过就回绝，且不动现有配置——危险的位置一个都不许当场建目录
    assert "download_dir" not in env.config
    for bad, why in (("downloads", "完整路径"), ("~\\downloads", "完整路径"),
                     ("relative\\path", "完整路径"),
                     (ab._st.DATA_DIR, "数据目录本身"), (ab._st.APP_DIR, "工具目录本身"),
                     (ab._st.HOME_DIR, "锚点目录本身"),
                     (os.path.expanduser("~"), "用户主目录本身"),
                     (os.environ.get("SystemRoot") or r"C:\Windows", "系统目录")):
        r = env.post("/api/downloads/config", {"dir": bad})
        assert r["ok"] is False and why in r["err"], (bad, r)
        assert "download_dir" not in env.config, bad
    assert "磁盘根" in env.post("/api/downloads/config", {"dir": os.path.abspath(os.sep)})["err"]
    a_file = tmp_path / "afile"
    a_file.write_text("x")
    r = env.post("/api/downloads/config", {"dir": str(a_file)})
    assert r["ok"] is False and "用不了" in r["err"] and a_file.read_text() == "x"
    assert env.status("/api/downloads/config", [1]) == 400             # 不是对象
    assert env.post("/api/downloads/config", {})["custom"] is False    # 没给 dir = 恢复默认
    # 通过的：绝对路径、建得出来、写得进——探针文件用完即删
    want = tmp_path / "新目录" / "下载"
    r = env.post("/api/downloads/config", {"dir": str(want)})
    assert r["ok"] is True and want.is_dir() and os.listdir(want) == []


def test_open_only_touches_the_download_dir(env, monkeypatch):
    ddir = _dl_wipe()
    a = _dl_write("a.bin")
    sub = os.path.join(ddir, "sub")
    os.mkdir(sub)
    deep = os.path.join(sub, "deep.bin")
    with open(deep, "wb") as f:
        f.write(b"d")
    calls = []
    monkeypatch.setattr(dl.os, "startfile", lambda p: calls.append(("startfile", p)))
    monkeypatch.setattr(dl.subprocess, "Popen", lambda cmd, **kw: calls.append(("popen", cmd)))
    # 目录本身 / 文件 / 在资源管理器里定位文件
    assert env.post("/api/downloads/open", {"path": ddir})["ok"] is True
    assert env.post("/api/downloads/open", {"path": a})["ok"] is True
    assert env.post("/api/downloads/open", {"path": a, "reveal": True})["ok"] is True
    assert [c[0] for c in calls] == ["popen", "startfile", "popen"]
    assert calls[1][1] == _real(a)
    assert "/select," in calls[2][1] and calls[2][1].endswith('"')   # /select, 与路径之间没有空格
    # 越界 / 下一层 / 不存在的：一律拒绝，什么也不打开
    n = len(calls)
    for path, code, why in ((os.path.join(ddir, "..", "x.bin"), 403, "下载目录里"),
                            (deep, 403, "下载目录里"), (ab._st.DATA_DIR, 403, "下载目录里"),
                            (os.path.join(ddir, "nope.bin"), 404, "不在磁盘上"),
                            ("", 400, "缺少路径"), (None, 400, "缺少路径")):
        rv = env.post("/api/downloads/open", {"path": path})
        assert rv["ok"] is False and why in rv["err"], (path, rv)
        assert env.status("/api/downloads/open", {"path": path}) == code
    assert len(calls) == n


def test_forget_only_removes_finished_records_and_never_files(env):
    keep = _dl_write("keep.bin")
    _dl_report(env, "dl_f1", event="started")
    _dl_report(env, "dl_f2", event="started")
    _dl_report(env, "dl_f2", event="done", state="cancelled")
    assert env.post("/api/downloads/forget", {"id": "dl_f2"})["ok"] is True
    assert [r["id"] for r in _dl_rows(env)] == ["dl_f1"]
    assert env.post("/api/downloads/forget", {"id": "dl_f1"})["ok"] is True
    assert [r["id"] for r in _dl_rows(env)] == ["dl_f1"]            # 进行中的不许移除
    assert env.post("/api/downloads/forget", {"all": True})["ok"] is True
    assert [r["id"] for r in _dl_rows(env)] == ["dl_f1"]
    assert os.path.isfile(keep)                                      # 只动记录，不动文件


def test_webtab_downloads_show_in_the_panel_but_never_on_the_ai_status_bar(env):
    # 普通网页标签页的下载（source=webtab）：进下载面板（SSE kind=download，每个阶段
    # 都推），不进 AI 浏览器的状态条——那条帧的开头会 open()，等于把分屏给展开
    _dl_wipe()
    _dl_report(env, "dl_w", event="started", source="webtab", filename="w.bin")
    _dl_report(env, "dl_w", event="updated", source="webtab", received=5, total=10)
    _dl_report(env, "dl_w", event="done", source="webtab", state="completed", path=_dl_write("w.bin"))
    frames = [i for _t, i in env.sent if i.get("kind") == "download"]
    assert [(f["event"], f["state"], f["source"]) for f in frames] == [
        ("started", "in_progress", "webtab"), ("updated", "in_progress", "webtab"),
        ("done", "completed", "webtab")]
    assert all(f["id"] == "dl_w" and f["filename"] == "w.bin" for f in frames)
    assert env.ops() == []                               # 一帧 ai_browser_op 都没有
    assert _dl_row(env, "dl_w")["source"] == "webtab"
    # AI 浏览器里的下载：开始与结束进状态条，进度帧不进（只给面板）
    env.sent.clear()
    _dl_report(env, "dl_a", event="started")
    _dl_report(env, "dl_a", event="updated", received=1)
    _dl_report(env, "dl_a", event="done", state="cancelled")
    assert [i["text"] for i in env.ops()] == ["开始下载：dl_a.bin", "下载已取消：dl_a.bin"]
    assert [i["event"] for _t, i in env.sent if i.get("kind") == "download"] == ["started", "updated", "done"]
    # 订阅者抛异常不连累登记
    def boom(rec, ev):
        raise RuntimeError("boom")
    dl.subscribe(boom)
    try:
        assert _dl_report(env, "dl_b", event="started")["ok"] is True
        assert _dl_row(env, "dl_b")["state"] == "in_progress"
    finally:
        dl._hooks.remove(boom)
    # 不认识的来源按普通网页处理（绝不算成 AI 浏览器）
    env.sent.clear()
    _dl_report(env, "dl_x", event="started", source="whatever")
    assert _dl_row(env, "dl_x")["source"] == "webtab" and env.ops() == []


def test_shell_takeover_reports_progress_whatever_the_event_state_word_is():
    """壳的下载接管（dlTakeOver）用 Node 真执行——函数体从磁盘上的 electron/main.js 原样取出。
    2026-11-24 实跑踩到的 bug：Electron 的 updated 事件带的 state 是 'progressing'，不是
    文档写的 'in_progress'；按后者过滤会把所有进度帧吃掉，面板上的进度条从头到尾是 0，
    直到结束才跳满（此前的单测是直接往接口灌进度，绕过了壳这段，所以一直没发现）。
    只有真执行、并且用 Electron 实测的那个词去触发，才钉得住这类 bug。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("没有 node：壳的下载接管的执行验证跳过（字面量断言已覆盖）")
    sh = _read("electron", "main.js")
    js = "\n".join([
        "const path = require('path');",
        "let dlDir = 'D:\\\\dl', dlSeq = 0, now = 100000;",
        "const dlItems = new Map(), aibrDlReserved = new Set(), posted = [], fetches = [0];",
        "const fs = { existsSync: function () { return false; } };",
        "const log = function (m) {};",
        "const DL_UPDATE_MS = " + re.search(r"const DL_UPDATE_MS = (\d+);", sh).group(1) + ";",
        "const AIBR_WIN_RESERVED = "
        + re.search(r"const AIBR_WIN_RESERVED = (.*?);\n", sh).group(1) + ";",
        "const aibrPost = function (p, body) { posted.push(JSON.parse(JSON.stringify(body)));",
        "  return Promise.resolve({ ok: true }); };",
        "const dlFetchDir = function () { fetches[0]++; return Promise.resolve(dlDir); };",
        "Date.now = function () { return now; };",
        _function_body(sh, "function aibrSafeName(name) {"),
        _function_body(sh, "function aibrDlPath(dir, name) {"),
        _function_body(sh, "function dlTakeOver(item, source) {"),
        # 假的 DownloadItem：事件按 Electron 45 实测的参数触发（updated 的 state 是 'progressing'）
        "function mkItem(name, total) {",
        "  var h = {}, received = 0;",
        "  return {",
        "    savePath: null,",
        "    setSavePath: function (p) { this.savePath = p; },",
        "    getFilename: function () { return name; },",
        "    getTotalBytes: function () { return total; },",
        "    getReceivedBytes: function () { return received; },",
        "    getURL: function () { return 'https://example.com/' + name; },",
        "    on: function (ev, fn) { (h[ev] = h[ev] || []).push(fn); },",
        "    receive: function (n) { received += n; h.updated.forEach(function (f) { f({}, 'progressing'); }); },",
        "    finish: function (st) { h.done.forEach(function (f) { f({}, st); }); }",
        "  };",
        "}",
        "var out = {};",
        # ① 下载中心没给出可用目录：不接管、不上报（退回 Electron 默认的弹保存框）
        "dlDir = null; var it0 = mkItem('a.bin', 10); dlTakeOver(it0, 'webtab');",
        "out.noDir = { savePath: it0.savePath, posted: posted.length };",
        # ② 正常接管：开始 → 进度 → 完成
        "dlDir = 'D:\\\\dl'; var it = mkItem('video.mp4', 1000); dlTakeOver(it, 'webtab');",
        "it.receive(300);                       // 第 1 块：立刻上报",
        "var afterFirst = posted.length;",
        "it.receive(100);                       // 距上次上报不足节流窗口：不上报",
        "out.throttled = posted.length - afterFirst;",
        "now += DL_UPDATE_MS; it.receive(100);  // 过了窗口：上报",
        "out.progress = posted.filter(function (p) { return p.event === 'updated'; })",
        "  .map(function (p) { return p.received; });",
        "var beforeDone = posted.length;",
        "it.finish('completed');",
        "it.receive(50);                        // 结束之后又来的进度：不认",
        "out.afterDone = posted.slice(beforeDone).map(function (p) { return p.event + ':' + p.state; });",
        "out.savePath = path.basename(it.savePath);",
        "out.stillRunning = dlItems.has(it0.savePath === null ? '' : posted[posted.length - 1].id);",
        "out.fetches = fetches[0];",
        "var starts = posted.filter(function (p) { return p.event === 'started'; });",
        "var dones = posted.filter(function (p) { return p.event === 'done'; });",
        "out.started = starts[0];",
        "out.done = dones[0];",
        # ③ 取消：done 的 state 原样上报；来源标记跟着分区走
        "var it2 = mkItem('b.bin', 50); dlTakeOver(it2, 'ai_browser'); it2.receive(20); it2.finish('cancelled');",
        "out.cancelled = posted.filter(function (p) { return p.event === 'done'; })[1].state;",
        "out.sources = posted.filter(function (p) { return p.event === 'started'; })",
        "  .map(function (p) { return p.source; });",
        "process.stdout.write(JSON.stringify(out));",
    ])
    r = subprocess.run([node, "-e", js], capture_output=True, text=True, encoding="utf-8",
                       input="", timeout=20)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["noDir"] == {"savePath": None, "posted": 0}
    assert out["progress"] == [300, 500] and out["throttled"] == 0, out   # 进度帧按 'progressing' 也上报；节流生效
    assert out["afterDone"] == ["done:completed"] and out["stillRunning"] is False
    assert out["savePath"] == "video.mp4" and out["fetches"] >= 1         # 结束后顺手重取目录
    assert out["started"]["total"] == 1000 and out["started"]["filename"] == "video.mp4"
    assert out["done"]["path"].endswith("video.mp4")
    assert (out["done"]["received"], out["done"]["total"], out["done"]["state"]) == (500, 1000, "completed")
    assert out["cancelled"] == "cancelled" and out["sources"] == ["webtab", "ai_browser"]


# ---------- 14. 裸连 CDP 封禁（a698；2026-11-25 审查补测）----------

# 子进程里跑：三种身份各调一次被守的入口。自己先报 CONFIG_FILE 证明隔离生效，不在沙箱内
# 就什么都不做。FC_CDP_PORT 指一个确认空闲的端口——放行后的探活打到那里失败，
# 报的是「端口连不上」；被封禁报的是「禁止裸连」。两种文案区分「放行」与「拒绝」，
# 全程不碰真实的 9222。
_GUARD_CHILD = r'''
import os, sys
ROOT, MODE = sys.argv[1], sys.argv[2]
sys.path.insert(0, ROOT)
from src import app_state as st
here = os.path.normcase(os.path.abspath(st.CONFIG_FILE))
iso = os.path.normcase(os.path.abspath(os.environ["FC_STATE_DIR"]))
ok = here.startswith(iso + os.sep)
print("ISO " + ("ok" if ok else "LEAK " + here))
if not ok:
    sys.exit(3)
from src.harness import devtools_cdp as dc


def probe(label, fn):
    try:
        out = fn()
    except Exception as e:
        out = "%s: %s" % (type(e).__name__, e)
    txt = "" if out is None else str(out)
    if "禁止裸连" in txt:
        v = "REJECTED"
    elif "端口连不上" in txt or "CdpUnavailable" in txt:
        v = "PASSED"
    elif "URLError" in txt or "ConnectionRefused" in txt or "目标计算机积极拒绝" in txt:
        # 2026-11-26：devtools_* 现在只转 AI 浏览器（HTTP），后端起不来就是
        # URLError——**能走到这一步就说明已越过调用方封禁**，正是要验的。
        v = "PASSED"
    else:
        v = "OTHER " + txt[:80]
    print("%s %s" % (label, v))


if MODE == "temp":
    probe("find_cdp", dc.find_cdp)
    probe("CdpSession", lambda: dc.CdpSession(1, "T"))
elif MODE == "package":
    from src.harness import mcp_server as m
    u = "http://127.0.0.1:9"
    probe("devtools_eval", lambda: m.tool_devtools_eval(u, {"expression": "1"}))
    probe("devtools_console", lambda: m.tool_devtools_console(u, {}))
else:
    # mcp_server.py 当**脚本**跑：函数所在的模块就是 __main__——Claude Code 登记的
    # 启动方式正是 `python …\src\mcp_server.py`（安装版才是按包导入的 exe --mcp）
    path = os.path.join(ROOT, "src", "harness", "mcp_server.py")
    src = open(path, encoding="utf-8").read()
    tail = 'if __name__ == "__main__":\n    main()\n'
    assert src.endswith(tail), "入口守卫的写法变了"
    g = {"__name__": "__main__", "__file__": path}
    exec(compile(src[:-len(tail)], path, "exec"), g)
    u = "http://127.0.0.1:9"
    probe("devtools_eval", lambda: g["tool_devtools_eval"](u, {"expression": "1"}))
    probe("devtools_screenshot", lambda: g["tool_devtools_screenshot"](u, {}))
'''


def test_cdp_guard_lets_the_registered_entry_through_and_rejects_stray_scripts():
    """封禁靠栈帧的模块名认调用方。2026-11-25 审查 a699 之前的 a698 时实测（沙箱、
    隔离口）：只按模块名判，脚本方式下模块名是 __main__，devtools_* 一调就报
    「禁止裸连 CDP」——正规通道被自己的封禁误杀，而且只在源码形态中招。
    三种身份都要钉住：随手写的脚本裸连 → 拒；mcp_server.py 不论当脚本跑还是按包
    导入 → 放行。a698 没给封禁配测试（它的反向验证是手工做的）。"""
    import socket
    iso = os.environ.get("FC_STATE_DIR")
    assert iso, "pytest 身份下测试自隔离必须生效，否则子进程会碰真实数据目录"
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    # 子进程不能带着 pytest 的环境标记：封禁对 pytest 无条件放行，带着它负例就成了假阴性
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_CURRENT_TEST"}
    env.update(FC_STATE_DIR=iso, FC_TEST_CHILD="1", FC_CDP_PORT=str(port),
               PYTHONIOENCODING="utf-8")

    def run(mode):
        p = subprocess.run([sys.executable, "-X", "utf8", "-c", _GUARD_CHILD, ROOT, mode],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=env, cwd=ROOT, timeout=180, input="")
        assert p.returncode == 0, (mode, (p.stderr or "")[-600:], p.stdout)
        return dict(ln.split(" ", 1) for ln in p.stdout.split("\n") if " " in ln)

    stray = run("temp")
    assert stray["ISO"] == "ok", stray                      # 隔离由子进程自己证明
    for name in ("find_cdp", "CdpSession"):     # find_page_target 已删（零调用方）
        assert stray[name] == "REJECTED", (name, stray)     # 随手写的脚本裸连：第一次就报错
    for mode, second in (("script", "devtools_screenshot"), ("package", "devtools_console")):
        got = run(mode)
        assert got["ISO"] == "ok", got
        assert got["devtools_eval"] == "PASSED" and got[second] == "PASSED", (mode, got)


# ---------- 15. 视口预设与显示缩放的偏好（2026-12-01）----------
#
# AI 浏览器地址栏下加了「预设」「缩放」两个下拉（对齐 ZCode 的 Browser Viewport）。
# 偏好经 /api/theme 兼职通道存进 config.json 的 aibr_view 键：{mode, w, h}，mode 是
# "fit"（适应窗口）/ "fill"（平铺）/ 百分比整数。前后端各有一份形状校验，这里钉住
# 后端这一份，以及两份的口径一致。

def _theme_call(method, payload=None):
    from src import server as S
    kw = {"json": payload} if payload is not None else {}
    with S.app.test_request_context("/api/theme", method=method, **kw):
        return S.api_theme()


@pytest.fixture
def _theme_cfg():
    """用例会往沙箱 config 里写 aibr_view，结束时原样写回。"""
    from src import server as S
    before = S._load_config()
    yield S
    S._save_config(before)


@pytest.mark.parametrize("v,ok", [
    ({"mode": "fit", "w": 1280, "h": 720}, True),
    ({"mode": "fill", "w": 390, "h": 844}, True),
    ({"mode": 50, "w": 320, "h": 3840}, True),       # 边界
    ({"mode": 300, "w": 1920, "h": 1080}, True),
    (None, False), ("fit", False), ([], False), ({}, False),
    ({"mode": "fit", "w": 1280}, False),             # 缺字段
    ({"mode": "75", "w": 1280, "h": 720}, False),    # 字符串的百分比
    ({"mode": 75.5, "w": 1280, "h": 720}, False),    # 非整数
    ({"mode": True, "w": 1280, "h": 720}, False),    # bool 是 int 的子类
    ({"mode": 49, "w": 1280, "h": 720}, False),
    ({"mode": 301, "w": 1280, "h": 720}, False),
    ({"mode": "fit", "w": 319, "h": 720}, False),
    ({"mode": "fit", "w": 3841, "h": 720}, False),
    ({"mode": "fit", "w": "1280", "h": 720}, False),
    ({"mode": "fit", "w": 1280.0, "h": 720}, False),
    ({"mode": "fit", "w": 1280, "h": True}, False),
    ({"mode": "fit", "w": 1280, "h": 720, "extra": 1}, True),   # 多余的键不挡，落盘时只留三个
])
def test_aibr_view_shape_validation(v, ok):
    from src import server as S
    assert S._aibr_view_ok(v) is ok, v


def test_theme_api_roundtrips_aibr_view(_theme_cfg):
    S = _theme_cfg
    v = {"mode": 75, "w": 1440, "h": 900, "extra": "不落盘"}
    assert _theme_call("POST", {"aibr_view": v}).status_code == 200
    assert S._load_config()["aibr_view"] == {"mode": 75, "w": 1440, "h": 900}
    got = _theme_call("GET").get_json()
    assert got["ok"] is True and got["aibr_view"] == {"mode": 75, "w": 1440, "h": 900}


def test_theme_api_rejects_bad_aibr_view(_theme_cfg):
    S = _theme_cfg
    for bad in ({"mode": "乱写", "w": 1280, "h": 720}, {"mode": 75.5, "w": 1280, "h": 720},
                {"mode": "fit", "w": 99999, "h": 720}, "fit", None):
        assert _theme_call("POST", {"aibr_view": bad}).status_code == 200
        assert "aibr_view" not in S._load_config(), bad        # 不落盘、也不报错


def test_theme_api_returns_none_for_corrupt_saved_aibr_view(_theme_cfg):
    """config.json 被手改坏了：GET 回 None，前端按默认处理。"""
    S = _theme_cfg
    S._save_config({**S._load_config(), "aibr_view": {"mode": "whatever", "w": 0, "h": -1}})
    assert _theme_call("GET").get_json()["aibr_view"] is None


def test_aibr_view_limits_match_the_frontend():
    """前后端各写了一份范围数字和预设清单，必须一致——否则前端以为存上了、后端拒收。"""
    from src import server as S
    js = open(os.path.join(ROOT, "web", "js", "harness", "ai-browser.js"), encoding="utf-8").read()
    m = re.search(r"const AIBR_VIEW_LIMITS = (\{[^\n]+?\});", js)
    assert m, "ai-browser.js 里找不到 AIBR_VIEW_LIMITS"
    front = {k: int(v) for k, v in re.findall(r"(\w+): (\d+)", m.group(1))}
    assert front == S._AIBR_VIEW_LIMITS
    presets = [(int(a), int(b)) for a, b in
               re.findall(r"\{ w: (\d+), h: (\d+), name: '", js[js.index("const AIBR_PRESETS = ["):])]
    assert len(presets) == 5 and presets[0] == (1280, 720), presets     # 默认 1280×720（用户定）
    for w, h in presets:
        assert S._aibr_view_ok({"mode": "fit", "w": w, "h": h}), (w, h)
    zooms = [int(z) for z in re.search(r"const AIBR_ZOOMS = \[([^\]]+)\]", js).group(1).split(",")]
    assert zooms, "百分比档位是空的"
    for z in zooms:
        assert S._aibr_view_ok({"mode": z, "w": 1280, "h": 720}), z
    # 默认偏好：适应窗口 + 1280×720
    assert re.search(r"const AIBR_VIEW_DEFAULT = \{ mode: 'fit', w: 1280, h: 720 \};", js)


# ---------- 16. 用法说明随工具走（2026-12-03 用户令）----------
# AI 浏览器的用法不写在 AGENTS.md 里，跟着工具走：每条会话的系统提示带一段简介
# （bridges.ai_browser_bridge_text），完整用法是内置技能 fc-ai-browser。两份文本与
# 真实的工具清单是三处手写，这里钉住它们互相对得上。


def _browser_tools():
    """MCP 里真实的 AI 浏览器工具：{短名: 工具定义}（短名 = 去掉 browser_ 前缀）。"""
    return {t["name"][len("browser_"):]: t for t in mcp._TOOLS
            if t["name"].startswith("browser_")}


def _skill_text():
    with open(os.path.join(ROOT, "skills", "ai-browser", "SKILL.md"), encoding="utf-8") as f:
        return f.read()


def test_ai_browser_brief_is_injected_into_every_session():
    """拼装点：会话启动时写进指令文件的系统提示，它那张拼装表（_zcode_prompt_text）
    里必须有它，且无条件（常驻功能、没有开关）。有人把它从 parts 里拿掉，这条就红。"""
    import inspect
    from src.harness import bridges, session
    prompt_src = inspect.getsource(session.HarnessSession._zcode_prompt_text)
    assert "parts = [" in prompt_src, "系统提示拼装表的结构变了：找不到 parts"
    assert "ai_browser_bridge_text()" in prompt_src
    # 拼装表确实随每一次启动写进会话的指令文件。启动分两步：start() 备好会话目录后必经
    # _zcode_boot()，写指令文件在后半段里——两段一起看，谁把它挪出这条链这条就红
    boot = inspect.getsource(session.HarnessSession._zcode_boot)
    assert "self._zcode_boot(" in inspect.getsource(session.HarnessSession.start), \
        "start() 的结构变了：不再经 _zcode_boot 拉起会话"
    assert "self._zcode_prompt_text()" in boot, "启动的结构变了：启动时不再写系统提示"
    txt = bridges.ai_browser_bridge_text()
    assert txt.startswith("【AI 浏览器】")
    # 工具内 AI 最常撞的两条必须在：改完前端代码必须重载；截图卡住 = 窗口最小化
    assert "FC_BACKEND_URL" in txt and "reload" in txt
    assert "最小化" in txt and "点到前面" in txt
    assert "fc-ai-browser" in txt          # 指向详细用法


def test_brief_and_skill_name_the_real_mcp_server():
    """两份文本写的工具名前缀，必须就是自注册进 ~/.claude.json 的那个 server 名。"""
    from src.harness import bridges, claude_default
    prefix = "mcp__%s__browser_" % claude_default.MCP_SERVER_NAME
    assert prefix in bridges.ai_browser_bridge_text()
    assert prefix in _skill_text()


def test_brief_and_skill_cover_every_browser_tool():
    """工具清单 ↔ 两份文本互相对得上：加了工具没更新说明、说明里点名了不存在的
    工具、漏了必填参数，都在这里报。"""
    from src.harness import bridges
    brief = bridges.ai_browser_bridge_text()
    skill = _skill_text()
    tools = _browser_tools()
    names = sorted(tools)
    assert len(names) >= 14, names          # 清单不是空的（否则下面的循环空转）
    # 系统提示：每个短名都点到
    for short in names:
        assert re.search(r"(?<![\w])%s(?![\w])" % re.escape(short), brief), ("系统提示漏了", short)
    # 技能速查表第一列点名的短名集合 == 真实工具集合（不多不少）
    listed = set()
    for cell in re.findall(r"^\| ((?:`\w+`(?: / )?)+) \|", skill, re.M):
        listed |= set(re.findall(r"`(\w+)`", cell))
    assert listed, "技能速查表一行都没解析出来（表格格式变了？）"
    assert listed == set(names), (sorted(listed - set(names)), sorted(set(names) - listed))
    # 每个工具的必填参数，速查表对应行里必须写到
    for short, t in tools.items():
        for req in t["inputSchema"].get("required", []):
            rows = [ln for ln in skill.splitlines() if ln.startswith("| `%s`" % short)]
            assert rows and ("`%s`" % req) in rows[0], (short, req)


def test_ai_browser_skill_is_a_builtin_installed_with_prefix():
    """登记在内置技能里、落位带 fc- 前缀，description 的自述与落点名一致。"""
    import src.doc.doc_tools as dt
    assert "ai-browser" in dt.BUILTIN_SKILLS
    assert dt.install_name("ai-browser") == "fc-ai-browser"
    txt = _skill_text()
    m = re.match(r"^---\nname: ai-browser\ndescription: (.+)\n---\n", txt)
    assert m, "SKILL.md 的 frontmatter 不合规"
    assert "网页" in m.group(1) and "（fc-ai-browser）" in txt[:6000]


def test_real_ai_browser_skill_syncs_under_its_prefixed_name(tmp_path):
    """拿仓库里真实的技能源目录同步一遍：落点目录名与 frontmatter name 都是
    fc-ai-browser（Claude Code 两处都认）。落点自报在临时目录下。"""
    import src.doc.doc_tools as dt
    try:
        r = dt.sync_skills(target_root=str(tmp_path))
        p = r.get("paths", {}).get("ai-browser")
        assert p, r.get("errors")
        assert os.path.abspath(p).startswith(os.path.abspath(str(tmp_path)) + os.sep)
        assert os.path.basename(p) == "fc-ai-browser"
        with open(os.path.join(p, "SKILL.md"), encoding="utf-8") as f:
            assert "\nname: fc-ai-browser\n" in f.read()
    finally:
        dt.reset_sync_cache()


# ---------- 17. 并行会话的归属：指令帧带发起会话号 ----------
# AI 浏览器是全工具单例，指令帧是全局广播：前端要靠帧上的 sid 分得出「这次是哪个会话
# 的 AI 在操作」，否则并行会话一开浏览器就弹到用户正看着的会话上。后端按 MCP 进程报
# 来的父进程号（X-MCP-Parent）沿进程链认发起会话（proc_tree），认不出时不带。

def _fake_proc_chain(monkeypatch, table, pids):
    """进程快照与会话表都换假的（不碰真进程表）：链 {进程号: 父进程号}，会话表里
    每个进程号挂一个 sid-N。proc_tree 的用例在 test_proc_tree.py，这里只搭线。"""
    import types
    from src.harness import consts, proc_tree as pt
    monkeypatch.setattr(pt, "_snapshot_parents", lambda: dict(table))
    monkeypatch.setattr(consts, "_sessions",
                        {("sid-%d" % i): types.SimpleNamespace(
                            _proc=types.SimpleNamespace(pid=p))
                         for i, p in enumerate(pids)})


def _op_call(path, headers):
    """带请求头打操作端点：直接在请求上下文里调端点函数本体（装饰后的 wrap 与路由
    注册的是同一个对象），返回 jsonify 的 JSON。走这步的端点选 reload——它无条件
    推一条 ai_browser_op 帧。"""
    app = flask.Flask("aibr_sid_test")
    with app.test_request_context(path, method="POST", json={}, headers=headers):
        return ab._reload().get_json()


def test_operation_frames_carry_the_calling_sessions_sid(env, monkeypatch):
    """端点带着 X-MCP-Parent 来、链上认得出会话 → 推给前端的 ai_browser_op 帧带
    sid（前端按它分流：不是当前会话就只建后台舞台，不切页）。"""
    _fake_proc_chain(monkeypatch, {300: 200, 200: 100, 100: 0}, [100, 4242])
    ab._caller["sid"] = ""                       # 从干净起步：sid 只来自这次请求
    assert env.attach()["ok"]
    rv = _op_call("/api/ai_browser/reload", {"X-MCP-Parent": "300"})
    assert rv["ok"] is True, rv
    ops = env.ops()
    assert ops and ops[-1] == {"kind": "ui_action", "action": "ai_browser_op",
                               "op": "navigate", "text": "重新加载", "sid": "sid-0"}, ops


def test_frames_without_a_recognized_caller_carry_no_sid(env, monkeypatch):
    """认不出发起会话（没带头 / 空头 / 不是数字 / 链上没有会话）：帧不带 sid——
    前端照旧（请求可能来自别的工具里的同一个 MCP，不能瞎归属）。对照（变异自检）：
    把「按请求头认会话」换回不认的旧行为，带头也认不出——上面那条用例的 sid 正是
    来自这条识别链。"""
    _fake_proc_chain(monkeypatch, {300: 0}, [4242])
    ab._caller["sid"] = ""
    assert env.attach()["ok"]
    for headers in ({}, {"X-MCP-Parent": ""}, {"X-MCP-Parent": "abc"},
                    {"X-MCP-Parent": "300"}):
        env.sent.clear()
        rv = _op_call("/api/ai_browser/reload", headers)
        assert rv["ok"] is True, (headers, rv)
        for _t, frame in env.sent:
            if frame.get("action") == "ai_browser_op":
                assert "sid" not in frame, (headers, frame)
    env.sent.clear()
    monkeypatch.setattr(ab, "_request_sid", lambda: "")
    rv = _op_call("/api/ai_browser/reload", {"X-MCP-Parent": "300"})
    assert rv["ok"] is True, rv
    for _t, frame in env.sent:
        if frame.get("action") == "ai_browser_op":
            assert "sid" not in frame, frame


def test_clicking_a_stale_handle_reports_a_gone_node_not_a_crash(env):
    """节点句柄失效（页面整页跳转 / 刷新过）时点它：报「指向的节点已经不在页面上了」并教模型
    重新取快照——不是「AI 浏览器操作失败：NameError」。"""
    assert env.attach()["ok"]
    _ready(env)

    def blown(p):
        raise ab._cdp.CdpError('CDP 错误: {"code": -32000, "message": "No node with given id found"}', code="expr")
    env.replies["Runtime.callFunctionOn"] = blown
    rv = env.post("/api/ai_browser/click", {"ref": "e1"})
    assert rv["ok"] is False and "指向的节点已经不在页面上了" in rv["err"], rv
    assert "NameError" not in rv["err"] and "browser_snapshot" in rv["err"], rv


def test_a_page_side_problem_is_reported_as_is_not_as_a_bad_argument(env):
    """页面那一侧出的问题原话报：页面上建不了隔离环境时就说这件事，不套「参数错误：」
    ——模型照着「参数错误」去改自己的参数，改什么都没用。"""
    assert env.attach()["ok"]
    env.replies["Page.createIsolatedWorld"] = {}        # 拿不到执行上下文号
    rv = env.post("/api/ai_browser/snapshot", {})
    assert rv["ok"] is False and rv["err"].startswith("页面上建不了隔离环境"), rv


def test_each_operation_carries_its_own_sid_when_two_requests_queue(env, monkeypatch):
    """两个会话的请求前后脚到、排队等锁：各推各的会话号。认会话那一步要在锁里做——放锁外的话，
    后到的请求等锁时把它盖掉，先拿锁的那次操作推的帧就记到后到的会话名下。这条等的是真线程
    排上队，用的真时钟（不是假时钟）。"""
    import threading
    _fake_proc_chain(monkeypatch, {300: 200, 200: 100, 100: 0, 400: 500, 500: 600, 600: 0}, [100, 600])
    ab._caller["sid"] = ""
    assert env.attach()["ok"]
    real_session, hold = ab._session, threading.Event()
    seen = {"n": 0}

    def session():
        cs = real_session()             # 操作锁串行：这里不会被两个线程同时调到
        seen["n"] += 1
        if seen["n"] == 1:              # 先到的那次（会话 sid-0）连上之后停在锁里，等后面的排上队
            assert hold.wait(5), "先到的请求没被放行"
        return cs
    monkeypatch.setattr(ab, "_session", session)
    out = {}

    def go(key, headers):
        out[key] = _op_call("/api/ai_browser/reload", headers)
    ta = threading.Thread(target=go, args=("a", {"X-MCP-Parent": "300"}))
    tb = threading.Thread(target=go, args=("b", {"X-MCP-Parent": "400"}))
    ta.start()
    time.sleep(0.3)                     # 让先到的拿到锁、停在会话连接上
    tb.start()
    time.sleep(0.3)                     # 让后到的进端点、排进等锁的队伍
    hold.set()
    ta.join(5)
    tb.join(5)
    assert out.get("a", {}).get("ok") and out.get("b", {}).get("ok"), out
    ops = [f for _t, f in env.sent if f.get("action") == "ai_browser_op"]
    assert [f.get("sid") for f in ops] == ["sid-0", "sid-1"], ops
    assert ab._caller["sid"] == ""      # 放锁时清掉


def test_a_download_status_frame_belongs_to_the_session_that_just_operated(env, monkeypatch):
    """下载的状态条比触发它的那记点击晚到：那时操作已经放锁（_caller 清空），或者另一个会话的操作正占着锁。
    帧要记在刚做完那次操作的会话名下，不借此刻正在操作的会话；归属在「开始下载」时定下，之后完成、取消、
    失败都跟着它；距那次操作太远才开始的不算它的（用户自己在网页里点的下载没有会话可归）。"""
    _fake_proc_chain(monkeypatch, {300: 200, 200: 100, 100: 0, 400: 500, 500: 600, 600: 0}, [100, 600])
    assert env.attach()["ok"]
    ab._caller["sid"] = ab._last_op["sid"] = ""
    ab._dl_owner.clear()
    assert _op_call("/api/ai_browser/reload", {"X-MCP-Parent": "300"})["ok"]
    now = ab.time.time()                # 夹具把被测模块的时钟换成了假的：这边跟它用同一个
    assert ab._caller["sid"] == "" and ab._last_op["sid"] == "sid-0"     # 放锁之后：正在操作的清空，刚做完的留下
    assert 0.0 <= now - ab._last_op["at"] < 5.0
    dl = lambda: [f for _t, f in env.sent if f.get("op") == "download"][-1]
    # 真实形态：started 事件时记录是进行中、带登记时刻；done 事件时状态已是终态、登记时刻不变
    rec = {"id": "d1", "source": "ai_browser", "filename": "a.zip", "state": "in_progress",
           "received": 0, "ts": now + 2}
    ab._dl_status(rec, "started")
    assert dl()["sid"] == "sid-0" and dl()["text"] == "开始下载：a.zip"     # 没有别的操作在跑：记在刚做完的那个会话名下
    ab._caller["sid"] = "sid-1"                          # 另一个会话的操作正占着锁：抢不走
    assert ab._dl_owner_of(rec) == "sid-0"
    # 距最近一次 AI 操作太久才开始：用户自己点的（或页面自动开始的），没有会话可归
    late = dict(rec, id="d2", ts=now + 2 + ab._LAST_OP_WINDOW + 1)
    ab._dl_status(dict(late, state="interrupted", error="网络断了"), "done")
    assert "sid" not in dl() and dl()["text"].startswith("下载失败：a.zip"), dl()
    # 下载登记的时刻早于那次操作放锁（先开始的下载、后有的操作）：也不算它的
    ab._dl_status(dict(rec, id="d3", ts=now - 30), "started")
    assert "sid" not in dl(), dl()
    ab._caller["sid"] = ""
    # 下载跑了几分钟才完成：那次操作的时刻早已过去，按登记时刻重判会落空——归属在开始时定下，不变
    ab._last_op["at"] = now - 600
    assert rec["ts"] - ab._last_op["at"] > ab._LAST_OP_WINDOW
    ab._dl_status(dict(rec, state="completed", received=10), "done")
    assert dl()["sid"] == "sid-0" and dl()["text"].startswith("下载完成：a.zip"), dl()
    assert "d1" not in ab._dl_owner                       # 下载结束即出册
    # 后端刚重启、还没人操作过：帧不带会话号
    ab._last_op.update(sid="", at=0.0)
    ab._dl_status(dict(rec, id="d4"), "started")
    assert "sid" not in dl() and dl()["text"] == "开始下载：a.zip", dl()
    # 登记表有上限：长期不结束的下载才被挤掉
    for i in range(ab._DL_OWNER_MAX + 5):
        ab._dl_owner_of({"id": "x%d" % i, "ts": 0})
    assert len(ab._dl_owner) == ab._DL_OWNER_MAX and "d3" not in ab._dl_owner
    ab._dl_owner.clear()

def _worker_get(query, headers):
    """在请求上下文里直接调 worker 那条内部通道的路由函数。返回 (状态码, JSON)。"""
    from src.harness import routes as rt
    app = flask.Flask("aibr_worker_test")
    with app.test_request_context("/api/harness/internal/caller_sid?" + query, method="GET",
                                  headers=headers):
        rv = rt.api_internal_caller_sid()
    return (rv[1], rv[0].get_json()) if isinstance(rv, tuple) else (200, rv.get_json())


def test_the_worker_side_channel_only_answers_to_the_shared_secret(monkeypatch):
    """worker 里的内部通道：没注入密钥、没带密钥、密钥不对，一律 403；带对了才按请求带来的
    父进程链查会话表（会话的进程号随时在换，所以每次现查）。认不出回空串，不是报错。"""
    import types
    from src.harness import consts
    monkeypatch.setattr(consts, "_sessions", {
        "sid-0": types.SimpleNamespace(_proc=types.SimpleNamespace(pid=100)),
        "sid-1": types.SimpleNamespace(_proc=types.SimpleNamespace(pid=600))})
    monkeypatch.delenv("FC_INTERNAL_SECRET", raising=False)
    assert _worker_get("pids=300,200,100", {})[0] == 403              # 没注入密钥：通道关死
    monkeypatch.setenv("FC_INTERNAL_SECRET", "s3cr3t")
    assert _worker_get("pids=300,200,100", {})[0] == 403              # 没带
    assert _worker_get("pids=300,200,100", {"X-FC-Internal": "wrong"})[0] == 403
    assert _worker_get("pids=300,200,100", {"X-FC-Internal": "s3cr3t"}) == (200, {"ok": True, "sid": "sid-0"})
    assert _worker_get("pids=400,500,600", {"X-FC-Internal": "s3cr3t"})[1]["sid"] == "sid-1"
    assert _worker_get("pids=9,8,7", {"X-FC-Internal": "s3cr3t"}) == (200, {"ok": True, "sid": ""})
    assert _worker_get("pids=abc,,x", {"X-FC-Internal": "s3cr3t"}) == (200, {"ok": True, "sid": ""})


def test_the_sid_is_asked_from_the_worker_when_this_process_has_no_session_table(env, monkeypatch):
    """双进程形态：浏览器端点在主进程，那里的会话表是空的——认会话要带着父进程链去问 worker。
    这里在测试进程里起一个真的本机 HTTP 服务扮演 worker：挂的是 harness 蓝图里那条内部通道的
    真函数，只是处理请求时把会话表换成「worker 那一侧」的（两个进程本来各有一份）；主进程这一侧
    走真的 urllib 往返。除了进程边界，两头的代码都是真的。"""
    import threading
    import types
    import werkzeug.serving
    from src.core import capability as cap
    from src.doc import doc_store
    from src.harness import consts, routes as rt
    _fake_proc_chain(monkeypatch, {300: 200, 200: 100, 100: 0}, [4242])     # 主进程视角：表里没有这条链上的会话
    monkeypatch.setenv("FC_INTERNAL_SECRET", "s3cr3t")                      # 注入 worker 的那把
    monkeypatch.setattr(doc_store, "_INTERNAL_SECRET", "s3cr3t")            # 主进程自己留的同一把
    gave = cap.lookup("doc", "doc_store") is None
    if gave:                                                # 测试进程里没挂过 doc 插件：替它登记这一项
        cap.provide("doc", "doc_store", doc_store)
    main_table = consts._sessions
    worker_table = {"sid-worker": types.SimpleNamespace(_proc=types.SimpleNamespace(pid=100))}
    worker = flask.Flask("aibr_fake_worker")

    @worker.route("/api/harness/internal/caller_sid")
    def _channel():
        consts._sessions = worker_table                 # 这一侧的会话表；处理完换回去
        try:
            return rt.api_internal_caller_sid()
        finally:
            consts._sessions = main_table
    srv = werkzeug.serving.make_server("127.0.0.1", 0, worker)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(ab, "_worker_base", lambda: "http://127.0.0.1:%d" % srv.server_port)
        ab._caller["sid"] = ""
        assert env.attach()["ok"]
        rv = _op_call("/api/ai_browser/reload", {"X-MCP-Parent": "300"})
        assert rv["ok"] is True, rv
        assert env.ops()[-1] == {"kind": "ui_action", "action": "ai_browser_op", "op": "navigate",
                                 "text": "重新加载", "sid": "sid-worker"}, env.ops()
        # 对照一：链上没有会话进程（两个表里都没有）——worker 答空，帧不带会话号
        rv = _op_call("/api/ai_browser/reload", {"X-MCP-Parent": "777"})
        assert rv["ok"] is True and "sid" not in env.ops()[-1], env.ops()[-1]
        # 对照二：worker 不在（单进程排障形态、还没起来）——本进程的表里也没有，帧不带会话号
        monkeypatch.setattr(ab, "_worker_base", lambda: "")
        rv = _op_call("/api/ai_browser/reload", {"X-MCP-Parent": "300"})
        assert rv["ok"] is True and "sid" not in env.ops()[-1], env.ops()[-1]
    finally:
        srv.shutdown()
        if gave:
            cap.withdraw("doc", "doc_store")


def test_the_worker_is_not_asked_when_this_process_knows_the_answer(env, monkeypatch):
    """单进程排障形态（会话表就在本进程）：本进程认得出，就不去问 worker。"""
    _fake_proc_chain(monkeypatch, {300: 100, 100: 0}, [100])
    monkeypatch.setattr(ab, "_sid_from_worker",
                        lambda chain: (_ for _ in ()).throw(AssertionError("本进程认得出，不该问 worker")))
    ab._caller["sid"] = ""
    assert env.attach()["ok"]
    rv = _op_call("/api/ai_browser/reload", {"X-MCP-Parent": "300"})
    assert rv["ok"] is True and env.ops()[-1].get("sid") == "sid-0", env.ops()


def test_the_worker_base_comes_from_the_port_file(env):
    """worker 的基址读主进程拉起它时写下的端口档案（数据目录下）；没有 worker、档案坏了，
    返回空串——不猜端口。"""
    d, keep = ab._st.DATA_DIR, os.path.join(ab._st.DATA_DIR, "claude_worker.json")
    assert under_sandbox(d), d
    os.makedirs(d, exist_ok=True)
    try:
        assert ab._worker_base() == ""                              # 没有档案：没有 worker
        for text, want in (('{"pid": 4321, "port": 8765}', "http://127.0.0.1:8765"),
                           ('{"pid": 4321, "port": 0}', ""), ("{bad json", ""), ("", "")):
            with open(keep, "w", encoding="utf-8") as f:
                f.write(text)
            assert ab._worker_base() == want, (text, ab._worker_base())
    finally:
        if os.path.exists(keep):
            os.remove(keep)


def test_the_open_frame_also_carries_the_sid(env, monkeypatch):
    """「展开浏览器」的指令帧（ai_browser_open）同样带 sid：前端 open(sid) 按它分流
    ——发起的不是当前会话就不切页。视图未就绪时 _ensure_target 推它（假时钟等满
    超时，没人回 attach），帧在超时之前就已经出去了。"""
    _fake_proc_chain(monkeypatch, {300: 100, 100: 0}, [100])
    ab._caller["sid"] = ""
    rv = _op_call("/api/ai_browser/reload", {"X-MCP-Parent": "300"})
    assert rv["ok"] is False                  # 没人回 attach：等满超时报「没有及时就绪」
    opens = [f for _t, f in env.sent if f.get("action") == "ai_browser_open"]
    assert opens and opens[0].get("sid") == "sid-0", env.sent


# ---------- 18. MCP 进程的固定开销：探活一分钟一次、上报放后台线程；导航默认等 10 秒 ----------

def test_mcp_report_goes_out_on_a_background_thread(monkeypatch):
    """每次工具调用后给后端的上报（前端 MCP 状态面板用）放后台线程发：主循环是单线程的，
    这一趟 HTTP 往返原先排在模型等的结果前面。发不出去就吞掉，不惊动任何人。"""
    import threading
    seen, gone = [], threading.Event()

    def post(url, path, body, timeout=30):
        seen.append((threading.current_thread().name, url, path, body))
        gone.set()
        return {"ok": True}

    monkeypatch.setattr(mcp, "_post", post)
    mcp._report("http://b", "browser_click", {"ref": "e1"}, True)
    assert gone.wait(5), "上报没有发出去"
    assert seen == [(seen[0][0], "http://b", "/api/ai/mcp_report",
                     {"tool": "browser_click", "args": mcp._args_summary({"ref": "e1"}), "ok": True})]
    assert seen[0][0] != threading.current_thread().name, "上报是在调用它的线程里同步发的"
    # 发不出去：线程里吞掉，不上抛、不进线程的异常钩子
    hooks = []
    monkeypatch.setattr(threading, "excepthook", lambda args: hooks.append(args))
    was, hit, beat = threading.active_count(), threading.Event(), threading.Event()

    def boom(*a, **k):
        hit.set()
        raise OSError("后端断了")

    monkeypatch.setattr(mcp, "_post", boom)
    mcp._report("http://b", "browser_click", {}, False)
    assert hit.wait(5)
    for _ in range(500):                      # 等那条线程收尾（最多 5 秒）再看钩子
        if threading.active_count() <= was:
            break
        beat.wait(0.01)
    assert threading.active_count() <= was and hooks == []
    # 对照：拿掉「放后台线程」——线程换成立刻在当前线程里跑的，同一组「不是当前线程」断言翻红
    class _Now(object):
        @staticmethod
        def Thread(target, daemon=False):
            return type("_T", (), {"start": lambda self: target()})()

    monkeypatch.setattr(mcp, "threading", _Now)
    monkeypatch.setattr(mcp, "_post", post)
    seen.clear()
    mcp._report("http://b", "browser_click", {}, True)
    assert seen and seen[0][0] == threading.current_thread().name, "对照自己失效了：同步发时也报成了别的线程"


def test_mcp_backend_probe_is_skipped_for_a_minute(monkeypatch):
    """工具调用前的后端探活是一次 HTTP 往返：后端刚探过是活的，一分钟内再调用就不探；
    超过一分钟才探，探到断了重新发现。这一段在 main() 的闭包里换不了，对照改用源码钉。"""
    import inspect
    import threading
    now, probes, found, sent = [1000.0], [], [], []
    alive = {"answer": True}

    class Lines(object):
        """stdin 的替身：每一项是一行请求，或一个在取下一行之前执行的动作（拨时钟、改探活的结果）。"""

        def __init__(self, plan):
            self.plan = list(plan)

        def __iter__(self):
            return self

        def __next__(self):
            while self.plan and callable(self.plan[0]):
                self.plan.pop(0)()
            if not self.plan:
                raise StopIteration
            return self.plan.pop(0)

    def call(n):
        return json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call",
                           "params": {"name": "browser_snapshot", "arguments": {}}})

    # 假时钟只认本线程（照 conftest 的 own_sleep）：main() 在这个线程里跑，别的线程照走真时钟
    real_time, tid = time.time, threading.get_ident()
    monkeypatch.setattr(mcp.time, "time", lambda: now[0] if threading.get_ident() == tid else real_time())
    monkeypatch.setattr(mcp, "_send", lambda msg: sent.append(msg))
    monkeypatch.setattr(mcp, "_alive", lambda url, timeout=1.0: probes.append(url) or alive["answer"])
    monkeypatch.setattr(mcp, "_ensure_backend", lambda: (found.append(1) or "http://b/%d" % len(found), None))
    monkeypatch.setattr(mcp, "_dispatch", lambda url, name, args: "T:" + name)
    monkeypatch.setattr(mcp, "_report", lambda *a, **k: None)
    monkeypatch.setattr(mcp.sys, "stdin", Lines([
        call(1),                                     # 没有缓存：发现后端，不探活
        call(2),                                     # 刚发现过：不探活
        lambda: now.__setitem__(0, now[0] + 61),     # 过了一分钟
        call(3),                                     # 探一次，活着：不重新发现
        lambda: alive.__setitem__("answer", False),  # 再过一分钟，这次探到它断了
        lambda: now.__setitem__(0, now[0] + 61),
        call(4),                                     # 重新发现
        call(5),                                     # 刚发现过：不探活
    ]))
    mcp.main()
    results = [m["result"]["content"][0]["text"] for m in sent]
    assert results == ["T:browser_snapshot"] * 5
    assert len(found) == 2 and probes == ["http://b/1", "http://b/1"], (found, probes)
    # 源码钉：一分钟窗口，出了窗口落到真探活；拿掉窗口这一段钉子必须不成立
    src = inspect.getsource(mcp.main)
    pin = "if u and (time.time() - _url_ok_at[0] < 60.0 or _alive(u, timeout=0.8)):"
    assert pin in src
    assert pin not in src.replace(" < 60.0 or", ""), "对照自己失效了"


def test_browser_navigate_advertises_the_10_second_default_wait():
    """工具说明里给模型看的默认等待是 10 秒（与后端的缺省一致，见 test_navigate_wait_is_clamped）。"""
    nav = [t for t in mcp._TOOLS if t["name"] == "browser_navigate"]
    assert len(nav) == 1
    assert nav[0]["inputSchema"]["properties"]["timeout"]["default"] == 10
