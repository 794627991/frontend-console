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
  · 写方法（POST/DELETE…）带 Origin 头时必须同源；
  · 除 /health 外所有请求必须带入口令牌——本服务用的是用户的 SSO 会话，没有令牌
    的本机任意网页不能借道消耗账号额度。令牌是本进程启动时随机生成的
    `bridge_token`：经 `Authorization: Bearer <令牌>` 或 `x-bridge-token` 头校验。
    重试代理按方案路由时把方案密钥（占位令牌）换下、注入真实令牌；直连时方案
    密钥本身就是这把令牌。

路由：
  GET  /v1/models          网页模型清单（OpenAI 兼容形状，给「获取模型」探测）
  POST /v1/messages        Anthropic Messages（流式 SSE / 非流式）
  POST /v1/messages/count_tokens  粗略估算（不调上游）
  GET  /health             存活与会话有无（唯一免令牌：只回 ok/running/session_ready）

流式说明：不带工具的请求正文边收边发（text_delta 一到就转 Anthropic 增量）；
带工具的请求要等整轮结束做拒答判定、解析 <tool_call> 文本块，正文缓冲到
任务结束才下发（首包延迟 = 整轮生成时间；服务端任务创建成功之后才发
message_start 与 SSE 响应头保活）。任务创建失败（未登录 401 / 上游错误 502 /
内部错误 500）一律回标准 JSON 错误，不论是否带工具、是否流式。
"""
import hmac
import json
import logging
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.lanzi import webmodels as wm
from src.lanzi import webprompt as wp

log = logging.getLogger("claude_proxy")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 17891
MAX_BODY_BYTES = 64 * 1024 * 1024
_LOCAL_HOST_RE = re.compile(r"^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.I)


def _err_payload(status, message, etype="api_error"):
    return status, {"type": "error", "error": {"type": etype, "message": message}}


def _auth_error(message):
    return _err_payload(401, message, "authentication_error")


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


class WebBridge:
    """lanz-v3 → Anthropic Messages 桥接服务（只监听本机 loopback）。"""

    def __init__(self, get_cookie, host=DEFAULT_HOST, port=DEFAULT_PORT,
                 opener_factory=None, token=None):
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

        if stream and not tools_on:
            # 不带工具的流式请求：正文边收边发（真正流式，不等整个任务结束）。
            return self._stream_live(send_json, send_sse, cookie, upstream,
                                     model_req or disp_name, prompt,
                                     body.get("reasoning_mode"))

        # 带工具（或非流式）：整轮跑完才能判定拒答、解析 <tool_call>；流式时任务
        # 创建成功后立即发 message_start 保活（正文到最后一次性下发）。
        return self._buffered(send_json, send_sse, stream, cookie, upstream,
                              model_req or disp_name, prompt, tools_on,
                              body.get("reasoning_mode"))

    def _buffered(self, send_json, send_sse, stream, cookie, upstream, model, prompt,
                  tools_on, reasoning_mode=None):
        """带工具或非流式：整轮跑完再下发。流式时先建任务——创建失败（未登录 /
        上游错误 / 内部错误）回标准 JSON 错误（状态码与不带工具一致），成功后才发
        SSE 响应头与 message_start 保活，正文等任务结束一次性下发。"""
        opener = self._opener_factory()
        sse = None
        try:
            task = wm.create_task(opener, cookie, prompt, upstream,
                                  reasoning_mode=reasoning_mode)
        except wm.WebAuthError as e:
            self._note_error(str(e))
            return send_json(*_auth_error(str(e)))
        except wm.WebError as e:
            self._note_error(str(e))
            return send_json(*_err_payload(
                502 if e.retryable else 500, str(e), "api_error"))
        except Exception as e:
            log.exception("Lanz 网页模型桥接创建任务异常")
            self._note_error(str(e))
            return send_json(*_err_payload(500, "桥接内部错误：%s" % e))
        conv_id = task.get("conversation_id")
        if stream:
            try:
                sse = send_sse()
                self._write_message_start(sse, model, {"input_tokens": 0,
                                                        "output_tokens": 0})
            except Exception as e:
                self._note_error("客户端已断开：%s" % e)
                if conv_id:
                    wm.delete_conversation(opener, cookie, conv_id)
                return None
        usage = _Usage()
        result = {"content": "", "tool_calls": [], "malformed": 0}
        err = ""
        try:
            try:
                content, calls, malformed, u, err = self._consume(
                    opener, cookie, upstream, task, prompt, tools_on, reasoning_mode,
                    conv_id)
                usage.merge(u)
                if (tools_on and not err and not calls and wp.is_refusal_text(content)
                        and conv_id):
                    log.info("Lanz 网页模型检测到拒答，在同一会话内自动追问纠正")
                    try:
                        t2 = wm.create_task(opener, cookie, wp.REFUSAL_RETRY_QUERY, upstream,
                                            conversation_id=conv_id,
                                            reasoning_mode=reasoning_mode)
                        c2, calls2, mal2, u2, err2 = self._consume(
                            opener, cookie, upstream, t2, wp.REFUSAL_RETRY_QUERY, tools_on,
                            reasoning_mode, conv_id)
                        usage.merge(u2)
                        usable = (not err2 and (calls2
                                                or (c2.strip() and not wp.is_refusal_text(c2))))
                        if usable:
                            content, calls, malformed, err = c2, calls2, mal2, err2
                        else:
                            log.warning("Lanz 网页模型拒答追问未得到可用结果，保留原始回复")
                    except wm.WebError as e:
                        # 追问失败（上游抖动 / 会话过期）不丢第一轮已拿到的回复
                        log.warning("Lanz 网页模型拒答追问失败，保留原始回复：%s", e)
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
            if conv_id:
                wm.delete_conversation(opener, cookie, conv_id)

        if err:
            self._note_error(err)
            if err.startswith("auth:"):
                return self._fail_pre_or_post(sse, send_json, *_auth_error(err[5:]))
            return self._fail_pre_or_post(sse, send_json,
                                          *_err_payload(502, err, "api_error"))
        content = result["content"] if isinstance(result.get("content"), str) else ""
        tool_calls = result.get("tool_calls") or []
        if not content.strip() and not tool_calls:
            msg = ("澜智返回了无法解析的工具调用格式" if result.get("malformed")
                   else "澜智返回了空回复（事件流中断）")
            self._note_error(msg)
            return self._fail_pre_or_post(sse, send_json, *_err_payload(502, msg))
        if not tools_on and tool_calls:
            # tool_choice=none：不得产出 tool_use（协议与承诺），还原成正文
            content = _flatten_tool_calls(content, tool_calls)
            tool_calls = []
        try:
            if stream:
                return self._emit_stream(sse, model, content, tool_calls, usage,
                                         start_sent=True)
            return self._emit_json(send_json, model, content, tool_calls, usage)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as e:
            self._note_error(str(e))
            return self._fail_pre_or_post(sse, send_json,
                                          *_err_payload(500, "下发响应失败：%s" % e))

    def _consume(self, opener, cookie, upstream, task, query, tools_on,
                 reasoning_mode, conversation_id):
        """消费一个已创建任务的 stream，返回 (content, tool_calls, malformed, usage,
        err)。"""
        parser = wp.ToolCallStreamParser()
        usage = {}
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
                usage["input_tokens"] = ev.get("input_tokens") or usage.get("input_tokens", 0)
                usage["output_tokens"] = ev.get("output_tokens") or usage.get("output_tokens", 0)
                usage["cache_read"] = ev.get("cache_read") or usage.get("cache_read", 0)
            elif etype == "telemetry_event":
                detail = ev.get("detail")
                if (isinstance(detail, dict) and ev.get("event_type") == "turn"
                        and not usage.get("input_tokens") and not usage.get("output_tokens")):
                    usage["input_tokens"] = detail.get("input_tokens") or 0
                    usage["output_tokens"] = detail.get("output_tokens") or 0
                    usage["cache_read"] = detail.get("cache_read") or 0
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

    def _write_message_start(self, sse, model, usage):
        msg_id = "msg_" + secrets.token_hex(12)
        sse.event("message_start", {
            "type": "message_start",
            "message": {"id": msg_id, "type": "message", "role": "assistant",
                        "model": model, "content": [], "stop_reason": None,
                        "stop_sequence": None, "usage": usage}})

    def _live_on_event(self, parser, usage, state, stop_flag):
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
                    return stop_flag["stop"]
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
                    # 与 _consume 的 saw_text 同口径：按「收到过 text_delta」判，
                    # 不按解析器是否发出正文（纯 <tool_call> 块不会触发 on_text，
                    # 按 text_any 判会把 final_answer 再喂一遍 → 调用文本输出两遍）。
                    parser.feed(ev["data"])
            elif etype == "task_done":
                return True
            elif etype == "error":
                state["err"] = str(ev.get("message") or ev.get("detail")
                                   or ev.get("data") or "澜智返回错误事件")
                return True
            return stop_flag["stop"]
        return on_event

    @staticmethod
    def _sse_close(sse):
        try:
            sse.close()
        except Exception:
            pass

    def _stream_live(self, send_json, send_sse, cookie, upstream, model, prompt,
                     reasoning_mode=None):
        """非工具请求的流式路径：lanz text_delta 一到就转成 Anthropic SSE 增量。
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
            return send_json(*_err_payload(
                502 if e.retryable else 500, str(e), "api_error"))
        except Exception as e:
            log.exception("Lanz 网页模型桥接创建任务异常")
            self._note_error(str(e))
            return send_json(*_err_payload(500, "桥接内部错误：%s" % e))
        conv_id = task.get("conversation_id")
        stop_flag = {"stop": False}
        try:
            sse = send_sse()
        except Exception as e:
            self._note_error(str(e))
            if conv_id:
                wm.delete_conversation(opener, cookie, conv_id)
            return None
        usage = _Usage()
        state = {"text_open": False, "text_any": False, "saw_delta": False, "err": None}

        def write_event(etype, obj):
            if stop_flag["stop"]:
                return
            try:
                sse.event(etype, obj)
            except Exception:
                stop_flag["stop"] = True

        try:
            self._write_message_start(sse, model, {"input_tokens": 0,
                                                   "output_tokens": 0})
        except Exception:
            stop_flag["stop"] = True

        def on_text(delta):
            if not delta:
                return
            state["text_any"] = True
            if not state["text_open"]:
                state["text_open"] = True
                write_event("content_block_start", {
                    "type": "content_block_start", "index": 0,
                    "content_block": {"type": "text", "text": ""}})
            write_event("content_block_delta", {
                "type": "content_block_delta", "index": 0,
                "delta": {"type": "text_delta", "text": delta}})

        parser = wp.ToolCallStreamParser(on_text)
        on_event = self._live_on_event(parser, usage, state, stop_flag)
        err = ""
        result = {"content": "", "tool_calls": [], "malformed": 0}
        try:
            try:
                if not stop_flag["stop"]:
                    wm.stream_task(opener, cookie, task["task_id"], on_event,
                                   should_stop=lambda: stop_flag["stop"])
            except wm.WebAuthError as e:
                err = "auth:" + str(e)
            except Exception as e:
                if not isinstance(e, wm.WebError):
                    log.exception("Lanz 网页模型桥接流式处理异常")
                err = str(e)
            try:
                result = parser.finish()
            except Exception as e:
                log.exception("Lanz 网页模型桥接解析异常")
                err = err or str(e)
        finally:
            try:
                if conv_id:
                    wm.delete_conversation(opener, cookie, conv_id)
            except Exception:
                pass
        if err:
            self._note_error(err[5:] if err.startswith("auth:") else err)
            if not stop_flag["stop"]:
                etype = "authentication_error" if err.startswith("auth:") else "api_error"
                write_event("error", {"type": "error", "error": {
                    "type": etype, "message": err[5:] if err.startswith("auth:") else err}})
            self._sse_close(sse)
            return None
        if stop_flag["stop"]:
            self._sse_close(sse)
            return None
        if state["err"]:
            self._note_error(state["err"])
            write_event("error", {"type": "error", "error": {
                "type": "api_error", "message": state["err"]}})
            self._sse_close(sse)
            return None
        # 模型无视提示仍输出 <tool_call> 块（tools_on=False）：解析器把块扣下了，
        # 还原成正文补发——必须在 content_block_stop 之前作为同一块的 delta 发出，
        # 且仅工具块（无正文）时也要先开 text 块，否则用户拿到零内容的 end_turn。
        if not state["text_open"]:
            if not result["content"].strip() and not result["tool_calls"]:
                write_event("error", {"type": "error", "error": {
                    "type": "api_error", "message": "澜智返回了空回复（事件流中断）"}})
                self._sse_close(sse)
                return None
            state["text_open"] = True
            state["text_any"] = True
            write_event("content_block_start", {
                "type": "content_block_start", "index": 0,
                "content_block": {"type": "text", "text": ""}})
            tail = (_flatten_tool_calls(result["content"], result["tool_calls"])
                    if result["tool_calls"] else result["content"])
            if tail:
                write_event("content_block_delta", {
                    "type": "content_block_delta", "index": 0,
                    "delta": {"type": "text_delta", "text": tail}})
        elif result["tool_calls"]:
            # 正文已流出后尾部又出现工具块：追在同一块里
            extra = _flatten_tool_calls("", result["tool_calls"])
            if extra:
                prefix = "\n" if result["content"].strip() else ""
                write_event("content_block_delta", {
                    "type": "content_block_delta", "index": 0,
                    "delta": {"type": "text_delta", "text": prefix + extra}})
        write_event("content_block_stop", {"type": "content_block_stop", "index": 0})
        write_event("message_delta", {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": usage.output_tokens,
                      "input_tokens": usage.input_tokens}})
        write_event("message_stop", {"type": "message_stop"})
        self._sse_close(sse)
        return None

    def _fail_pre_or_post(self, sse, send_json, status, payload):
        """还没写流式响应头 → 标准错误 JSON；已进入 SSE → 发 error 事件收尾。"""
        if sse is None:
            return send_json(status, payload)
        try:
            sse.event("error", payload)
            sse.close()
        except Exception:
            try:
                sse.abort()
            except Exception:
                pass
        return None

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

    def _emit_stream(self, sse, model, content, tool_calls, usage, start_sent=False):
        """按 Anthropic 事件序下发：message_start → content blocks → delta → stop。"""
        if not start_sent:
            self._write_message_start(sse, model, usage.payload())
        index = 0
        if content.strip():
            sse.event("content_block_start", {
                "type": "content_block_start", "index": index,
                "content_block": {"type": "text", "text": ""}})
            sse.event("content_block_delta", {
                "type": "content_block_delta", "index": index,
                "delta": {"type": "text_delta", "text": content}})
            sse.event("content_block_stop", {"type": "content_block_stop",
                                             "index": index})
            index += 1
        for call in tool_calls:
            sse.event("content_block_start", {
                "type": "content_block_start", "index": index,
                "content_block": {"type": "tool_use", "id": call["id"],
                                  "name": call["name"], "input": {}}})
            sse.event("content_block_delta", {
                "type": "content_block_delta", "index": index,
                "delta": {"type": "input_json_delta",
                          "partial_json": call["arguments"] or "{}"}})
            sse.event("content_block_stop", {"type": "content_block_stop",
                                             "index": index})
            index += 1
        sse.event("message_delta", {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use" if tool_calls else "end_turn",
                      "stop_sequence": None},
            "usage": {"output_tokens": usage.output_tokens,
                      "input_tokens": usage.input_tokens}})
        sse.event("message_stop", {"type": "message_stop"})
        sse.close()
        return None


