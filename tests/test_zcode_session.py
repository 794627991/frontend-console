# -*- coding: utf-8 -*-
"""旧会话无感切到基座：会话层与路由的集成用例（zcode_migrate / zcode_store 的接线）。

不起任何进程：常驻基座的三样换成替身（tests/helpers/fake_zcode.py——它记住自己建出来的、续成功
的会话号，订阅不在册的号按真基座回 -32004）；会话库用 tests/helpers/zcode_testdb.py 在沙箱里手搭；
旧转写写在沙箱的 home 下。方案表、档案、备份全在测试隔离的沙箱里。钉住：

  · 旧会话一启动就把历史带给基座：建会话带 importedHistory，标题 / 目录 / 模型都是原有的；之后补
    setModel / setThoughtLevel；订阅与绑定认新会话号；档案立刻落盘（engine / 会话号 / 血统链 /
    迁移时刻）；界面上什么都不说；旧转写一个字节不动
  · 续会话被拒另开之后，订阅用的是新会话号（替身严格：拿旧号订阅会被拒）
  · 带不成历史分两种：后台预起整个不起、会话原样留着、什么都不说；前台消息照发、明说一声
  · alive 等会话接上才置真；后台预起幂等
  · 容量读数：基座会话读库、旧会话照旧读转写；重建会话对象时从库里带一笔
  · 回放：迁过历史的读库（含迁移段）；没迁过而血统链上有旧号的，旧转写那一段与库里的新消息并起来
  · /rewind 请基座退（三种指法），迁移前的历史不开放，旧转写不动；命令的结果取自它那一回合的终态事件
    （session/send 的应答只说「收下了」）、以会话库里的回退记录为准；/rescue 请基座压缩；
    /recoverable 与 /recover 认得会话库里的会话——找回带回模型、方案与迁移时刻，按血统链认领旧转写
"""
import hashlib
import io
import json
import os
import sqlite3
import sys
import threading
import time
import types
import uuid

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import claude_default as cd  # noqa: E402
from src.harness import lifecycle as lf  # noqa: E402
from src.harness import meta as hm  # noqa: E402
from src.harness import routes as rt  # noqa: E402
from src.harness import session as sm  # noqa: E402
from src.harness import transcript as tx  # noqa: E402
from src.harness import zcode_context_breakdown as bdm  # noqa: E402
from src.harness import zcode_migrate as zm  # noqa: E402
from src.harness import zcode_proto as zp  # noqa: E402
from src.harness import zcode_store as zs  # noqa: E402
from src.net import proxy as px  # noqa: E402
from tests.helpers import zcode_testdb as tdb  # noqa: E402

_REAL_KILL = sm.HarnessSession.kill_proc           # boot 不动它；单元测试要真的，收尾时停掉假客户端的看守线程
NEW = "sess_migrated_0001"
OLD = "3dd42dbf-7970470ba0ac053b394f7ce1"
T0 = tdb.T0


