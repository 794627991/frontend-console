# -*- coding: utf-8 -*-
"""Lanzi 对外门面。

proxy.py / server.py / tray.py 只从这里取东西，不直接碰内部模块。这样
内部怎么拆都不影响外部调用方。

职责：
  - emit 回调（worker → state 槽）
  - worker 单例懒建
  - status 组装（额度概览/三模型明细/排名/负载 + 登录态）
  - 操作：登录/登出/刷新/强制重登/自动刷新/自动重登
  - 模型负载查询（只读缓存，绝不自己登录）
"""
import json
import logging
import os
import secrets
import threading
import time

from src.lanzi import config, state
from src.lanzi import quota

log = logging.getLogger("claude_proxy")

HAS_LANZ = True
try:
    from src.lanzi.quota import (LanzError, LanzAuthError, LanzSessionExpired,
                                 LanzNetworkError, LanzClient)
except Exception:   # pragma: no cover - 缺 pycryptodome 的环境
    HAS_LANZ = False

# worker 单例（按进程）
_quota = None
_quota_lock = threading.Lock()


# ---- emit：worker 事件 → 共享状态槽 --------------------------------
def _emit(kind, payload):
    """登录状态与最新事件分槽存（用户实锤过合槽 bug：data 事件覆盖
    login_ok 后前端永远显示「登录中」）——login 独立记登录态，只被
    login_ok/login_err/fetch_err/断开 翻转；state 只给 msg 类提示。"""
    st = state.store()
    with state.lock():
        st["state"]["kind"] = kind
        st["state"]["payload"] = payload
        st["state"]["ts"] = time.time()
        login = st["login"]
        if kind == "login_start":
            st["login"] = {"state": "logging",
                           "user": login and login.get("user")}
        elif kind == "login_ok":
            st["login"] = {"state": "online", "user": payload}
        elif kind == "login_err":
            st["login"] = {"state": "error", "user": None,
                           "msg": str(payload or "登录失败")}
        elif kind == "login_locked":
            # SSO 锁定 → 已停登（不再自动重试，避免续期锁定）
            st["login"] = {"state": "locked", "user": None,
                           "msg": str(payload or "账号已被 SSO 锁定，已停止自动登录"),
                           "auto_paused": True}
        elif kind == "fetch_err":
            # 查询失败可能意味着会话失效——「在线」是误导
            st["login"] = {"state": "fetch_err",
                           "user": login.get("user") if login else None,
                           "msg": str(payload or "查询失败")}
        elif kind == "data" and isinstance(payload, dict):
            dash = payload.get("dashboard") or {}
            ov = dash.get("overview") or {}
            if ov:
                st["ov"] = ov
            rank = dash.get("modelRank") or []
            if rank:
                st["rank"] = rank
            st["ts"] = payload.get("ts")
            # data 到了说明登录成功：兜底恢复（防 login_ok 事件被面板未
            # 打开时错过导致卡「登录中」）
            if not login or login.get("state") != "online":
                user = None
                try:
                    cred = get_credentials()
                    user = (cred or {}).get("username")
                except Exception:
                    pass
                st["login"] = {"state": "online", "user": user}


# ---- worker 单例 ----------------------------------------------------
def ensure_worker():
    """有凭据才建 worker（懒建，daemon 线程自动开跑）。"""
    global _quota
    if not HAS_LANZ or _quota is not None:
        return _quota
    with _quota_lock:
        if _quota is not None:
            return _quota
        from src.lanzi.worker import LanzQuotaWorker
        w = LanzQuotaWorker(_emit)
        cred = get_credentials()
        if cred:
            w.submit_credentials(cred["username"], cred["password"])
        _quota = w
    if os.environ.get("FC_APP_BOOT") == "1":
        ensure_web_bridge()
    return _quota


def worker():
    return _quota


# ---- 凭据 -----------------------------------------------------------
def get_credentials():
    return state.get_credentials()


def save_credentials(user, pwd):
    """写盘并唤醒 worker。返回 (ok, msg)。"""
    w = ensure_worker()
    if not HAS_LANZ or w is None:
        return False, "额度模块不可用（缺 pycryptodome）"
    try:
        quota.save_credentials(state.CRED_PATH, user, pwd)
    except Exception as e:
        log.exception("凭据写入失败")
        return False, ("凭据写入失败：%s（数据目录不可写？检查工具所在目录"
                       "权限，或把 exe 拷到普通目录运行）" % e)
    state.set_credentials_cache({"username": user, "password": pwd})
    w.submit_credentials(user, pwd)
    return True, ""


