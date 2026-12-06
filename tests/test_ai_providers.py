# -*- coding: utf-8 -*-
"""AI 供应商模板与「连接 AI」（src/harness/ai_providers.py）。

用户令（2026-12-05）：选供应商、粘贴密钥，其余自动配好。这里钉住：

  · 模板表的形状（每家都有地址 / 密钥页 / 旗舰与轻快模型 / 窗口），档位映射给每个档位
    都给值（写入是「只改给出的键」——上一家残留的档位不清掉会打到不存在的模型）
  · 公司网关那一条只来自可裁剪的域：那个域不在，表里就没有它
  · 验证把供应商的回答分类并翻译成能照着做的话；不通就一个字不写
  · 连接 = settings.json 的 env + 识图 + 方案表 + 激活，走的是方案切换那同一套
  · 方案切换路由本身在抽出临界区之后行为不变

不联网：urlopen 一律换成替身；代理联动与会话续命换成记录器（真跑会碰用户数据）。
settings.json 与方案表落 tmp_path（测试隔离的临时目录，不在 C 盘的用户目录）。
"""
import io
import json
import os
import sys
import types
import urllib.error

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import capability as _cap  # noqa: E402
from src.harness import ai_providers as ap  # noqa: E402
from src.harness import claude_default as cd  # noqa: E402
from src.net import proxy as px  # noqa: E402

DEEPSEEK = next(t for t in ap.PROVIDERS if t["id"] == "deepseek")
_REAL_SANITIZE = cd._sanitize_prev_profile    # env 夹具会把它换成「不动」；测真函数要先留住


# ---------------------------------------------------------------- 替身

class _Resp:
    def __init__(self, status=200, body=b"{}"):
        self.status, self._b = status, body

    def read(self, n=-1):
        # 不消耗：同一个应答可以给多次请求用（连接两次的用例靠它；消耗式的话第二次读到
        # 空的，会被「响应体必须是模型应答」正确地拒掉，看起来像实现出了问题）
        return self._b if n is None or n < 0 else self._b[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(code, msg="boom"):
    body = json.dumps({"type": "error", "error": {"type": "x", "message": msg}}).encode("utf-8")
    return urllib.error.HTTPError("https://x/y", code, "err", {}, io.BytesIO(body))


class _Net:
    """urlopen 的替身：按 (方法, 路径尾) 给结果，并记下每一次请求。"""

    def __init__(self):
        self.rules = {}
        self.calls = []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.calls.append({"url": url, "method": req.get_method(),
                           "auth": req.headers.get("Authorization") or "",
                           "xkey": req.headers.get("X-api-key") or "",
                           "body": (req.data or b"").decode("utf-8", "replace")})
        last2 = "/".join(url.split("/")[-2:])           # 规则键：路径尾两段（v1/models）或最后一段（models）
        hit = self.rules.get(url)
        if hit is None:
            hit = self.rules.get(last2, self.rules.get(last2.split("/")[-1]))
        if hit is None:
            raise urllib.error.URLError("no rule for " + url)
        if isinstance(hit, Exception):
            raise hit
        return hit

    def urls(self):
        return [c["url"] for c in self.calls]


def ok_msg():
    """供应商对那条最小测试消息的真实形态应答（Anthropic Messages 的 message 对象）。
    每次给新的：_Resp.read 会把内部的字节读走，同一个实例读第二次就是空的。
    「通过验证」的用例必须用它——空对象 {}、登录页都不算模型应答（对抗评审 2026-12-06）。"""
    return _Resp(200, b'{"id":"msg_1","type":"message","role":"assistant",'
                     b'"content":[{"type":"text","text":"hi"}],"model":"m","stop_reason":"end_turn"}')


@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会 reset 能力表（验「可裁剪的域不在」）：用例后原样恢复。"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    from flask import Flask
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(cd, "_claude_dir", lambda: str(home / ".claude"))
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))   # 双保险
    calls = []
    monkeypatch.setattr(cd, "_sanitize_prev_profile", lambda d: None)      # 读代理记忆：不碰
    monkeypatch.setattr(cd, "_renew_bot_after_switch", lambda: calls.append("renew"))
    monkeypatch.setattr(px, "queue_re_point", lambda url, was_proxy=None: calls.append(("repoint", url)))
    monkeypatch.setattr(px, "profile_switch_in_flight", lambda: False)
    monkeypatch.setattr(px, "proxy_intent_active", lambda: False)
    net = _Net()
    monkeypatch.setattr(ap, "_open", net)       # 本模块唯一发请求的口（不跟随重定向的那个）
    app = Flask(__name__)
    app.register_blueprint(cd.claude_default_bp)
    app.config["TESTING"] = True
    cd._last_applied_profile["name"] = None
    _cfg(monkeypatch, {"harness_roles": {"light_model": "old-light", "audit_mode": "warn"}})
    yield types.SimpleNamespace(tmp=tmp_path, home=home, client=app.test_client(),
                                net=net, calls=calls,
                                settings=home / ".claude" / "settings.json",
                                profiles=tmp_path / "profiles.json")
    cd._last_applied_profile["name"] = None


def _cfg(monkeypatch, section):
    """把 config.json 的若干节换成给定内容（先清掉这几个节的旧值）。"""
    from src import app_state as st

    def _mut(d):
        for k, v in section.items():
            if v is None:
                d.pop(k, None)
            else:
                d[k] = v
    ok, err = st.cfg_commit(_mut)
    assert ok, err


def _settings(e):
    """一份「上一家」的 settings.json：用户自己的东西 + 旧密钥、旧端点、旧档位。"""
    d = {"permissions": {"allow": ["mcp__mine"], "defaultMode": "auto"},
         "env": {"ANTHROPIC_AUTH_TOKEN": "old-token",
                 "ANTHROPIC_BASE_URL": "https://old.example.com/anthropic",
                 "ANTHROPIC_MODEL": "old-main",
                 "ANTHROPIC_DEFAULT_HAIKU_MODEL": "old-haiku",
                 "ANTHROPIC_DEFAULT_SONNET_MODEL": "old-sonnet",
                 "ANTHROPIC_DEFAULT_OPUS_MODEL": "old-opus"}}
    e.settings.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def _read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def _differs(a, b):
    """比对函数自检：拿两个已知不同的东西比一次，它必须报不同。"""
    assert a != a + b"x", "比对函数坏了：不同的内容报成了相同"
    return a != b


# ---------------------------------------------------------------- 模板表与映射规则

