# -*- coding: utf-8 -*-
"""澜智网页模型（lanz-v3）的 Anthropic Messages 兼容桥接服务。

在本机 loopback（默认 127.0.0.1:17891）起一个小型 HTTP 服务，把 Anthropic
Messages 请求转成 lanz-v3 任务，再把事件流与模型文本输出里的 <tool_call> 工具
调用回填成 Anthropic 响应——方案只要把 base_url 指到这里，就能经既有的方案路由 /
重试代理直接用网页模型（E-MiniMax-M4 / E-Kimi-K3.1-Pro / E-DeepSeek-V4.1(1214) /
Lanz-Medium）。

会话复用额度 worker 的那一个 LanzClient（同一 SSO 账号不能另开会话，会互踢）：
调用方注入 get_cookie() 返回当前 SSO 会话的 Cookie 头字符串（无会话返回空串），
本服务不自己登录、不重登；会话失效时如实回 401。

安全收口（同 server.py / worker_app.py 的口径）：
  · Host 必须 127.0.0.1[:port] / localhost[:port] / [::1][:port]（拦 DNS rebinding）；
  · 写方法（POST/DELETE…）带 Origin 头时必须与监听端口同源（scheme 得是 http）；
  · 除 /health 外所有请求必须带入口令牌——本服务用的是用户的 SSO 会话，没有令牌
    的本机任意网页不能借道消耗账号额度。令牌是数据目录落盘的桥接令牌
    （gateway.WEB_TOKEN_FILE），方案的密钥就是它；经 `Authorization: Bearer <令牌>`
    或 `x-bridge-token` 头校验。

路由：
  GET  /v1/models          网页模型清单（OpenAI 兼容形状，给「获取模型」探测）
  POST /v1/messages        Anthropic Messages（流式 SSE / 非流式）
  POST /v1/messages/count_tokens  粗略估算（不调上游）
  GET  /health             存活与会话有无（唯一免令牌：只回 ok/running/session_ready）

流式说明：正文边收边发（text_delta 一到就转 Anthropic 增量），带不带工具一样；
带工具时 <tool_call> 块解析出一条就立刻转成 tool_use 块。带工具的短正文
（≤ REFUSAL_MAX_CHARS）先攒着，以便判出拒答时在同一 lanz 会话追问纠正；超长
或出现工具块即转入实时下发（短回答首包延迟仍等于整轮生成时间，长回答首包在
头几秒）。攒稿期间客户端收不到任何字节，另起线程定期写一行 SSE 注释探活，
写失败即停——否则这段时间断开无从感知，还会照常发起追问。
任务创建失败（未登录 401 / 上游可重试错误 502 / 业务性失败 4xx / 内部错误 500）
不论是否带工具、是否流式都回标准 JSON 错误；创建成功之后才发 message_start 与
SSE 响应头，之后的失败以 error 事件收尾。
"""
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler

from src.lanzi import webmodels as wm
from src.lanzi import webprompt as wp

log = logging.getLogger("claude_proxy")


