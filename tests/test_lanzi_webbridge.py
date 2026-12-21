# -*- coding: utf-8 -*-
"""WebBridge 端到端（安全收口、协议转换、流式）。

假 lanz-v3 注入 WebBridge(opener_factory=...)，起真实 HTTP 服务在
127.0.0.1 随机端口，用 http.client 打 /v1/messages（不联网、不碰真实 SSO）。
"""
import http.client
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.lanzi import webbridge as wb  # noqa: E402
from tests.test_lanzi_webmodels import _FakeLanz, _events  # noqa: E402

TOKEN = "tok-abcdefghijklmnopqrstuvwxyz-0123456789"


@pytest.fixture
def bridge():
    """起在随机端口上的桥接服务；cookie 由闭包给（测试里可改）。"""
    box = {"cookie": "nsession_id=abc; swmsToken=xyz"}
    fake = _FakeLanz([])
    b = wb.WebBridge(get_cookie=lambda: box["cookie"], port=0,
                     opener_factory=lambda: fake, token=TOKEN)
    assert b.start()
    yield b, fake, box
    b.stop()


def _headers(token=TOKEN, extra=None, host=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    if host:
        h["Host"] = host
    if extra:
        h.update(extra)
    return h


def _post(b, path, obj, timeout=30, token=TOKEN, extra=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=timeout)
    try:
        body = json.dumps(obj).encode("utf-8")
        conn.request("POST", path, body=body, headers=_headers(token, extra, host))
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "replace")
        return resp.status, resp.getheader("Content-Type") or "", raw
    finally:
        conn.close()


def _get(b, path, token=TOKEN, extra=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=10)
    try:
        conn.request("GET", path, headers=_headers(token, extra, host))
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", "replace")
    finally:
        conn.close()


def _sse_events(raw):
    """把 Anthropic SSE 文本拆成 [(event, data_dict)]。"""
    out = []
    for block in raw.split("\n\n"):
        ev, data = None, None
        for line in block.splitlines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
        if ev:
            out.append((ev, data))
    return out


def _texts(evs):
    return [d["delta"]["text"] for e, d in evs
            if e == "content_block_delta" and d["delta"]["type"] == "text_delta"]


def _events_well_formed(evs):
    """Anthropic 流式事件序自检：每个 index 先 start → delta* → stop，stop 后
    不得再有同 index 的 delta；message_start 最先、message_stop 最后。"""
    types = [e for e, _d in evs]
    if not types or types[0] != "message_start" or types[-1] != "message_stop":
        return False
    opened = set()
    for e, d in evs:
        if e == "content_block_start":
            if d["index"] in opened:
                return False
            opened.add(d["index"])
        elif e == "content_block_delta":
            if d["index"] not in opened:
                return False
        elif e == "content_block_stop":
            if d["index"] not in opened:
                return False
            opened.discard(d["index"])
    return not opened


# ---------------------------------------------------------------- 安全收口

def test_bridge_rejects_missing_wrong_token(bridge):
    b, fake, _box = bridge
    # 无令牌
    st, _ct, raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                             "messages": [{"role": "user", "content": "x"}]},
                         token="")
    assert st == 401 and "bad bridge token" in raw and fake.calls == []
    # 错令牌
    st, _ct, _raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                              "messages": [{"role": "user", "content": "x"}]},
                          token="wrong")
    assert st == 401 and fake.calls == []
    # /v1/models 也要令牌
    st, _raw = _get(b, "/v1/models", token="")
    assert st == 401
    # x-bridge-token 头也认
    st, _raw = _get(b, "/v1/models", token=None, extra={"x-bridge-token": TOKEN})
    assert st == 200
    # /health 不要求令牌（只回运行态，不含令牌）
    st, raw = _get(b, "/health", token="")
    assert st == 200 and "tok-" not in raw


