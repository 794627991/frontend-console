# -*- coding: utf-8 -*-
"""ZCode 会话库里的子代理事实：派发、续派、完成通知在父会话，过程内容在子会话——这里只读。

为什么从这里读：app-server 的父流上只有子代理工具调用的镜像和起停两种生命周期事件，子会话
自己的原始事件不往外推（对子会话单独订阅恒被拒）。子代理窗格里的过程内容、续接关系，以及子代理
目录里名字、轮数、结论原文这些事实只能从库里的持久事实拼出来；「此刻在不在跑」另问基座
（zcode_subagent_catalog）。

事实在哪几张表（与基座自己列子会话目录的读法同一批来源）：
  父会话的调用块     Agent / Task 工具的 part。块顶层的 metadata 是结算时写进去的结构化身份
                     （agentId / childSessionId / outputFile，后台启动的另有 background）——
                     回执文本的格式会变、超长会被截，身份不从文本里猜。启动就失败的那次没有
                     身份：块状态是 error，原因在 state.error
  父会话的合成消息   子代理停下后基座开的通知回合，输入是 <task-notification> 文本：task-id 是
                     代理号、tool-use-id 是这一趟对应的调用号、status 取 completed / failed /
                     killed / parked、result 是结论原文、usage 是这一趟的账。parked 是中间态
                     （它自己还有后台工作），照记，由投影当成还在跑。正文里的 & < > 基座转成了
                     实体，这里转回来。只有这种消息（role 是 user、类别是 background_notification）
                     底下的文本块才算通知：父模型在正文里照抄一段通知 XML 不算
  父会话的续派       SendMessage 调用块：input.to 是代理号
  子会话             session 表里 parent_id 指向父会话、task_type 是 subagent_child 的那一行，
                     消息与块和主会话同构。回合在跑的时候 turn_usage 没有行，回合收尾时才写

子代理缺省在后台启动（对基座应答的运行偏好里 agentAlwaysBackgroundEnabled 是真），身份在启动后几十毫秒就
结算进块。前台形态（同步等它跑完）下块要到跑完才结算，在跑的那一段这里读不到身份——那段身份与「此刻在不在
跑、是哪一种在跑」由基座的子代理目录给，不经这里；这里只管结算之后的前台回执
（截取报告正文），免得哪天开关改了连结论都看不到。

过程内容不能直接交给子投影：子投影的冷建只认转写文件（v4hub 按候选路径整读入册）。所以子会话
的消息块在这里拼成与旧转写同构的行，追加写进会话目录下的一个文件，由 watcher 当成转写喂进去。
那个文件只是库的派生物：库才是真源，文件删了能从库重建。子会话的消息块由这里自己读、不截——
窗格里的长输出与旧转写一样是全文；也正因为自己读，「库读不到」才回得出来，不与「还没有消息」混同。

库读不了（文件不在、表没建、查询出错）一律当「没有」：返回空、不抛、不清上一份读到的——
读源坏了不能挡住子代理目录，也不能把还在跑的子代理从目录上抹掉。
"""
import json
import logging
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

from .subagent_projection import _looks_id
from .zcode_store import _active_chain, _policy, db_path

log = logging.getLogger(__name__)