def test_every_template_spells_out_a_complete_provider():
    ids = [t["id"] for t in ap.PROVIDERS]
    assert len(ids) == len(set(ids)), ids
    for t in ap.PROVIDERS:
        assert t["name"] and t["base_url"].startswith("https://"), t
        assert t["key_url"].startswith("https://"), t
        assert t["flagship"] and t["fast"] and int(t["ctx"]) > 0, t
        assert t.get("note"), t
    assert sum(1 for t in ap.PROVIDERS if t.get("recommend")) == 1
    assert ap.default_id() == "deepseek"


def test_plan_env_fills_every_slot_for_every_template():
    env_keys = {k for _s, k, _n in cd._MODEL_SLOTS} | {n for _s, _k, n in cd._MODEL_SLOTS if n}
    for t in ap.PROVIDERS:
        env = ap.plan_env(t, " sk-test ")
        assert env["ANTHROPIC_AUTH_TOKEN"] == "sk-test", "密钥要去首尾空白"
        assert env["ANTHROPIC_BASE_URL"] == t["base_url"]
        assert env_keys <= set(env), (t["id"], env_keys - set(env))
        for k in env_keys:
            assert "[" not in env[k], (t["id"], k)             # 显示名不带窗口后缀
        assert env["ANTHROPIC_MODEL"] == env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == t["flagship"]
        assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == (t.get("mid") or t["flagship"])
        assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == t["fast"]
        assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == (t.get("sub") or t["fast"])
        assert env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == str(t["ctx"])
        assert env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] == "90"


def test_company_gateway_comes_only_from_the_trimmed_domain(monkeypatch):
    from src.lanzi import gateway
    _cap.reset()
    try:
        assert [t["id"] for t in ap.all_providers(cd)] == [t["id"] for t in ap.PROVIDERS]
        assert ap.default_id(cd) == "deepseek"
        assert ap.find("company-gateway", cd) is None
        _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
        got = ap.find("company-gateway", cd)
        assert got and got["base_url"] == gateway.BASE_URL and got["keep_vision"] is True
        assert [t["id"] for t in ap.all_providers(cd)][0] == "company-gateway"
        assert ap.default_id(cd) == "company-gateway"
        # 档位与网关自己那份映射一致（两条路配出来不能打架）
        env = ap.plan_env(got, "k", cd._MODEL_SLOTS)
        assert all(env[k] == v for k, v in gateway.MODELS.items())
    finally:
        _cap.reset()


def test_public_rows_never_carry_a_key_and_mark_the_current_one():
    env = {"ANTHROPIC_BASE_URL": DEEPSEEK["base_url"] + "/", "ANTHROPIC_AUTH_TOKEN": "sk-x"}
    base = ap._current_base_url(cd, env)
    assert base == DEEPSEEK["base_url"] and "sk-x" not in base     # 尾斜杠去掉，密钥不跟进来
    row = ap._public(DEEPSEEK, base)
    assert row["current"] is True and "sk-x" not in json.dumps(row)
    assert row["models"][0] == DEEPSEEK["flagship"] and row["key_url"]
    assert ap._public(DEEPSEEK, DEEPSEEK["base_url"])["current"] is True
    assert ap._public(DEEPSEEK, "")["current"] is False


# ---------------------------------------------------------------- 验证

@pytest.mark.parametrize("code,why", [(401, "bad_key"), (403, "bad_key"), (402, "no_quota"),
                                      (404, "no_model"), (429, "rate_limited"),
                                      (500, "server"), (400, "rejected")])
def test_verify_sorts_the_provider_answer(env, code, why):
    env.net.rules["v1/messages"] = _http_error(code, "key is bad")
    ok, got, detail, status = ap.verify(DEEPSEEK["base_url"], "sk-1", DEEPSEEK["flagship"])
    assert (ok, got, status) == (False, why, code) and "key is bad" in detail
    req = env.net.calls[0]
    assert req["url"] == DEEPSEEK["base_url"] + "/v1/messages" and req["method"] == "POST"
    assert req["auth"] == "Bearer sk-1"
    assert json.loads(req["body"])["model"] == DEEPSEEK["flagship"]


def test_verify_passes_on_a_real_answer_and_reports_unreachable(env):
    env.net.rules["v1/messages"] = ok_msg()
    assert ap.verify(DEEPSEEK["base_url"], "sk-1", DEEPSEEK["flagship"])[:2] == (True, "ok")
    env.net.rules["v1/messages"] = urllib.error.URLError("timed out")
    ok, why, detail, status = ap.verify(DEEPSEEK["base_url"], "sk-1", DEEPSEEK["flagship"])
    assert (ok, why, status) == (False, "unreachable", 0) and "timed out" in detail
    env.net.rules["v1/messages"] = TimeoutError()
    assert ap.verify(DEEPSEEK["base_url"], "sk-1", DEEPSEEK["flagship"])[1] == "unreachable"


def test_explain_tells_a_beginner_what_to_do():
    for why in ("bad_key", "no_quota", "no_model", "rate_limited", "server", "unreachable", "rejected"):
        s = ap.explain(why, DEEPSEEK, "x")
        assert s and s != why and "内网" not in s, (why, s)
    assert DEEPSEEK["key_url"] in ap.explain("bad_key", DEEPSEEK)
    assert DEEPSEEK["flagship"] in ap.explain("no_model", DEEPSEEK)
    assert "api.deepseek.com" in ap.explain("unreachable", DEEPSEEK)


def test_models_list_tries_both_auth_headers_and_tolerates_a_closed_endpoint(env):
    env.net.rules["v1/models"] = _http_error(401)
    env.net.rules["models"] = _Resp(200, json.dumps({"data": [{"id": "m1"}, {"id": "m2"}]}).encode("utf-8"))
    assert ap.list_models("https://x.example.com/anthropic", "sk-9") == ["m1", "m2"]
    v1 = [c for c in env.net.calls if c["url"].endswith("/v1/models")]     # 先试补 /v1：两种鉴权头各一次
    assert [(c["auth"], c["xkey"]) for c in v1] == [("Bearer sk-9", ""), ("", "sk-9")]
    rest = [c for c in env.net.calls if not c["url"].endswith("/v1/models")]  # 再试原样拼接：第一种头就通了
    assert [(c["url"], c["auth"], c["xkey"]) for c in rest] == [("https://x.example.com/anthropic/models", "Bearer sk-9", "")]
    env.net.rules.clear()
    assert ap.list_models("https://x.example.com/anthropic", "sk-9") is None    # 拿不到不算错
    assert ap.list_models("", "k") is None


# ---------------------------------------------------------------- 读接口

