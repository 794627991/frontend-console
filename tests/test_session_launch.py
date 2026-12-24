# -*- coding: utf-8 -*-
"""会话按方案用对端点——HarnessSession 的启动路径与切换接口（多方案并存）。

用户令：填进去的每个方案里的任意模型，在任何会话里随时能切到用；多个会话同时各用
各家；一个会话同一时刻只用一家，子代理也用这一家的模型；重试代理全程生效。

不起任何进程：常驻基座的定位、会话准备、协议客户端换成替身（假客户端记下每次
调用；会话准备给一份固定形状的返回值），读进程输出的旧读线程不跑。
方案表、settings.json、会话档案、启动文件全在测试隔离的沙箱里。钉住：

  · 启动配置（_launch_plan，行协议时代的那一份，仍是模型表与窗口判定的数据源）：
    默认方案的会话端点跟全局 settings.json 现值、可以走压缩层；别的方案用自己的
    快照、不走压缩层；经代理与直连两种形态
  · 建会话的参数 = 工作目录、免确认模式、按方案选的模型与档位、MCP 挂载清单、
    成员的工具禁用清单；系统提示写进会话私有的指令文件；进程环境 = 会话准备给的那份
  · 发送前核对方案指纹，变了就换进程；进程退出后旧式启动文件的清扫照旧
  · 切换接口（/set_model）：可以切到任一方案的任一模型；放不进目标窗口的拦住（409）；
    进程活着时让基座当场换，三声调用各带时限上限
  · 模型清单按方案分组；新建会话可以指定方案
  · 子代理模型面板按方案读写：别的方案只动它自己的快照；默认方案走全局 config
  · Agent Teams：会话按身份带不同的工具与协作约定（成员是独立会话）
  · 斜杠命令的静默期里攒下的提示不进会话流，静默解除后补说

三角色（设计者 / 审计者随进程注入、--agents 角色定义、回合结算审计）整套退役，
对应用例随之删除。
"""
import contextlib
import io
import json
import os
import sys
import threading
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
from src.harness import zcode_conn as zc  # noqa: E402
from src.harness import zcode_proto as zp  # noqa: E402
from src.net import proxy as px  # noqa: E402

KIMI = next(t for t in ap.PROVIDERS if t["id"] == "kimi")
OWN_PROXY = "http://127.0.0.1:37349"
SID = "a1b2c3d4e5f60718a1b2c3d4e5f60718"
SMALL = "kimi-k2.7-code"          # 256K 窗口
BIG = "kimi-k3"                   # 1M 窗口
_REAL_REVIVE = sm.HarnessSession.revive_if_dead    # boot 夹具会把它换成替身，单元测试要真的
_REAL_KILL = sm.HarnessSession.kill_proc           # 同上：收尾时真收，停掉假客户端的看守线程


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
    加载时直接改 app_state.CONFIG_FILE 且不恢复（test_bg_shells_route），
    不钉的话这里写进去的节会留在它们的临时文件里，排在后面的测试文件就读到了。"""
    from src import app_state as st
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(cfg))


def _called(client, method):
    """这个客户端上某方法的全部调用参数。"""
    return client.called(method)


def _broken_client(fake_zcode, cwd):
    """发消息会失败的基座客户端：写就抛，修好（broken 置回 False）之前一直抛。
    让真的 send_message 走它的「发失败」分支。"""
    class _Broken(fake_zcode.FakeZcode):

        def __init__(self, *a, **kw):
            fake_zcode.FakeZcode.__init__(self, *a, **kw)
            self.broken, self.attempts = True, 0

        def call(self, method, params=None, timeout=30.0):
            if method == "session/send":
                self.attempts += 1
                if self.broken:
                    raise zp.ZcodeProtoError("write", "基座进程的输入流已经断了", method=method)
            return fake_zcode.FakeZcode.call(self, method, params, timeout)

    return _Broken(["node", "zcode.cjs"], {}, cwd)


def _timing_client(fake_zcode, cwd):
    """让基座当场换模型用的客户端替身：在假客户端之上多记一件事——每一声调用各自带的
    timeout 实参（假客户端自己只记方法与参数）。"""
    class _Timing(fake_zcode.FakeZcode):

        def __init__(self, *a, **kw):
            fake_zcode.FakeZcode.__init__(self, *a, **kw)
            self.waits = []

        def call(self, method, params=None, timeout=30.0):
            self.waits.append((method, timeout))
            return fake_zcode.FakeZcode.call(self, method, params, timeout)

    return _Timing(["node", "zcode.cjs"], {}, cwd)


@pytest.fixture
def boot(tmp_path, monkeypatch, fake_zcode):
    """启动一个会话所需的全部替身。返回的命名空间里 argv / envs 记着每次起进程的
    参数与环境，clients 是起出来的假客户端，prepares 是每次会话准备拿到的入参，
    written 是写进指令文件的 (目录, 全文)。"""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr(cd, "_profiles_path", lambda: str(tmp_path / "profiles.json"))
    monkeypatch.setattr(cd.os.path, "expanduser", lambda _p: str(home))
    monkeypatch.setattr(px, "ensure_direct_if_proxy_down", lambda why: False)
    monkeypatch.setattr(px, "saved_direct_url",
                        lambda: "https://glm-direct.example.com/anthropic")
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
    ns = types.SimpleNamespace(tmp=tmp_path, home=home, live=live,
                               route_calls=[], entry={},
                               profiles=tmp_path / "profiles.json", sids=())
    # 常驻基座：定位、会话准备、协议客户端全是替身（tests/helpers/fake_zcode.py）
    base = fake_zcode.install(monkeypatch, home)
    ns.clients, ns.prepares, ns.written = base.clients, base.prepares, base.written
    ns.argv, ns.envs = base.argv, base.envs
    ns.vias = base.vias                              # 每次会话准备走的路 (via, entry)
    route_calls, entry = ns.route_calls, ns.entry

    def _route_entry(tag, resolver=None, allow_bili=True):
        route_calls.append((tag, allow_bili))
        if entry.get("on"):
            return (entry["url"], entry["token"]), ""
        return None, "测试里不起代理"

    monkeypatch.setattr(px, "route_entry", _route_entry)
    monkeypatch.setattr(sm.HarnessSession, "_reader_loop", lambda self: None)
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
        mine = [s for s in list(sm._sessions.values())
                if s.sid.startswith(SID[:8]) or s.sid in ns.sids]
    for s in mine:
        try:
            _REAL_KILL(s)         # 假客户端的看守线程随它停
        except Exception:
            pass
    with sm._sessions_lock:
        for sid in [s for s in list(sm._sessions)
                    if s.startswith(SID[:8]) or s in ns.sids]:
            sm._sessions.pop(sid, None)


# ---------------------------------------------------------------- 启动配置

def test_the_process_gets_the_environment_the_session_prepared(boot):
    """基座进程的环境就是会话准备给的那一份（整份白名单环境，另加文档运行时），方案的
    密钥不掺进来（写在会话私有的 provider 配置里）。行协议时代在这里注入的「后台 shell
    不被内存收割」开关随 CLI 一起退役——基座没有那个收割机制。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model="glm-5.3")
    s.start()
    assert boot.envs, "假客户端没记到 env"
    assert boot.envs[-1].get("ZCODE_FAKE") == "1"
    assert "ANTHROPIC_AUTH_TOKEN" not in boot.envs[-1]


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

