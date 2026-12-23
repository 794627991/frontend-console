# -*- coding: utf-8 -*-
"""历史转写重建：把 CLI 会话 jsonl、警示卡日志、中断痕迹日志解析成回放气泡行，
切回会话时灌进气泡。"""
import json
import os
import re
import time
import logging
log = logging.getLogger(__name__)
from .bridges import RENEW_NOTE_PREFIX, TEAM_NOTE_PREFIX
from .v4proto import CONTINUED_SUMMARY
from .zcode_store import ZCODE, engine_of

# 续命回合、中断痕迹与出错收尾原因的文案只在这里定义一处：发出的（session 实时发、这里回放转写时给）与重建路的
# 判据、合成（v4rebuild）认的是同一句。各写一遍的话，改了一处另一处静默失配——续命回合被降成没有来源、中断的回合
# 不收口、同一个回合刷新前后头上的出错原因不一样
RENEW_TURN_PREFIX = "上下文超窗，已自动重开会话"     # 续命那条消息的开头
# 中断痕迹的标识原文：写进痕迹文件、回放时原样给，重建路靠这句认出「这一回合是被叫停的」。它不是界面上的状态词——
# 界面上写「已停止」（用户拍板「已中断」一并改成「已停止」）；盘上存着的历史会话也是这一句，所以不改它
INTERRUPTED_TEXT = "已中断回复"
# 回合异常收尾的原因：写在收尾事件上，投影把它写在回合头上。实时发的与从转写合成的是同一句
TURN_ERROR_BRIEF = "回合异常收尾"


def renew_turn_text(rounds):
    """续命那条消息的全文（实时发的与转写回放给的同一句）。"""
    return "%s（%d 轮历史已后台迁移）" % (RENEW_TURN_PREFIX, int(rounds or 0))


# ---- 警示卡的落盘与回放（数据目录 harness_audit_log.jsonl）------------------
# 文件名、role 名与前缀是审计机制退役后留下的历史名目，沿用不改：现在往这个文件
# 写的只有保活提示卡（_notice_log_append）；旧会话的审计卡还在里面，回放时照旧
# 读出（只读兼容，不再有代码产生它们）。
_NOTICE_LOG_MAX = 512 * 1024
# 压缩分割线的文案：转写回放与实时流落的是同一句（v4feed 在 CLI 压缩完成时也落这一行）
COMPACT_MARK_TEXT = "上下文已压缩（/compact 摘要已并入模型记忆）"
# 旧审计续发消息的句式前缀：只用于回放时跳过那些 user 行（警示卡由本文件回放，出两份
# 就是双卡）。用户手打「[审计]」开头的普通消息不命中这个更长的前缀，照常出 user 行
_AUDIT_MSG_PREFIX = "[审计] 本回合检测到:"


