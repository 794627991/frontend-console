# -*- coding: utf-8 -*-
"""WebBridge 端到端（安全收口、协议转换、流式）。

假 lanz-v3 注入 WebBridge(opener_factory=...)，起真实 HTTP 服务在
127.0.0.1 随机端口，用 http.client 打 /v1/messages（不联网、不碰真实 SSO）。
"""
import http.client
import inspect
import json
import os
import sys
import textwrap
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.lanzi import webbridge as wb  # noqa: E402
from src.lanzi import webprompt as wp  # noqa: E402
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
    """Anthropic 流式事件序自检：message_start 最先、message_stop 最后；每个 index 先
    start → delta* → stop，stop 后不得再有同 index 的 delta；块的 index 从 0 起严格
    递增——关块后不递增（两块共用一个 index）同样是坏事件序，客户端会把后一块的
    内容接到前一块上。"""
    types = [e for e, _d in evs]
    if not types or types[0] != "message_start" or types[-1] != "message_stop":
        return False
    opened, next_index = set(), 0
    for e, d in evs:
        if e == "content_block_start":
            if d["index"] != next_index:
                return False
            opened.add(d["index"])
            next_index += 1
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
    # 带工具的流式：任务创建成功即先发 message_start，之后正文边收边发、
    # 失败以 error 事件收尾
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
    assert status == 422          # 任务已建的确定性失败按 4xx 回，重试代理不重试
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


def test_tool_stream_create_failure_returns_json_error_not_sse(bridge):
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
    # 追问的建任务从第 2 次起全抛（同一会话续发、退而新建都失败），才谈得上「追问失败」
    orig_create = wm.create_task
    state = {"n": 0}

    def flaky(opener, cookie, query, model, **kw):
        state["n"] += 1
        if state["n"] >= 2:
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


# ---------------------------------------------------------------- 流式：带工具也边收边发

class _Sse:
    """进程内跑 handle_messages 用的 writer：只按序记下事件。"""

    def __init__(self):
        self.events = []
        self.closed = 0

    def event(self, etype, obj):
        self.events.append((0, etype, obj))

    def close(self):
        self.closed += 1


def _stream_body(extra=None):
    body = {"model": "E-MiniMax-M4", "max_tokens": 100, "stream": True,
            "messages": [{"role": "user", "content": "读 a.txt"}]}
    body.update(extra or {})
    return body


def _run_stream(b, fake, events, sse=None, extra=None):
    """在进程内直接调 handle_messages 跑一条流式请求（默认不带工具），返回
    (事件序号, 事件名, 事件体) 列表；JSON 响应记作 (-1, "json", (状态, 对象))。
    sse 给了就用它当 writer（要它写失败、要数探活行的用例自己造）。"""
    sse = _Sse() if sse is None else sse
    fake.events = events
    b.handle_messages(_stream_body(extra),
                      lambda st, obj: sse.events.append((-1, "json", (st, obj))),
                      lambda: sse)
    return sse.events


def _run_stream_with_tool_call(b, fake, events, tools_on=True, sse=None):
    return _run_stream(b, fake, events, sse=sse, extra={
        "tools": [{"name": "read_file", "description": "读文件",
                   "input_schema": {"type": "object", "properties": {}}}]})


def test_tool_stream_emits_text_before_task_ends(bridge):
    """带工具的流式：正文在工具块之前下发，事件序合法（文本块先关、工具块后开）。"""
    b, fake, _box = bridge
    tc = '<tool_call>{"name":"read_file","arguments":{"path":"a.txt"}}</tool_call>'
    evs = _events(["先读文件 ", "再看 ", tc, " 结束"])
    out = _run_stream_with_tool_call(b, fake, [evs])
    assert out[0][1] == "message_start"
    assert out[-1][1] == "message_stop"
    text = "".join(o["delta"]["text"] for _t, e, o in out
                   if e == "content_block_delta" and o["delta"]["type"] == "text_delta")
    assert "先读文件" in text and "再看" in text and "结束" in text
    assert "<tool_call>" not in text
    tu = [o["content_block"]["name"] for _t, e, o in out
          if e == "content_block_start" and o["content_block"]["type"] == "tool_use"]
    assert tu == ["read_file"]
    types = [e for _t, e, _o in out]
    # 正文 → 工具块 → 正文 三段块（工具块之后的 " 结束" 新开一个文本块）
    assert types.count("content_block_start") == 3
    blocks = [o["content_block"]["type"] for _t, e, o in out if e == "content_block_start"]
    assert blocks == ["text", "tool_use", "text"]
    # 校验标准事件序
    seq = [(e, o) for _t, e, o in out]
    assert _events_well_formed(seq), types


def test_tool_stream_passes_text_delta_through_before_finish(bridge):
    """真流式：lanz 事件逐个到达时，文本 delta 在 task_done 之前已经写出。"""
    b, fake, _box = bridge
    orig_stream = wb.wm.stream_task
    tc = '<tool_call>{"name":"read_file","arguments":{"path":"a.txt"}}</tool_call>'
    evs = [{"type": "task_started"},
           {"type": "text_delta", "data": "先看 "},
           {"type": "text_delta", "data": "第二句"},
           {"type": "text_delta", "data": tc},
           {"type": "task_done"}]

    def stream_task(opener, cookie, task_id, on_event, should_stop=None, timeout=900):
        for ev in evs:
            if on_event(ev) is True:
                break

    wb.wm.stream_task = stream_task
    try:
        out = _run_stream_with_tool_call(b, fake, [])
    finally:
        wb.wm.stream_task = orig_stream
    text = "".join(o["delta"]["text"] for _t, e, o in out
                   if e == "content_block_delta" and o["delta"]["type"] == "text_delta")
    assert "先看 " in text and "第二句" in text and "<tool_call>" not in text
    tu = [o for _t, e, o in out
          if e == "content_block_start" and o["content_block"]["type"] == "tool_use"]
    assert len(tu) == 1 and tu[0]["content_block"]["name"] == "read_file"
    # 每个 delta 对应一个已打开的块
    opened = set()
    for _t, e, o in out:
        if e == "content_block_start":
            opened.add(o["index"])
        elif e == "content_block_delta":
            assert o["index"] in opened
        elif e == "content_block_stop":
            opened.discard(o["index"])
    assert not opened


def test_tool_stream_refusal_retry_in_live_path(bridge):
    """带工具流式：短拒答先攒着不上屏，判出拒答后同会话追问，下发追问结果。"""
    b, fake, _box = bridge
    tc = '<tool_call>{"name":"read_file","arguments":{"path":"a.txt"}}</tool_call>'
    out = _run_stream_with_tool_call(b, fake, [
        _events(["抱歉，我只有只读能力，无法修改文件。"]),
        _events(["好的，", tc]),
    ])
    text = "".join(o["delta"]["text"] for _t, e, o in out
                   if e == "content_block_delta" and o["delta"]["type"] == "text_delta")
    assert "只读能力" not in text, "拒答正文不得下发给用户：" + text
    assert "好的，" in text
    tu = [o["content_block"]["name"] for _t, e, o in out
          if e == "content_block_start" and o["content_block"]["type"] == "tool_use"]
    assert tu == ["read_file"]
    assert len(fake.tasks) == 2 and fake.tasks[1]["query"] == wb.wp.REFUSAL_RETRY_QUERY
    assert fake.deleted == ["conv_1"]


def test_tool_stream_refusal_retry_failure_keeps_first_reply(bridge):
    """追问失败（create_task 从第 2 次起全抛：续发与新建都不行）：仍把第一轮回复
    下发出来，不丢回复。"""
    b, fake, _box = bridge
    wm = wb.wm
    orig_create = wm.create_task
    st = {"n": 0}

    def flaky(opener, cookie, query, model, **kw):
        st["n"] += 1
        if st["n"] >= 2:
            raise wm.WebError("上游 502", status=502, retryable=True)
        return orig_create(opener, cookie, query, model, **kw)

    wm.create_task = flaky
    try:
        out = _run_stream_with_tool_call(b, fake, [
            _events(["抱歉，我只有只读能力，无法修改文件。"])])
    finally:
        wm.create_task = orig_create
    text = "".join(o["delta"]["text"] for _t, e, o in out
                   if e == "content_block_delta" and o["delta"]["type"] == "text_delta")
    assert "只读能力" in text
    assert [e for _t, e, _o in out][-1] == "message_stop"
    assert fake.deleted == ["conv_1"]


def test_tool_stream_long_reply_streams_live_without_retry(bridge):
    """带工具的长正文（> REFUSAL_MAX_CHARS）从一开始就实时下发，不再攒着。"""
    b, fake, _box = bridge
    long_text = "这是一段很长的正常说明。" * 200
    out = _run_stream_with_tool_call(b, fake, [_events([long_text])])
    text = "".join(o["delta"]["text"] for _t, e, o in out
                   if e == "content_block_delta" and o["delta"]["type"] == "text_delta")
    assert len(text) >= len(long_text)
    assert [e for _t, e, _o in out][-1] == "message_stop"
    assert len(fake.tasks) == 1