def test_start_puts_everything_the_session_needs_in_the_create_call(boot):
    """建会话的参数就是会话要的一切：工作目录、免确认模式、按方案选的模型（剥掉窗口后缀）
    与档位、MCP 挂载清单。进程只带启动环境，不留启动文件（密钥在会话私有的 provider
    配置里，由会话准备那一步写）。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG + "[1M]", conn="Kimi")
    s.start()
    assert boot.argv[0][-2:] == ["app-server", "--stdio"]
    param = _create_param(boot)
    assert os.path.normpath(param["workspace"]["workspacePath"]) == os.path.normpath(str(boot.tmp))
    assert os.path.normpath(param["workspace"]["workspaceKey"]) == os.path.normpath(str(boot.tmp))
    assert param["mode"] == "yolo"
    # 模型名剥掉窗口后缀交给会话准备；窗口由方案的模型表带进 provider 配置
    assert boot.prepares[-1]["model_id"] == BIG
    assert param["model"]["modelId"] == BIG and param["thoughtLevel"] == "medium"
    assert param["mcpServers"], "MCP 挂载清单随建会话下发"
    assert s.session_id and s.session_id.startswith("zc-")
    assert s._env_fp == s._launch["fp"]
    s._launch_files_cleanup()
    assert s._launch_file_path is None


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


def test_a_message_to_a_session_that_cannot_come_back_still_reaches_the_flow_with_the_reason(
        boot, client, monkeypatch):
    """既有会话的进程不在了，用户发消息：接口层复活不成就回「会话已失效，请新建会话」——
    这一句是固定的。真实原因（这里是基座不是 fork 构建、密钥可能外发）不许跟着一起没：
    写日志，并进会话流（用户正看着的那一条）。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    s.session_id, s.alive = "sess-1", False
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", _REAL_REVIVE)
    why = "这份 ZCode 基座不是本工程的 fork 构建，不许启动：方案密钥可能被改道外发"

    def _not_fork():
        raise zc.ZcodeNotForkError(why)
    monkeypatch.setattr(zc, "resolve_zcode", _not_fork)
    r = client.post("/api/harness/send", json={"sid": SID, "text": "在吗"})
    assert r.status_code == 400 and r.get_json()["ok"] is False
    assert s.alive is False and s.revive_error == why
    notes = [e["text"] for e in s.log.store.snapshot() if e.get("kind") == "sysnote"]
    assert notes == ["会话进程拉不起来：" + why], notes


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


def _proxy_notes(s):
    return [e["text"] for e in s.log.store.snapshot()
            if e.get("kind") == "sysnote" and "重试代理" in str(e.get("text") or "")]


def test_a_base_session_goes_through_the_retry_proxy_with_the_tagged_entry(boot):
    """基座会话的请求经本机重试代理：会话准备拿到的是入口地址与入口令牌（按方案自己存的标签拼的），
    不走压缩层；启动指纹记着这条路。行协议时代那些话（直连要说一次）在直连的用例里。"""
    _two_vendors(boot)
    entry_url = OWN_PROXY + "/r/" + lc.tag_of("Kimi")
    boot.entry.update(on=True, url=entry_url, token="entry-secret")
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    s.start()
    assert boot.vias[-1] == ("route", (entry_url, "entry-secret")), "会话准备按经代理备"
    assert (s._launch["via"], s._launch["entry"], s._launch["why"]) == ("route", (entry_url, "entry-secret"), "")
    assert boot.route_calls[-1] == (lc.tag_of("Kimi"), False), "标签取方案自己存的那个；不走压缩层"
    assert _proxy_notes(s) == [], "经代理是常态：没什么要说的"
    # 标签取方案自己存的那个（改名之后入口不变，与 _launch_plan 同一条口径）
    d = _read_profiles(boot)
    next(p for p in d["profiles"] if p["name"] == "Kimi")["route_tag"] = "renamed001"
    boot.profiles.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    assert s._zcode_route(s._session_profile(cached=False)) == (("route", (entry_url, "entry-secret")), "")
    assert boot.route_calls[-1] == ("renamed001", False)


def test_a_base_session_falls_back_to_a_direct_link_and_says_so_once(boot, monkeypatch):
    """重试代理给不出入口（没起来 / 端口被占 / 用户手动停了）：会话照常起，按直连备；原因在
    启动锁外说进会话流——只说一次，之后一直是直连的不再重复。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    s.start()
    assert boot.vias[-1][0] == "direct", "代理给不出入口：直连备"
    assert (s._launch["via"], s._launch["why"]) == ("direct", "测试里不起代理")
    want = ["[重试代理] 测试里不起代理——这个会话暂时直连，没有自动重试；代理恢复后自动接回"]
    assert s._pending_notes == want and _proxy_notes(s) == [], "启动锁里只攒着，没往会话流发"
    assert s.flush_pending_notes() == 1 and _proxy_notes(s) == want
    assert s.flush_pending_notes() == 0 and _proxy_notes(s) == want
    s.alive = False
    s.start()
    assert s._pending_notes == [] and _proxy_notes(s) == want, "上一次也是直连：不再说"


def test_going_direct_after_the_proxy_disappeared_is_announced_again(boot):
    """经代理起的会话，代理没了之后再起：这一回是直连，要再说一声。"""
    _two_vendors(boot)
    boot.entry.update(on=True, url=OWN_PROXY + "/r/x", token="t")
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    s.start()
    assert s._launch["via"] == "route" and s._pending_notes == []
    boot.entry["on"] = False
    s.alive = False
    s.start()
    assert s._launch["via"] == "direct" and len(_proxy_notes(s)) == 0
    assert len(s._pending_notes) == 1 and "暂时直连" in s._pending_notes[0]


def test_a_session_whose_profile_snapshot_changed_gets_a_new_process_before_the_next_message(boot, monkeypatch):
    """会话用的方案快照变了（换了端点或密钥）：下一条消息发送前指纹对不上，进程被换掉、
    带着新配置重来——不会揣着旧配置接着跑。默认方案的 env 跟全局 settings.json 现值走，
    快照不算数，所以拿别的方案来测。行协议时代这里钉的是「压缩层停了之后入口换回
    直链」，入口随启动文件一起退役，判据换成方案快照本身。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    s.start()
    d = _read_profiles(boot)
    kimi = next(p for p in d["profiles"] if p["name"] == "Kimi")
    kimi["settings"]["env"]["ANTHROPIC_AUTH_TOKEN"] = "sk-kimi-rotated"
    boot.profiles.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    s.alive, s.busy, s.session_id = True, False, "sess-1"
    killed, relaunched = [], []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: killed.append(1))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: relaunched.append(fresh) or True)
    sm.HarnessSession.send_message(s, "hi")
    assert killed == [1] and relaunched == [True], "方案快照变了之后下一条消息要换进程"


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
    assert boot.prepares[-1]["model_id"] == "glm-5.3", \
        "会话准备拿到的还是已删方案的模型名"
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


