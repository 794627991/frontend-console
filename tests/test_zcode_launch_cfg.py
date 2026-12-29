# -*- coding: utf-8 -*-
"""ZCode 会话的隔离目录 / provider 配置 / 启动环境（src/harness/zcode_launch_cfg.py）
与 zcode.cjs / node 定位（src/harness/zcode_conn.py）的定点测试。

不连网、不起进程。工具目录的数据目录、数据目录、vendor 全部指进测试隔离的临时目录（换掉
两个模块手里那份 app_state 常量），前两个刻意不是同一个目录；方案是本文件自己拼的假方案，
密钥是假的。

钉住：
  · ZCode 的家固定在 工具目录\\data\\zcode：不从数据目录推、不往数据目录落
  · 目录布局：工具级 data / storage，会话级 db.sqlite / provider_config.json / home
  · spawn env 是白名单拼的整份环境：四个 ZCODE_* + 私有 HOME / USERPROFILE；本进程的
    其它变量（含密钥类的）不外泄
  · provider_config.json 是规范形态（键序、必填、值域），自检器对改坏的样本会报
  · 档位映射、模型选择；窗口取方案原值、[1M] 后缀剥掉、vision 以方案为准
  · 备不齐（没密钥 / 没端点 / 模型不在表里 / 会话号带路径）就抛，不留半截文件
  · 通用子代理的模型写进基座的 agents-state.json：面板指定优先、只写当前方案、别人的键留着；启动那段
    两把锁都带超时，进程没读到就撤回，任何一步没成都不挡会话启动
"""
import copy
import json
import logging
import os
import threading
import time
import types

import pytest

from src.harness import claude_default as cd  # noqa: E402
from src.harness import skills_repo as sr  # noqa: E402
from src.harness import zcode_conn as zc  # noqa: E402
from src.harness import zcode_launch_cfg as zl  # noqa: E402


def _prof(name, base, key, models, tag, slots=None, **extra):
    env = {"ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": key,
           "CLAUDE_CODE_EFFORT_LEVEL": "max"}
    env.update(slots or ({"ANTHROPIC_MODEL": models[0]["id"]} if models else {}))
    prof = {"name": name, "route_tag": tag, "settings": {"env": env}}
    if models is not None:
        prof["models"] = models
    prof.update(extra)
    return prof


ZHIPU = _prof("智谱", "https://open.bigmodel.cn/api/anthropic", "sk-zhipu-test-0001",
              [{"id": "glm-5.3-flash", "ctx": 1048576, "vision": True},
               {"id": "glm-5.3", "ctx": 1000000, "vision": False},
               {"id": "glm-5.4", "ctx": 1000000, "vision": True}],
              "90fd8f044d", default_model="glm-5.3-flash")
DEEPSEEK = _prof("DeepSeek", "https://api.deepseek.com/anthropic", "sk-ds-test-0002",
                 [{"id": "deepseek-v4-pro", "ctx": 1000000}, {"id": "deepseek-flash", "ctx": 1000000}],
                 "2b8939917b", default_model="deepseek-flash", provider="deepseek")
KIMI = _prof("Kimi", "https://api.moonshot.cn/anthropic", "sk-kimi-test-0003", None, "7c791da726",
             slots={"ANTHROPIC_MODEL": "kimi-k3.1-pro", "ANTHROPIC_DEFAULT_OPUS_MODEL": "kimi-k3.1-pro",
                    "ANTHROPIC_DEFAULT_SONNET_MODEL": "kimi-k3", "ANTHROPIC_DEFAULT_HAIKU_MODEL": "kimi-k2.7-code"},
             provider="kimi")
PID = {"智谱": "fc-90fd8f044d", "DeepSeek": "fc-2b8939917b", "Kimi": "fc-7c791da726"}
SECRET = "sk-zhipu-test-0001"


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """本文件写盘：先过隔离闸门。"""


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """换掉两个模块手里那份 app_state：工具目录的数据目录、数据目录、vendor 都在临时
    目录里。replace_retry 还用真的（只换路径常量，不换落盘行为）。
    TOOL_DATA_DIR 与 DATA_DIR 刻意分开：后者相当于用户改到别处的数据目录——ZCode 的
    路径只要有一处还从它推，用例里的断言就落空。"""
    from src import app_state as st
    tool = tmp_path / "tool" / "data"
    tool.mkdir(parents=True)
    data = tmp_path / "data"
    data.mkdir()
    ns = types.SimpleNamespace(
        TOOL_DATA_DIR=str(tool), DATA_DIR=str(data), REPLACE_WAIT=st.REPLACE_WAIT,
        replace_retry=st.replace_retry, VENDOR_DIR=str(tmp_path / "res" / "vendor"),
        APP_DIR=str(tmp_path / "app"), RUNTIME_DIR=str(tmp_path / "res" / "runtime"),
        OFFLINE_DIR=str(tmp_path / "res" / "offline_assets"))
    monkeypatch.setattr(zl, "_st", ns)
    monkeypatch.setattr(zc, "_st", ns)
    # 技能根指进临时目录：默认空的，要带内容的用例自己往里摆。不去读用户真实的技能目录
    ns.skills = tmp_path / "skills"
    ns.skills.mkdir()
    monkeypatch.setattr(sr, "_SKILLS_DIR", str(ns.skills))
    ns.proj = tmp_path / "proj"
    ns.proj.mkdir()
    return ns


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _session_dir(sb, sid):
    return os.path.join(sb.TOOL_DATA_DIR, "zcode", "sessions", sid)


def _under(path, root):
    """path 在 root 之下（按段比，不按字符串前缀：兄弟目录同前缀的不算）。"""
    return os.path.normcase(os.path.abspath(path)).startswith(
        os.path.normcase(os.path.abspath(root)) + os.sep)


def _mk(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("x")
    return path


# ---------------------------------------------------------------- 档位映射

@pytest.mark.parametrize("values,want,default,out", [
    (("disabled", "enabled"), None, "max", "enabled"),
    (("disabled", "enabled"), "max", "max", "enabled"),
    (("disabled", "enabled"), "medium", "", "enabled"),
    (("disabled", "enabled"), "disabled", "max", "disabled"),
    (("disabled", "enabled"), "ENABLED", "", "enabled"),
    (("disabled", "enabled"), None, None, "enabled"),
    (("disabled", "enabled"), None, "low", "enabled"),       # 只有开关档的模型：方案的默认档再低也是开
    (("low", "high", "max"), "medium", "max", "low"),       # 没有同名档：取强度不高于它的最高档
    (("low", "high", "max"), "high", "", "high"),
    (("low", "high", "max"), "max", "", "max"),
    (("low", "high", "max"), "xhigh", "", "high"),          # xhigh 比它最高的 max 还高：往下就近
    (("low", "high", "max"), "disabled", "", "low"),        # 没有 disabled：取最弱档
    (("low", "high", "max"), None, None, "max"),            # 没给目标：最高的非 disabled 档
    (("low", "high", "max"), None, "medium", "low"),        # 方案默认档也要就近
    (("low", "medium", "xhigh"), "medium", "", "medium"),
    (("low", "medium", "xhigh"), "high", "", "medium"),     # 最高一档叫 xhigh 的模型：high 往下就近
    (("low", "medium", "xhigh"), "max", "", "xhigh"),       # 往上没有更高的了：取它最高的那一档
    (("low", "medium", "xhigh"), "disabled", "", "low"),
    (("low", "medium", "xhigh"), None, None, "xhigh"),
    (("high", "max"), "low", "", "high"),                   # 比它低的强度档一个也没有：取最接近的那档
    (("enabled",), "low", "", "enabled"),                   # 只有开这一档：开了就是它
    (("disabled",), None, None, "disabled"),
    (("disabled", "low", "high", "max"), "medium", "", "low"),
    (("disabled", "low", "high", "max"), "disabled", "high", "disabled"),   # 要关就关，方案默认不拦
    (("disabled", "low", "high", "max"), None, "medium", "low"),
    ((), None, "max", "enabled"),                           # 空集合按缺省两档
])
def test_zcode_level_mapping(values, want, default, out):
    assert zl.zcode_level(values, want, default) == out


def test_level_and_selection_follow_profile_and_thought(sandbox):
    assert zl.default_model_selection(ZHIPU) == {
        "providerId": PID["智谱"], "modelId": "glm-5.3-flash", "options": {"reasoningLevel": "max"}}
    assert zl.default_model_selection(ZHIPU, "glm-5.4")["modelId"] == "glm-5.4"
    assert zl.default_model_selection(ZHIPU, "glm-5.3-flash[1M]")["modelId"] == "glm-5.3-flash"   # 剥后缀
    assert zl.thought_level_for(ZHIPU) == "max"                       # 方案默认档 max 在三档模型上就是它
    assert zl.thought_level_for(ZHIPU, None, "disabled") == "low"     # 三档模型没有关：取最弱档
    assert zl.thought_level_for(ZHIPU, None, "medium") == "low"       # 没有中：往下就近
    assert zl.model_levels(ZHIPU, "glm-5.3-flash") == ("low", "high", "max")
    low = copy.deepcopy(ZHIPU)
    low["settings"]["env"]["CLAUDE_CODE_EFFORT_LEVEL"] = "low"
    assert zl.thought_level_for(low) == "low"
    mid = copy.deepcopy(ZHIPU)
    mid["settings"]["env"]["CLAUDE_CODE_EFFORT_LEVEL"] = "medium"
    assert zl.thought_level_for(mid) == "low"                         # 方案默认档也要就近
    assert (zl.model_level_default(mid, "glm-5.3-flash"), zl.model_level_default(ZHIPU, "glm-5.3-flash")) \
        == ("low", "max")


# ---------------------------------------------------------------- 目录与 env

def test_prepare_session_env_layout_and_env(sandbox, monkeypatch):
    monkeypatch.setenv("ZC_LEAK", "1")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "sk-leak-0000")
    monkeypatch.setenv("HOMEDRIVE", "C:")
    monkeypatch.setenv("HOMEPATH", r"\Users\real")
    env = zl.prepare_session_env("sess_abc123", str(sandbox.proj), ZHIPU, "glm-5.3-flash", "high")
    root = os.path.join(sandbox.TOOL_DATA_DIR, "zcode")
    assert os.path.isdir(os.path.join(root, "data")) and os.path.isdir(os.path.join(root, "storage"))
    sdir = _session_dir(sandbox, "sess_abc123")
    home = os.path.join(sdir, "home")
    assert os.path.isdir(os.path.join(home, ".zcode"))
    assert os.path.isfile(os.path.join(sdir, "provider_config.json"))
    assert not os.path.exists(os.path.join(sdir, "db.sqlite"))     # 会话库由 ZCode 自己建，这里只给路径
    assert env["HOME"] == home == env["USERPROFILE"]
    assert env["ZCODE_DATA_BASE_DIR"] == os.path.join(root, "data")
    assert env["ZCODE_STORAGE_DIR"] == os.path.join(root, "storage")
    assert env["ZCODE_SESSION_DB_PATH"] == os.path.join(sdir, "db.sqlite")
    assert env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"] == os.path.join(sdir, "provider_config.json")
    assert all(isinstance(v, str) and v for v in env.values())
    # 白名单：系统变量在，其余一概不带（含密钥类的、会把 home 找歪的、本进程自己的 ZCode 变量）
    passthrough = ["PATH", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA"]
    passthrough += ["SYSTEMROOT"] if os.name == "nt" else []
    for k in passthrough:
        if os.environ.get(k):
            assert env.get(k) == os.environ.get(k), k          # AppData 不换成私有的：原样透传
    assert os.path.join(home, "AppData") not in env.values()
    upper = {k.upper() for k in env}
    for k in ("ZC_LEAK", "ANTHROPIC_AUTH_TOKEN", "HOMEDRIVE", "HOMEPATH", "FC_TEST_CHILD", "ZCODE_DATA_BASE_DIR2"):
        assert k not in upper, k
    assert SECRET not in env.values()                # 密钥只在配置文件里，不进环境变量


def test_zcode_home_is_the_tool_data_dir_and_never_the_data_dir(sandbox):
    """ZCode 的家固定在 工具目录\\data\\zcode（用户拍板「ZCode 会话数据要放工具目录…
    卸载/重装要保留」）：数据目录改到哪儿都不跟，也不往数据目录里落一个字——卸载重装、
    数据目录迁走之后会话数据都还在，与 config.json 同一个家。"""
    assert not _under(sandbox.DATA_DIR, sandbox.TOOL_DATA_DIR)
    assert not _under(sandbox.TOOL_DATA_DIR, sandbox.DATA_DIR)          # 两个目录确实分开：谁也不在谁之下
    info = zl.prepare_session("s1", str(sandbox.proj), ZHIPU)
    root = zl.tool_root()
    assert root == os.path.join(sandbox.TOOL_DATA_DIR, "zcode")
    env = info["env"]
    assert zl.session_dir("s1") == info["session_dir"]
    for p in (info["session_dir"], info["home"], info["db_path"], info["config_path"],
              info["data_dir"], info["storage_dir"]):
        assert _under(p, root), p
    assert not _under(sandbox.DATA_DIR, root), "比对函数自己要先会报：数据目录不在家之下"
    assert (env["ZCODE_DATA_BASE_DIR"], env["ZCODE_STORAGE_DIR"]) == (info["data_dir"], info["storage_dir"])
    assert env["ZCODE_SESSION_DB_PATH"] == info["db_path"]
    assert env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"] == info["config_path"]
    assert os.path.isfile(info["config_path"]) and os.path.isdir(info["home"])
    assert os.listdir(sandbox.DATA_DIR) == [], "数据目录里一个字没落"
    # 数据目录迁到别处之后（DATA_DIR 变了）：同一个会话铺出来的还是那几处
    sandbox.DATA_DIR = str(sandbox.proj / "moved")
    os.makedirs(sandbox.DATA_DIR)
    again = zl.prepare_session("s1", str(sandbox.proj), ZHIPU)
    assert again["env"] == env
    assert again["session_dir"] == info["session_dir"] and again["config_path"] == info["config_path"]
    assert os.listdir(sandbox.DATA_DIR) == [], "新的数据目录里也没落"


def test_spawn_env_only_takes_whitelisted_names_from_source(sandbox):
    src = {"PATH": "a;b", "SYSTEMROOT": r"C:\Windows", "HOME": "elsewhere", "ZCODE_FOO": "x",
           "APPDATA": r"C:\Users\u\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\u\AppData\Local",
           "HOMEPATH": r"\Users\u"}
    env = zl.spawn_env("h", "d", "s", "db", "cfg", {"K": "v"}, src=src)
    keys = {k.upper() for k in env}
    assert "ZCODE_FOO" not in keys and "HOMEPATH" not in keys and env["HOME"] == "h" and env["K"] == "v"
    assert env["PATH"] == "a;b" and env["SYSTEMROOT"] == r"C:\Windows"
    # AppData 原样透传：会话里的工具、本工具的 MCP 子进程（按 %APPDATA% 找后端锚点）都靠它
    assert env["APPDATA"] == r"C:\Users\u\AppData\Roaming"
    assert env["LOCALAPPDATA"] == r"C:\Users\u\AppData\Local"
    assert {k for k in keys if k.startswith("ZCODE_")} == {
        "ZCODE_DATA_BASE_DIR", "ZCODE_STORAGE_DIR", "ZCODE_SESSION_DB_PATH", "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"}


# ---------------------------------------------------------------- 技能配置并进私有 home

def test_skills_config_is_merged_into_private_home(sandbox):
    (sandbox.skills / "alpha").mkdir()
    (sandbox.skills / "alpha" / "SKILL.md").write_text("---\nname: alpha\n---\n", encoding="utf-8")
    (sandbox.skills / "beta.disabled").mkdir()
    (sandbox.skills / "beta.disabled" / "SKILL.md").write_text("---\nname: beta\n---\n", encoding="utf-8")
    info = zl.prepare_session("sk1", str(sandbox.proj), ZHIPU)
    assert info["skills_synced"] is True
    cfg = os.path.join(info["home"], ".zcode", "cli", "config.json")
    doc = _read(cfg)
    assert doc["skills"]["roots"] == [os.path.abspath(str(sandbox.skills))]
    assert doc["skill"][os.path.join(os.path.abspath(str(sandbox.skills)), "beta.disabled", "SKILL.md")] == {
        "enable": False}
    assert len(doc["skill"]) == 1
    mtime = os.path.getmtime(cfg)
    assert zl.prepare_session("sk1", str(sandbox.proj), ZHIPU)["skills_synced"] is True    # 幂等：重铺不改它
    assert os.path.getmtime(cfg) == mtime
    # 别的会话各有各的一份；别的键不动
    doc["mine"] = 1
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    zl.prepare_session("sk1", str(sandbox.proj), ZHIPU)
    assert _read(cfg)["mine"] == 1


def test_skills_sync_failure_does_not_block_the_session(sandbox, monkeypatch):
    calls = []

    def broken(home, **_kw):
        calls.append(home)
        raise OSError("disk")
    monkeypatch.setattr(sr, "sync_zcode_user_config", broken)
    info = zl.prepare_session("sk2", str(sandbox.proj), ZHIPU)
    assert calls == [info["home"]] and os.path.isdir(info["home"])     # home 建好之后才调
    assert info["skills_synced"] is False and info["env"]["HOME"] == info["home"]
    assert zl.prepare_session_env("sk2", str(sandbox.proj), ZHIPU)["HOME"] == info["home"]
    monkeypatch.setattr(sr, "sync_zcode_user_config", lambda home, **_kw: None)   # 对齐不了：skills_repo 自己告过警
    assert zl.prepare_session("sk3", str(sandbox.proj), ZHIPU)["skills_synced"] is False
    seen = []
    monkeypatch.setattr(sr, "sync_zcode_user_config", lambda home, **_kw: seen.append(home) or ["skills"])
    info = zl.prepare_session("sk4", str(sandbox.proj), ZHIPU)
    assert info["skills_synced"] is True and seen == [info["home"]]


def test_preparing_a_session_waits_long_enough_for_the_skill_sync_lock(sandbox, monkeypatch):
    """主进程的技能同步正持着跨进程的锁：铺会话环境这一处要等得比技能启停的全量同步久——会话环境只在
    起进程的时候铺，这一次没并进去，这一回这条会话就没有本工程的技能根。两头都钉：铺会话环境把
    等待上限交给同步函数；同步函数照这个上限等（锁被占 0.2 秒：上限 0.4 秒的等到了，0.05 秒的等不到）。"""
    import threading
    import time
    seen, real = [], sr.sync_zcode_user_config

    def _spy(home, skills_dir=None, wait=None):
        seen.append(wait)
        return real(home, skills_dir, wait)
    monkeypatch.setattr(sr, "sync_zcode_user_config", _spy)
    zl.prepare_session("sk6", str(sandbox.proj), ZHIPU)
    assert seen == [zl._SKILLS_SYNC_WAIT] and zl._SKILLS_SYNC_WAIT == 10.0, "等待上限交给了同步函数"
    home = os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "sessions", "sk7", "home")
    lock = os.path.join(sr._zcode_sessions_dir(), sr._ZCODE_SYNC_LOCK)

    def _sync_while_held(wait):
        got = {}
        held = sr._xlock(lock, 0.5)
        assert held is not None and held >= 0, "对照：锁在手里"

        def _run():
            got["started"] = True
            try:
                got["r"] = sr.sync_zcode_user_config(home, wait=wait)
            except Exception as e:            # noqa: BLE001
                got["e"] = e
        t = threading.Thread(target=_run)
        t.start()
        try:
            while "started" not in got:           # 等它真进了同步函数再计时
                time.sleep(0.005)
            time.sleep(0.2)
        finally:
            sr._xunlock(held)
        t.join(10)
        assert "e" not in got and "r" in got, got
        return got["r"]
    assert _sync_while_held(0.05) is None, "对照：上限只有 0.05 秒的，等不到"
    assert isinstance(_sync_while_held(0.4), list), "上限 0.4 秒的等到了锁，并进去了"


def test_skills_sync_wraps_import_errors(sandbox, monkeypatch):
    import sys
    pkg = sys.modules["src.harness"]
    monkeypatch.setitem(sys.modules, "src.harness.skills_repo", None)        # 可裁剪的域不在：导入即失败
    monkeypatch.delattr(pkg, "skills_repo", raising=False)
    info = zl.prepare_session("sk5", str(sandbox.proj), ZHIPU)
    assert info["skills_synced"] is False and info["env"]["HOME"] == info["home"]   # 会话照常备齐


# ------------------------------------------------- 通用子代理的模型（基座的 agents-state.json）
#
# 那份文件所有会话共用，基座给一条会话建运行时的时候读它、读完固化。这里的用例全在临时目录里，
# 不碰真的状态文件。


def _state(sandbox):
    return os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "storage", "v2", "agents-state.json")


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


def _put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _lock_is_free():
    got = zl._subagent_state_lock.acquire(blocking=False)
    if got:
        zl._subagent_state_lock.release()
    return got