def J(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def _wait(pred, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _two_vendors(e):
    """默认方案「智谱」走自家代理入口；「Kimi」是别的方案（与 test_session_launch 同一副）。"""
    e.profiles.write_text(json.dumps({"active": "智谱", "profiles": [
        {"name": "智谱", "provider": "bigmodel",
         "settings": {"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:37349", "ANTHROPIC_AUTH_TOKEN": "sk-glm",
                              "ANTHROPIC_MODEL": "glm-5.3", "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.4",
                              "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}}},
        {"name": "Kimi", "provider": "kimi",
         "settings": {"env": {"ANTHROPIC_BASE_URL": "https://kimi.example.com/anthropic",
                              "ANTHROPIC_AUTH_TOKEN": "sk-kimi", "ANTHROPIC_MODEL": "kimi-k3",
                              "ANTHROPIC_DEFAULT_OPUS_MODEL": "kimi-k3",
                              "ANTHROPIC_DEFAULT_HAIKU_MODEL": "kimi-k2.6"}}},
    ]}, ensure_ascii=False), encoding="utf-8")


def _old_transcript(home, csid, rows):
    d = os.path.join(str(home), ".claude", "projects", "proj-x")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, csid + ".jsonl")
    with io.open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(J(r) + "\n")
    return p


def _two_turns():
    return [
        {"type": "user", "timestamp": "2026-01-01T10:00:00Z", "cwd": "D:\\w", "message": {"content": "记住暗号一"}},
        {"type": "assistant", "timestamp": "2026-01-01T10:00:05Z", "message": {"content": [
            {"type": "text", "text": "已记住"}]}},
        {"type": "user", "timestamp": "2026-01-01T10:01:00Z", "message": {"content": "暗号是什么"}},
        {"type": "assistant", "timestamp": "2026-01-01T10:01:05Z", "message": {"content": [
            {"type": "text", "text": "是暗号一"}]}},
    ]


def _flow(s):
    """会话流里的全部事件。"""
    return s.log.store.snapshot()


def _notes(s):
    return [e for e in _flow(s) if e.get("kind") == "sysnote"]


def _digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


@pytest.fixture(autouse=True)
def _own_config(tmp_path, monkeypatch):
    """本文件用自己的 config.json：增强档的开关读它。"""
    from src import app_state as st
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(cfg))


@pytest.fixture
def boot(tmp_path, monkeypatch, fake_zcode):
    """启动一个会话所需的全部替身。与 test_session_launch 的 boot 同一副，区别是不动 revive_if_dead /
    kill_proc——这里要真的走「查存活 → 起进程」那一段。返回的命名空间里 clients 是起出来的假客户端，
    script 是新建客户端带的剧本。每个用例自己的会话号与档案条目随用例清掉。"""
    from src import app_state as st
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    # 数据目录也每个用例一份：中断 / 退出痕迹（harness_trace.jsonl）按会话号记在数据目录里、回放时
    # 并进来——几个用例共用同一个会话号又共用一份数据目录的话，前面杀过进程，后面用例的回放里
    # 就多出一行「会话进程已结束」，结果随用例的先后顺序变
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setattr(st, "STATE_DIR", str(state))
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    monkeypatch.setattr(px, "ensure_direct_if_proxy_down", lambda why: False)
    monkeypatch.setattr(px, "saved_direct_url", lambda: "https://glm-direct.example.com/anthropic")
    monkeypatch.setattr(rt, "_ensure_gc", lambda: None)
    live = {"ANTHROPIC_BASE_URL": "https://live.example.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": "sk-live", "ANTHROPIC_MODEL": "glm-5.3",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.4",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}
    (home / ".claude" / "settings.json").write_text(json.dumps({"env": live}), encoding="utf-8")
    monkeypatch.setattr(sm, "_read_live_env", lambda: dict(live))
    base = fake_zcode.install(monkeypatch, home)
    ns = types.SimpleNamespace(tmp=tmp_path, home=home, live=live, script=base.script,
                               clients=base.clients, prepares=base.prepares, sids=[],
                               profiles=tmp_path / "profiles.json")
    monkeypatch.setattr(sm.HarnessSession, "_reader_loop", lambda self: None)
    from src.doc import doc_tools as _dt
    monkeypatch.setattr(_dt, "runtime_root", lambda: str(tmp_path / "offline_runtime"))
    cd._last_applied_profile["name"] = None

    def _session(sid=None, **kw):
        s = sm.HarnessSession(sid or uuid.uuid4().hex, **kw)
        ns.sids.append(s.sid)
        return s
    ns.session = _session
    yield ns
    cd._last_applied_profile["name"] = None
    with sm._sessions_lock:
        mine = [s for s in list(sm._sessions.values()) if s.sid in ns.sids]
        for sid in ns.sids:
            sm._sessions.pop(sid, None)
    for s in mine:
        try:
            _REAL_KILL(s)
        except Exception:
            pass
    with hm._meta_lock:
        for sid in ns.sids:
            hm._meta.pop(sid, None)


@pytest.fixture
def client(boot):
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    c = app.test_client()
    c.app = app                     # 多线程发请求的用例各建自己的客户端（test client 本身不是线程安全的）
    return c


def _put(s):
    with sm._sessions_lock:
        sm._sessions[s.sid] = s
    return s


def _reject_import(p):
    """剧本：带 importedHistory 的建会话一律被拒，不带的照常。"""
    if "importedHistory" in p:
        raise zp.ZcodeProtoError(-32602, "importedHistory too large", method="session/create")
    return {"session": {"sessionId": NEW}}


# ================================================================== 迁移

def test_old_session_is_migrated_when_it_starts(boot):
    _two_vendors(boot)
    p = _old_transcript(boot.home, OLD, _two_turns())
    before = _digest(p)
    boot.script["session/create"] = lambda q: {"session": {"sessionId": NEW}, "settings": {}}
    s = boot.session(session_id=OLD, title="旧标题", cwd=str(boot.tmp), model="glm-5.3")
    s.start()

    c = boot.clients[-1]
    create = c.called("session/create")[0]
    imp = create["importedHistory"]
    assert imp["source"] == "claudeCode" and imp["title"] == "旧标题"
    assert [m["content"] for m in imp["messages"]] == ["记住暗号一", "已记住", "暗号是什么", "是暗号一"]
    assert create["workspace"] == {"workspacePath": str(boot.tmp), "workspaceKey": str(boot.tmp)}
    assert create["mode"] == "yolo" and create["model"]["modelId"] == "glm-5.3"
    # 带着历史建会话回来时快照里没有模型选择：不比对、直接落实
    assert c.called("session/setModel") == [{"sessionId": NEW, "model": create["model"]}]
    assert c.called("session/setThoughtLevel") == [{"sessionId": NEW, "thoughtLevel": "medium"}]
    assert c.called("session/subscribe") == [{"sessionId": NEW, "deliveryKind": "desktop-continuous"}]
    assert s._ztr.parent_sid == NEW, "翻译器认的也是新会话号"
    assert c.known == {NEW}

    assert (s.session_id, s.engine, s.lineage) == (NEW, "zcode", [OLD])
    assert s.migrated_at > 0 and s.alive
    assert s.title == "旧标题" and s.cwd == str(boot.tmp) and s.model == "glm-5.3"
    m = hm._meta[s.sid]
    assert (m["session_id"], m["engine"], m["migrated_at"]) == (NEW, "zcode", s.migrated_at)
    assert m["lineage"] == [OLD] and m["title"] == "旧标题"
    assert _notes(s) == [], "迁移成功界面上什么都不说"
    recs = _backup_records(s.sid)
    assert [r["phase"] for r in recs] == ["before", "after"]
    assert recs[0]["meta"]["session_id"] == OLD and recs[1]["old_session_id"] == OLD
    assert recs[1]["session_id"] == NEW and recs[1]["turns"] == 2
    assert _digest(p) == before, "旧转写一个字节不动"


def _backup_path():
    from src.harness import consts
    return os.path.join(os.path.dirname(consts._META_FILE), zm.BACKUP_NAME)


def _backup_records(sid):
    """迁移备份里这条会话的记录（按写入顺序）。"""
    p = _backup_path()
    if not os.path.isfile(p):
        return []
    return [json.loads(x) for x in io.open(p, encoding="utf-8")
            if x.strip() and json.loads(x).get("sid") == sid]


def test_resume_rejected_then_fallback_subscribes_with_the_new_session_id(boot):
    """续会话被拒（基座库里已经没有这个会话）→ 另开一个：订阅必须用新会话号。替身是严格的——拿被拒
    的旧号去订阅，它按真基座回 -32004，start() 就抛了。"""
    boot.script["session/resume"] = _refused(-32004, "Session not found: sess_gone", "session/resume")
    s = boot.session(session_id="sess_gone", cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    c = boot.clients[-1]
    assert c.called("session/resume")[0]["sessionId"] == "sess_gone"
    assert s.session_id == "zc-new-1" and s.lineage == ["sess_gone"] and s.engine == "zcode" and s.alive
    assert [q["sessionId"] for q in c.called("session/subscribe")] == ["zc-new-1"]
    assert c.called("session/setModel") == [], "另开的会话建的时候就把模型带上了"
    assert hm._meta[s.sid]["session_id"] == "zc-new-1"
    assert any("接着开的新会话" in n.get("text", "") for n in _notes(s))


def _refused(code, message, method):
    def _raise(_params):
        raise zp.ZcodeProtoError(code, message, method=method)
    return _raise


def test_the_fake_base_really_rejects_subscribing_an_unknown_session(fake_zcode):
    """上面那条用例的对照：替身对不在册的会话号订阅确实会拒（否则那条用例是假绿）。"""
    c = fake_zcode.FakeZcode(["node"], {}, "D:\\w")
    c.call("session/create", {})
    c.call("session/resume", {"sessionId": "sess_ok"})
    assert c.known == {"zc-new-1", "sess_ok"}
    c.call("session/subscribe", {"sessionId": "sess_ok"})
    with pytest.raises(zp.ZcodeProtoError) as e:
        c.call("session/subscribe", {"sessionId": "sess_stale"})
    assert e.value.code == -32004 and "not found" in str(e.value.message).lower()
    c.script["session/resume"] = _refused(-32004, "Session not found: sess_x", "session/resume")
    with pytest.raises(zp.ZcodeProtoError):
        c.call("session/resume", {"sessionId": "sess_x"})
    assert "sess_x" not in c.known, "被拒的不算续上"


def test_the_fake_base_really_rejects_the_title_switch_on_resume(fake_zcode):
    """下面三条的对照：真基座的续会话参数表是严格的，替身对「建会话才认的别自动起标题」这个键
    同样拒——否则「续会话不带」在那边是空转。"""
    c = fake_zcode.FakeZcode(["node"], {}, "D:\\w")
    with pytest.raises(zp.ZcodeProtoError) as e:
        c.call("session/resume", {"sessionId": "sess_ok", "titleGenerationEnabled": False})
    assert e.value.code == -32602 and "titleGenerationEnabled" in str(e.value.message)
    assert "sess_ok" not in c.known, "被拒的不算续上"
    c.call("session/create", {"titleGenerationEnabled": False})
    c.call("session/resume", {"sessionId": "zc-new-1"})
    assert c.known == {"zc-new-1"}, "不带它的续会话照常"


def test_old_session_whose_transcript_is_gone_opens_a_plain_session(boot):
    s = boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3")
    boot.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")
    s.start()
    c = boot.clients[-1]
    assert "importedHistory" not in c.called("session/create")[0]
    assert s.engine == "zcode" and s.lineage == [OLD] and s.migrated_at == 0
    assert not any("历史没能带给基座" in n.get("text", "") for n in _notes(s)), "没有历史可带不算失败"


def test_every_fresh_session_the_base_opens_is_told_not_to_generate_a_title(boot):
    """基座给新会话自动起标题要多发一次模型请求；侧栏标题用的是会话档案里的用户首句（用户拍板
    「不需要基座改标题」），所以三处建会话——带着历史迁移、续不上另开、头一回新建——都把这个请求
    关掉。续会话不带：基座的续会话参数表是严格的，多这一个键整条请求被拒。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    boot.session(session_id=OLD, title="旧标题", cwd=str(boot.tmp), model="glm-5.3").start()
    resumed = boot.session(session_id="sess_ok", cwd=str(boot.tmp), model="glm-5.3")
    resumed.start()
    boot.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")
    boot.session(session_id="sess_gone", cwd=str(boot.tmp), model="glm-5.3").start()
    boot.session(cwd=str(boot.tmp), model="glm-5.3").start()

    creates = [q for c in boot.clients for q in c.called("session/create")]
    assert ["importedHistory" in q for q in creates] == [True, False, False], "三条路各走了一次"
    assert [q.get("titleGenerationEnabled") for q in creates] == [False, False, False]
    resumes = [q for c in boot.clients for q in c.called("session/resume")]
    assert [q["sessionId"] for q in resumes] == ["sess_ok", "sess_gone"]
    assert all("titleGenerationEnabled" not in q for q in resumes), "续会话不带：带了基座就拒"
    assert resumed.alive and resumed.session_id == "sess_ok", "不带它的续会话真的续上了"


def test_the_switch_that_reaches_the_base_is_the_constant(boot, monkeypatch):
    """上面那条的对照：常量拿空，建会话就不带了——那边断言的正是这一个键。"""
    boot.session(cwd=str(boot.tmp), model="glm-5.3").start()
    assert "titleGenerationEnabled" in boot.clients[-1].called("session/create")[0]
    with monkeypatch.context() as mp:
        mp.setattr(sm, "_ZCODE_NO_TITLE", {})
        boot.session(cwd=str(boot.tmp), model="glm-5.3").start()
        assert "titleGenerationEnabled" not in boot.clients[-1].called("session/create")[0]


def test_a_title_switch_shared_by_resume_never_lets_the_session_start(boot, monkeypatch):
    """开关要是并进建会话 / 续会话共用的那一底参数：替身照真基座拒掉续会话，会话起不来——
    所以它只跟建会话的三处走。"""
    real = sm.HarnessSession._zcode_session_extra

    def _shared(self):
        return dict(real(self), **sm._ZCODE_NO_TITLE)

    with monkeypatch.context() as mp:
        mp.setattr(sm.HarnessSession, "_zcode_session_extra", _shared)
        s = boot.session(session_id="sess_ok", cwd=str(boot.tmp), model="glm-5.3")
        with pytest.raises(zp.ZcodeProtoError) as e:
            s.start()
        assert e.value.code == -32602 and "titleGenerationEnabled" in str(e.value.message)
    assert s.alive is False and s.session_id == "sess_ok", "没被当成「续不上另开」"


def test_migration_rejected_up_front_sends_the_message_anyway_and_says_so(boot):
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    boot.script["session/create"] = _reject_import
    boot.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")
    s = boot.session(session_id=OLD, title="旧标题", cwd=str(boot.tmp), model="glm-5.3")
    s.start()                                           # 前台：不抛，消息照发得出去
    c = boot.clients[-1]
    assert [ "importedHistory" in q for q in c.called("session/create")] == [True, False]
    assert s.alive and s.engine == "zcode" and s.session_id == NEW and s.lineage == [OLD]
    assert s.migrated_at == 0
    notes = [n["text"] for n in _notes(s)]
    assert any("旧会话的历史没能带给基座" in t and "importedHistory too large" in t for t in notes), notes
    assert hm._meta[s.sid]["session_id"] == NEW and hm._meta[s.sid]["engine"] == "zcode"
    assert [r["phase"] for r in _backup_records(s.sid)] == ["before"], "带不成：只有迁移前那一份"


def test_migration_rejected_in_the_background_leaves_the_session_untouched(boot):
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    boot.script["session/create"] = _reject_import
    s = boot.session(session_id=OLD, title="旧标题", cwd=str(boot.tmp), model="glm-5.3")
    s.sync_meta()
    with pytest.raises(sm.MigrateError) as e:
        s.start(strict=True)
    assert "importedHistory too large" in str(e.value)
    assert (s.session_id, s.engine, s.lineage, s.migrated_at, s.alive) == (OLD, "claude", [], 0, False)
    assert boot.clients[-1].closed, "刚起的进程收掉"
    assert _notes(s) == [] and _flow(s) == [], "后台带不成：什么都不说、不留痕迹"
    assert hm._meta[s.sid]["session_id"] == OLD and hm._meta[s.sid]["engine"] == "claude"


def test_backup_failure_blocks_migration_in_both_modes(boot, monkeypatch):
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    monkeypatch.setattr(zm, "backup", lambda *a, **k: (_ for _ in ()).throw(OSError("磁盘满了")))
    boot.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")

    bg = boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3")
    with pytest.raises(sm.MigrateError) as e:
        bg.start(strict=True)
    assert "备份没写成" in str(e.value) and bg.engine == "claude" and bg.session_id == OLD

    fg = boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3")
    fg.start()
    c = boot.clients[-1]
    assert "importedHistory" not in c.called("session/create")[0], "没有备份不动档案：根本没去带"
    assert fg.alive and fg.engine == "zcode"
    assert any("备份没写成" in n["text"] for n in _notes(fg))


def test_alive_is_set_only_once_the_session_is_open(boot):
    seen = {}

    def _create(p):
        seen["alive_while_creating"] = s.alive
        return {"session": {"sessionId": NEW}}
    boot.script["session/create"] = _create
    s = boot.session(cwd=str(boot.tmp), model="glm-5.3")
    assert s.alive is False
    s.start()
    assert seen == {"alive_while_creating": False} and s.alive is True


def test_warmup_migrates_in_the_background_and_is_idempotent(boot):
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    boot.script["session/create"] = lambda q: {"session": {"sessionId": NEW}, "settings": {}}
    s = _put(boot.session(session_id=OLD, title="旧标题", cwd=str(boot.tmp), model="glm-5.3"))
    assert s.warmup() is True
    assert s.warmup() is False, "已经在起不重复起"
    assert s.alive is False, "打开会话的请求不等它"
    assert _wait(lambda: s.engine == "zcode" and s.alive), "后台把它起起来、顺带迁好"
    assert s.session_id == NEW and s.migrated_at > 0 and _notes(s) == []
    assert s.warmup() is False, "已经活着不再起"
    assert len(boot.clients) == 1
    zcode = boot.session(session_id="sess_alive_x", cwd=str(boot.tmp), model="glm-5.3")
    assert zcode.warmup() is False, "本来就是基座会话的不预起"


def test_warmup_failure_is_quiet_and_keeps_the_old_session(boot):
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    boot.script["session/create"] = _reject_import
    s = boot.session(session_id=OLD, title="旧标题", cwd=str(boot.tmp), model="glm-5.3")
    assert s.warmup() is True
    assert _wait(lambda: not s._warming)
    assert (s.alive, s.engine, s.session_id, s.migrated_at) == (False, "claude", OLD, 0)
    assert _flow(s) == [], "没起成：会话流里一条都没有（没有「进程已结束」，也没有报错）"
    assert s.revive_error and "importedHistory too large" in s.revive_error, "原因留在日志里"
    # 下次发消息：前台再带一次；还不成就另开、明说
    boot.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")
    assert s.revive_if_dead() is True
    assert s.engine == "zcode" and s.session_id == NEW
    assert any("旧会话的历史没能带给基座" in n["text"] for n in _notes(s))


def test_a_send_during_warmup_waits_for_the_session_to_open(boot):
    """打开会话后立刻发消息：那一刻进程可能已经起来、会话还没接上——发送入口不能只看 alive。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    gate, opened = [], []

    def _create(p):
        gate.append(1)                     # 告诉用例：进到建会话了
        _wait(lambda: len(opened) == 1, 8)  # 等用例放行
        return {"session": {"sessionId": NEW}, "settings": {}}
    boot.script["session/create"] = _create
    s = _put(boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3"))
    assert s.warmup() is True and _wait(lambda: gate)
    assert s._proc is not None and s.alive is False, "进程起来了，会话还没接上"
    t0 = time.time()
    done = []

    def _sender():
        done.append(s.revive_if_dead())
    import threading
    th = threading.Thread(target=_sender)
    th.start()
    time.sleep(0.15)
    assert done == [], "发送入口在等预起"
    opened.append(1)
    th.join(8)
    assert done == [True] and s.alive and s.session_id == NEW


# ================================================================== 容量

def test_context_reading_comes_from_the_store_for_base_sessions(boot, tmp_path, monkeypatch):
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), usage=[("main_turn", T0 + 1000, 25445, tdb.SESS)])
    s = boot.session(tdb.SID, session_id=tdb.SESS, cwd=str(boot.tmp), model="glm-5.3")
    assert s.engine == "zcode"
    s.ctx_used_live = 999999                      # 进程内存里的兜底值坏掉了
    used, _w, compacted = sm._session_ctx_used(s)
    assert (used, compacted, s._ctx_used_source) == (25445, False, "store"), "库里的权威读数不被兜底判坏归零"
    s.ctx_reset_at = T0 + 2000
    used, _w, compacted = sm._session_ctx_used(s)
    assert (used, compacted) == (0, True), "上下文换过之后还没发过请求：刚换过"
    s.ctx_reset_at = 0
    s.ctx_used_live = 0
    assert sm.store_ctx_used(s) == 25445


def test_context_reading_for_old_sessions_is_unchanged(boot):
    _two_vendors(boot)
    p = _old_transcript(boot.home, OLD, [
        {"type": "assistant", "timestamp": "2026-01-01T10:00:05Z",
         "message": {"content": [{"type": "text", "text": "答"}], "usage": {
             "input_tokens": 100, "cache_read_input_tokens": 240, "cache_creation_input_tokens": 0}}}])
    s = boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3")
    used, _w, compacted = sm._session_ctx_used(s)
    assert (used, compacted, s._ctx_used_source) == (340, False, "jsonl")
    assert _digest(p) and os.path.isfile(p)


def test_rebuilt_session_object_carries_the_store_reading(boot, tmp_path, monkeypatch):
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    s = tdb.SID
    tdb.make_db(str(tmp_path), sid=s, usage=[("main_turn", T0 + 1000, 25445, tdb.SESS)])
    hm._meta_load()
    hm._meta[s] = {"sid": s, "cwd": str(boot.tmp), "session_id": tdb.SESS, "engine": "zcode",
                   "title": "t", "created": T0, "last_active": T0}
    try:
        got = lf._get_or_create(s)
        assert got is not None and got.ctx_used_live == 25445 and got.engine == "zcode"
        assert sm._live_ctx_used(got) == 25445, "会话卡的预警不用等下一次请求"
    finally:
        with sm._sessions_lock:
            old = sm._sessions.pop(s, None)
        if old is not None:
            _REAL_KILL(old)


def _archived(boot, monkeypatch, sid, **fields):
    """档案里放一条基座会话、内存里没有对象——后端重启之后就是这个样子（用例后由 boot 清掉）。"""
    hm._meta_load()
    row = {"sid": sid, "cwd": str(boot.tmp), "session_id": tdb.SESS, "engine": "zcode",
           "title": "t", "created": T0, "last_active": T0, "model": "glm-5.3"}
    row.update(fields)
    hm._meta[sid] = row
    boot.sids.append(sid)
    return sid


def _add_usage(path, started, tokens):
    """往已有的会话库里再记一次主链请求（压缩之后、后端重启之后新发的那一条）。"""
    con = sqlite3.connect(path)
    con.execute("insert into model_usage values (?,?,?,?,?,?)",
                ("u-late-%d" % started, tdb.SESS, "main_turn", "completed", started, tokens))
    con.commit()
    con.close()


def test_ctx_after_a_backend_restart_reads_the_store_before_the_first_message(client, boot, tmp_path, monkeypatch):
    """后端重启之后（对象不在内存里，按档案重建）、首条消息之前：/ctx 给的是库里的读数，不是 0——
    用户切回会话第一眼，圆环与容量卡就是压缩前那一刻的真实大小；会话列表那一行的预警读数同理。
    窗口照会话选的模型给。库里一条读数都没有（从没发过消息的会话）才是 0。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    used_sid, fresh_sid = tdb.SID, tdb.SID + "-fresh"
    tdb.make_db(str(tmp_path), sid=used_sid, usage=[("main_turn", T0 + 1000, 25445, tdb.SESS)])
    tdb.make_db(str(tmp_path), sid=fresh_sid)
    _archived(boot, monkeypatch, used_sid)
    _archived(boot, monkeypatch, fresh_sid)
    j = client.get("/api/harness/ctx?sid=" + used_sid).get_json()
    assert (j["ok"], j["used"], j["usedSource"], j["compacted"], j["model"]) == (
        True, 25445, "store", False, "glm-5.3")
    assert j["window"] > 0 and j["badMax"] >= j["window"]
    rows = {x["sid"]: x for x in client.get("/api/harness/sessions").get_json()["sessions"]}
    assert (rows[used_sid]["ctxUsed"], rows[used_sid]["ctxWindow"]) == (25445, j["window"]), "会话卡的预警读数"
    fresh = client.get("/api/harness/ctx?sid=" + fresh_sid).get_json()
    assert (fresh["used"], fresh["usedSource"], fresh["compacted"]) == (0, "none", False), "对照：没发过消息"
    assert rows[fresh_sid]["ctxUsed"] == 0


def test_ctx_after_a_restart_following_a_compaction_says_compacted(client, boot, tmp_path, monkeypatch):
    """压缩之后后端重启：档案里带着重置时刻。新的一条请求落库之前 /ctx 是「刚换过」（0、compacted），
    不把压缩前的读数当现在的大小；之后的请求落库了就给新读数。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    s = tdb.SID
    path = tdb.make_db(str(tmp_path), sid=s, usage=[("main_turn", T0 + 1000, 25445, tdb.SESS)])
    _archived(boot, monkeypatch, s, ctx_reset_at=T0 + 2000)
    j = client.get("/api/harness/ctx?sid=" + s).get_json()
    assert (j["used"], j["usedSource"], j["compacted"]) == (0, "none", True)
    assert client.get("/api/harness/sessions").get_json()["sessions"][0]["ctxUsed"] == 0
    got = rt._get_or_create(s)
    assert got.ctx_used_live == 0 and got.ctx_reset_at == T0 + 2000, "重建的对象带着重置时刻，垫的读数是零"
    # 之后的请求落库了（真实场景里它必经这个活对象，实时链会把内存读数带上）：/ctx 读库给新读数
    got.ctx_used_live = 9000
    _add_usage(path, T0 + 3000, 9000)
    j = client.get("/api/harness/ctx?sid=" + s).get_json()
    assert (j["used"], j["usedSource"], j["compacted"]) == (9000, "store", False)
    assert next(x for x in client.get("/api/harness/sessions").get_json()["sessions"]
                if x["sid"] == s)["ctxUsed"] == 9000


def test_ctx_for_an_old_session_keeps_reading_the_transcript(client, boot):
    """旧 Claude 会话（转写 jsonl）不走会话库：读数照旧从转写尾部来，标 jsonl。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, [
        {"type": "assistant", "timestamp": "2026-01-01T10:00:05Z",
         "message": {"content": [{"type": "text", "text": "答"}], "usage": {
             "input_tokens": 100, "cache_read_input_tokens": 240, "cache_creation_input_tokens": 0}}}])
    s = _put(boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3"))
    j = client.get("/api/harness/ctx?sid=" + s.sid).get_json()
    assert (j["ok"], j["used"], j["usedSource"], j["compacted"]) == (True, 340, "jsonl", False)


def test_ctx_breakdown_goes_out_to_the_base_and_comes_back_shaped(client, boot, caplog, fake_zcode):
    """容量卡分类占比的整条链：接口 → 会话对象 → 协议客户端 → 基座。会话接上之后问的是基座会话号；基座回的组成
    整成粗类别带回来；基座说这个会话不在它的内存里、不认识这个方法、或者读出错，接口都还是 200，只是换成空态。"""
    _two_vendors(boot)
    s = boot.session(cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    _put(s)
    base = boot.clients[-1]
    j = client.get("/api/harness/ctx_breakdown?sid=" + s.sid).get_json()
    assert (j["ok"], j["sid"], j["state"], j["phase"]) == (True, s.sid, "ok", "request")
    assert [(p["id"], p["pct"]) for p in j["parts"]] == [
        ("system_tool_schemas", 78.6), ("meta_user_context", 8.2), ("skills", 6.3),
        ("system_prompt", 5.6), ("messages", 1.3)]
    assert base.called(bdm.METHOD) == [{"sessionId": s.session_id}], "问的是基座给的那一个会话号"
    url = "/api/harness/ctx_breakdown?sid=" + s.sid
    empty = {"ok": True, "sid": s.sid, "state": "empty"}
    base.script[bdm.METHOD] = {"composition": None}
    assert client.get(url).get_json() == dict(empty, why="not_running")
    base.script[bdm.METHOD] = fake_zcode.refused(-32601, "Method not found", bdm.METHOD)
    assert client.get(url).get_json() == dict(empty, why="unsupported")
    base.script[bdm.METHOD] = fake_zcode.refused(-32000, "boom", bdm.METHOD)
    assert client.get(url).get_json() == dict(empty, why="failed")
    assert len(base.called(bdm.METHOD)) == 4, "每问一次基座一次：空态也不留"
    said = [r for r in caplog.records if "上下文组成读不到" in r.getMessage()]
    assert len(said) == 1 and s.sid in said[0].getMessage(), "只有真读失败才留一条日志"


def test_the_session_row_after_a_restart_comes_from_the_archive_and_the_store(client, boot, tmp_path, monkeypatch):
    """历史侧栏那一行（后端重启之后）：标题、模型、方案、建立与最近活跃的时刻来自档案——标题是用户
    首句那条规则记下的，不是基座自己生成的（库里的标题不进界面）；有基座会话号就算有历史，点开
    回放读会话库；窗口按会话当前模型；对象一旦重建，预警读数读会话库。旧 Claude 会话的行照旧。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    used_sid = tdb.SID
    tdb.make_db(str(tmp_path), sid=used_sid, msgs=[tdb.user("msg_u1", T0 + 1000, "问")],
                usage=[("main_turn", T0 + 1000, 25445, tdb.SESS)], session={"title": "基座自己生成的标题"})
    _archived(boot, monkeypatch, used_sid, title="记住暗号：暗号一", model="glm-5.3", conn="智谱",
              created=T0, last_active=T0 + 5000, cwd=str(boot.tmp))
    _old_transcript(boot.home, OLD, _two_turns())
    old = _put(boot.session(session_id=OLD, title="旧会话", cwd=str(boot.tmp), model="glm-5.3"))
    old.created, old.last_active = T0, T0 + 6000
    old.sync_meta()
    rows = {x["sid"]: x for x in client.get("/api/harness/sessions").get_json()["sessions"]}
    row = rows[used_sid]
    assert (row["title"], row["model"], row["conn"], row["created"], row["last_active"]) == (
        "记住暗号：暗号一", "glm-5.3", "智谱", T0, T0 + 5000)
    assert (row["session_id"], row["has_history"], row["alive"], row["busy"]) == (tdb.SESS, True, False, False)
    assert row["ctxWindow"] > 0 and row["ctxUsed"] == 0, "对象还没重建：预警读数只看内存，这时没有"
    assert rt._get_or_create(used_sid).engine == "zcode"
    row = next(x for x in client.get("/api/harness/sessions").get_json()["sessions"] if x["sid"] == used_sid)
    assert row["ctxUsed"] == 25445 and row["ctxWindow"] > 0
    lines = client.get("/api/harness/transcript?sid=" + used_sid).get_json()
    assert lines["ok"] is True and [ln["role"] for ln in lines["lines"]] == ["user"], "回放读的是会话库"
    legacy = rows[old.sid]
    assert (legacy["title"], legacy["session_id"], legacy["has_history"], legacy["last_active"]) == (
        "旧会话", OLD, True, T0 + 6000)


# ================================================================== 回放

def test_transcript_lines_reads_the_store_for_migrated_sessions(boot, tmp_path, monkeypatch):
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    text = "先查一下\n\n[工具] Read file_path=D:\\x\\a.py\n[结果] 十行"
    tdb.make_db(str(tmp_path), sid=tdb.SID, msgs=[
        tdb.user("m_%s_import_0" % tdb.SESS, T0 + 100, "迁移前的问题", imported=True),
        tdb.imported_reply("m_%s_import_1" % tdb.SESS, T0 + 200, text),
        tdb.user("m_u1", T0 + 1000, "迁移后的问题"), tdb.reply("m_a1", T0 + 2000, "迁移后的答"),
    ])
    calls = []

    def _never(_s):
        calls.append(1)
        return [{"role": "user", "text": "不该读到的旧转写"}]
    monkeypatch.setattr(tx, "transcript_for", _never)
    s = boot.session(tdb.SID, session_id=tdb.SESS, lineage=[OLD], engine="zcode", migrated_at=T0)
    rows = tx.transcript_lines(s)
    assert calls == [], "迁过历史的全读库，不读旧转写"
    assert [(r["role"], r["text"]) for r in rows] == [
        ("user", "迁移前的问题"), ("assistant", "先查一下"), ("tool", "Read"),
        ("user", "迁移后的问题"), ("assistant", "迁移后的答")]
    assert rows[2]["summary"] == "D:\\x\\a.py" and rows[2]["input"] == {"file_path": "D:\\x\\a.py"}
    assert rows[2]["result"] == "十行" and rows[2]["tid"] == ""


def test_transcript_lines_merges_old_transcript_only_when_history_was_not_carried(boot, tmp_path, monkeypatch):
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    _old_transcript(boot.home, OLD, _two_turns())
    # 会话号是这一条专用的：回放会把本会话号的「进程已结束」痕迹并进来，与前面起过进程的用例共用
    # 一个号的话，那些用例的看守线程慢半拍写下的痕迹会落进这里的回放，末行随用例先后而变
    sid = uuid.uuid4().hex
    tdb.make_db(str(tmp_path), sid=sid, msgs=[tdb.user("m_u1", T0 + 1000, "另开之后的问题"),
                                             tdb.reply("m_a1", T0 + 2000, "另开之后的答")])
    s = boot.session(sid, session_id=tdb.SESS, lineage=[OLD], engine="zcode")   # migrated_at = 0
    rows = tx.transcript_lines(s)
    assert [r["text"] for r in rows if r["role"] == "user"] == [
        "记住暗号一", "暗号是什么", "另开之后的问题"]
    assert [r["role"] for r in rows][:3] == ["user", "assistant", "user"]
    assert tx.transcript_lines(s)[-1]["text"] == "另开之后的答"
    fresh = boot.session(sid, session_id=tdb.SESS, engine="zcode")
    assert [r["text"] for r in tx.transcript_lines(fresh)] == ["另开之后的问题", "另开之后的答"]


def test_transcript_lines_for_an_old_session_is_the_transcript(boot):
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    s = boot.session(session_id=OLD)
    rows = tx.transcript_lines(s)
    assert [r["text"] for r in rows if r["role"] == "user"] == ["记住暗号一", "暗号是什么"]
    empty = boot.session(session_id="cccccccc-0000-0000-0000-000000000000")
    assert tx.transcript_lines(empty) is None


def test_compaction_row_gets_its_text_from_the_entry(boot, tmp_path, monkeypatch):
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    c = tdb.reminder("m_c", T0 + 2000)
    c[1]["role"], c[1]["semantics"] = "assistant", {
        "origin": "system", "kind": "timeline_event", "uiVisibility": "visible",
        "providerVisibility": "visible", "transcriptVisibility": "visible"}
    # 压成了的时间线带 status=completed（「跳过」的是 skipped，回放里不落线，见 test_zcode_store）
    c[2][0] = {"type": "timeline", "timelineType": "context_compacted", "display": "separator",
               "status": "completed", "time": {"start": T0 + 2000, "end": T0 + 2000}}
    tdb.make_db(str(tmp_path), msgs=[tdb.user("m_u1", T0 + 1000, "问"), c])
    s = boot.session(tdb.SID, session_id=tdb.SESS, engine="zcode")
    rows = tx.transcript_lines(s)
    assert rows == [{"role": "user", "text": "问", "ts": tdb.iso(T0 + 1000)},
                    {"role": "renew", "text": tx.COMPACT_MARK_TEXT, "ts": tdb.iso(T0 + 2000)}]


def _align_session(boot):
    """一条要续的基座会话：模型 glm-5.3（替身准备出来的供应方是 fc-zhipu、档位固定 medium）。"""
    return boot.session(session_id="sess_align", cwd=str(boot.tmp), model="glm-5.3")


def test_resuming_with_a_different_thought_level_still_sets_it(boot):
    """续会话对齐：快照里模型相同、档位不同（用户只改了思考档位）→ 必须发 setThoughtLevel，不能因为
    模型一样就整体跳过（不然续上的会话沿用基座持久化的旧档位跑）。"""
    boot.script["session/resume"] = {"settings": {
        "model": {"current": {"providerId": "fc-zhipu", "modelId": "glm-5.3"}},
        "thoughtLevel": {"current": "high"}}}
    s = _align_session(boot)
    s.start()
    c = boot.clients[-1]
    assert c.called("session/setThoughtLevel") == [{"sessionId": "sess_align", "thoughtLevel": "medium"}]
    assert c.called("session/setModel"), "对齐时模型与档位一起落"


def test_resuming_with_the_same_model_and_level_skips_the_alignment(boot):
    """模型与档位都相同：不落（对照，证明上一条不是恒发）。"""
    boot.script["session/resume"] = {"settings": {
        "model": {"current": {"providerId": "fc-zhipu", "modelId": "glm-5.3"}},
        "thoughtLevel": {"current": "medium"}}}
    s = _align_session(boot)
    s.start()
    c = boot.clients[-1]
    assert c.called("session/setThoughtLevel") == [] and c.called("session/setModel") == []


def test_resuming_without_a_level_in_the_snapshot_still_aligns(boot):
    """快照里没有档位（取不到）：当「不同」照发（不因模型一样静默跳过）。"""
    boot.script["session/resume"] = {"settings": {
        "model": {"current": {"providerId": "fc-zhipu", "modelId": "glm-5.3"}}}}
    s = _align_session(boot)
    s.start()
    c = boot.clients[-1]
    assert c.called("session/setThoughtLevel") == [{"sessionId": "sess_align", "thoughtLevel": "medium"}]


# ================================================================== /rewind

def _rewirable(boot, tmp_path, monkeypatch, msgs=None, sid=None, **kw):
    """一条活着的基座会话（会话目录名 sid，缺省与造库的同一个），基座执行 /rewind 命令并照实写库。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    sid = sid or tdb.SID
    tdb.make_db(str(tmp_path), sid=sid, msgs=msgs if msgs is not None else tdb.dialog(T0, ["问一", "问二", "问三"]))
    boot.script["session/resume"] = {"settings": {"model": {"current": {
        "providerId": "fc-zhipu", "modelId": "glm-5.3-flash"}}}}
    s = _put(boot.session(sid, session_id=tdb.SESS, cwd=str(boot.tmp), model="glm-5.3", **kw))
    s.start()
    boot.clients[-1].commands[lambda t: t.startswith("/rewind message ")] = {
        "response": "Rewound conversation to before message x.", "resultType": "success",
        "on_call": tdb.rewinder(tmp_path, sid)}
    s.ctx_used_live, s.last_result = 507821, {"usage": {}, "modelUsage": {}}
    return s


def test_rewind_route_asks_the_base_to_rewind_in_all_three_modes(boot, client, tmp_path, monkeypatch):
    """锚点 / 回合计数 / 时间戳三个模式都换算成「退到哪一条用户消息之前」：请基座退，旧转写不动；
    读数作废；丢弃区间记进痕迹文件；提示行带回退起点。"""
    marks = []
    monkeypatch.setattr(tx, "_trace_append",
                        lambda sid, kind, text, extra=None: marks.append((sid, kind, text, extra)))
    old_p = _old_transcript(boot.home, OLD, _two_turns())
    before = _digest(old_p)
    want = T0 + 20000                       # 「问三」那一刻
    cases = ({"anchor": "答：问二", "anchor_ts": T0 + 12000}, {"turns": 1}, {"ts": tdb.iso(T0 + 15000)})
    for i, body in enumerate(cases):
        s = _rewirable(boot, tmp_path, monkeypatch)
        s.lineage = [OLD]                   # 迁过历史的会话：血统链上有旧号，旧转写也还在
        epoch0, gen0 = s.log.epoch, s._gen
        r = client.post("/api/harness/rewind", json=dict(body, sid=s.sid))
        assert r.status_code == 200, (body, r.get_json())
        assert r.get_json()["ok"] and r.get_json()["epoch"] == s.log.epoch
        sent = boot.clients[-1].called("session/send")[0]
        assert sent == {"sessionId": tdb.SESS, "content": "/rewind message m_u2"}, (body, sent)
        assert s.ctx_used_live == 0 and s.last_result is None and s.ctx_reset_at > 0
        assert s.log.epoch != epoch0 and s._gen == gen0 + 1
        raw = [e for e in _flow(s) if e.get("type") == "raw"]
        assert raw[-1]["drop_from_ms"] == want, (body, raw[-1])
        rec = [m for m in marks if m[1] == "rewind"][-1]
        assert rec[0] == s.sid and rec[3]["from"] == want and rec[3]["until"] >= want
        assert _digest(old_p) == before, "旧转写一个字节不动"
        assert "Rewound conversation" not in json.dumps(_flow(s), ensure_ascii=False), \
            "回退命令的回执不进会话流"


def test_rewind_to_the_clicked_reply_keeps_that_turn(boot, client, tmp_path, monkeypatch):
    s = _rewirable(boot, tmp_path, monkeypatch)
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "anchor": "答：问一", "anchor_ts": T0 + 3500})
    assert r.get_json()["msg"] == "已回滚到指定消息"
    assert boot.clients[-1].called("session/send")[0]["content"] == "/rewind message m_u1", \
        "保留被点的「问一」那一回合，退到「问二」之前"
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "anchor": "答：问三", "anchor_ts": T0 + 25000})
    assert r.status_code == 400 and "不在会话记录里" in r.get_json()["err"], "被退掉的那一轮不再是点得到的目标"
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "anchor": "答：问一", "anchor_ts": T0 + 3500})
    assert r.status_code == 400 and "已是最后一条消息" in r.get_json()["err"]


def test_rewind_turns_are_clamped_to_keep_the_first_turn(boot, client, tmp_path, monkeypatch):
    s = _rewirable(boot, tmp_path, monkeypatch)
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "turns": 50})
    assert r.status_code == 200 and r.get_json()["msg"] == "已回退 2 个回合"
    assert boot.clients[-1].called("session/send")[0]["content"] == "/rewind message m_u1"
    # 被退掉的两个回合不再在活动链上（切口记在被退那一回合的末尾，它们不算「切口之后新添的」）
    assert [m["id"] for m in zs.messages(s.sid, tdb.SESS)] == ["m_u0", "m_a0"], \
        "回放与接续看到的活动链只剩第一轮"


def test_rewind_can_take_back_the_only_turn_sent_after_a_migration(boot, client, tmp_path, monkeypatch):
    """迁过历史的会话迁移后只发了一轮：这一轮退得掉——迁移带进来的那一段就是留下的「第一轮」；
    没迁过的全新会话只有一轮时照旧不退（退了就什么都没了）。"""
    msgs = [tdb.user("m_%s_import_0" % tdb.SESS, T0 + 100, "迁移前的问", imported=True),
            tdb.imported_reply("m_%s_import_1" % tdb.SESS, T0 + 200, "迁移前的答"),
            tdb.user("m_u1", T0 + 1000, "迁移后唯一的问"), tdb.reply("m_a1", T0 + 2000, "迁移后唯一的答")]
    s = _rewirable(boot, tmp_path, monkeypatch, msgs=msgs)
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "turns": 1})
    assert r.status_code == 200 and r.get_json()["msg"] == "已回退 1 个回合", r.get_json()
    assert boot.clients[-1].called("session/send")[0]["content"] == "/rewind message m_u1"
    assert zs.rewind_mark(s.sid, tdb.SESS)["targetMessageID"] == "m_u1"
    assert [m["id"] for m in zs.messages(s.sid, tdb.SESS)] == [
        "m_%s_import_0" % tdb.SESS, "m_%s_import_1" % tdb.SESS], "迁移带进来的那一段原样留着"
    only = _rewirable(boot, tmp_path, monkeypatch, sid="harness_fresh_one_turn_0001",
                      msgs=[tdb.user("m_u1", T0 + 1000, "就一轮"), tdb.reply("m_a1", T0 + 2000, "答")])
    r = client.post("/api/harness/rewind", json={"sid": only.sid, "turns": 1})
    assert r.status_code == 400 and "不足两个完整回合" in r.get_json()["err"]


def test_rewind_into_the_migrated_history_is_refused(boot, client, tmp_path, monkeypatch):
    msgs = [tdb.user("m_%s_import_0" % tdb.SESS, T0 + 100, "迁移前的问", imported=True),
            tdb.imported_reply("m_%s_import_1" % tdb.SESS, T0 + 200, "迁移前的答"),
            tdb.user("m_u1", T0 + 1000, "迁移后的问"), tdb.reply("m_a1", T0 + 2000, "迁移后的答")]
    s = _rewirable(boot, tmp_path, monkeypatch, msgs=msgs)
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "anchor": "迁移前的答", "anchor_ts": T0 + 300})
    assert r.status_code == 400 and "迁移前的历史首版不开放回退" in r.get_json()["err"]
    assert boot.clients[-1].called("session/send") == [], "没有去动基座"


def test_rewind_refusals(boot, client, tmp_path, monkeypatch):
    s = _rewirable(boot, tmp_path, monkeypatch)
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "anchor": "不存在的回复"})
    assert r.status_code == 400 and "锚点消息不在会话记录里" in r.get_json()["err"]
    s.busy = True
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "turns": 1})
    assert r.status_code == 400 and "AI 正在回复" in r.get_json()["err"]
    s.busy = False
    # 基座收下了、那一回合却以出错收场：按没回退办
    s._zc.commands.clear()
    s._zc.commands[lambda t: t.startswith("/rewind message ")] = {
        "response": "No workspace checkpoint is available yet.", "resultType": "error"}
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "turns": 1})
    assert r.status_code == 400 and "基座没有执行回退" in r.get_json()["err"]
    assert s._mute_until_send is False, "没回退成就不该继续静默——后面基座的事件要照常进会话流"
    assert s.log.epoch and not [e for e in _flow(s) if e.get("type") == "raw"]
    only = _rewirable(boot, tmp_path, monkeypatch, sid="harness_only_one_turn_0001",
                      msgs=[tdb.user("m_u1", T0 + 1000, "就一轮")])
    r = client.post("/api/harness/rewind", json={"sid": only.sid, "turns": 1})
    assert r.status_code == 400 and "不足两个完整回合" in r.get_json()["err"]


def test_rewind_waits_for_an_old_session_to_be_migrated_first(boot, client, tmp_path, monkeypatch):
    """档案里还是旧会话（进程不在）：路由先让复活把历史带给基座，迁完了再退；迁不成就明说，不动基座。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), msgs=tdb.dialog(T0, ["问一", "问二"]))

    class _Client(object):
        """只会执行斜杠命令的基座：照真基座的次序先递终态事件、再应答「收下了」，并照实写库。"""

        def __init__(self, session, land=None):
            self.session, self.land, self.sent = session, land, []

        def call(self, method, params=None, timeout=30.0):
            assert method == "session/send", method
            self.sent.append(params)
            if callable(self.land):
                self.land(str(params["content"]))
            self.session._on_zcode_event(self, "session/event", {
                "type": "turn.completed", "sessionId": params["sessionId"], "eventId": "ev", "turnId": "t",
                "payload": {"response": "Rewound conversation to before message x.", "resultType": "success"}})
            return {"accepted": True, "sessionId": params["sessionId"], "stateRevision": 1}
    s = _put(boot.session(tdb.SID, session_id=tdb.SESS, cwd=str(boot.tmp), model="glm-5.3"))
    s._engine, s._zc = "claude", _Client(s, tdb.rewinder(tmp_path, tdb.SID))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, *a, **k: setattr(self, "alive", True) or setattr(self, "_engine", "zcode") or True)
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "turns": 1})
    assert r.status_code == 200, r.get_json()
    assert s._zc.sent == [{"sessionId": tdb.SESS, "content": "/rewind message m_u1"}]
    stuck = _put(boot.session("harness_stuck_0000000000000000000001", session_id=tdb.SESS,
                              cwd=str(boot.tmp), model="glm-5.3"))
    stuck._engine, stuck._zc = "claude", _Client(stuck)
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", lambda self, *a, **k: True)
    r = client.post("/api/harness/rewind", json={"sid": stuck.sid, "turns": 1})
    assert r.status_code == 400 and "还没迁进基座" in r.get_json()["err"]
    r = client.post("/api/harness/rescue", json={"sid": stuck.sid})
    assert r.status_code == 400 and "还没迁进基座" in r.get_json()["err"]
    assert stuck._zc.sent == []
    dead = _put(boot.session("harness_dead_00000000000000000000001", session_id=tdb.SESS,
                             cwd=str(boot.tmp), model="glm-5.3"))
    dead._engine = "claude"
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", lambda self, *a, **k: setattr(
        self, "revive_error", "方案没有密钥") or False)
    r = client.post("/api/harness/rewind", json={"sid": dead.sid, "turns": 1})
    assert r.status_code == 400 and "会话进程拉不起来：方案没有密钥" in r.get_json()["err"]


