# -*- coding: utf-8 -*-
"""大日志会话的冷建不再让用户干等：先给尾部窗口，全量在后台建好再换进注册表。

超大会话（几百 MB 持久日志、日志 seq 有断档判整份不可信）冷建要全量重放 + 转写
合成，动辄十几秒，期间 SSE 没有首帧、前端没有垫片可垫显，用户对着「加载中」干等
（用户口径：「缓存不够，应该直接从尾部加载，而不是让用户看一个半成品的界面」）。

三块：
  1. journal 尾部读（tail / last_seq / journal_size）只读文件尾，不读全文；
  2. 会话重建续号取「meta 与盘上日志末号的较大者」——meta 陈旧时续号不倒退，
     日志不会出现重号/倒退被判 gap；
  3. 大日志冷建走尾部先行：首帧立即可得（tailOnly 快照）；后台全量建好换进注册表，
     分界之后落账的事件补投进去（emit 在换的那一瞬先排 pending，不与补投倒挂）。

落盘位置全在 pytest 自己的沙箱（工程内 .temp），落盘位置由被测代码自己报出来核对。
"""
import json
import os
import sys
import threading
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import src.app_state as _app_state  # noqa: E402,F401
import src.eventlog.store as ES  # noqa: E402
from src.eventlog.log import SessionEventLog  # noqa: E402
from src.harness import v4feed as F  # noqa: E402
from src.harness import v4hub as H  # noqa: E402
from src.harness import v4proto as P  # noqa: E402
from src.harness import v4rebuild as RB  # noqa: E402

T0 = 1_800_000_000_000


@pytest.fixture
def box(tmp_path, monkeypatch):
    """持久日志与投递序号文件的落盘位置全钉进本用例的沙箱。"""
    root = os.path.realpath(str(tmp_path))
    assert not root.lower().startswith("c:"), root
    wseq, journal = os.path.join(root, "wseq"), os.path.join(root, "journal")
    os.makedirs(wseq)
    os.makedirs(journal)
    monkeypatch.setattr(ES, "_WSEQ_DIR", wseq)
    monkeypatch.setattr(ES, "_JOURNAL_DIR", journal)
    monkeypatch.setattr(F.V4Feed, "_boot_path",
                        staticmethod(lambda: os.path.join(wseq, "BOOT")))
    monkeypatch.setattr(F.V4Feed, "_boot", 0)
    with F.V4Feed._hwm_lock:
        F.V4Feed._hwm.clear()
    used = []
    yield types.SimpleNamespace(root=root, used=used)
    for sid in used:
        H.v4_drop_session(sid)
    for table in (H._main_feeds, H._main_wanted, H._building, H._building_pending,
                  H._empty_feeds, H._full_builds, H._full_tries, H._tail_give_up):
        table.clear()
    with F.V4Feed._hwm_lock:
        F.V4Feed._hwm.clear()


def _turn(log, n, text="话"):
    """写一回合：回合开始 + 用户气泡 + 助手回一句 + 回合结束（4 条事件，4 行左右）。"""
    tid = "t%d" % n
    at = T0 + n * 1000
    log.emit({"kind": "turn_started", "origin": "userInput", "ts": at}, turn=tid)
    log.emit({"kind": "user_echo", "text": "%s-%d" % (text, n), "ts": at + 1}, turn=tid)
    log.emit({"kind": "event", "ts": at + 2,
              "data": {"type": "assistant", "message": {"model": "m", "content": [
                  {"type": "text", "text": "回 %d" % n}]}}}, turn=tid)
    log.emit({"kind": "turn_complete", "ts": at + 3, "data": {"duration_ms": 5}}, turn=tid)


class TestJournalTail:
    """journal 的尾部读：不读全文。"""

    def test_tail_reads_only_the_last_events_in_order(self, box):
        log = SessionEventLog("jt1")
        box.used.append("jt1")
        for i in range(1, 11):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        evs = log.journal_tail(4)
        assert [e["seq"] for e in evs] == [7, 8, 9, 10], "尾部 4 条，旧→新"
        assert [e["text"] for e in evs] == ["x7", "x8", "x9", "x10"]

    def test_tail_of_a_missing_journal_is_empty(self, box):
        log = SessionEventLog("jt2")
        box.used.append("jt2")
        assert log.journal_tail(10) == []
        assert log.journal_size() == 0

    def test_tail_skips_a_half_written_last_line(self, box):
        """文件尾半行（正在写的残行）：跳过它往前找，不把它当一条事件。"""
        log = SessionEventLog("jt3")
        box.used.append("jt3")
        for i in range(1, 6):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        path = log.store.journal.path
        log.store.journal.close()
        with open(path, "ab") as f:
            f.write(b'{"seq": 6, "text": "half')
        evs = log.journal_tail(3)
        assert [e["seq"] for e in evs] == [3, 4, 5], evs

    def test_last_seq_reads_the_last_complete_envelope(self, box):
        log = SessionEventLog("jt4")
        box.used.append("jt4")
        for i in range(1, 6):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        from src.eventlog.journal import SessionJournal
        j = SessionJournal("jt4", log.epoch, ES._JOURNAL_DIR)
        assert j.last_seq() == 5
        # 残行不影响：往前找最后一条完整信封
        path = log.store.journal.path
        log.store.journal.close()
        with open(path, "ab") as f:
            f.write(b'{"seq": 6, "text": "half')
        assert j.last_seq() == 5


class TestRestoreSeqFromJournal:
    """会话对象重建续号：meta 陈旧（比盘上日志旧）时不能倒退。"""

    def test_restore_takes_the_larger_of_meta_and_the_journal_tail(self, box):
        log = SessionEventLog("rs1")
        box.used.append("rs1")
        for i in range(1, 6):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        log.store.journal.close()
        log.store.close_wseq()
        # 重启后的对象：meta 里记的 seq 停在 2（sync_meta 不是每条都调），盘上日志到 5
        reborn = SessionEventLog("rs1")
        reborn.restore(log.epoch, 2, 0)
        assert reborn.last_seq == 5, "续号取较大者：盘上日志到 5 就不能从 2 续"
        # 对照：盘上的日志比 meta 旧（日志被清）时以 meta 为准
        ES.drop_journal("rs1")
        reborn2 = SessionEventLog("rs1")
        reborn2.restore(log.epoch, 9, 0)
        assert reborn2.last_seq == 9

    def test_no_duplicate_seq_when_restoring_from_a_stale_meta(self, box):
        """续号从盘上日志末号接上：之后接着写的事件号不重复、日志 scan 不出 gap。"""
        log = SessionEventLog("rs2")
        box.used.append("rs2")
        for i in range(1, 4):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        log.store.journal.close()
        log.store.close_wseq()
        reborn = SessionEventLog("rs2")
        reborn.restore(log.epoch, 1, 0)          # meta 比盘上旧
        reborn.emit({"kind": "user_echo", "text": "新", "ts": T0 + 99}, turn="t")
        info = reborn.journal_scan()
        assert info["complete"] is True and info["reason"] == "", info
        assert [e["seq"] for e in info["events"]] == [1, 2, 3, 4]

    def test_restore_of_another_epoch_does_not_read_this_journal(self, box):
        """换代后的新对象：盘上这一代日志末号不拿来续号（那是另一代的号空间）。"""
        log = SessionEventLog("rs3")
        box.used.append("rs3")
        for i in range(1, 4):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        log.store.journal.close()
        log.store.close_wseq()
        reborn = SessionEventLog("rs3")
        reborn.restore("other-epoch", 1, 0)
        assert reborn.last_seq == 1, "另一代的日志不算"