def test_get_lists_providers_and_whether_ai_is_connected(env):
    """对外形态（可裁剪的域不在）：表里只有内置的几家，默认选中推荐的那一家。"""
    _cap.reset()
    _settings(env)
    j = env.client.get("/api/claude/providers").get_json()
    assert j["ok"] is True and j["configured"] is True and j["default"] == "deepseek"
    assert j["providers"][0]["id"] == "deepseek" and j["providers"][0]["recommend"] is True
    assert not [r for r in j["providers"] if r["current"]]
    assert "old-token" not in json.dumps(j)                              # 读接口不带密钥
    env.settings.write_text("{}{}", encoding="utf-8")                  # 读不出来：没配
    j = env.client.get("/api/claude/providers").get_json()
    assert j["configured"] is False
    assert env.net.calls == []                                          # 读接口不探网


def test_get_marks_the_provider_in_use_and_puts_the_company_gateway_first(env):
    from src.lanzi import gateway
    _cap.reset()
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    env.settings.write_text(json.dumps({"env": {
        "ANTHROPIC_AUTH_TOKEN": "sk-secret-token-value",
        "ANTHROPIC_BASE_URL": gateway.BASE_URL}}), encoding="utf-8")
    j = env.client.get("/api/claude/providers").get_json()
    assert j["providers"][0]["id"] == "company-gateway" and j["default"] == "company-gateway"
    assert [r["id"] for r in j["providers"] if r["current"]] == ["company-gateway"]
    assert "sk-secret-token-value" not in json.dumps(j)                 # 读接口不带密钥


# ---------------------------------------------------------------- 连接

