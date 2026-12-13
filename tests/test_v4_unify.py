# -*- coding: utf-8 -*-
"""流式与重渲归一的黄金不变量。

实时看到的与刷新 / 重启后重建出来的必须是同一份投影。保证它的唯一办法是
两边走同一个归约器（V4Feed.ingest）：重建 = 把事件按原序再喂一遍。本文件守
三件事：

  1. 同一批事件喂给一个新 feed，行与状态逐项一致（归约器是事件序列的
     确定性函数，没有只在实时才成立的隐含输入）；
  2. 事件经账本落盘、换一个进程（新 store）读回来重放，仍然一致；
  3. 被叫醒的回合（成员答复、后台任务完成）是独立回合，工时只算它自己那
     一段（用户拍板「独立回合，带来源头」）。

纯内存 + 沙箱内的小文件，不依赖真实 session / CLI。
"""
import os
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# wseq 高水位与 BOOT 计数器会同步落盘——必须先重定向再构造任何 feed。
_TMP = tempfile.mkdtemp(prefix="v4_unify_")
import src.eventlog.store as _S
from src.harness import v4feed as _F
from src.eventlog.log import SessionEventLog
_S._WSEQ_DIR = _TMP
_S._JOURNAL_DIR = os.path.join(_TMP, "journal")
_F.V4Feed._boot_path = staticmethod(lambda: os.path.join(_TMP, "BOOT"))
_F.V4Feed._boot = None


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    pass


# 两个回合隔了三天多——被叫醒的回合不许把这段等待算进任何一方的工时。
_DAY1 = 1733500000000
_DAY4 = 1733800000000


def _ev(seq, typ, turn, data, ts):
    """信封形态的事件。cli_stream 的原始 kind 是 event（type 由账本映射）。"""
    kind = "event" if typ == "cli_stream" else typ
    return {"seq": seq, "ts": ts, "epoch": "e1", "sid": "s1",
            "turn": turn, "type": typ, "kind": kind, "data": data}


def _asst(*blocks):
    return {"type": "assistant", "message": {"model": "m1", "content": list(blocks)}}


def _team_wake_sequence():
    """「用户 @ 成员审核 → 成员答复 → 团队通知叫醒负责人」的完整事件序列。"""
    return [
        _ev(1, "turn_started", "t1", {"origin": "userInput"}, _DAY1),
        _ev(2, "user_echo", "t1", {"text": "帮我审一下登录模块"}, _DAY1),
        _ev(3, "cli_stream", "t1", _asst(
            {"type": "thinking", "thinking": "派给审核员"},
            {"type": "text", "text": "审完了，结论如下"},
            {"type": "tool_use", "id": "tu1", "name": "SendMessage",
             "input": {"to": "审核员"}}), _DAY1 + 1000),
        _ev(4, "cli_stream", "t1", {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "tu1", "content": "ok"}]}},
            _DAY1 + 2000),
        _ev(5, "turn_complete", "t1", {"duration_ms": 192000}, _DAY1 + 192000),
        _ev(6, "team_direct", "", {"text": "@审核员 审一下登录模块",
                                   "to": ["审核员"]}, _DAY1 + 200000),
        _ev(7, "team_reply", "", {"text": "PASS", "member": "审核员",
                                  "msid": "m1"}, _DAY4 - 30000),
        _ev(8, "turn_started", "t2", {"origin": "team_notice"}, _DAY4),
        _ev(9, "cli_stream", "t2", _asst(
            {"type": "thinking", "thinking": "成员回话了"},
            {"type": "text", "text": "收到，等你下一条。"}), _DAY4 + 3000),
        _ev(10, "turn_complete", "t2", {"duration_ms": 8000}, _DAY4 + 8000),
    ]


def _feed():
    return _F.V4Feed(epoch="e1")


def _play(feed, events):
    for e in events:
        feed.ingest(e)


def _heads(feed):
    return [r for r in feed.snap["rows"] if r["kind"] == "turn_header"]


