# -*- coding: utf-8 -*-
"""负责人会话流里那两张卡——用户 @ 成员的那一行（team_direct）、成员答复的回显
（team_reply）——为什么会在、怎么才一直在。

它们不进 CLI 转写，只记在后端内存的账本里；主投影重建又是「转写打底 + 只补放水位之后
的账本事件」。两头合起来：投影一被回收、重建出来的会话流里就没有它们；后端一重启，
内存里也没有了（用户实锤「刚才还在，突然就没了，没切会话」；用户拍板「这个红框内的
回来的通知卡我很喜欢，务必保留」「希望一直在」，含重启）。钉住：

  · 重建（转写打底）时两张卡按时刻放回转写行之间；比转写最后一行晚的放末尾
  · 账本里还留着的、盘上的持久记录，同一张不重画；补放不会再画一遍
  · 账本里已经没有了（重启过 / 被新事件挤出）、只剩盘上的记录：照样放回
  · 转写零产出走账本全量重放那条路：两张卡在（原有行为）
  · 转写是空的（新开的负责人会话里直接 @ 成员：那条消息不进 CLI）+ 重启过：只剩盘上的
    记录也照样回来；账本里还留着的仍由重放按序号画，直插的卡不算「有产出」
  · 发事件的同时落盘；读回按时刻升序，坏行跳过；删会话时清掉
  · 订阅刚归零的投影不被回收（刷新页面 / 判死重连的那一两秒）

任务板目录（记录文件在它下面）与 wseq 高水位文件都钉到 pytest 的临时目录（测试身份下
是工程内 .temp）。转写不读盘：transcript_for 换成返回固定几行。会话是替身，账本是真的。
"""
import datetime
import inspect
import json
import logging
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import src.eventlog.store as ES                       # noqa: E402
from src.eventlog.log import SessionEventLog           # noqa: E402
from src.harness import routes as RT                   # noqa: E402
from src.harness import team_routes as TR              # noqa: E402
from src.harness import transcript as TX               # noqa: E402
from src.harness import v4feed as F                    # noqa: E402
from src.harness import v4hub as H                     # noqa: E402
from src.harness import consts as CS                   # noqa: E402
from src.harness.team import store as ST               # noqa: E402

CARDS = ("team_direct", "team_reply")
LEAD = "lead-session-0001"
T0 = 1_800_000_000_000          # 转写行的基准时刻（毫秒）


def at(sec):
    return T0 + sec * 1000


