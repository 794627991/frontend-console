# -*- coding: utf-8 -*-
"""子代理模型面板：问一个不在内存的会话，按档案里记的方案算。

重启后、或会话的内存批被回收后，?sid= 在内存里查不到会话对象。原来这时静默回落默认
方案：面板顶部落在默认方案、列的是默认方案的模型表，不看下拉直接保存，写进的是默认
方案——而那个会话用的是别家（a734 审计 P2-13）。现在与内存对象走同一套算法
（session._profile_for_conn），按档案里的 conn 算；档案里也没有这个会话才回 404。

与 test_session_launch.py 的面板用例分开放：那边的夹具是为启动路径搭的，而且该文件
另有并行改动。这里不起任何进程；方案表、config.json、会话档案、子代理定义文件全在
测试隔离的沙箱里。

/agent_models 与 /agent_model_fix 两节按基座的口径：定义文件在 <storage>/agents（基座实际
加载的那一层）；model 写了具体模型（providerId/modelId 或 custom: 编码）而这个方案的 provider
对不上、或模型不在它表里的，才是「这个方案用不了」——别名、光一个模型名基座都当没写、
跟随主会话。
"""
import json
import os
import pathlib
import sys
import types
from urllib.parse import quote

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
def panel(tmp_path, monkeypatch, fake_zcode):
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
    # 常驻基座：定位、会话准备、协议客户端全是替身（tests/helpers/fake_zcode.py）
    fake_zcode.install(monkeypatch, home)
    real_kill = sm.HarnessSession.kill_proc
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
        mine = sm._sessions.pop(SID, None)
    if mine is not None:
        real_kill(mine)                 # 假客户端的看守线程随它停


@pytest.fixture
def client(panel):
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture
def agents_dir(panel, monkeypatch):
    """基座加载用户级子代理定义的目录（<storage>/agents）指进沙箱：工具目录的数据目录换到 tmp 下，
    取出来的目录先断言在沙箱里。定义文件是用户或别的工具放的，本工具只改不动放——测试替用户放。"""
    from src import app_state as st
    from src.harness import zcode_launch_cfg as zl
    tool = panel.tmp / "tool" / "data"
    monkeypatch.setattr(zl, "_st", types.SimpleNamespace(
        TOOL_DATA_DIR=str(tool), DATA_DIR=str(panel.tmp / "data"),
        REPLACE_WAIT=st.REPLACE_WAIT, replace_retry=st.replace_retry))
    d = zl.agents_dir()
    assert os.path.normcase(os.path.abspath(d)).startswith(
        os.path.normcase(os.path.abspath(str(panel.tmp))) + os.sep), d
    assert os.path.basename(d) == "agents" and os.path.basename(os.path.dirname(d)) == "storage"
    os.makedirs(d)
    return pathlib.Path(d)


def _same_path(a, b):
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def _pid(name):
    """一个方案在基座里的 providerId：定义文件里 providerId/modelId 的写法用它。"""
    from src.harness import launch_cfg as lc, zcode_launch_cfg as zlc
    return zlc.provider_id(lc.find_profile(name))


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


# ------------------------------------- /agent_models：这个方案用不了的模型单列进 invalid


def _agent_def(name, model):
    """一个子代理定义文件的最小形态：frontmatter 的 name / model 两个字段。"""
    return "---\nname: %s\nmodel: %s\n---\n正文。\n" % (name, model)


def _defs(agents_dir, **defs):
    for n, m in defs.items():
        (agents_dir / (n + ".md")).write_text(_agent_def(n, m), encoding="utf-8")