def clear_credentials():
    """登出：清本地凭据 + 停额度刷新，机器人不受影响。"""
    st = state.store()
    w = ensure_worker()
    quota.delete_credentials(state.CRED_PATH)
    state.set_credentials_cache(None)
    if w is not None:
        w.clear_credentials()
    with state.lock():
        st["login"] = None
        st["ov"] = {}
        st["rank"] = []
        st["ts"] = None
    manual = False
    try:
        from src.lanzi import bot
        manual = bot.is_manual_mode()
        bot.clear_account()
    except Exception:
        pass
    return manual


def refresh_now():
    w = ensure_worker()
    if w is None or not w.refresh_now():
        return False, "未配置凭据"
    return True, "已触发刷新"


def force_relogin():
    w = ensure_worker()
    if w is None or not w.force_relogin():
        return False, "未配置凭据"
    return True, "已触发强制重登（丢弃旧会话，重新登录）"


def set_auto(on):
    w = ensure_worker()
    if w is None:
        return False, "额度模块不可用（缺 pycryptodome）"
    w.set_auto(bool(on))
    return True, ("自动刷新已开启（10min）" if on else "自动刷新已关闭")


def set_auto_relogin(on):
    w = ensure_worker()
    if w is None:
        return False, "额度模块不可用（缺 pycryptodome）"
    w.set_auto_relogin(bool(on))
    return True, ("自动重登已开启（登录失败时按退避重试）" if on
                  else "自动重登已关闭（登录失败后等你手动强制重登）")


def shutdown():
    global _quota
    w = _quota
    _quota = None
    try:
        stop_web_bridge()
    except Exception:
        pass
    if w is not None:
        try:
            w.stop()
        except Exception:
            pass


# ---- lanz-v3 网页模型桥接 ----------------------------------------------
# 本机 loopback 上的 Anthropic Messages 兼容端点（webbridge.WebBridge），方案经它
# 用 lanz-v3 网页里的外网模型。会话复用额度 worker 的那一个 LanzClient——同一
# SSO 账号绝不另开会话（会互踢）。桥接和 worker 的生死绑在一起：worker 没起
# （没凭据）、或登录态掉了，隧道照样在，请求进来按 401 如实提示先登录。
# 入口令牌持久化在数据目录 lanz_web_bridge.json（字段 bridge_token）：方案快照的
# AUTH_TOKEN 写的就是它（向导建方案时读走），桥接重启后不变、会话不用跟着换。
_web_bridge = None
_web_bridge_lock = threading.Lock()


def _bridge_cookie():
    w = _quota
    if w is None:
        return ""
    try:
        return w.cookie_header() or ""
    except Exception:
        return ""


def _bridge_token_file():
    from src import app_state as _st
    from src.lanzi import gateway
    return os.path.join(_st.DATA_DIR, gateway.WEB_TOKEN_FILE)


def load_web_bridge_token():
    """桥接入口令牌（读盘，没有就生成一份写回）；读不出来用进程内随机的一份。"""
    from src.lanzi import gateway
    p = _bridge_token_file()
    tok = ""
    try:
        with open(p, encoding="utf-8") as f:
            tok = str((json.load(f) or {}).get(gateway.WEB_TOKEN_KEY) or "")
    except (ValueError, OSError):
        tok = ""
    if gateway.web_token_ok(tok):
        return tok
    tok = secrets.token_hex(24)
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())
    try:
        import src.app_state as _st
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({gateway.WEB_TOKEN_KEY: tok}, f)
        _st.replace_retry(tmp, p)
    except Exception as e:
        log.warning("桥接令牌没能写入 %s（本次进程内有效）: %s", p, e)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return tok
    # 双实例几乎同时首启时后写的会盖掉先写的：以磁盘为准回读——先启动的进程若
    # 一直拿着已被盖掉的旧令牌，向导写进方案的却是新令牌，它的请求会全部 401
    try:
        with open(p, encoding="utf-8") as f:
            disk = str((json.load(f) or {}).get(gateway.WEB_TOKEN_KEY) or "")
    except (ValueError, OSError):
        disk = ""
    return disk if gateway.web_token_ok(disk) else tok


# 桥接起不来（端口被占等）之后隔多久再试：额度面板的每次操作都会走到这里，
# 不设间隔就是每次都重建一遍实例、重复告警一遍
WEB_BRIDGE_RETRY_SECS = 60
_web_bridge_retry_at = 0.0


def _web_bridge_audit_path():
    """桥接决策日志的位置：数据目录下的 logs/。取不到数据目录就不落——日志不许
    挡桥接。"""
    try:
        import src.app_state as _st
        return os.path.join(_st.DATA_DIR, "logs", "web_bridge_audit.log")
    except Exception:
        return None


