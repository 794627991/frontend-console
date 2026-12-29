# -*- coding: utf-8 -*-
"""会话按方案用对端点——HarnessSession 的启动路径与切换接口（多方案并存）。

用户令（2026-12-06）：填进去的每个方案里的任意模型，在任何会话里随时能切到用；
多个会话同时各用各家；一个会话同一时刻只用一家，子代理也用这一家的模型；
重试代理全程生效。

不起任何进程：subprocess.Popen 换成只记 argv 的替身，读进程输出的两个线程不跑。
方案表、settings.json、会话档案、启动文件全在测试隔离的沙箱里。钉住：

  · 启动配置（_launch_plan）：默认方案的会话端点跟全局 settings.json 现值、可以走
    压缩层；别的方案用自己的快照、不走压缩层；经代理与直连两种形态
  · --settings 覆盖文件 = 这个会话的端点 / 密钥 / 档位 / 窗口；通用子代理模型经它的
    env 下发
  · 进程结束时启动文件一起删
  · 切换接口（/set_model）：可以切到任一方案的任一模型；放不进目标窗口的拦住（409）
  · 模型清单按方案分组；新建会话可以指定方案
  · 子代理模型面板按方案读写：别的方案只动它自己的快照；默认方案走全局 config
  · Agent Teams：会话按身份带不同的工具与协作约定（成员是独立会话）

三角色（设计者 / 审计者随进程注入、--agents 角色定义、回合结算审计）2026-12-07
整套退役，对应用例随之删除。
"""
import io
import json
import os
import sys
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import ai_providers as ap  # noqa: E402
from src.harness import claude_default as cd  # noqa: E402
from src.harness import launch_cfg as lc  # noqa: E402
from src.harness import lifecycle as lf  # noqa: E402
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