def test_agent_definitions_are_read_from_where_the_base_loads_them(agents_dir, panel, client):
    """扫描根是基座实际加载的 <storage>/agents：这一层直接的 .md / .markdown 都算，子目录里的、
    别处的（Claude 时代的 ~/.claude/agents）不算。只收写了 model 的。"""
    _two_vendors(panel)
    _defs(agents_dir, a="sonnet", b=_pid("Kimi") + "/kimi-k2.6")
    (agents_dir / "c.markdown").write_text(_agent_def("c", "inherit"), encoding="utf-8")
    (agents_dir / "d.txt").write_text(_agent_def("d", "inherit"), encoding="utf-8")
    (agents_dir / "nomodel.md").write_text("---\nname: nomodel\n---\n正文\n", encoding="utf-8")
    old = panel.home / ".claude" / "agents"                       # Claude 时代的位置
    old.mkdir(parents=True)
    (old / "old.md").write_text(_agent_def("old", "sonnet"), encoding="utf-8")
    (agents_dir / "nested").mkdir()
    (agents_dir / "nested" / "in.md").write_text(_agent_def("in", "sonnet"), encoding="utf-8")
    j = client.get("/api/harness/agent_models").get_json()
    assert j["ok"] and j["agents"] == {"a": "inherit", "b": _pid("Kimi") + "/kimi-k2.6", "c": "inherit"}, j
    assert j["agents"]["b"] == _pid("Kimi") + "/kimi-k2.6", "基座认成具体选择的：照原写法给，不拆开"
    assert _same_path(rt._agent_defs()["b"][1], agents_dir / "b.md"), "路径给的是真的定义文件"
    # 面板的「用不了」清单读的也是这个根：默认方案（智谱）下 b 指着别家
    info = client.get("/api/harness/subagent_model").get_json()
    assert info["invalid_defs"] == [{"type": "b", "model": _pid("Kimi") + "/kimi-k2.6"}]
    assert info["following_defs"] == [], "写对了的跟随别名（sonnet、inherit）是有意的，不用提"


def test_agent_models_lists_what_the_scheme_cannot_use_as_invalid(agents_dir, panel, client):
    """定义文件里写了具体模型、这个会话的方案却用不了的——模型在这一家表外，或 providerId 指着
    别家——单列进 invalid：基座派它时解析不了，起不来（不回落主会话）。用得了的不进：providerId
    对得上且在表里的（窗口后缀、$ 档位后缀都不算名字），以及基座当「没写、跟随主会话」的写法
    （别名、光一个模型名、认不出的）。基座认成具体选择的 agents 照原写法带；当没写的给 inherit
    ——照原写法给，段头会把一个基座不认的名字当成这个子代理的模型显示出来。
    custom: 前缀区分大小写：Custom: 开头的不是编码，providerId 成了「Custom:…」，用不了。"""
    _two_vendors(panel)
    _archived("Kimi")        # ?sid= 按那个会话自己的方案（Kimi）算
    kimi, zhipu = _pid("Kimi"), _pid("智谱")
    void = {"bare": "kimi-k2.6", "old-bare": "glm-2-old", "alias": "sonnet", "alias-caps": "Inherit",
            "no-provider": "custom::kimi-k2.6"}                  # 跟随别名、裸模型名、custom 编码里缺 provider 的
    good = {"fine": kimi + "/kimi-k2.6", "windowed": kimi + "/kimi-k3[1M]", "levelled": kimi + "/kimi-k2.6$high",
            "custom-fine": "custom:%s:kimi-k2.6" % quote(kimi, safe="")}
    bad = {"off-table": kimi + "/glm-2-old",                       # 这一家、表外
           "other": zhipu + "/glm-5.3",                            # 指着别家
           "borrowed": zhipu + "/kimi-k2.6",                       # 指着别家——哪怕模型名与本方案表里的重名
           "custom": "custom:%s:glm-2-old" % quote(kimi, safe=""),
           "builtin": "custom:builtin:x:glm-4",                    # 基座内置 provider，不是本方案的
           "caps-custom": "Custom:" + kimi + "/kimi-k2.6"}         # 大写 C：不是编码，providerId 成了「Custom:…」
    _defs(agents_dir, **good)
    _defs(agents_dir, **bad)
    _defs(agents_dir, **void)
    j = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert j["ok"] and j["invalid"] == bad, j
    assert j["agents"] == dict(good, **dict(bad, **{n: "inherit" for n in void})), \
        "基座认成具体选择的照原写法带，当没写的给 inherit"
    info = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
    assert sorted(d["type"] for d in info["invalid_defs"]) == sorted(bad)
    # 写了、基座却不认、当没写的：面板里说一声。写对了的跟随别名（sonnet）是有意的，不算
    ignored = ("bare", "old-bare", "alias-caps", "no-provider")
    assert {(d["type"], d["model"]) for d in info["following_defs"]} == {(n, void[n]) for n in ignored}, info
    # $ 在末尾的属于名字：kimi-k2.6$ 不在表里 → 用不了
    _defs(agents_dir, **{"dollar-edge": kimi + "/kimi-k2.6$"})
    assert client.get("/api/harness/agent_models?sid=" + SID).get_json()["invalid"]["dollar-edge"] \
        == kimi + "/kimi-k2.6$"
    # 换个方案看同一份文件：别家的现在是这一家的（glm-5.3 在智谱表里），这一家的成了别家的；
    # borrowed 换了个方向还是用不了（provider 对上了，模型名却不在智谱表里）
    _defs(agents_dir, **{"back": zhipu + "/glm-5.3[1M]"})
    j = client.get("/api/harness/agent_models?name=智谱").get_json()
    assert set(j["invalid"]) == {"off-table", "fine", "windowed", "levelled", "custom-fine", "custom",
                                 "builtin", "dollar-edge", "borrowed", "caps-custom"}, j["invalid"]