def test_tool_stream_non_stream_json_still_buffered(bridge):
    """非流式（stream=False）仍整轮跑完再回 JSON，带工具时拒答追问照旧。"""
    b, fake, _box = bridge
    tc = '<tool_call>{"name":"read_file","arguments":{"path":"a.txt"}}</tool_call>'
    fake.events = [_events(["抱歉，我只有只读能力，无法修改文件。"]), _events([tc])]
    st, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": False,
        "messages": [{"role": "user", "content": "读 a.txt"}],
        "tools": [{"name": "read_file", "description": "读文件",
                   "input_schema": {"type": "object", "properties": {}}}]})
    assert st == 200, raw[:300]
    j = json.loads(raw)
    assert j["content"][-1]["type"] == "tool_use" and j["content"][-1]["name"] == "read_file"
    assert j["stop_reason"] == "tool_use"


# ---------------------------------------------------------------- 追问兜底与坏格式纠正

_GOOD_CALL = '<tool_call>{"name":"read_file","arguments":{"path":"a.txt"}}</tool_call>'
_BAD_CALL = '<tool_call>{"name":"read_file","arguments":"a.txt"}</tool_call>'   # 参数不是对象
_REFUSAL = "抱歉，本会话没有可用的工具可以提供。"


def _tools():
    return [{"name": "read_file", "description": "读文件",
             "input_schema": {"type": "object", "properties": {}}}]


def _tool_use_names(out):
    return [o["content_block"]["name"] for _t, e, o in out
            if e == "content_block_start" and o["content_block"]["type"] == "tool_use"]


def _stream_texts(out):
    """进程内流式输出里按序的 text_delta 片段。"""
    return [o["delta"]["text"] for _t, e, o in out
            if e == "content_block_delta" and o["delta"]["type"] == "text_delta"]


def _text_of(out):
    return "".join(_stream_texts(out))


def _names(out):
    return [e for _t, e, _o in out]


def _new_bridge(events):
    """不起服务、只用假上游的桥接（进程内直接调 handle_messages 的用例要各用各的
    假上游时用）。"""
    fake = _FakeLanz(events)
    b = wb.WebBridge(get_cookie=lambda: "nsession_id=abc", port=0,
                     opener_factory=lambda: fake, token=TOKEN)
    return b, fake


def _block_resume(monkeypatch, exc):
    """让「带会话的续发」抛 exc，不带会话的建任务照常；返回两路各被调了几次。
    首轮建任务本来就不带会话，所以 fresh 的计数里含它那一次。"""
    orig, seen = wb.wm.create_task, {"resume": 0, "fresh": 0}

    def create(opener, cookie, query, model, **kw):
        if kw.get("conversation_id"):
            seen["resume"] += 1
            raise exc
        seen["fresh"] += 1
        return orig(opener, cookie, query, model, **kw)

    monkeypatch.setattr(wb.wm, "create_task", create)
    return seen


class _Live:
    def __init__(self, emitted=False, stop=False):
        self.emitted_any, self.stop = emitted, stop


@pytest.mark.parametrize("result,live,tools_on,failed,want", [
    # 已经有工具调用、不带工具、这一轮本身出了错：都不追问
    ({"content": "", "tool_calls": [{"name": "read_file"}], "malformed": 0}, None, True, False, ""),
    ({"content": _REFUSAL, "tool_calls": [], "malformed": 0}, None, False, False, ""),
    ({"content": _REFUSAL, "tool_calls": [], "malformed": 0}, None, True, True, ""),
    # 已经发出过内容（超长转了实时）或用户停了：撤不回，不追问
    ({"content": _REFUSAL, "tool_calls": [], "malformed": 0}, _Live(True), True, False, ""),
    ({"content": _REFUSAL, "tool_calls": [], "malformed": 0}, _Live(False, True), True, False, ""),
    # 正文是拒答话术
    ({"content": _REFUSAL, "tool_calls": [], "malformed": 0}, None, True, False, "refusal"),
    # 想调函数却写坏了块（没有正文）：纠正格式；两种都有时先按拒答
    ({"content": "", "tool_calls": [], "malformed": 2}, None, True, False, "format"),
    ({"content": _REFUSAL, "tool_calls": [], "malformed": 1}, None, True, False, "refusal"),
    # 空回复、正常回答：不追问
    ({"content": "", "tool_calls": [], "malformed": 0}, None, True, False, ""),
    ({"content": "这是一段正常回答。", "tool_calls": [], "malformed": 0}, None, True, False, ""),
])
def test_retry_reason_decides_when_and_how_to_retry(result, live, tools_on, failed, want):
    assert wb.WebBridge._retry_reason(result, live, tools_on, failed) == want


def _retry(monkeypatch, resume_exc=None, fresh_exc=None, prompt="完整的 prompt"):
    calls = []

    def create(opener, cookie, query, model, **kw):
        calls.append({"query": query, "cid": kw.get("conversation_id")})
        if kw.get("conversation_id"):
            if resume_exc:
                raise resume_exc
            return {"task_id": "t_resume", "conversation_id": "conv_1"}
        if fresh_exc:
            raise fresh_exc
        return {"task_id": "t_fresh", "conversation_id": "conv_9"}

    monkeypatch.setattr(wb.wm, "create_task", create)
    task, err = wb.WebBridge._create_retry_task(
        None, None, None, None, "conv_1", None, "纠正话术", prompt)
    return calls, task, err


def test_create_retry_task_resumes_in_the_same_conversation_first(monkeypatch):
    """续发省一次完整 prompt：能续发就续发。"""
    calls, task, err = _retry(monkeypatch)
    assert err == "" and task["task_id"] == "t_resume" and "fresh" not in task
    assert calls == [{"query": "纠正话术", "cid": "conv_1"}]


@pytest.mark.parametrize("exc", [
    wb.wm.WebError("会话不存在", status=404, retryable=False),
    RuntimeError("接口不认这个字段")])
def test_create_retry_task_falls_back_to_a_fresh_task_with_the_full_prompt(monkeypatch, exc):
    """续发创建不了（上游报错、或抛的不是 WebError）：新建任务，query = 完整 prompt +
    纠正；新会话不等于原会话，做上记号由调用方收尾时删。"""
    calls, task, err = _retry(monkeypatch, resume_exc=exc)
    assert err == "" and task["fresh"] is True and task["task_id"] == "t_fresh"
    assert [c["cid"] for c in calls] == ["conv_1", None]
    assert calls[1]["query"] == "完整的 prompt\n\n纠正话术"


def test_create_retry_task_does_not_fall_back_when_the_session_is_gone(monkeypatch):
    """SSO 失效如实按鉴权失败回：再建一个任务也是失败，不白跑。"""
    calls, task, err = _retry(monkeypatch, resume_exc=wb.wm.WebAuthError("SSO 过期"))
    assert task is None and err.startswith("auth:") and len(calls) == 1


def test_create_retry_task_reports_both_failures(monkeypatch):
    calls, task, err = _retry(
        monkeypatch, resume_exc=wb.wm.WebError("会话不存在", status=404),
        fresh_exc=wb.wm.WebError("上游 502", status=502, retryable=True))
    assert task is None and "会话不存在" in err and "新建任务也失败" in err
    assert len(calls) == 2


def test_create_retry_task_skips_the_fallback_without_a_prompt(monkeypatch):
    """调用方没给完整 prompt（非流式的老路径）就无处兜底：如实报续发失败。"""
    calls, task, err = _retry(monkeypatch, resume_exc=wb.wm.WebError("会话不存在", status=404),
                              prompt=None)
    assert task is None and "会话不存在" in err and len(calls) == 1


def test_tool_stream_retry_falls_back_to_a_fresh_task_when_resume_fails(bridge, monkeypatch):
    """同一会话续发不了：退而新建任务；追问拿到的工具调用照常下发，新建的那个会话
    收尾时一并删。"""
    b, fake, _box = bridge
    seen = _block_resume(monkeypatch, wb.wm.WebError("会话不存在", status=404, retryable=False))
    out = _run_stream_with_tool_call(b, fake, [_events([_REFUSAL]), _events([_GOOD_CALL])])
    assert _tool_use_names(out) == ["read_file"], out
    assert _events_well_formed([(e, d) for _t, e, d in out if e != "json"])
    assert (seen["resume"], seen["fresh"]) == (1, 2), seen   # 首轮 + 兜底新建
    assert fake.deleted == ["conv_1", "conv_2"], fake.deleted
    assert fake.tasks[1]["query"].startswith(wp.PROMPT_PREFIX)
    assert wp.REFUSAL_RETRY_QUERY in fake.tasks[1]["query"]