def test_connect_configures_everything_and_activates(env):
    _settings(env)
    cd._write_profiles({"profiles": [{"name": "旧方案", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "t0"}}}], "active": "旧方案"})
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _Resp(200, json.dumps({"data": [{"id": "deepseek-v4-pro"}, {"id": "deepseek-flash"}]}).encode("utf-8"))
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": " sk-new "})
    assert r.status_code == 200, r.get_json()
    j = r.get_json()
    assert j["ok"] is True and j["name"] == "DeepSeek" and "notice" not in j, j
    # settings.json：env 整份换新，用户自己的东西一个不少
    d = _read(env.settings)
    assert d["permissions"] == {"allow": ["mcp__mine"], "defaultMode": "auto"}
    env_now = d["env"]
    assert env_now["ANTHROPIC_AUTH_TOKEN"] == "sk-new"
    assert env_now["ANTHROPIC_BASE_URL"] == DEEPSEEK["base_url"]
    assert env_now["ANTHROPIC_MODEL"] == env_now["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "deepseek-v4-pro"
    assert env_now["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "deepseek-v4-pro"
    assert env_now["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "deepseek-flash"
    assert env_now["CLAUDE_CODE_SUBAGENT_MODEL"] == "deepseek-flash"
    assert env_now["ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME"] == "deepseek-flash"
    assert env_now["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "1000000"
    # 方案表：多出这一家并激活，旧方案还在
    p = _read(env.profiles)
    assert p["active"] == "DeepSeek" and [x["name"] for x in p["profiles"]] == ["旧方案", "DeepSeek"]
    prof = p["profiles"][1]
    assert prof["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-new"
    assert prof["provider"] == "deepseek"
    # 识图：模型用这家的轻快模型，端点与密钥**留空**——与主会话同源（vision_mcp._endpoints：
    # 留空就去读 settings.json）。不再把密钥抄一份进 config.json
    assert prof["harness_vision"]["enabled"] is True
    assert prof["harness_vision"]["model"] == "deepseek-flash"
    assert prof["harness_vision"]["base_url"] == "" and prof["harness_vision"]["api_key"] == ""
    # 三角色：没带节 → 上一家的显式模型档被清，偏好留着
    from src import app_state as st
    roles = json.load(open(st.CONFIG_FILE, encoding="utf-8-sig"))["harness_roles"]
    assert "light_model" not in roles and roles["audit_mode"] == "warn"
    assert cd._last_applied_profile["name"] == "DeepSeek"
    assert ("repoint", DEEPSEEK["base_url"]) in env.calls and "renew" in env.calls
    assert env.net.urls()[0].endswith("/v1/messages")       # 先验证后写


def test_connect_clears_a_stale_api_key_left_in_settings(env):
    """用户以前手放过 ANTHROPIC_API_KEY：向导只换 AUTH_TOKEN 的话旧的那把还留着，走全局
    settings 的终端 claude / 机器人会同时带两种鉴权头。另一把键写空串（与给会话覆盖文件
    的双写同一个口径），空串不当成「用 x-api-key」（对抗审计 2026-12-06）。"""
    _settings(env)
    d = _read(env.settings)
    d["env"]["ANTHROPIC_API_KEY"] = "stale-api-key"
    env.settings.write_text(json.dumps(d), encoding="utf-8")
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _Resp(200, json.dumps({"data": [{"id": "deepseek-v4-pro"}]}).encode("utf-8"))
    j = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-new"}).get_json()
    assert j["ok"] is True, j
    assert _read(env.settings)["env"]["ANTHROPIC_API_KEY"] == ""
    from src.harness import launch_cfg as lc
    prof = next(p for p in _read(env.profiles)["profiles"] if p["name"] == "DeepSeek")
    assert lc.credential(prof) == ("bearer", "sk-new")      # 空串的那把不参与判断


def test_vision_answers_are_merged_under_the_lock(env, monkeypatch):
    """人工判定表有几个写方（识图面板 / 连接向导 / 方案模型表），各改各的模型名。原来都是
    锁外读整表、改完整键替换：读到旧快照的那个写方会把别人刚标的模型名盖掉。现在锁内
    现读现改——这里让「锁外读」只能读到过时的空表，别人标的模型名照样还在（旧写法下
    会被抹光）。"""
    from src import app_state as st
    from src.harness import vision as v
    _cfg(monkeypatch, {"harness_vision": {"enabled": False,
                                          "mm_user": {"someone-marked": True, "GLM-5.4": True}}})
    orig = v._vision_load
    monkeypatch.setattr(v, "_vision_load", lambda: dict(orig(), mm_user={}))   # 锁外读到的是过时的空快照
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _Resp(200, b"{}")
    assert env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "k"}).get_json()["ok"] is True
    mu = json.load(open(st.CONFIG_FILE, encoding="utf-8-sig"))["harness_vision"]["mm_user"]
    assert mu["someone-marked"] is True and mu["GLM-5.4"] is True             # 别人标的还在
    # 模板的结论写进去了：DeepSeek 的主模型不识图、flash 识图
    assert mu["deepseek-v4-pro"] is False and mu["deepseek-flash"] is True
    # 方案模型表那个写方：同样只动表里这些模型名
    assert cd._sync_mm_user([{"id": "deepseek-flash", "vision": None}]) == ""
    mu = json.load(open(st.CONFIG_FILE, encoding="utf-8-sig"))["harness_vision"]["mm_user"]
    assert "deepseek-flash" not in mu and mu["deepseek-v4-pro"] is False and mu["someone-marked"] is True


def test_connect_refuses_on_a_bad_key_and_touches_nothing(env):
    _settings(env)
    before = env.settings.read_bytes()
    env.net.rules["v1/messages"] = _http_error(401, "Invalid API key")
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-wrong"})
    j = r.get_json()
    assert j["ok"] is False and j["why"] == "bad_key" and DEEPSEEK["key_url"] in j["err"], j
    assert _differs(before, env.settings.read_bytes()) is False
    assert not env.profiles.exists() and env.calls == []


def test_connect_can_skip_verification_when_asked(env):
    _settings(env)
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-new", "verify": False})
    assert r.get_json()["ok"] is True and env.net.calls == []       # 没联网，直接写
    assert _read(env.settings)["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-new"


def test_connecting_twice_updates_the_key_instead_of_adding_rows(env):
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    for k in ("sk-one", "sk-two"):
        assert env.client.post("/api/claude/providers/connect",
                               json={"id": "deepseek", "key": k}).get_json()["ok"] is True
    p = _read(env.profiles)
    assert [x["name"] for x in p["profiles"]] == ["DeepSeek"] and p["active"] == "DeepSeek"
    assert p["profiles"][0]["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-two"


def test_connecting_to_another_provider_replaces_every_slot(env):
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "k1", "verify": False})
    r = env.client.post("/api/claude/providers/connect", json={"id": "kimi", "key": "k2", "verify": False})
    assert r.get_json()["ok"] is True
    e = _read(env.settings)["env"]
    assert "deepseek" not in json.dumps(e) and e["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "kimi-k2.7-code"
    assert e["CLAUDE_CODE_SUBAGENT_MODEL"] == "kimi-k3"
    assert _read(env.profiles)["active"] == "Kimi"
    assert cd._read_profiles()["profiles"][0]["name"] == "DeepSeek"     # 上一家留着，随时切回


def test_the_company_gateway_keeps_vision_settings_that_point_at_itself(env, monkeypatch):
    """公司网关上哪个模型能识图由用户在识图面板定：现配置的端点就是网关时原样带走。"""
    from src.lanzi import gateway
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")     # 能力表的改动由夹具还原
    for base in (gateway.BASE_URL, ""):                         # 显式指向网关 / 留空（与主会话同源）
        _cfg(monkeypatch, {"harness_vision": {"enabled": True, "model": "my-vision-model",
                                              "mcp_prompt": "看图", "base_url": base,
                                              "api_key": "vk" if base else ""}})
        _settings(env)
        env.net.rules["v1/messages"] = ok_msg()
        env.net.rules["v1/models"] = _http_error(404)
        r = env.client.post("/api/claude/providers/connect", json={"id": "company-gateway", "key": "k"})
        assert r.get_json()["ok"] is True
        e = _read(env.settings)["env"]
        assert e["ANTHROPIC_BASE_URL"] == gateway.BASE_URL and all(e[k] == v for k, v in gateway.MODELS.items())
        assert env.net.urls()[0] == gateway.BASE_URL + "/v1/messages"
        prof = next(x for x in _read(env.profiles)["profiles"] if x["name"] == "公司网关")
        assert prof["harness_vision"]["model"] == "my-vision-model"
        assert prof["harness_vision"]["base_url"] == base
        assert prof["harness_vision"].get("api_key", "") == ("vk" if base else "")
    # 现识图配置指向别家（外部供应商）：不带——带了等于切到网关之后，图片还带着外部的
    # 密钥发往外部（对抗评审 2026-12-06 复现）。识图回落与主会话同源（网关）
    _cfg(monkeypatch, {"harness_vision": {"enabled": True, "model": "deepseek-flash",
                                          "mcp_prompt": "看图", "base_url": DEEPSEEK["base_url"],
                                          "api_key": "sk-external"}})
    env.net.rules["v1/messages"] = ok_msg()
    assert env.client.post("/api/claude/providers/connect", json={"id": "company-gateway", "key": "k"}
                           ).get_json()["ok"] is True
    prof = next(x for x in _read(env.profiles)["profiles"] if x["name"] == "公司网关")
    assert "harness_vision" not in prof
    from src import app_state as st
    v = json.load(open(st.CONFIG_FILE, encoding="utf-8-sig")).get("harness_vision", {})
    assert v.get("base_url", "") == "" and v.get("api_key", "") == "", "外部的端点与密钥不许留下"


def test_vision_follows_the_main_session_and_keeps_the_users_switch(env, monkeypatch):
    """连上就能识图（从没配过的默认开）；用户在识图面板里关掉的，不替他打开；
    识图的端点与密钥永远跟主会话同源，config.json 里不再多落一份密钥。"""
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _http_error(404)
    from src import app_state as st

    def vision():
        return json.load(open(st.CONFIG_FILE, encoding="utf-8-sig")).get("harness_vision", {})
    # 用户关过识图：换一家之后还是关的，模型换成新家的
    _cfg(monkeypatch, {"harness_vision": {"enabled": False, "model": "old-vision", "base_url": "", "api_key": ""}})
    env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-new"})
    v = vision()
    assert v["enabled"] is False and v["model"] == "deepseek-flash"
    assert v["base_url"] == "" and v["api_key"] == "" and "sk-new" not in json.dumps(v)
    # 从没配过识图（新用户）：默认开
    _cfg(monkeypatch, {"harness_vision": None})
    env.client.post("/api/claude/providers/connect", json={"id": "kimi", "key": "sk-kimi"})
    v = vision()
    assert v["enabled"] is True and v["model"] == ap.find("kimi")["vision"]
    assert v["base_url"] == "" and v["api_key"] == "" and "sk-" not in json.dumps(v)
    # 识图留空 = 与主会话同源：解析出来就是 settings.json 里的端点与密钥（vision_mcp 的口径）
    from src.harness import vision_mcp
    for k in ("HARNESS_VISION_BASE_URL", "HARNESS_VISION_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert vision_mcp._endpoints() == [(ap.find("kimi")["base_url"], "sk-kimi")]


def test_connect_waits_while_a_switch_is_in_flight(env, monkeypatch):
    _settings(env)
    monkeypatch.setattr(px, "profile_switch_in_flight", lambda: True)
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "k", "verify": False})
    assert r.status_code == 409 and r.get_json()["ok"] is False
    assert not env.profiles.exists()


def test_connect_never_rewrites_an_unreadable_settings_file(env):
    env.settings.write_text('{"env": {"ANTHROPIC_AUTH_TOKEN": "x"', encoding="utf-8")   # 半截 JSON
    before = env.settings.read_bytes()
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "k", "verify": False})
    j = r.get_json()
    assert j["ok"] is False and "读不出来" in j["err"], j
    assert _differs(before, env.settings.read_bytes()) is False
    assert not env.profiles.exists() and env.calls == []


def test_connect_rejects_unknown_provider_and_blank_key(env):
    _settings(env)
    assert env.client.post("/api/claude/providers/connect", json={"id": "nope", "key": "k"}).status_code == 404
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "   "})
    assert r.status_code == 400 and env.calls == [] and not env.profiles.exists()