def iso(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.") + ("%03dZ" % (ms % 1000))


LINES = [
    {"role": "user", "ts": iso(at(100)), "text": "第一问"},
    {"role": "assistant", "ts": iso(at(200)), "text": "第一答", "model": "m"},
    {"role": "user", "ts": iso(at(300)), "text": "第二问"},
]


@pytest.fixture(autouse=True)
def _gate(isolation_gate, tmp_path, monkeypatch):
    # 记录文件跟着任务板目录走：每条用例自己的临时目录，用例之间不串文件
    monkeypatch.setattr(ST, "board_dir", lambda: str(tmp_path / "team"))


@pytest.fixture
def board(tmp_path):
    return tmp_path / "team"


@pytest.fixture
def M():
    """持久记录模块。按需导入：只钉重建与回收的那几条用例不碰它，对着没有这个模块的
    旧代码跑时红在自己的行为断言上。"""
    from src.harness.team import marks
    return marks


@pytest.fixture(scope="module")
def _wseq(tmp_path_factory):
    """V4Feed 的 wseq 高水位文件与 BOOT 计数器都写到临时目录。"""
    old = ES._WSEQ_DIR
    ES._WSEQ_DIR = str(tmp_path_factory.mktemp("wseq_marks"))
    old_boot = F.V4Feed._boot_path
    F.V4Feed._boot_path = staticmethod(lambda: os.path.join(ES._WSEQ_DIR, "BOOT"))
    F.V4Feed._boot = None
    yield
    ES._WSEQ_DIR = old
    F.V4Feed._boot_path = old_boot
    F.V4Feed._boot = None


@pytest.fixture
def hub(_wseq, monkeypatch):
    """注册表清场；转写换成固定的几行；行号注入不做；会话表里放一个负责人。"""
    for name in ("_main_feeds", "_main_wanted", "_empty_feeds", "_build_locks",
                 "_building", "_building_pending"):
        getattr(H, name).clear()
    monkeypatch.setattr(TX, "transcript_for", lambda s: [dict(x) for x in LINES])
    monkeypatch.setattr(RT, "_dln_inject", lambda lines: None)
    made = []

    def mk(sid=LEAD):
        H.v4_main_want(sid)                 # 真实流程：路由先登记订阅意向，再建投影
        s = Sess(sid)
        with CS._sessions_lock:
            CS._sessions[sid] = s
        made.append(s)
        return s
    yield mk
    with CS._sessions_lock:
        for s in made:
            CS._sessions.pop(s.sid, None)
    for name in ("_main_feeds", "_main_wanted", "_empty_feeds", "_build_locks",
                 "_building", "_building_pending"):
        getattr(H, name).clear()


class Sess:
    """会话替身：v4hub 冷建会摸到的那几样。账本是真的；session_id 为空，不去扫任何转写。"""

    def __init__(self, sid):
        self.sid = sid
        self.session_id = None
        self.log = SessionEventLog(sid)
        self.busy = False
        self._turn_id = ""
        self._held = False
        self.busy_since = 0

    def queue_list(self):
        return []

    def card(self, kind, sec, **fields):
        """往账本里记一张卡，时刻指定（信封上的 ts 由事件自带）。"""
        item = dict(fields)
        item.update({"kind": kind, "ts": at(sec)})
        return self.log.emit(item, turn="")

    def restarted(self):
        """后端重启之后同一个会话的对象：序号与代际续上，账本里的事件体没了。"""
        s = Sess(self.sid)
        s.log.restore(self.log.epoch, self.log.last_seq, self.log.wseq_hwm)
        return s


DIRECT = dict(text="审计一下最新提交", to=["审核"], results=[{"post": "审核", "sent": True}],
              n_images=0, files=["a.txt"])
REPLY = dict(text="PASS", member="审核", msid="member-session-01")


def cards(feed):
    """投影里的两张卡：(哪一种, 正文)。"""
    return [(r["mkind"], r["text"]) for r in feed.snap["rows"]
            if r.get("kind") == "marker" and r.get("mkind") in CARDS]


def shape(feed):
    """投影行的形状：有字的行写成「种类:正文」，组头只写种类。"""
    out = []
    for r in feed.snap["rows"]:
        if r.get("kind") == "marker" and r.get("mkind") in CARDS:
            out.append("[%s]" % r["mkind"])
        elif r.get("kind") == "turn_header":
            out.append("#")
        else:
            out.append("%s:%s" % (r["kind"], r.get("text")))
    return out


# ---- 重建会话流：两张卡放回原位 ----

def test_rebuilt_projection_puts_the_cards_back_between_the_transcript_rows(hub):
    s = hub()
    s.card("team_direct", 150, **DIRECT)
    s.card("team_reply", 250, **REPLY)
    feed = H.v4_main_feed(s)
    assert shape(feed) == ["#", "user_input:第一问", "[team_direct]", "assistant_text:第一答",
                          "[team_reply]", "#", "user_input:第二问"]


def test_the_card_rows_are_what_the_live_path_would_have_drawn(hub):
    """放回去的行与实时到达时画出来的行是同一种行（键与值都对得上，前端才认）。"""
    s = hub()
    e1 = s.card("team_direct", 150, **DIRECT)
    e2 = s.card("team_reply", 250, **REPLY)
    rebuilt = [r for r in H.v4_main_feed(s).snap["rows"]
               if r.get("kind") == "marker" and r.get("mkind") in CARDS]
    live = F.V4Feed(epoch="e1")
    for e in (e1, e2):
        live.ingest(e)
    # atSeq 是账本序号——直插的历史行本来就没有，不比
    strip = lambda r: {k: v for k, v in r.items() if k not in ("rowId", "atSeq")}   # noqa: E731
    want = [strip(r) for r in live.snap["rows"] if r.get("kind") == "marker"]
    assert [strip(r) for r in rebuilt] == want
    # 行号顺着位置走：前端的「从某行起全删」靠它比大小
    ids = [r["rowId"] for r in H.v4_main_feed(s).snap["rows"]]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)


def test_cards_later_than_the_last_transcript_row_go_last(hub):
    s = hub()
    s.card("team_reply", 350, **REPLY)
    s.card("team_direct", 150, **DIRECT)
    feed = H.v4_main_feed(s)
    assert shape(feed) == ["#", "user_input:第一问", "[team_direct]", "assistant_text:第一答",
                          "#", "user_input:第二问", "[team_reply]"]


