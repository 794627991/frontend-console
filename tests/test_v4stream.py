# -*- coding: utf-8 -*-
"""逐字流式（思考 / 正文打字机）的后端。

被测三块：
  1. V4Feed.stream：CLI 的逐字流式帧归到思考 / 正文行上（row.delta），按批提交、不占
     真实序号；定稿帧到了把这一行换成全文——实时逐字流出时占的行不另起一行。
  2. HarnessSession 读线程：流式帧攒时间窗、不进事件日志；别的帧处理前先冲；定稿的
     助手消息带着各个块流出过的起止毫秒落日志（timing），重放时思考时长不丢。
  3. v4hub.v4_stream_main：没人订阅不归约；冷建进行中丢弃。

核心判据是「实时 = 重建」：同一段会话，实时逐字看完的投影与重启后从日志重放出来的投影
逐字段相等。

写盘：只在本文件的沙箱（tmp_path，测试身份下钉在工程内的 .temp）里建持久日志与投递
序号文件，落盘位置由被测模块自己报出来核对。不起 CLI、不起外部命令、不联网。
"""
import inspect
import io
import json
import os
import sys
import textwrap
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
import src.eventlog.store as ES  # noqa: E402
from src.eventlog.log import SessionEventLog  # noqa: E402
import src.harness.session as hs  # noqa: E402
from src.harness import v4feed as F  # noqa: E402
from src.harness import v4hub as H  # noqa: E402
from src.harness import v4rebuild as RB  # noqa: E402
from src.harness.session import HarnessSession  # noqa: E402

TICK = 0.05          # 读线程的时间窗（秒），与 HarnessSession.STREAM_TICK 同值


# ---------------------------------------------------------------- 夹具

@pytest.fixture
def box(tmp_path, monkeypatch):
    """持久日志与投递序号文件的落盘位置全钉进本用例的沙箱。被测代码从哪写盘由它自己
    报出来核对，不看这里设过的变量。"""
    root = os.path.realpath(str(tmp_path))
    assert not root.lower().startswith("c:"), root       # 测试的任何产物都不落 C 盘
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

    def want(sid):
        """登记订阅意向；用例结束把这个会话在枢纽里的东西全部摘掉。"""
        H.v4_main_want(sid)
        used.append(sid)
        return sid

    yield types.SimpleNamespace(root=root, want=want)
    for sid in used:
        H.v4_drop_session(sid)
    for table in (H._main_feeds, H._main_wanted, H._building, H._building_pending,
                  H._empty_feeds):
        table.clear()
    with F.V4Feed._hwm_lock:
        F.V4Feed._hwm.clear()


def _assert_writes_stay_in(box):
    """落盘位置自报：被测模块此刻认的两个目录都在沙箱内、都不在 C 盘。"""
    for p in (os.path.realpath(ES._WSEQ_DIR), os.path.realpath(ES._JOURNAL_DIR)):
        assert p.startswith(box.root) and not p.lower().startswith("c:"), p


