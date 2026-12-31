# -*- coding: utf-8 -*-
"""子代理读源换到 ZCode 会话库之后的接线：读模型（/agents 的投影）与 watcher（子窗格的过程行）。

造库与写消息的辅助来自 test_zcode_subagents。这里盯的是三件事：
  · 换过基座的会话：库里的派发、续派、完成通知、子会话终局进同一个投影，形状与前端契约一致
    （键是代理号、tidMap 把调用号归到代理号、interrupted 带 deadEvi）；
  · 归 CLI 管的旧会话一个字节都没变——还是只读转写 jsonl；
  · watcher 把子会话的过程物化成转写同构的行，经同一条 _push_file 建出子投影、续上新行。
读模型另向基座问子代理目录（在跑还是结束以它为准）：那一段的用例在 TestReadModelCatalog，
时钟是替身，盯的是什么时候去问、问回来的怎么用、问不到怎么办。
"""
import json
import logging
import os
import time

import pytest

from src.harness import consts, v4hub, zcode_launch_cfg as zl
from src.harness import subagent_readmodel as rm
from src.harness import subagent_watch as w
from src.harness import zcode_subagents as zs
from src.harness import zcode_subagent_catalog as zc
from src.harness.zcode_proto import ZcodeProtoError
from tests.test_zcode_subagents import (ACK, AID, AID2, CHILD, DISPATCH_INPUT, HANDBACK, SESS, SID, Db,
                                        _child_first_round, _dispatch, notification, text_part, tool_part)
from tests.test_zcode_subagent_catalog import _Client, end, ev, page, run

TID = "call_b847a2557e0c4d1f8c038df1"            # _dispatch 默认的调用号
SEND_TID = "call_1b090abdd68d448cb09aef3e"
UUID_OLD = "a17324c0725555d99c1a7b2c3"          # 旧会话的会话号形态（换基座之前 CLI 给的）
AID_OLD = "agentabc12345"
EVIL = "../evil"
OLD_SID = "hclaude000001"


class _Proc(object):
    def __init__(self, alive):
        self.alive = alive

    def poll(self):
        return None if self.alive else 1


class _Sess(object):
    """会话对象的替身：读模型与 watcher 只认这几个属性。"""

    def __init__(self, sid, session_id, alive=True, busy=False, started_ms=None, lineage=None, engine=None):
        self.sid, self.session_id = sid, session_id
        self.lineage = lineage or []
        self.alive, self.busy = alive, busy
        self._proc = _Proc(alive)
        self._proc_started_ms = started_ms
        if engine is not None:
            self.engine = engine

    def die(self):
        self.alive = False
        self._proc = _Proc(False)


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    """一套干净的现场：时间以现在为基点（代锚点的回拨判定看真实时钟），库在沙箱里，会话进程活着。"""
    now = int(time.time() * 1000)
    import tests.test_zcode_subagents as base
    monkeypatch.setattr(base, "T0", now - 30000)
    db = Db(tmp_path)
    db.wire(monkeypatch)
    s = _Sess(SID, SESS, alive=True, started_ms=now - 120000, engine="zcode")
    yield db, s, base
    try:
        db.con.close()
    except Exception:
        pass
    w._zsig.clear()
    w._offsets.clear()
    v4hub.v4_drop_session(SID)
    v4hub.v4_drop_session(OLD_SID)
    with v4hub._lock:                      # 订阅意向是进程级的表，不随会话出册：留到下一条就是串场
        v4hub._sub_wanted[:] = [k for k in v4hub._sub_wanted if k[0] not in (SID, OLD_SID)]
    with consts._sessions_lock:
        consts._sessions.pop(SID, None)
    zs.forget()
    rm._models.pop(SID, None)


def _finished(db):
    """子代理跑完：子会话首轮收尾，完成通知到了父会话（结论原文 SHADOW-1）。"""
    _child_first_round(db)
    db.turn(CHILD, "turn_1", "u1", started=db and _T0() + 1090, completed=_T0() + 2700, tokens=6181)
    db.touch(CHILD, _T0() + 2700)
    db.commit()
    at = _T0() + 40000
    db.msg("m_notify", SESS, "user", at, [text_part(notification(AID, TID, result="SHADOW-1"), at)],
           kind="background_notification", origin="agent_runtime", synthetic=True, vis="model-only")
    return at


def _T0():
    import tests.test_zcode_subagents as base
    return base.T0


def _no_claude_root():
    return os.path.join(str(zl.tool_root()), "no-claude-projects")


# ================================================================= 读模型（/agents 的投影）