def test_ledger_and_disk_holding_the_same_card_draw_it_once(hub, M):
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    assert cards(H.v4_main_feed(s)) == [("team_reply", "PASS")]


def test_two_cards_of_a_kind_in_the_same_millisecond_are_two_cards(hub, M):
    """两个成员同一毫秒答复：同一毫秒、同一种，是两张卡，不是一张。"""
    s = hub()
    e = s.card("team_reply", 250, text="甲的答复", member="甲", msid="m-1")
    s.card("team_reply", 250, text="乙的答复", member="乙", msid="m-2")
    M.record(LEAD, "team_reply", {"kind": "team_reply", "text": "甲的答复", "member": "甲", "msid": "m-1"}, e)
    assert cards(H.v4_main_feed(s)) == [("team_reply", "甲的答复"), ("team_reply", "乙的答复")]


def test_records_are_the_same_card_only_when_kind_time_and_text_agree(M):
    a = {"kind": "team_reply", "at": 5, "text": "x" * 100}
    assert M.key(a) == M.key(dict(a, member="别的成员"))
    assert M.key(a) != M.key(dict(a, at=6))
    assert M.key(a) != M.key(dict(a, kind="team_direct"))
    assert M.key(a) != M.key(dict(a, text="x" * 9 + "y" + "x" * 90))
    assert M.key({}) == (None, 0, "")


def test_after_a_restart_only_the_disk_copy_is_left_and_it_still_comes_back(hub, M):
    """后端重启：账本里的事件体没了，只剩盘上的记录。"""
    s = hub()
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, {"ts": at(150)})
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, {"ts": at(250)})
    s2 = s.restarted()
    with CS._sessions_lock:
        CS._sessions[LEAD] = s2
    assert s2.log.events_after(0) == []
    feed = H.v4_main_feed(s2)
    assert shape(feed) == ["#", "user_input:第一问", "[team_direct]", "assistant_text:第一答",
                          "[team_reply]", "#", "user_input:第二问"]
    row = next(r for r in feed.snap["rows"] if r.get("mkind") == "team_direct")
    assert (row["to"], row["n_images"], row["files"]) == (["审核"], 0, ["a.txt"])
    assert row["results"] == [{"post": "审核", "sent": True}]


def test_put_back_cards_are_not_drawn_again_by_the_ledger_replay(hub):
    """放回去的账本事件登记为已见：补放再碰到同一个序号不画第二遍。"""
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    feed = H.v4_main_feed(s)
    n = len(feed.snap["rows"])
    feed.ingest(e)
    assert len(feed.snap["rows"]) == n and cards(feed) == [("team_reply", "PASS")]


def test_zero_transcript_output_still_replays_the_whole_ledger(hub, monkeypatch):
    """转写还没落盘（新会话的首回合）：走账本全量重放，两张卡在末尾——这条路原来就通。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    s.card("team_direct", 150, **DIRECT)
    s.card("team_reply", 250, **REPLY)
    feed = H.v4_main_feed(s)
    assert cards(feed) == [("team_direct", DIRECT["text"]), ("team_reply", "PASS")]


@pytest.mark.parametrize("unreadable", [False, True])
def test_after_a_restart_the_cards_come_back_even_with_no_transcript(hub, M, monkeypatch, unreadable):
    """新开的负责人会话里直接 @ 成员：那条消息不进 CLI，转写可以是空的——这种会话的流里
    只有这两张卡。重启之后账本里的事件体没了，只剩盘上的记录；转写读不出来是同一回事。"""
    def boom(s):
        raise OSError("转写读不出来")
    monkeypatch.setattr(TX, "transcript_for", boom if unreadable else (lambda s: []))
    s = hub()
    e1 = s.card("team_direct", 150, **DIRECT)            # 发事件的同时落盘
    e2 = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, e1)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e2)
    s2 = s.restarted()
    assert s2.log.events_after(0) == [] and s2.log.last_seq > 0
    with CS._sessions_lock:
        CS._sessions[LEAD] = s2
    feed = H.v4_main_feed(s2)
    assert cards(feed) == [("team_direct", DIRECT["text"]), ("team_reply", "PASS")]
    row = next(r for r in feed.snapshot_wire()["rows"] if r.get("mkind") == "team_direct")
    assert (row["to"], row["files"]) == (["审核"], ["a.txt"])


def test_a_card_recorded_while_the_lead_was_out_of_memory_comes_back_too(hub, M, monkeypatch):
    """负责人不在内存时成员答复了用户：那张卡只落了盘，没进过账本。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, {"ts": at(250)})
    s = hub()
    assert s.log.last_seq == 0
    assert cards(H.v4_main_feed(s)) == [("team_reply", "PASS")]


