# -*- coding: utf-8 -*-
"""ZCode 的事件 → 本工程既有信封：翻译层。

app-server 把会话里发生的事推成 session/event（信封 {eventId, sessionId, turnId?, seq,
timestamp, type, payload}）；本工程的投影、机器人与团队回显读的是 CLI stream-json 的
那一套帧。这里只换形状：不认识会话对象、不做 IO，单线程调用（协议客户端的读线程）。

输出按发生序排成一条队列，drain 取走，四路：
  emit    数据信封——调用方直接交给会话的事件出口。kind 为 event 的是合成的 CLI 帧
          （assistant / user / result / system），其余是 raw、sysnote 这类现成的信封
  act     会话动作——开回合、按停止或出错收尾、子代理与后台命令的起止登记。这些信封
          必须由会话方法发：回合号、忙闲状态、后台登记都在那些方法里
  stream  逐字流式帧 (事件, 毫秒)——形状同 CLI 的 stream_event.event，只推进投影
  sub     子代理投影行 (agentId, 转写行)

定稿帧全靠这里攒：ZCode 运行时不发助手消息的定稿事件，思考只有增量、定稿消息里没有思考。
"""
import json
import re
import threading
import time
from collections import deque

CH_EMIT = "emit"
CH_ACT = "act"
CH_STREAM = "stream"
CH_SUB = "sub"

# 只有主循环的请求才算主窗：标题生成、压缩摘要、子代理的请求各走各的，不进主窗的
# 定稿与上下文读数
MAIN_TURN = "main_turn"

# 后台任务与子代理的终态（在飞的才 hold）
_DONE_STATUSES = ("completed", "failed", "timed_out", "cancelled", "canceled",
                  "spawn_error", "lost", "killed", "stopped", "interrupted")
_STOPPED_STATUSES = ("killed", "cancelled", "canceled", "stopped", "interrupted")

# 压缩时间线的进行中状态；completed 是压成了，failed / interrupted 是没压成，skipped 是没压
# （自动压缩看着还不到线）
_COMPACT_ACTIVE = ("started", "retrying")
_COMPACT_FAILED = ("failed", "interrupted", "cancelled", "canceled")
# 压缩没成时基座写在时间线上的原因是一张记号表，也有的是一句原话（用户叫停那一拍写的是
# "Model request was cancelled."，不是核心错误的写的是错误消息本身）。记号换成人话，原话照带
_COMPACT_FAIL_WORDS = {
    "api_error": "摘要请求失败",
    "prompt_too_long": "要压缩的内容放不进摘要请求",
    "no_summary": "没拿到摘要",
    "not_enough_messages": "要压缩的消息太少",
    "hook_failed": "压缩前的钩子失败",
    "relink_failed": "压缩后重新接续失败",
    "cancelled": "被取消",
    "unknown": "原因不明",
}

_SYSNOTE_MAX = 8000
_BRIEF_MAX = 200
_SEEN_MAX = 4096
_NOTIF_MAX = 512


def _int(v):
    """用量字段的整数；缺省与零一律 0，读不了抛 ValueError（调用方据此整段不带）。"""
    if v is None or v is False or v == "":
        return 0
    return int(v)


def snake_usage(u):
    """ZCode 的用量（驼峰）→ CLI 的用量（蛇形）。读不出、全零返回 None（调用方不带这个键）。

    ZCode 的 inputTokens 是**总输入**（普通输入 + 缓存读 + 缓存写），cacheReadTokens /
    cacheWriteTokens 是它的拆分、不是另加的；CLI 的 input_tokens 不含缓存，下游按
    「input + cache_read + cache_creation」还原输入侧——这里不把缓存减掉，输入侧会被
    算两遍，容量读数假满。"""
    if not isinstance(u, dict):
        return None
    try:
        i = _int(u.get("inputTokens"))
        cr = _int(u.get("cacheReadTokens"))
        cw = _int(u.get("cacheWriteTokens"))
        ot = _int(u.get("outputTokens"))
    except (TypeError, ValueError):
        return None
    if not (i or cr or cw or ot):
        return None
    return {"input_tokens": max(0, i - cr - cw),
            "cache_read_input_tokens": cr,
            "cache_creation_input_tokens": cw,
            "output_tokens": ot}


# 基座记的「供应方/模型名」：供应方是本工程给 ZCode 建的 provider，前缀加方案的路由标签
# （zcode_launch_cfg.provider_id）
_PROVIDER_ID_RE = re.compile(r"fc-[0-9A-Za-z_-]{1,64}/(?=[^/])")


def model_ref(p):
    """providerId/modelId——基座记「选的是哪个模型」的写法，只拿来跟基座比「会话此刻的模型与它
    存着的是不是同一个」（sel_ref）。缺一头返回空串。它不是给界面的名字：界面与转写里
    一律是模型名本身（bare_model）。"""
    pid, mid = p.get("providerId"), p.get("modelId")
    return "%s/%s" % (pid, mid) if pid and mid else ""


def bare_model(ref):
    """模型名本身：基座的「供应方/模型名」写法（fc-<方案标签>/glm-5.3-flash）取斜杠后面那一段，
    其余形态原样（CLI 时代实报的名字、用户手填的名字）。供应方标识是本工程的内部记号，
    用户没给它起过名字——给界面的模型名（模型芯片、下拉、会话列表、容量卡、子代理面板）与
    落盘的转写里都只有模型名；这个模型属于哪个方案由会话选的方案定，不从名字上看。"""
    s = str(ref or "")
    m = _PROVIDER_ID_RE.match(s)
    return s[m.end():] if m else s


def sel_ref(x):
    """模型选择的归一化写法，用来比「会话此刻的模型」与「要用的模型」是不是同一个：
    对象取 providerId/modelId，字符串原样。"""
    if isinstance(x, dict):
        return model_ref(x)
    return str(x or "").strip()