def test_command_mutes_the_base_until_the_next_message_and_unmutes_on_failure(boot, monkeypatch):
    """回退命令自己算一个回合：从发出到下一条消息之前，基座推的事件不进会话流；没执行成就解除。"""
    _two_vendors(boot)
    monkeypatch.setattr(sm, "_COMMAND_WAIT_S", 0.5)
    s = _put(boot.session(cwd=str(boot.tmp), model="glm-5.3"))
    s.start()
    c = boot.clients[-1]
    c.commands["/rewind message x"] = {"response": "Rewound conversation to before message x.",
                                       "resultType": "success"}
    assert s.zcode_command("/rewind message x") == (True, "Rewound conversation to before message x.")
    assert s._mute_until_send is True
    fed = []
    tr = s._ztr
    tr.on_event = lambda method, params: fed.append(method)      # 翻译器被叫到了没有
    n0 = len(s.log.store.snapshot())
    c.notify("session/event", {"type": "event", "event": {"type": "turn.started", "turnId": "t"}})
    assert fed == [] and len(s.log.store.snapshot()) == n0, "静默期里的事件不进翻译器、不落账"
    c.script["session/send"] = _refused(-32603, "Cannot rewind", "session/send")
    ok, why = s.zcode_command("/rewind message y")
    assert ok is False and "Cannot rewind" in why and s._mute_until_send is False
    c.notify("session/event", {"type": "event", "event": {"type": "turn.started", "turnId": "t2"}})
    assert fed == ["session/event"], "对照：解除静默之后同一个事件就进了翻译器——上面那条确实是被静默挡住的"
    fed.clear()
    c.commands["/rewind message y"] = {"response": "ok", "resultType": "success"}
    assert s.zcode_command("/rewind message y")[0] is True and s._mute_until_send is True
    c.notify("session/event", {"type": "event", "event": {"type": "turn.started", "turnId": "t3"}})
    assert fed == []
    s._zcode_send(c, "下一条")
    assert s._mute_until_send is False, "发下一条消息时解除"


