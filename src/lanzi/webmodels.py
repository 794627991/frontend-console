# -*- coding: utf-8 -*-
"""澜智网页模型（lanz-v3）协议客户端与模型清单。

网页版 lanz-v3 提供比旧网关更多的模型（E-MiniMax-M4 / E-Kimi-K3.1-Pro /
E-DeepSeek-V4.1(1214) / Lanz-Medium），但它要的是 SSO 会话 Cookie 而不是 API
Token，协议是 POST /tasks + GET /tasks/{id}/stream 事件流，不是 Anthropic
Messages。本模块只做 lanz-v3 侧的请求与 SSE 解析；Anthropic 兼容服务在
webbridge.py。

会话复用额度 worker 的那一个 LanzClient（同一 SSO 账号不能另开会话，会互踢）：
调用方传入 Cookie 头字符串（由 worker 的 client 取出），本模块不自己登录、不重登；
会话失效时抛 WebAuthError 由上层如实回 401。

SSO 过期时 lanz-v3 回 302 跳转 SSO 登录页（或 401/403）：opener 装 _NoRedirect
不跟随重定向，3xx 直接判 WebAuthError。

网络层与 quota.LanzClient 同口径：绕过系统代理、禁用 SSL 校验（内网证书缺
Authority Key Identifier）、Accept-Encoding: identity（否则网关回 gzip）。
"""
import codecs
import http.client
import json
import logging
import socket
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request

from src.lanzi.quota import make_swms_token

log = logging.getLogger("claude_proxy")

LANZ_ORIGIN = "https://lanz.hikvision.com"
API_BASE = LANZ_ORIGIN + "/lanz-v3/v1"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
REQUEST_TIMEOUT = 30

# 网页模型：显示名（方案模型表里用的名字）→ lanz-v3 上游模型 id → 窗口。
# 显示名与窗口必须与 gateway.WEB_PROVIDER["models"] 一致（tests 钉着）——那是
# 向导建方案时写进模型表的东西；这里多出上游 id（只有桥接认识）。
WEB_MODELS = (
    ("E-MiniMax-M4", "mdl_eglm53", 512000),
    ("E-Kimi-K3.1-Pro", "model1796876530519258457_efca16", 512000),
    ("E-DeepSeek-V4.1(1214)", "model1791644871103141624_9d73bd", 256000),
    ("Lanz-Medium", "model1794994034402780048_c24a37", 256000),
)


class WebError(Exception):
    """lanz-v3 调用失败。code: auth_required / upstream / network / unknown_model。"""

    def __init__(self, message, code="upstream", status=0, retryable=False):
        super().__init__(message)
        self.code = code
        self.status = status
        self.retryable = retryable


class WebAuthError(WebError):
    """SSO 会话缺失或失效（lanz-v3 回 302 → 登录页 / 401 / 403）。"""

    def __init__(self, message):
        super().__init__(message, code="auth_required", status=401)


def resolve_model(name):
    """模型名（显示名或上游 id，大小写不敏感，容忍 lanz-web/ 前缀）→
    (显示名, 上游 id, 窗口)；认不出 None。"""
    key = str(name or "").strip().strip("/")
    if key.startswith("lanz-web/"):
        key = key[len("lanz-web/"):]
    low = key.lower()
    for disp, upstream, ctx in WEB_MODELS:
        if low in (disp.lower(), upstream.lower()):
            return disp, upstream, ctx
    return None


def model_rows():
    """给 /v1/models 与状态接口的清单。"""
    return [{"id": disp, "object": "model", "created": 0, "owned_by": "lanz-web",
             "name": disp, "context_window": ctx}
            for disp, _up, ctx in WEB_MODELS]


# ---- HTTP 层 ---------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向：3xx 一律当 HTTPError 交给 _request / stream_task 判成
    WebAuthError。lanz-v3 的 SSO 会话过期时 302 跳登录页——跟随会拿到登录页
    的 200 HTML，被当成「非 JSON 响应」的 500（重试代理按 5xx 无限重试）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _make_opener():
    ctx = ssl._create_unverified_context()
    opener = urllib.request.build_opener(
        _NoRedirect(),
        urllib.request.ProxyHandler({}),       # 绕过系统代理
        urllib.request.HTTPSHandler(context=ctx))
    opener.addheaders = [("User-Agent", UA), ("Accept-Encoding", "identity")]
    return opener


def _headers(cookie_header, extra=None):
    h = {
        "Cookie": str(cookie_header or ""),
        "Origin": LANZ_ORIGIN,
        "Referer": LANZ_ORIGIN + "/lanz-v3",
        "Swms-Request-Token": make_swms_token(),
        "Accept-Encoding": "identity",
    }
    if extra:
        h.update(extra)
    return h


def _parse_json(text):
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _request(opener, method, path, cookie_header, body=None, timeout=REQUEST_TIMEOUT):
    """向 lanz-v3 发一次 JSON 请求，返回 (status, 原文)。网络异常抛 WebError(network)。"""
    url = API_BASE + path
    data = None
    extra = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        extra["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=_headers(cookie_header, extra),
                                 method=method)
    try:
        resp = opener.open(req, timeout=timeout)
        try:
            return resp.status, resp.read().decode("utf-8", "replace")
        finally:
            resp.close()
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        if e.code in (401, 403) or 300 <= e.code < 400:
            raise WebAuthError("海康 SSO 会话已过期或无效（澜智接口返回 %d）："
                               "请在前端控制台刷新澜智登录（额度面板的刷新 / 强制重登），"
                               "或到网页重新登录" % e.code)
        return e.code, raw
    except urllib.error.URLError as e:
        raise WebError("无法连接澜智服务：%s" % getattr(e, "reason", e),
                       code="network", retryable=True)
    except (ssl.SSLError, OSError) as e:
        raise WebError("无法连接澜智服务：%s" % e, code="network", retryable=True)
    except http.client.HTTPException as e:
        # 状态行畸形 / 响应体不完整：urllib 不包装这类异常，它不是 OSError
        raise WebError("澜智服务响应不完整：%s" % e, code="network", retryable=True)


