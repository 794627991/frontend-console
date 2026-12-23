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
"""
import copy
import json
import logging
import os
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
    (("low", "high", "max"), "medium", "max", "low"),       # 没有同名档：取强度不高于它的最高档
    (("low", "high", "max"), "high", "", "high"),
    (("low", "high", "max"), "max", "", "max"),
    (("low", "high", "max"), "disabled", "", "low"),        # 没有 disabled：取最弱档
    (("low", "high", "max"), None, None, "max"),            # 没给目标：最高的非 disabled 档
    (("enabled",), "low", "", "enabled"),                   # 只有开关档：开了就是它
    (("disabled", "low", "high", "max"), "medium", "", "low"),
    (("disabled",), None, None, "disabled"),
    ((), None, "max", "enabled"),                           # 空集合按缺省两档
])
def test_zcode_level_mapping(values, want, default, out):
    assert zl.zcode_level(values, want, default) == out


def test_level_and_selection_follow_profile_and_thought(sandbox):
    assert zl.default_model_selection(ZHIPU) == {
        "providerId": PID["智谱"], "modelId": "glm-5.3-flash", "options": {"reasoningLevel": "enabled"}}
    assert zl.default_model_selection(ZHIPU, "glm-5.4")["modelId"] == "glm-5.4"
    assert zl.default_model_selection(ZHIPU, "glm-5.3-flash[1M]")["modelId"] == "glm-5.3-flash"   # 剥后缀
    assert zl.thought_level_for(ZHIPU) == "enabled"                 # 方案默认档 max → enabled
    assert zl.thought_level_for(ZHIPU, None, "disabled") == "disabled"
    assert zl.thought_level_for(ZHIPU, None, "medium") == "enabled"
    assert zl.model_levels(ZHIPU) == ("disabled", "enabled")
    low = copy.deepcopy(ZHIPU)
    low["settings"]["env"]["CLAUDE_CODE_EFFORT_LEVEL"] = "low"
    assert zl.thought_level_for(low) == "enabled"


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

    def broken(home):
        calls.append(home)
        raise OSError("disk")
    monkeypatch.setattr(sr, "sync_zcode_user_config", broken)
    info = zl.prepare_session("sk2", str(sandbox.proj), ZHIPU)
    assert calls == [info["home"]] and os.path.isdir(info["home"])     # home 建好之后才调
    assert info["skills_synced"] is False and info["env"]["HOME"] == info["home"]
    assert zl.prepare_session_env("sk2", str(sandbox.proj), ZHIPU)["HOME"] == info["home"]
    monkeypatch.setattr(sr, "sync_zcode_user_config", lambda home: None)      # 对齐不了：skills_repo 自己告过警
    assert zl.prepare_session("sk3", str(sandbox.proj), ZHIPU)["skills_synced"] is False
    seen = []
    monkeypatch.setattr(sr, "sync_zcode_user_config", lambda home: seen.append(home) or ["skills"])
    info = zl.prepare_session("sk4", str(sandbox.proj), ZHIPU)
    assert info["skills_synced"] is True and seen == [info["home"]]


def test_skills_sync_wraps_import_errors(sandbox, monkeypatch):
    import sys
    pkg = sys.modules["src.harness"]
    monkeypatch.setitem(sys.modules, "src.harness.skills_repo", None)        # 可裁剪的域不在：导入即失败
    monkeypatch.delattr(pkg, "skills_repo", raising=False)
    info = zl.prepare_session("sk5", str(sandbox.proj), ZHIPU)
    assert info["skills_synced"] is False and info["env"]["HOME"] == info["home"]   # 会话照常备齐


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
    assert specs["reasoningLevel"] == {"values": ["disabled", "enabled"], "map": zl.MAP_THINKING}
    assert specs["maxOutputTokens"] == {"max": 128000}
    # 窗口取方案存的原值（不钳到 Claude Code 的上限）；识图以方案那条的 vision 为准
    assert [r["config"]["properties"]["contextWindow"] for r in rules] == [1048576, 1000000, 1000000]
    assert [r["config"]["properties"]["inputFormat"]["supportsImage"] for r in rules] == [True, False, True]
    assert list(cfg["defaultModelSelection"]) == ["providerId", "modelId", "options"]
    assert cfg["defaultModelSelection"] == {
        "providerId": PID["智谱"], "modelId": "glm-5.3-flash", "options": {"reasoningLevel": "enabled"}}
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
    assert info["model"] == {"providerId": pid, "modelId": model, "options": {"reasoningLevel": "enabled"}}
    assert info["thought_level"] == "enabled" and info["provider_id"] == pid and info["via"] == "direct"
    assert doc["config"]["defaultModelSelection"] == info["model"] == zl.default_model_selection(prof, model, "max")


def test_selection_written_to_file_matches_query(sandbox):
    zl.prepare_session_env("s2", str(sandbox.proj), ZHIPU, "glm-5.3", "disabled")
    doc = _read(os.path.join(_session_dir(sandbox, "s2"), "provider_config.json"))
    assert doc["config"]["defaultModelSelection"] == zl.default_model_selection(ZHIPU, "glm-5.3", "disabled") \
        == {"providerId": PID["智谱"], "modelId": "glm-5.3", "options": {"reasoningLevel": "disabled"}}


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
    return zl.build_provider_config(ZHIPU, "glm-5.3-flash", "enabled")


def test_validator_accepts_generator_output_for_all_vendors(sandbox):
    for prof, model in ((ZHIPU, "glm-5.3-flash"), (DEEPSEEK, "deepseek-flash"), (KIMI, "kimi-k3")):
        assert zl.validate_provider_config(zl.build_provider_config(prof, model, "enabled")) == []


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
    (lambda d: d["config"]["defaultModelSelection"]["options"].update(reasoningLevel="max"), "档位"),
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
])
def test_map_static_check(expr, bad):
    assert bool(zl._map_issues(expr)) is bad, zl._map_issues(expr)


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