def test_command_result_is_read_from_the_turn_end_event_not_from_the_send_reply(boot, monkeypatch):
    """真基座对 session/send 只应答「收下了」，命令执行成没成写在它那一回合的终态事件里。照读应答
    里回执文本的实现在真基座上永远拿不到回执（实跑：基座退了、这边判成没退，痕迹与换代全没做），
    所以这几条钉住结果的出处。"""
    _two_vendors(boot)
    monkeypatch.setattr(sm, "_COMMAND_WAIT_S", 0.3)
    s = _put(boot.session(cwd=str(boot.tmp), model="glm-5.3"))
    s.start()
    c = boot.clients[-1]
    # 应答里哪怕写了回执文本、终态不来：不算执行成
    c.commands["/rewind message a"] = {"_silent": True,
                                        "reply": {"response": "Rewound conversation to before message a."}}
    ok, why = s.zcode_command("/rewind message a")
    assert ok is False and "没有报这条命令的结果" in why and s._mute_until_send is False
    # 应答里写了回执文本、终态说出错：按没执行成，原因取终态的
    c.commands["/rewind message b"] = {"resultType": "error", "response": "Nothing to rewind",
                                        "reply": {"response": "Rewound conversation to before message b."}}
    assert s.zcode_command("/rewind message b") == (False, "Nothing to rewind")
    # 终态事件报的是失败：原因取它带的错
    c.commands["/rewind message c"] = {"error": {"message": "session not found"}}
    assert s.zcode_command("/rewind message c") == (False, "session not found")
    # 基座明说没收下
    c.commands["/rewind message d"] = {"_silent": True, "reply": {"accepted": False, "reason": "busy"}}
    assert s.zcode_command("/rewind message d") == (False, "busy")
    # 终态到了才算成：回执文本取自终态载荷
    c.commands["/rewind message e"] = {"resultType": "success",
                                        "response": "Rewound conversation to before message e."}
    assert s.zcode_command("/rewind message e") == (True, "Rewound conversation to before message e.")
    # 别的会话的终态不算这一条的
    c.commands["/rewind message f"] = {"_silent": True}
    s._command_done = threading.Event()
    s._note_command_event("session/event", {"type": "turn.completed", "sessionId": "sess_other",
                                            "payload": {"resultType": "success", "response": "别人的"}})
    assert not s._command_done.is_set()
    s._note_command_event("session/event", {"type": "turn.completed", "sessionId": s.session_id,
                                            "payload": {"resultType": "success", "response": "自己的"}})
    assert s._command_verdict() == (True, "自己的")