def _check_body(status, text):
    """校验 lanz-v3 响应信封 {"code":0,"data":...}，失败抛 WebError。"""
    body = _parse_json(text)
    if not isinstance(body, dict):
        msg = (text or "")[:300].replace("\n", " ")
        raise WebError("澜智接口返回非 JSON 响应（HTTP %s）：%s" % (status, msg),
                       status=status, retryable=(status >= 500 or status == 429))
    if body.get("code") != 0:
        msg = body.get("message") or body.get("msg") or ("code=%s" % body.get("code"))
        # 业务性失败（内容安全、额度用尽、无权限、模型不可用）重试也是一样的结果：
        # HTTP 本身是 4xx 就照原状态回，否则按 422——重试代理只对 429 / 5xx 重试，
        # 回 500 会让会话一直转圈、日志里每隔几秒一条重试
        st = status if 400 <= status < 500 else 422
        raise WebError("澜智接口错误：%s" % msg, status=st)
    return body.get("data")


def create_task(opener, cookie_header, query, model, conversation_id=None,
                reasoning_mode=None, timeout=60):
    """POST /tasks → {"task_id", "conversation_id", "status"}。"""
    payload = {"query": query, "model": model, "mode": "chat"}
    if reasoning_mode in ("fast", "think"):
        payload["reasoning_mode"] = reasoning_mode
    if conversation_id:
        payload["conversation_id"] = conversation_id
    status, text = _request(opener, "POST", "/tasks", cookie_header, body=payload,
                            timeout=timeout)
    data = _check_body(status, text)
    if not isinstance(data, dict) or not data.get("task_id"):
        # 上游响应不成形：换一次可能就好了，按可重试回
        raise WebError("澜智创建任务未返回 task_id", status=502, retryable=True)
    return {"task_id": str(data["task_id"]),
            "conversation_id": data.get("conversation_id") or conversation_id,
            "status": data.get("status")}


def delete_conversation(opener, cookie_header, conversation_id, timeout=10):
    """DELETE /conversations/{id}：幂等清理会话（失败返回 False，不抛）。"""
    if not conversation_id:
        return False
    try:
        status, _text = _request(
            opener, "DELETE", "/conversations/%s" % urllib.parse.quote(str(conversation_id)),
            cookie_header, timeout=timeout)
        return 200 <= status < 300
    except WebError:
        return False


def stream_task(opener, cookie_header, task_id, on_event, should_stop=None,
                timeout=900):
    """GET /tasks/{id}/stream：逐事件回调 on_event(dict)；on_event 返回 True 或
    should_stop() 为真即提前结束（销毁连接）。返回 None；连接失败抛 WebError。"""
    url = API_BASE + "/tasks/" + urllib.parse.quote(str(task_id)) + "/stream"
    req = urllib.request.Request(
        url, headers=_headers(cookie_header, {"Accept": "text/event-stream",
                                              "Cache-Control": "no-cache"}), method="GET")
    try:
        resp = opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        if e.code in (401, 403) or 300 <= e.code < 400:
            raise WebAuthError("海康 SSO 会话已过期或无效（澜智事件流返回 %d）" % e.code)
        raise WebError("澜智事件流错误：HTTP %d %s" % (e.code, raw[:200]),
                       status=e.code, retryable=(e.code >= 500 or e.code == 429))
    except urllib.error.URLError as e:
        raise WebError("无法连接澜智事件流：%s" % getattr(e, "reason", e),
                       code="network", retryable=True)
    except (ssl.SSLError, OSError) as e:
        raise WebError("无法连接澜智事件流：%s" % e, code="network", retryable=True)
    except http.client.HTTPException as e:
        # 状态行畸形 / 响应体不完整：urllib 不包装这类异常，它不是 OSError
        raise WebError("澜智事件流响应不完整：%s" % e, code="network", retryable=True)
    # 事件流以原始 UTF-8 下发，一次 read 的边界会切在多字节字符中间：
    # 按块各自解码会出替换符，必须用增量解码器跨块拼
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        buf = ""
        done = False
        while not done:
            chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(1024)
            if not chunk:
                break
            buf += dec.decode(chunk)
            while "\n\n" in buf:
                block, buf = buf.split("\n\n", 1)
                ev = _parse_sse_block(block)
                if ev is None:
                    continue
                if ev == "[DONE]":
                    done = True
                    break
                if on_event(ev) is True or (should_stop is not None and should_stop()):
                    done = True
                    break
                if ev.get("type") in ("task_done", "error"):
                    done = True
                    break
        buf += dec.decode(b"", True)
        if buf.strip() and not done:
            ev = _parse_sse_block(buf)
            if isinstance(ev, dict):
                on_event(ev)
    except socket.timeout:
        raise WebError("澜智事件流读取超时（%d 秒没有收到数据）" % timeout,
                       code="network", retryable=True)
    finally:
        try:
            resp.close()
        except Exception:
            pass


def _parse_sse_block(block):
    """解析一个 SSE 事件块：取 data: 行拼起来 → JSON dict / "[DONE]" / None。"""
    data_lines = []
    for line in block.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if not data_lines:
        return None
    raw = "\n".join(data_lines)
    if raw == "[DONE]":
        return "[DONE]"
    try:
        ev = json.loads(raw)
    except ValueError:
        return None
    return ev if isinstance(ev, dict) else None
