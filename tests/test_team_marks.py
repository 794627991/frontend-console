# -*- coding: utf-8 -*-
"""负责人会话流里那两张卡——用户 @ 成员的那一行（team_direct）、成员答复的回显
（team_reply）——为什么会在、怎么才一直在。

它们不进 CLI 转写：发出事件时记在后端的账本里（账本每一条都逐行落到持久日志），同时
往盘上追加一行记录。主投影重建是「把事件再喂一遍归约器」：日志覆盖全程的会话直接重放，
日志开始记之前的历史从转写合成。两处任一没接上，重建出来的会话流里就没有它们（用户实锤
「刚才还在，突然就没了，没切会话」；用户拍板「这个红框内的回来的通知卡我很喜欢，务必
保留」「希望一直在」，含重启）。钉住：

  · 日志开始记之前的那段历史合成时，两张卡按时刻放回转写行之间；比转写最后一行晚的放末尾
  · 盘上的持久记录、日志开头那一段里的卡事件，同一张不重画；同一条事件再投递不画第二遍
  · 账本里已经没有了（重启过 / 被新事件挤出）、只剩盘上的记录：照样放回
  · 日志覆盖全程的会话（转写还没落盘的新会话、重启之后）：原样重放，两张卡在
  · 日志开始记之后发的消息转写里也有：只由重放画一遍
  · 转写是空的（新开的负责人会话里直接 @ 成员：那条消息不进 CLI）+ 重启过：照样回来；
    只有盘上记录的卡不算「有产出」，复用窗到期后正常重建
  · 发事件的同时落盘；读回按时刻升序，坏行跳过；删会话时清掉
  · 订阅刚归零的投影不被回收（刷新页面 / 判死重连的那一两秒）

任务板目录（记录文件在它下面）、wseq 高水位文件、持久日志都钉到 pytest 的临时目录
（测试身份下是工程内 .temp）。转写不读盘：transcript_for 换成返回固定几行。会话是替身，
账本是真的。
"""
import datetime
import inspect
import json
import logging
import os
import sys
import textwrap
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
from src.harness import v4rebuild as RB                 # noqa: E402
from src.harness import consts as CS                   # noqa: E402
from src.harness.team import store as ST               # noqa: E402

CARDS = ("team_direct", "team_reply")
LEAD = "lead-session-0001"
T0 = 1_800_000_000_000          # 转写行的基准时刻（毫秒）
OLD_SEQ = 900                  # 「日志开始记之前就已经发过的事件」的账本水位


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
    old_journal = ES._JOURNAL_DIR
    ES._JOURNAL_DIR = str(tmp_path_factory.mktemp("journal_marks"))
    old_boot = F.V4Feed._boot_path
    F.V4Feed._boot_path = staticmethod(lambda: os.path.join(ES._WSEQ_DIR, "BOOT"))
    F.V4Feed._boot = None
    yield
    ES._WSEQ_DIR = old
    ES._JOURNAL_DIR = old_journal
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

    def mk(sid=LEAD, old=True):
        H.v4_main_want(sid)                 # 真实流程：路由先登记订阅意向，再建投影
        s = Sess(sid, old=old)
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
    """会话替身：v4hub 冷建会摸到的那几样。账本是真的；session_id 为空，不去扫任何转写。

    old=True 是「日志开始记之前就在用的会话」：账本水位已经走到 OLD_SEQ，那之前的事件体
    没有、历史只在转写里。old=False 是日志开始记之后新开的会话：从第一条事件起都有日志。"""

    def __init__(self, sid, old=False):
        self.sid = sid
        self.old = old
        self.session_id = None
        self.log = SessionEventLog(sid)
        if old:
            self.log.restore(self.log.epoch, OLD_SEQ, 0)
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
        s = Sess(self.sid, old=self.old)
        s.log.restore(self.log.epoch, self.log.last_seq, self.log.wseq_hwm)
        return s

    def say(self, sec, text, origin="userInput"):
        """用户发了一条消息：照真实顺序——先开回合，再出用户气泡。返回这一回合的回合号。"""
        turn = "turn-%d" % at(sec)
        self._turn_id = turn
        self.log.emit({"kind": "turn_started", "origin": origin, "ts": at(sec)}, turn=turn)
        self.log.emit({"kind": "user_echo", "text": text, "ts": at(sec)}, turn=turn)
        return turn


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


