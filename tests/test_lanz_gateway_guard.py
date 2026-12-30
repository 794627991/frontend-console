# -*- coding: utf-8 -*-
"""lanzi 网关请求体护栏（gateway_guard 纯函数 + proxy_core 的接线）。

钉住的行为：
  · 请求体 ≥ 触发线且目标是网关 → 发往上游前按字节瘦身（最旧的图片块换占位文本，
    不够再摘最旧的大块 / 小块 / 字符串消息，直到 ≤ 目标线），请求以目标线以下的
    体量到达网关；最后一条真实用户输入与最后一组工具往返不动，当前轮里更早的
    工具往返可以摘（单用户输入 + 长工具循环的请求形态也能瘦下来）
  · 任何情况下都不再回 prompt-too-long（那会触发 CLI 的 reactive compact）：
    网关 400 so-large 只做一次「更狠的二次瘦身 + 重发」，再不成原样透传 400
  · lanzi 能力不在表里 → 一切行为与从前完全一致（超线体照常透传）
  · 目标不是网关（host / 端口对不上）→ 一字节都不动
  · 没到触发线 → 一字节都不动（非网关上游、普通文本请求都不受影响）
  · 瘦身按 UTF-8 字节口径累计节省量（中文块不过摘）；编码异常按原样不动

起真实代理 server 与假网关，全在 127.0.0.1 的随机端口上，不联网、不落盘。
「空结果」（原样放行）的用例都带同条件的正向对照（翻转一个条件必须报出）。
"""
import http.client
import gzip
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import capability as _cap  # noqa: E402
from src.lanzi import gateway as _gateway  # noqa: E402
from src.lanzi import gateway_guard as gg  # noqa: E402
from src.net import proxy_core as core  # noqa: E402

TAG_GW = "g" * 10


def _img_b64(n, ch="A"):
    return ch * n


