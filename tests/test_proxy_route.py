# -*- coding: utf-8 -*-
"""重试代理的按方案路由（proxy_core 的 /r/<标签>/ 与 proxy 的入口管理）。

用户令（2026-12-06）：重试代理必须对所有模型生效；多会话可能各用各家（会话 1 用 A 家、
会话 2 用 B 家）；切换过程后台怎么做用户无感。这里钉住：

  · 带标签的请求逐请求去自己那一家：端点、路径前缀、鉴权头与密钥都是这一家的
  · 两个方案并发打过来互不串线（密钥绝不能去错家）
  · 入口令牌不对就拒，一个字节都不往外发；标签不认识 / 没装路由也不往错的地方发
  · 带标签的请求发往上游自称 Claude 客户端（有的网关按 UA 白名单放行协议）
  · 不带标签的请求走原来的单上游路径，一个字没变
  · 重试循环对路由请求照常工作（429 重试打的是同一家）
  · 入口令牌只生成一次，记忆直连地址不会把它抹掉
  · 会话入口的常驻保障只起 37349：不改 settings.json、不改自启偏好；用户手动停过就尊重

起真实代理 server 与假上游，全在 127.0.0.1 的随机端口上，不联网。
"""
import http.client
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import capability as _cap  # noqa: E402
from src.net import proxy as px  # noqa: E402
from src.net import proxy_core as core  # noqa: E402

TAG_A, TAG_B = "a" * 10, "b" * 10


@pytest.fixture(autouse=True)
def _capability_table(capability_table):
    """本文件会换掉能力表里的代理：用例后原样恢复。"""


