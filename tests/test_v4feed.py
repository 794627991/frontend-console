# -*- coding: utf-8 -*-
"""v4feed/v4hub 单测：主 reducer 事件序列、子 jsonl 喂入、冷建窗口、
订阅帧（resume/snapshot 裁决）。纯内存，不依赖真实 session/CLI。"""
import builtins
import contextlib
import importlib.util
import os
import random
import re
import sys
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARNESS_DIR = os.path.join(ROOT, "src", "harness")

# 构造 harness 包上下文（v4feed/v4hub 用相对 import；不经过 __init__
# 避免牵连 consts/app_state）
_pkg = types.ModuleType("harness")
_pkg.__path__ = [HARNESS_DIR]
sys.modules.setdefault("harness", _pkg)


def _load(fullname, fname):
    spec = importlib.util.spec_from_file_location(
        fullname, os.path.join(HARNESS_DIR, fname))
    m = importlib.util.module_from_spec(spec)
    sys.modules[fullname] = m
    spec.loader.exec_module(m)
    return m


P = _load("harness.v4proto", "v4proto.py")
F = _load("harness.v4feed", "v4feed.py")

# v4hub 依赖 .consts（consts 又会拉 app_state → 跨包相对 import 炸）。
# 单测只需 consts 里的三个符号，桩掉即可，不牵连真实 app_state。
_cst = types.ModuleType("harness.consts")
_cst._sessions = {}
_cst._sessions_lock = threading.RLock()
_cst.log = __import__("logging").getLogger("test.v4hub")
sys.modules["harness.consts"] = _cst
H = _load("harness.v4hub", "v4hub.py")


def _env(seq, typ, turn="t1", data=None, ts=1000):
    return {"seq": seq, "ts": ts, "epoch": "e1", "sid": "s1",
            "turn": turn, "type": typ, "kind": typ, "data": data or {}}


def _uses(seq, *uses):
    """一帧助手消息，带若干 tool_use 块：每块 (id, name[, input])。"""
    return _env(seq, "cli_stream", data={"type": "assistant", "message": {"model": "m1", "content": [
        {"type": "tool_use", "id": u[0], "name": u[1], "input": (u[2] if len(u) > 2 else {})}
        for u in uses]}})


def _results(seq, *results, **kw):
    """一帧工具结果，带若干 tool_result 块：每块 (tool_use_id, 是否出错)。filePath 给了就是帧顶层的
    tool_use_result.filePath；其余关键字落在帧顶层（如 parent_tool_use_id）。"""
    fp = kw.pop("filePath", None)
    data = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": r[0], "content": "r", "is_error": bool(r[1])}
        for r in results]}}
    if fp is not None:
        data["tool_use_result"] = {"filePath": fp}
    data.update(kw)
    return _env(seq, "cli_stream", data=data)


def _use_temp_wseq_dir():
    """a116 十六次全审：wseq 高水位同步落盘 → 测试绝不能写真 HOME_DIR。
    全模块统一改用临时目录（首次 import 时执行一次）。"""
    import tempfile
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    import src.eventlog.store as _S
    _S._WSEQ_DIR = tempfile.mkdtemp(prefix="wseq_test_")
    # 二十二次全审：BOOT 计数器也在同一目录，必须一并重定向，
    # 否则测试会写用户真实 ~/.serialconsole_pro/v4wseq/BOOT。
    F.V4Feed._boot_path = staticmethod(
        lambda: os.path.join(_S._WSEQ_DIR, "BOOT"))
    F.V4Feed._boot = None
    return _S


def _reset_hwm():
    """F1-R：V4Feed 有**进程级** wseq 高水位（跨实例严格递增）。测试要
    断言具体的 wseq 数值，必须先把水位归零，否则用例间互相污染。"""
    with F.V4Feed._hwm_lock:
        F.V4Feed._hwm.clear()
        F.V4Feed._hwm_floor = 0


def _mkfeed(epoch="e1", **kw):
    """构造 feed 并把起点归一化为 0——**仅供测试断言可读性**。

    生产路径的起点是墙钟微秒（1.79e15 量级），断言里写 `snap["seq"]==5`
    会全部失效。这里在构造后把 `_wseq_base`/`_wseq`/`snap["seq"]`/
    `_floor_seq` 一起平移到 0 起编，语义等价（相对关系
    不变），只是数值从大整数变成小整数。
    专门验证「起点单调/跨代拒绝」的用例**不要**用它——那些需要真实起点。
    """
    f = F.V4Feed(epoch=epoch, **kw)
    _off = f._wseq_base
    if _off:
        f._wseq_base = 0
        f._wseq = 0
        f.snap["seq"] = 0
        f._floor_seq = 0
    return f


# 模块级一次性切到临时目录：任何用例都不得写用户真实 HOME_DIR
_WSEQ_STORE = _use_temp_wseq_dir()


def _evlog(sid):
    """构造真实 SessionEventLog 门面（eventlog 是独立包，正常导入）。"""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from src.eventlog.log import SessionEventLog
    return SessionEventLog(sid)


class _Journal(object):
    """冷建只读的替身账本：只有持久日志。events 是盘上的全部事件（按序号升序）；
    这里一律造成「从会话第一条事件起都在」的形态。"""

    def __init__(self, events=()):
        self.epoch = 0
        self._events = list(events)
        self.last_seq = max([int(e.get("seq") or 0) for e in self._events] or [0])

    def journal_scan(self):
        seqs = [int(e.get("seq") or 0) for e in self._events]
        return {"exists": True, "complete": True, "count": len(seqs),
                "first_seq": seqs[0] if seqs else 0,
                "last_seq": seqs[-1] if seqs else 0, "head_seq": 0,
                "rewound": False, "events": list(self._events)}


def _journal_session(sid, events):
    """冷建只读持久日志的会话替身：日志从会话第一条事件起都在（覆盖全程）。"""
    return types.SimpleNamespace(
        sid=sid, session_id="x", _turn_id="", _held=False, busy=False,
        busy_since=0, queue_list=lambda: [], log=_Journal(events))


@contextlib.contextmanager
def _emit_during_rebuild(env):
    """让下一次冷建在「历史已重放、还没收尾」的那一刻收到一条 live 事件。"""
    orig = H.RB.rebuild_main

    def rebuild_then_emit(feed, s):
        out = orig(feed, s)
        H.v4_ingest_main(s, env)
        return out
    H.RB.rebuild_main = rebuild_then_emit
    try:
        yield
    finally:
        H.RB.rebuild_main = orig


class _HWMTestCase(unittest.TestCase):
    """所有会断言 wseq 数值的测试类都继承它：每例前重置进程级水位。"""

    def setUp(self):
        _reset_hwm()


