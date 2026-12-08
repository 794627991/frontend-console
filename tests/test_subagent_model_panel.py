# -*- coding: utf-8 -*-
"""子代理模型面板：问一个不在内存的会话，按档案里记的方案算。

重启后、或会话的内存批被回收后，?sid= 在内存里查不到会话对象。原来这时静默回落默认
方案：面板顶部落在默认方案、列的是默认方案的模型表，不看下拉直接保存，写进的是默认
方案——而那个会话用的是别家（a734 审计 P2-13）。现在与内存对象走同一套算法
（session._profile_for_conn），按档案里的 conn 算；档案里也没有这个会话才回 404。

与 test_session_launch.py 的面板用例分开放：那边的夹具是为启动路径搭的，而且该文件
另有并行改动。这里不起任何进程；方案表、config.json、会话档案全在测试隔离的沙箱里。
"""
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import ai_providers as ap  # noqa: E402
from src.harness import claude_default as cd  # noqa: E402
from src.harness import meta as mt  # noqa: E402
from src.harness import routes as rt  # noqa: E402
from src.harness import session as sm  # noqa: E402
from src.net import proxy as px  # noqa: E402

KIMI = next(t for t in ap.PROVIDERS if t["id"] == "kimi")
SID = "a1b2c3d4e5f60718a1b2c3d4e5f60718"
BIG = "kimi-k3"