def _differ(a, b):
    """两份投影逐字段比。"""
    return json.dumps(a, sort_keys=True, ensure_ascii=False) != \
        json.dumps(b, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------- 帧的形态
# 与 CLI 本体里的构造逐字对得上：content_block_start 的思考块 / 正文块初始都是空串，
# delta 的键是 thinking / text / partial_json。

THINK0 = {"type": "thinking", "thinking": "", "signature": ""}
TEXT0 = {"type": "text", "text": "", "citations": None}


def _start(i, cb):
    return {"type": "content_block_start", "index": i, "content_block": cb}


def _think(i, text):
    return {"type": "content_block_delta", "index": i,
            "delta": {"type": "thinking_delta", "thinking": text,
                      "estimated_tokens": None}}


def _text(i, text):
    return {"type": "content_block_delta", "index": i,
            "delta": {"type": "text_delta", "text": text}}


def _json(i, piece):
    return {"type": "content_block_delta", "index": i,
            "delta": {"type": "input_json_delta", "partial_json": piece}}


def _stop(i):
    return {"type": "content_block_stop", "index": i}


MSG_START = {"type": "message_start",
             "message": {"id": "msg_1", "type": "message", "role": "assistant",
                         "model": "m", "content": [], "stop_reason": None}}
MSG_STOP = {"type": "message_stop"}
PING = {"type": "ping"}


def _think_run(pieces, t0=1000, step=10):
    """一个思考块逐字流出的全部帧 [(事件, 毫秒), …]，与它流出过的起止毫秒。"""
    frames = [(MSG_START, t0), (_start(0, THINK0), t0 + 1)]
    first = t0 + 2
    for k, p in enumerate(pieces):
        frames.append((_think(0, p), first + step * k))
    end = first + step * (len(pieces) - 1) + 50
    frames += [(_stop(0), end), (MSG_STOP, end + 1)]
    return frames, [first, end]


def _final(*blocks, model="m"):
    return {"type": "assistant", "message": {"model": model, "content": list(blocks)}}


def _env(seq, typ, turn="t1", data=None, ts=1000, **top):
    env = {"seq": seq, "ts": ts, "epoch": "e1", "sid": "s1", "turn": turn,
           "kind": "event" if typ == "cli_stream" else typ, "type": typ}
    if data is not None:
        env["data"] = data
    env.update(top)
    return env


def _reasoning(feed):
    return [r for r in feed.snap["rows"] if r["kind"] == "reasoning"]


def _texts(feed):
    return [r for r in feed.snap["rows"] if r["kind"] == "assistant_text"]


def _se(*frames):
    """流式帧配毫秒：喂 feed.stream 的 [(事件, 毫秒), …]。"""
    return [(f, 1000 + i * 10) for i, f in enumerate(frames)]


# ---------------------------------------------------------------- 归约器

def test_streaming_text_takes_one_row_and_appends_to_it(box):
    feed = F.V4Feed(epoch="e1")
    frames, span = _think_run(["先看", "一下"])
    feed.stream(frames, turn="t1")
    assert [r["kind"] for r in feed.snap["rows"]] == ["turn_header", "reasoning"]   # 头在行前
    row, = _reasoning(feed)
    assert (row["kind"], row["turnId"], row["text"], row["streaming"]) == \
        ("reasoning", "t1", "先看一下", True)
    assert (row["at"], row["atSeq"]) == (span[0], 0)     # 时刻 = 第一个字；流式帧不占真实序号
    assert not feed._seq_set
    before = feed.snap["seq"]
    feed.stream([(_think(0, "。"), span[1] + 5)], turn="t1")
    row, = _reasoning(feed)                             # 还是那一行，没有另起一行
    assert row["text"] == "先看一下。"
    assert feed.snap["seq"] == before + 1               # 每一批占一条投递序号
    assert not feed._seq_set                            # 真实序号的判重集始终没被碰
    # 对照：真实事件照旧登记判重——上面那句「判重集是空的」不是恒真
    feed.ingest(_env(7, "turn_complete"))
    assert feed._seen_seq(7)


def test_final_frame_replaces_the_streamed_row_and_keeps_how_long_it_streamed(box):
    feed = F.V4Feed(epoch="e1")
    feed.ingest(_env(1, "turn_started", data={"origin": "userInput"}))
    frames, span = _think_run(["想"] * 5)
    feed.stream(frames, turn="t1")
    final = _final({"type": "thinking", "thinking": "想想想想想", "signature": "sig"})
    feed.ingest(_env(2, "cli_stream", data=final, ts=span[1] + 100, timing={"0": span}))
    assert [r["kind"] for r in feed.snap["rows"]] == ["turn_header", "reasoning"]   # 没再添一行
    row = feed.snap["rows"][1]
    assert (row["text"], row["streaming"]) == ("想想想想想", False)
    assert (row["at"], row["atSeq"], row["durMs"]) == (span[0], 0, span[1] - span[0])
    assert feed._stream == {}                           # 这一条消息的块表清掉了
    # 订阅帧里这一行是「整行替换」：迟到的客户端从起点拉，拉到的也是定稿后的样子
    deltas, _to = feed.frames_after(feed._wseq_base)
    assert deltas[-1]["op"] == "row.upserted" and deltas[-1]["row"]["text"] == "想想想想想"


def test_final_frame_without_timing_looks_like_it_always_did(box):
    """日志开始记之前的历史、合成出来的事件没有 timing：行的时刻与序号是定稿帧的，
    时长不知道。"""
    feed = F.V4Feed(epoch="e1")
    feed.ingest(_env(1, "cli_stream", ts=5000,
                     data=_final({"type": "thinking", "thinking": "旧会话的思考"})))
    row, = _reasoning(feed)
    assert (row["text"], row["streaming"], row["durMs"]) == ("旧会话的思考", False, 0)
    assert (row["at"], row["atSeq"]) == (5000, 1)
    # 对照：带 timing 的同一帧，时刻与时长取自它——上一条断言不是「恒等于定稿帧」
    feed2 = F.V4Feed(epoch="e2")
    feed2.ingest(_env(1, "cli_stream", ts=5000,
                      data=_final({"type": "thinking", "thinking": "旧会话的思考"}),
                      timing={"0": [4000, 4900]}))
    row2, = _reasoning(feed2)
    assert (row2["at"], row2["atSeq"], row2["durMs"]) == (4000, 0, 900)


def test_whitespace_only_block_never_takes_a_row(box):
    """整块都是空白的不占行——定稿时这样的块也不落行，两条路径才对得上。"""
    feed = F.V4Feed(epoch="e1")
    feed.stream([(MSG_START, 1), (_start(0, THINK0), 2), (_think(0, "  \n"), 3),
                 (_think(0, " "), 4), (_stop(0), 5)], turn="t1")
    assert feed.snap["rows"] == []                     # 一个字都没有：不建行，也不建回合头
    feed.ingest(_env(1, "cli_stream", data=_final({"type": "thinking", "thinking": "  \n "})))
    assert _reasoning(feed) == []
    # 对照：中间出现一个字就建行，空白前缀跟着落进去
    feed.stream([(MSG_START, 10), (_start(0, THINK0), 11), (_think(0, "\n"), 12)], turn="t1")
    assert _reasoning(feed) == []
    feed.stream([(_think(0, "字"), 13)], turn="t1")
    assert [r["text"] for r in _reasoning(feed)] == ["\n字"]


def test_tool_input_is_not_streamed(box):
    """工具块不逐字：它的行等定稿帧再建。"""
    feed = F.V4Feed(epoch="e1")
    tool0 = {"type": "tool_use", "id": "call_1", "name": "Bash", "input": {}}
    feed.stream([(MSG_START, 1), (_start(0, THINK0), 2), (_think(0, "查"), 3), (_stop(0), 4),
                 (_start(1, tool0), 5), (_json(1, '{"command": "ls"}'), 6), (_stop(1), 7)],
                turn="t1")
    assert [r["text"] for r in _reasoning(feed)] == ["查"]
    feed.ingest(_env(1, "cli_stream", data=_final(
        {"type": "thinking", "thinking": "查"},
        {"type": "tool_use", "id": "call_1", "name": "Bash", "input": {"command": "ls"}}),
        timing={"0": [3, 4]}))
    think, = _reasoning(feed)
    tool, = [r for r in feed.snap["rows"] if r["kind"] == "tool_call"]
    assert (think["text"], think["streaming"]) == ("查", False)
    assert (tool["kind"], tool["tool"], tool["status"], tool["input"]) == \
        ("tool_call", "Bash", "running", {"command": "ls"})
    assert feed._pending_tools.get("call_1") == tool["rowId"]     # 终态配对照旧登记上了


def test_interrupt_seals_a_row_that_is_still_streaming(box):
    feed = F.V4Feed(epoch="e1")
    frames, _span = _think_run(["想到", "一半"])
    feed.stream(frames[:4], turn="t1")                # 没等到块结束就被打断
    assert _reasoning(feed)[0]["streaming"] is True   # 对照：没被打断时它一直是流出中
    feed.ingest(_env(1, "interrupted", data={"text": ""}))
    row, = _reasoning(feed)
    assert (row["streaming"], row["text"]) == (False, "想到一半")     # 半截留着，不再显示成流出中


def test_turn_end_seals_streaming_rows_too(box):
    """没等到定稿帧的行，回合一收口就不再显示成流出中（结果帧、报错收口各一条路）。"""
    for closer in (_env(9, "cli_stream", data={"type": "result", "subtype": "success"}),
                   _env(9, "turn_error", data={"brief": "x"})):
        feed = F.V4Feed(epoch="e1")
        feed.ingest(_env(1, "turn_started", data={"origin": "userInput"}))
        frames, _span = _think_run(["半", "截"])
        feed.stream(frames[:4], turn="t1")
        assert _reasoning(feed)[0]["streaming"] is True
        feed.ingest(closer)
        assert _reasoning(feed)[0]["streaming"] is False


def test_streamed_row_left_over_by_a_mismatched_final_frame_is_kept_but_sealed(box):
    """流式帧与定稿对不上（带了思考 / 正文的定稿帧里没有这一块）：那一行原样留着，只标成不再流、块表清掉。
    「定稿里没有这一块」只认带了思考 / 正文的定稿帧——只含工具的帧后面可能还跟着这一步的正文帧
    （见下一条）。"""
    feed = F.V4Feed(epoch="e1")
    frames, _span = _think_run(["对", "不", "上"])
    feed.stream(frames, turn="t1")
    feed.ingest(_env(1, "cli_stream", data=_final({"type": "text", "text": "定稿换成了正文"})))
    think, = _reasoning(feed)
    text, = _texts(feed)
    assert (think["text"], think["streaming"]) == ("对不上", False)
    assert text["text"] == "定稿换成了正文"
    assert feed._stream == {}


def _tool_frame(seq, name="Read"):
    """只含一个 tool_use 块的 assistant 帧：翻译器把一步「正文 + 工具调用」的定稿翻出来的工具帧。"""
    return _env(seq, "cli_stream", data=_final(
        {"type": "tool_use", "id": "call_%d" % seq, "name": name, "input": {"file_path": "a"}}))


_TEXT_BLOCK = (TEXT0, _text, lambda t: {"type": "text", "text": t}, _texts)
_THINK_BLOCK = (THINK0, _think, lambda t: {"type": "thinking", "thinking": t}, _reasoning)


@pytest.mark.parametrize("block, piece, final_block, pick", [_TEXT_BLOCK, _THINK_BLOCK],
                         ids=["text", "thinking"])
def test_the_final_frame_arriving_after_the_tool_frame_claims_the_streamed_row(box, block, piece, final_block, pick):
    """一步「正文 / 思考 + 工具调用」的定稿被翻成两帧：带文本的定稿帧与只含工具的工具帧。基座的「工具已排上
    执行」与「这一步的模型输出完成」两个事件谁先到不定（事件日志里两种顺序都有）——工具帧先到时，投影处理完
    它就清点块表，把还没被定稿帧认领的流式块当成「定稿里没有的」封口清掉；几十毫秒后定稿帧到了认领不到，
    另起一行：同一段文字两份，一份在工具行前、一份在工具行后（用户实锤「在流式过程中，总出现重复」）。"""
    feed = F.V4Feed(epoch="e1")
    feed.stream(_se(MSG_START, _start(0, block), piece(0, "修法：打开时取初值"), _stop(0)), turn="t1")
    feed.ingest(_tool_frame(1))
    tool, = [r for r in feed.snap["rows"] if r["kind"] == "tool_call"]
    assert tool["tool"] == "Read", "前提：工具帧落了它的工具行"
    # 工具帧之后：流式那一行还在（没被当成孤儿封口清掉），块表也还在
    row, = pick(feed)
    assert (row["text"], row["streaming"]) == ("修法：打开时取初值", True)
    feed.ingest(_env(2, "cli_stream", data=_final(final_block("修法：打开时取初值"))))
    rows = pick(feed)
    assert [r["text"] for r in rows] == ["修法：打开时取初值"], "出现了 %d 份" % len(rows)
    assert rows[0]["streaming"] is False
    assert rows[0]["rowId"] == row["rowId"], "定稿落在流式时占的那一行上，不是另起的一行"
    assert feed._stream == {}
    kinds = [r["kind"] for r in feed.snap["rows"]]
    assert kinds.index("tool_call") > kinds.index(rows[0]["kind"]), "工具行照旧排在正文之后"


def test_the_other_arrival_order_still_works(box):
    """对照：定稿帧先到、工具帧后到（另一种到达顺序）本来就好好的——定稿认领了流式行、清了块表，
    工具帧再到了什么都不用清。"""
    feed = F.V4Feed(epoch="e1")
    feed.stream(_se(MSG_START, _start(0, TEXT0), _text(0, "先说后做"), _stop(0)), turn="t1")
    feed.ingest(_env(1, "cli_stream", data=_final({"type": "text", "text": "先说后做"})))
    feed.ingest(_tool_frame(2))
    assert [t["text"] for t in _texts(feed)] == ["先说后做"]
    assert len([r for r in feed.snap["rows"] if r["kind"] == "tool_call"]) == 1


def test_a_step_with_only_a_tool_leaves_the_table_alone(box):
    """只调工具、没有思考与正文的一步：工具帧不清点块表——上一条留下的孤儿块照旧等它自己的定稿帧
    （没等到就由回合收口封口，见 test_turn_end_seals_streaming_rows_too）。"""
    feed = F.V4Feed(epoch="e1")
    feed.ingest(_env(1, "turn_started", data={"origin": "userInput"}))
    feed.stream(_se(MSG_START, _start(0, THINK0), _think(0, "想着"), _stop(0)), turn="t1")
    feed.ingest(_tool_frame(1))
    think, = _reasoning(feed)
    assert (think["text"], think["streaming"]) == ("想着", True)
    # 这一步的思考定稿随后到了：认领、换成全文
    feed.ingest(_env(2, "cli_stream", data=_final({"type": "thinking", "thinking": "想着调个工具"})))
    think, = _reasoning(feed)
    assert (think["text"], think["streaming"]) == ("想着调个工具", False)


def test_the_next_message_does_not_inherit_the_previous_blocks(box):
    """下一条消息的定稿只认这一条的流式行：上一条被认领过的块、上一条留下的孤儿块都不会被它认走。"""
    feed = F.V4Feed(epoch="e1")
    feed.stream(_se(MSG_START, _start(0, TEXT0), _text(0, "旧")), turn="t1")
    feed.ingest(_env(1, "cli_stream", data=_final({"type": "text", "text": "旧"})))
    assert feed._stream == {}
    feed.stream(_se(MSG_START, _start(0, TEXT0), _text(0, "新")), turn="t1")
    feed.ingest(_env(2, "cli_stream", data=_final({"type": "text", "text": "新"})))
    assert [t["text"] for t in _texts(feed)] == ["旧", "新"]
    # 上一条留下一个没被认领的块（定稿里没有它）：封口清掉；下一条消息没有流式帧、只有定稿，不会认走它
    feed = F.V4Feed(epoch="e1")
    feed.stream(_se(MSG_START, _start(0, THINK0), _think(0, "孤儿"), _stop(0)), turn="t1")
    feed.ingest(_env(1, "cli_stream", data=_final({"type": "text", "text": "上一条只有正文"})))
    assert feed._stream == {} and [r["text"] for r in _texts(feed)] == ["上一条只有正文"]
    feed.ingest(_env(2, "cli_stream", data=_final({"type": "thinking", "thinking": "下一条的思考"})))
    assert [(r["text"], r["streaming"]) for r in _reasoning(feed)] == [("孤儿", False), ("下一条的思考", False)]


def _retiring_every_frame():
    """变异体：每一帧 assistant 都清点块表（把「带了思考 / 正文才清」改掉）。"""
    src = textwrap.dedent(inspect.getsource(F.V4Feed._assistant_deltas))
    guarded = "    if text_seen:\n        ds.extend(self._stream_retire())"
    assert src.count(guarded) == 1, "对照的基准串过时了"
    ns = {}
    exec(compile(src.replace(guarded, "    ds.extend(self._stream_retire())"), "<mutant>", "exec"),
         F.__dict__, ns)
    return type("RetiresEveryFrame", (F.V4Feed,), {"_assistant_deltas": ns["_assistant_deltas"]})


def test_claiming_after_the_tool_frame_is_genuinely_guarded(box):
    """对照（变异）：每一帧 assistant 都清点块表，工具帧先到的那一步正文又成两份——上面那条要红。"""
    feed = _retiring_every_frame()(epoch="e1")
    feed.stream(_se(MSG_START, _start(0, TEXT0), _text(0, "修法：打开时取初值"), _stop(0)), turn="t1")
    feed.ingest(_tool_frame(1))
    feed.ingest(_env(2, "cli_stream", data=_final({"type": "text", "text": "修法：打开时取初值"})))
    assert len(_texts(feed)) == 2, "变异体没有长出第二行：上面那条断言认不出这个缺陷"


def test_the_final_frame_arriving_after_the_tool_frame_leaves_one_copy_on_both_paths(box):
    """帧序本身就是「工具帧在前」（翻译器把工具帧压到正文帧之后之前落下的日志，重放时就是这一种）：
    实时逐字看完的与不带流式重放出来的，正文都只有一份、都不再标着流出中。行序两边不一样
    （重放出来工具行在前）——那是旧日志的帧序造成的，新落的日志不再有这种帧序，见
    test_zcode_translate 里「排上执行早于定稿」那几条。"""
    evs = [_env(1, "turn_started", data={"origin": "userInput"}), _tool_frame(2),
           _env(3, "cli_stream", data=_final({"type": "text", "text": "先说后做"}))]
    live = F.V4Feed(epoch="e1")
    live.ingest(evs[0])
    live.stream(_se(MSG_START, _start(0, TEXT0), _text(0, "先说"), _stop(0)), turn="t1")
    live.ingest(evs[1])
    live.ingest(evs[2])
    built = F.V4Feed(epoch="e1")
    for e in evs:
        built.ingest(e)
    for feed in (live, built):
        assert [t["text"] for t in _texts(feed)] == ["先说后做"]
        assert len([r for r in feed.snap["rows"] if r["kind"] == "tool_call"]) == 1
        assert all(not r.get("streaming") for r in feed.snap["rows"])
    assert [r["kind"] for r in live.snap["rows"]] == ["turn_header", "assistant_text", "tool_call"]


# ---------------------------------------------------------------- 实时 = 重建

def _live(box, sid):
    """真账本 + 真归约器。emit 是 HarnessSession.emit 里「先落日志、再喂投影」的那一半。"""
    _assert_writes_stay_in(box)
    log = SessionEventLog(sid)
    feed = F.V4Feed(epoch=log.epoch, wseq_base=0)
    feed.log_store = log

    def emit(item, turn="t1"):
        feed.ingest(log.emit(item, turn=turn))

    return emit, feed, log


def _rebuild(log, sid):
    """重启之后的形态：新账本续号续代，事件体已经不在了，只能从盘上的日志重放。"""
    reborn = SessionEventLog(sid)
    reborn.restore(log.epoch, log.last_seq, log.wseq_hwm)
    assert reborn.events_after(0) == [], "前提：账本里的事件体已经不在了"
    cold = F.V4Feed(epoch=reborn.epoch, wseq_base=reborn.wseq_hwm)
    cold.log_store = reborn
    sess = types.SimpleNamespace(sid=sid, session_id=None, _turn_id="", busy=False,
                                 queue_list=lambda self: [], log=reborn)
    assert RB.rebuild_main(cold, sess), "重建没有产出"
    return cold, reborn


def _one_turn(emit, feed, split=False, tool_first=False):
    """一个回合：思考 → 工具 → 工具返回 → 正文，思考与正文各逐字流出。
    split：第一步的定稿照翻译器的发法拆成正文帧与只含工具的工具帧两帧；tool_first 工具帧先到
    （基座「工具排上执行」早于这一步输出完成的那种顺序）。"""
    emit({"kind": "turn_started", "origin": "userInput"})
    emit({"kind": "user_echo", "text": "看看这个目录"})
    frames, span0 = _think_run(["先", "想", "一", "想"], t0=2000)
    feed.stream(frames, "t1")
    text = {"type": "text", "text": "我来看看"}
    thinking, tool_use = {"type": "thinking", "thinking": "先想一想"}, {
        "type": "tool_use", "id": "call_1", "name": "Bash", "input": {"command": "ls"}}
    timing = {"0": span0, "1": [span0[1] + 2, span0[1] + 30]}
    if split:
        text_frame = {"kind": "event", "data": _final(thinking, text), "timing": timing}
        tool_frame = {"kind": "event", "data": _final(tool_use)}
        for item in ((tool_frame, text_frame) if tool_first else (text_frame, tool_frame)):
            emit(item)
    else:
        emit({"kind": "event", "data": _final(thinking, text, tool_use), "timing": timing})
    emit({"kind": "event", "data": {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "call_1", "content": "a.txt\nb.txt"}]}}})
    body = [(MSG_START, 9000), (_start(0, TEXT0), 9001)]
    body += [(_text(0, w), 9010 + 40 * k) for k, w in enumerate(["目录", "里有", "两个", "文件。"])]
    body += [(_stop(0), 9200), (MSG_STOP, 9201)]
    feed.stream(body, "t1")
    emit({"kind": "event", "data": _final(
        {"type": "text", "text": "目录里有两个文件。"}, model="m2"),
        "timing": {"0": [9010, 9200]}})
    emit({"kind": "turn_complete"})