def test_agent_models_invalid_key_is_always_present(agents_dir, panel, client):
    """没有用不了的 invalid 照样在返回里（空对象）——前端按键取，键忽有忽无会让判断写成两套。
    目录整个不存在（没人放过定义文件）也照常回。方案表里存的名字带窗口后缀、定义文件写裸名
    （去后缀比得上）同样不进。"""
    _two_vendors(panel, kimi_extra={"models": [{"id": BIG + "[1M]", "ctx": 1000000}]})
    j = client.get("/api/harness/agent_models").get_json()
    assert j["ok"] and j["agents"] == {} and j.get("invalid") == {}, j
    _archived("Kimi")        # 带窗口后缀的模型表在 Kimi 方案上：带 sid 才按它算
    _defs(agents_dir, bare=_pid("Kimi") + "/" + BIG)
    j = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert j["invalid"] == {} and j["agents"]["bare"] == _pid("Kimi") + "/" + BIG, j


def test_agent_models_still_flags_unusable_models_when_the_generic_lookup_blows_up(agents_dir, panel, client,
                                                                                   monkeypatch):
    """通用子代理那一段算不出来（认会话的方案时抛了，被那一段自己兜住）：用不了的模型照样列进
    invalid。两段各自兜异常，可后一段读的是前一段算出来的方案——那个名字要先置空，前一段抛了后一段才
    读得到；不然后一段跟着抛、被它自己的兜底吞掉，警示静默就没了（用户实测「审计子代理模型不对、
    无法使用」）。方案未知时模型表当空：写了具体模型的都算用不了，裸名照旧不算。"""
    _two_vendors(panel)
    _archived("Kimi")        # ?sid= 按那个会话自己的方案（Kimi）算模型表
    kimi = _pid("Kimi")
    _defs(agents_dir, broken="fc-0000000000/glm-2-old", fine=kimi + "/kimi-k2.6", bare="kimi-k2.6")
    hits = []

    def boom(sid):
        hits.append(sid)
        raise OSError("档案读不了")

    with monkeypatch.context() as m:
        m.setattr(rt, "_sid_profile", boom)
        j = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert hits == [SID], "认会话方案的那一步确实被换成了会抛的"
    assert j["ok"] and j["generic"] == "", j            # 通用子代理那一段确实没算出来
    assert j["invalid"] == {"broken": "fc-0000000000/glm-2-old", "fine": kimi + "/kimi-k2.6"}, j
    j2 = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert j2["invalid"] == {"broken": "fc-0000000000/glm-2-old"}, j2    # 对照：方案认得出来时按 Kimi 的表算


