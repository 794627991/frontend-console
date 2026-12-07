# -*- coding: utf-8 -*-
"""首启自动准备（src/res/res_prepare.py + res_api 里的任务与三个接口）。

用户令（2026-12-05）：所有资源首启自动装，用户不用点任何东西；尽可能小白。这里钉的是：
  · 计划：每一项都说得出这一轮做不做、为什么（已就绪 / 要装 / 失败太多次不再自动重试 /
    用户说过不装 / 这个形态装不了）；
  · 进度记在 offline_runtime\\.setup_state.json，失败次数只累加到上限，成功与手动重试清零；
  · 没网络：静默跳过，不给任何一项记失败；用户手动点的不吃「没网络」的缓存；
  · 自动准备途中取消 = 暂停，之后的启动不再自动开始，直到用户点继续；
  · 「打开工具时自动发起」的那一下过后端的门（开关 / 暂停 / 真应用实例），用户手点的
    不受门约束；**不许**再给它登记启动后置钩子（双进程形态下那是死路径）；
  · 测试进程不联网、不往真实的工具目录写状态。

不联网：网络探测与安装全部打桩。"""
import json
import os
import sys
import threading
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: E402,F401  触发测试自隔离
from src import app_state as _st  # noqa: E402
from src.core import registry  # noqa: E402
from src.res import catalog, res_api, res_boot  # noqa: E402
from src.res import res_install as ri  # noqa: E402
from src.res import res_prepare as rp  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    yield


@pytest.fixture
def env(tmp_path, monkeypatch):
    """一棵假的工具目录 + 只挂资源蓝图的最小应用。所有探测报「没装」。"""
    app_dir = tmp_path / "app"
    rt = app_dir / "offline_runtime"
    rt.mkdir(parents=True)
    monkeypatch.setattr(res_boot, "app_dir", lambda: str(app_dir))
    for k in catalog.kinds():
        if k in res_boot._PROBES:
            monkeypatch.setitem(res_boot._PROBES, k, lambda k=k: ("missing", "", ""))
    monkeypatch.setattr(res_boot, "_electron_needed", lambda: False)
    # 探测走 res_boot.probe_all 的缓存：用例里会中途改探测结果，缓存一律当过期
    monkeypatch.setattr(res_boot, "time_ok", lambda ts, ttl=None: False)
    monkeypatch.setattr(res_boot, "install_channels",
                        lambda k: (False, k not in ("docenv", "qpdf", "onlyoffice", "electron")))
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(res_api.res_bp)
    app.config["TESTING"] = True
    # 任务状态是进程里的单例：每个用例从「没跑过」开始
    with res_api._lock:
        saved = dict(res_api._state)
        res_api._state.update(running=False, done=False, ok=False, err="", log=[], auto=False,
                              no_net=False, cancel=False, cur_kind="", cur_bytes=0, cur_total=0,
                              ts=0.0, ended_at=0.0, mode="")
    yield types.SimpleNamespace(tmp=tmp_path, app_dir=app_dir, rt=rt, client=app.test_client())
    # 后台线程收尾完再还原落点：否则它可能在 monkeypatch 还原之后才写状态（真发生过）
    _wait_idle()
    with res_api._lock:
        res_api._state.clear()
        res_api._state.update(saved)


def _probe(monkeypatch, **states):
    """把指定项的探测换成给定状态（ok / unknown / missing）。"""
    for k, st in states.items():
        monkeypatch.setitem(res_boot._PROBES, k, lambda k=k, st=st: (st, "1.0" if st == "ok" else "", ""))


def _wait_idle(timeout=10.0):
    end = time.time() + timeout
    while res_api._state["running"] and time.time() < end:
        time.sleep(0.01)
    assert res_api._state["running"] is False


def _state(env):
    p = env.rt / ".setup_state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _actions(env, **kw):
    j = env.client.get("/api/resources/prepare").get_json()
    return {x["kind"]: x for x in j["order"]}, j


# ------------------------------------------------------------------ 计划

def test_every_auto_item_says_what_this_round_does(env, monkeypatch):
    by, j = _actions(env)
    assert [k for k, x in by.items() if x["action"] == rp.DO] == list(catalog.auto_order(frozen=False)) \
        or set(k for k, x in by.items() if x["action"] == rp.DO) >= {"claude", "git", "codegraph", "pandoc"}
    assert j["enabled"] is True and j["paused"] is False and j["max_tries"] == rp.MAX_TRIES
    assert j["running"] is False and j["auto_running"] is False
    # 每一项都说得清：叫什么、缺了影响什么、这一轮的动作与原因、下载多大
    for k, x in by.items():
        assert x["name"] and x["effect"] and x["why"], k
        assert x["probe"] in ("ok", "unknown", "missing")
    assert by["claude"]["download_mb"] >= 100 and by["libreoffice"]["download_mb"] == 0   # 没登记大小的如实是 0
    # 已就绪 / 探测没结论：都不再装
    _probe(monkeypatch, claude="ok", git="unknown")
    by, _ = _actions(env)
    assert by["claude"]["action"] == rp.READY and by["git"]["action"] == rp.READY
    assert "没有结论" in by["git"]["why"]
    # 失败太多次：不再自动重试，原因里带着次数
    for _ in range(rp.MAX_TRIES):
        rp.mark_item("codegraph", "failed", "下载失败：x")
    by, _ = _actions(env)
    assert by["codegraph"]["action"] == rp.GAVE_UP and str(rp.MAX_TRIES) in by["codegraph"]["why"]
    assert by["codegraph"]["err"] == "下载失败：x" and by["codegraph"]["tries"] == rp.MAX_TRIES
    # 用户说过不装
    rp.set_user("pandoc", True)
    by, _ = _actions(env)
    assert by["pandoc"]["action"] == rp.USER_SKIPPED and by["pandoc"]["user_skipped"] is True
    # 这个形态装不了（随包自带却缺了）
    monkeypatch.setattr(res_boot, "install_channels", lambda k: (False, False))
    by, _ = _actions(env)
    assert by["poppler"]["action"] == rp.UNSUPPORTED and "重新安装" in by["poppler"]["why"]
    # 计划 = 要装的那些，按清单的顺序
    monkeypatch.setattr(res_boot, "install_channels",
                        lambda k: (False, k not in ("docenv", "qpdf", "onlyoffice", "electron")))
    kinds = [x["kind"] for x in rp.plan()]
    assert "pandoc" not in kinds and "codegraph" not in kinds and "claude" not in kinds and "git" not in kinds
    assert kinds == [k for k in catalog.auto_order() if k in kinds]