def _diff_fields(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def test_a_rewound_generation_rebuilds_the_kept_history_from_the_transcript(box, monkeypatch):
    """回滚换代（bump_epoch 另开 rewound 日志，里面只有换代后的提示行）：重建时截断后保留的前段
    历史要从转写合成回来——不能当「全程」只重放日志，那样历史全从界面上消失（用户实锤）。"""
    from src.harness import transcript as TX
    monkeypatch.setattr(TX, "transcript_for", lambda s: [
        {"role": "user", "ts": "2026-12-22T10:00:00.000Z", "text": "第一问"},
        {"role": "assistant", "ts": "2026-12-22T10:00:10.000Z", "text": "第一答", "model": "m1"},
    ])
    monkeypatch.setattr(TX, "_dln_inject", lambda lines: None)
    _assert_writes_stay_in(box)
    log = SessionEventLog("st-rw")
    log.emit({"kind": "turn_started", "origin": "userInput"}, turn="t1")
    log.emit({"kind": "user_echo", "text": "旧回合"}, turn="t1")
    log.bump_epoch()
    log.emit({"kind": "raw", "text": "⏪ 已回滚到指定消息——发送消息即续上回退后的上下文"})
    log.store.journal.close()
    # 重启后的形态：新账本续号续代，从盘上的换代日志读——它只有换代之后那一条
    reborn = SessionEventLog("st-rw")
    reborn.restore(log.epoch, log.last_seq, log.wseq_hwm)
    sess = types.SimpleNamespace(sid="st-rw", session_id=None, _turn_id="", busy=False,
                                 queue_list=lambda self: [], log=reborn)
    events, head, full = RB.journal_plan(sess)
    assert full is False and head == len(events), (events, head, full)
    # 重建（realign / 切会话 / 重开都走这一路）：保留的历史合成回来了，rows 不是空的
    cold = F.V4Feed(epoch=reborn.epoch, wseq_base=reborn.wseq_hwm)
    cold.log_store = reborn
    assert RB.rebuild_main(cold, sess), "重建没有产出（历史全消失的现场）"
    kinds = [r["kind"] for r in cold.snap["rows"]]
    assert "user_input" in kinds and "assistant_text" in kinds, kinds
    texts = [r.get("text") for r in cold.snap["rows"] if r["kind"] == "assistant_text"]
    assert texts == ["第一答"], texts
    marks = [r.get("text") or "" for r in cold.snap["rows"] if r["kind"] == "marker"]
    assert any("⏪" in t for t in marks), marks          # 换代的 ⏪ 提示行也收回来了


def test_a_rewound_generation_with_a_new_turn_keeps_both_sides(box, monkeypatch):
    """回滚之后又开了新回合：转写合成出截断保留的前段，换代日志从新回合的 turn_started 起
    重放；换代后的 ⏪ 提示行落在重放段之前那段里，也要在——三样都在、顺序对、不重不漏。"""
    import datetime
    from src.harness import transcript as TX
    now = int(time.time() * 1000)

    def iso(ms):
        return datetime.datetime.fromtimestamp(
            ms / 1000, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + (
            "%03dZ" % (ms % 1000))

    # 转写里还有换代后新回合的行（CLI 落盘的转写）：分界前那段没重放，它们不在合成段里；
    # 分界后那段由日志重放，同一段不能两边各出一份
    monkeypatch.setattr(TX, "transcript_for", lambda s: [
        {"role": "user", "ts": iso(now - 60_000), "text": "早先的问题"},
        {"role": "assistant", "ts": iso(now - 50_000), "text": "早先的回答", "model": "m1"},
        {"role": "user", "ts": iso(now + 500), "text": "回滚后的新问题"},
        {"role": "assistant", "ts": iso(now + 900), "text": "回滚后的回答", "model": "m1"},
    ])
    monkeypatch.setattr(TX, "_dln_inject", lambda lines: None)
    _assert_writes_stay_in(box)
    log = SessionEventLog("st-rw2")
    log.emit({"kind": "turn_started", "origin": "userInput"}, turn="t1")
    log.emit({"kind": "user_echo", "text": "早先的问题"}, turn="t1")
    log.bump_epoch()
    # 提示行的时刻明确早于新回合：分界 upto 取 turn_started 的时刻，同一毫秒里提示行会被
    # x[0] < upto 截掉——测试不靠时钟碰运气
    log.emit({"kind": "raw", "text": "⏪ 已回滚到指定消息——发送消息即续上回退后的上下文",
              "ts": int(time.time() * 1000) - 1000})
    log.emit({"kind": "turn_started", "origin": "userInput"}, turn="t2")
    log.emit({"kind": "user_echo", "text": "回滚后的新问题"}, turn="t2")
    log.store.journal.close()
    reborn = SessionEventLog("st-rw2")
    reborn.restore(log.epoch, log.last_seq, log.wseq_hwm)
    sess = types.SimpleNamespace(sid="st-rw2", session_id=None, _turn_id="", busy=False,
                                 queue_list=lambda self: [], log=reborn)
    events, head, full = RB.journal_plan(sess)
    assert (head, full) == (1, False), (head, full)   # 跳过 ⏪ 行（下标 0），从新回合的 turn_started 起
    cold = F.V4Feed(epoch=reborn.epoch, wseq_base=reborn.wseq_hwm)
    cold.log_store = reborn
    assert RB.rebuild_main(cold, sess)
    rows = cold.snap["rows"]
    texts = [r.get("text") or "" for r in rows]
    assert "早先的问题" in texts and "早先的回答" in texts, texts
    assert "回滚后的新问题" in texts, texts
    marks = [i for i, r in enumerate(rows)
             if r["kind"] == "marker" and "⏪" in (r.get("text") or "")]
    assert len(marks) == 1, texts
    # 顺序：合成历史 → ⏪ 行 → 新回合的用户气泡；合成与重放之间不重不漏
    assert texts.index("早先的回答") < marks[0] < texts.index("回滚后的新问题"), texts
    assert texts.count("早先的问题") == 1, texts
    assert texts.count("回滚后的新问题") == 1, texts
    # 分界之后的转写行（换代后的回答）不归合成段：日志这段只记了开启与回声，回答不再重复出一份
    assert texts.count("回滚后的回答") == 0, texts


def test_rebuild_from_the_journal_equals_what_was_seen_live(box):
    emit, feed, log = _live(box, "st-live")
    _one_turn(emit, feed)
    seen = feed.snap["rows"]
    assert [r["text"] for r in _reasoning(feed)] == ["先想一想"]     # 实时确实逐字看到了
    think = _reasoning(feed)[0]
    assert (think["durMs"], think["streaming"]) == (2002 + 30 + 50 - 2002, False)
    assert [r["kind"] for r in seen] == [
        "turn_header", "user_input", "reasoning", "assistant_text", "tool_call",
        "assistant_text"]
    log.store.journal.close()

    cold, _reborn = _rebuild(log, "st-live")
    assert _differ(seen, [dict(seen[0], rowId=-1)] + seen[1:]), "比对函数失效：改了行号还报相同"
    bad = [(a.get("rowId"), a.get("kind"), _diff_fields(a, b))
           for a, b in zip(seen, cold.snap["rows"]) if _differ(a, b)]
    assert not bad and len(cold.snap["rows"]) == len(seen), bad
    assert not _differ(feed.snap["state"], cold.snap["state"]), _diff_fields(
        feed.snap["state"], cold.snap["state"])
    assert _reasoning(cold)[0]["durMs"] == think["durMs"] > 0          # 时长活过了重启


def test_rebuild_from_the_journal_equals_what_was_seen_live_when_the_final_is_two_frames(box):
    """定稿拆成正文帧与只含工具的工具帧两帧（翻译器的现行发法）：实时逐字看完的与从日志重建的
    一样——正文一行在工具行前、不重复，时长也活过重启。"""
    emit, feed, log = _live(box, "st-live2")
    _one_turn(emit, feed, split=True)
    seen = feed.snap["rows"]
    assert [r["text"] for r in _reasoning(feed)] == ["先想一想"]
    assert [r["kind"] for r in seen] == [
        "turn_header", "user_input", "reasoning", "assistant_text", "tool_call",
        "assistant_text"]
    log.store.journal.close()
    cold, _reborn = _rebuild(log, "st-live2")
    bad = [(a.get("rowId"), a.get("kind"), _diff_fields(a, b))
           for a, b in zip(seen, cold.snap["rows"]) if _differ(a, b)]
    assert not bad and len(cold.snap["rows"]) == len(seen), bad
    assert not _differ(feed.snap["state"], cold.snap["state"]), _diff_fields(
        feed.snap["state"], cold.snap["state"])
    assert _reasoning(cold)[0]["durMs"] == _reasoning(feed)[0]["durMs"] > 0


def test_rebuild_from_a_journal_whose_tool_frame_came_first_keeps_one_copy_in_that_order(box):
    """日志里工具帧排在正文帧前面的那种顺序（结果比定稿还先到的步骤落下的；修复之前落下的旧日志
    也是）：重建出来正文只有一份，行序照日志——工具行在正文行前。内容不缺不重，只是行序与实时
    逐字看到的不一样。"""
    emit, feed, log = _live(box, "st-live3")
    _one_turn(emit, feed, split=True, tool_first=True)
    seen = feed.snap["rows"]
    assert [r["text"] for r in seen if r["kind"] == "assistant_text"].count("我来看看") == 1
    log.store.journal.close()
    cold, _reborn = _rebuild(log, "st-live3")
    kinds = [r["kind"] for r in cold.snap["rows"]]
    assert kinds == ["turn_header", "user_input", "tool_call", "reasoning", "assistant_text",
                     "assistant_text"]
    assert [r["text"] for r in cold.snap["rows"] if r["kind"] == "assistant_text"].count("我来看看") == 1


def test_the_rebuilt_duration_comes_from_the_journal(box):
    """对照：重建出的时长确实来自落盘的那一份——把日志里的 timing 去掉再重放，时长就没了，
    行的其它字段不变。"""
    emit, feed, log = _live(box, "st-strip")
    _one_turn(emit, feed)
    log.store.journal.close()
    on_disk = list(log.journal_events(0))                # 盘上的事件
    stripped = []
    for env in on_disk:
        env = dict(env)
        env.pop("timing", None)
        stripped.append(env)
    assert sum(1 for a, b in zip(on_disk, stripped) if "timing" in a) == 2   # 抹掉的是 2 条定稿帧的
    plain = F.V4Feed(epoch=log.epoch, wseq_base=log.wseq_hwm)
    for env in stripped:
        plain.ingest(env)
    cold, _reborn = _rebuild(log, "st-strip")
    plain_rows, cold_rows, seen_rows = plain.snap["rows"], cold.snap["rows"], feed.snap["rows"]
    timed = [r for r in seen_rows if r["kind"] in ("reasoning", "assistant_text")]
    assert len(timed) == 3                             # 思考一行、正文两行都带 timing
    for a, b in zip(plain_rows, cold_rows):
        fields = _diff_fields(a, b)
        if a["kind"] in ("reasoning", "assistant_text"):
            assert fields == ["at", "atSeq", "durMs"], fields      # 没有时长、时刻退回定稿帧的
        else:
            assert fields == [], fields


def test_journal_never_contains_stream_frames(box):
    """流式帧一条都不进事件日志：盘上只有定稿帧。"""
    emit, feed, log = _live(box, "st-journal")
    _one_turn(emit, feed)
    log.store.journal.close()
    on_disk = list(log.journal_events(0))
    types_ = [(x.get("data") or {}).get("type") for x in on_disk if x.get("data")]
    assert "stream_event" not in types_
    assert types_.count("assistant") == 2 and "user" in types_      # 对照：定稿帧确实在盘上
    timing = [x["timing"] for x in on_disk if x.get("timing")]      # 每条定稿的助手消息带着
    assert len(timing) == 2 and len(timing[0]) == 2                  # 各块的起止毫秒
    assert all(isinstance(k, str) and len(v) == 2 and 0 <= v[1] - v[0] < 5000
               for t in timing for k, v in t.items())


# ---------------------------------------------------------------- 读线程

class _Script(object):
    """假的子进程输出：按行吐帧；每读走一行调一次 on_read（用例借此拨时钟）。"""

    def __init__(self, rows, on_read=None):
        self.rows, self.i, self.on_read = rows, 0, on_read

    def __iter__(self):
        return self

    def __next__(self):
        if self.i >= len(self.rows):
            raise StopIteration
        row = (json.dumps(self.rows[self.i], ensure_ascii=False) + "\n").encode("utf-8")
        self.i += 1
        if self.on_read:
            self.on_read()
        return row


def _se_frame(ev, **extra):
    o = {"type": "stream_event", "event": ev}
    o.update(extra)
    return o


def _loop_session(tmp_path, monkeypatch, rows, on_read=None):
    """能跑真实 _reader_loop 的最小会话。枢纽的流式挂接点换成记录器：这里要证的是读线程
    递过来了什么、什么时候递，归约由上面的用例管。"""
    s = HarnessSession.__new__(HarnessSession)
    s.sid, s.session_id, s.cwd = "st-loop", "sess-loop", str(tmp_path)
    s.alive, s.busy, s._busy_lock = True, True, threading.RLock()
    s.live_model, s.last_result, s.scheme = None, None, None
    s._bg_tasks, s._bg_shells, s._bg_tool_desc = {}, {}, {}
    s._init_n, s._turn_id = 0, "t-loop"
    rec = types.SimpleNamespace(emitted=[], batches=[], turns=[], order=[])

    def _emit(o):
        rec.emitted.append(o)
        rec.order.append(("emit", (o.get("data") or {}).get("type") or o.get("kind")))

    noop = lambda *a, **k: None      # noqa: E731
    for name in ("sync_meta", "_turn_end", "_emit_task_mirror",
                 "bg_in_flight_clear", "ask_cancel",     # 进程退出收尾时要撤在途的提问
                 "ask_withdraw"):                        # 回合真收口时也是
        monkeypatch.setattr(s, name, noop, raising=False)
    monkeypatch.setattr(s, "emit", _emit, raising=False)
    monkeypatch.setattr(s, "_turn_start", lambda origin="userInput": rec.turns.append(origin),
                        raising=False)
    monkeypatch.setattr(hs, "_trace_append", noop)                     # 不落取证日志
    monkeypatch.setattr(s, "_s_now", lambda: 1000.0, raising=False)    # 时钟不走
    monkeypatch.setattr(H, "v4_stream_main", lambda sess, frames, turn: (
        rec.batches.append(list(frames)), rec.order.append(("stream", len(frames)))))
    s._proc = types.SimpleNamespace(stdout=_Script(rows, on_read), stderr=io.BytesIO(b""),
                                    poll=lambda: 0)
    return s, rec


def _assistant_frame(rec):
    return [e for e in rec.emitted if (e.get("data") or {}).get("type") == "assistant"][0]


_LOOP_FINAL = _final({"type": "thinking", "thinking": "想好了"}, {"type": "text", "text": "好"})


def _loop_rows(extra=(), tail=True):
    rows = [{"type": "system", "subtype": "init", "session_id": "sess-loop"}] + list(extra)
    if tail:
        rows.append({"type": "result", "subtype": "success", "session_id": "sess-loop",
                     "result": "好"})
    return rows


def _deltas_handed(rec):
    return [sum(1 for ev, _ts in frames if ev["type"] == "content_block_delta")
            for frames in rec.batches]


def test_reader_finishing_after_an_unexpected_death_also_finishes_the_child_feeds(box, tmp_path, monkeypatch):
    """进程意外死亡（崩溃、被外部结束）不走 kill_proc：读线程收尾时它派出的子代理同样全停了——没结稿的
    子投影在这里结稿（用户实测「已经失败的子代理还一直显示工作中」），且在宣告进程已死之前。只认当代
    读线程：旧进程的残帧收尾（读的过程中进程已经换新）不许把新进程的子代理结稿。"""
    seen, cur = [], {}
    monkeypatch.setattr(H, "v4_sub_finish_all", lambda sid, reason=H.SUB_ORPHAN_FINAL:
                        seen.append((sid, cur["s"].alive)) or 0)
    rows = _loop_rows()                                    # 没有结果帧：回合进行中进程就死了
    s, rec = _loop_session(tmp_path, monkeypatch, rows)
    cur["s"] = s
    s._reader_loop()
    assert seen == [("st-loop", True)], "意外死亡：读线程收尾时结稿，结稿在先、宣告进程已死在后"
    assert ("emit", "exit") in rec.order and s.alive is False
    # 旧读线程：读到一半进程已经被换新（kill + revive 之后旧线程才排空残帧）——不结稿
    s2, _rec2 = _loop_session(tmp_path, monkeypatch, rows)
    cur["s"] = s2
    s2._proc = types.SimpleNamespace(stdout=_Script(rows, lambda: setattr(s2, "_proc", object())),
                                    stderr=io.BytesIO(b""), poll=lambda: 0)
    s2._reader_loop()
    assert seen == [("st-loop", True)], "旧读线程的残帧收尾：新进程的子代理还在跑，不许结稿"


def test_reader_flushes_streamed_frames_before_the_final_frame(box, tmp_path, monkeypatch):
    """定稿帧不许抢在自己的流式帧前面；流式帧不进事件日志；定稿的助手消息带着各块的
    起止毫秒。"""
    rows = [_se_frame(MSG_START), _se_frame(_start(0, THINK0))]
    rows += [_se_frame(_think(0, w)) for w in ["想", "好", "了"]]
    rows += [_se_frame(_stop(0)), _se_frame(MSG_STOP), _LOOP_FINAL]
    s, rec = _loop_session(tmp_path, monkeypatch, _loop_rows(rows))
    s._reader_loop()
    # 进事件日志的只有 init、定稿帧、结果帧、收口、进程退出（对照：定稿帧在）——流式帧一条都不在
    assert [kind for tag, kind in rec.order if tag == "emit"] == \
        ["system", "assistant", "result", "turn_complete", "exit"]
    last_stream = max(i for i, x in enumerate(rec.order) if x[0] == "stream")
    first_final = rec.order.index(("emit", "assistant"))
    assert last_stream < first_final                    # 流式帧全部先于定稿帧进了投影
    handed = [(ev, ts) for frames in rec.batches for ev, ts in frames]
    assert [ev for ev, _ts in handed] == [r["event"] for r in rows if "event" in r]   # 一帧不少
    assert s._sq == []                                  # 冲干净了
    final = _assistant_frame(rec)
    stamps = {json.dumps(ev, sort_keys=True): ts for ev, ts in handed}
    think = [_think(0, w) for w in ["想", "好", "了"]]
    first = stamps[json.dumps(think[0], sort_keys=True)]
    last = stamps[json.dumps(_stop(0), sort_keys=True)]
    assert final["timing"] == {"0": [first, last]} and last >= first


def test_reader_waits_for_a_tick_between_flushes(box, tmp_path, monkeypatch):
    """时间窗：块边界立刻递，片段攒满一个窗口才递一次。"""
    six = [_se_frame(_think(0, "字")) for _ in range(6)]
    head = [_se_frame(MSG_START), _se_frame(_start(0, THINK0))]
    # 时钟不走：两个边界各递一批（都不带片段），6 片攒成一批，是被块结束（边界）带出去的
    s, rec = _loop_session(tmp_path, monkeypatch, _loop_rows(head + six + [_se_frame(MSG_STOP)]))
    s._reader_loop()
    assert _deltas_handed(rec) == [0, 0, 6]
    # 对照：后面没有任何别的帧，时钟也不走——读着的时候一片都不递，全攒在读线程里；读完了（输出到头）才整批交出去
    s2, rec2 = _loop_session(tmp_path, monkeypatch, _loop_rows(head + six, tail=False))
    s2._reader_loop()
    assert _deltas_handed(rec2) == [0, 0, 6] and s2._sq == []
    # 再对照：后面来一个结果帧（不是流式帧）——处理它之前先把攒着的冲出去
    s4, rec4 = _loop_session(tmp_path, monkeypatch, _loop_rows(head + six))
    s4._reader_loop()
    assert _deltas_handed(rec4) == [0, 0, 6] and s4._sq == []
    # 时钟每读一行走满一个窗口：每片一到就递
    clock = [1000.0]
    s3, rec3 = _loop_session(tmp_path, monkeypatch,
                             _loop_rows(head + [_se_frame(_think(0, "字"))]),
                             on_read=lambda: clock.__setitem__(0, clock[0] + TICK))
    monkeypatch.setattr(s3, "_s_now", lambda: clock[0], raising=False)
    s3._reader_loop()
    assert _deltas_handed(rec3) == [0, 0, 1] and s3._sq == []


def test_reader_hands_over_what_it_was_still_holding_before_the_turn_is_closed(box, tmp_path, monkeypatch):
    """进程死在读到一半：死前最后攒着的那几片（最多一个时间窗的逐字文本）也要交给投影，而且赶在回合收尾之前
    ——收尾会把流出的行定稿。只认当代读线程：旧进程的残片不许记到新一轮的行上。"""
    six = [_se_frame(_think(0, "字")) for _ in range(6)]
    head = [_se_frame(MSG_START), _se_frame(_start(0, THINK0))]
    s, rec = _loop_session(tmp_path, monkeypatch, _loop_rows(head + six, tail=False))
    held_when_closed = []
    monkeypatch.setattr(s, "_turn_end", lambda err=False: held_when_closed.append(list(s._sq)),
                        raising=False)
    s._reader_loop()                       # 输出到头，进程没了（poll 说它退了），会话还忙着
    assert len(held_when_closed) == 1 and held_when_closed[0] == [], "回合收尾的时候残片已经交出去了"
    assert _deltas_handed(rec) == [0, 0, 6] and rec.order[-2][0] == "stream"
    # 对照：读着的时候进程已经换成了新的（切模型后立即重启）——旧读线程的残片不交，留给新一轮的账是干净的
    newer = types.SimpleNamespace(stdout=None, stderr=None, poll=lambda: None)
    s2, rec2 = _loop_session(tmp_path, monkeypatch, _loop_rows(head + six, tail=False),
                             on_read=lambda: setattr(s2, "_proc", newer))
    s2._reader_loop()
    assert _deltas_handed(rec2) == [0, 0] and len(s2._sq) == 6


def test_reader_ignores_subagent_frames_and_idle_pings(box, tmp_path, monkeypatch):
    rows = [_se_frame(MSG_START, parent_tool_use_id="toolu_sub"), _se_frame(PING),
            _se_frame(MSG_START), _se_frame(_start(0, THINK0)), _se_frame(_think(0, "主链")),
            _se_frame(MSG_STOP), _LOOP_FINAL]
    s, rec = _loop_session(tmp_path, monkeypatch, _loop_rows(rows))
    s._reader_loop()
    handed = [ev for frames in rec.batches for ev, _ts in frames]
    assert handed.count(MSG_START) == 1                # 对照：主链的那一帧在
    assert PING not in handed
    assert list(_assistant_frame(rec)["timing"]) == ["0"]   # 子代理的帧没把块表弄乱


def test_reader_adopts_an_untracked_turn(box, tmp_path, monkeypatch):
    """会话报空闲时流式帧到了（这一回合的起点没观察到）：补置忙、开回合。剧本里不放
    定稿帧——它自己也会补置，放进去就分不清是哪一帧补的。"""
    rows = [_se_frame(MSG_START), _se_frame(_start(0, THINK0)), _se_frame(_think(0, "想"))]
    s, rec = _loop_session(tmp_path, monkeypatch, _loop_rows(rows))
    s.busy = False
    s._reader_loop()
    assert not [e for e in rec.emitted if (e.get("data") or {}).get("type") == "assistant"]
    assert rec.turns == ["backgroundResult"]
    # 对照：会话本来就忙的话不开回合
    s2, rec2 = _loop_session(tmp_path, monkeypatch, _loop_rows(rows))
    s2._reader_loop()
    assert rec2.turns == []


def test_reader_emits_task_notification_sysnote_like_the_rebuild(box, tmp_path, monkeypatch):
    """CLI 注入的后台任务完成通知（<task-notification> 的 user 行）：读线程补发一条 sysnote，
    文案与重建合成的那一条同口径（_sysnote_of 去首尾空白、截 8000 字）。子代理的 user 行不认。"""
    tn = "\n<task-notification><summary>子代理 A 完成</summary><result>好了</result></task-notification>\n"
    rows = _loop_rows([
        {"type": "user", "message": {"role": "user", "content": tn}},
        {"type": "user", "parent_tool_use_id": "toolu_sub",
         "message": {"role": "user", "content": "<task-notification>子代理的</task-notification>"}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "<task-notification>块形态</task-notification>"}]}},
        {"type": "user", "isMeta": True,
         "message": {"role": "user", "content": "<task-notification>机器上下文走的</task-notification>"}},
        {"type": "user", "message": {"role": "user", "content": "普通用户消息"}},
    ])
    s, rec = _loop_session(tmp_path, monkeypatch, rows)
    s._reader_loop()
    got = [(e.get("kind"), e.get("text")) for e in rec.emitted if e.get("kind") == "sysnote"]
    assert got == [("sysnote", tn.strip()),
                   ("sysnote", "<task-notification>块形态</task-notification>")], got
    # 与重建同口径：同一条注入文本经 _sysnote_of 给出的那一条
    from src.harness.transcript import _sysnote_of
    assert got[0][1] == _sysnote_of(tn, "")["text"]