# ------------------------------------- /agent_model_fix：用不了的模型改成跟随主会话


def test_agent_model_fix_rewrites_only_the_model_line_with_a_backup(agents_dir, panel, client):
    """POST /agent_model_fix：把定义文件 frontmatter 的 model 改成 inherit，其余原样；写前备份；
    写后回读；改完 /agent_models 的 invalid 里不再有它；/subagent_model 的 invalid_defs 也跟着少一条。"""
    _two_vendors(panel)
    _archived("Kimi")
    old = _pid("Kimi") + "/glm-2-old"
    body = ("---\nname: broken\nmodel: %s\ndescription: 旧模型\n---\n正文第一行\nmodel: 正文里的不算\n"
            % old)
    (agents_dir / "broken.md").write_text(body, encoding="utf-8")
    _defs(agents_dir, fine=_pid("Kimi") + "/kimi-k2.6")
    before_models = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert before_models["invalid"] == {"broken": old}, before_models
    before_panel = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
    assert before_panel["invalid_defs"] == [{"type": "broken", "model": old}], before_panel
    r = client.post("/api/harness/agent_model_fix", json={"type": "broken", "sid": SID})
    j = r.get_json()
    assert r.status_code == 200 and j["ok"], j
    assert (j["type"], j["from"], j["to"]) == ("broken", old, "inherit"), j
    text = (agents_dir / "broken.md").read_text(encoding="utf-8")
    assert "model: inherit\n" in text and "glm-2-old" not in text, text
    assert "description: 旧模型" in text and "model: 正文里的不算" in text, "frontmatter 其余行与正文原样"
    baks = list(agents_dir.glob("broken.md.bak-*"))
    assert len(baks) == 1 and baks[0].read_text(encoding="utf-8") == body, "写前备份原样留着"
    assert _same_path(j["file"], agents_dir / "broken.md") and _same_path(j["backup"], baks[0]), j
    after = client.get("/api/harness/agent_models?sid=" + SID).get_json()
    assert after["invalid"] == {}, after
    assert after["agents"]["broken"] == "inherit", "agents 照读新值"
    after_panel = client.get("/api/harness/subagent_model?sid=" + SID).get_json()
    assert after_panel["invalid_defs"] == [], after_panel
    # 再点一次：已经是「跟随主会话」→ 拒绝，不改
    r2 = client.post("/api/harness/agent_model_fix", json={"type": "broken", "sid": SID})
    assert r2.status_code == 400 and "不用改" in r2.get_json()["err"], r2.get_json()
    assert len(list(agents_dir.glob("broken.md.bak-*"))) == 1, "被拒的不再留备份"


def test_agent_model_fix_rejects_usable_alias_bare_unknown_and_missing(agents_dir, panel, client):
    """本方案用得了的、别名、光一个模型名：不改；没有这个类型 404；缺 type 400；没有 model 行的文件 400。"""
    _two_vendors(panel)
    _archived("Kimi")
    _defs(agents_dir, fine=_pid("Kimi") + "/kimi-k2.6", alias="sonnet", bare="kimi-k2.6", caps="Inherit")
    (agents_dir / "nomodel.md").write_text("---\nname: nomodel\n---\n正文\n", encoding="utf-8")
    before = {p.name: p.read_text(encoding="utf-8") for p in agents_dir.iterdir()}
    # 没有 model 行：/agent_models 里本来就不出现，所以「找不到」
    r = client.post("/api/harness/agent_model_fix", json={"type": "nomodel", "sid": SID})
    assert r.status_code == 404 and "找不到" in r.get_json()["err"], r.get_json()
    for typ in ("fine", "alias", "bare", "caps"):
        r = client.post("/api/harness/agent_model_fix", json={"type": typ, "sid": SID})
        assert r.status_code == 400 and "不用改" in r.get_json()["err"], (typ, r.get_json())
    r = client.post("/api/harness/agent_model_fix", json={"type": "ghost", "sid": SID})
    assert r.status_code == 404 and "找不到" in r.get_json()["err"], r.get_json()
    r = client.post("/api/harness/agent_model_fix", json={"sid": SID})
    assert r.status_code == 400 and "缺少" in r.get_json()["err"], r.get_json()
    assert {p.name: p.read_text(encoding="utf-8") for p in agents_dir.iterdir()} == before, "被拒的一个字都没写"
    assert not list(agents_dir.glob("*.bak-*")), "被拒的不留备份"


