# -*- coding: utf-8 -*-
"""ZCode 会话库的只读读源（zcode_store）。

不起任何进程、不碰用户目录：用 tests/helpers/zcode_testdb.py 在测试沙箱里按基座库的真实形状
（列名、data 里的语义标记、导入消息的来源标记都照实测量到的样子）手搭 SQLite 库，把会话目录指过去。
钉住：
  · 哪条消息算数：用户原话 / 可见回复进对话；合成行（system_reminder）不进；迁移带进来的另走一路
  · 回退后的活动链 = 保留清单 + 切口（被退那一回合的末尾）之后新添的消息（清单里已有的不重复）；
    没有清单时是目标消息之前的
  · 容量读数只认主链、只认上下文换过之后的请求；换了之后还没发过请求的按「刚换过」报
  · 迁移带进来的助手消息照行首还原成工具行（含出错标记与多行结果）
  · 这个模块只读：源码里没有一条写语句，库文件读前读后一个字节不差；库坏了、路径带空格中文都不抛
  · 找回扫描只列顶层会话，软删的不列，用户消息数含迁移带进来的；最近用的模型与供应方读得出来
"""
import hashlib
import io
import json
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import zcode_store as zs  # noqa: E402
from tests.helpers import zcode_testdb as tdb  # noqa: E402

SID, SESS, T0 = tdb.SID, tdb.SESS, tdb.T0

# ---------------------------------------------------------------- 哪条消息算数

def test_engine_of_by_session_id():
    assert zs.engine_of("sess_abc") == zs.ZCODE and zs.engine_of("") == zs.ZCODE and zs.engine_of(None) == zs.ZCODE
    assert zs.engine_of("3dd42dbf-7970-470b-a0ac-053b394f7ce1") == zs.CLAUDE
    assert zs.engine_of("sess-1") == zs.CLAUDE, "只有下划线那种才是基座的号"


def test_messages_are_classified_the_way_the_base_projects_them(tmp_path, monkeypatch):
    msgs = [
        tdb.user("msg_u1", T0 + 1000, "记住暗号一"),
        tdb.reminder("msg_r1", T0 + 1100),
        tdb.reply("msg_a1", T0 + 1200, "已记住", parts=[
            {"type": "step-start"},
            {"type": "reasoning", "text": "想一想", "time": {"start": T0 + 1201, "end": T0 + 1500}},
            {"type": "text", "text": "已记住", "time": {"start": T0 + 1501, "end": T0 + 1800}},
            {"type": "step-finish", "reason": "stop"},
        ]),
    ]
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=msgs)
    got = zs.messages(SID, SESS)
    assert [(m["id"], m["policy"], m["imported"]) for m in got] == [
        ("msg_u1", "user", False), ("msg_r1", "other", False), ("msg_a1", "assistant", False)]
    assert got[0]["kind"] == "user_prompt" and got[0]["time_created"] == T0 + 1000
    assert [r["role"] for r in zs.transcript_rows(SID, SESS)] == ["user", "thinking", "assistant"]
    rows = zs.transcript_rows(SID, SESS)
    assert rows[0] == {"role": "user", "text": "记住暗号一", "ts": tdb.iso(T0 + 1000)}
    assert rows[1]["text"] == "想一想" and rows[2] == {"role": "assistant", "text": "已记住",
                                                     "ts": tdb.iso(T0 + 1200), "model": "glm-5.3-flash"}
    assert zs.rewind_targets(SID, SESS) == [{"id": "msg_u1", "text": "记住暗号一", "at": T0 + 1000}]


def test_tool_parts_become_tool_rows_after_the_prose(tmp_path, monkeypatch):
    reply = tdb.reply("msg_a1", T0 + 1200, "", parts=[
        tdb.tool_part("call_1", "Read", {"file_path": "D:\\a.py"}, "第一行\n第二行", at=T0 + 1300),
        {"type": "text", "text": "看完了", "time": {"start": T0 + 1600, "end": T0 + 1700}},
        tdb.tool_part("call_2", "Bash", {"command": "ls"}, "boom", status="error", at=T0 + 1800),
    ])
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "看看"), reply])
    rows = zs.transcript_rows(SID, SESS)
    assert [r["role"] for r in rows] == ["user", "assistant", "tool", "tool"]
    t1, t2 = rows[2], rows[3]
    assert (t1["text"], t1["input"], t1["result"], t1["tid"], t1["ts"]) == (
        "Read", {"file_path": "D:\\a.py"}, "第一行\n第二行", "call_1", tdb.iso(T0 + 1300))
    assert t1["summary"] == "" and "err" not in t1, "摘要由回放入口补；没出错不带 err"
    assert t2["err"] is True and t2["result"] == "boom"
    assert rows[1]["text"] == "看完了", "思考并成一行、正文并成一行，工具行在后"


def test_compaction_timeline_becomes_a_renew_row_and_other_timelines_are_dropped(tmp_path, monkeypatch):
    compact = tdb.reminder("msg_c", T0 + 2000)
    compact[1]["role"], compact[1]["semantics"] = "assistant", {
        "origin": "system", "kind": "timeline_event", "uiVisibility": "visible",
        "providerVisibility": "visible", "transcriptVisibility": "visible"}
    compact[2][0] = {"type": "timeline", "timelineType": "context_compacted", "display": "separator",
                     "status": "completed", "time": {"start": T0 + 2000, "end": T0 + 2000}}
    model_change = tdb.reminder("msg_m", T0 + 3000)
    model_change[1]["role"], model_change[1]["semantics"] = "assistant", {
        "origin": "system", "kind": "timeline_event", "uiVisibility": "visible",
        "providerVisibility": "visible", "transcriptVisibility": "visible"}
    model_change[2][0] = {"type": "timeline", "timelineType": "model_change", "display": "separator",
                          "time": {"start": T0 + 3000, "end": T0 + 3000}}
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问"), compact, model_change])
    assert zs.transcript_rows(SID, SESS) == [
        {"role": "user", "text": "问", "ts": tdb.iso(T0 + 1000)},
        {"role": "renew", "kind": "compact", "text": "", "ts": tdb.iso(T0 + 2000)}]


