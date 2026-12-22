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
    _cfg({"harness_roles": None})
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


# ------------------------------------- /agent_models：表外模型单列进 invalid


def _agent_def(name, model):
    """一个子代理定义文件的最小形态：frontmatter 的 name / model 两个字段。定义文件
    目录（~/.claude/agents）是用户或别的工具放的，本工具不写它——测试替用户放。"""
    return "---\nname: %s\nmodel: %s\n---\n正文。\n" % (name, model)


def test_agent_models_lists_out_of_table_models_as_invalid(panel, client, monkeypatch):
    """定义文件里写了方案模型表之外的模型名（也不是 CLI 认的档位别名）：单列进
    invalid——CLI 拿这个名字直接派、不经方案表，上游多半不认识，派出去就失败，
    界面要标出来。别名（大小写不敏感）与带窗口后缀的表内名不进。对照（变异自检）：
    拿掉别名豁免，别名也成了「表外」——豁免确实来自那份名单。"""
    _two_vendors(panel)
    _archived("Kimi")        # ?sid= 按那个会话自己的方案（Kimi）算模型表，不落档案就回落默认方案
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    (agents / "broken.md").write_text(_agent_def("broken", "glm-2-old"), encoding="utf-8")
    (agents / "alias.md").write_text(_agent_def("alias", "sonnet"), encoding="utf-8")
    (agents / "alias-caps.md").write_text(_agent_def("alias-caps", "Opus"), encoding="utf-8")
    (agents / "inherit.md").write_text(_agent_def("inherit", "inherit"), encoding="utf-8")
    (agents / "windowed.md").write_text(_agent_def("windowed", BIG + "[1M]"), encoding="utf-8")
    (agents / "fine.md").write_text(_agent_def("fine", "kimi-k2.6"), encoding="utf-8")
    j = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert j["ok"], j
    assert j["invalid"] == {"broken": "glm-2-old"}, j
    assert set(j["agents"]) == {"broken", "alias", "alias-caps", "inherit",
                                "windowed", "fine"}, j["agents"]
    assert j["agents"]["broken"] == "glm-2-old"     # agents 照旧带原名，前端自己加后缀
    monkeypatch.setattr(rt, "_AGENT_MODEL_ALIASES", frozenset())
    j2 = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert j2["invalid"].get("alias") == "sonnet", j2["invalid"]


def test_agent_models_invalid_key_is_always_present(panel, client):
    """没有表外模型时 invalid 照样在返回里（空对象）——前端按键取，键忽有忽无会让
    判断写成两套。agents 目录整个不存在（没人放过定义文件）也照常回；方案表里存的
    名字带窗口后缀、定义文件写裸名，same_model 去后缀比得上，同样不进。"""
    _two_vendors(panel, kimi_extra={"models": [{"id": BIG + "[1M]", "ctx": 1000000}]})
    j = client.get("/api/harness/agent_models").get_json()
    assert j["ok"] and j["agents"] == {} and j.get("invalid") == {}, j
    _archived("Kimi")        # 带窗口后缀的模型表在 Kimi 方案上：带 sid 才按它算
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    (agents / "bare.md").write_text(_agent_def("bare", BIG), encoding="utf-8")
    j = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert j["invalid"] == {} and j["agents"]["bare"] == BIG, j


def test_agent_models_still_flags_out_of_table_models_when_the_generic_lookup_blows_up(panel, client, monkeypatch):
    """通用子代理那一段算不出来（认会话的方案时抛了，被那一段自己兜住）：表外模型照样列进 invalid。
    两段各自兜异常，可后一段读的是前一段算出来的方案——那个名字要先置空，前一段抛了后一段才读得到；
    不然后一段跟着抛、被它自己的兜底吞掉，表外模型静默不标（用户实测「审计子代理模型不对、无法使用」
    的界面警示就没了）。对照：方案认得出来时只有 broken 进 invalid——两段都跑了，不是碰巧有东西。"""
    _two_vendors(panel)
    _archived("Kimi")        # ?sid= 按那个会话自己的方案（Kimi）算模型表
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    (agents / "broken.md").write_text(_agent_def("broken", "glm-2-old"), encoding="utf-8")
    (agents / "fine.md").write_text(_agent_def("fine", "kimi-k2.6"), encoding="utf-8")

    hits = []

    def boom(sid):
        hits.append(sid)
        raise OSError("档案读不了")

    with monkeypatch.context() as m:
        m.setattr(rt, "_sid_profile", boom)
        j = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert hits == [SID], "认会话方案的那一步确实被换成了会抛的"
    assert j["ok"] and j["generic"] == "", j            # 通用子代理那一段确实没算出来
    assert j["invalid"] == {"broken": "glm-2-old", "fine": "kimi-k2.6"}, j    # 方案未知：模型表当空，非别名都算表外
    j2 = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert j2["invalid"] == {"broken": "glm-2-old"}, j2    # 对照：方案认得出来时按 Kimi 的模型表算，kimi-k2.6 在表里