def test_command_fails_fast_when_the_base_process_dies_mid_command(boot, monkeypatch):
    _two_vendors(boot)
    monkeypatch.setattr(sm, "_COMMAND_WAIT_S", 5.0)        # 要是靠超时收场，这条用例会明显变慢
    s = _put(boot.session(cwd=str(boot.tmp), model="glm-5.3"))
    s.start()
    c = boot.clients[-1]
    c.commands["/rewind message x"] = {"_silent": True, "on_call": lambda _t: s._command_wake("process_exited")}
    t0 = time.time()
    assert s.zcode_command("/rewind message x") == (False, "基座进程在命令执行中间退出了")
    assert time.time() - t0 < 2 and s._mute_until_send is False


def test_rewind_is_not_reported_done_unless_the_store_records_it(boot, client, tmp_path, monkeypatch):
    """基座回了成功、会话库里却没有这次的回退记录：不算回退——读数、换代、痕迹都不动，免得这边说
    「已回退」而接续、回放照旧带着被退掉的那一段。"""
    monkeypatch.setattr(rt, "_REWIND_LAND_WAIT_S", 0.3)
    s = _rewirable(boot, tmp_path, monkeypatch)
    s._zc.commands.clear()
    s._zc.commands[lambda t: t.startswith("/rewind message ")] = {
        "resultType": "success", "response": "Rewound conversation to before message x."}   # 只回执、不写库
    epoch0, gen0, reset0 = s.log.epoch, s._gen, s.ctx_reset_at
    r = client.post("/api/harness/rewind", json={"sid": s.sid, "turns": 1})
    assert r.status_code == 400 and "会话库里没有这次的回退记录" in r.get_json()["err"], r.get_json()
    assert s.ctx_used_live == 507821 and s.ctx_reset_at == reset0
    assert s.log.epoch == epoch0 and s._gen == gen0
    assert not [e for e in _flow(s) if e.get("type") == "raw"]
    assert s._mute_until_send is False, "没回退成就解除静默——不然基座后面的事件进不了会话流，直到再发一条消息"


def test_rewind_requests_are_serialized(boot, client, tmp_path, monkeypatch):
    """两个回退请求前后脚到：后一个在命令锁上等前一个回完再算目标，看到的是回退后的活动链；
    不许插进去顶掉前一个等着的终态（那会让前一个等满时限报「没有报结果」）。"""
    monkeypatch.setattr(sm, "_COMMAND_WAIT_S", 2.0)
    s = _rewirable(boot, tmp_path, monkeypatch)
    land = tdb.rewinder(tmp_path, s.sid)
    seen = []

    def _slow(text):
        seen.append(text)
        time.sleep(0.6)                   # 前一个回退还持着锁：给后一个撞上来的机会
        land(text)
    s._zc.commands.clear()
    s._zc.commands[lambda t: t.startswith("/rewind message ")] = {
        "resultType": "success", "response": "ok", "on_call": _slow}
    out = {}

    def _go(i):
        r = client.app.test_client().post("/api/harness/rewind", json={"sid": s.sid, "turns": 1})
        out[i] = (r.status_code, r.get_json())
    a = threading.Thread(target=_go, args=(0,))
    a.start()
    _wait(lambda: len(seen) == 1)
    b = threading.Thread(target=_go, args=(1,))
    b.start()
    a.join(10)
    b.join(10)
    assert len(out) == 2 and all(v[0] == 200 for v in out.values()), out
    assert sorted(seen) == ["/rewind message m_u1", "/rewind message m_u2"], \
        "后一个退的是回退之后的新末轮；撞进来的话两个目标会是同一条"
    assert not [v for v in out.values() if "没有报" in json.dumps(v[1], ensure_ascii=False)], out
    assert [m["id"] for m in zs.messages(s.sid, tdb.SESS)] == ["m_u0", "m_a0"], "两次回退都落到了库里"


# ================================================================== /rescue

def test_rescue_asks_the_base_to_compact(boot, client, tmp_path, monkeypatch):
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    monkeypatch.setattr(sm, "_session_ctx_window", lambda s: 256000)
    boot.script["session/compact"] = lambda p: {"response": "", "compact": {"state": "accepted"}}
    s = _put(boot.session(session_id=tdb.SESS, cwd=str(boot.tmp), model="glm-5.3"))
    s.start()
    s.ctx_used_live = 240000
    s.last_result = {"usage": {"input_tokens": 240000}, "modelUsage": {}}
    r = client.post("/api/harness/rescue", json={"sid": s.sid})
    j = r.get_json()
    assert r.status_code == 200 and j["ok"] and j["compact"] == "accepted" and j["used"] == 240000
    assert boot.clients[-1].called("session/compact") == [{"sessionId": tdb.SESS}]
    # 上下文要被整体换掉：读数与实报立刻作废（不等压缩开始的状态帧），换的时刻记进档案
    assert s.ctx_used_live == 0 and s.last_result is None and s.ctx_reset_at > 0
    s.ctx_used_live = 100000
    r = client.post("/api/harness/rescue", json={"sid": s.sid})
    assert r.status_code == 400 and "还不到需要救援的程度" in r.get_json()["err"]
    s.ctx_used_live = 240000
    s.busy = True
    r = client.post("/api/harness/rescue", json={"sid": s.sid})
    assert r.status_code == 400 and "AI 正在回复" in r.get_json()["err"]
    s.busy = False
    boot.clients[-1].script["session/compact"] = lambda p: {"response": "", "compact": {"state": "already_running"}}
    r = client.post("/api/harness/rescue", json={"sid": s.sid})
    assert "已在进行中" in r.get_json()["msg"]
    boot.clients[-1].script["session/compact"] = _refused(
        -32603, "Cannot compact while a prompt is running", "session/compact")
    r = client.post("/api/harness/rescue", json={"sid": s.sid})
    assert r.status_code == 400 and "Cannot compact while a prompt is running" in r.get_json()["err"]