def test_the_subagent_model_comes_from_the_panel_first_then_the_scheme_slot(sandbox):
    """面板指定的通用子代理模型优先，没指定用方案快照自带的档位键；都没有就跟随主会话（None）。
    取到的一律换算成这家 provider 下的模型选择，档位跟会话此刻的一样。"""
    picked = dict(ZHIPU, harness_roles={"subagent_model": "glm-5.4"})
    assert zl.subagent_model_for(picked, "low") == {
        "providerId": "fc-90fd8f044d", "modelId": "glm-5.4", "options": {"reasoningLevel": "low"}}
    assert zl.subagent_model_for(picked)["options"] == {"reasoningLevel": "max"}, "没给档位：方案的默认档位"
    # 会话里还存着换档位表之前的「关」：三档模型没有这一档，取最弱的那一档
    assert zl.subagent_model_for(picked, "disabled")["options"] == {"reasoningLevel": "low"}
    slot = copy.deepcopy(ZHIPU)
    slot["settings"]["env"]["CLAUDE_CODE_SUBAGENT_MODEL"] = "glm-5.3"
    assert zl.subagent_model_for(slot)["modelId"] == "glm-5.3"
    assert zl.subagent_model_for(ZHIPU) is None and zl.subagent_model_for(None) is None


def test_a_subagent_model_outside_the_table_falls_back_then_to_the_parent(caplog):
    """指定的名字不在模型表里：照原来的口径回退这一家的重档；重档也没有（或也不在表里）就跟随主会话，告警。"""
    off = dict(ZHIPU, harness_roles={"subagent_model": "deepseek-flash"})      # 别家的模型名
    assert zl.subagent_model_for(off) is None, "智谱的快照里没有重档键"
    heavy = copy.deepcopy(ZHIPU)
    heavy["settings"]["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] = "glm-5.3"
    heavy["harness_roles"] = {"subagent_model": "deepseek-flash"}
    assert zl.subagent_model_for(heavy)["modelId"] == "glm-5.3"
    heavy["settings"]["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] = "not-a-model"
    with caplog.at_level(logging.WARNING, logger=zl._log.name):
        assert zl.subagent_model_for(heavy) is None
    assert "不在它的模型表里" in caplog.text


def test_merging_keeps_what_it_does_not_own_and_drops_other_schemes_overrides():
    """合并只动内置子代理那两项与修订标记：禁用清单、插件覆盖、不认识的键原样留着；指向别家 provider 的
    内置覆盖摘掉（这条会话的配置里没有那一家，留着派那个子代理就起不来）；修订标记只升不降。"""
    other = {"providerId": "fc-2b8939917b", "modelId": "deepseek-flash"}        # 指向别家（DeepSeek）的
    mine = {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3"}                # 这一家（智谱）的
    old = {"disabledAgentIds": ["user:user:probe"], "builtInModelDefaultsRevision": 3,
           "pluginAgentModelSelectionOverrides": {"plugin:a@b:rev": other},
           "someFutureKey": {"x": 1},
           "builtInModelSelectionOverrides": {"Explore": other, "scout": other, "general-purpose": mine},
           "builtInModelInheritParent": ["Explore", "scout", "general-purpose", "not-an-agent"]}
    sel = {"providerId": "fc-90fd8f044d", "modelId": "glm-5.4", "options": {"reasoningLevel": "enabled"}}
    out = zl.merge_subagent_state(old, sel, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"] == {"general-purpose": sel}, \
        "指向别家的内置覆盖（Explore、认不出的 scout）都摘掉；这一家的旧值被新选择换掉"
    assert out["builtInModelInheritParent"] == ["Explore"], "与具体覆盖互斥；认不出的名字丢掉"
    assert out["builtInModelDefaultsRevision"] == 3
    assert all(out[k] == old[k] for k in ("disabledAgentIds", "pluginAgentModelSelectionOverrides", "someFutureKey"))
    # 跟随主会话（方案没指定时）：这一家留在 Explore 上的覆盖原样。general-purpose 上这一家的旧值
    # 是子代理管理页手设的（用户拍板「内置……可改模型+思考等级」，管理页在 fcManualBuiltIn 里存值）：
    # 方案没指定时保留、持续生效，不写跟随标记（基座以覆盖为准）。
    # 升级前旧文件没有 fcManualBuiltIn 登记（分不清手设还是投影）：按默认状态处理——方案没指定时摘掉回跟随
    manual = dict(old, fcManualBuiltIn={"general-purpose": mine})
    back = zl.merge_subagent_state(manual, None, "fc-90fd8f044d")
    assert back["builtInModelSelectionOverrides"] == {"general-purpose": mine},         "手设的通用子代理模型（provider 对得上）不被投影摘掉"
    assert back["builtInModelInheritParent"] == ["Explore"]
    # 带过登记键但登记里没有 general-purpose：盘上的覆盖是投影写的旧值，方案没指定时摘掉
    reg_empty = dict(old, fcManualBuiltIn={})
    assert zl.merge_subagent_state(reg_empty, None, "fc-90fd8f044d")["builtInModelSelectionOverrides"] == {},         "带过登记键、没登记的 general-purpose 覆盖（旧投影值）方案没指定时摘掉"
    # 升级前旧文件（没有登记键）：分不清来源，按默认状态（回跟随），不把旧值登记成手设
    defaulted = zl.merge_subagent_state(old, None, "fc-90fd8f044d")
    assert defaulted["builtInModelSelectionOverrides"] == {}, "无来源旧值按投影值摘掉"
    assert defaulted["fcManualBuiltIn"] == {}, "不登记"
    assert defaulted["builtInModelInheritParent"] == ["Explore", "general-purpose"], "回跟随会话（默认状态）"
    kept = dict(manual, builtInModelSelectionOverrides={"Explore": mine, "general-purpose": mine})
    assert zl.merge_subagent_state(kept, None, "fc-90fd8f044d")["builtInModelSelectionOverrides"] ==         {"Explore": mine, "general-purpose": mine}, "两个手设都保住"
    # 手设指向别家 provider 时照旧摘（这条会话的配置里没有那一家，留着派子代理就起不来）；登记留着
    foreign_sel = other
    foreign = dict(manual, builtInModelSelectionOverrides={"Explore": mine, "general-purpose": foreign_sel},
                   fcManualBuiltIn={"general-purpose": foreign_sel})
    gone = zl.merge_subagent_state(foreign, None, "fc-90fd8f044d")
    assert gone["builtInModelSelectionOverrides"] == {"Explore": mine}
    assert gone["builtInModelInheritParent"] == ["Explore", "general-purpose"], "摘了的回跟随"
    assert gone["fcManualBuiltIn"] == {"general-purpose": foreign_sel}, "手设登记还在（切回那家方案还能用）"
    # 互斥只对 general-purpose 做：Explore 的覆盖与跟随标记都是文件里原有的，并存也原样留着（基座以覆盖为准）
    both = dict(kept, builtInModelInheritParent=["Explore", "general-purpose"])
    left = zl.merge_subagent_state(both, sel, "fc-90fd8f044d")
    assert (left["builtInModelSelectionOverrides"]["Explore"], left["builtInModelInheritParent"]) == (mine, ["Explore"])
    assert left["fcManualBuiltIn"] == {"general-purpose": mine}, "方案值盖过手设：登记不动（值留手设的）"


def test_merging_onto_nothing_yields_a_complete_file():
    """没有文件（或不认识的内容）也写出完整的一份，带上修订标记：基座见到缺它的文件会先把内置覆盖清空一次。"""
    assert zl.merge_subagent_state({}, None, "fc-90fd8f044d") == {
        "disabledAgentIds": [], "builtInModelSelectionOverrides": {}, "builtInModelInheritParent": ["general-purpose"],
        "pluginAgentModelSelectionOverrides": {}, "builtInModelDefaultsRevision": zl.SUBAGENT_STATE_REVISION,
        "fcManualBuiltIn": {}}
    assert zl.merge_subagent_state("不认识的内容", None, "p")["builtInModelInheritParent"] == ["general-purpose"]
    for odd in (True, "3", 2.5, None):
        assert zl.merge_subagent_state({"builtInModelDefaultsRevision": odd}, None, "p")["builtInModelDefaultsRevision"] == 1


def test_reading_a_missing_or_broken_state_file(tmp_path):
    path = str(tmp_path / "v2" / "agents-state.json")
    assert zl.read_subagent_state(path) == ({}, None), "还没有：当空的"
    _put(path, b'\xef\xbb\xbf{"builtInModelInheritParent": ["Explore"]}')
    doc, raw = zl.read_subagent_state(path)
    assert doc == {"builtInModelInheritParent": ["Explore"]} and raw.startswith(b"\xef\xbb\xbf"), "带 BOM 也认"
    for bad, needle in ((b"{not json", "不是合法的 JSON"), (b"[1, 2]", "不是一个 JSON 对象"),
                        (b"\xff\xfe\x00", "不是合法的 JSON")):
        _put(path, bad)
        with pytest.raises(zl.SubagentStateError, match=needle):
            zl.read_subagent_state(path)
        assert _bytes(path) == bad, "无效的文件原样留着，没被盖成空份"


def test_a_state_file_that_cannot_be_written_is_reported(sandbox, monkeypatch):
    monkeypatch.setattr(sandbox, "REPLACE_WAIT", 0.05)
    os.makedirs(_state(sandbox))                       # 文件名被目录占着：换不上去
    with pytest.raises(zl.SubagentStateError, match="写不进"):
        zl.write_subagent_state({"a": 1}, _state(sandbox))
    assert os.path.isdir(_state(sandbox))
    assert [n for n in os.listdir(os.path.dirname(_state(sandbox))) if n.endswith(".tmp")] == [], "不留半截的临时文件"


def test_the_scope_writes_this_sessions_value_and_lets_go_once_the_base_has_read(sandbox):
    """进了作用域：状态文件已是这条会话的内容（面板指定的模型、会话的档位）、两把锁在手里。
    基座给这条会话建好了运行时（读完了）之后 release：锁放掉、文件留着。下一个会话进来按它自己的
    方案重写。跨进程的锁文件不叫基座那把锁的名字，放锁后留着（删了会让另一进程锁到重建的另一个文件）。"""
    prof = dict(ZHIPU, harness_roles={"subagent_model": "glm-5.4"})
    with zl.subagent_state_scope(prof, "low") as scope:
        assert scope.locked and scope.error is None
        assert not _lock_is_free(), "对照：模块锁在作用域手里"
        doc = _read(_state(sandbox))
        assert doc["builtInModelSelectionOverrides"] == {
            "general-purpose": {"providerId": "fc-90fd8f044d", "modelId": "glm-5.4", "options": {"reasoningLevel": "low"}}}
        assert doc["builtInModelInheritParent"] == [] and doc["builtInModelDefaultsRevision"] == 1
        lock_file = scope._lock_path
        assert lock_file == _state(sandbox) + ".fc-lock" and os.path.isfile(lock_file), "锁文件在状态文件旁边"
        scope.release()
        assert not scope.locked
        assert _lock_is_free(), "release 之后模块锁是空的"
        assert os.path.exists(lock_file), "锁文件留着（放锁不删，防另一进程锁到重建的另一个文件）"
    assert _read(_state(sandbox)) == doc, "基座读完了：出去时不回滚"
    other = dict(DEEPSEEK, harness_roles={"subagent_model": "deepseek-v4-pro"})
    with zl.subagent_state_scope(other, "enabled") as nxt:
        assert nxt.locked and not nxt.error
        ov = _read(_state(sandbox))["builtInModelSelectionOverrides"]
        assert list(ov) == ["general-purpose"], "上一家留在文件里的值被换掉了"
        assert ov["general-purpose"]["providerId"] == "fc-2b8939917b" and ov["general-purpose"]["modelId"] == "deepseek-v4-pro"
        nxt.release()
    # 没有指定通用子代理模型的方案：写成「跟随主模型」
    with zl.subagent_state_scope(ZHIPU, "enabled") as bare:
        assert bare.locked and not bare.error
        bare.release()
    doc = _read(_state(sandbox))
    assert doc["builtInModelSelectionOverrides"] == {} and doc["builtInModelInheritParent"] == ["general-purpose"]


def test_leaving_the_scope_before_the_base_has_read_restores_the_file(sandbox):
    """基座没读到（进程没起来、建会话被拒或没应答）就走出了作用域：文件恢复成写入前的样子，锁照放
    ——下一个会话不被它挡住，锁文件留着（放锁不删）。原本没有文件就撤回到没有。"""
    before = json.dumps({"disabledAgentIds": ["user:user:keep"], "builtInModelInheritParent": [],
                         "builtInModelSelectionOverrides": {}, "pluginAgentModelSelectionOverrides": {}}).encode("utf-8")
    _put(_state(sandbox), before)
    with pytest.raises(RuntimeError, match="进程没起来"):
        with zl.subagent_state_scope(dict(ZHIPU, harness_roles={"subagent_model": "glm-5.4"}), "enabled") as scope:
            assert scope.locked and _read(_state(sandbox))["builtInModelSelectionOverrides"]
            raise RuntimeError("进程没起来")
    assert _bytes(_state(sandbox)) == before, "写入前的原文一字不差地回来了"
    assert scope.error is None and _lock_is_free()
    assert os.path.exists(_state(sandbox) + ".fc-lock"), "锁文件留着（放锁不删）"
    os.remove(_state(sandbox))
    with zl.subagent_state_scope(ZHIPU, "enabled"):
        pass
    assert not os.path.exists(_state(sandbox)) and _lock_is_free()


def test_a_rollback_that_fails_says_so_and_still_lets_go(sandbox, monkeypatch):
    monkeypatch.setattr(sandbox, "REPLACE_WAIT", 0.05)
    _put(_state(sandbox), b'{"before": true}')
    with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
        assert scope.locked
        os.remove(scope.path)
        os.makedirs(scope.path)                                 # 状态文件的位置被目录占住：写不回去
    assert "没能恢复成写入前的样子" in scope.error and "下次启动会按它自己的方案重写" in scope.error
    assert _lock_is_free(), "撤不回也照放锁"


def test_a_broken_state_file_is_left_alone_and_the_reason_is_reported(sandbox):
    """状态文件读不出来：不动它、不挡会话启动，原因给用户看；出作用域锁照放，下一个会话不被它拖住。"""
    _put(_state(sandbox), b"{broken")
    for _ in range(2):
        with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
            assert not scope.locked
            assert "不是合法的 JSON" in scope.error and "重开会话" in scope.error
            assert not _lock_is_free(), "没成也还拿着模块锁：到出作用域才放"
        assert _lock_is_free()
    assert _bytes(_state(sandbox)) == b"{broken"


def test_a_write_failure_or_an_unresolvable_model_does_not_block_the_session(sandbox, monkeypatch):
    _put(_state(sandbox), b'{"before": true}')

    def _disk_full(path, text):
        raise OSError(28, "磁盘满")
    monkeypatch.setattr(zl, "_atomic_write_text", _disk_full)
    with zl.subagent_state_scope(dict(ZHIPU, harness_roles={"subagent_model": "glm-5.4"}), "enabled") as scope:
        assert not scope.locked and "写不进" in scope.error and "重开会话" in scope.error
    assert _bytes(_state(sandbox)) == b'{"before": true}' and _lock_is_free()
    # 路径被一个目录占着（读都读不了）：报的是读的文案，同样不挡
    os.remove(_state(sandbox))
    os.makedirs(_state(sandbox))
    with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
        assert not scope.locked and "读不了" in scope.error
    assert _lock_is_free()

    def _boom(prof, thought=None):
        raise ValueError("方案坏了")
    monkeypatch.setattr(zl, "subagent_model_for", _boom)
    with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
        assert not scope.locked and "算不出来" in scope.error and "ValueError: 方案坏了" in scope.error
    assert _lock_is_free()


@pytest.mark.skipif(os.name != "nt", reason="跨进程的文件锁只有 Windows 有")
def test_waiting_for_a_lock_gives_up_with_a_reason(sandbox, monkeypatch):
    """模块锁、文件锁都带超时：等满了拿不到就带着原因空手进来，会话照常起；别人的锁不被它放掉。"""
    monkeypatch.setattr(zl, "_SUBAGENT_STATE_WAIT", 0.05)
    monkeypatch.setattr(zl, "_SUBAGENT_FILE_WAIT", 0.05)
    assert zl._subagent_state_lock.acquire()
    try:
        with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
            assert not scope.locked and "别的会话正在启动" in scope.error and "重新打开会话" in scope.error
        assert zl._subagent_state_lock.locked(), "别人的模块锁没被它放掉"
    finally:
        zl._subagent_state_lock.release()
    lock_file = _state(sandbox) + ".fc-lock"
    held = zl._file_lock(_state(sandbox), 0.5)
    assert held not in (None, -1), "对照：文件锁在手里"
    try:
        assert zl._file_lock(_state(sandbox), 0.05) is None, "对照：等 0.05 秒拿不到别的句柄正持有的锁"
        with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
            assert not scope.locked and "别的进程正占着" in scope.error and "重新打开会话" in scope.error
        assert not os.path.exists(_state(sandbox)), "没拿到锁：文件没动"
        assert os.path.exists(lock_file), "没拿到锁：别人正持着的锁文件不许被它删掉"
        assert _lock_is_free(), "文件锁没拿到，模块锁照放"
    finally:
        zl._file_unlock(held, lock_file)
    again = zl._file_lock(_state(sandbox), 0.05)
    assert again not in (None, -1), "对照：放掉之后又能拿到"
    zl._file_unlock(again, lock_file)
    assert os.path.exists(lock_file), "锁文件留着（放锁不删）"


def test_a_lock_that_cannot_be_created_is_reported_in_its_own_words(sandbox, monkeypatch):
    """锁文件建不了的三种情形各说各的：放状态文件的那一层被文件占着、锁文件的路径被目录占着、
    目录写不了。都不挡会话，原因与处置给用户看。"""
    v2 = os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "storage", "v2")
    _mk(v2)                                     # 该放状态文件的那一层被一个文件占着
    with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
        assert not scope.locked and "建不了锁文件" in scope.error and "重开会话" in scope.error, scope.error
        assert "不是一个目录" in scope.error and "把那个文件挪走" in scope.error
    assert _lock_is_free()
    os.remove(v2)
    os.makedirs(_state(sandbox) + ".fc-lock")          # 锁文件的路径被一个目录占着
    with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
        assert not scope.locked and "被一个目录占着" in scope.error and "把它挪走" in scope.error, scope.error
        assert _state(sandbox) + ".fc-lock" in scope.error, "哪个路径，说清楚"
    assert not os.path.exists(_state(sandbox)) and _lock_is_free(), "没拿到锁：文件没动"
    os.rmdir(_state(sandbox) + ".fc-lock")

    def _denied(path, wait):
        raise PermissionError(13, "拒绝访问")
    monkeypatch.setattr(zl, "_file_lock", _denied)
    with zl.subagent_state_scope(ZHIPU, "enabled") as scope:
        assert "这个目录写不了" in scope.error and "检查这个目录能不能写" in scope.error, scope.error
        assert "拒绝访问" in scope.error, "系统报的那句原样带上"


class _TallyLock(object):
    """替下模块锁：记下每次来拿锁的是哪个线程（线程名），拿锁放锁照原样。"""

    def __init__(self):
        self._lock = threading.Lock()
        self.takers = []

    def acquire(self, blocking=True, timeout=-1):
        self.takers.append(threading.current_thread().name)
        return self._lock.acquire(blocking, timeout)

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()


def _wait_until(pred, what, limit=5.0):
    end = time.monotonic() + limit
    while time.monotonic() < end and not pred():
        time.sleep(0.005)
    assert pred(), "等到时限还没成立：%s" % what


def _scope_thread(name, order, background):
    """起一个线程进启动保护：进去了记下 (线程名, 没成的原因)，马上 release。"""
    def run():
        with zl.subagent_state_scope(ZHIPU, "low", background=background) as scope:
            order.append((name, scope.error))
            scope.release()
    t = threading.Thread(target=run, name=name)
    t.daemon = True
    return t


def test_a_background_warmup_lets_a_session_the_user_opened_go_first(sandbox, monkeypatch):
    """后台预起让路（用户拍板「后台预起让路」）：有前台会话正等着启动锁时，后台预起来拿锁不抢——
    前台拿到、用完，才轮到它。"""
    monkeypatch.setattr(zl, "_YIELD_SLEEP", 0.02)
    tally = _TallyLock()
    monkeypatch.setattr(zl, "_subagent_state_lock", tally)
    assert tally.acquire(), "对照：锁先在测试手里"
    order, handed = [], False
    fg = bg = None
    try:
        fg = _scope_thread("前台", order, False)
        fg.start()
        _wait_until(lambda: zl._fg_waiters == 1, "前台登记在等")
        bg = _scope_thread("后台", order, True)
        bg.start()
        time.sleep(0.1)                               # 够后台空转好几轮
        assert "后台" not in tally.takers, "前台正等着：后台预起不来抢锁"
        assert order == [], "锁还在测试手里：谁都没进去"
        tally.release()
        handed = True
    finally:
        if not handed:
            tally.release()
        for t in (fg, bg):
            if t is not None:
                t.join(5)
    assert not fg.is_alive() and not bg.is_alive()
    assert order == [("前台", None), ("后台", None)], order
    assert zl._fg_waiters == 0 and _lock_is_free()


def test_a_background_warmup_does_not_wait_when_nobody_is_waiting(sandbox):
    """没人在等启动锁：后台预起照常立刻拿到，不多等一步；它自己不登记成「前台在等」。"""
    t0 = time.monotonic()
    with zl.subagent_state_scope(ZHIPU, "low", background=True) as scope:
        assert scope.locked and not scope.error
        assert time.monotonic() - t0 < 1.0, "锁空着：不该在这儿等"
        assert zl._fg_waiters == 0, "后台预起不登记成前台"
        scope.release()
    assert zl._fg_waiters == 0 and _lock_is_free()


def test_a_background_warmup_gives_up_after_the_same_wait(sandbox, monkeypatch):
    """前台一直在等、锁一直被占着：后台预起等满同样的时限，与前台一样带着原因空手进来（会话照常起）；
    前台自己等满了，它的登记也就撤了。"""
    monkeypatch.setattr(zl, "_SUBAGENT_STATE_WAIT", 0.08)
    monkeypatch.setattr(zl, "_YIELD_SLEEP", 0.01)
    assert zl._subagent_state_lock.acquire(), "对照：锁在测试手里"
    order = []
    try:
        fg = _scope_thread("前台", order, False)
        fg.start()
        _wait_until(lambda: zl._fg_waiters == 1, "前台登记在等")
        bg = _scope_thread("后台", order, True)
        bg.start()
        fg.join(5)
        bg.join(5)
        assert not fg.is_alive() and not bg.is_alive()
        assert sorted(n for n, _err in order) == ["前台", "后台"], order
        for _name, err in order:
            assert err and "别的会话正在启动" in err and "等了 0 秒没轮到" in err, err
        assert zl._fg_waiters == 0, "前台等满了：登记撤掉"
        assert zl._subagent_state_lock.locked(), "测试手里的锁没被它们放掉"
    finally:
        zl._subagent_state_lock.release()
    assert _lock_is_free()


def test_the_scope_keeps_no_flag_for_whether_the_base_has_read(sandbox):
    """出作用域回不回滚只看 locked（release 之后是 False）：没有一个只写不读的 done 让人以为回滚靠它。"""
    from src.harness import session as sm
    assert not hasattr(sm._NoStateScope("x"), "done")
    with zl.subagent_state_scope(ZHIPU, "low") as scope:
        assert scope.locked and not hasattr(scope, "done")
        scope.release()
        assert not scope.locked and not hasattr(scope, "done")


def test_the_bases_own_lock_directory_is_left_alone_and_never_waited_for(sandbox):
    """基座自己那把锁是状态文件旁边的同名目录（<状态文件>.lock，它给状态文件做迁移时建）。本工程的
    锁不叫这个名字，两边互不等待、互不删除：基座的锁目录在那儿，本工程照常拿到锁、把文件换成这条
    会话的，那个目录没被碰；本工程持锁期间基座那个目录也建得出来；全程没有建出同名的
    <状态文件>.lock 让基座去拆。"""
    base_lock = _state(sandbox) + ".lock"
    os.makedirs(base_lock)
    try:
        with zl.subagent_state_scope(dict(ZHIPU, harness_roles={"subagent_model": "glm-5.4"}), "enabled") as scope:
            assert scope.locked and not scope.error, (scope.error, "对照：与基座同名的锁会撞上那个目录")
            assert _read(_state(sandbox))["builtInModelSelectionOverrides"]["general-purpose"]["modelId"] == "glm-5.4"
            assert os.path.isdir(base_lock) and os.listdir(base_lock) == [], "基座的锁目录原样"
            os.rmdir(base_lock)
            os.makedirs(base_lock)              # 基座此刻来做迁移：它的目录锁建得出来
            scope.release()
        assert os.path.isdir(base_lock) and os.listdir(base_lock) == [], "基座的锁目录原样：本工程没碰它"
        assert sorted(os.listdir(os.path.dirname(_state(sandbox)))) \
            == ["agents-state.json", "agents-state.json.fc-lock", "agents-state.json.lock"], \
            "本工程的锁文件留着（放锁不删），没多出别的"
    finally:
        if os.path.isdir(base_lock):
            os.rmdir(base_lock)


def test_the_state_file_and_the_agent_definitions_live_where_the_base_reads_them(sandbox):
    root = os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "storage")
    assert zl.subagent_state_path() == os.path.join(root, "v2", "agents-state.json")
    assert zl.agents_dir() == os.path.join(root, "agents")
    assert zl.subagent_state_path() + zl._SUBAGENT_LOCK_SUFFIX == os.path.join(root, "v2", "agents-state.json.fc-lock")
    assert zl._SUBAGENT_LOCK_SUFFIX != ".lock", "基座的锁叫 <状态文件>.lock，不能与它同名"


# ---------------------------------------------------------------- 私有 home 里的用户配置入口

NPM_TOKEN = "npm-fake-token-0000"
GIT_TOKEN = "ghp-fake-token-0000"


def _fake_user_home(tmp_path):
    """替身的用户 home：有两份配置文件与一个 .ssh；没有 .git-credentials。"""
    home = tmp_path / "real home"            # 带空格：命令行要经得起它
    ssh = home / ".ssh"
    (ssh / "sub").mkdir(parents=True)
    (home / ".gitconfig").write_bytes(b"[user]\r\n\tname = Real User\r\n")   # CRLF、原样保留
    (home / ".npmrc").write_text("registry=https://example.invalid\n//x/:_authToken=%s\n" % NPM_TOKEN,
                                 encoding="utf-8")
    (ssh / "config").write_text("Host x\n", encoding="utf-8")
    (ssh / "id_fake").write_text("PRIVATE KEY BODY", encoding="utf-8")
    (ssh / "id_fake.pub").write_text("ssh-ed25519 AAAA fake", encoding="utf-8")
    (ssh / "known_hosts").write_text("x ssh-ed25519 AAAA", encoding="utf-8")
    (ssh / "sub" / "n.txt").write_text("n", encoding="utf-8")
    (ssh / "too_big.bin").write_bytes(b"\0" * (zl._DIR_FILE_MAX + 1))
    return home


def _use_fake_home(monkeypatch, home):
    monkeypatch.setenv("FC_USER_HOME", str(home))


def _same_dir(a, b):
    sa, sb = os.stat(a), os.stat(b)
    return (sa.st_ino, sa.st_dev) == (sb.st_ino, sb.st_dev) and bool(sa.st_ino)


def _make_link(dst, src):
    """用产品自己的那两招建一个链接（这台机器上行得通的那一招）；都建不了返回空串。"""
    for make in (zl._make_symlink, zl._make_junction):
        if make(dst, src):
            return zl._link_kind(dst)
    return ""


def test_user_config_entries_are_created_in_the_private_home(sandbox, tmp_path, monkeypatch):
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    info = zl.prepare_session("u1", str(sandbox.proj), ZHIPU)
    home = info["home"]
    entries = info["user_entries"]
    assert entries[".gitconfig"] == "copy" and entries[".npmrc"] == "copy"
    assert ".git-credentials" not in entries                      # 用户没有的不建
    assert entries[".ssh"] in ("symlink", "junction", "copy")
    with open(os.path.join(home, ".gitconfig"), "rb") as f:       # 字节原样（CRLF 保留）
        assert f.read() == b"[user]\r\n\tname = Real User\r\n"
    assert open(os.path.join(home, ".npmrc"), encoding="utf-8").read() == open(
        os.path.join(str(real), ".npmrc"), encoding="utf-8").read()
    assert not os.path.lexists(os.path.join(home, ".git-credentials"))
    link = os.path.join(home, ".ssh")
    names = sorted(os.listdir(link))
    # 这台机器上建得了链接的话，产品就必须用的是链接（不是复制兜底）
    probe = str(tmp_path / "can_link_probe")
    can_link = bool(_make_link(probe, os.path.join(str(real), ".ssh")))
    if can_link:
        zl._drop_link(probe)
        assert entries[".ssh"] in ("symlink", "junction"), entries
    else:
        assert entries[".ssh"] == "copy"
    if entries[".ssh"] == "copy":
        assert names == ["config", "id_fake", "id_fake.pub", "known_hosts"]    # 子目录与大文件不复制
        assert os.path.isdir(os.path.join(str(real), ".ssh", "sub"))
    else:
        assert zl._is_link(link) and _same_dir(link, os.path.join(str(real), ".ssh"))
        assert names == ["config", "id_fake", "id_fake.pub", "known_hosts", "sub", "too_big.bin"]
        # 链接是活的：经它写的一行落到用户真实的 .ssh 里
        with open(os.path.join(link, "via_link.txt"), "w", encoding="utf-8") as f:
            f.write("x")
        assert os.path.isfile(os.path.join(str(real), ".ssh", "via_link.txt"))
        os.remove(os.path.join(str(real), ".ssh", "via_link.txt"))
    assert sorted(n for n in os.listdir(home) if n != ".zcode") == [".gitconfig", ".npmrc", ".ssh"]
    # 用户真实的目录没有被改动
    assert sorted(os.listdir(os.path.join(str(real), ".ssh"))) == [
        "config", "id_fake", "id_fake.pub", "known_hosts", "sub", "too_big.bin"]
    assert info["env"]["HOME"] == home                           # HOME 还是私有 home，入口在它里面


def test_git_credentials_are_copied_when_present(sandbox, tmp_path, monkeypatch):
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    body = ("https://user:%s@github.com\r\n" % GIT_TOKEN).encode("ascii")
    (real / ".git-credentials").write_bytes(body)
    info = zl.prepare_session("u1b", str(sandbox.proj), ZHIPU)
    assert info["user_entries"][".git-credentials"] == "copy"
    with open(os.path.join(info["home"], ".git-credentials"), "rb") as f:
        assert f.read() == body                                  # 字节原样（CRLF 保留）
    assert os.path.isfile(os.path.join(str(real), ".git-credentials"))   # 用户的那份没动


def test_user_entries_refresh_on_reprepare_and_replace_stale_links(sandbox, tmp_path, monkeypatch):
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    info = zl.prepare_session("u2", str(sandbox.proj), ZHIPU)
    home = info["home"]
    kind = info["user_entries"][".ssh"]
    with open(os.path.join(str(real), ".gitconfig"), "wb") as f:
        f.write(b"[user]\n\tname = Renamed\n")
    zl.prepare_session("u2", str(sandbox.proj), ZHIPU)
    with open(os.path.join(home, ".gitconfig"), "rb") as f:
        assert f.read() == b"[user]\n\tname = Renamed\n"            # 复制的是快照：重铺时刷新
    assert zl.prepare_session("u2", str(sandbox.proj), ZHIPU)["user_entries"][".ssh"] == kind   # 幂等
    if kind == "copy":
        return
    # 用户目录搬过家：旧链接指向别处，重铺时拆掉重建
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "other.txt").write_text("o", encoding="utf-8")
    link = os.path.join(home, ".ssh")
    zl._drop_link(link)
    assert _make_link(link, str(elsewhere))
    again = zl.prepare_session("u2", str(sandbox.proj), ZHIPU)
    assert again["user_entries"][".ssh"] == kind and _same_dir(link, os.path.join(str(real), ".ssh"))
    assert os.path.isfile(os.path.join(str(elsewhere), "other.txt"))     # 旧目标只是被解绑，没被删


def test_ssh_falls_back_to_copy_when_no_link_can_be_made(sandbox, tmp_path, monkeypatch, caplog):
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    monkeypatch.setattr(zl, "_make_symlink", lambda dst, src: False)      # 没有建符号链接的特权
    monkeypatch.setattr(zl, "_make_junction", lambda dst, src: False)     # 联接也建不了
    with caplog.at_level(logging.WARNING):
        info = zl.prepare_session("u3", str(sandbox.proj), ZHIPU)
    link = os.path.join(info["home"], ".ssh")
    assert info["user_entries"][".ssh"] == "copy" and os.path.isdir(link) and not zl._is_link(link)
    assert sorted(os.listdir(link)) == ["config", "id_fake", "id_fake.pub", "known_hosts"]
    assert "只复制了一份" in caplog.text and "too_big.bin" in caplog.text
    assert NPM_TOKEN not in caplog.text and "PRIVATE KEY BODY" not in caplog.text


def test_a_copied_ssh_dir_tries_a_link_again_only_after_a_while(sandbox, tmp_path, monkeypatch):
    """.ssh 上回只能复制（一时建不了链接）：之后重铺先不再试——建不了链接的机器每起一次进程都
    陪着等一回 mklink 不值；隔够时间再试一回，上回只是一时建不成的这回就回到链接，复制件撤掉、
    用户真实目录里不多出任何东西。隔够了还是建不成：复制件挪回原处照旧刷新。"""
    import time as _time
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    if not _make_link(str(tmp_path / "probe_link"), str(tmp_path)):
        pytest.skip("这台机器上建不了链接")
    zl._drop_link(str(tmp_path / "probe_link"))
    real_makes = {m.__name__: m for m in (zl._make_symlink, zl._make_junction)}
    tries = []

    def _no(dst, src):
        tries.append(1)
        return False
    monkeypatch.setattr(zl, "_make_symlink", _no)
    monkeypatch.setattr(zl, "_make_junction", _no)
    info = zl.prepare_session("u9", str(sandbox.proj), ZHIPU)
    home = info["home"]
    link, mark = os.path.join(home, ".ssh"), os.path.join(home, zl._SSH_LINK_RETRY_FILE)
    ssh_real = sorted(os.listdir(os.path.join(str(real), ".ssh")))
    assert info["user_entries"][".ssh"] == "copy" and len(tries) == 2 and os.path.isfile(mark)
    zl.prepare_session("u9", str(sandbox.proj), ZHIPU)
    assert len(tries) == 2 and info["user_entries"][".ssh"] == "copy", "刚失败过：重铺不再试"
    with open(mark, "w", encoding="utf-8") as f:                 # 上回失败是很久以前
        f.write(str(int(_time.time() * 1000) - zl._SSH_LINK_RETRY_S * 1000 - 1))
    zl.prepare_session("u9", str(sandbox.proj), ZHIPU)
    assert len(tries) == 4 and os.path.isdir(link) and not zl._is_link(link), "隔够了：又试了一回，还是不成"
    assert not os.path.lexists(link + ".fc-aside") and sorted(os.listdir(link)) == ["config", "id_fake", "id_fake.pub", "known_hosts"]
    assert sorted(os.listdir(os.path.join(str(real), ".ssh"))) == ssh_real, "真实目录分毫未动"
    with open(mark, "w", encoding="utf-8") as f:
        f.write(str(int(_time.time() * 1000) - zl._SSH_LINK_RETRY_S * 1000 - 1))
    for name, fn in real_makes.items():
        monkeypatch.setattr(zl, name, fn)
    again = zl.prepare_session("u9", str(sandbox.proj), ZHIPU)
    assert again["user_entries"][".ssh"] in ("symlink", "junction") and zl._same_dir(link, os.path.join(str(real), ".ssh"))
    assert not os.path.exists(mark) and not os.path.lexists(link + ".fc-aside")
    assert sorted(os.listdir(os.path.join(str(real), ".ssh"))) == ssh_real, "复制件没有混进真实目录"
    zl.prepare_session("u9", str(sandbox.proj), ZHIPU)          # 已经是链接：幂等
    assert zl._same_dir(link, os.path.join(str(real), ".ssh")) and not os.path.exists(mark)


def test_a_stale_link_that_cannot_be_dropped_is_reported_and_nothing_is_copied_through_it(
        sandbox, tmp_path, monkeypatch, caplog):
    """.ssh 指向别处的旧链接（用户目录搬过家）拆不掉：按建不成报上去，不许接着复制——旧链接还在，
    复制会顺着它写进它指向的那个别的目录。"""
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    if not _make_link(str(tmp_path / "probe_link"), str(tmp_path)):
        pytest.skip("这台机器上建不了链接")
    zl._drop_link(str(tmp_path / "probe_link"))
    info = zl.prepare_session("u10", str(sandbox.proj), ZHIPU)
    link = os.path.join(info["home"], ".ssh")
    zl._drop_link(link)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "other.txt").write_text("o", encoding="utf-8")
    assert _make_link(link, str(elsewhere))
    monkeypatch.setattr(zl, "_drop_link", lambda p: None)          # 拆不掉
    with caplog.at_level(logging.WARNING):
        again = zl.prepare_session("u10", str(sandbox.proj), ZHIPU)
    assert again["user_entries"][".ssh"] == "failed"
    assert os.listdir(str(elsewhere)) == ["other.txt"], "没有顺着旧链接写进去"
    assert ".ssh" in caplog.text and "OSError" in caplog.text and "PRIVATE KEY BODY" not in caplog.text