def _timeline(mid, at, status, **extra):
    """一条时间线消息（库里压缩事件的实跑形状：timelineType=context_compaction）。"""
    m = tdb.reminder(mid, at)
    m[1]["role"], m[1]["semantics"] = "assistant", {
        "origin": "system", "kind": "timeline_event", "uiVisibility": "visible",
        "providerVisibility": "visible", "transcriptVisibility": "visible"}
    m[2][0] = {"type": "timeline", "timelineType": "context_compaction", "display": "separator",
               "status": status, "time": {"start": at, "end": at}}
    m[2][0].update(extra)
    return m


def test_only_a_compaction_that_happened_becomes_a_renew_row(tmp_path, monkeypatch):
    """自动压缩看着还不到线时基座只在时间线上留一条「跳过」（status=skipped，没有边界），没压成的留一条
    failed：上下文都没换，回放里不许凭空多一道「已压缩」的分割线。压成了的（手动、自动）照旧落线。"""
    tdb.wire(monkeypatch, tmp_path)
    msgs = [tdb.user("msg_u1", T0 + 1000, "问"),
            _timeline("msg_s", T0 + 2000, "skipped", operationId="cmp_s", trigger="auto", phase="pre_request",
                      compactReason="context_limit", preCompactTokenCount=6218),
            _timeline("msg_f", T0 + 2500, "failed", operationId="cmp_f", trigger="manual",
                      error={"message": "摘要请求超时"}),
            tdb.user("msg_u2", T0 + 3000, "再问"),
            _timeline("msg_c", T0 + 4000, "completed", operationId="cmp_c", trigger="auto", phase="pre_request",
                      boundaryId="compact_c", summaryMessageId="msg_sum", attempt=1, maxAttempts=3),
            _timeline("msg_n", T0 + 5000, "", boundaryId="compact_n")]      # 没写状态的时间线：不认
    tdb.make_db(str(tmp_path), msgs=msgs)
    assert [(r["role"], r.get("kind"), r["ts"]) for r in zs.transcript_rows(SID, SESS)] == [
        ("user", None, tdb.iso(T0 + 1000)), ("user", None, tdb.iso(T0 + 3000)),
        ("renew", "compact", tdb.iso(T0 + 4000))]


def test_empty_text_blocks_and_non_dict_rows_are_skipped(tmp_path, monkeypatch):
    reply = tdb.reply("msg_a1", T0 + 1200, "", parts=[
        {"type": "text", "text": "   \n"}, {"type": "text", "text": "正文"},
        {"type": "reasoning", "text": ""}, {"type": "tool"}])       # 没有 state 的工具块也不炸
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问"), reply])
    con = sqlite3.connect(p)
    con.execute("insert into message values (?,?,?,?,?,?)",
                ("msg_bad", SESS, 9, T0, T0, "{不是 json"))
    con.commit()
    con.close()
    rows = zs.transcript_rows(SID, SESS)
    assert [r["role"] for r in rows] == ["user", "assistant", "tool"]
    assert rows[1]["text"] == "正文" and rows[2]["text"] == "" and rows[2]["input"] == {}


# ---------------------------------------------------------------- 导入段

def test_imported_rows_are_the_migrated_history_and_tools_are_restored_from_the_marks(tmp_path, monkeypatch):
    text = ("先查历史记录：\n查一下其余调用点：\n\n原因已定位。\n\n"
            "[工具] Read file_path=D:\\x\\a.py\n"
            "[结果] 第一行\n第二行\n"
            "[工具] Bash command=ls\n"
            "[结果] （出错）找不到\n"
            "[工具] Grep pattern=foo\n"
            "[结果] （没有拿到结果）")
    msgs = [
        tdb.user("msg_%s_import_0" % SESS, T0 + 100, "这是为啥？\n[图片 ×2]", imported=True),
        tdb.imported_reply("msg_%s_import_1" % SESS, T0 + 200, text),
        tdb.user("msg_u1", T0 + 1000, "迁移后的新问题"),
        tdb.reply("msg_a1", T0 + 1200, "新回复"),
    ]
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=msgs)
    got = zs.messages(SID, SESS)
    assert [(m["id"][-9:], m["policy"], m["imported"]) for m in got] == [
        ("_import_0", "other", True), ("_import_1", "other", True), ("msg_u1", "user", False),
        ("msg_a1", "assistant", False)]
    assert zs.rewind_targets(SID, SESS) == [{"id": "msg_u1", "text": "迁移后的新问题", "at": T0 + 1000}], \
        "迁移带进来的不是回退目标"
    assert [r["role"] for r in zs.transcript_rows(SID, SESS)] == ["user", "assistant"], \
        "不带 include_imported 就不产迁移段"
    rows = zs.transcript_rows(SID, SESS, include_imported=True)
    assert [(r["role"], r["text"]) for r in rows] == [
        ("user", "这是为啥？\n[图片 ×2]"),
        ("assistant", "先查历史记录：\n查一下其余调用点：\n\n原因已定位。"),
        ("tool", "Read"), ("tool", "Bash"), ("tool", "Grep"),
        ("user", "迁移后的新问题"), ("assistant", "新回复")]
    t_read, t_bash, t_grep = rows[2], rows[3], rows[4]
    assert t_read["summary"] == "D:\\x\\a.py" and t_read["input"] == {"file_path": "D:\\x\\a.py"}
    assert t_read["result"] == "第一行\n第二行" and t_read["tid"] == "" and "err" not in t_read
    assert t_read["ts"] == tdb.iso(T0 + 200)
    assert t_bash["err"] is True and t_bash["result"] == "找不到"
    assert t_grep["input"] == {"pattern": "foo"} and t_grep["result"] == "（没有拿到结果）"
    assert rows[1]["ts"] == tdb.iso(T0 + 200) and rows[1]["model"] == ""