def test_buffered_retry_falls_back_to_a_fresh_task_when_resume_fails(bridge, monkeypatch):
    """非流式同一条规矩。"""
    b, fake, _box = bridge
    seen = _block_resume(monkeypatch, RuntimeError("接口不认 conversation_id"))
    fake.events = [_events([_REFUSAL]), _events([_GOOD_CALL])]
    st, _ct, raw = _post(b, "/v1/messages", {
        "model": "E-MiniMax-M4", "max_tokens": 100, "stream": False,
        "messages": [{"role": "user", "content": "读 a.txt"}], "tools": _tools()})
    assert st == 200, raw[:300]
    j = json.loads(raw)
    assert [c["type"] for c in j["content"]] == ["tool_use"]
    assert j["content"][0]["name"] == "read_file" and j["stop_reason"] == "tool_use"
    assert (seen["resume"], seen["fresh"]) == (1, 2), seen   # 首轮 + 兜底新建
    assert fake.deleted == ["conv_1", "conv_2"]


@pytest.mark.parametrize("bad_call", [
    _BAD_CALL,                                                        # 参数是串，还不是合法 JSON
    '<tool_call>{"name":"read_file","arguments":[1,2]}</tool_call>',  # 参数是数组
    '<tool_call>{"name":"read_file","arguments":42}</tool_call>',     # 参数是数字
], ids=["string", "array", "number"])
def test_tool_stream_malformed_call_triggers_a_format_retry(bridge, bad_call):
    """模型想调函数却把 <tool_call> 块写坏（参数不是对象：坏串、数组、数字）：不静默
    吞掉，也不当成空参数照常产出 tool_use——追问纠正格式。"""
    b, fake, _box = bridge
    out = _run_stream_with_tool_call(b, fake, [_events([bad_call]), _events([_GOOD_CALL])])
    assert len(fake.tasks) == 2, "坏格式的调用没有发起纠正追问（被当成空参数执行了）"
    assert _tool_use_names(out) == ["read_file"], out
    assert fake.tasks[1]["query"] == wp.FORMAT_RETRY_QUERY
    assert fake.tasks[1]["conversation_id"] == "conv_1"


def test_tool_stream_malformed_call_still_fails_when_the_format_retry_fails(bridge):
    """纠正之后还是坏的：回落（第一轮没有正文，等于空）→ 按「无法解析」报 error。"""
    b, fake, _box = bridge
    out = _run_stream_with_tool_call(b, fake, [_events([_BAD_CALL]), _events([_BAD_CALL])])
    names = [e for _t, e, _o in out]
    assert "content_block_start" not in names and names[-1] == "error", out
    assert "无法解析" in json.dumps([o for _t, e, o in out if e == "error"], ensure_ascii=False)


# ---------------------------------------------------------------- 决策日志

def _audit_events(path):
    """每行是「时间 JSON」：asctime 自带一个空格（日期与时间之间），切两刀才是 JSON。"""
    return [json.loads(ln.split(" ", 2)[2])
            for ln in path.read_text(encoding="utf-8").splitlines()]


def test_audit_log_writes_one_json_line_per_event_only_when_given_a_path(tmp_path):
    path = tmp_path / "logs" / "audit.log"
    audit = wb._AuditLog(str(path))
    audit("request", model="m", tools=True)
    audit("turn", tool_calls=0)
    ev = _audit_events(path)
    assert [e["event"] for e in ev] == ["request", "turn"]
    assert ev[0]["model"] == "m" and ev[0]["tools"] is True
    # 不给路径、或路径落不下去：静默，日志永远不许影响桥接
    wb._AuditLog(None)("turn", tool_calls=1)
    blocked = tmp_path / "not_a_dir"
    blocked.write_text("x", encoding="utf-8")
    assert wb._AuditLog(str(blocked / "audit.log"))._handler is None


def test_bridge_audit_log_records_the_retry_decisions(tmp_path):
    """一轮「拒答 → 追问成功」在日志里看得清清楚楚：请求形状、第一轮结果、追问开始
    与结果。只记元数据与拒答的开头，不记 prompt 与回复正文。"""
    path = tmp_path / "audit.log"
    fake = _FakeLanz([_events([_REFUSAL]), _events([_GOOD_CALL])])
    b = wb.WebBridge(get_cookie=lambda: "nsession_id=abc", port=0,
                     opener_factory=lambda: fake, token=TOKEN, audit_path=str(path))
    assert b.start()
    try:
        out = _run_stream_with_tool_call(b, fake, fake.events)
    finally:
        b.stop()
    assert _tool_use_names(out) == ["read_file"]
    ev = _audit_events(path)
    kinds = [e["event"] for e in ev]
    assert kinds == ["request", "turn", "retry_begin", "retry_result"], kinds
    by = {e["event"]: e for e in ev}
    assert by["request"]["tools"] is True and by["request"]["stream"] is True
    assert by["turn"]["tool_calls"] == 0 and by["turn"]["content_chars"] == len(_REFUSAL)
    assert by["retry_begin"]["why"] == "refusal" and _REFUSAL in by["retry_begin"]["excerpt"]
    assert by["retry_result"]["usable"] is True and by["retry_result"]["tool_calls"] == 1
    text = path.read_text(encoding="utf-8")
    assert "读 a.txt" not in text and _GOOD_CALL not in text


# ---------------------------------------------------------------- 拒绝前排空请求体

def _rejected_in_two_phases(port, head, body, pause=0.3):
    """先发请求头、停一下再发正文，返回连接上读到的全部字节。停的这一下让服务端
    来得及处理请求头、写出拒绝响应：排空请求体的实现会在这里等正文；不排空的
    实现已经把连接关了，正文一到就是 RST。一口气发完抓不住这种回归——服务端
    关连接之前 403 多半已经送达。"""
    import socket
    import time
    s = socket.create_connection(("127.0.0.1", port), timeout=15)
    try:
        s.sendall(head.encode("ascii"))
        time.sleep(pause)
        s.sendall(body)
        data = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        return data
    finally:
        s.close()


def test_rejected_request_with_a_large_body_still_gets_the_4xx(bridge):
    """被拒的请求带着大请求体：关连接之前要把它读掉，否则内核对残留数据回 RST，
    客户端在读到 4xx 之前就收到「连接中止」。Host、Origin、令牌三处拒绝都走同一条路。"""
    b, fake, _box = bridge
    body = json.dumps({"model": "E-MiniMax-M4", "max_tokens": 5, "pad": "x" * 300000,
                       "messages": [{"role": "user", "content": "x"}]}).encode("utf-8")
    head = ("POST /v1/messages HTTP/1.1\r\nHost: %s\r\n%s"
            "Content-Type: application/json\r\nContent-Length: %d\r\n\r\n")
    own = "127.0.0.1:%d" % b.port
    for host_line, extra, want in (
            ("evil.example.com", "", "forbidden host"),
            (own, "Origin: http://evil.example.com\r\n", "forbidden origin"),
            (own, "", "bad bridge token")):
        data = _rejected_in_two_phases(b.port, head % (host_line, extra, len(body)), body)
        assert data.startswith(b"HTTP/1.1 40") and want.encode("ascii") in data, (
            want, data[:120])
    assert fake.calls == [], "被拒的请求不许走到上游"


def test_rejected_request_that_never_sends_its_body_does_not_hold_the_bridge(bridge):
    """声明了 Content-Length 却一个字节正文都不发的被拒连接：排空限时，到点关连接，
    期间别的请求照常得到响应。"""
    import socket
    import time
    b, fake, _box = bridge
    head = ("POST /v1/messages HTTP/1.1\r\nHost: evil.example.com\r\n"
            "Content-Type: application/json\r\nContent-Length: 500000\r\n\r\n")
    s = socket.create_connection(("127.0.0.1", b.port), timeout=15)
    try:
        s.sendall(head.encode("ascii"))
        st, _raw = _get(b, "/health", token="")
        assert st == 200, "一条卡着的被拒连接不许拖住别的请求"
        data, t0 = b"", time.monotonic()
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        took = time.monotonic() - t0
    finally:
        s.close()
    assert data.startswith(b"HTTP/1.1 403"), data[:80]
    assert b"forbidden host" in data
    assert took < wb.DRAIN_TIMEOUT_SECS + 8, took


# ---------------------------------------------------------------- 流式事件序与攒稿线（纯函数级）

