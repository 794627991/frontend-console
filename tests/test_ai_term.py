# -*- coding: utf-8 -*-
"""AI 同屏终端的后端部分（src/harness/ai_term.py）+ MCP 工具的接入点 + run_script 脚本进程。

- ai_term：推送去重、连接身份（meta）、认会话号（走 ai_browser 的同一套，这里换掉成假的）、
  /show /forget 路由的行为；
- MCP 工具：connect_serial / send_command / send_raw / send_burst 在操作连接时调 /api/ai_term/show
  （失败不挡操作）；_TOOLS 里有 run_script 且描述讲清 term.* 名称；
- mcp_script：run_script 子进程真跑（只调假后端，不联网、不写盘；子进程的临时文件走工程内）。
"""
import json
import os
import subprocess
import sys

import pytest
from flask import Flask

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness import ai_term as T  # noqa: E402
from src.harness import mcp_server as M  # noqa: E402
from src.harness import mcp_script as S  # noqa: E402


class _Conn:
    kind = "serial"
    gen = "G1"

    def __init__(self, **kw):
        self.__dict__.update(kw)


@pytest.fixture
def cleared(monkeypatch):
    """清空模块级状态与连接表，测试之间互不影响。"""
    sent = []
    monkeypatch.setattr(T, "_broadcast_to_ai", lambda item: sent.append(item))
    ports = {"COM3": _Conn(baud=115200),
             "ssh:h:22#2": _Conn(kind="ssh", host="h", username="u", ssh_port=22),
             "telnet:t:23": _Conn(kind="telnet", host="t", telnet_port=23),
             "shell:pwsh:2": _Conn(kind="shell", shell_key="pwsh", shell_name="PowerShell 7", cwd="D:\\w")}
    import src.app_state as st
    monkeypatch.setattr(T, "_need_port", lambda pid: ports.get(pid))
    monkeypatch.setattr(T, "_request_sid", lambda: "")
    with T._insured_lock:
        T._insured.clear()
    return {"sent": sent, "ports": ports}


def test_show_for_pushes_once_and_again_after_forget(cleared):
    r1 = T.show_for("COM3", "")
    r2 = T.show_for("COM3", "")         # 同一连接、同样身份：不重推
    assert r1[0] is True and r2[0] is False
    assert len(cleared["sent"]) == 1
    f = cleared["sent"][0]
    assert f["kind"] == "ui_action" and f["action"] == "ai_term_open" and f["port_id"] == "COM3"
    assert f["meta"]["kind"] == "serial" and f["meta"]["label"] == "COM3" and f["meta"]["gen"] == "G1"
    assert "sid" not in f
    # force 重推
    assert T.show_for("COM3", "", force=True)[0] is True
    assert len(cleared["sent"]) == 2
    # 前端回报 /forget 之后再操作同一连接，重新推
    with T._insured_lock:
        for k in [k for k in T._insured if k[0] == "COM3"]:
            del T._insured[k]
    assert T.show_for("COM3", "")[0] is True
    assert len(cleared["sent"]) == 3


def test_meta_for_each_kind(cleared):
    T.show_for("ssh:h:22#2", "sid1")
    T.show_for("telnet:t:23", "")
    T.show_for("shell:pwsh:2", "")
    m = [f["meta"] for f in cleared["sent"]]
    assert m[0]["kind"] == "ssh" and m[0]["label"] == "u@h ·2" and m[0]["host"] == "h" and m[0]["user"] == "u"
    assert m[1]["kind"] == "telnet" and m[1]["label"] == "t:23"
    assert m[2]["kind"] == "shell" and m[2]["label"] == "PowerShell 7 ·2" and m[2]["cwd"] == "D:\\w"
    assert cleared["sent"][0]["sid"] == "sid1", "发起会话号带上（前端按它分流）"


def test_show_for_same_port_from_another_session_is_not_deduped(cleared):
    """两个会话先后操作同一连接：各推一次——按会话分的去重，不按 port_id 一个吞掉。"""
    assert T.show_for("COM3", "SIDA")[0] is True
    assert T.show_for("COM3", "SIDB")[0] is True
    assert T.show_for("COM3", "SIDA")[0] is False
    assert [f.get("sid") for f in cleared["sent"]] == ["SIDA", "SIDB"]