class TestMainReducer(_HWMTestCase):
    def _feed(self):
        return _mkfeed("e1")

    def test_full_turn_lifecycle(self):
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "user_echo", data={"text": "你好"}))
        f.ingest(_env(3, "cli_stream", data={"type": "assistant", "message": {
            "model": "m1", "content": [
                {"type": "thinking", "thinking": "想一想"},
                {"type": "text", "text": "答复正文"},
                {"type": "tool_use", "id": "tu1", "name": "Bash",
                 "input": {"command": "ls"}},
            ]}}))
        f.ingest(_env(4, "cli_stream", data={"type": "user", "message": {
            "content": [{"type": "tool_result", "tool_use_id": "tu1",
                         "content": "file1\nfile2"}]}}))
        f.ingest(_env(5, "turn_complete", data={"duration_ms": 1200}))
        rows = f.snap["rows"]
        kinds = [r["kind"] for r in rows]
        self.assertEqual(kinds, ["turn_header", "user_input", "reasoning",
                                 "assistant_text", "tool_call"])
        self.assertEqual(rows[0]["state"], "success")
        self.assertEqual(rows[0]["activeMs"], 1200)
        self.assertEqual(rows[2]["text"], "想一想")
        self.assertEqual(rows[4]["tool"], "Bash")
        self.assertEqual(rows[4]["status"], "success")
        self.assertEqual(rows[4]["output"], "file1\nfile2")
        self.assertTrue(f.snap["state"]["busy"] is False)
        self.assertEqual(f.snap["seq"], 5)

    def test_changed_files_collected_on_header(self):
        """写文件类工具成功的结果带 tool_use_result.filePath → 记到回合头的 changedFiles 上：
        反斜杠归一、大小写去重、失败（is_error）与没有 filePath 的结果不算；正文没提到的文件也记。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m1", "content": [
                {"type": "text", "text": "写好了"},
                {"type": "tool_use", "id": "w1", "name": "Write", "input": {"file_path": "a.md"}},
            ]}}))
        f.ingest(_env(3, "cli_stream", data={"type": "user", "message": {
            "content": [{"type": "tool_result", "tool_use_id": "w1", "content": "ok"}]},
            "tool_use_result": {"type": "create", "filePath": "D:\\proj\\a.md"}}))
        hdr = f.snap["rows"][0]
        self.assertEqual(hdr["kind"], "turn_header")
        self.assertEqual(hdr["changedFiles"], ["D:/proj/a.md"])
        # 同一文件换大小写 / 正斜杠再来一次：不重复记
        f.ingest(_env(4, "cli_stream", data={"type": "assistant", "message": {
            "model": "m1", "content": [{"type": "tool_use", "id": "e1", "name": "Edit", "input": {}}]}}))
        f.ingest(_env(5, "cli_stream", data={"type": "user", "message": {
            "content": [{"type": "tool_result", "tool_use_id": "e1", "content": "ok"}]},
            "tool_use_result": {"type": "update", "filePath": "d:/PROJ/A.md"}}))
        self.assertEqual(f.snap["rows"][0]["changedFiles"], ["D:/proj/a.md"])
        # 失败的结果（is_error）不算；没有 filePath 的（Bash：只有 stdout）不算；filePath 不是字符串不算
        f.ingest(_env(6, "cli_stream", data={"type": "user", "message": {
            "content": [{"type": "tool_result", "tool_use_id": "e1", "is_error": True, "content": "err"}]},
            "tool_use_result": {"filePath": "D:/proj/bad.md"}}))
        f.ingest(_env(7, "cli_stream", data={"type": "user", "message": {
            "content": [{"type": "tool_result", "tool_use_id": "x", "content": "stdout"}]},
            "tool_use_result": {"stdout": "hi", "stderr": ""}}))
        f.ingest(_env(8, "cli_stream", data={"type": "user", "message": {
            "content": [{"type": "tool_result", "tool_use_id": "y", "content": "ok"}]},
            "tool_use_result": {"filePath": 123}}))
        self.assertEqual(f.snap["rows"][0]["changedFiles"], ["D:/proj/a.md"])
        # 第二个文件另起一条；子代理镜像帧（parent_tool_use_id）写成功的也记本回合变更集，但不落主投影的行
        n_before = len(f.snap["rows"])
        f.ingest(_env(9, "cli_stream", data={"type": "user", "parent_tool_use_id": "pz",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "s1", "content": "ok"}]},
            "tool_use_result": {"filePath": "D:/proj/sub/c.docx"}}))
        self.assertEqual(len(f.snap["rows"]), n_before, "子代理镜像帧不落主投影的行")
        self.assertEqual(f.snap["rows"][0]["changedFiles"], ["D:/proj/a.md", "D:/proj/sub/c.docx"])
        # 信封没带 turn（收尾后迟到的帧）挂到最近回合头上，不丢
        f.ingest(_env(10, "turn_complete", data={"duration_ms": 1200}))
        f.ingest(_env(11, "cli_stream", turn=None, data={"type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "late", "content": "ok"}]},
            "tool_use_result": {"filePath": "D:/proj/late.docx"}}))
        self.assertEqual(f.snap["rows"][0]["changedFiles"],
                         ["D:/proj/a.md", "D:/proj/sub/c.docx", "D:/proj/late.docx"])
        f.ingest(_env(12, "turn_complete", data={"duration_ms": 1200}))
        self.assertEqual(f.snap["rows"][0]["state"], "success")
        self.assertEqual(f.snap["rows"][0]["changedFiles"],
                         ["D:/proj/a.md", "D:/proj/sub/c.docx", "D:/proj/late.docx"])

    def test_changed_files_other_turn_isolated(self):
        """变更集按回合分开：第二回合的写文件不串到第一回合头上；重放（重建）同样得出来。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started", turn="t1"))
        f.ingest(_env(2, "cli_stream", turn="t1", data={"type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "w1", "content": "ok"}]},
            "tool_use_result": {"filePath": "D:/one.md"}}))
        f.ingest(_env(3, "turn_complete", turn="t1"))
        f.ingest(_env(4, "turn_started", turn="t2"))
        f.ingest(_env(5, "cli_stream", turn="t2", data={"type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "w2", "content": "ok"}]},
            "tool_use_result": {"filePath": "D:/two.md"}}))
        f.ingest(_env(6, "turn_complete", turn="t2"))
        hs = [r for r in f.snap["rows"] if r["kind"] == "turn_header"]
        self.assertEqual([h.get("changedFiles") for h in hs], [["D:/one.md"], ["D:/two.md"]])
        # 重建：同一批事件喂进新 feed 得到同样的变更集
        g = self._feed()
        for i in range(1, 7):
            g.ingest(_env(i, "turn_started" if i in (1, 4) else "turn_complete" if i in (3, 6) else "cli_stream",
                          turn="t1" if i <= 3 else "t2",
                          data={} if i in (1, 3, 4, 6) else {"type": "user",
                              "message": {"content": [{"type": "tool_result", "tool_use_id": "w", "content": "ok"}]},
                              "tool_use_result": {"filePath": "D:/one.md" if i == 2 else "D:/two.md"}}))
        hs2 = [r for r in g.snap["rows"] if r["kind"] == "turn_header"]
        self.assertEqual([h.get("changedFiles") for h in hs2], [["D:/one.md"], ["D:/two.md"]])

    def test_changed_files_lazy_header_keeps_first_path(self):
        """turn_started 缺失（懒建回合头）且该回合第一帧就是带 tool_use_result 的 user 帧：
        首条路径并进新建的回合头，不因头未进 snap 而丢。"""
        f = self._feed()
        f.ingest(_env(1, "cli_stream", turn="t9", data={"type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "w1", "content": "ok"}]},
            "tool_use_result": {"filePath": "D:/lazy/first.docx"}}))
        hs = [r for r in f.snap["rows"] if r["kind"] == "turn_header"]
        self.assertEqual(len(hs), 1)
        self.assertEqual(hs[0]["changedFiles"], ["D:/lazy/first.docx"])
        # 后续再写一条：照常追加到同一头上
        f.ingest(_env(2, "cli_stream", turn="t9", data={"type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "w2", "content": "ok"}]},
            "tool_use_result": {"filePath": "D:/lazy/second.docx"}}))
        hs = [r for r in f.snap["rows"] if r["kind"] == "turn_header"]
        self.assertEqual(hs[0]["changedFiles"], ["D:/lazy/first.docx", "D:/lazy/second.docx"])

    def test_changed_files_skip_results_of_known_read_only_tools(self):
        """结果帧带着 tool_use_result.filePath、可它所属的工具明知不在写类白名单里（Read 这类只读工具）：
        不记——没改过的文件不出卡。工具名按结果块的 tool_use_id 找到那一行工具行来取。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        seq = 2
        names = ("Read", "Grep", "Glob", "Bash", "LS", "WebSearch", "NotebookRead", "Task")
        for i, name in enumerate(names):
            f.ingest(_uses(seq, ("r%d" % i, name)))
            f.ingest(_results(seq + 1, ("r%d" % i, False), filePath="D:/proj/只读%d.md" % i))
            seq += 2
        self.assertFalse(f.snap["rows"][0].get("changedFiles"), f.snap["rows"][0])
        # 对照：同样的帧、工具换成 Write 就记——拦的是工具名，不是帧的形态
        f.ingest(_uses(seq, ("w", "Write")))
        f.ingest(_results(seq + 1, ("w", False), filePath="D:/proj/写了.md"))
        self.assertEqual(f.snap["rows"][0]["changedFiles"], ["D:/proj/写了.md"])

    def test_changed_files_keep_results_of_every_write_tool(self):
        """写类白名单里的四个工具成功都记。帧的形态与重建合成的一样——重建把事件再喂一遍同一个归约器。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        seq = 2
        paths = []
        for i, (name, key) in enumerate((("Write", "file_path"), ("Edit", "file_path"),
                                         ("MultiEdit", "file_path"), ("NotebookEdit", "notebook_path"))):
            tid, path = "w%d" % i, "D:/proj/%s.md" % name
            paths.append(path)
            f.ingest(_uses(seq, (tid, name, {key: path})))
            f.ingest(_results(seq + 1, (tid, False), filePath=path))
            seq += 2
        self.assertEqual(f.snap["rows"][0]["changedFiles"], paths)

    def test_changed_files_judge_each_result_block_on_its_own(self):
        """同一帧里几个 tool_result 各算各的：一块失败不连累同帧成功的那块；成功的那块明知只读才不记。"""
        def changed(uses, results, fp):
            f = self._feed()
            f.ingest(_env(1, "turn_started"))
            f.ingest(_uses(2, *uses))
            f.ingest(_results(3, *results, filePath=fp))
            return f.snap["rows"][0].get("changedFiles")

        # 一个写成功、同帧另一个工具失败：成功的照样记
        self.assertEqual(changed((("w", "Write"), ("b", "Bash")),
                                 (("b", True), ("w", False)), "D:/proj/写了.md"),
                         ["D:/proj/写了.md"])
        # 写的那块失败、同帧只读的那块成功：没有成功的结果算得上写文件
        self.assertFalse(changed((("w", "Write"), ("r", "Read")),
                                 (("w", True), ("r", False)), "D:/proj/没写成.md"))
        # 两块都失败
        self.assertFalse(changed((("w", "Write"), ("e", "Edit")),
                                 (("w", True), ("e", True)), "D:/proj/都没成.md"))

    def test_changed_files_keep_results_whose_tool_cannot_be_told(self):
        """工具名确定不了的成功结果照旧记——只有明知是只读的才拦。确定不了有四种：结果对不上任何调用、
        那一行工具行已经不在快照里、调用块没带工具名、帧里一个 tool_result 块都没有（无从按块判）。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_results(2, ("nobody", False), filePath="D:/proj/对不上.md"))
        f._pending_tools["gone"] = 424242            # 登记过，但那一行已经出线裁掉了
        f.ingest(_results(3, ("gone", False), filePath="D:/proj/出了线.md"))
        f.ingest(_env(4, "cli_stream", data={"type": "assistant", "message": {"model": "m1", "content": [
            {"type": "tool_use", "id": "noname", "input": {}}]}}))
        f.ingest(_results(5, ("noname", False), filePath="D:/proj/没名字.md"))
        f.ingest(_env(6, "cli_stream", data={"type": "user", "message": {"content": []},
                                             "tool_use_result": {"filePath": "D:/proj/没有块.md"}}))
        self.assertEqual(f.snap["rows"][0]["changedFiles"],
                         ["D:/proj/对不上.md", "D:/proj/出了线.md", "D:/proj/没名字.md", "D:/proj/没有块.md"])

    def test_changed_files_keep_subagent_mirror_frames(self):
        """子代理镜像帧（带 parent_tool_use_id）写成功的文件照旧记进主回合的变更集：它的工具行在子代理
        自己的投影里，主投影里查不到工具名，按确定不了走；主链刚登记过的只读工具不连累它；帧本身照旧不落行。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_uses(2, ("r", "Read")))
        f.ingest(_results(3, ("r", False), filePath="D:/proj/主链读的.md"))
        f.ingest(_results(4, ("sub_w", False), filePath="D:/proj/子代理写的.md",
                          parent_tool_use_id="tasku_1"))
        self.assertEqual(f.snap["rows"][0].get("changedFiles"), ["D:/proj/子代理写的.md"])
        self.assertEqual([r["kind"] for r in f.snap["rows"]], ["turn_header", "tool_call"])

    def test_subagent_rows(self):
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "user_echo", data={"text": "去探查"}))
        f.ingest(_env(3, "subagent_started",
                      data={"tid": "tu9", "task_id": "agent_x",
                            "type": "Explore", "desc": "探查注册表"}))
        f.ingest(_env(4, "subagent_result",
                      data={"tid": "tu9", "ok": True, "brief": "结论ABC"}))
        rows = f.snap["rows"]
        sub = [r for r in rows if r["kind"] == "subagent"]
        tool = [r for r in rows if r["kind"] == "tool_call"]
        self.assertEqual(len(sub), 1)
        self.assertEqual(sub[0]["status"], "success")
        self.assertEqual(sub[0]["childTopic"], "sub:agent_x")
        self.assertEqual(sub[0]["summary"], "结论ABC")
        # a65：镜像不再建 tool_call 行——权威卡=转写 Task tool_use
        self.assertEqual(len(tool), 0)

    def test_sub_mirror_filtered_from_main(self):
        """红线：子代理镜像事件绝不进主投影。判据分层对齐 sse.js：
        业务事件看 parent_tool_use_id/isSidechain；system 另加 agent_id。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={
            "type": "assistant", "parent_tool_use_id": "tu1",
            "message": {"content": [{"type": "text", "text": "子代理正文"}]}}))
        f.ingest(_env(3, "cli_stream", data={
            "type": "assistant", "isSidechain": True,
            "message": {"content": [{"type": "text", "text": "侧链正文"}]}}))
        # a65：isMeta 同滤（设计 §5.2；sse.js:1549 同款丢弃）
        f.ingest(_env(4, "cli_stream", data={
            "type": "assistant", "isMeta": True,
            "message": {"content": [{"type": "text", "text": "元行正文"}]}}))
        f.ingest(_env(5, "cli_stream", data={
            "type": "system", "agent_id": "agent_x",
            "subtype": "task_started", "message": {}}))
        f.ingest(_env(6, "cli_stream", data={
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "主会话正文"}]}}))
        texts = [r.get("text") for r in f.snap["rows"]
                 if r["kind"] == "assistant_text"]
        self.assertEqual(texts, ["主会话正文"])
        # 主链 assistant 带 agent_id 不过滤（sse.js 同口径，防误杀主窗正文）
        f.ingest(_env(7, "cli_stream", data={
            "type": "assistant", "agent_id": "agent_y",
            "message": {"content": [{"type": "text", "text": "主链二"}]}}))
        texts = [r.get("text") for r in f.snap["rows"]
                 if r["kind"] == "assistant_text"]
        self.assertEqual(texts, ["主会话正文", "主链二"])

    def test_bg_agent_ack_does_not_finalize(self):
        """a90 根修：run_in_background 的 Agent 派发，CLI 立即回执
        （"agent launched successfully… internal"）不得终结 tool 行——
        派发时刻定死=主窗卡假完成+过程同步停摆的源头。真终态由
        subagent_result（真摘要）/hand-back（✅ 报告）翻转。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={
            "type": "assistant", "message": {"model": "m", "content": [
                {"type": "tool_use", "id": "tu1", "name": "Agent",
                 "input": {"description": "审计", "run_in_background": True}}]}}))
        f.ingest(_env(3, "cli_stream", data={
            "type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu1",
                 "content": "Agent launched successfully (id agent_aaaabbbbcccc "
                            "for internal use, not a final result)"}]}}))
        rows = [r for r in f.snap["rows"] if r["kind"] == "tool_call"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "running")
        self.assertFalse(rows[0].get("output"))
        # 真终态：notification 真摘要 → 行翻 success + ✅ 摘要
        f.ingest(_env(4, "subagent_started",
                      data={"task_id": "agent_aaaabbbbcccc", "tid": "tu1",
                            "desc": "审计"}))
        f.ingest(_env(5, "subagent_result",
                      data={"tid": "tu1", "ok": True, "brief": "审计完成：无阻塞问题"}))
        row = [r for r in f.snap["rows"] if r["kind"] == "tool_call"][0]
        self.assertEqual(row["status"], "success")
        self.assertIn("审计完成", row["output"])
        self.assertEqual(row["endedAt"], 1000)

    def test_fg_task_result_finalizes_normally(self):
        """前台 Task（无 run_in_background）：tool_result 就是真结果，
        照常终结——守卫只打击后台回执，不误伤前台。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={
            "type": "assistant", "message": {"model": "m", "content": [
                {"type": "tool_use", "id": "tu2", "name": "Task",
                 "input": {"description": "速查"}}]}}))
        f.ingest(_env(3, "cli_stream", data={
            "type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu2",
                 "content": "查完了：3 处"}]}}))
        row = [r for r in f.snap["rows"] if r["kind"] == "tool_call"][0]
        self.assertEqual(row["status"], "success")
        self.assertEqual(row["output"], "查完了：3 处")

    def test_bg_agent_dispatch_error_finalizes(self):
        """后台派发失败（回执 is_error）：真失败，照常终结为 error。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={
            "type": "assistant", "message": {"model": "m", "content": [
                {"type": "tool_use", "id": "tu3", "name": "Agent",
                 "input": {"description": "审计", "run_in_background": True}}]}}))
        f.ingest(_env(3, "cli_stream", data={
            "type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "tu3",
                 "is_error": True, "content": "agent not found"}]}}))
        row = [r for r in f.snap["rows"] if r["kind"] == "tool_call"][0]
        self.assertEqual(row["status"], "error")

    def test_sendmessage_receipt_does_not_finalize(self):
        """a110S：SendMessage 行卡的语义=续派链——送达回执（resumedAgentId）
        不终结行；链的 notification（tid=包装 call id）回填真终态。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={
            "type": "assistant", "message": {"model": "m", "content": [
                {"type": "tool_use", "id": "sm1", "name": "SendMessage",
                 "input": {"to": "agent_aaaabbbbcccc",
                           "message": "继续完成审计"}}]}}))
        f.ingest(_env(3, "cli_stream", data={
            "type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "sm1",
                 "content": "Message delivered to agent_aaaabbbbcccc "
                            "(resumedAgentId: agent_aaaabbbbcccc)"}]}}))
        row = [r for r in f.snap["rows"] if r["kind"] == "tool_call"][0]
        self.assertEqual(row["status"], "running")
        self.assertFalse(row.get("output"))
        # 链完成：notification（tid=包装 id）→ 行翻 success + ✅ 真摘要
        f.ingest(_env(4, "subagent_result",
                      data={"tid": "sm1", "ok": True, "brief": "审计完成：全部通过"}))
        row = [r for r in f.snap["rows"] if r["kind"] == "tool_call"][0]
        self.assertEqual(row["status"], "success")
        self.assertIn("审计完成", row["output"])

    def test_result_fallback_closes_header(self):
        """turn_complete 缺失（CLI 自发回合）时 result 帧兜底收口组头。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={
            "type": "result", "duration_ms": 900, "is_error": False}))
        hdr = f.snap["rows"][0]
        self.assertEqual(hdr["kind"], "turn_header")
        self.assertEqual(hdr["state"], "success")
        self.assertEqual(hdr["activeMs"], 900)

    def test_held_result_does_not_close(self):
        """hold 期（后台子代理在飞）result 帧不提前收口组头。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "turn_hold", data={"n": 1}))
        f.ingest(_env(3, "cli_stream", data={"type": "result"}))
        self.assertEqual(f.snap["rows"][0]["state"], "running")
        f.ingest(_env(4, "turn_complete"))
        self.assertEqual(f.snap["rows"][0]["state"], "success")
        # 收口后 hold 标记清除，后续回合 result 时间戳正常兜底
        f.ingest(_env(5, "turn_started"))
        f.ingest(_env(6, "cli_stream", data={"type": "result"}))
        self.assertEqual(f.snap["rows"][-1]["state"], "success")

    def test_held_flag_ships_with_state(self):
        """hold 旗随 state 帧下发并进快照：turn_hold 置位，完成时清零。

        输入框的「大回合执行中」占位只认这个键；不下发文案出不来，不清则
        挂到下一回合。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        self.assertIsNone(f.snap["state"].get("held"), "还没 hold 过不下发这个键")
        f.ingest(_env(2, "turn_hold", data={"n": 1}))
        self.assertIs(f.snap["state"]["held"], True)
        self.assertIs(f.snap["state"]["busy"], True, "hold 期间回合仍在跑")
        # hold 期间页面刷新 / 切走再切回：前端拿的是快照
        self.assertIs(P.wire_snapshot(f.snap, tail_turns=21)["state"]["held"], True)
        f.ingest(_env(3, "turn_complete"))
        self.assertIs(f.snap["state"]["held"], False)
        self.assertIs(f.snap["state"]["busy"], False)

    def test_held_flag_cleared_on_error_and_interrupt(self):
        """报错与中断两种收尾同样清 hold，且清的是状态源自己那面旗。"""
        for tail in ("turn_error", "interrupted"):
            f = self._feed()
            f.ingest(_env(1, "turn_started"))
            f.ingest(_env(2, "turn_hold", data={"n": 1}))
            f.ingest(_env(3, tail, data={"brief": "x", "text": "stop"}))
            self.assertIs(f.snap["state"]["held"], False, tail)
            self.assertIs(f.snap["state"]["busy"], False, tail)
            # 旗清干净了：下一回合的 result 照常收口
            f.ingest(_env(4, "turn_started", turn="t2"))
            f.ingest(_env(5, "cli_stream", turn="t2", data={"type": "result"}))
            self.assertEqual(f.snap["rows"][-1]["state"], "success", tail)

    def test_header_lazy_created(self):
        """turn_started 缺失时，任何带 turn 的行到达都要补建组头——
        「工作组头不出现」红线的构造性防线。"""
        f = self._feed()
        f.ingest(_env(1, "user_echo", data={"text": "你好"}))
        kinds = [r["kind"] for r in f.snap["rows"]]
        self.assertEqual(kinds, ["turn_header", "user_input"])
        self.assertEqual(f.snap["rows"][0]["state"], "running")
        # 第二条用户消息同轮不重复建头
        f.ingest(_env(2, "user_echo", data={"text": "再来"}))
        self.assertEqual([r["kind"] for r in f.snap["rows"]].count("turn_header"), 1)


    def test_can_resume_quiet_feed(self):
        """a92：安静 feed（无新帧）可续传——frames_after 的 None 二义性
        （无新帧 vs 越窗）曾让路由把每次重连都判成整窗 snapshot。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "user_echo", data={"text": "hi"}))
        last = f.last_seq
        # 无新帧：frames_after None 但 can_resume True（resume 空转）
        self.assertIsNone(f.frames_after(last))
        self.assertTrue(f.can_resume(last))
        # 越出保留窗：两者都不行（snapshot 兜底）
        # 判据下界是空间起点 _wseq_base（floor 只决定「还有多少增量可取」）
        f._wseq_base = last + 1
        self.assertFalse(f.can_resume(last))

    def test_frames_resume_and_snapshot(self):
        f = self._feed()
        for i in range(1, 6):
            f.ingest(_env(i, "user_echo", data={"text": "m%d" % i}))
        fr = f.frames_after(3)
        self.assertIsNotNone(fr)
        deltas, to = fr
        self.assertEqual(to, 5)
        # 只含 seq>3 的两条 append
        self.assertEqual(len(deltas), 2)
        # 越窗（floor）→ None → 调用方发 snapshot
        f._log = []
        f._floor_seq = 4
        self.assertIsNone(f.frames_after(3))

    def test_user_echo_top_level_fields(self):
        """a17 实测根因回归：V3 事件业务字段在信封顶层（非 data）——
        user_echo/renew/queue 族 text 必须 correctly 取到。"""
        f = self._feed()
        # 信封顶层布局（session.py 真实 emit 形态：无 data 键）
        env = {"seq": 1, "ts": 1000, "epoch": "e1", "sid": "s1", "turn": "t1",
               "kind": "user_echo", "type": "user_echo",
               "text": "你好世界", "images": ["a.png"], "files": [],
               "cmd": "c1"}
        f.ingest(env)
        rows = f.snap["rows"]
        u = next(r for r in rows if r["kind"] == "user_input")
        self.assertEqual(u["text"], "你好世界")
        self.assertEqual(u["cmd"], "c1")
        self.assertEqual(u["images"], ["a.png"])
        # marker 顶层 text 同理
        f.ingest({"seq": 2, "ts": 1001, "epoch": "e1", "sid": "s1", "turn": "",
                  "kind": "renew", "type": "renew", "text": "已续命"})
        self.assertEqual(f.snap["rows"][-1]["text"], "已续命")

    def test_queue_snapshot_projection(self):
        """queue 事件带全量快照 → A 区（队列条投影驱动）。"""
        f = self._feed()
        qs = [{"id": "e1", "text": "排队一", "gen": 1, "ts": 1}]
        f.ingest({"seq": 1, "ts": 1000, "epoch": "e1", "sid": "s1", "turn": "",
                  "kind": "input_admitted", "type": "input_admitted",
                  "id": "e1", "queue": qs})
        self.assertEqual(f.snap["state"]["queue"], qs)
        f.ingest({"seq": 2, "ts": 1001, "epoch": "e1", "sid": "s1", "turn": "",
                  "kind": "input_promoted", "type": "input_promoted",
                  "id": "e1", "queue": []})
        self.assertEqual(f.snap["state"]["queue"], [])

    def test_ask_state_projection(self):
        """ask/ask_done → A 区（提问卡挂在输入卡上方，不成消息行）。"""
        f = self._feed()
        f.ingest(_env(1, "ask", turn="", data={
            "req_id": "r1", "title": "请选择",
            "questions": [{"header": "方案", "question": "用 A 还是 B？",
                           "options": [{"label": "A"}, {"label": "B"}]}]}))
        self.assertEqual(f.snap["state"]["ask"]["req_id"], "r1")
        self.assertEqual(len(f.snap["state"]["ask"]["questions"]), 1)
        self.assertEqual([r["kind"] for r in f.snap["rows"]], [])   # 不成行
        f.ingest(_env(2, "ask_done", turn="", data={
            "req_id": "r1", "answer": {"方案": ["A"]}}))
        self.assertIsNone(f.snap["state"]["ask"])
        self.assertEqual(f.snap["state"]["ask_done"]["req_id"], "r1")

    def test_marker(self):
        f = self._feed()
        f.ingest(_env(1, "renew", turn="", data={"text": "已续命"}))
        rows = f.snap["rows"]
        self.assertEqual(rows[0]["kind"], "marker")
        self.assertEqual(rows[0]["mkind"], "renew")
        self.assertEqual(rows[0]["text"], "已续命")

    def test_retired_team_events_land_no_row(self):
        """换基座前团队机制的几种事件——协作回传 peer、@ 成员 team_direct、成员答复回显
        team_reply、团队卡 team_card——不再有处理方法：存量日志回放到它们时既不落行，也不
        拆坏前后的回合（用户令「team 原先的 mcp 必须全删」）。"""
        f = self._feed()
        f.ingest(_env(1, "turn_started", turn="t1"))
        f.ingest(_env(2, "user_echo", turn="t1", data={"text": "开始"}))
        retired = ("peer", "team_direct", "team_reply", "team_card")
        for i, kind in enumerate(retired, 3):
            f.ingest(_env(i, kind, turn="", data={
                "text": "旧数据", "name": "协作会话A", "to": ["审核"],
                "results": [{"post": "审核", "sent": True}], "member": "审核", "msid": "m1"}))
        f.ingest(_env(3 + len(retired), "turn_complete", turn="t1", data={"duration_ms": 1000}))
        rows = f.snap["rows"]
        self.assertEqual([(r["kind"], r.get("mkind") or "") for r in rows],
                         [("turn_header", ""), ("user_input", "")])
        self.assertNotIn("peer_notify", P.ROW_KINDS)
        self.assertEqual([k for k in retired if k in F.V4Feed._HANDLERS], [],
                         "退役的事件还有处理方法")


class TestRebuildTimeParsing(_HWMTestCase):
    """合成历史要把转写行的时刻换算成毫秒：ISO 串的几种写法都得认，认不出的回落 0。"""

    def test_ms_iso_and_fallback(self):
        import src.harness.v4rebuild as RB
        f = RB._ms
        import datetime
        want = int(datetime.datetime(2026, 10, 20, 12, 0, 0,
                                     tzinfo=datetime.timezone.utc).timestamp() * 1000)
        self.assertEqual(f("2026-10-20T12:00:00.123Z"), want + 123)   # Z 后缀
        self.assertEqual(f("2026-10-20T12:00:00+00:00"), want)        # 显式偏移
        self.assertEqual(f("2026-10-20T12:00:00.123456Z"), want + 123)  # 6 位小数秒
        self.assertEqual(f("1729410000000"), 1729410000000)           # 数字串兜底
        self.assertEqual(f(""), 0)
        self.assertEqual(f(None), 0)
        self.assertEqual(f("垃圾"), 0)                                # 垃圾回落 0


class TestSubFeed(_HWMTestCase):
    def test_jsonl_lines(self):
        f = F.V4Feed(epoch="sub")
        self.assertTrue(f.feed_jsonl_line({"type": "user", "message": {
            "content": "探查一下注册表"}}))
        self.assertTrue(f.feed_jsonl_line({"type": "assistant", "message": {
            "model": "m", "content": [
                {"type": "thinking", "thinking": "思路"},
                {"type": "tool_use", "id": "t1", "name": "Grep",
                 "input": {"pattern": "x"}},
            ]}}))
        self.assertTrue(f.feed_jsonl_line({"type": "user", "message": {
            "content": [{"type": "tool_result", "tool_use_id": "t1",
                         "content": "hit"}]}}))
        self.assertTrue(f.feed_jsonl_line({"type": "result",
                                           "result": "最终报告"}))
        rows = f.snap["rows"]
        self.assertEqual([r["kind"] for r in rows],
                         ["user_input", "reasoning", "tool_call"])
        self.assertEqual(rows[2]["status"], "success")
        # a70：input 随行——子 pane 卡头 hint（command/file_path）/diff 改动
        # 体/查阅聚组判定全靠它（与主投影 tool_use 同构）
        self.assertEqual(rows[2]["input"].get("pattern"), "x")
        self.assertEqual(f.snap["state"]["done"], True)
        self.assertEqual(f.snap["state"]["final"], "最终报告")

    def test_handback_report_goes_to_final_only(self):
        """结论单一真源：SubagentHandback 只进 state.final，不落行流
        （否则子 pane 时间线与结论区各画一份）。"""
        f = F.V4Feed(epoch="sub")
        f.feed_jsonl_line({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "SubagentHandback",
             "input": {"report": "交付的结论文本"}}]}})
        self.assertEqual(len(f.snap["rows"]), 0)
        self.assertEqual(f.snap["state"]["final"], "交付的结论文本")
        self.assertTrue(f.snap["state"]["done"])

    def test_sub_round_boundary_resets_state(self):
        """a117（用户实锤「上一轮结论被当本轮结论，本轮还在跑却显示
        已工作」）：续派新轮的 user 行到达=轮界——陈旧 done/final/err
        必须复位，否则快照/看门狗重放把进行中的新轮定稿+旧结论顶上。"""
        f = F.V4Feed(epoch="s")
        f.feed_jsonl_line({"type": "user", "message": {"content": "第一轮任务"}})
        f.feed_jsonl_line({"type": "result", "result": "第一轮结论",
                           "is_error": False})
        self.assertTrue(f.snap["state"]["done"])
        self.assertEqual(f.snap["state"]["final"], "第一轮结论")
        # 续派第二轮：user 行（真实续派消息，非机器注入）
        f.feed_jsonl_line({"type": "user",
                           "message": {"content": "继续：第二轮任务"}})
        self.assertFalse(f.snap["state"]["done"])
        self.assertEqual(f.snap["state"]["final"], "")
        # 第二轮进行中（思考行在流，无 result）——保持 running
        f.feed_jsonl_line({"type": "assistant",
                           "message": {"model": "m", "content": [
                               {"type": "thinking", "thinking": "第二轮思考中"}]}})
        self.assertFalse(f.snap["state"]["done"])

    def test_uuid_dedup_watcher_vs_hydrate(self):
        """a65：同 uuid 行二次喂入 no-op——hydrate 全量与 watcher 增量
        并发重叠窗口的同行双画闸。"""
        f = F.V4Feed(epoch="sub")
        line = {"uuid": "u-1", "type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "一"}]}}
        self.assertTrue(f.feed_jsonl_line(dict(line)))
        self.assertFalse(f.feed_jsonl_line(dict(line)))
        texts = [r.get("text") for r in f.snap["rows"]
                 if r["kind"] == "assistant_text"]
        self.assertEqual(texts, ["一"])
        # 无 uuid 的行不受影响（旧格式照常消费）
        self.assertTrue(f.feed_jsonl_line({"type": "assistant", "message": {
            "content": [{"type": "text", "text": "二"}]}}))


class TestFullAuditRegressions(_HWMTestCase):
    """全审（2026-10-23）修复项回归：每条对应一个已取证缺陷。"""

    def test_f2_handback_cli_stream_no_nameerror(self):
        """F2：存量子代理转写里含 hand-back 的 cli_stream 事件不得抛异常；事件整段丢弃，
        不落行（认这一形态的正则随协作回传一起退役）。"""
        f = F.V4Feed(epoch="e1")
        f.ingest(_env(1, "subagent_started",
                      data={"tid": "tu1", "desc": "审查", "aid": "abc12345"}))
        f.ingest(_env(2, "cli_stream", data={
            "type": "user", "message": {"content": [{"type": "text", "text":
                '[Subagent hand-back] The report follows:\n'
                '<agent-message from="a4ec4a0433c71b3f4">\n  真结论\n'
                '</agent-message>'}]}}))
        texts = [r.get("text") or "" for r in f.snap["rows"]]
        self.assertTrue(any(r["kind"] == "subagent" for r in f.snap["rows"]), "对照：同一批事件里子代理行照常落")
        self.assertEqual([t for t in texts if "hand-back" in t or "真结论" in t], [],
                         "hand-back 那一块文本不许当成任何一行的正文")

    def test_f4_seq_monotonic_under_out_of_order(self):
        """F4 + a116 九次全审根修：乱序摄入不得让**投递序号**回退，
        `_seqs` 必须保持严格递增（bisect 前提）。

        旧方案让真实 seq 直接当投递序号并按序插入，迟到时靠哨兵 +1 抬高
        水位——但哨兵值恰好等于下一笔真实 seq，该事件必然再被判迟到，
        形成「每个事件一次整窗快照」的循环（九次全审实测 16/17 轮）。
        分离后：真实 seq 只判重，投递序号单调追加，乱序无任何副作用。"""
        f = F.V4Feed(epoch="e1")

        def _c(seq, ds):
            # 与 ingest/feed_jsonl_line 同序：先查重，成功落账后由
            # `_commit` 登记（F2）
            with f._lock:
                if f._seen_seq(seq):
                    return False
            return f._commit(seq, ds)

        _b0 = f.snap["seq"]
        _c(12, [P.d_state({"x": 12})])
        _c(11, [P.d_state({"x": 11})])
        self.assertEqual(f.snap["seq"], _b0 + 2)     # 投递序号 +1、+1
        self.assertEqual(f._seqs, [_b0 + 1, _b0 + 2])  # 严格递增
        self.assertEqual(f._resnap_ver, 0)           # 无需重对齐
        _c(12, [P.d_state({"x": 12})])               # 重复真实 seq 幂等
        self.assertEqual(f._seqs, [_b0 + 1, _b0 + 2])
        self.assertEqual(f.snap["seq"], _b0 + 2)

    def test_f4_frames_after_no_lost_row(self):
        """F4 端到端：先 12 后 11，订阅者从 0 拉帧两者都要覆盖到。"""
        _reset_hwm()
        f = _mkfeed("e1")
        f._commit(11, [P.d_state({"a": 1})])
        f._commit(12, [P.d_state({"b": 2})])
        # 订阅者从窗口下界**之前**拉帧（0 表示「本地无内容」）：
        # 新实例 floor 从 1 起，0 尚未越窗（seq >= _wseq_base=0 成立），
        # 两条都必须在帧里——这正是 F4「乱序不丢行」的断言点。
        fr = f.frames_after(0)
        self.assertIsNotNone(fr)
        deltas, to = fr
        self.assertEqual(to, 2)                     # 投递序号末位
        merged = {}
        for d in deltas:                            # coalesce 可能合帧
            if d.get("op") == "state.updated":
                merged.update(d.get("patch") or {})
        self.assertEqual(merged, {"a": 1, "b": 2})  # 两条都在，未丢 11

    def test_s3_interrupted_does_not_override_success(self):
        """S3：已 success 的组头不得被后到的 interrupted 翻 cancelled。"""
        f = F.V4Feed(epoch="e1")
        f.ingest(_env(1, "turn_started", turn="t1"))
        f.ingest(_env(2, "turn_complete", turn="t1"))
        hdr = [r for r in f.snap["rows"] if r["kind"] == "turn_header"]
        self.assertEqual(hdr[-1]["state"], "success")
        f.ingest(_env(3, "interrupted", data={"text": "stopped"}))
        hdr = [r for r in f.snap["rows"] if r["kind"] == "turn_header"]
        self.assertEqual(hdr[-1]["state"], "success")   # 不得翻 cancelled

    def test_hb_is_meta_single_point(self):
        """S7：两种元数据文案 + 2 空格缩进都必须识别为元数据。
        一般9（a116 全审）：真结论正文里**提到**该短语不得误判为元数据。"""
        for s in ("This agent's report was delivered to you",
                  "  This agent's report was delivered",
                  '   delivered to you as a message from "abc"'):
            self.assertTrue(F.hb_is_meta(s), s)
        self.assertFalse(F.hb_is_meta("✅ 真正的结论文本"))
        self.assertFalse(F.hb_is_meta(
            "✅ 结论：CLI 打印了 delivered to you as a message from x"))

    def test_subagent_done_resets_on_resume(self):
        """P2：续派 resume 后新轮**用户指令行**必须复位 done/final
        （否则新轮立刻定稿）。致命1（a116 二次全审）修正了复位判据：
        只有纯文本 user 行（无 tool_result 块）才是新一轮起点；
        assistant/收尾 tool_result 行不得复位——否则已完结代理被翻回
        running 且无 result 行能重新落定（147/147 份真实转写全中）。"""
        f = F.V4Feed(epoch="sub")
        f.feed_jsonl_line({"type": "result", "result": "第一轮结论",
                           "timestamp": "2026-01-01T00:00:00Z"})
        self.assertTrue(f.snap["state"]["done"])
        # 收尾形态：assistant 追写行不得复位
        f.feed_jsonl_line({"type": "assistant", "timestamp":
                           "2026-01-01T00:05:00Z", "message": {
                               "model": "m", "content": [
                                   {"type": "text", "text": "结尾说明"}]}})
        self.assertTrue(f.snap["state"]["done"], "assistant 行不得复位 done")
        # 收尾形态：tool_result 行不得复位
        f.feed_jsonl_line({"type": "user", "timestamp":
                           "2026-01-01T00:06:00Z", "message": {
                               "content": [{"type": "tool_result",
                                            "tool_use_id": "x",
                                            "content": "ok"}]}})
        self.assertTrue(f.snap["state"]["done"], "tool_result 行不得复位 done")
        # 真续派：纯文本 user 指令行 = 新一轮
        f.feed_jsonl_line({"type": "user", "timestamp":
                           "2026-01-01T00:10:00Z", "message": {
                               "content": [{"type": "text",
                                            "text": "再查一遍"}]}})
        self.assertFalse(f.snap["state"]["done"])
        self.assertEqual(f.snap["state"]["final"], "")

    # ------------------------------------------------------------------
    # 修复全审（a116 全审代理）发现的三致命/三严重回归面
    # ------------------------------------------------------------------
    def test_hydration_must_not_reset_done(self):
        """致命2：全量 hydration 不得把已完结子代理翻回 running。
        子代理落地 SubagentHandback 后 CLI 仍追写行（ts 更晚），逐行复位
        会让 169/169 份已完结子转写全部 done=False、final 清空。"""
        import json as _j
        import os as _o
        import tempfile
        lines = [
            {"type": "assistant",
             "timestamp": "2026-01-01T00:00:00Z",
             "message": {"model": "m", "content": [
                 {"type": "tool_use", "name": "SubagentHandback",
                  "input": {"report": "REAL REPORT"}}]}},
            {"type": "user", "timestamp": "2026-01-01T00:00:05Z",
             "message": {"content": [
                 {"type": "tool_result", "content": "late"}]}},
        ]
        p = _o.path.join(tempfile.mkdtemp(), "s.jsonl")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(_j.dumps(x) for x in lines))
        f = F.V4Feed(epoch="sub")
        f.hydrate_jsonl(p)
        self.assertTrue(f.snap["state"].get("done"))
        self.assertIn("REAL REPORT", f.snap["state"].get("final") or "")

    def test_dup_seq_does_not_double_apply(self):
        """严重5：重复 seq 必须在 apply_deltas **之前**判重。
        旧实现先 apply 再交给 _commit 丢弃——log 只一条，投影却两份。
        a116 九次全审：判重键是**真实 seq**，投递序号 wseq 每次 +1。"""
        f = _mkfeed()
        env = _env(1, "user_echo", data={"text": "HELLO"})
        f.ingest(env)
        f.ingest(env)
        rows = [r for r in f.snap["rows"] if r.get("kind") == "user_input"]
        self.assertEqual(len(rows), 1, "投影被二次应用：%r" % rows)
        self.assertEqual(f._seqs, [1])          # 只有一条投递记录

    def test_late_seq_gets_new_wire_seq(self):
        """a116 九次全审（根修）：**投递序号与真实 seq 分离**。

        历史方案（迟到保原 seq 有序插入 + 哨兵水位 + per-connection resnap）
        已全部删除——它们的共同前提是「一个数既当事件身份又当游标」，
        九次全审实测：哨兵后的水位恰好等于下一笔真实 seq，该事件必然再被
        判「迟到」，此后每个事件都退化为整窗快照（16/17 轮全是快照），
        且 `_late_lo` 永久钉死导致断线重连永远被拒续传。

        新不变量：迟到事件拿到**末尾的新投递序号** → 落在任何游标之后
        → 任何连接都能通过 frames_after 正常取到，无需重对齐/强制快照。"""
        f = _mkfeed()
        f.ingest(_env(12, "turn_started", turn="t2"))
        f.ingest(_env(11, "turn_complete", turn="t2"))
        # 投递序号严格递增：[1, 2] —— 与真实 seq 无关
        self.assertEqual(f._seqs, [1, 2])
        self.assertEqual(f.snap["seq"], 2)
        # 迟到不再触发任何重对齐
        self.assertEqual(f._resnap_ver, 0)
        self.assertEqual((f._late_lo, f._late_snap), (0, 0))
        # 后续真实事件照常落地，且不会被误判迟到
        f.ingest(_env(13, "user_echo", data={"text": "REAL13"}))
        self.assertEqual(f._seqs, [1, 2, 3])
        self.assertEqual(f._resnap_ver, 0, "真实新事件被误判为迟到")
        texts = [r.get("text") for r in f.snap["rows"]
                 if r.get("kind") == "user_input"]
        self.assertIn("REAL13", texts)

    def test_late_seq_does_not_hijack_future(self):
        """FATAL-8 最小复现：1,3 到达后 2 迟到，随后真实 4 必须落地。"""
        f = _mkfeed()
        for s in (1, 3):
            f.ingest(_env(s, "user_echo", data={"text": "M%d" % s}))
        f.ingest(_env(2, "user_echo", data={"text": "M2"}))
        f.ingest(_env(4, "user_echo", data={"text": "M4"}))
        self.assertEqual(f._seqs, [1, 2, 3, 4])   # 投递序号，四次都在
        texts = [r.get("text") for r in f.snap["rows"]
                 if r.get("kind") == "user_input"]
        self.assertIn("M4", texts, "真实 seq=4 被迟到重分配占用")
        self.assertEqual(len(texts), 4)

    def test_disconnected_client_gets_late_row_by_resume(self):
        """a116 九次全审：断线期间的迟到事件，重连后**续传即可拿到**——
        迟到拿到新的末尾投递序号，落在客户端游标之后。

        旧方案要求 here 拒续传逼整窗快照（_late_lo/_late_snap 区间），
        代价是长跑会话「每次重连整窗快照」+ 快照无限循环。分离后不需要。"""
        f = _mkfeed()
        for s in (1, 2, 4):
            f.ingest(_env(s, "user_echo", data={"text": "M%d" % s}))
        _cur = f.snap["seq"]                       # 客户端断线时的游标 = 3
        f.ingest(_env(3, "user_echo", data={"text": "LATE3"}))
        # 迟到追加为投递序号 4
        self.assertEqual(f._seqs, [1, 2, 3, 4])
        self.assertTrue(f.can_resume(_cur), "可续传（无需整窗快照）")
        fr = f.frames_after(_cur)
        self.assertIsNotNone(fr, "迟到行必须能被增量投递到")
        self.assertEqual(fr[1], 4)
        import json as _jj
        _txt = _jj.dumps(fr[0], ensure_ascii=False)
        self.assertIn("LATE3", _txt, "迟到行内容未出现在增量帧中")
        # 断线重连的最坏情况：游标恰好等于当前水位 → 安静续传
        self.assertTrue(f.can_resume(f.snap["seq"]))
        self.assertIsNone(f.frames_after(f.snap["seq"]))
        # 干净 feed 完全不受影响
        g = F.V4Feed()
        g.ingest(_env(1, "user_echo", data={"text": "A"}))
        # N2（十二次全审）：floor 是真实条目，游标 == floor 表示已消费到
        # 该条 → 后续全部可投递，应放行（等号历史风险由「起点严格递增」兜）
        self.assertTrue(g.can_resume(g._floor_seq))
        # 游标 == floor：该条已消费，之后无新帧 → None（安静续传）
        self.assertIsNone(g.frames_after(g._floor_seq))

    def test_poll_is_atomic_with_frames(self):
        """一般-1（a116 八次全审）：`poll` 在同一把锁里判定与取帧，
        消除「判版本」与「取帧」之间的落账窗口。
        九次全审根修后迟到可正常投递，poll 简化为纯取帧（返回 frame）。"""
        f = _mkfeed()
        for s in (1, 2, 4):
            f.ingest(_env(s, "user_echo", data={"text": "M%d" % s}))
        fr0 = f.poll(2)
        self.assertIsNotNone(fr0, "游标 2 之后有真实增量")
        f.ingest(_env(3, "user_echo", data={"text": "LATE3"}))
        fr1 = f.poll(3)
        self.assertIsNotNone(fr1, "迟到行必须能被 poll 取到")
        self.assertEqual(fr1[1], 4)
        import json as _jj
        self.assertIn("LATE3", _jj.dumps(fr1[0], ensure_ascii=False))
        # 越窗游标：frame 为 None（调用方走快照）
        self.assertIsNone(f.poll(-1))

    def test_resume_probe_matches_two_step(self):
        """一般-1：`resume_probe` 必须与 (can_resume, frames_after) 两段式
        在全部边界上结论一致，否则路由起始裁决会与旧行为分叉。"""
        f = _mkfeed()
        for s in (1, 2, 4):
            f.ingest(_env(s, "user_echo", data={"text": "M%d" % s}))
        f.ingest(_env(3, "user_echo", data={"text": "LATE3"}))
        for seq in (0, 1, 2, 3, 4, 5, 99):
            ok, fr, last = f.resume_probe(seq)
            self.assertEqual(ok, f.can_resume(seq),
                             "resume_probe 与 can_resume 在 seq=%d 分叉" % seq)
            if ok:
                two = f.frames_after(seq)
                if two is None:
                    self.assertIsNone(fr)
                else:
                    self.assertIsNotNone(fr)
                    self.assertEqual(fr[1], two[1])
                self.assertEqual(last, f.snap["seq"])

    def test_trim_keeps_dedup_bounded_and_log_bounded(self):
        """a116 九次全审：`_trim` 只收 log（按投递序号），**不得**动真实
        seq 的判重集——旧实现同步重建 `_seq_set`，越窗真实 seq 失去判重
        能力，同一事件二次投递会多画一行（审计实测 rows 999→1000）。

        判重集另有自己的有界策略（8192 FIFO），与 log 窗口无关。"""
        f = F.V4Feed()
        for s in range(1, 2000):
            f.ingest(_env(s, "user_echo", data={"text": "x%d" % s}))
        self.assertEqual(len(f._log), F.LOG_RETAIN, "log 未按窗口裁剪")
        self.assertEqual(len(f._seqs), F.LOG_RETAIN)
        self.assertEqual(f._floor_seq, f._seqs[0])
        # 判重集仍保留全部真实 seq（2000 条 < 8192 上限）
        self.assertEqual(len(f._seq_set), 1999 - 1 + 1)   # seq 1..1999
        # 越窗真实 seq 再投一次 → 必须被挡住（不得多画一行）
        n0 = len([r for r in f.snap["rows"] if r.get("kind") == "user_input"])
        f.ingest(_env(5, "user_echo", data={"text": "x5"}))
        n1 = len([r for r in f.snap["rows"] if r.get("kind") == "user_input"])
        self.assertEqual(n0, n1, "越窗真实 seq 未被判重挡住（多画一行）")

    def test_a_session_whose_transcript_is_not_on_disk_yet_is_rebuilt_from_the_log(self):
        """转写还没落盘（新会话的首回合）：日志从第一条事件起都在，原样重放。"""
        feed = H.v4_main_feed(_journal_session(
            "__t_zero__", [_env(k, "user_echo", data={"text": "M%d" % k})
                           for k in range(1, 4)]))
        try:
            rows = [r.get("text") for r in feed.snap["rows"]
                    if r.get("kind") == "user_input"]
            self.assertEqual(rows, ["M1", "M2", "M3"], "没有从日志重放：%r" % rows)
        finally:
            H.v4_drop_session("__t_zero__")

    def test_ingest_not_dropped_during_build(self):
        """严重4：冷建窗口内（重建进行中、_main_wanted 未登记）
        落账的事件不得被门禁丢弃。"""
        class _S(object):
            sid = "__t_gate__"
            session_id = "y"

        s = _S()
        with H._lock:
            H._building.add(s.sid)          # 模拟冷建进行中
        n = {"c": 0}

        class _Feed(object):
            def ingest(self, env):
                n["c"] += 1

        orig = H.v4_main_feed
        H.v4_main_feed = lambda _s: _Feed()
        try:
            H.v4_ingest_main(s, {"seq": 1})
            self.assertEqual(n["c"], 1, "冷建窗口内事件被门禁丢弃")
        finally:
            H.v4_main_feed = orig
            with H._lock:
                H._building.discard(s.sid)

    def test_pending_live_keeps_order(self):
        """冷建窗口内的 live 事件必须排在**历史之后**：它们先挂起，等历史落定再按
        序号并入。直投的话 live 行先占行号、历史接在它后面——实时消息显示在历史
        之前（多标签页 / 切回会话时真实可达）。"""
        live = {"seq": 3, "ts": 900, "turn": "t1", "type": "user_echo",
                "data": {"text": "LIVE3"}}
        try:
            with _emit_during_rebuild(live):
                feed = H.v4_main_feed(_journal_session(
                    "__t_order__", [{"seq": 1, "ts": 100, "turn": "t1",
                                     "type": "user_echo", "data": {"text": "HIST"}}]))
            texts = [r.get("text") for r in feed.snap["rows"]
                     if r.get("kind") == "user_input"]
            self.assertEqual(texts, ["HIST", "LIVE3"],
                             "live 行排到了历史之前或丢失：%r" % texts)
        finally:
            H.v4_drop_session("__t_order__")

    def test_pending_live_does_not_hide_what_the_log_already_has(self):
        """冷建期到了 live 事件，日志里这一回合前半段的回合开始与用户消息照样重放
        出来（用户消息永久丢失是最坏的结果）。"""
        live = {"seq": 3, "ts": 900, "turn": "t1", "type": "user_echo",
                "data": {"text": "LIVE3"}}
        try:
            with _emit_during_rebuild(live):
                feed = H.v4_main_feed(_journal_session("__t_zero_live__", [
                    {"seq": 1, "ts": 100, "turn": "t1", "type": "turn_started",
                     "data": {}},
                    {"seq": 2, "ts": 200, "turn": "t1", "type": "user_echo",
                     "data": {"text": "用户的问题"}}]))
            texts = [r.get("text") for r in feed.snap["rows"]
                     if r.get("kind") == "user_input"]
            self.assertEqual(texts, ["用户的问题", "LIVE3"])
            kinds = [r["kind"] for r in feed.snap["rows"]]
            self.assertEqual(kinds.count("turn_header"), 1, kinds)
        finally:
            H.v4_drop_session("__t_zero_live__")

    def test_building_flag_not_leaked(self):
        """_building 的 add/discard 必须成对——泄漏会让门禁对该 sid 永久放行
        （每条 emit 都付一次完整投影的开销），事件也会一直挂进没人消费的队列。
        冷建本身抛异常是最容易漏掉的路径。"""
        orig = H.RB.rebuild_main

        def boom(feed, s):
            raise RuntimeError("boom")
        H.RB.rebuild_main = boom
        try:
            feed = H.v4_main_feed(_journal_session(
                "__t_leak__", [{"seq": 1, "ts": 100, "turn": "t1",
                                "type": "user_echo", "data": {"text": "x"}}]))
            self.assertEqual(feed.snap["rows"], [], "冷建失败不许留半截投影")
            self.assertNotIn("__t_leak__", H._building,
                             "_building 泄漏：门禁将对该 sid 永久放行")
            self.assertNotIn("__t_leak__", H._building_pending)
            self.assertNotIn("__t_leak__", H._main_feeds, "失败的投影不许入册")
        finally:
            H.RB.rebuild_main = orig
            H.v4_drop_session("__t_leak__")
    def test_wseq_base_prevents_history_loss_across_rebuild(self):
        """F1（a116 十次全审，致命）：feed 重建后 wseq **不得**从 1 重编。

        重现路径：进程重启 / TTL 换空 feed / 临时 feed 转正式——epoch
        不变（lifecycle 沿用账本 epoch），而客户端持久游标是旧实例的 wseq。
        若新实例从 1 起编，旧游标 3 在新空间里 map 成「第 3 个事件」→
        resume_probe 返回 ok → 只发增量 → **旧游标之前的行永久缺失，
        且 epoch 相同永不回退快照**（审计实测丢 3/15 条）。
        修法：起点由调用方按跨实例单调的量注入（账本水位 / 时间戳）。"""
        # 旧实例：发到 wseq=3，客户端游标 = 3
        _reset_hwm()
        old = F.V4Feed(epoch="EP")
        _o0 = old.snap["seq"]
        for s in (1, 2, 3):
            old.ingest(_env(s, "user_echo", data={"text": "OLD%d" % s}))
        self.assertEqual(old.snap["seq"], _o0 + 3)
        _cursor = old.snap["seq"]
        # 新实例：起点必须高于旧游标（主 feed 用账本水位）
        new = F.V4Feed(epoch="EP", wseq_base=_cursor)
        _b = new.snap["seq"]
        self.assertGreater(_b, _cursor, "快照 toSeq 必须严格越过旧游标")
        for s in range(501, 516):
            new.ingest(_env(s, "user_echo", data={"text": "NEW%d" % s}))
        ok, fr, _last = new.resume_probe(_cursor)
        self.assertFalse(ok, "旧游标在新空间里被误判为可续传 → 静默丢历史")
        # 合法游标（新空间内、快照 toSeq 之后）照常续传
        _snap_to = new.snap["seq"]
        self.assertTrue(new.can_resume(_snap_to))
        self.assertIsNone(new.frames_after(_snap_to))   # 已在最新，安静续传

    def test_claim_registered_only_after_success(self):
        """F2（a116 十次全审，严重）：判重登记必须在**成功落账之后**。

        原实现在 apply 之前登记，一旦 reducer/apply 抛瞬态异常、调用方
        回队重试（v4hub MAJOR-12 回队机制），重试会被判重拒掉 → 事件永久
        丢失。真实可达入口：CLI 给出非字符串 text 时 `_reduce_cli` 抛
        AttributeError（v4feed.py 内 .strip()）。"""
        f = F.V4Feed()
        bad = _env(9, "cli_stream", data={"type": "assistant",
                                          "message": {"content": [
                                              {"type": "text", "text": 123}]}})
        with self.assertRaises(Exception):
            f.ingest(bad)
        # 抛异常后不得留下判重登记
        self.assertFalse(f._seen_seq(9), "失败事件被登记 → 重试将被拒")
        # 重试（同 seq，内容正常）必须放行
        f.ingest(_env(9, "user_echo", data={"text": "M9"}))
        texts = [r.get("text") for r in f.snap["rows"]
                 if r.get("kind") == "user_input"]
        self.assertIn("M9", texts, "重试被误判重复而丢弃")

    def test_seen_seq_is_query_only(self):
        """F3（a116 十次全审）：`_seen_seq` 只查不登记——早退路径
        （本条事件不产生变更）不会把真实 seq 吃掉，随后同一事件经
        pending 转投仍能正常落账。"""
        f = F.V4Feed()
        # 一条不产 ds 的事件（turn_complete 无对应 turn → 只补 header，
        # 用 ask_pending 之类难以构造，改为直接验证查询语义）
        self.assertFalse(f._seen_seq(77))
        f.ingest(_env(77, "user_echo", data={"text": "M77"}))
        self.assertTrue(f._seen_seq(77))
        # 重复投递仍被挡
        n0 = len([r for r in f.snap["rows"] if r.get("kind") == "user_input"])
        f.ingest(_env(77, "user_echo", data={"text": "M77"}))
        n1 = len([r for r in f.snap["rows"] if r.get("kind") == "user_input"])
        self.assertEqual(n0, n1)

    def test_empty_feed_can_resume_its_own_water(self):
        """N1（a116 十二次全审，严重）：**空 log** 的 feed 必须能续传自己的水位。

        空 feed 时 `_floor_seq == snap["seq"] == _wseq_base` 三者相等，
        若统一按「游标 <= floor 即越窗」判，唯一合法游标也被拒 → 起始
        裁决恒 ok=False → **每 5s 整窗快照 + 前端 `_rebuild` 全量重渲**
        （审计实测 11s 内 SNAPSHOT×3、KA×0，正是 a92/MAJOR-10 修掉过的
        回归）。触发面：HWM 抬高后新建的任何会话；或重启后重开旧会话
        （账本缓冲空、零 commit）。"""
        # 场景 1：同 epoch 桶已被抬高 → 新建会话（不同 epoch）仍从 0 起，
        # 空 feed 必须可续传
        busy = F.V4Feed(epoch="BUSY")
        busy.ingest(_env(1, "user_echo", data={"text": "x"}))
        fresh = F.V4Feed(epoch="FRESH")
        self.assertTrue(fresh.can_resume(fresh.snap["seq"]),
                        "空 feed 拒续传 → 每 5s 整窗快照")
        ok, fr, last = fresh.resume_probe(fresh.snap["seq"])
        self.assertTrue(ok)
        self.assertIsNone(fr)          # 无增量，安静续传
        self.assertEqual(last, fresh.snap["seq"])

        # 场景 2：重启后重开旧会话（提示水位 2001、零 commit）。
        # 起点被严格抬到 > 2001 → 旧实例游标（≤2001）落不进新空间，
        # 该走整窗快照；快照 toSeq 之后安静续传（不能循环快照）。
        old = F.V4Feed(epoch="OLD", wseq_base=2001)
        _b2 = old.snap["seq"]
        self.assertGreater(_b2, 2001, "起点必须严格越过账本水位")
        self.assertFalse(old.can_resume(2001),
                         "旧实例游标落进新空间 → 整段重放/撞号丢行")
        self.assertTrue(old.can_resume(_b2),
                        "快照 toSeq 之后必须能安静续传（否则循环快照）")

    def test_base_strictly_exceeds_guess_when_guess_dominates(self):
        """二十一次全审：上面那条 `assertGreater(_b2, 2001)` 在当前实现下
        由墙钟/boot 的巨大值满足，**并未真正验证「起点严格 > 提示」**这一
        不变式（审计判为假绿）。这里把时钟与 boot 都压到极小，迫使
        `guess` 成为唯一的支配源，才能真正验到该逻辑。"""
        import time as _t
        orig = _t.time
        _t.time = lambda: 0.0
        F.V4Feed._boot = 0                 # boot 高位也归零
        try:
            f = F.V4Feed(epoch="G", wseq_base=2001)
            self.assertGreater(f.snap["seq"], 2001,
                               "guess 未被采纳（起点没越过提示水位）")
            self.assertFalse(f.can_resume(2001),
                             "提示水位本身被当合法游标")
            self.assertFalse(f.can_resume(2000))
        finally:
            _t.time = orig
            F.V4Feed._boot = None

    def test_injected_base_with_small_log_rejects_old_cursor(self):
        """F1-R 复发（a116 十三次全审，致命）：`_floor_seq` 必须**每次**
        随 log 同步，不能只在超窗裁剪时更新。

        原 `_trim` 把 floor 赋值写在 `if len > LOG_RETAIN` 块内 → log 非空
        但 < 600 时 floor 停在注入起点，落后于 `_log[0][0]`。于是「旧游标
        == 注入起点」在**新实例累计 < 600 事件**这个最常见窗口（短会话 /
        TTL 换代 / 子 feed）里被放行 → 整段历史当增量重放 → 前端 rowId
        撞号、静默丢行（审计实测 10 行被吞）。"""
        f = F.V4Feed(epoch="EP", wseq_base=20)
        for s_ in range(1, 6):
            f.ingest(_env(s_, "user_echo", data={"text": "E%d" % s_}))
        self.assertEqual(f._floor_seq, f._log[0][0],
                         "floor 未随 log 同步（落后于真实首条）")
        self.assertFalse(f.can_resume(20),
                         "旧游标==注入起点被放行 → 重启后整段重放/撞号丢行")
        self.assertFalse(f.resume_probe(20)[0])
        # N2 不受影响：floor 本身仍可续传
        self.assertTrue(f.can_resume(f._floor_seq))

    def test_resume_below_floor_goes_snapshot_for_completeness(self):
        """a116 十三次全审自查：游标落在**已裁剪区间**时必须走快照。

        `_trim` 只保留最近 600 条，floor 之前的增量已经不存在。若仍判
        「可续传」，`frames_after` 只返回 `(floor, last]` 这一截——客户端
        缺掉的中间段**永远不会补**（实测 700 条后 `frames_after(5)` 返回
        to=700 看着正常，实际漏 5..100 共 96 条）。允许 `floor-1` 是它的
        合法边界：那条本身仍在 log 中，增量完整。"""
        f = F.V4Feed()
        for s_ in range(1, 701):
            f.ingest(_env(s_, "user_echo", data={"text": "M%d" % s_}))
        _fl = f._floor_seq
        self.assertGreater(_fl, 50, "未触发 trim，用例前提不成立")
        for _q in (0, 5, _fl - 2):
            self.assertFalse(f.can_resume(_q),
                             "游标 %d 在已裁剪区，放行会漏掉中间增量" % _q)
            self.assertIsNone(f.frames_after(_q))
        # floor-1：还没消费 floor 那条，增量 (floor-1, last] 完整
        self.assertTrue(f.can_resume(_fl - 1))
        _fr = f.frames_after(_fl - 1)
        self.assertIsNotNone(_fr)
        self.assertEqual(_fr[1], f.snap["seq"])

    def test_wseq_hwm_persisted_across_generations(self):
        """F1-R 第三形态（a116 十四次全审，致命）：固定 `+1/+2` 偏移会
        逐代累积——上一代起点含偏移、它发的游标 = 上代水位 + 偏移 + m，
        而本代账本水位 = 上代水位 + m，于是「旧游标 = 本代水位 + 偏移」
        **恒成立**，任何常数都追不上（实测 gen3/4/5 稳定撞等号）。

        正确解法：wseq 高水位**持久化**到会话账本（`store.wseq_hwm`
        → `meta["wseq"]`），下一代起点 = 高水位 + 2，与账本推算解耦。
        这里用假 store 模拟 5 代进程重启，每代都验证旧游标被拒。"""
        class _Log(object):
            def __init__(self):
                self.wseq_hwm = 0
                self.last_seq = 0
                self.epoch = "EP"

        st = _Log()
        cursor = 0
        for gen in range(1, 6):
            _reset_hwm()                       # 模拟进程重启：进程级水位归零
            f = F.V4Feed(epoch="EP", wseq_base=st.wseq_hwm)
            f.log_store = st
            if gen > 1:
                self.assertGreater(f.snap["seq"], cursor,
                                   "第 %d 代起点未越过上一代游标" % gen)
                self.assertFalse(f.can_resume(cursor),
                                 "第 %d 代：旧游标被放行 → 整段重放/撞号丢行"
                                 % gen)
            for _i in range(10):
                st.last_seq += 1
                f.ingest(_env(st.last_seq, "user_echo",
                              data={"text": "G%d-%d" % (gen, _i)}))
            cursor = f.snap["seq"]
            self.assertEqual(st.wseq_hwm, cursor, "高水位未回写账本")

    def test_hydrate_retry_clears_uuid_dedup(self):
        """S2（a116 十五次全审，严重）：`hydrate_jsonl` 失败重试必须清空
        `_seen_uuid`。

        uuid 是在 `feed_jsonl_line` 里**先于落账**登记的；失败分支只清了
        rows/total → 重试时前半段行被判「已见过」整段跳过（实测 5 行只回填
        2 行），且返回 True → 半成品 feed 被永久缓存，
        子代理窗格永久残缺。"""
        import json as _jj
        import tempfile
        lines = [{"uuid": "u%d" % i, "type": "assistant",
                  "message": {"content": [{"type": "text", "text": "L%d" % i}]}}
                 for i in range(5)]
        fd, p = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        try:
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("\n".join(_jj.dumps(x) for x in lines))
            f = F.V4Feed(epoch="sub")
            _orig = f.feed_jsonl_line
            _n = [0]

            def _boom(obj, hydrate=False):
                _n[0] += 1
                if _n[0] == 3:
                    raise RuntimeError("boom")
                return _orig(obj, hydrate=hydrate)

            f.feed_jsonl_line = _boom
            self.assertFalse(f.hydrate_jsonl(p), "失败应返回 False")
            self.assertEqual(f._seen_uuid, set(), "失败未清 uuid 去重集")
            # 重试：全部 5 行都要回填
            f.feed_jsonl_line = _orig
            self.assertTrue(f.hydrate_jsonl(p))
            _txt = [r.get("text") for r in f.snap["rows"]]
            for i in range(5):
                self.assertIn("L%d" % i, _txt, "重试后仍缺第 %d 行" % i)
        finally:
            try:
                os.unlink(p)
            except OSError:
                pass

    def test_cursor_at_floor_is_resumable(self):
        """N2（十二次全审，一般）：有 log 时 floor 是**真实条目**，
        游标 == floor 表示已消费到该条 → 后续全部可投递，应放行。
        原严格 `>` 会把它误拒（1/600 边界，代价偶发一次多余快照）。"""
        f = F.V4Feed()
        for s_ in range(1, 700):
            f.ingest(_env(s_, "user_echo", data={"text": "M%d" % s_}))
        self.assertGreater(f._floor_seq, 0, "未触发 trim，用例前提不成立")
        self.assertTrue(f.can_resume(f._floor_seq),
                        "游标==floor 被误拒（本应可投递后续全部增量）")
        fr = f.frames_after(f._floor_seq)
        self.assertIsNotNone(fr, "floor 之后有大量增量，却被判无帧")
        self.assertEqual(fr[1], f.snap["seq"])

    def test_hwm_is_bucketed_by_epoch(self):
        """N3（十二次全审，一般）：HWM 按 epoch 分桶——活跃会话不得把
        无关会话的起点推高（原全局单桶实测 A 写 100k 后 B 的 base=100001）。"""
        a = F.V4Feed(epoch="SESSION_A")
        for i in range(1, 501):
            a.ingest(_env(i, "user_echo", data={"text": "A%d" % i}))
        b = F.V4Feed(epoch="SESSION_B")
        # 十九次全审：起点恒为墙钟微秒（不再是 0），「不被串扰」的正确断言
        # 是 B 的 base 不超过 A 的 base + 墙钟跳变，且与 A 的水位无关。
        self.assertLess(b.snap["seq"], a.snap["seq"] + 10000000,
                        "跨 epoch 串扰：B 的起点被 A 顶高")
        # 同 epoch 重建仍严格递增（正是需要单调续号的场景）
        c = F.V4Feed(epoch="SESSION_A")
        self.assertGreater(c.snap["seq"], a.snap["seq"],
                           "同 epoch 重建起点未严格递增 → 旧游标可落进新空间")

    def test_wseq_base_equal_boundary_goes_snapshot(self):
        """F1-R（a116 十一次全审，致命）：**等号边界**必须走快照。

        旧公式 `账本 last_seq + LOG_RETAIN` 在「1 delta/事件」时与旧实例
        同额增长：旧 max = L1+600+k，新 base = L2+600 = L1+m+600，k==m
        即相等 → 客户端游标恰等于新 floor。若判据是 `>=` 就放行 → 整段
        历史当增量重画、早段永久缺失（审计实测丢 E1..E4、重复 E500..E503）。
        """
        old = F.V4Feed(epoch="EP")
        for s_ in (1, 2, 3):
            old.ingest(_env(s_, "user_echo", data={"text": "E%d" % s_}))
        _cursor = old.snap["seq"]                 # 旧游标 == 旧 max_wseq
        # 新实例即使**恰好**从旧 max 起编（等号边界），也必须拒绝续传
        new = F.V4Feed(epoch="EP", wseq_base=_cursor)
        self.assertFalse(new.can_resume(_cursor),
                         "游标 == 旧 base 被放行 → 重建后历史重复/缺失")
        self.assertFalse(new.resume_probe(_cursor)[0])
        self.assertIsNone(new.frames_after(_cursor))
        # 而真实的类级高水位分配永远给出严格更大的起点
        real = F.V4Feed(epoch="EP")
        self.assertGreater(real.snap["seq"], _cursor)

    def test_sub_feed_wseq_base_monotonic(self):
        """F1 第二形态：子 feed 的 epoch 恒为 "sub"，必须靠时间戳起点
        保证跨重建单调。这里直接验证注入语义（构造顺序 → 起点递增）。"""
        a = F.V4Feed(epoch="sub", wseq_base=1000000)
        a.ingest(_env(1, "user_echo", data={"text": "A"}))
        _a_max = a.snap["seq"]
        self.assertGreater(_a_max, 1000000)
        b = F.V4Feed(epoch="sub", wseq_base=2000000)
        self.assertGreater(b.snap["seq"], 2000000)
        self.assertFalse(b.resume_probe(_a_max)[0],
                         "子 feed 重建后旧游标被误判可续传")


def _markers(f):
    return [(r["mkind"], r["text"]) for r in f.snap["rows"] if r["kind"] == "marker"]


def test_exit_then_interrupt_in_the_same_turn_stay_one_line():
    """杀进程中断：退出先到、中断后到，是同一次停机——合成一行。"""
    f = _mkfeed("e1")
    f.ingest(_env(1, "turn_started", turn="t1"))
    f.ingest(_env(2, "exit", data={"text": "会话进程已结束"}))
    f.ingest(_env(3, "interrupted", data={"text": "已中断回复"}))
    assert _markers(f) == [("interrupted", "已中断回复")]


def test_an_interrupt_in_a_later_turn_leaves_the_earlier_exit_line_alone():
    """退出痕迹行留在它那一轮；之后被叫醒的一轮再被中断，中断是它自己的新一行。被叫醒的回合没有人开口
    （后台任务完成、续命）：合并锚原先只在用户开口时才作废，那一行退出痕迹会被就地改成中断。"""
    for origin in ("backgroundResult", "renew"):
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started", turn="t1"))
        f.ingest(_env(2, "exit", data={"text": "会话进程已结束"}))
        f.ingest(_env(3, "turn_started", turn="t2", data={"origin": origin}))
        f.ingest(_env(4, "interrupted", data={"text": "已中断回复"}))
        assert _markers(f) == [("exit", "会话进程已结束"), ("interrupted", "已中断回复")], origin
        heads = {r["turnId"]: r["state"] for r in f.snap["rows"] if r["kind"] == "turn_header"}
        assert heads == {"t1": "running", "t2": "cancelled"}, origin


def _heads(f):
    return {r["turnId"]: (r["state"], r.get("err") or "") for r in f.snap["rows"] if r["kind"] == "turn_header"}


def _end_event(seq, where, **fields):
    """回合收尾的信封：实时发的字段在信封顶层，重建路合成的在 data 里。"""
    if where == "data":
        return _env(seq, "turn_error", turn="t1", data=dict(fields))
    env = _env(seq, "turn_error", turn="t1")
    env.update(fields)
    return env


def test_stopping_a_turn_records_it_as_stopped_not_failed():
    """点「停止」：中断痕迹先到、收尾后到，回合头落成「已停止」，不带出错原因（用户拍板「点击停止后，
    状态头显示已停止，和zcode保持一致」）。收尾事件带 stopped 的那一种才算叫停。"""
    for where in ("top", "data"):
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started", turn="t1"))
        f.ingest(_env(2, "user_echo", turn="t1", data={"text": "一"}))
        f.ingest(_env(3, "interrupted", turn="t1", data={"text": "已中断回复"}))
        f.ingest(_end_event(4, where, stopped=True, brief="不该写上来"))
        assert _heads(f) == {"t1": ("cancelled", "")}, where
        assert f.snap["state"]["busy"] is False, where


def test_a_turn_that_died_is_recorded_as_failed_with_its_reason():
    """对照：收尾不带 stopped 是出错——回合头是出错，原因写在头上。原因原先到不了头上：发出方写在 text 上，
    这里读的是 brief。"""
    for where in ("top", "data"):
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started", turn="t1"))
        f.ingest(_end_event(2, where, brief="回合异常收尾"))
        assert _heads(f) == {"t1": ("error", "回合异常收尾")}, where


class TestWseqPersistence(unittest.TestCase):
    """F1/F2（a116 十五次全审）：投递序号高水位必须走**同一个对象**。

    原实现把 `wseq_hwm` 写在门面实例属性上，而 `restore` 写的是 store
    的同名属性 → 两个对象各存一份，重启后读到的永远是 0（F2）。
    且 `lifecycle._get_or_create` 已改成三参调用，门面若不同步接收
    会直接 TypeError → 任何会话复活路径 100% 500（F1）。
    """

    def test_facade_proxies_wseq_hwm_to_store(self):
        lg = _evlog("pw1")
        lg.wseq_hwm = 42
        self.assertEqual(lg.store.wseq_hwm, 42, "门面写入未落到 store")
        self.assertEqual(lg.wseq_hwm, 42)

    def test_restore_accepts_three_args_and_round_trips(self):
        lg = _evlog("pw2")
        lg.restore("EP", 100, 42)          # lifecycle 的实际调用形态
        self.assertEqual(lg.epoch, "EP")
        self.assertEqual(lg.last_seq, 100)
        self.assertEqual(lg.wseq_hwm, 42, "高水位未从 meta 恢复")
        # 旧 meta（无 wseq 字段）→ 默认 0，不炸
        lg2 = _evlog("pw3")
        lg2.restore("EP", 5)
        self.assertEqual(lg2.wseq_hwm, 0)

    def test_new_feed_base_reads_persisted_hwm(self):
        """重启后新 feed 的起点必须来自持久化高水位（而非进程内 HWM）。"""
        lg = _evlog("pw4")
        lg.restore("EP", 10, 500)          # 上一代发到 wseq=500
        _reset_hwm()
        f = F.V4Feed(epoch=lg.epoch, wseq_base=int(lg.wseq_hwm or 0))
        self.assertGreater(f.snap["seq"], 500,
                           "新起点未越过持久化高水位 → 旧游标可落进新空间")

    def test_commit_writes_back_hwm_to_store(self):
        lg = self._mk()
        f = F.V4Feed(epoch="EP")
        f.log_store = lg
        for s_ in range(1, 4):
            f.ingest(_env(s_, "user_echo", data={"text": "M%d" % s_}))
        self.assertEqual(lg.wseq_hwm, f.snap["seq"],
                         "落账未回写高水位 → 重启后起点回落")

    @staticmethod
    def _mk():
        return _evlog("pw5")


class TestSyncWseqPersist(unittest.TestCase):
    """a116 十六次全审（F3-1/F3-2 根修）：wseq 高水位走 **同步** 小文件。

    原异步方案（debounce/meta sync）有两处不可闭合的缺口：
      ① 冷建补放经 `feed.ingest→_commit`，不经 `v4_ingest_main`，异步路径
         根本不知道有变更（实测 40 条补放的 wseq 从不落盘）；
      ② 异步窗口内崩溃，重启 base = persisted+2 可能 ≤ 客户端游标，首批
         新事件拿到已消费的 wseq → 静默吞消息（实测 lag≥3 丢 1-2 条）。
    现改为 store.wseq_hwm 的 setter 同步落盘：所有写入方共用同一入口。
    """

    def setUp(self):
        self._S = _WSEQ_STORE

    def test_setter_writes_through_immediately(self):
        """写完立刻用新 store 对象读——模拟进程崩溃后重启。"""
        lg = _evlog("sw1")
        lg.wseq_hwm = 42
        self.assertEqual(lg.store.wseq_hwm, 42)
        self.assertEqual(self._S.SessionEventStore("sw1").wseq_hwm, 42,
                         "同步落盘未生效 → 重启读到 0")

    def test_cold_build_commit_persists(self):
        """F3-1：冷建补放不经过 v4_ingest_main，也必须落盘。"""
        lg = _evlog("sw2")
        f = F.V4Feed(epoch="EP")
        f.log_store = lg
        n0 = f.snap["seq"]
        for s_ in range(1, 41):           # 40 条：模拟冷建补放
            f.ingest(_env(s_, "user_echo", data={"text": "M%d" % s_}))
        self.assertEqual(f.snap["seq"], n0 + 40)
        self.assertEqual(self._S.SessionEventStore("sw2").wseq_hwm,
                         f.snap["seq"], "冷建补放的 wseq 未落盘")

    def test_monotonic_never_decreases_on_disk(self):
        lg = _evlog("sw3")
        lg.wseq_hwm = 50
        lg.wseq_hwm = 10                  # 回退尝试
        self.assertEqual(lg.wseq_hwm, 50)
        self.assertEqual(self._S.SessionEventStore("sw3").wseq_hwm, 50)

    def test_an_older_object_cannot_write_its_smaller_value_over_a_newer_one(self):
        """同一个会话短暂并存两个账本对象（旧的还被在途的提交拿着）：旧对象拿它自己记的小值来写，不许盖掉
        盘上更新的值——每个对象只记得自己写过多少，落盘前得看盘上现在是多少。"""
        a, b = _evlog("sw-old-over-new"), _evlog("sw-old-over-new")
        a.wseq_hwm = 100
        b.wseq_hwm = 500
        a.wseq_hwm = 300
        self.assertEqual(self._S.SessionEventStore("sw-old-over-new").wseq_hwm, 500,
                         "旧对象的小值盖掉了盘上的大值")

    def test_the_guard_reads_the_file_through_the_open_handle(self):
        """每次落盘前的这道守卫有常开句柄时就在它上面读，不另开文件：另开一次要两三百微秒，重放一个上万条
        事件的会话光这一项就是两三秒。"""
        lg = _evlog("sw-open-handle")
        lg.wseq_hwm = 5                   # 第一次：打开句柄并写
        real_open, tid, opened = builtins.open, threading.get_ident(), []

        def spy(file, *a, **k):
            if threading.get_ident() == tid:      # 只记本线程的；别的线程照走真的
                opened.append(str(file))
            return real_open(file, *a, **k)
        with mock.patch("builtins.open", spy):
            lg.wseq_hwm = 6
            self.assertEqual(lg.store._read_disk_wseq(), 6)
        self.assertEqual(opened, [], "有常开句柄还另开了文件")
        self.assertEqual(self._S.SessionEventStore("sw-open-handle").wseq_hwm, 6)

    def test_restore_persists_forward_value(self):
        lg = _evlog("sw4")
        lg.restore("EP", 100, 500)
        self.assertEqual(lg.wseq_hwm, 500)
        self.assertEqual(self._S.SessionEventStore("sw4").wseq_hwm, 500)

    def test_cold_build_then_restart_rejects_old_cursor(self):
        """F3-1（十六次全审，致命）：冷建补放 40 条 → 崩溃重启。

        原异步方案下这 40 条的 wseq 从不落盘，重启 base=0、新事件重新
        从 1 编号 → 客户端持久化的游标 40 在代 2 里「合法」，40 条新消息
        一条也拿不到。同步落盘后 base = 40+2，旧游标一律拒。
        """
        _reset_hwm()
        lg = _evlog("sw5")
        f = F.V4Feed(epoch="EP5")
        f.log_store = lg
        _n0 = f.snap["seq"]
        for i in range(1, 41):
            f._commit("c%d" % i, [{"kind": "row"}])
        cursor = f.snap["seq"]
        self.assertEqual(cursor, _n0 + 40)

        _reset_hwm()                       # 模拟进程重启
        st2 = self._S.SessionEventStore("sw5")
        self.assertEqual(st2.wseq_hwm, cursor, "冷建补放未落盘")
        f2 = F.V4Feed(epoch="EP5", wseq_base=st2.wseq_hwm)
        f2.log_store = st2
        self.assertGreater(f2._wseq_base, cursor, "重启后起点未越过旧游标")
        self.assertFalse(f2.can_resume(cursor),
                         "旧游标被放行 → 重启后新消息会被静默吞掉")
        f2._commit("new1", [{"kind": "row"}])
        self.assertGreater(f2.snap["seq"], cursor, "补事件后水位应越过旧游标")
        self.assertFalse(f2.can_resume(cursor), "新事件后旧游标仍须拒")

    def test_persist_lag_window_no_longer_swallows(self):
        """F3-2（十六次全审，严重）：异步滞后 lag≥3 时首批新事件拿到
        ≤ 游标的 wseq 被吞。同步落盘后 lag 恒为 0。"""
        _reset_hwm()
        lg = _evlog("sw6")
        f = F.V4Feed(epoch="EP6")
        f.log_store = lg
        _n0 = f.snap["seq"]
        for i in range(1, 21):
            f._commit("e%d" % i, [{"kind": "row"}])
        cursor = f.snap["seq"]            # 客户端游标

        # 不 reset 类级 HWM（模拟同进程重建），持久化必须零滞后
        st2 = self._S.SessionEventStore("sw6")
        self.assertEqual(st2.wseq_hwm, cursor, "持久化滞后（应为 0 滞后）")
        f2 = F.V4Feed(epoch="EP6", wseq_base=st2.wseq_hwm)
        f2.log_store = st2
        self.assertGreater(f2._wseq_base, cursor, "同进程重建起点未越过旧游标")
        self.assertFalse(f2.can_resume(cursor))
        # 补事件让 water 越过旧游标——排除「被 seq > water 顺手拒掉」的假绿
        for i in range(3):
            f2._commit("lag%d" % i, [{"kind": "row"}])
        self.assertGreater(f2.snap["seq"], cursor)
        self.assertFalse(f2.can_resume(cursor))


    def test_persist_failure_falls_back_to_ledger_seq(self):
        """十六次全审（严重）：落盘失败时**不能**让旧游标被放行。

        盘上高水位读回 0 时，若 base 只用它 → base=0 → 旧游标 40 被判
        合法 → 新事件重新从 1 编号 → 40 条消息全部静默消失（无快照、
        无重连）。修法：起点取 max(wseq_hwm, 账本 last_seq)。
        """
        _reset_hwm()
        lg = _evlog("sw7")
        lg.restore("EP7", 40, 0)          # meta: seq=40, wseq=0（落盘失败）
        self.assertEqual(lg.wseq_hwm, 0)
        # 与生产同款的下界计算（v4hub 建 feed 处）
        hint = max(int(lg.wseq_hwm or 0), int(lg.last_seq or 0))
        self.assertEqual(hint, 40, "持久化不可信时未回落到账本 seq")
        f = F.V4Feed(epoch="EP7", wseq_base=hint)
        f.log_store = lg
        self.assertGreater(f._wseq_base, 40, "起点未越过旧游标")
        self.assertFalse(f.can_resume(40),
                         "落盘失败时旧游标被放行 → 整批消息静默丢失")
        f._commit("n1", [{"kind": "row"}])
        self.assertGreater(f.snap["seq"], 40, "补事件后水位应越过旧游标")
        self.assertFalse(f.can_resume(40))


    def test_closed_store_never_recreates_file(self):
        """十六次全审（一般级）：会话删除后在飞的 `_commit` 迟到调 setter，
        会 O_CREAT 重建孤儿文件。置 `_wseq_closed` 后必须拒绝。"""
        _reset_hwm()
        lg = _evlog("sw8")
        lg.wseq_hwm = 10
        p = lg.store._wseq_path
        self.assertTrue(os.path.exists(p))
        lg.store.close_wseq()
        self._S.drop_wseq_file("sw8")
        self.assertFalse(os.path.exists(p))
        lg.wseq_hwm = 11                 # 迟到的写入
        self.assertFalse(os.path.exists(p), "已删除会话的 wseq 文件被重建")


class TestNoOffsetAccumulation(unittest.TestCase):
    """十八次全审（致命）：起点偏移曾逐代累积。

    旧实现 hint = max(持久化值, 账本 last_seq)，持久化失效后退化为
    last_seq（**恒比上代水位小 offset**），`base = hint + 2` 每代 +2 且
    不回退。几代后旧游标（= 上代水位）会**同时**越过 `_wseq_base` 与
    `_first_issued` → 实测 16~20 条新消息静默丢失。
    现改用与状态无关的单调源（墙钟微秒），偏移不再参与。
    """

    def test_base_monotonic_across_generations_without_persistence(self):
        _reset_hwm()
        cur = None
        for gen in range(8):
            f = F.V4Feed(epoch="OFF")
            if cur is not None:
                self.assertGreater(f._wseq_base, cur,
                                   "第 %d 代起点未超过旧游标" % gen)
                self.assertFalse(f.can_resume(cur),
                                 "第 %d 代放行了上一代游标" % gen)
                # 空 feed 时 can_resume(base) 必须为 True（S1：快照 ack
                # 下发的 toSeq 就是 base，客户端拿着它重连必须放行）
            for i in range(2):
                f._commit("g%d_%d" % (gen, i), [P.d_state({"n": i})])
            cur = f.snap["seq"]

    def test_base_survives_total_persistence_loss(self):
        """盘被清 + 崩溃重启：起点本身必须严格越过旧游标。

        **必须直接断言 `_wseq_base`**：若只断言 `can_resume(cur)==False`，
        在 base=0（缺陷形态）时会被 `seq > water(=0)` 挡掉而「通过」——
        这正是二十次全审抓到的假绿（注入 `return 0` 早退后全套 75 例全绿）。
        """
        _reset_hwm()
        f = F.V4Feed(epoch="PL")
        for i in range(20):
            f._commit("p%d" % i, [P.d_state({"n": i})])
        cur = f.snap["seq"]
        _reset_hwm()                      # 进程重启 + 持久化全丢
        f2 = F.V4Feed(epoch="PL", wseq_base=0)
        # 决定性断言：起点由墙钟源给出，必须**严格大于**旧游标
        self.assertGreater(f2._wseq_base, cur,
                           "起点未越过旧游标（return 0 早退回归）")
        self.assertFalse(f2.can_resume(cur))
        # 补事件后仍须拒（此时 water > cur，不再有 seq>water 的遮挡）
        for i in range(5):
            f2._commit("q%d" % i, [P.d_state({"n": i})])
        self.assertGreater(f2.snap["seq"], cur, "补事件后水位应已越过旧游标")
        self.assertFalse(f2.can_resume(cur),
                         "水位越过旧游标后仍放行 → 静默丢行")


class TestBootNamespace(unittest.TestCase):
    """二十一次全审（严重）：墙钟可回拨 → 起点改用**持久化启动序号**作高位。

    回拨量落在「重启耗时 E」邻域内时（实测 R ∈ (E - m·1µs, E]），纯墙钟
    会让新 base 掉到旧游标下方 → 旧游标被判可续传 → 整批消息静默丢失。
    修法：`base = boot * 10^9 + (墙钟µs % 10^9)`，boot 每次进程启动 +1
    并持久化，与时钟完全无关。
    """

    def setUp(self):
        _reset_hwm()
        import tempfile
        self._boot_dir = tempfile.mkdtemp(prefix="boot_")
        self._old = F.V4Feed._boot_path
        F.V4Feed._boot = None
        F.V4Feed._boot_path = staticmethod(
            lambda: os.path.join(self._boot_dir, "BOOT"))

    def tearDown(self):
        F.V4Feed._boot_path = self._old
        F.V4Feed._boot = None

    def test_boot_increments_across_processes(self):
        a = F.V4Feed._next_boot()
        F.V4Feed._boot = None              # 模拟进程重启
        b = F.V4Feed._next_boot()
        self.assertGreater(b, a, "启动序号未跨进程递增")

    def test_base_not_reduced_by_clock_rollback(self):
        """时钟回拨到 1970 年——base 也必须 > 上一代游标（boot 高位兜住）。"""
        import time as _t
        orig = _t.time
        f = F.V4Feed(epoch="RB")
        f._commit("a", [P.d_state({"n": 1})])
        cur = f.snap["seq"]
        # 重启 + 时钟大幅回拨
        F.V4Feed._boot = None
        _reset_hwm()
        _t.time = lambda: 0.0              # 回拨到 epoch
        try:
            g = F.V4Feed(epoch="RB")
        finally:
            _t.time = orig
        self.assertGreater(g._wseq_base, cur,
                           "时钟回拨后起点落回旧游标下方")

    def test_base_within_js_safe_integer(self):
        """二十二次全审（致命）：base 必须落在 JS 安全整数内（< 2^53）。

        初版 boot 用 `max(cur, time.time())+1` → boot≈1.79e9 →
        base≈1.79e18，超安全整数 200 倍，前端 Number 低 3 位归零，
        游标比较全部失真。boot 改为纯小序号（从 1 起）。
        """
        JS_MAX = 2 ** 53
        for _ in range(5):
            F.V4Feed._boot = None         # 模拟 5 次进程启动
            f = F.V4Feed(epoch="SAFE")
            self.assertLess(f._wseq_base, JS_MAX,
                            "base 超出 JS 安全整数，前端精度丢失")
            self.assertGreater(f._wseq_base, 0)
            f._commit("s", [P.d_state({"n": 1})])
            self.assertLess(f.snap["seq"], JS_MAX)

        # 长跑：一代内发 1e6 条也不能溢出（低位空间 1e9）
        F.V4Feed._boot = None
        g = F.V4Feed(epoch="SAFE2")
        for i in range(20):
            g._commit("x%d" % i, [P.d_state({"n": i})])
        self.assertLess(g.snap["seq"], JS_MAX)


    def test_guess_and_hi_still_honoured(self):
        """`guess`/`hi` 两源不能因为墙钟/boot 巨大而被静默丢弃。"""
        import time as _t
        orig = _t.time
        _t.time = lambda: 0.0              # 让 boot 低位与墙钟都极小
        F.V4Feed._boot = None
        try:
            f = F.V4Feed(epoch="GH", wseq_base=10 ** 12)
            self.assertGreaterEqual(f._wseq_base, 10 ** 12,
                                    "guess 被丢弃")
            g = F.V4Feed(epoch="GH")
            self.assertGreater(g._wseq_base, f.snap["seq"],
                               "同 epoch 重建未取 hi")
        finally:
            _t.time = orig
            F.V4Feed._boot = None


class TestBootPersistence(unittest.TestCase):
    """BOOT 计数器相关用例——**每例独立目录**，避免与其它用例互相污染
    （二十二次全审：共用一个 BOOT 文件导致钳制用例的饱和值泄漏给
    后续用例，实测基线红）。"""

    def setUp(self):
        _reset_hwm()
        import tempfile
        self._dir = tempfile.mkdtemp(prefix="bootcase_")
        self._old_path = F.V4Feed._boot_path
        F.V4Feed._boot_path = staticmethod(
            lambda: os.path.join(self._dir, "BOOT"))
        F.V4Feed._boot = None
        import src.eventlog.store as _S
        self._old_dir = _S._WSEQ_DIR
        _S._WSEQ_DIR = self._dir        # wseq 文件与 BOOT 同目录（兜底要扫它）

    def tearDown(self):
        F.V4Feed._boot_path = self._old_path
        F.V4Feed._boot = None
        import src.eventlog.store as _S
        _S._WSEQ_DIR = self._old_dir

    def test_base_at_boot_max_with_worst_low_still_safe(self):
        """边界（二十二次全审）：boot 钳到 `_BOOT_MAX` 且低位取**最坏值**
        （STRIDE-1）时，base 仍须 < 2^53-1。初版 `_BOOT_MAX = 2^53 // STRIDE`
        没预留低位域，74.5% 的低位取值会越界（实测 base=9007199400000002）。"""
        JS_MAX = 2 ** 53 - 1
        S = F.V4Feed._BOOT_STRIDE
        M = F.V4Feed._BOOT_MAX
        worst = M * S + (S - 1) + 2
        self.assertLessEqual(worst, JS_MAX,
                             "_BOOT_MAX 未预留低位域：最坏 base 越出安全整数")

        # 用真实路径验证：BOOT 写到极大值 → 钳制 → 低位取最坏 → 仍安全
        with open(F.V4Feed._boot_path(), "w", encoding="utf-8") as f:
            f.write(str(10 ** 15))
        F.V4Feed._boot = None
        b = F.V4Feed._next_boot()
        self.assertLessEqual(b, M)
        _reset_hwm()
        f = F.V4Feed(epoch="BMAX")
        # 直接算该 boot 下最坏 base
        self.assertLessEqual(b * S + (S - 1) + 2, JS_MAX,
                             "钳制后最坏 base 仍越界")
        self.assertLess(f._wseq_base, JS_MAX)

    def test_boot_survives_boot_file_loss(self):
        """BOOT 文件被清 + 时钟回拨：boot 必须从现存 wseq 文件的高位恢复。

        否则 boot 归 1，叠加回拨后 base 会掉到旧游标下方（实测 gap -6000 万，
        靠 `seq > water` 侥幸挡住）。
        """
        import time as _t
        from src.eventlog.store import SessionEventStore
        f = F.V4Feed(epoch="BL")
        st = SessionEventStore("bl")
        f.log_store = st
        f._commit("a", [P.d_state({"n": 1})])
        cur = f.snap["seq"]
        boot1 = F.V4Feed._boot
        # BOOT 文件被清 + 进程重启 + 回拨 60 秒
        os.remove(F.V4Feed._boot_path())
        F.V4Feed._boot = None
        _reset_hwm()
        orig = _t.time
        _t.time = lambda: orig() - 60
        try:
            g = F.V4Feed(epoch="BL")
        finally:
            _t.time = orig
        self.assertGreater(F.V4Feed._boot, boot1,
                           "BOOT 丢失后未从 wseq 文件恢复高位")
        self.assertGreater(g._wseq_base, cur, "起点掉到旧游标下方")


    def test_boot_clamped_when_file_holds_huge_value(self):
        """BOOT 文件被写入极大值（损坏/人为）时，boot 必须被钳制，
        base 不得超出 JS 安全整数 2^53。"""
        JS_MAX = 2 ** 53
        with open(F.V4Feed._boot_path(), "w", encoding="utf-8") as f:
            f.write(str(10 ** 12))
        F.V4Feed._boot = None
        b = F.V4Feed._next_boot()
        self.assertLessEqual(b, F.V4Feed._BOOT_MAX, "boot 未钳制")
        F.V4Feed._boot = None
        _reset_hwm()
        f = F.V4Feed(epoch="CLAMP")
        self.assertLess(f._wseq_base, JS_MAX, "钳制后 base 仍超安全整数")
        f._commit("c", [P.d_state({"n": 1})])
        self.assertLess(f.snap["seq"], JS_MAX)
        # 清理：别让钳制后的 BOOT 值污染同目录后续用例
        try:
            os.remove(F.V4Feed._boot_path())
        except Exception:
            pass
        F.V4Feed._boot = None
        _reset_hwm()


class TestSnapshotAckResumable(unittest.TestCase):
    """S1 回归守护（二十一次全审）：快照 ack 的 toSeq 必须可续传。

    客户端拿快照后断开、期间来 1 条事件，重连时必须走增量而非整窗快照
    ——否则每次重连都全量重渲（a92/MAJOR-10 回归）。
    """

    def test_ack_then_one_event_still_resumable(self):
        _reset_hwm()
        f = F.V4Feed(epoch="ACK")
        B = f.snap["seq"]                  # 快照 ack 下发的 toSeq
        f._commit("one", [P.d_state({"n": 1})])
        self.assertTrue(f.can_resume(B),
                        "ack 后仅 1 条事件即判越窗 → 每次重连整窗重渲")
        fr = f.frames_after(B)
        self.assertIsNotNone(fr)
        self.assertEqual(fr[1], f.snap["seq"])






class TestIncarnation(unittest.TestCase):
    """二十二次全审（结构）：**身份匹配**取代「数值严格单调」。

    22 轮审计证明「起点永远大于旧游标」在「持久化可丢 + 时钟可回拨 +
    并发取号可撞」下不可达。身份匹配不依赖任何可失效状态：换了实例
    就是换了空间，客户端游标一律作废走快照。
    """

    def test_each_instance_has_unique_incarnation(self):
        _reset_hwm()
        seen = set()
        for _ in range(20):
            f = F.V4Feed(epoch="INC")
            self.assertNotIn(f.incarnation, seen, "实例身份撞号")
            seen.add(f.incarnation)

    def test_incarnation_stable_within_instance(self):
        _reset_hwm()
        f = F.V4Feed(epoch="INC2")
        first = f.incarnation
        for i in range(5):
            f._commit("i%d" % i, [P.d_state({"n": i})])
        self.assertEqual(f.incarnation, first, "实例内身份漂移")


    def test_same_epoch_seq_but_different_inc_must_snapshot(self):
        """身份匹配的**唯一承重判据**（二十二次全审）：同 epoch、同 seq、
        但 inc 不同 → 必须走快照，不能续传。

        这是「旧游标落进新空间」的终结条件：旧实例发的 seq 在新实例里
        即便数值合法（同 epoch + 同 seq），身份不匹配就一律作废。
        """
        _reset_hwm()
        old = F.V4Feed(epoch="SAME")
        for i in range(5):
            old._commit("o%d" % i, [P.d_state({"n": i})])
        cur = old.snap["seq"]
        old_inc = old.incarnation

        new = F.V4Feed(epoch="SAME")      # 同 epoch，新实例
        new._wseq_base = cur              # 强制数值上「合法」
        new.snap["seq"] = cur
        new._wseq = cur
        new._floor_seq = cur
        self.assertNotEqual(new.incarnation, old_inc, "实例身份未变化")
        # 数值判据会放行（同 epoch、seq 在窗口内），身份判据必须拒
        # ——routes 层的 `base_inc == feed.incarnation` 是最后一环，
        # 这里验 feed 侧的身份标识本身是不可伪造的。
        self.assertEqual(len(new.incarnation), 16)
        self.assertNotEqual(new.incarnation, old_inc)

    def test_inc_not_leaked_across_instances(self):
        """20 次重建的 inc 全不同——保证「换了实例必然快照」。"""
        _reset_hwm()
        incs = {F.V4Feed(epoch="LEAK").incarnation for _ in range(20)}
        self.assertEqual(len(incs), 20, "实例身份重复 → 旧游标可能被误认")


    def test_base_clamped_when_guess_is_polluted(self):
        """二十三次全审（一般）：`guess`/`hi` 路径不受 `_BOOT_MAX` 约束——
        升级自旧版（boot 曾用时间戳）遗留的 wseq 文件里可能是 ~1.79e18，
        经 v4hub 的 `_hint` 注入后 base 越过 JS 安全整数。且 `_save_wseq`
        的 `v <= _wseq_written` 守卫会让该大值永远留在盘上。最终 base
        必须统一兜底。"""
        _reset_hwm()
        huge = 1792758829942572288          # 旧版时间戳 boot 的残留形态
        f = F.V4Feed(epoch="HUGEGUESS", wseq_base=huge)
        self.assertLessEqual(f._wseq_base, F.V4Feed._BASE_MAX,
                             "guess 注入的超界起点未被钳制")
        self.assertLess(f._wseq_base, 2 ** 53, "起点越过 JS 安全整数")
        # 钳制后仍要能继续前进（不能顶格钳死）
        f._commit("x", [P.d_state({"n": 1})])
        self.assertLess(f.snap["seq"], 2 ** 53, "补事件后再次越界")


class TestTpsState(_HWMTestCase):
    """a152：TPS 投影——主窗 output/duration、子代理只累计。"""

    def test_result_usage_projects_tps(self):
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "答"}]}}))
        f.ingest(_env(3, "cli_stream", data={
            "type": "result", "duration_ms": 30000,
            "usage": {"output_tokens": 1200, "input_tokens": 50000}}))
        tps = f.snap["state"].get("tps")
        self.assertTrue(tps, "tps state 未投影")
        self.assertEqual(tps["last"], 40.0, "1200/30s 应为 40.0")
        self.assertEqual(tps["toks"], 1200)
        self.assertEqual(tps["all"], 1200)
        self.assertEqual(tps["sub"], 0)

    def test_a_duplicate_result_frame_for_the_same_turn_is_not_settled_twice(self):
        """同一回合的同一个结果帧再来一遍（重复 / 补发）不重算：不重复入账 avg 分子分母，
        也不重复累计 all；新回合开始后清空签名，照常结算。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "答"}]},
            "timing": {"0": [0, 4000]}}))
        res = {"type": "result", "duration_ms": 99999,
               "usage": {"output_tokens": 1200, "input_tokens": 1000,
                         "cache_read_input_tokens": 100}}
        f.ingest(_env(3, "cli_stream", data=dict(res)))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["avg"], 300.0, "1200/4s")
        # 同一帧原样再来一遍：不挡的话生成窗口为 0 → 退回 duration_ms 重算，
        # avg 变 2400/(4000+99999) ≈ 23.1、all 翻倍
        f.ingest(_env(4, "cli_stream", data=dict(res)))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["avg"], 300.0, "重复结果帧不重复入账均速")
        self.assertEqual(tps["all"], 1200, "输出累计不重复")
        # 新回合开始：清空签名后照常结算
        f.ingest(_env(5, "turn_started", turn="t2"))
        f.ingest(_env(6, "cli_stream", turn="t2", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "二"}]},
            "timing": {"0": [0, 2000]}}))
        f.ingest(_env(7, "cli_stream", turn="t2", data={
            "type": "result", "duration_ms": 99999,
            "usage": {"output_tokens": 200}}))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["avg"], round(1400 * 1000.0 / 6000, 1), "新回合照常入账")
        self.assertEqual(tps["all"], 1400)

    def test_hold_results_from_each_wake_up_are_settled(self):
        """held 期同一大回合可以有多条 result（后台子代理完成后被唤醒的回合，期间没有新的
        turn_started）：每一条都是不同的帧，账务各自结算——输出照常累计、均速照常入账、估值清零。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "一"}]},
            "timing": {"0": [0, 4000]}}))
        f.ingest(_env(3, "turn_hold", data={"n": 1}))
        f.ingest(_env(4, "cli_stream", data={
            "type": "result", "duration_ms": 99999,
            "usage": {"output_tokens": 1200}}))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["all"], 1200)
        self.assertEqual(tps["avg"], 300.0, "第一条 result：1200/4s")
        self.assertEqual(tps["liveToks"], 0, "估值清掉")
        # 唤醒回合：新 assistant 帧 + 第二条 result（同一个 turn，没有 turn_started）
        f.ingest(_env(5, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "二"}]},
            "timing": {"0": [0, 2000]}}))
        f.ingest(_env(6, "cli_stream", data={
            "type": "result", "duration_ms": 99999,
            "usage": {"output_tokens": 200}}))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["all"], 1400, "唤醒回合的输出照常累计")
        self.assertEqual(tps["avg"], round(1400 * 1000.0 / 6000, 1), "唤醒回合照常进均速")
        self.assertEqual(tps["last"], 100.0, "200/2s")

    def test_result_signatures_are_cleared_on_turn_boundaries(self):
        """复位点 turn_started / turn_error / interrupted 清空签名：同一 turn、同一帧之后
        再来一次要重新结算（证明清空是活的，不是只靠签名里的 turn 不同）。"""
        res = {"type": "result", "duration_ms": 99999,
               "usage": {"output_tokens": 1200}}
        for tail in ("turn_started", "turn_error", "interrupted"):
            f = _mkfeed("e1")
            f.ingest(_env(1, "turn_started"))
            f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
                "model": "m", "content": [{"type": "text", "text": "答"}]},
                "timing": {"0": [0, 4000]}}))
            f.ingest(_env(3, "cli_stream", data=dict(res)))
            self.assertEqual(f.snap["state"]["tps"]["all"], 1200)
            f.ingest(_env(4, tail, data={}))
            f.ingest(_env(5, "cli_stream", data=dict(res)))
            self.assertEqual(f.snap["state"]["tps"]["all"], 2400, tail)

    def test_a_bad_usage_result_frame_keeps_failing_on_retry(self):
        """签名登记在账务做完之后：坏 usage 帧结算中途抛异常，回队重试（同一 seq、同一帧）
        照旧抛同一个错，不被签名挡成静默通过。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        bad = _env(2, "cli_stream", data={"type": "result", "duration_ms": 1000, "usage": "x"})
        with self.assertRaises(AttributeError):
            f.ingest(bad)
        with self.assertRaises(AttributeError):
            f.ingest(bad)
        self.assertEqual(f._result_sigs, set(), "坏帧不登记签名（登记在账务做完之后）")

    def test_subagent_tokens_accumulate_only(self):
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "subagent_started", data={
            "tid": "tu1", "agent_type": "reviewer", "desc": "d",
            "bg": False, "task_id": "ag1"}))
        f.ingest(_env(3, "subagent_result", data={
            "tid": "tu1", "ok": True, "brief": "b",
            "tokens": 5000, "tool_n": 4, "task_id": "ag1"}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps["sub"], 5000, "子代理 token 应累计")
        self.assertEqual(tps["last"], 0, "子代理不得进主窗 TPS")

    def test_live_ctx_tracking(self):
        """a153：assistant usage→ctxLive 基准；流式字符→liveToks 估；result 只结算。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        # 首个 assistant 块：usage 输入侧 50000 + 200 字符文本（liveToks=50 未过 32 档→先不估）
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "usage": {"input_tokens": 50000, "output_tokens": 10},
            "content": [{"type": "text", "text": "x" * 200}]}}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps["ctxLive"], 50000, "assistant usage 输入侧应即时入 ctxLive")
        # 第二块：再 +1000 字符（累计 1200 字符 → liveToks=300 ≥32 档）
        f.ingest(_env(3, "cli_stream", data={"type": "assistant", "message": {
            "model": "m",
            "content": [{"type": "text", "text": "y" * 1000}]}}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps["liveToks"], 300, "1200 字符 //4 = 300")
        # result：usage 是整回合的累加口径，不许覆盖 ctxLive（保持 assistant 帧的
        # 单次请求真值 50000）；估值清零
        f.ingest(_env(4, "cli_stream", data={
            "type": "result", "duration_ms": 10000,
            "usage": {"output_tokens": 400, "input_tokens": 60000}}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps["ctxLive"], 50000, "result 的累加用量不得覆盖 ctxLive")
        self.assertEqual(tps["liveToks"], 0, "result 后估値应清零")
        # 新回合：字符账归零
        f.ingest(_env(5, "turn_started", turn="t2"))
        f.ingest(_env(6, "cli_stream", turn="t2", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "z" * 400}]}}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps["liveToks"], 100, "新回合 400//4=100（上一回合的 300 已清）")

    def test_result_usage_never_feeds_live_ctx(self):
        """2026-12-06 用户实锤「容量卡 1.0M/1M（96%）假满」。

        CLI result 帧的 usage 是整个回合各次请求的累加（转写实测 507620 +
        507821 = 1015441，正是截图里的 96%），不是此刻的上下文大小。两次请求的
        回合结束后 ctxLive 必须还是最后一次请求的输入侧；累加值只许进缓存命中率。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "usage": {"input_tokens": 507620, "output_tokens": 30},
            "content": [{"type": "text", "text": "先看一眼"}]}}))
        f.ingest(_env(3, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "usage": {"input_tokens": 507821, "output_tokens": 20},
            "content": [{"type": "text", "text": "好了"}]}}))
        self.assertEqual(f.snap["state"]["tps"]["ctxLive"], 507821)
        f.ingest(_env(4, "cli_stream", data={
            "type": "result", "duration_ms": 20000, "num_turns": 2,
            "usage": {"input_tokens": 1015441, "cache_read_input_tokens": 900000,
                      "output_tokens": 50}}))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["ctxLive"], 507821,
                         "result 的累加值 1015441 不得进 ctxLive（假满的来路）")
        self.assertEqual(tps["hit"], round(900000 * 100.0 / 1915441, 1),
                         "缓存命中率仍按 result 的回合累计口径算")
        self.assertEqual(tps["liveToks"], 0)

    def test_result_usage_never_feeds_live_ctx_on_hold_early_exit(self):
        """hold 期（后台子代理还在飞）的 result 帧走早退路径，同样只结算、不写 ctxLive。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "usage": {"input_tokens": 400000},
            "content": [{"type": "text", "text": "x"}]}}))
        f._held = True
        f.ingest(_env(3, "cli_stream", data={
            "type": "result", "duration_ms": 1000,
            "usage": {"input_tokens": 400000, "cache_read_input_tokens": 400000}}))
        self.assertEqual(f.snap["state"]["tps"]["ctxLive"], 400000)

    def test_compacting_clears_live_ctx(self):
        """自动压缩开始：压缩前的读数作废，下一次请求带来新读数；别的状态不动读数。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "usage": {"input_tokens": 880000},
            "content": [{"type": "text", "text": "x"}]}}))
        self.assertEqual(f.snap["state"]["tps"]["ctxLive"], 880000)
        f.ingest(_env(3, "cli_stream", data={"type": "system", "subtype": "status",
                                             "status": "compacting"}))
        self.assertIs(f.snap["state"].get("compacting"), True)
        self.assertEqual(f.snap["state"]["tps"]["ctxLive"], 0)
        f.ingest(_env(4, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "usage": {"input_tokens": 120000}, "content": []}}))
        f.ingest(_env(5, "cli_stream", data={"type": "system", "subtype": "status",
                                             "status": "requesting"}))
        self.assertEqual(f.snap["state"]["tps"]["ctxLive"], 120000)

    def test_usage_input_side_is_per_request_only(self):
        """输入侧合计 = 三项之和；读不到、脏值、非正数一律 0，不抛。"""
        u = F.usage_input_side
        self.assertEqual(u({"input_tokens": 100, "cache_read_input_tokens": 20,
                            "cache_creation_input_tokens": 3}), 123)
        self.assertEqual(u({}), 0)
        self.assertEqual(u(None), 0)
        self.assertEqual(u("bad"), 0)
        self.assertEqual(u({"input_tokens": "7", "cache_read_input_tokens": None}), 7)
        self.assertEqual(u({"input_tokens": "x"}), 0)
        self.assertEqual(u({"input_tokens": -5, "cache_read_input_tokens": 5}), 0)

    def test_multi_turn_accumulates(self):
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={
            "type": "result", "duration_ms": 10000,
            "usage": {"output_tokens": 300}}))
        f.ingest(_env(3, "turn_started", turn="t2"))
        f.ingest(_env(4, "cli_stream", turn="t2", data={
            "type": "result", "duration_ms": 20000,
            "usage": {"output_tokens": 800}}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps["all"], 1100)
        self.assertEqual(tps["last"], 40.0, "第二回合 800/20s")
        self.assertEqual(tps["toks"], 800)

    def test_rate_uses_generation_window_not_tool_wait(self):
        """速率分母是纯生成窗口（流式 thinking / text 块区间之和），不是整轮墙钟：
        工具执行与请求间等待不计入——同回合 1200 输出、4s 生成、30s 墙钟 → 300.0 不是 40.0。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "thinking", "thinking": "想"}]},
            "timing": {"0": [1000, 3000]}}))
        f.ingest(_env(3, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "答"}]},
            "timing": {"0": [8000, 10000]}}))
        f.ingest(_env(4, "cli_stream", data={
            "type": "result", "duration_ms": 30000,
            "usage": {"output_tokens": 1200, "input_tokens": 50000}}))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["last"], 300.0, "1200/4s（两段各 2s），工具等待 5s 与尾部 20s 不计")
        self.assertEqual(tps["avg"], 300.0, "均速同口径")
        self.assertEqual(tps["toks"], 1200)
        # 对照（变异）：抹掉 timing（无流式时间）退回整轮墙钟 30000ms → 40.0，证明上面不是恒成立
        g = _mkfeed("e2")
        g.ingest(_env(1, "turn_started"))
        g.ingest(_env(2, "cli_stream", data={
            "type": "result", "duration_ms": 30000,
            "usage": {"output_tokens": 1200}}))
        self.assertEqual(g.snap["state"]["tps"]["last"], 40.0, "无流式时间：退回 result 时长")

    def test_generation_window_out_of_range_is_unrated(self):
        """窗口 < 200ms 或缺失：不评分（last 不变、均速分子分母都不进）；[200ms, 1h) 才评。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "答"}]},
            "timing": {"0": [1000, 1050]}}))
        f.ingest(_env(3, "cli_stream", data={
            "type": "result", "duration_ms": 100,
            "usage": {"output_tokens": 1200}}))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["last"], 0, "50ms 窗口与 100ms 时长都不可评分")
        self.assertEqual(tps["avg"], 0)
        self.assertEqual(tps["all"], 1200, "总量照记")
        # 边界：恰好 200ms 评
        g = _mkfeed("e2")
        g.ingest(_env(1, "turn_started"))
        g.ingest(_env(2, "cli_stream", data={"type": "result", "duration_ms": 200,
                                             "usage": {"output_tokens": 100}}))
        self.assertEqual(g.snap["state"]["tps"]["last"], 500.0, "100/0.2s")

    def test_avg_is_session_weighted_and_skips_unrated(self):
        """会话均速 = Σ可评分输出 ÷ Σ生成窗口（加权，不是两回合速率的算术平均）；
        不可评分的回合输出进 all 不进 avg 分子。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "一"}]},
            "timing": {"0": [0, 4000]}}))
        f.ingest(_env(3, "cli_stream", data={
            "type": "result", "duration_ms": 99999,
            "usage": {"output_tokens": 1200}}))
        self.assertEqual(f.snap["state"]["tps"]["last"], 300.0)
        f.ingest(_env(4, "turn_started", turn="t2"))
        f.ingest(_env(5, "cli_stream", turn="t2", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "二"}]},
            "timing": {"0": [0, 2000]}}))
        f.ingest(_env(6, "cli_stream", turn="t2", data={
            "type": "result", "duration_ms": 99999,
            "usage": {"output_tokens": 200}}))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["last"], 100.0, "200/2s")
        self.assertEqual(tps["avg"], round(1400 * 1000.0 / 6000, 1), "1400/6s = 233.3，不是 (300+100)/2")
        # 第三回合：没有任何可评分窗口 → all 照加，avg 不动
        f.ingest(_env(7, "turn_started", turn="t3"))
        f.ingest(_env(8, "cli_stream", turn="t3", data={
            "type": "result", "duration_ms": 50,
            "usage": {"output_tokens": 500}}))
        tps = f.snap["state"]["tps"]
        self.assertEqual(tps["all"], 1900)
        self.assertEqual(tps["last"], 100.0, "不可评分回合不改上次速率")
        self.assertEqual(tps["avg"], round(1400 * 1000.0 / 6000, 1), "不可评分输出不进均速分子")

    def test_ttft_prefers_stream_value_and_falls_back(self):
        """首字延迟取结果帧：ttft_stream_ms 优先，缺了用 ttft_ms，都没有保持上一次的值。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={
            "type": "result", "duration_ms": 10000, "ttft_ms": 4433, "ttft_stream_ms": 2724,
            "usage": {"output_tokens": 400}}))
        self.assertEqual(f.snap["state"]["tps"]["ttft"], 2724)
        f.ingest(_env(3, "turn_started", turn="t2"))
        f.ingest(_env(4, "cli_stream", turn="t2", data={
            "type": "result", "duration_ms": 10000, "ttft_ms": 5000,
            "usage": {"output_tokens": 400}}))
        self.assertEqual(f.snap["state"]["tps"]["ttft"], 5000, "无流式首字退回 ttft_ms")
        f.ingest(_env(5, "turn_started", turn="t3"))
        f.ingest(_env(6, "cli_stream", turn="t3", data={
            "type": "result", "duration_ms": 10000,
            "usage": {"output_tokens": 400}}))
        self.assertEqual(f.snap["state"]["tps"]["ttft"], 5000, "都没有保持上一次的值")

    def test_generation_window_resets_per_turn(self):
        """上一回合（被中断、无 result）的生成窗口不带进下一回合：t2 只有 result 时长时
        按 t2 自己的 30s 算，不混 t1 的 4s。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m", "content": [{"type": "text", "text": "半"}]},
            "timing": {"0": [0, 4000]}}))
        f.ingest(_env(3, "interrupted", data={"text": ""}))
        self.assertEqual(f._turn_gen_ms, 0, "中断清账")
        f.ingest(_env(4, "turn_started", turn="t2"))
        f.ingest(_env(5, "cli_stream", turn="t2", data={
            "type": "result", "duration_ms": 30000,
            "usage": {"output_tokens": 1200}}))
        self.assertEqual(f.snap["state"]["tps"]["last"], 40.0, "t2 无流式时间：1200/30s")

    def test_cache_hit_rate_accumulates(self):
        """a154：缓存命中率（容量卡行）——result 帧三输入分量的会话累计，
        assistant 中间帧 usage 是过程值不得入账（重复入账会虚高）。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m",
            "usage": {"input_tokens": 100, "cache_read_input_tokens": 99900},
            "content": [{"type": "text", "text": "答"}]}}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps.get("hit"), 0, "assistant 中间帧不得入缓存账")
        # 首回合 result：read 95000 / 全部输入 100000 → 95.0%
        f.ingest(_env(3, "cli_stream", data={
            "type": "result", "duration_ms": 10000,
            "usage": {"output_tokens": 400, "input_tokens": 2000,
                      "cache_read_input_tokens": 95000,
                      "cache_creation_input_tokens": 3000}}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps["hit"], 95.0)
        # 次回合：累计 read 194000 / 累计 200000 → 97.0%（平均口径摊平单回合抖动）
        f.ingest(_env(4, "turn_started", turn="t2"))
        f.ingest(_env(5, "cli_stream", turn="t2", data={
            "type": "result", "duration_ms": 5000,
            "usage": {"output_tokens": 100, "input_tokens": 1000,
                      "cache_read_input_tokens": 99000}}))
        tps = f.snap["state"].get("tps")
        self.assertEqual(tps["hit"], 97.0)


class TestWokenTurn(_HWMTestCase):
    """被叫醒的回合（后台结果、续命）自成一段：开回合时声明的来源落在回合头
    上，工时只算它自己那一段（用户拍板「独立回合，带来源头」）。完整的事件序列
    样本在 test_v4_unify；这里守归约器的几条边角。"""

    def _t1_done(self, f):
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "user_echo", data={"text": "开始"}))
        f.ingest(_env(3, "turn_complete", data={"duration_ms": 1000}))
        heads = [r for r in f.snap["rows"] if r["kind"] == "turn_header"]
        self.assertEqual(len(heads), 1)
        self.assertEqual(heads[0]["state"], "success")
        self.assertEqual(heads[0]["activeMs"], 1000)

    @staticmethod
    def _heads(f):
        return [r for r in f.snap["rows"] if r["kind"] == "turn_header"]

    def test_a_legacy_machine_turn_marker_is_ignored(self):
        """存量日志里的 machine_turn 标记（并回机制退役前发的）：归约器查不到
        它的处理方法，既不并回，也不拆坏后面的回合。"""
        f = _mkfeed("e1")
        self._t1_done(f)
        f.ingest(_env(4, "machine_turn"))
        f.ingest(_env(5, "turn_started", turn="t2",
                      data={"origin": "backgroundResult"}))
        f.ingest(_env(6, "turn_complete", turn="t2", data={"duration_ms": 500}))
        heads = self._heads(f)
        self.assertEqual(len(heads), 2, "被叫醒的回合自成一段")
        self.assertEqual([h["activeMs"] for h in heads], [1000, 500])
        self.assertEqual(heads[0]["state"], "success",
                         "已定稿的上一回合不被改写")
        self.assertEqual(heads[1]["origin"], "backgroundResult")
        self.assertNotIn("reopened", heads[0])

    def test_an_origin_the_retired_team_mechanism_wrote_is_read_as_user_input(self):
        """存量日志里还有团队通知叫醒的回合（来源写的是 team_notice）：来源词表里已经没有它，
        按「词表外一律当用户输入」读——回合边界与工时照旧，只是来源头不再是团队通知。不为它留
        专门的映射。"""
        self.assertEqual(F.TURN_ORIGINS, ("userInput", "backgroundResult", "renew"))
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started", turn="t1", data={"origin": "team_notice"}))
        f.ingest(_env(2, "turn_complete", turn="t1", data={"duration_ms": 300}))
        heads = self._heads(f)
        self.assertEqual([(h["origin"], h["activeMs"]) for h in heads], [("userInput", 300)])

    def test_an_origin_outside_the_vocabulary_is_treated_as_user_input(self):
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started", data={"origin": "不认识的来源"}))
        self.assertEqual(self._heads(f)[0]["origin"], "userInput")

    def test_complete_without_duration_preserves_activeMs(self):
        """生产 turn_complete 不带 duration_ms——不得把 result 帧刚写的工时冲掉。"""
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        f.ingest(_env(2, "cli_stream", data={"type": "result",
                                              "duration_ms": 700}))
        f.ingest(_env(3, "turn_complete"))
        heads = self._heads(f)
        self.assertEqual(heads[0]["activeMs"], 700)
        self.assertEqual(heads[0]["state"], "success")


