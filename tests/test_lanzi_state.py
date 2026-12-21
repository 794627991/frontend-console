# -*- coding: utf-8 -*-
"""Lanzi 上游判定钉测（a675）。

为什么钉这一块：`is_lanz_upstream()` 是「Lanzi 专栏是否生效」的唯一判据，
判断错只有两种后果——(a) 非 lanzi 网关误显额度（数据无意义、可能误导），
(b) lanzi 网关不显额度（功能直接消失）。它在 a672 之前有过一个真实漏洞：

    原实现只看 `ctl.running` 就无条件信 `server.upstream_host`。
    而 `/api/claude/api_config` 改 base_url 时**不重指上游**，
    于是「代理在跑 → 用户把 base_url 改成智谱」会被判成 lanz_active=true：
    流量实际已绕过本机代理直连智谱，界面却还挂在 lanz 额度上。

用户定调（需求 5/6）：**认上游，不认 base_url**——代理会改 base_url，
但请求真正打到的上游不会变。当前实现在此基础上多一步前置校验：
先确认 base_url 是否仍指向自家代理入口，是才信桥上的 upstream_host，
否则以 base_url 本身的上游为准。

本文件把那五种情形钉死，任何人动 state.py 都会有红灯兜底。

末尾另钉网页模型桥接的入口令牌（lanzi/api.load_web_bridge_token）：有用例写盘，
文件顶部以 autouse 引用隔离闸门，令牌文件只落 tmp_path。
"""
import json
import os
import sys
import types
from unittest import mock
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.lanzi import state as st   # noqa: E402


@pytest.fixture(autouse=True)
def _isolated(isolation_gate):
    """写盘前先过隔离闸门（由被测进程自己报告临时目录与状态目录）。"""

LANZ_URL = "http://lanz.hikvision.com/v3/anthropic/model"
PROXY_PREFIXES = ("http://127.0.0.1:37349", "http://127.0.0.1:18788")


def _fake_proxy(base_url, running, upstream_host, upstream_port=0, direct_url=None):
    """造一个 src.net.proxy 替身，只暴露判定所需的四个接口。

    口径与真实实现对齐：
      · _is_own_proxy_url：base_url 是否指向自家 37349/18788 入口
      · _ctl.running / _ctl.server.upstream_host / upstream_port：代理运行态与桥上真值
      · _upstream_of(url)：从 url 解析上游 host（lanz 含子串即 lanz）
      · _direct_url()：代理真正要转发的直连地址
    """
    m = mock.MagicMock()
    m._bmgr.read_current_url.return_value = base_url
    m._is_own_proxy_url.side_effect = (
        lambda u: bool(u) and str(u).startswith(PROXY_PREFIXES))
    m._ctl.running = running
    m._ctl.server = (types.SimpleNamespace(upstream_host=upstream_host,
                                           upstream_port=upstream_port)
                     if running else None)
    m._direct_url.return_value = direct_url or LANZ_URL

    def _up_of(u):
        # 照真实 _upstream_of 的口径：按 url 本身解析 host / 端口 / scheme，不兜底成
        # 别的 host——兜底会让「别的本机端口不算」这类断言验的是 host 而不是端口
        sp = urlsplit(str(u))
        return ((sp.hostname or "").lower(),
                sp.port or (443 if sp.scheme == "https" else 80), sp.scheme)

    m._upstream_of.side_effect = _up_of
    return m


def _judge(base_url, running, upstream_host, **kw):
    """在替身 proxy 下求值 is_lanz_upstream()。

    替身换的是**能力表里的那一项**：state.py 取 proxy 走能力表（积木 2.0：
    `_cap.lookup("net", "proxy")`；pytest 进程里由 conftest 的 real_capabilities
    夹具登记真实模块），查表拿到的是登记时的那个模块对象——所以往 sys.modules
    里塞替身已经不灵了（2026-12-02 全盘模块化到积木 2.0 之前 state.py 是函数内
    `from src.net import proxy as _px`，那时才需要同时换 sys.modules 与 src.net
    包的属性）。mock.patch.dict 退出时原样恢复这一项。
    """
    from src.core import capability as _cap

    fake = _fake_proxy(base_url, running, upstream_host, **kw)
    with mock.patch.dict(_cap._IMPL, {"net/proxy": fake}):
        return st.is_lanz_upstream()


# ---- 五种情形（提交信息里宣称验证过的，这里钉成回归）------------------