# ---------------------------------------------------------------- 回退后的活动链

def test_active_chain_after_a_rewind_follows_the_base(tmp_path, monkeypatch):
    """照实测量到的回退记录：清单是回退点之前的全部（末尾就是 messageID 那条），被回退的那一轮
    （目标消息与它的回复）还在库里、夹在清单末尾与切口之间，切口是那一轮的最后一条。"""
    ids = ["m%d" % i for i in range(6)]
    msgs = [tdb.user(ids[0], T0 + 1000, "问零"), tdb.reply(ids[1], T0 + 1500, "答零"),
            tdb.user(ids[2], T0 + 2000, "问一"), tdb.reply(ids[3], T0 + 2500, "答一"),
            tdb.user(ids[4], T0 + 3000, "问二"), tdb.reply(ids[5], T0 + 3500, "答二")]
    revert = {"keptMessageIDs": [ids[0], ids[1], ids[2], ids[3]], "branchCutAfterMessageID": ids[5],
              "branchGeneration": 1, "kind": "conversation_rewind", "scope": "conversation",
              "targetMessageID": ids[4], "messageID": ids[3]}
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=msgs, session={"revert": revert})
    assert zs.rewind_mark(SID, SESS) == revert
    assert [m["id"] for m in zs.messages(SID, SESS)] == [ids[0], ids[1], ids[2], ids[3]], \
        "清单里的那些；被回退的问二、答二不算回来"
    assert [m["id"] for m in zs.messages(SID, SESS, active_only=False)] == ids, "不裁就是全部"
    assert [t["text"] for t in zs.rewind_targets(SID, SESS)] == ["问零", "问一"]
    assert [r["text"] for r in zs.transcript_rows(SID, SESS)] == ["问零", "答零", "问一", "答一"]


def test_messages_added_after_the_rewind_are_kept_and_the_ack_is_dropped(tmp_path, monkeypatch):
    ids = ["m%d" % i for i in range(7)]
    msgs = [tdb.user(ids[0], T0 + 1000, "问零"), tdb.reply(ids[1], T0 + 1500, "答零"),
            tdb.user(ids[2], T0 + 2000, "被回退的问"), tdb.reply(ids[3], T0 + 2500, "被回退的答"),
            tdb.reply(ids[4], T0 + 2600, "Rewound conversation to before message %s." % ids[2]),
            tdb.user(ids[5], T0 + 4000, "回退后重问"), tdb.reply(ids[6], T0 + 4500, "回退后重答")]
    revert = {"keptMessageIDs": ids[:2], "branchCutAfterMessageID": ids[3],
              "targetMessageID": ids[2], "messageID": ids[1]}
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=msgs, session={"revert": revert})
    assert [m["id"] for m in zs.messages(SID, SESS)] == [ids[0], ids[1], ids[5], ids[6]], \
        "切口之后新添的留下；回退命令的回执不当回复"
    assert [t["text"] for t in zs.rewind_targets(SID, SESS)] == ["问零", "回退后重问"]


def test_odd_revert_shapes_do_not_lose_the_kept_part(tmp_path, monkeypatch):
    ids = ["m%d" % i for i in range(6)]
    msgs = [tdb.user(ids[0], T0 + 1000, "问零"), tdb.reply(ids[1], T0 + 1500, "答零"),
            tdb.user(ids[2], T0 + 2000, "问一"), tdb.reply(ids[3], T0 + 2500, "答一"),
            tdb.user(ids[4], T0 + 3000, "问二"), tdb.reply(ids[5], T0 + 3500, "答二")]
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=msgs, session={"revert": {
        "keptMessageIDs": ids[:4], "targetMessageID": ids[4], "messageID": ids[3]}})
    assert [m["id"] for m in zs.messages(SID, SESS)] == ids[:4], "没有切口：说不清哪些是新添的，只认清单"
    chain = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    assert zs._active_chain(chain, {"targetMessageID": "b"}) == [{"id": "a"}], "没有清单：只留目标之前的"
    assert zs._active_chain(chain, {"targetMessageID": "b", "branchCutAfterMessageID": "b"}) == [
        {"id": "a"}, {"id": "c"}]
    assert zs._active_chain(chain, {"targetMessageID": "nope"}) == chain, "目标不在库里：原样"
    assert zs._active_chain(chain, None) == chain
    assert zs._active_chain(chain, {"targetMessageID": "b", "keptMessageIDs": "不是清单",
                                    "branchCutAfterMessageID": "zzz"}) == [{"id": "a"}]