def _notice_iso_now():
    """UTC ISO（Z 后缀，与 CLI 转写 timestamp 同款格式，可直接字符串比较）。"""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _notice_log_append(sid, text):
    """警示卡落盘（追加一行 {sid, ts, text}；超限截半保后半）。失败静默——回放缺卡不致命。"""
    try:
        from .. import app_state as _st
        p = os.path.join(_st.STATE_DIR, "harness_audit_log.jsonl")
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps({"sid": sid, "ts": _notice_iso_now(),
                                "text": str(text or "")[:4000]},
                               ensure_ascii=False) + "\n")
        if os.path.getsize(p) > _NOTICE_LOG_MAX:
            with open(p, "r", encoding="utf-8") as f:
                lns = f.readlines()
            with open(p, "w", encoding="utf-8") as f:
                f.writelines(lns[len(lns) // 2:])
    except Exception:
        pass


def _notice_log_read(sid):
    """读该会话的全部警示卡与旧审计卡（转写回放合并用）。返回 role='audit' 行列表。"""
    out = []
    try:
        from .. import app_state as _st
        p = os.path.join(_st.STATE_DIR, "harness_audit_log.jsonl")
        with open(p, "r", encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                if not isinstance(o, dict):
                    continue    # 是 JSON 但不是对象（null / 数字）：跳过这一行，后面的照常读
                if o.get("sid") == sid and o.get("text"):
                    out.append({"role": "audit", "text": str(o["text"])[:4000],
                                "ts": o.get("ts") or ""})
    except Exception:
        pass
    return out


def re_title(text):
    import re as _re
    t = _re.sub(r"\s+", " ", (text or "").strip())
    return (t[:24] + "…") if len(t) > 24 else t

# ---------------------------------------------------------------------------
# 历史转写重建（切回会话时把历史灌进气泡）
# ---------------------------------------------------------------------------
_SKIP_RE = None
# 中断/续跑机器标记行——纯 CLI 协议噪音，非用户输入，历史重建整行丢弃
# （用户定调「这些不要出现在聊天框」；成对出现：user 标记 + assistant
# "No response requested."）
_NOISE_RE = re.compile(
    r"^(\[Request interrupted by user( for tool use)?\]"
    r"|Continue from where you left off\.)", re.I)
# 自动续命摘要（英文 CLI 形态）——折叠成 renew 分割线（同 /compact 口径）
# 续接总结认哪一句与出线协议是同一份（v4proto.CONTINUED_SUMMARY）：两处各写一遍的话，改了一处另一处不跟
_CONT_RE = CONTINUED_SUMMARY
# 用户贴图的路径占位回显——提取成 files 图片（前端出缩略图），文本不再裸显
_IMG_ECHO_RE = re.compile(r"\[Image: source: ([^\]]+?)\]")
# CLI 原生 Read 回图的 meta 标注串（"[Image: original …] Multiply
# coordinates…"）——isMeta user 行 content 的整体形态（fullmatch 判定）
_IMG_META_RE = re.compile(r"\[Image: [^\]]+\]")

# 中断/退出痕迹持久化（数据目录/harness_trace.jsonl，警示卡日志同款机制）：
# 事件账本是内存态、重启即空，exit 行必须落盘，重启后才回放得出「之前中断过」。
# emit 侧（session.py）落盘，回放侧（transcript_for）读盘
def _trace_append(sid, kind, text, extra=None):
    """往痕迹文件追加一条；extra 并进记录（回滚的区间记录用）。写不进去不抛：痕迹是回放的
    辅证，不许它挡住叫停 / 回滚本身。"""
    try:
        from .. import app_state as _st
        from datetime import datetime, timezone
        _now = datetime.now(timezone.utc)
        # 带毫秒的 ISO（与 CLI 转写 timestamp 同款）：回滚按被丢弃的时间区间判痕迹归属，
        # 毫秒才分得出同一秒里谁在区间之前、谁在区间之内（见 v4rebuild._trace_is_dropped）
        _ts = _now.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (_now.microsecond // 1000)
        p = os.path.join(_st.STATE_DIR, "harness_trace.jsonl")
        rec = {"sid": sid, "kind": str(kind or ""), "ts": _ts, "text": str(text or "")[:200]}
        if extra:
            rec.update(extra)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if os.path.getsize(p) > 262144:   # 256KB 截半保后半（警示卡日志同款）
            with open(p, "r", encoding="utf-8") as f:
                lns = f.readlines()
            with open(p, "w", encoding="utf-8") as f:
                f.writelines(lns[len(lns) // 2:])
    except Exception:
        pass


def _trace_read(sid):
    """读该会话全部中断/退出痕迹（回放 exit 行源）。"""
    out = []
    try:
        from .. import app_state as _st
        p = os.path.join(_st.STATE_DIR, "harness_trace.jsonl")
        with open(p, "r", encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                if not isinstance(o, dict):
                    continue
                if o.get("sid") == sid and o.get("kind") in ("interrupted", "exit"):
                    out.append({"kind": o["kind"], "text": o.get("text") or "",
                                "ts": o.get("ts") or ""})
    except Exception:
        pass
    return out


def _rewind_mark(sid, drop_from_ms, until_ms):
    """回滚时记下这次被丢弃的时间区间（毫秒）：重建据此判痕迹归属——时刻落在任一被丢弃
    区间内的中断 / 退出痕迹与警示卡属于被回滚掉的回合。记在痕迹文件里、跟着痕迹走：
    每次回滚都换代另开日志，提示行只能带当次的起点，历代区间要从这里来。"""
    _trace_append(sid, "rewind", "", extra={"from": int(drop_from_ms or 0),
                                            "until": int(until_ms or 0)})


def _rewind_marks(sid):
    """该会话历次回滚记下的被丢弃区间 [(起点毫秒, 回滚时刻毫秒)]；读不出或不成区间的跳过。"""
    out = []
    try:
        from .. import app_state as _st
        p = os.path.join(_st.STATE_DIR, "harness_trace.jsonl")
        with open(p, "r", encoding="utf-8") as f:
            for ln in f:
                if '"rewind"' not in ln:
                    continue
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                if not isinstance(o, dict) or o.get("sid") != sid or o.get("kind") != "rewind":
                    continue
                a, b = int(o.get("from") or 0), int(o.get("until") or 0)
                if a and b >= a:
                    out.append((a, b))
    except Exception:
        pass
    return out


def _sysnote_of(t, ts):
    """机器注入 → sysnote 弱化行（不渲染用户气泡）。返回 None=不是机器注入。

    task-notification / system-reminder：完整开闭标签对才判（宽容半个标签会误伤
    真人粘贴的同名文本）；附件在场不判（真人粘贴带图不误伤——调用方守卫）。

    Agent Teams 的团队通知（TEAM_NOTE_PREFIX 开头：负责人空闲时成员的完成 / 汇报，
    经 stdin 注入、和普通消息一样落进转写）也算，否则会话冷开后每条通知变成一句
    「用户说的」。叫醒回合的两种行（team-note、task-notification）重建时各开一个
    带来源的回合，与实时一样（用户拍板「独立回合，带来源头」）；其余系统提示行
    实时不产行，重建也不产。/transcript 旧路径画一行弱化提示
    （relay.renderSysNote，前缀「团队通知」）。"""
    s = (t or "").strip()
    if s.startswith(TEAM_NOTE_PREFIX):
        return {"role": "sysnote", "kind": "team-note", "text": s[:8000], "ts": ts or ""}
    if s.startswith("<task-notification") and s.endswith("</task-notification>"):
        return {"role": "sysnote", "kind": "task-notification", "text": s[:8000],
                "ts": ts or ""}
    if s.startswith("<system-reminder") and s.endswith("</system-reminder>"):
        return {"role": "sysnote", "kind": "system-reminder", "text": s[:8000],
                "ts": ts or ""}
    return None


def _continued_renew(text, ts):
    """上下文压缩后客户端注入的续接总结 → 一行 renew 分割线。返回 None=不是续接总结。

    转写里它照用户消息回放，会在那个还没跑完的回合中间多出一个只有气泡的空回合；摘要已经并入
    模型记忆，画面上只留分割线、不出原文。消息内容是字符串与是列表的两个分支都走这里。"""
    if not _CONT_RE.match((text or "").strip()):
        return None
    return {"role": "renew",
            "text": "会话自动续命（上下文摘要已并入模型记忆）",
            "ts": ts or ""}


def transcript_for(s):
    """sid → 气泡行数组。claude 侧 session_id 的 jsonl 全量解析：
    user(typed 文本/图片/文件附件) / assistant(文本/工具调用) / tool_result 摘要。
    返回 None 表示转写不存在（新会话还没聊，气泡本来就空）。
    会话被续命换过 session_id 时按 lineage 串接历代 jsonl——回放永远完整
    （用户铁律：重开可以，历史回放不能丢）。"""
    global _SKIP_RE
    import re as _re   # 无条件导入：若只在 _SKIP_RE is None 分支里 import，
    # 进程预热后再遇跨会话消息行会 UnboundLocalError，/api/harness/transcript
    # 直接 500（前端对话流空白，历史看着"全没了"）
    if _SKIP_RE is None:
        _SKIP_RE = _re.compile(r"^(<local-command-caveat|<local-command-stdout|<command-name|<command-message|<command-args|<bash-|Another Claude session sent a message|<cross-session-message)")
    # 血统链：历代 session_id 的 jsonl 依序解析（旧→新，当前在尾）。
    # call_by_id 跨代共用：新代开头的 tool_result 仍能挂回旧代行。某代文件
    # 没了（被清理）静默跳过，不丢后代。去重保序防重复解析同一文件。
    ids = [x for x in (list(getattr(s, "lineage", None) or []) + [s.session_id]) if x]
    seen = set()
    ordered = [x for x in ids if not (x in seen or seen.add(x))]
    import glob as _glob
    proj = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    _last_u = None   # 最近发出的 user 行 (files, imgs)——孪生回显判据用

    def _parse_one(path, lines, call_by_id):
        """解析一个 session 的 jsonl，行追加进 lines。返回是否读到文件。"""
        nonlocal _last_u
        # CLI 会同时写流式事件和最终事件——UUID+时间戳相同但 JSON 序列化略异，
        # 两条都落盘，忠实渲染就是消息×2：按 UUID 去重只留首条。
        # （跨代共用：lineage 串接多代 jsonl 时同一 call_by_id 键也可能重复）
        _seen_uuids = set()
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    if '"type":"user"' not in raw and '"type":"assistant"' not in raw:
                        continue
                    try:
                        o = json.loads(raw)
                    except Exception:
                        continue
                    # UUID 去重（CLI 双写防线）——同 UUID 第二条直接跳过
                    _uuid = o.get("uuid")
                    if _uuid:
                        if _uuid in _seen_uuids:
                            continue
                        _seen_uuids.add(_uuid)
                    typ = o.get("type")
                    if o.get("isSynthetic") or o.get("parent_tool_use_id"):
                        continue
                    # /compact 压缩摘要行（isCompactSummary=true）不进用户气泡
                    # （用户实锤「不应该在我的消息气泡里」）：折叠成 renew 分割线，
                    # 摘要已并入模型上下文（续命记忆），UI 只留一行标记不渲染原文。
                    if o.get("isCompactSummary"):
                        lines.append({"role": "renew",
                                      "text": COMPACT_MARK_TEXT,
                                      "ts": o.get("timestamp") or ""})
                        continue
                    msg = o.get("message") or {}
                    content = msg.get("content")
                    if typ == "user":
                        if isinstance(content, str):
                            t = content
                            # CLI 注入的 meta 图片标注行（Read 回图的
                            # "[Image: original …]" 纯标注串）不是真人输入：裸落
                            # user 行既渲染成幽灵用户气泡，又被前端 _hgHistWinStart
                            # 当「最后一个 user 行」做窗口对齐，回扫起点切进回合
                            # 中间=回合头与体被拦腰分割（用户实锤「这是怎么回事
                            # 怎么出来的」+「把我的工作都分割开了」）。只精确打击
                            # 纯标注串——isMeta 里还混着 peer 回传行（Another
                            # Claude session），全量拦会杀死协作回传线。live 侧
                            # 同口径挡。
                            if o.get("isMeta") and _IMG_META_RE.fullmatch(t.strip()):
                                continue
                            # isMeta 纯文本注入行（Skill 文档等机器给模型的上下文）
                            # 不进用户气泡（用户实锤「这个明显不是我的消息」）——
                            # 弱化成 sysnote 一行（与 live renderSysNote 同口径）；
                            # peer 回传（Another 前缀）不受影响。Agent Teams 的团队
                            # 通知也排除在外：它该由下面的 _sysnote_of 认成 team-note，
                            # 不能因为 CLI 给 stdin 注入行标了 isMeta 就在这里被接走
                            # （接走后同样不画用户气泡，只是种类不对、与 live 侧不同口径）
                            if o.get("isMeta") and t.strip() \
                                    and not t.lstrip().startswith("Another Claude session") \
                                    and not t.strip().startswith(TEAM_NOTE_PREFIX):
                                lines.append({"role": "sysnote", "kind": "skill-doc",
                                              "text": ("已注入机器上下文：" + _re.sub(r"\s+", " ", t).strip()[:60]
                                                       + "…（供模型参考，非用户消息）"),
                                              "ts": o.get("timestamp") or ""})
                                continue
                            # 跨会话消息不能被 _SKIP_RE 静默吞掉：解析出发件人
                            # 与正文，产 peer 行让前端定格转交线
                            # 第二形态：busy 期回传被 CLI 排队后内嵌注入下一轮用户
                            # 消息（system-reminder 包装、origin=human），startswith
                            # 口径识别不到，必须剥出——否则历史重建把它渲染成带原始
                            # XML 的普通用户气泡，等待线永不定格。
                            _m_pos = t.find("Another Claude session sent a message")
                            if _m_pos >= 0 and "<cross-session-message" in t:
                                _seg = t[_m_pos:]
                                # from= 口径：SubagentHandback 帧是
                                # <agent-message from="agentId">（无
                                # from-name=），只提取 from-name 会落「其他会话」
                                # → 转交线按名配对 miss 永不定格（用户实锤
                                # 「等待回传一直没修复好」）
                                nm = _re.search(r'from-name="([^"]*)"', _seg) \
                                    or _re.search(r'\bfrom="([^"]*)"', _seg)
                                body = _re.search(
                                    r"<cross-session-message[^>]*>(.*)</cross-session-message>",
                                    _seg, _re.S)
                                lines.append({"role": "peer",
                                              "name": (nm.group(1) if nm else "其他会话"),
                                              "text": ((body.group(1) if body else _seg).strip())[:8000],
                                              "ts": o.get("timestamp") or ""})
                                # 内嵌形态：同一条 user 行还含用户真实输入——剔除整个
                                # system-reminder 注入块，剩余文本照常出 user 气泡
                                # （独立形态整行即回传，continue）
                                if _m_pos == 0 and t.strip().startswith("Another Claude session"):
                                    continue
                                t = _re.sub(r"<system-reminder>.*?</system-reminder>",
                                            "", t, flags=_re.S).strip()
                                if not t:
                                    continue
                            # agent-message 通知形态回传也要入回放——只实时流
                            # 识别的话，载入后对应转交线成假等待残留（秒表狂走）。
                            # 有完整开闭标签才判（与实时口径一致），产 peer 行走
                            # 前端既有按名配对定格
                            _am = _re.search(r"<agent-message[^>]*>[\s\S]*?</agent-message>", t)
                            if _am and "[Subagent hand-back]" in t:
                                # 自家子代理的交付信封不产 peer 行：无条件产会把
                                # 交付通知渲染成「协作回传」气泡行
                                continue
                            if _am:
                                # 同上方 cross-session 分支：补 from= 口径（handback 帧形态）
                                _anm = _re.search(r'from-name="([^"]*)"', t) \
                                    or _re.search(r'\bfrom="([^"]*)"', t) \
                                    or _re.search(r"\bname=\"([^\"]*)\"", t)
                                lines.append({"role": "peer",
                                              "name": (_anm.group(1) if _anm else "协作代理"),
                                              "text": _am.group(0).strip()[:8000],
                                              "ts": o.get("timestamp") or ""})
                                continue
                            # harness 通道从 stdin 注入，promptSource 是 "sdk"（不是 typed）；
                            # 排除标准是"非用户输入"（工具注入 default）——命令噪音由 _SKIP_RE 挡
                            # 超窗续命的 [系统] 历史注入不进气泡流（用户定调
                            # "后台化，别让我看到"）：折叠成一行 renew 分割线，
                            # 记忆在新会话上下文里完整保留（注入真实发生），
                            # 只是 UI 不渲染原文。
                            if t.lstrip().startswith(RENEW_NOTE_PREFIX):
                                rounds = sum(1 for _ln in t.splitlines()
                                             if _ln.startswith(("用户：", "助手：")))
                                lines.append({"role": "renew",
                                              "text": renew_turn_text(rounds),
                                              "ts": o.get("timestamp") or ""})
                                continue
                              # 续发消息行按唯一句式前缀跳过不出——旧审计卡由
                              # harness_audit_log 回放（文本与续发消息同一字符串，
                              # 出两份就是双卡）。判定用 _AUDIT_MSG_PREFIX 而非宽
                              # "[审计]"：用户手打以 [审计] 开头的普通消息必须照常
                              # 出 user 行回放。审计机制已退役，这里只为旧会话的
                              # 转写回放服务
                            if t.lstrip().startswith(_AUDIT_MSG_PREFIX):
                                continue
                            # 机器注入弱化行（独立成对才判）——历史重建不把它
                            # 渲染成完整用户气泡+切割回合（live 侧 handleEvent
                            # 同口径 renderSysNote）；续接总结折成分割线，其余
                            # 折成系统提示行
                            _sn = _continued_renew(t, o.get("timestamp")) or \
                                _sysnote_of(t, o.get("timestamp"))
                            if _sn:
                                lines.append(_sn)
                                continue
                            ps_ok = (o.get("promptSource") in (None, "typed", "sdk")) or \
                                (o.get("origin") or {}).get("kind") == "human"
                            if t and ps_ok and not _SKIP_RE.match(t.strip()):
                                lines.append({"role": "user", "text": t[:8000],
                                              "ts": o.get("timestamp") or ""})
                        elif isinstance(content, list):
                            # isMeta 纯文本注入行在 list 分支同样拦截——skill
                            # 文档的真实证据行是 list 单 text 块形态，str 门命中
                            # 0 条。剥 [Image: source:] 回显后判空（Image-only
                            # 行静默丢弃）；噪音续跑标记静默丢；其余弱化
                            # sysnote（与 live renderSysNote 同口径）
                            if o.get("isMeta") and content and all(
                                    isinstance(b, dict) and b.get("type") == "text"
                                    for b in content):
                                _ltexts = [b.get("text") or "" for b in content
                                           if isinstance(b, dict) and b.get("type") == "text"]
                                _lt = chr(10).join(_ltexts).strip()
                                _lt2 = _IMG_ECHO_RE.sub("", _lt).strip()
                                if not _lt2:
                                    continue   # Image-only 回显：整行丢弃（同 str 分支语义）
                                if not _lt2.startswith("Another Claude session") \
                                        and not _lt2.startswith(TEAM_NOTE_PREFIX) and not _re.match(
                                        r"^\[Request interrupted|^\[Request cancelled by user|^Continue from where you left off",
                                        _lt2):
                                    lines.append({"role": "sysnote", "kind": "skill-doc",
                                                  "text": ("已注入机器上下文："
                                                           + _re.sub(r"\s+", " ", _lt2)[:60]
                                                           + "（供模型参考，非用户消息）"),
                                                  "ts": o.get("timestamp") or ""})
                                    continue
                            # list 内容的 text 块里的 agent-message 回传同样
                            # 入回放（str 分支同款口径）
                            _am_skip = None
                            for _tb in content:
                                if not (isinstance(_tb, dict)
                                        and _tb.get("type") == "text"):
                                    continue
                                _tx = _tb.get("text") or ""
                                _am = _re.search(r"<agent-message[^>]*>[\s\S]*?</agent-message>", _tx)
                                if _am:
                                    _anm = _re.search(r'from-name="([^"]*)"', _tx) \
                                        or _re.search(r'\bfrom="([^"]*)"', _tx) \
                                        or _re.search(r"\bname=\"([^\"]*)\"", _tx)   # from=（handback 帧）
                                    lines.append({"role": "peer",
                                                  "name": (_anm.group(1) if _anm else "协作代理"),
                                                  "text": _am.group(0).strip()[:8000],
                                                  "ts": o.get("timestamp") or ""})
                                    _am_skip = id(_tb)
                                    break
                            trs = [b for b in content
                                   if isinstance(b, dict) and b.get("type") == "tool_result"]
                            if trs:
                                # 执行结果挂回对应 tool_use 行（前端详情弹层用）
                                for b in trs:
                                    line = call_by_id.get(b.get("tool_use_id"))
                                    # 同 tool_use_id 重试（先报错后成功）：成功
                                    # 结果覆盖报错结果——agentId 在成功结果里，
                                    # 保先到的错会把回放 id 一起丢掉
                                    if line is None:
                                        continue
                                    if (line.get("result") is not None
                                            and not (line.get("err") and not b.get("is_error"))):
                                        continue
                                    rc = b.get("content")
                                    if isinstance(rc, list):
                                        rc = chr(10).join(x.get("text", "") for x in rc
                                                   if isinstance(x, dict) and x.get("type") == "text")
                                    line["result"] = (rc or "")[:8000]
                                    # SendMessage 发送失败回执 is_error=false、
                                    # content={"success": false,...}：回放侧 err
                                    # 与 live deriveStatus 同口径探测，避免 live
                                    # 红「出错」/回放绿「完成」
                                    if b.get("is_error") or _re.match(
                                            r'^\s*\{\s*"success"\s*:\s*false', str(rc or "")):
                                        line["err"] = True
                                    else:
                                        line.pop("err", None)
                                continue
                            texts, imgs, files = [], 0, []
                            for b in content:
                                if not isinstance(b, dict):
                                    continue
                                # agent-message 块已产 peer 行，不进 user 气泡
                                if _am_skip is not None and id(b) == _am_skip:
                                    continue
                                if b.get("type") == "text" and b.get("text"):
                                    texts.append(b["text"])
                                elif b.get("type") == "image":
                                    imgs += 1
                            t = " ".join(texts)
                            m_att = _extract_att(t)
                            if m_att:
                                files = m_att
                                t = _strip_att(t)
                            # 贴图占位回显：CLI 对每次贴图落两条 user 行（base64
                            # 块+上传附件渲染真图缩略 + "[Image: source: …]" 纯
                            # 回显行）。回显标记一律剥掉、路径绝不并入 files
                            # （上传副本的 chips 恒可点开预览，Temp 路径并进只会
                            # 出死链）；剥完空壳（无文字无他附件）整行丢弃——
                            # 消息列内永远不出现图片链接行
                            _ims = _IMG_ECHO_RE.findall(t)
                            if _ims:
                                t = _IMG_ECHO_RE.sub("", t).strip()
                                if not t and not m_att:
                                    continue
                            # 中断/续跑机器标记行整行丢弃
                            if _NOISE_RE.match((t or "").strip()):
                                continue
                            _rn = _continued_renew(t, o.get("timestamp"))
                            if _rn:
                                lines.append(_rn)
                                continue
                            # 机器注入弱化行（纯文本+完整标签对才判；
                            # 带附件=真人粘贴，不误伤）
                            if not imgs and not files:
                                _sn = _sysnote_of(t or "", o.get("timestamp"))
                                if _sn:
                                    lines.append(_sn)
                                    continue
                            if (t or imgs or files) and not _SKIP_RE.match((t or "").strip()):
                                # 发送侧孪生回显——base64 行紧随的
                                # marker-only 行（无文字无图、files 是上一条的
                                # 子集）是同一附件的重复回显，整条丢弃（用户
                                # 定调「不要给我渲染出来」）；纯文件附件无
                                # base64 孪生，不满足 images>0 判据不会误伤
                                if (not t and not imgs and files and _last_u
                                        and _last_u[1] > 0
                                        and set(files) <= set(_last_u[0] or [])):
                                    continue
                                # images 的契约是路径数组（live user_echo 发
                                # list(image_paths)，前端 hist.js 用
                                # (l.files||[]).concat(l.images||[])），这里只有
                                # 计数——把 int 当 images 传下去，前端判成非数组、
                                # 历史重建时该字段被静默丢弃，所以传 imageN=计数、
                                # images 留空数组。转写里没有图片本地路径（CLI 落
                                # 的是 base64 块与 Temp 回显），重启后照片缩略图
                                # 不可恢复。
                                lines.append({"role": "user", "text": t[:8000],
                                              "images": [], "imageN": imgs,
                                              "files": files,
                                              "ts": o.get("timestamp") or ""})
                                _last_u = (files, imgs)
                    elif typ == "assistant" and isinstance(content, list):
                        texts, tools, thinks = [], [], []
                        for b in content:
                            if not isinstance(b, dict):
                                continue
                            if b.get("type") == "text" and b.get("text"):
                                texts.append(b["text"])
                            elif b.get("type") == "thinking" and b.get("thinking"):
                                thinks.append(b["thinking"])
                            elif b.get("type") == "tool_use":
                                tools.append({"id": b.get("id", ""), "name": b.get("name", ""),
                                              "summary": _tool_summary(b.get("name", ""), b.get("input")),
                                              "input": b.get("input") or {},
                                              # 行级 ts：前端历史重建给转交等待线提供
                                              # 真实起点，缺字段会回退 Date.now、定格
                                              # 「用时」恒 0s
                                              "ts": o.get("timestamp") or ""})
                        # 思考先出：一轮里 thinking 在工具调用之前，重建后「思考抽屉」才在
                        # 「执行抽屉」上方（与流式渲染同序）
                        if thinks:
                            # thinking/assistant 行带 ts：只读模式轮时长与思考段
                            # 时长由行 ts 计算，缺了则「已工作 N 个步骤」恒 0、
                            # 思考段给不出精确时长
                            lines.append({"role": "thinking", "text": "\n".join(thinks)[:8000],
                                          "ts": o.get("timestamp") or ""})
                        # 空白/纯换行的 text 块要丢掉：模型每轮都会吐一个 "\n\n" 占位，
                        # 落盘后仍是真值 → 重建时每条渲染成一个空白 AI 气泡（历史会话
                        # 满屏空白圆角条的根因），还把真正的思考/工具行挤出可视区。
                        t = "\n".join(texts).strip()
                        # 中断回显（用户定调「中断的消息不要显示」）：
                        # "No response requested." 是 CLI 协议噪音非模型输出，
                        # 从文本里剥除；同轮若还有思考/工具（中断前的工作）保留
                        t = t.replace("No response requested.", "").strip()
                        if t:
                            # model 供前端历史重建气泡的模型徽章，不落则旧会话
                            # 气泡只剩头像字母没模型名
                            lines.append({"role": "assistant", "text": t[:8000],
                                          "ts": o.get("timestamp") or "",
                                          "model": (o.get("message") or {}).get("model") or ""})
                        for tl in tools:
                            row = {"role": "tool", "text": tl["name"], "summary": tl["summary"],
                                   "input": tl["input"], "result": None,
                                   "tid": tl["id"] or "",
                                   "ts": tl.get("ts") or ""}
                            if tl["id"]:
                                call_by_id[tl["id"]] = row
                            lines.append(row)
        except OSError:
            return False
        return True

    lines = []
    call_by_id = {}           # tool_use_id -> 行 dict（把 tool_result 挂回调用行）
    found_any = False
    main_dir = None           # 主会话 jsonl 所在项目目录（子代理转写定位用，与回放接口同源）
    for csid in ordered:
        for cand in _glob.glob(os.path.join(proj, "*", csid + ".jsonl")):
            if main_dir is None:
                main_dir = os.path.dirname(cand)
            if _parse_one(cand, lines, call_by_id):
                found_any = True
            break
    if not found_any:
        return None
    # 审计警示卡（audit log）按 ts 并入回放：warn/降级/中断档的卡不在 jsonl
    # 里、只在落盘日志，不并入则刷新即失。卡落在本会话 sid 维度（跨血统链
    # 全量），按时间戳稳定排序插回各回合 result 之后。中断/退出帧同路并入——
    # 进程被杀在 jsonl 不留行，空打断回合回放后整段消失（用户实锤「关闭重开后
    # 什么都不显示，至少体现之前中断过」）；exit 行从持久化 trace 文件补
    # （与 live renderExit 同形态同文案），走下方同一 ts 稳定排序插位
    try:
        _xrows = []
        for _tr in _trace_read(s.sid):
            _xrows.append({"role": "exit",
                           "text": (INTERRUPTED_TEXT if _tr["kind"] == "interrupted"
                                    else (_tr["text"] or "会话进程已结束")),
                           "ts": _tr["ts"]})
        if _xrows:
            from datetime import datetime as _dt, timezone as _tz

            def _tk2(ln):
                try:
                    return _dt.fromisoformat(
                        str(ln.get("ts") or "").replace("Z", "+00:00"))
                except Exception:
                    return _dt.min.replace(tzinfo=_tz.utc)
            try:
                for ln in lines:
                    ln["_k"] = _tk2(ln)
                for x in _xrows:
                    x["_k"] = _tk2(x)
                lines = lines + _xrows
                lines.sort(key=lambda x: x["_k"])
            finally:
                # 清理入 finally：sort 抛异常时 _k 不得残留——datetime 不可
                # jsonify，残一行炸整个 /transcript
                for ln in lines:
                    ln.pop("_k", None)
    except Exception:
        pass
    try:
        arows = _notice_log_read(s.sid)
        if arows:
            from datetime import datetime as _dt, timezone as _tz

            def _tk(ln):
                try:
                    return _dt.fromisoformat(
                        str(ln.get("ts") or "").replace("Z", "+00:00"))
                except Exception:
                    return _dt.min.replace(tzinfo=_tz.utc)
            for ln in lines:
                ln["_k"] = _tk(ln)
            for a in arows:
                a["_k"] = _tk(a)
            lines = lines + arows
            lines.sort(key=lambda x: x["_k"])   # 稳定排序：同刻保持原相对序
            for ln in lines:
                ln.pop("_k", None)
    except Exception:
        pass
    # agentId 兜底——Task/Agent
    # 行结果缺 id（报错重试/空结果/超长截断）时，从 subagents/*.meta.json
    # 反查：文件名即 agentId，toolUseId 精确对齐（tid），desc+agentType 兜
    # 底。回放窗格/目录/agentline 回绑全靠这个 id——缺它=「无 agentId 无法
    # 回放」。meta 目录直扫（每会话个位数文件，无缓存避免运行中新增漏查）
    try:
        _aid_re = re.compile(r"(?<![a-zA-Z])agentId[:\"'\s]+[0-9A-Za-z_-]{8,64}", re.I)
        _aidm = {}
        if main_dir:
            for csid in ordered:
                _sd = os.path.join(main_dir, csid, "subagents")
                if not os.path.isdir(_sd):
                    continue
                for fn in os.listdir(_sd):
                    if not (fn.startswith("agent-") and fn.endswith(".meta.json")):
                        continue
                    try:
                        with open(os.path.join(_sd, fn), "r", encoding="utf-8",
                                  errors="replace") as _mf:
                            _mj = json.load(_mf)
                    except Exception:
                        continue
                    _aid = fn[len("agent-"):-len(".meta.json")]
                    if _mj.get("toolUseId"):
                        _aidm[("t", _mj["toolUseId"])] = _aid
                    _aidm.setdefault(("d", str(_mj.get("agentType") or ""),
                                      str(_mj.get("description") or "")), _aid)
        for ln in lines:
            if (not _aidm or ln.get("role") != "tool"
                    or ln.get("text") not in ("Task", "Agent")):
                continue
            if _aid_re.search(str(ln.get("result") or "")):
                continue
            _inp = ln.get("input") or {}
            _aid = (_aidm.get(("t", ln.get("tid")))
                    or _aidm.get(("d", str(_inp.get("subagent_type")
                                            or _inp.get("agent_type") or ""),
                                  str(_inp.get("description") or ""))))
            if _aid:
                _rc = str(ln.get("result") or "")
                if len(_rc) < 7000:
                    ln["result"] = (_rc + "\nagentId: " + _aid).strip()
                else:   # 超长结果——id 前置，绝不因截断再丢
                    ln["result"] = ("agentId: " + _aid + "\n" + _rc)[:8000]
    except Exception:
        pass
    # 子代理会话主 flow 化——Agent/Task 派发行后注入子代理过程段行
    # （sub_open + sub_text/sub_think/sub_tool/sub_result/sub_note 序列，前端
    # 聚段渲染）。数据源与子投影取页同源（_subagent_rows_for 双源），容量护栏
    # 见 _inject_subagent_blocks 头注释。异常吞掉——注入失败退化为原有形态
    # （Agent 卡+result），绝不影响主链回放。
    try:
        lines = _inject_subagent_blocks(lines, ordered, main_dir)
    except Exception:
        pass
    return lines


def _store_lines(s, leadless=False):
    """基座会话在库里的对话 → 回放行（含迁移带进来的那一段）。工具行的摘要与压缩分割线的文案
    在这里补齐，与旧转写回放给前端的同一个样子。leadless：迁过而且丢了轮次、被丢的那一段这次
    还从旧转写回放——库里导入首条用户消息开头那段说明（摘要 +「更早的 N 轮对话没有带过来」）在
    界面上就是重复的，剥掉只留用户原话；一轮都放不下时那一条整条都是说明，剥完就不出这一行
    （被丢的轮次照旧从旧转写回放）。"""
    from . import zcode_store
    out, first = [], True
    for r in zcode_store.transcript_rows(s.sid, s.session_id, include_imported=True, mark_imported=True):
        r = dict(r)
        imported = r.pop("_imported", False)
        if imported and first and r.get("role") == "user":
            first = False
            if leadless:
                from .zcode_migrate import strip_lead
                r["text"] = strip_lead(r.get("text"), getattr(s, "migrated_dropped", 0))
                if not str(r["text"] or "").strip():
                    continue        # 一轮都放不下时库里只有这一条说明：剥完没有用户原话，不出一条空行
        if r.get("role") == "tool":
            r["summary"] = r.get("summary") or _tool_summary(r.get("text"), r.get("input"))
        elif r.get("role") == "renew" and not r.get("text"):
            r["text"] = COMPACT_MARK_TEXT
            r.pop("kind", None)
        out.append(r)
    return out


def _row_ms(ln):
    """回放行的时刻（epoch 毫秒）；读不出来是 None。"""
    from datetime import datetime as _dt, timezone as _tz
    try:
        d = _dt.fromisoformat(str(ln.get("ts") or "").replace("Z", "+00:00"))
    except Exception:
        return None
    return int((d if d.tzinfo is not None else d.replace(tzinfo=_tz.utc)).timestamp() * 1000)


def _merge_keys(rows):
    """两段回放行并成一排时各行的排序键。读不出时刻的行（系统提示、进程结束这类辅助行）沿用
    相邻那一行的：先看前一行，开头之前没有前一行就看后一行——它们在原列表里夹在谁旁边，并完
    还夹在谁旁边；都取最小值的话会齐刷刷跑到最前头。全都没有时刻的保持原序。"""
    from datetime import datetime as _dt, timezone as _tz
    ks = [_row_ms(x) for x in rows]
    out, last = [], None
    for v in ks:
        if v is not None:
            last = v
        out.append(last)
    nxt = None
    for i in range(len(out) - 1, -1, -1):
        if ks[i] is not None:
            nxt = ks[i]
        elif out[i] is None:
            out[i] = nxt
    floor = 0
    return [(v if v is not None else floor) for v in out]


def _merge_by_ts(old, new):
    """两段回放行按时间并成一段（同刻保持先后，旧的在前）。"""
    try:
        rows = list(old) + list(new)
        keys = _merge_keys(rows)
        return [rows[i] for i in sorted(range(len(rows)), key=lambda i: (keys[i], i))]
    except Exception:
        return list(old) + list(new)


def _dropped_lines(old, cut_ms):
    """旧转写回放里早于 cut_ms 的那些行——迁移时按名额丢掉的那一段。读不出时刻的行跟着它前一个
    有时刻的行走；开头之前还没有见过有时刻的行的，算在最早那一段里。"""
    out, cur = [], 0
    for ln in old or ():
        ms = _row_ms(ln)
        if ms is not None:
            cur = ms
        if cur < cut_ms:
            out.append(ln)
    return out


def _has_claude_lineage(s):
    """血统链上有换基座之前建的旧会话号（旧转写里可能有它的历史）。"""
    from .zcode_store import CLAUDE
    return any(engine_of(x) == CLAUDE for x in (getattr(s, "lineage", None) or []))


def transcript_lines(s):
    """一条会话的对话行——回放的唯一入口（换代重建与 /transcript 都走这里）。按会话归哪个基座管
    分两路（用户令「迁移后回放 / 历史走 ZCode 库而不是旧 jsonl；旧 jsonl 只读不写」）：
      · 旧会话、以及还没有基座会话号的（刚建、没起过进程）：只有旧转写那一段（transcript_for，
        只读）——后者两头都没有东西，走原路径结果不变；
      · 迁过历史的基座会话：读会话库——迁移带进去的那一段也在库里，不再读旧转写；迁的时候按名额
        丢过轮次的除外：被丢的那一段库里没有，早于保留段开头的旧转写行照旧回放，再与库里的行按
        时间并起来（用户铁律「历史回放不能丢」），库里首条导入消息开头那段说明随之剥掉；
      · 没迁过、而血统链上有旧会话号的基座会话（历史还没带过去、却已经在基座里聊过的）：迁移前
        那一段仍从旧转写回放，再与库里的新消息按时间并起来。
    返回 None 表示两边都还没有一行（新会话还没聊）。"""
    sid = getattr(s, "session_id", None)
    if not sid or (getattr(s, "engine", None) or engine_of(sid)) != ZCODE:
        return transcript_for(s)
    early = []
    if getattr(s, "migrated_at", 0) and getattr(s, "migrated_dropped", 0) and getattr(s, "migrated_cut", 0):
        old = transcript_for(s)
        early = _dropped_lines(old, int(s.migrated_cut)) if old else []
    store = _store_lines(s, leadless=bool(early))
    if not getattr(s, "migrated_at", 0) and _has_claude_lineage(s):
        old = transcript_for(s)
        if old:
            return _merge_by_ts(old, store) if store else old
    return _merge_by_ts(early, store) if early else store

def _extract_att(t):
    """从 user 文本里剥出 [附件，可用 Read 工具读取] 后的路径列表（发送格式回读）。"""
    if not t or "[附件" not in t:
        return None
    idx = t.find("[附件")
    tail = t[idx:]
    paths = [l.strip() for l in tail.splitlines()[1:] if l.strip() and (":" in l or l.startswith("\\\\"))]
    return paths or None

def _strip_att(t):
    idx = t.find("[附件")
    return (t[:idx] if idx >= 0 else t).strip()

def _tool_summary(name, input):
    i = input or {}
    try:
        if name in ("Read", "Write", "Edit"):
            return i.get("file_path", "")
        if name in ("Bash", "PowerShell"):
            return i.get("command", i.get("cmd", ""))
        if name in ("Grep", "Glob"):
            return i.get("pattern", "")
        if name.startswith("mcp__"):
            for k, v in i.items():
                if isinstance(v, str) and v:
                    return "%s=%s" % (k, v[:60])
        if isinstance(i.get("cmd"), str):
            return i["cmd"]
        return ""
    except Exception:
        return ""

# 子代理回放工具行的写盘命令判定：前端 _HG_EXP_WRITE_RE 的完整 Python 复刻
# （四分支：写动词 / git 写子命令 / -delete / 重定向 / 解释器 -c|-e；re.I
# 对齐 JS /i）。两侧需同步维护；保守方向：宁可错杀（断组直挂），绝不把写
# 命令聚进「查阅」组
_SUBAGENT_CMD_WRITE_RE = re.compile(
    r"\b(sed\s+-i|tee|mv|cp|rm|mkdir|touch|chmod|del|erase|out-file|move-item"
    r"|copy-item|remove-item|set-content|add-content|clear-content|new-item"
    r"|rename-item)\b"
    r"|(^|[;&]\s*)git\s+(add|commit|rm|mv|checkout|switch|restore|reset|clean"
    r"|revert|cherry-pick|merge|rebase)\b"
    r"|\s-delete\b"
    r"|(^|\s|;|&|\|)\s*(?:&?>|2?>|>{1,2})\s*\S"
    r"|\b(python|py|node|perl|ruby|awk)\s+(-c|-e)\b",
    re.I)


def _subagent_rows_from_jsonl(path):
    """（内部共用）解析子代理转写 jsonl → 回放 rows。返回 None=文件不可读
    （miss，调用方继续试兜底源）；list=解析结果（可为空——文件存在但无有效
    行，如实返回空让前端走「转写存在但无可回放内容」分支）。
    两个落盘源共用此解析：projects/<proj>/<agentId>.jsonl 与新版 CLI
    （2.1.267+ Agent 工具）的
    %LOCALAPPDATA%\\Temp\\claude\\<项目转码名>\\<主会话id>\\tasks\\<taskId>.output
    （行结构同构：assistant 行 message.content 含 text/tool_use/thinking 块且
    带 model 字段，user 行 tool_result 块同构；多出的 attachment/system 行被
    type 过滤跳过，thinking 块本就不提取——回放不需要）。
    容量护栏：「保头 150 + 滚动尾 50」——O(1) 内存全量扫描，无硬帽：尾部恒为
    真实最后 50 行（最终交付报告不会丢），省略数精确。"""
    rows = []
    from collections import deque
    _tail = deque(maxlen=50)
    _total = 0

    def _push(row):
        """rows 满 200 后新行溢出进滚动尾窗（list.pop(200) 对 ≤201 长度是常数代价）。"""
        nonlocal _total
        _total += 1
        rows.append(row)
        if len(rows) > 200:
            _tail.append(rows.pop(200))

    def _txt(content):
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "\n".join(b.get("text", "") for b in content
                             if isinstance(b, dict) and b.get("type") == "text")
        return ""

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                raw = raw.strip()
                # 全量扫描无硬帽——rows 满 200 后新行溢出进 _tail 滚动窗
                # （见 _push），尾部恒为真实最后 50 行
                if not raw:
                    continue
                try:
                    o = json.loads(raw)
                except Exception:
                    continue
                # 进程死亡可致转写脏行（裸 bool 行——json.loads 合法但非
                # dict），o.get 即 AttributeError 且路由层无兜底=整接口 500：
                # 非 dict 跳过。
                if not isinstance(o, dict):
                    continue
                typ = o.get("type")
                # CLI 落盘的顶层 result 行=子代理会话终态（最终报告）：丢弃它
                # 回放就无终态信号、前端档案失去权威判死源（SSE 事件一丢即
                # 孤儿）。透出为 k:'final'（保尾 50 恒在尾部），前端轮询据此收口
                if typ == "result":
                    _push({"k": "final",
                           "text": (o.get("result") or "")[:8000],
                           "err": bool(o.get("is_error")),
                           "ts": o.get("timestamp") or ""})
                    continue
                if typ not in ("assistant", "user"):
                    continue
                m = o.get("message") or {}
                content = m.get("content")
                blocks = content if isinstance(content, list) else []
                if typ == "assistant":
                    model = m.get("model") or ""
                    # 行级 ts：窗格时间线用首末行 ts 算「已工作」总时长、邻行
                    # ts 差算思考段「持续了 N 秒」
                    _ts = o.get("timestamp") or ""
                    for b in blocks:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "text" and (b.get("text") or "").strip():
                            _push({"k": "text", "text": b["text"][:2000],
                                   "model": model, "ts": _ts})
                        elif b.get("type") == "thinking" and (b.get("thinking") or "").strip():
                            # thinking 入 rows：子代理段要「有思考」（用户原话），
                            # 回放窗格同渲染（hg-sub-think 折叠行）
                            _push({"k": "think", "text": b["thinking"][:2000],
                                   "model": model, "ts": _ts})
                        elif b.get("type") == "tool_use":
                            inp = b.get("input") or {}
                            # handback 交付形态的子代理：最终报告不是 text 块而是
                            # SubagentHandback 工具的 input（CLI 转写里没有那段
                            # 正文），原样出 tool 行 hint 恒空=报告在回放/主流段
                            # 注入两路永不可见。报告行按 text 出（k='text'），取
                            # input 里最长的字符串字段（防 schema 漂移）；截 8000
                            # （tail 窗保证末行不丢）
                            if b.get("name") == "SubagentHandback":
                                _rep = ""
                                for _v in inp.values():
                                    if isinstance(_v, str) and len(_v) > len(_rep):
                                        _rep = _v
                                if _rep.strip():
                                    _push({"k": "text", "text": _rep[:8000],
                                           "model": model, "ts": _ts})
                                    continue
                            hint = (inp.get("command") or inp.get("file_path")
                                    or inp.get("path") or inp.get("pattern")
                                    or inp.get("query") or inp.get("description")
                                    or inp.get("subject") or inp.get("prompt")
                                    or inp.get("message") or "")
                            # Bash/PowerShell 的写盘标记按全量命令判定（写动词/
                            # 重定向常在尾部，hint 的 120 字截断会漏检→前端伪
                            # input 把写命令误聚进查阅组）。四分支见
                            # _SUBAGENT_CMD_WRITE_RE——保守方向：绝不把写命令
                            # 聚组，两端正则需同步维护
                            # tid 随行：回放重建后 live 结果可按 tuid 精确配对
                            # （运行中 force 回放重建不带 tuid，其后到达的
                            # tool_result 全部落 ↳ 孤儿行）
                            _row = {"k": "tool", "name": b.get("name") or "",
                                    "tid": b.get("id") or "",
                                    "hint": str(hint)[:120], "ts": _ts}
                            # Edit/Write 的输入体随行（old/new/content 各截
                            # 3000）——窗格回放据此画 diff/写入内容，否则只有
                            # 「成功」一行看不到改动
                            if b.get("name") in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                                _row["in"] = {
                                    _k: (_v[:3000] if isinstance(_v, str) else _v)
                                    for _k, _v in inp.items()
                                    if _k in ("file_path", "old_string", "new_string",
                                              "content", "edits", "new_source")}
                            if b.get("name") in ("Bash", "PowerShell"):
                                _cmd = str(inp.get("command")
                                           or inp.get("cmd") or "")
                                if _SUBAGENT_CMD_WRITE_RE.search(_cmd):
                                    _row["w"] = 1
                            _push(_row)
                else:
                    # 子代理侧 user 行（首次派发提示 / SendMessage 追加消息）——
                    # 入线程作来向消息（用户定调「有来有回」），与 think/tool/text
                    # 交替成完整对话流；tool_result 载体行的 _txt 为空自然跳过；
                    # CLI 协议噪音（system-reminder/command 包裹）不是人来向，同样跳过
                    _ut = _txt(content).strip()
                    if (_ut and not _ut.startswith("<")
                            and not _ut.startswith("[handback-send-enforce]")
                            and not (_SKIP_RE and _SKIP_RE.match(_ut))):
                        # CLI 强制投递指令（agent 报告写成了正文没调
                        # SubagentHandback 时注入）是机器噪音不是来向消息——
                        # 过滤（否则回放双轮+结论双份）
                        _push({"k": "user", "text": _ut[:1200],
                               "ts": o.get("timestamp") or ""})
                    for b in blocks:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            _push({"k": "result",
                                   "text": _txt(b.get("content"))[:200],
                                   "err": bool(b.get("is_error")),
                                   "ts": o.get("timestamp") or ""})
    except OSError:
        return None
    # 头 150 + 省略标注 + 真实尾 50——rows 恒持前 200，rows[150:]（50 行）
    # 与 _tail 拼接后取尾 50 = 真实最后 50 行；直接只拼 _tail 会丢
    # rows[150:200] 区间
    if _total > 200:
        rows = (rows[:150]
                + [{"k": "note", "text": "…中间已省略 %d 条（详情见完整转写）…" % (_total - 200)}]
                + (rows[150:] + list(_tail))[-50:])
    return rows

def _subagent_transcript_candidates(main_dir, csids, agent):
    """（内部共用）agentId → 子代理转写候选路径（按优先级序）。
    ① projects 主会话同目录 <agent>.jsonl（旧版 CLI）；② 新版 CLI（2.1.267+）
    tasks 目录 %LOCALAPPDATA%\\Temp\\claude\\<项目转码名>\\<主会话id>\\tasks\\
    <agent>.output——项目转码名即 main_dir 的 basename，lineage 全链逐会话试
    （task_id 全局唯一，多目录存在也不歧义）；③ projects/<主会话id>/subagents/
    agent-<agentId>.jsonl——SendMessage 续派会话的现行 CLI 落盘形态，该形态下
    tasks 目录不存在、projects 同名 jsonl 也不存在，只有 subagents 目录在，
    缺此源则前两源全 miss=历史/回放/实时思考全断。回放接口、transcript_for
    段注入与 subagent_tail 轮询共用本查找。"""
    out = []
    if main_dir:
        out.append(os.path.join(main_dir, agent + ".jsonl"))
    la = os.environ.get("LOCALAPPDATA")
    if la and main_dir:
        for csid in csids or []:
            out.append(os.path.join(la, "Temp", "claude",
                                    os.path.basename(main_dir), csid,
                                    "tasks", agent + ".output"))
    if main_dir:
        for csid in csids or []:
            out.append(os.path.join(main_dir, csid, "subagents",
                                    "agent-" + agent + ".jsonl"))
    return out

def _subagent_rows_for(main_dir, csids, agent):
    """（内部共用）候选路径依序解析（isfile 才读；读失败 None 时试下一候选），
    返回首个非空结果；None=所有候选均未命中。
    现行 CLI（Task 工具）会先落一个 0 字节的 Temp tasks <taskId>.output 占位、
    真实转写随后才写 projects/<主会话id>/subagents/agent-<id>.jsonl——占位
    文件解析出 [] 时必须继续试下一候选，全空才如实回空表（前端给中性文案，
    不进 noreplay 锁死集）。"""
    first_empty = None
    for p in _subagent_transcript_candidates(main_dir, csids, agent):
        if os.path.isfile(p):
            rows = _subagent_rows_from_jsonl(p)
            if rows is None:
                continue        # 读失败——试下一候选
            if rows:
                return rows
            if first_empty is None:
                first_empty = rows
    return first_empty

# transcript_for 注入全量过程行的段数上限——更早的段只出 stub 段头（点击段头
# 走回放窗格看全程）。3 = 每次切会话至多 3 次转写读+解析的性能护栏（数百 KB
# 级 JSONL 每段数十 ms；无子代理会话零开销）。
_SUBAGENT_BLK_FULL = 3

def _inject_subagent_blocks(lines, csids, main_dir):
    """transcript_for 尾段——Agent/Task 派发行后插入子代理过程行，
    前端聚成主 flow 里的子代理段（与实时路径同构）。行型：
    sub_open（段头数据：agent/type/desc/model/err[/stub]）/ sub_text /
    sub_think / sub_tool（result 就近挂回）/ sub_result（孤儿结果）/ sub_note。
    容量护栏：每段沿用回放「头150+尾50」窗口（_subagent_rows_from_jsonl）；
    仅最近 _SUBAGENT_BLK_FULL 个段拉全量，更早段 stub=True 只出段头。
    无转写（旧会话/未完成回合/已被清理/空转写）不出段——退化为原有形态
    （Agent 卡+result），不报错（老会话兼容铁律）。"""
    if not main_dir:
        return lines
    ag_rows = [i for i, ln in enumerate(lines)
               if isinstance(ln, dict) and ln.get("role") == "tool"
               and ln.get("text") in ("Task", "Agent")]
    # 不做「无 Agent 行即早退」——纯续派会话（重启后第一步就 SendMessage 续派，
    # 全程无 Task/Agent 工具行）也要走下面的 resumedAgentId 补段循环；循环
    # 自然空转，由末尾 `if not parsed` 兜底
    parsed = []
    for i in ag_rows:
        # 宽容形态：裸文本 `agentId: x` 与 JSON `"agentId":"x"` 都命中（只认
        # 一种形态会漏掉另一半=重开看不到 agent 历史）；(?<![a-zA-Z]) 防误吞
        # resumedAgentId 尾段（那是续派循环的职责）
        m = re.search(r"(?<![a-zA-Z])agentId[\"\':\s]+([0-9a-zA-Z_-]{8,64})",
                      str((lines[i] or {}).get("result") or ""))
        if m:
            parsed.append((i, m.group(1)))
    # SendMessage 续派补段：今天的子代理多为 SendMessage 续派，跨会话续派的
    # 代理在本会话没有 Agent 派发行，只认派发行则它永远不出段（重启后 agent
    # 历史「消失」的一路根因）。从 SendMessage 行 result 提取 resumedAgentId，
    # 首次出现且尚未建段的 agentId 在该行后注入段（同代理与 Agent 派发行
    # 去重；JSON/裸文本两种形态都匹配）。
    _seen = set(aid for _, aid in parsed)
    for i, ln in enumerate(lines):
        if not (isinstance(ln, dict) and ln.get("role") == "tool"
                and ln.get("text") == "SendMessage"):
            continue
        m = re.search(r"resumedAgentId[\"\':\s]+([0-9a-zA-Z_-]{8,64})",
                      str(ln.get("result") or ""))
        aid = m.group(1) if m else ""
        if not aid or aid in _seen:
            continue
        _seen.add(aid)
        parsed.append((i, aid))
    parsed.sort(key=lambda p: p[0])
    if not parsed:
        return lines
    full = set(aid for _, aid in parsed[-_SUBAGENT_BLK_FULL:])
    out = []
    for i, ln in enumerate(lines):
        out.append(ln)
        hit = next((p for p in parsed if p[0] == i), None)
        if not hit:
            continue
        _, aid = hit
        inp = ln.get("input") or {}
        # SendMessage 行无 description/subagent_type——desc 回退收件人+
        # 消息头（段头悬浮说明有内容可看），type 维持 Task（.output 转写里才有
        # 真实角色，rows 首个 model 行同源补模型）
        _desc = inp.get("description")
        if not _desc and ln.get("text") == "SendMessage":
            _msg = str(inp.get("message") or "").strip()
            _desc = "续派" + ((" → " + _msg[:60]) if _msg else "")
        head = {"role": "sub_open", "agent": aid,
                "type": inp.get("subagent_type") or inp.get("agent_type") or "Task",
                "desc": str(_desc or "")[:200],
                # subagent-registry：附派发行 ts（ISO，消费方 Date.parse）——
                # 注册表重建的 t0/doneAt 时间源；行无 ts 时重建条目过不了
                # 前端目录当天闸=重启后不可见
                "ts": ln.get("ts") or "",
                "model": "", "err": bool(ln.get("err"))}
        if aid not in full:
            head["stub"] = True
            out.append(head)
            continue
        rows = _subagent_rows_for(main_dir, csids, aid)
        if not rows:
            continue           # 无转写/空转写：不出段（老会话兼容退化）
        head["model"] = next((r.get("model") for r in rows
                              if r.get("k") == "text" and r.get("model")), "")
        blk = _map_subagent_rows(aid, rows)
        if not blk:
            continue
        out.append(head)
        out.extend(blk)
    return out

def _map_subagent_rows(agent, rows):
    """（内部共用）回放 rows → 主 flow 段行序列。tool_result 就近
    挂回 sub_tool 行（FIFO 配对——转写无 tool_use_id，CLI 流序下 result 恒
    跟在其 tool_use 之后，并行多工具按到达序回填；孤儿结果独立 sub_result
    行）。sub_tool 行带 summary/input/result/err——前端懒抽屉 _histToolBodyHtml
    直接可用。"""
    out, pend = [], []
    for r in rows:
        k = r.get("k")
        if k == "text":
            out.append({"role": "sub_text", "agent": agent,
                        "text": r.get("text") or "",
                        "model": r.get("model") or ""})
        elif k == "note":
            out.append({"role": "sub_note", "agent": agent,
                        "text": r.get("text") or ""})
        elif k == "tool":
            # in/w/ts 透传：丢弃的话主流子代理段展开工具行 input 恒空、
            # 与回放窗格（直读 jsonl 行）两路不一致
            row = {"role": "sub_tool", "agent": agent, "text": r.get("name") or "",
                   "summary": r.get("hint") or "", "input": r.get("in") or {},
                   "result": None, "ts": r.get("ts") or ""}
            if r.get("w"):
                row["w"] = 1
            if r.get("err"):
                row["err"] = True
            out.append(row)
            pend.append(row)
        elif k == "think":
            out.append({"role": "sub_think", "agent": agent,
                        "text": r.get("text") or ""})
        elif k == "result":
            if pend:
                t = pend.pop(0)
                t["result"] = r.get("text") or ""
                if r.get("err"):
                    t["err"] = True
            else:
                out.append({"role": "sub_result", "agent": agent,
                            "text": r.get("text") or "",
                            "err": bool(r.get("err"))})
    return out


# ---- Edit 真实行号转写级注入 ----
# 用户实锤「反反复复修不好，重开会话行号还是不对」：前端事后回填在任何重建
# 路径上都要重新接线，竞态修不胜修。权威事实一次产生：transcript 响应前对
# Edit/MultiEdit 行定位（当前文件定位 new_string——与 diff_lines 同逻辑同
# 口径），写 l.dln。所有重建路径（快照/重渲/刷新/重开）读转写即得，前端
# 零逻辑零竞态。
# 放在转写模块、不放 routes：/transcript 端点与 v4 重建共用这一份，而 v4 重建经 v4hub
# 被路由层引用，它回头 import routes 就成环。
def _dln_inject(lines):
    """转写里每条 Edit / MultiEdit 行的起始行（l.dln：各处编辑一个，定位不到是 None）。同一个文件只读一次、
    一次定位它的全部编辑；每回都重新定位、不记缓存——文件改过之后再读，行号才是现在的位置（用户拍板「允许
    一开始行号不对，后续取到真号再更新」）。"""
    try:
        groups = {}
        for l in lines:
            news, fp = _edit_target(l)
            if news:
                groups.setdefault(fp, []).append((l, news))
        for fp, items in groups.items():
            hits = _dln_locate(fp, [news for _l, news in items])
            for (l, _news), hit in zip(items, hits):
                l["dln"] = hit
    except Exception:
        pass


def _edit_news(name, inp):
    """一次编辑的各处新文本：多处编辑每处一条，其余一条。"""
    if name == "MultiEdit":
        return [str(e.get("new_string") or "") for e in (inp.get("edits") or []) if isinstance(e, dict)]
    return [str(inp.get("new_string") or "")]


def _edit_target(l):
    """一条转写行是改文件的编辑时给出（各处新文本, 文件路径）；不是、文件不在或新文本全是空的不给。"""
    if not isinstance(l, dict) or l.get("role") != "tool":
        return None, ""
    name = l.get("text")
    inp = l.get("input")
    if name not in ("Edit", "MultiEdit") or not isinstance(inp, dict):
        return None, ""
    fp = str(inp.get("file_path") or "")
    news = _edit_news(name, inp)
    if not fp or not os.path.isfile(fp) or not any(news):
        return None, ""
    return news, fp


def _dln_locate(fp, groups):
    """当前文件里每次编辑各处新文本的起始行。各次编辑、各处编辑各找各的——后面的编辑完全可能改在更上面。"""
    try:
        if os.path.getsize(fp) > 8 * 1024 * 1024:
            return [[None] * len(news) for news in groups]
        with open(fp, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return [[None] * len(news) for news in groups]
    return [[_sole_line(text, str(s or "").split("\n")) for s in news] for news in groups]


def _sole_line(text, pat):
    """这几行在文件里恰好出现一次时的起始行号（从 1 起）；没出现、出现多次或只是一行空的都不给。

    text 是文件全文，pat 是连续的几行：在全文上找这几行连成的串，出现的地方两头都得落在行界上。
    不切成行再逐行比——那是纯 Python 的一整趟；找子串是一趟 C 的，重放一个大会话时这一步要做上万次。

    整段找不到时退到前缀：一处编辑写进去的文本，后来可能被**又一次编辑改写**（改的还是那段附近的
    行），于是整段在现在的文件里一次都不出现。这时候按「最先还能唯一找到的那几行」定起始行——
    起始行本来就是这段的第一行，前缀没变，行号就是它（用户实锤「首次 diff 不显示行号」：源头是
    头一次编辑落在后面又被改掉，整段对不上就整块不给行号）。要求仍是唯一出现、落在行界上，
    找不到唯一前缀才给 None，不编。"""
    if pat == [""]:
        return None
    hits, first = _count_at(text, "\n".join(pat))
    if hits == 1:
        return text.count("\n", 0, first) + 1
    if hits > 1:
        return None                  # 出现多次：说不准在哪一处，不往下退
    # 整段一次都不出现（写过之后又被又一次编辑改写掉了）：从长到短找唯一前缀。
    # 前缀整段都是空行才跳过——空串在全文里到处都是，「唯一出现」无从谈起。夹着空行的前缀照样参与匹配：多带一行
    # 就多一分认得出这一处的把握，只认不带空行的那一截反而容易在文件里对上好几处
    for k in range(len(pat) - 1, 0, -1):
        head = pat[:k]
        if not any(head):
            continue
        hits, first = _count_at(text, "\n".join(head))
        if hits == 1:
            return text.count("\n", 0, first) + 1
        if hits > 1:
            return None             # 前缀也对上了好几处：这一段在文件里认不出来了
    return None


def _count_at(text, needle):
    """needle 在文件里出现几次、第一次落在哪（两头的字符都得是行界）；空串算零次。"""
    if not needle:
        return 0, 0
    size = len(text)
    n = len(needle)
    at = first = hits = 0
    while True:
        k = text.find(needle, at)
        if k < 0:
            break
        end = k + n
        if (k == 0 or text[k - 1] == "\n") and (end == size or text[end] == "\n"):
            hits += 1
            if hits == 1:
                first = k
        at = k + 1                   # 挨着一个字符一个字符往后找：相邻两次出现共用一个换行也算两次
    return hits, first