# ------------------------------------- /agent_model_fix：定义文件里表外模型改成 inherit

def test_agent_model_fix_rewrites_only_the_model_line_with_a_backup(panel, client):
    """POST /agent_model_fix：把定义文件 frontmatter 的 model 改成 inherit，其余原样；写前备份；
    写后回读；改完 /agent_models 的 invalid 里不再有它；/subagent_model 的 invalid_defs 也跟着少一条。"""
    _two_vendors(panel)
    _archived("Kimi")
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    body = "---\nname: broken\nmodel: glm-2-old\ndescription: 旧模型\n---\n正文第一行\nmodel: 正文里的不算\n"
    (agents / "broken.md").write_text(body, encoding="utf-8")
    (agents / "fine.md").write_text(_agent_def("fine", "kimi-k2.6"), encoding="utf-8")
    before_models = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert before_models["invalid"] == {"broken": "glm-2-old"}, before_models
    before_panel = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
    assert before_panel["invalid_defs"] == [{"type": "broken", "model": "glm-2-old"}], before_panel
    r = client.post("/api/harness/agent_model_fix", json={"type": "broken", "sid": SID})
    j = r.get_json()
    assert r.status_code == 200 and j["ok"], j
    assert (j["type"], j["from"], j["to"]) == ("broken", "glm-2-old", "inherit"), j
    text = (agents / "broken.md").read_text(encoding="utf-8")
    assert "model: inherit\n" in text and "glm-2-old" not in text, text
    assert "description: 旧模型" in text and "model: 正文里的不算" in text, "frontmatter 其余行与正文原样"
    baks = list(agents.glob("broken.md.bak-*"))
    assert len(baks) == 1 and baks[0].read_text(encoding="utf-8") == body, "写前备份原样留着"
    after = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert after["invalid"] == {}, after
    assert after["agents"]["broken"] == "inherit", "agents 照读新值"
    after_panel = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
    assert after_panel["invalid_defs"] == [], after_panel
    # 再点一次：已经是 alias（inherit）→ 拒绝，不改
    r2 = client.post("/api/harness/agent_model_fix", json={"type": "broken", "sid": SID})
    assert r2.status_code == 400 and "不用改" in r2.get_json()["err"], r2.get_json()


def test_agent_model_fix_rejects_in_table_alias_unknown_and_missing(panel, client):
    """表内模型 / 别名不改；没有这个类型 404；缺 type 400；没有 model 行的文件 400。"""
    _two_vendors(panel)
    _archived("Kimi")
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    (agents / "fine.md").write_text(_agent_def("fine", "kimi-k2.6"), encoding="utf-8")
    (agents / "alias.md").write_text(_agent_def("alias", "sonnet"), encoding="utf-8")
    (agents / "nomodel.md").write_text("---\nname: nomodel\n---\n正文\n", encoding="utf-8")
    # 没有 model 行：/agent_models 里本来就不出现，所以「找不到」
    r = client.post("/api/harness/agent_model_fix", json={"type": "fine", "sid": SID})
    assert r.status_code == 400 and "不用改" in r.get_json()["err"], r.get_json()
    r = client.post("/api/harness/agent_model_fix", json={"type": "alias", "sid": SID})
    assert r.status_code == 400 and "不用改" in r.get_json()["err"], r.get_json()
    r = client.post("/api/harness/agent_model_fix", json={"type": "ghost", "sid": SID})
    assert r.status_code == 404 and "找不到" in r.get_json()["err"], r.get_json()
    r = client.post("/api/harness/agent_model_fix", json={"sid": SID})
    assert r.status_code == 400 and "缺少" in r.get_json()["err"], r.get_json()
    assert (agents / "fine.md").read_text(encoding="utf-8") == _agent_def("fine", "kimi-k2.6"), "被拒的一个字都没写"
    assert not list(agents.glob("*.bak-*")), "被拒的不留备份"


