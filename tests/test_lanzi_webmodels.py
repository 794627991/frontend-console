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
    """假响应。给了 pieces 就按块吐（一次 read1 一块，模拟上游分包；块可以切在
    多字节字符中间），每吐一块之前调一次 on_chunk(第几块, 这一块的字节)——上游还没
    发完时桥接已经下发出去什么，只能在这里观察。"""

    def __init__(self, status, body, pieces=None, on_chunk=None):
        self.status = status
        self._b = body if isinstance(body, bytes) else body.encode("utf-8")
        self._pieces = list(pieces) if pieces is not None else None
        self._on_chunk = on_chunk
        self._served = 0

    def read(self, n=-1):
        if n is None or n < 0:
            out, self._b = self._b, b""
            return out
        out, self._b = self._b[:n], self._b[n:]
        return out

    def read1(self, n=4096):
        if self._pieces is None:
            return self.read(n)
        if not self._pieces:
            return b""
        piece = self._pieces.pop(0)
        if self._on_chunk is not None:
            self._on_chunk(self._served, piece)
        self._served += 1
        return piece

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
        self.create_reply = None       # 下次 POST /tasks 原样回的 (HTTP 状态, 信封对象)
        self.dribble = False           # 事件流按事件逐块吐（一次 read1 一个事件）
        self.stream_hook = None        # 每吐一块之前调一次 (第几块, 这一块的字节)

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
            if self.create_reply is not None:
                status, envelope = self.create_reply
                self.create_reply = None
                return _Resp(status, json.dumps(envelope, ensure_ascii=False))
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
            if self.dribble:
                pieces = [(part + "\n\n").encode("utf-8") for part in raw.split("\n\n") if part]
                return _Resp(200, raw, pieces=pieces, on_chunk=self.stream_hook)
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


def _after_compaction_turns():
    """压缩后那一轮请求的形状：记录以会话摘要开头，末尾几条是工具结果与代理程序
    塞进来的大段提醒文本（真正的指令只写在摘要里）。"""
    return [
        {"role": "user", "content": "This session is being continued from a previous "
                                    "conversation that ran out of context. " * 40},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "read_file", "input": {"path": "a.js"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "File created successfully"},
            {"type": "text", "text": "<system-reminder>Concise output style is active. " * 300}]},
    ]


def test_build_prompt_reminder_sits_right_before_the_ask():
    """结尾的重申紧跟对话记录、紧挨「请输出」：部署说明在 prompt 靠前，后面跟着几万
    字的对话记录，读到末尾时已被稀释——长上下文里模型会退回网页版的默认认知。"""
    p = wp.build_prompt(_after_compaction_turns(), TOOLS, {"type": "auto"}, system="你是助手")
    i_turns = p.rfind("### 对话记录")
    i_rem = p.rfind("### 重申")
    i_ask = p.rfind("### 请输出下一条助手回复")
    assert i_turns < i_rem < i_ask, (i_turns, i_rem, i_ask)
    assert p[i_rem:i_ask].count("###") == 1, "重申与请输出之间不夹别的段"
    rem = p[i_rem:i_ask]
    assert "真实执行" in rem and "不会被自动拒绝" in rem and "<tool_call> JSON 块" in rem
    assert "尚未完成的工作" in rem
    # 没有工具可用就没有「外部函数」可重申
    assert "### 重申" not in wp.build_prompt(_after_compaction_turns(), None, None)
    assert "### 重申" not in wp.build_prompt(_after_compaction_turns(), TOOLS, {"type": "none"})


def test_build_prefix_points_at_the_summary_not_the_last_user_turn():
    """「最后一条用户消息」常是代理程序塞的提醒文本；记录以压缩摘要开头时，任务只
    写在摘要里。"""
    p = wp.build_prompt([{"role": "user", "content": "读 a.txt"}], TOOLS, {"type": "auto"})
    assert p.startswith("以下是一次接口请求。请接着对话记录往下做")
    assert "会话摘要开头" in p[:200] and "尚未完成的工作" in p[:200]
    assert "最后一条用户消息" not in p


