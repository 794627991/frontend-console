# -*- coding: utf-8 -*-
"""AI 供应商模板与「连接 AI」（src/harness/ai_providers.py）。

用户令（2026-12-05）：选供应商、粘贴密钥，其余自动配好。这里钉住：

  · 模板表的形状（每家都有地址 / 密钥页 / 旗舰与轻快模型 / 窗口），档位映射给每个档位
    都给值（写入是「只改给出的键」——上一家残留的档位不清掉会打到不存在的模型）
  · 公司网关那一条只来自可裁剪的域：那个域不在，表里就没有它
  · 验证把供应商的回答分类并翻译成能照着做的话；不通就一个字不写
  · 连接 = settings.json 的 env + 方案表 + 激活，走的是方案切换那同一套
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


@pytest.fixture(autouse=True)
def _isolated(isolation_gate):
    """本文件写盘（settings.json、方案表、桥接令牌文件，都落 tmp_path）：先过隔离闸门，
    由被测进程自己报告临时目录与状态目录。"""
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
        if callable(hit):
            hit = hit(req)        # 按请求给应答：同一个地址对不同鉴权头回不同状态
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
    monkeypatch.setattr(ap, "_local_open", net) # 本机回环（桥接 /health）走同一替身
    app = Flask(__name__)
    app.register_blueprint(cd.claude_default_bp)
    app.config["TESTING"] = True
    cd._last_applied_profile["name"] = None
    _cfg(monkeypatch, {"harness_roles": {"subagent_model": "old-sub", "audit_mode": "warn"}})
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
        assert ap.find("lanzi", cd) is None
        _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
        got = ap.find("lanzi", cd)
        assert got and got["base_url"] == gateway.BASE_URL
        assert [t["id"] for t in ap.all_providers(cd)][0] == "lanzi"
        assert ap.default_id(cd) == "lanzi"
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
    assert j["providers"][0]["id"] == "lanzi" and j["default"] == "lanzi"
    assert [r["id"] for r in j["providers"] if r["current"]] == ["lanzi"]
    assert "sk-secret-token-value" not in json.dumps(j)                 # 读接口不带密钥


def test_models_probe_falls_back_to_the_template_table_when_the_gateway_has_no_models_endpoint(env):
    """内网网关不开 /models（用户实锤 2026-12-08：lanzi 网关 .../model/models 回 404）。

    设置页「获取模型」对这类网关不该报「获取失败」——它本来就不靠接口枚举模型，模型
    就是模板里固定那几档。认得出是内置模板就返回模板模型表；认不出才沿用原来的报错。
    """
    from src.lanzi import gateway
    _cap.reset()
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    # 网关所有候选地址都 404（不存在的 /models）
    env.net.rules.clear()
    urls = [gateway.BASE_URL + "/v1/models", gateway.BASE_URL + "/models"]
    for u in urls:
        env.net.rules[u] = _http_error(404)
    j = env.client.post("/api/claude/models_probe",
                        json={"base_url": gateway.BASE_URL, "token": "k"}).get_json()
    assert j["ok"] is True and j.get("template") == "lanzi", j
    assert j["models"] == ["Lanz-Auto", "Lanz-Medium-V", "Lanz-Flash"], j
    # 尾斜杠 / 大小写不影响认出同一家
    j2 = env.client.post("/api/claude/models_probe",
                         json={"base_url": gateway.BASE_URL.upper() + "/", "token": "k"}).get_json()
    assert j2["ok"] is True and j2.get("template") == "lanzi", j2
    # 认不出的地址：仍报错，不返回任何模型表
    env.net.rules["https://nowhere.example.com/v1/models"] = _http_error(404)
    env.net.rules["https://nowhere.example.com/models"] = _http_error(404)
    j3 = env.client.post("/api/claude/models_probe",
                         json={"base_url": "https://nowhere.example.com", "token": "k"}).get_json()
    assert j3["ok"] is False and not j3.get("template"), j3


def test_models_probe_reports_the_error_when_no_template_matches(env, monkeypatch):
    """回退分支的对照：模板里没有这一家时，必须照旧报错、不回退成任何模型表。

    这条和上一条一起钉住「认出才回退、认不出报错」——去掉回退逻辑则上一条红；
    把回退做成无条件（不比对地址）则这一条红。"""
    _cap.reset()                                  # 可裁剪域不在：lanzi 不在模板表里
    env.net.rules["https://nowhere.example.com/v1/models"] = _http_error(404)
    env.net.rules["https://nowhere.example.com/models"] = _http_error(404)
    j = env.client.post("/api/claude/models_probe",
                        json={"base_url": "https://nowhere.example.com", "token": "k"}).get_json()
    assert j["ok"] is False and j["err"], j
    # 走的是 ap._open（替身）：err 里是替身回的 404，不是真的域名解析错误
    assert "404" in j["err"] and "nowhere.example.com" in j["err"], j
    # 模板表里确实没有这一家（证明上面走的是「认不出」而不是「空表凑巧」）
    assert not [t for t in ap.all_providers() if "nowhere.example.com" in str(t.get("base_url"))]


def test_models_probe_swaps_anthropic_for_openai_when_that_is_where_models_live(env):
    """企业网关：Anthropic 与 OpenAI 同构，只有中间段不同；模型清单只在 openai 侧开放。

    用户实锤 2026-12-08：`…/v3/anthropic/model` 拼 /models 全 404，但
    `…/v3/openai/model/v1/models` 返回标准模型清单。Claude Code 必须用 anthropic 的
    base_url，所以探测时要能自动换到 openai 侧去取表——不改用户配的地址。"""
    base = "http://gw.example.com/v3/anthropic/model"
    env.net.rules.clear()
    env.net.rules["http://gw.example.com/v3/openai/model/v1/models"] = _Resp(
        200, json.dumps({"data": [{"id": "Lanz-Auto"}, {"id": "Lanz-Flash"}]}).encode("utf-8"))
    j = env.client.post("/api/claude/models_probe",
                        json={"base_url": base, "token": "k"}).get_json()
    assert j["ok"] is True and j["models"] == ["Lanz-Auto", "Lanz-Flash"], j
    # 请求的是 openai 侧（不能靠 anthropic 侧的 /models 成功）
    oai = [c["url"] for c in env.net.calls if "/v3/openai/model" in c["url"]]
    assert any(u.endswith("/v1/models") for u in oai), env.net.urls()


def test_models_probe_does_not_pass_a_rejected_key_off_as_a_fetched_list(env):
    """上面那条回退的边界（对照）：密钥被网关明确拒绝——清单接口在、回 401 / 403——时不许
    拿模板表冒充「获取到」。这一步不验证密钥，但错密钥显示成功，用户会以为配好了。

    清单接口不存在（404）时某种鉴权头顺带回 401 是常见的（网关先验那一种头）：那种情况
    仍回退——404 才说明清单接口没有。去掉「密钥被拒不退」的判断，前半段红；把它做成
    「见过 401 就不退」，后半段红。"""
    from src.lanzi import gateway
    _cap.reset()
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    urls = (gateway.BASE_URL + "/v1/models", gateway.BASE_URL + "/models")
    env.net.rules.clear()
    for code in (401, 403):
        for u in urls:
            env.net.rules[u] = _http_error(code, "invalid api key")
        j = env.client.post("/api/claude/models_probe",
                            json={"base_url": gateway.BASE_URL, "token": "wrong"}).get_json()
        assert j["ok"] is False and not j.get("template") and not j.get("models"), (code, j)
        assert "HTTP %d" % code in j["err"], (code, j)

    def _mixed(req):
        return _http_error(401, "unknown auth header") if req.headers.get("X-api-key") \
            else _http_error(404, "no such endpoint")
    for u in urls:
        env.net.rules[u] = _mixed
    j = env.client.post("/api/claude/models_probe",
                        json={"base_url": gateway.BASE_URL, "token": "k"}).get_json()
    assert j["ok"] is True and j.get("template") == "lanzi", j


# ---------------------------------------------------------------- 连接

def test_connect_configures_everything_and_activates(env):
    """连接 = 验证后整份配好并激活：settings.json 的 env 换新、方案表多出这一家、上一家
    残留的子代理模型被清。清成功不带任何告警（回落本方案的子代理档位是正常结果）。"""
    _settings(env)
    cd._write_profiles({"profiles": [{"name": "旧方案", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "t0"}}}], "active": "旧方案"})
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _Resp(200, json.dumps({"data": [{"id": "deepseek-v4-pro"}, {"id": "deepseek-flash"}]}).encode("utf-8"))
    r = env.client.post("/api/claude/providers/connect", json={"id": "deepseek", "key": " sk-new "})
    assert r.status_code == 200, r.get_json()
    j = r.get_json()
    assert j["ok"] is True and j["name"] == "DeepSeek" and "notice" not in j, j
    assert j.get("warning") is None, j        # 清掉残留的子代理模型是正常结果：静默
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
    assert "harness_vision" not in prof          # 方案快照里不再带已退役的识图节
    # 子代理模型：向导建的方案不带节 → 上一家残留的指定被清（回落本方案的子代理档位），
    # 节里别的键不碰
    from src import app_state as st
    roles = json.load(open(st.CONFIG_FILE, encoding="utf-8-sig"))["harness_roles"]
    assert "subagent_model" not in roles and roles["audit_mode"] == "warn"
    assert cd._last_applied_profile["name"] == "DeepSeek"
    assert ("repoint", DEEPSEEK["base_url"]) in env.calls and "renew" in env.calls
    assert env.net.urls()[0].endswith("/v1/messages")       # 先验证后写


def test_connect_warns_only_when_the_stale_subagent_model_cannot_be_cleared(env, monkeypatch):
    """切到一个没存过子代理模型的方案：清掉上一方案残留的指定，回落本方案的子代理档位。
    清成功静默——那是切方案的正常结果，不是要用户动手的事件；清失败才告警：不告警的话
    残留的旧模型名一直顶着，子代理打到不存在的模型，用户却以为切完整了。"""
    _settings(env)
    cd._write_profiles({"profiles": [{"name": "旧方案", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "t0"}}}],
                        "active": "旧方案"})
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _Resp(200, json.dumps({"data": [{"id": "deepseek-v4-pro"}]}).encode("utf-8"))
    monkeypatch.setattr(cd, "_clear_stale_subagent_model", lambda: (False, "config.json 被占用"))
    j = env.client.post("/api/claude/providers/connect",
                        json={"id": "deepseek", "key": "sk-new"}).get_json()
    assert j["ok"] is True, j                                   # 切换本身照常生效
    assert "清除失败" in (j.get("warning") or ""), j
    assert "config.json 被占用" in j["warning"] and "手动清空" in j["warning"], j   # 告诉用户去哪收拾
    # 对照：清成功一律静默；节里本来就没有、什么都没清到（空清）同样静默
    for cleared in ((True, ""), (True, None)):
        monkeypatch.setattr(cd, "_clear_stale_subagent_model", lambda cleared=cleared: cleared)
        j = env.client.post("/api/claude/providers/connect",
                            json={"id": "deepseek", "key": "sk-new"}).get_json()
        assert j["ok"] is True and j.get("warning") is None, (cleared, j)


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


def test_connecting_to_the_company_gateway_configures_its_slots(env):
    """可裁剪域在的时候，连公司网关走的是同一条连接链：档位与网关自己那份映射一致。"""
    from src.lanzi import gateway
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")     # 能力表的改动由夹具还原
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _http_error(404)
    r = env.client.post("/api/claude/providers/connect", json={"id": "lanzi", "key": "k"})
    assert r.get_json()["ok"] is True
    e = _read(env.settings)["env"]
    assert e["ANTHROPIC_BASE_URL"] == gateway.BASE_URL and all(e[k] == v for k, v in gateway.MODELS.items())
    assert env.net.urls()[0] == gateway.BASE_URL + "/v1/messages"
    prof = next(x for x in _read(env.profiles)["profiles"] if x["name"] == "lanzi")
    assert prof["provider"] == "lanzi"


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
              "harness_roles": {"subagent_model": "my-sub"}}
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


def test_verify_sends_a_claude_client_user_agent(monkeypatch):
    """验证与列模型的请求必须自称 Claude 客户端（2026-12-07 用户实锤）。

    内网 lanz 网关按 UA 白名单放行 Anthropic 协议：`Python-urllib/*` 一律
    403 `Anthropic protocol is restricted to Claude clients`。verify() 把所有
    403 归成 bad_key，于是**正确的密钥被报成「密钥不对或没有权限」**，用户没有任何
    线索。skills_repo / routes.py 两处早就是这个口径，本模块漏了。

    走真 `_open`（不换替身），拿一个假 HTTP handler 接住请求——断言的是实际发出去
    的请求头，不是实现里有没有写那行代码。"""
    import urllib.request

    seen = []

    class Reply:
        code = status = 200
        msg = "OK"

        def read(self, n=-1):
            return (b'{"id":"m","type":"message","role":"assistant",'
                    b'"content":[{"type":"text","text":"hi"}]}')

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
            seen.append({k.lower(): v for k, v in req.headers.items()})
            return Reply()

    monkeypatch.setattr(ap, "_OPENER", urllib.request.build_opener(ap._NoRedirect, FakeHTTP()))
    ok, why, _detail, _status = ap.verify("http://gw.example.com/anthropic", "sk-secret", "m")
    assert (ok, why) == (True, "ok"), (ok, why)
    assert seen, "请求没有发出去"
    ua = seen[0].get("user-agent") or ""
    assert ua.startswith("claude-cli/"), (
        "验证请求的 UA 是 %r——公司网关只放行 claude-cli/*，其余一律 403 "
        "Anthropic protocol is restricted（正确密钥会被报成错密钥）" % ua)
    # 对照：调用方自己设了 UA 的不覆盖（将来的自建端点要带自己的标识时用得上）
    req = urllib.request.Request("http://x/", headers={"User-Agent": "custom/1"})
    seen.clear()
    monkeypatch.setattr(ap, "_OPENER", urllib.request.build_opener(ap._NoRedirect, FakeHTTP()))
    ap._open(req, timeout=1)
    assert seen and seen[0].get("user-agent") == "custom/1", (
        "调用方自己设的 UA 被覆盖了：%r" % (seen[0].get("user-agent") if seen else None))


def test_verify_403_from_a_non_claude_ua_is_reported_as_bad_key(env):
    """记录现状：UA 不对时网关给 403，verify 归 bad_key。

    这条钉的是「修 UA 之后错误分类仍然成立」的反面——真密钥错时网关给 401，
    仍然是 bad_key；两条都归 bad_key 的根因是 UA，不是分类逻辑，**不要**为了
    区分两者去改分类（网关对两种情况给的信号本来就一样：都拒绝）。"""
    env.net.rules["v1/messages"] = _http_error(
        403, '{"error":{"message":"Anthropic protocol is restricted to Claude clients",'
             '"type":"permission_error"}}')
    ok, why, detail, code = ap.verify("http://gw.example.com/anthropic", "sk-right", "Lanz-Auto")
    assert (ok, why, code) == (False, "bad_key", 403)
    assert "Claude clients" in detail, detail


# ---- 方案改名（2026-12-07 用户令：点方案名可改名）----

def _profiles(env):
    return json.loads(env.profiles.read_text(encoding="utf-8"))


def _seed_profiles(env, profiles, active=""):
    env.profiles.write_text(json.dumps({"profiles": profiles, "active": active},
                                       ensure_ascii=False), encoding="utf-8")


def test_rename_changes_only_the_label(env):
    """改名只换标签：密钥、端点、模型表原样；返回改了几个会话。"""
    _seed_profiles(env, [
        {"name": "甲", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "k1",
                                            "ANTHROPIC_BASE_URL": "http://a.example/x"}},
         "models": [{"id": "m1", "ctx": 1000}]},
    ], active="甲")
    j = env.client.post("/api/claude/profiles/rename",
                        json={"name": "甲", "new_name": "甲改"}).get_json()
    assert j["ok"] is True and j["name"] == "甲改", j
    d = _profiles(env)
    assert [p["name"] for p in d["profiles"]] == ["甲改"]
    assert d["active"] == "甲改", "默认方案没跟着改名——终端里的 claude 会回落默认值"
    p = d["profiles"][0]
    assert p["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] == "k1"
    assert p["settings"]["env"]["ANTHROPIC_BASE_URL"] == "http://a.example/x"
    assert p["models"] == [{"id": "m1", "ctx": 1000}], "改名不该动模型表"


def test_rename_refuses_a_duplicate_name(env):
    """重名的两条会互相顶掉（方案按名字找）：必须拒，且一个字不写。"""
    _seed_profiles(env, [{"name": "甲"}, {"name": "乙"}])
    before = env.profiles.read_bytes()
    r = env.client.post("/api/claude/profiles/rename", json={"name": "甲", "new_name": "乙"})
    assert r.status_code == 409 and "已经" in r.get_json()["err"], r.get_json()
    assert _differs(before, env.profiles.read_bytes()) is False


def test_rename_unknown_and_empty_names_are_rejected(env):
    _seed_profiles(env, [{"name": "甲"}])
    assert env.client.post("/api/claude/profiles/rename",
                           json={"name": "没有的", "new_name": "x"}).status_code == 404
    assert env.client.post("/api/claude/profiles/rename",
                           json={"name": "甲", "new_name": "  "}).status_code == 400
    assert env.client.post("/api/claude/profiles/rename",
                           json={"name": "", "new_name": "x"}).status_code == 400


def test_rename_moves_the_sessions_that_use_it(env):
    """会话档案（claude_harness.json）里 conn 记的是方案名：不跟着改，那些会话下次
    发送时按「方案不存在」回落默认方案——用户只是改个名字，不该丢掉模型选择。"""
    from src.harness import meta
    metafile = env.tmp / "claude_harness.json"
    metafile.write_text(json.dumps({
        "s1": {"sid": "s1", "conn": "甲", "model": "m1", "title": "在用的"},
        "s2": {"sid": "s2", "conn": "乙", "model": "m2", "title": "别家的"},
        "s3": {"sid": "s3", "model": "默认方案的会话"},
    }, ensure_ascii=False), encoding="utf-8")
    _orig = meta._META_FILE
    _saved = dict(meta._meta)
    _loaded = meta._meta_loaded
    meta._META_FILE = str(metafile)
    meta._meta.clear()            # 别的用例已经装载过：不清就看不到这份新档案
    meta._meta_loaded = False
    try:
        _seed_profiles(env, [{"name": "甲"}, {"name": "乙"}])
        j = env.client.post("/api/claude/profiles/rename",
                            json={"name": "甲", "new_name": "甲改"}).get_json()
        assert j["ok"] is True and j["sessions"] == 1, j
    finally:
        meta._META_FILE = _orig
        meta._meta.clear()
        meta._meta.update(_saved)
        meta._meta_loaded = _loaded
    d = json.loads(metafile.read_text(encoding="utf-8"))
    assert d["s1"]["conn"] == "甲改" and d["s1"]["model"] == "m1" and d["s1"]["title"] == "在用的"
    assert d["s2"]["conn"] == "乙", "别家的会话被连带改了"
    assert "conn" not in d["s3"], "本来没有 conn 的会话被塞了一个"


# ---- 改名不许打断会话；向导重连认得出自己那一条（2026-12-07 审计）----

def _vendor(name, key="k1", base="http://a.example/x", provider="deepseek", **extra):
    """一条带密钥与端点的方案（代理按标签解析时要求两样都在）。不带 route_tag——
    升级前的方案表就是这样的，标签在读出来的那一刻才定下；要带的用例自己传。"""
    p = {"name": name, "provider": provider,
         "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": key, "ANTHROPIC_BASE_URL": base}},
         "models": [{"id": "m1", "ctx": 1000}]}
    p.update(extra)
    return p


def lc_tag(name):
    from src.harness import model_table as mt
    return mt.tag_of(name)


@pytest.fixture
def session_table(tmp_path):
    """把会话档案（claude_harness.json）指到沙箱里的一份，用例后把模块全局原样还原。
    返回 (档案文件, 活会话表)：前者由用例先写好内容，后者往里放活会话对象。"""
    from src.harness import consts, meta
    f = tmp_path / "claude_harness.json"
    saved = dict(meta._meta)
    loaded, orig = meta._meta_loaded, meta._META_FILE
    saved_sessions = dict(consts._sessions)
    meta._META_FILE = str(f)
    meta._meta.clear()            # 别的用例已经装载过：不清就看不到这份新档案
    meta._meta_loaded = False
    consts._sessions.clear()
    try:
        yield f, consts._sessions
    finally:
        meta._META_FILE, meta._meta_loaded = orig, loaded
        meta._meta.clear()
        meta._meta.update(saved)
        consts._sessions.clear()
        consts._sessions.update(saved_sessions)


def _rename(env, old, new):
    return env.client.post("/api/claude/profiles/rename",
                           json={"name": old, "new_name": new}).get_json()


def test_rename_keeps_the_route_tag_so_running_sessions_keep_working(env):
    """改名不许打断正在用这个方案的会话。

    会话进程的入口地址里带着方案标签（/r/<标签>），代理每个请求拿它到方案表里找这一家。
    标签原先纯按方案名派生：改个名字旧标签就对不上，代理回 502，正在跑任务的会话当场
    断供，要等用户下一次发送、指纹比对发现入口变了重启进程才恢复。所以标签定在方案上
    （route_tag）：改名前后是同一个，入口地址与配置指纹都不变。"""
    from src.harness import launch_cfg as lc
    _seed_profiles(env, [_vendor("甲")], active="甲")
    before = lc.resolve_route(lc.tag_of("甲"))
    assert before and before["name"] == "甲", before
    tag0 = lc.model_catalog()[0]["tag"]
    assert _rename(env, "甲", "乙")["ok"] is True
    # 改名前那个标签照常解析到同一家：端点、密钥都还是这一份
    after = lc.resolve_route(tag0)
    assert after and after["name"] == "乙", after
    assert (after["base_url"], after["key"]) == (before["base_url"], before["key"])
    # 会话启动按标签拼入口：模型清单、方案列表报的标签都没变
    assert lc.model_catalog()[0]["tag"] == tag0
    assert env.client.get("/api/claude/profiles").get_json()["profiles"][0]["tag"] == tag0
    # 落盘的是标签本身（不是每次现算的）
    assert _profiles(env)["profiles"][0]["route_tag"] == tag0
    # 对照：标签换了的话，解析出来的就不是这一家了——上面的断言不是恒真
    assert lc.resolve_route(lc.tag_of("乙")) is None, "改名后的新名字不该再派生出一个新标签"


def test_a_table_written_before_route_tags_reads_exactly_like_before(env):
    """没写过 route_tag 的方案表（升级前的存量）：读出来标签就是按名字派生的那个——在跑的
    会话入口照常可用；只读不改文件；下一次写方落盘时才补上，值不变。"""
    from src.harness import launch_cfg as lc
    _seed_profiles(env, [{"name": "甲"}, {"name": "乙"}])
    raw = env.profiles.read_bytes()
    tags = {p["name"]: p["tag"] for p in lc.model_catalog()}
    assert tags == {"甲": lc_tag("甲"), "乙": lc_tag("乙")}
    assert env.profiles.read_bytes() == raw, "只读的接口把 route_tag 写回了文件"
    assert _rename(env, "甲", "甲改")["ok"] is True
    d = _profiles(env)
    assert [p["route_tag"] for p in d["profiles"]] == [lc_tag("甲"), lc_tag("乙")]


def test_two_profiles_sharing_a_route_tag_are_split_apart(env):
    """方案表被手改出两个一样的标签：代理只能把请求发给先找到的那一家——连着这一家的
    密钥打到另一家的端点。读出来必须各不相同、每次读都一样（不依赖哪一次被落盘），
    格式不对的标签也不认。"""
    from src.harness import launch_cfg as lc
    _seed_profiles(env, [_vendor("甲", route_tag="dup"), _vendor("乙", route_tag="dup"),
                         _vendor("丙", route_tag="bad tag!")], active="甲")
    seen = [{p["name"]: p["tag"] for p in lc.model_catalog()} for _ in range(3)]
    assert all(s == seen[0] for s in seen), seen
    s = seen[0]
    assert s["甲"] == "dup" and len(set(s.values())) == 3 and s["丙"] == lc_tag("丙")
    by_tag = {lc.resolve_route(t)["name"]: t for t in s.values()}
    assert by_tag == {"甲": s["甲"], "乙": s["乙"], "丙": s["丙"]}, "一个标签只能解析到一家"


def test_two_names_whose_digests_collide_get_different_tags(env, monkeypatch):
    """两个方案名的摘要撞了（概率极小，但一个标签只能发给一家）：后一个换一个标签，
    每次读都一样。真碰撞造不出来，拿替身让「乙」的摘要等于「甲」的。"""
    from src.harness import launch_cfg as lc
    from src.harness import model_table as mt
    real = mt.tag_of
    monkeypatch.setattr(mt, "tag_of", lambda n: real("甲") if n == "乙" else real(n))
    _seed_profiles(env, [{"name": "甲"}, {"name": "乙"}])
    tags = [{p["name"]: p["tag"] for p in lc.model_catalog()} for _ in range(2)]
    assert tags[0] == tags[1] == {"甲": real("甲"), "乙": real("乙#2")}


def test_rename_moves_the_scheme_field_and_the_live_session_too(env, session_table):
    """会话档案里的 scheme（会话卡上标的方案名）与活会话对象自己的 conn / scheme 一起改。
    只改档案的 conn 的话：会话卡还挂着已经不存在的旧方案名，运行中的会话下一次发送照样
    按旧名找方案。conn 为空（跟着默认方案走）的会话只改 scheme，不许被塞上方案名。"""
    f, live_sessions = session_table
    f.write_text(json.dumps({
        "s1": {"sid": "s1", "conn": "甲", "scheme": "甲", "model": "m1"},
        "s2": {"sid": "s2", "conn": "", "scheme": "甲", "model": "m-default"},
        "s3": {"sid": "s3", "conn": "乙", "scheme": "乙", "model": "m2"},
    }, ensure_ascii=False), encoding="utf-8")
    live = types.SimpleNamespace(sid="s1", conn="甲", scheme="甲")
    idle = types.SimpleNamespace(sid="s3", conn="乙", scheme="乙")       # 别的方案的活会话
    live_sessions.update({"s1": live, "s3": idle})
    _seed_profiles(env, [_vendor("甲"), _vendor("乙")], active="甲")
    j = _rename(env, "甲", "甲改")
    assert j["ok"] is True and j["sessions"] == 2, j
    assert (live.conn, live.scheme) == ("甲改", "甲改")
    assert (idle.conn, idle.scheme) == ("乙", "乙"), "别的方案的会话被连带改了"
    d = json.loads(f.read_text(encoding="utf-8"))
    assert (d["s1"]["conn"], d["s1"]["scheme"], d["s1"]["model"]) == ("甲改", "甲改", "m1")
    assert (d["s2"]["conn"], d["s2"]["scheme"]) == ("", "甲改")
    assert (d["s3"]["conn"], d["s3"]["scheme"]) == ("乙", "乙")


def test_rename_says_so_when_the_session_table_did_not_follow(env, session_table, monkeypatch):
    """会话档案没同步（抛了）或没存上（落盘失败只记日志）：方案照常改名，但必须如实
    报给界面——用到它的会话之后会回落默认方案。改名期间的「旧名 → 新名」映射两种
    情况下都要清掉。"""
    f, _live = session_table
    f.write_text(json.dumps({"s1": {"sid": "s1", "conn": "甲"}}), encoding="utf-8")
    from src.harness import meta
    _seed_profiles(env, [_vendor("甲")], active="甲")
    real = meta._meta_save_locked
    monkeypatch.setattr(meta, "_meta_save_locked", lambda: False)       # 落盘失败
    j = _rename(env, "甲", "甲改")
    assert j["ok"] is True and "没有存盘" in j["warning"], j
    assert cd._RENAMING == {}
    _seed_profiles(env, [_vendor("乙")], active="乙")
    f.write_text(json.dumps({"s2": {"sid": "s2", "conn": "乙"}}), encoding="utf-8")
    monkeypatch.setattr(meta, "_meta_save_locked", real)
    monkeypatch.setattr(meta, "_meta_load", lambda: (_ for _ in ()).throw(OSError("被占用")))
    j = _rename(env, "乙", "乙改")
    assert j["ok"] is True and "没有同步" in j["warning"] and "OSError" in j["warning"], j
    assert cd._RENAMING == {}, "映射没清：之后拿旧名来找方案会一直被引到这个新名字上"
    assert _profiles(env)["active"] == "乙改", "档案出岔子不影响改名本身"


def test_a_send_during_a_rename_still_finds_the_profile(env, monkeypatch):
    """方案表先换成新名、会话档案随后才改：这中间拿着旧名来找方案的（一次并发的发送）
    照样找得到。找不到的话那个会话被当成「方案已删」回落默认，而且回落时 conn 被清空，
    改名再过来就找不到它了。"""
    from src.harness import launch_cfg as lc
    seen = {}
    real = cd._rename_sessions_conn

    def probe(old, new):
        seen["by_old"] = lc.find_profile(old)       # 这一刻：方案表已是新名、档案还没改
        seen["renaming"] = dict(cd._RENAMING)
        return real(old, new)
    monkeypatch.setattr(cd, "_rename_sessions_conn", probe)
    _seed_profiles(env, [_vendor("甲")], active="甲")
    assert _rename(env, "甲", "乙")["ok"] is True
    assert seen["renaming"] == {"甲": "乙"}
    assert seen["by_old"] and seen["by_old"]["name"] == "乙", seen
    assert cd._RENAMING == {}                        # 做完就清
    assert lc.find_profile("甲") is None             # 平时拿旧名来找不到（不是永久别名）


def test_reconnecting_updates_the_wizard_entry_even_after_a_rename(env):
    """向导建的方案被用户改过名、改过模型表：重新连接这一家认得出是自己那一条（按
    provider 认，不按名字），更新它——名字、模型表、路由标签都留着；不是多出一条、让
    改过名的那条成孤儿（成孤儿的那条还带着旧标签，在跑的会话没断，但从此再也不更新）。"""
    from src.harness import launch_cfg as lc
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _http_error(404)
    assert env.client.post("/api/claude/providers/connect",
                           json={"id": "deepseek", "key": "sk-one"}).get_json()["ok"] is True
    assert _rename(env, "DeepSeek", "我家")["ok"] is True
    m = env.client.post("/api/claude/profiles/models", json={
        "name": "我家", "default_model": "deepseek-flash",
        "models": [{"id": "deepseek-flash", "ctx": 500000},
                   {"id": "mine", "ctx": 128000}]}).get_json()
    assert m["ok"] is True, m
    tag = lc.model_catalog()[0]["tag"]
    assert tag == lc_tag("DeepSeek")
    assert env.client.post("/api/claude/providers/connect",
                           json={"id": "deepseek", "key": "sk-two"}).get_json()["ok"] is True
    d = _read(env.profiles)
    assert [x["name"] for x in d["profiles"]] == ["我家"], d
    p = d["profiles"][0]
    assert p["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-two"      # 更新的是密钥
    assert p["route_tag"] == tag == lc_tag("DeepSeek"), "标签变了：在跑的会话入口又对不上了"
    assert p["default_model"] == "deepseek-flash"
    assert [x["id"] for x in p["models"]] == ["deepseek-flash", "mine"]
    assert lc.resolve_route(tag)["key"] == "sk-two"


def test_an_entry_made_under_the_old_vendor_id_still_counts(env, monkeypatch):
    """向导那一条改过 id（原来叫 company-gateway，现在叫 lanzi）。存量方案表里记的还是
    旧 id：找模板、找「自己建的那一条」都要连旧 id 一起认——否则那些方案找不到模板
    （快照里存的是代理入口，还原不出真实端点），重新连接认不出是同一家，多出一条新的、
    旧的成孤儿，还带着网关上已经不存在的模型名。"""
    from src.lanzi import gateway
    from src.harness import model_table as mt
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")     # 能力表的改动由夹具还原
    assert ap.find("company-gateway", mt._Host)["id"] == "lanzi"  # _Host：方案表那一侧用的宿主
    old = {"name": "公司网关", "provider": "company-gateway",
           "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "k-old",
                                "ANTHROPIC_BASE_URL": "http://127.0.0.1:37349/r/abcd",
                                "ANTHROPIC_DEFAULT_SONNET_MODEL": "Lanz-Medium"}}}
    _seed_profiles(env, [old], active="公司网关")
    prof = cd._read_profiles()["profiles"][0]
    assert mt._template_of(prof) and mt._template_of(prof)["id"] == "lanzi"
    assert mt.endpoint_of(prof) == gateway.BASE_URL, "旧 id 找不到模板：代理入口还原不出端点"
    assert "Lanz-Medium" != gateway.MODELS["ANTHROPIC_DEFAULT_SONNET_MODEL"]   # 前提：旧值确实已废
    _settings(env)
    env.net.rules["v1/messages"] = ok_msg()
    env.net.rules["v1/models"] = _http_error(404)
    j = env.client.post("/api/claude/providers/connect",
                        json={"id": "lanzi", "key": "k-new"}).get_json()
    assert j["ok"] is True, j
    d = _read(env.profiles)
    assert [x["name"] for x in d["profiles"]] == ["公司网关"], "旧的那一条没被认出来，多出了一条"
    p = d["profiles"][0]
    assert p["provider"] == "lanzi"
    e = p["settings"]["env"]
    assert e["ANTHROPIC_AUTH_TOKEN"] == "k-new"
    assert all(e[k] == v for k, v in gateway.MODELS.items()), "不存在的旧模型名还留在方案里"
    # 给界面的模板表不带 was 这个内部字段
    items = env.client.get("/api/claude/providers").get_json()["providers"]
    assert all("was" not in x for x in items)


# ---------------------------------------------------------------- 网页版模板（免密钥）

def _web_health(env, ready=True, running=True):
    """桥接 /health 的假应答：env.net 是 ap._open 的替身，按 URL 规则命中。"""
    env.net.rules["http://127.0.0.1:17891/health"] = _Resp(200, json.dumps(
        {"ok": True, "running": running, "session_ready": ready}).encode("utf-8"))


def _web_token_file(tmp_path, monkeypatch):
    """在**本用例自己的**数据目录写桥接令牌文件（与 lanzi/api.load_web_bridge_token 同格式），
    并把读令牌那段取目录的 app_state.DATA_DIR 一并指过去。不落会话级共享沙箱：那样
    文件会跨用例残留，-k 挑跑会留文件、靠「最后一个用例删掉」才恢复，后跑的「令牌文件
    不在」用例就红了。返回令牌。"""
    from src import app_state as st
    from src.lanzi import gateway
    data = tmp_path / "bridge-data"
    data.mkdir()
    monkeypatch.setattr(st, "DATA_DIR", str(data))
    # 只用字母数字：真实的令牌是 token_hex，带连字符的会被 gateway.web_token_ok 判成不合格
    with open(os.path.join(str(data), gateway.WEB_TOKEN_FILE), "w", encoding="utf-8") as f:
        json.dump({gateway.WEB_TOKEN_KEY: "btok0123456789abcdef0123456789abcdef0123456789"}, f)
    return "btok0123456789abcdef0123456789abcdef0123456789"


def _web_token_in_shared_sandbox():
    """会话级共享沙箱里令牌文件的位置（调用时 DATA_DIR 还没被指走）。"""
    from src.app_state import DATA_DIR
    from src.lanzi import gateway
    return os.path.join(DATA_DIR, gateway.WEB_TOKEN_FILE)


def test_web_template_is_listed_as_no_key(env):
    """可裁剪域在：模板表里多出网页版那一条，排在公司网关之后；no_key 标出来。"""
    from src.lanzi import gateway
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    j = env.client.get("/api/claude/providers").get_json()
    ids = [p["id"] for p in j["providers"]]
    assert ids[:2] == ["lanzi", "lanz-web"], ids
    web = next(p for p in j["providers"] if p["id"] == "lanz-web")
    assert web["no_key"] is True and web["base_url"] == gateway.WEB_BASE_URL
    assert web["models"] == [m[0] for m in gateway.WEB_PROVIDER["models"]]
    assert all(not p.get("no_key") for p in j["providers"] if p["id"] != "lanz-web")


def test_connect_web_template_uses_sso_and_writes_bridge_token(env, monkeypatch):
    """免密钥模板连接：不验密钥（没有密钥可验），只认 SSO 登录态与桥接就绪；写进方案的
    AUTH_TOKEN 就是数据目录那份桥接入口令牌。令牌文件落本用例自己的数据目录，不落
    会话级共享沙箱（那是跨用例的残留源）。"""
    from src.lanzi import gateway
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    _settings(env)
    _web_health(env, ready=True)
    shared = _web_token_in_shared_sandbox()
    token = _web_token_file(env.tmp, monkeypatch)
    r = env.client.post("/api/claude/providers/connect", json={"id": "lanz-web"})
    j = r.get_json()
    assert j["ok"] is True and j["name"] == "澜智网页版", j
    e = _read(env.settings)["env"]
    assert e["ANTHROPIC_BASE_URL"] == gateway.WEB_BASE_URL
    assert e["ANTHROPIC_AUTH_TOKEN"] == token
    assert e["ANTHROPIC_MODEL"] == "E-MiniMax-M4"
    assert e["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "E-MiniMax-M4"
    assert e["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "Lanz-Medium"
    assert e["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "E-DeepSeek-V4.1(1214)"
    assert e["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "512000"
    p = _read(env.profiles)
    assert p["active"] == "澜智网页版"
    prof = p["profiles"][0]
    assert prof["provider"] == "lanz-web"
    from src.harness import model_table as mt
    assert {m["id"] for m in mt.profile_models(prof)} == {m[0] for m in gateway.WEB_PROVIDER["models"]}
    # 不调 /v1/messages 验证（免密钥：没有密钥可验）
    assert not [c for c in env.net.calls if c["url"].endswith("/v1/messages")]
    assert not os.path.exists(shared), "桥接令牌文件不许写进会话级共享沙箱"


def test_connect_web_template_refuses_when_not_logged_in_and_writes_nothing(env):
    from src.lanzi import gateway
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    _settings(env)
    before = env.settings.read_bytes()
    _web_health(env, ready=False)
    j = env.client.post("/api/claude/providers/connect", json={"id": "lanz-web"}).get_json()
    assert j["ok"] is False and j["why"] == "not_ready" and "登录" in j["err"], j
    assert _differs(before, env.settings.read_bytes()) is False
    assert not env.profiles.exists()


def test_connect_web_template_refuses_a_truncated_bridge_token_and_writes_nothing(env, monkeypatch):
    """令牌文件里是一份残缺的令牌（写了一半、被人手改过）：不当成令牌写进方案——那样
    会话的请求会全部 401；按「读不到」报 not_ready，一个字不写。"""
    from src.lanzi import gateway
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    _settings(env)
    before = env.settings.read_bytes()
    _web_health(env, ready=True)
    _web_token_file(env.tmp, monkeypatch)
    with open(os.path.join(str(env.tmp / "bridge-data"), gateway.WEB_TOKEN_FILE), "w", encoding="utf-8") as f:
        json.dump({gateway.WEB_TOKEN_KEY: "too-short"}, f)
    j = env.client.post("/api/claude/providers/connect", json={"id": "lanz-web"}).get_json()
    assert j["ok"] is False and j["why"] == "not_ready" and "读不到桥接入口令牌" in j["err"], j
    assert _differs(before, env.settings.read_bytes()) is False
    assert not env.profiles.exists()


def test_connect_web_template_refuses_when_bridge_down(env):
    from src.lanzi import gateway
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    _settings(env)
    env.net.rules.clear()        # 桥接没起来：/health 请求抛 URLError
    j = env.client.post("/api/claude/providers/connect", json={"id": "lanz-web"}).get_json()
    assert j["ok"] is False and j["why"] == "not_ready" and "桥接" in j["err"], j
    assert not env.profiles.exists()
    # 桥接在跑但 session_ready=false：提示登录
    _web_health(env, ready=True, running=False)
    j = env.client.post("/api/claude/providers/connect", json={"id": "lanz-web"}).get_json()
    assert j["ok"] is False and "就绪" in j["err"], j


def test_web_template_absent_without_the_trimmed_domain(env):
    _cap.reset()
    j = env.client.get("/api/claude/providers").get_json()
    assert not [p for p in j["providers"] if p["id"] == "lanz-web"]


def test_connect_web_template_refuses_when_token_file_missing(env, monkeypatch):
    """令牌文件不在：不写占位令牌、不写 settings。数据目录指到本用例自己的空目录——
    以前它靠「前一个用例往共享沙箱写了令牌、最后一个用例再删掉」，-k 挑跑会留文件，
    顺序一变就红；现在单跑也成立。"""
    from src.lanzi import gateway
    from src import app_state as st
    _cap.provide("lanzi", "gateway", gateway, owner="lanzi")
    _settings(env)
    _web_health(env, ready=True)
    empty = env.tmp / "no-token-data"
    empty.mkdir()
    monkeypatch.setattr(st, "DATA_DIR", str(empty))
    j = env.client.post("/api/claude/providers/connect", json={"id": "lanz-web"}).get_json()
    assert j["ok"] is False and j["why"] == "not_ready" and "令牌" in j["err"], j
    assert gateway.WEB_TOKEN_FILE in j["err"], j             # 文案里的文件名取自网关域的声明
    assert not env.profiles.exists()
    assert list(empty.iterdir()) == [], "不许凭空写出令牌文件"
    # 文件在、但读不出来（不是 JSON）：同样拿不到令牌，如实拒绝
    (empty / gateway.WEB_TOKEN_FILE).write_text("{not json", encoding="utf-8")
    j = env.client.post("/api/claude/providers/connect", json={"id": "lanz-web"}).get_json()
    assert j["ok"] is False and "令牌" in j["err"], j
    assert not env.profiles.exists()


def test_web_base_url_port_matches_bridge_default():
    """向导模板的地址端口与桥接默认端口同一处事实（改一处会静默失配）。"""
    from src.lanzi import gateway, webbridge
    assert gateway.WEB_BASE_URL == "http://127.0.0.1:%d" % webbridge.DEFAULT_PORT
