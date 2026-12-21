# -*- coding: utf-8 -*-
"""终端连接域的路由组（积木 2.0 批 3 从组装根 server.py 下沉回本域）。

- /api/ports、/api/connect（串口 / SSH / Telnet / 本地 shell）、connect/cancel、
  disconnect / reload_disconnect / reconnect、resize / send / send_raw、
  history / buffer / search、/api/logs、/api/clear_buffer、/api/stream（SSE）、
  /api/cmd_lib（命令库持久化，存取在 app_state）
- 连接取消令牌、每目标连接锁、SSH 断连截获、append_line 的 AI 全局流挂载点
  等模块级状态一并随迁。close_all_ports 的调用方是 main.py 的退出链。

本模块只有路由与其私有辅助，原文逐字搬运。蓝图不设 url_prefix，URL 与下沉前一致。
"""
import collections
import glob
import json
import os
import threading
import time

from flask import Blueprint, Response, jsonify, request

import src.app_state as _st
from src.app_state import (
    COMMON_BAUDS, _broadcast_to_ai, _load_cmd_lib, _save_cmd_lib,
    _ports, _ports_lock,
)
from src.term.ansi_utils import classify_line, strip_ansi
from src.term.base_conn import BaseConnection, _snapshot_all_clients, add_all_client, remove_all_client
from src.term.serial_conn import SerialPort, list_ports
from src.term.ssh_conn import SSHConnection, _get_paramiko

term_bp = Blueprint("term", __name__)


@term_bp.route("/api/ports")
def api_ports():
    return jsonify({"ports": list_ports(), "bauds": COMMON_BAUDS})