def test_a_message_that_is_in_both_the_transcript_and_the_log_is_drawn_once(hub, monkeypatch):
    """日志开始记之后发的消息，转写里也有它（CLI 落盘了）。合成只取早于日志里第一次
    回合开始的行，这一条只由重放画——不靠文本或时刻去重，分界落在回合起点上。"""
    lines = LINES + [{"role": "user", "ts": iso(at(410)), "text": "第三问"},
                     {"role": "assistant", "ts": iso(at(420)), "text": "第三答", "model": "m"}]
    monkeypatch.setattr(TX, "transcript_for", lambda s: [dict(x) for x in lines])
    s = hub()                                   # 日志开始记之前就在用的会话
    s.say(400, "第三问")                         # 日志里第一次回合开始；转写行晚 10 秒落盘
    assert shape(H.v4_main_feed(s)) == [
        "#", "user_input:第一问", "assistant_text:第一答",
        "#", "user_input:第二问", "#", "user_input:第三问"]


def test_zero_transcript_output_still_replays_the_whole_ledger(hub, monkeypatch):
    """转写还没落盘（新会话的首回合）：日志从第一条事件起都在，原样重放，两张卡在。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub(old=False)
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
    s = hub(old=False)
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
    assert s.log.journal_scan()["reason"] == "missing"       # 这个会话没记过任何事件
    assert cards(H.v4_main_feed(s)) == [("team_reply", "PASS")]


def test_after_a_restart_old_cards_come_first_and_new_events_follow(hub, M, monkeypatch):
    """重启前的卡（只在盘上）排在前面，重启后记进日志的回合跟在后面。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, {"ts": at(50)})
    s = hub()                                            # 重启之后接着记日志
    s.say(120, "重启后的第一问")
    s.card("team_reply", 250, **REPLY)
    feed = H.v4_main_feed(s)
    assert shape(feed) == ["[team_direct]", "#", "user_input:重启后的第一问", "[team_reply]"]
    marks = [r for r in feed.snap["rows"] if r.get("mkind") in CARDS]
    assert [r.get("atSeq") for r in marks] == [0, s.log.last_seq]      # 前一张是合成放回的，后一张是重放画的


def test_with_no_transcript_cards_left_in_the_ledger_are_drawn_by_the_replay(hub, M, monkeypatch):
    """日志里记着的卡由重放按序号画，排在它之前的事件后面；盘上同一张不重画。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    s.say(120, "先问的")
    e1 = s.card("team_direct", 150, **DIRECT)
    e2 = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_direct", {"kind": "team_direct", **DIRECT}, e1)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e2)
    assert shape(H.v4_main_feed(s)) == ["#", "user_input:先问的", "[team_direct]", "[team_reply]"]


def test_cards_alone_do_not_make_an_empty_transcript_count_as_output(hub, M, monkeypatch):
    """「有没有产出」的判定不看只有盘上记录的卡：这种会话重启之后，投影照旧不缓存
    （之后 CLI 落盘了才能重新合成，缓存了的话转写里的历史进不来），复用窗内拿到的
    是同一个带卡的实例。"""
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


def test_when_the_reuse_window_ends_the_session_is_rebuilt_not_promoted(hub, M, monkeypatch):
    """复用窗到期后正常重建，不把那个只有卡的实例转正——转正之后这个会话不会再重建，
    之后落盘的转写、记进日志的新回合都进不来。窗内到达的消息已经在持久日志里，
    重建时连它一起出来。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    s2 = s.restarted()
    with CS._sessions_lock:
        CS._sessions[LEAD] = s2
    spare = H.v4_main_feed(s2)
    assert LEAD in H._empty_feeds and LEAD not in H._main_feeds
    s2.say(400, "窗内到的消息")                     # 记进了持久日志
    with H._lock:                                   # 复用窗到期
        _e = H._empty_feeds[LEAD]
        H._empty_feeds[LEAD] = (_e[0], time.time() - 40, _e[2])
    feed = H.v4_main_feed(s2)
    assert feed is not spare
    assert shape(feed) == ["[team_reply]", "#", "user_input:窗内到的消息"]
    assert LEAD in H._main_feeds and LEAD not in H._empty_feeds


