# -*- coding: utf-8 -*-
"""会话按方案用对端点——HarnessSession 的启动路径与切换接口（多方案并存）。

用户令（2026-12-06）：填进去的每个方案里的任意模型，在任何会话里随时能切到用；
多个会话同时各用各家；一个会话同一时刻只用一家，子代理也用这一家的模型；
重试代理全程生效。

不起任何进程：subprocess.Popen 换成只记 argv 的替身，读进程输出的两个线程不跑，
角色目录（HARNESS_AGENTS_DIR）重定向进沙箱——真实的 ~/.claude/agents 一个字不碰。
方案表、settings.json、会话档案、启动文件全在测试隔离的沙箱里。钉住：

  · 启动配置（_launch_plan）：默认方案的会话端点跟全局 settings.json 现值、可以走
    压缩层；别的方案用自己的快照、不走压缩层；经代理与直连两种形态
  · --settings 覆盖文件 = 审计钩子 + 这个会话的端点 / 密钥 / 档位 / 窗口（同一个文件）
  · 别的方案的会话把角色定义随进程注入（--agents）：模型是这一家的、带它自己的
    窗口；不写全局角色目录；默认方案的会话不传 --agents，角色目录照旧
  · 进程结束时启动文件一起删
  · 切换接口（/set_model）：可以切到任一方案的任一模型；放不进目标窗口的拦住（409）
  · 模型清单按方案分组；新建会话可以指定方案
  · 三角色面板按方案读写：别的方案只动它自己的快照；默认方案走原来的全局 config
"""
import io
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import ai_providers as ap  # noqa: E402
from src.harness import claude_default as cd  # noqa: E402
from src.harness import launch_cfg as lc  # noqa: E402
from src.harness import roles as hr  # noqa: E402
from src.harness import routes as rt  # noqa: E402
from src.harness import session as sm  # noqa: E402
from src.net import proxy as px  # noqa: E402

KIMI = next(t for t in ap.PROVIDERS if t["id"] == "kimi")
OWN_PROXY = "http://127.0.0.1:37349"
SID = "a1b2c3d4e5f60718a1b2c3d4e5f60718"
SMALL = "kimi-k2.7-code"          # 256K 窗口
BIG = "kimi-k3"                   # 1M 窗口
_REAL_REVIVE = sm.HarnessSession.revive_if_dead    # boot 夹具会把它换成替身，单元测试要真的


def _win(mid):
    return next(m[1] for m in KIMI["models"] if m[0] == mid)


def _wiz(name, provider, base, key, slots, **extra):
    env = {"ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": key}
    env.update(slots)
    prof = {"name": name, "settings": {"env": env}, "provider": provider}
    prof.update(extra)
    return prof


