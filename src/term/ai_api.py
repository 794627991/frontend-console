# -*- coding: utf-8 -*-
"""AI 专用串口/文件 API 的路由组（积木 2.0 批 3 从组装根 server.py 下沉回本域）。

MCP 工具（harness.mcp_server）与工具内 AI 会话经这些 HTTP 接口遥控串口：
- /api/ai/status|buffer|recent|ports|observe   查询连接状态与缓冲（纯文本省 token）
- /api/ai/send|send_raw|burst|stream           发送与 SSE 订阅
- /api/ai/open_file|compare_files|open_logs    让前端打开文件/对比视图/上报已开日志

连接的拥有者是本域的 routes.py（_ports 表）——AI 门面与连接管理同域，不走能力表。
本模块只有路由，原文逐字搬运。蓝图不设 url_prefix，URL 与下沉前一致。
"""
import json
import os
import time
from queue import Queue

from flask import Blueprint, Response, jsonify, request

from src.app_state import (
    _ai_clients, _ai_clients_lock, _broadcast_to_ai, _open_logs,
    _open_logs_lock, _ports, _ports_lock,
)
from src.term.routes import _q_int, _resolve_log_path, api_status
from src.term.serial_conn import list_ports

ai_bp = Blueprint("ai", __name__)


# ============================================================
# AI 专用 API
# ============================================================
@ai_bp.route("/api/ai/status")
def ai_status():
    """AI 获取所有串口状态概览。"""
    return api_status()

@ai_bp.route("/api/ai/buffer")
def ai_buffer():
    """AI 获取指定串口的缓冲（可指定行数）。"""
    port_id = request.args.get("port_id")
    n = _q_int("n", 200, lo=1)
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接"})
    items = p.get_buffer(n)
    # 给 AI 返回纯文本（去 ANSI/HTML），更省 token
    return jsonify({"ok": True, "port_id": port_id, "lines": [
        {"ts": it["ts"], "tag": it["tag"], "text": it["text"]} for it in items
    ]})

@ai_bp.route("/api/ai/recent")
def ai_recent():
    """AI 获取所有已连接串口最近的输出（各取最后 N 行）。"""
    n = _q_int("n", 50, lo=1)
    result = {}
    with _ports_lock:
        all_ports = list(_ports.items())
    for pid, p in all_ports:
        items = p.get_buffer(n)
        result[pid] = [{"ts": it["ts"], "tag": it["tag"], "text": it["text"]} for it in items]
    return jsonify({"ok": True, "ports": result})

@ai_bp.route("/api/ai/ports")
def ai_ports():
    """AI 获取可用串口列表。"""
    return jsonify({"ok": True, "ports": list_ports(), "connected": list(_ports.keys())})

@ai_bp.route("/api/ai/observe")
def ai_observe():
    """Claude Code 直连用：一次返回状态 + 各串口最近 N 行，减少往返。
    可选 ?n=50 控制每个串口取多少行。"""
    n = _q_int("n", 50, lo=1)
    with _ports_lock:
        all_ports = list(_ports.items())
    status = {}
    recent = {}
    for pid, p in all_ports:
        status[pid] = {
            "port": p.port, "baud": p.baud, "recording": p.recording,
            "buf_lines": len(p.buf), "cmd_history_count": len(p.cmd_history),
        }
        items = p.get_buffer(n)
        recent[pid] = [{"ts": it["ts"], "tag": it["tag"], "text": it["text"]} for it in items]
    with _open_logs_lock:
        open_logs = list(_open_logs)
    return jsonify({"ok": True, "connected": list(_ports.keys()),
                    "status": status, "recent": recent, "open_logs": open_logs})


