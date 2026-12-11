# -*- coding: utf-8 -*-
"""worker 心跳兜底（2026-12-01 探活误报连环杀事故）。

实锤经过：主进程的探活请求连续 5 秒超时（同一 worker 对浏览器 / curl / 其他
Python 进程都 1~20ms 正常），90 秒后「6 连败」判定把健康 worker 杀掉重启，
会话连环中断、ask 提问卡片成孤儿。修复两层：
  · `_health_ok` 改 http.client 直连并记录异常（取证）；
  · worker 每 10 秒写心跳文件，探活 6 连败后先看心跳——新鲜就**不重启**，
    只有心跳也停了（真 GIL 挂死）才恢复重启语义。

这里钉死判据与监护接线：`_heartbeat_fresh` 的新鲜度/pid 校验、
`_heartbeat_fresh_retry` 的瞬时读失败重试、`_hung_should_restart` 的三态与宽限
轮次、`_health_ok` 对本地真实 HTTP 服务的探活（200/非 200/拒绝/代理环境隔离）、
心跳线程落盘、以及 `_supervisor` 在心跳新鲜宽限 / 心跳过期强杀 / 进程自然死亡
重拉后清零 `_hb_episodes` 的接线行为（monkeypatch 替掉真实子进程与等待）。
"""
import json
import os
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("FC_TEST_CHILD", "1")

from src import worker_app as wa  # noqa: E402


def _write_hb(path, ts=None, pid=1234):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"ts": time.time() if ts is None else ts, "pid": pid}, f)


def test_fresh_heartbeat_is_fresh(tmp_path, monkeypatch):
    hb = tmp_path / "claude_worker.heartbeat"
    _write_hb(str(hb), pid=4321)
    monkeypatch.setattr(wa, "_heartbeat_path", lambda: str(hb))
    monkeypatch.setattr(wa, "_proc", types.SimpleNamespace(pid=4321))
    assert wa._heartbeat_fresh() is True


def test_stale_heartbeat_is_not_fresh(tmp_path, monkeypatch):
    hb = tmp_path / "claude_worker.heartbeat"
    _write_hb(str(hb), ts=time.time() - wa._HEARTBEAT_MAX_AGE - 5, pid=4321)
    monkeypatch.setattr(wa, "_heartbeat_path", lambda: str(hb))
    monkeypatch.setattr(wa, "_proc", types.SimpleNamespace(pid=4321))
    assert wa._heartbeat_fresh() is False


def test_heartbeat_from_another_worker_pid_is_not_fresh(tmp_path, monkeypatch):
    """残留的旧 worker 心跳（pid 对不上当前 _proc）或缺少 pid 不能冒充存活证据。"""
    hb = tmp_path / "claude_worker.heartbeat"
    _write_hb(str(hb), pid=1111)
    monkeypatch.setattr(wa, "_heartbeat_path", lambda: str(hb))
    monkeypatch.setattr(wa, "_proc", types.SimpleNamespace(pid=2222))
    assert wa._heartbeat_fresh() is False
    # pid 缺失/为 0 且当前有 _proc：不能绕过 pid 校验
    _write_hb(str(hb), pid=0)
    assert wa._heartbeat_fresh() is False
    # ts <= 0：非法时间戳
    _write_hb(str(hb), ts=0, pid=2222)
    assert wa._heartbeat_fresh() is False


def test_missing_or_broken_heartbeat_is_not_fresh(tmp_path, monkeypatch):
    hb = tmp_path / "claude_worker.heartbeat"
    monkeypatch.setattr(wa, "_heartbeat_path", lambda: str(hb))
    monkeypatch.setattr(wa, "_proc", None)
    assert wa._heartbeat_fresh() is False          # 文件不存在
    hb.write_text("not json", encoding="utf-8")
    assert wa._heartbeat_fresh() is False          # 坏文件


def test_no_heartbeat_path_configured():
    """拿不到 DATA_DIR 时按「不新鲜」处理——退回原来的探活判据。"""
    import pytest
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wa, "_heartbeat_path", lambda: "")
        assert wa._heartbeat_fresh() is False


def test_hung_should_restart_only_when_heartbeat_also_dead():
    # 未到阈值：怎么都不重启
    assert wa._hung_should_restart(1, False) is False
    assert wa._hung_should_restart(5, True) is False
    # 到阈值 + 心跳新鲜（worker 活着、探活客户端坏了）：不重启
    assert wa._hung_should_restart(6, True) is False
    # 到阈值 + 心跳也停了（真挂死）：重启
    assert wa._hung_should_restart(6, False) is True
    assert wa._hung_should_restart(9, False) is True


