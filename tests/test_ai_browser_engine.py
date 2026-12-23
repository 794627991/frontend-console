# -*- coding: utf-8 -*-
"""AI 浏览器新骨架的用例：常驻会话、会话管理、可操作性引擎、动作端点、批量执行、退役守卫。

全程不连真实 CDP：websocket 模块、调试口、目标列表都打桩；引擎与时钟相关的等待换成假的（轮询不真等）。"""
import json
import re
import threading
import time

import pytest

import src.harness.ai_browser as ab
import src.harness.ai_browser_refs as refs
import src.harness.devtools_cdp as cdp
import src.harness.mcp_server as mcp


def _read(mod):
    with open(mod.__file__, encoding="utf-8-sig") as f:
        return f.read()


class _Clock:
    """假时钟：sleep 不真等，只让时钟走过同样的秒数；slept 累计睡掉的总时长。"""

    def __init__(self):
        self.now, self.slept = 1000.0, 0.0

    def time(self):
        return self.now

    def sleep(self, s):
        s = max(0.0, float(s))
        self.now += s
        self.slept += s

    def __getattr__(self, k):
        return getattr(time, k)


# ---------- 常驻会话 ----------

class _WsTimeout(Exception):
    pass


class _WsMod:
    WebSocketTimeoutException = _WsTimeout
    WebSocketBadStatusException = type("WebSocketBadStatusException", (Exception,), {})


class _FakeWs:
    """一条假 websocket：send 记下命令并按 auto 应答；recv 从队列取帧。"""

    def __init__(self):
        self.sent, self.queue, self.auto, self.dead = [], [], {}, False
        self.cv = threading.Condition()

    def settimeout(self, t):
        pass

    def send(self, s):
        msg = json.loads(s)
        self.sent.append(msg)
        reply = self.auto(msg) if callable(self.auto) else self.auto.get(msg["method"])
        if reply is not None:
            self.push({"id": msg["id"], "result": reply})

    def push(self, msg):
        with self.cv:
            self.queue.append(msg)
            self.cv.notify_all()

    def recv(self):
        with self.cv:
            if not self.queue:
                self.cv.wait(0.01)
            if self.dead:
                raise ConnectionError("对面关了连接")
            if not self.queue:
                raise _WsTimeout()
            return json.dumps(self.queue.pop(0))

    def close(self):
        with self.cv:
            self.dead = True
            self.cv.notify_all()


def _wait_until(cond, timeout=3.0):
    """等接收线程把事情办完（它是另一个线程，塞进去的帧不会立刻可见）。"""
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def live(monkeypatch):
    """CdpLive 接在一条假 websocket 上（闸门放行：这里不是真的调试口）。"""
    monkeypatch.setattr(cdp, "_guard_caller", lambda *a, **k: None)
    ws = _FakeWs()
    monkeypatch.setattr(cdp, "_load_ws", lambda: _WsMod)
    _WsMod.create_connection = lambda url, timeout=3.0, suppress_origin=True: ws
    return ws


def test_live_session_gives_each_sender_its_own_reply_and_delivers_events(live):
    got = []
    live.auto = {"A": {"a": 1}, "B": {"b": 2}}
    with cdp.CdpLive(1, "T", on_event=got.append) as cs:
        live.push({"method": "X.evt", "params": {"n": 1}})
        assert cs.send("A") == {"a": 1}
        assert cs.send("B", timeout=5) == {"b": 2}
        assert cs.next_event(0.2) == {"method": "X.evt", "params": {"n": 1}}
        live.push({"method": "Y.evt", "params": {}})
        live.push({"method": "Z.evt", "params": {}})
        assert _wait_until(lambda: len(got) == 3)             # 回调在到达那一刻就调了
        assert [m["method"] for m in cs.drain()] == ["Y.evt", "Z.evt"]      # drain 一次取空、不等
        assert cs.drain() == []
    assert [m["method"] for m in got] == ["X.evt", "Y.evt", "Z.evt"]
    assert cs.closed


def test_live_session_concurrent_senders_do_not_steal_each_others_reply(live):
    def auto(msg):
        if msg["method"] == "Slow":
            live.push({"id": msg["id"] + 100, "result": {"not": "mine"}})   # 别人的号先到
            def later():
                time.sleep(0.03)
                live.push({"id": msg["id"], "result": {"mine": "slow"}})
            threading.Thread(target=later, daemon=True).start()
            return None
        return {"mine": "fast"}
    live.auto = auto
    out = {}
    with cdp.CdpLive(1, "T") as cs:
        ts = [threading.Thread(target=lambda k=m: out.__setitem__(k, cs.send(k, timeout=3)))
              for m in ("Slow", "Fast")]
        for t in ts:
            t.start()
        for t in ts:
            t.join(3)
    assert out == {"Slow": {"mine": "slow"}, "Fast": {"mine": "fast"}}


def test_live_session_timeout_withdraws_the_registration(live):
    live.auto = {}                                   # 不应答
    with cdp.CdpLive(1, "T") as cs:
        with pytest.raises(cdp.CdpError, match="页面无响应"):
            cs.send("Nope", timeout=0.05)
        assert not cs._pending                      # 迟到的响应没人等：到了直接丢，不占地方
        live.push({"id": 1, "result": {"late": 1}})
        time.sleep(0.03)
        assert not cs._pending


def test_live_session_disconnect_wakes_every_waiter(live):
    with cdp.CdpLive(1, "T") as cs:
        out = []

        def wait():
            try:
                cs.send("Hang", timeout=5)
            except cdp.CdpError as e:
                out.append(str(e))
        t = threading.Thread(target=wait, daemon=True)
        t.start()
        time.sleep(0.03)
        live.dead = True
        with live.cv:
            live.cv.notify_all()
        t.join(3)
        assert out and "连接已断开" in out[0]
        assert cs.closed
        with pytest.raises(cdp.CdpError, match="WS 未连接"):
            cs.send("After")


