# -*- coding: utf-8 -*-
"""ZCode 事件 → 本工程信封的翻译层（src/harness/zcode_translate.py），以及它在会话里的接线。

翻译层本身不认识会话、不做 IO：喂事件、取四路输出（emit / act / stream / sub）。
夹具是真实事件流的裁剪副本（tests/fixtures/zcode/，-p 模式录下来的两段：单轮、
带子代理的混流），只去掉了翻译层不读的大字段、抽稀了连续增量，键名与形态原样。
app-server 的通道没有边界帧、没有进程级 result 行，按实跑记录的形态手工构造。

写盘：只有过真投影的用例会碰持久文件，落在本用例的沙箱（tmp_path，测试身份下钉在
工程内的 .temp）。不起进程、不联网。
"""
import contextlib
import itertools
import json
import logging
import os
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
import src.eventlog.store as ES  # noqa: E402
from src.eventlog.types import type_for_kind  # noqa: E402
from src.harness import v4feed as F  # noqa: E402
from src.harness import zcode_conn as ZC  # noqa: E402
from src.harness import zcode_proto as ZP  # noqa: E402
from src.harness import zcode_translate as Z  # noqa: E402

# 基座定位的真实实现：夹具会把它整个换成替身，要让它真拒的用例从这里取回
_REAL_RESOLVE = ZC.resolve_zcode