SUBDIR = "fc-subagents"            # 物化文件在会话目录下的子目录（本工程的派生物，不是基座写的）
_DISPATCH_TOOLS = ("Agent", "Task", "subagent")
_DEFAULT_TYPE = "general-purpose"  # 没写 subagent_type 时基座用的类型
_CHILD_TYPE = "subagent_child"
_CHILD_PREFIX = "sess_subagent_"
_NOTIFY_KIND = "background_notification"   # 通知回合在库里的消息类别
_PART_TYPES = ("text", "reasoning", "tool")
_MAX_BRIEF = 200
_MAX_RECEIPT = 2000
_QUERY_TIMEOUT_S = 2.0
_TURN_SLACK_MS = 5000   # 回合开跑时刻与它那句话落库时刻之间、回复落库与回合收尾之间相差无几毫秒
_CLOCK_REWIND_MS = 1000   # 墙钟比已经读到的块时刻还早这么多：之后落的块，时刻可能比水位还小
_TURN_BATCH = 500         # 数收尾回合时一批问多少个子会话（老版本 SQLite 一条语句的参数个数上限是 999）
STOPPED_FINAL = "（这一轮被用户停止，子代理没有给出结论）"
TURN_FAILED_FINAL = "（这一轮没有正常结束，子代理没有给出结论）"
# 整表读时的粗筛：调用块按 data 的类型字段认，通知按正文里的标签认。类型用 JSON 函数取——
# 文本长什么样（键值之间有没有空格）取决于基座怎么序列化，按文本匹配的话它换个写法就整表读空
_GATE_NOTIFY = "%<task-notification>%"
_GATES = ('%"type":"tool"%', _GATE_NOTIFY)   # 库里的 JSON 函数用不了时的退路：按紧凑文本匹配
# 收尾没有 </task-notification> 也认：通知太长时基座从中间截断、只在末尾补一行 [truncated]
_RE_NOTIFY = re.compile(r"<task-notification>(.*?)(?:</task-notification>|$)", re.S)
_RE_CANCEL = re.compile(r"abort|cancel|interrupt", re.I)
_RE_HANDBACK = re.compile(r"(?s)^.*?The report follows:\s*")
# 回执尾部两样不是报告：续派说明那一行（不缩进）和用量块
_RE_RECEIPT_TAIL = re.compile(r"(?ms)^agentId: [^\n]*\n<usage>.*?</usage>\s*$")
_ENTITIES = (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&"))


def _now_ms():
    return int(time.time() * 1000)


def agent_id_of(child_session_id):
    """子会话号 → 代理号（sess_subagent_agent_… 去掉前缀）；不是这个形态的原样返回。"""
    s = str(child_session_id or "")
    return s[len(_CHILD_PREFIX):] if s.startswith(_CHILD_PREFIX) else s


def _json_fn_ok(cur):
    """这个连接上 JSON 函数能不能用（json_extract）：老版本的 SQLite 没把它编进来。"""
    try:
        cur.execute("select json_extract('{}', '$.a')")
        return True
    except sqlite3.Error:
        return False


def _read(sid, query):
    """在只读连接上跑一次查询，query(cur, tables) 的返回值就是结果。库打不开、表没建、查询出错都
    记一条日志并返回 None——调用方当「读不到」办。路径走 file URL：工具目录里可能有空格和中文。"""
    p = db_path(sid)
    if not p:
        return None
    con = None
    try:
        con = sqlite3.connect(Path(os.path.abspath(p)).as_uri() + "?mode=ro",
                              uri=True, timeout=_QUERY_TIMEOUT_S)
        cur = con.cursor()
        tables = {r[0] for r in cur.execute(
            "select name from sqlite_master where type in ('table', 'view')").fetchall()}
        return query(cur, tables)
    except sqlite3.Error as e:
        log.warning("读 ZCode 会话库里的子代理事实失败，当读不到办：%s（%s）", p, e)
        return None
    except Exception:
        log.warning("读 ZCode 会话库里的子代理事实失败，当读不到办：%s", p, exc_info=True)
        return None
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def _int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _text(v):
    """块里的文本字段：字符串原样，别的（结构化的工具输出）转成 JSON 文本。"""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    try:
        return json.dumps(v, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(v)


def _first_line(v):
    return str(v or "").strip().split("\n")[0]


# ---------------------------------------------------------------- 父会话：调用块 → 事实


def _handback_body(text):
    """前台子代理的回执是一段交付说明加缩进的报告正文，末尾另起两样不是报告的东西：续派说明那一行与
    用量块。目录与卡片要的是报告本身。"""
    s = str(text or "")
    if "The report follows:" not in s:
        return s
    return re.sub(r"(?m)^  ?", "", _RE_RECEIPT_TAIL.sub("", _RE_HANDBACK.sub("", s))).strip()


def _result_fact(call, state, at):
    """调用块的终态 → 回执事实。后台的启动确认也是 completed：它不是终态，由投影按形态认出来跳过。"""
    is_error = state.get("status") == "error"
    raw = state.get("error") if is_error else state.get("output")
    text = _text(raw)
    f = {"kind": "result", "tid": call["tid"], "text": text[:_MAX_RECEIPT],
         "is_error": bool(is_error), "ts": at}
    if call["kind"] == "send":
        # 续派成没成不用从回执文本里认：没出错就是续上了，目标就是 input.to
        if not is_error and _looks_id(call["to"]):
            f.update(kind="send_result", resumed=call["to"], ok=True)
    else:
        f["text"] = _handback_body(text)[:_MAX_RECEIPT]
    return f


def _tool_facts(part):
    """一个调用块 → 派发（或续派）事实，已到终态的再带一条回执事实；与子代理无关的块没有事实。"""
    name = part.get("tool")
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    inp = state.get("input") if isinstance(state.get("input"), dict) else {}
    t = state.get("time") if isinstance(state.get("time"), dict) else {}
    tid = str(part.get("callID") or "")
    if not tid:
        return []
    at0 = _int(t.get("start")) or _int(part.get("_at"))
    at1 = _int(t.get("end")) or _int(t.get("start")) or _int(part.get("_at"))
    if name in _DISPATCH_TOOLS:
        meta = part.get("metadata") if isinstance(part.get("metadata"), dict) else {}
        prompt = str(inp.get("prompt") or "").strip()
        call = {"kind": "dispatch", "tid": tid,
                "type": str(inp.get("subagent_type") or inp.get("agent_type") or _DEFAULT_TYPE),
                "desc": (str(inp.get("description") or "").strip() or _first_line(prompt))[:_MAX_BRIEF],
                "prompt1": _first_line(prompt)[:60],
                "bg": bool(meta.get("background")), "ts": at0,
                "aid": str(meta.get("agentId") or ""),
                "child": str(meta.get("childSessionId") or "")}
    elif name == "SendMessage":
        call = {"kind": "send", "tid": tid, "to": str(inp.get("to") or "").strip(),
                "msg1": _first_line(inp.get("message"))[:60], "ts": at0}
    else:
        return []
    out = [call]
    if state.get("status") in ("completed", "error"):
        out.append(_result_fact(call, state, at1))
    return out


def _unescape(text):
    """基座拼通知时把 & < > 转成了实体（引号原样），这里只把这三个转回来，与它的转义一一对应。不用通用的
    HTML 反转义：那是一张与基座无关的实体表，还会把截断处残缺的片段（&amp，分号被截掉了）也解掉，替
    原文补全。&amp; 放最后：原文里的 &lt; 被基座转成 &amp;lt;，先还原它才能原样回到 &lt;。"""
    s = str(text or "")
    for ent, ch in _ENTITIES:
        s = s.replace(ent, ch)
    return s


def _tag(body, tag):
    """通知里一个标签的正文。收尾标签找不到就取到末尾：通知太长时基座从中间截断，末尾补一行 [truncated]。"""
    mm = re.search(r"<%s>(.*?)(?:</%s>|$)" % (tag, tag), body, re.S)
    if not mm:
        return ""
    return re.sub(r"\n\[truncated\]\s*$", "", mm.group(1)).strip()


def _notify_facts(text, at):
    """通知回合的输入文本 → 每个子代理一条通知事实（几个子代理一起停下时并进同一条消息）。status 原样记：
    parked 是中间态（它自己还有后台工作），定不定终态由投影判。"""
    out = []
    for m in _RE_NOTIFY.finditer(str(text or "")):
        body = m.group(1)
        # summary 那一栏基座写的是「某某已结束」的套话；目录与卡片要的是结论
        out.append({"kind": "notify", "tid": _tag(body, "tool-use-id"), "task_id": _tag(body, "task-id"),
                    "status": _tag(body, "status"),
                    "summary": _unescape(_tag(body, "result") or _tag(body, "summary"))[:_MAX_BRIEF],
                    "ts": at})
    return out


def _part_facts(part):
    if not isinstance(part, dict):
        return []
    typ = part.get("type")
    if typ == "tool":
        return _tool_facts(part)
    if typ == "text" and part.get("_notify_round"):
        return _notify_facts(part.get("text"), _int(part.get("_at")))
    return []


def _notify_round(mdata):
    """这个块所属的消息是不是通知回合——基座合成的那种：role 是 user、类别是 background_notification。
    父模型在正文里照抄一段通知 XML、用户原话里引用一段，都不在这种消息底下。"""
    try:
        m = json.loads(mdata)
    except (TypeError, ValueError):
        return False
    if not isinstance(m, dict):
        return False
    sem = m.get("semantics") if isinstance(m.get("semantics"), dict) else {}
    return m.get("role") == "user" and sem.get("kind") == _NOTIFY_KIND


class ParentFacts(object):
    """父会话里与子代理有关的块 → 事实表。产物与 collect_main_facts 给转写行算出来的同形、同序，
    投影不必区分事实是谁给的。

    首次读全量；之后只读上次之后新写或被改过的块（基座每次保存块都刷新它的 time_updated）。
    一个块的事实在表里的位置固定：派发事实先占位，块到终态时回执事实才入表——所以表只增、
    已有的序号不动。回退之后被退掉的那一轮里的派发不算数：回退记录一变就整表重读。
    """

    def __init__(self, sid, session_id):
        self.sid = str(sid or "")
        self.session_id = str(session_id or "")
        self.facts = []        # 事实表，按出现序；每条带序号 i
        self._slots = {}       # 块号 → {事实类别: [表里的下标…]}
        self._next = 0         # 序号发号器
        self._wm = 0           # 已经读到的块更新时刻（毫秒）
        self._struct = None    # 上次读到的结构签名（回退记录、消息数、块数）
        self._revisions = 0    # 整表重读的次数（探针与测试看它有没有反复重读）

    def links(self):
        """调用号 → 代理号：从块上的结构化身份来，投影拿它把还没回执的派发认到代理上。"""
        return {f["tid"]: f["aid"] for f in self.facts
                if f.get("kind") == "dispatch" and f.get("aid")}

    def refresh(self, force=False):
        """吸收库里的新事实。返回 (事实表, 这次有没有读到东西)；库读不到时给上一份、False。"""
        got = _read(self.sid, lambda cur, tables: self._collect(cur, tables, force))
        if got is None:
            return self.facts, False
        rows, rebuild = got
        if rebuild:
            self.facts, self._slots, self._next = [], {}, 0
        touched = False
        wm = 0 if rebuild else self._wm
        for pid, mid, pseq, tc, tu, data, mdata in rows:
            try:
                part = json.loads(data)
            except ValueError:
                continue
            if not isinstance(part, dict):
                continue
            part["_at"] = _int(tc)          # 通知块的时刻取它落库的那一刻（文本块自己不带）
            part["_notify_round"] = _notify_round(mdata)
            facts = _part_facts(part)
            if facts and self._place(pid, facts):
                touched = True
            wm = max(wm, _int(tu))
        self._wm = wm
        self._revisions += 1 if rebuild else 0
        return self.facts, (rebuild or touched)

    def _collect(self, cur, tables, force):
        """一次连接里读完：先看结构签名定「接着读」还是「重读」，再取相关块（连它们所属的消息一起取，
        认通知要用）。"""
        if "part" not in tables or "message" not in tables:
            return [], True
        revert = self._revert(cur, tables)
        n_msg = cur.execute("select count(*) from message where session_id = ?",
                            (self.session_id,)).fetchone()[0]
        n_part = cur.execute("select count(*) from part where session_id = ?",
                             (self.session_id,)).fetchone()[0]
        struct = (revert or "", n_msg, n_part)
        old = self._struct
        # 墙钟比水位还早（回拨了）：之后落的块，时刻可能比水位小，按时刻的增量取不回它们。整表重读，
        # 读到墙钟追上水位为止——回拨多大就重读多久，比漏掉一条完成通知便宜
        rewound = self._wm - _now_ms() > _CLOCK_REWIND_MS
        rebuild = (force or old is None or old[0] != struct[0]
                   or n_msg < old[1] or n_part < old[2] or rewound)
        has_tu = "time_updated" in {r[1] for r in cur.execute("pragma table_info(part)")}
        active = None
        if rebuild:
            ids = [r[0] for r in cur.execute(
                "select id from message where session_id = ? order by sequence, time_created, id",
                (self.session_id,)).fetchall()]
            chain = _active_chain([{"id": i} for i in ids], revert)
            active = {m["id"] for m in chain}
        sql = ("select p.id, p.message_id, p.sequence, p.time_created, "
               + ("p.time_updated" if has_tu else "0")
               + ", p.data, m.data from part p join message m on m.id = p.message_id"
               " where p.session_id = ?")
        args = [self.session_id]
        if rebuild or not has_tu:
            # 整表读（或库老得没有块更新时刻、只能每次整表读）：先在库里粗筛，别把正文块都读回来
            if _json_fn_ok(cur):
                sql += (" and (json_extract(case when json_valid(p.data) then p.data else '{}' end,"
                        " '$.type') = 'tool' or p.data like ?)")
                args.append(_GATE_NOTIFY)
            else:
                sql += " and (" + " or ".join("p.data like ?" for _ in _GATES) + ")"
                args += list(_GATES)
        else:
            sql += " and p.time_updated >= ?"
            args.append(self._wm)
        # 按落库先后排，不按块上的时刻：时刻是基座进程的墙钟，回拨之后落的块可能比早先的还早，
        # 按时刻排会把「派发 → 通知」排反。行号只随插入走，保存块不改它
        sql += " order by p.rowid"
        rows = cur.execute(sql, args).fetchall()
        self._struct = struct
        return ([r for r in rows if active is None or r[1] in active], rebuild)

    def _revert(self, cur, tables):
        """这条会话的回退记录（库里的 JSON 文本解析成字典）；没有、读不出都是 None。"""
        if "session" not in tables or "revert" not in {
                r[1] for r in cur.execute("pragma table_info(session)")}:
            return None
        row = cur.execute("select revert from session where id = ?", (self.session_id,)).fetchone()
        try:
            v = json.loads(row[0]) if row and row[0] else None
        except ValueError:
            return None
        return v if isinstance(v, dict) else None

    def _place(self, pid, facts):
        """把一个块的事实落进表：已有的按类别对位、原地更新（序号不动）；多出来的接在表尾。
        返回这次有没有改动。有没有改动看事实的内容，不看块的更新时刻——增量查询带着等号，
        上一批末尾的块会再被取回来一次，按时刻判会每拍都报「有变化」。"""
        slot = self._slots.setdefault(pid, {})
        by_kind = {}
        for f in facts:
            by_kind.setdefault(f["kind"], []).append(f)
        changed = False
        for kind, lst in by_kind.items():
            idxs = slot.setdefault(kind, [])
            for j, f in enumerate(lst):
                if j < len(idxs):
                    old = self.facts[idxs[j]]
                    if any(old.get(k) != v for k, v in f.items()):
                        old.update(f)
                        changed = True
                else:
                    f["i"] = self._next
                    self._next += 1
                    idxs.append(len(self.facts))
                    self.facts.append(f)
                    changed = True
        return changed


# ---------------------------------------------------------------- 子会话：清单、尾探、过程行


def children(sid, session_id):
    """这条基座会话派出的子会话，按派出先后。每条：id（子会话号）、agent_id（代理号）、title
    （派给它的那句话）、created / updated（毫秒；updated 是它最后一次有消息或块落库的时刻）、
    turns（已经收尾的回合数——在跑的回合不算）。没有子会话返回空列表；库读不到返回 None——
    调用方据此留住上一份读到的，别把还在目录上的子代理抹掉。"""
    if not session_id:
        return []

    def q(cur, tables):
        if "session" not in tables:
            return []
        cols = {r[1] for r in cur.execute("pragma table_info(session)")}
        sql = "select id, title, time_created, time_updated from session where parent_id = ?"
        if "task_type" in cols:
            sql += " and task_type = ?"
            args = [session_id, _CHILD_TYPE]
        else:
            args = [session_id]
        out = [{"id": r[0], "agent_id": agent_id_of(r[0]), "title": r[1] or "",
                "created": _int(r[2]), "updated": _int(r[3]), "turns": 0}
               for r in cur.execute(sql + " order by time_created", args).fetchall()]
        if "turn_usage" in tables:
            counts = _turn_counts(cur, [it["id"] for it in out])
            for it in out:
                it["turns"] = counts.get(it["id"], 0)
        return out
    return _read(sid, q)


def _turn_counts(cur, ids):
    """这些子会话各自已经收尾的回合数，一条查询问一批。turn_usage 上没有会话号的索引，逐个子会话去数
    就是逐个全表扫——这个清单每两秒要列一次。"""
    out = {}
    for k in range(0, len(ids), _TURN_BATCH):
        batch = list(ids[k:k + _TURN_BATCH])
        sql = ("select session_id, count(*) from turn_usage where session_id in ("
               + ",".join("?" * len(batch)) + ") group by session_id")
        for sid, n in cur.execute(sql, batch).fetchall():
            out[sid] = int(n)
    return out


def _turns(sid, session_id):
    """子会话已经收尾的回合，按开跑先后。每条：id、user（那一回合的用户消息号）、status、
    started / completed（毫秒）、tokens、tool_n、cancel（是不是用户叫停的）。"""

    def q(cur, tables):
        if "turn_usage" not in tables:
            return []
        cols = {r[1] for r in cur.execute("pragma table_info(turn_usage)")}
        pick = [c for c in ("turn_id", "user_message_id", "status", "started_at", "completed_at",
                            "computed_total_tokens", "tool_call_count", "cancelled_by_user") if c in cols]
        out = []
        for r in cur.execute("select " + ", ".join(pick) + " from turn_usage where session_id = ?"
                             + " order by started_at", (session_id,)).fetchall():
            d = dict(zip(pick, r))
            out.append({"id": d.get("turn_id") or "", "user": d.get("user_message_id") or "",
                        "status": str(d.get("status") or ""), "started": _int(d.get("started_at")),
                        "completed": _int(d.get("completed_at")), "tokens": _int(d.get("computed_total_tokens")),
                        "tool_n": _int(d.get("tool_call_count")),
                        "cancel": bool(d.get("cancelled_by_user"))})
        return out
    return _read(sid, q) or []


def _obj(text):
    """库里的 JSON 文本 → 字典；解析不出、不是字典都是 None。"""
    try:
        v = json.loads(text) if isinstance(text, str) else text
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def _child_msgs(sid, child_session_id):
    """子会话的消息与块，按库里的顺序；读不到返回 None。每条消息带库里 data 的原字段，另给 kind、
    policy（与主会话回放用的是同一套判法）、parts（只取文本、思考、工具三类块，各带库里的号与
    创建时刻）。这里自己读、不经主会话那个读口：那个口读出来就截到回放上限（窗格里的长输出要
    全文），读不到又只给空列表、与「还没有消息」分不开。"""
    def q(cur, tables):
        if "message" not in tables or "part" not in tables:
            return []
        order = "order by sequence, time_created, id"
        parts = {}
        for pid, mid, tc, data in cur.execute(
                "select id, message_id, time_created, data from part where session_id = ? " + order,
                (child_session_id,)).fetchall():
            d = _obj(data)
            if d is None or d.get("type") not in _PART_TYPES:
                continue
            parts.setdefault(mid, []).append(dict(d, _id=pid, _at=_int(tc)))
        out = []
        for mid, seq, tc, tu, data in cur.execute(
                "select id, sequence, time_created, time_updated, data from message "
                "where session_id = ? " + order, (child_session_id,)).fetchall():
            d = _obj(data)
            if d is None:
                continue
            m = dict(d, id=mid, sequence=seq, time_created=_int(tc), time_updated=_int(tu),
                     parts=parts.get(mid, []))
            sem = m.get("semantics") if isinstance(m.get("semantics"), dict) else {}
            m["kind"] = sem.get("kind")
            m["policy"] = _policy(m)
            out.append(m)
        return out
    return _read(sid, q)


def _visible(msgs):
    """子会话里进得了窗格的消息：派给它的那句话（首轮与续派同一形态）与它的可见回复。"""
    return [m for m in msgs if m.get("policy") in ("user", "assistant")
            or (m.get("role") == "user" and m.get("kind") == _NOTIFY_KIND)]


def _is_cancelled(t):
    return bool(t.get("cancel")) or "cancel" in str(t.get("status") or "").lower()


def _end_by_turn(out, t):
    """回合收尾了：按收尾的状态定终局。结论原文由调用方按情形补。"""
    out["terminal"] = True
    out["endedAt"] = t.get("completed") or t.get("started") or 0
    if _is_cancelled(t):
        out["status"] = "stopped"
    elif t.get("status") == "completed":
        out["status"] = "done"
    else:
        out["status"] = "err"
    return out


def _has_tool(m):
    return any(p.get("type") == "tool" for p in m.get("parts") or [])


def _error_text(err):
    data = err.get("data") if isinstance(err.get("data"), dict) else {}
    return _text(err.get("message") or data.get("message") or data.get("error")
                 or data.get("detail") or err.get("name") or "")


def _reply_text(msgs, turn):
    """一个回合里最后那条回复的正文。回合从开跑时刻起、到下一句派给它的话为止；那一回合
    自己的那句话按回合记下的用户消息号认（回合先开跑、那句话才落库，两者差着几十毫秒，
    按时刻分会把它当成下一句）。"""
    texts = []
    started = _int((turn or {}).get("started"))
    origin = (turn or {}).get("user")
    for m in msgs:
        at = _int(m.get("time_created"))
        if m.get("role") == "user":
            if m.get("id") == origin or (not origin and at < started):
                continue
            if at >= started - _TURN_SLACK_MS:
                break               # 下一句派话：上一轮到此为止，后面的话不是它的结论
            continue
        if at < started - _TURN_SLACK_MS:
            continue
        body = "\n".join(p.get("text") or "" for p in m.get("parts") or []
                         if p.get("type") == "text").strip()
        if body:
            texts.append(body)
    return texts[-1] if texts else ""


def child_outcome(sid, child_session_id, updated_ms=0):
    """子会话的终局，形状同旧转写的尾探（terminal / status / summary / endedAt / lastActive /
    tokens / toolN）。回合是否收尾只认 turn_usage 有没有那一行——基座在回合收尾时才写它；
    最后一句话派下去还没有收尾行就是在跑。读不到、还没回过话：不终局。"""
    out = {"terminal": False, "status": "", "summary": "", "endedAt": 0,
           "lastActive": _int(updated_ms), "tokens": 0, "toolN": 0}
    turns = _turns(sid, child_session_id)
    out["tokens"] = sum(t["tokens"] for t in turns)
    out["toolN"] = sum(t["tool_n"] for t in turns)
    msgs = _child_msgs(sid, child_session_id)
    if not msgs:
        return out                # 还没回过话，或者库这会儿读不到：都不终局
    msgs = _visible(msgs)
    if not msgs or not turns:
        return out
    last = msgs[-1]
    if last.get("role") == "user":
        if last.get("kind") != "user_prompt":
            return out            # 通知回合刚起、还没回话：这一轮在跑
        t = next((x for x in reversed(turns) if x["user"] == last.get("id")), None)
        return _end_by_turn(out, t) if t is not None else out
    t = turns[-1]
    if not t.get("completed") or t["completed"] < _int(last.get("time_updated")) - _TURN_SLACK_MS:
        return out                # 回合没收尾：带工具是在干活，纯文本是等收尾
    err = last.get("error")
    if isinstance(err, dict) and err:
        out["terminal"] = True
        out["status"] = "stopped" if _RE_CANCEL.search(str(err.get("name") or "")) else "err"
        out["summary"] = _error_text(err)[:_MAX_BRIEF]
        out["endedAt"] = t.get("completed") or 0
        return out
    if t.get("status") != "completed":
        return _end_by_turn(out, t)
    if _has_tool(last):
        return out                # 回合记完了、回复却还带着工具：等下一步落库
    out.update(terminal=True, status="done", summary=_reply_text(msgs, t)[:_MAX_BRIEF],
               endedAt=t.get("completed") or 0)
    return out


# ---------------------------------------------------------------- 子会话 → 旧转写同构的行

def _iso(ms):
    """epoch 毫秒 → 转写行用的 ISO-8601（Z 结尾）。"""
    import datetime
    ms = _int(ms)
    if ms <= 0:
        return ""
    dt = datetime.datetime.fromtimestamp(ms // 1000, tz=datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (ms % 1000)


def _model_of(m):
    pid, mid = m.get("providerId"), m.get("modelId")
    return "%s/%s" % (pid, mid) if pid and mid else str(mid or "")


def _part_at(p, m):
    t = p.get("time") if isinstance(p.get("time"), dict) else {}
    return _int(t.get("start")) or _int(p.get("_at")) or _int(m.get("time_created"))


def _user_prompt_row(m):
    body = "\n".join(p.get("text") or "" for p in m.get("parts") or [] if p.get("type") == "text")
    return {"uuid": "u:" + str(m.get("id")), "at": _int(m.get("time_created")), "rank": 0,
            "row": {"type": "user", "uuid": "u:" + str(m.get("id")), "timestamp": _iso(m.get("time_created")),
                    "message": {"role": "user", "content": body}}}


def _state_time(p):
    """工具块开跑与收完的时刻在它的 state 里（文本块与思考块才把 time 放在块顶层）。"""
    state = p.get("state") if isinstance(p.get("state"), dict) else {}
    t = state.get("time") if isinstance(state.get("time"), dict) else {}
    return _int(t.get("start")), _int(t.get("end"))


def _tool_rows(m, p):
    """一个工具块最多两行：调用一行（块一落库就有，那时状态还是待执行），结果一行（到终态才有）。
    调用行的时刻固定取块的创建时刻，不取开跑时刻：并行调用的块谁先开跑不一定，等它开跑了再改时刻，
    已经写出去的行序就变了。"""
    state = p.get("state") if isinstance(p.get("state"), dict) else {}
    cid = str(p.get("callID") or "")
    if not cid:
        return []
    model = _model_of(m)
    pid = str(p.get("_id"))
    at_call = _int(p.get("_at")) or _int(m.get("time_created"))
    rows = []
    if isinstance(state.get("input"), dict):
        rows.append({"uuid": "c:" + pid, "at": at_call, "rank": 1, "row": {
            "type": "assistant", "uuid": "c:" + pid, "timestamp": _iso(at_call),
            "message": {"role": "assistant", "model": model, "content": [
                {"type": "tool_use", "id": cid, "name": p.get("tool") or "",
                 "input": state.get("input")}]}}})
    if state.get("status") in ("completed", "error"):
        is_error = state.get("status") == "error"
        _, end = _state_time(p)
        at_end = end or _int(p.get("_at")) or at_call
        rows.append({"uuid": "r:" + pid, "at": at_end, "rank": 2, "row": {
            "type": "user", "uuid": "r:" + pid, "timestamp": _iso(at_end),
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": cid,
                 "content": _text(state.get("error") if is_error else state.get("output")),
                 "is_error": bool(is_error)}]}}})
    return rows