def _last_header(feed):
    return next(r for r in reversed(feed.snap["rows"]) if r.get("kind") == "turn_header")


def test_a_card_right_before_an_in_flight_turn_does_not_close_or_split_it(hub, monkeypatch):
    """成员答复的回显卡紧跟着它叫醒负责人的那一回合。日志开始记的时候这一回合正开着
    （它的回合开始没记到）：重建之后它还是开着的，之后的事件接在它上面，不另起一个头。"""
    lines = LINES + [{"role": "sysnote", "kind": "team-note",
                      "ts": iso(at(360)), "text": "[团队] 审核 答复了你的 @"}]
    monkeypatch.setattr(TX, "transcript_for", lambda s: [dict(x) for x in lines])
    s = hub()
    s.card("team_reply", 350, **REPLY)
    s.busy, s._turn_id = True, "turn-live"
    feed = H.v4_main_feed(s)
    head = _last_header(feed)
    assert (head["turnId"], head["state"], head["origin"]) == ("turn-live", "running", "team_notice")
    assert feed.snap["state"]["busy"] is True
    assert [r["mkind"] for r in feed.snap["rows"] if r.get("mkind") in CARDS] == ["team_reply"]
    # 之后这一回合的正文与收口到达：落在同一个回合上
    feed.ingest({"seq": s.log.last_seq + 1, "ts": at(370), "turn": "turn-live",
                 "type": "cli_stream", "data": {"type": "assistant", "message": {
                     "model": "m", "content": [{"type": "text", "text": "收到"}]}}})
    feed.ingest({"seq": s.log.last_seq + 2, "ts": at(380), "turn": "turn-live",
                 "type": "turn_complete", "data": {"duration_ms": 9000}})
    heads = [r for r in feed.snap["rows"] if r.get("kind") == "turn_header"]
    assert len(heads) == 3 and heads[-1]["rowId"] == head["rowId"]
    assert (heads[-1]["state"], heads[-1]["activeMs"]) == ("success", 9000)
    assert [r.get("text") for r in feed.snap["rows"] if r.get("kind") == "assistant_text"][
        -1] == "收到"


def test_a_finished_session_is_rebuilt_with_every_turn_closed(hub, monkeypatch):
    """对照：会话空闲时，合成出来的历史每个回合都是收口的（没有人会让它重新开着）。"""
    lines = LINES + [{"role": "sysnote", "kind": "team-note",
                      "ts": iso(at(360)), "text": "[团队] 审核 答复了你的 @"}]
    monkeypatch.setattr(TX, "transcript_for", lambda s: [dict(x) for x in lines])
    feed = H.v4_main_feed(hub())
    heads = [r for r in feed.snap["rows"] if r.get("kind") == "turn_header"]
    assert [h["origin"] for h in heads] == ["userInput", "userInput", "team_notice"]
    assert all(h["state"] == "success" and h.get("endedAt") for h in heads)
    assert not feed.snap["state"].get("busy")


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
    with caplog.at_level(logging.WARNING, logger="src.harness.v4rebuild"):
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
    assert RB._TEAM_MARKS == marks.KINDS == CARDS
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
    """把模块或类里某个函数的源码改一处，重新定义回去（用例结束自动还原）。"""
    src = textwrap.dedent(inspect.getsource(getattr(mod, name)).replace("\r\n", "\n"))
    assert frm in src, "变异没有命中：" + name
    monkeypatch.setattr(mod, name, getattr(mod, name))        # 记下原值，用例后还原
    ns = dict(mod.__dict__ if inspect.ismodule(mod)
              else sys.modules[mod.__module__].__dict__)
    exec(compile(src.replace(frm, to), "<变异 " + name + ">", "exec"), ns)
    setattr(mod, name, ns[name])


def test_mutant_without_placing_the_cards_the_rebuild_loses_them(hub, monkeypatch):
    s = hub()
    s.card("team_direct", 150, **DIRECT)
    s.card("team_reply", 250, **REPLY)
    monkeypatch.setattr(RB, "_team_card_rows", lambda s, head: [])
    assert cards(H.v4_main_feed(s)) == []        # 修复前的样子：重建之后两张卡没了


