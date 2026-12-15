# -*- coding: utf-8 -*-
"""超大会话进后端测试面：归约器、协议出口、路由拿一份「连续工作一整天」形态的会话跑一遍。

同一组用例跑三个数据源：
  synthetic  合成的「一整天」剧本（形态照那种会话逐段定的，内容是占位文字）——入库，常跑；
  many       合成的「回合多」剧本（上百个回合、规模按真实的长会话量的分档抽）——入库；做完的回合过程收进「已工作」
             之后全篇还有几十屏，快速翻滚与导轨远跳这类问题只在它身上量得到；
  real       本会话真实的回合清单——只在工程内 .temp 里，不入库；不在就整组明确跳过，不假绿。
三个源都经真账本、真归约器，再换进程形态重建，走的是同一个检查函数（big_session.check）：
  · 落盘位置由被测代码自己报，全在工程内 .temp；
  · 出线快照的形态对得上规格（窗口第一行所属的回合没有头、回合被隔成几段又回来、最大的回合上千行……）；
  · 逐字流出了一段的实时路与重建出的投影逐行一致；
  · 首屏（尾部一窗）加往前补的页正好铺满全量投影，页数、上限、到头的标记都对；
  · 订阅与补页两条路由在它上面的表现与耗时；
  · 回放把转写里的续接总结折成分割线（冷开一个会话时，投影是照回放重建的）。"""
import json
import os
import sys
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# offload 形态下主进程没有 harness 路由（请求落到 worker 落点 → 503），必须在 import src.server 之前置位
os.environ.setdefault("CLAUDE_INLINE", "1")

from tests.helpers import big_session as bs

STREAMED = 40                 # 剧本末尾这么多条思考逐字流出
REAL = os.path.join(ROOT, ".temp", "unify", "verify", "real_turns.json")
SOURCES = ["synthetic", "many", pytest.param("real", marks=pytest.mark.skipif(
    not os.path.isfile(REAL),
    reason="本会话的真实数据不在：它只留工程内 .temp\\unify\\verify\\real_turns.json，不入库"))]


@pytest.fixture(scope="module", params=SOURCES)
def built(request):
    plan = None
    if request.param == "real":
        with open(REAL, encoding="utf-8") as f:
            plan = bs.steps_from_turns(json.load(f)["turns"])
    b = bs.build(stream_last=STREAMED, plan=plan, script="many" if request.param == "many" else "day")
    b.source, b.exact = request.param, request.param == "synthetic"
    b.rules = "many" if request.param == "many" else "day"      # 「回合多」的形态规则对着全量投影量
    try:
        yield b
    finally:
        b.close()


def _ids(rows):
    return [r["rowId"] for r in rows]


def _user_turns(rows):
    return sum(1 for r in rows if r.get("kind") == "user_input" and str(r.get("text") or "").strip())


def test_the_whole_thing_holds_together(built):
    assert bs.check(built, exact=built.exact, script=built.rules) == []


def test_synthetic_plan_counts(built):
    if not built.exact:
        pytest.skip("只对「一整天」的合成数据：逐段照剧本来的，数目要对得上剧本")
    whole = built.cold.snap["rows"]
    assert (_user_turns(whole), len(whole), len(built.rows)) == (27, 3097, 2823)
    assert built.streamed == STREAMED


def _turns_by_hand(rows):
    """测试自己按规则数的回合清单：回合号底下只有回合头和一条续接总结的不算回合；其余每个回合开口那条提问
    （头一条用户消息）算一枚，返回 [(回合号, 那一行的行号)]。"""
    msgs = {}
    for r in rows:
        tid = r.get("turnId") or ""
        if tid and r.get("kind") != "turn_header":
            msgs.setdefault(tid, []).append(r)
    cont = set(tid for tid, ms in msgs.items()
               if len(ms) == 1 and ms[0].get("kind") == "user_input"
               and str(ms[0].get("text") or "").strip().startswith("This session is being continued from a previous conversation"))
    out, ask = [], {}
    for r in rows:
        tid = r.get("turnId") or ""
        if not tid or tid in cont:
            continue
        if tid not in ask:
            ask[tid] = 0
            out.append(tid)
        if not ask[tid] and r.get("kind") == "user_input":
            ask[tid] = r["rowId"]
    return [(tid, ask[tid]) for tid in out if ask[tid]]