def test_events_well_formed_rejects_a_reused_block_index():
    """自检函数自己得先会报：块关了之后 index 不递增（两块共用 0）是坏事件序——只查
    「先 start 后 delta」看不出复用，真出事时客户端把后一块的内容接到前一块上。"""
    def start(i, kind="text"):
        return ("content_block_start", {"index": i, "content_block": {"type": kind}})

    def delta(i, text="x", kind="text_delta"):
        return ("content_block_delta", {"index": i, "delta": {"type": kind, "text": text}})

    def stop(i):
        return ("content_block_stop", {"index": i})
    head, tail = [("message_start", {})], [("message_delta", {}), ("message_stop", {})]
    good = head + [start(0), delta(0), stop(0), start(1), delta(1), stop(1)] + tail
    assert _events_well_formed(good)
    reused = head + [start(0), delta(0), stop(0), start(0), delta(0), stop(0)] + tail
    assert not _events_well_formed(reused), "index 复用必须判坏"
    for bad in (
            head + [start(1), delta(1), stop(1)] + tail,                 # 不从 0 起
            head + [start(0), delta(0), stop(0), start(2), delta(2)] + tail,   # 跳号
            head + [delta(0), start(0), stop(0)] + tail,                 # 没 start 就 delta
            head + [start(0), stop(0), delta(0)] + tail,                 # stop 后还有同号 delta
            [start(0), delta(0), stop(0)] + tail,                        # 缺 message_start
            head + [start(0), delta(0), stop(0), ("message_stop", {}), start(1)]):  # stop 不是最后
        assert not _events_well_formed(bad), bad


def test_whitespace_after_a_tool_block_never_becomes_its_own_text_block():
    """工具块之后只剩空白（模型习惯性收个尾换行）：不单独成一个只含空白的文本块。
    空白先扣着，非空白来了连着它一起发（不丢）；收尾时丢弃。扣的只是工具块之后
    那一截——工具块之前的空白照常进正文。"""
    call = {"id": "toolu_1", "name": "read_file", "arguments": '{"path":"a.txt"}'}
    rec = _Sse()
    live = wb._LiveStream(rec, True)
    live.start("E-MiniMax-M4")
    live.flush()                                   # 不攒稿，等价于已经实时下发
    live.on_text("前文")
    live.on_tool_call(call)
    live.on_text("\n")
    live.on_text("  \n")
    live.finish(True, wb._Usage())
    assert _stream_texts(rec.events) == ["前文"], _stream_texts(rec.events)
    kinds = [o["content_block"]["type"] for _t, e, o in rec.events if e == "content_block_start"]
    assert kinds == ["text", "tool_use"]
    assert _events_well_formed([(e, o) for _t, e, o in rec.events])
    rec = _Sse()
    live = wb._LiveStream(rec, True)
    live.start("E-MiniMax-M4")
    live.flush()
    live.on_text("前文\n")
    live.on_tool_call(call)
    live.on_text("\n")
    live.on_text("后文")
    live.finish(True, wb._Usage())
    assert _stream_texts(rec.events) == ["前文\n", "\n后文"], _stream_texts(rec.events)
    kinds = [o["content_block"]["type"] for _t, e, o in rec.events if e == "content_block_start"]
    assert kinds == ["text", "tool_use", "text"]


def test_tool_stream_drops_the_trailing_whitespace_only_text_block(bridge):
    """端到端：前文 + 工具块 + 一个尾换行 → 一个文本块加一个 tool_use 块，不冒出第三个
    只装着换行的文本块；尾换行后面还有正文时连着一起发。"""
    b, fake, _box = bridge
    out = _run_stream_with_tool_call(b, fake, [_events(["前文 ", _GOOD_CALL, "\n"])])
    kinds = [o["content_block"]["type"] for _t, e, o in out if e == "content_block_start"]
    assert kinds == ["text", "tool_use"] and _text_of(out) == "前文 ", out
    assert _events_well_formed([(e, o) for _t, e, o in out])
    out = _run_stream_with_tool_call(b, fake, [_events(["前文 ", _GOOD_CALL, "\n", "后文"])])
    kinds = [o["content_block"]["type"] for _t, e, o in out if e == "content_block_start"]
    assert kinds == ["text", "tool_use", "text"] and _stream_texts(out) == ["前文 ", "\n后文"], out


# ---------------------------------------------------------------- 实时性：上游没结束就下发

def _dribble(fake, hook=None):
    """让假上游按事件逐块吐（一次 read1 一个事件）。hook 给了就在每块吐出之前调
    (第几块, 这一块的字节)。返回「已经吐出的块号」列表。"""
    served = []

    def spy(i, piece):
        if hook is not None:
            hook(i, piece)
        served.append(i)

    fake.dribble = True
    fake.stream_hook = spy
    return served


class _Ledger:
    """上游每吐一块之前，writer 里已经有几段 text_delta。实时性只在这个瞬间看得见：
    「攒到收尾一次发」与「边收边发」的最终事件序一模一样。"""

    def __init__(self, sse):
        self.sse, self.before, self.pieces = sse, {}, {}

    def __call__(self, i, piece):
        self.before[i] = len(_stream_texts(self.sse.events))
        self.pieces[i] = piece

    def index_of(self, etype):
        return next(i for i, p in self.pieces.items() if ('"type": "%s"' % etype).encode() in p)


def test_tool_stream_sends_long_text_before_the_upstream_finishes(bridge):
    """带工具的长正文分多块到达：累计过了攒稿线的那一拍就实时下发，之后边收边发——
    上游还没吐 task_done，客户端已经拿到正文（首包提前就是这条路径的目的）。把
    「超长即转实时下发」去掉（内容攒到收尾一次发），最终事件序一模一样，只有在上游
    吐 task_done 之前看 writer 里有没有正文才分得出来。不带工具的流没有攒稿，第一个
    delta 一到就下发。"""
    b, fake, _box = bridge
    sse = _Sse()
    ledger = _Ledger(sse)
    _dribble(fake, ledger)
    chunks = ["字" * 200] * 10                       # 每块 200 字：第 8 块累计 1600，过线
    out = _run_stream_with_tool_call(b, fake, [_events(chunks)], sse=sse)
    # 事件块依次是：task_started、10 个 text_delta、sensor_event、final_answer、task_done
    assert len(ledger.pieces) == 14, sorted(ledger.pieces)
    assert [ledger.before[i] for i in range(1, 11)] == [0] * 8 + [1, 2], ledger.before
    assert ledger.before[ledger.index_of("task_done")] == 3, "task_done 之前就该有 3 段正文下发"
    assert _text_of(out) == "".join(chunks)
    assert _events_well_formed([(e, o) for _t, e, o in out])
    sse = _Sse()
    ledger = _Ledger(sse)
    _dribble(fake, ledger)
    _run_stream(b, fake, [_events(["alpha", " beta"])], sse=sse)
    assert [ledger.before[i] for i in (1, 2)] == [0, 1], ledger.before


# ---------------------------------------------------------------- 攒稿期探活

class _ProbedSse:
    """数探活行的 writer：comment() 是攒稿期写的那行 SSE 注释，记下每次探活时已经
    写出的事件数；fail_comment 时写失败（客户端已断开）。"""

    def __init__(self, fail_comment=False):
        self.events = []
        self.comments = []
        self.fail_comment = fail_comment
        self.closed = 0

    def event(self, etype, obj):
        self.events.append((0, etype, obj))

    def comment(self):
        self.comments.append(len(self.events))
        if self.fail_comment:
            raise ConnectionAbortedError("client gone")

    def close(self):
        self.closed += 1


_PACE = 0.12          # 上游每块之间停的时长：探活间隔（测试里缩到 0.02 秒）的几倍


def test_keepalive_probes_the_client_while_a_short_reply_is_held(bridge, monkeypatch):
    """带工具的短正文先攒着（判出拒答要能丢掉再追问），攒稿期间客户端一个字节都收
    不到——这段时间断开无从感知，追问照常发起、白建一个上游任务。另起线程定期写
    一行 SSE 注释探活。不攒稿的流不写。"""
    b, fake, _box = bridge
    monkeypatch.setattr(wb, "KEEPALIVE_SECS", 0.02)
    sse, seen = _ProbedSse(), {}

    def slow(i, piece):
        time.sleep(_PACE)
        if b'"task_done"' in piece and "first_done" not in seen:
            seen["first_done"] = (len(sse.comments), len(sse.events))

    _dribble(fake, slow)
    out = _run_stream_with_tool_call(b, fake, [_events([_REFUSAL]), _events([_GOOD_CALL])], sse=sse)
    # 第一轮 task_done 之前只写出过 message_start，这期间探活写过好几行
    assert seen["first_done"][1] == 1, seen
    assert seen["first_done"][0] >= 2 and min(sse.comments) == 1, (seen, sse.comments[:5])
    assert _tool_use_names(out) == ["read_file"] and _names(out)[-1] == "message_stop"
    # 不攒稿（不带工具）的流不写探活行
    sse = _ProbedSse()
    _dribble(fake, lambda _i, _p: time.sleep(_PACE))
    out = _run_stream(b, fake, [_events(["直接下发"])], sse=sse)
    assert sse.comments == [] and _names(out)[-1] == "message_stop"


