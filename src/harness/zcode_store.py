# -*- coding: utf-8 -*-
"""ZCode 会话库的只读读源：每个 harness 会话一个库（会话目录下的 db.sqlite），这里只读、不写。

写库的事一律交给基座（经协议）——ZCode 对表结构没有承诺（库里的 schema_migration 一路在加版本），
自己写行等于替它担保每一列的含义；读错了最多少一条读数，写错了可能整个库续不上。所以这个模块里
不许出现任何写语句，连接一律只读打开。

库读不了（文件不在、表没建、某一行解析不了）一律返回空并记一条日志，不抛：读源坏了不能挡住
会话列表与发消息。

真基座的库是 WAL 模式：只读打开它，库文件与 -wal 一个字节不变，目录里会有 SQLite 自己的从属文件
（基座开着时 -wal / -shm 本就在，只读连接加读锁会碰 -shm；不在时只读连接会建出来）——这是读 WAL
库的代价，不是写库。不按 immutable 打开：那样读不到还在 WAL 里、没并进库文件的行，回放会缺最新的
那几条。

哪条消息算数（与基座自己投影对话的判据同一）：用户原话是 origin 为 real_user、不是合成行、
不是只给模型看的；可见回复是 assistant_response 且两级可见性都是 visible；环境提示那类合成行
（system_reminder）只进模型上下文，不进对话；迁移带进来的历史没有语义标记，另按来源标记认出来
（迁过历史的会话回放整段读库）。回退之后基座不删消息，只在 session.revert 里记下保留清单与切口——
活动链 = 清单里的那些 + 切口之后新添的消息。

块（part）只读回放用得上的四类，正文与工具结果读出来就截到上限；只要用户原话与回复正文的调用方
可以不读工具块（messages 的 with_tools）。
"""
import datetime
import json
import logging
import os
import re
import sqlite3
from pathlib import Path

log = logging.getLogger(__name__)

ZCODE = "zcode"       # 归基座管：模型上下文与历史在 ZCode 会话库里
CLAUDE = "claude"     # 换基座之前建的旧会话：历史在 CLI 的转写 jsonl 里

_DB_NAME = "db.sqlite"
_REAL_USER = "real_user"
_MODEL_ONLY = "model-only"
_VISIBLE = "visible"
_MAX_TEXT = 8000                      # 与转写回放同上限；块读出来时就截到这儿
_QUERY_TIMEOUT_S = 2.0
# 回放用得上的四类块；别的（step-start、step-finish 这类）读了也丢，读出来就丢
_PART_TYPES = ("text", "reasoning", "tool", "timeline")
# 回退命令的回执：基座把「已回退到某条消息之前」也当成一条回复落下，界面上不当回复显示
_REWIND_ACK_RE = re.compile(r"(^|\n)Rewound conversation to before message \S+\.\s*$")


def engine_of(session_id):
    """按会话号认一条会话归哪个基座管。基座的会话号都以 sess_ 起头；没有会话号的是刚建的新会话，
    也归基座。档案里没有记过来源的老条目靠它认，不必先迁移档案。"""
    sid = str(session_id or "")
    return ZCODE if (not sid or sid.startswith("sess_")) else CLAUDE


# ---------------------------------------------------------------- 连接
def db_path(sid):
    """这个会话的库文件；没有返回 None（还没起过基座，或会话目录被删了）。"""
    from .zcode_launch_cfg import session_dir
    try:
        p = os.path.join(session_dir(sid), _DB_NAME)
    except (ValueError, TypeError):
        return None
    return p if os.path.isfile(p) else None


def sessions_root():
    """所有会话库所在的目录（每个会话目录一个库）。"""
    from .zcode_launch_cfg import session_dir
    return os.path.dirname(session_dir("x"))


def _connect(path):
    """只读打开。路径走 file URL——工具目录里可能有空格和中文。"""
    return sqlite3.connect(Path(os.path.abspath(path)).as_uri() + "?mode=ro",
                           uri=True, timeout=_QUERY_TIMEOUT_S)