def test_after_a_restart_old_cards_come_first_and_new_events_follow(hub, M, monkeypatch):
    """重启前的卡（只在盘上）排在前面，重启后账本里的东西按序号跟在后面。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, {"ts": at(50)})
    s = hub()                                            # 重启之后的账本
    s.card("user_echo", 120, text="重启后的第一问")
    s.card("team_reply", 250, **REPLY)
    feed = H.v4_main_feed(s)
    assert shape(feed) == ["[team_direct]", "user_input:重启后的第一问", "[team_reply]"]
    marks = [r for r in feed.snap["rows"] if r.get("mkind") in CARDS]
    assert [r.get("atSeq") for r in marks] == [0, s.log.last_seq]      # 前一张是直插的，后一张是重放画的


def test_with_no_transcript_cards_left_in_the_ledger_are_drawn_by_the_replay(hub, M, monkeypatch):
    """账本里还留着的卡不由人直插：全量重放按序号画，排在它之前的事件后面。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    s.card("user_echo", 120, text="先问的")
    e1 = s.card("team_direct", 150, **DIRECT)
    e2 = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, e1)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e2)
    assert shape(H.v4_main_feed(s)) == ["user_input:先问的", "[team_direct]", "[team_reply]"]


def test_cards_alone_do_not_make_an_empty_transcript_count_as_output(hub, M, monkeypatch):
    """「转写没产出」的判定不看直插的卡：只剩盘上记录的会话重启之后，投影照旧不缓存
    （之后 CLI 落盘了才能重新打底，缓存了的话转写里的历史进不来），复用窗内拿到的是
    同一个带卡的实例。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    s2 = s.restarted()
    with CS._sessions_lock:
        CS._sessions[LEAD] = s2
    feed = H.v4_main_feed(s2)
    assert cards(feed) == [("team_reply", "PASS")]
    assert LEAD not in H._main_feeds and LEAD in H._empty_feeds
    assert H.v4_main_feed(s2) is feed


def _last_header(feed):
    return next(r for r in reversed(feed.snap["rows"]) if r.get("kind") == "turn_header")


def test_a_card_right_before_a_woken_turn_does_not_reopen_the_finished_turn(hub):
    """成员答复的回显卡紧跟着它叫醒负责人的那一回合。卡的时刻不作「转写已覆盖当前回合」
    的证据——有卡没卡，上一轮定稿的组头冷建之后是同一个样子。"""
    bs = at(350) + 500                               # 回合起点（毫秒）：卡之后半秒、转写末行之后 5.5 秒
    plain = hub("lead-without-a-card")
    plain.busy, plain.busy_since = True, bs
    s = hub()
    s.card("team_reply", 350, **REPLY)
    s.busy, s.busy_since = True, bs
    want = _last_header(H.v4_main_feed(plain))
    got = _last_header(H.v4_main_feed(s))
    assert (got["state"], got.get("endedAt")) == (want["state"], want.get("endedAt")) == ("success", None)


def test_the_dedup_ceiling_ignores_the_cards(hub):
    """补放去重的上界只看转写行：最近一张卡比转写末行晚，不许把上界抬上去。"""
    s = hub()
    s.card("team_reply", 350, **REPLY)
    feed = H.v4_main_feed(s)
    assert feed._hyd_max_at == at(300)
    plain = H.v4_main_feed(Sess("another-lead"))
    assert plain._hyd_max_at == at(300)


def test_the_snapshot_carries_the_cards(hub):
    s = hub()
    s.card("team_direct", 150, **DIRECT)
    wire = H.v4_main_feed(s).snapshot_wire()
    assert [r["mkind"] for r in wire["rows"] if r.get("mkind") in CARDS] == ["team_direct"]


def test_a_session_with_no_cards_is_rebuilt_exactly_as_before(hub):
    feed = H.v4_main_feed(hub())
    assert shape(feed) == ["#", "user_input:第一问", "assistant_text:第一答", "#", "user_input:第二问"]
    assert [r["rowId"] for r in feed.snap["rows"]] == [1, 2, 3, 4, 5]


def test_a_broken_marks_file_does_not_stop_the_rebuild(hub, M):
    s = hub()
    p = M.path(LEAD)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write('{"kind": "team_reply", "at": "x", "text": "坏行"}\n不是 JSON\n')
    feed = H.v4_main_feed(s)
    assert cards(feed) == [] and feed.snap["rows"]


def test_a_disk_read_failure_costs_only_the_cards(hub, M, monkeypatch, caplog):
    s = hub()
    with caplog.at_level(logging.WARNING, logger="src.harness.v4hub"):
        monkeypatch.setattr(M, "load", lambda sid: (_ for _ in ()).throw(OSError("被占用")))
        feed = H.v4_main_feed(s)
    assert feed.snap["rows"] and cards(feed) == []
    assert any("持久记录" in r.getMessage() for r in caplog.records)


# ---- 发事件的同时落盘；读回；删会话清掉 ----

def test_record_then_load_round_trips_both_kinds(board, M):
    assert M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, {"ts": at(150)})
    assert M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, {"ts": at(250)})
    assert M.load(LEAD) == [
        {"at": at(150), "kind": "team_direct", "text": DIRECT["text"], "to": ["审核"],
         "results": [{"post": "审核", "sent": True}], "n_images": 0, "files": ["a.txt"]},
        {"at": at(250), "kind": "team_reply", "text": "PASS", "member": "审核",
         "msid": "member-session-01"}]
    # 一种卡只带自己的键；文件在任务板目录下的 marks/ 里，一行一条
    p = M.path(LEAD)
    same = lambda a, b: os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))   # noqa: E731
    assert same(os.path.dirname(p), os.path.join(str(board), "marks"))
    assert os.path.basename(p) == LEAD + ".jsonl"
    with open(p, encoding="utf-8") as f:
        rows = [json.loads(x) for x in f.read().split("\n") if x.strip()]
    assert [sorted(r) for r in rows] == [
        sorted(["at", "kind", "text", "to", "results", "n_images", "files"]),
        sorted(["at", "kind", "text", "member", "msid"])]


def test_the_time_on_record_is_the_one_on_the_envelope(board, M):
    before = M.now_ms()
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY})            # 拿不到信封
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, {"ts": "坏"})   # 信封上的不是数
    after = M.now_ms()
    assert [before <= r["at"] <= after for r in M.load(LEAD)] == [True, True]
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, {"ts": 7})
    assert M.load(LEAD)[0]["at"] == 7             # 按时刻升序，这条排最前


def test_load_sorts_by_time_and_appends_in_arrival_order(board, M):
    M.record(LEAD, "team_reply", {"kind": "team_reply", "text": "后落盘、先发生"}, {"ts": at(100)})
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, {"ts": at(50)})
    M.record(LEAD, "team_reply", {"kind": "team_reply", "text": "同一时刻"}, {"ts": at(100)})
    assert [(r["at"], r["text"]) for r in M.load(LEAD)] == [
        (at(50), DIRECT["text"]), (at(100), "后落盘、先发生"), (at(100), "同一时刻")]


def test_bad_rows_are_skipped(board, M):
    p = M.path(LEAD)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    body = ('{"kind": "team_reply", "at": %d, "text": "好行"}\n'
            "\n"
            "不是 JSON\n"
            '{"kind": "team_reply", "at": %d, "text": "半行' % (at(10), at(20)))
    with open(p, "w", encoding="utf-8") as f:
        f.write(body)
    assert M.load(LEAD) == [{"at": at(10), "kind": "team_reply", "text": "好行", "member": "", "msid": ""}]
    with open(p, "a", encoding="utf-8") as f:
        f.write('\n{"kind": "别的", "at": %d, "text": "不认识的种类"}\n'
                '{"kind": "team_reply", "text": "没有时刻"}\n' % at(30))
    assert [r["text"] for r in M.load(LEAD)] == ["好行"]


def test_missing_values_and_strangers_do_not_become_keys_or_crashes(board, M):
    p = M.path(LEAD)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "team_direct", "at": at(10), "text": "键不全",
                            "n_images": "不是数", "多出来的键": 1}) + "\n")
        f.write(json.dumps({"kind": "team_reply", "at": at(20), "msid": 5}) + "\n")
    assert M.load(LEAD) == [
        {"at": at(10), "kind": "team_direct", "text": "键不全", "to": [], "results": [],
         "n_images": 0, "files": []},
        {"at": at(20), "kind": "team_reply", "text": "", "member": "", "msid": "5"}]


def test_no_file_and_no_valid_sid(board, M):
    assert M.load(LEAD) == []
    assert M.load("../../" + "x" * 90) == [] and M.load(None) == []
    assert M.record("bad/sid", "team_reply", {"kind": "team_reply", **REPLY}) is False
    assert M.record(LEAD, "别的", {"kind": "别的"}) is False
    assert M.record(LEAD, "team_reply", "不是字典") is False
    assert not os.path.exists(os.path.join(str(board), "marks"))


def test_drop_removes_the_file_and_is_quiet_the_second_time(board, M):
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, {"ts": at(10)})
    M.drop(LEAD)
    assert M.load(LEAD) == [] and not os.path.exists(M.path(LEAD))
    M.drop(LEAD)
    M.drop("bad/sid")


def test_only_the_most_recent_rows_are_read_back(board, M):
    p = M.path(LEAD)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        for i in range(M.MAX_ROWS + 10):
            f.write(json.dumps({"kind": "team_reply", "at": at(i), "text": str(i)}) + "\n")
    rows = M.load(LEAD)
    assert len(rows) == M.MAX_ROWS and rows[0]["text"] == "10" and rows[-1]["text"] == str(M.MAX_ROWS + 9)


def test_a_locked_file_is_retried_then_read(board, M, monkeypatch):
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, {"ts": at(10)})
    real = M._open
    state = {"n": 0, "slept": 0}
    monkeypatch.setattr(M, "_sleep", lambda s: state.__setitem__("slept", state["slept"] + 1))

    def flaky(p, *a, **k):
        if str(p) == M.path(LEAD) and state["n"] < M._READ_TRIES - 1:
            state["n"] += 1
            raise PermissionError("正被占用")
        return real(p, *a, **k)
    monkeypatch.setattr(M, "_open", flaky)
    assert [r["text"] for r in M.load(LEAD)] == ["PASS"]
    assert state["slept"] == state["n"] == M._READ_TRIES - 1


def test_a_file_that_stays_locked_reads_as_empty_with_a_log_line(board, M, monkeypatch, caplog):
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, {"ts": at(10)})
    monkeypatch.setattr(M, "_sleep", lambda s: None)
    real = M._open

    def always(p, *a, **k):
        if str(p) == M.path(LEAD):
            raise PermissionError("一直被占用")
        return real(p, *a, **k)
    monkeypatch.setattr(M, "_open", always)
    with caplog.at_level(logging.WARNING):
        assert M.load(LEAD) == []
    assert any("读不出来" in r.getMessage() for r in caplog.records)


def test_a_failed_write_is_reported_once_and_does_not_raise(board, M, monkeypatch, caplog):
    def full(*a, **k):
        raise OSError("盘满了")
    monkeypatch.setattr(M, "_open", full)
    monkeypatch.setattr(M, "_warned", set())        # 「只报一次」是按会话记的：这条用例自己数
    with caplog.at_level(logging.WARNING):
        assert M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}) is False
        assert M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}) is False
    assert sum("没能落盘" in r.getMessage() for r in caplog.records) == 1
    assert M.load(LEAD) == []


def test_ledger_events_become_records_of_the_same_shape(M):
    good = {"type": "team_reply", "seq": 3, "ts": at(250), "kind": "team_reply", **REPLY}
    assert M.from_ledger(good) == {"at": at(250), "kind": "team_reply", "text": "PASS",
                                   "member": "审核", "msid": "member-session-01"}
    assert M.from_ledger({"type": "team_direct", "seq": 1, "ts": at(150), **DIRECT})["to"] == ["审核"]
    assert M.from_ledger({"type": "user_echo", "seq": 2, "ts": at(1), "text": "问"}) is None
    assert M.from_ledger({"type": "team_reply", "seq": 4, "text": "没有时刻"}) is None
    assert M.from_ledger(None) is None


# ---- 接线：发事件的两个位置都落盘；删会话清掉；两张卡的名字只有一份 ----

def test_both_places_that_emit_a_card_also_record_it():
    src = inspect.getsource(TR)
    direct = src[src.index("def team_direct():"):src.index("@team_bp.route(", src.index("def team_direct():"))]
    assert '_MARKS.record(s.sid, "team_direct", line, s.emit(line))' in direct
    assert 'line = {"kind": "team_direct"' in direct
    replied = inspect.getsource(TR._member_replied)
    assert '_MARKS.record(root, "team_reply", card, lead.emit(card))' in replied
    # 负责人不在内存时画不进会话流，持久记录照落
    assert "_MARKS.record(root, \"team_reply\", card)" in replied
    assert "from .team import marks as _MARKS" in src


def test_deleting_the_lead_session_drops_its_cards():
    cascade = inspect.getsource(TR.delete_cascade)
    assert "_MARKS.drop(sid)" in cascade and "_STORE.discard(sid)" in cascade
    assert cascade.index("_STORE.discard(sid)") < cascade.index("_MARKS.drop(sid)")


def test_the_card_names_are_one_list():
    from src.harness.team import marks
    assert H._TEAM_MARKS == marks.KINDS == CARDS
    assert set(marks.FIELDS) == set(marks.KINDS)


# ---- 回收：订阅刚归零的投影不收 ----

def _idle(feed, s, age=1000):
    feed.last_ingest_at = time.time() - age
    s.busy = False
    return feed


def test_a_feed_whose_subscriber_just_left_is_not_reaped(hub):
    """刷新页面：订阅断开一两秒再回来。会话早就空闲，恰逢回收扫描也不能被收走。"""
    s = hub()
    feed = _idle(H.v4_main_feed(s), s)
    feed.sub_acquire()
    feed.sub_release()
    H.v4_reap_idle()
    assert H._main_feeds.get(LEAD) is feed


def test_once_the_resub_grace_has_passed_it_is_reaped(hub):
    s = hub()
    feed = _idle(H.v4_main_feed(s), s)
    feed.sub_acquire()
    feed.sub_release()
    feed._subs_zero_at = time.time() - (H._MAIN_RESUB_GRACE_S + 1)
    H.v4_reap_idle()
    assert LEAD not in H._main_feeds and LEAD in H._main_wanted       # 订阅意向照旧留着


def test_a_feed_nobody_ever_subscribed_to_is_reaped_as_before(hub):
    s = hub()
    _idle(H.v4_main_feed(s), s)
    H.v4_reap_idle()
    assert LEAD not in H._main_feeds


def test_a_feed_with_a_subscriber_is_never_reaped(hub):
    s = hub()
    feed = _idle(H.v4_main_feed(s), s)
    feed.sub_acquire()
    feed.sub_acquire()
    feed.sub_release()
    H.v4_reap_idle()
    assert H._main_feeds.get(LEAD) is feed and feed.subs_n() == 1


def test_coming_back_and_leaving_again_restarts_the_grace(hub):
    s = hub()
    feed = _idle(H.v4_main_feed(s), s)
    feed.sub_acquire()
    feed.sub_release()
    feed._subs_zero_at = time.time() - (H._MAIN_RESUB_GRACE_S + 60)     # 走开很久了
    feed.sub_acquire()                                                  # 回来
    assert feed.subs_quiet_s() is None
    feed.sub_release()                                                  # 又刷新了一下
    H.v4_reap_idle()
    assert H._main_feeds.get(LEAD) is feed


def test_an_extra_release_does_not_restart_the_grace(hub):
    s = hub()
    feed = _idle(H.v4_main_feed(s), s)
    feed.sub_acquire()
    feed.sub_release()
    feed._subs_zero_at = time.time() - (H._MAIN_RESUB_GRACE_S + 1)
    feed.sub_release()                       # 多退一次（防御性下限）：归零时刻不刷新
    H.v4_reap_idle()
    assert LEAD not in H._main_feeds


# ---- 对照（变异）：把这些保护拿掉，上面盯的行为必须不成立 ----

def _mutate(monkeypatch, mod, name, frm, to):
    """把模块里某个函数的源码改一处，重新定义回模块里（用例结束自动还原）。"""
    src = inspect.getsource(getattr(mod, name)).replace("\r\n", "\n")
    assert frm in src, "变异没有命中：" + name
    monkeypatch.setattr(mod, name, getattr(mod, name))        # 记下原值，用例后还原
    exec(compile(src.replace(frm, to), "<变异 " + name + ">", "exec"), mod.__dict__)


def test_mutant_without_placing_the_cards_the_rebuild_loses_them(hub, monkeypatch):
    s = hub()
    s.card("team_direct", 150, **DIRECT)
    s.card("team_reply", 250, **REPLY)
    monkeypatch.setattr(H, "_place_marks", lambda feed, marks, upto: None)
    assert cards(H.v4_main_feed(s)) == []        # 修复前的样子：重建之后两张卡没了


def test_mutant_without_the_dedup_a_card_is_drawn_twice(hub, M, monkeypatch):
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    _mutate(monkeypatch, H, "_team_marks_before",
            "if _M.key(m) not in seen:", "if True:")
    assert cards(H.v4_main_feed(s)) == [("team_reply", "PASS"), ("team_reply", "PASS")]


def test_mutant_without_registering_the_card_the_replay_draws_it_again(hub, monkeypatch):
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    _mutate(monkeypatch, H, "_place_marks", "feed._remember_seq(m[\"seq\"])", "pass")
    feed = H.v4_main_feed(s)
    feed.ingest(e)
    assert cards(feed) == [("team_reply", "PASS"), ("team_reply", "PASS")]


def test_mutant_without_the_resub_grace_a_refresh_costs_a_rebuild(hub, monkeypatch):
    s = hub()
    feed = _idle(H.v4_main_feed(s), s)
    feed.sub_acquire()
    feed.sub_release()
    monkeypatch.setattr(H, "_MAIN_RESUB_GRACE_S", 0.0)
    H.v4_reap_idle()
    assert LEAD not in H._main_feeds       # 宽限为 0：刷新的那一两秒撞上扫描就被收走


def test_mutant_bad_rows_not_skipped(board, M):
    """拿掉「坏行跳过」之后，同一个坏文件会让读的人直接炸——上面「坏行跳过」那条盯的
    正是这一步。"""
    p = M.path(LEAD)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write('{"kind": "team_reply", "at": %d, "text": "好行"}\n半行\n' % at(10))
    assert [r["text"] for r in M.load(LEAD)] == ["好行"]
    src = inspect.getsource(M.load).replace("\r\n", "\n")
    frm = "        except ValueError:\n            continue"
    assert frm in src
    ns = dict(M.__dict__)
    exec(compile(src.replace(frm, "        except ValueError:\n            raise"),
                 "<变异 load>", "exec"), ns)
    with pytest.raises(ValueError):
        ns["load"](LEAD)


def test_mutant_without_bare_marks_a_restart_loses_the_cards_of_an_empty_transcript(hub, M, monkeypatch):
    """拿掉「转写是空的也放卡」这一步：只剩盘上记录的会话重启之后两张卡没了。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    s2 = s.restarted()
    with CS._sessions_lock:
        CS._sessions[LEAD] = s2
    monkeypatch.setattr(H, "_bare_marks", lambda feed, s: None)
    assert cards(H.v4_main_feed(s2)) == []