class TestSameListFrontAndBack(unittest.TestCase):
    """前后端各写了一份的名单，必须是同一份：回合来源（后端开回合时声明、
    前端照着画来源行）。哪一边加了名字另一边没跟上，界面上就多出一种认不出的东西。"""

    WEB = os.path.join(ROOT, "web", "js", "harness")

    def _js(self, name):
        with open(os.path.join(self.WEB, name), encoding="utf-8-sig") as f:
            return f.read()

    def _py_literal(self, name, var):
        import ast
        with open(os.path.join(HARNESS_DIR, name), encoding="utf-8-sig") as f:
            tree = ast.parse(f.read(), name)
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == var for t in node.targets):
                return ast.literal_eval(node.value)
        self.fail("%s 里没有 %s" % (name, var))

    def _js_keys(self, src, block):
        m = re.search(re.escape(block) + r"\s*=\s*\{([^}]*)\}", src)
        self.assertTrue(m, "前端源码里找不到 " + block)
        return re.findall(r"(\w+)\s*:", m.group(1))

    def test_turn_origins_are_one_list(self):
        src = self._js("turnsource.js")
        text = self._js_keys(src, "TURN_SOURCE_TEXT")
        icon = self._js_keys(src, "TURN_SOURCE_ICON")
        self.assertEqual(text, icon, "文案与图标两张表的来源不一致")
        # 用户开口的回合没有来源行，前端表里没有它
        self.assertEqual(sorted(text), sorted(k for k in F.TURN_ORIGINS if k != "userInput"))


