# -*- coding: utf-8 -*-
"""终端连接域的路由组（积木 2.0 批 3 从组装根 server.py 下沉回本域）。

- /api/ports、/api/connect（串口 / SSH / Telnet / 本地 shell；立即回「连接中」，建连在
  后台线程里跑）、connect/result（查建连结果）、connect/cancel、
  disconnect / reload_disconnect / reconnect、resize / send / send_raw、
  history / buffer / search、/api/logs、/api/clear_buffer、/api/stream（SSE）、
  /api/cmd_lib（命令库持久化，存取在 app_state）
- 连接取消令牌、每目标连接锁、建连任务表（后台建连线程 + 结果）、SSH 断连截获、
  append_line 的 AI 全局流挂载点等模块级状态一并随迁。close_all_ports 的调用方是
  main.py 的退出链。

本模块只有路由与其私有辅助，原文逐字搬运。蓝图不设 url_prefix，URL 与下沉前一致。
"""
import collections
import glob
import json
import os
import threading
import time
import uuid

from flask import Blueprint, Response, jsonify, request

import src.app_state as _st
from src.app_state import (
    COMMON_BAUDS, _broadcast_to_ai, _load_cmd_lib, _save_cmd_lib,
    _ports, _ports_lock,
)
from src.term.ansi_utils import classify_line, strip_ansi
from src.term.base_conn import (
    BaseConnection, _snapshot_all_clients, add_all_client, push_conn_state, remove_all_client,
)
from src.term.serial_conn import SerialPort, list_ports
from src.term.ssh_conn import SSHConnection, _get_paramiko

term_bp = Blueprint("term", __name__)


@term_bp.route("/api/ports")
def api_ports():
    return jsonify({"ports": list_ports(), "bauds": COMMON_BAUDS})

@term_bp.route("/api/connect", methods=["POST"])
def api_connect():
    """发起一次连接，立即回「连接中」；建连在后台线程里跑，结果经合并流推给前端
    （用户拍板「ssh等不能有上限，不能让我链接阻塞」）。

    同步等建连的写法会把这条 HTTP 连接占满整个握手期：浏览器对同一来源只给 6 条，额度里
    已有 AI 流 1 条 + harness 流 1～2 条 + 终端合并流 1 条——同一时刻 3 个以上慢速 SSH
    建连，后面的 /api/connect 在浏览器里排队，请求根本没发出去，前端的倒计时却照走。
    现在接口只做参数校验、定端口 ID 与连接代次、占位，毫秒级返回。等结果的两类调用方各走
    各的：前端听合并流上的状态帧（没赶上帧就查 /api/connect/result），MCP 工具轮询它。

    建连线程一次建连一个、建完即退，不设上限。取消照旧按逐次令牌（见 api_connect_cancel）。"""
    data = request.get_json(force=True)
    kind = data.get("kind", "serial")
    make = {"ssh": _connect_job_ssh, "telnet": _connect_job_telnet,
            "shell": _connect_job_shell}.get(kind, _connect_job_serial)
    job, refused = make(data)
    if refused is not None:
        return refused
    try:
        _connect_spawn(job)
    except Exception:
        # 线程没起来：占位与建连表里的这一条都不能留，否则这个目标从此永远报「正在连接中」
        _drop_connecting(job.port_id)
        _connect_forget(job)
        raise
    body = {"ok": True, "pending": True, "kind": job.kind, "port_id": job.port_id,
            "gen": job.gen, "msg": "连接中"}
    body.update(job.pending_fields)
    return jsonify(body)


# 这里原有 kind == "claude" 分支：起一个 ConPTY 跑真实 claude CLI 的终端连接
# （ClaudeConnection，含 resume / agents TUI / 亮色主题注入）。用户令，
# CLI 终端那种打开方式整个退役，分支一并去掉。harness 走的是 worker 的会话
# 进程，不经 /api/connect；claude_conn 里它还依赖的查找可执行文件与信任工作区
# 都还在。


