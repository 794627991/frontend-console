# -*- coding: utf-8 -*-
"""harness.routes —— harness 会话的 HTTP 路由（/api/harness/*）：连接与发送、回退与救援、上下文与模型、子代理投影与回放、技能与附件。"""
import base64
import contextlib
import json
import os
import re
import tempfile
import threading
import time
import uuid
from flask import Blueprint, Response, jsonify, request, send_file, send_from_directory
import logging
log = logging.getLogger(__name__)
from .. import app_state as _st
from src.harness.claude_conn import _humanize_claude_error
from .lifecycle import _ensure_gc, _get_or_create
from .consts import _SKILL_ZH_FILE, _UPLOAD_DIR, _UPLOAD_MAX, _sessions, _sessions_lock
from .meta import _meta, _meta_load, _meta_lock, _meta_save, _meta_tombstones
from .models import available_models
from .session import HarnessSession, _profile_for_conn, _session_ctx_used, _session_ctx_window
from .transcript import (_dln_inject, _rewind_mark, _subagent_transcript_candidates,
                         transcript_lines)
from .zcode_launch_cfg import SUBAGENT_STATE_REVISION as _zlc_REV
from .zcode_launch_cfg import THOUGHT_LEVELS as _THOUGHT_LEVELS
from src.core import capability as _cap


# ---------------------------------------------------------------------------
# Blueprint 路由（/api/harness/*）
# ---------------------------------------------------------------------------
harness_bp = Blueprint("harness", "src.claude_harness", url_prefix="/api/harness")  # import_name 写死旧值，别改


@harness_bp.route("/connect", methods=["POST"])
def harness_connect():
    """新建/复活会话。body: {sid?, model?, cwd?}。
    sid 缺省=新会话；带 sid=切回（内存对象复活或从元数据重建）。"""
    data = request.get_json(force=True, silent=True) or {}
    sid = (data.get("sid") or "").strip()
    model = (data.get("model") or "").strip() or None
    cwd = (data.get("cwd") or "").strip() or os.path.expanduser("~")
    if not os.path.isdir(cwd):
        return jsonify({"ok": False, "err": "目录不存在：%s" % cwd}), 400
    _ensure_gc()
    if sid:
        s = _get_or_create(sid)
        if not s:
            return jsonify({"ok": False, "err": "会话不存在"}), 404
        if not s.alive and not s.revive_if_dead():
            return jsonify({"ok": False, "err": "会话已失效（无法恢复上下文）"}), 400
        return jsonify({"ok": True, "port_id": s.port_id, "sid": s.sid, "kind": "harness",
                        "cwd": s.cwd, "model": s.model, "title": s.title,
                        "scheme": s.scheme or ""})
    # 新会话
    new_sid = uuid.uuid4().hex
    # 多方案并存：新建时就可以指定「哪个方案的哪个模型」；给了 conn 或 model 就
    # 对到方案模型表里的那一条（不在表里直接拒，不起进程）
    _conn = (data.get("conn") or "").strip() or None
    _prof = _entry = None
    if _conn or model:
        _prof, _entry, _err = _pick_model(_conn, model)
        if _err:
            return jsonify({"ok": False, "err": _err}), 400
        model = _entry["id"]
        _conn = str(_prof.get("name") or "") or None
    s = HarnessSession(new_sid, cwd=cwd, model=model, conn=_conn,
                       permission=(data.get("permission") or "").strip() or None,
                       think=(data.get("think") or "").strip() or None)
    # 新会话打上当前 API 方案名（前端标注用，不是拦截依据）。
    # conn 为空 = 默认方案，名字仍然是 active 那一个
    try:
        from src.harness.claude_default import active_scheme_name
        s.scheme = (_conn or active_scheme_name()) or None
    except Exception:
        pass
    try:
        s.start()
    except Exception as e:
        return jsonify({"ok": False, "err": _humanize_claude_error(e)}), 500
    s.sync_meta()
    with _sessions_lock:
        _sessions[new_sid] = s
    return jsonify({"ok": True, "port_id": s.port_id, "sid": s.sid, "kind": "harness",
                    "cwd": s.cwd, "model": s.model, "conn": s.conn or "", "title": s.title})


def _pick_model(conn, model):
    """把「方案名 + 模型名」对到方案模型表里的那一条（多方案并存）。
    返回 (方案记录, 模型条目, 错误)；出错时前两个是 None。

    conn 给了：必须是那个方案里的模型。
    conn 没给：在所有方案里找——恰好在一家里就是它；好几家都有（同名模型）就要求
    说清楚是哪家（模型名是各家私有的，定不了端点）；一家都没有就是这个模型不存在。
    model 为空：取那个方案（没给就是默认方案）的默认模型。"""
    from src.harness import launch_cfg as _lc
    model = (model or "").strip()
    if conn:
        prof = _lc.find_profile(conn)
        if prof is None:
            return None, None, "方案「%s」不存在（可能已被删除），请刷新页面" % conn
        target = model or _lc.default_model(prof)
        ent = _lc.catalog_entry(prof, target) if target else None
        if ent is None:
            return None, None, "模型「%s」不在方案「%s」里" % (target, conn)
        return prof, ent, ""
    if not model:
        prof = _lc.find_profile(_lc.active_name())
        target = _lc.default_model(prof) if prof else ""
        ent = _lc.catalog_entry(prof, target) if (prof and target) else None
        if ent is None:
            return None, None, "还没有可用的模型——先到设置 → API 配置里连接一家"
        return prof, ent, ""
    hits = []
    for prof in _lc._profiles().get("profiles") or []:
        if not isinstance(prof, dict):
            continue
        ent = _lc.catalog_entry(prof, model)
        if ent is not None:
            hits.append((prof, ent))
    if not hits:
        return None, None, "没有模型「%s」——先到设置 → API 配置里把它加进某个方案" % model
    if len(hits) > 1:
        # 同名模型好几家都有：默认方案里有它就取默认方案（新会话不选方案时本来就
        # 是默认方案；用户实锤「我已经指定了使用哪个模型了，竟然不让我用」——
        # 新建会话的芯片留着上次的模型名而方案为空，两家都有同名模型就被拒，
        # 明明默认方案里就有它）。只有默认方案没有这个模型时才要求指明是哪一家
        _act = _lc.active_name()
        for prof, ent in hits:
            if str(prof.get("name") or "") == _act:
                return prof, ent, ""
        return None, None, "有好几个方案都有模型「%s」，请从模型菜单里选具体是哪一家的" % model
    return hits[0][0], hits[0][1], ""


@harness_bp.route("/ask/reply", methods=["POST"])
def harness_ask_reply():
    """MCP 侧发起提问（src/harness_ask_mcp.py 调）。
    body: {sid, req_id, title, questions}。登记后前端经 SSE 收到 harness_ask
    事件渲染成可点卡片；用户提交走 /ask/answer。"""
    data = request.get_json(force=True, silent=True) or {}
    sid = (data.get("sid") or "").strip()
    req_id = (data.get("req_id") or "").strip()
    s = _get_or_create(sid)
    if not s or not req_id:
        return jsonify({"ok": False, "err": "会话不存在或缺少 req_id"}), 400
    s.ask_open(req_id, (data.get("title") or "").strip(), data.get("questions") or [])
    return jsonify({"ok": True})


@harness_bp.route("/ask/poll", methods=["POST"])
def harness_ask_poll():
    """MCP 侧长轮询等作答。body: {sid, req_id}。

    req_id 为空 = 前端快照分支——返回当前待答问题全量
    （req_id/title/questions/done/answer），供前端冷开恢复面板。MCP 侧
    恒传 req_id，既有响应字段不变（additive）。
    """
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    req_id = (data.get("req_id") or "").strip()
    if not req_id:
        found, snap = s.ask_snapshot()
        if not found:
            return jsonify({"ok": True, "found": False})
        return jsonify({"ok": True, "found": True, "req_id": snap["req_id"],
                        "title": snap["title"], "questions": snap["questions"],
                        "done": snap["done"], "answer": snap["answer"]})
    found, done, answer = s.ask_poll(req_id)
    return jsonify({"ok": True, "found": found, "done": done, "answer": answer})


@harness_bp.route("/ask/answer", methods=["POST"])
def harness_ask_answer():
    """用户提交答案（前端调）。body: {sid, req_id, answer}。
    answer 形如 {问题原文: "选项label"}；多选用 ", " 连接。"""
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    req_id = (data.get("req_id") or "").strip()
    if not s.ask_answer(req_id, data.get("answer") or {}):
        return jsonify({"ok": False, "err": "该提问已失效（可能已被新提问替换）"}), 409
    return jsonify({"ok": True})


@harness_bp.route("/send", methods=["POST"])
def harness_send():
    """发消息。body: {sid, text, images?, files?}（images/files=upload 返回的绝对路径）。"""
    data = request.get_json(force=True, silent=True) or {}
    sid = (data.get("sid") or "").strip()
    text = (data.get("text") or "").strip()
    images = [p for p in (data.get("images") or []) if isinstance(p, str) and p]
    files = [p for p in (data.get("files") or []) if isinstance(p, str) and p]
    s = _get_or_create(sid)
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if not s.alive and not s.revive_if_dead():
        return jsonify({"ok": False, "err": "会话已失效，请新建会话"}), 400
    ok, err = s.send_message(text, images or None, files or None,
                             cmd=data.get("cmd") or None)
    if not ok:
        return jsonify({"ok": False, "err": err}), 400
    return jsonify({"ok": True})


@harness_bp.route("/interrupt", methods=["POST"])
def harness_interrupt():
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    ok, err = s.interrupt()
    return jsonify({"ok": ok, "err": err}) if not ok else jsonify({"ok": True})


@harness_bp.route("/kill", methods=["POST"])
def harness_kill():
    """手动退出进程（/exit 命令）。会话记录保留，下次发消息自动 --resume。"""
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if not s.alive and not getattr(s, "_warming", False):
        return jsonify({"ok": True, "note": "进程已不在运行"})
    # 后台预起正在拉它的时候 alive 还是假的（要等会话接上才置真）：这会儿回「进程已不在运行」，几秒后
    # 进程却活着。交给 kill_proc——它持启动锁，等这一趟起完再收
    s.kill_proc(quiet=False)     # 不吞 exit：让前端收到「进程已结束」事件收尾
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# 会话回退（/rewind）与救援（/rescue）。
# 回退一律请基座做（_rewind_zcode）：基座不删消息，只在会话库里记一条回退记录，旧转写一个字
# 不动（用户令「旧 jsonl 只读不写」）。救援是请基座压缩上下文（_rescue_zcode）。换基座之前
# 改写转写的那一套已删除；「回退到哪」的三种指法（按被点回复的锚点、按时刻、按回合数）现在
# 只在 _rewind_zcode_target 里定义。
# ---------------------------------------------------------------------------
def _iso_ms(v):
    """转写行的 ISO 时刻 → epoch 毫秒；读不出来返回 0。"""
    import datetime as _dt
    s = str(v or "").strip()
    if not s:
        return 0
    try:
        return int(_dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return 0


_RESCUE_RATIO = 0.62                    # 救援的门：用量不到窗口的这么多，不用救
_REWIND_LAND_WAIT_S = 2.0               # 基座回了成功之后，等会话库里的回退记录出现这么久
_NOLOCK = contextlib.nullcontext()      # 测试里只借一个方法的会话替身没有命令锁：不锁


def _ensure_zcode(s):
    """回退 / 救援动的都是基座里的会话：进程不在就起（旧会话这一步顺带把历史带过去——后台预起
    多半已经在跑，这里等它）。返回 (ok, err)；ok 时这条会话归基座管。"""
    try:
        if not s.alive and not s.revive_if_dead():
            why = getattr(s, "revive_error", None)
            return False, "会话进程拉不起来%s" % ("：%s" % why if why else "")
    except Exception as e:
        return False, "会话进程拉不起来：%s" % e
    if (getattr(s, "engine", None) or "zcode") != "zcode":
        return False, "这条会话的历史还没迁进基座，回退 / 救援用不了；发一条消息会再试一次"
    return True, None


def _zcode_reply_text(m):
    """库里的回复消息 → 它的正文（迁移带进来的是整段文本，真实的回复是各个文字块拼起来）。"""
    return "\n".join(str(p.get("text") or "") for p in m.get("parts") or []
                     if p.get("type") == "text").strip()


def _zcode_reply_at(m):
    """回复消息的时刻们（开始、定稿）：前端给的锚点时刻是定稿时刻，回放行给的是开始时刻。"""
    t = m.get("time") if isinstance(m.get("time"), dict) else {}
    return [int(x) for x in (m.get("time_created"), t.get("created"), t.get("completed")) if x]


def _anchor_ms(v):
    """锚点时刻：前端给的是毫秒数；给了 ISO 时刻字符串也认。读不出来当没给。"""
    if isinstance(v, bool) or v is None:
        return 0
    if isinstance(v, (int, float)):
        return int(v)
    return _iso_ms(v)


def _rewind_zcode_target(s, data):
    """基座会话的回退目标：退到哪一条用户消息之前（它和它之后的都不再接续）。三种指法与原先改写
    转写时同一个意思——anchor 是被点回复的正文前缀，保留它那一回合、裁掉之后的；ts 保留到那个
    时刻所在的回合（早于链上第一条用户消息的拒：那是把整条会话退空）；turns 退最后 n 个完整回合，
    最多退到只剩第一轮。迁移带进来的那一段不算可回退的目标（用户拍板「迁移前的历史首版不开放
    回退」）——它是第一轮之前的历史，所以迁过历史的会话按回合数退时可以一直退到它的末尾：迁移后
    发的第一轮也退得掉。
    返回 ({"id", "at", "turns"}, None)——at 是那条用户消息的时刻，turns 只在按回合数退时有——
    或 (None, 原因)。"""
    from . import zcode_store
    msgs = zcode_store.messages(s.sid, s.session_id, with_tools=False)     # 只要用户原话与回复正文
    users = [m for m in msgs if m["policy"] == "user" and not m["imported"]]
    if not users:
        return None, "这条会话在基座里还没有可回退的消息"
    anchor = str(data.get("anchor") or "").strip()[:60]
    if anchor:
        want = _anchor_ms(data.get("anchor_ts"))
        hit, gap = None, None
        for m in msgs:
            if not _zcode_reply_text(m).startswith(anchor):
                continue
            if not want:
                hit = m                       # 没给时刻：取最后一个同前缀的
                continue
            g = min(abs(at - want) for at in _zcode_reply_at(m) or [want])
            if gap is None or g < gap:
                hit, gap = m, g
        if hit is None:
            return None, "锚点消息不在会话记录里"
        if hit["imported"]:
            return None, "迁移前的历史首版不开放回退"
        k = next((i for i, m in enumerate(msgs) if m["id"] == hit["id"]), -1)
        nxt = next((m for m in msgs[k + 1:] if m["policy"] == "user" and not m["imported"]), None)
        if nxt is None:
            return None, "锚点之后没有可回退的内容（它已是最后一条消息）"
        return _rewind_aim(nxt), None
    if str(data.get("ts") or "").strip():
        want = _iso_ms(data["ts"])
        nxt = next((m for m in users if m["time_created"] >= want), None)
        if nxt is None:
            return None, "锚点之后没有可回退的内容（它已是最后一条消息）"
        # 时刻早于链上第一条用户消息（迁移带进来的也算）的，是点了最开头之前的东西、或者读不出来：
        # 那样会把整条会话退空，不办
        first = min((m["time_created"] for m in msgs if m["role"] == "user"), default=None)
        if first is not None and want < first:
            return None, "锚点时间戳早于会话首个回合"
        return _rewind_aim(nxt), None
    # 退到最后至少留下「第一轮」：迁过历史的，第一轮之前还有迁移带进来的那一段
    limit = len(users) - (0 if any(m["imported"] for m in msgs) else 1)
    if limit < 1:
        return None, "会话不足两个完整回合，没有可回退的回合"
    try:
        turns = max(1, min(int(data.get("turns") or 1), limit))
    except (TypeError, ValueError):
        turns = 1
    return dict(_rewind_aim(users[-turns]), turns=turns), None


def _rewind_aim(m):
    """库里的用户消息 → 回退目标（消息号与它的时刻）。"""
    return {"id": m["id"], "at": int(m.get("time_created") or 0)}


def _rewind_landed(s, target_id):
    """基座说回退了之后看会话库：回退记录指向的正是这条消息才算数——库是回放与接续的事实
    来源，回执只是基座的一面之词；库没变而这边照报「已回退」，界面就与实际接续对不上。终态
    事件到的时候库多半已经写好，仍留一小段重试。"""
    from . import zcode_store
    end = time.monotonic() + _REWIND_LAND_WAIT_S
    while True:
        try:
            if (zcode_store.rewind_mark(s.sid, s.session_id) or {}).get("targetMessageID") == target_id:
                return True
        except Exception:
            pass
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)


def _rewind_zcode(s, data):
    """基座会话的回退：算目标、请基座退、把「上下文整体换了」记到各处。返回 (响应字典, None)
    或 (None, 错误文案)。旧转写一个字不动（用户令「旧 jsonl 只读不写」）。
    全程持会话的命令锁：忙闲检查与发命令之间不留给另一个回退请求插进来（否则后一个会顶掉前一个
    等着的终态，前一个等满时限才报「没有报结果」）。"""
    with getattr(s, "_command_lock", None) or _NOLOCK:
        if getattr(s, "busy", False):
            return None, "AI 正在回复，结束后再回退"
        target, err = _rewind_zcode_target(s, data)
        if target is None:
            return None, err
        ok, text = s.zcode_command("/rewind message " + str(target["id"]))
        if not ok:
            return None, "基座没有执行回退（%s）" % (text or "没有回应")
        if not _rewind_landed(s, str(target["id"])):
            s._mute_until_send = False     # 没回退成：解除静默，基座后面的事件照常进会话流
            return None, "基座没有执行回退：会话库里没有这次的回退记录"
        s.invalidate_ctx_usage()              # 用量读数与实报窗口作废（守卫/窗口判定重算）
        s._note_context_reset()               # 库里的旧读数从此不算数（它顺带落一次盘）
        # 记下这次被丢弃的时间区间：重建据此判痕迹归属，丢弃被回退回合留下的
        _rewind_mark(s.sid, int(target.get("at") or 0), int(time.time() * 1000))
        # 日志换代（ZCode logEpoch 语义）：事件流的旧 seq 空间即刻作废；换代后再 emit 提示行（落在
        # 新时代里）。客户端持旧 epoch 重连 → ack(mode=reset) → 重建。
        # 新 epoch 先落 meta、再切日志文件（见 store.bump_epoch）：两件之间崩溃时重启看到
        # 「新代没有日志」走转写合成，不会拿旧代文件续号把回滚的历史复活；meta 没落成时
        # bump_epoch 把旧代日志改名作废——那时旧 epoch 的 feed 还在注册表里，摘掉它，
        # 下一次对账按已截断的转写重新合成（不然 realign 拿回的还是回滚前的全量快照）
        try:
            s.log.bump_epoch(on_prepare=s.sync_meta)
        except Exception:
            log.warning("回滚换代未完成（meta 没落成，旧代日志已作废） sid=%s",
                        s.sid, exc_info=True)
            try:
                from . import v4hub as _v4h
                _v4h.v4_invalidate_main(s.sid)
            except Exception:
                pass
        # 分支世代 +1——旧代排队输入作废（回退后的世界线里失去意义），input_discarded 事件显式通知
        # 前端清队列
        try:
            s.bump_generation(reason="rewind")
        except Exception:
            pass
        s.sync_meta()
        msg = "已回退 %d 个回合" % target["turns"] if target.get("turns") else "已回滚到指定消息"
        # drop_from_ms：这次回滚的丢弃起点——被丢弃部分第一条（那条用户消息）的时刻
        s.emit({"kind": "raw", "text": "⏪ " + msg + "——发送消息即续上回退后的上下文",
                "drop_from_ms": int(target.get("at") or 0)})
        return {"ok": True, "msg": msg, "epoch": s.log.epoch}, None


def _rescue_zcode(s):
    """基座会话的超窗救援：请基座压缩上下文（session/compact）。压缩开始时基座推状态，会话层
    据此把读数清零；压缩完成基座把摘要落进库、回放里出一条分割线。返回 (响应字典, None) 或
    (None, 错误文案)。"""
    if getattr(s, "busy", False):
        return None, "AI 正在回复，结束后再救援"
    from .session import _session_ctx_used, _session_ctx_window
    try:
        used, _w, _c = _session_ctx_used(s)
    except Exception:
        used, _w = 0, 0
    try:
        window = _session_ctx_window(s) or _w
    except Exception:
        window = 0
    if used and window and used < window * _RESCUE_RATIO:
        return None, "当前用量 %d%%，还不到需要救援的程度" % round(used * 100.0 / window)
    client = getattr(s, "_zc", None)
    if client is None:
        return None, "会话进程不在"
    try:
        res = client.call("session/compact", {"sessionId": s.session_id})
    except Exception as e:
        return None, "基座没有开始压缩（%s）" % re.sub(r"\s+", " ", str(e) or type(e).__name__)[:160]
    state = str(((res or {}).get("compact") or {}).get("state") or "")
    # 上下文要被整体换掉：实报与读数一并作废，并记下这一刻——库里的旧读数从此不算数。不等
    # 压缩开始的状态帧：accepted 到那一帧之间读数还是压缩前的，超窗预警会照旧响
    s.invalidate_ctx_usage()
    s._note_context_reset()
    msg = ("压缩已在进行中，等它完成" if state == "already_running"
           else "已请基座压缩上下文（压缩完成前读数先清零）")
    if used and window:
        msg += "；压缩前 %d%%" % round(used * 100.0 / window)
    return {"ok": True, "msg": msg, "used": used, "window": window, "compact": state}, None