def _read(path, query):
    """在只读连接上跑一次查询：query(cur, tables) 的返回值就是结果。库打不开、表没建、查询出错、
    结果里有一行解析不了，都记一条日志并返回 None——调用方当「读不到」办。"""
    con = None
    try:
        con = _connect(path)
        cur = con.cursor()
        tables = {r[0] for r in cur.execute(
            "select name from sqlite_master where type in ('table', 'view')").fetchall()}
        return query(cur, tables)
    except sqlite3.Error as e:
        log.warning("读 ZCode 会话库失败，当读不到办：%s（%s）", path, e)
        return None
    except Exception:
        log.warning("读 ZCode 会话库失败，当读不到办：%s", path, exc_info=True)
        return None
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def _cols(cur, table):
    return {r[1] for r in cur.execute("pragma table_info(%s)" % table).fetchall()}


def _json(text):
    try:
        v = json.loads(text) if isinstance(text, str) else text
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


# ---------------------------------------------------------------- session 行
def _session_query(session_id):
    def q(cur, tables):
        if "session" not in tables:
            return None
        have = _cols(cur, "session")
        opt = "".join(", " + k for k in ("task_type", "title_source", "last_outcome") if k in have)
        row = cur.execute(
            "select id, parent_id, title, directory, revert, time_created, time_updated" + opt
            + " from session where id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        return {"id": row[0], "parent_id": row[1], "title": row[2] or "", "cwd": row[3] or "",
                "revert": _json(row[4]), "created": int(row[5] or 0), "last_active": int(row[6] or 0),
                "task_type": row[7] if len(row) > 7 else None,
                "title_source": row[8] if len(row) > 8 else None,
                "last_outcome": row[9] if len(row) > 9 else None}
    return q


def session_row(sid, session_id):
    """这个基座会话在 session 表里的那一行（标题、目录、回退记录、时间）；读不到返回 None。
    后来才加的列（task_type 等）旧库里没有，没有就不带。"""
    if not session_id:
        return None
    p = db_path(sid)
    return _read(p, _session_query(session_id)) if p else None


def rewind_mark(sid, session_id):
    """最近一次回退的记录（session.revert 解析后的字典）：没有、或没回退过，返回 None。"""
    r = (session_row(sid, session_id) or {}).get("revert")
    return r if isinstance(r, dict) and r.get("targetMessageID") else None


def _model_query(session_id):
    """活动链上最后一条记着模型与供应方的消息 → {"model", "provider"}；没有是空字典。只读 message 表，
    不碰 part（模型记在消息自己的 data 上，part 表才是大的那张）。"""
    def q(cur, tables):
        if "message" not in tables:
            return {}
        rows = cur.execute(
            "select id, data from message where session_id = ? order by sequence, time_created, id",
            (session_id,)).fetchall()
        msgs = [(mid, _json(data)) for mid, data in rows]
        msgs = [dict(d, id=mid) for mid, d in msgs if d is not None]
        revert = None
        if "session" in tables and "revert" in _cols(cur, "session"):
            row = cur.execute("select revert from session where id = ?", (session_id,)).fetchone()
            revert = _json(row[0]) if row else None
        for m in reversed(_active_chain(msgs, revert)):
            sel = m.get("modelSelection") if isinstance(m.get("modelSelection"), dict) else {}
            mid = str(sel.get("modelId") or m.get("modelId") or "")
            pid = str(sel.get("providerId") or m.get("providerId") or "")
            if mid or pid:
                return {"model": mid, "provider": pid}
        return {}
    return q


def model_of(sid, session_id):
    """这条基座会话最近用的模型：{"model": 模型名, "provider": 供应方标识}——活动链上最后一条记着
    modelSelection 的消息（迁入的消息也有，是迁移那会儿下发的；被回退掉的回合不算最近）。读不到是
    空字典。注册表条目丢了、按会话库找回时靠它把模型带回来。"""
    p = db_path(sid)
    if not p or not session_id:
        return {}
    return _read(p, _model_query(session_id)) or {}


# ---------------------------------------------------------------- message / part
def _is_imported(m):
    meta = m.get("metadata")
    return bool(isinstance(meta, dict) and meta.get("migrationSource")) or "_import_" in str(m.get("id") or "")


def _policy(m):
    """这条消息算哪一类：user（用户原话）/ assistant（可见回复）/ timeline（时间线）/ summary
    （压缩摘要）/ other（不进对话）。"""
    sem = m.get("semantics") if isinstance(m.get("semantics"), dict) else {}
    kind = sem.get("kind")
    if kind == "compact_summary":
        return "summary"
    if kind == "timeline_event":
        return "timeline" if sem.get("uiVisibility") != "hidden" else "other"
    if (sem.get("origin") == _REAL_USER and not m.get("synthetic")
            and m.get("visibility") != _MODEL_ONLY):
        return "user"
    if (m.get("role") == "assistant" and kind == "assistant_response"
            and sem.get("uiVisibility") == _VISIBLE and sem.get("transcriptVisibility") == _VISIBLE):
        return "assistant"
    return "other"