def _req(images, text_kb=0, pad="x", extra_tail=0, tail=True):
    """构造一个请求 dict：images 张 base64 图片块（最旧在前），末尾一条真实用户
    输入（当前轮，受保护）。tail=False 时不加收尾消息。"""
    msgs = []
    for i, sz in enumerate(images):
        msgs.append({"role": "user", "content": [
            {"type": "text", "text": "图 %d" % i},
            {"type": "image", "source": {"type": "base64",
                                          "media_type": "image/png",
                                          "data": _img_b64(sz)}}]})
        msgs.append({"role": "assistant", "content": [
            {"type": "text", "text": "看到 %d" % i}]})
    if text_kb:
        # 交替字符避免被当成连续 base64
        msgs.append({"role": "user", "content": "-x" * (text_kb * 1024 // 2)})
        msgs.append({"role": "assistant", "content": [{"type": "text", "text": "ok"}]})
    for i in range(extra_tail):
        msgs.append({"role": "user", "content": "尾部 %d" % i})
        msgs.append({"role": "assistant", "content": [{"type": "text", "text": "ok"}]})
    if tail:
        msgs.append({"role": "user", "content": "总结当前问题"})
    return {"model": "m", "max_tokens": 1, "messages": msgs}


def _dump(d):
    return json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _is_prompt_too_long(status, body_text):
    if status != 400:
        return False
    try:
        body_text = json.loads(body_text).get("error", {}).get("message", "")
    except Exception:
        return False
    return "prompt is too long" in body_text


# ---------------------------------------------------------------- 纯函数
@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会往能力表里登记护栏：用例后原样恢复。"""


@pytest.fixture(autouse=True)
def _gateway_points_here(monkeypatch):
    """网关地址指向假上游所在的本机：host 判定才认得出「这是网关」。"""
    monkeypatch.setattr(_gateway, "BASE_URL", "http://127.0.0.1:3/v3/anthropic/model")


def test_slim_binds_to_gateway_host_and_size():
    # 4 张 2MB 图 + 文本 ≈ 8MB < 触发线 → 不动
    small = _dump(_req([], text_kb=200))
    assert gg.slim_request(small, "127.0.0.1") is None
    # 10 张 2MB 图 ≈ 20MB ≥ 触发线 → 瘦身
    big = _dump(_req([2 * 1024 * 1024] * 10))
    out = gg.slim_request(big, "127.0.0.1")
    assert out is not None and len(out) < len(big)
    assert gg.slim_request(big, "other.example.com") is None      # host 不是网关
    # 端口比对：网关地址解析出的端口要对上，同主机别的端口不服务
    assert gg.slim_request(big, "127.0.0.1", port=3) is not None
    assert gg.slim_request(big, "127.0.0.1", port=8080) is None
    assert gg.intercepts_host("127.0.0.1", port=3)
    assert not gg.intercepts_host("127.0.0.1", port=8080)


def test_slim_replaces_oldest_images_first_and_stops_at_target():
    # 每张 2MB，10 张：目标 12MB 以下，只需摘 4 张（最旧的）；当前轮保护
    big = _req([2 * 1024 * 1024] * 10)
    out = gg.slim_request(_dump(big), "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET
    d = json.loads(out)
    flags = []
    for m in d["messages"][:-1]:
        c = m.get("content")
        if isinstance(c, list):
            for b in c:
                if b.get("type") == "image":
                    flags.append("img")
                elif b.get("type") == "text" and b.get("text") == gg.IMAGE_PLACEHOLDER:
                    flags.append("ph")
    assert flags[:1] == ["ph"] and "img" in flags
    assert flags.index("img") > flags.index("ph")
    assert d["messages"][-3]["content"][1]["type"] == "image"   # 最近的图保留
    assert d["messages"][-1]["content"] == "总结当前问题"        # 当前轮不动


def test_slim_sheds_an_earlier_tool_round_trip_in_a_single_input_loop():
    """单条用户输入 + 一长串工具循环（子代理 / 长任务的主形态）：最后一条用户
    输入与最后一组 tool_use 往返不动，更早的往返要能摘到目标线以下。"""
    msgs = [{"role": "user", "content": "开始干活"}]
    for i in range(5):
        tu = "tu%d" % i
        msgs.append({"role": "assistant", "content": [
            {"type": "tool_use", "id": tu, "name": "Read",
             "input": {"file_path": "/x", "pad": "-x" * 2000}}]})
        msgs.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tu,
             "content": ("结果%d" % i) + "-x" * (4 * 1024 * 1024)}]})
    body = _dump({"model": "m", "max_tokens": 1, "messages": msgs})
    assert len(body) > gg.SHED_TRIGGER
    out = gg.slim_request(body, "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET
    d = json.loads(out)
    # 最旧的工具结果被摘成占位，配对结构保留
    m1 = d["messages"][2]["content"][0]
    assert m1["type"] == "tool_result" and m1["tool_use_id"] == "tu0"
    assert m1["content"] == gg.TOOL_PLACEHOLDER
    # 最后一条用户输入与最后一组工具往返原样
    assert d["messages"][0]["content"] == "开始干活"
    last_tr = d["messages"][-1]["content"][0]
    assert last_tr["tool_use_id"] == "tu4" and len(last_tr["content"]) > 1000
    assert d["messages"][-2]["content"][0]["id"] == "tu4"


def test_slim_does_not_grow_a_request_of_tiny_old_messages():
    """大量比占位文本还短的旧消息（"ok"）：不摘（摘了反而变大、旧历史还被清空）——
    真的省不下字节就返回 None 原样不动。"""
    msgs = [{"role": "user", "content": "ok"} for _ in range(200000)]
    msgs.append({"role": "user", "content": "总结"})
    body = _dump({"model": "m", "max_tokens": 1, "messages": msgs,
                  "system": "系统" + "-x" * (17 * 1024 * 1024 // 2)})
    assert len(body) > gg.SHED_TRIGGER
    # 对照：有可摘的大块时照常能瘦身（判 None 不是恒空）
    big_ok = _req([2 * 1024 * 1024] * 10)
    out_ok = gg.slim_request(_dump(big_ok), "127.0.0.1")
    assert out_ok is not None and len(out_ok) <= gg.SHED_TARGET
    # 只有极小旧消息 + 不可摘的 system：不动（返回 None，不产出更大的请求体）
    out = gg.slim_request(body, "127.0.0.1")
    if out is not None:
        assert len(out) < len(body), "瘦身后的请求体不得比原体更大"


def test_slim_protects_current_turn():
    # 旧消息 8 张 2MB 图 + 当前轮一条 1MB 真实用户输入：当前轮原样，旧图被摘
    req = _req([2 * 1024 * 1024] * 8, tail=False)
    cur = "当前轮输入" + "-x" * (512 * 1024)
    req["messages"].append({"role": "user", "content": cur})
    out = gg.slim_request(_dump(req), "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET
    d = json.loads(out)
    assert d["messages"][-1]["content"] == cur
    # 唯一一张图就是当前轮的（messages[0] 即当前轮）→ 没东西可摘 → 原样
    only = {"model": "m", "max_tokens": 1, "messages": [
        {"role": "user", "content": [
            {"type": "image", "source": {"type": "base64",
                                          "media_type": "image/png",
                                          "data": _img_b64(17 * 1024 * 1024)}}]}]}
    assert len(_dump(only)) > gg.SHED_TRIGGER
    assert gg.slim_request(_dump(only), "127.0.0.1") is None


def test_slim_falls_back_to_heavy_blocks_when_images_insufficient():
    # 只有 1 张极小图 + 一大段 >32KB 的旧文本：图片摘不动，继续摘超大文本块
    req = _req([4])
    big_text = "-x" * (gg.SHED_TRIGGER // 2 + 1024 * 1024)   # ~17MB 文本块
    req["messages"].insert(0, {"role": "user", "content": [{"type": "text", "text": big_text}]})
    out = gg.slim_request(_dump(req), "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET
    d = json.loads(out)
    assert d["messages"][0]["content"][0]["text"] == gg.TEXT_PLACEHOLDER
    # 极小图原样保留（摘了也不省字节）
    assert d["messages"][1]["content"][1]["type"] == "image"


def test_slim_reaches_target_with_many_small_messages():
    # 大量 <32KB 的小块旧消息：第三档兜底也要降到目标线以下
    msgs = []
    for i in range(1100):
        msgs.append({"role": "user", "content": [{"type": "text", "text": ("小块%04d" % i) + "-x" * 10000}]})
        msgs.append({"role": "assistant", "content": [{"type": "text", "text": "ok"}]})
    msgs.append({"role": "user", "content": "总结"})
    body = _dump({"model": "m", "max_tokens": 1, "messages": msgs})
    assert len(body) > gg.SHED_TRIGGER
    out = gg.slim_request(body, "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET
    d = json.loads(out)
    assert d["messages"][-1]["content"] == "总结"


def test_slim_handles_string_content_messages():
    msgs = [{"role": "user", "content": ("串%d" % i) + "-x" * 30000} for i in range(300)]
    msgs.append({"role": "user", "content": "总结"})
    body = _dump({"model": "m", "max_tokens": 1, "messages": msgs})
    assert len(body) > gg.SHED_TRIGGER
    out = gg.slim_request(body, "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET
    d = json.loads(out)
    assert d["messages"][-1]["content"] == "总结"


def test_slim_leaves_system_and_tools_alone():
    # tools 占了 17MB、messages 很小：不动（返回 None、不改出坏结构）
    body = _dump({"model": "m", "max_tokens": 1,
                  "tools": [{"name": "t", "description": "-x" * (gg.SHED_TRIGGER // 2 + 1024 * 1024)}],
                  "messages": [{"role": "user", "content": "总结"}]})
    assert len(body) > gg.SHED_TRIGGER
    assert gg.slim_request(body, "127.0.0.1") is None


def test_slim_accounts_cjk_in_utf8_bytes():
    # 30 个 20 万汉字的旧文本块（~18MB）：按字节只摘到目标线附近，不过摘
    msgs = [{"role": "user", "content": [{"type": "text", "text": "汉" * 200000}]}
            for _ in range(30)]
    msgs.append({"role": "user", "content": "总结"})
    body = _dump({"model": "m", "max_tokens": 1, "messages": msgs})
    assert len(body) > gg.SHED_TRIGGER
    out = gg.slim_request(body, "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET
    assert len(out) > gg.SHED_TARGET - 4 * 1024 * 1024   # 没被过摘
    d = json.loads(out)
    kept = sum(1 for m in d["messages"][:-1]
               if isinstance(m["content"], list) and m["content"][0]["text"] == "汉" * 200000)
    assert 10 <= kept <= 20, kept


def test_slim_keeps_signed_thinking_and_tool_result_structure():
    req = _req([])
    # 旧消息：带签名 thinking（1MB，不该动）+ 一条 16MB 的 tool_result
    req["messages"].insert(0, {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "-x" * 500000, "signature": "sig-1"}]})
    req["messages"].insert(1, {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "is_error": False,
         "content": "-x" * (8 * 1024 * 1024)}]})
    out = gg.slim_request(_dump(req), "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET
    d = json.loads(out)
    th = d["messages"][0]["content"][0]
    assert th["type"] == "thinking" and th["signature"] == "sig-1"
    assert len(th["thinking"]) == 1000000
    tr = d["messages"][1]["content"][0]
    assert tr["tool_use_id"] == "t1" and tr["is_error"] is False
    assert tr["content"] == gg.TOOL_PLACEHOLDER


def test_slim_keeps_cache_control_on_replaced_image():
    req = _req([2 * 1024 * 1024] * 10)
    img = req["messages"][0]["content"][1]
    img["cache_control"] = {"type": "ephemeral"}
    out = gg.slim_request(_dump(req), "127.0.0.1")
    d = json.loads(out)
    blk = d["messages"][0]["content"][1]
    assert blk["type"] == "text" and blk["text"] == gg.IMAGE_PLACEHOLDER
    assert blk["cache_control"] == {"type": "ephemeral"}


def test_slim_ignores_non_json_and_no_messages():
    assert gg.slim_request(b"x" * (gg.SHED_TRIGGER + 10), "127.0.0.1") is None
    assert gg.slim_request(_dump({"model": "m"}), "127.0.0.1") is None
    assert gg.slim_request(b"", "127.0.0.1") is None
    # 变异对照：同体量的合法 JSON 超线请求必须能瘦身——判 None 不是恒空
    big = _dump(_req([2 * 1024 * 1024] * 10))
    assert gg.slim_request(big, "127.0.0.1") is not None


def test_slim_returns_none_on_surrogates():
    # 孤立代理项：瘦身编码会失败，按「不动原请求」返回 None（不抛）
    msgs = []
    for i in range(1100):
        msgs.append({"role": "user", "content": [{"type": "text", "text": ("s%04d" % i) + "-x" * 10000}]})
    msgs.append({"role": "user", "content": "总结"})
    body = _dump({"model": "m", "max_tokens": 1, "messages": msgs})
    body = body.replace(b'"model":"m"', b'"model":"m","x":"\\ud800"', 1)
    assert len(body) > gg.SHED_TRIGGER
    assert gg.slim_request(body, "127.0.0.1") is None
    # 同条件对照：把孤立代理项拿掉，同样体量的请求必须能瘦身——判 None 不是恒空
    good = _dump({"model": "m", "max_tokens": 1, "messages": msgs})
    out = gg.slim_request(good, "127.0.0.1")
    assert out is not None and len(out) <= gg.SHED_TARGET


def test_constants_match_the_real_gateway_limit():
    # 网关实测请求体死线 20 MB；触发线 16 MiB、目标 12 MiB、二次瘦身目标 8 MiB
    assert gg.GATEWAY_BODY_LIMIT == 20480 * 1024
    assert gg.SHED_TRIGGER == 16 * 1024 * 1024
    assert gg.SHED_TARGET == 12 * 1024 * 1024
    assert gg.SHED_TARGET_AGAIN == 8 * 1024 * 1024
    assert gg.SHED_TRIGGER < gg.GATEWAY_BODY_LIMIT


def test_response_too_large_only_matches_gateway_400_so_large():
    assert gg.response_too_large(400, '{"error":"request body so large (20480)"}', "127.0.0.1")
    assert not gg.response_too_large(400, '{"error":"bad request"}', "127.0.0.1")
    assert not gg.response_too_large(401, "so large", "127.0.0.1")
    assert not gg.response_too_large(400, "so large", "other.example.com")
    assert not gg.response_too_large(400, "so large", "127.0.0.1", port=8080)
    assert gg.response_too_large(400, "so large", "127.0.0.1", port=3)


def test_intercepts_host_matches_gateway_only():
    assert gg.intercepts_host("127.0.0.1")
    assert not gg.intercepts_host("other.example.com")
    assert not gg.intercepts_host("")


# ---------------------------------------------------------------- 客户端身份（纯函数）
# autouse 的 _gateway_points_here 把网关地址指到 127.0.0.1:3
GW_HOST, GW_PORT = "127.0.0.1", 3


def test_upstream_headers_rewrite_the_identity_for_the_gateway_only():
    """发往网关：UA 不是 claude-cli 形态的（没带也算）换成 Claude 客户端；自报 claude-cli/ 的保留
    自己的版本号。不是网关：一个头都不动，没带 UA 也不补。"""
    base = {"Authorization": "Bearer k", "Host": "127.0.0.1:3", "Accept-Encoding": "identity"}
    # 没带 UA：补上，换的只有身份这一个头
    out = gg.upstream_headers(dict(base), GW_HOST, GW_PORT)
    assert out["User-Agent"] == gg.CLAUDE_CLIENT_UA
    assert out["Authorization"] == "Bearer k" and out["Host"] == "127.0.0.1:3"
    assert out["Accept-Encoding"] == "identity"
    # 基座自报的 UA（键名大小写不一的也认）：换掉
    out = gg.upstream_headers(dict(base, **{"user-agent": "ZCode/1.0.0"}), GW_HOST, GW_PORT)
    assert "user-agent" not in out and out["User-Agent"] == gg.CLAUDE_CLIENT_UA
    # 自报 claude-cli/：原样（同一个对象，不拷贝）
    own = dict(base, **{"User-Agent": "claude-cli/2.9.1 (external, cli)"})
    assert gg.upstream_headers(own, GW_HOST, GW_PORT) is own
    # 不是网关：原样（同一个对象）；同主机别的端口也不算网关
    for host, port in (("api.deepseek.com", 443), (GW_HOST, 4)):
        src = dict(base)
        assert gg.upstream_headers(src, host, port) is src
        assert "User-Agent" not in src, '没带 UA 也不给别家补'


def test_the_guard_and_key_verification_claim_the_same_identity():
    """护栏与设置页的密钥验证必须自称同一个客户端。两边各写一份值，漂移了就是
    「验证是绿的、对话 403」。"""
    from src.harness import ai_providers
    assert gg.CLAUDE_CLIENT_UA == ai_providers._API_UA
    assert gg.CLAUDE_CLIENT_UA.startswith("claude-cli/")


# ---------------------------------------------------------------- 接线（真代理）
class _Upstream(BaseHTTPRequestHandler):
    """假网关：记下收到的请求体大小与次数，按 srv.reply() 的配置应答。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        srv = self.server
        srv.hits += 1
        srv.sizes.append(len(body))
        srv.bodies.append(body)
        srv.uas.append(self.headers.get("User-Agent"))
        status, data = srv.reply(len(body))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (srv.extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)


def _upstream():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
    srv.hits = 0
    srv.sizes = []
    srv.bodies = []
    srv.uas = []
    srv.extra_headers = {}
    srv.reply = lambda n: (200, b'{"vendor":"gateway","usage":{"input_tokens":1,"output_tokens":1}}')
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.05),
                     daemon=True).start()
    return srv


def _register_guard():
    _cap.provide("lanzi", "gateway_guard", gg, owner="lanzi")


def _stop(srv):
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def chain(monkeypatch):
    """真实代理 + 假网关（默认上游与网关地址都指它）。"""
    monkeypatch.setitem(core.RETRY_CFG, "backoff_enabled", False)
    up = _upstream()
    monkeypatch.setattr(_gateway, "BASE_URL",
                        "http://127.0.0.1:%d/v3/anthropic/model" % up.server_address[1])
    server, stats, stop_event = core.create_server(
        "127.0.0.1", 0, ("127.0.0.1", up.server_address[1], "http"))
    core.server_thread_start(server, stop_event)
    ns = type("Chain", (), {})()
    ns.up, ns.server, ns.stats = up, server, stats
    ns.port = server.server_address[1]
    yield ns
    core.stop_server(server, stop_event)
    _stop(up)


def _call(port, body, path="/v1/messages", extra=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    headers = {"Content-Type": "application/json",
               "anthropic-version": "2023-06-01",
               "Authorization": "Bearer entry-secret-token"}
    headers.update(extra or {})
    conn.request("POST", path, body=body, headers=headers)
    resp = conn.getresponse()
    out = (resp.status,
           {k.lower(): v for k, v in resp.getheaders()},
           resp.read().decode("utf-8", "replace"))
    conn.close()
    return out


def test_oversized_body_is_slimmed_before_reaching_the_gateway(chain):
    _register_guard()
    big = _dump(_req([2 * 1024 * 1024] * 10))   # ~20 MB
    assert len(big) > gg.SHED_TRIGGER
    status, _h, text = _call(chain.port, big)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 1
    # 上游实际收到的是瘦身后的体量（目标线以下），不是原体
    assert chain.up.sizes[0] <= gg.SHED_TARGET < len(big)
    d = json.loads(chain.up.bodies[0])
    # 最旧的图被换成占位文本
    assert d["messages"][0]["content"][1] == {"type": "text", "text": gg.IMAGE_PLACEHOLDER}
    # 不记失败、不算 body_too_large、也不回 prompt-too-long
    assert not _is_prompt_too_long(status, text)
    assert chain.stats.total_body_refused == 0
    assert chain.stats.total_success == 1


def test_single_input_tool_loop_body_is_slimmed_before_the_gateway(chain):
    """单条用户输入 + 5 轮 4MB tool_result（~40MB 级形态）：到达网关的是瘦身后的体量。"""
    _register_guard()
    msgs = [{"role": "user", "content": "长任务"}]
    for i in range(5):
        tu = "tu%d" % i
        msgs.append({"role": "assistant", "content": [
            {"type": "tool_use", "id": tu, "name": "Bash", "input": {"command": "ls"}}]})
        msgs.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tu,
             "content": ("o%d" % i) + "-x" * (4 * 1024 * 1024)}]})
    big = _dump({"model": "m", "max_tokens": 1, "messages": msgs})
    assert len(big) > gg.SHED_TRIGGER
    status, _h, text = _call(chain.port, big)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 1
    assert chain.up.sizes[0] <= gg.SHED_TARGET < len(big)