def test_bridge_rejects_bad_host_and_cross_origin(bridge):
    b, fake, _box = bridge
    st, _ct, _raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                              "messages": [{"role": "user", "content": "x"}]},
                          host="evil.example.com")
    assert st == 403 and "forbidden host" in _raw
    st, _ct, _raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                              "messages": [{"role": "user", "content": "x"}]},
                          extra={"Origin": "http://evil.example.com"})
    assert st == 403 and "forbidden origin" in _raw
    # 本机别的端口也算跨源
    st, _ct, _raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                              "messages": [{"role": "user", "content": "x"}]},
                          extra={"Origin": "http://127.0.0.1:9999"})
    assert st == 403
    # 同源 Origin 放行
    fake.events = [_events(["ok"])]
    st, _ct, _raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                              "messages": [{"role": "user", "content": "x"}]},
                          extra={"Origin": "http://127.0.0.1:%d" % b.port})
    assert st == 200
    # 无 Origin（代理/本机程序）放行
    fake.events = [_events(["ok"])]
    st, _ct, _raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                              "messages": [{"role": "user", "content": "x"}]})
    assert st == 200


# ---------------------------------------------------------------- 端到端

def test_messages_non_stream_returns_text_and_usage(bridge):
    b, fake, _box = bridge
    fake.events = [_events(["你好", "世界"], usage={"input_tokens": 12,
                                                    "output_tokens": 3, "cache_read": 0})]
    status, ctype, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": False,
        "messages": [{"role": "user", "content": "打个招呼"}]})
    assert status == 200 and "application/json" in ctype, raw[:300]
    j = json.loads(raw)
    assert j["type"] == "message" and j["role"] == "assistant"
    assert j["content"] == [{"type": "text", "text": "你好世界"}]
    assert j["stop_reason"] == "end_turn"
    assert j["usage"]["input_tokens"] == 12 and j["usage"]["output_tokens"] == 3
    assert j["model"] == "E-MiniMax-M4"
    task = fake.tasks[0]
    assert task["model"] == "mdl_eglm53"
    assert "打个招呼" in task["query"] and "接口请求" in task["query"]
    assert fake.deleted == ["conv_1"]


def test_messages_stream_emits_live_text(bridge):
    b, fake, _box = bridge
    fake.events = [_events(["alpha", " beta"], usage={"input_tokens": 5,
                                                       "output_tokens": 2, "cache_read": 0})]
    status, ctype, raw = _post(b, "/v1/messages", {
        "model": "E-Kimi-K3.1-Pro", "max_tokens": 50, "stream": True,
        "messages": [{"role": "user", "content": "说两句"}]})
    assert status == 200 and "text/event-stream" in ctype, raw[:300]
    evs = _sse_events(raw)
    types = [e for e, _d in evs]
    assert types[0] == "message_start"
    assert types[-2:] == ["message_delta", "message_stop"]
    assert "".join(_texts(evs)) == "alpha beta"
    delta = [d for e, d in evs if e == "message_delta"][0]
    assert delta["delta"]["stop_reason"] == "end_turn"
    assert delta["usage"]["output_tokens"] == 2
    assert fake.tasks[0]["model"] == "model1796876530519258457_efca16"


def test_messages_stream_tool_call_becomes_tool_use_block(bridge):
    b, fake, _box = bridge
    tc = '<tool_call>{"name":"read_file","arguments":{"path":"a.txt"}}</tool_call>'
    fake.events = [_events(["先读文件 ", tc, " 结束"],
                           usage={"input_tokens": 9, "output_tokens": 4, "cache_read": 0})]
    tools = [{"name": "read_file", "description": "读文件",
              "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}}]
    status, ctype, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": True,
        "messages": [{"role": "user", "content": "读 a.txt"}], "tools": tools})
    assert status == 200 and "text/event-stream" in ctype, raw[:300]
    evs = _sse_events(raw)
    # 带工具的流式：任务创建成功即先发 message_start，再等整轮结束下发正文与工具块
    assert evs[0][0] == "message_start"
    text = "".join(_texts(evs))
    assert "先读文件" in text and "结束" in text and "<tool_call>" not in text
    tool_starts = [d for e, d in evs if e == "content_block_start"
                   and d["content_block"]["type"] == "tool_use"]
    assert len(tool_starts) == 1 and tool_starts[0]["content_block"]["name"] == "read_file"
    json_deltas = [d["delta"]["partial_json"] for e, d in evs
                   if e == "content_block_delta" and d["delta"]["type"] == "input_json_delta"]
    assert json.loads("".join(json_deltas)) == {"path": "a.txt"}
    delta = [d for e, d in evs if e == "message_delta"][0]
    assert delta["delta"]["stop_reason"] == "tool_use"
    assert "## read_file" in fake.tasks[0]["query"]


