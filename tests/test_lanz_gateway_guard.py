# -*- coding: utf-8 -*-
"""lanzi 网关请求体护栏（gateway_guard 纯函数 + proxy_core 的两处接线）。

钉住的行为：
  · 请求体超线且目标是网关 → 代理回 CLI 认的 prompt-too-long，上游一个字节
    都收不到（CLI 收到会自动压缩后重试）
  · lanzi 能力不在表里 → 一切行为与从前完全一致（超线体也照常透传）——
    lanzi 是随时可以去掉的（用户拍板），去掉后护栏必须无痕
  · 目标不是网关（host 对不上）→ 护栏不认，超线体也透传；非网关上游的
    400 一字节都不改道（host 判定在读上游响应体之前）
  · 请求体里有大块 base64（图片附件）→ 不主动拦：字节大 token 小，CLI 压缩
    摘不掉图片，拦了也压不下来
  · 网关自己回了 400 so-large → 转换成同一个 prompt-too-long 形状
  · 网关的其他 400 → 原样重放（头跳逐跳项，content-length 被滤，体靠连接
    关闭界定——与透传路径一致）

起真实代理 server 与假网关，全在 127.0.0.1 的随机端口上，不联网、不落盘。
「空结果」（放行 / 不转换）的用例都带同条件的正向对照（翻转一个条件必须报出），
证明判 None 的路径是活的、不是恒空。
"""
import http.client
import gzip
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import capability as _cap  # noqa: E402
from src.lanzi import gateway as _gateway  # noqa: E402
from src.lanzi import gateway_guard as gg  # noqa: E402
from src.net import proxy_core as core  # noqa: E402