@ai_bp.route("/api/ai/send", methods=["POST"])
def ai_send():
    """AI 向指定串口发送命令。"""
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    cmd = data.get("cmd", "")
    wait = float(data.get("wait", 1.5))  # 等待回显秒数
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接"})
    try:
        # 用 seq 游标取命令后的新输出，避免 len 差在并发下取错（别人命令/设备自报混入）
        with p.buf_lock:
            before_seq = p.buf[-1]["seq"] if p.buf else -1
        p.send_cmd(cmd, newline=True)
        # 等待设备回显
        time.sleep(wait)
        new_items = p.get_buffer_after(before_seq)
        return jsonify({"ok": True, "port_id": port_id, "sent": cmd,
                        "response": [{"ts": it["ts"], "tag": it["tag"], "text": it["text"]} for it in new_items]})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)})

@ai_bp.route("/api/ai/send_raw", methods=["POST"])
def ai_send_raw():
    """AI 发送原始字节。"""
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    byte_list = data.get("bytes", [])
    payload = bytes(int(b) & 0xFF for b in byte_list if isinstance(b, (int, float)))
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接"})
    try:
        if payload:
            p.send_raw(payload)
        return jsonify({"ok": True, "sent": len(payload)})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)})

@ai_bp.route("/api/ai/burst", methods=["POST"])
def ai_burst():
    """AI 数据连发：一次调用原子执行整条时间线（延时 + 命令/原始字节序列）。
    典型场景：内核下 reboot → 等 3s → uboot 倒计时窗口内多次连发 Ctrl-U（间隔 0.5~1s）。
    AI 自身思考/往返延迟掐不准 3s 窗口，须由后端在单次调用内精确编排。
    steps: [{delay: 秒(前置等待，默认0), cmd: "命令", 或 raw: [字节列表], wait: 发送后等回显秒数(默认0)}]"""
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    steps = data.get("steps") or []
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接"})
    if not steps:
        return jsonify({"ok": False, "err": "steps 为空"})
    # 总时长上限 120s：防 AI 传错参数把后端线程挂死（HTTP 超时会断但服务线程还在睡）
    total = sum(float(s.get("delay", 0)) + float(s.get("wait", 0)) for s in steps)
    if total > 120:
        return jsonify({"ok": False, "err": f"总时长 {total:.1f}s 超过 120s 上限"})
    results = []
    try:
        with p.buf_lock:
            before_seq = p.buf[-1]["seq"] if p.buf else -1
        for i, s in enumerate(steps):
            delay = float(s.get("delay", 0))
            if delay > 0:
                time.sleep(delay)
            label = ""
            if s.get("cmd"):
                p.send_cmd(s["cmd"], newline=True)
                label = "cmd: " + s["cmd"]
            elif s.get("raw"):
                payload = bytes(int(b) & 0xFF for b in s["raw"] if isinstance(b, (int, float)))
                if payload:
                    p.send_raw(payload)
                label = f"raw: {list(payload)}"
            else:
                label = "（空步骤，仅延时）"
            wait = float(s.get("wait", 0))
            if wait > 0:
                time.sleep(wait)
            with p.buf_lock:
                now_seq = p.buf[-1]["seq"] if p.buf else -1
            new_items = p.get_buffer_after(before_seq)
            before_seq = now_seq
            results.append({"step": i + 1, "action": label,
                            "response": [{"ts": it["ts"], "tag": it["tag"], "text": it["text"]} for it in new_items]})
        return jsonify({"ok": True, "port_id": port_id, "steps": results})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e), "steps": results})

@ai_bp.route("/api/ai/stream")
def ai_stream():
    """AI 订阅所有串口的实时流（跨串口全局 SSE）。"""
    q = Queue(maxsize=10000)
    with _ai_clients_lock:
        _ai_clients.append(q)
    def gen():
        try:
            # 建连握手帧用**普通 data 消息**（2026-11-27）：前端只挂
            # `EventSource.onmessage`，枚举名事件 `event: hello` 收不到。
            # 消费方用 `type=="hello"` 识别并丢弃。
            yield "data: %s\n\n" % json.dumps({"type": "hello"}, ensure_ascii=False)
            while True:
                try:
                    item = q.get(timeout=15)
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except Exception:
                    yield ": ping\n\n"
        finally:
            # 客户端断开时从 _ai_clients 移除队列，避免泄漏（与 stream() 同模式）
            with _ai_clients_lock:
                try:
                    _ai_clients.remove(q)
                except ValueError:
                    pass
    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