def strip_agent_id(sid):
    """子会话号 → 代理号（sess_subagent_agent_<号>）；不是这个形态的原样返回。"""
    s = str(sid or "")
    return s[len("sess_subagent_"):] if s.startswith("sess_subagent_") else s


def _iso(ms):
    """epoch 毫秒 → 转写行用的 ISO-8601（Z 结尾）。"""
    try:
        ms = int(ms)
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms // 1000)) + ".%03dZ" % (ms % 1000)
    except (TypeError, ValueError):
        return ""


def _tag(name, text):
    m = re.search(r"<%s>(.*?)</%s>" % (name, name), text or "", re.S)
    return m.group(1) if m else ""


def parse_task_notifications(text):
    """后台任务完成通知的正文 → {task-id: {status, result, tokens, tool_uses}}。

    通知回合的输入里带着每个子代理的结论。app-server 不推子会话的事件，这是父流上
    唯一能拿到结论原文的地方——随后到的 subagent_stopped 只有元数据。"""
    out = {}
    for m in re.finditer(r"<task-notification>(.*?)</task-notification>",
                         str(text or ""), re.S):
        body = m.group(1)
        tid = _tag("task-id", body).strip()
        if not tid:
            continue
        usage = _tag("usage", body)

        def _n(name):
            try:
                return _int(_tag(name, usage))
            except (TypeError, ValueError):
                return 0
        out[tid] = {"status": _tag("status", body).strip(),
                    "result": _tag("result", body).strip(),
                    "tokens": _n("subagent_tokens"),
                    "tool_uses": _n("tool_uses")}
    return out


class _Block(object):
    """一条助手消息里流出来的一个块。idx 是交给投影的块序号，at0 / at1 是首末片的毫秒，
    sent 是这个工具的调用帧发没发过。"""
    __slots__ = ("idx", "kind", "buf", "cid", "at0", "at1", "sent")

    def __init__(self, idx, kind, at0, cid=None):
        self.idx, self.kind, self.cid = idx, kind, cid
        self.buf = ""
        self.at0, self.at1 = at0, 0
        self.sent = False


