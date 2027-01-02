# -*- coding: utf-8 -*-
"""主投影的冻结区：什么时候冻、什么不冻、怎么合并着读、冷建怎么接着放、坏了怎么回。

对照只有一条标准：分了层的投影，往上翻页取回来的全量行、出线快照的全量统计（刻度、轮数、首行）、冷建之后的
样子，要与不分层的那一份逐行相等。账本与归约器是真的对象，冻结区落在账本日志的旁边（都在工程内 .temp）。
"""
import json
import os
import sys
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.eventlog.log import SessionEventLog                 # noqa: E402
from src.eventlog import journal as J                         # noqa: E402
from src.eventlog import store as ES                          # noqa: E402
from src.harness import v4feed as F                          # noqa: E402
from src.harness import v4freeze as FZ                       # noqa: E402
from src.harness import v4proto as P                         # noqa: E402
from src.harness import v4rebuild as RB                      # noqa: E402
from tests.helpers import big_session as bs                  # noqa: E402

T0 = 1_800_000_000_000
BIG = 10 ** 9                 # 比任何行号都大：取「末尾之前」的页
MSG = 3                       # 每个回合几条助手消息（每条：思考、正文、一次工具调用）→ 一个回合 11 行


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    pass


def _turns(n, msgs=MSG, base=0):
    """n 个回合的清单（导出格式，见 big_session.steps_from_turns 读的字段）。base 让回合号错开（往一份剧本后追加时用）。"""
    out, t = [], T0 + base * 10_000
    for i in range(1, n + 1):
        start = t
        blocks = []
        for j in range(msgs):
            blocks.append({"kind": "think", "start": t, "end": t + 50, "text": "思考 %d-%d " % (i, j) * 20})
            blocks.append({"kind": "text", "start": t, "end": t + 60, "text": "正文 %d-%d" % (i, j)})
            blocks.append({"kind": "tool", "id": "toolu_%d_%d_%d" % (base, i, j), "name": "Read",
                           "input": {"file_path": "a.py"}, "output": "结果" * 20, "error": False,
                           "start": t, "end": t + 100})
            t += 200
        out.append({"id": "turn_%03d" % (i + base), "start": start, "end": t, "model": "m",
                    "user": {"text": "提问 %d" % i, "files": []},
                    "msgs": [{"at": start, "blocks": blocks}]})
        t += 300
    return out


def _build(n=60):
    """同一份账本喂两份投影：feed 挂着账本（会冻），plain 不挂（全量行，当对照）。"""
    log, feed, plain = _open()
    _run(log, feed, plain, _turns(n))
    return log, feed, plain


def _open(tag=""):
    log = SessionEventLog("fz%s-%d" % (tag, os.getpid()))
    feed = F.V4Feed(epoch=log.epoch, wseq_base=0)
    feed.log_store = log
    plain = F.V4Feed(epoch=log.epoch, wseq_base=0)
    return log, feed, plain


def _run(log, feed, plain, turns):
    """真账本落账，同一份信封喂两份归约器。"""
    _run_steps(log, feed, plain, bs.steps_from_turns(turns))


def _run_steps(log, feed, plain, steps):
    for turn, item, batch in steps:
        assert batch is None, "这个夹具只认非流式的事件步"
        env = log.emit(item, turn=turn)
        feed.ingest(env)
        plain.ingest(env)


def _usage_steps(turns):
    """每个回合收口之前落一条带用量的 result 帧（容量卡的累计输出、命中率、均速、首字延迟都从它结算），
    每 3 个回合再落一条带 tokens 的子代理结果（子代理那本账走另一处累加点）。"""
    steps, k = [], 0
    for turn, item, batch in bs.steps_from_turns(turns):
        steps.append((turn, item, batch))
        if item["kind"] == "turn_complete":
            k += 1
            steps.append((turn, {"kind": "event", "ts": item["ts"], "turn": turn, "data": {
                "type": "result", "usage": {"output_tokens": 100, "input_tokens": 300, "cache_read_input_tokens": 100},
                "duration_ms": 1234, "ttft_stream_ms": 300}}, None))
            if k % 3 == 0:
                steps.append((turn, {"kind": "subagent_result", "ts": item["ts"], "tid": "", "task_id": "a%d" % k,
                                     "aid": "a%d" % k, "tokens": 7, "ok": True, "brief": "结论"}, None))
    return steps


def _book(f):
    """容量卡读的那几本账。"""
    return (f._tps["all"], f._tps["sub"], f._tps["ttft"], f._tps["hit"], f._tps["avg"],
            f._cache_n, f._cache_r, f._all_gen_ms, f._rated_out)


def _all_rows(feed, limit=200):
    """从末尾一路往前取页，拼回全量行（前端往上翻到头看到的就是它）。"""
    rows, before, pages = [], BIG, 0
    while True:
        page = feed.older_page(before, limit)
        assert not page.get("broken"), page
        if not page["rows"]:
            break
        rows = page["rows"] + rows
        before = page["rows"][0]["rowId"]
        pages += 1
        if not page["more"]:
            break
    return rows, pages


def _wire(feed):
    return feed.snapshot_wire()


def _pages_like_unlayered(feed, plain, limit):
    """从末尾一页页往前翻：每一页都与不分层的那一份按行号切出来的那一页逐行相等——页是「这一行之前的最后
    limit 行」，散在冻结区行号里的游离行也占名额。返回翻了几页。"""
    whole = plain.snap["rows"]
    before, pages = BIG, 0
    while True:
        page = feed.older_page(before, limit)
        assert not page.get("broken"), page
        want, more = P.older_rows(whole, before, limit)
        assert [r["rowId"] for r in page["rows"]] == [r["rowId"] for r in want], "第 %d 页" % (pages + 1)
        assert page["more"] is more
        if not page["rows"] or not page["more"]:
            break
        before = page["rows"][0]["rowId"]
        pages += 1
    return pages


def _cold(log, sid=None):
    """另一个进程形态：只凭持久日志重建。"""
    cl = SessionEventLog(sid or log.sid)
    cl.restore(log.epoch, log.last_seq, log.wseq_hwm)
    cold = F.V4Feed(epoch=cl.epoch, wseq_base=cl.wseq_hwm)
    cold.log_store = cl
    sess = types.SimpleNamespace(sid=cl.sid, session_id=None, _turn_id="", _held=False, busy=False, busy_since=0,
                                 queue_list=lambda: [], log=cl)
    return cl, cold, sess


def _count_ingest(cold):
    n = {"n": 0}
    real = cold.ingest

    def counting(env):
        n["n"] += 1
        return real(env)
    cold.ingest = counting
    return n


# ---------------------------------------------------------------- 什么时候冻、冻了什么

def test_rows_beyond_the_window_go_to_disk_and_memory_keeps_the_window():
    log, feed, plain = _build(60)
    fz = feed._frozen
    assert fz is not None, "60 个回合早就掉出 21 回合的窗口，该冻了"
    hot = feed.snap["rows"]
    all_n = len(plain.snap["rows"])
    # 攒满一块（256 行）才冻：热区是 21 回合的窗口再加上不够一块的零头
    assert fz.n >= FZ.BLOCK_ROWS and len(hot) == all_n - fz.n
    assert len(hot) <= 22 * 11 + FZ.BLOCK_ROWS
    # 热区是行号连续的尾部段，从窗口第一个回合的回合头起
    assert [r["rowId"] for r in hot] == list(range(hot[0]["rowId"], hot[0]["rowId"] + len(hot)))
    assert hot[0]["kind"] == "turn_header"
    assert feed._hot_first == hot[0]["rowId"] == fz.last_row + 1
    assert feed.snap["total"] == all_n
    # 冻结区两个文件在账本日志的旁边
    root = os.path.dirname(log.store.journal.path)
    assert os.path.dirname(fz.data_path) == root and os.path.dirname(fz.idx_path) == root
    assert os.path.getsize(fz.data_path) == fz.idx["data_len"] > 0
    # 块按 256 行切，最后一块可以不满
    assert [b["n"] for b in fz.idx["blocks"]][:-1] == [FZ.BLOCK_ROWS] * (len(fz.idx["blocks"]) - 1)


def test_a_small_session_or_one_still_inside_the_window_never_freezes():
    log, feed, plain = _build(21)
    assert feed._frozen is None and feed._hot_first == 0
    assert [r["rowId"] for r in feed.snap["rows"]] == list(range(1, 21 * 11 + 1))


def test_sub_feeds_and_tail_builds_do_not_freeze():
    # 子投影：没有账本
    sub = F.V4Feed(epoch="sub")
    sub._maybe_freeze()
    assert sub._frozen is None
    # 尾部快建：有账本但行号是另一套空间
    log, feed, plain = _build(60)
    tail = F.V4Feed(epoch=log.epoch, wseq_base=0)
    tail.log_store = log
    tail.tail_only = True
    for env in log.journal_tail(400):
        tail.ingest(env)
    tail._maybe_freeze()
    assert tail._frozen is None and tail._hot_first == 0