def test_live_fire_sends_without_waiting_and_a_late_reply_is_dropped(live):
    live.auto = {"M": {"ok": 1}}
    with cdp.CdpLive(1, "T") as cs:
        cs.fire("M", {"x": 1})
        time.sleep(0.03)                             # 回执已经到了
        assert not cs._pending and cs.send("M") == {"ok": 1}
    assert [m["method"] for m in live.sent] == ["M", "M"]


def test_live_close_is_idempotent_and_handshake_errors_become_cdp_error(live):
    cs = cdp.CdpLive(1, "T")
    cs.__enter__()
    cs.close()
    cs.close()
    assert cs.closed and live.dead

    def refuse(url, timeout=3.0, suppress_origin=True):
        raise _WsMod.WebSocketBadStatusException("403")
    _WsMod.create_connection = refuse
    with pytest.raises(cdp.CdpError, match="握手被拒"):
        cdp.CdpLive(1, "T").__enter__()


# ---------- 会话管理 ----------

class _FakeLive:
    """动作端点眼里的常驻会话：记下每条命令的方法与参数；页面求值按 eval 里的表应答，其余回空结果。"""
    made = []

    def __init__(self, port, tid, on_event=None, timeout=3.0):
        self.port, self.tid, self.on_event = port, tid, on_event
        self.calls, self.closed = [], False
        self.eval = {"document.visibilityState": "visible"}      # 默认：窗口可见，不走唤醒链
        _FakeLive.made.append(self)

    def __enter__(self):
        return self

    def send(self, method, params=None, timeout=10):
        self.calls.append((method, params or {}))
        if method == "Runtime.evaluate":
            v = self.eval.get((params or {}).get("expression"))
            if v is not None:
                return {"result": {"value": v}}
        return {}

    def fire(self, method, params=None):
        self.calls.append((method, params or {}))

    def close(self):
        self.closed = True

    def sent(self):
        return [m for m, _p in self.calls]

    def events(self, method):
        return [p for m, p in self.calls if m == method]


@pytest.fixture
def session(monkeypatch):
    _FakeLive.made = []
    ab._live_close()
    targets = [{"id": "T1", "type": "webview"}, {"id": "T2", "type": "webview"}]
    monkeypatch.setattr(ab._cdp, "find_cdp", lambda timeout=1.0: 9333)
    monkeypatch.setattr(ab._cdp, "list_targets", lambda port, timeout=3.0: list(targets))
    monkeypatch.setattr(ab._cdp, "CdpLive", _FakeLive)
    monkeypatch.setattr(ab, "_broadcast_to_ai", lambda item: None)
    with ab._lock:
        ab._state["target_id"] = "T1"
    return targets


def test_session_connects_once_and_replays_the_event_domains(session):
    cs = ab._session()
    assert cs.sent() == ["Page.enable", "Runtime.enable", "Log.enable", "Network.enable"]
    assert cs.tid == "T1" and cs.port == 9333 and cs.on_event is ab._on_evt
    assert ab._session() is cs and ab._session() is cs          # 同一个视图、同一条连接：复用
    assert len(_FakeLive.made) == 1 and cs.sent()[-1] == "Network.enable"


def test_session_rebuilds_after_disconnect_or_a_new_view(session):
    cs = ab._session()
    cs.closed = True                                            # 连接断了
    cs2 = ab._session()
    assert cs2 is not cs and cs2.sent()[:4] == cs.sent()         # 重建后事件域重放一遍
    with ab._lock:
        ab._state["target_id"] = "T2"
    ab._live_close()                                            # 换了视图：旧连接关掉，下次重建
    cs3 = ab._session()
    assert cs3.tid == "T2" and len(_FakeLive.made) == 3


# ---------- 可操作性引擎 ----------

_REAL_PROBE = refs._probe        # _engine 夹具会把它整个换掉；竞态那两条用例要用真的

_OK = {"actionable": True, "x": 1.0, "y": 2.0, "rect": [0, 0, 10, 10]}
_OK2 = {"actionable": True, "x": 1.0, "y": 2.0, "rect": [0, 1, 10, 10]}
_COVERED = {"actionable": False, "reason": "covered", "obstruction": "<div#cover> 遮罩"}


def _engine(monkeypatch, answers):
    """引用表登记一个按钮；每一轮检查的结果取自 answers——给列表就按轮次取（用完重复最后一个），
    给字典就按这一轮的对齐取（模拟「滚到中间被吸顶的头挡住、滚到底下就没事」），给函数就问它
    （参数：对齐、第几轮）；记下每轮的对齐。"""
    clock = _Clock()
    monkeypatch.setattr(refs, "time", clock)
    with refs._lock:
        refs._refs.clear()
        refs._refs["e1"] = {"role": "button", "name": "登录"}
    seen = []

    def probe(cs, kind, align, oid):
        seen.append(align)
        clock.sleep(0.01)                          # 一轮检查本身花的时间
        if callable(answers):
            r = answers(align, len(seen) - 1)
        elif isinstance(answers, dict):
            r = answers.get(align, {"actionable": False, "reason": "unknown"})
        else:
            r = answers[min(len(seen) - 1, len(answers) - 1)]
        return dict(r), oid
    monkeypatch.setattr(refs, "resolve", lambda cs, ref: "O1")
    monkeypatch.setattr(refs, "_probe", probe)
    return seen, clock


