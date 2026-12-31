# -*- coding: utf-8 -*-
"""子代理读模型（subagent_readmodel）的缓存签名回归：liveness 变化必须触发重算。

用户实锤「已停止的子代理仍被算进胶囊『子代理执行中』、点胶囊还打开它」：停止（强杀 CLI）
或进程异常退出时主 jsonl 与子转写常不再新增行；缓存签名必须含 liveness（进程在不在、
运行时在不在、回合忙闲、代锚点）。判定链不按转写停更 / 静默多久猜（用户实锤「明明没有
结束的子代理，判成了结束」）。用例覆盖：进程死（文件不变）、进程死时子转写刚写过、静默
再久也不判死、运行时被卸视同进程不在、前代派发不被新进程复活、busy 翻假、超长交付行
尾探、queue-operation 形态的完成通知；前代派发是确定性死证（不看回执、不看转写新旧）、
点停止后立即续发的三拍、墙钟回拨时这一代的代次锚点不作数。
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
    _zcode_runtime_gone = False
    _zcode_runtime_started_ms = 0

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

    def test_ack_receipt_without_bg_field_counts_as_background(self):
        """CLI 派发常不带 run_in_background 字段、只回 ACK 文本（Async agent launched
        successfully…）——与 subagent_projection._is_bg_dispatch 同口径按后台判，回执里的
        agentId 才走后台宽松提取，进尾探候选。"""
        from src.harness.subagent_readmodel import SubagentReadModel
        tmp2 = tempfile.mkdtemp(prefix="readmodel_ack_", dir=self.tmp)
        proj = os.path.join(tmp2, "projects")
        os.makedirs(os.path.join(proj, "p1"))
        now = int(time.time() * 1000)
        lines = [
            {"type": "assistant", "timestamp": now - 30000,
             "message": {"content": [{
                 "type": "tool_use", "id": "toolu_ack", "name": "Agent",
                 "input": {"description": "ack agent",
                           "subagent_type": "reviewer", "prompt": "go"}}]}},
            {"type": "user", "timestamp": now - 29000,
             "message": {"content": [{
                 "type": "tool_result", "tool_use_id": "toolu_ack",
                 "is_error": False,
                 "content": "Async agent launched successfully. (metadata)\n"
                            "agentId: ackabc12345 (internal ID)"}]}},
        ]
        _write_jsonl(os.path.join(proj, "p1", self.sid + ".jsonl"), lines)
        sub = os.path.join(proj, "p1", self.sid, "subagents")
        os.makedirs(sub)
        child = os.path.join(sub, "agent-ackabc12345.jsonl")
        _write_jsonl(child, [{"type": "assistant", "timestamp": now - 20000,
                              "message": {"content": [{"type": "text", "text": "done"}]}}])
        m = SubagentReadModel(self.sid, projects_root=proj)
        m.refresh(_Sess(self.sid, True, now - 60000))
        self.assertIn("ackabc12345", m._child, "ACK 回执的 agentId 要进尾探候选：%r" % (m._child,))

    def test_proc_dead_with_files_unchanged_recomputes(self):
        s_alive = _Sess(self.sid, True, self.started_ms)
        p1 = self.model.refresh(s_alive)
        a1 = p1["agents"].get("agentabc12345")
        self.assertIsNotNone(a1, "首个投影里没有这个子代理：%r" % (p1,))
        self.assertEqual(a1.get("status"), "running",
                         "前置状态不是 running：进程活着时就已经判死，下面的「进程死才重算」验不到东西")

        s_dead = _Sess(self.sid, False, self.started_ms)
        p2 = self.model.refresh(s_dead)
        a2 = p2["agents"].get("agentabc12345")
        self.assertIsNotNone(a2)
        self.assertEqual(a2.get("status"), "interrupted",
                         "进程死、文件没变：投影仍是旧状态 → 胶囊仍算它执行中")
        self.assertIs(a2.get("deadEvi"), True,
                      "进程死却没给确定性死证 deadEvi → 前端 30min 闸拦着不算结束")

    def test_fresh_child_proc_dead_recomputes_interrupted(self):
        # 停止时子转写常刚写过（尾是工具调用、没有终局）：进程死后重算必须判
        # interrupted+死证，不能因为转写刚写过就继续 running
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
                         "子转写刚写过 + 进程死：仍判 running → 停止后胶囊仍算它执行中")
        self.assertIs(a2.get("deadEvi"), True,
                      "进程死没给确定性死证 → 前端 30min 闸拦着不落定")

    def test_silence_is_not_a_death_sentence(self):
        """没有代次锚点的 bg 代理、子转写停更 7 分钟：进程活着、目录没给结论、子会话没落终局行，
        就按在跑画——静默跨过任何阈值都不重算成 interrupted（长思考、长工具的代理转写可以小时级
        不动）。同一份文件进程死了才判 interrupted+死证。"""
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
        # 派发时刻改成 8 分钟前
        with open(main_p, encoding="utf-8") as f:
            lines = [json.loads(ln) for ln in f if ln.strip()]
        iso = lambda ms: time.strftime("%Y-%m-%dT%H:%M:%S",
                                       time.gmtime(ms / 1000.0)) + ".000Z"
        lines[0]["timestamp"] = iso(t0)
        # 不要回执（只留派发那一行）：纯在途形态
        sub_dir = os.path.join(self.projects, "p1", self.sid, "subagents")
        with open(os.path.join(sub_dir, "agent-agentabc12345.meta.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"toolUseId": "toolu_1"}, f)
        _write_jsonl(main_p, lines[:1])
        os.utime(main_p, (tsec, tsec))
        from src.harness.subagent_readmodel import SubagentReadModel
        import src.harness.subagent_readmodel as rmod
        m = SubagentReadModel(self.sid, projects_root=self.projects)
        # 会话没有代次锚点：没有任何确定性依据，按在跑画
        s = _Sess(self.sid, True, 0)
        p1 = m.refresh(s)
        self.assertEqual(p1["agents"]["agentabc12345"].get("status"), "running")
        real_time = rmod.time.time
        fake = type("T", (), {"time": staticmethod(lambda: real_time() + 240)})()
        with mock.patch.object(rmod, "time", fake):
            p2 = m.refresh(s)
        a2 = p2["agents"]["agentabc12345"]
        self.assertEqual(a2.get("status"), "running",
                         "进程活着、只是转写静默就判死 → 长思考 / 长工具的代理被画成已结束")
        self.assertNotIn("deadEvi", a2)
        # 同一份文件进程死了：在飞的子代理同进程必死
        a3 = m.refresh(_Sess(self.sid, False, 0))["agents"]["agentabc12345"]
        self.assertEqual(a3.get("status"), "interrupted")
        self.assertIs(a3.get("deadEvi"), True)

    def test_runtime_unloaded_recomputes_as_if_the_process_died(self):
        """基座卸了这一条会话的运行时（进程还活着）：在飞的子代理同运行时必死，文件不变也要重算成
        interrupted+死证。续上之后运行时重建的时刻成了新一代的锚点，旧条目翻不回在跑。"""
        s = _Sess(self.sid, True, self.started_ms)
        p1 = self.model.refresh(s)
        self.assertEqual(p1["agents"]["agentabc12345"].get("status"), "running")
        s._zcode_runtime_gone = True
        a2 = self.model.refresh(s)["agents"]["agentabc12345"]
        self.assertEqual(a2.get("status"), "interrupted",
                         "运行时卸了、进程还活着：投影没重算 → 死掉的子代理画成在跑")
        self.assertIs(a2.get("deadEvi"), True)
        # 续上：新运行时建在这一拍
        s._zcode_runtime_gone = False
        s._zcode_runtime_started_ms = int(time.time() * 1000)
        a3 = self.model.refresh(s)["agents"]["agentabc12345"]
        self.assertEqual(a3.get("status"), "interrupted",
                         "续上之后旧运行时的子代理翻回在跑：%r" % (a3,))
        self.assertIs(a3.get("deadEvi"), True)
        # 对照：没有运行时重建时刻（旧会话对象）时同一拍按在跑画——上面的 interrupted 是锚点认的
        s._zcode_runtime_started_ms = 0
        a4 = self.model.refresh(s)["agents"]["agentabc12345"]
        self.assertEqual(a4.get("status"), "running", a4)

    def test_old_gen_fresh_not_revived_by_new_proc(self):
        # 停止后新进程起来（_proc_started_ms=此刻）：前代派发的旧子代理即使转写刚写过，
        # 也不得翻回 running（需 interrupted+死证）
        sub = os.path.join(self.projects, "p1", self.sid, "subagents")
        os.makedirs(sub)
        now = int(time.time() * 1000)
        # 派发时刻改到过去（前代），子转写 mtime 现在（刚写过）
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
                         "前代子代理转写刚写过，被新一代进程翻回 running → 停止后胶囊又算它执行中")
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
        now = int(time.time() * 1000) - 30 * 60 * 1000   # 转写已静默半小时：结论只认子会话自己落的终局行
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
        old = time.time() - 30 * 60     # 文件时刻同步摆到转写静默的那一刻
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


class _SessB(_Sess):
    """同 _Sess，回合忙不忙按实例给。"""

    def __init__(self, sid, alive, started_ms, busy=True):
        _Sess.__init__(self, sid, alive, started_ms)
        self.busy = busy


_PG_AID = "agentabc12345"


def _pg_build(root, bg, wrote_ago_ms, ack, now=None):
    """一个派发在 60 秒前的前台 / 后台子代理：没有回执时靠 meta 外链认出代理号；子转写
    最后一行是工具调用（没有终局），写在 wrote_ago_ms 之前，文件 mtime 同步摆到那一刻。
    返回 (读模型, sid, 派发时刻, projects 目录)。落盘只在 root 之下。"""
    from src.harness.subagent_readmodel import SubagentReadModel
    tmp = tempfile.mkdtemp(prefix="prevgen_", dir=root)
    projects = os.path.join(tmp, "projects")
    os.makedirs(os.path.join(projects, "p1"))
    sid = "sess-prevgen"
    now = int(now or time.time() * 1000)
    t0 = now - 60 * 1000
    inp = {"description": "agent", "subagent_type": "reviewer", "prompt": "go"}
    if bg:
        inp["run_in_background"] = True
    lines = [{"type": "assistant", "timestamp": t0, "message": {"content": [
        {"type": "tool_use", "id": "toolu_1", "name": "Task", "input": inp}]}}]
    sub_dir = os.path.join(projects, "p1", sid, "subagents")
    if ack:
        lines.append({"type": "user", "timestamp": t0 + 1000, "message": {"content": [
            {"type": "tool_result", "tool_use_id": "toolu_1", "is_error": False,
             "content": "Task agentId: %s (internal ID)" % _PG_AID}]}})
    else:
        os.makedirs(sub_dir, exist_ok=True)
        with open(os.path.join(sub_dir, "agent-%s.meta.json" % _PG_AID), "w",
                  encoding="utf-8") as f:
            json.dump({"toolUseId": "toolu_1"}, f)
    _write_jsonl(os.path.join(projects, "p1", sid + ".jsonl"), lines)
    os.makedirs(sub_dir, exist_ok=True)
    child = os.path.join(sub_dir, "agent-%s.jsonl" % _PG_AID)
    wrote = now - wrote_ago_ms
    _write_jsonl(child, [{
        "type": "assistant", "agentId": _PG_AID, "isSidechain": True,
        "timestamp": wrote,
        "message": {"content": [{"type": "tool_use", "id": "t2", "name": "Bash",
                                 "input": {"command": "sleep"}}]}}])
    sec = wrote / 1000.0
    os.utime(child, (sec, sec))
    model = SubagentReadModel(sid, projects_root=projects)
    return model, sid, t0, projects


class _TempCase(unittest.TestCase):
    def setUp(self):
        self._la = None
        self.root = os.path.join(ROOT, ".temp")
        os.makedirs(self.root, exist_ok=True)     # 落盘只在工程内 .temp
        self.tmp = tempfile.mkdtemp(prefix="readmodel_", dir=self.root)
        self.addCleanup(self._cleanup)
        self._la = os.environ.pop("LOCALAPPDATA", None)   # 子转写候选会查 LOCALAPPDATA\Temp\claude

    def _cleanup(self):
        if self._la is not None:
            os.environ["LOCALAPPDATA"] = self._la
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestPrevGenForeground(_TempCase):
    """前一个进程时代派出的子代理是确定性死证：它随派它的那个进程死了，这个进程里没人把它
    起回来。用户实锤「已停止的、明显执行失败的，也被计算了点击并且打开了」——前台子代理
    运行中点了停止，紧接着续发一句：新回合在跑的这段时间里进程活、回合忙、又没有它的
    tool_result（前台子代理运行期间主链本就没有），转写也才刚写过，以前落进「派发
    在途」保持 running，胶囊把死掉的子代理算进执行中，直到新回合结束才自愈。"""

    def _status(self, model, alive, started_ms, busy=True, sid=None):
        p = model.refresh(_SessB(sid, alive, started_ms, busy))
        return p["agents"].get(_PG_AID) or {}

    def test_prev_gen_dispatch_is_dead_evidence_whatever_the_receipt_or_transcript(self):
        now = int(time.time() * 1000)
        # (名称, 后台, 转写多久前写过, 带 ACK 回执, 进程活, 进程启动相对派发(ms), 回合忙, 期望)
        cases = [
            ("前台·无回执·转写 10 秒前写过·进程在派发后 30 秒起·回合忙",
             False, 10000, False, True, 30000, True, "interrupted"),
            ("同上·回合空闲", False, 10000, False, True, 30000, False, "interrupted"),
            ("对照·进程在派发前 30 秒起（本代在途）", False, 10000, False, True, -30000, True, "running"),
            ("对照·转写 11 分钟前写过·进程在派发后 30 秒起：前代照样判死，不看转写新旧",
             False, 660000, False, True, 30000, True, "interrupted"),
            ("对照·转写 11 分钟前写过·本代在途·回合忙：静默再久也在跑",
             False, 660000, False, True, -30000, True, "running"),
            ("后台·无回执·前代·回合忙", True, 10000, False, True, 30000, True, "interrupted"),
            ("后台·带 ACK 回执·前代·回合忙", True, 10000, True, True, 30000, True, "interrupted"),
            ("对照·进程死（点停止那一拍）", False, 10000, False, False, 30000, True, "interrupted"),
        ]
        for name, bg, ago, ack, alive, off, busy, want in cases:
            model, sid, t0, _ = _pg_build(self.tmp, bg, ago, ack, now=now)
            a = self._status(model, alive, t0 + off, busy, sid)
            self.assertEqual(a.get("status"), want, "%s → %r" % (name, a))
            if want == "interrupted":
                # 死证必须带：前端的失联闸只认 deadEvi 当场落定，没有它刚死的代理在闸内一直算运行中
                self.assertIs(a.get("deadEvi"), True, "%s 没给确定性死证：%r" % (name, a))
            else:
                self.assertNotIn("deadEvi", a, "%s 不该带死证：%r" % (name, a))

    def test_stop_then_resend_three_beats_on_one_model(self):
        """用户实锤链：前台子代理运行中点停止，2 秒后续发——同一只读模型连续三拍。
        以前第二拍（新进程、新回合进行中）翻回 running，新回合结束才自愈。"""
        model, sid, t0, _ = _pg_build(self.tmp, False, 5000, False)
        a1 = self._status(model, False, t0 + 30000, True, sid)        # 点停止那一拍：进程死
        self.assertEqual(a1.get("status"), "interrupted", a1)
        a2 = self._status(model, True, t0 + 32000, True, sid)         # 新进程、新回合进行中
        self.assertEqual(a2.get("status"), "interrupted",
                         "新回合进行期间，随旧进程死掉的子代理又算运行中：%r" % (a2,))
        self.assertIs(a2.get("deadEvi"), True)
        a3 = self._status(model, True, t0 + 32000, False, sid)        # 新回合结束
        self.assertEqual(a3.get("status"), "interrupted", a3)

    def test_current_gen_in_flight_survives_a_visible_clock_rollback(self):
        """墙钟回拨：本代才写的派发带着比进程启动还早的时间戳，按时间戳看是前代——而前代
        是确定性死证。回拨看得出来（这一拍比读模型之前见过的时刻还早 1 秒以上）时，这一代
        的锚点不作数，在途的子代理照旧 running；下一代进程的锚点照常生效。

        对照：同一份文件、时间不回拨，第一拍就按前代判死——第二拍的 running 是回拨判定
        换来的，不是输入本身如此。"""
        import src.harness.subagent_readmodel as rmod
        real_now = int(time.time() * 1000)
        model, sid, t0, projects = _pg_build(self.tmp, False, 10000, False, now=real_now)
        started = t0 + 30000
        s = _SessB(sid, True, started, True)
        a1 = self._status(model, True, started, True, sid)
        self.assertEqual(a1.get("status"), "interrupted",
                         "对照前提：按时间戳这是前代派发，第一拍判死：%r" % (a1,))
        real_time = rmod.time.time
        rolled = type("T", (), {"time": staticmethod(lambda: real_time() - 20)})()
        with mock.patch.object(rmod, "time", rolled):
            a2 = model.refresh(s)["agents"].get(_PG_AID) or {}
            self.assertEqual(a2.get("status"), "running",
                             "墙钟回拨后本代在途的子代理被按前代判死：%r" % (a2,))
            self.assertNotIn("deadEvi", a2)
            # 下一代进程（回拨后的时间轴上启动，晚于派发）：锚点照常生效
            a3 = model.refresh(_SessB(sid, True, started + 5000, True))["agents"].get(_PG_AID) or {}
            self.assertEqual(a3.get("status"), "interrupted",
                             "回拨之后新起的那一代进程不判代次了：%r" % (a3,))
        # 没有回拨的同一份文件：从头到尾按前代判死
        plain, sid2, t0_2, _ = _pg_build(self.tmp, False, 10000, False, now=real_now)
        a4 = self._status(plain, True, t0_2 + 30000, True, sid2)
        self.assertEqual(a4.get("status"), "interrupted", a4)


class TestGenAnchor(_TempCase):
    """代次锚点交给投影之前先过一道墙钟回拨的判定；这里直接调它，把两条判据与「只作废那一代」钉住。"""

    def test_only_the_generation_that_saw_the_rollback_loses_its_anchor(self):
        from src.harness.subagent_readmodel import SubagentReadModel
        m = SubagentReadModel("s", projects_root=os.path.join(self.tmp, "none"))
        self.assertEqual(m._gen_anchor(1000, 0), 0, "没有锚点照旧给 0")
        self.assertEqual(m._gen_anchor(6000, 5000), 5000, "正常推进：锚点原样交出去")
        self.assertEqual(m._gen_anchor(6500, 5000), 5000)
        self.assertEqual(m._gen_anchor(4900, 5000), 0, "两次刷新之间回拨超过 1 秒：这一代作废")
        self.assertEqual(m._gen_anchor(5200, 5000), 0, "时间又走回启动之后：这一代仍是作废的")
        self.assertEqual(m._gen_anchor(5300, 5200), 5200, "下一代进程的锚点照常生效")
        self.assertEqual(m._gen_anchor(4200, 5200), 0, "下一代自己遇上回拨同样作废")
        late = SubagentReadModel("s", projects_root=os.path.join(self.tmp, "none"))
        self.assertEqual(late._gen_anchor(1000, 5000), 0, "进程的启动时刻晚于此刻（回拨到了启动之前）：作废")
        self.assertEqual(late._gen_anchor(6000, 5000), 0)
        self.assertEqual(late._gen_anchor(6100, 5500), 5500)


if __name__ == "__main__":
    unittest.main(verbosity=2)
