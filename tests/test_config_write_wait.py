# -*- coding: utf-8 -*-
"""配置写回撞上安全软件扫描：必须等它放开，不能一次失败就丢。

病根：tmp+replace 的最后一步是裸 os.replace。刚写完的文件会被安全软件扫上
好几秒（WinError 5 拒绝访问），一次失败就放弃 = 这一次保存静默丢失。全量测试里
~/.claude.json 的写回（启动自注册）这样失败过一次，单条复跑即过。
每个「等到了」的用例都配同场景的对照：改之前的写法在同样的假扫描下过不去。
"""
import json
import logging
import os
import re
import threading
import time
import traceback

import pytest

from src import app_state as st

_THIS_FILE = os.path.normcase(os.path.abspath(__file__))
_BASE_FILE = os.path.normcase(os.path.abspath(st.__file__))
_REAL_REPLACE = os.replace     # 任何 monkeypatch 之前的真实现：别的线程换名要用它


def _callsite():
    """真正的调用点：跳过本文件与底座 replace_retry 自己的帧。"""
    site = None
    for fs in traceback.extract_stack():
        fn = os.path.normcase(os.path.abspath(fs.filename))
        if fn in (_THIS_FILE, _BASE_FILE):
            continue
        site = fs
    if site is None:
        return "?"
    return "%s:%d %s" % (os.path.basename(site.filename), site.lineno, site.name)


class _Scanner:
    """假的安全软件扫描：前 n 次 os.replace 报「拒绝访问」，之后放行。

    os.replace / time.sleep 都是进程级的：装上之后**任何线程**都拿得到。所以只认
    装它的那个线程（被测代码就在这个线程上跑）——别的线程照常真换名、真睡，不拦
    也不记账（sleep 那一半见 conftest 的 own_sleep）。不这么做，全量里出过两种偶发
    红：别的线程换名多记一笔（calls 5≠4）；src/core/watchdog.py 的请求看门狗（2 秒
    一醒）撞上不真睡的假 sleep 立刻空转，把 slept 灌进 41 万个 2。
    每次调用都记下线程与调用点，计数不对时能直接看到多出来的那一次是谁发的、写的
    是哪个文件。"""

    def __init__(self, n):
        self.left = n
        self.calls = 0
        self.seen = []          # 每次被换名的 src
        self.slept = []         # 每次等待的秒数
        self.trace = []         # 每次调用：线程 | src -> dst | 调用点
        self._real = _REAL_REPLACE
        self._tid = threading.get_ident()

    def _mine(self):
        return threading.get_ident() == self._tid

    def replace(self, src, dst):
        if not self._mine():
            return self._real(src, dst)
        self.calls += 1
        self.seen.append(str(src))
        self.trace.append("%s | %s -> %s | %s" % (
            threading.current_thread().name, src, dst, _callsite()))
        if self.left > 0:
            self.left -= 1
            raise PermissionError(13, "拒绝访问", str(dst), 5)   # winerror=5
        return self._real(src, dst)


@pytest.fixture
def scanner(monkeypatch, own_sleep):
    """装上假扫描；返回一个「再拦 n 次」的工厂。本线程的 sleep 不真睡，只记账。"""
    def start(n):
        s = _Scanner(n)
        monkeypatch.setattr(os, "replace", s.replace)
        own_sleep(s.slept.append)
        return s
    return start