def test_freezing_waits_for_the_turn_to_settle():
    """回合进行中不冻（写盘不挤在用户等响应的时刻）：窗口外已经攒够一块，忙着的时候调它也不动；收口之后同一次
    调用就冻了。剧本是算过的——20 行一个回合，第 35 回合开口提问那一刻窗口外恰好越过一块（之前的回合收口时
    都不够），所以冻结只可能发生在这一刻或者收口之后。"""
    log, feed, plain = _open("busy")
    steps = bs.steps_from_turns(_turns(35, msgs=6))
    for i, (turn, item, batch) in enumerate(steps):
        env = log.emit(item, turn=turn)
        feed.ingest(env)
        if turn == "turn_035" and item["kind"] == "user_echo":
            break
    assert feed.snap["state"]["busy"] is True and feed._frozen is None, "开口提问那一刻还没冻过"
    with feed._lock:
        start = P.wire_first(feed.snap["rows"], F._TURN_WINDOW, feed._ix)
        cut = feed._cut_row(start)
        assert sum(1 for r in feed.snap["rows"] if r["rowId"] < cut) >= FZ.BLOCK_ROWS, "场景成立：窗口外已经攒够一块"
        feed._maybe_freeze()
        assert feed._frozen is None, "回合进行中不冻"
    for turn, item, batch in steps[i + 1:]:
        env = log.emit(item, turn=turn)
        feed.ingest(env)
    assert feed.snap["state"]["busy"] is False and feed._frozen is not None and feed._frozen.n >= FZ.BLOCK_ROWS


def test_journal_path_follows_the_bound_journal():
    log, feed, plain = _build(60)
    assert feed._journal_path() == log.store.journal.path
    assert F.V4Feed(epoch="sub")._journal_path() is None


# ---------------------------------------------------------------- 读：翻页、出线快照

@pytest.mark.parametrize("limit", [60, 200, 7])
def test_pages_walk_back_to_the_first_row_and_match_the_unlayered_feed(limit):
    log, feed, plain = _build(60)
    rows, pages = _all_rows(feed, limit)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]
    assert rows[0]["rowId"] == 1 and pages > 1


def test_a_page_inside_the_frozen_area_crosses_block_boundaries():
    log, feed, plain = _build(60)
    fz = feed._frozen
    # 跨块的页：从第二块的第一行往前取——前一页要拼上一块的尾巴
    edge = fz.idx["blocks"][1]["first"]
    page = feed.older_page(edge, 5)
    assert [r["rowId"] for r in page["rows"]] == list(range(edge - 5, edge)) and page["more"] is True
    # 页落在热区开头之前、又跨到热区：冻结区与热区接得上
    page = feed.older_page(feed._hot_first + 3, 10)
    assert [r["rowId"] for r in page["rows"]] == list(range(feed._hot_first - 7, feed._hot_first + 3))
    # 取到头：more 为假
    page = feed.older_page(4, 10)
    assert [r["rowId"] for r in page["rows"]] == [1, 2, 3] and page["more"] is False


def test_wire_snapshot_carries_the_whole_session_numbers_from_the_index():
    log, feed, plain = _build(60)
    w, pw = _wire(feed), _wire(plain)
    for k in ("turns", "turnsTotal", "firstAt", "older", "total", "state"):
        assert w[k] == pw[k], k
    # 出线窗口与不分层时一个样：起点还是倒数第 22 个提问行（不多带那个回合的前半截），头留在热区里不出线
    assert w["rows"] == pw["rows"] and w["firstRowId"] == pw["firstRowId"]
    assert w["rows"][0]["kind"] == "user_input" and w["rows"][0]["rowId"] > feed._hot_first
    assert feed.snap["rows"][0]["kind"] == "turn_header" and feed._hot_first < w["firstRowId"]


def _again_script(tail=21):
    """一个回合起了两遍的剧本（上下文压缩后的形态，真数据里就有）：回合 A 起跑 → 一串别的回合（把 A 的头
    挤出窗口冻进冻结区）→ 一个只含续接总结的短回合 → A 用同一个回合号再起跑，带新的提问与回复 → 再来一串回合。
    行数是算过的：冻结区到续接总结回合的前一个为止，续接总结回合是热区第一回合，第二次起跑在冻结点之后——
    续放会真的遇到它。tail 是第二次起跑之后再来几个回合：默认的 21 个只够把窗口推过去、不够再冻一块（第二次
    起跑那一截留在热区里）；给 45 个的话那一截也进冻结区——两截分属两次冻结，刻度账要跨批累积才对得上。"""
    a = _turns(1, msgs=2)[0]
    first = dict(a, id="turn_again")
    again = dict(_turns(1, msgs=2, base=200)[0], id="turn_again",
                 user={"text": "压缩之后的第二个提问", "files": []})
    summary = {"id": "turn_summary", "start": again["start"] - 900, "end": again["start"] - 300, "model": "m",
               "user": {"text": "This session is being continued from a previous conversation", "files": []},
               "msgs": []}
    return _turns(30) + [first] + _turns(41, base=100) + [summary, again] + _turns(tail, base=300)


def test_a_turn_that_restarts_with_the_same_id_grows_no_second_header_after_resume():
    log, feed, plain = _open("again")
    _run(log, feed, plain, _again_script())
    fz = feed._frozen
    heads = [r for r in plain.snap["rows"] if r["kind"] == "turn_header" and r["turnId"] == "turn_again"]
    assert len(heads) == 1 and heads[0]["rowId"] <= fz.last_row, "A 的头在冻结区里"
    assert feed.snap["rows"][0]["turnId"] == "turn_summary" and feed.snap["rows"][0]["kind"] == "turn_header"
    rows, _ = _all_rows(feed)
    assert [r["rowId"] for r in rows] == [r["rowId"] for r in plain.snap["rows"]]
    assert sum(1 for r in rows if r["kind"] == "turn_header" and r["turnId"] == "turn_again") == 1
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess)
    assert cold._turn_rows["turn_again"] == feed._turn_rows["turn_again"] == heads[0]["rowId"]
    crows, _ = _all_rows(cold)
    assert crows == rows, "续放之后与实时路逐行相等：第二次起跑不多出一个头"


def test_an_interrupted_tool_right_before_the_cut_survives_the_resume():
    """切点前一回合的最后一个工具没出结果（用户点过停止的回合都是这个形态）：它留在内存里当游离行，行号落在
    冻结区末行与切点之间。续放的热区起点要回到切点——从末行接着编的话，续放建的第一行会与它同号、被幂等
    判重吞掉，窗口第一个回合的头就没了、后面行号全错位。"""
    steps = bs.steps_from_turns(_turns(60))
    tid = "turn_024"
    last = max(i for i, (t, item, b) in enumerate(steps)
               if t == tid and item.get("kind") == "event" and item["data"].get("type") == "user"
               and any(c.get("type") == "tool_result" for c in item["data"]["message"]["content"]))
    del steps[last]
    log, feed, plain = _open("cutloose")
    _run_steps(log, feed, plain, steps)
    fz = feed._frozen
    assert fz is not None and any(fz.last_row < r["rowId"] < feed._hot_first for r in feed.snap["rows"]), \
        "场景成立：游离行落在冻结区末行与切点之间"
    assert fz.hot_first == feed._hot_first
    before, _ = _all_rows(feed)
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True and cold._hot_first == fz.hot_first
    after, _ = _all_rows(cold)
    assert after == before == [P._deepcopy_json(r) for r in plain.snap["rows"]]


def test_rail_ticks_follow_the_whole_session_rule_not_per_batch():
    log, feed, plain = _open("ticks")
    _run(log, feed, plain, _again_script(tail=45))
    w, pw = _wire(feed), _wire(plain)
    # 被隔开又回来的回合只一枚（第一行是它的头、提问是开口那条）；只含续接总结的回合不列
    again = [t for t in w["turns"] if t["t"] == "turn_again"]
    assert len(again) == 1 and again[0]["f"] == feed._turn_rows["turn_again"] and again[0]["u"] == again[0]["f"] + 1
    assert not any(t["t"] == "turn_summary" for t in w["turns"])
    assert w["turns"] == pw["turns"] and w["turnsTotal"] == pw["turnsTotal"]
    # 场景成立：这一回合的两截分属两次冻结（投影认得这个回合号开过，第二截不另建头；每一批各算一遍再拼的话，
    # 第二截会另起一条把第一截盖掉）
    asks = [r["rowId"] for r in plain.snap["rows"] if r["turnId"] == "turn_again" and r["kind"] == "user_input"]
    assert len(asks) == 2 and feed._frozen.last_row > asks[1] > asks[0], (asks, feed._frozen.last_row)
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess)
    assert _wire(cold)["turns"] == pw["turns"]


def test_resubscribing_with_an_earlier_first_row_gets_that_frozen_range_back():
    log, feed, plain = _build(60)
    first = feed._hot_first - 130                 # 前端手里已有的第一行在冻结区里
    w = feed.snapshot_wire(tail_turns=0, since_row=first)
    assert w["rows"][0]["rowId"] == first
    assert [r["rowId"] for r in w["rows"]] == list(range(first, len(plain.snap["rows"]) + 1))
    assert w["older"] is True
    w = feed.snapshot_wire(tail_turns=0, since_row=1)
    assert [r["rowId"] for r in w["rows"]] == list(range(1, len(plain.snap["rows"]) + 1))
    assert w["older"] is False and w["firstRowId"] == 1


# ---------------------------------------------------------------- 没到终态的行不冻

