# -*- coding: utf-8 -*-
"""基座的子代理目录（zcode_subagent_catalog）：问回来的东西怎么认、怎么归一、怎么翻页；投影怎么把目录
合进判定链；事件流的哪几条算「目录变了」。读模型那一层的接线在 test_zcode_subagents_wire.py。

协议客户端是替身：只记下每次调用、回预置的结果或者抛协议错误。落盘只在工程内的 .temp。
"""
import json

import pytest

from src.harness import subagent_projection as SP
from src.harness import subagent_readmodel as rm
from src.harness import zcode_subagent_catalog as zc
from src.harness.zcode_proto import ZcodeProtoError

SID = "harness00000000000000000000000001"
SESS = "sess_c9f5ec68-b57f-4248-bf0b-bf66b169a850"
AID = "agent_b74005e4-f429-4b1e-b2fb-347da410052d"
CHILD = "sess_subagent_" + AID
AID2 = "agent_a66ba380-0dc7-4367-8f1e-165e6a6a2cbd"
CHILD2 = "sess_subagent_" + AID2
TID = "call_b847a2557e0c4d1f8c038df1"
ACK = "Async agent launched successfully. (internal metadata)\nagentId: " + AID + " (internal ID)"
NOW = 1797993400000


# ---------------------------------------------------------------- 造目录的结果


def run(aid=AID, tid=TID, status="running", started=1000):
    return {"childSessionId": "sess_subagent_" + aid, "agentId": aid, "toolCallId": tid,
            "subagentType": "probe-auditor", "title": "Probe auditor identity check",
            "startedAt": started, "status": status}


def end(aid=AID, tid=TID, status="success", at=5000, summary="SUMMARY-1"):
    return {"childSessionId": "sess_subagent_" + aid, "agentId": aid, "toolCallId": tid,
            "subagentType": "probe-auditor", "title": "Probe auditor identity check",
            "startedAt": 1000, "endedAt": at, "summary": summary, "status": status}


def page(running=(), ended=(), nxt=None, total=None):
    items = list(ended)
    ids = [it["childSessionId"] for it in list(running) + items
           if isinstance(it, dict) and it.get("childSessionId")]
    return {"revision": 4, "childSessionIds": ids, "running": list(running),
            "ended": dict({"total": len(items) if total is None else total, "items": items},
                          **({"nextCursor": nxt} if nxt else {}))}


class _Proc(object):
    def __init__(self, alive=True):
        self.alive = alive

    def poll(self):
        return None if self.alive else 1


class _Client(object):
    """协议客户端的替身：依次回 pages 里的每一页，最后一页留作之后的应答；页是异常就抛它；err 不为空一律抛它。
    会话对象只认 alive / proc / call。"""

    def __init__(self, pages=None, err=None, alive=True):
        self.calls = []
        self.pages = [page()] if not pages else list(pages)
        self.err = err
        self.alive = alive
        self.proc = _Proc(alive)

    def call(self, method, params=None, timeout=None):
        self.calls.append((method, dict(params or {}), timeout))
        if self.err is not None:
            raise self.err
        out = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
        if isinstance(out, BaseException):
            raise out
        return out


# ---------------------------------------------------------------- 目录读源