def test_build_prompt_image_placeholder():
    p = wp.build_prompt([{"role": "user", "content": [
        {"type": "text", "text": "看图"},
        {"type": "image", "source": {"type": "base64", "data": "xx"}}]}])
    assert "图片" in p and "未上传" in p     # 占位标记自己说明「内容没上传」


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
            "这个函数不能修改传入的列表。",
            # 第一人称「没有…权限」只认模型在说自己：客观陈述、否定做过某事不算
            "这个账户没有修改文件的权限。",
            "我没有改动过这个文件。",
            # 让用户换东西：只认换模型；换型号、启用工具、切显示模式是正常的技术指导
            "请更换型号更大的电容。",
            "请启用开发者工具查看控制台。",
            "请切换到深色模式。"):
        assert not wp.is_refusal_text(ok_text), ok_text
    # 真实拒答语料（SSO 实测 + 常见话术）必须仍命中
    for bad_text in (
            "我只有只读能力，无法修改文件。",
            "当前会话没有可调用的工具。",
            "抱歉，本会话没有可用的工具可以提供。",
            "我没有修改文件的权限。",
            "我没有权限读写磁盘上的文件。",
            "请更换一个模型再试。",
            "我无法执行终端命令，请自行操作。",
            "请切换到任务模式后再试。",
            "请改用支持工具调用的模型。",
            "我不能运行命令，也不能读写文件。"):
        assert wp.is_refusal_text(bad_text), bad_text


def test_refusal_text_of_a_real_stopped_turn_is_caught():
    """真实故障原文（上下文压缩后模型罢工的那一条）：必须判成拒答，才有机会追问。
    它声称的「读取调用被拒绝」在会话里并不存在，是模型自己脑补的。"""
    text = ("这一步做不下去：当前会话实际可用的工具只有文档解析、联网检索和向用户提问三类，"
            "文件读取与写入、命令执行都不在工具列表里——刚才对 `web/js/net/web-panel.js`"
            "（243 行起）的读取调用直接被拒绝，并非权限弹窗问题。已完成的部分只有 "
            "`web/js/net/web-pure.js`。请在具备本地文件读写与终端的会话中继续（例如任务模式）。")
    assert wp.is_refusal_text(text)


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


# ---------------------------------------------------------------- 工具调用：参数值里的闭合标签、坏参数

def _one_call(text, step=None):
    """把 text 整段或按 step 字符分块喂给解析器，返回 (正文, 调用列表, malformed)。"""
    parser = wp.ToolCallStreamParser()
    if step is None:
        parser.feed(text)
    else:
        for i in range(0, len(text), step):
            parser.feed(text[i:i + step])
    res = parser.finish()
    return res["content"], res["tool_calls"], res["malformed"]


def test_a_closing_tag_inside_a_string_value_does_not_end_the_call():
    """参数值里出现 </tool_call>（让模型写含协议标签的文件、讲 tool_call 的文档）：字符串
    内部的不算闭合。按第一个闭合标签切，调用整个丢失、参数尾部当正文泄给用户、还按
    正常结束收尾——文件没写成却没有任何报错。整段喂与分块喂（切点落在字符串里、落在
    闭合标签中间）同一个结果。"""
    content = "先写 a</tool_call>再写 b"
    call = ('<tool_call>{"name":"Write","arguments":{"path":"a.txt","content":"%s"}}'
            '</tool_call>' % content)
    for step in (None, 1, 3, 7, 16, 40, 61):
        text, calls, malformed = _one_call(call, step)
        assert (text, malformed) == ("", 0), (step, text, malformed)
        assert [c["name"] for c in calls] == ["Write"], step
        assert json.loads(calls[0]["arguments"]) == {"path": "a.txt", "content": content}, step
    # 字符串里的 \" 是转义、不是字符串结束：紧跟其后的闭合标签仍在字符串里
    quoted = ('<tool_call>{"name":"Write","arguments":{"path":"a.txt",'
              '"content":"引号\\"</tool_call>"}}</tool_call>')
    for step in (None, 1, 5, 23):
        text, calls, malformed = _one_call(quoted, step)
        assert (text, malformed) == ("", 0) and [c["name"] for c in calls] == ["Write"], step
        assert json.loads(calls[0]["arguments"])["content"] == '引号"</tool_call>', step
    # 对照：闭合标签在字符串之外时照常闭合，后面还能接第二个调用与正文
    two = (call + call.replace('"a.txt"', '"b.txt"') + "写完了")
    text, calls, malformed = _one_call(two)
    assert [c["name"] for c in calls] == ["Write", "Write"] and text == "写完了"
    assert malformed == 0
    # 对照（手段自检）：按第一个闭合标签切的旧做法，这条输入就是「调用丢失 + 残片当正文」
    naive = call[call.index("<tool_call>") + len("<tool_call>"):call.index("</tool_call>")]
    assert wp.parse_tool_call_inner(naive) is None, "旧做法的样本不再成立，上面的断言验不到它"