class _Assembler(object):
    """一条条助手消息的流式切块、工具登记与定稿合成。主会话与子会话各持一个。

    三个出口：on_frame(事件, 毫秒) 逐字流式帧；on_tools(tool_use 块的列表) 工具调用帧；
    on_text(块列表, timing) 正文与思考的定稿帧。"""

    def __init__(self, on_frame=None, on_tools=None, on_text=None):
        self.on_frame, self.on_tools, self.on_text = on_frame, on_tools, on_text
        self._clear(None)

    def _clear(self, msg_id):
        self.msg_id = msg_id
        self.blocks, self.cur, self.tools = [], None, {}
        self.next_idx = 0
        self.content = ""          # 最近一次定稿给的全文
        self.text_done = True      # 这条消息的正文定稿了；手上没有消息时也算定稿
        self.stream_done = False   # 这条消息不再有流式片段
        self.held = False          # 排上执行早于定稿的工具帧压着没发

    def begin(self, msg_id, ts):
        """开始一条新的助手消息。上一条没等到定稿事件的，用它已经流出来的片段就地定稿
        ——新消息一开始，旧的块表就作废了。"""
        if not self.text_done:
            self.complete(self.content, ts)
        self._clear(msg_id)
        self.text_done = False
        self._frame({"type": "message_start"}, ts)

    def stream(self, p, ts):
        """一条 model.streaming。

        带边界的通道（start / text_start / finish）照边界走。app-server 把边界帧全滤掉了，
        只剩带片段的几种，靠三条推断切块：换了 assistantMessageId 是新的一条消息；思考与
        正文互换是换了块；工具入参一来文本块就到头，之后再来正文另起一块。"""
        k = p.get("kind")
        mid = p.get("assistantMessageId")
        if k == "start" or self.stream_done or (mid is not None and mid != self.msg_id):
            self.begin(mid, ts)
        d = p.get("delta")
        if k == "text_delta":
            b = self._open("text", ts)
            if d:
                b.buf += d
                self._frame({"type": "content_block_delta", "index": b.idx,
                             "delta": {"text": d}}, ts)
        elif k == "reasoning_delta":
            b = self._open("reasoning", ts)
            if d:
                b.buf += d
                self._frame({"type": "content_block_delta", "index": b.idx,
                             "delta": {"thinking": d}}, ts)
        elif k in ("text_start", "reasoning_start"):
            self._open("text" if k == "text_start" else "reasoning", ts)
        elif k in ("text_end", "reasoning_end"):
            self.close(ts)
        elif k == "tool_input_start":
            self.close(ts)
            self._tool(p.get("toolCallId"), p.get("toolName"), ts)
        elif k == "tool_input_delta":
            t = self.tools.get(p.get("toolCallId"))
            if t is not None and d:
                t["raw"] += d
        elif k == "tool_input_end":
            self._join_input(p.get("toolCallId"))
        elif k == "tool_call":
            self.close(ts)
            self._tool(p.get("toolCallId"), p.get("toolName"), ts)["input"] = p.get("input")
        elif k == "finish":
            self.close(ts)
            self.stream_done = True

    def close(self, ts):
        """开着的那个块到此为止。"""
        b, self.cur = self.cur, None
        if b is None:
            return
        b.at1 = ts
        if b.kind != "tool":
            self._frame({"type": "content_block_stop", "index": b.idx}, ts)

    def scheduled(self, cid, name, inp, ts):
        """工具排上执行 → 还没发过的工具调用（tool_use 块的列表；空表 = 现在没有要发的）。

        入参已经在 tool_call 给过的，这里的 input 可能被省掉（只留 inputRef），所以只在
        手上还没有时才取这里的。

        这一步的思考 / 正文逐字流出过、定稿帧还没发：工具帧压到定稿帧之后再发（complete 末尾）。
        「工具排上执行」的事件可能早于这一步的输出完成，照到达顺序发的话日志里工具帧排在
        正文帧前面——重放出来是工具行在正文前，与实时逐字看到的（正文在前）对不上。"""
        t = self._tool(cid, name, ts)
        if not isinstance(t.get("input"), dict):
            t["input"] = inp if isinstance(inp, dict) else self._join_input(cid)
        t["ready"] = True       # 排上执行过：入参到这里才齐
        if self.text_waiting():
            self.held = True     # 压到这一步的定稿帧之后（complete 末尾）
            return []
        return self.tools_frame()

    def text_waiting(self):
        """这一步有逐字流出过的思考 / 正文块，定稿帧还没发。"""
        return not self.text_done and any(b.kind != "tool" for b in self.blocks)

    def tools_frame(self, ready_only=False):
        """还没发过的工具调用。ready_only 只取排上执行过的：定稿补发压着的那一步时用——
        同一条消息里还没排上执行的工具入参可能还没拼齐，照旧等它自己的排上执行。"""
        out = []
        for b in self.blocks:
            t = self.tools.get(b.cid) or {}
            if b.kind != "tool" or b.sent or (ready_only and not t.get("ready")):
                continue
            b.sent = True
            inp = t.get("input")
            out.append({"type": "tool_use", "id": b.cid,
                        "name": t.get("name") or "",
                        "input": inp if isinstance(inp, dict) else {}})
        return out

    def release_held(self):
        """压着没发的工具帧交出来（排上执行早于定稿的那一步）：定稿时发，回合被取消时也发——
        取消没有定稿事件，不交出来的话这一步的工具行就没了。"""
        if not self.held:
            return []
        self.held = False
        return self.tools_frame(ready_only=True)

    def complete(self, content, ts):
        """这条消息定稿（model_complete）：思考与正文落成一帧，工具留给排上执行那一刻；
        排上执行早于定稿的那一步，工具帧紧跟着正文帧补发。

        思考只有增量，用流出来的片段拼。正文只有一块时以定稿给的全文为准——流式片段
        被滤掉或合批迟到的话，累加的会缺。块序 = 片段流出来的顺序：投影按这个顺序把
        定稿块认回到逐字流出时建的那一行上，换了序就另起一行。"""
        self.close(ts)
        self.content = content or ""
        texts = [b for b in self.blocks if b.kind == "text"]
        whole = self.content if (len(texts) == 1 and self.content.strip()) else None
        out, timing = [], {}
        for b in self.blocks:
            if b.kind == "reasoning":
                piece = {"type": "thinking", "thinking": b.buf}
            elif b.kind == "text":
                piece = {"type": "text", "text": whole if whole is not None else b.buf}
            else:
                continue
            text = piece.get("thinking") if b.kind == "reasoning" else piece["text"]
            if not text.strip():
                continue          # 整块空白的不落行，与投影的口径一致
            timing[str(len(out))] = [b.at0, b.at1 or b.at0]
            out.append(piece)
        if not out and self.content.strip():
            out = [{"type": "text", "text": self.content}]     # 一个片段都没流出来
        if out:
            self.on_text(out, timing)
        self.text_done = True
        self.stream_done = True
        tools = self.release_held()
        if tools:
            self.on_tools(tools, True)      # 第二个参数：这一帧是压着补发的，跟正文帧是同一个事件

    def _open(self, kind, ts):
        """接着写 kind 这一块：开着的正是它就续写，否则先把开着的收掉再开一块。"""
        if self.cur is not None and self.cur.kind == kind:
            return self.cur
        self.close(ts)
        b = _Block(self.next_idx, kind, ts)
        self.next_idx += 1
        self.blocks.append(b)
        self.cur = b
        self._frame({"type": "content_block_start", "index": b.idx,
                     "content_block": {"type": "thinking" if kind == "reasoning" else "text"}}, ts)
        return b

    def _tool(self, cid, name, ts):
        """登记一个工具调用：块表里占一个块（块序号与 CLI 对齐），它的行等调用帧再建。"""
        t = self.tools.get(cid)
        if t is not None:
            if name and not t.get("name"):
                t["name"] = name
            return t
        b = _Block(self.next_idx, "tool", ts, cid)
        self.next_idx += 1
        self.blocks.append(b)
        t = self.tools[cid] = {"name": name or "", "input": None, "raw": ""}
        return t

    def _join_input(self, cid):
        """没有 tool_call 时，用入参的流式片段拼出入参；拼不出返回空对象。"""
        t = self.tools.get(cid) or {}
        try:
            inp = json.loads(t.get("raw") or "")
        except ValueError:
            inp = None
        return inp if isinstance(inp, dict) else {}

    def _frame(self, ev, ts):
        if self.on_frame:
            self.on_frame(ev, ts)