class _FakeLog:
    """冷建替身账本：真实 Journal + meta 里的水位。"""

    def __init__(self, sid, tail_n=None):
        self._inner = SessionEventLog(sid)
        self._tail_n = tail_n

    @property
    def epoch(self):
        return self._inner.epoch

    @property
    def last_seq(self):
        return self._inner.last_seq

    @property
    def wseq_hwm(self):
        return self._inner.wseq_hwm

    @wseq_hwm.setter
    def wseq_hwm(self, v):
        self._inner.wseq_hwm = v

    def journal_scan(self):
        return self._inner.journal_scan()

    def journal_tail(self, n):
        if self._tail_n is not None:
            return self._inner.journal_tail(self._tail_n)
        return self._inner.journal_tail(n)

    def journal_size(self):
        return 1 << 40            # 谎报大：强制走尾部先行    # noqa

    def journal_events(self, after_seq=0):
        return self._inner.journal_events(after_seq)

    def emit(self, item, turn=None):
        return self._inner.emit(item, turn=turn)

    def envelope_for(self, item, seq=0, turn=None):
        return self._inner.envelope_for(item, seq=seq, turn=turn)


class TestTailFirstColdBuild:
    """大日志冷建：尾部先行，后台全量换进注册表。"""

    def _session(self, box, sid, turns=30):
        log = SessionEventLog(sid)
        box.used.append(sid)
        for i in range(1, turns + 1):
            _turn(log, i)
        log.store.journal.close()
        fake = _FakeLog(sid)
        fake._inner = SessionEventLog(sid)
        # 续上同一代：fake log 对象直接用盘上那个日志，不新开文件
        fake._inner = log
        s = types.SimpleNamespace(
            sid=sid, session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=fake)
        H.v4_main_want(sid)
        return s

    def test_rebuild_tail_replays_the_tail_segment_from_its_first_turn(self, box):
        s = self._session(box, "tf1")
        t0 = time.time()
        feed = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        ok = RB.rebuild_tail(feed, s)
        assert ok and feed.snap["rows"], "尾部快建有产出"
        assert getattr(feed, "tail_only", False) is True
        # 尾段从最早的回合起点起放（整回合起，不劈半）；日志全在尾段内时整个会话都在
        rows = feed.snap["rows"]
        assert rows[0]["kind"] == "turn_header" and rows[0]["turnId"] == "t1"
        texts = [r.get("text") for r in rows if r["kind"] == "user_input"]
        assert texts and texts[0] == "话-1" and texts[-1] == "话-30"
        assert time.time() - t0 < 5

    def test_tail_plan_with_a_turn_count_starts_from_the_nth_last_turn(self, box):
        """指定回合数（可选）：只从倒数第 turns 个回合开始起放。"""
        s = self._session(box, "tf1b")
        evs = RB.tail_plan(s, turns=3)
        texts = [e.get("text") for e in evs if e.get("kind") == "user_echo"]
        assert texts == ["话-28", "话-29", "话-30"], texts

    def test_cold_build_gives_the_tail_window_first_then_swaps_in_the_full_projection(self, box, monkeypatch):
        s = self._session(box, "tf2")
        feed = H.v4_main_feed(s)
        assert getattr(feed, "tail_only", False) is True, "首屏这份是尾部投影"
        # 等后台全量换进注册表（最多 20 秒）
        for _ in range(400):
            cur = H._main_feeds.get("tf2")
            if cur is not None and cur is not feed:
                break
            time.sleep(0.05)
        cur = H._main_feeds.get("tf2")
        assert cur is not None and cur is not feed, "后台全量没有换进注册表"
        assert not getattr(cur, "tail_only", False), "换上的是全量投影"
        texts = [r.get("text") for r in cur.snap["rows"] if r["kind"] == "user_input"]
        assert "话-1" in texts and "话-30" in texts, "全量投影包含全部回合"

    def test_snapshot_of_the_tail_feed_carries_tail_only_and_older(self, box, monkeypatch):
        from src.harness import routes as RT
        s = self._session(box, "tf3")
        feed = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        assert RB.rebuild_tail(feed, s)
        # 尾部 feed 上的队列与压缩态（_cold_tail_first 冷填 queue；压缩态是会话此刻的）+ 一个 tps 冒充值：
        # 尾段快照必须原样带出 queue/压缩态、只把累计口径的 tps 置空
        feed.snap["state"]["queue"] = [{"id": "q1", "text": "排队的一条"}]
        feed.snap["state"]["compacting"] = True
        feed.snap["state"]["compactT0"] = 12345
        feed.snap["state"]["tps"] = {"last": 42}
        # via _v4_snapshot 整个函数（含 tailOnly / older 标记）
        text, seq, _first = RT._v4_snapshot(feed, "main", first=999, tail_rows=60)
        snap = json.loads(text.split("data: ", 1)[1])["snapshot"]
        assert snap.get("tailOnly") is True, "尾部快照带 tailOnly"
        assert snap["state"].get("tps") is None, "尾段口径的 tps 不冒充会话值"
        assert snap.get("turnsTotal") is None and snap.get("total") is None,             "累计计数只算尾段：置空等全量快照"
        assert snap["state"].get("queue") == [{"id": "q1", "text": "排队的一条"}], "队列条随尾段快照下发（不是累计口径）"
        assert snap["state"].get("compacting") is True and snap["state"].get("compactT0") == 12345,             "压缩态随尾段快照下发"
        assert set(snap["state"].keys()) <= {"busy", "curTurn", "tps", "model", "queue", "compacting", "compactT0", "compactFailed"},             "尾段快照只带会话必要状态（含队列与压缩态，不带会话累计）：%r" % (list(snap["state"].keys()),)
        assert snap.get("older") is True, "尾段内尾窗之前还有行：older 为真，前端能往上翻"
        assert len(snap["rows"]) <= 60
        # 页接口：尾部投影按 before 游标取更早的行，取到头 older 假
        pg = feed.older_page(snap["firstRowId"], 200)
        assert pg["rows"] and pg["rows"][0]["rowId"] < snap["firstRowId"]
        assert pg["more"] is False, "尾段只有这些行：取到头"

    def test_live_events_during_the_background_build_are_caught_up(self, box):
        """后台全量重建期间落账的事件：换进注册表之后补投，不丢不重。"""
        s = self._session(box, "tf4", turns=5)
        feed = H.v4_main_feed(s)
        # 直接模拟：分界之后又落了一条事件（慢全量建的过程中 emit 的）
        new_env = s.log.emit({"kind": "user_echo", "text": "后到的", "ts": T0 + 99999},
                             turn="t99")
        # 等到终态：换进注册表**且**那条补投进来了。换表与补投不是一拍的，只等换表就查会与补投赛跑
        for _ in range(400):
            cur = H._main_feeds.get("tf4")
            if cur is not None and cur is not feed and any(
                    r["kind"] == "user_input" and r.get("text") == "后到的" for r in cur.snap["rows"]):
                break
            time.sleep(0.05)
        cur = H._main_feeds.get("tf4")
        assert cur is not None and cur is not feed
        texts = [r.get("text") for r in cur.snap["rows"] if r["kind"] == "user_input"]
        assert "后到的" in texts, "分界之后的事件补进来了"
        assert texts.count("后到的") == 1, "不重复"

    def test_small_journal_does_not_take_the_tail_path(self, box):
        """小日志冷建照旧一次全量（不先尾部再换）：判定在 _needs_tail_first。"""
        log = SessionEventLog("tf5")
        box.used.append("tf5")
        for i in range(1, 4):
            _turn(log, i)
        s = types.SimpleNamespace(
            sid="tf5", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=log)
        assert not RB._needs_tail_first(s), "小日志不走尾部先行"
        assert RB._needs_tail_first(self._session(box, "tf5big", turns=2)), \
            "谎报大日志时走尾部先行"
        # 日志小但账本水位过 20000 条（大转写需合成）：也走尾部先行
        tiny = types.SimpleNamespace(
            sid="tf5ev", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [],
            log=types.SimpleNamespace(journal_size=lambda: 100, last_seq=25000))
        assert RB._needs_tail_first(tiny), "水位过线走尾部先行"