class TestReplayEqualsLive(unittest.TestCase):
    def test_a_fresh_feed_fed_the_same_events_yields_the_same_projection(self):
        """行序、行号、每一行的字段、A 区状态——逐项相等。"""
        events = _team_wake_sequence()
        live, cold = _feed(), _feed()
        _play(live, events)
        _play(cold, events)
        self.assertEqual(cold.snap["rows"], live.snap["rows"])
        self.assertEqual(cold.snap["state"], live.snap["state"])
        self.assertEqual(cold.snap["total"], live.snap["total"])

    def test_an_interrupted_turn_and_a_late_marker_also_replay_identically(self):
        """中断、进程退出、系统提示这类「收尾后还有行」的形态同样确定。"""
        events = _team_wake_sequence() + [
            _ev(11, "turn_started", "t3", {"origin": "userInput"}, _DAY4 + 60000),
            _ev(12, "user_echo", "t3", {"text": "继续"}, _DAY4 + 60000),
            _ev(13, "cli_stream", "t3", _asst(
                {"type": "tool_use", "id": "tu2", "name": "Bash",
                 "input": {"command": "sleep 100"}}), _DAY4 + 61000),
            _ev(14, "exit", "", {"text": "会话进程已结束"}, _DAY4 + 90000),
            _ev(15, "interrupted", "", {"text": "已中断回复"}, _DAY4 + 90001),
            _ev(16, "sysnote", "", {"text": "<task-notification>后台任务完成"},
                _DAY4 + 120000),
        ]
        live, cold = _feed(), _feed()
        _play(live, events)
        _play(cold, events)
        self.assertEqual(cold.snap["rows"], live.snap["rows"])
        self.assertEqual(cold.snap["state"], live.snap["state"])

    def test_feeding_one_event_twice_changes_nothing(self):
        """重放与实时重叠（补放窗里同一条事件到两次）必须幂等。"""
        events = _team_wake_sequence()
        once, twice = _feed(), _feed()
        _play(once, events)
        for e in events:
            twice.ingest(e)
            twice.ingest(e)
        self.assertEqual(twice.snap["rows"], once.snap["rows"])


class TestJournalSurvivesRestart(unittest.TestCase):
    def _emit_all(self, log, events):
        out = []
        for e in events:
            out.append(log.emit({"kind": e["kind"], "data": e["data"],
                                 "ts": e["ts"]}, turn=e["turn"] or None))
        return out

    def test_events_written_before_a_restart_can_be_read_back_and_replayed(self):
        """落盘 → 换进程（新账本续号续代）→ 读回全部事件 → 重放结果与实时一致。"""
        before = SessionEventLog("unify-j1")
        written = self._emit_all(before, _team_wake_sequence())
        after = SessionEventLog("unify-j1")
        after.restore(before.epoch, before.last_seq, before.wseq_hwm)

        read_back = after.journal_events(0)
        self.assertEqual([e["seq"] for e in read_back],
                         [e["seq"] for e in written])
        self.assertEqual([e["type"] for e in read_back],
                         [e["type"] for e in written])

        live, cold = _feed(), _feed()
        _play(live, written)
        _play(cold, read_back)
        self.assertEqual(cold.snap["rows"], live.snap["rows"])
        self.assertEqual(cold.snap["state"], live.snap["state"])

    def test_a_log_longer_than_the_memory_window_is_still_complete_on_disk(self):
        """内存只留尾部一个窗口，盘上必须是全程——长会话重启后不能只剩最后一截。"""
        log = SessionEventLog("unify-j2", retention=50)
        events = []
        for i in range(120):
            events += [
                _ev(2 * i + 1, "user_echo", "t%d" % i, {"text": "第 %d 条" % i},
                    _DAY1 + i * 1000),
                _ev(2 * i + 2, "cli_stream", "t%d" % i, _asst(
                    {"type": "text", "text": "回复 %d" % i}), _DAY1 + i * 1000 + 5),
            ]
        self._emit_all(log, events)
        self.assertLessEqual(len(log.events_after(0)), 50)

        reborn = SessionEventLog("unify-j2", retention=50)
        reborn.restore(log.epoch, log.last_seq, log.wseq_hwm)
        self.assertEqual(len(reborn.journal_events(0)), 240)

    def test_what_the_log_keeps_is_the_whole_envelope(self):
        """回合号、时刻、类型、载荷原样落盘——重放要靠它们原样归约。"""
        log = SessionEventLog("unify-j3")
        written = self._emit_all(log, _team_wake_sequence())
        reborn = SessionEventLog("unify-j3")
        reborn.restore(log.epoch, log.last_seq, log.wseq_hwm)
        self.assertEqual(reborn.journal_events(0),
                         [{k: v for k, v in e.items()} for e in written])