@term_bp.route("/api/connect", methods=["POST"])
def api_connect():
    data = request.get_json(force=True)
    kind = data.get("kind", "serial")
    if kind == "ssh":
        # SSH 连接
        host = (data.get("host") or "").strip()
        port = data.get("port") or 22
        username = (data.get("username") or "").strip()
        # 本次连接的取消令牌（前端生成，取消接口按它打标记）。
        # 老客户端不传 = 空串 = 永不取消。
        _ctok = (data.get("conn_token") or "").strip()
        password = data.get("password")
        key_path = (data.get("key_path") or "").strip() or None
        if not host or not username:
            return jsonify({"ok": False, "err": "need host and username"}), 400
        if not password and not key_path:
            # 允许空密码连接：部分设备（dropbear/嵌入设备）空密码可进入，
            # 或服务端虽要求密码但本次认证尝试即可被接受；若通道内还需密码，
            # 用户可在终端里交互输入。拒绝时走异常分类返回清晰报错。
            pass
        if _get_paramiko() is None:
            return jsonify({"ok": False, "err": "paramiko 未安装，无法 SSH 连接"}), 500
        _ssh_disc_patch()   # 装 disconnect 截获 patch（幂等）
        port_id = f"ssh:{host}:{port}"
        # 同事需求「ssh 我想双开，有的时候想看两个界面」：SSH 允许
        # 同主机多开——每个连接是独立 paramiko channel=独立 shell 界面；同目标
        # 已连接/连接中时自动追加实例序号（ssh:host:port#2/#3…），首连保持无
        # 后缀（向后兼容：旧记录/快捷重开的 port_id 不变）。串口不适用（物理
        # 口独占）。序号分配持 _ports_lock 防双开竞态；_connecting_locks 条目
        # 永不 pop，故用锁持有态（locked）判「连接中」而非键存在（避免关掉
        # 后序号跳涨）。
        with _ports_lock:
            _base, _n = port_id, 1
            def _ssh_busy(pid):
                if pid in _ports:
                    return True
                lk = _connecting_locks.get(pid)
                return bool(lk and lk.locked())
            while _ssh_busy(port_id):
                _n += 1
                port_id = f"{_base}#{_n}"
        # 占位防同目标重入；连接动作在锁外执行（10s 超时不再卡全局 API/其他快捷打开）
        if not _acquire_connecting(port_id):
            with _ports_lock:
                if port_id in _ports:
                    return jsonify({"ok": False, "err": f"{port_id} 已连接"}), 400
            return jsonify({"ok": False, "err": f"{port_id} 正在连接中，请稍候"}), 400
        try:
            p = None   # 预置：构造在 __init__ 内抛异常（DNS 解析失败等）时 p 未绑定，
                       # 下方 except 里裸 p.close() 会 NameError 被吞——半构造对象无人回收
            try:
                p = SSHConnection(host, port, username, password=password, key_path=key_path, port_id=port_id)
            except Exception as e:
                # start() 在构造内执行，_start_log 失败或后续步骤异常会留下
                # 半构造对象（已开 SSH 会话+读线程）——必须 close 兜底，否则幽灵会话泄漏
                if p is not None:
                    try: p.close()
                    except Exception: pass
                # 认证失败类异常：转成对用户可读的中文提示（paramiko 原始消息常为空/难懂）
                msg = str(e) or e.__class__.__name__
                try:
                    from paramiko.ssh_exception import (
                        AuthenticationException, SSHException,
                        BadHostKeyException, NoValidConnectionsError,
                    )
                    import socket
                    if isinstance(e, AuthenticationException):
                        # 用户实锤「实际是 Max connections 误报密码错」：
                        # paramiko 固定文案 "Authentication failed: transport shut
                        # down or saw EOF" = 服务端在认证阶段主动 disconnect
                        # （连接数达上限/主机拒绝等），并非密码错——真密码错的
                        # 文案没有该后缀。定性看文案，定量（服务端原始 reason）
                        # 从 paramiko 日志抓最近一条 Disconnect 行
                        if "transport shut down or saw EOF" in str(e):
                            _d = _ssh_last_disconnect()
                            if _d and "max connection" in _d.lower():
                                msg = ("设备拒绝连接：连接数已达上限（Max connections "
                                       "limit）——请关闭该设备的其他 SSH 会话后重试")
                            elif _d:
                                msg = f"设备在认证阶段主动断开连接：{_d}"
                            else:
                                msg = ("设备在认证阶段主动断开连接（常见原因：连接数"
                                       "达上限/主机拒绝该客户端）——并非用户名或密码错误")
                        else:
                            msg = "认证失败：用户名或密码/密钥错误。" + (f" {e}" if str(e) else " 请检查后重试。")
                    elif isinstance(e, BadHostKeyException):
                        msg = f"主机密钥校验失败：{e}"
                    elif isinstance(e, NoValidConnectionsError):
                        host_raw = getattr(e, "host", (host, int(port)))
                        msg = f"无法连接到 {host_raw[0]}:{host_raw[1]}（网络不通或端口未开放）"
                    elif isinstance(e, socket.timeout) or isinstance(e, TimeoutError) or "timed out" in msg.lower():
                        msg = f"连接 {host}:{port} 超时（网络不可达或端口被防火墙拦截）"
                    elif isinstance(e, socket.gaierror):
                        msg = f"无法解析主机 {host}：{e}"
                    elif isinstance(e, SSHException):
                        msg = f"SSH 协议错误：{e}"
                except Exception:
                    pass
                return jsonify({"ok": False, "err": msg}), 500
            # close 移出 _ports_lock（同串口分支）。
            # 取消检查与注册放在**同一个 _ports_lock 临界区**里：放锁外的话，
            # `_was_cancelled` 与 `_ports[pid]=p`
            # 之间有一个竞态窗口（审计实测复现：取消恰好落在窗口内时，
            # 前端已放弃的会话照样被 put 进 _ports，永久泄漏）。同锁内
            # 「检查→决定→落地」消除窗口。
            _dup = None
            _cancelled_now = False
            with _ports_lock:
                if _was_cancelled(_ctok):
                    _cancelled_now = True
                elif port_id in _ports:   # 极端并发：两次同目标连接都成功了，后到者关掉
                    _dup = p
                else:
                    _ports[port_id] = p
                    # 同锁登记 token→port_id。cancel 路由据此可以在
                    # 「本线程 finally 擦标记之前」直接把会话摘掉关闭。
                    _bind_token_port(_ctok, port_id)
            if _cancelled_now:
                try: p.close()
                except Exception: pass
                return jsonify({"ok": False, "err": "已取消"}), 499
            if _dup is not None:
                try: _dup.close()
                except Exception: pass
                return jsonify({"ok": False, "err": f"{port_id} 已连接"}), 400
        finally:
            # 无论成败/是否取消，本次令牌一律作废（只在成功时作废的话，
            # 命中取消时清理，导致「取消 + 连接失败」留下永久标记，
            # 下次同目标连接被 499 误杀（审计实测：连点两次都返回 499）。
            # 映射同刻解除——但取消方可能在 _cancelled_tokens 擦除后
            # 才走到 _token_ports 查询，所以它自己会再查一次 _ports。
            _clear_cancelled(_ctok)
            _unbind_token_port(_ctok)
            _drop_connecting(port_id)
        # SSH invoke_shell 自带 shell，不主动 send \r
        return jsonify({"ok": True, "port_id": port_id, "kind": "ssh",
                        "msg": f"已连接 {username}@{host}:{port}"})
    elif kind == "telnet":
        # Telnet 连接（裸 socket + IAC 协商，零依赖）
        host = (data.get("host") or "").strip()
        port = data.get("port") or 23
        if not host:
            return jsonify({"ok": False, "err": "need host"}), 400
        port_id = f"telnet:{host}:{port}"
        # 占位防同目标重入；连接动作在锁外执行（同 SSH，不卡全局 API）
        if not _acquire_connecting(port_id):
            with _ports_lock:
                if port_id in _ports:
                    return jsonify({"ok": False, "err": f"{port_id} 已连接"}), 400
            return jsonify({"ok": False, "err": f"{port_id} 正在连接中，请稍候"}), 400
        try:
            p = None   # 预置防 NameError（同 SSH 分支）
            try:
                from src.term.telnet_conn import TelnetConnection
                p = TelnetConnection(host, port, port_id=port_id)
            except Exception as e:
                if p is not None:
                    try: p.close()
                    except Exception: pass
                msg = str(e) or e.__class__.__name__
                import socket as _socket
                if isinstance(e, (_socket.timeout, TimeoutError)):
                    msg = f"连接 {host}:{port} 超时（网络不可达或端口未开放）"
                elif isinstance(e, _socket.gaierror):
                    msg = f"无法解析主机 {host}：{e}"
                elif isinstance(e, ConnectionRefusedError):
                    msg = f"{host}:{port} 拒绝连接（Telnet 服务未开启）"
                return jsonify({"ok": False, "err": msg}), 500
            with _ports_lock:
                if port_id in _ports:
                    try: p.close()
                    except Exception: pass
                    return jsonify({"ok": False, "err": f"{port_id} 已连接"}), 400
                _ports[port_id] = p
        finally:
            _drop_connecting(port_id)
        return jsonify({"ok": True, "port_id": port_id, "kind": "telnet",
                        "msg": f"已连接 {host}:{port}"})
    elif kind == "shell":
        # 本地终端（用户需求）：起来就是可敲命令的 shell 窗口。
        # 引擎见 src/term/shell_conn.py（ConPTY，与 ClaudeConnection 同源）。
        from src.term.shell_conn import ShellConnection, SHELLS, validate_cwd
        shell = (data.get("shell") or "cmd").strip().lower()
        # 白名单必须校验：shell 名直接进 argv[0]，任意值等于任意可执行注入
        if shell not in SHELLS:
            return jsonify({"ok": False,
                            "err": "不支持的 shell：%s" % shell}), 400
        cwd = (data.get("cwd") or "").strip()
        # 绝对路径 + 存在性，与 ShellConnection 共用同一判据（只查
        # isdir，相对路径会按 Flask 进程 cwd 解析——用户以为指定了目录）
        _cwd_err = validate_cwd(cwd)
        if _cwd_err:
            return jsonify({"ok": False, "err": _cwd_err}), 400
        # 多开：同一 shell 每次新建一个序号实例（与 claude:{n} 同构）
        with _ports_lock:
            n = 1
            while "shell:%s:%d" % (shell, n) in _ports:
                n += 1
            port_id = "shell:%s:%d" % (shell, n)
        # ConPTY spawn 在杀软实时扫描下可达秒级 → 构造移出 _ports_lock
        # （同 SSH/串口/claude 分支），占位锁防同目标重入
        if not _acquire_connecting(port_id):
            return jsonify({"ok": False, "err": "该终端正在打开中，请稍候"}), 400
        try:
            p = None
            try:
                p = ShellConnection(shell=shell, cwd=cwd or None, port_id=port_id)
            except ValueError as e:
                return jsonify({"ok": False, "err": str(e)}), 400
            except Exception as e:
                if p is not None:
                    try: p.close()
                    except Exception: pass
                return jsonify({"ok": False, "err": str(e) or e.__class__.__name__}), 500
            with _ports_lock:
                if port_id in _ports:      # 极端并发：后到者关掉自己
                    try: p.close()
                    except Exception: pass
                    return jsonify({"ok": False, "err": f"{port_id} 已连接"}), 400
                _ports[port_id] = p
        finally:
            _drop_connecting(port_id)
        return jsonify({"ok": True, "port_id": port_id, "kind": "shell",
                        "shell": shell, "cwd": p.cwd,
                        "msg": "已打开终端（%s）" % p.shell_name})
    # 这里原有 kind == "claude" 分支：起一个 ConPTY 跑真实 claude CLI 的终端连接
    # （ClaudeConnection，含 resume / agents TUI / 亮色主题注入）。用户令，
    # CLI 终端那种打开方式整个退役，分支一并去掉。harness 走的是 worker 的会话
    # 进程，不经 /api/connect；claude_conn 里它还依赖的查找可执行文件与信任工作区
    # 都还在。
    else:
        # 串口连接（默认）
        port = data.get("port")
        baud = data.get("baud")
        if not port or not baud:
            return jsonify({"ok": False, "err": "need port and baud"}), 400
        port_id = port
        # 占位防同目标重入；串口 open 也可能阻塞（拔线等待），同样移出全局锁
        if not _acquire_connecting(port_id):
            with _ports_lock:
                if port_id in _ports:
                    return jsonify({"ok": False, "err": f"{port} 已连接"}), 400
            return jsonify({"ok": False, "err": f"{port} 正在连接中，请稍候"}), 400
        try:
            p = None   # 预置防 NameError（同 SSH 分支）
            try:
                p = SerialPort(port, baud, port_id)
            except Exception as e:
                # 构造内 start() 已开串口句柄/读线程，异常必须 close 兜底，
                # 否则 COM 口被半构造对象占死，再连必 PermissionError
                if p is not None:
                    try: p.close()
                    except Exception: pass
                return jsonify({"ok": False, "err": str(e)}), 500
            # p.close() 关劣化 COM 口（devtools 追踪实锤 wait=109s）：
            # 可卡驱动级百秒——绝不能在 _ports_lock 内关（全局 API 全堵）。
            # 先锁内查重，命中则锁外关闭
            _dup = None
            with _ports_lock:
                if port_id in _ports:
                    _dup = p
                else:
                    _ports[port_id] = p
            if _dup is not None:
                try: _dup.close()
                except Exception: pass
                return jsonify({"ok": False, "err": f"{port} 已连接"}), 400
        finally:
            _drop_connecting(port_id)
        # 触发提示符
        try:
            p.send_raw(b"\r")
        except Exception:
            pass
        return jsonify({"ok": True, "port_id": port_id, "kind": "serial", "msg": f"已连接 {port}@{baud}"})