_BY_ALIGN = {"center": _COVERED, "end": _OK}       # 滚到视口中间被吸顶的头挡住；滚到底下露出来


def test_act_waits_for_the_position_to_hold_for_two_rounds(monkeypatch):
    seen, clock = _engine(monkeypatch, [_OK])
    done = []
    r = refs.act(None, "e1", "click", lambda x, y, oid: done.append((x, y, oid)))
    assert done == [(1.0, 2.0, "O1")] and r["rect"] == [0, 0, 10, 10]
    assert seen == ["center", "center"] and abs(clock.slept - 0.07) < 1e-6   # 两轮检查 + 一次间隔


def test_act_does_not_touch_a_moving_element_until_it_stops(monkeypatch):
    seen, _clock = _engine(monkeypatch, [_OK, _OK2])          # 第一轮在 A，之后一直在 B
    done = []
    refs.act(None, "e1", "click", lambda x, y, oid: done.append(oid))
    assert done == ["O1"] and len(seen) == 3        # 位置变了一次，重新数两轮


def test_act_acts_at_once_when_position_does_not_matter(monkeypatch):
    """输入类不等位置稳定：能输就动手（一直在动的输入框永远「不稳定」）。"""
    seen, _clock = _engine(monkeypatch, [_OK])
    done = []
    refs.act(None, "e1", "fill", lambda x, y, oid: done.append(oid))
    assert done == ["O1"] and len(seen) == 1


def test_act_keeps_the_alignment_that_made_the_element_clickable(monkeypatch):
    """被吸顶的头挡住：center 对齐连挡三轮 → 换 end；换过去可操作了，下一轮必须还是 end
    （滚回 center 又被挡，永远凑不齐「连续两轮位置相同」）。"""
    seen, _clock = _engine(monkeypatch, _BY_ALIGN)
    done = []
    refs.act(None, "e1", "click", lambda x, y, oid: done.append(oid))
    assert done == ["O1"]
    assert seen == ["center", "center", "center", "end", "end"]


def test_act_tries_every_alignment_before_giving_up(monkeypatch):
    seen, clock = _engine(monkeypatch, [_COVERED])            # 怎么滚都被挡
    with pytest.raises(refs.Timeout) as e:
        refs.act(None, "e1", "click", lambda x, y, oid: None)
    assert seen[:10] == ["center"] * 3 + ["end"] * 3 + ["start"] * 3 + ["nearest"]
    assert set(seen[9:]) == {"nearest"} and clock.slept >= 3.0  # 四种都试过之后停在最后一种接着等到预算尽
    assert "等了 3 秒" in str(e.value)


def test_a_moving_element_does_not_burn_through_the_alignments(monkeypatch):
    """位置一直在变（动画）不算「被挡」：不换滚动对齐，等到预算尽如实说它在动。"""
    seen, _clock = _engine(monkeypatch, lambda align, i: _OK if i % 2 == 0 else _OK2)   # 两个位置来回跳
    with pytest.raises(refs.Timeout, match="一直在动，等不到它停下来"):
        refs.act(None, "e1", "click", lambda x, y, oid: None)
    assert set(seen) == {"center"}


@pytest.mark.parametrize("last, what", [
    (_COVERED, '等了 3 秒，要点的元素 button "登录"的中心一直被别的东西盖着：<div#cover> 遮罩。'
               "别原样重试同一个引用"),
    ({"actionable": False, "reason": "disabled"}, "一直是禁用状态——等它启用（browser_wait）"),
    ({"actionable": False, "reason": "not-stable"}, "一直在动，等不到它停下来"),
    ({"actionable": False, "reason": "outside-viewport"}, "滚不进视野"),
    ({"actionable": False, "reason": "hidden"}, "在页面上看不见"),
    ({"actionable": False, "reason": "not-editable"}, "不是能输入的元素"),
    ({"actionable": False, "reason": "whatever-new"}, "还没准备好（whatever-new）"),
])
def test_act_times_out_with_a_message_that_says_what_was_wrong(monkeypatch, last, what):
    _seen, clock = _engine(monkeypatch, [last])
    with pytest.raises(refs.Timeout) as e:
        refs.act(None, "e1", "click", lambda x, y, oid: None)
    assert what in str(e.value) and "browser_snapshot" in str(e.value)
    assert "等了 3 秒" in str(e.value) and 3.0 <= clock.slept < 3.2


def test_act_reports_a_gone_element_after_a_short_grace_not_the_full_budget(monkeypatch):
    _seen, clock = _engine(monkeypatch, [_OK])
    monkeypatch.setattr(refs, "resolve", lambda cs, ref: (_ for _ in ()).throw(ValueError("gone")))
    monkeypatch.setattr(refs, "_rediscover", lambda cs, ref: None)      # 替身也找不回
    with pytest.raises(refs.Timeout,
                       match='等了 1 秒，要点的元素 button "登录"指向的节点已经不在页面上了'):
        refs.act(None, "e1", "click", lambda x, y, oid: None)
    assert 0.3 < clock.slept < 0.5                   # 文案按实际时长取整（0.35 秒 → 1 秒）


def test_act_rediscovers_a_replaced_node_and_keeps_going(monkeypatch):
    seen, _clock = _engine(monkeypatch, [_OK])
    seen_oid = []

    def probe(cs, kind, align, oid):
        seen_oid.append(oid)
        if len(seen_oid) == 1:
            return {"actionable": False, "reason": "detached"}, None       # 页面把节点换了
        return dict(_OK), oid
    monkeypatch.setattr(refs, "_probe", probe)
    asked = []
    monkeypatch.setattr(refs, "_rediscover", lambda cs, ref: asked.append(ref) or "O2")
    done = []
    refs.act(None, "e1", "click", lambda x, y, oid: done.append(oid))
    assert done == ["O2"] and seen_oid == ["O1", "O2", "O2"] and asked == ["e1"]


