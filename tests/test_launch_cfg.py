# -*- coding: utf-8 -*-
"""方案模型表与会话启动配置（src/harness/launch_cfg.py）及方案表上的模型表接口。

用户令（2026-12-06）：填进去的每个方案里的任意模型，在任何会话里随时能切到用；
多个会话同时各用各家；一个会话同一时刻只用一家；重试代理全程生效。这里钉住：

  · 模板带每个模型的窗口；方案的模型表从模板 / 快照档位派生，用户改过的优先
  · 会话启动 env：经代理（入口地址 + 入口令牌）与直连两种形态都把两个凭据键写全
    （覆盖文件里没写的键沿用全局 settings——探针实测另一个凭据键会被一起发出去）
  · 窗口按模型下发；带窗口后缀的模型名在 env 里剥掉后缀
  · 代理路由回调：标签 → 这一家；不认识的标签不给任何端点
  · 方案表上的模型表接口只动那一个方案；存方案 / 同步激活方案不抹 provider 与模型表

不联网、不起进程：方案表与 config 都落测试隔离的沙箱。
"""
import copy
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import capability as _cap  # noqa: E402
from src.harness import ai_providers as ap  # noqa: E402
from src.harness import claude_default as cd  # noqa: E402
from src.harness import launch_cfg as lc  # noqa: E402
from src.harness import model_table as mt  # noqa: E402
from src.net import proxy as px  # noqa: E402

DEEPSEEK = next(t for t in ap.PROVIDERS if t["id"] == "deepseek")
KIMI = next(t for t in ap.PROVIDERS if t["id"] == "kimi")