class _Upstream(BaseHTTPRequestHandler):
    """假供应商：记下每次请求的路径与鉴权头，按自己的名字回话；可以指定前几次回 429。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        srv = self.server
        srv.seen.append({"path": self.path,
                         "auth": self.headers.get("Authorization") or "",
                         "xkey": self.headers.get("x-api-key") or "",
                         "host": self.headers.get("Host") or "",
                         "ver": self.headers.get("anthropic-version") or "",
                         "ua": self.headers.get("User-Agent") or "",
                         "enc": self.headers.get("Accept-Encoding") or ""})
        srv.hits += 1
        if srv.hits <= srv.throttle_first:
            data = b'{"type":"error","error":{"type":"rate_limit_error"}}'
            self.send_response(429)
        else:
            body = {"vendor": srv.vendor}
            if getattr(srv, "usage", None):
                body["usage"] = srv.usage          # 带用量的明文应答（统计要能记到账）
            data = json.dumps(body).encode("utf-8")
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _upstream(vendor, throttle_first=0):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
    srv.vendor, srv.seen, srv.hits, srv.throttle_first = vendor, [], 0, throttle_first
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.05), daemon=True).start()
    return srv


def _stop(srv):
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def chain(monkeypatch):
    """真实代理 + 三个假上游：A（Bearer）、B（x-api-key）、C（不带标签时的单上游）。"""
    monkeypatch.setitem(core.RETRY_CFG, "backoff_enabled", False)     # 重试不等待
    a, b, c = _upstream("A"), _upstream("B"), _upstream("C")
    server, stats, stop_event = core.create_server(
        "127.0.0.1", 0, ("127.0.0.1", c.server_address[1], "http"))
    core.server_thread_start(server, stop_event)

    def resolver(tag):
        return {
            TAG_A: {"name": "A 家", "base_url": "http://127.0.0.1:%d/anthropic" % a.server_address[1],
                    "auth": "bearer", "key": "sk-a"},
            TAG_B: {"name": "B 家", "base_url": "http://127.0.0.1:%d/api/paas/v4/" % b.server_address[1],
                    "auth": "x-api-key", "key": "sk-b"},
        }.get(tag)

    server.route_resolver, server.route_token = resolver, "entry-secret-token"
    ns = type("Chain", (), {})()
    ns.a, ns.b, ns.c, ns.server, ns.stats = a, b, c, server, stats
    ns.port = server.server_address[1]
    yield ns
    core.stop_server(server, stop_event)
    for s in (a, b, c):
        _stop(s)


def _call(port, path, token="entry-secret-token", extra=None, body=b'{"model":"m"}'):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    headers = {"Content-Type": "application/json", "anthropic-version": "2023-06-01"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    headers.update(extra or {})
    conn.request("POST", path, body=body, headers=headers)
    resp = conn.getresponse()
    out = (resp.status, resp.read().decode("utf-8", "replace"))
    conn.close()
    return out


# ---------------------------------------------------------------- 转发到自己那一家

def test_each_tag_goes_to_its_own_vendor_with_its_own_key(chain):
    assert _call(chain.port, "/r/%s/v1/messages?beta=true" % TAG_A)[0] == 200
    assert _call(chain.port, "/r/%s/v1/messages?beta=true" % TAG_B)[0] == 200
    a, b = chain.a.seen[0], chain.b.seen[0]
    assert a["auth"] == "Bearer sk-a" and a["xkey"] == ""
    assert b["xkey"] == "sk-b" and b["auth"] == ""
    assert chain.c.seen == []                        # 单上游没被牵连


def test_path_is_rewritten_to_the_vendors_endpoint(chain):
    _call(chain.port, "/r/%s/v1/messages?beta=true" % TAG_A)
    _call(chain.port, "/r/%s/v1/messages/count_tokens" % TAG_B)
    assert chain.a.seen[0]["path"] == "/anthropic/v1/messages?beta=true"
    assert chain.b.seen[0]["path"] == "/api/paas/v4/v1/messages/count_tokens"   # 末尾斜杠不多不少


def test_the_vendors_own_query_string_is_kept(chain):
    """对抗审计（2026-12-06）NET-P3：端点自己带查询串的网关（…/anthropic?api-version=2），
    原来只取路径部分，这一家的请求就少了那几个参数。"""
    chain.server.route_resolver = lambda tag: {
        "name": "A 家", "base_url": "http://127.0.0.1:%d/anthropic?api-version=2" % chain.a.server_address[1],
        "auth": "bearer", "key": "sk-a"}
    assert _call(chain.port, "/r/%s/v1/messages?beta=true" % TAG_A)[0] == 200
    assert chain.a.seen[0]["path"] == "/anthropic/v1/messages?beta=true&api-version=2"
    assert _call(chain.port, "/r/%s/v1/messages" % TAG_A)[0] == 200
    assert chain.a.seen[1]["path"] == "/anthropic/v1/messages?api-version=2"


def test_host_and_protocol_headers_belong_to_the_vendor(chain):
    _call(chain.port, "/r/%s/v1/messages" % TAG_A, extra={"anthropic-beta": "x-1"})
    a = chain.a.seen[0]
    assert a["host"] == "127.0.0.1:%d" % chain.a.server_address[1]      # 不是代理入口的端口
    assert a["ver"] == "2023-06-01"
    assert chain.a.seen and "entry-secret-token" not in json.dumps(chain.a.seen)   # 入口令牌不外传


def test_the_entry_token_is_never_forwarded_as_a_credential(chain):
    _call(chain.port, "/r/%s/v1/messages" % TAG_A)
    _call(chain.port, "/r/%s/v1/messages" % TAG_B)
    for rec in chain.a.seen + chain.b.seen:
        assert "entry-secret-token" not in rec["auth"] + rec["xkey"]


def test_response_and_usage_flow_back_to_the_client(chain):
    status, body = _call(chain.port, "/r/%s/v1/messages" % TAG_B)
    assert status == 200 and json.loads(body) == {"vendor": "B"}


def test_upstreams_are_always_asked_for_an_uncompressed_response(chain):
    """用量统计靠在明文流里找 usage。Claude CLI 默认带 Accept-Encoding: gzip, deflate, br，
    DeepSeek 对它回 Brotli 压缩的 SSE——代理原样转发压缩字节，解析器在二进制里找不到任何
    事件，每条请求都记 in=0 out=0（2026-12-06 真机实锤；智谱不理这个头、回明文，所以同一段
    逻辑在智谱上是好的）。所以代理一律向上游要 identity：带标签的、不带标签的两条路都算，
    客户端带什么压缩头都不转发。"""
    gz = {"Accept-Encoding": "gzip, deflate, br"}
    assert _call(chain.port, "/r/%s/v1/messages" % TAG_A, extra=gz)[0] == 200
    assert _call(chain.port, "/r/%s/v1/messages" % TAG_B, extra=gz)[0] == 200
    assert _call(chain.port, "/v1/messages", token="the-users-own-token", extra=gz)[0] == 200
    assert [r["enc"] for r in chain.a.seen + chain.b.seen + chain.c.seen] == ["identity"] * 3


def test_tagged_requests_introduce_themselves_as_a_claude_client(chain):
    """有的网关按 UA 白名单放行 Anthropic 协议，不是 claude-cli 的一律 403。会话进程
    自报的 UA 跟着基座走，原样转发的话密钥验证是绿的、对话却整段 403：带标签的请求
    发往上游一律自称 Claude 客户端（没带 UA 也补上）；自报 claude-cli/ 的保留自己的
    版本号；不带标签的单上游路径照旧透传。"""
    own = "claude-cli/2.9.1 (external, cli)"
    _call(chain.port, "/r/%s/v1/messages" % TAG_A, extra={"User-Agent": "ZCode/1.0.0"})
    _call(chain.port, "/r/%s/v1/messages" % TAG_B)                      # 没带 UA
    _call(chain.port, "/r/%s/v1/messages" % TAG_A, extra={"user-agent": own})
    _call(chain.port, "/v1/messages", token="the-users-own-token",
          extra={"User-Agent": "ZCode/1.0.0"})
    assert [r["ua"] for r in chain.a.seen] == [core.CLAUDE_CLIENT_UA, own]
    assert chain.b.seen[0]["ua"] == core.CLAUDE_CLIENT_UA
    assert chain.c.seen[0]["ua"] == "ZCode/1.0.0"
    # 换的只有身份这一个头：客户端其余的头照旧带到
    assert chain.a.seen[0]["ver"] == "2023-06-01"


def test_the_proxy_and_key_verification_claim_the_same_identity():
    """代理与设置页的密钥验证必须自称同一个客户端。两边各写一份值，漂移了就是
    「验证是绿的、对话 403」。"""
    from src.harness import ai_providers
    assert core.CLAUDE_CLIENT_UA == ai_providers._API_UA
    assert core.CLAUDE_CLIENT_UA.startswith("claude-cli/")


def test_usage_from_a_plain_response_is_counted(chain):
    """统计在明文响应上成立：上游回的 usage 进了代理的账（上一条保证上游回的就是明文）。"""
    chain.a.usage = {"input_tokens": 7, "output_tokens": 3}
    status, body = _call(chain.port, "/r/%s/v1/messages" % TAG_A,
                         extra={"Accept-Encoding": "gzip, deflate, br"})
    assert status == 200 and json.loads(body)["usage"] == {"input_tokens": 7, "output_tokens": 3}
    snap = chain.stats.snapshot()
    assert (snap["total_input_tokens"], snap["total_output_tokens"]) == (7, 3)


def test_requests_are_counted_per_vendor(chain):
    for _ in range(3):
        _call(chain.port, "/r/%s/v1/messages" % TAG_A)
    _call(chain.port, "/r/%s/v1/messages" % TAG_B)
    snap = chain.stats.snapshot()
    assert {r["tag"]: r["requests"] for r in snap["routes"]} == {TAG_A: 3, TAG_B: 1}
    assert {r["tag"]: r["name"] for r in snap["routes"]} == {TAG_A: "A 家", TAG_B: "B 家"}   # 面板显示方案名
    assert snap["last_route"] == "B 家"
    conn = http.client.HTTPConnection("127.0.0.1", chain.port, timeout=10)
    conn.request("GET", "/__proxy/stats")
    ctl = json.loads(conn.getresponse().read().decode("utf-8"))
    conn.close()
    assert ctl["routes"][0] == {"tag": TAG_A, "name": "A 家", "requests": 3}   # 按请求数降序
    assert ctl["last_route"] == "B 家"


# ---------------------------------------------------------------- 并发不串线

def test_two_vendors_in_parallel_never_cross(chain):
    """会话 1 用 A 家、会话 2 用 B 家同时打：每一家的上游只见到自己的密钥。"""
    results = []

    def worker(tag, n):
        for _ in range(n):
            results.append((tag, _call(chain.port, "/r/%s/v1/messages" % tag)[1]))

    ts = [threading.Thread(target=worker, args=(TAG_A, 12)),
          threading.Thread(target=worker, args=(TAG_B, 12))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert len(results) == 24
    assert all(json.loads(b) == {"vendor": "A"} for tag, b in results if tag == TAG_A)
    assert all(json.loads(b) == {"vendor": "B"} for tag, b in results if tag == TAG_B)
    assert len(chain.a.seen) == 12 and len(chain.b.seen) == 12 and chain.c.seen == []
    assert all(r["auth"] == "Bearer sk-a" and r["xkey"] == "" for r in chain.a.seen)
    assert all(r["xkey"] == "sk-b" and r["auth"] == "" for r in chain.b.seen)


# ---------------------------------------------------------------- 拒绝与兜底

def test_a_wrong_entry_token_is_refused_and_nothing_leaves(chain):
    for bad in ("wrong-token", "", "sk-a", "sk-b", "Bearer entry-secret-token"):
        status, body = _call(chain.port, "/r/%s/v1/messages" % TAG_A, token=bad)
        assert status == 401 and "bad entry token" in body, (bad, status, body)
    # 令牌对了但形态不对（少了 Bearer ）同样拒
    status, _ = _call(chain.port, "/r/%s/v1/messages" % TAG_A, token=None,
                      extra={"Authorization": "entry-secret-token"})
    assert status == 401
    # 放在别的头里也不认
    assert _call(chain.port, "/r/%s/v1/messages" % TAG_A, token=None,
                 extra={"x-api-key": "entry-secret-token"})[0] == 401
    assert chain.a.seen == [] and chain.b.seen == [] and chain.c.seen == []


def test_unknown_tag_or_bad_shape_never_reaches_a_vendor(chain):
    status, body = _call(chain.port, "/r/cccccccccc/v1/messages")
    assert status == 502 and "unknown route" in body
    assert _call(chain.port, "/r/no-slash")[0] == 404
    assert _call(chain.port, "/r/")[0] == 404
    # 标签里混进别的字符（编码过的斜杠、点）不算一个标签：不当成「A 家 + 别的路径」
    for odd in ("%2F..%2Fv1", ".."):
        assert _call(chain.port, "/r/%s/v1/messages" % odd)[0] == 404, odd
    # 长得像标签、但谁也不认识：同样不往任何一家发
    assert _call(chain.port, "/r/aaaa/v1/messages")[0] == 502
    assert chain.a.seen == [] and chain.b.seen == [] and chain.c.seen == []


def test_a_vendor_without_an_endpoint_is_refused_not_guessed(chain):
    chain.server.route_resolver = lambda tag: {"name": "没端点", "base_url": "", "key": "k"}
    status, body = _call(chain.port, "/r/%s/v1/messages" % TAG_A)
    assert status == 502
    chain.server.route_resolver = lambda tag: {"base_url": "http://[::bad", "key": "k"}
    assert _call(chain.port, "/r/%s/v1/messages" % TAG_A)[0] == 502
    assert chain.a.seen == [] and chain.b.seen == [] and chain.c.seen == []


def test_a_crashing_resolver_does_not_take_the_proxy_down(chain):
    def boom(tag):
        raise RuntimeError("table unreadable")
    chain.server.route_resolver = boom
    status, body = _call(chain.port, "/r/%s/v1/messages" % TAG_A)
    assert status == 502 and chain.a.seen == []


def test_without_a_router_tagged_requests_get_service_unavailable(chain):
    chain.server.route_resolver = None
    status, body = _call(chain.port, "/r/%s/v1/messages" % TAG_A)
    assert status == 503 and "not available" in body
    chain.server.route_resolver, chain.server.route_token = (lambda t: {"base_url": "http://x"}), ""
    assert _call(chain.port, "/r/%s/v1/messages" % TAG_A)[0] == 503       # 没有令牌同样不服务
    assert chain.c.seen == []          # 关键：绝不当普通路径转给单上游


def test_requests_without_a_tag_still_use_the_single_upstream_unchanged(chain):
    status, body = _call(chain.port, "/v1/messages?beta=true", token="the-users-own-token")
    assert status == 200 and json.loads(body) == {"vendor": "C"}
    c = chain.c.seen[0]
    assert c["auth"] == "Bearer the-users-own-token"        # 鉴权头原样透传（现状）
    assert c["path"] == "/v1/messages?beta=true"            # 路径原样
    assert c["host"] == "127.0.0.1:%d" % chain.c.server_address[1]
    assert chain.stats.snapshot()["routes"] == []           # 不计入按方案计数


# ---------------------------------------------------------------- 重试照常

def test_a_throttled_vendor_is_retried_against_itself(chain):
    a = _upstream("A2", throttle_first=2)
    try:
        chain.server.route_resolver = lambda tag: {
            "name": "A 家", "base_url": "http://127.0.0.1:%d" % a.server_address[1],
            "auth": "bearer", "key": "sk-a"}
        status, body = _call(chain.port, "/r/%s/v1/messages" % TAG_A)
        assert status == 200 and json.loads(body) == {"vendor": "A2"}
        assert len(a.seen) == 3                               # 两次 429 + 一次成功，全打同一家
        assert all(r["auth"] == "Bearer sk-a" for r in a.seen)
        assert chain.stats.snapshot()["total_retries"] == 2
        assert chain.c.seen == []
    finally:
        _stop(a)


# ---------------------------------------------------------------- 入口管理（proxy.py）

class _FakeCtl:
    """ProxyController 的替身：不起任何进程，只记下被调了什么。"""
    def __init__(self):
        self.calls, self.running, self.server = [], False, None
        self.port_free, self.answers_ping = True, False
        self.snap = {"in_flight_retries": 0, "last_overload_ts": None, "last_fail": None,
                     "routes": [], "last_route": None}

    def snapshot(self, history_limit=None):
        return self.snap

    def port_in_use(self, host=None, port=None):
        self.calls.append(("port_in_use", port))
        return not self.port_free

    def ping_existing(self, host=None, port=None):
        self.calls.append(("ping", port))
        return self.answers_ping

    def start(self, host=None, port=None):
        self.calls.append(("start", port))
        self.running = True
        self.server = type("S", (), {})()

    def stop(self):
        self.running = False


@pytest.fixture
def entry(tmp_path, monkeypatch):
    state = tmp_path / "proxy_state.json"
    monkeypatch.setattr(px, "PROXY_STATE_PATH", str(state))
    monkeypatch.setattr(px, "_saved_direct", None)
    monkeypatch.setattr(px, "_route_token_cache", None)
    monkeypatch.setattr(px, "_route_resolver", None)
    monkeypatch.setattr(px, "_route_user_stopped", False)
    monkeypatch.setattr(px, "_route_stopped_disk", None)
    monkeypatch.setattr(px, "_bili_mode", "off")
    monkeypatch.setattr(px, "_proxy_notify", lambda: None)
    monkeypatch.setattr(px, "set_proxy_autostart", lambda on: None)
    monkeypatch.setattr(px, "_bili_switching", False)
    monkeypatch.setattr(px._bili, "ping_existing", lambda port=None: False)
    monkeypatch.setattr(px._bili, "stop", lambda: None)
    monkeypatch.setattr(px._ctl, "stop", lambda: None)
    ctl = _FakeCtl()
    monkeypatch.setattr(px, "_ctl", ctl)
    ns = type("Entry", (), {})()
    ns.state, ns.ctl = state, ctl
    ns.applied = []
    monkeypatch.setattr(px._bmgr, "apply", lambda target: (ns.applied.append(target), [target], []))
    yield ns
    monkeypatch.setattr(px, "_route_token_cache", None)
    monkeypatch.setattr(px, "_route_stopped_disk", None)


def _resolver(tag):
    return {"name": "A 家", "base_url": "https://a.example.com", "auth": "bearer", "key": "k"}


def test_the_entry_token_is_generated_once_and_persists(entry):
    t1, t2 = px.route_token(), px.route_token()
    assert t1 == t2 and len(t1) == 48 and t1.isalnum()
    assert json.loads(entry.state.read_text(encoding="utf-8"))["route_token"] == t1
    px._route_token_cache = None                            # 进程重启后读同一个
    assert px.route_token() == t1


def test_remembering_a_direct_url_does_not_wipe_the_entry_token(entry):
    tok = px.route_token()
    px._remember_direct("https://real.example.com/anthropic")
    d = json.loads(entry.state.read_text(encoding="utf-8"))
    assert d["route_token"] == tok and d["direct_url"] == "https://real.example.com/anthropic"
    assert px._load_saved_direct() == "https://real.example.com/anthropic"


def test_a_good_token_in_the_file_is_kept(entry):
    entry.state.write_text(json.dumps({"route_token": "z" * 40}), encoding="utf-8")
    assert px.route_token() == "z" * 40
    px._route_token_cache = None                             # 令牌是进程内缓存的：换文件要重读
    entry.state.write_text('{"route_token": "short"}', encoding="utf-8")
    assert px.route_token() != "short" and len(px.route_token()) == 48
    px._route_token_cache = None
    entry.state.write_text("{broken", encoding="utf-8")           # 半截文件当空的
    assert len(px.route_token()) == 48


def test_a_read_only_state_file_still_yields_a_working_token(entry, monkeypatch):
    def cannot(**fields):
        raise OSError("disk is read-only")
    monkeypatch.setattr(px, "_write_proxy_state", cannot)
    assert len(px.route_token()) == 48 and px.route_token() == px.route_token()


def test_route_entry_registers_the_resolver_and_builds_the_tagged_url(entry):
    entry.ctl.running = True
    got, why = px.route_entry(TAG_A, _resolver)
    assert why == "" and got == ("http://127.0.0.1:%d/r/%s" % (px.LISTEN_PORT, TAG_A), px.route_token())
    assert px._route_resolver is _resolver
    px.route_entry(TAG_A, _resolver)                           # 重复登记是空操作
    assert px._route_resolver is _resolver and entry.ctl.calls == []      # 已在跑：没再探端口、没再起


def test_route_entry_starts_the_proxy_itself_when_needed(entry):
    got, why = px.route_entry(TAG_A, _resolver)
    assert why == "" and got is not None
    assert entry.ctl.calls == [("port_in_use", px.LISTEN_PORT), ("start", px.LISTEN_PORT)]
    assert entry.applied == []                                 # settings.json 的 base_url 一个字没动
    px.ensure_route_running()
    assert entry.ctl.calls.count(("start", px.LISTEN_PORT)) == 1      # 幂等


def test_route_entry_needs_a_resolver_and_a_good_tag(entry):
    entry.ctl.running = True
    assert px.route_entry(TAG_A) == (None, "没有登记按方案路由")
    assert entry.ctl.calls == []                                # 没登记就不该去起代理
    for bad in ("", "有中文", "a/b", "x" * 65, None):
        assert px.route_entry(bad, _resolver)[0] is None
    assert px._route_resolver is None                          # 非法标签：连登记都不做


def test_route_entry_follows_the_bili_link_only_when_allowed(entry, monkeypatch):
    entry.ctl.running = True
    monkeypatch.setattr(px._bili, "ping_existing", lambda port=None: True)
    monkeypatch.setattr(px, "_bili_mode", "on")
    got, _ = px.route_entry(TAG_A, _resolver)
    assert got[0] == "http://127.0.0.1:%d/bili/http://127.0.0.1:%d/r/%s" % (
        px.BILI_PORT, px.LISTEN_PORT, TAG_A)
    got, _ = px.route_entry(TAG_A, _resolver, allow_bili=False)        # 别的方案的会话不走压缩层
    assert got[0] == "http://127.0.0.1:%d/r/%s" % (px.LISTEN_PORT, TAG_A)
    monkeypatch.setattr(px, "_bili_mode", "off")
    assert px.route_entry(TAG_A, _resolver)[0][0] == "http://127.0.0.1:%d/r/%s" % (px.LISTEN_PORT, TAG_A)


def test_a_manual_stop_is_respected_and_not_overridden(entry):
    entry.ctl.running = True
    px.stop_proxy(remember=False)                              # 内部回退：不算用户停的
    assert px._route_user_stopped is False
    px.stop_proxy(remember=True)
    assert px._route_user_stopped is True
    got, why = px.route_entry(TAG_A, _resolver)
    assert got is None and "手动停止" in why
    assert entry.ctl.calls == []                                # 没替用户重新拉起


def test_a_foreign_instance_on_the_port_is_not_good_enough(entry):
    entry.ctl.port_free, entry.ctl.answers_ping = False, True
    got, why = px.route_entry(TAG_A, _resolver)
    assert got is None and "另一个重试代理实例" in why
    entry.ctl.answers_ping = False
    got, why = px.route_entry(TAG_A, _resolver)
    assert got is None and "占用" in why
    assert not any(c[0] == "start" for c in entry.ctl.calls)


def test_starting_the_proxy_by_hand_lifts_the_manual_stop(entry, monkeypatch):
    px._route_user_stopped = True
    monkeypatch.setattr(px, "set_proxy_autostart", lambda on: None)
    monkeypatch.setattr(px, "_wait_bili_ready", lambda timeout=None: None)
    monkeypatch.setattr(px._bili, "start", lambda mode="on": None)
    ok, msg = px.start_proxy(bili_mode="off")
    assert ok, msg
    assert px._route_user_stopped is False


def test_a_manual_stop_survives_a_restart(entry, monkeypatch):
    """对抗审计（2026-12-06）NET-P2：手动停止原先只记在内存里——工具重启后归零，下一个
    会话照旧把代理拉起来。跨启动的那一份记在 proxy_state.json。"""
    entry.ctl.running = True
    px.stop_proxy(remember=True)
    assert json.loads(entry.state.read_text(encoding="utf-8"))["route_stopped"] is True
    # 工具重启：内存里的标记归零，只剩盘上那一份
    monkeypatch.setattr(px, "_route_user_stopped", False)
    monkeypatch.setattr(px, "_route_stopped_disk", None)
    got, why = px.route_entry(TAG_A, _resolver)
    assert got is None and "手动停止" in why and entry.ctl.calls == []   # 没替用户重新拉起
    monkeypatch.setattr(px, "_upstream_of", lambda url: ("h", 80, "http"))
    monkeypatch.setattr(px, "_direct_url", lambda: "http://h")
    monkeypatch.setattr(px._cap, "lookup", lambda *a: None)
    assert px._status_payload()["routing"]["stopped_by_user"] is True    # 面板照样说得出是被手动停的
    # 用户亲手启动：撤销（盘上那一份也清）
    monkeypatch.setattr(px, "_wait_bili_ready", lambda timeout=None: None)
    monkeypatch.setattr(px._bili, "start", lambda mode="on": None)
    ok, msg = px.start_proxy(bili_mode="off")
    assert ok, msg
    assert json.loads(entry.state.read_text(encoding="utf-8"))["route_stopped"] is False
    # 再重启一次：入口恢复自动拉起
    monkeypatch.setattr(px, "_route_user_stopped", False)
    monkeypatch.setattr(px, "_route_stopped_disk", None)
    assert px.route_entry(TAG_A, _resolver)[1] == ""
    # 内部回退（不是用户停的）不留下「手动停止」：从没动过代理的机器照旧自动拉起
    entry.ctl.running = True
    px.stop_proxy(remember=False)
    assert json.loads(entry.state.read_text(encoding="utf-8"))["route_stopped"] is False
    assert px._route_stopped_by_user() is False


def test_a_write_that_races_with_another_one_keeps_both_keys(entry, monkeypatch):
    """对抗审计（2026-12-06）NET-P3：状态文件的读-改-写原先不持锁——A 读到旧快照、B 完整
    写入一个键、A 再把它的旧快照写回去，B 的键就没了（直连地址与入口令牌互相抹）。"""
    real_load = json.load
    ready, release = threading.Event(), threading.Event()
    box = {}
    px._write_proxy_state(seed=0)                        # 文件得先在：读不到就不走 json.load 了

    def slow_load(f):
        d = real_load(f)
        if threading.get_ident() == box.get("tid"):     # 只拖住 A 这一线程的第一次读
            box["tid"] = None
            ready.set()
            assert release.wait(5)
        return d
    monkeypatch.setattr(px.json, "load", slow_load)

    def a():
        box["tid"] = threading.get_ident()
        px._write_proxy_state(mine=1)
    ta = threading.Thread(target=a)
    ta.start()
    assert ready.wait(5)
    tb = threading.Thread(target=lambda: px._write_proxy_state(other=2))
    tb.start()
    tb.join(0.3)                         # 给 B 一点时间跑到锁上（不断言它被挡：那是时间依赖，
    release.set()                        # 锁有没有生效由下面的文件状态确定性地证明）
    ta.join(5)
    tb.join(5)
    assert json.loads(entry.state.read_text(encoding="utf-8")) == {"seed": 0, "mine": 1, "other": 2}


def test_setting_a_resolver_on_a_running_server_takes_effect_at_once(entry):
    srv = entry.ctl.server = type("S", (), {})()
    px.set_route_resolver(_resolver)
    assert srv.route_resolver is _resolver and srv.route_token == px.route_token()
    px.set_route_resolver(None)
    assert srv.route_resolver is None and srv.route_token == ""


def test_status_reports_the_routing_state(entry, monkeypatch):
    monkeypatch.setattr(px, "_upstream_of", lambda url: ("h", 80, "http"))
    monkeypatch.setattr(px, "_direct_url", lambda: "http://h")
    monkeypatch.setattr(px._cap, "lookup", lambda *a: None)
    j = px._status_payload()
    assert j["routing"] == {"ready": False, "stopped_by_user": False, "last": None, "counts": []}
    px.set_route_resolver(_resolver)
    entry.ctl.running = True
    entry.ctl.snap.update({"routes": [{"tag": TAG_A, "name": "A 家", "requests": 5}], "last_route": "A 家"})
    entry.ctl.server = type("S", (), {"upstream_host": "h", "upstream_port": 80})
    j = px._status_payload()
    assert j["routing"]["ready"] is True
    assert j["routing"]["counts"] == [{"tag": TAG_A, "name": "A 家", "requests": 5}]
    assert j["routing"]["last"] == "A 家"


# ---------------------------------------------------------------- 收尾审计（2026-12-06）

def test_two_sessions_asking_for_the_entry_token_at_once_get_the_same_one(entry, monkeypatch):
    """收尾审计（2026-12-06）NET P2：状态文件里还没有令牌时（升级后第一批、文件丢了）
    两个会话同时启动，原先各造各的——代理手里是 A、会话手里是 B，带标签的请求全被拒；
    而且缓存定了局，重启会话也救不回，只能重启工具。"""
    arrived, lock, both = [], threading.Lock(), threading.Event()
    real_hex = px.secrets.token_hex

    def slow_hex(n):
        # 走到这里 = 读完了盘、还没写。旧写法下两个线程都走得到；加了锁之后第二个线程
        # 进不来——等不到就超时放行，所以两种写法都不会卡死
        with lock:
            arrived.append(1)
            if len(arrived) >= 2:
                both.set()
        both.wait(0.4)
        return real_hex(n)
    monkeypatch.setattr(px.secrets, "token_hex", slow_hex)
    got = {}

    def ask(name):
        got[name] = px.route_token()
    ts = [threading.Thread(target=ask, args=(n,)) for n in "AB"]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    assert len(got) == 2
    assert got["A"] == got["B"], "并发首次生成：两个会话拿到了不同的入口令牌"
    assert json.loads(entry.state.read_text(encoding="utf-8"))["route_token"] == got["A"]


def test_two_preferences_written_at_once_both_survive(tmp_path, monkeypatch):
    """收尾审计（2026-12-06）：压缩模式 / CCR / 自启偏好同住 bili_mode.json，读-改-写
    原先不持锁——启动代理时写自启偏好，与压缩模式那边写 mode 并发，后写的把先写的键抹掉
    （与状态文件是同一个毛病，见 test_a_write_that_races_with_another_one_keeps_both_keys）。"""
    path = tmp_path / "bili_mode.json"
    monkeypatch.setattr(px, "BILI_MODE_PATH", str(path))
    real_load = json.load
    ready, release = threading.Event(), threading.Event()
    box = {}
    px._write_mode_file({"seed": 0})

    def slow_load(f):
        d = real_load(f)
        if threading.get_ident() == box.get("tid"):     # 只拖住 A 这一线程的读
            box["tid"] = None
            ready.set()
            assert release.wait(5)
        return d
    monkeypatch.setattr(px.json, "load", slow_load)

    def a():
        box["tid"] = threading.get_ident()
        px._write_mode_file({"mode": "on"})
    ta = threading.Thread(target=a)
    ta.start()
    assert ready.wait(5)
    tb = threading.Thread(target=lambda: px._write_mode_file({"ccr": True}))
    tb.start()
    tb.join(0.3)                         # 不断言 B 被挡住（时间依赖）：锁有没有生效由文件状态证明
    release.set()
    ta.join(5)
    tb.join(5)
    assert json.loads(path.read_text(encoding="utf-8")) == {"seed": 0, "mode": "on", "ccr": True}


_OWN = ["http://127.0.0.1:37349", "http://127.0.0.1:37349/r/ab12cd34ef",
        "http://127.0.0.1:18788/bili/http://127.0.0.1:37349/r/ab12cd34ef",
        "http://127.0.0.1:8787", "http://localhost:37349/r/x",
        "http://localhost:18788/bili/x", "http://localhost:8787"]
_NOT_OWN = ["", None, "http://127.0.0.1", "https://localhost:18788/x", "http://localhost:373490",
            "http://127.0.0.1:373490", "http://example.com:37349", "http://127.0.0.1:8080",
            "http://localhost.example.com:37349", "http://127.0.0.1:99999", "不是地址"]


@pytest.mark.parametrize("url", _OWN)
def test_own_proxy_addresses_in_either_local_spelling_are_recognised(url):
    """收尾审计（2026-12-06）：判「是不是自家代理入口」原先按前缀匹配，只认 127.0.0.1 的写法
    ——用户手写 localhost 的 bili 地址会被当成直连真源记住，停代理后恢复到一个死入口。"""
    assert px._is_own_proxy_url(url)


@pytest.mark.parametrize("url", _NOT_OWN)
def test_other_addresses_are_not_mistaken_for_our_own_proxy(url):
    assert not px._is_own_proxy_url(url)


def test_the_session_side_recognises_the_same_addresses_as_the_proxy():
    """「是不是自家代理入口」有两份判据（proxy 管恢复与回滚，launch_cfg 管方案快照里的
    端点）——口径必须一致：同一个地址这边认、那边不认，方案就会被指到死入口上。"""
    from src.harness import launch_cfg as lc
    for u in _OWN + _NOT_OWN:
        assert lc._is_own_proxy(u) == px._is_own_proxy_url(u), u