class TestJournalIntegrity(unittest.TestCase):
    """日志说没覆盖全程，重建就必须换来源。每一种「不可信」都要报得出来。"""

    def _path(self, log):
        return log.store.journal.path

    def _rewrite(self, log, fn):
        """关掉写句柄后直接改文件（模拟磁盘上的各种坏法）。"""
        path = self._path(log)
        log.store.journal.close()
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        lines = fn(lines)
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(lines)

    def _say(self, log, text, seq_hint=None):
        log.emit({"kind": "user_echo", "data": {"text": text}, "ts": _DAY1},
                 turn="t-%s" % text)

    def test_a_session_recorded_from_its_first_event_is_complete(self):
        log = SessionEventLog("j-ok")
        self._say(log, "一")
        self._say(log, "二")
        info = log.journal_scan()
        self.assertTrue(info["complete"], info)
        self.assertEqual((info["head_seq"], info["first_seq"], info["last_seq"]),
                         (0, 1, 2))
        self.assertEqual([e["seq"] for e in info["events"]], [1, 2])

    def test_a_session_that_started_before_the_log_did_is_reported_partial(self):
        """上线前就在用的会话：日志从中途接上，前面的它没有。"""
        log = SessionEventLog("j-old")
        log.restore("epold", 37, 0)
        self._say(log, "接着写")
        info = log.journal_scan()
        self.assertFalse(info["complete"])
        self.assertEqual(info["reason"], "partial")
        self.assertEqual((info["head_seq"], info["first_seq"]), (37, 38))

    def test_a_rewound_generation_counts_as_complete(self):
        """回退换代后另开的文件从中途起算，但覆盖换代之后的全程。"""
        log = SessionEventLog("j-rw")
        self._say(log, "回退前的")
        log.bump_epoch()
        self._say(log, "回退后的")
        info = log.journal_scan()
        self.assertTrue(info["complete"], info)
        self.assertTrue(info["rewound"])
        self.assertEqual((info["head_seq"], info["first_seq"], info["count"]),
                         (1, 2, 1))

    def test_a_missing_event_in_the_middle_is_reported_as_a_gap(self):
        log = SessionEventLog("j-gap")
        for i in "一二三四":
            self._say(log, i)
        self._rewrite(log, lambda ls: ls[:2] + ls[3:])
        info = log.journal_scan()
        self.assertFalse(info["complete"])
        self.assertEqual(info["reason"], "gap")
        self.assertEqual(info["count"], 3)

    def test_a_half_written_last_line_is_reported_and_skipped(self):
        log = SessionEventLog("j-torn")
        for i in "一二三":
            self._say(log, i)
        path = self._path(log)
        log.store.journal.close()
        with open(path, "ab") as f:
            f.write(b'{"seq": 4, "type": "user_ec')
        info = log.journal_scan()
        self.assertEqual(info["reason"], "torn")
        self.assertFalse(info["complete"])
        self.assertEqual([e["seq"] for e in log.journal_events(0)], [1, 2, 3])

    def test_a_file_without_a_head_line_is_not_trusted(self):
        log = SessionEventLog("j-nohead")
        self._say(log, "一")
        self._rewrite(log, lambda ls: ls[1:])
        self.assertEqual(log.journal_scan()["reason"], "no_head")

    def test_a_file_that_started_midway_and_then_lost_an_event_reports_the_gap(self):
        """中途才开始记的文件又缺了一条：报的得是「缺条」——报成「中途起写」的话，重建会照旧
        重放它，缺的那条永远没了。"""
        log = SessionEventLog("j-mid-gap")
        log.restore("epmid", 37, 0)
        for i in "一二三四":
            self._say(log, i)
        self._rewrite(log, lambda ls: ls[:2] + ls[3:])
        info = log.journal_scan()
        self.assertEqual(info["reason"], "gap")
        self.assertFalse(info["complete"])
        self.assertEqual((info["head_seq"], info["count"]), (37, 3))

    def test_the_scan_hands_back_the_events_it_read(self):
        """重建从扫描结果里直接拿事件，不把同一个文件再读一遍；残行不在里头。"""
        log = SessionEventLog("j-events")
        for i in "一二三":
            self._say(log, i)
        with open(self._path(log), "ab") as f:
            f.write(b'{"seq": 4, "type": "user_ec')
        info = log.journal_scan()
        self.assertEqual(info["events"], log.journal_events(0))
        self.assertEqual([e["seq"] for e in info["events"]], [1, 2, 3])

    def test_a_journal_shut_down_refuses_to_write_or_reopen_its_file(self):
        """删会话时读线程可能还在途：只关句柄的话，晚到的一条事件会把刚删掉的文件重建出来，
        成了谁也不认的孤儿。永久关停之后不写、不重开。"""
        log = SessionEventLog("j-down")
        self._say(log, "一")
        path = self._path(log)
        log.store.shutdown_journal()
        os.remove(path)
        self._say(log, "晚到的")
        self.assertFalse(os.path.exists(path), "关停之后文件被重建了")
        self.assertFalse(log.journal_scan()["exists"])
        self.assertTrue(log.journal_scan()["events"] == [])
        # 对照：只关句柄、不关停的话，同一条晚到的事件确实会把文件重建出来
        plain = SessionEventLog("j-closed")
        self._say(plain, "一")
        path2 = self._path(plain)
        plain.store.journal.close()
        os.remove(path2)
        self._say(plain, "晚到的")
        self.assertTrue(os.path.exists(path2))

    def test_a_line_only_partly_written_counts_as_a_write_failure(self):
        """磁盘满的时候只写进去半行：不能当成写成功——文件里留下的是残行，重启之后扫描要报得出来。"""
        log = SessionEventLog("j-part")
        self._say(log, "一")
        real, tid = os.write, threading.get_ident()
        journal = log.store.journal

        def partly(fd, data):
            if threading.get_ident() != tid or fd != journal._fd:   # 别的线程、别的文件：不拦
                return real(fd, data)
            return real(fd, data[:-5])
        with mock.patch.object(os, "write", partly):
            self._say(log, "写了一半")
        self.assertTrue(journal._broken, "只写进去一半没有被当成写失败")
        self.assertEqual(log.journal_scan()["reason"], "write_failed")
        reborn = SessionEventLog("j-part")
        reborn.restore(log.epoch, log.last_seq, log.wseq_hwm)
        self.assertEqual(reborn.journal_scan()["reason"], "torn")
        self.assertEqual(len(reborn.journal_events(0)), 1, "残行不算一条事件")

    def test_the_byte_count_of_the_window_is_what_reached_the_disk(self):
        """保留窗的字节账记的是落盘的字节数（同一条事件不再序列化第二遍）：中文一个字三个字节。"""
        log = SessionEventLog("j-bytes")
        self._say(log, "中文的内容")
        self._say(log, "更多中文的内容")
        raw = open(self._path(log), "rb").read()
        head = raw.index(b"\n") + 1
        self.assertEqual(log.store._bytes, len(raw) - head)
        import json
        chars = sum(len(json.dumps(e, ensure_ascii=False)) + 1 for e in log.journal_events(0))
        self.assertGreater(log.store._bytes, chars, "记的是字节数，不是字符数")

    def test_a_session_that_never_emitted_has_no_file(self):
        self.assertEqual(SessionEventLog("j-none").journal_scan()["reason"],
                         "missing")

    def test_tail_reads_the_last_events_without_reading_the_whole_file(self):
        log = SessionEventLog("j-tail")
        for i in range(30):
            self._say(log, str(i))
        got = log.store.journal.tail(4)
        self.assertEqual([e["data"]["text"] for e in got],
                         ["26", "27", "28", "29"])

    def test_deleting_a_session_removes_every_generation_of_its_log(self):
        log = SessionEventLog("j-drop")
        self._say(log, "一")
        log.bump_epoch()
        self._say(log, "二")
        self.assertTrue(os.path.isdir(_S._JOURNAL_DIR))
        names = os.listdir(_S._JOURNAL_DIR)
        self.assertEqual(len([n for n in names if n.startswith("j-drop.")]), 2)
        log.store.journal.close()
        _S.drop_journal("j-drop")
        self.assertEqual(
            [n for n in os.listdir(_S._JOURNAL_DIR) if n.startswith("j-drop.")],
            [])

    def test_a_rebuild_does_not_replay_a_log_that_lost_an_event(self):
        """日志中段缺了一条：重建不拿它重放（缺的那条两边都没有，重放就是永久少行），历史整段交给
        转写合成；日志是好的照旧整份重放。"""
        from src.harness import v4rebuild as RB
        log = SessionEventLog("j-plan")
        for i in "一二三四":
            self._say(log, i)
        self._rewrite(log, lambda ls: ls[:2] + ls[3:])
        reborn = SessionEventLog("j-plan")
        reborn.restore(log.epoch, log.last_seq, log.wseq_hwm)
        self.assertEqual(len(reborn.journal_events(0)), 3, "前提：盘上确实少了一条")
        self.assertEqual(RB.journal_plan(types.SimpleNamespace(log=reborn, sid="j-plan")),
                         ([], 0, False))
        good = SessionEventLog("j-plan-ok")
        self._say(good, "一")
        again = SessionEventLog("j-plan-ok")
        again.restore(good.epoch, good.last_seq, good.wseq_hwm)
        self.assertEqual(RB.journal_plan(types.SimpleNamespace(log=again, sid="j-plan-ok"))[2], True)

    def test_deleting_a_session_shuts_its_journal_down_for_good(self):
        """删会话走的那条路调的是永久关停，不是只放手里的句柄：读线程晚到的一条事件不许把刚删掉的
        日志重建出来（谁也不认的孤儿文件）。"""
        from src.harness import routes as R
        log = SessionEventLog("j-del")
        self._say(log, "一")
        path = self._path(log)
        closed = []
        stub = types.SimpleNamespace(sid="j-del", log=log, close=lambda: closed.append(True))
        R._sessions["j-del"] = stub
        try:
            R._delete_one("j-del")
            self.assertEqual(closed, [True], "删会话没有走到会话对象")
            self.assertFalse(os.path.exists(path), "删会话没删掉日志")
            self._say(log, "晚到的")
            self.assertFalse(os.path.exists(path), "删会话之后日志被晚到的事件重建了")
        finally:
            R._sessions.pop("j-del", None)

    def test_a_log_that_could_not_be_removed_is_reported(self):
        """删会话时日志文件被占用删不掉：说一声——不说的话它就悄悄留在数据目录里，谁也不知道。"""
        log = SessionEventLog("j-busy")
        self._say(log, "一")
        log.store.journal.close()
        with open(self._path(log), "rb") as holder:    # 占着文件：Windows 下删不掉
            with self.assertLogs("src.eventlog.store", level="WARNING") as got:
                _S.drop_journal("j-busy")
        self.assertEqual(len(got.records), 1, got.output)
        self.assertIn("j-busy", got.output[0])
        self.assertTrue(os.path.exists(self._path(log)), "前提：被占用的文件确实没删掉")
        _S.drop_journal("j-busy")
        self.assertEqual([n for n in os.listdir(_S._JOURNAL_DIR) if n.startswith("j-busy.")], [])


