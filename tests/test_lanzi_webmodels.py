# -*- coding: utf-8 -*-
"""澜智网页版模型（lanz-v3）桥接：协议转换、工具调用解析、Anthropic 端点、向导模板。

覆盖（每条对应改动的一处声明）：
  · 模型清单：gateway.WEB_PROVIDER 与 webmodels.WEB_MODELS 的显示名 / 窗口一致，
    resolve_model 认显示名与上游 id
  · prompt 编码：system / tools / tool_use / tool_result 进文本，工具说明尤其部署形态
  · <tool_call> 文本协议解析：分片喂入、多个调用、坏 JSON 修补、拒答判定
  · WebBridge 端到端（假 lanz-v3，不联网）：非流式 / 流式正文实时下发 / 工具调用
    转 tool_use / 未登录 401 / 未知模型 400 / 拒答追问重试 / 每次任务结束删会话
  · 「连接 AI」：模板入表（no_key）、connect 对免密钥模板只认 SSO 登录态与桥接
"""
import json
import os
import sys
import threading
import types
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.lanzi import gateway  # noqa: E402
from src.lanzi import webmodels as wm  # noqa: E402
from src.lanzi import webprompt as wp  # noqa: E402
from src.lanzi import webbridge as wb  # noqa: E402
from src.harness import ai_providers as ap  # noqa: E402


# ---------------------------------------------------------------- 假 lanz-v3

class _Resp:
    def __init__(self, status, body):
        self.status = status
        self._b = body if isinstance(body, bytes) else body.encode("utf-8")

    def read(self, n=-1):
        return self._b if n is None or n < 0 else self._b[:n]

    def read1(self, n=4096):
        return self._b[:n] if self._b else b""

    def readline(self):
        out, self._b = self._b, b""
        return out

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeLanz:
    """假 lanz-v3：按请求路径给脚本化响应；记下每次请求。"""

    def __init__(self, events):
        self.calls = []
        self.events = events           # 每个任务要发的 SSE 事件列表（按任务序）
        self.tasks = []
        self.deleted = []
        self.next_create = None        # 下次 POST /tasks 要抛的异常（None 正常）

    def open(self, req, timeout=None):
        url = req.full_url
        body = req.data.decode("utf-8") if req.data else ""
        self.calls.append({"method": req.get_method(), "url": url,
                           "headers": dict(req.headers), "body": body})
        if url.endswith("/v1/models") or url.endswith("/models"):
            return _Resp(200, json.dumps({"code": 0, "data": []}))
        if url.endswith("/tasks"):
            if isinstance(self.next_create, Exception):
                err, self.next_create = self.next_create, None
                raise err
            tid = "task_%d" % (len(self.tasks) + 1)
            sent = json.loads(body)
            cid = sent.get("conversation_id") or ("conv_%d" % (len(self.tasks) + 1))
            self.tasks.append({"task_id": tid, "conversation_id": cid,
                               "query": json.loads(body).get("query"),
                               "model": json.loads(body).get("model")})
            return _Resp(200, json.dumps({"code": 0, "data": {
                "task_id": tid, "conversation_id": cid, "status": "pending"}}))
        if "/tasks/" in url and url.endswith("/stream"):
            evs = self.events.pop(0) if self.events else []
            if isinstance(evs, Exception):
                raise evs
            raw = "".join("data: %s\n\n" % (e if isinstance(e, str) else json.dumps(e))
                          for e in evs)
            return _Resp(200, raw)
        if req.get_method() == "DELETE" and "/conversations/" in url:
            self.deleted.append(url.rsplit("/", 1)[-1])
            return _Resp(200, json.dumps({"code": 0, "data": {"deleted": True}}))
        return _Resp(404, json.dumps({"code": 404, "message": "nf"}))