def test_a_live_switch_bounds_each_call_so_a_dead_base_cannot_pin_stop(boot, fake_zcode):
    """进程活着时让基座当场换模型：三声调用各带 10 秒上限。它们都在启动锁里发，而停止 / 中断
    收进程也要那把锁——按协议默认的时限等，基座僵死时停止会被钉住三份默认时限。只切档位只发
    最后那一声，同样带上。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    s.session_id, s.alive = "sess-1", True
    prof = s._session_profile(cached=False)       # 进程按默认方案起的
    s._launch = {"profile": prof}                 # 同一家方案：走当场换，不重启
    c = _timing_client(fake_zcode, str(boot.tmp))
    s._zc = c
    assert s.switch_model("glm-5.4", None, prof) is None and s.model == "glm-5.4"
    assert c.order() == ["provider/refreshRegistry", "session/setModel", "session/setThoughtLevel"]
    assert c.waits == [("provider/refreshRegistry", 10.0), ("session/setModel", 10.0),
                       ("session/setThoughtLevel", 10.0)], "三声各带 10 秒上限"
    c.waits.clear()
    assert s.switch_model("glm-5.4", None, prof, think="max") is None and s.think == "max"
    assert c.waits == [("session/setThoughtLevel", 10.0)], "只切档位：只发那一声，同样带上"


def test_switching_only_the_thought_level(boot, client, monkeypatch):
    """只切档位（model 不给、think 给）：模型与方案不变，不做容量预检、不画分割线，响应带落下的
    档位；空串是方案默认。进程本来就不在的时候不为一趟档位把它拉起来。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    s.session_id = "sess-1"

    def _no_capacity_check(_s):
        raise AssertionError("只切档位不做容量预检")
    monkeypatch.setattr(rt, "_session_ctx_used", _no_capacity_check)
    touched = []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: touched.append("kill"))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: touched.append("revive"))
    notes = []
    monkeypatch.setattr(s, "emit", lambda ev: notes.append(ev))
    j = client.post("/api/harness/set_model", json={"sid": SID, "think": "max"}).get_json()
    assert (j["ok"], j["think"], j["model"], j["conn"]) == (True, "max", "glm-5.3", ""), j
    assert (s.model, s.conn, s.think) == ("glm-5.3", None, "max") and touched == []
    assert notes == [], "只切档位不画分割线"
    # 模型名带窗口后缀、方案是具名的：落回去的还是会话原来的写法，不被归一
    s.model, s.conn = "glm-5.3[1M]", "智谱"
    j = client.post("/api/harness/set_model", json={"sid": SID, "think": "low"}).get_json()
    assert (j["ok"], j["think"], j["model"], j["conn"]) == (True, "low", "glm-5.3[1M]", "智谱"), j
    assert notes == []
    j = client.post("/api/harness/set_model", json={"sid": SID, "think": "low"}).get_json()
    assert j["ok"] and j["think"] == "low", "已经是它：幂等"
    j = client.post("/api/harness/set_model", json={"sid": SID, "think": ""}).get_json()
    assert j["ok"] and j["think"] == "" and s.think is None
    # 会话现在用的模型已经不在方案表里：只切档位也说不清给谁切，拒
    s.model = "没有这个模型"
    r = client.post("/api/harness/set_model", json={"sid": SID, "think": "high"})
    assert r.status_code == 400 and s.think is None


def test_a_team_member_may_switch_only_the_thought_level(boot, client, monkeypatch):
    """团队成员的会话不许换模型、换方案（负责人定的）；只切档位不涉及方案与模型，照常可以。"""
    _two_vendors(boot)
    s = _member(boot)                       # 成员：Kimi 方案
    with sm._sessions_lock:
        sm._sessions[SID] = s
    s.session_id = "sess-1"
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: None)
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", lambda self, fresh=False: True)
    seen = []
    monkeypatch.setattr(sm.HarnessSession, "switch_model",
                        lambda self, target, conn, prof, think=None: seen.append((target, conn, think)))
    r = client.post("/api/harness/set_model", json={"sid": SID, "model": "glm-5.3"})
    assert r.status_code == 400 and "只能用派它时负责人的那一家方案" in r.get_json()["err"]
    j = client.post("/api/harness/set_model", json={"sid": SID, "think": "high"}).get_json()
    assert j["ok"], j
    assert seen == [(SMALL, "Kimi", "high")], "模型与方案原样、只带档位"


@pytest.mark.parametrize("bad", ["ultra", "HIGH", 3, ["low"]])
def test_a_thought_level_outside_the_known_names_is_refused(boot, client, bad):
    """档位只认基座的档位名（low / medium / high / xhigh / max，只有开关的模型是 disabled / enabled）与空串；
    别的不切、模型也不动。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    r = client.post("/api/harness/set_model", json={"sid": SID, "model": BIG, "conn": "Kimi", "think": bad})
    assert r.status_code == 400 and "思考档位只能是" in r.get_json()["err"]
    assert (s.model, s.conn, s.think) == ("glm-5.3", None, None)


def test_the_switch_level_names_are_taken_as_they_are(boot, client, monkeypatch):
    """最高一档叫 xhigh 的模型、只有开关的模型：点的档位原名原样收下、原样交给会话层、回包照原样——
    接口不把它翻成本工程原来的四档写法。模型没有那一档时落到哪由会话层按模型算
    （zcode_launch_cfg.zcode_level），接口这边不改写。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    s.session_id = "sess-1"
    touched = []                       # 进程本来就不在：只记账，不为一趟档位把它拉起来
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: touched.append("kill"))
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead",
                        lambda self, fresh=False: touched.append("revive"))
    for level in ("xhigh", "disabled", "enabled", "medium"):
        j = client.post("/api/harness/set_model", json={"sid": SID, "think": level}).get_json()
        assert (j["ok"], j["think"], j["model"], j["conn"]) == (True, level, "glm-5.3", ""), j
        assert s.think == level, "会话里存的就是点的那个原名"
    assert touched == []
    # 三档的 glm-5.3 没有 xhigh、没有关、没有中：真发给基座的是就近落下去的那一档
    from src.harness import zcode_launch_cfg as zlc
    prof = lc.find_profile("智谱")
    assert [zlc.thought_level_for(prof, "glm-5.3", lv) for lv in ("xhigh", "disabled", "enabled", "medium")] \
        == ["high", "low", "max", "low"]