class ZcodeTranslator(object):
    """一个会话的事件流 → 本工程的信封。feed 喂一条事件信封，on_event 喂协议客户端的
    一条通知，drain 取走输出 [(通道, 载荷), …]。"""

    def __init__(self, session_id=None):
        self.parent_sid = session_id
        self._q = []
        self._seen, self._seen_set = deque(), set()
        self.child_agents = {}       # 子会话号 → 代理号
        self.subs = {}               # 代理号 → 子会话的翻译器
        self.notifs = {}             # task-id → 通知里带来的结论
        self.cur_model = ""
        self.last_ctx_window = 0     # 最近一次主循环请求的上下文窗口
        self._compact = None         # 压缩状态机：None / open（进行中）/ closed（这一次收完尾了）
        self._compact_op = None      # 状态机此刻记的是哪一次压缩（时间线事件带的 operationId）
        self._bg_seen = set()
        self._steer_wait = {}        # 还没被吸收的插话：待处理输入号 → (回合号, 全文)——回合收场 / 下一个回合开场时没吸收的按丢弃收尾
        self._steer_lock = threading.Lock()   # 这张表两个线程都会动：协议读线程（事件）与会话线程（收场兜底）
        self._reset_turn()

    # ---- 取走输出 ----
    def drain(self):
        q, self._q = self._q, []
        return q

    def _put(self, ch, payload):
        self._q.append((ch, payload))

    def bind(self, session_id):
        """会话号定下来之后认下父会话（此前的子会话分流拿不到依据时靠首条事件认）。"""
        if session_id:
            self.parent_sid = session_id

    # ---- 入口 ----
    def on_event(self, method, params):
        """协议客户端的读线程递来的一条通知。"""
        p = params if isinstance(params, dict) else {}
        if method == "session/event":
            self.feed(p)              # 子会话的分流在 feed 里做
            return
        if p.get("sessionId") and self.parent_sid and p["sessionId"] != self.parent_sid:
            return                    # 同一进程里别的会话的通知
        if method == "state.updated":
            # 回合终态事件到达时活动锁还没释放，紧接着发下一条会被拒；这个状态才是
            # 「可以发下一条」的边界
            reason = str(p.get("reason") or "")
            if reason in ("prompt_completed", "prompt_failed"):
                self._put(CH_ACT, ("idle", reason))
        elif method == "session/lifecycle/changed":
            state = str(p.get("state") or "")
            if state in ("unloaded", "stopping", "faulted"):
                self._put(CH_ACT, ("lifecycle", state, p.get("lastError")))

    def raw_line(self, line):
        """stdout 上不是 JSON 的一行。"""
        self._put(CH_EMIT, {"kind": "raw", "text": str(line)})

    def feed(self, obj):
        """一条事件信封。先分流再翻译：镜像不进主窗，子会话的事件另走一路。"""
        if not isinstance(obj, dict):
            return
        sid = obj.get("sessionId")
        if self.parent_sid is None and sid:
            self.parent_sid = sid
        p = obj.get("payload")
        p = p if isinstance(p, dict) else {}
        if p.get("source") == "subagent":
            return                    # 镜像：子代理的工具事件在父流上的影子
        if sid and self.parent_sid and sid != self.parent_sid:
            self._child(sid).feed(obj)
            return
        if not self._first_time(obj.get("eventId")):
            return
        h = self._MAIN.get(obj.get("type"))
        if h is not None:
            h(self, p, obj)

    def _first_time(self, eid):
        """这条事件没见过。镜像事件的 seq 恒 0，不能靠序号判重；集合有界。"""
        if not isinstance(eid, str) or not eid:
            return True
        if eid in self._seen_set:
            return False
        self._seen.append(eid)
        self._seen_set.add(eid)
        if len(self._seen) > _SEEN_MAX:
            self._seen_set.discard(self._seen.popleft())
        return True

    def _child(self, sid):
        aid = self.child_agents.get(sid) or strip_agent_id(sid)
        tr = self.subs.get(aid)
        if tr is None:
            tr = self.subs[aid] = _SubTranslator(aid, self)
        return tr

    def _reset_turn(self):
        self.cur_turn = None
        self.ctrl_turns = set()     # 控制轮的号：它们的起止都不建回合
        self.turn_t0 = 0
        self.first_delta_at = None
        self.last_usage = None
        self.usage_pending = False  # 这一步的用量还没随哪一帧带出去
        self.asr = self._new_assembler()

    def _new_assembler(self):
        def _frame(ev, ts):
            if ev["type"] == "content_block_delta" and self.first_delta_at is None:
                self.first_delta_at = ts
            self._put(CH_STREAM, (ev, ts))
        return _Assembler(on_frame=_frame, on_tools=self._tools_frame, on_text=self._text_frame)

    # ---- 回合 ----
    def _on_turn_started(self, p, o):
        tid = o.get("turnId")
        if p.get("executionKind") == "controlOnly":
            # 切模型这类控制轮不许算作工作中。记成一个集合：两个控制轮交错时各记各的，
            # 只记最后一个的话前一个的终态会被当成普通回合收口
            self.ctrl_turns.add(tid)
            if len(self.ctrl_turns) > _SEEN_MAX:
                self.ctrl_turns.clear()
            return
        # 来源标记只挂在运行时合成的用户消息上（inputSource、backgroundSource：后台通知、
        # 子代理回话、续接、回退…），带后台来源的回合是后台任务完成叫醒的，输入同样是通知而
        # 不是用户说的。inputVisibility 不算来源：它只说这条输入不进模型可见的消息，用户亲手
        # 发的维护命令（/compact）就只带它——发送路径已经画过气泡，这里不回显、来源照实记用户。
        # 没带来源标记、内容本身就是任务通知的（后台回合的另一种形态）照旧当合成的
        from_bg = bool(p.get("backgroundSource")
                       or (p.get("originMeta") or {}).get("backgroundSource"))
        text = str(p.get("input") or "")
        found = parse_task_notifications(text) if text else {}
        synthetic = bool(p.get("inputSource") or found or from_bg)
        origin = "backgroundResult" if synthetic else "userInput"
        self.cur_turn = tid
        self.turn_t0 = p.get("executionStartedAt") or o.get("timestamp") or 0
        self.first_delta_at = None
        self.asr = self._new_assembler()
        for env in self._drop_waiting_steers():   # 先于开场动作发：上一个回合迟到的终态没清掉的，信封还归它
            self._put(CH_EMIT, env)
        self._put(CH_ACT, ("turn_start", origin))
        if synthetic and text:
            for k in found:
                self.notifs[k] = found[k]
            while len(self.notifs) > _NOTIF_MAX:
                self.notifs.pop(next(iter(self.notifs)))
            self._put(CH_EMIT, {"kind": "sysnote", "text": text.strip()[:_SYSNOTE_MAX]})

    def _is_control_turn(self, tid):
        """这一帧属于某个控制轮：它的终态（成了或者败了）都不进会话，认下就从集合里摘掉。"""
        if not tid or tid not in self.ctrl_turns:
            return False
        self.ctrl_turns.discard(tid)
        return True

    def _on_turn_completed(self, p, o):
        tid = o.get("turnId")
        if self._is_control_turn(tid):
            return
        if self.cur_turn and tid and tid != self.cur_turn:
            return                    # 迟到的旧回合终态
        ts = o.get("timestamp") or 0
        self.asr.close(ts)
        for env in self._drop_waiting_steers(tid):   # 先于收口帧：信封还归这一回合
            self._put(CH_EMIT, env)
        rt = str(p.get("resultType") or "success")
        if rt == "cancelled":
            # 取消不是出错：不留 result 帧（带了会让回合头先翻出错再翻已停止）；逐字流出来的
            # 正文留给回合收口封口，只把压着的工具帧发出去
            tools = self.asr.release_held()
            if tools:
                self._tools_frame(tools)
            self._put(CH_ACT, ("turn_stopped",))
            return
        self._settle(ts)
        # 出错的回合多半没有回应文本，原因写在 resultType 上
        response = p.get("response") or ""
        brief = response if rt == "success" else (response or "回合未正常结束（%s）" % rt)
        res = {"type": "result", "is_error": rt != "success",
               "result": brief, "duration_ms": p.get("duration")}
        u = snake_usage(p.get("usage"))
        if u:
            res["usage"] = u
        self._add_window(res)
        if rt == "success":
            self._put(CH_EMIT, {"kind": "event", "data": res})
        else:
            self._put(CH_ACT, ("turn_failed", brief, res))

    def _on_turn_failed(self, p, o):
        if self._is_control_turn(o.get("turnId")):
            return                    # 控制轮失败也不收口：会话那头没有对应的回合
        err = p.get("error") if isinstance(p.get("error"), dict) else {}
        brief = str(err.get("message") or err.get("underlyingErrorMessage") or "回合失败")
        ts = o.get("timestamp") or 0
        self.asr.close(ts)
        for env in self._drop_waiting_steers(o.get("turnId")):
            self._put(CH_EMIT, env)
        self._settle(ts)
        res = {"type": "result", "is_error": True, "result": brief[:2000],
               "duration_ms": max(0, int(ts - (self.turn_t0 or ts)))}
        self._add_window(res)
        self._put(CH_ACT, ("turn_failed", brief[:2000], res))

    def _settle(self, ts):
        """回合终态前的保险：定稿事件没来的块就地定稿，没等到排上执行的工具补发调用帧。"""
        if not self.asr.text_done:
            self.asr.complete(self.asr.content, ts)
        tools = self.asr.tools_frame()
        if tools:
            self._tools_frame(tools)

    def _add_window(self, res):
        """result 帧带上窗口实报：下游的窗口判定读它。取主循环请求报的窗口，不取进程级
        result 行的 projection.contextWindow（那是个默认值，与模型真实窗口无关）。"""
        if self.first_delta_at is not None and self.turn_t0:
            # 没见到 turn.started 就来了片段时没有起点：拿纪元当起点会算出个天文数字
            res["ttft_stream_ms"] = max(0, int(self.first_delta_at - self.turn_t0))
        if self.cur_model and self.last_ctx_window:
            res["modelUsage"] = {self.cur_model: {"contextWindow": self.last_ctx_window}}

    # ---- 流式、定稿 ----
    def _on_model_streaming(self, p, o):
        tid = o.get("turnId")
        if self.cur_turn and tid and tid != self.cur_turn:
            return                    # 旧回合迟到的片段：不许记到新回合的行上
        self.asr.stream(p, o.get("timestamp") or 0)

    def _text_frame(self, content, timing):
        msg = {"role": "assistant", "model": self.cur_model, "content": content}
        u = snake_usage(self.last_usage)
        if u:
            msg["usage"] = u
        self.usage_pending = False       # 这一步的用量随正文帧走了，后面的工具帧不再带
        self._put(CH_EMIT, {"kind": "event", "data": {"type": "assistant", "message": msg},
                            "timing": timing})

    def _tools_frame(self, content, held=False):
        # tool_use 只出现在这一帧里：正文帧再带一次，投影就建出第二张工具卡。
        # held（压着补发的那一帧）主窗用不上：这里的投影不按帧去重
        msg = {"role": "assistant", "model": self.cur_model, "content": content}
        # 只给了工具调用的一步没有正文帧（定稿的正文是空的、也没流出思考片段）。用量不挂在
        # 这一帧上就没了，下游的上下文读数要等下一步出了正文才跟上，滞后一步。工具排上
        # 执行的帧晚于这一步的定稿，挂的是这一步自己的用量
        if self.usage_pending:
            u = snake_usage(self.last_usage)
            if u:
                msg["usage"] = u
            self.usage_pending = False
        self._put(CH_EMIT, {"kind": "event", "data": {"type": "assistant", "message": msg}})

    # ---- 工具 ----
    def _on_tool_updated(self, p, o):
        k = p.get("kind")
        cid = p.get("toolCallId")
        if not cid:
            return                    # batch 汇总没有单个调用
        if k == "scheduled":
            tools = self.asr.scheduled(cid, p.get("toolName"), p.get("input"),
                                       o.get("timestamp") or 0)
            if tools:
                self._tools_frame(tools)
        elif k in ("result", "error"):
            self._flush_pending_tools(cid)
            if k == "result":
                r = p.get("result") if isinstance(p.get("result"), dict) else {}
                self._tool_result(cid, r.get("content") if r.get("content") is not None else "", False)
            else:
                e = p.get("error") if isinstance(p.get("error"), dict) else {}
                self._tool_result(cid, str(e.get("message") or "工具执行出错"), True)

    def _flush_pending_tools(self, cid):
        """结果到了、调用帧还没发：先补调用帧，否则结果没有行可落。两种情形——排上执行的事件
        丢了；或者排上执行早于定稿、帧压着等定稿，而工具结果比定稿还先到（只读工具执行快，
        约一成的步骤是这样）。后一种工具帧仍排在正文帧前面：重放出来工具行在说明文字之前，
        内容不缺不重，只是行序与实时逐字看到的不一样。"""
        if cid in self.asr.tools:
            tools = self.asr.tools_frame()
            if tools:
                self._tools_frame(tools)

    def _tool_result(self, cid, content, is_error):
        self._put(CH_EMIT, {"kind": "event", "data": {"type": "user", "message": {
            "role": "user", "content": [{"type": "tool_result", "tool_use_id": cid,
                                         "content": content, "is_error": bool(is_error)}]}}})

    def _on_permission(self, p, o):
        # 被拒的工具不会再有结果事件，这里不补一条出错的结果，它的行永远停在运行中
        if p.get("decision") == "deny" and p.get("toolCallId"):
            cid = p.get("toolCallId")
            self._flush_pending_tools(cid)
            self._tool_result(cid, "Permission denied: %s" % (p.get("reason") or ""), True)

    # ---- session.updated：没有子类型字段，按载荷的形状分派 ----
    def _on_updated(self, p, o):
        if "stopReason" in p and "usage" in p:
            self._on_model_complete(p, o)
        elif "modelSelection" in p:
            self._set_model(model_ref(p["modelSelection"]), switched=True)
            self._note_window(p.get("contextWindow"))
        elif "agentId" in p and "childSessionId" in p:
            self._on_subagent(p, o)
        elif "taskKind" in p and "taskId" in p:
            self._on_bg_task(p, o)
        elif self._is_compact(p):
            self._on_compact(p)
        elif p.get("querySource") == MAIN_TURN and "providerId" in p:
            self._set_model(model_ref(p))
        elif p.get("type") == "compact_boundary" and "content" in p:
            self._on_compact({})

    @staticmethod
    def _is_compact(p):
        # 微压缩（只清旧的工具结果、不做摘要）不算：落一条「已压缩」的分割线会误导人。
        # 认形状，不认 display：基座给别的时间线（换模型、目标校验、会话分叉）也用同一个 display，
        # 按它认会把换一次模型也画成「已压缩」、把读数清零。压缩的时间线带 operationId（基座的
        # schema 里必填，别的那几种没有它），写边界带 boundaryId。时间线类型（timelineType）
        # 只在库里的 part 上有，推出来的载荷不带它
        return bool("operationId" in p or "boundaryId" in p or "compactBoundary" in p)

    def _on_model_complete(self, p, o):
        if p.get("querySource") != MAIN_TURN:
            return                    # 标题生成、压缩摘要的请求不进主窗
        self.last_usage = p.get("usage")
        self.usage_pending = True     # 这一步的用量等正文帧或工具帧带出去
        self._note_window(p.get("contextWindow"))
        self.asr.complete(p.get("content") or "", o.get("timestamp") or 0)

    def _note_window(self, w):
        if isinstance(w, int) and w > 0:
            self.last_ctx_window = w

    def _on_session_created(self, p, o):
        self._note_window(p.get("contextWindow"))

    # ---- 插话 ----
    def _on_steer_queued(self, p, o):
        """基座收下了一条插话、排给当前回合吸收。条目只按事件出、不按命令的应答出：应答与
        这条事件谁先到没有保证，按应答出会重画。"""
        pid = str(p.get("pendingInputId") or "")
        text = str(p.get("input") or "")
        if not pid:
            return
        with self._steer_lock:
            self._steer_wait[pid] = (o.get("turnId") or "", text)
            while len(self._steer_wait) > _NOTIF_MAX:
                self._steer_wait.pop(next(iter(self._steer_wait)))
        self._put(CH_EMIT, {"kind": "steer", "state": "queued", "id": pid,
                            "text": text[:_SYSNOTE_MAX], "mid": ""})

    def _on_steer_drained(self, p, o):
        """当前回合吸收了插话（下一步就带着它去问模型）：逐条翻成「已插入」。连发几条时基座
        每条各发一件事，这里对 drainedInputs 里的每一条都出，不依赖事件的条数。"""
        for item in p.get("drainedInputs") or []:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("pendingInputId") or "")
            if not pid:
                continue
            with self._steer_lock:
                got = self._steer_wait.pop(pid, None)
            text = got[1] if got is not None else str(item.get("text") or "")
            self._put(CH_EMIT, {"kind": "steer", "state": "drained", "id": pid,
                                "text": text[:_SYSNOTE_MAX],
                                "mid": str(item.get("messageId") or "")})

    def _drop_waiting_steers(self, turn=None):
        """还没被吸收的插话作废，返回这些信封，由调用方决定怎么发。基座丢弃它们时不发任何事件
        （停止、出错都一样），界面上「等待中」的条目只能由这里翻成「没插入」。回合收场时给了
        turn：只翻这一个回合的——迟到的旧回合终态不进收场那一支，它那些留给下一个回合开场清。
        开场时不给 turn、全清：新回合刚开始，表里留着的都是旧回合的。
        不经本线程的输出队列发：这个方法会话线程也调（不经基座终态的收场兜底），而那个队列
        归协议读线程——从别的线程 drain 它，会把读线程还没取走的输出一并拿走。"""
        out = []
        with self._steer_lock:
            for pid in [k for k, (t, _x) in self._steer_wait.items()
                        if not turn or t == turn or not t]:
                t, text = self._steer_wait.pop(pid)
                out.append({"kind": "steer", "state": "dropped", "id": pid,
                            "text": text[:_SYSNOTE_MAX], "mid": ""})
        return out

    def _set_model(self, model, switched=False):
        """记下此刻的模型；头一次见到或换了才发状态帧。switched：模型是被主动切的，
        另发一条分割线。记下与发出去的都是模型名本身（bare_model）：后面定稿帧行上的
        model、result 帧的 modelUsage 都从这里取，界面上不再有别的写法。"""
        model = bare_model(model)
        if not model:
            return
        old, self.cur_model = self.cur_model, model
        if old == model:
            return
        self._put(CH_EMIT, {"kind": "event",
                            "data": {"type": "system", "message": {"model": model}}})
        if switched and old:
            self._put(CH_EMIT, {"kind": "model_switched", "text": "%s → %s" % (old, model)})

    def _on_compact(self, p):
        """压缩的进行与结束 → CLI 的压缩状态帧。一次压缩只落一条分割线：投影只在「进行中
        被清」的那一刻落线，所以结束先于开始到达（或开始帧没来）就先置进行中再清；而一次
        压缩的收尾有好几条事件（时间线完成、写边界、会话压缩完），第一条之后的全忽略。

        没压成的不算压缩：
        · 自动压缩看着还不到线，只留一条「跳过」的时间线（status=skipped，没有边界）——
          上下文没换，状态帧一帧都不出：出了就是一条假的「已压缩」分割线，会话还会把
          上下文读数清零；
        · 失败、被打断：压缩中已经摆出去了，要收尾（帧上带着 compact=failed，会话据此把
          清掉的读数还原），再说一声没压成；没摆出去过就只说一声。已经收完的那一次又来一条
          失败（同一次压缩的乱序尾巴）不重复说——按时间线事件带的 operationId 认是不是同一次。"""
        status = str(p.get("status") or "")
        if status == "skipped":
            return
        op = p.get("operationId")
        if status in _COMPACT_ACTIVE:
            if self._compact != "open":
                self._compact = "open"
                self._compact_status("compacting")
            self._compact_op = op
            return
        if status in _COMPACT_FAILED:
            if self._compact == "closed" and op in (None, self._compact_op):
                return
            if self._compact == "open":
                self._compact = "closed"
                self._compact_op = op
                self._compact_status("requesting", failed=True)
            self._put(CH_EMIT, {"kind": "sysnote", "text": self._compact_failed_note(p)})
            return
        if self._compact == "closed":
            return
        if self._compact != "open":
            self._compact_status("compacting")      # 没见到开始：先置起来，清的时候才落得下线
        self._compact = "closed"
        if op:
            self._compact_op = op
        self._compact_status("requesting")

    @staticmethod
    def _compact_failed_note(p):
        """压缩没成的那一句：原因在 reason 上——基座的记号换成人话，原话照带；没给原因只有那半句。"""
        why = str(p.get("reason") or "").strip()
        return "上下文压缩没有完成" + ("：" + _COMPACT_FAIL_WORDS.get(why, why) if why else "")

    def _compact_status(self, status, failed=False):
        frame = {"type": "system", "subtype": "status", "status": status}
        if failed:
            frame["compact"] = "failed"
        self._put(CH_EMIT, {"kind": "event", "data": frame})

    # ---- 子代理与后台命令（都只在父流上） ----
    def _on_subagent(self, p, o):
        """子代理形态的 session.updated。在跑还是停下只认载荷里显式的 status（实测：起跑是
        running，停下是 completed / stopped / failed）——不按「载荷里有没有统计或出错原因」猜：
        那是按形状推断，猜错一次就是在跑的被画成结束、停下的被画成在跑。没有 status 的按在跑
        （只见于旧录制）。executionId 一路带出去：停这个子代理的命令要它（stopSubagent）。"""
        aid, csid = p.get("agentId"), p.get("childSessionId")
        tid = str(p.get("parentToolCallId") or "")
        if csid and aid:
            self.child_agents[csid] = aid
        status = str(p.get("status") or "running")
        # 目录的在跑项里另有 waiting / blocked 两种（基座契约）；实测事件载荷没出现过，真出现在这里
        # 按在跑——画成在跑顶多多等目录纠正，画成失败就是「没结束的判成结束」
        if status in ("running", "parked", "waiting", "blocked") or p.get("parked"):
            env = {"kind": "subagent_started", "tid": tid,
                   "agent_type": p.get("agentType") or "Agent",
                   "desc": str(p.get("description") or "")[:_BRIEF_MAX],
                   "bg": bool(p.get("background")), "task_id": aid, "aid": aid,
                   "exec_id": str(p.get("executionId") or "")}
            self._put(CH_ACT, ("subagent_started", env))
        else:
            self._subagent_result(p, aid, tid)

    def _subagent_result(self, p, aid, tid):
        status = str(p.get("status") or "")
        sub = self.subs.get(aid)
        # 结论原文不在本事件里：先取通知里带的，再取子会话流里攒的，最后才是出错原因
        brief = ((self.notifs.get(aid) or {}).get("result")
                 or (sub.last_text if sub is not None else "")
                 or p.get("error") or "")
        try:
            tokens, tool_n = _int(p.get("totalTokens")), _int(p.get("totalToolUseCount"))
        except (TypeError, ValueError):
            tokens = tool_n = 0
        env = {"kind": "subagent_result", "tid": tid, "ok": status == "completed",
               "stopped": status in _STOPPED_STATUSES,
               "brief": str(brief).strip()[:_BRIEF_MAX],
               "tokens": tokens, "tool_n": tool_n,
               "task_id": aid, "aid": aid}
        self._put(CH_ACT, ("subagent_result", env))

    def _on_bg_task(self, p, o):
        if p.get("taskKind") != "bash":
            return                    # 子代理的走 subagent_*，工作流的没有对应
        tid = str(p.get("toolCallId") or p.get("taskId") or "")
        if not tid:
            return
        status = str(p.get("status") or "")
        if status == "running" and "completedAt" not in p:
            if tid in self._bg_seen:
                return
            self._bg_seen.add(tid)
            while len(self._bg_seen) > _NOTIF_MAX:
                self._bg_seen.pop()
            env = {"kind": "bg_shell_started", "tid": tid,
                   "desc": str(p.get("description") or "")[:120],
                   "cmd": str(p.get("command") or "")[:200],
                   "t0": o.get("timestamp") or 0,
                   # 基座给这条后台工作的号（cancelBackgroundWork 认它；tid 是工具调用号）
                   "task_id": str(p.get("taskId") or "")}
            self._put(CH_ACT, ("bg_shell_started", env))
        elif status in _DONE_STATUSES or "completedAt" in p:
            self._bg_seen.discard(tid)
            env = {"kind": "bg_shell_done", "tid": tid,
                   "ok": status == "completed", "stopped": status in _STOPPED_STATUSES,
                   "brief": str(p.get("outputTail") or "")[:_BRIEF_MAX]}
            self._put(CH_ACT, ("bg_shell_done", env))

    # 按事件类型查表；表里没有的（标题、检查点、流恢复锚点、排队的对账、运行时并不发的
    # 消息定稿…）没有对应的信封，丢掉
    _MAIN = {
        "turn.started": _on_turn_started,
        "turn.completed": _on_turn_completed,
        "turn.failed": _on_turn_failed,
        "model.streaming": _on_model_streaming,
        "tool.updated": _on_tool_updated,
        "permission.resolved": _on_permission,
        "session.updated": _on_updated,
        "session.created": _on_session_created,
        "turn.steerQueued": _on_steer_queued,
        "turn.steerDrained": _on_steer_drained,
    }