def _connect_job_serial(data):
    """串口连接（默认分支）。"""
    port = data.get("port")
    baud = data.get("baud")
    if not port or not baud:
        return None, (jsonify({"ok": False, "err": "need port and baud"}), 400)
    refused = _connect_refused(port)
    if refused is not None:
        return None, refused
    job = _ConnectJob(
        "serial", port, _conn_token(data),
        build=lambda gen: SerialPort(port, baud, port_id=port, gen=gen),
        classify=lambda e: str(e),
        ok_body=lambda p: {"kind": "serial", "msg": f"已连接 {port}@{baud}"},
    )
    return job, None


def _connect_job_ssh(data):
    """SSH 连接：校验参数、定端口 ID、占位，给出建连任务。"""
    host = (data.get("host") or "").strip()
    port = data.get("port") or 22
    username = (data.get("username") or "").strip()
    password = data.get("password")
    key_path = (data.get("key_path") or "").strip() or None
    if not host or not username:
        return None, (jsonify({"ok": False, "err": "need host and username"}), 400)
    # 允许空密码连接：部分设备（dropbear/嵌入设备）空密码可进入，
    # 或服务端虽要求密码但本次认证尝试即可被接受；若通道内还需密码，
    # 用户可在终端里交互输入。拒绝时走异常分类返回清晰报错。
    if _get_paramiko() is None:
        return None, (jsonify({"ok": False, "err": "paramiko 未安装，无法 SSH 连接"}), 500)
    _ssh_disc_patch()   # 装 disconnect 截获 patch（幂等）
    port_id = _next_instance_id(f"ssh:{host}:{port}")
    refused = _connect_refused(port_id)
    if refused is not None:
        return None, refused
    job = _ConnectJob(
        "ssh", port_id, _conn_token(data),
        build=lambda gen: SSHConnection(host, port, username, password=password,
                                        key_path=key_path, port_id=port_id, gen=gen),
        classify=lambda e: _ssh_error_text(e, host, port),
        ok_body=lambda p: {"kind": "ssh", "msg": f"已连接 {username}@{host}:{port}"},
    )
    return job, None


def _connect_job_telnet(data):
    """Telnet 连接（裸 socket + IAC 协商，零依赖）。"""
    from src.term.telnet_conn import TelnetConnection
    host = (data.get("host") or "").strip()
    port = data.get("port") or 23
    if not host:
        return None, (jsonify({"ok": False, "err": "need host"}), 400)
    port_id = f"telnet:{host}:{port}"
    refused = _connect_refused(port_id)
    if refused is not None:
        return None, refused
    job = _ConnectJob(
        "telnet", port_id, _conn_token(data),
        build=lambda gen: TelnetConnection(host, port, port_id=port_id, gen=gen),
        classify=_telnet_error_text(host, port),
        ok_body=lambda p: {"kind": "telnet", "msg": f"已连接 {host}:{port}"},
    )
    return job, None