def test_direct_lanz_without_proxy():
    """(a) 直连 lanz、代理没跑：读直连 url 的上游 → True。"""
    assert _judge(LANZ_URL, False, "") is True


def test_proxy_running_upstream_lanz():
    """(b) 代理在跑且 base_url 指向自家代理入口：读桥上 upstream_host → True。

    这是最常见的正常形态：代理改 base_url 成 127.0.0.1:37349，但上游还是 lanz。
    """
    assert _judge("http://127.0.0.1:37349/v3/anthropic/model",
                  True, "lanz.hikvision.com") is True


def test_proxy_running_upstream_other_gateway():
    """(c) 代理在跑但上游换成智谱：桥上 upstream_host 是 zhipu → False。"""
    assert _judge("http://127.0.0.1:37349/v3/anthropic/model",
                  True, "open.bigmodel.cn") is False


def test_proxy_running_but_baseurl_points_elsewhere():
    """(d) 回归钉测：代理在跑、桥上 upstream 仍是 lanz，但用户把 base_url
    改成了智谱（api_config 不重指上游）。

    此时流量已绕过本机代理直连智谱——**不能**再信桥上的 lanz，
    必须以 base_url 本身为准 → False。

    这是 a672 修掉的那个漏洞：原实现只看 ctl.running 就信 upstream_host。
    """
    assert _judge("https://open.bigmodel.cn/api/anthropic",
                  True, "lanz.hikvision.com") is False


def test_bili_entry_upstream_lanz():
    """(e) 压缩链 bili 入口（18788）+ 内嵌 37349 + 上游 lanz → True。"""
    assert _judge(
        "http://127.0.0.1:18788/bili/http://127.0.0.1:37349/v3/x",
        True, "lanz.hikvision.com") is True


# ---- 边界与防御 -------------------------------------------------------

def test_baseurl_points_to_third_party_without_proxy():
    """代理没跑、base_url 是第三方网关：以 base_url 为准 → False。"""
    assert _judge("https://open.bigmodel.cn/api/anthropic",
                  False, "") is False


def test_unknown_baseurl_falls_back_to_direct_url():
    """base_url 读不到（空串）→ 退回直连推导，与代理自身取值口径一致。"""
    assert _judge("", False, "") is True


def test_lanz_host_matching_is_substring():
    """host 判定用子串包含（与既有实现一致，勿擅自收紧成精确匹配——
    内网可能出现带端口/前缀的变体）。"""
    assert st.is_lanz_host("lanz.hikvision.com") is True
    assert st.is_lanz_host("LANZ.hikvision.com") is True    # 大小写不敏感
    assert st.is_lanz_host("open.bigmodel.cn") is False
    assert st.is_lanz_host("") is False
    assert st.is_lanz_host(None) is False


def test_host_of_url_never_raises():
    """畸形 url 不能把判定打挂（status 路由 3s 一轮，抛错等于面板冻结）。"""
    for bad in ("", "not a url", "://", "http://", None):
        assert isinstance(st.host_of_url(bad), str)


class _Exploding:
    """「有模块、但属性访问抛错」的替身。"""

    def __getattr__(self, name):
        raise OSError("boom:" + name)


def test_unavailable_proxy_module_yields_false(monkeypatch):
    """proxy 模块不可用（不在能力表里 / 属性访问抛错）时判 False。

    宁可额度区显示「不可用」，也不能把 status 路由炸掉——它 3s 一轮，
    抛错等于面板冻结。state.py 里所有 proxy 访问都有 except 兜底，
    这里钉住兜底后的保守取值。

    「不可用」现在是能力表里没有这一项（net 域目录不存在、或它的插件挂载失败
    ——积木 2.0 的验收场景），不再是 src.net 包上少了属性。
    """
    from src.core import capability as _cap

    monkeypatch.delitem(_cap._IMPL, "net/proxy")        # 查表得 None → 无从判断
    assert st.is_lanz_upstream() is False
    monkeypatch.setitem(_cap._IMPL, "net/proxy", _Exploding())
    assert st.is_lanz_upstream() is False               # 每一处属性访问都抛 → 兜底


# ---- lanz-v3 网页模型桥接算 lanzi 上游（用户拍板「lanzi-web 也要归到 lanzi」）----

WEB_URL = "http://127.0.0.1:17891"
WEB_PREFIX = "http://127.0.0.1:17891/v1"