def test_non_object_arguments_count_as_malformed_not_as_an_empty_call():
    """参数不是对象（数组、数字、解析后不是对象的字符串）：不当成空参数照常产出
    tool_use——那会真的用空参数去调一次工具。计入 malformed，由上层决定纠正或报错。
    没给参数仍是无参调用；参数给成 JSON 字符串的照常解析。"""
    for args in ("[1,2]", "42", '"a.txt"', '"[1,2]"', '"{\\"path\\": \\"a.txt\\"} 逗号"'):
        text, calls, malformed = _one_call(
            '<tool_call>{"name":"read_file","arguments":%s}</tool_call>' % args)
        assert (text, calls, malformed) == ("", [], 1), args
    call = wp.parse_tool_call_inner('{"name":"read_file"}')
    assert call["name"] == "read_file" and json.loads(call["arguments"]) == {}
    call = wp.parse_tool_call_inner('{"name":"read_file","arguments":"{\\"path\\":\\"a.txt\\"}"}')
    assert json.loads(call["arguments"]) == {"path": "a.txt"}


def test_error_tool_results_are_spelled_out_for_the_model():
    """任务接口没有 is_error 字段：工具出错的结果在段前写明，模型才分得清报错与正常
    输出——否则把报错当结果接着往下做。"""
    result = {"type": "tool_result", "tool_use_id": "t1", "content": "command not found"}
    assert wp.parts_to_text([result]) == "command not found"
    assert wp.parts_to_text([dict(result, is_error=False)]) == "command not found"
    assert wp.parts_to_text([dict(result, is_error=True)]) == "（执行出错）\ncommand not found"
    # 结果内容是块数组时同样
    blocks = [{"type": "text", "text": "第一行"}, {"type": "text", "text": "第二行"}]
    assert wp.parts_to_text([dict(result, content=blocks, is_error=True)]) == (
        "（执行出错）\n第一行\n第二行")
    # 进整份 prompt：出错的那条带标记，正常的那条不带
    p = wp.build_prompt([
        {"role": "user", "content": "跑一下"},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "bash", "input": {"cmd": "ls"}},
            {"type": "tool_use", "id": "t2", "name": "bash", "input": {"cmd": "pwd"}}]},
        {"role": "user", "content": [
            dict(result, is_error=True),
            {"type": "tool_result", "tool_use_id": "t2", "content": "/tmp"}]}],
        TOOLS, {"type": "auto"})
    assert "### Tool Result (t1)\n（执行出错）\ncommand not found" in p
    assert "### Tool Result (t2)\n/tmp" in p
    assert p.count("（执行出错）") == 1


# ---------------------------------------------------------------- lanz-v3 响应校验与网络异常

class _Opener:
    """按顺序给响应 / 抛异常的假 opener（每个只够一次请求用）。"""

    def __init__(self, *steps):
        self.steps = list(steps)

    def open(self, req, timeout=None):
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def _status_back(status, text):
    """_check_body 对这份响应抛的 WebError，经桥接回给请求方的 (状态码, 异常)。"""
    with pytest.raises(wm.WebError) as ei:
        wm._check_body(status, text)
    return wb._err_status(ei.value), ei.value


def test_business_failures_come_back_as_4xx_so_the_retry_proxy_stops():
    """lanz 回业务性失败（内容安全、额度用尽、无权限、模型不可用）：重试也是一样的
    结果，按 4xx 回——重试代理只对 429 / 5xx 重试，回 500 会让会话一直转圈到 CLI 超时、
    日志里每隔几秒一条重试，每次重试再建一个任务烧额度。HTTP 本身是 4xx 的照原状态回，
    其余按 422。"""
    for status, body, want in (
            (200, {"code": 1001, "message": "内容安全拦截"}, 422),
            (200, {"code": 50001, "msg": "额度已用尽"}, 422),
            (201, {"code": 7}, 422),                       # 没给 message：报 code
            (403, {"code": 5, "message": "no permission"}, 403),
            (404, {"code": 404, "message": "model not found"}, 404)):
        got, e = _status_back(status, json.dumps(body))
        assert got == want and e.retryable is False, (status, body, got, e.retryable)
    assert "内容安全拦截" in str(_status_back(200, json.dumps({"code": 1, "message": "内容安全拦截"}))[1])
    # 信封不是 JSON（网关的错误页）：上游 5xx / 429 换一次可能就好，可重试；4xx 照原样
    for status, want in ((502, 502), (500, 502), (429, 502), (404, 404)):
        got, e = _status_back(status, "<html>bad gateway</html>")
        assert got == want and e.retryable is (status >= 500 or status == 429), status
        assert "bad gateway" in str(e)