def test_act_rejects_an_unknown_ref_or_action_at_once(monkeypatch):
    _seen, clock = _engine(monkeypatch, [_OK])                # 引用表里有 e1
    with pytest.raises(refs.Timeout, match="e9 不在最近一份快照里"):
        refs.act(None, "e9", "click", lambda x, y, oid: None)
    with pytest.raises(ValueError, match="没有这种动作：teleport"):
        refs.act(None, "e1", "teleport", lambda x, y, oid: None)
    assert clock.slept == 0                         # 两种都是立刻报，不占预算


_STALE = 'CDP 错误: {"code": -32000, "message": "No node with given id found"}'


def test_a_stale_handle_is_a_race_not_a_crash(monkeypatch):
    """节点句柄失效（页面整页跳转过、刷新过）时这一轮检查抛的是协议层的竞态错误：算节点不在了
    （detached、句柄清空），由 act 按角色加名字重找；新页面里找不回，过不了宽限就报「节点已经
    不在页面上了」。这条路上原先写了个没定义的名字，AI 看到的是「操作失败：NameError」。"""
    _seen, clock = _engine(monkeypatch, [_OK])

    def call(cs, oid, fn, args=()):
        raise cdp.CdpError(_STALE, code="expr")
    monkeypatch.setattr(refs, "call", call)                     # 走真的 _probe：这一轮检查抛竞态
    monkeypatch.setattr(refs, "_probe", _REAL_PROBE)
    monkeypatch.setattr(refs, "_rediscover", lambda cs, ref: None)      # 新页面里找不回同名节点
    with pytest.raises(refs.Timeout, match="指向的节点已经不在页面上了"):
        refs.act(None, "e1", "click", lambda x, y, oid: None)
    assert 0.3 < clock.slept < 0.5                   # 宽限之后就报，不等满预算


def test_an_exception_thrown_by_the_page_function_is_not_a_race(monkeypatch):
    """页面函数自己抛的异常（页面脚本报一句「… not found」）不是竞态：原样往上抛，不当成节点
    不在了去重找。对照：协议层的同一句话才算竞态。"""
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): (_ for _ in ()).throw(
        refs.PageError("页面里的脚本出错了：Error: user not found")))
    with pytest.raises(refs.PageError, match="user not found"):
        _REAL_PROBE(None, "click", "center", "O1")
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): (_ for _ in ()).throw(
        cdp.CdpError(_STALE, code="expr")))
    assert _REAL_PROBE(None, "click", "center", "O1") == ({"actionable": False, "reason": "detached"}, None)


# ---------- 动作端点 ----------

@pytest.fixture
def ops(monkeypatch):
    ab._live_close()
    monkeypatch.setattr(ab, "time", _Clock())
    monkeypatch.setattr(refs, "time", _Clock())
    monkeypatch.setattr(ab, "_broadcast_to_ai", lambda item: None)
    ab._live["last_ref"] = ""
    with refs._lock:
        refs._refs.clear()
        refs._refs.update({"e1": {"role": "button", "name": "登录"},
                           "e2": {"role": "textbox", "name": "账号"},
                           "e3": {"role": "checkbox", "name": "记住我"}})
    return _FakeLive(1, "T1")


def _call(cs, fn, **body):
    """直接调端点函数本体；_op 包装里的「异常转 {ok:False, err}」按同样的口径在这里代劳。"""
    try:
        return dict({"ok": True}, **(fn.__wrapped__(cs, body) or {}))
    except (ab.AiBrowserError, ab._cdp.DevtoolsError) as e:
        return {"ok": False, "err": str(e)}
    except ValueError as e:
        if isinstance(e, refs.PageError):
            return {"ok": False, "err": str(e)}
        return {"ok": False, "err": "参数错误：%s" % e}


def _engine_ready(monkeypatch, at):
    """引擎一律「立刻能操作」，坐标取 at(ref)。"""
    def act(cs, ref, kind, perform):
        x, y = at(ref)
        perform(x, y, "O-" + ref)
        return dict(_OK, x=x, y=y)
    monkeypatch.setattr(refs, "act", act)


def _keys_focused(monkeypatch):
    monkeypatch.setattr(refs, "has_key_focus", lambda cs: True)


def test_click_needs_a_ref_or_coordinates_and_sends_three_events(ops, monkeypatch):
    cs = ops
    r = _call(cs, ab._click, ref=" ")
    assert r["ok"] is False and "x" in r["err"]
    r = _call(cs, ab._click, x=3, y=4)
    assert r["ok"] and r["label"] == "(3, 4)" and "已点击 (3, 4)" in r["text"]
    assert [p["type"] for p in cs.events("Input.dispatchMouseEvent")] == [
        "mouseMoved", "mousePressed", "mouseReleased"]
    assert all((p["x"], p["y"]) == (3.0, 4.0) for p in cs.events("Input.dispatchMouseEvent"))
    cs.calls.clear()
    r = _call(cs, ab._click, x=3, y=4, button="right", double=True)
    ev = cs.events("Input.dispatchMouseEvent")
    assert r["ok"] and ev[1]["button"] == "right" and ev[1]["clickCount"] == 2


def test_click_by_ref_goes_through_the_engine(ops, monkeypatch):
    _engine_ready(monkeypatch, lambda ref: (9.0, 8.0))
    r = _call(ops, ab._click, ref="e1")
    assert r["ok"] and r["label"] == 'button "登录"' and (r["x"], r["y"]) == (9, 8)
    ev = ops.events("Input.dispatchMouseEvent")
    assert [p["type"] for p in ev] == ["mouseMoved", "mousePressed", "mouseReleased"]
    assert all((p["x"], p["y"]) == (9.0, 8.0) for p in ev)
    assert ab._live["last_ref"] == "e1"