# ---------------------------------------------------------------- 枢纽

def test_hub_ignores_stream_frames_when_nobody_subscribes(box):
    """没人订阅：连日志都不查（冷建不触发），投影不建。探针账本记下被查过没有。"""
    scans = []
    log = types.SimpleNamespace(journal_scan=lambda: scans.append(1) or {"exists": False},
                                journal_events=lambda after=0: [], last_seq=0, epoch="e1")
    s = types.SimpleNamespace(sid="st-nobody", session_id=None, _turn_id="t1", busy=True,
                              queue_list=lambda self: [], log=log)
    H.v4_stream_main(s, [(_think(0, "想"), 1)], "t1")
    assert scans == [] and not H.v4_main_has("st-nobody")
    # 对照：登记了订阅意向之后同一帧就进投影了（下一条用例）


def test_hub_hands_stream_frames_to_the_feed_and_drops_them_while_rebuilding(box):
    sid = box.want("st-sub")
    log = SessionEventLog(sid)
    env = log.emit({"kind": "turn_started", "origin": "userInput"}, turn="t1")
    s = types.SimpleNamespace(sid=sid, session_id=None, _turn_id="t1", busy=True,
                              queue_list=lambda self: [], log=log)
    H.v4_ingest_main(s, env)                        # 首条事件：触发冷建
    feed = H._main_feeds[sid]
    H.v4_stream_main(s, [(_start(0, THINK0), 10), (_think(0, "想"), 11)], "t1")
    assert [r["text"] for r in _reasoning(feed)] == ["想"]
    H._building.add(sid)
    H.v4_stream_main(s, [(_think(0, "。"), 12)], "t1")     # 冷建进行中：丢弃
    assert [r["text"] for r in _reasoning(feed)] == ["想"]
    H._building.discard(sid)
    H.v4_stream_main(s, [(_think(0, "。"), 13)], "t1")
    assert [r["text"] for r in _reasoning(feed)] == ["想。"]    # 对照：不在冷建里就照常追加