def test_mutant_without_the_dedup_a_card_is_drawn_twice(hub, M, monkeypatch):
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    _mutate(monkeypatch, RB, "_team_card_rows",
            "if _M.key(m) not in seen:", "if True:")
    assert cards(H.v4_main_feed(s)) == [("team_reply", "PASS"), ("team_reply", "PASS")]


def test_mutant_without_registering_the_card_the_replay_draws_it_again(hub, monkeypatch):
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    _mutate(monkeypatch, RB._Synth, "line",
            'seq=l.get("seq") or 0,', "seq=0,")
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
    """拿掉「转写是空的也把卡放回来」这一步：只剩盘上记录的会话重启之后两张卡没了。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    s2 = s.restarted()
    with CS._sessions_lock:
        CS._sessions[LEAD] = s2
    monkeypatch.setattr(RB, "_team_card_rows", lambda s, head: [])
    assert cards(H.v4_main_feed(s2)) == []


def test_mutant_counting_the_cards_as_output_caches_an_empty_projection(hub, M, monkeypatch):
    """只有盘上记录的卡算作「有产出」：这种空投影被缓存进注册表，之后转写落盘的历史
    进不来。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    s2 = s.restarted()
    with CS._sessions_lock:
        CS._sessions[LEAD] = s2
    monkeypatch.setattr(RB, "has_substance", lambda feed, full: bool(feed.snap["rows"]))
    H.v4_main_feed(s2)
    assert LEAD in H._main_feeds


def test_mutant_promoting_the_spare_instance_hides_what_came_later(hub, M, monkeypatch):
    """复用窗一到就把只有卡的那个实例转正：之后记进日志的回合，在这个会话的投影里
    再也看不到。"""
    monkeypatch.setattr(TX, "transcript_for", lambda s: [])
    s = hub()
    e = s.card("team_reply", 250, **REPLY)
    M.record(LEAD, "team_reply", {"kind": "team_reply", **REPLY}, e)
    s2 = s.restarted()
    with CS._sessions_lock:
        CS._sessions[LEAD] = s2
    H.v4_main_feed(s2)
    s2.say(400, "窗内到的消息")
    with H._lock:
        _e = H._empty_feeds[LEAD]
        H._empty_feeds[LEAD] = (_e[0], time.time() - 40, _e[2])
    _mutate(monkeypatch, H, "v4_main_feed",
            "            _empty_feeds.pop(sid, None)\n        if blk is None:",
            "            _empty_feeds.pop(sid, None)\n"
            "            _main_feeds[sid] = _e[2]\n"
            "            return _e[2]\n"
            "        if blk is None:")
    assert shape(H.v4_main_feed(s2)) == ["[team_reply]"]      # 修复前的样子：新回合不见了


def test_mutant_without_the_cut_a_message_in_both_sources_is_drawn_twice(hub, monkeypatch):
    """合成不按分界截断：转写里的行全部合成一遍，日志里的同一条再重放一遍。"""
    lines = LINES + [{"role": "user", "ts": iso(at(410)), "text": "第三问"}]
    monkeypatch.setattr(TX, "transcript_for", lambda s: [dict(x) for x in lines])
    s = hub()
    s.say(400, "第三问")
    _mutate(monkeypatch, RB, "_history_rows", "if upto is not None:", "if False:")
    assert [t for t in shape(H.v4_main_feed(s)) if t.endswith("第三问")] == [
        "user_input:第三问"] * 2


def test_mutant_without_aligning_the_in_flight_turn_it_comes_back_closed(hub, monkeypatch):
    """拿掉「在飞回合对齐」：日志开始记时正开着的那个回合被合成收口，之后的事件
    另起一个没有来源的头。"""
    lines = LINES + [{"role": "sysnote", "kind": "team-note",
                      "ts": iso(at(360)), "text": "[团队] 审核 答复了你的 @"}]
    monkeypatch.setattr(TX, "transcript_for", lambda s: [dict(x) for x in lines])
    s = hub()
    s.busy, s._turn_id = True, "turn-live"
    monkeypatch.setattr(RB, "_live_turn", lambda s, events: "")
    head = _last_header(H.v4_main_feed(s))
    assert (head["turnId"], head["state"]) != ("turn-live", "running")