def test_heartbeat_grace_is_limited_to_two_episodes():
    """对抗审计 P1：心跳新鲜只能宽限有限轮——同一进程连续第 3 次「6 连败 +
    心跳新鲜」必须照常重启，否则「解释器活、HTTP 层挂死」的状态永不自愈
    （心跳线程不经过 WSGI accept/分发，证明不了 /health 可用）。"""
    assert wa._hung_should_restart(6, True, 0) is False
    assert wa._hung_should_restart(6, True, 1) is False
    assert wa._hung_should_restart(6, True, 2) is True
    assert wa._hung_should_restart(9, True, 2) is True
    # 心跳本身过期：第 1 轮就重启（不用等宽限）
    assert wa._hung_should_restart(6, False, 0) is True


def _serve_health(status):
    """起一个只回 /health 的本地 HTTP 服务，返回 (base, shutdown)。"""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                      # noqa: N802
            body = b'{"ok":true}'
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):             # 安静
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv.server_port, srv.shutdown


def test_health_ok_against_a_real_local_server(monkeypatch):
    """_health_ok 真打本地 HTTP（审计 P2 缺口：此前完全没有测试——退回 urllib
    也会全绿，而 2026-12-01 的修复目的正是「不经 urllib 环境层」）。"""
    base, stop = _serve_health(200)
    try:
        monkeypatch.setattr(wa, "_base", base)
        assert wa._health_ok() is True
    finally:
        stop()


def test_health_ok_false_on_non_200_and_dead_port(monkeypatch):
    base, stop = _serve_health(500)
    try:
        monkeypatch.setattr(wa, "_base", base)
        assert wa._health_ok() is False        # 非 200 = 失败（且不抛）
    finally:
        stop()
    # 端口死掉（连接拒绝）→ False，不抛
    monkeypatch.setattr(wa, "_base", "http://127.0.0.1:9")   # 几乎必然拒绝
    assert wa._health_ok() is False
    # _base 为空 = 未分离形态：视为健康
    monkeypatch.setattr(wa, "_base", "")
    assert wa._health_ok() is True


def test_health_ok_does_not_go_through_urllib_proxy_layer(monkeypatch):
    """把 HTTP_PROXY 指到死地址：urllib 会挂，http.client 直连不受影响。
    这是修复目的本身的锚（审计 P2 建议）。"""
    base, stop = _serve_health(200)
    try:
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
        monkeypatch.setattr(wa, "_base", base)
        assert wa._health_ok() is True
    finally:
        stop()


def test_heartbeat_loop_writes_file(tmp_path, monkeypatch):
    """心跳线程真的会写出带 pid/ts 的文件：把 sleep 换成 3600 让线程只跑一拍，
    依靠 daemon 属性随测试进程退出（不是「线程自己停」）。"""
    hb = tmp_path / "claude_worker.heartbeat"
    monkeypatch.setattr(wa, "_heartbeat_path", lambda: str(hb))
    monkeypatch.setattr(wa, "_HEARTBEAT_EVERY", 3600)   # 写一拍后睡很久
    import threading
    th = threading.Thread(target=wa._heartbeat_loop, daemon=True)
    th.start()
    for _ in range(50):
        if hb.exists():
            break
        time.sleep(0.02)
    th.join(timeout=0.05)   # daemon 线程会随进程退出，这里不强求
    assert hb.exists(), "心跳线程没有写出文件"
    j = json.loads(hb.read_text(encoding="utf-8"))
    assert j.get("pid") == os.getpid()
    assert abs(time.time() - float(j.get("ts"))) < 30


def test_heartbeat_fresh_retry_succeeds_after_transient_read_failure(monkeypatch, own_sleep):
    """审计 P2-C：判死前重试的核心语义——首次读失败（瞬时锁），重试后成功仍判新鲜。"""
    calls = [False, True]
    monkeypatch.setattr(wa, "_heartbeat_fresh", lambda: calls.pop(0))
    own_sleep(lambda _s: None)    # 只认本线程（原因见 conftest）
    assert wa._heartbeat_fresh_retry() is True
    assert calls == []

    # 3 次都失败才判不新鲜
    calls2 = [False, False, False]
    monkeypatch.setattr(wa, "_heartbeat_fresh", lambda: calls2.pop(0))
    assert wa._heartbeat_fresh_retry() is False
    assert calls2 == []