class TestFetch(object):

    def test_only_schema_keys_are_sent(self):
        c = _Client([page(ended=[end()])])
        cat, why = zc.fetch(c, SESS)
        assert why == "ok" and cat is not None
        assert c.calls == [(zc.METHOD, {"sessionId": SESS, "endedLimit": 100}, zc.TIMEOUT_S)], \
            "严格 schema：只带协议里有的键，没有的不写 null"
        assert zc.METHOD == "session/subagents"

    def test_the_result_is_normalized_by_agent_and_tool(self):
        c = _Client([page(running=[run(AID2, "call_other")], ended=[end(summary="x" * 500)])])
        cat, why = zc.fetch(c, SESS)
        assert why == "ok"
        assert set(cat["running"]) == {AID2} and set(cat["ended"]) == {AID}
        assert cat["running"][AID2] == {"aid": AID2, "child": CHILD2, "status": "running", "tid": "call_other"}
        assert cat["ended"][AID] == {"aid": AID, "child": CHILD, "status": "success", "doneAt": 5000,
                                     "tid": TID, "brief": "x" * 200}, "结论截到 200 字符，与目录的结论同一口径"
        assert cat["by_tool"] == {"call_other": AID2, TID: AID}
        assert cat["complete"] is True and cat["at"] > 0

    def test_the_agent_id_falls_back_to_the_child_session_id(self):
        r, e = run(AID2), end()
        r.pop("agentId")
        e.pop("agentId")
        c = _Client([page(running=[r], ended=[e])])
        cat, _ = zc.fetch(c, SESS)
        assert set(cat["running"]) == {AID2} and set(cat["ended"]) == {AID}, "子会话号是 sess_subagent_ 加代理号"

    def test_an_item_whose_agent_id_cannot_be_used_is_skipped_alone(self):
        r = run(AID2)
        r.pop("agentId")
        r["childSessionId"] = "sess_cca8e2a4.1234"       # 剥不出代理号，本身也不合本工程认的形态
        c = _Client([page(running=[r], ended=[end()])])
        cat, why = zc.fetch(c, SESS)
        assert why == "ok" and cat["running"] == {} and set(cat["ended"]) == {AID}, \
            "一项用不上只跳过它，不连累整页"
        r2 = run(AID2)
        r2["agentId"] = "bad id with spaces"
        c = _Client([page(running=[r2], ended=[end()])])
        cat, why = zc.fetch(c, SESS)
        assert why == "ok" and cat["running"] == {}

    @pytest.mark.parametrize("bad", [
        None, [], "x",
        dict(page(), revision=None),
        dict(page(), revision=True),
        dict(page(), running={}),
        dict(page(), childSessionIds=None),
        dict(page(), ended=[]),
        dict(page(), ended={"total": 0}),
        page(running=[dict(run(), status="queued")]),
        page(running=[{k: v for k, v in run().items() if k != "childSessionId"}]),
        page(running=[{k: v for k, v in run().items() if k != "status"}]),
        page(running=["x"]),
        page(ended=["x"]),
        page(ended=[dict(end(), status="finished")]),
    ])
    def test_a_bad_skeleton_is_unavailable(self, bad):
        c = _Client([bad])
        cat, why = zc.fetch(c, SESS)
        assert (cat, why) == (None, "unavailable"), "骨架对不上整份不用：半份目录当权威比没有更坏"

    def test_optional_fields_of_the_wrong_type_are_ignored(self):
        e = dict(end(), endedAt=None, summary=123, toolCallId=7)
        r = dict(run(AID2, "call_r"), startedAt=-1, toolCallId=True)
        c = _Client([page(running=[r], ended=[e], nxt=None)])
        c.pages[0]["ended"]["nextCursor"] = None           # 下一页游标给了个 null：当没有下一页
        cat, why = zc.fetch(c, SESS)
        assert why == "ok"
        assert cat["ended"][AID] == {"aid": AID, "child": CHILD, "status": "success", "doneAt": 0,
                                     "tid": "", "brief": ""}
        assert set(cat["running"]) == {AID2} and cat["by_tool"] == {} and cat["complete"] is True

    def test_an_agent_listed_as_both_running_and_ended_counts_as_running(self):
        c = _Client([page(running=[run()], ended=[end()])])
        cat, _ = zc.fetch(c, SESS)
        assert set(cat["running"]) == {AID} and cat["ended"] == {}, "翻页之间它被续上了：宁跑勿完"
        assert cat["by_tool"] == {TID: AID}

    def test_pages_follow_the_cursor_until_the_needed_entries_are_covered(self):
        e1 = end(AID2, "call_e1", at=9000)
        e2 = end(AID, TID, at=8000)
        e3 = end("agent_cccccccc-0000-4000-8000-000000000003", "call_e3", at=7000)
        c = _Client([page(ended=[e1], nxt="cur1"), page(ended=[e2], nxt="cur2"), page(ended=[e3])])
        cat, why = zc.fetch(c, SESS, {"aids": {AID}})
        assert why == "ok" and len(c.calls) == 2, "第二页已经覆盖到要裁定的条目：不再往下翻"
        assert c.calls[1][1] == {"sessionId": SESS, "endedLimit": 100, "endedCursor": "cur1"}
        assert set(cat["ended"]) == {AID2, AID} and cat["complete"] is False
        c = _Client([page(ended=[e1], nxt="cur1"), page(ended=[e2], nxt="cur2"), page(ended=[e3])])
        cat, why = zc.fetch(c, SESS, {"tids": {"call_e3"}})
        assert why == "ok" and len(c.calls) == 3 and cat["complete"] is True
        assert [x[1].get("endedCursor") for x in c.calls] == [None, "cur1", "cur2"]

    def test_pages_stop_at_the_limit(self):
        pages = [page(ended=[end("agent_%08d-0000-4000-8000-000000000003" % i, "call_%d" % i, at=9000 - i)],
                      nxt="c%d" % i) for i in range(8)]
        c = _Client(pages)
        cat, why = zc.fetch(c, SESS, {"aids": {"agent_never00000-0000-4000-8000-000000000009"}})
        assert why == "ok" and len(c.calls) == zc.MAX_PAGES
        assert cat["complete"] is False and len(cat["ended"]) == zc.MAX_PAGES, "只为把要裁定的取全，不为翻完历史"

    def test_pages_stop_when_the_time_is_spent(self, monkeypatch):
        """翻页花完了预算就停在当前这一页：这一路持着读模型的锁，不能让 /agents 那一拍等到 5 × 1.5 秒。"""
        class _Clock(object):
            t = 0.0

            def monotonic(self):
                return self.t

            def time(self):
                return 1.0
        slow = _Clock()
        monkeypatch.setattr(zc, "time", slow)
        pages = [page(ended=[end(AID2, "call_e1", at=9000)], nxt="c1"),
                 page(ended=[end("agent_cccccccc-0000-4000-8000-000000000003", "call_e2", at=8000)], nxt="c2"),
                 page(ended=[end(AID, "call_e3", at=7000)])]

        class _Slow(_Client):                       # 基座每一页都要 0.6 秒才回
            def call(self, method, params=None, timeout=None):
                out = super(_Slow, self).call(method, params, timeout)
                slow.t += 0.6
                return out
        c = _Slow(list(pages))
        cat, why = zc.fetch(c, SESS, {"aids": {AID}})
        assert why == "ok" and len(c.calls) == 2, "第二页回来已经花了 1.2 秒：第三页不取了"
        assert set(cat["ended"]) == {AID2, "agent_cccccccc-0000-4000-8000-000000000003"}
        assert cat["complete"] is False, "没翻完就说没翻完：要裁定的条目这一拍没有目录可依"
        slow.t = -1000.0
        c = _Client(list(pages))                    # 基座很快：照常翻到它
        cat, why = zc.fetch(c, SESS, {"aids": {AID}})
        assert why == "ok" and len(c.calls) == 3 and cat["complete"] is True

    def test_nothing_to_rule_means_one_page(self):
        c = _Client([page(ended=[end()], nxt="cur1"), page(ended=[end(AID2, "c2")])])
        cat, why = zc.fetch(c, SESS)
        assert why == "ok" and len(c.calls) == 1 and cat["complete"] is False

    def test_errors_are_split_into_unsupported_and_unavailable(self):
        for code in (-32004, -32602, -32603, "timeout", "closed", "write"):
            c = _Client(err=ZcodeProtoError(code, "x", method=zc.METHOD))
            assert zc.fetch(c, SESS) == (None, "unavailable"), code
        c = _Client(err=ZcodeProtoError(-32601, "Method not found", method=zc.METHOD))
        assert zc.fetch(c, SESS) == (None, "unsupported")
        c = _Client(err=ValueError("替身抛了别的"))
        assert zc.fetch(c, SESS) == (None, "unavailable"), "不认识的异常也只算拿不到"

    def test_a_failure_on_a_later_page_loses_the_whole_answer(self):
        c = _Client([page(ended=[end(AID2, "c1")], nxt="cur1"),
                     ZcodeProtoError("timeout", "slow", method=zc.METHOD)])
        cat, why = zc.fetch(c, SESS, {"aids": {AID}})
        assert (cat, why) == (None, "unavailable")

    def test_the_key_ignores_when_the_catalog_was_taken(self):
        ca = zc.fetch(_Client([page(running=[run()])]), SESS)[0]
        cb = zc.fetch(_Client([page(running=[run()])]), SESS)[0]
        cb["at"] += 12345
        assert zc.key(ca) == zc.key(cb), "取回时刻不进键：内容没变就是没变"
        cb2 = _Client([page(running=[run(status="blocked")])])
        assert zc.key(zc.fetch(cb2, SESS)[0]) != zc.key(ca), "状态变了键就得变"
        assert zc.key(None) is None

    def test_the_key_follows_every_field_the_projection_reads(self):
        """投影读了结束时刻、调用号→代理号、取全与否：它们变了投影就得重算，键都得跟着变。"""
        def key_of(pg):
            return zc.key(zc.fetch(_Client([pg]), SESS)[0])

        base = key_of(page(ended=[end(at=5000)]))
        assert key_of(page(ended=[end(at=6000)])) != base, "结束时刻"
        assert key_of(page(ended=[end(at=5000)], nxt="c1")) != base, "没取全"
        assert key_of(page(ended=[end(at=5000, tid="call_other0000001")])) != base, "调用号"
        assert key_of(page(ended=[end(AID2, TID, at=5000)])) != base, "代理号"
        no_tool = [page(ended=[end(at=5000, tid="")]), page(ended=[end(AID2, "", at=5000)])]
        assert key_of(no_tool[1]) != key_of(no_tool[0]), "代理号：没有调用号可认的时候只能靠它"
        assert key_of(page(ended=[end(at=5000, summary="ANOTHER")])) != base, "结论：投影拿它当条目的结论"


