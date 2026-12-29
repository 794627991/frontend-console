# -*- coding: utf-8 -*-
"""界面上叫 base_url 的地方，永远给上游的真实地址；重试代理的入口不上界面。

用户令（2026-12-06）：「baseurl 永远必须显示正确的上游 baseurl，不能是重试代理的」。
多方案并存后，全局 settings.json 在代理模式下写的 ANTHROPIC_BASE_URL 是重试代理的
入口（终端里的 claude 经它转发）——它不是哪一家的地址。原先三个接口把它原样给界面：
代理面板顶部、设置页高级设置的 BASE_URL、方案卡片。这里钉住：

  · 代理状态接口的 base_url：链路在代理上时还原成真实上游
  · 设置页读到的 BASE_URL、方案列表里的 base_url：各家的真实地址
  · 链路在代理上时点「保存配置」，回传的是界面显示的真实地址——不能把它写进
    settings.json（那等于把终端里的 claude 从代理上摘下来）
  · 存方案 / 同步快照时记的是真实地址，快照不再被入口污染
  · 哪条路都还原不出来时给空串，也不给入口

全部落 tmp_path：settings.json、方案表、代理状态文件都不在用户目录。不联网、不起进程。
代理这一侧只换「settings.json 当前值」这一个入口；直连记忆走真实代码（_saved_direct
与 proxy_state.json），不拿替身绕开它自己的防御。
"""
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import ai_providers as ap  # noqa: E402
from src.harness import claude_default as cd  # noqa: E402
from src.harness import model_table as mt  # noqa: E402
from src.net import proxy as px  # noqa: E402

KIMI = next(t for t in ap.PROVIDERS if t["id"] == "kimi")
GLM = next(t for t in ap.PROVIDERS if t["id"] == "bigmodel")
REAL = next(t for t in ap.PROVIDERS if t["id"] == "deepseek")["base_url"]
ENTRY = "http://127.0.0.1:37349/anthropic"       # 重试代理的入口（路径跟着默认上游走）
BILI_ENTRY = "http://127.0.0.1:18788/bili/" + ENTRY     # 压缩层在链上时的入口
FALLBACK = "https://default.example.com/anthropic"      # 代理的兜底地址（用例里钉死，不读内网网关）
OLD_KEY = "sk-old-1234567890abcdef"
NEW_KEY = "sk-new-1234567890abcdef"