# 本地终端（用户需求）：起来就是可敲命令的 shell 窗口。
# 引擎见 src/term/shell_conn.py（ConPTY，与 ClaudeConnection 同源）。
def _connect_job_shell(data):
    """本地终端：校验参数、定序号、占位，给出建连任务。"""
    from src.term.shell_conn import ShellConnection, SHELLS, validate_cwd, resolve_cwd
    shell = (data.get("shell") or "cmd").strip().lower()
    cwd = (data.get("cwd") or "").strip()
    # 白名单必须校验：shell 名直接进 argv[0]，任意值等于任意可执行注入
    if shell not in SHELLS:
        return None, (jsonify({"ok": False, "err": "不支持的 shell：%s" % shell}), 400)
    # 绝对路径 + 存在性，与 ShellConnection 共用同一判据（只查
    # isdir，相对路径会按 Flask 进程 cwd 解析——用户以为指定了目录）
    cwd_err = validate_cwd(cwd)
    if cwd_err:
        return None, (jsonify({"ok": False, "err": cwd_err}), 400)
    # 多开：每次新建一个序号实例（与 claude:{n} 同构）。占着位的序号也跳过：同时点开
    # 两个终端各自成号，而不是后到的那个报「正在打开中」
    port_id = _next_instance_id("shell:%s" % shell, numbered=True)
    refused = _connect_refused(port_id)
    if refused is not None:
        return None, (jsonify({"ok": False, "err": "该终端正在打开中，请稍候"}), 400)
    job = _ConnectJob(
        "shell", port_id, _conn_token(data),
        build=lambda gen: ShellConnection(shell=shell, cwd=cwd or None, port_id=port_id, gen=gen),
        # ValueError 是 ShellConnection 对工作目录的二次校验（与上面同一判据），按参数错回
        classify=lambda e: str(e) if isinstance(e, ValueError) else (str(e) or e.__class__.__name__),
        ok_body=lambda p: {"kind": "shell", "shell": shell, "cwd": p.cwd,
                           "msg": "已打开终端（%s）" % p.shell_name},
        pending_fields={"cwd": resolve_cwd(cwd)},   # 留空时解析成的主目录：侧栏副行就要显示它
    )
    return job, None


def _conn_token(data):
    """本次连接的取消令牌（前端生成，取消接口按它打标记）。老客户端不传 = 空串 = 永不取消。"""
    return (data.get("conn_token") or "").strip()


def _next_instance_id(base, numbered=False):
    """给这次建连定端口 ID，调用结束后这个 ID 上没有连接、也没有建连占着位。

    SSH 同主机多开：每个连接是独立 paramiko channel = 独立 shell 界面；同目标已连接 / 连接中时
    自动追加实例序号（ssh:host:port#2/#3…），首连保持无后缀（旧记录、快捷重开的 port_id 不变）。
    串口不适用（物理口独占）。（同事需求「ssh 我想双开，有的时候想看两个界面」）
    numbered=True 是本地终端的形态（shell:cmd:1 / :2…），从 1 起号、首连就带号。

    序号分配持 _ports_lock 防双开竞态；_connecting_locks 条目永不 pop，所以「连接中」看锁的
    持有态（locked）而不是键在不在——否则关掉重开后序号会跳涨。"""
    with _ports_lock:
        n = 0
        while True:
            n += 1
            pid = f"{base}:{n}" if numbered else (base if n == 1 else f"{base}#{n}")
            if not _target_busy(pid):
                return pid


def _target_busy(port_id):
    """这个端口 ID 上已有连接，或有一次建连正占着位。调用方持 _ports_lock。"""
    if port_id in _ports:
        return True
    lk = _connecting_locks.get(port_id)
    return bool(lk and lk.locked())


def _connect_refused(port_id):
    """占位防同目标重入（串口 open 也可能阻塞——拔线等待——所以和 SSH 一样在全局锁之外建连）。
    占到了返回 None，调用方保证建连结束后 _drop_connecting；没占到返回拒绝响应：
    已连接，或正在连接中。"""
    if _acquire_connecting(port_id):
        return None
    with _ports_lock:
        if port_id in _ports:
            return jsonify({"ok": False, "err": f"{port_id} 已连接"}), 400
    return jsonify({"ok": False, "err": f"{port_id} 正在连接中，请稍候"}), 400


def _telnet_error_text(host, port):
    """Telnet 建连失败的异常 -> 给用户看的原因。"""
    import socket
    def classify(e):
        if isinstance(e, (socket.timeout, TimeoutError)):
            return f"连接 {host}:{port} 超时（网络不可达或端口未开放）"
        if isinstance(e, socket.gaierror):
            return f"无法解析主机 {host}：{e}"
        if isinstance(e, ConnectionRefusedError):
            return f"{host}:{port} 拒绝连接（Telnet 服务未开启）"
        return str(e) or e.__class__.__name__
    return classify


