# -*- coding: utf-8 -*-
"""首屏与往上翻页：新画法的主窗订阅只拿尾部一窗（?tail=N），更早的行由前端往上翻时经 /v4/older 一页一页取，
取到投影的第一行为止——没有回合窗口，也没有只读模式（用户拍板「全按照zcode来，只读模式可以退役」）。
不带范围参数的订阅（旧画法）与子窗照旧拿整个回合窗。"""
import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# offload 形态下主进程没有 harness 路由（请求落到 worker 落点 → 503），必须在 import src.server 之前置位
os.environ.setdefault("CLAUDE_INLINE", "1")

# wseq / BOOT 的落盘必须重定向，绝不能写真 HOME。目录由 conftest 导入 app_state 时钉进工程内的 .temp；
# 这里让本模块自己核对一遍：落盘根不在工程内的 .temp 之下、或者在 C 盘，立即中止
_TMP = tempfile.mkdtemp(prefix="wseq_older_")
_TMP_REAL = os.path.normcase(os.path.realpath(_TMP))
_TEMP_ROOT = os.path.normcase(os.path.realpath(os.path.join(ROOT, ".temp")))
assert _TMP_REAL.startswith(_TEMP_ROOT + os.sep) and os.path.splitdrive(_TMP_REAL)[0] != "c:", (
    "测试落盘根不在工程内的 .temp（用户令：不允许在 C 盘跑任何测试）：%s" % _TMP)

import src.eventlog.store as _S
from src.harness import v4feed as _F
from src.harness import v4proto as _P

_S._WSEQ_DIR = _TMP
_F.V4Feed._boot_path = staticmethod(lambda: os.path.join(_TMP, "BOOT"))
_F.V4Feed._boot = None

from src.server import app
from src.harness import routes as _R
from src.harness import v4hub as _H


def _feed(turns=26):
    """turns 个回合，每个：回合头、用户消息、助手回一句（三行；回合结束只改回合头的状态，不另起一行）。"""
    with _F.V4Feed._hwm_lock:
        _F.V4Feed._hwm.clear()
        _F.V4Feed._hwm_floor = 0
    f = _F.V4Feed(epoch="E1", wseq_base=0)
    seq = 0
    for t in range(1, turns + 1):
        tid = "t%d" % t
        for typ, data in (("turn_started", None),
                          ("user_echo", {"text": "第 %d 句" % t}),
                          ("cli_stream", {"type": "assistant", "message": {"model": "m", "content": [
                              {"type": "text", "text": "回 %d" % t}]}}),
                          ("turn_complete", {"duration_ms": 5})):
            seq += 1
            f.ingest({"seq": seq, "ts": 1000 + seq, "epoch": "E1", "sid": "s1", "turn": tid,
                      "type": typ, "kind": typ, "data": data or {}})
    return f


def _retext(f, row_id, text, seq=9001):
    """落账一笔「改这一行的文字」：页与投影的一致性靠它来验。"""
    with f._lock:
        d, _ = f._upsert(row_id, text=text)
        _P.apply_deltas(f.snap, [d])
        f._commit(seq, [d])


def _quick(f, cap=0.3):
    """这条流没有新帧时一轮最多等这么久（原本最长 5 秒）：等心跳的用例不必真等。"""
    real = f.wait_frames
    f.wait_frames = lambda ver, tmo: real(ver, min(tmo, cap))


def _parse(block):
    ev, data = None, None
    for line in block.decode("utf-8", "replace").splitlines():
        if line.startswith("event:"):
            ev = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
    if ev is None:
        return None
    return (ev, json.loads(data) if data else {})


def _read(qs, until, limit=8.0):
    """打一次 /v4/stream，读帧直到 until(帧) 为真（最多等 limit 秒），返回解析后的帧 [(event, data)]。读完就关。"""
    c = app.test_client()
    r = c.get("/api/harness/v4/stream?" + qs)
    assert r.status_code == 200, r.status_code
    frames, buf, t0 = [], b"", time.time()
    try:
        for chunk in r.response:
            buf += chunk
            while b"\n\n" in buf:
                block, buf = buf.split(b"\n\n", 1)
                fr = _parse(block)
                if fr:
                    frames.append(fr)
            if until(frames) or time.time() - t0 > limit:
                break
    finally:
        r.close()
    return frames


def _ids(rows):
    return [r["rowId"] for r in rows]


def _whole(f):
    return _ids(f.snapshot_wire()["rows"])


def _all(f):
    return _ids(f.snap["rows"])


def _got_ka(frames):
    return frames[-1][0] == "ka"