# ---------------------------------------------------------------- 性能

def _fill(feed, n):
    """先灌到 n 行，量的是长会话里每一批的成本。"""
    seq = 0
    while len(feed.snap["rows"]) < n:
        seq += 1
        feed.ingest(_env(seq, "cli_stream", ts=seq,
                         data=_final({"type": "tool_use", "id": "c%d" % seq,
                                      "name": "Read", "input": {"file_path": "f%d" % seq}})))


def test_stream_cost_per_batch_stays_small(box, capsys):
    """投影这一侧收一批流式帧 + 提交的耗时上界。时间窗 50ms 一批，一批的归约必须远小于
    一个窗口，流式才不可能把读线程拖住。"""
    emit, feed, log = _live(box, "st-perf")
    emit({"kind": "turn_started", "origin": "userInput"})
    _fill(feed, 400)
    rows_before = len(feed.snap["rows"])
    feed.stream([(MSG_START, 1), (_start(0, THINK0), 1)], "t1")
    costs = []
    for b in range(200):                 # 200 批 = 10 秒的输出；每批 5 片
        batch = [(_think(0, "字"), 10 + 50 * b + k) for k in range(5)]
        t0 = time.perf_counter()
        feed.stream(batch, "t1")
        costs.append((time.perf_counter() - t0) * 1000)
    costs.sort()
    mid, worst = costs[len(costs) // 2], costs[-1]
    with capsys.disabled():
        print("\n投影收一批流式帧（%d 行的会话，含提交与序号落盘）：中位 %.3fms，最慢 %.3fms"
              % (rows_before, mid, worst))
    assert mid < 1.0 and worst < 10.0, (mid, worst)
    assert len(feed.snap["rows"]) == rows_before + 1
    assert feed.snap["rows"][-1]["text"] == "字" * 1000
    log.store.journal.close()


def test_pressing_stop_ends_the_turn_as_stopped(box, monkeypatch):
    """点「停止」：杀进程、留一条中断痕迹、按「已停止」收尾——收尾事件带 stopped，不按出错（用户拍板
    「点击停止后，状态头显示已停止，和zcode保持一致」）。会碰盘、碰队列的几步换成不做事，只看发出去了什么。"""
    calls, sent = [], []
    s = HarnessSession.__new__(HarnessSession)
    s.sid, s._turn_id = "st-stop", "t1"
    monkeypatch.setattr(s, "kill_proc", lambda: calls.append("kill"), raising=False)
    monkeypatch.setattr(s, "emit", lambda o: (calls.append(o["kind"]), sent.append(o)), raising=False)
    monkeypatch.setattr(hs, "_trace_append", lambda *a, **k: None)      # 不落痕迹文件
    monkeypatch.setattr(s, "sync_meta", lambda: None, raising=False)
    monkeypatch.setattr(s, "_queue_pump", lambda: None, raising=False)
    s._interrupt_async()
    assert calls == ["kill", "interrupted", "turn_error"]
    assert sent[-1] == {"kind": "turn_error", "stopped": True}, "收尾带的是 stopped 标记"
    assert s._turn_id is None, "回合收了"
    # 对照：进程死掉的收尾是出错，原因写在 brief 上（投影读的是它）
    s._turn_id = "t2"
    s._turn_end(err=True)
    assert sent[-1] == {"kind": "turn_error", "brief": "回合异常收尾"}


def test_a_stopped_turn_reads_the_same_live_and_after_a_restart(box):
    """同一回合实时看到的与重启后从日志重建出来的逐字段相等：被叫停的那一回也一样。"""
    emit, feed, log = _live(box, "st-stopped")
    emit({"kind": "turn_started", "origin": "userInput"})
    emit({"kind": "user_echo", "text": "一"})
    feed.stream([(MSG_START, 2000), (_start(0, THINK0), 2001), (_think(0, "想"), 2010)], "t1")
    emit({"kind": "interrupted", "text": hs.INTERRUPTED_TEXT})
    emit({"kind": "turn_error", "stopped": True})
    head, = [r for r in feed.snap["rows"] if r["kind"] == "turn_header"]
    assert (head["state"], head.get("err") or "") == ("cancelled", ""), "实时：已停止，不带出错原因"
    cold, reborn = _rebuild(log, "st-stopped")
    cold_head, = [r for r in cold.snap["rows"] if r["kind"] == "turn_header"]
    assert _diff_fields(head, cold_head) == [], "重建出来的回合头与实时看到的相同"
    assert (cold_head["state"], cold_head.get("err") or "") == ("cancelled", "")


def test_a_renewed_turn_reads_the_same_live_and_synthesized(box, monkeypatch):
    """续命拉起的回合：实时发的续命帧与从转写合成的，信封布局不同——实时的字段在顶层（会话直接发），合成的在 data 里、
    盖着合成回合的号；投影入口把顶层字段与 data 并成一份再消费，两路成了同样的行。这里钉住这个等价：哪一路改了布局，
    刷新前后就分叉。"""
    emit, feed, log = _live(box, "st-renew-shape")
    text = hs.renew_turn_text(12)
    emit({"kind": "turn_started", "origin": "renew"}, turn="t1")
    live = log.emit({"kind": "renew", "text": text}, turn="t1")
    feed.ingest(live)
    assert (live["turn"], "data" in live) == ("t1", False), "实时：盖着本回合的号、字段在顶层"
    # 实时路自己发的时候：先开回合、再发续命；事件出口盖的是当前回合的号。续命帧由 _announce_turn_input 发
    # （send_message 的收尾按消息是哪一种发这一回合开头的事件），两段源码各查各的：send_message 里不许自己发续命帧、
    # 开回合在调用它之前；它里面确实发
    sent = inspect.getsource(hs.HarnessSession.send_message)
    opening = inspect.getsource(hs.HarnessSession._announce_turn_input)
    assert 'self.emit({"kind": "renew"' not in sent, "续命帧只经 _announce_turn_input 发"
    assert sent.index('self._turn_start("renew" if _renew else "userInput")') < sent.index("self._announce_turn_input("), \
        "续命帧发出之前回合要先开"
    assert 'self.emit({"kind": "renew"' in opening, "_announce_turn_input 里发续命帧"
    assert "self.log.emit(item, turn=self._turn_id)" in inspect.getsource(hs.HarnessSession.emit)
    log.store.journal.close()
    # 合成那一半：转写解析出来只有一个续命回合
    monkeypatch.setattr(RB, "_history_rows", lambda s, u, head: [
        {"role": "renew", "text": text, "ts": "2026-01-01T00:00:30.000Z"}])
    made_log = SessionEventLog("st-renew-shape-made")
    s = types.SimpleNamespace(sid="st-renew-shape-made", session_id=None, _turn_id="", busy=False, log=made_log)
    made = RB.synthesize_history(s, None, (), "")
    assert made_log.last_seq == 0, "合成不许落账"
    head, = [e for e in made if e["kind"] == "turn_started"]
    renew, = [e for e in made if e["kind"] == "renew"]
    assert (renew["data"], renew["turn"], "text" in renew) == ({"text": text}, "h1", False), "合成：字段在 data 里、盖着合成回合的号"
    assert (head["data"]["origin"], live["kind"]) == ("renew", "renew")
    made_log.store.journal.close()

    def rows(events):
        f = F.V4Feed(epoch="e", wseq_base=0)
        for i, e in enumerate(events, 1):
            f.ingest(dict(e, seq=i))
        return f.snap["rows"]

    def differ(x, y):
        # 回合号与时刻两路本来不同：实时是当下这一套号，合成取转写里的时刻
        return {k for k in set(x) | set(y) if x.get(k) != y.get(k)} - {"rowId", "seq", "turn", "ts", "at", "startedAt", "turnId"}

    seen, cold = feed.snap["rows"], rows([head, renew])
    bad = [(a["kind"], differ(a, b)) for a, b in zip(seen, cold) if differ(a, b)]
    assert not bad and len(seen) == len(cold) == 2, bad
    assert [r["kind"] for r in seen] == ["turn_header", "marker"] and seen[1]["mkind"] == "renew"
    assert differ({"text": "a"}, {"text": "b"}) == {"text"}, "比对函数失效"


# ---------------------------------------------------------------- 实时速率（流式期估算）

def _assistant_final(text, model="m", timing=None, turn="t1"):
    env = _env(0, "cli_stream", turn=turn, data={"type": "assistant",
                                      "message": {"model": model,
                                                  "content": [{"type": "text", "text": text}]}})
    if timing is not None:
        env["timing"] = timing
    return env


def _result_env(seq, ot, turn="t1", **extra):
    data = {"type": "result", "duration_ms": 1000,
            "usage": {"output_tokens": ot, "input_tokens": 100}}
    data.update(extra)
    return _env(seq, "cli_stream", turn=turn, data=data)


def _tps(feed):
    return feed.snap["state"].get("tps", feed._tps)


def _ms(model="m", ts=1000):
    return (dict(MSG_START, message=dict(MSG_START["message"], model=model)), ts)


def test_live_rate_is_chars_per_window_over_calibrated_ratio(box):
    """流式期速率：2 秒滑窗的字符增量 ÷ 跨度 ÷ chars/token（默认 2），跨度不足 200ms 不算。"""
    feed = F.V4Feed(epoch="e1")
    feed.stream([(MSG_START, 1000), (_start(0, TEXT0), 1001)], turn="t1")
    assert _tps(feed)["live"] == 0 and _tps(feed)["liveAt"] == 0, "还没字符：没有速率"
    feed.stream([(_text(0, "字" * 500), 1100)], turn="t1")
    assert _tps(feed)["live"] == 0, "窗口里只有 1 个样本：跨度 0，不够 200ms"
    feed.stream([(_text(0, "字" * 500), 1200)], turn="t1")
    assert _tps(feed)["live"] == 0, "跨度 100ms < 200ms：评不出速率"
    feed.stream([(_text(0, "字" * 500), 1301)], turn="t1")
    # 样本 (1100,500) (1200,1000) (1301,1500)：增量 1000、跨度 201ms → 4975.1 字/s ÷ 2 = 2487.6
    assert (_tps(feed)["live"], _tps(feed)["liveAt"]) == (2487.6, 1301)


def test_live_rate_throttles_then_decays_when_output_stops(box):
    """节流：值变了也要隔 400ms 才推；停更超过 2 秒归零（「思考中…」），工具执行 / 请求间隙不算速度——
    后端只在帧到达时重算，归零是停更超 2 秒后的下一帧那一拍才评得出、才推。"""
    feed = F.V4Feed(epoch="e1")
    feed.stream([(MSG_START, 1000), (_start(0, TEXT0), 1001), (_text(0, "字" * 500), 1100)], turn="t1")
    feed.stream([(_text(0, "字" * 500), 1200)], turn="t1")
    feed.stream([(_text(0, "字" * 500), 1301)], turn="t1")
    assert _tps(feed)["live"] == 2487.6
    # 1350 又来了 500 字：速率变了（窗口起点变了），但离上次推帧只过 49ms → 不推
    feed.stream([(_text(0, "字" * 500), 1350)], turn="t1")
    assert _tps(feed)["live"] == 2487.6 and _tps(feed)["liveAt"] == 1301, "400ms 内不重推"
    # 1701：过了 400ms，按新窗口算（窗首 (1100,500) 到 (1701,2001)：增量 1501 / 601ms ÷ 2 = 1248.8）
    feed.stream([(_text(0, "字" * 1), 1701)], turn="t1")
    assert _tps(feed)["live"] == round((2001 - 500) * 1000.0 / 601 / 2, 1)
    # 流停了：没有帧就没有重算。块停帧紧跟着最后一个字到达（停更没到 2 秒）：值不变、不推
    feed.stream([(_stop(0), 1800)], turn="t1")
    assert (_tps(feed)["live"], _tps(feed)["liveAt"]) == (1248.8, 1701) and feed._rate_at == 1701, \
        "末样本停更没到 2 秒：值不变、不推"
    # 停更超 2 秒后才有下一帧到达（工具执行完，下一条请求的首帧）：这一拍滑窗空转 → 归零，liveAt 也清掉
    feed.stream([(MSG_START, 3800)], turn="t1")
    assert (_tps(feed)["live"], _tps(feed)["liveAt"]) == (0, 0), "停更超 2 秒：归零"
    # 流停到下一帧之间后端不推（没有定时器，只在帧到达时重算）：那一段的归零靠前端 liveAt 的 2 秒时效兜底，
    # 后端这一侧没有可验的状态变化


def test_live_rate_steady_stream_refreshes_live_at(box):
    """恒速流：值不变也要每 400ms 推一帧刷新 liveAt——不刷新的话前端 2 秒时效一到就把正在生成的流
    显示成「思考中…」。"""
    feed = F.V4Feed(epoch="e1")
    # 每 100ms 来 100 字，节拍均匀：每个窗口的速率都是 100 × 1000 / 100 ÷ 2 = 500
    frames = [(MSG_START, 1000), (_start(0, TEXT0), 1001)] + \
             [(_text(0, "字" * 100), 1100 + 100 * k) for k in range(30)]
    for k in range(0, len(frames), 5):
        feed.stream(frames[k:k + 5], turn="t1")
    last_ts = 1100 + 100 * 29
    assert _tps(feed)["live"] == 500.0, "恒速 500 tok/s"
    # liveAt 跟着刷新：离末帧不超过节流间隔（值从没变过，只刷新 liveAt 的那几拍也推了）
    assert 0 <= last_ts - _tps(feed)["liveAt"] <= 400, "liveAt 跟着刷新（最后一拍在 400ms 内推过）"
    # 只进 5 帧 ~500ms 时：liveAt 至少推到序列末尾前 400ms 以内
    feed2 = F.V4Feed(epoch="e1")
    feed2.stream([(MSG_START, 1000), (_start(0, TEXT0), 1001), (_text(0, "字" * 100), 1100)], turn="t1")
    feed2.stream([(_text(0, "字" * 100), 1200)], turn="t1")
    feed2.stream([(_text(0, "字" * 100), 1301)], turn="t1")
    assert _tps(feed2)["live"] == round(200 * 1000.0 / 201 / 2, 1) and _tps(feed2)["liveAt"] == 1301


def test_live_rate_counts_tool_input_chars(box):
    """工具入参的 input_json_delta 也算流式字符（校准分子里有它，实时速率不看它是否落行）。"""
    feed = F.V4Feed(epoch="e1")
    cb = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}
    feed.stream([(MSG_START, 1000), (_start(0, TEXT0), 1001), (_text(0, "字" * 100), 1100)], turn="t1")
    feed.stream([(_start(1, cb), 1100), (_json(1, "x" * 400), 1200)], turn="t1")
    feed.stream([(_json(1, "x" * 500), 1301)], turn="t1")
    # 空入参工具块按定稿同款 json.dumps({}) 记 2 字；样本 (1100,100) (1100,102) (1200,502) (1301,1002)：
    # 窗首到末样本的增量 902
    assert feed._rate_samples[-1][1] - feed._rate_samples[0][1] == 902
    assert _tps(feed)["live"] == round(902 * 1000.0 / 201 / 2, 1)
    assert not [r for r in feed.snap["rows"] if r["kind"] == "tool_call"], "工具块不在流式期落行"


