# -*- coding: utf-8 -*-
"""routes.py 里三处与子代理读源有关的接线（子代理读源第一轮审计留在路由这一侧的三项）：

  · /v4/stream 的子 topic：换过基座的会话点开一个早已结束的子代理（子投影被回收过、进程也不在），
    首帧快照就带着它的过程行——原先取投影的那一步排在物化之前，取到零行的临时实例，首帧空白，
    要等循环里越窗补快照（约 5 秒）才出内容；
  · /subagent_tail：归基座管的会话读物化文件，主窗里运行中的子代理卡才有那一行实时摘要；
  · 删会话时物化文件的进程内记录（每个子代理全部行的 uuid）跟着丢。

造库与写消息的辅助来自 test_zcode_subagents（子代理读源那边的测试辅助，这里只借用）。库在沙箱里，
不起 watcher 线程、不起任何进程。
"""
import io
import json
import os
import re
import time

import pytest
from flask import Flask

from src.harness import consts, routes as rt, subagent_readmodel as rm, subagent_watch as w, v4hub
from src.harness import zcode_subagents as zs
from tests.test_zcode_subagents import (AID, CHILD, SESS, SID, Db, _child_first_round, _dispatch,
                                        notification, text_part)

OTHER = "keepme000000000000000000000047"


def zl_tool_root():
    from src.harness import zcode_launch_cfg as zl
    return zl.tool_root()


class _Proc(object):
    def __init__(self, alive):
        self.alive = alive

    def poll(self):
        return None if self.alive else 1