def test_agent_model_fix_checks_the_provider_and_table_of_the_named_vendor(agents_dir, panel, client):
    """带 ?name= / 带 sid：按那个方案的 provider 与模型表判。同一份定义在智谱下用不了（providerId 是
    Kimi 的），在 Kimi 方案下用得了——按被抓的那个方案算。"""
    _two_vendors(panel)
    kimi = _pid("Kimi")
    body = _agent_def("k", kimi + "/kimi-k2.6")
    (agents_dir / "k.md").write_text(body, encoding="utf-8")
    r0 = client.post("/api/harness/agent_model_fix", json={"type": "k", "name": "智谱"})
    assert r0.status_code == 200 and r0.get_json()["ok"], r0.get_json()
    # model 是 frontmatter 末行：改完闭合 --- 仍独占一行，frontmatter 合法（不写坏定义文件）
    fixed = (agents_dir / "k.md").read_text(encoding="utf-8")
    assert fixed == "---\nname: k\nmodel: inherit\n---\n正文。\n", repr(fixed)
    # 对照：Kimi 方案下同一份是用得了的 → 拒绝
    (agents_dir / "k2.md").write_text(_agent_def("k2", kimi + "/kimi-k2.6"), encoding="utf-8")
    r = client.post("/api/harness/agent_model_fix", json={"type": "k2", "name": "Kimi"})
    assert r.status_code == 400 and "不用改" in r.get_json()["err"], r.get_json()
    (agents_dir / "k2.md").unlink()
    # 模型名在本方案的模型表里、providerId 却是别家的：一样用不了（基座按 provider 找），照样给改
    (agents_dir / "k3.md").write_text(_agent_def("k3", kimi + "/glm-5.3"), encoding="utf-8")
    r = client.post("/api/harness/agent_model_fix", json={"type": "k3", "name": "智谱"})
    assert r.status_code == 200 and (r.get_json()["from"], r.get_json()["to"]) == (kimi + "/glm-5.3", "inherit"), \
        r.get_json()
    # /subagent_model 按方案算 invalid_defs，读的也是同一个根：改过的 k、k3 已是「跟随主会话」，不再用不了
    assert client.get("/api/harness/subagent_model?name=智谱").get_json()["invalid_defs"] == []