@term_bp.route("/api/connect/cancel", methods=["POST"])
def api_connect_cancel():
    """取消正在进行的连接（连接倒计时里的「取消」按钮）。

    前端 abort 只放弃等待，后端建连仍在跑（同步 Flask 视图感知不到断开）。
    这里按 **conn_token** 打取消标记；连接建好后自查，命中就立刻关闭——
    否则设备上会残留一条没人用的会话，占着 dropbear 的 Max connections。

    只认 token，**不**按 port_id 遍历关闭已建立的会话：那样会连用户正在
    用的旧实例（base / base#2 …）一起杀掉，双开场景下等于「取消新连接 =
    杀掉正在干活的终端」。已建立的会话由前端在拿到
    port_id 后自行决定要不要断，或用户点终端上的 ✕。
    """
    data = request.get_json(silent=True) or {}
    token = (data.get("conn_token") or "").strip()
    if not token:
        return jsonify({"ok": False, "err": "need conn_token"}), 400
    _mark_cancelled(token)
    # 迟到取消的兜底：cancel 只打标记、
    # 指望连接线程自查；但若取消恰好落在「锁内检查」之后、「finally 擦
    # 标记」之前，标记被写入又被连接线程自己擦掉，会话照常存活（设备上
    # 留一条没人用的会话）。这里按 token→port_id 映射直接摘掉并关闭，
    # 与连接线程谁先谁后都不影响结果：若它还没注册，映射为空，连接线程
    # 会在锁内看见标记并自杀。
    closed = []
    for pid in _token_ports(token):
        with _ports_lock:
            p = _ports.pop(pid, None)
        if p is not None:
            try: p.close()
            except Exception: pass
            closed.append(pid)
    return jsonify({"ok": True, "cancelled": token, "closed": closed})