def _two_vendors(e, kimi_extra=None, kimi_env=None):
    """默认方案「智谱」的快照存着自家代理入口（代理运行期保存的方案都这样）；
    「Kimi」是别的方案。kimi_env：并进 Kimi 快照 env 的额外键。"""
    profs = [
        _wiz("智谱", "bigmodel", OWN_PROXY, "sk-glm",
             {"ANTHROPIC_MODEL": "glm-5.3",
              "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.4",
              "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}),
        _wiz("Kimi", "kimi", KIMI["base_url"], "sk-kimi",
             dict({"ANTHROPIC_MODEL": BIG,
                   "ANTHROPIC_DEFAULT_OPUS_MODEL": BIG,
                   "ANTHROPIC_DEFAULT_HAIKU_MODEL": "kimi-k2.6"}, **(kimi_env or {})),
             **(kimi_extra or {})),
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


def _subagent_section(section):
    """把沙箱 config.json 的 harness_roles 节整个换成给定内容（None = 删掉这一节）——
    那一节现在只有通用子代理模型一个键。"""
    _cfg({"harness_roles": section})


@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会换掉能力表里的代理：用例后原样恢复。"""


@pytest.fixture(autouse=True)
def _own_config(tmp_path, monkeypatch):
    """本文件用自己的 config.json，不读也不写别人的：全量里有存量测试文件在模块
    加载时直接改 app_state.CONFIG_FILE 且不恢复（test_bg_hold / test_bg_shells_route），
    不钉的话这里写进去的节会留在它们的临时文件里，排在后面的测试文件就读到了。"""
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
    # 全局 settings.json（沙箱里的那份）：默认方案那一家。「现值」（session._read_live_env）
    # 读的是它
    live = {"ANTHROPIC_BASE_URL": "https://live.example.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": "sk-live", "ANTHROPIC_MODEL": "glm-5.3",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "glm-5.4",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-5.3-flash"}
    (home / ".claude" / "settings.json").write_text(json.dumps({"env": live}),
                                                    encoding="utf-8")
    monkeypatch.setattr(sm, "_read_live_env", lambda: dict(live))
    ns = types.SimpleNamespace(tmp=tmp_path, home=home, argv=[], live=live,
                               route_calls=[], entry={},
                               profiles=tmp_path / "profiles.json", sids=(),
                               envs=[])
    route_calls, entry = ns.route_calls, ns.entry

    def _route_entry(tag, resolver=None, allow_bili=True):
        route_calls.append((tag, allow_bili))
        if entry.get("on"):
            return (entry["url"], entry["token"]), ""
        return None, "测试里不起代理"

    monkeypatch.setattr(px, "route_entry", _route_entry)

    def _popen(argv, **kw):
        ns.argv.append(list(argv))
        ns.envs.append(dict(kw.get("env") or {}))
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
    _cfg({"harness_roles": None})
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

def test_popen_env_disables_cli_bg_shell_reaping(boot):
    """CLI 对后台 shell 有「会话闲置+内存吃紧」收割（claude 2.1.332 实测长任务被杀，
    通知原文写明 stopped because the system is running low on memory）。官方开关只在
    进程环境里设置才生效——启动 CLI 时注入（用户拍板「注入」）。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    assert boot.envs, "Popen 替身没记到 env"
    assert boot.envs[-1].get("CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP") == "1"


def test_bg_busy_counts_subagents_and_shells(boot):
    """bg_busy 是闲置回收的「有后台任务在飞」只读口：两张表（后台子代理 _bg_tasks、
    后台命令 _bg_shells）任一非空即在飞。它不该复用 bg_in_flight——那是机器人等待
    判定（只认子代理），口径不该被顺手改。"""
    s = sm.HarnessSession(SID, cwd=str(boot.tmp))
    assert s.bg_busy() is False
    s._bg_tasks["t1"] = {"t0": time.time()}
    assert s.bg_busy() is True, "后台子代理在飞算忙"
    s._bg_tasks.clear()
    s._bg_shells["b1"] = {"t0": 0, "desc": "", "cmd": ""}
    assert s.bg_busy() is True, "后台命令在飞也算忙（它不锁 busy，GC 不看它就会误杀）"
    assert s.bg_in_flight() is False, "bg_in_flight 的机器人口径不被波及"


def test_autorenew_rechecks_bg_busy_inside_the_start_lock(boot, monkeypatch):
    """P2-2：入口查过 bg_busy 之后、拿到 _start_lock 之前刚登记的后台子代理——
    锁内复检拦住，不 kill 进程。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    import src.harness.claude_sessions as _cs
    orig = _cs.export_session_transcript
    _cs.export_session_transcript = lambda sid: (
        [{"role": "user", "text": "hi"}], str(boot.tmp))
    calls = {"n": 0}
    real_busy = sm.HarnessSession.bg_busy

    def busy_after_first(self):
        calls["n"] += 1
        return calls["n"] >= 2          # 入口(false) → 锁内(true)
    killed = []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc",
                        lambda self, quiet=False: killed.append(quiet))
    try:
        s.bg_busy = types.MethodType(busy_after_first, s)
        assert s._autorenew_on_overflow("hi", None, None, 900000, 256000, "m") is False
        assert calls["n"] >= 2, "第二次 bg_busy 必须发生在锁内复检（否则用例空转）"
    finally:
        _cs.export_session_transcript = orig
    assert killed == [], "锁内复检见到后台任务在飞：不 kill"


def test_overflow_autorenew_is_skipped_while_background_tasks_run(boot):
    """超窗自动续命要 kill 旧进程换新会话——后台子代理/后台命令在飞时不续命（用户令
    「子代理后台执行时，主会话不能被杀导致子代理无法正常返回」），返回 False 走拒发
    提示，等它们跑完再发。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s._bg_tasks["t1"] = {"t0": time.time()}
    import src.harness.claude_sessions as _cs
    called = []
    orig = _cs.export_session_transcript
    _cs.export_session_transcript = lambda sid: called.append(sid) or ([], None)
    try:
        assert s._autorenew_on_overflow("hi", None, None, 900000, 256000, "m") is False
    finally:
        _cs.export_session_transcript = orig
    assert called == [], "后台任务在飞时不进续命流程（不读转写、不 kill）"


def test_bg_shells_stale_entry_swept_and_reported(boot, monkeypatch):
    """后台命令表项超时兜底（对抗审计 P2-1）：结果通知缺 tool-use-id 时条目常驻
    （反查必落空——后台命令不是子代理，readmodel 没有它的映射），bg_busy 拿这张表
    当闲置回收判据之后，泄漏从「胶囊计数不落」放大成「会话永不回收」。超一天的
    条目摘除并照被停口径发 bg_shell_done 让胶囊落表；新条目不动。"""
    s = sm.HarnessSession(SID, cwd=str(boot.tmp))
    now_ms = 10 ** 13
    s._bg_shells = {
        "old": {"t0": now_ms - 25 * 3600 * 1000, "desc": "老任务", "cmd": "ls"},
        "fresh": {"t0": now_ms - 60 * 1000, "desc": "新任务", "cmd": "pwd"},
    }
    done = []
    monkeypatch.setattr(s, "emit", lambda o: done.append(o))
    s._bg_shells_sweep(now_ms)
    assert list(s._bg_shells) == ["fresh"], "超时条目摘除，新条目不动"
    assert len(done) == 1 and done[0]["kind"] == "bg_shell_done" and done[0]["tid"] == "old"
    assert done[0]["stopped"] is True and done[0]["ok"] is False
    assert s.bg_busy() is True, "新条目仍在，照样挡回收"


def test_bg_shells_sweep_skips_entries_already_removed_by_the_result_notice(boot, monkeypatch):
    """sweep 快照之后、摘除之前条目已被结果通知正常摘掉：pop 落空时不再补发一条
    「超过一天没等到结果通知」的 bg_shell_done（否则前端收到两条完成事件）。"""
    s = sm.HarnessSession(SID, cwd=str(boot.tmp))
    now_ms = 10 ** 13
    old = {"t0": now_ms - 25 * 3600 * 1000, "desc": "老任务", "cmd": "ls"}

    class Stale(dict):
        def pop(self, k=None, default=None):
            return default          # 模拟另一线程已先把它摘掉

    s._bg_shells = Stale({"old": old})
    done = []
    monkeypatch.setattr(s, "emit", lambda o: done.append(o))
    s._bg_shells_sweep(now_ms)
    assert done == [], "已正常通知摘除的条目不再补发被摘除事件"


def test_idle_reap_spares_sessions_with_background_tasks():
    """闲置回收不杀有后台任务在飞的会话（用户实锤「长后台任务跑不完就被回收杀掉」）：
    busy 只反映主对话，后台命令是 fire-and-forget 不锁 busy——主对话安静超过阈值时
    光看 busy 就误杀。三类对照：真闲置的照杀，busy 在跑的不杀，后台在飞的不杀。"""
    killed = []

    def _sess(**kw):
        s = types.SimpleNamespace(
            alive=True, busy=False, bg_busy=lambda: False, last_active=0,
            kill_proc=lambda: None)
        s.kill_proc = lambda: killed.append(s)
        for k, v in kw.items():
            setattr(s, k, v)
        return s

    idle = _sess()
    busy = _sess(busy=True)
    bg = _sess(bg_busy=lambda: True)
    lf._idle_reap_sessions([idle, busy, bg], now=time.time() * 1000 + 10 ** 9)
    assert killed == [idle], "只杀真闲置的；busy 与后台在飞的都留着"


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
    assert gone._launch_plan() is None


def test_a_session_that_named_the_default_vendor_is_a_default_session(boot):
    """显式选的正好是默认那一家：与没选过一致——端点仍以全局 settings.json 现值为准，
    通用子代理模型走全局那一份。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, model="glm-5.3", conn="智谱")
    assert s._launch_plan()["env"]["ANTHROPIC_BASE_URL"] == boot.live["ANTHROPIC_BASE_URL"]
    assert lc.is_default_conn(s.conn) is True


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
    # 三角色退役：没有 --agents 角色定义，也没有审计钩子；启动参数里只有这一个文件
    assert "--agents" not in argv and argv.count("--settings") == 1
    assert "hooks" not in cfg
    # 思考 / 正文逐字流出（用户拍板「我们也要这种效果」）：不带这个参数 CLI 只发定稿帧
    assert "--include-partial-messages" in argv
    assert s._env_fp == s._launch["fp"]
    s._launch_files_cleanup()
    assert not os.path.exists(p) and s._launch_file_path is None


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


def test_first_env_fp_is_not_written_when_bg_busy_skips_the_restart(boot, monkeypatch):
    """P2-1：_env_fp 为 None 的首指纹落定分支——后台任务在飞跳过 kill 时不能提前写
    _env_fp（写了之后下一条消息指纹恒等，进程永远不按新配置重启）。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    s.alive, s.busy, s.session_id = True, False, "sess-1"
    s._env_fp = None
    killed, revived = [], []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: killed.append(quiet))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: revived.append(fresh) or True)
    s._bg_tasks = {"tu1": {"t0": time.time(), "desc": "审计", "aid": "", "task_id": ""}}
    s._proc = types.SimpleNamespace(stdin=io.BytesIO(), poll=lambda: None)
    ok, err = sm.HarnessSession.send_message(s, "hi")
    assert ok, err
    assert killed == [] and revived == [], "后台任务在飞：不 kill 不 revive"
    assert s._env_fp is None, "跳过重启时不落指纹（留着下一条消息补做）"
    # 后台任务跑完：下一条消息按首指纹落定分支重启并记下指纹
    s._bg_tasks.clear()
    s.busy = False
    ok, err = sm.HarnessSession.send_message(s, "hi")
    assert ok, err
    assert killed == [True] and revived == [True]
    assert s._env_fp, "真正重启流程里才落指纹"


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


def test_hot_reload_does_not_kill_a_session_with_background_subagents(boot, monkeypatch):
    """用户令「子代理后台执行时，主会话不能被杀导致子代理无法正常返回」：配置指纹变了
    本该 kill+revive 热更，但后台子代理/后台命令在飞时跳过——本条消息照常发进旧进程，
    等子代理跑完（bg_busy 落）后的下一条消息再换。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    s.alive, s.busy, s.session_id = True, False, "sess-1"
    s._env_fp = "stale"
    killed, revived = [], []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: killed.append(quiet))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: revived.append(fresh) or True)
    s._bg_tasks = {"tu1": {"t0": time.time(), "desc": "审计", "aid": "", "task_id": ""}}
    s._proc = types.SimpleNamespace(stdin=io.BytesIO(), poll=lambda: None)
    # P3-4：跳过重启时不得提前改 scheme（进程还是旧方案）
    old_scheme = s.scheme
    rec = []
    monkeypatch.setattr(sm.HarnessSession, "_reconcile_vendor", lambda self: rec.append(1))
    ok, err = sm.HarnessSession.send_message(s, "hi")
    assert ok, err
    assert killed == [] and revived == [], "后台子代理在飞时不许重启进程"
    assert rec == [], "跳过重启时不先 reconcile 方案"
    assert s.scheme == old_scheme, "跳过重启时不改 scheme（进程没换）"
    assert s.busy is True and s._turn_id
    # 子代理跑完（登记表空）：下一条消息按配置指纹热更换新进程
    s._bg_tasks.clear()
    s.busy = False
    # 后台命令在飞（另一张表）同样跳过
    s._bg_shells = {"b1": {"t0": 0, "desc": "盯网络", "cmd": "ping"}}
    ok, err = sm.HarnessSession.send_message(s, "hi")
    assert ok, err
    assert killed == [] and revived == [], "后台命令在飞时也不许重启进程"
    s._bg_shells.clear()
    s.busy = False
    ok, err = sm.HarnessSession.send_message(s, "hi")
    assert ok, err
    assert killed == [True] and revived == [True], "子代理跑完后恢复正常热更"


def test_hot_reload_rechecks_busy_inside_the_start_lock(boot, monkeypatch):
    """锁内复检 busy：入口判定空闲后、拿到 _start_lock 前用户刚发出新消息——不 kill。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    s.alive, s.busy, s.session_id = True, False, "sess-1"
    s._env_fp = "stale"
    killed = []
    real_lock = s._start_lock
    entered = {"n": 0}

    class _L:
        def __enter__(self_inner):
            entering = entered["n"]
            entered["n"] += 1
            real_lock.acquire()
            if entering == 0:
                s.busy = True          # 拿锁前一刻用户刚发出新消息
            return self_inner

        def __exit__(self_inner, *a):
            real_lock.release()
    s._start_lock = _L()
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: killed.append(quiet))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: True)
    s._proc = types.SimpleNamespace(stdin=io.BytesIO(), poll=lambda: None)
    # 外层的 send_message 进不了 busy（先被 busy 挡）：直接调热更入口
    ok, err = sm.HarnessSession._hot_reload_before_send(s)
    assert killed == [], "锁内复检见到 busy：不 kill 正在回复的进程"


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
    s._launch_files_cleanup()
    s.alive = False
    s.start()                                       # 还是直连：不重复说
    assert len(notes) == 1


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
    msw = [n for n in notes if n["kind"] == "model_switched"][-1]
    assert msw["text"].startswith("Kimi-" + BIG + " → 智谱-glm-5.3"), msw