def test_show_for_unknown_port_is_noop(cleared):
    assert T.show_for("COM9", "") == (False, "")
    assert cleared["sent"] == []


def test_show_routes_and_forget(cleared, monkeypatch):
    app = Flask(__name__)
    app.register_blueprint(T.ai_term_bp)
    c = app.test_client()
    monkeypatch.setattr(T, "_request_sid", lambda: "SIDX")
    r = c.post("/api/ai_term/show", json={"port_id": "COM3"})
    j = r.get_json()
    assert j["ok"] and j["shown"] is True and "COM3" in j["tid"]
    assert cleared["sent"][0]["sid"] == "SIDX"
    r2 = c.post("/api/ai_term/show", json={"port_id": "COM3"}).get_json()
    assert r2["shown"] is False
    assert c.post("/api/ai_term/show", json={}).get_json()["ok"] is False
    assert c.post("/api/ai_term/show", json={"port_id": "COM9"}).get_json()["ok"] is False
    assert c.post("/api/ai_term/forget", json={"port_id": "COM3"}).get_json()["ok"] is True
    assert c.post("/api/ai_term/show", json={"port_id": "COM3"}).get_json()["shown"] is True


def test_mcp_terminal_tools_notify_show_before_sending(monkeypatch):
    posts = []
    monkeypatch.setattr(M, "_post", lambda url, path, body, timeout=30: (
        posts.append((path, body)) or (
            {"ok": True, "sent": 1, "response": [{"ts": 1, "tag": "", "text": "ok"}],
             "steps": [{"step": 1, "action": "cmd: ls", "response": []}]}
            if path.startswith("/api/ai/") and path not in ("/api/ai_term/show",) else
            ({"ok": True} if path == "/api/ai_term/show" else {"ok": True}))))
    monkeypatch.setattr(M, "_connect_wait_result", lambda url, body: (
        posts.append(("/api/connect", body)) or {"ok": True, "port_id": "COM7"}))
    M.tool_connect_serial("http://x", "COM7", 115200)
    M.tool_send_command("http://x", "COM7", "ls", 1.0)
    M.tool_send_raw("http://x", "COM7", [3])
    M.tool_send_burst("http://x", "COM7", [{"cmd": "x"}])
    paths = [p for p, _b in posts]
    assert paths.count("/api/ai_term/show") == 4, paths
    assert paths == ["/api/connect", "/api/ai_term/show", "/api/ai_term/show", "/api/ai/send",
                     "/api/ai_term/show", "/api/ai/send_raw", "/api/ai_term/show", "/api/ai/burst"], paths


def test_mcp_get_buffer_notifies_show(monkeypatch):
    calls = []
    monkeypatch.setattr(M, "_get", lambda url, path, params=None, timeout=30: (
        calls.append(path) or {"ok": True, "lines": [{"ts": 1, "tag": "", "text": "x"}]}))
    monkeypatch.setattr(M, "_post", lambda url, path, body, timeout=30: (calls.append(path) or {"ok": True}))
    out = M.tool_get_buffer("http://x", "COM7", 10)
    assert calls == ["/api/ai_term/show", "/api/ai/buffer"] and "x" in out


def test_run_script_bad_timeout_falls_back(monkeypatch):
    got = {}
    def fake_run(cmd, **kw):
        got["timeout"] = kw.get("timeout")
        class P:
            returncode = 0
            stdout = json.dumps({"ok": True, "result": 1, "stdout": ""})
            stderr = ""
        return P()
    monkeypatch.setattr(M.subprocess, "run", fake_run)
    M.tool_run_script("http://x", "result=1", timeout="abc")
    assert got["timeout"] == M._RUN_SCRIPT_TIMEOUT
    M.tool_run_script("http://x", "result=1", timeout=float("inf"))
    assert got["timeout"] == M._RUN_SCRIPT_TIMEOUT