@term_bp.route("/api/disconnect", methods=["POST"])
def api_disconnect():
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    with _ports_lock:
        p = _ports.pop(port_id, None)
    if p:
        p.close()
        return jsonify({"ok": True})
    return jsonify({"ok": False, "err": "未找到该串口"}), 404


@term_bp.route("/api/reload_disconnect", methods=["POST"])
def api_reload_disconnect():
    """整工具刷新前清场：页面卸载瞬间来不及发 disconnect，串口/SSH 句柄
    滞留后端进程占口（CDP 强刷实测 COM10 被自身后端占用）。前端在
    pagehide 用 sendBeacon 打到这里，全部连接即刻回收。

    调试能力常开（原先只对调试模式开放），
    日志窗的「强制刷新」按钮会真的重载页面，因此对本机请求一律放行
    （仍受全站 Origin/Host 校验保护）。"""
    close_all_ports()
    return jsonify({"ok": True})

@term_bp.route("/api/reconnect", methods=["POST"])
def api_reconnect():
    """断连 overlay 按 R：中断当前退避等待，立即触发一次重连。
    仅对 alive（未手动断开）的连接有效；重连在后台线程执行，
    本接口立即返回不阻塞（结果经 SSE connstate 事件推给前端）。"""
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "未找到该连接"}), 404
    if not getattr(p, "alive", False):
        return jsonify({"ok": False, "err": "连接已手动断开，请重新建立连接"}), 400
    triggered = p.reconnect_now() if hasattr(p, "reconnect_now") else False
    if triggered:
        return jsonify({"ok": True, "msg": "已触发重连"})
    return jsonify({"ok": False, "err": "该连接不支持重连"}), 400