class _AuditLog:
    """桥接关键决策的落盘日志：每轮请求的形状与结果、拒答判定、追问的成败与回落原因。

    根 logger 的文件处理器只收 ERROR，拒答与追问全是 info / warning——不落盘的话，
    「模型罢工、追问没拉回来」这类问题事后无从知道卡在哪一步（续发创建失败？又一条
    拒答？）。只记元数据与拒答的开头几个字，不记 prompt 与回复正文（那是用户的代码
    与对话）。路径由创建方注入；不给或写不进去就静默，日志永远不许影响桥接。"""

    MAX_BYTES = 2 * 1024 * 1024

    def __init__(self, path):
        self._lock = threading.Lock()
        self._handler = None
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            h = RotatingFileHandler(path, maxBytes=self.MAX_BYTES, backupCount=2,
                                    encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            self._handler = h
        except Exception:
            self._handler = None

    def __call__(self, event, **fields):
        h = self._handler
        if h is None:
            return
        try:
            with self._lock:
                h.emit(logging.LogRecord(
                    "lanz.webbridge.audit", logging.INFO, "", 0,
                    json.dumps({"event": event, **fields}, ensure_ascii=False), (), None))
        except Exception:
            pass

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 17891
MAX_BODY_BYTES = 64 * 1024 * 1024
# 攒稿期间的探活间隔：比客户端与重试代理的空闲超时短得多即可，不必频繁
KEEPALIVE_SECS = 15
# 写锁的等待上限：半开连接的 socket 写会阻塞到 handler 超时（120 秒），持锁的那一路不放手时
# 另一路不陪等——超时就置 stop 收手（正常写是毫秒级）
WRITE_LOCK_WAIT_SECS = 3
# 拒绝请求后排空请求体的时限：正常客户端的请求体早就在缓冲区里，一次就读完
DRAIN_TIMEOUT_SECS = 2
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def _split_local_host(value):
    """Host 头是不是本机的三种写法之一（可带端口）→ (主机名小写, 端口字符串或 None)；不是返回 None。
    按 str.lower() 比对、不用忽略大小写的正则：Python 正则的 re.I 是全折叠，localhoſt（长 s）
    也匹配得上 localhost。"""
    m = re.match(r"^(\[[^\]]*\]|[^:]+)(?::(\d+))?$", str(value or "").strip())
    if not m:
        return None
    host = m.group(1).lower()
    if host not in _LOCAL_HOSTS:
        return None
    return host, m.group(2)


def _err_payload(status, message, etype="api_error"):
    return status, {"type": "error", "error": {"type": etype, "message": message}}


def _auth_error(message):
    return _err_payload(401, message, "authentication_error")


def _err_status(e):
    """WebError → 回给请求方的 HTTP 状态：可重试的 502；lanz 回的 4xx 照原样
    （业务性失败重试没用，重试代理只对 429 / 5xx 重试）；其余 500。"""
    if e.retryable:
        return 502
    st = int(getattr(e, "status", 0) or 0)
    return st if 400 <= st < 500 else 500


class _Usage:
    """累计一次请求的用量（多次尝试相加）。"""

    def __init__(self):
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read = 0

    def merge(self, usage):
        self.input_tokens += int(usage.get("input_tokens") or 0)
        self.output_tokens += int(usage.get("output_tokens") or 0)
        self.cache_read += int(usage.get("cache_read") or 0)

    def payload(self):
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cache_read_input_tokens": self.cache_read}


def _flatten_tool_calls(content, tool_calls):
    """请求方明确禁止工具（tool_choice=none）时模型仍输出了 <tool_call> 块：
    把调用还原成可读正文（不产出 tool_use、不把协议标签泄进正文），保证
    stop_reason=end_turn 与抬头一致。"""
    parts = [content] if content else []
    for call in tool_calls:
        args = call["arguments"]
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                pass
        parts.append("调用函数 %s，参数 %s" % (call["name"], json.dumps(args, ensure_ascii=False)))
    return "\n".join(p for p in parts if p)


class _LiveStream:
    """流式应答的事件发射器（Anthropic SSE 事件序）。

    · 文本块实时下发；tools_on=True 时短正文（≤ REFUSAL_MAX_CHARS）先攒着，以便
      整轮判出拒答时丢弃并在同一会话追问；超长或出现工具块即转入实时下发。
    · 工具块在解析器吐出调用时立即发（start → input_json_delta → stop），发之前
      关闭已打开的文本块；tools_on=False（tool_choice=none）时把调用还原成正文
      delta 发进文本块，不产出 tool_use。
    · 工具块之后只剩空白（模型习惯性收个尾换行）不单独成块：先扣着，等非空白
      来了再一起发，收尾时丢弃。
    · stop 置位之后一个字节都不再写：客户端断开（写失败）或宿主作废都走这里。
    """

    def __init__(self, sse, tools_on):
        self.sse = sse
        self.tools_on = bool(tools_on)
        self.stop = False
        self.index = 0
        self.text_open = False
        self.text_any = False
        self.pending = []
        self.pending_len = 0
        self.buffering = bool(tools_on)
        self.emitted_any = False
        self.after_tool = False
        self.ws_held = ""
        # 写流的互斥：事件在处理请求的线程里写，攒稿期间的探活在另一条线程里写，写的是同一个
        # socket——两路各写各的，探活那行注释可能插进一个事件的字节中间，客户端解析出坏事件
        self._wlock = threading.Lock()

    def event(self, etype, obj):
        if not self._wlock.acquire(timeout=WRITE_LOCK_WAIT_SECS):
            self.stop = True
            return
        try:
            if self.stop:
                return
            try:
                self.sse.event(etype, obj)
            except Exception:
                self.stop = True
        finally:
            self._wlock.release()

    def start(self, model):
        self.event("message_start", {
            "type": "message_start",
            "message": {"id": "msg_" + secrets.token_hex(12), "type": "message",
                        "role": "assistant", "model": model, "content": [],
                        "stop_reason": None, "stop_sequence": None,
                        "usage": {"input_tokens": 0, "output_tokens": 0}}})

    def _open_text(self):
        if not self.text_open:
            self.text_open = True
            self.event("content_block_start", {
                "type": "content_block_start", "index": self.index,
                "content_block": {"type": "text", "text": ""}})

    def _close_text(self):
        if self.text_open:
            self.text_open = False
            self.event("content_block_stop", {"type": "content_block_stop",
                                             "index": self.index})
            self.index += 1

    def _emit_text(self, delta):
        if not delta:
            return
        if self.after_tool:
            if not delta.strip():
                self.ws_held += delta
                return
            delta, self.ws_held, self.after_tool = self.ws_held + delta, "", False
        self.text_any = True
        self.emitted_any = True
        self._open_text()
        self.event("content_block_delta", {
            "type": "content_block_delta", "index": self.index,
            "delta": {"type": "text_delta", "text": delta}})

    def flush(self):
        if self.buffering:
            self.buffering = False
            if self.pending:
                self._emit_text("".join(self.pending))
            self.pending, self.pending_len = [], 0

    def on_text(self, delta):
        if not delta:
            return
        if self.buffering:
            self.pending.append(delta)
            self.pending_len += len(delta)
            if self.pending_len > wp.REFUSAL_MAX_CHARS:
                self.flush()
            return
        self._emit_text(delta)

    def on_tool_call(self, call):
        if not self.tools_on:
            extra = _flatten_tool_calls("", [call])
            if extra:
                self._emit_text(("\n" if self.text_any else "") + extra)
            return
        self.flush()
        self._close_text()
        self.emitted_any = True
        self.event("content_block_start", {
            "type": "content_block_start", "index": self.index,
            "content_block": {"type": "tool_use", "id": call["id"],
                              "name": call["name"], "input": {}}})
        self.event("content_block_delta", {
            "type": "content_block_delta", "index": self.index,
            "delta": {"type": "input_json_delta",
                      "partial_json": call["arguments"] or "{}"}})
        self.event("content_block_stop", {"type": "content_block_stop",
                                         "index": self.index})
        self.index += 1
        self.after_tool, self.ws_held = True, ""

    def keepalive(self):
        """攒稿期间写一行 SSE 注释探活（见模块说明）；写失败或等锁超时就置 stop。
        没有 comment 的 writer（测试桩）就不写。"""
        comment = getattr(self.sse, "comment", None)
        if comment is None:
            return
        if not self._wlock.acquire(timeout=WRITE_LOCK_WAIT_SECS):
            self.stop = True
            return
        try:
            if self.stop:
                return
            try:
                comment()
            except Exception:
                self.stop = True
        finally:
            self._wlock.release()

    def discard_pending(self):
        self.pending, self.pending_len = [], 0

    def finish(self, has_tool_calls, usage):
        """收尾：flush 剩余缓冲 → 关闭文本块 → message_delta → message_stop。"""
        self.flush()
        self._close_text()
        self.event("message_delta", {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use" if (self.tools_on and has_tool_calls)
                      else "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": usage.output_tokens,
                      "input_tokens": usage.input_tokens}})
        self.event("message_stop", {"type": "message_stop"})
        self.close()

    def fail(self, message, etype="api_error"):
        self.event("error", {"type": "error", "error": {"type": etype, "message": message}})
        self.close()

    def close(self):
        try:
            self.sse.close()
        except Exception:
            pass


