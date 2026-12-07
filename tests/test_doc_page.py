# -*- coding: utf-8 -*-
"""网页转 PDF 的后端路由（设计 6.7.3、6.7.6、6.7.7；AC-4.4）。

不打真前端，也不像 test_doc_api.py 那样把 wait_for 整个换成立即返回的桩——
只把「广播给主界面」那个出口（app_state._broadcast_to_ai）换成假的：记下推
出去的每一帧，再按剧本决定回不回传。于是等待、超时、回传、会话锁这几段跑的
都是真实代码。

覆盖：
  1. 鉴权：三个路由（open / call / close）都要令牌；令牌撤销、换发后旧的立刻失效（6.7.6）
  2. open：input 与 viewport 的校验、推给前端的帧、壳报错与前端不响应、会话锁（6.7.3）
  3. call：会话归属、按方法校验入参（6.7.7）、超时上限（6.7.6）、壳的错与前端的错分开
  4. close：关自己的、不碰别人的、关不成也放锁
  5. report：唤醒等待方；对不上的 req_id 回 404
  6. 空闲回收：120 秒没有调用就替它关窗放锁
  7. 三端契约：帧的字段、路由、请求头名与前端 / 壳 / 页面对象一致

写盘：只在 tmp_path（pytest 的临时目录，测试身份下钉在工程内的 .temp）里建
几个 .html。路由本身不写文件（pdf 的路径只校验、写入在壳那边）。
"""
import os
import re
import sys
import threading
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
# 必须是本文件的第一处 src 导入：app_state 的测试自隔离在导入期把临时目录钉进
# 工程内的 .temp（conftest.py 只设了标记，不触发它）
import src.app_state as _app_state  # noqa: E402,F401
from src.doc import doc_store as st     # noqa: E402
import src.doc.doc_api as api           # noqa: E402

OPEN, CALL, CLOSE, REPORT = ("/api/doc/page/open", "/api/doc/page/call",
                             "/api/doc/page/close", "/api/doc/page/report")
REAL_REAP_START = api._page_reap_start


# ---------------------------------------------------------------------
# 隔离闸门
# ---------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """闸门在 conftest.py：先自检比对函数，再让被测环境自己报告临时目录。"""
    yield


# ---------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------

@pytest.fixture
def ui(monkeypatch):
    """假的「推给主界面」。
    frames：推出去的每一帧；script：method → 回传内容（缺席 = 主界面没响应）。"""
    box = types.SimpleNamespace(frames=[], script={})

    def broadcast(d):
        box.frames.append(dict(d))
        res = box.script.get(d.get("method"))
        if res is None:
            return
        if callable(res):
            res = res(d)
            if res is None:
                return
        res = dict(res)
        res["req_id"] = d["req_id"]
        # 回传直接走 doc_store.deliver（report 路由调的也是它）。等待方在广播
        # 之后才开始等，所以这里同步回传也来得及
        assert st.deliver(d["req_id"], res), "等待方已经不在了：%r" % (d.get("method"),)

    monkeypatch.setattr("src.app_state._broadcast_to_ai", broadcast)
    return box


@pytest.fixture
def client():
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(api.bp)
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    st.reset_all()
    api.reset_page_state()
    # 回收线程单独测；超时表给每个用例一份自己的
    started = []
    monkeypatch.setattr(api, "_page_reap_start", lambda: started.append(1))
    monkeypatch.setattr(api, "_PAGE_TIMEOUT", dict(api._PAGE_TIMEOUT))
    yield types.SimpleNamespace(reap_started=started)
    api.reset_page_state()
    st.reset_all()


@pytest.fixture
def html(tmp_path):
    p = tmp_path / "报 表.html"
    p.write_text("<html><body>hi</body></html>", encoding="utf-8")
    return p


def H(tok):
    return {"X-FC-Token": tok}


def post(client, url, tok, body=None):
    return client.post(url, json=body if body is not None else {}, headers=H(tok))


def opened(client, ui, tok, path):
    """建好一个会话，返回 (session_id, 此刻已推出的帧数)。"""
    ui.script["init"] = {"ok": True}
    rv = post(client, OPEN, tok, {"input": str(path)})
    assert rv.status_code == 200, rv.get_json()
    return rv.get_json()["session_id"], len(ui.frames)


def methods(ui, since=0):
    return [f["method"] for f in ui.frames[since:]]


# =====================================================================
# 1. 鉴权（6.7.6）
# =====================================================================

@pytest.mark.parametrize("tok", [None, "", "   ", "not-a-token", "x" * 64])
@pytest.mark.parametrize("url,body", [
    (OPEN, {"input": "D:/nope.html"}),
    (CALL, {"session_id": "s", "method": "evaluate", "args": ["() => 1"]}),
    (CLOSE, {"session_id": "s"}),
])
def test_all_routes_need_a_valid_token(client, ui, tok, url, body):
    """没有令牌、令牌不对：401。而且一个帧都不推——没鉴权的请求碰不到壳。"""
    rv = client.post(url, json=body, headers=H(tok) if tok is not None else {})
    assert rv.status_code == 401, rv.get_json()
    j = rv.get_json()
    assert j["ok"] is False and "令牌无效" in j["err"]
    assert ui.frames == []


def test_token_is_bound_to_one_ai_session(client, ui, html):
    """令牌认的是 AI 会话：撤销或换发之后，旧的立刻失效。"""
    tok = st.register_doc_token("sid-A")
    assert len(tok) == 64 and re.fullmatch(r"[0-9a-f]{64}", tok)     # secrets.token_hex(32)
    sid, _ = opened(client, ui, tok, html)
    assert api._PAGE_SESSIONS[sid]["sid"] == "sid-A"
    new = st.register_doc_token("sid-A")               # 同一会话再起一次进程：换新令牌
    assert new != tok and st.check_doc_token(tok) is None and st.check_doc_token(new) == "sid-A"
    assert post(client, CALL, tok, {"session_id": sid, "method": "evaluate",
                                    "args": ["() => 1"]}).status_code == 401
    st.revoke_doc_token("sid-A")
    assert st.check_doc_token(new) is None
    assert post(client, CALL, new, {"session_id": sid, "method": "evaluate",
                                    "args": ["() => 1"]}).status_code == 401
    st.revoke_doc_token("sid-never-registered")        # 没登记过也不报错
    assert st.check_doc_token("") is None and st.check_doc_token(None) is None
    assert methods(ui) == ["init"]                     # 只有过建会话那一帧


def test_token_with_spaces_still_works(client, ui, html):
    tok = st.register_doc_token("sid-A")
    ui.script["init"] = {"ok": True}
    rv = client.post(OPEN, json={"input": str(html)}, headers={"X-FC-Token": "  " + tok + "\t"})
    assert rv.status_code == 200, rv.get_json()


def test_revoked_token_cannot_keep_the_lock_forever(client, ui, html):
    """会话没了令牌、脚本也一去不回：锁不能被它一直占着，空闲回收会放掉。"""
    tok = st.register_doc_token("sid-A")
    sid, _ = opened(client, ui, tok, html)
    st.revoke_doc_token("sid-A")
    assert post(client, CLOSE, tok, {"session_id": sid}).status_code == 401
    assert api._PAGE_LOCK.locked()
    api._PAGE_SESSIONS[sid]["ts"] -= 999
    ui.script["close"] = {"ok": True}
    api._page_reap_once()
    assert not api._PAGE_LOCK.locked() and api._PAGE_SESSIONS == {}


# =====================================================================
# 2. open（6.7.3）
# =====================================================================