def test_click_turns_an_engine_timeout_into_an_error(ops, monkeypatch):
    def never(cs, ref, kind, perform):
        raise refs.Timeout('等了 3 秒，要点的元素 button "登录"一直是禁用状态')
    monkeypatch.setattr(refs, "act", never)
    r = _call(ops, ab._click, ref="e1")
    assert r["ok"] is False and "一直是禁用状态" in r["err"]
    assert ops.events("Input.dispatchMouseEvent") == []        # 没等到能点：一下都没发


def test_type_requires_text_and_clears_before_typing_into_a_ref(ops, monkeypatch):
    cs = ops
    _engine_ready(monkeypatch, lambda ref: (1.0, 1.0))
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): True)      # 聚焦成功
    _keys_focused(monkeypatch)
    assert _call(cs, ab._type, text="")["ok"] is False
    assert _call(cs, ab._type, text=0)["ok"] is False and "text 不能为空" in _call(cs, ab._type)["err"]
    assert _call(cs, ab._type, text="   ")["ok"] is True                     # 纯空格也是文字
    cs.calls.clear()
    r = _call(cs, ab._type, text="a\nb", ref="e2")
    assert r["ok"] and r["label"] == 'textbox "账号"' and "已向 textbox \"账号\" 输入：a" in r["text"]
    assert [p["text"] for p in cs.events("Input.insertText")] == ["a", "b"]   # 整段落盘，换行处不塞文本
    down = [p["key"] for p in cs.events("Input.dispatchKeyEvent") if p["type"] != "keyUp"]
    assert down == ["a", "Delete", "Enter"]          # 清空（全选 + 删除），换行处一个回车
    enter = [p for p in cs.events("Input.dispatchKeyEvent") if p["key"] == "Enter"][0]
    assert enter["text"] == "\r"                     # 回车带文本才插得进换行


def test_type_can_keep_the_old_content_and_add_enter(ops, monkeypatch):
    _engine_ready(monkeypatch, lambda ref: (1.0, 1.0))
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): True)
    _keys_focused(monkeypatch)
    r = _call(ops, ab._type, text="你好", ref="e2", clear=False, enter=True)
    assert r["ok"] and "（回车确认）" in r["text"]
    assert [p["key"] for p in ops.events("Input.dispatchKeyEvent")] == ["Enter", "Enter"]   # 只多了末尾那个回车
    assert [p["text"] for p in ops.events("Input.insertText")] == ["你好"]


def test_select_reports_a_missing_option_or_not_a_dropdown(ops, monkeypatch):
    _engine_ready(monkeypatch, lambda ref: (1.0, 1.0))
    assert _call(ops, ab._select, ref="e1")["ok"] is False            # value / label 都没给
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): {
        "ok": False, "why": "noopt", "opts": "a=甲 | b=乙"})
    r = _call(ops, ab._select, ref="e1", value="z")
    assert r["ok"] is False and "下拉框里没有这一项。它有这些选项：a=甲 | b=乙" in r["err"]
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): {"ok": False, "why": "notselect"})
    r = _call(ops, ab._select, ref="e1", value="a")
    assert r["ok"] is False and "引用 e1 指向的不是下拉框" in r["err"]
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): {"ok": True, "value": "b", "text": "乙"})
    r = _call(ops, ab._select, ref="e1", label=" 乙 ")
    assert r["ok"] and r["value"] == "b" and '已在 button "登录" 里选中：乙' in r["text"]


@pytest.mark.parametrize("before, after, want, ok, what", [
    (False, True, True, True, '已勾选 checkbox "记住我"'),
    (True, False, False, True, '已取消勾选 checkbox "记住我"'),
    (False, False, True, False, "点了 checkbox \"记住我\"，但它现在不是勾选状态（要的是勾上）"),
    (True, True, False, False, "点了 checkbox \"记住我\"，但它现在是勾选状态（要的是不勾）"),
])
def test_check_reads_the_state_back_and_never_reports_a_false_success(
        ops, monkeypatch, before, after, want, ok, what):
    _engine_ready(monkeypatch, lambda ref: (1.0, 1.0))
    answers = iter([before, after])               # 点之前一回、点之后一回
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): next(answers))
    r = _call(ops, ab._check, ref="e3", checked=want)
    assert r["ok"] is ok and what in (r.get("text", "") + r.get("err", ""))
    assert len(ops.events("Input.dispatchMouseEvent")) == 3        # 真的点了一下（没变过去也不瞒着）


@pytest.mark.parametrize("want, text", [(True, 'checkbox "记住我" 已经是勾选'),
                                        (False, 'checkbox "记住我" 已经是未勾选')])
def test_check_does_not_click_when_it_is_already_in_that_state(ops, monkeypatch, want, text):
    _engine_ready(monkeypatch, lambda ref: (1.0, 1.0))
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): want)
    r = _call(ops, ab._check, ref="e3", checked=want)
    assert r["ok"] and r["text"] == text and ops.events("Input.dispatchMouseEvent") == []