class WebBridge:
    """lanz-v3 → Anthropic Messages 桥接服务（只监听本机 loopback）。"""

    def __init__(self, get_cookie, host=DEFAULT_HOST, port=DEFAULT_PORT,
                 opener_factory=None, token=None, audit_path=None):
        self._get_cookie = get_cookie
        self._host = host
        self._port = port
        self._opener_factory = opener_factory or wm._make_opener
        self._server = None
        self._thread = None
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self.token = str(token or secrets.token_urlsafe(32))
        self._state = {"started_at": None, "requests": 0, "last_model": None,
                       "last_error": None, "start_error": None}
        self._audit = _AuditLog(audit_path)

    # ---- 生命周期 ----
    @property
    def port(self):
        return self._port

    @property
    def running(self):
        return self._server is not None

    def start(self):
        """起服务线程；返回值 True=在跑。端口被占等失败记 start_error 不抛。"""
        with self._lock:
            if self._server is not None:
                return True
            try:
                srv = ThreadingHTTPServer((self._host, self._port), _Handler)
            except OSError as e:
                msg = "桥接端口 %d 不可用：%s" % (self._port, e)
                with self._state_lock:
                    self._state["start_error"] = msg
                log.warning("Lanz 网页模型桥接启动失败：%s", msg)
                return False
            srv.daemon_threads = True
            srv.bridge = self
            self._port = srv.server_address[1]
            with self._state_lock:
                self._state["started_at"] = time.time()
                self._state["start_error"] = None
            self._server = srv
            self._thread = threading.Thread(
                target=srv.serve_forever, kwargs={"poll_interval": 0.2},
                daemon=True, name="lanz-web-bridge")
            self._thread.start()
            log.info("Lanz 网页模型桥接已启动：http://%s:%d/v1", self._host, self._port)
            return True

    def stop(self):
        with self._lock:
            srv, self._server, self._thread = self._server, None, None
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass

    def _note_error(self, msg):
        with self._state_lock:
            self._state["last_error"] = msg

    def _note_request(self, model):
        with self._state_lock:
            self._state["requests"] = int(self._state["requests"]) + 1
            self._state["last_model"] = model

    def _session_ready(self):
        try:
            return bool(self._get_cookie())
        except Exception:
            return False

    def status(self):
        """桥接完整状态（/api/lanzi/status 用，含 last_error / requests）。"""
        with self._state_lock:
            st = dict(self._state)
        return {"running": self.running, "host": self._host, "port": self._port,
                "base_url": "http://%s:%d" % (self._host, self._port),
                "session_ready": self._session_ready(), **st}

    def health(self):
        """免令牌 /health 的最小集合：只答「在不在跑、有没有 SSO 会话」，
        不带 last_error（上游错误片段）、模型名、请求计数等技术细节。"""
        return {"running": self.running, "session_ready": self._session_ready()}

    # ---- 请求入口 ----
    def handle_messages(self, body, send_json, send_sse):
        """处理一条 Anthropic Messages 请求。

        send_json(status, obj) / send_sse() → writer 对象（.event(etype, obj) /
        .close() / .abort()）：响应头一旦发出就不能再回 JSON 错误。"""
        model_req = str(body.get("model") or "").strip()
        resolved = wm.resolve_model(model_req)
        if not resolved:
            return send_json(*_err_payload(
                400, "未知模型：%s；可用模型：%s" % (
                    model_req or "(空)", "、".join(m[0] for m in wm.WEB_MODELS)),
                "invalid_request_error"))
        disp_name, upstream, _ctx = resolved
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return send_json(*_err_payload(400, "messages 不能为空",
                                           "invalid_request_error"))
        cookie = self._get_cookie() or ""
        if not cookie:
            return send_json(*_auth_error(
                "当前没有可用的海康 SSO 会话：请先在「澜智」面板登录/刷新登录后再试"))
        tools = wp.normalize_tools(body.get("tools"))
        tools_on, _forced = wp.normalize_tool_choice(body.get("tool_choice"), tools)
        prompt = wp.build_prompt(messages, body.get("tools"), body.get("tool_choice"),
                                 system=body.get("system"))
        stream = body.get("stream") is True
        self._note_request(disp_name)
        self._audit("request", model=disp_name, stream=stream, tools=tools_on,
                    messages=len(messages), prompt_chars=len(prompt))

        if stream:
            # 流式请求（带不带工具）：正文边收边发；带工具时 <tool_call> 块解析出
            # 一条就立刻转成 tool_use 块。短正文先攒着以保留拒答追问能力。
            return self._stream_live(send_json, send_sse, cookie, upstream,
                                     model_req or disp_name, prompt, tools_on,
                                     body.get("reasoning_mode"))

        # 非流式：整轮跑完（含拒答追问、<tool_call> 解析）再一次性回 JSON。
        return self._buffered(send_json, cookie, upstream, model_req or disp_name,
                              prompt, tools_on, body.get("reasoning_mode"))

    def _buffered(self, send_json, cookie, upstream, model, prompt,
                  tools_on, reasoning_mode=None):
        """非流式路径：整轮跑完（含拒答追问）再一次性回 JSON。创建任务失败
        （未登录 401 / 上游错误 502 / 内部错误 500）回标准 JSON 错误。"""
        opener = self._opener_factory()
        try:
            task = wm.create_task(opener, cookie, prompt, upstream,
                                  reasoning_mode=reasoning_mode)
        except wm.WebAuthError as e:
            self._note_error(str(e))
            return send_json(*_auth_error(str(e)))
        except wm.WebError as e:
            self._note_error(str(e))
            return send_json(*_err_payload(_err_status(e), str(e), "api_error"))
        except Exception as e:
            log.exception("Lanz 网页模型桥接创建任务异常")
            self._note_error(str(e))
            return send_json(*_err_payload(500, "桥接内部错误：%s" % e))
        conv_id = task.get("conversation_id")
        usage = _Usage()
        result = {"content": "", "tool_calls": [], "malformed": 0}
        extra_conv = None      # 追问走了「新建任务」兜底时那个任务的会话，收尾一并删
        err = ""
        stage = "first"        # 流在读第几轮（first / retry / done）：中途出错时审计据此补一条，事后看得出断在哪一轮
        why = ""
        try:
            try:
                content, calls, malformed, u, err = self._consume(
                    opener, cookie, upstream, task, prompt, tools_on, reasoning_mode,
                    conv_id)
                stage = "done"
                usage.merge(u)
                self._audit("turn", model=model, prompt_chars=len(prompt), tools=tools_on,
                            tool_calls=len(calls), malformed=malformed,
                            content_chars=len(content), err=err or None,
                            input_tokens=usage.input_tokens,
                            output_tokens=usage.output_tokens)
                why = self._retry_reason(
                    {"content": content, "tool_calls": calls, "malformed": malformed},
                    None, tools_on, bool(err))
                if why and conv_id:
                    query = (wp.FORMAT_RETRY_QUERY if why == "format"
                             else wp.REFUSAL_RETRY_QUERY)
                    self._audit("retry_begin", why=why, excerpt=content.strip()[:120])
                    t2, cerr = self._create_retry_task(
                        opener, cookie, upstream, conv_id, reasoning_mode, query, prompt)
                    if not t2:
                        self._audit("retry_create_failed", why=why, err=cerr)
                        if cerr.startswith("auth:"):
                            err = cerr     # 追问时会话失效：按鉴权失败回，不回落成第一轮的拒答正文
                    else:
                        if t2.get("fresh"):
                            extra_conv = t2.get("conversation_id")
                        stage = "retry"
                        c2, calls2, mal2, u2, err2 = self._consume(
                            opener, cookie, upstream, t2, query, tools_on,
                            reasoning_mode, conv_id)
                        stage = "done"
                        usage.merge(u2)
                        usable = (not err2 and (calls2
                                                or (c2.strip() and not wp.is_refusal_text(c2))))
                        self._audit("retry_result", why=why, fresh=bool(t2.get("fresh")),
                                    tool_calls=len(calls2), content_chars=len(c2),
                                    err=err2 or None, usable=usable)
                        if usable:
                            content, calls, malformed, err = c2, calls2, mal2, err2
                        else:
                            # 回落成第一轮的回复：事件名与字段同流式路径，事后两条路径对着看
                            self._audit("retry_fallback", why=why,
                                        reason=err2 or "又是一条拒答")
                result = {"content": content, "tool_calls": calls,
                          "malformed": malformed}
            except wm.WebAuthError as e:
                err = "auth:" + str(e)
            except wm.WebError as e:
                err = str(e)
            except Exception as e:
                log.exception("Lanz 网页模型桥接处理异常")
                err = str(e)
        finally:
            # 流没读完就出错的那一轮也留痕（同流式路径的 turn / retry_result）：不然「流断了」
            # 与「拒答没拉回来」事后对不上账
            if stage == "first":
                self._audit("turn", model=model, prompt_chars=len(prompt), tools=tools_on,
                            err="流没读完：" + (err or "未知错误"))
            elif stage == "retry":
                self._audit("retry_result", why=why, fresh=bool(extra_conv),
                            err="追问的流没读完：" + (err or "未知错误"), usable=False)
            for cid in (conv_id, extra_conv):
                if cid:
                    try:
                        wm.delete_conversation(opener, cookie, cid)
                    except Exception:
                        pass

        if err:
            # "auth:" 只是内部分流的记号，不进状态接口
            self._note_error(err[5:] if err.startswith("auth:") else err)
            if err.startswith("auth:"):
                return send_json(*_auth_error(err[5:]))
            # 任务已经建了，上游给出的是错误事件 / 任务未成功：再建一个任务多半还是
            # 这样，按 422 回——回 502 重试代理会无限重建任务烧额度
            return send_json(*_err_payload(422, err, "api_error"))
        content = result["content"] if isinstance(result.get("content"), str) else ""
        tool_calls = result.get("tool_calls") or []
        if not content.strip() and not tool_calls:
            msg = ("澜智返回了无法解析的工具调用格式" if result.get("malformed")
                   else "澜智返回了空回复（事件流中断）")
            self._note_error(msg)
            return send_json(*_err_payload(422, msg))
        if not tools_on and tool_calls:
            # tool_choice=none：不得产出 tool_use（协议与承诺），还原成正文
            content = _flatten_tool_calls(content, tool_calls)
            tool_calls = []
        try:
            return self._emit_json(send_json, model, content, tool_calls, usage)
        except Exception as e:
            self._note_error(str(e))
            return send_json(*_err_payload(500, "下发响应失败：%s" % e))

    def _consume(self, opener, cookie, upstream, task, query, tools_on,
                 reasoning_mode, conversation_id):
        """消费一个已创建任务的 stream，返回 (content, tool_calls, malformed, usage,
        err)。"""
        parser = wp.ToolCallStreamParser()
        usage = {"input_tokens": 0, "output_tokens": 0, "cache_read": 0}
        state = {"final": None, "err": None, "saw_text": False}

        def on_event(ev):
            etype = ev.get("type")
            if etype == "thinking_delta":
                return False
            if etype == "text_delta":
                data = ev.get("data")
                if isinstance(data, str) and data:
                    state["saw_text"] = True
                    parser.feed(data)
            elif etype == "usage":
                # 与流式路径同口径：多次 usage 事件是累加，不是后到的覆盖先到的
                usage["input_tokens"] += int(ev.get("input_tokens") or 0)
                usage["output_tokens"] += int(ev.get("output_tokens") or 0)
                usage["cache_read"] += int(ev.get("cache_read") or 0)
            elif etype == "telemetry_event":
                detail = ev.get("detail")
                if (isinstance(detail, dict) and ev.get("event_type") == "turn"
                        and not usage["input_tokens"] and not usage["output_tokens"]):
                    usage["input_tokens"] = int(detail.get("input_tokens") or 0)
                    usage["output_tokens"] = int(detail.get("output_tokens") or 0)
                    usage["cache_read"] = int(detail.get("cache_read") or 0)
            elif etype == "final_answer":
                state["final"] = ev
                if ev.get("task_status") and ev.get("task_status") != "success":
                    state["err"] = "澜智任务未成功：%s%s" % (
                        ev.get("task_status"),
                        "（%s）" % ev["exit_reason"] if ev.get("exit_reason") else "")
                elif isinstance(ev.get("data"), str) and ev["data"] and not state["saw_text"]:
                    state["saw_text"] = True
                    parser.feed(ev["data"])
            elif etype == "task_done":
                return True
            elif etype == "error":
                state["err"] = str(ev.get("message") or ev.get("detail")
                                   or ev.get("data") or "澜智返回错误事件")
                return True
            return False

        wm.stream_task(opener, cookie, task["task_id"], on_event)
        r = parser.finish()
        return r["content"], r["tool_calls"], r["malformed"], usage, state["err"]

    def _live_on_event(self, parser, usage, state, live):
        """_stream_live 的 lanz 事件回调：把正文喂给解析器、累计用量、记终止条件。"""
        def on_event(ev):
            etype = ev.get("type")
            if etype == "thinking_delta":
                return False
            if etype == "text_delta":
                data = ev.get("data")
                if isinstance(data, str) and data:
                    state["saw_delta"] = True
                    parser.feed(data)
                    return live.stop
            elif etype == "usage":
                usage.merge(ev)
            elif etype == "telemetry_event":
                detail = ev.get("detail")
                if (isinstance(detail, dict) and ev.get("event_type") == "turn"
                        and not usage.input_tokens and not usage.output_tokens):
                    usage.merge(detail)
            elif etype == "final_answer":
                if ev.get("task_status") and ev.get("task_status") != "success":
                    state["err"] = "澜智任务未成功：%s%s" % (
                        ev.get("task_status"),
                        "（%s）" % ev["exit_reason"] if ev.get("exit_reason") else "")
                elif (isinstance(ev.get("data"), str) and ev["data"]
                      and not state["saw_delta"]):
                    # 与 _consume 的 saw_text 同口径：按「喂过正文」判，喂完就置位——
                    # 同一个事件流再发 final_answer 不重复喂（否则正文、甚至 tool_use
                    # 块会出两遍）。纯 <tool_call> 块不触发 on_text，所以不能按
                    # 解析器是否发过正文判。
                    state["saw_delta"] = True
                    parser.feed(ev["data"])
            elif etype == "task_done":
                return True
            elif etype == "error":
                state["err"] = str(ev.get("message") or ev.get("detail")
                                   or ev.get("data") or "澜智返回错误事件")
                return True
            return live.stop
        return on_event

    @staticmethod
    def _keepalive_loop(live, stop_evt):
        """攒稿期间客户端收不到任何字节，断开无从感知——定期写一行 SSE 注释探活：
        写失败即置 stop，读流在下一个事件后停下，也不再发起追问。"""
        while not stop_evt.wait(KEEPALIVE_SECS):
            if live.stop or not live.buffering:
                return
            live.keepalive()

    def _live_attempt(self, opener, cookie, task, live, usage, state):
        """跑一轮 lanz 事件流并把结果喂给 live；返回 (result, err)。
        err 以 "auth:" 开头表示 SSO 失效。"""
        parser = wp.ToolCallStreamParser(on_content=live.on_text,
                                         on_tool_call=live.on_tool_call)
        on_event = self._live_on_event(parser, usage, state, live)
        err = ""
        result = {"content": "", "tool_calls": [], "malformed": 0}
        hb_stop = threading.Event()
        hb = threading.Thread(target=self._keepalive_loop, args=(live, hb_stop),
                              daemon=True, name="lanz-web-keepalive")
        try:
            if not live.stop:
                hb.start()
                wm.stream_task(opener, cookie, task["task_id"], on_event,
                               should_stop=lambda: live.stop)
        except wm.WebAuthError as e:
            err = "auth:" + str(e)
        except Exception as e:
            if not isinstance(e, wm.WebError):
                log.exception("Lanz 网页模型桥接流式处理异常")
            err = str(e)
        finally:
            hb_stop.set()
            if hb.is_alive():
                hb.join(timeout=3)
        try:
            result = parser.finish()
        except Exception as e:
            log.exception("Lanz 网页模型桥接解析异常")
            err = err or str(e)
        return result, err

    @staticmethod
    def _retry_reason(result, live, tools_on, failed):
        """这一轮要不要追问、按哪种纠正：带工具、没出错、没有可用的工具调用、还没
        发出任何东西时——正文是拒答话术，或 <tool_call> 块不合规格（模型想调函数
        却写坏了，不纠正就只剩空回复）。live 给 None 表示非流式（没有「已发声」）。"""
        if not tools_on or failed or result["tool_calls"]:
            return ""
        if live is not None and (live.emitted_any or live.stop):
            return ""
        if result["content"].strip() and wp.is_refusal_text(result["content"]):
            return "refusal"
        if result["malformed"]:
            return "format"
        return ""

    def _create_retry_task(self, opener, cookie, upstream, conv_id, reasoning_mode,
                           query, prompt):
        """发起纠正追问的任务：先在同一 lanz 会话里续发（省一次完整 prompt）；续发
        创建不了（接口不认带会话的建任务、会话已失效）就新建一个任务，把完整
        prompt 与纠正一并带上。返回 (task, err)，err 以 "auth:" 开头表示 SSO 失效。
        新建任务的会话不是原会话：在 task["fresh"] 上做记号，调用方收尾时删。"""
        try:
            return wm.create_task(opener, cookie, query, upstream,
                                  conversation_id=conv_id,
                                  reasoning_mode=reasoning_mode), ""
        except wm.WebAuthError as e:
            return None, "auth:" + str(e)
        except Exception as e:
            first_err = str(e)[:200]
        if not prompt:
            return None, first_err
        try:
            task = wm.create_task(opener, cookie, prompt + "\n\n" + query, upstream,
                                  reasoning_mode=reasoning_mode)
        except wm.WebAuthError as e:
            return None, "auth:" + str(e)
        except Exception as e:
            return None, first_err + "；新建任务也失败：" + str(e)[:200]
        task["fresh"] = True
        return task, ""

    def _stream_live(self, send_json, send_sse, cookie, upstream, model, prompt,
                     tools_on=False, reasoning_mode=None):
        """流式路径（带不带工具）：lanz text_delta 一到就转成 Anthropic SSE 增量；
        带工具时 <tool_call> 块解析出来即转成 tool_use 块。带工具的短正文先攒着，
        判出拒答或工具调用块不合规格时丢弃并追问纠正一次（首轮未发声时才追问）。
        创建任务失败时仍是标准 JSON 错误（此时没写响应头）；开始下发之后的错误
        按 Anthropic 事件流约定发 error 事件收尾。"""
        opener = self._opener_factory()
        try:
            task = wm.create_task(opener, cookie, prompt, upstream,
                                  reasoning_mode=reasoning_mode)
        except wm.WebAuthError as e:
            self._note_error(str(e))
            return send_json(*_auth_error(str(e)))
        except wm.WebError as e:
            self._note_error(str(e))
            return send_json(*_err_payload(_err_status(e), str(e), "api_error"))
        except Exception as e:
            log.exception("Lanz 网页模型桥接创建任务异常")
            self._note_error(str(e))
            return send_json(*_err_payload(500, "桥接内部错误：%s" % e))
        conv_id = task.get("conversation_id")
        try:
            sse = send_sse()
        except Exception as e:
            self._note_error(str(e))
            # 清理会话只捕 WebError：取凭据那一步抛别的（Crypto 内部错误）不许盖掉「响应头没发出去」这个原委
            try:
                if conv_id:
                    wm.delete_conversation(opener, cookie, conv_id)
            except Exception:
                pass
            return None
        usage = _Usage()
        live = _LiveStream(sse, tools_on)
        live.start(model)
        state = {"saw_delta": False, "err": None, "extra_conv": None}
        result = {"content": "", "tool_calls": [], "malformed": 0}
        err = ""
        try:
            result, err = self._live_attempt(opener, cookie, task, live, usage, state)
            self._audit("turn", model=model, prompt_chars=len(prompt), tools=tools_on,
                        tool_calls=len(result["tool_calls"]),
                        malformed=result["malformed"],
                        content_chars=len(result["content"]), emitted=live.emitted_any,
                        stop=live.stop, err=err or state["err"] or None,
                        input_tokens=usage.input_tokens,
                        output_tokens=usage.output_tokens)
            why = self._retry_reason(result, live, tools_on, bool(err or state["err"]))
            if why and conv_id:
                result, err = self._live_refusal_retry(
                    opener, cookie, upstream, conv_id, reasoning_mode, live, usage, state,
                    result, why, prompt)
        finally:
            for cid in (conv_id, state.get("extra_conv")):
                if cid:
                    try:
                        wm.delete_conversation(opener, cookie, cid)
                    except Exception:
                        pass
        if err:
            self._note_error(err[5:] if err.startswith("auth:") else err)
            live.fail(err[5:] if err.startswith("auth:") else err,
                      "authentication_error" if err.startswith("auth:") else "api_error")
            return None
        if live.stop:
            live.close()
            return None
        if state["err"]:
            self._note_error(state["err"])
            live.fail(state["err"])
            return None
        if result["tool_calls"]:
            live.finish(True, usage)
            return None
        if not live.emitted_any and not result["content"].strip():
            msg = ("澜智返回了无法解析的工具调用格式" if result["malformed"]
                   else "澜智返回了空回复（事件流中断）")
            self._note_error(msg)
            live.fail(msg)
            return None
        live.finish(False, usage)
        return None

    def _live_refusal_retry(self, opener, cookie, upstream, conv_id, reasoning_mode,
                            live, usage, state, first, why, prompt=None):
        """带工具流式判出拒答或坏格式的工具调用：丢弃未下发的缓冲，追问一次
        （why 是 "refusal" 或 "format"，决定纠正话术）。追问得到可用结果（有工具
        调用或非拒答正文）就下发追问结果；追问期间还什么都没发出去就失败的，把第
        一轮回复重新下发（追问创建失败也照此办理，不丢第一轮回复）；追问已经发出
        内容（超长转了实时、或已发出工具块）之后才失败的不回落——发出去的撤不回，
        再接第一轮回复就是两段拼接，按流中途失败把原因交回去发 error。追问时 SSO
        失效如实按鉴权失败回，不回落成正常回复。"""
        query = (wp.FORMAT_RETRY_QUERY if why == "format" else wp.REFUSAL_RETRY_QUERY)
        live.discard_pending()
        state["saw_delta"] = False
        state["err"] = None
        self._audit("retry_begin", why=why, excerpt=first["content"].strip()[:120])
        task2, cerr = self._create_retry_task(
            opener, cookie, upstream, conv_id, reasoning_mode, query, prompt)
        if not task2:
            self._audit("retry_create_failed", why=why, err=cerr)
            if cerr.startswith("auth:"):
                return first, cerr
            return self._fallback_first(live, state, first, "")
        fresh = bool(task2.get("fresh"))
        if fresh:
            state["extra_conv"] = task2.get("conversation_id")
        result2, err2 = self._live_attempt(opener, cookie, task2, live, usage, state)
        if err2.startswith("auth:"):
            log.warning("Lanz 网页模型拒答追问时会话失效，按鉴权失败回：%s", err2[5:])
            return first, err2
        usable = (not err2 and not state["err"]
                  and (bool(result2["tool_calls"])
                       or (bool(result2["content"].strip())
                           and not wp.is_refusal_text(result2["content"]))))
        self._audit("retry_result", why=why, fresh=fresh,
                    tool_calls=len(result2["tool_calls"]),
                    content_chars=len(result2["content"]), emitted=live.emitted_any,
                    err=err2 or state["err"] or None, usable=usable)
        if usable:
            return result2, err2
        fail = err2 or state["err"] or ""
        self._audit("retry_fallback", why=why, reason=fail or "又是一条拒答")
        return self._fallback_first(live, state, first, fail)

    @staticmethod
    def _fallback_first(live, state, first, fail):
        """追问失败后回到第一轮回复。只有追问期间什么都没发出去才行：发出去的
        撤不回，再接第一轮回复就是两段拼接——这时不回落，把失败原因交回去发 error。"""
        if live.emitted_any:
            return first, fail or "澜智追问后未得到完整回复"
        live.discard_pending()
        live.buffering = False
        state["err"] = None
        if first["content"]:
            live.on_text(first["content"])
        return first, ""

    # ---- Anthropic 响应 ----
    def _emit_json(self, send_json, model, content, tool_calls, usage):
        blocks = []
        if content.strip():
            blocks.append({"type": "text", "text": content})
        for call in tool_calls:
            try:
                inp = json.loads(call["arguments"]) if call["arguments"] else {}
            except ValueError:
                inp = {}
            blocks.append({"type": "tool_use", "id": call["id"], "name": call["name"],
                           "input": inp if isinstance(inp, dict) else {}})
        payload = {
            "id": "msg_" + secrets.token_hex(12),
            "type": "message", "role": "assistant", "model": model,
            "content": blocks,
            "stop_reason": "tool_use" if tool_calls else "end_turn",
            "stop_sequence": None,
            "usage": usage.payload(),
        }
        return send_json(200, payload)