def _agent_events(i, at_turn):
    """一个后台子代理：在第一个回合起跑，很晚（第 at_turn 个回合之后）才出结果。"""
    started = {"kind": "subagent_started", "data": {"tid": "tid_bg", "task_id": "aid_bg", "desc": "后台活",
                                                      "agent_type": "tester", "bg": True}}
    result = {"kind": "subagent_result", "data": {"tid": "tid_bg", "task_id": "aid_bg", "ok": True,
                                                  "brief": "结论", "tokens": 10}}
    return started, result


def test_unsettled_rows_stay_in_memory_and_still_get_their_final_state():
    started, result = _agent_events(1, 40)
    plan = list(bs.steps_from_turns(_turns(60)))
    # 起跑事件插在第 3 个回合里
    cut = next(i for i, (turn, item, b) in enumerate(plan) if item.get("kind") == "turn_complete"
               and turn == "turn_003")
    plan.insert(cut, ("turn_003", started, None))
    log = SessionEventLog("fz-loose-%d" % os.getpid())
    feed = F.V4Feed(epoch=log.epoch, wseq_base=0)
    feed.log_store = log
    plain = F.V4Feed(epoch=log.epoch, wseq_base=0)
    for turn, item, batch in plan:
        env = log.emit(item, turn=turn)
        feed.ingest(env)
        plain.ingest(env)
    sub = [r for r in feed.snap["rows"] if r.get("kind") == "subagent"]
    assert len(sub) == 1 and sub[0]["rowId"] < feed._hot_first and sub[0]["status"] == "running"
    assert feed._unsettled(sub[0]) is True
    # 它不在冻结区里：取页时由游离行补上，位置照行号
    rows, _ = _all_rows(feed)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]
    for limit in (200, 37):                      # 整页宽与一个质数页宽：游离行都要占名额
        _pages_like_unlayered(feed, plain, limit)
    # 结果到了：游离行翻终态。它永远游离（行号比已冻的行小，收进冻结区会让块表错序），取页时照行号补上
    env = log.emit(result, turn="turn_060")
    feed.ingest(env)
    plain.ingest(env)
    sub = [r for r in feed.snap["rows"] if r.get("kind") == "subagent"]
    assert len(sub) == 1 and sub[0]["rowId"] < feed._hot_first and sub[0]["status"] == "success"
    rows, _ = _all_rows(feed)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]
    for limit in (200, 37):                      # 整页宽与一个质数页宽：游离行都要占名额
        _pages_like_unlayered(feed, plain, limit)
    # 再往后跑一批回合、又冻一轮：游离行还在内存里，不在冻结区（它的行号落在第一块中间，块表不含它）
    _run(log, feed, plain, _turns(60, 1, base=200))
    sub = [r for r in feed.snap["rows"] if r.get("kind") == "subagent"]
    assert len(sub) == 1 and sub[0]["status"] == "success"
    firsts = [b["first"] for b in feed._frozen.idx["blocks"]]
    assert firsts == sorted(firsts) and all(sub[0]["rowId"] < f for f in firsts[1:])
    assert FZ.Frozen.open(log.store.journal.path).loose_rows()[0]["status"] == "success", "游离行的终态刷进了索引"
    rows, _ = _all_rows(feed)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]
    # 续放之后：起跑事件排在冻结点之前、经过不到，游离行从索引里装回；结果事件再重放一遍也无行可翻
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True
    sub = [r for r in cold.snap["rows"] if r.get("kind") == "subagent"]
    assert len(sub) == 1 and sub[0]["status"] == "success"
    rows, _ = _all_rows(cold)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]
    for limit in (200, 37):                      # 整页宽与一个质数页宽：游离行都要占名额
        _pages_like_unlayered(cold, plain, limit)


def test_unsettled_kinds():
    u = F.V4Feed._unsettled
    assert u({"kind": "tool_call", "status": "running"}) and u({"kind": "tool_call", "status": "streaming_input"})
    assert u({"kind": "subagent"}) and u({"kind": "subagent", "status": "running"})
    assert u({"kind": "steer_input", "state": "queued"}) and u({"kind": "turn_header", "state": "running"})
    assert not u({"kind": "tool_call", "status": "success"})
    assert not u({"kind": "subagent", "status": "failed"})
    assert not u({"kind": "steer_input", "state": "drained"})
    assert not u({"kind": "turn_header", "state": "success"})
    assert not u({"kind": "user_input"}) and not u({"kind": "assistant_text"}) and not u({"kind": "marker"})


# ---------------------------------------------------------------- 冷建：从冻结点接着放

def test_cold_build_resumes_after_the_frozen_point_without_scanning_the_journal():
    log, feed, plain = _open("carry")
    # 每个回合一条带用量的 result 帧：账真结过（合成事件里没有用量的话，续放前后都是 0，比不出重复累加）
    _run_steps(log, feed, plain, _usage_steps(_turns(60)))
    assert (feed._tps["all"], feed._tps["sub"], feed._tps["hit"], feed._tps["ttft"]) == (6000, 140, 25.0, 300)
    carry0 = feed._frozen.idx["carry"]
    assert 0 < carry0["all"] < 6000 and carry0["hit"] == 25.0, "索引里的账是冻结点之前那一段"
    assert 0 < carry0["sub"] < 140, "子代理那本账也只带冻结点之前的"
    assert len(feed._usage_log) < 4000, "这一份没到上限：下面那句只能靠冻结后的折叠做到"
    assert all(seq == 0 or seq >= feed._frozen.resume["seq"] for seq, _d, _s in feed._usage_log), \
        "冻结成功之后账本里只剩冻结点之后的（之前的折成一条）"
    before, _ = _all_rows(feed)
    turns0, w0 = _wire(feed)["turns"], _wire(feed)
    cl, cold, sess = _cold(log)
    n = _count_ingest(cold)
    scan = []
    cl.journal_scan = lambda: scan.append(1) or {}
    assert RB.rebuild_main(cold, sess) is True
    assert not scan, "续放不整份扫描日志"
    assert cold._frozen is not None and cold._frozen.n == feed._frozen.n
    assert n["n"] == log.last_seq - (feed._frozen.resume["seq"] - 1)      # 只放冻结点之后的
    assert n["n"] <= log.last_seq * 2 // 3
    after, _ = _all_rows(cold)
    assert after == before
    w = _wire(cold)
    for k in ("turns", "turnsTotal", "firstAt", "older", "total", "firstRowId"):
        assert w[k] == w0[k], k
    # 会话累计账跨过冻结点接着记：冻结点之前那段从索引带来、之后的续放重放时结算，与实时路一分不差
    #（重复累加的话这里会大出冻结点到冻结那一刻之间的那一段）
    assert _book(cold) == _book(feed) and cold._tps["all"] == 6000
    # 冻结区没长（续放之后窗口里没有新掉出去的行）
    assert cold._frozen.idx["resume"] == feed._frozen.idx["resume"]
    # 续放之后再冻一块：新索引里的账仍是冻结点之前那一段，全程账与不分层的那份相等
    _run_steps(cl, cold, plain, _usage_steps(_turns(30, base=500)))
    assert cold._frozen.idx["resume"] != feed._frozen.idx["resume"]
    assert _book(cold) == _book(plain) and cold._tps["all"] == 9000
    assert 0 < cold._frozen.idx["carry"]["all"] < 9000


def test_the_usage_log_never_trims_what_a_later_freeze_still_has_to_roll_back(monkeypatch):
    """账本按条数有上限，而回退要的恰好是最近那一段（窗口那些回合的结算）：超限时只截窗口外的，冻结成功后
    之前的折成一条。按条数截最早的会把窗口内那一段的开头截掉——回退不全，续放把那些结算再来一遍。"""
    monkeypatch.setattr(F, "_USAGE_LOG_MAX", 10)      # 窗口 21 个回合里结算约 28 条，远超上限
    log, feed, plain = _open("trim")
    _run_steps(log, feed, plain, _usage_steps(_turns(60)))
    assert feed._frozen is not None
    assert len(feed._usage_log) > 10, "上限不是硬界：窗口内的结算照留"
    assert all(seq == 0 or seq >= feed._frozen.resume["seq"] for seq, _d, _s in feed._usage_log), \
        "冻结点之前的最多剩折成的那一条（序号记 0）"
    before, _ = _all_rows(feed)
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True
    assert _book(cold) == _book(feed), "窗口内那一段回退得到：冷建后的账与实时路相等"
    after, _ = _all_rows(cold)
    assert after == before


def test_frozen_ready_skips_tail_first(monkeypatch):
    log, feed, plain = _build(60)
    s = types.SimpleNamespace(log=log, session_id=None)
    assert RB.frozen_ready(s) is not None
    # 日志大到本来要走「尾部先行」（阈值压到 0，哪份日志都算大）：接得上冻结区就不走
    monkeypatch.setattr(RB, "TAIL_FIRST_BYTES", 0)
    assert RB._needs_tail_first(s) is False
    # 没有冻结区的会话照旧看日志大小
    log2 = SessionEventLog("fz-none-%d" % os.getpid())
    s2 = types.SimpleNamespace(log=log2, session_id=None)
    assert RB.frozen_ready(s2) is None
    assert RB._needs_tail_first(s2) is True
    # 有冻结区、但日志落后账本水位（写失败过，末尾几条没落盘）：尾部那几条在日志里读不到，照旧尾部先行
    monkeypatch.setattr(log, "journal_tail_seq", lambda: int(log.last_seq) - 2)
    assert RB._needs_tail_first(s) is True
    # 日志没落后：接得上冻结区就不走
    monkeypatch.setattr(log, "journal_tail_seq", lambda: int(log.last_seq))
    assert RB._needs_tail_first(s) is False
    # 豁免有量级上限：冻结点之后积了一大段（长回合收口前不冻、会话回收后切回）时同步续放要秒级——
    # 超线不豁免，照旧按大小判（后台全量仍会经续放，正确性收益不损失）
    monkeypatch.setattr(RB, "RESUME_MAX_EVENTS", 5)
    assert RB._needs_tail_first(s) is True, "冻结点之后的事件数超线：不豁免"