@term_bp.route("/api/resize", methods=["POST"])
def api_resize():
    """PTY 尺寸同步（claude 终端 tab 的 xterm onResize → ConPTY setwinsize）。"""
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    cols = int(data.get("cols") or 0)
    rows = int(data.get("rows") or 0)
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "连接不存在"}), 404
    if not hasattr(p, "resize"):
        return jsonify({"ok": False, "err": "该连接不支持 resize"}), 400
    if cols <= 0 or rows <= 0:
        return jsonify({"ok": False, "err": "尺寸非法"}), 400
    try:
        p.resize(rows, cols)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500


@term_bp.route("/api/send", methods=["POST"])
def api_send():
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    cmd = data.get("cmd", "")
    newline = data.get("newline", True)
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接"}), 500
    try:
        p.send_cmd(cmd, newline)
        echo = cmd + ("\r" if newline else "")
        p.append_line(echo, local_echo=True)
        return jsonify({"ok": True, "sent": cmd})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500

@term_bp.route("/api/send_raw", methods=["POST"])
def api_send_raw():
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    byte_list = data.get("bytes", [])
    if not isinstance(byte_list, list):
        return jsonify({"ok": False, "err": "bytes must be list"}), 400
    payload = bytes(int(b) & 0xFF for b in byte_list if isinstance(b, (int, float)))
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接"}), 500
    try:
        if payload:
            p.send_raw(payload)
        return jsonify({"ok": True, "sent": len(payload)})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500

@term_bp.route("/api/break", methods=["POST"])
def api_break():
    """发 BREAK 信号（魔法键 / bootloader 中断）。

    物理串口 = TX 拉低的真 BREAK（pyserial send_break）；Telnet = IAC BRK。
    与 /api/send_raw 发 0x03 的 Ctrl-C 是两回事——很多设备只认这个真 BREAK。
    """
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接"}), 500
    try:
        p.send_break()
        return jsonify({"ok": True})
    except NotImplementedError as e:
        return jsonify({"ok": False, "err": str(e) or "该连接类型不支持 BREAK"}), 400
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500

@term_bp.route("/api/history")
def api_history():
    port_id = request.args.get("port_id")
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"history": []})
    return jsonify({"history": p.get_history()})


@term_bp.route("/api/buffer")
def api_buffer():
    port_id = request.args.get("port_id")
    n = _q_int("n", 500, lo=1)
    before_seq = request.args.get("before_seq")
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"lines": [], "has_more": False})
    if before_seq:
        try:
            bs = int(before_seq)
        except ValueError:
            bs = 0
        lines, has_more = p.get_buffer_before(bs, n)
        return jsonify({"lines": lines, "has_more": has_more})
    return jsonify({"lines": p.get_buffer(n), "has_more": len(p.buf) > n})

@term_bp.route("/api/search")
def api_search():
    """在指定串口的 buf 全量搜索关键字。"""
    port_id = request.args.get("port_id")
    q = request.args.get("q", "")
    limit = _q_int("limit", 200, lo=1)
    before_seq = request.args.get("before_seq")
    bs = int(before_seq) if before_seq else 0
    with _ports_lock:
        p = _ports.get(port_id)
    if not p:
        return jsonify({"ok": False, "err": "串口未连接", "total": 0, "lines": [], "has_more": False})
    res = p.search_lines(q, limit=limit, before_seq=bs)
    res["ok"] = True
    res["port_id"] = port_id
    # 命中行只回纯文本，省带宽
    res["lines"] = [{"seq": it["seq"], "ts": it["ts"], "tag": it["tag"], "text": it["text"]} for it in res["lines"]]
    return jsonify(res)