def test_live_rate_cleared_at_turn_resets(box):
    """回合开始 / 报错 / 中断 / result 结算都把 live 与 liveAt 清零（并随 state 帧发下去）。"""
    for tail, data in (("turn_started", {}), ("turn_error", {}), ("interrupted", {})):
        feed = F.V4Feed(epoch="e1")
        feed.stream([(MSG_START, 1000), (_start(0, TEXT0), 1001), (_text(0, "字" * 500), 1100)], turn="t1")
        feed.stream([(_text(0, "字" * 500), 1200)], turn="t1")
        feed.stream([(_text(0, "字" * 500), 1301)], turn="t1")
        assert _tps(feed)["live"] == 2487.6
        feed.ingest(_env(1, tail, data=data))
        assert (_tps(feed)["live"], _tps(feed)["liveAt"]) == (0, 0), tail
    feed = F.V4Feed(epoch="e1")
    feed.ingest(_env(1, "turn_started"))
    feed.stream([(MSG_START, 1000), (_start(0, TEXT0), 1001), (_text(0, "字" * 500), 1100)], turn="t1")
    feed.stream([(_text(0, "字" * 500), 1200)], turn="t1")
    feed.stream([(_text(0, "字" * 500), 1301)], turn="t1")
    feed.ingest(_env(2, "turn_complete", data={"duration_ms": 5000}))
    assert (_tps(feed)["live"], _tps(feed)["liveAt"]) == (0, 0), "没有 result 直接 complete 也清零"
    feed.ingest(_result_env(3, 100))
    assert (_tps(feed)["live"], _tps(feed)["liveAt"]) == (0, 0), "result 结算后清零"
    # 结算之后再没新字符、再来一个帧也不会有旧速率冒出来
    feed.stream([(_stop(0), 1400)], turn="t1")
    assert _tps(feed)["live"] == 0