# ---------------------------------------------------------------- 投影：目录怎么合进判定链


def _dispatch(tid=TID, bg=True, ts=1000, i=0):
    return {"kind": "dispatch", "tid": tid, "type": "probe-auditor", "desc": "Probe", "prompt1": "p",
            "bg": bg, "ts": ts, "aid": "", "child": "", "i": i}


def _ack(tid=TID, ts=1100, i=1):
    return {"kind": "result", "tid": tid, "text": ACK, "is_error": False, "ts": ts, "i": i}


def _send(tid="call_send00000001", ts=8000, i=3):
    return {"kind": "send", "tid": tid, "to": AID, "msg1": "again", "ts": ts, "i": i}


def _notify(tid=TID, ts=6000, i=2, status="completed", summary="NOTIFIED"):
    return {"kind": "notify", "tid": tid, "task_id": AID, "status": status, "summary": summary, "ts": ts, "i": i}


def _tail(status="done", at=5000, summary="TAIL-REPLY"):
    return {"terminal": status != "", "status": status, "summary": summary if status else "",
            "endedAt": at if status else 0, "lastActive": at, "tokens": 0, "toolN": 0}


def _live(alive=True, busy=False):
    """活性。没有时间：判定链不按时间猜。"""
    return {"proc_alive": alive, "busy": busy, "proc_started_ms": 0}