def test_two_rewinds_in_a_row_follow_the_base(tmp_path, monkeypatch):
    """连退两次：保留清单取当前活动链上目标之前的，切口是库里**全部**消息的最后一条（含此前
    被回退掉的旧分支、回执、回退后新聊的）——所以第一次退掉的那一轮不会在第二次之后浮回来。
    形状照 ZCode 源码（rewind-message.ts：kept 是活动链上目标之前的；branchCutAfterMessageID 是
    persistedMessages.at(-1)）。对照：切口若记在活动链末尾，第一次退掉的那一轮就被算回来。"""
    tdb.wire(monkeypatch, tmp_path)
    u = ["msg_u%d" % i for i in range(4)]
    a = ["msg_a%d" % i for i in range(4)]
    ack = tdb.reply("msg_ack1", T0 + 7000, "Rewound conversation to before message %s." % u[2])
    first = [tdb.user(u[0], T0 + 1000, "问零"), tdb.reply(a[0], T0 + 1500, "答零"),
             tdb.user(u[1], T0 + 2000, "问一"), tdb.reply(a[1], T0 + 2500, "答一"),
             tdb.user(u[2], T0 + 3000, "问二"), tdb.reply(a[2], T0 + 3500, "答二"), ack]
    tdb.make_db(str(tmp_path), msgs=first, session={"revert": {
        "keptMessageIDs": [u[0], a[0], u[1], a[1]], "targetMessageID": u[2], "messageID": a[1],
        "branchCutAfterMessageID": a[2]}})
    assert [m["id"] for m in zs.messages(SID, SESS)] == [u[0], a[0], u[1], a[1]], "退掉问二那一轮；回执不显示"
    later = [tdb.user(u[3], T0 + 8000, "回退后新聊的问"), tdb.reply(a[3], T0 + 8500, "回退后新聊的答")]
    tdb.make_db(str(tmp_path), msgs=first + later, session={"revert": {
        "keptMessageIDs": [u[0], a[0]], "targetMessageID": u[1], "messageID": a[0],
        "branchCutAfterMessageID": a[3]}})
    assert [m["id"] for m in zs.messages(SID, SESS)] == [u[0], a[0]], "再退问一那一轮：只剩第一轮"
    tdb.make_db(str(tmp_path), msgs=first + later, session={"revert": {
        "keptMessageIDs": [u[0], a[0]], "targetMessageID": u[1], "messageID": a[0],
        "branchCutAfterMessageID": a[1]}})
    assert [m["id"] for m in zs.messages(SID, SESS)] == [u[0], a[0], u[2], a[2], u[3], a[3]], \
        "对照：切口记在活动链末尾，第一次退掉的那一轮（与它之后的一切）都被当成新追加的"


# ---------------------------------------------------------------- 容量读数

def test_context_used_takes_the_latest_main_turn_request_since_the_reset(tmp_path, monkeypatch):
    sub = "sess_subagent_agent_9417500e"
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), usage=[
        ("main_turn", T0 + 1000, 20000, SESS),          # 压缩前
        ("main_turn", T0 + 2000, 25445, SESS),          # 压缩前的最后一次
        ("main_turn", T0 + 3000, 0, SESS),              # 进行中的那一行还没有读数
        ("subagent", T0 + 4000, 999999, sub),           # 子代理的行挂在子会话号下
    ])
    assert zs.context_used(SID, SESS) == (25445, False)
    assert zs.context_used(SID, SESS, T0 + 2500) == (0, True), "换过之后还没发过请求：刚换过"
    assert zs.context_used(SID, "sess_nobody", T0) == (0, False)
    assert zs.context_used(SID, "") == (0, False)


def test_context_used_ignores_requests_before_the_reset_even_when_later_ones_exist(tmp_path, monkeypatch):
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), usage=[("main_turn", T0 + 1000, 900000, SESS), ("main_turn", T0 + 5000, 12000, SESS)])
    assert zs.context_used(SID, SESS, T0 + 2000) == (12000, False)


# ---------------------------------------------------------------- 只读

_WRITE_SQL_RE = re.compile(
    r"\b(insert\s+(?:or\s+\w+\s+)?into|replace\s+into|update\s+[\w\"']+\s+set|delete\s+from"
    r"|drop\s+(?:table|index|view|trigger)|alter\s+table|create\s+(?:table|index|unique|view|trigger|temp)"
    r"|attach\s+database|vacuum|reindex|pragma\s+\w+\s*=|mode=rwc|mode=rw)", re.I)


def _write_statements(text):
    """一段源码里的写语句痕迹（SQLite 的写动词、以写模式打开的连接）。"""
    return _WRITE_SQL_RE.findall(text)


def test_the_module_contains_no_write_statement():
    src = io.open(zs.__file__, encoding="utf-8-sig").read()
    assert _write_statements(src) == [], _write_statements(src)
    assert "sqlite3.connect(Path(os.path.abspath(path)).as_uri() + \"?mode=ro\"" in src


def test_write_statement_detector_reports_a_known_bad_sample():
    bad = ("cur.execute('insert into message values (1)')\n"
           "con.execute('update session set revert = NULL')\n"
           "c = sqlite3.connect(uri + '?mode=rwc', uri=True)\n"
           "cur.execute('delete from part')\n"
           "cur.execute('drop table message')\n"
           "cur.execute('pragma journal_mode = wal')\n")
    found = _write_statements(bad)
    assert len(found) == 6, found
    clean = ("cur.execute('select id from message where session_id = ?')\n"
             "cur.execute('pragma table_info(session)')\n"
             "sqlite3.connect(uri + '?mode=ro', uri=True)\n"
             "d = dict(a, time_updated=1)\n")
    assert _write_statements(clean) == [], "只读查询、不带赋值的 pragma、ro 模式不算"


def test_reading_never_changes_the_database_file(tmp_path, monkeypatch):
    """普通日志模式的库（手搭的就是这种）：读前读后库文件一个字节不差，也不顺手建出 -wal / -shm。
    真基座的 WAL 库见下一条。"""
    tdb.wire(monkeypatch, tmp_path)
    reply = tdb.reply("msg_a1", T0 + 1200, "答", parts=[tdb.tool_part("call_1", "Read", {"file_path": "x"}, "y", at=T0 + 1300)])
    p = tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问"), reply],
              usage=[("main_turn", T0 + 1000, 5, SESS)])
    digest = lambda path: hashlib.sha256(open(path, "rb").read()).hexdigest()   # noqa: E731
    before = digest(p)
    assert before != hashlib.sha256(b"other").hexdigest(), "比对函数自己先证明分得清"
    zs.messages(SID, SESS)
    zs.transcript_rows(SID, SESS, include_imported=True)
    zs.context_used(SID, SESS)
    zs.session_row(SID, SESS)
    zs.list_sessions()
    zs.child_sessions(SID, SESS)
    assert digest(p) == before
    assert sorted(os.listdir(os.path.dirname(p))) == ["db.sqlite"], "没有顺手建出 -wal / -shm / 日志"