@harness_bp.route("/rescue", methods=["POST"])
def harness_rescue():
    """/rescue：超窗救援。基座会话请基座压缩上下文（会话层必须归基座管——旧会话先等它把历史
    带过去）。全量历史都在库里，不裁任何东西。"""
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if not s.session_id:
        return jsonify({"ok": False, "err": "会话还没有内容可救援"}), 400
    ok, err = _ensure_zcode(s)
    if not ok:
        return jsonify({"ok": False, "err": err}), 400
    res, err = _rescue_zcode(s)
    if res is None:
        return jsonify({"ok": False, "err": err}), 400
    return jsonify(res)


@harness_bp.route("/rewind", methods=["POST"])
def harness_rewind():
    """/rewind：把会话退回去（爆窗与「刚才那轮搞砸了」两个场景的统一逃生门）。三种指法：anchor
    （被点回复的正文前缀）、ts（时刻）、turns（退最后 n 个回合）。基座会话请基座回退，旧转写一个字
    不动（用户令「旧 jsonl 只读不写」）；回退后发送消息即续上回退后的上下文。"""
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if not s.session_id:
        return jsonify({"ok": False, "err": "会话还没有内容可回退"}), 400
    ok, err = _ensure_zcode(s)
    if not ok:
        return jsonify({"ok": False, "err": err}), 400
    res, err = _rewind_zcode(s, data)
    if res is None:
        return jsonify({"ok": False, "err": err}), 400
    return jsonify(res)

# ---- durable 输入账本路由 ----


@harness_bp.route("/queue", methods=["GET", "POST"])
def harness_queue():
    """排队输入的服务端真源。GET 列表（切会话/重连初始化队列用）；POST
    入队（busy 期前端替 send 调它——排队语义从「前端本地数组」升级为
    「跨设备/跨重启可见的服务端账本」，回合终结由后端自动泵真发）。"""
    if request.method == "GET":
        s = _get_or_create((request.args.get("sid") or "").strip())
        if not s:
            return jsonify({"ok": False, "err": "会话不存在"}), 404
        return jsonify({"ok": True, "queue": s.queue_list(),
                        "gen": s._gen, "busy": s.busy})
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    text = str(data.get("text") or "")
    if not text.strip() and not (data.get("images") or data.get("files")):
        return jsonify({"ok": False, "err": "消息为空"}), 400
    # 客户端预生成 id 直接采用（SSE 事件与 POST 响应赛跑的防双画锚点，
    # 合法性在 queue_admit 内校验）
    qid = s.queue_admit(text, data.get("images"), data.get("files"),
                        eid=str(data.get("id") or "").strip() or None)
    return jsonify({"ok": True, "id": qid, "gen": s._gen})


@harness_bp.route("/queue_act", methods=["POST"])
def harness_queue_act():
    """队列条目操作：now=提到队首并中断当前回合（回合终结泵自然先发它）；
    del=作废（编辑回收走 del——前端把文本放回输入框后调它）。"""
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    eid = str(data.get("id") or "").strip()
    act = str(data.get("act") or "").strip()
    # id 必填检查只对 now/del 生效（用户实锤「拖拽排序后仍按时间序发出」）：
    # order 按 ids 整体重排、天然无单个 id，被此检查 400 拦死的话排序上报
    # 从不生效（前端 catch 不看响应码，静默吞）。
    if act != "order" and not eid:
        return jsonify({"ok": False, "err": "缺少条目 id"}), 400
    if act == "now":
        if not s.queue_to_head(eid):
            return jsonify({"ok": False, "err": "条目不存在"}), 404
        if s.busy:
            # 异步：kill → 回合终结 → 800ms 后泵发队首。这是换一条发，不是叫停，不传 halt
            s.interrupt()
        else:
            try:
                s._queue_pump()
            except Exception:
                pass
        return jsonify({"ok": True})
    if act == "del":
        return jsonify({"ok": s.queue_discard(eid, reason="user")})
    if act == "order":
        # 前端拖拽排序上报——按 ids 重排账本；未列出的条目（并发新入队）按原
        # 顺序追加尾部，不丢。整段入 _inbox_lock（HTTP 线程与泵/入队线程并发
        # 重排会互相丢条目）。重排+去重+落盘都在 session.queue_order；响应带
        # 落账后的权威 id 序——前端按它重建本地缓存，「写响应即对账」，收窄
        # 排序后 UI 弹回旧序的窗口。
        return jsonify({"ok": True, "queue": s.queue_order(data.get("ids"))})
    return jsonify({"ok": False, "err": "未知操作"}), 400


def _compact_lines(s, window):
    """会话生效的压缩基准（窗口的百分之几；方案没设 = 90）与预警线（窗口的百分比）。
    前端的圆环 / 胶囊 / 侧栏详情变橙都按这一对算——方案自己设了压缩阈值时，预警线
    要落在压缩线前面。方案读不到就按 90 算预警线。"""
    try:
        from src.harness import launch_cfg as _lc
    except Exception:
        return 90, 80
    try:
        base = _lc.compact_base(s._session_profile()) if s is not None else None
    except Exception:
        base = None
    try:
        return (base if base else 90), int(_lc.warn_pct(window, base))
    except Exception:
        return (base if base else 90), 80