def test_agent_model_fix_checks_the_table_of_the_named_vendor(panel, client):
    """带 ?name= / 带 sid：按那个方案的模型表判表外。同一份定义在 Kimi 下是表外（kimi-k2.6 不在智谱表），
    在 Kimi 方案下是表内——按被抓的那个方案算。"""
    _two_vendors(panel)
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    body = _agent_def("k", "kimi-k2.6")
    (agents / "k.md").write_text(body, encoding="utf-8")
    # 默认方案（智谱）下 kimi-k2.6 是表外
    r0 = client.post("/api/harness/agent_model_fix", json={"type": "k", "name": "智谱"})
    assert r0.status_code == 200 and r0.get_json()["ok"], r0.get_json()
    # model 是 frontmatter 末行：改完闭合 --- 仍独占一行，frontmatter 合法（不写坏定义文件）
    fixed = (agents / "k.md").read_text(encoding="utf-8")
    assert fixed == "---\nname: k\nmodel: inherit\n---\n正文。\n", repr(fixed)
    # 对照：Kimi 方案下同样的名字是表内 → 拒绝
    (agents / "k2.md").write_text(_agent_def("k2", "kimi-k2.6"), encoding="utf-8")
    r = client.post("/api/harness/agent_model_fix", json={"type": "k2", "name": "Kimi"})
    assert r.status_code == 400 and "不用改" in r.get_json()["err"], r.get_json()
    (agents / "k2.md").unlink()
    # /subagent_model 按方案算 invalid_defs：改过的 k 不再是表外
    assert any(d["type"] == "k" for d in client.get("/api/harness/subagent_model?name=智谱").get_json()["invalid_defs"]) is False


def test_agent_model_fix_keeps_frontmatter_valid_for_edge_shapes(panel, client):
    """几种边界形态：model 是 frontmatter 末行、CRLF、BOM、未知会话（不拿默认方案的模型表判）。
    改完 frontmatter 闭合行都在、没被黏到值后面；CRLF 保留。"""
    _two_vendors(panel)
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    # 1) model 是末行（无 description）
    (agents / "last.md").write_text("---\nname: last\nmodel: glm-2-old\n---\n正文\n", encoding="utf-8")
    # 2) CRLF
    (agents / "crlf.md").write_bytes(b"---\r\nname: crlf\r\nmodel: glm-2-old\r\ndescription: d\r\n---\r\nbody\r\n")
    # 3) BOM（_parse_agent_def 用 utf-8-sig 读得出来）
    (agents / "bom.md").write_bytes(("\ufeff---\nname: bom\nmodel: glm-2-old\ndescription: d\n---\n正文\n").encode("utf-8"))
    # 4) BOM + CRLF 组合
    (agents / "bomcrlf.md").write_bytes(b"\xef\xbb\xbf---\r\nname: bomcrlf\r\nmodel: glm-2-old\r\ndescription: d\r\n---\r\nbody\r\n")
    for typ in ("last", "crlf", "bom", "bomcrlf"):
        r = client.post("/api/harness/agent_model_fix", json={"type": typ})
        assert r.status_code == 200 and r.get_json()["ok"], (typ, r.get_json())
    assert (agents / "last.md").read_text(encoding="utf-8") == "---\nname: last\nmodel: inherit\n---\n正文\n"
    assert (agents / "crlf.md").read_bytes() == b"---\r\nname: crlf\r\nmodel: inherit\r\ndescription: d\r\n---\r\nbody\r\n"
    assert (agents / "bom.md").read_text(encoding="utf-8-sig") == "---\nname: bom\nmodel: inherit\ndescription: d\n---\n正文\n"
    assert (agents / "bom.md").read_bytes().startswith(b"\xef\xbb\xbf"), "原文件带 BOM：写回保留 BOM"
    assert (agents / "bomcrlf.md").read_bytes() == (
        b"\xef\xbb\xbf---\r\nname: bomcrlf\r\nmodel: inherit\r\ndescription: d\r\n---\r\nbody\r\n"), "BOM 与 CRLF 同时保留"
    assert client.get("/api/harness/agent_models").get_json()["invalid"] == {}
    # 4) 未知会话：不拿默认方案的表来判，拒绝且不改
    (agents / "u.md").write_text("---\nname: u\nmodel: glm-2-old\n---\n正文\n", encoding="utf-8")
    r = client.post("/api/harness/agent_model_fix", json={"type": "u", "sid": "不存在的会话"})
    assert r.status_code == 404 and "找不到" in r.get_json()["err"], r.get_json()
    assert "glm-2-old" in (agents / "u.md").read_text(encoding="utf-8"), "被拒的一个字都没改"