def _json_fn_ok(cur):
    """这个连接上 JSON 函数能不能用（json_extract）：老版本的 SQLite 没把它编进来。"""
    try:
        cur.execute("select json_extract('{}', '$.a')")
        return True
    except sqlite3.Error:
        return False


def _cut_part(d):
    """一块读出来就截到回放上限（正文、思考、工具结果）：工具输出动辄几十 KB，等到组装回放行时才截，
    这一段时间里整张 part 表的全文都躺在内存里。截过的工具输出在 state 上记下原长（output_len），
    补迁移（zcode_migrate.store_rounds）落「共 N 字」标记时用原长，不把截后的长度当原文长度。"""
    if isinstance(d.get("text"), str) and len(d["text"]) > _MAX_TEXT:
        d["text"] = d["text"][:_MAX_TEXT]
    state = d.get("state")
    if isinstance(state, dict) and isinstance(state.get("output"), str) and len(state["output"]) > _MAX_TEXT:
        state["output_len"] = len(state["output"])
        state["output"] = state["output"][:_MAX_TEXT]


def _load_parts(cur, tables, session_id, with_tools=True):
    """这个会话各条消息的块，按消息号归拢：{message_id: [块…]}。只要回放用得上的四类块，读出来就截到
    上限。with_tools 为假时不取工具块——只要用户原话与回复正文的调用方（回退定目标）不必把动辄
    几十 KB 的工具输出读进来；能筛就在库里筛（一个 JSON 函数），库里的 JSON 函数用不了就读出来再丢。
    不在库里逐个字段取值：SQLite 的 JSON 函数每多一个就把整块多解析一遍，实测比整块读出来在
    Python 里解析还慢。"""
    if "part" not in tables:
        return {}
    sql = ("select id, message_id, sequence, time_created, data from part where session_id = ?"
           + (" and coalesce(json_extract(case when json_valid(data) then data else '{}' end, '$.type'), '')"
              " != 'tool'" if with_tools is False and _json_fn_ok(cur) else "")
           + " order by message_id, sequence, time_created, id")
    parts = {}
    for pid, mid, seq, tc, data in cur.execute(sql, (session_id,)).fetchall():
        d = _json(data)
        if d is None or d.get("type") not in _PART_TYPES or (not with_tools and d.get("type") == "tool"):
            continue
        _cut_part(d)
        parts.setdefault(mid, []).append(dict(d, _id=pid, _seq=seq, _at=int(tc or 0)))
    return parts


def _load_messages(cur, tables, session_id, with_tools=True):
    """一个会话的全部消息（不按回退裁），按库里的顺序。with_tools 见 _load_parts。"""
    if "message" not in tables:
        return []
    rows = cur.execute(
        "select id, sequence, time_created, time_updated, data from message "
        "where session_id = ? order by sequence, time_created, id", (session_id,)).fetchall()
    parts = _load_parts(cur, tables, session_id, with_tools)
    out = []
    for mid, seq, tc, tu, data in rows:
        d = _json(data)
        if d is None:
            continue
        out.append(dict(d, id=mid, sequence=seq, time_created=int(tc or 0), time_updated=int(tu or 0),
                        parts=parts.get(mid, [])))
    return out


def _load_query(session_id, with_tools=True):
    def q(cur, tables):
        revert = None
        if "session" in tables and "revert" in _cols(cur, "session"):
            row = cur.execute("select revert from session where id = ?", (session_id,)).fetchone()
            revert = _json(row[0]) if row else None
        return _load_messages(cur, tables, session_id, with_tools), revert
    return q