def _two_vendors(e, kimi_extra=None):
    """默认方案「智谱」的快照存着自家代理入口（代理运行期保存的方案都这样）；
    「Kimi」是别的方案。"""
    profs = [
        _wiz("智谱", "bigmodel", OWN_PROXY, "sk-glm",
             {"ANTHROPIC_MODEL": "glm-5.3",
              "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.4",
              "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}),
        _wiz("Kimi", "kimi", KIMI["base_url"], "sk-kimi",
             {"ANTHROPIC_MODEL": BIG,
              "ANTHROPIC_DEFAULT_OPUS_MODEL": BIG,
              "ANTHROPIC_DEFAULT_HAIKU_MODEL": "kimi-k2.6"}, **(kimi_extra or {})),
    ]
    e.profiles.write_text(json.dumps({"profiles": profs, "active": "智谱"},
                                     ensure_ascii=False), encoding="utf-8")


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


def _roles(section):
    """只换 config.json 的 harness_roles 节（不动的键留着）。"""
    from src import app_state as st
    cur = hr.roles_cfg()
    cur.update(section)
    ok, err = st.cfg_commit(lambda d: d.__setitem__("harness_roles", cur))
    assert ok, err


@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会换掉能力表里的代理：用例后原样恢复。"""


@pytest.fixture(autouse=True)
def _own_config(tmp_path, monkeypatch):
    """本文件用自己的 config.json，不读也不写别人的：全量里有几个存量测试文件在模块
    加载时直接改 app_state.CONFIG_FILE 且不恢复（test_roles_routing / test_audit_boundary
    / test_bg_hold / test_bg_shells_route），不钉的话这里写进去的节会留在它们的临时
    文件里，排在后面的测试文件就读到了。"""
    from src import app_state as st
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(cfg))


class _Proc(object):
    pid = 4242

    def poll(self):
        return 0


@pytest.fixture
def boot(tmp_path, monkeypatch):
    """启动一个会话所需的全部替身。返回的命名空间里 argv 记着每次 Popen 的参数。"""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    agents = tmp_path / "agents"
    monkeypatch.setenv("HARNESS_AGENTS_DIR", str(agents))
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    monkeypatch.setattr(px, "ensure_direct_if_proxy_down", lambda why: False)
    monkeypatch.setattr(px, "saved_direct_url",
                        lambda: "https://glm-direct.example.com/anthropic")
    monkeypatch.setattr(sm, "_resolve_claude_exe", lambda: ("claude.exe", False))
    monkeypatch.setattr(sm, "_trust_workspace", lambda cwd: None)
    monkeypatch.setattr(rt, "_ensure_gc", lambda: None)
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", lambda self, fresh=False: True)
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: None)
    # 全局 settings.json（沙箱里的那份）：默认方案那一家。三档解析（roles._tier_env）
    # 与「现值」（session._read_live_env）读的都是它
    live = {"ANTHROPIC_BASE_URL": "https://live.example.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": "sk-live", "ANTHROPIC_MODEL": "glm-5.3",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.4",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}
    (home / ".claude" / "settings.json").write_text(json.dumps({"env": live}),
                                                    encoding="utf-8")
    # 三档解析读哪份 settings 也钉死到沙箱里的这份——不让别的测试文件留在进程里的
    # HARNESS_TIER_SETTINGS 决定这里的结果
    monkeypatch.setenv("HARNESS_TIER_SETTINGS", str(home / ".claude" / "settings.json"))
    monkeypatch.setattr(sm, "_read_live_env", lambda: dict(live))
    ns = types.SimpleNamespace(tmp=tmp_path, home=home, agents=agents, argv=[], live=live,
                               route_calls=[], entry={},
                               profiles=tmp_path / "profiles.json", sids=())
    route_calls, entry = ns.route_calls, ns.entry

    def _route_entry(tag, resolver=None, allow_bili=True):
        route_calls.append((tag, allow_bili))
        if entry.get("on"):
            return (entry["url"], entry["token"]), ""
        return None, "测试里不起代理"

    monkeypatch.setattr(px, "route_entry", _route_entry)

    def _popen(argv, **kw):
        ns.argv.append(list(argv))
        return _Proc()

    monkeypatch.setattr(sm.subprocess, "Popen", _popen)
    monkeypatch.setattr(sm.HarnessSession, "_reader_loop", lambda self: None)
    monkeypatch.setattr(sm.HarnessSession, "_drain_stderr", lambda self: None)
    # 会话启动会给 AI 拼文档环境（doc_tools.build_env）：离线资源的落点指到沙箱里。
    # 它原先只算路径不写盘，2026-12-07 起会在把路径交给会话之前补放 LibreOffice 自带的
    # 运行库（res_boot.applocal_crt）——用真的落点就写到了用户真实的工具目录里
    # （conftest 的 tool_dir_write_guard 会当场拦下）
    from src.doc import doc_tools as _dt
    monkeypatch.setattr(_dt, "runtime_root", lambda: str(tmp_path / "offline_runtime"))
    cd._last_applied_profile["name"] = None
    _cfg({"harness_vision": {"enabled": False, "model": "glm-5.3-flash"},
          "harness_roles": None})
    yield ns
    cd._last_applied_profile["name"] = None
    with sm._sessions_lock:
        for sid in [s for s in list(sm._sessions)
                    if s.startswith(SID[:8]) or s in ns.sids]:
            sm._sessions.pop(sid, None)


def _after(argv, flag):
    assert flag in argv, argv
    return argv[argv.index(flag) + 1]


def _launch_file(kind):
    from src import app_state as st
    return os.path.join(st.STATE_DIR, "harness_ask", "%s_%s.json" % (SID[:16], kind))


def _load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- 启动配置

def test_launch_plan_follows_the_session_vendor(boot):
    """默认方案的会话：端点以全局 settings.json 现值为准（快照里存的是代理入口，
    那不是端点）；别的方案：用自己的快照。压缩层只给默认方案的会话。"""
    _two_vendors(boot)
    other = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    plan = other._launch_plan()
    assert plan["via"] == "direct" and plan["name"] == "Kimi"
    env = plan["env"]
    assert env["ANTHROPIC_BASE_URL"] == KIMI["base_url"]
    assert env["ANTHROPIC_AUTH_TOKEN"] == "sk-kimi" and env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_MODEL"] == BIG
    assert env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == str(_win(BIG))
    # 默认方案的会话：跟全局 settings.json 现值，不看快照里的代理入口
    dflt = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    env = dflt._launch_plan()["env"]
    assert env["ANTHROPIC_BASE_URL"] == boot.live["ANTHROPIC_BASE_URL"]
    assert env["ANTHROPIC_AUTH_TOKEN"] == "sk-live"
    assert env["ANTHROPIC_MODEL"] == "glm-5.3"
    assert boot.route_calls == [(lc.tag_of("Kimi"), False), (lc.tag_of("智谱"), True)]


def test_launch_plan_uses_the_tag_stored_on_the_profile(boot):
    """入口地址里的标签取方案自己存的那个（route_tag），不是现名的摘要（2026-12-07 审计）。

    方案改过名之后，起会话拼出来的入口与改名前是同一个：改名之前起的会话进程入口里
    带的也是它，代理照样认得出——不然改个名字，在跑的会话就被回 502。没存标签的方案
    （升级前的方案表）按名字派生，与旧版一样；手改进了不该进的字符的不认。"""
    _two_vendors(boot)
    d = _read_profiles(boot)
    kimi = next(p for p in d["profiles"] if p["name"] == "Kimi")
    kimi["route_tag"] = "renamed001"
    assert lc.tag_of("Kimi") != "renamed001"                 # 对照：两者不是恰好相等
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")

    def relaunch():
        with open(boot.profiles, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        boot.route_calls.clear()
        assert s._launch_plan()["name"] == "Kimi"
        return list(boot.route_calls)

    assert relaunch() == [("renamed001", False)]
    kimi["route_tag"] = "bad tag!"
    assert relaunch() == [(lc.tag_of("Kimi"), False)]
    kimi.pop("route_tag")
    assert relaunch() == [(lc.tag_of("Kimi"), False)]


def test_launch_plan_through_the_proxy_and_when_it_is_missing(boot):
    _two_vendors(boot)
    entry_url = OWN_PROXY + "/r/" + lc.tag_of("Kimi")
    boot.entry.update(on=True, url=entry_url, token="entry-secret")
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    plan = s._launch_plan()
    assert plan["via"] == "route" and plan["why"] == ""
    # 经代理：入口地址 + 入口令牌；这一家自己的密钥不进会话进程
    assert plan["env"]["ANTHROPIC_BASE_URL"] == entry_url
    assert plan["env"]["ANTHROPIC_AUTH_TOKEN"] == "entry-secret"
    assert plan["env"]["ANTHROPIC_API_KEY"] == ""
    assert "sk-kimi" not in json.dumps(plan["env"])
    # 代理给不出入口：直连这一家，原因带给用户
    boot.entry["on"] = False
    plan = s._launch_plan()
    assert plan["via"] == "direct" and plan["why"] == "测试里不起代理"
    assert plan["env"]["ANTHROPIC_BASE_URL"] == KIMI["base_url"]


def test_launch_plan_never_reads_a_missing_profile(boot):
    """从没建过方案（直接手填 settings.json 的机器）与方案被删了：没有启动配置。"""
    assert sm.HarnessSession(SID, model="x")._launch_plan() is None
    _two_vendors(boot)
    gone = sm.HarnessSession(SID, model="x", conn="已删除")
    assert gone._launch_plan() is None and gone._role_scope() is None


def test_a_session_that_named_the_default_vendor_is_a_default_session(boot):
    """显式选的正好是默认那一家：与没选过一致——端点仍以全局 settings.json 现值为准，
    角色配置走全局那一份。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, model="glm-5.3", conn="智谱")
    assert s._launch_plan()["env"]["ANTHROPIC_BASE_URL"] == boot.live["ANTHROPIC_BASE_URL"]
    assert s._role_scope() is None


# ---------------------------------------------------------------- 启动文件

def test_start_puts_everything_the_process_needs_in_the_settings_file(boot):
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG + "[1M]", conn="Kimi")
    s.start()
    argv = boot.argv[0]
    p = _after(argv, "--settings")
    assert os.path.normpath(p) == os.path.normpath(_launch_file("launch"))
    cfg = _load(p)
    assert cfg["env"]["ANTHROPIC_BASE_URL"] == KIMI["base_url"]
    assert cfg["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-kimi"
    # 模型名在 argv 与 env 里都剥掉窗口后缀；窗口按模型下发
    assert _after(argv, "--model") == BIG
    assert cfg["env"]["ANTHROPIC_MODEL"] == BIG
    assert cfg["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == str(_win(BIG))
    # 角色开关关着：没有角色定义可注入
    assert "--agents" not in argv and argv.count("--settings") == 1
    assert s._env_fp == s._launch["fp"]
    s._audit_settings_cleanup()
    assert not os.path.exists(p) and s._audit_settings_path is None


def test_audit_hook_rides_in_the_same_settings_file(boot):
    """一个进程只能带一个 --settings：审计钩子与本会话的端点写在同一个文件里。"""
    _two_vendors(boot)
    _roles({"enabled": True, "audit_mode": "auto"})
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=SMALL, conn="Kimi")
    assert s._audit_state() is not None          # 形态 mid：中档，审计在场
    s.start()
    argv = boot.argv[0]
    cfg = _load(_after(argv, "--settings"))
    assert cfg["hooks"]["PreToolUse"][0]["matcher"] == "Edit|Write|MultiEdit|NotebookEdit"
    assert cfg["env"]["ANTHROPIC_BASE_URL"] == KIMI["base_url"]
    assert cfg["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == str(_win(SMALL))


def test_start_injects_the_roles_of_that_vendor(boot):
    """别的方案的会话：设计者 / 审计者随进程注入（--agents），模型是这一家的；
    通用子代理走 env；全局角色目录一个字不写。"""
    _two_vendors(boot, {"harness_roles": {"designer_model": "kimi-k2.6",
                                          "subagent_model": "kimi-k3.1-pro"}})
    _roles({"enabled": True, "designer_model": "glm-5.4"})
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    s.start()
    argv = boot.argv[0]
    agents_p = _after(argv, "--agents")
    defs = _load(agents_p)
    assert set(defs) == {"designer", "reviewer"}
    assert defs["designer"]["model"] == "kimi-k2.6"   # 这一家的，不是全局 config 里默认方案的
    assert defs["reviewer"]["model"] == BIG           # 没指定：这一家的重档
    assert defs["designer"]["autoCompactWindow"] == _win("kimi-k2.6")
    assert defs["reviewer"]["autoCompactWindow"] == _win(BIG)
    assert isinstance(defs["designer"]["tools"], list) and "Edit" in defs["designer"]["tools"]
    assert "Read" in defs["reviewer"]["tools"] and "Edit" not in defs["reviewer"]["tools"]
    assert defs["designer"]["description"] and defs["designer"]["prompt"]
    env = _load(_after(argv, "--settings"))["env"]
    assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == "kimi-k3.1-pro"
    assert s._injected_agents == {"designer": "kimi-k2.6", "reviewer": BIG}
    # 全局角色目录（所有会话与终端里的 claude 共用的那个）没被这个会话动过
    assert not boot.agents.exists() or os.listdir(boot.agents) == []
    # 进程结束：两个启动文件一起删
    settings_p = _after(argv, "--settings")
    s._audit_settings_cleanup()
    assert not os.path.exists(agents_p) and not os.path.exists(settings_p)
    assert s._agents_path is None


def test_start_keeps_the_global_agents_dir_for_the_default_vendor(boot):
    """默认方案的会话不传 --agents：角色定义照旧装进全局目录，模型按全局 config 解析。"""
    _two_vendors(boot)
    _roles({"enabled": True, "designer_model": "glm-5.3"})
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    assert "--agents" not in boot.argv[0] and s._injected_agents == {}
    names = sorted(os.listdir(boot.agents))
    assert "designer.md" in names and "reviewer.md" in names
    with open(os.path.join(boot.agents, "designer.md"), encoding="utf-8") as f:
        assert "model: glm-5.3\n" in f.read()
    with open(os.path.join(boot.agents, "reviewer.md"), encoding="utf-8") as f:
        assert "model: glm-5.4\n" in f.read()


def test_roles_disabled_adds_no_agents_file(boot):
    _two_vendors(boot, {"harness_roles": {"designer_model": "kimi-k2.6"}})
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    s.start()
    assert "--agents" not in boot.argv[0]
    assert hr.agents_definitions(BIG, {"cfg": {"enabled": False}, "env": {}, "models": []}) == {}


def test_window_suffix_never_reaches_the_subagent_definition(boot):
    _two_vendors(boot, {"harness_roles": {"designer_model": "kimi-k2.6[1M]"}})
    _roles({"enabled": True})
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    s.start()
    assert _load(_after(boot.argv[0], "--agents"))["designer"]["model"] == "kimi-k2.6"


def test_subagent_window_is_not_declared_when_it_is_too_small(boot):
    """官方要求 autoCompactWindow 不小于 100000：窗口取不到或更小就不写这个键。"""
    prof = {"name": "Kimi", "settings": {"env": {}}, "provider": "kimi",
            "models": [{"id": "tiny", "ctx": 32000, "vision": None}, {"id": "mid", "ctx": 200000}],
            "harness_roles": {"designer_model": "tiny", "reviewer_model": "mid"}}
    _roles({"enabled": True})
    defs = hr.agents_definitions("mid", hr.role_scope(prof, {}))
    assert "autoCompactWindow" not in defs["designer"]
    assert defs["reviewer"]["autoCompactWindow"] == 200000


def test_subagent_window_is_found_when_the_table_ids_carry_a_window_suffix(boot):
    """对抗审计（2026-12-06）SES-P2：模型表的 id 自带 [1M] 时，窗口表的键原先跟着带后缀，
    查它的地方用的却是剥过后缀的裸名——永远查不中，子代理的 autoCompactWindow 一个都
    下发不了，小窗口的子代理涨到供应商报错才被动压缩。"""
    prof = {"name": "Kimi", "settings": {"env": {}}, "provider": "kimi",
            "models": [{"id": "big[1M]", "ctx": 1048576}, {"id": "Kimi-K2.6[1m]", "ctx": 262144}],
            "harness_roles": {"designer_model": "big[1M]", "reviewer_model": "Kimi-K2.6"}}
    _roles({"enabled": True})
    scope = hr.role_scope(prof, {})
    assert set(scope["window"]) == {"big", "kimi-k2.6"}
    defs = hr.agents_definitions("big[1M]", scope)
    assert defs["designer"]["model"] == "big" and defs["designer"]["autoCompactWindow"] == lc.CLI_WINDOW_MAX
    assert defs["reviewer"]["model"] == "Kimi-K2.6" and defs["reviewer"]["autoCompactWindow"] == 262144


def test_subagent_window_is_capped_at_the_cli_limit():
    """Claude Code 认的窗口上限是十进制 1000000。--agents 里的 autoCompactWindow 超过它，
    整份配置被拒（Invalid --agents configuration: … Too big），进程启动即退、会话起不来
    （2026-12-06 真机实锤：Kimi 方案的窗口表里是 1048576）。模型表的出口已经钳住，这里
    把窗口表直接塞一个超限值，钉住 agents_definitions 自己那一道钳制也在——两道各管
    各的，少了任何一道，超限的窗口都能走到 --agents 里。上限内的窗口原样下发。"""
    assert lc.CLI_WINDOW_MAX == 1000000

    def _defs(win):
        scope = {"cfg": {"enabled": True, "designer_model": "k", "reviewer_model": "k"},
                 "env": {}, "models": ["k"], "window": {"k": win}}
        d = hr.agents_definitions("k", scope)
        return d["designer"]["autoCompactWindow"], d["reviewer"]["autoCompactWindow"]

    assert _defs(2097152) == (lc.CLI_WINDOW_MAX, lc.CLI_WINDOW_MAX)
    assert _defs(lc.CLI_WINDOW_MAX) == (lc.CLI_WINDOW_MAX, lc.CLI_WINDOW_MAX)
    assert _defs(500000) == (500000, 500000)


# ---------------------------------------------------------------- 热更与启动文件

def test_revive_starts_a_fresh_process_only_when_asked(boot, monkeypatch):
    """对抗审计（2026-12-06）SES-P2：刚起来、还没拿到 claude 会话号的会话，进程被配置
    热更 kill 之后原来救不回（复活要求有会话号）——报「请重发」，重发又被接口层以
    「会话已失效」挡回，只能新建。我们自己杀的进程由我们拉回来：没有可续的上下文就
    开新的（fresh=True）。接口层用户主动发消息的那条路不带它：会话自己死的、没有上下文
    可续时如实报失效，不悄悄开一个新会话把消息发出去。"""
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.alive, s.session_id = False, None
    started = []
    monkeypatch.setattr(sm.HarnessSession, "start", lambda self: started.append(self))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", _REAL_REVIVE)
    assert s.revive_if_dead() is False and started == []
    assert s.revive_if_dead(fresh=True) is True and started == [s]
    s.alive = False
    s.session_id = "sess-1"
    assert s.revive_if_dead() is True and started == [s, s]      # 有会话号：原来就能续


def test_config_hot_reload_brings_the_process_back_even_without_a_session_id(boot, monkeypatch):
    """热更那一下（配置指纹变了）必须带 fresh：否则刚起的会话被 kill 之后就死了。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    s.alive, s.busy, s.session_id = True, False, None
    s._env_fp = "stale"                  # 启动时记的指纹：与现在的配置对不上
    revived = []
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: revived.append(fresh) or True)
    sm.HarnessSession.send_message(s, "hi")
    assert revived == [True], "热更 kill 之后复活要带 fresh=True（没有会话号也得拉起来）"


def test_a_session_that_starts_on_a_direct_link_says_why_once(boot, monkeypatch):
    """对抗审计（2026-12-06）SES-P3：代理被手动停了 / 端口被占时，会话第一次起来就是直连
    ——原先只有「运行中从经代理变成直连」才提示，首发直连谁都不说，用户不知道这个会话
    没有自动重试。提示放在 start() 里：第一次启动与配置热更后重启走同一条。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    notes = []
    monkeypatch.setattr(s, "emit", lambda ev: notes.append(ev))
    s.start()
    assert s._launch["via"] == "direct" and s._launch["why"] == "测试里不起代理"
    assert len(notes) == 1 and notes[0]["kind"] == "sysnote"
    assert "重试代理" in notes[0]["text"] and "测试里不起代理" in notes[0]["text"]
    s._audit_settings_cleanup()
    s.alive = False
    s.start()                                       # 还是直连：不重复说
    assert len(notes) == 1
    # 识图后台会话不发（它的提示没人看）
    v = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    v.is_vision = True
    vnotes = []
    monkeypatch.setattr(v, "emit", lambda ev: vnotes.append(ev))
    v.start()
    assert vnotes == []
    v._audit_settings_cleanup()


def test_a_session_started_behind_the_compaction_layer_leaves_it_once_it_stops(boot, monkeypatch):
    """收尾审计（2026-12-06）判「压缩层停了之后，按压缩链入口启动的会话打死端口、无自愈」
    ——拿测试核这条。压缩层在跑时默认方案的会话入口是压缩链
    （…/bili/http://127.0.0.1:37349/r/<标签>），写在它的启动文件里；压缩层停了（用户关掉
    压缩、或它崩了）之后，这个会话下一条消息发送前会重算配置：入口换成不带压缩层的
    地址、指纹跟着变，进程被换掉——不会去连那个死端口，只是不声张。"""
    _two_vendors(boot)
    tag = lc.tag_of("智谱")
    boot.entry.update(on=True, token="entry-secret",
                      url="http://127.0.0.1:%d/bili/http://127.0.0.1:%d/r/%s"
                           % (px.BILI_PORT, px.LISTEN_PORT, tag))
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    assert "/bili/" in s._launch["env"]["ANTHROPIC_BASE_URL"]
    assert s._launch["env"]["DISABLE_AUTO_COMPACT"] == "1"       # 入口在压缩链上：CLI 自带压缩关掉
    # 压缩层停了：代理给出的入口变回不带压缩层的直链
    boot.entry.update(url="http://127.0.0.1:%d/r/%s" % (px.LISTEN_PORT, tag))
    s.alive, s.busy, s.session_id = True, False, "sess-1"
    killed, relaunched = [], []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: killed.append(1))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: relaunched.append(fresh) or True)
    sm.HarnessSession.send_message(s, "hi")
    assert killed == [1] and relaunched == [True], "压缩层停了之后下一条消息要换进程，不能接着连死端口"
    plan = s._launch_plan()
    assert "/bili/" not in plan["env"]["ANTHROPIC_BASE_URL"]
    assert plan["env"]["DISABLE_AUTO_COMPACT"] == ""