def test_a_missing_or_torn_journal_tail_never_short_circuits_tail_first(monkeypatch):
    """有冻结区、但日志尾读不出来（文件没了 / 空的）或落后水位（最后一条写了一半）：都照旧按大小判，不短路。
    「读不到就当没落后」会让写失败的会话同步整份走。"""
    log, feed, plain = _build(60)
    s = types.SimpleNamespace(log=log, session_id=None)
    monkeypatch.setattr(RB, "TAIL_FIRST_BYTES", 0)
    assert RB._needs_tail_first(s) is False, "日志没落后：接得上冻结区就不走"
    # 末条自己就超过尾读窗口（256KB）：按块往前读也读得到它，不当读不出
    log.emit({"kind": "note", "text": "大" * 150000, "ts": 1})
    assert log.journal_tail_seq() == log.last_seq, "末条很大也读得到它自己"
    assert RB._needs_tail_first(s) is False
    jp = log.store.journal.path
    with open(jp, "ab") as f:
        f.write(b'{"seq": %d, "kind": "turn_star' % (int(log.last_seq) + 1))
    assert log.journal_tail_seq() == log.last_seq, "残行不认：日志尾是它之前那条完整行"
    log.store.shutdown_journal()
    os.remove(jp)
    assert log.journal_tail_seq() is None
    assert RB._needs_tail_first(s) is True, "日志尾读不出来：当它落后，照旧按大小判"

    def boom():
        raise OSError("读的时候盘出错")
    monkeypatch.setattr(log, "journal_tail_seq", boom)
    assert RB._needs_tail_first(s) is True, "读的时候抛了：也当它落后，不把异常漏给冷建"


def test_the_tail_segment_itself_refuses_a_voided_journal(monkeypatch):
    """journal_plan 在它之前就拦下作废日志（scan 认标记），这一层是第二道门：单独调它也不许把作废
    日志的尾窗当可用。没有门面的账本退回只看盘上的标记。"""
    log, feed, plain = _open("voidseg")
    _run(log, feed, plain, _turns(60))
    evs = [{"seq": 1}, {"seq": 2}]
    _cl, _cold0, sess0 = _cold(log)
    assert RB._tail_segment(sess0, evs) == (True, 0), "没作废的日志：尾窗可用"

    def locked(src, dst, *a, **k):
        raise OSError("文件被占用，改名不成")
    real = FZ._st.replace_retry
    monkeypatch.setattr(FZ._st, "replace_retry", locked)
    try:
        log.bump_epoch(on_prepare=lambda: False)
    except RuntimeError:
        pass
    monkeypatch.setattr(FZ._st, "replace_retry", real)
    cl, cold, sess = _cold(log)
    assert RB._tail_segment(sess, evs) == (False, 0), "作废的日志：尾窗不可用"
    bare = types.SimpleNamespace(log=types.SimpleNamespace(store=cl.store))
    assert RB._tail_segment(bare, evs) == (False, 0), "没有门面的账本：退回看盘上的标记"


def test_more_turns_after_the_freeze_point_get_frozen_again_on_resume():
    log, feed, plain = _build(60)
    n0 = feed._frozen.n
    _run(log, feed, plain, _turns(60, 1, base=100))     # 每回合 5 行：300 行，够再冻一块
    assert feed._frozen.n > n0, "实时那份又冻了一块"
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True
    # 重放中窗口又掉出去回合：冻结区往下长，长到与实时那份一模一样（同一批事件、同一条攒块规则）
    assert cold._frozen.n > n0 and cold._frozen.n == feed._frozen.n
    rows, _ = _all_rows(cold)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]
    assert cold._frozen.idx["resume"] == feed._frozen.idx["resume"]


def test_a_new_turn_arriving_after_the_last_freeze_keeps_the_index_resume_valid():
    log, feed, plain = _build(60)
    _run(log, feed, plain, _turns(3, 1, base=100))
    # 冻结点之后又来了回合、窗口没掉出去新的：索引的冻结点不变，续放把这些回合放进来
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True
    assert len(cold.snap["rows"]) == len(feed.snap["rows"])
    assert [r["rowId"] for r in cold.snap["rows"]] == [r["rowId"] for r in feed.snap["rows"]]
    assert cold._frozen.idx["resume"] == feed._frozen.idx["resume"]


# ---------------------------------------------------------------- 接不上、坏了：回整份重放

def test_a_broken_frozen_area_falls_back_to_a_full_replay_and_is_rebuilt():
    log, feed, plain = _build(60)
    before, _ = _all_rows(feed)
    # 数据文件被截短：索引说有的块读不出来 → 续放不成立 → 整份重放、冻结区重建
    os.truncate(feed._frozen.data_path, 7)
    cl, cold, sess = _cold(log)
    n = _count_ingest(cold)
    assert RB.rebuild_main(cold, sess) is True
    assert n["n"] == log.last_seq, "接不上就整份重放"
    assert cold._frozen is not None and os.path.getsize(cold._frozen.data_path) == cold._frozen.idx["data_len"]
    after, _ = _all_rows(cold)
    assert after == before


def test_a_full_replay_drops_a_stale_frozen_area_even_when_nothing_freezes_again():
    """整份重放之前旧冻结区一并作废：接不上的那份索引留在盘上，重放全程不足一块、没再冻过的话它就一直在——
    每次冷建都白读一遍索引、再去判它接不上。"""
    log, feed, plain = _build(20)                  # 窗口外不足一块：这份会话从头到尾不冻
    assert feed._frozen is None
    fz = FZ.Frozen.create(log.store.journal.path, log.epoch)
    fz.append([{"rowId": 1, "turnId": "t1", "kind": "user_input", "text": "旧的", "at": 1}], {"seq": 3, "off": 0}, [], None)
    assert RB.frozen_ready(types.SimpleNamespace(log=log, session_id=None)) is not None, "盘上有一份自洽但接不上的"
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True and cold._frozen is None
    assert not os.path.exists(fz.idx_path) and not os.path.exists(fz.data_path)
    rows, _ = _all_rows(cold)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]


@pytest.mark.parametrize("how", ["idx", "epoch", "resume_off", "old", "gone"])
def test_index_that_does_not_line_up_is_not_trusted(how):
    log, feed, plain = _build(60)
    fz = feed._frozen
    if how == "idx":
        with open(fz.idx_path, "w", encoding="utf-8") as f:
            f.write("{ not json")
    elif how == "epoch":
        idx = dict(fz.idx, epoch="another")
        with open(fz.idx_path, "w", encoding="utf-8") as f:
            import json
            json.dump(idx, f)
    elif how == "resume_off":
        idx = dict(fz.idx, resume={"seq": fz.resume["seq"], "off": 0})   # 位置对不上：读到的不是那条事件
        with open(fz.idx_path, "w", encoding="utf-8") as f:
            import json
            json.dump(idx, f)
    elif how == "old":
        with open(fz.idx_path, "w", encoding="utf-8") as f:              # 旧版本的索引：不猜它的形状
            import json
            json.dump(dict(fz.idx, v=FZ._VERSION - 1), f)
    else:
        fz.drop()
    cl, cold, sess = _cold(log)
    n = _count_ingest(cold)
    assert RB.rebuild_main(cold, sess) is True
    assert n["n"] == log.last_seq, how
    rows, _ = _all_rows(cold)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]


def test_reading_a_broken_block_reports_it_and_marks_the_index():
    log, feed, plain = _build(60)
    fz = feed._frozen
    # 索引不动、第一块中间被改坏：读它时对不上
    with open(fz.data_path, "r+b") as f:
        f.seek(20)
        f.write(b"\x00\x00\x00")
    page = feed.older_page(100, 20)
    assert page["rows"] == [] and page["more"] is False and page["broken"] is True
    assert feed.frozen_broken is True and feed._frozen is None
    assert FZ.Frozen.open(log.store.journal.path) is None, "索引标了坏：下一次冷建不认它"
    # 出线快照遇到同一块也不再抛：统计按没有冻结区算
    assert feed.snapshot_wire()["rows"]
    # 整份重放把它重建好
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True and cold.frozen_broken is False
    rows, _ = _all_rows(cold)
    assert rows == [P._deepcopy_json(r) for r in plain.snap["rows"]]