def test_oversized_body_for_other_host_is_not_touched(chain, monkeypatch):
    _register_guard()
    monkeypatch.setattr(_gateway, "BASE_URL",
                        "http://gateway.example.invalid/v3/anthropic/model")
    big = _dump(_req([2 * 1024 * 1024] * 10))
    status, _h, text = _call(chain.port, big)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 1 and chain.up.sizes[0] == len(big)


def test_without_the_capability_the_proxy_behaves_as_before(chain):
    _cap.withdraw("lanzi", "gateway_guard", owner="lanzi")
    big = _dump(_req([2 * 1024 * 1024] * 10))
    status, _h, text = _call(chain.port, big)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 1 and chain.up.sizes[0] == len(big)


def test_gateway_400_so_large_triggers_second_slim_and_retry(chain):
    _register_guard()

    def reply(n):
        # 第一次收到瘦身后的体量仍嫌大（模拟网关更严的死线）→ 400 so large
        if chain.up.hits == 1:
            return 400, b'{"error":"request body so large (20480)"}'
        return 200, b'{"vendor":"gateway"}'
    chain.up.reply = reply
    big = _dump(_req([2 * 1024 * 1024] * 10))
    status, _h, text = _call(chain.port, big)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 2
    # 第二次收到的更小（≤ 8MB 目标）
    assert chain.up.sizes[0] <= gg.SHED_TARGET
    assert chain.up.sizes[1] <= gg.SHED_TARGET_AGAIN
    assert chain.up.sizes[1] < chain.up.sizes[0]


