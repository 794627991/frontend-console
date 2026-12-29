# -*- coding: utf-8 -*-
"""harness.routes —— harness 会话的 HTTP 路由（/api/harness/*）：连接与发送、回退与救援、上下文与模型、子代理投影与回放、技能与附件。"""
import base64
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from flask import Blueprint, Response, jsonify, request, send_file, send_from_directory
import logging
log = logging.getLogger(__name__)
from .. import app_state as _st
from src.harness.claude_conn import _humanize_claude_error, _resolve_claude_exe
from .lifecycle import _ensure_gc, _get_or_create
from .consts import _SKILL_ZH_FILE, _UPLOAD_DIR, _UPLOAD_MAX, _sessions, _sessions_lock
from .meta import _meta, _meta_load, _meta_lock, _meta_save, _meta_tombstones
from .models import available_models
from .session import HarnessSession, _profile_for_conn, _session_ctx_used, _session_ctx_window
from .transcript import (_dln_inject, _rewind_mark, _subagent_transcript_candidates,
                           transcript_for)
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


# Agent Teams：成员会话由负责人派活、续聊（team_send 走 send_message，不经这两个接口）。
# 前端把成员会话的输入卡置灰，接口这边是兜底——用户要交代事情回负责人的会话说
_MEMBER_NO_SEND = "这是团队成员的会话，由负责人派活；要交代事情请回负责人的会话"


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
    # 拒收排在复活之前：成员的进程被闲置回收后，先复活再拒收等于每误点一次白拉起
    # 一个进程（成员带 Bash 与自动执行权限，还占活进程名额）
    if getattr(s, "team_root", None):
        return jsonify({"ok": False, "err": _MEMBER_NO_SEND}), 400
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
    # 「停止」是叫停：收件箱里的团队通知不许在回合一终结时把会话再拉起来
    ok, err = s.interrupt(halt=True)
    return jsonify({"ok": ok, "err": err}) if not ok else jsonify({"ok": True})


@harness_bp.route("/kill", methods=["POST"])
def harness_kill():
    """手动退出进程（/exit 命令）。会话记录保留，下次发消息自动 --resume。"""
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if not s.alive:
        return jsonify({"ok": True, "note": "进程已不在运行"})
    s.kill_proc(quiet=False)     # 不吞 exit：让前端收到「进程已结束」事件收尾
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# 会话回退（/rewind）——爆窗/坏回合的逃生门。
# 场景实锤：一次 Read 截图就能把上下文打到满窗，此时 /compact 自身也要发
# 全量历史去压缩、请求直接超窗——会话被砖死。
# 回退 = 把转写截断到「最后第 N 个完整回合」（result 行）之后，备份保全量，
# 杀进程，下次发消息 --resume 按截断后的转写续上下文（CLI 原生语义）。
# ---------------------------------------------------------------------------
def _jsonl_path_for(session_id):
    import glob as _glob
    for cand in _glob.glob(os.path.join(os.path.expanduser("~"), ".claude",
                                        "projects", "*", session_id + ".jsonl")):
        return cand
    return None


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


def _user_text_of_row(o):
    """user 行的文本：字符串形态或 text 块数组拼起来。"""
    c = (o.get("message") or {}).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(b.get("text", "") for b in c
                       if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _is_injected_user_text(t):
    """注入型 user 行（不该当回合起点）：旧版启动提示 [harness] boot …、续命注入、
    中断/续跑机器标记，以及 <system-reminder> 这类纯注入提示。团队通知（[团队] …）
    与任务通知（<task-notification>）不在此列——它们是唤醒回合的起点（实时与重建
    都各开一个带来源头的独立回合，见 session._turn_start / v4rebuild._Synth._sysnote）。"""
    from .bridges import RENEW_NOTE_PREFIX
    from .transcript import _NOISE_RE, _sysnote_of
    s = (t or "").strip()
    if not s:
        return False
    if s.startswith(("[harness] boot ", RENEW_NOTE_PREFIX)):
        return True
    if _NOISE_RE.match(s):
        return True
    _sn = _sysnote_of(s, "")
    return bool(_sn and _sn.get("kind") == "system-reminder")


def _is_turn_start(L):
    """回合边界行判定（新 CLI 转写）。

    旧转写以 {"type":"result"} 行收尾每个回合；现行 CLI 的转写里已**没有
    result 行**（实测最新会话：assistant/user/attachment/api-request 等，
    result 为 0）——所以回滚函数不能只靠 result 找边界。

    新边界 = **真实人类消息行**：user 型、非 isMeta、content 不含 tool_result
    块，且文本不是注入型（[harness] boot …、<system-reminder>、续命注入、中断/续跑
    机器标记——见 _is_injected_user_text）；团队通知与任务通知叫醒的回合也各是一个
    独立回合（它们开回合），照算边界。
    isMeta 的 user 行是注入上下文（agent-message / system-reminder /
    [Image:…]），tool_result 的 user 行是工具回填——都不开回合。"""
    if '"type":"user"' not in L:
        return False
    try:
        o = json.loads(L)
    except Exception:
        return False
    if o.get("type") != "user":
        return False
    if o.get("isMeta") or (o.get("message") or {}).get("isMeta"):
        return False
    c = (o.get("message") or {}).get("content")
    if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result"
                                    for b in c):
        return False
    if _is_injected_user_text(_user_text_of_row(o)):
        return False
    return True


def _rewind_jsonl(session_id, turns=1, drop_out=None, drop_real_out=None):
    """截断转写：回退最后 turns 个回合。返回 (ok, msg)。

    回合边界双格式兼容——旧转写按 result 行、新转写按回合起始行
    （_is_turn_start，见其 docstring）。drop_out 给了（列表）就追加被丢弃部分起点时刻的
    毫秒数（见 _rewind_drop_from）——三个回滚模式同一口径，重建时拿它判痕迹归属、丢弃
    被回滚回合留下的（见 v4rebuild）。drop_real_out 给了就追加同一个起点是否取自被丢弃
    部分的行（回落值 False——只随当次提示行兜底，不记进痕迹文件）。"""
    p = _jsonl_path_for(session_id)
    if not p:
        return False, "找不到会话转写文件"
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    idxs = [i for i, L in enumerate(lines)
            if '"type":"result"' in L]
    if idxs:
        # 旧格式：保留到最后第 turns 个 result 行（含）。丢弃最后 turns 个
        # 完整回合（未完成的尾部行随之丢弃）；最多退到只剩首回合
        # （全退空转写 resume 语义不明，不做）
        turns = max(1, min(turns, len(idxs) - 1)) if len(idxs) > 1 else 1
        cut = idxs[len(idxs) - 1 - turns]
        keep = lines[:cut + 1]
    else:
        # 新格式：回合 = 从每个回合起始行到下一回合起始行（不含）。
        # 回退 turns 个 = 删掉最后 turns 段（含未完成的尾段）。
        starts = [i for i, L in enumerate(lines) if _is_turn_start(L)]
        if len(starts) < 2:
            return False, "转写里没有完整回合可回退"
        turns = max(1, min(turns, len(starts) - 1))
        keep = lines[:starts[len(starts) - turns]]
    if len(keep) == len(lines):
        return False, "转写尾部没有可丢弃的回合"
    if drop_out is not None or drop_real_out is not None:
        ms, real = _rewind_drop_from(lines, keep)
        if drop_out is not None:
            drop_out.append(ms)
        if drop_real_out is not None:
            drop_real_out.append(real)
    return _rewind_write(p, lines, keep, "已回退 %d 个完整回合" % turns)