def test_snapshot_carries_the_turn_list_the_rail_needs(built):
    """出线快照带着全量投影的回合清单——导轨画刻度用。前端手里只有尾部一窗，窗口之外的回合只能由服务端给；
    导轨不能把全量行都拉进展示模型（全量在手里时，会话进行中每来一条增量都要过一遍全部的行）。"""
    whole = built.cold.snap["rows"]
    turns = built.cold.snapshot_wire(last_rows=60)["turns"]
    assert [(t["t"], t["u"]) for t in turns] == _turns_by_hand(whole), "有提问的回合各一项、按行序"
    first = {}
    for r in whole:
        first.setdefault(r.get("turnId") or "", r["rowId"])
    assert all(t["f"] == first[t["t"]] for t in turns), "每一项的第一行就是那个回合在投影里的第一行"
    assert all(t["f"] <= t["u"] for t in turns), "提问排在回合第一行的后面或就是它"
    assert all(whole[t["u"] - 1]["kind"] == "user_input" and whole[t["u"] - 1]["turnId"] == t["t"] for t in turns)
    assert all(len(t["x"]) <= 161 and "\n" not in t["x"] for t in turns), "预览压成一行、不超过 160 字（太长加省略号）"
    assert all(sorted(t) == ["f", "t", "u", "x"] for t in turns), "每项只有四个字段：刻度大小统一，不带行数"
    assert not any(t["x"].startswith("This session is being continued") for t in turns), "续接的总结不是提问"
    head = built.cold.snapshot_wire(tail_turns=0, last_rows=60)
    assert (len(head["rows"]), head["turns"]) == (60, turns), "只给尾部一窗的快照带的也是全量的清单"
    assert len(turns) > len([t for t in turns if t["f"] >= head["firstRowId"]]), "窗口之外的回合也在清单里"
    if built.exact:
        assert len(turns) == 11, "「一整天」：全量投影里有提问的回合正好 11 个"
    elif built.source == "many":
        assert len(turns) >= 140, "「回合多」：有提问的回合上百个"
    else:
        assert len(turns) >= 40, "本会话：有提问的回合有几十个"


# ---- 路由：订阅与补页 ----
def _parse(block):
    """一帧文本 → (事件名, data 解析后的对象)。只按换行分行：data 里的 U+2028 这类字符 str.splitlines() 也当行边界，
    真实会话的工具输出里就有，按它切会把一帧切成半截。"""
    ev = data = None
    for line in block.decode("utf-8").split("\n"):
        line = line.rstrip("\r")
        if line.startswith("event:"):
            ev = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
    return (ev, json.loads(data) if data else {}) if ev else None


def _read(qs, limit=40.0):
    """打一次 /v4/stream，读到心跳为止（最多等 limit 秒）。"""
    from src.server import app
    r = app.test_client().get("/api/harness/v4/stream?" + qs)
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
                    if fr[0] == "ka" or time.time() - t0 > limit:
                        return frames
    finally:
        r.close()
    return frames


def _page(sid, before, limit=""):
    from src.server import app
    r = app.test_client().get("/api/harness/v4/older?sid=%s&before=%d%s" % (sid, before, "&limit=%s" % limit if limit != "" else ""))
    assert r.status_code == 200, r.status_code
    return json.loads(r.data.decode("utf-8"))


@pytest.fixture
def served(built, monkeypatch):
    """订阅与取页都打到这一份重建出的投影上。"""
    from src.harness import routes as R
    from src.harness import v4hub as H
    stub = types.SimpleNamespace(session_id=built.sid, sid=built.sid)
    real = built.cold.wait_frames
    monkeypatch.setattr(built.cold, "wait_frames", lambda ver, tmo: real(ver, min(tmo, 0.3)))
    monkeypatch.setattr(R, "_get_or_create", lambda sid: stub if sid else None)
    monkeypatch.setattr(R, "_ensure_gc", lambda: None)
    monkeypatch.setattr(H, "v4_main_feed", lambda s, acquire=False: built.cold)
    monkeypatch.setattr(H, "v4_main_want", lambda sid: None)
    return built


def test_stream_gives_the_tail_the_window_and_the_gap(served):
    sid = served.sid
    rows = served.cold.snap["rows"]
    whole = _ids(rows)
    fr = _read("sid=%s&topic=main&tail=%d" % (sid, bs.TAIL_ROWS))
    assert (fr[0][0], fr[0][1]["mode"], fr[1][0], fr[1][1]["kind"]) == ("ack", "snapshot", "frame", "snapshot")
    snap = fr[1][1]["snapshot"]
    assert _ids(snap["rows"]) == whole[-bs.TAIL_ROWS:]
    assert (snap["older"], snap["turnsTotal"]) == (True, _user_turns(rows))
    assert [f[1].get("kind") for f in fr[2:] if f[0] == "frame"] == [], "页不在这条流上发"
    # 带着已有的第一行来：从那一行出到末尾，已有的画面不动
    first = served.rows[0]["rowId"]
    since = whole[max(0, whole.index(first) - 300)]
    fr = _read("sid=%s&topic=main&from=%d" % (sid, since))
    snap = fr[1][1]["snapshot"]
    assert (_ids(snap["rows"]), snap["firstRowId"]) == (whole[whole.index(since):], since)
    assert snap["older"] is (since > whole[0])


def test_stream_gives_the_whole_window_quickly(served):
    sid = served.sid
    t0 = time.perf_counter()
    fr = _read("sid=%s&topic=main" % sid)
    ms = (time.perf_counter() - t0) * 1000
    assert _ids(fr[1][1]["snapshot"]["rows"]) == _ids(served.rows)
    assert ms < 10_000, "整窗快照出线用了 %.0f 毫秒" % ms