def test_chars_per_token_is_calibrated_after_result_and_smoothed(box):
    """回合完成后用本回合字符数 ÷ 实报 output_tokens 校准 chars/token（clamp 1..6，0.35 新 + 0.65 旧），
    下一回合流式就按校准值换算；按模型分桶，换模型用该模型自己的值（没校准过用默认 2）。"""
    feed = F.V4Feed(epoch="e1")
    feed.ingest(_env(1, "turn_started"))
    feed.ingest(_assistant_final("字" * 200, model="m1", timing={"0": [0, 1000]}))
    feed.ingest(_result_env(2, 50))
    # raw = 200 / 50 = 4 → 0.35 × 4 + 0.65 × 2 = 2.7
    assert feed._c2t == round(0.35 * 4 + 0.65 * 2, 10)
    assert feed._c2t_by_model["m1"] == feed._c2t
    # 下一回合：message_start 带 m1；窗首 (5100,500) 到 (5400,1000)：500 / 300ms ÷ 2.7 = 617.3
    feed.stream([_ms("m1", 5000), (_start(0, TEXT0), 5001), (_text(0, "字" * 500), 5100)], turn="t2")
    feed.stream([(_text(0, "字" * 500), 5400)], turn="t2")
    assert _tps(feed)["live"] == round(500 * 1000.0 / 300 / feed._c2t, 1)
    # 换模型 m2：没校准过 → 默认 2（隔开 2 秒以上让滑窗清净；500 / 300ms ÷ 2 = 833.3）
    # 注意 t2 里换模型：message_start 带 m2，_set_turn_model 切到 m2 的桶（未校准 → 默认 2）
    feed.stream([_ms("m2", 9000), (_start(0, TEXT0), 9001), (_text(0, "字" * 500), 9100)], turn="t2")
    feed.stream([(_text(0, "字" * 500), 9400)], turn="t2")
    assert _tps(feed)["live"] == round(500 * 1000.0 / 300 / 2.0, 1), "m2 用默认 2"
    # 换回 m1：用回它的 2.7（500 / 300ms ÷ 2.7 = 617.3）
    feed.stream([_ms("m1", 12000), (_start(0, TEXT0), 12001), (_text(0, "字" * 500), 12100)], turn="t2")
    feed.stream([(_text(0, "字" * 500), 12400)], turn="t2")
    assert _tps(feed)["live"] == round(500 * 1000.0 / 300 / feed._c2t_by_model["m1"], 1), "m1 用它校准过的值"