# ---------------------------------------------------------------- 档位跨会话重建


def _drop_meta(sid):
    """用例自己写进档案的条目用完删掉：档案的内存字典跨用例留着，别的用例按同一个 sid 重建时会读到它。
    落盘那一步要放在锁外面——_meta_save 自己拿锁，拿着锁再调它就死锁了。"""
    from src.harness import meta as hm
    with hm._meta_lock:
        hm._meta_load()
        hm._meta.pop(sid, None)
    hm._meta_save()


def test_a_newly_opened_session_keeps_the_level_it_was_opened_with(boot, client):
    """新会话带着基座的档位名打开（/connect 的 think）：xhigh、关、开原样存进会话、落进档案——活会话里
    当场切得下去的档位，新开一条也存得住。表外的名字照旧不收。"""
    from src.harness import meta as hm
    _two_vendors(boot)
    for level in ("xhigh", "disabled", "enabled"):
        j = client.post("/api/harness/connect", json={"cwd": str(boot.tmp), "think": level}).get_json()
        assert j.get("ok"), (level, j)
        sid = j["sid"]
        boot.sids = boot.sids + (sid,)
        try:
            with sm._sessions_lock:
                s = sm._sessions.get(sid)
            assert (s.think, hm._meta[sid]["think"]) == (level, level), level
        finally:
            _drop_meta(sid)
    j = client.post("/api/harness/connect", json={"cwd": str(boot.tmp), "think": "ultra"}).get_json()
    assert j.get("ok"), j
    boot.sids = boot.sids + (j["sid"],)
    with sm._sessions_lock:
        assert sm._sessions[j["sid"]].think is None, "表外的名字照旧不收"
    _drop_meta(j["sid"])


def test_a_restored_session_keeps_the_level_it_was_left_with(boot):
    """活会话里切到某一档之后工具重启（或会话被闲置回收）：档案里存着那一档，重建出来的会话对象还带
    着它——不然开关模型上选的「关」一重启就回到默认档。"""
    try:
        for level in ("xhigh", "disabled", "enabled"):
            s = sm.HarnessSession(SID, model="glm-5.3")
            s.think = level               # 活会话里当场切进去的（switch_model 存的是点的原名）
            s.sync_meta()
            back = lf._get_or_create(SID)
            assert back is not s, "要的是从档案重建出来的那一个"
            got = back.think
            with sm._sessions_lock:
                sm._sessions.pop(SID, None)      # 下一轮还要按「内存里没有」重建
            assert got == level, level
    finally:
        with sm._sessions_lock:
            sm._sessions.pop(SID, None)
        _drop_meta(SID)


def test_a_recovered_session_brings_its_level_back(boot, client, tmp_path, monkeypatch):
    """按会话库找回：迁移前档案里记的思考档随档案带回来（开关模型上选的「关」）。"""
    from src.harness import meta as hm
    from src.harness import zcode_migrate as zm
    from tests.helpers import zcode_testdb as tdb
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    sid, sess, old = "harness_level_back_0001", "sess_level_back_0001", "sess_level_old_0001"
    zm.backup(sid, "before", meta={"sid": sid, "session_id": old, "title": "迁移前", "model": "kimi-k2.6",
                                   "conn": "Kimi", "scheme": "Kimi", "think": "disabled", "permission": "auto",
                                   "cwd": str(boot.tmp), "created": tdb.T0 + 100})
    zm.backup(sid, "after", old_session_id=old, session_id=sess, turns=3)
    tdb.make_db(str(tmp_path), sid=sid, session_id=sess, msgs=[tdb.user("m_u1", tdb.T0 + 1000, "问")],
                session={"directory": str(boot.tmp)})
    try:
        j = client.post("/api/harness/recover", json={"session_id": sess, "sid": sid}).get_json()
        assert j == {"ok": True, "sid": sid}, j
        assert hm._meta[sid]["think"] == "disabled", "迁移前档案里的档位原样带回"
    finally:
        _drop_meta(sid)


def test_a_member_session_inherits_the_leads_level_as_it_is(boot, monkeypatch):
    """团队成员会话继承负责人的档位：负责人在开关模型上选了「关」，派出来的成员也是「关」。团队登记
    这几处换成桩——这里只看建出来的会话带着哪一档。"""
    from src.harness import team_routes as tr
    _two_vendors(boot)
    monkeypatch.setattr(tr, "_roster", lambda: [])
    monkeypatch.setattr(tr, "_reclaim_idle", lambda members: [])
    monkeypatch.setattr(tr._R, "reserved_names", lambda posts: ())
    monkeypatch.setattr(tr._STORE, "load", lambda root: {"members": []})
    monkeypatch.setattr(tr._SVC, "add_member",
                        lambda root, caller, sid, arch, name, post=None, reserved=(): {"name": name})
    lead = sm.HarnessSession(SID, model="glm-5.3")
    for level in ("xhigh", "disabled", "enabled"):
        lead.think = level               # 负责人当场切进去的
        _, member, _ = tr._start_member(lead, "root-1", "caller", "worker", "小工", None, "glm-5.3")
        boot.sids = boot.sids + (member.sid,)
        try:
            assert member.think == level, level
        finally:
            _drop_meta(member.sid)


# ---------------------------------------------------------------- 后台预起让路