# CLI 内置的识别正则（claude.exe 里的字符串）：message 必须长这样 CLI 才会
# 自动压缩重试——尾巴多一个字都不认
_CLI_TOO_LONG = re.compile(r"prompt is too long: (\d+) tokens > (\d+) maximum$")
# pad 用 -x 交替：- 不在 base64 字符集里，长 pad 不会误中护栏的 base64 判定
GW_BODY = b'{"model":"m","pad":"' + b"-x" * (gg.GUARD_TRIGGER // 2 + 2048) + b'"}'
TAG_GW = "g" * 10


def _is_prompt_too_long(status, body_text):
    if status != 400:
        return False
    try:
        d = json.loads(body_text)
    except ValueError:
        return False
    msg = str((d.get("error") or {}).get("message") or "")
    return bool(_CLI_TOO_LONG.search(msg))


# ---------------------------------------------------------------- 纯函数
@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会往能力表里登记护栏：用例后原样恢复。"""


@pytest.fixture(autouse=True)
def _gateway_points_here(monkeypatch):
    """网关地址指向假上游所在的本机：host 判定才认得出「这是网关」。"""
    monkeypatch.setattr(_gateway, "BASE_URL", "http://127.0.0.1:3/v3/anthropic/model")


def test_request_gate_binds_to_gateway_host_and_size():
    big = gg.request_gate(GW_BODY, "127.0.0.1")
    assert big is not None                       # 正向：该拦的拦
    assert _is_prompt_too_long(400, json.dumps(big))
    payload = json.loads(json.dumps(big))
    n, m = map(int, _CLI_TOO_LONG.search(payload["error"]["message"]).groups())
    assert n > m
    assert gg.request_gate(GW_BODY, "other.example.com") is None   # host 不是网关
    assert gg.request_gate(b"{}", "127.0.0.1") is None             # 体不大
    # 端口比对：网关地址解析出的端口要对上，同主机别的端口上的服务不误拦
    assert gg.request_gate(GW_BODY, "127.0.0.1", port=3) is not None
    assert gg.request_gate(GW_BODY, "127.0.0.1", port=8080) is None
    assert gg.intercepts_host("127.0.0.1", port=3)
    assert not gg.intercepts_host("127.0.0.1", port=8080)


def test_request_gate_passes_base64_payloads():
    img = b'{"messages":[{"content":[{"type":"image","source":{"data":"' \
          + b"A" * 120000 + b'"}}]},"pad":"' + b"-x" * (gg.GUARD_TRIGGER // 2) + b'"}'
    assert gg.request_gate(img, "127.0.0.1") is None
    # 变异对照：同体量不含大块 base64 的纯文本请求必须被拦——放行路径是活的
    plain = b'{"pad":"' + b"-x" * (gg.GUARD_TRIGGER // 2 + 2048) + b'"}'
    assert gg.request_gate(plain, "127.0.0.1") is not None


def test_response_gate_only_converts_gateway_body_too_large():
    hit = gg.response_gate(400, '{"error":"request body so large (3072)"}', "127.0.0.1")
    assert hit is not None
    assert _is_prompt_too_long(400, json.dumps(hit))
    assert gg.response_gate(400, '{"error":"bad request"}', "127.0.0.1") is None
    # 变异对照：同一条普通 400 补上 so large 特征就必须转换——判定不是恒空
    assert gg.response_gate(
        400, '{"error":"bad request body so large"}', "127.0.0.1") is not None
    assert gg.response_gate(401, "so large", "127.0.0.1") is None
    assert gg.response_gate(
        400, '{"error":"request body so large"}', "other.example.com") is None
    assert gg.response_gate(
        400, '{"error":"request body so large"}', "127.0.0.1", port=8080) is None
    # 变异对照：同条件换上正确端口就必须转换——端口判定不是恒空
    assert gg.response_gate(
        400, '{"error":"request body so large"}', "127.0.0.1", port=3) is not None


def test_constants_match_the_real_gateway_limit():
    # 网关实测请求体死线 20 MB（20,971,518 字节放行、24 MB 回 400 so large (20480)）。
    # 护栏触发线必须贴着死线留 9 折余量，不能再用过时的 3 MB 把正常请求提前拦掉。
    assert gg.GATEWAY_BODY_LIMIT == 20480 * 1024
    assert gg.GUARD_TRIGGER == int(gg.GATEWAY_BODY_LIMIT * 0.9)
    # 正向：旧护栏口径下的 2.9 MB 正常文本必须放行；负向：过触发线必须拦
    assert gg.request_gate(b'{"pad":"' + b"-x" * (2900 * 1024 // 2) + b'"}',
                           "127.0.0.1") is None
    assert gg.request_gate(GW_BODY, "127.0.0.1") is not None


def test_intercepts_host_matches_gateway_only():
    assert gg.intercepts_host("127.0.0.1")
    assert not gg.intercepts_host("other.example.com")
    assert not gg.intercepts_host("")


# ---------------------------------------------------------------- 接线（真代理）
class _Upstream(BaseHTTPRequestHandler):
    """假网关：记下收到的请求次数，按 srv.reply() 的配置应答；srv.extra_headers
    可带附加响应头（Content-Encoding 之类）。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        srv = self.server
        srv.hits += 1
        status, data = srv.reply()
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
    srv.extra_headers = {}
    srv.reply = lambda: (200, b'{"vendor":"gateway","usage":{"input_tokens":1,"output_tokens":1}}')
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


def _call(port, body, path="/v1/messages"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    headers = {"Content-Type": "application/json",
               "anthropic-version": "2023-06-01",
               "Authorization": "Bearer entry-secret-token"}
    conn.request("POST", path, body=body, headers=headers)
    resp = conn.getresponse()
    out = (resp.status,
           {k.lower(): v for k, v in resp.getheaders()},
           resp.read().decode("utf-8", "replace"))
    conn.close()
    return out


def test_oversized_body_never_reaches_the_gateway(chain):
    _register_guard()
    status, _h, text = _call(chain.port, GW_BODY)
    assert _is_prompt_too_long(status, text)
    assert chain.up.hits == 0          # 上游一个字节都没收到
    # 拒绝进请求历史（面板「最近请求」可见）且计入独立计数，不混进「放弃」
    hist = chain.stats.req_history
    assert hist and hist[-1][4].endswith("← 失败:body_too_large@0")
    assert hist[-1][2] == 0 and hist[-1][3] == 0   # 没消耗额度（请求没发往上游）
    assert chain.stats.total_body_refused == 1
    assert chain.stats.snapshot()["total_body_refused"] == 1
    assert chain.stats.total_giveups == 0
    # 这条请求不带方案：被拦后只进总请求数与历史，不进「各方案的次数」
    assert chain.stats.snapshot()["routes"] == []


def test_guard_runs_before_parsing(chain, monkeypatch):
    """护栏在解析 model / 摘要之前：被拦的请求一次全量 JSON 解析都不做（几 MB 的体不值得为
    面板一行摘要解析两遍）；拦下的请求照旧计入总请求数。记账先于写响应由下面那条 spy
    用例钉住——这条事后读统计，分不出先后。"""
    _register_guard()
    calls = {"model": 0, "brief": 0}
    orig_m, orig_b = core.parse_request_model, core.parse_request_brief
    monkeypatch.setattr(core, "parse_request_model",
                        lambda b: calls.__setitem__("model", calls["model"] + 1) or orig_m(b))
    monkeypatch.setattr(core, "parse_request_brief",
                        lambda b: calls.__setitem__("brief", calls["brief"] + 1) or orig_b(b))
    status, _h, text = _call(chain.port, GW_BODY)
    assert _is_prompt_too_long(status, text)
    assert calls == {"model": 0, "brief": 0}, calls
    assert chain.stats.total_requests == 1 and chain.stats.total_body_refused == 1
    # 对照：放行的请求照旧解析
    status, _h, text = _call(chain.port, b'{"model":"m"}')
    assert status == 200 and calls == {"model": 1, "brief": 1}, calls


def test_the_refusal_is_booked_before_the_reply_is_written(chain, monkeypatch):
    """记账先于写响应：客户端读完响应那一刻统计已经落。竞态只有约 1/30 的概率露头，
    事后读统计钉不住——在写响应的那一刻看：_replay_status 被调时 total_body_refused 已经是 1。"""
    _register_guard()
    seen = {}
    orig = core.RetryProxyHandler._replay_status

    def spy(self, status, headers, body):
        seen["refused_at_write"] = chain.stats.total_body_refused
        seen["history_at_write"] = len(chain.stats.req_history)
        seen["requests_at_write"] = chain.stats.total_requests
        return orig(self, status, headers, body)
    monkeypatch.setattr(core.RetryProxyHandler, "_replay_status", spy)
    status, _h, text = _call(chain.port, GW_BODY)
    assert _is_prompt_too_long(status, text)
    assert seen == {"refused_at_write": 1, "history_at_write": 1, "requests_at_write": 1}, seen


def test_without_the_capability_the_proxy_behaves_as_before(chain):
    # 摘掉护栏能力（conftest 挂载了全部插件，表里恒有 lanzi；对外发行版裁掉
    # lanzi 目录 = 能力不在表 = 同一道 lookup 返回 None）：同样的超线体照常
    # 透传到上游——lanzi 摘除后无痕
    _cap.withdraw("lanzi", "gateway_guard", owner="lanzi")
    status, _h, text = _call(chain.port, GW_BODY)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 1


def test_guard_ignores_bodies_for_other_hosts(chain, monkeypatch):
    # 护栏在，但网关地址不指这台假上游（host 对不上）→ 超线体也透传
    _register_guard()
    monkeypatch.setattr(_gateway, "BASE_URL",
                        "http://gateway.example.invalid/v3/anthropic/model")
    status, _h, text = _call(chain.port, GW_BODY)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 1
    assert "lanzi/gateway_guard" in _cap._IMPL   # 护栏确实在表里（非缺席态）


def test_gateway_400_so_large_is_translated(chain):
    _register_guard()
    chain.up.reply = lambda: (400, b'{"error":"request body so large (3072)"}')
    status, _h, text = _call(chain.port, b'{"model":"m"}')
    assert _is_prompt_too_long(status, text)
    assert chain.up.hits == 1          # 请求确实到过网关（体不大，护栏不拦）


def test_other_400_passes_through_untouched(chain, monkeypatch):
    _register_guard()
    raw = '{"error":{"type":"invalid_request_error","message":"bad field"}}'
    chain.up.reply = lambda: (400, raw.encode("utf-8"))
    status, hdrs, text = _call(chain.port, b'{"model":"m"}')
    # 网关的普通 400：原样重放。content-length 是逐跳头被滤（体靠连接关闭界定，
    # 与透传路径一致）；content-type 照传
    assert status == 400 and text == raw
    assert "content-length" not in hdrs and "content-type" in hdrs
    assert chain.up.hits == 1
    # 同样的 400 换到非网关上游：一字节不改道，原路径透传
    monkeypatch.setattr(_gateway, "BASE_URL",
                        "http://gateway.example.invalid/v3/anthropic/model")
    status, _h, text = _call(chain.port, b'{"model":"m"}')
    assert status == 400 and text == raw
    assert chain.up.hits == 2


def test_route_requests_are_guarded(chain, monkeypatch):
    # 会话进程实际都走 /r/<标签> 入口：护栏对路由请求同样生效
    _register_guard()

    def resolver(tag):
        if tag != TAG_GW:
            return None
        return {"name": "网关", "auth": "bearer", "key": "sk-g",
                "base_url": "http://127.0.0.1:%d/v3/anthropic/model"
                            % chain.up.server_address[1]}

    chain.server.route_resolver = resolver
    chain.server.route_token = "entry-secret-token"
    status, _h, text = _call(chain.port, GW_BODY,
                             path="/r/%s/v1/messages" % TAG_GW)
    assert _is_prompt_too_long(status, text)
    assert chain.up.hits == 0          # 路由请求的超线体同样到不了上游
    # 被拦的路由请求照旧计入该方案的次数（面板「各方案的次数」与「总请求」同口径）
    routes = chain.stats.snapshot()["routes"]
    assert [(r["tag"], r["name"], r["requests"]) for r in routes] == [(TAG_GW, "网关", 1)], routes
    # 网关的普通 400 经路由入口：原样重放（同上，content-length 被滤）
    chain.up.reply = lambda: (400, b'{"error":"bad request"}')
    status, hdrs, text = _call(chain.port, b'{"model":"m"}',
                               path="/r/%s/v1/messages" % TAG_GW)
    assert (status, text) == (400, '{"error":"bad request"}')
    assert "content-length" not in hdrs and "content-type" in hdrs
    assert chain.up.hits == 1          # 超线那次被拦没到上游，这是第一个到的
    # route 指向非网关 host：400 一字节不改道
    monkeypatch.setattr(_gateway, "BASE_URL",
                        "http://gateway.example.invalid/v3/anthropic/model")
    chain.up.reply = lambda: (400, b'{"error":"route 400"}')
    status, _h, text = _call(chain.port, b'{"model":"m"}',
                             path="/r/%s/v1/messages" % TAG_GW)
    assert (status, text) == (400, '{"error":"route 400"}')
    assert chain.up.hits == 2


def test_gateway_400_gzip_body_is_translated(chain):
    # 网关若无视 identity 压缩了错误响应（Content-Encoding: gzip），兜底转换
    # 也要接得住：先解压再判
    _register_guard()
    chain.up.extra_headers = {"Content-Encoding": "gzip"}
    chain.up.reply = lambda: (400, gzip.compress(b'{"error":"request body so large (3072)"}'))
    status, _h, text = _call(chain.port, b'{"model":"m"}')
    assert _is_prompt_too_long(status, text)
    assert chain.up.hits == 1


def test_gateway_400_broken_gzip_passes_through(chain):
    # 变异对照（对着上面 gzip 正向用例）：压缩流坏掉（zlib.error 那一支）→
    # 按原文判、特征不中 → 400 原样透传，客户端不会收到连接重置
    _register_guard()
    good = gzip.compress(b'{"error":"request body so large (3072)"}')
    broken = good[:20] + b"\x00" * (len(good) - 20)   # 数据段改坏：解出垃圾字节
    chain.up.extra_headers = {"Content-Encoding": "gzip"}
    chain.up.reply = lambda: (400, broken)
    status, hdrs, text = _call(chain.port, b'{"model":"m"}')
    assert status == 400 and not _is_prompt_too_long(status, text)
    assert chain.up.hits == 1
    # 正向对照回添：同一上游换回好 gzip 体必须被转换——负路径是活的
    chain.up.reply = lambda: (400, good)
    status, _h, text = _call(chain.port, b'{"model":"m"}')
    assert _is_prompt_too_long(status, text)


def test_decoded_body_survives_illegal_deflate():
    # zlib.error 那一支：deflate 数据本身非法（BTYPE=3，zlib.error 不是 OSError
    # 子类）→ 按原文判不抛——护栏的兜底语义对它也成立
    resp = type("R", (), {"getheader": lambda self, k: {"Content-Encoding": "gzip"}.get(k.lower())})()
    broken = b'\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff' + b'\x07\x00\x00\x00\x00\x00\x00'
    try:
        gzip.decompress(broken)
        raised = None
    except Exception as e:
        raised = e          # 样本自证：确定抛 zlib.error（zlib "error"）
    assert raised is not None and type(raised).__name__ == "error"
    out = core._decoded_body(resp, broken)
    assert isinstance(out, str)


def test_guard_ignores_same_host_different_port(chain, monkeypatch):
    # 网关地址的端口与本机假上游（随机端口）对不上：同主机别的服务不能误拦
    _register_guard()
    monkeypatch.setattr(_gateway, "BASE_URL", "http://127.0.0.1:3/v3/anthropic/model")
    status, _h, text = _call(chain.port, GW_BODY)
    assert status == 200 and json.loads(text)["vendor"] == "gateway"
    assert chain.up.hits == 1