def test_chars_per_token_calibration_guards(box):
    """校准门槛：输出或字符不足 40 不校准；比值出 [0.6, 8] 判坏不采（保留原值）。"""
    feed = F.V4Feed(epoch="e1")
    feed.ingest(_env(1, "turn_started"))
    feed.ingest(_assistant_final("字" * 200, model="m1", timing={"0": [0, 1000]}))
    feed.ingest(_result_env(2, 30))                     # 输出不足 40
    assert feed._c2t == 2.0 and not feed._c2t_by_model
    feed.ingest(_env(3, "turn_started", turn="t2"))
    feed.ingest(_assistant_final("字" * 30, model="m1", timing={"0": [0, 1000]}))
    feed.ingest(_result_env(4, 50))                     # 字符不足 40
    assert feed._c2t == 2.0
    feed.ingest(_env(5, "turn_started", turn="t3"))
    feed.ingest(_assistant_final("字" * 1000, model="m1", timing={"0": [0, 1000]}))
    feed.ingest(_result_env(6, 50))                     # raw = 20 > 8：判坏
    assert feed._c2t == 2.0 and not feed._c2t_by_model
    # 平滑：已校准过的值再校准
    feed.ingest(_env(7, "turn_started", turn="t4"))
    feed.ingest(_assistant_final("字" * 200, model="m1", timing={"0": [0, 1000]}, turn="t4"))
    feed.ingest(_result_env(8, 50, turn="t4"))          # raw=4 → 2.7
    feed.ingest(_env(9, "turn_started", turn="t5"))
    feed.ingest(_assistant_final("字" * 200, model="m1", timing={"0": [0, 1000]}, turn="t5"))
    feed.ingest(_result_env(10, 100, turn="t5"))        # raw=2 → 0.35×2 + 0.65×2.7 = 2.455
    assert feed._c2t == round(0.35 * 2 + 0.65 * 2.7, 10)

def test_live_rate_survives_wall_clock_rollback(box):
    """墙钟回拨：一帧的 ts 早于上一样本时滑窗作废、重起基线，节流不卡死（不会钉在旧速率上）。"""
    feed = F.V4Feed(epoch="e1")
    feed.stream([(MSG_START, 1000), (_start(0, TEXT0), 1001), (_text(0, "字" * 100), 1100)], turn="t1")
    feed.stream([(_text(0, "字" * 100), 1200)], turn="t1")
    feed.stream([(_text(0, "字" * 100), 1301)], turn="t1")
    assert _tps(feed)["live"] == round(200 * 1000.0 / 201 / 2, 1) and _tps(feed)["liveAt"] == 1301
    # 墙钟回拨 1 小时：先来一帧 → 滑窗作废、live 清零，不能留着回拨前旧值
    back = 1301 - 3600000
    feed.stream([(_text(0, "字" * 100), back + 100)], turn="t1")
    assert _tps(feed)["live"] == 0 and _tps(feed)["liveAt"] == 0, "回拨后旧速率要清掉，不能冻结在旧值"
    # 回拨后再流两帧（跨度 200ms）：速率按新基线算出来并推（节流没被负差值卡死）
    feed.stream([(_text(0, "字" * 100), back + 200)], turn="t1")
    feed.stream([(_text(0, "字" * 100), back + 400)], turn="t1")
    assert _tps(feed)["live"] == round(200 * 1000.0 / 300 / 2, 1) and _tps(feed)["liveAt"] == back + 400


def test_stream_tolerates_non_dict_frames_and_skips_whitespace_only_blocks(box):
    """message_start.message / content_block / delta 不是 dict 时防御不抛；纯空白块不计进滑窗（与校准
    分子的口径一致）；工具块空入参按定稿同款的 json.dumps({}) 两字符计。"""
    feed = F.V4Feed(epoch="e1")
    feed.stream([({"type": "message_start", "message": "legacy"}, 1000),
                 ({"type": "content_block_start", "index": 0, "content_block": "x"}, 1001),
                 ({"type": "content_block_delta", "index": 0, "delta": "y"}, 1002),
                 (_start(0, TEXT0), 1003)], turn="t1")
    assert _tps(feed)["live"] == 0
    # 纯空白块：先 500 个空格再来内容 → 内容一到，攒着的空白一并计入（样本 (1300,1099)）
    feed.stream([(_text(0, " " * 500), 1100), (_text(0, " " * 500), 1200)], turn="t1")
    assert _tps(feed)["live"] == 0, "纯空白块还没有非空白内容：不计"
    feed.stream([(_text(0, "字" + " " * 98), 1300)], turn="t1")
    # 窗口内只有 (1300,1099) 一个样本 → 还评不出；再来一帧 (1501,1100)：增量 1、跨度 201ms → 2.5
    feed.stream([(_text(0, "字"), 1501)], turn="t1")
    assert _tps(feed)["live"] == round(1 * 1000.0 / 201 / 2, 1)
    # 工具块空入参：计 "{}" 两字符（样本累计 1100 → 1102）
    feed.stream([(_start(1, {"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}), 1501)], turn="t1")
    assert feed._rate_samples[-1][1] == 1102


def test_calibration_is_per_turn_and_multiple_results_do_not_recalibrate(box):
    """同一回合只校准一次（同回合多条 result 不二次校准）；新回合先回到默认换算比，
    message_start 带模型名才切回该模型的桶。"""
    feed = F.V4Feed(epoch="e1")
    feed.ingest(_env(1, "turn_started"))
    feed.ingest(_assistant_final("字" * 100, model="m1", timing={"0": [0, 1000]}))
    feed.ingest(_result_env(2, 50))                     # 100 / 50 = 2 → 0.35×2 + 0.65×2 = 2.0
    assert feed._c2t == 2.0 and feed._c2t_turn == "t1"
    # 同回合再出 200 字，第二条 result（output_tokens 是整回合累加）：不再二次校准
    feed.ingest(_assistant_final("字" * 200, model="m1", timing={"0": [0, 1000]}))
    feed.ingest(_result_env(3, 50, duration_ms=2000))
    assert feed._c2t == 2.0 and feed._c2t_by_model["m1"] == 2.0, "同回合第二条 result 不二次校准"
    # 新回合真帧不带 model：回到默认值，不用上一回合的桶
    feed.ingest(_env(5, "turn_started", turn="t2"))
    assert feed._turn_model == "" and feed._c2t == 2.0
    # 新回合 t3：assistant 帧带 m1 400 字，result 100 tok → raw=4 → 0.35×4 + 0.65×2.0 = 2.7
    feed.ingest(_env(6, "turn_started", turn="t3"))
    feed.ingest(_assistant_final("字" * 400, model="m1", timing={"0": [0, 1000]}, turn="t3"))
    feed.ingest(_result_env(7, 100, turn="t3"))
    assert feed._c2t_by_model["m1"] == round(0.35 * 4 + 0.65 * 2.0, 10) == feed._c2t
    feed.ingest(_env(8, "turn_started", turn="t4"))
    assert feed._c2t == 2.0, "新回合起手是默认值"
    feed.stream([_ms("m1", 20000), (_start(0, TEXT0), 20001), (_text(0, "字" * 500), 20100)], turn="t4")
    feed.stream([(_text(0, "字" * 500), 20400)], turn="t4")
    assert _tps(feed)["live"] == round(500 * 1000.0 / 300 / feed._c2t_by_model["m1"], 1), "message_start 切到 m1 的桶"