def _message_rows(m):
    """子会话的一条消息 → 行。只给模型看的合成行（环境提示、可用技能）不产；通知回合的输入
    以「<」起头——子投影认得：它开新的一轮、不落成一行。"""
    role, kind = m.get("role"), m.get("kind")
    if role == "user" and kind == "user_prompt" and m.get("policy") == "user":
        return [_user_prompt_row(m)]
    if role == "user" and kind == "background_notification":
        body = "\n".join(p.get("text") or "" for p in m.get("parts") or [] if p.get("type") == "text")
        return [{"uuid": "n:" + str(m.get("id")), "at": _int(m.get("time_created")), "rank": 0,
                 "row": {"type": "user", "uuid": "n:" + str(m.get("id")),
                         "timestamp": _iso(m.get("time_created")),
                         "message": {"role": "user", "content": body}}}]
    if role != "assistant" or kind != "assistant_response":
        return []
    out = []
    for p in m.get("parts") or []:
        typ = p.get("type")
        if typ == "tool":
            out.extend(_tool_rows(m, p))
            continue
        if typ not in ("text", "reasoning"):
            continue
        body = str(p.get("text") or "")
        if not body.strip():
            continue
        uid = "a:" + str(p.get("_id"))
        at = _part_at(p, m)
        block = {"type": "thinking", "thinking": body} if typ == "reasoning" else {"type": "text", "text": body}
        out.append({"uuid": uid, "at": at, "rank": 1, "row": {
            "type": "assistant", "uuid": uid, "timestamp": _iso(at),
            "message": {"role": "assistant", "model": _model_of(m), "content": [block]}}})
    return out