def test_dropping_links_walks_the_whole_tree_without_recursing(tmp_path):
    """拆链接走显式的栈，不递归：会话产物可以很深，递归到头是 RecursionError，调用方只兜得住
    「目录不删、告警」。"""
    import inspect
    assert inspect.getsource(zl._drop_links).count("_drop_links(") == 1, "除了定义那一行，函数体里不再调自己"
    deep, d = tmp_path / "deep", tmp_path / "deep"
    for i in range(80):
        d = d / ("d%d" % i)
    d.mkdir(parents=True)
    keep = _mk(os.path.join(str(d), "keep.txt"))
    real = tmp_path / "real"
    real.mkdir()
    (real / "k.txt").write_text("k", encoding="utf-8")
    if not _make_link(str(d / "link"), str(real)):
        pytest.skip("这台机器上建不了链接")
    if not _make_link(str(deep / "top_link"), str(real)):
        pytest.skip("这台机器上建不了链接")
    zl._drop_links(str(deep))
    assert not os.path.lexists(str(d / "link")) and not os.path.lexists(str(deep / "top_link"))
    assert os.path.isfile(keep) and (real / "k.txt").is_file()


@pytest.mark.skipif(os.name != "nt", reason="目录联接是 Windows 的")
def test_a_link_pointing_somewhere_else_is_dropped_by_the_check(tmp_path):
    """建完要核对指向：联接经 cmd 建，路径里带「%变量%」而那个变量有值时 cmd 先展开，
    建出来的指向别处——核对不过就当没建成。"""
    spelled = tmp_path / "%FC_U6_PROBE%"          # 名字就叫这个的目录（变量没值时 cmd 原样留它）
    other = tmp_path / "expanded-elsewhere"
    for d in (spelled, other):
        d.mkdir()
        (d / "keep.txt").write_text("k", encoding="utf-8")
    ok = str(tmp_path / "link_ok")
    assert zl._make_junction(ok, str(spelled)) is True and _same_dir(ok, str(spelled))
    zl._drop_link(ok)
    monkey = pytest.MonkeyPatch()
    try:
        monkey.setenv("FC_U6_PROBE", "expanded-elsewhere")
        dst = str(tmp_path / "link")
        assert zl._make_junction(dst, str(spelled)) is False      # 被展开到了别处：当没建成
        assert not os.path.lexists(dst)
    finally:
        monkey.undo()
    assert os.path.isfile(os.path.join(str(other), "keep.txt")) and os.path.isfile(
        os.path.join(str(spelled), "keep.txt"))


@pytest.mark.skipif(os.name != "nt", reason="目录联接是 Windows 的")
@pytest.mark.parametrize("name", ["a&c^d", "a b&c (d)^e"])       # 不带空格的元字符才是列表转义的盲区
def test_links_with_cmd_metacharacters_in_the_target(tmp_path, name):
    """联接经 cmd 的 mklink 建：目标路径带 cmd 元字符（& ^ 括号）时命令行不许被截断——
    列表转义只给带空格的参数加引号，不带空格的 & 会把命令截成两条。先证明这台机器上
    普通路径建得了联接，带元字符的路径上就必须也建得成、指得对（建不成不当作环境问题）。"""
    plain = tmp_path / "plain"
    plain.mkdir()
    probe = str(tmp_path / "probe")
    if not zl._make_junction(probe, str(plain)):
        pytest.skip("这台机器上建不了目录联接")
    zl._drop_link(probe)
    target = tmp_path / name
    target.mkdir()
    (target / "keep.txt").write_text("k", encoding="utf-8")
    dst = str(tmp_path / ("home dir" + name) / ".ssh")
    os.makedirs(os.path.dirname(dst))
    assert zl._make_junction(dst, str(target)) is True, "带元字符的路径上联接建不成：命令行被截断了"
    try:
        assert _same_dir(dst, str(target)) and os.path.isfile(os.path.join(dst, "keep.txt"))
    finally:
        zl._drop_link(dst)
    assert os.path.isfile(os.path.join(str(target), "keep.txt"))
    # 被截断的命令没在别处落下东西：这里只剩用例自己建的三样
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["plain", name, "home dir" + name])


def test_user_entry_failure_only_warns(sandbox, tmp_path, monkeypatch, caplog):
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)

    def broken(dst, src):
        raise PermissionError("locked by antivirus: " + NPM_TOKEN)
    monkeypatch.setattr(zl, "_entry_user_file", broken)
    monkeypatch.setattr(zl, "_entry_ssh_dir", broken)
    with caplog.at_level(logging.WARNING):
        info = zl.prepare_session("u4", str(sandbox.proj), ZHIPU)
    assert info["user_entries"] == {".gitconfig": "failed", ".npmrc": "failed", ".ssh": "failed"}
    assert os.path.isdir(info["home"]) and os.path.isfile(info["config_path"])    # 会话照常备齐
    assert "没有建全用户配置的入口" in caplog.text and ".gitconfig" in caplog.text and ".ssh" in caplog.text
    assert NPM_TOKEN not in caplog.text and SECRET not in caplog.text            # 异常文案里的令牌也不进日志
    assert "PermissionError" in caplog.text                                     # 只报类型与错误码