@term_bp.route("/api/logs")
def api_logs():
    """日志库文件列表。sort：time_desc（默认，最新在前）/ time_asc / name_asc / name_desc / size_desc。"""
    files = []
    if os.path.isdir(_st.LOG_DIR):
        for f in glob.glob(os.path.join(_st.LOG_DIR, "serial_*.log")):
            files.append({"name": os.path.basename(f), "size": os.path.getsize(f), "mtime": int(os.path.getmtime(f))})
    sort = (request.args.get("sort") or "time_desc").strip()
    if sort == "time_asc":    files.sort(key=lambda x: x["mtime"])
    elif sort == "name_asc":  files.sort(key=lambda x: x["name"])
    elif sort == "name_desc": files.sort(key=lambda x: x["name"], reverse=True)
    elif sort == "size_desc": files.sort(key=lambda x: x["size"], reverse=True)
    else:                     files.sort(key=lambda x: x["mtime"], reverse=True)  # time_desc 默认
    return jsonify({"logs": files, "dir": _st.LOG_DIR})

@term_bp.route("/api/clear_buffer", methods=["POST"])
def api_clear_buffer():
    data = request.get_json(force=True)
    port_id = data.get("port_id")
    with _ports_lock:
        p = _ports.get(port_id)
    if p:
        p.clear_buffer()
    return jsonify({"ok": True})

@term_bp.route("/api/stream")
def stream():
    """终端实时流（SSE）。带 port_id = 只推该连接；不带 = 全部连接的合并流
    （前端终端只开一条 EventSource，按 item.port 分发——每条连接各开一条会
    撞浏览器同源 HTTP/1.1 的 6 连接上限，4 个 SSH 就占满）。"""
    port_id = request.args.get("port_id")
    if port_id:
        with _ports_lock:
            p = _ports.get(port_id)
        if not p:
            return jsonify({"ok": False, "err": "串口未连接"}), 404
        q = p.add_client()

        def release():
            p.remove_client(q)
    else:
        q = add_all_client()

        def release():
            remove_all_client(q)

    released = []

    def release_once():
        # gen 的 finally 与 Response 关闭回调都可能走到这里：只注销一次
        if released:
            return
        released.append(1)
        release()

    def gen():
        try:
            # 建连握手帧用**普通 data 消息**：前端只挂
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
            # 客户端断开时回收队列，避免泄漏（gen 退出 = 连接关闭）
            release_once()
    resp = Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    # 响应在生成器启动前就被丢弃（WSGI 直接 close）时 finally 不会执行：
    # 关闭回调兜底注销队列，避免合并流订阅表里残留无消费者的队列
    try:
        resp.call_on_close(release_once)
    except Exception:
        pass
    return resp


def _q_int(key, default=0, lo=None, hi=None):
    """query 整数安全转换（裸 int() 对非数字参数抛 ValueError →
    Flask HTML 500）。非法值回落 default，再按 lo/hi 钳制。"""
    try:
        v = int(request.args.get(key, default))
    except (TypeError, ValueError):
        v = default
    if lo is not None: v = max(lo, v)
    if hi is not None: v = min(hi, v)
    return v

# ---- 命令库持久化（跨端口/重启保留） ----
@term_bp.route("/api/cmd_lib")
def cmd_lib_get():
    """读取命令库 [{name, cmd}]。"""
    return jsonify({"ok": True, "lib": _load_cmd_lib()})

@term_bp.route("/api/cmd_lib", methods=["POST"])
def cmd_lib_save():
    """保存整个命令库（前端全量覆盖）。body: {lib: [{name, cmd}]}

    这是**全量覆盖**语义，一个空的/残缺的 lib 就能把用户手写的命令库
    洗掉（用户实锤：库变成一条 `{"name":"a","cmd":"echo 1"}`，全盘无副本）。
    加两道护栏：
      1. 清空需显式确认——原库非空而提交为空，且没带 allow_empty，直接拒绝
      2. 数量骤降保护——原库 ≥5 条而新库不足一半，且没带 allow_shrink，拒绝
         （前端正常删一两条不受影响；要真删请带 allow_shrink）
    """
    data = request.get_json(force=True, silent=True) or {}
    lib = data.get("lib")
    if not isinstance(lib, list):
        return jsonify({"ok": False, "err": "need lib list"}), 400
    # 规范化：只保留 name/cmd 字段，cmd 必填
    clean = [{"name": str(c.get("name", "")).strip(), "cmd": str(c.get("cmd", "")).strip()}
             for c in lib if isinstance(c, dict) and str(c.get("cmd", "")).strip()]

    old = _load_cmd_lib() or []
    _allow_empty = bool(data.get("allow_empty"))
    if not _allow_empty and old and not clean:
        return jsonify({
            "ok": False,
            "err": "拒绝清空命令库（原有 %d 条）。如确需清空，请带 "
                   "allow_empty=true 重试。" % len(old)}), 409
    # allow_empty 已经明确表达了「我知道要清空」，骤降检查不再重复拦
    if (not _allow_empty and not data.get("allow_shrink")
            and len(old) >= 5 and len(clean) * 2 < len(old)):
        return jsonify({
            "ok": False,
            "err": "拒绝大幅删减命令库（原有 %d 条，提交后仅 %d 条）。"
                   "如确需删减，请带 allow_shrink=true 重试。"
                   % (len(old), len(clean))}), 409
    # 保存失败必须如实回给前端（无论成败都 ok:true 的话，用户的命令库
    # 改动会无声消失）。
    if not _save_cmd_lib(clean):
        return jsonify({"ok": False, "err": "命令库写入失败（磁盘/权限问题），"
                                           "本次改动未保存"}), 500
    return jsonify({"ok": True, "lib": clean})