def _turn_rows(msgs, turns):
    """收尾的回合各一行结论。被用户叫停的那一轮也留一行（不算出错）：窗格冷建时读到它才知道
    这一轮已经停了，否则一直画成在跑。"""
    out = []
    for t in turns:
        if not t.get("completed"):
            continue
        done = t.get("status") == "completed"
        uid = "t:" + str(t.get("id") or t.get("user"))
        row = {"type": "result", "uuid": uid, "timestamp": _iso(t.get("completed")),
               "result": _reply_text(msgs, t) if done else "",
               "is_error": not done and not _is_cancelled(t),
               "usage": {"total_tokens": t.get("tokens") or 0, "tool_uses": t.get("tool_n") or 0}}
        if not done:
            row["result"] = STOPPED_FINAL if _is_cancelled(t) else TURN_FAILED_FINAL
        out.append({"uuid": uid, "at": t.get("completed"), "rank": 3, "row": row})
    return out


def child_rows(sid, child_session_id):
    """子会话到目前为止的过程，按发生先后排成旧转写同构的行。行的 uuid 取自库里消息与块的号，
    所以重排只往后长：已经写出去的行不会变，新的接在后面。库读不到返回 None（调用方下一拍再来）。"""
    msgs = _child_msgs(sid, child_session_id)
    if msgs is None:
        return None
    msgs = _visible(msgs)
    if not msgs:
        return []
    turns = _turns(sid, child_session_id)
    out = []
    for m in msgs:
        for item in _message_rows(m):
            item["seq"] = (_int(m.get("sequence")), _int(m.get("time_created")), item["rank"], item["uuid"])
            out.append(item)
    for item in _turn_rows(msgs, turns):
        item["seq"] = (10 ** 12, item["at"], item["rank"], item["uuid"])
        out.append(item)
    out.sort(key=lambda x: (x["at"],) + x["seq"][0:1] + x["seq"][2:])
    return [x["row"] for x in out]