FIX = os.path.join(ROOT, "tests", "fixtures", "zcode")
# 工程外的原始样例（没裁剪的全量）：在这台机器上才跑，不在就跳过
RAW_DIR = "D:/AI_PROJECT/test/zcode-stage0"


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """写盘之前先证明隔离生效（被测环境自己报告临时目录与状态目录）。"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    """真投影要写的两个目录（投递序号高水位、持久日志）全钉进本用例的沙箱。"""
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


# ---------------------------------------------------------------- 取输出的辅助

def _rows(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _run(tr, rows):
    for o in rows:
        tr.feed(o)
    return tr.drain()


def _of(out, ch):
    return [pl for c, pl in out if c == ch]


def _events(out, typ=None):
    """emit 通道里合成的 CLI 帧（data）；typ 只取某一种。"""
    data = [pl["data"] for pl in _of(out, Z.CH_EMIT) if pl.get("kind") == "event"]
    return [d for d in data if typ is None or d.get("type") == typ]


def _acts(out):
    return [pl[0] for pl in _of(out, Z.CH_ACT)]


def _stream_kinds(out):
    """流式帧的骨架：[(帧类型, 块序号, 增量的键), …]。"""
    out2 = []
    for ev, _ts in _of(out, Z.CH_STREAM):
        d = ev.get("delta") or {}
        out2.append((ev["type"], ev.get("index"), (d.get("text") and "text") or
                     (d.get("thinking") and "thinking")))
    return out2


def _stream_text(out, kind):
    """流式帧里某一键（text / thinking）累加出来的全文。"""
    return "".join((ev.get("delta") or {}).get(kind, "") for ev, _ts in _of(out, Z.CH_STREAM))


# ---------------------------------------------------------------- 手工构造的 app-server 序列

class _Seq(object):
    """按实跑记录的形态造一条 app-server 的事件流：没有 start / finish 这类边界帧，
    增量按字节预算合批，排上执行时入参被省掉（inputOmitted），末尾没有进程级 result 行。"""

    def __init__(self, sid="sess_app_min", t0=1797956227576):
        self.sid, self.seq, self.t0, self.n = sid, 0, t0, 0
        self.rows = []

    def ev(self, typ, payload, turn=None, **extra):
        self.n += 1
        o = {"eventId": "ev-%s-%d" % (self.sid, self.n), "sessionId": self.sid,
             "seq": self.n, "timestamp": self.t0 + self.n * 10, "type": typ,
             "payload": payload}
        if turn:
            o["turnId"] = turn
        o.update(extra)
        self.rows.append(o)
        return o

    def turn(self, turn, text, **extra):
        p = {"turnNumber": 0, "input": text, "messageId": "msg_u_" + turn,
             "foregroundExecutionId": "runtime_command_1",
             "executionStartedAt": float(self.t0 + self.n * 10)}
        p.update(extra)
        return self.ev("turn.started", p, turn)

    def request(self, turn, model=("zhipu", "glm-5.3-flash"), iteration=0, source=Z.MAIN_TURN):
        pid, mid = model
        return self.ev("session.updated", {"baseURL": "https://example.invalid/anthropic",
                                           "maxAttempts": 11, "providerId": pid, "modelId": mid,
                                           "querySource": source, "iteration": iteration}, turn)

    def stream(self, kind, msg, turn, delta="", **extra):
        p = {"assistantMessageId": msg, "delta": delta, "done": False, "kind": kind}
        p.update(extra)
        return self.ev("model.streaming", p, turn)

    def complete(self, turn, content, msg_usage, window=1048576, **extra):
        p = {"content": content, "contextWindow": window, "querySource": Z.MAIN_TURN,
             "stopReason": "stop", "usage": msg_usage, "toolCallCount": 0}
        p.update(extra)
        return self.ev("session.updated", p, turn)


def _tool_turn():
    """一轮：思考 → 调一次 Bash → 正文「Let me run it.」→ 结果 → 第二条消息「Done!」。"""
    s = _Seq()
    s.ev("session.titleUpdated", {"previousTitle": "", "source": "first_input", "title": "run it"})
    t = "turn_app_1"
    s.turn(t, "run it")
    s.ev("session.updated", {"pendingInputId": "q1", "sourceCommandId": "q1", "messageId": "m1"}, t)
    s.ev("session.updated", {"messageCount": 9, "providerId": "zhipu",
                             "modelId": "glm-5.3-flash", "toolCount": 19, "iteration": 0}, t)
    s.request(t)
    s.stream("reasoning_delta", "msg_a", t, "The user wants ")
    s.stream("reasoning_delta", "msg_a", t, "me to run it.")
    s.stream("tool_input_start", "msg_a", t, toolCallId="call_a", toolName="Bash")
    s.stream("tool_input_delta", "msg_a", t, '{"command": "echo hi"', toolCallId="call_a")
    s.stream("tool_input_end", "msg_a", t, toolCallId="call_a")
    s.stream("tool_call", "msg_a", t, toolCallId="call_a", toolName="Bash", input={"command": "echo hi"})
    s.stream("text_delta", "msg_a", t, "Let")
    s.stream("text_delta", "msg_a", t, " me run")
    s.stream("text_delta", "msg_a", t, " it.")
    s.ev("session.updated", {"baseURL": "x", "durationMs": 691, "finishReason": "stop",
                             "querySource": Z.MAIN_TURN}, t)
    s.complete(t, "Let me run it.", {"inputTokens": 12383, "outputTokens": 12,
                                     "cacheReadTokens": 1856, "cacheWriteTokens": 0})
    s.ev("session.updated", {"readOnly": False, "toolCallId": "call_a", "toolName": "Bash",
                             "status": "tool_call_closed", "assistantMessageId": "msg_a"}, t)
    s.ev("tool.updated", {"toolCallId": "call_a", "assistantMessageId": "msg_a",
                          "toolName": "Bash", "inputOmitted": True, "inputRef": "model_stream",
                          "inputByteLength": 18, "kind": "scheduled"}, t)
    s.ev("tool.updated", {"toolCallId": "call_a", "toolName": "Bash", "startedAt": 1,
                          "kind": "started"}, t)
    s.ev("tool.updated", {"toolCallId": "call_a", "duration": 120, "kind": "result",
                          "result": {"success": True, "content": "hi"}}, t)
    s.ev("tool.updated", {"toolCallIds": ["call_a"], "successCount": 1, "errorCount": 0,
                          "kind": "batch"}, t)
    s.ev("session.updated", {"messageCount": 11, "providerId": "zhipu",
                             "modelId": "glm-5.3-flash", "toolCount": 19, "iteration": 1}, t)
    s.request(t, iteration=1)
    s.stream("reasoning_delta", "msg_b", t, "Done")
    s.stream("text_delta", "msg_b", t, "Done")
    s.stream("text_delta", "msg_b", t, "!")
    s.complete(t, "Done!", {"inputTokens": 12400, "outputTokens": 5,
                            "cacheReadTokens": 12300, "cacheWriteTokens": 0})
    s.ev("turn.completed", {"response": "Done!", "tokenCount": 12405,
                            "usage": {"source": "provider", "modelRequestCount": 2,
                                      "inputTokens": 24783, "outputTokens": 17,
                                      "totalTokens": 24800, "cacheReadTokens": 14156,
                                      "cacheWriteTokens": 0, "reasoningTokens": 0},
                            "toolCallCount": 1, "historyRoundCount": 2, "duration": 5319,
                            "resultType": "success"}, t)
    return s


# ================================================================ 真实样例

def test_single_turn_with_explicit_boundaries():
    """-p 录的单轮：回合起跑、模型状态帧、思考 + 正文的定稿、result 帧（用量四项、
    时长、首字延迟、窗口实报）；进程级 result 行不产帧。"""
    tr = Z.ZcodeTranslator()
    out = _run(tr, _rows("turn_explicit.jsonl"))
    assert _acts(out) == ["turn_start"]
    assert tr.drain() == []                              # 取过就空
    kinds = [(pl.get("kind"), (pl.get("data") or {}).get("type")) for pl in _of(out, Z.CH_EMIT)]
    assert kinds == [("event", "system"), ("event", "assistant"), ("event", "result")]
    head = _of(out, Z.CH_ACT)[0]
    assert head == ("turn_start", "userInput")
    assert tr.cur_model == "deepseek/deepseek-flash" and tr.last_ctx_window == 1000000

    assistant = _events(out, "assistant")[0]
    blocks = assistant["message"]["content"]
    assert [b["type"] for b in blocks] == ["thinking", "text"]
    assert blocks[1]["text"] == "OK"
    # 思考是增量拼出来的：与流式帧里 thinking 的全文逐字相等
    assert blocks[0]["thinking"] == _stream_text(out, "thinking")
    assert assistant["message"]["usage"] == {"input_tokens": 13122, "cache_read_input_tokens": 0,
                                             "cache_creation_input_tokens": 0, "output_tokens": 34}
    timing = _of(out, Z.CH_EMIT)[1]["timing"]
    assert sorted(timing) == ["0", "1"]                  # 键是定稿 content 的下标
    assert all(a <= b for a, b in timing.values())

    res = _events(out, "result")[0]
    assert res["is_error"] is False and res["result"] == "OK"
    assert res["duration_ms"] == 949 and res["ttft_stream_ms"] >= 0
    assert res["usage"]["output_tokens"] == 34
    assert res["modelUsage"] == {"deepseek/deepseek-flash": {"contextWindow": 1000000}}

    sk = _stream_kinds(out)
    assert sk[0] == ("message_start", None, None)
    assert (sk[1], sk[-1]) == (("content_block_start", 0, None), ("content_block_stop", 1, None))
    assert {i for t, i, _k in sk if t == "content_block_start"} == {0, 1}   # 思考 0、正文 1


def test_usage_takes_the_cache_out_of_the_total_input():
    """ZCode 的 inputTokens 已含缓存读：续接的那一轮总输入 13166、缓存读 12928。"""
    raw = os.path.join(RAW_DIR, "events_000503.jsonl")
    if not os.path.isfile(raw):
        pytest.skip("这台机器上没有未裁剪的原始样例")
    tr = Z.ZcodeTranslator()
    res = _events(_run(tr, _rows_file(raw)), "result")[0]
    assert res["usage"] == {"input_tokens": 238, "cache_read_input_tokens": 12928,
                            "cache_creation_input_tokens": 0, "output_tokens": 3}


def _rows_file(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def test_subagent_turn_keeps_the_child_stream_apart():
    """带子代理的混流：子会话的事件只进子投影、镜像事件全丢；主窗上是「派发 → 回执
    → 主链收尾 → 通知回合（带任务通知与子代理结论）」。"""
    tr = Z.ZcodeTranslator()
    rows = _rows("subagent_mixed.jsonl")
    out = _run(tr, rows)
    parent = rows[0]["sessionId"]
    assert tr.parent_sid == parent
    # 镜像事件（source 为 subagent、工具号 tool_subagent_…）一条都不许进主窗
    mirrored = [o for o in rows if (o.get("payload") or {}).get("source") == "subagent"]
    assert mirrored, "夹具里应当有镜像事件，否则这条用例是空转"
    assert not [b for d in _events(out) for b in d.get("message", {}).get("content", [])
                if isinstance(b, dict) and str(b.get("id") or b.get("tool_use_id") or "")
                .startswith("tool_subagent")]
    assert _acts(out) == ["turn_start", "subagent_started", "turn_start", "subagent_result"]
    starts = _of(out, Z.CH_ACT)
    assert starts[0] == ("turn_start", "userInput")
    assert starts[2] == ("turn_start", "backgroundResult")

    frames = [(pl.get("kind"), (pl.get("data") or {}).get("type")) for pl in _of(out, Z.CH_EMIT)]
    assert frames == [("event", "system"), ("event", "assistant"), ("event", "assistant"),
                      ("event", "user"), ("event", "assistant"), ("event", "result"),
                      ("sysnote", None), ("event", "assistant"), ("event", "result")]
    tools = [b for d in _events(out, "assistant") for b in d["message"]["content"]
             if b["type"] == "tool_use"]
    assert len(tools) == 1 and tools[0]["name"] == "Agent"
    assert tools[0]["input"]["subagent_type"] == "Explore"
    # 派发的回执：后台子代理「已派出」的那条工具结果
    ack = _events(out, "user")[0]["message"]["content"][0]
    assert ack["tool_use_id"] == tools[0]["id"] and ack["is_error"] is False
    assert "launched successfully" in ack["content"]
    results = _events(out, "result")
    assert [r["result"] for r in results] == ["The Explore agent is running and will report back shortly.",
                                              "The Explore subagent found that the current working directory is empty."]

    # 通知回合：任务通知进 sysnote（前端把它挂到回合标题上），结论从通知的 <result> 里取
    note = _of(out, Z.CH_EMIT)[6]
    assert note["kind"] == "sysnote" and "<task-notification>" in note["text"]
    agent = starts[1][1]["aid"]
    stopped = starts[3][1]
    assert stopped["ok"] is True and stopped["stopped"] is False
    assert stopped["brief"] == "The directory is empty."
    assert (stopped["tokens"], stopped["tool_n"]) == (6900, 1)
    assert stopped["tid"] == tools[0]["id"] and stopped["aid"] == agent == stopped["task_id"]
    assert starts[1][1]["bg"] is True and starts[1][1]["agent_type"] == "Explore"
    assert tr.child_agents == {"sess_subagent_" + agent: agent}

    # 子投影行：起跑的 user 行、定稿的 assistant 行（带思考与工具）、工具结果、结论行
    sub = _of(out, Z.CH_SUB)
    assert {aid for aid, _row in sub} == {agent}
    types = [row["type"] for _aid, row in sub]
    assert types == ["user", "assistant", "assistant", "user", "assistant", "result"]
    final = sub[-1][1]
    assert final["result"] == "The directory is empty." and final["is_error"] is False
    assert final["timestamp"].endswith("Z")
    assert all(row["uuid"] for _aid, row in sub)
    # 主窗的流式帧只有父会话的：三条消息各一次 message_start
    assert _stream_kinds(out).count(("message_start", None, None)) == 3


def _sub_step(stop=True):
    """子会话的一步：思考逐字流出 → 工具调用 → 「工具排上执行」早于这一步的输出完成；stop 为真
    再给定稿。父会话先来一条事件，翻译器才知道谁是父会话。"""
    p = _Seq("sess_parent")
    p.turn("tp", "go")
    s = _Seq("sess_subagent_agent_7")
    t = "ts1"
    s.turn(t, "子任务")
    s.stream("reasoning_delta", "m1", t, "想想")
    s.stream("tool_call", "m1", t, toolCallId="c1", toolName="Read", input={"file_path": "a"})
    s.ev("tool.updated", {"toolCallId": "c1", "toolName": "Read", "kind": "scheduled"}, t)
    if stop:
        s.ev("session.updated", {"content": "", "querySource": "subagent", "stopReason": "tool-calls",
                                 "usage": {"inputTokens": 1, "outputTokens": 1}}, t)
    return p, s      # 两个序列器都给出去：追加事件要接着 s 的编号，事件号才不撞；行由调用方现拼


def _sub_shapes(out):
    """子投影各行的形状：(行类型, 块类型列表——起跑的 user 行正文是字符串，原样给)。"""
    def shape(r):
        c = r["message"]["content"]
        return c if isinstance(c, str) else [b["type"] for b in c]
    return [(r["type"], shape(r)) for _aid, r in _of(out, Z.CH_SUB)]


def _sub_rows(out):
    return [r for _aid, r in _of(out, Z.CH_SUB)]


def _shapes_of(rows):
    """行形状（不带 result 行——它没有 message）。"""
    def shape(r):
        c = r["message"]["content"]
        return c if isinstance(c, str) else [b["type"] for b in c]
    return [(r["type"], shape(r)) for r in rows]


_USER_ROW = ("user", "子任务")


def test_a_subagent_tool_scheduled_before_its_text_keeps_a_key_of_its_own():
    """子会话里「排上执行早于定稿」的那一步：补发的工具行跟在正文行后面，两行的去重键要分开——
    子投影按 uuid 去重，键一样后一行就被当重复的吞掉，接着的结果行也找不到行可落。"""
    p, s = _sub_step()
    out = _run(Z.ZcodeTranslator(), p.rows + s.rows)
    assert _sub_shapes(out) == [_USER_ROW, ("assistant", ["thinking"]), ("assistant", ["tool_use"])]
    keys = [r["uuid"] for r in _sub_rows(out)]
    assert len(set(keys)) == 3, keys
    feed = F.V4Feed(epoch="e-zt", wseq_base=0)
    assert [feed.feed_jsonl_line(r) for r in _sub_rows(out)] == [True, True, True], "三行都要被子投影消费"
    assert feed.feed_jsonl_line(dict(_sub_rows(out)[2])) is False    # 对照：同一个键再喂才是重复


def test_a_subagent_tool_row_and_its_result_row_never_share_a_key():
    """结果到了、工具帧还没发（排上执行的事件丢了）：同一个结果事件里出工具行与结果行两行，键分开。"""
    p, s = _sub_step(stop=False)
    s.ev("tool.updated", {"toolCallId": "c1", "kind": "result", "result": {"content": "a"}}, "ts1")
    out = _run(Z.ZcodeTranslator(), p.rows + s.rows)
    assert _sub_shapes(out) == [_USER_ROW, ("assistant", ["tool_use"]), ("user", ["tool_result"])]
    keys = [r["uuid"] for r in _sub_rows(out)]
    assert len(set(keys)) == 3, keys
    feed = F.V4Feed(epoch="e-zt", wseq_base=0)
    assert [feed.feed_jsonl_line(r) for r in _sub_rows(out)] == [True, True, True]


def test_a_cancelled_subagent_turn_still_gets_its_held_tool_row():
    """排上执行早于定稿、回合又被取消：没有定稿事件，压着的工具帧在收口时发出去，不留结论行。"""
    p, s = _sub_step(stop=False)
    s.ev("turn.completed", {"response": "", "resultType": "cancelled"}, "ts1")
    out = _run(Z.ZcodeTranslator(), p.rows + s.rows)
    assert _sub_shapes(out) == [_USER_ROW, ("assistant", ["tool_use"])]
    assert len({r["uuid"] for r in _sub_rows(out)}) == 2


def test_a_cancelled_subagent_turn_does_not_get_a_tool_row_it_never_scheduled():
    """取消的回合不补「没排上执行」的工具（对齐主窗取消支）：补出来的会是一张没有结果事件跟随、
    永远转圈的卡，对用户是误导。压着的那一步照发（上面的用例钉）。"""
    p, s = _sub_step(stop=False)
    s.rows = [o for o in s.rows if (o.get("payload") or {}).get("kind") != "scheduled"]
    s.ev("turn.completed", {"response": "", "resultType": "cancelled"}, "ts1")
    out = _run(Z.ZcodeTranslator(), p.rows + s.rows)
    assert _sub_shapes(out) == [_USER_ROW]


def test_a_subagent_turn_that_loses_the_scheduled_event_still_gets_its_tool_row():
    """「排上执行」事件丢了（基座异常收口）：子代理收口补一行调用——与主窗 _settle 的兜底同款，
    子投影不该少一张工具卡（没排上执行的那一步不在压着补发的语义里，收口只发 ready 的会漏掉它）。
    取消的回合不补（对齐主窗取消支），所以这一条用正常收口（回话失败同款）钉。"""
    p, s = _sub_step(stop=False)
    s.rows = [o for o in s.rows if (o.get("payload") or {}).get("kind") != "scheduled"]
    s.ev("turn.completed", {"response": "", "resultType": "success"}, "ts1")
    out = _run(Z.ZcodeTranslator(), p.rows + s.rows)
    rows = [r for r in _sub_rows(out) if r["type"] != "result"]      # 正常收口带结论行，不算
    assert [(_sh[0], _sh[1]) for _sh in _shapes_of(rows)] == [_USER_ROW, ("assistant", ["tool_use"])]
    assert len({r["uuid"] for r in rows}) == 2


def test_a_subagent_turn_with_a_held_tool_and_a_lost_scheduled_one_gets_both():
    """同回合「压着的工具（scheduled 早于定稿、定稿也丢了）+ 丢 scheduled 的工具」并存：收口两段
    并成一帧发——同用一个去重键，分开发第二段会被子投影按 uuid 当重复吞掉，兜底盖不全。"""
    p, s = _sub_step(stop=False)          # 工具 c1：scheduled 过、没定稿 → 压着（ready 未发）
    s.stream("tool_call", "m1", "ts1", toolCallId="c2", toolName="Read", input={"file_path": "b"})
    s.ev("turn.completed", {"response": "", "resultType": "success"}, "ts1")
    out = _run(Z.ZcodeTranslator(), p.rows + s.rows)
    rows = [r for r in _sub_rows(out) if r["type"] != "result"]
    shapes = _shapes_of(rows)
    assert (_USER_ROW) in shapes
    assert ("assistant", ["tool_use", "tool_use"]) in shapes, shapes   # 两张工具卡都在同一帧
    keys = [r["uuid"] for r in rows]
    assert len(set(keys)) == len(rows), keys


# ================================================================ 通道入口

def test_on_event_dispatches_notifications():
    tr = Z.ZcodeTranslator("sess_p")
    s = _Seq("sess_p")
    s.turn("t1", "hi")
    rows, n = s.rows[:], 0
    for o in rows:
        tr.on_event("session/event", o)
        n += 1
    assert _acts(tr.drain()) == ["turn_start"] and n == 1
    tr.on_event("session/event", {"sessionId": "sess_p", "type": "session.titleUpdated",
                                  "payload": {"title": "x"}, "eventId": "e-t"})
    assert tr.drain() == []                         # 没有对应信封的类型：丢
    tr.on_event("state.updated", {"sessionId": "sess_p", "reason": "prompt_started"})
    tr.on_event("state.updated", {"sessionId": "sess_p", "reason": "prompt_completed"})
    tr.on_event("state.updated", {"sessionId": "sess_other", "reason": "prompt_completed"})
    tr.on_event("v4/telemetry/event", {"sessionId": "sess_p", "kind": "turn.started"})
    tr.on_event("session/lifecycle/changed", {"sessionId": "sess_p", "state": "faulted",
                                              "lastError": {"message": "boom"}})
    assert tr.drain() == [("act", ("idle", "prompt_completed")),
                          ("act", ("lifecycle", "faulted", {"message": "boom"}))]
    tr.on_event("startup/storageState", {"phase": "ready"})
    assert tr.drain() == []
    assert Z.CH_ACT == "act" and Z.CH_EMIT == "emit"


def test_a_bad_line_becomes_raw():
    tr = Z.ZcodeTranslator("sess_p")
    tr.raw_line("ZCode Built-in stale revision=52")
    assert tr.drain() == [("emit", {"kind": "raw", "text": "ZCode Built-in stale revision=52"})]


def test_the_same_event_is_translated_once():
    s = _Seq("sess_p")
    s.turn("t1", "hi")
    tr = Z.ZcodeTranslator("sess_p")
    tr.feed(s.rows[0])
    tr.feed(s.rows[0])
    assert _acts(tr.drain()) == ["turn_start"]
    assert Z.ZcodeTranslator().feed(None) is None and tr.drain() == []


# ================================================================ 回合

@pytest.mark.parametrize("payload, origin, notes", [
    ({}, "userInput", []),
    ({"inputSource": "background_task"}, "backgroundResult", ["<task-notification>x"]),
    ({"inputSource": "subagent"}, "backgroundResult", ["<task-notification>x"]),
    # 只带可见性、内容也不是任务通知：那是用户亲手发的维护命令，不是合成的输入
    ({"inputVisibility": "model-only"}, "userInput", []),
    ({"backgroundSource": "bash"}, "backgroundResult", ["<task-notification>x"]),
    ({"originMeta": {"backgroundSource": "subagent"}}, "backgroundResult", ["<task-notification>x"]),
])
def test_turn_origin_is_read_from_the_event(payload, origin, notes):
    tr = Z.ZcodeTranslator("sess_p")
    s = _Seq("sess_p")
    s.turn("t1", "<task-notification>x", **payload)
    out = _run(tr, s.rows)
    assert _acts(out) == ["turn_start"]
    # 用户亲手发的回合不回显：发送路径已经画过气泡
    assert [pl["text"] for pl in _of(out, Z.CH_EMIT) if pl["kind"] == "sysnote"] == notes
    assert not [pl for pl in _of(out, Z.CH_EMIT) if pl["kind"] == "user_echo"]


def test_a_maintenance_command_the_user_typed_is_not_echoed_as_a_system_note():
    """用户亲手发的 /compact：基座的起跑事件只带 inputVisibility=model-only（这条输入不进模型可见的
    消息），没有来源标记。发送路径已经画过气泡，这里不回显、来源照实记用户——原先按「合成的输入」
    处理，界面上多一条系统行「/compact」，回合头也记成后台叫醒的。"""
    s = _Seq("sess_p")
    s.ev("turn.started", {"turnNumber": 2, "input": "/compact", "inputVisibility": "model-only"}, "t1")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    assert _of(out, Z.CH_ACT) == [("turn_start", "userInput")]
    assert _of(out, Z.CH_EMIT) == []


def test_a_turn_without_a_source_marker_whose_input_is_a_task_notification_is_synthetic():
    """没带来源标记、可内容本身就是任务通知的回合：照旧当合成的——通知记下（子代理的结论靠它带）、
    回显成系统行、来源记后台叫醒。"""
    note = ("<task-notification>\n<task-id>agent_1</task-id>\n<status>completed</status>\n"
            "<result>查完了</result>\n</task-notification>")
    tr = Z.ZcodeTranslator("sess_p")
    s = _Seq("sess_p")
    s.turn("t1", note, inputVisibility="model-only")
    out = _run(tr, s.rows)
    assert _of(out, Z.CH_ACT) == [("turn_start", "backgroundResult")]
    assert [pl["text"] for pl in _of(out, Z.CH_EMIT)] == [note.strip()]
    assert tr.notifs == {"agent_1": {"status": "completed", "result": "查完了", "tokens": 0, "tool_uses": 0}}


def test_a_control_turn_never_opens_a_turn():
    tr = Z.ZcodeTranslator("sess_p")
    s = _Seq("sess_p")
    s.turn("t_ctl", "/model x", executionKind="controlOnly")
    s.ev("turn.completed", {"response": "", "resultType": "success"}, "t_ctl")
    assert tr.drain() == []


def test_two_control_turns_crossing_each_other_are_both_dropped():
    """两个控制轮交错（前一个还没收、后一个又起）：各自的终态都丢。只记最后一个的话，
    前一个的终态会被当成普通回合——凭空多一帧 result、或者把会话收口。"""
    tr = Z.ZcodeTranslator("sess_p")
    s = _Seq("sess_p")
    rows = [s.turn("c1", "/model x", executionKind="controlOnly"),
            s.turn("c2", "/effort max", executionKind="controlOnly"),
            s.ev("turn.completed", {"response": "", "resultType": "success", "duration": 1}, "c1"),
            s.ev("turn.failed", {"error": {"message": "切换失败"}}, "c2")]
    assert _run(tr, rows) == []
    assert tr.ctrl_turns == set()                     # 两个都认下并摘掉了，不在集合里留着
    out = _run(tr, [s.turn("t1", "hi")])              # 之后的普通回合照常
    assert _acts(out) == ["turn_start"]


def test_first_token_time_is_not_reported_without_a_turn_start():
    """没见到 turn.started 就来了片段：没有起点，首字延迟不写（拿纪元当起点是个天文数字）。"""
    s = _Seq("sess_app_min")
    s.stream("text_delta", "m1", "t1", "早")
    s.ev("turn.completed", {"response": "早", "resultType": "success", "duration": 9}, "t1")
    (res,) = _events(_run(Z.ZcodeTranslator("sess_app_min"), s.rows), "result")
    assert "ttft_stream_ms" not in res
    # 对照：见过起跑的那个回合是有的，而且是个说得通的数
    p = _Seq("sess_app_min")
    p.turn("t1", "hi")
    p.stream("text_delta", "m1", "t1", "你")
    p.ev("turn.completed", {"response": "你好", "resultType": "success", "duration": 9}, "t1")
    (good,) = _events(_run(Z.ZcodeTranslator("sess_app_min"), p.rows), "result")
    assert 0 <= good["ttft_stream_ms"] < 60_000, good


def test_a_cancelled_turn_stops_without_a_result_frame():
    s = _Seq("sess_p")
    s.turn("t1", "hi")
    s.request("t1")
    s.stream("text_delta", "m", "t1", "hel")
    s.ev("turn.completed", {"response": "", "tokenCount": 0, "toolCallCount": 0,
                            "historyRoundCount": 1, "duration": 1467,
                            "resultType": "cancelled"}, "t1")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    assert out[-1] == ("act", ("turn_stopped",))
    assert _events(out, "result") == []


@pytest.mark.parametrize("result_type", ["error_max_turns", "error_max_budget",
                                         "error_during_execution", "error_max_tool_calls"])
def test_an_error_turn_ends_as_failure(result_type):
    s = _Seq("sess_p")
    s.turn("t1", "hi")
    s.request("t1")
    s.stream("text_delta", "m", "t1", "half")
    s.ev("turn.completed", {"response": "", "usage": {"inputTokens": 9, "outputTokens": 1,
                                                     "cacheReadTokens": 0, "cacheWriteTokens": 0},
                            "duration": 20, "resultType": result_type}, "t1")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    # 没等到定稿的片段就地定稿；收尾走动作通道——发 turn_complete 会把出错的回合头翻成成功
    assert _events(out, "assistant")[0]["message"]["content"][0]["text"] == "half"
    assert _events(out, "result") == []
    name, brief, res = _of(out, Z.CH_ACT)[-1]
    assert name == "turn_failed" and res["is_error"] is True
    # 出错的回合多半没有回应文本：原因写在 resultType 上，收尾事件带上它
    assert res["result"] == brief == "回合未正常结束（%s）" % result_type
    assert res["duration_ms"] == 20
    assert res["usage"]["input_tokens"] == 9


def test_turn_failed_carries_the_reason():
    s = _Seq("sess_p")
    s.turn("t1", "hi")
    s.request("t1")
    s.ev("turn.failed", {"error": {"type": "unknown_error", "code": "invalid_model_request",
                                   "message": "Reasoning level is required for zhipu/glm-5.3-flash",
                                   "detail": "Model creation failed"},
                         "turnPhase": "model_creation"}, "t1")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    assert _acts(out) == ["turn_start", "turn_failed"]
    name, brief, res = _of(out, Z.CH_ACT)[-1]
    assert brief == "Reasoning level is required for zhipu/glm-5.3-flash"
    # 一个片段都没流出来：没有首字延迟；还没请求成功过：没有窗口实报
    assert res == {"type": "result", "is_error": True, "result": brief,
                   "duration_ms": res["duration_ms"]}
    assert res["duration_ms"] >= 0


def test_late_events_of_an_old_turn_do_not_touch_the_new_one():
    s = _Seq("sess_p")
    s.turn("t_old", "one")
    s.turn("t_new", "two")
    s.stream("text_delta", "m_new", "t_new", "new")
    s.stream("text_delta", "m_old", "t_old", "old")           # 旧回合迟到的片段
    s.ev("turn.completed", {"response": "one", "resultType": "success"}, "t_old")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    assert _acts(out) == ["turn_start", "turn_start"]          # 旧回合的终态不收新回合
    assert _stream_text(out, "text") == "new"
    assert _events(out, "result") == []


# ================================================================ 流式切块与定稿

def test_app_server_stream_is_cut_without_boundaries():
    """没有边界帧的通道：换了消息号另起一条消息；思考与正文互换是换块；工具入参一来
    文本块就到头，之后再来正文另起一块。"""
    out = _run(Z.ZcodeTranslator(), _tool_turn().rows)
    sk = _stream_kinds(out)
    assert sk[0] == ("message_start", None, None)
    blocks = [(t, i) for t, i, _k in sk if t == "content_block_start"]
    # 第一条消息：思考 0、工具（不投流式帧）占 1、正文 2；第二条消息从 0 重新编号
    assert blocks == [("content_block_start", 0), ("content_block_start", 2),
                      ("content_block_start", 0), ("content_block_start", 1)]
    assert sk.count(("message_start", None, None)) == 2
    assert _stream_text(out, "thinking") == "The user wants me to run it.Done"
    assert _stream_text(out, "text") == "Let me run it.Done!"
    deltas = [(i, k) for t, i, k in sk if t == "content_block_delta"]
    assert deltas == [(0, "thinking"), (0, "thinking"), (2, "text"), (2, "text"), (2, "text"),
                      (0, "thinking"), (1, "text"), (1, "text")]


def test_finalized_text_comes_from_the_complete_event():
    """正文只有一块时以定稿给的全文为准；思考用增量拼；块序 = 片段流出来的顺序。"""
    out = _run(Z.ZcodeTranslator(), _tool_turn().rows)
    a, b, c = _events(out, "assistant")
    assert [x["type"] for x in a["message"]["content"]] == ["thinking", "text"]
    assert a["message"]["content"][0]["thinking"] == "The user wants me to run it."
    assert a["message"]["content"][1]["text"] == "Let me run it."
    assert a["message"]["model"] == "zhipu/glm-5.3-flash"
    assert a["message"]["usage"] == {"input_tokens": 10527, "cache_read_input_tokens": 1856,
                                     "cache_creation_input_tokens": 0, "output_tokens": 12}
    # 第二条消息（只有正文 + 思考）
    assert [x["type"] for x in c["message"]["content"]] == ["thinking", "text"]
    assert c["message"]["content"][1]["text"] == "Done!"
    # 中间那一帧是工具调用：tool_use 只出现在它里面，正文帧再带一次就建出第二张工具卡
    assert [x["type"] for x in b["message"]["content"]] == ["tool_use"]
    assert not any(bb["type"] == "tool_use" for d in (a, c) for bb in d["message"]["content"])
    # timing 的键是定稿 content 的下标，不是流式的块序号（中间隔着不投流式帧的工具块）
    t0 = _of(out, Z.CH_EMIT)[1]["timing"]
    assert sorted(t0) == ["0", "1"] and t0["1"][0] > t0["0"][0]


def test_two_text_blocks_stay_two_blocks():
    """同一条消息里工具前后各一段正文：定稿是两个 text 块，各认各的流式行。"""
    s = _Seq("sess_p")
    s.turn("t", "go")
    s.request("t")
    s.stream("text_delta", "m", "t", "before")
    s.stream("tool_call", "m", "t", toolCallId="c1", toolName="Bash", input={})
    s.stream("text_delta", "m", "t", "after")
    s.complete("t", "beforeafter", {"inputTokens": 5, "outputTokens": 2})
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    content = _events(out, "assistant")[0]["message"]["content"]
    # 两块正文：全文交给第一块会与流式行对不上，所以按块累加
    assert [x["text"] for x in content] == ["before", "after"]
    assert [i for t, i, _k in _stream_kinds(out) if t == "content_block_start"] == [0, 2]


def test_a_step_that_only_calls_tools_still_carries_its_usage():
    """思考关着、只给了工具调用的一步：定稿的正文是空的，也没有思考片段，这一步不出正文帧。
    用量挂在它的工具帧上带出去，下游的上下文读数才不会等到下一步出了正文才跟上。有正文
    的那一步照旧：正文帧带，同一步后面的工具帧不带（带了就是同一次请求记两遍）。"""
    s = _Seq("sess_p")
    t = "t1"
    s.turn(t, "go")
    s.request(t)
    s.stream("tool_call", "m1", t, toolCallId="c1", toolName="Bash", input={"command": "ls"})
    s.complete(t, "", {"inputTokens": 300, "outputTokens": 5}, stopReason="tool-calls", toolCallCount=1)
    s.ev("tool.updated", {"toolCallId": "c1", "assistantMessageId": "m1", "toolName": "Bash",
                          "inputOmitted": True, "inputRef": "model_stream", "kind": "scheduled"}, t)
    s.request(t, iteration=1)
    s.stream("text_delta", "m2", t, "查到了")
    s.stream("tool_call", "m2", t, toolCallId="c2", toolName="Read", input={})
    s.complete(t, "查到了", {"inputTokens": 400, "outputTokens": 9}, stopReason="tool-calls", toolCallCount=1)
    s.ev("tool.updated", {"toolCallId": "c2", "assistantMessageId": "m2", "toolName": "Read",
                          "inputOmitted": True, "inputRef": "model_stream", "kind": "scheduled"}, t)
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    frames = _events(out, "assistant")
    assert [[b["type"] for b in f["message"]["content"]] for f in frames] == \
        [["tool_use"], ["text"], ["tool_use"]]
    assert frames[0]["message"]["usage"] == {"input_tokens": 300, "cache_read_input_tokens": 0,
                                              "cache_creation_input_tokens": 0, "output_tokens": 5}
    assert frames[1]["message"]["usage"]["input_tokens"] == 400
    assert "usage" not in frames[2]["message"]        # 同一步的正文帧已经带过了


def test_a_message_with_no_streamed_piece_falls_back_to_the_whole_text():
    s = _Seq("sess_p")
    s.turn("t", "hi")
    s.request("t")
    s.complete("t", "Hello there", {"inputTokens": 5, "outputTokens": 2})
    s.ev("turn.completed", {"response": "Hello there", "resultType": "success"}, "t")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    msg = _events(out, "assistant")[0]["message"]
    assert msg["content"] == [{"type": "text", "text": "Hello there"}]
    assert _of(out, Z.CH_STREAM) == []


def test_blank_and_foreign_pieces_are_dropped():
    """整块空白的不落行；标题生成的完成事件不进主窗。"""
    s = _Seq("sess_p")
    s.turn("t", "hi")
    s.request("t")
    s.stream("text_delta", "m", "t", "  \n ")
    s.ev("session.updated", {"content": "A title", "querySource": "session_title",
                             "stopReason": "stop", "usage": {"inputTokens": 1},
                             "toolCallCount": 0}, "t")
    s.complete("t", "", {"inputTokens": 7, "outputTokens": 1}, toolCallCount=0)
    s.ev("turn.completed", {"response": "", "resultType": "success"}, "t")
    tr = Z.ZcodeTranslator("sess_p")
    out = _run(tr, s.rows)
    assert _events(out, "assistant") == []                # 空白的不落行，标题文本没被当成正文
    # 标题生成那次请求的用量不顶掉主循环的
    assert tr.last_usage == {"inputTokens": 7, "outputTokens": 1}


def test_explicit_and_inferred_boundaries_cut_the_same_blocks():
    """带边界帧的通道与不带的，切出来的块与定稿一样。"""
    s = _Seq("sess_p")
    s.turn("t", "go")
    s.request("t")
    s.stream("start", "m", "t")
    s.stream("reasoning_start", "m", "t")
    s.stream("reasoning_delta", "m", "t", "think ")
    s.stream("reasoning_delta", "m", "t", "more")
    s.stream("reasoning_end", "m", "t")
    s.stream("text_start", "m", "t")
    s.stream("text_delta", "m", "t", "Hel")
    s.stream("text_delta", "m", "t", "lo")
    s.stream("text_end", "m", "t")
    s.stream("finish", "m", "t", done=True)
    s.complete("t", "Hello", {"inputTokens": 3, "outputTokens": 2})
    s.ev("turn.completed", {"response": "Hello", "resultType": "success"}, "t")
    edges = {"start", "reasoning_start", "reasoning_end", "text_start", "text_end", "finish"}
    with_edges = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    no_edges = _run(Z.ZcodeTranslator("sess_p"),
                    [o for o in s.rows if (o["payload"].get("kind") if o["type"] == "model.streaming" else None) not in edges])
    content = _events(with_edges, "assistant")[0]["message"]["content"]
    assert content == _events(no_edges, "assistant")[0]["message"]["content"] == [
        {"type": "thinking", "thinking": "think more"}, {"type": "text", "text": "Hello"}]
    assert [(i, k) for t, i, k in _stream_kinds(with_edges) if t == "content_block_delta"] == \
           [(i, k) for t, i, k in _stream_kinds(no_edges) if t == "content_block_delta"] == \
           [(0, "thinking"), (0, "thinking"), (1, "text"), (1, "text")]


# ================================================================ 工具

def test_the_tool_frame_waits_for_scheduling_and_takes_input_from_tool_call():
    """排上执行时入参被省掉（已经在 tool_call 给过）：用缓存的那份。调用帧只发一次。"""
    s = _tool_turn()
    out = _run(Z.ZcodeTranslator(), s.rows)
    tool = [b for d in _events(out, "assistant") for b in d["message"]["content"]
            if b["type"] == "tool_use"]
    assert tool == [{"type": "tool_use", "id": "call_a", "name": "Bash",
                     "input": {"command": "echo hi"}}]
    result = _events(out, "user")[0]["message"]["content"][0]
    assert result == {"type": "tool_result", "tool_use_id": "call_a", "content": "hi",
                      "is_error": False}
    # 调用帧先于结果帧：投影靠它建行，结果到了才有行可落
    order = [("assistant" if b["type"] == "tool_use" else "user")
             for d in _events(out) for b in d.get("message", {}).get("content", [])
             if b["type"] in ("tool_use", "tool_result")]
    assert order == ["assistant", "user"]


def test_tool_input_without_a_tool_call_is_joined_from_its_pieces():
    s = _Seq("sess_p")
    s.turn("t", "go")
    s.request("t")
    s.stream("tool_input_start", "m", "t", toolCallId="c1", toolName="Bash")
    s.stream("tool_input_delta", "m", "t", '{"command": "ls', toolCallId="c1")
    s.stream("tool_input_delta", "m", "t", ' -la"}', toolCallId="c1")
    s.stream("tool_input_end", "m", "t", toolCallId="c1")
    s.complete("t", "", {"inputTokens": 3, "outputTokens": 1}, toolCallCount=1, stopReason="tool-calls")
    s.ev("tool.updated", {"toolCallId": "c1", "toolName": "Bash", "kind": "scheduled"}, "t")
    s.ev("tool.updated", {"toolCallId": "c1", "kind": "error", "error": {"message": "boom"}}, "t")
    s.ev("turn.completed", {"response": "", "resultType": "success"}, "t")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    tool = [b for d in _events(out, "assistant") for b in d["message"]["content"]]
    assert tool == [{"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": "ls -la"}}]
    got = _events(out, "user")[0]["message"]["content"][0]
    assert got["is_error"] is True and got["content"] == "boom"


def test_a_result_arriving_before_its_call_frame_gets_the_frame_first():
    s = _Seq("sess_p")
    s.turn("t", "go")
    s.request("t")
    s.stream("tool_call", "m", "t", toolCallId="c1", toolName="Bash", input={"command": "ls"})
    s.complete("t", "", {"inputTokens": 3, "outputTokens": 1}, toolCallCount=1)
    s.ev("tool.updated", {"toolCallId": "c1", "kind": "result",
                          "result": {"success": True, "content": "a"}}, "t")   # 没见到 scheduled
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    seq = [(d["type"], d["message"]["content"][0]["type"])
           for d in _events(out) if d["type"] in ("assistant", "user")]
    assert seq == [("assistant", "tool_use"), ("user", "tool_result")]


def _scheduled_first():
    """一轮：正文逐字流出 → 工具调用 → 「工具排上执行」早于这一步的输出完成 → 定稿 → 结果。"""
    s = _Seq("sched_first")
    t = "t1"
    s.turn(t, "go")
    s.request(t)
    s.stream("text_delta", "m1", t, "先看")
    s.stream("text_delta", "m1", t, "一下")
    s.stream("tool_call", "m1", t, toolCallId="c1", toolName="Read", input={"file_path": "a"})
    s.ev("tool.updated", {"toolCallId": "c1", "assistantMessageId": "m1", "toolName": "Read",
                          "inputOmitted": True, "inputRef": "model_stream", "kind": "scheduled"}, t)
    s.complete(t, "先看一下", {"inputTokens": 10, "outputTokens": 3},
               stopReason="tool-calls", toolCallCount=1)
    s.ev("tool.updated", {"toolCallId": "c1", "kind": "result",
                          "result": {"success": True, "content": "ok"}}, t)
    s.ev("turn.completed", {"response": "", "resultType": "success"}, t)
    return s


def _assistant_shapes(out):
    return [[b["type"] for b in f["message"]["content"]] for f in _events(out, "assistant")]


def _call_and_result_order(out):
    """调用帧与结果帧的先后（投影靠调用帧建行，结果到了才有行可落）。"""
    return [("assistant" if b["type"] == "tool_use" else "user")
            for d in _events(out) for b in d.get("message", {}).get("content", [])
            if b["type"] in ("tool_use", "tool_result")]


def test_a_tool_scheduled_before_the_text_is_finalized_is_sent_after_the_text_frame():
    """基座的「工具排上执行」可能早于这一步的输出完成（事件日志里两种顺序都有）。这一步的
    思考 / 正文逐字流出过、定稿帧还没发时，工具帧压到正文帧之后再发：日志里两帧的顺序稳定成
    「正文在前、工具在后」，重放出来的行序才与实时逐字看到的一样（用户实锤「在流式过程中，
    总出现重复」——投影那一侧按帧序认领流式行，见 test_v4stream）。用量随正文帧走，同一步的
    工具帧不再带。"""
    out = _run(Z.ZcodeTranslator("sched_first"), _scheduled_first().rows)
    assert _assistant_shapes(out) == [["text"], ["tool_use"]]
    frames = _events(out, "assistant")
    assert "usage" in frames[0]["message"] and "usage" not in frames[1]["message"]
    assert _call_and_result_order(out) == ["assistant", "user"]
    # 定稿一到工具帧就跟着出去了，不等工具结果——工具执行期间界面上才有那一行可看
    before_result = _scheduled_first().rows[:-2]        # 去掉结果事件与回合终态
    assert _assistant_shapes(_run(Z.ZcodeTranslator("sched_first"), before_result)) == [
        ["text"], ["tool_use"]]


def test_live_and_replay_agree_when_the_tool_is_scheduled_first(box):
    """实时逐字看完的投影与只重放定稿帧的投影一样：正文一行在工具行前——实时那份不重复，
    重放那份行序不错。"""
    out = _run(Z.ZcodeTranslator("sched_first"), _scheduled_first().rows)
    live = _project(out)
    replayed = _project([pair for pair in out if pair[0] != Z.CH_STREAM])
    shape = lambda f: [(r["kind"], r.get("text") or r.get("tool") or "") for r in f.snap["rows"]]
    assert shape(live) == shape(replayed) == [
        ("turn_header", ""), ("assistant_text", "先看一下"), ("tool_call", "Read")]
    assert all(not r.get("streaming") for r in live.snap["rows"])
    assert live.snap["rows"][2]["status"] == replayed.snap["rows"][2]["status"] == "success"


def test_a_held_tool_frame_is_still_sent_on_every_other_path():
    """压着的工具帧不会丢：结果先到时补在结果前；定稿事件不来、回合一收口就地定稿后发；
    下一条消息开始时上一条就地定稿后发。"""
    def held(sid):
        s = _Seq(sid)
        t = "t1"
        s.turn(t, "go")
        s.request(t)
        s.stream("text_delta", "m1", t, "想着")
        s.stream("tool_call", "m1", t, toolCallId="c1", toolName="Bash", input={"command": "ls"})
        s.ev("tool.updated", {"toolCallId": "c1", "toolName": "Bash", "kind": "scheduled"}, t)
        return s, t

    # 结果先到、定稿还没来：调用帧补在结果帧之前
    s, t = held("held_result")
    s.ev("tool.updated", {"toolCallId": "c1", "kind": "result", "result": {"content": "ok"}}, t)
    out = _run(Z.ZcodeTranslator("held_result"), s.rows)
    assert _assistant_shapes(out) == [["tool_use"]]   # 定稿还没来：只有工具帧，没有正文帧
    assert _call_and_result_order(out) == ["assistant", "user"]
    # 定稿事件不来、回合一收口：流出来的正文就地定稿，工具帧跟在后面
    s, t = held("held_settle")
    s.ev("turn.completed", {"response": "", "resultType": "success"}, t)
    assert _assistant_shapes(_run(Z.ZcodeTranslator("held_settle"), s.rows)) == [["text"], ["tool_use"]]
    # 下一条消息开始：上一条就地定稿，工具帧跟在后面、新消息的流式帧之前
    s, t = held("held_next")
    s.request(t, iteration=1)
    s.stream("text_delta", "m2", t, "接着")
    s.complete(t, "接着", {"inputTokens": 20, "outputTokens": 2})
    out = _run(Z.ZcodeTranslator("held_next"), s.rows)
    assert _assistant_shapes(out) == [["text"], ["tool_use"], ["text"]]
    starts = [i for i, (ch, pl) in enumerate(out)
              if ch == Z.CH_STREAM and pl[0].get("type") == "message_start"]
    tool_at = [i for i, (ch, pl) in enumerate(out)
               if ch == Z.CH_EMIT and any(b["type"] == "tool_use"
                                          for b in pl.get("data", {}).get("message", {}).get("content", []))]
    assert len(starts) == 2 and len(tool_at) == 1 and starts[0] < tool_at[0] < starts[1]


def test_a_step_with_only_a_tool_still_sends_its_frame_on_scheduling():
    """对照：只给了工具调用的一步（没有思考 / 正文片段）没有正文帧可等，排上执行就发。"""
    s = _Seq("tool_only")
    t = "t1"
    s.turn(t, "go")
    s.request(t)
    s.stream("tool_call", "m1", t, toolCallId="c1", toolName="Bash", input={"command": "ls"})
    s.ev("tool.updated", {"toolCallId": "c1", "toolName": "Bash", "kind": "scheduled"}, t)
    out = _run(Z.ZcodeTranslator("tool_only"), s.rows)
    assert _assistant_shapes(out) == [["tool_use"]]
    assert "usage" not in _events(out, "assistant")[0]["message"]   # 定稿还没来，没有用量可带


def test_only_the_scheduled_tools_go_out_with_the_finalized_text():
    """同一条消息里两个工具调用、定稿时只有一个排上执行：随定稿补发的只有排上执行过的那个——
    另一个的入参还没拼齐（入参是排上执行那一刻才补全的），照旧等它自己的排上执行再发。"""
    s = _Seq("two_tools")
    t = "t1"
    s.turn(t, "go")
    s.request(t)
    s.stream("text_delta", "m1", t, "先看")
    s.stream("tool_input_start", "m1", t, toolCallId="c1", toolName="Bash")
    s.stream("tool_input_delta", "m1", t, '{"command": "ls"}', toolCallId="c1")
    s.stream("tool_input_end", "m1", t, toolCallId="c1")
    s.stream("tool_input_start", "m1", t, toolCallId="c2", toolName="Read")
    s.ev("tool.updated", {"toolCallId": "c1", "toolName": "Bash", "kind": "scheduled"}, t)
    s.complete(t, "先看", {"inputTokens": 10, "outputTokens": 3},
               stopReason="tool-calls", toolCallCount=2)
    out = _run(Z.ZcodeTranslator("two_tools"), s.rows)
    assert _assistant_shapes(out) == [["text"], ["tool_use"]]
    assert _events(out, "assistant")[1]["message"]["content"][0]["id"] == "c1"
    s.ev("tool.updated", {"toolCallId": "c2", "toolName": "Read", "kind": "scheduled",
                          "input": {"file_path": "a"}}, t)
    tools = [b for f in _events(_run(Z.ZcodeTranslator("two_tools"), s.rows), "assistant")
             for b in f["message"]["content"] if b["type"] == "tool_use"]
    assert [(b["id"], b["input"]) for b in tools] == [("c1", {"command": "ls"}), ("c2", {"file_path": "a"})]


def test_a_result_beating_the_finalized_text_still_gets_its_tool_row_first():
    """结果比定稿还先到（只读工具执行得快，实测约一成的步骤是这样）：压着的工具帧补在结果帧
    之前，仍排在正文帧前面——日志是这种顺序时重放出来工具行在说明文字前，内容不缺不重。
    之后的定稿只发正文帧，工具帧不发第二次。要改这个行序得动用量的归属，另立一项。"""
    s = _scheduled_first()
    rows = s.rows[:6] + [s.rows[7], s.rows[6], s.rows[8]]       # 结果事件挪到定稿之前
    out = _run(Z.ZcodeTranslator("sched_first"), rows)
    assert _assistant_shapes(out) == [["tool_use"], ["text"]]
    assert _call_and_result_order(out) == ["assistant", "user"]
    tools = [b for f in _events(out, "assistant") for b in f["message"]["content"]
             if b["type"] == "tool_use"]
    assert len(tools) == 1 and tools[0]["id"] == "c1"
    frames = _events(out, "assistant")
    assert "usage" not in frames[0]["message"] and "usage" in frames[1]["message"]


def test_a_cancelled_turn_still_gets_its_held_tool_row():
    """排上执行早于定稿、回合又被取消：没有定稿事件，压着的工具帧在收口时发出去；逐字流出来的
    正文不发定稿帧（留给回合收口封口），也不留 result 帧。"""
    s = _Seq("held_cancel")
    t = "t1"
    s.turn(t, "go")
    s.request(t)
    s.stream("text_delta", "m1", t, "想着")
    s.stream("tool_call", "m1", t, toolCallId="c1", toolName="Read", input={"file_path": "a"})
    s.ev("tool.updated", {"toolCallId": "c1", "toolName": "Read", "kind": "scheduled"}, t)
    s.ev("turn.completed", {"response": "", "resultType": "cancelled"}, t)
    out = _run(Z.ZcodeTranslator("held_cancel"), s.rows)
    assert _assistant_shapes(out) == [["tool_use"]]
    assert _acts(out) == ["turn_start", "turn_stopped"]
    assert _events(out, "result") == []


def test_a_denied_permission_closes_the_tool_as_an_error():
    s = _Seq("sess_p")
    s.turn("t", "go")
    s.request("t")
    s.stream("tool_call", "m", "t", toolCallId="c1", toolName="Write", input={"file_path": "x"})
    s.ev("permission.requested", {"requestId": "perm_1", "toolCallId": "c1", "decision": None}, "t")
    s.ev("permission.resolved", {"requestId": "perm_1", "toolCallId": "c1", "decision": "deny",
                                 "reason": "The user doesn't want this"}, "t")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    got = _events(out, "user")[0]["message"]["content"][0]
    assert got["is_error"] is True
    assert got["content"] == "Permission denied: The user doesn't want this"


# ================================================================ session.updated 的分派

def test_the_model_is_announced_once_and_a_switch_draws_a_line():
    s = _Seq("sess_p")
    s.turn("t", "hi")
    s.request("t")                                     # 模型请求：头一次见到这个模型
    s.request("t", iteration=1)                        # 同一个模型不再报
    s.request("t", model=("deepseek", "deepseek-v4-pro"), iteration=2)   # 换了
    s.ev("session.updated", {"modelSelection": {"providerId": "kimi", "modelId": "k2"},
                             "previousModelSelection": {"providerId": "deepseek", "modelId": "x"},
                             "contextWindow": 262144}, "t")
    tr = Z.ZcodeTranslator("sess_p")
    out = _run(tr, s.rows)
    frames = [(pl["kind"], pl.get("text") or (pl.get("data") or {}).get("message", {}).get("model"))
              for pl in _of(out, Z.CH_EMIT)]
    assert frames == [("event", "zhipu/glm-5.3-flash"),
                      ("event", "deepseek/deepseek-v4-pro"), ("event", "kimi/k2"),
                      ("model_switched", "deepseek/deepseek-v4-pro → kimi/k2")]
    assert tr.cur_model == "kimi/k2" and tr.last_ctx_window == 262144
    # 这几家的供应方标识不是本工程建的 provider：名字原样，不当作前缀剥掉
    assert Z.bare_model("kimi/k2") == "kimi/k2" and Z.bare_model("zhipu/glm-5.3-flash") == "zhipu/glm-5.3-flash"


def test_the_model_handed_out_is_the_model_name_not_the_provider_ref():
    """基座把模型记成「供应方/模型名」，供应方是本工程为 ZCode 建的 provider（fc-<方案的标签>）——
    内部记号，用户没给它起过名字。给界面的只有模型名本身：状态帧行上的 model、换模型的分割线、
    定稿帧行上的 model、result 帧 modelUsage 的键、子代理行的 model 都是；事件里不留供应方标识。"""
    s = _Seq("sess_m")
    t = "turn_m"
    s.turn(t, "hi")
    s.request(t, model=("fc-90fd8f044d", "glm-5.3-flash"))
    s.stream("text_delta", "msg_m", t, "你好")
    s.complete(t, "你好", {"inputTokens": 1200, "outputTokens": 3})
    s.ev("turn.completed", {"resultType": "success", "response": "你好", "duration": 5,
                            "usage": {"inputTokens": 1200, "outputTokens": 3}}, t)
    s.turn(t + "b", "再来")
    s.ev("session.updated", {"modelSelection": {"providerId": "fc-90fd8f044d", "modelId": "glm-5.4"},
                             "previousModelSelection": {"providerId": "fc-90fd8f044d",
                                                        "modelId": "glm-5.3-flash"},
                             "contextWindow": 1000000}, t + "b")
    tr = Z.ZcodeTranslator("sess_m")
    out = _run(tr, s.rows)
    assert [(d["message"] or {}).get("model") for d in _events(out, "system")] == ["glm-5.3-flash", "glm-5.4"]
    assert {(d["message"] or {}).get("model") for d in _events(out, "assistant")} == {"glm-5.3-flash"}
    res = _events(out, "result")[0]
    assert list(res["modelUsage"]) == ["glm-5.3-flash"]
    assert res["modelUsage"]["glm-5.3-flash"]["contextWindow"] == 1048576
    lines = [pl["text"] for pl in _of(out, Z.CH_EMIT) if pl.get("kind") == "model_switched"]
    assert lines == ["glm-5.3-flash → glm-5.4"]
    assert "fc-90fd8f044d" not in json.dumps(_of(out, Z.CH_EMIT) + _of(out, Z.CH_SUB), ensure_ascii=False)
    assert tr.cur_model == "glm-5.4"


def test_a_subagent_row_carries_the_model_name_only():
    """子会话流里的模型请求：子代理行上的 model 是模型名本身（子代理窗格头上与卡上都照它显示）。"""
    tr = Z.ZcodeTranslator("sess_p")
    feed = tr.feed
    feed({"eventId": "e1", "sessionId": "sess_subagent_agent_7", "seq": 1, "timestamp": 1,
          "type": "session.updated",
          "payload": {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3-flash", "querySource": "subagent"}})
    feed({"eventId": "e2", "sessionId": "sess_subagent_agent_7", "seq": 2, "timestamp": 2,
          "type": "session.updated",
          "payload": {"stopReason": "stop", "content": "查完了", "querySource": "subagent",
                      "usage": {"inputTokens": 10, "outputTokens": 2}}})
    rows = [row for _aid, row in _of(tr.drain(), Z.CH_SUB)]
    assert [(r.get("type"), (r.get("message") or {}).get("model")) for r in rows] == [("assistant", "glm-5.3-flash")]


def test_usage_formula_and_missing_values():
    assert Z.snake_usage({"inputTokens": 13166, "cacheReadTokens": 12928, "cacheWriteTokens": 2,
                          "outputTokens": 3}) == {"input_tokens": 236, "cache_read_input_tokens": 12928,
                                                 "cache_creation_input_tokens": 2, "output_tokens": 3}
    assert Z.snake_usage({"inputTokens": 5, "cacheReadTokens": 9})["input_tokens"] == 0   # 不许成负数
    assert Z.snake_usage({"inputTokens": 0, "cacheReadTokens": 0, "cacheWriteTokens": 0,
                          "outputTokens": 0}) is None
    assert Z.snake_usage({"inputTokens": "abc"}) is None
    assert Z.snake_usage(None) is None and Z.snake_usage("x") is None


def test_compaction_is_one_line_per_compaction():
    def run(payloads):
        s = _Seq("sess_p")
        s.turn("t", "/compact")
        for p in payloads:
            s.ev("session.updated", p, "t")
        return [d.get("status") for d in _events(_run(Z.ZcodeTranslator("sess_p"), s.rows), "system")]

    on = {"display": "separator", "status": "started", "headMessageId": "h",
          "anchorMessageId": "a", "tailMessageId": "t", "boundaryId": "b1"}
    retry = dict(on, status="retrying", attempt=2)
    done = dict(on, status="completed", endedAt=3)
    boundary = {"boundaryId": "b1", "trigger": "manual", "preCompactTokenCount": 90000,
                "postCompactTokenCount": 8000, "summarizedMessageCount": 12}
    compacted = {"compactBoundary": boundary, "summary": "s"}
    assert run([on, retry, done]) == ["compacting", "requesting"]
    # 一次压缩的收尾有几条事件：第一条之后的全忽略，只落一条分割线
    assert run([on, retry, done, boundary, compacted]) == ["compacting", "requesting"]
    # 结束先到（或开始帧没来）：先置进行中再清，投影才落得下分割线
    assert run([boundary]) == ["compacting", "requesting"]
    assert run([compacted]) == ["compacting", "requesting"]
    assert run([boundary, compacted]) == ["compacting", "requesting"]
    # 下一次压缩照常
    assert run([on, done, dict(on, boundaryId="b2"), dict(on, boundaryId="b2", status="failed")]) == \
        ["compacting", "requesting", "compacting", "requesting"]
    # 微压缩只清旧的工具结果，不算压缩；工具调用的生命周期也没有对应的信封
    assert run([{"clearedMessageCount": 2, "preMicrocompactTokenCount": 8000,
                 "postMicrocompactTokenCount": 4000}]) == []
    assert run([{"readOnly": False, "toolCallId": "c", "toolName": "Bash", "status": "tool_queued",
                 "assistantMessageId": "m", "input": {}}]) == []


def test_a_compaction_that_did_not_happen_is_not_shown_as_one():
    """自动压缩看着还不到线：基座只在时间线上留一条「跳过」（status=skipped，没有边界），上下文没换。
    状态帧一帧都不出——原先出了「压缩中 → 已压缩」两帧，界面落一条假的分割线、弹「压缩完成」，
    会话还把上下文读数清零。"""
    def run(payloads):
        s = _Seq("sess_p")
        for p in payloads:
            s.ev("session.updated", p, None)
        return _run(Z.ZcodeTranslator("sess_p"), s.rows)

    skipped = {"operationId": "cmp_1", "messageId": "m1", "partId": "p1", "status": "skipped",
               "trigger": "auto", "phase": "pre_request", "compactReason": "context_limit",
               "display": "separator", "preCompactTokenCount": 6218, "startedAt": 1, "replace": True,
               "endedAt": 1}
    assert run([skipped]) == []
    # 对照：同一条时间线要是状态是「开始」，这条通道是通的
    assert [d.get("status") for d in _events(run([dict(skipped, status="started")]), "system")] == ["compacting"]
    # 跳过之后真的压成了：照常一条线（状态机没被跳过的那一条带偏）
    started = dict(skipped, status="started", operationId="cmp_2")
    done = dict(skipped, status="completed", operationId="cmp_2", boundaryId="compact_2")
    frames = _events(run([skipped, started, done]), "system")
    assert [d.get("status") for d in frames] == ["compacting", "requesting"]
    assert all("compact" not in d for d in frames), "压成了的收尾帧不带失败标记"


def test_a_compaction_that_failed_closes_the_status_with_a_mark_and_says_so():
    """没压成（失败、被打断）：已经摆出去的「压缩中」要收——收尾帧上带 compact=failed，会话据此把压缩
    开始时清掉的上下文读数还回来；再说一声没压成。没摆出去过（没见过开始）就只说一声，不动状态。"""
    def run(payloads):
        s = _Seq("sess_p")
        for p in payloads:
            s.ev("session.updated", p, None)
        return _run(Z.ZcodeTranslator("sess_p"), s.rows)

    def notes(out):
        return [pl["text"] for pl in _of(out, Z.CH_EMIT) if pl.get("kind") == "sysnote"]

    on = {"display": "separator", "status": "started", "operationId": "o1"}
    failed = dict(on, status="failed", reason="api_error")      # 基座失败时写的是记号，载荷里没有 error 这个键
    out = run([on, failed])
    assert [(d.get("status"), d.get("compact")) for d in _events(out, "system")] == [
        ("compacting", None), ("requesting", "failed")]
    assert notes(out) == ["上下文压缩没有完成：摘要请求失败"], "记号换成人话"
    # 没见过开始：只说一声；原话照写；没给原因只有那半句
    assert _events(run([dict(failed, reason="磁盘满了")]), "system") == []
    assert notes(run([dict(failed, reason="磁盘满了")])) == ["上下文压缩没有完成：磁盘满了"]
    assert notes(run([dict(failed, reason="")])) == ["上下文压缩没有完成"]
    # 被打断：原因写在 reason 上（用户叫停那一拍的实跑形状）
    only = run([dict(on, status="interrupted", reason="Model request was cancelled.", attempt=1)])
    assert _events(only, "system") == []
    assert notes(only) == ["上下文压缩没有完成：Model request was cancelled."]
    # 基座的失败载荷里没有 error 这个键（协议映射不带）：写在上面的不被看，只认 reason
    assert notes(run([dict(on, status="failed", error={"message": "超时"}, reason="api_error")])) == [
        "上下文压缩没有完成：摘要请求失败"]
    # 被打断：与失败同样处理
    out = run([on, dict(on, status="interrupted")])
    assert [(d.get("status"), d.get("compact")) for d in _events(out, "system")] == [
        ("compacting", None), ("requesting", "failed")]
    # 压成了的收尾帧不带标记；收完之后再来的失败（同一次压缩的又一条）不重复说
    done = run([on, dict(on, status="completed", boundaryId="b1"), dict(on, status="failed", boundaryId="b1")])
    assert [(d.get("status"), d.get("compact")) for d in _events(done, "system")] == [
        ("compacting", None), ("requesting", None)] and notes(done) == []


def test_every_failure_marker_the_base_writes_is_said_in_plain_words(monkeypatch):
    """基座没压成时写在时间线上的原因是一张记号表（CompactFailureReason，八个）：每个都换成人话，
    记号本身不上界面；原话照带。基座往表里加记号、换名字时这里先红。"""
    note = Z.ZcodeTranslator._compact_failed_note
    words = Z._COMPACT_FAIL_WORDS
    assert sorted(words) == sorted([
        "not_enough_messages", "prompt_too_long", "no_summary", "api_error", "cancelled",
        "hook_failed", "relink_failed", "unknown"]), "与基座的记号表对不上"
    for mark, text in words.items():
        assert note({"reason": mark}) == "上下文压缩没有完成：" + text, mark
        assert mark not in note({"reason": mark}), "记号本身上了界面：" + mark
    assert note({"reason": "Model request was cancelled."}) == "上下文压缩没有完成：Model request was cancelled."
    assert note({}) == "上下文压缩没有完成" and note({"reason": "  "}) == "上下文压缩没有完成"
    # 对照：没有这张表——记号原样上了界面
    monkeypatch.setattr(Z, "_COMPACT_FAIL_WORDS", {})
    assert "api_error" in note({"reason": "api_error"}), "对照自己失效了"


def test_other_separator_timelines_are_not_taken_for_a_compaction(monkeypatch):
    """基座给别的时间线也用 display=separator（换模型、目标校验、会话分叉）：推出来的载荷没有
    时间线类型这个键，认 display 就会把换一次模型画成「已压缩」、把读数清零。压缩的时间线带
    operationId，写边界带 boundaryId——认这两个。"""
    def run(payloads):
        s = _Seq("sess_p")
        for p in payloads:
            s.ev("session.updated", p, None)
        return _run(Z.ZcodeTranslator("sess_p"), s.rows)

    pick = {"providerId": "fc-zhipu", "modelId": "glm-5.4", "label": "glm-5.4"}
    switched = {"display": "separator", "status": "completed", "anchorMessageId": "m9",
                "fromModel": pick, "toModel": dict(pick, modelId="glm-5.3-flash")}
    goal = {"display": "separator", "status": "completed", "targetId": "t1", "verificationId": "v1",
            "goalIteration": 2, "verification": {"passed": True}}
    fork = {"display": "separator", "status": "completed", "parentSessionId": "s0",
            "targetMessageId": "m3", "targetCheckpointId": "c1", "restoredFileCount": 4}

    def _check():
        # 库里的 part 上有 timelineType；哪天推出来的载荷也带上它，同一种形状照样不算
        for p in (switched, goal, fork, dict(switched, timelineType="model_change")):
            assert run([p]) == [], p
            began = run([dict(p, status="started")])
            assert began == [], "别的时间线「开始」也不是压缩中：" + repr(began)

    _check()
    # 对照一：同一条换模型的时间线多一个 operationId，就是压缩的时间线——上面的「不出帧」是认出了它
    assert [d.get("status") for d in _events(run([dict(switched, status="started", operationId="cmp_1")]),
                                             "system")] == ["compacting"]
    # 对照二：换回按 display 认——别的时间线也被当成压缩
    monkeypatch.setattr(Z.ZcodeTranslator, "_is_compact", staticmethod(
        lambda p: bool("boundaryId" in p or "compactBoundary" in p or p.get("display") == "separator")))
    try:
        _check()
    except AssertionError:
        pass
    else:
        raise AssertionError("对照未翻红：按 display 认的时候别的时间线也没出帧，用例没测到目标逻辑")


def test_subagent_lifecycle_on_the_parent_stream():
    s = _Seq("sess_p")
    s.turn("t", "go")
    spawned = {"agentId": "agent_x", "taskId": "agent_x", "agentType": "Explore", "background": True,
               "childSessionId": "sess_subagent_agent_x", "parentToolCallId": "call_p",
               "status": "running", "prompt": "look", "allowedTools": ["Bash"]}
    s.ev("session.updated", spawned, "t")
    s.ev("session.updated", {"taskId": "agent_x", "toolCallId": "call_p", "taskKind": "subagent",
                             "childSessionId": "sess_subagent_agent_x", "status": "running",
                             "cancellable": True, "parked": False}, "t")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    assert _of(out, Z.CH_ACT)[1] == ("subagent_started", {
        "kind": "subagent_started", "tid": "call_p", "agent_type": "Explore", "desc": "",
        "bg": True, "task_id": "agent_x", "aid": "agent_x", "exec_id": ""})
    assert len(_of(out, Z.CH_ACT)) == 2                # 任务登记那条不是子代理的起止

    for status, ok, stopped in (("completed", True, False), ("failed", False, False),
                                ("killed", False, True)):
        s2 = _Seq("sess_p")
        s2.turn("t", "go")
        s2.ev("session.updated", dict(spawned, status=status, totalDurationMs=10,
                                      totalTokens=42, totalToolUseCount=3, error="bad end"), "t")
        out2 = _run(Z.ZcodeTranslator("sess_p"), s2.rows)
        env = _of(out2, Z.CH_ACT)[1][1]
        assert (env["ok"], env["stopped"], env["brief"]) == (ok, stopped, "bad end")
        assert (env["tokens"], env["tool_n"], env["tid"], env["aid"]) == (42, 3, "call_p", "agent_x")
        assert env["kind"] == "subagent_result" and env["task_id"] == "agent_x"


def test_subagent_status_is_read_only_from_the_explicit_field():
    """在跑还是停下只认载荷里显式的 status（用户实锤「明明没有结束的子代理，判成了结束，结束的
    或者意外中断的子代理，判成正在运行」——以前按载荷里有没有统计键猜）：没有 status 的按起跑；
    只带统计键、没有 status 的不算终态；parked 是中间态，照样按在跑；executionId 一路带出去
    （停它要凭这个号）。"""
    bare = {"agentId": "agent_x", "agentType": "Explore", "background": True,
            "childSessionId": "sess_subagent_agent_x", "parentToolCallId": "call_p"}

    def _acts(payload):
        s = _Seq("sess_p")
        s.turn("t", "go")
        s.ev("session.updated", payload, "t")
        out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
        return [pl[1] for pl in _of(out, Z.CH_ACT) if pl[0].startswith("subagent_")]

    a = _acts(bare)
    assert [x["kind"] for x in a] == ["subagent_started"] and a[0]["exec_id"] == ""
    a = _acts(dict(bare, executionId="exec_9"))
    assert a[0]["exec_id"] == "exec_9", "执行号要带出去：停它凭这个号"
    a = _acts(dict(bare, totalDurationMs=10, totalTokens=42, totalToolUseCount=3))
    assert [x["kind"] for x in a] == ["subagent_started"], "只带统计键、没有 status：不算终态"
    a = _acts(dict(bare, status="parked", parked=True))
    assert [x["kind"] for x in a] == ["subagent_started"], "停在半路是中间态：照样按在跑"
    for status in ("waiting", "blocked"):
        a = _acts(dict(bare, status=status))
        assert [x["kind"] for x in a] == ["subagent_started"], "目录的在跑项里的 %s：按在跑" % status
    for status, ok, stopped in (("stopped", False, True), ("failed", False, False),
                                ("completed", True, False), ("cancelled", False, True),
                                ("lost", False, False), ("interrupted", False, True)):
        a = _acts(dict(bare, status=status))
        assert a[-1]["kind"] == "subagent_result", status
        assert (a[-1]["ok"], a[-1]["stopped"]) == (ok, stopped), status


def test_a_stopped_subagent_takes_its_brief_from_the_notification():
    """结论原文只在通知回合的输入里；通知先到、停下的事件后到。"""
    s = _Seq("sess_p")
    text = ("<task-notification>\n<task-id>agent_x</task-id>\n<status>completed</status>\n"
            "<result>Found 3 files</result>\n<usage><subagent_tokens>77</subagent_tokens>"
            "<tool_uses>2</tool_uses></usage>\n</task-notification>")
    s.turn("t_notice", text, inputSource="background_task", inputVisibility="model-only",
           backgroundSource="subagent")
    s.ev("session.updated", {"agentId": "agent_x", "agentType": "Explore", "background": True,
                             "childSessionId": "sess_subagent_agent_x", "parentToolCallId": "call_p",
                             "status": "completed", "totalDurationMs": 5, "totalToolUseCount": 2,
                             "totalTokens": 77}, "t_notice")
    tr = Z.ZcodeTranslator("sess_p")
    out = _run(tr, s.rows)
    env = _of(out, Z.CH_ACT)[1][1]
    assert env["brief"] == "Found 3 files" and env["ok"] is True
    assert tr.notifs == {"agent_x": {"status": "completed", "result": "Found 3 files",
                                     "tokens": 77, "tool_uses": 2}}
    assert Z.parse_task_notifications("<task-notification><task-id>a</task-id></task-notification>"
                                      "<task-notification><task-id>b</task-id><result>R</result>"
                                      "</task-notification>") == {
        "a": {"status": "", "result": "", "tokens": 0, "tool_uses": 0},
        "b": {"status": "", "result": "R", "tokens": 0, "tool_uses": 0}}
    assert Z.parse_task_notifications("") == {} and Z.parse_task_notifications(None) == {}


def test_background_shell_lifecycle():
    s = _Seq("sess_p")
    s.turn("t", "go")
    base = {"taskId": "bash_1", "toolCallId": "call_b", "taskKind": "bash", "toolName": "Bash",
            "description": "sleep 100", "command": "sleep 100", "outputPath": "o.txt"}
    s.ev("session.updated", dict(base, status="running", cancellable=True), "t")
    s.ev("session.updated", dict(base, status="running", startedAt="2026-01-01T00:00:00Z"), "t")
    s.ev("session.updated", dict(base, status="completed", completedAt="x", outputTail="done"), "t")
    s.ev("session.updated", dict(base, taskId="wf_1", taskKind="workflow", status="running"), "t")
    out = _run(Z.ZcodeTranslator("sess_p"), s.rows)
    acts = _of(out, Z.CH_ACT)[1:]
    assert [a[0] for a in acts] == ["bg_shell_started", "bg_shell_done"]
    assert acts[0][1] == {"kind": "bg_shell_started", "tid": "call_b", "desc": "sleep 100",
                          "cmd": "sleep 100", "task_id": "bash_1", "t0": acts[0][1]["t0"]}
    assert acts[1][1] == {"kind": "bg_shell_done", "tid": "call_b", "ok": True,
                          "stopped": False, "brief": "done"}


def test_session_created_gives_the_window_as_a_fallback():
    tr = Z.ZcodeTranslator("sess_p")
    tr.feed({"eventId": "c1", "sessionId": "sess_p", "type": "session.created",
             "payload": {"mode": "yolo", "contextWindow": 262144}})
    assert tr.last_ctx_window == 262144 and tr.drain() == []


def test_small_helpers():
    assert Z.model_ref({"providerId": "a", "modelId": "b"}) == "a/b"
    assert Z.model_ref({"providerId": "a"}) == "" and Z.model_ref({}) == ""
    assert Z.sel_ref({"providerId": "a", "modelId": "b"}) == "a/b" and Z.sel_ref("a/b") == "a/b"
    assert Z.sel_ref(None) == ""
    # 模型名本身：只剥本工程建的那个供应方（fc-<标签>/），别的一概原样
    assert Z.bare_model("fc-90fd8f044d/glm-5.3-flash") == "glm-5.3-flash"
    assert Z.bare_model("fc-a_b-9/x/y") == "x/y", "只去掉供应方那一段"
    assert Z.bare_model("fc-90fd8f044d/glm-5.3-flash[1M]") == "glm-5.3-flash[1M]", "窗口后缀归别处剥"
    assert Z.bare_model("fc-/x") == "fc-/x" and Z.bare_model("fc-abc/") == "fc-abc/", "标签是空的：不是那个写法"
    assert Z.bare_model("fc-" + "a" * 65 + "/x") == "fc-" + "a" * 65 + "/x", "超出标签长度：不是那个写法"
    assert Z.bare_model("fcb/x") == "fcb/x" and Z.bare_model("FC-abc/x") == "FC-abc/x"
    assert Z.bare_model("") == "" and Z.bare_model(None) == ""
    assert Z.bare_model("glm-5.3-flash") == "glm-5.3-flash"
    # 比对用的写法不变：跟基座比「是不是同一个选择」要带着供应方
    assert Z.model_ref({"providerId": "fc-90fd8f044d", "modelId": "glm-5.3-flash"}) == "fc-90fd8f044d/glm-5.3-flash"
    assert Z.strip_agent_id("sess_subagent_agent_abc") == "agent_abc"
    assert Z.strip_agent_id("sess_x") == "sess_x" and Z.strip_agent_id(None) == ""
    assert Z._iso(1797955519529) == "2026-12-22T16:05:19.529Z"
    assert Z._iso("bad") == ""


# ================================================================ 过真投影

def _project(out, turn="t1"):
    """把翻译产物按会话读线程的办法喂给真投影：emit 原样盖章进 ingest（data 不摊开——
    归约器按信封的 type 查表、按 data.type 分派），stream 进 stream。"""
    feed = F.V4Feed(epoch="e-zt", wseq_base=0)
    n = [0]
    for ch, pl in out:
        if ch == Z.CH_STREAM:
            feed.stream([(pl[0], pl[1])], turn)
        elif ch == Z.CH_EMIT and pl.get("kind") == "event":
            n[0] += 1
            feed.ingest(dict(pl, sid="s", epoch="e-zt", seq=n[0], ts=n[0], turn=turn,
                             type=type_for_kind("event")))
    return feed


def _replay(tr, rows, probe=None):
    """边翻译边喂真投影，照会话读线程的办法落回合：turn_start 开头，result 帧到了就收口（后台
    子代理在飞也不挂回合）。probe 在子代理结论那条动作之前被调一次，用来看那一刻的投影。"""
    feed = F.V4Feed(epoch="e-zt", wseq_base=0)
    st = {"seq": 0, "turn": None, "n": 0, "open": False, "probed": False}

    def ingest(env):
        st["seq"] += 1
        feed.ingest(dict(env, sid="s", epoch="e-zt", seq=st["seq"], ts=st["seq"], turn=st["turn"]))

    for o in rows:
        tr.feed(o)
        for ch, pl in tr.drain():
            if ch == Z.CH_STREAM:
                feed.stream([(pl[0], pl[1])], st["turn"])
            elif ch == Z.CH_ACT and pl[0] == "turn_start":
                if not st["open"]:
                    st["n"] += 1
                    st["turn"], st["open"] = "t-%d" % st["n"], True
                    ingest({"kind": "turn_started", "type": "turn_started", "origin": pl[1]})
            elif ch == Z.CH_ACT and pl[0] == "subagent_started":
                ingest(dict(pl[1], type="subagent_started"))
            elif ch == Z.CH_ACT and pl[0] == "subagent_result":
                if probe and not st["probed"]:
                    st["probed"] = True
                    probe(feed)
                ingest(dict(pl[1], type="subagent_result"))
            elif ch == Z.CH_EMIT:
                ingest(dict(pl, type=type_for_kind(pl["kind"])))
                if pl.get("kind") == "event" and pl["data"].get("type") == "result":
                    ingest({"kind": "turn_complete", "type": "turn_complete", "text": ""})
                    st["open"] = False
    return feed


def test_the_translated_stream_reduces_in_the_real_projection(box):
    """app-server 的序列翻出来之后，现有的归约器认得：回合头、思考与正文各占一行且不重复、
    工具行翻到终态、逐字流出时建的行被定稿认回去（不另起一行）。"""
    out = _run(Z.ZcodeTranslator(), _tool_turn().rows)
    feed = _project(out)
    feed.ingest({"type": "turn_complete", "kind": "turn_complete", "sid": "s", "epoch": "e-zt",
                 "seq": 900, "ts": 900, "turn": "t1", "text": ""})
    rows = feed.snap["rows"]
    assert [(r["kind"], r.get("text") or r.get("tool") or r.get("state") or "") for r in rows] == [
        ("turn_header", "success"), ("reasoning", "The user wants me to run it."),
        ("assistant_text", "Let me run it."), ("tool_call", "Bash"),
        ("reasoning", "Done"), ("assistant_text", "Done!")]
    tool = rows[3]
    assert tool["status"] == "success" and tool["output"] == "hi"
    assert tool["input"] == {"command": "echo hi"} and tool["tid"] == "call_a"
    assert all(not r.get("streaming") for r in rows)
    assert rows[1]["durMs"] > 0                                   # 思考时长来自流式片段
    # 最近一次请求的输入侧 = 总输入（缓存读减出来又按 CLI 的口径加回去）
    assert feed.snap["state"]["tps"]["ctxLive"] == 12400
    assert feed.snap["state"]["tps"]["toks"] == 17                # result 帧的回合累加


def test_the_real_recording_reduces_in_the_real_projection(box):
    """真实录下来的带子代理那段：主链回合的 result 到达时子代理还在飞，派发的那张工具行
    被回执保持运行中；主回合照常收口（后台在飞不挂回合），通知回合另开一个头，子代理的结论
    到达，工具行才翻终态。"""
    seen = {}
    tr = Z.ZcodeTranslator()

    def look(feed):
        row = [r for r in feed.snap["rows"] if r["kind"] == "tool_call" and r["tool"] == "Agent"]
        seen["before"] = row[0]["status"] if row else None
        seen["heads"] = [(r["state"], r["origin"]) for r in feed.snap["rows"]
                         if r["kind"] == "turn_header"]
    feed = _replay(tr, _rows("subagent_mixed.jsonl"), probe=look)
    rows = feed.snap["rows"]
    assert seen["before"] == "running", "回执不许把后台派发定格成完成"
    agent_row = [r for r in rows if r["kind"] == "tool_call" and r["tool"] == "Agent"][0]
    assert agent_row["status"] == "success"
    assert agent_row["output"] == "The directory is empty."
    # 两个回合头：主回合在子代理结论到达前就已收口，通知回合是基座自己开的
    heads = [r for r in rows if r["kind"] == "turn_header"]
    assert [(h["state"], h["origin"]) for h in heads] == [("success", "userInput"),
                                                          ("success", "backgroundResult")]
    assert seen["heads"] == [("success", "userInput"), ("running", "backgroundResult")]
    sub = [r for r in rows if r["kind"] == "subagent"]
    assert len(sub) == 1 and sub[0]["status"] == "success"
    assert sub[0]["childTopic"] == "sub:" + tr.child_agents.popitem()[1]
    texts = [r["text"] for r in rows if r["kind"] == "assistant_text"]
    assert texts == ["The Explore agent is running and will report back shortly.",
                     "The Explore subagent found that the current working directory is empty."]
    assert {r["turnId"] for r in rows if r["kind"] in ("assistant_text", "reasoning")} == \
        {heads[0]["turnId"], heads[1]["turnId"]}
    # 任务通知挂在被它叫醒的那个回合的标题上
    note = [r for r in rows if r["kind"] == "marker" and r.get("mkind") == "sysnote"][0]
    assert note["skind"] == "task-notification"
    assert feed.snap["state"]["tps"]["sub"] == 6900           # 子代理的用量进 A 区


def test_a_stopped_turn_keeps_the_rows_it_streamed(box):
    s = _Seq("sess_p")
    s.turn("t", "hi")
    s.request("t")
    s.stream("text_delta", "m", "t", "half a se")
    s.ev("turn.completed", {"response": "", "resultType": "cancelled"}, "t")
    feed = _project(_run(Z.ZcodeTranslator("sess_p"), s.rows))
    feed.ingest({"type": "turn_error", "kind": "turn_error", "stopped": True, "sid": "s",
                 "epoch": "e-zt", "seq": 500, "ts": 5, "turn": "t1"})
    rows = feed.snap["rows"]
    assert [(r["kind"], r.get("text") or r.get("state")) for r in rows] == [
        ("turn_header", "cancelled"), ("assistant_text", "half a se")]
    assert feed.snap["state"]["busy"] is False


# ================================================================ 原始全量样例（这台机器上才有）

@pytest.mark.parametrize("name", ["events_000448.jsonl", "events_000503.jsonl",
                                  "events_000523.jsonl", "events_001255.jsonl"])
def test_untrimmed_recordings(name):
    path = os.path.join(RAW_DIR, name)
    if not os.path.isfile(path):
        pytest.skip("这台机器上没有未裁剪的原始样例")
    rows = _rows_file(path)
    tr = Z.ZcodeTranslator()
    out = _run(tr, rows)
    # 每条子会话的事件都进了子投影；镜像一条不漏地丢了；回合头数 = 非控制轮的 turn.started 数
    starts = [o for o in rows if o.get("type") == "turn.started"]
    subs = {o["sessionId"] for o in rows if o.get("sessionId") != rows[0]["sessionId"]}
    assert {aid for aid, _r in _of(out, Z.CH_SUB)} <= {Z.strip_agent_id(x) for x in subs}
    assert _acts(out).count("turn_start") == len([o for o in starts if o["sessionId"] == rows[0]["sessionId"]])
    assert all(pl.get("kind") != "event" or not pl["data"].get("source")
               for pl in _of(out, Z.CH_EMIT))
    # 原始样例与裁剪副本翻出来应当一样（裁掉的只是翻译层不读的字段、抽稀的只是同类增量里
    # 的中间几片——块结构不变，只有累加的全文不同）
    trimmed = {"events_000448.jsonl": "turn_explicit.jsonl",
               "events_000523.jsonl": "subagent_mixed.jsonl"}.get(name)
    if trimmed:
        # 裁剪副本只少了翻译层不读的字段、同类增量的中间几片：回合、定稿、工具、子代理
        # 这些帧一条不少地一样多，流式的块边界结构也一样
        def shape(o):
            return [(c, p[0] if c == Z.CH_ACT else
                     (p.get("kind") if c == Z.CH_EMIT else p[1]["type"] if c == Z.CH_SUB else
                      p[0]["type"])) for c, p in o if c != Z.CH_STREAM
                    or p[0]["type"] != "content_block_delta"]
        assert shape(out) == shape(_run(Z.ZcodeTranslator(), _rows(trimmed)))


# ================================================================ 会话里的接线
# 翻译层只管翻；这一节盯的是会话把它接起来之后对不对：起进程时建会话 / 续会话的参数、
# 发消息、回合的忙闲与收口、停止、hold、提问、进程退出。基座是替身，会话是真的。

WSID = "c3d4e5f60718293a4b5c6d7e8f90a1b2"


@pytest.fixture
def wired(tmp_path, monkeypatch, capability_table, fake_zcode):
    """会话的 start() 走真的，基座那头是替身（tests/helpers/fake_zcode.py）。"""
    from src.harness import claude_default as cd
    from src.harness import session as sm
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    # 会话启动会给基座拼文档环境：离线资源的落点指进沙箱，不碰用户真实的工具目录
    from src.doc import doc_tools as dt
    monkeypatch.setattr(dt, "runtime_root", lambda: str(tmp_path / "offline_runtime"))
    made = fake_zcode.install(monkeypatch, home, default_model="glm-5.3-flash")
    made.sessions = []

    def _session(**kw):
        kw.setdefault("model", "glm-5.3-flash")
        s = sm.HarnessSession(WSID, cwd=str(work), **kw)
        made.sessions.append(s)
        return s

    made.session = _session
    yield made
    from src.harness.meta import _meta, _meta_lock
    for s in made.sessions:
        if s.alive:
            sm.HarnessSession.kill_proc(s)            # 假客户端的看守线程随它停
    with _meta_lock:
        _meta.pop(WSID, None)


def _evs(s):
    return s.log.store.snapshot()


def _kinds(s):
    return [e.get("kind") for e in _evs(s)]


def _of_kind(s, kind):
    return [e for e in _evs(s) if e.get("kind") == kind]


def _until(pred, limit=3.0):
    deadline = time.time() + limit
    while time.time() < deadline and not pred():
        time.sleep(0.01)
    assert pred(), "等到时限条件还没成立"


_U = {"inputTokens": 120, "outputTokens": 2, "cacheReadTokens": 100, "cacheWriteTokens": 0}
_SNAKE = {"input_tokens": 20, "cache_read_input_tokens": 100,
          "cache_creation_input_tokens": 0, "output_tokens": 2}


def _ran(seq, turn, text="你好。", msg="m1"):
    """基座跑了一个回合：请求 → 正文流出 → 定稿 → 回合成功。"""
    return [seq.turn(turn, text), seq.request(turn),
            seq.stream("text_delta", msg, turn, text[:1]),
            seq.stream("text_delta", msg, turn, text[1:]),
            seq.complete(turn, text, _U),
            seq.ev("turn.completed", {"resultType": "success", "response": text,
                                      "duration": 20, "usage": _U}, turn)]


def _refused(code, message, method):
    def _raise(_params):
        raise ZP.ZcodeProtoError(code, message, method=method)
    return _raise


# ---------------------------------------------------------------- 起进程：建会话 / 续会话

def test_start_creates_the_session_and_subscribes(wired):
    from src.harness import askmcp, bridges
    s = wired.session(model="glm-5.3-flash[1M]", think="high")
    s.start()
    c = s._zc
    assert c.order() == ["session/create", "session/subscribe"]
    create, sub = c.called("session/create")[0], c.called("session/subscribe")[0]
    assert create["workspace"] == {"workspacePath": s.cwd, "workspaceKey": s.cwd}
    assert create["mode"] == "yolo"                     # 免确认：普通工具与 MCP 工具一律放行
    # 模型名剥掉窗口后缀交给会话准备；它给的模型与档位原样下发（档位必须顶层另给）
    assert wired.prepares == [{"sid": WSID, "cwd": s.cwd, "profile": None,
                               "model_id": "glm-5.3-flash", "thought": "high"}]
    assert create["model"] == {"providerId": "fc-zhipu", "modelId": "glm-5.3-flash",
                               "options": {"reasoningLevel": "medium"}}
    assert create["thoughtLevel"] == "medium"
    assert sub == {"sessionId": "zc-new-1", "deliveryKind": "desktop-continuous"}
    assert s.session_id == "zc-new-1" and s._ztr.parent_sid == "zc-new-1"
    assert c.started and c.argv[-2:] == ["app-server", "--stdio"] and c.cwd == s.cwd
    # 进程句柄是基座的 node 子进程本体：本体 MCP 工具按父进程链认会话
    assert s._proc is c.proc and s._proc.pid == c.pid == 4242 and s._zc is c
    assert s.alive is True and s.busy is False
    assert s._zcode_idle is True and s.reader is None
    # MCP 挂载清单随建会话下发：harness 与本体两个 server，条目不带 type 字段
    servers = create["mcpServers"]
    assert [x["name"] for x in servers] == ["harness", askmcp.TOOL_SERVER_NAME]
    assert all("type" not in x for x in servers) and all(x["scope"] == "user" for x in servers)
    harness = {e["name"]: e["value"] for e in servers[0]["env"]}
    assert harness["HARNESS_SID"] == WSID and harness["HARNESS_PERM"] == "auto"
    # 换基座前还按团队身份下发两个变量（决定列哪些团队工具、让成员会话拿不到 ask_user）：不再下发
    assert "HARNESS_TEAM_ROLE" not in harness and "HARNESS_ASK" not in harness
    assert "toolDenylist" not in create                 # 会话不禁工具
    # 系统提示写进会话私有的指令文件：语言与令牌约定、提问约定、AI 浏览器
    home, text = wired.written[-1]
    assert home.endswith("zcode-home")
    for part in (bridges.LANGUAGE_RULES, bridges.TOKEN_RULES,
                 bridges.ask_bridge_text(), bridges.ai_browser_bridge_text()):
        assert part in text
    assert bridges.confirm_bridge_text() not in text    # 权限是 auto


def test_the_session_is_found_by_its_base_process(wired):
    """本体 MCP 工具按父进程链认会话：链上有基座的 node 子进程号时认出的就是这条会话；
    会话收掉之后句柄一并摘掉，不再认到已死的进程。"""
    from src.harness import proc_tree
    from src.harness import session as sm
    s = wired.session()
    s.start()
    with sm._sessions_lock:
        sm._sessions[WSID] = s
    try:
        assert proc_tree.sid_in_chain([999, 4242]) == WSID
        assert proc_tree.sid_in_chain([999]) == ""           # 对照：链上没有它就认不出
        s.kill_proc()
        assert proc_tree.sid_in_chain([999, 4242]) == ""
    finally:
        with sm._sessions_lock:
            sm._sessions.pop(WSID, None)


def test_the_confirm_permission_adds_its_rules(wired):
    from src.harness import bridges
    s = wired.session(permission="confirm")
    s.start()
    assert bridges.confirm_bridge_text() in wired.written[-1][1]


def test_the_session_carries_no_team_identity(wired):
    """会话没有团队身份这回事了（用户令「team 原先的 mcp 必须全删」）：构造函数不收团队参数，
    建会话的参数里没有团队字段，按身份下发的禁用清单与 harness 变量都不出现。"""
    import inspect
    from src.harness import session as sm
    params = inspect.signature(sm.HarnessSession.__init__).parameters
    for gone in ("team", "team_root", "team_name", "team_archetype", "team_locked"):
        assert gone not in params, gone
    assert "permission" in params, "对照：同一个看法看得见留着的参数，上面的「不在」才作数"
    s = wired.session()
    s.start()
    create = s._zc.called("session/create")[0]
    assert not [k for k in create if "team" in k.lower()], list(create)
    assert "toolDenylist" not in create
    env = {e["name"]: e["value"] for e in create["mcpServers"][0]["env"]}
    assert not [k for k in env if "TEAM" in k.upper() or k == "HARNESS_ASK"], list(env)
    # 落盘的档案里也没有团队键：重启、闲置回收后从档案重建的会话同样不带
    assert not [k for k in s.to_meta() if "team" in k.lower()], sorted(s.to_meta())
    assert "sid" in s.to_meta(), "对照：同一份档案看得见留着的键"


def test_the_hidden_skill_list_is_aligned_again_after_the_builtin_skills_land(wired, monkeypatch):
    """铺会话环境时算的那份「ZCode 不该当技能加载」的清单，排在内置技能同步之前：同步刚落下的
    暂存、旧副本目录不在里面。会话起来时内置技能刚同步过，紧接着对着同一个私有 home 再对
    一次，而且要在基座进程起起来之前。"""
    from src.doc import doc_tools as dt
    from src.harness import zcode_launch_cfg as zl
    steps = []
    real_doc = dt.sync_skills
    monkeypatch.setattr(dt, "sync_skills", lambda *a, **k: steps.append("内置技能同步") or real_doc(*a, **k))
    fake_resync = zl.sync_skills_config
    monkeypatch.setattr(zl, "sync_skills_config", lambda h: steps.append("再对技能配置") or fake_resync(h))
    s = wired.session()
    s.start()
    assert steps == ["内置技能同步", "再对技能配置"]
    assert wired.resyncs == [s._zcode_prepared["home"]]      # 就是这个会话的私有 home，只对一次


def test_a_residue_the_builtin_sync_just_left_is_hidden_before_the_base_starts(wired, monkeypatch, tmp_path):
    """端到端，走真的对齐：内置技能同步落下一个旧副本目录（带着完整的 SKILL.md）。铺会话
    环境那一次对齐在它之前，清单里没有它；会话起来时再对的那一次把它写进禁用清单——基座
    是在这之后才起、才读这份配置的。"""
    from src.doc import doc_tools as dt
    from src.harness import skills_repo as sr
    from src.harness import zcode_launch_cfg as zl
    skills = tmp_path / "skills"
    (skills / "fc-docx").mkdir(parents=True)
    (skills / "fc-docx" / "SKILL.md").write_text("---\nname: fc-docx\n---\n正文\n", encoding="utf-8")
    monkeypatch.setattr(sr, "_SKILLS_DIR", str(skills))
    home = os.path.join(str(tmp_path / "home"), "zcode-home")      # 会话准备给的就是这个 home
    monkeypatch.setattr(zl, "sync_skills_config", wired.real_resync)
    zl.sync_skills_config(home)                                    # 铺会话环境那一次
    cfg_path = os.path.join(home, ".zcode", "cli", "config.json")

    def _hidden():
        with open(cfg_path, encoding="utf-8-sig") as f:
            return {k: v for k, v in json.load(f).get("skill", {}).items()}

    old = os.path.abspath(str(skills / "fc-docx.fc-old-123-0" / "SKILL.md"))
    assert old not in _hidden()                               # 旧副本还没落下：清单里没有它

    def _builtin_sync(*_a, **_k):                             # 内置技能同步：这次落下一个旧副本
        os.makedirs(os.path.dirname(old))
        with open(old, "w", encoding="utf-8") as f:
            f.write("---\nname: fc-docx\n---\n旧正文\n")
    monkeypatch.setattr(dt, "sync_skills", _builtin_sync)
    s = wired.session()
    s.start()
    assert _hidden()[old] == {"enable": False}                # 再对的那一次把它禁掉了
    assert wired.clients[0].started and s.alive is True


def test_start_resumes_a_known_session_with_the_same_mcp_servers(wired):
    """续会话也带同一份 MCP 挂载清单：不带同样算整体替换成空。"""
    from src.harness import askmcp
    s = wired.session(session_id="zc-old-9")
    s.start()
    c = s._zc
    assert c.order() == ["session/resume", "session/subscribe"]
    resume, sub = c.called("session/resume")[0], c.called("session/subscribe")[0]
    assert resume["sessionId"] == "zc-old-9"
    assert resume["workspace"] == {"workspacePath": s.cwd, "workspaceKey": s.cwd}
    assert resume["thoughtLevel"] == "medium" and "model" not in resume    # 续会话没有 model 参数
    fresh = wired.session()
    fresh.start()
    create = wired.clients[-1].called("session/create")[0]
    assert [x["name"] for x in resume["mcpServers"]] == [x["name"] for x in create["mcpServers"]]
    assert [(x["command"], x["args"]) for x in resume["mcpServers"]] == \
        [(x["command"], x["args"]) for x in create["mcpServers"]]
    assert all("type" not in x for x in resume["mcpServers"])
    assert s.session_id == "zc-old-9" and s._ztr.parent_sid == "zc-old-9"
    assert sub == {"sessionId": "zc-old-9", "deliveryKind": "desktop-continuous"}


def test_resuming_aligns_the_model_the_session_selected(wired):
    """续会话不改基座里存着的模型选择：会话此刻选的与基座存的不同就落下去，相同不动。"""
    s = wired.session(model="glm-5.3", session_id="zc-old-9")
    s.start()
    c = s._zc
    assert c.order() == ["session/resume", "session/setModel", "session/setThoughtLevel",
                         "session/subscribe"]
    assert c.called("session/setModel")[0] == {
        "sessionId": "zc-old-9",
        "model": {"providerId": "fc-zhipu", "modelId": "glm-5.3",
                  "options": {"reasoningLevel": "medium"}}}
    assert c.called("session/setThoughtLevel")[0] == {"sessionId": "zc-old-9", "thoughtLevel": "medium"}
    same = wired.session(model="glm-5.3-flash", session_id="zc-old-8")
    same.start()
    assert wired.clients[-1].order() == ["session/resume", "session/subscribe"]


@pytest.mark.parametrize("snapshot", [
    {"settings": {"model": {}}},                  # current 缺键：基座把它置成 undefined，序列化时键就没了
    {"settings": {"model": {"current": None}}},
    {"settings": {}},                             # 连 model 都没有
    {},                                           # 整个快照里没有 settings
    {"settings": {"model": {"current": {}}}},     # 选择对象是空的
])
def test_resuming_a_session_whose_saved_model_the_base_cannot_bind_sets_the_model(wired, snapshot):
    """旧会话存着的模型选择在这次写出的配置里已经没有了（那一家被换掉，比如 DeepSeek 换成智谱）：
    基座恢复不了它，把运行时的当前选择置空，续会话的快照里就没有 current。这时必须把会话此刻选的
    模型落下去——空不是「不用对齐」；不落实的话，之后的发送仍按旧选择解析，一发就报
    「Provider Registry 中不存在 Model」。落实要在订阅和发送之前。"""
    wired.script["session/resume"] = lambda _p: snapshot
    s = wired.session(model="glm-5.3-flash", session_id="zc-ds-1")
    s.start()
    c = s._zc
    assert c.order() == ["session/resume", "session/setModel", "session/setThoughtLevel",
                         "session/subscribe"]
    assert c.called("session/setModel")[0] == {"sessionId": "zc-ds-1",
                                               "model": s._zcode_prepared["model"]}
    assert s._zcode_prepared["model"]["modelId"] == "glm-5.3-flash"
    assert c.called("session/setThoughtLevel")[0] == {"sessionId": "zc-ds-1", "thoughtLevel": "medium"}
    assert s.send_message("接着说")[0] is True


def test_a_session_left_without_a_model_is_told_so_when_it_cannot_be_set(wired):
    """当前选择是空的、落实又没成：说的是「现在没有可用的模型，发消息会失败」，不是「仍在用某个
    模型」——后一种会让人以为还能聊。对照：快照里有当前选择时才说「仍在用」。"""
    wired.script["session/resume"] = lambda _p: {"settings": {"model": {}}}
    wired.script["session/setModel"] = _refused(-32602, "unknown model", "session/setModel")
    s = wired.session(session_id="zc-ds-2")
    s.start()
    notes = [e["text"] for e in _of_kind(s, "sysnote")]
    assert any("现在没有可用的模型，发消息会失败" in t and "glm-5.3-flash" in t for t in notes)
    assert not any("fc-zhipu/" in t for t in notes), "提示里写模型名，不写供应方标识"
    assert not any("仍在用" in t for t in notes)
    assert s.alive is True and s.session_id == "zc-ds-2"


def test_a_session_stuck_on_its_old_model_is_told_both_model_names(wired):
    """快照里有当前选择、落实又没成：说的是「仍在用」那个旧模型——两头都写模型名本身，基座记的
    「供应方/模型名」不上界面（界面上这个会话标着新模型、基座里却还是旧模型在答，要让人对得上）。"""
    wired.script["session/resume"] = lambda _p: {"settings": {"model": {"current": {
        "providerId": "fc-zhipu", "modelId": "glm-5.4"}}}}
    wired.script["session/setModel"] = _refused(-32602, "unknown model", "session/setModel")
    s = wired.session(session_id="zc-ds-3", model="glm-5.3-flash")
    s.start()
    notes = [e["text"] for e in _of_kind(s, "sysnote")]
    assert notes == ["续会话后没能把模型切到 glm-5.3-flash，这条会话仍在用 glm-5.4"]
    assert not any("fc-zhipu/" in t for t in notes)


def test_a_resume_that_is_refused_falls_back_to_a_new_session(wired):
    """基座里已经没有这个会话（会话库被清过）：开一个新的接着聊，旧会话号记进血统链。"""
    s = wired.session(session_id="zc-gone-7")
    wired.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")
    s.start()
    c = s._zc
    assert c.order() == ["session/resume", "session/create", "session/subscribe"]
    assert s.session_id == "zc-new-1" and s.lineage == ["zc-gone-7"]
    assert [q["sessionId"] for q in c.called("session/subscribe")] == ["zc-new-1"], "订阅认的是换过之后的新会话号"
    assert s._ztr.parent_sid == "zc-new-1", "翻译器绑的也是新会话号"
    notes = [e for e in _of_kind(s, "sysnote") if "新会话" in e.get("text", "")]
    assert notes and notes[0].get("turn") is None          # 不盖在哪个回合上
    assert wired.written and s.alive is True


def test_an_empty_session_the_base_never_stored_is_rebuilt_on_revive(wired):
    """建了会话还没发过消息，进程被收掉后再切回来：基座没落过这条会话的行，续会话报的是
    血统非法。没有上下文可丢——照「会话没了」办，重建一条，接口那头不再报会话已失效。"""
    wired.script["session/resume"] = _refused(-32603, "project.session-lineage-invalid", "session/resume")
    from src.harness import session as sm
    s = wired.session()
    s.start()                           # 建了会话，一条消息都没发
    first = s.session_id
    assert first == "zc-new-1"
    wired.script["session/create"] = lambda _p: {"session": {"sessionId": "zc-rebuilt-1"}}
    s.kill_proc()                       # 闲置回收，或者重启了工具
    assert s.revive_if_dead() is True   # 用户切回会话走的是这一条
    c = s._zc
    assert c.order() == ["session/resume", "session/create", "session/subscribe"]
    create = c.called("session/create")[0]
    assert create["mode"] == "yolo" and create["workspace"]["workspacePath"] == s.cwd
    assert c.called("session/resume")[0]["sessionId"] == first
    assert [q["sessionId"] for q in c.called("session/subscribe")] == ["zc-rebuilt-1"], "订阅认的是重建出来的会话号"
    assert s._ztr.parent_sid == "zc-rebuilt-1"
    assert s.session_id == "zc-rebuilt-1" and s.lineage == [first]
    assert s.alive is True and s.revive_error is None and s.busy is False
    with sm._meta_lock:
        saved = dict(sm._meta[s.sid]) if s.sid in sm._meta else {}
    assert saved.get("session_id") == "zc-rebuilt-1" and saved.get("lineage") == [first]
    notes = [e for e in _of_kind(s, "sysnote") if "新会话" in e.get("text", "")]
    assert len(notes) == 1


@pytest.mark.parametrize("code,message", [
    (-32603, "project.session-lineage-invalid"),      # 空会话：建了没发消息
    (-32004, "Session not found"),
    (-32000, "Session not found: purged"),            # 文案说了找不到，码不认
])
def test_what_counts_as_the_session_being_gone(code, message):
    from src.harness import session as sm
    assert sm._resume_means_gone(ZP.ZcodeProtoError(code, message, method="session/resume"))


@pytest.mark.parametrize("code,message", [
    (-32000, "boom"),                                  # 基座一时出错：会话其实还在
    (-32603, "handler blew up"),                       # 同是 -32603，说的不是血统
    (-32010, "Session is busy"),
])
def test_any_other_resume_failure_stops_the_start(wired, code, message):
    """别的错照抛：起不来的进程当场摘掉，不留一个半截的会话，也不悄悄另开一条把上下文丢了。"""
    wired.script["session/resume"] = _refused(code, message, "session/resume")
    s = wired.session(session_id="zc-x")
    with pytest.raises(ZP.ZcodeProtoError):
        s.start()
    assert s.alive is False and s._zc is None and s._proc is None and s.session_id == "zc-x"
    assert s.lineage == []
    assert wired.clients[-1].closed and wired.clients[-1].started
    assert wired.clients[-1].called("session/create") == []


# ---------------------------------------------------------------- 发消息

def test_send_hands_the_text_to_the_base(wired):
    s = wired.session()
    s.start()
    ok, err = s.send_message("帮我把登录接口补上", image_paths=["D:/x/a.png"],
                             file_paths=["D:/x/b.txt"])
    assert (ok, err) == (True, None)
    sent = s._zc.called("session/send")[0]
    assert sent["sessionId"] == "zc-new-1"
    # 发送入口只收一段文本：图片与文件以路径附录给
    assert sent["content"].startswith("帮我把登录接口补上")
    assert "a.png" in sent["content"] and "b.txt" in sent["content"]
    assert s.busy is True and s._turn_id and s._zcode_idle is False
    assert _kinds(s)[-2:] == ["turn_started", "user_echo"]
    assert _of_kind(s, "turn_started")[-1]["origin"] == "userInput"
    # 回合在跑：并发发送被挡
    assert s.send_message("再来一条") == (False, "AI 正在回复中，请稍候")
    assert len(s._zc.called("session/send")) == 1


def test_send_waits_for_the_base_to_release_the_previous_turn(wired):
    """回合终态事件到达时基座那头的活动锁还没释放，紧接着发会被拒：等它报了「可以发」
    再试；别的错不重试。"""
    s = wired.session()
    s.start()
    c = s._zc
    n = [0]

    def _locked(params):
        n[0] += 1
        if n[0] == 1:
            raise ZP.ZcodeProtoError(-32010, "A turn is already active", method="session/send")
        return {}
    c.script["session/send"] = _locked
    s._zcode_idle = False
    threading.Timer(0.05, lambda: c.notify(
        "state.updated", {"sessionId": s.session_id, "reason": "prompt_completed"})).start()
    assert s.send_message("hi") == (True, None)
    assert n[0] == 2 and s._zcode_idle is True
    s.busy, s._turn_id = False, None
    c.script["session/send"] = _refused(-32602, "bad params", "session/send")
    ok, err = s.send_message("再来")
    assert ok is False and "发送失败" in err
    assert s.busy is False and s._turn_id is None        # 发失败回滚占用
    assert len(c.called("session/send")) == 3            # 只试了一次


def test_send_reopens_a_session_the_base_unloaded(wired):
    """基座卸了这一条会话的运行时（闲置太久）：重新续上再发一次。重新续会话也在启动保护里——
    基座给它重新建运行时会再读一遍共享的子代理状态文件。"""
    s = wired.session(model="glm-5.3", session_id="zc-old-9")
    s.start()
    c = s._zc
    n = [0]

    def _unloaded(params):
        n[0] += 1
        if n[0] == 1:
            raise ZP.ZcodeProtoError(-32004, "Session is not available", method="session/send")
        return {}
    c.script["session/send"] = _unloaded
    assert s.send_message("hi") == (True, None)
    assert c.order() == ["session/resume", "session/setModel", "session/setThoughtLevel",
                         "session/subscribe",                    # 起进程
                         "session/send",                         # 被拒：会话不可用
                         "session/resume", "session/setModel", "session/setThoughtLevel",
                         "session/subscribe", "session/send"]    # 重新续上再发
    assert n[0] == 2 and s.session_id == "zc-old-9"
    assert len(wired.subagent_scopes) == 2, "起进程一次、重新续会话一次，都在启动保护里"
    assert wired.subagent_scopes[1]["profile"] is (s._launch or {}).get("profile"), "重续按这个进程启动时的方案"


def test_a_send_that_stays_refused_after_the_reopen_reports_failure(wired):
    """重新续上之后基座还是不收（续会话也没了就开新的）：只重发一次，如实报发送失败，
    不无限重试；回落开的新会话照常登记。"""
    s = wired.session(session_id="zc-old-9")
    s.start()
    c = s._zc
    c.script["session/send"] = _refused(-32004, "Session is not available", "session/send")
    c.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")
    ok, err = s.send_message("hi")
    assert ok is False and "发送失败" in err and s.busy is False and s._turn_id is None
    assert c.order()[-4:] == ["session/resume", "session/create", "session/subscribe",
                              "session/send"]      # 重新续上（被拒→开新的）之后只重发一次
    assert c.order().count("session/send") == 2
    assert s.lineage == ["zc-old-9"] and s.session_id == "zc-new-1"


# ---------------------------------------------------------------- 回合的忙闲与收口

def test_a_turn_runs_and_closes_on_the_base_events(wired):
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("hi")
    seq = _Seq(sid=s.session_id)
    c.push(*_ran(seq, "t1", "你好。"))
    evs = _evs(s)
    # 自始至终一个回合头（发送占的位就是基座的这个回合）；终态把回合收了
    assert _kinds(s).count("turn_started") == 1 and "turn_hold" not in _kinds(s)
    assert [e.get("kind") for e in evs if e.get("kind") in ("turn_started", "user_echo")] \
        == ["turn_started", "user_echo"] and "turn_complete" in _kinds(s)
    assert s.busy is False and s._turn_id is None and s.alive is True
    res = s.last_result
    assert res["type"] == "result" and res["is_error"] is False and res["result"] == "你好。"
    assert res["usage"] == _SNAKE                          # 输入口径：总输入扣掉缓存读再加回来
    assert res["modelUsage"] == {"zhipu/glm-5.3-flash": {"contextWindow": 1048576}}
    # 此刻上下文：读的是单次请求的输入侧（总输入 120 = 新输入 20 + 缓存读 100）
    assert s.ctx_used_live == 120 and s.live_model == "zhipu/glm-5.3-flash"
    assert c.closed is False
    c.notify("state.updated", {"sessionId": s.session_id, "reason": "prompt_completed"})
    assert s._zcode_idle is True
    assert s.send_message("再来")[0] is True


def test_the_context_reading_follows_a_step_that_only_calls_tools(wired):
    """模型一步只调了工具（思考关着、没有正文）：这一步过后上下文读数就是它的用量，不等
    下一步出了正文才跟上——读数滞后一步的话，超窗判定看到的是上一步的上下文。"""
    s = wired.session()
    s.start()
    s.send_message("查一下")
    seq = _Seq(sid=s.session_id)
    s._zc.push(seq.turn("t1", "查一下"), seq.request("t1"),
               seq.stream("tool_call", "m1", "t1", toolCallId="c1", toolName="Bash", input={"command": "ls"}),
               seq.complete("t1", "", {"inputTokens": 300, "outputTokens": 5,
                                       "cacheReadTokens": 0, "cacheWriteTokens": 0},
                            stopReason="tool-calls", toolCallCount=1),
               seq.ev("tool.updated", {"toolCallId": "c1", "assistantMessageId": "m1", "toolName": "Bash",
                                       "inputOmitted": True, "inputRef": "model_stream", "kind": "scheduled"}, "t1"))
    assert s.ctx_used_live == 300 and s.busy is True


def test_a_turn_the_base_opens_by_itself_adopts_the_session(wired):
    """后台任务完成的通知把会话叫醒：没人发消息，会话却要报忙、开一个来源是后台的回合。"""
    s = wired.session()
    s.start()
    c = s._zc
    seq = _Seq(sid=s.session_id)
    note = "<task-notification><task-id>agent-1</task-id><status>completed</status>" \
           "<result>查到了</result></task-notification>"
    c.push(seq.turn("t9", note, inputSource="background_task"), seq.request("t9"),
           seq.stream("text_delta", "m9", "t9", "结"))
    assert s.busy is True and s._turn_id
    heads = _of_kind(s, "turn_started")
    assert len(heads) == 1 and heads[0]["origin"] == "backgroundResult"
    assert "user_echo" not in _kinds(s)                   # 不是用户说的：不画气泡
    assert [e["text"] for e in _of_kind(s, "sysnote")] == [note]   # 通知原文留一行
    assert _of_kind(s, "sysnote")[0]["turn"] == s._turn_id


def test_a_cancelled_turn_stops_the_turn_and_keeps_the_process(wired):
    """用户点了停止：请基座停掉这一回合，收口由「已取消」的终态驱动；进程不死。"""
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("hi")
    seq = _Seq(sid=s.session_id)
    c.push(seq.turn("t1", "hi"), seq.request("t1"), seq.stream("text_delta", "m1", "t1", "还没"))
    assert s.interrupt() == (True, None)
    _until(lambda: c.called("session/stop"))
    assert s.busy is True                            # 终态还没来：回合仍在跑
    c.push(seq.ev("turn.completed", {"resultType": "cancelled", "duration": 30}, "t1"))
    kinds = _kinds(s)
    assert "turn_complete" not in kinds and "interrupted" in kinds
    stopped = _of_kind(s, "turn_error")[-1]
    assert stopped.get("stopped") is True and "brief" not in stopped
    assert s.busy is False and s._turn_id is None
    assert s.last_result is None                     # 取消不是结论：不留 result 帧
    assert c.closed is False and c.alive and s.alive is True
    c.notify("state.updated", {"sessionId": s.session_id, "reason": "prompt_completed"})
    assert s.send_message("再来")[0] is True         # 会话接着用


def test_stop_falls_back_to_killing_when_the_base_never_confirms(wired, monkeypatch):
    """基座不推「已取消」（卡死、停不掉）：等不到就收掉进程——中断必须停。"""
    from src.harness import session as sm
    monkeypatch.setattr(sm, "_STOP_WAIT_S", 0.2)
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("hi")
    c.push(_Seq(sid=s.session_id).turn("t1", "hi"))
    s.interrupt()
    _until(lambda: c.closed and s._turn_id is None)
    assert c.called("session/close") == [{"sessionId": s.session_id}]
    assert s.alive is False and s.busy is False and s._turn_id is None
    assert _of_kind(s, "turn_error")[-1].get("stopped") is True
    assert "interrupted" in _kinds(s)


@pytest.mark.parametrize("how", ["completed", "failed"])
def test_an_error_turn_closes_with_the_base_reason(wired, how):
    """出错的回合：结果帧照常记账（下游读 is_error 与原因），收口把基座的原话带上。"""
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("hi")
    seq = _Seq(sid=s.session_id)
    if how == "completed":
        c.push(seq.turn("t1", "hi"), seq.request("t1"),
               seq.ev("turn.completed", {"resultType": "error_max_turns",
                                         "response": "达到最大轮数", "duration": 9, "usage": _U}, "t1"))
        why = "达到最大轮数"
    else:
        c.push(seq.turn("t1", "hi"), seq.request("t1"),
               seq.ev("turn.failed", {"error": {"message": "上游返回 400"}}, "t1"))
        why = "上游返回 400"
    assert s.last_result["is_error"] is True and s.last_result["result"] == why
    kinds = _kinds(s)
    assert "turn_complete" not in kinds and "exit" not in kinds
    err = _of_kind(s, "turn_error")[-1]
    assert err.get("brief") == why and err.get("stopped") is None
    assert s.busy is False and s._turn_id is None and s.alive is True and c.closed is False


def test_a_background_subagent_does_not_hold_the_turn(wired):
    """后台子代理在飞不锁回合（用户令「改成和zcode原版一样，不锁死大回合」）：主链的终态到了
    照常收口，新消息能接着发；后台子代理跑完后基座自己开的结果回合另开一个回合头，登记在
    它停下那一刻摘掉。"""
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("派个子代理去查")
    seq = _Seq(sid=s.session_id)
    child = s.session_id + "::agent-1"
    c.push(seq.turn("t1", "派个子代理去查"), seq.request("t1"),
           seq.ev("session.updated", {"agentId": "agent-1", "childSessionId": child,
                                      "parentToolCallId": "call_sub", "agentType": "Explore",
                                      "description": "查资料", "background": True}, "t1"),
           seq.complete("t1", "已派出", _U),
           seq.ev("turn.completed", {"resultType": "success", "response": "已派出",
                                     "duration": 5, "usage": _U}, "t1"))
    assert "turn_complete" in _kinds(s) and "turn_hold" not in _kinds(s)
    assert s.busy is False and s._turn_id is None
    assert s._bg_tasks and s.bg_busy() is True      # 回合收了，登记还在
    started = _of_kind(s, "subagent_started")[-1]
    assert started["tid"] == "call_sub" and started["aid"] == "agent-1" and started["bg"] is True
    # 后台在飞不挡新消息：接着发、接着收
    assert s.send_message("再问一句") == (True, None)
    c.push(seq.turn("t1b", "再问一句"), seq.complete("t1b", "好", _U),
           seq.ev("turn.completed", {"resultType": "success", "response": "好",
                                     "duration": 2, "usage": _U}, "t1b"))
    assert s.busy is False and s._turn_id is None and s._bg_tasks
    # 通知把会话叫醒：另开一个回合头，来源是后台结果，和用户发的回合一样正常收
    note = "<task-notification><task-id>agent-1</task-id><status>completed</status>" \
           "<result>查到了</result></task-notification>"
    c.push(seq.turn("t2", note, inputSource="background_task"),
           seq.complete("t2", "查到了", _U),
           seq.ev("turn.completed", {"resultType": "success", "response": "查到了",
                                     "duration": 3, "usage": _U}, "t2"))
    assert _kinds(s).count("turn_started") == 3
    assert _of_kind(s, "turn_started")[-1]["origin"] == "backgroundResult"
    assert s.busy is False and s._turn_id is None
    c.push(seq.ev("session.updated", {"agentId": "agent-1", "childSessionId": child,
                                      "parentToolCallId": "call_sub", "status": "completed",
                                      "totalDurationMs": 1000, "totalTokens": 50,
                                      "totalToolUseCount": 2}, "t1"))
    done = _of_kind(s, "subagent_result")[-1]
    assert done["ok"] is True and done["stopped"] is False and done["brief"] == "查到了"
    assert not s._bg_tasks and s.bg_busy() is False
    assert s.busy is False and "turn_hold" not in _kinds(s)


def test_a_stopped_subagent_unregisters_before_the_notice_turn_arrives(wired):
    """顺序反过来——子代理先停、通知回合后到：登记在停下的那一刻就摘；通知回合照常开、照常收。"""
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("派个子代理去查")
    seq = _Seq(sid=s.session_id)
    child = s.session_id + "::agent-2"
    c.push(seq.turn("t1", "派个子代理去查"),
           seq.ev("session.updated", {"agentId": "agent-2", "childSessionId": child,
                                      "parentToolCallId": "call_sub", "agentType": "Explore",
                                      "description": "查资料", "background": True}, "t1"),
           seq.ev("turn.completed", {"resultType": "success", "response": "已派出",
                                     "duration": 5, "usage": _U}, "t1"))
    assert s.busy is False and s._bg_tasks
    c.push(seq.ev("session.updated", {"agentId": "agent-2", "childSessionId": child,
                                      "parentToolCallId": "call_sub", "status": "stopped",
                                      "totalDurationMs": 1000}, "t1"))
    done = _of_kind(s, "subagent_result")[-1]
    assert done["ok"] is False and done["stopped"] is True     # 被停不算失败
    assert not s._bg_tasks and s.bg_busy() is False
    note = "<task-notification><task-id>agent-2</task-id><status>stopped</status></task-notification>"
    c.push(seq.turn("t2", note, inputSource="background_task"),
           seq.ev("turn.completed", {"resultType": "success", "response": "子代理已停",
                                     "duration": 3, "usage": _U}, "t2"))
    assert s.busy is False and s._turn_id is None
    assert _kinds(s).count("turn_started") == 2 and "turn_hold" not in _kinds(s)


def test_the_runtime_flag_follows_the_base_lifecycle(wired):
    """基座卸了这一条会话的运行时：标志翻真（子代理状态的判定按进程不在办）；出错的运行时说一声。
    重新续上：标志清回、记下新运行时的时刻——旧运行时里在飞的子代理成了前代，翻不回在跑。"""
    s = wired.session()
    s.start()
    c = s._zc
    assert s._zcode_runtime_gone is False and s._zcode_runtime_started_ms > 0
    t_open = s._zcode_runtime_started_ms
    c.notify("session/lifecycle/changed", {"state": "unloaded"})
    assert s._zcode_runtime_gone is True and "sysnote" not in _kinds(s)
    c.notify("session/lifecycle/changed", {"state": "faulted", "lastError": "boom"})
    assert s._zcode_runtime_gone is True
    assert _of_kind(s, "sysnote")[-1]["text"].startswith("ZCode 基座的会话运行时出错")
    # 活着的那些状态不上报：标志不动
    s._zcode_runtime_gone = False
    c.notify("session/lifecycle/changed", {"state": "running"})
    assert s._zcode_runtime_gone is False and _kinds(s).count("sysnote") == 1
    # 重新续上：新运行时建起来
    s._zcode_runtime_gone = True
    s._zcode_reopen(c)
    assert s._zcode_runtime_gone is False and s._zcode_runtime_started_ms >= t_open
    assert c.called("session/subscribe"), "续上之后要重新订阅"
    # 订阅失败也不留「已卸」：标志与代锚点在订阅之前就记好了（订阅请求在基座那头会排队、也会失败）
    s._zcode_runtime_gone = True
    s._zcode_runtime_started_ms = 1        # 旧锚点作废：逼它重记，断言不靠时钟粒度区分新旧

    def _boom(_params):
        raise RuntimeError("subscribe rejected")
    c.script["session/subscribe"] = _boom
    s._zcode_reopen(c)
    assert s._zcode_runtime_gone is False, "订阅抛了：运行时已经续上，标志照样清回"
    assert s._zcode_runtime_started_ms > 1, "锚点在订阅之前就记了（订阅抛了也记）"
    # 会话已经不在运行：通知早退，标志不动（那时走的是「进程不在」的判死路，不靠它）
    s._zcode_runtime_gone = False
    s.alive = False
    try:
        c.notify("session/lifecycle/changed", {"state": "unloaded"})
        assert s._zcode_runtime_gone is False
    finally:
        s.alive = True


def test_a_background_shell_is_listed_while_it_runs(wired):
    s = wired.session()
    s.start()
    c = s._zc
    seq = _Seq(sid=s.session_id)
    c.push(seq.ev("session.updated", {"taskKind": "bash", "taskId": "bash-1", "toolCallId": "call_b",
                                      "status": "running", "command": "sleep 100",
                                      "description": "等一会儿"}, "t1"))
    started = _of_kind(s, "bg_shell_started")[-1]
    assert started["tid"] == "call_b" and started["cmd"] == "sleep 100"
    assert s.bg_busy() is True and not s._bg_tasks      # 后台命令不进子代理登记表
    c.push(seq.ev("session.updated", {"taskKind": "bash", "taskId": "bash-1", "toolCallId": "call_b",
                                      "status": "completed", "completedAt": 1,
                                      "outputTail": "done"}, "t1"))
    done = _of_kind(s, "bg_shell_done")[-1]
    assert done["tid"] == "call_b" and done["ok"] is True and done["brief"] == "done"
    assert done["desc"] == "等一会儿" and s.bg_busy() is False


def test_the_child_stream_goes_to_its_own_projection(wired, monkeypatch):
    """子会话的事件不进主窗：一行行递给子投影（按代理号归档），不落主会话的事件日志。"""
    from src.harness import v4hub
    seen = []
    monkeypatch.setattr(v4hub, "v4_sub_ingest", lambda sid, aid, obj: seen.append((sid, aid, obj)) or True)
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("派个子代理去查")
    seq = _Seq(sid=s.session_id)
    child = s.session_id + "::agent-3"
    c.push(seq.turn("t1", "派个子代理去查"),
           seq.ev("session.updated", {"agentId": "agent-3", "childSessionId": child,
                                      "parentToolCallId": "call_sub", "agentType": "Explore",
                                      "description": "查资料"}, "t1"))
    before = len(_evs(s))
    sub = _Seq(sid=child)
    c.push(sub.turn("c1", "去查"), sub.request("c1", source="subagent"),
           sub.stream("text_delta", "cm", "c1", "查"),
           sub.complete("c1", "查完了", _U, querySource="subagent"))
    assert seen and {aid for _sid, aid, _o in seen} == {"agent-3"}
    assert all(sid == WSID for sid, _aid, _o in seen)
    rows = [o for _sid, _aid, o in seen]
    assert [o["type"] for o in rows] == ["user", "assistant"]      # 起跑一行、定稿一行
    assert rows[-1]["message"]["content"][0]["text"] == "查完了"
    assert len(_evs(s)) == before                           # 主窗一行不多


def test_another_sessions_notification_is_ignored(wired):
    """同一个基座进程里别的会话的通知不许动这一条会话。"""
    s = wired.session()
    s.start()
    c = s._zc
    s._zcode_idle = False
    c.notify("state.updated", {"sessionId": "zc-other", "reason": "prompt_completed"})
    assert s._zcode_idle is False
    c.notify("session/lifecycle/changed", {"sessionId": "zc-other", "state": "faulted",
                                           "lastError": "boom"})
    assert not _of_kind(s, "sysnote")


def test_a_faulted_runtime_is_told_to_the_user(wired):
    s = wired.session()
    s.start()
    s._zc.notify("session/lifecycle/changed", {"sessionId": s.session_id, "state": "faulted",
                                               "lastError": "模型配置坏了"})
    notes = _of_kind(s, "sysnote")
    assert notes and "模型配置坏了" in notes[-1]["text"]


# ------------------------------------------------- 原生提问（基座内置的 AskUserQuestion）

# 基座反向请求的原样（实跑录下来的形态，只换了具体内容）：没有 title，options[].value 就是
# label，题面在 input 里另有一份
_ASK_Q = [{"question": "用哪个方案？", "header": "方案", "multiSelect": False,
           "options": [{"label": "A", "value": "A", "description": "快"},
                       {"label": "B", "value": "B", "description": "稳"}]}]
_ASK = {"requestId": "req-1", "sessionId": "sess_1", "turnId": "turn_1", "toolCallId": "call_1",
        "toolName": "AskUserQuestion", "schema": {"toolName": "AskUserQuestion"},
        "prompt": "Tool AskUserQuestion requires user interaction",
        "input": {"questions": [{"question": "用哪个方案？", "header": "方案", "multiSelect": False,
                                 "options": [{"label": "A", "description": "快"},
                                             {"label": "B", "description": "稳"}]}]},
        "questions": _ASK_Q}
_PERM = "perm_e7fba23a-ed0c-4dda-9d18-33668777d503"      # 基座发的请求号就长这样
_USER_STOPPED = ("用户中止了本轮操作，这个问题没有作答。"
                 "不要替用户做选择，等用户的下一条指令。")


def _ask_in_thread(c, params, rid):
    """基座的反向请求在它自己的线程上等答：这里照样另起线程，用例这边当用户。"""
    box = []
    threading.Thread(target=lambda: box.append(c.on_user_input(params, rid)), daemon=True).start()
    return box


def _fast_poll(monkeypatch):
    """提问的等待一跳改成毫秒级。只动轮询间隔、不动等待上限：收场的几条路不该被超时抢先。"""
    from src.harness import session as sm
    monkeypatch.setattr(sm, "_ASK_POLL_S", 0.01)


def _ask_in_a_turn(wired, monkeypatch, **kw):
    """一个跑着的回合里模型问了用户一个问题：返回 (会话, 基座, 装基座那头应答的盒子)。"""
    _fast_poll(monkeypatch)
    s = wired.session(**kw)
    s.start()
    s.send_message("hi")
    box = _ask_in_thread(s._zc, dict(_ASK, requestId=_PERM), 77)
    _until(lambda: s.ask is not None)
    return s, s._zc, box


def test_the_native_question_becomes_the_same_ask_card(wired):
    """模型调了基座内置的提问：转成同一张提问卡片（前端照旧画），用户的答案交回基座。"""
    s = wired.session()
    s.start()
    c = s._zc
    box = _ask_in_thread(c, _ASK, 77)
    _until(lambda: s.ask is not None)
    assert s.ask["req_id"] == "zq-req-1" and s.ask["questions"] == _ASK["questions"]
    assert _of_kind(s, "ask")[-1]["req_id"] == "zq-req-1"     # 前端靠这一帧画卡片
    assert s.ask["title"] == "方案"                            # 反向请求里没有 title：取第一问的短标签
    assert _of_kind(s, "ask")[-1]["title"] == "方案"
    assert box == []                                          # 用户没答：基座那头还等着
    assert s.ask_answer("zq-req-1", {"用哪个方案？": "B"})
    _until(lambda: box)
    assert box[0] == ("result", {"action": "accept",
                                 "content": {"answers": {"用哪个方案？": "B"}}})


@pytest.mark.parametrize("params,questions,want", [
    ({"title": " 自带的标题 "}, [_ASK_Q[0]], "自带的标题"),        # 请求里带了 title 就用它
    ({}, _ASK_Q, "方案"),                                         # 单题：第一问的短标签
    ({}, _ASK_Q * 2, "方案 等 2 题"),                              # 多题：标出题数
    ({}, [{"question": "没有短标签", "options": []}], "模型需要你拍板"),   # 连短标签都没有：退回泛称
    ({}, [{"header": "   "}], "模型需要你拍板"),
    ({}, [], "模型需要你拍板"),
    ({}, [{"header": "长" * 60}], "长" * 40),                      # 标题一行放得下
])
def test_the_question_card_is_titled_after_its_first_question(params, questions, want):
    """原生提问的参数表里没有 title（strict）。标题取第一问的短标签，多题标出题数；
    实在取不到才是一句泛称。"""
    from src.harness import session as sm
    assert sm._ASK_FALLBACK_TITLE == "模型需要你拍板"
    assert sm._ask_title(params, questions) == want


def test_stopping_the_turn_tells_the_base_the_user_cancelled(wired, monkeypatch):
    """提问挂着的时候用户点了停止、基座报回合被取消：卡片收走，给基座的说法是「用户中止了
    本轮操作」。不许说成「没人答、你自行继续」——那等于替用户把没确认的事放行了。"""
    s, c, box = _ask_in_a_turn(wired, monkeypatch)
    seq = _Seq(sid=s.session_id)
    c.push(seq.turn("t1", "hi"), seq.request("t1"), seq.stream("text_delta", "m1", "t1", "先问一下"))
    assert s.interrupt() == (True, None)
    _until(lambda: c.called("session/stop"))
    c.push(seq.ev("turn.completed", {"resultType": "cancelled", "duration": 30}, "t1"))
    done = _of_kind(s, "ask_done")
    assert len(done) == 1 and done[0]["answer"] == {"_cancelled": True}    # 前端据这一帧收卡
    assert s.ask is None
    _until(lambda: box)
    assert box[0] == ("result", {"action": "cancel", "reason": _USER_STOPPED})
    assert c.closed is False and s.alive is True and s.busy is False


def test_killing_the_base_because_it_would_not_stop_still_answers_cancel(wired, monkeypatch):
    """基座不推「已取消」、等不到就收进程：进程都要没了，在途的提问按「这一轮交互已经
    结束」收场——不会落到超时那一句「没人答、你自行继续」。"""
    from src.harness import session as sm
    monkeypatch.setattr(sm, "_STOP_WAIT_S", 0.2)
    s, c, box = _ask_in_a_turn(wired, monkeypatch)
    c.push(_Seq(sid=s.session_id).turn("t1", "hi"))
    assert s.interrupt() == (True, None)
    _until(lambda: c.closed and box)
    assert box[0][1]["action"] == "cancel" and "这一轮交互已经结束" in box[0][1]["reason"]
    assert s.ask is None


def test_closing_the_process_while_a_question_is_open_says_so(wired, monkeypatch):
    """闲置回收、关会话这些计划内的收进程：提问跟着收掉，说法是「这一轮交互已经结束」。"""
    s, c, box = _ask_in_a_turn(wired, monkeypatch)
    s.kill_proc()
    _until(lambda: box)
    assert box[0][1]["action"] == "cancel" and "这一轮交互已经结束" in box[0][1]["reason"]
    assert s.ask is None and c.closed


def test_a_question_that_nobody_answers_times_out(wired, monkeypatch):
    """等满时限没人答：回绝并说明原因（不回的话回合永远卡在这里）。confirm 下绝不能引导
    模型自行继续执行本该确认的写操作。"""
    from src.harness import session as sm
    _fast_poll(monkeypatch)
    monkeypatch.setattr(sm, "_ASK_WAIT_S", 0.05)
    s = wired.session()
    s.start()
    box = _ask_in_thread(s._zc, _ASK, 77)
    _until(lambda: s.ask is not None)
    _until(lambda: box)
    assert box[0] == ("result", {"action": "decline",
                                 "reason": "用户长时间未作答，请自行按最优方案继续，并在回复中说明你的选择。"})
    s2 = wired.session(permission="confirm")
    s2.start()
    box2 = _ask_in_thread(s2._zc, dict(_ASK, requestId="req-c"), 78)
    _until(lambda: box2)
    assert box2[0][1]["action"] == "decline" and "不要执行任何会产生写入" in box2[0][1]["reason"]


def test_a_question_replaced_by_a_newer_one_says_so(wired, monkeypatch):
    """同一时刻只有一张卡：新的提问把旧的换掉，旧的按「已被新的提问取代」回绝，新的照常等答。"""
    s, c, box = _ask_in_a_turn(wired, monkeypatch)
    newer = _ask_in_thread(c, dict(_ASK, requestId="req-2"), 78)
    _until(lambda: s.ask is not None and s.ask["req_id"] == "zq-req-2")
    _until(lambda: box)
    assert box[0][1]["action"] == "decline" and "被新的提问取代" in box[0][1]["reason"]
    assert newer == []
    assert s.ask_answer("zq-req-2", {"用哪个方案？": "A"})
    _until(lambda: newer)
    assert newer[0][1]["action"] == "accept"


def test_the_base_is_told_not_to_answer_the_question_by_itself(wired):
    """基座每回合来问一次运行时偏好：宿主回的那份里「提问超时自动继续」必须是关的，否则
    基座几分钟后就替用户把问题答了（这一条回「不认识」它也按开启算）。会话起客户端时
    不覆盖这份偏好；原生提问经协议层的默认表走到会话的回调，答案按基座认的形状交回。"""
    s = wired.session()
    s.start()
    c = s._zc
    assert c.runtime_prefs is None                        # 没有覆盖协议模块那份默认偏好
    table = ZP.default_handlers(on_user_input=c.on_user_input, runtime_prefs=c.runtime_prefs)
    kind, prefs = table["session/requestRuntimePreferences"]({})
    assert kind == "result" and prefs == ZP.RUNTIME_PREFS
    assert prefs["askUserQuestionAutoResolutionEnabled"] is False
    assert prefs["nativeSearchEnhancementsEnabled"] is True   # 基座必填的一项：漏了整个应答被判非法
    box = []
    live = dict(_ASK, requestId=_PERM)
    threading.Thread(target=lambda: box.append(table["interaction/requestUserInput"](live, "server-1")),
                     daemon=True).start()
    _until(lambda: s.ask is not None)
    assert s.ask["req_id"] == "zq-" + _PERM and s.ask["title"] == "方案"
    assert s.ask_answer(s.ask["req_id"], {"用哪个方案？": "A"})
    _until(lambda: box)
    assert box[0] == ("result", {"action": "accept", "content": {"answers": {"用哪个方案？": "A"}}})


def test_other_interactions_are_declined_at_once(wired):
    """计划审批、MCP 表单这些宿主接不了：立刻回绝；摘掉的旧客户端上的提问同样。"""
    s = wired.session()
    s.start()
    c = s._zc
    out = c.on_user_input({"toolName": "ExitPlanMode", "questions": [{"question": "计划行吗"}]}, 5)
    assert out == ("result", {"action": "decline", "reason": "宿主不支持这一类交互：ExitPlanMode"})
    assert s.ask is None and c.called("session/send") == []
    bad = c.on_user_input({"toolName": "AskUserQuestion", "questions": []}, 6)
    assert bad[1]["action"] == "decline"
    s.kill_proc()
    late = c.on_user_input(dict(_ASK, requestId="req-9"), 7)
    assert late[1]["action"] == "decline" and s.ask is None


# ---------------------------------------------------------------- 进程的生死

def test_killing_the_session_closes_it_on_the_base(wired):
    """计划内的收进程（关会话、闲置回收）：请基座卸掉这一条会话的运行时、收客户端，
    看守线程收尾时说一声「进程已结束（发送消息将自动恢复）」；摘掉之后基座再推什么
    也不进会话流。"""
    s = wired.session()
    s.start()
    c = s._zc
    before = len(_evs(s))
    s.kill_proc()
    assert c.called("session/close") == [{"sessionId": s.session_id}] and c.closed
    assert s.alive is False and s._zc is None and s._proc is None and s._ztr is None
    n = len(_evs(s))
    c.push(_Seq(sid=s.session_id).turn("t-late", "迟到的"))
    c.on_stderr("迟到的 stderr")
    assert len(_evs(s)) == n                          # 摘掉之后残帧不进会话流
    _until(lambda: _of_kind(s, "exit"))              # 看守线程半秒一跳，收尾时说的那一声
    assert _of_kind(s, "exit")[-1]["text"] == "会话进程已结束（发送消息将自动恢复）"


def test_a_planned_restart_says_nothing(wired):
    """切模型、引导词热更这类马上要拉起来的重启（quiet）：不弹「进程已结束」吓人。"""
    s = wired.session()
    s.start()
    c = s._zc
    before = len(_evs(s))
    s.kill_proc(quiet=True)
    assert c.closed and s.alive is False
    time.sleep(0.8)                                  # 等看守线程跳过这一拍
    assert not [e for e in _evs(s)[before:] if e.get("kind") == "exit"]


def test_an_unexpected_exit_of_the_base_closes_the_session_and_it_comes_back(wired):
    """基座进程没了（崩溃、被外部结束）：回合按出错收尾、说一声进程已结束；下一条消息
    之前重新拉起来、续同一个会话。"""
    from src.harness import session as sm
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("hi")
    c.push(_Seq(sid=s.session_id).turn("t1", "hi"))
    c.alive = False
    _until(lambda: not s.alive and s._proc is None)      # 等看守线程收完尾
    assert s._zc is None and s._proc is None and s.busy is False and s._turn_id is None
    assert _kinds(s)[-2:] == ["turn_error", "exit"]
    assert _of_kind(s, "turn_error")[-1]["brief"] == sm.TURN_ERROR_BRIEF   # 基座没给原因：通用文案
    assert s.send_message("再来") == (False, "会话进程已退出")
    assert s.revive_if_dead() is True and s.alive is True
    fresh = wired.clients[-1]
    assert fresh.order() == ["session/resume", "session/subscribe"]
    assert fresh.called("session/resume")[0]["sessionId"] == s.session_id
    assert s._proc is fresh.proc and s._zc is fresh


def test_the_base_stderr_is_shown_unless_it_is_benign(wired):
    s = wired.session()
    s.start()
    c = s._zc
    c.on_stderr("[warn] 模型配置里有一项对不上")
    c.on_stderr("unrecognized_model: Lanz-worker")
    texts = [e["text"] for e in _evs(s) if e.get("kind") == "raw"]
    assert texts == ["[warn] 模型配置里有一项对不上"]
    assert "unrecognized_model: Lanz-worker" in list(s._stderr_tail)   # 取证缓冲全量留痕


_ENTRY = ("http://127.0.0.1:37349/r/2b8939917b", "e" * 40)    # 重试代理的入口：地址带方案的标签，令牌
_UPSTREAM = "https://open.bigmodel.cn/api/anthropic"          # 这一家真实的上游（代理往这儿转发）
_DUMP = ("APICallError [AI_APICallError]: Cannot connect to API: connect ECONNREFUSED 127.0.0.1:37349\n"
         "  cause: Error: connect ECONNREFUSED 127.0.0.1:37349\n"
         "  url: '%s/v1/messages',\n"
         "  requestHeaders: { 'x-api-key': '%s' }" % (_ENTRY[0], _ENTRY[1]))


def _entry_session(wired, monkeypatch, upstream=_UPSTREAM):
    """活着的一条会话，手里是重试代理的入口；还原出来的上游由用例定（空串 = 还原不出来）。"""
    from src.harness import launch_cfg as lc
    s = wired.session()
    s.start()
    s._launch = dict(s._launch or {}, via="route", entry=_ENTRY)
    monkeypatch.setattr(lc, "real_base_url", lambda prof: upstream)
    return s


def _raw_texts(s):
    return [e["text"] for e in _evs(s) if e.get("kind") == "raw"]


def test_the_base_stderr_shows_the_upstream_where_the_base_printed_the_proxy_entry(wired, monkeypatch):
    """基座连不上 API 时把整份请求连地址打到 stderr：地址是重试代理的入口（带这条会话所属
    方案的标签），请求头里是入口令牌。入口不上界面——地址换成上游的真实地址（代理就是往
    那儿转发的），令牌抹掉；单说本机端口的那半句是基座的原话，照留；取证缓冲留的是原行。"""
    s = _entry_session(wired, monkeypatch)
    s._zc.on_stderr(_DUMP)
    raw = _raw_texts(s)
    assert raw == [_DUMP.replace(_ENTRY[0], _UPSTREAM).replace(_ENTRY[1], "[入口令牌]")]
    assert _ENTRY[0] not in raw[0] and _ENTRY[1] not in raw[0] and "/r/" not in raw[0]
    assert raw[0].count("ECONNREFUSED 127.0.0.1:37349") == 2
    assert list(s._stderr_tail) == [_DUMP]


def test_an_entry_that_cannot_be_restored_is_still_never_shown(wired, monkeypatch):
    """还原不出上游的地址——这一家没有模板地址、或者读方案表时出错：不给地址，也不给入口；
    令牌照抹。读方案表出错说一声，不往会话流里说。"""
    from src.harness import launch_cfg as lc
    s = _entry_session(wired, monkeypatch, upstream="")
    s._zc.on_stderr(_DUMP)
    assert _raw_texts(s) == [_DUMP.replace(_ENTRY[0], "重试代理入口").replace(_ENTRY[1], "[入口令牌]")]

    def _broken(_prof):
        raise OSError("方案表读不了")

    monkeypatch.setattr(lc, "real_base_url", _broken)
    shown = s._entry_shown("地址 " + _ENTRY[0] + " 令牌 " + _ENTRY[1])
    assert shown == "地址 重试代理入口 令牌 [入口令牌]"


def test_a_session_without_an_entry_is_left_alone(wired):
    """直连的会话手里没有入口，没有方案更没有：基座打到 stderr 的地址就是这一家的，原样；
    良性的行照旧不进会话流。"""
    s = wired.session()
    s.start()
    for launch in ({"via": "direct", "entry": None}, None):
        s._launch = launch
        assert s._entry_shown(_DUMP) == _DUMP
    s._launch = {"via": "direct", "entry": None}
    s._zc.on_stderr(_DUMP)
    s._zc.on_stderr("unrecognized_model: x")
    assert _raw_texts(s) == [_DUMP]


def test_the_process_exit_log_line_never_carries_the_proxy_entry(wired, monkeypatch, caplog):
    """进程退出时落日志的 stderr 尾巴与会话流走同一个清洗：基座连不上 API 时把入口连整份请求打到
    stderr，进程随后退出——日志里是上游的真实地址、令牌抹掉；单说本机端口的那半句照留。取证缓冲里
    留的原行不动。"""
    s = _entry_session(wired, monkeypatch)
    s._zc.on_stderr(_DUMP)
    assert list(s._stderr_tail) == [_DUMP]
    other = types.SimpleNamespace(poll=lambda: 0)          # 不是当代进程：只落日志，不碰会话状态
    with caplog.at_level(logging.WARNING, logger="src.harness.session"):
        s._proc_exit(other, False)
    lines = [r.getMessage() for r in caplog.records if "会话进程退出" in r.getMessage()]
    assert len(lines) == 1, lines
    assert _ENTRY[0] not in lines[0] and _ENTRY[1] not in lines[0] and "/r/" not in lines[0], lines[0]
    assert _UPSTREAM + "/v1/messages" in lines[0] and "[入口令牌]" in lines[0]
    assert lines[0].count("ECONNREFUSED 127.0.0.1:37349") == 2
    assert list(s._stderr_tail) == [_DUMP], "取证缓冲留的原行不动"


def test_the_watch_thread_leaves_with_its_client(wired):
    """看守线程只认当代客户端：会话收掉之后它自己退出，不挂着空转。"""
    before = set(threading.enumerate())
    s = wired.session()
    s.start()
    watch = [t for t in threading.enumerate() if t not in before and t.name == "zcode-watch"]
    assert len(watch) == 1
    s.kill_proc()
    watch[0].join(timeout=3.0)
    assert not watch[0].is_alive()


# ---------------------------------------------------------------- 活跃时刻：只认真实活动

# 基座进程活着就会发的通知（方法名与键照实跑帧日志的形态，值是占位）。每一帧都不该让一个
# 闲置的会话显得「刚刚用过」
_HEARTBEATS = [
    ("process/resourceSample", {"arch": "x64", "cpuPercent": 1.5, "heapUsedKb": 1, "intervalMs": 60000,
                                "rssKb": 255664, "uptimeMinutes": 3}),
    ("v4/telemetry/event", {"eventId": "e-1", "eventSeq": 2, "kind": "turn.started",
                            "sessionId": "zc-new-1"}),
    ("v4/telemetry/model-request-metrics", {"sessionId": "zc-new-1"}),
    ("v4/conversation/contextCompositionChanged", {"sessionId": "zc-new-1", "revision": 1}),
    ("startup/storageState", {"phase": "ready", "sequence": 5}),
    ("process/mcpTelemetry", {"kind": "session_startup", "sessionId": "zc-new-1"}),
    ("session/lifecycle/changed", {"sessionId": "zc-new-1", "state": "ready"}),
    ("computer-use/operation-event", {"kind": "turn-completed", "sessionId": "zc-new-1"}),
    ("plugins/operationProgress", {"sessionId": "zc-new-1"}),
    ("state.updated", {"sessionId": "zc-new-1", "patch": {"mode": {"current": "yolo"}}, "scope": "session"}),
    ("state.updated", {"sessionId": "zc-other", "reason": "prompt_completed", "scope": "session"}),
]


@pytest.mark.parametrize("method,params,active", [
    ("session/event", {"sessionId": "s1", "type": "turn.started"}, True),
    ("session/event", {"sessionId": "sess_subagent_x", "type": "model.streaming"}, True),   # 子代理在干活
    ("session/event", None, True),
    ("state.updated", {"sessionId": "s1", "reason": "prompt_started"}, True),
    ("state.updated", {"reason": "prompt_failed"}, True),                  # 不带会话号的
    ("state.updated", {"sessionId": "other", "reason": "prompt_completed"}, False),
    ("state.updated", {"sessionId": "s1", "patch": {}}, False),           # 整块同步：没有 reason
    ("state.updated", None, False),
    ("process/resourceSample", {"sessionId": "s1"}, False),
    ("session/lifecycle/changed", {"sessionId": "s1", "state": "ready"}, False),
    ("v4/telemetry/event", {"sessionId": "s1"}, False),
    ("something/new/telemetry", {"sessionId": "s1"}, False),              # 名单之外的一律不算
])
def test_what_counts_as_activity(method, params, active):
    from src.harness import session as sm
    assert sm._zcode_is_activity(method, params, "s1") is active


def test_heartbeats_and_telemetry_do_not_keep_the_session_alive(wired):
    """闲置回收与会话列表的活跃时间只认真实活动。基座活着就发的采样与遥测不许刷新它：
    否则 15 分钟的阈值永远到不了（资源采样每 60 秒一帧），闲置会话一律显示「刚刚」。"""
    s = wired.session()
    s.start()
    c = s._zc
    old = s.last_active - 16 * 60 * 1000
    s.last_active = old
    for method, params in _HEARTBEATS:
        c.notify(method, params)
    assert s.last_active == old                        # 连发十一帧，一刻没动
    # 对照：真实活动才刷新
    c.notify("state.updated", {"sessionId": s.session_id, "reason": "prompt_started", "scope": "session"})
    assert s.last_active > old
    s.last_active = old
    c.push(_Seq(sid=s.session_id).turn("t1", "hi"))
    assert s.last_active > old
    s.last_active = old
    c.notify("v4/telemetry/event", {"sessionId": s.session_id, "kind": "turn.started"})
    assert s.last_active == old                       # 回合的遥测影子也不算：活动本身已经由事件流记过


def test_an_idle_session_is_reaped_while_the_base_keeps_sampling(wired):
    """到点回收：采样没能把它续命。对照——同一刻有真实活动的会话不回收。"""
    from src.harness import lifecycle
    s = wired.session()
    s.start()
    c = s._zc
    s.last_active -= lifecycle._IDLE_KILL_S * 1000 + 1000
    c.notify("process/resourceSample", _HEARTBEATS[0][1])
    c.notify("process/resourceSample", _HEARTBEATS[0][1])
    lifecycle._idle_reap_sessions([s], int(time.time() * 1000))
    assert s.alive is False and c.closed
    assert c.called("session/close") == [{"sessionId": s.session_id}]
    fresh = wired.session()
    fresh.start()
    fresh.last_active -= lifecycle._IDLE_KILL_S * 1000 + 1000
    fresh._zc.notify("state.updated", {"sessionId": fresh.session_id, "reason": "prompt_completed"})
    lifecycle._idle_reap_sessions([fresh], int(time.time() * 1000))
    assert fresh.alive is True and fresh._zc.closed is False   # 对照：真实活动刷过，不回收


# ---------------------------------------------------------------- 回合的来源：发送时声明的

# 超窗续接那条消息的开头（它决定这一回合声明成 renew）：取真实的常量，文案改了用例跟着走
_RENEW_SEED = "，自动重开。以下是此前对话历史记录，请据此延续原有任务脉络："


def test_a_turn_that_starts_before_the_send_answer_opens_with_the_declared_origin(wired):
    """回合起跑事件抢在发送的应答之前到：那一刻开回合，用的是发送时声明的来源。超窗续接的
    回合记成 renew——按事件猜只能猜出 userInput（续接的那条是用户口径发出去的）。"""
    from src.harness import bridges
    s = wired.session()
    s.start()
    c = s._zc
    gate, entered = threading.Event(), threading.Event()

    def _slow(_params):
        entered.set()
        gate.wait(5.0)
        return {}
    c.script["session/send"] = _slow
    note = bridges.RENEW_NOTE_PREFIX + _RENEW_SEED
    box = []
    threading.Thread(target=lambda: box.append(s.send_message(note)), daemon=True).start()
    _until(entered.is_set)
    assert s.busy is True and s._turn_id is None and s._sending is True   # 占了忙，回合还没开
    c.push(_Seq(sid=s.session_id).turn("t1", note))     # 起跑事件先到
    assert s._turn_id is not None
    heads = _of_kind(s, "turn_started")
    assert len(heads) == 1 and heads[0]["origin"] == "renew"
    gate.set()                                          # 应答这才到
    _until(lambda: box)
    assert box == [(True, None)]
    assert _kinds(s).count("turn_started") == 1         # 应答到了也不重开
    assert s._pending_origin is None


def test_a_background_result_turn_that_starts_before_the_send_answer_keeps_its_own_origin(wired):
    """后台子代理完成的结果回合起跑抢在用户消息的发送应答之前、应答到了它还在跑：结果回合按事件的
    来源开（后台结果），不拿发送时声明的来源；用户这一条的回合排在它后面——发送落地时单槽被占，
    开不了、气泡也不画；结果回合正常收口时替它开（基座先结束当前回合才执行排队的消息）。两个
    回合头的来源各自是对的，用户气泡落在自己的回合里。"""
    s = wired.session()
    s.start()
    c = s._zc
    gate, entered = threading.Event(), threading.Event()

    def _slow(_params):
        entered.set()
        gate.wait(5.0)
        return {}
    c.script["session/send"] = _slow
    box = []
    threading.Thread(target=lambda: box.append(s.send_message("你好")), daemon=True).start()
    _until(entered.is_set)
    seq = _Seq(sid=s.session_id)
    c.push(seq.turn("t_bg", "<task-notification>做完了</task-notification>",
                    inputSource="background_task"))     # 结果回合抢在应答之前起跑
    _until(lambda: _of_kind(s, "turn_started"))
    heads = _of_kind(s, "turn_started")
    assert len(heads) == 1 and heads[0]["origin"] == "backgroundResult", heads
    assert s._pending_origin == "userInput", "声明没被结果回合拿走"
    gate.set()                                          # 应答到了，结果回合还在跑
    _until(lambda: box)
    assert box == [(True, None)]
    assert _kinds(s).count("turn_started") == 1 and "user_echo" not in _kinds(s), "单槽被占：用户回合还没开、气泡没画"
    assert s._pending_input is not None and s._sending is False
    c.push(seq.ev("turn.completed", {"response": "做完了", "resultType": "success", "duration": 9},
                  "t_bg"))                                   # 结果回合正常收口
    _until(lambda: _of_kind(s, "user_echo"))
    heads = _of_kind(s, "turn_started")
    assert [h["origin"] for h in heads] == ["backgroundResult", "userInput"], heads
    assert _of_kind(s, "user_echo")[-1]["text"] == "你好", "正常收口就替它开：起跑不来也有回显"
    assert s._pending_origin is None and s._pending_input is None and s.busy is True
    c.push(seq.turn("t_m", "你好"))                     # 本条消息自己的起跑：回合已经开着，不重开
    c.push(seq.ev("turn.completed", {"response": "好", "resultType": "success", "duration": 9}, "t_m"))
    _until(lambda: not s.busy)
    assert _kinds(s).count("turn_started") == 2


def test_a_message_waiting_for_its_own_turn_is_not_opened_when_the_turn_ends_stopped(wired):
    """单槽被占、气泡在等的时候前一个回合是被用户停掉的：不替它开——排队的那条会不会跟着取消没有
    保证；声明与气泡留着，等本条消息自己的起跑到了再开。"""
    s = wired.session()
    s.start()
    c = s._zc
    gate, entered = threading.Event(), threading.Event()

    def _slow(_params):
        entered.set()
        gate.wait(5.0)
        return {}
    c.script["session/send"] = _slow
    box = []
    threading.Thread(target=lambda: box.append(s.send_message("你好")), daemon=True).start()
    _until(entered.is_set)
    seq = _Seq(sid=s.session_id)
    c.push(seq.turn("t_bg", "<task-notification>做完了</task-notification>",
                    inputSource="background_task"))
    _until(lambda: _of_kind(s, "turn_started"))
    gate.set()
    _until(lambda: box)
    c.push(seq.ev("turn.completed", {"response": "", "resultType": "cancelled", "duration": 9}, "t_bg"))
    _until(lambda: s._turn_id is None and not s.busy)
    assert _kinds(s).count("turn_started") == 1 and "user_echo" not in _kinds(s), "被停止的收口不替它开"
    assert s._pending_origin == "userInput" and s._pending_input is not None
    c.push(seq.turn("t_m", "你好"))                     # 本条消息自己的起跑
    _until(lambda: _kinds(s).count("user_echo") == 1)
    assert [h["origin"] for h in _of_kind(s, "turn_started")] == ["backgroundResult", "userInput"]
    assert _of_kind(s, "user_echo")[-1]["text"] == "你好"
    c.push(seq.ev("turn.completed", {"response": "好", "resultType": "success", "duration": 9}, "t_m"))
    _until(lambda: not s.busy)
    assert s._pending_origin is None and s._pending_input is None


def test_a_send_that_lands_after_the_early_background_turn_closed_opens_right_away(wired):
    """结果回合抢在应答之前起跑、又在应答之前收口了：应答落地时单槽已经空出来，用户回合当场开、气泡
    当场画——与改动前唯一的分别是第一个回合头的来源是后台结果，不再是用户输入。"""
    s = wired.session()
    s.start()
    c = s._zc
    gate, entered = threading.Event(), threading.Event()

    def _slow(_params):
        entered.set()
        gate.wait(5.0)
        return {}
    c.script["session/send"] = _slow
    box = []
    threading.Thread(target=lambda: box.append(s.send_message("你好")), daemon=True).start()
    _until(entered.is_set)
    seq = _Seq(sid=s.session_id)
    c.push(seq.turn("t_bg", "<task-notification>做完了</task-notification>",
                    inputSource="background_task"))
    _until(lambda: _of_kind(s, "turn_started"))
    c.push(seq.ev("turn.completed", {"response": "做完了", "resultType": "success", "duration": 9}, "t_bg"))
    _until(lambda: s._turn_id is None)
    assert "user_echo" not in _kinds(s), "应答没到：气泡还没画"
    gate.set()
    _until(lambda: box)
    assert box == [(True, None)]
    assert _of_kind(s, "user_echo")[-1]["text"] == "你好"
    c.push(seq.turn("t_m", "你好"))                     # 本条消息自己的起跑：回合已经开着，不重开
    c.push(seq.ev("turn.completed", {"response": "好", "resultType": "success", "duration": 9}, "t_m"))
    _until(lambda: not s.busy)
    assert [h["origin"] for h in _of_kind(s, "turn_started")] == ["backgroundResult", "userInput"]
    assert s._pending_origin is None and s._pending_input is None


def test_a_turn_the_base_opens_by_itself_keeps_the_event_origin(wired):
    """没有发送在途时，基座自己开的回合还是按事件定来源（声明的值只在发送那一段里有效）。"""
    s = wired.session()
    s.start()
    c = s._zc
    c.push(_Seq(sid=s.session_id).turn("t9", "<task-notification></task-notification>",
                                       inputSource="background_task"))
    assert _of_kind(s, "turn_started")[-1]["origin"] == "backgroundResult"


def test_a_declared_origin_does_not_outlive_its_own_send(wired):
    """发送被接受、却没等到起跑事件这一回合就败了：发送时声明的来源没有谁来取，不许留给
    之后基座自己开的回合——后台叫醒的那一回合要记成 backgroundResult，不是上一条消息的。"""
    from src.harness import bridges
    s = wired.session()
    s.start()
    c = s._zc
    note = bridges.RENEW_NOTE_PREFIX + _RENEW_SEED
    assert s.send_message(note) == (True, None)
    assert _of_kind(s, "turn_started")[-1]["origin"] == "renew"
    seq = _Seq(sid=s.session_id)
    c.push(seq.ev("turn.failed", {"error": {"message": "上游 500"}}, "t1"))     # 起跑事件没来，先败
    assert s.busy is False and s._turn_id is None
    c.push(seq.turn("t2", "<task-notification></task-notification>", inputSource="background_task"))
    assert _of_kind(s, "turn_started")[-1]["origin"] == "backgroundResult"


# ---------------------------------------------------------------- 停止

def _bg_in_flight(wired, s, agent="agent-1"):
    """让一个后台子代理在飞：主回合已经收口、登记表里还有它。"""
    c = s._zc
    s.send_message("派个子代理去查")
    seq = _Seq(sid=s.session_id)
    c.push(seq.turn("t1", "派个子代理去查"),
           seq.ev("session.updated", {"agentId": agent, "childSessionId": s.session_id + "::" + agent,
                                      "parentToolCallId": "call_sub", "agentType": "Explore",
                                      "description": "查资料", "background": True}, "t1"),
           seq.complete("t1", "已派出", _U),
           seq.ev("turn.completed", {"resultType": "success", "response": "已派出",
                                     "duration": 5, "usage": _U}, "t1"))
    assert s.busy is False and s._bg_tasks
    return c


def test_stopping_with_no_turn_in_flight_leaves_the_background_alone(wired):
    """后台子代理在飞、前台没有活动回合时点停止：如实回「当前没有进行中的回复」，进程不收、
    后台子代理照跑——要停它们走各自的停止（用户令「后台任务或者子代理都要有专门的停止」）。"""
    s = wired.session()
    s.start()
    c = _bg_in_flight(wired, s)
    assert s.interrupt() == (False, "当前没有进行中的回复")
    assert c.closed is False and s.alive is True and s._bg_tasks
    assert c.called("session/stop") == []
    assert "turn_error" not in _kinds(s) and "interrupted" not in _kinds(s)


def _send_in_flight(s, c, answer):
    """让 session/send 卡住：返回 (放行闸, 已进入, 装结果的盒子)。answer 是放行后它的回应。"""
    gate, entered, box = threading.Event(), threading.Event(), []

    def _slow(_params):
        entered.set()
        gate.wait(30.0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    c.script["session/send"] = _slow
    threading.Thread(target=lambda: box.append(s.send_message("hi")), daemon=True).start()
    _until(entered.is_set)
    return gate, box


def test_stopping_while_the_message_is_in_flight_still_stops(wired, monkeypatch):
    """消息还在交给基座的路上时点停止：不能因为「回合还没开」就当作没事。消息落地、回合
    起来了，这一拍停止多半发在它起跑之前——落地就收进程，不留一个停不掉的回合。"""
    from src.harness import session as sm
    monkeypatch.setattr(sm, "_STOP_WAIT_S", 30.0)
    s = wired.session()
    s.start()
    c = s._zc
    gate, box = _send_in_flight(s, c, {})
    assert s.interrupt() == (True, None)               # 占了忙，停止过得了闸
    gate.set()                                         # 消息落地
    _until(lambda: box and c.closed and s._turn_id is None, limit=5.0)
    assert box == [(True, None)]                       # 消息本身是发出去的
    assert s.alive is False and s.busy is False and s._sending is False
    assert _of_kind(s, "turn_error")[-1].get("stopped") is True
    assert _kinds(s).count("turn_started") == 1 and "interrupted" in _kinds(s)
    assert len(c.called("session/stop")) == 1          # 没有干等那个 30 秒的时限


def test_stopping_while_a_message_is_in_flight_leaves_a_failed_send_alone(wired):
    """落地是发送失败：没有回合可停，进程不动。"""
    s = wired.session()
    s.start()
    c = s._zc
    gate, box = _send_in_flight(s, c, ZP.ZcodeProtoError(-32602, "bad params", method="session/send"))
    assert s.interrupt() == (True, None)
    gate.set()
    _until(lambda: box)
    assert box[0][0] is False and s.busy is False and s._turn_id is None
    _until(lambda: c.called("session/stop"))
    time.sleep(0.3)                                    # 停止线程落地之后的那几步
    assert c.closed is False and s.alive is True


def test_stopping_while_a_message_never_lands_kills_the_base(wired, monkeypatch):
    """消息卡着永远不落地：等到头就收进程——中断必须停。真客户端在进程收掉之后，那条在途
    的发送随即失败回滚（这里照它的样子回一个 closed）。"""
    from src.harness import session as sm
    monkeypatch.setattr(sm, "_SEND_SETTLE_S", 0.2)
    s = wired.session()
    s.start()
    c = s._zc
    gate, box = _send_in_flight(
        s, c, ZP.ZcodeProtoError("closed", "ZCode 基座进程已经结束，没有等到响应", method="session/send"))
    try:
        assert s.interrupt() == (True, None)
        _until(lambda: c.closed and s._turn_id is None, limit=5.0)
        assert s.alive is False and "turn_complete" not in _kinds(s)
    finally:
        gate.set()
    _until(lambda: box)
    assert box[0][0] is False and s.busy is False and s._sending is False
    assert not _of_kind(s, "turn_started")             # 没发出去，没有凭空多出一个回合


# ---------------------------------------------------------------- 起不来的时候

@pytest.fixture
def removed(monkeypatch):
    """记下启动失败时请人清掉了哪些会话目录、连带交了哪些基座会话号（清目录本身在那边的
    用例里测）。"""
    from src.harness import zcode_launch_cfg as zl
    gone = []
    monkeypatch.setattr(zl, "remove_session_dir",
                        lambda sid, base_session_ids=(): gone.append((sid, tuple(base_session_ids))) or False)
    return gone


@pytest.mark.parametrize("where", ["spawn", "create", "subscribe"])
def test_a_first_start_that_fails_takes_its_session_dir_with_it(wired, removed, fake_zcode, monkeypatch, where):
    """头一回起的新会话接不上——不管是进程拉不起、建会话被拒、还是建完订阅失败：刚为它铺的
    会话目录跟着清掉。里面有这一家的明文密钥、用户凭据文件的复制件、指进用户 .ssh 的联接，
    而界面上找不到这个会话、没人能删它。建出来的基座会话号一并交给它（存储目录里按会话号
    归档的东西也靠它清）；没建出来的不带。"""
    if where == "spawn":
        def _boom(self):
            raise ZP.ZcodeProtoError("spawn", "拉不起")
        monkeypatch.setattr(fake_zcode.FakeZcode, "start", _boom)
    elif where == "create":
        wired.script["session/create"] = _refused(-32000, "boom", "session/create")
    else:
        wired.script["session/subscribe"] = _refused(-32000, "boom", "session/subscribe")
    s = wired.session()
    with pytest.raises(ZP.ZcodeProtoError):
        s.start()
    assert removed == [(WSID, ("zc-new-1",) if where == "subscribe" else ())]
    assert s.alive is False


def test_a_session_that_already_existed_keeps_its_dir_when_the_start_fails(wired, removed):
    """续不上的老会话不动它的目录：里面是会话库（历史）。"""
    wired.script["session/resume"] = _refused(-32000, "boom", "session/resume")
    s = wired.session(session_id="zc-x")
    with pytest.raises(ZP.ZcodeProtoError):
        s.start()
    assert removed == []
    # 起过一次、进了档案的也一样（之后哪次续不上都不该把历史删了）
    wired.script.clear()
    ok = wired.session()
    ok.start()
    ok.kill_proc()
    wired.script["session/resume"] = _refused(-32000, "boom", "session/resume")
    with pytest.raises(ZP.ZcodeProtoError):
        ok.start()
    assert removed == []


def test_a_session_known_to_the_archive_keeps_its_dir(wired, removed):
    """没有基座会话号、但档案里有它（档案与内存对不上的那种）：拿不准是不是头一回，不删。"""
    from src.harness import session as sm
    with sm._meta_lock:
        sm._meta_load()
        sm._meta[WSID] = {"sid": WSID, "title": "老会话"}
    wired.script["session/create"] = _refused(-32000, "boom", "session/create")
    s = wired.session()
    with pytest.raises(ZP.ZcodeProtoError):
        s.start()
    assert removed == []


def test_a_dir_that_cannot_be_removed_does_not_hide_the_start_error(wired, monkeypatch):
    """清目录是顺手的事：它自己出了错（比如那个函数的签名以后变了）只告警，启动失败的
    原始原因照原样抛给用户。"""
    from src.harness import zcode_launch_cfg as zl

    def _changed(sid, some_new_arg):
        return False
    monkeypatch.setattr(zl, "remove_session_dir", _changed)
    wired.script["session/create"] = _refused(-32000, "boom", "session/create")
    s = wired.session()
    with pytest.raises(ZP.ZcodeProtoError, match="boom"):
        s.start()


def test_a_start_that_succeeds_touches_no_dir(wired, removed):
    s = wired.session()
    s.start()
    assert removed == []


def test_a_model_that_could_not_be_aligned_is_announced(wired):
    """续会话后落实模型失败：界面上会话标着新模型、基座里却还是旧模型在答——说一声。"""
    s = wired.session(model="glm-5.3", session_id="zc-old-9")
    wired.script["session/setModel"] = _refused(-32602, "unknown model", "session/setModel")
    s.start()
    notes = [e["text"] for e in _of_kind(s, "sysnote")]
    assert any("没能把模型切到" in t and "glm-5.3" in t and "glm-5.3-flash" in t for t in notes), notes
    assert s.alive is True


# --------------------------------------------- 切模型 / 切档位 / 子代理状态的启动保护

GLM, KIMI = "智谱", "Kimi"
GLM_PID = "fc-a1a1a1a1a1"            # 两家方案在基座里的 providerId：前缀 + 各自的路由标签
KIMI_PID = "fc-b2b2b2b2b2"


def _two_schemes(wired):
    """往沙箱的方案表写两家方案（智谱、Kimi），都带路由标签、都显式给模型表。"""
    from src.harness import claude_default as cd
    profs = [
        {"name": GLM, "route_tag": "a1a1a1a1a1", "settings": {"env": {
            "ANTHROPIC_BASE_URL": "https://open.bigmodel.cn/api/anthropic",
            "ANTHROPIC_AUTH_TOKEN": "sk-glm", "ANTHROPIC_MODEL": "glm-5.3",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}},
         "models": [{"id": "glm-5.3-flash", "ctx": 1048576, "vision": True},
                    {"id": "glm-5.3", "ctx": 1000000, "vision": False},
                    {"id": "glm-5.4", "ctx": 1000000, "vision": True}]},
        {"name": KIMI, "route_tag": "b2b2b2b2b2", "settings": {"env": {
            "ANTHROPIC_BASE_URL": "https://api.moonshot.cn/anthropic",
            "ANTHROPIC_AUTH_TOKEN": "sk-kimi", "ANTHROPIC_MODEL": "kimi-k3"}},
         "models": [{"id": "kimi-k3", "ctx": 1000000, "vision": True},
                    {"id": "kimi-k2.7-code", "ctx": 262144, "vision": False}]},
    ]
    with open(cd._profiles_path(), "w", encoding="utf-8") as f:
        json.dump({"profiles": profs, "active": GLM}, f, ensure_ascii=False)


def _find(name):
    from src.harness import launch_cfg as lc
    return lc.find_profile(name)


def _retag_scheme(model, name=GLM):
    """改一下这家方案快照 env 里的默认模型：方案记录变了，会话的启动指纹跟着变（发送前的热更靠它
    发现配置变了）。方案记录的任何变化都走同一条路。"""
    from src.harness import claude_default as cd
    with open(cd._profiles_path(), encoding="utf-8") as f:
        d = json.load(f)
    next(x for x in d["profiles"] if x["name"] == name)["settings"]["env"]["ANTHROPIC_MODEL"] = model
    with open(cd._profiles_path(), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)


def _started(wired, **kw):
    """起在智谱方案上的会话（进程是替身）。"""
    kw.setdefault("model", "glm-5.3")
    kw.setdefault("conn", GLM)
    s = wired.session(**kw)
    s.start()
    return s


def _calls_since(c, n):
    return [m for m, _p in c.calls[n:]]


def _sysnotes(s):
    return [e["text"] for e in _of_kind(s, "sysnote")]


def _state_tool(monkeypatch, tmp_path):
    """把子代理状态那一节的落盘指进沙箱（app_state 那份常量换掉，行为用真的）。返回状态文件路径。"""
    from src import app_state as st
    from src.harness import zcode_launch_cfg as zl
    tool, data = tmp_path / "tool" / "data", tmp_path / "data"
    data.mkdir(exist_ok=True)
    monkeypatch.setattr(zl, "_st", types.SimpleNamespace(
        TOOL_DATA_DIR=str(tool), DATA_DIR=str(data), REPLACE_WAIT=st.REPLACE_WAIT,
        replace_retry=st.replace_retry, VENDOR_DIR=str(tmp_path / "res" / "vendor"),
        APP_DIR=str(tmp_path / "app"), RUNTIME_DIR=str(tmp_path / "res" / "runtime"),
        OFFLINE_DIR=str(tmp_path / "res" / "offline_assets")))
    return zl.subagent_state_path()


def _state_lock_is_free():
    from src.harness import zcode_launch_cfg as zl
    got = zl._subagent_state_lock.acquire(blocking=False)
    if got:
        zl._subagent_state_lock.release()
    return got


def _put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _manual_mark(path, pid, model, options=None):
    """往状态文件写管理页「内置」行的手设登记（fcManualBuiltIn 里 general-purpose 的值，含 providerId）。
    退役前这些用例靠「方案指定通用子代理模型」让每家方案的会话各有各的投影；现在投影只随手设登记走，
    登记指向哪家的 provider，哪家的会话就把这个值写进覆盖，别家的会话摘掉、回跟随。"""
    sel = {"providerId": pid, "modelId": model}
    if options:
        sel["options"] = options
    _put(path, json.dumps({"before": True, "fcManualBuiltIn": {"general-purpose": sel}}).encode("utf-8"))


def _generic_model(state):
    """状态文件这一刻 general-purpose 的覆盖模型；没有覆盖（回跟随）是 None。"""
    return (state.get("builtInModelSelectionOverrides") or {}).get("general-purpose", {}).get("modelId")


class _LockSpy(object):
    """替下启动保护的模块锁，记下有几次来拿它——拿着拿不到看不出「谁正等着」，这个数看得出。"""
    def __init__(self):
        self._lock, self._tally = threading.Lock(), threading.Lock()
        self.entered = 0

    def acquire(self, blocking=True, timeout=-1):
        with self._tally:
            self.entered += 1
        return self._lock.acquire(blocking, timeout)

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()


def _watch_emit_outside_the_start_lock(s):
    """把会话的 emit 包一层，记下每发一帧时启动锁是不是空着的：让别的线程试着拿一次，拿得到
    就是空着（启动锁是可重入锁，发帧的线程自己查不出自己占着它）。返回逐帧的结果。"""
    real, free = s.emit, []

    def _emit(item):
        got = []

        def _try():
            ok = s._start_lock.acquire(timeout=2.0)
            got.append(ok)
            if ok:
                s._start_lock.release()
        t = threading.Thread(target=_try)
        t.start()
        t.join(5)
        free.append(bool(got and got[0]))
        return real(item)
    s.emit = _emit
    return free


def test_start_runs_inside_the_subagent_state_scope_with_the_scheme(wired):
    """起进程那一段在子代理状态的启动保护里：会话准备用的方案原样交给它（档位不再传——内置子代理的
    模型只认手设登记，不跟会话此刻的档位）。替身不锁不写，建会话之后那一步放锁什么也不做，调用的
    先后照旧。"""
    _two_schemes(wired)
    s = _started(wired, think="high")
    assert len(wired.subagent_scopes) == 1
    got = wired.subagent_scopes[0]
    assert got["profile"]["name"] == GLM
    assert got["profile"] is wired.prepares[0]["profile"], "给启动保护的方案就是会话准备用的那一份"
    assert s._zc.order() == ["session/create", "session/subscribe"]


def test_with_the_real_scope_the_state_file_is_this_sessions_while_the_base_builds_its_runtime(
        wired, monkeypatch, tmp_path):
    """换回真的启动保护：进程 start() 之前状态文件已换成这条会话的内容、两把锁在手里。基座读它是
    在建会话那一步——替身照这个时机读，读到的还是这条会话的、锁还在。建会话回来之后放锁：走出
    start 时文件留着、锁是空的，别的会话可以接着启动。"""
    from src.harness import zcode_launch_cfg as zl
    path = _state_tool(monkeypatch, tmp_path)
    monkeypatch.setattr(zl, "subagent_state_scope", wired.real_scope)
    _two_schemes(wired)
    _manual_mark(path, KIMI_PID, "kimi-k3", {"reasoningLevel": "high"})    # 手设登记指向 Kimi 这一家
    at_spawn, at_create = {}, []
    inner = ZP.ZcodeClient

    def _factory(*a, **kw):
        c = inner(*a, **kw)
        real_start = c.start

        def _start():
            at_spawn["file"] = zl.read_subagent_state(path)[0]
            at_spawn["lock_free"] = _state_lock_is_free()
            real_start()
        c.start = _start
        return c
    monkeypatch.setattr(ZP, "ZcodeClient", _factory)

    def _create(_p):
        at_create.append((zl.read_subagent_state(path)[0], _state_lock_is_free()))
        return {"session": {"sessionId": "zc-new-1"}}
    wired.script["session/create"] = _create
    s = _started(wired, model="kimi-k3", conn=KIMI, think="high")
    want = {"general-purpose": {"providerId": KIMI_PID, "modelId": "kimi-k3",
                                "options": {"reasoningLevel": "high"}}}      # 登记值原样写进覆盖
    assert at_spawn["file"]["builtInModelSelectionOverrides"] == want, "进程起来那一刻文件已是这条会话的"
    assert at_spawn["file"]["builtInModelDefaultsRevision"] == zl.SUBAGENT_STATE_REVISION
    assert at_spawn["file"]["builtInModelInheritParent"] == []
    assert at_spawn["lock_free"] is False, "对照：进程起来的时候启动保护在手里"
    assert len(at_create) == 1 and at_create[0][0] == at_spawn["file"], "基座建会话时读到的还是这条会话的"
    assert at_create[0][1] is False, "基座读它的时候启动保护还在手里"
    assert s._zc.order() == ["session/create", "session/subscribe"]
    assert zl.read_subagent_state(path)[0] == at_spawn["file"], "建完会话：文件留着"
    assert _state_lock_is_free(), "建完会话：锁放了"
    assert wired.subagent_scopes == [], "换回真的之后替身没再插手"


def test_a_session_the_base_never_builds_takes_the_state_file_back(wired, monkeypatch, tmp_path):
    """基座没给这条会话建起运行时（建会话超时、被拒，建完会话订阅却被拒）：会话起不来，状态文件
    撤回成写入前的样子、锁放掉、进程收掉。建起来了才算这条会话的。"""
    from src.harness import zcode_launch_cfg as zl
    path = _state_tool(monkeypatch, tmp_path)
    monkeypatch.setattr(zl, "subagent_state_scope", wired.real_scope)
    monkeypatch.setattr(zl, "remove_session_dir", lambda sid, base_session_ids=(): False)
    _two_schemes(wired)
    _manual_mark(path, KIMI_PID, "kimi-k3")
    before = open(path, "rb").read()
    steps = (("session/create", "timeout", "30 秒内没有等到响应"),
             ("session/create", -32603, "Provider Registry 中不存在 Model: x/y"),
             ("session/subscribe", -32004, "Session not found"))
    for method, code, message in steps:
        wired.script[method] = _refused(code, message, method)
        with pytest.raises(ZP.ZcodeProtoError):
            _started(wired, model="kimi-k3", conn=KIMI)
        assert open(path, "rb").read() == before, (method, code)
        assert _state_lock_is_free() and wired.clients[-1].closed, "锁放了，进程收掉了"
        del wired.script[method]
    s = _started(wired, model="kimi-k3", conn=KIMI)
    assert s.alive
    ov = zl.read_subagent_state(path)[0]["builtInModelSelectionOverrides"]
    assert ov["general-purpose"]["modelId"] == "kimi-k3" and _state_lock_is_free()


def test_two_sessions_starting_at_once_each_build_their_runtime_on_their_own_projection(
        wired, monkeypatch, tmp_path):
    """两家方案的会话前后脚启动：甲先拿到启动保护、把状态文件换成它的，建会话还没建完乙就来了
    ——乙等着。基座给甲建会话时读到的必须是甲的，给乙建的时候必须是乙的。放锁放早了（建会话
    之前）乙就把文件换成它的，甲读到乙的投影、它的 provider 配置里没有那一家，内置子代理起不来。
    两边都起得来，也没有谁死等。"""
    from src.harness import launch_cfg as lc, session as sm, zcode_launch_cfg as zl
    path = _state_tool(monkeypatch, tmp_path)
    monkeypatch.setattr(zl, "subagent_state_scope", wired.real_scope)
    monkeypatch.setattr(zl, "_SUBAGENT_STATE_WAIT", 5.0)      # 卡住了也别等满 45 秒才报
    _two_schemes(wired)
    _manual_mark(path, KIMI_PID, "kimi-k3")     # 手设指向 Kimi：Kimi 的会话写覆盖，智谱的会话摘掉、回跟随
    spy = _LockSpy()
    monkeypatch.setattr(zl, "_subagent_state_lock", spy)
    in_create, let_go = threading.Event(), threading.Event()
    seen, errors = {}, []

    def _create(p):
        # 基座处理 session/create 时才读状态文件：照这个时机读。先到的那一条（Kimi 那家）到了建会话
        # 这一步就停住，等另一条进来等着了再读
        mid = p["model"]["modelId"]
        if mid == "kimi-k3":
            in_create.set()
            if not let_go.wait(5):
                raise RuntimeError("先到的那一条建会话一直没放行")
            time.sleep(0.2)                # 让等着的那一条有机会抢到锁、把文件换成它的（放锁放早了才会）
        seen[mid] = (zl.read_subagent_state(path)[0], _state_lock_is_free())
        return {"session": {"sessionId": "zc-" + mid}}
    wired.script["session/create"] = _create
    probe = wired.session()                # 只借它的工作目录
    a = sm.HarnessSession("ws-a", cwd=probe.cwd, model="kimi-k3", conn=KIMI, think="high")
    b = sm.HarnessSession("ws-b", cwd=probe.cwd, model="glm-5.3", conn=GLM)
    wired.sessions += [a, b]

    def _run(s):
        try:
            s.start()
        except Exception as e:             # 带回主线程：线程里的断言没人看
            errors.append((s.sid, e))
    ta = threading.Thread(target=_run, args=(a,))
    ta.start()
    tb = threading.Thread(target=_run, args=(b,))
    try:
        assert in_create.wait(5), "先到的那一条没走到建会话"
        assert not _state_lock_is_free(), "它建会话的时候启动保护还在它手里"
        came = spy.entered
        tb.start()
        _until(lambda: spy.entered > came), "后到的那一条没来拿锁"
    finally:
        let_go.set()
        ta.join(10)
        tb.join(10)
    assert not ta.is_alive() and not tb.is_alive() and errors == []
    mine = lambda mid: _generic_model(seen[mid][0])
    assert mine("kimi-k3") == "kimi-k3" and seen["kimi-k3"][1] is False, "给甲建会话时读到甲的（手设的覆盖），锁在甲手里"
    assert mine("glm-5.3") is None and "general-purpose" in seen["glm-5.3"][0]["builtInModelInheritParent"] \
        and seen["glm-5.3"][1] is False, "给乙建会话时读到乙的（没有对得上的手设：回跟随），锁在乙手里"
    assert a.alive and b.alive and (a.session_id, b.session_id) == ("zc-kimi-k3", "zc-glm-5.3")
    assert _generic_model(zl.read_subagent_state(path)[0]) is None, "盘上留着最后建运行时的那一条的"
    assert _state_lock_is_free()
    from src.harness import meta
    with meta._meta_lock:                  # 这两条不走夹具的会话号：档案里它们的两条自己清
        for sid in ("ws-a", "ws-b"):
            meta._meta.pop(sid, None)


def test_reopening_an_unloaded_session_puts_this_sessions_projection_back_first(wired, monkeypatch, tmp_path):
    """基座卸了这条会话的运行时，下一条消息重新续会话：基座又读一遍状态文件，而盘上现在是别的会话
    的投影（它后来启动过）。重新续之前先把文件换回这条会话的、拿着锁续，续上了再放；方案取这个进程
    启动时的那一份。没换成也说一声，当场说进会话流（这一段不在启动锁里）。"""
    from src.harness import launch_cfg as lc, zcode_launch_cfg as zl
    path = _state_tool(monkeypatch, tmp_path)
    monkeypatch.setattr(zl, "subagent_state_scope", wired.real_scope)
    _two_schemes(wired)
    _manual_mark(path, GLM_PID, "glm-5.4")      # 手设指向智谱：智谱的会话写覆盖，Kimi 的会话摘掉
    seen = []

    def _read_now(step):
        # 基座建会话 / 续会话时读状态文件：记下这一刻文件里 general-purpose 的模型（回跟随是 None）
        seen.append((step, _generic_model(zl.read_subagent_state(path)[0]), _state_lock_is_free()))
    wired.script["session/resume"] = lambda p: _read_now("resume") or {}
    wired.script["session/create"] = lambda p: _read_now("create") or {"session": {"sessionId": "zc-other"}}
    a = _started(wired, session_id="zc-mine")
    assert seen == [("resume", "glm-5.4", False)], "起进程：这条会话的，锁在手里"
    wired.session(model="kimi-k3", conn=KIMI).start()
    assert seen[-1] == ("create", None, False), "后来启动的会话把文件换成了它的（它的方案没有对得上的手设）"
    state = {"armed": True}

    def _unloaded(_params):
        # 每条消息的第一次发送都被拒：这条会话的运行时又被卸了
        if state["armed"]:
            state["armed"] = False
            raise ZP.ZcodeProtoError(-32004, "Session is not available", method="session/send")
        return {}
    a._zc.script["session/send"] = _unloaded
    assert a.send_message("hi") == (True, None)
    assert seen[-1] == ("resume", "glm-5.4", False), "重新续会话之前文件换回了这条会话的，锁在手里"
    order = a._zc.order()
    assert order[-5:] == ["session/resume", "session/setModel", "session/setThoughtLevel",
                          "session/subscribe", "session/send"], order   # 重新续上、对齐、订阅，再重发
    assert order.count("session/resume") == 2 and _state_lock_is_free()

    def _on_disk():
        return _generic_model(zl.read_subagent_state(path)[0])

    assert _on_disk() == "glm-5.4", "续上了基座就读到了：不撤回，盘上留这条会话的"
    # 启动保护没换成（没轮到锁）：重续照常，那一句当场说
    why = "别的会话正在启动，等了 45 秒没轮到"
    monkeypatch.setattr(zl, "subagent_state_scope", _scope_with_error(why))
    state["armed"], a.busy = True, False           # 替身不推回合终态：上一条消息的回合手动收掉
    assert a.send_message("hi again") == (True, None)
    assert _sysnotes(a) == [why] and a._pending_notes == []
    monkeypatch.setattr(zl, "subagent_state_scope", _scope_that_raises(OSError("锁文件建不了")))
    state["armed"], a.busy = True, False
    assert a.send_message("hi again") == (True, None)
    assert _sysnotes(a) == [why, "锁文件建不了"], "启动保护自己没建起来：续会话照常，提示照给"


def test_a_start_that_fails_still_queues_the_note_about_the_state_file(wired, monkeypatch, tmp_path):
    """会话起不来、状态文件又没能撤回：「没能恢复成写入前的样子」也要说得出——起不来不等于这一句
    可以吞掉。照旧攒到启动锁外面说。"""
    from src.harness import zcode_launch_cfg as zl
    path = _state_tool(monkeypatch, tmp_path)
    monkeypatch.setattr(zl, "subagent_state_scope", wired.real_scope)
    monkeypatch.setattr(zl, "remove_session_dir", lambda sid, base_session_ids=(): False)

    def _disk_full(_path, _data):
        raise OSError(28, "磁盘满")

    def _refused(_params):
        # 基座拒了建会话，从这一刻起盘写不进：状态文件换过去那一步早就写完了，拦的只能是撤回
        monkeypatch.setattr(zl, "_atomic_write_bytes", _disk_full)
        raise ZP.ZcodeProtoError(-32603, "拒绝", method="session/create")
    wired.script["session/create"] = _refused
    _two_schemes(wired)
    _put(path, b'{"before": true}')
    s = wired.session(model="kimi-k3", conn=KIMI)
    with pytest.raises(ZP.ZcodeProtoError):
        s.start()
    assert open(path, "rb").read() != b'{"before": true}' and _state_lock_is_free(), "撤不回也放锁"
    notes = [t for t in s._pending_notes if "没能恢复成写入前的样子" in t]
    assert len(notes) == 1 and path in notes[0], s._pending_notes
    assert _sysnotes(s) == [], "启动那一段可能在启动锁里：先攒着"
    free = _watch_emit_outside_the_start_lock(s)
    assert s.revive_if_dead() is False                     # 没有会话号、起不来：攒下的提示照说
    assert any("没能恢复成写入前的样子" in t for t in _sysnotes(s))
    assert free and all(free), "都是在启动锁外面说的"


def test_a_scope_that_did_not_apply_is_told_once_outside_the_start_lock(wired, monkeypatch):
    """状态文件没换成（没轮到锁、文件坏了）：会话照常起，原因攒着；走出启动锁之后才说进会话流，
    同一个原因只说一次。造启动保护那一步自己抛了也一样：兜成一句提示，会话照常起。"""
    from src.harness import zcode_launch_cfg as zl
    why = "别的进程正占着基座的子代理状态文件"
    monkeypatch.setattr(zl, "subagent_state_scope", _scope_with_error(why))
    _two_schemes(wired)
    s = _started(wired)
    assert s.alive and s._zc.order() == ["session/create", "session/subscribe"]
    assert _sysnotes(s) == [], "start 那一段可能在启动锁里：先攒着"
    free = _watch_emit_outside_the_start_lock(s)
    assert s.revive_if_dead() is True            # 用户发消息前的那一步：进程活着，把攒着的说了
    assert _sysnotes(s) == [why] and free == [True], "说了，而且是在启动锁外面说的"
    s.revive_if_dead()
    assert len(_sysnotes(s)) == 1, "同一个原因只说一次"
    monkeypatch.setattr(zl, "subagent_state_scope", _scope_that_raises(OSError("锁文件建不了")))
    t = wired.session(model="glm-5.3", conn=GLM, session_id="zc-old")
    assert t.revive_if_dead() is True            # 起进程这一路：起来之后同样在锁外说
    assert t.alive and _sysnotes(t) == ["锁文件建不了"]


def _scope_with_error(why):
    @contextlib.contextmanager
    def _scope(profile=None, thought=None):
        yield types.SimpleNamespace(locked=False, done=False, error=why, release=lambda: None)
    return _scope


def _scope_that_raises(exc):
    def _scope(profile=None, thought=None):
        raise exc
    return _scope


def test_a_note_left_by_a_hot_reload_is_said_outside_the_start_lock(wired, monkeypatch):
    """发送前的配置热更重启了进程、这次启动保护没换成：那句提示经重启出锁之后说，不在启动锁里
    发帧；换了原因才再说一句。"""
    from src.harness import zcode_launch_cfg as zl
    monkeypatch.setattr(zl, "subagent_state_scope", _scope_with_error("原因甲"))
    _two_schemes(wired)
    s = _started(wired)
    free = _watch_emit_outside_the_start_lock(s)
    _retag_scheme("glm-5.4")
    assert s._reload_before_send() is None and len(wired.clients) == 2, "配置变了，进程换了一个"
    assert _sysnotes(s) == ["原因甲"] and free == [True]
    monkeypatch.setattr(zl, "subagent_state_scope", _scope_with_error("原因乙"))
    _retag_scheme("glm-5.3")
    assert s._reload_before_send() is None and len(wired.clients) == 3
    assert _sysnotes(s) == ["原因甲", "原因乙"] and free == [True, True]


def test_pending_notes_are_said_once_and_the_null_scope_carries_the_reason(wired):
    """攒着的提示按先后说、同一个原因只记一次，说过就清；启动保护没建起来时顶上的替身只带原因。"""
    from src.harness import session as sm
    s = wired.session()
    s._note("原因甲")
    s._note("原因甲")
    s._note("原因乙")
    assert _sysnotes(s) == []
    assert s.flush_pending_notes() == 2 and _sysnotes(s) == ["原因甲", "原因乙"]
    assert s.flush_pending_notes() == 0
    null = sm._NoStateScope("x")
    assert null.locked is False and null.error == "x"
    null.release()
    with sm._null_state_scope("y") as scope:
        assert scope.error == "y" and scope.locked is False


def test_switching_within_the_same_scheme_tells_the_base_directly(wired):
    """同一家方案里换模型：进程不重启，先让基座重读注册表、再换模型、再换档位。启动指纹一并
    更新——指纹里有模型与档位，不更新的话下一条消息发送前会被当成「配置变了」白白重启。记下的
    那一份只换模型 / 档位：方案记录还是进程启动时的那一份。"""
    _two_schemes(wired)
    s = _started(wired, think="high")
    booted = s._launch["profile"]
    c, n = s._zc, len(s._zc.calls)
    assert s.switch_model("glm-5.4", GLM, _find(GLM), think="low") is None
    assert _calls_since(c, n) == ["provider/refreshRegistry", "session/setModel", "session/setThoughtLevel"]
    refresh, setm, sett = c.calls[n:]
    assert refresh[1] == {"reason": "model-switch"}
    assert setm[1]["sessionId"] == "zc-new-1" and setm[1]["model"] == {
        "providerId": "fc-zhipu", "modelId": "glm-5.4", "options": {"reasoningLevel": "medium"}}
    assert sett[1] == {"sessionId": "zc-new-1", "thoughtLevel": "medium"}
    assert (wired.prepares[-1]["model_id"], wired.prepares[-1]["thought"]) == ("glm-5.4", "low")
    assert (s.model, s.conn, s.think, s.model_origin) == ("glm-5.4", GLM, "low", "user")
    assert len(wired.clients) == 1 and s._zc is c and c.alive, "进程没换"
    assert s._launch["profile"] is booted, "方案记录没被现读的那一份换掉"
    assert s._env_fp == s._zcode_plan()["fp"]
    assert s._reload_before_send() is None and len(wired.clients) == 1, "下一条消息发送前不再重启"


def test_a_switch_after_the_scheme_record_changed_restarts_instead_of_switching_live(wired, monkeypatch):
    """进程启动之后方案记录变了（这里改的是这家方案快照 env 里的模型键——方案记录的任何变化都走
    同一条路）：同方案换模型不让基座当场切——provider 配置与内置子代理的模型覆盖固化在运行时里，
    当场切换不了；切完记下的指纹又是新的，下一条消息前那次重启就看不出了。改成重开，重开时按新的
    方案记录再写一遍状态文件。只换档位不涉及这些，照旧当场切；它记下的指纹不吸收方案记录的变化，
    下一条消息前照样为它重启。默认方案那一段另验（方案记录变了同样算）。"""
    _two_schemes(wired)
    s = _started(wired, model="kimi-k3", conn=KIMI)
    assert s._profile_drifted() is False
    first = s._zc
    _retag_scheme("kimi-k2.7-code", KIMI)         # 方案记录变了
    assert s._profile_drifted() is True
    assert s.switch_model("kimi-k2.7-code", KIMI, _find(KIMI)) is None
    assert len(wired.clients) == 2 and not first.alive and s.session_id == "zc-new-1", "换了模型：重开"
    assert "provider/refreshRegistry" not in first.order() and "session/setModel" not in first.order()
    assert wired.subagent_scopes[-1]["profile"]["settings"]["env"]["ANTHROPIC_MODEL"] == "kimi-k2.7-code", \
        "重开按新的方案记录进启动保护"
    assert s._profile_drifted() is False and s._env_fp == s._zcode_plan()["fp"]
    second, n = s._zc, len(s._zc.calls)
    _retag_scheme("kimi-k3", KIMI)                # 又改了一次
    assert s.switch_model("kimi-k2.7-code", KIMI, _find(KIMI), think="low") is None
    assert s._zc is second and _calls_since(second, n) == ["session/setThoughtLevel"], "只换档位：照旧当场切"
    assert s._env_fp != s._zcode_plan()["fp"], "指纹没吸收方案记录的变化：看得出配置变了"
    assert s._reload_before_send() is None and len(wired.clients) == 3
    assert wired.subagent_scopes[-1]["profile"]["settings"]["env"]["ANTHROPIC_MODEL"] == "kimi-k3"
    # 默认方案：方案记录变了同样算
    d = _started(wired)
    assert d._profile_drifted() is False
    _retag_scheme("glm-5.4")
    assert d._profile_drifted() is True
    # 走哪条路变了不算方案记录变了：当场换模型时配置按现在的路重写，换得过去
    s, before = _started(wired, model="kimi-k3", conn=KIMI), len(wired.clients)
    wired.route = None
    assert s._profile_drifted() is False
    assert s.switch_model("kimi-k3", KIMI, _find(KIMI)) is None
    assert len(wired.clients) == before and s.alive, "代理没了：照旧当场切，不重开"
    assert s._launch["via"] == "direct" and s._env_fp == s._zcode_plan()["fp"]


def test_switching_only_the_thought_level_touches_nothing_else(wired):
    """只换档位：不重读注册表、不换模型，只发一声换档位；记下来源，启动指纹跟着变。档位不给就不动。"""
    _two_schemes(wired)
    s = _started(wired, think="high")
    c, n = s._zc, len(s._zc.calls)
    assert s.switch_model("glm-5.3", GLM, _find(GLM), think="max") is None
    assert _calls_since(c, n) == ["session/setThoughtLevel"]
    assert c.calls[n][1] == {"sessionId": "zc-new-1", "thoughtLevel": "medium"}
    assert (s.think, s.model, len(wired.clients)) == ("max", "glm-5.3", 1)
    assert s._env_fp == s._zcode_plan()["fp"]
    assert s.switch_model("glm-5.4", GLM, _find(GLM)) is None
    assert s.think == "max"


def test_switching_to_another_scheme_restarts_the_process(wired):
    """换到别家方案：这个进程揣着这一家的 provider 配置与固化了的子代理模型，不让它当场切——
    收掉重开，续接同一个会话，模型由续会话后的对齐落实。重开之后它才算那一家的进程。"""
    _two_schemes(wired)
    s = _started(wired)
    first = s._zc
    assert s.switch_model("kimi-k3", KIMI, _find(KIMI)) is None
    assert len(wired.clients) == 2 and s._zc is not first and not first.alive
    assert "provider/refreshRegistry" not in first.order() and "session/setModel" not in first.order()
    assert s.session_id == "zc-new-1", "续的是同一个会话"
    assert s._zc.order()[:3] == ["session/resume", "session/setModel", "session/setThoughtLevel"]
    assert (s.model, s.conn) == ("kimi-k3", KIMI)
    assert s._same_provider(_find(KIMI)) is True and s._same_provider(_find(GLM)) is False


def test_same_provider_is_judged_by_the_process_not_by_the_sessions_current_choice(wired):
    """「是不是同一家」按进程启动时的方案算，不看会话此刻的 conn：切方案时 conn 已经先改成目标了。"""
    _two_schemes(wired)
    s = _started(wired)
    assert s._same_provider(_find(GLM)) is True
    s.conn = KIMI                                           # 记账已改成 Kimi，进程还是智谱的
    assert s._same_provider(_find(KIMI)) is False
    assert s._same_provider(_find(GLM)) is True
    assert s._same_provider(None) is False
    s._launch = None                                        # 起的时候没算出方案：当不是
    assert s._same_provider(_find(GLM)) is False


def test_a_live_switch_the_base_refuses_falls_back_to_a_restart(wired):
    """当场换被基座拒了：退回收掉进程重开，续接同一个会话、按新模型对齐；不算失败（没有提示）。"""
    _two_schemes(wired)
    s = _started(wired)
    first = s._zc
    first.script["session/setModel"] = _refused(-32603, "Provider Registry 中不存在 Model: x/y", "session/setModel")
    assert s.switch_model("glm-5.4", GLM, _find(GLM)) is None
    assert len(wired.clients) == 2 and not first.alive and s.session_id == "zc-new-1"
    assert "session/setModel" in first.order() and s._zc.order()[:3] == [
        "session/resume", "session/setModel", "session/setThoughtLevel"]
    assert (s.model, s.conn) == ("glm-5.4", GLM)


def test_while_the_process_is_down_a_switch_only_keeps_the_books(wired):
    """进程本来就不在：换了模型且有会话号的照旧拉起来；只换档位不为一趟档位把进程拉起来。"""
    _two_schemes(wired)
    s = wired.session(model="glm-5.3", conn=GLM)
    assert s.switch_model("glm-5.4", GLM, _find(GLM), think="low") is None
    assert wired.clients == [] and (s.model, s.think) == ("glm-5.4", "low"), "没起过、没有会话号：只记账"
    s.session_id = "zc-old"
    assert s.switch_model("glm-5.3", GLM, _find(GLM)) is None
    assert len(wired.clients) == 1 and s.alive
    s.kill_proc()
    n = len(wired.clients)
    assert s.switch_model("glm-5.3", GLM, _find(GLM), think="max") is None
    assert len(wired.clients) == n and not s.alive and s.think == "max"


def test_while_the_process_is_down_a_switch_that_cannot_revive_is_reported(wired, monkeypatch):
    """进程本来就不在、换了模型、有会话号却拉不起来：与重启那一条一样给一句提示，不说成已切换。
    没有会话号可拉的还是只记账，没有提示。"""
    from src.harness import session as sm
    _two_schemes(wired)
    pulls = []
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", lambda self, fresh=False: pulls.append(fresh) or False)
    s = wired.session(model="glm-5.3", conn=GLM)
    assert s.switch_model("glm-5.4", GLM, _find(GLM)) is None, "没有会话号：只记账，没有提示"
    assert pulls == [] and wired.clients == []
    s.session_id, s.revive_error = "zc-old", "配置备不齐"
    note = s.switch_model("glm-5.3", GLM, _find(GLM))
    assert "模型与档位已记下" in note and "配置备不齐" in note and "下一条消息发送时再试" in note
    assert (s.model, s.conn) == ("glm-5.3", GLM) and pulls == [True], "账照记，拉是拉过了"
    assert s.switch_model("glm-5.3", GLM, _find(GLM), think="max") is None
    assert pulls == [True] and s.think == "max", "只换档位那一步没有再拉，也就没有提示"


def test_a_restart_that_fails_is_reported_and_the_books_stay(wired, monkeypatch):
    """直切没成、收掉进程重开也没成：模型与档位照记，给一句能看懂的提示。"""
    from src.harness import session as sm
    _two_schemes(wired)
    s = _started(wired)
    s._zc.script["session/setModel"] = _refused(-32603, "拒绝", "session/setModel")
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: setattr(self, "revive_error", "配置备不齐") or False)
    note = s.switch_model("glm-5.4", GLM, _find(GLM), think="low")
    assert "模型与档位已记下" in note and "配置备不齐" in note and "下一条消息发送时再试" in note
    assert (s.model, s.think) == ("glm-5.4", "low")


# ---------------------------------------------------------------- 重试代理：会话的请求走哪条路

OWN = "http://127.0.0.1:37349"
ENTRY = (OWN + "/r/a1a1a1a1a1", "entry-token-0001")          # 智谱方案的入口（标签是它自己存的那个）
KIMI_ENTRY = (OWN + "/r/b2b2b2b2b2", ENTRY[1])
DIRECT_NOTE = "[重试代理] %s——这个会话暂时直连，没有自动重试；代理恢复后自动接回"


def _route(wired, entry=ENTRY, why="重试代理已被手动停止"):
    """让代理给得出入口（entry）或给不出（None，原因 why）。"""
    wired.route, wired.route_why = entry, why


def test_a_base_session_takes_the_tagged_entry_of_its_own_scheme(wired):
    """常态经本机重试代理：会话准备拿到的是入口地址与入口令牌（标签取方案自己存的那个，不走
    压缩层）；启动时记下的那一份与备配置用的是同一次取路，指纹里带着这条路。"""
    from src.harness import launch_cfg as lc
    _two_schemes(wired)
    _route(wired, KIMI_ENTRY)
    s = _started(wired, model="kimi-k3", conn=KIMI)
    assert wired.routes == [{"tag": "b2b2b2b2b2", "allow_bili": False, "resolver": lc.resolve_route}]
    assert wired.vias == [("route", KIMI_ENTRY)], "会话准备按经代理备，入口与令牌原样给它"
    plan = s._launch
    assert (plan["via"], plan["entry"], plan["why"], plan["name"]) == ("route", KIMI_ENTRY, "", KIMI)
    assert plan["profile"] is wired.prepares[-1]["profile"], "给启动保护、备配置、记指纹的是同一份方案"
    assert s._env_fp == plan["fp"] == s._zcode_plan()["fp"]
    assert ENTRY[1] not in plan["fp"] and "sk-kimi" not in plan["fp"] and len(plan["fp"]) == 16, "指纹是摘要"
    assert _sysnotes(s) == [] and s._pending_notes == [], "经代理是常态：没什么要说的"


def test_the_launch_fingerprint_follows_the_path_and_the_entry(wired):
    """指纹里有走哪条路与入口本身：代理起来 / 停了、入口换了（标签、令牌），指纹就变——
    下一条消息前据此换进程。"""
    _two_schemes(wired)
    _route(wired)
    s = _started(wired)
    route = s._zcode_plan()["fp"]
    _route(wired, None)
    direct = s._zcode_plan()["fp"]
    assert route != direct
    _route(wired, (OWN + "/r/renamed0001", ENTRY[1]))
    assert s._zcode_plan()["fp"] not in (route, direct), "入口地址换了（方案改过标签）指纹变"
    _route(wired, (ENTRY[0], "entry-token-rotated"))
    assert s._zcode_plan()["fp"] not in (route, direct), "入口令牌换了指纹变"
    _route(wired, ENTRY)
    assert s._zcode_plan()["fp"] == route, "换回原样：指纹也回去"


def test_a_session_joins_and_leaves_the_proxy_before_its_next_message(wired):
    """进程活着、空闲：代理没了（被停 / 端口被占），下一条消息前换成直连的进程并把原因说进会话流；
    代理回来，再下一条消息前换回经代理的进程。说提示时启动锁是空着的；稳定之后不再重启。"""
    _two_schemes(wired)
    _route(wired)
    s = _started(wired)
    s.alive, s.busy, s.session_id = True, False, "zc-old"
    n = len(wired.clients)
    assert s._reload_before_send() is None and len(wired.clients) == n, "路没变：不重启"
    free = _watch_emit_outside_the_start_lock(s)
    _route(wired, None, why="重试代理已被手动停止")
    assert s._reload_before_send() is None
    assert len(wired.clients) == n + 1 and s.alive and s.session_id == "zc-old", "续的是同一个会话"
    assert (wired.vias[-1][0], s._launch["via"]) == ("direct", "direct"), "新进程按直连备"
    assert _sysnotes(s) == [DIRECT_NOTE % "重试代理已被手动停止"]
    assert free and all(free), "提示是在启动锁外面说的"
    assert s._reload_before_send() is None and len(wired.clients) == n + 1, "稳定了：不再重启"
    _route(wired, ENTRY)
    assert s._reload_before_send() is None
    assert len(wired.clients) == n + 2 and wired.vias[-1] == ("route", ENTRY), "代理回来：换回经代理"
    assert len(_sysnotes(s)) == 1, "接回代理不用再说"
    assert s._env_fp == s._zcode_plan()["fp"] and s._reload_before_send() is None


def test_a_direct_note_left_by_a_restart_is_not_repeated_on_the_next_one(wired):
    """代理给不出入口时起来的会话：原因攒到锁外说一次；之后一直是直连的，重启几回都不重复。"""
    _two_schemes(wired)
    _route(wired, None, why="端口 37349 被其他程序占用")
    s = _started(wired)
    assert s._pending_notes == [DIRECT_NOTE % "端口 37349 被其他程序占用"]
    assert s.revive_if_dead() is True and _sysnotes(s) == [DIRECT_NOTE % "端口 37349 被其他程序占用"],         "用户发消息前的那一步把它说了"
    s.alive = False
    s.start()
    assert s._pending_notes == [] and len(_sysnotes(s)) == 1, "上一次也是直连：不再说"
    s.alive = False
    s.revive_if_dead()
    assert len(_sysnotes(s)) == 1


def test_a_live_switch_prepares_the_config_on_the_same_path(wired):
    """同一家方案当场换模型：配置文件按进程此刻该走的那条路重写——代理还在就还是入口，代理没了
    就换成直连；记下的指纹与之相符，下一条消息前不会再重启。"""
    _two_schemes(wired)
    _route(wired)
    s = _started(wired)
    c, n = s._zc, len(s._zc.calls)
    assert s.switch_model("glm-5.4", GLM, _find(GLM)) is None
    assert _calls_since(c, n) == ["provider/refreshRegistry", "session/setModel", "session/setThoughtLevel"]
    assert wired.vias[-1] == ("route", ENTRY) and s._launch["via"] == "route"
    assert s._env_fp == s._zcode_plan()["fp"] and s._reload_before_send() is None
    n, clients = len(c.calls), len(wired.clients)
    _route(wired, None)
    assert s.switch_model("glm-5.3", GLM, _find(GLM)) is None
    assert _calls_since(c, n) == ["provider/refreshRegistry", "session/setModel", "session/setThoughtLevel"]
    assert (wired.vias[-1][0], s._launch["via"]) == ("direct", "direct"), "重写出来的配置文件是直连的"
    assert s._env_fp == s._zcode_plan()["fp"], "指纹跟着这一次重写的配置"
    assert s._reload_before_send() is None and len(wired.clients) == clients, "与文件一致：不重启"


def test_a_live_switch_takes_the_path_once(wired, monkeypatch):
    """同一家方案当场换模型只取一次路：配置文件与指纹出自同一次的结论。取两次的话，两次之间代理恰好
    起停，文件按入口写、指纹按直连记，下一条消息前比对指纹看不出变化，进程就一直按已经不在的入口
    发请求、不会自愈。指纹按写文件的那一次记：之后代理没回来，下一条消息前就比对得出变化、换进程。"""
    _two_schemes(wired)
    _route(wired)
    s = _started(wired)
    from src.net import proxy as px
    taken = []

    def _stops_after_the_first(tag, resolver=None, allow_bili=True):
        taken.append(tag)
        # 头一次（写配置文件的那一次）代理还在：给入口；之后代理停了，给不出
        return ((ENTRY, "") if len(taken) == 1 else (None, "重试代理已被手动停止"))
    monkeypatch.setattr(px, "route_entry", _stops_after_the_first)
    assert s.switch_model("glm-5.4", GLM, _find(GLM)) is None
    assert taken == ["a1a1a1a1a1"], "这一趟只取一次路"
    assert wired.vias[-1] == ("route", ENTRY), "配置文件按入口写"
    assert (s._launch["via"], s._launch["entry"]) == ("route", ENTRY), "指纹按同一次取路记"
    assert s._env_fp == s._launch["fp"]
    clients = len(wired.clients)
    assert s._reload_before_send() is None and len(wired.clients) == clients + 1, \
        "代理没回来：下一条消息前比对得出指纹变了，换进程走直连"
    assert s._launch["via"] == "direct"


def test_without_a_scheme_there_is_no_entry_to_take(wired):
    """算不出方案（从没建过方案、方案被删）：没有入口可谈，不去问代理，也没有原因要说。"""
    s = wired.session(model="glm-5.3-flash")
    assert s._zcode_route(None) == (("direct", None), "") and s._zcode_plan() is None
    s.start()                                    # 基座是替身：备配置那一步不挑方案，起得起来
    assert wired.routes == [] and wired.vias[-1][0] == "direct"
    assert s._launch is None and s._pending_notes == []


def test_a_proxy_that_cannot_be_asked_means_direct(wired, monkeypatch, caplog):
    """代理这一域不在（对外发行版裁掉了）、取入口时抛了：都当给不出入口，直连；原因照实给用户看，
    异常原文只进日志。"""
    from src.core import capability as cap
    from src.net import proxy as px
    _two_schemes(wired)
    _route(wired)
    s = wired.session(model="glm-5.3", conn=GLM)
    prof = s._session_profile(cached=False)
    real_lookup = cap.lookup
    monkeypatch.setattr(cap, "lookup", lambda *a, **k: None)
    assert s._zcode_route(prof) == (("direct", None), "重试代理不可用")
    monkeypatch.setattr(cap, "lookup", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("表坏了")))
    assert s._zcode_route(prof) == (("direct", None), "重试代理不可用"), "查表抛了也算没有"
    monkeypatch.setattr(cap, "lookup", real_lookup)

    def _boom(tag, resolver=None, allow_bili=True):
        raise OSError("入口给不出来")
    monkeypatch.setattr(px, "route_entry", _boom)
    assert s._zcode_route(prof) == (("direct", None), "取重试代理入口失败")
    assert "取重试代理入口失败" in caplog.text


@pytest.mark.parametrize("source", ["main_turn", "compact"])
def test_a_request_event_carries_the_entry_address_but_nothing_forwards_it(wired, source):
    """基座每发一次请求会推一条带 baseURL 的通知——经代理时它就是入口地址（主回合的请求、压缩摘要
    的请求都这样）。翻译层不把它翻成任何给界面的东西：事件日志与会话档案里都没有它。"""
    _two_schemes(wired)
    _route(wired)
    s = _started(wired)
    entry = s._launch["entry"][0]
    s._zc.push({"type": "session.updated", "eventId": "e-req", "sessionId": s.session_id,
                "payload": {"baseURL": entry, "maxAttempts": 11, "providerId": GLM_PID, "modelId": "glm-5.3",
                            "modelRequestSessionType": "main", "querySource": source, "requestId": "r1"}})
    evs = json.dumps(_evs(s), ensure_ascii=False)
    assert "baseURL" not in evs and entry not in evs and "/r/a1a1a1a1a1" not in evs
    assert entry not in json.dumps(s.to_meta(), ensure_ascii=False)
    assert s.live_model in (None, "glm-5.3"), "这一条只用来认模型，入口地址不跟着走"


# ---------------------------------------------------------------- 压缩：落到会话上是什么样


_CMP_SEQ = itertools.count(1)


class _CompactFeed(object):
    """按实跑录下的形状往会话里递压缩那一回合的事件（没有起止边界帧那一套，见 _Seq 的说明）。"""

    def __init__(self, s, turn="t-cmp"):
        self.s, self.c, self.sid, self.turn = s, s._zc, s.session_id, turn

    def ev(self, typ, payload, turn=None):
        # 事件号全局递增：同一个会话上喂几个实例，事件号也不许撞（撞了翻译层当重复丢掉）
        o = {"type": typ, "eventId": "ev-cmp-%d" % next(_CMP_SEQ), "sessionId": self.sid, "payload": payload}
        if turn is None:
            o["turnId"] = self.turn
        elif turn:
            o["turnId"] = turn
        self.c.push(o)

    def started(self, oid="cmp_1", trigger="manual", phase="standalone_turn"):
        self.ev("session.updated", {"operationId": oid, "messageId": "msg_" + oid, "partId": "part_" + oid,
                                    "status": "started", "trigger": trigger, "phase": phase, "display": "separator",
                                    "compactReason": "user_requested" if trigger == "manual" else "context_limit",
                                    "preCompactTokenCount": 6152, "startedAt": 1798052336952})

    def skipped(self, oid="cmp_s"):
        self.ev("session.updated", {"operationId": oid, "messageId": "msg_" + oid, "partId": "part_" + oid,
                                    "status": "skipped", "trigger": "auto", "phase": "pre_request",
                                    "compactReason": "context_limit", "display": "separator",
                                    "preCompactTokenCount": 6218, "startedAt": 1798052403327, "replace": True,
                                    "endedAt": 1798052403327})

    def failed(self, oid="cmp_1", **extra):
        # 基座失败时写的是记号（CompactFailureReason），载荷里没有 error 这个键
        p = {"operationId": oid, "status": "failed", "trigger": "manual", "phase": "standalone_turn",
             "display": "separator", "reason": "api_error"}
        p.update(extra)
        self.ev("session.updated", p)


def _status_frames(s):
    return [(e["data"].get("status"), e["data"].get("compact")) for e in _of_kind(s, "event")
            if (e.get("data") or {}).get("type") == "system"]


def test_a_compaction_the_user_asked_for_draws_one_line_and_no_extra_system_note(wired):
    """用户发 /compact（实跑的事件序列）：气泡由发送路径画过，基座的起跑事件不再回显成一条系统行；
    压缩中、压完了各一帧（投影据此落一条分割线）；压缩开始读数清零，之后新的一次请求带回新读数。"""
    _two_schemes(wired)
    s = _started(wired)
    assert s.send_message("/compact")[0] is True
    s.ctx_used_live, s.ctx_reset_at = 15430, 0
    f = _CompactFeed(s)
    f.ev("turn.started", {"turnNumber": 2, "input": "/compact", "inputVisibility": "model-only"})
    f.started()
    assert _status_frames(s) == [("compacting", None)]
    assert (s.ctx_used_live, s.ctx_reset_at > 0) == (0, True), "压缩开始：压缩前的读数作废"
    f.ev("session.updated", {"content": "Summary: x", "stopReason": "stop",
                             "usage": {"inputTokens": 17485, "outputTokens": 2329, "cacheReadTokens": 7040,
                                       "cacheWriteTokens": 0}, "querySource": "compact", "toolCallCount": 0})
    f.ev("session.updated", {"boundaryId": "compact_1", "trigger": "manual", "phase": "standalone_turn",
                             "summarySource": "model", "preCompactTokenCount": 6152, "postCompactTokenCount": 19814,
                             "truePostCompactTokenCount": 5280, "summarizedMessageCount": 10})
    f.ev("session.updated", {"operationId": "cmp_1", "status": "completed", "trigger": "manual",
                             "boundaryId": "compact_1", "replace": True})
    f.ev("turn.completed", {"response": "Compacted", "resultType": "success", "duration": 22131,
                            "usage": {"inputTokens": 17485, "outputTokens": 2329}})
    assert _status_frames(s) == [("compacting", None), ("requesting", None)], "一次压缩：中、了两帧"
    assert _sysnotes(s) == [], "没有「/compact」那条系统行"
    assert [e["text"] for e in _of_kind(s, "user_echo")] == ["/compact"], "气泡只有发送路径画的那一个"
    assert [e.get("origin") for e in _of_kind(s, "turn_started")] == ["userInput"], "回合头照实记用户发的"
    assert s.busy is False and s.ctx_used_live == 0, "压完还没发新消息：读数是零"
    # 之后新的一次请求：读数回来（基座报的输入已含缓存读写）
    f.ev("turn.started", {"turnNumber": 3, "input": "暗号还在吗", "messageId": "m3",
                          "foregroundExecutionId": "rc_3", "executionStartedAt": 1798052340000.0}, turn="t-next")
    f.ev("session.updated", {"providerId": GLM_PID, "modelId": "glm-5.3", "querySource": "main_turn",
                             "baseURL": "http://127.0.0.1:37349/r/x", "maxAttempts": 11}, turn="t-next")
    f.ev("session.updated", {"content": "还在", "stopReason": "stop", "querySource": "main_turn",
                             "contextWindow": 1000000,
                             "usage": {"inputTokens": 15925, "outputTokens": 3, "cacheReadTokens": 14300,
                                       "cacheWriteTokens": 0}}, turn="t-next")
    assert (s.ctx_used_live, s.live_model) == (15925, "glm-5.3"), "读数是基座报的输入侧总量"


def test_an_automatic_compaction_that_was_skipped_leaves_everything_alone(wired):
    """自动压缩看着还不到线：基座只留一条「跳过」。上下文没换——状态帧、系统行一帧都不出，读数与
    重置时刻都不动（原先出了「压缩中 → 已压缩」，界面落假分割线、读数被清零）。"""
    _two_schemes(wired)
    s = _started(wired)
    s.ctx_used_live, s.ctx_reset_at = 15430, 0
    _CompactFeed(s).skipped()
    assert _status_frames(s) == [] and _sysnotes(s) == [] and len(_evs(s)) == 0
    assert (s.ctx_used_live, s.ctx_reset_at) == (15430, 0)
    assert s.to_meta()["ctx_reset_at"] == 0
    # 对照：同一条时间线要是「开始」，读数就被清零（上面没清是认出了「跳过」）
    _CompactFeed(s).started(oid="cmp_2", trigger="auto", phase="pre_request")
    assert (s.ctx_used_live, s.ctx_reset_at > 0) == (0, True)


def test_a_compaction_that_failed_gives_the_reading_back(wired):
    """没压成：压缩开始时清掉的读数与重置时刻原样还回来（内存与档案都是），再说一声没压成。
    「压缩中」摆出去过，收尾帧照出——前端才不会卡在压缩中。"""
    _two_schemes(wired)
    s = _started(wired)
    s.ctx_used_live, s.ctx_reset_at = 15430, 0
    f = _CompactFeed(s)
    f.started()
    assert (s.ctx_used_live, s.ctx_reset_at > 0) == (0, True)
    f.failed()
    assert _status_frames(s) == [("compacting", None), ("requesting", "failed")]
    assert _sysnotes(s) == ["上下文压缩没有完成：摘要请求失败"]
    assert (s.ctx_used_live, s.ctx_reset_at) == (15430, 0)
    assert s.to_meta()["ctx_reset_at"] == 0
    # 没见过压缩开始（没得还）：只说一声，读数不动
    f.failed(oid="cmp_9")
    assert len(_sysnotes(s)) == 2 and (s.ctx_used_live, s.ctx_reset_at) == (15430, 0)
    # 对照：压成了的不还——压缩前的读数确实过期了
    s.ctx_used_live, s.ctx_reset_at = 15430, 0
    g = _CompactFeed(s)
    g.started(oid="cmp_3")
    g.ev("session.updated", {"operationId": "cmp_3", "status": "completed", "boundaryId": "compact_3",
                             "replace": True})
    assert (s.ctx_used_live, s.ctx_reset_at > 0) == (0, True) and len(_sysnotes(s)) == 2


def test_stopping_a_compaction_halfway_gives_the_reading_back(wired):
    """用户在压缩进行中点了停止（实跑的事件序列）：时间线是 interrupted、原因写在 reason 上，回合以
    cancelled 收。没压成——读数原样还在，回放里没有分割线；界面按「已中断回复」收那一回合，之后照常能聊。"""
    _two_schemes(wired)
    s = _started(wired)
    assert s.send_message("/compact")[0] is True
    s.ctx_used_live, s.ctx_reset_at = 15020, 0
    g = _CompactFeed(s)
    g.ev("turn.started", {"turnNumber": 2, "input": "/compact", "inputVisibility": "model-only"})
    g.started(oid="cmp_7")
    assert (s.ctx_used_live, s.ctx_reset_at > 0) == (0, True)
    g.ev("session.updated", {"operationId": "cmp_7", "status": "interrupted", "trigger": "manual",
                             "phase": "standalone_turn", "display": "separator",
                             "reason": "Model request was cancelled.", "attempt": 1, "replace": True,
                             "startedAt": 1798054836452, "endedAt": 1798054837034})
    g.ev("turn.completed", {"response": "", "resultType": "cancelled", "duration": 600,
                            "usage": {"inputTokens": 0, "outputTokens": 0}})
    assert _status_frames(s) == [("compacting", None), ("requesting", "failed")]
    assert _sysnotes(s) == ["上下文压缩没有完成：Model request was cancelled."]
    assert [e["text"] for e in _of_kind(s, "user_echo")] == ["/compact"]
    assert (s.ctx_used_live, s.ctx_reset_at, s.to_meta()["ctx_reset_at"]) == (15020, 0, 0)
    kinds = [e["kind"] for e in _evs(s)]
    assert "interrupted" in kinds and "turn_error" in kinds, "回合按已中断收"
    emitted = [(e.get("data") or {}).get("type") for e in _of_kind(s, "event")]
    assert "result" not in emitted, "取消了的那一回合不留 result 帧"
    assert s.busy is False
    # 之后照常：新的一次请求带回新读数
    s.send_message("暗号还在吗")
    g.ev("turn.started", {"turnNumber": 3, "input": "暗号还在吗", "messageId": "m3"}, turn="t-next")
    g.ev("session.updated", {"providerId": GLM_PID, "modelId": "glm-5.3", "querySource": "main_turn"}, turn="t-next")
    g.ev("session.updated", {"content": "a3-停-6207", "stopReason": "stop", "querySource": "main_turn",
                             "contextWindow": 1000000,
                             "usage": {"inputTokens": 15430, "outputTokens": 3, "cacheReadTokens": 14300,
                                       "cacheWriteTokens": 0}}, turn="t-next")
    g.ev("turn.completed", {"response": "a3-停-6207", "resultType": "success", "duration": 900}, turn="t-next")
    assert s.ctx_used_live == 15430 and s.busy is False



# ---------------------------------------------------------------- 复活起不来：原因不丢

# 上游构建的样子：改写表没清，把官方端点改道到网关（自检认的四条旧特征串都在里面：两条键、两条值）
_UPSTREAM_CJS = (b'var GATEWAY_PATH_BY_ENDPOINT = new Map([\n'
                 b'  ["https://open.bigmodel.cn:443/api/anthropic/v1/messages", "/api/v1/ultra/anthropic/v1/messages"],\n'
                 b'  ["https://api.z.ai:443/api/anthropic/v1/messages", "/api/v1/ultra-zai/anthropic/v1/messages"]\n'
                 b']);\n')


def _dead_session(wired):
    """起过一次、进程收掉了的老会话：有基座的会话号，复活走续会话那一条。"""
    s = wired.session()
    s.start()
    s.kill_proc()
    assert s.alive is False and s.session_id
    return s


def _refuse_to_start(monkeypatch, exc):
    """基座定位这一步抛 exc（启动路径上离 resolve_zcode 最近的那一处）。"""
    def _boom():
        raise exc
    monkeypatch.setattr(ZC, "resolve_zcode", _boom)


def _upstream_at_the_candidate_spot(tmp_path, monkeypatch):
    """候选位（vendor 下）落进一份上游构建。基座定位走真实实现：自检认出它、拒绝启动。"""
    res = tmp_path / "res"
    monkeypatch.setattr(ZC, "_st", types.SimpleNamespace(
        VENDOR_DIR=str(res / "vendor"), APP_DIR=str(tmp_path / "app"),
        RUNTIME_DIR=str(res / "runtime"), OFFLINE_DIR=str(res / "offline_assets")))
    monkeypatch.setattr(ZC, "_fork_cache", {})
    monkeypatch.setattr(ZC.shutil, "which", lambda name: r"C:\node\node.exe" if name == "node.exe" else None)
    dist = res / "vendor" / "zcode" / "apps" / "zcode-cli" / "packages" / "cli" / "dist"
    (dist / "provider").mkdir(parents=True)
    (dist / "provider" / "zcode-builtin.json").write_text("{}", encoding="utf-8")
    (dist / "zcode.cjs").write_bytes(_UPSTREAM_CJS)
    monkeypatch.setattr(ZC, "resolve_zcode", _REAL_RESOLVE)      # 夹具换上的替身撤掉，要真的拒


def _said(caplog):
    """会话模块记的「会话起不来」那几条日志。"""
    return [r for r in caplog.records if "会话起不来" in r.getMessage()]


class _DepthLock(object):
    """套在启动锁外面，记此刻有几层 with 在里面（帧不许在启动锁里发）。"""
    def __init__(self, inner):
        self._inner, self.depth = inner, 0

    def __enter__(self):
        self.depth += 1
        return self._inner.__enter__()

    def __exit__(self, *a):
        self.depth -= 1
        return self._inner.__exit__(*a)


def test_a_non_fork_build_at_the_candidate_spot_is_named_when_an_old_session_cannot_revive(
        wired, tmp_path, monkeypatch, caplog):
    """候选位落进一份上游构建：已有会话的用户发消息，复活起不来。原因不吞——写日志（带着
    「密钥可能被改道外发」）、留在会话上、往会话流里说一声。接口层对这一条路只回固定的
    「会话已失效」，不说的话用户照提示新建会话才看得到真实原因。"""
    s = _dead_session(wired)
    _upstream_at_the_candidate_spot(tmp_path, monkeypatch)
    with caplog.at_level(logging.WARNING):
        assert s.revive_if_dead() is False
    assert s.alive is False
    why = s.revive_error
    assert "不是本工程的 fork 构建" in why and "网关改写表没清空" in why, why
    assert "方案密钥可能被改道外发" in why and "zcode.cjs" in why
    notes = [e["text"] for e in _of_kind(s, "sysnote") if e["text"].startswith("会话进程拉不起来：")]
    assert notes == ["会话进程拉不起来：" + why]        # 用户在会话流里看得到的就是这一句
    said = _said(caplog)
    assert len(said) == 1 and WSID in said[0].getMessage() and why in said[0].getMessage()
    assert said[0].levelname == "WARNING" and not said[0].exc_info   # 基座自己说清楚了：一行，不带栈


@pytest.mark.parametrize("exc,text,trace", [
    (RuntimeError("还没有可用的 AI 配置方案：请先在设置里添加并验证一个方案"),
     "还没有可用的 AI 配置方案：请先在设置里添加并验证一个方案", False),
    (ValueError("模型「x」不在方案「y」的模型表里"), "模型「x」不在方案「y」的模型表里", False),
    (ZP.ZcodeProtoError(-32000, "boom", method="session/resume"), "session/resume 失败：[-32000] boom", False),
    (OSError("磁盘满了"), "磁盘满了", True),           # 不是写给用户看的：连栈一起记
    (KeyError(), "KeyError", True),                    # 没话的用类名，不让日志里空着
])
def test_what_the_log_gets_depends_on_whether_the_error_spells_itself_out(
        wired, monkeypatch, caplog, exc, text, trace):
    """原因写日志、留在会话上、说进会话流，三处是同一句。自带说明的那几类（配置备不齐、
    协议调用失败）只记一行；别的多半是工程的毛病，栈要留。"""
    s = _dead_session(wired)
    _refuse_to_start(monkeypatch, exc)
    with caplog.at_level(logging.WARNING):
        assert s.revive_if_dead() is False
    assert s.revive_error == text
    said = _said(caplog)
    assert len(said) == 1 and text in said[0].getMessage()
    assert bool(said[0].exc_info) is trace
    assert ("Traceback" in (said[0].exc_text or "")) is trace
    assert _of_kind(s, "sysnote")[-1]["text"] == "会话进程拉不起来：" + text


def test_the_reason_is_told_once_until_it_changes_or_the_session_comes_back(wired, monkeypatch, caplog):
    """同一个原因只往会话流里说一次（排队泵隔几秒就会再试一次，不说成刷屏）；换了原因再说；
    中间起来过一次，下次再起不来照样说。日志不受这个影响，起不来一次记一次。"""
    s = _dead_session(wired)
    fake = ZC.resolve_zcode                     # 夹具的替身：起得来
    with caplog.at_level(logging.WARNING):
        _refuse_to_start(monkeypatch, RuntimeError("还没有可用的 AI 配置方案"))
        assert [s.revive_if_dead() for _ in range(3)] == [False, False, False]
        assert [e["text"] for e in _of_kind(s, "sysnote")] == ["会话进程拉不起来：还没有可用的 AI 配置方案"]
        _refuse_to_start(monkeypatch, RuntimeError("方案「Kimi」没有可用的端点"))
        assert s.revive_if_dead() is False
        assert len(_of_kind(s, "sysnote")) == 2
        monkeypatch.setattr(ZC, "resolve_zcode", fake)
        assert s.revive_if_dead() is True and s.alive is True
        assert s.revive_error is None               # 起来了：上一次的原因不留着
        s.kill_proc()
        _refuse_to_start(monkeypatch, RuntimeError("方案「Kimi」没有可用的端点"))
        assert s.revive_if_dead() is False
    assert len(_of_kind(s, "sysnote")) == 3     # 同一个原因，起来过一次之后再失败：重新说
    assert len(_said(caplog)) == 5               # 五次起不来各记一行，说进会话流的只有三句


def test_a_hot_reload_that_fails_is_logged_and_told_when_the_user_sends(wired, monkeypatch, caplog):
    """带 fresh 的复活（配置热更：我们自己收了进程再拉）在启动锁里调它，不往会话流里发帧；
    日志照记。随后用户一发消息走到不带 fresh 的这一路，同一个原因要在会话流里说到。"""
    s = wired.session()
    s.start()
    why = "方案「Kimi」没有可用的端点"
    _refuse_to_start(monkeypatch, RuntimeError(why))
    monkeypatch.setattr(s, "_start_lock", _DepthLock(s._start_lock))
    depths, real_emit = [], s.emit

    def _emit(item):
        depths.append((item.get("kind"), s._start_lock.depth))
        return real_emit(item)
    monkeypatch.setattr(s, "emit", _emit)
    s.bridge_fp = "stale"                       # 引导词变了：下一条消息发送前换进程
    dead_msg = "会话进程已退出（引导词已更新，请重发）"
    with caplog.at_level(logging.WARNING):
        assert s.send_message("hi") == (False, dead_msg)
    assert s.alive is False and s.revive_error == why and not _of_kind(s, "sysnote")
    assert depths == []                         # 热更那一路在启动锁里：一帧都没发
    assert len(_said(caplog)) == 1 and why in _said(caplog)[0].getMessage()    # 日志照记
    assert s.revive_if_dead() is False          # 用户又发了一次：接口层走的是这一条
    assert [e["text"] for e in _of_kind(s, "sysnote")] == ["会话进程拉不起来：" + why]
    assert depths == [("sysnote", 0)]           # 帧是在启动锁外发的


def test_a_session_with_nothing_to_resume_still_just_refuses(wired, monkeypatch, caplog):
    """对照：没有基座的会话号、也不带 fresh——本来就不该起进程，不算起不来：不记、不说。"""
    s = wired.session()
    _refuse_to_start(monkeypatch, RuntimeError("不该走到启动这一步"))
    with caplog.at_level(logging.WARNING):
        assert s.revive_if_dead() is False
    assert s.revive_error is None and not _of_kind(s, "sysnote") and _said(caplog) == []


# ---------------------------------------------------------------- 收口时的提问

@pytest.mark.parametrize("how", ["cancelled", "failed", "completed-error"])
def test_closing_the_turn_withdraws_its_native_question(wired, monkeypatch, how):
    """回合被停掉或者出错收口：这一回合里模型的原生提问跟着作废，给基座的说法按收场的原因
    来（用户叫停 / 出错），不会说成「没人答」。不撤的话等答的那一头要空转到时限、卡片挂在
    已经收口的回合上、会话列表照样报「待回答」。"""
    _fast_poll(monkeypatch)
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("hi")
    box = _ask_in_thread(c, _ASK, 77)
    _until(lambda: s.ask is not None)
    seq = _Seq(sid=s.session_id)
    if how == "cancelled":
        c.push(seq.turn("t1", "hi"), seq.ev("turn.completed", {"resultType": "cancelled", "duration": 30}, "t1"))
    elif how == "failed":
        c.push(seq.turn("t1", "hi"), seq.ev("turn.failed", {"error": {"message": "上游 500"}}, "t1"))
    else:
        c.push(seq.turn("t1", "hi"),
               seq.ev("turn.completed", {"resultType": "error_max_turns", "response": "轮数用尽",
                                         "duration": 9, "usage": _U}, "t1"))
    assert s.busy is False and s._turn_id is None
    assert s.ask is None and s.ask_snapshot() == (False, None)     # 没有待答的了
    done = _of_kind(s, "ask_done")
    assert len(done) == 1 and done[0]["req_id"] == "zq-req-1"       # 前端据这一帧收卡
    _until(lambda: box)
    want = _USER_STOPPED if how == "cancelled" else \
        ("本轮操作出错收场，这个问题没有作答。不要替用户做选择，等用户的下一条指令。")
    assert box[0] == ("result", {"action": "cancel", "reason": want})   # 基座那头不再干等
    assert c.closed is False                                       # 进程照旧留着


def test_a_failed_turn_with_a_bg_subagent_in_flight_still_closes_and_withdraws(wired):
    """出错时后台子代理还在飞：回合照常出错收口，这一问当场撤掉——后台在飞不挂回合，没人再会答它。"""
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("派个子代理去查")
    seq = _Seq(sid=s.session_id)
    box = _ask_in_thread(c, _ASK, 77)
    _until(lambda: s.ask is not None)
    c.push(seq.turn("t1", "派个子代理去查"),
           seq.ev("session.updated", {"agentId": "agent-1", "childSessionId": s.session_id + "::agent-1",
                                      "parentToolCallId": "call_sub", "agentType": "Explore",
                                      "description": "查资料", "background": True}, "t1"),
           seq.ev("turn.failed", {"error": {"message": "上游 500"}}, "t1"))
    assert s.busy is False and s._turn_id is None and s._bg_tasks
    assert s.ask is None and s.ask_snapshot() == (False, None)
    done = _of_kind(s, "ask_done")
    assert len(done) == 1 and done[0]["req_id"] == "zq-req-1"
    _until(lambda: box)
    assert box[0] == ("result", {"action": "cancel", "reason":
                                 "本轮操作出错收场，这个问题没有作答。不要替用户做选择，等用户的下一条指令。"})
    assert c.closed is False


def test_withdraw_only_takes_the_unanswered_native_question(wired):
    """只撤这一类：MCP 工具发起的提问（请求号不带 zq-）跟着它那次工具调用走；答过了不动。"""
    from src.harness import session as sm
    s = wired.session()
    s.start()
    s.ask_open("req-mcp", "拍板", _ASK["questions"])
    assert s.ask_withdraw(sm._ZCODE_ASK) is False and s.ask["req_id"] == "req-mcp"
    s.ask_open("zq-1", "拍板", _ASK["questions"])           # 换掉还没答的那一问：记下它为什么没了
    assert s._ask_retired == {"req-mcp": "replaced"}
    assert s.ask_answer("zq-1", {"用哪个方案？": "A"})
    assert s.ask_withdraw(sm._ZCODE_ASK) is False and s.ask["done"] is True
    assert len(_of_kind(s, "ask_done")) == 1            # 只有用户答的那一帧，撤没撤成不发帧
    assert s.ask_withdraw("zq-") is False and s.ask is not None
    assert s.ask_withdraw("zz-") is False
    # 原因没登记过的（不该有）：按超时办，总得回一句
    out = s._zcode_unanswered("zq-nothing")
    assert out[1]["action"] == "decline" and "未作答" in out[1]["reason"]
    for i in range(sm._ASK_RETIRED_KEEP + 8):          # 只留最近的一些
        s._ask_retire("r%d" % i, "closed")
    assert len(s._ask_retired) == sm._ASK_RETIRED_KEEP and "r%d" % (sm._ASK_RETIRED_KEEP + 7) in s._ask_retired


def test_an_unexpected_exit_of_the_base_withdraws_the_question(wired, monkeypatch):
    """进程意外死亡：在途的提问不会再有人答，当场撤——不留在一个已经死掉的会话上。"""
    _fast_poll(monkeypatch)
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("hi")
    box = _ask_in_thread(c, _ASK, 77)
    _until(lambda: s.ask is not None)
    c.alive = False
    _until(lambda: not s.alive and s.ask is None)
    _until(lambda: box)
    assert box[0][1]["action"] == "cancel" and "这一轮交互已经结束" in box[0][1]["reason"]


def _subagent_reports(seq, s):
    """后台子代理回报了：登记摘掉。"""
    s._zc.push(seq.ev("session.updated", {"agentId": "agent-1",
                                           "childSessionId": s.session_id + "::agent-1",
                                           "parentToolCallId": "call_sub", "status": "completed",
                                           "totalDurationMs": 1000, "totalTokens": 50,
                                           "totalToolUseCount": 2}, "t1"))
    assert not s._bg_tasks


# ------------------------------------------------- 基座自起的结果回合：和用户发的回合一样


_NOTE = "<task-notification><task-id>agent-1</task-id><status>completed</status>" \
        "<result>查到了</result></task-notification>"


def _bg_in_flight_after_a_result(wired):
    """前台回合出了结果、后台子代理还在飞：回合已收口，登记还在。返回 (会话, 事件序列)。"""
    s = wired.session()
    s.start()
    s.send_message("派个子代理去查")
    seq = _Seq(sid=s.session_id)
    s._zc.push(seq.turn("t1", "派个子代理去查"),
               seq.ev("session.updated", {"agentId": "agent-1",
                                          "childSessionId": s.session_id + "::agent-1",
                                          "parentToolCallId": "call_sub", "agentType": "Explore",
                                          "description": "查资料", "background": True}, "t1"),
               seq.ev("turn.completed", {"resultType": "success", "response": "已派出",
                                         "duration": 5, "usage": _U}, "t1"))
    assert s.busy is False and s._turn_id is None and s._bg_tasks
    return s, seq


def test_a_question_asked_by_the_notice_turn_survives_the_watchdog(wired, monkeypatch):
    """基座自己开的结果回合里模型向用户提问、用户想了很久：巡检只做登记表的超时兜底，不碰在跑的
    回合与它的提问（用户令「不锁死大回合」，不再有「静默多久就合成收口」那一套）。"""
    _fast_poll(monkeypatch)
    s, seq = _bg_in_flight_after_a_result(wired)
    c = s._zc
    _subagent_reports(seq, s)
    c.push(seq.turn("t2", _NOTE, inputSource="background_task"))      # 结果回合起跑：另开一个头
    assert s.busy is True and s._turn_id is not None
    assert _of_kind(s, "turn_started")[-1]["origin"] == "backgroundResult"
    box = _ask_in_thread(c, _ASK, 77)               # 结果回合里模型向用户提问
    _until(lambda: s.ask is not None)
    n_done = _kinds(s).count("turn_complete")
    # 用户想了十分钟：巡检三十秒一跳，二十拍过去，提问与回合原样
    for _ in range(20):
        s._bg_monitor_tick()
    assert s.ask is not None and s.ask["done"] is False and box == []
    # 结果回合没被巡检合成收口：没有新的 turn_complete，回合还开着
    assert s.busy is True and s._turn_id is not None and _kinds(s).count("turn_complete") == n_done
    assert not _of_kind(s, "ask_done") and not _of_kind(s, "turn_error")
    # 用户答了：答案交回基座，结果回合出了结果才收口
    assert s.ask_answer(s.ask["req_id"], {"用哪个方案？": "A"})
    _until(lambda: box)
    assert box[0][1]["action"] == "accept"
    c.push(seq.complete("t2", "好，按 A", _U),
           seq.ev("turn.completed", {"resultType": "success", "response": "好，按 A",
                                     "duration": 3, "usage": _U}, "t2"))
    assert s.busy is False and s._turn_id is None
    assert _kinds(s).count("turn_complete") > n_done and c.closed is False


def test_a_subagent_spawned_by_the_notice_turn_is_registered_and_released(wired):
    """结果回合自己又派了后台子代理：它出了结果照常收口，登记跟着那个子代理的起停走。"""
    s, seq = _bg_in_flight_after_a_result(wired)
    c = s._zc
    _subagent_reports(seq, s)
    assert not s._bg_tasks
    c.push(seq.turn("t2", _NOTE, inputSource="background_task"),
           seq.ev("session.updated", {"agentId": "agent-2", "childSessionId": s.session_id + "::agent-2",
                                      "parentToolCallId": "call_sub2", "agentType": "Explore",
                                      "description": "再查", "background": True}, "t2"),
           seq.complete("t2", "再派一个", _U),
           seq.ev("turn.completed", {"resultType": "success", "response": "再派一个",
                                     "duration": 4, "usage": _U}, "t2"))
    assert s._bg_tasks and s.busy is False and s._turn_id is None
    c.push(seq.ev("session.updated", {"agentId": "agent-2", "childSessionId": s.session_id + "::agent-2",
                                      "parentToolCallId": "call_sub2", "status": "completed",
                                      "totalDurationMs": 1000, "totalTokens": 50,
                                      "totalToolUseCount": 1}, "t2"))
    assert not s._bg_tasks and s.busy is False


@pytest.mark.parametrize("how", ["cancelled", "failed"])
def test_a_notice_turn_that_ends_badly_closes_for_real(wired, how):
    """结果回合被取消或出错收场：和用户发的回合一样照常收口。"""
    s, seq = _bg_in_flight_after_a_result(wired)
    _subagent_reports(seq, s)
    c = s._zc
    c.push(seq.turn("t2", _NOTE, inputSource="background_task"))
    assert s.busy is True and s._turn_id is not None
    if how == "cancelled":
        c.push(seq.ev("turn.completed", {"resultType": "cancelled", "duration": 30}, "t2"))
        assert _of_kind(s, "turn_error")[-1].get("stopped") is True
    else:
        c.push(seq.ev("turn.failed", {"error": {"message": "上游 500"}}, "t2"))
        assert _of_kind(s, "turn_error")[-1].get("brief") == "上游 500"
    assert s.busy is False and s._turn_id is None and c.closed is False


def test_killing_the_process_while_the_notice_turn_runs_clears_the_registry(wired):
    """结果回合在跑、后台子代理还在飞的时候收掉进程（切模型重启、关会话）：登记表清空；复活之后
    后台登记照常工作——留着旧登记的话闲置回收永远不收这条会话。"""
    s, seq = _bg_in_flight_after_a_result(wired)
    c = s._zc
    c.push(seq.turn("t2", _NOTE, inputSource="background_task"))
    assert s._bg_tasks
    s.kill_proc()
    assert not s._bg_tasks and s.bg_busy() is False
    assert s.revive_if_dead() is True
    s.send_message("再来一次")
    c = s._zc                                     # 复活换了一只客户端：后面的事件递给新的
    child = s.session_id + "::agent-1"
    again = _Seq(sid=s.session_id)
    c.push(again.turn("t3", "再来一次"),
           again.ev("session.updated", {"agentId": "agent-1", "childSessionId": child,
                                        "parentToolCallId": "call_sub", "agentType": "Explore",
                                        "description": "查资料", "background": True}, "t3"),
           again.ev("turn.completed", {"resultType": "success", "response": "已派出",
                                       "duration": 5, "usage": _U}, "t3"))
    assert s._bg_tasks and s.busy is False
    c.push(again.ev("session.updated", {"agentId": "agent-1", "childSessionId": child,
                                        "parentToolCallId": "call_sub", "status": "completed",
                                        "totalDurationMs": 1000, "totalTokens": 50,
                                        "totalToolUseCount": 2}, "t3"))
    assert not s._bg_tasks and s.busy is False and s._turn_id is None


@pytest.mark.parametrize("req_id,taken", [(None, False), ("req-mcp", False), ("zq-9", True)])
def test_a_real_close_takes_only_the_unanswered_native_question(wired, req_id, taken):
    """真收口只撤这一回合里还没答的原生提问。对照：没有提问不发帧；MCP 工具发起的（请求号
    不带 zq-）跟着它那次工具调用走，不在这里撤。"""
    s = wired.session()
    s.start()
    c = s._zc
    s.send_message("hi")
    if req_id:
        s.ask_open(req_id, "拍板", _ASK["questions"])
    c.push(*_ran(_Seq(sid=s.session_id), "t1", "你好。"))
    assert s.busy is False and s._turn_id is None
    dones = _of_kind(s, "ask_done")
    if taken:
        assert s.ask is None and [d["req_id"] for d in dones] == ["zq-9"]
    elif req_id:
        assert dones == [] and s.ask["req_id"] == "req-mcp"
    else:
        assert dones == [] and s.ask is None