def test_an_idle_session_whose_vendor_was_deleted_comes_back_on_the_default_one(boot, monkeypatch):
    """收尾审计（2026-12-06）：会话用的方案被删了，进程还活着的会话在下次发送时回落默认
    方案（_reconcile_model_with_live）；**闲置**的会话（工具重启过、或进程被回收了）不走
    那一段——拉起来的进程读全局 settings.json，命令行里却还带着已删方案的模型名，默认
    那一家不认这个名字就是 400，档案里的方案名也一直不自愈。复活前也先核一遍。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    d = _read_profiles(boot)
    d["profiles"] = [p for p in d["profiles"] if p["name"] != "Kimi"]
    boot.profiles.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    s.alive, s.session_id = False, "sess-1"
    notes = []
    monkeypatch.setattr(s, "emit", lambda ev: notes.append(ev))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", _REAL_REVIVE)
    assert s.revive_if_dead() is True
    assert s.conn is None and s.model == "glm-5.3"       # 回到默认方案的默认模型
    assert BIG not in " ".join(boot.argv[-1]), "命令行里还带着已删方案的模型名"
    assert s._launch["name"] == "智谱"                   # 启动配置按默认方案算
    assert any(n["kind"] == "model_switched" and "已被删除" in n["text"] for n in notes)


def test_launch_files_left_by_a_killed_process_are_swept_at_the_next_start(boot):
    """对抗审计（2026-12-06）SES-P2：--settings 覆盖文件（里面是这一家的密钥或入口令牌）
    与 --agents 角色定义正常随 kill 删；进程被强杀 / 崩溃 / 关机时就留在数据目录里，
    会话删了也没人清。下次起跑扫一遍：只删本进程起跑之前就在的、且是本模块命名的。"""
    from src import app_state as st
    d = os.path.join(st.STATE_DIR, "harness_ask")
    os.makedirs(d, exist_ok=True)

    def _mk(name, before_boot):
        """before_boot=True：文件的时间拨到**本进程起跑之前**（= 上次运行留下的）。锚点是
        session._PROC_BOOT 而不是「现在往前推 N 秒」——全量跑到这里时测试进程可能已经
        活了好几分钟，按「60 秒前」造的文件会被正确地判成本进程写的（第一版就这么在全量
        里红过）。"""
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write("{}")
        if before_boot:
            t = sm._PROC_BOOT - 600
            os.utime(p, (t, t))
        return p
    stale = [_mk("f" * 16 + "_launch.json", True),           # 上次运行留下的覆盖文件
             _mk("1" * 16 + "_agents.json", True),
             _mk("2" * 16 + "_launch.json.123.456.tmp", True)]   # 写了一半的
    keep = [_mk("3" * 16 + ".json", True),                   # askmcp 的配置：同样更早，但不归这里管
            _mk(SID[:16] + "_launch.json", False),           # 本进程刚写的：活会话正在用
            _mk("notes_launch.json", True),                  # 不是会话号的命名
            _mk("4" * 16 + "_launch.json.txt", True)]
    assert sm.sweep_launch_files() == 3
    assert not any(os.path.exists(p) for p in stale)
    assert all(os.path.exists(p) for p in keep)
    assert sm.sweep_launch_files() == 0
    # 接线：回收线程起线程时先扫一遍（worker 起跑后第一次有会话才走到，不占启动关键路径）
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with io.open(os.path.join(root, "src", "harness", "lifecycle.py"), "r", encoding="utf-8-sig") as f:
        src = f.read()
    assert "sweep_launch_files()\n" in src and src.index("sweep_launch_files()") < src.index("while True:")


# ---------------------------------------------------------------- 角色作用域

def test_role_scope_takes_model_keys_from_the_profile_only():
    """作用域：模型键取那一家的方案快照；开关、分级线、audit_mode 是全局的；
    全局 config 里的模型键是默认方案的，不带进来。"""
    _cfg({"harness_roles": {"enabled": True, "designer_model": "glm-5.4",
                            "l2_max_lines": 77, "audit_mode": "warn"}})
    prof = _wiz("Kimi", "kimi", KIMI["base_url"], "sk-kimi", {"ANTHROPIC_MODEL": BIG},
                harness_roles={"designer_model": "kimi-k2.6", "subagent_model": "kimi-k3.1-pro",
                               "l2_max_lines": 999})
    scope = hr.role_scope(prof, {"ANTHROPIC_DEFAULT_OPUS_MODEL": BIG,
                                 "ANTHROPIC_DEFAULT_HAIKU_MODEL": "kimi-k2.6",
                                 "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "1048576"})
    assert scope["cfg"]["designer_model"] == "kimi-k2.6"
    assert "light_model" not in scope["cfg"] and "reviewer_model" not in scope["cfg"]
    assert scope["cfg"]["l2_max_lines"] == 77 and scope["cfg"]["audit_mode"] == "warn"
    assert scope["cfg"]["enabled"] is True
    assert scope["subagent"] == "kimi-k3.1-pro"
    assert {"kimi-k3", "kimi-k2.6", "kimi-k3.1-pro"} <= set(scope["models"])
    assert scope["window"]["kimi-k3"] == _win(BIG)


def test_subagent_without_a_choice_follows_the_vendor_slot():
    prof = _wiz("Kimi", "kimi", KIMI["base_url"], "sk-kimi",
                {"CLAUDE_CODE_SUBAGENT_MODEL": "kimi-k2.6[1M]"})
    assert hr.role_scope(prof, {})["subagent"] == "kimi-k2.6"
    assert hr.role_scope(prof, {"CLAUDE_CODE_SUBAGENT_MODEL": BIG})["subagent"] == BIG


def test_roles_are_resolved_against_the_session_vendor(boot):
    """形态判定与两个专职代理的模型都按会话所属那一家算。"""
    _two_vendors(boot)
    _roles({"enabled": True, "designer_model": "glm-5.4", "reviewer_model": "glm-5.4"})
    env = {"ANTHROPIC_DEFAULT_OPUS_MODEL": BIG, "ANTHROPIC_DEFAULT_HAIKU_MODEL": "kimi-k2.6"}
    prof = lc.find_profile("Kimi")
    scope = hr.role_scope(prof, env)
    # 全局三档是智谱的模型名，拿它判 Kimi 的模型永远匹配不上 → 兜底 mid；
    # 作用域里按 Kimi 自己的三档判
    assert hr.roles_mode(BIG) == "mid"
    assert hr.roles_mode(BIG, scope) == "heavy"
    assert hr.roles_mode("kimi-k2.6", scope) == "light"
    # 全局 config 里指定的设计者 / 审计者是智谱的模型，不在 Kimi 的表里：回退 Kimi 的重档
    assert hr.resolve_agent_models(scope=scope) == (BIG, BIG)
    # 这一家的方案快照里指定了：用它
    prof["harness_roles"] = {"designer_model": "kimi-k2.6"}
    scope = hr.role_scope(prof, env)
    assert hr.resolve_agent_models(scope=scope) == ("kimi-k2.6", BIG)
    # 引导词（轻主力词）里写的两个专职代理模型名是这一家的
    text = hr.roles_bridge_text("kimi-k2.6", scope)
    assert "任务分级" in text and "glm-5.4" not in text
    assert "设计者 designer（%s）" % "kimi-k2.6" in text
    assert "审计者 reviewer（%s）" % BIG in text


def test_subagent_model_falls_back_when_it_is_not_in_the_vendor(boot):
    """方案指定的通用子代理模型不在它的模型表里：回退重档，不带坏名字启动。"""
    _two_vendors(boot, {"harness_roles": {"subagent_model": "glm-5.4"}})
    lc._WARNED.clear()
    prof = lc.find_profile("Kimi")
    assert lc._subagent_override(prof) == BIG
    assert lc.launch_env(prof, BIG, via="direct")["CLAUDE_CODE_SUBAGENT_MODEL"] == BIG
    prof["harness_roles"] = {"subagent_model": "kimi-k3.1-pro"}
    assert lc.launch_env(prof, BIG, via="direct")["CLAUDE_CODE_SUBAGENT_MODEL"] \
        == "kimi-k3.1-pro"
    prof["harness_roles"] = {}
    assert "CLAUDE_CODE_SUBAGENT_MODEL" not in lc.launch_env(prof, BIG, via="direct")


# ---------------------------------------------------------------- 切换接口

@pytest.fixture
def client(boot):
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    return app.test_client()


def _put(model, conn=None):
    s = sm.HarnessSession(SID, model=model, conn=conn)
    with sm._sessions_lock:
        sm._sessions[SID] = s
    return s


_EDGE = int(_win(SMALL) * 0.97)      # 容量预检的线：已用 ≥ 目标窗口 × 0.97 就拦


@pytest.mark.parametrize("used,blocked", [
    (250000, False),        # 已用 244K，256K 的窗口放得进
    (_EDGE - 1, False),     # 线的下沿之下
    (_EDGE, True),          # 刚到线：拦住
    (300000, True),         # 已用 293K 放不进 256K
])
def test_switching_to_a_small_window_model_is_blocked(boot, client, monkeypatch, used, blocked):
    _two_vendors(boot)
    s = _put("glm-5.3")
    s.session_id = "sess-1"
    monkeypatch.setattr(rt, "_session_ctx_used", lambda s: (used, 0, False))
    r = client.post("/api/harness/set_model", json={"sid": SID, "model": SMALL, "conn": "Kimi"})
    j = r.get_json()
    if blocked:
        assert r.status_code == 409 and j["ok"] is False and j["over"] is True
        assert j["used"] == used and j["window"] == _win(SMALL)
        assert j["model"] == SMALL and j["conn"] == "Kimi" and "先 /compact 压缩" in j["err"]
        assert s.model == "glm-5.3" and s.conn is None       # 没切
    else:
        assert r.status_code == 200 and j["ok"], j
        assert s.model == SMALL and s.conn == "Kimi"
        assert j["window"] == _win(SMALL)


def test_switch_takes_the_session_to_another_vendor(boot, client):
    _two_vendors(boot)
    s = _put("glm-5.3")
    body = {"sid": SID, "model": BIG, "conn": "Kimi"}
    j = client.post("/api/harness/set_model", json=body).get_json()
    assert j["ok"] and j["model"] == BIG and j["conn"] == "Kimi"
    assert s.model == BIG and s.conn == "Kimi" and s.scheme == "Kimi"
    # 已在用它：幂等（也让「切回当前模型」不被容量预检拦住）
    s.session_id = "sess-1"
    j = client.post("/api/harness/set_model", json=body).get_json()
    assert j["ok"] and j["model"] == BIG and j["conn"] == "Kimi"


def test_switching_model_right_after_the_process_starts_keeps_it_alive(boot, client, monkeypatch):
    """收尾审计（2026-12-06）：进程刚起、还没拿到 claude 会话号的那一两秒里切换模型——
    进程是我们自己杀的，原来却因为「没有会话号」不拉回来，会话就此死透，下一条消息被
    「会话已失效」挡回。配置热更那几处都带 fresh=True，切模型同款。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    s.alive, s.session_id = True, None                   # 刚起：进程在，会话号还没回来
    killed, relaunched = [], []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: killed.append(1))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: relaunched.append(fresh) or True)
    j = client.post("/api/harness/set_model", json={"sid": SID, "model": BIG, "conn": "Kimi"}).get_json()
    assert j["ok"], j
    assert killed == [1]
    assert relaunched == [True], "我们自己杀的进程要拉回来——没有会话号也起（fresh=True）"
    # 本来就不在跑的会话（闲置、没起过）：切模型只是记账，不替用户把进程拉起来
    s.alive, s.session_id = False, None
    killed.clear()
    relaunched.clear()
    j = client.post("/api/harness/set_model",
                    json={"sid": SID, "model": "glm-5.3"}).get_json()
    assert j["ok"], j
    assert killed == [] and relaunched == []