def test_script_connect_cancels_on_timeout(monkeypatch):
    """脚本侧建连等不到终态要取消——否则建成了没人认领，占设备连接名额。"""
    posts, gets = [], []
    import src.harness.mcp_script as S2
    api = S2._Api("http://x")
    monkeypatch.setattr(api, "post", lambda path, body=None, timeout=30: (
        posts.append((path, body)) or (
            {"ok": True, "pending": True, "port_id": "ssh:h:22", "gen": "G1"}
            if path == "/api/connect" else {"ok": True})))
    monkeypatch.setattr(api, "get", lambda path, params=None, timeout=30: (
        gets.append((path, params)) or {"ok": True, "state": "pending"}))
    t = S2._Term(api)
    clock = [0.0]
    monkeypatch.setattr(S2.time, "monotonic", lambda: clock[0])
    import time as _t
    monkeypatch.setattr(S2.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + 200))
    j = t.connect_ssh("h", "u")
    assert j["ok"] is False and "超时" in j["err"]
    assert posts[0][0] == "/api/connect" and posts[0][1]["conn_token"].startswith("mcp-script-")
    assert posts[-1] == ("/api/connect/cancel", {"conn_token": posts[0][1]["conn_token"]})


def test_script_connect_notifies_on_success(monkeypatch):
    posts = []
    import src.harness.mcp_script as S2
    api = S2._Api("http://x")
    def post(path, body=None, timeout=30):
        posts.append(path)
        if path == "/api/connect":
            return {"ok": True, "pending": True, "port_id": "COM5", "gen": "G1"}
        return {"ok": True}
    monkeypatch.setattr(api, "post", post)
    monkeypatch.setattr(api, "get", lambda path, params=None, timeout=30: (
        {"ok": True, "state": "up", "result": {"ok": True, "port_id": "COM5"}}))
    j = S2._Term(api).connect_serial("COM5")
    assert j["ok"] is True
    assert posts == ["/api/connect", "/api/ai_term/show"], posts


def test_mcp_notify_failure_does_not_block_command(monkeypatch):
    calls = []
    def post(url, path, body, timeout=30):
        calls.append(path)
        if path == "/api/ai_term/show":
            raise OSError("后端没开 /show")
        return {"ok": True, "response": [{"ts": 1, "tag": "", "text": "hi"}]}
    monkeypatch.setattr(M, "_post", post)
    out = M.tool_send_command("http://x", "COM3", "ls", 1.0)
    assert "已发送: ls" in out and "hi" in out
    assert calls == ["/api/ai_term/show", "/api/ai/send"]


def test_run_script_tool_listed_and_dispatched():
    names = [t["name"] for t in M._TOOLS]
    assert "run_script" in names
    t = [t for t in M._TOOLS if t["name"] == "run_script"][0]
    assert "term.send_command" in t["description"] and "result" in t["description"]
    assert t["inputSchema"]["required"] == ["script"]
    assert M.tool_run_script("http://x", "   ") == "脚本为空"


def test_mcp_script_runs_in_subprocess_and_returns_result():
    """真起子进程（不联网）：脚本里只有纯计算 + 一个会被假后端拒掉的 api.get，验证 result / stdout / 错误。"""
    req = {"url": "http://127.0.0.1:1",
           "script": "print('hello')\nresult = {'n': sum(range(5)), 'joined': '-'.join(['a','b'])}\n"}
    p = subprocess.run([sys.executable, os.path.join(ROOT, "src", "harness", "mcp_script.py")],
                       input=json.dumps(req), capture_output=True, text=True, encoding="utf-8",
                       timeout=30, env=dict(os.environ, FC_MCP_PARENT="123"))
    last = [l for l in p.stdout.strip().splitlines() if l.strip()][-1]
    j = json.loads(last)
    assert j["ok"] is True and j["result"] == {"n": 10, "joined": "a-b"} and "hello" in j["stdout"]
    # 脚本抛错：ok False + 回溯，不炸子进程
    res = S.run_script("http://127.0.0.1:1", "raise ValueError('boom')")
    assert res["ok"] is False and "boom" in res["error"]
    # 超时 / 崩溃：tool_run_script 回文本
    out = M.tool_run_script("http://127.0.0.1:1", "import time; time.sleep(5)", timeout=1)
    assert "超时" in out


def test_run_script_format():
    s = M._format_script_result({"ok": True, "result": {"a": 1}, "stdout": "p\n"})
    assert '"a": 1' in s and "输出:" in s
    s2 = M._format_script_result({"ok": False, "error": "Traceback: x", "stdout": ""})
    assert "脚本执行失败" in s2 and "Traceback" in s2
