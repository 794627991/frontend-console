# -*- coding: utf-8 -*-
"""后台命令可视化（2026-12-01 用户需求）的接口契约。

用户原话：「有后台在执行，但是前端看不到。至少后台任务执行时，我得知道有
几个后台在执行、运行多久了。」

约定：/api/harness/sessions 的每个条目带 bg_shells（在飞的
run_in_background Bash 列表，每项 {t0, desc, cmd}）。走这条轮询路而不是
v4 事件投影，是因为它自带 F5/切会话后的恢复——活对象内存即真源。

这里直测路由函数，桩掉会话注册表，不碰真实 meta/进程。
"""
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness import routes as _R          # noqa: E402
from src.harness.session import HarnessSession as _HS   # noqa: E402


def _stub(sid, shells):
    s = _HS.__new__(_HS)
    s.sid = sid
    s.alive = True
    s.busy = False
    s.busy_since = None
    s.last_active = 0
    s.ask = None
    s._bg_shells = shells
    s.emit = lambda ev: None
    return s


def test_sessions_route_carries_bg_shells():
    """每条后台命令带调用号（tid，停它时认领用）、开跑时刻、说明与命令行，以及「此刻停不停得了」；
    基座给这条后台工作的号只在后端登记表里（停它时用），不发前端。"""
    a = _stub("a", {"t1": {"t0": 1700000000000, "desc": "盯网络",
                           "cmd": "ping 1.2.3.4", "task_id": "exec_x1"}})
    b = _stub("b", {})
    c = _stub("c", {"t2": {"t0": 1700000001000, "desc": "日志",
                           "cmd": "tail -f x"},
                    "t3": {"t0": 1700000002000, "desc": "构建", "cmd": "make"}})

    orig_sessions = getattr(_R, "_sessions", None)
    orig_meta = getattr(_R, "_meta", None)
    orig_lock = getattr(_R, "_sessions_lock", None)
    try:
        _R._sessions = {"a": a, "b": b, "c": c}
        _R._sessions_lock = threading.Lock()
        _R._meta = {sid: {"title": "sess-" + sid, "last_active": 1}
                    for sid in ("a", "b", "c")}
        from src.server import app
        # harness 蓝图可能挂在 worker app 上；用 worker_app 兜底
        a_app = app
        if sum(1 for r in a_app.url_map.iter_rules()
               if "harness" in str(r)) <= 2:
            from src.worker_app import build_app
            a_app = build_app()
        cli = a_app.test_client()
        r = cli.get("/api/harness/sessions")

        # 路由可能因 offload 重定向（307）——真实服务端口会跟；测试内直接
        # 找到 handler 调用即可，避免依赖网络层。
        if r.status_code == 307:
            raise RuntimeError("路由被重定向，测试需直调 handler")
        j = r.get_json() or {}
        assert j.get("ok") is True, j
        items = {x["sid"]: x for x in j.get("sessions") or []}
        assert set(items) == {"a", "b", "c"}, items.keys()
        assert [x["desc"] for x in items["a"]["bg_shells"]] == ["盯网络"]
        assert items["a"]["bg_shells"][0]["cmd"] == "ping 1.2.3.4"
        assert items["a"]["bg_shells"][0]["tid"] == "t1", "调用号要带：停它时按它认领"
        assert set(items["a"]["bg_shells"][0]) == {"tid", "t0", "desc", "cmd", "canStop"}, "基座的号不发前端"
        # 停不停得了随条目自带：有号的能停，没号的不能（用户实锤「回合结束时后台任务出现停止标志」——
        # 前端的停止凭据清单只在注册表同步时刷新，条目自己带着才不用等）
        assert items["a"]["bg_shells"][0]["canStop"] is True
        assert [x["canStop"] for x in items["c"]["bg_shells"]] == [False, False], "没给号的后台命令停不了"
        assert [x["tid"] for x in items["c"]["bg_shells"]] == ["t2", "t3"]
        assert items["b"]["bg_shells"] == [], "无后台命令应是空列表非缺字段"
        assert len(items["c"]["bg_shells"]) == 2
        assert all(x["t0"] > 0 for x in items["c"]["bg_shells"])
    finally:
        if orig_sessions is not None:
            _R._sessions = orig_sessions
        if orig_meta is not None:
            _R._meta = orig_meta
        if orig_lock is not None:
            _R._sessions_lock = orig_lock


def test_route_slices_shell_list():
    """多后台命令时单会话只取前 20 条（防一次轮询回包过大）。"""
    many = {"t%02d" % i: {"t0": 1700000000000 + i, "desc": "d%d" % i,
                          "cmd": "c%d" % i} for i in range(30)}
    s = _stub("x", many)
    orig_sessions = getattr(_R, "_sessions", None)
    orig_meta = getattr(_R, "_meta", None)
    orig_lock = getattr(_R, "_sessions_lock", None)
    try:
        _R._sessions = {"x": s}
        _R._sessions_lock = threading.Lock()
        _R._meta = {"x": {"title": "t", "last_active": 1}}
        from src.server import app
        a_app = app
        if sum(1 for r in a_app.url_map.iter_rules()
               if "harness" in str(r)) <= 2:
            from src.worker_app import build_app
            a_app = build_app()
        j = a_app.test_client().get("/api/harness/sessions").get_json() or {}
        items = {x["sid"]: x for x in j.get("sessions") or []}
        assert len(items["x"]["bg_shells"]) == 20
    finally:
        if orig_sessions is not None:
            _R._sessions = orig_sessions
        if orig_meta is not None:
            _R._meta = orig_meta
        if orig_lock is not None:
            _R._sessions_lock = orig_lock


if __name__ == "__main__":
    test_sessions_route_carries_bg_shells()
    print("sessions route bg_shells PASS")
    test_route_slices_shell_list()
    print("bg_shells slice PASS")