class TestWokenTurnIsItsOwnTurn(unittest.TestCase):
    def test_a_team_notice_wakes_a_new_turn_with_its_own_work_time(self):
        """成员答复叫醒的那一轮自成一段，工时从它自己的起点算。"""
        f = _feed()
        _play(f, _team_wake_sequence())
        heads = _heads(f)
        self.assertEqual([h["turnId"] for h in heads], ["t1", "t2"])
        self.assertEqual(heads[0]["activeMs"], 192000)
        self.assertEqual(heads[1]["activeMs"], 8000)
        self.assertEqual(heads[1]["origin"], "team_notice")
        self.assertEqual(heads[0]["state"], "success")
        self.assertNotIn("reopened", heads[0])

    def test_the_team_cards_stay_between_the_two_turns(self):
        """两张团队卡留在触发它的回合尾部、被叫醒的回合之前（用户拍板
        「这个红框内的回来的通知卡我很喜欢，务必保留」）。"""
        f = _feed()
        _play(f, _team_wake_sequence())
        kinds = [(r["kind"], r.get("mkind")) for r in f.snap["rows"]]
        i_t2 = next(i for i, r in enumerate(f.snap["rows"])
                    if r["kind"] == "turn_header" and r["turnId"] == "t2")
        self.assertEqual(kinds[i_t2 - 2], ("marker", "team_direct"))
        self.assertEqual(kinds[i_t2 - 1], ("marker", "team_reply"))

    def test_a_user_turn_is_labelled_as_such(self):
        f = _feed()
        _play(f, _team_wake_sequence()[:5])
        self.assertEqual(_heads(f)[0]["origin"], "userInput")