@ai_bp.route("/api/ai/open_file", methods=["POST"])
def ai_open_file():
    """让前端打开指定文件（--open-file 双击入口：已有实例收到新进程的打开请求）。
    {path}：绝对路径。广播 open_file 事件给前端 SSE，前端走 openFileSmart 智能分发。"""
    data = request.get_json(force=True, silent=True) or {}
    path = data.get("path", "")
    if not path or not os.path.isfile(path):
        return jsonify({"ok": False, "err": f"文件不存在：{path}"})
    _broadcast_to_ai({"kind": "ui_action", "action": "open_file", "path": os.path.abspath(path)})
    return jsonify({"ok": True, "path": os.path.abspath(path)})


@ai_bp.route("/api/ai/compare_files", methods=["POST"])
def ai_compare_files():
    """AI 让前端打开文件对比 tab（Monaco DiffEditor）。
    {a, b}：两份文件的绝对路径。广播 open_diff 事件给前端 SSE，
    前端 connectAiSSE 收到后 buildDiffViewerTab。路径先校验存在。"""
    data = request.get_json(force=True, silent=True) or {}
    a, b = data.get("a", ""), data.get("b", "")
    if not a or not b:
        return jsonify({"ok": False, "err": "需要两个文件路径 a/b"})
    # 路径校验：日志库内文件名解析成绝对路径（与 diff_logs 同款 _resolve）；
    # 外部绝对路径必须已存在。复用编辑器白名单太窄（对比任意文本都有意义），
    # 这里只挡目录/不存在。
    a_p = _resolve_log_path(a)
    if not a_p:
        return jsonify({"ok": False, "err": f"A 文件不存在：{a}"})
    b_p = _resolve_log_path(b)
    if not b_p:
        return jsonify({"ok": False, "err": f"B 文件不存在：{b}"})
    _broadcast_to_ai({"kind": "ui_action", "action": "open_diff", "a": a_p, "b": b_p})
    return jsonify({"ok": True, "a": os.path.basename(a_p), "b": os.path.basename(b_p)})


# ---- 前端上报已打开的日志（打开/关闭日志 tab 时同步） ----
@ai_bp.route("/api/ai/open_logs", methods=["GET", "POST", "DELETE"])
def ai_open_logs():
    """GET 查询当前已打开日志列表；POST 全量覆盖列表；DELETE 清空。
    前端打开/关闭日志 tab 时 POST 全量同步，让 MCP/AI 能感知用户当前在看哪个日志。"""
    global _open_logs
    if request.method == "GET":
        with _open_logs_lock:
            return jsonify({"ok": True, "logs": list(_open_logs)})
    if request.method == "DELETE":
        with _open_logs_lock:
            _open_logs.clear()  # 原地清空，避免重绑使 app_state 的绑定脱节
        return jsonify({"ok": True})
    # POST: 全量覆盖
    data = request.get_json(force=True, silent=True) or {}
    logs = data.get("logs")
    if not isinstance(logs, list):
        return jsonify({"ok": False, "err": "need logs list"}), 400
    # 规范化：只保留需要的字段
    clean = []
    for l in logs:
        if not isinstance(l, dict):
            continue
        name = str(l.get("name", "")).strip()
        path = str(l.get("path", "")).strip()
        if not name or not path:
            continue
        clean.append({
            "name": name,
            "path": path,
            "port_id": str(l.get("port_id", "")),
            "total": int(l.get("total", 0) or 0),
        })
    with _open_logs_lock:
        _open_logs[:] = clean  # 原地替换，避免重绑使 app_state 的绑定脱节
    return jsonify({"ok": True, "count": len(clean)})