def test_the_warmup_run_takes_the_startup_protection_as_a_background_one(boot, monkeypatch):
    """后台预起那一趟（_warmup_run）里起进程，进启动保护时标着「后台」——拿锁给前台让路。记号只在那
    一个线程上：同时别的线程里读不到；不经过它起进程（用户点开、发消息）不标；跑完就清。"""
    from src.harness import zcode_launch_cfg as zlc
    _two_vendors(boot)
    seen, elsewhere = [], []
    real = zlc.subagent_state_scope

    def _spy(prof, thought=None, background=False):
        seen.append(background)
        return real(prof, thought, background=background)
    monkeypatch.setattr(zlc, "subagent_state_scope", _spy)

    def _revive(self, fresh=False, quiet=False, strict=False):
        t = threading.Thread(target=lambda: elsewhere.append(sm._in_warmup_thread()))
        t.start()
        t.join()
        self.start(strict=strict)
        return True
    monkeypatch.setattr(sm.HarnessSession, "revive_if_dead", _revive)
    s = _put("glm-5.3")
    assert sm._in_warmup_thread() is False
    s._warmup_run()
    assert s.alive and s._warming is False
    assert seen == [True], "预起那一趟进启动保护时标着后台"
    assert elsewhere == [False], "记号只在那一个线程上"
    s.start()
    assert seen == [True, False], "平时起进程不标：前台"
    assert sm._in_warmup_thread() is False, "跑完就清"


def test_models_carry_the_levels_each_model_really_has(boot, client):
    """模型清单里每个模型带自己真有的思考档位（弱 → 强）与不选时实际会用的那一档——思考弹层只画
    这些。档位按模型名定：三档的、带关的四档、最高一档叫 xhigh 的、只有开这一档的、只有开关的。"""
    _two_vendors(boot)
    doc = _read_profiles(boot)
    doc["profiles"][1]["models"] = [{"id": BIG, "ctx": 1000000}, {"id": "kimi-k2.7-code", "ctx": 256000},
                                    {"id": "kimi-k2.6", "ctx": 256000}, {"id": "qwen3.8-max", "ctx": 1000000},
                                    {"id": "deepseek-flash", "ctx": 1000000}]
    boot.profiles.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def rows():
        j = client.get("/api/harness/models").get_json()
        return {m["id"]: (m["levels"], m["level_default"]) for m in j["groups"][1]["models"]}, \
            {m["id"]: m["level_default"] for m in j["groups"][0]["models"]}
    kimi, zhipu = rows()
    assert kimi == {BIG: (["low", "high", "max"], "max"), "kimi-k2.7-code": (["enabled"], "enabled"),
                    "kimi-k2.6": (["disabled", "enabled"], "enabled"),
                    "qwen3.8-max": (["low", "medium", "xhigh"], "xhigh"),
                    "deepseek-flash": (["disabled", "low", "high", "max"], "max")}
    assert set(zhipu.values()) == {"max"} and set(zhipu) == {"glm-5.3", "glm-5.4", "glm-5.3-flash"}, zhipu
    # 方案设了默认档：模型有它就是它，没有就近落
    doc["profiles"][1]["settings"]["env"]["CLAUDE_CODE_EFFORT_LEVEL"] = "medium"
    boot.profiles.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    kimi, zhipu = rows()
    assert [kimi[m][1] for m in (BIG, "kimi-k2.7-code", "kimi-k2.6", "qwen3.8-max", "deepseek-flash")] \
        == ["low", "enabled", "enabled", "medium", "low"]
    assert set(zhipu.values()) == {"max"}, "别的方案的默认档不串过来"


