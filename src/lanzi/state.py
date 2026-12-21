# -*- coding: utf-8 -*-
"""Lanzi 专栏共享状态。

额度 worker / 凭据缓存 / 负载缓存 / 登录标记这些槽集中到这里，
与代理转发分开：

    _ST["state"]     worker 最近一次 emit {"kind","payload","ts"}
    _ST["login"]     登录态独立槽（data 事件不覆盖登录态——合槽后前端永远
                     显示「登录中」，这是用户实锤过的 bug）
    _ST["ov"]        dashboard.overview 缓存（托盘/悬浮卡用）
    _ST["rank"]      模型用量排名
    _ST["loads"]     模型实时负载（20s TTL，额度 600s 一刷太慢）

上游判定（用户定调）：认**上游**（host；本机桥接入口还要看端口），不认 base_url。
代理会改 base_url，但请求真正打到的上游不会变。见 is_lanz_upstream()。
"""
import json
import os
import threading
import time
from urllib.parse import urlsplit

from src.app_state import DATA_DIR
from src import app_state as _st
from src.core import capability as _cap

LANZ_HOST_MARK = "lanz.hikvision.com"
CRED_PATH = os.path.join(DATA_DIR, "lanz_credentials.json")
MARKS_PATH = os.path.join(DATA_DIR, "lanz_login_marks.json")


def _rebind_data_dir(target):
    """数据目录迁移后，把按值固化的凭据 / 登录标记路径改指新目录。

    经 app_state.register_data_dir_rebind 登记（导入期、定义之后立刻登记）；迁移实现
    （res/data_routes）只调登记过的回调，不再逐个 import 本域——对外发行版没有
    lanzi 目录，就没有这条登记。"""
    global CRED_PATH, MARKS_PATH
    CRED_PATH = os.path.join(target, "lanz_credentials.json")
    MARKS_PATH = os.path.join(target, "lanz_login_marks.json")


_st.register_data_dir_rebind(_rebind_data_dir)

_loads_lock = threading.Lock()
_quota_lock = threading.Lock()

_ST = {
    "state": {},        # {"kind","payload","ts"}
    "login": None,      # {"state":"online|logging|error|locked|fetch_err","user","msg"}
    "ov": {},           # dashboard.overview
    "rank": [],         # dashboard.modelRank
    "ts": None,         # 上次 data 时间戳（秒）
    "loads": [],        # 模型负载
    "loads_ts": 0.0,
    "loads_err": "",
}

_cred_cache = None
_cred_cached = False


# ---- 凭据缓存（status 1s 轮询，不能每次读盘）--------------------------
def get_credentials():
    global _cred_cache, _cred_cached
    if not _cred_cached:
        try:
            from src.lanzi.quota import load_credentials
            _cred_cache = load_credentials(CRED_PATH)
        except Exception:
            _cred_cache = None   # 文件损坏/编码异常不拖死轮询
        _cred_cached = True
    return _cred_cache


def set_credentials_cache(cred):
    """save/clear 后直接写新值，并让模型负载失效（换号后负载/权限都不同）。"""
    global _cred_cache, _cred_cached
    _cred_cache = cred
    _cred_cached = True
    clear_loads("")


# ---- 模型负载缓存 ----------------------------------------------------
def set_loads(loads):
    global _ST
    with _loads_lock:
        _ST["loads"] = loads
        _ST["loads_ts"] = time.time()
        _ST["loads_err"] = ""


def set_loads_err(msg):
    with _loads_lock:
        _ST["loads_err"] = msg


def clear_loads(msg):
    with _loads_lock:
        _ST["loads"] = []
        _ST["loads_ts"] = 0.0
        _ST["loads_err"] = msg


def get_loads():
    with _loads_lock:
        return list(_ST["loads"]), _ST["loads_err"], _ST["loads_ts"]


def snapshot():
    """一次性取全部额度状态（避免多次加锁与竞态）。"""
    with _quota_lock:
        return {
            "kind": _ST["state"].get("kind"),
            "payload": _ST["state"].get("payload"),
            "login": dict(_ST["login"]) if _ST["login"] else None,
            "ov": dict(_ST["ov"]),
            "rank": list(_ST["rank"]),
            "ts": _ST["ts"],
        }


def lock():
    return _quota_lock


def store():
    return _ST


# ---- 跨进程重登标记 --------------------------------------------------
_marks_lock = threading.Lock()


def load_marks():
    """读跨进程重登标记：([stamps], trip_ts)。任何异常→空标记（不拦登录）。"""
    try:
        with open(MARKS_PATH, encoding="utf-8") as f:
            j = json.load(f)
        stamps = [t for t in j.get("stamps", []) if isinstance(t, (int, float))]
        return stamps, float(j.get("trip_ts") or 0.0)
    except Exception:
        return [], 0.0