def _wait_then_pace(sse):
    """读流吐每块之前：先等探活至少跑过一次（最多 1 秒），再停 _PACE——「探活写失败」
    确定发生在读流吐第一个事件之前，「吐完第一个事件就停」才是确定的断言。"""
    def hook(_i, _piece):
        deadline = time.time() + 1.0
        while not sse.comments and time.time() < deadline:
            time.sleep(0.005)
        time.sleep(_PACE)
    return hook


def test_a_failed_keepalive_write_stops_the_turn_and_skips_the_retry(bridge, monkeypatch):
    """探活写不出去 = 客户端已经断开：置 stop，读流在下一个事件后停下、不再发起追问
    （断开了还建一个上游任务，白烧一次额度），此后一个字节都不写；lanz 会话照常清理。
    对照：同样的时序、探活写得出去，追问照发、结果下发。"""
    b, fake, _box = bridge
    monkeypatch.setattr(wb, "KEEPALIVE_SECS", 0.02)
    sse = _ProbedSse(fail_comment=True)
    served = _dribble(fake, _wait_then_pace(sse))
    out = _run_stream_with_tool_call(b, fake, [_events([_REFUSAL]), _events([_GOOD_CALL])], sse=sse)
    assert _names(out) == ["message_start"], out
    assert len(fake.tasks) == 1 and fake.deleted == ["conv_1"], fake.tasks
    assert served == [0], served                 # 吐完第一个事件（task_started）就停，没往下读
    b2, fake2 = _new_bridge([_events([_REFUSAL]), _events([_GOOD_CALL])])
    sse2 = _ProbedSse()
    served2 = _dribble(fake2, lambda _i, _p: time.sleep(_PACE))
    out = _run_stream_with_tool_call(b2, fake2, fake2.events, sse=sse2)
    assert _tool_use_names(out) == ["read_file"] and _names(out)[-1] == "message_stop", out
    assert len(fake2.tasks) == 2 and sse2.comments, (len(fake2.tasks), sse2.comments)
    assert len(served2) == 10, served2           # 两轮各 5 个事件全读完


# ---------------------------------------------------------------- 流式的收尾：重复 final_answer、用量、反向路径

def test_final_answer_is_fed_once_even_if_the_upstream_sends_it_twice(bridge):
    """上游不发 text_delta、只发 final_answer，而且连发两次（同一份内容）：只喂一次。
    再喂一遍正文会出两遍；带工具时同一个调用出两个 tool_use 块——Bash / git 这类
    不幂等的调用会执行两遍。非流式路径早挡住了，流式同口径。"""
    b, fake, _box = bridge
    done = {"type": "task_done"}
    answer = {"type": "final_answer", "data": "你好世界", "task_status": "success"}
    fake.events = [[dict(answer), dict(answer), done]]
    st, _ct, raw = _post(b, "/v1/messages", _stream_body())
    assert st == 200 and "".join(_texts(_sse_events(raw))) == "你好世界", raw[:300]
    answer = {"type": "final_answer", "data": _GOOD_CALL, "task_status": "success"}
    out = _run_stream_with_tool_call(b, fake, [[dict(answer), dict(answer), done]])
    assert _tool_use_names(out) == ["read_file"] and _names(out)[-1] == "message_stop", out
    fake.events = [[dict(answer), dict(answer), done]]
    st, _ct, raw = _post(b, "/v1/messages", dict(_stream_body(), stream=False, tools=_tools()))
    assert [c["type"] for c in json.loads(raw)["content"]] == ["tool_use"], raw[:300]


_TWO_USAGE = [
    {"type": "task_started"},
    {"type": "text_delta", "data": "你好"},
    {"type": "usage", "input_tokens": 10, "output_tokens": 2, "cache_read": 1},
    {"type": "usage", "input_tokens": 5, "output_tokens": 3, "cache_read": 2},
    {"type": "final_answer", "data": "你好", "task_status": "success"},
    {"type": "task_done"}]


def test_usage_events_add_up_on_both_paths(bridge):
    """同一个任务连发多个 usage 事件、或追问的两轮各发一个：累加，不是后到的覆盖
    先到的——否则后一轮的用量把前一轮抹掉，界面上的 token 读数偏小。流式与非流式
    同口径。没有 usage 事件、只有回合遥测时从遥测取。"""
    b, fake, _box = bridge
    fake.events = [list(_TWO_USAGE)]
    st, _ct, raw = _post(b, "/v1/messages", dict(_stream_body(), stream=False))
    assert st == 200 and json.loads(raw)["usage"] == {
        "input_tokens": 15, "output_tokens": 5, "cache_read_input_tokens": 3}, raw[:300]
    fake.events = [list(_TWO_USAGE)]
    st, _ct, raw = _post(b, "/v1/messages", _stream_body())
    usage = [d["usage"] for e, d in _sse_events(raw) if e == "message_delta"][0]
    assert (usage["input_tokens"], usage["output_tokens"]) == (15, 5), usage
    # 追问两轮各带一个 usage：两轮相加
    fake.events = [_events([_REFUSAL], usage={"input_tokens": 10, "output_tokens": 1, "cache_read": 0}),
                   _events([_GOOD_CALL], usage={"input_tokens": 20, "output_tokens": 4, "cache_read": 0})]
    out = _run_stream_with_tool_call(b, fake, fake.events)
    usage = [o["usage"] for _t, e, o in out if e == "message_delta"][0]
    assert (usage["input_tokens"], usage["output_tokens"]) == (30, 5), usage
    telemetry = [{"type": "text_delta", "data": "你好"},
                 {"type": "telemetry_event", "event_type": "turn",
                  "detail": {"input_tokens": 7, "output_tokens": 4, "cache_read": 0}},
                 {"type": "final_answer", "data": "你好", "task_status": "success"},
                 {"type": "task_done"}]
    fake.events = [telemetry]
    st, _ct, raw = _post(b, "/v1/messages", dict(_stream_body(), stream=False))
    usage = json.loads(raw)["usage"]
    assert (usage["input_tokens"], usage["output_tokens"]) == (7, 4), usage


class _DroppingSse:
    """写到第 fail_after 次开始失败的 writer：客户端断开后往 socket 写会抛。"""

    def __init__(self, fail_after):
        self.events = []
        self.writes = 0
        self.fail_after = fail_after
        self.closed = 0

    def event(self, etype, obj):
        self.writes += 1
        self.events.append((0, etype, obj))
        if self.writes >= self.fail_after:
            raise ConnectionAbortedError("client gone")

    def close(self):
        self.closed += 1


def test_a_disconnected_client_stops_the_stream_and_still_cleans_up(bridge):
    """客户端在流中途断开（写失败）：置 stop 后一个字节都不再写——没有 message_stop、
    没有 error；读流在下一个事件后停下，不把上游剩下的内容读完；lanz 会话照常清理，
    不残留在账号里。断开不是上游出错，不记进 last_error。"""
    b, fake, _box = bridge
    served = _dribble(fake)
    sse = _DroppingSse(fail_after=4)   # message_start、块开始、第 1 个 delta 写出；第 2 个 delta 写失败
    out = _run_stream_with_tool_call(b, fake, [_events(["字" * 60] * 30)], sse=sse)
    assert _names(out) == ["message_start", "content_block_start",
                           "content_block_delta", "content_block_delta"], out
    assert sse.writes == 4 and sse.closed >= 1
    # 上游共 34 块（task_started + 30 个 text_delta + sensor + final_answer + task_done）；
    # 断开被感知后只多读了 1 块——正是触发那次失败写入的第 27 个 text_delta
    assert len(served) == 28, len(served)
    assert fake.deleted == ["conv_1"] and b._state["last_error"] is None


def test_an_upstream_error_event_ends_the_stream_with_error_and_keeps_what_was_sent(bridge):
    """上游在流中途发 error 事件：以 error 事件收尾、记下原因；已经下发出去的正文
    保留；不以 message_stop 装作正常结束。什么都没发出去时也一样。"""
    b, fake, _box = bridge
    boom = {"type": "error", "message": "上游炸了"}
    out = _run_stream_with_tool_call(b, fake, [_events(["字" * 60] * 30, extra=[boom])])
    assert _names(out)[-1] == "error" and "message_stop" not in _names(out), out
    assert "message_delta" not in _names(out)
    assert _text_of(out) == "字" * 1800
    err = [o for _t, e, o in out if e == "error"][-1]["error"]
    assert err["type"] == "api_error" and "上游炸了" in err["message"]
    assert "上游炸了" in (b._state["last_error"] or "")
    assert fake.deleted == ["conv_1"]
    out = _run_stream_with_tool_call(b, fake, [[{"type": "task_started"}, boom, {"type": "task_done"}]])
    assert _names(out) == ["message_start", "error"], out