# ---------------------------------------------------------------- 连接：方案表与方案名
# 对抗评审 2026-12-06 的三条：方案表读不出来被整份覆盖（P1）、同名手动方案被覆盖（P2）、
# 验证只认状态码（P2）。下面每条都是先复现缺陷、再钉住修法。

BROKEN_TABLES = [
    '{"profiles": [{"name": "手动A", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "a"}}, {"name": "手动B"',  # 半截
    '{"profiles": "不是列表", "active": "手动A"}',                       # 结构不对
    '{"profiles": ["不是一条方案"]}',                                     # 列表里有坏条目
]


@pytest.mark.parametrize("broken", BROKEN_TABLES)
def test_connect_never_rewrites_an_unreadable_profile_table(env, broken):
    """方案表读不出来 = 用户手动存的方案可能还在里面：一个字都不许动。早前把它当成空表，
    加上向导那一条再落盘——手动方案全没了，这个文件也没有备份。"""
    _settings(env)
    env.profiles.write_text(broken, encoding="utf-8")
    before = env.profiles.read_bytes()
    sb = env.settings.read_bytes()
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-new", "verify": False})
    j = r.get_json()
    assert j["ok"] is False and "没动它" in j["err"], j
    assert _differs(before, env.profiles.read_bytes()) is False
    assert _differs(sb, env.settings.read_bytes()) is False       # 方案表没换成，settings 也不动
    assert env.calls == [] and cd._last_applied_profile["name"] is None
    # 对照：文件不存在 / 是好表 → 照常写
    env.profiles.unlink()
    assert env.client.post("/api/claude/providers/connect",
                           json={"id": "deepseek", "key": "sk-new", "verify": False}).get_json()["ok"] is True
    env.profiles.write_text('{"profiles": [{"name": "手动A"}], "active": "手动A"}', encoding="utf-8")   # 带 BOM 也读得出
    raw = env.profiles.read_bytes()
    env.profiles.write_bytes(b"\xef\xbb\xbf" + raw)
    assert env.client.post("/api/claude/providers/connect",
                               json={"id": "kimi", "key": "k", "verify": False}).get_json()["ok"] is True
    # 名字带不带 BOM 都读得出；已有的方案留着（只读的 _read_profiles 认 utf-8，这里按字节读）
    names = [x["name"] for x in json.loads(env.profiles.read_text(encoding="utf-8-sig"))["profiles"]]
    assert names == ["手动A", "Kimi"]


def test_saving_or_deleting_a_profile_never_rewrites_an_unreadable_table(env):
    """同病的两个老接口：存方案、删方案也是读-改-写这张表。"""
    for broken in BROKEN_TABLES:
        env.profiles.write_text(broken, encoding="utf-8")
        before = env.profiles.read_bytes()
        r = env.client.post("/api/claude/profiles/save", json={"name": "新方案"})
        assert r.get_json()["ok"] is False and "没动它" in r.get_json()["err"]
        r = env.client.post("/api/claude/profiles/del", json={"name": "手动A"})
        assert r.get_json()["ok"] is False and "没动它" in r.get_json()["err"]
        assert _differs(before, env.profiles.read_bytes()) is False
    # 好表：照常
    env.profiles.write_text('{"profiles": [{"name": "A"}, {"name": "B"}], "active": "A"}', encoding="utf-8")
    assert env.client.post("/api/claude/profiles/del", json={"name": "A"}).get_json()["ok"] is True
    assert [x["name"] for x in cd._read_profiles()["profiles"]] == ["B"] and cd._read_profiles()["active"] == ""
    # 只读的那些用法不受影响：读不出来当空表（找不到方案就不切）
    env.profiles.write_text("{not json", encoding="utf-8")
    assert cd._read_profiles() == {"profiles": [], "active": ""}
    assert env.client.post("/api/claude/profiles/apply", json={"name": "A"}).status_code == 404