def test_gateway_400_so_large_is_not_converted_to_prompt_too_long(chain):
    _register_guard()
    chain.up.reply = lambda n: (400, b'{"error":"request body so large (20480)"}')
    # 没到触发线的小请求（不瘦身）→ 网关回 so large → 原样透传，绝不变 prompt-too-long
    small = _dump({"model": "m", "messages": [{"role": "user", "content": "hi"}]})
    status, _h, text = _call(chain.port, small)
    assert status == 400
    assert "so large" in text and not _is_prompt_too_long(status, text)


def test_gateway_400_retry_happens_at_most_once(chain):
    _register_guard()
    chain.up.reply = lambda n: (400, b'{"error":"request body so large (20480)"}')
    big = _dump(_req([2 * 1024 * 1024] * 10))
    status, _h, text = _call(chain.port, big)
    # 初发 + 一次重发 = 2 次命中，之后原样透传 400
    assert chain.up.hits == 2
    assert status == 400 and "so large" in text and not _is_prompt_too_long(status, text)
    # 二次瘦身重发计入「重试」口径，但不算 429/5xx 过载
    assert chain.stats.total_retries == 1
    assert chain.stats.total_overloads == 0
    assert chain.stats.events == []


def test_other_400_passes_through_untouched(chain, monkeypatch):
    _register_guard()
    raw = '{"error":{"type":"invalid_request_error","message":"bad field"}}'
    chain.up.reply = lambda n: (400, raw.encode("utf-8"))
    status, hdrs, text = _call(chain.port, b'{"model":"m"}')
    assert status == 400 and text == raw
    assert "content-length" not in hdrs and "content-type" in hdrs
    assert chain.up.hits == 1
    # 同样的 400 换到非网关上游：一字节不改道，原路径透传
    monkeypatch.setattr(_gateway, "BASE_URL",
                        "http://gateway.example.invalid/v3/anthropic/model")
    status, _h, text = _call(chain.port, b'{"model":"m"}')
    assert status == 400 and text == raw
    assert chain.up.hits == 2