def test_a_failed_index_replace_leaves_that_batch_in_memory(monkeypatch):
    """索引替换失败一次（Windows 上 .json 被杀毒 / 索引器短暂占用是常态）：数据文件退回这一批之前，内存里的
    索引不换——那批行还按「没冻过」留在内存里，下一次冻结再写。先换内存后落盘的话这批行既在块里、又被当成
    游离行，往上翻页在那一段看到重复。"""
    log, feed, plain = _build(60)
    fz = feed._frozen
    n0 = fz.n
    real, failed = FZ._st.replace_retry, []

    def flaky(src, dst, *a, **k):
        if str(dst).endswith(".frozen.json") and not failed:
            failed.append(dst)
            raise OSError("索引被占用")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(FZ._st, "replace_retry", flaky)
    _run(log, feed, plain, _turns(60, 1, base=100))       # 再来 60 个短回合：够再冻一块
    monkeypatch.setattr(FZ._st, "replace_retry", real)
    assert len(failed) == 1
    assert fz.n > n0, "失败的那一批下一次冻结时写进去了"
    assert os.path.getsize(fz.data_path) == fz.idx["data_len"]
    assert FZ.Frozen.open(log.store.journal.path).n == fz.n, "盘上与内存一致"
    rows, _ = _all_rows(feed)
    assert [r["rowId"] for r in rows] == [r["rowId"] for r in plain.snap["rows"]], "不重不漏"


def test_a_failed_index_replace_truncates_the_data_file_right_away(monkeypatch):
    """整批冻结尝试都失败时，数据文件立刻退回索引记的长度（不等下一次 append 开头去截）：内存索引没换、
    那批块当没写过。"""
    log, feed, plain = _open("gaptrunc")
    _run(log, feed, plain, _turns(60))
    fz = feed._frozen
    n0 = fz.n
    tries = []

    def always_fail(src, dst, *a, **k):
        tries.append(dst)
        raise OSError("索引被占用")
    monkeypatch.setattr(FZ._st, "replace_retry", always_fail)
    _run(log, feed, plain, _turns(60, 1, base=100))
    assert tries, "这一批里确实尝试过写索引"
    assert fz.n == n0, "内存索引没换"
    assert os.path.getsize(fz.data_path) == fz.idx["data_len"], "失败那批写的块当没写过"


def test_removing_rows_inside_the_frozen_area_invalidates_it():
    log, feed, plain = _build(60)
    with feed._lock:
        feed._rows_removed(5)
    assert feed.frozen_broken is True and feed._frozen is None
    log2, feed2, plain2 = _build(60)
    with feed2._lock:
        feed2._rows_removed(feed2._hot_first + 100)     # 只砍热区：冻结区不受影响
    assert feed2.frozen_broken is False and feed2._frozen is not None


def test_reading_a_block_when_the_data_file_is_gone_reports_frozen_broken():
    """数据文件读不出（会话删除连带清冻结区与翻页并发、外部删文件）：转成 FrozenBroken——
    读者们（older_page / _frozen_since / 冷建）只接 FrozenBroken，不让 OSError 漏成 500。"""
    log, feed, plain = _build(60)
    fz = feed._frozen
    os.remove(fz.data_path)
    with pytest.raises(FZ.FrozenBroken):
        fz.rows_before(fz.last_row + 1, 3)


def test_a_void_mark_that_cannot_be_removed_keeps_both_sources_void(monkeypatch):
    """孤儿标记清不掉（被占用）：本进程的登记也不摘——两个来源保持一致，这份 rewound 日志
    仍被判作废（保守：宁可继续走合成，不让半清的孤儿状态让回滚历史复活）。"""
    log, feed, plain = _open("voidbusy")
    _run(log, feed, plain, _turns(60))
    jp = log.store.journal.path
    _rewind_failed(log, monkeypatch, rename_fails=True)     # 第一次：落 .void
    _rewind_line(log)
    assert os.path.exists(jp + ".void")

    def locked(p, *a, **k):
        if str(p).endswith(".void"):
            raise OSError("标记被占用")
        return real_remove(p, *a, **k)
    real_remove = os.remove
    # 两个来源同时在（盘上的标记 + 本进程的登记）：盘上那一个清不掉时，登记这一个也不许摘——
    # 只清得掉一个就都不清；「登记被摘、标记还在」的半清形态才是这条修复真正要挡的
    J.VOID_MARK_LOST.add(jp)
    try:
        with monkeypatch.context() as mp:
            mp.setattr(os, "remove", locked)
            _rewind_failed(log, mp, rename_fails=False)     # 第二次：改名成了，标记清不掉
        _rewind_line(log)
        assert os.path.exists(jp + ".void"), "标记还在盘上"
        assert jp in J.VOID_MARK_LOST, "盘上的清不掉：登记也不摘（两源一致）"
        cl, cold, sess = _cold(log)
        assert cl.journal_is_void() is True, "两源一致：仍被判作废"
    finally:
        J.VOID_MARK_LOST.discard(jp)


def test_resume_frozen_judges_by_seq_not_by_the_write_failed_flag():
    """日志在本进程里写失败过（盘满），但失败的那条在冻结点之前、冻结点之后完好：续放照接——这一段逐条核过
    seq，比标志严。journal_plan 整份不信它（整份里可能有缺条），这里只读那一段。端到端也走得到这一层
    （rebuild_main 里 _resume_frozen 先于 journal_plan）。"""
    log, feed, plain = _build(60)
    cl = SessionEventLog(log.sid)
    cl.restore(log.epoch, log.last_seq, log.wseq_hwm)

    def fresh():
        f = F.V4Feed(epoch=cl.epoch, wseq_base=cl.wseq_hwm)
        f.log_store = cl
        return f, types.SimpleNamespace(sid=cl.sid, session_id=None, _turn_id="", _held=False, busy=False, busy_since=0,
                                        queue_list=lambda: [], log=cl)
    cl.store.journal._broken = True
    cold, sess = fresh()
    assert RB._resume_frozen(cold, sess, False), "标志本身不拦：冻结点之后完好就接得上"
    # 冻结点之后真缺了条（文件尾最后一条没写成）：逐条核 seq 才拦得住
    with open(cl.store.journal.path, "rb+") as f:
        raw = f.read()
        f.seek(raw.rstrip(b"\n").rfind(b"\n") + 1)
        f.truncate()
    cold, sess = fresh()
    assert RB._resume_frozen(cold, sess, False) is None, "落后账本水位：同步整份"
    cold, sess = fresh()
    assert RB._resume_frozen(cold, sess, True), "后台全量放行落后水位，缺的那条由调用方补投"


def test_a_voided_journal_is_never_resumed_even_when_the_rename_failed(monkeypatch):
    """/rewind 的 meta 落盘不成、旧日志改名也不成（文件被占用）：.void 标记落在旧文件旁、文件原地不动——
    文件完好、序号连续，靠连续性检查拦不住。读它的四个读者都认这个标记，续放也不例外：不认的话每次冷建都把
    回滚前的历史整份接回来。"""
    log, feed, plain = _open("void1")
    _run(log, feed, plain, _turns(60))
    real = FZ._st.replace_retry

    def locked(src, dst, *a, **k):
        raise OSError("文件被占用，改名不成")
    monkeypatch.setattr(FZ._st, "replace_retry", locked)
    try:
        log.bump_epoch(on_prepare=lambda: False)
    except RuntimeError:
        pass
    monkeypatch.setattr(FZ._st, "replace_retry", real)
    log.emit({"kind": "raw", "text": "⏪ 已回退 2 个回合", "drop_from_ms": 1}, turn=None)
    jp = log.store.journal.path
    assert os.path.exists(jp) and os.path.exists(jp + ".void"), "旧文件原地不动、旁边有作废标记"
    cl, cold, sess = _cold(log)
    assert cl.journal_is_void() is True
    assert RB._resume_frozen(cold, sess, False) is None, "作废的日志不续放"
    n = _count_ingest(cold)
    assert RB.rebuild_main(cold, sess) is False, "整份也不信：历史改走转写合成（转写已截断，合成不出什么）"
    assert n["n"] == 0 and cold._frozen is None, "作废日志一条都不重放，回滚前的冻结区不装"
    rows, _ = _all_rows(cold)
    assert not [r for r in rows if r.get("kind") == "user_input"], "回滚前的提问一条都不在"


def _rewind_failed(log, monkeypatch, rename_fails):
    """走真实的换代失败分支：meta 没落成（on_prepare 回 False）。rename_fails 为真时旧日志改名也不成。"""
    with monkeypatch.context() as mp:
        if rename_fails:

            def locked(src, dst, *a, **k):
                raise OSError("文件被占用，改名不成")
            mp.setattr(FZ._st, "replace_retry", locked)
        with pytest.raises(RuntimeError):
            log.bump_epoch(on_prepare=lambda: False)


def _rewind_line(log):
    """路由在失败分支之后照旧发的那条 ⏪ 提示行。"""
    return log.emit({"kind": "raw", "text": "⏪ 已回退 2 个回合", "drop_from_ms": 1}, turn=None)


def test_a_journal_whose_void_mark_was_never_written_is_still_void_in_this_process(monkeypatch):
    """连 .void 标记也没写成（改名、标记两次失败）：本进程里记着它作废，续放同样不认。"""
    log, feed, plain = _open("void2")
    _run(log, feed, plain, _turns(60))
    with monkeypatch.context() as mp:
        _no_void_marker(mp)
        _rewind_failed(log, mp, rename_fails=True)
    jp = log.store.journal.path
    try:
        assert jp in J.VOID_MARK_LOST and not os.path.exists(jp + ".void")
        cl, cold, sess = _cold(log)
        assert cl.journal_is_void() is True
        assert RB._resume_frozen(cold, sess, False) is None
    finally:
        J.VOID_MARK_LOST.discard(jp)