def _ssh_error_text(e, host, port):
    """SSH 建连失败的异常 -> 给用户看的原因。认证失败类异常转成中文提示
    （paramiko 原始消息常为空 / 难懂）；认不出的原样回。"""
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
    return msg


# ---- 建连：后台线程 + 结果表 ---------------------------------------------------------
# 一次建连尝试的记录。建连在线程里跑、接口不等；结果有三个去处：合并流上的状态帧（前端）、
# /api/connect/result（没赶上帧的查询方：MCP 工具等结果，前端丢了帧之后补查）、取消路由
# （按令牌找到它）。连接代次在这里定、传给连接对象——接口响应、状态帧、查询结果、这条连接
# 以后发的每一帧，用的都是同一个值。
_CONNECT_JOBS_MAX = 512          # 已结束的最多留这么多条：建连次数不设上限，这张表不能跟着涨
_CONNECT_RESULT_TTL = 600.0      # 秒：已结束的结果至少留这么久，给没赶上状态帧的查询方
_connect_jobs = {}               # 连接代次 -> _ConnectJob
_connect_by_token = {}           # 令牌 -> 连接代次：取消路由按令牌找还在建的那一次
_connect_jobs_lock = threading.Lock()
_clear_epoch = 0                 # 整页清场过的次数：清场那一刻还没登记进建连表的请求，登记时据此认出「清场已经过了」


class _ConnectJob:
    def __init__(self, kind, port_id, token, build, classify, ok_body, pending_fields=None):
        self.kind = kind
        self.port_id = port_id
        self.gen = uuid.uuid4().hex
        self.token = token
        self.build = build          # 连接代次 -> 连接对象；阻塞，只在建连线程里跑
        self.classify = classify    # 异常 -> 给用户看的原因
        self.ok_body = ok_body      # 连接对象 -> 成功响应里端口 ID 与代次之外的字段
        self.pending_fields = pending_fields or {}   # 「连接中」的响应里就能给的字段
        self.state = "pending"      # pending / up / failed
        self.result = None          # 终态响应体
        self.cancelled = False      # 整页清场时对还在建的这一次打的标记（不看有没有令牌）
        self.epoch = _clear_epoch   # 这次请求开始处理时的清场次数：登记时已经不是它，说明中间清过场
        self.finished_at = 0.0
        self.done = threading.Event()


def _connect_spawn(job):
    """登记并起建连线程。一次建连一个线程，建完即退——不用线程池：池子多大，同时建连的
    上限就是多大（用户拍板「ssh等不能有上限」）。"""
    with _connect_jobs_lock:
        # 整页清场扫的是建连表的快照：这次请求进了处理、还没登记的那一小段里清过场的话，扫不到它。
        # 登记时认出来、按被清场作废办（与清场扫到的是同一个标记），建好了也不留
        if job.epoch != _clear_epoch:
            job.cancelled = True
        _connect_jobs[job.gen] = job
        if job.token:
            _connect_by_token[job.token] = job.gen
        _connect_jobs_prune()
    threading.Thread(target=_connect_run, args=(job,), daemon=True,
                     name="connect:%s" % job.port_id).start()


def _connect_forget(job):
    with _connect_jobs_lock:
        _connect_forget_locked(job)


def _connect_forget_locked(job):
    """_connect_forget 的锁内版。调用方持 _connect_jobs_lock。"""
    _connect_jobs.pop(job.gen, None)
    if _connect_by_token.get(job.token) == job.gen:
        del _connect_by_token[job.token]


def _connect_jobs_prune():
    """已结束的结果过了保留期就清，清完还超上限就丢最早结束的。调用方持 _connect_jobs_lock。"""
    now = time.time()
    for j in list(_connect_jobs.values()):
        # 结束时刻还是 0 的不算过期：年龄无从算起（_connect_settle 先写时刻再翻状态，这里只是兜底）
        if (j.state != "pending" and j.finished_at
                and now - j.finished_at > _CONNECT_RESULT_TTL):
            _connect_forget_locked(j)
    ended = sorted((j for j in _connect_jobs.values() if j.state != "pending"),
                   key=lambda j: j.finished_at)
    for j in ended[:max(0, len(ended) - _CONNECT_JOBS_MAX)]:
        _connect_forget_locked(j)