def test_route_requests_are_slimmed(chain, monkeypatch):
    _register_guard()

    def resolver(tag):
        if tag != TAG_GW:
            return None
        return {"name": "网关", "auth": "bearer", "key": "sk-g",
                "base_url": "http://127.0.0.1:%d/v3/anthropic/model"
                            % chain.up.server_address[1]}

    chain.server.route_resolver = resolver
    chain.server.route_token = "entry-secret-token"
    big = _dump(_req([2 * 1024 * 1024] * 10))
    status, _h, text = _call(chain.port, big, path="/r/%s/v1/messages" % TAG_GW)
    assert status == 200
    assert chain.up.sizes[0] <= gg.SHED_TARGET < len(big)
    routes = chain.stats.snapshot()["routes"]
    assert [(r["tag"], r["name"], r["requests"]) for r in routes] == [(TAG_GW, "网关", 1)], routes
    # 网关的普通 400 经路由入口：原样重放
    chain.up.reply = lambda n: (400, b'{"error":"bad request"}')
    status, hdrs, text = _call(chain.port, b'{"model":"m"}',
                               path="/r/%s/v1/messages" % TAG_GW)
    assert (status, text) == (400, '{"error":"bad request"}')
    assert "content-length" not in hdrs and "content-type" in hdrs