# ---------------------------------------------------------------- 物化文件

_lock = threading.Lock()
# 路径 → {"size": 字节数, "uuids": [各行的 uuid…]}：进程内记着，省得每次重读文件。每条是一个子代理全部行的
# uuid，所以不能只增不减——文件删了的由 reap 清，watcher 定期调
_files = {}


def _dir_of(sid):
    """会话目录；会话号不合规（拼不得路径）时 None。"""
    try:
        from .zcode_launch_cfg import session_dir
        return session_dir(sid)
    except (ValueError, TypeError):
        return None


def materialized_path(sid, agent_id):
    """子会话过程行的物化文件：会话目录下的 fc-subagents/agent-<代理号>.jsonl。会话号或代理号
    不合规（拼不得路径）返回 None。"""
    if not _looks_id(agent_id):
        return None
    d = _dir_of(sid)
    return os.path.join(d, SUBDIR, "agent-" + agent_id + ".jsonl") if d else None


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _load(path):
    """读物化文件现有的行：字节数与各行 uuid（解析不了的行记 None，占着位）。"""
    st = {"size": 0, "uuids": []}
    try:
        with open(path, "rb") as f:
            blob = f.read()
    except OSError:
        return st
    st["size"] = len(blob)
    for raw in blob.decode("utf-8", errors="replace").split("\n"):
        raw = raw.strip()
        if not raw:
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            o = None
        st["uuids"].append(o.get("uuid") if isinstance(o, dict) else None)
    return st