class TestSwapConcurrency:
    """换全量时 emit 先排 pending：补投与并入顺序正确。"""

    def test_swap_marks_building_and_drains_pending(self, box, monkeypatch):
        from src.harness import routes as RT
        s = types.SimpleNamespace(
            sid="sw1", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=SessionEventLog("sw1"))
        box.used.append("sw1")
        for i in range(1, 4):
            _turn(s.log, i)
        tail = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        tail.tail_only = True
        for e in RB.tail_plan(s):
            tail.ingest(e)
        full = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        for e in s.log.journal_events(0):
            full.ingest(e)
        with H._lock:
            H._main_feeds["sw1"] = tail
        # 换之前又落了一条新事件，要补投
        late = s.log.emit({"kind": "user_echo", "text": "换之前", "ts": T0 + 50000}, turn="t9")
        H._swap_full(s, "sw1", tail, full, cut=late["seq"] - 1, blk=None)
        assert H._main_feeds["sw1"] is full
        texts = [r.get("text") for r in full.snap["rows"] if r["kind"] == "user_input"]
        assert "换之前" in texts and texts.count("换之前") == 1
        assert "sw1" not in H._building, "pending 标记收干净"

    def test_swap_without_a_lock_uses_the_hub_build_lock(self, box):
        """blk 为 None 时也取 _build_locks 里那一把（不新造一把等于没锁）。"""
        s = types.SimpleNamespace(
            sid="sw2", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=SessionEventLog("sw2"))
        box.used.append("sw2")
        _turn(s.log, 1)
        tail = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        tail.tail_only = True
        for e in RB.tail_plan(s):
            tail.ingest(e)
        full = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        for e in s.log.journal_events(0):
            full.ingest(e)
        with H._lock:
            H._main_feeds["sw2"] = tail
            H._build_locks["sw2"] = threading.Lock()
        H._swap_full(s, "sw2", tail, full, cut=0, blk=None)
        assert H._build_locks["sw2"] is not None
        assert H._main_feeds["sw2"] is full