class _SubTranslator(object):
    """子会话自己的事件流 → 子代理转写行（形状同 CLI 的子代理 jsonl 行，uuid 取事件号天然去重）。
    子投影没有逐字的入口，这里只出定稿。"""

    def __init__(self, agent_id, parent):
        self.aid = agent_id
        self.parent = parent
        self.model = ""
        self.last_text = ""
        self.asr = self._new_assembler()

    def _new_assembler(self):
        return _Assembler(on_tools=self._tools_row, on_text=self._text_row)

    def _row(self, o, **fields):
        fields.setdefault("uuid", o.get("eventId"))
        fields["timestamp"] = _iso(o.get("timestamp"))
        self.parent._put(CH_SUB, (self.aid, fields))

    def _text_row(self, content, timing):
        self._row(self._ev, type="assistant",
                  message={"model": self.model, "content": content})

    def _tools_row(self, content, held=False):
        # held：这一帧跟同一个事件里已经发过的行共用事件号（压到定稿之后补发的那一帧跟的是定稿
        # 事件）。子投影按 uuid 去重，键一样后一行就被当重复的吞掉——工具行没了，接着的结果行
        # 也找不到行可落
        extra = {"uuid": "%s:tools" % (self._ev.get("eventId") or "")} if held else {}
        self._row(self._ev, type="assistant",
                  message={"model": self.model, "content": content}, **extra)

    def feed(self, o):
        t = o.get("type")
        p = o.get("payload")
        p = p if isinstance(p, dict) else {}
        ts = o.get("timestamp") or 0
        self._ev = o
        if t == "turn.started":
            self.asr = self._new_assembler()
            self._row(o, type="user", message={"role": "user", "content": str(p.get("input") or "")})
        elif t == "model.streaming":
            self.asr.stream(p, ts)
        elif t == "tool.updated":
            self._tool(p, ts)
        elif t == "session.updated":
            if "stopReason" in p and p.get("querySource") == "subagent":
                self.asr.complete(p.get("content") or "", ts)
            elif p.get("querySource") == "subagent" and "providerId" in p:
                self.model = bare_model(model_ref(p))
        elif t == "turn.completed":
            rt = str(p.get("resultType") or "success")
            self.asr.close(ts)
            self._release(rt != "cancelled")
            if rt != "cancelled":
                self._finish(o, p.get("response") or "", rt != "success", p.get("usage"))
        elif t == "turn.failed":
            err = p.get("error") if isinstance(p.get("error"), dict) else {}
            self.asr.close(ts)
            self._release(True)
            self._finish(o, str(err.get("message") or "子代理回合失败"), True, None)

    def _release(self, full=True):
        """回合收口：压着的工具帧发出去（排上执行早于定稿的那一步）。full 再把没等到排上执行的
        工具补一行调用——与主窗 _settle 的兜底同款：scheduled 事件丢了（基座异常收口）时子投影
        不该少一张工具卡，入参按已流出的发；两段并成一帧发（同用一个去重键，分开发第二段会被
        子投影按 uuid 当重复吞掉）。取消的回合不补（用户拍板「全部按建议来」维持：对齐主窗
        取消支，取消后补一张永远转圈的卡是误导），取消没有定稿事件，压着的不在这里发就没有了。"""
        tools = self.asr.release_held()
        rest = self.asr.tools_frame() if full else []
        if tools or rest:
            self._tools_row(tools + rest, True)

    def _finish(self, o, text, is_error, usage):
        self.last_text = text
        row = {"type": "result", "result": text, "is_error": bool(is_error)}
        u = snake_usage(usage)
        if u:
            row["usage"] = u
        self._row(o, **row)

    def _tool(self, p, ts):
        k, cid = p.get("kind"), p.get("toolCallId")
        if not cid:
            return
        if k == "scheduled":
            tools = self.asr.scheduled(cid, p.get("toolName"), p.get("input"), ts)
            if tools:
                self._tools_row(tools)
        elif k in ("result", "error"):
            if cid in self.asr.tools:
                tools = self.asr.tools_frame()
                if tools:
                    self._tools_row(tools, True)      # 结果行跟在同一个事件里：工具行的去重键另起
            if k == "result":
                r = p.get("result") if isinstance(p.get("result"), dict) else {}
                content, err = r.get("content") or "", False
            else:
                e = p.get("error") if isinstance(p.get("error"), dict) else {}
                content, err = str(e.get("message") or ""), True
            self._row(self._ev, type="user", message={"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": cid, "content": content,
                 "is_error": err}]})