def test_requests_to_the_gateway_introduce_themselves_as_a_claude_client(chain):
    """基座切换后发消息 403 的修复：目标是网关时发往上游的 UA 换成 Claude 客户端（没带也补）；
    自报 claude-cli/ 的保留自己的版本号；换的只有身份这一个头。"""
    _register_guard()
    body = _dump(_req([]))
    status, _h, text = _call(chain.port, body, extra={"User-Agent": "ZCode/1.0.0"})
    assert status == 200
    _call(chain.port, body)                                               # 没带 UA
    own = "claude-cli/2.9.1 (external, cli)"
    _call(chain.port, body, extra={"user-agent": own})
    assert chain.up.uas == [gg.CLAUDE_CLIENT_UA, gg.CLAUDE_CLIENT_UA, own]


def test_route_requests_to_the_gateway_introduce_themselves_as_a_claude_client(chain):
    """带标签的路由请求（多方案并存时对话走的那一条）目标是网关：同样换身份。"""
    _register_guard()

    def resolver(tag):
        if tag != TAG_GW:
            return None
        return {"name": "网关", "auth": "bearer", "key": "sk-g",
                "base_url": "http://127.0.0.1:%d/v3/anthropic/model"
                            % chain.up.server_address[1]}

    chain.server.route_resolver = resolver
    chain.server.route_token = "entry-secret-token"
    status, _h, _t = _call(chain.port, _dump(_req([])), path="/r/%s/v1/messages" % TAG_GW,
                           extra={"User-Agent": "ZCode/1.0.0"})
    assert status == 200 and chain.up.uas == [gg.CLAUDE_CLIENT_UA]