def test_launch_files_left_by_a_killed_process_are_swept_at_the_next_start(boot):
    """对抗审计（2026-12-06）SES-P2：--settings 覆盖文件（里面是这一家的密钥或入口令牌）
    正常随 kill 删；进程被强杀 / 崩溃 / 关机时就留在数据目录里，
    会话删了也没人清。下次起跑扫一遍：只删本进程起跑之前就在的、且是本模块命名的
    （旧版遗留的角色定义文件 _agents.json 同样在清扫之列——三角色退役后不再产生）。"""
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


def test_subagent_without_a_choice_follows_the_vendor_slot():
    """方案没指定：通用子代理用这一家档位里的「子代理」槽。

    2026-12-08 改：断言从「原样下发（带 [1M] 后缀）」改为「剥后缀下发」。铁律是
    「带 [1M] 后缀的模型名进 env / argv 前剥掉后缀」，CLAUDE_CODE_SUBAGENT_MODEL
    也是进 env 的模型名，不豁免——带后缀的名字有些上游不认（实锤：智谱快照残留
    glm-5.3-flash[1M] 被原样下发）。窗口行为不受影响：CLI 2.1.323+ 对不认识的
    模型名默认按 1M 假定。"""
    prof = _wiz("Kimi", "kimi", KIMI["base_url"], "sk-kimi",
                {"CLAUDE_CODE_SUBAGENT_MODEL": "kimi-k2.6[1M]"})
    assert lc._subagent_override(prof) == ""
    assert lc.launch_env(prof, BIG, via="direct")["CLAUDE_CODE_SUBAGENT_MODEL"] == "kimi-k2.6"
    prof = _wiz("Kimi", "kimi", KIMI["base_url"], "sk-kimi",
                {"CLAUDE_CODE_SUBAGENT_MODEL": BIG})
    assert lc.launch_env(prof, BIG, via="direct")["CLAUDE_CODE_SUBAGENT_MODEL"] == BIG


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


def test_switch_takes_the_session_to_another_vendor(boot, client, monkeypatch):
    _two_vendors(boot)
    s = _put("glm-5.3")
    body = {"sid": SID, "model": BIG, "conn": "Kimi"}
    notes = []
    monkeypatch.setattr(s, "emit", lambda ev: notes.append(ev))
    j = client.post("/api/harness/set_model", json=body).get_json()
    assert j["ok"] and j["model"] == BIG and j["conn"] == "Kimi"
    assert s.model == BIG and s.conn == "Kimi" and s.scheme == "Kimi"
    # 分割线写「方案-模型」：只写模型名不知道是哪家 API 的
    ms = [n for n in notes if n.get("kind") == "model_switched"]
    assert ms and ms[-1]["text"] == "Kimi-" + BIG, ms
    # 切回默认方案（conn 不给/默认方案名）：分割线也带默认方案名
    notes.clear()
    s.conn = "Kimi"
    j = client.post("/api/harness/set_model",
                    json={"sid": SID, "model": "glm-5.3"}).get_json()
    assert j["ok"], j
    ms = [n for n in notes if n.get("kind") == "model_switched"]
    assert ms and ms[-1]["text"] == "智谱-glm-5.3", ms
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