def test_messages_tool_choice_none_never_emits_tool_use(bridge):
    """tool_choice=none：模型无视提示仍输出 <tool_call>，两条路径都不得产出
    tool_use、stop_reason 恒 end_turn，内容还原进正文。"""
    b, fake, _box = bridge
    tc = '<tool_call>{"name":"read_file","arguments":{"path":"a.txt"}}</tool_call>'
    tools = [{"name": "read_file", "description": "读文件",
              "input_schema": {"type": "object", "properties": {}}}]
    # 非流式
    fake.events = [_events(["看看 ", tc])]
    st, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": False,
        "messages": [{"role": "user", "content": "读 a.txt"}], "tools": tools,
        "tool_choice": {"type": "none"}})
    assert st == 200, raw[:300]
    j = json.loads(raw)
    assert all(b_["type"] != "tool_use" for b_ in j["content"])
    assert j["stop_reason"] == "end_turn"
    assert "read_file" in j["content"][0]["text"]
    # 流式（tools_on=False → 实时流路径）
    fake.events = [_events(["看看 ", tc])]
    st, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": True,
        "messages": [{"role": "user", "content": "读 a.txt"}], "tools": tools,
        "tool_choice": {"type": "none"}})
    assert st == 200, raw[:300]
    evs = _sse_events(raw)
    assert _events_well_formed(evs), [e for e, _d in evs]
    assert not [d for e, d in evs if e == "content_block_start"
                and d["content_block"]["type"] == "tool_use"]
    delta = [d for e, d in evs if e == "message_delta"][0]
    assert delta["delta"]["stop_reason"] == "end_turn"
    text = "".join(_texts(evs))
    assert "read_file" in text and "<tool_call>" not in text
    # 流式：只有工具块、没有正文——也要产出非空的 text 块，不能是零内容 end_turn
    fake.events = [_events([tc])]
    st, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": True,
        "messages": [{"role": "user", "content": "读 a.txt"}], "tools": tools,
        "tool_choice": {"type": "none"}})
    assert st == 200, raw[:300]
    evs = _sse_events(raw)
    assert _events_well_formed(evs), [e for e, _d in evs]
    assert [e for e, _d in evs].count("content_block_start") == 1
    text = "".join(_texts(evs))
    assert text.strip() and "read_file" in text and "<tool_call>" not in text
    assert text.count("调用函数 read_file") == 1, "仅工具块不得输出两遍：" + text
    assert not [d for e, d in evs if e == "content_block_start"
                and d["content_block"]["type"] == "tool_use"]
    assert [d for e, d in evs if e == "message_delta"][0]["delta"]["stop_reason"] == "end_turn"
    # 仅 final_answer 的兜底路径（无 text_delta）也只输出一份
    fake.events = [[{"type": "task_started"},
                    {"type": "final_answer", "data": tc, "task_status": "success",
                     "exit_reason": "normal"},
                    {"type": "task_done"}]]
    st, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": True,
        "messages": [{"role": "user", "content": "读 a.txt"}], "tools": tools,
        "tool_choice": {"type": "none"}})
    assert st == 200, raw[:300]
    text = "".join(_texts(_sse_events(raw)))
    assert text.count("调用函数 read_file") == 1, text


def test_messages_refusal_is_retried_in_same_conversation(bridge):
    b, fake, _box = bridge
    fake.events = [
        _events(["抱歉，我只有只读能力，无法修改文件。"]),
        _events(['<tool_call>{"name":"read_file","arguments":{"path":"a.txt"}}</tool_call>']),
    ]
    tools = [{"name": "read_file", "description": "读文件",
              "input_schema": {"type": "object", "properties": {}}}]
    status, _ctype, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": False,
        "messages": [{"role": "user", "content": "读 a.txt"}], "tools": tools})
    assert status == 200, raw[:300]
    j = json.loads(raw)
    kinds = [b_["type"] for b_ in j["content"]]
    assert "tool_use" in kinds and j["content"][-1]["name"] == "read_file"
    assert len(fake.tasks) == 2
    assert fake.tasks[1]["query"] == wb.wp.REFUSAL_RETRY_QUERY
    assert fake.deleted == ["conv_1"]   # 同一会话追问，结束后只删一次