def test_requests_to_other_hosts_keep_their_own_identity(chain, monkeypatch):
    """不是网关的上游一个头都不动：原先那段写在通用代理里，对所有路由请求都自称 Claude 客户端，
    别家服务商也这样（用户判「修的不好」）。现在没带 UA 也不补。"""
    _register_guard()
    monkeypatch.setattr(_gateway, "BASE_URL",
                        "http://gateway.example.invalid/v3/anthropic/model")
    body = _dump(_req([]))
    _call(chain.port, body, extra={"User-Agent": "ZCode/1.0.0"})
    _call(chain.port, body)
    assert chain.up.uas == ["ZCode/1.0.0", None]


def test_without_the_capability_the_identity_is_untouched(chain):
    """对外发行版裁掉 lanzi 域 = 能力不在表里：上游就算是网关也不改身份（与从前完全一致）。"""
    _cap.withdraw("lanzi", "gateway_guard", owner="lanzi")
    status, _h, _t = _call(chain.port, _dump(_req([])), extra={"User-Agent": "ZCode/1.0.0"})
    assert status == 200 and chain.up.uas == ["ZCode/1.0.0"]


def test_gateway_400_gzip_body_is_decoded_and_retried(chain):
    _register_guard()
    chain.up.extra_headers = {"Content-Encoding": "gzip"}
    chain.up.reply = lambda n: ((400, gzip.compress(b'{"error":"request body so large (20480)"}'))
                                if chain.up.hits == 1 else (200, b'{"vendor":"gateway"}'))
    big = _dump(_req([2 * 1024 * 1024] * 10))
    status, _h, text = _call(chain.port, big)
    assert status == 200 and chain.up.hits == 2