# ---------------------------------------------------------------- 追问失败怎么收尾

_LONG = "这一步先把背景交代清楚。" * 200        # 2600 字，远超攒稿线，追问中会实时下发


def _assert_failed_mid_stream(out, b, tools, sent):
    """追问已经发出内容之后失败：以 error 事件收尾；第一轮的拒答原文不许接在后面，
    也不许按 end_turn 正常收尾（流里有 tool_use 块却 end_turn 是自相矛盾的事件序）。"""
    names = _names(out)
    assert names[0] == "message_start" and names[-1] == "error", names
    assert "message_delta" not in names and "message_stop" not in names, names
    assert _text_of(out) == sent and _REFUSAL not in _text_of(out), _text_of(out)[-80:]
    assert _tool_use_names(out) == tools, out
    err = [o for _t, e, o in out if e == "error"][-1]["error"]
    assert err["type"] == "api_error" and err["message"], out
    assert b._state["last_error"] == err["message"]


@pytest.mark.parametrize("second,tools,sent", [
    pytest.param(_events([_LONG], extra=[{"type": "error", "message": "上游炸了"}]),
                 [], _LONG, id="long-then-error"),
    pytest.param(_events([_LONG], final_status="failed"), [], _LONG, id="long-then-failed"),
    pytest.param(_events(["好的，", _GOOD_CALL], final_status="failed"),
                 ["read_file"], "好的，", id="tool-then-failed"),
    pytest.param(_events(["好的，", _GOOD_CALL], extra=[{"type": "error", "message": "上游炸了"}]),
                 ["read_file"], "好的，", id="tool-then-error"),
])
def test_retry_that_fails_after_it_already_sent_content_does_not_fall_back(bridge, second, tools, sent):
    """追问那一轮已经实时发出内容（长正文过了攒稿线、或已发出工具块）之后才失败：
    发出去的撤不回——再回落去下发第一轮回复，就是两段拼接（正文后面突兀接一句拒答；
    或 tool_use 块后面接拒答文本、还按 end_turn 收尾），而且失败被完全掩盖、没有
    error 事件。按流中途失败处理：保留已发出的，以 error 收尾、记下原因。"""
    b, fake, _box = bridge
    out = _run_stream_with_tool_call(b, fake, [_events([_REFUSAL]), second])
    _assert_failed_mid_stream(out, b, tools, sent)
    assert len(fake.tasks) == 2 and fake.deleted == ["conv_1"]


def _fail_create(monkeypatch, exc, nth=2, every=False):
    """让第 nth 次建任务（1 起）抛 exc；every 时从那一次起每次都抛。"""
    orig, seen = wb.wm.create_task, {"n": 0}

    def create(opener, cookie, query, model, **kw):
        seen["n"] += 1
        if seen["n"] == nth or (every and seen["n"] > nth):
            raise exc
        return orig(opener, cookie, query, model, **kw)

    monkeypatch.setattr(wb.wm, "create_task", create)
    return seen


def _assert_auth_failure(out, b, needle):
    names = _names(out)
    assert names[-1] == "error" and "message_stop" not in names and "message_delta" not in names, names
    err = [o for _t, e, o in out if e == "error"][-1]["error"]
    assert err["type"] == "authentication_error" and needle in err["message"], out
    assert needle in (b._state["last_error"] or "")
    assert _REFUSAL not in _text_of(out)


def test_retry_that_loses_the_sso_session_is_an_auth_error_not_a_normal_reply(bridge, monkeypatch):
    """追问期间 SSO 失效：如实按鉴权失败收尾——回落成「正常回复」的话没有 error 事件、
    last_error 是空的，CLI 拿不到重新登录的信号，用户只看到第一轮的拒答。流式的两个
    阶段（建追问任务、读追问事件流）都一样；鉴权失效后不再新建任务。"""
    b, fake, _box = bridge
    wm = wb.wm
    out = _run_stream_with_tool_call(b, fake, [_events([_REFUSAL]),
                                               wm.WebAuthError("SSO 过期（事件流 401）")])
    _assert_auth_failure(out, b, "SSO 过期")
    assert len(fake.tasks) == 2 and fake.deleted == ["conv_1"]
    b2, fake2 = _new_bridge([_events([_REFUSAL])])
    _fail_create(monkeypatch, wm.WebAuthError("SSO 过期（建任务 302）"), nth=2)
    out = _run_stream_with_tool_call(b2, fake2, fake2.events)
    _assert_auth_failure(out, b2, "SSO 过期")
    assert len(fake2.tasks) == 1, "鉴权失效后再新建一个任务也是失败，不白跑"
    assert fake2.deleted == ["conv_1"]
    # 非流式读追问事件流时失效：401（同一条规矩）
    b3, fake3 = _new_bridge([_events([_REFUSAL]), wm.WebAuthError("SSO 过期（事件流 401）")])
    json_out = []
    b3.handle_messages(dict(_stream_body(), stream=False, tools=_tools()),
                       lambda st, obj: json_out.append((st, obj)), lambda: None)
    assert json_out[-1][0] == 401 and json_out[-1][1]["error"]["type"] == "authentication_error"


def test_buffered_retry_that_loses_the_sso_session_is_an_auth_error(monkeypatch):
    """非流式的两个阶段（建追问任务、读追问事件流）追问期间 SSO 失效：同样回 401，不回落成第一轮的
    拒答正文。"auth:" 只是内部分流的记号，不进 last_error——它会原样进 /api/lanzi/status。"""
    wm = wb.wm
    b, fake = _new_bridge([_events([_REFUSAL])])
    _fail_create(monkeypatch, wm.WebAuthError("SSO 过期（建任务 302）"), nth=2)
    json_out = []
    b.handle_messages(dict(_stream_body(), stream=False, tools=_tools()),
                      lambda st, obj: json_out.append((st, obj)), lambda: None)
    assert json_out[-1][0] == 401, json_out
    assert json_out[-1][1]["error"]["type"] == "authentication_error"
    assert _REFUSAL not in json.dumps(json_out[-1][1], ensure_ascii=False), "拒答正文不能当成正常回复"
    assert "SSO 过期" in (b._state["last_error"] or ""), "重新登录的信号要留下"
    assert not b._state["last_error"].startswith("auth:"), b._state["last_error"]
    assert len(fake.tasks) == 1, "鉴权失效后再新建一个任务也是失败，不白跑"
    assert fake.deleted == ["conv_1"]
    b2, fake2 = _new_bridge([_events([_REFUSAL]), wm.WebAuthError("SSO 过期（事件流 401）")])
    json_out = []
    b2.handle_messages(dict(_stream_body(), stream=False, tools=_tools()),
                       lambda st, obj: json_out.append((st, obj)), lambda: None)
    assert json_out[-1][0] == 401
    assert "SSO 过期" in (b2._state["last_error"] or "") and not b2._state["last_error"].startswith("auth:"), \
        b2._state["last_error"]


def test_retry_create_raising_a_non_web_error_does_not_escape_the_stream(bridge, monkeypatch):
    """追问建任务抛的不是 WebError（http.client.IncompleteRead / BadStatusLine——urllib
    不包装这类异常）：不能穿出流式处理——那会把流掐断，客户端既没有回复也没有 error。
    按追问失败处理：续发不行还有新建兜底；两次都不行就回落，第一轮回复不丢。"""
    wm = wb.wm
    b, fake, _box = bridge
    _fail_create(monkeypatch, http.client.IncompleteRead(b""), nth=2)
    try:
        out = _run_stream_with_tool_call(b, fake, [_events([_REFUSAL]), _events([_GOOD_CALL])])
    except Exception as e:                     # noqa: BLE001 —— 穿出来就是要抓的回归
        pytest.fail("追问建任务的异常穿出了流式处理：%r" % e)
    assert _tool_use_names(out) == ["read_file"], out
    assert fake.deleted == ["conv_1", "conv_2"]          # 兜底新建的会话收尾一并删
    b2, fake2 = _new_bridge([_events([_REFUSAL])])
    _fail_create(monkeypatch, http.client.BadStatusLine("garbage"), nth=2, every=True)
    try:
        out = _run_stream_with_tool_call(b2, fake2, fake2.events)
    except Exception as e:                     # noqa: BLE001
        pytest.fail("追问建任务的异常穿出了流式处理：%r" % e)
    assert _text_of(out) == _REFUSAL and _names(out)[-1] == "message_stop", out
    assert fake2.deleted == ["conv_1"]


# ---------------------------------------------------------------- 建任务失败的形态（端到端）