def _events(text_chunks, thinking=None, usage=None, final_status="success", extra=()):
    """组一份 lanz-v3 事件流：thinking_delta → text_delta → usage → final_answer → task_done。"""
    evs = [{"type": "task_started"}]
    for t in thinking or ():
        evs.append({"type": "thinking_delta", "data": t})
    for c in text_chunks:
        evs.append({"type": "text_delta", "data": c})
    evs.append({"type": "sensor_event", "sensor": "command_verify", "passed": True})
    if usage:
        evs.append({"type": "usage", **usage})
    evs.append({"type": "final_answer", "data": "".join(text_chunks),
                "task_status": final_status, "exit_reason": "normal"})
    evs.extend(extra)
    evs.append({"type": "task_done"})
    return evs


# ---------------------------------------------------------------- 模型清单

def test_web_models_match_gateway_template():
    gw_rows = [(m[0], m[1]) for m in gateway.WEB_PROVIDER["models"]]
    wb_rows = [(d, c) for d, _u, c in wm.WEB_MODELS]
    assert gw_rows == wb_rows, "向导模板与桥接模型表的显示名/窗口必须一致"
    assert gateway.WEB_PROVIDER["base_url"] == gateway.WEB_BASE_URL
    assert gateway.WEB_PROVIDER["no_key"] is True
    assert gateway.PROVIDERS == (gateway.WEB_PROVIDER,)


def test_resolve_model_accepts_display_and_upstream_ids():
    assert wm.resolve_model("E-MiniMax-M4")[0] == "E-MiniMax-M4"
    assert wm.resolve_model("e-kimi-k3.1-pro")[1] == "model1796876530519258457_efca16"
    assert wm.resolve_model("mdl_eglm53")[0] == "E-MiniMax-M4"
    assert wm.resolve_model("lanz-web/Lanz-Medium")[0] == "Lanz-Medium"
    assert wm.resolve_model("nope") is None
    assert wm.resolve_model("") is None


# ---------------------------------------------------------------- prompt