def test_open_pushes_one_frame_and_returns_session(client, ui, html):
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    assert n == 1
    f = ui.frames[0]
    # 前端 sense.js 的分发判据是 item.req_id && item.action === 'html2pdf'，
    # 转给壳的是 item.method 与 item.args
    assert f["kind"] == "ui_action" and f["action"] == "html2pdf"
    assert f["method"] == "init"
    assert f["args"] == [{"input": os.path.normpath(str(html)), "viewport": {}}]
    assert re.fullmatch(r"[0-9a-f]{32}", f["req_id"])
    assert re.fullmatch(r"[0-9a-f]{32}", sid) and sid != f["req_id"]
    assert api._PAGE_LOCK.locked()


def test_open_passes_viewport_through(client, ui, html):
    tok = st.register_doc_token("sid-A")
    ui.script["init"] = {"ok": True}
    vp = {"width": 720, "height": 1200}
    assert post(client, OPEN, tok, {"input": str(html), "viewport": vp}).status_code == 200
    assert ui.frames[0]["args"][0] == {"input": str(html), "viewport": vp}


def test_open_rejects_bad_input_without_touching_the_disk(client, ui, tmp_path, monkeypatch):
    """路径校验（6.7.7）。网络路径与设备名必须挡在 isfile 之前——那两个调用本身
    就会去建连接、打开设备。"""
    tok = st.register_doc_token("sid-A")
    rel = str(tmp_path / "a.txt")
    missing = str(tmp_path / "nope.html")
    cases = [
        ("", "路径为空"),
        ("a.html", "绝对路径"),
        (rel, "扩展名"),
        (missing, "不存在"),
        (str(tmp_path / "CON.html"), "设备名"),
        ("NUL.html", "设备名"),                # 设备名的检查在绝对路径之前
        ("a\x00.html", "NUL"),
        ("\\\\server\\share\\a.html", "网络路径"),
        ("//server/share/a.html", "网络路径"),
        ("\\\\?\\UNC\\server\\share\\a.html", "网络路径"),
        ("\\\\?\\C:\\a.html", "设备命名空间"),
        ("/\\server/share/a.html", "网络路径"),          # 混用分隔符的 UNC（自审 B-2）
        ("\\/server/share/a.html", "网络路径"),
        ("C:/CON/a.html", "设备名"),                    # 中间一段是设备名
        ("/server/share/a.html", "绝对路径"),         # 无盘符的根路径（3.13 起不算绝对路径）
    ]
    probed = []
    real = os.path.isfile
    inside = os.path.normcase(os.path.realpath(str(tmp_path)))

    def guard(p):
        # 测试目录之外的路径一个都不许真的去访问（2026-11-30 自审 B-13：原来的
        # 桩对每个被探测的路径都调真实的 isfile，一旦回归，这个用例会先真的连
        # 一次 SMB、打开一次设备，然后才靠文案变红）
        q = os.path.normcase(os.path.realpath(p))
        assert q == inside or q.startswith(inside + os.sep), "测试去访问了不该访问的路径：%r" % p
        probed.append(p)
        return real(p)
    with monkeypatch.context() as m:
        m.setattr(api.os.path, "isfile", guard)
        for p, what in cases:
            rv = post(client, OPEN, tok, {"input": p})
            assert rv.status_code == 400, (p, rv.get_json())
            j = rv.get_json()
            assert j["ok"] is False and j["code"] in ("invalid_path", "not_found"), j
            assert what in j["err"], (p, j)
    assert [os.path.normcase(p) for p in probed] == [os.path.normcase(missing)], probed
    assert ui.frames == []
    assert not api._PAGE_LOCK.locked()


def test_open_rejects_bad_viewport(client, ui, html):
    tok = st.register_doc_token("sid-A")
    ui.script["init"] = {"ok": True}
    cases = [
        (720, "只接受 width 与 height"),
        ([720, 1200], "只接受 width 与 height"),
        ({"width": 720, "height": 1200, "zoom": 2}, "只接受 width 与 height"),
        ({"width": 720}, "一起给"),
        ({"height": 1200}, "一起给"),
        ({"width": True, "height": 1200}, "整数"),
        ({"width": "720", "height": 1200}, "整数"),
        ({"width": 720.0, "height": 1200}, "整数"),
        ({"width": 49, "height": 1200}, "整数"),
        ({"width": 720, "height": 20001}, "整数"),
    ]
    for vp, what in cases:
        rv = post(client, OPEN, tok, {"input": str(html), "viewport": vp})
        assert rv.status_code == 400, (vp, rv.get_json())
        j = rv.get_json()
        assert j["code"] == "bad_args" and what in j["err"], (vp, j)
    assert ui.frames == []
    # 空对象 = 默认视口
    assert post(client, OPEN, tok, {"input": str(html), "viewport": {}}).status_code == 200
    assert ui.frames[-1]["args"][0]["viewport"] == {}


def test_only_one_session_at_a_time(client, ui, html):
    """会话锁（6.7.3）：同一时刻只有一个会话，别人开不了，也不推帧。"""
    a = st.register_doc_token("sid-A")
    b = st.register_doc_token("sid-B")
    sid, n = opened(client, ui, a, html)
    for tok in (b, a):
        rv = post(client, OPEN, tok, {"input": str(html)})
        assert rv.status_code == 409, rv.get_json()
        assert rv.get_json()["code"] == "busy" and "只能有一个" in rv.get_json()["err"]
    assert len(ui.frames) == n and list(api._PAGE_SESSIONS) == [sid]
    assert api._PAGE_LOCK.locked()


def test_open_reports_shell_failure_and_releases_lock(client, ui, html):
    tok = st.register_doc_token("sid-A")
    ui.script["init"] = {"ok": False, "err": "页面加载失败：ERR_FILE_NOT_FOUND"}
    rv = post(client, OPEN, tok, {"input": str(html)})
    assert rv.status_code == 502
    j = rv.get_json()
    assert j["ok"] is False and j["code"] == "open_failed" and "ERR_FILE_NOT_FOUND" in j["err"]
    assert not api._PAGE_LOCK.locked() and api._PAGE_SESSIONS == {}
    # 壳什么都没说
    ui.script["init"] = {"ok": False}
    rv = post(client, OPEN, tok, {"input": str(html)})
    assert rv.status_code == 502 and rv.get_json()["err"] == "页面打不开"
    # 锁放掉了：下一次能开
    ui.script["init"] = {"ok": True}
    assert post(client, OPEN, tok, {"input": str(html)}).status_code == 200


def test_open_timeout_when_ui_does_not_answer(client, ui, monkeypatch, html):
    tok = st.register_doc_token("sid-A")
    monkeypatch.setitem(api._PAGE_TIMEOUT, "init", 0.05)
    t0 = time.time()
    rv = post(client, OPEN, tok, {"input": str(html)})
    assert time.time() - t0 < 5
    assert rv.status_code == 504                      # 超时统一 504（自审 B-20）
    assert rv.get_json() == {"ok": False, "code": "timeout", "err": api._PAGE_NO_UI}
    assert not api._PAGE_LOCK.locked() and st.pending_count() == 0    # 等待槽位清掉了


def test_open_triggers_the_reaper_only_on_success(client, ui, _clean, html):
    tok = st.register_doc_token("sid-A")
    ui.script["init"] = {"ok": False}
    assert post(client, OPEN, tok, {"input": str(html)}).status_code == 502
    assert _clean.reap_started == []
    opened(client, ui, tok, html)
    assert _clean.reap_started == [1]


# =====================================================================
# 3. call
# =====================================================================