def _origin_allowed(headers, host_header, listen_port):
    """写方法带 Origin 时必须与监听端口同源：本机别的端口也算跨源。
    Host 不带端口（或 Origin 不带端口）按 scheme 默认端口算，绝不放行。"""
    origin = (headers.get("Origin") or "").strip().rstrip("/")
    if not origin:
        return True
    sp = re.match(r"^(https?)://([^/:]+)(?::(\d+))?$", origin)
    if not sp:
        return False
    scheme, host, port = sp.group(1), sp.group(2).lower(), sp.group(3) or ""
    if host not in ("127.0.0.1", "localhost", "[::1]"):
        return False
    oport = int(port) if port else (443 if scheme == "https" else 80)
    if oport != listen_port:
        return False
    mh = re.match(r"^(\[::1\]|127\.0\.0\.1|localhost)(?::(\d+))?$",
                  (host_header or "").strip(), re.I)
    if mh and mh.group(2) and int(mh.group(2)) != listen_port:
        return False
    return True


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LanzWebBridge/1.0"

    def log_message(self, fmt, *args):
        pass

    # ---- 安全收口 ----
    def _guard(self, need_token=True):
        """Host/Origin 收口 + 入口令牌。返回 True=放行（已自行回错误响应）。
        拒绝响应一律带 Connection: close（拒绝后连接状态不可复用）。"""
        bridge = self.server.bridge
        host = (self.headers.get("Host") or "").strip()
        if not _LOCAL_HOST_RE.match(host):
            self._send_json(403, {"type": "error", "error": {
                "type": "permission_error", "message": "forbidden host"}}, close=True)
            return False
        if self.command in ("POST", "PUT", "DELETE", "PATCH") and \
                not _origin_allowed(self.headers, host, bridge.port):
            self._send_json(403, {"type": "error", "error": {
                "type": "permission_error", "message": "forbidden origin"}}, close=True)
            return False
        if not need_token:
            return True
        got = str(self.headers.get("Authorization") or "")
        tok = str(self.headers.get("x-bridge-token") or "")
        expect = "Bearer " + bridge.token
        if hmac.compare_digest(got.encode("utf-8"), expect.encode("utf-8")) or \
                hmac.compare_digest(tok.encode("utf-8"), bridge.token.encode("utf-8")):
            return True
        self._send_json(401, {"type": "error", "error": {
            "type": "authentication_error", "message": "bad bridge token"}}, close=True)
        return False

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

    def _drain_body(self, limit=MAX_BODY_BYTES):
        """拒绝请求前排空请求体（有 Content-Length 且不大时读掉，省得连接状态错乱）。"""
        raw = self.headers.get("Content-Length")
        try:
            n = int(raw) if raw is not None else 0
        except ValueError:
            return
        if 0 < n <= limit:
            self.rfile.read(n)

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
            # 拒绝前把请求体读掉：keep-alive 下残留的请求体会被当成下一轮的请求行，
            # 连接状态错乱（拒绝后一律关连接兜底）
            try:
                self._drain_body()
            except Exception:
                pass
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