def test_rescue_on_an_old_session_migrates_it_first_and_never_touches_the_transcript(boot, client, tmp_path, monkeypatch):
    _two_vendors(boot)
    monkeypatch.setattr(sm, "_session_ctx_window", lambda s: 256000)
    p = _old_transcript(boot.home, OLD, _two_turns())
    before = _digest(p)
    boot.script["session/create"] = lambda q: {"session": {"sessionId": NEW}, "settings": {}}
    boot.script["session/compact"] = lambda q: {"response": "", "compact": {"state": "accepted"}}
    s = _put(boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3"))
    r = client.post("/api/harness/rescue", json={"sid": s.sid})
    assert r.status_code == 200, r.get_json()
    assert s.engine == "zcode" and s.session_id == NEW and s.alive
    assert "importedHistory" in boot.clients[-1].called("session/create")[0]
    assert boot.clients[-1].called("session/compact") == [{"sessionId": NEW}]
    assert _digest(p) == before


# ================================================================== 找回

def test_recoverable_lists_sessions_found_only_in_the_store(boot, client, tmp_path, monkeypatch):
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    sid, sess = "harness_only_in_store_0001", "sess_only_in_store_0001"
    tdb.make_db(str(tmp_path), sid=sid, session_id=sess, msgs=[
        tdb.user("m_%s_import_0" % sess, T0 + 100, "迁移来的问", imported=True),
        tdb.user("m_u1", T0 + 1000, "迁移后的问")], session={"title": "只在库里的会话"})
    registered = "harness_registered_0001"
    tdb.make_db(str(tmp_path), sid=registered, session_id="sess_registered",
                msgs=[tdb.user("r1", T0 + 1000, "登记过的")])
    probe = "harness_probe_0001"
    tdb.make_db(str(tmp_path), sid=probe, session_id="sess_probe",
                msgs=[tdb.user("p1", T0 + 1000, "ping")], session={"title": "ping"})
    with hm._meta_lock:
        hm._meta_load()
        hm._meta[registered] = {"sid": registered, "session_id": "sess_registered", "engine": "zcode"}
    try:
        (boot.home / ".claude" / "projects").mkdir(parents=True, exist_ok=True)
        r = client.get("/api/harness/recoverable")
        j = r.get_json()
        assert j["ok"]
        assert not [x for x in j["items"] if x.get("sid") == registered], "登记过的不列"
        assert not [x for x in j["items"] if x.get("sid") == probe], "测试句式的不列"
        items = [x for x in j["items"] if x.get("sid") == sid]
        assert len(items) == 1
        it = items[0]
        assert (it["session_id"], it["engine"], it["title"], it["human"], it["cwd"]) == (
            sess, "zcode", "只在库里的会话", 2, "D:\\work")
        assert it["last_active"] == T0 + 9000 and it["size"] > 0 and it["human_more"] is False
    finally:
        with hm._meta_lock:
            hm._meta.pop(registered, None)


def test_recover_from_the_store_reuses_the_session_directory(boot, client, tmp_path, monkeypatch):
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    sid, sess = "harness_recover_me_0001", "sess_recover_me_0001"
    gone = str(tmp_path / "这个目录已经不在了")
    assert not os.path.isdir(gone)
    # 迁移备份：before 存迁移前的整条档案，after 存迁到了哪个会话
    zm.backup(sid, "before", meta={"sid": sid, "session_id": OLD, "title": "迁移前的标题", "model": "glm-5.3",
                                   "conn": "Kimi", "scheme": "Kimi", "think": "high", "permission": "auto",
                                   "cwd": gone, "created": T0 + 100})
    zm.backup(sid, "after", old_session_id=OLD, session_id=sess, turns=9)
    migrated_at = zm.recovery_of(sid, sess)["migrated_at"]
    tdb.make_db(str(tmp_path), sid=sid, session_id=sess, msgs=[
        tdb.user("m_%s_import_0" % sess, T0 + 100, "迁移来的问", imported=True),
        tdb.user("m_u1", T0 + 1000, "迁移后的问")],
        session={"time_created": T0 + 500, "time_updated": T0 + 8000, "directory": gone})
    r = client.post("/api/harness/recover", json={"session_id": sess, "sid": sid, "title": "起个名"})
    assert r.get_json() == {"ok": True, "sid": sid}, r.get_json()
    m = hm._meta[sid]
    assert (m["session_id"], m["engine"], m["title"], m["lineage"]) == (sess, "zcode", "起个名", [OLD])
    assert m["migrated_at"] == migrated_at > T0 + 500, "迁移时刻取迁移备份里记的那一个，不是库的创建时刻"
    assert m["created"] == T0 + 100 and m["last_active"] == T0 + 8000
    assert (m["model"], m["conn"], m["scheme"], m["think"], m["permission"]) == (
        "glm-5.3", "Kimi", "Kimi", "high", "auto"), "模型与方案从迁移前的档案带回——不带全这条会话接不上话"
    assert m["cwd"] == str(boot.home), "库里的目录已经不在了：回落后退到用户主目录"
    r = client.post("/api/harness/recover", json={"session_id": sess})
    assert r.get_json() == {"ok": True, "sid": sid}, "找回过一次再找：幂等"
    r = client.post("/api/harness/recover", json={"session_id": "sess_nope", "sid": "../x"})
    assert r.status_code == 404
    r = client.post("/api/harness/recover", json={"session_id": sess, "sid": "harness_not_it_0001"})
    assert r.status_code == 404, "目录名对不上也不认"
    other = "harness00000000000000000000000066"
    tdb.make_db(str(tmp_path), sid=other, session_id="sess_plain", msgs=[tdb.user("p1", T0 + 1000, "问")])
    r = client.post("/api/harness/recover", json={"session_id": "sess_plain"})
    assert r.get_json()["sid"] == other
    plain = hm._meta[other]
    assert plain["migrated_at"] == 0 and plain["lineage"] == []
    assert (plain.get("model"), plain.get("conn"), plain.get("scheme")) == (None, None, None), \
        "库里没记过模型就都空着：跟默认方案走"
    assert os.path.isdir(m["cwd"]), "回落到的目录得真的存在"
    with hm._meta_lock:
        hm._meta.pop(sid, None)
        hm._meta.pop(other, None)


def test_recoverable_does_not_list_the_old_transcript_of_a_migrated_session(boot, client, monkeypatch):
    """迁进基座的旧会话：旧转写还留在 ~/.claude/projects 下，但档案条目认领它（血统链上有旧号）——
    可找回列表不许再列它，否则用户点找回就多出一条回到旧引擎的重复会话。对照：血统链上没有它
    的时候它才是孤儿，会被列出来（证明上面那条确实是被认领挡住的）。"""
    _two_vendors(boot)
    # 样本不能像测试会话（首句命中测试句式的，找回列表本来就不列，证明不了是被认领挡住的）
    old = "7a1c9e53-2b4d-4f60-9a81-b2c3d4e5f607"      # 专属的旧号：共享档案里别的用例也认领 OLD
    _old_transcript(boot.home, old, [
        {"type": "user", "timestamp": "2026-01-01T10:00:00Z", "cwd": "D:\\w", "message": {"content": "把发布说明写完"}},
        {"type": "assistant", "timestamp": "2026-01-01T10:00:05Z", "message": {"content": [{"type": "text", "text": "好"}]}},
        {"type": "user", "timestamp": "2026-01-01T10:01:00Z", "message": {"content": "先列提纲"}},
        {"type": "assistant", "timestamp": "2026-01-01T10:01:05Z", "message": {"content": [{"type": "text", "text": "提纲如下"}]}},
    ])
    owner = "harness_lineage_owner_0001"
    with hm._meta_lock:
        hm._meta_load()
        hm._meta[owner] = {"sid": owner, "session_id": "sess_migrated_owner_0001", "engine": "zcode",
                           "lineage": [old], "title": "迁进基座的会话"}
    try:
        items = client.get("/api/harness/recoverable").get_json()["items"]
        assert not [x for x in items if x.get("session_id") == old], "旧转写属于现存会话，不是孤儿"
        # 直接拿着旧号来找回（比如界面上留着一份旧列表）：回到认领它的那条会话，不另建一条
        with hm._meta_lock:
            before = set(hm._meta)
        r = client.post("/api/harness/recover", json={"session_id": old})
        assert r.get_json() == {"ok": True, "sid": owner}, r.get_json()
        with hm._meta_lock:
            assert set(hm._meta) == before, "没有另建会话"
        with hm._meta_lock:
            hm._meta[owner]["lineage"] = []
        items = client.get("/api/harness/recoverable").get_json()["items"]
        assert [x for x in items if x.get("session_id") == old], "对照：没人认领它时才列出来"
        # 档案条目丢了（注册表被清）、库还在：两路指向的是同一个会话，列表里只许出现库那一条；
        # 拿旧号来找回也回到它（血统链记在迁移备份里），不从旧转写另建一条
        sess = "sess_migrated_owner_0001"
        tdb.wire(monkeypatch, boot.tmp)
        zm.backup(owner, "before", meta={"sid": owner, "session_id": old, "model": "glm-5.3", "conn": "Kimi"})
        zm.backup(owner, "after", old_session_id=old, session_id=sess, turns=2)
        tdb.make_db(str(boot.tmp), sid=owner, session_id=sess, msgs=tdb.dialog(T0, ["迁移后的问", "接着问"]),
                    session={"title": "迁进基座的会话", "directory": str(boot.tmp)})
        with hm._meta_lock:
            hm._meta.pop(owner, None)
        items = client.get("/api/harness/recoverable").get_json()["items"]
        assert [(x.get("sid"), x.get("session_id")) for x in items
                if x.get("session_id") in (old, sess)] == [(owner, sess)], items
        r = client.post("/api/harness/recover", json={"session_id": old})
        assert r.get_json() == {"ok": True, "sid": owner}, r.get_json()
        m = hm._meta[owner]
        assert (m["session_id"], m["engine"], m["lineage"], m["model"], m["conn"]) == (
            sess, "zcode", [old], "glm-5.3", "Kimi")
        # 对照：库也没了，旧转写才重新是孤儿
        os.remove(os.path.join(str(boot.tmp), "zcode", "sessions", owner, "db.sqlite"))
        with hm._meta_lock:
            hm._meta.pop(owner, None)
        items = client.get("/api/harness/recoverable").get_json()["items"]
        assert [x for x in items if x.get("session_id") == old], "对照：库没了才列旧转写"
    finally:
        with hm._meta_lock:
            hm._meta.pop(owner, None)


def test_recover_from_the_store_falls_back_to_the_model_recorded_in_the_store(boot, client, tmp_path, monkeypatch):
    """不是迁来的基座会话（或迁移备份没了）：模型与它归哪个方案按库里的消息上记的——消息记着供应方
    标识与模型名，供应方是方案的固定路由标签，反查得回方案。库里的供应方已经不对应任何方案（方案
    被删了）就只带回模型、方案空着，发送前核对会回落到默认方案。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    from src.harness import launch_cfg as lc, zcode_launch_cfg as zl
    kimi = zl.provider_id(lc.find_profile("Kimi"))
    sid, sess = "harness_recover_plain_001", "sess_recover_plain_001"
    u = tdb.user("m_u1", T0 + 1000, "问")
    u[1]["modelSelection"] = {"providerId": kimi, "modelId": "glm-5.3-flash"}
    tdb.make_db(str(tmp_path), sid=sid, session_id=sess, msgs=[u],
                session={"title": "库里的会话", "directory": str(tmp_path)})
    r = client.post("/api/harness/recover", json={"session_id": sess})
    assert r.get_json() == {"ok": True, "sid": sid}, r.get_json()
    m = hm._meta[sid]
    assert (m.get("model"), m.get("conn"), m.get("scheme")) == ("glm-5.3-flash", "Kimi", "Kimi")
    assert m.get("migrated_at") == 0 and m.get("lineage") in (None, []) and m.get("title") == "库里的会话"
    dead, dsess = "harness_recover_dead_vendor_01", "sess_recover_dead_vendor"
    v = tdb.user("m_u1", T0 + 1000, "问")
    v[1]["modelSelection"] = {"providerId": "fc-gone000", "modelId": "some-model"}
    tdb.make_db(str(tmp_path), sid=dead, session_id=dsess, msgs=[v],
                session={"title": "方案被删了的会话", "directory": str(tmp_path)})
    assert zl.profile_by_provider("fc-gone000") is None
    r = client.post("/api/harness/recover", json={"session_id": dsess})
    assert r.get_json() == {"ok": True, "sid": dead}, r.get_json()
    d = hm._meta[dead]
    assert (d.get("model"), d.get("conn"), d.get("scheme")) == ("some-model", None, None)
    with hm._meta_lock:
        hm._meta.pop(sid, None)
        hm._meta.pop(dead, None)


def test_recoverable_still_lists_the_earlier_session_of_a_directory_whose_latest_is_useless(boot, client,
                                                                                             tmp_path, monkeypatch):
    """一个会话目录里最近活跃的是空会话（测试式的），更早的那条才是正经的：最近的那条被「无用」规则
    屏蔽之后，同目录更早的还列得出来。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    d = "harness_two_sessions_0001"
    tdb.make_db(str(tmp_path), sid=d, session_id="sess_real_old_0001", msgs=tdb.dialog(T0, ["把发布说明写完", "先列提纲"]),
                extra_sessions=[{"id": "sess_test_like_0001", "title": "测试式的空会话", "time_updated": T0 + 90000}],
                session={"title": "正经的会话", "time_updated": T0 + 9000})
    items = client.get("/api/harness/recoverable").get_json()["items"]
    assert [(x.get("sid"), x.get("session_id")) for x in items if x.get("sid") == d] == [(d, "sess_real_old_0001")]
    assert not [x for x in items if x.get("session_id") == "sess_test_like_0001"], "空的那条不列"
    r = client.post("/api/harness/recover", json={"session_id": "sess_real_old_0001", "sid": d})
    assert r.get_json() == {"ok": True, "sid": d}, r.get_json()
    with hm._meta_lock:
        hm._meta.pop(d, None)


def test_recover_from_the_store_brings_back_dropped_and_cut(boot, client, tmp_path, monkeypatch):
    """按库找回的会话，丢了几轮、保留段从哪一刻起也从迁移备份带回——不带回的话被丢的那一段在界面上
    就不再从旧转写回放了。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    sid, sess = "harness_recover_cut_000001", "sess_recover_cut_000001"
    zm.backup(sid, "before", meta={"sid": sid, "session_id": OLD, "lineage": ["gen-a", "gen-b"], "model": "glm-5.3",
                                   "conn": "Kimi", "scheme": "Kimi", "cwd": str(boot.tmp)})
    zm.backup(sid, "after", old_session_id=OLD, session_id=sess, turns=4, dropped_turns=3, kept_from=T0 + 700)
    tdb.make_db(str(tmp_path), sid=sid, session_id=sess, msgs=tdb.dialog(T0, ["迁移后的问", "接着问"]),
                session={"title": "迁进基座的会话", "directory": str(boot.tmp)})
    assert client.post("/api/harness/recover", json={"session_id": sess}).get_json() == {"ok": True, "sid": sid}
    m = hm._meta[sid]
    assert (m["migrated_dropped"], m["migrated_cut"]) == (3, T0 + 700)
    assert m["lineage"] == ["gen-a", "gen-b", OLD], "血统链是迁移前档案里的那几代加直接前代"
    with sm._sessions_lock:
        obj = sm._sessions.pop(sid, None)
    if obj is not None:
        _REAL_KILL(obj)
    again = lf._get_or_create(sid)
    assert (again.migrated_dropped, again.migrated_cut) == (3, T0 + 700), "重建对象也带着"
    with sm._sessions_lock:
        obj = sm._sessions.pop(sid, None)
    if obj is not None:
        _REAL_KILL(obj)
    with hm._meta_lock:
        hm._meta.pop(sid, None)


# ================================================================== 迁移预算、被丢的轮次

def _ms(iso):
    import datetime
    return int(datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def _long_turns(n):
    """n 轮长对话（每轮两百多个 token），第 i 轮在 2026-01-01T10:0i。"""
    rows = []
    for i in range(n):
        rows += [{"type": "user", "timestamp": "2026-01-01T10:0%d:00Z" % i, "cwd": "D:\\w",
                  "message": {"content": "第%d问 " % i + "很长的问题" * 40}},
                 {"type": "assistant", "timestamp": "2026-01-01T10:0%d:05Z" % i,
                  "message": {"content": [{"type": "text", "text": "答%d " % i + "很长的回答" * 40}]}}]
    return rows


def test_migration_records_the_dropped_turns_and_the_cut_in_the_meta(boot, monkeypatch):
    """按名额丢了轮：档案里记下丢了几轮、保留段从哪一刻起（回放以它为界把被丢的那一段从旧转写接
    回来）；模型那侧带着被丢轮次的低价摘要；备份里也记着，找回时带得回。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _long_turns(6))
    boot.script["session/create"] = lambda q: {"session": {"sessionId": NEW}, "settings": {}}
    monkeypatch.setattr(sm, "_session_ctx_window", lambda _s: 62400)        # 名额 = 窗口的一半 − 固定开销 = 1200
    s = boot.session(session_id=OLD, title="旧标题", cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    imp = boot.clients[-1].called("session/create")[0]["importedHistory"]
    assert s.migrated_dropped == 2 and s.migrated_cut == _ms("2026-01-01T10:02:00Z"), "前两轮丢了，保留段从「第2问」起"
    assert imp["messages"][0]["content"].startswith(
        "更早的对话摘要：\n（下面是更早的对话里每一轮用户说的话的第一行，回复与细节没有带）\n· 第0问 ")
    assert imp["messages"][0]["content"].endswith("第2问 " + "很长的问题" * 40)
    assert "· 第1问 " in imp["messages"][0]["content"] and "· 第2问 " not in imp["messages"][0]["content"], \
        "清单只列被丢的那两轮"
    m = hm._meta[s.sid]
    assert (m["migrated_dropped"], m["migrated_cut"]) == (2, s.migrated_cut)
    rec = _backup_records(s.sid)[-1]
    assert (rec["dropped_turns"], rec["kept_from"]) == (2, s.migrated_cut)
    assert imp["createdAt"] == s.migrated_cut
    _REAL_KILL(s)
    with sm._sessions_lock:
        sm._sessions.pop(s.sid, None)
    again = lf._get_or_create(s.sid)
    assert (again.migrated_dropped, again.migrated_cut) == (2, s.migrated_cut), "重建对象也带着"
    # 没丢轮的：两项都是 0
    _old_transcript(boot.home, OLD, _two_turns())
    plain = boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3")
    plain.start()
    assert (plain.migrated_dropped, plain.migrated_cut) == (0, 0)
    assert boot.clients[-1].called("session/create")[0]["importedHistory"]["messages"][0]["content"] == "记住暗号一"


def test_meta_fields_survive_a_bad_value(boot):
    s = boot.session(migrated_dropped="坏", migrated_cut=None)
    assert (s.migrated_dropped, s.migrated_cut) == (0, 0)
    s = boot.session(migrated_dropped=-5, migrated_cut="123")
    assert (s.migrated_dropped, s.migrated_cut) == (0, 123)


def test_transcript_lines_keeps_replaying_the_dropped_turns_from_the_old_transcript(boot, tmp_path, monkeypatch):
    """迁过、而且按名额丢过轮：被丢的那一段库里没有，早于保留段开头的旧转写行照旧回放，再与库里的
    行按时间并起来（用户铁律「历史回放不能丢」）；库里导入首条用户消息开头那段说明（摘要 +「更早的
    N 轮对话没有带过来」）在界面上就是重复的，剥掉。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, [r for i, q in enumerate(("问零", "问一", "问二", "问三")) for r in (
        {"type": "user", "timestamp": "2026-01-01T10:0%d:00Z" % i, "cwd": "D:\\w", "message": {"content": q}},
        {"type": "assistant", "timestamp": "2026-01-01T10:0%d:05Z" % i,
         "message": {"content": [{"type": "text", "text": "答" + q[1:]}]}})])
    tdb.wire(monkeypatch, tmp_path)
    at = lambda i: _ms("2026-01-01T10:0%d:00Z" % i)   # noqa: E731
    lead = "更早的对话摘要：\n（下面是更早的对话里每一轮用户说的话的第一行，回复与细节没有带）\n· 问零\n· 问一\n\n（更早的 2 轮对话没有带过来）\n\n"
    tdb.make_db(str(tmp_path), msgs=[
        tdb.user("m_%s_import_0" % tdb.SESS, at(2), lead + "问二", imported=True),
        tdb.imported_reply("m_%s_import_1" % tdb.SESS, at(2) + 5000, "答二"),
        tdb.user("m_%s_import_2" % tdb.SESS, at(3), "问三", imported=True),
        tdb.imported_reply("m_%s_import_3" % tdb.SESS, at(3) + 5000, "答三"),
        tdb.user("m_u1", at(3) + 60000, "迁移后的问题"), tdb.reply("m_a1", at(3) + 61000, "迁移后的答")])
    s = boot.session(tdb.SID, session_id=tdb.SESS, lineage=[OLD], engine="zcode", migrated_at=T0,
                     migrated_dropped=2, migrated_cut=at(2))
    rows = tx.transcript_lines(s)
    assert [(r["role"], r["text"]) for r in rows] == [
        ("user", "问零"), ("assistant", "答零"), ("user", "问一"), ("assistant", "答一"),
        ("user", "问二"), ("assistant", "答二"), ("user", "问三"), ("assistant", "答三"),
        ("user", "迁移后的问题"), ("assistant", "迁移后的答")]
    assert all("更早的" not in r["text"] for r in rows), "说明剥掉了，界面上只剩用户原话"
    assert [r["ts"] for r in rows[:4]] == ["2026-01-01T10:0%d:%s" % (i, s) for i in (0, 1) for s in ("00Z", "05Z")], \
        "前四行来自旧转写（照它自己的时刻写法）"
    assert [r["ts"] for r in rows[4:]] == [tdb.iso(x) for i in (2, 3) for x in (at(i), at(i) + 5000)] + [
        tdb.iso(at(3) + 60000), tdb.iso(at(3) + 61000)], "后六行来自库：按时间接在后面"
    # 对照一：划不了界（保留段首条自己没有时刻）→ 不并旧转写，说明留着（界面上至少知道有过那一段）
    s.migrated_cut = 0
    rows = tx.transcript_lines(s)
    assert [r["text"] for r in rows if r["role"] == "user"] == [lead + "问二", "问三", "迁移后的问题"]
    # 对照二：旧转写已经不在了 → 只读库，说明照留
    s.migrated_cut = at(2)
    real_for = tx.transcript_for
    monkeypatch.setattr(tx, "transcript_for", lambda _s: None)
    rows = tx.transcript_lines(s)
    assert [r["text"] for r in rows if r["role"] == "user"] == [lead + "问二", "问三", "迁移后的问题"]
    # 对照三：一轮都没丢 → 全读库、不碰旧转写
    s.migrated_dropped = 0
    monkeypatch.setattr(tx, "transcript_for", real_for)
    monkeypatch.setattr(tx, "transcript_for", lambda _s: (_ for _ in ()).throw(AssertionError("不该读旧转写")))
    assert [r["text"] for r in tx.transcript_lines(s) if r["role"] == "user"] == [lead + "问二", "问三", "迁移后的问题"]


def test_merge_by_ts_keeps_undated_rows_next_to_their_neighbours(boot):
    """读不出时刻的行（系统提示、进程结束这类辅助行）沿用相邻那一行的位置：并完还夹在原来的邻居
    之间，不齐刷刷跑到最前头；从旧转写里截被丢的那一段时同理，跟着它前一个有时刻的行走。"""
    old = [{"role": "user", "text": "无时刻的开头", "ts": ""},
           {"role": "user", "text": "问一", "ts": tdb.iso(T0 + 2000)},
           {"role": "system", "text": "进程结束", "ts": ""}]
    new = [{"role": "user", "text": "更早的问", "ts": tdb.iso(T0 + 1000)}]
    assert [r["text"] for r in tx._merge_by_ts(old, new)] == ["更早的问", "无时刻的开头", "问一", "进程结束"]
    assert [r["text"] for r in tx._merge_by_ts(new, [])] == ["更早的问"]
    assert [r["text"] for r in tx._merge_by_ts([{"text": "a", "ts": ""}, {"text": "b", "ts": "坏"}],
                                               [{"text": "c", "ts": ""}])] == ["a", "b", "c"], "都没有时刻：原序"
    mid = [{"role": "user", "text": "问一", "ts": tdb.iso(T0 + 2000)}, {"role": "system", "text": "痕", "ts": ""},
           {"role": "user", "text": "问二", "ts": tdb.iso(T0 + 4000)}]
    assert [r["text"] for r in tx._merge_by_ts(mid, [{"role": "user", "text": "库里的问", "ts": tdb.iso(T0 + 3000)}])] \
        == ["问一", "痕", "库里的问", "问二"], "夹在中间的跟着前一行"
    with_head = [{"role": "system", "text": "开头的提示", "ts": ""}] + mid
    assert [r["text"] for r in tx._dropped_lines(with_head, T0 + 3000)] == ["开头的提示", "问一", "痕"], \
        "早于保留段开头的：开头的提示算在最早那一段里，夹在问一后面的痕跟着问一"
    assert [r["text"] for r in tx._dropped_lines(with_head, T0 + 1000)] == ["开头的提示"], "划界更早：只剩开头那条"
    assert tx._dropped_lines(None, T0) == []


# ================================================================== 读不出来的转写

def _unreadable(home, csid):
    """把旧转写换成一个同名目录：文件在，open() 抛 OSError。"""
    p = _old_transcript(home, csid, _two_turns())
    os.remove(p)
    os.mkdir(p)
    return p


def test_unreadable_transcript_is_a_failed_migration_not_an_empty_history(boot):
    """转写在、读不出来：历史本可以带——前台按「带不成」办（明说、另开、消息照发得出去），后台整个
    不起。不许当成「没有可带的对话」悄悄另开一条空会话。"""
    _two_vendors(boot)
    _unreadable(boot.home, OLD)
    boot.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")
    fg = boot.session(session_id=OLD, title="旧标题", cwd=str(boot.tmp), model="glm-5.3")
    fg.start()
    c = boot.clients[-1]
    assert ["importedHistory" in q for q in c.called("session/create")] == [False], \
        "读都没读出来：没去建带历史的会话，直接按带不成另开"
    assert fg.alive and fg.engine == "zcode" and fg.migrated_at == 0 and fg.lineage == [OLD]
    notes = [n["text"] for n in _notes(fg)]
    assert len(notes) == 1 and "旧会话的历史没能带给基座" in notes[0] and "读不出来" in notes[0], notes
    assert "已经找不到了" not in notes[0], "带不成而另开的，不再说「原来的会话在基座里已经找不到了」"
    assert _backup_records(fg.sid) == [], "读都没读出来：没到备份那一步"
    bg = boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3")
    n = len(boot.clients)
    with pytest.raises(sm.MigrateError) as e:
        bg.start(strict=True)
    assert "读不出来" in str(e.value)
    assert (bg.alive, bg.engine, bg.session_id, bg.migrated_at) == (False, "claude", OLD, 0)
    assert len(boot.clients) == n + 1 and boot.clients[-1].closed, "后台：起的进程收掉，会话原样"
    assert _flow(bg) == [], "后台什么都不说"
    # 这条会话之后每次起进程都再带一次（它还是「历史没带过去」）；基座修好了就带得过去
    os.rmdir(os.path.join(str(boot.home), ".claude", "projects", "proj-x", OLD + ".jsonl"))
    _old_transcript(boot.home, OLD, _two_turns())
    boot.script["session/create"] = lambda q: {"session": {"sessionId": NEW}, "settings": {}}
    assert bg.start() is None and bg.needs_migration() is False and bg.migrated_at > 0


def _refused_for_old_ids():
    """剧本：拿旧会话号（换基座之前的 UUID）来续的一律拒——基座库里没有它们；基座自己的会话号照常续上。"""
    def _resume(p):
        if str(p.get("sessionId") or "").startswith("sess_"):
            return {"settings": {}}
        raise zp.ZcodeProtoError(-32004, "Session not found", method="session/resume")
    return _resume


def test_the_same_failure_is_said_once(boot):
    """带不成是定局的话，这条会话每次起进程都会再听见同一个原因——只说一次。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    boot.script["session/create"] = _reject_import
    boot.script["session/resume"] = _refused_for_old_ids()
    s = boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    assert len(_notes(s)) == 1 and s.needs_migration() is True, "没迁成：下次起进程再带"
    for _ in range(2):
        _REAL_KILL(s)
        assert s.revive_if_dead() is True
        assert s.migrated_at == 0
    assert len(_notes(s)) == 1, "同一个原因不重复说"
    assert len([q for q in boot.clients[-1].called("session/create") if "importedHistory" in q]) == 1, \
        "每次都再带一遍（带着旧历史的建会话又被拒了）"
    assert [q["sessionId"] for q in boot.clients[-1].called("session/resume")] == [NEW], "续的还是上次另开的那个"


# ================================================================== 预起失败的退避

def test_a_failed_warmup_is_not_retried_until_the_profile_changes(boot):
    """预起失败之后不再自动起：否则用户在这条会话里每翻一页历史，后端就起一个基座进程重试迁移再收掉。
    方案表变了、会话换了模型、或者用户发消息时前台起成过，才恢复自动预起。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    boot.script["session/create"] = _reject_import
    s = boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3")
    assert s.warmup() is True and _wait(lambda: not s._warming)
    assert s._warm_failed is not None and len(boot.clients) == 1
    assert [s.warmup() for _ in range(3)] == [False, False, False], "失败了不再自动起"
    assert len(boot.clients) == 1
    stamp = os.stat(str(boot.profiles)).st_mtime_ns
    os.utime(str(boot.profiles), ns=(stamp + 10 ** 9, stamp + 10 ** 9))     # 方案表动了（面板里改过）
    assert s.warmup() is True and _wait(lambda: not s._warming), "方案变了就再试"
    assert len(boot.clients) == 2
    s.model = "glm-5.4"                                                      # 会话换了模型
    assert s.warmup() is True and _wait(lambda: not s._warming)
    assert len(boot.clients) == 3
    boot.script["session/resume"] = _refused(-32004, "Session not found", "session/resume")
    assert s.revive_if_dead() is True and s._warm_failed is None, "前台起成过：恢复自动预起"
    assert s.warmup() is False and len(boot.clients) == 4, "活着就不起（前台那一次是第 4 个）"
    _REAL_KILL(s)
    assert s.warmup() is True and _wait(lambda: not s._warming), "进程没了、没失败过：照常预起"
    assert len(boot.clients) == 5


def test_kill_during_warmup_waits_for_it_and_then_stops_the_process(boot, client):
    """预起还在拉进程的时候点退出：那会儿 alive 是假的，不能回「进程已不在运行」然后几秒后进程活着。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, _two_turns())
    gate, opened = [], []

    def _create(p):
        gate.append(1)
        _wait(lambda: len(opened) == 1, 8)
        return {"session": {"sessionId": NEW}, "settings": {}}
    boot.script["session/create"] = _create
    s = _put(boot.session(session_id=OLD, cwd=str(boot.tmp), model="glm-5.3"))
    assert s.warmup() is True and _wait(lambda: gate)
    assert s.alive is False and s._warming is True
    r = client.post("/api/harness/kill", json={"sid": s.sid})
    assert r.get_json() == {"ok": True}, r.get_json()
    assert s.alive is False and boot.clients[-1].closed and s._warming is False, "等它起完就收掉"
    idle = _put(boot.session(cwd=str(boot.tmp), model="glm-5.3"))
    r = client.post("/api/harness/kill", json={"sid": idle.sid})
    assert r.get_json() == {"ok": True, "note": "进程已不在运行"}, "对照：没在预起、进程不在，照旧说"


