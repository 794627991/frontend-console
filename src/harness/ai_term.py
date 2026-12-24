# -*- coding: utf-8 -*-
r"""AI 同屏终端（Flask Blueprint 路由 /api/ai_term/*）——AI 操作串口/SSH/Telnet/本地终端时，
对应的连接显示在 AI 会话右侧分屏里，用户看得见 AI 做了什么，也可直接接管输入（同一条后端连接）。

需求来源（用户原话）：「AI操作ssh或者串口等终端时，在侧边打开让我看到……类似AI浏览器，要同屏，
它操作啥我就能看到啥，如果我已经打开，就是同步映射一下，如果是我没打开的，那就直接在侧边和终端里
同步打开……前端同步出来还不够，AI同屏的侧边也要同步」；对齐拍板：分屏里可接管输入、左侧终端 tab
在后台建出不切走（与 AI 浏览器同款）、AI 建连/首次操作就弹出、串口/SSH/Telnet 与本地终端都覆盖。

链路：
  1. AI 调 MCP 的终端工具（connect_* / send_* / get_buffer）或 run_script 里的同名函数 →
     MCP 进程带 X-MCP-Parent 打到本模块的 /api/ai_term/show；本模块认出发起的会话
     （复用 ai_browser 的认会话号），推 ui_action: ai_term_open（带会话号、port_id、左边 tab 要的 meta）；
  2. 前端只在自己的会话发起时切到 AI 会话页、展开分屏、建「终端 · 端口」伪 tab——别的会话发起的，
     照旧在后台建出左侧终端 tab（不切走），但不在当前会话的分屏里弹；
  3. 分屏伪 tab 里的 xterm 直连后端同一个连接（读缓冲 /api/buffer 打底 + 共用合并流 /api/stream
     的 raw 帧、键盘输入走 /api/send_raw），与左侧终端 tab 看到的是同一条连接；左侧 tab 若不存在，
     推送里带 meta（kind / label / baud / host / user / shell / cwd / gen），前端后台 buildTerminal
     不切走。

取舍：
  - 不是壳形态（纯浏览器）也能用：分屏终端本身不依赖壳；
  - 推送失败不挡 AI 调用：终端工具的 HTTP 结果照常返回，推送只是加一条 ui_action；
  - 同一连接、同样身份、上次推送还没被前端关掉（/forget）时不再重推——AI 每发一条命令都广播
    一帧 ui_action 没有意义，前端已经在显示同一条连接时并无新信息。
"""
import json
import threading

from flask import Blueprint, jsonify, request

from src import app_state as _st
from src.app_state import _broadcast_to_ai

ai_term_bp = Blueprint("ai_term", __name__)

# 推送去重表：(port_id, 发起会话号) → {"key": 连接身份串, "tid": 伪 tab 号, "meta": 连接身份}。
# 前端用户亲手关掉分屏终端时 POST /forget 清掉对应条目，下次再操作同一连接就重新弹。
_insured = {}
_insured_lock = threading.Lock()


def _request_sid():
    """这次请求是哪个会话的 AI 发起的：与 AI 浏览器同一套认法（同域，函数内 import 避开
    模块求值顺序），认不出返回空串。"""
    try:
        from . import ai_browser as _aibr
        return _aibr._request_sid()
    except Exception:
        return ""


def _ui(action, sid="", **kw):
    """推一条 ui_action 到 /api/ai/stream。action 是字面量（跨语言契约守卫按它核对）。"""
    d = {"kind": "ui_action", "action": action}
    d.update(kw)
    if sid:
        d["sid"] = sid
    try:
        _broadcast_to_ai(d)
    except Exception:
        pass


def _need_port(port_id):
    with _st._ports_lock:
        return _st._ports.get(port_id)