def test_packaged_form_only_prepares_what_it_can_download(env):
    kinds = [x["kind"] for x in rp.plan(frozen=True)]
    assert kinds == list(catalog.AUTO_ORDER)
    assert not set(kinds) & {"pydeps", "docenv", "qpdf", "electron", "onlyoffice"}


def test_status_reads_probes_through_the_shared_cache(env, monkeypatch):
    """状态中心隔几秒就要一份全貌：探测结论走 res_boot.probe_all 的缓存（与
    /api/resources/status 同一份），不能每来一次就逐项起子进程。"""
    calls = []
    probed = [k for k in catalog.auto_order() if k in res_boot._PROBES]
    for k in probed:
        monkeypatch.setitem(res_boot._PROBES, k,
                            lambda k=k: (calls.append(k), ("missing", "", ""))[1])
    monkeypatch.setattr(res_boot, "time_ok", lambda ts, ttl=None: True)    # 缓存永远有效
    a = env.client.get("/api/resources/prepare").get_json()
    assert sorted(calls) == sorted(probed) and probed, "第一份全貌：每项探一次"
    b = env.client.get("/api/resources/prepare").get_json()
    assert len(calls) == len(probed), "第二份全貌读缓存，一个子进程都不再起"
    assert [x["probe"] for x in a["order"]] == [x["probe"] for x in b["order"]] == ["missing"] * len(probed)
    assert (env.rt / ".fcpk.json").exists(), "缓存落在工具目录的状态文件里（沙箱）"
    assert rp.probe_state("git") == "missing" and rp.probe_state("nosuch") == "missing"


def test_failure_count_grows_to_the_limit_and_clears_on_success_or_manual_retry(env):
    assert rp.mark_item("claude", "failed", "e1")["items"]["claude"]["tries"] == 1
    rp.mark_item("claude", "failed", "e2")
    rec = rp.mark_item("claude", "failed", "e3")["items"]["claude"]
    assert rec["tries"] == 3 and rec["status"] == "failed" and rec["err"] == "e3" and rec["by"] == "auto"
    assert rec["at"]
    assert rp.mark_item("claude", "ok")["items"]["claude"]["tries"] == 0
    rp.mark_item("claude", "failed", "e")
    rec = rp.retry("claude")["items"]["claude"]
    assert rec["tries"] == 0 and rec["status"] == "pending" and "err" not in rec
    # 失败原因太长时截短，状态文件不会无限长
    assert len(rp.mark_item("git", "failed", "x" * 2000)["items"]["git"]["err"]) == 400
    d = rp.set_user("git", True)
    assert d["items"]["git"]["user"] == "skip"
    d = rp.set_user("git", False)
    assert "user" not in d["items"]["git"] and d["items"]["git"]["tries"] == 0
    assert rp.set_paused(True)["paused"] is True and rp.read_state()["paused"] is True
    assert rp.set_paused(False)["paused"] is False
    assert rp.mark_wait_net()["net_wait"]
    assert _state(env)["v"] == 1


def test_a_broken_state_file_starts_over_instead_of_crashing(env):
    (env.rt / ".setup_state.json").write_text("{not json", encoding="utf-8")
    assert rp.read_state() == rp._empty()
    (env.rt / ".setup_state.json").write_text('{"items": {"git": "x", "ok": 1}, "paused": 1}',
                                              encoding="utf-8")
    d = rp.read_state()
    assert d["items"] == {} and d["paused"] is True


def test_state_is_never_written_into_the_real_tool_dir_by_a_test(monkeypatch):
    """测试进程没把落点指进沙箱时拒绝写：真实的 offline_runtime 里不能多出测试的状态。"""
    monkeypatch.setattr(res_boot, "app_dir", lambda: _st.APP_DIR)       # 真实工程根
    real = rp.state_path()
    assert "offline_runtime" in real and not rp._writable(real)
    with pytest.raises(rp.PrepareRefused):
        rp.write_state(rp._empty())
    assert rp.mark_item("claude", "failed", "x")["items"] == {}          # 静默放弃，不抛
    assert not os.path.exists(real)