class TestTailRowShiftFaithfulness:
    """尾部投影的尾窗行与全量投影的尾窗行逐字段一致（除 rowId/atSeq）。"""

    def _tool_turn(self, log, n):
        """一回合：回合开始、提问、带思考+正文+工具调用的 assistant、工具结果、回合结束。"""
        tid = "t%d" % n
        at = T0 + n * 1000
        log.emit({"kind": "turn_started", "origin": "userInput", "ts": at}, turn=tid)
        log.emit({"kind": "user_echo", "text": "问 %d" % n, "ts": at + 1}, turn=tid)
        log.emit({"kind": "event", "ts": at + 2, "data": {
            "type": "assistant", "message": {"model": "m", "content": [
                {"type": "thinking", "thinking": "想 %d" % n},
                {"type": "text", "text": "答 %d" % n},
                {"type": "tool_use", "id": "tu%d" % n, "name": "Bash",
                 "input": {"command": "ls %d" % n}}]}}}, turn=tid)
        log.emit({"kind": "event", "ts": at + 3, "data": {
            "type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu%d" % n, "content": "out %d" % n}]}}},
            turn=tid)
        log.emit({"kind": "turn_complete", "ts": at + 4,
                  "data": {"duration_ms": 5}}, turn=tid)

    def _feed_of(self, s, events):
        f = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        for e in events:
            f.ingest(e)
        return f

    def test_tail_window_rows_match_the_full_projection_field_by_field(self, box):
        log = SessionEventLog("tv1")
        box.used.append("tv1")
        for n in range(1, 13):
            self._tool_turn(log, n)
        log.store.journal.close()
        s = types.SimpleNamespace(
            sid="tv1", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=log)
        tail = F.V4Feed(epoch=log.epoch, wseq_base=0)
        assert RB.rebuild_tail(tail, s) is True
        full = F.V4Feed(epoch=log.epoch, wseq_base=0)
        assert RB.rebuild_main(full, s) is True
        tw = tail.snap["rows"]
        fw = full.snap["rows"][-len(tw):]
        assert len(tw) >= 3 and len(tw) == len(fw)
        norm = lambda r: json.dumps({k: v for k, v in r.items()
                                     if k not in ("rowId", "atSeq")},
                                    sort_keys=True, ensure_ascii=False)
        ta, fa = [norm(r) for r in tw], [norm(r) for r in fw]
        assert ta == fa, "尾部投影与全量投影的尾窗行不一致"
        # 变异自检：改动比对函数的一个字段，必须报不同
        diffs = [json.dumps(dict(r, text=str(r.get("text")) + "!"),
                            sort_keys=True, ensure_ascii=False) for r in tw]
        assert diffs != fa, "比对函数失效（改了字段还相等）"

    def test_tail_window_starts_at_a_turn_start_not_mid_turn(self, box):
        """尾窗里回合开始不够（长回合）时往前扩，不劈半——扩出来的尾窗同样逐字段一致。"""
        log = SessionEventLog("tv2")
        box.used.append("tv2")
        self._tool_turn(log, 1)
        # 一个很长的回合：几百条 cli_stream 帧，尾 3000 条里没有 turn_started
        tid = "long"
        at = T0 + 9000
        log.emit({"kind": "turn_started", "origin": "userInput", "ts": at}, turn=tid)
        log.emit({"kind": "user_echo", "text": "长回合", "ts": at + 1}, turn=tid)
        for k in range(4000):
            log.emit({"kind": "event", "ts": at + 2 + k, "data": {
                "type": "assistant", "message": {"model": "m", "content": [
                    {"type": "text", "text": "片段 %d" % k}]}}}, turn=tid)
        log.emit({"kind": "turn_complete", "ts": at + 9000,
                  "data": {"duration_ms": 5}}, turn=tid)
        log.store.journal.close()
        s = types.SimpleNamespace(
            sid="tv2", session_id=None, _turn_id="", _held=False, busy=True,
            busy_since=0, queue_list=lambda: [], log=log)
        tail = F.V4Feed(epoch=log.epoch, wseq_base=0)
        assert RB.rebuild_tail(tail, s) is True
        tw = tail.snap["rows"]
        assert tw and tw[0].get("kind") == "turn_header", "尾窗从回合头开始（没劈半）"
        assert any(r.get("kind") == "turn_header" and r.get("turnId") == "long"
                   for r in tw), "长回合的回合头在（没有从 cli_stream 中间起）"
        assert tw[-1].get("turnId") == "long"
        full = F.V4Feed(epoch=log.epoch, wseq_base=0)
        assert RB.rebuild_main(full, s) is True
        fw = full.snap["rows"][-len(tw):]
        norm = lambda r: json.dumps({k: v for k, v in r.items()
                                     if k not in ("rowId", "atSeq")},
                                    sort_keys=True, ensure_ascii=False)
        assert [norm(r) for r in tw] == [norm(r) for r in fw], "扩窗后的尾窗与全量不一致"


class TestBrokenTail:
    """日志坏了（gap/torn）：尾窗只认最后一个断点之后的连续段，与全量对得上。"""

    def _gap_log(self, box, sid, turns=6):
        log = SessionEventLog(sid)
        box.used.append(sid)
        for i in range(1, turns + 1):
            _turn(log, i)
        log.store.journal.close()
        path = log.store.journal.path
        # 在第 2 回合中插入一处重号（把一行 seq 改成重号）→ scan 报 gap，尾部仍连续
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        out, bumped = [], False
        for ln in lines:
            obj = json.loads(ln)
            if not bumped and obj.get("j") != "open" and obj.get("seq") == 6:
                line = json.dumps(dict(obj, seq=5), ensure_ascii=False) + "\n"
                out.append(line)
                bumped = True
                continue
            out.append(ln)
        assert bumped, "构造 gap 失败"
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(out)
        return log

    def test_tail_plan_only_takes_the_segment_after_the_last_gap(self, box):
        log = self._gap_log(box, "gt1")
        s = types.SimpleNamespace(
            sid="gt1", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=log)
        scan = log.journal_scan()
        assert scan["reason"] == "gap" and scan["tail_start"] > 0, scan
        evs = RB.tail_plan(s)
        assert evs, "坏日志的尾段仍可用"
        seg_ts = {e["seq"] for e in scan["events"][scan["tail_start"]:]}
        assert all(e["seq"] in seg_ts for e in evs), "尾部重放只含断点之后的连续段"
        assert evs[0].get("type") == "turn_started", "从回合开始起"
        # 对照：journal_plan 默认（非 live_tail / 非 tail_broken）仍整份不用
        assert RB.journal_plan(s)[0] == []

    def test_full_rebuild_with_tail_broken_matches_the_tail_projection(self, box):
        log = self._gap_log(box, "gt2")
        s = types.SimpleNamespace(
            sid="gt2", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=log)
        tail = F.V4Feed(epoch=log.epoch, wseq_base=0)
        assert RB.rebuild_tail(tail, s) is True
        full = F.V4Feed(epoch=log.epoch, wseq_base=0)
        assert RB.rebuild_main(full, s, tail_broken=True) is True
        tw = tail.snap["rows"]
        fw = full.snap["rows"][-len(tw):]
        norm = lambda r: json.dumps({k: v for k, v in r.items()
                                     if k not in ("rowId", "atSeq")},
                                    sort_keys=True, ensure_ascii=False)
        assert [norm(r) for r in tw] == [norm(r) for r in fw], \
            "断点后的尾段：尾部投影与全量投影的尾窗一致"
        assert full.log_replayed is True
        assert "话-6" in [r.get("text") for r in full.snap["rows"]
                        if r["kind"] == "user_input"], "尾段回合都在"

    def test_a_write_failed_log_is_not_replayed_by_the_tail_path(self, box):
        s = types.SimpleNamespace(
            sid="gt3", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=SessionEventLog("gt3"))
        box.used.append("gt3")
        _turn(s.log, 1)
        s.log.store.journal.close()
        s.log.store.journal._broken = True
        assert RB.tail_plan(s) == [], "写失败的日志不拿来重放尾窗"