def _active_chain(msgs, revert):
    """回退之后的活动链（与基座自己显示的同一副）：保留清单里的那些（按清单顺序）+ 切口（被回退
    那一轮的最后一条）之后新添的消息。基座不删消息——被回退的那一轮夹在清单末尾与切口之间，照
    「从某条起到末尾」取会把它们又算回来。没有保留清单的只留目标消息之前的；没有切口的说不清
    哪些是回退之后新添的，只认清单。没有回退记录就是全部。"""
    if not isinstance(revert, dict) or not revert.get("targetMessageID"):
        return msgs
    pos = {m["id"]: k for k, m in enumerate(msgs)}
    kept = revert.get("keptMessageIDs")
    if isinstance(kept, list):
        head = [msgs[pos[i]] for i in kept if i in pos]
    else:
        n = pos.get(revert["targetMessageID"], -1)
        head = msgs[:n] if n >= 0 else list(msgs)
    cut = pos.get(revert.get("branchCutAfterMessageID"), -1)
    if cut < 0:
        return head
    seen = {m["id"] for m in head}
    return head + [m for m in msgs[cut + 1:] if m["id"] not in seen]


def _text_of(m, typ="text"):
    return "\n".join(p.get("text") or "" for p in m["parts"] if p.get("type") == typ).strip()


def _is_rewind_ack(m):
    if m.get("role") != "assistant":
        return False
    return bool(_REWIND_ACK_RE.search(_text_of(m)))


def messages(sid, session_id, active_only=True, with_tools=True):
    """一个基座会话的消息，按顺序。每条：id、sequence、time_created（毫秒）、role、kind（semantics.kind）、
    synthetic、imported（是不是迁移带进来的）、policy（user / assistant / timeline / summary / other）、
    parts（各块：type、text、tool、callID、state、time…；正文与工具结果读到上限就截）。
    active_only：按回退记录裁成活动链，并滤掉回退命令的回执。
    with_tools 为假时 parts 里没有工具块（见 _load_parts）。读不到返回空列表。"""
    p = db_path(sid)
    if not p or not session_id:
        return []
    msgs, revert = _read(p, _load_query(session_id, with_tools)) or ([], None)
    if active_only:
        msgs = [m for m in _active_chain(msgs, revert) if not _is_rewind_ack(m)]
    for m in msgs:
        m["kind"] = (m.get("semantics") if isinstance(m.get("semantics"), dict) else {}).get("kind")
        m["imported"] = _is_imported(m)
        m["policy"] = _policy(m)
    return msgs


def child_sessions(sid, session_id):
    """这条会话派出的子会话（子代理的，parent_id 指向它）；读不到返回空列表。"""
    p = db_path(sid)
    if not p or not session_id:
        return []

    def q(cur, tables):
        if "session" not in tables:
            return []
        return [{"id": r[0], "title": r[1] or "", "created": int(r[2] or 0), "last_active": int(r[3] or 0)}
                for r in cur.execute(
                    "select id, title, time_created, time_updated from session "
                    "where parent_id = ? order by time_created", (session_id,)).fetchall()]
    return _read(p, q) or []


# 基座展开一条会话的后代时只沿这几种附属会话走（它自己的 session-store 仓库里那张表）：侧边问答、
# 工作流的子会话、子代理的子会话。fork 出来的会话 parent_id 也指向源会话，但它是用户可见的独立
# 任务，删源会话时不跟着走；普通会话、工作流的父会话同样不展开
_OWNED_CHILD_TYPES = ("selection_side_chat", "workflow_child", "subagent_child", "nested_workflow_child")
_OWNED_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")


def owned_session_ids(sid, roots):
    """roots 里这些基座会话号，加上它们名下的附属会话（一层层往下，含工作流把它们挂到父会话上的
    那一层），去重保序——删会话时按这份清单点名清存储目录里的条目。归属规则照基座自己的
    （它彻底删除会话数据时就是这么算的）。读不到库、库里没有会话表、或者会话表没有类型列
    （分不出 fork 与附属）时，只返回 roots 里能当路径段用的那几个。"""
    ids = [r for r in (roots or []) if isinstance(r, str) and _OWNED_ID_RE.fullmatch(r)]
    p = db_path(sid)
    if not p or not ids:
        return ids

    def kids(cur, tables, one):
        if "session" not in tables or "task_type" not in _cols(cur, "session"):
            return None
        sql = ("select id from session where parent_id = ? and task_type in (%s)"
               % ",".join("?" * len(_OWNED_CHILD_TYPES)))
        args = [one, *_OWNED_CHILD_TYPES]
        if "session_task_link" in tables:
            sql += " union select child_session_id from session_task_link where parent_session_id = ?"
            args.append(one)
        return [r[0] for r in cur.execute(sql, args).fetchall()]

    def q(cur, tables):
        out, queue = [], list(ids)
        while queue:
            one = queue.pop(0)
            if one in out:
                continue
            out.append(one)
            got = kids(cur, tables, one)
            if got is None:                     # 分不出附属会话：只认根，不往下展开
                return ids
            queue += [k for k in got if isinstance(k, str) and _OWNED_ID_RE.fullmatch(k)]
        return out
    return _read(p, q) or ids