def test_the_path_is_decided_once_so_a_late_thread_cannot_escape_the_sandbox(env, monkeypatch):
    """回归：写保护判的必须是真写的那个路径。真发生过——后台线程在测试用例收尾、
    monkeypatch 把落点还原成真实工具目录的那一刻写状态，判的时候还在沙箱里、写的时候
    已经落到真实的 offline_runtime。路径只在 write_state 开头取一次。"""
    sandbox = env.rt / ".setup_state.json"
    outside = os.path.join(_st.APP_DIR, "offline_runtime", ".setup_state.json")   # 真实的工具目录
    assert not os.path.exists(outside)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        # 第一次（判）给沙箱里的，之后（写）给沙箱外的——旧行为会写出去
        return str(sandbox) if calls["n"] == 1 else outside
    monkeypatch.setattr(rp, "state_path", flaky)
    assert rp._writable(str(sandbox)) is True and rp._writable(outside) is False
    rp.write_state(rp._empty())
    assert sandbox.exists() and not os.path.exists(outside)
    assert calls["n"] == 1                                   # 路径只取了一次


def test_the_switch_defaults_to_on_and_lives_in_config(env):
    assert rp.enabled() is True
    assert rp.set_enabled(False) is True and rp.enabled() is False
    r = env.client.post("/api/resources/auto_prepare", json={"on": True})
    assert r.get_json() == {"ok": True, "enabled": True} and rp.enabled() is True
    assert _st._load_config()["auto_prepare"] is True
    assert env.client.post("/api/resources/auto_prepare", json={}).status_code == 400
    assert env.client.post("/api/resources/auto_prepare", json={"on": "yes"}).status_code == 400


def test_net_check_uses_real_range_requests_and_remembers_the_answer(monkeypatch):
    """测试进程平时不探（不联网）；这里把门打开，验证探测本身：首选地址与官方地址各试
    一次、拿到真实字节才算通，结论记 5 分钟。"""
    monkeypatch.setattr(_st, "FC_TEST_ISOLATED", False)
    seen, ok = [], {"urls": set()}
    monkeypatch.setattr(rp, "_reach", lambda u, timeout=12.0: seen.append(u) or (u in ok["urls"]))
    monkeypatch.setattr(rp, "_NET", {"at": 0.0, "ok": None})
    todo = [{"kind": "claude"}]
    urls = ri.download_urls("claude")
    assert rp.net_ok(todo) is False
    assert seen == [urls[0], urls[-1]]                    # 首选一个镜像 + 官方
    assert seen[0] != urls[-1] and "npmmirror" in seen[0]
    seen.clear()
    ok["urls"].add(urls[-1])                              # 只有官方通：也算通
    assert rp.net_ok(todo, force=True) is True and seen == [urls[0], urls[-1]]
    seen.clear()
    assert rp.net_ok(todo) is True and seen == []         # 5 分钟内不再探
    assert rp.net_ok(todo, force=True) is True
    # 首选通就够了，不去试官方
    seen.clear()
    ok["urls"].add(urls[0])
    assert rp.net_ok(todo, force=True) is True and seen == [urls[0]]
    # 这一轮只剩 pip 装的依赖：也要网络——探的是它要用的 pip 源（首选 + 官方兜底）
    pip = ri._mirrors().pip_index_list()
    assert rp.needs_download([{"kind": "pydeps"}]) is True
    seen.clear()
    ok["urls"] = {u for u in ok["urls"] if u not in (pip[0], pip[-1])}     # pip 的两个源都不通
    assert rp.net_ok([{"kind": "pydeps"}], force=True) is False
    assert seen == [pip[0]] + ([pip[-1]] if pip[-1] != pip[0] else [])
    assert rp.needs_download([]) is False
    # 测试进程不探
    monkeypatch.setattr(_st, "FC_TEST_ISOLATED", True)
    seen.clear()
    monkeypatch.setattr(rp, "_NET", {"at": 0.0, "ok": False})
    assert rp.net_ok(todo) is True and seen == []


def test_a_probe_nobody_waits_for_anymore_does_not_cache_its_answer(monkeypatch):
    """探测途中用户取消了：那份结论照给，但不记缓存。它是十几秒前开探的，记下来会
    盖掉之后刚探到的新结论（用户联上网点了重试），下次自动发起就又判成「没网络」。
    走到这一步的是 res_api._probe_net：等的人走了就不再等探测。"""
    monkeypatch.setattr(_st, "FC_TEST_ISOLATED", False)
    monkeypatch.setattr(rp, "_reach", lambda u, timeout=12.0: False)
    monkeypatch.setattr(rp, "_NET", {"at": 0.0, "ok": None})
    todo = [{"kind": "claude"}]
    assert rp.net_ok(todo, force=True, alive=lambda: False) is False   # 结论照给
    assert rp._NET == {"at": 0.0, "ok": None}                          # 但没记
    # 对照：有人等就记
    assert rp.net_ok(todo, force=True, alive=lambda: True) is False
    assert rp._NET["ok"] is False and rp._NET["at"] > 0
    # 对照：没说有没有人等（没传 alive）——照常记
    monkeypatch.setattr(rp, "_NET", {"at": 0.0, "ok": None})
    assert rp.net_ok(todo, force=True) is False and rp._NET["ok"] is False


# ------------------------------------------------------------------ 跑起来

def _fake_install(result=None, raise_=None, on_call=None):
    def run(kinds, log=None, progress=None, should_cancel=None, force=False, byte_progress=None):
        if on_call:
            on_call(kinds, log, byte_progress)
        if raise_:
            raise raise_
        return result or {"installed": list(kinds), "skipped": [], "errors": {}, "absent": []}
    return run