def test_a_business_failure_at_task_creation_is_a_4xx_json(bridge):
    """任务创建阶段 lanz 回业务性失败（内容安全、额度、权限）：不论带不带工具、流式
    与否，都回 4xx 的标准 JSON——重试代理不对 4xx 重试，会话不会一直转圈；也不去读
    事件流。"""
    b, fake, _box = bridge
    for extra in ({"stream": True}, {"stream": False}, {"stream": True, "tools": _tools()}):
        fake.create_reply = (200, {"code": 1001, "message": "内容安全拦截"})
        st, ct, raw = _post(b, "/v1/messages", dict(_stream_body(), **extra))
        assert st == 422 and "application/json" in ct, (extra, st, raw[:200])
        assert "内容安全拦截" in raw and json.loads(raw)["type"] == "error"
    assert fake.tasks == [] and fake.deleted == []
    assert not [c for c in fake.calls if c["url"].endswith("/stream")]
    assert "内容安全拦截" in b._state["last_error"]


def test_a_truncated_response_at_task_creation_is_a_502_json(bridge):
    """建任务时上游的响应不完整（IncompleteRead）：可重试的网络错误，回 502 JSON 让
    重试代理再试；不是 500、更不是穿出处理线程。"""
    b, fake, _box = bridge
    for extra in ({"stream": True}, {"stream": False}):
        fake.next_create = http.client.IncompleteRead(b"")
        st, ct, raw = _post(b, "/v1/messages", dict(_stream_body(), **extra))
        assert st == 502 and "application/json" in ct, (extra, st, raw[:200])
        assert "响应不完整" in raw


# ---------------------------------------------------------------- 安全收口：Host / Origin 变体

def _raw_request(port, payload, timeout=10):
    """裸 socket 发一个请求、读到连接关闭为止。有些变体 http.client 发不出去
    （HTTP/1.0 无 Host、空头），只能自己拼。"""
    import socket
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall(payload)
        data = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        return data
    finally:
        s.close()


def test_bridge_rejects_the_same_host_and_port_on_https(bridge):
    """Origin 不比 scheme 的话，https://127.0.0.1:<监听端口> 会被当成同源放行：桥接只
    监听明文口，https 源不可能是它自己——本机同一 host、同一端口的 https 页面不该借道
    消耗账号额度。对照：同一个 host 与端口，http 的放行（过了 Origin 关，停在令牌）。"""
    b, fake, _box = bridge
    for origin in ("https://127.0.0.1:%d", "https://localhost:%d", "HTTPS://127.0.0.1:%d",
                   "https://127.0.0.1"):
        st, _ct, raw = _post(b, "/v1/messages", _stream_body(), token="",
                             extra={"Origin": _fmt(origin, b.port)})
        assert st == 403 and "forbidden origin" in raw, origin
    assert fake.calls == []
    st, _ct, _raw = _post(b, "/v1/messages", _stream_body(), token="",
                          extra={"Origin": "http://127.0.0.1:%d" % b.port})
    assert st == 401, "同源的 http Origin 应当过 Origin 关、停在令牌"


def _fmt(host, port):
    """把变体里的 %d 换成监听端口（不能走 % 格式化：URL 转义里本来就带 %2e）。"""
    return host.replace("%d", str(port))


_HOST_LOOKALIKES = (
    "127.0.0.1.", "127.0.0.1:%d.", "127.0.0.1: %d", "127.0.0.0.1", "0.0.0.0", "0.0.0.0:%d",
    "localhost.", "localhost:80@evil.com", "127.0.0.1:%d@evil.com", "localhost.evil.com",
    "[::ffff:127.0.0.1]", "[::ffff:127.0.0.1]:%d", "[::1", "127.0.0.1 %d", "127.0.0.1:%d extra",
    "evil.example.com",
)
_LOCAL_HOSTS = ("127.0.0.1:%d", "localhost:%d", "LOCALHOST:%d", "127.0.0.1", "localhost",
                "[::1]:%d", "[::1]")


@pytest.mark.parametrize("host", _HOST_LOOKALIKES)
def test_bridge_rejects_host_lookalikes(bridge, host):
    """Host 收口的反向用例：尾点、补零写法、0.0.0.0、IPv4 映射地址、带 userinfo、
    夹空格——看着像本机、其实不是 Host 头意义上的本机，一律 403（拦 DNS rebinding）。"""
    b, fake, _box = bridge
    st, raw = _get(b, "/health", token="", host=_fmt(host, b.port))
    assert st == 403 and "forbidden host" in raw, (host, st)
    assert fake.calls == []


@pytest.mark.parametrize("host", _LOCAL_HOSTS)
def test_bridge_accepts_only_the_local_host_forms(bridge, host):
    """Host 收口的正向用例：回环地址 / localhost（不分大小写）/ [::1]，带不带端口都认。"""
    b, _fake, _box = bridge
    st, raw = _get(b, "/health", token="", host=_fmt(host, b.port))
    assert st == 200 and json.loads(raw)["ok"] is True, (host, st, raw[:120])


def test_bridge_rejects_a_request_without_a_host_header(bridge):
    """没有 Host（HTTP/1.0）或 Host 是空的：无从判断是不是打给本机的，一律拒。"""
    b, _fake, _box = bridge
    for payload in (b"GET /health HTTP/1.0\r\n\r\n",
                    b"GET /health HTTP/1.1\r\nHost: \r\nConnection: close\r\n\r\n"):
        data = _raw_request(b.port, payload)
        assert data.startswith(b"HTTP/1.1 403") and b"forbidden host" in data, data[:120]


_ORIGIN_LOOKALIKES = (
    "null",
    "http://127.0.0.1",               # 无端口 = 默认 80
    "http://localhost",
    "http://127.0.0.1:0",
    "http://127.0.0.1:65536",
    "HTTP://127.0.0.1:%d",            # 大写 scheme
    "https://127.0.0.1:%d",           # 同 host 同端口，但不是 http
    "http://user@127.0.0.1:%d",       # 带 userinfo
    "http://user:pw@localhost:%d",
    "http://127.0.0.1:%d.",           # 端口后面多一个点
    "http://127.0.0.1:%d0",           # 端口后面多一个 0
    "http://127.0.0.1.evil.com:%d",
    "http://127.0.0.1:%d.evil.com",
    "http://127%2e0%2e0%2e1:%d",
    "ftp://127.0.0.1:%d",
    "//127.0.0.1:%d",
    "http:127.0.0.1:%d",
    "http://evil.example.com",
    "http://evil.example.com#http://127.0.0.1:%d",
    "http://evil.example.com/127.0.0.1:%d",
)


def test_bridge_rejects_origin_lookalikes(bridge):
    """Origin 收口的反向用例（写方法带 Origin 必须与监听端口同源）：null、无端口、
    端口不对、大写 scheme、https、userinfo、IPv6 字面量以外的仿冒、外域、夹 # 的拼接，
    一律 403；本机别的端口也是跨源。带方括号的 [::1] 与 127.0.0.1 同属本机同源形式，
    正向用例里放行。"""
    b, fake, _box = bridge
    origins = [_fmt(o, b.port) for o in _ORIGIN_LOOKALIKES]
    origins.append("http://127.0.0.1:%d" % (b.port + 1))
    for origin in origins:
        st, _ct, raw = _post(b, "/v1/messages", _stream_body(), token="", extra={"Origin": origin})
        assert st == 403 and "forbidden origin" in raw, (origin, st)
    assert fake.calls == []


def test_bridge_accepts_only_the_same_origin_forms(bridge):
    """Origin 收口的正向用例：同 host 同端口的 http，带不带末尾斜杠、host 不分大小写
    都算同源。Host 头自己带别的端口时，Origin 与监听端口同源也不放行。"""
    b, fake, _box = bridge
    for origin in ("http://127.0.0.1:%d", "http://127.0.0.1:%d/", "http://LOCALHOST:%d",
                   "http://localhost:%d", "http://[::1]:%d"):
        fake.events = [_events(["ok"])]
        st, _ct, raw = _post(b, "/v1/messages", dict(_stream_body(), stream=False),
                             extra={"Origin": origin % b.port})
        assert st == 200, (origin, st, raw[:160])
    fake.events = [_events(["ok"])]
    st, _ct, raw = _post(b, "/v1/messages", dict(_stream_body(), stream=False),
                         host="127.0.0.1:%d" % (b.port + 1),
                         extra={"Origin": "http://127.0.0.1:%d" % b.port})
    assert st == 403 and "forbidden origin" in raw