def test_supervisor_resets_hb_episodes_after_natural_death(monkeypatch):
    """审计 P2-A / P2-C：worker 累计宽限后自然死亡，重拉起的新 worker 必须以
    _hb_episodes == 0 起步，不得继承上一代的宽限计数导致首次 6 连败无宽限被杀。"""
    import threading

    class FakeProc:
        def __init__(self, pid, dead_at_call=None):
            self.pid = pid
            self.killed = False
            self._polls = 0
            self._dead_at = dead_at_call

        def poll(self):
            self._polls += 1
            if self.killed:
                return -9
            if self._dead_at is not None and self._polls >= self._dead_at:
                return 1
            return None

        def kill(self):
            self.killed = True

    class FakeStop:
        def __init__(self, max_waits):
            self._n = 0
            self._max = max_waits
            self._set = False

        def is_set(self):
            return self._set

        def wait(self, _sec):
            self._n += 1
            if self._n > self._max:
                self._set = True
            return self._set

    # 场景：旧 worker 先经历 2 轮「6 连败 + 心跳新鲜」（_hb_episodes 涨到 2，此时
    # 下一次 6 连败就会被杀），随后它在第 37 次 poll 自然死亡 → 重拉新 worker →
    # 新 worker 再经历 1 轮「6 连败 + 心跳新鲜」必须仍享有宽限（不被 kill）！
    p1 = FakeProc(pid=1001, dead_at_call=37)
    p2 = FakeProc(pid=1002, dead_at_call=None)
    spawned = []

    def fake_spawn(port):
        spawned.append(p2)
        return p2, port or 18999

    monkeypatch.setattr(wa, "_proc", p1)
    monkeypatch.setattr(wa, "_hung", 0)
    monkeypatch.setattr(wa, "_hb_episodes", 0)
    monkeypatch.setattr(wa, "_last_port", 18999)
    monkeypatch.setattr(wa, "_stop", FakeStop(max_waits=58))
    monkeypatch.setattr(wa, "_lock", threading.Lock())
    monkeypatch.setattr(wa, "_health_ok", lambda: False)
    monkeypatch.setattr(wa, "_heartbeat_fresh_retry", lambda: True)
    monkeypatch.setattr(wa, "_spawn_once", fake_spawn)
    monkeypatch.setattr(wa, "_apply_base", lambda port, pid: None)

    wa._supervisor(18999)

    assert len(spawned) == 1, "自然死亡后应重拉一次新 worker"
    assert p1.killed is False, "旧 worker 是自然死亡，不应被误杀"
    assert p2.killed is False, "新 worker 继承了旧 _hb_episodes 导致无宽限被误杀！"
    assert wa._hb_episodes == 1, f"新 worker 经历 1 轮宽限后应为 1，实际 {wa._hb_episodes}"


def test_supervisor_kills_when_heartbeat_dead(monkeypatch):
    """对照：6 连败且心跳也停时，supervisor 必须真的 kill 并重拉。"""
    import threading

    class FakeProc:
        def __init__(self, pid):
            self.pid = pid
            self.killed = False

        def poll(self):
            return -9 if self.killed else None

        def kill(self):
            self.killed = True

    class FakeStop:
        def __init__(self, max_waits):
            self._n = 0
            self._max = max_waits
            self._set = False

        def is_set(self):
            return self._set

        def wait(self, _sec):
            self._n += 1
            if self._n > self._max:
                self._set = True
            return self._set

    p1 = FakeProc(pid=2001)
    p2 = FakeProc(pid=2002)
    spawned = []
    monkeypatch.setattr(wa, "_proc", p1)
    monkeypatch.setattr(wa, "_hung", 0)
    monkeypatch.setattr(wa, "_hb_episodes", 0)
    monkeypatch.setattr(wa, "_last_port", 18999)
    monkeypatch.setattr(wa, "_stop", FakeStop(max_waits=20))
    monkeypatch.setattr(wa, "_lock", threading.Lock())
    monkeypatch.setattr(wa, "_health_ok", lambda: False)
    monkeypatch.setattr(wa, "_heartbeat_fresh_retry", lambda: False)
    monkeypatch.setattr(wa, "_spawn_once", lambda port: (spawned.append(p2) or p2, 18999))
    monkeypatch.setattr(wa, "_apply_base", lambda port, pid: None)

    wa._supervisor(18999)

    assert p1.killed is True, "心跳过期 + 6 连败必须 kill 旧 worker"
    assert len(spawned) == 1 and wa._proc is p2
    assert wa._hb_episodes == 0