def test_gateway_400_broken_gzip_passes_through(chain):
    _register_guard()
    good = gzip.compress(b'{"error":"request body so large (20480)"}')
    broken = good[:20] + b"\x00" * (len(good) - 20)
    chain.up.extra_headers = {"Content-Encoding": "gzip"}
    chain.up.reply = lambda n: (400, broken)
    status, _h, text = _call(chain.port, b'{"model":"m"}')
    assert status == 400 and not _is_prompt_too_long(status, text)
    assert chain.up.hits == 1
    # 同条件对照：同一请求体，网关回的是能解压的 gzip → 解码判 so large → 二次瘦身重发
    chain.up.reply = lambda n: ((400, good) if chain.up.hits == 1
                                else (200, b'{"vendor":"gateway"}'))
    status, _h, text = _call(chain.port, _dump(_req([2 * 1024 * 1024] * 10)))
    assert status == 200 and chain.up.hits == 2


def test_decoded_body_survives_illegal_deflate():
    resp = type("R", (), {"getheader": lambda self, k: {"Content-Encoding": "gzip"}.get(k.lower())})()
    broken = b'\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff' + b'\x07\x00\x00\x00\x00\x00\x00'
    try:
        gzip.decompress(broken)
        raised = None
    except Exception as e:
        raised = e
    assert raised is not None and type(raised).__name__ == "error"
    out = core._decoded_body(resp, broken)
    assert isinstance(out, str)


def test_guard_ignores_same_host_different_port(chain, monkeypatch):
    _register_guard()
    monkeypatch.setattr(_gateway, "BASE_URL", "http://127.0.0.1:3/v3/anthropic/model")
    big = _dump(_req([2 * 1024 * 1024] * 10))
    status, _h, text = _call(chain.port, big)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 1 and chain.up.sizes[0] == len(big)