def _known(path):
    """这个文件进程内记着的样子；没记过、文件已经不在了、或字节数对不上（被别处动过），按它现在的样子重认。"""
    st = _files.get(path)
    if st is None or st["size"] != _size(path):
        st = _files[path] = _load(path)
    return st


def _write(path, st, rows):
    """往物化文件尾上追加几行。返回写进去的行数（没写进去是 0：文件被别的东西占着之类）。"""
    blob = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "ab") as f:
            f.write(blob)
    except OSError:
        log.warning("子会话的过程行没写进物化文件：%s", path, exc_info=True)
        return 0
    st["size"] = _size(path) or (st["size"] + len(blob))
    st["uuids"].extend(r.get("uuid") for r in rows)
    return len(rows)


def _catch_up(path, st, rows):
    """文件里已有的行得是库给出的前缀才接着往后写。返回 (这次新写的行数, 结果)：ok 对得上、文件与
    库一致（没有要补的行也算）；diverged 对不上，得换代；failed 有要补的行却没写进去——下一拍再来。"""
    have = st["uuids"]
    if have and [r.get("uuid") for r in rows[:len(have)]] != have:
        return 0, "diverged"
    new = rows[len(have):]
    if not new:
        return 0, "ok"
    return len(new), "ok" if _write(path, st, new) else "failed"