def test_a_round_installs_what_the_plan_says_and_records_every_item(env, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    got = []

    def run(kinds, log=None, progress=None, should_cancel=None, force=False, byte_progress=None):
        got.append(list(kinds))
        log("  假装在装")
        # 字节回调是经模块级的 BYTE_PROGRESS 交进来的（install_online 的签名不变）
        ri.BYTE_PROGRESS("claude", 50, 100)
        entered.set()
        release.wait(5)
        return {"installed": ["git"], "skipped": [], "errors": {"claude": "下载失败：源都不通"},
                "absent": []}
    monkeypatch.setattr(ri, "install_online", run)
    plan = [x["kind"] for x in rp.plan()]
    r = env.client.post("/api/resources/prepare", json={"action": "start"})
    j = r.get_json()
    assert r.status_code == 200 and j["started"] is True
    # 跑着的时候：界面能看到这是自动的、当前在下哪一项、下到多少字节
    assert entered.wait(5)
    try:
        j = env.client.get("/api/resources/poll").get_json()
        assert j["running"] is True and j["auto"] is True and j["mode"] == "online"
        assert j["cur_kind"] == "Claude Code CLI" and j["cur_bytes"] == 50 and j["cur_total"] == 100
        assert any("首启自动准备" in x["msg"] for x in j["log"])
        assert env.client.get("/api/resources/prepare").get_json()["auto_running"] is True
    finally:
        release.set()
    _wait_idle()
    assert got == [plan]
    assert "claude" in plan and "pandoc" in plan
    rec = _state(env)["items"]
    assert rec["claude"]["status"] == "failed" and rec["claude"]["tries"] == 1
    assert "源都不通" in rec["claude"]["err"] and rec["claude"]["by"] == "auto"
    assert rec["git"]["status"] == "ok" and rec["git"]["tries"] == 0
    # 没在这轮结果里的项不记
    assert "pandoc" not in rec
    j = env.client.get("/api/resources/poll").get_json()
    assert j["done"] and j["auto"] and j["phase"] == "部分失败" and j["no_net"] is False
    assert ri.BYTE_PROGRESS is None                       # 任务结束撤掉字节回调


def test_no_network_skips_the_whole_round_without_recording_failures(env, monkeypatch):
    ran = []
    monkeypatch.setattr(ri, "install_online", lambda kinds, **kw: ran.append(kinds))
    monkeypatch.setattr(rp, "net_ok", lambda todo, force=False, alive=None: False)
    r = env.client.post("/api/resources/prepare", json={"action": "start"}).get_json()
    assert r["started"] is True
    _wait_idle()
    assert ran == []
    j = env.client.get("/api/resources/poll").get_json()
    assert j["no_net"] is True and j["ok"] is True and j["phase"] == "等待网络"
    assert "自动继续" in j["note"]
    d = _state(env)
    assert d["items"] == {} and d["net_wait"]               # 没给任何一项记失败


def test_cancelling_while_the_network_probe_is_still_waiting_stops_right_away(env, monkeypatch):
    """开工前那一段「网络通不通」探测还在等的时候点取消：任务立刻按「已取消」收尾，
    不等探测。探测是两个地址各发一次请求、各最长等 12 秒，无网或被代理拦着时那段
    时间不短；原先任务线程干等它，界面停在「正在取消…」直到探测超时，这一轮还按
    「等待网络」收了尾——取消像没生效（2026-12-07 用户实锤）。"""
    entered, release = threading.Event(), threading.Event()
    ran, alives = [], []

    def stuck_probe(todo, force=False, alive=None):
        alives.append(alive)
        entered.set()
        release.wait(20)                        # 探测卡住，直到用例放行
        return False

    monkeypatch.setattr(ri, "install_online", lambda kinds, **kw: ran.append(kinds))
    monkeypatch.setattr(rp, "net_ok", stuck_probe)
    assert env.client.post("/api/resources/prepare", json={"action": "start"}).get_json()["started"] is True
    assert entered.wait(5)
    j = env.client.get("/api/resources/poll").get_json()
    assert j["running"] is True and j["phase"] == "检测网络"   # 界面上看得出这几秒在等什么
    t0 = time.time()
    assert env.client.post("/api/resources/cancel").status_code == 200
    assert env.client.post("/api/resources/cancel").status_code == 200      # 连点：只算一次
    _wait_idle()
    took = time.time() - t0
    j = env.client.get("/api/resources/poll").get_json()
    assert took < 2.0, took                                     # 没等那个卡住的探测
    assert j["cancelled"] is True and j["running"] is False and j["no_net"] is False
    assert j["phase"] == "已取消"
    assert ran == []                                            # 没开工
    assert sum("已请求取消" in x["msg"] for x in j["log"]) == 1
    assert any("不等网络检测了，马上停" in x["msg"] for x in j["log"])   # 取接口说准了话
    assert alives and alives[0]() is False                      # 那个探测没人等了
    assert rp.read_state()["paused"] is True                    # 自动准备途中取消 = 暂停（同下一条）
    release.set()                                               # 放行：被放弃的探测自己跑完


def test_cancelling_an_auto_round_means_pause_until_the_user_resumes(env, monkeypatch):
    monkeypatch.setattr(ri, "install_online", _fake_install(raise_=ri.InstallCancelled("用户取消安装")))
    env.client.post("/api/resources/prepare", json={"action": "start"})
    _wait_idle()
    assert rp.read_state()["paused"] is True
    j = env.client.get("/api/resources/prepare").get_json()
    assert j["paused"] is True
    assert env.client.get("/api/resources/poll").get_json()["cancelled"] is True
    # 手动在设置页取消的不算暂停：先把暂停清掉，再走一遍手动取消
    rp.set_paused(False)
    env.client.post("/api/resources/install", json={"mode": "online", "kinds": ["git"]})
    _wait_idle()
    assert rp.read_state()["paused"] is False
    # 继续：解除暂停并重新开始（后台线程进了安装再数：发起后立刻数是在跟线程调度赛跑）
    calls, entered = [], threading.Event()
    monkeypatch.setattr(ri, "install_online", _fake_install(
        on_call=lambda kinds, log, bp: (calls.append(list(kinds)), entered.set())))
    r = env.client.post("/api/resources/prepare", json={"action": "resume"}).get_json()
    assert entered.wait(5)
    assert r["started"] is True and r["paused"] is False and len(calls) == 1
    _wait_idle()                        # 后台线程收尾完再让夹具还原落点


def test_pause_stops_the_item_in_progress_right_away(env, monkeypatch):
    """暂停 = 立刻停：正在装的那一项被取消（已下载的部分不保留），之后的不再开始。
    界面与日志必须这么说——早前文案写「当前这一项做完就停」，实际是马上断，用户以为
    几百 MB 下到一半按暂停还能装完这一项（对抗评审 2026-12-06）。"""
    started = threading.Event()

    def slow(kinds, log=None, progress=None, should_cancel=None, force=False, byte_progress=None):
        started.set()
        for _ in range(500):
            if should_cancel and should_cancel():
                raise ri.InstallCancelled("用户取消安装")
            time.sleep(0.01)
        raise AssertionError("暂停没有生效")
    monkeypatch.setattr(ri, "install_online", slow)
    env.client.post("/api/resources/prepare", json={"action": "start"})
    assert started.wait(5)
    r = env.client.post("/api/resources/prepare", json={"action": "pause"}).get_json()
    assert r["ok"] is True and r["paused"] is True
    _wait_idle()
    assert res_api._state["cancel"] is False and res_api._state["cancelled"] is True
    said = " ".join(x["msg"] for x in res_api._state["log"])
    assert "马上停下" in said and "做完就停" not in said


def test_skip_unskip_and_retry(env, monkeypatch):
    r = env.client.post("/api/resources/prepare", json={"action": "skip", "kind": "pandoc"}).get_json()
    assert r["ok"] is True and {x["kind"]: x["action"] for x in r["order"]}["pandoc"] == rp.USER_SKIPPED
    assert "pandoc" not in [x["kind"] for x in rp.plan()]
    env.client.post("/api/resources/prepare", json={"action": "unskip", "kind": "pandoc"})
    assert "pandoc" in [x["kind"] for x in rp.plan()]
    # 不认识的项 / 不认识的操作
    assert env.client.post("/api/resources/prepare", json={"action": "skip", "kind": "nope"}).status_code == 400
    assert env.client.post("/api/resources/prepare", json={"action": "fly"}).status_code == 400
    # 失败太多次的项不再自动装；手动重试只装它、不算自动
    for _ in range(rp.MAX_TRIES):
        rp.mark_item("git", "failed", "x")
    assert "git" not in [x["kind"] for x in rp.plan()]
    calls = []
    monkeypatch.setattr(ri, "install_online",
                        _fake_install(on_call=lambda kinds, log, bp: calls.append(list(kinds))))
    r = env.client.post("/api/resources/prepare", json={"action": "retry", "kind": "git"}).get_json()
    assert r["started"] is True
    _wait_idle()
    assert calls == [["git"]] and res_api._state["auto"] is False
    assert _state(env)["items"]["git"]["status"] == "ok"


def test_a_present_but_broken_tool_is_repaired_by_a_round_instead_of_spinning(env, monkeypatch):
    """对抗审计（2026-12-06）P1。入口文件与标记都在、探测 missing：计划把它排进这一轮
    （action=DO）；真装的时候不许再凭「入口 + 标记」跳过并报「完成」——那样每一轮都
    空转，准备状态里既不记成功也不记失败，点「重试」也一样（它不带 force）。

    这里走真的 install_online / _online_tool / 落位，只把下载换成本地现做的假包。"""
    import hashlib
    import io as _io
    import tarfile
    monkeypatch.setattr(rp, "net_ok", lambda todo, force=False, alive=None: True)
    monkeypatch.setattr(ri, "download_cache_dirs", lambda: (str(env.tmp / "dl"), str(env.tmp / "dl")))
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))      # 落位后会把运行时目录前置进 PATH
    exe = env.rt / "claude" / "claude.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"MZ")                                       # 坏的：只有文件头
    (env.rt / ".claude_ok").write_text("2.1.337 (Claude Code)", encoding="utf-8")
    monkeypatch.setitem(res_boot._PROBES, "claude", lambda: (
        ("missing", "", "claude 可执行文件存在但无法运行（可能安装不完整）")
        if exe.stat().st_size <= 3 else ("ok", "2.1.337 (Claude Code)", "")))
    _probe(monkeypatch, **{k: "ok" for k in catalog.auto_order() if k != "claude"})   # 只差它
    buf = _io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name in ("package/claude.exe", "package/package.json"):
            data = b"MZ" + name.encode("utf-8") + b"\0" * 40
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            t.addfile(ti, _io.BytesIO(data))
    blob = buf.getvalue()
    spec = catalog.get("claude")
    for k in ("size", "min_size"):
        monkeypatch.setitem(spec, k, len(blob))
    monkeypatch.setitem(spec, "sha512", hashlib.sha512(blob).hexdigest())
    calls = []

    def fake_download(url, part, *a, **kw):
        calls.append(url)
        with open(part, "wb") as f:
            f.write(blob)
    monkeypatch.setattr(ri, "_download_doc_package", fake_download)
    by, _ = _actions(env)
    assert by["claude"]["probe"] == "missing" and by["claude"]["action"] == rp.DO
    assert [x["kind"] for x in rp.plan()] == ["claude"]           # 这一轮只装它
    r = env.client.post("/api/resources/prepare", json={"action": "start"}).get_json()
    assert r["started"] is True
    _wait_idle()
    assert len(calls) == 1 and exe.stat().st_size > 3             # 真的下了一遍、换掉了坏的
    rec = _state(env)["items"]["claude"]
    assert rec["status"] == "ok" and rec["tries"] == 0            # 记成功：不再每轮空转
    j = env.client.get("/api/resources/poll").get_json()
    assert j["done"] and j["ok"] is True and j["phase"] == "完成"
    assert any("跑不起来" in x["msg"] and "可能安装不完整" in x["msg"] for x in j["log"])
    by, _ = _actions(env)
    assert by["claude"]["probe"] == "ok" and by["claude"]["action"] == rp.READY