# ================================================================== 修复前被降级的旧会话

EMPTY = "sess_downgraded_empty_1"


def _downgraded(boot, tmp_path, monkeypatch, create=None):
    """修复前的版本留下的形状：旧号被换成了一个空的基座会话、旧号只在血统链上、没记迁移时刻；
    那个基座会话里后来又聊了两轮。create 是基座建会话的剧本（缺省：带着历史也建得成）。"""
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    _old_transcript(boot.home, OLD, _two_turns())
    sid = "harness_downgraded_0001"
    tdb.make_db(str(tmp_path), sid=sid, session_id=EMPTY, msgs=tdb.dialog(T0, ["基座里问的", "又问的"]))
    boot.script["session/create"] = create or (lambda q: {"session": {"sessionId": NEW}, "settings": {}})
    return boot.session(sid, session_id=EMPTY, lineage=[OLD], engine="zcode", cwd=str(boot.tmp), model="glm-5.3")


def test_needs_migration_tells_the_shapes_apart(boot):
    _two_vendors(boot)
    assert boot.session(session_id=OLD).needs_migration() is True, "旧会话"
    assert boot.session(session_id=EMPTY).needs_migration() is False, "本来就是基座会话的"
    assert boot.session(session_id=EMPTY, lineage=["sess_older_1"], engine="zcode").needs_migration() is False, \
        "血统链上只有基座的会话号"
    assert boot.session(session_id=NEW, lineage=[OLD], engine="zcode", migrated_at=T0).needs_migration() is False, \
        "迁成了"
    s = boot.session(session_id=EMPTY, lineage=[OLD], engine="zcode")
    assert s.needs_migration() is True, "没记 engine 的老条目：按会话号现认，也认得出"
    s.migrated_at = T0
    assert s.needs_migration() is False
    assert boot.session(session_id=None, lineage=[OLD], engine="zcode").needs_migration() is True