def test_agent_model_fix_keeps_frontmatter_valid_for_edge_shapes(agents_dir, panel, client):
    """几种边界形态：model 是 frontmatter 末行、CRLF、BOM、未知会话（不拿默认方案的模型表判）。
    改完 frontmatter 闭合行都在、没被黏到值后面；CRLF 保留。"""
    _two_vendors(panel)
    old = _pid("智谱") + "/glm-2-old"
    # 1) model 是末行（无 description）
    (agents_dir / "last.md").write_text("---\nname: last\nmodel: %s\n---\n正文\n" % old, encoding="utf-8")
    # 2) CRLF
    (agents_dir / "crlf.md").write_bytes(
        ("---\r\nname: crlf\r\nmodel: %s\r\ndescription: d\r\n---\r\nbody\r\n" % old).encode("utf-8"))
    # 3) BOM（_parse_agent_def 用 utf-8-sig 读得出来）
    (agents_dir / "bom.md").write_bytes(
        ("\ufeff---\nname: bom\nmodel: %s\ndescription: d\n---\n正文\n" % old).encode("utf-8"))
    for typ in ("last", "crlf", "bom"):
        r = client.post("/api/harness/agent_model_fix", json={"type": typ})
        assert r.status_code == 200 and r.get_json()["ok"], (typ, r.get_json())
    assert (agents_dir / "last.md").read_text(encoding="utf-8") == "---\nname: last\nmodel: inherit\n---\n正文\n"
    assert (agents_dir / "crlf.md").read_bytes() == \
        b"---\r\nname: crlf\r\nmodel: inherit\r\ndescription: d\r\n---\r\nbody\r\n"
    assert (agents_dir / "bom.md").read_text(encoding="utf-8-sig") == \
        "---\nname: bom\nmodel: inherit\ndescription: d\n---\n正文\n"
    assert client.get("/api/harness/agent_models").get_json()["invalid"] == {}
    # 4) 未知会话：不拿默认方案的表来判，拒绝且不改
    (agents_dir / "u.md").write_text(_agent_def("u", _pid("智谱") + "/glm-2-old"), encoding="utf-8")
    r = client.post("/api/harness/agent_model_fix", json={"type": "u", "sid": "不存在的会话"})
    assert r.status_code == 404 and "找不到" in r.get_json()["err"], r.get_json()
    assert "glm-2-old" in (agents_dir / "u.md").read_text(encoding="utf-8"), "被拒的一个字都没改"


# ------------------------------------- 从 Claude 时代迁进来的定义：面板的账与判定口径


def _ledger(defs):
    """往迁移账里摆记录：defs 是 {文件名: 记录}。"""
    from src.harness import zcode_launch_cfg as zl
    doc, ok = zl.read_agents_migration()
    assert ok
    doc["defs"] = defs
    zl._write_agents_migration(doc)


def test_subagent_model_carries_the_migration_ledger(agents_dir, panel, client):
    """没迁过是空列表、账读得出来；迁过的每条带面板要的字段（原写法、解析出的模型、钉在哪一家、状态、
    原因）。账读不出来 legacy_ok 为 false——面板要说一声，不然「迁不了」的定义看着像没迁过。"""
    j = client.get("/api/harness/subagent_model").get_json()
    assert j["ok"] and j["legacy_defs"] == [] and j["legacy_ok"] is True, j
    assert _same_path(j["legacy_dir"], agents_dir), "导入没成的，面板让用户手动放到这里"
    _ledger({"a.md": {"status": "kept", "kind": "unresolved", "name": "甲", "source_model": "glm-x",
                      "source": "C:/u/.claude/agents/a.md", "why": "哪个方案的模型表里都没有「glm-x」",
                      "model_id": "glm-x", "at": "x"},
             "b.md": {"status": "projected", "kind": "model", "name": "乙", "source_model": "glm-5.3",
                      "model_id": "glm-5.3", "profile": "智谱", "written": "fc-x/glm-5.3", "projected": "x",
                      "level": "max"}})
    j = client.get("/api/harness/subagent_model").get_json()
    assert [d["file"] for d in j["legacy_defs"]] == ["a.md", "b.md"]
    assert j["legacy_defs"][0] == {"file": "a.md", "name": "甲", "source": "C:/u/.claude/agents/a.md",
                                   "source_model": "glm-x", "model_id": "glm-x", "level": None, "profile": None,
                                   "status": "kept", "kind": "unresolved", "why": "哪个方案的模型表里都没有「glm-x」",
                                   "written": None, "projected": None}
    assert j["legacy_defs"][1]["level"] == "max", "导入时补的档位也在账上"
    assert (j["legacy_defs"][1]["status"], j["legacy_defs"][1]["profile"], j["legacy_defs"][1]["model_id"]) == (
        "projected", "智谱", "glm-5.3")
    from src.harness import zcode_launch_cfg as zl
    with open(zl.agents_migration_path(), "w", encoding="utf-8") as f:
        f.write("{坏了的账")
    j = client.get("/api/harness/subagent_model").get_json()
    assert j["ok"] and j["legacy_defs"] == [] and j["legacy_ok"] is False, j
    # 账里读不出来时 /agent_models 照旧给得出清单（迁移那一段兜住异常，不耽误预显示）
    _defs(agents_dir, a="sonnet")
    j = client.get("/api/harness/agent_models").get_json()
    assert j["ok"] and j["agents"] == {"a": "inherit"} and j["invalid"] == {}, j