def test_older_route_pages_back_to_the_first_row(served):
    sid = served.sid
    whole = _ids(served.cold.snap["rows"])
    got, before, rounds = list(whole[-bs.TAIL_ROWS:]), whole[-bs.TAIL_ROWS], 0
    while True:
        pg = _page(sid, before, 200)
        assert pg["ok"] is True and pg["before"] == before and pg["epoch"] == served.cold.epoch
        assert all(i < before for i in _ids(pg["rows"]))
        got = _ids(pg["rows"]) + got
        rounds += 1
        if not pg["rows"]:
            assert pg["more"] is False
            break
        before = pg["rows"][0]["rowId"]
        assert rounds < 200, "页没有到头"
    assert got == whole
    assert rounds == (len(whole) - bs.TAIL_ROWS + bs.PAGE_ROWS) // bs.PAGE_ROWS + 1
    top = whole[-bs.TAIL_ROWS]
    assert len(_page(sid, top, 0)["rows"]) == 60
    assert _page(sid, top, 999)["rows"] == _page(sid, top, 200)["rows"] and len(_page(sid, top, 200)["rows"]) == 200


def test_older_route_stays_brisk(served):
    from src.server import app
    sid = served.sid
    t0 = time.perf_counter()
    r = app.test_client().get("/api/harness/v4/older?sid=%s&before=%d&limit=200" % (sid, served.rows[0]["rowId"]))
    ms = (time.perf_counter() - t0) * 1000
    assert r.status_code == 200 and len(json.loads(r.data.decode("utf-8"))["rows"]) == 200
    assert ms < 5_000, "补一页用了 %.0f 毫秒" % ms


# ---- 回放：转写里的续接总结 ----
RENEW_TEXT = "会话自动续命（上下文摘要已并入模型记忆）"


def _user_line(i, content):
    """转写里的一条用户消息，照 CLI 落盘的紧凑格式写：回放读行时按原始行字面量预筛（'"type":"user"'），
    键值之间留了空格的行整行不读。"""
    return json.dumps({"type": "user", "uuid": "u%d" % i, "timestamp": "2026-12-13T0%d:00:00Z" % i,
                       "message": {"role": "user", "content": content}},
                      ensure_ascii=False, separators=(",", ":")) + "\n"


@pytest.fixture
def replay(isolation_gate, tmp_path, monkeypatch):
    """回放只读沙箱用户目录里的一份转写。它还会去读工具数据目录里的两份日志（中断与退出、警示）：
    那两处测试隔离管不到，换成空的。"""
    from src.harness import transcript as TX
    home = tmp_path / "home"
    d = home / ".claude" / "projects" / "占位工程"
    d.mkdir(parents=True)

    def put(sid, middle):
        with open(d / (sid + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(_user_line(1, "先说一句"))
            f.write(_user_line(2, middle))
            f.write(_user_line(3, "再说一句"))
        return types.SimpleNamespace(session_id=sid, lineage=None)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(TX, "_trace_read", lambda sid: [])
    monkeypatch.setattr(TX, "_notice_log_read", lambda sid: [])
    # 用户目录是回放自己解出来的，不认这里设过的环境变量：让它报一遍
    assert os.path.realpath(os.path.expanduser("~")) == os.path.realpath(str(home))
    return put


def _shape(lines):
    return [(x.get("role"), x.get("text", "")[:16]) for x in lines]


@pytest.mark.parametrize("content", [
    pytest.param(bs.CONTINUED + "\n\n这里是摘要", id="字符串"),
    pytest.param("  " + bs.CONTINUED + "  ", id="首尾带空白"),
    pytest.param([{"type": "text", "text": bs.CONTINUED + "\n\n这里是摘要"}], id="列表"),
])
def test_replay_folds_the_continued_summary_into_a_renew_mark(replay, content):
    from src.harness.transcript import transcript_for
    lines = transcript_for(replay("sess_replay", content))
    assert _shape(lines) == [("user", "先说一句"), ("renew", RENEW_TEXT[:16]), ("user", "再说一句")]
    assert lines[1]["ts"] == "2026-12-13T02:00:00Z" and lines[1]["text"] == RENEW_TEXT, "分割线带着那条消息的时刻与固定文案"
    assert all("This session is being continued" not in str(x.get("text")) for x in lines), "原文不上画面"
    assert len(lines) == 3, "不另开一个只有气泡的空回合"


def test_replay_keeps_a_message_that_only_looks_like_the_summary(replay):
    """对照：开头不是那一句的照用户消息回放——上面折掉的是认那一句话，不是认「长消息」。"""
    from src.harness.transcript import transcript_for
    look = bs.CONTINUED.replace("being continued", "was continued") + "\n\n这里是摘要"
    lines = transcript_for(replay("sess_look", look))
    assert _shape(lines) == [("user", "先说一句"), ("user", look[:16]), ("user", "再说一句")]
    assert all(x.get("role") != "renew" for x in lines)