def _no_void_marker(monkeypatch):
    """让 `.void` 标记写不成（局部补丁，出了 with 自动还原）。"""
    import builtins
    real_open = builtins.open

    def no_marker(p, *a, **k):
        if isinstance(p, str) and p.endswith(".void"):
            raise OSError("标记也写不成")
        return real_open(p, *a, **k)
    monkeypatch.setattr(builtins, "open", no_marker)


def test_an_orphaned_void_mark_does_not_void_the_next_rewound_journal(monkeypatch):
    """两次回退叠出来的孤儿状态：第一次换代改名不成、标记落在旧文件旁；第二次改名成了——旧文件挪走、
    原地新开的 rewound 日志是好的，上一轮的标记却还指着这个路径。改名成功那一回要把指着的旧来源清掉，
    不然这份好日志在下一次换代成功之前每次冷建都当废的、历史只能走转写合成。"""
    log, feed, plain = _open("orph1")
    _run(log, feed, plain, _turns(60))
    jp = log.store.journal.path
    _rewind_failed(log, monkeypatch, rename_fails=True)
    _rewind_line(log)
    assert os.path.exists(jp + ".void"), "第一次：改名不成，标记落下"
    _rewind_failed(log, monkeypatch, rename_fails=False)
    _rewind_line(log)
    assert not os.path.exists(jp + ".void"), "第二次：改名成了，孤儿标记跟着清掉"
    cl, cold, sess = _cold(log)
    assert cl.journal_is_void() is False
    assert J.SessionJournal(cl.sid, cl.epoch, ES._JOURNAL_DIR).head_info().get("void") is not True
    assert cl.journal_scan().get("void") is not True
    assert RB._tail_segment(sess, [{"seq": 1}]) == (True, 0), "尾窗可用：尾部先行起得来"


def test_an_orphaned_lost_entry_does_not_void_the_next_rewound_journal(monkeypatch):
    """同上，孤儿来源是本进程的登记：第一次改名不成、标记也写不成；第二次改名成了。
    顺带钉住尾段重放这一层自己认本进程的登记（端到端被 scan 拦在前面，看不到它）。"""
    log, feed, plain = _open("orph2")
    _run(log, feed, plain, _turns(60))
    jp = log.store.journal.path
    with monkeypatch.context() as mp:
        _no_void_marker(mp)
        _rewind_failed(log, mp, rename_fails=True)
    try:
        assert jp in J.VOID_MARK_LOST and not os.path.exists(jp + ".void"), "第一次：登记记下、没有标记文件"
        _rewind_line(log)
        _cl, _cold0, sess0 = _cold(log)
        assert RB._tail_segment(sess0, [{"seq": 1}]) == (False, 0), "只凭本进程的登记就不认"
        _rewind_failed(log, monkeypatch, rename_fails=False)
        _rewind_line(log)
        assert jp not in J.VOID_MARK_LOST, "第二次改名成功：孤儿登记跟着摘掉"
        cl, cold, sess = _cold(log)
        assert cl.journal_is_void() is False
        assert RB._tail_segment(sess, [{"seq": 1}]) == (True, 0)
    finally:
        J.VOID_MARK_LOST.discard(jp)


def test_the_void_facade_of_a_store_without_a_journal_is_false():
    """日志关停（没有持久日志）时门面不抛、回没作废；绑定着日志时原样转给日志自己判。"""
    log, feed, plain = _open("voidfacade")
    _run(log, feed, plain, _turns(10))
    assert log.journal_is_void() is False
    log.store.journal = None
    assert log.store.journal_is_void() is False and log.journal_is_void() is False


def test_dropping_the_journal_forgets_the_in_process_void_register():
    """删会话连带摘掉本进程里对这条日志的作废登记：同一个路径上再建的日志不背作废。"""
    log, feed, plain = _open("voiddrop")
    _run(log, feed, plain, _turns(10))
    jp = log.store.journal.path
    J.VOID_MARK_LOST.add(jp)
    try:
        log.store.shutdown_journal()
        ES.drop_journal(log.sid)
        assert not os.path.exists(jp)
        assert jp not in J.VOID_MARK_LOST
    finally:
        J.VOID_MARK_LOST.discard(jp)


def test_a_feed_whose_frozen_area_broke_never_freezes_again_until_it_is_rebuilt():
    """读坏标坏之后、路由层请注册表重建之前，这份投影不许再冻：拿只剩热区的行新建一份自洽索引会盖掉标坏的那份，
    下次冷建就接上这份残缺的冻结区。"""
    log, feed, plain = _build(60)
    with feed._lock:
        feed._frozen_fail(Exception("读坏了"))
    assert feed.frozen_broken is True and feed._frozen is None
    _run(log, feed, plain, _turns(60, 1, base=100))       # 窗口掉出去的行够好几块
    assert feed._frozen is None and feed.frozen_broken is True, "标坏了就不再冻"
    assert RB.frozen_ready(types.SimpleNamespace(log=log, session_id=None)) is None, "盘上标坏的那份没被盖掉"


def test_a_late_row_inside_the_window_stops_the_freeze():
    log, feed, plain = _build(60)
    with feed._lock:
        n0 = feed._frozen.n
        start = P.wire_first(feed.snap["rows"], F._TURN_WINDOW, feed._ix)
        cut = feed._cut_row(start)
        assert feed._resume_after(cut) is not None
        # 窗口里塞一行「事件号比冻结点还小」的（迟到事件建的行）
        i = P.row_at(feed.snap, cut, feed._ix)
        late = dict(feed.snap["rows"][i], rowId=feed.snap["rows"][-1]["rowId"] + 1, atSeq=1)
        feed.snap["rows"].append(late)
        P._resync(feed._ix, feed.snap["rows"])
        assert feed._resume_after(cut) is None
        feed.snap["rows"].pop()
        P._resync(feed._ix, feed.snap["rows"])
        assert feed._frozen.n == n0


def test_a_turn_start_that_arrives_late_at_the_cut_stops_that_freeze():
    """切点那一行自己迟到（同回合里一个不建头的建行事件先到了）：那个事件的行排在切点之前、事件号却比切点行
    的大——冻进去的话续放从切点行的事件起会把它再建一遍。这一轮不冻；窗口往前走、切点换到后面的回合之后
    它的事件号就比冻结点小了，照常冻。"""
    log, feed, plain = _open("latecut")
    steps = bs.steps_from_turns(_turns(60))
    i0 = next(i for i, (turn, item, b) in enumerate(steps) if turn == "turn_025" and item["kind"] == "turn_started")
    _run_steps(log, feed, plain, steps[:i0])
    # 账本顺序：turn_started 在前、renew 在后；到达顺序反过来
    env_ts = log.emit(steps[i0][1], turn=steps[i0][0])
    env_rn = log.emit({"kind": "renew", "data": {"text": "上下文压缩"}, "ts": T0 + 25 * 10_000 - 1}, turn=None)
    assert env_rn["seq"] == env_ts["seq"] + 1
    for env in (env_rn, env_ts):
        feed.ingest(env)
        plain.ingest(env)
    _run_steps(log, feed, plain, steps[i0 + 1:])
    fz = feed._frozen
    assert fz is not None, "窗口往前走之后照常冻"
    frozen = fz.rows_before(BIG, 0)
    assert frozen and not [r for r in frozen if int(r.get("atSeq") or 0) >= fz.resume["seq"]], \
        "冻结区里没有事件号不比冻结点小的行"
    before, _ = _all_rows(feed)
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True
    after, _ = _all_rows(cold)
    assert after == before == [P._deepcopy_json(r) for r in plain.snap["rows"]]


# ---------------------------------------------------------------- 读坏之后谁去请重建

def _routes(monkeypatch, feed, sid, main=None):
    """路由层打到 feed 这一份上：会话表与订阅意向都不碰，注册表的重建只记账。main 是注册表给投影的方式
    （不给就是恒给 feed 这一份）。"""
    from flask import Flask
    from src.harness import routes as R
    from src.harness import v4hub as H
    asked = []
    monkeypatch.setattr(R, "_get_or_create", lambda s: types.SimpleNamespace(sid=sid))
    monkeypatch.setattr(R, "_warm_old_session", lambda s: None)
    monkeypatch.setattr(H, "v4_main_feed", main or (lambda s, acquire=False: feed))
    monkeypatch.setattr(H, "v4_invalidate_main", lambda s: asked.append(s))
    return R, Flask("t_v4freeze"), asked


def _break_first_block(feed):
    with open(feed._frozen.data_path, "r+b") as f:
        f.seek(20)
        f.write(b"\x00\x00\x00")


def test_older_route_asks_the_registry_to_rebuild_a_broken_page(monkeypatch):
    """读坏那一刻投影只标坏、不碰注册表（锁序）；请注册表重建的是 /v4/older 这一层。页是好的不惊动它。"""
    log, feed, plain = _build(60)
    R, app, asked = _routes(monkeypatch, feed, log.sid)
    url = "/v4/older?sid=%s&before=100&limit=20" % log.sid
    with app.test_request_context(url):
        good = R.harness_v4_older().get_json()
    assert good["ok"] and len(good["rows"]) == 20 and not good.get("broken") and asked == [], good
    _break_first_block(feed)
    with app.test_request_context(url):
        bad = R.harness_v4_older().get_json()
    assert bad["ok"] and bad["broken"] is True and bad["rows"] == [], bad
    assert asked == [log.sid], "页带 broken 回来：这份投影已从注册表摘掉，下一次冷建整份重放重建"