def save_marks(stamps, trip_ts=0.0):
    from src.lanzi.quota import _notify_mirror, _replace_retry
    tmp = None
    try:
        d = os.path.dirname(MARKS_PATH)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        # 原子写（裸 "w" 直写期间镜像线程会读到半截 JSON）
        tmp = "%s.%d.%d.tmp" % (MARKS_PATH, os.getpid(), threading.get_ident())
        with _marks_lock, open(tmp, "w", encoding="utf-8") as f:
            json.dump({"stamps": list(stamps[-4:]), "trip_ts": trip_ts}, f)
        _replace_retry(tmp, MARKS_PATH)
        tmp = None
        _notify_mirror(os.path.basename(MARKS_PATH))
    except Exception:
        if tmp:
            try:
                os.remove(tmp)
            except Exception:
                pass


# ---- 上游判定（认 host，不认 base_url）-------------------------------
def host_of_url(url):
    """从 url 解析 host（失败返回空串）。"""
    try:
        return (urlsplit(url).hostname or "").lower()
    except Exception:
        return ""


def is_lanz_host(host):
    return LANZ_HOST_MARK in (host or "").lower()


def is_lanz_web_host(host, port):
    """是否 lanz-v3 网页模型桥接的本机入口（gateway.WEB_BASE_URL 的 host + port）。

    桥接把网页版 lanz-v3 的模型翻成 Anthropic Messages 兼容端点、复用同一个额度
    worker 会话，算 lanzi 上游。只认桥接那一个端口，别的本机端口（如自家重试代理
    37349）不算。localhost 也认：方案的地址可能写 localhost；桥接只监听 127.0.0.1，
    本机 localhost 先解析到 IPv6 时其实连不通——那种情况连接阶段就会报错。
    """
    try:
        from src.lanzi import gateway
        sp = urlsplit(gateway.WEB_BASE_URL)
        web_host = (sp.hostname or "").lower()
        web_port = sp.port
    except Exception:
        return False
    if not web_host or not web_port or not port:
        return False
    h = (host or "").lower()
    try:
        return h in (web_host, "localhost") and int(port) == int(web_port)
    except (TypeError, ValueError):
        return False


def current_upstream():
    """当前**真正被请求打到**的上游 (host, port)；拿不到给 ("", 0)。

    判定分两支，关键是先确认流量确实还走自家代理：

      1. 代理在跑 **且** 当前 base_url 仍指向自家代理入口 → 用 server 上
         烘死的 upstream_host / upstream_port（运行时真值；代理会改 base_url，
         但上游不变）
      2. 其余情况 → 从 base_url 本身推导（用户在设置页把 base_url 改成
         第三方网关时，流量已绕过本机代理，桥上的 upstream_host 是过期值）

    只看 ctl.running 就无条件信 server.upstream_host 是错的：改 base_url
    时并不重指上游，「代理在跑 → 用户把 base_url 改成别家」会误判为
    lanz_active=true。
    """
    _px = _cap.lookup("net", "proxy")     # 代理域不在：无从判断，按「没走自家代理」处理
    if _px is None:
        return "", 0
    try:
        cur = _px._bmgr.read_current_url()
    except Exception:
        cur = ""
    own_proxy = False
    try:
        own_proxy = _px._is_own_proxy_url(cur)
    except Exception:
        pass
    if own_proxy:
        # 流量走自家代理入口：代理在跑读桥上真值，没跑读它将要转发的直连目标
        try:
            ctl = _px._ctl
            if ctl.running and ctl.server is not None:
                srv = ctl.server
                return (srv.upstream_host or "").lower(), getattr(srv, "upstream_port", None) or 0
        except Exception:
            pass
        try:
            h, p, _s = _px._upstream_of(_px._direct_url())
            return h or "", p or 0
        except Exception:
            return "", 0
    # base_url 已不指向自家代理（用户改成第三方网关）：流量绕过本机代理，
    # 以 base_url 本身的上游为准
    h = host_of_url(cur)
    if h:
        try:
            sp = urlsplit(cur)
            p = sp.port or (443 if sp.scheme == "https" else 80)
        except ValueError:
            p = 0
        return h, p
    try:
        h, p, _s = _px._upstream_of(_px._direct_url())
        return h or "", p or 0
    except Exception:
        return "", 0


def is_lanz_upstream():
    """「当前是否在用 lanzi API」的唯一判据。

    用户定调：不是认 API 名，而是认上游——代理会改 base_url，上游不会。
    lanz-v3 网页模型桥接（lanzi-web 方案）的本机入口也算同一家：它复用同一个
    额度 worker 会话，额度照样有效（用户拍板「lanzi-web 也要归到 lanzi」）。
    面板上的模型负载取自平台 API 的模型列表，与网页模型是否同名没有核实过。
    """
    h, p = current_upstream()
    return is_lanz_host(h) or is_lanz_web_host(h, p)
