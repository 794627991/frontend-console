# -*- coding: utf-8 -*-
"""回合中插话的后端：基座 steer 事件的翻译、投影的插话行、会话的 steer_message 与路由 /api/harness/steer。

事件形态照隔离实测的原样裁剪（turn.steerQueued / turn.steerDrained 的字段、吸收在前回合终态在后的次序、
停止时没有吸收事件）。翻译层与投影不起进程：喂事件、喂信封；steer_message 与会话里的接线用替身基座
（tests/helpers/fake_zcode.py）起真会话。写盘都在本用例的沙箱（tmp_path，测试身份下钉在工程内的 .temp）；
不起进程、不联网。
"""
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: E402,F401  必须先于其它 src 导入（测试自隔离在导入期生效）
import src.eventlog.store as ES  # noqa: E402
from src.harness import v4feed as F  # noqa: E402
from src.harness import zcode_translate as Z  # noqa: E402

SID = "sess_steer_1"
T0 = 1798664700000
WSID = "c3d4e5f60718293a4b5c6d7e8f90a1b2"


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """写盘之前先证明隔离生效（被测环境自己报告临时目录与状态目录）。"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    """真投影要写的两个目录（投递序号高水位、持久日志）钉进本用例的沙箱。"""
    root = os.path.realpath(str(tmp_path))
    assert not root.lower().startswith("c:"), root       # 测试的任何产物都不落 C 盘
    wseq, journal = os.path.join(root, "wseq"), os.path.join(root, "journal")
    os.makedirs(wseq)
    os.makedirs(journal)
    monkeypatch.setattr(ES, "_WSEQ_DIR", wseq)
    monkeypatch.setattr(ES, "_JOURNAL_DIR", journal)
    monkeypatch.setattr(F.V4Feed, "_boot_path", staticmethod(lambda: os.path.join(wseq, "BOOT")))
    monkeypatch.setattr(F.V4Feed, "_boot", 0)
    with F.V4Feed._hwm_lock:
        F.V4Feed._hwm.clear()
    yield root
    with F.V4Feed._hwm_lock:
        F.V4Feed._hwm.clear()


# ---------------------------------------------------------------- 事件与信封的构造

_n = [0]


_sid = [SID]      # 事件归属的会话号：经会话接线的用例换成那条会话在基座里的真号（别的号会被当成子会话分流走）


def _ev(typ, payload, turn="turn_1"):
    """基座的一条事件信封（顶层键照实测：eventId / seq / timestamp / turnId / type / payload）。"""
    _n[0] += 1
    return {"eventId": "ev-%d" % _n[0], "sessionId": _sid[0], "seq": _n[0], "timestamp": T0 + _n[0] * 10,
            "turnId": turn, "type": typ, "payload": payload}


def _started(turn="turn_1", text="跑一下"):
    return _ev("turn.started", {"turnNumber": 0, "input": text, "messageId": "msg_u_" + turn,
                                "executionStartedAt": float(T0)}, turn)


def _queued(pid, text, turn="turn_1"):
    return _ev("turn.steerQueued", {
        "inputId": pid, "queryId": pid, "pendingInputId": "queue_" + pid, "input": text,
        "inputPreview": text, "inputSize": len(text), "inputPresentation": "user_steer", "delivery": "guide",
        "targetTurnId": turn, "queueLength": 1,
        "intent": {"kind": "sendText", "text": text, "clientId": "frontend-console",
                   "sourceCommandId": pid, "queueItemId": "queue_" + pid, "requestedDelivery": "guide",
                   "admittedDelivery": "guide", "queuePosition": 0}}, turn)


def _drained(*items, turn="turn_1"):
    """turn.steerDrained：每件 {pendingInputId, messageId, text}。"""
    drained = [{"pendingInputId": "queue_" + p, "messageId": m, "text": t, "delivery": "guide",
                "intent": {"kind": "sendText", "text": t}} for p, m, t in items]
    return _ev("turn.steerDrained", {
        "injectedMessageIds": [d["messageId"] for d in drained],
        "pendingInputIds": [d["pendingInputId"] for d in drained], "drainedInputs": drained,
        "queryIds": [p for p, _m, _t in items], "targetTurnId": turn}, turn)


def _ended(kind, turn="turn_1"):
    payload = ({"response": "好", "resultType": "success", "duration": 5, "toolCallCount": 0} if kind == "turn.completed"
               else {"response": "", "resultType": "cancelled", "duration": 1, "toolCallCount": 0} if kind == "cancelled"
               else {"error": {"message": "上游断了"}})
    return _ev("turn.completed" if kind != "turn.failed" else "turn.failed", payload, turn)


def _steers(out):
    """输出里的插话信封（emit 通道、kind == steer）。"""
    return [p["data"] if isinstance(p, dict) and "data" in p else p
            for c, p in out if c == Z.CH_EMIT and isinstance(p, dict) and p.get("kind") == "steer"]


# ---------------------------------------------------------------- 翻译层：事件 → 信封

def test_a_queued_steer_becomes_a_waiting_entry_with_the_base_text():
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    tr.drain()
    tr.feed(_queued("c-1", "别动那个文件"))
    out = tr.drain()
    assert _steers(out) == [{"kind": "steer", "state": "queued", "id": "queue_c-1",
                             "text": "别动那个文件", "mid": ""}]


def test_drained_steers_flip_one_entry_each_with_the_message_id():
    """连发两条、基座一件事里带两件：每件各出一条「已插入」，全文取入队时记下的那份。"""
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    tr.feed(_queued("c-1", "带上数字 1"))
    tr.feed(_queued("c-2", "带上数字 2"))
    tr.drain()
    tr.feed(_drained(("c-1", "msg_s1", "带上数字 1"), ("c-2", "msg_s2", "带上数字 2")))
    assert _steers(tr.drain()) == [
        {"kind": "steer", "state": "drained", "id": "queue_c-1", "text": "带上数字 1", "mid": "msg_s1"},
        {"kind": "steer", "state": "drained", "id": "queue_c-2", "text": "带上数字 2", "mid": "msg_s2"}]


def test_a_drain_whose_queue_event_never_came_still_draws_the_entry():
    """只来了吸收事件（入队事件丢了）：按事件自带的全文翻成「已插入」，条目不丢。"""
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    tr.drain()
    tr.feed(_drained(("c-9", "msg_s9", "迟来的一条")))
    assert _steers(tr.drain()) == [{"kind": "steer", "state": "drained", "id": "queue_c-9",
                                    "text": "迟来的一条", "mid": "msg_s9"}]


def test_a_steer_without_a_pending_id_is_ignored():
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    tr.drain()
    tr.feed(_ev("turn.steerQueued", {"input": "没有号的"}, "turn_1"))
    tr.feed(_ev("turn.steerDrained", {"drainedInputs": ["不是对象", {"text": "没有号"}]}, "turn_1"))
    assert tr.drain() == []


@pytest.mark.parametrize("end", ["turn.completed", "cancelled", "turn.failed"])
def test_steers_still_waiting_when_the_turn_ends_are_dropped_before_the_closing_frame(end):
    """基座丢弃未吸收的插话时不发任何事件：收场时把等待中的翻成「没插入」，且排在收口帧之前
    （信封归这一回合）。停止、出错、正常结束三种收场都一样。"""
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    tr.feed(_queued("c-1", "工具跑完再说"))
    tr.feed(_drained(("c-0", "msg_s0", "早就吸收的")))
    tr.drain()
    tr.feed(_ended(end))
    out = tr.drain()
    assert _steers(out) == [{"kind": "steer", "state": "dropped", "id": "queue_c-1",
                             "text": "工具跑完再说", "mid": ""}]
    assert out[0][1].get("kind") == "steer", "丢弃信封要排在收口帧之前：%r" % (out,)
    closing = [p for c, p in out[1:] if c == Z.CH_ACT or (isinstance(p, dict) and p.get("data"))]
    assert closing, "收口帧照常要有：%r" % (out,)


def test_a_drained_steer_is_not_dropped_again_when_the_turn_ends():
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    tr.feed(_queued("c-1", "带上数字 1"))
    tr.feed(_drained(("c-1", "msg_s1", "带上数字 1")))
    tr.drain()
    tr.feed(_ended("turn.completed"))
    assert _steers(tr.drain()) == []


def test_the_late_end_of_an_older_turn_leaves_its_steers_to_the_next_open():
    """旧回合的终态迟到（新回合已经开了）：它不进收场那一支；那些插话在下一个回合开场时清掉，
    丢弃信封排在开场动作之前——那时信封还归旧回合。"""
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started("turn_1"))
    tr.feed(_queued("c-1", "旧回合的插话", "turn_1"))
    tr.drain()
    tr.feed(_started("turn_2", "再来"))
    out = tr.drain()
    assert [(c, p if c == Z.CH_ACT else p.get("state")) for c, p in out] == [
        (Z.CH_EMIT, "dropped"), (Z.CH_ACT, ("turn_start", "userInput"))]
    tr.feed(_ended("turn.completed", "turn_1"))         # 迟到的旧终态：什么都不翻
    assert _steers(tr.drain()) == []


def test_the_closing_only_drops_the_steers_that_belong_to_that_turn():
    """等待表记着每条插话属于哪个回合：收场只翻本回合的，别的回合的留给下一个回合开场清。"""
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started("turn_1"))
    tr.feed(_queued("c-1", "一号的", "turn_1"))
    tr.drain()
    tr.feed(_queued("c-9", "旧回合留下的", "turn_old"))     # 事件流有序，真来不了这个次序：这里摆的是「两个回合的都在表里」
    tr.drain()
    tr.feed(_ended("turn.completed", "turn_1"))
    assert _steers(tr.drain()) == [{"kind": "steer", "state": "dropped", "id": "queue_c-1",
                                    "text": "一号的", "mid": ""}]
    tr.feed(_started("turn_2", "再来"))
    out = tr.drain()
    assert [(c, p if c == Z.CH_ACT else (p.get("state"), p.get("id"))) for c, p in out] == [
        (Z.CH_EMIT, ("dropped", "queue_c-9")), (Z.CH_ACT, ("turn_start", "userInput"))]


def test_a_steer_whose_event_had_no_turn_id_is_still_dropped_when_the_turn_ends():
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started("turn_1"))
    ev = _queued("c-1", "没带回合号的", "turn_1")
    ev["turnId"] = ""
    tr.feed(ev)
    tr.drain()
    tr.feed(_ended("turn.completed", "turn_1"))
    assert _steers(tr.drain()) == [{"kind": "steer", "state": "dropped", "id": "queue_c-1",
                                    "text": "没带回合号的", "mid": ""}]


def test_the_waiting_table_keeps_only_the_newest_steers():
    """等待表有上限：超了的最老的不再记（也就不再翻），最新的都还在。"""
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    for i in range(Z._NOTIF_MAX + 2):
        tr.feed(_queued("c-%d" % i, "第 %d 条" % i))
    tr.drain()
    tr.feed(_ended("turn.completed"))
    dropped = _steers(tr.drain())
    assert [d["id"] for d in dropped] == ["queue_c-%d" % i for i in range(2, Z._NOTIF_MAX + 2)]


def test_long_steer_text_is_cut_to_the_entry_limit():
    """条目上的全文有上限：入队、吸收两头都截；吸收时取的是入队时记下的那份全文，不是事件里的。"""
    long = "长" * (Z._SYSNOTE_MAX + 500)
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    tr.feed(_queued("c-1", long))
    tr.feed(_drained(("c-1", "msg_s1", "事件里带的短文本")))
    out = _steers(tr.drain())
    assert [s["state"] for s in out] == ["queued", "drained"]
    assert all(len(s["text"]) == Z._SYSNOTE_MAX for s in out)
    assert out[1]["text"] == long[:Z._SYSNOTE_MAX]
    tr.feed(_queued("c-2", long))
    tr.drain()
    tr.feed(_ended("turn.completed"))
    dropped, = _steers(tr.drain())
    assert (dropped["state"], dropped["text"]) == ("dropped", long[:Z._SYSNOTE_MAX]), "作废那一头也截"


def test_dropping_returns_the_envelopes_and_leaves_the_output_queue_alone():
    """翻「没插入」只返回信封、不经本线程的输出队列：会话线程也调它，那个队列归协议读线程。"""
    tr = Z.ZcodeTranslator(SID)
    tr.feed(_started())
    tr.feed(_queued("c-1", "别动那个文件"))
    tr.drain()
    assert tr._drop_waiting_steers("turn_1") == [{"kind": "steer", "state": "dropped", "id": "queue_c-1",
                                                  "text": "别动那个文件", "mid": ""}]
    assert tr.drain() == [] and tr._steer_wait == {}


def test_the_waiting_table_survives_being_changed_from_both_threads():
    """等待表两个线程都会动（协议读线程的事件、会话线程的收场兜底）：有锁时怎么撞都不抛。
    对照——把锁换成不锁，同一套压测必抛：证明这套压测真能撞上「遍历到一半被人改了」的窗口。"""
    import sys
    import threading
    rounds, old = 2000, sys.getswitchinterval()
    sys.setswitchinterval(1e-6)       # 线程切换间隔压到极小，那个窗口才撞得上
    try:
        for locked in (True, False):
            tr = Z.ZcodeTranslator(SID)
            tr.feed(_started())
            if not locked:
                class _NoLock(object):
                    def __enter__(self):
                        return self

                    def __exit__(self, *exc):
                        return False
                tr._steer_lock = _NoLock()
            errs = []

            def put(base):
                try:
                    for i in range(rounds):
                        tr._on_steer_queued({"pendingInputId": "queue_%d_%d" % (base, i), "input": "x"},
                                             {"turnId": "turn_1"})
                except Exception as e:
                    errs.append(repr(e))

            def drop():
                try:
                    for _ in range(rounds):
                        tr._drop_waiting_steers()
                except Exception as e:
                    errs.append(repr(e))
            threads = [threading.Thread(target=put, args=(b,)) for b in (1, 2)]
            threads += [threading.Thread(target=drop) for _ in (1, 2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            if locked:
                assert errs == [], errs[:3]
            else:
                assert errs, "对照自己失效了：不锁也没撞上"
    finally:
        sys.setswitchinterval(old)


# ---------------------------------------------------------------- 投影：信封 → 行

def _env(seq, state, sid="queue_c-1", text="别动那个文件", turn="turn_1", mid=""):
    return {"type": "steer", "kind": "steer", "seq": seq, "ts": T0 + seq, "sid": WSID, "turn": turn,
            "state": state, "id": sid, "text": text, "mid": mid}


def _rows(feed):
    return feed.snap["rows"]


def test_a_queued_steer_appends_a_row_into_the_running_turn():
    feed = F.V4Feed(epoch="e1")
    feed.ingest({"type": "turn_started", "seq": 1, "ts": T0, "turn": "turn_1", "origin": "userInput"})
    feed.ingest({"type": "user_echo", "seq": 2, "ts": T0 + 1, "turn": "turn_1", "text": "跑一下"})
    before = [r["rowId"] for r in _rows(feed)]
    feed.ingest(_env(3, "queued"))
    rows = _rows(feed)
    assert [r["rowId"] for r in rows[:-1]] == before
    row = rows[-1]
    assert (row["kind"], row["turnId"], row["state"], row["steerId"], row["text"], row["mid"]) == (
        "steer_input", "turn_1", "queued", "queue_c-1", "别动那个文件", "")


def test_drained_and_dropped_flip_the_same_row_in_place():
    feed = F.V4Feed(epoch="e1")
    feed.ingest({"type": "turn_started", "seq": 1, "ts": T0, "turn": "turn_1", "origin": "userInput"})
    feed.ingest(_env(2, "queued"))
    feed.ingest(_env(3, "queued", sid="queue_c-2", text="第二条"))
    rid = _rows(feed)[1]["rowId"]
    feed.ingest(_env(4, "drained", mid="msg_s1"))
    rows = _rows(feed)
    assert len(rows) == 3, "吸收是原地翻状态，不添行：%r" % (rows,)
    assert (rows[1]["rowId"], rows[1]["state"], rows[1]["mid"]) == (rid, "drained", "msg_s1")
    assert rows[2]["state"] == "queued", "别的插话不动"
    feed.ingest(_env(5, "dropped", sid="queue_c-2", text="第二条"))
    rows = _rows(feed)
    assert (rows[2]["rowId"], rows[2]["state"]) == (rid + 1, "dropped")
    assert len(rows) == 3


def test_a_terminal_state_without_a_matching_row_appends_one_instead_of_vanishing():
    feed = F.V4Feed(epoch="e1")
    feed.ingest({"type": "turn_started", "seq": 1, "ts": T0, "turn": "turn_1", "origin": "userInput"})
    feed.ingest(_env(2, "drained", sid="queue_c-7", text="对不上号的", mid="msg_s7"))
    rows = _rows(feed)
    assert len(rows) == 2
    assert (rows[-1]["kind"], rows[-1]["state"], rows[-1]["steerId"], rows[-1]["mid"]) == (
        "steer_input", "drained", "queue_c-7", "msg_s7")


def test_an_unknown_state_produces_nothing():
    feed = F.V4Feed(epoch="e1")
    feed.ingest({"type": "turn_started", "seq": 1, "ts": T0, "turn": "turn_1", "origin": "userInput"})
    n = len(_rows(feed))
    feed.ingest(_env(2, "mystery"))
    assert len(_rows(feed)) == n


@pytest.mark.parametrize("state", ["queued", "drained", "dropped"])
def test_a_steer_without_a_turn_header_builds_one_first(state):
    """开回合的信封没到就来了一条插话行（快照从中间开头）：先补组头再出行，条目有组可归。"""
    feed = F.V4Feed(epoch="e1")
    feed.ingest(_env(1, state, mid="msg_s1"))
    rows = _rows(feed)
    assert [(r["kind"], r["turnId"]) for r in rows[:1]] == [("turn_header", "turn_1")]
    assert (rows[1]["kind"], rows[1]["state"], rows[1]["steerId"]) == ("steer_input", state, "queue_c-1")
    assert len(rows) == 2


def test_the_steer_row_rebuilds_from_a_replayed_log():
    """信封落了盘，重放时行照原样重建、状态翻到最后的：热着看与刷新后看是同一条。"""
    first = F.V4Feed(epoch="e1")
    for e in ({"type": "turn_started", "seq": 1, "ts": T0, "turn": "turn_1", "origin": "userInput"},
              _env(2, "queued"), _env(3, "drained", mid="msg_s1")):
        first.ingest(e)
    again = F.V4Feed(epoch="e1")
    for e in ({"type": "turn_started", "seq": 1, "ts": T0, "turn": "turn_1", "origin": "userInput"},
              _env(2, "queued"), _env(3, "drained", mid="msg_s1")):
        again.ingest(e)
    assert _rows(again) == _rows(first)
    assert _rows(again)[-1]["state"] == "drained"


# ---------------------------------------------------------------- 会话：steer_message 与接线

ACK_OK = {"commandId": "x", "status": "accepted", "revisionAtDecision": 9,
          "result": {"type": "inputAccepted", "delivery": "queue", "inputId": "x"}}
ACK_NO = {"commandId": "x", "status": "rejected", "revisionAtDecision": 9,
          "reasonCode": "turn_not_steerable", "message": "this turn cannot be steered"}
ACK_HELD = {"commandId": "x", "status": "failed", "revisionAtDecision": 64,
            "reasonCode": "heldQueueDispositionRequired",
            "message": "held queue requires heldQueueDisposition (clearQueueAndSend | keepQueueAndSend)"}


@pytest.fixture
def wired(tmp_path, monkeypatch, capability_table, fake_zcode):
    """会话的 start() 走真的，基座那头是替身（与 test_zcode_translate 的 wired 同一份做法）。"""
    from src.harness import claude_default as cd
    from src.harness import session as sm
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    from src.doc import doc_tools as dt
    monkeypatch.setattr(dt, "runtime_root", lambda: str(tmp_path / "offline_runtime"))
    made = fake_zcode.install(monkeypatch, home, default_model="glm-5.3-flash")
    made.sessions = []
    s = sm.HarnessSession(WSID, cwd=str(work), model="glm-5.3-flash")
    made.sessions.append(s)
    made.session = s
    _sid[0] = "zc-new-1"            # 替身建会话给的号（FakeZcode.new_session）
    yield made
    _sid[0] = SID
    from src.harness.meta import _meta, _meta_lock
    for one in made.sessions:
        if one.alive:
            sm.HarnessSession.kill_proc(one)
    with _meta_lock:
        _meta.pop(WSID, None)


def _busy(wired, answer=ACK_OK):
    """起会话并发一条消息：假基座收下后不递回合事件，会话停在忙（发送时占的位就是这一回合）。
    基座对插话命令的应答缺省是「收下了」，要别的应答的用例自己换。"""
    s = wired.session
    s.start()
    assert s.send_message("跑一下") == (True, None)
    assert s.busy
    s._zc.calls.clear()
    s._zc.script["v4/command"] = answer
    return s


def _steer_call(s):
    return next(p for m, p in s._zc.calls if m == "v4/command")


def test_an_accepted_steer_is_sent_as_a_guide_command_and_the_entry_comes_from_the_event(wired):
    s = _busy(wired)
    assert s.steer_message("  别动那个文件  ") == (True, None, "steer")
    cmd = _steer_call(s)
    assert (cmd["type"], cmd["sessionId"], cmd["clientId"]) == ("sendText", s.session_id, "frontend-console")
    assert cmd["payload"] == {"text": "别动那个文件", "requestedDelivery": "guide"}
    assert cmd["workspace"] == {"workspacePath": s.cwd, "workspaceKey": s.cwd}
    assert len(cmd["commandId"]) == 36 and isinstance(cmd["issuedAt"], int)
    assert not [e for e in s.get_events_after(0) if (e.get("data") or e).get("kind") == "steer"], \
        "条目只按事件出，应答回来什么都不画"
    s._zc.push(_queued(cmd["commandId"], "别动那个文件", "turn-x"))
    s._zc.push(_drained((cmd["commandId"], "msg_s1", "别动那个文件"), turn="turn-x"))
    s._zc.push(_ev("turn.completed", {"response": "好", "resultType": "success", "duration": 5,
                                       "toolCallCount": 0, "usage": {}}, "turn-x"))
    frames = [(e.get("data") or e) for e in s.get_events_after(0)]
    steers = [f for f in frames if f.get("kind") == "steer"]
    assert [(f["state"], f["id"], f["text"]) for f in steers] == [
        ("queued", "queue_" + cmd["commandId"], "别动那个文件"),
        ("drained", "queue_" + cmd["commandId"], "别动那个文件")]
    assert all(e.get("turn") for e in s.get_events_after(0) if (e.get("data") or e).get("kind") == "steer"), \
        "插话信封要归回合"


def test_the_queue_is_left_alone_the_inbox_is_what_a_rejected_steer_falls_back_to(wired):
    """基座没收下：原话带在提示里，这条改排进本工程的队列；基座自己的队列（queue 投递）不碰。"""
    s = _busy(wired)
    s._zc.script["v4/command"] = ACK_NO
    ok, err, how = s.steer_message("别动那个文件")
    assert (ok, how) == (True, "queue")
    assert "turn_not_steerable" in err and "this turn cannot be steered" in err and "已改为排队" in err
    assert [q["text"] for q in s.queue_list()] == ["别动那个文件"]
    sent = [p["payload"] for m, p in s._zc.calls if m == "v4/command"]
    assert all(p.get("requestedDelivery") == "guide" for p in sent), "不投基座的 queue"
    admitted = [(e.get("data") or e) for e in s.get_events_after(0)]
    assert [f["kind"] for f in admitted if f.get("kind") == "input_admitted"] == ["input_admitted"]


def test_a_failed_answer_with_its_own_words_is_passed_through_and_queued(wired):
    s = _busy(wired)
    s._zc.script["v4/command"] = ACK_HELD
    ok, err, how = s.steer_message("插一句")
    assert (ok, how) == (True, "queue")
    assert "heldQueueDispositionRequired" in err and "held queue requires" in err
    assert [q["text"] for q in s.queue_list()] == ["插一句"]


def test_a_call_that_blows_up_falls_back_to_the_queue(wired):
    s = _busy(wired)
    s._zc.script["v4/command"] = RuntimeError("管道断了")
    ok, err, how = s.steer_message("插一句")
    assert (ok, how) == (True, "queue")
    assert "管道断了" in err
    assert [q["text"] for q in s.queue_list()] == ["插一句"]


def test_an_answer_that_is_not_a_dict_counts_as_not_accepted(wired):
    s = _busy(wired)
    s._zc.script["v4/command"] = None
    assert s.steer_message("插一句")[2] == "queue"


def test_an_idle_session_queues_instead_of_sending_a_command(wired):
    s = wired.session
    s.start()
    assert not s.busy
    ok, err, how = s.steer_message("现在没人忙")
    assert (ok, how) == (True, "queue") and "没有进行中的回复" in err
    assert not [m for m, _p in s._zc.calls if m == "v4/command"]


def test_blank_text_and_slash_commands_are_refouched_without_a_call(wired):
    s = _busy(wired)
    assert s.steer_message("   ") == (False, "消息为空", None)
    ok, err, how = s.steer_message("/compact")
    assert (ok, how) == (False, None) and "斜杠命令" in err
    assert not [m for m, _p in s._zc.calls if m == "v4/command"]
    assert s.queue_list() == []


def test_a_steer_on_a_dead_session_queues_and_sends_nothing(wired):
    s = _busy(wired)
    s.alive = False
    ok, err, how = s.steer_message("插一句")
    assert (ok, how) == (True, "queue")
    assert not [m for m, _p in s._zc.calls if m == "v4/command"]


def _steer_frames(s):
    return [(e.get("kind"), (e.get("data") or e).get("state") if (e.get("data") or e).get("kind") == "steer" else None)
            for e in s.get_events_after(0)
            if e.get("kind") in ("steer", "turn_error", "turn_complete")]


@pytest.mark.parametrize("how", ["error", "stop", "kill"])
def test_a_turn_closed_without_the_base_saying_so_still_drops_waiting_steers_first(wired, how):
    """不经基座终态的收场（进程没了按出错收、合成收口按已停止收、直接收进程）：等着吸收的插话翻成
    「没插入」，排在终态帧之前。基座丢弃它们不发事件，这里不翻条目就永远写着「等下一次调模型」。"""
    s = _busy(wired)
    assert s.steer_message("别动那个文件") == (True, None, "steer")
    pid = _steer_call(s)["commandId"]
    s._zc.push(_queued(pid, "别动那个文件", "turn-x"))
    assert _steer_frames(s) == [("steer", "queued")]
    if how == "kill":
        # 计划内收进程：摘客户端之前先翻；这一种收场的回合终态由看守线程随后补，这里只看插话
        from src.harness import session as sm
        sm.HarnessSession.kill_proc(s)
        assert _steer_frames(s)[:2] == [("steer", "queued"), ("steer", "dropped")], _steer_frames(s)
    else:
        s._turn_end(err=how == "error", stopped=how == "stop", brief="进程没了" if how == "error" else None)
        frames = _steer_frames(s)
        assert frames == [("steer", "queued"), ("steer", "dropped"), ("turn_error", None)], "入队、没插入、终态帧，次序如此：%r" % (frames,)
        s._turn_end(err=True)
        assert _steer_frames(s) == frames, "收过口再收一次不重画"


def test_a_turn_the_base_closed_itself_leaves_nothing_for_the_local_drop(wired):
    """基座自己报了终态：翻译器已经翻过，收口汇点不再出第二遍。"""
    s = _busy(wired)
    assert s.steer_message("别动那个文件") == (True, None, "steer")
    pid = _steer_call(s)["commandId"]
    s._zc.push(_queued(pid, "别动那个文件", "turn-x"))
    s._zc.push(_ev("turn.completed", {"response": "好", "resultType": "success", "duration": 5,
                                       "toolCallCount": 0, "usage": {}}, "turn-x"))
    states = [(e.get("data") or e).get("state") for e in s.get_events_after(0)
              if (e.get("data") or e).get("kind") == "steer"]
    assert states == ["queued", "dropped"]
    assert s._ztr._steer_wait == {}


def test_a_local_close_drops_every_waiting_steer_not_just_the_first(wired):
    """两条都在等、不经基座终态一次收场：各翻一条「没插入」，都排在终态帧之前。"""
    s = _busy(wired)
    for t in ("第一条", "第二条"):
        assert s.steer_message(t) == (True, None, "steer")
    pid1, pid2 = [p["commandId"] for m, p in s._zc.calls if m == "v4/command"]
    s._zc.push(_queued(pid1, "第一条", "turn-x"))
    s._zc.push(_queued(pid2, "第二条", "turn-x"))
    s._turn_end(err=True, brief="进程没了")
    frames = [(e.get("kind"), (e.get("data") or e).get("state"), (e.get("data") or e).get("text"))
              for e in s.get_events_after(0) if e.get("kind") in ("steer", "turn_error")]
    assert frames == [("steer", "queued", "第一条"), ("steer", "queued", "第二条"),
                      ("steer", "dropped", "第一条"), ("steer", "dropped", "第二条"), ("turn_error", None, None)]


def test_the_local_drop_leaves_the_translators_output_queue_to_its_own_thread(wired):
    """收场兜底在会话线程上翻「没插入」：不经翻译器的输出队列——读线程还没取走的输出原样留着，
    由读线程取走：一条不丢、一条不重，也不会被当成信封发出去。"""
    s = _busy(wired)
    assert s.steer_message("别动那个文件") == (True, None, "steer")
    pid = _steer_call(s)["commandId"]
    s._zc.push(_queued(pid, "别动那个文件", "turn-x"))
    assert _steer_frames(s) == [("steer", "queued")]
    pending = (Z.CH_STREAM, ("text_delta", "半句"))     # 读线程正要取走的一帧：直接摆进它的输出队列
    s._ztr._q.append(pending)
    s._turn_end(err=True, brief="进程没了")
    assert _steer_frames(s) == [("steer", "queued"), ("steer", "dropped"), ("turn_error", None)]
    assert s._ztr.drain() == [pending], "别的通道的输出还在队列里，没被收场兜底拿走"


def test_a_drop_that_blows_up_does_not_block_the_closing_frame(wired, monkeypatch):
    """翻「没插入」只是条目的收尾：它坏了终态帧照发，回合不会卡在忙。"""
    s = _busy(wired)
    assert s.steer_message("别动那个文件") == (True, None, "steer")
    pid = _steer_call(s)["commandId"]
    s._zc.push(_queued(pid, "别动那个文件", "turn-x"))

    def boom(turn=None):
        raise RuntimeError("等待表坏了")
    monkeypatch.setattr(s._ztr, "_drop_waiting_steers", boom)
    s._turn_end(err=True, brief="进程没了")
    assert _steer_frames(s) == [("steer", "queued"), ("turn_error", None)]


def test_kill_proc_emits_the_drop_outside_the_start_lock(wired, monkeypatch):
    """摘客户端是在启动锁里做的；翻出来的「没插入」出了锁再发——那把锁里不碰投影。"""
    from src.harness import session as sm
    s = _busy(wired)
    assert s.steer_message("别动那个文件") == (True, None, "steer")
    pid = _steer_call(s)["commandId"]
    s._zc.push(_queued(pid, "别动那个文件", "turn-x"))
    held, real = [], s.emit

    def spy(item):
        if item.get("kind") == "steer" and item.get("state") == "dropped":
            held.append(s._start_lock._is_owned())
        return real(item)
    monkeypatch.setattr(s, "emit", spy)
    sm.HarnessSession.kill_proc(s)
    assert held == [False], "「没插入」不许在启动锁里发"


def test_a_fallback_on_a_deleted_session_queues_nothing(wired):
    """会话已删除：基座没收下的插话不往队列里排——排了也没有人来发，只往账本里写。"""
    s = _busy(wired)
    s._zc.script["v4/command"] = ACK_NO
    s._closed = True
    try:
        assert s.steer_message("插一句") == (False, "会话已删除", None)
        assert s.queue_list() == []
        assert not [e for e in s.get_events_after(0) if (e.get("data") or e).get("kind") == "input_admitted"]
    finally:
        s._closed = False


def test_no_base_session_id_means_no_command(wired):
    """还没拿到基座的会话号：没有地方可插，按回落排队、不发命令。"""
    s = _busy(wired)
    sid, s.session_id = s.session_id, ""
    try:
        ok, err, how = s.steer_message("插一句")
        assert (ok, how) == (True, "queue") and "没有进行中的回复" in err
        assert not [m for m, _p in s._zc.calls if m == "v4/command"]
    finally:
        s.session_id = sid


# ---------------------------------------------------------------- 历史重建：回退之后从会话库合成

def test_history_draws_an_absorbed_steer_inside_its_turn_not_as_a_new_one(box, monkeypatch):
    """回退之后历史从会话库重建：被吸收的插话（行上带 guided）只出一行「已插入」，不出开口气泡、
    不开新回合——回合还是那一个（用户拍板「不是气泡、不是分割线」「如果新气泡，这算新回合了吧」）。"""
    from src.harness import v4rebuild as RB
    from src.eventlog.log import SessionEventLog
    iso = ["2026-03-01T00:%02d:00.000Z" % m for m in (1, 2, 3, 4)]
    rows = [{"role": "user", "text": "跑一下", "ts": iso[0]},
            {"role": "assistant", "text": "在跑", "ts": iso[1]},
            {"role": "user", "text": "别动那个文件", "ts": iso[2], "guided": True, "mid": "msg_s1"},
            {"role": "assistant", "text": "好", "ts": iso[3]}]
    monkeypatch.setattr(RB, "_history_rows", lambda s, u, head: list(rows))
    made = SessionEventLog("st-steer-synth")
    s = types.SimpleNamespace(sid="st-steer-synth", session_id=None, _turn_id="", busy=False, log=made)
    try:
        out = RB.synthesize_history(s, None, (), "")
    finally:
        made.store.journal.close()
    kinds = [e["kind"] for e in out]
    assert (kinds.count("turn_started"), kinds.count("turn_complete"), kinds.count("user_echo")) == (1, 1, 1), kinds
    steer, = [e for e in out if e["kind"] == "steer"]
    assert out.index(steer) == 3 and out[2]["data"]["message"]["content"][0]["text"] == "在跑", \
        "插话行留在它发出的位置上：%r" % (kinds,)
    assert (steer["data"], steer["turn"]) == (
        {"state": "drained", "id": "msg_s1", "text": "别动那个文件", "mid": "msg_s1"}, "h1")
    # 投影那一头：合成的信封与实时的「已插入」同形——一行插话行，与开口气泡同一个回合
    feed = F.V4Feed(epoch="e1")
    for i, e in enumerate(out, 1):
        feed.ingest(dict(e, seq=i))
    sr = [r for r in _rows(feed) if r["kind"] == "steer_input"]
    ur = [r for r in _rows(feed) if r["kind"] == "user_input"]
    assert len(sr) == 1 and (sr[0]["state"], sr[0]["mid"], sr[0]["text"]) == ("drained", "msg_s1", "别动那个文件")
    assert len(ur) == 1 and sr[0]["turnId"] == ur[0]["turnId"]


def test_history_with_a_steer_before_any_turn_puts_it_in_a_self_started_turn(box, monkeypatch):
    """快照从插话行开头、前面没有回合：没有回合开着时归到一个 CLI 自起的回合里（与别的内容行一样），
    投影有组头，这一行不丢。"""
    from src.harness import v4rebuild as RB
    from src.eventlog.log import SessionEventLog
    rows = [{"role": "user", "text": "别动那个文件", "ts": "2026-03-01T00:01:00.000Z", "guided": True, "mid": "msg_s1"},
            {"role": "assistant", "text": "好", "ts": "2026-03-01T00:02:00.000Z"}]
    monkeypatch.setattr(RB, "_history_rows", lambda s, u, head: list(rows))
    made = SessionEventLog("st-steer-lone")
    s = types.SimpleNamespace(sid="st-steer-lone", session_id=None, _turn_id="", busy=False, log=made)
    try:
        out = RB.synthesize_history(s, None, (), "")
    finally:
        made.store.journal.close()
    head, steer = out[0], out[1]
    assert (head["kind"], head["data"]["origin"]) == ("turn_started", "backgroundResult")
    assert (steer["kind"], steer["data"]["state"], steer["turn"]) == ("steer", "drained", "h1")
    assert out[-1]["kind"] == "turn_complete"


def _guided(mid, at, text, intent):
    """一条被回合吸收的插话在库里的样子：用户原话的消息，元数据里带着输入意图。"""
    from tests.helpers import zcode_testdb as tdb
    msg = tdb.user(mid, at, text)
    msg[1]["metadata"] = intent
    return msg


def test_the_store_marks_an_absorbed_steer_as_guided(tmp_path, monkeypatch):
    """基座把被吸收的插话当用户消息入库，只有元数据里记着：读源把它带出来，回放行上带 guided 与消息号。
    投递方式那一个字段优先（基座自己冷恢复只认它）；没有它再退回输入意图（固化的与老写法两种都认）。
    普通用户原话、停止后改排到下一回合才发出的那条都不带。"""
    from tests.helpers import zcode_testdb as tdb
    from src.harness import zcode_store as zs
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=[
        tdb.user("msg_u1", tdb.T0 + 1000, "跑一下"),
        _guided("msg_s1", tdb.T0 + 3000, "别动那个文件",
                {"conversationInputIntent": {"kind": "sendText", "steer": {"state": "guided"},
                                             "dispatch": {"state": "drained"}}}),
        _guided("msg_s2", tdb.T0 + 5000, "老写法的一条", {"inputIntent": {"admittedDelivery": "guide"}}),
        _guided("msg_s3", tdb.T0 + 7000, "停止后改排、下一回合才发出的",
                {"conversationInputIntent": {"steer": {"state": "fellBack", "reasonCode": "guide.turnInterrupted"}}}),
        tdb.user("msg_u4", tdb.T0 + 9000, "再跑一下"),
        # 被吸收时没带输入意图的插话：只有投递方式一个字段（与基座冷恢复同源的那一个）
        _guided("msg_s5", tdb.T0 + 11000, "没带意图的一条", {"turnSteerDelivery": "guide"}),
        # 投递方式说是独立成一轮：以它为准，哪怕意图里写着 guided
        _guided("msg_s6", tdb.T0 + 13000, "独立成一轮的",
                {"turnSteerDelivery": "queue", "inputIntent": {"admittedDelivery": "guide"}})])
    rows = zs.transcript_rows(tdb.SID, tdb.SESS)
    assert [(r["text"], r.get("guided"), r.get("mid")) for r in rows] == [
        ("跑一下", None, None), ("别动那个文件", True, "msg_s1"), ("老写法的一条", True, "msg_s2"),
        ("停止后改排、下一回合才发出的", None, None), ("再跑一下", None, None),
        ("没带意图的一条", True, "msg_s5"), ("独立成一轮的", None, None)]


def test_a_rewind_rebuild_from_the_store_keeps_the_turn_whole(tmp_path, monkeypatch, box):
    """真库 → 回放行 → 合成整条链：三问三答里夹一条被吸收的插话，重建出来还是三个回合、一条插话行。"""
    from tests.helpers import zcode_testdb as tdb
    from src.harness import v4rebuild as RB
    from src.eventlog.log import SessionEventLog
    from src.harness.transcript import transcript_lines
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=[
        tdb.user("msg_u1", tdb.T0 + 1000, "跑一下"), tdb.reply("msg_a1", tdb.T0 + 1200, "在跑"),
        _guided("msg_s1", tdb.T0 + 3000, "别动那个文件", {"conversationInputIntent": {"steer": {"state": "guided"}}}),
        tdb.reply("msg_a2", tdb.T0 + 4000, "好"),
        tdb.user("msg_u5", tdb.T0 + 10000, "再跑"), tdb.reply("msg_a5", tdb.T0 + 12000, "又好"),
        tdb.user("msg_u9", tdb.T0 + 20000, "又跑"), tdb.reply("msg_a9", tdb.T0 + 22000, "更好")])
    made = SessionEventLog(tdb.SID)
    s = types.SimpleNamespace(sid=tdb.SID, session_id=tdb.SESS, engine="zcode", _turn_id="", busy=False,
                              log=made, lineage=[], migrated_at=0, migrated_dropped=0, migrated_cut=0)
    try:
        lines = transcript_lines(s)
        assert [(l["role"], bool(l.get("guided"))) for l in lines] == [
            ("user", False), ("assistant", False), ("user", True), ("assistant", False),
            ("user", False), ("assistant", False), ("user", False), ("assistant", False)]
        out = RB.synthesize_history(s, None, (), "")
    finally:
        made.store.journal.close()
    kinds = [e["kind"] for e in out]
    assert (kinds.count("turn_started"), kinds.count("user_echo"), kinds.count("steer")) == (3, 3, 1), kinds
    assert [e["data"]["text"] for e in out if e["kind"] == "user_echo"] == ["跑一下", "再跑", "又跑"]


# ---------------------------------------------------------------- 路由

class _Fake(object):
    """路由只认会话的这几样。"""
    def __init__(self, busy, answer, alive=True, revive_ok=True, stop_answer=(True, None, None)):
        self.busy, self.answer, self.alive, self.revive_ok = busy, answer, alive, revive_ok
        self.stop_answer = stop_answer
        self.steer_calls, self.send_calls, self.revive_calls, self.stop_calls = [], [], [], []

    def steer_message(self, text):
        self.steer_calls.append(text)
        return self.answer

    def send_message(self, text):
        self.send_calls.append(text)
        return (True, None)

    def stop_work(self, kind, ident):
        self.stop_calls.append((kind, ident))
        return self.stop_answer

    def revive_if_dead(self):
        self.revive_calls.append(1)
        self.alive = self.revive_ok
        return self.revive_ok

    def queue_list(self):
        return [{"id": "q1", "text": "排队的"}]


@pytest.fixture
def client(monkeypatch):
    from flask import Flask
    from src.harness import routes as rt
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    holder = {}
    monkeypatch.setattr(rt, "_get_or_create", lambda sid: holder.get(sid))
    return app.test_client(), holder


def test_the_route_steers_a_busy_session(client):
    c, holder = client
    holder[WSID] = s = _Fake(True, (True, None, "steer"))
    r = c.post("/api/harness/steer", json={"sid": WSID, "text": "别动那个文件"})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "err": None, "how": "steer"}
    assert s.steer_calls == ["别动那个文件"] and s.send_calls == []


def test_the_route_sends_normally_when_the_session_is_idle(client):
    c, holder = client
    holder[WSID] = s = _Fake(False, (True, None, "steer"))
    r = c.post("/api/harness/steer", json={"sid": WSID, "text": "跑一下"})
    assert r.get_json() == {"ok": True, "err": None, "how": "send"}
    assert s.send_calls == ["跑一下"] and s.steer_calls == [] and s.revive_calls == []


def test_the_route_brings_the_process_back_before_sending_normally(client):
    """会话不忙、进程不在：与 /send 同一口径，先复活再发；复活不了就照 /send 的话回绝。"""
    c, holder = client
    holder[WSID] = s = _Fake(False, (True, None, "steer"), alive=False)
    r = c.post("/api/harness/steer", json={"sid": WSID, "text": "跑一下"})
    assert r.get_json() == {"ok": True, "err": None, "how": "send"}
    assert s.revive_calls == [1] and s.send_calls == ["跑一下"]
    holder[WSID] = dead = _Fake(False, (True, None, "steer"), alive=False, revive_ok=False)
    r = c.post("/api/harness/steer", json={"sid": WSID, "text": "跑一下"})
    assert r.status_code == 400 and "会话已失效" in r.get_json()["err"]
    assert dead.revive_calls == [1] and dead.send_calls == []


def test_the_route_reports_the_fallback_with_the_queue(client):
    c, holder = client
    holder[WSID] = s = _Fake(True, (True, "这一回合不可插话，已改为排队", "queue"))
    r = c.post("/api/harness/steer", json={"sid": WSID, "text": "插一句"})
    assert r.get_json() == {"ok": True, "err": "这一回合不可插话，已改为排队", "how": "queue",
                            "queue": [{"id": "q1", "text": "排队的"}]}


@pytest.mark.parametrize("body, why", [
    ({"sid": WSID, "text": "   "}, "消息为空"),
    ({"sid": WSID, "text": "看图", "images": ["a.png"]}, "不能插话"),
    ({"sid": WSID, "text": "看文件", "files": ["a.pdf"]}, "不能插话"),
])
def test_the_route_refuses_what_cannot_be_steered(client, body, why):
    c, holder = client
    holder[WSID] = s = _Fake(True, (True, None, "steer"))
    r = c.post("/api/harness/steer", json=body)
    assert r.status_code == 400 and why in r.get_json()["err"]
    assert s.steer_calls == []


def test_the_route_answers_404_for_an_unknown_session(client):
    c, _holder = client
    r = c.post("/api/harness/steer", json={"sid": "nope", "text": "插一句"})
    assert r.status_code == 404 and r.get_json()["ok"] is False


# ---------------------------------------------------------------- 登记

def test_the_event_type_is_registered_and_the_row_kind_is_known():
    from src.eventlog import types as ET
    from src.eventlog.types import SessionEventType, type_for_kind
    from src.harness import v4proto as P
    assert type_for_kind("steer") == SessionEventType.STEER == "steer"
    # type_for_kind 对没登记的也兜底成同名，行为上分不出有没有登记：对照表本身要有人看着
    assert ET._KIND_TO_TYPE.get("steer") == SessionEventType.STEER
    assert "steer_input" in P.ROW_KINDS
    assert F.V4Feed._HANDLERS["steer"] is F.V4Feed._on_steer
    assert Z.ZcodeTranslator._MAIN["turn.steerQueued"] is Z.ZcodeTranslator._on_steer_queued
    assert Z.ZcodeTranslator._MAIN["turn.steerDrained"] is Z.ZcodeTranslator._on_steer_drained


# ---------------------------------------------------------------- 停止后台工作（主停止只停前台）

STOP_ACK = {"commandId": "x", "status": "accepted", "revisionAtDecision": 16, "memoryEnabled": False}
STOP_ALREADY = {"status": "failed", "reasonCode": "fault.command.subagentStopRejected.not_running",
                "message": "agent_x was not stopped: background_task_not_running"}
CANCEL_ALREADY = {"status": "failed", "reasonCode": "fault.command.backgroundWorkCancelRejected.not_running"}
STOP_REJECTED = {"status": "rejected", "reasonCode": "proto.invalidPayload", "message": "executionId is required"}


def _spawn_bg(wired, aid="agent-1", call="call_sub", exec_id="exec_1"):
    """起会话、派一个后台子代理：主回合收口，登记表里留着它（代理号 + 基座给这一次执行的号）。"""
    s = wired.session
    s.start()
    s.send_message("派个子代理去查")
    s._zc.push(_started(), _ev("session.updated", {
        "agentId": aid, "childSessionId": s.session_id + "::" + aid, "parentToolCallId": call,
        "agentType": "Explore", "description": "查资料", "background": True, "executionId": exec_id}, "turn_1"),
        _ev("turn.completed", {"resultType": "success", "response": "已派出"}, "turn_1"))
    assert s.busy is False and bool(s._bg_tasks) is True
    s._zc.calls.clear()
    return s


def test_stopping_a_background_subagent_sends_stop_with_both_ids(wired):
    """停后台子代理：stopSubagent 要带 taskId（代理号）与 executionId 两个，缺一个基座就拒。登记表里存着这次
    执行的号——这是只有本次运行派出的才停得了的原因。登记不在这里摘：停成什么样由基座随后推的终态事件画。"""
    s = _spawn_bg(wired)
    s._zc.script["v4/command"] = STOP_ACK
    assert s.stop_work("subagent", "agent-1") == (True, None, None)
    cmd = _steer_call(s)
    assert (cmd["type"], cmd["payload"]) == ("stopSubagent", {"taskId": "agent-1", "executionId": "exec_1"})
    assert (cmd["sessionId"], cmd["clientId"]) == (s.session_id, "frontend-console")
    assert cmd["workspace"] == {"workspacePath": s.cwd, "workspaceKey": s.cwd}
    assert bool(s._bg_tasks) is True, "基座收下了也不动登记表：终态由它随后推的事件落"
    # 调用号也认：面板与流里交给后端的键两种都有
    assert s.stop_work("subagent", "call_sub") == (True, None, None)
    assert _steer_call(s)["payload"] == {"taskId": "agent-1", "executionId": "exec_1"}


def test_an_already_stopped_one_counts_as_done_and_unregisters(wired, monkeypatch):
    """基座说它已经不在跑 / 不认识它：用户要的结果已经在了，照成功回、note 带一句；登记顺手摘掉，
    并让读模型紧跟的那一次查询去问目录——面板上那一行由目录挪到已结束。这里不合成终态帧。"""
    from src.harness import subagent_readmodel as rm
    pokes = []
    monkeypatch.setattr(rm, "poke_catalog", pokes.append)
    s = _spawn_bg(wired)
    s._zc.script["v4/command"] = STOP_ALREADY
    assert s.stop_work("subagent", "agent-1") == (True, None, "它已经停了")
    assert bool(s._bg_tasks) is False
    assert not [e for e in s.get_events_after(0) if (e.get("data") or e).get("kind") == "subagent_result"], \
        "不在这里合成终态帧：状态以基座为准"
    assert pokes == [s.sid], "已经停了也让读模型下一次查询去问目录：那一行等目录收场"
    # 基座不认识这个执行号，也是「已经停了」
    s = _spawn_bg(wired)
    s._zc.script["v4/command"] = {"status": "failed",
                                  "reasonCode": "fault.command.subagentStopRejected.not_found"}
    assert s.stop_work("subagent", "agent-1") == (True, None, "它已经停了")
    assert bool(s._bg_tasks) is False


def test_a_resumed_agent_keeps_only_its_newest_round_and_stops_by_it(wired, monkeypatch):
    """同一个代理号被续派过：登记表只留最新那一轮（上一轮靠它自己的终态事件摘，丢了也不留）。
    真有两条并存时（旧登记直接写进来的），停它拿最新那一轮的执行号、有号的优先——旧的说的是上一轮
    的执行，拿它去停基座回「不在跑」，在跑的却没停。停有了结果（收下 / 已经停了）都让读模型下一次
    查询去问目录。"""
    from src.harness import subagent_readmodel as rm
    pokes = []
    monkeypatch.setattr(rm, "poke_catalog", pokes.append)
    s = _spawn_bg(wired, aid="agent-1", call="call_old", exec_id="exec_old")
    s._zc.push(_ev("session.updated", {
        "agentId": "agent-1", "childSessionId": s.session_id + "::agent-1", "parentToolCallId": "call_new",
        "agentType": "Explore", "description": "续派", "background": True, "executionId": "exec_new"}, "turn_1"))
    assert list(s._bg_tasks) == ["call_new"], "续派进来：上一轮的登记摘掉"
    s._zc.script["v4/command"] = STOP_ACK
    assert s.stop_work("subagent", "call_old") == (False, "这个子代理停不了：只有本次运行派出的后台子代理才有停止的凭据", None)
    assert s.stop_work("subagent", "agent-1") == (True, None, None)
    assert _steer_call(s)["payload"] == {"taskId": "agent-1", "executionId": "exec_new"}
    assert pokes == [s.sid], "收下了也让读模型下一次查询去问目录"
    # 两条并存（上一轮的终态事件丢了、登记被别处留下）：最新且有号的那条
    s._bg_tasks.clear()
    s._bg_tasks["call_new"] = {"t0": 9.0, "desc": "续派", "aid": "agent-1", "task_id": "agent-1", "exec_id": "exec_new"}
    s._bg_tasks["call_old"] = {"t0": 1.0, "desc": "首派", "aid": "agent-1", "task_id": "agent-1", "exec_id": "exec_old"}
    s._zc.script["v4/command"] = STOP_ALREADY
    assert s.stop_work("subagent", "agent-1") == (True, None, "它已经停了")
    assert _steer_call(s)["payload"]["executionId"] == "exec_new"
    assert list(s._bg_tasks) == ["call_old"], "摘的是发出去的那一条"
    # 两条并存而旧的一条没有执行号：取有号的那条，不被旧的挡成「停不了」
    s._bg_tasks["call_new"] = {"t0": 9.0, "desc": "续派", "aid": "agent-1", "task_id": "agent-1", "exec_id": "exec_new"}
    s._bg_tasks["call_old"]["exec_id"] = ""
    s._zc.calls.clear()
    assert s.stop_work("subagent", "agent-1") == (True, None, "它已经停了")
    assert _steer_call(s)["payload"]["executionId"] == "exec_new"
    assert list(s._bg_tasks) == ["call_old"]


def test_a_late_result_of_the_previous_round_spares_the_running_one(wired):
    """续派之后上一轮的终态事件才到：带调用号的终态只摘它自己那一条——上一轮的登记续派时已经摘了，
    这时不能按代理号摘，会把在跑的那一轮也摘掉（闲置回收到点就把还在干活的会话收掉）。不带调用号
    的通知才按代理号摘全部。"""
    s = _spawn_bg(wired, aid="agent-1", call="call_old", exec_id="exec_old")
    c = s._zc
    c.push(_ev("session.updated", {
        "agentId": "agent-1", "childSessionId": s.session_id + "::agent-1", "parentToolCallId": "call_new",
        "agentType": "Explore", "description": "续派", "background": True, "executionId": "exec_new"}, "turn_1"))
    assert list(s._bg_tasks) == ["call_new"]
    c.push(_ev("session.updated", {
        "agentId": "agent-1", "childSessionId": s.session_id + "::agent-1", "parentToolCallId": "call_old",
        "status": "completed"}, "turn_1"))            # 上一轮的终态晚到
    assert list(s._bg_tasks) == ["call_new"] and s.bg_busy() is True, "在跑的那一轮不能被摘"
    assert s.stop_handles() == {"subagent": ["agent-1"], "bash": []}
    s.note_sub_result({"kind": "subagent_result", "task_id": "agent-1", "aid": "agent-1", "ok": True})
    assert s._bg_tasks == {} and s.bg_busy() is False, "不带调用号的通知：按代理号摘全部"


def test_odd_answers_do_not_raise(wired):
    """应答不是字典、字段不是字符串：读得出来、不抛——认不出成功也认不出「已经停了」的原话透出。"""
    s = _spawn_bg(wired)
    s._zc.script["v4/command"] = "accepted?"
    assert s.stop_work("subagent", "agent-1") == (False, "没说原因", None)
    s._zc.script["v4/command"] = {"status": 0, "message": 500}
    ok, err, note = s.stop_work("subagent", "agent-1")
    assert (ok, note, err) == (False, None, "500")
    s._zc.script["v4/command"] = {"status": "failed", "reasonCode": 404}
    assert s.stop_work("subagent", "agent-1")[1] == "404"
    assert bool(s._bg_tasks) is True, "认不出「已经停了」就不摘登记"


def test_a_rejected_stop_passes_the_reason_through_and_keeps_the_registry(wired):
    s = _spawn_bg(wired)
    s._zc.script["v4/command"] = STOP_REJECTED
    assert s.stop_work("subagent", "agent-1") == (False, "proto.invalidPayload：executionId is required", None)
    assert bool(s._bg_tasks) is True
    # 应答里只有话没有码
    s._zc.script["v4/command"] = {"status": "failed", "message": "runtime is busy"}
    assert s.stop_work("subagent", "agent-1") == (False, "runtime is busy", None)


def test_a_stop_the_base_never_answers_fails_without_touching_the_registry(wired):
    s = _spawn_bg(wired)
    s._zc.script["v4/command"] = RuntimeError("pipe closed")
    ok, err, note = s.stop_work("subagent", "agent-1")
    assert (ok, note) == (False, None) and err.startswith("基座没应答（")
    assert bool(s._bg_tasks) is True
    # 进程不在：不发命令
    s.alive = False
    s._zc.calls.clear()
    assert s.stop_work("subagent", "agent-1")[0] is False and not [m for m, _p in s._zc.calls]


def test_only_work_dispatched_in_this_run_can_be_stopped(wired):
    """停止命令要凭基座给这一次执行的号，号只在登记表里：没登记的、登记了但基座没给号的，都停不了、原话说清；
    不认识的种类不发命令。"""
    s = _spawn_bg(wired, exec_id="")
    assert s.stop_work("subagent", "agent-1") == (False, "基座没给这个子代理的执行号，停不了", None)
    assert s.stop_work("subagent", "agent_nobody") == (
        False, "这个子代理停不了：只有本次运行派出的后台子代理才有停止的凭据", None)
    assert s.stop_work("bash", "call_nobody") == (False, "这条后台命令不在运行", None)
    assert s.stop_work("team", "x") == (False, "不认识要停的东西", None)
    assert not [m for m, _p in s._zc.calls], "停不了的不去撞基座"
    assert s.stop_handles() == {"subagent": [], "bash": []}


def test_stopping_a_background_shell_cancels_by_the_base_work_id(wired):
    """停后台命令：cancelBackgroundWork 认的是基座给这条后台工作的号（workId），不是工具调用号。"""
    s = wired.session
    s.start()
    s._zc.push(_ev("session.updated", {"taskKind": "bash", "taskId": "exec_b1", "toolCallId": "call_b",
                                       "status": "running", "command": "sleep 100"}, "turn_1"))
    s._zc.calls.clear()
    s._zc.script["v4/command"] = STOP_ACK
    assert s.stop_work("bash", "call_b") == (True, None, None)
    cmd = _steer_call(s)
    assert (cmd["type"], cmd["payload"]) == ("cancelBackgroundWork", {"workId": "exec_b1"})
    assert s.bg_busy() is True
    s._zc.script["v4/command"] = CANCEL_ALREADY
    assert s.stop_work("bash", "call_b") == (True, None, "它已经停了")
    assert s.bg_busy() is False
    # 登记时没带号的后台命令：停不了
    s.note_bg_started("call_c", "等一会儿", "sleep 5", 0)
    assert s.stop_work("bash", "call_c") == (False, "基座没给这条后台命令的号，停不了", None)


def test_stop_handles_list_what_can_be_stopped(wired):
    """/agents 的停止键照这份清单画：有代理号 + 执行号的后台子代理、有号的后台命令。"""
    s = _spawn_bg(wired)
    s._zc.push(_ev("session.updated", {"taskKind": "bash", "taskId": "exec_b1", "toolCallId": "call_b",
                                       "status": "running", "command": "sleep 100"}, "turn_1"),
               _ev("session.updated", {"agentId": "agent-2", "childSessionId": s.session_id + "::agent-2",
                                       "parentToolCallId": "call_sub2", "agentType": "Explore",
                                       "description": "没执行号", "background": True}, "turn_1"))
    s.note_bg_started("call_c", "等一会儿", "sleep 5", 0)
    assert s.stop_handles() == {"subagent": ["agent-1"], "bash": ["call_b"]}
    # 停下之后出清单
    s._zc.push(_ev("session.updated", {"agentId": "agent-1", "childSessionId": s.session_id + "::agent-1",
                                       "parentToolCallId": "call_sub", "status": "stopped"}, "turn_1"))
    assert s.stop_handles() == {"subagent": [], "bash": ["call_b"]}


def test_the_route_stops_work(client):
    c, holder = client
    holder[WSID] = s = _Fake(False, (True, None, "steer"))
    r = c.post("/api/harness/work_stop", json={"sid": WSID, "kind": "subagent", "id": "agent-1"})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "err": None}
    r = c.post("/api/harness/work_stop", json={"sid": WSID, "kind": "bash", "id": " call_b "})
    assert r.get_json() == {"ok": True, "err": None}
    assert s.stop_calls == [("subagent", "agent-1"), ("bash", " call_b ")]
    s.stop_answer = (True, None, "它已经停了")
    assert c.post("/api/harness/work_stop", json={"sid": WSID, "kind": "bash", "id": "call_b"}).get_json() == {
        "ok": True, "err": None, "note": "它已经停了"}
    s.stop_answer = (False, "基座没应答（timeout）", None)
    r = c.post("/api/harness/work_stop", json={"sid": WSID, "kind": "bash", "id": "call_b"})
    assert r.status_code == 400 and r.get_json() == {"ok": False, "err": "基座没应答（timeout）"}
    assert c.post("/api/harness/work_stop", json={"sid": WSID, "kind": "team", "id": "x"}).status_code == 400
    assert c.post("/api/harness/work_stop", json={"sid": "nope", "kind": "bash", "id": "x"}).status_code == 404
    assert len(s.stop_calls) == 4, "不认识的种类、不存在的会话都没到会话"


def test_the_agents_route_lists_what_can_be_stopped(client, monkeypatch):
    """/agents 的应答带 stop：前端照它画停止键。"""
    from flask import Flask
    from src.harness import routes as rt
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    holder = {}
    monkeypatch.setattr(rt, "_get_or_create", lambda sid: holder.get(sid))
    holder[WSID] = s = _Fake(False, (True, None, "steer"))
    s.stop_handles = lambda: {"subagent": ["agent-1"], "bash": ["call_b"]}
    proj = {"agents": {"agent-1": {"agentId": "agent-1", "status": "running"}}, "tidMap": {"call_sub": "agent-1"}, "rev": 3}
    import src.harness.subagent_readmodel as rm
    monkeypatch.setattr(rm, "get_model", lambda sid, projects_root=None: type("M", (), {"refresh": lambda self, x: proj})())
    r = app.test_client().get("/api/harness/agents?sid=" + WSID)
    assert r.get_json() == {"ok": True, "agents": proj["agents"], "tidMap": proj["tidMap"], "rev": 3,
                            "stop": {"subagent": ["agent-1"], "bash": ["call_b"]}}