def cat(running=(), ended=(), status="success", done_at=5000, brief=""):
    c = {"at": NOW, "running": {}, "ended": {}, "by_tool": {}, "complete": True}
    for aid in running:
        c["running"][aid] = {"aid": aid, "child": "", "status": "running", "tid": TID}
        c["by_tool"][TID] = aid
    for aid in ended:
        c["ended"][aid] = {"aid": aid, "child": "", "status": status, "doneAt": done_at, "tid": TID,
                           "brief": brief}
    return c


def _one(facts, **kw):
    proj = SP.project(facts, **kw)
    return proj["agents"].get(AID), proj


class TestProjectCatalog(object):

    def test_catalog_running_wins_over_every_inference(self):
        """运行时被回收后子会话停在半路：它的最后一轮早就收尾了，光凭库会落成完成。基座的目录说它在跑。"""
        facts = [_dispatch(), _ack()]
        tail = _tail("done", at=5000, summary="上一轮的回复")
        old, _ = _one(facts, child_states={AID: tail}, liveness=_live())
        assert old["status"] == "done" and old["brief"] == "上一轮的回复", "对照组：只凭库是这样"
        e, _ = _one(facts, child_states={AID: tail}, liveness=_live(), catalog=cat(running=[AID]))
        assert (e["status"], e["doneAt"], e["brief"]) == ("running", 0, ""), "在跑以目录为准，上一轮的回复不当结论"

    @pytest.mark.parametrize("state", ["running", "waiting", "blocked"])
    def test_every_running_state_of_the_catalog_counts_as_running(self, state):
        c = cat(running=[AID])
        c["running"][AID]["status"] = state
        e, _ = _one([_dispatch(), _ack()], child_states={AID: _tail("done")}, liveness=_live(), catalog=c)
        assert e["status"] == "running"

    def test_catalog_running_does_not_revive_a_notified_final_state(self):
        facts = [_dispatch(), _ack(), _notify()]
        e, _ = _one(facts, liveness=_live(), catalog=cat(running=[AID]))
        assert (e["status"], e["brief"]) == ("done", "NOTIFIED"), "通知已经落下的终态不因目录的旧快照翻回去"
        facts = [_dispatch(), _ack(), _notify(status="stopped", summary="STOPPED")]
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], status="success", done_at=9999))
        assert (e["status"], e["brief"], e["doneAt"]) == ("stopped", "STOPPED", 6000), \
            "通知落下的终态也不被目录的另一种终态盖：库里的是确定性事实"

    def test_catalog_ended_status_map(self):
        facts = [_dispatch(), _ack()]
        for status, want in (("success", "done"), ("failed", "err"), ("cancelled", "stopped")):
            e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], status=status, done_at=7777))
            assert (e["status"], e["doneAt"]) == (want, 7777), status
            assert not e.get("lost") and not e.get("deadEvi"), status
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], status="lost", done_at=7777))
        assert (e["status"], e["lost"], e["deadEvi"], e["doneAt"]) == ("interrupted", True, True, 7777), \
            "lost 对位本模块判死的口径：deadEvi 让前端当场落定"

    def test_catalog_lost_beats_the_child_tail(self):
        facts = [_dispatch(), _ack()]
        e, _ = _one(facts, child_states={AID: _tail("done", summary="上一轮的回复")}, liveness=_live(),
                    catalog=cat(ended=[AID], status="lost", brief="上一轮的回复"))
        assert (e["status"], e["lost"], e["deadEvi"]) == ("interrupted", True, True)
        assert e["brief"] == "", "停在半路之前那一轮的回复不是结论：lost 时目录给的那段也不补"
        e, _ = _one(facts, child_states={AID: _tail("done")}, liveness=_live(),
                    catalog=cat(ended=[AID], status="lost"))
        assert e["status"] == "interrupted", \
            "子会话上一轮早就收尾、光凭库会落成完成：运行时已经把它忘了，照样是 lost"

    def test_the_cached_catalog_does_not_overrule_a_dead_runtime(self):
        """进程不在、运行时被卸的那一拍还能拿到的目录只是缓存：它说在跑不作数，在飞的照样判死。"""
        facts = [_dispatch(), _ack()]
        run = cat(running=[AID])
        e, _ = _one(facts, liveness=_live(alive=False), catalog=run)
        assert (e["status"], e["deadEvi"], e["lost"]) == ("interrupted", True, True)
        e, _ = _one(facts, liveness=_live(), catalog=run)
        assert (e["status"], "deadEvi" in e) == ("running", False), "对照：进程在、运行时在，目录说了算"
        gone = dict(_live(), runtime_gone=True)
        e, _ = _one(facts, liveness=gone, catalog=run)
        assert (e["status"], e["deadEvi"]) == ("interrupted", True)
        e, _ = _one(facts, liveness=gone, catalog=cat(ended=[AID], status="success", done_at=7777))
        assert e["status"] == "interrupted", "缓存里的终态同样不作数：按进程不在办"

    def test_catalog_brief_comes_from_the_catalog_unless_a_notification_said_more(self):
        facts = [_dispatch(), _ack()]
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], brief="FROM-CATALOG"))
        assert (e["status"], e["brief"]) == ("done", "FROM-CATALOG")
        e, _ = _one(facts, liveness=_live(),
                    catalog=cat(ended=[AID], status="failed", done_at=7777, brief="FROM-CATALOG"))
        assert (e["status"], e["brief"], e["doneAt"]) == ("err", "FROM-CATALOG", 7777)
        facts2 = [_dispatch(), _ack(), _notify(summary="NOTIFIED")]
        e, _ = _one(facts2, liveness=_live(), catalog=cat(ended=[AID], brief="FROM-CATALOG"))
        assert e["brief"] == "NOTIFIED", "通知的结论先到：目录不盖它"

    def test_an_ended_entry_without_a_time_takes_the_last_activity(self):
        """启动确认不是终态、不推进最后动静的时刻：目录没给结束时刻时退回的就是派发那一刻。"""
        e, _ = _one([_dispatch(), _ack()], liveness=_live(), catalog=cat(ended=[AID], done_at=0))
        assert (e["status"], e["doneAt"]) == ("done", 1000)

    def test_catalog_end_older_than_the_last_send_is_ignored(self):
        """续派开了新轮，目录快照里还是上一轮的终态：分得出先后的按先后，分不出的不落。"""
        facts = [_dispatch(), _ack(), _send(ts=8000)]
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], done_at=7000))
        assert e["status"] == "running" and e["rounds"] == 2, "终态早于续派：上一轮的"
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], done_at=8000))
        assert e["status"] == "running", "同一毫秒也按上一轮的办：续派只会发生在它结束之后"
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], done_at=0))
        assert e["status"] == "running", "分不出先后：不拿它落新轮"
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], done_at=9000))
        assert (e["status"], e["doneAt"]) == ("done", 9000), "终态晚于续派：这一轮的"

    def test_no_catalog_keeps_the_old_chain(self):
        facts = [_dispatch(), _ack(), _send(ts=8000)]
        tail = {AID: _tail("done")}
        kw = dict(child_states=tail, liveness=_live())
        a = SP.project(facts, catalog=None, **kw)
        b = SP.project(facts, **kw)
        c = SP.project(facts, catalog={}, **kw)
        assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        assert json.dumps(a, sort_keys=True) == json.dumps(c, sort_keys=True), "空目录与没有目录一样：只凭库判"

    def test_an_agent_missing_from_the_catalog_changes_nothing(self):
        facts = [_dispatch(), _ack()]
        e, _ = _one(facts, child_states={AID: _tail("done")}, liveness=_live(),
                    catalog=cat(ended=[AID2], status="lost"))
        assert e["status"] == "done", "目录里没有它（分页没翻到、子会话还没落库）不算任何信息"

    def test_identity_from_the_catalog_arrives_through_external_links(self):
        """前台在跑时块还没结算、库里没有身份：目录按调用号给出代理号，条目就挂在代理号上。"""
        facts = [_dispatch("call_fg000000001", bg=False, ts=NOW - 30000)]
        c = cat(running=[AID])
        c["by_tool"] = {"call_fg000000001": AID}
        e, proj = _one(facts, liveness=_live(busy=True), external_links=c["by_tool"], catalog=c)
        assert set(proj["agents"]) == {AID} and proj["tidMap"] == {"call_fg000000001": AID}
        assert (e["agentId"], e["found"], e["status"]) == (AID, True, "running")
        assert "bg" not in e

    @pytest.mark.parametrize("text, is_error, want", [
        ("FG-REPORT", False, "done"),
        ("Tool execution was interrupted", True, "interrupted"),
    ])
    def test_the_catalog_does_not_revive_a_foreground_receipt(self, text, is_error, want):
        """前台回执已经落库（这一趟结束了），而这一拍用的目录还是节流之前问到的那一份、说它在跑：
        不翻回运行中，与没有目录时一样。"""
        tid = "call_fg0000000002"
        facts = [_dispatch(tid, bg=False, ts=NOW - 30000),
                 {"kind": "result", "tid": tid, "text": text, "is_error": is_error, "ts": NOW - 29000, "i": 1}]
        plain = SP.project(facts, liveness=_live(busy=True))["agents"]["pending:" + tid]
        assert (plain["status"], plain["brief"]) == (want, text), "对照组：只凭库是这样"
        c = cat(running=[AID])
        c["by_tool"] = {tid: AID}
        e, _ = _one(facts, liveness=_live(busy=True), external_links=c["by_tool"], catalog=c)
        assert (e["status"], e["brief"], e["doneAt"]) == (want, text, NOW - 29000)

    def test_an_end_older_than_a_cross_session_resume_does_not_end_the_new_round(self):
        """这一会话的事实里没有首派、只有一条带送达确认的续派（跨会话把旧代理续上）：续派栅栏对它一样生效。"""
        tid = "call_send00000001"
        facts = [{"kind": "send", "tid": tid, "to": AID, "msg1": "again", "ts": 8000, "i": 0},
                 {"kind": "send_result", "tid": tid, "resumed": AID, "ok": True, "ts": 8060, "i": 1}]
        e, proj = _one(facts, liveness=_live(), catalog=cat(ended=[AID], done_at=7000))
        assert list(proj["agents"]) == [AID] and (e["status"], e["rounds"], e["tids"]) == ("running", 1, []), \
            "目录的终态早于续派：上一轮的"
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], done_at=9000))
        assert (e["status"], e["doneAt"]) == ("done", 9000), "终态晚于续派：这一轮的"

    def test_an_end_from_the_catalog_moves_the_last_activity_too(self):
        """通知与尾探两条路落终态时都把最后动静推到结束时刻：目录这一路也一样，且不倒退。"""
        facts = [_dispatch(ts=1000), _ack(ts=1100)]
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], done_at=7777))
        assert (e["doneAt"], e["lastActive"]) == (7777, 7777)
        e, _ = _one(facts, liveness=_live(), catalog=cat(ended=[AID], done_at=500))
        assert (e["doneAt"], e["lastActive"]) == (500, 1000), "结束时刻早于已有的最后动静：保持"