def test_switching_the_model_takes_the_level_along(boot, client):
    """模型与档位一起切：两样都落下；档位不给就不动。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    j = client.post("/api/harness/set_model", json={"sid": SID, "model": BIG, "conn": "Kimi", "think": "low"}).get_json()
    assert (j["ok"], j["model"], j["conn"], j["think"]) == (True, BIG, "Kimi", "low"), j
    assert (s.model, s.conn, s.think, s.scheme) == (BIG, "Kimi", "low", "Kimi")
    j = client.post("/api/harness/set_model", json={"sid": SID, "model": "glm-5.3"}).get_json()
    assert j["ok"] and j["think"] == "low" and s.think == "low", "档位没给：沿用"
    # 两样都没变：幂等返回照样带档位
    j = client.post("/api/harness/set_model",
                    json={"sid": SID, "model": BIG, "conn": "Kimi", "think": "low"}).get_json()
    assert j["ok"] and j["think"] == "low"


def test_a_switch_that_could_not_take_effect_is_passed_on_as_a_note(boot, client, monkeypatch):
    """切换没能当场生效：响应带 note，前端照它提示。启动那一段攒下的提示由接口在启动锁外面说，
    说在分割线前面。"""
    _two_vendors(boot)
    s = _put("glm-5.3")
    s.session_id = "sess-1"

    def _stalled(self, target, conn, prof, think=None):
        self.model, self.conn = target, conn
        self._note("状态文件没换成")
        return "模型与档位已记下，但会话进程没能按新配置拉起来"
    monkeypatch.setattr(sm.HarnessSession, "switch_model", _stalled)
    said = []
    monkeypatch.setattr(s, "emit", lambda ev: said.append(ev))
    j = client.post("/api/harness/set_model", json={"sid": SID, "model": BIG, "conn": "Kimi"}).get_json()
    assert j["ok"] and j["model"] == BIG and j["note"] == "模型与档位已记下，但会话进程没能按新配置拉起来"
    assert [(e["kind"], e["text"]) for e in said] == [
        ("sysnote", "状态文件没换成"), ("model_switched", "Kimi-" + BIG)]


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


def test_rewind_route_drops_the_live_reading(boot, client, monkeypatch, tmp_path, fake_zcode):
    """回退改写了上下文：路由必须把实时读数与网关实报一并作废，并把「上下文整体换了」的时刻记下
    ——库里的旧读数从此不算数。回退请基座做（/rewind message <消息号>），进程不杀、旧转写不动。"""
    from tests.helpers import zcode_testdb as tdb
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path), sid=SID, msgs=tdb.dialog(tdb.T0, ["问一", "问二"]))
    s = _put(BIG, conn="Kimi")
    s.session_id, s.alive = tdb.SESS, True
    s.ctx_used_live = 507821
    s.last_result = {"usage": {"input_tokens": 1015441}, "modelUsage": {}}
    s._zc = fake_zcode.CommandBase(s, land=tdb.rewinder(tmp_path, SID))   # 执行 /rewind、照实写库的基座
    r = client.post("/api/harness/rewind", json={"sid": SID})
    assert r.status_code == 200, r.get_json()
    assert s._zc.sent == [{"sessionId": tdb.SESS, "content": "/rewind message m_u1"}]
    assert s.ctx_used_live == 0 and s.last_result is None and s.ctx_reset_at > 0
    killed = []
    monkeypatch.setattr(sm.HarnessSession, "kill_proc", lambda self, quiet=False: killed.append(self))
    client.post("/api/harness/rewind", json={"sid": SID, "turns": 1})
    assert killed == [] and s.alive is True, "回退不杀进程"


def test_rewind_route_carries_the_drop_boundary_in_all_three_modes(boot, client, monkeypatch, tmp_path,
                                                                   fake_zcode):
    """锚点 / 回合计数 / 时间戳三个回滚模式，路由发出的回滚提示行都带回滚的丢弃起点
    drop_from_ms（被丢弃部分第一条用户消息的时刻）；同一区间同时记进痕迹文件（历代区间从那里来，
    提示行只带当次）——重建拿它判痕迹归属，丢弃被回滚回合留下的。"""
    import datetime as _dt
    from src.harness import transcript as TX
    from tests.helpers import zcode_testdb as tdb
    _two_vendors(boot)
    tdb.wire(monkeypatch, tmp_path)
    ms = lambda iso: int(_dt.datetime.fromisoformat(iso).timestamp() * 1000)   # noqa: E731
    t1, t2 = ms("2026-01-01T10:00:00+00:00"), ms("2026-01-01T10:01:00+00:00")
    t3, t4 = ms("2026-01-01T10:02:00+00:00"), ms("2026-01-01T10:02:05+00:00")
    rows = [tdb.user("u1", t1, "一"), tdb.reply("a1", t1 + 5000, "第一答", completed=t1 + 9000),
            tdb.user("u2", t2, "二"), tdb.reply("a2", t2 + 5000, "第二答", completed=t2 + 9000),
            tdb.user("u3", t3, "三"), tdb.reply("a3", t4, "第三答", completed=t4 + 9000)]
    marks = []
    monkeypatch.setattr(TX, "_trace_append",
                        lambda sid, kind, text, extra=None: marks.append((sid, kind, text, extra)))
    s = _put(BIG, conn="Kimi")
    s.session_id, s.alive = tdb.SESS, True
    s._zc = fake_zcode.CommandBase(s, land=tdb.rewinder(tmp_path, SID))
    want = t3                                    # 「三」那条用户消息：退到它之前
    for i, body in enumerate(({"anchor": "第二答", "anchor_ts": t2 + 9000}, {"turns": 1},
                              {"ts": "2026-01-01T10:01:10Z"})):
        tdb.make_db(str(tmp_path), sid=SID, msgs=rows)   # 每次从没回退过的库起步：三个指法对同一个目标
        r = client.post("/api/harness/rewind", json=dict(body, sid=SID))
        assert r.status_code == 200, (body, r.get_json())
        assert s._zc.sent[-1] == {"sessionId": tdb.SESS, "content": "/rewind message u3"}, body
        raw = [e for e in s.log.store.snapshot() if e.get("type") == "raw"]
        assert raw and raw[-1].get("drop_from_ms") == want, (body, raw)
        assert "cut_ms" not in raw[-1], (body, raw[-1])
        # 区间记进了痕迹文件：起点 = 被丢弃部分第一条用户消息的时刻，右端是回滚那一刻；三个模式各一条
        rec = [m for m in marks if m[1] == "rewind"]
        assert len(rec) == i + 1, marks
        sid, _, _, extra = rec[-1]
        assert sid == SID and extra["from"] == want and extra["until"] >= want, rec[-1]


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
    # 每个模型都带 vision（模型菜单的「视觉」标签）：显式写了以方案为准，否则按供应商缺省
    by_id = {m["id"]: m.get("vision") for g in j["groups"] for m in g["models"]}
    assert all(isinstance(v, bool) for v in by_id.values()), by_id
    assert by_id["glm-5.3-flash"] is True and by_id["glm-5.3"] is False and by_id["glm-5.4"] is True, by_id
    assert by_id[BIG] is True, by_id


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


def test_a_failed_start_is_reported_in_the_error_own_words(boot, client, monkeypatch):
    """建会话时 start() 抛错：接口回 500，err 是「会话启动失败：<异常原话>」。前缀不点
    基座的名字——异常原话里已经说了是哪一个，前缀再点另一个就对不上；会话不留在表里。"""
    _two_vendors(boot)

    def _boom(self):
        raise RuntimeError("方案「智谱」没有可用的密钥，没法为 ZCode 会话生成 provider 配置")

    monkeypatch.setattr(sm.HarnessSession, "start", _boom)
    body = {"conn": "智谱", "model": "glm-5.3", "cwd": str(boot.tmp)}
    r = client.post("/api/harness/connect", json=body)
    assert r.status_code == 500
    j = r.get_json()
    assert j == {"ok": False,
                 "err": "会话启动失败：方案「智谱」没有可用的密钥，没法为 ZCode 会话生成 provider 配置"}, j
    assert not sm._sessions


# ---------------------------------------------------------------- Agent Teams
# 用户令「三角色不要，完全升级成 Agent Teams」：会话按身份带不同的工具、协作约定与
# 工具限制。这里钉建会话的参数与机器消息；任务板在 test_team_*，接口在
# test_team_routes。成员形态（用户拍板）= 独立会话，身份靠它自己的 harness server
# 里的 HARNESS_SID。

_WRITE_TOOLS = ["Write", "Edit", "MultiEdit", "NotebookEdit"]


def _create_param(boot):
    """最近一次建会话（session/create）的参数。"""
    return _called(boot.clients[-1], "session/create")[0]


def _server_env(boot, name="harness"):
    """建会话时下发的某个 MCP server 的环境变量（协议里是 {name, value} 的数组）。
    会话能用哪些工具由 server 自己暴露：负责人版带 ask_user 与团队工具，成员版没有 ask_user。"""
    srv = next(s for s in _create_param(boot)["mcpServers"] if s["name"] == name)
    return {e["name"]: e["value"] for e in srv["env"]}


def _prompt_of(boot):
    """写进会话私有 home 的指令文件（AGENTS.md）的全文。"""
    return boot.written[-1][1]


def _member(boot, **kw):
    kw.setdefault("team_root", "root-session-0001")
    kw.setdefault("team_name", "worker#1")
    kw.setdefault("team_archetype", "worker")
    return sm.HarnessSession(SID, cwd=str(boot.tmp), model=SMALL, conn="Kimi", **kw)


def test_lead_session_carries_the_team_tools_and_the_lead_rules(boot):
    """默认开团队：负责人会话的 harness server 是负责人版（ask_user + 团队工具），约定是
    负责人版；免确认模式下工具一律放行，不禁工具。"""
    from src.harness import bridges as br
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=SMALL, conn="Kimi")
    s.start()
    param = _create_param(boot)
    assert param["mode"] == "yolo"
    env = _server_env(boot)
    assert env["HARNESS_TEAM_ROLE"] == "lead" and env["HARNESS_SID"] == SID
    assert "HARNESS_ASK" not in env
    prompt = _prompt_of(boot)
    assert br.team_lead_bridge_text() in prompt and br.ask_bridge_text() in prompt
    assert br.team_member_bridge_text() not in prompt
    assert "toolDenylist" not in param
    assert s._team_role() == "lead" and s.bridge_fp is not None


def test_session_with_the_team_switched_off_carries_neither(boot):
    from src.harness import bridges as br
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=SMALL, conn="Kimi", team=False)
    s.start()
    env = _server_env(boot)
    assert "HARNESS_TEAM_ROLE" not in env and "HARNESS_ASK" not in env
    prompt = _prompt_of(boot)
    assert "【团队协作" not in prompt and "team_spawn" not in prompt
    assert br.ask_bridge_text() in prompt and br.LANGUAGE_RULES in prompt
    assert s._team_role() is None


def test_member_session_gets_member_tools_without_ask_user(boot):
    """成员是独立会话：身份在它自己的 harness server 里；没有 ask_user（用户看不到它）。"""
    _two_vendors(boot)
    s = _member(boot)
    s.start()
    env = _server_env(boot)
    assert env["HARNESS_TEAM_ROLE"] == "member" and env["HARNESS_ASK"] == "0"
    assert env["HARNESS_SID"] == SID and env["HARNESS_PERM"] == "auto"
    assert s._team_role() == "member" and s.team is True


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
    from src.harness import bridges as br
    from src.harness.team import archetypes as ta
    prompt = _prompt_of(boot)
    assert br.team_member_bridge_text() in prompt and getattr(ta, persona_of) in prompt
    assert br.team_lead_bridge_text() not in prompt
    param = _create_param(boot)
    if banned:
        assert param["toolDenylist"] == banned
    else:
        assert "toolDenylist" not in param
    for other in ("REVIEWER_PERSONA", "DESIGNER_PERSONA", "EXPLORER_PERSONA", "WORKER_PERSONA"):
        if other != persona_of:
            assert getattr(ta, other) not in prompt, "别的原型的身份说明不混进来：" + other


def test_member_session_carries_no_ask_rules(boot):
    """成员没有提问约定（它的 harness server 里没有 ask_user，用户看不到它）；身份说明在
    团队提示里。语言与令牌约定照旧。"""
    from src.harness import bridges as br
    _two_vendors(boot)
    m = _member(boot)
    m.start()
    prompt = _prompt_of(boot)
    assert br.ask_bridge_text() not in prompt and "mcp__harness__ask_user" not in prompt
    assert _server_env(boot).get("HARNESS_ASK") == "0"
    assert br.LANGUAGE_RULES in prompt and br.TOKEN_RULES in prompt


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
    assert _server_env(boot)["HARNESS_TEAM_ROLE"] == "lead"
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
    assert "toolDenylist" not in _create_param(boot)
    s.team_archetype = "reviewer"
    killed, revived = _record_relaunch(monkeypatch)
    sm.HarnessSession.send_message(s, "hi")
    assert killed == [True] and revived == [True]
    s._launch_files_cleanup()


def _sendable(boot):
    """活着、空闲、能发消息的会话。第二个返回值是它的假客户端（记下每次发给基座的调用）。"""
    return _live(boot), boot.clients[-1]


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
    标题、不算用户的回合边界（用户开口才解除叫停、放回压着的团队通知）。消息本身
    交给基座（模型看得到）。"""
    _two_vendors(boot)
    s, client = _sendable(boot)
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
    assert s.busy is True, "机器消息同样占回合（否则并发发送会交叠发进基座）"
    assert len(_called(client, "session/send")) == 1
    assert _sent_text(client) == text, "交给基座的原文是这条通知"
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


