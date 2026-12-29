# -*- coding: utf-8 -*-
"""回退目标换算的边界（基座会话，routes._rewind_zcode_target）。

换基座之前回退是改写转写 jsonl（按 result 行 / 真实人类消息行找回合边界），那一套实现删了；现在
回退一律请基座做，这边只算「退到哪一条用户消息之前」。这里用测试沙箱里手搭的会话库直打那个纯
函数（不起进程），钉三种指法的边界：
  · 锚点（被点回复的正文前缀）：保留被点回复那一回合，退到它之后第一条用户消息之前；同前缀多条时
    带时刻就近取、不带取最后一个；迁移带进来的回复不当锚点；被点的是最后一条消息就没有可回退的内容
  · 时刻：退到那个时刻所在回合之后的第一条用户消息之前
  · 回合数：退最后 n 个完整回合；没迁过的最多退到只剩第一轮，迁过的可以一直退到导入段末尾
目标只认活动链上的用户原话（回退过的会话按库里的回退记录算）；合成行、时间线不是目标。库里读
消息走的是不要工具块的那一路，工具调用不影响锚点匹配。
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import routes as R  # noqa: E402
from tests.helpers import zcode_testdb as tdb  # noqa: E402

SID, SESS, T0 = tdb.SID, tdb.SESS, tdb.T0
H10 = 10000                                   # 每一轮隔这么久


def _ms(minute, second=0):
    import datetime
    iso = "2026-01-01T10:%02d:%02dZ" % (minute, second)
    return int(datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def _wire(tmp_path, monkeypatch, msgs, **kw):
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=msgs, **kw)
    return types.SimpleNamespace(sid=SID, session_id=SESS)


def _dialog(texts, start=T0, **user_kw):
    """几轮「问 / 答」：第 i 问在 start + i*H10，答在其后 2 秒（定稿再过 2 秒）。"""
    out = []
    for i, q in enumerate(texts):
        at = start + i * H10
        out += [tdb.user("msg_u%d" % i, at, q, **user_kw), tdb.reply("msg_a%d" % i, at + 2000, "答：" + q)]
    return out


def _aim(i, start=T0):
    return {"id": "msg_u%d" % i, "at": start + i * H10}


# ---------------------------------------------------------------- 锚点

def test_anchor_keeps_the_clicked_turn_and_aims_at_the_next_user_message(tmp_path, monkeypatch):
    s = _wire(tmp_path, monkeypatch, _dialog(["第一问", "第二问", "第三问"]))
    assert R._rewind_zcode_target(s, {"anchor": "答：第二问"}) == (_aim(2), None), "保留第二问那一回合，退到第三问之前"
    assert R._rewind_zcode_target(s, {"anchor": "答：第一问"}) == (_aim(1), None)
    assert R._rewind_zcode_target(s, {"anchor": "答：第三问"})[1] == "锚点之后没有可回退的内容（它已是最后一条消息）"
    assert R._rewind_zcode_target(s, {"anchor": "不存在的回复"})[1] == "锚点消息不在会话记录里"
    assert R._rewind_zcode_target(s, {"anchor": "   "}) == (dict(_aim(2), turns=1), None), "没给锚点：按退一个回合办"


def test_anchor_ignores_tool_calls_because_messages_are_read_without_them(tmp_path, monkeypatch):
    msgs = _dialog(["第一问", "第二问", "第三问"])
    msgs[3] = tdb.reply("msg_a1", T0 + H10 + 2000, "", parts=[
        tdb.tool_part("call_1", "Bash", {"command": "ls"}, "a.txt", at=T0 + H10 + 2100),
        {"type": "text", "text": "答：第二问", "time": {"start": T0 + H10 + 2200, "end": T0 + H10 + 2300}}])
    s = _wire(tmp_path, monkeypatch, msgs)
    assert R._rewind_zcode_target(s, {"anchor": "答：第二问"}) == (_aim(2), None)


def test_finding_a_target_never_parses_tool_blocks(tmp_path, monkeypatch):
    """定目标只要用户原话与回复正文：读消息时工具块连解析都不解析（工具输出动辄几十 KB，回退是
    同步请求，聊得久的会话不该每退一次就把整张块表过一遍）。探针挂在解析函数上，带对照——
    要工具块的那一路（回放）解析得到它，才说明探针看得见。"""
    from src.harness import zcode_store as zs
    s = _wire(tmp_path, monkeypatch, [
        tdb.user("msg_u0", T0, "第一问"),
        tdb.reply("msg_a0", T0 + 2000, "", parts=[
            tdb.tool_part("call_1", "Bash", {"command": "ls"}, "x" * 5000, at=T0 + 2100),
            {"type": "text", "text": "答：第一问", "time": {"start": T0 + 2200, "end": T0 + 2300}}]),
        tdb.user("msg_u1", T0 + H10, "第二问"), tdb.reply("msg_a1", T0 + H10 + 2000, "答：第二问")])
    kinds, real = [], zs._json

    def _spy(raw):
        d = real(raw)
        if isinstance(d, dict) and d.get("type"):
            kinds.append(d["type"])
        return d
    monkeypatch.setattr(zs, "_json", _spy)
    assert R._rewind_zcode_target(s, {"anchor": "答：第一问"}) == (_aim(1), None)
    assert "text" in kinds and "tool" not in kinds, kinds
    kinds.clear()
    assert len(zs.messages(s.sid, s.session_id)[1]["parts"]) == 2 and "tool" in kinds, "对照：回放那一路读得到工具块"


def test_anchor_picks_the_nearest_reply_among_the_same_prefix(tmp_path, monkeypatch):
    """同前缀的重复回复：带时刻（前端给的是定稿时刻的毫秒数，ISO 时刻字符串也认）就近取那一条；
    不带时取最靠后的那一条。"""
    s = _wire(tmp_path, monkeypatch, [
        tdb.user("msg_u0", T0, "一"), tdb.reply("msg_a0", T0 + 5000, "同样的开头后面不同甲"),
        tdb.user("msg_u1", T0 + H10, "二"), tdb.reply("msg_a1", T0 + H10 + 5000, "第二答"),
        tdb.user("msg_u2", T0 + 2 * H10, "三"), tdb.reply("msg_a2", T0 + 2 * H10 + 5000, "同样的开头后面不同乙"),
        tdb.user("msg_u3", T0 + 3 * H10, "四"), tdb.reply("msg_a3", T0 + 3 * H10 + 5000, "第四答")])
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头", "anchor_ts": T0 + 5000}) == (_aim(1), None)
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头", "anchor_ts": T0 + 2 * H10 + 5000}) == (_aim(3), None)
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头", "anchor_ts": tdb.iso(T0 + 5000)}) == (_aim(1), None)
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头"}) == (_aim(3), None), "不带时刻：取最后一个"
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头", "anchor_ts": "读不出来的时刻"}) == (_aim(3), None)
    assert R._rewind_zcode_target(s, {"anchor": "没有这条回复", "anchor_ts": 1})[1] == "锚点消息不在会话记录里"
    # 被点回复之后只有合成行、没有下一条用户原话：没有可回退的内容
    s = _wire(tmp_path, monkeypatch, [tdb.user("msg_u0", T0, "一"), tdb.reply("msg_a0", T0 + 2000, "答：一"),
                                      tdb.reminder("msg_r", T0 + 3000)])
    assert R._rewind_zcode_target(s, {"anchor": "答：一"})[1] == "锚点之后没有可回退的内容（它已是最后一条消息）"


def test_an_imported_reply_is_not_a_rewind_anchor(tmp_path, monkeypatch):
    """迁移带进来的历史是第一轮之前的事，首版不开放回退（用户拍板）：拿它当锚点就拒。"""
    s = _wire(tmp_path, monkeypatch, [
        tdb.user("m_%s_import_0" % SESS, T0 - H10, "迁移前的问", imported=True),
        tdb.imported_reply("m_%s_import_1" % SESS, T0 - H10 + 2000, "同样的开头（这是迁移前的答）"),
        tdb.user("msg_u0", T0, "迁移后的问"), tdb.reply("msg_a0", T0 + 2000, "同样的开头，迁移后的答"),
        tdb.user("msg_u1", T0 + H10, "再问"), tdb.reply("msg_a1", T0 + H10 + 2000, "答：再问")])
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头（这是迁移前的答）"})[1] == "迁移前的历史首版不开放回退"
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头"}) == (_aim(1), None), "不带时刻取最后一个：迁移后的那条"
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头", "anchor_ts": T0 - H10 + 2000})[1] == \
        "迁移前的历史首版不开放回退", "带时刻就近选中了迁移前的那条：照样拒"
    assert R._rewind_zcode_target(s, {"anchor": "同样的开头", "anchor_ts": tdb.iso(T0 + 2000)}) == (_aim(1), None)


# ---------------------------------------------------------------- 时刻

def test_timestamp_aims_at_the_first_user_message_at_or_after_it(tmp_path, monkeypatch):
    s = _wire(tmp_path, monkeypatch, _dialog(["第一问", "第二问", "第三问"]))
    assert R._rewind_zcode_target(s, {"ts": tdb.iso(T0 + H10 + 2000)}) == (_aim(2), None), "第二问那一回合之后"
    assert R._rewind_zcode_target(s, {"ts": tdb.iso(T0 + H10)}) == (_aim(1), None), "正好是第二问：退到它之前"
    assert R._rewind_zcode_target(s, {"ts": tdb.iso(T0 + 2 * H10 + 2000)})[1] == \
        "锚点之后没有可回退的内容（它已是最后一条消息）"
    # 早于链上第一条用户消息的（点的是最开头之前的东西，或者时刻读不出来）：那会把整条会话退空，不办
    assert R._rewind_zcode_target(s, {"ts": tdb.iso(T0 - 1)})[1] == "锚点时间戳早于会话首个回合"
    assert R._rewind_zcode_target(s, {"ts": "读不出来的时刻"})[1] == "锚点时间戳早于会话首个回合"
    assert R._rewind_zcode_target(s, {"ts": tdb.iso(T0)}) == (_aim(0), None), "正好是第一问：退到它之前"
    # 迁过历史的：时刻落在迁移带进来的那一段里，退到迁移后的第一问之前
    s = _wire(tmp_path, monkeypatch, [
        tdb.user("m_%s_import_0" % SESS, T0 - H10, "迁移前的问", imported=True),
        tdb.imported_reply("m_%s_import_1" % SESS, T0 - H10 + 2000, "迁移前的答"),
        tdb.user("msg_u0", T0, "迁移后的问"), tdb.reply("msg_a0", T0 + 2000, "答：迁移后的问")])
    assert R._rewind_zcode_target(s, {"ts": tdb.iso(T0 - H10 + 2000)}) == (_aim(0), None)
    assert R._rewind_zcode_target(s, {"ts": tdb.iso(T0 - 2 * H10)})[1] == "锚点时间戳早于会话首个回合"


# ---------------------------------------------------------------- 回合数

def test_turns_never_removes_the_first_turn_unless_history_was_migrated(tmp_path, monkeypatch):
    s = _wire(tmp_path, monkeypatch, _dialog(["第一问", "第二问", "第三问"]))
    assert R._rewind_zcode_target(s, {"turns": 1}) == (dict(_aim(2), turns=1), None)
    assert R._rewind_zcode_target(s, {"turns": 5}) == (dict(_aim(1), turns=2), None), "最多退到只剩第一轮"
    assert R._rewind_zcode_target(s, {"turns": "坏值"}) == (dict(_aim(2), turns=1), None), "坏值当 1"
    assert R._rewind_zcode_target(s, {"turns": 0}) == (dict(_aim(2), turns=1), None)
    assert R._rewind_zcode_target(s, {}) == (dict(_aim(2), turns=1), None)
    one = _wire(tmp_path, monkeypatch, _dialog(["只有一问"]))
    assert R._rewind_zcode_target(one, {"turns": 1})[1] == "会话不足两个完整回合，没有可回退的回合"
    # 迁过历史的：第一轮之前还有迁移带进来的那一段，按回合数退时可以一直退到它的末尾
    s = _wire(tmp_path, monkeypatch, [
        tdb.user("m_%s_import_0" % SESS, T0 - H10, "迁移前的问", imported=True),
        tdb.imported_reply("m_%s_import_1" % SESS, T0 - H10 + 2000, "迁移前的答"),
        tdb.user("msg_u0", T0, "迁移后的问"), tdb.reply("msg_a0", T0 + 2000, "答：迁移后的问")])
    assert R._rewind_zcode_target(s, {"turns": 3}) == (dict(_aim(0), turns=1), None), "迁移后发的第一轮也退得掉"
    assert R._rewind_zcode_target(s, {"turns": 1})[1] is None


def test_synthetic_rows_and_timelines_are_not_rewind_targets(tmp_path, monkeypatch):
    """环境提示那类合成行（system_reminder）、时间线事件不是用户原话：不是回退目标、也不挡路。
    团队通知是真实发给基座的一条用户消息：它那一回合同样算一轮。"""
    compact = tdb.reminder("msg_c", T0 + H10 + 6000)
    compact[1]["role"], compact[1]["semantics"] = "assistant", {
        "origin": "system", "kind": "timeline_event", "uiVisibility": "visible",
        "providerVisibility": "visible", "transcriptVisibility": "visible"}
    compact[2][0] = {"type": "timeline", "timelineType": "context_compacted", "time": {"start": T0 + H10 + 6000}}
    s = _wire(tmp_path, monkeypatch, [
        tdb.user("msg_u0", T0, "第一问"), tdb.reply("msg_a0", T0 + 2000, "答：第一问"),
        tdb.reminder("msg_r", T0 + 3000), compact,
        tdb.user("msg_team", T0 + 2 * H10, "[团队] 成员甲：做完了"), tdb.reply("msg_a1", T0 + 2 * H10 + 2000, "团队唤醒答复"),
        tdb.user("msg_u2", T0 + 3 * H10, "第二问"), tdb.reply("msg_a2", T0 + 3 * H10 + 2000, "答：第二问")])
    assert R._rewind_zcode_target(s, {"anchor": "答：第一问"}) == ({"id": "msg_team", "at": T0 + 2 * H10}, None), \
        "合成行与时间线不挡路：退到团队通知那条之前"
    assert R._rewind_zcode_target(s, {"anchor": "团队唤醒答复"}) == ({"id": "msg_u2", "at": T0 + 3 * H10}, None)
    assert R._rewind_zcode_target(s, {"ts": tdb.iso(T0 + 3000)}) == ({"id": "msg_team", "at": T0 + 2 * H10}, None)


def test_targets_come_from_the_active_chain_after_a_rewind(tmp_path, monkeypatch):
    """回退过的会话：被退掉的那一轮不再是目标，切口之后新聊的才算。"""
    u = ["msg_u%d" % i for i in range(4)]
    a = ["msg_a%d" % i for i in range(4)]
    msgs = [tdb.user(u[0], T0, "问零"), tdb.reply(a[0], T0 + 2000, "答零"),
            tdb.user(u[1], T0 + H10, "问一"), tdb.reply(a[1], T0 + H10 + 2000, "答一"),
            tdb.user(u[2], T0 + 2 * H10, "被退掉的问"), tdb.reply(a[2], T0 + 2 * H10 + 2000, "被退掉的答"),
            tdb.user(u[3], T0 + 3 * H10, "回退后新问"), tdb.reply(a[3], T0 + 3 * H10 + 2000, "新答")]
    revert = {"keptMessageIDs": [u[0], a[0], u[1], a[1]], "targetMessageID": u[2], "messageID": a[1],
              "branchCutAfterMessageID": a[2]}
    s = _wire(tmp_path, monkeypatch, msgs, session={"revert": revert})
    assert R._rewind_zcode_target(s, {"turns": 1}) == ({"id": u[3], "at": T0 + 3 * H10, "turns": 1}, None)
    assert R._rewind_zcode_target(s, {"turns": 9}) == ({"id": u[1], "at": T0 + H10, "turns": 2}, None), \
        "最多退到只剩第一轮；被退掉的问二不在里面"
    assert R._rewind_zcode_target(s, {"anchor": "被退掉的答"})[1] == "锚点消息不在会话记录里"
    assert R._rewind_zcode_target(s, {"anchor": "答一"}) == ({"id": u[3], "at": T0 + 3 * H10}, None)


def test_an_empty_base_session_has_nothing_to_rewind_to(tmp_path, monkeypatch):
    s = _wire(tmp_path, monkeypatch, [tdb.reminder("msg_r", T0)])
    assert R._rewind_zcode_target(s, {"turns": 1})[1] == "这条会话在基座里还没有可回退的消息"
    assert R._rewind_zcode_target(s, {"anchor": "答"})[1] == "这条会话在基座里还没有可回退的消息"


def test_anchor_time_accepts_milliseconds_and_iso_only():
    assert R._anchor_ms(1797993356000) == 1797993356000 and R._anchor_ms(1.9) == 1
    assert R._anchor_ms("2026-01-01T10:00:00Z") == _ms(0) and R._anchor_ms(True) == 0
    assert R._anchor_ms(None) == 0 and R._anchor_ms("不是时刻") == 0
    assert R._iso_ms("2026-01-01T10:02:05Z") == _ms(2, 5) and R._iso_ms("") == 0


def test_harness_version_parse():
    """版本号自动解析——首个当前序列 v4.2.0-aNNN 命中、跨版本前缀不误取。
    旧序列封存不认（换序列从 a001 重新起号）。号用运行时拼，避免被 pre-commit 钩子改写。"""
    from src.harness.version import _parse_harness_version as P

    def V(n, ver="4.2.0"):
        return "v%s-a%03d" % (ver, n)

    def E(n):
        return "4.2.0-a%03d" % n

    assert P([V(464) + " 复审", V(400) + " x"]) == E(464)
    assert P(["v3.5.99 老", V(12) + " y"]) == E(12)
    assert P(["v3.5.99 老", "无关"]) == ""
    assert P([]) == ""
    assert P([V(123) + "R 修"]) == E(123)
    assert P([V(816, "4.1.0") + " 旧序列", V(5) + " 新序列"]) == E(5)


def test_the_rewind_implementation_that_rewrote_transcripts_is_gone():
    """换基座之前改写转写的那一组不许回潮（用户令「旧 jsonl 只读不写」）：产品源码里不许再出现它们。
    带自检——拿一段已知该报的坏样本证明这条守卫会报。"""
    names = ("def _rewind_jsonl", "def _rewind_write", "def _rescue_plan", "def _jsonl_path_for",
             "def _is_turn_start", "shutil.copy2(p, bak)")
    bad = "def _rewind_jsonl_anchor(s):\n    shutil.copy2(p, bak)\n"
    assert [n for n in names if n in bad], "守卫自己先证明会报"
    src = open(R.__file__, encoding="utf-8-sig").read()
    assert [n for n in names if n in src] == []