def _two_vendors(e, kimi_extra=None, zhipu_extra=None):
    """默认方案「智谱」与别的方案「Kimi」。*_extra：并进各自方案快照的额外键。"""
    profs = [
        {"name": "智谱", "provider": "bigmodel",
         "settings": {"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:37349", "ANTHROPIC_AUTH_TOKEN": "sk-glm",
                              "ANTHROPIC_MODEL": "glm-5.3", "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.4",
                              "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}}},
        {"name": "Kimi", "provider": "kimi",
         "settings": {"env": {"ANTHROPIC_BASE_URL": KIMI["base_url"], "ANTHROPIC_AUTH_TOKEN": "sk-kimi",
                              "ANTHROPIC_MODEL": BIG, "ANTHROPIC_DEFAULT_OPUS_MODEL": BIG,
                              "ANTHROPIC_DEFAULT_HAIKU_MODEL": "kimi-k2.6"}}}]
    profs[0].update(zhipu_extra or {})
    profs[1].update(kimi_extra or {})
    e.profiles.write_text(json.dumps({"profiles": profs, "active": "智谱"}, ensure_ascii=False),
                          encoding="utf-8")


def _read_profiles(e):
    with open(e.profiles, encoding="utf-8") as f:
        return json.load(f)


def _cfg(section):
    """把沙箱 config.json 的若干节换成给定内容（None = 删掉这一节）。"""
    from src import app_state as st

    def _mut(d):
        for k, v in section.items():
            if v is None:
                d.pop(k, None)
            else:
                d[k] = v
    ok, err = st.cfg_commit(_mut)
    assert ok, err


@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会换掉能力表里的代理：用例后原样恢复。"""


@pytest.fixture(autouse=True)
def _own_config(tmp_path, monkeypatch):
    """本文件用自己的 config.json，不读也不写别人的（同 test_session_launch._own_config）。"""
    from src import app_state as st
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(cfg))


@pytest.fixture
def panel(tmp_path, monkeypatch):
    """面板接口会摸到的东西全在 tmp_path 里：方案表、settings.json 现值、会话档案。
    档案用自己的文件与自己的表，不与别的测试文件落下的一张表串。"""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    live = {"ANTHROPIC_BASE_URL": "https://live.example.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": "sk-live", "ANTHROPIC_MODEL": "glm-5.3",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.4",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}
    (home / ".claude" / "settings.json").write_text(json.dumps({"env": live}), encoding="utf-8")
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    monkeypatch.setattr(sm, "_read_live_env", lambda: dict(live))
    monkeypatch.setattr(px, "ensure_direct_if_proxy_down", lambda origin="startup": False)
    monkeypatch.setattr(px, "saved_direct_url",
                        lambda: "https://glm-direct.example.com/anthropic")
    monkeypatch.setattr(px, "route_entry",
                        lambda *a, **k: (None, "测试里不起代理"))
    monkeypatch.setattr(rt, "_ensure_gc", lambda: None)
    monkeypatch.setattr(sm, "_resolve_claude_exe", lambda: ("claude.exe", False))
    monkeypatch.setattr(sm, "_trust_workspace", lambda cwd: None)
    monkeypatch.setattr(sm.HarnessSession, "_reader_loop", lambda self: None)
    monkeypatch.setattr(sm.HarnessSession, "_drain_stderr", lambda self: None)
    from src.doc import doc_tools as _dt
    monkeypatch.setattr(_dt, "runtime_root", lambda: str(tmp_path / "offline_runtime"))
    cd._last_applied_profile["name"] = None
    _cfg({"harness_vision": {"enabled": False, "model": "glm-5.3-flash"}, "harness_roles": None})
    saved = dict(mt._meta)
    monkeypatch.setattr(mt, "_META_FILE", str(tmp_path / "claude_harness.json"))
    monkeypatch.setattr(mt, "_meta_loaded", False)
    mt._meta.clear()
    yield types.SimpleNamespace(tmp=tmp_path, home=home, profiles=tmp_path / "profiles.json")
    mt._meta.clear()
    mt._meta.update(saved)
    cd._last_applied_profile["name"] = None
    with sm._sessions_lock:
        sm._sessions.pop(SID, None)


@pytest.fixture
def client(panel):
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    return app.test_client()


def _archived(conn=None):
    """建一个会话、落档案，再把它从内存里拿掉——重启后 / 内存批被回收后的样子。"""
    s = sm.HarnessSession(SID, model="glm-5.3", conn=conn)
    s.sync_meta()
    with sm._sessions_lock:
        sm._sessions.pop(SID, None)
    assert SID in mt._meta and SID not in sm._sessions
    return s


# ---------------------------------------------------------------- ?sid= 指向不在内存的会话


def test_a_session_that_is_only_in_the_archive_is_answered_by_its_own_vendor(panel, client):
    """面板读到的、随后保存写进去的，都是那个会话自己的方案，不是默认方案。"""
    _two_vendors(panel, {"harness_roles": {"subagent_model": "kimi-k3.1-pro"}})
    _cfg({"harness_roles": {"subagent_model": "glm-5.3"}})
    _archived("Kimi")
    j = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
    assert j["ok"] and j["name"] == "Kimi" and j["is_default"] is False
    assert j["chosen"] == "kimi-k3.1-pro" and j["default_model"] == BIG
    assert "kimi-k3.1-pro" in j["models"] and "glm-5.3" not in j["models"], "模型表是它自己那一家的"
    assert SID not in sm._sessions, "只是问一下：不把档案加载成会话对象"
    # 面板照响应里的 name / is_default 保存（managers.js）→ 落在 Kimi 的快照上，全局 config 不动
    r = client.post("/api/harness/subagent_model",
                    json={"name": j["name"], "subagent_model": BIG})
    assert r.get_json()["ok"], r.get_json()
    kimi = next(p for p in _read_profiles(panel)["profiles"] if p["name"] == "Kimi")
    assert kimi["harness_roles"]["subagent_model"] == BIG
    assert cd._subagent_model_read() == "glm-5.3", "默认方案的子代理模型没被改"


def test_an_archived_session_without_a_vendor_is_on_the_default_one(panel, client):
    """没选过方案的会话、升级前落的档案（没有 conn 这一项）：默认方案。"""
    _two_vendors(panel)
    _cfg({"harness_roles": {"subagent_model": "glm-5.4"}})
    s = _archived()
    j = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
    assert (j["name"], j["is_default"], j["chosen"]) == ("智谱", True, "glm-5.4")
    mt._meta[SID].pop("conn", None)              # 升级前的档案
    j = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
    assert (j["name"], j["is_default"]) == ("智谱", True)
    assert s.conn is None


def test_a_sid_nobody_knows_is_not_answered_as_the_default_vendor(panel, client):
    """档案里也没有这个会话：404，不拿默认方案那一份数充数（看着面板直接保存会写错地方）。
    不带 sid / 带 name 的问法照常。"""
    _two_vendors(panel)
    r = client.get("/api/harness/subagent_model?sid=" + SID)
    assert r.status_code == 404 and "会话不存在" in r.get_json()["err"]
    assert client.get("/api/harness/subagent_model").get_json()["name"] == "智谱"
    assert client.get("/api/harness/subagent_model?name=Kimi").get_json()["name"] == "Kimi"


def test_the_archive_path_gives_what_the_live_object_gives(panel, client):
    """同一个会话，在内存里问与只在档案里问，面板数据逐项相同（同一套算法）。"""
    _two_vendors(panel, {"harness_roles": {"subagent_model": "kimi-k3.1-pro"}})
    for conn in (None, "Kimi"):
        s = _archived(conn)
        off = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
        with sm._sessions_lock:
            sm._sessions[SID] = s
        on = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
        assert off == on and off["ok"], conn
        with sm._sessions_lock:
            sm._sessions.pop(SID, None)
    assert off["name"] == "Kimi", "上一轮确实是别的方案（不是两边都空着所以相等）"


def test_the_agent_models_list_shows_the_generic_model_of_the_same_vendor(panel, client):
    """代理模型清单（/agent_models）段头的「通用子代理模型」同理：会话不在内存时也按它
    自己的方案。"""
    # 默认方案那一份：面板保存后会同步进激活方案的快照（sync_active_profile_subagent），
    # 这个接口读的是快照——这里直接写成同步过的样子
    _two_vendors(panel, {"harness_roles": {"subagent_model": "kimi-k3.1-pro"}},
                 {"harness_roles": {"subagent_model": "glm-5.3"}})
    _cfg({"harness_roles": {"subagent_model": "glm-5.3"}})
    _archived("Kimi")
    j = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert j["ok"] and j["generic"] == "kimi-k3.1-pro"
    assert client.get("/api/harness/agent_models").get_json()["generic"] == "glm-5.3"
    assert client.get("/api/harness/agent_models?sid=" + SID + "0").get_json()["generic"] == "glm-5.3", \
        "没有这个会话：只是显示，回落默认方案"


# ---------------------------------------------------------------- 保存：默认方案分支的入参校验


def test_saving_on_the_default_vendor_takes_only_its_own_models(panel, client):
    """不带方案名（或就是默认方案）写全局 config：只收默认方案模型表里的名字，非字符串
    拒。面板下拉只给表内的，这里是接口直调的兜底——表外的值下发时每次派发都回退重档
    并告警，原值却留在 config 与快照里（a734 审计 P3-22）。"""
    _two_vendors(panel)
    url = "/api/harness/subagent_model"
    for body in ({"subagent_model": BIG},                       # 别家的模型
                 {"subagent_model": "没有这个模型"},
                 {"name": "智谱", "subagent_model": BIG}):
        r = client.post(url, json=body)
        assert r.status_code == 400 and "不在默认方案的模型表里" in r.get_json()["err"], body
    for bad in (None, 1, True, [], {"a": 1}):
        r = client.post(url, json={"subagent_model": bad})
        assert r.status_code == 400 and "字符串" in r.get_json()["err"], bad
    assert cd._subagent_model_read() == "", "被拒的请求一个字都没写"
    j = client.post(url, json={"subagent_model": "glm-5.4[1M]"}).get_json()
    assert j["ok"] and j["subagent_model"] == "glm-5.4", j
    assert cd._subagent_model_read() == "glm-5.4", "表内的照常写入（带窗口后缀的存裸名）"


# ---------------------------------------------------------------- 保存：方案快照里只改一个键


def test_saving_changes_one_key_of_the_scheme_section_and_leaves_the_rest(panel, client):
    """方案快照里的 harness_roles 节只改 subagent_model 一个键，节里别的键原样留着：面板保存后
    的同步、设置页保存配置后的整份同步、存当前为方案（同名覆盖）三条路都这样。原先三条路
    都把它换成只剩一个键——现在节里只有这一个键所以没有功能影响，但以后这一节再加键就会
    被抹掉（a734 审计 P3-25）。"""
    keep = "旧版留下的键"
    _two_vendors(panel, zhipu_extra={
        "harness_roles": {"subagent_model": "glm-5.3-flash", "light_model": keep}})
    _cfg({"harness_roles": {"subagent_model": "glm-5.4"}})

    def _sec():
        return _read_profiles(panel)["profiles"][0]["harness_roles"]

    assert _sec()["light_model"] == keep, "前提：默认方案的节里带着旧键"
    j = client.post("/api/harness/subagent_model", json={"subagent_model": "glm-5.4"}).get_json()
    assert j["ok"], j
    assert _sec() == {"subagent_model": "glm-5.4", "light_model": keep}, "面板保存后的同步"
    assert cd._sync_active_profile_snapshot() == "智谱"
    assert _sec() == {"subagent_model": "glm-5.4", "light_model": keep}, "设置页保存配置后的同步"
    with client.application.test_request_context("/api/claude/profiles/save", method="POST",
                                                 json={"name": "智谱"}):
        rv = cd.claude_profiles_save()
    body = rv[0] if isinstance(rv, tuple) else rv
    assert body.get_json()["ok"], body.get_json()
    assert _sec() == {"subagent_model": "glm-5.4", "light_model": keep}, "存当前为方案（同名覆盖）"
    # 节坏了（不是对象）：照旧重建成只有这一个键，不把坏值带进去
    _two_vendors(panel, zhipu_extra={"harness_roles": ["不是对象"]})
    assert cd.sync_active_profile_subagent() == "智谱"
    assert _sec() == {"subagent_model": "glm-5.4"}