def test_connect_keeps_a_manual_profile_that_happens_to_have_the_same_name(env):
    """向导的方案名用模板显示名。「DeepSeek」「Kimi」正是人最爱给手动方案起的名字——
    撞上了不覆盖那一条，向导的另存一个，并告诉用户。"""
    manual = {"name": "DeepSeek", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "my-old"}},
              "harness_roles": {"light_model": "my-light"}}
    _settings(env)
    cd._write_profiles({"profiles": [manual], "active": "DeepSeek"})
    before = json.dumps(manual, sort_keys=True, ensure_ascii=False)
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _http_error(404)
    j = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-new"}).get_json()
    assert j["ok"] is True and j["name"] == "DeepSeek（2）"
    assert "没有动它" in j["notice"] and "DeepSeek（2）" in j["notice"], j
    p = _read(env.profiles)
    assert [x["name"] for x in p["profiles"]] == ["DeepSeek", "DeepSeek（2）"] and p["active"] == "DeepSeek（2）"
    assert json.dumps(p["profiles"][0], sort_keys=True, ensure_ascii=False) == before   # 手动的那条一字未动
    assert p["profiles"][1]["provider"] == "deepseek" and cd._last_applied_profile["name"] == "DeepSeek（2）"
    assert _read(env.settings)["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-new"
    # 再连同一家：更新向导自己那一条，不新增、也不碰手动的那条
    env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-two"})
    p = _read(env.profiles)
    assert [x["name"] for x in p["profiles"]] == ["DeepSeek", "DeepSeek（2）"]
    assert p["profiles"][1]["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-two"
    assert json.dumps(p["profiles"][0], sort_keys=True, ensure_ascii=False) == before
    # 名字没被占：就用显示名；再连一次是更新，不是新增（早前的行为不变）
    cd._write_profiles({"profiles": [], "active": ""})
    j = env.client.post("/api/claude/providers/connect", json={"id": "kimi", "key": "k"}).get_json()
    assert j["ok"] is True and j["name"] == "Kimi" and "notice" not in j
    env.client.post("/api/claude/providers/connect", json={"id": "kimi", "key": "k2"})
    assert [x["name"] for x in _read(env.profiles)["profiles"]] == ["Kimi"]


# ---------------------------------------------------------------- 连接：验证密钥

@pytest.mark.parametrize("body", [b"<html><body>login page</body></html>",
                                  b'{"error":{"type":"authentication_error","message":"invalid key"}}',
                                  b'{"type":"error","error":{"message":"nope"}}', b"", b"[]", b"not json",
                                  b'{"choices": null}', b'{"content": null}', b'{"choices": []}', b'{"content": []}'])
def test_verify_rejects_a_200_that_is_not_a_model_answer(env, body):
    """只认状态码的话，200 的登录页、200 的 {"error": …} 都算通过——错密钥照样落盘。
    内网入口的鉴权失败有的就回 200 的登录页。只带空键的 200 错误页同理（判键不判值
    时它们能混过验证——对抗审计 2026-12-06）。"""
    _settings(env)
    before = env.settings.read_bytes()
    env.net.rules["v1/messages"] = _Resp(200, body)
    j = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-maybe-wrong"}).get_json()
    assert j["ok"] is False and j["why"] == "not_api", j
    assert "不是模型应答" in j["err"], j
    assert (b"login page" in body) == ("login page" in j["err"]), "响应体开头的一小段要给人看到"
    assert _differs(before, env.settings.read_bytes()) is False and not env.profiles.exists()
    assert env.net.urls() == [DEEPSEEK["base_url"] + "/v1/messages"]     # 没有再去核对模型清单


def test_verify_still_accepts_real_answers():
    """收紧「判键不判值」之后，合法应答不能被误拒：type=message 的 content 可以是空数组
    （输出被 max_tokens 截在开头）；兼容端点的 choices / content 非空就算。"""
    ok = ap._is_message_reply
    assert ok(b'{"type":"message","content":[]}') is True
    assert ok(b'{"type":"message","content":[{"type":"text","text":"hi"}]}') is True
    assert ok(b'{"content":[{"type":"text","text":"hi"}]}') is True
    assert ok(b'{"choices":[{"message":{"content":"hi"}}]}') is True
    for bad in (b'{"choices": null}', b'{"content": null}', b'{"choices": []}', b'{"content": []}',
                b'{"content": {}}', b'{"choices": 0}', b'{"type":"message","error":{"message":"x"}}'):
        assert ok(bad) is False, bad


def test_verify_does_not_follow_redirects(env, monkeypatch):
    """标准库跟随重定向时只剔 content-* 头，Authorization 原样发往跳转目标——密钥会被
    带去别的主机。3xx 一律不跟随，按「接口地址被重定向」报。"""
    import socket
    import urllib.request

    def no_net(*a, **k):
        raise AssertionError("不许联网：%r" % (a[:1],))
    monkeypatch.setattr(socket.socket, "connect", no_net)
    seen = []

    class Reply:
        def __init__(self, code):
            self.code = self.status = code
            self.msg = "Found"

        def read(self, n=-1):
            return b""

        def info(self):
            return {}

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeHTTP(urllib.request.HTTPHandler):
        def http_open(self, req):
            seen.append((req.full_url, req.headers.get("Authorization")))
            return Reply(302)

    opener = urllib.request.build_opener(ap._NoRedirect, FakeHTTP())
    monkeypatch.setattr(ap, "_open", opener.open)       # 夹具已把 _open 换成替身：这里换成这个真 opener
    ok, why, detail, status = ap.verify("http://gw.example.com/anthropic", "sk-secret", "m")
    assert (ok, why, status) == (False, "redirect", 302) and detail == "HTTP 302"
    assert seen == [("http://gw.example.com/anthropic/v1/messages", "Bearer sk-secret")], "只发了这一个请求，没有跟随"
    # 对照：模块自己那个 opener 里装的也是它（HTTPRedirectHandler 被换掉了）
    kinds = [type(h) for h in ap._OPENER.handlers]
    assert ap._NoRedirect in kinds and urllib.request.HTTPRedirectHandler not in kinds
    assert ap._NoRedirect().redirect_request(None, None, 302, "", {}, "http://elsewhere/") is None
    assert "重定向" in ap.explain("redirect", DEEPSEEK, "HTTP 302")


def test_the_answer_says_whether_the_key_was_verified(env):
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _http_error(404)
    j = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "k"}).get_json()
    assert j["ok"] is True and j["verified"] is True
    n = len(env.net.calls)
    j = env.client.post("/api/claude/providers/connect",
                        json={"id": "deepseek", "key": "k", "verify": False}).get_json()
    assert j["ok"] is True and j["verified"] is False, "跳过验证的这一次要如实说没验证"
    assert len(env.net.calls) == n, "跳过验证的那一次不再探网（连模型清单也不核对）"


def test_list_models_gives_up_within_its_budget(env, monkeypatch):
    """它在配置落盘之后才跑：四种组合各等 8 秒就是半分钟，按钮一直转。整次有总预算。"""
    import time as _t

    def slow(req, timeout=None):
        env.net.calls.append(req.full_url)
        _t.sleep(0.15)
        raise urllib.error.URLError("timed out")
    monkeypatch.setattr(ap, "_open", slow)
    t0 = _t.monotonic()
    assert ap.list_models("https://x.example.com/anthropic", "k", timeout=6.0, budget=0.42) is None
    took = _t.monotonic() - t0
    assert len(env.net.calls) == 2 and 0.25 <= took < 0.6, (len(env.net.calls), took)
    # 每个请求自己的超时也照常生效（总预算够用时按 timeout 给；不够时按剩余的给）
    seen_t = []

    def rec(req, timeout):
        seen_t.append(round(timeout, 3))
        raise urllib.error.URLError("timed out")
    monkeypatch.setattr(ap, "_open", rec)
    assert ap.list_models("https://x.example.com/anthropic", "k", timeout=0.3, budget=5.0) is None
    assert seen_t == [0.3, 0.3, 0.3, 0.3]


def test_a_failure_during_the_switch_is_reported_not_a_500_page(env, monkeypatch):
    """切换事务写到一半出错：回一句结构化的说明，不是一个 HTML 的 500。"""
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _http_error(404)

    def boom(d):
        raise OSError("方案表写不进去（模拟：安全软件独占）")
    monkeypatch.setattr(cd, "_write_profiles", boom)
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "sk-new"})
    assert r.status_code == 500 and r.mimetype == "application/json"
    j = r.get_json()
    assert j["ok"] is False and "写到一半" in j["err"] and "高级设置" in j["err"], j
    assert cd._last_applied_profile["name"] is None


# ---------------------------------------------------------------- 读接口的两个判据

