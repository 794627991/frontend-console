# -*- coding: utf-8 -*-
"""主投影重建的合成那一段：日志开始记之前的历史只有转写，要把它翻回事件。

翻得对不对只有一条标准——同一段经过，实时会发什么事件，合成出来的就得是什么
事件。实时与重建共用一个归约器，归约器只认事件；事件对上了，刷新前后看到的才是
同一份投影。这里逐种转写行对照，另钉住分界截断与行序。

纯内存：历史行直接给到收集那一步，转写不读盘，不依赖真实 session / CLI。账本是真的
对象（合成出来的事件由它盖章），但不落账。
"""
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.eventlog.log import SessionEventLog                 # noqa: E402
from src.harness import v4rebuild as RB                    # noqa: E402

T = 1_800_000_000_000
EPOCH = [""]                   # 本条用例那个账本的代际（期望信封里要用）


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    pass


def at(sec):
    return T + sec * 1000


def iso(sec):
    import datetime
    return datetime.datetime.fromtimestamp(
        at(sec) / 1000, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + (
            "%03dZ" % (at(sec) % 1000))


# ---- 期望：实时会发出的事件 ----

def env(kind, sec, turn, **data):
    out = {"seq": 0, "ts": at(sec), "epoch": EPOCH[0], "sid": "s1", "kind": kind,
           # CLI 的帧落账时记作 cli_stream，其余类型与事件名同名
           "type": "cli_stream" if kind == "event" else kind, "data": data}
    if turn:
        out["turn"] = turn
    return out


def frame(sec, turn, mtype, content, model=""):
    message = {"role": mtype, "content": content}
    if model:
        message["model"] = model
    return env("event", sec, turn, type=mtype, message=message)


def opened(sec, turn, origin="userInput"):
    return env("turn_started", sec, turn, origin=origin)


def closed(sec, turn, worked, err=False):
    return env("turn_error" if err else "turn_complete", sec, turn, duration_ms=worked,
               **({"brief": "回合异常收尾"} if err else {}))


def echoed(sec, turn, text, files=()):
    return env("user_echo", sec, turn, text=text, files=list(files), images=[])


def called(sec, turn, tid, name, inp):
    return frame(sec, turn, "assistant",
                 [{"type": "tool_use", "id": tid, "name": name, "input": inp}])


def resulted(sec, turn, tid, content, is_error=False):
    return frame(sec, turn, "user",
                 [{"type": "tool_result", "tool_use_id": tid,
                   "content": content, "is_error": is_error}])


# ---- 输入：转写解析出来的行 ----

def user(sec, text, **kw):
    return dict({"role": "user", "ts": iso(sec), "text": text}, **kw)


def said(sec, text, model=""):
    return {"role": "assistant", "ts": iso(sec), "text": text, "model": model}


def thought(sec, text):
    return {"role": "thinking", "ts": iso(sec), "text": text}


def call(sec, name, tid, inp, result=None, err=False):
    return {"role": "tool", "ts": iso(sec), "text": name, "summary": "",
            "input": inp, "result": result, "err": err, "tid": tid}


def note(sec, kind, text="[团队] 审核 答复了你的 @"):
    return {"role": "sysnote", "kind": kind, "text": text, "ts": iso(sec)}


def exited(sec, text):
    return {"role": "exit", "text": text, "ts": iso(sec)}


def peer(sec, name, text):
    return {"role": "peer", "name": name, "text": text, "ts": iso(sec)}



def renewed(sec, text):
    return {"role": "renew", "text": text, "ts": iso(sec)}


@pytest.fixture
def synthesize(monkeypatch):
    """给定历史行 → 合成出来的信封列表。"""
    def run(lines, upto=None, head_events=(), open_turn=""):
        rows = [dict(x) for x in lines]
        monkeypatch.setattr(RB, "_history_rows", lambda s, u, head: list(rows))
        log = SessionEventLog("s1")
        EPOCH[0] = log.epoch
        s = types.SimpleNamespace(sid="s1", session_id=None, _turn_id="", busy=False,
                                  log=log)
        out = RB.synthesize_history(s, upto, head_events, open_turn)
        assert log.last_seq == 0 and not log.journal_scan()["exists"], "合成不许落账"
        return out
    return run


# ---- 用户回合与回合里的内容 ----

def test_a_user_message_opens_a_turn_and_is_echoed_into_it(synthesize):
    assert synthesize([user(10, "你好", files=["a.txt"], imageN=2)]) == [
        opened(10, "h1"), echoed(10, "h1", "你好", files=["a.txt"]),
        closed(10, "h1", worked=0)]


def test_two_user_messages_are_two_turns(synthesize):
    assert synthesize([user(10, "第一问"), said(12, "第一答", "m1"), user(20, "第二问")]) == [
        opened(10, "h1"), echoed(10, "h1", "第一问"),
        frame(12, "h1", "assistant", [{"type": "text", "text": "第一答"}], model="m1"),
        closed(12, "h1", worked=2000),
        opened(20, "h2"), echoed(20, "h2", "第二问"),
        closed(20, "h2", worked=0)]


def test_a_turn_ends_with_its_last_content_not_with_what_happened_after(synthesize):
    """用户读完答复隔了十分钟才问下一句：这十分钟不是工作时间。进程在答复之后
    很久才退出，同理。"""
    assert synthesize([user(10, "问"), said(40, "答"), exited(900, "会话进程已结束"),
                       user(1000, "再问")]) == [
        opened(10, "h1"), echoed(10, "h1", "问"),
        frame(40, "h1", "assistant", [{"type": "text", "text": "答"}]),
        closed(40, "h1", worked=30000),
        env("exit", 900, "", text="会话进程已结束"),
        opened(1000, "h2"), echoed(1000, "h2", "再问"),
        closed(1000, "h2", worked=0)]


def test_thinking_text_and_tool_calls_belong_to_the_turn_that_is_open(synthesize):
    lines = [user(10, "跑一下"), thought(11, "先看看目录"),
             said(12, "我看一下", "m1"), call(13, "Bash", "tu1", {"command": "ls"}, "a.py"),
             said(16, "有一个文件", "m1")]
    assert synthesize(lines) == [
        opened(10, "h1"), echoed(10, "h1", "跑一下"),
        frame(11, "h1", "assistant", [{"type": "thinking", "thinking": "先看看目录"}]),
        frame(12, "h1", "assistant", [{"type": "text", "text": "我看一下"}], model="m1"),
        called(13, "h1", "tu1", "Bash", {"command": "ls"}),
        resulted(16, "h1", "tu1", "a.py"),
        frame(16, "h1", "assistant", [{"type": "text", "text": "有一个文件"}], model="m1"),
        closed(16, "h1", worked=6000)]


def test_a_tool_result_is_dated_by_the_row_after_the_call(synthesize):
    """转写只给调用行记了时刻；结果回来的时刻只能取下一行的。调用是最后一行时
    结果与调用同刻。"""
    alone = synthesize([call(10, "Read", "tu1", {"file_path": "x"}, "内容")])
    assert alone == [opened(10, "h1", "backgroundResult"), called(10, "h1", "tu1", "Read",
                                                                  {"file_path": "x"}),
                     resulted(10, "h1", "tu1", "内容"), closed(10, "h1", worked=0)]
    followed = synthesize([call(10, "Read", "tu1", {"file_path": "x"}, "内容"),
                           call(30, "Read", "tu2", {"file_path": "y"}, "内容2")])
    assert followed[2:4] == [resulted(30, "h1", "tu1", "内容"),
                             called(30, "h1", "tu2", "Read", {"file_path": "y"})]


def test_a_tool_result_that_came_back_as_an_error_is_marked_so(synthesize):
    got = synthesize([call(10, "Bash", "tu1", {"command": "x"}, "报错", err=True),
                      said(20, "没跑成")])
    assert got[2] == resulted(20, "h1", "tu1", "报错", is_error=True)


def test_a_tool_call_with_no_result_gets_no_result_event(synthesize):
    """进程在结果回来之前就被杀了：转写里这一行没有结果。不编一个结果出来。"""
    got = synthesize([user(10, "问"), call(12, "Bash", "tu1", {"command": "sleep 100"}),
                      exited(14, "已中断回复")])
    assert [e["kind"] for e in got] == [
        "turn_started", "user_echo", "event", "interrupted", "turn_error"]


def test_content_before_any_turn_is_given_a_turn_of_its_own(synthesize):
    """开场白之类没有用户消息带头的输出：归到一个后台回合里，不丢。"""
    assert synthesize([said(10, "你好，我能帮你做什么")]) == [
        opened(10, "h1", "backgroundResult"),
        frame(10, "h1", "assistant", [{"type": "text", "text": "你好，我能帮你做什么"}]),
        closed(10, "h1", worked=0)]


# ---- 被叫醒的回合：来源写在回合头上（用户拍板「独立回合，带来源头」） ----

def test_a_team_note_opens_a_team_turn_with_no_user_bubble(synthesize):
    """没有用户气泡；回合开出来之后跟着一条系统提示——实时叫醒时也发这一条，刷新前后才看得到同一句摘要。"""
    assert synthesize([user(10, "帮我审一下"), note(20, "team-note"),
                       said(25, "审完了", "m1")]) == [
        opened(10, "h1"), echoed(10, "h1", "帮我审一下"), closed(10, "h1", worked=0),
        opened(20, "h2", "team_notice"), env("sysnote", 20, "h2", text="[团队] 审核 答复了你的 @"),
        frame(25, "h2", "assistant", [{"type": "text", "text": "审完了"}], model="m1"),
        closed(25, "h2", worked=5000)]


def test_a_task_notification_opens_a_background_turn(synthesize):
    """后台任务完成的通知：开 backgroundResult 回合，并跟一条 sysnote——摘要挂到叫醒这一回合的标题上，
    实时（session 读线程）同口径。"""
    got = synthesize([note(10, "task-notification", "<task-notification>好了</task-notification>"),
                      said(15, "后台任务完成了")])
    assert got == [opened(10, "h1", "backgroundResult"),
                   env("sysnote", 10, "h1", text="<task-notification>好了</task-notification>"),
                   frame(15, "h1", "assistant", [{"type": "text", "text": "后台任务完成了"}]),
                   closed(15, "h1", worked=5000)]


@pytest.mark.parametrize("kind", ["system-reminder", "skill-doc"])
def test_an_injected_reminder_produces_nothing(synthesize, kind):
    """实时侧系统提醒、注入的技能文档都不产行；重建也不产，也不另开回合。"""
    assert synthesize([user(10, "问"), note(12, kind), said(15, "答")]) == [
        opened(10, "h1"), echoed(10, "h1", "问"),
        frame(15, "h1", "assistant", [{"type": "text", "text": "答"}]),
        closed(15, "h1", worked=5000)]


def test_a_message_from_another_session_opens_a_background_turn(synthesize):
    got = synthesize([user(10, "问"), peer(20, "协作会话A", "回传内容")])
    assert got == [opened(10, "h1"), echoed(10, "h1", "问"), closed(10, "h1", worked=0),
                   opened(20, "h2", "backgroundResult"),
                   env("peer", 20, "", name="协作会话A", text="回传内容"),
                   closed(20, "h2", worked=0)]


def test_a_peer_row_without_a_name_says_so(synthesize):
    assert synthesize([peer(10, "", "回传内容")])[1] == env(
        "peer", 10, "", name="其他会话", text="回传内容")




# ---- 收尾 ----

def test_an_interrupted_turn_is_closed_as_stopped(synthesize):
    """被叫停的回合按「已停止」收口，不按出错：收尾事件的形态与实时相同（带 stopped）。"""
    got = synthesize([user(10, "问"), call(12, "Bash", "tu1", {"command": "sleep 100"}),
                      exited(14, "已中断回复")])
    assert got[3:] == [env("interrupted", 14, "", text="已中断回复"),
                       env("turn_error", 12, "h1", duration_ms=2000, stopped=True)]


def test_an_interrupt_with_no_turn_open_only_leaves_a_trace(synthesize):
    assert synthesize([exited(10, "已中断回复")]) == [
        env("interrupted", 10, "", text="已中断回复")]


def test_a_process_exit_while_a_tool_was_still_running_closes_the_turn_as_an_error(synthesize):
    """工具没等到结果进程就没了：这一回合是被打断的。顺序同实时——回合先收尾，
    进程结束的痕迹在后。"""
    assert synthesize([user(10, "问"), call(12, "Bash", "tu1", {"command": "sleep 100"}),
                       exited(30, "会话进程已结束")]) == [
        opened(10, "h1"), echoed(10, "h1", "问"), called(12, "h1", "tu1", "Bash",
                                                          {"command": "sleep 100"}),
        closed(12, "h1", worked=2000, err=True),
        env("exit", 30, "", text="会话进程已结束")]


def test_the_error_reason_of_a_synthesized_turn_reaches_the_turn_head(synthesize):
    """从转写合成的出错收尾帧喂进投影，回合头上的出错原因是那一句——与实时帧同一个口径（同一个回合刷新前后头上是
    同一句话）。"""
    from src.harness import v4feed as F
    made = synthesize([user(10, "问"), call(12, "Bash", "tu1", {"command": "sleep 100"}),
                       exited(30, "会话进程已结束")])
    feed = F.V4Feed(epoch="e", wseq_base=0)
    for i, e in enumerate(made, 1):
        feed.ingest(dict(e, seq=i))
    head, = [r for r in feed.snap["rows"] if r["kind"] == "turn_header"]
    assert (head["state"], head.get("err")) == ("error", "回合异常收尾"), head


def test_a_process_exit_after_the_answer_came_back_closes_the_turn_as_done(synthesize):
    """回答完之后进程才退出是常态：回合按做完算，不冤枉成出错。"""
    assert synthesize([user(10, "问"), call(12, "Bash", "tu1", {"command": "ls"}, "a.py"),
                       said(20, "答完了"), exited(900, "会话进程已结束")])[-2:] == [
        closed(20, "h1", worked=10000), env("exit", 900, "", text="会话进程已结束")]


def test_the_last_turn_is_closed_when_nobody_closed_it(synthesize):
    assert synthesize([user(10, "问"), said(50, "答")])[-1] == closed(50, "h1", worked=40000)


def test_the_turn_still_running_is_left_open_under_its_real_id(synthesize):
    """日志开始记的时候这一回合正开着，它的回合开始没记到。合成出来的那一段要
    顶着自己的真实回合号、不收口——之后日志里带这个回合号的事件才接得上。"""
    got = synthesize([user(10, "问"), said(50, "答")], open_turn="turn-live")
    assert got == [opened(10, "turn-live"), echoed(10, "turn-live", "问"),
                   frame(50, "turn-live", "assistant", [{"type": "text", "text": "答"}])]


# ---- 续接 ----

def test_a_context_overflow_continuation_opens_a_renew_turn(synthesize):
    got = synthesize([user(10, "问"), said(20, "答"),
                      renewed(30, "上下文超窗，已自动重开会话（12 轮历史已后台迁移）"),
                      said(40, "接着说")])
    assert got[3:5] == [closed(20, "h1", worked=10000), opened(30, "h2", "renew")]
    assert got[5] == env("renew", 30, "h2",
                         text="上下文超窗，已自动重开会话（12 轮历史已后台迁移）")
    assert got[6]["turn"] == "h2"


@pytest.mark.parametrize("text", ["上下文已压缩（/compact 摘要已并入模型记忆）",
                                  "会话自动续命（上下文摘要已并入模型记忆）"])
def test_a_compaction_only_leaves_a_marker_in_the_turn_that_is_open(synthesize, text):
    got = synthesize([user(10, "问"), said(20, "答"), renewed(30, text)])
    assert got == [opened(10, "h1"), echoed(10, "h1", "问"),
                   frame(20, "h1", "assistant", [{"type": "text", "text": "答"}]),
                   env("renew", 30, "h1", text=text), closed(20, "h1", worked=10000)]


# ---- 其它行 ----

def test_an_old_audit_card_is_just_a_marker(synthesize):
    assert synthesize([user(10, "问"),
                       {"role": "audit", "text": "审计结论", "ts": iso(12)}]) == [
        opened(10, "h1"), echoed(10, "h1", "问"),
        env("audit", 12, "", text="审计结论"), closed(10, "h1", worked=0)]


@pytest.mark.parametrize("text", ["[保活] 后台任务还在跑", "[限流] 等一会儿再试"])
def test_keepalive_and_rate_limit_notes_are_not_rebuilt(synthesize, text):
    """后台保活、限流提示不进投影（用户定调「这个不显示」）。"""
    assert synthesize([{"role": "audit", "text": text, "ts": iso(10)}]) == []


def test_a_hand_back_that_followed_its_wake_up_belongs_to_the_same_turn(synthesize):
    """同一次后台注入留了两行——任务通知、hand-back 正文——相隔几秒：是同一个回合。"""
    hb = {"role": "handback", "text": "[Subagent hand-back] 报告正文", "at": at(14)}
    got = synthesize([note(10, "task-notification", "<task-notification>好了</task-notification>"),
                      hb, said(30, "收到")])
    assert got == [opened(10, "h1", "backgroundResult"),
                   env("sysnote", 10, "h1", text="<task-notification>好了</task-notification>"),
                   frame(14, "h1", "user", [{"type": "text", "text": hb["text"]}]),
                   frame(30, "h1", "assistant", [{"type": "text", "text": "收到"}]),
                   closed(30, "h1", worked=20000)]


def test_a_hand_back_on_its_own_opens_a_turn(synthesize):
    hb = {"role": "handback", "text": "[Subagent hand-back] 报告正文", "at": at(10)}
    assert synthesize([hb])[0] == opened(10, "h1", "backgroundResult")


def test_a_team_card_is_its_own_event_with_its_own_seq_and_no_turn(synthesize):
    card = {"role": "team_card", "kind": "team_reply", "text": "PASS", "at": at(15),
            "seq": 901, "fields": {"member": "审核", "msid": "m1"}}
    assert synthesize([user(10, "问"), card]) == [
        opened(10, "h1"), echoed(10, "h1", "问"),
        env("team_reply", 15, "", text="PASS", member="审核", msid="m1") | {"seq": 901},
        closed(10, "h1", worked=0)]


# ---- 历史行的收集：取哪些、按什么顺序 ----

@pytest.fixture
def collect(monkeypatch):
    """给定转写行 / 日志开头的卡事件 / hand-back 注入行 → 收集出来的历史行。"""
    from src.harness import transcript as TX
    from src.harness.team import store as ST

    def run(tmp_path, lines=(), head_events=(), handbacks=(), broken=False, upto=None):
        monkeypatch.setattr(ST, "board_dir", lambda: str(tmp_path / "team"))
        monkeypatch.setattr(TX, "transcript_for",
                            (lambda s: (_ for _ in ()).throw(OSError("读不出来")))
                            if broken else (lambda s: [dict(x) for x in lines]))
        monkeypatch.setattr(TX, "_dln_inject", lambda ls: None)
        monkeypatch.setattr(RB, "_handback_rows", lambda s: list(handbacks))
        monkeypatch.setattr(TX, "_trace_read", lambda sid: [])
        s = types.SimpleNamespace(sid="s1", session_id=None,
                                  log=types.SimpleNamespace(epoch="e1"))
        return RB._history_rows(s, upto, list(head_events))
    return run


def _raw(seq, kind, sec, text, **extra):
    """日志里的 raw 提示行信封（kind 形如 raw）。"""
    o = {"seq": seq, "ts": at(sec), "epoch": "e1", "sid": "s1", "turn": "", "type": "raw",
         "text": text}
    o.update(extra)
    return o


def test_head_raw_rows_are_collected_before_the_cut_with_their_real_seq(collect, tmp_path):
    """日志开头段的 raw 提示行（⏪ 回滚提示、解析不了的 stdout、stderr 噪音）：合成段收进来，
    带着真实 seq，按时刻与转写行混排；不带 cut_ms 的一片成了 0。"""
    cut_env = _raw(3, "raw", 8, "⏪ 已回滚——发送消息即续上回退后的上下文", cut_ms=123456)
    plain_env = _raw(4, "raw", 12, "某条解析不了的输出")
    rows = collect(tmp_path, lines=[user(5, "问"), said(6, "答")],
                   head_events=[cut_env, plain_env], upto=at(10))
    # 两条 raw 都落在分界之前，雨露均沾地进合成段；plain 那条在上面已断言
    assert [(r["role"], r["text"]) for r in rows] == [
        ("user", "问"), ("assistant", "答"), ("raw", "⏪ 已回滚——发送消息即续上回退后的上下文"),
        ("raw", "某条解析不了的输出")]
    raw = [r for r in rows if r["role"] == "raw"][0]
    assert (raw["seq"], raw["at"], raw["cut_ms"]) == (3, at(8), 123456)
    # 没带 cut_ms 的行是 0
    rows2 = collect(tmp_path, lines=[user(5, "问")], head_events=[plain_env], upto=None)
    assert [r for r in rows2 if r["role"] == "raw"][0]["cut_ms"] == 0
    # 对照：不带分界时两条都收
    assert [r["text"] for r in collect(tmp_path, lines=[], head_events=[cut_env, plain_env], upto=None)] == [
        "⏪ 已回滚——发送消息即续上回退后的上下文", "某条解析不了的输出"]


def test_the_cut_keeps_head_raw_rows_at_the_same_moment(collect, tmp_path):
    """head 段 raw 行本来就落在分界之前，不参与 upto 截断：和分界同一毫秒也照留。"""
    env_at_cut = _raw(3, "raw", 10, "同刻的提示")
    rows = collect(tmp_path, lines=[user(5, "早"), user(10, "同刻的用户行")],
                   head_events=[env_at_cut], upto=at(10))
    assert [r["text"] for r in rows] == ["早", "同刻的提示"]


def test_traces_later_than_the_rewind_cut_are_dropped(collect, tmp_path):
    """回滚截断上界：晚于 cut_ms 的进程痕迹（exit / audit）属于被回滚掉的回合，丢弃；
    保留段里的痕迹（早于上界）留着；没有上界（cut_ms=0）不丢。"""
    lines = [user(10, "问"), said(12, "答", "m1"), exited(15, "会话进程已结束")]
    audit_keep = {"role": "audit", "text": "保留段里的警示", "ts": iso(11)}
    audit_drop = {"role": "audit", "text": "被回滚回合的警示", "ts": iso(14)}
    cut_env = _raw(3, "raw", 20, "⏪ 已回滚", cut_ms=at(12))
    rows = collect(tmp_path, lines=lines + [audit_keep, audit_drop], head_events=[cut_env], upto=None)
    assert [r["text"] for r in rows if r["role"] in ("exit", "audit")] == ["保留段里的警示"]
    # 对照：同一条 exit 没有上界时留着
    rows2 = collect(tmp_path, lines=lines, head_events=[], upto=None)
    assert [r["role"] for r in rows2] == ["user", "assistant", "exit"]
    # 对照二：不带 cut_ms 的 raw 行不当上界
    rows3 = collect(tmp_path, lines=lines, head_events=[_raw(3, "raw", 20, "⏪ 已回滚")], upto=None)
    assert [r["role"] for r in rows3] == ["user", "assistant", "exit", "raw"]


def test_synthesized_raw_rows_keep_their_own_seq(synthesize):
    """raw 行合成出 raw 事件，带自己的真实 seq（重放段再投递一次不画第二遍）。"""
    raw_env = env("raw", 8, "", text="⏪ 已回滚——发送消息即续上回退后的上下文") | {"seq": 3}
    cut_env = _raw(3, "raw", 8, "⏪ 已回滚——发送消息即续上回退后的上下文", cut_ms=at(12))
    # 夹具不排序：按时刻把 raw 行放前面
    got = synthesize([{"role": "raw", "text": "⏪ 已回滚——发送消息即续上回退后的上下文",
                       "at": at(8), "seq": 3, "cut_ms": 0},
                      dict(user(10, "问")), dict(said(12, "答", "m1"))], head_events=[cut_env])
    assert got[0] == raw_env | {"epoch": got[0]["epoch"]}, got[0]
    assert got[1:] == [opened(10, "h1"), echoed(10, "h1", "问"),
                       frame(12, "h1", "assistant", [{"type": "text", "text": "答"}], model="m1"),
                       closed(12, "h1", worked=2000)], got


def test_trace_timestamps_carry_milliseconds_so_the_cut_boundary_is_exact(tmp_path, monkeypatch):
    """痕迹写入带毫秒（与转写 timestamp 同款）：同秒内「保留段末条内容之后」写的 exit
    不会因秒精度被截回上界之前而漏丢。对照：_ms 对带毫秒的 ISO 读得出精确毫秒。"""
    import src.app_state as st
    monkeypatch.setattr(st, "STATE_DIR", str(tmp_path))
    from src.harness import transcript as TX
    TX._trace_append("s1", "exit", "会话进程已结束")
    got = TX._trace_read("s1")
    assert len(got) == 1 and got[0]["kind"] == "exit"
    ts = got[0]["ts"]
    assert ts.endswith("Z") and len(ts) == len("2026-01-01T10:00:05.123Z"), ts
    ms = RB._ms(ts)
    assert ms and ms % 1000 in range(1000) and abs(ms - int(__import__("time").time() * 1000)) < 60000


def test_rewind_cut_ms_drops_late_traces_end_to_end(monkeypatch):
    """真实收集 + 合成：被截断上界丢掉的 exit 行不进合成；保留回合按完成收口（不标已停止）。
    对照：没有上界时 exit 行在。"""
    from src.harness import transcript as TX
    lines = [user(10, "问"), said(12, "答", "m1"), exited(15, "会话进程已结束")]
    cut_env = _raw(3, "raw", 8, "⏪ 已回滚", cut_ms=at(12))
    monkeypatch.setattr(RB, "_handback_rows", lambda s: [])
    monkeypatch.setattr(TX, "transcript_for", lambda s: [dict(x) for x in lines])
    monkeypatch.setattr(TX, "_dln_inject", lambda ls: None)
    monkeypatch.setattr(TX, "_trace_read", lambda sid: [])
    s = types.SimpleNamespace(sid="s1", session_id=None, _turn_id="", busy=False,
                              log=SessionEventLog("s1"))
    out = RB.synthesize_history(s, None, [cut_env])
    kinds = [e["kind"] for e in out]
    assert kinds == ["raw", "turn_started", "user_echo", "event", "turn_complete"], kinds
    comp = [e for e in out if e["kind"] == "turn_complete"]
    assert comp[0]["data"]["duration_ms"] == 2000, comp
    out2 = RB.synthesize_history(s, None, [])
    assert "exit" in [e["kind"] for e in out2], [e["kind"] for e in out2]


def test_has_substance_ignores_raw_rows_but_counts_one_with_the_rewind_hint(dummy_feed):
    """合成历史里有 raw 行（解析不了的 stdout / ⏪ 回滚提示）不算实质产出——投影缓存了它们，
    之后转写落盘的历史就进不来；转写读不出来只剩 raw 行的会话要按零产出重建。"""
    feed = dummy_feed([{"kind": "marker", "mkind": "raw"}])
    assert RB.has_substance(feed, False) is False
    assert RB.has_substance(feed, True) is True, "覆盖全程的重放：raw 行也算"
    assert RB.has_substance(dummy_feed([{"kind": "marker", "mkind": "team_reply"}]), False) is False
    assert RB.has_substance(dummy_feed([{"kind": "event"}]), False) is True


@pytest.fixture
def dummy_feed():
    def make(rows):
        import threading
        return types.SimpleNamespace(snap={"rows": rows})
    return make


def test_rewound_plan_edges():
    """rewound 换代的几种边界：日志不可信时整份不用；日志为空；连续两次回滚（各自换代）；
    head 段里没有 raw 但有团队卡（照旧从头重放）。"""
    # rewound 但日志坏了 → 整份不用，全走转写
    scan = {"exists": True, "complete": False, "reason": "torn", "rewound": True, "last_seq": 7}
    events = [logged(5, "raw"), logged(6, "turn_started"), logged(7, "user_echo")]
    assert plan(_Log(events, scan=scan)) == ([], 0, False)
    # rewound 且水位落后 → 整份不用
    behind = _Log(events, last_seq=9, scan=dict(PARTIAL, rewound=True, last_seq=7))
    assert plan(behind) == ([], 0, False)
    # 老日志 head_seq==0 的 rewound：没有历史要合成，首个事件就是 turn_started → 整份重放
    assert plan(_Log(events)) == (events, 0, True)
    # 连续两次回滚：两次的 ⏪ 行都在 head 段，只有第二个 turn_started 起重放
    two = [logged(5, "raw"), logged(6, "raw"), logged(7, "turn_started"), logged(8, "user_echo")]
    assert plan(_Log(two, scan={"exists": True, "complete": True, "rewound": True, "head_seq": 6,
                               "last_seq": 8})) == (two, 2, False)
    # 换代后只有 raw、之后有 turn_started 在更后面（中间还有一条 raw，如 stdout 噪音）
    noisy = [logged(5, "raw"), logged(6, "raw"), logged(7, "turn_started")]
    assert plan(_Log(noisy, scan={"exists": True, "complete": True, "rewound": True, "head_seq": 5,
                                 "last_seq": 7})) == (noisy, 2, False)


def test_a_rewound_log_is_replayed_from_head_seq_even_when_not_marked_rewound():
    """不是 rewound 的完整日志照旧整份重放（不回退到「从首个 turn_started 起」）。"""
    events = [logged(1, "raw"), logged(2, "turn_started"), logged(3, "user_echo")]
    assert plan(_Log(events)) == (events, 0, True)


def test_rows_are_ordered_by_time_and_subagent_process_rows_are_left_out(collect, tmp_path):
    lines = [{"role": "sub_text", "agent": "a1", "text": "子代理的话", "ts": iso(5)},
             said(20, "后说的"), user(10, "先说的")]
    assert [r["text"] for r in collect(tmp_path, lines=lines)] == ["先说的", "后说的"]


def test_a_broken_transcript_costs_only_the_transcript(collect, tmp_path):
    """转写读不出来：日志开头那一段的卡照样放回。"""
    card = {"seq": 901, "ts": at(15), "turn": "", "type": "team_reply",
            "text": "PASS", "member": "审核", "msid": "m1"}
    rows = collect(tmp_path, lines=[user(10, "问")], head_events=[card], broken=True)
    assert [(r["role"], r["text"]) for r in rows] == [("team_card", "PASS")]


def test_the_cut_keeps_only_what_is_earlier_than_the_first_logged_turn(collect, tmp_path):
    """分界是日志里第一次回合开始的时刻：早于它的行才合成，其余留给重放。"""
    lines = [user(10, "日志之前"), call(20, "Bash", "tu1", {}, "结果"), user(30, "日志之后")]
    texts = lambda upto: [r["text"] for r in collect(tmp_path, lines=lines, upto=upto)]   # noqa: E731
    assert texts(at(30)) == ["日志之前", "Bash"]
    assert texts(at(20)) == ["日志之前"]
    assert texts(None) == ["日志之前", "Bash", "日志之后"]


def test_hand_back_rows_are_ordered_with_the_rest(collect, tmp_path):
    hb = [(at(20), "[Subagent hand-back] 甲"), (at(10), "[Subagent hand-back] 乙")]
    rows = collect(tmp_path, lines=[user(15, "问")], handbacks=hb)
    assert [(r["role"], r["text"][-1]) for r in rows] == [
        ("handback", "乙"), ("user", "问"), ("handback", "甲")]


def _guessed_mutant(monkeypatch, old, new):
    """把 _guessed_ms 的源码改坏一处再装回去（对照）：改完必须是「缺陷回来了」。"""
    import inspect
    src = inspect.getsource(RB._guessed_ms)
    assert src.count(old) == 1, src
    ns = dict(vars(RB))
    exec(compile(src.replace(old, new), "<mutant>", "exec"), ns)
    monkeypatch.setattr(RB, "_guessed_ms", ns["_guessed_ms"])


def test_a_row_whose_time_cannot_be_read_is_placed_by_its_neighbours(collect, tmp_path, monkeypatch):
    """转写里读不出时刻的行（timestamp 缺失或坏了）按邻居估一个时刻，之后截断、排序、合成一律按它办。
    原先它得 0、排在历史最前面：有分界时要么恒被截进合成段（日志与转写并存、它叫醒的回合在日志里，
    重放再画一遍——同一条摘要两行），要么整类不合成（换代之前的历史没有重放的真身，那一行就丢了）。"""
    lost = {"role": "sysnote", "text": "[团队] worker#1 完成了任务 task-1"}            # 没有 ts
    broken = {"role": "user", "text": "没有时刻的用户消息", "ts": "不是时刻"}
    plain = {"role": "user", "text": "没有时刻的用户消息"}
    texts = lambda lines, upto: [r["text"] for r in collect(tmp_path, lines=lines, upto=upto)]   # noqa: E731
    # 夹在分界两侧（前一条早于分界、后一条已经进日志）：归到后一条，不合成——它多半属于日志里那一个回合，重放有真身
    assert texts([user(5, "更早"), lost, said(12, "它叫醒的回复")], at(10)) == ["更早"]
    assert texts([user(5, "更早"), plain, said(12, "回复")], at(10)) == ["更早"], "普通行同一规则"
    assert texts([user(5, "更早"), broken, said(12, "回复")], at(10)) == ["更早"], "时刻坏了的同样"
    # 前一条已经在日志区间里：跟它，不合成
    assert texts([user(12, "日志里的回合"), lost, said(15, "回复")], at(10)) == []
    # 前面没有读得出时刻的行：跟后一条
    assert texts([lost, said(12, "回复")], at(10)) == []
    # 换代之前的历史（前后都早于分界）：留着，排在前一条之后——日志里没有它的真身，合成段是唯一的来源
    assert texts([user(2, "更早"), lost, said(5, "回复"), user(30, "日志之后")], at(10)) == \
        ["更早", lost["text"], "回复"]
    assert texts([user(2, "更早"), broken, said(5, "回复")], at(10)) == ["更早", broken["text"], "回复"]
    # 没有分界（日志不可信、只能靠转写）：都留着，读不出时刻的排在邻居旁边而不是历史最前面
    assert texts([user(2, "更早"), lost, said(5, "回复")], None) == ["更早", lost["text"], "回复"]
    assert texts([lost, said(5, "回复")], None) == [lost["text"], "回复"]
    # 整份都读不出时刻：跟原先一样全留着
    assert texts([lost, broken], at(10)) == [lost["text"], broken["text"]]
    # 估出来的时刻写回行上：下游合成按它取时刻（不再是 0）；两条读不出的都跟同一条前一条，保持先后
    rows = collect(tmp_path, lines=[user(2, "更早"), lost, plain, said(5, "回复")], upto=at(10))
    assert [RB._ms(r.get("ts")) for r in rows] == [at(2), at(2), at(2), at(5)]
    assert [r["text"] for r in rows] == ["更早", lost["text"], plain["text"], "回复"]
    assert [r["text"] for r in collect(tmp_path, lines=[lost, said(5, "回复")], upto=at(10))] == [lost["text"], "回复"] and \
        [RB._ms(r.get("ts")) for r in collect(tmp_path, lines=[lost, said(5, "回复")], upto=None)] == [at(5), at(5)], \
        "前面没有读得出时刻的行：估成后一条的时刻"
    # 时刻读得出的行不走这条路
    assert texts([user(2, "更早"), {"role": "sysnote", "text": "[团队] worker#3 汇报", "ts": iso(25)}], at(10)) == ["更早"]
    assert texts([user(2, "更早"), {"role": "sysnote", "text": "[团队] worker#3 汇报", "ts": iso(4)}], at(10)) == \
        ["更早", "[团队] worker#3 汇报"]
    # 对照一：夹在分界两侧的不归到后一条（跟前一条）——通知行进了合成段，画两遍的缺陷回来
    _guessed_mutant(monkeypatch, "prev_ms < upto <= next_ms", "False")
    assert texts([user(5, "更早"), lost, said(12, "它叫醒的回复")], at(10)) == ["更早", lost["text"]], \
        "对照自己失效了：拿掉「归到后一条」，夹在分界两侧的通知行照样不合成"
    # 对照二：换回旧写法（读不出时刻一律得 0）——夹在两侧的被截进合成段，换代之前的那条排到了历史最前面
    monkeypatch.setattr(RB, "_guessed_ms", lambda prev_ms, next_ms, upto: 0)
    assert texts([user(5, "更早"), lost, said(12, "它叫醒的回复")], at(10)) == [lost["text"], "更早"]
    assert texts([user(2, "更早"), lost, said(5, "回复")], at(10)) == [lost["text"], "更早", "回复"]


# ---- 分界：日志能重放多少、前面要合成多少 ----

class _Log:
    """冷建会摸到的账本：盘上的日志与账本水位。"""

    epoch = "e1"

    def __init__(self, events, last_seq=None, scan=None):
        self.events = list(events)
        self.last_seq = (max([int(e.get("seq") or 0) for e in self.events] or [0])
                         if last_seq is None else last_seq)
        self._scan = scan

    def journal_scan(self):
        """与真的 scan 同形：完整性连同盘上的事件一起给（重建只从扫描结果里拿事件，不另读一遍），
        last_seq 是盘上最后一条的号。"""
        if self._scan is not None:
            out = dict(self._scan)
            out.setdefault("last_seq", self.last_seq)
            out["events"] = list(self.events)
            return out
        if not self.events:
            return {"exists": False, "complete": False, "reason": "missing", "events": []}
        return {"exists": True, "complete": True, "reason": "",
                "last_seq": self.events[-1]["seq"], "events": list(self.events)}


def logged(seq, kind, sec=None):
    """日志里的一条信封。"""
    return {"seq": seq, "ts": at(sec if sec is not None else 10 * seq), "epoch": "e1",
            "sid": "s1", "turn": "t%d" % seq if kind.startswith(("turn_", "user_")) else "",
            "type": kind, "data": {}}


PARTIAL = {"exists": True, "complete": False, "reason": "partial"}
USER_TURN = [logged(92, "turn_started"), logged(93, "user_echo")]


def plan(log):
    return RB.journal_plan(types.SimpleNamespace(sid="s1", log=log))


def test_no_log_means_the_history_can_only_come_from_the_transcript():
    """没记过日志的新会话和日志上线前的老会话在这里长得一样：都去合成，转写是
    空的就什么都合成不出来。"""
    assert plan(_Log([])) == ([], 0, False)
    assert plan(_Log([], last_seq=900)) == ([], 0, False)


def test_a_log_kept_from_the_first_event_is_replayed_whole():
    events = [logged(1, "turn_started"), logged(2, "user_echo")] + USER_TURN
    assert plan(_Log(events)) == (events, 0, True)


def test_a_log_that_started_midway_is_replayed_from_its_first_turn_start():
    """日志开始记之前的那一段不重放——它前面没有那个回合的开始，重放只会得到
    半个回合；连同更早的历史一起交给合成。"""
    events = [logged(91, "team_reply", sec=5)] + USER_TURN
    assert plan(_Log(events, scan=PARTIAL)) == (events, 1, False)


def test_a_log_with_no_turn_start_in_it_leaves_everything_to_the_transcript():
    events = [logged(91, "team_reply", sec=5), logged(92, "team_direct", sec=8)]
    assert plan(_Log(events, scan=PARTIAL)) == (events, 2, False)


def test_a_log_that_has_not_caught_up_with_the_ledger_is_left_to_the_transcript():
    """账本水位已经走过日志的最后一条：盘上缺了尾巴。缺的那几条哪里都没有——日志里没有，合成又只管
    分界之前——重放它就是永久少行。整份不用，历史全走转写。"""
    events = [logged(1, "turn_started"), logged(2, "user_echo")]
    assert plan(_Log(events, last_seq=9)) == ([], 0, False)
    assert RB.untrusted({"reason": "", "last_seq": 2}, _Log(events, last_seq=9)) == "behind"


def test_a_broken_log_is_left_to_the_transcript_altogether():
    """文件缺条、有残行、没有标记行、读不了、本进程写失败过：同样整份不用（缺的那条两边都没有）。"""
    events = [logged(1, "turn_started"), logged(2, "user_echo")] + USER_TURN
    for why in RB._BROKEN:
        scan = {"exists": True, "complete": False, "reason": why, "last_seq": 93}
        assert plan(_Log(events, scan=scan)) == ([], 0, False), why
        assert RB.untrusted(scan, _Log(events)) == why, why
    # 对照：同一段日志要是好的，整份重放；中途才开始记不是坏，照旧从它第一次回合开始起重放
    assert plan(_Log(events)) == (events, 0, True)
    assert RB.untrusted(dict(PARTIAL, last_seq=93), _Log(events)) == ""


def test_the_plan_takes_the_events_from_the_scan():
    """重建不把同一份日志读第二遍：事件从扫描结果里拿。"""
    import inspect
    assert "journal_events" not in inspect.getsource(RB.journal_plan)


def test_the_words_that_open_a_renewed_turn_and_mark_an_interrupt_come_from_one_place():
    """续命回合与中断痕迹的判据认的就是发出方写的那一句：文案只在 transcript 定义一处，发出方（session 实时发、
    transcript 回放时给）与判据（v4rebuild）都从那里拿。各写一遍的话，改了一处另一处静默失配。"""
    import glob
    from src.harness import transcript as TR
    assert TR.renew_turn_text(3) == "上下文超窗，已自动重开会话（3 轮历史已后台迁移）"
    assert TR.renew_turn_text(3).startswith(RB.RENEW_TURN_PREFIX)
    assert (TR.INTERRUPTED_TEXT, RB.INTERRUPTED_TEXT) == ("已中断回复", "已中断回复")
    assert (TR.TURN_ERROR_BRIEF, RB.TURN_ERROR_BRIEF) == ("回合异常收尾", "回合异常收尾")
    # 字面量全后端只出现一次（定义处）
    for word in ("上下文超窗，已自动重开会话", "已中断回复", "回合异常收尾"):
        hits = []
        for p in sorted(glob.glob(os.path.join(ROOT, "src", "**", "*.py"), recursive=True)):
            with open(p, encoding="utf-8-sig") as f:
                if word in f.read():
                    hits.append(os.path.relpath(p, ROOT).replace(os.sep, "/"))
        assert hits == ["src/harness/transcript.py"], (word, hits)


def test_a_rewound_generation_is_not_the_whole_history():
    """回退换代另开的文件（rewound）只覆盖换代之后——之前的历史（/rewind 截断转写后保留的前段）
    要从转写合成，不能当「全程」整份重放：那样回滚之后投影只剩换代后那几条事件，历史全从界面
    上消失（切会话、重开重建同一条路，一样取不回）。"""
    scan = {"exists": True, "complete": True, "rewound": True, "head_seq": 5}
    # 换代之后开了新回合：从那个 turn_started 起重放，之前（含换代后的回滚提示行）交给合成
    events = [logged(5, "raw"), logged(6, "turn_started"), logged(7, "user_echo")]
    assert plan(_Log(events, scan=dict(scan, last_seq=7))) == (events, 1, False)
    # 换代之后还没开新回合（只有回滚提示行）：整段历史走转写合成
    only_raw = [logged(5, "raw")]
    assert plan(_Log(only_raw, scan=dict(scan, last_seq=5))) == (only_raw, 1, False)
    # 对照：日志从头覆盖全程（非 rewound）才整份重放
    full = [logged(1, "turn_started"), logged(2, "user_echo")]
    assert plan(_Log(full)) == (full, 0, True)