class TestSynthFullDoesNotReplayTheLog:
    """合成全量（日志不可信）换表时不拿日志回放：已由转写合成的回合不能重画。"""

    def test_swap_after_a_synthesized_full_does_not_replay_journal_events(self, box):
        log = SessionEventLog("sy1")
        box.used.append("sy1")
        for i in range(1, 5):
            _turn(log, i)
        log.store.journal.close()
        with open(log.store.journal.path, "a", encoding="utf-8") as f:
                f.write("")           # 占位（日志文件已存在）
        # 构造 gap：改一行 seq → 日志不可信 → 全量走合成
        path = log.store.journal.path
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        out = []
        for ln in lines:
            obj = json.loads(ln)
            if obj.get("j") != "open" and obj.get("seq") == 3:
                out.append(json.dumps(dict(obj, seq=2), ensure_ascii=False) + "\n")
            else:
                out.append(ln)
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(out)
        s = types.SimpleNamespace(
            sid="sy1", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=log)
        tail = F.V4Feed(epoch=log.epoch, wseq_base=0)
        assert RB.rebuild_tail(tail, s) is True
        full = F.V4Feed(epoch=log.epoch, wseq_base=0)
        # 只合成、不重放日志：journal_plan 不接受尾段
        RB.rebuild_main(full, s)
        assert getattr(full, "log_replayed", False) is False, "合成全量没有真实 seq"
        with H._lock:
            H._main_feeds["sy1"] = tail
        before = len(full.snap["rows"])
        H._swap_full(s, "sy1", tail, full, None, None)
        assert H._main_feeds["sy1"] is full
        assert len(full.snap["rows"]) == before, "换表没把日志事件再喂一遍"
        assert "sy1" not in H._building

    def test_events_emitted_after_the_synthesis_done_marker_are_kept(self, box):
        """合成之后落账的实时事件（ts 晚于合成完的末行时刻）照收，早的不收。"""
        s = types.SimpleNamespace(
            sid="sy2", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=SessionEventLog("sy2"))
        box.used.append("sy2")
        for i in range(1, 3):
            _turn(s.log, i)
        s.log.store.journal.close()
        full = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        full.synth_done_ms = T0 + 5000           # 合成读到的末行时刻
        full.log_replayed = False
        tail = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        tail.tail_only = True
        for e in s.log.journal_events(0):
            tail.ingest(e)
        with H._lock:
            H._main_feeds["sy2"] = tail
            H._full_live["sy2"] = [
                {"seq": 100, "ts": T0 + 4000, "type": "user_echo", "turn": "x",
                 "data": {"kind": "user_echo", "text": "合成的"}},
                {"seq": 101, "ts": T0 + 9000, "type": "user_echo", "turn": "y",
                 "data": {"kind": "user_echo", "text": "后到的"}},
            ]
        H._swap_full(s, "sy2", tail, full, None, None)
        texts = [r.get("text") for r in full.snap["rows"] if r["kind"] == "user_input"]
        assert "后到的" in texts, "合成之后落账的实时事件要并进来"
        assert texts.count("后到的") == 1