class TestReadModel(object):

    def test_store_subagents_appear_with_agent_id_keys(self, env):
        db, s, base = env
        tid = _dispatch(db)
        at = _finished(db)
        m = rm.SubagentReadModel(SID, projects_root=_no_claude_root())
        proj = m.refresh(s)
        a = proj["agents"]
        assert set(a) == {AID}, "键是代理号，没有 pending:… 的临时键：%r" % (list(a),)
        e = a[AID]
        assert (e["agentId"], e["found"], e["type"], e["desc"], e["bg"]) == (
            AID, True, "probe-auditor", "Probe auditor identity check", True)
        assert (e["status"], e["rounds"], e["tids"], e["t0"]) == ("done", 1, [tid], base.T0 + 5000)
        assert (e["brief"], e["doneAt"]) == ("SHADOW-1", at), "完成事实带的是结论原文"
        assert (e["tokens"], e["toolN"]) == (6181, 0), "用量取子会话已经收尾的回合"
        assert proj["tidMap"] == {tid: AID}
        assert proj["rev"] == 3 == len(m._facts) + len(m._zfacts), "派发、启动确认、完成通知各一条事实"
        assert not e.get("lost") and not e.get("deadEvi")

    def test_running_background_subagent_stays_running_while_the_process_is_alive(self, env):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)             # 回了一轮话，但这一轮还没收尾（没有 turn_usage 行）
        e = rm.SubagentReadModel(SID).refresh(s)["agents"][AID]
        assert e["status"] == "running", "启动确认不是终态：回合没收尾就是在跑"

    def test_dead_process_turns_a_running_subagent_into_interrupted_with_dead_evidence(self, env):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        s.die()
        e = rm.SubagentReadModel(SID).refresh(s)["agents"][AID]
        assert (e["status"], e["lost"], e["deadEvi"]) == ("interrupted", True, True), \
            "进程没了子代理就停了；deadEvi 是给前端的确定性死证"

    def test_a_resume_flips_the_agent_back_to_running_and_counts_the_round(self, env):
        db, s, base = env
        tid = _dispatch(db)
        _finished(db)
        m = rm.SubagentReadModel(SID)
        assert m.refresh(s)["agents"][AID]["status"] == "done"
        at = base.T0 + 45000
        db.msg("m_send", SESS, "assistant", at, [tool_part(
            SEND_TID, "SendMessage", {"to": AID, "message": "again"}, "resumed", start=at, end=at + 60)],
            kind="assistant_response", completed=at + 100)
        db.msg("u2", CHILD, "user", at + 500, [text_part("again", 0)], kind="user_prompt")
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["rounds"], e["tids"]) == ("running", 2, [tid, SEND_TID])
        assert e["desc"] == "Probe auditor identity check", "续派不改名"
        assert (m.tid_to_aid(SEND_TID), m.aid_to_tid(AID)) == (AID, SEND_TID)
        assert m.aids_to_tids(AID) == [tid, SEND_TID] and m.tid_to_aid("nope") == ""

    def test_a_failed_launch_is_a_pending_entry_in_error(self, env):
        db, s, base = env
        tid = _dispatch(db, status="error", out=None, meta={}, err="no such model",
                        inp={"description": "坏模型", "prompt": "x", "subagent_type": "probe-badmodel"})
        proj = rm.SubagentReadModel(SID).refresh(s)
        key = "pending:" + tid
        assert list(proj["agents"]) == [key]
        e = proj["agents"][key]
        assert (e["found"], e["status"], e["agentId"]) == (False, "err", "")
        assert tid not in proj["tidMap"], "没有代理号的派发不进 tidMap"

    def test_a_foreground_agent_in_flight_is_a_pending_entry_until_it_settles(self, env):
        """没有目录的时候（进程不在、这版基座没有这个方法、请求失败）前台在跑的样子：块还没结算、库里
        没有身份，目录里是一条 pending:<调用号> 的条目——不替它编代理号。跑完结算了才认得到。有目录的时候
        身份由目录按调用号给出（TestReadModelCatalog）。"""
        db, s, base = env
        at = base.T0 + 5000
        db.msg("m_fg", SESS, "assistant", at, [tool_part("call_fg000000001", "Agent", DISPATCH_INPUT, None,
                                                          status="pending", pid="p_fg")],
               kind="assistant_response")
        s.busy = True
        proj = rm.SubagentReadModel(SID).refresh(s)
        key = "pending:call_fg000000001"
        assert list(proj["agents"]) == [key]
        e = proj["agents"][key]
        assert (e["agentId"], e["found"], e["status"]) == ("", False, "running"), "回合计时忙、没回执：在跑"
        assert "bg" not in e and proj["tidMap"] == {}
        db.settle("p_fg", at + 90000, HANDBACK, {"agentId": AID, "childSessionId": CHILD},
                  start=at, end=at + 90000)
        proj = rm.SubagentReadModel(SID).refresh(s)
        e = proj["agents"][AID]
        assert (e["agentId"], e["found"], e["status"], e["brief"]) == (
            AID, True, "done", "SHADOW-PROJECT-2222\n\nsecond line"), "结算之后：身份在块上，回执是报告正文"
        assert "pending:" + "call_fg000000001" not in proj["agents"]
        assert proj["tidMap"] == {"call_fg000000001": AID}

    def _parked(self, db, s):
        """后台子代理停在半路：首轮收尾了（尾探会把它读成「完成」），父会话收到的是 parked 通知；此后
        子会话不再有消息落库。派发、那一轮、进程启动都挪到很久以前。"""
        import tests.test_zcode_subagents as base
        now = int(time.time() * 1000)
        near, base.T0 = base.T0, now - 400000
        try:
            tid = _dispatch(db)
            _child_first_round(db)
            db.turn(CHILD, "turn_1", "u1", started=base.T0 + 1090, completed=base.T0 + 2700, tokens=6181)
        finally:
            base.T0 = near
        db.commit()
        at = now - 290000
        db.msg("m_notify", SESS, "user", at, [text_part(notification(AID, tid, status="parked"), at)],
               kind="background_notification", origin="agent_runtime", synthetic=True, vis="model-only")
        s._proc_started_ms = now - 500000          # 本代进程比那次派发起得早
        return now, tid

    def test_a_parked_subagent_stays_running(self, env):
        """parked 不是完成：它自己的后台工作还在跑，之后还会再来终态。基座的目录对它也报在跑。"""
        db, s = env[0], env[1]
        self._parked(db, s)
        e = rm.SubagentReadModel(SID).refresh(s)["agents"][AID]
        assert e["status"] == "running", "子会话早就没动静了、尾探又说它那一轮完了：仍然是在跑"
        assert e["brief"] == "" and e["doneAt"] == 0, "停在半路之前那一轮的回复不是这一趟的结论"
        assert e["tokens"] == 6181, "那一轮的账是实打实记下的，照给"
        assert "_parked" not in e, "记号只给判定链用，不进契约"

    def test_a_parked_subagent_whose_process_is_gone_is_lost_not_done(self, env):
        """进程没了、它还停在半路：这一趟没有结论。按失联落定，不能装完成——更不能拿上一轮的回复充数。"""
        db, s = env[0], env[1]
        self._parked(db, s)
        s.die()
        e = rm.SubagentReadModel(SID).refresh(s)["agents"][AID]
        assert (e["status"], e["lost"], e["deadEvi"]) == ("interrupted", True, True)
        assert e["brief"] == "" and "_parked" not in e

    def test_a_final_notification_after_parked_completes_the_agent(self, env):
        db, s = env[0], env[1]
        now, tid = self._parked(db, s)
        m = rm.SubagentReadModel(SID)
        assert m.refresh(s)["agents"][AID]["status"] == "running"
        at = now - 100000
        db.msg("m_notify2", SESS, "user", at, [text_part(notification(AID, tid, result="ALL-DONE-1"), at)],
               kind="background_notification", origin="agent_runtime", synthetic=True, vis="model-only")
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["brief"], e["doneAt"]) == ("done", "ALL-DONE-1", at), "后台工作完了、终态来了才落"

    def test_a_notification_quoted_in_the_parents_own_text_finishes_nobody(self, env):
        """父模型在正文里照抄一段通知 XML（带着真代理号）：不是基座发的通知，不能把在跑的子代理判成完成。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        at = base.T0 + 9000
        db.msg("m_model", SESS, "assistant", at, [text_part("它已经完成了：\n" + notification(AID, TID, result="FORGED"), at)],
               kind="assistant_response", completed=at + 100)
        e = rm.SubagentReadModel(SID).refresh(s)["agents"][AID]
        assert (e["status"], e["brief"]) == ("running", "")

    def test_facts_from_both_sources_share_one_sequence(self, env, tmp_path):
        """迁移会话里同一个代理两路都有事实（眼下基座续不上旧代理，这是接起来的规矩）：库里的接着转写里的
        往后编号。投影靠这个序号认「旧轮证据 / 新轮」——各从 0 起号的话，转写里旧轮的完成通知就排在库里的
        续派之后，把刚翻回「运行中」的条目盖成完成。"""
        db, s, base = env
        projects = os.path.join(str(tmp_path), "projects", "p1")
        os.makedirs(projects)
        old_at = int(time.time() * 1000) - 20000
        s._proc_started_ms = old_at - 60000
        s.lineage = [UUID_OLD]
        with open(os.path.join(projects, UUID_OLD + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": old_at, "message": {"content": [{
                "type": "tool_use", "id": "toolu_01", "name": "Task", "input": {
                    "description": "old agent", "subagent_type": "reviewer", "run_in_background": True,
                    "prompt": "go"}}]}}) + "\n")
            f.write(json.dumps({"type": "user", "timestamp": old_at + 100, "message": {"content": [{
                "type": "tool_result", "tool_use_id": "toolu_01", "is_error": False,
                "content": "Task agentId: " + AID + " (internal ID)"}]}}) + "\n")
            f.write(json.dumps({"type": "user", "timestamp": old_at + 200,
                                "origin": {"kind": "task-notification"}, "message": {"content":
                                "<task-notification>\n<task-id>" + AID + "</task-id>\n<tool-use-id>toolu_01"
                                "</tool-use-id>\n<status>completed</status>\n<summary>Agent finished</summary>\n"
                                "<result>OLD-ROUND-REPORT</result>\n</task-notification>"}}) + "\n")
        at = int(time.time() * 1000) - 5000
        db.msg("m_send", SESS, "assistant", at, [tool_part(
            SEND_TID, "SendMessage", {"to": AID, "message": "again"}, "resumed", start=at, end=at + 60)],
            kind="assistant_response", completed=at + 100)
        m = rm.SubagentReadModel(SID, projects_root=os.path.join(str(tmp_path), "projects"))
        proj = m.refresh(s)
        e = proj["agents"][AID]
        assert (e["status"], e["rounds"], e["brief"]) == ("running", 2, ""), "续派翻回运行中；旧轮的通知盖不回来"
        assert e["tids"] == ["toolu_01", SEND_TID] and proj["tidMap"] == {"toolu_01": AID, SEND_TID: AID}
        assert [f["i"] for f in m._facts] == [0, 1, 2] and [f["i"] for f in m._zfacts] == [0, 1], \
            "两路各自从 0 起号；接起来时库里的挪到转写里的之后"

    def test_a_change_in_the_store_recomputes_the_cached_projection(self, env):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        m = rm.SubagentReadModel(SID)
        p1 = m.refresh(s)
        assert p1["agents"][AID]["status"] == "running"
        same = m.refresh(s)
        if same is not p1:
            assert same["agents"] == p1["agents"], "只隔了一秒（签名里的秒数变了）才会重算，结果一样"
        db.turn(CHILD, "turn_1", "u1", started=base.T0 + 1090, completed=base.T0 + 2700)
        at = base.T0 + 40000
        db.msg("m_notify", SESS, "user", at, [text_part(notification(AID, TID), at)],
               kind="background_notification", origin="agent_runtime", synthetic=True, vis="model-only")
        p2 = m.refresh(s)
        assert p2 is not p1 and p2["agents"][AID]["status"] == "done"

    def test_an_unreadable_store_keeps_the_last_known_children(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        m = rm.SubagentReadModel(SID)
        before = m.refresh(s)["agents"][AID]
        db.drop_file()
        e = m.refresh(s, force=True)["agents"][AID]
        assert e == before, "库这会儿读不了：上一份读到的事实与终局照旧给，不把子代理从目录上抹掉"

    def test_claude_session_keeps_reading_the_transcript_only(self, env, tmp_path):
        db, s, base = env
        projects = os.path.join(str(tmp_path), "projects", "p1")
        os.makedirs(projects)
        now = int(time.time() * 1000)
        with open(os.path.join(projects, UUID_OLD + ".jsonl"), "w", encoding="utf-8") as f:
            for x in ({"type": "assistant", "timestamp": now - 30000, "message": {"content": [{
                "type": "tool_use", "id": "toolu_01", "name": "Task", "input": {
                    "description": "old agent", "subagent_type": "reviewer", "run_in_background": True,
                    "prompt": "go"}}]}},
                      {"type": "user", "timestamp": now - 29000, "message": {"content": [{
                          "type": "tool_result", "tool_use_id": "toolu_01", "is_error": False,
                          "content": "Task agentId: " + AID_OLD + " (internal ID)"}]}}):
                f.write(json.dumps(x) + "\n")
        _dispatch(db)                                   # 库里有一条基座会话的派发：旧会话不该读到它
        old = _Sess(OLD_SID, UUID_OLD, alive=True, busy=True, started_ms=now - 60000)
        m = rm.SubagentReadModel(OLD_SID, projects_root=os.path.join(str(tmp_path), "projects"))
        proj = m.refresh(old)
        assert list(proj["agents"]) == [AID_OLD] and proj["tidMap"] == {"toolu_01": AID_OLD}
        assert proj["agents"][AID_OLD]["status"] == "running"
        assert (m._zsrc, m._zfacts, m._zchild) == (None, [], {}), "归 CLI 管的会话不碰会话库"

    def test_an_unsafe_agent_id_from_the_store_gets_no_child_state(self, env):
        db, s, base = env
        evil = "sess_subagent_" + EVIL
        db.child(evil, created=base.T0 + 1000, updated=base.T0 + 2000)
        m = rm.SubagentReadModel(SID)
        proj = m.refresh(s)
        assert m._zchild == {}, "代理号拼不得路径：不替它算终局"
        assert EVIL not in proj["agents"] and proj["tidMap"] == {}

    def test_a_migrated_session_merges_transcript_and_store_facts_in_order(self, env, tmp_path):
        db, s, base = env
        projects = os.path.join(str(tmp_path), "projects", "p1")
        os.makedirs(projects)
        old_at = base.T0 - 500000
        with open(os.path.join(projects, UUID_OLD + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": old_at, "message": {"content": [{
                "type": "tool_use", "id": "toolu_01", "name": "Task", "input": {
                    "description": "old agent", "subagent_type": "reviewer", "run_in_background": True,
                    "prompt": "go"}}]}}) + "\n")
            f.write(json.dumps({"type": "user", "timestamp": old_at + 10000, "message": {"content": [{
                "type": "tool_result", "tool_use_id": "toolu_01", "is_error": False,
                "content": "Task agentId: " + AID_OLD + " (internal ID)"}]}}) + "\n")
        tid = _dispatch(db)
        _finished(db)
        s.lineage = [UUID_OLD]
        s._proc_started_ms = base.T0 - 900000          # 本代进程比转写里那次派发起得早
        m = rm.SubagentReadModel(SID, projects_root=os.path.join(str(tmp_path), "projects"))
        proj = m.refresh(s)
        assert set(proj["agents"]) == {AID_OLD, AID}, "迁移前的那段在转写里、之后的在库里：两路都要在"
        assert proj["tidMap"] == {"toolu_01": AID_OLD, tid: AID}
        assert (proj["agents"][AID_OLD]["status"], proj["agents"][AID]["status"]) == ("running", "done")
        assert proj["rev"] == len(m._facts) + len(m._zfacts), "投影吃的是两路事实接起来的整张表"
        assert [f["i"] for f in m._zfacts] == list(range(len(m._zfacts))), "库里的事实各带自己的序，接的时候再平移"


# ================================================================= 读模型 × 基座的子代理目录


class _Clock(object):
    """读模型看的两个钟都换成它：节流看单调钟，代锚点的回拨判定看墙钟。"""

    def __init__(self):
        self.now = 1000.0
        self.wall = time.time()

    def monotonic(self):
        return self.now

    def time(self):
        return self.wall


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(rm, "time", c)
    return c


def _wire(s, client):
    """把协议客户端的替身接到会话替身上：读模型认的就是 _zc 与它的子进程。"""
    s._zc, s._proc = client, client.proc
    return client


def _ev(typ, payload):
    return ("session/event", {"sessionId": SESS, "type": typ, "payload": payload})


def _pending(db, call, mid, at):
    db.msg(mid, SESS, "assistant", at, [tool_part(call, "Agent", DISPATCH_INPUT, None, status="pending")],
           kind="assistant_response")


class TestReadModelCatalog(object):
    """目录是查询的快照，不进事实表：这里盯的是读模型什么时候去问、问回来的怎么用、问不到怎么办。"""

    def _model(self):
        return rm.SubagentReadModel(SID, projects_root=_no_claude_root())

    def test_a_foreground_agent_in_flight_gets_its_identity_from_the_catalog(self, env, clock):
        """前台在跑：块还没结算、库里没有身份，目录按调用号给出代理号——条目就挂在代理号上，不再是 pending:。"""
        db, s, base = env
        _pending(db, "call_fg000000001", "m_fg", base.T0 + 5000)
        s.busy = True
        c = _wire(s, _Client([page(running=[run(tid="call_fg000000001")])]))
        proj = self._model().refresh(s)
        assert list(proj["agents"]) == [AID] and proj["tidMap"] == {"call_fg000000001": AID}
        e = proj["agents"][AID]
        assert (e["agentId"], e["found"], e["status"]) == (AID, True, "running") and "bg" not in e
        assert e["desc"] == "Probe auditor identity check" and e["t0"] == base.T0 + 5000, "名字与时刻还是库给的"
        assert len(c.calls) == 1

    def test_the_identity_on_the_settled_block_wins_over_the_catalog(self, env, clock):
        db, s, base = env
        tid = _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run(AID2, tid)])]))     # 目录把这个调用号说成别的代理
        proj = self._model().refresh(s)
        assert set(proj["agents"]) == {AID} and proj["tidMap"] == {tid: AID}, "块上的结构化身份在先，目录只补缺"
        assert proj["agents"][AID]["status"] == "running" and AID2 not in proj["agents"], "目录不凭空建条目"
        assert len(c.calls) == 1

    @pytest.mark.parametrize("turn_ended", [True, False])
    def test_a_subagent_the_runtime_forgot_is_lost_by_the_catalog(self, env, clock, turn_ended):
        """运行时被回收后重建：进程活着、登记表空了，子代理停在半路。光凭库，它最后一轮收了尾也不落成
        完成——换过基座的会话里后台条目的终局只认目录、通知、回执；基座的目录说它是 lost。"""
        db, s, base = env
        now = int(time.time() * 1000)
        near, base.T0 = base.T0, now - 400000
        try:
            _dispatch(db)
            _child_first_round(db)
            if turn_ended:
                db.turn(CHILD, "turn_1", "u1", started=base.T0 + 1090, completed=base.T0 + 2700, tokens=6181)
        finally:
            base.T0 = near
        s._proc_started_ms = now - 500000
        _wire(s, _Client([page(ended=[end(status="lost", at=now - 300000, summary="上一轮的回复")])]))
        e = self._model().refresh(s)["agents"][AID]
        assert (e["status"], e["lost"], e["deadEvi"], e["doneAt"]) == ("interrupted", True, True, now - 300000)
        assert e["brief"] == "", "lost：上一轮的回复不当结论"
        plain = _Sess(SID, SESS, alive=True, started_ms=now - 500000, engine="zcode")
        old = self._model().refresh(plain)["agents"][AID]
        assert old["status"] == "running", "对照组：只凭库也不落完成——后台条目的终局只认基座，目录缺席就一直在跑"

    def test_a_poke_makes_the_next_beat_ask_the_catalog(self, env, clock):
        """用户停了一个后台子代理、基座回「它已经停了」：本工程不合成终态，靠紧跟的那一次查询问目录。
        戳一下（poke_catalog）清开节流——在跑时的 3 秒间隔、有新事实时的 0.5 秒间隔都不管，下一拍就问；
        目录说它结束了，那一行当拍落定。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        with rm._models_lock:
            rm._models[SID] = m
        try:
            m.refresh(s)
            clock.now += 0.2
            m.refresh(s)
            assert len(c.calls) == 1, "没戳：刚问过 0.2 秒，两个间隔都没到，不问"
            c.pages = [page(ended=[end(status="success", at=base.T0 + 3000)])]
            rm.poke_catalog(SID)
            e = m.refresh(s)["agents"][AID]
            assert len(c.calls) == 2, "戳了：间隔清开，下一拍就问"
            assert e["status"] == "done", "目录说它结束了：当拍落定"
            rm.poke_catalog("no-such-session")       # 没有读模型的会话不建、不抛
            assert "no-such-session" not in rm._models
        finally:
            with rm._models_lock:
                rm._models.pop(SID, None)

    def test_a_catalog_success_lands_before_the_notification_arrives(self, env, clock):
        """子代理刚停、通知回合还没跑：库里只有启动确认。目录说成功，当拍就落完成，结论先用目录给的。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        _wire(s, _Client([page(ended=[end(status="success", at=base.T0 + 3000, summary="CAT-SUM")])]))
        m = self._model()
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["brief"], e["doneAt"]) == ("done", "CAT-SUM", base.T0 + 3000)
        at = _finished(db)                        # 通知到了，带结论原文
        clock.now += 1.0
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["brief"], e["doneAt"]) == ("done", "SHADOW-1", at), "通知的结论比目录的全"

    def test_an_end_older_than_the_resume_does_not_end_the_new_round(self, env, clock):
        db, s, base = env
        tid = _dispatch(db)
        at = _finished(db)
        c = _wire(s, _Client([page(ended=[end(status="success", at=at)])]))
        m = self._model()
        assert m.refresh(s)["agents"][AID]["status"] == "done"
        at = base.T0 + 45000
        db.msg("m_send", SESS, "assistant", at, [tool_part(
            SEND_TID, "SendMessage", {"to": AID, "message": "again"}, "resumed", start=at, end=at + 60)],
            kind="assistant_response", completed=at + 100)
        db.msg("u2", CHILD, "user", at + 500, [text_part("again", 0)], kind="user_prompt")
        clock.now += 1.0
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["rounds"], e["tids"]) == ("running", 2, [tid, SEND_TID]), "目录的终态早于续派：上一轮的"
        c.pages = [page(ended=[end(status="success", at=at + 60000)])]
        clock.now += 3.2
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["doneAt"]) == ("done", at + 60000), "目录追上了：这一轮的终态"

    def test_without_a_catalog_the_projection_falls_back_to_the_store_only(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client(err=ZcodeProtoError(-32004, "Session not found", method=zc.METHOD)))
        a = self._model().refresh(s)
        assert len(c.calls) == 1, "拿不到也要问过才知道"
        plain = _Sess(SID, SESS, alive=True, started_ms=s._proc_started_ms, engine="zcode")
        b = self._model().refresh(plain)
        assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True), "与没有目录那一路一字不差"

    def test_a_base_without_the_catalog_method_falls_back_to_the_child_transcript(self, env, clock):
        """基座这版没有目录方法（回「没有这个方法」）：目录永久缺席，后台条目退回凭子会话的终局行——
        没有权威目录可认时，「结束的」不能一直画成「在跑」。有目录方法的基座上同一输入是 running。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        db.turn(CHILD, "turn_1", "u1", started=base.T0 + 1090, completed=base.T0 + 2700, tokens=6181)
        c = _wire(s, _Client(err=ZcodeProtoError(-32601, "Method not found", method=zc.METHOD)))
        m = self._model()
        e = m.refresh(s)["agents"][AID]
        assert len(c.calls) == 1 and m._cat_bad is c, "问过一次、记下这个客户端没有这个方法"
        assert e["status"] == "done", "没有目录方法：按子会话的终局行落定"
        c2 = _wire(s, _Client([page(running=[run()])]))      # 换了有目录方法的基座：目录这条路回来了
        assert m.refresh(s)["agents"][AID]["status"] == "running", "目录说在跑：又只认它"
        assert len(c2.calls) == 1

    def test_a_claude_session_never_asks_the_catalog(self, env, clock):
        db, s, base = env
        c = _wire(s, _Client())
        s.engine = "claude"
        self._model().refresh(s)
        clock.now += 100.0
        self._model().refresh(s)
        assert c.calls == [], "归 CLI 管的旧会话只读转写"

    def test_a_dead_process_drops_the_catalog(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        assert m.refresh(s)["agents"][AID]["status"] == "running"
        n = len(c.calls)
        s.die()
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["lost"], e["deadEvi"]) == ("interrupted", True, True), "进程没了：上一份目录不作数"
        assert len(c.calls) == n and m._cat is None, "也不再去问一个已经不在的进程"

    def test_an_unloaded_runtime_drops_the_catalog_and_stops_asking(self, env, clock):
        """基座卸了这一条会话的运行时（进程还在）：上一份目录说的是上一个运行时的事，作废、也不再问；
        在飞的子代理按进程不在办。续上之后重新问，目录对账给的 lost 照常落。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        lost = page(ended=[end(status="lost", at=base.T0 + 3000)])
        c = _wire(s, _Client([page(running=[run()]), lost]))
        m = self._model()
        assert m.refresh(s)["agents"][AID]["status"] == "running"
        n = len(c.calls)
        s._zcode_runtime_gone = True
        clock.now += 100.0                      # 过了节流也过了 90 秒的过期线
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["lost"], e["deadEvi"]) == ("interrupted", True, True), "运行时没了：上一份目录不作数"
        assert len(c.calls) == n and m._cat is None, "卸了的运行时问不到目录，不去撞"
        # 续上：新运行时建起来，重新问；目录对账把它对成 lost
        s._zcode_runtime_gone = False
        clock.wall += 100.0
        s._zcode_runtime_started_ms = int(clock.wall * 1000) - 500
        e = m.refresh(s)["agents"][AID]
        assert len(c.calls) == n + 1 and (e["status"], e["deadEvi"]) == ("interrupted", True)
        assert e["doneAt"] == base.T0 + 3000, "续上之后的结论是目录对账给的"

    def test_a_client_whose_process_the_session_no_longer_holds_is_not_asked(self, env, clock):
        """会话对象手里的进程句柄已经不是这个客户端的（换代换到一半）：这一份不问，问了也是上一代的。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        s._proc = _Proc(True)                         # 别的进程对象，一样「活着」
        self._model().refresh(s)
        assert c.calls == []
        s._proc = c.proc
        clock.now += 2.0
        self._model().refresh(s)
        assert len(c.calls) == 1, "句柄对上了再问"

    def test_a_session_that_is_not_opened_yet_is_not_asked(self, env, clock):
        db, s, base = env
        _dispatch(db)
        c = _wire(s, _Client())
        s.alive = False                              # 进程起来了、会话还没接上
        self._model().refresh(s)
        assert c.calls == []

    def test_while_a_subagent_is_running_it_asks_every_three_seconds(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        m.refresh(s)
        assert len(c.calls) == 1, "头一回当拍就问"
        clock.now += 1.0
        m.refresh(s)
        assert len(c.calls) == 1, "在跑的 3 秒一次：没到不问"
        clock.now += 2.2
        m.refresh(s)
        assert len(c.calls) == 2

    def test_new_facts_are_asked_on_the_next_beat(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        m.refresh(s)
        clock.now += 1.0
        _dispatch(db, call="call_new000000001", mid="m_agent2")      # 又派了一个
        m.refresh(s)
        assert len(c.calls) == 2, "库里有了新事实（派发 / 回执 / 通知）：不等 3 秒"

    def test_without_running_subagents_it_asks_every_thirty_seconds(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(ended=[end(status="success")])]))
        m = self._model()
        assert m.refresh(s)["agents"][AID]["status"] == "done", "目录说它结束了：没有在跑的了"
        clock.now += 10.0
        m.refresh(s)
        assert len(c.calls) == 1, "没有在跑的：30 秒一次"
        clock.now += 20.5
        m.refresh(s)
        assert len(c.calls) == 2

    def test_a_session_with_nothing_to_rule_is_asked_only_on_new_facts(self, env, clock):
        db, s, base = env
        _dispatch(db, status="error", out=None, meta={}, err="no such model",
                  inp={"description": "坏模型", "prompt": "x", "subagent_type": "probe-badmodel"})
        c = _wire(s, _Client([page()]))              # 子会话都没建起来：目录里没有它
        m = self._model()
        assert m.refresh(s)["agents"]["pending:" + TID]["status"] == "err"
        clock.now += 40.0
        m.refresh(s)
        assert len(c.calls) == 1, "没有子会话、没有在跑的派发、没有新事实：不问"
        _dispatch(db, call="call_new000000001", mid="m_agent2")
        m.refresh(s)
        assert len(c.calls) == 2

    def test_failures_back_off_and_the_old_catalog_is_kept_until_it_goes_stale(self, env, clock):
        """前代派发的子代理（派发早于这个进程）：光凭库是前代残影、判死；目录说它在跑（本进程把它续上了）。
        问不到之后上一份接着用到过时为止。"""
        db, s, base = env
        now = int(time.time() * 1000)
        near, base.T0 = base.T0, now - 400000
        try:
            _dispatch(db)
            _child_first_round(db)
        finally:
            base.T0 = near
        s._proc_started_ms = now - 300000
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        clock.now = 1000.0
        assert m.refresh(s)["agents"][AID]["status"] == "running"
        c.err = ZcodeProtoError("timeout", "slow", method=zc.METHOD)
        clock.now += 3.2
        assert m.refresh(s)["agents"][AID]["status"] == "running"
        assert len(c.calls) == 2
        clock.now += 0.9
        m.refresh(s)
        assert len(c.calls) == 2, "没问到了按退避：1 秒后再来"
        clock.now += 0.2
        assert m.refresh(s)["agents"][AID]["status"] == "running", "上一份还没过时：接着用"
        assert len(c.calls) == 3
        clock.now += 1.9
        m.refresh(s)
        assert len(c.calls) == 3, "第二次失败：退避翻倍"
        clock.now += 0.2
        m.refresh(s)
        assert len(c.calls) == 4
        clock.now += 80.0                           # 距上一次问到 86 秒多，还没过 90
        assert m.refresh(s)["agents"][AID]["status"] == "running"
        assert len(c.calls) == 5
        clock.now += 9.0                            # 过了 95 秒
        e = m.refresh(s)["agents"][AID]
        assert len(c.calls) == 6
        assert (e["status"], e["lost"], e["deadEvi"]) == ("interrupted", True, True), \
            "太久没问到了：它说的是过去，只凭库判"

    def test_an_unsupported_method_is_not_asked_again_until_the_client_changes(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client(err=ZcodeProtoError(-32601, "Method not found", method=zc.METHOD)))
        m = self._model()
        m.refresh(s)
        clock.now += 40.0
        m.refresh(s)
        assert len(c.calls) == 1, "这版基座没有这个方法：不再去撞"
        c2 = _wire(s, _Client([page(running=[run()])]))
        clock.now += 2.0
        e = m.refresh(s)["agents"][AID]
        assert len(c2.calls) == 1 and e["status"] == "running", "换了客户端（基座升级、进程换代）再问"
        assert m._cat_bad is None, "说没有这个方法的那个客户端已经换掉了：不再攥着它的引用"

    def test_the_catalog_key_is_part_of_the_cache_signature(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        p1 = m.refresh(s)
        clock.now += 3.2
        assert m.refresh(s) is p1, "又问了一次、内容没变：回缓存"
        c.pages = [page(running=[run(status="blocked")])]
        clock.now += 3.2
        p3 = m.refresh(s)
        assert p3 is not p1, "目录变了（在跑的状态变了）：重算"
        c.pages = [page(ended=[end(status="success")])]       # 它结束了：目录里没有在跑的了
        clock.now += 3.2
        p4 = m.refresh(s)
        assert p4 is not p3 and p4["agents"][AID]["status"] == "done"
        assert len(c.calls) == 4
        clock.now += 10.0                           # 没有在跑的之后是 30 秒一档：这一拍不问，回缓存
        assert m.refresh(s) is p4 and len(c.calls) == 4
        clock.now += 20.5
        m.refresh(s)
        assert len(c.calls) == 5, "到了 30 秒才再问"

    def test_the_store_is_read_before_the_catalog_is_asked(self, env, clock, monkeypatch):
        """目录的快照不早于库的：不会出现「库里有回执、目录还在跑」的闪回。"""
        db, s, base = env
        _dispatch(db)
        order = []
        real_refresh, real_fetch = zs.ParentFacts.refresh, zc.fetch
        monkeypatch.setattr(zs.ParentFacts, "refresh",
                            lambda self, force=False: (order.append("store"), real_refresh(self, force))[1])
        monkeypatch.setattr(zc, "fetch",
                            lambda *a, **k: (order.append("catalog"), real_fetch(*a, **k))[1])
        _wire(s, _Client([page(running=[run()])]))
        self._model().refresh(s)
        assert order == ["store", "catalog"]

    def test_a_catalog_answered_by_a_replaced_client_is_dropped(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c2 = _Client([page(ended=[end(status="lost")])])

        class _Swap(_Client):
            def call(self, method, params=None, timeout=None):
                out = super(_Swap, self).call(method, params, timeout)
                s._zc, s._proc = c2, c2.proc          # 问的途中换了进程
                return out

        c = _wire(s, _Swap([page(running=[run()])]))
        m = self._model()
        assert m.refresh(s)["agents"][AID]["status"] == "running" and m._cat is None, "上一代答的不留"
        clock.now += 0.6
        e = m.refresh(s)["agents"][AID]
        assert len(c.calls) == 1 and len(c2.calls) == 1 and e["status"] == "interrupted"

    def test_pages_are_turned_only_for_entries_that_need_a_ruling(self, env, clock):
        db, s, base = env
        third = "agent_dddddddd-0000-4000-8000-000000000004"
        _pending(db, "call_p1000000001", "m_p1", base.T0 + 5000)
        _pending(db, "call_p3000000003", "m_p3", base.T0 + 6000)
        s.busy = True
        e1 = end(AID, "call_p1000000001")
        e2 = end(AID2, "call_x2000000002", at=8500)
        e3 = end(third, "call_p3000000003", at=7000)
        c = _wire(s, _Client([page(ended=[e1], nxt="c1"), page(ended=[e2], nxt="c2"), page(ended=[e3])]))
        m = self._model()
        p = m.refresh(s)
        assert len(c.calls) == 1, "头一回还不知道要裁定谁：只取一页"
        assert list(p["agents"]) == [AID, "pending:call_p3000000003"], "第一页把一个派发认到了代理号上，另一个还挂着"
        c.pages = [page(ended=[e1], nxt="c1"), page(ended=[e2], nxt="c2"), page(ended=[e3])]
        clock.now += 3.2
        p = m.refresh(s)
        assert len(c.calls) == 4, "另一个还没认到代理号的派发在第三页：翻到它为止"
        assert set(p["agents"]) == {AID, third} and p["tidMap"] == {"call_p1000000001": AID, "call_p3000000003": third}
        c.pages = [page(ended=[e1], nxt="c1"), page(ended=[e3], nxt="c2"), page(ended=[e2])]
        c.calls.clear()
        clock.now += 3.2
        m.note_catalog_event(*_ev("session.updated", {"taskKind": "subagent"}), SESS)   # 事件叫它再问一次
        m.refresh(s)
        assert len(c.calls) == 2, "第二页就覆盖到了：不再往下翻"

    def test_a_catalog_event_makes_the_next_beat_ask(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        m.refresh(s)
        clock.now += 1.0
        m.note_catalog_event(*_ev("session.updated", {"taskKind": "subagent", "taskId": AID, "parked": True}), SESS)
        m.refresh(s)
        assert len(c.calls) == 2, "事件标记：下一拍就去问，不等 3 秒"

    def test_a_mark_that_was_throttled_waits_for_the_next_beat(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        m.refresh(s)
        clock.now += 0.2
        m.note_catalog_event(*_ev("session.updated", {"taskKind": "subagent"}), SESS)
        m.refresh(s)
        assert len(c.calls) == 1 and m._cat_dirty is True, "刚问过：这一拍不问，标记留给下一拍"
        clock.now += 0.4
        m.refresh(s)
        assert len(c.calls) == 2 and m._cat_dirty is False

    def test_force_asks_on_the_spot(self, env, clock):
        db, s, base = env
        _dispatch(db)
        c = _wire(s, _Client([page()]))
        m = self._model()
        m.refresh(s, force=True)
        m.refresh(s, force=True)
        assert len(c.calls) == 2

    def test_a_session_without_a_client_is_never_asked(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        e = self._model().refresh(s)["agents"][AID]
        assert e["status"] == "running" and not hasattr(s, "_zc"), "没有协议客户端的会话对象：只凭库判"

    def test_a_client_whose_process_has_already_exited_is_not_asked(self, env, clock):
        """基座进程已经退了、会话对象还没察觉（它的 alive 还是真）：不去问一个已经不在的进程。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])], alive=False))
        m = self._model()
        m.refresh(s)
        clock.now += 40.0
        m.refresh(s)
        assert c.calls == [] and m._cat is None

    def test_a_session_without_a_process_handle_is_not_asked(self, env, clock):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        c.proc = s._proc = None                      # 客户端还没挂上它的子进程，会话对象上自然也没有
        m = self._model()
        m.refresh(s)
        assert c.calls == [] and m._cat is None
        c.proc = _Proc(True)                         # 基座起来了
        s._proc = c.proc
        clock.now += 2.0
        m.refresh(s)
        assert len(c.calls) == 1, "句柄挂上了再问"

    # ---- 没问到之后

    def test_after_a_failure_the_next_success_clears_the_back_off(self, env, clock):
        """没问到几次之后基座缓过来了：按上一次的退避间隔问到，退避计数清零，往后回到常规档位。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        clock.now = 1000.0
        m.refresh(s)
        c.err = ZcodeProtoError("timeout", "slow", method=zc.METHOD)
        clock.now += 3.2
        m.refresh(s)                                 # 第一次没问到：1 秒后再来
        clock.now += 1.1
        m.refresh(s)                                 # 第二次：2 秒后再来
        assert len(c.calls) == 3 and m._cat_fail == 2
        c.err = None
        clock.now += 2.1
        assert m.refresh(s)["agents"][AID]["status"] == "running"
        assert len(c.calls) == 4 and m._cat_fail == 0, "问到了：退避计数清零"
        clock.now += 1.0
        m.refresh(s)
        assert len(c.calls) == 4, "回到常规档位：在跑的 3 秒一次，不是接着退避的 4 秒"
        clock.now += 2.2
        m.refresh(s)
        assert len(c.calls) == 5
        c.err = ZcodeProtoError("timeout", "slow", method=zc.METHOD)
        clock.now += 3.2
        m.refresh(s)                                 # 又没问到
        clock.now += 0.9
        m.refresh(s)
        assert len(c.calls) == 6, "又一次没问到：退避从头起（1 秒），不是接着上回的 4 秒"
        clock.now += 0.2
        m.refresh(s)
        assert len(c.calls) == 7

    def test_successes_keep_the_catalog_authoritative_across_the_stale_window(self, env, clock):
        """过时窗从最近一次问到的时刻起算：一直在问到就一直当权威，不会因为会话活得久而作废。"""
        db, s, base = env
        now = int(time.time() * 1000)
        near, base.T0 = base.T0, now - 400000
        try:
            _dispatch(db)
            _child_first_round(db)
        finally:
            base.T0 = near
        s._proc_started_ms = now - 300000
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        clock.now = 1000.0
        assert m.refresh(s)["agents"][AID]["status"] == "running"
        for _ in range(40):                          # 每 3.2 秒问到一次，连着 128 秒
            clock.now += 3.2
            assert m.refresh(s)["agents"][AID]["status"] == "running"
        assert clock.now - 1000.0 > rm._CATALOG_STALE_S and len(c.calls) == 41
        plain = _Sess(SID, SESS, alive=True, started_ms=now - 300000, engine="zcode")
        assert self._model().refresh(plain)["agents"][AID]["status"] == "interrupted", \
            "对照组：只凭库，前代派发是残影"

    # ---- 为谁翻页

    def test_a_dispatch_that_never_started_does_not_make_the_pages_turn(self, env, clock):
        """启动就失败的派发（工具层就中断了：回执落了终态，子会话没建起来）不在基座的目录里。
        会话里已结束的子代理过百、目录有下一页：不为它翻页。"""
        db, s, base = env
        _dispatch(db, status="error", out=None, meta={}, err="Tool execution was interrupted")
        ended = [end("agent_%08d-0000-4000-8000-0000000000%02x" % (i, i), "call_old%08x" % i, at=base.T0 + i)
                 for i in range(100)]
        pages = [page(ended=ended, nxt="c2", total=101), page(ended=[end(AID2, "call_last00000001", at=1)])]
        c = _wire(s, _Client(pages))
        m = self._model()
        e = m.refresh(s)["agents"]["pending:" + TID]
        assert (e["status"], e.get("lost"), e["deadEvi"], e["found"]) == ("interrupted", None, True, False)
        assert len(c.calls) == 1 and c.calls[0][1].get("endedCursor") is None, "目录里没有它：只取一页"
        c.pages = list(pages)
        m.refresh(s, force=True)
        assert len(c.calls) == 2 and c.calls[1][1].get("endedCursor") is None, "之后每一拍也只取一页"

    def test_a_dispatch_judged_dead_before_it_got_an_agent_id_is_still_ruled_by_the_catalog(self, env, clock):
        """没有代理号、是推断判死的派发（不是回执落的终态）：子会话可能建了、目录里可能有它——还得为它翻页。"""
        db, s, base = env
        tid = "call_p7000000007"
        _pending(db, tid, "m_p", base.T0 + 5000)
        third = "agent_deeeeeee-0000-4000-8000-000000000007"
        pages = [page(ended=[end(AID, TID, at=9000)], nxt="c1"), page(ended=[end(third, tid, at=9500)])]
        c = _wire(s, _Client(pages))
        m = self._model()
        e = m.refresh(s)["agents"]["pending:" + tid]
        assert (e["status"], e["lost"], e["deadEvi"]) == ("interrupted", True, True), \
            "对照组：只凭库，空闲回合里的前台派发是残影"
        assert len(c.calls) == 1, "头一回还不知道要裁定谁：只取一页"
        c.pages = list(pages)
        p = m.refresh(s, force=True)
        assert len(c.calls) == 3 and c.calls[2][1].get("endedCursor") == "c1", "它在第二页：翻到它为止"
        e = p["agents"][third]
        assert p["tidMap"] == {tid: third} and (e["status"], e.get("deadEvi")) == ("done", None), \
            "认到了代理号，目录说它已经成功：不再是判死的残影"

    def test_an_agent_the_catalog_already_rules_does_not_make_the_pages_turn(self, env, clock):
        """多轮续派的条目带着每一轮的调用号，基座的目录每个代理只带最新一轮的那个。上一拍目录里已经有它：
        裁定由它那一行给出，旧轮的调用号不再收——已结束的子代理过百、目录还有下一页，也只取一页。"""
        db, s, base = env
        tid = _dispatch(db)
        _finished(db)
        at = base.T0 + 45000
        db.msg("m_send", SESS, "assistant", at, [tool_part(
            SEND_TID, "SendMessage", {"to": AID, "message": "again"}, "resumed", start=at, end=at + 60)],
            kind="assistant_response", completed=at + 100)
        db.msg("u2", CHILD, "user", at + 500, [text_part("again", 0)], kind="user_prompt")

        def others(lo, hi):
            return [end("agent_%08d-0000-4000-8000-0000000000%02x" % (i, i), "call_old%08x" % i, at=at + i)
                    for i in range(lo, hi)]
        mine = end(AID, SEND_TID, status="success", at=at + 60000, summary="ROUND-2")   # 只带最新一轮的调用号
        pages = ([page(ended=[mine] + others(0, 100), nxt="c1")]
                 + [page(ended=others(100 * k, 100 * k + 100), nxt="c%d" % (k + 1)) for k in range(1, 5)]
                 + [page(ended=others(500, 506))])
        c = _wire(s, _Client(pages))
        m = self._model()
        e = m.refresh(s)["agents"][AID]
        assert (e["status"], e["rounds"], e["tids"]) == ("done", 2, [tid, SEND_TID]), "两轮；目录说第二轮已经结束"
        assert len(c.calls) == 1, "头一回还不知道要裁定谁：只取一页"
        c.pages = list(pages)
        m.refresh(s, force=True)
        assert len(c.calls) == 2 and c.calls[1][1].get("endedCursor") is None, \
            "目录里已经有它（旧轮的调用号目录里不会有）：一页即停，不翻"

    # ---- 什么时候算「有新事实」

    def test_new_blocks_of_a_child_alone_do_not_ask_before_the_three_seconds(self, env, clock):
        """子代理在干活，子会话每隔几秒落一块：那不改变目录，仍在跑的 3 秒一档照旧；
        父会话的新事实（派发 / 回执 / 通知 / 续派）才不等。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client([page(running=[run()])]))
        m = self._model()
        p1 = m.refresh(s)
        assert len(c.calls) == 1
        clock.now += 1.0
        at = base.T0 + 9000
        db.msg("c_u2", CHILD, "user", at, [text_part("go on", at)], kind="user_prompt")
        db.touch(CHILD, at)
        db.commit()
        p2 = m.refresh(s)
        assert p2 is not p1, "子会话的新块读到了（投影重算了）"
        assert len(c.calls) == 1, "只有子会话变了：不到 3 秒不问"
        clock.now += 2.2
        m.refresh(s)
        assert len(c.calls) == 2, "到 3 秒照常问"

    # ---- 留痕

    def test_an_unsupported_method_leaves_one_warning(self, env, clock, caplog):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        c = _wire(s, _Client(err=ZcodeProtoError(-32601, "Method not found", method=zc.METHOD)))
        m = self._model()
        with caplog.at_level(logging.WARNING, logger=rm.__name__):
            m.refresh(s)
            clock.now += 40.0
            m.refresh(s)
        hits = [r for r in caplog.records if r.name == rm.__name__ and r.levelno == logging.WARNING]
        assert len(hits) == 1 and zc.METHOD in hits[0].getMessage() and SESS in hits[0].getMessage(), \
            "退回只凭库判要留痕：带方法名与会话号，一个客户端只打一次"
        assert len(c.calls) == 1


# ================================================================= watcher（子窗格的过程行）


def _kinds(sid, aid):
    return [r.get("kind") for r in v4hub.v4_sub_feed(sid, aid, None).snap["rows"]]


class TestWatch(object):

    def _register(self, s):
        with consts._sessions_lock:
            consts._sessions[s.sid] = s
        v4hub._main_feeds[s.sid] = object()    # 主窗在场：子代理一出现就该建出它的子投影

    def _unregister(self, s):
        with consts._sessions_lock:
            consts._sessions.pop(s.sid, None)
        v4hub.v4_drop_main(s.sid)

    def test_scan_builds_the_sub_feed_from_the_store(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        self._register(s)
        try:
            w._scan_zcode()
            assert v4hub.v4_sub_has(s.sid, AID), "子会话有过程行了，子投影该建出来"
            feed = v4hub.v4_sub_feed(s.sid, AID, None)
            rows = feed.snap["rows"]
            assert [r.get("kind") for r in rows] == ["user_input", "reasoning", "assistant_text"]
            assert (feed.snap["state"]["done"], feed.snap["state"]["final"]) == (True, "reply of the first round")
            assert rows[0]["text"] == "What is your identity marker?"
            assert (rows[1]["text"], rows[2]["text"], rows[2].get("model")) == (
                "thinking…", "reply of the first round", "zhipu/glm-5.3-flash")
            assert os.path.isfile(zs.materialized_path(SID, AID))
        finally:
            self._unregister(s)

    def test_scan_feeds_new_rows_as_the_child_grows(self, env):
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        self._register(s)
        try:
            w._scan_zcode()
            feed = v4hub.v4_sub_feed(s.sid, AID, None)
            assert _kinds(s.sid, AID) == ["user_input", "reasoning", "assistant_text"]
            assert not feed.snap["state"].get("done"), "这一轮没收尾：没有结稿行，投影不装完"
            calls = []
            orig = zs.child_rows
            monkey = pytest.MonkeyPatch()
            monkey.setattr(zs, "child_rows", lambda sid, cid: (calls.append(cid), orig(sid, cid))[1])
            try:
                w._scan_zcode()
                assert calls == [], "子会话没长：不读它"
                db.turn(CHILD, "turn_1", "u1", started=base.T0 + 1090, completed=base.T0 + 2700)
                at = base.T0 + 9000
                db.msg("u2", CHILD, "user", at, [text_part("again", 0)], kind="user_prompt")
                db.msg("a2", CHILD, "assistant", at + 100, [tool_part("call_t", "Bash", {"command": "echo hi"},
                                                                     "hi", "completed", start=at + 300,
                                                                     end=at + 500)],
                       kind="assistant_response", completed=at + 600)
                w._scan_zcode()
            finally:
                monkey.undo()
            assert calls == [CHILD]
            assert _kinds(s.sid, AID) == ["user_input", "reasoning", "assistant_text", "user_input", "tool_call"], \
                "续派的话与它调的工具接在后面；上一轮的收尾行到了，这一轮还在跑"
            assert v4hub.v4_sub_feed(s.sid, AID, None) is feed
            assert feed.snap["state"]["done"] is False and feed.snap["state"]["final"] == "", \
                "续派的话到了：复位成进行中的一轮，结论清空等这一轮的"
        finally:
            self._unregister(s)

    def test_scan_comes_back_when_the_store_blips_on_the_last_change(self, env):
        """子会话最后一次变化恰好赶上库读不到的那一拍：签名不能记，下一拍还得来补它的结论行。先记后同步
        的话，开着的窗格就一直「工作中」，直到用户关掉重开。"""
        db, s, base = env
        _dispatch(db)
        _child_first_round(db)
        self._register(s)
        try:
            w._scan_zcode()
            feed = v4hub.v4_sub_feed(s.sid, AID, None)
            db.turn(CHILD, "turn_1", "u1", started=base.T0 + 1090, completed=base.T0 + 2700)
            monkey = pytest.MonkeyPatch()
            monkey.setattr(zs, "_child_msgs", lambda sid, cid: None)      # 这一拍：子会话的消息读不到
            try:
                w._scan_zcode()
            finally:
                monkey.undo()
            assert w._zsig == {}, "没同步成：签名不记"
            assert not feed.snap["state"].get("done")
            w._scan_zcode()                                                 # 下一拍：读得到了
            assert w._zsig == {(SID, AID): (base.T0 + 6000, 1)}
            assert feed.snap["state"]["done"] is True, "结论行补上了"
        finally:
            self._unregister(s)

    def test_scan_comes_back_when_the_file_cannot_be_written(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        blocker = os.path.join(zl.tool_root(), "sessions", SID, zs.SUBDIR)
        os.makedirs(os.path.dirname(blocker), exist_ok=True)
        with open(blocker, "w"):
            pass                                   # fc-subagents 这个位置被一个文件占着：目录建不出来
        self._register(s)
        try:
            w._scan_zcode()
            assert w._zsig == {} and not v4hub.v4_sub_has(s.sid, AID), "写不进去：签名不记、不建投影"
            os.remove(blocker)
            w._scan_zcode()
            assert _kinds(s.sid, AID) == ["user_input", "reasoning", "assistant_text"], "下一拍补上"
        finally:
            self._unregister(s)

    def test_scan_ignores_sessions_whose_process_is_gone(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        s.die()
        self._register(s)
        try:
            w._scan_zcode()
            assert not v4hub.v4_sub_has(s.sid, AID)
            assert not os.path.exists(os.path.join(zl.tool_root(), "sessions", SID, zs.SUBDIR)), \
                "基座进程不在：子会话不会再长，不扫"
        finally:
            self._unregister(s)

    def test_scan_keeps_the_signature_while_the_store_is_unreadable(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        self._register(s)
        try:
            w._scan_zcode()
            assert w._zsig == {(SID, AID): (base.T0 + 6000, 1)}
            db.drop_file()                             # 这会儿读不了
            w._scan_zcode()
            assert w._zsig == {(SID, AID): (base.T0 + 6000, 1)}, "读不了不清签名：下拍还认得出它变了"
        finally:
            self._unregister(s)

    def test_scan_forgets_signatures_of_sessions_that_are_gone(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        w._zsig[("gone00000001", AID)] = (1, 1)
        w._scan_zcode()
        assert w._zsig == {}, "会话不在了（或进程不在）：它的签名不再留着"

    def test_push_paths_once_on_a_store_session_builds_the_feed_and_catches_up(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        s.die()                                        # 冷会话：点开一个早已结束的子代理
        v4hub.v4_sub_want(s.sid, AID)                  # 订阅那边先登记的意向
        w.push_paths_once(s, AID, [])                  # 订阅那边拿不出转写候选路径
        assert v4hub.v4_sub_has(s.sid, AID)
        assert _kinds(s.sid, AID) == ["user_input", "reasoning", "assistant_text"]
        feed = v4hub.v4_sub_feed(s.sid, AID, None)
        assert feed.snap["state"]["done"] and feed.snap["state"]["final"] == "reply of the first round"
        at = base.T0 + 60000
        db.msg("u2", CHILD, "user", at, [text_part("again", 0)], kind="user_prompt")
        db.msg("a2", CHILD, "assistant", at + 100, [text_part("second reply", 0)], kind="assistant_response",
               completed=at + 500)
        w.push_paths_once(s, AID, [])
        assert _kinds(s.sid, AID) == ["user_input", "reasoning", "assistant_text", "user_input", "assistant_text"]
        assert not feed.snap["state"]["done"], "新一轮的话到了：还在跑"

    def test_push_paths_once_builds_no_feed_while_nobody_is_watching(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        w.push_paths_once(s, AID, [])                  # 既没有订阅意向、主窗也不在
        assert os.path.isfile(zs.materialized_path(SID, AID)), "物化文件照样同步：库是真源，文件只是派生物"
        assert not v4hub.v4_sub_has(s.sid, AID), "没人在看就不建投影：入册的闸只有 _push_file 那一处"

    def test_push_paths_once_with_an_unknown_or_unsafe_agent_does_nothing(self, env):
        db, s, base = env
        _dispatch(db)
        _finished(db)
        v4hub.v4_sub_want(s.sid, AID)
        for bad in ("agent_nosuch00000000000000000000", "../" + AID, ""):
            w.push_paths_once(s, bad, [])
        assert not os.path.exists(os.path.join(zl.tool_root(), "sessions", SID, zs.SUBDIR))
        assert [k for k in v4hub._sub_feeds if k[0] == SID] == []

    def test_an_unsafe_agent_id_from_the_store_is_never_read_or_written(self, env):
        db, s, base = env
        at = base.T0 + 5000
        evil = "sess_subagent_" + EVIL
        db.msg("m_evil", SESS, "assistant", at, [tool_part(
            "call_evil000000001", "Agent", DISPATCH_INPUT, None, status="running", start=at,
            meta={"agentId": EVIL, "childSessionId": evil})], kind="assistant_response")
        db.child(evil, created=at + 100, updated=at + 900)
        db.msg("u1", evil, "user", at + 200, [text_part("go", 0)], kind="user_prompt")
        self._register(s)
        try:
            w._scan_zcode()
            assert w._zsig == {}, "代理号拼不得路径：不记签名，也就不会去读它"
        finally:
            self._unregister(s)
        v4hub.v4_sub_want(s.sid, EVIL)                 # 订阅那边拿来什么号都挡得住
        w.push_paths_once(s, EVIL, [])
        w.push_paths_once(s, evil, [])
        assert not os.path.exists(os.path.join(zl.tool_root(), "sessions", SID, zs.SUBDIR)), "一个字节都不写"
        assert not any(k[0] == s.sid for k in v4hub._sub_feeds)

    def test_push_paths_once_on_a_claude_session_still_reads_the_transcript(self, env, tmp_path):
        db, s, base = env
        now = int(time.time() * 1000)
        path = os.path.join(str(tmp_path), "agent-" + AID_OLD + ".jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "uuid": "x1", "timestamp": now, "message": {
                "content": [{"type": "text", "text": "old transcript row"}]}}) + "\n")
        old = _Sess(OLD_SID, UUID_OLD, alive=False)
        v4hub.v4_sub_want(OLD_SID, AID_OLD)
        try:
            w.push_paths_once(old, AID_OLD, [path])
            assert _kinds(OLD_SID, AID_OLD) == ["assistant_text"], "归 CLI 管的会话照旧按转写候选路径推"
        finally:
            v4hub.v4_drop_session(OLD_SID)