def _page(qs):
    """打一次 /v4/older，返回 (状态码, 解析后的正文)。"""
    r = app.test_client().get("/api/harness/v4/older?" + qs)
    return r.status_code, json.loads(r.data.decode("utf-8"))


class _Stub(object):
    """订阅与取页都打到 self.feed 这一份上（用例可以换成别的夹具）。"""

    def setUp(self):
        self.feed = _feed()
        _quick(self.feed)
        self.stub = types.SimpleNamespace(session_id="olderstub", sid="olderstub")
        self._o = (_R._get_or_create, _R._ensure_gc, _H.v4_main_feed, _H.v4_main_want)
        _R._get_or_create = lambda sid: self.stub if sid else None      # 没有会话号：找不到会话
        _R._ensure_gc = lambda: None
        _H.v4_main_feed = lambda s, acquire=False: self.feed
        _H.v4_main_want = lambda sid: None

    def tearDown(self):
        (_R._get_or_create, _R._ensure_gc, _H.v4_main_feed, _H.v4_main_want) = self._o


class TestRecheck(_Stub, unittest.TestCase):
    """主 topic 的一拍对账：注册表里换了另一份投影（回滚换代、冻结区读坏之后的重建），这条连接要接到新那份上
    并重发它的整窗快照。对账那段在 routes._v4_main_recheck，注册表与出快照的回调都由订阅循环给它——这条走的是
    真调用处：对账那一拍整个不动（函数里的名字导不到、调用处少传一个参数）的话，连接还绑在旧那份上，等到超时
    也只有心跳。"""

    def test_a_swapped_feed_gets_a_fresh_snapshot_on_the_next_tick(self):
        new = _feed(5)
        _quick(new)
        cur = {"f": self.feed}
        _H.v4_main_feed = lambda s, acquire=False: cur["f"]              # tearDown 还原
        gap, _R._v4_recheck_gap = _R._v4_recheck_gap, (lambda f: 0.05)   # 每一拍都对账，不等 5 秒
        try:
            def swapped(frames):
                if len(frames) >= 2 and cur["f"] is self.feed:
                    cur["f"] = new                    # 首份快照到手之后，注册表里换成了另一份
                return (len(frames) >= 4 and frames[-1][0] == "frame"
                        and frames[-1][1].get("kind") == "snapshot")
            fr = _read("sid=olderstub&topic=main", swapped)
        finally:
            _R._v4_recheck_gap = gap
        acks = [(d["mode"], d["seq"]) for ev, d in fr if ev == "ack"]
        snaps = [d["snapshot"] for ev, d in fr if ev == "frame" and d.get("kind") == "snapshot"]
        self.assertEqual([a[0] for a in acks], ["snapshot", "snapshot"], fr)
        self.assertEqual([_ids(s["rows"]) for s in snaps], [_whole(self.feed), _whole(new)])
        self.assertEqual(acks[-1][1], new.snap["seq"])                # 已发游标接着新快照的往下走