def _connect_run(job):
    """建连线程的主体：构造连接（四种连接都在构造函数里完成握手并起读线程），成败都落结果。
    这条线程没有调用方能接住异常：任何一步炸了都要落一个终态，否则等结果的一方只能等到超时。"""
    p = None   # 预置：构造在 __init__ 内抛异常（DNS 解析失败等）时 p 未绑定，兜底的 close 不许 NameError
    try:
        try:
            p = job.build(job.gen)
        except Exception as e:
            # start() 在构造内执行，_start_log 失败或后续步骤异常会留下半构造对象
            # （已开 SSH 会话 + 读线程）——能拿到就 close 兜底，否则幽灵会话泄漏
            _close_quietly(p)
            _connect_settle(job, "failed", {"ok": False, "err": _connect_reason(job, e)})
            return
        try:
            _connect_register(job, p)
        except Exception as e:
            # 连接建成了、结果却没落下来（读连接对象的字段时炸了）：这条连接没人认领，收回去
            _connect_discard(job, p)
            _connect_settle(job, "failed", {"ok": False, "err": "连接已建成但结果没能交付：%s" % e})
    finally:
        _connect_wind_up(job)


def _connect_wind_up(job):
    """这次建连的收尾，成败都要走：作废令牌、解除映射、释放占位。

    收尾不能放进 _connect_register：握手失败、DNS 解析失败这些失败路径根本不经过它。
    占位不释放，输错一次密码之后这个目标就一直报「正在连接中」；留下的取消标记还会
    误杀下一次同目标连接。"""
    _clear_cancelled(job.token)
    _unbind_token_port(job.token)
    _drop_connecting(job.port_id)


def _connect_reason(job, e):
    """这次失败给用户看的原因；原因分类自己炸了就回异常原文。"""
    try:
        return str(job.classify(e) or e)
    except Exception:
        return str(e) or e.__class__.__name__


def _connect_discard(job, p):
    """把一条建成了却没人认领的连接收回去：已经进了连接表的先摘掉。"""
    with _ports_lock:
        if _ports.get(job.port_id) is p:
            del _ports[job.port_id]
    _close_quietly(p)


def _connect_register(job, p):
    """建好了：先在同一个 _ports_lock 临界区里定「取消 / 重复 / 注册」，再落结果。

    取消检查与注册必须在同一把锁里：放锁外的话，_was_cancelled 与 _ports[pid] = p 之间有一个
    竞态窗口（取消恰好落在窗口内时，前端已放弃的会话照样被放进 _ports，永久泄漏）。
    同锁登记 token -> port_id：cancel 路由据此可以在「本线程 finally 擦标记之前」直接把会话
    摘掉关闭。收尾（作废令牌、解除映射、释放占位）在调用方 _connect_run 的 finally 里，
    成败都要走。"""
    verdict = None
    with _ports_lock:
        if job.cancelled or _was_cancelled(job.token):
            verdict = "cancelled"
        elif job.port_id in _ports:   # 极端并发：两次同目标连接都成功了，后到者关掉
            verdict = "dup"
        else:
            _ports[job.port_id] = p
            _bind_token_port(job.token, job.port_id)
    if verdict == "cancelled":
        _close_quietly(p)
        _connect_settle(job, "failed", {"ok": False, "err": "已取消"})
        return
    if verdict == "dup":
        _close_quietly(p)
        _connect_settle(job, "failed", {"ok": False, "err": f"{job.port_id} 已连接"})
        return
    if job.kind == "serial":
        # 触发提示符
        try:
            p.send_raw(b"\r")
        except Exception:
            pass
    _connect_settle(job, "up", _connected(p, job.port_id, **job.ok_body(p)))