@pytest.fixture
def fake_home(monkeypatch, tmp_path):
    """把「家目录」指进沙箱——claude 的配置按 expanduser("~") 找，测试隔离不管它。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    # 隔离自检：被测代码就是按 expanduser("~") 找家目录的，它必须看到沙箱
    assert os.path.expanduser("~") == str(home)
    return home


def _legacy_replace(tmp, dst):
    """改之前的写法：裸 os.replace，失败睡一下再裸调一次。"""
    try:
        os.replace(tmp, dst)
    except PermissionError:
        time.sleep(0.08)
        os.replace(tmp, dst)


@pytest.fixture
def legacy_replace_retry(monkeypatch):
    """把底座换回改之前的写法（只认前两个参数），给对照用例用。"""
    def legacy(src, dst, tries=6, wait=0.02, budget=None):
        _legacy_replace(src, dst)
    monkeypatch.setattr(st, "replace_retry", legacy)


def _pair(tmp_path, name="state.json"):
    src = tmp_path / (name + ".tmp")
    src.write_text("{}", encoding="utf-8")
    return str(src), str(tmp_path / name)


def _run_in_worker(fn):
    """在另一个线程里跑 fn，等它结束；返回它实际花掉的秒数（判断「真睡了」用）。"""
    done = threading.Event()
    box = {}

    def worker():
        t0 = time.perf_counter()
        fn()
        box["took"] = time.perf_counter() - t0
        done.set()

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    try:
        assert done.wait(10), "别的线程没跑完（它的换名或等待被假实现截住了）"
    finally:
        th.join(10)
    return box["took"]


# ---- 底座 replace_retry 的两种模式 ----

def test_budget_mode_waits_out_the_scanner(scanner, tmp_path):
    src, dst = _pair(tmp_path)
    s = scanner(3)
    st.replace_retry(src, dst, budget=5.0)
    with open(dst, encoding="utf-8") as f:
        assert json.load(f) == {}
    assert s.calls == 4, s.trace                      # 3 次被拦 + 1 次放行
    assert s.slept == [0.02, 0.04, 0.08]     # 从 wait 起步翻倍


def test_budget_mode_gives_up_only_at_the_budget(scanner, tmp_path):
    src, dst = _pair(tmp_path)
    s = scanner(10 ** 6)                     # 一直被占着
    with pytest.raises(PermissionError):
        st.replace_retry(src, dst, budget=1.0)
    assert 0.5 <= sum(s.slept) <= 1.0        # 等到预算附近才放弃，且不超预算
    assert not os.path.exists(dst)
    assert os.path.exists(src)               # 没写进去的 tmp 留着，内容不丢


def test_zero_budget_does_not_wait(scanner, tmp_path):
    src, dst = _pair(tmp_path)
    s = scanner(1)
    with pytest.raises(PermissionError):
        st.replace_retry(src, dst, budget=0)
    assert (s.calls, s.slept) == (1, [])


def test_default_keeps_the_short_retry(scanner, tmp_path):
    """不给 budget = 老行为（worker 心跳这类高频小文件沿用）：6 次、间隔 20ms。"""
    src, dst = _pair(tmp_path)
    s = scanner(10 ** 6)
    with pytest.raises(PermissionError):
        st.replace_retry(src, dst)
    assert s.calls == 6
    assert s.slept == [0.02] * 5


def test_other_threads_are_left_alone(scanner, tmp_path):
    """假实现只认本线程：别的线程照常真换名、真睡，记账里没有它们；本线程照旧被拦
    （见 _Scanner 的说明——全量里那两种偶发红的回归）。"""
    osrc, odst = _pair(tmp_path, name="other.json")
    s = scanner(10 ** 6)

    def in_worker():
        st.replace_retry(osrc, odst, budget=5.0)      # 别的线程的换名：真做，不被拦
        time.sleep(0.05)                              # 别的线程的等待：真睡
    took = _run_in_worker(in_worker)
    assert os.path.exists(odst) and not os.path.exists(osrc)
    assert took >= 0.04
    assert (s.calls, s.slept) == (0, [])
    src, dst = _pair(tmp_path)
    with pytest.raises(PermissionError):
        st.replace_retry(src, dst)                    # 本线程照旧被拦
    assert (s.calls, s.slept) == (6, [0.02] * 5)


def test_own_sleep_leaves_other_threads_alone(own_sleep):
    """别的测试文件直接用 conftest 的 own_sleep（不经 scanner）：同样只认本线程。"""
    waited = []
    own_sleep(waited.append)
    took = _run_in_worker(lambda: time.sleep(0.05))
    assert took >= 0.04                               # 别的线程真睡
    assert waited == []                               # 记账里没有它
    time.sleep(1)
    assert waited == [1]                              # 本线程照旧走假实现、不真睡


def test_other_errors_are_not_retried(monkeypatch, tmp_path):
    src, dst = _pair(tmp_path)
    calls = []

    def disk_full(s, d):
        calls.append(s)
        raise OSError(28, "磁盘已满")

    monkeypatch.setattr(os, "replace", disk_full)
    with pytest.raises(OSError):
        st.replace_retry(src, dst, budget=5.0)
    assert len(calls) == 1


def test_the_old_way_fails_under_the_same_scanner(scanner, tmp_path):
    """对照：同一个假扫描下，改之前的写法过不去——「等到了」不是假绿。"""
    src, dst = _pair(tmp_path)
    scanner(3)
    with pytest.raises(PermissionError):
        _legacy_replace(src, dst)
    assert not os.path.exists(dst)


# ---- 工具自己的 config.json ----

def _config_fixture(monkeypatch, tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text('{"theme": "dark"}', encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(cfg))
    monkeypatch.setattr(st, "notify_user_file_written", lambda name: None)
    monkeypatch.setattr(st, "_CFG_LAST", {"d": None})
    return cfg


def _read(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def test_config_commit_waits_out_a_scanner(scanner, monkeypatch, tmp_path):
    cfg = _config_fixture(monkeypatch, tmp_path)
    s = scanner(3)
    ok, err = st.cfg_commit(lambda d: d.__setitem__("theme", "light"))
    assert (ok, err) == (True, None)
    assert _read(cfg)["theme"] == "light"
    assert s.calls == 4, s.trace


def test_config_commit_the_old_way_loses_the_save(scanner, legacy_replace_retry,
                                                  monkeypatch, tmp_path):
    """对照：改之前 cfg_commit 把 PermissionError 吞成 (False, 文案)——调用方基本
    不看返回值，这一次保存就没了。"""
    cfg = _config_fixture(monkeypatch, tmp_path)
    scanner(3)
    ok, err = st.cfg_commit(lambda d: d.__setitem__("theme", "light"))
    assert ok is False and "拒绝访问" in err
    assert _read(cfg)["theme"] == "dark"


# ---- Claude 的配置（settings.json / ~/.claude.json / profiles）----

def _claude_fixture(monkeypatch, tmp_path, fake_home):
    (fake_home / ".claude").mkdir()
    (fake_home / ".claude.json").write_text('{"projects": {}}', encoding="utf-8")
    monkeypatch.setattr(st, "STATE_DIR", str(tmp_path))
    import src.harness.claude_default as cd
    return cd


def _do_write(cd, what, tmp_path, fake_home):
    if what == "settings":
        cd._write_settings({"env": {"ANTHROPIC_AUTH_TOKEN": "t"}})
        return _read(fake_home / ".claude" / "settings.json")["env"]["ANTHROPIC_AUTH_TOKEN"]
    if what == "atomic_json":
        p = fake_home / ".claude" / "misc.json"
        cd._atomic_json(str(p), {"a": 1})
        return _read(p)["a"]
    if what == "onboarding":
        cd._preaccept_onboarding()
        return _read(fake_home / ".claude.json")["hasCompletedOnboarding"]
    cd._write_profiles({"profiles": [{"name": "p"}], "active": "p"})
    return _read(tmp_path / "claude_profiles.json")["active"]


@pytest.mark.parametrize("what", ["settings", "atomic_json", "onboarding", "profiles"])
def test_claude_config_writes_wait_out_a_scanner(scanner, monkeypatch, tmp_path,
                                                 fake_home, what):
    cd = _claude_fixture(monkeypatch, tmp_path, fake_home)
    s = scanner(3)
    assert _do_write(cd, what, tmp_path, fake_home) is not None
    assert s.calls == 4, s.trace


def test_claude_config_write_the_old_way_raises(scanner, legacy_replace_retry,
                                                monkeypatch, tmp_path, fake_home):
    """对照：改之前是裸调——假扫描下直接抛 PermissionError。"""
    cd = _claude_fixture(monkeypatch, tmp_path, fake_home)
    monkeypatch.setattr(cd, "_replace_config", _legacy_replace)
    scanner(3)
    with pytest.raises(PermissionError):
        cd._write_settings({"env": {"ANTHROPIC_AUTH_TOKEN": "t"}})
    assert not (fake_home / ".claude" / "settings.json").exists()


# ---- 每条会话必经的两处写回 ----

def test_trust_workspace_waits_out_a_scanner(scanner, monkeypatch, tmp_path, fake_home):
    import src.harness.claude_conn as cc
    claude_json = fake_home / ".claude.json"
    claude_json.write_text('{"projects": {}}', encoding="utf-8")
    proj = tmp_path / "proj"
    proj.mkdir()
    s = scanner(3)
    cc._trust_workspace(str(proj))       # 失败是吞掉的：没等到 = 信任位没写上
    d = _read(claude_json)
    key = str(proj).replace("\\", "/")
    assert d["projects"][key]["hasTrustDialogAccepted"] is True
    assert s.calls == 4, s.trace
    # tmp 名带 pid / tid：主进程的启动自注册也写这个文件，固定名会互相踩
    assert re.search(r"\.\d+\.\d+\.tmp$", s.seen[0])


def _meta_fixture(monkeypatch, tmp_path):
    import src.harness.meta as meta
    f = tmp_path / "sessions_meta.json"
    monkeypatch.setattr(meta, "_META_FILE", str(f))
    monkeypatch.setattr(meta, "_meta_loaded", True)
    return meta, f


def test_meta_save_waits_out_a_scanner(scanner, monkeypatch, tmp_path, caplog):
    meta, f = _meta_fixture(monkeypatch, tmp_path)
    saved = dict(meta._meta)
    meta._meta.clear()
    meta._meta["sid-1"] = {"sid": "sid-1", "title": "t"}
    try:
        s = scanner(3)
        with caplog.at_level(logging.WARNING):
            meta._meta_save()
        assert "落盘失败" not in caplog.text
        assert _read(f)["sid-1"]["title"] == "t"
        assert s.calls == 4, s.trace
    finally:
        meta._meta.clear()
        meta._meta.update(saved)


def test_meta_save_the_old_way_drops_the_save(scanner, legacy_replace_retry,
                                              monkeypatch, tmp_path, caplog):
    """对照：改之前只重试一次，仍失败就 warning——这一条会话的状态没存上。"""
    meta, f = _meta_fixture(monkeypatch, tmp_path)
    saved = dict(meta._meta)
    meta._meta.clear()
    meta._meta["sid-1"] = {"sid": "sid-1", "title": "t"}
    try:
        scanner(3)
        with caplog.at_level(logging.WARNING):
            meta._meta_save()
        assert "落盘失败" in caplog.text
        assert not f.exists()
    finally:
        meta._meta.clear()
        meta._meta.update(saved)