def test_broken_or_missing_database_is_read_as_empty_not_an_error(tmp_path, monkeypatch):
    tdb.wire(monkeypatch, tmp_path)
    d = os.path.join(str(tmp_path), "zcode", "sessions", SID)
    os.makedirs(d)
    assert zs.db_path(SID) is None, "库还没有"
    for name, blob in (("garbage", b"this is not a sqlite file at all" * 50),
                       ("truncated", None)):
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
        if blob is None:
            import sqlite3
            q = sqlite3.connect(os.path.join(d, "db.sqlite"))
            q.executescript(tdb.SCHEMA)
            q.commit()
            q.close()
            raw = open(os.path.join(d, "db.sqlite"), "rb").read()
            open(os.path.join(d, "db.sqlite"), "wb").write(raw[:len(raw) // 3])
        else:
            open(os.path.join(d, "db.sqlite"), "wb").write(blob)
        assert zs.messages(SID, SESS) == [], name
        assert zs.session_row(SID, SESS) is None and zs.rewind_mark(SID, SESS) is None
        assert zs.context_used(SID, SESS) == (0, False) and zs.transcript_rows(SID, SESS) == []
        assert zs.rewind_targets(SID, SESS) == [] and zs.child_sessions(SID, SESS) == []
    assert zs.db_path("../escape") is None and zs.messages("../escape", SESS) == []


def test_database_path_with_spaces_and_chinese(tmp_path, monkeypatch):
    root = tmp_path / "工 具目录" / "data dir"
    tdb.wire(monkeypatch, root)
    tdb.make_db(str(root), msgs=[tdb.user("msg_u1", T0 + 1000, "问"), tdb.reply("msg_a1", T0 + 1200, "答")])
    assert zs.db_path(SID).endswith("db.sqlite") and "工 具目录" in zs.db_path(SID)
    assert [r["text"] for r in zs.transcript_rows(SID, SESS)] == ["问", "答"]
    assert zs.list_sessions()[0]["sid"] == SID


def test_old_database_without_the_newer_columns_still_answers(tmp_path, monkeypatch):
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问")])
    con = sqlite3.connect(p)
    con.executescript("""
        drop table session;
        create table session (id text primary key, parent_id text, title text not null, directory text not null,
            revert text, time_created integer not null, time_updated integer not null);
        drop table model_usage;
    """)
    con.execute("insert into session values (?,?,?,?,?,?,?)", (SESS, None, "旧库", "D:\\old", None, T0, T0))
    con.commit()
    con.close()
    row = zs.session_row(SID, SESS)
    assert (row["title"], row["cwd"], row["task_type"], row["last_outcome"]) == ("旧库", "D:\\old", None, None)
    assert zs.context_used(SID, SESS) == (0, False)
    assert [(x["sid"], x["title"], x["human"]) for x in zs.list_sessions()] == [(SID, "旧库", 1)]


# ---------------------------------------------------------------- 扫库

def test_list_sessions_lists_top_level_sessions_only(tmp_path, monkeypatch):
    child = "sess_subagent_agent_9417500e-762b-4403-941e-5a9fd378b13b"
    gone = "sess_soft_deleted"
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=[
        tdb.user("msg_%s_import_0" % SESS, T0 + 100, "迁移来的问", imported=True),
        tdb.user("msg_u1", T0 + 1000, "迁移后的问"), tdb.reminder("msg_r1", T0 + 1100),
    ], extra_sessions=[
        {"id": child, "parent_id": SESS, "task_type": "subagent_child", "title": "子代理"},
        {"id": gone, "parent_id": None, "title": "删掉的", "time_deleted": T0 + 5000},
    ], session={"time_updated": T0 + 9000})
    other = "harness00000000000000000000000002"
    tdb.make_db(str(tmp_path), sid=other, session_id="sess_other", msgs=[tdb.user("o1", T0 + 100, "另一条")],
          session={"title": "另一条会话", "time_created": T0 + 100, "time_updated": T0 + 20000})
    got = zs.list_sessions()
    assert [(x["sid"], x["session_id"], x["title"], x["human"], x["last_active"]) for x in got] == [
        (other, "sess_other", "另一条会话", 1, T0 + 20000),
        (SID, SESS, "标题", 2, T0 + 9000)], "按最近活跃排；子会话、软删的不列；用户消息数含迁移段"
    assert got[1]["cwd"] == "D:\\work" and got[1]["created"] == T0 and got[1]["size"] > 0
    assert zs.child_sessions(SID, SESS) == [{"id": child, "title": "子代理", "created": T0, "last_active": T0}]
    assert zs.list_sessions(root=str(tmp_path / "nope")) == []
    tdb.wire(monkeypatch, tmp_path / "nothing-here")
    assert zs.list_sessions() == [] and zs.db_path(SID) is None


def test_list_sessions_skips_a_database_that_disappears_while_scanning(tmp_path, monkeypatch):
    """列目录与量大小之间库文件恰好被删（删会话）：当它不在，不抛穿到找回接口上。"""
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问")])
    assert [x["sid"] for x in zs.list_sessions()] == [SID]

    def _gone(p):
        raise OSError(2, "系统找不到指定的文件")
    monkeypatch.setattr(zs.os.path, "getsize", _gone)
    assert zs.list_sessions() == []
    monkeypatch.setattr(zs.os.path, "isfile", _gone)
    assert zs.list_sessions() == []


def test_model_of_reads_the_latest_recorded_model_and_provider(tmp_path, monkeypatch):
    """最近用的模型与供应方：取最后一条记着它们的消息（迁入的消息也记着——是迁移那会儿下发的）；
    被回退掉的回合不算最近；库里一条都没记是空字典。"""
    tdb.wire(monkeypatch, tmp_path)
    first = tdb.user("msg_%s_import_0" % SESS, T0 + 100, "迁移来的问", imported=True)
    first[1]["modelSelection"] = {"providerId": "fc-zhipu", "modelId": "glm-5.3-flash"}
    tdb.make_db(str(tmp_path), msgs=[
        first, tdb.imported_reply("msg_%s_import_1" % SESS, T0 + 200, "迁移来的答"),
        tdb.user("msg_u1", T0 + 1000, "迁移后的问"), tdb.reminder("msg_r1", T0 + 1100),
        tdb.reply("msg_a1", T0 + 1200, "答", model="glm-5.4"),
        tdb.user("msg_u2", T0 + 2000, "后来被退掉的问"),
        tdb.reply("msg_a2", T0 + 2200, "后来被退掉的答", model="glm-x")],
        session={"revert": {"keptMessageIDs": [first[0], "msg_%s_import_1" % SESS, "msg_u1", "msg_a1"],
                            "branchCutAfterMessageID": "msg_a2", "targetMessageID": "msg_u2"}})
    assert zs.model_of(SID, SESS) == {"model": "glm-5.4", "provider": "fc-x"}
    tdb.make_db(str(tmp_path), sid="harness00000000000000000000000003", session_id="sess_no_model",
                msgs=[tdb.user("n1", T0 + 100, "问")])
    assert zs.model_of("harness00000000000000000000000003", "sess_no_model") == {}
    assert zs.model_of("harness_no_such_session_00001", "sess_nope") == {}


# ---------------------------------------------------------------- 读块：只留四类、读到上限就截、轻量读不取工具块

def _big_reply(mid, at):
    return tdb.reply(mid, at, "", parts=[
        {"type": "step-start"}, {"type": "step-finish", "reason": "stop"},         # 读了也丢的两类
        {"type": "reasoning", "text": "想" * 30000, "time": {"start": at, "end": at}},
        {"type": "text", "text": "正文" * 20000, "time": {"start": at, "end": at}},
        tdb.tool_part("call_1", "Write", {"file_path": "x.py", "content": "c" * 20000}, "结" * 30000, at=at),
        tdb.tool_part("call_2", "Bash", {"command": "echo 短的"}, "短结果", at=at),
    ])


def test_parts_are_cut_and_filtered_as_they_are_read(tmp_path, monkeypatch):
    """读出来就只留回放用得上的四类块，正文与工具结果读到上限就截（不等组装回放行时才截——那一段
    时间里整张 part 表的全文都躺在内存里）；工具入参不截（回放的工具卡片按它展开）。"""
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问"), _big_reply("msg_a1", T0 + 1200)])
    con = sqlite3.connect(p)
    con.execute("insert into part values (?,?,?,?,?,?)", ("msg_bad_p0", SESS, "msg_a1", 9, T0, "{不是 json"))
    con.commit()
    con.close()
    reply = zs.messages(SID, SESS)[1]
    assert [x["type"] for x in reply["parts"]] == ["reasoning", "text", "tool", "tool"], "step-* 与坏行不读"
    reasoning, text, write, bash = reply["parts"]
    assert len(reasoning["text"]) == zs._MAX_TEXT and len(text["text"]) == zs._MAX_TEXT
    assert len(write["state"]["output"]) == zs._MAX_TEXT and write["state"]["output"][0] == "结"
    assert len(write["state"]["input"]["content"]) == 20000, "工具入参不截"
    assert bash["state"]["output"] == "短结果", "没到上限的原样"
    rows = zs.transcript_rows(SID, SESS)
    assert [r["role"] for r in rows] == ["user", "thinking", "assistant", "tool", "tool"]
    assert all(len(rows[i]["text"]) == zs._MAX_TEXT for i in (1, 2))
    assert len(rows[3]["result"]) == zs._MAX_TEXT and rows[4]["result"] == "短结果"
    assert rows[3]["input"] == {"file_path": "x.py", "content": "c" * 20000}
    short = tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问"), tdb.reply("msg_a1", T0 + 1200, "答", parts=[
        {"type": "text", "text": "答", "time": {"start": T0 + 1200, "end": T0 + 1300}},
        tdb.tool_part("call_1", "Bash", {"command": "ls"}, "a.txt", at=T0 + 1300)])])
    assert [(r["role"], r.get("text"), r.get("result")) for r in zs.transcript_rows(SID, SESS)] == [
        ("user", "问", None), ("assistant", "答", None), ("tool", "Bash", "a.txt")], "对照：没到上限的一个字不少"