def test_lanz_web_direct_is_lanz_upstream():
    """直连网页模型桥接（lanzi-web 方案的 base_url 就是它）：算 lanzi 上游 →
    额度与模型负载照常下发，不能因为 host 不是 lanz.hikvision.com 就整块消失。"""
    assert _judge(WEB_URL, False, "") is True
    assert _judge(WEB_PREFIX, False, "") is True


def test_lanz_web_via_own_proxy_is_lanz_upstream():
    """代理在跑、base_url 指向自家代理入口、桥上上游是 127.0.0.1:17891 → True。"""
    assert _judge("http://127.0.0.1:37349", True, "127.0.0.1",
                  upstream_port=17891) is True


def test_lanz_web_localhost_alias_is_lanz_upstream():
    """localhost 与 127.0.0.1 同一个桥接端口，同样算。"""
    assert st.is_lanz_web_host("localhost", 17891) is True
    assert st.is_lanz_web_host("127.0.0.1", 17891) is True


def test_lanz_web_wrong_port_is_not_lanz():
    """只认桥接那个端口：同一个 hosts 的别的端口（如 18788 / 8787 旧压缩层、
    用户自己起的服务）不算 lanzi 上游，免额度区误显。"""
    assert st.is_lanz_web_host("127.0.0.1", 17892) is False
    assert st.is_lanz_web_host("127.0.0.1", 1789) is False
    assert _judge("http://127.0.0.1:18788/v1", False, "",
                  direct_url="http://127.0.0.1:18788/v1") is False
    assert _judge("http://127.0.0.1:37349", True, "127.0.0.1",
                  upstream_port=18788) is False


def test_lanz_web_other_host_is_not_lanz():
    """别的 host 配了 17891 端口也不算（只认本机桥接入口）。"""
    assert st.is_lanz_web_host("10.0.0.5", 17891) is False
    assert st.is_lanz_web_host("open.bigmodel.cn", 17891) is False
    assert st.is_lanz_web_host("", 17891) is False
    assert st.is_lanz_web_host("127.0.0.1", 0) is False
    assert st.is_lanz_web_host("127.0.0.1", None) is False


def test_current_upstream_reports_port():
    """current_upstream() 把端口一起带回（桥接判定要端口，光 host 区分不了
    127.0.0.1 的自家代理与桥接）。"""
    from src.core import capability as _cap

    fake = _fake_proxy(WEB_URL, False, "")
    with mock.patch.dict(_cap._IMPL, {"net/proxy": fake}):
        assert st.current_upstream() == ("127.0.0.1", 17891)
    fake = _fake_proxy("http://127.0.0.1:37349", True, "127.0.0.1",
                       upstream_port=17891)
    with mock.patch.dict(_cap._IMPL, {"net/proxy": fake}):
        assert st.current_upstream() == ("127.0.0.1", 17891)


# ---- status 里的负载：lanz-web 方案不提供（用户定调「确实没有对应数据」）----

def _status_rig(monkeypatch, loads):
    """把 status_payload 的依赖都换成不碰盘、不联网的替身；返回「取没取负载」的记录。"""
    from src.lanzi import api
    monkeypatch.setattr(api.state, "snapshot", lambda: {
        "kind": "idle", "payload": None, "login": None, "ov": None, "rank": None, "ts": 0})
    monkeypatch.setattr(api, "get_credentials", lambda: {"username": "u", "password": "p"})
    monkeypatch.setattr(api, "_quota", None)
    monkeypatch.setattr(api, "web_bridge_status", lambda: {})
    monkeypatch.setattr(api, "_bridge_cookie", lambda: "")
    asked = []
    monkeypatch.setattr(api, "get_model_loads", lambda: asked.append(1) or (loads, ""))
    monkeypatch.setattr(api.state, "get_loads", lambda: (loads, "", 123))
    return api, asked


def test_status_payload_gives_no_loads_for_the_web_bridge_upstream(monkeypatch):
    """lanz-web 方案：仍算 lanzi 上游（额度有效），但不取平台模型列表的负载——它与
    网页模型对不上；悬浮卡据 model_loads_supported=false 判「不支持」。"""
    from src.core import capability as _cap
    api, asked = _status_rig(monkeypatch, [{"name": "m"}])
    for fake in (_fake_proxy(WEB_URL, False, ""),
                 _fake_proxy("http://127.0.0.1:37349", True, "127.0.0.1", upstream_port=17891)):
        with mock.patch.dict(_cap._IMPL, {"net/proxy": fake}):
            d = api.status_payload()
        assert (d["upstream_kind"], d["upstream_host"]) == ("web_bridge", "127.0.0.1"), d
        assert d["lanz_active"] is True and d["has_credentials"] is True
        assert d["model_loads_supported"] is False and "model_loads" not in d
    assert asked == [], "不许去取平台模型列表"