def test_drag_presses_moves_in_steps_and_releases_at_the_target(ops, monkeypatch):
    assert _call(ops, ab._drag, to_x=1, to_y=2)["ok"] is False         # 缺起点
    _engine_ready(monkeypatch, lambda ref: (5.0, 6.0) if ref == "e1" else (105.0, 206.0))
    r = _call(ops, ab._drag, ref="e1", to_ref="e2")
    assert r["ok"] and r["text"] == "已从 (5, 6) 拖到 (105, 206)"
    ev = ops.events("Input.dispatchMouseEvent")
    assert [p["type"] for p in ev] == ["mouseMoved", "mousePressed"] + ["mouseMoved"] * 5 + ["mouseReleased"]
    assert (ev[1]["x"], ev[1]["y"]) == (5.0, 6.0) and (ev[-1]["x"], ev[-1]["y"]) == (105.0, 206.0)
    assert [round(p["x"]) for p in ev[2:7]] == [25, 45, 65, 85, 105]     # 分五步走过去
    assert all(p["buttons"] == 1 for p in ev[2:7])                       # 沿途按着左键
    ops.calls.clear()
    r = _call(ops, ab._drag, ref="e1", to_x=7.5, to_y=8.5)
    assert r["ok"] and ops.events("Input.dispatchMouseEvent")[-1]["x"] == 7.5


def test_press_with_a_ref_focuses_it_and_refuses_if_focus_was_stolen(ops, monkeypatch):
    _engine_ready(monkeypatch, lambda ref: (1.0, 1.0))
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): {
        refs.FOCUS_FN: True, refs.FOCUS_OWNER_FN: {"ok": False, "why": "被 <div> 弹层 抢走了"}}[fn])
    _keys_focused(monkeypatch)
    r = _call(ops, ab._press, key="Enter", ref="e2")
    assert r["ok"] is False and "按键没发出去：焦点被 <div> 弹层 抢走了" in r["err"]
    assert ops.events("Input.dispatchKeyEvent") == []                   # 主键没发
    monkeypatch.setattr(refs, "call", lambda cs, oid, fn, args=(): {
        refs.FOCUS_FN: True, refs.FOCUS_OWNER_FN: {"ok": True}}[fn])
    r = _call(ops, ab._press, key="Enter", ref="e2")
    assert r["ok"] and r["text"] == '已按键 Enter（在 textbox "账号" 上）'
    assert [p["type"] for p in ops.events("Input.dispatchKeyEvent")] == ["keyDown", "keyUp"]
    assert _call(ops, ab._press, key="  ")["ok"] is False                # 空白不是按键名


def test_scroll_by_ref_or_by_pixels(ops, monkeypatch):
    _engine_ready(monkeypatch, lambda ref: (1.0, 1.0))
    assert _call(ops, ab._scroll, ref="e1")["text"] == '已把 button "登录" 滚进视野'
    assert _call(ops, ab._scroll, dx="a", dy=1)["ok"] is False
    ops.eval.update({"innerWidth": 1280, "innerHeight": 720})
    r = _call(ops, ab._scroll, dx=10.5, dy=20)                           # 没给落点：视口中心
    assert r["text"] == "已滚动（横向 10、纵向 20 像素）"
    assert ops.events("Input.dispatchMouseEvent")[-1] == {
        "type": "mouseWheel", "x": 640.0, "y": 360.0, "deltaX": 10.5, "deltaY": 20.0}
    _call(ops, ab._scroll)                                               # 什么都没给：向下滚一屏
    assert ops.events("Input.dispatchMouseEvent")[-1]["deltaY"] == 600.0
    _call(ops, ab._scroll, dx=0, dy=0, x=5, y=6)
    assert ops.events("Input.dispatchMouseEvent")[-1]["x"] == 5.0


def test_hover_by_ref_or_coordinates(ops, monkeypatch):
    _engine_ready(monkeypatch, lambda ref: (9.0, 8.0))
    r = _call(ops, ab._hover, ref="e1")
    assert r["ok"] and r["text"] == '已悬停 button "登录"'
    assert ops.events("Input.dispatchMouseEvent") == [{"type": "mouseMoved", "x": 9.0, "y": 8.0}]
    r = _call(ops, ab._hover, x=1, y=2)
    assert r["ok"] and r["label"] == "(1, 2)" and ops.events("Input.dispatchMouseEvent")[-1]["x"] == 1.0
    assert _call(ops, ab._hover)["ok"] is False


# ---------- 批量执行 ----------

def test_run_walks_the_steps_and_stops_at_the_first_failure(ops, monkeypatch):
    seen = []

    def ok(cs, d):
        seen.append(d.get("op"))
        return {"text": "ok:" + d["op"]}

    def boom(cs, d):
        seen.append("boom")
        raise ab.AiBrowserError("页面炸了")
    monkeypatch.setattr(ab, "_RUN_OPS", {"a": ok, "b": boom, "c": ok})
    r = _call(ops, ab._run, steps=[{"op": "a"}, {"op": "c"}])
    assert r == {"ok": True, "steps": [{"op": "a", "text": "ok:a"}, {"op": "c", "text": "ok:c"}]}
    r = _call(ops, ab._run, steps=[{"op": "a"}, {"op": "b"}, {"op": "c"}])
    assert r["failed"] == 2 and r["err"] == "第 2 步（b）失败：页面炸了"
    assert r["steps"] == [{"op": "a", "text": "ok:a"}]
    assert seen == ["a", "c", "a", "boom"]            # 失败之后的那步没跑


def test_run_brings_back_the_finished_steps_even_when_a_step_blows_up(ops, monkeypatch):
    """某一步抛了没料到的异常：照样停下、带回已完成步骤的结果和这一步的报错——「某步失败就停，
    带回已完成的结果」对意外异常也一样成立，不能把前面的步骤白做了还看不到。"""
    ran = []

    def boom(cs, d):
        ran.append("boom")
        raise NameError("name 'reason' is not defined")
    monkeypatch.setattr(ab, "_RUN_OPS", {"a": lambda cs, d: {"text": "ok:a"}, "b": boom, "c": lambda cs, d: {}})
    r = ab._run.__wrapped__(ops, {"steps": [{"op": "a"}, {"op": "b"}, {"op": "c"}]})
    assert r["failed"] == 2 and r["steps"] == [{"op": "a", "text": "ok:a"}], r
    assert "第 2 步（b）失败" in r["err"] and "NameError" in r["err"], r
    assert ran == ["boom"]                            # 失败之后的那步没跑


