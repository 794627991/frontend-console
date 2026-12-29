# -*- coding: utf-8 -*-
"""超窗救援（/rescue）的判据（routes._rescue_zcode）。

换基座之前救援是改写转写：保留首回合与最近回合、丢中部最大的那个回合直到回到安全余量——那一套
裁剪算法（_rescue_plan）连同它的用例一起删了。现在全量历史都在基座的会话库里、基座自己会压缩，
救援就是请基座压缩上下文（session/compact），不裁任何东西。这里不起进程：会话与基座客户端用替身，
直打那个函数。路由一级（/rescue 接口、旧会话先迁移再救援）在 tests/test_zcode_session.py。
钉住：
  · 忙着的时候不救；用量还不到窗口的一定比例不救（门是 _RESCUE_RATIO）——都不去碰基座
  · 救：请基座压缩（带的是这条会话的号）；实报读数与实报窗口作废、记下「上下文换过」的时刻——
    不等压缩开始的状态帧，那之间读数还是压缩前的，超窗预警会照旧响
  · 基座说压缩已在进行、或者不肯压缩：分别照实回；没开始压缩就不动读数
  · 用量或窗口拿不到：门不生效，照请
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import routes as R  # noqa: E402
from src.harness import session as sm  # noqa: E402
from src.harness import zcode_proto as zp  # noqa: E402

SESS = "sess_rescue_me_0001"
WINDOW = 200000


class _Base:
    """基座客户端的替身：记下调用；剧本给 session/compact 的结果（或抛）。"""

    def __init__(self, compact=None):
        self.calls, self.compact = [], compact or {"compact": {"state": "accepted"}}

    def call(self, method, params=None, timeout=None):
        self.calls.append((method, params))
        if isinstance(self.compact, Exception):
            raise self.compact
        return self.compact


def _session(base=None, used=150000, busy=False, window=WINDOW, monkeypatch=None):
    """一条基座会话的替身：读数走给定值；invalidate_ctx_usage / _note_context_reset 记下被调过。"""
    s = types.SimpleNamespace(busy=busy, session_id=SESS, _zc=base if base is not None else _Base(),
                              touched=[], reset_at=0)
    s.invalidate_ctx_usage = lambda: s.touched.append("invalidate")
    s._note_context_reset = lambda: (s.touched.append("reset"), setattr(s, "reset_at", 1))
    if monkeypatch is not None:
        monkeypatch.setattr(sm, "_session_ctx_used", lambda _s: (used, window, False))
        monkeypatch.setattr(sm, "_session_ctx_window", lambda _s: window)
    return s


def test_rescue_asks_the_base_to_compact_and_invalidates_the_reading(monkeypatch):
    s = _session(used=int(WINDOW * 0.7), monkeypatch=monkeypatch)
    res, err = R._rescue_zcode(s)
    assert err is None and res["ok"] is True
    assert s._zc.calls == [("session/compact", {"sessionId": SESS})], "请基座压缩这条会话"
    assert s.touched == ["invalidate", "reset"] and s.reset_at == 1, "读数作废、记下上下文换过的时刻"
    assert (res["used"], res["window"], res["compact"]) == (int(WINDOW * 0.7), WINDOW, "accepted")
    assert "已请基座压缩上下文" in res["msg"] and "压缩前 70%" in res["msg"]


def test_rescue_is_refused_while_busy_or_under_the_threshold_without_touching_the_base(monkeypatch):
    s = _session(used=int(WINDOW * 0.7), busy=True, monkeypatch=monkeypatch)
    assert R._rescue_zcode(s) == (None, "AI 正在回复，结束后再救援")
    assert s._zc.calls == [] and s.touched == []
    s = _session(used=int(WINDOW * 0.61), monkeypatch=monkeypatch)
    res = R._rescue_zcode(s)
    assert res[0] is None and "当前用量 61%" in res[1] and s._zc.calls == [] and s.touched == []
    s = _session(used=1, monkeypatch=monkeypatch)
    assert "还不到需要救援" in R._rescue_zcode(s)[1], "没超窗的不救"
    s = _session(used=int(WINDOW * R._RESCUE_RATIO), monkeypatch=monkeypatch)       # 正好压线
    assert R._rescue_zcode(s)[1] is None, "到了门就救"


def test_rescue_reports_a_running_compaction_and_a_refusal(monkeypatch):
    s = _session(_Base({"compact": {"state": "already_running"}}), used=WINDOW, monkeypatch=monkeypatch)
    res, err = R._rescue_zcode(s)
    assert err is None and res["compact"] == "already_running" and "压缩已在进行中" in res["msg"]
    assert s.touched == ["invalidate", "reset"], "压缩在跑：读数同样先清"
    boom = zp.ZcodeProtoError(-32000, "Cannot compact while a prompt is running", method="session/compact")
    s = _session(_Base(boom), used=WINDOW, monkeypatch=monkeypatch)
    res, err = R._rescue_zcode(s)
    assert res is None and "基座没有开始压缩" in err and "Cannot compact" in err
    assert s.touched == [], "没开始压缩：读数不动"
    s._zc = None
    assert R._rescue_zcode(s) == (None, "会话进程不在")


def test_rescue_asks_anyway_when_the_reading_or_the_window_is_unknown(monkeypatch):
    """门要同时知道用量和窗口才量得出：拿不到就照请（宁可多压一次，不卡在超窗上）。"""
    for used, window in ((0, WINDOW), (WINDOW, 0)):
        s = _session(used=used, window=window, monkeypatch=monkeypatch)
        res, err = R._rescue_zcode(s)
        assert err is None and res["ok"] is True and (res["used"], res["window"]) == (used, window), (used, window)
        assert s._zc.calls == [("session/compact", {"sessionId": SESS})]
    monkeypatch.setattr(sm, "_session_ctx_used", lambda _s: (_ for _ in ()).throw(RuntimeError("读不到")))

    def _no_window(_s):
        raise RuntimeError("读不到")
    monkeypatch.setattr(sm, "_session_ctx_window", _no_window)
    s = types.SimpleNamespace(busy=False, session_id=SESS, _zc=_Base(), invalidate_ctx_usage=lambda: None,
                              _note_context_reset=lambda: None)
    res, err = R._rescue_zcode(s)
    assert err is None and (res["used"], res["window"]) == (0, 0) and res["ok"] is True


def test_ensure_zcode_tells_a_session_whose_history_is_not_in_the_base_yet():
    """会话还没归基座管（历史还在旧转写里、没带过去）：/rescue 路由先把它带完再说（见
    tests/test_zcode_session.py 的 test_rescue_on_an_old_session_migrates_it_first…）；带不成就回那一句。"""
    s = types.SimpleNamespace(alive=True, engine="claude", revive_error=None)
    ok, err = R._ensure_zcode(s)
    assert ok is False and "还没迁进基座" in err and "发一条消息会再试一次" in err
    zcode = types.SimpleNamespace(alive=True, engine="zcode")
    assert R._ensure_zcode(zcode) == (True, None)
    dead = types.SimpleNamespace(alive=False, engine="zcode", revive_error="基座起不来")
    dead.revive_if_dead = lambda: False
    assert R._ensure_zcode(dead) == (False, "会话进程拉不起来：基座起不来")
    gone = types.SimpleNamespace(alive=False, engine="zcode")
    gone.revive_if_dead = lambda: False
    assert R._ensure_zcode(gone) == (False, "会话进程拉不起来")
    boom = types.SimpleNamespace(alive=False, engine="zcode")

    def _raise():
        raise RuntimeError("炸了")
    boom.revive_if_dead = _raise
    assert R._ensure_zcode(boom) == (False, "会话进程拉不起来：炸了")
