# -*- coding: utf-8 -*-
"""子代理读模型（subagent_readmodel）的缓存签名回归：liveness 变化必须触发重算。

用户实锤「已停止的子代理仍被算进胶囊『子代理执行中』、点胶囊还打开它」：
停止（强杀 CLI）或进程异常退出时主 jsonl 与子转写常不再新增行，但子转写
mtime 常落在近 120s 的新鲜窗内；缓存签名必须含 liveness + 秒数，新鲜豁免
也要限本代。用例覆盖：进程死（文件不变）、新鲜窗内进程死、静默跨阈值、
前代新鲜不被新进程复活、busy 翻假、超长交付行尾探、queue-operation 形态的
完成通知。
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class _Proc(object):
    def __init__(self, alive):
        self.alive = alive

    def poll(self):
        return None if self.alive else 1


class _Sess(object):
    lineage = []
    busy = True

    def __init__(self, sid, alive, started_ms):
        self.session_id = sid
        self._proc = _Proc(alive)
        self._proc_started_ms = started_ms


def _write_jsonl(path, lines):
    with open(path, "w", encoding="utf-8") as f:
        for x in lines:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")


class TestRefreshLiveness(unittest.TestCase):
    def setUp(self):
        self._la = None
        self.tmp = None
        self.addCleanup(self._cleanup)
        # 落盘只在工程内 .temp（用户令：测试不许落 C 盘）
        tmp_root = os.path.join(ROOT, ".temp")
        os.makedirs(tmp_root, exist_ok=True)
        self.tmp = tempfile.mkdtemp(prefix="readmodel_", dir=tmp_root)
        self.projects = os.path.join(self.tmp, "projects")
        os.makedirs(os.path.join(self.projects, "p1"))
        self.sid = "sess-liveness"
        now = int(time.time() * 1000)
        lines = [
            {"type": "assistant", "timestamp": now - 30000,
             "message": {"content": [{
                 "type": "tool_use", "id": "toolu_1", "name": "Task",
                 "input": {"description": "bg agent",
                           "subagent_type": "reviewer",
                           "run_in_background": True, "prompt": "go"}}]}},
            {"type": "user", "timestamp": now - 29000,
             "message": {"content": [{
                 "type": "tool_result", "tool_use_id": "toolu_1",
                 "is_error": False,
                 "content": "Task agentId: agentabc12345 (internal ID)"}]}},
        ]
        _write_jsonl(os.path.join(self.projects, "p1", self.sid + ".jsonl"),
                     lines)
        self.started_ms = now - 60000
        # 子转写候选里有一处会查 LOCALAPPDATA\Temp\claude：清掉免得读到宿主
        self._la = os.environ.pop("LOCALAPPDATA", None)
        from src.harness.subagent_readmodel import SubagentReadModel
        self.model = SubagentReadModel(self.sid, projects_root=self.projects)

    def _cleanup(self):
        # setUp 中途抛错 unittest 不跑 tearDown，但 addCleanup 必跑
        if self._la is not None:
            os.environ["LOCALAPPDATA"] = self._la
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def test_proc_dead_with_files_unchanged_recomputes(self):
        s_alive = _Sess(self.sid, True, self.started_ms)
        p1 = self.model.refresh(s_alive)
        a1 = p1["agents"].get("agentabc12345")
        self.assertIsNotNone(a1, "首个投影里没有这个子代理：%r" % (p1,))

        s_dead = _Sess(self.sid, False, self.started_ms)
        p2 = self.model.refresh(s_dead)
        a2 = p2["agents"].get("agentabc12345")
        self.assertIsNotNone(a2)
        self.assertEqual(a2.get("status"), "interrupted",
                         "进程死、文件没变：投影仍是旧状态 → 胶囊仍算它执行中")
        self.assertIs(a2.get("deadEvi"), True,
                      "进程死却没给确定性死证 deadEvi → 前端 30min 闸拦着不算结束")

    def test_fresh_child_proc_dead_recomputes_interrupted(self):
        # 停止时子转写常刚写过（mtime 在 120s 新鲜窗内）：进程死后重算必须判
        # interrupted+死证，不能因新鲜豁免继续 running
        sub = os.path.join(self.projects, "p1", self.sid, "subagents")
        os.makedirs(sub)
        with open(os.path.join(sub, "agent-agentabc12345.jsonl"), "w",
                  encoding="utf-8") as f:
            f.write(json.dumps({
                "type": "assistant", "agentId": "agentabc12345",
                "isSidechain": True,
                "timestamp": int(time.time() * 1000),
                "message": {"content": [{"type": "tool_use", "id": "t2",
                                          "name": "Bash",
                                          "input": {"command": "sleep"}}]}},
                ensure_ascii=False) + "\n")
        from src.harness.subagent_readmodel import SubagentReadModel
        m = SubagentReadModel(self.sid, projects_root=self.projects)
        p1 = m.refresh(_Sess(self.sid, True, self.started_ms))
        self.assertEqual(p1["agents"]["agentabc12345"].get("status"), "running")
        p2 = m.refresh(_Sess(self.sid, False, self.started_ms))
        a2 = p2["agents"]["agentabc12345"]
        self.assertEqual(a2.get("status"), "interrupted",
                         "子转写新鲜（120s 内）+ 进程死：仍判 running → 停止后胶囊仍算它执行中")
        self.assertIs(a2.get("deadEvi"), True,
                      "新鲜窗内进程死没给确定性死证 → 前端 30min 闸拦着不落定")

    def test_stale_threshold_crossing_recomputes_without_file_change(self):
        # 前代 bg 代理、子转写静默：文件不变，时间跨过 STALE_RUN_MS（10min）后
        # 重算必须判 interrupted——签名里的秒数项是这条跨越的唯一动力
        sub = os.path.join(self.projects, "p1", self.sid, "subagents")
        os.makedirs(sub)
        child = os.path.join(sub, "agent-agentabc12345.jsonl")
        now = int(time.time() * 1000)
        la = now - 7 * 60 * 1000
        t0 = now - 8 * 60 * 1000
        with open(child, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "type": "assistant", "agentId": "agentabc12345",
                "isSidechain": True, "timestamp": la,
                "message": {"content": [{"type": "tool_use", "id": "t2",
                                          "name": "Bash",
                                          "input": {"command": "sleep"}}]}},
                ensure_ascii=False) + "\n")
        tsec = la / 1000.0
        os.utime(child, (tsec, tsec))
        main_p = os.path.join(self.projects, "p1", self.sid + ".jsonl")
        # 派发时刻改成 8 分钟前（当前进程 5 分钟前启动 → 前代派发的 bg 代理）
        with open(main_p, encoding="utf-8") as f:
            lines = [json.loads(ln) for ln in f if ln.strip()]
        iso = lambda ms: time.strftime("%Y-%m-%dT%H:%M:%S",
                                       time.gmtime(ms / 1000.0)) + ".000Z"
        lines[0]["timestamp"] = iso(t0)
        # 不要回执（不回执行）：saw_receipt 会让前代且非本代派发的代理当场判残影（走不到静默阈值）
        sub_dir = os.path.join(self.projects, "p1", self.sid, "subagents")
        with open(os.path.join(sub_dir, "agent-agentabc12345.meta.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"toolUseId": "toolu_1"}, f)
        _write_jsonl(main_p, lines[:1])
        os.utime(main_p, (tsec, tsec))
        from src.harness.subagent_readmodel import SubagentReadModel
        import src.harness.subagent_readmodel as rmod
        m = SubagentReadModel(self.sid, projects_root=self.projects)
        # 当前进程启动晚于派发（前代派发的 bg 代理，不享本代豁免）
        s = _Sess(self.sid, True, now - 5 * 60 * 1000)
        p1 = m.refresh(s)
        self.assertEqual(p1["agents"]["agentabc12345"].get("status"), "running")
        real_time = rmod.time.time
        fake = type("T", (), {"time": staticmethod(lambda: real_time() + 240)})()
        with mock.patch.object(rmod, "time", fake):
            p2 = m.refresh(s)
        a2 = p2["agents"]["agentabc12345"]
        self.assertEqual(a2.get("status"), "interrupted",
                         "静默跨过 10min 阈值、文件没变：投影没重算 → 死代理永远 running")
        self.assertIs(a2.get("deadEvi"), True)

    def test_old_gen_fresh_not_revived_by_new_proc(self):
        # 停止后新进程起来（_proc_started_ms=此刻）：前代派发的旧子代理即使转写仍新鲜，
        # 也不得被 RUNNING 1/1b/2/3 翻回 running（需中断+死证）
        sub = os.path.join(self.projects, "p1", self.sid, "subagents")
        os.makedirs(sub)
        now = int(time.time() * 1000)
        # 派发时刻改到过去（前代），子转写 mtime 现在（新鲜窗内）
        main_p = os.path.join(self.projects, "p1", self.sid + ".jsonl")
        with open(main_p, encoding="utf-8") as f:
            lines = [json.loads(ln) for ln in f if ln.strip()]
        iso = lambda ms: time.strftime("%Y-%m-%dT%H:%M:%S",
                                       time.gmtime(ms / 1000.0)) + ".000Z"
        for obj in lines:
            obj["timestamp"] = iso(now - 90000)
        _write_jsonl(main_p, lines)
        with open(os.path.join(sub, "agent-agentabc12345.jsonl"), "w",
                  encoding="utf-8") as f:
            f.write(json.dumps({
                "type": "assistant", "agentId": "agentabc12345",
                "isSidechain": True, "timestamp": now,
                "message": {"content": [{"type": "tool_use", "id": "t2",
                                          "name": "Bash",
                                          "input": {"command": "sleep"}}]}},
                ensure_ascii=False) + "\n")
        from src.harness.subagent_readmodel import SubagentReadModel
        m = SubagentReadModel(self.sid, projects_root=self.projects)
        s_old = _Sess(self.sid, True, now - 120000)
        p1 = m.refresh(s_old)
        self.assertEqual(p1["agents"]["agentabc12345"].get("status"), "running")
        s_new = _Sess(self.sid, True, now)   # 停止后立即续发拉起的本代新进程
        p2 = m.refresh(s_new)
        a2 = p2["agents"]["agentabc12345"]
        self.assertEqual(a2.get("status"), "interrupted",
                         "前代子代理转写新鲜，被新一代进程翻回 running → 停止后胶囊又算它执行中")
        self.assertIs(a2.get("deadEvi"), True)

    def test_busy_flip_with_proc_alive_recomputes(self):
        # 进程活、文件不变，busy 由 True 翻 False：前台派发（无回执、无终态）
        # 按回合越界判死也必须重算，不能停在旧投影
        path = os.path.join(self.projects, "p1", self.sid + ".jsonl")
        with open(path, encoding="utf-8") as f:
            lines = [json.loads(ln) for ln in f if ln.strip()]
        lines = [obj for obj in lines if obj.get("type") != "user"]
        obj = lines[0]
        obj["message"]["content"][0]["input"]["run_in_background"] = False
        _write_jsonl(path, lines)
        sub = os.path.join(self.projects, "p1", self.sid, "subagents")
        os.makedirs(sub)
        with open(os.path.join(sub, "agent-agentabc12345.meta.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"toolUseId": "toolu_1"}, f)
        from src.harness.subagent_readmodel import SubagentReadModel
        m = SubagentReadModel(self.sid, projects_root=self.projects)
        s1 = _Sess(self.sid, True, self.started_ms)
        s1.busy = True
        p1 = m.refresh(s1)
        self.assertEqual(p1["agents"]["agentabc12345"].get("status"), "running")
        s1.busy = False
        p2 = m.refresh(s1)
        a2 = p2["agents"]["agentabc12345"]
        self.assertEqual(a2.get("status"), "interrupted",
                         "busy 翻假、文件名没变：投影没重算")
        self.assertIs(a2.get("deadEvi"), True)


    def test_long_final_line_handback_still_reaches_tail(self):
        # 交付行（SubagentHandback）单行几十 KB：尾窗起点落在这一行中间时，
        # 半截行解析失败被丢掉 → 逆序首条 assistant 丢了 → 尾探判不出终局。
        # 读尾行要退到本行行首整行读入。
        sub = os.path.join(self.projects, "p1", self.sid, "subagents")
        os.makedirs(sub)
        now = int(time.time() * 1000) - 30 * 60 * 1000   # 转写已静默：不走新鲜豁免
        big = "报" * 30000        # 中文 UTF-8 三字节：一行约 90KB，超过 64KB 尾窗
        lines = [
            {"type": "assistant", "agentId": "agentabc12345",
             "isSidechain": True, "timestamp": now - 1000,
             "message": {"content": [
                 {"type": "tool_use", "id": "hb1", "name": "SubagentHandback",
                  "input": {"message": big}}]}},
            {"type": "user", "agentId": "agentabc12345",
             "isSidechain": True, "timestamp": now,
             "message": {"content": [
                 {"type": "tool_result", "tool_use_id": "hb1",
                  "content": "ok"}]}},
        ]
        child = os.path.join(sub, "agent-agentabc12345.jsonl")
        with open(child, "w", encoding="utf-8") as f:
            for x in lines:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
        old = time.time() - 30 * 60     # 过了新鲜窗，才不会走 RUNNING 1/2 的豁免
        os.utime(child, (old, old))
        from src.harness.subagent_readmodel import SubagentReadModel
        m = SubagentReadModel(self.sid, projects_root=self.projects)
        p = m.refresh(_Sess(self.sid, True, self.started_ms))
        a = p["agents"].get("agentabc12345")
        self.assertIsNotNone(a)
        self.assertEqual(a.get("status"), "done",
                         "超长交付行被尾窗截断后丢了终局 → 完成的代理永远 running")

    def test_notify_in_queue_operation_enqueue_resolves_done(self):
        # 新版落盘形态：task-notification 落在 queue-operation(enqueue) 的 content，
        # 不是 type=user + origin.kind。同一代理接这条通知后必须落 done。
        path = os.path.join(self.projects, "p1", self.sid + ".jsonl")
        with open(path, encoding="utf-8") as f:
            lines = [json.loads(ln) for ln in f if ln.strip()]
        xml = ("<task-notification> <task-id>agentabc12345</task-id> "
               "<tool-use-id>toolu_1</tool-use-id> <status>completed</status> "
               "<summary>finished</summary> </task-notification>")
        lines.append({"type": "queue-operation", "operation": "enqueue",
                      "timestamp": int(time.time() * 1000), "content": xml})
        _write_jsonl(path, lines)
        from src.harness.subagent_readmodel import SubagentReadModel
        m = SubagentReadModel(self.sid, projects_root=self.projects)
        p = m.refresh(_Sess(self.sid, True, self.started_ms))
        a = p["agents"].get("agentabc12345")
        self.assertIsNotNone(a)
        self.assertEqual(a.get("status"), "done",
                         "queue-operation 形态的完成通知没被认 → 完成的代理永远 running")


if __name__ == "__main__":
    unittest.main(verbosity=2)