def store_is_virgin(sid):
    """这个会话目录里的库建出来了，却一条会话行都没有：基座建会话时只发会话号，第一条消息到了才
    落会话行——没有行就是什么都没聊过，找不回任何东西。补扫据此把这种目录当残骸（判据在这边，
    zcode_launch_cfg 不能导入它，由调用方传过去）。读不出来、没有会话表返回 None（说不清的不当
    空的）；消息表里还有行的也不算。"""
    p = db_path(sid)
    if not p:
        return None

    def q(cur, tables):
        if "session" not in tables:
            return None
        empty = cur.execute("select count(*) from session").fetchone()[0] == 0
        if empty and "message" in tables:
            empty = cur.execute("select count(*) from message").fetchone()[0] == 0
        return bool(empty)
    return _read(p, q)


def context_used(sid, session_id, not_before=0):
    """最近一次主链模型请求的输入侧有多少 token（基座报的输入已含缓存读写，与实时读数同口径）。
    只认 not_before 之后的请求（上下文被整体换过之后，之前的读数不再说明此刻有多大）。
    返回 (used, compacted)：compacted 为真是「之前有过读数、之后还没有」——上下文刚换过、
    新的一笔还没发生，此刻的大小不是旧读数。读不到、或一条读数都没有，是 (0, False)。"""
    p = db_path(sid)
    if not p or not session_id:
        return 0, False

    def q(cur, tables):
        if "model_usage" not in tables:
            return 0, False
        since = int(not_before or 0)
        row = cur.execute(
            "select input_tokens from model_usage where session_id = ? and query_source = 'main_turn' "
            "and input_tokens > 0 and started_at >= ? order by started_at desc limit 1",
            (session_id, since)).fetchone()
        try:
            used = max(0, int((row or [0])[0] or 0))
        except (TypeError, ValueError):
            used = 0
        if used or not since:
            return used, False
        before = cur.execute(
            "select 1 from model_usage where session_id = ? and query_source = 'main_turn' "
            "and input_tokens > 0 limit 1", (session_id,)).fetchone()
        return 0, bool(before)
    return _read(p, q) or (0, False)


# ---------------------------------------------------------------- 待办清单
def _todo_query(session_id):
    def q(cur, tables):
        if "todo" not in tables:
            return []
        out = []
        for content, status, priority, position in cur.execute(
                "select content, status, priority, position from todo "
                "where session_id = ? order by position", (session_id,)).fetchall():
            try:
                pos = int(position)
            except (TypeError, ValueError):
                pos = 0
            out.append({"content": content or "", "status": status or "",
                        "priority": priority or "", "position": pos})
        return out
    return q


def todo_list(sid, session_id):
    """这条基座会话的待办清单，按 position 排序。每条：content、status（pending / in_progress / completed）、
    priority（high / medium / low）、position（从 0 起，基座整表替换时按清单顺序写）。

    清单由基座的 TodoWrite 写进会话库，这里只读。子会话的清单也在同一个库里、按 session_id 分开，
    所以这里给的是哪条会话的号就读哪一条的。读不到、库里没有 todo 表、或者一条都没有，返回空列表。"""
    p = db_path(sid)
    if not p or not session_id:
        return []
    return _read(p, _todo_query(session_id)) or []


# ---------------------------------------------------------------- 请求级计时
_SPEED_MIN_DECODE_MS = 500     # 解码窗口下限：比这短的请求评不出速度（首字与结束几乎同时），不让分母趋零
_SPEED_RECENT = 50             # 「近 N 次均速」看最近这么多条请求


def _ms(v):
    """库里的时间戳：毫秒整数；万一是秒（旧写法）也认。读不出来返回 None。"""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    return int(v if v > 1e11 else v * 1000)