def test_call_needs_a_session_of_your_own(client, ui, html):
    a = st.register_doc_token("sid-A")
    b = st.register_doc_token("sid-B")
    sid, n = opened(client, ui, a, html)
    ui.script["evaluate"] = {"ok": True, "value": "A"}
    for tok in (a, b):
        rv = post(client, CALL, tok, {"session_id": "no-such", "method": "evaluate", "args": ["() => 1"]})
        assert rv.status_code == 404 and rv.get_json()["code"] == "no_session"
        assert "120 秒" in rv.get_json()["err"]
    # B 拿着 A 的 session_id：也当「不存在」，不泄露这个会话在不在
    rv = post(client, CALL, b, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 404 and rv.get_json()["code"] == "no_session"
    assert len(ui.frames) == n
    # 本人可以
    rv = post(client, CALL, a, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 200 and rv.get_json() == {"ok": True, "value": "A"}


def test_call_rejects_unknown_method_without_pushing(client, ui, html):
    """init 只能走 open、close 只能走 close 路由（会话归属在那里登记、锁在那里放）。
    经 call 关窗的话窗是关了，后端却还占着会话和锁。"""
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    for m in ("init", "close", "", "nosuch", "INIT", " evaluate", "Close"):
        rv = post(client, CALL, tok, {"session_id": sid, "method": m, "args": []})
        assert rv.status_code == 400 and rv.get_json()["code"] == "bad_method", m
        assert rv.get_json()["err"].startswith("不认识的 method")
    assert len(ui.frames) == n
    assert list(api._PAGE_SESSIONS) == [sid] and api._PAGE_LOCK.locked()


def test_call_rejects_bad_args_shape(client, ui, html):
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    for args in ("() => 1", {"a": 1}, ["() => 1"] * 9, [[]] * 9):
        rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": args})
        assert rv.status_code == 400 and rv.get_json()["code"] == "bad_args", (args, rv.get_json())
        assert "数组" in rv.get_json()["err"]
    # 不给 args = 空数组：evaluate 没有函数可执行
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate"})
    assert rv.status_code == 400 and "函数源码" in rv.get_json()["err"]
    assert post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": None}).status_code == 400
    assert len(ui.frames) == n
    ui.script["evaluate"] = {"ok": True, "value": 0}
    assert post(client, CALL, tok, {"session_id": sid, "method": "evaluate",
                                    "args": ["() => 0"] + [None] * 7}).status_code == 200     # 8 项是上限


def test_evaluate_validates_fn(client, ui, html):
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    ui.script["evaluate"] = {"ok": True, "value": None}
    for fn, code, what in [
            (None, "bad_args", "函数源码"), (42, "bad_args", "函数源码"), ("", "bad_args", "函数源码"),
            ("() => '" + "x" * (256 * 1024) + "'", "too_large", "256KB"),
            ("() => '" + "字" * 90000 + "'", "too_large", "256KB")]:   # 按 UTF-8 字节算
        rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": [fn]})
        assert rv.status_code == 400 and rv.get_json()["code"] == code, (fn, rv.get_json())
        assert what in rv.get_json()["err"]
    assert len(ui.frames) == n
    # 刚好到上限的可以（按 UTF-8 字节算，不超过就放）；源码原样送达，一个字符都不改
    at_limit = "() => '" + "x" * (256 * 1024 - 8) + "'"
    assert len(at_limit.encode("utf-8")) == 256 * 1024
    assert post(client, CALL, tok, {"session_id": sid, "method": "evaluate",
                                    "args": [at_limit]}).status_code == 200
    assert ui.frames[-1]["args"] == [at_limit]
    src = "async (a) => ({ n: a, s: \"中文\" })"
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": [src, {"k": [1, None]}]})
    assert rv.status_code == 200, rv.get_json()
    assert ui.frames[-1]["method"] == "evaluate"
    assert ui.frames[-1]["args"] == [src, {"k": [1, None]}]
    assert ui.frames[-1]["kind"] == "ui_action" and ui.frames[-1]["action"] == "html2pdf"
    assert rv.get_json() == {"ok": True, "value": None}


def test_wait_timeout_follows_argument(client, ui, monkeypatch, html):
    """waitForFunction 等前端的上限 = 参数里的 timeout + 5 秒（6.7.6）。"""
    tok = st.register_doc_token("sid-A")
    sid, _ = opened(client, ui, tok, html)
    seen = []
    real = st.wait_for

    def spy(action, payload, timeout, timeout_err=None):
        seen.append((payload.get("method"), timeout, timeout_err))
        return real(action, payload, timeout, timeout_err)
    monkeypatch.setattr(st, "wait_for", spy)
    ui.script["waitForFunction"] = {"ok": True, "value": True}
    for t, want in [(5000, 20.0), (120000, 135.0), (None, 45.0)]:
        opt = {} if t is None else {"timeout": t}
        rv = post(client, CALL, tok, {"session_id": sid, "method": "waitForFunction",
                                      "args": ["() => true", opt]})
        assert rv.status_code == 200, rv.get_json()
        assert seen[-1][0] == "waitForFunction" and abs(seen[-1][1] - want) < 1e-6, seen[-1]
        assert seen[-1][2] == api._PAGE_NO_UI
    assert post(client, CALL, tok, {"session_id": sid, "method": "waitForFunction",
                                    "args": ["() => true"]}).status_code == 200
    assert seen[-1][1] == 45.0 and ui.frames[-1]["args"] == ["() => true"]     # 没给就不补参数
    for t in (-1, 0, 0.5, 120001, True, "5000", 1e9):
        rv = post(client, CALL, tok, {"session_id": sid, "method": "waitForFunction",
                                      "args": ["() => true", {"timeout": t}]})
        assert rv.status_code == 400 and "timeout" in rv.get_json()["err"], (t, rv.get_json())
    rv = post(client, CALL, tok, {"session_id": sid, "method": "waitForFunction",
                                  "args": ["() => true", 5]})
    assert rv.status_code == 400 and "对象" in rv.get_json()["err"]


def test_pdf_validates_and_normalises_output_path(client, ui, tmp_path, html):
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    good = str(out_dir / "结果.pdf")
    cases = [
        ("", "invalid_path", "路径为空"),
        ("rel/a.pdf", "invalid_path", "绝对路径"),
        (str(out_dir / "a.txt"), "invalid_path", "扩展名"),
        (str(tmp_path / "CON.pdf"), "invalid_path", "设备名"),
        ("\\\\server\\share\\a.pdf", "invalid_path", "网络路径"),
        (str(tmp_path / "no-such-dir" / "a.pdf"), "not_found", "父目录不存在"),
    ]
    for p, code, what in cases:
        rv = post(client, CALL, tok, {"session_id": sid, "method": "pdf", "args": [{"path": p}]})
        assert rv.status_code == 400 and rv.get_json()["code"] == code, (p, rv.get_json())
        assert what in rv.get_json()["err"]
    rv = post(client, CALL, tok, {"session_id": sid, "method": "pdf", "args": ["D:/x.pdf"]})
    assert rv.status_code == 400 and "对象" in rv.get_json()["err"]
    assert post(client, CALL, tok, {"session_id": sid, "method": "pdf", "args": []}).status_code == 400
    assert len(ui.frames) == n
    # 合法：交给壳的是规范路径，别的选项原样
    ui.script["pdf"] = {"ok": True, "value": good}
    messy = os.path.join(str(out_dir), ".", "结果.pdf")
    opts = {"path": messy, "printBackground": True, "width": "720px", "margin": {"top": "1in"}}
    rv = post(client, CALL, tok, {"session_id": sid, "method": "pdf", "args": [opts]})
    assert rv.status_code == 200, rv.get_json()
    assert ui.frames[-1]["method"] == "pdf"
    assert ui.frames[-1]["args"] == [dict(opts, path=os.path.normpath(good))]


def test_goto_only_takes_local_file_urls(client, ui, html):
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    ui.script["goto"] = {"ok": True, "value": None}
    cases = [("https://x/a.html", "file://"), ("file://server/share/a.html", "server"),
             ("file://OTHER-PC/a.html", "other-pc"), ("file://[::1/x", "解析不了"),
               ("file:////server/share/a.html", "网络路径"), ("file://C:/a.html", "file:///C:/"),
             (None, "file://"), (42, "file://"), ("FILE:///D:/x.html", "file://")]
    for u, what in cases:
        rv = post(client, CALL, tok, {"session_id": sid, "method": "goto", "args": [u]})
        assert rv.status_code == 400 and rv.get_json()["code"] == "bad_args", (u, rv.get_json())
        assert what in rv.get_json()["err"]
    assert len(ui.frames) == n
    # 本机地址放行：地址原样交给壳，由壳解析路径、查扩展名、查文件在不在
    for u in ("file:///D:/x.html", "file://localhost/D:/x.htm", "file:///%E6%8A%A5.html"):
        rv = post(client, CALL, tok, {"session_id": sid, "method": "goto", "args": [u]})
        assert rv.status_code == 200, rv.get_json()
        assert ui.frames[-1]["args"] == [u]


def test_tag_and_viewport_args(client, ui, html):
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    for m in ("addScriptTag", "addStyleTag"):
        for a, what in [("https://x/a.js", "对象"), ({"url": "file:///D:/x.js"}, "http"),
                        ({"url": "javascript:alert(1)"}, "http"), ({"url": "//cdn/x.js"}, "http"),
                        ({"url": "ftp://x/a.js"}, "http")]:
            rv = post(client, CALL, tok, {"session_id": sid, "method": m, "args": [a]})
            assert rv.status_code == 400 and rv.get_json()["code"] == "bad_args", (m, a, rv.get_json())
            assert what in rv.get_json()["err"]
        # 地址可以不给（壳返回 false，只是告警）；大小写不敏感
        ui.script[m] = {"ok": True, "value": True}
        assert post(client, CALL, tok, {"session_id": sid, "method": m, "args": []}).status_code == 200
        assert post(client, CALL, tok, {"session_id": sid, "method": m, "args": [None]}).status_code == 200
        assert post(client, CALL, tok, {"session_id": sid, "method": m,
                                        "args": [{"url": "HTTPS://cdn.example/k.js"}]}).status_code == 200
    for a in (None, 720, {}, {"width": 720}, {"width": 720, "height": 1200, "zoom": 1},
              {"width": True, "height": 100}, {"width": 10, "height": 100}):
        rv = post(client, CALL, tok, {"session_id": sid, "method": "setViewportSize", "args": [a]})
        assert rv.status_code == 400 and rv.get_json()["code"] == "bad_args", (a, rv.get_json())
    assert len(ui.frames) == n + 6
    ui.script["setViewportSize"] = {"ok": True, "value": None}
    assert post(client, CALL, tok, {"session_id": sid, "method": "setViewportSize",
                                    "args": [{"width": 720, "height": 1200}]}).status_code == 200


def test_call_distinguishes_shell_error_from_ui_timeout(client, ui, monkeypatch, html):
    """壳报的错是业务结果（400，带壳写的中文原因）；前端没响应是超时（504）。"""
    tok = st.register_doc_token("sid-A")
    sid, _ = opened(client, ui, tok, html)
    ui.script["evaluate"] = {"ok": False, "err": "页面加载失败：x"}
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 400
    assert rv.get_json() == {"ok": False, "code": "call_failed", "err": "页面加载失败：x"}
    # 回传里带了 code 也不认：超时只认 wait_for 自己报的（自审 B-15）
    ui.script["evaluate"] = {"ok": False, "code": "page_crashed", "err": "渲染进程没了"}
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 400 and rv.get_json() == {"ok": False, "code": "call_failed", "err": "渲染进程没了"}
    ui.script["evaluate"] = {"ok": False}
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 400 and rv.get_json() == {"ok": False, "code": "call_failed", "err": "执行失败"}
    # 前端不响应
    ui.script.pop("evaluate")
    monkeypatch.setitem(api._PAGE_TIMEOUT, "evaluate", 0.05)
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 504
    assert rv.get_json() == {"ok": False, "code": "timeout", "err": api._PAGE_NO_UI}
    # 会话还在，锁也还在：下一次照常
    ui.script["evaluate"] = {"ok": True, "value": "back"}
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 200 and rv.get_json()["value"] == "back"
    assert api._PAGE_LOCK.locked() and list(api._PAGE_SESSIONS) == [sid]
    assert st.pending_count() == 0


def test_call_touches_the_session(client, ui, html):
    """每次成功的调用给会话续命：空闲回收按最后一次调用算。"""
    tok = st.register_doc_token("sid-A")
    sid, _ = opened(client, ui, tok, html)
    ui.script["evaluate"] = {"ok": True, "value": 1}
    api._PAGE_SESSIONS[sid]["ts"] -= 100
    old = api._PAGE_SESSIONS[sid]["ts"]
    assert post(client, CALL, tok, {"session_id": sid, "method": "evaluate",
                                    "args": ["() => 1"]}).status_code == 200
    assert api._PAGE_SESSIONS[sid]["ts"] > old
    # 校验没过的调用不续命
    api._PAGE_SESSIONS[sid]["ts"] = old
    assert post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": [42]}).status_code == 400
    assert api._PAGE_SESSIONS[sid]["ts"] == old


def test_concurrent_opens_only_one_wins(client, ui, html):
    """几个会话同时 open：恰有一个成功，其余 409。"""
    toks = [st.register_doc_token("sid-%d" % i) for i in range(6)]
    ui.script["init"] = lambda d: (time.sleep(0.05), {"ok": True})[1]     # 让它们撞在一起
    out, lock = [], threading.Lock()

    def go(tok):
        c = client.application.test_client()
        rv = post(c, OPEN, tok, {"input": str(html)})
        with lock:
            out.append(rv.status_code)
    ts = [threading.Thread(target=go, args=(t,)) for t in toks]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert sorted(out) == [200] + [409] * 5
    assert len(api._PAGE_SESSIONS) == 1 and api._PAGE_LOCK.locked()
    assert methods(ui) == ["init"]


# =====================================================================
# 4. close
# =====================================================================

def test_close_releases_everything_and_is_idempotent(client, ui, html):
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    ui.script["close"] = {"ok": True}
    rv = post(client, CLOSE, tok, {"session_id": sid})
    assert rv.status_code == 200 and rv.get_json() == {"ok": True}
    assert methods(ui, n) == ["close"] and ui.frames[-1]["args"] == []
    assert api._PAGE_SESSIONS == {} and not api._PAGE_LOCK.locked()
    # 再关：还是 ok，但不再推帧
    assert post(client, CLOSE, tok, {"session_id": sid}).get_json() == {"ok": True}
    assert post(client, CLOSE, tok, {}).get_json() == {"ok": True}
    assert len(ui.frames) == n + 1
    # 锁放掉了：下一个会话能开
    assert post(client, OPEN, tok, {"input": str(html)}).status_code == 200


def test_close_does_not_touch_another_sessions_window(client, ui, html):
    """名下没有页面的会话来 close：锁在别人手里就拒绝，且绝不推 close 帧。
    不管它报哪个 session_id 都是一句「属于另一个 AI 会话」，不泄露那个会话在不在。"""
    a = st.register_doc_token("sid-A")
    b = st.register_doc_token("sid-B")
    sid, n = opened(client, ui, a, html)
    for body in ({}, {"session_id": "no-such"}):
        rv = post(client, CLOSE, b, body)
        assert rv.status_code == 403 and rv.get_json()["code"] == "busy", rv.get_json()
    assert "另一个 AI 会话" in rv.get_json()["err"]
    rv = post(client, CLOSE, b, {"session_id": sid})
    assert rv.status_code == 404 and rv.get_json()["code"] == "no_session", rv.get_json()
    assert len(ui.frames) == n
    assert api._PAGE_LOCK.locked() and list(api._PAGE_SESSIONS) == [sid]


def test_close_releases_lock_even_if_ui_does_not_answer(client, ui, monkeypatch, html):
    tok = st.register_doc_token("sid-A")
    sid, _ = opened(client, ui, tok, html)
    monkeypatch.setitem(api._PAGE_TIMEOUT, "close", 0.05)
    assert post(client, CLOSE, tok, {"session_id": sid}).status_code == 200
    assert api._PAGE_SESSIONS == {} and not api._PAGE_LOCK.locked()
    assert st.pending_count() == 0


# =====================================================================
# 5. report
# =====================================================================

def test_report_wakes_the_waiter(client, ui, html):
    """前端回传：凭 req_id 唤醒等待方（前端没有令牌，这个路由不要求）。"""
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    box = {}

    def go():
        c = client.application.test_client()
        box["rv"] = post(c, CALL, tok, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    t = threading.Thread(target=go)
    t.start()
    try:
        for _ in range(500):
            if len(ui.frames) > n:
                break
            time.sleep(0.01)
        assert len(ui.frames) == n + 1
        f = ui.frames[-1]
        assert f["method"] == "evaluate" and f["args"] == ["() => 1"]
        # 令牌错、没令牌都不要紧：凭的是 req_id
        rv = client.post(REPORT, json={"req_id": f["req_id"], "ok": True, "value": 7},
                         headers=H("wrong"))
        assert rv.status_code == 200 and rv.get_json() == {"ok": True}
        t.join(10)
        assert not t.is_alive()
        assert box["rv"].get_json() == {"ok": True, "value": 7}
        # 同一个 req_id 再回一次：等待方已经走了
        rv = client.post(REPORT, json={"req_id": f["req_id"], "ok": True, "value": 8})
        assert rv.status_code == 404 and rv.get_json()["code"] == "gone"
    finally:
        t.join(10)


def test_report_gone_for_unknown_or_late(client, ui, monkeypatch, html):
    tok = st.register_doc_token("sid-A")
    sid, _ = opened(client, ui, tok, html)
    rv = client.post(REPORT, json={"req_id": "no-such", "ok": True})
    assert rv.status_code == 404 and rv.get_json() == {"ok": False, "code": "gone", "err": "请求已超时"}
    # 空 body、不是 JSON：也是 404，不 500
    assert client.post(REPORT, json={}).status_code == 404
    assert client.post(REPORT, data="not json", content_type="application/json").status_code == 404
    # 等待方超时离开之后才到的回传
    monkeypatch.setitem(api._PAGE_TIMEOUT, "evaluate", 0.05)
    assert post(client, CALL, tok, {"session_id": sid, "method": "evaluate",
                                    "args": ["() => 1"]}).status_code == 504
    late = ui.frames[-1]["req_id"]
    rv = client.post(REPORT, json={"req_id": late, "ok": True, "value": 1})
    assert rv.status_code == 404 and rv.get_json()["code"] == "gone"
    assert st.pending_count() == 0


# =====================================================================
# 6. 空闲回收
# =====================================================================

def test_reap_closes_idle_session_and_frees_lock(client, ui, html):
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    api._page_reap_once()                       # 刚开：不动
    assert len(ui.frames) == n and api._PAGE_LOCK.locked()
    api._PAGE_SESSIONS[sid]["ts"] -= api._PAGE_IDLE_S - 1
    api._page_reap_once()                       # 差 1 秒才到：还是不动
    assert len(ui.frames) == n and api._PAGE_LOCK.locked()
    api._PAGE_SESSIONS[sid]["ts"] -= 2
    ui.script["close"] = {"ok": True}
    api._page_reap_once()
    assert methods(ui, n) == ["close"]
    assert api._PAGE_SESSIONS == {} and not api._PAGE_LOCK.locked()
    # 原会话的调用：不存在了
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 404
    assert post(client, OPEN, tok, {"input": str(html)}).status_code == 200      # 锁能再拿到


def test_reap_frees_lock_even_if_close_is_not_answered(client, ui, monkeypatch, html):
    tok = st.register_doc_token("sid-A")
    sid, _ = opened(client, ui, tok, html)
    monkeypatch.setitem(api._PAGE_TIMEOUT, "close", 0.05)
    api._PAGE_SESSIONS[sid]["ts"] -= api._PAGE_IDLE_S + 1
    api._page_reap_once()
    assert api._PAGE_SESSIONS == {} and not api._PAGE_LOCK.locked()
    assert st.pending_count() == 0


def test_reaper_thread_is_singleton_and_stoppable(client, ui, monkeypatch, html):
    monkeypatch.setattr(api, "_page_reap_start", REAL_REAP_START)
    tok = st.register_doc_token("sid-A")
    opened(client, ui, tok, html)
    t1 = api._PAGE_REAPER["thread"]
    assert t1 is not None and t1.is_alive() and t1.daemon and t1.name == "doc-page-reaper"
    api._page_reap_start()
    assert api._PAGE_REAPER["thread"] is t1      # 整个进程只起一次
    api.reset_page_state()
    t1.join(5)
    assert not t1.is_alive() and api._PAGE_REAPER == {"thread": None, "stop": None}


def test_reset_page_state_clears_everything(client, ui, html):
    tok = st.register_doc_token("sid-A")
    opened(client, ui, tok, html)
    assert api._PAGE_LOCK.locked() and api._PAGE_SESSIONS
    api.reset_page_state()
    assert not api._PAGE_LOCK.locked() and api._PAGE_SESSIONS == {}
    api.reset_page_state()                      # 没有东西可清时也不报错


# =====================================================================
# 7. 三端契约
# =====================================================================

def test_frame_shape_matches_frontend_shell_and_page_object(client):
    """后端推的帧、前端的中继、壳的通道、页面对象的请求，四处要对得上。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def read(rel):
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            return f.read()
    sense, preload, main = read("web/js/core/sense.js"), read("electron/preload.js"), read("electron/main.js")
    page = read("skills/_shared/fc-page.js")
    # 前端按 action 登记、按 req_id 回传到 report（全盘模块化阶段 3：if 链改指令总线，
    # 这条中继只依赖壳桥，就地登记在总线文件里）。它是文档服务的请求类指令——
    # 登记到 onUiRequest（判据 req_id），不在 ui_action 的 action 表里
    # （2026-12-03 对抗审计 C）
    assert "onUiRequest('html2pdf', relayHtml2Pdf);" in sense and "req_id: item.req_id" in sense
    assert "onUiAction('html2pdf'" not in sense
    assert "fetch('/api/doc/page/report'" in sense
    # 壳只有一个通道；前端只转 method 与 args
    assert preload.count("htmlToPdfCall") == 1 and "fc:html2pdf-call" in preload
    assert main.count("ipcMain.handle('fc:html2pdf-") == 1
    assert "sh.htmlToPdfCall({ method: item.method, args: item.args })" in sense
    # 页面对象调的路由后端都有；请求头名一致
    rules = {r.rule for r in client.application.url_map.iter_rules()}
    assert {OPEN, CALL, CLOSE, REPORT} <= rules
    for route in (OPEN, CALL, CLOSE):
        assert "'%s'" % route in page
    assert "'X-FC-Token': TOKEN" in page
    # 页面对象等后端的时间必须比后端等前端的上限长，否则脚本先超时、白等。
    # 按方法各有一个常量（自审 S-13：原来一个 T_CALL 管所有调用）
    consts = dict(re.findall(r"const (T_\w+) = (\d+);", page))
    longer = {"T_OPEN": "init", "T_GOTO": "goto", "T_EVAL": "evaluate", "T_PDF": "pdf",
              "T_TAG": "addScriptTag", "T_VIEW": "setViewportSize", "T_CLOSE": "close"}
    for name, backend in longer.items():
        assert int(consts[name]) > api._PAGE_TIMEOUT[backend] * 1000, name
    # call() 的按方法表：表里每个方法都比后端长；后端认的 call 方法都在表里或有默认值
    by = re.search(r"const T_BY_METHOD = \{([^}]*)\}", page).group(1)
    table = dict(re.findall(r"(\w+):\s*(T_\w+)", by))
    assert set(table) == set(api._PAGE_TIMEOUT) - {"goto", "init", "close", "waitForFunction"}
    for method, const in table.items():
        assert int(consts[const]) > api._PAGE_TIMEOUT[method] * 1000, method
    # waitForFunction：后端是「参数 + 15 秒」，页面对象是「参数 + T_WAIT_EXTRA」
    assert int(consts["T_WAIT_EXTRA"]) > (api._PAGE_TIMEOUT["waitForFunction"] - 30) * 1000
    # 壳认识的 method 与后端的表一致：壳比后端多一个 init（只能走 open）；
    # close 两边都有（后端在 close 路由与空闲回收时发）
    seg = main[main.index("// <fc-html2pdf>"):main.index("// </fc-html2pdf>")]
    shell = set(re.findall(r"if \(m === '(\w+)'\)", seg))
    assert shell == set(api._PAGE_TIMEOUT) | {"init"}, (shell, sorted(api._PAGE_TIMEOUT))
    # 页面对象会用到的每一个方法，后端都认（漏一个，技能脚本就有一处调用是坏的）
    used = set(re.findall(r"call\('(\w+)'", page)) | {"goto", "close"}
    assert used <= set(api._PAGE_TIMEOUT) | {"init"}, used


def _shell_guards():
    """从壳的代码段里读出各方法的守卫（毫秒）。改了壳的数值，这里自动跟着比。"""
    path = os.path.join(ROOT, "electron", "main.js")
    with open(path, encoding="utf-8") as f:
        main = f.read()
    seg = main[main.index("// <fc-html2pdf>"):main.index("// </fc-html2pdf>")]
    out = {}
    # init 的加载守卫（自审 S-1：原先没有，慢页面必报「主界面没有响应」并留下孤儿窗口）
    m = re.search(r"_withTimeout\(_load\(w, input\), (\d+),", seg)
    out["init"] = int(m.group(1))
    m = re.search(r"_withTimeout\(_load\(w, f\), (\d+),", seg)
    out["goto"] = int(m.group(1))
    m = re.search(r"_withTimeout\(wc\.executeJavaScript\(js\), (\d+),\s*'执行超时", seg)
    out["evaluate"] = int(m.group(1))
    m = re.search(r"_withTimeout\(wc\.printToPDF\(po\), (\d+),", seg)
    out["pdf"] = int(m.group(1))
    m = re.search(r"_withTimeout\(w\.webContents\.executeJavaScript\(js\), (\d+), ''\)", seg)
    out["addScriptTag"] = out["addStyleTag"] = int(m.group(1))
    return out


def test_backend_waits_longer_than_the_shell_guard():
    """6.7.6 的超时表。后端每一项都比壳里对应的守卫多 5 秒：两层用同一个数的话
    后端总是先超时，壳写的那句具体原因永远传不回来，脚本只剩「主界面没有响应」。"""
    t = api._PAGE_TIMEOUT
    for method, shell_ms in _shell_guards().items():
        assert t[method] == shell_ms / 1000.0 + 5.0, (method, t[method], shell_ms)
    assert _shell_guards()["init"] == 20000                     # 加载守卫存在，且比后端短
    # waitForFunction：不给 timeout 时按 30 秒 + 15 秒；给了就是参数 + 15 秒
    # （壳的总超时在每一轮执行之后才判断，一轮条件函数最长 10 秒）
    assert t["waitForFunction"] == 45.0
    # 壳没有整体守卫的两个：后端自己兜底，数值钉死
    assert t["setViewportSize"] == 15.0 and t["close"] == 15.0
    assert api._PAGE_IDLE_S == 120 and api._PAGE_MAX_FN == 256 * 1024


# =====================================================================
# 10. 内部通道与并发（2026-11-30 自审 R-0 / B-3 / B-7 / B-9 / B-5）
# =====================================================================

BRIDGE = "/api/doc/page/bridge"


def _internal(client, secret, body):
    return client.post(BRIDGE, json=body, headers={"X-FC-Internal": secret})


def test_bridge_needs_the_internal_secret(client, ui):
    """没有密钥、密钥不对、根本没设密钥（没有 worker）：一律 403。"""
    assert _internal(client, "anything", {"op": "register", "sid": "s"}).status_code == 403
    st.set_internal_secret("s3cret")
    assert _internal(client, "", {"op": "register", "sid": "s"}).status_code == 403
    assert _internal(client, "s3cre", {"op": "register", "sid": "s"}).status_code == 403
    assert _internal(client, "S3CRET", {"op": "register", "sid": "s"}).status_code == 403
    assert st._DOC_TOKENS == {}
    st.reset_all()
    assert _internal(client, "", {"op": "register", "sid": "s"}).status_code == 403


def test_bridge_registers_a_token_the_main_process_accepts(client, ui, html):
    """worker 侧登记的令牌，主进程的路由认——这就是双进程形态下的真实链路。"""
    st.set_internal_secret("s3cret")
    tok = _internal(client, "s3cret", {"op": "register", "sid": "sid-W"}).get_json()["token"]
    assert re.fullmatch(r"[0-9a-f]{64}", tok)
    sid, n = opened(client, ui, tok, html)
    assert api._PAGE_SESSIONS[sid]["sid"] == "sid-W"
    # 换发：旧的立刻失效，新的还能用在旧会话上（同一个信任域）
    ui.script["setViewportSize"] = {"ok": True, "value": None}
    tok2 = _internal(client, "s3cret", {"op": "register", "sid": "sid-W"}).get_json()["token"]
    assert post(client, CALL, tok, {"session_id": sid, "method": "setViewportSize",
                                    "args": [{"width": 720, "height": 900}]}).status_code == 401
    assert post(client, CALL, tok2, {"session_id": sid, "method": "setViewportSize",
                                     "args": [{"width": 720, "height": 900}]}).status_code == 200
    # 撤销：令牌作废，名下的页面一并关掉、锁放掉（会话结束时清理遗留的页面）
    assert _internal(client, "s3cret", {"op": "revoke", "sid": "sid-W"}).get_json() == {"ok": True}
    assert st.check_doc_token(tok2) is None
    assert api._PAGE_SESSIONS == {} and not api._PAGE_LOCK.locked()
    # 换发后的两次 setViewportSize（一次 401 没推帧，一次成功）之后只有一条 close
    assert [f["method"] for f in ui.frames[n:]] == ["setViewportSize", "close"]
    # 幂等：再撤一次不再推帧
    assert _internal(client, "s3cret", {"op": "revoke", "sid": "sid-W"}).get_json() == {"ok": True}
    assert len(ui.frames) == n + 2


def test_bridge_carries_sync_status_to_the_main_process(client):
    st.set_internal_secret("s3cret")
    body = {"op": "sync_status", "status": {"local_modified": ["docx"], "errors": {"pdf": "x"}}}
    assert _internal(client, "s3cret", body).status_code == 200
    assert st.get_doc_skills_status() == {"local_modified": ["docx"], "errors": {"pdf": "x"}}
    _internal(client, "s3cret", {"op": "sync_status", "status": "garbage"})   # 不是对象：当空
    assert st.get_doc_skills_status() == {}
    assert _internal(client, "s3cret", {"op": "nosuch"}).status_code == 400
    assert _internal(client, "s3cret", {"op": "register", "sid": ""}).status_code == 400
    assert _internal(client, "s3cret", {"op": "revoke", "sid": ""}).status_code == 400


def test_status_api_reads_the_copy_in_the_main_process(tmp_path, monkeypatch):
    """设置页读的是主进程里那一份（经通道送来的），不是 worker 进程的表——
    原来直接调 doc_tools.sync_status()，默认的双进程形态下永远是空的。"""
    from flask import Flask
    import src.res.res_api as ra
    from src.doc import doc_tools as _dt
    from src.res import res_boot
    # 状态接口会逐项探测：离线资源的落点指到沙箱里，本机装没装、装在哪都不影响这条
    # 用例——否则它真去起 soffice --version，2026-12-07 起还会顺带补放 LibreOffice
    # 自带的运行库、写到用户真实的工具目录里（conftest 的 tool_dir_write_guard 会拦下）
    monkeypatch.setattr(res_boot, "app_dir", lambda: str(tmp_path / "app"))
    app = Flask(__name__)
    app.register_blueprint(ra.res_bp)
    c = app.test_client()
    # 还没有 worker 送过状态：三档是空的；内置技能清单与它的位置不依赖同步结果，
    # 主进程自己算得出来（设置页要靠它们知道内置技能有哪些、装在哪）
    before = c.get("/api/resources/status").get_json()["doc_skills"]
    assert set(before) == {"builtin", "src"} and before["builtin"] == list(_dt.BUILTIN_SKILLS)
    st.set_doc_skills_status({"conflicts": ["docx"], "errors": {}})
    after = c.get("/api/resources/status").get_json()["doc_skills"]
    assert after["conflicts"] == ["docx"] and after["builtin"] == list(_dt.BUILTIN_SKILLS)


def test_page_take_hands_each_record_to_exactly_one_side():
    """并发取走会话记录：每条记录恰好被一方取到（谁取到谁关窗放锁的前提）。"""
    with api._PAGE_META:
        api._PAGE_SESSIONS.update(
            {("s%02d" % i): {"sid": "x", "ts": 0.0, "until": 0.0} for i in range(60)})
    got = [[] for _ in range(8)]

    def grab(k):
        got[k] = api._page_take(lambda _k, v: v.get("sid") == "x")
    ts = [threading.Thread(target=grab, args=(k,)) for k in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    taken = [k for lst in got for k, _v in lst]
    assert len(taken) == len(set(taken)) == 60
    assert api._PAGE_SESSIONS == {}
    assert api._page_take(lambda k, v: True) == []            # 已经空了


def test_close_route_does_not_release_a_lock_it_does_not_own(client, ui, html, monkeypatch):
    """回收线程已经取走会话记录、正卡在 close 上：这时 close 路由来处理同一个
    会话，取不到记录就什么都不做——锁仍由回收那一方持有，由它来放。"""
    a = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, a, html)
    api._PAGE_SESSIONS[sid]["ts"] -= 9999                 # 早已过期
    entered, gate = threading.Event(), threading.Event()
    monkeypatch.setattr(st, "wait_for", lambda *a, **k: (entered.set(), gate.wait(5), {"ok": True})[2])
    t = threading.Thread(target=api._page_reap_once)
    t.start()
    assert entered.wait(5)                                # 回收线程已取走记录，正等着
    rv = post(client, CLOSE, a, {"session_id": sid})
    # 取不到记录：这一方什么都不做——不推 close 帧，更不放锁
    assert rv.status_code == 403 and rv.get_json()["code"] == "busy"
    assert api._PAGE_LOCK.locked()                        # 锁仍由回收那一方持有
    gate.set()
    t.join(5)
    assert not api._PAGE_LOCK.locked() and api._PAGE_SESSIONS == {}


def test_reaper_skips_a_session_whose_call_is_in_flight(client, ui, html, monkeypatch):
    """上一次调用在很久以前，但这一次还在进行：不算空闲（自审 B-7）。"""
    a = st.register_doc_token("sid-A")
    sid, _n = opened(client, ui, a, html)
    monkeypatch.setitem(api._PAGE_TIMEOUT, "evaluate", 30.0)
    started, release = threading.Event(), threading.Event()
    real = st.wait_for

    def slow(action, payload, timeout, timeout_err=None):
        if payload.get("method") == "evaluate":
            started.set()
            release.wait(5)
            return {"ok": True, "value": 1}
        return real(action, payload, timeout, timeout_err)
    monkeypatch.setattr(st, "wait_for", slow)
    box = {}

    def call():
        box["rv"] = post(client.application.test_client(), CALL, a,
                         {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
    t = threading.Thread(target=call)
    t.start()
    assert started.wait(5)
    api._PAGE_SESSIONS[sid]["ts"] -= 9999
    assert api._PAGE_SESSIONS[sid]["until"] > time.time()   # 调用期间记着「到什么时候」
    api._page_reap_once()
    assert list(api._PAGE_SESSIONS) == [sid] and api._PAGE_LOCK.locked()
    release.set()
    t.join(10)
    assert box["rv"].get_json() == {"ok": True, "value": 1}
    assert api._PAGE_SESSIONS[sid]["until"] == 0 and api._PAGE_SESSIONS[sid]["ts"] > time.time() - 5


def test_reaper_frees_a_lock_left_without_a_session(client, monkeypatch):
    """有锁没会话（open 在登记之前异常退出又没放锁）：给了足够走完 init 的时间
    之后就收掉（自审 B-8）。"""
    api._PAGE_LOCK.acquire()
    api._PAGE_LOCK_SINCE[0] = time.time() - 100
    api._page_reap_once()
    assert not api._PAGE_LOCK.locked()
    api._PAGE_LOCK.acquire()
    api._PAGE_LOCK_SINCE[0] = time.time()                 # 刚拿到：还不到时候
    api._page_reap_once()
    assert api._PAGE_LOCK.locked()


def test_wait_for_takes_a_result_that_lands_on_the_timeout_edge(monkeypatch):
    """回传恰好赶在等待方判定超时的那一瞬间：以成功为准（自审 B-9）。"""
    import src.app_state as aps
    monkeypatch.setattr(aps, "_broadcast_to_ai", lambda d: None)
    real_event = st.threading.Event

    class EdgeEvent(real_event):
        def wait(self, timeout=None):
            # 结果已经写进了槽位，可等待方的 wait 仍然报告「等满了」
            with st._PENDING_LOCK:
                slot = next(iter(st._PENDING.values()))
                slot["res"] = {"ok": True, "value": "late"}
            return False
    monkeypatch.setattr(st.threading, "Event", EdgeEvent)
    r = st.wait_for("html2pdf", {"method": "init"}, 5.0)
    assert r == {"ok": True, "value": "late"}
    assert st.pending_count() == 0


def test_deliver_after_timeout_is_refused(monkeypatch):
    import src.app_state as aps
    monkeypatch.setattr(aps, "_broadcast_to_ai", lambda d: None)
    r = st.wait_for("html2pdf", {"method": "init"}, 0.0)
    assert r["code"] == "timeout" and st.pending_count() == 0
    assert st.deliver(r["req_id"], {"ok": True}) is False


def test_args_have_a_size_cap_and_reject_odd_numbers(client, ui, html):
    """args 一路要经 SSE 广播、IPC 传到壳：太大、带 NaN / Infinity 的都不收（自审 B-5 / B-18）。"""
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    big = ["() => 1", "x" * (api._PAGE_MAX_ARGS + 10)]
    rv = post(client, CALL, tok, {"session_id": sid, "method": "evaluate", "args": big})
    assert rv.status_code == 400 and rv.get_json()["code"] == "too_large"
    # 测试客户端的 json= 不肯发 NaN，手工拼一个请求体
    c = client.application.test_client()
    for body in ('{"session_id": "%s", "method": "evaluate", "args": ["() => a", NaN]}'
                 % sid, '{"session_id": "%s", "method": "evaluate", "args": [Infinity]}' % sid):
        rv = c.post(CALL, data=body, content_type="application/json", headers=H(tok))
        assert rv.status_code == 400 and rv.get_json()["code"] == "bad_args", rv.get_json()
    # 孤立的代理项：是 400，不是 500（自审 B-17）
    rv = c.post(CALL, data='{"session_id": "%s", "method": "evaluate", "args": ["() => \\ud800"]}' % sid,
                content_type="application/json", headers=H(tok))
    assert rv.status_code == 400 and "无法编码" in rv.get_json()["err"], rv.get_json()
    assert len(ui.frames) == n


def test_pdf_will_not_overwrite_the_tool_s_own_files(client, ui, html, tmp_path):
    """输出路径已存在、又落在工具自己的数据目录里：拒绝（与导出类接口同一条防线，
    自审 B-10）。数据目录之外的已有文件不在此列。"""
    tok = st.register_doc_token("sid-A")
    sid, n = opened(client, ui, tok, html)
    inside = os.path.join(_app_state.DATA_DIR, "fc-test-existing.pdf")
    os.makedirs(os.path.dirname(inside), exist_ok=True)
    with open(inside, "wb") as f:
        f.write(b"mine")
    try:
        rv = post(client, CALL, tok, {"session_id": sid, "method": "pdf", "args": [{"path": inside}]})
        assert rv.status_code == 400 and rv.get_json()["code"] == "invalid_path", rv.get_json()
        assert "不能覆盖" in rv.get_json()["err"]
        with open(inside, "rb") as f:
            assert f.read() == b"mine"
        new_one = os.path.join(os.path.dirname(inside), "fc-test-new.pdf")
        ui.script["pdf"] = {"ok": True, "value": new_one}
        assert post(client, CALL, tok, {"session_id": sid, "method": "pdf",
                                        "args": [{"path": new_one}]}).status_code == 200
        outside = os.path.join(str(tmp_path), "already.pdf")
        with open(outside, "wb") as f:
            f.write(b"old")
        assert post(client, CALL, tok, {"session_id": sid, "method": "pdf",
                                        "args": [{"path": outside}]}).status_code == 200
        assert len(ui.frames) == n + 2
    finally:
        for p in (inside, os.path.join(os.path.dirname(inside), "fc-test-new.pdf")):
            if os.path.exists(p):
                os.remove(p)


def test_error_codes_and_hints_are_actionable(client, ui, html):
    """401 带明确的 code 与可操作的原因；busy 说得出等多久、怎么释放（自审 B-11 / B-12）。"""
    rv = post(client, OPEN, "no-such-token", {"input": str(html)})
    assert rv.status_code == 401
    assert rv.get_json()["code"] == "bad_token" and "重新运行" in rv.get_json()["err"]
    a = st.register_doc_token("sid-A")
    b = st.register_doc_token("sid-B")
    _sid, _n = opened(client, ui, a, html)
    rv = post(client, OPEN, b, {"input": str(html)})
    assert rv.status_code == 409 and rv.get_json()["code"] == "busy"
    assert "120 秒" in rv.get_json()["err"] and "/api/doc/page/close" in rv.get_json()["err"]
    rv = post(client, CALL, b, {"session_id": "whatever", "method": "evaluate", "args": ["() => 1"]})
    assert rv.status_code == 404 and "重新打开页面" in rv.get_json()["err"]
    assert _PAGE_NO_UI_MENTIONS_RELOAD()


def _PAGE_NO_UI_MENTIONS_RELOAD():
    return "刚重载过" in api._PAGE_NO_UI and "Electron 壳" in api._PAGE_NO_UI


def test_report_strips_code_and_tolerates_non_objects(client, ui, html):
    """回传里带的 code 会被剥掉：等待方只认 wait_for 自己报的超时（自审 B-15）；
    不是对象的请求体也是 404，不是 500。"""
    a = st.register_doc_token("sid-A")
    sid, _n = opened(client, ui, a, html)
    seen = []
    real = st.deliver
    monkey = None
    import src.doc.doc_store as _st
    orig = _st.deliver

    def spy(req_id, result):
        seen.append(dict(result))
        return orig(req_id, result)
    _st.deliver = spy
    try:
        ui.script["evaluate"] = lambda d: {"ok": False, "code": "timeout", "err": "fake timeout"}
        # 上面这个剧本直接经 ui 桩回传，不经 report 路由；这里改让 ui 桩不回传，
        # 由测试自己 POST report
        ui.script.pop("evaluate", None)
        box = {}

        def call():
            box["rv"] = post(client.application.test_client(), CALL, a,
                             {"session_id": sid, "method": "evaluate", "args": ["() => 1"]})
        t = threading.Thread(target=call)
        t.start()
        for _ in range(500):
            if ui.frames[-1]["method"] == "evaluate":
                break
            time.sleep(0.01)
        req_id = ui.frames[-1]["req_id"]
        rv = client.post(REPORT, json={"req_id": req_id, "ok": False, "code": "timeout", "err": "fake"})
        assert rv.status_code == 200
        t.join(10)
        # 等待方拿到的是「壳报的错」，不是超时：code 没被透传成 timeout
        assert box["rv"].status_code == 400 and box["rv"].get_json()["code"] == "call_failed"
        assert "code" not in seen[-1] or seen[-1].get("code") is None
        for body in ("[1, 2]", "\"str\"", "null"):
            assert client.post(REPORT, data=body, content_type="application/json").status_code == 404
    finally:
        _st.deliver = orig


def test_timeout_codes_are_consistent(client, ui, monkeypatch, html):
    """open 超时与 call 超时都是 504；壳报的错 open 是 502、call 是 400（自审 B-20）。"""
    tok = st.register_doc_token("sid-A")
    monkeypatch.setitem(api._PAGE_TIMEOUT, "init", 0.05)
    assert post(client, OPEN, tok, {"input": str(html)}).status_code == 504
    ui.script["init"] = {"ok": True}
    sid, _n = opened(client, ui, tok, html)
    monkeypatch.setitem(api._PAGE_TIMEOUT, "evaluate", 0.05)
    ui.script.pop("evaluate", None)
    assert post(client, CALL, tok, {"session_id": sid, "method": "evaluate",
                                    "args": ["() => 1"]}).status_code == 504