def _connect_settle(job, state, body):
    """落结果：先记进建连表（查询接口与取消路由读它），再把状态帧投给合并流的订阅者——
    前端收到帧就来查时，记录一定已经在。state 是 up 或 failed；失败的原因在 body["err"]。
    三项都在锁内写，且结束时刻先于状态：回收按「状态不是 pending、结束时刻已过保留期」判过期，
    状态先翻、时刻后写的话，两行之间有人回收会把这条刚结束的结果当成过期项删掉——查询方拿到
    404，把建好的终端当失败收掉，后端那条连接却留着没人管。"""
    with _connect_jobs_lock:
        job.result = body      # 先落结果再翻状态：查询接口按状态决定带不带 result
        job.finished_at = time.time()
        job.state = state
        _connect_jobs_prune()
    job.done.set()
    push_conn_state(job.port_id, job.gen, state, body.get("msg") or body.get("err") or "")


def _close_quietly(p):
    """关一条连接，不让关的过程里的异常打断调用方（关劣化 COM 口可卡驱动级百秒，调用方别持锁）。"""
    if p is None:
        return
    try:
        p.close()
    except Exception:
        pass


def _connected(p, port_id, **fields):
    """建连成功的响应体。port_id 与连接代次一起回：前端拿代次认「这一帧是不是这条连接的」
    ——端口 ID 会被同目标的下一次连接复用，见 base_conn.BaseConnection.gen。"""
    body = {"ok": True, "port_id": port_id, "gen": getattr(p, "gen", None)}
    body.update(fields)
    return body


def _connect_job_by_token(token):
    """令牌对应的那次建连；没有返回 None。"""
    with _connect_jobs_lock:
        return _connect_jobs.get(_connect_by_token.get(token, ""))


@term_bp.route("/api/connect/result")
def api_connect_result():
    """查一次建连的结果。state 是 pending（还在建）或终态 up / failed；终态带 result
    （就是当初同步等建连时会回的那个响应体）。

    给等不到状态帧的调用方用：MCP 工具要等结果，前端合并流断线期间丢了的帧靠它补。
    按端口 ID + 连接代次取——端口 ID 会被下一次建连复用，代次不会。"""
    port_id = request.args.get("port_id")
    gen = request.args.get("gen")
    if not port_id or not gen:
        return jsonify({"ok": False, "err": "need port_id and gen"}), 400
    with _connect_jobs_lock:
        job = _connect_jobs.get(gen)
    if job is None or job.port_id != port_id:
        return jsonify({"ok": False, "err": "没有这次建连的记录（后端可能已重启过）"}), 404
    body = {"ok": True, "port_id": job.port_id, "gen": job.gen, "state": job.state}
    if job.state != "pending":
        body["result"] = job.result
    return jsonify(body)