class _Sess(object):
    """会话对象的替身：路由、读模型与 watcher 只认这几个属性。"""

    def __init__(self, sid, session_id, alive=False, started_ms=None, engine="zcode"):
        self.sid, self.session_id = sid, session_id
        self.lineage = []
        self.alive = alive
        self._proc = _Proc(alive)
        self._proc_started_ms = started_ms
        self.engine = engine
        self.closed = 0

    def close(self):
        self.closed += 1


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """本文件写盘：先过隔离闸门。"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    """一套干净的现场：时间以现在为基点（投影的新鲜度看真实时钟），库在沙箱里，会话进程已不在。"""
    import tests.test_zcode_subagents as base
    now = int(time.time() * 1000)
    monkeypatch.setattr(base, "T0", now - 30000)
    db = Db(tmp_path)
    db.wire(monkeypatch)
    s = _Sess(SID, SESS, started_ms=now - 120000)
    with consts._sessions_lock:
        consts._sessions[SID] = s
    monkeypatch.setattr(rt, "_ensure_gc", lambda: None)       # 不起 watcher 线程：该推的由用例亲手推
    app = Flask("test_zcode_subagent_routes")
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    yield db, s, base, app.test_client()
    try:
        db.con.close()
    except Exception:
        pass
    w._zsig.clear()
    w._offsets.clear()
    v4hub.v4_drop_session(SID)
    with v4hub._lock:                      # 订阅意向是进程级的表，不随会话出册：留到下一条就是串场
        v4hub._sub_wanted[:] = [k for k in v4hub._sub_wanted if k[0] != SID]
    with consts._sessions_lock:
        consts._sessions.pop(SID, None)
    zs.forget()
    rm._models.pop(SID, None)


def _finished(db):
    """子代理跑完：子会话首轮收尾，完成通知到了父会话。"""
    _child_first_round(db)
    db.turn(CHILD, "turn_1", "u1", started=db and _T0() + 1090, completed=_T0() + 2700, tokens=6181)
    db.touch(CHILD, _T0() + 2700)
    db.commit()
    at = _T0() + 40000
    db.msg("m_notify", SESS, "user", at, [text_part(notification(AID, "call_b847a2557e0c4d1f8c038df1",
                                                              result="SHADOW-1"), at)],
           kind="background_notification", origin="agent_runtime", synthetic=True, vis="model-only")


def _T0():
    import tests.test_zcode_subagents as base
    return base.T0


def _kinds(sid, aid):
    return [r.get("kind") for r in v4hub.v4_sub_feed(sid, aid, None).snap["rows"]]


def _first_frame(resp):
    """流的第一批：ack 与首帧同批写出。返回 (ack, frame)。读到就关流，不等后面的无限循环。"""
    assert resp.status_code == 200, resp.status_code
    buf = b""
    try:
        for chunk in resp.response:
            buf += chunk if isinstance(chunk, bytes) else chunk.encode()
            if b"event:frame" in buf and buf.endswith(b"\n\n"):
                break
    finally:
        resp.close()
    ack = frame = None
    for block in buf.decode("utf-8", "replace").split("\n\n"):
        lines = block.splitlines()
        if not lines:
            continue
        data = json.loads(next(x[6:] for x in lines if x.startswith("data: ")))
        if lines[0] == "event:ack":
            ack = data
        elif lines[0] == "event:frame":
            frame = data
    return ack, frame


# ================================================================= /v4/stream 子 topic：首帧


def test_a_cold_subagent_pane_opens_with_its_rows_in_the_first_frame(env):
    """点开一个早已结束的子代理：首帧快照就带着它这一趟的过程行与结论。订阅的准备交出的是在册的
    正式投影，不是物化之前取到的那个零行临时实例。"""
    db, s, base, client = env
    _dispatch(db)
    _finished(db)
    assert not os.path.isfile(zs.materialized_path(SID, AID)), "窗格没开过：还没物化"
    resp = client.get("/api/harness/v4/stream?sid=%s&topic=sub:%s" % (SID, AID))
    ack, frame = _first_frame(resp)
    assert (ack["mode"], frame["kind"]) == ("snapshot", "snapshot")
    rows = frame["snapshot"]["rows"]
    assert [r.get("kind") for r in rows] == ["user_input", "reasoning", "assistant_text"]
    assert rows[-1]["text"].startswith("reply of the first round")
    assert frame["snapshot"]["state"]["done"] and frame["snapshot"]["state"]["final"] == "reply of the first round"
    assert ack["inc"] == v4hub.v4_sub_feed(SID, AID, None).incarnation, "ack 报的是在册那个实例的身份"


def test_a_base_agent_id_with_hyphens_can_be_subscribed(env):
    """归基座管的子代理号是 agent_<uuid>，带连字符：订阅主题的校验认得它——原先少认这一个字符，
    那种会话的子窗格订阅一律被拒、整扇打不开。拼不得路径的照旧拒。"""
    db, s, base, client = env
    _dispatch(db)
    _finished(db)
    assert "-" in AID and not re.match(r"^[0-9a-zA-Z_:.]{4,128}$", AID), "对照：原来的校验拒的就是这种号"
    assert client.get("/api/harness/v4/stream?sid=%s&topic=sub:%s" % (SID, AID)).status_code == 200
    for bad in ("ab", "abcd", "a/b", "a%5Cb", "a%20b", "a:b", "a.b", "x" * 65, "x" * 129, "%2e%2e"):
        assert client.get("/api/harness/v4/stream?sid=%s&topic=sub:%s" % (SID, bad)).status_code == 400, bad


def test_the_subscription_hands_out_the_registered_feed_not_the_empty_temporary_one(env):
    """准备工作交出的引用就是注册表里那个有内容的实例——现场是冷的：物化文件还没有、正式投影没在册
    （点开一个早已结束的子代理就是这样）。先取投影再对账的话交出去的是零行的临时实例：对账建出的是
    另一个对象，手里这个还是空的。"""
    db, s, base, client = env
    _dispatch(db)
    _finished(db)
    stale = v4hub.v4_sub_feed(SID, AID, [], acquire=False)
    assert stale.snap["rows"] == [] and not v4hub.v4_sub_has(SID, AID), "对照：正式投影还没在册"
    got = rt._v4_sub_feed_for_stream(s, AID)
    assert v4hub.v4_sub_has(SID, AID), "准备工作里对账了一轮"
    assert got is not stale and got is v4hub.v4_sub_feed(SID, AID, None)
    assert [r.get("kind") for r in got.snap["rows"]] == ["user_input", "reasoning", "assistant_text"]


def test_a_subagent_that_has_not_produced_rows_yet_still_opens_empty_and_fills_in_later(env):
    """子代理刚派出去、子会话还没有一行：没有东西可物化，首帧是空的（这时的空白是真的没有内容）；
    之后它出了行，订阅这边照旧拿得到。"""
    db, s, base, client = env
    _dispatch(db)
    resp = client.get("/api/harness/v4/stream?sid=%s&topic=sub:%s" % (SID, AID))
    _ack, frame = _first_frame(resp)
    assert frame["snapshot"]["rows"] == []
    _child_first_round(db)
    db.commit()
    w.push_paths_once(s, AID, [])
    assert _kinds(SID, AID) == ["user_input", "reasoning", "assistant_text"]


def test_a_session_with_real_transcripts_keeps_hydrating_from_the_file_first(env, tmp_path, monkeypatch):
    """归 CLI 管的会话（有真转写）：顺序不变——先整读转写建投影，再对账补间隙。首帧带着整份转写。"""
    from src.harness import claude_default as cd
    db, s, base, client = env
    old_sid, old_sess, old_agent = "hclaude000001", "a17324c0725555d99c1a7b2c3", "agentabc12345"
    home = tmp_path / "home"
    proj = home / ".claude" / "projects" / "proj-x" / old_sess
    (proj / "subagents").mkdir(parents=True)
    (home / ".claude" / "projects" / "proj-x" / (old_sess + ".jsonl")).write_text("{}\n", encoding="utf-8")
    now = int(time.time() * 1000)
    rows = [{"type": "assistant", "uuid": "x%d" % i, "timestamp": now, "message": {
        "content": [{"type": "text", "text": "转写第 %d 行" % i}]}} for i in range(3)]
    with open(os.path.join(str(proj / "subagents"), "agent-" + old_agent + ".jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    old = _Sess(old_sid, old_sess, engine=None)
    with consts._sessions_lock:
        consts._sessions[old_sid] = old
    try:
        resp = client.get("/api/harness/v4/stream?sid=%s&topic=sub:%s" % (old_sid, old_agent))
        _ack, frame = _first_frame(resp)
        assert [r["text"] for r in frame["snapshot"]["rows"]] == ["转写第 %d 行" % i for i in range(3)]
    finally:
        with consts._sessions_lock:
            consts._sessions.pop(old_sid, None)
        v4hub.v4_drop_session(old_sid)
        with v4hub._lock:
            v4hub._sub_wanted[:] = [k for k in v4hub._sub_wanted if k[0] != old_sid]
        w._offsets.clear()


# ================================================================= /subagent_tail


def _tail(client, agent=AID, offset=0):
    return client.get("/api/harness/subagent_tail?sid=%s&agent=%s&offset=%d" % (SID, agent, offset)).get_json()


def test_subagent_tail_reads_the_materialized_file_of_a_base_session(env):
    """归基座管的会话：尾读读的是物化文件——还没物化过的这一拍现物化，之后只吐新增的完整行。"""
    db, s, base, client = env
    _dispatch(db)
    _finished(db)
    assert not os.path.isfile(zs.materialized_path(SID, AID))
    j = _tail(client)
    assert (j["ok"], j["found"]) == (True, True) and j["offset"] > 0
    rows = [json.loads(x) for x in j["text"].splitlines() if x.strip()]
    assert [r["type"] for r in rows] == ["user", "assistant", "assistant", "result"]
    assert rows[2]["message"]["content"][0]["text"] == "reply of the first round"
    assert j["offset"] == os.path.getsize(zs.materialized_path(SID, AID))
    # 没有新增：offset 原样回来
    again = _tail(client, offset=j["offset"])
    assert (again["found"], again["text"], again["offset"]) == (True, "", j["offset"])
    # 子会话又长了一轮：只吐新出来的行
    at = base.T0 + 60000
    db.msg("u2", CHILD, "user", at, [text_part("again", 0)], kind="user_prompt")
    db.msg("a2", CHILD, "assistant", at + 100, [text_part("second reply", 0)], kind="assistant_response",
           completed=at + 500)
    db.commit()
    w.push_paths_once(s, AID, [])
    grown = _tail(client, offset=j["offset"])
    new = [json.loads(x) for x in grown["text"].splitlines() if x.strip()]
    assert [r["type"] for r in new] == ["user", "assistant"] and new[-1]["message"]["content"][0]["text"] == \
        "second reply"
    assert grown["offset"] == os.path.getsize(zs.materialized_path(SID, AID))


def test_subagent_tail_reads_the_newest_generation_of_a_materialized_file(env, monkeypatch):
    """换过代的子代理：库里的行与基础文件对不上时另起一代（agent-<号>.N.jsonl），旧文件还在但不再往后写。
    尾读读的是当前这一代——只认基础文件的话，主窗那一行的实时摘要停在换代前的内容。"""
    db, s, base, client = env
    _dispatch(db)
    _finished(db)
    first = _tail(client)
    base_path = zs.materialized_path(SID, AID)
    assert first["found"] and os.path.isfile(base_path), "先物化出基础文件"
    with io.open(base_path, "rb") as f:
        old = f.read()
    extra = (json.dumps({"type": "assistant", "message": {
        "content": [{"type": "text", "text": "after the rotation"}]}}) + "\n").encode("utf-8")
    # 换代：新一代从头写，带着基础文件里没有的一行
    gen2 = base_path[:-len(".jsonl")] + ".2.jsonl"
    with io.open(gen2, "wb") as f:
        f.write(old + extra)
    j = _tail(client)
    rows = [json.loads(x) for x in j["text"].splitlines() if x.strip()]
    assert rows[-1]["message"]["content"][0]["text"] == "after the rotation", "读到的是新一代的尾巴"
    assert j["offset"] == os.path.getsize(gen2), "offset 记在当前这一代上"
    again = _tail(client, offset=j["offset"])
    assert (again["found"], again["text"], again["offset"]) == (True, "", j["offset"]), "没有新增"
    # 再换一代：序号最大的那个是当前代（按数值比，10 在 2 之后），旧的 .2 不再动
    gen10 = base_path[:-len(".jsonl")] + ".10.jsonl"
    with io.open(gen10, "wb") as f:
        f.write(extra * 2)
    assert _tail(client)["offset"] == os.path.getsize(gen10)
    # 对照：只认基础文件（原先的做法）——读到的是换代前的内容，同一组断言必须翻红
    def _only_base(sid, agent):
        p = zs.materialized_path(sid, agent)
        return p if p and os.path.isfile(p) else None

    def _reads_the_new_one():
        got = [json.loads(x) for x in _tail(client)["text"].splitlines() if x.strip()]
        last = (((got[-1].get("message") or {}).get("content") or [{}])[0] or {}).get("text")
        assert last == "after the rotation", "没读到新一代的尾巴"

    with monkeypatch.context() as m:
        m.setattr(rt, "_zcode_materialized_current", _only_base)
        try:
            _reads_the_new_one()
        except AssertionError as e:
            assert "没读到新一代的尾巴" in str(e), "对照翻红的原因不对：" + str(e)
        else:
            raise AssertionError("对照未翻红：只认基础文件时也读到了新一代")
    os.remove(gen10)
    assert _tail(client)["offset"] == os.path.getsize(gen2), "没有 .10 了：当前代回到 .2"
    # 序号不是数字的不算一代
    with io.open(base_path[:-len(".jsonl")] + ".bak.jsonl", "wb") as f:
        f.write(extra)
    assert _tail(client)["offset"] == os.path.getsize(gen2), ".bak 不是一代"


def test_subagent_tail_for_an_unknown_agent_of_a_base_session_still_says_not_found(env):
    """库里没有这个子代理：不建目录、不建文件，照旧 found:false（前端下一拍再试）。代理号拼不得路径同理。"""
    db, s, base, client = env
    _dispatch(db)
    _finished(db)
    for bad in ("agent_nosuch00000000000000000000", "agent_../evil"):
        if "../" in bad:
            assert _tail(client, bad)["ok"] is False, "代理号非法：400 的口径"
            continue
        j = _tail(client, bad)
        assert (j["ok"], j["found"], j["text"]) == (True, False, "")
    assert not os.path.exists(os.path.join(zl_tool_root(), "sessions", "harness00000000000000000000000002"))


def test_subagent_tail_leaves_a_cli_session_on_its_transcripts(env, tmp_path, monkeypatch):
    """归 CLI 管的会话照旧：只认 ~/.claude/projects 下的候选，没有就 found:false，不去碰会话目录。"""
    db, s, base, client = env
    _dispatch(db)
    _finished(db)
    cli = _Sess("hclaude000002", "a17324c0725555d99c1a7b2c3", engine=None)
    with consts._sessions_lock:
        consts._sessions[cli.sid] = cli
    try:
        assert (_tail_for(client, cli.sid))["found"] is False
    finally:
        with consts._sessions_lock:
            consts._sessions.pop(cli.sid, None)


def _tail_for(client, sid, agent=AID, offset=0):
    return client.get("/api/harness/subagent_tail?sid=%s&agent=%s&offset=%d" % (sid, agent, offset)).get_json()


# ================================================================= 删会话


def test_deleting_a_session_drops_its_materialized_file_records(env):
    """删会话：物化文件的进程内记录跟着丢（文件随会话目录删了），别的会话的记录不动。"""
    db, s, base, client = env
    _dispatch(db)
    _finished(db)
    w.push_paths_once(s, AID, [])
    path = zs.materialized_path(SID, AID)
    assert os.path.isfile(path) and path in zs._files and zs._files[path]["uuids"]
    other = os.path.join(zl_tool_root(), "sessions", OTHER, zs.SUBDIR, "agent-other00000001.jsonl")
    zs._files[other] = {"size": 0, "uuids": []}
    try:
        got = rt._delete_one(SID)
        assert got is s and s.closed == 1
        assert path not in zs._files and other in zs._files
    finally:
        zs._files.pop(other, None)