TOOLS = [{"name": "read_file", "description": "读文件",
          "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}}]


def test_build_prompt_carries_system_tools_and_turns():
    msgs = [
        {"role": "user", "content": [{"type": "text", "text": "读 a.txt"}]},
        {"role": "assistant", "content": [
            {"type": "text", "text": "好的"},
            {"type": "tool_use", "id": "t1", "name": "read_file",
             "input": {"path": "a.txt"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "内容"}]},
    ]
    p = wp.build_prompt(msgs, TOOLS, {"type": "auto"}, system="你是助手")
    assert wp.PROMPT_PREFIX in p
    assert "### 调用方说明\n你是助手" in p
    assert "## read_file" in p and "### 可用外部函数" in p
    assert "<tool_call>" in p and "</tool_call>" in p
    assert "部署形态" in p
    assert "### User\n读 a.txt" in p
    assert '"name": "read_file"' in p or '"name":"read_file"' in p
    assert "### Tool Result (t1)\n内容" in p
    # 没有工具时明确不许输出 tool_call 块
    p2 = wp.build_prompt(msgs, None, None)
    assert "不要输出 <tool_call> 文本块" in p2 and "### 可用外部函数" not in p2
    # tool_choice=none 关掉工具
    assert "不要输出 <tool_call> 文本块" in wp.build_prompt(msgs, TOOLS, {"type": "none"})


def test_build_prompt_image_placeholder():
    p = wp.build_prompt([{"role": "user", "content": [
        {"type": "text", "text": "看图"},
        {"type": "image", "source": {"type": "base64", "data": "xx"}}]}])
    assert "[图片]" in p


# ---------------------------------------------------------------- 工具调用解析

def test_tool_call_parser_handles_split_chunks_and_multiple_calls():
    parser = wp.ToolCallStreamParser()
    out = []
    chunks = ["我先看看。", "<tool_", "call>", '{"name":"read_file","arguments":{"path":"a.txt"}}',
              "</tool_call>", "再看", '<tool_call>{"name":"write_file","arguments":{"path":"b.txt","content":"hi"}}</tool_call>']
    for c in chunks:
        parser.feed(c)
        out.append(c)
    res = parser.finish()
    assert res["content"] == "我先看看。再看"
    assert [c["name"] for c in res["tool_calls"]] == ["read_file", "write_file"]
    assert json.loads(res["tool_calls"][0]["arguments"]) == {"path": "a.txt"}
    assert res["malformed"] == 0
    assert all(c["id"].startswith("toolu_") for c in res["tool_calls"])


def test_tool_call_parser_on_content_callback_streams_text():
    seen = []
    parser = wp.ToolCallStreamParser(seen.append)
    parser.feed("前半")
    parser.feed("后半<tool_call>{bad json}</tool_call>")
    parser.finish()
    assert "".join(seen) == "前半后半"
    assert parser.malformed == 1
    assert parser.tool_calls == []


def test_tool_call_parser_repairs_messy_json():
    parser = wp.ToolCallStreamParser()
    parser.feed('<tool_call>```json\n{"name":"run","arguments":{"cmd":"a\\d+","x":1,}}\n```</tool_call>')
    res = parser.finish()
    assert len(res["tool_calls"]) == 1
    assert res["tool_calls"][0]["name"] == "run"
    assert json.loads(res["tool_calls"][0]["arguments"])["cmd"] == "a\\d+"


def test_refusal_detection():
    assert wp.is_refusal_text("抱歉，我只有只读能力，无法修改文件。")
    assert wp.is_refusal_text("请切换到任务模式后再试")
    assert wp.is_refusal_text("我这边没有可调用的 `get_time` 工具（本会话实际可用的工具里不含它），因此无法按该格式发起调用。")
    assert wp.is_refusal_text("当前会话没有 get_time 这个可调用接口，我无法发起该调用。")
    assert wp.is_refusal_text("我只能调用系统内置工具，不能发起工具调用。")
    assert not wp.is_refusal_text("这是正常回答。")
    assert not wp.is_refusal_text("<tool_call>{}</tool_call>")
    assert not wp.is_refusal_text("x" * 2000 + "只读能力")
    # 正常技术回复不得误伤：这些不含拒答意图，不应触发同会话追问重试
    for ok_text in (
            "该模块提供了三个可调用的函数：foo、bar、baz。",
            "当前版本只能调用系统内置的 API。",
            "这段代码无法发起网络调用，请检查代理配置。",
            "你可以改用另一个模型试试。",
            "本函数预告了调用时的参数格式。",
            "本类没有可调用的静态方法。",
            "这个版本没有可调用的接口。",
            "由于不存在可调用的回调函数，此处跳过。",
            "这个模块不能修改只读属性。",
            "这个函数不能修改传入的列表。"):
        assert not wp.is_refusal_text(ok_text), ok_text
    # 真实拒答语料（SSO 实测 + 常见话术）必须仍命中
    for bad_text in (
            "我只有只读能力，无法修改文件。",
            "当前会话没有可调用的工具。",
            "抱歉，本会话没有可用的工具可以提供。",
            "我没有修改文件的权限。",
            "我无法执行终端命令，请自行操作。",
            "请切换到任务模式后再试。",
            "请改用支持工具调用的模型。",
            "我不能运行命令，也不能读写文件。"):
        assert wp.is_refusal_text(bad_text), bad_text


def test_http_302_is_treated_as_auth_error():
    """SSO 过期时 lanz-v3 回 302 跳登录页：不跟随重定向，直接判 WebAuthError。"""
    import urllib.error

    class _Redirecting:
        def open(self, req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 302, "Found",
                                         {"Location": "https://sso.example/login"}, None)

    with pytest.raises(wm.WebAuthError):
        wm.create_task(_Redirecting(), "sid=1", "q", "mdl_eglm53")
    with pytest.raises(wm.WebAuthError):
        wm.stream_task(_Redirecting(), "sid=1", "t1", lambda _ev: None)
    # 默认 opener 装的是不跟随重定向的 handler
    names = [type(h).__name__ for h in wm._make_opener().handlers]
    assert "_NoRedirect" in names and "HTTPRedirectHandler" not in names, names