@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会换掉能力表里的代理：用例后原样恢复。"""


@pytest.fixture(autouse=True)
def _own_config(tmp_path, monkeypatch):
    """本文件用自己的 config.json，不读也不写别人的：全量里有存量测试文件在模块
    加载时直接改 app_state.CONFIG_FILE 且不恢复（test_bg_hold / test_bg_shells_route），
    不钉的话这里经 cfg_commit 写进去的节会留在它们的临时文件里，排在后面的测试文件
    就读到了。"""
    from src import app_state as st
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(cfg))


def _cfg(monkeypatch, section):
    """把 config.json 的若干节换成给定内容（None = 删掉这一节）。"""
    from src import app_state as st

    def _mut(d):
        for k, v in section.items():
            if v is None:
                d.pop(k, None)
            else:
                d[k] = v
    ok, err = st.cfg_commit(_mut)
    assert ok, err


@pytest.fixture
def env(tmp_path, monkeypatch):
    from flask import Flask
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(cd, "_claude_dir", lambda: str(home / ".claude"))
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    monkeypatch.setattr(cd, "_renew_bot_after_switch", lambda: None)
    monkeypatch.setattr(px, "queue_re_point", lambda url, was_proxy=None: None)
    monkeypatch.setattr(px, "profile_switch_in_flight", lambda: False)
    monkeypatch.setattr(px, "proxy_intent_active", lambda: False)
    monkeypatch.setattr(px, "saved_direct_url", lambda: "https://remembered.example.com/anthropic")
    app = Flask(__name__)
    app.register_blueprint(cd.claude_default_bp)
    app.config["TESTING"] = True
    cd._last_applied_profile["name"] = None
    _cfg(monkeypatch, {"harness_roles": None})
    yield types.SimpleNamespace(tmp=tmp_path, home=home, client=app.test_client(),
                                settings=home / ".claude" / "settings.json",
                                profiles=tmp_path / "profiles.json")
    cd._last_applied_profile["name"] = None


def _write_profiles(e, profiles, active=""):
    e.profiles.write_text(json.dumps({"profiles": profiles, "active": active},
                                     ensure_ascii=False), encoding="utf-8")


def _read(p):
    return json.loads(p.read_text(encoding="utf-8"))




def _wiz(name, provider, base, key, slots, **extra):
    """一条向导建的方案：整份 settings 快照 + provider 标记。slots = {档位键: 模型}。"""
    env = {"ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": key}
    env.update(slots)
    prof = {"name": name, "settings": {"env": env}, "provider": provider}
    prof.update(extra)
    return prof


# ---------------------------------------------------------------- 模板与常量

def test_every_template_carries_per_model_window():
    for t in ap.PROVIDERS:
        ms = t["models"]
        assert ms, t["id"]
        ids = [m[0] for m in ms]
        assert len(ids) == len(set(ids)), t["id"]
        for mid, ctx in ms:
            assert mid and ctx > 0, (t["id"], mid)
        # 模板顶到各个档位上的模型必须都在模型表里——否则方案模型表里选不到它们
        for used in ap.models_of(t):
            assert used in ids, (t["id"], used, ids)


def test_knows_which_models_are_small():
    by = {m[0]: m[1] for m in KIMI["models"]}
    assert by["kimi-k3"] == lc.CLI_WINDOW_MAX == 1000000 and by["kimi-k2.7-code"] == 262144
    assert {m[0] for m in KIMI["models"]} == {
        "kimi-k3.1-pro", "kimi-k3.1-pro-highspeed", "kimi-k3", "kimi-k2.7-code", "kimi-k2.6"}


def test_slot_keys_match_the_slot_table():
    """launch_cfg 不 import 档位表（同值各写一份）——两处必须一致，否则漏掉某个档位。"""
    assert tuple(k for _s, k, _n in cd._MODEL_SLOTS) == lc.SLOT_KEYS
    # 档位显示名键（MODEL → _NAME）同值各写一份，也要一致
    assert {k: nk for _s, k, nk in cd._MODEL_SLOTS if nk} == mt.SLOT_NAME_KEYS


def test_tag_is_stable_opaque_and_distinct():
    assert lc.tag_of("DeepSeek") == lc.tag_of("DeepSeek")
    assert len(lc.tag_of("DeepSeek")) == 10
    assert all(c in "0123456789abcdef" for c in lc.tag_of("公司网关"))
    assert lc.tag_of("智谱 BigModel") != lc.tag_of("DeepSeek")
    assert lc.tag_of("A") != lc.tag_of("A ")       # 方案名原样参与，不做漂白


def test_bare_strips_window_suffix_only():
    assert lc.bare("glm-5.3-flash[1M]") == "glm-5.3-flash"
    assert lc.bare(" DeepSeek-V4.1 ") == "DeepSeek-V4.1"
    assert lc.bare("m[1m]") == "m"
    assert lc.bare(None) == ""


# ---------------------------------------------------------------- 方案模型表

def test_wizard_profile_gets_the_template_models_first(env):
    prof = _wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic", "sk-1", {
        "ANTHROPIC_MODEL": "deepseek-v4-pro", "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash"})
    ms = lc.profile_models(prof)
    assert [m["id"] for m in ms] == ["deepseek-v4-pro", "deepseek-flash"]
    assert ms[0] == {"id": "deepseek-v4-pro", "ctx": 1000000, "vision": False}


def test_template_models_nobody_mapped_to_a_slot_are_still_listed(env):
    prof = _wiz("Kimi", "kimi", "https://api.moonshot.cn/anthropic", "sk-1",
                {"ANTHROPIC_MODEL": "kimi-k3"})
    ids = [m["id"] for m in lc.profile_models(prof)]
    assert ids[0] == "kimi-k3"
    assert "kimi-k2.6" in ids and "kimi-k3.1-pro-highspeed" in ids
    assert {m["id"]: m["ctx"] for m in lc.profile_models(prof)}["kimi-k2.6"] == 262144


def test_manual_profile_is_derived_from_its_slots(env):
    prof = {"name": "中转站", "settings": {"env": {
        "ANTHROPIC_BASE_URL": "https://relay.example.com/anthropic",
        "ANTHROPIC_AUTH_TOKEN": "sk-r",
        "ANTHROPIC_MODEL": "Relay-Big[1M]",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "relay-small",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "Relay-Big[1M]",
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "500000"}}}
    ms = lc.profile_models(prof)
    assert [m["id"] for m in ms] == ["Relay-Big[1M]", "relay-small"]
    assert ms[0]["ctx"] == lc.CLI_WINDOW_MAX    # 名字里的 [1M]（CLI 的 1M 是十进制）优先于快照的窗口键
    assert ms[1]["ctx"] == 500000           # 没说过的模型沿用方案自己的窗口键


def test_stored_models_win_and_get_normalised(env):
    prof = _wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic", "sk-1",
                {"ANTHROPIC_MODEL": "deepseek-v4-pro"},
                models=[{"id": " deepseek-v4-pro ", "ctx": "200000", "vision": True},
                        {"id": "my-custom", "ctx": 0, "vision": None},
                        {"id": "deepseek-v4-pro", "ctx": 999, "vision": False},
                        {"id": "", "ctx": 1, "vision": None}])
    # vision 重新启用（用户拍板「先只记录/展示」）：按布尔规整存出
    assert lc.profile_models(prof) == [
        {"id": "deepseek-v4-pro", "ctx": 200000, "vision": True},
        {"id": "my-custom", "ctx": 0, "vision": False}]


def test_empty_table_for_a_profile_with_nothing(env):
    assert lc.profile_models({"name": "空"}) == []
    assert lc.default_model({"name": "空"}) == ""


def test_default_model_falls_through_in_order(env):
    base = _wiz("DeepSeek", "deepseek", "b", "k", {})
    assert lc.default_model(dict(base, default_model="deepseek-flash")) == "deepseek-flash"
    assert lc.default_model(dict(base, settings={"env": {"ANTHROPIC_MODEL": "deepseek-v4-pro"}})) \
        == "deepseek-v4-pro"
    assert lc.default_model(base) == "deepseek-v4-pro"        # 模板旗舰


def test_catalog_entry_requires_the_model_to_belong_to_the_profile(env):
    prof = _wiz("DeepSeek", "deepseek", "b", "k", {"ANTHROPIC_MODEL": "deepseek-v4-pro"})
    assert lc.catalog_entry(prof, "deepseek-flash")["id"] == "deepseek-flash"
    assert lc.catalog_entry(prof, "DeepSeek-V4-Pro")["id"] == "deepseek-v4-pro"
    assert lc.catalog_entry(prof, "deepseek-v4-pro[1m]")["id"] == "deepseek-v4-pro"
    assert lc.catalog_entry(prof, "glm-5.4") is None
    assert lc.catalog_entry(prof, "") is None


def test_model_window_per_model_then_suffix_then_profile_then_fallback(env):
    prof = _wiz("Kimi", "kimi", "b", "k", {"ANTHROPIC_MODEL": "kimi-k3"},
                models=[{"id": "kimi-k3", "ctx": 900000, "vision": None}])
    assert lc.model_window(prof, "kimi-k3") == 900000                 # 表里存了的
    assert lc.model_window(prof, "other[1m]") == lc.CLI_WINDOW_MAX     # 名字后缀
    manual = {"name": "m", "settings": {"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000"}}}
    assert lc.model_window(manual, "plain") == 300000                 # 方案窗口键
    assert lc.model_window({"name": "m"}, "plain") == lc.FALLBACK_WINDOW


def test_window_tag_writes_the_regular_size_like_the_frontend():
    """窗口标签按常规档位写（用户令 2026-12-06：常规大小是 256K / 500K / 1M）。

    与前端 web/js/harness/base.js 的 _hgWinTag 是同一套规则、同一批样例
    （tests/js/model-menu.test.mjs 的 WIN）：拦截文案在后端、会话卡在前端，两边不许各说各的。"""
    tag = lc.window_tag
    for n, want in ((262144, "256K"), (256000, "256K"),
                    (500000, "500K"), (512000, "500K"), (524288, "500K"),
                    (1000000, "1M"), (1024000, "1M"), (1048576, "1M"),
                    (200000, "200K"), (204800, "200K"),
                    (128000, "128K"), (131072, "128K"),
                    (1500000, "1.5M"), (1572864, "1.5M"),
                    (2000000, "2M"), (2097152, "2M"),
                    (3000000, "3M"), (786432, "768K"),
                    (1310720, "1.25M"), (2500000, "2.5M"),
                    (450000, "450K"), (1234567, "1.23M"), (1050000, "1.05M"), (1040000, "1.04M"),
                    (512, "1K"),
                    # 带 .5 的：与前端 Math.round 同一种取整（.5 向上）。Python 的 round 是银行家
                    # 舍入（262144.5 → 262144 → 256K）：对抗审计（2026-12-06）W3 修的就是它，
                    # 收尾审计指出这处修复一直没有样例钉
                    (262144.5, "262K"), (1048576.5, "1.05M"), (128000.5, "128K"), (500000.5, "500K")):
        assert tag(n) == want, "n=%r → %r" % (n, tag(n))
    for bad in (0, None, "", "abc", -1):
        assert tag(bad) == "", bad
    assert tag("1000000") == "1M"          # 存成字符串的也认


def test_every_template_window_reads_as_a_regular_size():
    """模板里每个模型的窗口都得落在常规档位上——取自 ZCode 内置表的值两种进位混着
    （1000000 / 1024000 / 1048576 / 262144 / 256000），哪一个显示不成 1M / 256K 都算漏。"""
    seen = {}
    for t in ap.PROVIDERS:
        for mid, ctx in t.get("models") or ():
            seen.setdefault(ctx, []).append(mid)
    assert seen, "模板里没读到模型表"
    for ctx, ids in sorted(seen.items()):
        assert lc.window_tag(ctx) in ("1M", "256K"), (ctx, ids, lc.window_tag(ctx))


# ---------------------------------------------------------------- 端点与密钥

def test_real_base_url_keeps_a_real_endpoint(env):
    prof = _wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic", "sk-1", {})
    assert lc.real_base_url(prof) == "https://api.deepseek.com/anthropic"


def test_proxy_entry_in_a_snapshot_is_not_an_endpoint(env):
    manual = {"name": "手动", "settings": {"env": {
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:37349", "ANTHROPIC_AUTH_TOKEN": "sk-1"}}}
    assert lc.real_base_url(manual) == ""            # 不是默认方案：代理的直连记忆可能属于别家，不借用
    _write_profiles(env, [manual], active="手动")
    assert lc.real_base_url(manual) == "https://remembered.example.com/anthropic"   # 默认方案用记忆


def test_proxy_entry_in_a_non_default_profile_falls_back_to_the_template(env):
    prof = _wiz("Kimi", "kimi", "http://127.0.0.1:18788/bili/x", "sk-1", {})
    assert lc.real_base_url(prof) == "https://api.moonshot.cn/anthropic"


def test_endpoint_of_reads_the_snapshot_the_template_and_the_remembered_direct_link(env):
    """endpoint_of 是纯派生：只看方案自己的快照、模板地址与默认方案的直连记忆；
    real_base_url 在同一张表上只多补「默认方案的直连记忆」那一种情况。"""
    manual = {"name": "手动", "settings": {"env": {
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:37349", "ANTHROPIC_AUTH_TOKEN": "sk-1"}}}
    assert lc.endpoint_of(manual) == ""                      # 默认方案的直连记忆要查表才拿得到，这里不取
    real = {"name": "真实", "settings": {"env": {"ANTHROPIC_BASE_URL": "https://real.example.com/a"}}}
    assert lc.endpoint_of(real) == "https://real.example.com/a"
    kimi = _wiz("Kimi", "kimi", "http://127.0.0.1:37349", "sk-1", {})
    assert lc.endpoint_of(kimi) == KIMI["base_url"]          # 代理入口 → 模板地址
    _write_profiles(env, [manual, real, kimi], active="手动")
    assert lc.endpoint_of(kimi) == KIMI["base_url"]
    assert lc.endpoint_of(real) == "https://real.example.com/a"
    assert lc.real_base_url(manual) == "https://remembered.example.com/anthropic"
    assert lc.real_base_url(kimi) == KIMI["base_url"]
    assert lc.real_base_url(real) == "https://real.example.com/a"


def test_credential_shape_follows_what_the_profile_has(env):
    p = lambda e: {"name": "x", "settings": {"env": e}}
    assert lc.credential(p({"ANTHROPIC_AUTH_TOKEN": " sk-a "})) == ("bearer", "sk-a")
    assert lc.credential(p({"ANTHROPIC_API_KEY": "sk-b"})) == ("x-api-key", "sk-b")
    assert lc.credential(p({"ANTHROPIC_AUTH_TOKEN": "sk-a", "ANTHROPIC_API_KEY": "sk-b"})) \
        == ("bearer", "sk-a")
    assert lc.credential(p({})) == ("", "")


# ---------------------------------------------------------------- 会话启动 env

def test_launch_env_through_the_proxy(env):
    prof = _wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic", "sk-vendor", {
        "ANTHROPIC_MODEL": "deepseek-v4-pro", "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-flash",
        "CLAUDE_CODE_SUBAGENT_MODEL": "deepseek-flash"})
    got = lc.launch_env(prof, "deepseek-flash", "route",
                        ("http://127.0.0.1:37349/r/" + lc.tag_of("DeepSeek"), "entry-token"))
    assert got["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:37349/r/" + lc.tag_of("DeepSeek")
    assert got["ANTHROPIC_AUTH_TOKEN"] == "entry-token"
    # 两个凭据键都写：没写的那个会沿用全局 settings，请求就同时带两种鉴权头
    assert got["ANTHROPIC_API_KEY"] == ""
    assert "sk-vendor" not in json.dumps(got)            # 供应商密钥不进会话 env（在代理那头）
    assert got["ANTHROPIC_MODEL"] == "deepseek-flash"
    assert got["CLAUDE_CODE_SUBAGENT_MODEL"] == "deepseek-flash"
    assert got["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "1000000"      # 按所选模型
    assert got["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "1000000"
    # 压缩线在窗口的 90%：CLI 的百分比按「窗口 − 20000」算，填的不是 90 而是换算值
    assert abs(lc.compact_line(1000000, got["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"]) - 900000) <= 1
    assert got["DISABLE_AUTO_COMPACT"] == ""


def test_launch_env_direct_when_the_proxy_is_unavailable(env):
    prof = _wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic", "sk-vendor",
                {"ANTHROPIC_MODEL": "deepseek-v4-pro"})
    got = lc.launch_env(prof, "deepseek-v4-pro", "direct")
    assert got["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"
    assert got["ANTHROPIC_AUTH_TOKEN"] == "sk-vendor"
    assert got["ANTHROPIC_API_KEY"] == ""
    # route 形态但没有入口（代理给不出入口地址）→ 同样退回直连，不能写出空端点
    assert lc.launch_env(prof, "deepseek-v4-pro", "route", None)["ANTHROPIC_BASE_URL"] \
        == "https://api.deepseek.com/anthropic"


def test_launch_env_writes_the_credential_the_vendor_expects(env):
    prof = {"name": "x", "settings": {"env": {
        "ANTHROPIC_BASE_URL": "https://x.example.com", "ANTHROPIC_API_KEY": "sk-k",
        "ANTHROPIC_MODEL": "m"}}}
    got = lc.launch_env(prof, "m", "direct")
    assert got["ANTHROPIC_API_KEY"] == "sk-k" and got["ANTHROPIC_AUTH_TOKEN"] == ""


def test_window_suffix_is_stripped_so_the_declared_window_applies(env):
    """带 [1m] 的名字 CLI 一律按 1M（窗口变量不生效）——env 里给裸名，窗口才说了算。"""
    prof = _wiz("DeepSeek", "deepseek", "b", "k", {"ANTHROPIC_MODEL": "deepseek-v4-pro"},
                models=[{"id": "deepseek-v4-pro", "ctx": 300000, "vision": None}])
    got = lc.launch_env(prof, "deepseek-v4-pro[1M]", "direct")
    assert got["ANTHROPIC_MODEL"] == "deepseek-v4-pro"
    assert got["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "300000"


def test_small_window_model_gets_its_own_window_not_the_profiles(env):
    prof = _wiz("Kimi", "kimi", "b", "k", {"ANTHROPIC_MODEL": "kimi-k3"})
    assert lc.launch_env(prof, "kimi-k2.6", "direct")["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "262144"
    assert lc.launch_env(prof, "kimi-k3", "direct")["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "1000000"


def test_launch_env_without_a_chosen_model_keeps_the_profile_default(env):
    prof = _wiz("DeepSeek", "deepseek", "b", "k", {"ANTHROPIC_MODEL": "deepseek-v4-pro"})
    got = lc.launch_env(prof, None, "direct")
    assert got["ANTHROPIC_MODEL"] == "deepseek-v4-pro"


def test_launch_env_follows_the_users_compact_percentage_and_bili_link(env):
    prof = _wiz("DeepSeek", "deepseek", "b", "k",
                {"ANTHROPIC_MODEL": "deepseek-v4-pro", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "75"})
    got = lc.launch_env(prof, "deepseek-v4-pro", "direct")["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"]
    # 方案里设的百分比 = 压缩线占窗口的百分之几（同样按窗口换算过）
    assert abs(lc.compact_line(1000000, got) - 750000) <= 1
    bili = lc.launch_env(prof, "deepseek-v4-pro", "route",
                         ("http://127.0.0.1:18788/bili/http://127.0.0.1:37349/r/abc", "t"))
    assert bili["DISABLE_AUTO_COMPACT"] == "1"


def test_compact_line_sits_at_90_percent_of_the_window_on_every_size():
    """压缩线定在窗口的 90%，所有档位一致（用户令 2026-12-06）。

    CLI 的百分比按「窗口 − 20000」算，还封顶在「有效窗口 − 13000」：直接给 90，1M 上压在
    窗口的 88.2%、256K 上只有 83.1%。换算后大窗口档位正好 90%；256K 及以下够不着，压在
    CLI 的封顶处（窗口 − 33000），仍比原来高。"""
    for win in (1000000, 1024000, 1048576, 2097152, 500000, 512000, 524288, 400000):
        line = lc.compact_line(win, lc.compact_pct(win))
        assert abs(line - win * 0.9) <= 1, (win, line)
        assert line > lc.compact_line(win, 90)             # 比不换算时晚压
    for win in (262144, 256000, 204800, 200000, 131072, 128000):
        line = lc.compact_line(win, lc.compact_pct(win))
        assert line == win - 33000, (win, line)            # CLI 的封顶：到不了 90%
        assert line >= lc.compact_line(win, 90)
        assert lc.compact_pct(win) == "100"
        if win >= 200000:
            assert line > lc.compact_line(win, 90)         # 200K / 256K 档位：换算后才提到封顶处
        else:
            assert line == lc.compact_line(win, 90)        # 128K 档位：原来就压在封顶处，不变
    # 模板里每个模型的窗口都落在上面两条规则里
    for t in ap.PROVIDERS:
        for mid, ctx in t.get("models") or ():
            want = (ctx * 0.9, 1) if ctx > 330000 else (ctx - 33000, 0)
            assert abs(lc.compact_line(ctx, lc.compact_pct(ctx)) - want[0]) <= want[1], (ctx, mid)


def test_compact_pct_fills_a_number_the_cli_accepts():
    """填给 CLI 的百分比：字符串、带小数也行、不超过 100；读不懂的入参回落到 90 原样。"""
    for win in (1000000, 500000, 262144, 131072, 999999):
        p = float(lc.compact_pct(win))
        assert 0 < p <= 100, (win, p)
    assert lc.compact_pct(1000000) == "91.8368"
    assert lc.compact_pct(500000) == "93.75"
    for bad in (None, 0, -5, "abc"):
        assert lc.compact_pct(bad, None) == "90", bad
        assert lc.compact_pct(bad, "80") == "90", bad       # 窗口读不懂：没法换算
    assert lc.compact_pct(1000000, None) == "91.8368"
    assert lc.compact_pct(1000000, "") == "91.8368"
    assert lc.compact_line(1000000, "abc") == 967000        # 没给百分比：CLI 压在封顶处
    assert lc.compact_line(0, "90") == 0 and lc.compact_line(None, "90") == 0
    assert lc.compact_line("262144", "90") == 217929
    assert lc.compact_pct(1000000, "abc") == "91.8368"   # 线读不懂与没设同路：都按 90 换算
    assert lc.compact_pct(1000000, 0) == "90"           # 线不在 1~99 之间：没法当线用，给 90 原样
    assert lc.compact_pct(1000000, 150) == "90"


def test_warn_line_stays_below_the_compact_line_on_every_size():
    """预警线永远在压缩线前面——包括压缩线被 Claude Code 封顶在不到八成的小窗口档位
    （128K 压在 74.8%：预警线还是八成的话，用量在预警亮起之前就被压缩归零）。"""
    for win in (1000000, 1024000, 1048576, 500000, 262144, 256000, 204800, 200000,
                131072, 128000, 65536, 40000):
        line = lc.compact_line(win, lc.compact_pct(win))
        warn = lc.warn_pct(win)
        assert 5 <= warn <= 80, (win, warn)
        assert warn * win / 100.0 < line, (win, warn, line)
    assert (lc.warn_pct(131072), lc.warn_pct(200000), lc.warn_pct(262144), lc.warn_pct(1000000)) \
        == (69, 78, 80, 80)
    for bad in (None, 0, -5, "abc"):
        assert lc.warn_pct(bad) == 80, bad


def test_warn_line_stays_below_a_compact_line_the_vendor_sets_itself():
    """收尾审计（2026-12-06）：对抗审计只修了默认 90% 这一档——方案自己把压缩阈值设成 75
    时压缩线就在窗口的 75%，预警线还停在 80%，用量在预警亮起之前又被压缩归零。"""
    for win in (1000000, 1024000, 1048576, 500000, 512000, 262144):
        for base, want in (("75", 70), ("85", 80), ("60", 55), ("50", 45), ("99", 80)):
            line = lc.compact_line(win, lc.compact_pct(win, base))
            warn = lc.warn_pct(win, base)
            assert warn == want, (win, base, warn)
            assert warn * win / 100.0 < line, (win, warn, line)
    # 没设、读不懂、不在 (0, 100) 里：与默认那一档同路
    for bad in (None, "", "abc", 0, 100, -5):
        assert lc.warn_pct(1000000, bad) == lc.warn_pct(1000000), bad
    assert lc.warn_pct("bad", "75") == 80 and lc.warn_pct(0, "75") == 80


def test_the_compact_line_a_vendor_sets_comes_from_the_key_launch_env_uses(env):
    """方案自己设的压缩线从快照 env 的那一个键读——与 launch_env 下发时用的是同一个键、
    同一套「什么算没设」：读不懂、不在 (0, 100) 里的都当没设，预警线才不会和实际下发的
    压缩线各说各话（收尾审计 2026-12-06）。"""
    prof = _wiz("P", "kimi", "https://k.example.com/anthropic", "k", {lc.PCT_KEY: "75"})
    assert lc.compact_base(prof) == 75
    for bad in ("", "abc", "0", "100", "-5"):
        assert lc.compact_base(_wiz("P", "kimi", "https://k.example.com/anthropic", "k",
                                    {lc.PCT_KEY: bad})) is None, bad
    assert lc.compact_base({"name": "P"}) is None and lc.compact_base(None) is None
    # 下发的那份换算回窗口，正是窗口的 75%
    e = lc.launch_env(prof, None, "direct")
    win = int(e["CLAUDE_CODE_MAX_CONTEXT_TOKENS"])
    assert lc.compact_line(win, e[lc.PCT_KEY]) == int(win * 0.75)
    assert lc.compact_line(win, lc.compact_pct(win, lc.compact_base(prof))) == int(win * 0.75)
    # 按会话档案找方案：conn 空 = 默认方案
    d = lc.compact_base_of_meta({"conn": "没有的方案", "model": "m"})
    assert d is None


def test_env_fp_is_a_digest_that_changes_with_the_config(env):
    a = lc.launch_env(_wiz("A", "deepseek", "b", "k1", {}), None, "direct")
    b = lc.launch_env(_wiz("A", "deepseek", "b", "k2", {}), None, "direct")
    c = lc.launch_env(_wiz("A", "deepseek", "b", "k1", {}), None, "route", ("http://x/r/t", "e"))
    assert lc.env_fp(a) == lc.env_fp(copy.deepcopy(a))
    assert lc.env_fp(a) != lc.env_fp(b)                # 密钥换了
    assert lc.env_fp(a) != lc.env_fp(c)                # 形态换了（代理起来 / 停了）
    assert len(lc.env_fp(a)) == 16 and "k1" not in lc.env_fp(a)


# ---------------------------------------------------------------- 代理路由回调

def test_route_resolves_a_tag_to_that_vendor_only(env):
    a = _wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic", "sk-a", {})
    b = _wiz("智谱 BigModel", "bigmodel", "https://open.bigmodel.cn/api/anthropic", "sk-b", {})
    _write_profiles(env, [a, b], active="DeepSeek")
    ra, rb = lc.resolve_route(lc.tag_of("DeepSeek")), lc.resolve_route(lc.tag_of("智谱 BigModel"))
    assert ra == {"name": "DeepSeek", "base_url": "https://api.deepseek.com/anthropic",
                  "auth": "bearer", "key": "sk-a"}
    assert rb == {"name": "智谱 BigModel", "base_url": "https://open.bigmodel.cn/api/anthropic",
                  "auth": "bearer", "key": "sk-b"}
    assert lc.resolve_route("deadbeef0000") is None
    assert lc.resolve_route("") is None and lc.resolve_route(None) is None


def test_route_refuses_a_vendor_without_endpoint_or_key(env):
    _write_profiles(env, [_wiz("NoKey", "deepseek", "https://api.deepseek.com/anthropic", "", {})])
    assert lc.resolve_route(lc.tag_of("NoKey")) is None
    _write_profiles(env, [{"name": "NoUrl", "settings": {"env": {"ANTHROPIC_AUTH_TOKEN": "k"}}}])
    assert lc.resolve_route(lc.tag_of("NoUrl")) is None


def test_route_reads_the_table_fresh_so_a_rotated_key_takes_effect(env):
    prof = _wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic", "sk-old", {})
    _write_profiles(env, [prof], active="DeepSeek")
    tag = lc.tag_of("DeepSeek")
    assert lc.resolve_route(tag)["key"] == "sk-old"
    _write_profiles(env, [dict(prof, settings={"env": {
        "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic", "ANTHROPIC_AUTH_TOKEN": "sk-new"}})],
                    active="DeepSeek")
    assert lc.resolve_route(tag)["key"] == "sk-new"


def test_unreadable_profile_table_yields_no_routes(env):
    env.profiles.write_text("{half", encoding="utf-8")
    assert lc.resolve_route(lc.tag_of("DeepSeek")) is None
    assert lc.model_catalog() == []


def test_model_catalog_lists_every_profile_with_its_models(env):
    a = _wiz("DeepSeek", "deepseek", "b", "k", {"ANTHROPIC_MODEL": "deepseek-v4-pro"})
    b = {"name": "中转站", "settings": {"env": {
        "ANTHROPIC_BASE_URL": "https://relay", "ANTHROPIC_AUTH_TOKEN": "k",
        "ANTHROPIC_MODEL": "Relay-Big"}}}
    _write_profiles(env, [a, b], active="中转站")
    cat = lc.model_catalog()
    assert [c["name"] for c in cat] == ["DeepSeek", "中转站"]
    assert [c["active"] for c in cat] == [False, True]
    assert cat[0]["tag"] == lc.tag_of("DeepSeek")
    d = {m["id"]: m["default"] for m in cat[0]["models"]}
    assert d["deepseek-v4-pro"] is True and d["deepseek-flash"] is False
    assert [m["id"] for m in cat[1]["models"]] == ["Relay-Big"]


# ---------------------------------------------------------------- 入参规整

def test_clean_models_normalises_and_rejects():
    ok, why = lc.clean_models([
        {"id": " a1 ", "ctx": 200000, "vision": True}, {"id": "a2", "ctx": "", "vision": None}])
    assert ok == [{"id": "a1", "ctx": 200000, "vision": True}, {"id": "a2", "ctx": 0, "vision": False}]
    assert why == ""
    for bad, word in (([{"id": "a", "ctx": 999}], "窗口"),
                      ([{"id": "a", "ctx": "abc"}], "窗口"),
                      ([{"id": "a"}, {"id": "A"}], "重复"),
                      ([{"id": ""}], "至少"),
                      ("nope", "至少")):
        got, why = lc.clean_models(bad)
        assert got is None and word in why, (bad, why)


# ---------------------------------------------------------------- 方案表接口

def test_profile_list_carries_the_model_table(env):
    _write_profiles(env, [_wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic",
                               "sk-1234567890abcdef", {"ANTHROPIC_MODEL": "deepseek-v4-pro"})],
                    active="DeepSeek")
    j = env.client.get("/api/claude/profiles").get_json()
    assert j["ok"] and len(j["profiles"]) == 1
    p = j["profiles"][0]
    assert p["tag"] == lc.tag_of("DeepSeek") and p["default_model"] == "deepseek-v4-pro"
    assert [m["id"] for m in p["models"]] == ["deepseek-v4-pro", "deepseek-flash"]
    assert "sk-1234567890abcdef" not in json.dumps(j)        # 密钥仍然只给掩码


def test_saving_a_model_table_touches_only_that_profile(env, monkeypatch):
    a = _wiz("DeepSeek", "deepseek", "b", "sk-a", {"ANTHROPIC_MODEL": "deepseek-v4-pro"})
    b = _wiz("Kimi", "kimi", "c", "sk-b", {"ANTHROPIC_MODEL": "kimi-k3"})
    _write_profiles(env, [a, b], active="Kimi")
    cfg_before = (env.tmp / "config.json").read_text(encoding="utf-8")
    j = env.client.post("/api/claude/profiles/models", json={
        "name": "DeepSeek", "default_model": "deepseek-flash",
        "models": [{"id": "deepseek-flash", "ctx": 500000},
                   {"id": "deepseek-v4-pro", "ctx": 1000000},
                   {"id": "mine", "ctx": 128000}]}).get_json()
    assert j["ok"], j
    assert j["default_model"] == "deepseek-flash"
    d = _read(env.profiles)
    assert d["active"] == "Kimi"
    by = {p["name"]: p for p in d["profiles"]}
    # 别的方案一个字没动。只多一个 route_tag：路由标签定在方案上
    # （claude_default._freeze_route_tags），第一次写方案表时给每一条补上，值就是按
    # 名字派生的那个——除此之外任何多出来的键都是写方越界
    kimi = {k: v for k, v in by["Kimi"].items() if k != "route_tag"}
    assert kimi == b, kimi                                  # 别的方案一个字没动
    assert by["Kimi"]["route_tag"] == lc.tag_of("Kimi")
    assert by["DeepSeek"]["route_tag"] == lc.tag_of("DeepSeek")
    assert by["DeepSeek"]["provider"] == "deepseek"
    assert by["DeepSeek"]["default_model"] == "deepseek-flash"
    # 模型表改了 → 七个档位 env 键按表派生写回该方案快照（用户拍板「后端按表派生」）：
    # 默认 deepseek-flash 顶主模型与 Opus，其余按表序 deepseek-v4-pro → Sonnet、mine → 轻量档；
    # 其余键（网关、密钥）原样
    envc = by["DeepSeek"]["settings"]["env"]
    assert envc["ANTHROPIC_MODEL"] == "deepseek-flash"
    assert envc["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "deepseek-flash"
    assert envc["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "deepseek-v4-pro"
    assert envc["CLAUDE_CODE_SUBAGENT_MODEL"] == "mine"
    assert envc["ANTHROPIC_BASE_URL"] == "b" and envc["ANTHROPIC_AUTH_TOKEN"] == "sk-a"
    # 派生结果跟着变：窗口按用户改的来
    ms = {m["id"]: m for m in lc.profile_models(by["DeepSeek"])}
    assert ms["deepseek-flash"]["ctx"] == 500000
    assert ms["mine"] == {"id": "mine", "ctx": 128000, "vision": False}
    # 只写方案表：config.json 一个字没动
    assert (env.tmp / "config.json").read_text(encoding="utf-8") == cfg_before


def test_saving_a_model_table_rejects_bad_input(env):
    _write_profiles(env, [_wiz("DeepSeek", "deepseek", "b", "sk-a", {})])
    before = env.profiles.read_text(encoding="utf-8")
    cases = [
        ({"models": [{"id": "deepseek-v4-pro"}]}, "方案名"),
        ({"name": "DeepSeek", "models": [{"id": "a", "ctx": 1}]}, "窗口"),
        ({"name": "DeepSeek", "models": [{"id": "deepseek-v4-pro"}],
          "default_model": "glm-5.4"}, "不在这个方案"),
        ({"name": "没有这个方案", "models": [{"id": "a"}]}, "方案不存在"),
    ]
    for body, word in cases:
        r = env.client.post("/api/claude/profiles/models", json=body)
        assert not r.get_json()["ok"] and word in r.get_json()["err"], (body, r.get_json())
    assert env.profiles.read_text(encoding="utf-8") == before       # 一个字都没写


def test_saving_a_model_table_on_an_unreadable_table_writes_nothing(env):
    e = env
    e.profiles.write_text('{"profiles": [', encoding="utf-8")
    r = e.client.post("/api/claude/profiles/models", json={
        "name": "DeepSeek", "models": [{"id": "a"}]})
    assert not r.get_json()["ok"] and "读不出来" in r.get_json()["err"]
    assert e.profiles.read_text(encoding="utf-8") == '{"profiles": ['


def test_rebuilding_a_profile_keeps_provider_and_model_table(env):
    """存方案 / 同步激活方案都是整条重建——provider、模型表、默认模型必须跟着走。"""
    old = {"name": "DeepSeek", "settings": {"env": {}}, "provider": "deepseek",
           "models": [{"id": "m", "ctx": 5, "vision": None}], "default_model": "m"}
    fresh = {"name": "DeepSeek", "settings": {"env": {"ANTHROPIC_MODEL": "x"}}}
    got = cd._keep_model_fields(old, dict(fresh))
    assert got["provider"] == "deepseek" and got["models"] == old["models"]
    assert got["default_model"] == "m" and got["settings"] == fresh["settings"]
    assert cd._keep_model_fields(None, dict(fresh)) == fresh
    # 重建时已经带了的新值不被旧值盖掉
    newer = dict(fresh, default_model="y")
    assert cd._keep_model_fields(old, newer)["default_model"] == "y"


def test_saving_current_settings_as_a_profile_keeps_its_provider(env):
    env.settings.write_text(json.dumps({"env": {"ANTHROPIC_MODEL": "deepseek-v4-pro"}}),
                            encoding="utf-8")
    _write_profiles(env, [_wiz("DeepSeek", "deepseek", "b", "sk-a", {},
                               models=[{"id": "deepseek-v4-pro", "ctx": 7, "vision": True}])])
    j = env.client.post("/api/claude/profiles/save", json={"name": "DeepSeek"}).get_json()
    assert j["ok"], j
    p = _read(env.profiles)["profiles"][0]
    assert p["provider"] == "deepseek" and p["models"][0]["ctx"] == 7


def test_syncing_the_active_snapshot_keeps_its_provider(env):
    env.settings.write_text(json.dumps({"env": {"ANTHROPIC_MODEL": "deepseek-v4-pro"}}),
                            encoding="utf-8")
    _write_profiles(env, [_wiz("DeepSeek", "deepseek", "b", "sk-a", {})], active="DeepSeek")
    assert cd._sync_active_profile_snapshot() == "DeepSeek"
    assert _read(env.profiles)["profiles"][0]["provider"] == "deepseek"


# ---------------------------------------------------------------- 窗口不超过 CLI 的上限

def test_no_template_window_exceeds_the_cli_cap():
    """Claude Code 认的窗口上限是十进制 1000000（model_table.CLI_WINDOW_MAX），也是它自己
    说的 1M：--agents 里的子代理窗口超过它，整份配置被拒、会话起不来（Kimi 方案的真机
    实锤——模板里原样抄了 ZCode 的 1048576）；环境变量窗口超过它被钳并告警。模板表是窗口
    的源头，这里不许出现比它大的数；显示上仍是 1M。"""
    assert lc.CLI_WINDOW_MAX == 1000000 and lc.WINDOW_1M == lc.CLI_WINDOW_MAX
    for t in ap.PROVIDERS:
        assert 0 < t["ctx"] <= lc.CLI_WINDOW_MAX, (t["id"], t["ctx"])
        for mid, ctx in t["models"]:
            assert 0 < ctx <= lc.CLI_WINDOW_MAX, (t["id"], mid, ctx)
    assert lc.window_tag(lc.CLI_WINDOW_MAX) == "1M"


def test_windows_from_every_source_are_capped_at_the_cli_limit(env):
    """存量方案表里存过的、快照里的窗口键、名字后缀——不管窗口从哪来，出口都不超过上限。
    不钳的话两边各说各话：CLI 实际按 1000000 运行，占比、压缩线、超窗拦截线却按 1048576
    算（界面显示用到 85% 时 CLI 已经认为是 89.5%，拦截线也落在 CLI 的窗口之外）。"""
    big = lc.CLI_WINDOW_MAX + 48576                  # 存量方案表里存过的二进制 1M
    stored = _wiz("Kimi", "kimi", "https://k.example.com/anthropic", "sk-k",
                  {"ANTHROPIC_MODEL": "kimi-k3"}, models=[{"id": "kimi-k3", "ctx": big}])
    assert lc.profile_models(stored)[0]["ctx"] == lc.CLI_WINDOW_MAX
    snap = {"name": "m", "settings": {"env": {
        "ANTHROPIC_MODEL": "plain",
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(big), "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(big)}}}
    assert lc.model_window(snap, "plain") == lc.CLI_WINDOW_MAX      # 快照窗口键
    assert lc.model_window({"name": "m", "settings": {"env": {}}}, "x[1m]") == lc.CLI_WINDOW_MAX
    e = lc.launch_env(stored, "kimi-k3", "direct")
    assert e["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == e["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "1000000"
    # 线跟着同一个窗口走：压缩线在窗口的 90%，预警线在八成
    assert lc.compact_line(lc.CLI_WINDOW_MAX, e[lc.PCT_KEY]) == 900000
    assert lc.warn_pct(lc.CLI_WINDOW_MAX) == 80
    assert lc.window_tag(big) == lc.window_tag(lc.CLI_WINDOW_MAX) == "1M"     # 显示不变


def test_saving_a_window_above_the_cli_limit_is_refused():
    """设置页手填超过上限的窗口：拒绝并说清原因，不悄悄改小（填了 150 万、按 100 万用却
    不告诉本人，表上的数和实际运行的就对不上）。"""
    got, why = lc.clean_models([{"id": "x", "ctx": "1048576"}])
    assert got is None and str(lc.CLI_WINDOW_MAX) in why and "x" in why
    got, why = lc.clean_models([{"id": "x", "ctx": "1500000"}])
    assert got is None
    got, why = lc.clean_models([{"id": "x", "ctx": "1000000"}, {"id": "y"}])
    assert why == "" and [m["ctx"] for m in got] == [lc.CLI_WINDOW_MAX, 0]
    got, why = lc.clean_models([{"id": "x", "ctx": "999"}])
    assert got is None and "1000" in why


# ---------------------------------------------------------------- 方案卡整合（网关/密钥/视觉/派生档位）

def test_reveal_gives_the_full_token_only_when_asked(env):
    _write_profiles(env, [_wiz("DeepSeek", "deepseek", "https://api.deepseek.com/anthropic",
                               "sk-1234567890abcdef", {"ANTHROPIC_MODEL": "deepseek-v4-pro"})],
                    active="DeepSeek")
    plain = env.client.get("/api/claude/profiles").get_json()
    assert "token" not in plain["profiles"][0]
    assert "sk-1234567890abcdef" not in json.dumps(plain)
    j = env.client.get("/api/claude/profiles?reveal=1").get_json()
    assert j["profiles"][0]["token"] == "sk-1234567890abcdef"
    assert j["profiles"][0]["token_masked"] == plain["profiles"][0]["token_masked"]


def test_new_blank_profile_does_not_copy_settings_and_refuses_duplicates(env):
    env.settings.write_text(json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": "old-tok",
                                                "ANTHROPIC_BASE_URL": "https://old.example.com"}}),
                            encoding="utf-8")
    r = env.client.post("/api/claude/profiles/save", json={"name": "空白", "blank": True})
    assert r.get_json()["ok"] is True, r.get_json()
    p = _read(env.profiles)["profiles"][0]
    assert p["name"] == "空白" and p["settings"] == {"env": {}} and "models" not in p
    # 重名新建拒绝，不覆盖已有
    r = env.client.post("/api/claude/profiles/save", json={"name": "空白", "blank": True})
    assert r.status_code == 409 and r.get_json()["ok"] is False
    # 不带 blank 的存当前为方案照旧（拿 settings 快照、同名覆盖）
    assert env.client.post("/api/claude/profiles/save", json={"name": "空白"}).get_json()["ok"] is True
    assert _read(env.profiles)["profiles"][0]["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] == "old-tok"


def test_blank_profile_apply_keeps_user_settings_and_only_merges_env(env):
    """P0 回归：新建的空白方案（快照只有 {"env": {}}）设为默认时，不许整份替换
    settings.json——用户的 permissions / hooks 等要留着；在方案卡里填过网关的也要只并入 env。"""
    env.settings.write_text(json.dumps({
        "permissions": {"allow": ["mcp__mine"]}, "hooks": {"PreToolUse": []},
        "env": {"ANTHROPIC_AUTH_TOKEN": "old-tok", "ANTHROPIC_MODEL": "old-main"}}), encoding="utf-8")
    r = env.client.post("/api/claude/profiles/save", json={"name": "空白", "blank": True})
    assert r.get_json()["ok"] is True, r.get_json()
    r = env.client.post("/api/claude/profiles/apply", json={"name": "空白"}).get_json()
    assert r["ok"] is True, r
    got = _read(env.settings)
    assert got["permissions"] == {"allow": ["mcp__mine"]} and got["hooks"] == {"PreToolUse": []}
    assert got["env"]["ANTHROPIC_AUTH_TOKEN"] == "old-tok"          # 空方案不覆盖已有 env
    # 填过网关 / 密钥 / 模型表（快照仍然只有 env）后再设为默认：只并 env，别的键照留
    prof = _read(env.profiles)["profiles"][0]
    prof["settings"] = {"env": {"ANTHROPIC_AUTH_TOKEN": "sk-new", "ANTHROPIC_BASE_URL": "https://new.example.com/anthropic"}}
    cd._write_profiles({"profiles": [prof], "active": ""})
    r = env.client.post("/api/claude/profiles/apply", json={"name": "空白"}).get_json()
    assert r["ok"] is True and "完整快照" in (r.get("warning") or ""), r
    got = _read(env.settings)
    assert got["permissions"] == {"allow": ["mcp__mine"]} and got["hooks"] == {"PreToolUse": []}
    assert got["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-new"
    assert got["env"]["ANTHROPIC_BASE_URL"] == "https://new.example.com/anthropic"
    assert got["env"]["ANTHROPIC_MODEL"] == "old-main"                # 合并语义：不清别的键


def test_blank_profile_stays_blank_after_sync_active_and_apply_keeps_user_settings(env):
    """P0 回归（绕过路径）：空白方案设为默认 → API 面板「保存配置」(sync_active) → 再 apply，
    仍走合并语义（blank 标记不能被同步抹掉，快照不能变成当前 settings 的副本）。"""
    env.settings.write_text(json.dumps({
        "permissions": {"allow": ["mcp__mine"]}, "hooks": {"PreToolUse": []},
        "env": {"ANTHROPIC_AUTH_TOKEN": "old-tok"}}), encoding="utf-8")
    assert env.client.post("/api/claude/profiles/save", json={"name": "空白", "blank": True}).get_json()["ok"]
    cd._last_applied_profile["name"] = None
    assert env.client.post("/api/claude/profiles/apply", json={"name": "空白"}).get_json()["ok"]
    # 在方案卡里填网关后保存，再走「保存配置」的同步
    assert env.client.post("/api/claude/profiles/models", json={
        "name": "空白", "base_url": "https://new.example.com/anthropic", "token": "sk-new",
        "models": [{"id": "m1", "ctx": 0}]}).get_json()["ok"]
    env.settings.write_text(json.dumps({
        "permissions": {"allow": ["mcp__mine"]}, "hooks": {"PreToolUse": []},
        "env": {"ANTHROPIC_AUTH_TOKEN": "sk-new", "ANTHROPIC_BASE_URL": "https://new.example.com/anthropic"}}),
        encoding="utf-8")
    assert cd._sync_active_profile_snapshot() == "空白"
    p = _read(env.profiles)["profiles"][0]
    assert p.get("blank") is True                                    # 标记还在
    assert p["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-new"  # 快照没被当前 settings 整份刷新
    assert p["settings"]["env"].get("ANTHROPIC_MODEL") == "m1"
    _write_profiles(env, [{"name": "别的", "settings": {"permissions": {"allow": []}, "env": {}}}], active="")
    env.settings.write_text(json.dumps({
        "permissions": {"allow": ["mcp__mine"]}, "hooks": {"PreToolUse": []},
        "env": {"ANTHROPIC_AUTH_TOKEN": "sk-new"}}), encoding="utf-8")
    _write_profiles(env, [p], active="")
    cd._last_applied_profile["name"] = None
    r = env.client.post("/api/claude/profiles/apply", json={"name": "空白"}).get_json()
    assert r["ok"] is True and "完整快照" in (r.get("warning") or ""), r
    got = _read(env.settings)
    assert got["permissions"] == {"allow": ["mcp__mine"]} and got["hooks"] == {"PreToolUse": []}


def test_saving_base_url_and_key_for_the_active_profile_syncs_settings(env, monkeypatch):
    _write_profiles(env, [_wiz("DeepSeek", "deepseek", "https://old.example.com/anthropic",
                               "sk-old", {"ANTHROPIC_MODEL": "deepseek-v4-pro"}),
                          _wiz("Kimi", "kimi", "https://api.moonshot.cn/anthropic", "sk-kimi",
                               {"ANTHROPIC_MODEL": "kimi-k3"})], active="DeepSeek")
    env.settings.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://old.example.com/anthropic",
                                                "ANTHROPIC_AUTH_TOKEN": "sk-old"}}), encoding="utf-8")
    j = env.client.post("/api/claude/profiles/models", json={
        "name": "DeepSeek", "base_url": "https://new.example.com/anthropic", "token": "sk-new",
        "default_model": "deepseek-flash",
        "models": [{"id": "deepseek-flash", "ctx": 500000, "vision": True},
                   {"id": "deepseek-v4-pro", "ctx": 1000000}]}).get_json()
    assert j["ok"] is True, j
    assert j["base_url"] == "https://new.example.com/anthropic"
    senv = _read(env.settings)["env"]
    assert senv["ANTHROPIC_AUTH_TOKEN"] == "sk-new" and senv["ANTHROPIC_BASE_URL"] == "https://new.example.com/anthropic"
    assert senv["ANTHROPIC_MODEL"] == "deepseek-flash" and senv["ANTHROPIC_DEFAULT_OPUS_MODEL_NAME"] == "deepseek-flash"
    assert senv["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "deepseek-v4-pro"
    # 非激活方案：只改自己，settings 不动
    env.settings.write_text(json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": "sk-new"}}), encoding="utf-8")
    j = env.client.post("/api/claude/profiles/models", json={
        "name": "Kimi", "base_url": "https://k2.example.com/anthropic", "token": "sk-k2",
        "models": [{"id": "kimi-k3", "ctx": 1000000, "vision": False}]}).get_json()
    assert j["ok"] is True, j
    assert _read(env.settings)["env"] == {"ANTHROPIC_AUTH_TOKEN": "sk-new"}
    kimi = next(p for p in _read(env.profiles)["profiles"] if p["name"] == "Kimi")
    assert kimi["settings"]["env"]["ANTHROPIC_BASE_URL"] == "https://k2.example.com/anthropic"
    assert kimi["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-k2"
    assert kimi["models"][0]["vision"] is False


def test_derive_slots_from_the_model_table():
    from src.harness import model_table as mt
    prof = {"name": "x", "models": [{"id": "a", "ctx": 0}, {"id": "b", "ctx": 0}, {"id": "c", "ctx": 0}],
            "default_model": "b"}
    assert mt.derive_slots(prof) == [
        ("ANTHROPIC_MODEL", "b"), ("ANTHROPIC_DEFAULT_OPUS_MODEL", "b"),
        ("ANTHROPIC_DEFAULT_SONNET_MODEL", "a"), ("ANTHROPIC_DEFAULT_HAIKU_MODEL", "c"),
        ("ANTHROPIC_DEFAULT_FABLE_MODEL", "c"), ("ANTHROPIC_DEFAULT_FLASH_MODEL", "c"),
        ("CLAUDE_CODE_SUBAGENT_MODEL", "c")]
    one = {"name": "x", "models": [{"id": "only", "ctx": 0}], "default_model": "only"}
    assert dict(mt.derive_slots(one))["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "only"
    assert mt.derive_slots({"name": "空"}) == []
    v = mt.with_slot_names([("ANTHROPIC_DEFAULT_OPUS_MODEL", "big[1M]"), ("ANTHROPIC_MODEL", "big[1M]")])
    assert v == {"ANTHROPIC_DEFAULT_OPUS_MODEL": "big[1M]", "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME": "big",
                 "ANTHROPIC_MODEL": "big[1M]"}