def test_sessions_and_ctx_carry_the_warn_line_of_each_vendor(boot, client):
    """收尾审计（2026-12-06）：方案自己设了压缩阈值时，预警线要落到它前面——会话列表的
    每一项与 /ctx 都把「压缩基准 + 预警线」下发给前端（前端 _hgWarnPct 是同一套规则）。
    没设的方案给默认的那一对（90 / 80）。"""
    _two_vendors(boot)
    d = _read_profiles(boot)
    for p in d["profiles"]:
        if p["name"] == "Kimi":
            p["settings"]["env"][lc.PCT_KEY] = "75"
    boot.profiles.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    s = _put(BIG, conn="Kimi")
    s.session_id = "sess-1"
    me = next(x for x in client.get("/api/harness/sessions").get_json()["sessions"] if x["sid"] == SID)
    assert me["compactPct"] == 75 and me["warnPct"] == 70 and me["ctxWindow"] == _win(BIG)
    j = client.get("/api/harness/ctx?sid=" + SID).get_json()
    assert j["compactPct"] == 75 and j["warnPct"] == 70
    # 默认方案（没设）：90 / 80
    s.conn = None
    s.model = "glm-5.3"
    me = next(x for x in client.get("/api/harness/sessions").get_json()["sessions"] if x["sid"] == SID)
    assert me["compactPct"] == 90 and me["warnPct"] == 80
    j = client.get("/api/harness/ctx?sid=" + SID).get_json()
    assert j["compactPct"] == 90 and j["warnPct"] == 80
    # 进程还没起来（没有会话号）时也带：前端画空环时就该知道这一条线
    s.session_id = None
    assert client.get("/api/harness/ctx?sid=" + SID).get_json()["warnPct"] == 80