def test_the_provider_in_use_is_marked_even_in_proxy_mode(env, monkeypatch):
    """代理模式下 settings.json 里写的是本机代理入口，真实上游在代理的直连记忆里。只比
    settings 的话，明明用着 DeepSeek，向导卡却说「已配置（不是下面这些服务商）」。"""
    _settings(env)
    monkeypatch.setattr(px, "saved_direct_url", lambda: DEEPSEEK["base_url"])
    d = _read(env.settings)
    d["env"]["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:37349/v3/anthropic/model"      # 本机代理入口
    env.settings.write_text(json.dumps(d), encoding="utf-8")
    j = env.client.get("/api/claude/providers").get_json()
    assert [r["id"] for r in j["providers"] if r["current"]] == ["deepseek"] and j["configured"] is True
    # 直连：照旧只比 settings
    d["env"]["ANTHROPIC_BASE_URL"] = "https://api.moonshot.cn/anthropic"
    env.settings.write_text(json.dumps(d), encoding="utf-8")
    assert [r["id"] for r in env.client.get("/api/claude/providers").get_json()["providers"] if r["current"]] == ["kimi"]


def test_an_api_key_alone_counts_as_connected(env):
    """只认 ANTHROPIC_AUTH_TOKEN 的话，用 ANTHROPIC_API_KEY 的用户每个页面会话都被提醒
    「还没连接 AI」。"""
    env.settings.write_text(json.dumps({"env": {"ANTHROPIC_API_KEY": "sk-via-api-key"}}), encoding="utf-8")
    assert env.client.get("/api/claude/providers").get_json()["configured"] is True


def test_same_origin_ignores_case_and_trailing_slash_but_not_the_host():
    assert ap._same_origin("HTTPS://GW.example.com:8443/a/", "https://gw.example.com:8443/b")
    assert not ap._same_origin("https://gw.example.com/a", "https://api.deepseek.com/anthropic")
    assert not ap._same_origin("", "https://x") and not ap._same_origin("::::", "https://x")


def test_notice_when_the_key_cannot_see_any_template_model(env):
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _Resp(200, json.dumps({"data": [{"id": "someone-elses-model"}]}).encode("utf-8"))
    j = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "k"}).get_json()
    assert j["ok"] is True and "deepseek-v4-pro" in j["notice"], j
    env.net.rules["v1/models"] = _Resp(200, json.dumps({"data": [{"id": "DeepSeek-V4-Pro"}]}).encode("utf-8"))
    j = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": "k"}).get_json()
    assert j["ok"] is True and "notice" not in j                        # 大小写不算差别


# ---------------------------------------------------------------- 方案切换路由（抽出临界区之后）

def test_apply_route_behaves_as_before_the_extraction(env):
    _settings(env)
    snaps = {"方案甲": {"env": {"ANTHROPIC_AUTH_TOKEN": "a", "ANTHROPIC_BASE_URL": "https://a.example.com"},
                      "permissions": {"defaultMode": "plan"}},
             "方案乙": {"env": {"ANTHROPIC_AUTH_TOKEN": "b"}, "x": 1}}
    cd._write_profiles({"profiles": [{"name": n, "settings": s} for n, s in snaps.items()], "active": "方案甲"})
    assert env.client.post("/api/claude/profiles/apply", json={"name": "没有的"}).status_code == 404
    r = env.client.post("/api/claude/profiles/apply", json={"name": "方案乙"}).get_json()
    assert r["ok"] is True, r
    assert _read(env.settings) == {"env": {"ANTHROPIC_AUTH_TOKEN": "b"}, "x": 1}   # 整份替换
    assert cd._read_profiles()["active"] == "方案乙" and cd._last_applied_profile["name"] == "方案乙"
    assert env.calls == ["renew"]                # 乙的快照没存端点：无从联动代理，只续命会话
    assert env.client.post("/api/claude/profiles/apply", json={"name": "方案乙"}).get_json()["msg"] == "已是当前方案"
    r = env.client.post("/api/claude/profiles/apply", json={"name": "方案甲"}).get_json()
    assert r["ok"] is True
    assert _read(env.settings) == {"env": {"ANTHROPIC_AUTH_TOKEN": "a",
                                           "ANTHROPIC_BASE_URL": "https://a.example.com"},
                                   "permissions": {"defaultMode": "plan"}}
    assert ("repoint", "https://a.example.com") in env.calls and cd._last_applied_profile["name"] == "方案甲"


def test_a_dirtied_wizard_profile_goes_back_to_its_own_vendor(env):
    """向导建的方案，快照被代理入口污染过（代理运行期「保存配置」存下的），切回去时回它
    那家模板的地址——不是默认网关。原来一律回默认网关：这一家的密钥被写去向公司网关 /
    Anthropic 官方要（对抗审计 2026-12-06）。手动建的方案没有模板，照旧回默认网关。"""
    _settings(env)
    assert DEEPSEEK["base_url"] != cd.default_base_url()            # 自检：两家地址确实不同
    cd._write_profiles({"active": "别的方案", "profiles": [
        {"name": "别的方案", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "x"}}},
        {"name": "DeepSeek", "provider": "deepseek",
         "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "sk-deepseek",
                              "ANTHROPIC_BASE_URL": "http://127.0.0.1:37349"}}}]})
    # env 夹具把 _sanitize_prev_profile 换成了不动：代理的直连记忆救不回这份快照
    r = env.client.post("/api/claude/profiles/apply", json={"name": "DeepSeek"}).get_json()
    assert r["ok"] is True, r
    assert _read(env.settings)["env"] == {"ANTHROPIC_AUTH_TOKEN": "sk-deepseek",
                                          "ANTHROPIC_BASE_URL": DEEPSEEK["base_url"]}
    cd._write_profiles({"active": "别的方案", "profiles": [
        {"name": "别的方案", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "x"}}},
        {"name": "手动的", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "k",
                                               "ANTHROPIC_BASE_URL": "http://127.0.0.1:37349"}}}]})
    r = env.client.post("/api/claude/profiles/apply", json={"name": "手动的"}).get_json()
    assert r["ok"] is True, r
    assert _read(env.settings)["env"]["ANTHROPIC_BASE_URL"] == cd.default_base_url()


def test_a_dirtied_profile_written_with_localhost_is_cleaned_too(env):
    """快照里的代理入口写的是 localhost：判「是不是自家入口」按主机 + 端口
    （model_table.is_own_proxy_url），不再按字符串前缀——前缀只认 127.0.0.1 的写法，
    这种快照会被当成真实端点整份写回，切过去连的就是自家的死入口（收尾审计 2026-12-06）。"""
    _settings(env)
    cd._write_profiles({"active": "别的方案", "profiles": [
        {"name": "别的方案", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "x"}}},
        {"name": "DeepSeek", "provider": "deepseek",
         "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "sk-deepseek",
                              "ANTHROPIC_BASE_URL": "http://localhost:37349"}}}]})
    r = env.client.post("/api/claude/profiles/apply", json={"name": "DeepSeek"}).get_json()
    assert r["ok"] is True, r
    assert _read(env.settings)["env"]["ANTHROPIC_BASE_URL"] == DEEPSEEK["base_url"]