def test_messages_without_session_returns_401(bridge):
    b, fake, box = bridge
    box["cookie"] = ""
    status, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 10,
        "messages": [{"role": "user", "content": "hi"}]})
    assert status == 401
    j = json.loads(raw)
    assert j["type"] == "error" and j["error"]["type"] == "authentication_error"
    assert "登录" in j["error"]["message"]
    assert fake.calls == []


def test_messages_unknown_model_returns_400(bridge):
    b, fake, _box = bridge
    status, _ct, raw = _post(b, "/v1/messages", {
        "model": "no-such-model", "max_tokens": 10,
        "messages": [{"role": "user", "content": "hi"}]})
    assert status == 400
    j = json.loads(raw)
    assert "E-MiniMax-M4" in j["error"]["message"]
    assert fake.calls == []


def test_messages_upstream_error_event_is_reported(bridge):
    b, fake, _box = bridge
    fake.events = [[{"type": "task_started"},
                    {"type": "error", "message": "上游炸了"}, {"type": "task_done"}]]
    status, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 10, "stream": False,
        "messages": [{"role": "user", "content": "hi"}]})
    assert status == 502
    j = json.loads(raw)
    assert "上游炸了" in j["error"]["message"]
    assert fake.deleted == ["conv_1"]


def test_models_endpoint_and_health(bridge):
    b, _fake, _box = bridge
    status, raw = _get(b, "/v1/models")
    assert status == 200
    j = json.loads(raw)
    assert [m["id"] for m in j["data"]] == [d for d, _u, _c in wb.wm.WEB_MODELS]
    status, raw = _get(b, "/health", token="")
    assert status == 200 and json.loads(raw)["ok"] is True
    assert json.loads(raw)["session_ready"] is True


def test_bridge_uses_cookie_header_from_provider(bridge):
    b, fake, _box = bridge
    fake.events = [_events(["ok"])]
    _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                              "messages": [{"role": "user", "content": "x"}]})
    call = fake.calls[0]
    hdr = {k.lower(): v for k, v in call["headers"].items()}
    assert hdr.get("cookie") == "nsession_id=abc; swmsToken=xyz"
    assert hdr.get("swms-request-token"), "lanz-v3 请求必须带 Swms-Request-Token"
    assert hdr.get("accept-encoding") == "identity"
    assert hdr.get("referer") == "https://lanz.hikvision.com/lanz-v3"


def test_health_reports_minimal_fields_without_internals(bridge):
    b, _fake, _box = bridge
    b._note_error("上游错误片段 <html>…")
    st, raw = _get(b, "/health", token="")
    j = json.loads(raw)
    assert st == 200 and j == {"ok": True, "running": True, "session_ready": True}, j
    assert "last_error" not in raw and TOKEN not in raw
    # 完整状态仍经 status() 给 /api/lanzi/status（含 last_error）
    assert b.status()["last_error"] and TOKEN not in json.dumps(b.status())


def test_guard_rejections_send_connection_close(bridge):
    b, _fake, _box = bridge
    body = {"model": "E-MiniMax-M4", "max_tokens": 5,
            "messages": [{"role": "user", "content": "x"}]}
    for headers, want in (
            ({"Content-Type": "application/json"}, 401),                    # 无令牌
            ({"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN,
              "Host": "evil.example.com"}, 403),                            # 坏 Host
            ({"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN,
              "Origin": "http://127.0.0.1:9999"}, 403)):                    # 跨源 Origin
        conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=10)
        try:
            raw_body = json.dumps(body).encode("utf-8")
            h = dict(headers, **{"Content-Length": str(len(raw_body))})
            conn.request("POST", "/v1/messages", body=raw_body, headers=h)
            r = conn.getresponse()
            r.read()
            assert r.status == want, (headers, r.status)
            assert (r.getheader("Connection") or "").lower() == "close", headers
        finally:
            conn.close()