# ---- 全局串口表（_ports/_ports_lock 来自 app_state，此处定义 close_all_ports）----
def close_all_ports():
    with _ports_lock:
        for p in list(_ports.values()):
            p.close()
        _ports.clear()

# ---- 每目标连接锁：防同一目标并发 connect 重入（如 SSH 10s 超时期间连点两次快捷打开）。
# 绝不能用 _ports_lock 顶替——_ports_lock 保护 _ports 表的瞬时读写（/api/status、
# disconnect 等都抢它），若在临界区内做阻塞连接，全局所有 API 排队等 SSH 超时，
# 表现为「点其他快捷打开整个 UI 卡死」（铁律①流畅性事故）。
_connecting_locks = {}          # port_id -> Lock（连接期间占位）
_connecting_locks_guard = threading.Lock()
# 连接中取消。
# 按 port_id 打裸标记实测出三个 P0/P1 缺陷：
#   ① 标记只在成功路径清除，任何「取消 + 连接失败」都会留下永久标记，
#      下一次同目标连接被 499 误杀（用户明明没取消）；
#   ② cancel 路由遍历 _ports 关闭同前缀会话，双开时会把用户正在用的
#      旧终端一起杀掉；
#   ③ _was_cancelled 检查在 _ports_lock 之外，与 put 之间有竞态窗口，
#      取消发生在窗口内时新会话照样泄漏。
# 改为**逐次令牌**：前端每次连接生成一个 conn_token，取消只针对该 token；
# 连接结束（无论成败/是否取消）在 finally 里无条件清除本次 token。
# 这样天然没有「旧标记杀新连接」「误杀其它实例」的可能。
_cancelled_tokens = set()
# token → 已注册的 port_id。仍有「迟到取消被自己擦掉」的窗口：取消恰好落在
# 「锁内检查标记（未命中）→ 注册 _ports[pid]=p」之后、finally 的
# _clear_cancelled 之前时，标记被写入又被连接线程无条件擦除，会话照常
# 存活，前端早已 abort——设备上留一条没人用的会话占着 dropbear 名额
# 修法：注册会话时同锁登记 token→port_id；cancel 路由打标记后再按映射
# 直接把已注册的会话摘掉并关闭。这样即使标记随后被擦，连接已经没了。
_cancel_guard = threading.Lock()
_conn_token_ports = {}      # token -> port_id（仅连接成功注册期间存在）


def _mark_cancelled(token):
    if not token:
        return
    with _cancel_guard:
        _cancelled_tokens.add(token)


def _was_cancelled(token):
    if not token:
        return False
    with _cancel_guard:
        return token in _cancelled_tokens


def _clear_cancelled(token):
    if not token:
        return
    with _cancel_guard:
        _cancelled_tokens.discard(token)


def _bind_token_port(token, port_id):
    if token:
        with _cancel_guard:
            _conn_token_ports[token] = port_id


def _unbind_token_port(token):
    if token:
        with _cancel_guard:
            _conn_token_ports.pop(token, None)


def _token_ports(token):
    if not token:
        return []
    with _cancel_guard:
        pid = _conn_token_ports.get(token)
    return [pid] if pid else []

def _acquire_connecting(port_id):
    """登记连接占位。返回 False 表示同目标已在连接中（或已连接表已有）。"""
    with _connecting_locks_guard:
        lock = _connecting_locks.setdefault(port_id, threading.Lock())
    if not lock.acquire(blocking=False):
        return False
    with _ports_lock:
        if port_id in _ports:   # 已连接：释放占位让调用方走「已连接」路径
            lock.release()
            return False
    return True   # 调用方连接结束后必须 _drop_connecting(port_id)

def _drop_connecting(port_id):
    """连接结束（无论成败）释放占位锁。
    注册表条目永不 pop：锁对象按 port_id 复用——若此处 pop，另一线程
    setdefault 拿到的可能是「即将被 pop 的旧锁」，pop 后第三个线程建新锁，
    同一 port 两路并发 connect（锁失效竞态）。数量以连接目标为界，常驻无害。"""
    with _connecting_locks_guard:
        lock = _connecting_locks.get(port_id)
    if lock is not None:
        try: lock.release()
        except Exception: pass

