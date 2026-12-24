# -*- coding: utf-8 -*-
"""旧会话的历史带给基座：CLI 转写 jsonl → 导入消息（zcode_migrate）。

不起任何进程、不读用户目录：转写行手写，读文件的用例把文件放在测试沙箱里并把目录显式传进去。
钉住的是与 ZCode 桌面端原生导入（claude-native 解析器）对齐的那几条规则，以及本工程有意不同的
几处（增强档、合成行不进对话、压缩摘要单独存、预算上限）：
  · 用户侧只带人说过的话：isMeta 不收；命令回显 / IDE 注入的成对标签块剥掉；同一行里的工具结果块
    只丢块、文字留下；本工程注入的团队通知、续命注入不当用户话
  · 助手侧只收 text 块；<synthetic> 的控制占位不收、API 报错那种照留；正文末尾的 No response requested. 剥掉
  · 一轮没有回复不补占位；时刻取这一轮最后一条助手行；第一条用户消息之前的助手行不收
  · 增强档：每次工具调用两行、行首固定，出错的结果带出错标记；开关关掉就不带
  · 预算：名额按「窗口的一半减基座固定开销」估，估算法与基座同款（汉字计两个字符）；超了从最早
    丢起，摘要（压缩摘要，没有就列每轮用户说的第一行）与「丢了多少轮」并进保留部分第一条用户消息
  · importedHistory 只带协议 schema 收的键；读转写只读；转写读不出来不当「没有」
"""
import datetime
import hashlib
import io
import json
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import consts as hx_consts  # noqa: E402
from src.harness import zcode_migrate as zm  # noqa: E402