def _request_stats_query(session_id, recent):
    def q(cur, tables):
        if "model_usage" not in tables:
            return None
        have = _cols(cur, "model_usage")
        if not {"session_id", "output_tokens", "first_token_at", "completed_at", "started_at", "status"} <= have:
            return None
        # 只认主会话自己的请求：子代理的请求记在子会话号下，本来就不在这一批里；别的来源（辅助请求）
        # 若也挂在这条会话号下，按来源列剔掉——列不在就不剔
        src = " and query_source = 'main_turn'" if "query_source" in have else ""
        # 首字延迟列不在就不给这一项，速度照算（它与来源列按有无分支，只为防别的写法的库：随包基座从建表起两列都有）
        tt_col = "time_to_first_token_ms" if "time_to_first_token_ms" in have else "null"
        rows = cur.execute(
            "select output_tokens, first_token_at, completed_at, " + tt_col + " from model_usage "
            "where session_id = ? and status = 'completed'" + src
            + " order by started_at desc limit ?", (session_id, recent)).fetchall()
        outs = win = n = 0
        recent_tps = ttft = None
        for i, (ot, fta, done, tt) in enumerate(rows):
            if i == 0 and isinstance(tt, (int, float)) and tt >= 0:
                ttft = int(tt)        # 首字延迟看最近一条请求，不看它的窗口够不够
            try:
                ot = int(ot or 0)
            except (TypeError, ValueError, OverflowError):
                continue          # 坏值逐行跳过，与时刻列同一个口径：不让一行把整份读数带走
            a, b = _ms(fta), _ms(done)
            if ot <= 0 or a is None or b is None:
                continue
            d = b - a
            if d < _SPEED_MIN_DECODE_MS:
                continue
            if recent_tps is None:
                recent_tps = round(ot * 1000.0 / d, 1)
            outs += ot
            win += d
            n += 1
        return {"recent_tps": recent_tps, "avg_n": n,
                "avg_tps": round(outs * 1000.0 / win, 1) if win else None, "ttft_ms": ttft}
    return q


def request_stats(sid, session_id, recent=_SPEED_RECENT):
    """这条基座会话的请求级计时——基座自己记在会话库 model_usage 里的（每个请求的首字时刻、结束时刻、
    输出数），任何时刻读都是同一份，不依赖流式帧什么时候到。容量卡的速度块读它（接口是 /request_stats）。

    速度的窗口是「首字到结束」的解码窗口：端到端时长里首字等待占大头，拿它当分母会把速度低估好几倍
    ——首字等待另给一项（ttft_ms，最近一条请求的）。avg_tps 是最近 recent 条请求里可信的那些
    Σ输出 ÷ Σ窗口（用户实锤「很多回合了，累计的速度都不怎么变」：全会话累计的均速被历史主导，
    回合一多就几乎不动，反映不了近期状态），avg_n 是实际参与的那几条；recent_tps 是最近一条可信
    请求的速度。只认正常完成的请求。读不到（没起过基座、库里没这张表）返回 None。"""
    p = db_path(sid)
    if not p or not session_id:
        return None
    return _read(p, _request_stats_query(session_id, recent))