def test_only_one_task_at_a_time(env, monkeypatch):
    monkeypatch.setattr(ri, "install_online", _fake_install())
    with res_api._lock:
        res_api._state["running"] = True          # 假装另一个任务正占着槽（没有线程会复位它）
    try:
        assert res_api._start_online_task(["git"], auto=True) is False
        assert env.client.post("/api/resources/prepare", json={"action": "start"}).status_code == 409
        assert env.client.post("/api/resources/install",
                               json={"mode": "online", "kinds": ["git"]}).status_code == 409
        assert res_api._start_online_task([], auto=True) is False
        assert res_api._start_online_task(["nope"], auto=True) is False
    finally:
        with res_api._lock:
            res_api._state["running"] = False     # 夹具的 teardown 在 monkeypatch 还原之前跑，得自己放回


def test_start_when_everything_is_ready_starts_nothing(env, monkeypatch):
    _probe(monkeypatch, **{k: "ok" for k in catalog.auto_order()})
    ran = []
    monkeypatch.setattr(ri, "install_online", lambda kinds, **kw: ran.append(kinds))
    r = env.client.post("/api/resources/prepare", json={"action": "start"}).get_json()
    assert r["started"] is False and "都已就绪" in r["msg"] and ran == []


def test_byte_progress_reaches_install_online_through_the_module_hook(env, monkeypatch):
    seen = []
    monkeypatch.setattr(ri, "_online_tool",
                        lambda kind, dl, say, **kw: seen.append((kind, kw.get("on_bytes"))) or True)
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(describe=lambda: "镜像"))
    monkeypatch.setattr(ri, "docenv_buildable", lambda: False)
    got = []

    def spy(kind, got_, total):
        got.append((kind, got_, total))
    ri.BYTE_PROGRESS = spy
    try:
        ri.install_online(["git"], log=lambda _m: None)
        hook = seen[0][1]
        assert hook is not None and hook is not spy
        assert got == [("git", 0, 0)]                   # 这一项开工先报一帧：界面知道现在装的是它
        hook(50, 100)                                   # 下载层的字节进度经它转成 (项, 已下载, 总量)
        assert got == [("git", 0, 0), ("git", 50, 100)]
        explicit = lambda kind, g, t: got.append(("explicit", kind))  # noqa: E731
        ri.install_online(["git"], log=lambda _m: None, byte_progress=explicit)
        seen[1][1](1, 2)
        assert got[-1] == ("explicit", "git")           # 显式给的优先
    finally:
        ri.BYTE_PROGRESS = None
    ri.install_online(["git"], log=lambda _m: None)
    assert seen[2][1] is None                           # 撤掉之后不再有字节回调