def test_no_entries_under_test_identity_and_override_wins(sandbox, tmp_path, monkeypatch):
    monkeypatch.delenv("FC_USER_HOME", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "nobody"))     # 测试身份：认出也不许碰
    assert zl.real_user_home() == ""
    info = zl.prepare_session("u5", str(sandbox.proj), ZHIPU)
    assert info["user_entries"] == {}
    assert os.listdir(info["home"]) == [".zcode"]                   # 只有 ZCode 自己的那一层
    # 不是测试身份：按 USERPROFILE 找用户目录；显式给的优先
    monkeypatch.delenv("FC_TEST_CHILD", raising=False)
    monkeypatch.setattr(zl._st, "FC_TEST_ISOLATED", False, raising=False)
    fake = tmp_path / "someone"
    fake.mkdir()
    monkeypatch.setenv("USERPROFILE", str(fake))
    assert os.path.normcase(zl.real_user_home()) == os.path.normcase(os.path.abspath(str(fake)))
    _use_fake_home(monkeypatch, tmp_path / "other")
    assert os.path.normcase(zl.real_user_home()) == os.path.normcase(
        os.path.abspath(str(tmp_path / "other")))


def test_remove_session_dir_unlinks_links_and_never_follows_them(sandbox, tmp_path, monkeypatch):
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    info = zl.prepare_session("u6", str(sandbox.proj), ZHIPU)
    sdir, home = info["session_dir"], info["home"]
    # 树的更深一层也放一个链接：删目录时一样只拆不进
    deeper_target = tmp_path / "deeper"
    deeper_target.mkdir()
    (deeper_target / "deep.txt").write_text("d", encoding="utf-8")
    deep_kind = _make_link(os.path.join(home, ".zcode", "link_to_deeper"), str(deeper_target))
    assert os.path.isfile(os.path.join(sdir, "provider_config.json"))
    assert zl.remove_session_dir("u6") is False and not os.path.lexists(sdir)
    assert os.path.isfile(os.path.join(str(real), ".gitconfig"))
    assert sorted(os.listdir(os.path.join(str(real), ".ssh"))) == [
        "config", "id_fake", "id_fake.pub", "known_hosts", "sub", "too_big.bin"]     # 真实目录分毫未动
    if deep_kind:
        assert os.path.isfile(os.path.join(str(deeper_target), "deep.txt"))
    assert zl.remove_session_dir("u6") is False                       # 已经没有了
    assert zl.remove_session_dir("a/b") is False                      # 会话号不合法：什么都不做
    assert zl.remove_session_dir("no-such") is False


def test_removing_a_session_dir_shuts_files_nothing_else(sandbox, tmp_path, monkeypatch):
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    info = zl.prepare_session("u7", str(sandbox.proj), ZHIPU)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("k", encoding="utf-8")
    zl.remove_session_dir("u7")
    assert os.path.isfile(os.path.join(str(outside), "keep.txt"))
    # 两处目录本身都还在：工具目录的数据目录（ZCode 的家在它里面）与数据目录
    assert os.path.isdir(sandbox.TOOL_DATA_DIR) and os.path.isdir(str(sandbox.DATA_DIR))
    assert os.path.isdir(os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "storage"))


def test_deleting_a_session_removes_its_zcode_dir(sandbox, tmp_path, monkeypatch):
    from src.harness import routes
    real = _fake_user_home(tmp_path)
    _use_fake_home(monkeypatch, real)
    info = zl.prepare_session("u8", str(sandbox.proj), ZHIPU)
    assert routes._delete_one("u8") is None                          # 不在内存的会话也删目录
    assert not os.path.lexists(info["session_dir"])
    assert os.path.isfile(os.path.join(str(real), ".gitconfig")) and os.path.isdir(os.path.join(str(real), ".ssh"))
    assert routes._delete_one("never-existed") is None               # 没有目录的会话照旧无碍


# ---------------------------------------------------------------- 随会话删除
# 一个会话在 ZCode 根下留两处：会话目录，和存储目录里按基座会话号归档的数据文件。
# 存储目录是工具级共享的，里面的条目按会话号点名清。

def _hold(path):
    """像刚退的进程那样占着一个文件：Python 的 open 不放开共享删除，删它就报占用。"""
    return open(path, "rb")


def _disabled(sandbox, name):
    d = sandbox.skills / (name + ".disabled")
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: %s\n---\n正文\n" % name, encoding="utf-8")
    return d


def test_removing_retries_while_a_file_is_still_held(sandbox, own_sleep):
    """进程树刚退时句柄还没放掉：第一遍删不掉不等于删不了，带退避重试到放开为止。"""
    info = zl.prepare_session("r1", str(sandbox.proj), ZHIPU)
    held = _hold(os.path.join(info["session_dir"], "provider_config.json"))
    waits = []

    def release(seconds):                     # 第一拍等待的时候占用放开
        waits.append(seconds)
        held.close()
    own_sleep(release)
    assert zl.remove_session_dir("r1") is False and not os.path.lexists(info["session_dir"])
    assert waits == [zl._REMOVE_FIRST_WAIT], "等了一拍就删干净了，不再等"


def test_removing_gives_up_after_the_budget_and_tells_the_caller(sandbox, monkeypatch, own_sleep,
                                                                  caplog):
    """一直被占着的：等到上界就停，留着、告警、告诉调用方——目录里有密钥与令牌的
    复制件，不能悄悄留下。日志只报路径与处数，不带内容。"""
    info = zl.prepare_session("r2", str(sandbox.proj), ZHIPU)
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.3)
    waits = []
    own_sleep(waits.append)
    held = _hold(os.path.join(info["session_dir"], "provider_config.json"))
    try:
        with caplog.at_level(logging.WARNING):
            left = zl.remove_session_dir("r2")
    finally:
        held.close()
    assert left is True and os.path.isfile(os.path.join(info["session_dir"], "provider_config.json"))
    # 退避 0.05、0.1、0.2，再等 0.4 就超出 0.3 的上界：一共等三拍
    assert waits == pytest.approx([zl._REMOVE_FIRST_WAIT, zl._REMOVE_FIRST_WAIT * 2,
                                   zl._REMOVE_FIRST_WAIT * 4])
    assert "没删干净" in caplog.text and info["session_dir"] in caplog.text
    assert SECRET not in caplog.text


def test_deleting_a_session_reports_what_zcode_could_not_remove(sandbox, monkeypatch):
    """删不干净要让人知道：会话照常删，没删干净的会话号交给调用方；占用放开后再删
    一次就干净了。"""
    from src.harness import routes
    info = zl.prepare_session("r3", str(sandbox.proj), ZHIPU)
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)         # 不等：这一条只看上报
    left = []
    with _hold(os.path.join(info["session_dir"], "provider_config.json")):
        assert routes._delete_one("r3", left) is None and left == ["r3"]
    left.clear()
    routes._delete_one("r3", left)
    assert left == [] and not os.path.lexists(info["session_dir"])


def test_the_delete_response_names_the_sessions_zcode_could_not_remove(sandbox, monkeypatch):
    """/api/harness/delete 的响应：有没删干净的单独带一项，好让界面提示；删干净了
    响应与从前一字不差。"""
    from flask import Flask
    from src.harness import routes
    info = zl.prepare_session("r4", str(sandbox.proj), ZHIPU)
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    app = Flask(__name__)
    app.register_blueprint(routes.harness_bp)
    c = app.test_client()
    with _hold(os.path.join(info["session_dir"], "provider_config.json")):
        assert c.post("/api/harness/delete", json={"sid": "r4"}).get_json() == {
            "ok": True, "zcode_left": ["r4"]}
    assert c.post("/api/harness/delete", json={"sid": "r4"}).get_json() == {"ok": True}
    assert not os.path.lexists(info["session_dir"])


def test_deleting_a_session_keeps_the_skill_sync_out_of_its_home(sandbox, monkeypatch):
    """删到一半没删干净（文件被占）：之后技能启停触发的全量同步不许把配置写回这个会话
    的 home，也不许把已经删掉的 home 建回来——那会留下一个只有配置的空壳。同一个
    会话号重新铺的时候登记撤销，技能配置回来。"""
    monkeypatch.setattr(sr, "_ZCODE_RETIRED_HOMES", set())
    _disabled(sandbox, "foo")
    info = zl.prepare_session("d1", str(sandbox.proj), ZHIPU)
    sdir, home = info["session_dir"], info["home"]
    cfg = os.path.join(home, ".zcode", "cli", "config.json")
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    with _hold(os.path.join(sdir, "provider_config.json")):
        assert zl.remove_session_dir("d1") is True          # 没删干净
    assert os.path.isdir(sdir)
    home_was, cfg_was = os.path.isdir(home), os.path.exists(cfg)
    body_was = _read(cfg) if cfg_was else None
    _disabled(sandbox, "bar")                               # 这下有该写进去了
    sr.sync_zcode_session_homes()                           # 技能启停触发的全量同步
    assert os.path.isdir(home) == home_was and os.path.exists(cfg) == cfg_was, "不许写回去、不许建回来"
    assert not cfg_was or _read(cfg) == body_was
    assert sr.sync_zcode_user_config(home) is None
    again = zl.prepare_session("d1", str(sandbox.proj), ZHIPU)
    assert again["skills_synced"] is True and os.path.isfile(cfg)
    assert sr.sync_zcode_user_config(home) == []


def test_a_clean_removal_releases_the_home_from_the_retired_list(sandbox, monkeypatch):
    """删干净了就把登记撤掉：长跑的后端进程里删过很多会话，清单不许越积越多。上次没删
    干净的残留被手动删掉之后，再调一次删除也撤。"""
    monkeypatch.setattr(sr, "_ZCODE_RETIRED_HOMES", set())
    info = zl.prepare_session("c1", str(sandbox.proj), ZHIPU)
    assert zl.remove_session_dir("c1") is False
    assert sr._ZCODE_RETIRED_HOMES == set()
    sr.retire_zcode_home(info["home"])                 # 假装上次没删干净，残留后来被手动删了
    assert zl.remove_session_dir("c1") is False and sr._ZCODE_RETIRED_HOMES == set()


BASE = "sess_192141da-e750-4c2b-852d-bfca75b30c0f"
CHILD = "sess_subagent_agent_a66ba380-0dc7-4367-8f1e-165e6a6a2cbd"
OTHER = "sess_0e1c4b0e-1111-4222-8333-444455556666"
STRANGER = "sess_subagent_agent_9999aaaa-0000-1111-2222-333344445555"


def _cli(sandbox):
    return os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "storage", "cli")


def _mkfile(path, body="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return path


def _session_data(sandbox, base, child=None, meta=True):
    """ZCode 给一个会话落在存储目录里的东西，位置同它自己的 session-data-files：四个
    目录下各一个以会话号命名的子目录、两份模型调用轨迹，再加一个子代理的输出目录。"""
    cli = _cli(sandbox)
    out = [_mkfile(os.path.join(cli, d, base, "f.txt")) for d in ("artifacts", "exec", "sessions")]
    out += [_mkfile(os.path.join(cli, d, "model-io-%s.jsonl" % base)) for d in ("debug", "rollout")]
    agent_dir = os.path.join(cli, "agents", base, "agent_" + CHILD[len("sess_subagent_agent_"):])
    out.append(_mkfile(os.path.join(agent_dir, "output.txt"), "子代理的输出"))
    if child:
        if meta:
            _mkfile(os.path.join(agent_dir, "metadata.json"), json.dumps({
                "agentId": os.path.basename(agent_dir), "childSessionId": child,
                "parentSessionId": base, "status": "completed"}))
        out += [_mkfile(os.path.join(cli, "artifacts", child, "a.txt")),
                _mkfile(os.path.join(cli, "rollout", "model-io-%s.jsonl" % child))]
    return out


def test_removing_a_session_clears_what_zcode_kept_under_its_base_session_ids(sandbox):
    """ZCode 把一个会话的子代理输出、产物、执行记录、模型调用轨迹按基座会话号归档在
    工具级共享的存储目录里，不随会话目录删：删会话时点名清，子代理的子会话号也算它。
    别的会话的、工具级共享的一个不动；不给基座会话号时存储目录根本不碰。"""
    zl.prepare_session("w1", str(sandbox.proj), ZHIPU)
    mine = _session_data(sandbox, BASE, CHILD)
    theirs = _session_data(sandbox, OTHER, STRANGER)
    cli = _cli(sandbox)
    shared = [_mkfile(os.path.join(cli, "plugins", "cache", "official", "a", "SKILL.md")),
              _mkfile(os.path.join(os.path.dirname(cli), "v2", "agents-state.json")),
              _mkfile(os.path.join(cli, "agents", "user-profile.md"))]
    assert zl.remove_session_dir("w1") is False, "只删会话目录：存储目录里的不动"
    assert all(os.path.isfile(p) for p in mine + theirs + shared)
    assert zl.remove_session_dir("w1", [BASE]) is False
    assert not any(os.path.exists(p) for p in mine), "这个会话（含它的子代理）的清光了"
    assert all(os.path.isfile(p) for p in theirs + shared), "别会话的、共享的分毫未动"
    assert not os.path.exists(os.path.join(cli, "agents", BASE)), "空掉的父目录也不留"


def test_removing_a_session_reaches_only_the_tool_data_dir(sandbox):
    """删会话动的两处（会话目录、存储目录里按基座会话号归档的条目）都在工具目录的家之下；
    工具级的两层目录留着，数据目录里没有东西可删、也不去建。"""
    info = zl.prepare_session("w9", str(sandbox.proj), ZHIPU)
    mine = _session_data(sandbox, BASE, CHILD)
    assert all(_under(p, os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "storage")) for p in mine)
    assert zl.remove_session_dir("w9", [BASE]) is False
    assert not any(os.path.exists(p) for p in mine) and not os.path.lexists(info["session_dir"])
    root = os.path.join(sandbox.TOOL_DATA_DIR, "zcode")
    assert os.path.isdir(os.path.join(root, "data")) and os.path.isdir(os.path.join(root, "storage"))
    assert os.listdir(sandbox.DATA_DIR) == []


def test_where_a_subagent_session_id_is_taken_from(sandbox):
    """子会话号有两个来源：输出目录名（ZCode 的子会话号就是 sess_subagent_ 加 agentId）
    与目录里 metadata.json 的 childSessionId。没有 metadata.json、或者它记的父会话
    对不上的，只认按目录名推出来的那个；metadata 里冒出来的别的会话号不认。"""
    cli = _cli(sandbox)
    zl.prepare_session("w5", str(sandbox.proj), ZHIPU)
    by_dir = _session_data(sandbox, BASE, CHILD, meta=False)      # 没有 metadata.json
    forged = "sess_subagent_agent_bbbbcccc-0000-1111-2222-333344445555"
    other = [_mkfile(os.path.join(cli, "agents", OTHER,
                                  "agent_bbbbcccc-0000-1111-2222-333344445555", "metadata.json"),
                     json.dumps({"childSessionId": STRANGER, "parentSessionId": BASE,
                                 "status": "running"})),
             _mkfile(os.path.join(cli, "sessions", forged, "f.txt"))]
    stranger = [_mkfile(os.path.join(cli, "rollout", "model-io-%s.jsonl" % STRANGER))]
    assert zl.remove_session_dir("w5", [BASE, OTHER]) is False
    assert not any(os.path.exists(p) for p in by_dir), "按目录名推出的子会话号算它的"
    assert os.path.isfile(stranger[0]), "metadata 里冒出来的别的会话号不动"
    assert not os.path.exists(other[1]), "按目录名推出来的那个照样清"


def test_deleting_a_session_clears_every_base_session_id_it_ever_used(sandbox, monkeypatch):
    """换代过的会话：当前那个基座会话号与血统链里的历代都算它。会话不在内存时取
    元数据里的。"""
    from src.harness import routes
    old = "sess_5b0d6e0f-0000-4111-8222-333344445555"
    zl.prepare_session("w6", str(sandbox.proj), ZHIPU)
    current = _session_data(sandbox, BASE)
    lineage = _session_data(sandbox, old)
    monkeypatch.setitem(routes._meta, "w6", {"sid": "w6", "session_id": BASE, "lineage": [old]})
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    routes._meta_tombstones.add("w6")
    assert routes._delete_one("w6") is None
    assert not any(os.path.exists(p) for p in current + lineage)


def test_only_well_formed_base_session_ids_are_used_as_path_segments(sandbox, tmp_path):
    """基座会话号是从会话元数据里来的：不能当单独一段路径的（带分隔符、带空格、不是
    字符串）不拿它拼路径。"""
    zl.prepare_session("w7", str(sandbox.proj), ZHIPU)
    bad = ["../outside", "a/b", "a\\b", "", None, 123, "sess_x y", "sess_x;y"]
    assert zl._owned_session_ids(os.path.join(_cli(sandbox), "no-such"), ["sess_ok-1"] + bad) == [
        "sess_ok-1"]
    outside = tmp_path / "storage" / "outside"            # ../outside 相对 agents 目录落在这里
    outside.mkdir(parents=True)
    (outside / "keep.txt").write_text("k", encoding="utf-8")
    assert zl.remove_session_dir("w7", bad) is False and (outside / "keep.txt").is_file()


def test_a_leftover_in_the_storage_counts_as_not_removed(sandbox, monkeypatch):
    """存储目录里没删掉的条目也算没删干净：调用方照样知道。"""
    info = zl.prepare_session("r5", str(sandbox.proj), ZHIPU)
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    p = _mkfile(os.path.join(_cli(sandbox), "rollout", "model-io-%s.jsonl" % BASE))
    with _hold(p):
        assert zl.remove_session_dir("r5", [BASE]) is True
    assert not os.path.lexists(info["session_dir"]) and os.path.isfile(p)


@pytest.mark.skipif(os.name != "nt", reason="目录联接是 Windows 的")
def test_a_linked_entry_in_the_storage_is_only_unlinked(sandbox, tmp_path):
    """存储目录里的条目被换成了链接（会话产物里 AI 建的、指向别处的）：只拆链接本身。"""
    real = tmp_path / "real"
    real.mkdir()
    (real / "keep.txt").write_text("k", encoding="utf-8")
    artifacts = os.path.join(_cli(sandbox), "artifacts", BASE)
    os.makedirs(os.path.dirname(artifacts))
    if not _make_link(artifacts, str(real)):
        pytest.skip("这台机器上建不了链接")
    zl.prepare_session("w8", str(sandbox.proj), ZHIPU)
    assert zl.remove_session_dir("w8", [BASE]) is False
    assert not os.path.lexists(artifacts) and (real / "keep.txt").is_file()


def _readonly_tree(root):
    """一棵里面带只读文件的目录（AI 在私有 home 里建过 git 仓库，对象文件就是只读的）。返回那个只读文件。"""
    import stat
    ro = _mk(os.path.join(str(root), "objects", "a1", "ro.bin"))
    os.chmod(ro, stat.S_IREAD)
    return ro


@pytest.mark.skipif(os.name != "nt", reason="只有 Windows 删只读文件才报拒绝访问")
def test_a_readonly_file_is_removed_at_once_instead_of_waiting_out_the_budget(sandbox, tmp_path, own_sleep):
    """树里有只读文件：清掉只读位当场删，不进重试——不清位的话每遍都同样失败，白等满一份预算。
    带对照：同一棵树交给不清位的标准库清树就是删不掉，证明样本确实是只读的。"""
    import shutil
    import stat

    def _no_waiting(seconds):
        pytest.fail("只读文件不该进重试，却等了 %s 秒" % seconds)
    twin = tmp_path / "twin"
    twin.mkdir()
    ro_twin = _readonly_tree(twin)
    failed = []
    shutil.rmtree(str(twin), onexc=lambda fn, p, exc: failed.append(p))
    assert ro_twin in failed and os.path.isfile(ro_twin) and os.path.isdir(str(twin)), \
        "对照：不清只读位就是删不掉——那个文件删不掉，它上面几级目录跟着非空、也删不掉"
    assert failed[0] == ro_twin and failed[-1] == str(twin)
    os.chmod(ro_twin, stat.S_IWRITE)
    tree = tmp_path / "tree"
    tree.mkdir()
    ro = _readonly_tree(tree)
    try:
        own_sleep(_no_waiting)
        assert zl._remove_tree_retry(str(tree), zl._st.REPLACE_WAIT) == []
        assert not os.path.lexists(str(tree))
        # 单个只读文件（存储目录里的条目有的就是一个文件）同样当场删
        one = tmp_path / "one.jsonl"
        one.write_text("x", encoding="utf-8")
        os.chmod(str(one), stat.S_IREAD)
        assert zl._remove_all_retry([str(one)], zl._st.REPLACE_WAIT) == [] and not os.path.lexists(str(one))
    finally:
        for p in (ro, ro_twin):
            if os.path.lexists(p):
                os.chmod(p, stat.S_IWRITE)