def test_mutant_counting_the_cards_as_output_skips_the_full_replay(hub, M, monkeypatch):
    """直插的卡算作「有产出」：零产出的判据被破坏，账本不再从头重放，水位之前的事件
    （这里那一问和那张新卡）永久不可恢复。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, {"ts": at(50)})
    s = hub()
    s.card("user_echo", 120, text="重启后的第一问")
    s.card("team_reply", 250, **REPLY)
    monkeypatch.setattr(H, "_has_rows", lambda feed: bool(feed.snap["rows"]))
    assert shape(H.v4_main_feed(s)) == ["[team_direct]"]


def test_mutant_putting_ledger_cards_in_by_hand_puts_them_before_earlier_events(hub, monkeypatch):
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    s.card("user_echo", 120, text="先问的")
    s.card("team_direct", 150, **DIRECT)
    _mutate(monkeypatch, H, "_bare_marks", "s.log.last_seq, False)", "s.log.last_seq, True)")
    assert shape(H.v4_main_feed(s)) == ["[team_direct]", "user_input:先问的"]


def test_mutant_letting_the_card_vouch_for_the_turn_reopens_the_finished_turn(hub, monkeypatch):
    bs = at(350) + 500
    s = hub()
    s.card("team_reply", 350, **REPLY)
    s.busy, s.busy_since = True, bs
    monkeypatch.setattr(H, "_is_placed_mark", lambda r: False)
    assert _last_header(H.v4_main_feed(s))["state"] == "running"