def ensure_web_bridge():
    """起网页模型桥接（幂等，失败只记日志返回 None 不抛）：
    真应用启动（FC_APP_BOOT=1）由 boot 钩子与 ensure_worker 两路触发；
    测试/临时实例不会走到这里。"""
    global _web_bridge, _web_bridge_retry_at
    from src.lanzi import webbridge
    with _web_bridge_lock:
        if _web_bridge is not None and _web_bridge.running:
            return _web_bridge
        if time.time() < _web_bridge_retry_at:
            return _web_bridge
        b = webbridge.WebBridge(_bridge_cookie, token=load_web_bridge_token(),
                                audit_path=_web_bridge_audit_path())
        try:
            ok = b.start()
        except Exception as e:
            log.warning("网页模型桥接启动异常：%s", e)
            _web_bridge_retry_at = time.time() + WEB_BRIDGE_RETRY_SECS
            return None
        _web_bridge = b
        if not ok:
            log.warning("网页模型桥接启动失败：%s", b.status().get("start_error"))
            _web_bridge_retry_at = time.time() + WEB_BRIDGE_RETRY_SECS
        return b


def web_bridge():
    """当前桥接实例（可能为 None；不懒建——读路径只读不建）。"""
    return _web_bridge


def stop_web_bridge():
    global _web_bridge
    with _web_bridge_lock:
        b, _web_bridge = _web_bridge, None
    if b is not None:
        try:
            b.stop()
        except Exception:
            pass


def web_bridge_status():
    """桥接状态（给 /api/lanzi/status 与 connect 校验用）：不创建服务。"""
    b = _web_bridge
    if b is None:
        return {"running": False, "base_url": "", "port": 0}
    try:
        return b.status()
    except Exception as e:
        return {"running": False, "base_url": "", "port": 0, "last_error": str(e)}


def _web_bridge_boot():
    """启动后置钩子（worker 进程 / 单进程 FC_APP_BOOT=1，同机器人自恢复的门）：
    网页模型桥接常驻监听——端口不依赖有没有 SSO 凭据，界面上的「连接 AI」与
    方案路由随时能找到它。门在函数里自己判，测试/临时实例不起。"""
    if not os.environ.get("CLAUDE_WORKER_PORT") and \
            not (os.environ.get("CLAUDE_INLINE") == "1"
                 and os.environ.get("FC_APP_BOOT") == "1"):
        return
    try:
        ensure_web_bridge()
    except Exception as e:
        log.warning("网页模型桥接启动异常：%s", e)


def _register_boot_hook():
    from src.core import registry as _reg
    _reg.register_boot_hook("lanzi-web-bridge", _web_bridge_boot, delay=1.5)


_register_boot_hook()


# ---- 模型负载 -------------------------------------------------------
# LOAD_TTL 属 worker 内层循环（src/lanzi/worker.py），不在此处。


def get_model_loads():
    """模型实时负载。返回 (列表, 错误串)。

    **只读缓存，绝不自己登录**：另起 client 登录的话与 worker 的会话同时
    存在于同一 SSO 账号下——两个会话互相踢，worker 刚登好就被踢回登录页
    （用户实锤「一直登录失败」）。负载统一由 worker 在它自己的 client 上顺带拉。
    """
    loads, err, _ts = state.get_loads()
    return loads, err


# ---- status 组装 ----------------------------------------------------
# status_payload() 抛错时给代理 status 的最小兜底字段（前端据此显示「额度不可用」而不是
# 报错）。由本域声明：字段名是本域的面板认的，net/proxy.py 只管并入、不写这些名字
FALLBACK_STATUS = {"has_credentials": False, "model_loads_supported": False,
                   "lanz_active": False}


def status_payload():
    """额度相关字段（proxy status 与 /api/lanzi/status 共用）。"""
    snap = state.snapshot()
    cred = get_credentials()
    w = _quota
    data = {
        "quota_kind": snap["kind"],
        "quota_payload": snap["payload"],
        "quota_login": snap["login"],
        "quota_user": (snap["login"] or {}).get("user") if snap["login"] else None,
        "quota_auto": w._auto if w is not None else True,
        "quota_auto_relogin": w._auto_relogin if w is not None else True,
        "has_credentials": cred is not None,
        "quota_username": (cred or {}).get("username"),
        # 凭据本就明文存本地，界面却没回填——用户每次都要重打
        "quota_password": (cred or {}).get("password"),
        "quota_ts": snap["ts"],
    }
    if snap["ov"]:
        data["quota_overview"] = snap["ov"]
        try:
            data["quota_models"] = model_rows(snap["ov"])
        except Exception:
            pass   # 额度明细格式异常不拖死整个 status
    if snap["rank"]:
        data["quota_rank"] = snap["rank"]

    # 模型负载：只在「上游是 lanz 网关」且已存凭据时给——别的网关（智谱等）这份数据
    # 无意义；lanz-web 方案用的是网页版模型，平台模型列表里的负载与它对不上，同样不给
    # （用户定调「可以不提供，因为确实没有对应数据」）。默认先给 False 再尝试置 True：
    # 异常分支被吞时字段仍在，前端不会退回「加载中」死等。
    data["model_loads_supported"] = False
    data["lanz_active"] = False
    data["upstream_host"] = ""
    data["upstream_kind"] = "gateway"
    try:
        data["lanz_active"] = state.is_lanz_upstream()
        upstream_host, upstream_port = state.current_upstream()
        data["upstream_host"] = upstream_host
        # lanz-web 方案的上游是本机桥接入口，host 只是一串 127.0.0.1：另给一个种类
        # 标记，面板据此显示成「澜智网页版（经本机桥接）」
        web_bridge_up = state.is_lanz_web_host(upstream_host, upstream_port)
        data["upstream_kind"] = "web_bridge" if web_bridge_up else "gateway"
        if data["lanz_active"] and cred and not web_bridge_up:
            data["model_loads_supported"] = True
            loads, lerr = get_model_loads()
            if loads or lerr:
                _l, _e, ts = state.get_loads()
                data["model_loads"] = loads
                data["model_loads_err"] = lerr
                data["model_loads_ts"] = ts
    except Exception:
        pass   # 负载异常不拖死 status（面板命脉）
    try:
        data["web_bridge"] = web_bridge_status()
        data["web_bridge_ready"] = bool(_bridge_cookie())
    except Exception:
        pass
    return data