def test_session_card_used_is_per_request_not_turn_total(boot, client):
    """2026-12-06 用户实锤「容量卡 1.0M/1M（96%）假满」：会话卡下发的已用量只认单次
    请求口径。result 帧的 usage 是整回合各次请求的累加（两次请求 507620 + 507821 =
    1015441），原来拿它当便宜读数，会话卡跟着「窗口快满了」假预警。"""
    _two_vendors(boot)
    s = _put(BIG, conn="Kimi")
    s.session_id = "sess-1"
    s.last_result = {"usage": {"input_tokens": 1015441}, "modelUsage": {}}
    s.ctx_used_live = 507821

    def me():
        return next(x for x in client.get("/api/harness/sessions").get_json()["sessions"]
                    if x["sid"] == SID)
    assert me()["ctxUsed"] == 507821
    assert me()["ctxWindow"] == _win(BIG)
    # 回退 / 超窗救援之后读数作废：没有读数就不预警
    s.invalidate_ctx_usage()
    assert s.last_result is None and s.ctx_used_live == 0
    assert me()["ctxUsed"] == 0


def test_rewind_route_drops_the_live_reading(boot, client, monkeypatch):
    """回退改写了上下文：路由必须把实时读数与网关实报一并作废（走不到截断那一步
    也一样——作废发生在杀进程之后、读转写之前）。"""
    _two_vendors(boot)
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: None)
    s = _put(BIG, conn="Kimi")
    s.session_id = "sess-no-such-transcript"
    s.ctx_used_live = 507821
    s.last_result = {"usage": {"input_tokens": 1015441}, "modelUsage": {}}
    client.post("/api/harness/rewind", json={"sid": SID})
    assert s.ctx_used_live == 0 and s.last_result is None


