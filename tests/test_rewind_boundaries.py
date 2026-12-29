# -*- coding: utf-8 -*-
"""回滚边界双格式回归（a462）。

实锤背景：现行 Claude CLI 的转写不再写 {"type":"result"} 行（实测本机
30 份转写全为 0），而三个 _rewind_* 函数全靠它找回合边界——「回滚到此处」
自 v2.28 上线以来必然报「锚点所在回合没有完整收尾」。

修复后边界双格式兼容：旧 = result 行；新 = 真实人类消息行（user 型、
非 isMeta、content 无 tool_result）。本测试用两种合成转写直打生产函数，
不依赖真实 ~/.claude 目录。
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import routes as R  # noqa: E402


def _mk(lines):
    """合成转写文件并 monkeypatch 路径解析。返回 (path, cleanup)。"""
    d = tempfile.mkdtemp(prefix="rw_test_")
    proj = os.path.join(d, "proj")
    os.makedirs(proj)
    p = os.path.join(proj, "SID.jsonl")
    with open(p, "w", encoding="utf-8") as f:
        for o in lines:
            # CLI 转写是紧凑 JSON（无空格分隔符）——生产代码的子串预门
            # （'"type":"user"'）按它设计，测试数据必须同形态
            f.write(json.dumps(o, ensure_ascii=False,
                               separators=(",", ":")) + "\n")
    orig = R._jsonl_path_for
    R._jsonl_path_for = lambda sid: p if sid == "SID" else orig(sid)
    return p, lambda: (R.__setattr__("_jsonl_path_for", orig),
                       __import__("shutil").rmtree(d, ignore_errors=True))


def _asst(text, ts, extra=None):
    o = {"type": "assistant", "timestamp": ts,
         "message": {"content": [{"type": "text", "text": text}]}}
    if extra:
        o.update(extra)
    return o


def _human(text, ts, meta=False):
    return {"type": "user", "timestamp": ts, "isMeta": meta,
            "message": {"content": text}}


def _toolres(ts):
    return {"type": "user", "timestamp": ts,
            "message": {"content": [{"type": "tool_result",
                                     "tool_use_id": "t1", "content": "ok"}]}}


def _result(ts):
    return {"type": "result", "timestamp": ts, "result": "done"}


def _kept_texts(path):
    out = []
    for ln in open(path, encoding="utf-8"):
        o = json.loads(ln)
        c = (o.get("message") or {}).get("content")
        if o.get("type") == "assistant":
            out.append(c[0]["text"] if isinstance(c, list) else c)
        elif o.get("type") == "user" and isinstance(c, str):
            out.append("U:" + c)
        elif o.get("type") == "result":
            out.append("<result>")
    return out


NEW_FMT = [
    _human("第一问", "2026-01-01T10:00:00"),
    _asst("第一答开头", "2026-01-01T10:00:05"),
    _toolres("2026-01-01T10:00:10"),
    _asst("第一答收尾", "2026-01-01T10:00:20"),
    _human("第二问", "2026-01-01T10:01:00"),
    _asst("第二答", "2026-01-01T10:01:05"),
    _toolres("2026-01-01T10:01:10"),
    _asst("第二答收尾", "2026-01-01T10:01:20"),
    _human("第三问", "2026-01-01T10:02:00"),
    _asst("第三答", "2026-01-01T10:02:05"),
    _human("[Image: xxx]", "2026-01-01T10:02:06", meta=True),   # isMeta 注入
    _asst("第三答收尾", "2026-01-01T10:02:20"),
]

OLD_FMT = [
    _human("第一问", "2026-01-01T10:00:00"),
    _asst("第一答", "2026-01-01T10:00:05"),
    _result("2026-01-01T10:00:20"),
    _human("第二问", "2026-01-01T10:01:00"),
    _asst("第二答", "2026-01-01T10:01:05"),
    _result("2026-01-01T10:01:20"),
]


def test_anchor_new_format():
    """新格式：锚点=第二答 → 截到第三问之前（isMeta 行不当边界）。"""
    p, cleanup = _mk(NEW_FMT)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "第二答")
        assert ok, msg
        kept = _kept_texts(p)
        assert kept == ["U:第一问", "第一答开头", "第一答收尾",
                        "U:第二问", "第二答", "第二答收尾"], kept
    finally:
        cleanup()


def test_anchor_old_format_unchanged():
    """旧格式行为保持：锚点=第一答 → 保留到其 result（含）。"""
    p, cleanup = _mk(OLD_FMT)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "第一答")
        assert ok, msg
        assert _kept_texts(p) == ["U:第一问", "第一答", "<result>"]
    finally:
        cleanup()


def test_anchor_tail_is_noop():
    """锚点在最后一回合且其后无内容 → 明确报没有可回退（不再是误报
    「没有完整收尾」）。"""
    p, cleanup = _mk(NEW_FMT)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "第三答收尾")
        assert not ok and "没有可回退" in msg, (ok, msg)
    finally:
        cleanup()


def test_turns_new_format():
    """新格式回退 1 回合：删掉最后一段（第三问起）。"""
    p, cleanup = _mk(NEW_FMT)
    try:
        ok, msg = R._rewind_jsonl("SID", 1)
        assert ok, msg
        assert _kept_texts(p)[-1] == "第二答收尾"
    finally:
        cleanup()


def test_turns_new_format_single_turn():
    """单回合转写（本机实测形态）不可整段回退。"""
    p, cleanup = _mk([_human("唯一一问", "2026-01-01T10:00:00"),
                      _asst("唯一一答", "2026-01-01T10:00:05")])
    try:
        ok, msg = R._rewind_jsonl("SID", 1)
        assert not ok, (ok, msg)
    finally:
        cleanup()


def test_turn_start_predicate():
    """边界判据：真人类消息 ✓；tool_result ✗；isMeta ✗；assistant ✗。"""
    def J(o):
        return json.dumps(o, ensure_ascii=False, separators=(",", ":"))
    assert R._is_turn_start(J(_human("hi", "t")))
    assert R._is_turn_start(J(
        {"type": "user", "timestamp": "t",
         "message": {"content": [{"type": "text", "text": "hi"},
                                 {"type": "image", "source": "x"}]}}))
    assert not R._is_turn_start(J(_toolres("t")))
    assert not R._is_turn_start(J(_human("m", "t", meta=True)))
    assert not R._is_turn_start(J(_asst("a", "t")))
    assert not R._is_turn_start(J(_result("t")))
    # 内容文本里包含 "type":"user" 字面量不得误判（子串预门 + parse 双验）
    assert not R._is_turn_start(J(_asst('说着 "type":"user" 的例子', "t")))


def _assert_rejected(ok, msg):
    """拿一条已知该报的坏锚点证明判据会报（空结果自检）。"""
    assert not ok and "不在会话记录里" in msg, (ok, msg)


def _iso_ms_of(s):
    return R._iso_ms(s)


def test_anchor_b_semantics_keeps_clicked_turn():
    """B 语义：点中间回复——保留被点回复及其回合，只删它之后的回合；
    点最新回复——没有可回退的内容。"""
    p, cleanup = _mk(NEW_FMT)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "第一答")
        assert ok, msg
        assert _kept_texts(p) == ["U:第一问", "第一答开头", "第一答收尾"], _kept_texts(p)
        ok2, msg2 = R._rewind_jsonl_anchor("SID", "第一答收尾")
        assert not ok2 and "没有可回退" in msg2, (ok2, msg2)
        # 自检：判据对不存在的锚点会报
        _assert_rejected(*R._rewind_jsonl_anchor("SID", "不存在的回复"))
    finally:
        cleanup()


def test_anchor_ts_picks_nearest_same_prefix():
    """同前缀重复回复：带 ts（ISO 或毫秒）就近取那一条，不带时取最靠后的；
    同刻（与两条 timestamp 的差值相等）取最靠前的。"""
    rows = [
        _human("一", "2026-01-01T10:00:00"),
        _asst("同样的开头后面不同甲", "2026-01-01T10:00:05"),
        _human("二", "2026-01-01T10:01:00"),
        _asst("第二答", "2026-01-01T10:01:05"),
        _human("三", "2026-01-01T10:02:00"),
        _asst("同样的开头后面不同乙", "2026-01-01T10:02:05"),
        _human("四", "2026-01-01T10:03:00"),
        _asst("第四答", "2026-01-01T10:04:05"),
    ]
    p, cleanup = _mk(rows)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "同样的开头", "2026-01-01T10:00:05")
        assert ok, msg
        assert _kept_texts(p) == ["U:一", "同样的开头后面不同甲"], _kept_texts(p)
    finally:
        cleanup()
    p, cleanup = _mk(rows)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "同样的开头", _iso_ms_of("2026-01-01T10:02:05"))
        assert ok, msg
        assert _kept_texts(p) == ["U:一", "同样的开头后面不同甲", "U:二", "第二答", "U:三", "同样的开头后面不同乙"], _kept_texts(p)
        # 不改盘的自检：带着一个对不上任何行的 ts 时不存在锚点照样报
        _assert_rejected(*R._rewind_jsonl_anchor("SID", "没有这条回复", 1))
    finally:
        cleanup()
    # 同刻（与两条 timestamp 的差值相等）：取最靠前那条——点靠前那条不会错锚到后面
    p, cleanup = _mk(rows)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "同样的开头", "2026-01-01T10:01:05")
        assert ok, msg
        assert _kept_texts(p) == ["U:一", "同样的开头后面不同甲"], _kept_texts(p)
    finally:
        cleanup()


def test_injected_user_rows_are_not_turn_boundaries():
    """注入型 user 行不当回合起点：boot 提示、system-reminder、续命注入、中断标记。
    团队通知（[团队]）与任务通知（<task-notification>）是唤醒回合的起点——实时与重建
    都各开一个带来源头的独立回合——照算边界（对照：它们必须是边界）。"""
    def J(o):
        return json.dumps(o, ensure_ascii=False, separators=(",", ":"))
    from src.harness.bridges import RENEW_NOTE_PREFIX
    for t in ("[harness] boot 重启续接", "<system-reminder>提示</system-reminder>",
              RENEW_NOTE_PREFIX + " 续命摘要",
              "[Request interrupted by user]", "Continue from where you left off."):
        assert not R._is_turn_start(J(_human(t, "t"))), t
    for t in ("真正的问题", "[团队] 审核 完成了任务", "<task-notification>好了</task-notification>"):
        assert R._is_turn_start(J(_human(t, "t"))), t
    # 转写里夹着注入行：回滚到第一回合时，注入行跟着第一回合保留，不单独成段；
    # 团队通知叫醒的回合是独立回合，回滚到第一答时要把它一起删掉
    rows = [
        _human("第一问", "2026-01-01T10:00:00"),
        _asst("第一答", "2026-01-01T10:00:05"),
        _human("[harness] boot 重启续接", "2026-01-01T10:00:10"),
        _human("[团队] 审核 完成了任务", "2026-01-01T10:00:20"),
        _asst("团队唤醒答复", "2026-01-01T10:00:30"),
        _human("第二问", "2026-01-01T10:01:00"),
        _asst("第二答", "2026-01-01T10:01:05"),
    ]
    p, cleanup = _mk(rows)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "第一答")
        assert ok, msg
        kept = _kept_texts(p)
        assert kept == ["U:第一问", "第一答", "U:[harness] boot 重启续接"], kept
    finally:
        cleanup()


def test_team_notification_wake_turn_is_removed_when_rolling_back_before_it():
    """团队通知叫醒的回合在回滚边界内：锚点在第一回合，它之后的唤醒回合整段删掉；
    锚点是它自己（最新回合）时没有可回退的内容——前端也不给它回滚按钮。"""
    rows = [
        _human("第一问", "2026-01-01T10:00:00"),
        _asst("第一答", "2026-01-01T10:00:05"),
        _human("[团队] 审核 完成了任务", "2026-01-01T10:00:20"),
        _asst("团队唤醒答复", "2026-01-01T10:00:30"),
    ]
    p, cleanup = _mk(rows)
    try:
        ok, msg = R._rewind_jsonl_anchor("SID", "团队唤醒答复")
        assert not ok and "没有可回退" in msg, (ok, msg)
        ok2, msg2 = R._rewind_jsonl_anchor("SID", "第一答")
        assert ok2, msg2
        assert _kept_texts(p) == ["U:第一问", "第一答"], _kept_texts(p)
    finally:
        cleanup()


def test_all_three_modes_report_where_the_dropped_part_begins():
    """三个回滚模式都带回滚的丢弃起点——被丢弃部分第一行（下一回合的人类消息行）的时刻，
    三个模式同一口径。重建拿它判痕迹归属：不早于它的 exit / audit 属于被回滚回合。
    旧格式（带 result 行）取 result 之后第一行的时刻，result 行本身属于保留段。"""
    p, cleanup = _mk(NEW_FMT)
    try:
        cut, real = [], []
        ok, msg = R._rewind_jsonl("SID", 1, drop_out=cut, drop_real_out=real)
        assert ok, msg
        assert cut == [_iso_ms_of("2026-01-01T10:02:00")], cut          # 第三问
        assert real == [True], "取自被丢弃部分第一行（不是回落）"
        assert _kept_texts(p)[-1] == "第二答收尾"
    finally:
        cleanup()
    p, cleanup = _mk(NEW_FMT)
    try:
        cut = []
        ok, msg = R._rewind_jsonl_ts("SID", "2026-01-01T10:02:00", cut)
        assert ok, msg
        assert cut == [_iso_ms_of("2026-01-01T10:02:00")], cut          # 第三问
        assert _kept_texts(p)[-1] == "第二答收尾"
    finally:
        cleanup()
    p, cleanup = _mk(NEW_FMT)
    try:
        cut = []
        ok, msg = R._rewind_jsonl_anchor("SID", "第二答", drop_out=cut)
        assert ok, msg
        assert cut == [_iso_ms_of("2026-01-01T10:02:00")], cut          # 第三问
        assert _kept_texts(p)[-1] == "第二答收尾"
    finally:
        cleanup()
    # 不传 drop_out 的调用方照旧（签名向后兼容）
    p, cleanup = _mk(NEW_FMT)
    try:
        ok, msg = R._rewind_jsonl("SID", 1)
        assert ok and _kept_texts(p)[-1] == "第二答收尾", (ok, msg)
    finally:
        cleanup()
    # 旧格式：保留到倒数第二个 result 行（含），起点取它之后的第一行（第二问）
    # （旧格式的 ts 模式在两回合转写上是空操作：命中第二个 result 就等于保留全部，不在这里测）
    for fn, arg in ((R._rewind_jsonl, 1), (R._rewind_jsonl_anchor, "第一答")):
        p, cleanup = _mk(OLD_FMT)
        try:
            cut = []
            ok, msg = fn("SID", arg, drop_out=cut)
            assert ok, (fn.__name__, msg)
            assert cut == [_iso_ms_of("2026-01-01T10:01:00")], (fn.__name__, cut)
            assert "<result>" in _kept_texts(p) and "第二答" not in _kept_texts(p), (fn.__name__, _kept_texts(p))
        finally:
            cleanup()


def test_drop_boundary_falls_back_when_the_dropped_part_has_no_timestamp():
    """被丢弃部分的行一个时刻都读不出：丢弃起点回落到保留段最后一条 user / assistant 行的
    时刻（再读不出是 0）——不让一行坏数据把截断判据整个关掉。"""
    no_ts = [_human("第二问", ""), _asst("第二答", ""), _result("")]
    p, cleanup = _mk(OLD_FMT[:3] + no_ts)
    try:
        cut, real = [], []
        ok, msg = R._rewind_jsonl("SID", 1, drop_out=cut, drop_real_out=real)
        assert ok, msg
        assert cut == [_iso_ms_of("2026-01-01T10:00:05")], cut          # 第一答
        assert real == [False], "回落值不是取自被丢弃部分的行"
    finally:
        cleanup()
    # 被丢弃部分的第一行读不出、第二行读得出：取读得出的那一行
    p, cleanup = _mk(OLD_FMT[:3] + [_human("第二问", ""), _asst("第二答", "2026-01-01T10:01:05"),
                                    _result("2026-01-01T10:01:20")])
    try:
        cut, real = [], []
        ok, msg = R._rewind_jsonl("SID", 1, drop_out=cut, drop_real_out=real)
        assert ok, msg
        assert cut == [_iso_ms_of("2026-01-01T10:01:05")], cut          # 第二答
        assert real == [True], "第二行读得出时刻，算取自被丢弃部分的行"
    finally:
        cleanup()
    # 保留段也一行时刻都没有：回落到 0——重建那边没有区间可判，等于这次回滚不拦痕迹
    p, cleanup = _mk([_human("第一问", ""), _asst("第一答", ""), _result(""),
                      _human("第二问", ""), _asst("第二答", ""), _result("")])
    try:
        cut, real = [], []
        ok, msg = R._rewind_jsonl("SID", 1, drop_out=cut, drop_real_out=real)
        assert ok, msg
        assert cut == [0], cut
        assert real == [False], cut
    finally:
        cleanup()


def test_harness_version_parse():
    """版本号自动解析——首个当前序列 v4.2.0-aNNN 命中、跨版本前缀不误取。
    旧序列封存不认（换序列从 a001 重新起号）。号用运行时拼，避免被 pre-commit 钩子改写。"""
    from src.harness.version import _parse_harness_version as P

    def V(n, ver="4.2.0"):
        return "v%s-a%03d" % (ver, n)

    assert P([V(464) + " 复审", V(400) + " x"]) == "4.2.0-a002"
    assert P(["v3.5.99 老", V(12) + " y"]) == "4.2.0-a002"
    assert P(["v3.5.99 老", "无关"]) == ""
    assert P([]) == ""
    assert P([V(123) + "R 修"]) == "4.2.0-a002"
    assert P([V(816, "4.1.0") + " 旧序列", V(5) + " 新序列"]) == "4.2.0-a002"