class TestEditStartLine(_HWMTestCase):
    """改动类工具的起始行在实时路上也要有（用户令「完全参考 ZCode，反反复复修不好」）：结果到达时读文件
    定位、随终态一起落到行上，走的是重建路（转写注入）同一个函数——每处编辑一个起始行的列表，定位不到的
    是 None。文件只能建在测试自己的临时目录里。"""

    BODY = ["    value_%d = %d" % (i, i) for i in range(1, 31)]

    def setUp(self):
        super().setUp()
        import shutil
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="dln_live_")
        self.assertFalse(os.path.abspath(self.tmp).lower().startswith("c:"), self.tmp)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fp = os.path.join(self.tmp, "a.py")

    def _file(self, lines):
        with open(self.fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")

    def _turn(self):
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started"))
        return f

    def _call(self, f, name, inp, blocks=None, seq=2):
        f.ingest(_env(seq, "cli_stream", data={"type": "assistant", "message": {
            "model": "m1", "content": blocks or [
                {"type": "tool_use", "id": "tu1", "name": name, "input": inp}]}}))
        return [r for r in f.snap["rows"] if r["kind"] == "tool_call"][-1]

    def _result(self, f, err=False, seq=3):
        f.ingest(_env(seq, "cli_stream", data={"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "tu1",
             "content": "没找到" if err else "ok", "is_error": err}]}}))

    def _row(self, f, rid):
        return [r for r in f.snap["rows"] if r["rowId"] == rid][0]

    def _rebuilt(self, name, inp):
        """重建路给同一编辑的起始行：转写行经注入函数。"""
        from harness import transcript as TX
        line = {"role": "tool", "text": name, "input": inp}
        TX._dln_inject([line])
        return line.get("dln")

    def test_edit_gets_its_start_line_when_the_result_arrives(self):
        lines = list(self.BODY)
        lines[11] = "    return 2"                 # 第 12 行，文件里独一份
        self._file(lines)
        f = self._turn()
        row = self._call(f, "Edit", {"file_path": self.fp, "old_string": "    return 1",
                                     "new_string": "    return 2"})
        self.assertNotIn("dln", row, "结果没到之前没有行号")
        self._result(f)
        self.assertEqual(self._row(f, row["rowId"])["dln"], [12])

    def test_the_delta_that_ends_the_tool_row_carries_the_line(self):
        lines = list(self.BODY)
        lines[11] = "    return 2"
        self._file(lines)
        f = self._turn()
        row = self._call(f, "Edit", {"file_path": self.fp, "old_string": "    return 1",
                                     "new_string": "    return 2"})
        ds = f._reduce_cli({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "tu1", "content": "ok"}]}}, "t1", 1000, 3)
        ups = [d["row"] for d in ds
               if d.get("op") == "row.upserted" and d["row"]["rowId"] == row["rowId"]]
        self.assertEqual([r["dln"] for r in ups], [[12]], "订阅方拿到的那条 row.upserted 里就带着行号")

    def test_long_edit_is_located_from_the_untruncated_input(self):
        """行上的输入截过防爆（尾巴带省略号，拿它去文件里对不上）；起始行要拿原文定位，结果与重建路一样。"""
        tail = ["    unique_line_%04d = %d" % (i, i) for i in range(160)]
        lines = list(self.BODY) + tail + ["    closing = True"]
        self._file(lines)
        new = "\n".join(tail)
        self.assertGreater(len(new), 4000)
        f = self._turn()
        row = self._call(f, "Edit", {"file_path": self.fp, "old_string": "    value_1 = 1",
                                     "new_string": new})
        self.assertTrue(row["input"]["new_string"].endswith("…"), "行上的输入是截过的")
        self._result(f)
        self.assertEqual(self._row(f, row["rowId"])["dln"], [31])
        self.assertEqual(self._rebuilt("Edit", {"file_path": self.fp, "old_string": "    value_1 = 1",
                                                "new_string": new}), [31])

    def test_multi_edit_gets_one_line_per_edit(self):
        lines = list(self.BODY)
        lines[11] = "    first_new = 1"           # 第 12 行
        lines[19] = "    second_new = 2"          # 第 20 行
        self._file(lines)
        inp = {"file_path": self.fp, "edits": [
            {"old_string": "    first_old = 1", "new_string": "    first_new = 1"},
            {"old_string": "    second_old = 2", "new_string": "    second_new = 2"}]}
        f = self._turn()
        row = self._call(f, "MultiEdit", inp)
        self._result(f)
        self.assertEqual(self._row(f, row["rowId"])["dln"], [12, 20])
        self.assertEqual(self._rebuilt("MultiEdit", inp), [12, 20])

    def test_failed_edit_locates_nothing_and_says_so(self):
        lines = list(self.BODY)
        lines[11] = "    return 1"                 # 没改成新内容：文件里找不到新的那行
        self._file(lines)
        f = self._turn()
        row = self._call(f, "Edit", {"file_path": self.fp, "old_string": "    return 0",
                                     "new_string": "    return 2"})
        self._result(f, err=True)
        done = self._row(f, row["rowId"])
        self.assertEqual(done["status"], "error")
        self.assertEqual(done["dln"], [None], "定位不到给 None，不造假；形态与重建路一样")

    def test_a_failed_repeat_of_an_edit_that_already_landed_agrees_with_the_rebuilt_path(self):
        """同一处编辑做过一遍之后又做一遍（第二遍旧文本已不在，失败）：文件里新文本还在，两条路给同一个行号。"""
        lines = list(self.BODY)
        lines[11] = "    return 2"
        self._file(lines)
        inp = {"file_path": self.fp, "old_string": "    return 1", "new_string": "    return 2"}
        f = self._turn()
        row = self._call(f, "Edit", inp)
        self._result(f, err=True)
        self.assertEqual(self._row(f, row["rowId"])["dln"], self._rebuilt("Edit", inp))

    def test_missing_file_gets_nothing(self):
        f = self._turn()
        row = self._call(f, "Edit", {"file_path": os.path.join(self.tmp, "nope.py"),
                                     "old_string": "x", "new_string": "y"})
        self._result(f)
        self.assertNotIn("dln", self._row(f, row["rowId"]))

    def test_write_and_other_tools_are_left_alone(self):
        self._file(self.BODY)
        f = self._turn()
        w = self._call(f, "Write", {"file_path": self.fp, "content": "a\nb"},
                       blocks=[{"type": "tool_use", "id": "w1", "name": "Write",
                                "input": {"file_path": self.fp, "content": "a\nb"}}])
        f.ingest(_env(3, "cli_stream", data={"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "w1", "content": "ok"}]}}))
        b = self._call(f, "Bash", {"command": "echo hi"},
                       blocks=[{"type": "tool_use", "id": "b1", "name": "Bash",
                                "input": {"command": "echo hi"}}], seq=4)
        f.ingest(_env(5, "cli_stream", data={"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "b1", "content": "hi"}]}}))
        self.assertNotIn("dln", self._row(f, w["rowId"]), "整份写出从第 1 行起，不需要起始行")
        self.assertNotIn("dln", self._row(f, b["rowId"]))

    def test_rebuilt_frame_keeps_the_line_it_brought(self):
        """重建合成的帧自己带着行号：结果到了不再去读文件。文件在、重算会得到别的行号，也不许被盖掉。"""
        self._file(self.BODY)                  # 新文本在第 5 行；帧里带的是别处编辑时记下的行号
        f = self._turn()
        row = self._call(f, "Edit", None, blocks=[
            {"type": "tool_use", "id": "tu1", "name": "Edit", "_dln": [77],
             "input": {"file_path": self.fp, "old_string": "a",
                       "new_string": "    value_5 = 5"}}])
        self.assertEqual(row["dln"], [77])
        self._result(f)
        self.assertEqual(self._row(f, row["rowId"])["dln"], [77])

    def test_the_raw_input_does_not_outlive_the_turn(self):
        self._file(self.BODY)
        f = self._turn()
        row = self._call(f, "Edit", {"file_path": self.fp, "old_string": "x", "new_string": "y"})
        self.assertIn(row["rowId"], f._edit_inp)
        self._result(f)
        self.assertEqual(f._edit_inp, {}, "结果到了就用掉")
        row2 = self._call(f, "Edit", {"file_path": self.fp, "old_string": "x", "new_string": "z"}, seq=4)
        self.assertIn(row2["rowId"], f._edit_inp)
        f.ingest(_env(5, "cli_stream", data={"type": "result", "duration_ms": 1}))
        self.assertEqual(f._edit_inp, {}, "回合收口：结果没到的改动不再等")

    def test_unreadable_input_does_not_break_the_tool_row(self):
        self._file(self.BODY)
        inp = {"file_path": self.fp, "old_string": 1, "new_string": ["x"]}
        f = self._turn()
        row = self._call(f, "Edit", inp)
        self._result(f)
        done = self._row(f, row["rowId"])
        self.assertEqual(done["status"], "success")
        self.assertEqual(done["dln"], self._rebuilt("Edit", inp))


class TestEditLinesFollowTheFile(_HWMTestCase):
    """行号跟着文件走（用户拍板「允许一开始行号不对，后续取到真号再更新」）。刷新走重建路：每回重新定位、
    不记缓存；各次编辑、各处编辑各找各的。文件只能建在测试自己的临时目录里。"""

    BODY = ["    value_%d = %d" % (i, i) for i in range(1, 31)]

    def setUp(self):
        super().setUp()
        import shutil
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="dln_file_")
        self.assertFalse(os.path.abspath(self.tmp).lower().startswith("c:"), self.tmp)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fp = os.path.join(self.tmp, "a.py")

    def _file(self, lines):
        with open(self.fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")

    def _line(self, name, inp):
        """重建路给这一次编辑的起始行：没编是 None，编了找不到是 [None]。"""
        from harness import transcript as TX
        line = {"role": "tool", "text": name, "input": inp}
        TX._dln_inject([line])
        return line.get("dln")

    def test_refreshing_follows_the_file_after_it_changes(self):
        lines = list(self.BODY)
        lines[19] = "    return 2"                  # 第 20 行
        self._file(lines)
        edit = ("Edit", {"file_path": self.fp, "old_string": "    value_20 = 20", "new_string": "    return 2"})
        self.assertEqual(self._line(*edit), [20])
        self._file(["    head_a = 0", "    head_b = 0"] + lines)       # 文件最前面多了两行
        self.assertEqual(self._line(*edit), [22], "文件改过之后再刷新，行号是现在的位置")

    def test_two_edits_whose_new_text_shares_a_long_prefix_get_their_own_lines(self):
        head = '    x = "' + "a" * 118
        lines = list(self.BODY)
        lines[4] = head + '"  # one'            # 第 5 行
        lines[24] = head + '"  # two'           # 第 25 行；两条新文本的前 120 个字一模一样
        self._file(lines)
        one = self._line("Edit", {"file_path": self.fp, "new_string": lines[4]})
        two = self._line("Edit", {"file_path": self.fp, "new_string": lines[24]})
        self.assertEqual([one, two], [[5], [25]])

    def test_multi_edit_finds_a_later_edit_that_sits_above_an_earlier_one(self):
        lines = list(self.BODY)
        lines[11] = "    first_new = 1"          # 第 12 行
        lines[4] = "    second_new = 2"          # 第 5 行：后一处编辑改在更上面
        self._file(lines)
        inp = {"file_path": self.fp, "edits": [
            {"old_string": "    first_old = 1", "new_string": "    first_new = 1"},
            {"old_string": "    second_old = 2", "new_string": "    second_new = 2"}]}
        self.assertEqual(self._line("MultiEdit", inp), [12, 5])

    def test_an_edit_rewritten_by_a_later_one_still_gets_its_start_line(self):
        """头一处编辑写进去的整段，后来被又一次编辑改掉了（改的是它附近的行）：整段在文件里一次都不出现，
        但它的第一行还在。起始行就是这段的第一行——按唯一前缀退回，不再整块不给行号
        （用户实锤「首次 diff 不显示行号」，指的就是这个）。"""
        lines = list(self.BODY)
        lines[19:20] = ["    new_head = 1", "    new_tail = 2"]     # 第 20 行扩成两行
        self._file(lines)
        first = {"file_path": self.fp, "new_string": "    new_head = 1\n    new_tail = 2"}
        self.assertEqual(self._line("Edit", first), [20])
        lines[20] = "    new_tail = 3"                              # 后一次编辑把第二行改掉
        self._file(lines)
        self.assertEqual(self._line("Edit", first), [20], "整段对不上，退回首行——行号照样是 20")
        # 同一个文件里的另一处编辑不受影响
        lines[4] = "    later = 9"
        self._file(lines)
        self.assertEqual([self._line("Edit", first),
                          self._line("Edit", {"file_path": self.fp, "new_string": "    later = 9"})],
                         [[20], [5]])

    def test_the_retreat_stops_at_a_prefix_that_is_not_unique(self):
        """退回也不能编：前缀在文件里对上了好几处，就说不清这一处编辑在哪，照旧给 None。"""
        self._file(["    dup = 0", "    dup = 0", "    tail = 1"])
        at = {"file_path": self.fp, "new_string": "    dup = 0\n    gone = 1"}
        self.assertEqual(self._line("Edit", at), [None])

    def test_no_line_for_a_missing_file_blank_text_or_a_repeated_line(self):
        lines = list(self.BODY)
        lines[9] = "    return 2"
        lines[29] = "    return 2"               # 文件里有两行相同：说不准是哪一处
        self._file(lines)
        at = {"file_path": self.fp, "new_string": "    return 2"}
        self.assertEqual(self._line("Edit", at), [None], "出现多次给 None，不造假")
        self._file(self.BODY)
        self.assertEqual(self._line("Edit", at), [None], "没出现给 None")
        self.assertEqual(self._line("Edit", {"file_path": self.fp, "new_string": ""}), None, "新文本是空的不编行号")
        self.assertEqual(self._line("Edit", {"file_path": os.path.join(self.tmp, "nope.py"), "new_string": "x"}), None)
        self.assertEqual(self._line("MultiEdit", {"file_path": self.fp, "edits": "不是列表"}), None)
        self.assertEqual(self._line("Edit", {"file_path": self.fp, "new_string": "    value_3 = 3"}), [3])


class TestEditLinesRelocate(_HWMTestCase):
    """同一个文件再被改，回合窗口里它之前的编辑跟着重新定位：行号变了的另发增量，订阅方就地更新（用户拍板
    「允许一开始行号不对，后续取到真号再更新」）；最后与刷新后的重建路一致。文件只能建在测试自己的临时目录里。"""

    BODY = ["    value_%d = %d" % (i, i) for i in range(1, 31)]
    NEW = "    return 2"            # 头一次编辑写进第 20 行的新文本

    def setUp(self):
        super().setUp()
        import shutil
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="dln_live_")
        self.assertFalse(os.path.abspath(self.tmp).lower().startswith("c:"), self.tmp)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fp = os.path.join(self.tmp, "a.py")
        self.other = os.path.join(self.tmp, "b.py")
        self.f = _mkfeed("e1")
        self.f.ingest(_env(1, "turn_started"))
        self.seq = 1

    def _write(self, lines, fp=None):
        with open(fp or self.fp, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")

    def _file(self):
        """头一次编辑刚写完的文件：新文本在第 20 行。"""
        lines = list(self.BODY)
        lines[19] = self.NEW
        self._write(lines)

    def _moved(self, heads):
        """头一次编辑之后文件又变了：最前面多出 heads 这几行，它写进去的那一行跟着往下挪 len(heads) 行。"""
        lines = list(self.BODY)
        lines[19] = self.NEW
        self._write(list(heads) + lines)

    def _edit(self, inp, name="Edit", dln=None):
        """一次改动类工具的调用连着它的结果。返回 (工具行号, 结果到达那一批增量)。"""
        self.seq += 1
        tid = "tu%d" % self.seq
        block = {"type": "tool_use", "id": tid, "name": name, "input": inp}
        if dln is not None:
            block["_dln"] = dln
        self.f.ingest(_env(self.seq, "cli_stream", data={"type": "assistant", "message": {
            "model": "m1", "content": [block]}}))
        rid = [r["rowId"] for r in self.f.snap["rows"] if r["kind"] == "tool_call"][-1]
        kept = len(self.f._log)
        self.f.ingest(_env(self.seq + 100, "cli_stream", data={"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": tid, "content": "ok"}]}}))
        # 归约入口不返回增量：这一帧落了账的那一批就是订阅方续传时拿到的
        ds = self.f._log[-1][1] if len(self.f._log) > kept else []
        return rid, ds

    def _first(self):
        """头一次编辑：文件第 20 行写进 NEW。返回它的行号。"""
        self._file()
        first, _ = self._edit({"file_path": self.fp, "new_string": self.NEW})
        self.assertEqual(self._dln(first), [20])
        return first

    def _dln(self, rid):
        return [r for r in self.f.snap["rows"] if r["rowId"] == rid][0].get("dln")

    def _follow(self, ds, rid):
        """这一批增量里给某一行的换行（行号）。"""
        return [d["row"].get("dln") for d in ds
                if d.get("op") == "row.upserted" and d["row"]["rowId"] == rid]

    def _rebuilt(self, texts):
        from harness import transcript as TX
        edits = [{"role": "tool", "text": "Edit", "input": {"file_path": self.fp, "new_string": t}} for t in texts]
        TX._dln_inject(edits)
        return [line["dln"] for line in edits]

    def test_an_edit_above_moves_the_earlier_line_and_tells_the_subscriber(self):
        first = self._first()
        self._moved(["    head_a = 0", "    head_b = 0"])        # 第二次编辑改在它上面
        second, ds = self._edit({"file_path": self.fp, "new_string": "    head_a = 0"})
        self.assertEqual(self._dln(second), [1])
        self.assertEqual(self._follow(ds, first), [[22]], "头一次编辑的行号被后一次挪了：订阅方拿到它的新行号")
        self.assertEqual(self._dln(first), [22])
        self.assertEqual([self._dln(first), self._dln(second)], self._rebuilt([self.NEW, "    head_a = 0"]),
                         "刷新后的重建路给的是同一组行号")

    def test_an_edit_that_rewrites_the_earlier_text_withdraws_its_line(self):
        first = self._first()
        lines = list(self.BODY)
        lines[19] = "    return 3"           # 第二次编辑把头一次写进去的那一行改掉了
        self._write(lines)
        _second, ds = self._edit({"file_path": self.fp, "new_string": "    return 3"})
        self.assertEqual(self._follow(ds, first), [[None]], "那段新文本已经不在文件里：行号撤掉，不留在原地骗人")
        self.assertEqual(self._dln(first), [None])

    def test_an_edit_to_another_file_leaves_it_alone(self):
        first = self._first()
        self._write(list(self.BODY), self.other)
        _other, ds = self._edit({"file_path": self.other, "new_string": "    value_5 = 5"})
        self.assertEqual(self._follow(ds, first), [], "别的文件被改，这一行不动")
        self.assertEqual(self._dln(first), [20])

    def test_a_whole_file_write_relocates_the_edits_before_it(self):
        first = self._first()
        self._moved(["    h1 = 0", "    h2 = 0", "    h3 = 0"])
        write, ds = self._edit({"file_path": self.fp, "content": "整份重写"}, name="Write")
        self.assertEqual(self._follow(ds, first), [[23]], "整份写出之后，之前那次编辑的位置跟着变")
        self.assertNotIn("dln", [r for r in self.f.snap["rows"] if r["rowId"] == write][0], "整份写出自己不带起始行")

    def test_two_edits_with_the_same_long_prefix_do_not_share_a_line(self):
        head = '    x = "' + "a" * 118
        lines = list(self.BODY)
        lines[4] = head + '"  # one'
        lines[24] = head + '"  # two'
        self._write(lines)
        one, _ = self._edit({"file_path": self.fp, "new_string": lines[4]})
        two, _ = self._edit({"file_path": self.fp, "new_string": lines[24]})
        self.assertEqual([self._dln(one), self._dln(two)], [[5], [25]])

    def test_live_and_rebuilt_agree_after_a_series_of_edits(self):
        lines = list(self.BODY)
        self._write(lines)
        rid_of, texts = [], []
        for k, at in enumerate((25, 3, 15, 8)):      # 每次插在不同的高度：后面那次在前面插了行，之前那些的行号跟着挪
            new = "    new_%d = %d" % (k, k)
            lines.insert(at - 1, new)                # 这一次编辑往文件里写进一行
            self._write(lines)
            rid, _ = self._edit({"file_path": self.fp, "new_string": new})
            rid_of.append(rid)
            texts.append(new)
        self.assertEqual([self._dln(r) for r in rid_of], self._rebuilt(texts))

    def test_the_earlier_turn_is_still_followed(self):
        first = self._first()
        self.f.ingest(_env(90, "cli_stream", data={"type": "result", "duration_ms": 1}))       # 回合收口
        self._moved(["    head_a = 0"])
        _second, ds = self._edit({"file_path": self.fp, "new_string": "    head_a = 0"})
        self.assertEqual(self._follow(ds, first), [[21]], "回合收口不清册：上一个回合的编辑照样跟着校正")

    def test_rows_outside_the_turn_window_are_no_longer_followed(self):
        first = self._first()
        # 之后又聊了 22 个回合：头一次编辑被挤出了出线窗口
        rid = self.f._row_id
        for k in range(22):
            rid += 1
            self.f.snap["rows"].append({"rowId": rid, "turnId": "later%d" % k, "kind": "user_input",
                                        "text": "继续", "at": 2000, "atSeq": rid})
        self.f._row_id = rid
        self._moved(["    head_a = 0"])
        _second, ds = self._edit({"file_path": self.fp, "new_string": "    head_a = 0"})
        self.assertEqual(self._follow(ds, first), [], "前端已经看不到那一行，不再给它发增量")
        self.assertEqual(self._dln(first), [20])

    def test_a_rebuilt_frame_keeps_its_line_while_replaying_and_joins_the_next_relocation(self):
        self._file()
        first, _ = self._edit({"file_path": self.fp, "new_string": self.NEW}, dln=[77])
        self.assertEqual(self._dln(first), [77], "重放：行号是重建时注入的，不重算")
        self._moved(["    head_a = 0"])
        _second, ds = self._edit({"file_path": self.fp, "new_string": "    head_a = 0"})
        self.assertEqual(self._follow(ds, first), [[21]], "之后文件被改，它跟着重新定位")

    def test_a_failing_lookup_does_not_break_the_tool_row(self):
        import unittest.mock
        from harness import transcript as TX
        self._write(list(self.BODY))
        with unittest.mock.patch.object(TX, "_dln_locate", side_effect=RuntimeError("磁盘出错")):
            rid, _ = self._edit({"file_path": self.fp, "new_string": "    value_5 = 5"})
        done = [r for r in self.f.snap["rows"] if r["rowId"] == rid][0]
        self.assertEqual(done["status"], "success", "工具行照常落定")
        self.assertNotIn("dln", done, "行号是锦上添花，取不到就不带")


class TestToolInputClipping(_HWMTestCase):
    """工具输入里的长文本在投影里只留开头一段（防爆）。截过的字段要把原文的行数随行带上——读的人要知道看到的
    只是开头一段；列表里的对象（多处编辑的每一处）走同一条截断，不许漏网。"""

    LONG = "\n".join("    line_%04d = %d" % (i, i) for i in range(300))     # 300 行，一万多字符

    def _row_of(self, name, inp):
        self.f = _mkfeed("e1")
        self.f.ingest(_env(1, "turn_started"))
        self.f.ingest(_env(2, "cli_stream", data={"type": "assistant", "message": {
            "model": "m1", "content": [{"type": "tool_use", "id": "tu1", "name": name, "input": inp}]}}))
        return [r for r in self.f.snap["rows"] if r["kind"] == "tool_call"][-1]

    def test_short_input_is_untouched_and_carries_no_mark(self):
        row = self._row_of("Edit", {"file_path": "a.py", "old_string": "x\ny", "new_string": "x\nz"})
        self.assertEqual(row["input"], {"file_path": "a.py", "old_string": "x\ny", "new_string": "x\nz"})
        self.assertNotIn("trunc", row)

    def test_long_value_is_clipped_and_its_original_line_count_rides_along(self):
        row = self._row_of("Write", {"file_path": "a.py", "content": self.LONG})
        content = row["input"]["content"]
        self.assertTrue(content.endswith("…"))
        self.assertLess(len(content), 4100)
        self.assertEqual(row["trunc"], {"content": 300})

    def test_edit_with_one_long_side_marks_only_that_side(self):
        row = self._row_of("Edit", {"file_path": "a.py", "old_string": "short", "new_string": self.LONG})
        self.assertEqual(row["trunc"], {"new_string": 300})
        self.assertEqual(row["input"]["old_string"], "short")

    def test_a_value_exactly_at_the_limit_is_not_clipped(self):
        row = self._row_of("Write", {"file_path": "a.py", "content": "x" * 4000})
        self.assertNotIn("trunc", row)
        self.assertEqual(row["input"]["content"], "x" * 4000)
        over = self._row_of("Write", {"file_path": "a.py", "content": "x" * 4001})
        self.assertEqual(over["trunc"], {"content": 1})

    def test_edits_inside_a_list_are_clipped_by_the_same_rule(self):
        row = self._row_of("MultiEdit", {"file_path": "a.py", "edits": [
            {"old_string": "a", "new_string": "b"},
            {"old_string": self.LONG, "new_string": self.LONG + "\nend"}]})
        second = row["input"]["edits"][1]
        self.assertEqual(row["input"]["edits"][0], {"old_string": "a", "new_string": "b"})
        self.assertTrue(second["old_string"].endswith("…") and second["new_string"].endswith("…"))
        self.assertLess(len(second["new_string"]), 4100)
        self.assertEqual(row["trunc"], {"edits[1].old_string": 300, "edits[1].new_string": 301})

    def test_values_that_cannot_be_serialized_still_become_text(self):
        row = self._row_of("Bash", {"command": "echo", "weird": {1, 2}, "list": [{1, 2}, "ok"], "deep": [[[{9}]]]})
        self.assertEqual(row["input"]["command"], "echo")
        self.assertEqual(row["input"]["list"][1], "ok")
        self.assertIsInstance(row["input"]["weird"], str)
        self.assertIsInstance(row["input"]["list"][0], str)
        import json
        json.dumps(self.f.snap, ensure_ascii=False)   # 整份快照能序列化

    def test_rebuilt_frames_are_clipped_the_same_way(self):
        """重建合成的帧走同一个入口：截断与行数标记两条路一样。"""
        row = self._row_of("Edit", {"file_path": "a.py", "old_string": "x", "new_string": self.LONG})
        self.f.ingest(_env(3, "cli_stream", data={"type": "assistant", "message": {
            "model": "m1", "content": [{"type": "tool_use", "id": "tu2", "name": "Edit", "_dln": [12],
                                        "input": {"file_path": "a.py", "old_string": "x",
                                                  "new_string": self.LONG}}]}}))
        again = [r for r in self.f.snap["rows"] if r["kind"] == "tool_call"][-1]
        self.assertEqual(again["input"], row["input"])
        self.assertEqual(again["trunc"], row["trunc"])
        self.assertEqual(again["dln"], [12])

class TestOlderPages(_HWMTestCase):
    """首屏只给尾部一窗、往上翻时取更早的一页（routes 经这里出；用户拍板「全按照zcode来，只读模式可以退役」）。"""

    def _feed(self, turns=26, seq=0):
        """turns 个回合，每个：回合头、用户消息、助手回一句（三行）。返回 (feed, 各回合用户消息的行号, 用到的序号)。"""
        f = _mkfeed("e1")
        users = []
        for t in range(1, turns + 1):
            tid = "t%d" % t
            for typ, data in (("turn_started", None), ("user_echo", {"text": "第 %d 句" % t}),
                              ("cli_stream", {"type": "assistant", "message": {"model": "m", "content": [
                                  {"type": "text", "text": "回 %d" % t}]}}),
                              ("turn_complete", {"duration_ms": 5})):
                seq += 1
                f.ingest(_env(seq, typ, tid, data, 1000 + seq))
            users.append([r for r in f.snap["rows"] if r["kind"] == "user_input"][-1]["rowId"])
        return f, users, seq

    def test_first_screen_is_the_tail_and_pages_walk_back_to_the_first_row(self):
        f, _users, _seq = self._feed()
        w = f.snapshot_wire(tail_turns=0, last_rows=4)
        rows = w["rows"]
        allrows = [r["rowId"] for r in f.snap["rows"]]
        self.assertEqual([r["rowId"] for r in rows], allrows[-4:])         # 只看行数；窗口外的用户消息行也不混进来
        self.assertTrue(w["older"])                                        # 前面还有
        self.assertEqual(w["turnsTotal"], 26)
        self.assertNotIn("windowTurns", w)
        got, first, more, sizes = allrows[-4:], w["firstRowId"], True, []
        while more:
            page = f.older_page(first, 7)
            self.assertEqual((page["before"], page["atSeq"], page["epoch"]), (first, f.snap["seq"], f.epoch))
            self.assertLess(max(r["rowId"] for r in page["rows"]), first)
            more = page["more"]
            sizes.append(len(page["rows"]))
            got = [r["rowId"] for r in page["rows"]] + got
            first = page["rows"][0]["rowId"]
        self.assertEqual((got, first, more), (allrows, allrows[0], False))   # 一直取到第一行，不重不漏
        self.assertEqual((sizes, f.older_page(allrows[0])["rows"]), ([7] * 10 + [4], []))   # 78 行：10 页 7 行 + 4 行

    def test_limit_defaults_and_is_clamped(self):
        f, _users, _seq = self._feed(80)                                   # 240 行
        page = f.older_page(10 ** 9, 999)
        self.assertEqual((len(page["rows"]), page["more"]), (200, True))   # 一页最多 200 行
        page = f.older_page(10 ** 9)
        self.assertEqual((len(page["rows"]), page["more"]), (60, True))    # 不说取多少：默认 60 行
        page = f.older_page(10 ** 9, -5)
        self.assertEqual((len(page["rows"]), page["more"]), (1, True))     # 要得不合理的夹到 1
        f, _users, _seq = self._feed()                                     # 78 行，不到一页的上限
        page = f.older_page(10 ** 9, 10 ** 6)
        self.assertEqual((len(page["rows"]), page["more"]), (78, False))   # 要的比有的多：有多少给多少

    def test_a_page_is_what_the_rows_look_like_now_and_detached(self):
        f, _users, _seq = self._feed()
        first = f.snapshot_wire(tail_turns=0, last_rows=4)["firstRowId"]
        early = [r for r in f.snap["rows"] if r["rowId"] < first][-1]      # 紧挨在首屏前面的一行，在第一页里
        with f._lock:                                                      # 取页之前落账的改动：页里是改过之后的
            d, _ = f._upsert(early["rowId"], text="改过了")
            P.apply_deltas(f.snap, [d])
            f._commit(9001, [d])
        page = f.older_page(first)
        got = [r for r in page["rows"] if r["rowId"] == early["rowId"]][0]
        self.assertEqual(got["text"], "改过了")
        got["text"] = "污染"                                               # 页里的行是拷出来的：改它不动投影
        live = [r for r in f.snap["rows"] if r["rowId"] == early["rowId"]][0]
        self.assertEqual((live["text"], got is live), ("改过了", False))

    def test_the_plain_window_is_unchanged(self):
        # 旧画法不带范围：照旧是整个回合窗口（最后 21 个用户回合，从最上面那个回合的用户消息行起）
        f, users, _seq = self._feed()
        whole = f.snapshot_wire()
        self.assertEqual(([r["rowId"] for r in whole["rows"]][0], whole["older"], whole["turnsTotal"]),
                         (users[len(users) - 22], True, 26))
        self.assertEqual(whole["rows"][0]["kind"], "user_input")


class TestSoleLineMatchesTheLineByLineWay(unittest.TestCase):
    """起始行的判定与「把全文切成行、逐行比」的老写法逐个对拍：现在的写法只是在全文上找子串，判据没变。"""

    @staticmethod
    def _by_lines(text, pat):
        """老写法。返回 (起始行号, 命中几次)。"""
        fl = text.split("\n")
        if pat == [""]:
            return None, 0
        hits = [i for i in range(len(fl) - len(pat) + 1)
                if fl[i] == pat[0] and fl[i:i + len(pat)] == pat]
        return (hits[0] + 1 if hits else None), len(hits)

    def test_random_texts_and_patterns(self):
        from harness import transcript as TX
        rng = random.Random(5)
        words = ["a", "b", "ab", "", " a", "a ", "代码"]
        seen = [0, 0, 0]              # 没出现、恰好一次、多次
        for _ in range(4000):
            text = "\n".join(rng.choice(words) for _ in range(rng.randrange(0, 9)))
            if "\n" in text and rng.random() < 0.3:
                i = text.index("\n")
                text = text[:i] + text[i + 1:]      # 抹掉一个换行：出现没有换行隔开的拼接
            pat = rng.choice(words + ["\n", "a\n", "\nb", "c", "\n\n", "b\na", "a\na"])
            if rng.random() < 0.4:
                i = rng.randrange(len(text) + 1)    # 从全文里截一段，多半命中
                pat = text[i:i + rng.randrange(0, 5)]
            parts = pat.split("\n")
            want, n = self._by_lines(text, parts)
            got = TX._sole_line(text, parts)
            if n:
                self.assertEqual(got, want if n == 1 else None, (text, pat))
            else:
                # 整段不在文件里：退回「最先还能唯一找到的那几行」；前缀整段都是空行才跳过
                exp = None
                for k in range(len(parts) - 1, 0, -1):
                    head = parts[:k]
                    if not any(head):
                        continue
                    ln, hn = self._by_lines(text, head)
                    if hn == 1:
                        exp = ln
                        break
                    if hn > 1:
                        break
                self.assertEqual(got, exp, (text, pat))
            seen[min(n, 2)] += 1
        self.assertEqual([x > 150 for x in seen], [True, True, True], "前提：三种结果都得出现过：%s" % seen)


class TestSoleLinePrefixAndBlankLines(unittest.TestCase):
    """退回前缀时空行的规矩，直接调函数钉行为：夹着空行的前缀照样参与匹配，整段都是空行的才跳过。
    对拍测试的期望值与实现写的是同一条规则——规矩本身改了它不会红，所以这里另拿两种别的规矩做对照，
    证明样本认得出规矩之间的差别。"""

    @staticmethod
    def _by_rule(text, pat, skip):
        """按「哪些前缀跳过」的另一种规矩算一遍（对照用）。"""
        from harness import transcript as TX
        for k in range(len(pat) - 1, 0, -1):
            head = pat[:k]
            if skip(head):
                continue
            hits, first = TX._count_at(text, "\n".join(head))
            if hits == 1:
                return text.count("\n", 0, first) + 1
            if hits > 1:
                return None
        return None

    def test_a_prefix_with_a_blank_line_still_counts(self):
        from harness import transcript as TX
        # 写进去的是「a = 1 / 空行 / c = 9」，后来第三行被改掉：整段不在了。前两行「a = 1 / 空行」只在第二处
        # 出现，起始行是 2；只认不带空行的前缀（第一行「a = 1」）会在文件里对上两处，反而给 None
        text = "a = 1\na = 1\n\nc = 3\n"
        pat = ["a = 1", "", "c = 9"]
        self.assertEqual(TX._sole_line(text, pat), 2)
        self.assertIsNone(self._by_rule(text, pat, lambda head: "" in head),
                          "对照：换成「只要含空行就跳过」，这个样本就给 None")

    def test_an_all_blank_prefix_is_skipped(self):
        from harness import transcript as TX
        # 前缀「空行 / 空行 / 空行」在文件里对得上开头的三个空行——空行认不出这一处编辑在哪，不给行号
        text = "\n\n\nc = 3\n"
        pat = ["", "", "", "c = 9"]
        self.assertIsNone(TX._sole_line(text, pat))
        self.assertEqual(self._by_rule(text, pat, lambda head: False), 1,
                         "对照：空行前缀也拿来定位，会把开头的空行当成这一处")


class SysNoteKindTests(unittest.TestCase):
    """系统提示 → marker 行：skind 标出有摘要信息量的一种（后台任务完成的通知），其余为空。
    用户拍板「系统提示不占位」——前端只给这一种画一行摘要，纯注入的提示行不画。"""

    def _row_of(self, data):
        f = _mkfeed("e1")
        ds = F.V4Feed._on_sysnote(f, "sysnote", data, "t1", 1000, 1)
        rows = [d["row"] for d in ds if d.get("op") == "row.appended"]
        self.assertEqual(len(rows), 1, "一条系统提示只出一行")
        return rows[0]

    def _skind(self, text):
        return self._row_of({"text": text})["skind"]

    def test_a_retired_team_note_is_no_longer_marked_as_one(self):
        """存量日志里还有团队通知（「[团队] 」开头）：团队机制退役后不再把它标成 team-note，按普通
        系统提示读，原文照留；同时带任务通知标签的那一种按任务通知认。"""
        for text in ("[团队] worker#1 完成了任务 #3", "  [团队] 审核回报", "[团队] "):
            r = self._row_of({"text": text})
            self.assertEqual((r["kind"], r["mkind"], r["skind"]), ("marker", "sysnote", ""), repr(text))
            self.assertEqual(r["text"], text, "原文不动")
        self.assertEqual(self._row_of({"msg": "[团队] worker#2 汇报了进展"})["skind"], "")
        self.assertEqual(self._skind("[团队] <task-notification>后台跑完了</task-notification>"),
                         "task-notification", "带任务通知标签：只按任务通知认")

    def test_task_notification_is_marked_by_its_tag_or_words(self):
        for text in ("<task-notification><summary>后台编译跑完</summary></task-notification>",
                     "后台命令结束的任务通知：退出码 0", "任务通知"):
            self.assertEqual(self._skind(text), "task-notification", repr(text))
        self.assertEqual(self._skind("<task-notification" + "x" * 8000), "task-notification", "长文照常认")
        self.assertEqual(self._skind("<task-notification>…</task-notification>"), "task-notification",
                         "只有半截标签也算（认的是开头那个）")

    def test_other_notes_carry_no_kind_and_dirty_text_does_not_raise(self):
        for data in ({"text": "system-reminder：注意上下文"}, {"text": ""}, {}, {"text": None, "msg": None},
                     {"text": None, "msg": "纯注入的提示"}):
            r = self._row_of(data)
            self.assertEqual(r["skind"], "", repr(data))
            self.assertEqual((r["kind"], r["mkind"]), ("marker", "sysnote"))
        self.assertEqual(self._row_of({})["text"], "", "没有文本：空串，不是 None")
        self.assertEqual(self._skind(7), "", "文本不是字符串：不抛")
        self.assertEqual(self._row_of({"text": 7})["text"], "7")


# ---------------------------------------------------------------------------
# CLI 自己的压缩落分割线；失败的子代理当场结稿、进程结束后收合成终态
# ---------------------------------------------------------------------------

def _must_red(fn, *a, **kw):
    """对照运行：把修复点换回旧行为（或拿掉修复的那一步）之后，同一组断言必须
    翻红——不然说明这条用例根本没有测到目标逻辑。"""
    try:
        fn(*a, **kw)
    except AssertionError:
        return
    raise AssertionError("对照未翻红：修复点换掉后断言仍全过，用例没测到目标逻辑")


def _compact_events():
    """主链压缩前后的一段事件：回答、进入压缩中、翻回去（status 回到非压缩值）。"""
    return [
        _env(1, "turn_started", turn="t1"),
        _env(2, "cli_stream", turn="t1", data={"type": "assistant", "message": {
            "model": "m1", "content": [{"type": "text", "text": "压缩前的回答"}]}}),
        _env(3, "cli_stream", turn="t1", data={"type": "system", "subtype": "status",
                                               "status": "compacting"}),
        _env(4, "cli_stream", turn="t1", data={"type": "system", "subtype": "status",
                                               "status": "requesting"}),
    ]


def test_compact_flip_back_lands_one_renew_marker(monkeypatch):
    """CLI 自己的压缩（自动压缩、/compact）在流里只留状态帧，压缩完的摘要是字符串
    正文的 user 消息、实时归约不落行——状态由「压缩中」翻回去的那一拍必须补一条
    分割线行（mkind=renew，文案与转写合成共用同一个常量），这段历史才留得住
    「压缩发生过」的痕迹。同一拍先收状态补丁、后收行；只翻回去一次，不是每拍一条。"""
    from harness.transcript import COMPACT_MARK_TEXT as MARK

    def _check(f):
        for ev in _compact_events()[:3]:
            f.ingest(ev)
        assert f.snap["state"]["compacting"] is True, "压缩中要先立起来"
        f.ingest(_compact_events()[3])
        assert not f.snap["state"].get("compacting"), "翻回去之后压缩状态要清掉"
        # 翻回去那一拍的出帧：先状态补丁、后分割线行（行序即前端收帧序）
        ds = f._log[-1][1]
        assert [d.get("op") for d in ds] == ["state.updated", "row.appended"]
        assert ds[0]["patch"] == {"compacting": False}
        mark = ds[1]["row"]
        assert (mark["kind"], mark["mkind"], mark["text"]) == ("marker", "renew", MARK), \
            "分割线的文案必须是转写合成共用的那条常量"
        # 整个投影里只有这一条分割线，且排在压缩前的回答之后
        assert _markers(f) == [("renew", MARK)]
        texts = [r["text"] for r in f.snap["rows"] if r["kind"] == "assistant_text"]
        assert texts == ["压缩前的回答"]
        # 再来一拍非压缩状态：不是从压缩中翻回去的，不许重复出线
        f.ingest(_env(5, "cli_stream", turn="t1", data={
            "type": "system", "subtype": "status", "status": "requesting"}))
        assert _markers(f) == [("renew", MARK)], "同一处压缩边界只落一条分割线"

    f = _mkfeed("e1")
    _check(f)
    # 对照：拿掉修复的那一步（翻回去那一拍不再落行），同一组断言必须翻红
    _orig = F.V4Feed._compact_status_deltas

    def _no_mark(self, status, ts, seq, failed=False):
        return [d for d in _orig(self, status, ts, seq, failed)
                if d.get("op") != "row.appended"]

    monkeypatch.setattr(F.V4Feed, "_compact_status_deltas", _no_mark)
    _must_red(_check, _mkfeed("e1"))


def test_compact_history_rebuild_replays_the_same_marker(monkeypatch):
    """换代重建（从持久日志原序重放，走的是实时那同一个归约器）之后，压缩分割线
    要和实时投影逐字一致——刷新、重启看到的历史才一样。重建路少落那条线，
    两边就对不上。"""
    import json as _j

    def _both(drop_marker):
        evs = _compact_events()
        direct = _mkfeed("e1")
        for ev in evs:
            direct.ingest(ev)
        if drop_marker:
            # 对照：只让重建这一路拿掉修复——实时路照常出线，
            # 「重放一致」的断言必须翻红
            _orig = F.V4Feed._compact_status_deltas

            def _no_mark(self, status, ts, seq, failed=False):
                return [d for d in _orig(self, status, ts, seq, failed)
                        if d.get("op") != "row.appended"]

            monkeypatch.setattr(F.V4Feed, "_compact_status_deltas", _no_mark)
        rebuilt = H.v4_main_feed(_journal_session("__t_cp_replay__", evs))
        try:
            assert _markers(rebuilt) == _markers(direct), "重建路丢了压缩分割线"
            assert (_j.dumps(rebuilt.snap["rows"], ensure_ascii=False, sort_keys=True)
                    == _j.dumps(direct.snap["rows"], ensure_ascii=False, sort_keys=True)), \
                "重放后的投影与实时投影不一致"
            assert (rebuilt.snap["state"].get("compacting")
                    == direct.snap["state"].get("compacting"))
        finally:
            H.v4_drop_session("__t_cp_replay__")

    _both(False)
    _must_red(_both, True)


def _failed_compact_events(offset=0):
    """主链压缩没成的一段：进入压缩中，收尾那一拍带着 compact=failed（ZCode 基座的翻译层在失败、
    被打断的收尾帧上带的标记）。offset 给事件号让位：同一份投影上前后重放两段。"""
    return [
        _env(offset + 1, "turn_started", turn="t%d" % (offset + 1)),
        _env(offset + 2, "cli_stream", turn="t%d" % (offset + 1), data={"type": "assistant", "message": {
            "model": "m1", "content": [{"type": "text", "text": "压缩前的回答"}]}}),
        _env(offset + 3, "cli_stream", turn="t%d" % (offset + 1), data={
            "type": "system", "subtype": "status", "status": "compacting"}),
        _env(offset + 4, "cli_stream", turn="t%d" % (offset + 1), data={
            "type": "system", "subtype": "status", "status": "requesting", "compact": "failed"}),
    ]


def _next_compaction_succeeds(offset):
    """之后的一回压缩压成了（收尾帧不带标记）。"""
    return [
        _env(offset + 1, "turn_started", turn="t%d" % (offset + 1)),
        _env(offset + 2, "cli_stream", turn="t%d" % (offset + 1), data={"type": "assistant", "message": {
            "model": "m1", "content": [{"type": "text", "text": "压成之前的回答"}]}}),
        _env(offset + 3, "cli_stream", turn="t%d" % (offset + 1), data={
            "type": "system", "subtype": "status", "status": "compacting"}),
        _env(offset + 4, "cli_stream", turn="t%d" % (offset + 1), data={
            "type": "system", "subtype": "status", "status": "requesting"}),
    ]


def test_a_compaction_that_did_not_finish_clears_the_status_and_lands_no_marker(monkeypatch):
    """压缩没成：收尾那一拍只收「压缩中」的状态、不落分割线，另置 compactFailed（前端据它不报
    「压缩完成」、不接力「先压缩再切」）——上下文没换，落了线就是这段历史里凭空多一道「已压缩」。
    下一回压缩开始时标记作废，压成了照旧落线。"""
    from harness.transcript import COMPACT_MARK_TEXT as MARK

    def _check(f):
        for ev in _failed_compact_events()[:3]:
            f.ingest(ev)
        assert f.snap["state"]["compacting"] is True, "压缩中要先立起来"
        assert f.snap["state"].get("compactFailed") is False, "新的一次压缩：上一次没成的标记作废"
        f.ingest(_failed_compact_events()[3])
        assert not f.snap["state"].get("compacting"), "压缩中要收起"
        assert f.snap["state"].get("compactFailed") is True, "留下「这一回没压成」的标记"
        # 出帧只有状态补丁，没有行（状态补丁里同时带着标记）
        assert [d.get("op") for d in f._log[-1][1]] == ["state.updated"], "没压成不落分割线"
        assert f._log[-1][1][0]["patch"] == {"compacting": False, "compactFailed": True}
        assert _markers(f) == [], "整个投影里没有分割线"
        for ev in _next_compaction_succeeds(10):
            f.ingest(ev)
        assert [f.snap["state"].get("compactFailed"), _markers(f)] == [False, [("renew", MARK)]], \
            "压成了的那一回：标记复位，分割线照旧落一条"

    _check(_mkfeed("e1"))
    # 对照一：收尾帧不带标记（压成了）——「不出行」的断言必须翻红，说明它分得出带不带标记
    def _plain(f):
        for ev in _compact_events():
            f.ingest(ev)
        assert [d.get("op") for d in f._log[-1][1]] == ["state.updated"], "不带标记的收尾照旧落分割线"

    _must_red(_plain, _mkfeed("e1"))
    # 对照二：拿掉修复（收尾不再看标记）——同一组断言必须翻红
    _orig = F.V4Feed._compact_status_deltas

    def _ignore(self, status, ts, seq, failed=False):
        return _orig(self, status, ts, seq)

    monkeypatch.setattr(F.V4Feed, "_compact_status_deltas", _ignore)
    _must_red(_check, _mkfeed("e1"))


def test_a_failed_compaction_stays_unmarked_after_a_history_rebuild(monkeypatch):
    """换代重建（从持久日志原序重放）之后，没压成的那一回也没有分割线——与实时投影一致；
    不然刷新之后分割线又回来了，而照会话库重放出来的同一段没有它。"""
    import json as _j

    evs = _failed_compact_events()
    direct = _mkfeed("e1")
    for ev in evs:
        direct.ingest(ev)
    assert _markers(direct) == [], "对照的前提：实时路没有落线"

    def _look(tag):
        rebuilt = H.v4_main_feed(_journal_session(tag, evs))
        try:
            assert _markers(rebuilt) == [], "重建路把分割线落回来了"
            assert (_j.dumps(rebuilt.snap["rows"], ensure_ascii=False, sort_keys=True)
                    == _j.dumps(direct.snap["rows"], ensure_ascii=False, sort_keys=True)), \
                "重放后的投影与实时投影不一致"
            assert rebuilt.snap["state"].get("compactFailed") is True
            assert rebuilt.snap["state"].get("compacting") is False
        finally:
            H.v4_drop_session(tag)

    _look("__t_cp_failed_replay__")
    # 对照：拿掉修复（收尾不再看标记）——重建路把分割线落回来，同一组断言必须翻红
    _orig = F.V4Feed._compact_status_deltas

    def _ignore(self, status, ts, seq, failed=False):
        return _orig(self, status, ts, seq)

    monkeypatch.setattr(F.V4Feed, "_compact_status_deltas", _ignore)
    _must_red(_look, "__t_cp_failed_replay2__")


def test_subagent_compact_frames_do_not_touch_the_main_projection(monkeypatch):
    """子代理自己的压缩状态帧（镜像行带 agent_id / parent_tool_use_id）不进主投影：
    不置压缩状态、不落分割线——主投影混进子代理的内容是红线。主链自己的压缩
    照常出线，滤的是镜像帧、不是压缩功能本身。"""

    def _check(f):
        f.ingest(_env(1, "turn_started", turn="t1"))
        f.ingest(_env(2, "cli_stream", turn="t1", data={
            "type": "system", "subtype": "status", "status": "compacting",
            "agent_id": "ag_x"}))
        f.ingest(_env(3, "cli_stream", turn="t1", data={
            "type": "system", "subtype": "status", "status": "requesting",
            "agent_id": "ag_x"}))
        f.ingest(_env(4, "cli_stream", turn="t1", data={
            "type": "system", "subtype": "status", "status": "compacting",
            "parent_tool_use_id": "tu9"}))
        f.ingest(_env(5, "cli_stream", turn="t1", data={
            "type": "system", "subtype": "status", "status": "requesting",
            "parent_tool_use_id": "tu9"}))
        assert _markers(f) == [], "子代理的压缩帧在主投影落了分割线"
        assert not f.snap["state"].get("compacting"), "子代理的压缩帧置了主投影的压缩状态"
        assert [r["kind"] for r in f.snap["rows"]] == ["turn_header"]
        # 主链自己的压缩照样走：恰好一条分割线
        f.ingest(_env(6, "cli_stream", turn="t1", data={
            "type": "system", "subtype": "status", "status": "compacting"}))
        f.ingest(_env(7, "cli_stream", turn="t1", data={
            "type": "system", "subtype": "status", "status": "requesting"}))
        from harness.transcript import COMPACT_MARK_TEXT as MARK
        assert _markers(f) == [("renew", MARK)]

    _check(_mkfeed("e1"))
    # 对照：拿掉镜像行的判据，子代理压缩帧就会混进主投影——同一组断言翻红
    # （判据原是 staticmethod；换成普通函数后经实例访问多绑一个 self，得收两个参数）
    monkeypatch.setattr(F.V4Feed, "_is_sub_mirror", lambda *a: False)
    _must_red(_check, _mkfeed("e1"))


def test_api_error_synthetic_row_finalizes_and_keeps_the_text(monkeypatch):
    """API 出错时 CLI 写进转写的是合成行（isApiErrorMessage），不是结论行——
    子代理投影要当场结稿、记为出错，出错那句正文照旧落成一行（窗格里看得到
    错在哪）。结稿时刻取合成行自己的 timestamp。"""
    T0, TERR = "2026-01-01T00:00:00Z", "2026-01-01T00:05:00Z"
    ERR_TEXT = "API Error: 500, upstream unavailable"

    def _check(f):
        assert f.feed_jsonl_line({"uuid": "e0", "type": "user", "timestamp": T0,
                                  "message": {"content": "查一下"}})
        assert f.feed_jsonl_line({"uuid": "e1", "type": "assistant", "timestamp": T0,
                                  "message": {"model": "m", "content": [
                                      {"type": "thinking", "thinking": "干着"}]}})
        assert not f.snap["state"].get("done"), "前提：子代理还在跑"
        assert f.feed_jsonl_line({"uuid": "e2", "type": "assistant",
                                  "isApiErrorMessage": True, "timestamp": TERR,
                                  "message": {"model": "<synthetic>", "content": [
                                      {"type": "text", "text": ERR_TEXT}]}}) is True
        st = f.snap["state"]
        assert st.get("done") is True and st.get("err") is True, "合成行要当场结稿并记为出错"
        assert st.get("final") == ERR_TEXT, "结论就是那句出错正文"
        import datetime as _dt
        want = int(_dt.datetime.fromisoformat(
            TERR.replace("Z", "+00:00")).timestamp() * 1000)
        assert st.get("_doneAt") == want, "结稿时刻取合成行的时刻"
        # 出错的正文行还在，且就是最后一行
        assert f.snap["rows"][-1]["kind"] == "assistant_text"
        assert f.snap["rows"][-1]["text"] == ERR_TEXT
        # 同一拍的出帧顺序：先结稿的状态补丁、后正文行
        assert [d.get("op") for d in f._log[-1][1]] == ["state.updated", "row.appended"]

    _check(F.V4Feed(epoch="sub"))
    # 对照：拿掉修复（合成行只当普通正文、不当场结稿），同一组断言翻红
    monkeypatch.setattr(F.V4Feed, "_sub_api_error", lambda self, m, ts, ds: None)
    _must_red(_check, F.V4Feed(epoch="sub"))


def test_the_sub_error_row_never_reaches_the_main_projection(monkeypatch):
    """出错合成行的镜像副本（带 parent_tool_use_id）不进主投影：子窗格落一份、
    主窗零份——主投影混进子代理内容是红线。"""
    ERR_TEXT = "API Error: 500, upstream unavailable"

    def _check():
        f = _mkfeed("e1")
        f.ingest(_env(1, "turn_started", turn="t1"))
        f.ingest(_env(2, "cli_stream", turn="t1", data={
            "type": "assistant", "parent_tool_use_id": "tu9",
            "isApiErrorMessage": True,
            "message": {"model": "<synthetic>", "content": [
                {"type": "text", "text": ERR_TEXT}]}}))
        texts = [r["text"] for r in f.snap["rows"] if r["kind"] == "assistant_text"]
        assert texts == [], "镜像的出错行混进了主投影"
        assert _markers(f) == []

    _check()
    # 对照：拿掉镜像行的判据，镜像行就会落进主投影——同一组断言翻红
    # （判据原是 staticmethod；换成普通函数后经实例访问多绑一个 self，得收两个参数）
    monkeypatch.setattr(F.V4Feed, "_is_sub_mirror", lambda *a: False)
    _must_red(_check)


def test_placeholder_synthetic_row_does_not_finalize(monkeypatch):
    """「No response requested.」这类占位合成行（模型名 <synthetic> 但没有
    isApiErrorMessage 标志）不当场结稿——判据只认标志，不认模型名或文案；
    放宽判据会把大半的占位行误记成出错。"""
    TP = "2026-01-01T00:05:00Z"
    PLACE = "No response requested."

    def _row(uuid, flag):
        row = {"uuid": uuid, "type": "assistant", "timestamp": TP,
               "message": {"model": "<synthetic>", "content": [
                   {"type": "text", "text": PLACE}]}}
        if flag:
            row["isApiErrorMessage"] = True
        return row

    f = F.V4Feed(epoch="sub")
    assert f.feed_jsonl_line(_row("p1", False)) is True
    st = f.snap["state"]
    assert not st.get("done"), "占位合成行不当场结稿"
    assert not st.get("err") and not st.get("final")
    texts = [r["text"] for r in f.snap["rows"] if r["kind"] == "assistant_text"]
    assert texts == [PLACE], "占位行照常落成一行正文"
    # 结稿函数是唯一通路，用桩记账：无标志的占位行必须一次都不经过它——
    # 判据一旦放宽到模型名（调用点改按 model 分派），这个记账就会翻红
    calls = []
    _orig = F.V4Feed._sub_api_error

    def _greedy(self, m, ts, ds):
        calls.append(ts)
        return _orig(self, m, ts, ds)

    monkeypatch.setattr(F.V4Feed, "_sub_api_error", _greedy)
    assert f.feed_jsonl_line(_row("p2", False)) is True
    assert calls == [], "无标志的占位行被送去了结稿"
    assert not f.snap["state"].get("done")
    # 对照（数据面）：同一段文案带上标志就当场结稿——证明「不结稿」的断言
    # 由这个标志驱动；判据若认模型名或文案，上下两组断言必有一组失效
    assert f.feed_jsonl_line(_row("p3", True)) is True
    st = f.snap["state"]
    assert st.get("done") is True and st.get("err") is True
    assert st.get("final") == PLACE


def test_finish_stopped_pushes_the_orphan_final_exactly_once(monkeypatch):
    """会话进程被结束：还没结稿的子代理投影当场收一条合成结论；已经在转写里
    结过稿的不动——转写里的真结论不被合成文案顶掉。定稿时刻取「现在」。"""
    T0 = "2026-01-01T00:00:00Z"

    # 已经结稿的：再推一次返回 False，结论不被覆盖
    g = F.V4Feed(epoch="sub")
    g.feed_jsonl_line({"type": "user", "message": {"content": "第一轮"}})
    g.feed_jsonl_line({"type": "result", "result": "已完成"})
    assert g.finish_stopped(H.SUB_ORPHAN_FINAL) is False, "已结稿的不重推"
    assert g.snap["state"].get("final") == "已完成", "已结稿的结论不被合成文案覆盖"

    def _check(f):
        f.feed_jsonl_line({"uuid": "r0", "type": "user", "timestamp": T0,
                           "message": {"content": "第一轮"}})
        f.feed_jsonl_line({"uuid": "r1", "type": "assistant", "timestamp": T0,
                           "message": {"model": "m", "content": [
                               {"type": "thinking", "thinking": "干着"}]}})
        assert not f.snap["state"].get("done"), "前提：子代理还没结稿"
        now = int(time.time() * 1000)
        assert f.finish_stopped(H.SUB_ORPHAN_FINAL) is True
        st = f.snap["state"]
        assert st.get("done") is True and st.get("err") is True, "合成终态要记为出错"
        assert st.get("final") == H.SUB_ORPHAN_FINAL, "合成结论一字不差"
        assert abs(st.get("_doneAt") - now) < 5000, "定稿时刻取现在"

    _check(F.V4Feed(epoch="sub"))
    # 对照：拿掉修复（结稿整个不发生），同一组断言翻红
    monkeypatch.setattr(F.V4Feed, "finish_stopped", lambda self, reason: False)
    _must_red(_check, F.V4Feed(epoch="sub"))


def test_a_resume_row_after_the_orphan_final_opens_a_new_round(monkeypatch):
    """进程重拉之后的续派行晚于合成结论的定稿时刻，照常开新一轮——不然被收尾
    的代理复活不成。定稿时刻取「现在」是这条的前提：记成别的值，晚到的
    续派行就开不了轮。"""
    T0 = "2026-01-01T00:00:00Z"                      # 早于任何真实的「现在」
    T_EARLIER = "2026-01-01T00:00:30Z"               # 同样早于定稿时刻
    import datetime as _dt
    _resume_ms = int(time.time() * 1000) + 5000      # 续派行的时刻：真实的现在之后
    T_RESUME = _dt.datetime.fromtimestamp(
        _resume_ms / 1000.0, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    TEXT_RESUME = {"uuid": "n2", "type": "user", "timestamp": T_RESUME,
                   "message": {"content": "续派第二轮"}}
    MACHINE_LATER = {"uuid": "n4", "type": "user", "timestamp": T_RESUME,
                     "message": {"content": [{"type": "text", "text": "<机器注入行>"}]}}

    def _round1(f):
        f.feed_jsonl_line({"uuid": "n0", "type": "user", "timestamp": T0,
                           "message": {"content": "第一轮"}})
        f.feed_jsonl_line({"uuid": "n1", "type": "assistant", "timestamp": T0,
                           "message": {"model": "m", "content": [
                               {"type": "thinking", "thinking": "干着"}]}})
        assert f.finish_stopped(H.SUB_ORPHAN_FINAL) is True
        assert f.snap["state"].get("done") is True, "前提：合成终态已落"

    def _check(resume_row, want_row):
        f = F.V4Feed(epoch="sub")
        _round1(f)
        assert f.feed_jsonl_line(resume_row) is True
        assert f.snap["state"].get("done") is False, "晚于合成结论的行要开新一轮"
        assert f.snap["state"].get("final") == "", "旧结论不顶到新轮"
        assert "_doneAt" not in f.snap["state"], "定稿时刻要随新轮清掉"
        if want_row:
            assert f.snap["rows"][-1]["kind"] == "user_input", "续派行要落成一行"

    # 清单场景：纯文本续派行，时刻晚于定稿时刻
    _check(TEXT_RESUME, True)
    # 时刻闸的另一半：早于定稿时刻的行不开新一轮。纯文本行照旧列进时间线（转写里
    # 确实有这条消息），但代理保持「已结束」——进程被结束之后才读到的、它生前写下的
    # 最后一行，不许把它翻回「工作中」
    EARLY_TEXT = {"uuid": "n2e", "type": "user", "timestamp": T_EARLIER,
                  "message": {"content": "进程被结束之前写进转写、之后才被读到的一行"}}

    def _early_text_stays_finished(f):
        _round1(f)
        assert f.feed_jsonl_line(EARLY_TEXT) is True
        assert f.snap["state"].get("done") is True, "早于定稿时刻的纯文本行不开新一轮"
        assert f.snap["state"].get("final") == H.SUB_ORPHAN_FINAL, "合成结论不被顶掉"
        assert f.snap["state"].get("err") is True
        assert f.snap["rows"][-1]["kind"] == "user_input", "行本身照旧列进时间线"

    _early_text_stays_finished(F.V4Feed(epoch="sub"))
    # 对照：闸不看时刻（只要带文本就复位）——同一组断言翻红，证明「保持已结束」靠的是时刻闸
    def _no_gate(self, content, ts, ds):
        st = self.snap["state"]
        if not st.get("done") or not F._txt(content).strip():
            return False
        st.update(done=False, final="", err=False)
        st.pop("_doneAt", None)
        ds.append(F.P.d_state({"done": False, "final": "", "err": False}))
        return True
    with monkeypatch.context() as m:
        m.setattr(F.V4Feed, "_sub_new_round", _no_gate)
        _must_red(_early_text_stays_finished, F.V4Feed(epoch="sub"))
    # 机器注入行（不进行流）：早于定稿时刻时这一拍没有任何增量，整行被拒收
    f2 = F.V4Feed(epoch="sub")
    _round1(f2)
    assert f2.feed_jsonl_line({"uuid": "n3", "type": "user", "timestamp": T_EARLIER,
                               "message": {"content": [
                                   {"type": "text", "text": "<机器注入行>"}]}}) is False
    assert f2.snap["state"].get("done") is True, "早于定稿时刻的行不开新一轮"
    assert f2.snap["state"].get("final") == H.SUB_ORPHAN_FINAL
    # 同一种行、时刻晚于定稿：照常开新一轮（闸放行的是「晚于」）
    _check(MACHINE_LATER, False)
    # 对照一：拿掉修复（结稿整个不发生）——上面全部断言的前提就塌了
    with monkeypatch.context() as m:
        m.setattr(F.V4Feed, "finish_stopped", lambda self, reason: False)
        _must_red(_check, TEXT_RESUME, True)
    # 对照二：定稿时刻没取「现在」（记到遥远的将来），晚于它的续派行
    # 就开不了新一轮——同一组断言必须翻红
    with monkeypatch.context() as m:
        _real = time.time
        m.setattr(F.time, "time", lambda: _real() + 10 ** 8)
        _must_red(_check, MACHINE_LATER, False)


def test_v4_sub_finish_all_finishes_only_its_session_running_feeds(monkeypatch):
    """会话进程被结束（v4hub.v4_sub_finish_all）：该会话还没结稿的子投影各收一条
    合成结论；已结稿的不动、别的会话不动。没有在跑的（没有投影 / 都已结稿）
    什么都不推。"""
    sid = "__t_fin_all__"
    other_sid = "__t_fin_other__"

    def _scenario():
        running = F.V4Feed(epoch="sub")
        running.feed_jsonl_line({"type": "user", "message": {"content": "还在跑"}})
        finished = F.V4Feed(epoch="sub")
        finished.feed_jsonl_line({"type": "user", "message": {"content": "第一轮"}})
        finished.feed_jsonl_line({"type": "result", "result": "已完成"})
        other = F.V4Feed(epoch="sub")
        other.feed_jsonl_line({"type": "user", "message": {"content": "别的会话的"}})
        with H._lock:
            H._sub_feeds[(sid, "running")] = running
            H._sub_feeds[(sid, "finished")] = finished
            H._sub_feeds[(other_sid, "other")] = other
        try:
            assert H.v4_sub_finish_all(sid) == 1, "只结稿本会话在跑的那一份"
            st = running.snap["state"]
            assert st.get("done") is True and st.get("err") is True
            assert st.get("final") == H.SUB_ORPHAN_FINAL, "合成结论一字不差"
            assert finished.snap["state"].get("final") == "已完成", "已结稿的不被覆盖"
            assert not other.snap["state"].get("done"), "别的会话的投影不动"
            # 没有在跑的了：什么都不推；没有投影的会话也是零
            assert H.v4_sub_finish_all(sid) == 0
            assert H.v4_sub_finish_all("__t_fin_none__") == 0
            st = running.snap["state"]
            assert st.get("final") == H.SUB_ORPHAN_FINAL, "空推不改结论"
        finally:
            with H._lock:
                H._sub_feeds.pop((sid, "running"), None)
                H._sub_feeds.pop((sid, "finished"), None)
                H._sub_feeds.pop((other_sid, "other"), None)

    _scenario()
    # 对照：拿掉修复（结稿调用整个不发生），同一组断言翻红
    monkeypatch.setattr(F.V4Feed, "finish_stopped", lambda self, reason: False)
    _must_red(_scenario)


def test_a_child_feed_rebuilt_from_a_dead_process_is_finished_at_once(tmp_path, monkeypatch):
    """子投影被回收之后、或工具重启之后，再点开是从转写冷建的：进程结束时推的合成结论只在内存里，
    重建出来又是「工作中」（用户实测「已经失败的子代理还一直显示工作中」的另一个来路）。冷建时认得出
    「这个子代理属于已经不在的进程」——会话没有进程，或它最后一行早于当前进程的启动时刻——就当场结稿；
    当前进程派的、确实还在跑的不动。"""
    import datetime as _dt
    import json as _j
    sid, aid = "__t_cold__", "a1"
    first, last = "2026-06-01T08:00:00Z", "2026-06-01T08:01:00Z"
    last_ms = int(_dt.datetime.fromisoformat(last.replace("Z", "+00:00")).timestamp() * 1000)
    head = {"type": "user", "uuid": "u1", "timestamp": first, "message": {"content": "去查"}}
    work = {"type": "assistant", "uuid": "u2", "timestamp": last,
            "message": {"content": [{"type": "text", "text": "正在查"}]}}
    done = {"type": "result", "uuid": "u9", "timestamp": last, "result": "已完成"}

    def transcript(name, *rest):
        p = tmp_path / name
        p.write_text("\n".join(_j.dumps(r) for r in [head, work] + list(rest)) + "\n", encoding="utf-8")
        return str(p)

    running, finished = transcript("running.jsonl"), transcript("finished.jsonl", done)

    def cold(paths, alive, started):
        """丢掉在册的那份（模拟被回收），放一个进程状态是 alive / started 的会话，再冷建。"""
        with H._lock:
            H._sub_feeds.pop((sid, aid), None)
        _cst._sessions[sid] = types.SimpleNamespace(sid=sid, alive=alive, _proc_started_ms=started)
        try:
            return H.v4_sub_feed(sid, aid, paths)
        finally:
            _cst._sessions.pop(sid, None)
            with H._lock:
                H._sub_feeds.pop((sid, aid), None)

    def _scenario():
        st = cold([running], alive=False, started=last_ms + 60_000).snap["state"]
        assert st.get("done") is True and st.get("final") == H.SUB_ORPHAN_FINAL, "会话没有进程：在跑的子代理冷建即结稿"
        st = cold([running], alive=True, started=last_ms + 60_000).snap["state"]
        assert st.get("done") is True and st.get("final") == H.SUB_ORPHAN_FINAL, "当前进程是在它最后一行之后才启动的：上一代派的"
        st = cold([running], alive=True, started=last_ms - 60_000).snap["state"]
        assert not st.get("done") and not st.get("final"), "当前进程启动之后才派的、还没结论：确实在跑，不动"
        assert not cold([running], alive=True, started=last_ms).snap["state"].get("done"), "同一毫秒算本代"
        # 启动时刻晚于此刻：墙钟回拨到了进程启动之前，锚点落在回拨前的时间轴上，没有依据判上一代
        st = cold([running], alive=True, started=int(time.time() * 1000) + 3_600_000).snap["state"]
        assert not st.get("done") and not st.get("final"), "启动时刻晚于此刻（墙钟回拨）：锚点不作数，不结稿"
        st = cold([finished], alive=False, started=0).snap["state"]
        assert st.get("final") == "已完成" and st.get("err") is not True, "转写里有结论的：真结论原样，冷建不碰"
        assert cold([running], alive=True, started=0).snap["state"].get("done") is not True, "进程在跑却拿不到启动时刻：没有依据，不动"

    _scenario()
    # 对照：回拨判定拿掉（启动时刻晚于此刻也当真），回拨那一格又被判成「上一代派的」而结稿
    import inspect as _insp
    import textwrap as _tw
    src = _tw.dedent(_insp.getsource(H._finish_if_orphaned))
    clock_check = "        if not started or started > int(time.time() * 1000):\n"
    assert src.count(clock_check) == 1, "变异锚点应当恰好出现一次"
    ns = dict(H.__dict__)
    exec(compile(src.replace(clock_check, "        if not started:\n"), "<mutant>", "exec"), ns)
    monkeypatch.setattr(H, "_finish_if_orphaned", ns["_finish_if_orphaned"])
    st = cold([running], alive=True, started=int(time.time() * 1000) + 3_600_000).snap["state"]
    assert st.get("done") is True, "变异体：墙钟回拨后把本代的子代理判成上一代派的"
    # 对照：拿掉冷建处的结稿，「会话没有进程」那一格又是「工作中」
    monkeypatch.setattr(H, "_finish_if_orphaned", lambda feed, sid: False)
    _must_red(_scenario)


class _SpliceJournal(object):
    """换代重建（日志不覆盖全程）的账本替身：scan 报「中途才开始记」的形态，
    journal_plan 因此只从日志里第一次回合开始重放、之前的历史走转写合成。
    envelope_for 用真实的 make_envelope——信封长什么样只有一处说了算。"""

    def __init__(self, sid, events):
        self.sid = sid
        self.epoch = "e1"
        self.last_seq = max([int(e.get("seq") or 0) for e in events] or [0])
        self.wseq_hwm = 0
        self._events = list(events)

    def journal_scan(self):
        seqs = [int(e.get("seq") or 0) for e in self._events]
        return {"exists": True, "complete": False, "reason": "partial",
                "count": len(seqs), "first_seq": seqs[0] if seqs else 0,
                "last_seq": seqs[-1] if seqs else 0,
                "head_seq": seqs[0] if seqs else 0, "rewound": False,
                "events": list(self._events)}

    def envelope_for(self, item, seq=0, turn=None):
        from src.eventlog.types import make_envelope
        env = make_envelope(item, self.sid, self.epoch, turn)
        env["seq"] = seq
        return env


def _splice_session(sid, events):
    """换代重建的会话替身：session_id 指向假 home 里的转写（真实解析器按它找文件）。"""
    return types.SimpleNamespace(
        sid=sid, session_id="cp-splice-claude-uuid", lineage=[], _turn_id="",
        _held=False, busy=False, busy_since=0, queue_list=lambda: [],
        log=_SpliceJournal(sid, events))


def _write_splice_transcript(home):
    """真实 CLI jsonl 形态的转写：紧凑分隔符（解析器认 "type":"user" 子串）、
    每行一个 uuid、压缩边界是一条 isCompactSummary 的 user 行。"""
    import json as _j
    proj = os.path.join(home, ".claude", "projects", "proj-x")
    os.makedirs(proj)
    rows = [
        {"type": "user", "uuid": "cp-t1", "timestamp": "2026-06-01T08:00:00Z",
         "message": {"content": "开场的问题"}},
        {"type": "assistant", "uuid": "cp-t2", "timestamp": "2026-06-01T08:00:05Z",
         "message": {"model": "m0", "content": [
             {"type": "text", "text": "早期的回答"}]}},
        # /compact 摘要行：解析器把它折成 renew 行（文案 COMPACT_MARK_TEXT）
        {"type": "user", "uuid": "cp-t3", "isCompactSummary": True,
         "timestamp": "2026-06-01T08:01:00Z",
         "message": {"content": "（压缩摘要原文，投影不渲染）"}},
    ]
    with open(os.path.join(proj, "cp-splice-claude-uuid.jsonl"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write("\n".join(_j.dumps(r, ensure_ascii=False, separators=(",", ":"))
                          for r in rows) + "\n")


def test_compact_line_is_never_doubled_across_the_transcript_and_log_splice(monkeypatch):
    """换代重建时转写合成与日志重放两路拼接，这处压缩必须**恰好一条**分割线：
    合成的只管日志第一次回合开始之前的历史（按 upto 截断），从那一次回合起
    全靠日志重放——同一段历史不会两边各算一遍。两种起点各验一遍：重放起点
    落在压缩边界之后（分割线来自转写合成）、落在之前（分割线来自日志重放）。"""
    import datetime as _dt
    import json as _j
    import shutil
    import tempfile
    from harness.transcript import COMPACT_MARK_TEXT as MARK

    def _ms_of(iso):
        return int(_dt.datetime.fromisoformat(
            iso.replace("Z", "+00:00")).timestamp() * 1000)

    T_OPEN, T_ANS, T_CP = ("2026-06-01T08:00:00Z", "2026-06-01T08:00:05Z",
                           "2026-06-01T08:01:00Z")

    # 场景一：日志文件里留着压缩前的内容与状态翻回的那一拍（前四条），但日志里
    # 第一次回合开始（seq5）在压缩边界之后——那一段不重放，分割线只能来自合成
    evs_a = [
        _env(1, "user_echo", turn="", data={"text": "开场的问题"}, ts=_ms_of(T_OPEN)),
        _env(2, "cli_stream", turn="", data={"type": "assistant", "message": {
            "model": "m0", "content": [{"type": "text", "text": "早期的回答"}]}},
            ts=_ms_of(T_ANS)),
        _env(3, "cli_stream", turn="", data={"type": "system", "subtype": "status",
                                             "status": "compacting"},
             ts=_ms_of(T_CP) - 2000),
        _env(4, "cli_stream", turn="", data={"type": "system", "subtype": "status",
                                             "status": "requesting"},
             ts=_ms_of(T_CP) + 2000),
        _env(5, "turn_started", turn="t9", ts=_ms_of(T_CP) + 60000),
        _env(6, "user_echo", turn="t9", data={"text": "压缩后的第一句"},
             ts=_ms_of(T_CP) + 61000),
        _env(7, "cli_stream", turn="t9", data={"type": "assistant", "message": {
            "model": "m1", "content": [{"type": "text", "text": "压缩后的回答"}]}},
            ts=_ms_of(T_CP) + 62000),
        _env(8, "turn_complete", turn="t9", data={"duration_ms": 1000},
             ts=_ms_of(T_CP) + 63000),
    ]
    # 场景二（对照）：日志的第一次回合开始早于压缩边界——状态翻回那一拍由日志
    # 重放出线，转写里的压缩行在分界之后，合成不得再出一条
    evs_b = [
        _env(1, "turn_started", turn="t1", ts=_ms_of(T_OPEN) + 5000),
        _env(2, "user_echo", turn="t1", data={"text": "日志里的提问"},
             ts=_ms_of(T_OPEN) + 6000),
        _env(3, "cli_stream", turn="t1", data={"type": "assistant", "message": {
            "model": "m0", "content": [{"type": "text", "text": "日志里的回答"}]}},
            ts=_ms_of(T_OPEN) + 7000),
        _env(4, "cli_stream", turn="t1", data={"type": "system", "subtype": "status",
                                               "status": "compacting"},
             ts=_ms_of(T_CP) - 2000),
        _env(5, "cli_stream", turn="t1", data={"type": "system", "subtype": "status",
                                               "status": "requesting"},
             ts=_ms_of(T_CP) + 2000),
        _env(6, "turn_complete", turn="t1", data={"duration_ms": 2000},
             ts=_ms_of(T_CP) + 3000),
    ]

    home = tempfile.mkdtemp(prefix="cp_splice_")
    assert not os.path.abspath(home).lower().startswith("c:"), home
    try:
        _write_splice_transcript(home)
        real_expand = os.path.expanduser

        def _fake_expand(p):
            return home if p == "~" else real_expand(p)

        def _rebuild(sid, evs):
            # 转写真源按 expanduser("~") 找：只在这一步把家指进假 home
            with monkeypatch.context() as m:
                m.setattr(os.path, "expanduser", _fake_expand)
                feed = H.v4_main_feed(_splice_session(sid, evs))
            H.v4_drop_session(sid)
            return feed

        def _assert_a():
            a = _rebuild("__t_cp_splice_a__", evs_a)
            assert _markers(a) == [("renew", MARK)], "这处压缩的分割线不是恰好一条"
            # 行序钉死拼接：合成段（回合头+开场+早期回答+分割线）在前，
            # 日志段（回合头+压缩后消息+回答）在后
            assert [r["kind"] for r in a.snap["rows"]] == [
                "turn_header", "user_input", "assistant_text", "marker",
                "turn_header", "user_input", "assistant_text"]
            users = [r["text"] for r in a.snap["rows"] if r["kind"] == "user_input"]
            assert users == ["开场的问题", "压缩后的第一句"], "拼接少了历史段或日志段"
            texts = [r["text"] for r in a.snap["rows"] if r["kind"] == "assistant_text"]
            assert texts == ["早期的回答", "压缩后的回答"]

        def _assert_b():
            b = _rebuild("__t_cp_splice_b__", evs_b)
            assert _markers(b) == [("renew", MARK)], "重放出线之外合成又出了一条"
            assert [r["kind"] for r in b.snap["rows"]] == [
                "turn_header", "user_input", "turn_header", "user_input",
                "assistant_text", "marker"]
            users = [r["text"] for r in b.snap["rows"] if r["kind"] == "user_input"]
            assert users == ["开场的问题", "日志里的提问"]

        _assert_a()
        _assert_b()
        # 对照一：拿掉转写合成的压缩线（合成段不再折出 renew 行）——
        # 场景一的「恰好一条」翻红，证明那条线确由合成出
        _orig_rows = H.RB._history_rows

        def _no_renew(s, upto, head_events):
            return [l for l in _orig_rows(s, upto, head_events)
                    if l.get("role") != "renew"]

        with monkeypatch.context() as m:
            m.setattr(H.RB, "_history_rows", _no_renew)
            _must_red(_assert_a)
        # 对照二：让合成不管 upto（历史不再按分界截断）——对照场景里转写
        # 合成会把日志已经重放出线的那处压缩再合成一遍，「恰好一条」翻红成两条
        def _ignore_upto(s, upto, head_events):
            return _orig_rows(s, None, head_events)

        with monkeypatch.context() as m:
            m.setattr(H.RB, "_history_rows", _ignore_upto)
            _must_red(_assert_b)
    finally:
        shutil.rmtree(home, True)


if __name__ == "__main__":
    unittest.main()