def test_without_tools_the_parts_skip_tool_blocks(tmp_path, monkeypatch):
    """只要用户原话与回复正文的调用方（回退定目标）不把工具块读进来：能筛就在库里筛，库里的 JSON
    函数用不了就读出来再丢——两种走法给的结果一样。"""
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "看看"), _big_reply("msg_a1", T0 + 1200),
                                     tdb.user("msg_u2", T0 + 2000, "再看看"), tdb.reply("msg_a2", T0 + 2200, "答二")])
    full = zs.messages(SID, SESS)
    assert [x["type"] for x in full[1]["parts"]] == ["reasoning", "text", "tool", "tool"]
    for json_fn in (True, False):
        monkeypatch.setattr(zs, "_json_fn_ok", lambda cur: json_fn)
        light = zs.messages(SID, SESS, with_tools=False)
        assert [(m["id"], m["policy"]) for m in light] == [(m["id"], m["policy"]) for m in full], json_fn
        assert [x["type"] for x in light[1]["parts"]] == ["reasoning", "text"], json_fn
        assert [x["type"] for x in light[3]["parts"]] == ["text"], json_fn
        assert zs.rewind_targets(SID, SESS) == [{"id": "msg_u1", "text": "看看", "at": T0 + 1000},
                                                 {"id": "msg_u2", "text": "再看看", "at": T0 + 2000}]
    assert [r["role"] for r in zs.transcript_rows(SID, SESS)] == ["user", "thinking", "assistant", "tool", "tool",
                                                                   "user", "assistant"], "回放照旧带着工具行"