# ---------------------------------------------------------------- 回放行
def _iso(ms):
    """epoch 毫秒 → 与转写回放同一种时间戳。"""
    ms = int(ms or 0)
    if ms <= 0:
        return ""
    dt = datetime.datetime.fromtimestamp(ms // 1000, tz=datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (ms % 1000)


def _part_at(part, fallback):
    t = part.get("time") if isinstance(part.get("time"), dict) else {}
    return int(t.get("start") or t.get("end") or part.get("_at") or fallback or 0)


def _output_text(state):
    out = state.get("output")
    if out is None:
        return None
    if isinstance(out, str):
        return out
    try:
        return json.dumps(out, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(out)


def _tool_row(p, base):
    state = p.get("state") if isinstance(p.get("state"), dict) else {}
    out = _output_text(state)
    row = {"role": "tool", "text": p.get("tool") or "", "summary": "",
           "input": state.get("input") if isinstance(state.get("input"), dict) else {},
           "result": out[:_MAX_TEXT] if isinstance(out, str) else None,
           "tid": p.get("callID") or "",
           "ts": _iso(_part_at(state, _part_at(p, base)))}
    if state.get("status") == "error":
        row["err"] = True
    return row


def _is_guided(m):
    """这条用户原话其实是回合进行中被吸收的插话：基座以用户消息的形态入库，只有元数据里记着。
    先看投递方式这一个字段——基座自己冷恢复只认它（guide 是内联当前回合的插话、queue 是独立成
    一轮的，以它为准）；没有它再退回输入意图（固化的里面 steer.state 是 guided；老写法只带投递方式）。"""
    meta = m.get("metadata")
    meta = meta if isinstance(meta, dict) else {}
    delivery = meta.get("turnSteerDelivery")
    if delivery in ("guide", "queue"):
        return delivery == "guide"
    it = meta.get("conversationInputIntent")
    if isinstance(it, dict):
        steer = it.get("steer")
        return isinstance(steer, dict) and steer.get("state") == "guided"
    it = meta.get("inputIntent")
    return isinstance(it, dict) and it.get("admittedDelivery") == "guide"


def _user_row(m):
    text = _text_of(m)
    if not text:
        return None
    row = {"role": "user", "text": text[:_MAX_TEXT], "ts": _iso(m.get("time_created"))}
    if _is_guided(m):
        row["guided"] = True       # 回放时画成回合里的插话行，不当新回合的开头
        row["mid"] = str(m.get("id") or "")
    return row


def _assistant_rows(m):
    """一条可见回复 → 回放行：思考并成一行、正文并成一行、然后各次工具调用（与转写回放同一顺序）。"""
    thinks, texts, tools = [], [], []
    for p in m["parts"]:
        typ = p.get("type")
        if typ in ("reasoning", "text"):
            if (p.get("text") or "").strip():
                (thinks if typ == "reasoning" else texts).append(p["text"])
        elif typ == "tool":
            tools.append(_tool_row(p, m.get("time_created")))
    rows = []
    if thinks:
        rows.append({"role": "thinking", "text": "\n".join(thinks)[:_MAX_TEXT],
                     "ts": _iso(m.get("time_created"))})
    if texts:
        rows.append({"role": "assistant", "text": "\n".join(texts).strip()[:_MAX_TEXT],
                     "ts": _iso(m.get("time_created")), "model": m.get("modelId") or ""})
    rows.extend(tools)
    return rows


def _timeline_row(m):
    """时间线事件：压成了的压缩落成分割线（文案由回放入口填），其余（换模型等）不进对话。
    「跳过」的自动压缩（status=skipped：看着还不到线，上下文没换）也留一条时间线——它不是
    压缩，落了线就是历史里凭空多一道「已压缩」；没压成的同理。只认 completed。"""
    p = next((x for x in m["parts"] if x.get("type") == "timeline"), None)
    if p is None or "compact" not in str(p.get("timelineType") or "").lower():
        return None
    if str(p.get("status") or "") != "completed":
        return None
    return {"role": "renew", "kind": "compact", "text": "", "ts": _iso(_part_at(p, m.get("time_created")))}


def _imported_assistant_rows(m):
    """迁移带进来的助手消息只有一段文本：正文在前，后面跟着迁移时附上的工具摘要——每次调用两行，
    以「[工具] 」「[结果] 」起（出错的结果是「[结果] （出错）」），结果自己换行的不另起标记。
    照行首还原成工具行，迁移前那一段的工具卡片因此还在。摘要开始之后出现的行都归工具，正文里
    恰好以这两个行首起的一行也会被当成工具（罕见，失真的只是一行）。"""
    from .zcode_migrate import RESULT_ERR_MARK, RESULT_MARK, TOOL_MARK
    ts = _iso(m.get("time_created"))
    body, tools, cur, in_tools = [], [], None, False
    for line in _text_of(m).split("\n"):
        if line.startswith(TOOL_MARK):
            in_tools = True
            name, _, arg = line[len(TOOL_MARK):].partition(" ")
            key, _, val = arg.partition("=")
            cur = {"role": "tool", "text": name, "summary": val if key else "",
                   "input": {key: val} if key else {}, "result": None, "tid": "", "ts": ts}
            tools.append(cur)
        elif line.startswith(RESULT_ERR_MARK) or line.startswith(RESULT_MARK):
            in_tools = True
            err = line.startswith(RESULT_ERR_MARK)
            target = cur if cur is not None else (tools[-1] if tools else None)
            if target is not None:
                target["result"] = line[len(RESULT_ERR_MARK if err else RESULT_MARK):]
                if err:
                    target["err"] = True
        elif in_tools:
            if tools and tools[-1].get("result") is not None:
                tools[-1]["result"] += "\n" + line
        else:
            body.append(line)
    rows = []
    text = "\n".join(body).strip()
    if text:
        rows.append({"role": "assistant", "text": text[:_MAX_TEXT], "ts": ts, "model": ""})
    rows.extend(tools)
    return rows


def _imported_rows(m):
    """迁移带进来的消息（只有文本）→ 回放行。"""
    if m.get("role") == "assistant":
        return _imported_assistant_rows(m)
    row = _user_row(m) if m.get("role") == "user" else None
    return [row] if row else []


def transcript_rows(sid, session_id, include_imported=False, mark_imported=False):
    """一个基座会话的对话 → 回放行（与 transcript_for 给转写 jsonl 产的同一种行：user / thinking /
    assistant / tool，压缩是 renew）。只收用户原话与可见回复；环境提示那类合成行不产。迁移带进来
    的历史默认不产，include_imported 为真才收（迁过历史的会话回放整段读库时用）。
    真回复的工具行 summary 留空，由回放入口按工具名补。读不到返回空列表。mark_imported：迁移带
    进来的行带一个内部键 _imported（回放入口认「导入段第一条用户消息」用；出了回放入口不带它）。"""
    out = []
    for m in messages(sid, session_id):
        if m["imported"]:
            if include_imported:
                rows = _imported_rows(m)
                out.extend(dict(r, _imported=True) for r in rows) if mark_imported else out.extend(rows)
            continue
        pol = m["policy"]
        if pol == "user":
            row = _user_row(m)
            if row:
                out.append(row)
        elif pol == "assistant":
            out.extend(_assistant_rows(m))
        elif pol == "timeline":
            row = _timeline_row(m)
            if row:
                out.append(row)
    return out


def rewind_targets(sid, session_id):
    """活动链里能当回退目标的用户消息（用户原话，不算迁移带进来的），按先后。每条：id、text、at（毫秒）。"""
    out = []
    for m in messages(sid, session_id, with_tools=False):
        if m["policy"] == "user" and not m["imported"]:
            out.append({"id": m["id"], "text": _text_of(m), "at": int(m.get("time_created") or 0)})
    return out


# ---------------------------------------------------------------- 整个工具目录
def _count_user(cur, tables, session_id):
    """用户说了多少条：真实说的与迁移带进来的都算——找回列表里「你的消息 ×N」与「是不是空会话」
    看的是这条会话一共聊过多少，不分在哪一段。"""
    if "message" not in tables:
        return 0
    n = 0
    for (data,) in cur.execute(
            "select data from message where session_id = ?", (session_id,)).fetchall():
        d = _json(data)
        if d is not None and d.get("role") == "user" and (_is_imported(d) or _policy(d) == "user"):
            n += 1
    return n


def _scan_query():
    def q(cur, tables):
        if "session" not in tables:
            return []
        cond = "parent_id is null"
        if "time_deleted" in _cols(cur, "session"):
            cond += " and time_deleted is null"
        rows = cur.execute(
            "select id, title, directory, time_created, time_updated from session where " + cond
            + " order by time_created").fetchall()
        return [{"session_id": r[0], "title": r[1] or "", "cwd": r[2] or "",
                 "created": int(r[3] or 0), "last_active": int(r[4] or 0),
                 "human": _count_user(cur, tables, r[0])} for r in rows]
    return q


def list_sessions(root=None):
    """工具目录下每个会话库里的顶层基座会话（子代理的子会话不算、已删的不算）——找回列表里没有的
    会话用。每条：sid（会话目录名，就是本工程的会话号）、session_id、title、cwd、created、
    last_active（毫秒）、human（用户原话的条数）、size（库文件大小）。哪个库读不了就跳过哪个。"""
    base = root or sessions_root()
    if not os.path.isdir(base):
        return []
    out = []
    for name in sorted(os.listdir(base)):
        p = os.path.join(base, name, _DB_NAME)
        try:
            if not os.path.isfile(p):
                continue
            size = os.path.getsize(p)       # 夹在两次查文件之间：恰好被删（删会话）就当它不在
        except OSError:
            continue
        for s in (_read(p, _scan_query()) or []):
            out.append(dict(s, sid=name, size=size))
    out.sort(key=lambda x: -x["last_active"])
    return out