def test_the_storage_entries_share_one_retry_budget(sandbox, monkeypatch, own_sleep):
    """存储目录里两个条目都被占着：共用一份预算，每一遍先把整批各删一遍再等。逐条目各给
    一份的话，排在后面的每个条目都要陪着再等满一份。按拍数量：上界 0.3 秒时退避是 0.05、
    0.1、0.2 三拍——两个条目各给一份就是六拍。"""
    info = zl.prepare_session("b1", str(sandbox.proj), ZHIPU)
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.3)
    a = _mkfile(os.path.join(_cli(sandbox), "artifacts", BASE, "a.txt"))
    b = _mkfile(os.path.join(_cli(sandbox), "exec", BASE, "e.txt"))
    waits = []
    own_sleep(waits.append)
    with _hold(a), _hold(b):
        assert zl.remove_session_dir("b1", [BASE]) is True
    assert len(waits) == 3, waits
    assert not os.path.lexists(info["session_dir"]) and os.path.isfile(a) and os.path.isfile(b)
    # 一个先放开：下一遍它就删掉，预算只剩给还占着的那个继续等
    waits.clear()
    c = _mkfile(os.path.join(_cli(sandbox), "artifacts", BASE, "c.txt"))
    held_c, calls = _hold(c), []

    def _release_on_wait(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            held_c.close()
    own_sleep(_release_on_wait)
    with _hold(a):
        assert zl.remove_session_dir("b1", [BASE]) is True
    assert not os.path.lexists(c) and calls == [] and len(waits) == 3


def test_a_tree_whose_file_is_released_is_deleted_whole_on_the_retry(sandbox, tmp_path, own_sleep):
    """第一遍删到一半（深处一个文件被占着，它上面的目录都成了非空的空壳）：等到占用放开之后删的是
    整棵树，空掉的各级目录一个不留。"""
    tree = tmp_path / "half"
    _mk(os.path.join(str(tree), "top.txt"))
    held = _hold(_mk(os.path.join(str(tree), "a", "b", "held.txt")))
    waits = []

    def _release_on_wait(seconds):            # 第一拍等待的时候占用放开
        waits.append(seconds)
        held.close()
    own_sleep(_release_on_wait)
    try:
        assert zl._remove_tree_retry(str(tree), zl._st.REPLACE_WAIT) == []
    finally:
        held.close()
    assert waits == [zl._REMOVE_FIRST_WAIT] and not os.path.lexists(str(tree)), "等了一拍，整棵树没了"


# ---------------------------------------------------------------- 删不干净的补扫
# 没删干净的会话记在待清清单里，下一次启动补扫；清单之外认得出的残骸（没有会话库的会话目录）一并清。

SIDE = "sess_side_5c1d2e3f-0000-4111-8222-333344445555"
WF_CHILD = "sess_workflow_5c1d2e3f-0000-4111-8222-333344446666"
NESTED = "sess_workflow_5c1d2e3f-0000-4111-8222-333344447777"
LINKED = "sess_linked_5c1d2e3f-0000-4111-8222-333344448888"
FORK = "sess_fork_5c1d2e3f-0000-4111-8222-333344449999"


def _pending_file():
    return os.path.join(zl.tool_root(), zl._REMOVE_PENDING)


def test_a_session_that_could_not_be_removed_is_recorded_and_swept_on_the_next_boot(sandbox, monkeypatch):
    """删会话时文件被占着没删干净：记进待清清单（动工之前就记——删到一半进程没了也找得回）；
    下一次启动补扫照清单把它删干净、销号。删干净的会话不留条目。"""
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    info = zl.prepare_session("s1", str(sandbox.proj), ZHIPU)
    data = _session_data(sandbox, BASE, CHILD)
    seen = {}
    real_tree, real_data = zl._remove_session_tree, zl._remove_session_data

    def _peek_tree(sdir, budget):
        seen.update(_read(_pending_file()))       # 开始删的那一刻清单里已经记下了
        return real_tree(sdir, budget)

    def _peek_data(ids, budget):
        seen["during"] = list(_read(_pending_file()))
        return real_data(ids, budget)
    monkeypatch.setattr(zl, "_remove_session_tree", _peek_tree)
    monkeypatch.setattr(zl, "_remove_session_data", _peek_data)
    with _hold(os.path.join(info["session_dir"], "provider_config.json")), \
            _hold(os.path.join(_cli(sandbox), "artifacts", BASE, "f.txt")):
        assert zl.remove_session_dir("s1", [BASE]) is True
    assert seen["s1"]["ids"] == [BASE] and seen["during"] == ["s1"], "动工之前就记下了"
    rec = _read(_pending_file())["s1"]
    assert rec["ids"] == [BASE], "没删掉的两处都在清单里"
    assert os.path.join(info["session_dir"], "provider_config.json") in rec["left"]
    assert os.path.join(_cli(sandbox), "artifacts", BASE, "f.txt") in rec["left"]
    assert zl.sweep_pending() == {"cleaned": ["s1"], "left": []}, "占用放开后补扫：删干净"
    assert not os.path.lexists(info["session_dir"]) and not any(os.path.exists(p) for p in data)
    assert _read(_pending_file()) == {}, "删干净了销号"
    zl.prepare_session("s2", str(sandbox.proj), ZHIPU)
    assert zl.remove_session_dir("s2", [BASE]) is False and _read(_pending_file()) == {}, "删干净的不留条目"


def test_the_sweep_retries_with_the_ids_the_list_remembered(sandbox, monkeypatch):
    """补扫照清单里记的会话号去清存储目录里的条目——那时会话库已经删了，附属会话号没处再查。"""
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    zl.prepare_session("s3", str(sandbox.proj), ZHIPU)
    _session_data(sandbox, WF_CHILD)
    stuck = os.path.join(_cli(sandbox), "exec", WF_CHILD, "f.txt")
    held = _hold(stuck)
    try:
        with _hold(os.path.join(zl.session_dir("s3"), "provider_config.json")):
            assert zl.remove_session_dir("s3", [BASE, WF_CHILD]) is True
    finally:
        held.close()
    assert os.path.isdir(zl.session_dir("s3")) and os.path.isfile(stuck), "会话目录、被占的那个条目都留着"
    assert _read(_pending_file())["s3"]["ids"] == [BASE, WF_CHILD]
    assert zl.sweep_pending() == {"cleaned": ["s3"], "left": []}
    assert not os.path.lexists(zl.session_dir("s3")) and not os.path.exists(stuck)


def test_leftovers_without_a_database_are_swept_but_ones_that_can_still_be_found_again_are_kept(
        sandbox, tmp_path, monkeypatch):
    """清单之外的残骸：会话目录里没有会话库、档案与内存里都没有这个会话号、而且是这个进程装进来之前
    就留下的——没有库就找不回任何历史，里面只剩密钥与令牌的复制件。还有库的（找回功能的对象）、
    还在档案里的、这个进程装进来之后才建的、是个链接的（目录联接也算），一概不碰；别处的东西更不碰。"""
    import time as _time
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    root = os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "sessions")
    stale_at = zl._LOADED_AT - 3600

    def _dir(name, db=False, when=stale_at):
        d = os.path.join(root, name)
        os.makedirs(os.path.join(d, "home"), exist_ok=True)
        _mk(os.path.join(d, "home", ".npmrc"))
        if db:
            _mk(os.path.join(d, zl._DB_FILE))
        os.utime(d, (when, when))
        return d
    gone = _dir("stale0001")
    has_db = _dir("stale0002", db=True)
    in_meta = _dir("stale0003")
    fresh = _dir("stale0004", when=zl._LOADED_AT + 3600)
    real = tmp_path / "real"
    real.mkdir()
    keep = _mk(os.path.join(str(real), "keep.txt"))
    os.utime(str(real), (stale_at, stale_at))        # 残骸判定顺着链接看的是它指向的目录的时刻
    linked = _make_link(os.path.join(root, "stale0005"), str(real)) and os.path.join(root, "stale0005")
    outside = _mkfile(os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "keep.txt"))
    assert zl.sweep_pending({"stale0003"}) == {"cleaned": ["stale0001"], "left": []}
    assert not os.path.lexists(gone)
    assert all(os.path.isdir(d) for d in (has_db, in_meta, fresh)) and os.path.isfile(outside)
    if linked:
        assert os.path.lexists(linked) and os.path.isfile(keep), \
            "链接不进、不拆（目录联接也算链接：%s）" % zl._link_kind(linked)
    assert _read(_pending_file()) == {}, "残骸删干净了，清单里不留它"
    # 残骸也删不干净的（被占着）：从此进清单，下次启动再试
    d = _dir("stale0006")
    with _hold(os.path.join(d, "home", ".npmrc")):
        assert zl.sweep_pending({"stale0002", "stale0003", "stale0004"}) == {"cleaned": [], "left": ["stale0006"]}
    assert set(_read(_pending_file())) == {"stale0006"}


def test_the_sweep_hands_out_one_shared_budget(sandbox, monkeypatch):
    """一次补扫共用一份总预算：排在前头的没删干净，不至于让后头的再各等一份满额（每条自己的
    上界是 5 秒，总预算只有 0.3 秒）。"""
    import time as _time
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    info = [zl.prepare_session(s, str(sandbox.proj), ZHIPU) for s in ("q1", "q2")]
    holds = [_hold(os.path.join(i["session_dir"], "provider_config.json")) for i in info]
    try:
        assert zl.remove_session_dir("q1") is True and zl.remove_session_dir("q2") is True, "都记进清单"
        monkeypatch.setattr(zl._st, "REPLACE_WAIT", 5.0)
        started = _time.monotonic()
        assert zl.sweep_pending(total_wait=0.3) == {"cleaned": [], "left": ["q1", "q2"]}
        assert _time.monotonic() - started < 2.5, "两条加起来没有各等 5 秒"
        assert set(_read(_pending_file())) == {"q1", "q2"}
    finally:
        for h in holds:
            h.close()


def test_a_corrupted_pending_list_is_treated_as_empty_and_written_over(sandbox, monkeypatch):
    """待清清单读不了、写坏了、长得不对：当空的，不抛——它挂在启动路径上。条目不是对象的丢掉，
    条目里的字段长得不对的也兜得住；下一次记的时候直接盖掉旧的。"""
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    for text in ("{这不是清单", "[1, 2, 3]", '"就是一个字符串"', ""):
        _mkfile(_pending_file(), text)
        assert zl.sweep_pending() == {"cleaned": [], "left": []}, "读不出来当没有：%r" % text
    _mkfile(_pending_file(), '{"s9": "不是对象", "s8": {"ids": "不是清单", "left": 7}}')
    assert zl.sweep_pending() == {"cleaned": ["s8"], "left": []}, "字段长得不对也兜得住：目录不在，销号"
    assert _read(_pending_file()) == {}, "不是对象的条目丢了，不对的条目销了"
    info = zl.prepare_session("s7", str(sandbox.proj), ZHIPU)
    _mkfile(_pending_file(), "[1, 2, 3]")
    with _hold(os.path.join(info["session_dir"], "provider_config.json")):
        assert zl.remove_session_dir("s7", [BASE]) is True
    assert set(_read(_pending_file())) == {"s7"}, "坏文件被盖掉：清单里只有刚记下的"


def test_the_boot_hook_is_registered_and_only_runs_in_the_worker(sandbox, tmp_path, monkeypatch):
    """补扫挂在启动后置钩子上；门在函数里自己判——不是 worker 进程（也不是单进程排障形态）就不跑。
    档案里有的会话号算还活着，补扫不碰它的目录。"""
    from src.core import registry
    from src.harness import routes
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    root = os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "sessions")
    for name in ("stale0001", "stale0003"):
        d = os.path.join(root, name)
        os.makedirs(os.path.join(d, "home"))
        _mk(os.path.join(d, "home", ".npmrc"))
        at = zl._LOADED_AT - 3600
        os.utime(d, (at, at))
    monkeypatch.setitem(routes._meta, "stale0003", {"sid": "stale0003"})
    assert routes._zcode_sweep() == {"cleaned": ["stale0001"], "left": []}
    assert os.path.isdir(os.path.join(root, "stale0003")) and not os.path.lexists(os.path.join(root, "stale0001"))
    assert [n for n, _f, _d in registry.boot_hooks() if n == "zcode-sweep"] == ["zcode-sweep"]
    for name in ("CLAUDE_WORKER_PORT", "CLAUDE_INLINE", "FC_APP_BOOT"):
        monkeypatch.delenv(name, raising=False)
    called = []
    monkeypatch.setattr(routes, "_zcode_sweep", lambda: called.append("ran") or {"cleaned": [], "left": []})
    routes._zcode_sweep_boot()
    assert called == [], "不是 worker：门是关的"
    monkeypatch.setenv("CLAUDE_INLINE", "1")
    routes._zcode_sweep_boot()
    assert called == [], "单进程排障形态还要 FC_APP_BOOT=1"
    monkeypatch.setenv("FC_APP_BOOT", "1")
    routes._zcode_sweep_boot()
    assert called == ["ran"]
    monkeypatch.setenv("CLAUDE_WORKER_PORT", "9")
    routes._zcode_sweep_boot()
    assert called == ["ran", "ran"]


@pytest.mark.skipif(os.name != "nt", reason="跨进程的锁只有 Windows 有")
def test_a_session_dir_whose_home_cannot_be_retired_is_left_for_the_next_boot(sandbox, monkeypatch):
    """删会话之前要在技能同步那儿登记「不再往这个 home 里写」，登记不上——主进程的同步正持着
    跨进程的锁、或者磁盘标记写不上——会话目录就不删：这会儿删，同步会把配置写回来，留下带着
    令牌复制件的半截目录。存储目录里的条目与 home 无关，照删；目录记进待清清单，补扫时登记
    得上就删干净。锁与标记都是真的，不打桩。"""
    from src.harness import skills_repo as sr
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    monkeypatch.setattr(sr, "_XLOCK_WAIT_RETIRE", 0.2)
    info = zl.prepare_session("r1", str(sandbox.proj), ZHIPU)
    data = _session_data(sandbox, BASE)
    held = sr._xlock(os.path.join(sr._zcode_sessions_dir(), sr._ZCODE_SYNC_LOCK), 0.5)
    assert held is not None and held >= 0, "对照：锁在手里"
    try:
        assert zl.remove_session_dir("r1", [BASE]) is True
    finally:
        sr._xunlock(held)
    assert os.path.isdir(info["session_dir"]), "锁等不到：会话目录没动"
    assert not any(os.path.exists(p) for p in data), "存储条目与 home 无关，照删"
    rec = _read(_pending_file())["r1"]
    assert rec["ids"] == [BASE] and info["session_dir"] in rec["left"], "记进待清清单"
    # 标记写不上：标记的位置被一个目录占着
    info2 = zl.prepare_session("r2", str(sandbox.proj), ZHIPU)
    mark = sr._retire_mark(info2["home"])
    os.makedirs(mark)
    try:
        assert zl.remove_session_dir("r2", [BASE]) is True
    finally:
        os.rmdir(mark)
    assert os.path.isdir(info2["session_dir"]) and set(_read(_pending_file())) == {"r1", "r2"}
    # 锁放开了、标记的位置腾出来了：补扫登记得上，删干净、销号
    assert zl.sweep_pending() == {"cleaned": ["r1", "r2"], "left": []}
    assert not os.path.lexists(info["session_dir"]) and not os.path.lexists(info2["session_dir"])
    assert _read(_pending_file()) == {}


def test_the_sweep_spares_a_pending_session_that_is_alive_in_the_registry(sandbox, monkeypatch):
    """待清清单里的会话、档案里还有它：不是待删的——补扫不动它的目录（会话库、它里面新写的东西分毫
    不动），清单里销号，撤销「正在删」的登记（登记留着，技能同步会一直跳过这个活会话的 home）。
    对照：同样删不干净、但不在档案里的（用户删了、库被占着没删掉），照删。"""
    from src.harness import routes
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    kept = {}
    for sid in ("p1", "p2"):
        info = zl.prepare_session(sid, str(sandbox.proj), ZHIPU)
        db = _mkfile(os.path.join(info["session_dir"], "db.sqlite"))        # 占位的会话库
        left, held = [], _hold(db)
        try:
            assert routes._delete_one(sid, left) is None
        finally:
            held.close()
        assert left == [sid] and os.path.isfile(db), "删不干净：库被占着留在了盘上，记进待清清单"
        assert sr._is_retired(info["home"]), "对照：删的时候登记过「正在删」"
        kept[sid] = (info, db)
    assert set(zl.pending_sessions()) == {"p1", "p2"}
    info, db = kept["p1"]
    monkeypatch.setitem(routes._meta, "p1", {"sid": "p1", "session_id": BASE})    # 它回到了档案里（找回过）
    wrote = _mk(os.path.join(info["session_dir"], "after-recover.txt"))            # 找回之后里面新写的东西
    assert zl.sweep_pending({"p1"}) == {"cleaned": ["p2"], "left": []}
    assert os.path.isfile(db) and os.path.isfile(wrote), "档案里有的：目录没动"
    assert not os.path.lexists(zl.session_dir("p2")), "对照：不在档案里的照删"
    assert zl.pending_sessions() == [], "销号"
    assert not sr._is_retired(info["home"]), "撤销「正在删」的登记"


def _empty_store(sandbox, sid, when):
    """一个建出来了却一行会话行都没有的会话库（基座建会话时只发会话号，第一条消息到了才落行）。
    目录里另有私有 home 的一个文件；目录的时刻拨到 when。"""
    import sqlite3
    from tests.helpers import zcode_testdb as tdb
    d = zl.session_dir(sid)
    _mk(os.path.join(d, "home", ".npmrc"))
    con = sqlite3.connect(os.path.join(d, "db.sqlite"))
    con.executescript(tdb.SCHEMA)
    con.commit()
    con.close()
    os.utime(d, (when, when))
    return d


def test_a_directory_whose_store_has_no_session_row_is_swept_like_a_leftover(sandbox, monkeypatch):
    """会话目录里有库、库里却一条会话行都没有（建了会话、还没发消息进程或后端就没了）：找不回任何
    东西，不在档案里、早于本进程的，补扫照残骸清。判据由调用方传（zcode_store.store_is_virgin）：
    没给判据的、库读不出来说不清的、库里有会话行的，都还是不碰。"""
    from src.harness import routes
    from src.harness import zcode_store as zs
    from tests.helpers import zcode_testdb as tdb
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    stale_at = zl._LOADED_AT - 3600
    virgin = _empty_store(sandbox, "w0001", stale_at)
    tdb.make_db(sandbox.TOOL_DATA_DIR, sid="w0002", session_id=BASE,
                msgs=tdb.dialog(tdb.T0, ["正经问过的会话一", "正经问过的会话二"]))
    os.utime(zl.session_dir("w0002"), (stale_at, stale_at))
    broken = _mkfile(os.path.join(zl.session_dir("w0003"), "db.sqlite"), "这不是一个库")
    os.utime(zl.session_dir("w0003"), (stale_at, stale_at))
    assert zs.store_is_virgin("w0001") is True and zs.store_is_virgin("w0002") is False
    assert zs.store_is_virgin("w0003") is None and zs.store_is_virgin("w0004") is None, "读不出来、没有库：说不清"
    assert zl.sweep_pending() == {"cleaned": [], "left": []}, "没给判据：有库的一概不碰（从前的做法）"
    assert zl.sweep_pending(virgin=zs.store_is_virgin) == {"cleaned": ["w0001"], "left": []}
    assert not os.path.lexists(virgin) and os.path.isfile(os.path.join(zl.session_dir("w0002"), "db.sqlite"))
    assert os.path.isfile(broken), "读不出来的库说不清：不碰"
    # 后端补扫时把判据传进去
    again = _empty_store(sandbox, "w0005", stale_at)
    assert routes._zcode_sweep() == {"cleaned": ["w0005"], "left": []} and not os.path.lexists(again)


# ---------------------------------------------------------------- 附属会话随删

def _db_with_attached(sandbox):
    """给会话 v1 手搭一个会话库：它名下挂着侧边问答、工作流子会话（下面还有一层）、经链接表挂上的
    一个会话，外加一个 fork（parent_id 也指向它，但不算它的）。"""
    import sqlite3
    from tests.helpers import zcode_testdb as tdb
    zl.prepare_session("v1", str(sandbox.proj), ZHIPU)
    p = tdb.make_db(sandbox.TOOL_DATA_DIR, sid="v1", session_id=BASE, msgs=tdb.dialog(
        tdb.T0, ["带附属会话的问"]), extra_sessions=[
            {"id": SIDE, "parent_id": BASE, "task_type": "selection_side_chat", "title": "侧边问答"},
            {"id": WF_CHILD, "parent_id": BASE, "task_type": "workflow_child", "title": "工作流子会话"},
            {"id": NESTED, "parent_id": WF_CHILD, "task_type": "nested_workflow_child", "title": "再往下一层"},
            {"id": LINKED, "parent_id": None, "task_type": "interactive", "title": "工作流挂上来的"},
            {"id": FORK, "parent_id": BASE, "task_type": "interactive", "title": "从它 fork 出来的"}])
    con = sqlite3.connect(p)
    con.execute("create table session_task_link (id text primary key, parent_session_id text, "
                "child_session_id text, role text, depth integer, path text)")
    con.execute("insert into session_task_link values ('l1', ?, ?, 'child', 1, '/0')", (BASE, LINKED))
    con.commit()
    con.close()
    return p


def test_deleting_a_session_also_clears_the_data_of_its_attached_sessions(sandbox, monkeypatch):
    """附属会话（侧边问答、工作流子会话、子代理子会话）的数据按它们自己的会话号放在存储目录里，
    父子关系只在会话库里：删会话之前先从库里读齐它们名下的会话号，再点名清——会话目录一删库就
    没了。fork 出来的会话 parent_id 也指向它，但那是用户可见的独立任务，不跟着走；别的会话的
    数据分毫不动。"""
    from src.harness import routes
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    _db_with_attached(sandbox)
    mine = [p for one in (BASE, SIDE, WF_CHILD, NESTED, LINKED) for p in _session_data(sandbox, one)]
    theirs = _session_data(sandbox, FORK) + _session_data(sandbox, OTHER, STRANGER)
    monkeypatch.setitem(routes._meta, "v1", {"sid": "v1", "session_id": BASE})
    routes._meta_tombstones.add("v1")
    assert routes._delete_one("v1") is None
    assert [p for p in mine if os.path.exists(p)] == [], "它与它名下附属会话的都清了"
    assert all(os.path.isfile(p) for p in theirs), "fork 出来的那个、别的会话的不动"
    assert _read(_pending_file()) == {}