def test_a_session_downgraded_before_the_fix_gets_its_history_carried_on_its_next_start(boot, tmp_path, monkeypatch):
    """修复前被降级的旧会话：起进程时照样迁移——旧转写的全部轮次，加上这个基座会话里已经聊过的几轮，
    一起带给新会话。当前这个会话号进血统链（它的几轮已经在导入段里了）。"""
    s = _downgraded(boot, tmp_path, monkeypatch)
    assert s.needs_migration() is True
    s.start()
    c = boot.clients[-1]
    create = c.called("session/create")[0]
    assert [m["content"] for m in create["importedHistory"]["messages"]] == [
        "记住暗号一", "已记住", "暗号是什么", "是暗号一", "基座里问的", "答：基座里问的", "又问的", "答：又问的"]
    assert create["importedHistory"]["messages"][-1]["timestamp"] == T0 + 14000, \
        "基座会话里那几轮带着自己的时刻（回复记定稿的那一个）"
    assert c.called("session/resume") == [], "不是续那个空会话，是带着全部历史建新的"
    assert [q["sessionId"] for q in c.called("session/subscribe")] == [NEW]
    assert (s.session_id, s.lineage, s.engine) == (NEW, [OLD, EMPTY], "zcode") and s.migrated_at > 0
    assert s.needs_migration() is False
    recs = _backup_records(s.sid)
    assert [r["phase"] for r in recs] == ["before", "after"] and recs[1]["old_session_id"] == EMPTY
    assert recs[0]["meta"]["session_id"] == EMPTY, "迁移前的档案原样留着：回滚靠它"
    assert (hm._meta[s.sid]["lineage"], hm._meta[s.sid]["migrated_at"]) == ([OLD, EMPTY], s.migrated_at)


def test_a_downgraded_session_that_cannot_be_migrated_keeps_its_own_base_session(boot, tmp_path, monkeypatch):
    """补迁移带不成（前台）：明说一声，接着用现在这个基座会话——不新增一条空会话；下次起进程再试。"""
    s = _downgraded(boot, tmp_path, monkeypatch, create=_reject_import)
    s.start()
    c = boot.clients[-1]
    assert ["importedHistory" in q for q in c.called("session/create")] == [True], "带过一次、没带成，没有另开"
    assert [q["sessionId"] for q in c.called("session/resume")] == [EMPTY], "续的还是原来那个"
    assert (s.session_id, s.lineage, s.migrated_at, s.alive) == (EMPTY, [OLD], 0, True)
    assert s.needs_migration() is True, "没迁成：下次再试"
    notes = [n["text"] for n in _notes(s)]
    assert len(notes) == 1 and "旧会话的历史没能带给基座" in notes[0] and "importedHistory too large" in notes[0]
    assert "已经找不到了" not in notes[0]
    assert [q["sessionId"] for q in c.called("session/subscribe")] == [EMPTY]
    _REAL_KILL(s)
    assert s.revive_if_dead() is True and s.session_id == EMPTY and len(_notes(s)) == 1, "同一个原因只说一次"
    # 后台预起：带不成整个不起（和旧会话同一个口径），会话流里也不再多说
    _REAL_KILL(s)
    s._migrate_told, s._warm_failed = None, None
    said = len(_notes(s))
    assert s.warmup() is True and _wait(lambda: not s._warming)
    assert s.alive is False and len(_notes(s)) == said


def test_transcript_lines_drops_the_lone_note_when_not_even_one_turn_fits(boot, tmp_path, monkeypatch):
    """一轮都放不下：库里只留了一条说明（摘要 +「更早的 N 轮对话太长，没能带过来」），整条都是说明、
    没有用户原话。被丢的轮次照旧从旧转写回放，这一条剥完是空的——不出一条空的用户行。对照：旧转写
    已经不在了，说明照留（界面上至少知道有过那一段）。"""
    _two_vendors(boot)
    _old_transcript(boot.home, OLD, [r for i, q in enumerate(("问零", "问一", "问二", "问三")) for r in (
        {"type": "user", "timestamp": "2026-01-01T10:0%d:00Z" % i, "cwd": "D:\\w", "message": {"content": q}},
        {"type": "assistant", "timestamp": "2026-01-01T10:0%d:05Z" % i,
         "message": {"content": [{"type": "text", "text": "答" + q[1:]}]}})])
    tdb.wire(monkeypatch, tmp_path)
    at = lambda i: _ms("2026-01-01T10:0%d:00Z" % i)   # noqa: E731
    note = ("更早的对话摘要：\n（下面是更早的对话里每一轮用户说的话的第一行，回复与细节没有带）\n"
            "· 问零\n· 问一\n· 问二\n· 问三\n\n（更早的 4 轮对话太长，没能带过来）")
    assert zm.strip_lead(note, 4) == "", "样本：整条都是说明"
    tdb.make_db(str(tmp_path), msgs=[tdb.user("m_%s_import_0" % tdb.SESS, at(0), note, imported=True)])
    s = boot.session(tdb.SID, session_id=tdb.SESS, lineage=[OLD], engine="zcode",
                     migrated_at=T0, migrated_dropped=4, migrated_cut=zm.ALL_BEFORE)
    rows = tx.transcript_lines(s)
    assert [(r["role"], r["text"]) for r in rows] == [
        ("user", "问零"), ("assistant", "答零"), ("user", "问一"), ("assistant", "答一"),
        ("user", "问二"), ("assistant", "答二"), ("user", "问三"), ("assistant", "答三")], \
        "回放里只有旧转写那四轮，没有一条空的用户行"
    # 对照：旧转写已经不在了 → 只读库，说明照留
    monkeypatch.setattr(tx, "transcript_for", lambda _s: None)
    assert [(r["role"], r["text"]) for r in tx.transcript_lines(s)] == [("user", note)]


def test_a_recovered_session_leaves_the_pending_list_and_the_sweep_spares_it(boot, client, tmp_path, monkeypatch):
    """删会话没删干净（库被占着留在了盘上）之后：找回列表不列它（用户删过的）；按库找回之后待清清单
    里不再有它、「正在删」的登记撤掉——不然下一次启动补扫会把这条刚找回来的会话连库删掉；之后补扫见它
    在档案里，目录不动。对照：没删过的孤儿照列。"""
    from src import app_state as st
    from src.harness import zcode_launch_cfg as zl, skills_repo as sr
    monkeypatch.setattr(st, "REPLACE_WAIT", 0.0)
    tdb.wire(monkeypatch, tmp_path)
    sid, sess = "harness_pending_0001", "sess_pending_0001"
    other = "harness00000000000000000000000077"
    db = tdb.make_db(str(tmp_path), sid=sid, session_id=sess,
                     msgs=tdb.dialog(T0, ["删过的会话问一", "删过的会话问二"]))
    tdb.make_db(str(tmp_path), sid=other, session_id="sess_never_deleted_0001",
                msgs=tdb.dialog(T0, ["没删过的会话问一", "没删过的会话问二"]))
    home = os.path.join(zl.session_dir(sid), "home")
    left, held = [], open(db, "rb")
    try:
        assert rt._delete_one(sid, left) is None
    finally:
        held.close()
    assert left == [sid] and os.path.isfile(db) and zl.pending_sessions() == [sid], "删不干净：库还在、记进待清清单"
    assert sr._is_retired(home), "对照：删的时候登记过「正在删」"
    try:
        assert [x["sid"] for x in rt._recover_scan_store(set()) if x["sid"] in (sid, other)] == [other], \
            "用户删过、还没删干净的不列；没删过的照列"
        r = client.post("/api/harness/recover", json={"session_id": sess, "sid": sid, "title": "找回来的"})
        assert r.get_json() == {"ok": True, "sid": sid}, r.get_json()
        assert zl.pending_sessions() == [] and not sr._is_retired(home), "找回之后：清单里没有它、登记撤了"
        assert rt._zcode_sweep() == {"cleaned": [], "left": []} and os.path.isfile(db), \
            "之后补扫：它在档案里，会话库不动"
        # 纵深：清单里的条目没被销掉（找回那一半没走到），只要它在档案里，补扫照样不动它、顺手销号
        zl._pending_set(sid, [sess])
        assert rt._zcode_sweep() == {"cleaned": [], "left": []} and os.path.isfile(db) and zl.pending_sessions() == []
    finally:
        with hm._meta_lock:
            hm._meta.pop(sid, None)
            hm._meta.pop(other, None)
        rt._meta_tombstones.discard(sid)