def model_rows(ov):
    """三模型明细行（GUI _model_tile 数据平移，前端渲染用）。"""
    rows = []
    for name, ku, kl in (
        ("Lanz-Auto", "internalAutoDailyUsed", "internalAutoDailyLimit"),
        ("Lanz-Flash", "internalFlashDailyUsed", "internalFlashDailyLimit"),
        ("Lanz-Medium", "internalMediumDailyUsed", "internalMediumDailyLimit")):
        u = ov.get(ku, 0) or 0
        l = ov.get(kl, 0) or 0
        rows.append({"name": name, "used": u, "limit": l,
                     "remain": max(l - u, 0),
                     "pct": int(u / l * 100) if l else 0})
    return rows


# ---- 托盘/悬浮卡用的极简读取 ----------------------------------------
def overview():
    return dict(state.store()["ov"])


def fnum(n):
    """数字缩写：12345 → 12.3k（与 proxy._fnum 同口径，勿改格式）。"""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return str(n)
    if n >= 1e8:
        return "%.0f" % n
    if n >= 1e4:
        return "%.1fW" % (n / 1e4)
    if n >= 1e3:
        return "%.1fk" % (n / 1e3)
    if n == int(n):
        return "%d" % int(n)
    return "%.1f" % n


def tip_suffix():
    """tooltip 额度前缀：未登录/无数据返回空串。"""
    ov = overview()
    if not ov:
        return ""
    qline = "今日 外%s/%s 内%s/%s 请求%s" % (
        fnum(ov.get("externalDailyUsed", 0) or 0),
        fnum(ov.get("externalDailyLimit", 0) or 0),
        fnum(ov.get("internalDailyUsed", 0) or 0),
        fnum(ov.get("internalDailyLimit", 0) or 0),
        fnum(ov.get("dailyRequestCount", 0) or 0))
    parts = []
    if ov.get("hasBudget"):
        parts.append("余%.0f" % (ov.get("remainCredit", 0) or 0))
    tot = ov.get("totalCredits", 0) or 0
    r = ov.get("usageRate", 0) or 0
    if r:
        parts.append("耗%.0f(%d%%)" % (tot, round(r * 100)))
    else:
        parts.append("耗%.0f" % tot)
    return qline + " " + " ".join(parts)


def tray_quota_rows():
    """托盘菜单里的额度动态行文本（纯字符串，调用时求值最新缓存）。"""
    ov = overview()
    if not ov:
        return ["额度: 未登录/暂无数据"]
    rows = ["今日 外 %s/%s  内 %s/%s" % (
        fnum(ov.get("externalDailyUsed", 0) or 0),
        fnum(ov.get("externalDailyLimit", 0) or 0),
        fnum(ov.get("internalDailyUsed", 0) or 0),
        fnum(ov.get("internalDailyLimit", 0) or 0))]
    for name, ku, kl in (
            ("Lanz-Auto", "internalAutoDailyUsed", "internalAutoDailyLimit"),
            ("Lanz-Flash", "internalFlashDailyUsed", "internalFlashDailyLimit"),
            ("Lanz-Medium", "internalMediumDailyUsed", "internalMediumDailyLimit")):
        u = ov.get(ku, 0) or 0
        l = ov.get(kl, 0) or 0
        remain = max(l - u, 0)
        pct = int(u / l * 100) if l else 0
        rows.append("%s 已用%s 余%s %d%%" % (name, fnum(u), fnum(remain), pct))
    return rows