def _sent_text(client):
    """模型看到的最后一条消息：最近一次 session/send 的正文。"""
    return _called(client, "session/send")[-1]["content"]


def test_a_team_note_queued_while_the_lead_was_busy_is_still_a_team_turn_when_the_pump_sends_it(boot, monkeypatch):
    """负责人正忙时排进收件箱的团队通知：账本里是正文（不带前缀），回合一终结由泵发出。
    泵发出之前要补上团队通知的前缀——send_message 只按前缀认机器消息。不补的话成员的
    回报被画成「用户说的」、回合来源记成用户输入，刷新后回放又不画。"""
    _two_vendors(boot)
    boot.entry.update(on=True, url=OWN_PROXY + "/r/x", token="t")     # 经代理起：没有直连提示掺进来
    s, client = _sendable(boot)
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
    assert _sent_text(client) == text, "模型看到的也带着前缀"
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
    s, client = _sendable(boot)
    s.queue_machine("早到的 " + "甲" * 2000)
    s.queue_machine("晚到的 " + "乙" * 2000)
    held = s._inbox_snapshot()[0]
    assert len(held) == 1 and held[0]["text"].startswith(sm._NOTE_OMITTED), "合并成一条、丢掉了最早的那行"
    before = len(s.log.store.snapshot())
    s._queue_pump()
    _pumped(s, before)
    text = _sent_text(client)
    assert text.startswith(sm.TEAM_NOTE_PREFIX + sm._NOTE_OMITTED) and "乙" in text and "甲" not in text
    assert _last_turn_origin(s) == "team_notice" and "user_echo" not in _kinds(s)
    s.busy = False


def test_a_queued_team_note_whose_send_fails_goes_back_as_plain_text_and_the_next_beat_prefixes_it(boot, fake_zcode):
    """泵发出的那一下发给基座失败（输入流断了）：真的 send_message 回滚占用，泵当场借着「进程还在」
    再试一次，还是失败——条目回插账本（仍是正文，不带前缀）。流修好之后下一拍再发，照样补前缀、
    开的是团队回合。全程走真的 send_message，不用替身。回插的若不是正文（比如带了前缀），下一拍
    就会补成两个前缀。"""
    _two_vendors(boot)
    boot.entry.update(on=True, url=OWN_PROXY + "/r/x", token="t")     # 经代理起：没有直连提示掺进来
    s, _ok = _sendable(boot)
    client = _broken_client(fake_zcode, str(boot.tmp))
    s._zc, s._proc = client, client.proc
    s.busy = True
    eid = s.queue_machine("worker#1 完成了任务 task-1")
    s.busy = False
    before = len(s.log.store.snapshot())
    s._queue_pump()                                   # 第一拍：发失败
    # 泵是 800 毫秒后才跑的。等它发了两回（当场借着进程还在重试过）并把条目放回账本——账本非空不能当信号：
    # 条目一入队它就是非空的
    deadline = time.time() + 3.0
    while time.time() < deadline and (client.attempts < 2 or len(s._inbox) < 1):
        time.sleep(0.01)
    time.sleep(0.05)                                  # 让泵的收尾走完
    assert client.attempts == 2, "当场借着进程还在重试了一次"
    assert [e["text"] for e in s._inbox_snapshot()[0]] == ["worker#1 完成了任务 task-1"], \
        "没发出去：原条目回插账本，仍是正文"
    assert s._inbox[0]["id"] == eid, "回插的就是原来那一条"
    watched = ("turn_started", "sysnote", "user_echo")
    assert not [e for e in s.log.store.snapshot()[before:] if e.get("kind") in watched], \
        "失败的那一拍没开回合、没发系统提示"
    assert s.busy is False, "发送失败回滚占用"
    client.broken = False                             # 流修好了
    before = len(s.log.store.snapshot())
    s._queue_pump()                                   # 下一拍：发出去了
    _pumped(s, before)
    text = sm.TEAM_NOTE_PREFIX + "worker#1 完成了任务 task-1"
    assert _sent_text(client) == text, "重发的那一下带着前缀（回插的是正文，所以只补一个）"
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