def test_run_stops_when_the_time_budget_runs_out(ops, monkeypatch):
    """一次批量执行总时长有上限：每步开始前看剩余预算，用完就停在那一步、带回已完成的结果；
    带等待的步骤等的不许比剩余还久。调用方的 HTTP 超时有限，放任它跑下去就成了「调用方
    先放弃报失败、这边接着把剩下的步骤做完」。"""
    seen = []

    def navigate(cs, d):              # 一步导航花掉它被给的时长
        seen.append(d.get("timeout"))
        ab.time.sleep(d["timeout"])
        return {"text": "ok"}
    monkeypatch.setattr(ab, "_RUN_OPS", {"navigate": navigate, "snapshot": lambda cs, d: {"text": "ok"}})
    steps = [{"op": "navigate", "timeout": 50} for _ in range(5)] + [{"op": "navigate"}, {"op": "snapshot"}]
    r = _call(ops, ab._run, steps=steps)
    # 前四步各等 50 秒；第五步只剩 40 秒，被压到 40；第六步预算已尽：没做；第七步在它之后，更没跑
    assert r["ok"] and r["failed"] == 6 and "时间预算" in r["err"], r
    assert [s["op"] for s in r["steps"]] == ["navigate"] * 5 and seen == [50.0, 50.0, 50.0, 50.0, 40.0], (r, seen)
    st = {"op": "navigate"}                         # 没给时长：默认 10 秒，剩余只有 5 秒 → 压到 5
    ab._cap_step_wait("navigate", st, 5.0)
    assert st == {"op": "navigate", "timeout": 5.0}
    st = {"op": "navigate", "timeout": 0.2}         # 给得太小：抬到这一步自己的下限
    ab._cap_step_wait("navigate", st, 100.0)
    assert st["timeout"] == 1.0
    st = {"op": "navigate", "timeout": "abc"}      # 给错了的不动，交给那一步自己去报
    ab._cap_step_wait("navigate", st, 100.0)
    assert st == {"op": "navigate", "timeout": "abc"}
    st = {"op": "network", "seconds": 300}         # 看最近几秒的历史，不占时间：不压
    ab._cap_step_wait("network", st, 0.5)
    assert st == {"op": "network", "seconds": 300}
    st = {"op": "click"}                           # 不带等待的步：不动
    ab._cap_step_wait("click", st, 0.5)
    assert st == {"op": "click"}

def test_the_tool_description_lists_only_actions_run_accepts():
    """工具描述里教的动作名 run 都认——少教不误导，教错了模型照着写就失败。"""
    desc = next(t["description"] for t in mcp._TOOLS if t["name"] == "browser_run")
    taught = set(re.findall(r"([\w]+)\(", desc))
    assert taught and taught <= set(ab._RUN_OPS), taught - set(ab._RUN_OPS)
    assert {"back", "forward", "reload", "navigate", "snapshot", "click"} <= taught


@pytest.mark.parametrize("steps, what", [
    ([], "非空的数组"), (None, "非空的数组"), ("x", "非空的数组"),
    ([{"op": "nope"}], "第 1 步没有这种动作：nope"),
    ([{}], "第 1 步没有这种动作：（没给 op）"),
    ([1], "第 1 步不是对象"), ([{"op": "a"}, 2], "第 2 步不是对象"),
    ([{}] * 21, "一次最多 20 步（给了 21 步）"),
])
def test_run_rejects_bad_steps(ops, monkeypatch, steps, what):
    ran = []
    monkeypatch.setattr(ab, "_RUN_OPS", {"a": lambda cs, d: ran.append(d) or {"text": "ok"}})
    r = _call(ops, ab._run, steps=steps)
    assert r["ok"] is False and what in r["err"], r
    assert len(ran) == (1 if steps and isinstance(steps, list) and steps[0] == {"op": "a"} else 0)


def test_run_can_call_every_operation_the_tool_table_exposes(ops):
    """run 的步骤名就是工具名去掉 browser_ 前缀：两边对得上，模型照工具表写步骤就行。"""
    names = {t["name"][len("browser_"):] for t in mcp._TOOLS if t["name"].startswith("browser_")}
    assert set(ab._RUN_OPS) <= names
    assert {"click", "type", "snapshot", "navigate", "wait", "check", "drag", "select", "press"} <= set(ab._RUN_OPS)


# ---------- 键盘焦点 ----------

def test_keys_are_not_sent_until_the_page_really_has_keyboard_focus(ops, monkeypatch):
    answers = iter([False, True])                    # 探针第一次没收到，聚焦点击之后收到了
    monkeypatch.setattr(refs, "has_key_focus", lambda c: next(answers))
    monkeypatch.setattr(refs, "editable_of", lambda c, oids: "O2")
    monkeypatch.setattr(refs, "call", lambda c, oid, fn, args=(): {"x": 7.0, "y": 8.0})
    ab._key(ops, "Enter")
    ev = ops.events("Input.dispatchMouseEvent")
    assert len(ev) == 3 and all((p["x"], p["y"]) == (7.0, 8.0) for p in ev)   # 先点了一下能输入的元素
    assert [p["type"] for p in ops.events("Input.dispatchKeyEvent")] == ["keyDown", "keyUp"]