def test_a_broken_or_missing_database_deletes_only_what_the_registry_knew(sandbox, monkeypatch):
    """会话库读不出来、或者没有会话表 / 类型列（分不出 fork 与附属）：不往下展开，只清档案里
    记着的会话号；读附属会话时出了任何错也一样，删除照做。"""
    from src.harness import routes
    from src.harness import zcode_store as zs
    monkeypatch.setattr(zl._st, "REPLACE_WAIT", 0.0)
    zl.prepare_session("v2", str(sandbox.proj), ZHIPU)
    side_data = _session_data(sandbox, SIDE)
    base_data = _session_data(sandbox, BASE)
    monkeypatch.setitem(routes._meta, "v2", {"sid": "v2", "session_id": BASE})
    assert zs.owned_session_ids("v2", [BASE, "../bad", None, 7]) == [BASE], "没有库：只认合规的根"
    routes._delete_one("v2")
    assert not any(os.path.exists(p) for p in base_data) and all(os.path.isfile(p) for p in side_data)
    _mkfile(os.path.join(zl.session_dir("v3"), "db.sqlite"), "not a database")
    monkeypatch.setitem(routes._meta, "v3", {"sid": "v3", "session_id": BASE})
    _session_data(sandbox, BASE)
    assert zs.owned_session_ids("v3", [BASE]) == [BASE]
    routes._delete_one("v3")
    assert not os.path.exists(base_data[0])

    def _boom(*_a, **_k):
        raise RuntimeError("读不出来")
    monkeypatch.setattr(zs, "owned_session_ids", _boom)
    zl.prepare_session("v4", str(sandbox.proj), ZHIPU)
    monkeypatch.setitem(routes._meta, "v4", {"sid": "v4", "session_id": BASE})
    _session_data(sandbox, BASE)
    left = []
    assert routes._delete_one("v4", left) is None and left == []
    assert not any(os.path.exists(p) for p in base_data) and not os.path.lexists(zl.session_dir("v4"))


# ---------------------------------------------------------------- provider_config.json

def test_provider_config_zhipu_is_canonical(sandbox):
    zl.prepare_session_env("s1", str(sandbox.proj), ZHIPU)
    sdir = _session_dir(sandbox, "s1")
    doc = _read(os.path.join(sdir, "provider_config.json"))
    assert list(doc) == ["schemaVersion", "config"] and doc["schemaVersion"] == 1
    cfg = doc["config"]
    assert list(cfg) == ["providerConfigRules", "modelConfigRules", "defaultModelSelection"]
    (rule,) = cfg["providerConfigRules"]["providerRules"]
    assert list(rule) == ["providerId", "providerName", "enabled", "config"]
    assert (rule["providerId"], rule["providerName"], rule["enabled"]) == (PID["智谱"], "智谱", True)
    c = rule["config"]
    assert list(c) == ["group", "access", "api", "personalModelIds", "visibility"]
    assert c["group"] == "standard-personal" and c["visibility"] == "visible"
    assert list(c["access"]) == ["type", "apiKey"]
    assert c["access"] == {"type": "api-key", "apiKey": SECRET}        # 明文密钥在会话隔离目录里，属预期
    assert list(c["api"]) == ["type", "baseUrl"]
    assert c["api"] == {"type": "anthropic-messages", "baseUrl": "https://open.bigmodel.cn/api/anthropic"}
    assert c["personalModelIds"] == ["glm-5.3-flash", "glm-5.3", "glm-5.4"]
    mcr = cfg["modelConfigRules"]
    assert list(mcr) == ["providerModelRules", "manualProviderModelRules"] and mcr["manualProviderModelRules"] == []
    rules = mcr["providerModelRules"]
    # 模型规则的键序是 ZCode 那头 schema 的键序（modelId、config、providerId），与其余各层不同：
    # 写成 providerId 在前，ZCode 每次读都要拿文件锁把文件重写一遍，重写不了就按空配置运行
    assert [list(r) for r in rules] == [["modelId", "config", "providerId"]] * 3
    assert [(r["providerId"], r["modelId"]) for r in rules] == \
        [(PID["智谱"], m) for m in ("glm-5.3-flash", "glm-5.3", "glm-5.4")]
    r0 = rules[0]
    assert list(r0["config"]) == ["enabled", "properties", "optionSpecs"] and r0["config"]["enabled"] is True
    assert list(r0["config"]["properties"]) == ["contextWindow", "inputFormat", "supportsJsonSchemaOutput",
                                                 "supportsNativeWebSearch", "supportsMidConversationSystem"]
    assert r0["config"]["properties"]["inputFormat"] == {"supportsImage": True, "supportsVideo": False, "supportsPdf": False}
    assert r0["config"]["properties"]["supportsNativeWebSearch"] is False
    assert r0["config"]["properties"]["supportsMidConversationSystem"] is False
    specs = r0["config"]["optionSpecs"]
    assert list(specs) == ["reasoningLevel", "maxOutputTokens"]
    assert list(specs["reasoningLevel"]) == ["values", "map"]
    assert specs["reasoningLevel"] == {"values": ["low", "high", "max"], "map": (
        '{\n  "thinking": {\n    "type": "enabled"\n  },\n  "output_config": {\n    "effort": reasoningLevel\n  }\n}')}
    assert specs["maxOutputTokens"] == {"max": 128000}
    # 窗口取方案存的原值（不钳到 Claude Code 的上限）；识图以方案那条的 vision 为准
    assert [r["config"]["properties"]["contextWindow"] for r in rules] == [1048576, 1000000, 1000000]
    assert [r["config"]["properties"]["inputFormat"]["supportsImage"] for r in rules] == [True, False, True]
    assert list(cfg["defaultModelSelection"]) == ["providerId", "modelId", "options"]
    assert cfg["defaultModelSelection"] == {
        "providerId": PID["智谱"], "modelId": "glm-5.3-flash", "options": {"reasoningLevel": "max"}}
    assert zl.validate_provider_config(doc) == []
    # 文本层：UTF-8 无 BOM、LF、2 空格缩进、无尾换行；再序列化逐字相同 = 键序规范、没有多余空白
    with open(os.path.join(sdir, "provider_config.json"), "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8")
    assert not raw.startswith(b"\xef\xbb\xbf") and "\r" not in text and not text.endswith("\n")
    assert json.dumps(doc, ensure_ascii=False, indent=2) == text
    assert [n for n in os.listdir(sdir) if n.endswith(".tmp")] == []      # 临时文件没留下


@pytest.mark.parametrize("prof,model,ids,mfjs", [
    (ZHIPU, "glm-5.3-flash", ["glm-5.3-flash", "glm-5.3", "glm-5.4"], [False, False, False]),
    (DEEPSEEK, "deepseek-flash", ["deepseek-v4-pro", "deepseek-flash"], [False, False]),
    (KIMI, "kimi-k3.1-pro", ["kimi-k3.1-pro", "kimi-k3", "kimi-k2.7-code",
                             "kimi-k3.1-pro-highspeed", "kimi-k2.6"], [True, True, False, True, False]),
])
def test_three_vendors_validate(sandbox, prof, model, ids, mfjs):
    pid = PID[prof["name"]]
    info = zl.prepare_session("s-" + pid, str(sandbox.proj), prof, model, "max")
    doc = _read(info["config_path"])
    assert zl.validate_provider_config(doc) == []
    rule = doc["config"]["providerConfigRules"]["providerRules"][0]
    assert rule["providerId"] == pid and rule["config"]["personalModelIds"] == ids
    assert rule["config"]["api"]["baseUrl"] == prof["settings"]["env"]["ANTHROPIC_BASE_URL"].rstrip("/")
    rules = doc["config"]["modelConfigRules"]["providerModelRules"]
    assert [("requiresMfjsToolSchema" in r["config"]["properties"]) for r in rules] == mfjs
    for r in rules:                  # Kimi 的 Schema 改写是 properties 的第一个键
        assert list(r["config"]["properties"])[0] == ("requiresMfjsToolSchema" if "requiresMfjsToolSchema"
                                                      in r["config"]["properties"] else "contextWindow")
    # 三家这一个模型都真有 max 这一档：写进去的、查询出来的、会话带的都是它
    assert info["model"] == {"providerId": pid, "modelId": model, "options": {"reasoningLevel": "max"}}
    assert info["thought_level"] == "max" and info["provider_id"] == pid and info["via"] == "direct"
    assert doc["config"]["defaultModelSelection"] == info["model"] == zl.default_model_selection(prof, model, "max")


def test_model_vision_uses_stored_override_then_vendor_default():
    assert zl.model_vision(ZHIPU, "glm-5.3-flash") is True
    assert zl.model_vision(ZHIPU, "glm-5.3") is False
    # 方案表里没写 vision：按供应商缺省（deepseek-flash 支持图片、deepseek-v4-pro 不支持）
    assert zl.model_vision(DEEPSEEK, "deepseek-flash") is True
    assert zl.model_vision(DEEPSEEK, "deepseek-v4-pro") is False
    # 显式覆盖优先于供应商缺省（两头都盖）
    p = _prof("测试", "https://x.example/anthropic", "sk-x-0004",
              [{"id": "deepseek-v4-pro", "ctx": 1000000, "vision": True},
               {"id": "glm-5.3-flash", "ctx": 1000000, "vision": False}], "abcdabcd")
    assert zl.model_vision(p, "deepseek-v4-pro") is True
    assert zl.model_vision(p, "glm-5.3-flash") is False
    # 名称带窗口后缀按裸名判；不认识的模型按缺省 False；没有方案剖面也按缺省
    assert zl.model_vision(ZHIPU, "glm-5.3-flash[1M]") is True
    assert zl.model_vision(None, "deepseek-flash") is True
    assert zl.model_vision(None, "no-such-model") is False


def test_selection_written_to_file_matches_query(sandbox):
    zl.prepare_session_env("s2", str(sandbox.proj), ZHIPU, "glm-5.3", "disabled")
    doc = _read(os.path.join(_session_dir(sandbox, "s2"), "provider_config.json"))
    # 会话里存着换档位表之前的「关」：三档模型没有这一档，写进文件的与查询出来的一样都落在最弱的那一档
    assert doc["config"]["defaultModelSelection"] == zl.default_model_selection(ZHIPU, "glm-5.3", "disabled") \
        == {"providerId": PID["智谱"], "modelId": "glm-5.3", "options": {"reasoningLevel": "low"}}


def test_active_profile_is_used_when_none_given(sandbox, monkeypatch):
    table = sandbox.proj / "claude_profiles.json"
    table.write_text(json.dumps({"profiles": [DEEPSEEK, ZHIPU], "active": "智谱"}, ensure_ascii=False),
                     encoding="utf-8")
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(table))
    env = zl.prepare_session_env("s3", str(sandbox.proj))
    assert "fc-90fd8f044d" in _read(env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"])["config"]["providerConfigRules"][
        "providerRules"][0]["providerId"]
    assert zl.default_model_selection()["providerId"] == PID["智谱"]
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(sandbox.proj / "none.json"))
    with pytest.raises(RuntimeError, match="方案"):
        zl.prepare_session_env("s3", str(sandbox.proj))