def test_the_recheck_tick_retires_a_feed_whose_frozen_area_broke(monkeypatch):
    """对账那一拍见到 frozen_broken：先把这份缺前半截的投影从注册表摘掉、这一拍立刻按换代处理——
    返回给循环的是新那份的快照（回调拿到的是注册表给的新实例）与它的已发游标。没坏的投影不惊动注册表；
    间隔没到也不对账。"""
    from src.harness import routes as R
    log, feed, plain = _build(60)
    fresh = F.V4Feed(epoch=log.epoch, wseq_base=0)
    cur, snapped = {"f": feed}, []

    def snap(f):
        snapped.append(f)
        return "A", "F", 42
    cell = {"feed": feed, "recheck": 0.0}
    s = types.SimpleNamespace(sid=log.sid)
    R, app, asked = _routes(monkeypatch, feed, log.sid, main=lambda sid, acquire=True: cur["f"])
    assert R._v4_main_recheck(cell, feed, s, snap) == (None, 0) and asked == [] and snapped == []
    _break_first_block(feed)
    assert feed.older_page(100, 20)["broken"] is True
    cell["recheck"] = time.time()                      # 刚对账过：间隔没到，本该什么都不做
    cur["f"] = fresh
    assert R._v4_main_recheck(cell, feed, s, snap) == ("AF", 42)
    assert asked == [log.sid] and snapped == [fresh] and cell["feed"] is fresh
    assert cell["recheck"] < time.time(), "这一拍就按换代处理了（对账时刻记在这一拍）"


# ---------------------------------------------------------------- 冻结点与日志位置

def test_journal_remembers_where_each_turn_starts():
    log, feed, plain = _build(60)
    j = log.store.journal
    marks = j.marks()
    starts = [e["seq"] for e in log.journal_events(0) if e.get("type") in ("turn_started", "user_echo")]
    assert [s for s, _ in marks] == starts
    for seq, off in marks:
        envs = j.read_from(off)
        assert envs and envs[0]["seq"] == seq
        assert j.offset_of(seq) == off
    # 整份扫描之后位置表还是同一份
    evs = log.journal_scan()["events"]
    assert [s for s, _ in j.marks()] == starts and len(evs) == log.last_seq
    # 重启之后内存里那份位置表没了：按索引恢复、续读再把路上的补齐
    j.set_marks([])
    assert j.marks() == []
    j.set_marks(feed._frozen.marks)
    assert [list(m) for m in j.marks()] == feed._frozen.marks
    cl, cold, sess = _cold(log)
    assert RB.rebuild_main(cold, sess) is True
    got = {s for s, _ in cl.store.journal.marks()}
    assert {s for s in starts if s > feed._frozen.resume["seq"]} <= got, "冻结点之后各回合起点的位置都在"


def test_resume_point_is_the_first_event_of_the_window_turn():
    log, feed, plain = _build(60)
    fz = feed._frozen
    rows = feed.snap["rows"]
    assert fz.resume["seq"] == rows[0]["atSeq"]
    env = log.store.journal.read_from(fz.resume["off"])[0]
    assert env["seq"] == fz.resume["seq"] and env["type"] == "turn_started"
    assert env["turn"] == rows[0]["turnId"]


# ---------------------------------------------------------------- 冻结区存储模块本身

