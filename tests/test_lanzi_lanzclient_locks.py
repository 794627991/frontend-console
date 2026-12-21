# -*- coding: utf-8 -*-
"""LanzClient 状态短锁与 worker 会话交接（给 lanz-v3 网页模型桥接复用 Cookie）。

覆盖：
  · login() 持长锁做慢网络 IO 时，另一线程的 cookie_header() / logged_in 不阻塞、
    立即返回「未登录」空串（不把登录 IO 关在 cookie_header 要拿的锁里）
  · 3001 会话过期清 _logged_in → cookie_header() 空串
  · 未登录（_logged_in=False）不吐 Cookie
  · worker 换凭据 / 强制重登立即清 _cur_client → 桥接拿不到旧账号 Cookie
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.lanzi import quota as L  # noqa: E402
from src.lanzi import worker as P  # noqa: E402


class _Cookie:
    def __init__(self, name, value):
        self.name, self.value = name, value


class _FakeJar:
    """最简 jar：可迭代出带 name/value 的 cookie。"""

    def __init__(self, items):
        self._items = list(items)

    def __iter__(self):
        return iter(self._items)


def _client_with_jar(jar, logged=True):
    c = L.LanzClient("u", "p")
    c._jar = jar
    c._logged_in = logged
    return c


def test_cookie_header_blocked_login_does_not_wait_for_network_io():
    """login(force=True) 持 _lock 做慢 IO 时，cookie_header() 立刻返回空串。"""
    c = L.LanzClient("u", "p")
    c._logged_in = True
    c._jar = _FakeJar([_Cookie("sid", "old")])
    entered = threading.Event()
    release = threading.Event()

    def slow_fetch(url, data=None, extra_headers=None):
        entered.set()
        release.wait(5)
        raise L.LanzNetworkError("stop")

    # 模拟 _fetch_text 慢 IO（login 内第一个调用）
    c._fetch_text = slow_fetch
    t = threading.Thread(target=lambda: _swallow(c.login, force=True), daemon=True)
    t.start()
    assert entered.wait(3), "login 没有进入慢 IO"
    try:
        t0 = time.time()
        hdr = c.cookie_header()
        dt = time.time() - t0
        assert dt < 0.5, "cookie_header 等锁了 %.2fs" % dt
        assert hdr == ""
        assert c.logged_in is False
    finally:
        release.set()
        t.join(3)


def _swallow(fn, **kw):
    try:
        fn(**kw)
    except Exception:
        pass


def test_cookie_header_reflects_logged_in_and_session_expiry():
    c = _client_with_jar(_FakeJar([_Cookie("a", "1"), _Cookie("b", "2")]), logged=False)
    assert c.cookie_header() == ""
    c._logged_in = True
    assert c.cookie_header() == "a=1; b=2"
    # 3001 会话过期：_request 清 _logged_in（需一个最小 opener 替身）
    class _Resp:
        def read(self):
            return b'{"code":3001,"msg":"expired"}'
        def close(self):
            pass
    c._opener = type("O", (), {"open": lambda self, req, timeout=None: _Resp()})()
    try:
        c._request("/dashboard")
    except L.LanzSessionExpired:
        pass
    assert c.logged_in is False
    assert c.cookie_header() == ""


class _OldClient:
    def cookie_header(self):
        return "sid=OLD"


def _mk_worker():
    w = P.LanzQuotaWorker.__new__(P.LanzQuotaWorker)
    w._lock = threading.Lock()
    w._cred = ("uA", "pA")
    w._auto = True
    w._auto_relogin = True
    w._locked = False
    w._login_err = ""
    w._login_failed = False
    w._cred_epoch = 0
    w._cur_cred_epoch = 0
    w._refresh_req = False
    w._stop = threading.Event()
    w._wake = threading.Event()
    w._cur_client = _OldClient()
    w._events = []
    w._emit = lambda kind, payload: w._events.append((kind, payload))
    return w


def test_worker_drops_old_client_on_credential_change_and_force_relogin():
    w = _mk_worker()
    assert w.cookie_header() == "sid=OLD"
    w.submit_credentials("uB", "pB")
    assert w.cookie_header() == "", "换账号后桥接不得再拿到旧账号 Cookie"
    w = _mk_worker()
    assert w.force_relogin() is True
    assert w.cookie_header() == "", "强制重登后桥接不得再拿到旧会话 Cookie"