def test_x_api_key_profile_is_accepted(sandbox):
    prof = copy.deepcopy(ZHIPU)
    prof["settings"]["env"].update({"ANTHROPIC_AUTH_TOKEN": "", "ANTHROPIC_API_KEY": "sk-xapi-0009"})
    env = zl.prepare_session_env("s4", str(sandbox.proj), prof)
    doc = _read(env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"])
    assert doc["config"]["providerConfigRules"]["providerRules"][0]["config"]["access"]["apiKey"] == "sk-xapi-0009"


def test_route_form_uses_entry_and_hands_retries_to_proxy(sandbox):
    info = zl.prepare_session("s5", str(sandbox.proj), ZHIPU, via="route",
                              entry=("http://127.0.0.1:37349/r/90fd8f044d/", "route-token-xyz"))
    doc = _read(info["config_path"])
    cfg = doc["config"]["providerConfigRules"]["providerRules"][0]["config"]
    assert cfg["api"]["baseUrl"] == "http://127.0.0.1:37349/r/90fd8f044d"      # 尾斜杠去掉
    assert cfg["access"]["apiKey"] == "route-token-xyz"
    assert SECRET not in json.dumps(doc, ensure_ascii=False)                   # 上游密钥不进文件
    assert info["env"]["ZCODE_MODEL_RETRY_MAX_RETRIES"] == "0" and info["via"] == "route"
    assert zl.validate_provider_config(doc) == []
    assert "ZCODE_MODEL_RETRY_MAX_RETRIES" not in zl.prepare_session_env("s6", str(sandbox.proj), ZHIPU)
    assert zl.prepare_session("s7", str(sandbox.proj), ZHIPU, via="route")["via"] == "direct"   # 没给入口


def test_the_launch_fingerprint_follows_the_path_the_entry_and_the_token(sandbox):
    """经代理备出来的配置，指纹里有这条路（同一个会话比：环境里有会话私有的路径，换一个会话号
    本来就不同）：与直连的那一份不同；入口地址（方案换了标签）、入口令牌换了指纹就变——会话
    发送前比指纹（HarnessSession._reload_before_send），据此在下一条消息前换成走新入口 / 直连的
    进程。反过来，走代理之后上游密钥换了，会话那份配置文件不变（文件里只有入口令牌，代理
    逐请求现读密钥），指纹不变、进程不重启。指纹是摘要：上游密钥与入口令牌都不在里面。"""
    entry = ("http://127.0.0.1:37349/r/90fd8f044d", "route-token-xyz")

    def fp(prof=ZHIPU, via="direct", ent=None):
        return zl.prepare_session("fa", str(sandbox.proj), prof, via=via, entry=ent)["fp"]
    direct, route = fp(), fp(via="route", ent=entry)
    assert route != direct and len(route) == 16
    retagged = fp(via="route", ent=("http://127.0.0.1:37349/r/0000000000", entry[1]))
    assert retagged not in (route, direct), "入口地址换了（方案改过标签）指纹变"
    rotated = fp(via="route", ent=(entry[0], "route-token-rotated"))
    assert rotated not in (route, direct), "入口令牌换了指纹变"
    assert fp(via="route", ent=entry) == route, "同一条路：指纹不变"
    assert SECRET not in route and "route-token-xyz" not in route
    rekeyed = copy.deepcopy(ZHIPU)
    rekeyed["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] = "sk-zhipu-test-0001b"
    assert fp(rekeyed) != direct, "直连的配置里有密钥：换了就变"
    assert fp(rekeyed, via="route", ent=entry) == route, "经代理的配置里没有上游密钥：不变"


def test_fp_tracks_key_model_and_level(sandbox):
    a = zl.prepare_session("fa", str(sandbox.proj), ZHIPU)["fp"]
    assert a == zl.prepare_session("fa", str(sandbox.proj), ZHIPU)["fp"] and len(a) == 16
    assert a != zl.prepare_session("fa", str(sandbox.proj), ZHIPU, "glm-5.3")["fp"]
    assert a != zl.prepare_session("fa", str(sandbox.proj), ZHIPU, None, "disabled")["fp"]
    other = copy.deepcopy(ZHIPU)
    other["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] = "sk-zhipu-test-0001b"
    assert a != zl.prepare_session("fa", str(sandbox.proj), other)["fp"]
    assert SECRET not in a


def test_no_secret_in_logs(sandbox, caplog):
    with caplog.at_level(logging.DEBUG):
        zl.prepare_session("s8", str(sandbox.proj), ZHIPU)
    assert SECRET not in caplog.text


# ---------------------------------------------------------------- 备不齐就抛

def test_missing_key_or_endpoint_raises_before_creating_anything(sandbox):
    root = os.path.join(sandbox.TOOL_DATA_DIR, "zcode")
    nokey = copy.deepcopy(ZHIPU)
    nokey["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] = ""
    with pytest.raises(RuntimeError, match="密钥") as ei:
        zl.prepare_session_env("s1", str(sandbox.proj), nokey)
    assert SECRET not in str(ei.value)
    assert not os.path.exists(root)                      # 配置备不齐：目录都不建
    nobase = copy.deepcopy(ZHIPU)
    nobase["settings"]["env"]["ANTHROPIC_BASE_URL"] = ""
    with pytest.raises(RuntimeError, match="端点"):
        zl.prepare_session_env("s1", str(sandbox.proj), nobase)
    assert not os.path.exists(root)


def test_model_outside_table_or_empty_table_raises(sandbox):
    with pytest.raises(ValueError, match="模型表"):
        zl.prepare_session_env("s1", str(sandbox.proj), ZHIPU, "gpt-x")
    with pytest.raises(ValueError, match="模型表"):
        zl.default_model_selection(ZHIPU, "gpt-x")
    empty = copy.deepcopy(ZHIPU)
    empty["models"] = [{"id": "  "}]
    with pytest.raises(RuntimeError, match="模型表是空的"):
        zl.prepare_session_env("s1", str(sandbox.proj), empty)
    assert not os.path.exists(os.path.join(sandbox.TOOL_DATA_DIR, "zcode"))


def test_write_failure_leaves_no_partial_file(sandbox):
    def locked(src, dst, **kw):
        raise PermissionError("locked")

    sandbox.replace_retry = locked
    with pytest.raises(PermissionError):
        zl.prepare_session_env("s1", str(sandbox.proj), ZHIPU)
    assert [n for n in os.listdir(_session_dir(sandbox, "s1")) if n.startswith("provider_config.json")] == []


@pytest.mark.parametrize("sid", ["", "a/b", "a\\b", "..", "a b", "x" * 65, "会话", "a.b", "a:b", None])
def test_bad_sid_is_rejected(sandbox, sid):
    with pytest.raises(ValueError, match="会话号"):
        zl.prepare_session_env(sid, str(sandbox.proj), ZHIPU)
    assert not os.path.exists(os.path.join(sandbox.TOOL_DATA_DIR, "zcode"))


def test_missing_cwd_is_rejected(sandbox):
    with pytest.raises(RuntimeError, match="工作目录"):
        zl.prepare_session_env("s1", str(sandbox.proj / "no-such-dir"), ZHIPU)
    assert not os.path.exists(os.path.join(sandbox.TOOL_DATA_DIR, "zcode"))


# ---------------------------------------------------------------- AGENTS.md

def test_write_agents_md(sandbox):
    home = sandbox.proj / "home"
    home.mkdir()
    text = "# 规则\n中文 ✓ 第二行\n"
    path = zl.write_agents_md(str(home), text)
    assert path == os.path.join(str(home), ".zcode", "AGENTS.md") and os.path.isfile(path)
    with open(path, "rb") as f:
        assert f.read() == text.encode("utf-8")           # 无 BOM、LF 原样
    zl.write_agents_md(str(home), "换掉了")                # 覆写
    with open(path, encoding="utf-8") as f:
        assert f.read() == "换掉了"
    with pytest.raises(ValueError, match="上限"):
        zl.write_agents_md(str(home), "字" * (zl.AGENTS_MD_MAX_BYTES // 3 + 1))
    with open(path, encoding="utf-8") as f:               # 超限那一次没有动旧文件
        assert f.read() == "换掉了"


# ---------------------------------------------------------------- 自检器会报

def _valid(sandbox):
    return zl.build_provider_config(ZHIPU, "glm-5.3-flash", "max")


def test_validator_accepts_generator_output_for_all_vendors(sandbox):
    for prof, model in ((ZHIPU, "glm-5.3-flash"), (DEEPSEEK, "deepseek-flash"), (KIMI, "kimi-k3")):
        assert zl.validate_provider_config(zl.build_provider_config(prof, model, "max")) == []


def _mut(doc, fn):
    doc = copy.deepcopy(doc)
    fn(doc)
    return doc


@pytest.mark.parametrize("fn,needle", [
    (lambda d: d.update(extra=1), "多了键"),
    (lambda d: d.clear() or d.update({"config": {}, "schemaVersion": 1}), "键序"),
    (lambda d: d.update(schemaVersion=2), "schemaVersion"),
    (lambda d: d["config"].pop("modelConfigRules"), "缺必填键"),
    (lambda d: d["config"]["providerConfigRules"]["providerRules"][0]["config"]["access"].pop("apiKey"), "apiKey"),
    (lambda d: d["config"]["providerConfigRules"]["providerRules"][0]["config"]["api"].update(type="openai-chat"),
     "type"),
    (lambda d: d["config"]["providerConfigRules"]["providerRules"][0]["config"].update(personalModelIds=["a", "a"]),
     "重复"),
    (lambda d: d["config"]["providerConfigRules"]["providerRules"][0]["config"]["personalModelIds"].append("ghost"),
     "没有模型规则"),
    (lambda d: d["config"]["modelConfigRules"]["providerModelRules"].append(
        copy.deepcopy(d["config"]["modelConfigRules"]["providerModelRules"][0])), "重复"),
    (lambda d: d["config"]["modelConfigRules"]["providerModelRules"][0]["config"]["properties"].update(contextWindow=0),
     "contextWindow"),
    (lambda d: d["config"]["modelConfigRules"]["providerModelRules"][0]["config"]["properties"]["inputFormat"].pop(
        "supportsPdf"), "inputFormat"),
    (lambda d: d["config"]["modelConfigRules"]["providerModelRules"][0]["config"]["optionSpecs"]["reasoningLevel"].update(
        values=["enabled", "enabled"]), "重复"),
    (lambda d: d["config"]["modelConfigRules"]["providerModelRules"][0]["config"]["optionSpecs"]["reasoningLevel"].update(
        map="{ 'thinking': effort }"), "标识符"),
    (lambda d: d["config"]["modelConfigRules"]["providerModelRules"][0]["config"]["optionSpecs"]["reasoningLevel"].update(
        map="reasoningLevel == 'disabled' ? 'x' : {}"), "不是对象字面量"),
    (lambda d: d["config"]["modelConfigRules"]["providerModelRules"][0]["config"]["optionSpecs"]["maxOutputTokens"].update(
        max=0), "maxOutputTokens"),
    (lambda d: d["config"]["defaultModelSelection"].update(modelId="ghost"), "不在 personalModelIds"),
    (lambda d: d["config"]["defaultModelSelection"].update(providerId="nope"), "provider 不存在"),
    (lambda d: d["config"]["defaultModelSelection"]["options"].update(reasoningLevel="enabled"), "档位"),   # 三档模型没有这一档
    (lambda d: d["config"]["defaultModelSelection"].update(options={"reasoningLevel": "enabled", "extra": 1}), "多了键"),
])
def test_validator_reports_broken_docs(fn, needle):
    issues = zl.validate_provider_config(_mut(_valid(None), fn))
    assert issues and any(needle in i for i in issues), issues


def test_validator_handles_wrong_types():
    assert zl.validate_provider_config(None) == ["不是对象"]
    assert "缺 config" in zl.validate_provider_config({"schemaVersion": 1})
    assert zl.validate_provider_config({"schemaVersion": 1, "config": []})[-1] == "缺 config"
    assert zl.validate_provider_config({"schemaVersion": 1, "config": {"providerConfigRules": [],
                                                                       "modelConfigRules": None}})
    assert zl.validate_provider_config({"schemaVersion": 1, "config": {
        "providerConfigRules": {"providerRules": "x"},
        "modelConfigRules": {"providerModelRules": {}, "manualProviderModelRules": []}}})
    assert zl.validate_provider_config({"schemaVersion": 1, "config": {"providerConfigRules": {
        "providerRules": [1]}, "modelConfigRules": {"providerModelRules": [2], "manualProviderModelRules": []}}})


@pytest.mark.parametrize("expr,bad", [
    ("{ 'thinking': { 'type': 'enabled' } }", False),
    ("reasoningLevel == 'disabled' ? { 'thinking': { 'type': 'disabled' } } : {}", False),
    ('reasoningLevel == "a:b" ? {"x": maxOutputTokens} : {"y": null}', False),
    ("maxOutputTokens > 1 ? {'max_tokens': maxOutputTokens} : {'max_tokens': 1}", False),
    ("", True),
    ("{}", False),
    ("{", True),
    ("reasoningLevel == 'disabled' ? { 'a': 1 }", True),           # 三目缺冒号
    ("reasoningLevel == 'disabled' ? 'x' : {}", True),
    ("{'a': foo.bar}", True),                                      # 成员访问：不认识的标识符
    ("{max_tokens: 1}", True),                                     # 对象键必须是字符串字面量
    ("{'a': thinking.type == 'enabled' ? { 'x': 1 } : {}}", True),
    # 对象字面量里面可以再嵌三元：开关式的映射就是这么写的（值是档位名算出来的）
    ('{\n  "thinking": {\n    "type": reasoningLevel == "enabled" ? "enabled" : "disabled"\n  }\n}', False),
    ('reasoningLevel == "disabled"\n  ? {\n      "thinking": {\n        "type": "disabled"\n      }\n    }\n'
     '  : {\n      "thinking": {\n        "type": "enabled"\n      },\n      "output_config": {\n        "effort": reasoningLevel\n      }\n    }', False),
    ("reasoningLevel == 'a' ? {}", True),                         # 三目缺冒号
    ("'x'", True),                                                # 既不是对象字面量，也不是三目
    # 本工程给各家模型写的六种映射都要过：过不了的话自检器会把自己生成的配置判成坏的
    (zl.MAP_THINKING, False), (zl._EFFORT_ON, False), (zl._EFFORT_ONLY, False),
    (zl._EFFORT_OFF_ON, False), (zl._SWITCH, False), (zl._ALWAYS_ON, False),
])
def test_map_static_check(expr, bad):
    assert bool(zl._map_issues(expr)) is bad, zl._map_issues(expr)


# ---------------------------------------------------------------- 档位表（各家模型真有的档位）

@pytest.mark.parametrize("model,values,mapping", [
    ("glm-5.3-flash", ("low", "high", "max"), zl._EFFORT_ON),
    ("GLM-5.4", ("low", "high", "max"), zl._EFFORT_ON),          # 不分大小写
    ("glm-5.3[1M]", ("low", "high", "max"), zl._EFFORT_ON),      # 带窗口后缀按裸名查
    ("kimi-k3", ("low", "high", "max"), zl._EFFORT_ONLY),
    ("kimi-k3.1-pro", ("low", "high", "max"), zl._EFFORT_ONLY),
    ("deepseek-flash", ("disabled", "low", "high", "max"), zl._EFFORT_OFF_ON),
    ("deepseek-v4-pro", ("disabled", "low", "high", "max"), zl._EFFORT_OFF_ON),
    ("deepseek-v4.1-flash", ("disabled", "low", "high", "max"), zl._EFFORT_OFF_ON),
    ("qwen3.8-max", ("low", "medium", "xhigh"), zl._EFFORT_ON),
    ("qwen3.8-flash", ("low", "medium", "xhigh"), zl._EFFORT_ON),
    ("kimi-k2.7-code", ("enabled",), zl._ALWAYS_ON),
    ("kimi-k2.6", ("disabled", "enabled"), zl._SWITCH),
    ("mimo-v2.6-pro", ("disabled", "enabled"), zl._SWITCH),
    ("mimo-v2.5", ("disabled", "enabled"), zl._SWITCH),
    ("minimax-m3.1-flash", ("disabled", "enabled"), zl.MAP_THINKING),   # 内置表里只有兜底规则：保持两档开关
    ("没见过的模型", ("disabled", "enabled"), zl.MAP_THINKING),
])
def test_levels_of_each_model(model, values, mapping):
    assert zl.levels_of(model) == (values, mapping)
    assert zl.model_levels(None, model) == values


def _mt_default(prof):
    from src.harness import model_table as _mt
    return _mt.default_model(prof) or zl.session_models(prof)[0]["id"]


def test_each_model_in_the_provider_config_carries_its_own_levels(sandbox):
    """写进 provider_config.json 的是每个模型自己那一套档位与映射——不再每个模型都是「关 / 开」，
    把基座内置的档位整个盖掉。"""
    others = _prof("别的", "https://x.example/anthropic", "sk-x-0005",
                   [{"id": "qwen3.8-max", "ctx": 1000000}, {"id": "kimi-k2.6", "ctx": 256000},
                    {"id": "kimi-k2.7-code", "ctx": 256000}, {"id": "mimo-v2.5-pro", "ctx": 256000}],
                   "abcd1234", default_model="qwen3.8-max")
    for prof, want in ((ZHIPU, {"glm-5.3-flash": ["low", "high", "max"], "glm-5.3": ["low", "high", "max"],
                                "glm-5.4": ["low", "high", "max"]}),
                       (DEEPSEEK, {"deepseek-v4-pro": ["disabled", "low", "high", "max"],
                                   "deepseek-flash": ["disabled", "low", "high", "max"]}),
                       (KIMI, {"kimi-k3.1-pro": ["low", "high", "max"], "kimi-k3": ["low", "high", "max"],
                               "kimi-k2.7-code": ["enabled"], "kimi-k3.1-pro-highspeed": ["low", "high", "max"],
                               "kimi-k2.6": ["disabled", "enabled"]}),
                       (others, {"qwen3.8-max": ["low", "medium", "xhigh"], "kimi-k2.6": ["disabled", "enabled"],
                                 "kimi-k2.7-code": ["enabled"], "mimo-v2.5-pro": ["disabled", "enabled"]})):
        model = _mt_default(prof)
        info = zl.prepare_session("s-" + prof["route_tag"], str(sandbox.proj), prof, model)
        doc = _read(info["config_path"])
        rules = {r["modelId"]: r["config"]["optionSpecs"]["reasoningLevel"] for r in
                 doc["config"]["modelConfigRules"]["providerModelRules"]}
        assert {m: list(s["values"]) for m, s in rules.items()} == want, prof["name"]
        # 映射里下发的就是这个档位名本身（effort 式的），开关式的只切 thinking.type
        for m, spec in rules.items():
            assert zl._map_issues(spec["map"]) == [] and "reasoningLevel" in spec["map"], m
        assert zl.validate_provider_config(doc) == []
        # 默认选择落在最高档；每一档都能当默认选择选到
        top = zl.default_model_selection(prof, model)["options"]["reasoningLevel"]
        assert top == want[model][-1] and info["thought_level"] == top


def test_unknown_strength_names_fall_to_the_top_level():
    """认不出的档位名（往后基座新加的）不抛：落在最高的非关档；大小写与首尾空白不挑。"""
    assert zl.zcode_level(("low", "high", "max"), "ultra", "") == "max"
    assert zl.zcode_level(("disabled", "enabled"), "ultra", "") == "enabled"
    assert zl.zcode_level(("low", "medium", "xhigh"), " XHIGH ", "") == "xhigh"


def test_the_level_names_a_session_may_keep_come_from_the_level_table(sandbox):
    """会话层存得住、切换接口收得下的档位名 = 档位表里出现过的那些，且两处是同一份——各写一份的话，
    往表里加一档就有一处存不住：新开、重启、找回出来的会话把用户选的档位悄悄换成默认档。"""
    from src.harness import routes as rt, session as sm
    in_table = set(zl.LEVELS) | {v for _pat, values, _mp in zl.MODEL_LEVELS for v in values}
    assert set(zl.THOUGHT_LEVELS) == in_table
    assert zl.THOUGHT_LEVELS == ("disabled", "enabled", "low", "high", "max", "medium", "xhigh")
    assert rt._THINK_VALUES == ("",) + zl.THOUGHT_LEVELS
    for level in zl.THOUGHT_LEVELS:
        assert sm.HarnessSession("s-keep-" + level, think=level).think == level, level
    for bad in (None, "", "ultra", "HIGH", "low ", 3, ["low"]):
        assert sm.HarnessSession("s-drop", think=bad).think is None, bad


# ---------------------------------------------------------------- Claude 时代的子代理定义（保真迁移）

def _legacy_def(model, name="designer", crlf=False, bom=True):
    """一份 Claude 时代的定义：BOM + frontmatter（model 可能没有）+ 正文。"""
    nl = "\r\n" if crlf else "\n"
    head = "---" + nl + "name: " + name + nl + "description: 旧定义的说明" + nl
    head += ("model: " + model + nl) if model is not None else ""
    return ("\ufeff" if bom else "") + head + "---" + nl + "正文一个字不动。" + nl


def _legacy_home(sandbox, tmp_path, monkeypatch, files, profiles=None, active="智谱"):
    """旧目录里摆几份定义、方案表指进临时目录。返回旧目录路径（Path）。"""
    home = tmp_path / "home"
    old = home / ".claude" / "agents"
    old.mkdir(parents=True)
    for n, text in files.items():
        (old / n).write_bytes(text.encode("utf-8"))
    monkeypatch.setenv("FC_USER_HOME", str(home))
    table = sandbox.proj / "claude_profiles.json"
    table.write_text(json.dumps({"profiles": profiles if profiles is not None else [ZHIPU, DEEPSEEK, KIMI],
                                 "active": active}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(table))
    return old


def _target(name):
    return os.path.join(zl.agents_dir(), name)


def _snap(root):
    """一个目录里每个文件的 (相对路径, 字节)：比对「一个字节都没动」用。"""
    out = {}
    for base, _dirs, names in os.walk(str(root)):
        for n in names:
            p = os.path.join(base, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, str(root))] = f.read()
    return out


def test_legacy_defs_are_imported_with_their_model_spelled_out(sandbox, tmp_path, monkeypatch):
    """导入的逐条规则：光一个模型名 → 这一家的这个模型（去窗口后缀比、引号去掉）；main 档位别名 →
    默认方案主模型；inherit、没写 model、本来就是基座认的写法 → 原样；解析不出（表里没有的名字、
    默认方案没配的档位）→ 原样留着，等于跟随主会话，账上记下原因。只动 model 那一行。"""
    files = {
        "a.md": _legacy_def("glm-5.3"),                      # 裸名：只有智谱有
        "b.md": _legacy_def("glm-5.3[1M]", name="b"),        # 带窗口后缀
        "c.md": _legacy_def('"glm-5.3"', name="c"),          # 带引号
        "d.md": _legacy_def("sonnet", name="d"),             # 默认方案没配这一档
        "e.md": _legacy_def("main", name="e"),               # main = 默认方案的主模型
        "f.md": _legacy_def("inherit", name="f"),
        "g.md": _legacy_def(None, name="g"),                 # 没写 model
        "h.md": _legacy_def("fc-2b8939917b/deepseek-flash", name="h"),   # 已经是基座认的写法
        "i.md": _legacy_def("no-such-model", name="i"),      # 哪家都没有
        "j.md": _legacy_def("deepseek-flash", name="j"),     # 只有 DeepSeek 有
        "k.md": _legacy_def("glm-5.3", name="k", crlf=True), # CRLF + BOM 原样
    }
    old = _legacy_home(sandbox, tmp_path, monkeypatch, files)
    before = _snap(old)
    assert zl.legacy_agents_dir() == str(old), "旧目录跟着 FC_USER_HOME 走"
    out = zl.import_legacy_agent_defs()
    assert sorted(out) == sorted(files) and len(out) == 11
    got = {n: zl.frontmatter_model(_read_target(n)) for n in files}
    assert got == {"a.md": "fc-90fd8f044d/glm-5.3", "b.md": "fc-90fd8f044d/glm-5.3", "c.md": "fc-90fd8f044d/glm-5.3",
                   "d.md": "sonnet", "e.md": "fc-90fd8f044d/glm-5.3-flash", "f.md": "inherit", "g.md": None,
                   "h.md": "fc-2b8939917b/deepseek-flash", "i.md": "no-such-model", "j.md": "fc-2b8939917b/deepseek-flash",
                   "k.md": "fc-90fd8f044d/glm-5.3"}
    assert [(out[n]["status"], out[n]["kind"]) for n in sorted(files)] == [
        ("imported", "model"), ("imported", "model"), ("imported", "model"), ("kept", "unresolved"),
        ("imported", "model"), ("imported", "inherit"), ("imported", "inherit"), ("imported", "fixed"),
        ("kept", "unresolved"), ("imported", "model"), ("imported", "model")]
    assert (out["a.md"]["model_id"], out["a.md"]["profile"], out["a.md"]["name"]) == ("glm-5.3", "智谱", "designer")
    assert (out["j.md"]["model_id"], out["j.md"]["profile"]) == ("deepseek-flash", "DeepSeek")
    assert out["d.md"]["why"] == "默认方案没有给 sonnet 档位配模型"
    assert out["i.md"]["why"] == "哪个方案的模型表里都没有「no-such-model」"
    assert out["g.md"]["source_model"] is None and out["g.md"]["written"] is None
    # 只动 model 那一行（钉了模型的后面再添一行档位）：解析不出的一个字节不动；解析出的换了值、
    # 添了 thoughtLevel（BOM、CRLF、正文、别的键都原样）
    for n in ("d.md", "f.md", "g.md", "h.md", "i.md"):
        assert open(_target(n), "rb").read() == files[n].encode("utf-8"), n
    assert open(_target("k.md"), "rb").read() == files["k.md"].replace(
        "model: glm-5.3\r\n", "model: fc-90fd8f044d/glm-5.3\r\nthoughtLevel: max\r\n").encode("utf-8")
    assert open(_target("a.md"), "rb").read() == files["a.md"].replace(
        "model: glm-5.3\n", "model: fc-90fd8f044d/glm-5.3\nthoughtLevel: max\n").encode("utf-8")
    # 钉了模型的都带着档位（这个模型在那家方案的默认档）：没有的话基座派它时报「未选择思考档位」
    assert {n: zl.frontmatter_thought(_read_target(n)) for n in files} == {
        "a.md": "max", "b.md": "max", "c.md": "max", "d.md": None, "e.md": "max", "f.md": None, "g.md": None,
        "h.md": None, "i.md": None, "j.md": "max", "k.md": "max"}
    assert [out[n]["level"] for n in ("a.md", "c.md", "e.md", "j.md", "k.md")] == ["max"] * 5 and out["g.md"]["level"] is None
    assert _snap(old) == before, "源目录只读：一个字节都没动"
    # 账落在 ZCode 的存储目录下
    doc = _read(zl.agents_migration_path())
    assert os.path.dirname(zl.agents_migration_path()) == os.path.join(sandbox.TOOL_DATA_DIR, "zcode", "storage")
    assert doc["schemaVersion"] == 1 and doc["defs"]["a.md"]["source"] == str(old / "a.md")


def _read_target(name):
    with open(_target(name), "r", encoding="utf-8", newline="") as f:
        return f.read()


def test_legacy_import_is_idempotent_and_never_overwrites(sandbox, tmp_path, monkeypatch):
    """跑第二遍什么都不做（文件不动、不重写）；这边已有同名文件的（用户在 ZCode 下自己建的）不导入，
    账上记「目标已有」；旧目录里不是定义的文件不碰；后来才放进旧目录的会被导入。"""
    old = _legacy_home(sandbox, tmp_path, monkeypatch, {"a.md": _legacy_def("glm-5.3"), "notes.txt": "不是定义"})
    (old / "sub").mkdir()
    (old / "sub" / "x.md").write_text("子目录里的不迁", encoding="utf-8")
    os.makedirs(zl.agents_dir())
    with open(_target("mine.md"), "w", encoding="utf-8") as f:
        f.write(_legacy_def("inherit", name="mine"))
    (old / "mine.md").write_text(_legacy_def("glm-5.4", name="mine"), encoding="utf-8")
    first = zl.import_legacy_agent_defs()
    assert sorted(first) == ["a.md", "mine.md"] and first["mine.md"]["status"] == "skipped_exists"
    assert zl.frontmatter_model(_read_target("mine.md")) == "inherit", "现有的那一份一个字不动"
    assert not os.path.exists(_target("notes.txt")) and not os.path.exists(os.path.join(zl.agents_dir(), "sub"))
    stamps = {n: (os.path.getmtime(_target(n)), open(_target(n), "rb").read()) for n in ("a.md", "mine.md")}
    again = zl.import_legacy_agent_defs()
    assert again == {} and _read(zl.agents_migration_path())["defs"].keys() == {"a.md", "mine.md"}
    assert {n: (os.path.getmtime(_target(n)), open(_target(n), "rb").read()) for n in stamps} == stamps
    (old / "late.md").write_text(_legacy_def("glm-5.3", name="late"), encoding="utf-8")
    assert sorted(zl.import_legacy_agent_defs()) == ["late.md"]


def test_a_bare_name_owned_by_several_schemes_goes_to_the_default_one(sandbox, tmp_path, monkeypatch):
    """好几家方案都有这个模型：优先默认方案；别名档位也按默认方案解析。"""
    two = copy.deepcopy(ZHIPU)
    two.update(name="乙家", route_tag="bbbbbbbbbb")
    other = copy.deepcopy(DEEPSEEK)
    other["models"] = [dict(m) for m in DEEPSEEK["models"]] + [{"id": "glm-5.3-flash", "ctx": 1000000}]
    # 默认方案（乙家）排在后面：选它是因为它是默认方案，不是因为排在头一个
    _legacy_home(sandbox, tmp_path, monkeypatch, {"a.md": _legacy_def("glm-5.3-flash"), "s.md": _legacy_def("haiku", name="s")},
                 profiles=[other, two], active="乙家")
    out = zl.import_legacy_agent_defs()
    assert zl.frontmatter_model(_read_target("a.md")) == "fc-bbbbbbbbbb/glm-5.3-flash", "默认方案（乙家）的那一个"
    assert (out["a.md"]["profile"], out["s.md"]["status"]) == ("乙家", "kept"), "乙家没配 haiku 档位：迁不了，不拿别家的凑"
    assert zl.frontmatter_model(_read_target("s.md")) == "haiku"


def test_model_ref_encodes_names_that_would_break_the_slash_format():
    assert zl.model_ref(ZHIPU, "glm-5.3") == "fc-90fd8f044d/glm-5.3"
    assert zl.model_ref(ZHIPU, "openrouter/deepseek/v3") == "custom:fc-90fd8f044d:openrouter%2Fdeepseek%2Fv3"
    assert zl.model_ref(ZHIPU, "a$b") == "custom:fc-90fd8f044d:a%24b"


def test_projection_follows_each_sessions_scheme(sandbox, tmp_path, monkeypatch):
    """导入时钉在解析出的那一家；每条会话建运行时之前，定义换成这条会话自己方案的同一个模型；上一次就是
    这一家不动文件；这家方案没有这个模型的，文件不动、账上记一笔；换回有它的方案再换回来。"""
    two = copy.deepcopy(ZHIPU)
    two.update(name="乙家", route_tag="bbbbbbbbbb")
    three = copy.deepcopy(DEEPSEEK)                       # 丙家没有 glm-5.3
    three.update(name="丙家", route_tag="cccccccccc")
    old = _legacy_home(sandbox, tmp_path, monkeypatch, {"a.md": _legacy_def("glm-5.3"), "f.md": _legacy_def("inherit", name="f")},
                       profiles=[ZHIPU, two, three], active="智谱")
    zl.import_legacy_agent_defs()
    assert zl.frontmatter_model(_read_target("a.md")) == "fc-90fd8f044d/glm-5.3"
    moved = zl.project_legacy_agent_defs(two)
    assert list(moved) == ["a.md"], "没解析出模型的（inherit）不投影"
    assert zl.frontmatter_model(_read_target("a.md")) == "fc-bbbbbbbbbb/glm-5.3"
    assert (moved["a.md"]["status"], moved["a.md"]["projected"], moved["a.md"]["profile"]) == ("projected", "bbbbbbbbbb", "乙家")
    stamp = (os.path.getmtime(_target("a.md")), open(_target("a.md"), "rb").read())
    assert zl.project_legacy_agent_defs(two) == {}, "上一次就是这一家：不读不写"
    assert (os.path.getmtime(_target("a.md")), open(_target("a.md"), "rb").read()) == stamp
    gone = zl.project_legacy_agent_defs(three)
    assert (gone["a.md"]["status"], gone["a.md"]["projected"], gone["a.md"]["profile"]) == ("absent", "cccccccccc", "乙家")
    assert zl.frontmatter_model(_read_target("a.md")) == "fc-bbbbbbbbbb/glm-5.3", "这家没有它：文件不动，仍指向上一次那一家的"
    back = zl.project_legacy_agent_defs(ZHIPU)
    assert back["a.md"]["status"] == "projected" and zl.frontmatter_model(_read_target("a.md")) == "fc-90fd8f044d/glm-5.3"
    assert zl.frontmatter_thought(_read_target("a.md")) == "max", "换方案只换 model 行，档位行不动"
    # 正文没被投影动过
    assert open(_target("a.md"), "rb").read().decode("utf-8").endswith("正文一个字不动。\n")
    # 档位行被删了：换方案投影时顺手补回来（没有它基座派不了）；用户改过的档位则留着
    with open(_target("a.md"), "r", encoding="utf-8", newline="") as f:
        text = f.read()
    with open(_target("a.md"), "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("thoughtLevel: max\n", ""))
    zl.project_legacy_agent_defs(two)
    assert zl.frontmatter_thought(_read_target("a.md")) == "max", "缺的档位行补上了"
    picked = _read_target("a.md").replace("thoughtLevel: max\n", "thoughtLevel: low\n")
    with open(_target("a.md"), "w", encoding="utf-8", newline="") as f:
        f.write(picked)
    zl.project_legacy_agent_defs(ZHIPU)
    assert zl.frontmatter_model(_read_target("a.md")) == "fc-90fd8f044d/glm-5.3"
    assert zl.frontmatter_thought(_read_target("a.md")) == "low", "用户挑的档位不跟着方案默认走"
    # 没有方案（拿不到默认方案）就不投影
    assert zl.project_legacy_agent_defs(None) == {}
    # 面板的账：一条一条说清
    book = zl.legacy_agent_defs()
    assert book["readable"] is True and book["dir"] == zl.agents_dir()
    a = next(r for r in book["defs"] if r["file"] == "a.md")
    assert (a["status"], a["model_id"], a["profile"], a["source_model"]) == ("projected", "glm-5.3", "智谱", "glm-5.3")
    assert os.path.normcase(os.path.abspath(a["source"])) == os.path.normcase(os.path.abspath(str(old / "a.md")))
    assert [r["file"] for r in book["defs"]] == ["a.md", "f.md"]


def test_projection_leaves_a_definition_the_user_edited_alone(sandbox, tmp_path, monkeypatch):
    """文件里的 model 行与上次投影写进去的对不上 = 用户改过：从此不再动它，换方案也不动。"""
    two = copy.deepcopy(ZHIPU)
    two.update(name="乙家", route_tag="bbbbbbbbbb")
    _legacy_home(sandbox, tmp_path, monkeypatch, {"a.md": _legacy_def("glm-5.3")}, profiles=[ZHIPU, two], active="智谱")
    zl.import_legacy_agent_defs()
    zl.project_legacy_agent_defs(two)
    with open(_target("a.md"), "r", encoding="utf-8", newline="") as f:
        text = f.read()
    with open(_target("a.md"), "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("model: fc-bbbbbbbbbb/glm-5.3", "model: inherit"))
    edited = zl.project_legacy_agent_defs(ZHIPU)
    assert edited["a.md"]["status"] == "user_edited"
    assert zl.frontmatter_model(_read_target("a.md")) == "inherit"
    assert zl.project_legacy_agent_defs(two) == {}, "改过之后：哪家方案的会话都不再碰它"
    # 定义文件被挪走：读不到就不动账、不抛；放回来之后照旧接着投影
    os.remove(_target("a.md"))
    doc, _ok = zl.read_agents_migration()
    doc["defs"]["a.md"].update(status="projected", projected="bbbbbbbbbb")
    zl._write_agents_migration(doc)
    assert zl.project_legacy_agent_defs(ZHIPU) == {}
    assert zl.read_agents_migration()[0]["defs"]["a.md"]["status"] == "projected", "文件不在：账不动"


def test_migration_never_blocks_a_session_start(sandbox, tmp_path, monkeypatch, caplog):
    """任何一步没成都不挡会话启动：旧目录读不出、账读不出、目标写不进、没有旧目录——启动保护照常上锁、
    换状态文件；账上的问题是面板的事。测试身份下没指 FC_USER_HOME 时没有旧目录（不碰用户真实的目录）。"""
    prof = dict(ZHIPU, harness_roles={"subagent_model": "glm-5.4"})
    monkeypatch.delenv("FC_USER_HOME", raising=False)
    assert zl.legacy_agents_dir() == "", "测试身份下认不出用户目录：没有旧目录，不碰用户真实的目录"
    with zl.subagent_state_scope(prof, "high") as scope:
        assert scope.locked and scope.error is None, "没有旧目录：启动保护照常"
    blocked = tmp_path / "blocked"
    (blocked / ".claude").mkdir(parents=True)
    (blocked / ".claude" / "agents").write_text("这不是目录", encoding="utf-8")     # 旧目录被文件占着
    monkeypatch.setenv("FC_USER_HOME", str(blocked))
    with zl.subagent_state_scope(prof, "high") as scope:
        assert scope.locked and scope.error is None, "旧目录读不出：启动保护照常"
    assert zl.import_legacy_agent_defs() == {}
    # 账读不出：不导入、不拿空账盖掉
    _legacy_home(sandbox, tmp_path, monkeypatch, {"a.md": _legacy_def("glm-5.3")})
    with open(zl.agents_migration_path(), "w", encoding="utf-8") as f:
        f.write("{坏了的账")
    with caplog.at_level(logging.WARNING, logger=zl._log.name):
        assert zl.import_legacy_agent_defs() == {}
    assert "迁移记录读不出" in caplog.text
    assert open(zl.agents_migration_path(), encoding="utf-8").read() == "{坏了的账", "坏账原样留着"
    assert zl.legacy_agent_defs()["readable"] is False and not os.path.exists(_target("a.md"))
    for bad in ("[1, 2]", '{"schemaVersion": 2, "defs": {}}', '"x"'):
        with open(zl.agents_migration_path(), "w", encoding="utf-8") as f:
            f.write(bad)
        assert zl.read_agents_migration()[1] is False, bad
    os.remove(zl.agents_migration_path())
    # 目标目录被文件占着：建不了目录，一个都不导入
    os.makedirs(os.path.dirname(zl.agents_dir()), exist_ok=True)
    with open(zl.agents_dir(), "w", encoding="utf-8") as f:
        f.write("x")
    with caplog.at_level(logging.WARNING, logger=zl._log.name):
        assert zl.import_legacy_agent_defs() == {}
    assert "建不了基座的子代理定义目录" in caplog.text
    os.remove(zl.agents_dir())
    # 锁不在手里（文件锁没拿到）时不做迁移：并发启动时不会互相覆盖
    class _NoLock:
        _fd = -1
    zl._sync_legacy_agent_defs(_NoLock(), prof)
    assert not os.path.exists(_target("a.md"))


def test_import_failures_are_recorded_and_never_stop_the_rest(sandbox, tmp_path, monkeypatch, caplog):
    """单个文件读不出、写不进：账上记「没成」与原因，其余照常导入；没成的下次对账再试一回（自愈）。
    账写不进只记日志——已经进来的那几份下次对账算「目标已有」，不会重导一遍盖掉。"""
    _legacy_home(sandbox, tmp_path, monkeypatch, {"a.md": _legacy_def("glm-5.3"), "b.md": _legacy_def("glm-5.4", name="b"),
                                                  "c.md": _legacy_def("glm-5.3-flash", name="c")})
    real_read, real_write = zl._read_def, zl._atomic_write_bytes
    monkeypatch.setattr(zl, "_read_def", lambda p: (_ for _ in ()).throw(OSError("拒绝访问")) if p.endswith("b.md") else real_read(p))
    monkeypatch.setattr(zl, "_atomic_write_bytes", lambda p, data: (_ for _ in ()).throw(OSError("磁盘满了"))
                        if p.endswith("c.md") else real_write(p, data))
    out = zl.import_legacy_agent_defs()
    assert [(out[n]["status"], out[n].get("why")) for n in sorted(out)] == [
        ("imported", None), ("failed", "OSError: 拒绝访问"), ("failed", "OSError: 磁盘满了")]
    assert os.path.exists(_target("a.md")) and not os.path.exists(_target("b.md")) and not os.path.exists(_target("c.md"))
    assert [r["status"] for r in zl.legacy_agent_defs()["defs"]] == ["imported", "failed", "failed"], "没成的面板上看得见"
    # 还是读不出：再试一回还是没成，别的不受影响
    monkeypatch.setattr(zl, "_atomic_write_bytes", real_write)
    second = zl.import_legacy_agent_defs()
    assert sorted(second) == ["b.md", "c.md"] and [second[n]["status"] for n in ("b.md", "c.md")] == ["failed", "imported"]
    monkeypatch.setattr(zl, "_read_def", real_read)
    retry = zl.import_legacy_agent_defs()
    assert list(retry) == ["b.md"] and retry["b.md"]["status"] == "imported", "好了之后只重试没成的那一个"
    assert zl.frontmatter_model(_read_target("b.md")) == "fc-90fd8f044d/glm-5.4"
    # 账写不进：文件照常导入，只记日志
    os.remove(zl.agents_migration_path())
    os.remove(_target("a.md"))
    monkeypatch.setattr(zl, "_write_agents_migration", lambda doc, path=None: (_ for _ in ()).throw(OSError("只读")))
    with caplog.at_level(logging.WARNING, logger=zl._log.name):
        again = zl.import_legacy_agent_defs()
    assert again["a.md"]["status"] == "imported" and os.path.exists(_target("a.md")), "账写不进：文件照常导入"
    assert "迁移记录写不进" in caplog.text


def test_the_startup_scope_imports_and_projects_in_one_go(sandbox, tmp_path, monkeypatch):
    """进一次启动保护：旧定义导进来，并且当场投影到这条会话的方案（基座读定义与读状态文件是同一时机）。"""
    two = copy.deepcopy(ZHIPU)
    two.update(name="乙家", route_tag="bbbbbbbbbb")
    _legacy_home(sandbox, tmp_path, monkeypatch, {"a.md": _legacy_def("glm-5.3")}, profiles=[ZHIPU, two], active="智谱")
    with zl.subagent_state_scope(two, "high") as scope:
        assert scope.locked and not scope.error
        assert zl.frontmatter_model(_read_target("a.md")) == "fc-bbbbbbbbbb/glm-5.3"
        scope.release()
    rec = zl.read_agents_migration()[0]["defs"]["a.md"]
    assert (rec["status"], rec["projected"], rec["profile"]) == ("projected", "bbbbbbbbbb", "乙家")
    with zl.subagent_state_scope(ZHIPU, "high") as scope:
        assert zl.frontmatter_model(_read_target("a.md")) == "fc-90fd8f044d/glm-5.3"
        scope.release()
    # 启动保护里迁移抛了异常：会话照常起来（不占 scope.error——状态文件那句提示更要紧）
    monkeypatch.setattr(zl, "project_legacy_agent_defs", lambda prof, path=None: (_ for _ in ()).throw(RuntimeError("投影坏了")))
    with zl.subagent_state_scope(ZHIPU, "high") as scope:
        assert scope.locked and scope.error is None


def test_frontmatter_tools_only_touch_the_model_line():
    src = "\ufeff---\r\nname: x\r\nmodel: \"a\"\r\n---\r\n正文"
    assert zl.frontmatter_model(src) == '"a"'
    out, has = zl.with_frontmatter_model(src, "p/m")
    assert (has, out) == (True, "\ufeff---\r\nname: x\r\nmodel: p/m\r\n---\r\n正文")
    tail = "---\nname: x\nmodel: a\n---\n正文"
    assert zl.with_frontmatter_model(tail, "b")[0] == "---\nname: x\nmodel: b\n---\n正文", "model 是 frontmatter 末行：闭合行仍独占一行"
    for no in ("没有 frontmatter", "---\nname: x\n---\n正文", "---\nname: x", "--- model: a\n正文"):
        assert zl.frontmatter_model(no) is None
        assert zl.with_frontmatter_model(no, "b") == (no, False), no
    assert zl.frontmatter_bounds("x") is None and zl.frontmatter_bounds("---\nname: x") is None


def test_the_pinned_level_follows_the_schemes_default(sandbox, tmp_path, monkeypatch):
    """导入时补的档位是这个模型在那家方案的默认档（方案设了、模型没有就就近落），不是一律最高。"""
    mid = copy.deepcopy(ZHIPU)
    mid["settings"]["env"]["CLAUDE_CODE_EFFORT_LEVEL"] = "medium"
    _legacy_home(sandbox, tmp_path, monkeypatch, {"a.md": _legacy_def("glm-5.3")}, profiles=[mid], active="智谱")
    out = zl.import_legacy_agent_defs()
    assert out["a.md"]["level"] == "low" and zl.frontmatter_thought(_read_target("a.md")) == "low"


def test_a_pinned_definition_always_carries_a_thought_level():
    """指定了具体模型的定义必须带着档位，没有的话基座派它时报「未选择思考档位」：给了档位就保证
    thoughtLevel 一行是它（没有就紧跟 model 行添一行，换行符跟 model 行的一样；有就换值）；不给档位
    就不动它。其余一个字节不动。"""
    lf = "---\nname: x\nmodel: a\n---\n正文\n"
    assert zl.with_frontmatter_choice(lf, "p/m", "max") == ("---\nname: x\nmodel: p/m\nthoughtLevel: max\n---\n正文\n", True)
    crlf = "\ufeff---\r\nname: x\r\nmodel: a\r\ndescription: d\r\n---\r\n正文\r\n"
    out, has = zl.with_frontmatter_choice(crlf, "p/m", "low")
    assert (has, out) == (True, "\ufeff---\r\nname: x\r\nmodel: p/m\r\nthoughtLevel: low\r\ndescription: d\r\n---\r\n正文\r\n")
    assert zl.frontmatter_thought(out) == "low" and zl.frontmatter_thought(lf) is None
    assert zl.frontmatter_thought("没有 frontmatter") is None
    had = "---\nname: x\nmodel: a\nthoughtLevel: 'high'\n---\n正文\n"
    assert zl.with_frontmatter_choice(had, "p/m", "max") == ("---\nname: x\nmodel: p/m\nthoughtLevel: max\n---\n正文\n", True), \
        "已有档位行：只换值"
    assert zl.with_frontmatter_choice(had, "p/m") == ("---\nname: x\nmodel: p/m\nthoughtLevel: 'high'\n---\n正文\n", True), \
        "不给档位：已有的档位行原样"
    for no in ("---\nname: x\n---\n正文", "没有 frontmatter"):
        assert zl.with_frontmatter_choice(no, "p/m", "max") == (no, False), no


# ---------------------------------------------------------------- zcode.cjs / node 定位

def _cjs(path):
    """摆一份 zcode.cjs：内容是 fork 产物的那一句空表——resolve_zcode 选定之后会做特征自检，
    不是 fork 的产物直接拒（那一头的用例在 test_zcode_conn.py）。"""
    with open(path, "wb") as f:
        f.write(b"var GATEWAY_PATH_BY_ENDPOINT;\n"
                b"GATEWAY_PATH_BY_ENDPOINT = /* @__PURE__ */ new Map([]);\n")
    return path


def _dist(root):
    """在 root 下按 vendor 的层级摆一份完整的 dist（zcode.cjs + 内置 provider 表）。"""
    os.makedirs(os.path.join(root, *zc._DIST_REL), exist_ok=True)
    cjs = _cjs(os.path.join(root, *zc._DIST_REL, "zcode.cjs"))
    _mk(zc.builtin_config_path(cjs))
    return cjs


def test_resolve_zcode_dev_layout(sandbox, monkeypatch):
    cjs = _dist(sandbox.VENDOR_DIR)
    monkeypatch.setattr(zc.shutil, "which", lambda name: r"C:\node\node.exe" if name == "node.exe" else None)
    argv, desc = zc.resolve_zcode()
    assert argv == [r"C:\node\node.exe", cjs]
    assert "vendor" in desc and "zcode.cjs" in desc
    assert zc.find_zcode_cjs() == cjs
    cands = zc.zcode_cjs_candidates()
    assert cands[0] == cjs and len(cands) == 5 and len(set(cands)) == 5
    assert all(c.endswith("zcode.cjs") for c in cands)


def test_resolve_zcode_missing_everything(sandbox, monkeypatch):
    monkeypatch.setattr(zc.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="zcode.cjs.*node") as ei:
        zc.resolve_zcode()
    assert isinstance(ei.value, zc.ZcodeNotFoundError)


def test_resolve_zcode_missing_cjs_only(sandbox, monkeypatch):
    monkeypatch.setattr(zc.shutil, "which", lambda name: r"C:\node\node.exe")
    with pytest.raises(RuntimeError, match="找不到 ZCode 基座程序"):
        zc.resolve_zcode()


def test_resolve_zcode_missing_node(sandbox, monkeypatch):
    _dist(sandbox.VENDOR_DIR)
    monkeypatch.setattr(zc.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="Node.js"):
        zc.resolve_zcode()
    node = _mk(zc.node_candidates()[0])                     # 工具目录里装过的 node
    assert zc.resolve_zcode()[0][0] == node
    assert os.path.basename(node) == ("node.exe" if os.name == "nt" else "node")


def test_resolve_zcode_rejects_cjs_without_builtin_table(sandbox, monkeypatch):
    cjs = _cjs(_mk(os.path.join(sandbox.VENDOR_DIR, *zc._DIST_REL, "zcode.cjs")))
    monkeypatch.setattr(zc.shutil, "which", lambda name: r"C:\node\node.exe")
    with pytest.raises(RuntimeError, match="zcode-builtin.json"):
        zc.resolve_zcode()
    _mk(zc.builtin_config_path(cjs))
    assert zc.resolve_zcode()[0][1] == cjs


@pytest.mark.parametrize("flat", [True, False])
def test_resolve_zcode_falls_back_to_offline_locations(sandbox, monkeypatch, flat):
    monkeypatch.setattr(zc.shutil, "which", lambda name: r"C:\node\node.exe")
    rel = ("zcode", "zcode.cjs") if flat else ("zcode", *zc._DIST_REL[1:], "zcode.cjs")
    cjs = _cjs(_mk(os.path.join(sandbox.OFFLINE_DIR, *rel)))
    _mk(zc.builtin_config_path(cjs))
    argv, desc = zc.resolve_zcode()
    assert argv[1] == cjs and "随包离线资产" in desc
    tool = _cjs(_mk(os.path.join(sandbox.APP_DIR, "offline_runtime", *rel)))       # 工具目录里下载的优先
    _mk(zc.builtin_config_path(tool))
    assert zc.resolve_zcode()[0][1] == tool
    _dist(sandbox.VENDOR_DIR)                                                  # vendor 的最优先
    assert zc.resolve_zcode()[0][1] == os.path.join(sandbox.VENDOR_DIR, *zc._DIST_REL, "zcode.cjs")


@pytest.mark.skipif(os.name != "nt", reason="垫片判据只在 Windows 上有意义")
def test_find_node_skips_cmd_shims(sandbox, monkeypatch):
    monkeypatch.setattr(zc.shutil, "which", lambda name: {"node.exe": None, "node": r"C:\npm\node.CMD"}[name])
    assert zc.find_node() == ""
    monkeypatch.setattr(zc.shutil, "which",
                        lambda name: {"node.exe": r"C:\node\node.exe", "node": r"C:\npm\node.CMD"}[name])
    assert zc.find_node() == r"C:\node\node.exe"


@pytest.mark.skipif(os.name != "nt", reason="PATH 上只认 node.exe 的那条判据是 Windows 的")
def test_find_node_prefers_executable_over_shim_on_path(sandbox, monkeypatch):
    monkeypatch.setattr(zc.shutil, "which", lambda name: r"C:\node\node.exe" if name == "node" else None)
    assert zc.find_node() == r"C:\node\node.exe"


def test_real_dev_layout_in_this_worktree():
    """源码树里构建过的话，真的常量要能直接定位到 fork 的产物（没构建过就跳过）。"""
    from src import app_state as st
    cjs = os.path.join(st.VENDOR_DIR, *zc._DIST_REL, "zcode.cjs")
    if not os.path.isfile(cjs):
        pytest.skip("vendor/zcode 还没构建")
    assert zc.find_zcode_cjs() == cjs
    assert os.path.isfile(zc.builtin_config_path(cjs))
    argv, _desc = zc.resolve_zcode()
    assert argv[1] == cjs and os.path.isfile(argv[0]) and os.path.basename(argv[0]).lower().startswith("node")