def test_leaving_a_wizard_profile_puts_its_own_address_back(env, monkeypatch):
    """收尾审计（2026-12-06）：切走时净化上一家的快照（里面存着代理入口），向导建的方案
    要回它那家模板的地址——代理的直连记忆是全局一份、不分方案：中间别家直连过，记下的
    就是别家的地址，回填进这一家的快照；之后切回来时净化分支不再触发，这一家的密钥
    被打向别家（与对抗审计 W2「切回来时」那条同类）。手动建的方案没有模板，照旧用
    直连记忆。"""
    monkeypatch.setattr(cd, "_sanitize_prev_profile", _REAL_SANITIZE)
    monkeypatch.setattr(px, "saved_direct_url", lambda: "https://other.example.com/anthropic")
    cd._write_profiles({"active": "DeepSeek", "profiles": [
        {"name": "DeepSeek", "provider": "deepseek",
         "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "sk-deepseek",
                              "ANTHROPIC_BASE_URL": "http://127.0.0.1:37349"}}}]})
    _REAL_SANITIZE(cd._read_profiles())
    prof = cd._read_profiles()["profiles"][0]
    assert prof["settings"]["env"]["ANTHROPIC_BASE_URL"] == DEEPSEEK["base_url"]
    cd._write_profiles({"active": "手动的", "profiles": [
        {"name": "手动的", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "k",
                                               "ANTHROPIC_BASE_URL": "http://127.0.0.1:37349"}}}]})
    _REAL_SANITIZE(cd._read_profiles())
    prof = cd._read_profiles()["profiles"][0]
    assert prof["settings"]["env"]["ANTHROPIC_BASE_URL"] == "https://other.example.com/anthropic"


def test_saving_the_vision_panel_does_not_wipe_what_another_writer_just_marked(env, monkeypatch):
    """收尾审计（2026-12-06）：识图面板保存时 body 不带人工判定表 / 多模态名单，原先拿
    锁外读到的旧快照把这两个键整键写回——与向导、方案模型表那两个写方一前一后时，别人
    刚写进去的模型名被这份旧快照盖掉。对抗审计 W1 修了那两个写方，这是换了个写方的
    同一个毛病。没带的键不进保存内容，盘上现值保留；带了才是整表替换。"""
    from flask import Flask
    from src import app_state as st
    from src.harness import routes as rt
    from src.harness import vision as vi
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    _cfg(monkeypatch, {"harness_vision": {"enabled": False, "model": "m",
                                          "mm_user": {"someone-marked": True},
                                          "mm_extra": ["someone-extra"]}})
    # 保存之前读到的快照里还没有这两样（面板先读、向导后写）；保存之后再读就是现值
    real_load, real_save, saved = vi._vision_load, vi._vision_save, []

    def counting_save(cfg):
        ok, err = real_save(cfg)
        saved.append(1)
        return ok, err

    def load():
        d = real_load()
        if not saved:
            d["mm_user"], d["mm_extra"] = {}, []
        return d
    monkeypatch.setattr(rt, "_vision_load", load)
    monkeypatch.setattr(rt, "_vision_save", counting_save)

    def on_disk():
        with open(st.CONFIG_FILE, encoding="utf-8-sig") as f:
            return json.load(f)["harness_vision"]
    r = app.test_client().post("/api/harness/vision", json={"enabled": True, "model": "glm-x"})
    j = r.get_json()
    assert j["ok"], j
    assert on_disk()["mm_user"] == {"someone-marked": True}, "面板保存把别人刚写的人工判定抹了"
    assert on_disk()["mm_extra"] == ["someone-extra"]
    # 回给前端的仍是完整的一份（取盘上的现值，不是那份旧快照）
    assert j["vision"]["mm_user"] == {"someone-marked": True}
    assert j["vision"]["mm_extra"] == ["someone-extra"]
    # 面板真的提交了这两样：整表替换照旧
    r = app.test_client().post("/api/harness/vision", json={
        "enabled": True, "mm_user": {"a": True}, "mm_extra": ["b"]}).get_json()
    assert r["vision"]["mm_user"] == {"a": True} and r["vision"]["mm_extra"] == ["b"]
    assert on_disk()["mm_user"] == {"a": True} and on_disk()["mm_extra"] == ["b"]


def test_apply_waits_while_a_switch_is_in_flight(env, monkeypatch):
    _settings(env)
    cd._write_profiles({"profiles": [{"name": "方案乙", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "b"}}}], "active": ""})
    monkeypatch.setattr(px, "profile_switch_in_flight", lambda: True)
    r = env.client.post("/api/claude/profiles/apply", json={"name": "方案乙"})
    assert r.status_code == 409 and r.get_json()["ok"] is False
    assert _read(env.settings)["env"]["ANTHROPIC_AUTH_TOKEN"] == "old-token" and env.calls == []


def test_old_format_profile_still_merges_and_does_not_mark_applied(env):
    _settings(env)
    cd._write_profiles({"profiles": [{"name": "老格式", "env": {"ANTHROPIC_AUTH_TOKEN": "old", "STAMP": "1"}}], "active": ""})
    r = env.client.post("/api/claude/profiles/apply", json={"name": "老格式"}).get_json()
    assert r["ok"] is True and "旧格式" in r["warning"], r
    e = _read(env.settings)["env"]
    assert e["ANTHROPIC_AUTH_TOKEN"] == "old" and e["ANTHROPIC_MODEL"] == "old-main"   # 合并，不清别的键
    assert cd._read_profiles()["active"] == "老格式" and cd._last_applied_profile["name"] is None
    # 旧格式那条分支原本就不续命会话（直接返回）：抽出之后行为照旧
    assert env.calls == [("repoint", "https://old.example.com/anthropic")]


def test_apply_refuses_to_overwrite_an_unreadable_settings_file_in_legacy_mode(env):
    env.settings.write_text("{broken", encoding="utf-8")
    cd._write_profiles({"profiles": [{"name": "老格式", "env": {"ANTHROPIC_AUTH_TOKEN": "old"}}], "active": ""})
    before = env.settings.read_bytes()
    r = env.client.post("/api/claude/profiles/apply", json={"name": "老格式"}).get_json()
    assert r["ok"] is False and _differs(before, env.settings.read_bytes()) is False