# ---------------------------------------------------------------- 事件判据与接线


def ev(typ, payload, sid=SESS):
    return ("session/event", {"sessionId": sid, "type": typ, "payload": payload})


class TestCatalogEvent(object):

    @pytest.mark.parametrize("method, params", [
        ev("session.updated", {"agentId": AID, "childSessionId": CHILD, "status": "running"}),
        ev("session.updated", {"agentId": AID, "childSessionId": CHILD, "status": "completed",
                               "totalTokens": 1, "totalDurationMs": 2}),
        ev("session.updated", {"taskKind": "subagent", "taskId": AID, "status": "running", "parked": True}),
        ev("session.updated", {"taskKind": "subagent", "taskId": AID, "status": "running", "blocked": True}),
        ev("tool.updated", {"toolName": "Agent", "kind": "scheduled"}),
        ev("tool.updated", {"toolName": "Task", "kind": "result"}),
        ev("tool.updated", {"toolName": "subagent"}),
        ev("tool.updated", {"toolName": "SendMessage"}),
        ("session/event", {"type": "session.updated", "payload": {"agentId": AID, "childSessionId": CHILD}}),
    ])
    def test_subagent_lifecycle_events_are_catalog_events(self, method, params):
        assert rm.catalog_event(method, params, SESS) is True

    @pytest.mark.parametrize("method, params", [
        ev("session.updated", {"agentId": AID, "childSessionId": CHILD}, sid="sess_other"),
        ev("tool.updated", {"toolName": "Bash", "kind": "started", "source": "subagent", "agentId": AID,
                            "childSessionId": CHILD, "childToolCallId": "c1", "parentToolCallId": TID}),
        ev("tool.updated", {"toolName": "Agent", "kind": "scheduled", "source": "subagent", "agentId": AID,
                            "childSessionId": CHILD, "childToolCallId": "c9", "parentToolCallId": TID}),
        ev("tool.updated", {"toolName": "Bash", "kind": "result"}),
        ev("session.updated", {"modelSelection": {"providerId": "zhipu", "modelId": "glm-5.3-flash"}}),
        ev("session.updated", {"taskKind": "bash", "taskId": "bash_1", "status": "running"}),
        ev("session.updated", {"taskKind": "workflow", "taskId": "wf_1"}),
        ev("turn.completed", {"agentId": AID}),
        ev("tool.updated", "nope"),
        ev("tool.updated", None),
        ("state.updated", {"sessionId": SESS, "reason": "prompt_completed"}),
        ("session/event", "nope"),
        ("session/event", None),
    ])
    def test_nothing_else_is_a_catalog_event(self, method, params):
        assert rm.catalog_event(method, params, SESS) is False

    def test_a_catalog_event_marks_the_model_of_that_session_only(self):
        other = "harness00000000000000000000000002"
        m = rm.SubagentReadModel(SID, projects_root="no-such-root")
        m2 = rm.SubagentReadModel(other, projects_root="no-such-root")
        rm._models.update({SID: m, other: m2})
        try:
            rm.note_catalog_event(SID, *ev("session.updated", {"taskKind": "subagent", "taskId": AID}))
            assert (m._cat_dirty, m2._cat_dirty) == (True, False)
            m._cat_dirty = False
            rm.note_catalog_event(SID, *ev("tool.updated", {"toolName": "Bash"}))
            assert m._cat_dirty is False, "不是目录事件不动标记"
        finally:
            rm._models.pop(SID, None)
            rm._models.pop(other, None)

    def test_a_session_without_a_model_is_not_given_one(self):
        sid = "harness00000000000000000000000003"
        rm._models.pop(sid, None)
        rm.note_catalog_event(sid, *ev("session.updated", {"taskKind": "subagent"}))
        assert sid not in rm._models, "还没被查询过的会话不建读模型：头一回查询本来就会去问"

    def test_the_event_entry_of_the_session_marks_the_catalog_even_while_muted(self):
        """会话层把每条基座通知先交给这个入口（在静默分支之前）：静默期间子代理照样起停。"""

        class _S(object):
            _zc = None
            _ztr = None
            sid = SID
            session_id = SESS
            _mute_until_send = True
            _command_done = None

            def _note_command_event(self, method, params):
                pass

        from src.harness.session import HarnessSession
        m = rm.SubagentReadModel(SID, projects_root="no-such-root")
        rm._models[SID] = m
        try:
            HarnessSession._on_zcode_event(_S(), None, *ev("session.updated", {"taskKind": "subagent",
                                                                             "taskId": AID}))
            assert m._cat_dirty is True
            m._cat_dirty = False
            HarnessSession._on_zcode_event(_S(), None, *ev("tool.updated", {"toolName": "Read"}))
            assert m._cat_dirty is False, "不是目录事件不动标记"
            HarnessSession._on_zcode_event(
                _S(), None, *ev("session.updated", {"taskKind": "subagent"}, sid="sess_other"))
            assert m._cat_dirty is False, "别的会话的事件不记到这条会话上"
        finally:
            rm._models.pop(SID, None)


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    pass