def test_no_key_is_sent_when_the_page_cannot_get_keyboard_focus(ops, monkeypatch):
    monkeypatch.setattr(refs, "has_key_focus", lambda c: False)
    monkeypatch.setattr(refs, "editable_of", lambda c, oids: None)
    with pytest.raises(ab.AiBrowserError, match="拿不到键盘焦点"):
        ab._key(ops, "Enter")
    assert ops.events("Input.dispatchKeyEvent") == [] and ops.events("Input.dispatchMouseEvent") == []


def test_an_unfocusable_page_gets_one_click_on_an_editable_element_and_no_more(ops, monkeypatch):
    """页面上有能输入的元素但点了也拿不到焦点：只点那一下，然后如实报错。"""
    monkeypatch.setattr(refs, "has_key_focus", lambda c: False)
    monkeypatch.setattr(refs, "editable_of", lambda c, oids: "O9")
    monkeypatch.setattr(refs, "call", lambda c, oid, fn, args=(): {"x": 1.0, "y": 2.0})
    with pytest.raises(ab.AiBrowserError, match="先用 browser_click"):
        ab._key(ops, "a")
    assert len(ops.events("Input.dispatchMouseEvent")) == 3
    assert ops.events("Input.dispatchKeyEvent") == []


# ---------- 退役守卫 ----------

_RETIRED = {
    "ai_browser.py": (r"time\.sleep\(0\.[23]\d*\)", r"\bselector\b", r"_locate", r"_listener_",
                      r"_wait_listen", r"getFullAXTree", r"_ELEM_JS", r"_DOM_JS"),
    "ai_browser_refs.py": (r"getFullAXTree", r"Accessibility\."),
    "mcp_server.py": (r"browser_dom", r"devtools_dom"),
}
_MODULES = {"ai_browser.py": ab, "ai_browser_refs.py": refs, "mcp_server.py": mcp}


def _retired_hits(name, src):
    return [p for p in _RETIRED[name] if re.search(p, src)]


def test_the_old_operation_layer_is_gone():
    """旧操作层不许回潮：按选择器定位、点击前的固定睡眠、监听线程、可访问性树、dom 工具。"""
    for name in _RETIRED:
        assert _retired_hits(name, _read(_MODULES[name])) == [], name


@pytest.mark.parametrize("name, bad", [
    ("ai_browser.py", "    time.sleep(0.3)"),
    ("ai_browser.py", "time.sleep(0.25)"),
    ("ai_browser.py", 'sel = d.get("selector")'),
    ("ai_browser.py", "def _locate(cs, d):"),
    ("ai_browser.py", "def _listener_loop():"),
    ("ai_browser.py", "_wait_listen()"),
    ("ai_browser.py", "cs.send('Accessibility.getFullAXTree')"),
    ("ai_browser.py", "_ELEM_JS = 1"),
    ("ai_browser.py", "_DOM_JS = 1"),
    ("ai_browser_refs.py", "getFullAXTree"),
    ("ai_browser_refs.py", "Accessibility.getFullAXTree"),
    ("mcp_server.py", '"name": "browser_dom"'),
    ("mcp_server.py", "def tool_devtools_dom(u, args):"),
])
def test_retired_guard_recognises_the_old_writing(name, bad):
    """自检：每个模式对已知的旧写法会报——否则上面那条的空结果不算数。"""
    assert _retired_hits(name, bad) and not _retired_hits(name, "    pass\n")


def test_clicks_are_driven_by_the_engine_not_by_sleeping():
    src = _read(ab)
    between = src.split("def _mouse(")[1].split("def _key(")[0]
    assert "time.sleep(" not in between
    # 逐字路径的间隔是演示用的（让人看见打字过程），不是等页面；整段输入一处间隔都没有
    slow = src.split("def _type_text(")[1].split("def _navigate(")[0]
    assert "sleep(1.0 / cps)" in slow and "sleep" not in src.split("def _insert_text(")[1].split("def _type_text(")[0]


# ---------- 会话接口 ----------

def _session_calls(src):
    """操作层对会话（参数名 cs）调用的方法名：直接调的，与经 getattr(cs, "名字", …) 取出来再调的。"""
    return set(re.findall(r"\bcs\.([A-Za-z_]\w*)\s*\(", src)) | set(
        re.findall(r"""\bgetattr\(\s*cs\s*,\s*["']([A-Za-z_]\w*)["']""", src))


def test_the_operation_layer_only_calls_what_the_live_session_has():
    """操作层拿到的会话是常驻会话 CdpLive（ab._session）：它对会话调用的每个方法，真实类上
    都得有。替身比真实类多出方法（旧一次性会话的接口）时，单测照样绿、真机上一调就报
    AttributeError——这条拿真实类的属性表对源码，不经过替身。"""
    used = _session_calls(_read(ab))
    assert {"send", "fire"} <= used, "没扫到会话调用：正则与源码脱节了"
    assert sorted(n for n in used if not hasattr(cdp.CdpLive, n)) == []


def test_session_call_guard_recognises_a_missing_method():
    """自检：一次性会话独有的方法（真实 CdpLive 没有）会被上面那条认出来，两种写法都认。"""
    assert _session_calls("def f(cs):\n    cs.wait_event('Page.loadEventFired', timeout=1)\n") == {"wait_event"}
    assert _session_calls('fire = getattr(cs, "wait_event", None)') == {"wait_event"}
    assert "fire" in _session_calls(_read(ab))            # _drag 就是这样取 fire 的
    assert not hasattr(cdp.CdpLive, "wait_event")
    assert hasattr(cdp.CdpLive, "send") and hasattr(cdp.CdpLive, "fire") and hasattr(cdp.CdpLive, "closed")