def J(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def _ms(iso):
    return int(datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def user(text, ts="2026-01-01T10:00:00Z", **kw):
    o = {"type": "user", "timestamp": ts, "message": {"content": text}}
    o.update(kw)
    return J(o)


def asst(text, ts="2026-01-01T10:00:05Z", model="claude-x", **kw):
    o = {"type": "assistant", "timestamp": ts, "model": model,
         "message": {"model": model, "content": [{"type": "text", "text": text}]}}
    o.update(kw)
    return J(o)


def asst_blocks(blocks, ts="2026-01-01T10:00:05Z", model="claude-x", **kw):
    o = {"type": "assistant", "timestamp": ts, "model": model,
         "message": {"model": model, "content": blocks}}
    o.update(kw)
    return J(o)


def tool_use(tid, name, inp):
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def tool_result(tid, text, err=False):
    return {"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": err}


def user_result_row(tid, text, err=False, ts="2026-01-01T10:00:06Z"):
    return J({"type": "user", "timestamp": ts, "message": {"content": [tool_result(tid, text, err)]}})


# ---------------------------------------------------------------- 用户侧

def test_user_side_keeps_only_what_the_human_said():
    rows = [
        user("开场白之前"),
        asst("先看一眼"),
        user("机器注入的提醒", isMeta=True),                             # isMeta 不收，也不开新轮
        J({"type": "user", "timestamp": "2026-01-01T10:01:00Z", "message": {"content": [
            tool_result("t1", "结果一"),
            {"type": "text", "text": "同行的文字留下"},
        ]}}),                                                          # 工具结果块只丢块
        J({"type": "user", "timestamp": "2026-01-01T10:02:00Z", "message": {"content":
            "<command-name>/help</command-name><command-message>help</command-message>"
            "<local-command-stdout>帮助正文</local-command-stdout>"}}),   # 命令回显：剥空 → 丢
        J({"type": "user", "timestamp": "2026-01-01T10:03:00Z", "message": {"content":
            "<system-reminder>今天是周三</system-reminder>真问题"}}),          # 提醒块剥掉，人话留下
        J({"type": "user", "timestamp": "2026-01-01T10:04:00Z", "message": {"content": [
            {"type": "image", "source": {"type": "base64", "data": "…"}},
            {"type": "text", "text": "看图"},
        ]}}),                                                          # 图片只计数
        asst("最后的回复", "2026-01-01T10:04:05Z"),
    ]
    msgs, st = zm.history_from_lines(iter(rows), with_tools=False)
    assert [m["content"] for m in msgs if m["role"] == "user"] == [
        "开场白之前", "同行的文字留下", "真问题", "看图\n[图片 ×1]"]
    assert st["turns"] == 4 and st["user_rows"] == 6
    assert st["tool_result"] == 1, "工具结果记了账（增强档要用），不当用户话"
    assert msgs[1] == {"role": "assistant", "content": "先看一眼",
                       "timestamp": _ms("2026-01-01T10:00:05Z")}, "isMeta 行没有把这一轮切断"


def test_user_blocks_are_joined_with_a_blank_line_like_the_native_importer():
    row = J({"type": "user", "timestamp": "2026-01-01T10:00:00Z", "message": {"content": [
        "裸字符串项", {"type": "text", "text": "第一段"}, {"type": "text", "text": "第二段"}]}})
    msgs, _ = zm.history_from_lines([row])
    assert msgs[0]["content"] == "裸字符串项\n\n第一段\n\n第二段"


def test_sidechain_and_cli_synthetic_rows_never_enter_the_dialog():
    rows = [
        user("主会话的问题"),
        J({"type": "assistant", "timestamp": "2026-01-01T10:00:05Z", "isSidechain": True,
           "message": {"content": [{"type": "text", "text": "子代理的行"}]}}),
        J({"type": "user", "timestamp": "2026-01-01T10:00:06Z", "isSynthetic": True,
           "message": {"content": "<task-notification>后台任务完成</task-notification>"}}),
        J({"type": "user", "timestamp": "2026-01-01T10:00:07Z", "parent_tool_use_id": "t9",
           "message": {"content": "子代理收到的提问"}}),
        asst("主会话的回复"),
    ]
    msgs, _ = zm.history_from_lines(rows)
    assert [(m["role"], m["content"]) for m in msgs] == [
        ("user", "主会话的问题"), ("assistant", "主会话的回复")]


def test_interrupt_echo_and_cross_session_mail_are_not_user_turns():
    rows = [user("问题一"), asst("答一"),
            user("[Request interrupted by user]"), user("Another Claude session sent a message: 帮个忙"),
            user("Continue from where you left off."), user("问题二"), asst("答二")]
    msgs, st = zm.history_from_lines(rows)
    assert [m["content"] for m in msgs if m["role"] == "user"] == ["问题一", "问题二"]
    assert st["turns"] == 2


def test_retired_team_notes_are_not_user_turns():
    """换基座前注入的团队通知（前缀在 bridges 的 RETIRED_NOTE_PREFIX）是机器唤醒，不当用户话带进模型。"""
    from src.harness.bridges import RETIRED_NOTE_PREFIX
    rows = [user("问题一"), asst("答一"),
            user(RETIRED_NOTE_PREFIX + "成员甲：任务做完了"), asst("收到，我接着看"),
            user("问题二"), asst("答二")]
    msgs, st = zm.history_from_lines(rows)
    assert [m["content"] for m in msgs if m["role"] == "user"] == ["问题一", "问题二"]
    assert st["turns"] == 2
    assert "成员甲：任务做完了" not in "".join(m["content"] for m in msgs)
    assert zm.history_from_lines([user("[团队精神] 不是前缀：后面没有空格"), asst("答")])[0][0]["content"] \
        == "[团队精神] 不是前缀：后面没有空格", "只认那一个前缀"


# ---------------------------------------------------------------- 助手侧

def test_assistant_side_follows_the_native_rules():
    rows = [
        asst("第一条用户消息之前的开场白"),                               # 没有归处
        user("问题"),
        asst_blocks([{"type": "thinking", "thinking": "想一想"},
                     {"type": "text", "text": "先说一半"}], "2026-01-01T10:00:05Z"),
        asst("No response requested.", "2026-01-01T10:00:06Z", model="<synthetic>"),   # 占位：不收
        asst("（中断回显）", "2026-01-01T10:00:07Z", model="<synthetic>"),            # 占位：不收
        asst("API Error: 401 请先登录", "2026-01-01T10:00:08Z", model="<synthetic>",
             isApiErrorMessage=True),                                      # 用户在原界面里看得到：留
        asst_blocks([{"type": "text", "text": "再说一半\n\nNo response requested."}],
                    "2026-01-01T10:09:00Z"),
    ]
    msgs, st = zm.history_from_lines(rows, with_tools=False)
    assert msgs[0] == {"role": "user", "content": "问题", "timestamp": _ms("2026-01-01T10:00:00Z")}
    assert [m["content"] for m in msgs if m["role"] == "assistant"] == [
        "先说一半\nAPI Error: 401 请先登录\n再说一半"]
    assert msgs[-1]["timestamp"] == _ms("2026-01-01T10:09:00Z"), "时刻取这一轮最后一条助手行"
    assert st["synthetic_rows"] == 2 and st["thinking"] == 1 and st["assistant_rows"] == 6


def test_a_turn_without_reply_gets_no_placeholder():
    rows = [user("问了一没人答"), user("问二"), asst("答二")]
    msgs, st = zm.history_from_lines(rows)
    assert [m["role"] for m in msgs] == ["user", "user", "assistant"]
    assert st["no_reply"] == 1 and st["turns"] == 2


def test_a_turn_whose_reply_is_only_a_synthetic_placeholder_counts_as_no_reply():
    rows = [user("问"), asst("No response requested.", model="<synthetic>"), user("再问"), asst("答")]
    msgs, st = zm.history_from_lines(rows)
    assert [m["content"] for m in msgs] == ["问", "再问", "答"]
    assert st["no_reply"] == 1


# ---------------------------------------------------------------- 增强档

def _one_tool_turn():
    return [user("读一下配置"),
            asst_blocks([{"type": "text", "text": "我看一下"},
                         tool_use("t1", "Read", {"file_path": "D:\\x\\a b.py"})], "2026-01-01T10:00:05Z"),
            user_result_row("t1", "第一行\n第二行"),
            asst_blocks([tool_use("t2", "Bash", {"command": "echo hi"})], "2026-01-01T10:00:07Z"),
            user_result_row("t2", "命令失败", err=True, ts="2026-01-01T10:00:08Z"),
            asst_blocks([{"type": "text", "text": "好了"}], "2026-01-01T10:00:09Z")]


def test_tools_addon_is_two_marked_lines_per_call_inside_the_same_message():
    msgs, st = zm.history_from_lines(_one_tool_turn(), with_tools=True)
    assert [m["role"] for m in msgs] == ["user", "assistant"], "不新增消息"
    body = msgs[1]["content"]
    assert body.startswith("我看一下\n好了\n\n"), body
    assert body.split("\n\n", 1)[1] == (
        "[工具] Read file_path=D:\\x\\a b.py\n"
        "[结果] 第一行\n第二行\n"
        "[工具] Bash command=echo hi\n"
        "[结果] （出错）命令失败")
    assert st["tool_use"] == 2 and st["tool_result"] == 2


def test_tools_addon_off_leaves_only_the_prose():
    msgs, _ = zm.history_from_lines(_one_tool_turn(), with_tools=False)
    assert msgs[1]["content"] == "我看一下\n好了"


def test_a_turn_with_only_tool_calls_is_a_message_when_tools_addon_is_on():
    rows = [user("跑一下"),
            asst_blocks([tool_use("t1", "Bash", {"command": "ls"})], "2026-01-01T10:00:05Z"),
            user_result_row("t1", "a.txt")]
    on, _ = zm.history_from_lines(rows, with_tools=True)
    off, st = zm.history_from_lines(rows, with_tools=False)
    assert on[1]["content"] == "[工具] Bash command=ls\n[结果] a.txt"
    assert len(off) == 1 and st["no_reply"] == 1


def test_a_tool_call_without_result_says_so():
    rows = [user("跑"), asst_blocks([tool_use("t1", "Bash", {"command": "ls"})]), user("下一问")]
    on, _ = zm.history_from_lines(rows, with_tools=True)
    assert on[1]["content"] == "[工具] Bash command=ls\n[结果] （没有拿到结果）"


def test_tools_addon_switch_reads_a_boolean_only(monkeypatch):
    import src.app_state as st

    for v, want in ((False, False), (True, True), ("off", True), (None, True)):
        monkeypatch.setattr(st, "cfg_read", lambda v=v: {"zcode_migrate_tools": v})
        assert zm.tools_enabled() is want, v

    def _boom():
        raise RuntimeError("读不出来")

    monkeypatch.setattr(st, "cfg_read", _boom)
    assert zm.tools_enabled() is True, "读不出来当开着"


# ---------------------------------------------------------------- 预算

def _turns(n, start_ts=None):
    """n 轮「问 / 答」，每条正文是一个汉字加一个数字（1 个 token）；给了起点就带上时刻。"""
    out = []
    for i in range(n):
        u = {"role": "user", "content": "问%d" % i}
        if start_ts is not None:
            u["timestamp"] = start_ts + i * 10000
        out += [u, {"role": "assistant", "content": "答%d" % i}]
    return out


def _big_turns(n, start_ts=None):
    """n 轮像样的对话：用户一条（首行是「问N」，下面还有正文）21 个 token、回复一条 30 个 token
    （估算字符 61 / 90）。给了起点就给用户那条带上时刻。"""
    out = []
    for i in range(n):
        u = {"role": "user", "content": "问%d\n" % i + "a" * 57}
        if start_ts is not None:
            u["timestamp"] = start_ts + i * 10000
        out += [u, {"role": "assistant", "content": "答%d" % i + "b" * 87}]
    return out


def test_estimate_tokens_weighs_cjk_like_the_base_does():
    """与 ZCode 源码同一估算法（apps/zcode-cli/packages/core/src/context/utils.ts 的 estimateTokens）：
    中文字符按两个、其余按一个，再除以 3。按「字符数 / 3」估，中文为主的会话要偏低两三成——冒烟
    样本上实测约 1.23 倍。"""
    assert zm.estimate_tokens("a" * 300) == 100
    assert zm.estimate_tokens("中" * 150) == 100, "150 个汉字：按字符数 / 3 只给 50"
    assert zm.estimate_tokens("中文abc") == 3          # 2×2 + 3 = 7 → 3
    assert zm.estimate_tokens("") == 0 and zm.estimate_tokens(None) == 0


def test_budget_drops_oldest_first_and_puts_the_summary_into_the_first_kept_turn():
    msgs = _big_turns(5, start_ts=1000)                      # 每轮 51 token
    keep, st = zm.apply_budget(msgs, 200, summary="早期摘要")     # 说明 18 token：之外只放得下后三轮
    assert st == {"dropped_turns": 2, "turns": 3, "kept_from": 1000 + 2 * 10000}, "保留段从「问2」起"
    assert [m["content"] for m in keep] == [
        "更早的对话摘要：\n早期摘要\n\n（更早的 2 轮对话没有带过来）\n\n问2\n" + "a" * 57,
        "答2" + "b" * 87, "问3\n" + "a" * 57, "答3" + "b" * 87, "问4\n" + "a" * 57, "答4" + "b" * 87]
    assert msgs[0]["content"] == "问0\n" + "a" * 57, "不改调用方手里的列表"
    assert keep[0]["timestamp"] == 1000 + 2 * 10000, "用户原话自己的时刻留着"


def test_budget_that_fits_keeps_every_turn_and_still_leads_with_the_summary():
    """压缩摘要不管丢没丢轮都放在最前面：原生导入也总是带着它，它是更早那一段唯一的概括。"""
    msgs = [{"role": "user", "content": "问"}, {"role": "assistant", "content": "答"}]
    keep, st = zm.apply_budget(msgs, 10 ** 6, summary="摘要")
    assert st == {"dropped_turns": 0, "turns": 1, "kept_from": 0}, "没丢轮：没有划界"
    assert [m["content"] for m in keep] == ["更早的对话摘要：\n摘要\n\n问", "答"]
    assert msgs[0]["content"] == "问"
    keep, st = zm.apply_budget(msgs, 10 ** 6)
    assert keep == msgs and st == {"dropped_turns": 0, "turns": 1, "kept_from": 0}, "没有摘要、不用丢：原样"


def test_budget_nothing_fits_leaves_one_explaining_line():
    msgs = [{"role": "user", "content": "很长" * 500}, {"role": "assistant", "content": "也很长" * 500}]
    keep, st = zm.apply_budget(msgs, 1, summary="摘要正文")
    assert len(keep) == 1 and keep[0]["role"] == "user"
    assert keep[0]["content"] == "更早的对话摘要：\n摘要正文\n\n（更早的 1 轮对话太长，没能带过来）"
    assert st == {"dropped_turns": 1, "turns": 0, "kept_from": zm.ALL_BEFORE}, "全部轮次都还在旧转写里"
    assert zm.apply_budget([], 100)[0] == [], "没有消息：空的"
    # 保留段首条自己没有时刻：划不了界（0），被丢的那段界面只能不并进来
    keep, st = zm.apply_budget([{"role": "user", "content": "问" * 9000}, {"role": "user", "content": "问2"},
                                {"role": "assistant", "content": "答2"}], 100)
    assert st["dropped_turns"] == 1 and st["kept_from"] == 0, "丢了一轮，但保留段首条没时刻"
    assert keep[0]["content"].endswith("\n\n问2")


def test_budget_gives_a_cheap_digest_when_there_is_no_compact_summary():
    """没有压缩摘要、又丢了轮：模型这一侧不能只剩一句「更早的 N 轮没有带过来」——列出每轮用户说的
    第一行。有压缩摘要时不另列（摘要概括的就是被丢的那一段）。"""
    keep, st = zm.apply_budget(_big_turns(5), 200)
    assert st["dropped_turns"] == 2 and st["turns"] == 3
    assert keep[0]["content"] == (
        "更早的对话摘要：\n（下面是更早的对话里每一轮用户说的话的第一行，回复与细节没有带）\n"
        "· 问0\n· 问1\n\n（更早的 2 轮对话没有带过来）\n\n问2\n" + "a" * 57)
    assert keep[1]["content"] == "答2" + "b" * 87 and keep[-1]["content"] == "答4" + "b" * 87
    with_summary, st2 = zm.apply_budget(_big_turns(5), 200, summary="压缩摘要")
    assert st2["dropped_turns"] == 2
    assert "· 问0" not in with_summary[0]["content"] and with_summary[0]["content"].startswith(
        "更早的对话摘要：\n压缩摘要\n\n（更早的 2 轮对话没有带过来）")
    # 一轮都放不下、又没有摘要：那一条说明里也带着这份清单
    one, _ = zm.apply_budget([{"role": "user", "content": "长" * 9000, "timestamp": 5},
                              {"role": "assistant", "content": "答"}], 1)
    assert one[0]["content"].startswith("更早的对话摘要：\n（下面是更早的对话里")
    assert one[0]["content"].endswith("（更早的 1 轮对话太长，没能带过来）") and "· 长" in one[0]["content"]


def test_digest_only_lists_the_recent_turns_within_a_cap():
    """清单随丢的轮数长，但只列最近的那几轮、总长封顶——否则每丢一轮它长的比省下的还多。"""
    keep, st = zm.apply_budget(_big_turns(200), 330)
    assert st["dropped_turns"] == 198 and st["turns"] == 2
    digest = keep[0]["content"].split("\n\n")[0]
    assert digest.count("\n· ") == zm.DIGEST_TURNS, "只要最近的那几轮"
    assert "· 问197" in digest and "· 问138" in digest and "· 问0" not in digest and "· 问137" not in digest
    long_turns = [{"role": "user", "content": "第%d轮 " % i + "很长的话" * 60} for i in range(100)]
    keep, _ = zm.apply_budget(long_turns, 1)
    body = "\n".join(l for l in keep[0]["content"].split("\n") if l.startswith("· "))
    assert 0 < len(body) <= zm.DIGEST_CHARS, "总长封顶：%d" % len(body)
    assert all(len(l) <= 2 + zm.DIGEST_LINE_CHARS for l in body.split("\n")), "每轮只取第一行、截到上限"


def test_budget_is_half_the_window_minus_the_base_overhead():
    """名额 = min(15 万, 窗口的一半 − 基座每次请求的固定开销)。固定开销（指令文件 + 工具定义，实测
    约 2.4 万）是从窗口里出的：256K 窗口给到 13 万「估算」时，加上它第一次请求就在窗口的七成以上。"""
    assert zm.budget_tokens(0) == zm.BUDGET_TOKENS
    assert zm.budget_tokens(100000) == 20000
    assert zm.budget_tokens(262144) == 262144 // 2 - zm.BASE_OVERHEAD_TOKENS
    assert zm.budget_tokens(10 ** 9) == zm.BUDGET_TOKENS
    assert zm.budget_tokens("坏值") == zm.BUDGET_TOKENS
    assert zm.budget_tokens(50000) == 1, "再小也留 1 个 token"


def test_strip_lead_removes_the_leading_note_that_matches_the_count():
    lead = "更早的对话摘要：\n（下面是…）\n· 问0\n\n（更早的 2 轮对话没有带过来）\n\n"
    assert zm.strip_lead(lead + "问2\n接着说的话", 2) == "问2\n接着说的话"
    assert zm.strip_lead("（更早的 3 轮对话太长，没能带过来）", 3) == ""
    assert zm.strip_lead(lead + "问2", 3) == lead + "问2", "行里的轮数对不上：不是这一段说明，原样"
    assert zm.strip_lead("更早的对话摘要：\n摘要正文\n\n问2", 2) == "更早的对话摘要：\n摘要正文\n\n问2", "没有那一行"
    assert zm.strip_lead("问2\n\n（更早的 2 轮对话没有带过来）", 2) == "问2\n\n（更早的 2 轮对话没有带过来）", \
        "不以说明开头"
    assert zm.strip_lead(lead + "问2\n\n（更早的 2 轮对话没有带过来）\n用户原话里抄了这一行", 2) == (
        "问2\n\n（更早的 2 轮对话没有带过来）\n用户原话里抄了这一行"), "只认第一处：后面的是用户原话"
    assert zm.strip_lead(lead + "问2", 0) == lead + "问2", "没丢轮：不剥"
    assert zm.strip_lead(None, 2) == ""


# ---------------------------------------------------------------- 压缩摘要

def test_compact_summary_is_not_a_turn_and_is_kept_for_the_budget():
    rows = [user("很早的问题"), asst("很早的答"),
            J({"type": "user", "timestamp": "2026-01-01T10:05:00Z", "isCompactSummary": True,
               "message": {"content": "之前的对话概括：做了一半"}}),
            user("压缩后的新问题"), asst("新答")]
    msgs, st = zm.history_from_lines(rows)
    assert [m["content"] for m in msgs if m["role"] == "user"] == ["很早的问题", "压缩后的新问题"]
    assert st["summary"] == "之前的对话概括：做了一半" and st["turns"] == 2


# ---------------------------------------------------------------- 时刻容错

def test_timestamp_accepts_seconds_milliseconds_and_iso():
    assert zm._ts_ms(1790000000) == 1790000000000
    assert zm._ts_ms(1790000000123) == 1790000000123
    assert zm._ts_ms("1790000000") == 1790000000000
    assert zm._ts_ms("2026-01-01T10:00:00.123Z") == _ms("2026-01-01T10:00:00Z") + 123
    assert zm._ts_ms("") is None and zm._ts_ms(None) is None and zm._ts_ms(True) is None
    assert zm._ts_ms("不是时刻") is None and zm._ts_ms(5) is None


# ---------------------------------------------------------------- 文件 → importedHistory

def _write(path, rows):
    with io.open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(r + "\n")


def _projects(tmp_path):
    proj = tmp_path / "projects" / "p"
    proj.mkdir(parents=True)
    return proj


def test_build_import_only_carries_the_keys_the_protocol_schema_accepts(tmp_path):
    proj = _projects(tmp_path)
    _write(str(proj / "old-1.jsonl"), ["这不是 json", "", user("标题里有\n换行  和   空格"), asst("答")])
    imp, st = zm.build_import(["old-1", "no-such-file"], title="  我的\n  标题  ",
                              projects_dir=str(tmp_path / "projects"))
    assert set(imp) == {"source", "title", "createdAt", "updatedAt", "messages"}
    assert imp["source"] == "claudeCode" and imp["title"] == "我的 标题"
    assert imp["createdAt"] == _ms("2026-01-01T10:00:00Z")
    assert imp["updatedAt"] == _ms("2026-01-01T10:00:05Z")
    assert set(imp["messages"][0]) == {"role", "content", "timestamp"}
    assert st["turns"] == 1 and st["dropped_turns"] == 0


def test_build_import_without_a_single_user_message_is_none(tmp_path):
    proj = _projects(tmp_path)
    _write(str(proj / "only-tools.jsonl"), [
        user_result_row("t1", "x"), user("都是机器注入", isMeta=True)])
    imp, st = zm.build_import(["only-tools"], projects_dir=str(tmp_path / "projects"))
    assert imp is None and st["turns"] == 0
    assert zm.build_import(["nobody-home"], projects_dir=str(tmp_path / "projects"))[0] is None


def test_build_import_reads_the_lineage_oldest_first_and_skips_empty_files(tmp_path):
    proj = _projects(tmp_path)
    _write(str(proj / "gen2.jsonl"), [user("第二代的问题", "2026-01-02T10:00:00Z"), asst("答二", "2026-01-02T10:00:05Z")])
    _write(str(proj / "gen1.jsonl"), [user("第一代的问题"), asst("答一")])
    io.open(str(proj / "empty.jsonl"), "w", encoding="utf-8").close()       # 读得了、没聊过：不算失败
    imp, st = zm.build_import(["gen1", "empty", "gen2"], projects_dir=str(tmp_path / "projects"))
    assert [m["content"] for m in imp["messages"]] == ["第一代的问题", "答一", "第二代的问题", "答二"]
    assert imp["createdAt"] == _ms("2026-01-01T10:00:00Z") and imp["updatedAt"] == _ms("2026-01-02T10:00:05Z")
    assert st["dropped_turns"] == 0 and st["kept_from"] == 0


def test_build_import_raises_when_a_transcript_cannot_be_read(tmp_path, monkeypatch):
    """转写在、读不出来（打不开、读到一半出错）与「转写不在了 / 没聊过」是两回事：前者历史本可以
    带，抛 TranscriptUnreadable 让调用方按「带不成」办；后者返回 None。"""
    proj = _projects(tmp_path)
    _write(str(proj / "gen1.jsonl"), [user("第一代的问题"), asst("答一")])
    (proj / "locked.jsonl").mkdir()                  # 文件的位置是个目录：open 抛 OSError
    with pytest.raises(zm.TranscriptUnreadable) as e:
        zm.build_import(["gen1", "locked"], projects_dir=str(tmp_path / "projects"))
    assert str(e.value.path).endswith("locked.jsonl")
    # 血统链上只认得出来这一份读不了，也是读不了（不是「没有可带的」）
    with pytest.raises(zm.TranscriptUnreadable):
        zm.build_import(["locked"], projects_dir=str(tmp_path / "projects"))

    def _halfway(*_a, **_k):
        raise OSError(22, "读到一半卷没了")

    monkeypatch.setattr(zm, "history_from_lines", _halfway)
    with pytest.raises(zm.TranscriptUnreadable) as e:
        zm.build_import(["gen1"], projects_dir=str(tmp_path / "projects"))
    assert str(e.value.path).endswith("gen1.jsonl")
    monkeypatch.undo()
    # 对照：文件不在、文件是空的 → 没有可带的，不抛
    (proj / "locked.jsonl").rmdir()
    assert zm.build_import(["gone"], projects_dir=str(tmp_path / "projects"))[0] is None
    io.open(str(proj / "locked.jsonl"), "w", encoding="utf-8").close()
    assert zm.build_import(["locked"], projects_dir=str(tmp_path / "projects"))[0] is None


def test_build_import_records_where_the_kept_part_starts(tmp_path):
    proj = _projects(tmp_path)
    rows = []
    for i in range(6):
        rows += [user("第%d问 " % i + "很长的问题" * 40, "2026-01-01T10:%02d:00Z" % i),
                 asst("答%d " % i + "很长的回答" * 40, "2026-01-01T10:%02d:05Z" % i)]
    _write(str(proj / "old.jsonl"), rows)
    imp, st = zm.build_import(["old"], window=0, projects_dir=str(tmp_path / "projects"))
    assert st["dropped_turns"] == 0 and st["kept_from"] == 0
    imp, st = zm.build_import(["old"], window=62400, projects_dir=str(tmp_path / "projects"))   # 名额 1200
    assert st["dropped_turns"] == 2 and st["turns"] == 4
    assert st["kept_from"] == _ms("2026-01-01T10:02:00Z"), "保留段第一条用户消息的时刻"
    assert imp["createdAt"] == st["kept_from"]
    assert imp["messages"][0]["content"].endswith("\n\n第2问 " + "很长的问题" * 40)


def test_build_import_leaves_out_the_renew_injection_when_the_older_transcript_is_there(tmp_path):
    """超窗续命注入（bridges 的 RENEW_NOTE_PREFIX 起头）带着上一代的对话主干：上一代的转写还在时
    原样带着上一代，它就是纯重复；上一代不在时它是唯一的线索，照留。"""
    from src.harness.bridges import RENEW_NOTE_PREFIX
    proj = _projects(tmp_path)
    _write(str(proj / "gen1.jsonl"), [user("第一代的问题", "2026-01-01T10:00:00Z"),
                                      asst("答一", "2026-01-01T10:00:05Z")])
    _write(str(proj / "gen2.jsonl"), [
        user(RENEW_NOTE_PREFIX + "，自动重开。以下是此前对话历史记录：\n\n用户：第一代的问题\n助手：答一",
             "2026-01-02T10:00:00Z"),
        asst("好的，我了解了之前的上下文", "2026-01-02T10:00:05Z"),
        user("第二代的问题", "2026-01-02T10:01:00Z"), asst("答二", "2026-01-02T10:01:05Z")])
    root = str(tmp_path / "projects")
    imp, _ = zm.build_import(["gen1", "gen2"], projects_dir=root)
    assert [m["content"] for m in imp["messages"]] == ["第一代的问题", "答一", "第二代的问题", "答二"], \
        "注入不带；对它的那句应答（不是对人说的）也不带"
    imp, _ = zm.build_import(["gen2"], projects_dir=root)            # 第一代找不到了
    assert imp["messages"][0]["content"].startswith(RENEW_NOTE_PREFIX)
    assert [m["content"] for m in imp["messages"][1:]] == [
        "好的，我了解了之前的上下文", "第二代的问题", "答二"]
    msgs, _ = zm.history_from_lines([user(RENEW_NOTE_PREFIX + "，自动重开。…"), asst("答")])
    assert [m["content"] for m in msgs] == [RENEW_NOTE_PREFIX + "，自动重开。…", "答"], "默认照留"


def test_build_import_never_opens_the_transcript_for_writing(tmp_path):
    p = _projects(tmp_path) / "old.jsonl"
    _write(str(p), [user("问题"), asst("答")])
    before = hashlib.sha256(p.read_bytes()).hexdigest()
    assert before != hashlib.sha256(b"something else").hexdigest(), "比对函数自己先证明分得清"
    zm.build_import(["old"], window=0, projects_dir=str(tmp_path / "projects"))
    assert hashlib.sha256(p.read_bytes()).hexdigest() == before
    assert [x.name for x in p.parent.iterdir()] == ["old.jsonl"], "旁边没有多出备份或临时文件"


def test_claude_paths_only_looks_for_plain_session_ids(tmp_path):
    """会话号是从档案里读出来、拼进通配模式的：带 * 或路径分隔符的不去找，免得匹配到别的转写。"""
    proj = _projects(tmp_path)
    _write(str(proj / "a-1.jsonl"), [user("问")])
    _write(str(proj / "a-2.jsonl"), [user("问")])
    root = str(tmp_path / "projects")
    found = zm.claude_paths(["a-1"], projects_dir=root)
    assert [os.path.basename(x) for x in found] == ["a-1.jsonl"]
    assert zm.claude_paths(["a-*", "../a-1", "a-1/../a-2", "a 1", "", None, "a-1/" + "x" * 70],
                           projects_dir=root) == [], "只认字母数字加连字符、不超过 64 个"
    assert zm.claude_paths([" a-2 "], projects_dir=root), "两头的空白不算"


# ---------------------------------------------------------------- 基座会话库里已有的几轮 → 导入消息

def _store_msgs():
    """zcode_store.messages() 的结果长这样：这里手搭一份（两轮，第二轮带工具调用）。"""
    def _m(mid, role, at, parts, imported=False, policy=None, time=None):
        return {"id": mid, "role": role, "time_created": at, "time": time or {"created": at},
                "parts": parts, "imported": imported, "policy": policy or role}
    return [
        _m("i0", "user", 900, [{"type": "text", "text": "更早的导入消息"}], imported=True),
        _m("u0", "user", 1000, [{"type": "text", "text": "看看目录"}]),
        _m("r0", "assistant", 1500, [{"type": "reasoning", "text": "想一想"},
                                      {"type": "text", "text": "我列一下"},
                                      {"type": "tool", "callID": "c1", "tool": "Bash",
                                       "state": {"status": "completed", "input": {"command": "ls"},
                                                 "output": "a.txt\nb.txt", "time": {"start": 1600}}}],
           policy="assistant", time={"created": 1500, "completed": 1700}),
        _m("t0", "assistant", 1600, [{"type": "timeline", "timelineType": "model_changed",
                                      "time": {"start": 1600}}], policy="timeline"),
        _m("n0", "user", 1650, [{"type": "text", "text": "<system-reminder>提醒</system-reminder>"}],
           policy="other"),
        _m("u1", "user", 2000, [{"type": "text", "text": "再读一下 a.txt"}]),
        _m("r1", "assistant", 2500, [{"type": "text", "text": "读完了"},
                                      {"type": "tool", "callID": "c2", "tool": "Read",
                                       "state": {"status": "error", "input": {"file_path": "a.txt"},
                                                 "output": None, "time": {"start": 2550}}}],
           policy="assistant", time={"created": 2500, "completed": 2700}),
    ]


def test_store_rounds_turns_the_base_session_into_import_messages():
    msgs = zm.store_rounds(_store_msgs())
    assert [(m["role"], m["content"], m.get("timestamp")) for m in msgs] == [
        ("user", "看看目录", 1000),
        ("assistant", "我列一下\n\n[工具] Bash command=ls\n[结果] a.txt\nb.txt", 1700),
        ("user", "再读一下 a.txt", 2000),
        ("assistant", "读完了\n\n[工具] Read file_path=a.txt\n[结果] （出错）", 2700)]
    plain = zm.store_rounds(_store_msgs(), with_tools=False)
    assert [m["content"] for m in plain] == ["看看目录", "我列一下", "再读一下 a.txt", "读完了"]
    assert zm.store_rounds([]) == [] and zm.store_rounds(None) == []


def test_build_import_appends_the_store_rounds_after_the_transcript(tmp_path):
    proj = _projects(tmp_path)
    _write(str(proj / "old.jsonl"), [user("旧转写的问题", "2026-01-01T10:00:00Z"),
                                     asst("旧转写的答", "2026-01-01T10:00:05Z")])
    imp, st = zm.build_import(["old"], projects_dir=str(tmp_path / "projects"), store_msgs=_store_msgs())
    assert [m["content"] for m in imp["messages"]] == [
        "旧转写的问题", "旧转写的答", "看看目录", "我列一下\n\n[工具] Bash command=ls\n[结果] a.txt\nb.txt",
        "再读一下 a.txt", "读完了\n\n[工具] Read file_path=a.txt\n[结果] （出错）"]
    assert st["turns"] == 3 and imp["updatedAt"] == 2700 and imp["createdAt"] == _ms("2026-01-01T10:00:00Z")
    assert imp["messages"][-1]["timestamp"] == 2700, "基座会话里那几轮的时刻是它们自己的"


# ---------------------------------------------------------------- 备份

def test_backup_and_lineage_of_round_trip():
    sid = "sess_backup_me"
    p = zm.backup("harness-1", "before", meta={"sid": "harness-1", "session_id": "old-uuid"})
    assert os.path.isfile(p) and os.path.basename(p) == zm.BACKUP_NAME
    assert os.path.dirname(p) == os.path.dirname(hx_consts._META_FILE), "备份跟档案放在一起"
    zm.backup("harness-1", "after", old_session_id="old-uuid", session_id=sid, turns=3)
    zm.backup("harness-1", "after", old_session_id="old-uuid", session_id=sid, turns=3)   # 重复也不重复计
    assert zm.lineage_of(sid) == ["old-uuid"]
    assert zm.lineage_of("sess_never_migrated") == []
    recs = [json.loads(x) for x in io.open(p, encoding="utf-8") if "sess_backup_me" in x]
    assert recs[0]["phase"] == "after" and recs[0]["old_session_id"] == "old-uuid" and recs[0]["turns"] == 3


def test_backup_raises_when_it_cannot_write(tmp_path, monkeypatch):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")            # 档案「目录」其实是个文件：建不出来
    monkeypatch.setattr(hx_consts, "_META_FILE", str(blocker / "claude_harness.json"))
    with pytest.raises(OSError):
        zm.backup("harness-1", "before", meta={})
    assert zm.lineage_of("sess_x") == [], "备份读不了不当成迁过"


def test_backup_lines_survive_many_sessions_migrating_at_once(tmp_path, monkeypatch):
    """两条旧会话同时首次打开就同时迁移：追加写串在一把锁里，谁的那一行都是完整的一行。"""
    monkeypatch.setattr(hx_consts, "_META_FILE", str(tmp_path / "claude_harness.json"))
    assert isinstance(zm._backup_lock, type(threading.Lock()))

    def _one(k):
        for i in range(25):
            zm.backup("harness-%d" % k, "before", meta={"sid": "harness-%d" % k, "n": i, "pad": "x" * 400})

    threads = [threading.Thread(target=_one, args=(k,)) for k in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    lines = [x for x in io.open(zm.backup("harness-9", "before", meta={}), encoding="utf-8").read().
             splitlines() if x.strip()]
    recs = [json.loads(x) for x in lines]                       # 有一行交错就解析不了
    mine = [r for r in recs if r["sid"].startswith("harness-") and r["sid"] != "harness-9"]
    assert sorted((r["sid"], r["meta"]["n"]) for r in mine) == sorted(
        ("harness-%d" % k, i) for k in range(8) for i in range(25)), "一行不少"


def test_recovery_of_brings_back_the_whole_lineage_dropped_and_cut(tmp_path, monkeypatch):
    """注册表条目丢了、按会话库找回：迁移前的整条档案、迁移时刻、丢了几轮、保留段从哪起、血统链
    （迁移前档案里的那几代 + 直接前代，去重保序）都从备份带回来。"""
    monkeypatch.setattr(hx_consts, "_META_FILE", str(tmp_path / "claude_harness.json"))
    assert zm.recovery_of("harness-none", "sess_x") == {}, "没记过"
    zm.backup("h-1", "before", meta={"sid": "h-1", "session_id": "gen-c", "model": "m", "conn": "方案甲",
                                     "lineage": ["gen-a", "gen-b"]})
    zm.backup("h-1", "after", old_session_id="gen-c", session_id="sess_ok", turns=3, dropped_turns=7,
              kept_from=123456, at=99)
    zm.backup("h-1", "before", meta={"sid": "h-1", "session_id": "sess_ok"})     # 之后又试过一次、没成
    zm.backup("h-1", "after", old_session_id="sess_ok", session_id="sess_retry", turns=0)
    rec = zm.recovery_of("h-1", "sess_ok")
    assert rec["meta"]["model"] == "m" and rec["meta"]["conn"] == "方案甲"
    assert rec["migrated_at"] == 99 and rec["dropped_turns"] == 7 and rec["kept_from"] == 123456
    assert rec["lineage"] == ["gen-a", "gen-b", "gen-c"]
    # 补迁移的形状：迁移前档案里血统链已经混着一个基座会话号，当前会话号也是基座的
    zm.backup("h-2", "before", meta={"sid": "h-2", "session_id": "sess_empty", "lineage": ["gen-a", "gen-b"]})
    zm.backup("h-2", "after", old_session_id="sess_empty", session_id="sess_full", turns=0)
    rec = zm.recovery_of("h-2", "sess_full")
    assert rec["lineage"] == ["gen-a", "gen-b", "sess_empty"]
    zm.backup("h-3", "before", meta={"sid": "h-3", "session_id": "gen-z", "lineage": ["gen-a", "gen-z"]})
    zm.backup("h-3", "after", old_session_id="gen-z", session_id="sess_3", turns=1, dropped_turns="坏",
              kept_from=None)
    rec = zm.recovery_of("h-3", "sess_3")
    assert rec["lineage"] == ["gen-a", "gen-z"], "重复的那一代不列两遍"
    assert rec["dropped_turns"] == 0 and rec["kept_from"] == 0, "备份里写坏了的当 0"


def test_history_from_lines_ignores_junk():
    msgs, _ = zm.history_from_lines(["", "   ", "not json", "[1, 2]", '{"type":"queue","x":1}'])
    assert msgs == []