def _rows(a, b):
    return [{"rowId": i, "turnId": "t%d" % (i // 10), "kind": "assistant_text", "text": "x" * 30, "at": i}
            for i in range(a, b)]


def test_frozen_store_appends_reads_and_validates(tmp_path):
    jp = os.path.join(str(tmp_path), "s1.e1.jsonl")
    fz = FZ.Frozen.create(jp, "e1")
    assert fz.append(_rows(1, 301), {"seq": 9, "off": 40}, [[10, 50]], {"all": 5}) == 300
    assert fz.n == 300 and fz.first_row == 1 and fz.last_row == 300 and fz.resume == {"seq": 9, "off": 40}
    assert [b["n"] for b in fz.idx["blocks"]] == [256, 44] and fz.idx["carry"] == {"all": 5}
    assert fz.append(_rows(301, 401), None, [], None) == 100
    assert [b["n"] for b in fz.idx["blocks"]] == [256, 44, 100] and fz.n == 400
    assert [r["rowId"] for r in fz.rows_before(300, 5)] == [295, 296, 297, 298, 299]
    assert [r["rowId"] for r in fz.rows_before(300, 0)] == list(range(1, 300))
    assert [r["rowId"] for r in fz.rows_before(257, 3)] == [254, 255, 256]       # 跨块
    assert [r["rowId"] for r in fz.rows_between(250, 260)] == list(range(250, 260))
    assert fz.rows_between(395, 500) and not fz.rows_between(500, 600)
    again = FZ.Frozen.open(jp)
    assert again is not None and again.n == 400 and again.marks == [] and again.resume is None
    # 重新打开：读出来的一样
    assert [r["rowId"] for r in again.rows_before(301, 2)] == [299, 300]
    # 上次崩在索引替换之前留下的孤儿块（比接下来这一批还长）：下一次追加先把它截掉，新块接着有效长度写
    with open(again.data_path, "ab") as f:
        f.write(b"\x00" * 3700)
    assert again.append(_rows(401, 411), None, [], None) == 10
    assert os.path.getsize(again.data_path) == again.idx["data_len"]
    assert [r["rowId"] for r in again.rows_before(411, 3)] == [408, 409, 410]
    assert FZ.Frozen.open(jp).n == 410


def test_frozen_store_rejects_what_does_not_line_up(tmp_path):
    jp = os.path.join(str(tmp_path), "s1.e1.jsonl")
    fz = FZ.Frozen.create(jp, "e1")
    assert FZ.Frozen.open(jp) is not None                 # 空的也是一份
    fz.append(_rows(1, 11), {"seq": 1, "off": 2}, [], None)
    fz.drop()
    assert FZ.Frozen.open(jp) is None                     # 没有就是没有
    fz = FZ.Frozen.create(jp, "e1")
    fz.append(_rows(1, 11), {"seq": 1, "off": 2}, [], None)
    os.truncate(fz.data_path, 3)
    assert FZ.Frozen.open(jp) is None                     # 数据文件比索引记的短
    fz = FZ.Frozen.create(jp, "e1")
    fz.append(_rows(1, 11), {"seq": 1, "off": 2}, [], None)
    fz.mark_broken("坏了")
    assert FZ.Frozen.open(jp) is None                     # 标了坏
    fz = FZ.Frozen.create(jp, "e1")
    fz.append(_rows(1, 11), {"seq": 1, "off": 2}, [], None)
    with open(fz.data_path, "r+b") as f:
        f.seek(20)
        f.write(b"\x00\x00\x00")
    with pytest.raises(FZ.FrozenBroken):
        fz.rows_before(9, 3)
    import json
    with open(fz.idx_path, "w", encoding="utf-8") as f:
        json.dump(dict(fz.idx, blocks=[{"off": 5, "len": 1, "first": 1, "last": 1, "n": 1}]), f)
    assert FZ.Frozen.open(jp) is None                     # 块表不自洽
    # 账与表不是字典、游离行 / 位置表不是列表、热区起点不是整数（能转成整数的字符串也不认：那不是本模块写的）或不在
    # 已冻行之后、旧版本的索引：不猜它的形状（切点不在已冻行之后的索引只会在外部改坏时出现，装回去会吞掉窗口第一个回合的头）
    for bad in ({"ledger": []}, {"heads": "x"}, {"carry": []}, {"loose": {}}, {"marks": "x"},
                {"hot_first": "99"}, {"hot_first": -1}, {"hot_first": 0}, {"hot_first": 10}, {"v": FZ._VERSION - 1}):
        with open(fz.idx_path, "w", encoding="utf-8") as f:
            json.dump(dict(fz.idx, **bad), f)
        assert FZ.Frozen.open(jp) is None, bad
    # 两块的干净索引：块首行号不比上一块靠后（读页时二分找块靠它单调）、行数不等于各块之和
    fz = FZ.Frozen.create(jp, "e1")
    fz.append(_rows(1, 11), {"seq": 1, "off": 2}, [], None)
    fz.append(_rows(11, 21), {"seq": 11, "off": 12}, [], None)
    good = [dict(b) for b in fz.idx["blocks"]]

    def put(**bad):
        with open(fz.idx_path, "w", encoding="utf-8") as f:
            json.dump(dict(fz.idx, **bad), f)
    put(blocks=[good[0], dict(good[1], first=5, last=6)])
    assert FZ.Frozen.open(jp) is None, "第二块的首行号比第一块的末行还小"
    put(blocks=good, n=fz.idx["n"] + 1)
    assert FZ.Frozen.open(jp) is None, "行数与块表对不上"
    put(blocks=good, n=fz.idx["n"])
    assert FZ.Frozen.open(jp) is not None, "改回来就认"


def _turn_rows(a, b):
    """带回合头与提问的行：每 4 行一个回合（头、提问、正文、正文）。"""
    out = []
    for i in range(a, b):
        tid = "t%d" % (i // 4)
        kind = ("turn_header", "user_input", "assistant_text", "assistant_text")[i % 4]
        out.append({"rowId": i, "turnId": tid, "kind": kind, "text": "问" if kind == "user_input" else "", "at": i})
    return out


def test_turn_ledger_fed_in_batches_is_the_same_as_fed_once():
    rows = _turn_rows(4, 40)                                  # 9 个回合
    # 被隔开又回来的回合：t1 的后半截排在 t5 之后，还带着第二条提问
    back = [dict(r, rowId=100 + k) for k, r in enumerate(_turn_rows(5, 8))]
    back[1] = dict(back[1], kind="user_input", text="第二条提问")
    rows = rows + back
    # 只含续接总结的回合：头 + 那一条
    rows += [{"rowId": 200, "turnId": "tsum", "kind": "turn_header"},
             {"rowId": 201, "turnId": "tsum", "kind": "user_input",
              "text": "This session is being continued from a previous conversation"}]
    once = P.turn_index(rows)
    ledger = P.TurnLedger()
    ledger.feed(rows[:17]).feed(rows[17:30]).feed(rows[30:])  # 任意切三批，切点落在回合中间
    assert ledger.dump() == P.TurnLedger(ledger.dump()).dump()   # 存下来再装回一样
    assert P.TurnLedger(ledger.dump()).items() == ledger.items() == once
    ticks = [(t["t"], t["f"], t["u"]) for t in once]
    assert ticks[0] == ("t1", 4, 5) and len([x for x in ticks if x[0] == "t1"]) == 1
    assert not any(x[0] == "tsum" for x in ticks)
    # 对照：按批各算一遍再拼，回来的那一截会多出一枚
    pieced = P.turn_index(rows[:17]) + P.turn_index(rows[17:30]) + P.turn_index(rows[30:])
    assert len(pieced) == len(once) + 1


def test_turn_ledger_lists_turns_by_first_row_even_when_a_header_is_fed_late():
    """游离的回合头行号靠前、入账却靠后（冻结区的账先入、游离行最后并入）：刻度按第一行的行号排，不按喂的先后。"""
    late = [{"rowId": 2, "turnId": "t0", "kind": "turn_header", "text": "", "at": 2},
            {"rowId": 3, "turnId": "t0", "kind": "user_input", "text": "游离的那一问", "at": 3}]
    led = P.TurnLedger().feed(_turn_rows(10, 30)).feed(late)
    assert [t["t"] for t in led.items()] == ["t0", "t3", "t4", "t5", "t6", "t7"]
    assert P.TurnLedger(led.dump()).items() == led.items(), "存进索引再读回来顺序不变"


def test_frozen_index_keeps_turn_headers_and_the_tick_ledger(tmp_path):
    jp = os.path.join(str(tmp_path), "s1.e1.jsonl")
    fz = FZ.Frozen.create(jp, "e1")
    rows = _turn_rows(4, 36)
    fz.append(rows[:20], {"seq": 9, "off": 40}, [], {"all": 5})
    fz.append(rows[20:], None, [], None)
    assert fz.heads() == {"t1": 4, "t2": 8, "t3": 12, "t4": 16, "t5": 20, "t6": 24, "t7": 28, "t8": 32}
    assert [(t["t"], t["f"], t["u"]) for t in fz.ledger().items()] == [(t["t"], t["f"], t["u"]) for t in P.turn_index(rows)]
    again = FZ.Frozen.open(jp)
    assert again.heads() == fz.heads() and again.ledger().items() == fz.ledger().items()
    # 同一个回合号的第二个头不覆盖第一个（与投影记回合头的写法一样）
    fz.append([{"rowId": 99, "turnId": "t8", "kind": "turn_header"}, {"rowId": 100, "turnId": "t8", "kind": "assistant_text"}],
              None, [], None)
    assert fz.heads()["t8"] == 32
    # 旧版本号的索引、少了账或表的索引都当没有
    for bad in (dict(fz.idx, v=1), dict(fz.idx, ledger=None), {k: v for k, v in fz.idx.items() if k != "heads"}):
        with open(fz.idx_path, "w", encoding="utf-8") as f:
            import json
            json.dump(bad, f)
        assert FZ.Frozen.open(jp) is None


def test_dropping_the_session_journal_drops_the_frozen_area_too():
    import src.eventlog.store as ES
    log, feed, plain = _build(60)
    jp = log.store.journal.path
    stem = jp[:-len(".jsonl")]
    assert os.path.exists(stem + ".frozen.bin") and os.path.exists(stem + ".frozen.json")
    log.store.shutdown_journal()                   # Windows：文件还开着删不掉
    # 上次崩在索引替换之前留下的那个 .tmp 也一并清
    tmp = stem + ".frozen.json.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("{}")
    ES.drop_journal(log.sid)
    assert not os.path.exists(jp) and not os.path.exists(stem + ".frozen.bin")
    assert not os.path.exists(stem + ".frozen.json") and not os.path.exists(tmp)


# ---------------------------------------------------------------- 保留窗的字节硬上限

def test_retention_window_has_a_byte_ceiling_and_keeps_the_running_turn():
    from src.eventlog import store as ES
    st = ES.SessionEventStore("fz-bytes-%d" % os.getpid(), retention=2000)
    # 折叠只管旧回合的超大 cli_stream：这里用 raw 事件，折不动，只剩硬上限兜底
    big = "x" * (600 * 1024)
    for turn in ("t1", "t2", "t3", "t4"):
        st.append({"kind": "turn_started", "data": {"origin": "userInput"}}, turn=turn)
        for i in range(5):
            st.append({"kind": "raw", "data": {"text": big}}, turn=turn)
    # 第 4 回合开始时（9.2MB）超了线：从最老的整条丢到线内——丢了 t1 的头和两条就回到 8MB 以内；
    # 本回合内又涨回去的（t4 自己的 5 条）到下一回合开始才判
    assert st.byte_dropped == 3 and st.compacted_events == 0
    assert st._bytes > ES.WINDOW_BYTES_MAX
    st.append({"kind": "turn_started", "data": {"origin": "userInput"}}, turn="t5")
    assert st._bytes <= ES.WINDOW_BYTES_MAX and st.byte_dropped == 9
    turns = [e["turn"] for e in st.events_after(0)]
    assert "t1" not in turns and turns[-1] == "t5", "最老的丢光、当前回合的在"
    assert st.floor_seq == st.events_after(0)[0]["seq"] - 1
    # 字节账与窗里的事件对得上；小窗口不动
    st2 = ES.SessionEventStore("fz-small-%d" % os.getpid(), retention=2000)
    for i in range(50):
        st2.append({"kind": "cli_stream", "data": {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "小"}]}}}, turn="t%d" % (i // 10))
    assert len(st2.events_after(0)) == 50 and st2.byte_dropped == 0
    assert st2._bytes == sum(st2._wlen) and len(st2._wlen) == 50
    # 信封上不带账本私有字段：落盘的、发出去的就是同一个信封
    assert all(not k.startswith("_") for e in st2.events_after(0) for k in e)


def test_byte_account_drops_what_the_full_window_evicts():
    from src.eventlog import store as ES
    st = ES.SessionEventStore("fz-evict-%d" % os.getpid(), retention=5)
    for i in range(9):
        st.append({"kind": "cli_stream", "data": {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "第 %d 条" % i}]}}}, turn="t1")
    live = st.events_after(0)
    assert len(live) == 5 and live[0]["seq"] == 5
    # 账上只剩窗里那 5 条的：被挤出去的 4 条摘掉了
    assert st._bytes == sum(st._wlen) and len(st._wlen) == 5


def test_a_folded_event_is_debited_by_its_folded_size_when_it_leaves():
    """折叠过的旧事件被逐出时按折完之后的大小从账上摘：账与窗里的实际大小始终平行——硬上限要在折叠发生过
    的会话里（重度会话都会折）才管用。"""
    import json
    from src.eventlog import store as ES
    st = ES.SessionEventStore("fz-fold-%d" % os.getpid(), retention=25)
    big = "很长的中文输出" * 6000                  # 每条约 126KB，一个回合就过了折叠线
    for turn, n in (("t1", 20), ("t2", 5)):
        st.append({"kind": "turn_started", "data": {"origin": "userInput"}}, turn=turn)
        for i in range(n):
            st.append({"kind": "cli_stream", "data": {"type": "assistant", "message": {
                "content": [{"type": "text", "text": big}]}}}, turn=turn)
    live = st.events_after(0)
    assert st.compacted_events == 20 and len(live) == 25 and live[0]["turn"] == "t1", \
        "第 2 回合开始时折了上一回合的 20 条；窗满逐出了最老的两条（折过的）"

    def size(e):
        return len(json.dumps(e, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
    assert st._bytes == sum(st._wlen), "账与每条的落盘字节数对得上"
    assert all(abs(a - size(e)) <= 16 for e, a in zip(live, st._wlen)), "每条记的是折完之后的实际大小"
    assert st._bytes < ES.COMPACT_BYTES


def test_the_byte_account_counts_utf8_bytes_when_the_journal_is_down():
    """日志关停（盘满、写不了）之后来的事件按它本来会落盘的字节数记账：按字符数的话中文只记真实字节的三分之一，
    字节硬上限在这类会话里失效。"""
    st = ES.SessionEventStore("fz-down-%d" % os.getpid(), retention=2000)
    st.shutdown_journal()
    text = "中" * 100000
    for _ in range(10):
        st.append({"kind": "raw", "data": {"text": text}}, turn="t1")
    live = list(st._events)
    true = sum(len(json.dumps(e, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1 for e in live)
    assert st._bytes == true == sum(st._wlen), "账 == 每条的字节数 == 真实 UTF-8 字节"