def test_settings_page_online_install_is_recorded_too(env, monkeypatch):
    """设置页里手动在线装成功的，自动准备也要知道它好了。"""
    monkeypatch.setattr(ri, "install_online", _fake_install())
    env.client.post("/api/resources/install", json={"mode": "online", "kinds": ["git"], "force": True})
    _wait_idle()
    rec = _state(env)["items"]["git"]
    assert rec["status"] == "ok" and res_api._state["auto"] is False
    assert env.client.get("/api/resources/poll").get_json()["auto"] is False


# ------------------------------------------------------------------ 自动发起的那一下过门

def _real_app(monkeypatch):
    """把测试进程装扮成「壳正常拉起的真应用实例」：门才不会因为身份把它挡下来。
    装扮之后「测试进程不探网」那道短路也跟着没了——用例**必须**自己把 net_ok 换掉
    （否则它会对真实的下载源发请求）。"""
    monkeypatch.setattr(_st, "FC_TEST_ISOLATED", False)
    monkeypatch.setenv("FC_APP_BOOT", "1")


def test_the_automatic_start_is_gated_but_a_click_always_works(env, monkeypatch):
    """打开工具时自动发起的那一下（页面加载带的 auto 标记）必须过后端的门：用户关了
    开关、按过暂停、或这不是真应用实例（测试 / 临时实例不该联网下载），就不动。
    用户手点的「现在开始」不带 auto：那是他的明确意思，照办。

    回归（对抗评审 2026-12-06，P1）：这两道门原先只长在一个启动后置钩子上，而那个
    钩子在默认的双进程形态下永远不执行——实际发起的只有前端，它不带门。于是用户
    按了暂停 / 关了开关，下次打开工具照样开始下载几百 MB。"""
    ran = []
    monkeypatch.setattr(ri, "install_online",
                        _fake_install(on_call=lambda kinds, log, bp: ran.append(list(kinds))))
    monkeypatch.setattr(rp, "net_ok", lambda todo, force=False, alive=None: True)
    auto = {"action": "start", "auto": True}
    # 测试进程（没装扮）：自动发起被挡
    r = env.client.post("/api/resources/prepare", json=auto).get_json()
    assert r["ok"] is True and r["started"] is False and ran == []
    _real_app(monkeypatch)
    # 真应用实例、开关开着、没暂停：放行，任务是「自动的」
    r = env.client.post("/api/resources/prepare", json=auto).get_json()
    assert r["started"] is True
    _wait_idle()
    assert ran and res_api._state["auto"] is True
    # 上次按过暂停：自动发起不动；用户点「现在开始」照办
    ran.clear()
    rp.set_paused(True)
    assert env.client.post("/api/resources/prepare", json=auto).get_json()["started"] is False
    assert env.client.post("/api/resources/prepare", json={"action": "start"}).get_json()["started"] is True
    _wait_idle()
    assert len(ran) == 1
    # 开关关了：同理
    ran.clear()
    rp.set_paused(False)
    rp.set_enabled(False)
    assert env.client.post("/api/resources/prepare", json=auto).get_json()["started"] is False
    assert env.client.post("/api/resources/prepare", json={"action": "start"}).get_json()["started"] is True
    _wait_idle()
    assert len(ran) == 1
    # 临时实例（不是壳 / main.py 拉起的）：自动发起不动
    ran.clear()
    rp.set_enabled(True)
    monkeypatch.setenv("FC_APP_BOOT", "0")
    assert env.client.post("/api/resources/prepare", json=auto).get_json()["started"] is False
    assert ran == []
    # 被挡下的那一下也要带回全貌：界面据此显示「已暂停 / 已关闭」
    monkeypatch.setenv("FC_APP_BOOT", "1")
    rp.set_paused(True)
    r = env.client.post("/api/resources/prepare", json=auto).get_json()
    assert r["started"] is False and r["paused"] is True and isinstance(r["order"], list)