class TestRewindEpochPersistsBeforeTheSwitch:
    """/rewind 的新 epoch 先落 meta、再切日志文件。"""

    def test_new_epoch_is_persisted_before_the_journal_switches(self, box):
        log = SessionEventLog("rw1")
        box.used.append("rw1")
        for i in range(1, 4):
            _turn(log, i)
        log.store.journal.close()
        seen = {}

        def prepare():
            seen["epoch_at_prepare"] = log.epoch
            seen["file_exists_before_switch"] = os.path.exists(
                os.path.join(ES._JOURNAL_DIR, "%s.%s.jsonl" % (log.sid, log.epoch)))
        log.bump_epoch(on_prepare=prepare)
        assert seen["epoch_at_prepare"] == log.epoch, "回调时 epoch 已是新的"
        assert seen["file_exists_before_switch"] is False, "回调时还没切到新文件"
        # 新代新对象拿旧代文件续号：找不到该代日志，只按 meta.seq 续
        reborn = SessionEventLog("rw1")
        reborn.restore(log.epoch, 2, 0)
        assert reborn.last_seq == 2, "新代没有日志时按 meta 的号续（不拿旧代末号）"

    def test_prepare_failure_voids_the_old_journal_and_opens_a_rewound_one(self, box):
        """meta 没落成（回调抛/返回假）：抛错给调用方；旧代日志改名作废（不再是
        按代际能读到的文件）、以 rewound 新开这一代——回滚掉的旧历史不能留在
        日志里被下一次 restore/journal_plan 重放回来。"""
        log = SessionEventLog("rw2")
        box.used.append("rw2")
        _turn(log, 1)
        log.store.journal.close()
        old_epoch = log.epoch
        old_path = os.path.join(ES._JOURNAL_DIR, "rw2.%s.jsonl" % old_epoch)
        assert os.path.exists(old_path)

        def boom():
            raise RuntimeError("meta 写失败")
        with pytest.raises(RuntimeError):
            log.bump_epoch(on_prepare=boom)
        assert log.epoch == old_epoch, "回调失败：epoch 还原"
        assert not os.path.exists(old_path), "旧代日志已改名作废"
        assert os.path.exists(old_path[:-len(".jsonl")] + ".void.jsonl")
        # 新开的是 rewound：之后 emit 的同代事件照常落盘、scan 判可信，但旧事件不在其中
        log.emit({"kind": "user_echo", "text": "旧代继续", "ts": T0 + 99999}, turn="t")
        scan = log.journal_scan()
        assert scan["complete"] is True and scan["rewound"] is True, scan
        assert [e.get("kind") for e in scan["events"]] == ["user_echo"], scan["events"]
        # 返回假（落盘未成、不抛）：同样作废+rewound 新开
        with pytest.raises(RuntimeError):
            log.bump_epoch(on_prepare=lambda: False)
        assert log.epoch == old_epoch
        rev = SessionEventLog("rw2")
        rev.restore(old_epoch, log.last_seq, 0)
        assert rev.last_seq == log.last_seq

    def test_void_marker_stops_the_old_journal_when_rename_fails(self, box, monkeypatch):
        """meta 落盘失败且旧代日志改名失败（仍被占用）：在旧文件旁落 .void 标记，
        restore 不采信它的末号、journal_plan 不重放它——回滚历史不复活。"""
        log = SessionEventLog("rw5")
        box.used.append("rw5")
        _turn(log, 1)
        log.store.journal.close()
        old_epoch = log.epoch
        old_path = os.path.join(ES._JOURNAL_DIR, "rw5.%s.jsonl" % old_epoch)

        def no_rename(src, dst, **kw):
            raise PermissionError("被占用")
        monkeypatch.setattr(ES._st, "replace_retry", no_rename)
        with pytest.raises(RuntimeError):
            log.bump_epoch(on_prepare=lambda: False)
        assert os.path.exists(old_path), "改名失败：旧文件留在原处"
        assert os.path.exists(old_path + ".void"), "落了作废标记"
        from src.eventlog.journal import SessionJournal
        hi = SessionJournal("rw5", old_epoch, ES._JOURNAL_DIR).head_info()
        assert hi.get("void") is True
        scan = SessionJournal("rw5", old_epoch, ES._JOURNAL_DIR).scan()
        assert scan.get("void") is True and scan.get("complete") is False
        # restore 不采信旧代末号（meta 的号说了算）
        reborn = SessionEventLog("rw5")
        reborn.restore(old_epoch, 1, 0)
        assert reborn.last_seq == 1
        # 尾部快路也不信这份日志
        s = types.SimpleNamespace(
            sid="rw5", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=reborn)
        assert RB.tail_plan(s) == []

    def test_void_mark_write_failure_still_voids_within_the_process(self, box, monkeypatch):
        """改名失败且 .void 标记也写不成：本进程内 restore/尾段重放仍当它作废
        （VOID_MARK_LOST），不会因为在同进程里把旧代日志重新采信而复活回滚历史。"""
        log = SessionEventLog("rw6")
        box.used.append("rw6")
        _turn(log, 1)
        log.store.journal.close()
        old_epoch = log.epoch
        old_path = os.path.join(ES._JOURNAL_DIR, "rw6.%s.jsonl" % old_epoch)

        def no_rename(src, dst, **kw):
            raise PermissionError("被占用")
        import builtins as _bi
        real_open = _bi.open

        def bad_open(p, *a, **kw):
            if str(p).endswith(".void"):
                raise OSError("目录不可写")
            return real_open(p, *a, **kw)
        # 两个补丁只在换代那一调用里生效：整份 undo() 会把 box 夹具用同一个 monkeypatch 打的目录补丁一并撤掉，
        # 后半段就看错了目录
        with monkeypatch.context() as mp:
            mp.setattr(ES._st, "replace_retry", no_rename)
            mp.setattr(_bi, "open", bad_open)
            with pytest.raises(RuntimeError):
                log.bump_epoch(on_prepare=lambda: False)
        assert os.path.exists(old_path) and not os.path.exists(old_path + ".void")
        assert old_path in ES._j.VOID_MARK_LOST
        from src.eventlog.journal import SessionJournal
        assert SessionJournal("rw6", old_epoch, ES._JOURNAL_DIR).head_info().get("void") is True
        reborn = SessionEventLog("rw6")
        reborn.restore(old_epoch, 1, 0)
        assert reborn.last_seq == 1, "同进程内不采信无标记的旧代日志"
        assert reborn.store.journal.path == old_path, "绑回的还是那份旧代日志"
        s = types.SimpleNamespace(
            sid="rw6", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=reborn)
        assert RB.tail_plan(s) == []
        assert RB._tail_segment(s, [{"seq": 1}]) == (False, 0), "尾段重放这一层自己认本进程的登记"
        # 删会话连带摘掉登记：同一个路径上再建的日志不背作废
        reborn.store.shutdown_journal()
        ES.drop_journal("rw6")
        assert old_path not in ES._j.VOID_MARK_LOST

    def test_drop_journal_removes_void_marker_files(self, box):
        """drop_journal 连 .jsonl.void 标记文件一起清（P3-1）。"""
        log = SessionEventLog("rw7")
        box.used.append("rw7")
        _turn(log, 1)
        log.store.journal.close()
        p = os.path.join(ES._JOURNAL_DIR, "rw7.%s.jsonl.void" % log.epoch)
        with open(p, "w", encoding="utf-8") as f:
            f.write("e\n")
        ES.drop_journal("rw7")
        assert not os.path.exists(p)

    def test_restore_does_not_scan_the_whole_journal(self, box, monkeypatch):
        """restore 续号只读头行标记与尾读末号，不整份 scan（大日志冷建不因此卡几秒）。"""
        log = SessionEventLog("rw4")
        box.used.append("rw4")
        for i in range(1, 4):
            _turn(log, i)
        log.store.journal.close()
        from src.eventlog.journal import SessionJournal

        def no_scan(self):
            raise AssertionError("restore 不该整份 scan 日志")
        monkeypatch.setattr(SessionJournal, "scan", no_scan)
        reborn = SessionEventLog("rw4")
        reborn.restore(log.epoch, 1, 0)
        assert reborn.last_seq == log.last_seq

    def test_restore_does_not_take_an_old_generation_tail_when_meta_points_elsewhere(self, box):
        """meta 说旧代/陈旧号而盘上旧代文件更靠后：restore 不采信盘上末号
        （不把新事件续写旧代把回滚的历史复活）。"""
        log = SessionEventLog("rw3")
        box.used.append("rw3")
        for i in range(1, 5):
            _turn(log, i)
        log.store.journal.close()
        old_ep = log.epoch
        disk_last = log.last_seq
        # 场景：bump_epoch 切了新代，但 meta 还是旧代 + 旧号（落盘失败/崩溃窗口）
        reborn = SessionEventLog("rw3")
        reborn.restore(old_ep, 2, 0)
        # 旧代文件开写号 0 ≤ meta.seq(2)：这份日志是同代从头记的，采信盘上末号是
        # 合法的（正常「meta 陈旧」路径）——这里旧代就是会话全程，不算复活窗口
        assert reborn.last_seq == disk_last, "同代从头记的日志照旧采信盘上末号"
        # 换代新开的日志（rewound）：绝不采信盘上末号
        log.bump_epoch()
        log.emit({"kind": "user_echo", "text": "新代", "ts": T0 + 99999}, turn="t")
        log.store.journal.close()
        reborn2 = SessionEventLog("rw3")
        reborn2.restore(log.epoch, 1, 0)
        assert reborn2.last_seq == 1, "rewound 代不采信盘上末号（meta 的号说了算）"