def _origin_allowed(headers, host_header, listen_port):
    """写方法带 Origin 时必须与监听端口同源：本机别的端口也算跨源，scheme 得是
    http（桥接只监听明文口，https 源不可能是它自己）。Host 不带端口（或 Origin
    不带端口）按 scheme 默认端口算，绝不放行。"""
    origin = (headers.get("Origin") or "").strip().rstrip("/")
    if not origin:
        return True
    sp = re.match(r"^(https?)://(\[[^\]]*\]|[^/:]+)(?::(\d+))?$", origin)
    if not sp:
        return False
    scheme, host, port = sp.group(1), sp.group(2).lower(), sp.group(3) or ""
    if scheme != "http" or host not in _LOCAL_HOSTS:
        return False
    oport = int(port) if port else 80
    if oport != listen_port:
        return False
    mh = _split_local_host(host_header)
    if mh and mh[1] and int(mh[1]) != listen_port:
        return False
    return True


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LanzWebBridge/1.0"
    # 读请求体与空闲连接的超时：没有它，声明了 Content-Length 却不发 body 的连接
    # 会让处理线程永远挂在 read 上（线程数随半开连接涨，没有上限）
    timeout = 120

    def log_message(self, fmt, *args):
        pass

    # ---- 安全收口 ----
    def _guard(self, need_token=True):
        """Host/Origin 收口 + 入口令牌。返回 True=放行（已自行回错误响应）。
        拒绝响应一律带 Connection: close（拒绝后连接状态不可复用）。"""
        bridge = self.server.bridge
        host = (self.headers.get("Host") or "").strip()
        if _split_local_host(host) is None:
            self._reject(403, "permission_error", "forbidden host")
            return False
        if self.command in ("POST", "PUT", "DELETE", "PATCH") and \
                not _origin_allowed(self.headers, host, bridge.port):
            self._reject(403, "permission_error", "forbidden origin")
            return False
        if not need_token:
            return True
        got = str(self.headers.get("Authorization") or "")
        tok = str(self.headers.get("x-bridge-token") or "")
        expect = "Bearer " + bridge.token
        if hmac.compare_digest(got.encode("utf-8"), expect.encode("utf-8")) or \
                hmac.compare_digest(tok.encode("utf-8"), bridge.token.encode("utf-8")):
            return True
        self._reject(401, "authentication_error", "bad bridge token")
        return False

    def _reject(self, status, etype, message):
        """拒绝请求：先写错误响应，再把请求体读掉，连接随 Connection: close 关闭。
        少了中间这一步，关连接时接收缓冲区里还留着没读的请求体，内核回的是 RST，
        客户端在读到 4xx 之前就收到「连接中止」。"""
        self._send_json(status, {"type": "error", "error": {
            "type": etype, "message": message}}, close=True)
        self._drain_body()

    def _drain_body(self, limit=MAX_BODY_BYTES):
        """排空请求体（有 Content-Length 且不大时读掉）。限时：声明了长度却不发的
        连接不能把处理线程挂住。"""
        raw = self.headers.get("Content-Length")
        try:
            n = int(raw) if raw is not None else 0
        except ValueError:
            return
        if not 0 < n <= limit:
            return
        sock = self.connection
        try:
            old = sock.gettimeout()
            sock.settimeout(DRAIN_TIMEOUT_SECS)
            self.rfile.read(n)
        except (OSError, ValueError):
            pass
        finally:
            try:
                sock.settimeout(old)
            except (OSError, ValueError):
                pass

    # ---- 响应帮手 ----
    def _send_json(self, status, obj, close=False):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _sse_writer(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        wfile = self.wfile
        outer = self

        class _W:
            def event(self, etype, obj):
                payload = json.dumps(obj, ensure_ascii=False)
                wfile.write(("event: %s\ndata: %s\n\n" % (etype, payload)).encode("utf-8"))
                wfile.flush()

            def comment(self):
                # SSE 注释行：标准解析器一律忽略，用来在攒稿期间探活
                wfile.write(b": keep-alive\n\n")
                wfile.flush()

            def close(self):
                try:
                    wfile.flush()
                except Exception:
                    pass

            def abort(self):
                outer.close_connection = True
                try:
                    self.close()
                except Exception:
                    pass

        return _W()

    def _read_body(self):
        """读请求体：返回 bytes；非法/过大回 None（已回错误）。chunked 不支持
        （本机客户端用 Content-Length）。"""
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if te and "chunked" in te:
            self.close_connection = True
            return b""
        raw = self.headers.get("Content-Length")
        if raw is None:
            return b""
        try:
            length = int(raw)
        except ValueError:
            return None
        if length < 0:
            return None
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            return "too_large"
        return self.rfile.read(length) if length else b""

    # ---- 路由 ----
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if not self._guard(need_token=(path != "/health")):
            return
        bridge = self.server.bridge
        if path == "/health":
            return self._send_json(200, {"ok": True, **bridge.health()})
        if path in ("/v1/models", "/models"):
            return self._send_json(200, {"object": "list",
                                         "data": wm.model_rows()})
        return self._send_json(404, {"type": "error", "error": {
            "type": "not_found_error", "message": "未知路径：%s" % path}})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        bridge = self.server.bridge
        if not self._guard(need_token=True):
            # 拒绝响应与请求体都已在 _guard 里处理完，这里只管关连接
            self.close_connection = True
            return
        raw = self._read_body()
        if raw == "too_large":
            return self._send_json(413, {"type": "error", "error": {
                "type": "invalid_request_error", "message": "请求体过大"}}, close=True)
        if raw is None:
            return self._send_json(400, {"type": "error", "error": {
                "type": "invalid_request_error", "message": "Content-Length 非法"}},
                close=True)
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            return self._send_json(400, {"type": "error", "error": {
                "type": "invalid_request_error", "message": "请求体不是合法 JSON"}})
        if not isinstance(body, dict):
            return self._send_json(400, {"type": "error", "error": {
                "type": "invalid_request_error", "message": "请求体必须是 JSON 对象"}})
        if path == "/v1/messages":
            return bridge.handle_messages(body, self._send_json, self._sse_writer)
        if path == "/v1/messages/count_tokens":
            text = wp.build_prompt(body.get("messages"), body.get("tools"),
                                   body.get("tool_choice"), system=body.get("system"))
            return self._send_json(200, {"input_tokens": max(1, len(text) // 3)})
        return self._send_json(404, {"type": "error", "error": {
            "type": "not_found_error", "message": "未知路径：%s" % path}})