def _rewind_jsonl_ts(session_id, ts, drop_out=None, drop_real_out=None):
    """锚点截断（消息级回滚）：保留到 ts 所属回合结束为止。drop_out / drop_real_out 同 _rewind_jsonl。
    ts 是该 AI 消息事件的 ISO 时间戳（前端从回放行带入 dataset）。

    ts 所属回合的结束点 = 其后第一个 result 行（旧转写）或第一个
    timestamp >= ts 的回合起始行（新转写，不含该行）。"""
    p = _jsonl_path_for(session_id)
    if not p:
        return False, "找不到会话转写文件"
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    has_result = any('"type":"result"' in L for L in lines)
    cut = None
    if has_result:
        for i, L in enumerate(lines):
            if '"type":"result"' not in L:
                continue
            try:
                o = json.loads(L)
            except Exception:
                continue
            if str(o.get("timestamp") or "") >= ts:
                cut = i
                break
        if cut is not None:
            keep = lines[:cut + 1]
    if cut is None:
        # 新格式：第一条 timestamp >= ts 的回合起始行（ts 消息之后
        # 的人类消息），截到它之前
        for i, L in enumerate(lines):
            if not _is_turn_start(L):
                continue
            try:
                o = json.loads(L)
            except Exception:
                continue
            if str(o.get("timestamp") or "") >= ts:
                cut = i - 1
                break
        if cut is None:
            return False, "锚点消息之后没有完整回合"
        if cut < 0:
            return False, "锚点时间戳早于会话首个回合"
        keep = lines[:cut + 1]
    if len(keep) == len(lines):
        return False, "已在锚点位置，没有可回退的内容"
    if drop_out is not None or drop_real_out is not None:
        ms, real = _rewind_drop_from(lines, keep)
        if drop_out is not None:
            drop_out.append(ms)
        if drop_real_out is not None:
            drop_real_out.append(real)
    return _rewind_write(p, lines, keep, "已回滚到指定消息")


def _last_content_ms(lines):
    """保留段里最后一条 user / assistant 行的 ISO 时刻（从尾往前找，跳过 result 与
    读不出时刻的行）。只作被丢弃部分一行时刻都读不出时的回落（见 _rewind_drop_from）。"""
    for L in reversed(lines):
        try:
            o = json.loads(L)
        except Exception:
            continue
        if o.get("type") in ("user", "assistant"):
            t = o.get("timestamp")
            if t:
                return str(t)
    return ""


def _rewind_drop_from(lines, keep):
    """被丢弃部分第一条读得出时刻的行的毫秒数——这次回滚的被丢弃区间从这里起；返回
    (毫秒数, 是否取自被丢弃部分的行)。新转写（不带 result 行）三个模式的第一行都是下一
    回合的起始行；旧转写是 result 行之后的第一行，行型不定，但同属被丢弃的那个回合、
    不晚于它的任何痕迹。保留段末回合的痕迹写在该回合收尾时（被叫停、进程退出），早于
    下一回合的起始——拿末条正文的时刻当分界会把它们误丢，被叫停的回合回滚后就从「已
    停止」变回正常完成，所以分界取在这里。被丢弃部分一行时刻都读不出时回落到保留段
    最后一条 user / assistant 行的时刻（再读不出是 0）——那就是会误丢的分界，现行转写
    每行带时刻、不触发；回落值早于保留段末回合自己的痕迹，所以只随当次提示行做一次性
    兜底、不记进痕迹文件（记盘后每次重建都会误丢）。"""
    for L in lines[len(keep):]:
        try:
            t = json.loads(L).get("timestamp")
        except Exception:
            continue
        ms = _iso_ms(t)
        if ms:
            return ms, True
    return _iso_ms(_last_content_ms(keep)), False


# 回滚锚点时刻匹配：投影行 at 与转写 timestamp 的口径差（不同流式首字/落盘）容忍范围
_ANCHOR_TS_TOL_MS = 60000


def _rewind_jsonl_anchor(session_id, anchor, ts="", drop_out=None, drop_real_out=None):
    """文本锚点截断（消息级回滚主路径）：锚点 = 某条 AI 消息正文的前缀
    （前端从气泡带入，实时/回放两路都有文本），保留被点的这条回复及其回合，
    裁掉它之后的全部回合（用户拍板「回滚到这里」的意思——「只不要当前回复之后，
    能点回滚的说明当前已经结束的会话了」）。

    ts 给了（被点回复所在行的时刻，ISO 或毫秒）就在多个同前缀的候选里选时刻
    最近的那一条：同一会话里有两条回复前 60 字相同时不至于滚到更靠后那条。
    投影行的 at 是流式首字时刻，转写的 timestamp 是定稿落盘时刻——调用方给
    at + durMs 才是同一口径（见 msgRewind / TextRow）。同刻（与两条 timestamp 的差值
    相等）的候选取最靠前的。

    回合结束点双格式——锚点之后的第一个 result 行（旧转写），或
    第一个回合起始行（新转写，不含；见 _is_turn_start）。drop_out 给了（列表）
    就追加被丢弃部分起点时刻的毫秒数（见 _rewind_drop_from），重建时拿它判痕迹
    归属、丢弃被回滚回合留下的（见 v4rebuild）。drop_real_out 同 _rewind_jsonl。"""
    p = _jsonl_path_for(session_id)
    if not p:
        return False, "找不到会话转写文件"
    a = (anchor or "").strip()[:60]
    if not a:
        return False, "缺少回滚锚点"
    want_ms = 0
    if ts not in (None, ""):
        want_ms = int(ts) if isinstance(ts, (int, float)) else _iso_ms(ts)
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    hit, hit_gap = None, None
    for i in range(len(lines) - 1, -1, -1):
        if '"type":"assistant"' not in lines[i]:
            continue
        try:
            o = json.loads(lines[i])
        except Exception:
            continue
        c = (o.get("message") or {}).get("content")
        if isinstance(c, str):
            txt = c
        elif isinstance(c, list):
            txt = "".join(b.get("text", "") for b in c
                          if isinstance(b, dict) and b.get("type") == "text")
        else:
            txt = ""
        if not txt.strip().startswith(a):
            continue
        if not want_ms:
            hit = i
            break
        gap = abs(_iso_ms(o.get("timestamp")) - want_ms)
        # 从尾向头扫：相等（同刻）时替换成更靠前的，兑现「同刻取最靠前」
        if hit_gap is None or gap <= hit_gap:
            hit, hit_gap = i, gap
    if hit is not None and want_ms and hit_gap and hit_gap > _ANCHOR_TS_TOL_MS:
        # 离得最近的候选也差得远（如带了个对不上转写的时刻）：仍按最近命中，但记一笔方便排查
        log.info("回滚锚点按时刻就近匹配偏差较大 sid=%s gap=%dms", session_id, hit_gap)
    if hit is None:
        return False, "锚点消息不在会话记录里"
    cut = None
    for i in range(hit + 1, len(lines)):
        # 旧转写：result 行是该回合收尾（保留到它含）；新转写：下一回合的
        # 人类消息行是边界（保留到它不含）——先撞见哪个用哪个
        if '"type":"result"' in lines[i]:
            cut = i
            keep_incl = True
            break
        if _is_turn_start(lines[i]):
            cut = i
            keep_incl = False
            break
    if cut is None:
        # 锚点之后既无 result 也无下一回合：锚点就在转写尾部——
        # 它已是最后一条消息，没有可丢弃的内容
        return False, "锚点之后没有可回退的内容（它已是最后一条消息）"
    keep = lines[:cut + 1] if keep_incl else lines[:cut]
    if len(keep) == len(lines):
        return False, "锚点之后没有可回退的内容"
    if drop_out is not None or drop_real_out is not None:
        ms, real = _rewind_drop_from(lines, keep)
        if drop_out is not None:
            drop_out.append(ms)
        if drop_real_out is not None:
            drop_real_out.append(real)
    return _rewind_write(p, lines, keep, "已回滚到指定消息")


def _rewind_write(p, lines, keep, brief):
    """备份全量并原子写截断结果。返回 (ok, msg)。"""
    import shutil
    bak = p + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(p, bak)                     # 全量备份——历史永不丢
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(keep)
    # 刚写完的 tmp 可能正被安全软件扫描：带上界等，别让一次占用把回滚弄失败
    _st.replace_retry(tmp, p, budget=_st.REPLACE_WAIT)
    return True, ("%s（丢弃 %d 行；全量备份 %s）"
                  % (brief, len(lines) - len(keep), os.path.basename(bak)))