@term_bp.route("/api/connect/cancel", methods=["POST"])
def api_connect_cancel():
    """取消一次还没出结果的建连（终端遮罩 / 通知条上的「取消」，或倒计时到点）。

    按 **conn_token** 打取消标记；建连线程建好后自查，命中就立刻关闭——
    否则设备上会残留一条没人用的会话，占着 dropbear 的 Max connections。
    握手卡在网络 IO 里时打断不了（连接超时之前它不返回），所以取消的生效点是
    「构造函数返回之后」：连接在后台建好的那一刻被关掉，不会留下。

    只认 token，**不**按 port_id 遍历关闭已建立的会话：那样会连用户正在
    用的旧实例（base / base#2 …）一起杀掉，双开场景下等于「取消新连接 =
    杀掉正在干活的终端」。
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
            _close_quietly(p)
            closed.append(pid)
    pid = _cancel_finished_job(token)
    if pid:
        closed.append(pid)
    return jsonify({"ok": True, "cancelled": token, "closed": closed})


def _cancel_finished_job(token):
    """取消到得比建连的收尾还晚：那次建连已经结束，标记不会再有人来消费。

    建成的连接按端口 ID + 连接代次摘掉——同一个 ID 上可能是别的一代，只看 ID 会关错；
    没建成的话这里无事可做。两种都把标记擦掉，免得留在表里。返回摘掉的端口 ID，没有返回 None。"""
    job = _connect_job_by_token(token)
    if job is None or job.state == "pending":
        return None
    pid = None
    if job.state == "up":
        with _ports_lock:
            p = _ports.get(job.port_id)
            same = p is not None and getattr(p, "gen", None) == job.gen
            if same:
                del _ports[job.port_id]
                pid = job.port_id
        _close_quietly(p if same else None)
    _clear_cancelled(token)
    return pid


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
    （前端终端只开一条 EventSource，按 item.port 分发——每条连接各开一条会撞浏览器同源
    HTTP/1.1 的 6 连接上限：额度是「AI 流 1 条 + harness 流 1～2 条 + 每个终端 1 条」，
    开到第 3～4 个 SSH 就占满）。建连的结果也走这条流（connstate 帧，state 是 up / failed，
    带连接代次）：建连接口本身立即返回，不等结果。"""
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
    # 还在建的那几次也算：整页刷新 / 退出 = 全部断开，建连线程随后建好了也不许把连接留下。
    # 标记打在建连记录上，带不带令牌的都认；带令牌的再打一次令牌标记——取消路由与建连线程
    # 只认令牌，两边看到的是同一件事。清场次数也在同一把锁里加：还没登记进表的那几次请求，
    # 登记时靠它认出「清场已经过了」
    global _clear_epoch
    with _connect_jobs_lock:
        _clear_epoch += 1
        building = [j for j in _connect_jobs.values() if j.state == "pending"]
        for j in building:
            j.cancelled = True
    for j in building:
        _mark_cancelled(j.token)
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
# 取消标记带打上的时刻（单调钟：墙钟回拨不改变新旧）。标记只有建连线程会消费（锁内查到就自杀、收尾时
# 擦掉）：请求根本没到后端的那些取消（浏览器排队时就被掐掉、MCP 那头在连接阶段出错）打在一个永远不会
# 登记的令牌上，没人消费。每个几十字节、后端重启清零，所以不做定时清理，只在积到上限时丢掉最旧的一半
# ——表里留着的都是没人认领的，要被消费的标记都是刚打上的（建连请求要么已经登记、要么几秒内就到）
_cancelled_tokens = {}         # 令牌 -> 打标记的时刻
_CANCELLED_MAX = 4096
_conn_token_ports = {}      # token -> port_id（仅连接成功注册期间存在）


def _mark_cancelled(token):
    if not token:
        return
    now = time.monotonic()
    with _cancel_guard:
        if len(_cancelled_tokens) >= _CANCELLED_MAX:
            oldest = sorted(_cancelled_tokens, key=_cancelled_tokens.get)[:_CANCELLED_MAX // 2]
            for t in oldest:
                del _cancelled_tokens[t]
        _cancelled_tokens[token] = now


def _was_cancelled(token):
    if not token:
        return False
    with _cancel_guard:
        return token in _cancelled_tokens


def _clear_cancelled(token):
    if not token:
        return
    with _cancel_guard:
        _cancelled_tokens.pop(token, None)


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
    # 合并流的订阅数对所有端口是同一个数：锁外取一次，别在 _ports_lock 里每个端口各拷一遍
    merged = len(_snapshot_all_clients())
    with _ports_lock:
        info = {}
        for pid, p in _ports.items():
            info[pid] = {
                "port": p.port, "baud": p.baud, "recording": p.recording,
                "log_path": p.log_path, "buf_lines": len(p.buf),
                # 终端前端走全局合并流（_all_clients 里的每条都收全部端口的帧），
                # per-port 订阅只剩外部调用方——只报 len(p.clients) 会恒为 0
                "clients": len(p.clients) + merged,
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