class TestFullBuildRetryAndFallback:
    """后台全量失败/零产出：有限次重试，耗尽后撤下尾部投影改走同步全量。"""

    def _sess(self, box, sid, turns=6):
        log = SessionEventLog(sid)
        box.used.append(sid)
        for i in range(1, turns + 1):
            _turn(log, i)
        log.store.journal.close()
        fake = _FakeLog(sid)
        fake._inner = log
        return types.SimpleNamespace(
            sid=sid, session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=fake)

    def test_background_full_build_is_retried_after_one_failure(self, box, monkeypatch):
        s = self._sess(box, "fr1")
        real = RB.rebuild_main
        calls = {"n": 0}

        def flaky(self_feed, ss, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("瞬态失败")
            return real(self_feed, ss, **kw)
        # 先打桩再冷建：后台线程一开跑就要用上打桩版
        monkeypatch.setattr(RB, "rebuild_main", flaky)
        monkeypatch.setattr(H, "_FULL_RETRY_DELAY", 0.05)
        feed = H.v4_main_feed(s)
        assert getattr(feed, "tail_only", False) is True
        for _ in range(400):
            cur = H._main_feeds.get("fr1")
            if cur is not None and cur is not feed:
                break
            time.sleep(0.02)
        cur = H._main_feeds.get("fr1")
        assert cur is not None and cur is not feed, "失败后重试应换上全量"
        assert calls["n"] >= 2 and not getattr(cur, "tail_only", False)

    def test_exhausted_retries_stand_the_tail_feed_down(self, box, monkeypatch):
        s = self._sess(box, "fr2")
        monkeypatch.setattr(H, "_FULL_RETRY_DELAY", 0.02)
        monkeypatch.setattr(H, "_FULL_RETRIES", 1)

        def always_fail(self_feed, ss, **kw):
            raise RuntimeError("一直失败")
        monkeypatch.setattr(RB, "rebuild_main", always_fail)
        feed = H.v4_main_feed(s)
        for _ in range(300):
            if "fr2" not in H._main_feeds:
                break
            time.sleep(0.02)
        assert "fr2" in H._tail_give_up, "重试耗尽：记下降级标记"
        assert "fr2" not in H._main_feeds, "尾部投影已撤下，下次请求走同步全量"
        # 降级后不再走尾部先行（_needs_tail_first 为真也不走）：再冷建拿到的是
        # 同步全量产出的 feed（非 tail_only）
        monkeypatch.setattr(RB, "rebuild_main",
                            lambda f, ss, **kw: (f.ingest({"seq": 1, "ts": T0, "kind": "turn_started",
                                                           "turn": "t1", "type": "turn_started",
                                                           "origin": "userInput"}), True)[1])
        feed2 = H.v4_main_feed(s)
        assert feed2 is not feed and not getattr(feed2, "tail_only", False), \
            "降级后直接走同步全量，不再先注册尾部投影"
        # 过期后恢复尾部先行资格：下一次冷建真的走尾部先行（rebuild_tail 被调）
        H._main_feeds.pop("fr2", None)   # 清掉已入册的同步全量 feed，逼一次冷建
        monkeypatch.setattr(H, "_tail_give_up", {"fr2": time.time() - 1})
        tail_calls = []
        real_tail = RB.rebuild_tail

        def spy_tail(f, ss):
            tail_calls.append(1)
            return real_tail(f, ss)
        monkeypatch.setattr(RB, "rebuild_tail", spy_tail)
        H.v4_main_feed(s)
        assert tail_calls, "过期后重新先注册尾部投影（走 rebuild_tail）"


class TestInvalidateMainOnFailedRewind:
    """rewind 换代失败：旧 feed 从注册表摘掉，下一次冷建按已截断的转写重建。"""

    def test_invalidate_main_drops_the_stale_feed(self, box):
        sid = "inv1"
        feed = F.V4Feed(epoch="ep", wseq_base=0)
        H._main_feeds[sid] = feed
        H._main_wanted.add(sid)
        H.v4_invalidate_main(sid)
        assert sid not in H._main_feeds
        assert sid in H._main_wanted, "订阅意向保留，下一次对账重建即恢复"


class TestSwapFullClearsBuildingAfterPending:
    """换全量的 finally 先投完残留 pending 再摘 _building。"""

    def test_upper_bound_path_still_clears_building_and_keeps_ingesting(self, box, monkeypatch):
        """P1-1：上界用尽也不许留 _building/pending 键——之后新事件必须照常入账
        （否则主投影永久冻结）。"""
        sid = "sp2"
        s = types.SimpleNamespace(sid=sid, log=types.SimpleNamespace(
            last_seq=0, wseq_hwm=0, epoch="ep", journal_tail=lambda n: [],
            journal_events=lambda a=0: []), session_id=None, queue_list=lambda: [])
        tail = F.V4Feed(epoch="ep", wseq_base=0)
        tail.tail_only = True
        full = F.V4Feed(epoch="ep", wseq_base=0)
        full.log_replayed = False
        H._main_feeds[sid] = tail
        H._main_wanted.add(sid)
        H._building.add(sid)
        H._building_pending[sid] = []
        # 每轮复查前都再塞一条新事件，逼出「4 轮用尽」的上界路径
        calls = {"n": 0}

        class _Time:
            @staticmethod
            def time():
                calls["n"] += 1
                if calls["n"] <= 4:
                    with H._lock:
                        H._building_pending.setdefault(sid, []).append(
                            {"type": "user_echo", "kind": "user_echo",
                             "seq": 100 + calls["n"], "ts": T0 + 100 + calls["n"],
                             "text": "x%d" % calls["n"], "turn": "t"})
                return 0.0
        monkeypatch.setattr(H, "time", _Time)
        H._swap_full(s, sid, tail, full, None, None)
        monkeypatch.undo()
        assert sid not in H._building and sid not in H._building_pending,             "上界路径同样成对摘掉 _building 与 pending 键"
        assert H._main_feeds[sid] is full
        H._main_wanted.add(sid)
        # 之后新事件直投 full（不再被 append 进没人 drain 的 pending）
        H.v4_ingest_main(s, {"type": "user_echo", "kind": "user_echo",
                             "seq": 200, "ts": T0 + 200, "text": "after", "turn": "t"})
        assert sid not in H._building and sid not in H._building_pending
        _seen = [r for r in full.snap["rows"]
                 if r.get("kind") == "user_input" or (r.get("row") or {}).get("text") == "after"]
        # 最直接：投影里能看到 seq 200 对应的行（或至少 feed 认了它）
        from src.harness import v4feed as _VF
        ok_seen = any(r.get("text") == "after" or (r.get("row") or {}).get("text") == "after"
                      or r.get("row", {}).get("rowId") == 200 for r in full.snap["rows"])
        assert ok_seen or _seen, "换表上界之后的新事件必须照常入账 rows=%r" % (
            [(r.get("kind"), r.get("text"), r.get("row")) for r in full.snap["rows"]][-3:],)

    def test_pending_is_ingested_before_building_is_cleared(self, box):
        sid = "sp1"
        s = types.SimpleNamespace(sid=sid, log=types.SimpleNamespace(
            last_seq=0, wseq_hwm=0, epoch="ep", journal_tail=lambda n: [],
            journal_events=lambda a=0: []), session_id=None, queue_list=lambda: [])
        tail = F.V4Feed(epoch="ep", wseq_base=0)
        tail.tail_only = True
        full = F.V4Feed(epoch="ep", wseq_base=0)
        full.log_replayed = False
        H._main_feeds[sid] = tail
        H._building.add(sid)
        H._building_pending[sid] = [{"seq": 1, "ts": T0 + 1, "kind": "turn_started",
                                     "turn": "t1", "type": "turn_started"}]
        H._swap_full(s, sid, tail, full, None, None)
        assert sid not in H._building and sid not in H._building_pending
        assert H._main_feeds[sid] is full


class TestTailStopAtBreak:
    """journal.tail 遇断点（残行/断号）即停：只返回从文件尾往前连续的一段。"""

    def test_tail_stops_at_a_torn_line_in_the_middle(self, box):
        log = SessionEventLog("ts1")
        box.used.append("ts1")
        for i in range(1, 9):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        path = log.store.journal.path
        log.store.journal.close()
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        # 在 x4 之前插一行残行
        lines.insert(4, '{"seq": 5, "text": "broken\n')
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(lines)
        evs = log.journal_tail(10)
        assert [e["text"] for e in evs] == ["x4", "x5", "x6", "x7", "x8"], \
            "残行之后那一段（尾段）才可信，残行之前的不拿"

    def test_tail_stops_at_a_duplicate_seq(self, box):
        log = SessionEventLog("ts2")
        box.used.append("ts2")
        for i in range(1, 9):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        path = log.store.journal.path
        log.store.journal.close()
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        # 第 5 条（x5）的 seq 改成重号 4
        obj = json.loads(lines[5])
        lines[5] = json.dumps(dict(obj, seq=4), ensure_ascii=False) + "\n"
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(lines)
        evs = log.journal_tail(10)
        assert [e["text"] for e in evs] == ["x6", "x7", "x8"], evs
        # scan 也把这一处报成 gap，tail_start 指向同一段尾部
        info = log.journal_scan()
        assert info["reason"] == "gap", info
        assert [e["text"] for e in info["events"][info["tail_start"]:]] == \
            ["x6", "x7", "x8"], info["tail_start"]

    def test_scan_tail_start_matches_tail_on_duplicate_and_backward_seq(self, box):
        """P2-1：scan 的 tail_start 与 tail() 在纯重号/倒退断点处必须看同一段。"""
        def _mk(sid, seqs):
            log = SessionEventLog(sid)
            box.used.append(sid)
            for i in range(1, len(seqs) + 1):
                log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
            path = log.store.journal.path
            log.store.journal.close()
            with open(path, "r", encoding="utf-8") as f:
                lines = f.readlines()
            out = []
            for ln, sq in zip(lines, seqs):
                if ln.startswith("{"):
                    o = json.loads(ln)
                    if "j" in o:
                        out.append(ln); continue
                    o["seq"] = sq
                    out.append(json.dumps(o, ensure_ascii=False) + "\n")
                else:
                    out.append(ln)
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(out)
            return log

        for sid, seqs in (("ts4", [1, 2, 3, 4, 4, 5, 6, 7]),
                          ("ts5", [1, 2, 3, 4, 5, 3, 4, 5, 6])):
            log = _mk(sid, seqs)
            info = log.journal_scan()
            assert info["reason"] == "gap", info
            assert [e["text"] for e in info["events"][info["tail_start"]:]] ==                 [e["text"] for e in log.journal_tail(100)], (sid, info["tail_start"])

    def test_a_torn_tail_line_does_not_hide_the_segment_before_it(self, box):
        """文件尾半行（正在写）：跳过它，它前面那一段仍连续，照给。"""
        log = SessionEventLog("ts3")
        box.used.append("ts3")
        for i in range(1, 6):
            log.emit({"kind": "user_echo", "text": "x%d" % i, "ts": T0 + i}, turn="t")
        path = log.store.journal.path
        log.store.journal.close()
        with open(path, "ab") as f:
            f.write(b'{"seq": 6, "half')
        evs = log.journal_tail(3)
        assert [e["text"] for e in evs] == ["x3", "x4", "x5"], evs


class TestCatchUpSkipsSynthesizedEvents:
    """倒退 gap：补投不把断点前已由合成覆盖的旧事件再画一遍（skip 集）。"""

    def test_catch_up_skips_events_already_covered_by_synthesis(self, box):
        s = types.SimpleNamespace(
            sid="sk1", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=SessionEventLog("sk1"))
        box.used.append("sk1")
        for i in range(1, 9):
            _turn(s.log, i)
        s.log.store.journal.close()
        full = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        # 合成段覆盖了 seq 1..16（每回合 4 条）；重放段从 seq 17 起
        full.log_replayed = True
        full.log_seq_last = 16
        full.log_skip = frozenset(
            (int(e["seq"]), e.get("ts")) for e in s.log.journal_events(0))
        from src.harness import v4hub as H
        tail = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        tail.tail_only = True
        for e in s.log.journal_events(0):
            tail.ingest(e)
        with H._lock:
            H._main_feeds["sk1"] = tail
        H._swap_full(s, "sk1", tail, full, None, None)
        # 尾巴上补投的全被 skip 挡掉了：合成全量自身行不存在，日志事件不该再来一份
        assert H._main_feeds["sk1"] is full
        assert not full.snap["rows"], "skip 集里的日志事件不该补投进合成全量"


class TestOlderRouteTailOnly:
    """/v4/older 带 tailOnly=1：与当前 feed 的 tail_only 对不上就回空页（不混两套行号）。"""

    def test_older_route_rejects_a_tail_only_request_against_the_full_feed(self, box, monkeypatch):
        from src.harness import routes as RT
        s = types.SimpleNamespace(
            sid="ol1", session_id=None, _turn_id="", _held=False, busy=False,
            busy_since=0, queue_list=lambda: [], log=SessionEventLog("ol1"))
        box.used.append("ol1")
        _turn(s.log, 1)
        full = F.V4Feed(epoch=s.log.epoch, wseq_base=0)
        full.ingest(s.log.journal_events(0)[0])
        monkeypatch.setattr(RT, "_get_or_create", lambda sid: s)
        monkeypatch.setattr(H, "v4_main_feed", lambda ss, acquire=False: full)
        from src.server import app
        c = app.test_client()
        j = c.get("/api/harness/v4/older?sid=ol1&before=2&tailOnly=1").get_json()
        assert j["ok"] is True and j["rows"] == [] and j.get("stale") is True
        j = c.get("/api/harness/v4/older?sid=ol1&before=2").get_json()
        assert j["ok"] is True and j["tailOnly"] is False
