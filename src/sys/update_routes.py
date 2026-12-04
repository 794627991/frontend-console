# -*- coding: utf-8 -*-
"""升级与发布端分发服务的路由组（积木 2.0 批 3 从组装根 server.py 下沉回本域）。

- /api/update/*       客户端在线升级（两段式：检查/下载/重启以更新），实现在 updater
- /api/update_server/* 发布机升级分发门户的开关与密码，实现在 update_server

本模块只有路由：业务全在 updater / update_server（server.py 原文逐字搬运，
不改行为不改文案）。蓝图不设 url_prefix，URL 与下沉前一致。
"""
from flask import Blueprint, jsonify, request

update_bp = Blueprint("update", __name__)


@update_bp.route("/api/update/state")
def api_update_state():
    """当前版本 + 升级服务器地址 + 形态 + 下载状态（设置页显示与预填；前端轮询下载进度）。
    frozen=True = 打包版（同事机）——前端据此隐藏「升级分发服务」区块
    （发布机专用，用户定调：发布版不能有这部分 UI）。
    mode（2026-12-01，安装包形态的在线升级）：setup=正式安装包，可在线升级；
    debug=调试版（与正式版安装身份相同，升级会被正式版覆盖，不开放）；dev=源码运行。"""
    import sys
    from src.sys.updater import _cfg_url, download_state, install_mode
    from src.core.version import APP_VERSION
    return jsonify({"ok": True, "current": APP_VERSION,
                    "url": _cfg_url() or "",
                    "frozen": bool(getattr(sys, "frozen", False)),
                    "mode": install_mode(), "dl": download_state()})


@update_bp.route("/api/update/url", methods=["POST"])
def api_update_url():
    data = request.get_json(force=True, silent=True) or {}
    u = str(data.get("url") or "").strip()   # a238 P3：同 open_url 的非字符串防崩
    if u and not u.startswith("http://") and not u.startswith("https://"):
        return jsonify({"ok": False, "err": "地址需以 http(s):// 开头"}), 400
    from src.sys.updater import _cfg_url
    return jsonify({"ok": True, "url": _cfg_url(u)})


@update_bp.route("/api/update/check", methods=["POST"])
def api_update_check():
    from src.sys.updater import check_update
    return jsonify(check_update())


@update_bp.route("/api/update/apply", methods=["POST"])
def api_update_apply():
    """开始下载安装包（后台线程，立即返回；进度看 /api/update/state 的 dl）。
    2026-12-01：安装包形态的两段式——先「下载更新」，下完再「重启以更新」。
    接口名沿用 apply，老界面调它也不会错。"""
    from src.sys.updater import start_download
    ok, err = start_download()
    return jsonify({"ok": ok, "err": err})


@update_bp.route("/api/update/cancel", methods=["POST"])
def api_update_cancel():
    from src.sys.updater import cancel_download
    return jsonify({"ok": cancel_download()})


@update_bp.route("/api/update/run", methods=["POST"])
def api_update_run():
    """「重启以更新」：最终校验安装包，起壳的第二实例，由它收尾后拉起安装器。
    成功后本进程随壳的优雅退出链结束，前端不必等回应之外的东西。"""
    from src.sys.updater import run_update
    ok, err = run_update()
    return jsonify({"ok": ok, "err": err})


@update_bp.route("/api/update_server/status")
def api_update_server_status():
    from src.sys import update_server
    return jsonify({"ok": True, **update_server.status()})


@update_bp.route("/api/update_server/password", methods=["POST"])
def api_update_server_password():
    """门户登录密码（发布者用；空=恢复默认 888888）。"""
    data = request.get_json(force=True, silent=True) or {}
    pwd = str(data.get("password") or "").strip()
    if len(pwd) > 32:
        return jsonify({"ok": False, "err": "密码过长（≤32 字符）"}), 400
    from src.sys.update_server import _set_portal_password
    _set_portal_password(pwd)
    return jsonify({"ok": True})


@update_bp.route("/api/update_server/toggle", methods=["POST"])
def api_update_server_toggle():
    """开/关发布端分发服务（发布机自己用；开关持久化 config）。
    v2.2.1 热同步（用户定调）：每次开关都停旧实例并强制 reload
    version/updater/update_server 模块链——发布者改了门户/升级器代码后
    无需重启工具，关-开一次即生效。导入/重载全程包 try：新代码有语法错
    时把异常亮给前端（而不是 500），改好再开。"""
    from src.app_state import _load_config, _save_config
    data = request.get_json(force=True, silent=True) or {}
    enable = bool(data.get("enabled"))
    import importlib, sys
    try:
        us_old = sys.modules.get("src.sys.update_server")
        if us_old is not None:
            us_old.stop()               # 先停旧实例（同步收尾，端口干净）
            us_old._server = None       # 半途炸时兜底：状态至少是「已停」
        # 依赖方先重载（version → updater → update_server）；未导入过的
        # 首次导入也走同一路径（坏代码在 import 阶段就能报出来）
        for mod in ("src.core.pkgname", "src.core.version", "src.sys.updater",
                    "src.sys.update_server"):
            m = sys.modules.get(mod)
            if m is not None:
                importlib.reload(m)
            else:
                importlib.import_module(mod)
    except Exception as e:
        return jsonify({"ok": False,
                        "err": "热加载失败（新代码有语法错误？修复后再开）：%s" % e})
    from src.sys import update_server as us2   # reload 就地刷新，重取引用
    if enable:
        ok, msg = us2.start()
        if not ok:
            return jsonify({"ok": False, "err": msg})
    cfg = _load_config()
    cfg["update_server_enabled"] = enable
    _save_config(cfg)
    return jsonify({"ok": True, **us2.status()})