@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会换掉代理的几个入口：用例后原样恢复。"""


@pytest.fixture(autouse=True)
def _own_config(tmp_path, monkeypatch):
    """本文件用自己的 config.json：同步快照会经它读子代理模型那一节，不碰别人的。"""
    from src import app_state as st
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(cfg))


class _FakeCtl:
    """ProxyController 的替身：不起任何进程。"""

    def __init__(self):
        self.running, self.server = False, None
        self.snap = {"in_flight_retries": 0, "last_overload_ts": None, "last_fail": None,
                     "routes": [], "last_route": None}

    def snapshot(self, history_limit=None):
        return self.snap

    def port_in_use(self, host=None, port=None):
        return False

    def ping_existing(self, host=None, port=None):
        return False

    def start(self, host=None, port=None):
        self.running = True          # 只记账：真的 start 会起进程

    def stop(self):
        self.running = False


@pytest.fixture
def env(tmp_path, monkeypatch):
    """settings.json、方案表、代理状态文件全在 tmp_path。代理看到的「settings 当前值」
    由用例经 env.current 给；「记下的直连地址」经 env.remember(地址) 给（走真实的
    _saved_direct，None = 没有记忆）。"""
    from flask import Flask
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(cd, "_claude_dir", lambda: str(home / ".claude"))
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd, "_renew_bot_after_switch", lambda: None)
    monkeypatch.setattr(px, "profile_switch_in_flight", lambda: False)
    monkeypatch.setattr(px, "proxy_intent_active", lambda: False)
    monkeypatch.setattr(px, "queue_re_point", lambda url, was_proxy=None: None)
    state = tmp_path / "proxy_state.json"
    monkeypatch.setattr(px, "PROXY_STATE_PATH", str(state))
    monkeypatch.setattr(px, "_saved_direct", None)
    monkeypatch.setattr(px, "_route_token_cache", None)
    monkeypatch.setattr(px, "_route_resolver", None)
    monkeypatch.setattr(px, "_route_user_stopped", False)
    monkeypatch.setattr(px, "_route_stopped_disk", None)
    monkeypatch.setattr(px, "_bili_mode", "off")
    monkeypatch.setattr(px, "_proxy_notify", lambda: None)
    monkeypatch.setattr(px, "set_proxy_autostart", lambda on: None)
    monkeypatch.setattr(px, "_bili_switching", False)
    monkeypatch.setattr(px._bili, "ping_existing", lambda port=None: False)
    monkeypatch.setattr(px._bili, "stop", lambda: None)
    monkeypatch.setattr(px._ctl, "stop", lambda: None)
    monkeypatch.setattr(px, "_ctl", _FakeCtl())
    monkeypatch.setattr(px._bmgr, "read_current_url", lambda: ns.current)
    monkeypatch.setattr(px, "_profile_direct_url", lambda: None)
    monkeypatch.setattr(px, "_default_direct_url", lambda: FALLBACK)
    monkeypatch.setattr(px._cap, "lookup", lambda *a: None)     # 面板不再去问内网域
    app = Flask(__name__)
    app.register_blueprint(cd.claude_default_bp)
    app.config["TESTING"] = True
    cd._last_applied_profile["name"] = None
    ns = types.SimpleNamespace(current=None, state=state)
    ns.remember = lambda url: monkeypatch.setattr(px, "_saved_direct", url)
    ns.client, ns.settings, ns.profiles = app.test_client(), home / ".claude" / "settings.json", tmp_path / "profiles.json"
    yield ns
    cd._last_applied_profile["name"] = None


def _on_proxy(e, base=REAL):
    """链路在代理上：settings.json 当前值是入口，代理记下的直连地址是 base。"""
    e.current = ENTRY
    e.remember(base)


def _write_settings(e, base, token=OLD_KEY):
    e.settings.write_text(json.dumps({"env": {
        "ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": token}}), encoding="utf-8")


def _env_of(e):
    return json.loads(e.settings.read_text(encoding="utf-8"))["env"]


def _prof(name, base, provider=None):
    p = {"name": name, "settings": {"env": {
        "ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": "sk-" + name}}}
    if provider:
        p["provider"] = provider
    return p


def _write_profiles(e, profiles, active=""):
    e.profiles.write_text(json.dumps({"profiles": profiles, "active": active},
                                     ensure_ascii=False), encoding="utf-8")


def _snapshots(e):
    return {p["name"]: p["settings"]["env"]
            for p in json.loads(e.profiles.read_text(encoding="utf-8"))["profiles"]}


# ---------------------------------------------------------------- 代理状态接口


def test_the_status_hands_out_the_vendor_not_the_proxy_entry(env):
    _on_proxy(env)
    j = px._status_payload()
    assert j["base_url"] == REAL
    assert j["direct_url"] == REAL


def test_the_status_keeps_a_direct_address_as_it_is(env):
    env.current = GLM["base_url"]
    assert px._status_payload()["base_url"] == GLM["base_url"]


def test_without_a_memory_the_status_falls_back_instead_of_showing_the_entry(env):
    _on_proxy(env, base=None)
    assert px._status_payload()["base_url"] == FALLBACK


def test_a_dirty_memory_on_disk_is_not_shown_either(env):
    """proxy_state.json 里被写进了入口（旧版残留）：当没有记忆，走兜底。"""
    env.current = ENTRY
    env.state.write_text(json.dumps({"direct_url": ENTRY}), encoding="utf-8")
    assert px.display_base_url() == FALLBACK


def test_the_display_never_hands_out_an_entry_even_if_the_chain_below_breaks(env, monkeypatch):
    """最后一道闸：哪怕下面的推导哪天退回成入口，给界面的也是空串，不是入口。"""
    env.current = ENTRY
    monkeypatch.setattr(px, "_direct_url", lambda: ENTRY)
    assert px.display_base_url() == ""
    j = px._status_payload()
    assert j["base_url"] == "" and j["direct_url"] == ""


@pytest.mark.parametrize("entry", [ENTRY, BILI_ENTRY, "http://localhost:37349/anthropic",
                                   "http://127.0.0.1:8787/anthropic"])
def test_every_spelling_of_the_entry_is_replaced_by_the_vendor(env, entry):
    env.current = entry
    env.remember(REAL)
    assert px.display_base_url() == REAL
    assert px._status_payload()["base_url"] == REAL


# ---------------------------------------------------------------- 设置页读到的 BASE_URL


def test_the_settings_page_reads_the_vendor_while_the_link_is_on_the_proxy(env):
    _write_settings(env, ENTRY)
    _on_proxy(env)
    _write_profiles(env, [_prof("DeepSeek", REAL, "deepseek")], active="DeepSeek")
    j = env.client.get("/api/claude/api_config").get_json()
    assert j["base_url"] == REAL                       # 不是 http://127.0.0.1:37349/…
    assert j["token_masked"].startswith("sk-old-1") and "sk-old-1234" not in j["token_masked"]


def test_the_settings_page_falls_back_to_what_the_proxy_remembers(env):
    """默认方案是手动建的老方案：快照里存的也是入口，没有模板地址可查。"""
    _write_settings(env, ENTRY)
    _on_proxy(env)
    _write_profiles(env, [_prof("手动", ENTRY)], active="手动")
    assert env.client.get("/api/claude/api_config").get_json()["base_url"] == REAL


def test_the_settings_page_gives_nothing_rather_than_the_entry(env):
    _write_settings(env, ENTRY)
    _on_proxy(env, base=None)
    _write_profiles(env, [_prof("手动", ENTRY)], active="手动")
    assert env.client.get("/api/claude/api_config").get_json()["base_url"] == ""


def test_the_settings_page_never_hands_out_an_entry_even_if_the_chain_below_breaks(env, monkeypatch):
    """最后一道闸：默认方案的端点推导哪天退回成入口，界面拿到的也是空串，不是入口。"""
    _write_settings(env, ENTRY)
    env.current = ENTRY
    env.remember(None)
    _write_profiles(env, [_prof("手动", ENTRY)], active="手动")
    monkeypatch.setattr(mt, "endpoint_of", lambda p: ENTRY)     # 模拟下层坏掉
    assert cd._vendor_base_url(ENTRY) == ""
    assert env.client.get("/api/claude/api_config").get_json()["base_url"] == ""


def test_a_remembered_entry_is_not_used_as_the_vendor(env):
    """代理记下的直连地址自己是入口（脏数据）：不用它；没有别的来源就给空串。"""
    _write_settings(env, ENTRY)
    env.current = ENTRY
    env.remember(ENTRY)
    _write_profiles(env, [_prof("手动", ENTRY)], active="手动")
    assert cd._vendor_base_url(ENTRY) == ""
    assert env.client.get("/api/claude/api_config").get_json()["base_url"] == ""


def test_the_settings_page_leaves_a_direct_address_alone(env):
    _write_settings(env, REAL)
    env.current = REAL
    assert env.client.get("/api/claude/api_config").get_json()["base_url"] == REAL


# ---------------------------------------------------------------- 方案列表


def test_the_profile_list_shows_each_vendors_real_address(env):
    _on_proxy(env)
    _write_profiles(env, [
        _prof("Kimi", ENTRY, "kimi"),                  # 向导建的、快照被入口污染 → 它那家模板的地址
        _prof("DeepSeek", REAL, "deepseek"),           # 本来就是真实地址
        _prof("手动", ENTRY),                          # 默认方案、没模板 → 代理记下的直连地址
        _prof("另一家", "http://localhost:37349/anthropic"),   # 不是默认、也没模板：还原不出来
    ], active="手动")
    j = env.client.get("/api/claude/profiles").get_json()
    got = {p["name"]: p["base_url"] for p in j["profiles"]}
    assert got == {"Kimi": KIMI["base_url"], "DeepSeek": REAL, "手动": REAL, "另一家": ""}
    assert all(not mt.is_own_proxy_url(u) for u in got.values())


# ---------------------------------------------------------------- 保存


def test_saving_in_proxy_mode_does_not_take_the_global_link_off_the_proxy(env):
    """界面显示的是真实地址，用户没改它、只换了密钥，点「保存配置」：回传的不能被写进
    settings.json——那会让终端里的 claude 直连、绕开重试代理。"""
    _write_settings(env, ENTRY)
    _on_proxy(env)
    _write_profiles(env, [_prof("DeepSeek", REAL, "deepseek")], active="DeepSeek")
    shown = env.client.get("/api/claude/api_config").get_json()["base_url"]
    r = env.client.post("/api/claude/api_config", json={
        "token": NEW_KEY, "base_url": shown, "sync_active": True})
    assert r.get_json()["ok"] is True
    saved = _env_of(env)
    assert saved["ANTHROPIC_BASE_URL"] == ENTRY            # 全局链路还在代理上
    assert saved["ANTHROPIC_AUTH_TOKEN"] == NEW_KEY        # 别的字段照常保存
    # 同步进默认方案快照的是真实地址
    assert _snapshots(env)["DeepSeek"]["ANTHROPIC_BASE_URL"] == REAL
    assert _snapshots(env)["DeepSeek"]["ANTHROPIC_AUTH_TOKEN"] == NEW_KEY


def test_saving_a_different_address_in_proxy_mode_writes_it_as_before(env):
    """用户确实改了地址（换成另一家）：照旧写进 settings.json。"""
    _write_settings(env, ENTRY)
    _on_proxy(env)
    _write_profiles(env, [_prof("DeepSeek", REAL, "deepseek")], active="DeepSeek")
    env.client.post("/api/claude/api_config", json={"base_url": GLM["base_url"]})
    assert _env_of(env)["ANTHROPIC_BASE_URL"] == GLM["base_url"]


def test_saving_in_direct_mode_writes_as_before(env):
    _write_settings(env, REAL)
    env.current = REAL
    env.client.post("/api/claude/api_config", json={"base_url": GLM["base_url"]})
    assert _env_of(env)["ANTHROPIC_BASE_URL"] == GLM["base_url"]


def test_a_new_profile_keeps_the_address_the_user_typed(env):
    """高级设置里新建方案：填的是这一家的真实地址，要进 settings、进快照，一步都不丢。"""
    _write_settings(env, ENTRY)
    _on_proxy(env)
    _write_profiles(env, [_prof("DeepSeek", REAL, "deepseek")], active="DeepSeek")
    r = env.client.post("/api/claude/api_config", json={
        "token": "sk-glm-1234567890abcdef", "base_url": GLM["base_url"]})
    assert r.get_json()["ok"] is True
    assert _env_of(env)["ANTHROPIC_BASE_URL"] == GLM["base_url"]
    r = env.client.post("/api/claude/profiles/save", json={"name": "智谱"})
    assert r.get_json()["ok"] is True
    assert _snapshots(env)["智谱"]["ANTHROPIC_BASE_URL"] == GLM["base_url"]


def test_saving_the_current_settings_as_a_profile_stores_the_vendor(env):
    """链路在代理上时点「存当前为方案」：快照记这一家的真实地址，不记入口。"""
    _write_settings(env, ENTRY)
    _on_proxy(env)
    _write_profiles(env, [], active="")
    r = env.client.post("/api/claude/profiles/save", json={"name": "DeepSeek"})
    assert r.get_json()["ok"] is True
    assert _snapshots(env)["DeepSeek"]["ANTHROPIC_BASE_URL"] == REAL


# ---------------------------------------------------------------- ZCode 会话经代理


def _zcode_box(tmp_path, monkeypatch):
    """ZCode 会话准备的落盘都在临时目录里：工具数据目录、技能根、工作目录各占一处。"""
    from src import app_state as st
    from src.harness import skills_repo as sr
    from src.harness import zcode_conn as zc
    from src.harness import zcode_launch_cfg as zl
    tool, data = tmp_path / "zcode-tool" / "data", tmp_path / "zcode-data"
    tool.mkdir(parents=True)
    data.mkdir()
    ns = types.SimpleNamespace(
        TOOL_DATA_DIR=str(tool), DATA_DIR=str(data), REPLACE_WAIT=st.REPLACE_WAIT,
        replace_retry=st.replace_retry, VENDOR_DIR=str(tmp_path / "zres" / "vendor"),
        APP_DIR=str(tmp_path / "zapp"), RUNTIME_DIR=str(tmp_path / "zres" / "runtime"),
        OFFLINE_DIR=str(tmp_path / "zres" / "offline_assets"))
    monkeypatch.setattr(zl, "_st", ns)
    monkeypatch.setattr(zc, "_st", ns)
    skills = tmp_path / "zskills"
    skills.mkdir()
    monkeypatch.setattr(sr, "_SKILLS_DIR", str(skills))
    proj = tmp_path / "zproj"
    proj.mkdir()
    return proj


def test_a_zcode_session_hands_the_entry_only_to_the_base(env, tmp_path, monkeypatch):
    """ZCode 会话经重试代理：入口地址与入口令牌只写进这个会话自己的 provider 配置（基座读它发
    请求）。界面上有地址的地方——代理状态、设置页、方案列表——照旧是上游的真实地址；取入口与
    备配置这两步不改方案表、不改 settings.json；备配置交回的东西里没有地址，接口无从透出。
    代理控制器还是替身：这里只验「取入口」这一步的账，不起任何进程。"""
    from src.harness import launch_cfg as lc
    from src.harness import zcode_launch_cfg as zl
    _write_settings(env, ENTRY)
    _on_proxy(env)
    prof = dict(_prof("DeepSeek", REAL, "deepseek"), route_tag="2b8939917b")
    _write_profiles(env, [prof], active="DeepSeek")
    proj = _zcode_box(tmp_path, monkeypatch)
    settings_before = env.settings.read_text(encoding="utf-8")
    profiles_before = env.profiles.read_text(encoding="utf-8")
    entry, why = px.route_entry(lc.profile_tag(prof), lc.resolve_route, allow_bili=False)
    assert (why, entry[0]) == ("", "http://127.0.0.1:37349/r/2b8939917b") and len(entry[1]) >= 32
    assert px._route_resolver is lc.resolve_route, "标签 → 这一家 的解析回调登记上了"
    info = zl.prepare_session("zsb1", str(proj), prof, via="route", entry=entry)
    with open(info["config_path"], encoding="utf-8") as f:
        cfg = json.load(f)["config"]["providerConfigRules"]["providerRules"][0]["config"]
    assert (cfg["api"]["baseUrl"], cfg["access"]["apiKey"]) == (entry[0], entry[1]), "入口只在这个文件里"
    assert (info["via"], info["env"]["ZCODE_MODEL_RETRY_MAX_RETRIES"]) == ("route", "0")
    # 界面上有地址的地方：照旧是上游
    assert px._status_payload()["base_url"] == REAL
    assert env.client.get("/api/claude/api_config").get_json()["base_url"] == REAL
    shown = {p["name"]: p["base_url"] for p in env.client.get("/api/claude/profiles").get_json()["profiles"]}
    assert shown == {"DeepSeek": REAL}
    assert mt.endpoint_of(prof) == REAL and lc.real_base_url(prof) == REAL.rstrip("/"),         "会话直连时用的也是上游的地址"
    # 取入口与备配置不动方案表、不动 settings.json
    assert env.settings.read_text(encoding="utf-8") == settings_before
    assert env.profiles.read_text(encoding="utf-8") == profiles_before
    # 备配置交回的东西里没有地址、没有令牌
    dumped = json.dumps(info, ensure_ascii=False, default=str)
    assert entry[0] not in dumped and entry[1] not in dumped and "baseUrl" not in dumped
    assert "sk-DeepSeek" not in dumped, "上游密钥也不在里面"