def _conn_meta(p, port_id):
    """推给前端的连接身份（与侧栏 buildTerminal 的 meta 同形）。"""
    kind = getattr(p, "kind", "serial") or "serial"
    meta = {"kind": kind, "gen": getattr(p, "gen", None)}
    if kind == "serial":
        meta["label"] = port_id
        meta["baud"] = getattr(p, "baud", None)
    elif kind == "ssh":
        dup = port_id.rsplit("#", 1)[-1] if "#" in port_id else ""
        meta["label"] = "%s@%s" % (getattr(p, "username", "") or "", getattr(p, "host", "") or "")
        if dup:
            meta["label"] += " ·" + dup
        meta["host"] = getattr(p, "host", "")
        meta["user"] = getattr(p, "username", "")
    elif kind == "telnet":
        dup = port_id.rsplit("#", 1)[-1] if "#" in port_id else ""
        meta["label"] = "%s:%s" % (getattr(p, "host", "") or "", getattr(p, "telnet_port", 23))
        if dup:
            meta["label"] += " ·" + dup
        meta["host"] = getattr(p, "host", "")
    elif kind == "shell":
        m = port_id.rsplit(":", 1)
        dup = m[1] if len(m) == 2 and m[1].isdigit() and int(m[1]) > 1 else ""   # 首开 shell:cmd:1 不带序号（与侧栏一致）
        meta["label"] = (getattr(p, "shell_name", "") or "终端") + (" ·" + dup if dup else "")
        meta["shell"] = getattr(p, "shell_key", "")
        meta["cwd"] = getattr(p, "cwd", "")
    return meta


def show_for(port_id, sid="", force=False):
    """让前端把这条连接在 AI 会话右侧分屏里显示出来（同屏）。

    sid 是发起的会话号；空串=认不出（前端照旧弹给当前正在看的会话）。force=True 忽略去重
    （比如用户手动点名要再看一次）。返回 (shown, tid)。"""
    if not port_id:
        return False, ""
    p = _need_port(port_id)
    if p is None:
        return False, ""
    meta = _conn_meta(p, port_id)
    key = json.dumps([port_id, sid or "", meta], sort_keys=True, ensure_ascii=False)
    mk = (port_id, sid or "")      # 按 (连接, 发起会话) 分记：两个会话先后操作同一连接各弹各的
    with _insured_lock:
        old = _insured.get(mk)
        if not force and old and old.get("key") == key:
            return False, old.get("tid") or ""
        tid = "__aiterm__%s__%s" % (port_id, (sid or "")[:8])
        _insured[mk] = {"key": key, "tid": tid, "meta": meta}
    _ui("ai_term_open", sid, port_id=port_id, tid=tid, meta=meta)
    return True, tid


# ---- 路由 ----
@ai_term_bp.route("/api/ai_term/show", methods=["POST"])
def ai_term_show():
    """MCP 终端工具操作一条连接后调：{port_id, force?} → 推 ai_term_open（或已在显示不重推）。
    认出发起的会话号靠请求头 X-MCP-Parent（与 AI 浏览器同一套）。连接不存在不算 500，
    回 {ok: False, err}，调用方只把它当「没弹成」——不挡终端操作本身。"""
    data = request.get_json(force=True, silent=True) or {}
    port_id = str(data.get("port_id") or "").strip()
    if not port_id:
        return jsonify({"ok": False, "err": "need port_id"})
    if _need_port(port_id) is None:
        return jsonify({"ok": False, "err": "连接不存在"})
    sid = _request_sid()
    shown, tid = show_for(port_id, sid, force=bool(data.get("force")))
    return jsonify({"ok": True, "shown": shown, "tid": tid})


@ai_term_bp.route("/api/ai_term/forget", methods=["POST"])
def ai_term_forget():
    """前端用户亲手关掉分屏终端时回报，清掉去重条目，方便下次同一连接再操作时重新弹。
    {port_id} 清一条；不带 port_id 清全部。"""
    data = request.get_json(force=True, silent=True) or {}
    port_id = str(data.get("port_id") or "").strip()
    with _insured_lock:
        if port_id:
            for k in [k for k in _insured if k[0] == port_id]:
                del _insured[k]
        else:
            _insured.clear()
    return jsonify({"ok": True})