def test_supervisor_only_checks_heartbeat_at_threshold_and_kills_on_third_episode(monkeypatch):
    """_hung < 6 不应白调 _heartbeat_fresh_retry；同一进程连续第 3 轮「6 连败 + 心跳新鲜」
    必须照常 kill 重启（防 HTTP 层挂死永不自愈）。"""
    import threading

    class FakeProc:
        def __init__(self, pid):
            self.pid = pid
            self.killed = False

        def poll(self):
            return -9 if self.killed else None

        def kill(self):
            self.killed = True

    class FakeStop:
        def __init__(self, max_waits):
            self._n = 0
            self._max = max_waits
            self._set = False

        def is_set(self):
            return self._set

        def wait(self, _sec):
            self._n += 1
            if self._n > self._max:
                self._set = True
            return self._set

    p1 = FakeProc(pid=3001)
    p2 = FakeProc(pid=3002)
    hb_calls = []
    spawned = []
    monkeypatch.setattr(wa, "_proc", p1)
    monkeypatch.setattr(wa, "_hung", 0)
    monkeypatch.setattr(wa, "_hb_episodes", 0)
    monkeypatch.setattr(wa, "_last_port", 18999)
    # 3 轮 × 6 次失败 × 3 tick = 54 次 wait + 1 次重拉退避 wait = 55
    monkeypatch.setattr(wa, "_stop", FakeStop(max_waits=55))
    monkeypatch.setattr(wa, "_lock", threading.Lock())
    monkeypatch.setattr(wa, "_health_ok", lambda: False)
    monkeypatch.setattr(wa, "_heartbeat_fresh_retry",
                        lambda: (hb_calls.append(1) or True))
    monkeypatch.setattr(wa, "_spawn_once", lambda port: (spawned.append(p2) or p2, 18999))
    monkeypatch.setattr(wa, "_apply_base", lambda port, pid: None)

    wa._supervisor(18999)

    assert len(hb_calls) == 3, f"只在 3 次满 6 连败时核对心跳，实际调了 {len(hb_calls)} 次"
    assert p1.killed is True, "第 3 轮宽限用尽必须 kill 旧 worker"
    assert len(spawned) == 1 and wa._proc is p2
    assert wa._hb_episodes == 0


def test_supervisor_respawns_when_no_worker_ever_came_up(monkeypatch):
    """首次拉起握手超时被杀之后 _proc 是 None、_last_port 是 0：监护必须把它当「没有 worker
    在跑」重拉一个（这正是首次拉起失败后转入监护所依赖的），端口用传进来的那个。"""
    import threading

    class FakeProc:
        def __init__(self, pid):
            self.pid = pid
            self.killed = False

        def poll(self):
            return -9 if self.killed else None

        def kill(self):
            self.killed = True

    class FakeStop:
        def __init__(self, max_waits):
            self._n = 0
            self._max = max_waits
            self._set = False

        def is_set(self):
            return self._set

        def wait(self, _sec):
            self._n += 1
            if self._n > self._max:
                self._set = True
            return self._set

    p2 = FakeProc(pid=4002)
    spawned = []

    def fake_spawn(port):
        spawned.append(port)
        return p2, port

    monkeypatch.setattr(wa, "_proc", None)
    monkeypatch.setattr(wa, "_last_port", 0)
    monkeypatch.setattr(wa, "_hung", 3)             # 上一代留下的计数不许带进新进程
    monkeypatch.setattr(wa, "_hb_episodes", 2)
    monkeypatch.setattr(wa, "_stop", FakeStop(max_waits=2))
    monkeypatch.setattr(wa, "_lock", threading.Lock())
    monkeypatch.setattr(wa, "_health_ok", lambda: True)
    monkeypatch.setattr(wa, "_spawn_once", fake_spawn)
    monkeypatch.setattr(wa, "_apply_base", lambda port, pid: None)

    wa._supervisor(18999)

    assert spawned == [18999], "没有 worker 在跑：按传进来的端口重拉一次"
    assert wa._proc is p2 and wa._last_port == 18999
    assert wa._hung == 0 and wa._hb_episodes == 0, "新进程以零计数起步"
    assert p2.killed is False