def test_origin_without_host_port_is_not_allowed(bridge):
    b, fake, _box = bridge
    fake.events = [_events(["ok"])]
    # Host 不带端口时，本机别的端口的 Origin 也必须拒
    st, _ct, raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                             "messages": [{"role": "user", "content": "x"}]},
                         host="127.0.0.1", extra={"Origin": "http://127.0.0.1:9999"})
    assert st == 403 and "forbidden origin" in raw
    # 端口与监听端口一致的 Origin 放行
    fake.events = [_events(["ok"])]
    st, _ct, _raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                              "messages": [{"role": "user", "content": "x"}]},
                          host="127.0.0.1", extra={"Origin": "http://127.0.0.1:%d" % b.port})
    assert st == 200
    # 无端口的本机 Origin（默认端口 80）与监听端口不同：拒
    st, _ct, _raw = _post(b, "/v1/messages", {"model": "E-MiniMax-M4", "max_tokens": 5,
                                              "messages": [{"role": "user", "content": "x"}]},
                          extra={"Origin": "http://127.0.0.1"})
    assert st == 403


def test_buffered_create_failure_returns_json_error_not_sse(bridge):
    """带工具流式在任务创建阶段失败（SSO 过期 / 上游错误）：回 401/502 JSON，
    不是 HTTP 200 + SSE error（重试代理按状态码重试才生效）。"""
    b, fake, _box = bridge
    wm = wb.wm
    tools = [{"name": "read_file", "description": "读文件",
              "input_schema": {"type": "object", "properties": {}}}]
    fake.next_create = wm.WebAuthError("SSO 过期")
    st, ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": True,
        "messages": [{"role": "user", "content": "读"}], "tools": tools})
    assert st == 401 and "application/json" in ct, (st, ct, raw[:200])
    assert json.loads(raw)["error"]["type"] == "authentication_error"
    fake.next_create = wm.WebError("上游 502", status=502, retryable=True)
    st, ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": True,
        "messages": [{"role": "user", "content": "读"}], "tools": tools})
    assert st == 502 and "application/json" in ct, (st, ct, raw[:200])


def test_stream_live_create_failure_returns_json_error(bridge):
    """非工具实时流路径：create_task 失败也回 JSON 错误，不是先发 200 SSE。"""
    b, fake, _box = bridge
    wm = wb.wm
    fake.next_create = wm.WebAuthError("SSO 过期")
    st, ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 50, "stream": True,
        "messages": [{"role": "user", "content": "说两句"}]})
    assert st == 401 and "application/json" in ct, (st, ct, raw[:200])
    fake.next_create = wm.WebError("上游 502", status=502, retryable=True)
    st, ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 50, "stream": True,
        "messages": [{"role": "user", "content": "说两句"}]})
    assert st == 502 and "application/json" in ct, (st, ct, raw[:200])


def test_refusal_retry_failure_keeps_first_reply(bridge):
    """拒答追问的 create_task 失败（上游抖动 / SSO 过期）：保留并下发第一轮回复。"""
    b, fake, _box = bridge
    wm = wb.wm
    tools = [{"name": "read_file", "description": "读文件",
              "input_schema": {"type": "object", "properties": {}}}]
    fake.events = [_events(["抱歉，我只有只读能力，无法修改文件。"])]
    # 第二轮 create_task 抛 WebError：把 next_create 设在第一次消费之后
    orig_create = wm.create_task
    state = {"n": 0}

    def flaky(opener, cookie, query, model, **kw):
        state["n"] += 1
        if state["n"] == 2:
            raise wm.WebError("上游 502", status=502, retryable=True)
        return orig_create(opener, cookie, query, model, **kw)

    import pytest as _pytest
    mp = _pytest.MonkeyPatch()
    mp.setattr(wm, "create_task", flaky)
    try:
        st, _ct, raw = _post(b, "/v1/messages", {
            "model": "E-MiniMax-M4", "max_tokens": 100, "stream": False,
            "messages": [{"role": "user", "content": "改文件"}], "tools": tools})
    finally:
        mp.undo()
    assert st == 200, raw[:300]
    j = json.loads(raw)
    assert "只读能力" in j["content"][0]["text"]
    assert fake.deleted == ["conv_1"]


def test_stream_live_deletes_conversation_on_unexpected_error(bridge):
    """非 WebError 异常（上游事件流抛 TypeError）也会清理 lanz 会话，不漏在账号里。"""
    b, fake, _box = bridge
    fake.events = [TypeError("boom")]
    st, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 50, "stream": True,
        "messages": [{"role": "user", "content": "说两句"}]})
    assert st == 200
    evs = _sse_events(raw)
    assert [e for e, _d in evs][-1] == "error"
    assert fake.deleted == ["conv_1"]