def _auto_prepare_hooks():
    """自动准备有没有偷偷登记启动后置钩子（登记了的名字 / 回调对）。"""
    return [(n, f) for n, f, _d in registry.boot_hooks() if n == "res-auto-prepare"
            or getattr(f, "__name__", "") == "_auto_prepare_boot"]


def test_auto_prepare_is_never_registered_as_a_boot_hook():
    """钉住不许回潮：默认的双进程形态下 server.py 只在单进程形态调 start_boot_hooks、
    worker 进程又不导入 res_api——登记在这里的钩子永远不会执行，留着只会让人以为
    「后端会自己发起」（对抗评审 2026-12-06 实锤）。发起方是前端页面加载，门在接口层。"""
    assert _auto_prepare_hooks() == []
    src = open(os.path.join(ROOT, "src", "res", "res_api.py"), encoding="utf-8-sig").read()
    assert "register_boot_hook(" not in src, "res_api 又去登记启动钩子了（见 res_prepare 的模块说明）"
    # 自检：真登记一个，检查必须报。钩子表是进程级的（内网域的自恢复钩子也在里面）：
    # 先把整张表存下来，查完原样放回——直接 clear 不还原的话，同进程里后面的用例
    # 就找不到自己要的钩子了（全量里真红过一次；两个文件各自单跑都是绿的）
    saved = registry.boot_hooks()
    try:
        registry.clear_boot_hooks()
        registry.register_boot_hook("res-auto-prepare", lambda: None)
        assert _auto_prepare_hooks(), "检查坏了：登记了钩子却没报出来"
    finally:
        registry.clear_boot_hooks()
        for hook_name, fn, delay in saved:
            registry.register_boot_hook(hook_name, fn, delay)
    assert [h[0] for h in registry.boot_hooks()] == [h[0] for h in saved], "钩子表没还原干净"


def test_a_click_rechecks_the_network_but_the_automatic_start_reuses_the_answer(env, monkeypatch):
    """"网络不通」的结论缓存 5 分钟。用户联上网后点重试 / 现在开始 / 继续，必须现在就
    重探——吃缓存的话瞬间又是「没网络」，文案指路的自救动作 5 分钟内全部无效。"""
    seen = []

    def net_ok(todo, force=False, alive=None):
        seen.append(force)
        return True
    monkeypatch.setattr(rp, "net_ok", net_ok)
    monkeypatch.setattr(ri, "install_online", _fake_install())
    for body in ({"action": "start"}, {"action": "retry", "kind": "git"}, {"action": "resume"}):
        env.client.post("/api/resources/prepare", json=body)
        _wait_idle()
    env.client.post("/api/resources/install", json={"mode": "online", "kinds": ["git"]})
    _wait_idle()
    assert seen == [True, True, True, True], "四个手动的动作都必须现在重探"
    _real_app(monkeypatch)
    env.client.post("/api/resources/prepare", json={"action": "start", "auto": True})
    _wait_idle()
    assert seen == [True] * 4 + [False], "页面加载时自动发起的那一下不吃 force（每次打开都探太吵）"


def test_really_starting_a_round_clears_the_old_no_network_mark(env, monkeypatch):
    """net_wait 只写不清的话：之后明明下载了，状态卡还说「上次没有网络，这次没有下载」。"""
    monkeypatch.setattr(ri, "install_online", _fake_install())
    rp.mark_wait_net()
    assert _state(env)["net_wait"]
    env.client.post("/api/resources/prepare", json={"action": "start"})
    _wait_idle()
    assert "net_wait" not in _state(env)
    # 没网络的那一轮：照旧留下记录，且不清上一轮的
    monkeypatch.setattr(ri, "install_online", lambda kinds, **kw: (_ for _ in ()).throw(AssertionError("不该装")))
    monkeypatch.setattr(rp, "net_ok", lambda todo, force=False, alive=None: False)
    env.client.post("/api/resources/prepare", json={"action": "start"})
    _wait_idle()
    assert _state(env)["net_wait"]