def test_set_model_keeps_the_process_while_background_subagents_run(boot, client, monkeypatch):
    """切模型本来要 kill+revive 换进程；后台子代理/后台命令在飞时不杀（用户令「子代理
    后台执行时，主会话不能被杀导致子代理无法正常返回」）：记账先行，进程留到子代理
    跑完后的下一条消息再按配置指纹热更换新。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    s.alive, s.busy, s.session_id = True, False, "sess-1"
    s._bg_tasks = {"tu1": {"t0": 0, "desc": "审计", "aid": "", "task_id": ""}}
    killed, relaunched = [], []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: killed.append(1))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: relaunched.append(fresh) or True)
    j = client.post("/api/harness/set_model", json={"sid": SID, "model": BIG, "conn": "Kimi"}).get_json()
    assert j["ok"], j
    assert killed == [] and relaunched == [], "后台子代理在飞时不杀、不重启"
    assert s.model == BIG and s.conn == "Kimi", "记账照样生效"
    # 子代理跑完（登记表空）：下次切模型恢复正常 kill+revive
    s._bg_tasks.clear()
    killed.clear()
    relaunched.clear()
    j = client.post("/api/harness/set_model", json={"sid": SID, "model": "glm-5.3"}).get_json()
    assert j["ok"], j
    assert killed == [1] and relaunched == [True]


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


def test_rewind_route_carries_the_drop_boundary_in_all_three_modes(boot, client, monkeypatch, tmp_path):
    """锚点 / 回合计数 / 时间戳三个回滚模式，路由发出的回滚提示行都带回滚的丢弃起点
    drop_from_ms（被丢弃部分第一行的时刻）；同一区间同时记进痕迹文件（历代区间从那里来，
    提示行只带当次）——重建拿它判痕迹归属，丢弃被回滚回合留下的。"""
    import datetime as _dt
    from src.harness import transcript as TX
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: None)
    marks = []
    monkeypatch.setattr(TX, "_trace_append",
                        lambda sid, kind, text, extra=None: (marks.append((sid, kind, text, extra)), True)[1])
    s = _put(BIG, conn="Kimi")
    root = str(tmp_path)
    J = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":"))   # noqa: E731
    human = lambda t, ts: J({"type": "user", "timestamp": ts, "message": {"content": t}})   # noqa: E731
    asst = lambda t, ts: J({"type": "assistant", "timestamp": ts,   # noqa: E731
                            "message": {"content": [{"type": "text", "text": t}]}})
    rows = [human("一", "2026-01-01T10:00:00Z"), asst("第一答", "2026-01-01T10:00:05Z"),
            human("二", "2026-01-01T10:01:00Z"), asst("第二答", "2026-01-01T10:01:05Z"),
            human("三", "2026-01-01T10:02:00Z"), asst("第三答", "2026-01-01T10:02:05Z")]
    want = int(_dt.datetime.fromisoformat("2026-01-01T10:02:00+00:00").timestamp() * 1000)   # 「三」那一行
    for i, body in enumerate(({"anchor": "第二答"}, {"turns": 1}, {"ts": "2026-01-01T10:01:10Z"})):
        p = os.path.join(root, "cut%d.jsonl" % i)
        io.open(p, "w", encoding="utf-8").write("\n".join(rows) + "\n")
        s.session_id = "cut%d" % i
        monkeypatch.setattr(rt, "_jsonl_path_for", lambda sid, p=p: p)
        r = client.post("/api/harness/rewind", json=dict(body, sid=SID))
        assert r.status_code == 200, (body, r.get_json())
        raw = [e for e in s.log.store.snapshot() if e.get("type") == "raw"]
        assert raw and raw[-1].get("drop_from_ms") == want, (body, raw)
        assert "cut_ms" not in raw[-1], (body, raw[-1])
        # 区间记进了痕迹文件：起点 = 被丢弃部分第一行的时刻，右端是回滚那一刻；三个模式各一条
        rec = [m for m in marks if m[1] == "rewind"]
        assert len(rec) == i + 1, marks
        sid, _, _, extra = rec[-1]
        assert sid == SID and extra["from"] == want and extra["until"] >= want, rec[-1]
    # 回落：被丢弃部分一行时刻都读不出（保留段有时刻→回落值是保留段末条内容行时刻）；
    # 回落值只挂当次提示行、不记进痕迹文件——它早于保留段末回合自己的痕迹，记盘后每次重建都会误丢
    fb = os.path.join(root, "cut_fallback.jsonl")
    io.open(fb, "w", encoding="utf-8").write("\n".join([
        human("一", "2026-01-01T10:00:00Z"), asst("第一答", "2026-01-01T10:00:05Z"),
        J({"type": "user", "message": {"content": "二"}}),
        J({"type": "assistant", "message": {"content": [{"type": "text", "text": "第二答"}]}}),
    ]) + "\n")
    s.session_id = "cut_fallback"
    monkeypatch.setattr(rt, "_jsonl_path_for", lambda sid, p=fb: p)
    r = client.post("/api/harness/rewind", json={"anchor": "第一答", "sid": SID})
    assert r.status_code == 200, r.get_json()
    raw = [e for e in s.log.store.snapshot() if e.get("type") == "raw"]
    fallback = int(_dt.datetime.fromisoformat("2026-01-01T10:00:05+00:00").timestamp() * 1000)
    assert raw[-1].get("drop_from_ms") == fallback, raw[-1]
    assert len([m for m in marks if m[1] == "rewind"]) == 3, "回落值不进痕迹文件（只挂当次提示行）"


def test_rewind_route_flags_only_when_the_interval_mark_really_failed(boot, client, monkeypatch, tmp_path):
    """区间记录没写成（_rewind_mark 返回 False）时提示行带「回滚区间记录未落盘」；
    写成时不带（桩返回 None / 写盘结果丢失会让这条提示恒亮）。"""
    TX_rewind_mark_orig = rt._rewind_mark
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: None)
    s = _put(BIG, conn="Kimi")
    root = str(tmp_path)
    J = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":"))   # noqa: E731

    def run(fail):
        p = os.path.join(root, "mark_%s.jsonl" % fail)
        human = lambda t, ts: J({"type": "user", "timestamp": ts, "message": {"content": t}})
        asst = lambda t, ts: J({"type": "assistant", "timestamp": ts,
                                "message": {"content": [{"type": "text", "text": t}]}})
        rows = [human("一", "2026-01-01T10:00:00Z"), asst("答一", "2026-01-01T10:00:05Z"),
                human("二", "2026-01-01T10:01:00Z"), asst("答二", "2026-01-01T10:01:05Z"),
                human("三", "2026-01-01T10:02:00Z"), asst("答三", "2026-01-01T10:02:05Z")]
        io.open(p, "w", encoding="utf-8").write("\n".join(rows) + "\n")
        s.session_id = "mark_%s" % fail
        monkeypatch.setattr(rt, "_jsonl_path_for", lambda sid, p=p: p)
        monkeypatch.setattr(rt, "_rewind_mark", lambda *a, **k: not fail)
        r = client.post("/api/harness/rewind", json={"turns": 1, "sid": SID})
        assert r.status_code == 200, r.get_json()
        raw = [e for e in s.log.store.snapshot() if e.get("type") == "raw"]
        assert raw and raw[-1].get("text", "").startswith("⏪ "), raw[-1:]
        return raw[-1]

    ok_raw = run(False)
    assert "回滚区间记录未落盘" not in ok_raw["text"], "写得成时不误报"
    bad_raw = run(True)
    assert "回滚区间记录未落盘" in bad_raw["text"], "真失败时要报"
    # 不 stub _rewind_mark：只让写盘失败（_trace_append 返 False），整条「写盘结果 → 透传 → 提示」链走真代码
    p = os.path.join(root, "mark_real.jsonl")
    human = lambda t, ts: J({"type": "user", "timestamp": ts, "message": {"content": t}})   # noqa: E731
    asst = lambda t, ts: J({"type": "assistant", "timestamp": ts,   # noqa: E731
                            "message": {"content": [{"type": "text", "text": t}]}})
    io.open(p, "w", encoding="utf-8").write("\n".join([
        human("一", "2026-01-01T10:00:00Z"), asst("答一", "2026-01-01T10:00:05Z"),
        human("二", "2026-01-01T10:01:00Z"), asst("答二", "2026-01-01T10:01:05Z"),
        human("三", "2026-01-01T10:02:00Z"), asst("答三", "2026-01-01T10:02:05Z"),
    ]) + "\n")
    s.session_id = "mark_real"
    monkeypatch.setattr(rt, "_jsonl_path_for", lambda sid, p=p: p)
    monkeypatch.setattr(rt, "_rewind_mark", TX_rewind_mark_orig)   # 还原真函数
    from src.harness import transcript as _TX
    monkeypatch.setattr(_TX, "_trace_append", lambda *a, **k: False)
    r = client.post("/api/harness/rewind", json={"turns": 1, "sid": SID})
    assert r.status_code == 200, r.get_json()
    raw = [e for e in s.log.store.snapshot() if e.get("type") == "raw"]
    assert "回滚区间记录未落盘" in raw[-1]["text"], "写盘真的失败时，整条链要报出来"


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


# ---------------------------------------------------------------- Agent Teams
# 2026-12-03 用户令「三角色不要，完全升级成 Agent Teams」：会话按身份带不同的工具、
# 协作约定与工具限制。这里钉启动参数与机器消息；任务板在 test_team_*，接口在
# test_team_routes。成员形态（用户拍板 2026-12-07）= 独立会话，身份靠它自己的
# --mcp-config 里的 HARNESS_SID。

_TEAM_LEAD = ["team_task_create", "team_task_list", "team_task_get", "team_task_update",
              "team_spawn", "team_send", "team_wait"]
_TEAM_MEMBER = ["team_task_create", "team_task_list", "team_task_get", "team_task_update",
                "team_report"]
_WRITE_TOOLS = ["Write", "Edit", "MultiEdit", "NotebookEdit"]


def _allowed(argv):
    return _after(argv, "--allowedTools").split(",")


def _harness_env(boot):
    """最近一次启动的 --mcp-config 里 harness server 的环境变量。"""
    return _load(_after(boot.argv[-1], "--mcp-config"))["mcpServers"]["harness"]["env"]


def _prompt_of(argv):
    return _after(argv, "--append-system-prompt")


def _member(boot, **kw):
    kw.setdefault("team_root", "root-session-0001")
    kw.setdefault("team_name", "worker#1")
    kw.setdefault("team_archetype", "worker")
    return sm.HarnessSession(SID, cwd=str(boot.tmp), model=SMALL, conn="Kimi", **kw)


def test_lead_session_carries_the_team_tools_and_the_lead_rules(boot):
    """默认开团队：负责人会话带 ask_user + 七个团队工具，约定是负责人版。"""
    from src.harness import bridges as br
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=SMALL, conn="Kimi")
    s.start()
    argv = boot.argv[0]
    assert _allowed(argv) == ["mcp__harness__ask_user"] + ["mcp__harness__" + n for n in _TEAM_LEAD]
    env = _harness_env(boot)
    assert env["HARNESS_TEAM_ROLE"] == "lead" and env["HARNESS_SID"] == SID
    assert "HARNESS_ASK" not in env
    prompt = _prompt_of(argv)
    assert br.team_lead_bridge_text() in prompt and br.ask_bridge_text() in prompt
    assert br.team_member_bridge_text() not in prompt
    assert "--disallowedTools" not in argv
    assert s._team_role() == "lead" and s.bridge_fp is not None
    s._launch_files_cleanup()


def test_session_with_the_team_switched_off_carries_neither(boot):
    from src.harness import bridges as br
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=SMALL, conn="Kimi", team=False)
    s.start()
    argv = boot.argv[0]
    assert _allowed(argv) == ["mcp__harness__ask_user"]
    env = _harness_env(boot)
    assert "HARNESS_TEAM_ROLE" not in env and "HARNESS_ASK" not in env
    prompt = _prompt_of(argv)
    assert "【团队协作" not in prompt and "team_spawn" not in prompt
    assert br.ask_bridge_text() in prompt and br.LANGUAGE_RULES in prompt
    assert s._team_role() is None
    s._launch_files_cleanup()


def test_member_session_gets_member_tools_without_ask_user(boot):
    """成员是独立会话：身份在它自己的 MCP 配置里；没有 ask_user（用户看不到它）。"""
    _two_vendors(boot)
    s = _member(boot)
    s.start()
    argv = boot.argv[0]
    assert _allowed(argv) == ["mcp__harness__" + n for n in _TEAM_MEMBER]
    env = _harness_env(boot)
    assert env["HARNESS_TEAM_ROLE"] == "member" and env["HARNESS_ASK"] == "0"
    assert env["HARNESS_SID"] == SID and env["HARNESS_PERM"] == "auto"
    assert s._team_role() == "member" and s.team is True
    s._launch_files_cleanup()


@pytest.mark.parametrize("archetype, banned, persona_of", [
    ("reviewer", _WRITE_TOOLS, "REVIEWER_PERSONA"),
    ("explorer", _WRITE_TOOLS, "EXPLORER_PERSONA"),
    ("designer", [], "DESIGNER_PERSONA"),
    ("worker", [], "WORKER_PERSONA"),
])
def test_member_session_gets_its_archetype_rules_and_tool_ban(boot, archetype, banned, persona_of):
    _two_vendors(boot)
    s = _member(boot, team_archetype=archetype)
    s.start()
    argv = boot.argv[0]
    from src.harness import bridges as br
    from src.harness.team import archetypes as ta
    prompt = _prompt_of(argv)
    assert br.team_member_bridge_text() in prompt and getattr(ta, persona_of) in prompt
    assert br.team_lead_bridge_text() not in prompt
    if banned:
        assert _after(argv, "--disallowedTools").split(",") == banned
    else:
        assert "--disallowedTools" not in argv
    for other in ("REVIEWER_PERSONA", "DESIGNER_PERSONA", "EXPLORER_PERSONA", "WORKER_PERSONA"):
        if other != persona_of:
            assert getattr(ta, other) not in prompt, "别的原型的身份说明不混进来：" + other
    s._launch_files_cleanup()


def test_member_session_carries_no_ask_rules(boot):
    """成员没有提问约定（它没有 ask_user，用户看不到它）；身份说明在团队提示里。
    语言与令牌约定照旧。"""
    from src.harness import bridges as br
    _two_vendors(boot)
    m = _member(boot)
    m.start()
    prompt = _prompt_of(boot.argv[-1])
    assert br.ask_bridge_text() not in prompt and "mcp__harness__ask_user" not in prompt
    assert "mcp__harness__ask_user" not in _allowed(boot.argv[-1])
    assert br.LANGUAGE_RULES in prompt and br.TOKEN_RULES in prompt
    m._launch_files_cleanup()


def _live(boot, **kw):
    """起了进程、活着、空闲的会话。"""
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=SMALL, conn="Kimi", **kw)
    s.start()
    s.alive, s.busy, s.session_id = True, False, "sess-1"
    return s


def _record_relaunch(monkeypatch):
    killed, revived = [], []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc",
                        lambda self, quiet=False: killed.append(quiet))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: revived.append(fresh) or True)
    return killed, revived


def test_team_switch_change_relaunches_the_process_before_the_next_message(boot, monkeypatch):
    """开关是启动参数：关掉之后，空闲的活进程在下一条消息发送前换新。"""
    _two_vendors(boot)
    s = _live(boot)
    assert "mcp__harness__team_wait" in _allowed(boot.argv[0])
    s.team = False
    killed, revived = _record_relaunch(monkeypatch)
    sm.HarnessSession.send_message(s, "hi")
    assert killed == [True] and revived == [True], "团队开关变了：指纹变，换进程"
    s._launch_files_cleanup()


def test_team_switch_change_waits_while_the_session_is_busy(boot, monkeypatch):
    """正在回复的会话不换进程；回合结束后、下一条消息发送前换。"""
    _two_vendors(boot)
    s = _live(boot)
    s.busy = True
    s.team = False
    killed, revived = _record_relaunch(monkeypatch)
    ok, err = sm.HarnessSession.send_message(s, "hi")
    assert killed == [] and revived == []
    assert ok is False and "正在回复" in err
    s.busy = False
    sm.HarnessSession.send_message(s, "hi")
    assert killed == [True] and revived == [True]
    s._launch_files_cleanup()


def test_unchanged_team_text_does_not_relaunch(boot, monkeypatch):
    """对照：开关没动就不换进程——上面两条的「换」确实是开关引起的。"""
    _two_vendors(boot)
    s = _live(boot)
    killed, revived = _record_relaunch(monkeypatch)
    sm.HarnessSession.send_message(s, "hi")
    assert killed == [] and revived == []
    s._launch_files_cleanup()


def test_changing_a_members_archetype_also_relaunches(boot, monkeypatch):
    """成员换了原型（身份说明变了）同样要换进程——指纹里带着团队词。"""
    _two_vendors(boot)
    s = _live(boot, team_root="root-session-0001", team_name="worker#1",
              team_archetype="worker")
    assert "--disallowedTools" not in boot.argv[0]
    s.team_archetype = "reviewer"
    killed, revived = _record_relaunch(monkeypatch)
    sm.HarnessSession.send_message(s, "hi")
    assert killed == [True] and revived == [True]
    s._launch_files_cleanup()


class _Stdin(object):
    """进程的 stdin 替身：记下写进去的每一行。"""

    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)

    def flush(self):
        pass


class _BrokenStdin(_Stdin):
    """管道断了的 stdin：写就抛，修好（broken 置回 False）之前一直抛。让真的 send_message 走它的「写失败」分支。"""

    def __init__(self):
        _Stdin.__init__(self)
        self.broken = True
        self.attempts = 0

    def write(self, data):
        self.attempts += 1
        if self.broken:
            raise OSError("broken pipe")
        _Stdin.write(self, data)


def _sendable(boot):
    s = _live(boot)
    stdin = _Stdin()
    s._proc = types.SimpleNamespace(stdin=stdin, poll=lambda: None, pid=4242)
    return s, stdin


def _kinds(s):
    return [e.get("kind") for e in s.log.store.snapshot()]


def _last_turn_at(s):
    started = [i for i, e in enumerate(s.log.store.snapshot()) if e.get("kind") == "turn_started"]
    return started[-1]


def _last_turn_id(s):
    return s.log.store.snapshot()[_last_turn_at(s)].get("turn")


def _last_turn_origin(s):
    started = [e for e in s.log.store.snapshot()
               if e.get("kind") == "turn_started"]
    return started[-1].get("origin") if started else None


def test_machine_message_starts_a_turn_without_a_user_bubble_or_a_title(boot, monkeypatch):
    """团队通知是机器消息：起一个来源为 team_notice 的回合，但不画用户气泡、不定
    标题、不算用户的回合边界（用户开口才解除叫停、放回压着的团队通知）。消息本身进
    stdin（模型看得到）。"""
    _two_vendors(boot)
    s, stdin = _sendable(boot)
    boundaries = []
    monkeypatch.setattr(s, "_team_resume", lambda: boundaries.append(1))
    text = sm.TEAM_NOTE_PREFIX + "worker#1 完成了任务 task-1"
    ok, err = sm.HarnessSession.send_message(s, text, boundary=False)
    assert (ok, err) == (True, None)
    ks = _kinds(s)
    assert "turn_started" in ks and "user_echo" not in ks
    assert "machine_turn" not in ks, "并回上一回合的标记已随「被叫醒的回合独立成段」退役"
    # 不画气泡，但要留一行：回合开出来之后跟着一条系统提示，原文是这条通知（前端画成回合头下面的摘要）
    evs = s.log.store.snapshot()
    tid = _last_turn_id(s)
    at = [i for i, e in enumerate(evs) if e.get("kind") == "sysnote" and e.get("turn") == tid]
    assert [evs[i].get("text") for i in at] == [text], "系统提示一条、盖着刚开的那个回合号、原文是这条通知"
    assert _last_turn_at(s) < at[0], "回合头在前"
    assert _last_turn_origin(s) == "team_notice"
    assert s.title == "" and boundaries == []
    assert s.busy is True, "机器消息同样占回合（否则并发发送会交叠写管道）"
    assert b"".join(stdin.chunks).decode("utf-8").count("\n") == 1
    assert json.loads(b"".join(stdin.chunks).decode("utf-8"))["message"]["content"] == text
    s.busy = False


def test_user_message_still_makes_a_bubble_a_title_and_a_user_boundary(boot, monkeypatch):
    """对照：同一条发送路径，用户消息照旧（也不发系统提示——那一行只给叫醒回合的团队通知）。"""
    _two_vendors(boot)
    s, _stdin = _sendable(boot)
    boundaries = []
    monkeypatch.setattr(s, "_team_resume", lambda: boundaries.append(1))
    ok, _ = sm.HarnessSession.send_message(s, "帮我把登录接口补上")
    assert ok
    ks = _kinds(s)
    assert "user_echo" in ks
    assert _last_turn_origin(s) == "userInput"
    assert s.title and boundaries == [1]
    s.busy = False
    boundaries.clear()
    ok, _ = sm.HarnessSession.send_message(s, "  " + sm.TEAM_NOTE_PREFIX + "又有动态",
                                           boundary=False)
    assert ok and boundaries == [] and _kinds(s).count("user_echo") == 1
    s.busy = False


def test_only_a_user_message_releases_a_stop_and_puts_the_held_notes_back(boot, monkeypatch):
    """用户叫停过（「停止」按钮）：团队通知不算用户开口，解除不了叫停；用户开口才解除，
    压着的通知并成一条放回收件箱。"""
    _two_vendors(boot)
    s, _stdin = _sendable(boot)
    s._team_halt, s._team_held = True, "worker#1 完成了任务 task-1"
    ok, _ = sm.HarnessSession.send_message(s, sm.TEAM_NOTE_PREFIX + "worker#2 完成了任务 task-2",
                                           boundary=False)
    assert ok and s._team_halt is True and s._team_held == "worker#1 完成了任务 task-1", \
        "机器消息不是用户开口"
    s.busy = False
    ok, _ = sm.HarnessSession.send_message(s, "继续")
    assert ok and s._team_halt is False and s._team_held == ""
    assert [e["text"] for e in s._inbox_snapshot()[0]] == ["worker#1 完成了任务 task-1"], \
        "压着的通知放回收件箱：这一回合结束时泵把它发出"
    s.busy = False


def test_only_the_team_note_is_a_machine_message():
    """团队通知是机器消息；旧审计续发的前缀不再是（审计已退役，不再产生这种消息）；
    用户手打的不算。"""
    assert sm._is_machine_note(" \n" + sm.TEAM_NOTE_PREFIX + "动态")
    assert not sm._is_machine_note("[审计] 本回合检测到:直改 300 行")
    assert not sm._is_machine_note("用户手打 [团队] 这不是前缀")
    assert not sm._is_machine_note("[团队]没有那个空格") and not sm._is_machine_note("")


def _pumped(s, before, limit=3.0):
    """泵是回合终结后 800 毫秒才跑的：等到它把排着的那条发出去、开了回合（或超时，让断言去报）。"""
    deadline = time.time() + limit
    while time.time() < deadline:
        if any(e.get("kind") == "turn_started" for e in s.log.store.snapshot()[before:]):
            break
        time.sleep(0.01)
    time.sleep(0.05)        # 让泵的收尾走完


def _stdin_text(stdin):
    return json.loads(b"".join(stdin.chunks).decode("utf-8"))["message"]["content"]


def test_a_team_note_queued_while_the_lead_was_busy_is_still_a_team_turn_when_the_pump_sends_it(boot, monkeypatch):
    """负责人正忙时排进收件箱的团队通知：账本里是正文（不带前缀），回合一终结由泵发出。
    泵发出之前要补上团队通知的前缀——send_message 只按前缀认机器消息。不补的话成员的
    回报被画成「用户说的」、回合来源记成用户输入，刷新后回放又不画。"""
    _two_vendors(boot)
    s, stdin = _sendable(boot)
    boundaries = []
    monkeypatch.setattr(s, "_team_resume", lambda: boundaries.append(1))
    s.busy = True                                   # 负责人正在回复：通知进收件箱排队
    s.queue_machine("worker#1 完成了任务 task-1")
    assert [e["text"] for e in s._inbox_snapshot()[0]] == ["worker#1 完成了任务 task-1"], "账本里是正文"
    s.busy = False                                  # 回合结束
    before = len(s.log.store.snapshot())
    s._queue_pump()
    _pumped(s, before)
    text = sm.TEAM_NOTE_PREFIX + "worker#1 完成了任务 task-1"
    evs = s.log.store.snapshot()[before:]
    watched = ("turn_started", "sysnote", "user_echo")
    assert [e.get("kind") for e in evs if e.get("kind") in watched] == ["turn_started", "sysnote"], \
        "开了一个回合、跟着一条系统提示；没有用户气泡"
    assert _last_turn_origin(s) == "team_notice"
    assert [e.get("text") for e in evs if e.get("kind") == "sysnote"] == [text], "系统提示的原文带着前缀"
    assert _stdin_text(stdin) == text, "模型看到的也带着前缀"
    assert s.title == "" and boundaries == [], "不定标题、不算用户回合的边界"
    assert s._inbox == [], "发出去了就不在账本里"
    s.busy = False
    s._turn_end()                                   # 这个回合正式收尾（不收尾的话，下一条会并进它）
    # 对照：同一段文字不带前缀、走同一条发送路径，是用户消息——上面「不是用户说的」靠的就是那个前缀
    ok, _ = sm.HarnessSession.send_message(s, "worker#1 完成了任务 task-1")
    assert ok and _kinds(s).count("user_echo") == 1 and _last_turn_origin(s) == "userInput", \
        "不带前缀：画用户气泡、开一个来源是用户输入的回合"
    s.busy = False


def test_a_merged_note_that_starts_with_the_omitted_line_gets_the_prefix_too(boot):
    """几条通知合并后超长，开头是「更早的团队动态已省略」：泵发出时照样补前缀
    （补不补不能靠「开头像不像一条通知」来判断）。"""
    _two_vendors(boot)
    s, stdin = _sendable(boot)
    s.queue_machine("早到的 " + "甲" * 2000)
    s.queue_machine("晚到的 " + "乙" * 2000)
    held = s._inbox_snapshot()[0]
    assert len(held) == 1 and held[0]["text"].startswith(sm._NOTE_OMITTED), "合并成一条、丢掉了最早的那行"
    before = len(s.log.store.snapshot())
    s._queue_pump()
    _pumped(s, before)
    text = _stdin_text(stdin)
    assert text.startswith(sm.TEAM_NOTE_PREFIX + sm._NOTE_OMITTED) and "乙" in text and "甲" not in text
    assert _last_turn_origin(s) == "team_notice" and "user_echo" not in _kinds(s)
    s.busy = False


def test_a_queued_team_note_whose_send_fails_goes_back_as_plain_text_and_the_next_beat_prefixes_it(boot):
    """泵发出的那一下写 stdin 失败（管道断）：真的 send_message 回滚占用，泵当场借着「进程还在」
    再试一次，还是失败——条目回插账本（仍是正文，不带前缀）。管道修好之后下一拍再发，照样补前缀、
    开的是团队回合。全程走真的 send_message，不用替身。回插的若不是正文（比如带了前缀），下一拍
    就会补成两个前缀。"""
    _two_vendors(boot)
    s, _stdin = _sendable(boot)
    stdin = _BrokenStdin()
    s._proc = types.SimpleNamespace(stdin=stdin, poll=lambda: None, pid=4242)
    s.busy = True
    eid = s.queue_machine("worker#1 完成了任务 task-1")
    s.busy = False
    before = len(s.log.store.snapshot())
    s._queue_pump()                                   # 第一拍：写出错
    # 泵是 800 毫秒后才跑的。等它写了两回（当场借着进程还在重试过）并把条目放回账本——账本非空不能当信号：
    # 条目一入队它就是非空的
    deadline = time.time() + 3.0
    while time.time() < deadline and (stdin.attempts < 2 or len(s._inbox) < 1):
        time.sleep(0.01)
    time.sleep(0.05)                                  # 让泵的收尾走完
    assert stdin.attempts == 2, "当场借着进程还在重试了一次"
    assert [e["text"] for e in s._inbox_snapshot()[0]] == ["worker#1 完成了任务 task-1"], \
        "没发出去：原条目回插账本，仍是正文"
    assert s._inbox[0]["id"] == eid, "回插的就是原来那一条"
    watched = ("turn_started", "sysnote", "user_echo")
    assert not [e for e in s.log.store.snapshot()[before:] if e.get("kind") in watched], \
        "失败的那一拍没开回合、没发系统提示"
    assert s.busy is False, "发送失败回滚占用"
    stdin.broken = False                              # 管道修好了
    before = len(s.log.store.snapshot())
    s._queue_pump()                                   # 下一拍：写出去了
    _pumped(s, before)
    text = sm.TEAM_NOTE_PREFIX + "worker#1 完成了任务 task-1"
    assert _stdin_text(stdin) == text, "重发的那一下带着前缀（回插的是正文，所以只补一个）"
    evs = s.log.store.snapshot()[before:]
    assert [e.get("kind") for e in evs if e.get("kind") in watched] == ["turn_started", "sysnote"]
    assert _last_turn_origin(s) == "team_notice"
    assert s._inbox == []
    s.busy = False


# ---------------------------------------------------------------- 子代理模型面板接口


def test_subagent_model_panel_reads_one_vendor(boot, client):
    """面板数据按方案算：别的方案的模型表、显式指定的值、实际会用的模型都是它自己的。"""
    _two_vendors(boot, {"harness_roles": {"subagent_model": "kimi-k3.1-pro"}})
    _subagent_section({"subagent_model": "glm-5.3"})
    j = client.get("/api/harness/subagent_model?name=Kimi").get_json()
    assert j["ok"] and j["name"] == "Kimi"
    assert j["chosen"] == "kimi-k3.1-pro" and j["subagent"] == "kimi-k3.1-pro"
    assert j["default_model"] == BIG and "kimi-k3.1-pro" in j["models"]
    assert client.get("/api/harness/subagent_model?name=没有的方案").status_code == 404


def test_subagent_model_panel_follows_the_session_that_is_on_another_vendor(boot, client):
    """带 sid 且会话在别的方案上：按那个会话算（不带就是默认方案）；指定的模型不在这一家
    表里时如实报出回退值。"""
    _two_vendors(boot, {"harness_roles": {"subagent_model": "glm-5.4"}})
    _put(SMALL, "Kimi")
    j = client.get("/api/harness/subagent_model?sid=%s" % SID).get_json()
    assert j["name"] == "Kimi" and j["default_model"] == BIG      # 方案的默认模型
    assert j["chosen"] == "glm-5.4" and j["subagent"] == BIG      # 表外 → 回退这一家的重档
    assert client.get("/api/harness/subagent_model").get_json()["name"] == "智谱"


def test_subagent_model_panel_tells_if_it_is_the_default_vendor(boot, client):
    """面板靠 is_default 分说明与保存提示——默认方案也有名字，不能按「有没有名字」判
    （2026-12-07 浏览器实测：按名字判，默认方案被当成别的方案）。"""
    _two_vendors(boot)
    assert client.get("/api/harness/subagent_model").get_json()["is_default"] is True
    assert client.get("/api/harness/subagent_model?name=Kimi").get_json()["is_default"] is False
    _put(SMALL, "Kimi")
    assert client.get("/api/harness/subagent_model?sid=%s" % SID).get_json()["is_default"] is False


def test_subagent_model_panel_tells_what_an_empty_choice_would_use(boot, client):
    """留空后会用什么：方案快照自带的子代理档位键（launch_env 原样下发）；没有 = 跟随
    主会话模型。指定了的时候 subagent 就是指定值，不能拿它冒充留空后的值。"""
    _two_vendors(boot, kimi_env={"CLAUDE_CODE_SUBAGENT_MODEL": "kimi-k2.6[1M]"})
    j = client.get("/api/harness/subagent_model?name=Kimi").get_json()
    assert j["chosen"] == "" and j["subagent"] == "" and j["fallback"] == "kimi-k2.6[1M]"
    _two_vendors(boot, kimi_env={"CLAUDE_CODE_SUBAGENT_MODEL": "kimi-k2.6[1M]"},
                 kimi_extra={"harness_roles": {"subagent_model": "kimi-k3.1-pro"}})
    j = client.get("/api/harness/subagent_model?name=Kimi").get_json()
    assert j["chosen"] == j["subagent"] == "kimi-k3.1-pro"
    assert j["fallback"] == "kimi-k2.6[1M]"           # 指定了，留空后的值照样如实给
    _two_vendors(boot)
    j = client.get("/api/harness/subagent_model?name=Kimi").get_json()
    assert j["fallback"] == "" and j["subagent"] == ""     # 没自带 → 跟随主会话模型


def test_subagent_model_panel_writes_one_vendor_only(boot, client):
    """改别的方案：只动它的方案快照，不碰全局 config。表外的模型、不存在的方案、没给值：拒。"""
    _two_vendors(boot)
    _subagent_section({"subagent_model": "glm-5.3"})
    r = client.post("/api/harness/subagent_model",
                    json={"name": "Kimi", "subagent_model": "kimi-k3.1-pro"}).get_json()
    assert r["ok"] and r["name"] == "Kimi" and r["subagent_model"] == "kimi-k3.1-pro"
    prof = next(p for p in _read_profiles(boot)["profiles"] if p["name"] == "Kimi")
    assert prof["harness_roles"] == {"subagent_model": "kimi-k3.1-pro"}
    # 面板再读：就是刚指定的那个
    j = client.get("/api/harness/subagent_model?name=Kimi").get_json()
    assert j["chosen"] == j["subagent"] == "kimi-k3.1-pro"
    # 全局 config（默认方案的）一个字没动
    assert cd._subagent_model_read() == "glm-5.3"
    # 清空 = 删键，回到跟随方案档位
    r = client.post("/api/harness/subagent_model",
                    json={"name": "Kimi", "subagent_model": ""}).get_json()
    assert r["ok"]
    prof = next(p for p in _read_profiles(boot)["profiles"] if p["name"] == "Kimi")
    assert "subagent_model" not in prof["harness_roles"]
    assert client.post("/api/harness/subagent_model",
                       json={"name": "Kimi", "subagent_model": "glm-5.4"}).status_code == 400
    assert client.post("/api/harness/subagent_model",
                       json={"name": "Kimi"}).status_code == 400            # 没给值
    assert client.post("/api/harness/subagent_model",
                       json={"name": "没有的方案", "subagent_model": BIG}).status_code == 404


def test_subagent_model_panel_on_the_default_vendor_writes_the_global_config(boot, client):
    """不带方案名（或就是默认方案）：写 config.json，并同步进默认方案的快照（切方案不被
    旧快照打回）。带窗口后缀的名字存裸名。"""
    _two_vendors(boot)
    r = client.post("/api/harness/subagent_model",
                    json={"subagent_model": "glm-5.3[1M]"}).get_json()
    assert r["ok"] and r["subagent_model"] == "glm-5.3" and r["synced"] == "智谱"
    assert cd._subagent_model_read() == "glm-5.3"
    dflt = next(p for p in _read_profiles(boot)["profiles"] if p["name"] == "智谱")
    assert dflt["harness_roles"] == {"subagent_model": "glm-5.3"}
    j = client.get("/api/harness/subagent_model").get_json()
    assert j["name"] == "智谱" and j["chosen"] == j["subagent"] == "glm-5.3"
    # 就是默认方案：同一条路
    assert client.post("/api/harness/subagent_model",
                       json={"name": "智谱", "subagent_model": ""}).get_json()["ok"]
    assert cd._subagent_model_read() == ""


def test_agent_models_report_the_users_own_definitions(boot, client):
    """只扫用户自己放进 ~/.claude/agents 的代理定义（frontmatter 的 name / model）；
    不再有随进程注入的角色。"""
    _two_vendors(boot)
    agents = boot.home / ".claude" / "agents"
    agents.mkdir()
    (agents / "my-helper.md").write_text(
        "---\nname: my-helper\nmodel: kimi-k2.6\n---\n只管一件事\n", encoding="utf-8")
    (agents / "no-model.md").write_text("---\nname: no-model\n---\n没写模型\n", encoding="utf-8")
    j = client.get("/api/harness/agent_models").get_json()
    assert j["ok"] and j["agents"] == {"my-helper": "kimi-k2.6"} and "injected" not in j


def test_bot_saw_result_and_last_assistant_ignore_subagent_mirrors():
    """机器人等回复时：带镜像字段的 result/assistant 帧不算主链结果（P1-1）。"""
    from src.lanzi import bot as BOT
    C = BOT.HikLinkBotController
    evs = [
        {"kind": "event", "data": {"type": "assistant",
         "parent_tool_use_id": "call-1",
         "message": {"content": [{"type": "text", "text": "子代理中间文本"}]}}},
        {"kind": "event", "data": {"type": "result", "parent_tool_use_id": "call-1",
                                   "result": "镜像"}},
        {"kind": "event", "data": {"type": "assistant",
         "message": {"content": [{"type": "text", "text": "主链正文"}]}}},
        {"kind": "event", "data": {"type": "result", "result": "主链结果"}},
    ]

    class _S:
        def __init__(self, n):          # 事件流只到前 n 条（n=0 为全部）
            self.n = n
        def get_events_after(self, after_seq):
            return evs[:self.n] if self.n else list(evs)

    assert C._saw_result(_S(2), 0) is False, "只有镜像 result：不算主链回合结束"
    assert C._saw_result(_S(0), 0) is True
    assert C._last_assistant(_S(1), 0) == "", "只有镜像 assistant：没有可用答案"
    assert C._last_assistant(_S(0), 0) == "主链正文", "镜像 assistant 文本不当最终答案"


def test_renew_bot_after_switch_skips_kill_while_background_is_busy(monkeypatch):
    """切方案收尾：机器人会话有后台子代理/后台命令在飞时，锁内复检拦住不 kill。"""
    import threading
    import src.harness.claude_default as cd
    killed = []

    class _Sess:
        alive = True
        busy = False
        _start_lock = threading.RLock()
        def bg_busy(self):
            return True
        def kill_proc(self, quiet=False):
            killed.append(quiet)
        def revive_if_dead(self):
            return True

    s = _Sess()

    class _Ctl:
        def _session(self):
            return s
    fake = type("H", (), {"_controller": _Ctl()})
    orig = cd._cap
    class _Cap:
        def lookup(self, dom, name):
            return fake
    monkeypatch.setattr(cd, "_cap", _Cap())
    try:
        cd._renew_bot_after_switch()
    finally:
        monkeypatch.setattr(cd, "_cap", orig)
    assert killed == [], "后台任务在飞：不 kill 进程"