def test_model_of_never_touches_the_part_table(tmp_path, monkeypatch):
    """最近用的模型记在消息自己的 data 上：读它只读 message 表——part 表才是大的那张。"""
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问"), tdb.reply("msg_a1", T0 + 1200, "答")])

    def _boom(*_a, **_k):
        raise AssertionError("读模型不该碰 part 表")

    monkeypatch.setattr(zs, "_load_parts", _boom)
    assert zs.model_of(SID, SESS) == {"model": "glm-5.3-flash", "provider": "fc-x"}


def test_reading_a_wal_database_leaves_the_database_and_the_log_untouched(tmp_path, monkeypatch):
    """真基座的库是 WAL 模式（tests/helpers 里手搭的是普通日志模式，那条「不建出 -wal / -shm」只在
    普通库上成立）。实测（本机 SQLite 3.50）：只读打开 WAL 库，库文件与 -wal 一个字节不变、读得到还没
    落在库文件里的那些行；目录里会有 SQLite 自己的从属文件——基座进程开着时 -wal / -shm 本就在，
    只读连接加读锁会碰 -shm；它们不在时只读连接会建出来，关掉也不一定收走。这不是写库（基座自己打开
    时也是这两样），钉在这里免得哪天有人以为读源在库目录里一个文件都不碰。"""
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "已落盘的问"),
                                         tdb.reply("msg_a1", T0 + 1200, "已落盘的答")])
    con = sqlite3.connect(p)
    assert con.execute("pragma journal_mode=wal").fetchone() == ("wal",)
    late = T0 + 9000
    con.execute("insert into message values (?,?,?,?,?,?)", ("msg_w1", SESS, 9, late, late, json.dumps(
        tdb.user("msg_w1", late, "还在 WAL 里没落盘的问")[1])))
    con.execute("insert into part values (?,?,?,?,?,?)", (
        "msg_w1_p0", SESS, "msg_w1", 0, late, json.dumps(
            {"type": "text", "text": "还在 WAL 里没落盘的问", "time": {"start": late, "end": late}})))
    con.commit()                                           # 提交了，还在 WAL 里、没并进库文件
    d = os.path.dirname(p)

    def digest(name):
        return hashlib.sha256(open(os.path.join(d, name), "rb").read()).hexdigest()

    before = {f: digest(f) for f in ("db.sqlite", "db.sqlite-wal")}
    assert before["db.sqlite"] != before["db.sqlite-wal"], "比对函数自己先证明分得清"
    assert [r["text"] for r in zs.transcript_rows(SID, SESS)] == ["已落盘的问", "已落盘的答", "还在 WAL 里没落盘的问"]
    assert zs.context_used(SID, SESS) == (0, False) and zs.list_sessions()[0]["human"] == 2, \
        "扫库也读得到还在 WAL 里的那条"
    assert {f: digest(f) for f in before} == before, "库文件与 -wal 一个字节不变"
    assert set(os.listdir(d)) <= {"db.sqlite", "db.sqlite-wal", "db.sqlite-shm"}, "目录里只多 SQLite 的从属文件"
    con.close()
    assert set(os.listdir(d)) == {"db.sqlite"}, "对照：最后一个连接关掉会把 -wal 并进库文件、收走 -wal / -shm"
    closed = digest("db.sqlite")
    assert [r["text"] for r in zs.transcript_rows(SID, SESS)] == ["已落盘的问", "已落盘的答", "还在 WAL 里没落盘的问"]
    assert set(os.listdir(d)) <= {"db.sqlite", "db.sqlite-wal", "db.sqlite-shm"}, "读源不会建出别的"
    assert digest("db.sqlite") == closed, "基座没开着的时候读：库文件不变"


# ---------------------------------------------------------------- 附属会话的归属

SIDE = "sess_side_00000000-0000-4000-8000-000000000001"
WF_CHILD = "sess_workflow_00000000-0000-4000-8000-000000000002"
NESTED = "sess_workflow_00000000-0000-4000-8000-000000000003"
SUBAGENT = "sess_subagent_agent_00000000-0000-4000-8000-000000000004"
LINKED = "sess_linked_00000000-0000-4000-8000-000000000005"
FORK = "sess_fork_00000000-0000-4000-8000-000000000006"


def _attached_db(root, link_table=True):
    """手搭一个挂着各种子会话的库：根 SESS 名下有侧边问答、工作流子会话（下面还有一层）、子代理子会话；
    另有一个经链接表挂上来的、一个 fork 出来的（parent_id 也指向根）。"""
    extra = [
        {"id": SIDE, "parent_id": SESS, "title": "侧边问答"},
        {"id": WF_CHILD, "parent_id": SESS, "title": "工作流子会话"},
        {"id": NESTED, "parent_id": WF_CHILD, "title": "再往下一层"},
        {"id": SUBAGENT, "parent_id": SESS, "title": "子代理"},
        {"id": LINKED, "parent_id": None, "title": "工作流挂上来的"},
        {"id": FORK, "parent_id": SESS, "title": "从它 fork 出来的"}]
    for row, kind in zip(extra, ("selection_side_chat", "workflow_child", "nested_workflow_child",
                                 "subagent_child", "interactive", "interactive")):
        row["task_type"] = kind
    p = tdb.make_db(str(root), msgs=[tdb.user("msg_u1", T0 + 1000, "问")], extra_sessions=extra)
    con = sqlite3.connect(p)
    if link_table:
        con.execute("create table session_task_link (id text primary key, parent_session_id text, "
                    "child_session_id text, role text, depth integer, path text)")
        con.execute("insert into session_task_link values ('l1', ?, ?, 'child', 1, '/0')", (SESS, LINKED))
        con.commit()
    con.close()
    return p