def test_switch_rejects_what_is_not_in_the_vendor(boot, client):
    _two_vendors(boot)
    s = _put("glm-5.3")
    for body, word in (({"model": "glm-5.4", "conn": "Kimi"}, "不在方案"),
                       ({"model": "no-such-model"}, "没有模型"),
                       ({"model": BIG, "conn": "没有的方案"}, "不存在")):
        r = client.post("/api/harness/set_model", json=dict(body, sid=SID))
        assert r.status_code == 400 and word in r.get_json()["err"], body
    assert s.model == "glm-5.3" and s.conn is None


def test_models_are_listed_per_vendor(boot, client):
    _two_vendors(boot)
    j = client.get("/api/harness/models").get_json()
    assert [g["name"] for g in j["groups"]] == ["智谱", "Kimi"]
    assert [g["active"] for g in j["groups"]] == [True, False]
    assert j["active"] == "智谱"
    kimi = j["groups"][1]
    assert kimi["tag"] == lc.tag_of("Kimi")
    assert {"kimi-k3", "kimi-k2.6"} <= {m["id"] for m in kimi["models"]}
    assert BIG in j["models"] and "glm-5.3" in j["models"]


def test_new_session_can_name_a_vendor(boot, client, monkeypatch):
    _two_vendors(boot)
    monkeypatch.setattr(sm.HarnessSession, "start", lambda self: None)
    body = {"conn": "Kimi", "model": BIG, "cwd": str(boot.tmp)}
    j = client.post("/api/harness/connect", json=body).get_json()
    assert j["ok"] and j["conn"] == "Kimi" and j["model"] == BIG, j
    boot.sids = (j["sid"],)
    s = sm._sessions[j["sid"]]
    assert s.conn == "Kimi" and s.model == BIG and s.scheme == "Kimi"
    # 模型不属于这个方案：直接拒，不起进程
    body["model"] = "glm-5.4"
    r = client.post("/api/harness/connect", json=body)
    assert r.status_code == 400 and len(sm._sessions) == 1