def _rotate(sid, agent_id, rows):
    """文件里已有的行与库里对不上了（子会话的消息被删过——基座自己不这么干）：旧文件不再动，
    另起一代新文件从头写。投影按 uuid 去重，换代不会画出重复的行。"""
    d = _dir_of(sid)
    if not d:
        return None, 0, False
    for n in range(2, 100):
        path = os.path.join(d, SUBDIR, "agent-%s.%d.jsonl" % (agent_id, n))
        n_new, res = _catch_up(path, _known(path), rows)
        if res == "failed":
            return None, 0, False
        if res == "ok":
            return path, n_new, True
    return None, 0, False


def sync(sid, child):
    """把子会话到目前为止的过程行同步进物化文件（只往后追加）。返回 (路径, 这次新写的行数, 同步成没成)。
    成了 = 库读到了、文件与库一致——调用方据此决定这一拍之后还要不要再来：没成的（库瞬断、文件被占）
    下一拍重来，别把「最后一次变化」漏掉。子会话还没有可写的行时路径是 None，同步仍算成。

    行在锁里算：HTTP 线程（订阅时刻）与 watcher 各算一份的话，先算的那份后拿到锁，会和已经写进去的
    新前缀对不上，白白换一代文件。"""
    aid = str((child or {}).get("agent_id") or "")
    path = materialized_path(sid, aid)
    if path is None:
        return None, 0, False
    with _lock:
        rows = child_rows(sid, (child or {}).get("id"))
        if rows is None:
            return None, 0, False           # 库这会儿读不到：不算同步过
        if not rows:
            return None, 0, True
        n_new, res = _catch_up(path, _known(path), rows)
        if res == "failed":
            return None, 0, False
        if res == "diverged":
            return _rotate(sid, aid, rows)
        return path, n_new, True


def materialize(sid, child):
    """同步之后给出 (路径, 这次新写的行数)；没写进去（还没有行、库读不到、文件写不了、代理号拼不得
    路径）返回 None。"""
    path, n_new, ok = sync(sid, child)
    return (path, n_new) if ok and path else None


def reap():
    """丢掉文件已经不在的那些记录。会话删了之后没人再来问它的物化文件，那份行清单却会一直占着——
    一个几千行的子代理是上百 KB。返回清了几条。"""
    with _lock:
        gone = [p for p in _files if _size(p) is None]
        for p in gone:
            _files.pop(p, None)
    return len(gone)


def forget(sid=None):
    """丢掉物化文件的进程内记录。会话删了之后调（带会话号只丢它那一份），测试重置环境也用它。"""
    with _lock:
        if sid is None:
            _files.clear()
            return
        for p in [p for p in _files if os.sep + sid + os.sep in p]:
            _files.pop(p, None)