# hook 到 BaseConnection.append_line：AI 全局流挂载点（猴子补丁，import 各连接类后执行）
# 挂基类而非 SerialPort——SSHConnection 继承基类方法，挂串口类会让 SSH 输出永远不进 /api/ai/stream
_orig_append = BaseConnection.append_line
def _patched_append(self, raw_line, local_echo=False):
    # **先执行原逻辑**（写日志文件/缓冲、行数统计——日志落盘与搜索全依赖它）。
    # （这里原有 claude 连接的 TUI 碎片行过滤 `_claude_sense_ok`：kind='claude' 的
    #   连接已随 CLI 终端退役整体删除，该分支永远不执行，函数一并清掉——
    #   删它时误删过下面这行 _orig_append 调用，
    #   全量测试 test_log_flush 四个用例当场变红——删除死代码别连带原逻辑。）
    _orig_append(self, raw_line, local_echo)
    ts_ms = int(time.time() * 1000)
    clean = strip_ansi(raw_line)
    _broadcast_to_ai({"ts": ts_ms, "text": clean, "port": self.port_id, "tag": classify_line(clean)})
BaseConnection.append_line = _patched_append

# paramiko 服务端 disconnect 抓手——Transport 收到 MSG_DISCONNECT
# 时只写日志不存异常对象（且 paramiko.transport 日志级别默认 INFO 不外达），
# 认证异常分类需要它还原服务端真实拒绝原因（Max connections limit 等）。
# monkeypatch _parse_disconnect 截获 (code, desc) 存模块级 deque（最近 8 条，
# 带时间戳），分类时取 3s 内最新——并发连接误配窗口极小且同类错误指向一致
_SSH_DISC_RECENT = collections.deque(maxlen=8)
_SSH_DISC_PATCHED = False
def _ssh_disc_patch():
    global _SSH_DISC_PATCHED
    if _SSH_DISC_PATCHED:
        return
    try:
        from paramiko.transport import Transport
        _orig = Transport._parse_disconnect
        def _patched(self, m):
            try:
                code = m.get_int()
                desc = m.get_text()
                _SSH_DISC_RECENT.append((time.time(), int(code), str(desc)))
            except Exception:
                pass
            return _orig(self, m)
        Transport._parse_disconnect = _patched
        _SSH_DISC_PATCHED = True
    except Exception:
        pass


def _ssh_last_disconnect(max_age=3.0):
    now = time.time()
    best = None
    for ts, code, desc in _SSH_DISC_RECENT:
        if now - ts <= max_age:
            best = "Disconnect (code %d): %s" % (code, desc)   # deque 时间序，取最新
    return best

@term_bp.route("/api/status")
def api_status():
    with _ports_lock:
        info = {}
        for pid, p in _ports.items():
            info[pid] = {
                "port": p.port, "baud": p.baud, "recording": p.recording,
                "log_path": p.log_path, "buf_lines": len(p.buf),
                # 终端前端走全局合并流（_all_clients 里的每条都收全部端口的帧），
                # per-port 订阅只剩外部调用方——只报 len(p.clients) 会恒为 0
                "clients": len(p.clients) + len(_snapshot_all_clients()),
                "cmd_history_count": len(p.cmd_history),
                "kind": getattr(p, "kind", "serial"),
                "host": getattr(p, "host", None), "username": getattr(p, "username", None),
            }
    # 旧窗体形态的密码库管理面已删除——密码存储/填充在
    # Electron 主进程（safeStorage），后端不再下发 pw_token。字段保留空串
    # 仅为旧页面缓存兼容（旧分支会得到空 token → 密码路由 403，不影响主 UI）。
    return jsonify({"ports": info, "log_dir": _st.LOG_DIR, "pw_token": ""})


def _resolve_log_path(name_or_path):
    """解析日志路径：支持 LOG_DIR 内文件名，也支持外部绝对路径。
    防路径穿越：LOG_DIR 内文件名不允许含 .. 逃逸。
    （积木 2.0 批 3 起串口日志归本域；日志查看族在 eventlog 域，经能力表取本函数。）"""
    if os.path.isabs(name_or_path) and os.path.isfile(name_or_path):
        return name_or_path
    # 防穿越：规范化后必须在 LOG_DIR 内
    p = os.path.normpath(os.path.join(_st.LOG_DIR, name_or_path))
    if not os.path.realpath(p).startswith(os.path.realpath(_st.LOG_DIR) + os.sep) and os.path.realpath(p) != os.path.realpath(_st.LOG_DIR):
        return None
    if os.path.isfile(p):
        return p
    return None