# ---------------------------------------------------------------- 三角色面板接口

def test_roles_panel_reads_and_writes_one_vendor(boot, client):
    """三角色面板：看别的方案时按那一家解析；改它只动它的方案快照，不碰全局 config。"""
    _two_vendors(boot, {"harness_roles": {"designer_model": "kimi-k2.6"}})
    _roles({"enabled": True, "designer_model": "glm-5.4"})
    j = client.get("/api/harness/roles?name=Kimi").get_json()
    assert j["name"] == "Kimi" and j["mode"] == "heavy"
    assert j["roles"]["designer_model"] == "kimi-k2.6" and j["roles"]["enabled"] is True
    assert j["resolved"] == {"light": "kimi-k2.6", "mid": BIG, "heavy": BIG,
                             "designer": "kimi-k2.6", "reviewer": BIG, "subagent": ""}
    assert j["default_model"] == BIG and "kimi-k2.6" in j["models"]
    r = client.post("/api/harness/roles", json={"name": "Kimi", "subagent_model": "kimi-k3.1-pro",
                                                "designer_model": ""}).get_json()
    assert r["ok"] and r["name"] == "Kimi"
    prof = next(p for p in _read_profiles(boot)["profiles"] if p["name"] == "Kimi")
    assert prof["harness_roles"] == {"subagent_model": "kimi-k3.1-pro"}
    # 面板再读：通用子代理就是刚指定的那个
    j = client.get("/api/harness/roles?name=Kimi").get_json()
    assert j["resolved"]["subagent"] == "kimi-k3.1-pro"
    # 全局 config（默认方案的）一个字没动
    assert hr.roles_cfg()["designer_model"] == "glm-5.4"
    assert "subagent_model" not in hr.roles_cfg()
    # 表外的模型、全局性的键、不存在的方案：拒
    assert client.post("/api/harness/roles", json={"name": "Kimi", "designer_model": "glm-5.4"}
                       ).status_code == 400
    assert client.post("/api/harness/roles", json={"name": "Kimi", "enabled": False}
                       ).status_code == 400
    assert client.post("/api/harness/roles", json={"name": "Kimi"}
                       ).status_code == 400          # 没有可写入的项
    assert client.post("/api/harness/roles", json={"name": "没有的方案", "designer_model": BIG}
                       ).status_code == 404