def test_read_methods_do_not_check_origin_the_token_does(bridge):
    """读方法不查 Origin（浏览器表单跨源发不出带 JSON 体 + 自定义头的 GET）：靠令牌。"""
    b, _fake, _box = bridge
    st, _raw = _get(b, "/v1/models", extra={"Origin": "http://evil.example.com"})
    assert st == 200
    st, _raw = _get(b, "/v1/models", token="", extra={"Origin": "http://evil.example.com"})
    assert st == 401


# ---------------------------------------------------------------- 写流互斥、非流式的审计留痕、Host 精确比对

class _NoLock:
    """不互斥的假锁（对照用）：与产品写锁同形——acquire(timeout) 立刻成功、release 空操作，
    这样「不互斥会怎样」的对照跑的是与真锁同一段代码路径。"""

    def acquire(self, timeout=None):
        return True

    def release(self):
        pass


def _race_a_keepalive_against_a_half_written_event(live):
    """事件写到一半时让探活来写，返回 (探活有没有等, 写入顺序)。"""
    import threading

    written = []
    entered, release = threading.Event(), threading.Event()

    class HalfWaySse:
        def event(self, etype, obj):
            written.append("event:%s:begin" % etype)
            if etype == "content_block_delta":
                entered.set()
                release.wait(2)
            written.append("event:%s:end" % etype)

        def comment(self):
            written.append("keepalive")

    live.sse = HalfWaySse()
    writer = threading.Thread(target=live._emit_text, args=("正文",))
    writer.start()
    assert entered.wait(2), "事件没写到一半"
    probe = threading.Thread(target=live.keepalive)
    probe.start()
    probe.join(0.3)
    waited = probe.is_alive()
    release.set()
    writer.join(2)
    probe.join(2)
    return waited, written


def test_the_keepalive_waits_while_an_event_is_being_written():
    """事件在处理请求的线程里写，攒稿期间的探活在另一条线程里写，写的是同一个 socket：
    两路写要互斥——探活那行注释插进一个事件的字节中间，客户端就解析出一个坏事件。"""
    waited, written = _race_a_keepalive_against_a_half_written_event(wb._LiveStream(None, tools_on=False))
    assert waited, "事件还没写完，探活不许往同一个 socket 里写"
    assert written.index("keepalive") > written.index("event:content_block_delta:end"), written
    # 对照：不互斥——探活当场插进事件中间
    free = wb._LiveStream(None, tools_on=False)
    free._wlock = _NoLock()
    waited, written = _race_a_keepalive_against_a_half_written_event(free)
    assert not waited and written.index("keepalive") < written.index("event:content_block_delta:end"), written


def _buffered_with_audit(path, events):
    """非流式跑一轮，返回 ((状态, 响应体), 审计事件列表)。日志是追加写的，每种情形各给一个文件。"""
    fake = _FakeLanz(events)
    b = wb.WebBridge(get_cookie=lambda: "nsession_id=abc", port=0, opener_factory=lambda: fake,
                     token=TOKEN, audit_path=str(path))
    out = []
    b.handle_messages(dict(_stream_body(), stream=False, tools=_tools()),
                      lambda st, obj: out.append((st, obj)), lambda: None)
    return out[-1], _audit_events(path)


def test_the_buffered_path_leaves_a_trace_when_a_stream_breaks(tmp_path):
    """非流式路径的审计与流式路径对齐：第一轮的流没读完、追问回来还是拒答、追问的流没读完
    ——三种情形日志里各有一条对应的，事后看得出断在哪一步。"""
    wm = wb.wm
    # 第一轮的流没读完
    (st, body), ev = _buffered_with_audit(tmp_path / "first.log", [wm.WebError("事件流 502")])
    assert st == 422, (st, body)
    kinds = [e["event"] for e in ev]
    assert kinds == ["request", "turn"], kinds
    assert ev[1]["err"].startswith("流没读完：") and "事件流 502" in ev[1]["err"], ev[1]
    # 追问回来还是一条拒答：回落第一轮
    (st, body), ev = _buffered_with_audit(tmp_path / "refused.log",
                                          [_events([_REFUSAL]), _events([_REFUSAL])])
    assert st == 200 and body["content"] == [{"type": "text", "text": _REFUSAL}], (st, body)
    kinds = [e["event"] for e in ev]
    assert kinds == ["request", "turn", "retry_begin", "retry_result", "retry_fallback"], kinds
    by = [e for e in ev if e["event"] in ("retry_result", "retry_fallback")]
    assert by[0]["usable"] is False and by[1]["reason"] == "又是一条拒答", by
    # 追问的流没读完
    (st, body), ev = _buffered_with_audit(tmp_path / "retry.log",
                                          [_events([_REFUSAL]), wm.WebError("追问流断了")])
    assert st == 422 and "追问流断了" in body["error"]["message"], (st, body)
    kinds = [e["event"] for e in ev]
    assert kinds == ["request", "turn", "retry_begin", "retry_result"], kinds
    assert ev[-1]["err"].startswith("追问的流没读完：") and ev[-1]["usable"] is False, ev[-1]


def test_a_cleanup_failure_after_the_headers_could_not_be_sent_stays_an_error(bridge, monkeypatch):
    """流式响应头没发出去（send_sse 抛）之后清理会话，清理自己再抛别的异常：不许盖掉这一支
    ——穿到处理线程的话，客户端既没有响应也没有错误体。"""
    b, _fake, _box = bridge

    def boom():
        raise RuntimeError("响应头发不出去")

    def cleanup_boom(*_a, **_k):
        raise RuntimeError("Crypto 内部错误")

    monkeypatch.setattr(wb.wm, "delete_conversation", cleanup_boom)
    b.handle_messages(_stream_body(), lambda st, obj: pytest.fail("头没发出去时不该再回 JSON"), boom)
    assert "响应头发不出去" in (b._state["last_error"] or "")
    # 对照：清理不包异常——同一个场景异常穿出 handle_messages
    src = textwrap.dedent(inspect.getsource(wb.WebBridge._stream_live))
    guarded = ("        try:\n            if conv_id:\n"
               "                wm.delete_conversation(opener, cookie, conv_id)\n"
               "        except Exception:\n            pass\n")
    assert src.count(guarded) == 1, "变异锚点应当恰好出现一次"
    ns = dict(wb.__dict__)
    exec(compile(src.replace(guarded, "        wm.delete_conversation(opener, cookie, conv_id)\n"),
                 "<mutant>", "exec"), ns)
    monkeypatch.setattr(wb.WebBridge, "_stream_live", ns["_stream_live"])
    with pytest.raises(RuntimeError, match="Crypto 内部错误"):
        b.handle_messages(_stream_body(), lambda st, obj: None, boom)


def test_host_matching_folds_case_by_lower_not_by_a_case_insensitive_regex(monkeypatch):
    """Host 白名单按 str.lower() 比对。忽略大小写的正则是全折叠：localhoſt（长 s，U+017F）
    也匹配得上 localhost。头值按 latin-1 解码，U+017F 经 HTTP 到不了比对处——所以这一条
    钉在比对函数上，HTTP 层的那一半在下一行为（非 ASCII 字节的 Host 一律拒）。"""
    import re

    for value in ("localhoſt", "localhoſt:17891", "LOCALHOſT"):
        assert wb._split_local_host(value) is None, ascii(value)
    assert wb._split_local_host("LOCALHOST:80") == ("localhost", "80")
    assert wb._split_local_host("LocalHost") == ("localhost", None)
    assert wb._split_local_host("[::1]:80") == ("[::1]", "80")
    # 对照：换回忽略大小写的正则——同一个 Host 被认成本机
    def loose(value):
        m = re.match(r"^(127\.0\.0\.1|localhost|\[::1\])(?::(\d+))?$", str(value or "").strip(), re.I)
        return (m.group(1).lower(), m.group(2)) if m else None

    assert loose("localhoſt:17891") is not None, "对照自检：忽略大小写的正则认长 s"
    monkeypatch.setattr(wb, "_split_local_host", loose)
    assert wb._split_local_host("localhoſt") is not None, "变异体：长 s 的 localhost 被当成本机"


def test_bridge_rejects_a_host_header_made_of_non_ascii_bytes(bridge):
    """Host 头里有非 ASCII 字节的一律 403：服务端按 latin-1 解头，「长 s 的 localhost」的
    UTF-8 字节解出来是 localhoÅ¿t，单字节 0xBF 解出来是 localho¿t——都不是三种本机写法。
    与上一行为一起把「长得像 localhost」的来路堵住。"""
    b, fake, _box = bridge
    for host_bytes in ("localhoſt:%d".encode("utf-8"), b"localho\xbft:%d"):
        payload = (b"GET /health HTTP/1.1\r\nHost: " + host_bytes % b.port
                   + b"\r\nConnection: close\r\n\r\n")
        data = _raw_request(b.port, payload)
        assert data.startswith(b"HTTP/1.1 403") and b"forbidden host" in data, data[:120]
    assert fake.calls == []