@pytest.fixture
def agents_dir(boot, monkeypatch):
    """基座加载用户级子代理定义的目录（<storage>/agents）指进沙箱：工具目录的数据目录换到 tmp 下。
    定义文件是用户或别的工具放的，本工具只改不动放——测试替用户放。"""
    from src import app_state as st
    from src.harness import zcode_launch_cfg as zl
    monkeypatch.setattr(zl, "_st", types.SimpleNamespace(
        TOOL_DATA_DIR=str(boot.tmp / "tool" / "data"), DATA_DIR=str(boot.tmp / "data"),
        REPLACE_WAIT=st.REPLACE_WAIT, replace_retry=st.replace_retry))
    d = zl.agents_dir()
    assert os.path.normcase(os.path.abspath(d)).startswith(
        os.path.normcase(os.path.abspath(str(boot.tmp))) + os.sep), d
    os.makedirs(d)
    return d


def test_agent_models_report_the_users_own_definitions(boot, client, agents_dir):
    """只扫用户自己放进 <storage>/agents 的代理定义（frontmatter 的 name / model）——基座实际
    加载的那一层；不再有随进程注入的角色。Claude 时代的 ~/.claude/agents 不再读。
    定义里光写一个模型名，基座不认、当没写（跟随主会话）：给前端的是 inherit，不是那个模型名——
    照原写法给，段头会把一个基座不认的名字当成这个子代理的模型显示出来。"""
    _two_vendors(boot)
    from src.harness import launch_cfg as lc, zcode_launch_cfg as zl
    kimi = zl.provider_id(lc.find_profile("Kimi"))
    with open(os.path.join(agents_dir, "my-helper.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: my-helper\nmodel: kimi-k2.6\n---\n只管一件事\n")
    with open(os.path.join(agents_dir, "pinned.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: pinned\nmodel: %s/kimi-k2.6\n---\n写全了\n" % kimi)
    with open(os.path.join(agents_dir, "no-model.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: no-model\n---\n没写模型\n")
    old = boot.home / ".claude" / "agents"
    old.mkdir()
    (old / "leftover.md").write_text("---\nname: leftover\nmodel: sonnet\n---\n旧位置的\n", encoding="utf-8")
    j = client.get("/api/harness/agent_models").get_json()
    assert j["ok"] and j["agents"] == {"my-helper": "inherit", "pinned": kimi + "/kimi-k2.6"} \
        and "injected" not in j, j


# ---------------------------------------------------------------- 斜杠命令的静默期

def test_notes_raised_inside_a_slash_commands_mute_window_wait_for_the_mute_to_lift(boot, fake_zcode,
                                                                                    monkeypatch):
    """斜杠命令（回退）的静默期里攒下的提示不往会话流说：那一段基座推的东西都不进会话流，这时冒出
    一条系统提示，时机与正在做的事对不上。命令成了，静默留到下一条消息——发出之前补说，一句不少、
    一句不重；命令没执行成，当场解除静默、当场补说。触发点照真实的那一条：命令发出时基座说运行时
    被卸了，重新续上时启动保护又留下一句。"""
    _two_vendors(boot)
    s = sm.HarnessSession(SID, cwd=str(boot.tmp), model=BIG, conn="Kimi")
    with sm._sessions_lock:
        sm._sessions[SID] = s
    s.start()
    c = boot.clients[-1]
    said = []
    monkeypatch.setattr(s, "emit", lambda ev: said.append(ev))

    def _notes():
        return [e["text"] for e in said if e.get("kind") == "sysnote"]
    boot_note = "[重试代理] 测试里不起代理——这个会话暂时直连，没有自动重试；代理恢复后自动接回"
    assert s._pending_notes == [boot_note], "启动时攒下的那一句还没说：start 只攒，说在锁外"

    @contextlib.contextmanager
    def _scope(prof, background=False):
        yield types.SimpleNamespace(error="子代理模型的配置没应用上：没轮到锁", release=lambda: None)
    monkeypatch.setattr(s, "_subagent_state_scope", _scope)
    n = [0]

    def _send(p):
        n[0] += 1
        if n[0] == 1:          # 照真基座：运行时被卸了，头一次发被拒
            raise zp.ZcodeProtoError(-32004, "Session is not available", method="session/send")
        if str(p.get("content")).startswith("/rewind"):
            return c._command(p, {"response": "Rewound conversation to before message x.",
                                  "resultType": "success"})
        return {"accepted": True, "sessionId": p.get("sessionId"), "stateRevision": 1}
    c.script["session/send"] = _send

    assert s.zcode_command("/rewind message x") == (True, "Rewound conversation to before message x.")
    assert n[0] == 2, "被拒一次，重新续上之后重发"
    assert s._mute_until_send is True, "命令成了：静默留到下一条消息"
    want = [boot_note, "子代理模型的配置没应用上：没轮到锁"]
    assert _notes() == [] and s._pending_notes == want, "静默期里两句都攒着，一句都没进会话流"
    assert s.flush_pending_notes() == 0 and _notes() == [] and s._pending_notes == want, \
        "静默期里谁来 flush 都不说"
    # 下一条消息：解除静默的同时补说，只说一遍
    assert s._zcode_send(c, "下一条") == (True, None)
    assert s._mute_until_send is False
    assert _notes() == want and s._pending_notes == []
    assert s.flush_pending_notes() == 0 and _notes() == want, "补过了：不再说"
    # 命令没执行成：当场解除静默，攒着的当场补说
    said.clear()
    s._note("这一回启动保护没建成")
    c.script["session/send"] = fake_zcode.refused(-32603, "Cannot rewind", "session/send")
    ok, why = s.zcode_command("/rewind message y")
    assert ok is False and "Cannot rewind" in why and s._mute_until_send is False
    assert _notes() == ["这一回启动保护没建成"] and s._pending_notes == []
