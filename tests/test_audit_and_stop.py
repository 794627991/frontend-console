# -*- coding: utf-8 -*-
"""v4.0.2/v4.0.3 用户报告的问题守护测试。

## 停止子代理后胶囊仍显示运行
用户原话：「子代理已经停了，但是胶囊中还显示子代理运行」。根因=停止
通知 `<status>stopped</status>` **不带 tool-use-id**（只有 `<task-id>`
=agentId），`_emit_task_mirror` 在 `if not tid: return` 处直接丢弃 →
投影里的 SUB 行永远 running → 胶囊假运行。

本文件原先还守着另两个问题（测试用途脚本不计审计行数、事中闸与结算同口径）
——那两套是回合结算审计，2026-12-07 随三角色整套退役（用户令：换成 Agent
Teams），对应用例一并删除。文件名沿用（别的测试与文档按它找到这里）。
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class TestStoppedSubagentCloses(unittest.TestCase):
    """问题3：停止子代理必须把投影行翻终态，胶囊不再假运行。"""

    def setUp(self):
        import src.eventlog.store as _S
        from src.harness import v4feed as F
        self._F = F
        self._tmp = tempfile.mkdtemp(prefix="wseq_stop_")
        self._oS = _S._WSEQ_DIR
        self._oB = F.V4Feed._boot_path
        self._oBoot = F.V4Feed._boot
        _S._WSEQ_DIR = self._tmp
        F.V4Feed._boot_path = staticmethod(
            lambda: os.path.join(self._tmp, "BOOT"))
        F.V4Feed._boot = None
        F.V4Feed._hwm.clear()
        F.V4Feed._hwm_floor = 0

    def tearDown(self):
        import src.eventlog.store as _S
        _S._WSEQ_DIR = self._oS
        self._F.V4Feed._boot_path = self._oB
        self._F.V4Feed._boot = self._oBoot

    def _subs(self, f):
        return [r for r in f.snap["rows"] if r.get("kind") == "subagent"]

    def test_stopped_notification_closes_sub_row(self):
        """停止通知（无 tool-use-id，只带 aid）→ SUB 行必须离开 running。"""
        f = self._F.V4Feed(epoch="STOP1")
        f.ingest({"type": "subagent_started", "tid": "call_abc",
                  "agent_type": "reviewer", "desc": "审计任务",
                  "aid": "a17324c0725555d99"})
        before = self._subs(f)
        self.assertEqual(len(before), 1)
        self.assertEqual(before[0]["status"], "running")
        # 停止：tid 是 agentId（session 侧反查失败时的兜底形态）
        f.ingest({"type": "subagent_result", "tid": "a17324c0725555d99",
                  "ok": False, "stopped": True, "brief": "",
                  "task_id": "a17324c0725555d99",
                  "aid": "a17324c0725555d99"})
        after = self._subs(f)
        self.assertEqual(len(after), 1, "不得新建第二行")
        self.assertNotEqual(after[0]["status"], "running",
                            "**胶囊假运行回归**：SUB 行仍是 running")
        # 停止 ≠ 失败（用户语义：自己停的，不该红叉）；也 ≠ success
        # （v4.0.4：success 会被摘要/统计读成「有交付结论」）——用词表里
        # 已有的 cancelled 表达「被主动停」。
        self.assertEqual(after[0]["status"], "cancelled")
        self.assertTrue(after[0].get("stopped"), "缺 stopped 标记")
        # 空 brief 不得抹掉已有标题
        self.assertEqual(after[0]["summary"], "审计任务",
                         "brief 空时覆盖了 summary（行卡标题被抹）")

    def test_mirror_keeps_task_notification_without_tid(self):
        """session 侧不得丢弃缺 tool-use-id 的 task_notification。"""
        src = open(os.path.join(ROOT, "src/harness/session.py"),
                   encoding="utf-8").read()
        i = src.index('tid = str(o.get("tool_use_id") or "")')
        seg = src[i:i + 700]
        self.assertNotIn("if not tid:\n            return",
                         seg,
                         "缺 tid 仍直接丢弃 → 停止通知进不了投影")
        self.assertIn("task_notification", seg)
        self.assertIn("aid_to_tid", seg)

    def test_aid_to_tid_reverse_lookup(self):
        """agentId → tid 反查可用（停止通知的 key 桥）。"""
        from src.harness.subagent_readmodel import SubagentReadModel
        m = SubagentReadModel("probe", projects_root=tempfile.mkdtemp())
        m._proj = {"tidMap": {"call_1": "aidA", "call_2": "aidB"},
                   "agents": {"aidB": {"tids": ["call_2"]}}}
        self.assertEqual(m.aid_to_tid("aidA"), "call_1")
        self.assertEqual(m.aid_to_tid("aidB"), "call_2")
        self.assertEqual(m.aid_to_tid("none"), "")
        self.assertEqual(m.aid_to_tid(""), "")

    def test_frontend_badge_has_stopped(self):
        """前端徽章必须有「已停止」态（不是红叉也不是绿勾）。"""
        src = open(os.path.join(ROOT, "web/js/harness/tools.js"),
                   encoding="utf-8").read()
        self.assertIn("stopped:", src, "statusBadge 缺 stopped 映射")
        self.assertIn("已停止", src)

    def test_frontend_terminal_frame_uses_single_lookup(self):
        """终态帧收口不得只直查 agents[tid]（Sync 后键是 agentId）。"""
        src = open(os.path.join(ROOT, "web/js/harness/flow/agentfile.js"),
                   encoding="utf-8-sig").read()
        i = src.index("export function closeAgent(f, env) {")
        seg = src[i:i + 700]
        self.assertIn("env.byAid(f.aid)", seg, "缺按代理号找档案的那一条")
        # 真身从终态帧带来的代理号上取（合法的才认）：拿到就记进档案与键桥
        self.assertIn("AID.test(f.aid)", seg, "缺代理号直配")

    def test_stopped_without_brief_still_flips_tool_row(self):
        """v4.0.6（复审实锤）：停止通知通常不带 summary——tool 行也必须翻。

        原门控 `if (_brief and ...)` 让无 summary 的停止通知跳过 tool 行回填，
        Task 工具行永停 running → F5/切回重建后行卡又变绿「完成」。
        """
        f = self._F.V4Feed(epoch="STOP2")
        f.ingest({"type": "turn_started"})
        f.ingest({"type": "cli_stream", "data": {
            "type": "assistant", "message": {"model": "m", "content": [
                {"type": "tool_use", "id": "call_x", "name": "Task",
                 "input": {"description": "干活"}}]}}})
        f.ingest({"type": "subagent_started", "tid": "call_x",
                  "agent_type": "reviewer", "desc": "干活", "aid": "aid_x"})
        f.ingest({"type": "subagent_result", "tid": "call_x", "ok": False,
                  "stopped": True, "brief": "", "aid": "aid_x",
                  "task_id": "aid_x"})
        tool = [r for r in f.snap["rows"] if r.get("kind") == "tool_call"
                and r.get("tid") == "call_x"]
        self.assertTrue(tool, "tool 行丢了")
        self.assertEqual(tool[0]["status"], "cancelled",
                         "无 brief 的停止通知未翻 tool 行（重建后画成完成）")
        self.assertIn("已停止", str(tool[0].get("output") or ""))

    def test_empty_tid_stop_flips_authoritative_tool_row(self):
        """v4.0.6（复审实锤）：空 tid 的停止通知也必须翻权威 Task tool 行。

        停止通知不带 tool-use-id → session 反查可能落空（冷启动窗口）→ tid
        为空。原实现 `_flip_tool = (_stopped and tid)` 直接跳过 tool 行，
        SUB 行翻了 cancelled 但 tool 行永停 running → F5/切回又是假运行。
        """
        f = self._F.V4Feed(epoch="STOP3")
        f.ingest({"type": "turn_started"})
        f.ingest({"type": "cli_stream", "data": {
            "type": "assistant", "message": {"model": "m", "content": [
                {"type": "tool_use", "id": "call_y", "name": "Task",
                 "input": {"description": "干活"}}]}}})
        f.ingest({"type": "subagent_started", "tid": "call_y",
                  "agent_type": "reviewer", "desc": "干活", "aid": "aid_y"})
        # 空 tid + 只带 aid（真实停止通知形态）
        f.ingest({"type": "subagent_result", "tid": "", "ok": False,
                  "stopped": True, "brief": "", "aid": "aid_y",
                  "task_id": "aid_y"})
        tool = [r for r in f.snap["rows"] if r.get("kind") == "tool_call"
                and r.get("tid") == "call_y"]
        self.assertTrue(tool, "tool 行丢了")
        self.assertEqual(tool[0]["status"], "cancelled",
                         "空 tid 的停止通知没翻权威 tool 行（重建后假运行）")
        # SUB 行同翻
        subs = [r for r in f.snap["rows"] if r.get("kind") == "subagent"]
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0]["status"], "cancelled")
        # pending 残留已清
        self.assertNotIn("call_y", f._pending_agents,
                         "空 tid 路径没清 _pending_agents（跨会话累积）")

    # （test_no_tid_stop_branch_is_reachable 已删——a138 退役 sse.js 后成
    #  空壳；无 tid 停止收口的行为由本类上方的 feed 级测试覆盖）

    def test_cold_sync_keeps_stopped(self):
        """v4.0.6：Sync 不得抹掉本地已停止事实（后端未 flush 时仍报 running）。"""
        src = open(os.path.join(ROOT, "web/js/harness/registry.js"),
                   encoding="utf-8").read()
        # 必须有「本地 stopped 优先保留」的显式分支
        self.assertIn("_lv.stopped", src,
                      "Sync 未保留本地 stopped → 每轮 Sync 抹成运行中/完成")
        self.assertIn("loc.stopped = true", src)

    def test_v4_sub_row_terminal_passes_stopped(self):
        """v4.0.5/v4.0.6：SUB 行终态行卡收口与子窗格收口都要传 stopped。"""
        src = open(os.path.join(ROOT, "web/js/harness/flow/agentfile.js"),
                   encoding="utf-8-sig").read()
        i = src.index("export function finalAgents(deltas) {")
        seg = src[i:i + 600]
        self.assertIn("stopped: !!row.stopped || row.status === 'cancelled'", seg,
                      "子代理行的终态未带 stopped、未认 cancelled 状态")
        # 子窗格收口（复审实锤的第二处漏传）：会话页把它原样交给窗格
        main = open(os.path.join(ROOT, "web/js/harness/v4main.js"),
                    encoding="utf-8-sig").read()
        self.assertIn("v4SubNotify(f.aid, f.err, f.summary, f.stopped);", main,
                      "子窗格终态未传 stopped → 窗格头把被叫停的写成完成")


    def test_v4_compaction_ticker(self):
        """用户实锤「压缩不读秒，一直 0s」：会话流里压缩中的提示行必须有人起秒表。

        提示行（flow/timeline.jsx 的 CompactRow）经 useNow 每秒取一次此刻；不在压缩态了这一行
        就不画，卸载即清定时器（否则定时器泄漏、每秒白重画）。压缩开始 / 结束由宿主报给
        展示模型仓库，提示行才知道出不出现。
        """
        timeline = open(os.path.join(ROOT, "web/js/harness/flow/timeline.jsx"),
                        encoding="utf-8-sig").read()
        i = timeline.index("function CompactRow({ compact }) {")
        seg = timeline[i:i + 700]
        self.assertIn("const now = useNow(true, signal);", seg,
                      "压缩提示行没起秒表 → 秒数冻在 0")
        bits = open(os.path.join(ROOT, "web/js/harness/flow/bits.jsx"),
                    encoding="utf-8-sig").read()
        j = bits.index("export function useNow(active, signal) {")
        seg2 = bits[j:bits.index("\n}\n", j)]
        self.assertIn("interval(() => setNow(Date.now()), 1000, signal)", seg2)
        self.assertIn("return () => clearInterval(id);", seg2,
                      "卸载未清定时器 → 泄漏")
        host = open(os.path.join(ROOT, "web/js/harness/flow/convhost.js"),
                    encoding="utf-8-sig").read()
        self.assertIn("model.setCompact(!!active, _HG.compactT0, _HG.compactUsed);", host,
                      "宿主没把压缩状态报给视图 → 提示行不出、也不撤")
        # 旧消息流那边清定时器必须置 null：主清点在 relay._hgCompactionEnd
        for rel, anchor in (("web/js/harness/relay.js", "function _hgCompactionEnd()"),):
            s2 = open(os.path.join(ROOT, rel), encoding="utf-8").read()
            j = s2.index(anchor)
            self.assertIn("_HG.compactTimer = null", s2[j:j + 900],
                          rel + " 清定时器未置 null → v4 秒表判定失效")

    def test_run_chains_picks_latest_not_first(self):
        """a122：胶囊假运行——同链幽灵档先被遍历到会占住 cid。

        实测实体：live 残留档（键=tool_use_id、done:false、doneAt:0）与权威
        档（done:true/interrupted）共链，旧实现 `if (seen.has(cid)) continue`
        先到先占 → 胶囊恒「子代理执行中」。判据必须按「最近事件时刻」
        （doneAt||t0）取最大者定运行态。
        """
        src = open(os.path.join(ROOT, "web/js/harness/panel.js"),
                   encoding="utf-8").read()
        i = src.index("function _hgRunChains()")
        seg = src[i:src.index("function _hgPeerLines()")]
        self.assertNotIn("if (seen.has(cid)) continue", seg,
                         "仍是先到先占判据 → 幽灵档可占住 cid")
        # 判据必须含 sendAt：生产续派是就地复活原档（不改 t0，只写 sendAt），
        # 只取 max(doneAt,t0) 会把刚复活的链判成上一轮已结束（审计实锤）
        self.assertIn("a.sendAt", seg,
                      "未计入 sendAt → 续派复活后被误判为已结束")
        self.assertIn("doneAt", seg, "未按最近事件时刻定运行态")
        self.assertIn("best", seg)
        self.assertIn("at === prev.at", seg,
                      "平局未做 done 优先（终态档 doneAt 可为 0）")
        # 前提事实防漂移：有原档的复活只写 sendAt，绝不动 t0
        af = open(os.path.join(ROOT, "web/js/harness/flow/agentfile.js"),
                  encoding="utf-8-sig").read()
        k = af.index("a.done = false; a.doneAt = 0; a.err = false;")
        revived = af[k:af.index("} else {", k)]
        self.assertIn("a.sendAt = now;", revived, "复活未写 sendAt → 轮次栅栏失效")
        self.assertNotIn("a.t0 =", revived, "复活改了 t0 → 判据前提失效")
        # Sync 侧同口径清理幽灵档（否则目录/计数仍见假运行条目）
        reg = open(os.path.join(ROOT, "web/js/harness/registry.js"),
                   encoding="utf-8").read()
        self.assertIn("b.done && b.k !== k", reg,
                      "Sync 未清理同链幽灵档 → 目录/胶囊仍假运行")
        self.assertIn("a.sendAt", reg, "Sync 清理判据漏 sendAt")

    def test_v4_close_resets_compaction(self):
        """a122（审计）：v4 不连旧流，压缩结束事件丢失时无人收口。

        必须在 v4Close 直接复位三字段——且**不能**调 _hgCompactionEnd
        （它会置 compactResume，压缩未结束就置 = 回原会话误 reopen）。
        """
        src = open(os.path.join(ROOT, "web/js/harness/v4main.js"),
                   encoding="utf-8").read()
        i = src.index("function v4Close()")
        seg = src[i:i + 900]
        self.assertIn("_HG.compacting = false", seg)
        self.assertIn("_HG.compactSid = null", seg)
        self.assertIn("compactTimer = null", seg)
        self.assertNotIn("_hgCompactionEnd()", seg,
                         "误用 _hgCompactionEnd → 置 compactResume 致误 reopen")


if __name__ == "__main__":
    unittest.main(verbosity=2)