@harness_bp.route("/ctx")
def harness_ctx():
    """上下文用量。取值逻辑见 _session_ctx_used。"""
    s = _get_or_create((request.args.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if not s.session_id:
        _cp, _wp = _compact_lines(s, 0)
        return jsonify({"ok": True, "used": 0, "window": 0, "sid": s.sid,
                        "usedSource": "none", "overWindow": False,
                        "compactPct": _cp, "warnPct": _wp})
    used, window, compacted = _session_ctx_used(s)
    # window 走完整判定链（_session_ctx_window：settings.json 的
    # CLAUDE_CODE_MAX_CONTEXT_TOKENS → 网关实报 → 模型名 → 兜底）。
    # **不能与 _session_ctx_used 的实报取 max**：用户实锤 settings 配 500K
    # 而网关仍按模型能力实报 1M，取大等于把 settings 作废，环永远画 1M
    #（50% 时已到 CLI 的压缩线）。函数内部第 2 档已含网关实报，不会落空。
    try:
        window = _session_ctx_window(s) or window
    except Exception:
        pass
    # badMax：坏数据判据阈值（模型真实能力，与 settings 解耦）。前端用它
    # 判「这帧用量是否离谱」，用 window 画分母——两者混用会把
    # (settings, 实报] 的合法用量误丢，环冻结在旧读数
    try:
        from .session import _ctx_reported_window
        bad_max = max(window, _ctx_reported_window(s))
    except Exception:
        bad_max = window
    # 窗口只走自动链，不回传覆盖值（用户定调：窗口选择器退役）。usedSource 区分
    # 「jsonl 真值」与「last_result 兜底」——跨方案后 used 可能合法超过当前窗口
    # （大窗切小窗），前端据此不再把合法超窗当坏数据整帧丢弃。overWindow = 与容量
    # 拦截同口径的那条线（已用 ≥ 窗口 × 97%）——前端目前不读它（会话卡的预警线由
    # _hgWarnPct 按窗口自己算），留给读这个接口的别的调用方。
    _src = getattr(s, "_ctx_used_source", "none")
    _over = bool(used and window and used >= int(window * 0.97))
    _cp, _wp = _compact_lines(s, window)
    return jsonify({"ok": True, "used": used, "window": window, "sid": s.sid,
                    "badMax": bad_max,
                    "usedSource": _src,
                    "overWindow": _over,
                    "compacted": compacted,
                    "compactPct": _cp, "warnPct": _wp,
                    "model": s.model or available_models().get("default") or ""})
    # 不返回「sysTok / mcpTok」两项（用户拍板）：它们不是量出来的——sysTok 是
    # 自己注入的系统提示词字符数 ÷ 3（Claude Code 真正的系统提示词上万 token，
    # CLI 不暴露）；mcpTok 只数了自己注册的 2 个 MCP 的 schema ÷ 3（用户机器上
    # 挂的其它 MCP 全没算）。这个接口只回 API 实报的真数；分类占比另走
    # /ctx_breakdown，那是基座对自己上下文组成的估算，卡上标的是「估算占比」。


@harness_bp.route("/ctx_breakdown")
def harness_ctx_breakdown():
    """上下文组成的分类占比（估算）。取数与空态都在 HarnessSession.context_breakdown。
    拿不到不算错：一律 200，应答里的 state 是 empty、why 说明是哪一种（用户拍板「按推荐」——
    占比是附属信息，读不到时卡上换一句说明，不弹错）。"""
    s = _get_or_create((request.args.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    return jsonify(s.context_breakdown())


@harness_bp.route("/todo_list")
def harness_todo_list():
    """会话的待办清单——基座的 TodoWrite 写在会话库里的那一份，只读（读法在 zcode_store.todo_list）。
    应答 {ok, sid, items}，items 每条 content / status / priority / position，按 position 排序。

    一条都没有、会话还没起过基座、库里还没有 todo 表，都是 200 + 空 items：面板打开就该拿到确定的
    一帧，空清单不是错误。什么时候拉由前端定（面板打开拉一次、回合结束再拉），这里不推不缓存。"""
    s = _get_or_create((request.args.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    from .zcode_store import todo_list
    return jsonify({"ok": True, "sid": s.sid, "items": todo_list(s.sid, s.session_id)})


_THINK_VALUES = ("",) + _THOUGHT_LEVELS   # /set_model 的 think 收的写法：空串 + 基座认得的档位名（与会话层同一份）


@harness_bp.route("/set_model", methods=["POST"])
def harness_set_model():
    """会话内切模型，也可只切思考档位。body: {sid, model, conn?, think?}

      model / conn  目标「方案 · 模型」，口径同 /connect（conn 不给就在所有方案里找唯一有这个模型的；
                    都不给 = 默认方案的默认模型）
      think          思考档位，这个模型真有的那一档（low / medium / high / xhigh / max，只有开关的模型是
                     disabled / enabled），空串 = 方案默认；不给 = 不动。模型没有的那一档就近落
                     （zcode_launch_cfg.zcode_level）。
                     只给 think 不给 model = 只切档位（模型与方案不变，不做容量预检、不画分割线）

    怎么生效（HarnessSession.switch_model）：进程活着、目标还在同一家方案、启动之后方案记录没变时不重启
    进程，直接让基座换（session/setModel + session/setThoughtLevel），上下文、后台任务都保留；跨方案、或
    启动之后方案记录变过的收掉进程重开、续接同一个会话——那一家 provider 的配置要换一份，通用子代理
    的模型覆盖也固化在这条会话的运行时里，只有重新建运行时才跟着走。
    没能生效时响应带 note（模型已记下、进程没起来），前端照它提示；下一条消息发送前还会再起。
    前端收 model_switched 事件渲染分割线。

    多方案并存：可以切到**任一方案的任一模型**——配置按新的「方案 · 模型」重新下发。

    切换前看一眼容量：会话已用上下文放不进目标模型的窗口就不切（409，带 used /
    window），前端引导「先压缩再切」。硬切过去第一条消息必被容量拦截，用户还得再切回来。"""
    from src.harness import launch_cfg as _lc
    data = request.get_json(force=True, silent=True) or {}
    sid = (data.get("sid") or "").strip()
    model = (data.get("model") or "").strip() or None
    conn = (data.get("conn") or "").strip() or None
    think = data.get("think")
    if think is not None and (not isinstance(think, str) or think.strip() not in _THINK_VALUES):
        return jsonify({"ok": False,
                        "err": "思考档位只能是这个模型真有的档位（低 / 中 / 高 / 最高 / 关 / 开），"
                               "空串 = 方案默认"}), 400
    think = think.strip() if think is not None else None
    s = _get_or_create(sid)
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if s.busy:
        return jsonify({"ok": False, "err": "AI 正在回复中，回复结束后再切模型"}), 409
    # 只切档位：模型与方案不变——照样过一遍 _pick_model（会话现在用的模型得还在方案表里），
    # 但落回会话的还是它原来的写法（带窗口后缀的模型名、没选过方案的 conn），不归一
    level_only = model is None and think is not None
    if level_only:
        model, conn = s.model or None, (s.conn or None)
    prof, ent, err = _pick_model(conn, model)
    if err:
        return jsonify({"ok": False, "err": err}), 400
    target = s.model if level_only else ent["id"]
    target_conn = (s.conn or None) if level_only else (str(prof.get("name") or "") or None)
    from src.harness.claude_default import active_scheme_name
    _cur_conn = (s.conn or "").strip() or active_scheme_name()
    # 只切档位就是会话现在的模型与方案：不做容量预检、不画分割线，也不算「换模型 / 换方案」
    _same = level_only or (_cur_conn == (target_conn or "") and _lc.same_model(s.model, target))
    _same_think = think is None or (think or None) == (s.think or None)
    if _same and _same_think:
        # 已经在用它：幂等返回（也让「切回当前模型」不被下面的容量预检拦住）
        return jsonify({"ok": True, "model": s.model, "conn": s.conn or "",
                        "think": s.think or "", "window": _session_ctx_window(s)})
    if not _same:
        target_win = int(_lc.model_window(prof, target) or 0)
        used, _w, _c = _session_ctx_used(s) if s.session_id else (0, 0, False)
        if used > 0 and target_win > 0 and used >= int(target_win * 0.97):
            return jsonify({
                "ok": False, "over": True, "used": used, "window": target_win,
                "model": target, "conn": target_conn or "",
                "err": "本会话已用上下文约 %s，放不进模型「%s」的 %s 窗口——先 /compact 压缩再切，"
                       "或换一个大窗口的模型" % (_lc.window_tag(used), target,
                                              _lc.window_tag(target_win))}), 409
    note = s.switch_model(target, target_conn, prof, think)
    s.scheme = target_conn or s.scheme
    s.sync_meta()
    # 重开过进程的话，启动那一段攒下的提示（启动锁里不能发帧）到这儿说
    s.flush_pending_notes()
    if not _same:
        # 分割线写「方案-模型」：光写模型名不知道是哪家 API 的（同名模型多家都有）
        _scheme_show = target_conn or active_scheme_name()
        s.emit({"kind": "model_switched",
                "text": ("%s-%s" % (_scheme_show, s.model or "默认模型"))
                        if _scheme_show else (s.model or "默认模型")})
    resp = {"ok": True, "model": s.model, "conn": s.conn or "", "think": s.think or "",
            "window": _session_ctx_window(s)}
    if note:
        resp["note"] = note
    return jsonify(resp)


# ---- v4 投影流 ----


def _v4_ack_text(f, mode, to):
    """ack 帧文本。**循环内换 feed 也必须回 ack**：身份匹配（inc）落地后，
    前端只认 ack 送来的 inc；循环内三处换 feed（越窗补快照/孤儿替换/epoch
    换代）若只发 frame 不换 inc，前端就拿着旧实例的 inc 配新实例的 seq——
    之后每次重连都被判「身份不匹配」→ 永久退化成一断线就整窗快照。"""
    return "event:ack\ndata: %s\n\n" % json.dumps(
        {"mode": mode, "epoch": f.epoch, "seq": to, "inc": f.incarnation},
        ensure_ascii=False)


def _v4_deltas_text(f, frm, to, deltas):
    """deltas 帧文本（同 (from,to) 多订阅者共享一次序列化）。
    缓存键带 **frame_version**——feed 每次 _commit 必 bump 版本，是
    「内容已变」的充分判据；只比 (frm,to,len(deltas)) 的话，内容变但条数
    不变即命中旧文本（实测缓存 {busy:true} vs 实际 {model:NEWER,busy:true}
    键相同，第二订阅者永久缺 model）。"""
    _sig = (frm, to, f.frame_version(), len(deltas))
    c = f._frm_cache
    if c and c[0] == _sig:
        return c[1]
    t = "event:frame\ndata: %s\n\n" % json.dumps(
        {"kind": "deltas", "fromSeq": frm, "toSeq": to, "deltas": deltas},
        ensure_ascii=False)
    f._frm_cache = (_sig, t)
    return t


def _v4_snapshot(f, topic, first=0, tail_rows=0):
    """snapshot 帧文本（seq、内容版本与范围都不变时复用上次序列化）。返回 (text, seq, 这一份的第一行)。
    缓存键用 **frame_version**：feed 每次 _commit 后递增，
    覆盖全部内容变更——只比 (seq, len(rows), …) 这类形态键的话，「迟到 seq
    做 row upsert」时键完全不变（行数/seq/state 全同），下发快照仍是旧态
    （实测服务端 tool 行已 success/DONE_OUTPUT，客户端还拿 running）。
    缓存键 per-feed（f._snap_txt），feed 非 main 即 sub，两种形态不会串键；
    范围也在键里——同一份 feed，冷连接要尾部一窗，带着范围来的要它那一段"""
    seq = f.snap.get("seq", 0)
    _tail_only = bool(getattr(f, "tail_only", False))
    # 尾部快建阶段的投影不看 first（见下），缓存键里把 first 归一成 0：同一份结果不按
    # 不同的 first 各序列化一遍
    _sig = (seq, f.frame_version(), 0 if _tail_only else first, tail_rows)
    c = f._snap_txt
    if c and c[0] == _sig:
        return c[1], seq, getattr(f, "_snap_first", 0)
    # 子 topic 用**回合窗**（tail_turns=21，用户拍板「必须全有，性能优化
    # 参考主窗口」）：行数尾窗会裁掉多轮代理首轮 user 行=轮次锚点（用户实测
    # 「重开窗格续派消息正常、首条派发消息不见」）。轮内永不切，锚点天然
    # 完整；大子会话的渲染开销由前端既有的 content-visibility（子窗格轮组
    # 同享）+ 懒体（data-hg-lazy）承担，与主窗同一成本模型。
    if topic.startswith("sub:"):
        w = f.snapshot_wire(tail_turns=21)
    elif _tail_only:
        # 尾部快建阶段的投影只装了最后一段可信尾段（从最早的回合起点起）：不按前端
        # 已有的 first 做范围过滤，一律给尾窗；older 保留快照自己算的（前面还有尾段
        # 内的行，前端往上翻经 /v4/older 从这份尾部投影一页页取——对照 ZCode 的
        # rowsRange 游标分页）；全量换上来后走正常分支。
        w = f.snapshot_wire(tail_turns=0, last_rows=tail_rows or 60)
        w["tailOnly"] = True
        # 尾段只重放最后一段：会话累计口径（tps、结果/最终文本等）不是全会话值，
        # 不冒充会话状态下发——等后台全量换上来那份快照的才是真的
        if isinstance(w.get("state"), dict):
            # 带 queue（_cold_tail_first 冷填的待发送队列）与压缩态：它们不是会话累计口径，
            # 丢了首屏会看到队列条消失 / 压缩分割线缺失；把累计的 tps 置空即可，其余保留
            _st = dict(w["state"])
            _st["tps"] = None
            w["state"] = _st
            # 累计计数同样只算尾段：置空，等全量快照
            w["turnsTotal"] = None
            w["total"] = None
    elif first:
        w = f.snapshot_wire(tail_turns=0, since_row=first)
    elif tail_rows:
        w = f.snapshot_wire(tail_turns=0, last_rows=tail_rows)
    else:
        w = f.snapshot_wire()
    seq = w["seq"]
    t = "event:frame\ndata: %s\n\n" % json.dumps(
        {"kind": "snapshot", "fromSeq": 0, "toSeq": seq, "snapshot": w},
        ensure_ascii=False)
    f._snap_txt = (_sig, t)
    f._snap_first = w["firstRowId"] or 0
    return t, seq, f._snap_first


def _warm_old_session(s):
    """用户正在打开 / 翻看一条会话：是旧会话（历史还在 CLI 转写里）就后台把它起起来、顺带
    迁移（见 HarnessSession.warmup）。只读接口不等它——迁移比加载慢也不挡着看历史。"""
    try:
        warm = getattr(s, "warmup", None)
        if warm is not None:
            warm()
    except Exception:
        pass


@harness_bp.route("/v4/older")
def harness_v4_older():
    """某一行之前更早的一页（只读、无状态）：?sid=&before=&limit=。前端往上翻时取（v4store 的 loadOlder）。

    投影里始终是全量行，出线快照只给尾部一窗；更早的从这里一页一页取，取到头为止——没有回合窗口，也没有
    只读模式（用户拍板「全按照zcode来，只读模式可以退役」）。rows 都排在 before 之前，more 为真前面还有。
    取到的是此刻的样子：前端只收行号比它已有的第一行还小的行，订阅流上在途的增量照常到达、互不覆盖。"""
    s = _get_or_create(request.args.get("sid") or "")
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    _warm_old_session(s)
    before = request.args.get("before", 0, type=int) or 0
    if before <= 0:
        return jsonify({"ok": False, "err": "before 非法"}), 400
    from . import v4hub
    feed = v4hub.v4_main_feed(s, acquire=False)
    limit = request.args.get("limit", 0, type=int) or 0
    # 尾部投影与全量投影的行号是两套空间：调用方告诉它手里是哪种（tailOnly=1），
    # 与当前 feed 对不上就回空页（前端据此丢弃，不把两套行号混叠）
    want_tail = (request.args.get("tailOnly") or "") == "1"
    if want_tail != bool(getattr(feed, "tail_only", False)):
        return jsonify({"ok": True, "rows": [], "more": False, "atSeq": feed.snap.get("seq", 0),
                        "epoch": feed.epoch, "tailOnly": bool(getattr(feed, "tail_only", False)),
                        "stale": True})
    return jsonify({"ok": True, "tailOnly": want_tail, **feed.older_page(before, limit)})


def _v4_recheck_gap(f):
    """主会话 SSE 对账的间隔：平时每 5s 一拍；大日志冷建先给的尾部投影（tail_only）期间
    缩到 0.3s——后台全量一换进注册表，下一拍就能把客户端切过去。"""
    return 0.3 if getattr(f, "tail_only", False) else 5.0


def _v4_ka_wait(cell, f, idle):
    """SSE 循环这一轮的等待上限：keepalive（5s）与对账（子 feed 固定 5s、主 feed 按
    _v4_recheck_gap）先到者。"""
    t = 5.0 - idle
    if cell["agent"] is not None:
        return min(t, 5.0 - (time.time() - cell["recheck"]))
    return min(t, _v4_recheck_gap(f) - (time.time() - cell["recheck"]))


def _v4_stream_topic(s, req):
    """v4 订阅的主题。订阅主 feed 就是用户在打开这条会话——顺带把旧会话在后台起起来。"""
    topic = (req.args.get("topic") or "main").strip()
    if not topic.startswith("sub:"):
        _warm_old_session(s)
    return topic


def _v4_sub_feed_for_stream(s, agent):
    """子 topic 订阅的准备工作，交出这个子投影的引用：登记订阅意向、找出转写候选、对账一轮。
    交出的引用不取订阅计数——HEAD 请求和没被消费的响应不会启动生成器，在 handler 里取计数的话
    每次泄漏 +1；计数在生成器首行原子重取，与释放配对（见 harness_v4_stream）。

    候选里没有真转写时（换过基座的会话就是这样）先对账再取：正式的子投影是对账这一步照会话库
    物化出来、登记进去的，反过来取到的是零行的临时实例——首帧快照是空的，要等循环里越窗补快照
    （约 5 秒）才出内容。有转写候选的照旧先整读建 feed 再对账（对账只补间隙，冷文件的整读在取
    feed 那一步）。对账本身是订阅时刻的强制一轮（用户实测「重开 pane 还是残缺/结论永不到」）：
    冻结的 feed 由此自愈，uuid 去重幂等，订阅者随后的 deltas 帧拿到补回的行与 state.final。"""
    import glob as _g
    from . import v4hub
    # 子订阅意向登记——watcher 按需 hydrate 的闸与主 feed 等价。feed 注册键统一 harness sid
    # （s.sid）：session_id 会被 CLI 首 init 从 None 换成 uuid（键漂移=订阅绑孤儿 feed，见 v4hub 文档）
    try:
        v4hub.v4_sub_want(s.sid, agent)
    except Exception:
        pass
    csids = [x for x in (list(getattr(s, "lineage", None) or []) + [s.session_id]) if x]
    main_dir = None
    for csid in csids:
        for cand in _g.glob(os.path.join(os.path.expanduser("~"), ".claude", "projects", "*",
                                         csid + ".jsonl")):
            main_dir = os.path.dirname(cand)
            break
        if main_dir:
            break
    from .transcript import _subagent_transcript_candidates
    paths = _subagent_transcript_candidates(main_dir, csids, agent) if main_dir else []
    # 兜底判据是「候选里没有真 subagents 转写就补」：只看 paths 非空会被 tasks/*.output 等
    # 可读但不产出的候选挡住（paths 非空但 hydrate 零行=回放仍空）。真转写两层深：
    # projects/<项目>/<csid>/subagents/agent-<id>.jsonl
    has_real = any(("subagents" in p) and p.endswith(".jsonl") for p in paths)
    if not has_real:
        for pat in (os.path.join("subagents", "agent-" + agent + ".jsonl"),
                    os.path.join("*", "subagents", "agent-" + agent + ".jsonl")):
            hit = _g.glob(os.path.join(os.path.expanduser("~"), ".claude", "projects", "*", pat))
            if hit:
                paths = [hit[0]] + [p for p in paths if "subagents" not in p]
                has_real = True
                break

    def _reconcile():
        try:
            from .subagent_watch import push_paths_once
            push_paths_once(s, agent, paths)
        except Exception:
            pass

    if not has_real:
        _reconcile()
    feed = v4hub.v4_sub_feed(s.sid, agent, paths, acquire=False)
    if has_real:
        _reconcile()
    return feed


@harness_bp.route("/v4/stream")
def harness_v4_stream():
    """v4 投影 SSE（ZCode 归一管线）。?sid=&topic=main|sub:<agentKey>&epoch=&seq=。

    帧协议（前端 v4store 唯一消费源）：
      event:ack    {mode:resume|snapshot, epoch, seq}
      event:frame  data:{kind:"snapshot", fromSeq:0, toSeq, snapshot:{...}}
                   data:{kind:"deltas", fromSeq, toSeq, deltas:[封闭五操作]}
    ?tail=N 是首屏只要最后 N 行，?from=行号 是从那一行起；更早的行经 /v4/older 取。
    服务端单方裁决续传或整窗：epoch 失配 / 落后越出保留窗 → snapshot。
    deltas 帧为 30ms 合并窗（coalesce）产物；空闲 5s 心跳 event:ka。"""
    s = _get_or_create(request.args.get("sid") or "")
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    # watcher 启动闸补挂：v4 流程可不经 /connect，不在这里调 _ensure_gc 的话
    # 子代理转写 watcher 永不启动，按需 hydrate 整链缺席
    _ensure_gc()
    topic = _v4_stream_topic(s, request)
    if topic.startswith("sub:"):
        agent = topic[4:]
        # 代理号只认 _AGENTID_RE 的口径（与 /subagent_tail、subagent_projection._RE_ANY_ID 同）：
        # 只许字母数字下划线与连字符，拼进转写候选路径才安全（冒号是 Windows ADS 分隔符）
        if not _AGENTID_RE.match(agent):
            return jsonify({"ok": False, "err": "topic 非法"}), 400
        feed = _v4_sub_feed_for_stream(s, agent)
    from . import v4hub
    if not topic.startswith("sub:"):
        # 登记必须在建 feed **之前**：顺序反了的话，重建窗口内落账的事件被
        # 投递门禁判「无订阅者」跳过——它们在持久日志里不会丢，但要等下一次
        # 重建才看得到，这一轮订阅的画面里就是缺的。
        try:
            v4hub.v4_main_want(s.sid)    # F5：主订阅意向（ingest 门禁放行）
        except Exception:
            pass
        # 同 sub 分支——gen() 内锁内原子取引用+计数
        feed = v4hub.v4_main_feed(s, acquire=False)
    base_epoch = (request.args.get("epoch") or "").strip()
    base_seq = request.args.get("seq", 0, type=int)
    # feed **实例身份**：客户端游标只在「同一实例」内有效——换了实例
    # （重建/TTL/重启/GC 复活）一律作废走快照。这样「旧游标落进新序号空间」
    # 在定义上不可能，不依赖任何可失效状态（持久化文件/时钟/并发取号）。
    base_inc = (request.args.get("inc") or "").strip()
    # 首屏只要尾部一窗、更早的由前端往上翻时另取（/v4/older）：新画法的主窗订阅带这两个参数。tail 是首屏
    # 多少行；from 是前端已有的第一行——它带着垫片来、或者要求重对齐时，它有的范围照旧，快照落下来已有的画面不动
    first = max(0, request.args.get("from", 0, type=int) or 0)
    tail_rows = max(0, request.args.get("tail", 0, type=int) or 0)

    def _snap_pair(f):
        """snapshot 的 ack 与 frame **必须同批写出**（否则撕裂态）：两者分两次
        yield 会落进两个 TCP chunk（实测 99/208 字节）；客户端若在中间断线，
        状态成 (inc=新实例, seq=旧游标)，下次重连身份判据放行 → 旧投影 +
        新实例增量 → 花屏且不回退快照。返回 (ack_text, frame_text, sent)。"""
        t, sent, _first = _v4_snapshot(f, topic, first, tail_rows)
        # sent 是 _gen() 的循环游标，必须一并返回给调用方解包——只在本函数
        # 内消化会让外层游标永久停在 0 → poll(0) 恒 None → 每次循环都走
        # 「越窗补快照」分支（实测 22 条事件 22 次 snapshot、deltas=0）。
        return _v4_ack_text(f, "snapshot", sent), t, sent

    # 子 feed 可替换：订阅时转写未生成=零行不缓存，客户端绑在孤儿 feed 上；
    # watcher 按需 hydrate 建出正式 feed 后客户端收不到任何行，只能等偶然重连
    # （实测窗格空到代理跑完才追平）。循环内 5s 对账点重取注册表，换了就整窗
    # 快照重对齐。
    # cell 提升到 gen/_gen 两层闭包共享。订阅计数**在 gen() 内**（见下），
    # handler 只拿引用——HEAD/未消费响应不启动生成器也就不计数。
    cell = {"feed": feed,
            "agent": topic[4:] if topic.startswith("sub:") else None,
            "recheck": time.time()}

    def gen():
        # 生成器全程无 try/finally，也**不能**在这里撤销订阅意向：同一会话可能
        # 还有其它连接（多标签页/子页），_main_wanted 是会话级不是连接级，撤了
        # 会让仍在场的连接退回「无订阅」。
        # 计数必须在这里取——handler 里取的话，HEAD 请求/未被消费的流响应根本
        # 不会启动生成器，finally 永不执行，计数永久 +1（实测 HEAD 后 n=1、
        # GET+close 后 n=0）。
        # acquire=True 在本函数首行**原子重取**当前 feed：防「handler 取引用 →
        # reap 恰好收走 → 绑到已回收实例」的竞窗，且与 finally 的 cell["feed"]
        # 严格 1:1（_gen 内换 feed 时做配对迁移）。
        cell["feed"] = (v4hub.v4_sub_feed(s.sid, cell["agent"], None,
                                          acquire=True)
                        if cell["agent"] is not None
                        else v4hub.v4_main_feed(s, acquire=True))
        try:
            for _chunk in _gen():
                yield _chunk
        finally:
            cell["feed"].sub_release()

    def _gen():
        # 身份判定与首帧快照都用 gen() 首行原子重取的那个实例（cell["feed"]）——它就是循环里取帧的
        # 那一个。handler 里先取的那份引用在重取之前，两者不是同一个实例时，首帧的快照与游标就
        # 落在别的实例上
        feed = cell["feed"]
        sent = 0
        mode = "snapshot"
        # **身份匹配优先**：inc 不匹配（含老客户端不传）一律走整窗快照
        # ——这是本设计的正确性基石，不能放宽。
        if (base_inc and base_inc == feed.incarnation
                and base_epoch and base_epoch == feed.epoch and base_seq > 0):
            # 水位在窗内即 resume（无新帧就只 ack 空转），越窗才 snapshot——
            # 整窗 snapshot 会让前端全量重渲抹掉 ephemeral 状态（用户实锤
            # 「同步中刚一显示又被运行中+秒表刷掉」）。resume_probe 原子裁决
            # （can_resume + frames_after 同一锁内完成，无 None 二义性）
            _ok, _fr, _last = feed.resume_probe(base_seq)
            if _ok:
                if _fr is not None:
                    deltas, to = _fr
                else:
                    deltas, to = [], _last
                mode, sent = "resume", to
                yield _v4_ack_text(feed, mode, to)
                if deltas:
                    yield _v4_deltas_text(feed, base_seq, to, deltas)
        if mode == "snapshot":
            # ack 与 frame 必须同批写出（否则撕裂态，见 _snap_pair）
            _a, _t, sent = _snap_pair(feed)
            yield _a + _t
        idle = 0.0
        while True:
            _f = cell["feed"]
            # 事件驱动订阅：阻塞等新帧落账（feed._commit 广播），无新帧只睡到
            # 对账/keepalive 最近到点——空闲期零唤醒
            _t_ka = _v4_ka_wait(cell, _f, idle)
            _tmo = max(0.02, _t_ka)
            _v = _f.frame_version()
            _v2 = _f.wait_frames(_v, _tmo)
            if _v2 != _v:
                # 30ms 合并窗（FLUSH_MS 语义保留）：同突发的连续落账并成一帧
                _f.wait_frames(_v2, 0.03)
            # 无论版本是否变化都按既有 sent 游标取一次帧：yield 写 socket 挂起
            # 期间落账的事件会把版本基线提前包含它，只认「版本变了」的话该帧
            # 判「无变化」走 ka 路径，**永久滞留**（丢 turn_complete 则组头永停
            # 「工作中」）。真无新帧时 poll 返回 None，零成本。
            _got = False
            # 迟到事件拿到**新的末尾投递序号**，天然落在任何游标之后——常规
            # 增量路径必然取到，不需要「重对齐/强制整窗快照」（feed 侧 late
            # 机制兜住）。
            try:
                _fr = _f.poll(sent)
            except Exception:
                _fr = None
                log.exception("v4 stream 取帧失败 sid=%s", s.session_id)
            if _fr is not None:
                deltas, to = _fr
                frm_from = sent
                sent = to
                if deltas:
                    yield _v4_deltas_text(_f, frm_from, to, deltas)
                    _got = True
            elif not _f.can_resume(sent):
                # 慢消费/长时间断线后游标越出保留窗 → poll 恒 None、can_resume
                # 恒 False，ka 心跳会一直刷新前端 _lastFrameAt 而内容永停——
                # 越窗唯一的自愈手段是整窗快照（toSeq 推进到当前水位）。
                try:
                    _a, _t, sent = _snap_pair(_f)
                    yield _a + _t
                    _got = True
                except Exception:
                    log.exception("v4 stream 越窗补快照失败 sid=%s",
                                  s.session_id)
            if _got:
                idle = 0.0
                continue
            # 超时路径：孤儿 feed 对账（每 5s 一次，仅 sub topic）——注册表里的
            # 正式 feed（watcher hydrate/他端订阅建出）替换孤儿时整窗重发
            if cell["agent"] is not None:
                try:
                    _now = time.time()
                    if _now - cell["recheck"] >= 5.0:
                        cell["recheck"] = _now
                        # acquire=True 锁内原子取引用+计数；不采纳
                        # （同实例/零产出临时）时立即退还，防计数虚高
                        _f2 = v4hub.v4_sub_feed(s.sid, cell["agent"], None,
                                                acquire=True)
                        if _f2 is not _f and _f2.snap.get("rows"):
                            _f.sub_release()
                            cell["feed"] = _f2
                            _a, _t, sent = _snap_pair(_f2)
                            yield _a + _t
                            idle = 0.0
                            continue
                        # acquire=True 已给 **_f2 计数 +1**，凡「不采纳」都要退还
                        # （漏了 `_f2 is _f` 这条的话，在册同实例每 5s 对账再加 1
                        # 永不退还 → subs_n 单调虚高 → 该 feed 永不回收）。
                        if _f2 is _f or not _f2.snap.get("rows"):
                            _f2.sub_release()
                except Exception:
                    pass
            else:
                # main topic 的 epoch 对账：main feed 若锁进闭包不重取，
                # /rewind bump_epoch 后新 feed 进注册表、页面仍绑旧 epoch feed，
                # 新事件永远到不了（实测「点回滚后主窗不回滚、新消息也不再出现」，
                # 只能手动刷新）。每 5s 比对，换代即整窗快照重对齐。
                try:
                    _now = time.time()
                    if _now - cell["recheck"] >= _v4_recheck_gap(_f):
                        cell["recheck"] = _now
                        # 内存批：acquire=True 锁内原子取引用+计数
                        _f2 = v4hub.v4_main_feed(s, acquire=True)
                        # 判据取**对象身份**换代，不能只比 epoch：零产出临时
                        # feed 与随后建出的正式 feed 的 epoch 同值（都是
                        # s.log.epoch），只比 epoch 则永不切换 → 已订阅客户端
                        # 永久绑在空 feed 上（实测 rows=0、can_resume=False、
                        # 收不到任何 HIST/新行，只能刷新）。/rewind 换代同样由
                        # 身份变化覆盖。
                        if _f2 is not _f:
                            _f.sub_release()
                            cell["feed"] = _f2
                            _a, _t, sent = _snap_pair(_f2)
                            yield _a + _t
                            idle = 0.0
                            continue
                        _f2.sub_release()   # 同实例：本连接已持计数，退还刚取
                except Exception:
                    pass
            idle = min(idle + _tmo, 5.0)
            if idle >= 5.0:
                idle = 0.0
                yield "event:ka\ndata: {}\n\n"
    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@harness_bp.route("/sessions")
def harness_sessions():
    """会话列表（持久化元数据，新→旧）。
    last_active 取活对象内存值与 meta 的较大者——reader 每行更新内存
    last_active 但 sync_meta 只在元数据变更时落盘，纯对话（不改标题不切模型）
    时 meta 停在上次落盘时刻，列表时间会冻结（用户实锤「一直在对话却显示
    1 小时前」）。"""
    _meta_load()
    # 机器人未运行时其专属会话从列表隐藏（用户实锤「没登录怎么蹦出小助手」：
    # 那是此前登录期收到消息时创建并持久化的，登出/重启不清记录；登录后自动
    # 回来，只是不展示，历史元数据不删）。哪条是机器人的会话由起它的那个域
    # 说了算（它起的标题，SESSION_TITLE 也由它给）——本模块不写死那个标题；
    # 那个域不在时没有这种会话。
    _bot_running = False
    _bot_title = None
    try:
        _hb = _cap.lookup("lanzi", "bot")
        _ctl = getattr(_hb, "_controller", None)
        _bot_running = bool(_ctl and _ctl.status().get("running"))
        _bot_title = getattr(_hb, "SESSION_TITLE", None)
    except Exception:
        _bot_running = False
        _bot_title = None
    with _sessions_lock:
        live = {sid: (s.alive, s.busy, s.busy_since,
                      getattr(s, "last_active", 0)) for sid, s in _sessions.items()}
        # 在飞的后台 Bash 清单随会话列表下发（用户拍板「后台任务执行时，我得
        # 知道有几个后台在执行、运行多久了」）。走这条轮询路而不是 v4 事件投影，
        # 是因为它自带 F5/切会话后的恢复（活对象内存即真源），且不用给投影加
        # 一种新行类型。
        # _bg_shells 的增删发生在 reader 线程、不持本锁，迭代期间若恰好增删 key
        # 会抛 RuntimeError: dictionary changed size during iteration，整个
        # /sessions 500 一次（前端 catch 吞掉、下轮自愈，故不易察觉）。
        # 先 dict() 快照——拷贝是 C 层单次操作，不会与增删交错。
        bgshells = {sid: [dict(x) for x in list(dict(getattr(s, "_bg_shells", {})).values())[:20]]
                    for sid, s in _sessions.items()}
        # 各会话是否有「待回答的提问」——用户在 B 会话时也能看到 A 在等。
        # 判据取 s.ask 的未答状态（ask_open 登记、ask_answer/ask_cancel 收尾），
        # 与 ask_snapshot 同源，前端不必再逐会话轮询 /ask/poll。
        pending = {}
        for sid, s in _sessions.items():
            a = getattr(s, "ask", None)
            if a and not a.get("done"):
                pending[sid] = a.get("req_id") or ""
    items = []
    for sid, m in _meta.items():
        if _bot_title and not _bot_running and (m.get("title") or "") == _bot_title:
            continue
        alive, busy, busy_since, live_la = live.get(sid, (False, False, None, 0))
        if not busy:
            busy_since = None
        last_active = max(m.get("last_active", 0) or 0, live_la or 0)
        items.append({"sid": sid, "title": m.get("title") or "新会话",
                      "model": m.get("model"), "cwd": m.get("cwd", ""),
                      "permission": m.get("permission") or "auto",
                      "think": m.get("think"),
                      "session_id": m.get("session_id"), "has_history": bool(m.get("session_id")),
                      "created": m.get("created", 0), "last_active": last_active,
                      "alive": alive, "busy": busy, "busy_since": busy_since,
                      "ask_pending": pending.get(sid, ""),
                      "bg_shells": bgshells.get(sid) or [],
                      # 多方案并存：会话选的模型属于哪个方案（空 = 默认方案）
                      "conn": m.get("conn") or "",
                      "scheme": m.get("scheme") or ""})   # 会话**最近一次运行**的方案名（前端标注用，非拦截依据）
    items.sort(key=lambda x: -x["last_active"])
    _cur_scheme = ""
    _cur_win = 0
    try:
        from src.harness.claude_default import active_scheme_name, profile_ctx_window
        _cur_scheme = active_scheme_name()
        _cur_win = profile_ctx_window(_cur_scheme)
    except Exception:
        pass
    # 每个会话带**实际生效**的窗口，而不是「创建时方案快照的窗口」——会话 1M
    # 创建、后来切到 500K 方案并成功发送，活进程早已按 500K 跑，标签若还写 1M
    # 就是撒谎（用户实锤「现有会话标签也得同步/动态改」）。
    # 优先级：活对象内存窗口（读当前 settings，随切方案实时变）→ 该会话
    # 上次运行方案的快照窗口 → 当前方案窗口。
    try:
        from src.harness.claude_default import profile_ctx_window as _pw
        from src.harness import launch_cfg as _lc
        from .session import _live_ctx_used as _clu
        from .session import _session_ctx_window as _sw
        with _sessions_lock:
            objs = dict(_sessions)
        for it in items:
            _sid = it.get("sid")
            s = objs.get(_sid)
            win = 0
            if s is not None:
                try:
                    win = int(_sw(s) or 0)
                except Exception:
                    win = 0
            if not win:
                # 活对象不在（被 GC 回收过）：按会话档案算——它选的「方案 · 模型」
                # （多方案并存：窗口是那个模型的，不再是「当前方案」的）
                try:
                    win = int(_lc.window_of_meta(it) or 0)
                except Exception:
                    win = 0
            if not win:
                # 连档案都对不上（方案已被删）：退当前方案窗口（它下次就跑在当前方案下）
                win = int(_cur_win or 0)
            it["ctxWindow"] = win
            it["schemeWindow"] = _pw(it.get("scheme"))
            # 变橙的预警线随会话走：方案自己设了压缩阈值（比如 75）时预警线落在
            # 它前面 5 个点，不然用量在预警亮起之前就被自动压缩归零。
            # 会话卡徽章读这一项；圆环 / 胶囊 / 侧栏详情经 /ctx 读当前会话的那一对
            try:
                _cb = (_lc.compact_base(s._session_profile()) if s is not None
                       else _lc.compact_base_of_meta(it))
            except Exception:
                _cb = None
            it["compactPct"] = _cb if _cb else 90
            it["warnPct"] = int(_lc.warn_pct(win, _cb))
            # 已用量的便宜读数——只看内存里实时链记的最近一次主链请求输入侧
            # （session._live_ctx_used），不读转写（列表每 10 秒轮询一次，读盘的
            # 权威值走 /ctx 与发送前的守卫）。给会话卡「窗口快满了」的预警用；
            # 没有活对象、读不到、或读数超过窗口都是 0 = 不预警。读数只认单次
            # 请求口径（用户实锤「容量卡假满」：result 的 usage 是整回合累加值，
            # 会话卡会跟着假预警）
            used = _clu(s) if s is not None else 0
            it["ctxUsed"] = used if 0 < used <= win else 0
    except Exception:
        for it in items:
            it.setdefault("schemeWindow", 0)
            it.setdefault("ctxWindow", 0)
            it.setdefault("ctxUsed", 0)
            it.setdefault("compactPct", 90)
            it.setdefault("warnPct", 80)
    return jsonify({"ok": True, "sessions": items, "scheme": _cur_scheme,
                    "schemeWindow": _cur_win})


@harness_bp.route("/transcript")
def harness_transcript():
    """切回会话的历史气泡。?sid=。转写不存在返回 lines:[]（新会话空气泡）。"""
    s = _get_or_create(request.args.get("sid") or "")
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    # 跨进程残留 hold 对账（切回会话必经）——上一进程 emit 的 turn_hold 在进程
    # 死亡后残留事件流，前端重放即永久挂死；后端无回合在跑时补发 turn_complete
    # 解锁（详见 session.stale_hold_repair）
    try:
        s.stale_hold_repair()
    except Exception:
        pass
    _warm_old_session(s)
    # 水位在**读文件之前**捕获：解析大会话可达百毫秒，期间 emit
    # 的事件行先于读窗不入 lines、又 ≤ 应答 seq，旧水位会把它们判为「已含」跳过
    # =从账与 DOM 双丢。lines_seq=读窗前快照：_sq > lines_seq 的 live 行前端一律
    # 保尾拼接（宁毫秒级重复 assistant/thinking，不丢消息）
    _seq0 = s._seq
    lines = transcript_lines(s)
    _dln_inject(lines)   # Edit/MultiEdit 行注入真实行号（权威下发）
    return jsonify({"ok": True, "lines": lines or [], "alive": s.alive,
                    "busy": s.busy, "busy_since": s.busy_since,
                    "model": s.model, "title": s.title, "seq": s._seq,
                    "lines_seq": _seq0, "epoch": s.log.epoch})


# Edit/MultiEdit diff 真实行号定位（用户需求「代码编辑看不到真实改动行号」）。
# POST {sid?, path, news:[new_string,...]}。前端在 tool_result（文件已写盘）后
# 调用——读改后文件按序（游标递增，MultiEdit 后续编辑在更后位置）定位各
# new_string 的起始行（1-based，首行+整段连续匹配防同文本误配），返回
# {ok, lines:[行号|null,...]}。找不到（该处后续又被改/文件移动）返回 null，
# 前端保持相对行号不造假。只回行号不回文件内容（本地 127.0.0.1 单用户环境，
# 与 /transcript 同信任域）；8MB/文本限定档，超大或二进制直接拒。
@harness_bp.route("/diff_lines", methods=["POST"])
def harness_diff_lines():
    j = request.get_json(silent=True) or {}
    path = str(j.get("path") or "")
    news = j.get("news")
    if not path or not isinstance(news, list) or not news:
        return jsonify({"ok": False, "err": "参数缺失"}), 400
    if not os.path.isfile(path):
        return jsonify({"ok": False, "err": "文件不存在"}), 404
    try:
        if os.path.getsize(path) > 8 * 1024 * 1024:
            return jsonify({"ok": False, "err": "文件过大"}), 413
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            fl = f.read().split("\n")
    except OSError as e:
        return jsonify({"ok": False, "err": "读取失败: %s" % e}), 500
    lines = []
    cur = 0
    for s in news:
        pat = str(s or "").split("\n")
        if not pat or (len(pat) == 1 and pat[0] == ""):
            lines.append(None)
            continue
        hit = None
        for i in range(cur, max(cur, len(fl) - len(pat) + 1)):
            if fl[i] == pat[0] and fl[i:i + len(pat)] == pat:
                hit = i
                break
        if hit is None:
            lines.append(None)
            continue
        # 全文重复命中二义（改动块与他处既有块同文）——首 match 可能命中旧块
        # 而非真改动位，回填出「假真实行号」。全文同 pat 完整匹配数 >1 时按
        # 「歧义不造假」弃定位
        _amb = False
        for i in range(0, len(fl) - len(pat) + 1):
            if i != hit and fl[i] == pat[0] and fl[i:i + len(pat)] == pat:
                _amb = True
                break
        if _amb:
            lines.append(None)
            continue
        lines.append(hit + 1)
        cur = hit + len(pat)   # 游标推进：MultiEdit 同文件多处编辑按序不回扫
    return jsonify({"ok": True, "lines": lines})




# ---- SendMessage/胶囊点击 → 无条件直达子代理（解析接口） ----

_SUBAGENT_RESOLVE_CACHE = {}          # (sid, tid) → dict（FIFO 128）
_SUBAGENT_RESOLVE_KEYS = []
_SUBAGENT_RESOLVE_LOCK = threading.Lock()   # Flask threaded：多标签并发点胶囊时读写兜住
_AGENTID_RE = re.compile(r"^[0-9a-zA-Z_-]{8,64}$")


def _resolve_cache_put(key, val):
    """进程内结果记忆（FIFO 128）：同 tid 二次点击零成本。持锁读写。"""
    with _SUBAGENT_RESOLVE_LOCK:
        if key in _SUBAGENT_RESOLVE_CACHE:
            return
        _SUBAGENT_RESOLVE_CACHE[key] = val
        _SUBAGENT_RESOLVE_KEYS.append(key)
        while len(_SUBAGENT_RESOLVE_KEYS) > 128:
            _SUBAGENT_RESOLVE_CACHE.pop(_SUBAGENT_RESOLVE_KEYS.pop(0), None)


@harness_bp.route("/subagent_resolve")
def harness_subagent_resolve():
    """tid（tool_use_id | task_id | agentId）→ 解析出真实 agentId
    （用户硬性要求「任何情况下点开胶囊/SendMessage 必达原子代理」）。
    处理序：①O(1) 快判（tid 本身有转写=agent；tasks/<tid>.output 存在=后台
    命令任务）②扫主会话转写 jsonl（血统链，子串门控命中行才 json.loads，
    55MB 实测 0.23s）提 SendMessage 的 to/result 双侧 agentId。全 miss →
    kind:notfound。任何异常降级 notfound（对齐「绝不 500」口径）。进程内
    FIFO 128 缓存，同 tid 二次点击零成本。"""
    s = _get_or_create(request.args.get("sid") or "")
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    tid = (request.args.get("tid") or "").strip()
    if not tid or not re.match(r"^[0-9a-zA-Z_-]{8,64}$", tid):
        return jsonify({"ok": False, "err": "tid 参数非法"}), 400
    key = (s.sid, tid)
    with _SUBAGENT_RESOLVE_LOCK:
        hit = _SUBAGENT_RESOLVE_CACHE.get(key)
    if hit is not None:
        return jsonify({"ok": True, **hit})
    res = {"kind": "notfound"}
    try:
        import glob as _g
        csids = [x for x in (list(getattr(s, "lineage", None) or [])
                             + [s.session_id]) if x]
        main_dir = None
        for csid in csids:
            for cand in _g.glob(os.path.join(os.path.expanduser("~"), ".claude",
                                             "projects", "*", csid + ".jsonl")):
                main_dir = os.path.dirname(cand)
                break
            if main_dir:
                break
        # ①O(1) 快判（序敏感：先 agent 后 task——同 tid 既有真实子代理转写
        #   又有 tasks/<tid>.output 时（CLI 启动即建 0 字节占位文件），占位
        #   文件不得抢走真实转写的身份）：
        #   projects jsonl / subagents jsonl 两形态转写存在 = agentId
        if main_dir:
            for p in _subagent_transcript_candidates(main_dir, csids, tid):
                if ".output" in os.path.basename(p):
                    continue        # tasks output 不算子代理转写证据
                if os.path.isfile(p):
                    res = {"kind": "agent", "agentId": tid}
                    break
        # ②tasks/<tid>.output 存在 = 后台命令任务（Bash run_in_background）
        if res["kind"] == "notfound":
            la = os.environ.get("LOCALAPPDATA")
            if la and main_dir:
                for csid in csids or []:
                    if os.path.isfile(os.path.join(
                            la, "Temp", "claude", os.path.basename(main_dir),
                            csid, "tasks", tid + ".output")):
                        res = {"kind": "task", "taskId": tid}
                        break
        # ③扫主会话转写：tool_use 侧（SendMessage.to / Task 描述）+
        #   tool_result 侧（resumedAgentId / agentId 多形态）
        if res["kind"] == "notfound" and main_dir:
            files = []
            for csid in csids:
                fp = os.path.join(main_dir, csid + ".jsonl")
                if os.path.isfile(fp):
                    files.append(fp)
            _id_re = re.compile(r"^[0-9a-zA-Z_-]{8,64}$")
            _aid_res = [re.compile(p) for p in (
                r"resumedAgentId[\"':\s]+([0-9a-zA-Z_-]{8,64})",
                r"[\"']agentId[\"'][:\s]+[\"']([0-9a-zA-Z_-]{8,64})[\"']",
                r"(?<![a-zA-Z])agentId[\"':\s]+([0-9a-zA-Z_-]{8,64})",
                r'from "([0-9a-zA-Z_-]{8,64})" \(its SubagentHandback')]
            agent_id = to_name = None
            t_type = t_desc = ""
            for fp in files:
                try:
                    with open(fp, "r", encoding="utf-8", errors="replace") as f:
                        for raw in f:
                            if tid not in raw:
                                continue        # 子串门控：命中行才 json.loads
                            try:
                                o = json.loads(raw)
                            except Exception:
                                continue
                            if not isinstance(o, dict):
                                continue
                            m = o.get("message") or {}
                            content = m.get("content")
                            blocks = content if isinstance(content, list) else []
                            for b in blocks:
                                if not isinstance(b, dict):
                                    continue
                                if b.get("type") == "tool_use" and b.get("id") == tid:
                                    inp = b.get("input") or {}
                                    to = str(inp.get("to") or "")
                                    if _id_re.match(to):
                                        agent_id = to
                                    elif to:
                                        to_name = to
                                    if (b.get("name") or "") in ("Task", "Agent"):
                                        t_type = inp.get("subagent_type") or inp.get("agent_type") or "Task"
                                        t_desc = str(inp.get("description") or "")[:120]
                                elif b.get("type") == "tool_result" and b.get("tool_use_id") == tid:
                                    txt = ""
                                    bc = b.get("content")
                                    if isinstance(bc, str):
                                        txt = bc
                                    elif isinstance(bc, list):
                                        txt = "\n".join(
                                            x.get("text", "") for x in bc
                                            if isinstance(x, dict))
                                    for rx in _aid_res:
                                        mm = rx.search(txt)
                                        if mm:
                                            agent_id = mm.group(1)
                                            break
                            if agent_id:
                                break
                except Exception:
                    continue
                if agent_id:
                    break
            # 第三正则可能从 tool_result 散文（如报错文案）误吞伪 agentId——
            # 命中后必须先验转写候选真实存在才置信 agent，否则降 toName/notfound
            # （「转写或在别处」由前端横幅承接）
            if agent_id and _id_re.match(agent_id):
                tr = False
                for p in _subagent_transcript_candidates(main_dir, csids, agent_id):
                    if os.path.isfile(p):
                        tr = True
                        break
                if tr:
                    res = {"kind": "agent", "agentId": agent_id, "transcript": True}
                    if t_type:
                        res["type"] = t_type
                    if t_desc:
                        res["desc"] = t_desc
                elif to_name:
                    res = {"kind": "toName", "toName": to_name}
            elif to_name:
                res = {"kind": "toName", "toName": to_name}
    except Exception as _e:
        log.warning("subagent_resolve fail: %r", _e)
        res = {"kind": "notfound"}
    # 只缓存终态（agent/task）：toName/notfound 是瞬态（send→result 落盘窗口/
    # 转写未刷盘），缓存会把包装 tid 的跳转钉死到进程重启，违反「任何情况必达」
    if res.get("kind") in ("agent", "task"):
        _resolve_cache_put(key, res)
    return jsonify({"ok": True, **res})


def _zcode_materialize_once(s, agent):
    """把一个子会话到目前为止的过程行同步进物化文件（只同步文件；投影建不建看那边有没有人在看）。
    任何一步没成都不当回事：调用方是 2 秒一轮的轮询，下一拍再来。"""
    try:
        from .subagent_watch import push_paths_once
        push_paths_once(s, agent, [])
    except Exception:
        log.debug("物化子会话过程行没成 sid=%s agent=%s", getattr(s, "sid", None), agent, exc_info=True)


def _zcode_materialized_current(sid, agent):
    """归基座管的子代理当前这一代的物化文件；一代都还没有返回 None。没换过代就是基础文件；
    换过代（库里的行与文件对不上，另起了 agent-<号>.N.jsonl）就是同号里序号最大的那一代。
    agent 由接口校验过（只有字母、数字、下划线与连字符），拼进通配里不会带出别的文件。"""
    import glob as _g
    import re as _re
    from . import zcode_subagents as _zsub
    base = _zsub.materialized_path(sid, agent)
    if not base:
        return None
    stem = base[:-len(".jsonl")]
    best, n_best = (base if os.path.isfile(base) else None), 1
    for p in _g.glob(stem + ".*.jsonl"):
        tail = p[len(stem) + 1:-len(".jsonl")]
        if _re.fullmatch(r"[0-9]+", tail) and int(tail) > n_best and os.path.isfile(p):
            best, n_best = p, int(tail)
    return best


@harness_bp.route("/subagent_tail")
def harness_subagent_tail():
    """子代理转写增量尾读——运行中段实时思考的数据源。
    ?sid=&agent=<agentId>&offset=<n> → {ok, found, text, offset}。
    背景：CLI stream-json 不转发子代理（sidechain）thinking 块（实测 112 事件
    0 块 vs 转写落盘 146 块），而 tasks\\<id>.output 实时落盘含全部思考。前端
    对运行中段 2s 轮询本接口：从 offset 读到文件尾，只消费到最后一个行边界
    （半行留待下次——JSONL 行边界切不会截断 UTF-8 多字节序列），返回新增完整
    行的原文与消费后的新 offset。found=False = 转写不存在（协作包装/旧会话/
    尚未落盘）——前端静默跳过下轮再试。
    归基座管（ZCode）的会话没有旧转写：读它的物化文件——子会话的过程行由
    watcher 照会话库写进会话目录，形状与转写同构。"""
    s = _get_or_create(request.args.get("sid") or "")
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    agent = (request.args.get("agent") or "").strip()
    if not agent or not _AGENTID_RE.match(agent):
        return jsonify({"ok": False, "err": "agent 参数非法"}), 400
    try:
        offset = max(0, int(request.args.get("offset") or 0))
    except (TypeError, ValueError):
        # 非数字与「非法 400」口径一致——静默回 0 会重读全文件、把已消费的
        # 思考块再吐一遍（前端 offset 账目被破坏）
        return jsonify({"ok": False, "err": "offset 参数非法"}), 400
    import glob as _g
    csids = [x for x in (list(getattr(s, "lineage", None) or [])
                         + [s.session_id]) if x]
    main_dir = None
    for csid in csids:
        for cand in _g.glob(os.path.join(os.path.expanduser("~"), ".claude",
                                         "projects", "*", csid + ".jsonl")):
            main_dir = os.path.dirname(cand)
            break
        if main_dir:
            break
    candidates = (_subagent_transcript_candidates(main_dir, csids, agent) if main_dir else [])
    # 归基座管的会话没有旧转写：子会话的过程行物化在会话目录下（行形状与转写同构，就是按这个接口
    # 的消费者设计的）。还没物化过的（子代理刚派出去、窗格没开过）现物化一次——只同步文件，
    # 建不建投影另有人管；之后由 watcher 往后追加，轮询不再触发。读的是当前这一代：换过代的
    # 子代理，基础文件还在但早已不再往后写，只认它读到的就停在换代前
    from . import zcode_store as _zstore
    if (getattr(s, "engine", None) or _zstore.engine_of(s.session_id)) == _zstore.ZCODE:
        from . import zcode_subagents as _zsub
        current = _zcode_materialized_current(s.sid, agent)
        if not current and _zsub.materialized_path(s.sid, agent):
            _zcode_materialize_once(s, agent)
            current = _zcode_materialized_current(s.sid, agent)
        if current:
            candidates = list(candidates) + [current]
    # 候选路径依序试（与回放/段注入同源）；跳过 0 字节文件——现行 CLI 会预建
    # 空的 tasks\<id>.output（恒 0 字节不写），isfile 命中即返回会把有数据的
    # subagents jsonl（第三源）永久堵死：运行中轮询与完成回填都只能看到空转写
    # =思考全程断供。size 读取在 try 内（含 0 字节判定）——isfile 通过后文件
    # 被删的竞态也不裸抛
    for p in candidates:
        if not os.path.isfile(p):
            continue
        try:
            size = os.path.getsize(p)
            if size <= 0:
                continue
            if size <= offset:
                # 无新增（半行也暂不吐）——offset 原样返回
                return jsonify({"ok": True, "found": True, "text": "", "offset": offset})
            with open(p, "rb") as f:
                f.seek(offset)
                chunk = f.read()
            # 只消费到最后一个行边界（含换行字节）；无完整行（还在写半行）不消费
            cut = chunk.rfind(b"\n")
            if cut < 0:
                return jsonify({"ok": True, "found": True, "text": "", "offset": offset})
            consumed = chunk[:cut + 1]
            return jsonify({"ok": True, "found": True,
                            "text": consumed.decode("utf-8", errors="replace"),
                            "offset": offset + cut + 1})
        except OSError:
            continue
        except Exception as _e:
            # 单候选任何异常（脏转写/句柄竞态）都试下一候选，绝不 500
            log.warning("subagent_tail candidate fail: %r", _e)
            continue
    return jsonify({"ok": True, "found": False, "text": "", "offset": offset})


@harness_bp.route("/agents")
def harness_agents():
    """子代理冷查询投影（ZCode 式，唯一真源=磁盘）。

    ?sid= → {ok, agents:{agentId(或pending:tid)→条目}, tidMap, rev}
    条目：{agentId, found, type, desc(任务名), status(running/done/err/
    interrupted[+lost]), t0, doneAt, rounds(续派轮数), lastActive, tids[],
    bg, tokens, toolN, brief}。前端胶囊/目录/动态/分页全部从它派生。
    每次查询从主会话 jsonl（水位增量吸收）+子代理转写尾探+meta.json
    现算——F5/切会话/后端重启的正确性由数据源构造性保证（续派重复/假完成/
    名字不对/bg假done 一类问题从这里根治）。"""
    s = _get_or_create(request.args.get("sid") or "")
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    try:
        from .subagent_readmodel import get_model
        proj = get_model(request.args.get("sid") or "").refresh(s)
        return jsonify({"ok": True, "agents": proj["agents"],
                        "tidMap": proj["tidMap"], "rev": proj["rev"]})
    except Exception as _e:
        log.warning("cold agents fail %r", _e)
        return jsonify({"ok": False, "err": "cold:%r" % _e}), 500


@harness_bp.route("/rename", methods=["POST"])
def harness_rename():
    data = request.get_json(force=True, silent=True) or {}
    sid = (data.get("sid") or "").strip()
    title = (data.get("title") or "").strip()[:60]
    s = _get_or_create(sid)
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    s.title = title or "新会话"
    s.sync_meta()
    return jsonify({"ok": True, "title": s.title})


def _zcode_base_ids(sid, s):
    """会话在 ZCode 那头用过的基座会话号：当前那个与换代前的历代（血统链）。存储目录
    里按它们归档的子代理输出等随会话删。会话对象不在内存时取元数据里的。"""
    get = ((lambda k: getattr(s, k, None)) if s is not None
           else (lambda k: (_meta.get(sid) or {}).get(k)))
    ids = list(get("lineage") or []) + [get("session_id")]
    return [x for x in ids if isinstance(x, str) and x]


def _delete_one(sid, zcode_left=None):
    """删一个会话在后端的全部痕迹（不做级联——级联在 harness_delete）。返回它
    原来的会话对象（不在内存就是 None）。zcode_left 给了是个清单：ZCode 那头没删干净的
    会话号追加进去——里面有密钥与令牌的复制件，要让用户知道。"""
    with _sessions_lock:
        s = _sessions.pop(sid, None)
    # readmodel（含全量事实表）随会话删除同步回收——否则滞留后端进程生命周期，
    # 长期累积泄漏；v4 投影 feed 同步回收
    try:
        from .subagent_readmodel import _models, _models_lock
        with _models_lock:
            _models.pop(sid, None)
    except Exception:
        pass
    # 物化文件的进程内记录（每个子代理全部行的 uuid）跟着会话丢：文件随会话目录删了，记录却要等到
    # watcher 下一拍回收——那一拍之前它还占着，一个几千行的子代理是上百 KB
    try:
        from . import zcode_subagents
        zcode_subagents.forget(sid)
    except Exception:
        pass
    try:
        from . import v4hub
        v4hub.v4_drop_session(sid)
    except Exception:
        pass
    if s:
        s.close()
    with _meta_lock:
        _meta_load()
        zcode_ids = _zcode_base_ids(sid, s)      # 元数据里还有这一条的时候取
        _meta.pop(sid, None)
        _meta_tombstones.add(sid)   # 盘面上那条也别让 _meta_save 合并回来
    _meta_save()
    # 会话删除 → wseq 高水位小文件与持久日志一并清（否则每删一个会话就在
    # 数据目录里留下孤儿，日志还会占着位）
    try:
        from ..eventlog.store import drop_journal, drop_wseq_file
        # 先关常开句柄再删文件（Windows 下打开的文件删不掉）。两份都永久关停：读线程可能
        # 还在途，只放手里的句柄的话，晚到的一条事件会把刚删掉的文件重建出来
        try:
            if s is not None:
                s.log.store.close_wseq()
                s.log.store.shutdown_journal()
        except Exception:
            pass
        drop_wseq_file(sid)
        drop_journal(sid)
    except Exception:
        pass
    # ZCode 会话目录（会话库、带明文密钥的 provider 配置、私有 home）与存储目录里按会话号归档的
    # 数据随会话删，否则密钥在数据目录里留到没人记得；私有 home 里指向用户真实目录的链接只拆、
    # 不顺着进去。附属会话（侧边问答、工作流子会话、子代理子会话）的父子关系只在会话库里——目录
    # 一删就查不到了，先把它名下的会话号读齐再动手
    try:
        from . import zcode_store
        owned = zcode_store.owned_session_ids(sid, zcode_ids)
    except Exception:
        log.warning("读会话 %s 名下的附属会话失败，只按档案里的会话号清", sid, exc_info=True)
        owned = zcode_ids
    try:
        from .zcode_launch_cfg import remove_session_dir
        if remove_session_dir(sid, owned) and zcode_left is not None:
            zcode_left.append(sid)
    except Exception:
        log.warning("删会话 %s 的 ZCode 会话目录失败", sid, exc_info=True)
    return s


def _zcode_sweep():
    """补扫 ZCode 那头删会话没删干净的残留：待清清单里的重新删，清单之外认得出的残骸一并清
    （见 zcode_launch_cfg.sweep_pending）。档案里与内存里的会话号都算还活着：清单里有它的销号、
    不动它的目录，残骸里也不认它。库里有会话行的目录是找回功能的对象，不碰；库建出来了却一条
    会话行都没有的（什么都没聊过）照残骸清（zcode_store.store_is_virgin）。返回
    {"cleaned": [会话号…], "left": [会话号…]}；补扫自己出错只告警，当成什么都没清。"""
    try:
        from . import zcode_launch_cfg, zcode_store
        with _meta_lock:
            _meta_load()
            known = set(_meta)
        with _sessions_lock:
            known |= set(_sessions)
        return zcode_launch_cfg.sweep_pending(known, virgin=zcode_store.store_is_virgin)
    except Exception:
        log.warning("补扫 ZCode 那头删会话的残留失败", exc_info=True)
        return {"cleaned": [], "left": []}


def _zcode_sweep_boot():
    """启动后置钩子：删会话时被占着没删干净的目录（里面有密钥与令牌的复制件）从此再没有代码
    回来删它——进程起来一会儿之后补扫一遍。该不该在这个进程跑由本函数自己判：只在 worker
    进程（CLAUDE_WORKER_PORT 由壳注入）、或单进程排障形态且 FC_APP_BOOT=1 时跑；测试与
    临时实例不起。"""
    if not os.environ.get("CLAUDE_WORKER_PORT") and not (
            os.environ.get("CLAUDE_INLINE") == "1" and os.environ.get("FC_APP_BOOT") == "1"):
        return
    done = _zcode_sweep()
    if done["cleaned"] or done["left"]:
        log.info("补扫删会话的残留：清掉 %d 个，仍没删干净 %d 个", len(done["cleaned"]), len(done["left"]))


def _register_zcode_sweep():
    from src.core import registry as _reg
    # 晚一点起：上一个后端进程退出后句柄要过几秒才放开，它临走前没删干净的那些这时才删得动
    _reg.register_boot_hook("zcode-sweep", _zcode_sweep_boot, delay=15.0)


_register_zcode_sweep()


@harness_bp.route("/delete", methods=["POST"])
def harness_delete():
    """删会话：杀进程 + 删元数据 + 删 ZCode 会话数据（旧版 Claude jsonl 转写只读保留）。body: {sid}。"""
    data = request.get_json(force=True, silent=True) or {}
    sid = (data.get("sid") or "").strip()
    zcode_left = []
    _delete_one(sid, zcode_left)
    if not zcode_left:
        return jsonify({"ok": True})
    # 有会话在 ZCode 那边的目录没删干净（文件被占着，已告警；记进了待清清单，下次启动补扫）：单独
    # 带一项，好让界面提示
    return jsonify({"ok": True, "zcode_left": zcode_left})


_RECOVER_TEST_RE = re.compile(
    r"^(你好|hi\b|hello|test|测试|ping|1\+1"
    r"|只回复|回复(一个字|两个字|ok\b|hi\b|exactly)|reply with|respond with"
    r"|从\s*1\s*数到|数到\s*\d+"
    r"|记住暗号|记住你不能识图|你是一个?专门识图|你是识图会话"
    r"|call the (mcp )?tool|use the \w+ tool|run the bash command"
    r"|用 (mcp__|read 工具|bash 工具|listagents|sendmessage|ansi)"
    r"|请(用 bash 工具|直接回答|只回复|深入思考|做两件事|做三件事|调用|输出)"
    r"|输出一段)",
    re.I)


def _recover_useless(human, title, size):
    """找回列表里不列的会话（用户定调：只留真正的会话）：
    - 人工消息为 0 → 跨会话协作的后台从会话，恢复出来只有陌生干活记录；
    - 首条人工消息命中测试句式（hi/只回复/从1数到/暗号/探测脚本指令等）→ 测代理 / 测工具留下的垃圾；
    - 人工消息 ≤1 且文件 <100KB → 一句话探测会话，无实质内容。"""
    return (not human
            or _RECOVER_TEST_RE.match(title or "")
            or (human <= 1 and size < 100 * 1024))


def _recover_claimed(have):
    """库那一路还找得回的基座会话，迁过历史的也认领它们的旧转写（血统链记在迁移备份里）：注册表
    条目丢失期间，两路指向的是同一个会话，列表里不该出现两条、点错就回到旧引擎。返回 (库里的会话
    行, 并上这些认领之后的集合)。"""
    from . import zcode_migrate as zm, zcode_store
    try:
        rows = zcode_store.list_sessions()
    except Exception:
        rows = []
    known = {m.get("sid") for m in _meta.values()}
    live = {r["session_id"] for r in rows if r["sid"] not in known}
    for sess, olds in zm.lineages_by_session().items():
        if sess in live:
            have.update(olds)
    return rows, have


def _recover_scan():
    """扫描磁盘上没进注册表的会话（数据自救：列表的兜底入口）：旧转写 jsonl 与基座会话库两路。

    列表唯一来源是 claude_harness.json，它一旦被清（写入撕裂/多开互相
    覆盖）会话就"看不见"了，但转写还在 ~/.claude/projects/ 下、基座会话库还在工具目录的
    data/zcode/sessions/ 下。这里把注册表里没有的全列出来，标题取首条人工消息（库那一路取
    基座记的标题），cwd/时间取真实值。转写那一路只读文件头，几十 MB 的转写也不会卡；
    库那一路见 _recover_scan_store。无用会话直接屏蔽（_recover_useless）。
    """
    _meta_load()
    # 注册表里的条目认领血统链上的历代会话号（回放按 lineage + session_id 串接读转写，这里是同一
    # 个口径）：续命换过号的、迁进基座的，它们的旧转写都属于现存会话，不是孤儿
    have = {x for m in _meta.values() for x in ([m.get("session_id")] + list(m.get("lineage") or [])) if x}
    store_rows, have = _recover_claimed(have)
    proj = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    items = []
    if not os.path.isdir(proj):
        return _recover_scan_store(have, store_rows)
    for d in os.listdir(proj):
        dd = os.path.join(proj, d)
        if not os.path.isdir(dd) or d.startswith("."):
            continue          # 排除 .trash-* 之类人工归档目录，只认项目编码目录
        for fn in os.listdir(dd):
            if not fn.endswith(".jsonl"):
                continue
            csid = fn[:-len(".jsonl")]
            if csid in have:
                continue
            fp = os.path.join(dd, fn)
            try:
                st = os.stat(fp)
            except OSError:
                continue
            title, cwd = "", ""
            human = 0
            truncated = False
            try:
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    for i, line in enumerate(f):
                        if i >= 200:
                            truncated = True
                            break
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            o = json.loads(line)
                        except Exception:
                            continue
                        if not cwd and o.get("cwd"):
                            cwd = o["cwd"]
                        if o.get("type") != "user" or o.get("isSynthetic") or o.get("parent_tool_use_id"):
                            continue
                        c = (o.get("message") or {}).get("content")
                        txt = ""
                        if isinstance(c, str):
                            txt = c
                        elif isinstance(c, list):
                            if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
                                continue
                            txt = next((b.get("text", "") for b in c
                                        if isinstance(b, dict) and b.get("type") == "text"), "")
                        txt = txt.strip()
                        # 跳过 CLI 命令包装/跨会话消息——都不是人话标题；剩下的才算
                        # 人工消息。协作从会话一条人工都没有，恢复它们只会让用户点开
                        # 看到一堆陌生干活记录（实测误导：把这种会话恢复出来，用户
                        # 点开以为聊天历史全丢）。人工消息为 0 的不列出。
                        if not txt or txt.startswith(("<", "Another Claude", "[Image:")):
                            continue
                        human += 1
                        if not title:
                            title = txt
                        # 不提前 break：human 要数准（屏蔽判定 + 前端「你的消息×N」都靠它）
            except OSError:
                continue
            if _recover_useless(human, title, st.st_size):
                continue
            items.append({"session_id": csid, "human": human, "human_more": truncated,
                          "title": (title or "").replace("\n", " ").strip()[:60] or "（无标题会话）",
                          "cwd": cwd, "size": st.st_size,
                          "last_active": int(st.st_mtime * 1000)})
    items.extend(_recover_scan_store(have, store_rows))
    items.sort(key=lambda x: -x["last_active"])
    return items


def _recover_scan_store(have, rows=None):
    """找回的第二路：工具目录下的基座会话库。一个会话目录只列最近活跃的那一个顶层会话——目录名
    就是本工程的会话号，同一目录列出两个，找回时后一个会盖掉前一个的注册表条目。注册表里已有
    这个会话目录名或这个基座会话号的都不列；在待清清单里的也不列——那是用户删过、目录还没删干净
    的（库被占着没删掉），列出来找回去，下一次启动补扫就把它连库删了。条目比转写那一路多一项
    sid（会话目录名）：找回时必须沿用它，库就在那个目录下。rows 是库里的会话行（_recover_scan
    已经取过一遍的不必再取）。"""
    from . import zcode_launch_cfg as zl, zcode_store
    try:
        _meta_load()
        known = {m.get("sid") for m in _meta.values()}
        dying = set(zl.pending_sessions())      # 用户删过、目录还没删干净的：找回与正在删不能同时成立
        rows = rows if rows is not None else zcode_store.list_sessions()
    except Exception:
        return []
    items, seen_dir = [], set()
    for r in rows:
        if r["sid"] in seen_dir or r["sid"] in known or r["sid"] in dying or r["session_id"] in have:
            continue
        title = re.sub(r"\s+", " ", r.get("title") or "").strip()[:60]
        if _recover_useless(int(r.get("human") or 0), title, int(r.get("size") or 0)):
            continue
        # 认下一条才占住这个目录：最近活跃的那条被屏蔽时，同目录更早的正经会话还列得出来
        seen_dir.add(r["sid"])
        items.append({"session_id": r["session_id"], "sid": r["sid"],
                      "human": int(r.get("human") or 0), "human_more": False,
                      "title": title or "（无标题会话）", "cwd": r.get("cwd") or "",
                      "size": int(r.get("size") or 0),
                      "last_active": int(r.get("last_active") or r.get("created") or 0),
                      "engine": "zcode"})
    return items


@harness_bp.route("/recoverable")
def harness_recoverable():
    """列出可恢复的孤儿会话（盘上有转写、注册表没条目）。"""
    try:
        items = _recover_scan()
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500
    return jsonify({"ok": True, "items": items})


def _recover_identity(old, pick):
    """找回的基座会话归哪个模型、哪个方案。迁过历史的拿迁移前档案里记的；不是迁来的（或档案里
    没记）按会话库里消息上记的模型与供应方——供应方是方案的固定路由标签，反查得回方案。
    返回 (model, conn, scheme)，拿不到的是 None。不带全的话会话接不上话：基座认库里记着的供应方，
    启动配置里没有它，一发就报「Provider Registry 中不存在 Model」。"""
    from . import zcode_launch_cfg as zl
    prof = zl.profile_by_provider(pick.get("provider")) if pick else None
    conn = old.get("conn") or (prof.get("name") if prof else None) or None
    return (old.get("model") or (pick.get("model") or None) or None,
            conn, old.get("scheme") or conn)


def _recover_from_store(csid, sid_hint, data):
    """按会话库找回：基座会话的库还在工具目录下、注册表里没了条目。会话号与目录名只认库里扫出来
    的那一对（不信任请求里带来的路径），沿原来的会话目录名重建条目——库就在那个目录下，另起一个
    号这条会话就接不回它自己的历史。迁过历史的，迁移前的档案（模型、方案、思考档、权限…）与
    迁移时刻、血统链从迁移备份里带回来。找回之后它就是一条活会话：待清清单里有的销号。"""
    from . import zcode_migrate as zm, zcode_store
    for item in zcode_store.list_sessions():
        if item["session_id"] != csid or (sid_hint and item["sid"] != sid_hint):
            continue
        _meta_load()
        if item["sid"] in _meta:
            return jsonify({"ok": True, "sid": item["sid"]})
        rec = zm.recovery_of(item["sid"], item["session_id"])
        old = rec.get("meta") or {}
        pick = {} if old.get("model") and old.get("conn") else zcode_store.model_of(item["sid"], item["session_id"])
        model, conn, scheme = _recover_identity(old, pick)
        cwd = old.get("cwd") or item.get("cwd") or ""
        s = HarnessSession(item["sid"],
                           cwd=cwd if os.path.isdir(cwd) else os.path.expanduser("~"),
                           model=model, session_id=item["session_id"],
                           title=(data.get("title") or "").strip()[:60]
                           or re.sub(r"\s+", " ", old.get("title") or item.get("title") or "").strip()[:60]
                           or "恢复的会话",
                           name=old.get("name"), permission=old.get("permission"), think=old.get("think"),
                           lineage=rec.get("lineage") or None, conn=conn,
                           engine="zcode", migrated_at=int(rec.get("migrated_at") or 0),
                           migrated_dropped=int(rec.get("dropped_turns") or 0),
                           migrated_cut=int(rec.get("kept_from") or 0))
        s.scheme = scheme
        s.created = int(old.get("created") or item.get("created") or item.get("last_active") or 0) or s.created
        s.last_active = int(item.get("last_active") or 0) or s.created
        s.sync_meta()
        # 找回与「正在删」不能同时成立：待清清单里有它的销号、撤销登记——留着的话，下一次启动补扫
        # 会把这条刚找回来的会话连库删掉。登记不成也不挡找回：补扫见到它在档案里，自己会销号
        from .zcode_launch_cfg import release_pending
        try:
            release_pending(s.sid)
        except Exception:
            log.warning("找回会话 %s 之后没能从待清清单里销号", s.sid, exc_info=True)
        return jsonify({"ok": True, "sid": s.sid})
    return jsonify({"ok": False, "err": "会话库里没找到该会话"}), 404


@harness_bp.route("/recover", methods=["POST"])
def harness_recover():
    """把盘上的孤儿会话找回列表：补注册表条目（不启动进程，发消息才复活）。
    body: {session_id, title?, sid?}。session_id 是基座会话号的按会话库找回（_recover_from_store）；
    否则按 ~/.claude 下的转写找回，cwd 取转写内的真实值。"""
    data = request.get_json(force=True, silent=True) or {}
    csid = (data.get("session_id") or "").strip()
    sid_hint = (data.get("sid") or "").strip()
    if sid_hint or csid.startswith("sess_"):
        return _recover_from_store(csid, sid_hint, data)
    if (not csid or "/" in csid or "\\" in csid or ".." in csid
            or not all(ch in "0123456789abcdef-" for ch in csid.lower())):
        return jsonify({"ok": False, "err": "非法 session_id"}), 400
    # 这个会话号已经被注册表里的某条会话认领（血统链上的旧号）：找回就是回到那条会话，不另建一条
    _meta_load()
    owner = next((m["sid"] for m in _meta.values() if m.get("sid") and csid in (
        [m.get("session_id")] + list(m.get("lineage") or []))), None)
    if owner:
        return jsonify({"ok": True, "sid": owner})
    # 没有登记的条目、但库那一路还找得回它的基座会话（迁过历史的，血统链记在迁移备份里）：
    # 按库找回，不从旧转写另建一条回到旧引擎的
    from . import zcode_migrate as _zm, zcode_store as _zs
    sess = next((s for s, olds in _zm.lineages_by_session().items() if csid in olds), None)
    if sess and any(r["session_id"] == sess for r in _zs.list_sessions()):
        return _recover_from_store(sess, "", data)
    proj = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    hit = None
    if os.path.isdir(proj):
        for d in os.listdir(proj):
            p = os.path.join(proj, d, csid + ".jsonl")
            if os.path.isfile(p):
                hit = p
                break
    if not hit:
        return jsonify({"ok": False, "err": "磁盘上没找到该会话记录"}), 404
    cwd = ""
    try:
        with open(hit, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if o.get("cwd"):
                    cwd = o["cwd"]
                    break
    except OSError:
        pass
    st = os.stat(hit)
    # cwd 兜底改用户主目录：HOME_DIR 语义是 %APPDATA% 锚点，
    # 别让 Claude 的 .claude/ 落进锚点
    s = HarnessSession(uuid.uuid4().hex,
                       cwd=cwd or os.path.expanduser("~"),
                       session_id=csid,
                       title=(data.get("title") or "").strip()[:60] or "恢复的会话")
    s.created = int(st.st_mtime * 1000)
    s.last_active = s.created
    s.sync_meta()
    return jsonify({"ok": True, "sid": s.sid})


@harness_bp.route("/models")
def harness_models():
    """模型清单。多方案并存：groups 按方案分组，列出所有已填方案
    的模型——任一会话可以切到任一方案的任一模型。每个模型带 vision（是否支持图片输入，
    模型菜单据此打「视觉」标签）、levels（这个模型真有的思考档位，弱 → 强）与 level_default
    （不选时实际会用的那一档：方案设的默认档，没设是它的最高档）——思考弹层只画这个模型真有的档位。

    旧字段留给还在用它们的读者：models（扁平名单）现在是全部方案的并集，
    default 仍是默认方案的主模型名。没有方案时与原来完全一样。"""
    from src.harness import launch_cfg as _lc
    d = available_models()
    groups = _lc.model_catalog()
    try:
        from src.harness import zcode_launch_cfg as _zlc
        profs = {str(p.get("name") or ""): p for p in _lc.all_profiles()}
        for g in groups:
            prof = profs.get(str(g.get("name") or ""))
            for m in g.get("models") or []:
                m["vision"] = bool(_zlc.model_vision(prof, m.get("id")))
                # 这个模型真有的思考档位（弱 → 强）与它不选时实际会用的那一档：思考弹层只画这些
                levels = list(_zlc.model_levels(prof, m.get("id")))
                m["levels"] = levels
                m["level_default"] = _zlc.model_level_default(prof, m.get("id")) if levels else ""
    except Exception:
        log.warning("模型清单补视觉标记 / 档位失败", exc_info=True)
    flat = []
    for g in groups:
        for m in g["models"]:
            if m["id"] not in flat:
                flat.append(m["id"])
    if not flat:
        flat = d.get("models", [])
    return jsonify({"ok": True, "models": flat,
                    "default": d.get("default"),
                    "groups": groups,
                    "active": _lc.active_name()})


@harness_bp.route("/mcp_list")
def harness_mcp_list():
    """/mcp 命令的数据源：如实列出本会话挂载的 MCP server（清单在 askmcp.mcp_list_lines）。

    基座下 MCP server 是建会话时经协议下发的，用户在 CLI 里另外配的那些不在其中，
    这里也不再代跑 CLI 去列它们——那列的是另一套全局配置，不是这个会话挂的东西，
    还要在本进程里拉起外部命令。带了 sid（?sid=…）就按那个会话的权限模式列；不带按
    默认权限模式列。每行「名字: 说明」，前端按第一个冒号拆两列。
    session_known：那个会话在不在这个进程的表里——前端照它选卡片标题，不自己猜。"""
    from .askmcp import mcp_list_lines
    sid = (request.args.get("sid") or "").strip()
    s = _sessions.get(sid) if sid else None
    return jsonify({"ok": True, "session_known": s is not None,
                    "output": "\n".join(mcp_list_lines(
                        sid,
                        getattr(s, "permission", None) if s is not None else None,
                        session_known=s is not None))})


# ---- 内部通道：主进程 → worker ----

# 拉起 worker 时主进程注入本进程环境变量的内部密钥（worker_app._spawn_cmd）；文档域那条反向通道
# （worker → 主进程，/api/doc/page/bridge）用的是同一把钥匙。名字与比对不借文档域的函数：会话引擎在
# worker 进程，文档域的模块在 worker 里默认不加载，域间直接导入是守卫不许新增的
_INTERNAL_SECRET_ENV = "FC_INTERNAL_SECRET"


def _internal_ok(given):
    """主进程 → 本进程的内部通道鉴权：对上面那把密钥（常数时间比较）。
    没注入、头不对，一律拒。"""
    import hmac
    want = os.environ.get(_INTERNAL_SECRET_ENV, "")
    if not want or not isinstance(given, str):
        return False
    try:
        return hmac.compare_digest(want.encode("utf-8"), given.encode("utf-8"))
    except UnicodeEncodeError:
        return False


@harness_bp.route("/internal/caller_sid", methods=["GET"])
def api_internal_caller_sid():
    """主进程 → worker 的内部通道：AI 浏览器的操作端点在主进程（视图、截图都在那头），会话表在这个
    进程里。主进程认「这次操作是哪个会话的 AI 发起的」，本进程的表里查不到时，把 MCP 进程报来的
    父进程链（?pids=300,200,100）交给这里查。拉起 worker 时注入的密钥鉴权（请求头 X-FC-Internal，
    与 /api/doc/page/bridge 的反方向通道同一把钥匙）；每次现查——会话的进程号随时在换，不缓存。
    认不出回空串。"""
    if not _internal_ok(request.headers.get("X-FC-Internal") or ""):
        return jsonify({"ok": False, "err": "内部通道拒绝"}), 403
    from .proc_tree import sid_in_chain
    pids = [int(x) for x in str(request.args.get("pids") or "").split(",") if x.strip().isdigit()]
    return jsonify({"ok": True, "sid": sid_in_chain(pids)})


# ---- harness_version ----


@harness_bp.route("/version")
def harness_version():
    """harness 版本下发（与工具版本分离）：单一源 src.harness.version.
    HARNESS_VERSION；同时带工具发版版本（APP_VERSION）供前端一并显示，
    两条版本线互不牵连。"""
    from .version import HARNESS_VERSION
    try:
        from src.core.version import APP_VERSION
    except Exception:
        APP_VERSION = ""
    return jsonify({"ok": True, "harness": HARNESS_VERSION,
                    "app": APP_VERSION})


# ---- 通用子代理模型（Task 派出去、定义里没写 model 的那一类；随方案走）----


def _sid_profile(sid):
    """会话号 → 它该用的方案（多方案并存）。返回 (认不认得这个会话, 方案)：会话在内存就
    问对象，不在内存（重启后、内存批被回收）按档案里记的它选的方案算——两处都是同一套
    算法（session._profile_for_conn）。认得但方案可能是 None（它选的方案已被删）；
    档案里也没有这个会话 → (False, None)，调用方决定报错还是回落默认方案。"""
    s = _sessions.get(sid) if sid else None
    if s is not None:
        return True, s._session_profile()
    if not sid:
        return False, None
    with _meta_lock:
        _meta_load()
        m = dict(_meta.get(sid) or {})
    if not m:
        return False, None
    return True, _profile_for_conn(str(m.get("conn") or ""))


@harness_bp.route("/subagent_model")
def harness_subagent_model_info():
    """子代理模型面板的数据。?sid= 按那个会话所属的方案算（会话不在内存就按档案里记的
    方案，没有这个会话回 404），?name= 按指定的方案算，都不带 = 默认方案。返回：
      chosen      方案里显式指定的模型（面板下拉的当前值；空串 = 没指定）
      subagent    指定值实际解析成的通用子代理模型，与启动时写进基座的是同一套算法：在这一家
                  模型表里就是它，表外回退这一家的重档；没指定 = 空串——不是「留空后会用
                  什么」，那是 fallback
      fallback    留空时会用的：方案快照自带的子代理档位键；空串 = 跟随主会话模型
      is_default  这一份是不是默认方案（默认方案的值在全局 config.json；面板的说明与
                  保存提示按它分）——默认方案也有名字，不能拿「有没有名字」判
      models / default_model   这一家的模型表（下拉用）
      name        方案名（空 = 这台机器还没有方案）
      invalid_defs        定义文件里写了这个方案用不了其模型的子代理 [{type, model}]，面板给「改成跟随当前模型」
      following_defs      写了 model、基座却当没写（跟随主会话）的子代理 [{type, model}]，面板里说一声
      legacy_defs         从 Claude 时代迁进来的定义的账 [{file, name, source, source_model, model_id,
                          level, profile, status, kind, why, written, projected}]，面板里一块说清原写法、
                          现在的模型与档位、钉在哪一家、没迁成的为什么；没迁过是空列表
      legacy_dir          定义目录（导入没成的那几条，面板让用户手动放到这里）
      legacy_ok           这份账读没读出来；没读出来 defs 是空的，面板要说一声
    基座那边没有逐会话的下发口：会话启动时（基座给它建运行时之前）把这个方案的值写进它那份所有
    会话共用的 agents-state.json（zcode_launch_cfg 的子代理状态一节）。活着的会话要到下一条消息前
    换进程时才按新值走。"""
    from src.harness import launch_cfg as _lc
    from src.harness import zcode_launch_cfg as _zlc
    from src.harness.claude_default import _subagent_model_read
    _sid = str(request.args.get("sid") or "").strip()
    _name = str(request.args.get("name") or "").strip()
    prof = None
    try:
        if _sid:
            # 不回落默认方案：回落的话，面板显示的与保存写进去的都是用户没给这个
            # 会话选的那一家
            _found, prof = _sid_profile(_sid)
            if not _found:
                return jsonify({"ok": False, "err": "会话不存在，请刷新页面"}), 404
        elif _name:
            prof = _lc.find_profile(_name)
            if prof is None:
                return jsonify({"ok": False,
                                "err": "方案不存在（可能已被删除），请刷新页面"}), 404
        else:
            prof = _lc.find_profile(_lc.active_name())
    except Exception:
        prof = None
    pname = str((prof or {}).get("name") or "")
    if _lc.is_default_conn(pname):
        chosen = _subagent_model_read()      # 默认方案的值在全局 config，以现值为准
    else:
        sec = (prof or {}).get("harness_roles")
        chosen = str(sec.get("subagent_model") or "").strip() if isinstance(sec, dict) else ""
    try:
        models = [m["id"] for m in _lc.profile_models(prof)] if prof else []
        default_model = _lc.default_model(prof) if prof else ""
        # 「指定值实际解析成的模型」按会话实际用的那份方案算（zcode_launch_cfg.subagent_model_for，
        # 启动时写进基座的也是它）：默认方案的通用子代理模型在全局 config，只有并入了现值的那份
        # （_profile_for_conn）与会话启动时读到的一致
        resolved = str((_zlc.subagent_model_for(_profile_for_conn(pname) if prof else None)
                        or {}).get("modelId") or "") if chosen else ""
        # 与方案同一份快照里的这个键：有值就会当「留空时的值」交给基座
        fallback = str(_lc._snapshot_env(prof).get("CLAUDE_CODE_SUBAGENT_MODEL") or "").strip() \
            if prof else ""
    except Exception:
        models, default_model, resolved, fallback = [], "", "", ""
    # 定义文件里的子代理分三类（口径与 /agent_models 同一处）：这个方案用不了其模型的，面板里列出来，
    # 给「改成跟随当前模型」（POST /agent_model_fix）的入口；基座当没写的只说一声——不说的话用户
    # 看着定义里写着模型名，以为在用
    try:
        _agents, invalid_defs, following_defs = _agent_def_classes(prof)
    except Exception:
        invalid_defs, following_defs = [], []
    # 从 Claude 时代迁进来的定义的账（zcode_launch_cfg.import_legacy_agent_defs）：原来写的什么、
    # 解析成了哪个模型、现在钉在哪一家、没迁成的为什么
    try:
        legacy = _zlc.legacy_agent_defs()
    except Exception:
        legacy = {"defs": [], "dir": "", "readable": False}
    return jsonify({"ok": True, "chosen": chosen, "subagent": resolved, "fallback": fallback,
                    "is_default": bool(_lc.is_default_conn(pname)),
                    "models": models, "default_model": default_model, "name": pname,
                    "invalid_defs": invalid_defs, "following_defs": following_defs,
                    "legacy_defs": legacy["defs"], "legacy_dir": legacy["dir"],
                    "legacy_ok": bool(legacy["readable"])})


@harness_bp.route("/subagent_model", methods=["POST"])
def harness_set_subagent_model():
    """保存通用子代理模型。body: {subagent_model, name?}，空串 = 不指定（跟随方案档位）。
    body 带 name 且是别的方案 → 只改那一家方案快照（值必须是它模型表里的：表外的名字
    每次派发都撞 400），不碰全局 config；不带 name（或 name 是默认方案）→ 写 config.json
    的 harness_roles 节，并同步激活方案快照（面板只写 config 的话，来回切方案会被旧快照
    打回——与设置页「保存配置」同病同修）。"""
    from src.harness import launch_cfg as _lc
    from src.harness.claude_default import (_subagent_model_write,
                                            sync_active_profile_subagent,
                                            update_profile_subagent)
    data = request.get_json(force=True, silent=True) or {}
    if "subagent_model" not in data:
        return jsonify({"ok": False, "err": "没有可写入的配置项"}), 400
    _raw = data.get("subagent_model")
    if not isinstance(_raw, str):
        return jsonify({"ok": False, "err": "subagent_model 要是字符串（空串 = 不指定）"}), 400
    val = _lc.bare(_raw.strip())              # 剥 [1M] 类窗口后缀
    _name = str(data.get("name") or "").strip()
    if _name and not _lc.is_default_conn(_name):
        prof = _lc.find_profile(_name)
        if prof is None:
            return jsonify({"ok": False,
                            "err": "方案「%s」不存在（可能已被删除），请刷新页面" % _name}), 404
        if val and _lc.catalog_entry(prof, val) is None:
            return jsonify({"ok": False,
                            "err": "「%s」不在方案「%s」的模型表里——子代理只能用这一家的模型"
                                   % (val, _name)}), 400
        ok, err = update_profile_subagent(_name, val)
        if not ok:
            return jsonify({"ok": False, "err": err or "写入失败"}), 500
        return jsonify({"ok": True, "name": _name, "subagent_model": val})
    # 默认方案同样只收它模型表里的名字（面板下拉只给表内的，这里是接口直调的兜底：表外的
    # 值下发时每次派发都回退重档并告警，原值却留在 config 与快照里）。这台机器一个方案
    # 都没有时无从校验，照旧写
    if val:
        try:
            _dprof = _profile_for_conn("")
        except Exception:
            _dprof = None
        if _dprof is not None and _lc.catalog_entry(_dprof, val) is None:
            return jsonify({"ok": False,
                            "err": "「%s」不在默认方案的模型表里——子代理只能用这一家的模型"
                                   % val}), 400
    try:
        _subagent_model_write(val)
    except Exception as _e:
        return jsonify({"ok": False, "err": "写入失败：%s" % _e}), 500
    resp = {"ok": True, "subagent_model": val}
    try:
        _rn = sync_active_profile_subagent()
        if _rn:
            resp["synced"] = _rn
    except Exception as _e:
        resp["sync_err"] = "方案快照同步失败：%s——切方案可能还原本次修改" % _e
    return jsonify(resp)


def _parse_agent_def(path):
    """子代理定义文件 frontmatter 的 (name, model)；读不出、不是定义文件、没有 model 行返回 ("", "")。"""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            head = f.read(4096)
    except Exception:
        return "", ""
    if not head.lstrip().startswith("---"):
        return "", ""
    parts = head.split("---")
    if len(parts) < 3:
        return "", ""
    fm = parts[1]
    m_name = re.search(r"^name:\s*(.+?)\s*$", fm, re.M)
    m_model = re.search(r"^model:\s*(.+?)\s*$", fm, re.M)
    if not m_model:
        return "", ""
    name = (m_name.group(1) if m_name else "").strip().strip('"\'') \
        or os.path.splitext(os.path.basename(path))[0]
    model = m_model.group(1).strip().strip('"\'')
    return name, model


def _frontmatter_bounds(src):
    """定义文件源码里的 frontmatter 边界。写法只有一处（zcode_launch_cfg.frontmatter_bounds）：
    改定义文件 model 行的几处与 Claude 时代定义的导入共用同一套边界。"""
    from src.harness import zcode_launch_cfg as _zlc
    return _zlc.frontmatter_bounds(src)


def _agent_defs():
    """基座加载的用户级子代理定义（<ZCode 的家>\\storage\\agents 下这一层直接的 .md / .markdown）
    → {名字: (model 的写法, 路径)}。只收写了 model 的。按路径的码点序遍历，同名取靠后的——基座也是
    后加载的赢，它按文件名的本地化排序遍历，多数情况下先后一样；大小写混排的文件名（B.md 与 a.md）
    两边的先后可能不同。这一处只管预显示，以基座实跑的为准。项目级定义（<工作目录>\\.zcode\\agents）
    随仓库走，不在这里。"""
    out = {}
    try:
        import glob as _g
        from src.harness import zcode_launch_cfg as _zlc
        d = _zlc.agents_dir()
        for p in sorted(_g.glob(os.path.join(d, "*.md")) + _g.glob(os.path.join(d, "*.markdown"))):
            name, model = _parse_agent_def(p)
            if name and model:
                out[name] = (model, p)
    except Exception:
        pass
    return out


def _split_agent_model(text):
    """定义文件 frontmatter 里 model 的写法 → (providerId, 模型名)，口径同基座：providerId/modelId
    （模型名里夹的 $ 后面是档位，不算名字）、custom: 编码（providerId 或模型名自己带分隔符时用它；
    前缀区分大小写，Custom: 不是编码、按普通写法解析，providerId 成了「Custom:…」）。
    认不出来两头都是空串。"""
    from urllib.parse import unquote
    text = str(text or "").strip().strip("\"'")
    if text.startswith("custom:"):
        body = text[len("custom:"):]
        parts = body.split(":")
        if len(parts) >= 3 and parts[0] == "builtin":
            return "builtin:" + parts[1], unquote(":".join(parts[2:]))
        provider, sep, name = body.partition(":")
        return (unquote(provider), unquote(name)) if sep else (unquote(provider), "")
    provider, sep, raw = text.partition("/")
    if not sep or not provider:
        return "", ""
    i = raw.find("$")
    return provider, (raw[:i] if 0 < i < len(raw) - 1 else raw)


_AGENT_INHERIT_NAMES = ("inherit", "main", "sonnet", "opus", "haiku")   # 基座认的「跟随主会话」写法，区分大小写


def _agent_def_model_is_void(model):
    """定义文件里的 model 写法基座是不是当没写（子代理照常派得出去，模型跟主会话走）：跟随别名、
    没有 providerId/ 前缀的裸模型名、custom 编码里缺 provider 或模型名、别的认不出的写法。"""
    text = str(model or "").strip().strip("\"'")
    provider, name = _split_agent_model(text)
    return not name or (text.startswith("custom:") and not provider)


def _agent_def_model_ignored(model):
    """写了 model、基座却不认这个写法、当没写的——与写对了的跟随别名（inherit / main / sonnet /
    opus / haiku，那是有意的）分开：这些要在面板里说一声，用户才知道定义里那一句没起作用。"""
    text = str(model or "").strip().strip("\"'")
    return text not in _AGENT_INHERIT_NAMES and _agent_def_model_is_void(text)


def _agent_models_profile(sid, name):
    """定义文件里模型名「在不在方案表里」按哪个方案算：?sid= 按会话、?name= 按指定方案、
    都不带按默认方案。返回 (认不认得这个方案, 方案)：带 sid 而档案里也没有这个会话时
    返回 (False, None)——写入口不拿默认方案的模型表来判别的会话。"""
    from src.harness import launch_cfg as _lc
    if sid:
        found, prof = _sid_profile(sid)
        if not found:
            return False, None
        return True, prof
    if name:
        prof = _lc.find_profile(name)
        return (prof is not None), prof
    return True, _lc.find_profile(_lc.active_name())


def _agent_def_model_outside_table(model, prof):
    """定义文件里的模型这个会话的方案用不用得了。基座当没写、跟随主会话的写法（_agent_def_model_is_void：
    跟随别名、光一个模型名、custom 编码里缺 provider 或模型名）用得了。写了具体模型的：providerId 要与
    这个方案的 providerId 对上、模型名要在它的模型表里（去窗口后缀比）——对不上基座不回落主会话，派
    这个子代理就起不来。模型表取不到（方案未知）时当表空，写了具体模型的都算用不了（与 /agent_models
    一致）。"""
    text = str(model or "").strip().strip("\"'")
    if _agent_def_model_is_void(text):
        return False
    from src.harness import model_table as _mt, zcode_launch_cfg as _zlc
    provider, name = _split_agent_model(text)
    if prof is None:
        return True
    if provider and provider != _zlc.provider_id(prof):
        return True
    return not any(_mt.same_model(name, str(x.get("id") or ""))
                   for x in _mt.profile_models(prof))


def _agent_def_classes(prof):
    """定义目录里的子代理按「这个方案用不用得了它的模型」分三类（/agent_models 与 /subagent_model 共用
    同一个口径）：
      agents     {名字: model 的写法}——基座当没写的给 inherit（它实际就是跟随主会话）
      invalid    [{type, model}]——写了具体模型、这个方案却用不了
      following  [{type, model}]——写了 model、基座却当没写
    从 Claude 时代迁进来的定义（迁移账里解析出了模型的）不看文件里现在钉着哪一家：这条会话建运行时
    之前会换成它自己方案的同一个模型（zcode_launch_cfg.project_legacy_agent_defs），所以按「模型名在不在
    这个方案的模型表里」判；用户改过的（账里记着）不在此列，照普通定义判。"""
    from src.harness import model_table as _mt, zcode_launch_cfg as _zlc
    try:
        migrated = {str(r.get("file") or ""): r for r in _zlc.legacy_agent_defs()["defs"]
                    if r.get("kind") == "model" and r.get("status") in ("imported", "projected", "absent")}
    except Exception:
        migrated = {}
    agents, invalid, following = {}, [], []
    for name, (model, path) in _agent_defs().items():
        rec = migrated.get(os.path.basename(str(path)))
        if rec is not None:
            outside = prof is None or not any(
                _mt.same_model(str(rec.get("model_id") or ""), str(x.get("id") or ""))
                for x in _mt.profile_models(prof))
        else:
            outside = _agent_def_model_outside_table(model, prof)
        if outside:
            invalid.append({"type": name, "model": model})
        elif _agent_def_model_ignored(model):
            following.append({"type": name, "model": model})
        agents[name] = "inherit" if _agent_def_model_is_void(model) else model
    return agents, invalid, following


@harness_bp.route("/agent_models")
def harness_agent_models():
    """子代理类型 → 模型写法映射。扫基座实际加载的用户级子代理定义
    （<ZCode 的家>\\storage\\agents\\*.md 的 frontmatter name / model），供前端在子代理起跑时
    显示它用什么模型。没写 model 的条目不出现在映射里（跟随主会话；内置的 general-purpose /
    Explore 没有定义文件——前端标注「主链模型」）。写了、基座却当没写的（裸模型名、认不出的写法，
    见 _agent_def_model_is_void）给 inherit：它实际就是跟随主会话，照原写法给的话段头会把一个基座
    根本不认的名字当成这个子代理的模型显示出来。实跑模型以子代理自己实报的为准，本接口只管
    起跑时的预显示。只读、无缓存（目录极小）。
    通用子代理的模型不在这里：会话启动时它写进基座的 agents-state.json
    （zcode_launch_cfg.subagent_model_for），面板数据走 /subagent_model。"""
    # 通用子代理的模型单独带给前端，段头「角色 · 模型」用它（用户实锤：段头只有角色名）。
    # prof 的取法与 /subagent_model 相同：带 sid 按那个会话实际用的方案；不带也按并入现值的
    # 默认方案算，与会话启动时读到的同一个值
    generic = ""
    prof_b = None
    try:
        from src.harness import launch_cfg as _lc_g, zcode_launch_cfg as _zlc_g
        _sid_b = str(request.args.get("sid") or "").strip()
        if _sid_b:
            _found_b, prof_b = _sid_profile(_sid_b)
            if not _found_b:          # 档案里也没有这个会话：显示用，回落默认方案
                prof_b = _profile_for_conn("")
        else:
            prof_b = _profile_for_conn("")
        if prof_b is not None:
            generic = str((_zlc_g.subagent_model_for(prof_b) or {}).get("modelId") or "")
    except Exception:
        pass
    # 定义文件里写了具体模型、这个会话的方案却用不了（模型在表外，或 providerId 是别家的）：基座派这个
    # 子代理时解析不了，起不来（不回落主会话；用户实测过「审计子代理模型不对、无法使用」）。单列出来
    # 给前端标警示；agents 照旧带原写法。分类的口径与 /subagent_model 同一处（_agent_def_classes）
    invalid = {}
    try:
        _agents, _bad, _following = _agent_def_classes(prof_b)
        invalid = {d["type"]: d["model"] for d in _bad}
    except Exception:
        # 分不出来也不耽误预显示：至少把 model 的写法给出去
        _agents = {n: ("inherit" if _agent_def_model_is_void(m) else m) for n, (m, _p) in _agent_defs().items()}
    return jsonify({"ok": True, "agents": _agents, "generic": generic, "invalid": invalid})


@harness_bp.route("/agent_model_fix", methods=["POST"])
def harness_agent_model_fix():
    """把定义文件里这个会话的方案用不了其模型的子代理改成跟随当前模型（frontmatter 的 model 改成 inherit）。

    body: {type, sid?, name?}——type 是 /agent_models 的键（定义文件的 name）；sid / name
    与 /agent_models 同口径，用来判这个模型用不用得了。只改 frontmatter 里那一行 model，
    其余原样；写前在同目录留备份 <文件>.bak-<时间>（基座只认 .md / .markdown，备份不会被它
    当定义加载），写后回读确认。「跟随主会话」的写法与本方案用得了的模型不改。改完要到会话
    进程重开才生效（基座给会话建运行时时才读定义）。
    返回 {ok, type, from, to, file, backup}。"""
    data = request.get_json(silent=True) or {}
    typ = str(data.get("type") or "").strip()
    if not typ:
        return jsonify({"ok": False, "err": "缺少子代理类型"}), 400
    hit = _agent_defs().get(typ)
    if not hit:
        return jsonify({"ok": False, "err": "找不到定义文件里这个子代理：%s" % typ}), 404
    model, path = hit
    _sid_f = str(data.get("sid") or "").strip()
    _name_f = str(data.get("name") or "").strip()
    try:
        known_f, prof_f = _agent_models_profile(_sid_f, _name_f)
        outside = _agent_def_model_outside_table(model, prof_f) if known_f else False
    except Exception as e:
        # 判定不出来就不动手：不能把表内模型或别名也改掉
        return jsonify({"ok": False, "err": "判定模型是否可用失败，未改动定义文件：%s" % e}), 500
    if not known_f:
        return jsonify({"ok": False, "err": "找不到这个会话或方案的模型表，未改动定义文件"}), 404
    if not outside:
        return jsonify({"ok": False,
                        "err": "模型「%s」这个方案用得了（或是「跟随主会话」的写法），不用改" % model}), 400
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            src = f.read()
    except OSError as e:
        return jsonify({"ok": False, "err": "读不了定义文件：%s" % e}), 500
    from src.harness import zcode_launch_cfg as _zlc
    if _frontmatter_bounds(src) is None:
        return jsonify({"ok": False, "err": "定义文件里找不到 frontmatter"}), 400
    # 只换 model 那一行的值（不吃换行）：model 是 frontmatter 末行时闭合 --- 仍独占一行，CRLF 也保留
    out, has_model = _zlc.with_frontmatter_model(src, "inherit")
    if not has_model:
        return jsonify({"ok": False, "err": "定义文件的 frontmatter 里找不到 model 行"}), 400
    bak = path + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    import shutil as _sh
    tmp = ""
    try:
        _sh.copy2(path, bak)
        tmp = path + "." + uuid.uuid4().hex + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(out)
        _st.replace_retry(tmp, path, budget=_st.REPLACE_WAIT)
    except Exception as e:
        return jsonify({"ok": False, "err": "改定义文件失败：%s" % e}), 500
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    # 写后回读：用同一套边界解析再验一遍（frontmatter 闭合行仍在、model 行是 inherit、名字没变）；
    # 不对就把备份盖回去
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            back = f.read()
    except OSError:
        back = ""
    check_name, _check_model = _parse_agent_def(path)
    if _zlc.frontmatter_model(back) != "inherit" or check_name != typ:
        try:
            _sh.copy2(bak, path)
        except Exception:
            pass
        return jsonify({"ok": False, "err": "写完回读不对，已恢复备份"}), 500
    return jsonify({"ok": True, "type": typ, "from": model, "to": "inherit", "file": path, "backup": bak})


# ---- 子代理定义管理页（用户拍板「内置标「内置」不可删可改模型+思考等级」「自定义可删可启停」）----

_RESERVED_AGENT_NAMES = ("general-purpose", "Explore")     # 基座保留名（bootstrap/subagents.ts 同名单）
_RESERVED_AGENT_LOWER = frozenset(n.lower() for n in _RESERVED_AGENT_NAMES)  # 保留名比较不分大小写（Explore / explore 都算）
_AGENT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}\Z(?<![ .])")  # 末尾不许空格/点（Windows 路径折叠会把 foo .md 落到 foo.md）
_AGENT_DEF_EXTS = (".md", ".markdown")                     # 基座认的定义文件后缀
_AGENT_WIN_DEVICE_NAMES = frozenset(
    ["con", "prn", "aux", "nul"] + ["com%d" % i for i in range(1, 10)] + ["lpt%d" % i for i in range(1, 10)])
_AGENT_BUILTIN_KEYS = {"red", "blue", "green", "yellow", "purple", "orange", "pink", "cyan"}  # 基座 VALID_COLORS
_AGENT_DISABLE_FMT = "user:user:%s"                        # 基座 createAgentStateId({scope:"user", source:"user"})


def _agent_project_dir(sid):
    """项目级子代理定义目录（基座按 <工作目录>\\.zcode\\agents 加载）。会话不在返回空串——
    项目级的定义跟着会话的工作目录走，没有会话就没有「项目」可言。
    内存里没有（应用重启后还没复活）按 _meta 复活一次：不能只认 _sessions，否则重启后未进入
    对话流的会话项目级定义增删全部 400。"""
    sid = str(sid or "").strip()
    if not sid:
        return ""
    s = _sessions.get(sid)
    if s is None:
        try:
            s = _get_or_create(sid)
        except Exception:
            s = None
    cwd = getattr(s, "cwd", "") if s is not None else ""
    if not cwd:
        try:
            _meta_load()
            cwd = str((_meta.get(sid) or {}).get("cwd") or "")
        except Exception:
            cwd = ""
    if not cwd:
        return ""
    return os.path.join(cwd, ".zcode", "agents")


def _agent_fm_scalar(fm, key):
    """frontmatter 文本里一个标量键的值（首行优先、去引号）；没有返回 None。注释行、空值行跳过。"""
    m = re.search(r"^%s[ \t]*:[ \t]*(.*?)[ \t]*$" % re.escape(key), fm, re.M)
    if not m:
        return None
    v = m.group(1).strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v


def _agent_def_read(path):
    """一个定义文件的整份样貌（管理页清单的行）。读不出、没有 frontmatter 返回 None。"""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            src = f.read()
    except OSError:
        return None
    b = _frontmatter_bounds(src)
    if b is None:
        return None
    _i1, i2, fm = b
    # i2 是闭合 --- 的行首：跳过那一行（连同换行）才是正文
    nl = src.find("\n", i2)
    prompt = (src[nl + 1:] if nl >= 0 else "").strip()
    tools = _agent_fm_scalar(fm, "tools") or ""
    return {
        "name": _agent_fm_scalar(fm, "name") or os.path.splitext(os.path.basename(path))[0],
        "file": os.path.basename(path),
        "desc": _agent_fm_scalar(fm, "description") or "",
        "color": _agent_fm_scalar(fm, "color") or "",
        "model": _agent_fm_scalar(fm, "model") or "",
        "thought": _agent_fm_scalar(fm, "thoughtLevel") or "",
        "memory": _agent_fm_scalar(fm, "memory") or "user",
        "tools": [t.strip() for t in re.split(r"[,\s]+", tools) if t.strip()],
        "inject": (_agent_fm_scalar(fm, "injectAgentsMd") or "").lower() == "true",
        "prompt": prompt,
        "prompt_chars": len(prompt),
    }


def _agent_def_files(d):
    """定义目录里的定义文件（.md 与 .markdown 都算，后缀不分大小写），排序后返回绝对路径。"""
    try:
        names = os.listdir(d)
    except OSError:
        return []
    return sorted(os.path.join(d, n) for n in names
                  if n.lower().endswith(_AGENT_DEF_EXTS) and os.path.isfile(os.path.join(d, n)))


def _agent_def_in_dir(d, p):
    """p 必须真在定义目录 d 里（realpath 归属检查，防路径穿越删掉目录外的文件）。目录/文件名不许带冒号
    （Windows 的 NTFS 备用数据流写法 foo.md:stream.md 会把文件伪装成定义文件）。"""
    try:
        rd = os.path.realpath(d)
        rp = os.path.realpath(p)
        # realpath 折叠后 basename 与请求的对不上（Windows 去尾空格/点、别名）：不许当同一个文件；
        # 大小写不敏感（Windows 上 FOO.MD 与 foo.md 是同一份）
        bp = os.path.basename(p)
        return (os.path.dirname(rp) == rd and ':' not in bp
                and bp[-1:] not in (" ", ".")
                and os.path.normcase(os.path.basename(rp)) == os.path.normcase(bp)
                and os.path.isfile(rp))
    except (OSError, ValueError):
        return False


def _agent_defs_listing(sid):
    """管理页的清单：内置两项（当前模型/档位覆盖与跟随标记）+ 自定义（用户级 + 项目级）。
    state 读不出时内置项如实降级（模型/档位未知），自定义清单不受它影响。"""
    from src.harness import zcode_launch_cfg as _zlc
    overrides, inherit, disabled, state_err = {}, [], [], ""
    try:
        doc, _raw = _zlc.read_subagent_state()
        ov = doc.get("builtInModelSelectionOverrides")
        if isinstance(ov, dict):
            overrides = ov
        inh = doc.get("builtInModelInheritParent")
        if isinstance(inh, list):
            inherit = [str(x) for x in inh]
        dis = doc.get("disabledAgentIds")
        if isinstance(dis, list):
            disabled = {str(x) for x in dis}
    except Exception as e:
        state_err = str(e)
    builtin = []
    for name in _RESERVED_AGENT_NAMES:
        sel = overrides.get(name)
        sel = sel if isinstance(sel, dict) else None
        builtin.append({
            "name": name,
            "model": str((sel or {}).get("modelId") or ""),
            "provider": str((sel or {}).get("providerId") or ""),
            "thought": str(((sel or {}).get("options") or {}).get("reasoningLevel") or ""),
            "follow": not sel and name in inherit,
        })
    custom = []
    for scope, d in (("user", _zlc.agents_dir()), ("project", _agent_project_dir(sid))):
        if not d:
            continue
        for p in _agent_def_files(d):
            row = _agent_def_read(p)
            if row is None:
                continue
            # 同名定义在同一目录里有 .md 与 .markdown 两份时都列出来（文件名各不同，删的时候按 file 认），
            # 不按名去重隐藏——隐藏的话第二份在界面上看不见、也就删不掉
            row["scope"] = scope
            # 基座只对用户级定义认禁用清单（resolveSubagentRuntimeProfiles 只挡 source==="user"）；
            # 禁用 ID 里的名字按基座 createAgentStateId 的口径小写
            row["disabled"] = scope == "user" and (_AGENT_DISABLE_FMT % row["name"].strip().lower()) in disabled
            row["model_void"] = _agent_def_model_ignored(row["model"])
            custom.append(row)
    return {"builtin": builtin, "custom": custom, "state_err": state_err}


@harness_bp.route("/agent_defs")
def harness_agent_defs():
    """子代理定义管理页的清单：内置（general-purpose / Explore，含当前模型与思考档位覆盖、跟随标记）
    + 自定义（用户级 = 工具存储目录 storage\\agents，项目级 = 会话工作目录 .zcode\\agents，带 ?sid= 才有
    项目级）。每个自定义项带 frontmatter 的各键与禁用状态（只用户级可停，基座只挡用户级）。只读。"""
    sid = (request.args.get("sid") or "").strip()
    out = _agent_defs_listing(sid)
    out["model_options"] = _agent_model_options()
    if out["state_err"]:
        out["warn"] = "基座的子代理状态文件读不出来（%s）：内置子代理的模型与档位显示不了，改动也保存不了。" % out["state_err"]
    out.pop("state_err", None)
    out["ok"] = True
    return jsonify(out)


def _agent_model_options():
    """模型下拉的选项：全部方案的模型，value 是定义文件里要写的完整「供应方标识/模型名」
    （providerId = fc- 前缀 + 方案路由标签），text 给人看「方案名 · 模型名」。前端不拼 providerId。"""
    try:
        from src.harness import launch_cfg as _lc, zcode_launch_cfg as _zlc
        out = []
        for g in _lc.model_catalog():
            pid = _zlc.provider_id({"name": g.get("name"), "route_tag": g.get("tag")})
            for m in g.get("models") or []:
                out.append({"value": "%s/%s" % (pid, m.get("id")),
                            "text": "%s · %s" % (g.get("name"), m.get("id"))})
        return out
    except Exception:
        return []


def _agent_state_mutate(fn):
    """改基座的 agents-state.json：模块锁 + 跨进程文件锁（与会话启动的投影同一把），改完落盘。
    fn(doc) 原地改 doc；返回 (ok, err)。等不到锁、读不出、写不进都如实报，不动文件。"""
    from src.harness import zcode_launch_cfg as _zlc
    if not _zlc._subagent_state_lock.acquire(timeout=_zlc._SUBAGENT_STATE_WAIT):
        return False, "别的会话正在启动（等了 %.0f 秒）：稍后再试" % _zlc._SUBAGENT_STATE_WAIT
    fd = None
    try:
        fd = _zlc._file_lock(_zlc.subagent_state_path(), _zlc._SUBAGENT_FILE_WAIT)
        if fd is None:
            return False, "别的进程占着子代理状态文件：稍后再试"
        doc, _raw = _zlc.read_subagent_state()
        fn(doc)
        _zlc.write_subagent_state(doc)
        return True, ""
    except Exception as e:
        return False, str(e)
    finally:
        if fd is not None:
            _zlc._file_unlock(fd, _zlc.subagent_state_path() + _zlc._SUBAGENT_LOCK_SUFFIX)
        _zlc._subagent_state_lock.release()


def _agent_state_touch(doc):
    """管理页改了覆盖/禁用清单后把修订标记抬高：基座见到缺修订标记的文件会清一次内置覆盖
    （SUBAGENT_STATE_REVISION 的语义），已高于基座标记的保持原值。"""
    rev = doc.get("builtInModelDefaultsRevision")
    revs = [_zlc_REV]
    if isinstance(rev, int) and not isinstance(rev, bool):
        revs.append(rev)
    doc["builtInModelDefaultsRevision"] = max(revs)


@harness_bp.route("/agent_defs", methods=["POST"])
def harness_agent_defs_post():
    """子代理定义管理页的动作。body: {action, ...}
      create     新增自定义定义：{scope(user/project), sid?, name, desc, color?, model?, thought?,
                 tools?, prompt?, inject?}——写 frontmatter 的 md 文件；保留名、重名、名字非法都拒
      delete     删除自定义定义：{scope, sid?, name, file?}——删文件；给了 file 就只按文件名单层名删
                 （不回落按 name 兜底）；内置拒删（用户拍板「不可删」）
      set_state  启停自定义定义：{name, enabled}——改基座 agents-state.json 的 disabledAgentIds
                 （基座只对用户级定义认禁用；项目级的定义不在此列，请求会被拒）
      update     编辑自定义定义：{scope, sid?, file?, name?, desc, color?, model?, thought?, tools?,
                 prompt?, inject?}——按 file（清单行上的文件名）或 name 找到原文件整份重写，
                 原 frontmatter 里表单不管的键（如 memory）原样保留；写前留备份、写后回读确认
      set_builtin  内置子代理的模型与思考档位：{name, model, thought?}——model 空 = 清掉手设、回到
                 跟随会话；写的是 agents-state.json 的 builtInModelSelectionOverrides（用户拍板「内置
                 ……可改模型+思考等级」）。general-purpose 手设的值在方案没指定通用子代理模型时持续
                 生效（状态文件 fcManualBuiltIn 登记过的手设；merge_subagent_state 不再把它摘掉）；
                 方案指定了仍以方案为准（手设登记不动，方案清空后 provider 对得上就折回手设值）。
    生效时机：定义文件与状态文件都是基座给会话建运行时（新会话 / 活会话下条消息换进程）时才读。"""
    data = request.get_json(silent=True) or {}
    action = str(data.get("action") or "").strip()
    name = str(data.get("name") or "").strip()
    if action == "create":
        return _agent_defs_create(data)
    if action == "delete":
        return _agent_defs_delete(data, name)
    if action == "set_state":
        return _agent_defs_set_state(data, name)
    if action == "set_builtin":
        return _agent_defs_set_builtin(data, name)
    if action == "update":
        return _agent_defs_update(data, name)
    return jsonify({"ok": False, "err": "未知动作：%s" % (action or "（空）")}), 400


def _agent_def_fields(data):
    """新增 / 编辑共用的字段校验：desc / model / thought / color / tools / inject / prompt。返回 (fields, err)。"""
    desc = " ".join(str(data.get("desc") or "").split())
    if not desc:
        return None, "描述必填（基座没有描述的定义不加载）"
    model = str(data.get("model") or "").strip()
    thought = str(data.get("thought") or "").strip()
    if thought and thought not in _THOUGHT_LEVELS:
        return None, "思考档位不认识：%s" % thought
    color = str(data.get("color") or "").strip()
    if color and color not in _AGENT_BUILTIN_KEYS:
        return None, "颜色只认：%s" % ", ".join(sorted(_AGENT_BUILTIN_KEYS))
    if model:
        provider, sep, mid = model.partition("/")
        if not sep or not provider.strip() or not mid.strip() or "$" in model:
            return None, "模型要写完整的「供应方标识/模型名」"
    elif thought:
        return None, "思考档位要跟着模型一起写（没指定模型时档位跟随会话）"
    tools = [t.strip() for t in re.split(r"[,\s]+", str(data.get("tools") or "")) if t.strip()]
    return {"desc": desc, "model": model, "thought": thought, "color": color, "tools": tools,
            "inject": bool(data.get("inject")),
            "prompt": str(data.get("prompt") or "").replace("\r\n", "\n").strip()}, None


def _agent_def_render(name, f, keep_lines=None):
    """字段拼成定义文件文本（frontmatter + 正文）。编辑时 keep_lines 原样保留原 frontmatter 里表单
    不管的键（如 memory 等手写项），不丢用户的其它定义。"""
    lines = ["---", "name: " + name, "description: " + (f["desc"].replace('"', "'") or "-")]
    if f["color"]:
        lines.append("color: " + f["color"])
    if f["model"]:
        lines.append("model: " + f["model"])
        if f["thought"]:
            lines.append("thoughtLevel: " + f["thought"])
    # 不写 memory 行：基座 frontmatter 的 memory 是子代理持久记忆的存放层级（user/project/local，
    # 在场即视为启用持久记忆）——表单的「作用域」说的是定义文件落在哪个目录，两个概念，不代写
    if f["tools"]:
        lines.append("tools: " + ", ".join(f["tools"]))
    if f["inject"]:
        lines.append("injectAgentsMd: true")
    for ln in (keep_lines or []):
        lines.append(ln)
    lines.append("---")
    return "\n".join(lines) + "\n\n" + f["prompt"] + "\n"


def _agent_def_write(d, path, text):
    """原子写定义文件（tmp + replace）。成功返回 None，失败返回错误文案。"""
    tmp = path + "." + uuid.uuid4().hex + ".tmp"
    try:
        os.makedirs(d, exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        _st.replace_retry(tmp, path, budget=_st.REPLACE_WAIT)
        return None
    except Exception as e:
        return "写定义文件失败：%s" % e
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


_AGENT_FM_MANAGED = ("name", "description", "color", "model", "thoughtLevel", "tools", "injectAgentsMd")


def _agent_defs_create(data):
    """新增：拼 frontmatter 文本、校验名字与重名、落盘。模型写法按基座口径 providerId/modelId。"""
    from src.harness import zcode_launch_cfg as _zlc
    scope = str(data.get("scope") or "user").strip()
    if scope not in ("user", "project"):
        return jsonify({"ok": False, "err": "作用域只认 user（全局）/ project（本项目）"}), 400
    sid = str(data.get("sid") or "").strip()
    # 名字不 strip：首尾空格原样进校验（正则拒掉），「 foo」不会被静默写成 foo
    name = str(data.get("name") or "")
    d = _zlc.agents_dir() if scope == "user" else _agent_project_dir(sid)
    if not d:
        return jsonify({"ok": False, "err": "项目级的定义要有会话才知道写到哪（工作目录）"}), 400
    if not _AGENT_NAME_RE.match(name):
        return jsonify({"ok": False, "err": "名字只许字母数字 _ . - 与空格，1~64 字，字母数字开头"}), 400
    if name.lower() in _RESERVED_AGENT_LOWER:
        return jsonify({"ok": False, "err": "「%s」是基座保留名，自定义子代理不能用" % name}), 400
    _stem = name.split(".")[0].lower()
    if _stem in _AGENT_WIN_DEVICE_NAMES:
        return jsonify({"ok": False, "err": "「%s」是 Windows 保留设备名，不能当文件名" % name}), 400
    path = os.path.join(d, name + ".md")
    # 两个后缀都查重名（.md 与 .markdown 各一份同名定义并存时基座用哪一份说不准）
    for ext in _AGENT_DEF_EXTS:
        exist = os.path.join(d, name + ext)
        if os.path.exists(exist):
            return jsonify({"ok": False, "err": "同名定义已存在：%s" % exist}), 400
    # 按 frontmatter 的 name 比：目录里已有同名（文件名不同）的定义也不算新名
    for p in _agent_def_files(d):
        row = _agent_def_read(p)
        if row is not None and row["name"].strip().lower() == name.lower():
            return jsonify({"ok": False, "err": "同名定义已存在：%s" % p}), 400
    f, err = _agent_def_fields(data)
    if err:
        return jsonify({"ok": False, "err": err}), 400
    err = _agent_def_write(d, path, _agent_def_render(name, f))
    if err:
        return jsonify({"ok": False, "err": err}), 500
    return jsonify({"ok": True, "file": path, "scope": scope, "name": name})


def _agent_defs_update(data, name):
    """编辑自定义定义：按 file（清单行上的文件名）或 name 找到原文件，表单字段整份重写 frontmatter
    与正文；原文件里表单不管的键（如 memory）原样保留；写前留备份，写后回读确认。内置定义不在这里改
    （模型与档位走 set_builtin）。"""
    from src.harness import zcode_launch_cfg as _zlc
    scope = str(data.get("scope") or "user").strip()
    if scope not in ("user", "project"):
        return jsonify({"ok": False, "err": "作用域只认 user（全局）/ project（本项目）"}), 400
    sid = str(data.get("sid") or "").strip()
    d = _zlc.agents_dir() if scope == "user" else _agent_project_dir(sid)
    if not d:
        return jsonify({"ok": False, "err": "找不到定义目录"}), 400
    file = str(data.get("file") or "")
    path = None
    if file:
        base = os.path.basename(file.replace("\\", "/"))
        if base != file or not any(base.lower().endswith(ext) for ext in _AGENT_DEF_EXTS):
            return jsonify({"ok": False, "err": "文件名不合法：%s" % file}), 400
        cand = os.path.join(d, base)
        if _agent_def_in_dir(d, cand):
            path = cand
    else:
        if not name:
            return jsonify({"ok": False, "err": "缺少子代理名"}), 400
        if name.lower() in _RESERVED_AGENT_LOWER:
            return jsonify({"ok": False, "err": "内置子代理不在自定义清单里（内置只能改模型与档位）"}), 400
        if not _AGENT_NAME_RE.match(name):
            return jsonify({"ok": False, "err": "名字不合法：%s" % name}), 400
        for ext in _AGENT_DEF_EXTS:
            cand = os.path.join(d, name + ext)
            if _agent_def_in_dir(d, cand):
                path = cand
                break
        if path is None:
            hits = [p for p in _agent_def_files(d)
                    if (lambda r: r is not None and r["name"].strip().lower() == name.lower())(_agent_def_read(p))]
            if len(hits) == 1:
                path = hits[0]
    if path is None:
        return jsonify({"ok": False, "err": "找不到定义文件：%s" % (file or name)}), 404
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fp:
            src = fp.read()
    except OSError as e:
        return jsonify({"ok": False, "err": "读不了定义文件：%s" % e}), 500
    b = _frontmatter_bounds(src)
    row = _agent_def_read(path)
    if b is None or row is None:
        return jsonify({"ok": False, "err": "定义文件里找不到 frontmatter"}), 400
    keep = []
    for ln in b[2].splitlines():
        key = ln.split(":", 1)[0].strip() if ":" in ln else ""
        if key not in _AGENT_FM_MANAGED and ln.strip():
            keep.append(ln)
    f, err = _agent_def_fields(data)
    if err:
        return jsonify({"ok": False, "err": err}), 400
    import shutil as _sh
    bak = path + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    try:
        _sh.copy2(path, bak)
    except OSError as e:
        return jsonify({"ok": False, "err": "备份定义文件失败：%s" % e}), 500
    err = _agent_def_write(d, path, _agent_def_render(row["name"], f, keep))
    if err:
        try:
            _sh.copy2(bak, path)
        except OSError:
            pass
        return jsonify({"ok": False, "err": err}), 500
    back = _agent_def_read(path)
    if back is None or back["name"] != row["name"] or back["desc"] != f["desc"]:
        try:
            _sh.copy2(bak, path)
        except OSError:
            pass
        return jsonify({"ok": False, "err": "写完回读不对，已恢复备份"}), 500
    return jsonify({"ok": True, "file": path, "scope": scope, "name": row["name"], "backup": bak})


def _agent_defs_delete(data, name):
    """删除：内置拒删；文件不在也如实说（清单刷新一下就没了）。
    file 给了就只按文件名认（清单行上的 file，最准）——不回落按 name 兜底，否则文件被外部改名后
    file 找不到会误删另一个 frontmatter 同名的文件；没给 file 才按 name 在这些后缀里找。两条路都做
    realpath 归属检查——名字或文件名里有 ../ 一律不许出定义目录。没给 file 时，若名字与文件名不同
    （手改过 frontmatter 的 name）按 name 找不到，回头按 frontmatter 的 name 找一遍（唯一命中才删）。
    保留名拒删只拦按 name 删（内置定义没有文件，能按 file 删的就是自定义定义）。"""
    scope = str(data.get("scope") or "user").strip()
    if scope not in ("user", "project"):
        return jsonify({"ok": False, "err": "作用域只认 user（全局）/ project（本项目）"}), 400
    sid = str(data.get("sid") or "").strip()
    # 名字不 strip：前后空格原样进校验（首尾空格的名字会被正则拒），否则「 foo」会静默写成 foo
    name = str(data.get("name") or "")
    from src.harness import zcode_launch_cfg as _zlc
    d = _zlc.agents_dir() if scope == "user" else _agent_project_dir(sid)
    if not d:
        return jsonify({"ok": False, "err": "找不到定义目录"}), 400
    file = str(data.get("file") or "")     # 不 strip：尾空格进校验被拒，不许被折叠成另一文件名
    path = None
    if file:
        # 文件名只许单层名字 + 定义后缀（不许带目录分隔、不许 ..）
        base = os.path.basename(file.replace("\\", "/"))
        if base != file or not any(base.lower().endswith(ext) for ext in _AGENT_DEF_EXTS):
            return jsonify({"ok": False, "err": "文件名不合法：%s" % file}), 400
        cand = os.path.join(d, base)
        if _agent_def_in_dir(d, cand):
            path = cand
    else:
        if name and name.lower() in _RESERVED_AGENT_LOWER:
            return jsonify({"ok": False, "err": "内置子代理不能删"}), 400
        if not name:
            return jsonify({"ok": False, "err": "缺少子代理名"}), 400
        if not _AGENT_NAME_RE.match(name):
            return jsonify({"ok": False, "err": "名字不合法：%s" % name}), 400
        for ext in _AGENT_DEF_EXTS:
            cand = os.path.join(d, name + ext)
            if _agent_def_in_dir(d, cand):
                path = cand
                break
        if path is None and name:
            # 按名字没找到（frontmatter 的 name 与文件名不同）：按实际解析出的 name 找，唯一命中才算
            hits = [p for p in _agent_def_files(d)
                    if (lambda r: r is not None and r["name"].strip().lower() == name.lower())(_agent_def_read(p))]
            if len(hits) == 1:
                path = hits[0]
    if path is None:
        return jsonify({"ok": False, "err": "找不到定义文件：%s" % (file or name)}), 404
    if not _agent_def_in_dir(d, path):
        return jsonify({"ok": False, "err": "找不到定义文件：%s" % (file or name)}), 404
    # 文件里实际的 name（与清单里显示的一致）：删掉后清禁用登记按它算 ID
    row = _agent_def_read(path)
    eff = (row and row.get("name")) or name or os.path.splitext(os.path.basename(path))[0]
    try:
        os.remove(path)
    except OSError as e:
        return jsonify({"ok": False, "err": "删不掉：%s" % e}), 500
    # 用户级定义删掉时把禁用清单里它的 ID 一并摘掉：残留的 ID 在重建同名定义时会把它一建就停掉
    #（基座按 ID 挡，不认识文件还在不在）
    if scope == "user":
        def _mutate(doc):
            dis = doc.get("disabledAgentIds")
            mine = _AGENT_DISABLE_FMT % eff.strip().lower()
            ids = [str(x) for x in (dis if isinstance(dis, list) else [])]
            if mine in ids:
                doc["disabledAgentIds"] = [x for x in ids if x != mine]
                _agent_state_touch(doc)
        ok2, err2 = _agent_state_mutate(_mutate)
        if not ok2:
            # 文件已删、状态没动成：定义已经没了，如实说禁用登记没清掉（下次重建同名时手动启用即可）
            return jsonify({"ok": True, "file": path,
                            "warn": "定义已删，但它停用登记没清掉（%s）：重建同名后要手动启用" % err2})
    return jsonify({"ok": True, "file": path})


def _agent_defs_set_state(data, name):
    """启停：只用户级。停用往 disabledAgentIds 加基座口径的 ID，启用摘掉。
    名字与 create/delete 同口径校验格式（不许把任意字符串写进禁用清单）。"""
    if not name:
        return jsonify({"ok": False, "err": "缺少子代理名"}), 400
    if not _AGENT_NAME_RE.match(name):
        return jsonify({"ok": False, "err": "名字只许字母数字 _ . - 与空格，1~64 字，字母数字开头"}), 400
    if name.lower() in _RESERVED_AGENT_LOWER:
        return jsonify({"ok": False, "err": "内置子代理不在禁用清单里（内置只能改模型与档位）"}), 400
    scope = str(data.get("scope") or "user").strip()
    if scope != "user":
        return jsonify({"ok": False, "err": "项目级的定义基座不停用（禁用清单只对用户级生效）"}), 400
    enabled = bool(data.get("enabled"))

    def _mutate(doc):
        dis = doc.get("disabledAgentIds")
        ids = [str(x) for x in (dis if isinstance(dis, list) else [])]
        mine = _AGENT_DISABLE_FMT % name.strip().lower()
        ids = [x for x in ids if x != mine]
        if not enabled:
            ids.append(mine)
        doc["disabledAgentIds"] = ids
        _agent_state_touch(doc)

    ok, err = _agent_state_mutate(_mutate)
    if not ok:
        return jsonify({"ok": False, "err": err}), 500
    return jsonify({"ok": True, "name": name, "enabled": enabled})


def _agent_defs_set_builtin(data, name):
    """内置子代理的模型与思考档位：写 agents-state.json 的覆盖与跟随标记。"""
    from src.harness import zcode_launch_cfg as _zlc
    if name not in _RESERVED_AGENT_NAMES:
        return jsonify({"ok": False, "err": "内置子代理只有：%s" % "、".join(_RESERVED_AGENT_NAMES)}), 400
    model = str(data.get("model") or "").strip()
    thought = str(data.get("thought") or "").strip()
    if thought and thought not in _THOUGHT_LEVELS:
        return jsonify({"ok": False, "err": "思考档位不认识：%s" % thought}), 400
    selection = None
    if model:
        provider, sep, mid = model.partition("/")
        provider, mid = provider.strip(), mid.strip()
        if not sep or not provider or not mid or "$" in model:
            return jsonify({"ok": False, "err": "模型要写完整的「供应方标识/模型名」"}), 400
        selection = {"providerId": provider, "modelId": mid}
        if thought:
            selection["options"] = {"reasoningLevel": thought}
    elif thought:
        return jsonify({"ok": False, "err": "思考档位要跟着模型一起设（跟随会话时档位跟会话走）"}), 400

    def _mutate(doc):
        ov = doc.get("builtInModelSelectionOverrides")
        overrides = {k: v for k, v in (ov.items() if isinstance(ov, dict) else ())
                     if isinstance(v, dict)}
        inh = doc.get("builtInModelInheritParent")
        inherit = [str(x) for x in (inh if isinstance(inh, list) else []) if x in _RESERVED_AGENT_NAMES]
        # 手设登记只认管理页明确写过的值（与 merge_subagent_state 同一口径；无登记的旧值不算手设）
        manual = _zlc.manual_builtin_from_state(doc)
        if selection is not None:
            overrides[name] = selection
            inherit = [x for x in inherit if x != name]
            # 手设登记存值本身（含 provider）：merge_subagent_state 靠它在方案没指定时保住手设
            manual[name] = selection
        else:
            overrides.pop(name, None)
            if name not in inherit:
                inherit.append(name)
            manual.pop(name, None)
        doc["builtInModelSelectionOverrides"] = overrides
        doc["builtInModelInheritParent"] = inherit
        doc["fcManualBuiltIn"] = manual
        doc.pop("fcManualBuiltInOverrides", None)   # 旧旁路键（中间形态）不再使用
        _agent_state_touch(doc)

    ok, err = _agent_state_mutate(_mutate)
    if not ok:
        return jsonify({"ok": False, "err": err}), 500
    return jsonify({"ok": True, "name": name, "model": model, "thought": thought})


@harness_bp.route("/skills")
def harness_skills():
    """技能列表（复用 claude_sessions 发现层，harness 上下文 cwd）。
    附带中文描述缓存（skill_zh_cache.json），前端「技能需要翻译」的持久层
    ——静态映射未命中的英文 desc，由 /skill_zh/translate 落缓存。"""
    from src.harness.claude_sessions import list_skills
    cwd = request.args.get("cwd") or None
    return jsonify({"ok": True, "skills": list_skills(cwd),
                    "zh": _skill_zh_load()})


def _skill_zh_load():
    try:
        with open(_SKILL_ZH_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _skill_zh_save(d):
    try:
        tmp = _SKILL_ZH_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        _st.replace_retry(tmp, _SKILL_ZH_FILE, budget=_st.REPLACE_WAIT)
    except OSError:
        pass


_llm_cool_until = [0.0]     # 翻译失败冷却：网关故障/方案切换窗口期不反复白发请求


def _llm_translate_batch(pairs):
    """用 settings.json 配的模型批量翻译英文技能描述。返回 {原文: 译文}。

    走 anthropic 兼容网关（base_url + /v1/messages），失败静默空表——
    翻译是锦上添花，不该让菜单报错；冷却 2 分钟后前端下次触发再试。
    每次调用都实时重读 settings.json：用户切换配置方案（网关/模型/凭据）
    后自动跟随，无需重启。
    """
    import urllib.request
    env = {}
    try:
        p = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
        with open(p, "r", encoding="utf-8") as f:
            env = (json.load(f).get("env") or {})
    except Exception:
        return {}
    base = (env.get("ANTHROPIC_BASE_URL") or "").rstrip("/")
    token = env.get("ANTHROPIC_AUTH_TOKEN") or ""
    # settings 里的模型名带 [1M]/[1m] 这类上下文窗口标记（CLI 侧口径），
    # 网关直调不认——实测 400「模型不存在」，剥掉末尾方括号段再发
    model = re.sub(r"\[[^\]]+\]$", "", env.get("ANTHROPIC_MODEL") or "")
    if not base or not token or not model:
        return {}
    body = "\n".join("%d. %s" % (i + 1, t) for i, t in enumerate(pairs.values()))
    prompt = (
        "把下面的软件技能描述逐条翻译成简洁的简体中文一句话（保留产品名/"
        "专有名词，不超过40字）。严格按「序号. 中文」逐行输出，不要任何"
        "解释或多余内容。\n\n" + body)
    payload = json.dumps({"model": model, "max_tokens": 4000,
                          "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(
        base + "/v1/messages", data=payload, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + token,
                 "x-api-key": token,
                 "anthropic-version": "2023-06-01",
                 # 部分网关按 UA 白名单放行 Anthropic 协议
                 # （仅 claude-cli/*，Python-urllib 默认 UA 一律 403）
                 "User-Agent": "claude-cli/2.0.0 (external, cli)"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode("utf-8", errors="replace"))
        text = "".join(b.get("text", "") for b in (d.get("content") or [])
                       if isinstance(b, dict))
        _llm_cool_until[0] = 0.0          # 成功清冷却
    except Exception:
        _llm_cool_until[0] = time.time() + 120   # 失败冷却 2 分钟再试
        return {}
    out = {}
    keys = list(pairs.keys())
    for line in text.splitlines():
        m = re.match(r"^\s*(\d+)\.\s*(.+)$", line)
        if not m:
            continue
        i = int(m.group(1)) - 1
        if 0 <= i < len(keys):
            out[keys[i]] = m.group(2).strip()[:80]
    return out


@harness_bp.route("/skill_zh/translate", methods=["POST"])
def harness_skill_zh_translate():
    """把未汉化的英文技能描述交给 LLM 翻译并入缓存。body: {items:[{name,desc}]}。
    返回 {ok, map}（本次新增的翻译，含缓存里已有的）。"""
    data = request.get_json(force=True, silent=True) or {}
    items = data.get("items") or []
    cache = _skill_zh_load()
    # 待翻 = 描述非空、不含中文、且缓存没覆盖的原文（构建时已跳过缓存命中）
    todo = []
    for it in items:
        if not isinstance(it, dict):
            continue
        desc = (it.get("desc") or "").strip()
        if not desc or re.search(r"[一-鿿]", desc) or desc in cache:
            continue
        if desc not in todo:
            todo.append(desc)
    if todo and time.time() >= _llm_cool_until[0]:
        translated = _llm_translate_batch({k: k for k in todo})
        for src, zh in translated.items():
            if zh:
                cache[src] = zh
        if translated:
            _skill_zh_save(cache)
    return jsonify({"ok": True, "map": cache})


@harness_bp.route("/files")
def harness_files():
    """@ 文件引用候选列表：浅层扫描会话 cwd（两层深度防大目录卡顿，
    隐藏文件滤除；名字短的排前——输入 a.js 时 a.js 应排在 xxxa.js 前）。"""
    cwd = request.args.get("cwd") or os.path.expanduser("~")
    q = (request.args.get("q") or "").strip().lower()
    if not os.path.isdir(cwd):
        return jsonify({"ok": False, "err": "目录不存在"}), 400
    # Windows 保留设备名（nul/con/prn/aux/com1…）：@ 引用出来无法读取，滤掉
    _win_reserved = {"nul", "con", "prn", "aux"}
    out, seen = [], set()

    def scan(dirp, depth):
        if len(out) >= 60 or depth < 0:
            return
        try:
            with os.scandir(dirp) as it:
                ents = list(it)
        except OSError:
            return
        dirs = []
        for e in ents:
            if len(out) >= 60:
                return
            if e.name.startswith("."):
                continue
            if os.name == "nt" and e.name.lower() in _win_reserved:
                continue
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                dirs.append(e)
                continue
            if q and q not in e.name.lower() and q not in e.path.lower():
                continue
            if e.path not in seen:
                seen.add(e.path)
                out.append({"name": e.name, "path": e.path})
        for e in dirs:   # 结果不足时下钻子目录
            if len(out) >= 60:
                return
            scan(e.path, depth - 1)

    scan(cwd, 1)
    out.sort(key=lambda x: len(x["name"]))
    return jsonify({"ok": True, "files": out[:30]})


@harness_bp.route("/upload", methods=["POST"])
def harness_upload():
    """附件上传：{name, data_b64} → 存 harness_uploads/ → 返回绝对路径。
    图片走消息 image 块；其他文件走路径文本（模型 Read 读取）。"""
    data = request.get_json(force=True, silent=True) or {}
    name = os.path.basename((data.get("name") or "file.bin").replace("\\", "/"))[:120]
    b64 = data.get("data_b64") or ""
    if not b64:
        return jsonify({"ok": False, "err": "空文件"}), 400
    try:
        raw = base64.b64decode(b64)
    except Exception:
        return jsonify({"ok": False, "err": "编码无效"}), 400
    if len(raw) > _UPLOAD_MAX:
        return jsonify({"ok": False, "err": "文件过大（>20MB）"}), 400
    os.makedirs(_UPLOAD_DIR, exist_ok=True)
    # 防同名覆盖：uuid 前缀
    path = os.path.join(_UPLOAD_DIR, uuid.uuid4().hex[:8] + "_" + name)
    try:
        with open(path, "wb") as f:
            f.write(raw)
    except OSError as e:
        return jsonify({"ok": False, "err": str(e)}), 500
    # 附件落盘成功后节流触发目录清理（半年过期 + 1GB 上限，见
    # src/data_hygiene.py；10 分钟节流 + 异步，不阻塞上传响应）
    try:
        from src.res.data_hygiene import cleanup_throttled
        cleanup_throttled()
    except Exception:
        pass
    return jsonify({"ok": True, "path": path, "name": name, "size": len(raw)})


@harness_bp.route("/file")
def harness_file():
    """附件原件。

    前端 chip 缩略图经 /api/harness/file?name= 取图（http 页面加载不了
    file:// 之外的盘符路径），这里只读地回 _UPLOAD_DIR 里的原件。

    防穿越：只取 basename，再校验 realpath 落在 _UPLOAD_DIR 内。
    path= 分支：贴图并名后附件路径指向 CLI 的 Temp images 原件
    （原名 1.png；上传副本是 hash 名），按整路径回源。白名单两处：
    _UPLOAD_DIR 任意文件 + %TEMP%/claude/**/images/ 下的图片原件
    （realpath 包含校验 + 父目录名必须是 images + 图片扩展名）。
    """
    p = request.args.get("path")
    if p:
        rp = os.path.realpath(p)
        up_root = os.path.realpath(_UPLOAD_DIR) + os.sep
        if rp.startswith(up_root):
            return send_from_directory(_UPLOAD_DIR, os.path.basename(rp))
        tmp_root = os.path.realpath(os.path.join(tempfile.gettempdir(), "claude")) + os.sep
        _img_ext = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
        if (rp.startswith(tmp_root) and os.path.basename(os.path.dirname(rp)) == "images"
                and rp.lower().endswith(_img_ext) and os.path.isfile(rp)):
            return send_file(rp)
        # 第三条白名单：图片扩展名 + 文件存在的任意路径直接回源（用户实锤
        # 「拖拽进来的图片无法点击预览」——拖拽文件来自任意盘，不落上面两处）。
        # 本机单用户工具，/api/read_text 已有任意绝对路径读文本的先例（敏感面
        # 更大），图片扩展名限死不放行脚本/文档，实质风险不新增。
        # 图片扩展名但文件已不在 → 明确 404「不存在/已删除」（落 403 非法路径
        # 是文案误导），前端 Lightbox 据此显示提醒
        if rp.lower().endswith(_img_ext):
            if os.path.isfile(rp):
                return send_file(rp)
            return jsonify({"ok": False, "err": "文件不存在或已删除：%s" % p}), 404
        return jsonify({"ok": False, "err": "非法路径"}), 403
    fn = os.path.basename((request.args.get("name") or "").replace("\\", "/"))
    if not fn:
        return jsonify({"ok": False, "err": "缺少 name"}), 400
    if os.path.realpath(os.path.join(_UPLOAD_DIR, fn)).startswith(
            os.path.realpath(_UPLOAD_DIR) + os.sep):
        return send_from_directory(_UPLOAD_DIR, fn)
    return jsonify({"ok": False, "err": "非法路径"}), 403