class TestFirstScreen(_Stub, unittest.TestCase):
    """/v4/stream 带范围参数：首屏只给尾部一窗；带着已有的第一行来的，从那一行出到末尾。"""

    def test_cold_connection_gets_only_the_tail_and_never_pages(self):
        fr = _read("sid=olderstub&topic=main&tail=4", _got_ka)
        self.assertEqual((fr[0][0], fr[0][1]["mode"]), ("ack", "snapshot"))
        self.assertEqual((fr[1][0], fr[1][1]["kind"]), ("frame", "snapshot"))
        snap = fr[1][1]["snapshot"]
        self.assertEqual(_ids(snap["rows"]), _all(self.feed)[-4:])         # 只看行数：从回合中间截断也不多带
        self.assertTrue(snap["older"])                                   # 前面还有，前端往上翻时另取
        self.assertEqual(snap["turnsTotal"], 26)
        self.assertNotIn("windowTurns", snap)                            # 没有回合窗口了
        self.assertEqual([f[1].get("kind") for f in fr[2:] if f[0] == "frame"], [],
                         "到心跳为止流里没有补页帧：页不在这条流上发")

    def test_resuming_with_what_the_client_has_only_fills_the_gap(self):
        first = _all(self.feed)[12]                     # 它已经有从这一行起的内容（垫片）
        seq = self.feed.snap["seq"]
        early = _all(self.feed)[0]
        _retext(self.feed, early, "续传之前改的", seq + 1)
        fr = _read("sid=olderstub&topic=main&from=%d&epoch=%s&seq=%d&inc=%s"
                   % (first, self.feed.epoch, seq, self.feed.incarnation), _got_ka)
        self.assertEqual((fr[0][0], fr[0][1]["mode"]), ("ack", "resume"))     # 没有快照：它有的不动
        deltas = fr[1][1]
        self.assertEqual((fr[1][0], deltas["kind"], deltas["fromSeq"], deltas["toSeq"]),
                         ("frame", "deltas", seq, self.feed.snap["seq"]))     # 只把缺的增量补给它
        self.assertEqual([f[1].get("kind") for f in fr[2:] if f[0] == "frame"], [])

    def test_realigning_with_what_the_client_has_keeps_its_range(self):
        # 身份对不上（后端重启、要求重对齐）走快照：它带着已有的第一行来，快照就从那一行出到末尾，已有的画面不动。
        # 它有的比回合窗口的起点还早也照给——新画法没有回合窗口
        whole = _all(self.feed)
        self.assertLess(whole[12], _whole(self.feed)[0])
        fr = _read("sid=olderstub&topic=main&from=%d" % whole[12], _got_ka)
        self.assertEqual((fr[0][0], fr[0][1]["mode"]), ("ack", "snapshot"))
        snap = fr[1][1]["snapshot"]
        self.assertEqual((_ids(snap["rows"]), snap["firstRowId"], snap["older"]), (whole[12:], whole[12], True))
        # 带了 from 就不看 tail：从它有的那一行起，不另截尾窗
        fr = _read("sid=olderstub&topic=main&from=%d&tail=4" % whole[12], _got_ka)
        self.assertEqual(_ids(fr[1][1]["snapshot"]["rows"]), whole[12:])

    def test_plain_subscription_gets_the_whole_window(self):
        fr = _read("sid=olderstub&topic=main", _got_ka)
        snap = fr[1][1]["snapshot"]
        self.assertEqual(_ids(snap["rows"]), _whole(self.feed))            # 旧画法：照旧整个回合窗口
        self.assertTrue(snap["older"])                                      # 窗口之前还有行
        self.assertEqual([f[1].get("kind") for f in fr[2:] if f[0] == "frame"], [])

    def test_a_short_session_has_nothing_older(self):
        self.feed = _feed(5)                                                # 整个都在窗口里
        _quick(self.feed)
        fr = _read("sid=olderstub&topic=main", _got_ka)
        self.assertEqual((len(fr[1][1]["snapshot"]["rows"]), fr[1][1]["snapshot"]["older"]), (15, False))
        fr = _read("sid=olderstub&topic=main&tail=100", _got_ka)
        self.assertEqual((len(fr[1][1]["snapshot"]["rows"]), fr[1][1]["snapshot"]["older"]), (15, False))

    def test_sub_topic_ignores_range_arguments(self):
        home = tempfile.mkdtemp(prefix="home_older_")          # 空的用户目录：找不到任何转写
        env = {"USERPROFILE": home, "HOME": home, "HOMEPATH": "", "HOMEDRIVE": ""}
        o = (_H.v4_sub_want, _H.v4_sub_feed)
        _H.v4_sub_want = lambda *a, **k: None
        _H.v4_sub_feed = lambda *a, **k: self.feed
        try:
            with mock.patch.dict(os.environ, env), \
                    mock.patch("src.harness.subagent_watch.push_paths_once", lambda *a, **k: None):
                fr = _read("sid=olderstub&topic=sub:abcd1234&tail=4&from=14", _got_ka)
        finally:
            (_H.v4_sub_want, _H.v4_sub_feed) = o
        snap = fr[1][1]["snapshot"]
        self.assertEqual(_ids(snap["rows"]), _whole(self.feed))            # 子窗不看范围参数
        self.assertEqual([f[1].get("kind") for f in fr[2:] if f[0] == "frame"], [])


