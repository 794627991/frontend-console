# -*- coding: utf-8 -*-
"""在线安装开工前的网络探测（src/res/res_api.py 的 _probe_net）：等探测的时候用户
点了取消，必须按取消收尾。

_probe_net 把探测（最多二十几秒）放在它自己的线程里，任务线程只等到「有结论」与
「要取消」先来的那个。2026-12-07 复审实锤：循环里先看「探测结束没」、再看「用户取消
没」——用户点了取消之后探测紧接着才出结论、任务线程还在那 0.25 秒的等待里，醒来看见
探测已结束就照常返回「不通」，这一轮按「等待网络」收了尾（任务标成成功），用户点的
取消像没生效。用户的取消优先于探测结论。

不联网：res_prepare.net_ok 整个换掉，由用例控制它什么时候出什么结论。"""
import os
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: E402,F401  触发测试自隔离
from src.res import res_api, res_install  # noqa: E402
from src.res import res_prepare as rp  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    yield


class _Outcome:
    def __init__(self):
        self.done = threading.Event()
        self.value = None
        self.error = None
        self.seconds = 0.0


def _probe_in_thread(monkeypatch, probe, cancel_after=None, wait=8.0, cancel=None, ready=None):
    """在后台线程里调真实的 _probe_net；cancel_after 秒后让 should_cancel 变真
    （传入 ready 时等它置位——探测线程已经跑起来——才开始计时）。
    cancel 可由用例传入同一个字典（探测替身里能看到用户取消没）。
    返回 _Outcome（done 在函数返回 / 抛错时置位）。"""
    state = {}
    monkeypatch.setattr(res_api, "_state", state)       # 探测只写阶段标志，不碰真实任务状态
    monkeypatch.setattr(rp, "net_ok", probe)
    cancel = cancel if cancel is not None else {"on": False}
    out = _Outcome()
    timer = [None]

    def arm():
        if cancel_after is not None:
            timer[0] = threading.Timer(cancel_after, lambda: cancel.update(on=True))
            timer[0].start()

    if ready is None:
        arm()
    else:
        ready.wait(3.0)
        arm()

    def run():
        t0 = time.time()
        try:
            out.value = res_api._probe_net(["libreoffice"], False, lambda: cancel["on"])
        except BaseException as e:                      # noqa: BLE001  交回用例判断
            out.error = e
        finally:
            out.seconds = time.time() - t0
            out.done.set()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    try:
        assert out.done.wait(wait), "_probe_net 没有在 %s 秒内返回（卡住了）" % wait
    finally:
        if timer[0]:
            timer[0].cancel()
    out.state = state
    out.cancelled_flag = cancel["on"]
    return out


def test_cancelling_just_before_the_probe_answered_still_cancels(monkeypatch):
    """用户先点了取消，探测紧接着才出「不通」（任务线程还在那 0.25 秒的等待里）：
    按取消收尾。（原先：醒来先看探测——已经结束了，就照常返回「不通」，这一轮按
    「等待网络」收尾、任务标成成功。）"""
    cancel, ready, answered = {"on": False}, threading.Event(), threading.Event()

    def probe(kinds, force=False, alive=None):
        ready.set()
        while not cancel["on"]:                         # 用户点了取消……
            time.sleep(0.005)
        time.sleep(0.03)                                # ……探测才出结论；任务线程还在等
        answered.set()
        return False

    out = _probe_in_thread(monkeypatch, probe, cancel_after=0.05, cancel=cancel, ready=ready)
    assert answered.wait(3.0), "探测替身没走到出结论那一步"
    assert isinstance(out.error, res_install.InstallCancelled), (
        "用户点了取消，_probe_net 却返回了 %r" % (out.value,))
    assert out.seconds < 2.0
    assert out.state.get("probing") is False, "标志要复位"


def test_cancelling_while_the_probe_is_running_does_not_wait_for_it(monkeypatch):
    """探测还在跑（这里让它最多卡 5 秒）：取消要立刻生效，不等它跑完；探测线程经
    alive 回调知道没人等了（net_ok 据此不记缓存）。"""
    release = threading.Event()
    seen = {}

    def probe(kinds, force=False, alive=None):
        release.wait(5.0)
        seen["alive_after_cancel"] = alive() if alive else None
        return False

    try:
        out = _probe_in_thread(monkeypatch, probe, cancel_after=0.05)
    finally:
        release.set()
    assert isinstance(out.error, res_install.InstallCancelled), out.value
    assert out.seconds < 3.0, "取消后还在等探测：%0.1f 秒" % out.seconds
    for _ in range(200):                                 # 探测线程醒来后看一眼 alive
        if "alive_after_cancel" in seen:
            break
        time.sleep(0.01)
    assert seen == {"alive_after_cancel": False}, "取消后探测线程应看到「没人等了」：%r" % (seen,)


def test_the_probe_answer_comes_back_when_nobody_cancels(monkeypatch):
    for answer in (True, False):
        out = _probe_in_thread(monkeypatch, lambda kinds, force=False, alive=None, a=answer: a)
        assert out.error is None and out.value is answer
        assert out.state.get("probing") is False
        assert out.state.get("phase") == "在线安装", "探完把阶段写回去（后面的收尾接着写自己的）"


def test_a_probe_that_blows_up_fails_the_round(monkeypatch):
    def probe(kinds, force=False, alive=None):
        raise OSError("网卡炸了")

    out = _probe_in_thread(monkeypatch, probe)
    assert isinstance(out.error, OSError) and "网卡炸了" in str(out.error)
    assert out.state.get("probing") is False


def test_the_phase_tells_the_ui_that_a_probe_is_under_way(monkeypatch):
    started = threading.Event()

    def probe(kinds, force=False, alive=None):
        started.set()
        time.sleep(0.2)
        return True

    monkeypatch.setattr(res_api, "_state", {})
    monkeypatch.setattr(rp, "net_ok", probe)
    t = threading.Thread(target=res_api._probe_net, args=(["libreoffice"], False, lambda: False), daemon=True)
    t.start()
    assert started.wait(3.0)
    assert res_api._state.get("phase") == "检测网络" and res_api._state.get("probing") is True, (
        "界面看得出这几秒在等什么；取消接口据此说准话：%r" % (res_api._state,))
    t.join(5.0)
    assert not t.is_alive()
    assert res_api._state.get("probing") is False