def test_agent_model_fix_takes_the_last_model_line_when_frontmatter_has_several(panel, client):
    """frontmatter 有多行 model（YAML 重复键通行语义：后值覆盖前值）：显示判定与改写都认最后一行。"""
    _two_vendors(panel)
    _archived("Kimi")
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    body = "---\nname: multi\nmodel: glm-5.3\nmodel: glm-2-old\n---\n正文\n"
    (agents / "multi.md").write_text(body, encoding="utf-8")
    before = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert before["invalid"] == {"multi": "glm-2-old"}, before
    r = client.post("/api/harness/agent_model_fix", json={"type": "multi", "sid": SID})
    assert r.status_code == 200 and r.get_json()["ok"], r.get_json()
    fixed = (agents / "multi.md").read_text(encoding="utf-8")
    assert fixed == "---\nname: multi\nmodel: glm-5.3\nmodel: inherit\n---\n正文\n", repr(fixed)
    after = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert after["invalid"] == {} and after["agents"]["multi"] == "inherit", after


def test_agent_model_fix_preserves_bom_and_prunes_old_backups(panel, client):
    """写回保留原文件的 BOM；同一份定义自动留的写前备份只留最近 5 份（旧 .bak 清掉，手工名不碰）。"""
    _two_vendors(panel)
    _archived("Kimi")
    agents = panel.home / ".claude" / "agents"
    agents.mkdir()
    bom_body = "\ufeff---\nname: bom2\nmodel: glm-2-old\ndescription: d\n---\n正文\n"
    (agents / "bom2.md").write_bytes(bom_body.encode("utf-8"))
    for i in range(7):
        (agents / ("bom2.md.bak-20200101-00000%d" % i)).write_text("old-%d" % i, encoding="utf-8")
    (agents / "bom2.md.bak-manual").write_text("手工命名的备份", encoding="utf-8")
    r = client.post("/api/harness/agent_model_fix", json={"type": "bom2", "sid": SID})
    assert r.status_code == 200 and r.get_json()["ok"], r.get_json()
    raw = (agents / "bom2.md").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "原文件带 BOM：写回仍带 BOM"
    assert raw.decode("utf-8-sig") == "---\nname: bom2\nmodel: inherit\ndescription: d\n---\n正文\n"
    baks = sorted(p.name for p in agents.glob("bom2.md.bak-*"))
    auto = [n for n in baks if n != "bom2.md.bak-manual"]
    assert len(auto) == 5, baks       # 7 份旧 + 新 1 = 8 → 留最近 5 份
    assert "bom2.md.bak-manual" in baks, "手工命名的文件不碰"
    assert "bom2.md.bak-20200101-000000" not in baks and "bom2.md.bak-20200101-000002" not in baks, baks
    assert not list(agents.glob("*.tmp*")), "临时文件不残留"


def test_agent_bak_path_adds_a_suffix_on_collision(tmp_path, monkeypatch):
    """备份路径带微秒时间戳；撞上同名文件时换递增后缀（同秒并发不互相覆盖）。"""
    p = str(tmp_path / "x.md")

    class FakeTime:
        time = staticmethod(lambda: 1735689600.25)
        strftime = staticmethod(rt.time.strftime)
        localtime = staticmethod(rt.time.localtime)

    monkeypatch.setattr(rt, "time", FakeTime)
    a = rt._agent_bak_path(p)
    stamp = FakeTime.strftime("%Y%m%d-%H%M%S", FakeTime.localtime(1735689600.25)) + "-250000"
    assert a == p + ".bak-" + stamp, a
    open(a, "w", encoding="utf-8").write("old")
    b = rt._agent_bak_path(p)
    assert b == a + "-1", b