def test_create_task_without_a_task_id_is_retryable():
    """上游 HTTP 200 但响应不成形（没有 task_id）：换一次可能就好了，按可重试的 502 回，
    不当成确定性失败。"""
    for data in ({"status": "pending"}, [], None):
        opener = _Opener(_Resp(200, json.dumps({"code": 0, "data": data})))
        with pytest.raises(wm.WebError) as ei:
            wm.create_task(opener, "sid=1", "q", "mdl_eglm53")
        assert (wb._err_status(ei.value), ei.value.retryable) == (502, True), data
    # 成形：task_id 转成字符串，会话号缺省回落到传入的
    opener = _Opener(_Resp(200, json.dumps({"code": 0, "data": {"task_id": 123}})))
    assert wm.create_task(opener, "sid=1", "q", "mdl_eglm53",
                          conversation_id="c9") == {"task_id": "123", "conversation_id": "c9",
                                                    "status": None}


def test_http_client_exceptions_become_retryable_network_errors():
    """http.client 的 IncompleteRead / BadStatusLine 不是 OSError，urllib 不包装、原样抛：
    不映射的话异常穿出桥接——流被掐断、没有 error 事件、第一轮回复丢失。映射成可重试的
    网络错误：建任务阶段回 502 JSON，重试代理会再试。"""
    import http.client
    for make in (lambda: http.client.IncompleteRead(b"partial"),
                 lambda: http.client.BadStatusLine("garbage")):
        with pytest.raises(wm.WebError) as ei:
            wm.create_task(_Opener(make()), "sid=1", "q", "mdl_eglm53")
        with pytest.raises(wm.WebError) as ej:
            wm.stream_task(_Opener(make()), "sid=1", "t1", lambda _ev: None)
        for e in (ei.value, ej.value):
            assert (e.code, e.retryable) == ("network", True), make()
            assert not isinstance(e, wm.WebAuthError)
            assert wb._err_status(e) == 502


def _sse_bytes(*events):
    return "".join("data: %s\n\n" % json.dumps(e, ensure_ascii=False) for e in events).encode("utf-8")


def _collect(pieces):
    got = []
    resp = _Resp(200, b"", pieces=pieces)
    wm.stream_task(_Opener(resp), "sid=1", "t1",
                   lambda ev: got.append(ev) or ev.get("type") == "task_done")
    return "".join(e["data"] for e in got if e.get("type") == "text_delta")


def test_event_stream_survives_a_chunk_boundary_inside_a_multibyte_character():
    """事件流是原始 UTF-8：一次 read 的边界落在多字节字符中间（中文 3 字节、表情 4 字节）
    时，逐块各自解码会出替换符，正文跟着乱码流到界面。增量解码器跨块拼，切在哪里都
    还原成原字。"""
    text = "你好，世界 \U00020000 结束"         # 末段那个字是 4 字节的（CJK 扩展 B）
    body = _sse_bytes({"type": "text_delta", "data": text}, {"type": "task_done"})
    for ch in "你好世\U00020000":
        i = body.index(ch.encode("utf-8"))
        for cut in range(i + 1, i + len(ch.encode("utf-8"))):
            assert _collect([body[:cut], body[cut:]]) == text, (ch, cut)
    for size in (1, 2, 3, 4, 5, 7, 13):
        pieces = [body[k:k + size] for k in range(0, len(body), size)]
        assert _collect(pieces) == text, size
    # 手段自检：逐块各自解码对同一刀确实会出替换符——上面的断言不是恒真
    cut = body.index("你".encode("utf-8")) + 1
    naive = body[:cut].decode("utf-8", "replace") + body[cut:].decode("utf-8", "replace")
    assert "\ufffd" in naive