def test_when_the_tool_dir_is_read_only_nothing_is_downloaded_and_controls_say_so(env, monkeypatch):
    """工具目录写不了（只读盘 / 没有写权限）：别开工——下了也落不了位，几百 MB 白下；
    暂停 / 跳过如实回「没有生效」，不是 500；自动准备途中取消时要记的暂停写不进去，
    也不能让异常跑出线程。"""
    monkeypatch.setattr(ri, "install_online",
                        lambda kinds, **kw: (_ for _ in ()).throw(AssertionError("写不了还开工")))
    monkeypatch.setattr(rp, "runtime_writable", lambda: (False, "拒绝访问"))
    _real_app(monkeypatch)
    env.client.post("/api/resources/prepare", json={"action": "start", "auto": True})
    _wait_idle()
    j = env.client.get("/api/resources/poll").get_json()
    assert j["done"] and j["ok_done"] is False and j["phase"] == "没有开始"
    assert "工具目录不可写" in j["note"] and "管理员" in j["note"]
    # 状态文件写不了：控制接口如实说没生效
    def refuse(p):
        raise PermissionError(13, "拒绝访问")
    monkeypatch.setattr(rp, "write_state", refuse)
    for body in ({"action": "skip", "kind": "pandoc"}, {"action": "pause"},
                 {"action": "resume"}, {"action": "retry", "kind": "git"}):
        r = env.client.post("/api/resources/prepare", json=body)
        assert r.status_code == 500, body
        j = r.get_json()
        assert j["ok"] is False and "没有生效" in j["err"] and "管理员" in j["err"], body
    # 不抛（抛就是界面 500 / 线程里的未处理异常）
    assert rp.set_paused(True)["paused"] is False and rp.mark_item("git", "failed", "x")["items"] == {}
    # 自动准备途中取消：要记的「暂停」写不进去，任务照样干净地收尾、异常不出线程
    # （出了线程 pytest 会把它报成 PytestUnhandledThreadException，这条用例就红了）。
    # 目录本身能写、只有状态文件写不了（文件被占用 / 只读）——所以任务开工了
    monkeypatch.setattr(rp, "runtime_writable", lambda: (True, ""))
    monkeypatch.setattr(ri, "install_online",
                        _fake_install(raise_=ri.InstallCancelled("用户取消安装")))
    monkeypatch.setattr(rp, "net_ok", lambda todo, force=False, alive=None: True)
    env.client.post("/api/resources/prepare", json={"action": "start"})
    _wait_idle()
    j = env.client.get("/api/resources/poll").get_json()
    assert j["cancelled"] is True and j["done"] is True and rp.read_state()["paused"] is False


def test_retry_refuses_items_that_cannot_be_installed_online(env, monkeypatch):
    """装进系统的那几项没有在线通道：起了任务只会「跳过」完事、末了报「完成」。"""
    ran = []
    monkeypatch.setattr(ri, "install_online", _fake_install(on_call=lambda kinds, log, bp: ran.append(kinds)))
    monkeypatch.setattr(res_boot, "install_channels", lambda k: (False, k != "onlyoffice"))
    r = env.client.post("/api/resources/prepare", json={"action": "retry", "kind": "onlyoffice"})
    assert r.status_code == 400 and "不支持在线安装" in r.get_json()["err"] and ran == []
    monkeypatch.setattr(res_boot, "install_channels",
                        lambda k: (False, k not in ("docenv", "qpdf", "onlyoffice", "electron")))
    assert env.client.post("/api/resources/prepare", json={"action": "retry", "kind": "git"}).get_json()["started"]
    _wait_idle()


def test_a_hand_edited_failure_count_does_not_break_the_status_api(env):
    """状态文件被手改坏（次数写成了字母）：状态接口照常回答，次数当 0——不是 500。"""
    (env.rt / ".setup_state.json").write_text(json.dumps(
        {"v": 1, "items": {"git": {"status": "failed", "tries": "abc"}}}), encoding="utf-8")
    r = env.client.get("/api/resources/prepare")
    assert r.status_code == 200
    by = {x["kind"]: x for x in r.get_json()["order"]}
    assert by["git"]["tries"] == 0 and by["git"]["action"] == rp.DO
    assert rp.mark_item("git", "failed", "x")["items"]["git"]["tries"] == 1


def test_writable_check_touches_the_tool_dir_only_the_way_the_installer_would(env, monkeypatch):
    ok, why = rp.runtime_writable()
    assert ok is True and why == "" and not [p for p in env.rt.iterdir() if p.name.startswith("w_")]

    def refuse(*a, **k):
        raise PermissionError(13, "拒绝访问")
    import tempfile
    monkeypatch.setattr(tempfile, "TemporaryFile", refuse)
    ok, why = rp.runtime_writable()
    assert ok is False and "拒绝访问" in why
    # 测试进程的落点不在沙箱里：不去碰它（沿用写保护那道闸）
    monkeypatch.setattr(tempfile, "TemporaryFile", lambda **k: (_ for _ in ()).throw(AssertionError("碰了真实目录")))
    monkeypatch.setattr(res_boot, "app_dir", lambda: _st.APP_DIR)
    assert rp.runtime_writable() == (True, "")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