def test_migrated_definitions_are_judged_by_model_name_not_by_who_they_point_at_now(agents_dir, panel, client):
    """从 Claude 时代迁进来、账上解析出了模型的定义：文件里现在钉着哪一家不重要（这条会话建运行时之前
    会换成它自己方案的同一个模型），按「模型名在不在这个方案的模型表里」判。这家没有它的照旧算用不了，
    面板照旧给「改成跟随当前模型」。用户改过的（账上记着）与没迁过的照普通定义判：providerId 是别家
    的就是用不了。"""
    _two_vendors(panel, zhipu_extra={"models": [{"id": "glm-5.3", "ctx": 1000000},
                                                {"id": "kimi-k2.6", "ctx": 256000}]})
    _archived("Kimi")
    kimi = _pid("Kimi")
    # 四份文件写法一样（都钉着 Kimi 那一家），只有账把它们分开：迁进来的、迁进来但这家没有它的、
    # 迁进来又被用户改过的、压根没迁过的
    _defs(agents_dir, **{"m-mine": kimi + "/kimi-k2.6", "m-gone": kimi + "/kimi-k2.6",
                         "m-edited": kimi + "/kimi-k2.6", "plain": kimi + "/kimi-k2.6"})
    _ledger({"m-mine.md": {"kind": "model", "status": "projected", "model_id": "kimi-k2.6", "name": "m-mine"},
             "m-gone.md": {"kind": "model", "status": "absent", "model_id": "glm-2-old", "name": "m-gone"},
             "m-edited.md": {"kind": "model", "status": "user_edited", "model_id": "kimi-k2.6", "name": "m-edited"}})
    # 智谱的表里也有 kimi-k2.6：迁进来的那份虽然钉着别家，不算用不了（这条会话启动时会换成智谱的）
    kimi_q = "?sid=" + SID
    j = client.get("/api/harness/agent_models").get_json()                    # 不带参数 = 默认方案（智谱）
    assert set(j["invalid"]) == {"m-gone", "m-edited", "plain"}, j["invalid"]
    assert j["agents"]["m-mine"] == kimi + "/kimi-k2.6", "agents 照文件里现在的写法带"
    # Kimi 自己的方案：钉着 Kimi 的三份本来就用得了，只剩这家没有它模型的那一份
    j = client.get("/api/harness/agent_models" + kimi_q).get_json()
    assert set(j["invalid"]) == {"m-gone"}, j["invalid"]
    for q in ("", "?name=智谱", kimi_q, "?name=Kimi"):
        info = client.get("/api/harness/subagent_model" + q).get_json()
        want = ["m-gone"] if q in (kimi_q, "?name=Kimi") else ["m-edited", "m-gone", "plain"]
        assert sorted(d["type"] for d in info["invalid_defs"]) == want, q
        assert [d["file"] for d in info["legacy_defs"]] == ["m-edited.md", "m-gone.md", "m-mine.md"]
    # 对照：没有账，同一份文件在智谱下就是用不了的（providerId 是别家的）——按模型名判只给迁进来的
    _ledger({})
    j = client.get("/api/harness/agent_models?name=智谱").get_json()
    assert set(j["invalid"]) == {"m-edited", "m-gone", "m-mine", "plain"}, j["invalid"]
    # 用不了的那份改成跟随：照文件里现在的写法判用不用得了、写前备份，与别的定义同一条路
    r = client.post("/api/harness/agent_model_fix", json={"type": "m-gone", "name": "智谱"})
    assert r.status_code == 200 and r.get_json()["ok"], r.get_json()
    assert (agents_dir / "m-gone.md").read_text(encoding="utf-8").endswith("model: inherit\n---\n正文。\n")