def test_owned_session_ids_follows_the_base_rule_for_attached_sessions(tmp_path, monkeypatch):
    """删会话时点名清存储条目的那份会话号清单，归属规则照基座自己的：根，加上它名下的附属会话
    （侧边问答、工作流子会话、子代理子会话，一层层往下），工作流经链接表挂到父会话上的也认；
    fork 出来的会话 parent_id 也指向源会话，但那是用户可见的独立任务，不算。"""
    tdb.wire(monkeypatch, tmp_path)
    _attached_db(tmp_path)
    got = zs.owned_session_ids(SID, [SESS])
    assert got[0] == SESS and set(got) == {SESS, SIDE, WF_CHILD, NESTED, SUBAGENT, LINKED} and len(got) == 6
    assert FORK not in got, "fork 出来的不算它的"
    # 只给它名下一个会话当根：往下的照样展开，往上的、兄弟的不认
    assert set(zs.owned_session_ids(SID, [WF_CHILD])) == {WF_CHILD, NESTED}
    assert zs.owned_session_ids(SID, [LINKED]) == [LINKED]
    # 几个根有重复、有合规的也有不合规的：去重保序，不拿不合规的去拼路径
    assert zs.owned_session_ids(SID, [SIDE, "../x", None, 7, SIDE, "a\\b"]) == [SIDE]
    assert zs.owned_session_ids(SID, [FORK, SIDE]) == [FORK, SIDE], "fork 当根时它自己当然算"
    assert zs.owned_session_ids(SID, []) == [] and zs.owned_session_ids(SID, None) == []


def test_owned_session_ids_falls_back_to_the_roots_when_the_store_tells_nothing(tmp_path, monkeypatch, caplog):
    """读不到库、库坏了、库里没有会话表、会话表没有类型列（分不出 fork 与附属）、没有链接表——
    分不出附属的只回根；没有链接表的只按 parent_id 认。都不抛；没有类型列、没有链接表、没有
    会话表是老库、精简库的正常长相，不报「读失败」。"""
    tdb.wire(monkeypatch, tmp_path)
    assert zs.owned_session_ids("no-such-session-dir", [SESS]) == [SESS], "没有库"
    _attached_db(tmp_path, link_table=False)
    assert set(zs.owned_session_ids(SID, [SESS])) == {SESS, SIDE, WF_CHILD, NESTED, SUBAGENT}, \
        "没有链接表：挂上来的那个不认，其余照旧"
    OLD = "harness00000000000000000000000002"
    tdb.make_db(str(tmp_path), sid=OLD, session_id=SESS)
    con = sqlite3.connect(str(tmp_path / "zcode" / "sessions" / OLD / "db.sqlite"))
    con.execute("drop table session")
    con.execute("create table session (id text primary key, parent_id text, title text not null, "
                "directory text not null, time_created integer not null, time_updated integer not null)")
    con.executemany("insert into session values (?,?,?,?,?,?)", [
        (SESS, None, "根", "D:\\w", T0, T0), (SIDE, SESS, "旧库里的子会话", "D:\\w", T0, T0)])
    con.commit()
    con.close()
    assert zs.owned_session_ids(OLD, [SESS]) == [SESS], "没有类型列：分不出 fork 与附属，只回根"
    assert "读 ZCode 会话库失败" not in caplog.text, "没有类型列是正常长相：只回根，不报读失败"
    BROKEN = "harness00000000000000000000000003"
    d = tmp_path / "zcode" / "sessions" / BROKEN
    d.mkdir()
    (d / "db.sqlite").write_text("这不是一个库", encoding="utf-8")
    assert zs.owned_session_ids(BROKEN, [SESS]) == [SESS], "库坏了：只回根"
    assert caplog.text.count("读 ZCode 会话库失败") == 1, "库坏了才报读失败（对照：这个告警自己是会响的）"
    EMPTY = "harness00000000000000000000000004"
    (tmp_path / "zcode" / "sessions" / EMPTY).mkdir()
    con = sqlite3.connect(str(tmp_path / "zcode" / "sessions" / EMPTY / "db.sqlite"))
    con.execute("create table something_else (id text)")
    con.commit()
    con.close()
    assert zs.owned_session_ids(EMPTY, [SESS]) == [SESS], "没有会话表：只回根"
    assert caplog.text.count("读 ZCode 会话库失败") == 1, "没有会话表也是正常长相：不报读失败"


def test_store_is_virgin_reads_whether_the_store_has_any_session_row(tmp_path, monkeypatch):
    """补扫认残骸用的判据：库建出来了、却一条会话行都没有（基座建会话时只发会话号，第一条消息到了才
    落行）才是空的。消息表里还有行的不算；库读不出来、没有会话表、根本没有库的返回 None——说不清的
    不当空的。"""
    tdb.wire(monkeypatch, tmp_path)

    def _bare(sid, after=None):
        d = tmp_path / "zcode" / "sessions" / sid
        d.mkdir(parents=True)
        con = sqlite3.connect(str(d / "db.sqlite"))
        con.executescript(tdb.SCHEMA)
        if after:
            after(con)
        con.commit()
        con.close()
    _bare("v0001")
    assert zs.store_is_virgin("v0001") is True, "建了库、一行会话行都没有"
    _bare("v0002", lambda con: con.execute("insert into message values ('m1', ?, 0, 1, 1, '{}')", (SESS,)))
    assert zs.store_is_virgin("v0002") is False, "消息表里还有行：不算空"
    _bare("v0003", lambda con: con.execute("drop table session"))
    assert zs.store_is_virgin("v0003") is None, "没有会话表：说不清"
    tdb.make_db(str(tmp_path), msgs=tdb.dialog(T0, ["问过一句"]))
    assert zs.store_is_virgin(SID) is False, "聊过的会话"
    (tmp_path / "zcode" / "sessions" / "v0004").mkdir()
    (tmp_path / "zcode" / "sessions" / "v0004" / "db.sqlite").write_text("这不是一个库", encoding="utf-8")
    assert zs.store_is_virgin("v0004") is None, "库坏了：说不清"
    assert zs.store_is_virgin("v0005") is None, "没有库"
