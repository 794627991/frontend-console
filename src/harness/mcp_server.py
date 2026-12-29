#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
前端控制台（版本见 src/core/version.py）—— MCP Server (stdio 传输)

让 Claude Code（或任何 MCP 客户端）原生集成前端控制台的能力：
  - 查看串口/SSH 连接状态与输出
  - 发命令、发原始字节（Ctrl-C 等）
  - 读取/搜索日志文件（含拖放进工具的任意路径日志）

服务发现：读锚点 endpoint.json（app_state.HOME_DIR，位于 %APPDATA%
下 frontend-console-shell/backend/）找到工具后端 HTTP 地址。
工具没开时自动拉起（复用 serial_cli.py 的启动逻辑）。

Claude Code 配置（~/.claude.json 或项目 .mcp.json）:
{
  "mcpServers": {
    "serial-console-pro": {
      "command": "python",
      "args": ["D:\\AI\\串口控制台Pro\\src\\mcp_server.py"],
      "env": { "PYTHONIOENCODING": "utf-8" }
    }
  }
}

exe 分发（其他用户无需装 Python；exe 内置 MCP server，--mcp 即 stdio 模式）:
{
  "mcpServers": {
    "serial-console-pro": {
      "command": "C:\\path\\to\\前端控制台.exe",
      "args": ["--mcp"]
    }
  }
}
"""
import os
import sys
# 版本单一源：所有用户可见版本串从 src/core/version.py 取（用户定调
# 「全部指向一个软件版本」）。独立跑本文件（python src/harness/mcp_server.py）时
# sys.path[0]=src/ 找不到包——先补项目根再 import，双失败兜底 "2.3"
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
try:
    from src.core.version import APP_VERSION
except Exception:
    APP_VERSION = "2.3"
import json
import threading
import time
import urllib.request
import uuid
class DevtoolsError(Exception):
    """占位异常类：MCP 进程**不碰 CDP**（用户令，
    全部 CDP 只走 ai_browser），`_call` 也从不抛这个类型。直接 import
    src.devtools_cdp 的异常类会把整个 CDP 模块（连同它的调用方
    白名单校验）拖进 MCP 进程，只为接住一个不可达的分支——本地定义占位。"""
    pass
import urllib.error
import urllib.parse
import subprocess

# ---- 服务发现（endpoint.json，工具启动时写入） ----
from src import app_state as _st
# 锚点=%APPDATA%\frontend-console-shell\backend
#（app_state._anchor_dir），endpoint 服务发现与 config 同家
ENDPOINT_FILE = os.path.join(_st.HOME_DIR, "endpoint.json")

# 工具没开时自动拉起的候选入口
# PyInstaller frozen（--mcp 模式）下 sys.executable 就是 exe 自己，放最前；
# 源码运行时依次找 src/main.py（始终最新）、开发机 dist exe。
_EXE_CANDIDATES = []
if getattr(sys, "frozen", False):
    _EXE_CANDIDATES.append(sys.executable)               # exe 分发：拉起自己（GUI 模式）
_SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # src/（本文件在 src/harness/ 下）
_ROOT_DIR = os.path.dirname(_SRC_DIR)
_EXE_CANDIDATES += [
    os.path.join(_SRC_DIR, "main.py"),                                  # 源码优先
    os.path.join(_ROOT_DIR, "dist", "前端控制台.exe"),                 # 开发机 dist 后备
    os.path.join(os.path.expanduser("~"), "Desktop", "前端控制台.exe"),
]
_RUN_BAT = os.path.join(_ROOT_DIR, "run.bat")


def _find_endpoint():
    """返回 (url, info) 或 (None, None)。不探活，只读文件。"""
    if not os.path.isfile(ENDPOINT_FILE):
        return None, None
    try:
        with open(ENDPOINT_FILE, "r", encoding="utf-8") as f:
            info = json.load(f)
        url = info.get("url")
        return (url, info) if url else (None, None)
    except Exception:
        return None, None


def _alive(url, timeout=1.0):
    """探活后端 /api/status。"""
    try:
        urllib.request.urlopen(url + "/api/status", timeout=timeout)
        return True
    except Exception:
        return False


_launch_cool_until = [0.0]   # 拉起失败后的冷却截止（模型对失败
#                             的典型反应是连续重试——每次 Popen+25s 等待的 churn
#                             由冷却压制，60s 内直接快速失败）


def _ensure_backend():
    """确保工具后端在跑。没开则拉起，最多等 25s。返回 (url, info) 或 (None, None)。"""
    url, info = _find_endpoint()
    if url and _alive(url):
        return url, info
    if time.time() < _launch_cool_until[0]:
        return None, None   # 冷却期：上轮拉起刚失败，不再 Popen
    # 拉起工具：优先源码 main.py（始终最新），其次 exe（可能旧版本）
    launched = False
    for candidate in _EXE_CANDIDATES:
        if not os.path.isfile(candidate):
            continue
        try:
            if candidate.endswith(".py"):
                # 源码：用 pythonw 无黑框运行
                pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                exe_to_run = pyw if os.path.isfile(pyw) else sys.executable
                subprocess.Popen([exe_to_run, candidate], cwd=os.path.dirname(candidate),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                subprocess.Popen([candidate], cwd=os.path.dirname(candidate),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            launched = True
            break
        except Exception:
            continue
    if not launched and os.path.isfile(_RUN_BAT):
        try:
            subprocess.Popen([_RUN_BAT], cwd=os.path.dirname(_RUN_BAT),
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            launched = True
        except Exception:
            pass
    if not launched:
        _launch_cool_until[0] = time.time() + 60
        return None, None
    # 轮询等就绪
    for _ in range(50):
        time.sleep(0.5)
        url, info = _find_endpoint()
        if url and _alive(url):
            return url, info
    _launch_cool_until[0] = time.time() + 60   # 25s 未就绪：失败冷却
    return None, None


# ---- HTTP 调用封装 ----
# 进程级 UA 门禁——裸 urllib 默认 UA 会被后端 403（探活走豁免的
# /api/status 能通、真调用全炸）。统一带自家标记（字面量与 server.
# _WEBVIEW_UA_MARK 对齐，勿 import server——MCP server 必须轻载快起）
# X-MCP-Parent：本进程的父进程号。后端沿着父进程链找是哪个会话的 CLI 拉起了本进程，据此认出
# 「这次调用是哪个会话的 AI 发起的」（harness/proc_tree.py）——浏览器那组工具的 MCP 配置是用户
# 登记的全局单例，会话号没法像提问工具那样按会话写进环境里
_SELF_UA = {"User-Agent": "SerialConsoleProWebView/1", "X-MCP-Parent": str(os.getppid())}


def _get(url, path, params=None, timeout=30):
    q = ""
    if params:
        q = "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url + path + q, headers=dict(_SELF_UA))
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))


def _post(url, path, body, timeout=30):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url + path, data=data,
                                 headers={"Content-Type": "application/json", **_SELF_UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _shown_arg(k, v):
    """参数上屏前的样子：口令、密钥路径一律打码；browser_script 的脚本原文换成「脚本，N 行」。"""
    if k in ("password", "key_path"):
        return "***"
    if k == "script" and isinstance(v, str):
        return "脚本，%d 行" % max(1, len(v.rstrip("\n").split("\n")))
    return v


def _plain_args(v):
    """参数转不成 JSON 时的字串化：逐项来，字典里的口令、脚本照样打码，列表 / 元组里的各项走同一个口径。"""
    if isinstance(v, dict):
        return "{" + ", ".join("%r: %r" % (k, _shown_arg(k, _plain_args(x))) for k, x in v.items()) + "}"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(repr(_plain_args(x)) for x in v) + "]"
    return v


def _args_summary(args, max_len=120):
    """把工具参数压缩成短摘要，供 MCP 状态面板展示。
    password/key_path 等敏感参数脱敏——SSH 参数 JSON 通常不足 120 字符截断上限，
    明文密码会完整保留在状态面板常驻展示，同屏旁观/截屏即泄露。
    script（browser_script 的脚本原文）换成「脚本，N 行」：整段脚本不该上屏，里面可能带着用户当场给的口令。
    序列化不了（参数不是字典、里面有转不成 JSON 的东西）时走回退：逐项字串化，打码照做。"""
    try:
        s = json.dumps({k: _shown_arg(k, v) for k, v in (args or {}).items()}, ensure_ascii=False)
    except Exception:
        s = str(_plain_args(args))
    if len(s) > max_len:
        s = s[:max_len] + "…"
    return s


def _fmt_lines(items, max_text=200):
    """把后端返回的行列表格式化成易读文本。"""
    out = []
    for it in items:
        ts = it.get("ts")
        tstr = ""
        if ts:
            import datetime
            tstr = datetime.datetime.fromtimestamp(ts / 1000).strftime("%H:%M:%S") + "." + str(ts % 1000).zfill(3)
        tag = it.get("tag") or ""
        text = (it.get("text") or "").rstrip()
        if len(text) > max_text:
            text = text[:max_text] + "…"
        prefix = f"[{tstr}]" if tstr else ""
        if tag:
            prefix += f"[{tag}]"
        out.append(f"{prefix} {text}" if prefix else text)
    return "\n".join(out)


# ---- MCP 工具实现 ----
def tool_observe(url, n=50):
    """概览：所有连接状态 + 各连接最近 N 行输出 + 前端已打开的日志。"""
    j = _get(url, "/api/ai/observe", {"n": n})
    if not j.get("ok"):
        return f"后端错误: {j.get('err', '未知')}"
    connected = j.get("connected", [])
    open_logs = j.get("open_logs", [])
    lines = []
    if connected:
        lines.append(f"已连接 {len(connected)} 个: {', '.join(connected)}")
    else:
        lines.append("已连接: 无（用 list_ports 查看可用串口，connect_serial 建立连接）")
    lines.append("")
    for pid, status in (j.get("status") or {}).items():
        lines.append(f"=== {pid} ===")
        lines.append(f"  端口/主机: {status.get('port', status.get('host', ''))}  波特率: {status.get('baud', '')}")
        lines.append(f"  缓冲行数: {status.get('buf_lines', 0)}  命令历史: {status.get('cmd_history_count', 0)}")
        recent = (j.get("recent") or {}).get(pid, [])
        if recent:
            lines.append("  最近输出:")
            for l in _fmt_lines(recent).split("\n"):
                lines.append("    " + l)
        lines.append("")
    if open_logs:
        lines.append(f"前端已打开日志 {len(open_logs)} 个:")
        for l in open_logs:
            total = l.get("total", 0)
            lines.append(f"  📜 {l.get('name', '?')} ({total} 行) — {l.get('path', '')}")
        lines.append("用 read_log/search_log 分析（path 传文件名或绝对路径）")
    else:
        lines.append("前端未打开日志（用户拖放日志到工具或从日志库点击后此处会显示）")
    return "\n".join(lines)


def tool_list_ports(url):
    """列出可用串口 + 已连接的连接。"""
    j = _get(url, "/api/ai/ports")
    ports = j.get("ports", [])
    connected = j.get("connected", [])
    out = []
    if connected:
        out.append(f"已连接: {', '.join(connected)}")
    else:
        out.append("已连接: 无")
    out.append("")
    out.append("可用串口:")
    if not ports:
        out.append("  （无可用串口）")
    else:
        for p in ports:
            out.append(f"  {p.get('device', '?')} — {p.get('description', '')}")
    return "\n".join(out)


# ---- 建连工具：发起后等结果 ----
# /api/connect 立即回「连接中」——不让建连把一条 HTTP 连接占满整个握手期（用户拍板「ssh等不能
# 有上限，不能让我链接阻塞」）；结果另查 /api/connect/result。connect_serial / connect_ssh 对
# 调用方仍是同步语义：AI 调完就能接着发命令，所以在这里等到终态再回。
_CONNECT_WAIT = 130        # 秒：结果最多等多久（后端 SSH 握手各阶段的上限是 120 秒，留足余量）
_CONNECT_POLL = 0.5        # 秒：查一次结果的间隔
_CONNECT_HTTP = 15         # 秒：一次建连请求 / 一次结果查询的 HTTP 超时（两个接口都是立即返回的）


def _get_status(url, path, params=None, timeout=30):
    """同 _get，但后端回 4xx / 5xx 时也把响应体里的 JSON 交回调用方，不抛 HTTPError。"""
    q = "?" + urllib.parse.urlencode(params) if params else ""
    req = urllib.request.Request(url + path + q, headers=dict(_SELF_UA))
    try:
        raw = urllib.request.urlopen(req, timeout=timeout).read()
    except urllib.error.HTTPError as e:
        raw = e.read()
    return json.loads(raw.decode("utf-8"))


def _connect_wait_result(url, body):
    """发起一次建连并等它的结果，返回最终响应体（ok / port_id / err，与同步建连时回的一样）。

    等不到终态就返回或抛出的每一条路（到点、查不到记录、后端通信失败）都取消那次建连：
    它随后建成了，设备上就多一条没人用的会话，占着连接数上限。"""
    token = "mcp-" + uuid.uuid4().hex
    settled = False
    try:
        # 发起请求也在 try 里：它超时、断连时后端可能已经受理并起了建连线程，同样要取消
        j = _post(url, "/api/connect", dict(body, conn_token=token), timeout=_CONNECT_HTTP)
        if not j.get("ok") or not j.get("pending"):
            settled = True      # 当场回绝的（参数错 / 同目标正在连接）：后端没有建连可取消
            return j
        query = {"port_id": j.get("port_id"), "gen": j.get("gen")}
        deadline = time.monotonic() + _CONNECT_WAIT
        while True:
            r = _get_status(url, "/api/connect/result", query, timeout=_CONNECT_HTTP)
            if not r.get("ok"):
                return {"ok": False, "err": "查不到这次建连的结果：%s" % r.get("err", "未知错误")}
            if r.get("state") != "pending":
                settled = True
                return r.get("result") or {"ok": False, "err": "未知错误"}
            if time.monotonic() >= deadline:
                return {"ok": False,
                        "err": "建连超时：等了 %d 秒还没有结果，已取消" % _CONNECT_WAIT}
            time.sleep(_CONNECT_POLL)
    finally:
        if not settled:
            try:
                _post(url, "/api/connect/cancel", {"conn_token": token}, timeout=_CONNECT_HTTP)
            except Exception:
                pass


def _notify_term(url, port_id):
    """AI 同屏终端：让前端把这条连接在 AI 会话右侧分屏里显示出来（/api/ai_term/show）。
    尽力而为——终端操作本身的结果照常返回，弹不出同屏不挡调用；认发起会话靠本进程的
    X-MCP-Parent 头（_SELF_UA）。"""
    if not url or not port_id:
        return
    try:
        _post(url, "/api/ai_term/show", {"port_id": port_id}, timeout=3)
    except Exception:
        pass


def tool_connect_serial(url, port, baud=115200):
    """建立串口连接。"""
    j = _connect_wait_result(url, {"kind": "serial", "port": port, "baud": baud})
    if j.get("ok"):
        _notify_term(url, j.get("port_id") or port)
        return f"已连接 {port}@{baud}（port_id={j.get('port_id', port)}）"
    return f"连接失败: {j.get('err', '未知错误')}"


def tool_connect_ssh(url, host, username, password=None, key_path=None, port=22):
    """建立 SSH 连接。"""
    body = {"kind": "ssh", "host": host, "port": port, "username": username}
    if password:
        body["password"] = password
    if key_path:
        body["key_path"] = key_path
    j = _connect_wait_result(url, body)
    if j.get("ok"):
        _notify_term(url, j.get("port_id"))
        return f"已连接 {username}@{host}:{port}（port_id={j.get('port_id')}）"
    return f"SSH 连接失败: {j.get('err', '未知错误')}"


def tool_send_command(url, port_id, cmd, wait=2.0):
    """向连接发送命令（自动加回车），等待回显秒数后返回新输出。"""
    # 同屏终端先弹出来（用户看着 AI 发命令、看设备回显）；连接不存在时 /show 自己回失败，不影响发送
    _notify_term(url, port_id)
    # HTTP 超时须 > 后端 sleep(wait) + 余量，否则 wait 较大时 HTTP 先超时
    j = _post(url, "/api/ai/send", {"port_id": port_id, "cmd": cmd, "wait": wait},
              timeout=max(30, wait + 10))
    if not j.get("ok"):
        return f"发送失败: {j.get('err', '串口未连接？')}"
    resp = j.get("response", [])
    if not resp:
        return f"已发送: {cmd}\n（{wait}s 内无新输出）"
    return f"已发送: {cmd}\n回显:\n" + _fmt_lines(resp)


def tool_send_raw(url, port_id, bytes_list):
    """发送原始字节（如 [3]=Ctrl-C, [4]=Ctrl-D）。"""
    _notify_term(url, port_id)
    j = _post(url, "/api/ai/send_raw", {"port_id": port_id, "bytes": bytes_list})
    if j.get("ok"):
        return f"已发送 {j.get('sent', len(bytes_list))} 字节"
    return f"发送失败: {j.get('err', '未知')}"


def tool_send_burst(url, port_id, steps):
    """数据连发：一次调用在后端原子执行整条时间线（延时 + 命令/原始字节序列），
    返回每步的新输出。用于 AI 自身思考延迟掐不准时间窗口的场景。
    典型：内核下 reboot 后 uboot 只有 3s 倒计时，需停到 uboot 下——
    steps=[{cmd:"reboot",wait:1},{delay:3,raw:[21],wait:0.5},...{delay:0.5,raw:[21]}]。
    每步 delay 是发送前的等待秒数，wait 是发送后收输出的秒数；cmd 与 raw 二选一。"""
    total = sum(float(s.get("delay", 0)) + float(s.get("wait", 0)) for s in steps)
    _notify_term(url, port_id)
    j = _post(url, "/api/ai/burst", {"port_id": port_id, "steps": steps},
              timeout=max(60, total + 30))
    if not j.get("ok"):
        # 部分执行也会带已完成的 steps，一并展示
        done = j.get("steps") or []
        head = f"连发失败: {j.get('err', '未知')}"
        if done:
            head += f"（前 {len(done)} 步已执行）"
            return head + "\n" + _fmt_burst_steps(done)
        return head
    return _fmt_burst_steps(j.get("steps") or [])


def _fmt_burst_steps(results):
    """把 burst 返回的步骤结果格式化成易读文本。"""
    out = []
    for r in results:
        out.append(f"--- 第 {r.get('step')} 步: {r.get('action')} ---")
        resp = r.get("response") or []
        if resp:
            for l in _fmt_lines(resp).split("\n"):
                out.append("  " + l)
        else:
            out.append("  （无新输出）")
    return "\n".join(out)


def tool_get_buffer(url, port_id, n=200):
    """获取指定连接最近 N 行缓冲。"""
    _notify_term(url, port_id)
    j = _get(url, "/api/ai/buffer", {"port_id": port_id, "n": n})
    if not j.get("ok"):
        return f"获取失败: {j.get('err', '未知')}"
    lines = j.get("lines", [])
    if not lines:
        return f"{port_id} 缓冲为空"
    return f"=== {port_id} 最近 {len(lines)} 行 ===\n" + _fmt_lines(lines)


def tool_list_open_logs(url):
    """列出前端（桌面 app）当前已打开的日志文件。
    用户在工具里拖放或从日志库点击打开的日志会出现在这里，让 AI 知道用户当前在看哪个日志。"""
    j = _get(url, "/api/ai/open_logs")
    if not j.get("ok"):
        return f"查询失败: {j.get('err', '未知')}"
    logs = j.get("logs", [])
    if not logs:
        return "前端当前未打开任何日志。（用户拖放日志到工具，或从日志库点击打开后，此处会列出）"
    out = [f"前端已打开 {len(logs)} 个日志:"]
    for l in logs:
        total = l.get("total", 0)
        out.append(f"  📜 {l.get('name', '?')}  ({total} 行)")
        out.append(f"      path: {l.get('path', '')}")
    out.append("用 read_log(path=...) 读取，search_log(path=..., query=...) 搜索。path 可传文件名或绝对路径。")
    return "\n".join(out)


def tool_read_log(url, path, offset=0, limit=200):
    """读取日志文件（支持绝对路径或日志目录内文件名）。
    先返回总行数，再返回指定页的行。"""
    jc = _get(url, "/api/log_count", {"name": path})
    if not jc.get("ok"):
        return f"无法读取日志: {jc.get('err', '文件不存在或无权限')}"
    total = jc.get("total", 0)
    jp = _get(url, "/api/log_page", {"name": path, "offset": offset, "limit": limit})
    if not jp.get("ok"):
        return f"日志共 {total} 行，但分页读取失败: {jp.get('err', '')}"
    lines = jp.get("lines", [])
    if not lines:
        return f"日志: {path}\n共 {total} 行，offset={offset} 处无内容（超出范围或空文件）。"
    body = _fmt_lines(lines)
    return f"日志: {path}\n共 {total} 行，显示 {offset}-{offset + len(lines) - 1}:\n{body}"


def tool_search_log(url, path, query, limit=500, offset=0):
    """在日志中搜索关键字，返回命中行（行号 + 内容）。
    offset=上次返回的 next_offset 续搜游标（行偏移，非命中序号），
    从该行继续向后扫；首搜传 0（省略）。"""
    j = _get(url, "/api/log_search", {"name": path, "q": query, "limit": limit,
                                      "offset": offset, "count_total": "0" if offset else "1"})
    if not j.get("ok"):
        return f"搜索失败: {j.get('err', '未知')}"
    lines = j.get("lines", [])
    total = j.get("total", 0)
    next_offset = j.get("next_offset", -1)
    has_more = j.get("has_more", False)
    if not lines and not total:
        return f"日志 {path} 中未找到「{query}」"
    out = [f"命中 {total} 处（{path}），显示 {len(lines)} 行:"]
    if has_more and next_offset >= 0:
        out.append(f"（还有更多，用 offset={next_offset} 续搜）")
    for l in lines:
        row = l.get("row", "?")
        tag = l.get("tag") or ""
        text = (l.get("text") or "").rstrip()
        if len(text) > 200:
            text = text[:200] + "…"
        out.append(f"  L{row}[{tag}] {text}")
    return "\n".join(out)


def tool_compare_files(url, a, b):
    """让前端打开文件对比 tab（Monaco DiffEditor 双栏 diff）。任意两份文本文件均可。"""
    j = _post(url, "/api/ai/compare_files", {"a": a, "b": b})
    if not j.get("ok"):
        return f"打开对比失败: {j.get('err', '未知')}"
    return f"已在前端打开对比 tab：A={j.get('a')} ↔ B={j.get('b')}（如未弹出，请确认工具窗口已打开）"


def tool_diff_logs(url, a, b, mode="summary", context=2):
    """对比两份日志差异。BSP 常用于对比"正常启动 vs 异常启动"日志。
    mode=summary（默认）：去重摘要，列出只在某份出现的行 + 出现次数差异，按频次排序。适合找异常日志多了什么报错。
    mode=line：行级 diff，输出增/减/变化块（带上下文）。适合看启动流程哪里分叉。"""
    j = _post(url, "/api/ai/diff_logs", {"a": a, "b": b, "mode": mode, "context": context})
    if not j.get("ok"):
        return f"对比失败: {j.get('err', '未知')}"
    a_name = j.get("a", a)
    b_name = j.get("b", b)
    a_total = j.get("a_total", 0)
    b_total = j.get("b_total", 0)
    header = f"对比: A={a_name}({a_total}行) vs B={b_name}({b_total}行)  模式={j.get('mode')}"
    if mode == "line":
        blocks = j.get("diff_blocks", [])
        if not blocks:
            return f"{header}\n两份日志内容一致（忽略时间戳后无差异）。"
        out = [header, f"共 {j.get('diff_count', 0)} 处差异块:", ""]
        for blk in blocks:
            op = blk.get("op", "?")
            ar = blk.get("a_range", [])
            br = blk.get("b_range", [])
            out.append(f"--- [{op}] A行{ar[0]}-{ar[1]} / B行{br[0]}-{br[1]} ---")
            for l in blk.get("a_lines", []):
                out.append(f"  - A L{l.get('row')}: {l.get('text', '')[:200]}")
            for l in blk.get("b_lines", []):
                out.append(f"  + B L{l.get('row')}: {l.get('text', '')[:200]}")
            out.append("")
        return "\n".join(out)
    # summary 模式
    only_a = j.get("only_a", [])
    only_b = j.get("only_b", [])
    diff_cnt = j.get("count_diffs", [])
    out = [header, f"A唯一行 {j.get('a_unique', 0)} / B唯一行 {j.get('b_unique', 0)}", ""]
    if only_a:
        out.append(f"■ 只在 A 出现的行（{j.get('only_a_total', 0)} 类，显示前 {len(only_a)}）:")
        for l in only_a:
            out.append(f"  ×{l.get('a_count', 0)}  {l.get('text', '')[:200]}")
        out.append("")
    if only_b:
        out.append(f"■ 只在 B 出现的行（{j.get('only_b_total', 0)} 类，显示前 {len(only_b)}）:")
        for l in only_b:
            out.append(f"  ×{l.get('b_count', 0)}  {l.get('text', '')[:200]}")
        out.append("")
    if diff_cnt:
        out.append(f"■ 两边都有但次数差异（{j.get('count_diffs_total', 0)} 类，显示前 {len(diff_cnt)}）:")
        for l in diff_cnt:
            out.append(f"  A×{l.get('a_count', 0)} → B×{l.get('b_count', 0)} (Δ{l.get('delta', 0):+d})  {l.get('text', '')[:200]}")
    if not only_a and not only_b and not diff_cnt:
        out.append("两份日志内容一致（去重后无差异）。")
    return "\n".join(out)


_RUN_SCRIPT_TIMEOUT = 180        # 秒：子进程硬超时
_RUN_SCRIPT_MAX = 60000          # 字符：脚本源码上限


def tool_run_script(url, script, timeout=_RUN_SCRIPT_TIMEOUT):
    """代码执行模式：在独立子进程里跑 AI 写的 Python 脚本，脚本经 term.* / api.* 调本工具的后端
    （终端、日志、TFTP 与任意接口），循环 / 等待 / 正则 / 条件分支都在脚本里完成，只把 result 回给模型。
    子进程走同一入口（源码形态 python src/harness/mcp_script.py；冻结形态 exe --mcp-script），
    stdin 一行 JSON、stdout 一行 JSON。超时 / 崩溃按失败文本返回，不抛到 MCP 主循环。"""
    script = str(script or "")
    if not script.strip():
        return "脚本为空"
    if len(script) > _RUN_SCRIPT_MAX:
        return f"脚本过长（{len(script)} 字符，上限 {_RUN_SCRIPT_MAX}）"
    try:
        timeout = int(timeout if timeout not in (None, "") else _RUN_SCRIPT_TIMEOUT)
    except (TypeError, ValueError, OverflowError):
        timeout = _RUN_SCRIPT_TIMEOUT
    timeout = max(1, min(600, timeout))
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--mcp-script"]
    else:
        cmd = [sys.executable or "python", os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_script.py")]
    env = dict(os.environ)
    env["FC_MCP_PARENT"] = str(os.getppid())
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        p = subprocess.run(cmd, input=json.dumps({"url": url, "script": script}, ensure_ascii=False),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return f"脚本超时（{timeout} 秒）已终止"
    except Exception as e:
        return f"脚本启动失败：{e}"
    out = (p.stdout or "").strip().splitlines()
    j = None
    for line in reversed(out):
        try:
            j = json.loads(line)
            break
        except Exception:
            continue
    if not isinstance(j, dict):
        tail = ((p.stderr or "") + "\n" + (p.stdout or "")).strip()[-800:]
        return f"脚本没有正常返回（退出码 {p.returncode}）：{tail}"
    return _format_script_result(j)


def _format_script_result(j):
    """把脚本子进程回来的 {ok, result, stdout} / {ok: False, error} 排成给模型看的文本。"""
    parts = []
    if j.get("ok"):
        res = j.get("result")
        if res is not None:
            try:
                parts.append("结果:\n" + json.dumps(res, ensure_ascii=False, indent=2))
            except Exception:
                parts.append("结果:\n" + str(res))
    else:
        parts.append("脚本执行失败:\n" + str(j.get("error") or "未知错误"))
    so = str(j.get("stdout") or "").strip()
    if so:
        parts.append("输出:\n" + so)
    return "\n".join(parts) or "（脚本无结果）"


def tool_disconnect(url, port_id):
    """断开连接。"""
    j = _post(url, "/api/disconnect", {"port_id": port_id})
    if j.get("ok"):
        return f"已断开 {port_id}"
    return f"断开失败: {j.get('err', '未知')}"


# ---- TFTP（设备与 PC 互传文件）----
def _fmt_size(n):
    if n is None:
        return "?"
    if n >= 1048576:
        return f"{n/1048576:.1f}MB"
    if n >= 1024:
        return f"{n/1024:.1f}KB"
    return f"{n}B"

def tool_tftp_status(url):
    """TFTP 服务状态：运行中/目录/目录文件列表/最近传输记录。"""
    j = _get(url, "/api/tftp/status")
    if not j.get("ok"):
        return f"查询失败: {j.get('err', '未知')}"
    out = []
    out.append(f"TFTP: {'🟢 运行中' if j.get('running') else '🔴 已停止'}")
    out.append(f"目录: {j.get('root_dir', '?')}")
    files = j.get("files") or []
    if files:
        out.append(f"目录内 {len(files)} 个文件（设备可下载）:")
        for f in files[:20]:
            out.append(f"  📄 {f.get('name')}  {_fmt_size(f.get('size'))}")
    transfers = j.get("transfers") or []
    if transfers:
        out.append(f"最近传输 {len(transfers)} 次:")
        for t in transfers[:10]:
            kind = "设备下载(get)" if t.get("kind") == "get" else "设备上传(put)"
            status = t.get("status", "?")
            size = _fmt_size(t.get("bytes")) + (f"/{_fmt_size(t.get('total'))}" if t.get("total") else "")
            line = f"  [{status}] {kind} {t.get('filename')} {size} from {t.get('peer', '?')}"
            if t.get("err"):
                line += f"  err={t['err']}"
            out.append(line)
    else:
        out.append("暂无传输记录")
    out.append("设备端用法示例: tftp -g -r 文件名 <PC的IP>  (下载) / tftp -p -l 文件名 <PC的IP>  (上传)")
    return "\n".join(out)

def tool_tftp_start(url, root_dir=None):
    """启动 TFTP 服务（UDP 69）。设备端即可上传/下载文件。"""
    body = {"root_dir": root_dir} if root_dir else {}
    j = _post(url, "/api/tftp/start", body)
    if not j.get("ok"):
        return f"启动失败: {j.get('msg', j.get('err', '未知'))}（UDP 69 端口可能被占用，或需管理员权限）"
    return f"{j.get('msg', 'TFTP 已启动')}\n目录: {j.get('root_dir', '')}\n设备端: tftp -g -r <文件> <本机IP> 下载 / tftp -p -l <文件> <本机IP> 上传"

def tool_tftp_stop(url):
    """停止 TFTP 服务。"""
    j = _post(url, "/api/tftp/stop", {})
    if j.get("ok"):
        return j.get("msg", "已停止")
    return f"停止失败: {j.get('err', '未知')}"

def tool_tftp_set_dir(url, root_dir):
    """设置/切换 TFTP 根目录（设备上传的文件落在这里，设备下载的文件从这里读）。"""
    j = _post(url, "/api/tftp/set_dir", {"root_dir": root_dir})
    if not j.get("ok"):
        return f"设置失败: {j.get('err', j.get('msg', '未知'))}"
    files = j.get("files") or []
    extra = f"，目录内 {len(files)} 个文件" if files else ""
    return f"TFTP 目录已切换: {j.get('msg', root_dir)}{extra}"


# ---- MCP stdio 协议 ----
# 用最小化 JSON-RPC 实现，避免依赖 mcp SDK（纯标准库即可被 Claude Code 调用）。
# MCP 协议: https://spec.modelcontextprotocol.io/
# ---- DevTools（用户令：**全部走 AI 浏览器**）----
# 用户令：「禁用，永远不允许直接操作工具，必须只能使用 AI 浏览器，任何 CDP
# 操作都必须用浏览器完成。」
#
# 本进程不碰 CDP，也没有 app 目标（AI 曾借它执行 location.reload() 重载用户
# 的工具窗口——那不是诊断，是操作本体）：
# 工具界面就是一个 http://127.0.0.1:<port>/ 网页，AI 浏览器能打开它。
# 本文件的 devtools_* 因此只是 browser_* 的同义词（保留名字不破坏既有脚本）。


def _dt_wrap(fn):
    """统一错误包装：DevtoolsError 族 → 中文三段式文案（类别/详情/建议）。

    **HTTPError 必须单独放行**：文档工具走 Flask 后端，
    4xx/5xx 的中文文案（「文件不存在」「无法识别位置」「面板没有响应」）在
    响应体的 `err` 字段里。被 `except Exception` 先截住的话 AI 只能看到
    「失败：未知错误 HTTPError()」。主循环那边对 HTTPError 有自己的处理，
    这里保持一致。
    """
    def wrap(url, args):
        try:
            return fn(url, args)
        except DevtoolsError as e:
            return "失败：%s" % e
        except ValueError as e:
            return "失败：%s" % e      # 参数不合法：文案直接给 AI 看
        except urllib.error.HTTPError as e:
            # 用主循环同一套提取逻辑（_httperr_msg），保持文案一致
            try:
                return "失败：%s" % _httperr_msg(e)
            except Exception:
                return "失败：HTTP %s" % (getattr(e, "code", "?"),)
        except Exception as e:
            return "失败：未知错误 %r" % e
    return wrap


# ---- AI 浏览器（用户需求：AI 用 CDP 操作网页时，页面显示在会话
# 右侧分屏，用户看着 AI 操作）。实现在后端 src/harness/ai_browser.py（推前端展开视图、
# 等壳上报 CDP targetId、发真实鼠标键盘事件）；本进程只转 HTTP 并取回文本。
# 这是**唯一**的 CDP 通道，没有 app 目标。


class _AibrFail(ValueError):
    """后端 AI 浏览器端点回了 ok=false（或回了无法识别的内容）。message 是给 AI 的中文原因。"""


_AIBR_WAIT_MAX = 60.0          # 等待上限（秒），与后端 navigate 的夹限一致
# 单步的 HTTP 超时 = 等待上限 + 这么多。后端一步最坏 = 等操作锁 20s + 会话重建 41s（认发起会话、找调试口、
# 验活、等视图就绪、握手、四个事件域，见 ai_browser.SESSION_REBUILD_WORST）+ 这一步自己最多跑多久 170s
# （截图最长，各次 CDP 调用都按超时算，见 ai_browser.RUN_STEP_WORST）+ 余量 29s。按「每次调用都等满超时」
# 的上界给：少给了就是调用方先放弃报失败、后端把操作做完——回报与副作用错位
_AIBR_HTTP_SLACK = 260.0
# browser_script 的 HTTP 超时：后端最坏 = 等操作锁 20s + 会话重建 41s + 脚本总预算 300s + 预算用完之后的两条路
# 取其长（最后一步开始之后预算就不再管它，截图最坏再跑 170s、这时不再取失败现场；取了失败现场的最后一步不超过
# 60s、现场自己最坏 50s）+ 杀运行器最多等 5s + 余量 24s。各项都在后端（ai_browser_script 的 MAX_BUDGET /
# SCENE_LATEST / SCENE_WORST / KILL_WAIT 与 ai_browser 的 SESSION_REBUILD_WORST / RUN_STEP_WORST），两边对拍见
# test_ai_browser_script.py；还得压在本体 server 的单次上限之内
_SCRIPT_HTTP_TIMEOUT = 560.0
_WAIT_HTTP_TIMEOUT = 90.0      # browser_wait：等操作锁 20s + 会话重建 41s + 等条件最多 10s + 余量 19s
# browser_downloads 打的是下载中心，不是 AI 浏览器的操作端点（没有操作锁、没有截图那条链）：后端最坏就是等 wait 秒
_DOWNLOADS_HTTP_SLACK = 75.0


def _clamp_wait(timeout):
    """把调用方给的等待上限（秒）夹到 1–60；没给 / 非数字 / nan 给 None（后端用缺省）。
    AI 把秒当毫秒传（30000）时不能原样往下传：后端自己会夹，但 MCP 这边的
    HTTP 超时是按它算的，不夹就会等十个小时。"""
    if timeout is None:
        return None
    try:
        v = float(timeout)
    except (TypeError, ValueError):
        return None
    if v != v:                   # nan
        return None
    return min(_AIBR_WAIT_MAX, max(1.0, v))


def _aibr(url, path, body=None, timeout=None, http_timeout=None):
    """调后端 AI 浏览器端点，取回已格式化的文本；失败抛 _AibrFail，由工具函数
    外面的 @_dt_wrap 统一转成「失败：…」。不能在这里拼好字符串就返回：调用方
    还会往上加「OK 」「用 Read 查看」之类，失败时就成了「OK 失败：…」。
    timeout：透传给后端的等待上限（秒，先夹限）；HTTP 超时
    取 timeout + _AIBR_HTTP_SLACK（构成见那个常量）。"""
    b = dict(body or {})
    wait = _clamp_wait(timeout)
    if wait is not None:
        b["timeout"] = wait
    j = _post(url, "/api/ai_browser/" + path, b,
              timeout=http_timeout or ((wait or 0) + _AIBR_HTTP_SLACK))
    if not isinstance(j, dict):
        raise _AibrFail("后端返回了无法识别的内容（不是 JSON 对象）")
    if not j.get("ok"):
        raise _AibrFail(j.get("err") or "后端没有说明原因")
    out = j.get("text") or "OK"
    # **`note` 不能吞**：后端把离屏检测的「软警告」
    # 放在 `note` 里（例如 AI 新建的元素是 display:none，用户看不见但不算
    # 硬拦），只取 `text` 的话警告一条都到不了 AI —— 那条降级等于不拦。
    note = j.get("note")
    if note:
        out = out + "\n\n【提示】" + str(note)
    return out


def _pick(args, *keys):
    """从工具参数里挑出显式给了的字段（None 不传，让后端用缺省）。"""
    return {k: args[k] for k in keys if args.get(k) is not None}


_SHOT_HINT = "\n用 Read 工具查看（图像）。截图含页面真实内容，转述时注意敏感信息。"


def _report(url, name, args, ok):
    def go():
        try:
            _post(url, "/api/ai/mcp_report", {"tool": name, "args": _args_summary(args), "ok": ok})
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()


class _WithImage(object):
    """工具结果：一段文本加若干张图（每张图走 MCP 的一个图片内容块）。
    第三个位置参数兼容「单张图」的老写法（截图工具）；images 是 [(base64, mime), …]。"""

    def __init__(self, text, image_b64=None, mime="image/png", images=None):
        self.text = str(text)
        self.images = list(images) if images else ([str(image_b64 or ""), mime] if image_b64 else [])


@_dt_wrap
def tool_browser_navigate(url, args):
    return _aibr(url, "navigate", {"url": args.get("url")}, timeout=args.get("timeout"))


@_dt_wrap
def tool_browser_snapshot(url, args):
    return _aibr(url, "snapshot", {})


@_dt_wrap
def tool_browser_click(url, args):
    return _aibr(url, "click", _pick(args, "ref", "x", "y", "button", "double"))


@_dt_wrap
def tool_browser_type(url, args):
    return _aibr(url, "type", dict({"text": args.get("text")},
                                   **_pick(args, "ref", "clear", "enter", "slow")))


@_dt_wrap
def tool_browser_hover(url, args):
    return _aibr(url, "hover", _pick(args, "ref", "x", "y"))


@_dt_wrap
def tool_browser_scroll(url, args):
    return _aibr(url, "scroll", _pick(args, "ref", "dx", "dy", "x", "y"))


@_dt_wrap
def tool_browser_select(url, args):
    return _aibr(url, "select", _pick(args, "ref", "value", "label"))


@_dt_wrap
def tool_browser_press(url, args):
    return _aibr(url, "press", _pick(args, "key", "ref"))


@_dt_wrap
def tool_browser_wait(url, args):
    # 等待的预算是 body 里的 timeout（后端夹到最多 10 秒）；HTTP 超时另给，不跟着调用方传的数走
    return _aibr(url, "wait", _pick(args, "text", "text_gone", "url", "load", "loaded", "ms", "timeout"),
                 http_timeout=_WAIT_HTTP_TIMEOUT)


@_dt_wrap
def tool_browser_check(url, args):
    return _aibr(url, "check", _pick(args, "ref", "checked"))


@_dt_wrap
def tool_browser_drag(url, args):
    return _aibr(url, "drag", _pick(args, "ref", "to_ref", "to_x", "to_y"))


@_dt_wrap
def tool_browser_script(url, args):
    # 不走 _aibr：它只取 text，而这一条的结果是多段的（返回值、日志、失败现场、图），由 _fmt_script 拼
    j = _post(url, "/api/ai_browser/script", _pick(args, "script", "timeout", "max_len"),
              timeout=_SCRIPT_HTTP_TIMEOUT)
    if not isinstance(j, dict):
        raise _AibrFail("后端返回了无法识别的内容（不是 JSON 对象）")
    if not j.get("ok"):
        raise _AibrFail(j.get("err") or "后端没有说明原因")
    text = _fmt_script(j)
    images = [i.get("image") for i in (j.get("images") or []) if isinstance(i, dict) and i.get("image")]
    return _WithImage(text, images=[(img, "image/png") for img in images]) if images else text


def _fmt_script(j):
    """browser_script 的结果 → 给模型的文本。成败都是结论在前：成功是「完成」加返回值与日志；
    失败是「第几步、什么错」，跟着现场与已做完的步骤——模型先看到卡在哪，再决定下一步。"""
    n, secs = int(j.get("n_steps") or 0), j.get("elapsed") or 0
    logs = j.get("logs") or []
    tail = "\n日志（尾部 %d 行）：\n%s" % (min(len(logs), 20), "\n".join(logs[-20:])) if logs else ""
    if j.get("ran"):
        body = "" if j.get("result") is None else "\n返回值：" + _value_text(j["result"])
        return "脚本完成：%d 步、%g 秒%s%s" % (n, secs, body, tail)
    error = j.get("error") or {}
    step = error.get("step")
    if step:
        where = "第 %s 步（%s）" % (step, error.get("op") or "?")
    elif n:
        where = "做完第 %d 步之后" % n     # 中途的参数错、脚本自己抛的错、预算用完：没有步号，但页面已经被改过
    else:
        where = "还没开始做动作"
    head = "脚本失败：%s：%s" % (where, error.get("message") or "没有说明原因")
    if error.get("code"):
        head += "（code=%s）" % error["code"]
    done = "\n已做完 %d 步：%s" % (n, "、".join(str(s.get("op")) for s in (j.get("steps") or [])[-15:])) if n else ""
    scene = "\n现场（页面快照的前几十行）：\n%s" % j["scene"] if j.get("scene") else ""
    stack = "\nJS 栈：\n%s" % "\n".join(str(error.get("stack")).split("\n")[:6]) if error.get("stack") else ""
    return head + done + scene + stack + tail


def _value_text(v):
    """返回值的文本：JSON 一行；是截断标记就说明全长并带上前面一截。"""
    if isinstance(v, dict) and v.get("__fc_truncated"):
        return "（太长，已截断：全长 %s 字符）%s" % (v.get("total"), v.get("head") or "")
    try:
        return json.dumps(v, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(v)


@_dt_wrap
def tool_browser_screenshot(url, args):
    # 不走 _aibr：它只交回文本，这里还要响应里的图
    j = _post(url, "/api/ai_browser/screenshot",
              {"full": bool(args.get("full")), "attach": True}, timeout=_AIBR_HTTP_SLACK)
    if not isinstance(j, dict):
        raise _AibrFail("后端返回了无法识别的内容（不是 JSON 对象）")
    if not j.get("ok"):
        raise _AibrFail(j.get("err") or "后端没有说明原因")
    text, img = j.get("text") or "OK", j.get("image")
    # 图跟着结果回给模型；后端没带回图的（旧后端）才退回「自己读那个文件」
    return _WithImage(text, img) if img else text + _SHOT_HINT


@_dt_wrap
def tool_browser_eval(url, args):
    return "OK " + _aibr(url, "eval", {"expression": args.get("expression"),
                                       "max_len": args.get("max_len")})


@_dt_wrap
def tool_browser_console(url, args):
    live = _live_seconds(args.get("live_seconds"))
    return _aibr(url, "console", _pick(args, "tail", "level", "live_seconds"),
                 http_timeout=_AIBR_HTTP_SLACK + live)


def _live_seconds(raw):
    """工具参数 live_seconds → 算 HTTP 超时用得上的秒数（0–30）。解不出数字的按 0 算超时（后端会报参数错误）；
    nan 在这里就拒掉：拿它算出的 HTTP 超时也是 nan，调用会以一句「Invalid value NaN」失败，模型看不懂。"""
    try:
        v = float(raw or 0)
    except (TypeError, ValueError):
        return 0.0
    if v != v:
        raise _AibrFail("live_seconds 不能是 nan")
    return max(0.0, min(30.0, v))


@_dt_wrap
def tool_browser_network(url, args):
    return _aibr(url, "network", _pick(args, "seconds", "filter"))


@_dt_wrap
def tool_browser_downloads(url, args):
    # 用户令：下载不弹保存窗口，文件自动存进下载目录（默认 数据目录\
    # download，用户可在设置里改）。打的是下载中心 src/downloads.py（普通网页
    # 标签页的下载也登记在那里）。wait 可以是 0：不走 _aibr 的 timeout 通道
    #（那条夹限下限是 1 秒，还会把它塞进请求体），直接放进请求体
    try:
        wait_s = float(args.get("wait") or 0)
    except (TypeError, ValueError):
        wait_s = 0.0
    if wait_s != wait_s:                  # nan
        wait_s = 0.0
    wait_s = min(_AIBR_WAIT_MAX, max(0.0, wait_s))
    j = _post(url, "/api/downloads/list", {"wait": wait_s},
              timeout=max(100.0, wait_s + _DOWNLOADS_HTTP_SLACK))
    if not isinstance(j, dict):
        raise _AibrFail("后端返回了无法识别的内容（不是 JSON 对象）")
    if not j.get("ok"):
        raise _AibrFail(j.get("err") or "后端没有说明原因")
    out = j.get("text") or "OK"
    # **`note` 不能吞**：后端把离屏检测的「软警告」
    # 放在 `note` 里（例如 AI 新建的元素是 display:none，用户看不见但不算
    # 硬拦），只取 `text` 的话警告一条都到不了 AI —— 那条降级等于不拦。
    note = j.get("note")
    if note:
        out = out + "\n\n【提示】" + str(note)
    return out


@_dt_wrap
def tool_browser_back(url, args):
    return _aibr(url, "back")


@_dt_wrap
def tool_browser_forward(url, args):
    return _aibr(url, "forward")


# ---- 文档工具（用户令「点开胶囊能打开任意文件并对接 AI」）----
#
# 六个工具打后端 /api/doc/*（src/doc_api.py）。工具进程只转 HTTP、取回已
# 格式化的文本；等待前端回传与索引缓存都在后端做（src/doc_store.py）。
#
# 返回文本的格式由后端拼好（锚点与 label 两个空格、`[more: …]` 续读
# 提示）——**不要在这里二次加工**，模型对格式敏感。

class _DocFail(ValueError):
    """后端文档端点回了 ok=false。message 是给 AI 的中文原因。"""


_DOC_HTTP_SLACK = 60.0     # HTTP 超时 = 等待上限 + 这么多


def _doc(url, path, body, timeout=None):
    """调后端文档端点，取回已格式化的文本；失败抛 _DocFail。"""
    j = _post(url, "/api/doc/" + path, body or {},
              timeout=max(100.0, (timeout or 0) + _DOC_HTTP_SLACK))
    if not isinstance(j, dict):
        raise _DocFail("后端返回了无法识别的内容（不是 JSON 对象）")
    if not j.get("ok"):
        raise _DocFail(j.get("err") or "后端没有说明原因")
    out = j.get("text") or "OK"
    # **`note` 不能吞**：后端把离屏检测的「软警告」
    # 放在 `note` 里（例如 AI 新建的元素是 display:none，用户看不见但不算
    # 硬拦），只取 `text` 的话警告一条都到不了 AI —— 那条降级等于不拦。
    note = j.get("note")
    if note:
        out = out + "\n\n【提示】" + str(note)
    return out


def _abs_path(p):
    """把相对路径按**本进程的 cwd** 补成绝对路径。

    相对路径必须在**本进程**解析（每会话一个的 MCP 进程，cwd 就是会话项目
    目录）：原样透传给后端的话，后端用的是**工具安装目录**的 cwd，安装形态
    下 AI 传相对路径几乎必错。
    """
    p = str(p or "").strip()
    if not p or os.path.isabs(p):
        return p
    return os.path.normpath(os.path.join(os.getcwd(), p))


_MAX_PATH_LEN = 4096        # Windows 长路径上限量级；再长必然是垃圾输入
_MAX_ANCHOR_LEN = 300       # 与 doc_store.MAX_AT_LEN 同口径
_MAX_QUOTE_LEN = 500


def _lim(s, n, what):
    """截断并校验字符串参数。超长直接报错而不是静默截断——静默截断会让
    AI 以为传进去的是完整值。"""
    v = str(s or "").strip()
    if len(v) > n:
        raise ValueError("参数 %s 过长（%d 字符，上限 %d）" % (what, len(v), n))
    return v


@_dt_wrap
def tool_open_document(url, args):
    path = _abs_path(_lim(args.get("path"), _MAX_PATH_LEN, "path"))
    if not path:
        raise ValueError("缺少必填参数 'path'")
    body = {"path": path}
    at = args.get("at")
    if at:
        body["at"] = _lim(at, _MAX_ANCHOR_LEN, "at")
    return _doc(url, "open", body, timeout=30.0)


@_dt_wrap
def tool_show_in_viewer(url, args):
    targets = args.get("targets")
    if not isinstance(targets, list) or not targets:
        raise ValueError("缺少必填参数 'targets'（至少一个 {anchor, quote?}）")
    if len(targets) > 20:
        raise ValueError("targets 最多 20 个（本次 %d 个）" % len(targets))
    body = {"targets": targets}
    note = args.get("note")
    if note:
        body["note"] = _lim(note, 500, "note")
    # `seq` 不在 schema 里——它是内部去重用的可选字段，AI 不该传，
    # 这里**不再转发**：没有前端逻辑依赖它（迟到高亮的判定与 seq 解耦）。
    path = args.get("path")
    if path:
        body["path"] = _abs_path(_lim(path, _MAX_PATH_LEN, "path"))
    # 每个 target 的 anchor 可能是「相对路径#锚点」，与 read_document 同一口径
    # 补全——只 _lim 不做路径补全的话，`docs/a.docx#p:3`
    # 会被后端按工具安装目录解析 → 报文件不存在。
    # **先补路径再限长**——限长按整串算会把补全后的长绝对路径误判为超长。
    fixed = []
    for t in targets:
        if not isinstance(t, dict):
            fixed.append(t)
            continue
        nt = dict(t)
        a = nt.get("anchor")
        if a:
            a = str(a).strip()
            if "#" in a:
                _p, _at = a.split("#", 1)
                if _p:
                    a = _abs_path(_p) + "#" + _at
            nt["anchor"] = _lim(a, _MAX_PATH_LEN + _MAX_ANCHOR_LEN + 1, "anchor")
        if nt.get("quote"):
            nt["quote"] = _lim(nt.get("quote"), _MAX_QUOTE_LEN, "quote")
        fixed.append(nt)
    body["targets"] = fixed
    return _doc(url, "show", body, timeout=15.0)


@_dt_wrap
def tool_search_document(url, args):
    path = _abs_path(_lim(args.get("path"), _MAX_PATH_LEN, "path"))
    query = _lim(args.get("query"), 200, "query")
    if not path:
        raise ValueError("缺少必填参数 'path'")
    if not query:
        raise ValueError("缺少必填参数 'query'")
    body = {"path": path, "query": query}
    if args.get("limit") is not None:
        body["limit"] = args.get("limit")
    return _doc(url, "search", body, timeout=30.0)


@_dt_wrap
def tool_read_document(url, args):
    anchor = _lim(args.get("anchor"), _MAX_PATH_LEN + _MAX_ANCHOR_LEN + 1, "anchor")
    if not anchor:
        raise ValueError("缺少必填参数 'anchor'")
    # **anchor 可能是「相对路径#锚点」**：`docs/a.docx#p:3` 原样透传的话，
    # 后端按工具安装目录解析 → 报文件不存在。这里只补路径
    # 部分，`#` 与位置后缀原样保留。
    if "#" in anchor:
        _p, _at = anchor.split("#", 1)
        anchor = _abs_path(_p) + "#" + _at
    else:
        # 纯位置锚点（p:14）：不是路径，原样传（后端按当前视图的文档解析）
        pass
    body = {"anchor": anchor}
    if args.get("cursor") is not None:
        body["cursor"] = args.get("cursor")
    return _doc(url, "read", body, timeout=30.0)


@_dt_wrap
def tool_get_view(url, args):
    # viewId 忽略（应用是单窗口、全局只有一份视图状态）
    return _doc(url, "view", {}, timeout=10.0)


@_dt_wrap
def tool_doc_tools_status(url, args):
    """文档工具链的就绪状态（给技能做环境检查用）。

    一行一项：名称、状态、缺了影响什么、怎么补。末尾列出没同步成功的内置
    技能（未能同步 / 冲突 / 被本地修改 / 被禁用），以及 Node 运行时在不在。
    技能的环境检查先调这个工具；缺工具时在回复里说明原因并指向「设置 →
    外部依赖安装」，**不自行联网安装**。
    """
    try:
        # 这个路由只挂了 GET（res_api.res_status），用 POST 是 405。
        # 等得久一点：缓存过期后它会在请求里同步跑完五个探测，冷启动的
        # LibreOffice 一项就要十几秒
        j = _get(url, "/api/resources/status", timeout=45.0)
    except Exception as e:
        return ("失败：无法读取资源状态（%s）。后端可能正忙或刚启动，稍后重试一次；"
                "仍不行就告诉用户到「设置 → 外部依赖安装」查看。" % e)
    if not isinstance(j, dict):
        return "失败：资源状态返回了无法识别的内容"
    items = []
    node_state = "unknown"
    for it in (j.get("items") or []):
        if it.get("kind") == "node":
            node_state = it.get("state") or "unknown"
        if it.get("group") != "doc":
            continue
        stt = it.get("state") or "unknown"
        name = it.get("name") or "?"
        if stt == "ok":
            items.append("%s：已就绪%s" % (name, ("（%s）" % it["ver"]) if it.get("ver") else ""))
            continue
        if stt == "unknown":
            items.append("%s：探测没有结论（可能已装，稍后复查）%s"
                         % (name, ("。%s" % it["detail"]) if it.get("detail") else ""))
            continue
        line = "%s：缺失" % name
        if it.get("effect"):
            line += "。缺了影响：%s" % it["effect"]
        if it.get("fix"):
            # 怎么补按这一项有哪些安装通道说（offline / online 由后端逐项给出）：
            # 两条通道都没有的（文档运行时、qpdf 随
            # 安装包自带）设置页装不了，别把 AI 往那里引——那是死路
            offline, online = bool(it.get("offline")), bool(it.get("online"))
            if not offline and not online:
                # 走到这里的只剩安装包形态——别再让安装包用户去跑制作脚本
                line += ("。怎么补：它随前端控制台的安装包提供，设置页装不了。缺了说明"
                         "安装包不完整——请用户重新安装前端控制台")
            elif offline and online:
                line += "。怎么补：%s（设置 → 外部依赖安装）" % it["fix"]
            elif offline:
                line += "。怎么补：%s（设置 → 外部依赖安装，用离线资源包）" % it["fix"]
            else:
                line += "。怎么补：%s（设置 → 外部依赖安装，用在线安装）" % it["fix"]
        items.append(line)

    ds = j.get("doc_skills") or {}
    if isinstance(ds, dict):
        # 各列表里是源名（docx）；对 AI 说落点名（fc-docx）——那是技能列表里看得到的
        # 名字。老后端不给 names 映射时原样显示
        names = ds.get("names") if isinstance(ds.get("names"), dict) else {}

        def shown(x):
            return str(names.get(str(x), x))
        errs = ds.get("errors") or {}
        if isinstance(errs, dict) and errs:
            items.append("未能同步的内置技能：%s" % "、".join(
                "%s（%s）" % (shown(k), str(v)[:80]) for k, v in errs.items()))
        for label, key in (("被本地修改、未更新的内置技能", "local_modified"),
                           ("与自己安装的同名技能冲突、未覆盖", "conflicts"),
                           ("已禁用的内置技能", "disabled")):
            arr = ds.get(key) or []
            if arr:
                items.append("%s：%s" % (label, "、".join(shown(x) for x in arr)))
        if ds.get("orphans"):
            # 改名之前本工具装在无前缀名字下的那份，被用户改过所以没动；新版在带前缀的
            # 落点。这里说的是旧目录，用源名（不映射）
            items.append("旧版的内置技能还在、被改过所以没动（新版是带 fc- 前缀的那个）：%s"
                         % "、".join(str(x) for x in ds["orphans"]))
    # Node 运行时不随 docenv（用户裁定）：三个渲染脚本和 docx-js /
    # pptxgenjs 都靠它，缺了要如实说
    if node_state not in ("ok", "unknown"):
        items.append("Node.js 运行时：缺失。缺了影响：网页转 PDF 的渲染脚本和 docx-js / "
                     "pptxgenjs 都用不了。怎么补：设置 → 外部依赖安装（Node.js）")
    if not items:
        return ("文档工具分组没有登记任何组件。若需要生成文档，请到"
                "「设置 → 外部依赖安装」查看。")
    missing = sum(1 for x in items if "：缺失" in x)
    tail = ""
    if missing:
        tail = ("\n\n缺的工具请告诉用户到「设置 → 外部依赖安装」安装（离线包或"
                "在线安装都行）。不要自行联网安装。")
    return "\n".join(items) + tail


@_dt_wrap
def tool_browser_reload(url, args):
    return _aibr(url, "reload")


@_dt_wrap
def tool_devtools_eval(url, args):
    expr = str(args.get("expression") or "")
    if not expr:
        return "失败：缺少必填参数 'expression'"
    max_len = max(500, min(20000, int(args.get("max_len") or 4000)))
    return "OK " + _aibr(url, "eval", {"expression": expr, "max_len": max_len})


@_dt_wrap
def tool_devtools_console(url, args):
    tail = max(1, min(200, int(args.get("tail") or 50)))
    level = args.get("level") or "all"
    return _aibr(url, "console", _pick(args, "tail", "level", "live_seconds"),
                 http_timeout=_AIBR_HTTP_SLACK + _live_seconds(args.get("live_seconds")))


@_dt_wrap
def tool_devtools_screenshot(url, args):
    import base64
    return _aibr(url, "screenshot", {}) + _SHOT_HINT


@_dt_wrap
def tool_devtools_network(url, args):
    seconds = max(1, min(30, float(args.get("seconds") or 5)))
    flt = str(args.get("filter") or "")
    return _aibr(url, "network", {"seconds": int(seconds), "filter": flt})


_TOOLS = [
    {
        "name": "open_document",
        "description": "在右侧文档面板打开一份文档并把大纲返给你（Word/PDF/Excel/PPT/"
                       "Markdown/文本/图片）。支持 .docx .pdf .xlsx .pptx .md .txt .json "
                       "与常见图片格式，以及同构的宏启用 / 模板 / 放映变体 "
                       ".docm .dotx .dotm .xlsm .xltx .xltm .pptm .potx .potm .ppsx .ppsm"
                       "（只读查看）。路径可以是绝对路径，"
                       "也可以是相对当前会话项目目录的路径。给了 at 就同时定位到那个位置。"
                       "面板没打开时会自动在 AI 会话页右侧分屏里展开——用户能看见。"
                       "要看文档里某处的内容，先用这个再配 read_document；要让用户看某个位置，"
                       "用 show_in_viewer。生成文档（写 Word/Excel/PPT/PDF）请用对应的专门技能。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文档路径（绝对路径，或相对当前会话目录）"},
                "at": {"type": "string",
                       "description": "可选，定位锚点。docx：p:14 / p:3-9 / t:2 / t:2/r3c1；"
                                      "pdf：page:5 / page:2-4；pptx：slide:3 / slide:3/shape:7；"
                                      "xlsx：Sheet / Sheet!B2 / Sheet!B2:F9；"
                                      "md / txt / json：p:14 / p:3-9（空行分隔的块）"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "show_in_viewer",
        "description": "把用户的视线带到文档的指定位置：滚到第一个目标、高亮全部目标、"
                       "可选在面板上显示一句说明。所有目标必须在同一份文档里，最多 20 个。"
                       "用户手动打开的文档窗口不会被改目标——AI 有自己的文档标签。"
                       "典型用法：「你看这里」时用 quote 传一段原文让高亮落到具体字句上。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "targets": {
                    "type": "array", "maxItems": 20,
                    "description": "定位目标列表，至少一个",
                    "items": {
                        "type": "object",
                        "properties": {
                            "anchor": {"type": "string",
                                       "description": "锚点。可以只写位置（p:3），也可以带路径（report.docx#p:3）"},
                            "quote": {"type": "string",
                                      "description": "可选，要精确高亮的原文（最多 500 字符）。没命中时整块高亮"},
                        },
                        "required": ["anchor"],
                    },
                },
                "note": {"type": "string", "description": "可选，面板说明条上的文字（最多 500 字符）"},
                "path": {"type": "string", "description": "可选，targets 里的锚点不带路径时用它确定文档"},
            },
            "required": ["targets"],
        },
    },
    {
        "name": "search_document",
        "description": "在一份文档里搜文本，返回命中处的锚点和上下文片段。大小写不敏感。"
                       "拿到锚点后可以用 read_document 读更多，或用 show_in_viewer 指给用户看。"
                       "只支持文本可提取的文档（PDF 扫描件、纯图片不行）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文档路径"},
                "query": {"type": "string", "description": "要搜的文本（最多 200 字符）"},
                "limit": {"type": "integer", "default": 20, "description": "最多返回多少条命中（1-100）"},
            },
            "required": ["path", "query"],
        },
    },
    {
        "name": "read_document",
        "description": "按锚点读文档正文，每块文本前面带它的锚点。单次最多返回 24KiB，"
                       "没读完会给 `[more: … cursor N]` 提示，带上那个 cursor 再调一次继续读。"
                       "anchor 可以只写位置（p:3）或带路径（report.docx#p:3）；只写位置时读"
                       "当前面板里那份文档。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "anchor": {"type": "string", "description": "锚点，如 p:3、page:2、slide:5、Sheet!A1"},
                "cursor": {"type": "integer", "description": "续读游标，从上次返回的 `[more: … cursor N]` 取"},
            },
            "required": ["anchor"],
        },
    },
    {
        "name": "get_view",
        "description": "取用户当前正在看的文档与位置（还有人选中了什么文字）。"
                       "用户说「这里」「这段」「选中的这个」时先调它，别让用户重复描述。"
                       "没有打开文档时返回一句说明。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "doc_tools_status",
        "description": "查文档工具链的就绪状态：本机有哪些文档处理组件可用、"
                       "缺了什么、缺了会影响什么。要生成或转换文档（Word/Excel/PPT/PDF）"
                       "之前先调一次，缺工具时告诉用户去「设置 → 外部依赖安装」。"
                       "不要自己联网安装。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "observe",
        "description": f"概览前端控制台 v{APP_VERSION}：列出所有已连接的串口/SSH，并返回每个连接的最近输出。这是最常用的入口，先调它了解当前状态。重要：本工具与桌面 app 共享同一后端——app 里已连的串口/SSH 会直接出现在这里，port_id 形如 COM1 或 ssh:host:22，可直接用于 send_command/get_buffer，无需也不应再次 connect。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "n": {"type": "integer", "default": 50, "description": "每个连接取最近 N 行输出"},
            },
        },
    },
    {
        "name": "list_ports",
        "description": "列出系统可用串口 + 当前已连接的连接。本工具与桌面 app 共享后端，已连接列表即 app 里正在用的串口/SSH。要操作已有连接请直接用 observe 拿 port_id，不要重复 connect。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "connect_serial",
        "description": "建立串口连接。需要端口号（如 COM1）和波特率。注意：本工具与桌面 app 共享同一后端，若 app 已连该串口，此处会因端口占用而失败——此时应改用 observe 复用已有连接的 port_id，而非重复 connect。仅在确实需要新建连接时调用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port": {"type": "string", "description": "串口设备名，如 COM1、COM10"},
                "baud": {"type": "integer", "default": 115200, "description": "波特率"},
            },
            "required": ["port"],
        },
    },
    {
        "name": "connect_ssh",
        "description": "建立 SSH 连接。需主机、用户名，密码或密钥路径二选一。注意：本工具与桌面 app 共享同一后端，若 app 已连该主机，此处会失败——此时应改用 observe 复用已有连接的 port_id（形如 ssh:host:22），而非重复 connect。仅在确实需要新建连接时调用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "SSH 主机 IP"},
                "username": {"type": "string", "description": "用户名"},
                "password": {"type": "string", "description": "密码（与 key_path 二选一）"},
                "key_path": {"type": "string", "description": "密钥文件绝对路径（与 password 二选一）"},
                "port": {"type": "integer", "default": 22, "description": "SSH 端口"},
            },
            "required": ["host", "username"],
        },
    },
    {
        "name": "send_command",
        "description": "向已连接的串口/SSH 发送命令（自动加回车），等待回显后返回新输出。最常用的操作命令。注意 BusyBox 设备命令尾部不要带裸数字。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port_id": {"type": "string", "description": "连接 ID，从 observe 获取（COM1 或 ssh:host:22）。本工具与桌面 app 共享后端，app 里已连的连接直接可用，无需再 connect。"},
                "cmd": {"type": "string", "description": "要发送的命令"},
                "wait": {"type": "number", "default": 2.0, "description": "等待回显秒数"},
            },
            "required": ["port_id", "cmd"],
        },
    },
    {
        "name": "send_raw",
        "description": "发送原始字节。常用于发 Ctrl-C（[3]）中断卡死进程、Ctrl-D（[4]）结束输入。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port_id": {"type": "string", "description": "连接 ID"},
                "bytes": {"type": "array", "items": {"type": "integer"}, "description": "字节列表，如 [3] 表示 Ctrl-C"},
            },
            "required": ["port_id", "bytes"],
        },
    },
    {
        "name": "send_burst",
        "description": "数据连发：一次调用在后端原子执行整条时间线（每步可前置延时 + 发命令或原始字节 + 收输出），返回每步新输出。用于时间敏感、AI 思考延迟掐不准窗口的场景。典型用法：内核下重启进 uboot 只有 3s 倒计时，需停到 uboot——steps=[{'cmd':'reboot','wait':1},{'delay':3,'raw':[21],'wait':0.5},{'delay':0.5,'raw':[21]},{'delay':0.5,'raw':[21],'wait':1}]（21=Ctrl-U）。每步字段：delay=发送前等待秒数（默认0），cmd=命令字符串（与 raw 二选一），raw=字节列表，wait=发送后收输出的秒数（默认0）。总时长上限 120s。比多次 send_command 省往返且时间精确。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port_id": {"type": "string", "description": "连接 ID，从 observe 获取"},
                "steps": {
                    "type": "array",
                    "description": "时间线步骤，按序执行",
                    "items": {
                        "type": "object",
                        "properties": {
                            "delay": {"type": "number", "default": 0, "description": "本步骤发送前的等待秒数"},
                            "cmd": {"type": "string", "description": "要发送的命令（自动加回车，与 raw 二选一）"},
                            "raw": {"type": "array", "items": {"type": "integer"}, "description": "原始字节列表如 [21]=Ctrl-U（与 cmd 二选一）"},
                            "wait": {"type": "number", "default": 0, "description": "发送后收集新输出的秒数"},
                        },
                    },
                },
            },
            "required": ["port_id", "steps"],
        },
    },
    {
        "name": "get_buffer",
        "description": "获取指定连接最近 N 行缓冲输出。需要看更多历史输出时用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port_id": {"type": "string", "description": "连接 ID"},
                "n": {"type": "integer", "default": 200, "description": "取最近 N 行"},
            },
            "required": ["port_id"],
        },
    },
    {
        "name": "list_open_logs",
        "description": "列出前端（桌面 app）当前已打开的日志文件。用户在工具里拖放或从日志库点击打开的日志会出现在这里。分析日志前先调它，拿到 path 再用 read_log/search_log。observe 也会附带此列表。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "read_log",
        "description": "读取日志文件。支持绝对路径（用户拖进工具的任意日志）或日志目录内文件名。先返回总行数再返回指定页。用于查看用户打开的日志文件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "日志文件绝对路径或日志目录内文件名"},
                "offset": {"type": "integer", "default": 0, "description": "起始行（0-based）"},
                "limit": {"type": "integer", "default": 200, "description": "读取行数"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "search_log",
        "description": "在日志文件中搜索关键字，返回所有命中行（行号+内容）。用于在用户打开的日志中定位 error/warning 等。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "日志文件绝对路径或文件名"},
                "query": {"type": "string", "description": "搜索关键字"},
                "limit": {"type": "integer", "default": 500, "description": "最多返回命中数"},
                "offset": {"type": "integer", "default": 0, "description": "续搜游标（上次结果返回的 next_offset 行偏移），首搜省略"},
            },
            "required": ["path", "query"],
        },
    },
    {
        "name": "compare_files",
        "description": "在前端工具中打开两份文件的对比视图（Monaco DiffEditor 双栏 diff，VSCode 同款）。适合用户想直观查看两份日志/配置/源码差异的场景。注意：这是打开界面给用户看，若只要文本形式的 diff 结果（AI 自己分析）用 diff_logs。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "a": {"type": "string", "description": "文件 A（基准，左侧）的文件名或绝对路径"},
                "b": {"type": "string", "description": "文件 B（对比，右侧）的文件名或绝对路径"},
            },
            "required": ["a", "b"],
        },
    },
    {
        "name": "diff_logs",
        "description": "对比两份日志差异。BSP 常用于对比'正常启动 vs 异常启动'日志，找异常日志多了什么报错。mode=summary（默认）去重摘要：列出只在某份出现的行 + 出现次数差异，按频次排序，适合找异常多出的报错；mode=line 行级 diff：输出增/减/变化块带上下文，适合看启动流程哪里分叉。a/b 支持文件名或绝对路径。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "a": {"type": "string", "description": "日志 A（基准，如正常启动日志）的文件名或绝对路径"},
                "b": {"type": "string", "description": "日志 B（对比，如异常启动日志）的文件名或绝对路径"},
                "mode": {"type": "string", "enum": ["summary", "line"], "default": "summary", "description": "summary=去重摘要按频次差异排序；line=行级 diff 带上下文"},
                "context": {"type": "integer", "default": 2, "description": "line 模式下差异块上下文行数（0-10）"},
            },
            "required": ["a", "b"],
        },
    },
    {
        "name": "disconnect",
        "description": "断开指定连接。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "port_id": {"type": "string", "description": "连接 ID"},
            },
            "required": ["port_id"],
        },
    },
    {
        "name": "tftp_status",
        "description": "查询 TFTP 服务状态：运行中/根目录/目录内文件列表/最近传输记录（设备上传下载历史）。BSP 调试常用 TFTP 给设备传固件/配置文件。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tftp_start",
        "description": "启动 TFTP 服务（UDP 69 端口）。启动后设备端可用 tftp 命令上传/下载文件：tftp -g -r <文件名> <PC的IP>（设备下载），tftp -p -l <文件名> <PC的IP>（设备上传）。注意：Windows 防火墙首次可能弹窗，需允许。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root_dir": {"type": "string", "description": "TFTP 根目录（可选，不传用当前设置）"},
            },
        },
    },
    {
        "name": "tftp_stop",
        "description": "停止 TFTP 服务。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tftp_set_dir",
        "description": "设置/切换 TFTP 根目录。设备上传的文件落在这里，设备下载的文件从这里读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root_dir": {"type": "string", "description": "目录绝对路径"},
            },
            "required": ["root_dir"],
        },
    },
    {
        "name": "devtools_eval",
        "description": "DevTools：在 AI 浏览器里执行任意 JS 表达式（支持 await/Promise），返回 JSON 化结果。页面显示在 AI 会话右侧分屏，用户能看着操作。\n\n【唯一通道】所有 CDP 操作都走 AI 浏览器，没有 target 参数了。要操作**工具自己的界面**：先 browser_navigate 到 http://127.0.0.1:<后端端口>/（端口 = endpoint.json 的 port，或 GET /api/ai/mcp_info 的 backend_url），再用 browser_* 操作——工具界面就是那个网页，AI 浏览器能完整打开它。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "expression": {"type": "string", "description": "JS 表达式（支持 await）"},
                "max_len": {"type": "integer", "default": 4000, "description": "返回截断上限字符"},
            },
            "required": ["expression"],
        },
    },
    {
        "name": "devtools_console",
        "description": "DevTools：读 AI 浏览器网页的 console 历史（含未捕获异常，环形 200 条）。可加 live_seconds 实时订阅窗口。报错定位首选。\n\n【唯一通道】所有 CDP 操作都走 AI 浏览器，没有 target 参数了。要操作**工具自己的界面**：先 browser_navigate 到 http://127.0.0.1:<后端端口>/（端口 = endpoint.json 的 port，或 GET /api/ai/mcp_info 的 backend_url），再用 browser_* 操作——工具界面就是那个网页，AI 浏览器能完整打开它。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tail": {"type": "integer", "default": 50, "description": "取最近 N 条"},
                "level": {"type": "string", "enum": ["all", "error", "warn"], "default": "all"},
                "live_seconds": {"type": "number", "default": 0, "description": ">0 时追加实时订阅窗口（秒，≤30）"},
            },
        },
    },
    {
        "name": "devtools_screenshot",
        "description": "DevTools：截取 AI 浏览器当前画面，保存 PNG 到用户数据目录并返回绝对路径（用 Read 查看）。截图含真实内容，注意敏感信息。\n\n【唯一通道】所有 CDP 操作都走 AI 浏览器，没有 target 参数了。要操作**工具自己的界面**：先 browser_navigate 到 http://127.0.0.1:<后端端口>/（端口 = endpoint.json 的 port，或 GET /api/ai/mcp_info 的 backend_url），再用 browser_* 操作——工具界面就是那个网页，AI 浏览器能完整打开它。",
        "inputSchema": {"type": "object", "properties": {
        }},
    },
    {
        "name": "devtools_network",
        "description": "DevTools：汇总 AI 浏览器网页的网络请求（状态/方法/URL/类型/大小；失败与 4xx/5xx 全列，其余按序最多 40 行，不返回 body）。返回最近 N 秒已捕获的请求（先触发动作再调）。\n\n【唯一通道】所有 CDP 操作都走 AI 浏览器，没有 target 参数了。要操作**工具自己的界面**：先 browser_navigate 到 http://127.0.0.1:<后端端口>/（端口 = endpoint.json 的 port，或 GET /api/ai/mcp_info 的 backend_url），再用 browser_* 操作——工具界面就是那个网页，AI 浏览器能完整打开它。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "seconds": {"type": "number", "default": 5, "description": "监听窗口秒数（1-30）"},
                "filter": {"type": "string", "description": "URL 子串过滤（可选）"},
            },
        },
    },
    # ---- AI 浏览器：可见的受控网页，显示在 AI 会话右侧分屏 ----
    {
        "name": "browser_navigate",
        "description": "AI 浏览器：打开网址。页面显示在前端控制台 AI 会话右侧的分屏里（用户能看着你操作），第一次调用会自动展开。等加载完成后返回最终网址与标题。",
        "inputSchema": {"type": "object", "properties": {
            "url": {"type": "string", "description": "http/https 网址"},
            "timeout": {"type": "number", "default": 10, "minimum": 1, "maximum": 60,
                        "description": "等加载完成的秒数上限（1–60；超时不报错，照常返回）"},
        }, "required": ["url"]},
    },
    {
        "name": "browser_snapshot",
        "description": "AI 浏览器：取页面的文本快照——页面里有什么（标题、文字、能操作的东西）按层级列出，能操作的（按钮、链接、输入框、勾选框、下拉框、标签页…）各带一个引用号 [ref=eN]，带当前状态（禁用、已勾选、已展开、当前的值）。了解页面用它，不要靠截图（截图又慢又费）。之后的 browser_click / browser_type / browser_press / browser_hover / browser_scroll / browser_select / browser_check / browser_drag 用 ref 指元素，不用猜 CSS 选择器。页面变了（点了之后、跳转之后）就重新取一份，旧引用会失效。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "browser_click",
        "description": "AI 浏览器：点击。给快照里的引用号 ref（推荐）：会先等这个元素真的能点——看得见、没禁用、不在动、没被别的东西盖住——最多等 3 秒，好了立刻点，等不到就报错说明卡在哪。报错时别原样重试，先重新 browser_snapshot 看页面现在什么样。画布、地图这类快照里没有节点的界面才给 x/y 坐标（直接发，不等）。",
        "inputSchema": {"type": "object", "properties": {
            "ref": {"type": "string", "description": "快照里的引用号（如 e12），推荐"},
            "x": {"type": "number", "description": "视口内 x 坐标（CSS 像素），没有节点可指时才用"},
            "y": {"type": "number", "description": "视口内 y 坐标（CSS 像素）"},
            "button": {"type": "string", "enum": ["left", "right"], "default": "left"},
            "double": {"type": "boolean", "default": False, "description": "双击"},
        }},
    },
    {
        "name": "browser_type",
        "description": "AI 浏览器：往输入框里输一段文字。给快照里的引用号 ref：光标放进那个输入框（不点开控件自带的弹出层），默认先清空原内容；不给就输给当前有焦点的元素。整段一次输完；文字里的换行处按回车；enter=true 时末尾再按一次回车。slow=true 才逐字键入（用户能看到打字过程，但慢得多）。",
        "inputSchema": {"type": "object", "properties": {
            "text": {"type": "string", "description": "要输入的文本（换行处会按回车）"},
            "ref": {"type": "string", "description": "快照里输入框的引用号（如 e3）"},
            "clear": {"type": "boolean", "default": True, "description": "输入前是否清空原内容（给了 ref 时生效）"},
            "enter": {"type": "boolean", "default": False, "description": "输完是否按回车"},
            "slow": {"type": "boolean", "default": False, "description": "逐字键入（演示用；默认整段即时）"},
        }, "required": ["text"]},
    },
    {
        "name": "browser_hover",
        "description": "AI 浏览器：把鼠标悬停到元素上（弹出菜单、提示这类）。给快照里的引用号 ref（等它不在动、没被盖住再悬停），或 x/y 坐标。",
        "inputSchema": {"type": "object", "properties": {
            "ref": {"type": "string", "description": "快照里的引用号"},
            "x": {"type": "number", "description": "视口内 x 坐标"},
            "y": {"type": "number", "description": "视口内 y 坐标"},
        }},
    },
    {
        "name": "browser_scroll",
        "description": "AI 浏览器：滚动。给快照里的引用号 ref 就把那个元素滚进视野；否则按 dx、dy 滚（像素，向下、向右为正；都不给时向下 600），落点默认视口中心，可用 x/y 指定。",
        "inputSchema": {"type": "object", "properties": {
            "ref": {"type": "string", "description": "快照里要滚进视野的元素的引用号"},
            "dx": {"type": "number", "description": "横向滚动像素（向右为正）"},
            "dy": {"type": "number", "description": "纵向滚动像素（向下为正）"},
            "x": {"type": "number", "description": "滚轮落点的 x 坐标（默认视口中心）"},
            "y": {"type": "number", "description": "滚轮落点的 y 坐标（默认视口中心）"},
        }},
    },
    {
        "name": "browser_select",
        "description": "AI 浏览器：下拉框选一项。给快照里下拉框的引用号 ref，按选项的值 value 或显示的文字 label 选。",
        "inputSchema": {"type": "object", "properties": {
            "ref": {"type": "string", "description": "快照里下拉框的引用号"},
            "value": {"type": "string", "description": "选项的值"},
            "label": {"type": "string", "description": "选项显示的文字"},
        }, "required": ["ref"]},
    },
    {
        "name": "browser_press",
        "description": "AI 浏览器：按键。如 Enter、Tab、Escape、ArrowDown、Control+a、Shift+Tab。给 ref 就先聚焦那个元素再按（并确认焦点没被抢走）；不给就按给当前有焦点的元素。",
        "inputSchema": {"type": "object", "properties": {
            "key": {"type": "string", "description": "按键或组合键，修饰键在前、加号连接"},
            "ref": {"type": "string", "description": "快照里元素的引用号（先聚焦它再按）"},
        }, "required": ["key"]},
    },
    {
        "name": "browser_wait",
        "description": "AI 浏览器：等一个条件成立，默认最多等 3 秒（timeout 最多 10）：text（页面上出现这段文字）、text_gone（这段文字消失）、url（网址变成它，带 * 当通配）、load（不再加载中）、loaded（加载完）。页面异步加载、点了之后等结果用它。只给 ms 是固定等待——没有可观察的条件时才用。等不到会报错并说明等的是什么，这时用 browser_snapshot 看页面现在什么样，别干等。",
        "inputSchema": {"type": "object", "properties": {
            "text": {"type": "string", "description": "等页面上出现这段文字"},
            "text_gone": {"type": "string", "description": "等这段文字从页面上消失"},
            "url": {"type": "string", "description": "等网址变成它（带 * 当通配）"},
            "load": {"type": "boolean", "description": "等页面不再加载中"},
            "loaded": {"type": "boolean", "description": "等页面加载完"},
            "ms": {"type": "integer", "description": "固定等待的毫秒数（最后手段，上限 10000）"},
            "timeout": {"type": "number", "default": 3, "minimum": 0.1, "maximum": 10,
                        "description": "最多等多少秒（默认 3，上限 10）"},
        }},
    },
    {
        "name": "browser_screenshot",
        "description": "AI 浏览器：截图，图直接回给你（同时保存 PNG 到用户数据目录 ai_browser/）。只在要看布局、样式，或目标不在快照里（画布、自绘控件）时才截——了解页面内容用 browser_snapshot。full=true 截整个页面。截图含页面真实内容，注意敏感信息。",
        "inputSchema": {"type": "object", "properties": {
            "full": {"type": "boolean", "default": False, "description": "是否截整个页面（含视口外）"},
        }},
    },
    {
        "name": "browser_eval",
        "description": "AI 浏览器：在当前网页里执行任意 JS 表达式（支持 await/Promise），返回 JSON 化结果。读页面状态、取数据用；点击和输入优先用 browser_click / browser_type（有可见操作）。",
        "inputSchema": {"type": "object", "properties": {
            "expression": {"type": "string", "description": "JS 表达式（支持 await）"},
            "max_len": {"type": "integer", "default": 4000, "description": "返回截断上限字符"},
        }, "required": ["expression"]},
    },
    {
        "name": "browser_check",
        "description": "AI 浏览器：把勾选框 / 单选 / 开关弄成指定的状态（checked，默认 true=勾上）。已经是那样就不点；点了之后回读状态，没变过去就报错——不会报一个假的成功。",
        "inputSchema": {"type": "object", "properties": {
            "ref": {"type": "string", "description": "快照里勾选框的引用号"},
            "checked": {"type": "boolean", "default": True, "description": "true=勾上，false=取消勾选"},
        }, "required": ["ref"]},
    },
    {
        "name": "browser_drag",
        "description": "AI 浏览器：按住一个元素拖到另一个位置。起点给引用号 ref；终点给 to_x / to_y 坐标，或另一个元素的引用号 to_ref。",
        "inputSchema": {"type": "object", "properties": {
            "ref": {"type": "string", "description": "快照里拖起点的引用号"},
            "to_ref": {"type": "string", "description": "终点元素的引用号"},
            "to_x": {"type": "number", "description": "终点的 x 坐标"},
            "to_y": {"type": "number", "description": "终点的 y 坐标"},
        }, "required": ["ref"]},
    },
    {
        "name": "browser_script",
        "description": (
            "AI 浏览器：交一段 JS 一次跑完多步流程，省掉每步一个来回。多步都用它——短序列、带判断 / 循环 / "
            "取数 / 断言的都算；一步一看、排障才用单步工具。脚本是函数体写法：可以顶层 await、顶层 return，"
            "return 的值原样回给你。全局只有 page、console.*、log()、assert(cond, msg)、assert.equal(a, b, msg)；"
            "不在网页里跑（没有 document）：读页面用 evaluate，看结构用 page.snapshot()。\n"
            "选择器（Playwright 写法）：css（默认）、text=、role=button[name=\"登录\"]、id=、label=、placeholder=、"
            "alt=、title=、data-testid=，>> 串联；ref=e12 是快照里的引用号。除 count() / all* 外匹配到多个即报 strict 错。\n"
            "page：goto(url,{waitUntil:'domcontentloaded'|'load'|'commit',timeout})、back()、forward()、reload()、"
            "url()、title()、snapshot()、evaluate(fn|表达式, arg)、console()、network()、downloads()、"
            "screenshot({full})、waitForSelector(sel,{state,timeout})、waitForURL(url,{timeout})、"
            "waitForLoadState('load'|'domcontentloaded')、waitForFunction(fn,arg,{timeout})、waitForTimeout(ms)、"
            "mouse.click/move/wheel、keyboard.press/type/insertText、drag(from,to)。\n"
            "定位器：page.locator(sel)、getByRole(role,{name,exact})、getByText、getByLabel、getByPlaceholder、"
            "getByAltText、getByTitle、getByTestId；页级快捷 page.click / fill / press / hover / check / selectOption"
            "(sel, …) 等同 locator(sel).xxx()。定位器方法：click({button,double,timeout})、dblclick、fill(text)、"
            "type(text)、press(key)、check、uncheck、setChecked、selectOption(值|{value,label,index})、hover、"
            "scrollIntoViewIfNeeded、dragTo；count()、allTextContents()、allInnerTexts()、textContent()、innerText()、"
            "getAttribute(name)、inputValue()、isChecked()、isEnabled()、isVisible()、evaluate(fn,arg)、"
            "evaluateAll(fn)；filter({hasText,has,hasNot,visible})、first()、last()、nth(i)、locator(sel)、"
            "waitFor({state,timeout})。mouse.wheel(dx,dy) 滚在鼠标最近一次所在的位置。\n"
            "每个动作与读取默认等 3 秒（timeout 至多 30 秒），都压在脚本总预算之内；失败抛的错带 e.code"
            "（timeout / strict / not-found / disabled / blocked / nav…），可以 try/catch。一次调用默认 120 秒、"
            "最多 400 条动作；超时会带着已完成的步骤与日志停下，页面不回滚。失败时结果自动带一份失败现场"
            "（页面快照前 60 行）。\n"
            "例：await page.goto('https://x/'); return await page.snapshot();\n"
            "例：await page.getByRole('button', { name: '登录' }).click(); await page.waitForURL('**/home', "
            "{ timeout: 15000 }); return await page.title();\n"
            "例：return await page.locator('table tbody tr').evaluateAll(trs => trs.map(tr => tr.innerText));\n"
            "完整用法、定位器纪律、GUI 黑盒测试做法与已知限制见技能 fc-ai-browser。"),
        "inputSchema": {"type": "object", "properties": {
            "script": {"type": "string", "description": "JS 脚本（函数体写法，可顶层 await / return；上限 64 KB）"},
            "timeout": {"type": "number", "default": 120, "minimum": 5, "maximum": 300,
                        "description": "整段脚本的总预算（秒，默认 120，上限 300）"},
            "max_len": {"type": "integer", "default": 4000, "minimum": 500, "maximum": 20000,
                        "description": "return 值的截断上限（字符）"},
        }, "required": ["script"]},
    },
    {
        "name": "browser_console",
        "description": "AI 浏览器：读网页 console 历史（含未捕获异常，环形 200 条）。可加 live_seconds 追加实时订阅窗口。报错定位首选。",
        "inputSchema": {"type": "object", "properties": {
            "tail": {"type": "integer", "default": 50, "description": "取最近 N 条"},
            "level": {"type": "string", "enum": ["all", "error", "warn"], "default": "all"},
            "live_seconds": {"type": "number", "default": 0, "description": ">0 时追加实时订阅窗口（秒，上限 30）"},
        }},
    },
    {
        "name": "browser_network",
        "description": "AI 浏览器：汇总网页最近 N 秒内的网络请求（状态/方法/URL/类型/大小；失败与 4xx/5xx 全列，不返回 body）。立即返回——先触发动作再调它。",
        "inputSchema": {"type": "object", "properties": {
            "seconds": {"type": "integer", "default": 10, "description": "回看最近多少秒（上限 300）"},
            "filter": {"type": "string", "description": "URL 子串过滤（可选）"},
        }},
    },
    {
        "name": "browser_downloads",
        "description": "AI 浏览器：查看下载记录（状态 / 大小 / 真实保存路径）。在 AI 浏览器里点下载不会弹保存窗口：文件自动存进下载目录（默认 数据目录\\download，用户可在设置里改）。触发下载后用它拿结果——不要凭页面文案推断文件存到了哪。",
        "inputSchema": {"type": "object", "properties": {
            "wait": {"type": "number", "default": 0, "minimum": 0, "maximum": 60,
                     "description": "有下载正在进行时最多等它多少秒（上限 60）"},
        }},
    },
    {
        "name": "browser_back",
        "description": "AI 浏览器：后退一页。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "browser_forward",
        "description": "AI 浏览器：前进一页。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "browser_reload",
        "description": "AI 浏览器：重新加载当前页。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_script",
        "description": "代码执行模式：把一段 Python 脚本交给工具在独立子进程里运行（超时 180 秒，可传 timeout）。"
                       "脚本里用 term.* 调终端/日志/TFTP 能力、api.get/post 调任意后端接口，可写循环、等待、正则、"
                       "条件分支、断言，只把最终结论放进 result 回给你——比反复单步调工具省 token、少往返。\n"
                       "可用名字：term.observe(n=50)、term.list_ports()、term.connect_serial(port, baud=115200)、"
                       "term.connect_ssh(host, username, password=None, key_path=None, port=22)、"
                       "term.send_command(port_id, cmd, wait=2.0)、term.send_raw(port_id, bytes)、"
                       "term.send_burst(port_id, steps)、term.get_buffer(port_id, n=200)、term.disconnect(port_id)、"
                       "term.list_open_logs()、term.read_log(path, offset=0, limit=200)、term.log_count(path)、"
                       "term.search_log(path, query, limit=500, offset=0)、term.compare_files(a, b)、"
                       "term.diff_logs(a, b, mode='summary', context=2)、term.tftp_status()/tftp_start()/tftp_stop()/tftp_set_dir(root_dir)、"
                       "api.get(path, params=None)、api.post(path, body=None)、sleep(seconds)、re、json、os、time。\n"
                       "终端操作（connect_*/send_*/get_buffer 后）会自动在 AI 会话右侧分屏弹出同屏终端，用户能看着你操作。\n"
                       "示例：j = term.send_command('COM3', 'ls /tmp', wait=1.0); text = '\\n'.join(x['text'] for x in j['response']); "
                       "result = {'hits': re.findall(r'huge\\S+', text)}",
        "inputSchema": {
            "type": "object",
            "properties": {
                "script": {"type": "string", "description": "要运行的 Python 脚本源码"},
                "timeout": {"type": "integer", "description": "超时秒数（默认 180，最大 600）"},
            },
            "required": ["script"],
        },
    },
]


_RETRY_SAFE_TOOLS = {
    # URLError 重试白名单——只读/幂等工具。connect_*/send_*/
    # tftp_*/disconnect 均有副作用，重试会二次执行（burst 双发/重复握手）
    # devtools_eval 不进——它执行任意 JS（点击/提交/改 DOM），
    # 断连重试=副作用二次执行，与其余 devtools_* 只读族不同类
    "observe", "list_ports", "get_buffer", "read_log", "search_log",
    "list_open_logs", "compare_files", "diff_logs", "tftp_status",
    "devtools_console",
    "devtools_network", "devtools_screenshot",
    # AI 浏览器只读族（eval/click/type/导航类有副作用，不进）
    "browser_screenshot", "browser_snapshot",
    "browser_console", "browser_network", "browser_downloads",
    # 文档工具：只读族进白名单。
    # **open_document / show_in_viewer 不进**——重复调用结果虽然一样，但每次
    # 都会让前端动作一次（切标签、滚页面、弹说明条），用户能看见重复动作。
    "search_document", "read_document", "get_view", "doc_tools_status",
}


def _dispatch(url, name, args):
    """分发工具调用。返回字符串结果。"""
    # 缺必填参数时给出明确提示，而非抛 KeyError（AI 偶尔会漏参数）
    def need(key):
        v = args.get(key)
        if v is None:
            raise ValueError(f"缺少必填参数 '{key}'")
        return v
    if name == "observe":
        return tool_observe(url, args.get("n", 50))
    if name == "list_ports":
        return tool_list_ports(url)
    if name == "connect_serial":
        return tool_connect_serial(url, need("port"), args.get("baud", 115200))
    if name == "connect_ssh":
        return tool_connect_ssh(url, need("host"), need("username"),
                                args.get("password"), args.get("key_path"), args.get("port", 22))
    if name == "send_command":
        return tool_send_command(url, need("port_id"), need("cmd"), args.get("wait", 2.0))
    if name == "send_raw":
        return tool_send_raw(url, need("port_id"), need("bytes"))
    if name == "send_burst":
        return tool_send_burst(url, need("port_id"), need("steps"))
    if name == "get_buffer":
        return tool_get_buffer(url, need("port_id"), args.get("n", 200))
    if name == "list_open_logs":
        return tool_list_open_logs(url)
    if name == "read_log":
        return tool_read_log(url, need("path"), args.get("offset", 0), args.get("limit", 200))
    if name == "search_log":
        return tool_search_log(url, need("path"), need("query"), args.get("limit", 500), args.get("offset", 0))
    if name == "compare_files":
        return tool_compare_files(url, need("a"), need("b"))
    if name == "diff_logs":
        return tool_diff_logs(url, need("a"), need("b"), args.get("mode", "summary"), args.get("context", 2))
    if name == "disconnect":
        return tool_disconnect(url, need("port_id"))
    if name == "run_script":
        return tool_run_script(url, need("script"), args.get("timeout", _RUN_SCRIPT_TIMEOUT))
    if name == "tftp_status":
        return tool_tftp_status(url)
    if name == "tftp_start":
        return tool_tftp_start(url, args.get("root_dir"))
    if name == "tftp_stop":
        return tool_tftp_stop(url)
    if name == "tftp_set_dir":
        return tool_tftp_set_dir(url, need("root_dir"))
    if name == "devtools_eval":
        return tool_devtools_eval(url, args)
    if name == "devtools_console":
        return tool_devtools_console(url, args)
    if name == "devtools_screenshot":
        return tool_devtools_screenshot(url, args)
    if name == "devtools_network":
        return tool_devtools_network(url, args)
    # AI 浏览器
    if name == "browser_navigate":
        return tool_browser_navigate(url, args)
    if name == "browser_snapshot":
        return tool_browser_snapshot(url, args)
    if name == "browser_click":
        return tool_browser_click(url, args)
    if name == "browser_hover":
        return tool_browser_hover(url, args)
    if name == "browser_scroll":
        return tool_browser_scroll(url, args)
    if name == "browser_select":
        return tool_browser_select(url, args)
    if name == "browser_type":
        return tool_browser_type(url, args)
    if name == "browser_press":
        return tool_browser_press(url, args)
    if name == "browser_wait":
        return tool_browser_wait(url, args)
    if name == "browser_screenshot":
        return tool_browser_screenshot(url, args)
    if name == "browser_eval":
        return tool_browser_eval(url, args)
    if name == "browser_check":
        return tool_browser_check(url, args)
    if name == "browser_drag":
        return tool_browser_drag(url, args)
    if name == "browser_script":
        return tool_browser_script(url, args)
    if name == "browser_console":
        return tool_browser_console(url, args)
    if name == "browser_network":
        return tool_browser_network(url, args)
    if name == "browser_downloads":
        return tool_browser_downloads(url, args)
    if name == "browser_back":
        return tool_browser_back(url, args)
    if name == "browser_forward":
        return tool_browser_forward(url, args)
    if name == "browser_reload":
        return tool_browser_reload(url, args)
    # 文档工具
    if name == "open_document":
        return tool_open_document(url, args)
    if name == "show_in_viewer":
        return tool_show_in_viewer(url, args)
    if name == "search_document":
        return tool_search_document(url, args)
    if name == "read_document":
        return tool_read_document(url, args)
    if name == "get_view":
        return tool_get_view(url, args)
    if name == "doc_tools_status":
        return tool_doc_tools_status(url, args)
    return f"未知工具: {name}"


def _send(msg):
    """写一条 JSON-RPC 消息到 stdout（以换行分隔）。页面文本里被截断的 emoji 之类带着孤代理字符，
    照原样按 UTF-8 写会抛异常、整条结果丢失：写出前把它们换成「?」。"""
    sys.stdout.write(_utf8_text(json.dumps(msg, ensure_ascii=False)) + "\n")
    sys.stdout.flush()


def _utf8_text(s):
    """能按 UTF-8 写出去的文本：孤代理字符（不成对的 U+D800–U+DFFF）换成「?」，其余原样。"""
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:
        return s.encode("utf-8", "replace").decode("utf-8")
    return s


def _result(text):
    """把工具返回的文本包成 MCP content result。带图的（_WithImage）每张图另成一块图片内容。"""
    if isinstance(text, _WithImage):
        out = [{"type": "text", "text": text.text}]
        for data, mime in text.images:
            if data:
                out.append({"type": "image", "data": data, "mimeType": mime})
        return {"content": out}
    return {"content": [{"type": "text", "text": str(text)}]}


class _BackendError(Exception):
    """后端明确返回 4xx/5xx（HTTPError）：错误信息直接作为工具结果，不触发瞬断重试。"""


def _httperr_msg(e):
    """从 HTTPError 响应体提取 err 字段（server.py 已做中文错误分类）。"""
    try:
        body = e.read().decode("utf-8", errors="replace")
        try:
            j = json.loads(body)
            return j.get("err") or body
        except Exception:
            return body
    except Exception:
        return str(e)


def main():
    """MCP stdio 主循环。处理 initialize / tools/list / tools/call。"""
    # Windows 默认 stdout 为系统 ANSI/GBK 编码，json.dumps(ensure_ascii=False) 遇到
    # © 等非 GBK 字符会抛 UnicodeEncodeError，导致工具返回值丢失。统一重配为 utf-8。
    # stdin 同理必须重配：Claude Code 按 MCP stdio 规范写 UTF-8 JSON，stdin 保持
    # GBK 会把中文/emoji 参数解码成乱码+孤立代理字符（\udcad），下游编码必炸。
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass
    # 懒发现后端：第一次工具调用时才 ensure，避免 MCP 启动就阻塞
    _url_cache = [None]
    _url_ok_at = [0.0]

    def get_url():
        # 探活是一次 HTTP 往返，每次工具调用前都探是固定开销：后端刚探过是活的，一分钟内不再探。
        # 这期间它真断了，工具本体那一次请求会报出来，缓存随之失效（下面的 URLError 分支）
        u = _url_cache[0]
        if u and (time.time() - _url_ok_at[0] < 60.0 or _alive(u, timeout=0.8)):
            _url_ok_at[0] = time.time()
            return u
        url, _ = _ensure_backend()
        _url_cache[0] = url
        _url_ok_at[0] = time.time() if url else 0.0
        return url

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        # 通知（无 id）不回响应
        if req_id is None:
            continue

        if method == "initialize":
            _send({
                "jsonrpc": "2.0", "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "serial-console-pro", "version": APP_VERSION},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": _TOOLS}})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            ok = True
            url = None  # 预初始化，防止 get_url() 抛异常时下方上报引用未定义变量
            try:
                url = get_url()
                if not url:
                    _send({"jsonrpc": "2.0", "id": req_id,
                           "result": _result(f"前端控制台 v{APP_VERSION} 未运行，且自动拉起失败。请手动启动工具后重试。")})
                    continue
                try:
                    result = _dispatch(url, name, args)
                except urllib.error.HTTPError as e:
                    # 后端明确返回 4xx/5xx（密码错/文件不存在/重复 disconnect 等）：
                    # 错误信息直接作为工具结果——server.py 已做中文错误分类。
                    # HTTPError 是 URLError 子类，不能落入下方「瞬断重试」分支：
                    # 重试会把 connect_ssh 这类非幂等调用重复一次完整握手，
                    # 且最终误报「工具可能已关闭」误导 AI 去拉起桌面 app。
                    raise _BackendError(_httperr_msg(e)) from None
                except urllib.error.URLError:
                    # 后端可能刚重启/瞬断（连接拒绝/超时等，非 HTTP 状态错误）：失效缓存，重新发现后端并重试一次
                    # 仅重试只读工具——URLError 也覆盖
                    # 「请求已达、响应丢失」形态，connect_ssh/send_burst 这类
                    # 非幂等调用重试=串口时间线二次发送/重复握手
                    if name not in _RETRY_SAFE_TOOLS:
                        raise
                    _url_cache[0] = None
                    url = get_url()
                    if not url:
                        raise
                    try:
                        result = _dispatch(url, name, args)
                    except urllib.error.HTTPError as e:
                        raise _BackendError(_httperr_msg(e)) from None
                _send({"jsonrpc": "2.0", "id": req_id, "result": _result(result)})
            except _BackendError as e:
                ok = False
                _send({"jsonrpc": "2.0", "id": req_id, "result": _result(f"后端返回错误: {e}")})
            except urllib.error.URLError as e:
                ok = False
                _send({"jsonrpc": "2.0", "id": req_id,
                       "result": _result(f"后端通信失败: {e}（工具可能已关闭，重试会自动拉起）")})
                _url_cache[0] = None  # 失效缓存，下次重新发现
            except Exception as e:
                ok = False
                _send({"jsonrpc": "2.0", "id": req_id,
                       "result": {"content": [{"type": "text", "text": f"工具执行异常: {e}"}], "isError": True}})
            # 上报调用记录给后端（前端 MCP 状态面板展示）。放后台线程：主循环是单线程的，这一趟
            # HTTP 往返原先排在每次工具调用的后面，模型等的结果被它拖住
            if url:
                _report(url, name, args, ok)
        else:
            _send({"jsonrpc": "2.0", "id": req_id,
                   "error": {"code": -32601, "message": f"method not found: {method}"}})


if __name__ == "__main__":
    main()