def test_roles_panel_follows_the_session_that_is_on_another_vendor(boot, client):
    """带 sid 且会话在别的方案上：按那个会话算（形态按实跑模型）。"""
    _two_vendors(boot)
    _roles({"enabled": True})
    _put(SMALL, "Kimi")
    j = client.get("/api/harness/roles?sid=%s" % SID).get_json()
    assert j["name"] == "Kimi" and j["mode"] == "mid"      # 256K 的不是重档也不是轻档
    assert j["default_model"] == SMALL and j["resolved"]["heavy"] == BIG


def test_roles_panel_on_the_default_vendor_keeps_the_old_path(boot, client):
    """不带方案名（或就是默认方案）：写全局 config，subagent_model 也在白名单里；
    面板保存后同步进默认方案的快照。"""
    _two_vendors(boot)
    _roles({"enabled": True})
    r = client.post("/api/harness/roles", json={"subagent_model": "glm-5.3"}).get_json()
    assert r["ok"] and r["subagent_model"] == "glm-5.3"
    assert hr.roles_cfg()["subagent_model"] == "glm-5.3"
    dflt = next(p for p in _read_profiles(boot)["profiles"] if p["name"] == "智谱")
    assert dflt["harness_roles"]["subagent_model"] == "glm-5.3"
    j = client.get("/api/harness/roles?name=%s" % "智谱").get_json()
    assert "name" not in j and "subagent" not in j["resolved"]
    assert client.post("/api/harness/roles", json={"name": "智谱", "designer_model": "glm-5.4"}
                       ).get_json()["ok"]


def test_agent_models_report_what_was_injected(boot, client):
    _two_vendors(boot)
    s = _put(BIG, "Kimi")
    s._injected_agents = {"designer": "kimi-k2.6", "reviewer": BIG}
    j = client.get("/api/harness/agent_models?sid=%s" % SID).get_json()
    assert j["agents"] == {"designer": "kimi-k2.6", "reviewer": BIG} and j["injected"]
    s._injected_agents = {}
    j = client.get("/api/harness/agent_models?sid=%s" % SID).get_json()
    assert j["agents"] == {} and "injected" not in j      # 没注入的会话：扫全局角色目录


def test_bridge_fingerprint_follows_the_injected_roles(boot):
    """改了这一家的设计者模型：重档词里不写模型名，但随进程注入的定义变了，指纹必须变
    ——否则活会话不换进程，一直揣着旧的子代理模型。"""
    from src.harness.bridges import _bridge_fp
    _roles({"enabled": True})
    _two_vendors(boot)
    env = {"ANTHROPIC_DEFAULT_OPUS_MODEL": BIG, "ANTHROPIC_DEFAULT_HAIKU_MODEL": "kimi-k2.6"}
    prof = lc.find_profile("Kimi")
    before = _bridge_fp(BIG, None, hr.role_scope(prof, env))
    assert hr.roles_bridge_text(BIG, hr.role_scope(prof, env)) \
        == hr.roles_bridge_text(BIG, hr.role_scope(dict(prof, harness_roles={}), env))
    prof["harness_roles"] = {"designer_model": "kimi-k2.6"}
    after = _bridge_fp(BIG, None, hr.role_scope(prof, env))
    assert before != after
    # 默认方案的会话（没有作用域）与原来一样
    assert _bridge_fp(BIG, None, None) == _bridge_fp(BIG, None)