# ---- 超窗救援（/rescue）---------------------------------------------------
# 场景（用户定调）：极少数时候上下文爆到 API 400——/compact 的压缩请求
# 自身就超窗（爆死态），/rewind 整回合回退丢的恰是最近的活。救援策略：
# 保留首回合（任务定义）+ 最近回合（手头的活），丢弃**中部最大的回合**
# （通常是早期的大体积工具输出）直到回到安全余量——最小语义损失。
# 回合边界与 _rewind_* 同判据（_is_turn_start），整段丢弃不破坏回合内的
# tool_use/tool_result 配对。

_RESCUE_META_TYPES = {"api-request", "api-request-blob", "api-request-shape",
                      "queue-operation", "last-prompt", "atis-latch",
                      "mode", "tools-used", "cost-state", "system"}
# 兜底比率按 1 字符 = 0.5 token：中文为主时实际约 1 token ≈ 1.5~2 字符，
# 按英文 4 字符/token 估会低估近半 → 欠裁 → 救完仍 400。救援宁可多裁；
# 有真实用量时会按 used 重新标定覆盖它
_RESCUE_DEFAULT_RATIO = 0.5


def _rescue_plan(lines, used, window, target_ratio=0.62):
    """纯计算：从转写行规划「丢哪些回合」。返回 (plan, err)。

    plan = {"drop": [回合下标…], "sizes": [...], "total_chars": n,
            "est_before": t, "est_after": t, "target": t, "ratio": r}
    回合 0（任务基线）永不丢；候选按「体量降序、同体量旧者先」丢弃直到
    估算 ≤ window*target_ratio。used>0 时用真实用量标定字符→token 比率。

    /compact 后旧行不再被 resume 重放（isCompactSummary 边界），只有边界之后的
    行占用上下文——估算从最后一个压缩边界起算，否则全文件字符稀释比率 → 欠裁。
    压缩边界之前的回合成本≈0，保留不参与估算。"""
    if not lines:
        return None, "会话转写为空"
    if not window:
        return None, "拿不到模型上下文窗口（先发一条消息或 /status）"
    # 最后一个压缩边界（与 _session_ctx_used 同标记）
    base = 0
    for i, L in enumerate(lines):
        if '"isCompactSummary":true' in L:
            base = i + 1
    starts = [i for i, L in enumerate(lines) if _is_turn_start(L)]
    if len(starts) < 2:
        return None, "会话不足两个完整回合，救援没有裁剪空间（请回滚到锚点或新建会话）"
    # 边界之前的回合整段保留（成本 0，不进估算）；回合 0 改指边界之后的
    # 首个回合（它是压缩后的任务基线）
    live = [k for k, st in enumerate(starts) if st >= base]
    if not live:
        return None, "压缩边界后没有完整回合，无需救援（上下文已归零）"
    first_live = live[0]
    bounds = [(st, (starts[k + 1] if k + 1 < len(starts) else len(lines)))
              for k, st in enumerate(starts)]

    def _seg_bytes(a, b):
        n = 0
        for L in lines[a:b]:
            try:
                t = json.loads(L).get("type")
            except Exception:
                t = None
            if t in _RESCUE_META_TYPES:
                continue       # 请求快照/元数据行是正文副本，双计会失真
            n += len(L)
        return n

    sizes = [_seg_bytes(a, b) for a, b in bounds]
    # 压缩边界之前的回合/文件头：保留但成本记 0（resume 不重放）
    live_sizes = [sizes[k] if k >= first_live else 0 for k in range(len(bounds))]
    live_head = _seg_bytes(base, starts[first_live]) if starts[first_live] > base else 0
    total = sum(live_sizes) + live_head
    ratio = (float(used) / total) if (used and total > 0) else _RESCUE_DEFAULT_RATIO
    target = int(window * target_ratio)

    def _est(chars):
        return int(chars * ratio)

    if _est(total) <= target:
        return None, ("当前估算约 %dK tokens，未超 %dK 的安全线，无需救援"
                      % (_est(total) // 1024, target // 1024))
    kept = total
    drop = []
    # 候选 = 压缩边界之后、除任务基线外的回合（边界前回合成本 0，丢了也
    # 不减估算、白损历史——不参与）
    cand = [k for k in range(first_live + 1, len(bounds)) if live_sizes[k] > 0]
    for k in sorted(cand, key=lambda k: (-live_sizes[k], k)):
        if _est(kept) <= target:
            break
        kept -= live_sizes[k]
        drop.append(k)
    if _est(kept) > target:
        return None, ("压缩后上下文仍超限（约 %dK > %dK）——任务基线自身过大，"
                      "请拆小任务后新建会话" % (_est(kept) // 1024, target // 1024))
    return {"drop": sorted(drop), "sizes": live_sizes, "total_chars": total,
            "est_before": _est(total), "est_after": _est(kept),
            "target": target, "ratio": ratio,
            "first_live": first_live}, None


def _turn_user_text(line):
    """回合起始行的人类指令文本（rescue 续跑用）。"""
    try:
        o = json.loads(line)
    except Exception:
        return ""
    c = (o.get("message") or {}).get("content")
    if isinstance(c, str):
        return c.strip()
    if isinstance(c, list):
        return "".join(x.get("text", "") for x in c
                       if isinstance(x, dict) and x.get("type") == "text").strip()
    return ""


@harness_bp.route("/rescue", methods=["POST"])
def harness_rescue():
    """/rescue：超窗救援。丢中部最大回合回安全余量（首回合/最近内容尽量
    保留），杀进程后若末回合被丢则自动重发其指令续跑任务。全量备份。"""
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if not s.session_id:
        return jsonify({"ok": False, "err": "会话还没有内容可救援"}), 400
    from .session import _session_ctx_used, _session_ctx_window
    try:
        used, _w, _c = _session_ctx_used(s)
    except Exception:
        used = 0
    try:
        window = _session_ctx_window(s) or _w
    except Exception:
        window = _w or 0
    p = _jsonl_path_for(s.session_id)
    if not p:
        return jsonify({"ok": False, "err": "找不到会话转写文件"}), 400
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    plan, err = _rescue_plan(lines, used, window)
    if not plan:
        return jsonify({"ok": False, "err": err}), 400
    starts = [i for i, L in enumerate(lines) if _is_turn_start(L)]
    bounds = list(zip(starts, starts[1:] + [len(lines)]))
    dropset = set(plan["drop"])
    # 组装保留行 + 记每个回合的人类指令（末回合被丢时用它自动续跑）
    keep = []
    if starts[0] > 0:
        keep.extend(lines[:starts[0]])
    last_turn_text = ""
    for k, (a, b) in enumerate(bounds):
        txt = _turn_user_text(lines[a])
        if txt:
            if k == len(bounds) - 1:
                last_turn_text = txt          # 末回合指令（无论去留都记下）
        if k in dropset:
            continue
        keep.extend(lines[a:b])
    if len(keep) == len(lines):
        return jsonify({"ok": False, "err": "救援计划为空（没有可裁剪的回合）"}), 400
    # 进程必须先杀（与 /rewind 同因）：CLI 在写同一 jsonl 时截断会丢快照后
    # 的新行，Windows 下恰持句柄时 os.replace 抛 PermissionError
    s.kill_proc(quiet=True)
    s.invalidate_ctx_usage()        # 回退 / 裁剪改写了上下文：读数与实报一并作废
    try:
        s._turn_id = ""
    except Exception:
        pass
    ok, msg = _rewind_write(p, lines, keep, "超窗救援")
    if not ok:
        return jsonify({"ok": False, "err": msg}), 500
    # 自动续跑：末回合被丢（爆炸点就在其中）→ 重发该回合的人类指令；
    # 末回合保留（爆点在中部）→ 已有结论，不重复消耗，提示继续即可。
    # 指令本体 >20K 字符不自动重发——巨指令本身可能就是爆点，原样重发＝
    # 再爆一次；提示用户精简后手动发
    _TOO_BIG_RESEND = 20000
    tail_dropped = (len(bounds) - 1) in dropset
    resend_skipped_big = tail_dropped and len(last_turn_text) > _TOO_BIG_RESEND
    resent = False
    err2 = None
    if (tail_dropped and not resend_skipped_big
            and str(data.get("resend", "auto")) != "off" and last_turn_text):
        # send_message 不自带复活（复活在 send 路由）——先 --resume 拉起
        if not s.alive and not s.revive_if_dead():
            err2 = "进程复活失败"
        else:
            # 裁剪不会改变 _session_ctx_used 的读数（它取 jsonl 尾部最后一条
            # assistant usage）——不跳过容量判定的话，越需要救援的爆死态越救
            # 不回来。此处转写已按 target_ratio 裁过。
            ok2, err2 = s.send_message(last_turn_text, skip_capacity=True)
            resent = bool(ok2)
    summary = ("已丢 %d 个中部回合（估算 %dK→%dK，安全线 %dK）"
               % (len(dropset), plan["est_before"] // 1024,
                  plan["est_after"] // 1024, plan["target"] // 1024))
    if resent:
        summary += "；已自动重发最后指令续跑"
    elif resend_skipped_big:
        summary += ("；末回合指令过大（%d 字符）未自动重发——精简后手动发送"
                    % len(last_turn_text))
    elif tail_dropped and last_turn_text:
        summary += "；自动续发失败（%s），请手动重发" % (err2 or "未知")
    else:
        summary += "；末回合已保留，继续发消息即可"
    return jsonify({"ok": True, "msg": summary + "；" + msg.split("；", 1)[-1],
                    "dropped": len(dropset),
                    "est_before": plan["est_before"],
                    "est_after": plan["est_after"],
                    "resent": resent})


@harness_bp.route("/rewind", methods=["POST"])
def harness_rewind():
    """/rewind [n]：回退最近 n 个完整回合（默认 1）。杀进程，下次发消息
    自动 --resume 续上回退后的上下文。爆窗（含 /compact 也压不动的砖死态）
    与「刚才那轮搞砸了」两个场景的统一逃生门。"""
    data = request.get_json(force=True, silent=True) or {}
    s = _get_or_create((data.get("sid") or "").strip())
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if not s.session_id:
        return jsonify({"ok": False, "err": "会话还没有内容可回退"}), 400
    anchor = str(data.get("anchor") or "").strip()
    ts = str(data.get("ts") or "").strip()
    anchor_ts = data.get("anchor_ts")
    # 进程必须先杀：截断时 CLI 仍在写同一 jsonl 会丢快照后的新行，且
    # Windows 下 CLI 恰持句柄时 os.replace 抛 PermissionError → 路由裸奔
    # 出 500 HTML（违反全路由 JSON 错误形态）。先杀，截断失败也返回 400
    s.kill_proc(quiet=True)
    s.invalidate_ctx_usage()                  # 用量读数与实报窗口作废（守卫/窗口判定重算）
    # quiet 杀吞 exit/turn_error → _turn_id 悬挂：下回合 send 复用旧 tid 不发
    # turn_started，重建时那个回合也被当成还在飞——随杀即清
    try:
        s._turn_id = ""
    except Exception:
        pass
    drop_out = []
    drop_real_out = []
    try:
        if anchor:
            # 消息级回滚主路径：文本锚点（气泡正文前缀）+ 被点回复的时刻（同前缀就近）
            ok, msg = _rewind_jsonl_anchor(s.session_id, anchor, anchor_ts, drop_out,
                                           drop_real_out)
        elif ts:
            # 时间戳锚点（备用）
            ok, msg = _rewind_jsonl_ts(s.session_id, ts, drop_out, drop_real_out)
        else:
            try:
                turns = int(data.get("turns") or 1)
            except Exception:
                turns = 1
            ok, msg = _rewind_jsonl(s.session_id, turns, drop_out, drop_real_out)
    except Exception as e:
        ok, msg = False, "转写重写失败：%s" % e
    if not ok:
        return jsonify({"ok": False, "err": msg}), 400
    # 记下这次被丢弃的时间区间：重建据此判痕迹归属。历代区间都从痕迹文件里来——
    # 下面一换代，上一条回滚提示行就不在本代日志里了。回落值（被丢弃部分一行时刻
    # 都读不出）不记：它早于保留段末回合自己的痕迹，记盘后每次重建都会误丢；
    # 回落只随当次提示行做一次性兜底
    if drop_out and drop_out[0] and drop_real_out and drop_real_out[0]:
        if not _rewind_mark(s.sid, drop_out[0], int(time.time() * 1000)):
            msg += "（回滚区间记录未落盘）"
    # 日志重写即换代（ZCode logEpoch 语义）——转写被截断，事件流的旧 seq 空间
    # 即刻作废；换代后再 emit 提示行（落在新时代里）。客户端持旧 epoch 重连 →
    # ack(mode=reset) → transcript 重建。
    # 新 epoch 先落 meta、再切日志文件（见 store.bump_epoch）：两件之间崩溃时
    # 重启看到「新代没有日志」走转写合成，不会拿旧代文件续号把回滚的历史复活。
    # meta 没落成时 bump_epoch 把旧代日志改名作废、再以 rewound 新开这一代
    # （见 store._void_old_journal）：转写已截断，回滚结果不靠旧代日志——照旧把
    # 提示行写下去，不让回滚结果丢掉
    try:
        s.log.bump_epoch(on_prepare=s.sync_meta)
    except Exception:
        # 换代没成：旧代日志已改名作废（改名不成则落了 .void 标记，本进程内作废；
        # 若连标记也没写成同进程仍当它作废、重启后旧代日志会被采信），
        # 但旧 epoch 的旧 feed 还在注册表里——摘掉它，下一次对账按已截断的转写
        # 重新合成，回滚当场可见（不然 realign 拿回的还是回滚前的全量快照）
        log.warning("回滚换代未完成（meta 没落成，旧代日志已作废） sid=%s",
                    s.sid, exc_info=True)
        try:
            from . import v4hub as _v4h
            _v4h.v4_invalidate_main(s.sid)
        except Exception:
            pass
    # 分支世代 +1——旧代排队输入作废（回退后的世界线里失去意义），
    # input_discarded 事件显式通知前端清队列
    try:
        s.bump_generation(reason="rewind")
    except Exception:
        pass
    s.sync_meta()
    # drop_from_ms：这次回滚的丢弃起点——痕迹文件里的区间记录之外的一道（那次记录没写成
    # 时最新一次回滚仍拦得住），重建时拿它当「从这里往后都被丢弃」的区间
    s.emit({"kind": "raw", "text": "⏪ " + msg + "——发送消息即续上回退后的上下文",
            "drop_from_ms": drop_out[0] if drop_out and drop_out[0] else 0})
    return jsonify({"ok": True, "msg": msg, "epoch": s.log.epoch})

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
    # 成员会话不收用户的排队（同 /send）：排队的条目由后端泵在回合终结时直接
    # send_message，不经过 /send 的拒收——不在这里拦，成员干活时点一次「重发」
    # 就能把用户的话排进它的上下文。团队通知走 queue_machine，不经这个接口
    if getattr(s, "team_root", None):
        return jsonify({"ok": False, "err": _MEMBER_NO_SEND}), 400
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
    # 挂的其它 MCP 全没算）。数据源里没有这个拆分，无法精确——面板只显示
    # API 实报的真数。


@harness_bp.route("/set_model", methods=["POST"])
def harness_set_model():
    """会话内切模型。

    claude 进程的 --model 与端点配置都是启动参数，活进程改不了——做法是 quiet 杀掉 +
    --resume 同一 session_id 重启：上下文连续，新模型下次回复即生效。
    引导词随 start() 重新生成。
    前端收 model_switched 事件渲染分割线。

    多方案并存：可以切到**任一方案的任一模型**——新进程的端点、
    密钥、档位、窗口按新的「方案 · 模型」重新下发（launch_cfg）。团队成员的会话只能在本
    方案内换模型（一律用负责人的方案）。body: {sid, model, conn?}
      conn   模型属于哪个方案；不给就在所有方案里找唯一有这个模型的那个（_pick_model）

    切换前看一眼容量：会话已用上下文放不进目标模型的窗口就不切（409，带 used /
    window），前端引导「先压缩再切」。硬切过去进程起得来，但第一条消息必被容量拦截，
    用户还得再切回来。"""
    from src.harness import launch_cfg as _lc
    data = request.get_json(force=True, silent=True) or {}
    sid = (data.get("sid") or "").strip()
    model = (data.get("model") or "").strip() or None
    conn = (data.get("conn") or "").strip() or None
    s = _get_or_create(sid)
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    if s.busy:
        return jsonify({"ok": False, "err": "AI 正在回复中，回复结束后再切模型"}), 409
    prof, ent, err = _pick_model(conn, model)
    if err:
        return jsonify({"ok": False, "err": err}), 400
    target = ent["id"]
    target_conn = str(prof.get("name") or "") or None
    from src.harness.claude_default import active_scheme_name
    _cur_conn = (s.conn or "").strip() or active_scheme_name()
    _same = _cur_conn == (target_conn or "") and _lc.same_model(s.model, target)
    # 编队里岗位的成员：方案与模型由用户在编队里定。在它的会话里切了，下次就位又按
    # 编队来，两头对不上（team_routes 经 register_team_post_lookup 登记查询）
    if (getattr(s, "team_root", None) and not _same
            and _TEAM_POST_LOOKUP is not None and _TEAM_POST_LOOKUP(s)):
        return jsonify({"ok": False,
                        "err": "这是编队里岗位的成员，方案与模型由用户在「任务管理 → 编队」里定——"
                               "要换，去那里换"}), 400
    # Agent Teams：成员一律用负责人的方案（用户拍板）。派出去之后成员的方案就不
    # 动了；界面上成员的模型按钮是置灰的，这里是接口直调的兜底——只许在本方案内换模型
    if getattr(s, "team_root", None) and _cur_conn != (target_conn or ""):
        return jsonify({"ok": False,
                        "err": "这是团队成员的会话，只能用派它时负责人的那一家方案——要换方案，"
                               "回负责人的会话切，再重新派成员"}), 400
    if _same:
        # 已经在用它：幂等返回（也让「切回当前模型」不被下面的容量预检拦住）
        return jsonify({"ok": True, "model": s.model, "conn": s.conn or "",
                        "window": _session_ctx_window(s)})
    target_win = int(_lc.model_window(prof, target) or 0)
    used, _w, _c = _session_ctx_used(s) if s.session_id else (0, 0, False)
    if used > 0 and target_win > 0 and used >= int(target_win * 0.97):
        return jsonify({
            "ok": False, "over": True, "used": used, "window": target_win,
            "model": target, "conn": target_conn or "",
            "err": "本会话已用上下文约 %s，放不进模型「%s」的 %s 窗口——先 /compact 压缩再切，"
                   "或换一个大窗口的模型" % (_lc.window_tag(used), target,
                                          _lc.window_tag(target_win))}), 409
    s.model = target
    s.conn = target_conn
    # 记来源——用户手选。
    s.model_origin = "user"
    s.live_model = None   # 旧实报随模型切换作废，start 按新 model 注入
    # 旧模型的 modelUsage.contextWindow 必须一起作废：否则坏数据阈值
    # （max(settings, 实报)）与「settings 未配时的显示分母」都沿用旧模型
    #（1M 模型切到 256K 后阈值仍按 1M，累计口径的坏数据不再被归零）
    s.last_result = None
    # 进程是我们自己杀的，就得由我们拉回来——刚起、还没拿到 claude 会话号的会话
    # 也一样（不拉的话会话就此死透，下一条消息被「会话已失效」挡回）。本来就不在
    # 跑的闲置会话仍只在有会话号可续时才拉：切模型只是记账，不替用户把进程起来。
    # 后台子代理在跑时不重启：kill 会把承载它们的进程一起杀掉（用户令「子代理后台
    # 执行时，主会话不能被杀导致子代理无法正常返回」）——记账先行，进程留到子代理
    # 跑完后的下一条消息再按配置指纹热更换新
    _bgk = getattr(s, "bg_busy", None)
    _bg = bool(_bgk()) if _bgk else False
    _was_alive = s.alive
    if s.alive and not _bg:
        with s._start_lock:
            # 锁内复检：判定与拿到锁之间读线程可能刚登记了后台子代理，或用户刚发出新消息
            if not (_bgk() if _bgk else False) and not s.busy:
                s.kill_proc(quiet=True)      # 吞 exit：计划内重启不弹「进程已结束」
            else:
                _bg = True
    if not _bg and (_was_alive or s.session_id):
        s.revive_if_dead(fresh=True)     # 失败无妨：下次 send 前仍会 revive
    s.scheme = target_conn or s.scheme
    s.sync_meta()
    # 分割线写「方案-模型」：光写模型名不知道是哪家 API 的（同名模型多家都有）
    _scheme_show = target_conn or active_scheme_name()
    _sw_text = ("%s-%s" % (_scheme_show, s.model or "默认模型")
                if _scheme_show else (s.model or "默认模型"))
    if _bg:
        # 后台任务在跑：进程没换——告知新模型等后台任务结束后的下一条消息才生效
        _sw_text += "（后台任务运行中，子代理结束后发下一条消息时生效）"
    s.emit({"kind": "model_switched", "text": _sw_text})
    return jsonify({"ok": True, "model": s.model, "conn": s.conn or "",
                    "window": _session_ctx_window(s)})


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
        # 尾窗只重放了最后一段：tps（会话累计均速、缓存命中率）不是全会话口径，
        # 不冒充会话状态下发——等后台全量换上来那份快照的才是真的
        if isinstance(w.get("state"), dict):
            # 尾段只重放最后一段：会话累计口径（tps、结果/最终文本等）不是全会话值，
            # 不冒充会话状态下发——等后台全量换上来那份快照的才是真的
            w["state"] = {"busy": w["state"].get("busy"), "held": w["state"].get("held"),
                          "curTurn": w["state"].get("curTurn"),
                          "tps": None, "model": w["state"].get("model")}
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


@harness_bp.route("/v4/older")
def harness_v4_older():
    """某一行之前更早的一页（只读、无状态）：?sid=&before=&limit=。前端往上翻时取（v4store 的 loadOlder）。

    投影里始终是全量行，出线快照只给尾部一窗；更早的从这里一页一页取，取到头为止——没有回合窗口，也没有
    只读模式（用户拍板「全按照zcode来，只读模式可以退役」）。rows 都排在 before 之前，more 为真前面还有。
    取到的是此刻的样子：前端只收行号比它已有的第一行还小的行，订阅流上在途的增量照常到达、互不覆盖。"""
    s = _get_or_create(request.args.get("sid") or "")
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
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
    topic = (request.args.get("topic") or "main").strip()
    from . import v4hub
    if topic.startswith("sub:"):
        agent = topic[4:]
        if not re.match(r"^[0-9a-zA-Z_:.]{4,128}$", agent):
            return jsonify({"ok": False, "err": "topic 非法"}), 400
        import glob as _g
        csids = [x for x in (list(getattr(s, "lineage", None) or [])
                             + [s.session_id]) if x]
        main_dir = None
        for csid in csids:
            for cand in _g.glob(os.path.join(os.path.expanduser("~"),
                                             ".claude", "projects", "*",
                                             csid + ".jsonl")):
                main_dir = os.path.dirname(cand)
                break
            if main_dir:
                break
        from .transcript import _subagent_transcript_candidates
        paths = _subagent_transcript_candidates(main_dir, csids, agent) \
            if main_dir else []
        # 兜底判据是「候选里没有真 subagents 转写就补」：只看 paths 非空会被
        # tasks/*.output 等可读但不产出的候选挡住（paths 非空但 hydrate 零行=
        # 回放仍空）。真转写两层深：
        # projects/<项目>/<csid>/subagents/agent-<id>.jsonl
        _has_real = any(("subagents" in p) and p.endswith(".jsonl")
                        for p in paths)
        if not _has_real:
            for pat in (os.path.join("subagents", "agent-" + agent + ".jsonl"),
                        os.path.join("*", "subagents", "agent-" + agent + ".jsonl")):
                hit = _g.glob(os.path.join(os.path.expanduser("~"),
                                           ".claude", "projects", "*", pat))
                if hit:
                    paths = [hit[0]] + [p for p in paths
                                        if "subagents" not in p]
                    break
        # 子订阅意向登记——watcher 按需 hydrate 的闸与主 feed 等价。
        # feed 注册键统一 harness sid（s.sid）：session_id 会被 CLI 首 init 从
        # None 换成 uuid（键漂移=订阅绑孤儿 feed，见 v4hub 文档）
        try:
            v4hub.v4_sub_want(s.sid, agent)
        except Exception:
            pass
        # handler 只拿引用、不取订阅计数（acquire=False）：HEAD 请求/未被消费
        # 的响应，Flask 根本不会启动生成器，finally 永不执行——在这里取计数的话
        # 每次都泄漏 +1（实测 HEAD 后 n=1、GET+close 后 n=0）。计数在 gen() 首行
        # acquire=True 原子重取（取引用与计数在 hub 锁内完成，杜绝「handler 拿到
        # 引用→reap 恰好收走→gen 绑孤儿」竞窗），与 finally 的 release 同函数配对。
        feed = v4hub.v4_sub_feed(s.sid, agent, paths, acquire=False)
        # 订阅时刻强制对账一轮（用户实测「重开 pane 还是残缺/结论永不到」）：
        # 冻结 feed（增量截尾时代丢的尾段）由此自愈，uuid 去重幂等；订阅者随后
        # 的 deltas 帧自然拿到补回的行与 state.final
        try:
            from .subagent_watch import push_paths_once
            push_paths_once(s, agent, paths)
        except Exception:
            pass
    else:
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
                      # Agent Teams：团队开关与成员身份（前端据此不把成员会话列进
                      # 左栏、把它们放到标题行的成员 tab 条上）
                      "team": bool(m.get("team", True)),
                      # 开关不可改的会话（建档时 team_locked）：界面不画团队开关
                      "team_locked": bool(m.get("team_locked")),
                      "team_root": m.get("team_root") or "",
                      "team_name": m.get("team_name") or "",
                      "team_archetype": m.get("team_archetype") or "",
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
    """转写直出（诊断 / 外部集成用；会话历史气泡走 v4 投影，不经这里）。?sid=。转写不存在
    返回 lines:[]。不判被回滚的痕迹行（与投影的判据不同）。"""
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
    # 水位在**读文件之前**捕获：transcript_for 解析大会话可达百毫秒，期间 emit
    # 的事件行先于读窗不入 lines、又 ≤ 应答 seq，旧水位会把它们判为「已含」跳过
    # =从账与 DOM 双丢。lines_seq=读窗前快照：_sq > lines_seq 的 live 行前端一律
    # 保尾拼接（宁毫秒级重复 assistant/thinking，不丢消息）
    _seq0 = s._seq
    lines = transcript_for(s)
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
_AGENTID_RE = re.compile(r"^[0-9a-zA-Z_-]{8,64}$")


def _resolve_cache_put(key, val):
    """进程内结果记忆（FIFO 128）：同 tid 二次点击零成本。"""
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


@harness_bp.route("/subagent_tail")
def harness_subagent_tail():
    """子代理转写增量尾读——运行中段实时思考的数据源。
    ?sid=&agent=<agentId>&offset=<n> → {ok, found, text, offset}。
    背景：CLI stream-json 不转发子代理（sidechain）thinking 块（实测 112 事件
    0 块 vs 转写落盘 146 块），而 tasks\\<id>.output 实时落盘含全部思考。前端
    对运行中段 2s 轮询本接口：从 offset 读到文件尾，只消费到最后一个行边界
    （半行留待下次——JSONL 行边界切不会截断 UTF-8 多字节序列），返回新增完整
    行的原文与消费后的新 offset。found=False = 转写不存在（协作包装/旧会话/
    尚未落盘）——前端静默跳过下轮再试。"""
    s = _get_or_create(request.args.get("sid") or "")
    if not s:
        return jsonify({"ok": False, "err": "会话不存在"}), 404
    agent = (request.args.get("agent") or "").strip()
    if not agent or not re.match(r"^[0-9a-zA-Z_-]{8,64}$", agent):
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
    if not main_dir:
        return jsonify({"ok": True, "found": False, "text": "", "offset": offset})
    # 候选路径依序试（与回放/段注入同源）；跳过 0 字节文件——现行 CLI 会预建
    # 空的 tasks\<id>.output（恒 0 字节不写），isfile 命中即返回会把有数据的
    # subagents jsonl（第三源）永久堵死：运行中轮询与完成回填都只能看到空转写
    # =思考全程断供。size 读取在 try 内（含 0 字节判定）——isfile 通过后文件
    # 被删的竞态也不裸抛
    for p in _subagent_transcript_candidates(main_dir, csids, agent):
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


def _delete_one(sid):
    """删一个会话在后端的全部痕迹（不做级联——级联在 harness_delete）。返回它
    原来的会话对象（不在内存就是 None）。"""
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
    try:
        from . import v4hub
        v4hub.v4_drop_session(sid)
    except Exception:
        pass
    if s:
        s.close()
    with _meta_lock:
        _meta_load()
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
    return s


# 删会话的前置钩子：会话上挂着别的东西的模块在这里登记「删它之前先处理什么」。
# 现在的登记方是 team_routes（删负责人 = 连成员会话和任务板一起删；删成员 = 撤
# 登记）。方向只能是「登记方 → 本模块」：本模块不 import 登记方，否则
# routes → 登记方 → session → … → routes 成一个函数内 import 的环
# （守卫 tests/test_module_graph.py 的延迟边环基线只许缩小）。
_delete_hooks = []


def register_delete_hook(fn):
    """登记删会话前的级联处理。fn(sid) 返回必须一并删掉的会话 sid；重复登记不叠加。"""
    if callable(fn) and fn not in _delete_hooks:
        _delete_hooks.append(fn)
    return fn


# 同上，登记方也是 team_routes：「这个成员会话占的是编队里的哪个岗位」。
# /set_model 据此不许在岗位成员的会话里切模型——席位的唯一依据是任务板，本模块不读板
_TEAM_POST_LOOKUP = None


def register_team_post_lookup(fn):
    """登记岗位查询：fn(会话对象) → 它占的岗位 id，不占返回 None。后登记的覆盖先登记的。"""
    global _TEAM_POST_LOOKUP
    if callable(fn):
        _TEAM_POST_LOOKUP = fn
    return fn


@harness_bp.route("/delete", methods=["POST"])
def harness_delete():
    """删会话：杀进程 + 删元数据（~/.claude 转写不动）。body: {sid}。
    Agent Teams：删的是团队负责人时，它的全部成员会话与任务板一并删；删的是成员时，
    撤登记、它名下进行中的任务回到待认领（team_routes 经 register_delete_hook 登记）。"""
    data = request.get_json(force=True, silent=True) or {}
    sid = (data.get("sid") or "").strip()
    extra = []
    for hook in list(_delete_hooks):
        try:
            extra += [x for x in hook(sid) if isinstance(x, str) and x and x != sid]
        except Exception:
            log.exception("删会话 %s 的级联钩子 %r 失败", sid, getattr(hook, "__name__", hook))
    for one in [sid] + extra:
        _delete_one(one)
    return jsonify({"ok": True})


def _recover_scan():
    """扫描磁盘上没进注册表的会话 jsonl（数据自救：列表的兜底入口）。

    列表唯一来源是 claude_harness.json，它一旦被清（写入撕裂/多开互相
    覆盖）会话就"看不见"了，但转写还在 ~/.claude/projects/ 下。这里把
    注册表里没有的 jsonl 全列出来，标题取文件头首条人工消息，cwd/时间
    取文件内的真实值。只读文件头，几十 MB 的转写也不会卡。

    无用会话直接屏蔽（用户定调：只留真正的会话）：
    - 人工消息为 0 → 跨会话协作的后台从会话，恢复出来只有陌生
      干活记录；
    - 首条人工消息命中测试句式（hi/只回复/从1数到/暗号/探测脚本指令
      等）→ 测代理/测工具留下的垃圾；
    - 人工消息 ≤1 且文件 <100KB → 一句话探测会话，无实质内容。
    """
    import re as _re
    test_re = _re.compile(
        r"^(你好|hi\b|hello|test|测试|ping|1\+1"
        r"|只回复|回复(一个字|两个字|ok\b|hi\b|exactly)|reply with|respond with"
        r"|从\s*1\s*数到|数到\s*\d+"
        r"|记住暗号|记住你不能识图|你是一个?专门识图|你是识图会话"
        r"|call the (mcp )?tool|use the \w+ tool|run the bash command"
        r"|用 (mcp__|read 工具|bash 工具|listagents|sendmessage|ansi)"
        r"|请(用 bash 工具|直接回答|只回复|深入思考|做两件事|做三件事|调用|输出)"
        r"|输出一段)",
        _re.I)
    _meta_load()
    have = {m.get("session_id") for m in _meta.values() if m.get("session_id")}
    proj = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    items = []
    if not os.path.isdir(proj):
        return items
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
            # 无用会话屏蔽：从会话 / 测试句式 / 一句话探测（规则详见函数头注释）
            if (not human
                    or test_re.match(title or "")
                    or (human <= 1 and st.st_size < 100 * 1024)):
                continue
            items.append({"session_id": csid, "human": human, "human_more": truncated,
                          "title": (title or "").replace("\n", " ").strip()[:60] or "（无标题会话）",
                          "cwd": cwd, "size": st.st_size,
                          "last_active": int(st.st_mtime * 1000)})
    items.sort(key=lambda x: -x["last_active"])
    return items


@harness_bp.route("/recoverable")
def harness_recoverable():
    """列出可恢复的孤儿会话（盘上有转写、注册表没条目）。"""
    try:
        items = _recover_scan()
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500
    return jsonify({"ok": True, "items": items})


@harness_bp.route("/recover", methods=["POST"])
def harness_recover():
    """把盘上的孤儿会话找回列表：补注册表条目（不启动进程，发消息才复活）。
    body: {session_id, title?}。cwd 取转写内的真实值——--resume 必须在
    原目录跑才能续上旧上下文。"""
    data = request.get_json(force=True, silent=True) or {}
    csid = (data.get("session_id") or "").strip()
    if (not csid or "/" in csid or "\\" in csid or ".." in csid
            or not all(ch in "0123456789abcdef-" for ch in csid.lower())):
        return jsonify({"ok": False, "err": "非法 session_id"}), 400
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
    的模型——任一会话可以切到任一方案的任一模型。

    旧字段留给还在用它们的读者：models（扁平名单）现在是全部方案的并集，
    default 仍是默认方案的主模型名。没有方案时与原来完全一样。"""
    from src.harness import launch_cfg as _lc
    d = available_models()
    groups = _lc.model_catalog()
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
    """/mcp 命令的数据源。headless(-p) 会话没有 CLI 的交互式 MCP 面板，
    这里代跑 `claude mcp list` 拿真实的 server 清单与连接健康状态，
    原文返给前端按行渲染（CLI 的输出格式随版本变，不硬解析）。"""
    exe, is_shim = _resolve_claude_exe()
    argv = (["cmd.exe", "/c", exe] if is_shim else [exe]) + ["mcp", "list"]
    try:
        r = subprocess.run(
            argv, capture_output=True, timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or b"").decode("utf-8", errors="replace")
        err = (r.stderr or b"").decode("utf-8", errors="replace").strip()
        if err:
            out += ("\n" + err)
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "err": "claude mcp list 超时（45s）——可能有 server 健康检查卡住"})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)})
    return jsonify({"ok": True, "output": out.strip()})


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
      subagent    指定值实际解析成的模型（指定了且在这一家表里就是它；表外 = 回退这一家的
                  重档；没指定 = 空串——不是「留空后会用什么」，那是 fallback）
      fallback    留空时会用的：方案快照自带的子代理档位键（存方案时带进去的，launch_env
                  原样下发）；空串 = 不下发，通用子代理跟随主会话模型
      is_default  这一份是不是默认方案（默认方案的值在全局 config.json；面板的说明与
                  保存提示按它分）——默认方案也有名字，不能拿「有没有名字」判
      models / default_model   这一家的模型表（下拉用）
      name        方案名（空 = 这台机器还没有方案）"""
    from src.harness import launch_cfg as _lc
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
        resolved = _lc._subagent_override(prof) if prof else ""
        # 与 launch_env 同一口径：这个键有值就原样下发，空白等于没有
        fallback = str(_lc._snapshot_env(prof).get("CLAUDE_CODE_SUBAGENT_MODEL") or "").strip() \
            if prof else ""
    except Exception:
        models, default_model, resolved, fallback = [], "", "", ""
    # 定义文件里模型名不在这个方案模型表里的子代理：面板里列出来，给「改成跟随当前模型」
    # （POST /agent_model_fix）的入口。名字照显示，看得出定义里写的是什么
    invalid_defs = []
    try:
        for _n, (_m, _p) in _agent_defs().items():
            if _agent_def_model_outside_table(_m, prof):
                invalid_defs.append({"type": _n, "model": _m})
    except Exception:
        invalid_defs = []
    return jsonify({"ok": True, "chosen": chosen, "subagent": resolved, "fallback": fallback,
                    "is_default": bool(_lc.is_default_conn(pname)),
                    "models": models, "default_model": default_model, "name": pname,
                    "invalid_defs": invalid_defs})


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


# 定义文件的 frontmatter 里 CLI 自己认的模型别名（映射到环境里的档位模型、或跟主会话）——不算「不在方案表里」
_AGENT_MODEL_ALIASES = frozenset(("sonnet", "opus", "haiku", "inherit"))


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
    # YAML 重复键通行语义：后值覆盖前值，多条 model 取最后一条
    m_models = list(re.finditer(r"^model:\s*(.+?)\s*$", fm, re.M))
    m_model = m_models[-1] if m_models else None
    if not m_model:
        return "", ""
    name = (m_name.group(1) if m_name else "").strip().strip('"\'') \
        or os.path.splitext(os.path.basename(path))[0]
    model = m_model.group(1).strip().strip('"\'')
    return name, model


def _frontmatter_bounds(src):
    """定义文件源码里的 frontmatter：返回 (正文起点, 结束点, frontmatter 文本) 或 None。
    首行的 --- 与下一行独占的 --- 之间；BOM 不算内容。"""
    m1 = re.match(r"^\ufeff?---[ \t]*\r?\n", src)
    if not m1:
        return None
    i1 = m1.end()
    m2 = re.search(r"^---[ \t]*(?:\r?\n|$)", src[i1:], re.M)
    if not m2:
        return None
    return i1, i1 + m2.start(), src[i1:i1 + m2.start()]


def _agent_defs():
    """~/.claude/agents/*.md → {名字: (模型名, 路径)}。按路径排序遍历，同名取靠后的
    （与原先 dict 覆盖同形，但顺序确定）。"""
    out = {}
    try:
        import glob as _g
        d = os.path.join(os.path.expanduser("~"), ".claude", "agents")
        for p in sorted(_g.glob(os.path.join(d, "*.md"))):
            name, model = _parse_agent_def(p)
            if name and model:
                out[name] = (model, p)
    except Exception:
        pass
    return out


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
    """模型名是否「表外」：不是 CLI 认的别名，也不是该方案模型表里的名字（same_model 去窗口后缀比）。
    模型表取不到（方案未知）时当表空，非别名都算表外（与 /agent_models 一致）。"""
    if str(model or "").strip().lower() in _AGENT_MODEL_ALIASES:
        return False
    from src.harness import model_table as _mt
    ids = [str(x.get("id") or "") for x in _mt.profile_models(prof)] if prof is not None else []
    return not any(_mt.same_model(model, k) for k in ids)


@harness_bp.route("/agent_models")
def harness_agent_models():
    """子代理类型 → 模型名映射。扫 ~/.claude/agents/*.md 的
    frontmatter（name/model 字段——用户自己放的代理定义），供前端在
    Task 起跑时显示子代理用什么模型。读不到 model 的条目不出现在映射里
    （内置代理 Explore/Plan 等没有定义文件——前端标注「主链模型」）。
    实跑模型以子代理 assistant 事件的 message.model 为准（网关映射后可能与
    frontmatter 不同），本接口只管起跑时的预显示。只读、无缓存（目录极小）。
    通用子代理的模型不在这里：它经会话 env 下发（launch_cfg._subagent_override），
    面板数据走 /subagent_model。"""
    agents = {n: m for n, (m, _p) in _agent_defs().items()}
    # 通用子代理（无定义文件的 general-purpose/Task）的模型经会话 env 下发
    # （launch_cfg._subagent_override / 快照档位），定义文件里查不到——单独带给
    # 前端，段头「角色 · 模型」用它（用户实锤：段头只有角色名）。
    # prof 的取法与 /subagent_model 相同：带 sid 按那个会话实际注入的方案。
    generic = ""
    prof_b = None          # 下面两段各自兜异常：第一段抛了，第二段也要有这个名字可读
    try:
        from src.harness import launch_cfg as _lc_g
        _sid_b = str(request.args.get("sid") or "").strip()
        if _sid_b:
            _found_b, prof_b = _sid_profile(_sid_b)
            if not _found_b:          # 档案里也没有这个会话：显示用，回落默认方案
                prof_b = _lc_g.find_profile(_lc_g.active_name())
        else:
            prof_b = _lc_g.find_profile(_lc_g.active_name())
        if prof_b is not None:
            generic = str(_lc_g._subagent_override(prof_b) or "") or \
                str(_lc_g._snapshot_env(prof_b).get("CLAUDE_CODE_SUBAGENT_MODEL") or "").strip()
    except Exception:
        pass
    # 定义文件里写了模型、这个名字却不在该会话方案的模型表里（也不是 CLI 认的档位别名）：CLI 派这个
    # 子代理时直接拿它去派、不经方案表，上游多半不认识，派出去就失败（用户实测「审计子代理模型不对、
    # 无法使用」）。单列出来给前端标警示；agents 照旧带原名
    invalid = {}
    try:
        for _n, _m in agents.items():
            if _agent_def_model_outside_table(_m, prof_b):
                invalid[_n] = _m
    except Exception:
        pass
    return jsonify({"ok": True, "agents": agents, "generic": generic, "invalid": invalid})


def _agent_bak_path(path):
    """定义文件写前备份的路径：时间戳到微秒（同秒并发不互相覆盖），撞名换递增后缀。"""
    _now = time.time()
    base = "%s.bak-%s-%06d" % (path, time.strftime("%Y%m%d-%H%M%S", time.localtime(_now)),
                               int((_now % 1) * 1000000) % 1000000)
    bak, n = base, 1
    while os.path.exists(bak):
        bak = "%s-%d" % (base, n)
        n += 1
    return bak


def _prune_agent_backups(path, keep=5):
    """同一份定义自动留的写前备份只留最近 keep 份（目录卫生）；只认自动时间戳形态的文件名，其余不碰。"""
    try:
        import glob as _g
        prefix = path + ".bak-"
        pat = re.compile(r"^\d{8}-\d{6}(?:-\d{6})?(?:-\d+)?$")
        baks = [p for p in _g.glob(_g.escape(prefix) + "*")
                if pat.match(p[len(prefix):])]
        for p in sorted(baks)[:-keep]:
            try:
                os.remove(p)
            except OSError:
                pass
    except Exception:
        pass


@harness_bp.route("/agent_model_fix", methods=["POST"])
def harness_agent_model_fix():
    """把定义文件里表外模型名的子代理改成跟随当前模型（frontmatter 的 model 改成 inherit）。

    body: {type, sid?, name?}——type 是 /agent_models 的键（定义文件的 name）；sid / name
    与 /agent_models 同口径，用来判这个模型是不是表外。只改 frontmatter 里那一行 model，
    其余原样；写前在同目录留备份 <文件>.bak-<时间戳>，写后回读确认；成功后自动留的旧
    备份只保留最近 5 份（手工命名的文件不清）。别名与表内模型不改。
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
                        "err": "模型「%s」在这个方案的模型表里（或是 CLI 认的别名），不用改" % model}), 400
    try:
        with open(path, "rb") as f:
            has_bom = f.read(3) == b"\xef\xbb\xbf"
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            src = f.read()
    except OSError as e:
        return jsonify({"ok": False, "err": "读不了定义文件：%s" % e}), 500
    bounds = _frontmatter_bounds(src)
    if bounds is None:
        return jsonify({"ok": False, "err": "定义文件里找不到 frontmatter"}), 400
    i1, i2, fm = bounds
    # 多条 model 行取最后一条（YAML 重复键通行语义：后值覆盖前值）。只换值那一段
    #（不吃换行）：model 是 frontmatter 末行时闭合 --- 仍独占一行，CRLF 也保留
    ms = list(re.finditer(r"^model:[ \t]*([^\r\n]*?)[ \t]*\r?$", fm, re.M))
    if not ms:
        return jsonify({"ok": False, "err": "定义文件的 frontmatter 里找不到 model 行"}), 400
    m = ms[-1]
    new_fm = fm[:m.start(1)] + "inherit" + fm[m.end(1):]
    out = src[:i1] + new_fm + src[i2:]
    bak = _agent_bak_path(path)
    tmp = "%s.tmp.%d.%d" % (path, os.getpid(), threading.get_ident())
    import shutil as _sh
    try:
        _sh.copy2(path, bak)
        with open(tmp, "w", encoding=("utf-8-sig" if has_bom else "utf-8"), newline="") as f:
            f.write(out)
        _st.replace_retry(tmp, path, budget=_st.REPLACE_WAIT)
    except Exception as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return jsonify({"ok": False, "err": "改定义文件失败：%s" % e}), 500
    # 写后回读：用同一套边界解析再验一遍（frontmatter 闭合行仍在、model 行是 inherit、名字没变）；
    # 不对就把备份盖回去
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            back = f.read()
    except OSError:
        back = ""
    bb = _frontmatter_bounds(back)
    bms = list(re.finditer(r"^model:[ \t]*([^\r\n]*?)[ \t]*\r?$", bb[2], re.M)) if bb else []
    bm = bms[-1] if bms else None
    check_name, _check_model = _parse_agent_def(path)
    if bb is None or bm is None or bm.group(1) != "inherit" or check_name != typ:
        try:
            _sh.copy2(bak, path)
        except Exception:
            pass
        return jsonify({"ok": False, "err": "写完回读不对，已恢复备份"}), 500
    _prune_agent_backups(path)
    return jsonify({"ok": True, "type": typ, "from": model, "to": "inherit", "file": path, "backup": bak})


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