class TestOlderApi(_Stub, unittest.TestCase):
    """/v4/older：某一行之前更早的一页。"""

    def test_a_page_is_the_rows_right_before_the_cursor(self):
        first = self.feed.snapshot_wire(tail_turns=0, last_rows=4)["firstRowId"]
        code, page = _page("sid=olderstub&before=%d&limit=5" % first)
        self.assertEqual(code, 200)
        self.assertTrue(page["ok"])
        rows = page["rows"]
        self.assertEqual(_ids(rows), _all(self.feed)[-9:-4])              # 游标之前的最后 5 行
        self.assertEqual((page["before"], page["more"], page["atSeq"], page["epoch"]),
                         (first, True, self.feed.snap["seq"], self.feed.epoch))

    def test_pages_walk_back_to_the_very_first_row(self):
        before, got, pages = _all(self.feed)[-1] + 1, [], 0
        more = True
        while more:
            code, page = _page("sid=olderstub&before=%d&limit=7" % before)
            self.assertEqual(code, 200)
            self.assertEqual(page["rows"][-1]["rowId"] + 1, before)        # 紧接着接上，不重不漏
            got = _ids(page["rows"]) + got
            before = page["rows"][0]["rowId"]
            more = page["more"]
            pages += 1
        self.assertEqual((got, before, more), (_all(self.feed), _all(self.feed)[0], False))   # 取到第一行为止
        self.assertEqual(pages, 12)                                        # 78 行：11 页 7 行 + 最后一页 1 行
        # 第一行前面没有了：空页
        code, page = _page("sid=olderstub&before=%d" % before)
        self.assertEqual((page["rows"], page["more"]), ([], False))

    def test_limit_defaults_and_is_clamped(self):
        self.feed = _feed(80)                                              # 240 行
        code, page = _page("sid=olderstub&before=999999&limit=999")
        self.assertEqual((len(page["rows"]), page["more"]), (200, True))   # 一页最多 200 行
        code, page = _page("sid=olderstub&before=999999")
        self.assertEqual((len(page["rows"]), page["more"]), (60, True))    # 不说取多少：默认 60 行
        code, page = _page("sid=olderstub&before=999999&limit=-5")
        self.assertEqual((len(page["rows"]), page["more"]), (1, True))     # 要得不合理的夹到 1
        self.feed = _feed()                                                # 78 行，不到一页的上限
        code, page = _page("sid=olderstub&before=999999&limit=999")
        self.assertEqual((len(page["rows"]), page["more"]), (78, False))   # 要的比有的多：有多少给多少

    def test_a_page_is_what_the_rows_look_like_now_and_detached(self):
        first = self.feed.snapshot_wire(tail_turns=0, last_rows=4)["firstRowId"]
        early = [r for r in self.feed.snap["rows"] if r["rowId"] < first][-1]      # 紧挨在首屏前面的一行，在第一页里
        _retext(self.feed, early["rowId"], "取页之前改的")
        code, page = _page("sid=olderstub&before=%d" % first)
        got = [r for r in page["rows"] if r["rowId"] == early["rowId"]][0]
        self.assertEqual(got["text"], "取页之前改的")                      # 页里是此刻的样子
        got["text"] = "污染"
        live = [r for r in self.feed.snap["rows"] if r["rowId"] == early["rowId"]][0]
        self.assertEqual((live["text"], got is live), ("取页之前改的", False))   # 行是拷出来的：改它不动投影

    def test_bad_arguments(self):
        code, body = _page("before=5")                                    # 没有会话号
        self.assertEqual((code, body["ok"]), (404, False))
        code, body = _page("sid=olderstub")                               # 没说从哪一行往前
        self.assertEqual((code, body["ok"]), (400, False))
        code, body = _page("sid=olderstub&before=0")
        self.assertEqual((code, body["ok"]), (400, False))
        code, body = _page("sid=olderstub&before=-3")
        self.assertEqual((code, body["ok"]), (400, False))
        code, body = _page("sid=olderstub&before=abc")                    # 不是数：同样拦下
        self.assertEqual((code, body["ok"]), (400, False))


class TestSnapshotText(unittest.TestCase):
    """快照帧的文本：同一份（序号、内容版本、范围都没变）复用，不重新序列化。"""

    @staticmethod
    def _rows(text):
        data = text.split("data: ", 1)[1].strip()
        return _ids(json.loads(data)["snapshot"]["rows"])

    def test_cached_per_range_and_sub_topics_ignore_the_range(self):
        feed = _feed(26)
        t1, seq1, first1 = _R._v4_snapshot(feed, "main", 0, 4)
        self.assertEqual((seq1, len(self._rows(t1))), (feed.snap["seq"], 4))
        self.assertIs(_R._v4_snapshot(feed, "main", 0, 4)[0], t1)          # 范围没变、内容没变：复用
        t2, _, first2 = _R._v4_snapshot(feed, "main", first1, 0)
        self.assertEqual((first2, self._rows(t2)), (first1, self._rows(t1)))   # 从它的第一行起：与首屏同一份
        self.assertIsNot(t2, t1)
        _retext(feed, first1, "变了", 9001)
        t3, seq3, _ = _R._v4_snapshot(feed, "main", 0, 4)
        self.assertEqual(seq3, feed.snap["seq"])
        self.assertIn('"变了"', t3)                                        # 内容变了不命中旧文本
        whole = _R._v4_snapshot(feed, "main")
        self.assertEqual((whole[2], self._rows(whole[0])), (_whole(feed)[0], _whole(feed)))   # 不带范围：整个回合窗口
        sub = _R._v4_snapshot(feed, "sub:abcd", 9999, 9999)
        self.assertEqual(self._rows(sub[0]), _whole(feed))                # 子窗不看范围参数


if __name__ == "__main__":
    unittest.main()