def test_status_payload_keeps_the_loads_for_the_gateway_upstream(monkeypatch):
    from src.core import capability as _cap
    api, asked = _status_rig(monkeypatch, [{"name": "m"}])
    with mock.patch.dict(_cap._IMPL, {"net/proxy": _fake_proxy(LANZ_URL, False, "")}):
        d = api.status_payload()
    assert (d["upstream_kind"], d["model_loads_supported"]) == ("gateway", True)
    assert d["model_loads"] == [{"name": "m"}] and d["model_loads_ts"] == 123
    assert asked == [1]


# ---- 网页模型桥接的入口令牌 ----

_LATE_TOKEN = "f" * 48          # 另一个进程后写进去的令牌（与 token_hex(24) 同形）


def _token_rig(monkeypatch, tmp_path, after_replace=None, replace_error=None):
    """令牌文件指进 tmp_path；原子替换换成「先走真的、之后 after_replace(dst)」（模拟
    替换落盘之后文件又被别的进程盖掉），或直接抛 replace_error（落不了盘）。
    返回 (api, 令牌文件路径)。"""
    from src import app_state as app_st
    from src.lanzi import api, gateway
    real_replace = app_st.replace_retry
    path = tmp_path / "data" / gateway.WEB_TOKEN_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(api, "_bridge_token_file", lambda: str(path))

    def replace(src, dst, *_a, **_kw):
        if replace_error is not None:
            raise replace_error
        real_replace(src, dst)
        if after_replace is not None:
            after_replace(dst)

    monkeypatch.setattr(app_st, "replace_retry", replace)
    return api, path


def test_bridge_token_is_read_back_from_disk_after_writing(monkeypatch, tmp_path):
    """双实例几乎同时首启、令牌文件还不存在：两个进程各生成一份写盘，后写的盖掉
    先写的。写完以磁盘为准回读——先启动的进程若一直拿着已被盖掉的旧令牌，而向导
    写进方案的是新令牌，它的请求会全部 401，重启后才收敛。"""
    from src.lanzi import gateway
    seen = {}

    def overwritten_later(dst):
        with open(dst, encoding="utf-8") as f:
            seen["mine"] = json.load(f)[gateway.WEB_TOKEN_KEY]
        with open(dst, "w", encoding="utf-8") as f:
            json.dump({gateway.WEB_TOKEN_KEY: _LATE_TOKEN}, f)

    api, _path = _token_rig(monkeypatch, tmp_path, after_replace=overwritten_later)
    assert api.load_web_bridge_token() == _LATE_TOKEN, "必须回读磁盘上后写的那一份"
    assert seen["mine"] != _LATE_TOKEN          # 手段自检：本进程生成的那份确实不同
    # 没有竞争：生成、落盘，返回的就是磁盘上那一份；再调一次读盘得同一个
    api, path = _token_rig(monkeypatch, tmp_path)
    tok = api.load_web_bridge_token()
    assert len(tok) == 48 and tok.isalnum()
    assert json.loads(path.read_text(encoding="utf-8")) == {gateway.WEB_TOKEN_KEY: tok}
    assert api.load_web_bridge_token() == tok
    # 盘上那份不成形（太短、不是 JSON、空文件）：不认，重新生成一份盖掉
    for junk in (json.dumps({gateway.WEB_TOKEN_KEY: "short"}), "{not json", ""):
        path.write_text(junk, encoding="utf-8")
        fresh = api.load_web_bridge_token()
        assert len(fresh) == 48 and fresh.isalnum(), junk
        assert api.load_web_bridge_token() == fresh


def test_a_bridge_token_that_cannot_be_saved_still_works_for_this_process(monkeypatch, tmp_path):
    """令牌落不了盘（数据目录只读、替换失败）：本次进程内照常有效，桥接不因它起不来；
    临时文件要清掉，不在数据目录里留一堆 .tmp。"""
    api, path = _token_rig(monkeypatch, tmp_path, replace_error=PermissionError("denied"))
    tok = api.load_web_bridge_token()
    assert len(tok) == 48 and tok.isalnum()
    assert [p.name for p in path.parent.iterdir()] == [], "临时文件不许残留"
