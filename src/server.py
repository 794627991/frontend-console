#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
前端控制台 v2.2.0 —— 多串口/SSH 后端 + AI 接入层
- 每个串口一个 SerialPort 实例：独立线程读、独立环形缓冲、独立日志
- API 按串口 ID（端口名）路由
- AI 接入层：/api/ai/* 系列，AI 可查询任意串口实时数据、发送命令、订阅流
- 完全继承 web 版的 \r/\x08/ANSI 处理逻辑

功能模块按域拆在 src/ 包（2026-12-02 后端全部模块化完成）：
- src/app_state.py：共享状态 + 路径常量 + 配置/命令库/seq 工具（底座，留在 src 根：
  路径公式按 __file__ 两层上溯，tests/test_app_state_path_formula.py 钉着）
- src/core/：底座——version / pkgname / perf_boost / watchdog / backend_log /
  log_index + 积木框架（plugin / registry）
- src/term/：终端连接域（ansi_utils / base_conn / serial_conn / ssh_conn /
  telnet_conn / shell_conn）
- src/net/：网络域（tftp / httpfile / web_proxy / web_tabs / downloads + worker 侧的
  proxy 三件套）
- src/vcs/ doc/ editor/ res/ sys/ claude/：版本控制 / 文档 / 编辑器与代码导航 /
  资源与依赖 / 系统升级与关联 / Claude 接入
- src/harness/ lanzi/ eventlog/：Claude 会话（含技能仓库与截图）/ Lanzi 专栏与
  HikLink 机器人 / 会话事件溯源

本文件与 main.py、worker_app.py 是组装根：依赖全部域、自己不属于任何域；
各域的出口清单见 src/<域>/plugin.py 的 EXPORTS（tests/test_no_deep_import.py 强制）。

蓝图挂载：**全部**功能域的蓝图都走插件挂载（src/core/registry.py，见下方
「功能域插件挂载」），本文件不再手写 register_blueprint。
"""
import os, sys, time, threading, json, glob, re, base64, subprocess, collections
import mimetypes
from queue import Queue

from flask import Flask, Response, request, jsonify, send_from_directory, g, redirect
from werkzeug.serving import WSGIRequestHandler as _WSGIRequestHandler
import threading as _threading
# 模块化一期（js-modularization 分支）：type="module" 脚本对 MIME 严格——
# 服务器必须回 JavaScript MIME 类型，octet-stream 会被浏览器整文件拒绝。
# Windows 下 guess_type 受注册表影响（.js 可能被映射成 application/octet-stream），
# 两条 serve 路径（_mem_web 的 guess_type + DEBUG 的 send_from_directory 内部
# 同样走 mimetypes）统一在进程内钉死。
def _pin_mimes():
    """把关键静态资源的 MIME 钉死在进程内（幂等、可重入）。

    a674（用户实锤同事机「整页裸 HTML、样式全丢」）：Phase 0 只钉了 .js/.mjs，
    漏了 .css——而 Chromium 对 `<link rel=stylesheet>` 同样执行严格 MIME 校验。
    Windows 的 mimetypes 从注册表读 HKCR\\.css 的 Content Type，被 CAD/老
    Office/清理工具改坏或删掉后 guess_type 返回 None → 落到
    application/octet-stream → 整个样式表被拒收，页面只剩裸 HTML 控件。
    入口页 .html 同款风险（octet-stream 会被 WebView 当下载）。
    抽成函数：任何地方重新 init 过 mimetypes 都可以再钉一次，测试可重入验证。
    """
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/javascript", ".mjs")
    mimetypes.add_type("text/css", ".css")
    mimetypes.add_type("text/html", ".html")
    mimetypes.add_type("text/html", ".htm")
    # a674 补充（终审）：vendor/ 与 /ico/ 路由同样吃注册表——
    #   .ttf/.wasm/.json 在 vendor（xterm 字体、tree-sitter 的 .wasm 走
    #     WebAssembly.instantiateStreaming 是**严格 MIME**，octet-stream
    #     直接拒=ts-outline 无声死）；
    #   .png/.svg/.ico 在 /ico/ 与 web 资产（图标裂图）。
    # 同一张注册表劫持多个扩展名是常态（清理工具批量改），一次钉全。
    mimetypes.add_type("font/ttf", ".ttf")
    mimetypes.add_type("application/wasm", ".wasm")
    mimetypes.add_type("application/json", ".json")
    mimetypes.add_type("image/png", ".png")
    mimetypes.add_type("image/svg+xml", ".svg")
    mimetypes.add_type("image/x-icon", ".ico")


_pin_mimes()
# a346/R21-6：/api/theme 的 nav_keys 段 read-modify-write 并发锁
_nav_keys_lock = _threading.Lock()

import src.app_state as _st
from src.core.registry import mount_all as _plugins_mount
from src.core.registry import load_errors as _plugin_load_errors
from src.app_state import (
    RES_DIR, STATE_DIR,
    _load_config, _save_config,
)
# (edit_bp 已随 src/editor/plugin.py 经 registry 自动挂载)
# (hex_bp 已随 src/editor/plugin.py 经 registry 自动挂载)
# (tree_bp 已随 src/editor/plugin.py 经 registry 自动挂载)
# (tree_search_bp 已随 src/editor/plugin.py 经 registry 自动挂载)


app = Flask(__name__)
# v3.5.223 请求看门狗：在途请求 >2s 自动转储全部线程栈（复现 SSH 卡死类
# 后端阻塞的取证基建，dump 落 数据目录/watchdog_dump.log）
try:
    from src.core.watchdog import install_watchdog
    install_watchdog(app)
except Exception:
    pass


# 调试能力（a624 用户令：run_debug.bat 退役，调试能力**常开**）。
#
# 两个概念必须分开，此前混在一个开关里：
#   HARNESS_DEBUG_WEB=1  前端资源**直读源码目录 web/**（源码跑才有意义）。
#                        注意：调试**打包**（打包.bat 选 2 / HG_NO_ENCRYPT=1）
#                        只把 src/*.py 明文外置，web 仍是 .enc 加密资源 →
#                        该判据必须落到明文文件上，否则 `_internal/web`
#                        目录存在会被误判。
#   DEBUG_CAPS           **调试能力**：DevTools 可用、整工具刷新、右键菜单。
#                        常开——用户要求 F12/F5 屏蔽后由日志窗的两个按钮
#                        承接，devtools 也是 MCP 网页操作的必须品
_SRC_DBG = os.environ.get("HARNESS_DEBUG_WEB") == "1"


def _has_src_web():
    """源码 web/ 树是否真的可直读（含明文 index.html + js/）。

    a624 实测：`<app>/_internal/web/` 在**所有**打包形态下都存在，但里面
    只有 `index.html.enc` / `*.css.enc`（加密资源），没有可直接伺服的
    明文文件。调试包（HG_NO_ENCRYPT=1）也只是把 src/*.py 外置，web 照旧
    加密。所以判据必须落到具体明文文件上——只判 isdir 会把打包版误判成
    「有源码树」，一旦设了环境变量就 send_from_directory 拿 404 白屏。
    """
    try:
        root = os.path.normpath(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), os.pardir, "web"))
        return (os.path.isfile(os.path.join(root, "index.html"))
                and os.path.isdir(os.path.join(root, "js")))
    except Exception:
        return False


# 直读源码只在「真有明文前端树」时生效（任何打包形态恒 False → 走资源包）
DEBUG_WEB = _SRC_DBG and _has_src_web()
DEBUG_CAPS = True
# 兼容既有引用（前端 __HG_DBG__、web_tabs 门控）：语义从「调试模式」改为
# 「调试能力可用」，行为等同常开。
DEBUG_WEB_PAGE = DEBUG_CAPS
# （v4 归一管线 a137 起唯一基准：HARNESS_V4 / __HG_V4__ 注入与 v4=0 回退
#  通道已随批G 全量退役，前端 v4main 不再有开关）
# Claude 子系统进程隔离（v4.0.0 串口卡顿根治，用户定调「Claude 随便占，
# 串口不能卡」）：harness/hiklink 重负载移驻 src/worker_app.py 独立进程，
# 本进程只留串口终端与轻量路由。CLAUDE_INLINE=1 回落旧单进程形态（排障）。
# WORKER_BASE 由 main.py 拉起 worker 后回填（""=未就绪），index 注入 +
# /api/harness、/api/lanzi 的 307 兜底重定向都在请求时读它。
CLAUDE_OFFLOAD = os.environ.get("CLAUDE_INLINE") != "1"
WORKER_BASE = ""
# Electron 壳形态（main.py --headless 启动时置 True）：index 注入
# __HG_HEADLESS__='1'，前端据此停掉旧窗体专属调用（窗控路由/
# 背景上报/窗态轮询——headless 不注册这些路由，调了只剩 404/405 日志噪音）
HEADLESS_FORM = False
# a558（SSO 锁号实锤）：真应用实例判定——main.py 入口（含打包 exe，frozen）
# 或 worker 进程（worker_app 以 __main__ 运行时自设）。测试/临时实例
#（python -c 起 server、pytest、python -m src.server）不带此标记 →
# 不自启 HikLink 机器人、不自动登录 Lanz：每个临时实例原先都会带来一次
# SSO 登录 + 与常驻实例互踢（11-12 日志实锤：230 次实例自启、479 次 WS
# 认证、43+ 次 Lanz 真实登录 → SSO 风控锁号）
if (os.path.basename(sys.argv[0] or "") == "main.py"
        or getattr(sys, "frozen", False)
        or os.environ.get("FC_APP_BOOT") == "1"):
    os.environ["FC_APP_BOOT"] = "1"
_SRC_WEB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                         os.pardir, "web"))
if DEBUG_WEB:
    print("[debug-web] 前端直读源码目录: %s" % _SRC_WEB)
    print("[debug-web] RES_DIR(常规模式来源): %s" % RES_DIR)

# 把未捕获异常的 traceback 写到日志文件，便于 exe（无控制台）模式下排查 500。
import logging
if not app.logger.handlers:
    _err_log_path = os.path.join(STATE_DIR, "server_errors.log")
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        _h = logging.FileHandler(_err_log_path, encoding="utf-8")
        _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        app.logger.addHandler(_h)
        app.logger.setLevel(logging.ERROR)
    except Exception:
        pass

# ---- 功能域插件挂载（2026-12-02 全盘模块化·积木框架，src/core/registry.py）----
# 全部功能域的蓝图都从这里挂（11 个域、14 个插件），本文件不再手写注册。
# process 过滤对应 CLAUDE_OFFLOAD 双进程：offload 形态主进程只挂 main 角色
# （harness / lanzi / proxy 系驻 worker，见 src/worker_app.py）；CLAUDE_INLINE=1
# 时全部挂。单例注入、自带 register(app) 的模块都在各域 plugin 的 setup 里。
_plugins = _plugins_mount(app, process="main" if CLAUDE_OFFLOAD else None)
# 某个域的 plugin 坏了（发现期或挂载期）都会被隔离跳过（其余域照常挂载），
# 界面表现为少一块功能。把错误落进 app.logger（上面的 FileHandler → 数据目录
# server_errors.log）——stderr 在 GUI 形态下是 None，backend_log 也可能还没
# install，不能只靠它们。
for _msg in _plugin_load_errors():
    app.logger.error(_msg)

# （hex 查看/编辑、文本编辑器 /api/ed/*、文件树工作区 /api/tree/* 三个蓝图
#   已随 src/editor/plugin.py 经 registry 自动挂载）

# 注册文件关联接管/还原 Blueprint（路由 /api/assoc/*，注册表只动 HKCU）
# （文件关联蓝图 /api/assoc/* 已随 src/sys/plugin.py 经 registry 自动挂载）

# （版本控制 Blueprint /api/vcs/* 已随 vcs 域走插件挂载——src/vcs/plugin.py）

# 注册 AI 浏览器 Blueprint（路由 /api/ai_browser/*，2026-11-24 用户需求：AI 用
# CDP 操作网页时页面显示在会话右侧分屏，用户看着 AI 操作）。mcp_server 的
# browser_* 与 devtools_*（默认目标）都打到这里
# （AI 浏览器蓝图 /api/ai_browser/* 已随 src/harness/plugin.py 经 registry 自动挂载）

# （/api/doc/* 文档服务蓝图已随 src/doc/plugin.py 经 registry 自动挂载）
# 注册下载中心 Blueprint（路由 /api/downloads/*，2026-11-24 用户令）：AI 浏览器与
# 普通网页标签页的下载统一走它——壳上报、界面拉列表 / 改下载目录 / 打开文件；
# mcp_server 的 browser_downloads 也打到这里
# （下载中心蓝图 /api/downloads/* 已随 src/net/plugin.py 经 registry 自动挂载）

# 注册 Claude 安装引导 Blueprint：a32x 起该蓝图已无任何端点（旧 zip 安装
# 通道彻底退役，用户令「这个通道彻底退役，不要了」）——保留注册仅为兼容，
# 实际依赖安装走下方 res_bp（.fcpk 资源包）。

# v4.1（用户拍板）：离线资源状态/安装（统一 .fcpk 资源包的软提示与一键装）
# （离线资源蓝图 /api/resources/* 已随 src/res/plugin.py 经 registry 自动挂载）

# a333：代码跳转索引（ctags + 编译白名单 + ELF 符号表；手动建库）
# (nav_bp 已随 src/editor/plugin.py 经 registry 自动挂载)

# ——以下三个 Claude 系蓝图随 proxy 二期（用户拍板）移驻 worker 进程：
#   usage_bp（/api/usage/*，monkeypatch proxy_core 采集——数据面在哪统计
#   就必须在哪）、claude_default_bp（/api/claude/api_config|profiles|…，
#   其 re-point 队列与 proxy 同进程才通）、proxy_bp（/api/proxy/*，面板
#   与数据面同体）。三个都已走插件挂载（src/net/plugin.py 的 claude-proxy、
#   src/harness/plugin.py 的 harness-config），offload 形态主进程按 process 过滤掉；
#   CLAUDE_INLINE=1 时由上面的 load_all(None) 原位挂上。
if not CLAUDE_OFFLOAD:
    from src.net.proxy import proxy_module_init as _proxy_module_init
else:
    _proxy_module_init = None   # start_background 用（offload 时不在本进程初始化）

# HikLink 机器人积木（独立端口 8766 独立 app；POST /hiklink/robot，宿主零侵入）
# （进程隔离时不在本进程导入——导入链会拖进 claude_harness 全家；worker 侧承载）

# Claude Harness Blueprint（stream-json 界面化会话，/api/harness/*）与 Lanzi 专栏
# 蓝图（/api/lanzi/*）已随 src/harness/plugin.py、src/lanzi/plugin.py 走插件挂载
# （process="worker"）：进程隔离（CLAUDE_OFFLOAD，v4.0.0 串口卡顿根治）下 harness
# 与 HikLink 机器人移驻 worker 独立进程（src/worker_app.py），本进程按 process
# 过滤掉、只挂 307 兜底重定向（见文件尾 claude_worker_relay）+ 前端 workerbase.js
# 直连；CLAUDE_INLINE=1 时上面的 load_all(None) 原位挂上（排障通道）。
# R3 审计 B6（D6，用户拍板）：/api/* 的 404/405 全局 JSON 化——错误方法/
# 未知 API 路径原先返回 Werkzeug HTML（AI 与脚本消费方解析困难），与全局
# JSON 错误口径不一致。非 /api/ 路径维持默认 HTML。必须在首请求前注册。
@app.errorhandler(404)
@app.errorhandler(405)
def _api_not_found(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "err": "%s %s" % (e.code, e.name)}), e.code
    return e


# 2.4.4（用户定调「任何报错都往日志缓冲里放，这是指定的调试手段」）：
# 未捕获异常兜底——此前 500 只回 Werkzeug 的 HTML，traceback 只进 stderr，
# 而 GUI 版没有控制台，等于永远看不到。现在逐条落进内存缓冲（点版本号
# 查看），同时保留原来的 HTML/JSON 响应形态（不影响既有调用方）。
@app.errorhandler(Exception)
def _api_unhandled(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        # 正常的分支信号（404/405/400 等）不记 error，交给上面的 handler
        return e
    try:
        from src.core import backend_log
        backend_log.exception("server",
                              "未捕获异常 %s %s" % (request.method, request.path))
    except Exception:
        pass
    if request.path.startswith("/api/"):
        body = jsonify({"ok": False,
                        "err": "服务器内部错误：%s" % e.__class__.__name__})
        body.status_code = 500
    else:
        # a601 对抗审计 D7：原来这里是裸 str，str 没有 .headers，去重标记
        # 设不上（异常被吞）→ HTML 错误页的 500 仍被 after_request 记第二份。
        body = Response("<h1>服务器内部错误</h1><p>%s</p>"
                        % e.__class__.__name__,
                        status=500, mimetype="text/html")
    # a600 对抗审计：上面已经带完整 traceback 记了一条，after_request 若再
    # 记一条「→ 500」就是同一事件两份。打标记让 after_request 跳过。
    try:
        body.headers["X-BL-Logged"] = "1"
    except Exception:
        pass
    return body

# ---- 自依赖自检状态（main 启动时注入，前端每次启动拉取弹提醒） ----
_deps_state = {"missing_req": [], "missing_opt": [], "skipped": False}


def set_deps_missing(miss_req, miss_opt, skipped):
    """main.py 注入自检结果（deps_bootstrap.selftest_once 的返回值）。"""
    _deps_state.update(missing_req=miss_req, missing_opt=miss_opt, skipped=skipped)


@app.route("/api/deps_status")
def deps_status():
    """自依赖状态：缺哪些库、各自影响什么功能；以及离线包补装入口是否可用。"""
    d = dict(_deps_state)
    d["ok"] = not (d["missing_req"] or d["missing_opt"])
    return jsonify(d)


# ============================================================
# Flask 路由
# ============================================================
# a239（第5轮B2-P1A）：全站 Origin/Host 校验——主进程此前对任何来源的
# POST 都照单全收（get_json(force=True) 使 text/plain 跨源"简单请求"也能
# 解析 JSON）：远程网页可 CSRF 驱动 skills/install（往 ~/.claude/skills 落
# SKILL.md=持久提示注入）、tftp/set_dir 重瞄准（claude_setup 执行任意 zip
# 安装器这一面已随 a32x 退役）；DNS-rebinding（Host 无校验）还放开读面。对照 worker 进程 a116
# 已修同款，主进程漏网至今。
# 规则：
# - Host 必须 127.0.0.1[:port] / localhost[:port] / [::1]（拦 rebinding）
# - 写方法（POST/PUT/DELETE/PATCH）带 Origin 头时，必须 http(s)://127.0.0.1
#   或 localhost 任意端口（壳内同源 fetch / snip 独立窗 / worker / MCP
#   的 urllib 请求无 Origin 或同源，均放行）
_LOCAL_HOST_RE = re.compile(
    r"^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.I)
# 复审 F5：不放宽为任意 loopback 端口——本机恶意页面（http://127.0.0.1:9999）
# 依旧全拦（对齐 worker a116 同款标准）。动态端口号启动时已知，见 _guard
_LOCAL_ORIGIN_RE = re.compile(
    r"^https?://(127\.0\.0\.1|localhost|\[::1\])/?$", re.I)


def start_background():
    """启动后台维护线程。"""
    # v3.5.92：附件目录自动清理（半年过期 + 1GB 上限删至 80%；挂在这里=
    # main.py 导入启动与 server.py 直跑两条路径都覆盖）
    try:
        from src.res.data_hygiene import start as _dh_start
        _dh_start()
    except Exception:
        pass
    # a602：凭据小文件镜像到 home（防「先删旧包再解压」把 data/ 连同凭据删掉）。
    # 先补缺失再起后台线程；此处启动 = main.py 与 server.py 直跑两条路径都覆盖。
    # FC_APP_BOOT 门：测试/临时实例（pytest、python -c）不得写用户 home。
    if os.environ.get("FC_APP_BOOT") == "1":
        try:
            from src.sys.cred_mirror import start as _cm_start
            _cm_start()
        except Exception:
            pass

    # 2026-11-23 用户令：串口日志后台**永不删除**——只有用户在「设置 →
    # 数据目录」里手动点击（按天数挡位 / 全部清空）才允许删。
    # 此处原有 _cleanup 守护线程：每 30 秒删 LOG_DIR 下修改时间超过 7 天的
    # serial_*.log（v0.x 起就有、无开关）。a687 把手动「按策略清理」入口改成
    # 不删并在界面写明「不会自动删除」，却漏了这条后台链路——界面承诺与实际
    # 行为相反。现整段删除；不要再加回任何自动清理串口日志的后台逻辑
    # （tests/test_serial_log_no_auto_delete.py 守着）。会话附件的自动清理
    # （data_hygiene.cleanup_uploads：超半年 / 超 1GB）是另一项功能，不在此列。
    # Claude Proxy 模块初始化（启动自愈+压缩模式记忆+额度 worker；不自动启动代理）
    # ——进程隔离时随 proxy 移驻 worker（worker_app.main 调），本进程跳过
    if _proxy_module_init is not None:
        try:
            _proxy_module_init()
        except Exception as e:
            import logging
            logging.getLogger("claude_proxy").warning("proxy_module_init 失败: %s", e)
    # v2.2.2：机器人重启自恢复——登录凭据持久在 session 文件，重启后状态
    # 接口照报「已登录」，但 ensure_started 只在登录那一刻被调，bot 不会跟
    # 着复活（同事机实锤：登录成功机器人注册出来，重启工具后「未运行」且
    # 平台侧永远离线）。有凭据就后台拉起，幂等且失败只记日志不弹窗。
    # （进程隔离时 bot 在 worker——自恢复随迁 worker_app.main，本进程不起）
    # a558：再加 FC_APP_BOOT 门——测试/临时实例导入 server（CLAUDE_INLINE=1
    # 场景常见）不得拉起 bot，与常驻实例互踢（SSO 锁号防线）
    if not CLAUDE_OFFLOAD and os.environ.get("FC_APP_BOOT") == "1":
        def _bot_restore():
            time.sleep(8)   # 让端口/网络就绪，避开启动高峰
            try:
                from src.lanzi import bot as hb
                # 机器人只认凭证登录（SSO 自动注册已退役）：没凭证就别调
                # ensure_started，否则每次开机刷一行「启动自恢复失败」
                if hb.is_manual_mode():
                    ok, msg = hb.ensure_started()
                    import logging
                    logging.getLogger("lanzi.bot").info(
                        "启动自恢复机器人: %s (%s)", "成功" if ok else "失败", msg)
            except Exception as e:
                import logging
                logging.getLogger("lanzi.bot").warning(
                    "启动自恢复机器人异常: %s", e)
        threading.Thread(target=_bot_restore, daemon=True,
                         name="hiklink-bot-restore").start()


@app.before_request
def _guard_local_origin():
    try:
        host = (request.host or "").strip()
        if not _LOCAL_HOST_RE.match(host):
            return jsonify({"ok": False, "err": "forbidden host"}), 403
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            origin = (request.headers.get("Origin") or "").strip()
            if origin:
                # 主页面同源（host 已过上面白名单，是本机随机端口的真身）；
                # 其余 loopback 端口（本机其他 Web 页面）一律拒——对齐 worker a116
                _own = "http://" + host
                if origin.rstrip("/") != _own and not _LOCAL_ORIGIN_RE.match(origin):
                    return jsonify({"ok": False, "err": "forbidden origin"}), 403
            # a239（第5轮B1）：顶层真值非对象的 JSON（"x"/123/true/[...]）此前
            # 在 12 个端点打穿 500 HTML——`(get_json(silent=True) or {})` 防不住
            # truthy 非 dict。此处一处收口：能解析且非 dict 一律 400。
            # multipart/form 上传跳过——get_json 会消费 stream 破坏文件解析
            _ct = (request.content_type or "")
            if "multipart" not in _ct and "form-" not in _ct:
                j = request.get_json(force=True, silent=True)
                if j is not None and not isinstance(j, dict):
                    return jsonify({"ok": False, "err": "请求体必须是 JSON 对象"}), 400
    except Exception:
        return jsonify({"ok": False, "err": "bad request"}), 400
    return None


@app.after_request
def _no_cache_static(resp):
    """静态资源(web/ 下的 JS/CSS)禁缓存：开发迭代频繁，Chromium 若缓存旧 JS，
    重启工具仍加载旧代码，改动"看起来不生效"。HTML/JS/CSS 每次都拉最新。
    """
    if resp.mimetype in ("text/html", "application/javascript",
                         "text/css", "text/javascript"):
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    # D4 修复：Monaco worker 由 data: URL 创建（origin=null），其
    # importScripts('/vendor/monaco/...') 属跨源请求，缺 CORS 头必被浏览器
    # 拒绝（语言服务/语法高亮静默失效）。仅对 vendor 静态资源放开。
    if request.path.startswith("/vendor/"):
        resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp

def _mem_web(rel):
    """v2.3.6：加密门户的自解密 web 资源（main.FC_MEM_WEB，main 自举时解密
    进内存）优先——磁盘只有密文，内存 serve 明文给浏览器（不落盘）。
    dev 模式 dict 空，自动回落 send_from_directory 明文。任何异常回落磁盘
    （import 桥接失败也不能白屏——用户实锤：frozen 下 from src import
    secure_boot 抛 ImportError → / 路由 500）。返回 Response 或 None。"""
    try:
        # v2.3.6：字典挂 sys（frozen 下入口脚本模块名是 main 非 src.main，
        # import src.main 必失败——用户实锤白屏）
        data = getattr(sys, "FC_MEM_WEB", {}).get(rel.replace("\\", "/"))
    except Exception:
        return None
    if data is None:
        return None
    import mimetypes
    mt = mimetypes.guess_type(rel)[0] or "application/octet-stream"
    resp = Response(data, mimetype=mt)
    if mt in ("text/html", "text/css", "application/javascript", "text/javascript"):
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@app.route("/")
def index():
    """入口页（v3.5.1+ 版本注入）：index.html 源里的 __HG_VER__ 占位符在此
    统一替换为 HARNESS_VERSION（单一源 src/harness/version.py，全链唯一
    版本修改点）——boot 脚本与静态资源缓存参数三路（DEBUG/内存/磁盘）
    一致注入。"""
    try:
        from src.harness.version import HARNESS_VERSION as _HV
    except Exception:
        _HV = "0"
    def _inject(data):
        # __HG_WBASE__：Claude worker 基址（进程隔离；空串=未分离/未就绪，
        # workerbase.js 见空串即全透明零开销）。占位符与变量名 __HG_WORKER__
        # 刻意不同名——同名会被 replace 连变量名一起吃掉；请求时读 WORKER_BASE，
        # worker 重启换端口后刷新页面即得新值
        # __HG_WFAMFLAG__：worker 能力标记（注入 'proxy'=worker 已承载
        # proxy/usage/claude_default 族）。dev 模式前端文件从磁盘直读、后端
        # 进程可能还是旧代码——新 workerbase 若把 proxy 族改写到旧 worker
        # （只带 harness）就是全 404（用户实锤「API配置全不显示/代理一直
        # 检测中」）。旧后端不认此占位符→字面量残留→workerbase 只改写
        # harness/hiklink，与旧后端实际承载精确对齐。占位符与变量名
        # __HG_WFAM__ 刻意不同名——同名 replace 会连变量名一起吃掉
        # （__HG_V4FLAG__ 同款坑，a99F 实测再踩一次）
        # __HG_DBGF__：debug 页标志（DEBUG_WEB=1 注入 '1'，正式版空串）——
        # 前端只在 debug 版注册 pagehide 断连钩子（正式版无 F5 能力无此需求，
        # 用户定调：刷新清连接是调试机专属行为）。占位符与变量名 __HG_DBG__
        # 刻意不同名——同名 replace 连变量名一起吃（__HG_V4FLAG__ 同款坑）
        if isinstance(data, bytes):
            data = data.replace(b"__HG_VER__", _HV.encode("utf-8"))
            data = data.replace(b"__HG_WBASE__", WORKER_BASE.encode("utf-8"))
            data = data.replace(b"__HG_WFAMFLAG__", b"proxy" if CLAUDE_OFFLOAD else b"")
            # 带引号注入（前端 __HG_DBGF__==='1' 字符串严格比较——裸 1 会
            # 1==='1' 恒 false，钩子永不注册=刷新清场整个死链，用户实锤）
            # __HG_HEADF__ 同款（win-controls.js 壳形态守卫）
            data = data.replace(b"__HG_DBGF__",
                                b"'1'" if DEBUG_WEB_PAGE else b"''")
            return data.replace(b"__HG_HEADF__",
                                b"'1'" if HEADLESS_FORM else b"''")
        data = data.replace("__HG_VER__", _HV)
        data = data.replace("__HG_WBASE__", WORKER_BASE)
        data = data.replace("__HG_WFAMFLAG__", "proxy" if CLAUDE_OFFLOAD else "")
        data = data.replace("__HG_DBGF__", "'1'" if DEBUG_WEB_PAGE else "''")
        return data.replace("__HG_HEADF__", "'1'" if HEADLESS_FORM else "''")
    if DEBUG_WEB:
        with open(os.path.join(_SRC_WEB, "index.html"), "rb") as f:
            return Response(_inject(f.read()), mimetype="text/html")
    try:
        r = _mem_web("web/index.html")
    except Exception:
        r = None
    if r is not None:
        # v3.5.80：入口页强制 no-cache——旧实现透传打包资源的 Cache-Control
        #（空/带 max-age），Chromium 持久缓存会端出旧 index.html → 引用旧
        # ?v= 脚本地址 = 整套旧前端（版本徽章走 API 是新的，页面却是旧引擎，
        # 用户实锤「v3.5.78 拖拽修复没生效」的真因）。no-cache 仅要求每次
        # 校验（304 语义），内容几 KB 零成本；子资源照旧吃 ?v= 长缓存
        return Response(_inject(r.get_data()), mimetype="text/html",
                        headers={"Cache-Control": "no-cache"})
    with open(os.path.join(_st.WEB_DIR, "index.html"), "rb") as f:
        return Response(_inject(f.read()), mimetype="text/html")

@app.route("/web/<path:fn>")
def web_files(fn):
    if DEBUG_WEB:
        # 调试模式禁缓存（?v= 依赖 HARNESS_VERSION 手动 bump,源码热改期间
        # URL 恒定 → WebView 命中旧缓存 → 「改了没效果」连环坑的总根,用户
        # 实锤多轮）。no-store 保证每次直读源码目录最新文件
        resp = send_from_directory(_SRC_WEB, fn)
        resp.headers["Cache-Control"] = "no-store"
        return resp
    try:
        r = _mem_web("web/" + fn)
    except Exception:
        r = None
    if r is not None:
        return r
    return send_from_directory(_st.WEB_DIR, fn)

@app.route("/<path:fn>")
def static_files(fn):
    if DEBUG_WEB and os.path.isfile(os.path.join(_SRC_WEB, fn)):
        return send_from_directory(_SRC_WEB, fn)
    return send_from_directory(RES_DIR, fn)

# 第三方库本地托管（Monaco Editor / markdown-it，离线可用，不走 CDN）
# 2026-12-02 阶段 1：路径常量收拢到 app_state.VENDOR_DIR（唯一真源）
VENDOR_DIR = _st.VENDOR_DIR
@app.route("/vendor/<path:fn>")
def vendor_files(fn):
    return send_from_directory(VENDOR_DIR, fn)

# 应用图标（顶栏 logo 用，打包后 ico/ 在 _MEIPASS 下）
# 2026-12-02 阶段 1：收敛到 app_state.ICO_DIR
ICO_DIR = _st.ICO_DIR
@app.route("/ico/<path:fn>")
def ico_files(fn):
    return send_from_directory(ICO_DIR, fn)

@app.route("/favicon.ico")
def favicon():
    """v3.5.81：浏览器每页必请求 favicon——此前 404 刷控制台（用户实锤
    DevTools 红错之一），回应用图标"""
    return send_from_directory(ICO_DIR, "app.ico")

@app.route("/api/help_readme")
def api_help_readme():
    """帮助按钮：返回 README.md 绝对路径（前端 openFileSmart 工具内打开）。
    源码运行=项目根 README；exe=spec datas 打进 _MEIPASS 的 README.md。"""
    p = os.path.join(RES_DIR, "README.md")
    if not os.path.isfile(p):
        return jsonify({"ok": False, "err": "README.md 不存在"})
    return jsonify({"ok": True, "path": p})

@app.route("/api/shell_log", methods=["POST"])
def api_shell_log():
    """Electron 壳日志转发（用户令 2026-11-20：壳只做启动用，一切问题进
    统一日志面板）。tag=shell 与 frontend/main 并列；批量收、限长防刷、
    失败静默（日志通道绝不能反向拖累壳）。

    对抗审（2026-11-23）：批次上限 20，**必须回实际处理数 n**——壳按 n
    推进游标。旧版回恒 ok、壳按发送数推进 → 每批静丢 30 行，恰在日志
    突发期（最需要留证时）丢证据。"""
    d = request.get_json(force=True, silent=True) or {}
    lines = d.get("lines")
    if not isinstance(lines, list):
        lines = [str(lines)] if lines else []
    got = 0
    try:
        from src.core import backend_log as _bl
        lvl = str(d.get("level") or "info")
        for ln in lines[:20]:
            _bl.log("shell", str(ln)[:500], lvl)
            got += 1
    except Exception:
        pass
    return jsonify({"ok": True, "n": got})


# v3.5.5：paramiko 服务端 disconnect 抓手——Transport 收到 MSG_DISCONNECT
# 时只写日志不存异常对象（且 paramiko.transport 日志级别默认 INFO 不外达），
# 认证异常分类需要它还原服务端真实拒绝原因（Max connections limit 等）。
# monkeypatch _parse_disconnect 截获 (code, desc) 存模块级 deque（最近 8 条，
# 带时间戳），分类时取 3s 内最新——并发连接误配窗口极小且同类错误指向一致


# 2.4.4（用户定调「任何报错、警告、有用信息都往缓冲里放」）：API 结果
# 统一埋点。只记「有信息量」的请求：
#   · 所有非 2xx 响应（含 4xx 参数错——这是排障最需要的）
#   · 所有 POST 写操作（连接/发送/断开/升级等，行为可追溯）
# 不记 2xx 的 GET（轮询/状态查询每秒都有，会把缓冲刷满）。werkzeug 的逐
# 请求访问日志本来就不进缓冲，这里补的是「结果 + 耗时 + 失败原因」。
# `/api/frontend_log` 也跳过（2026-11-30 恢复这条路由时加）：上报本身已经在
# 缓冲里记了那条 error，再记一行「POST -> 200」是重复的；上报失败照记。
_LOGGED_PREFIX_SKIP = ("/api/backend_log", "/api/status", "/api/busy",
                       "/api/page_heartbeat", "/api/frontend_log")


def _is_skip_logged(path):
    """跳过前缀按**路径边界**匹配。

    a601 对抗审计 D5：原来是裸 startswith，`/api/backend_logx`、
    `/api/status_foo`、`/api/busy_x` 这类不相干的路径也被一起跳过；更糟的是
    `/api/backend_log/save` 写盘失败返回 500 时一个字都不记——导出的失败
    恰好是用户最需要看到的那条（这个功能本身就是排障手段）。
    现在：精确等于前缀，或前缀 + "/" 开头，才算同一族。
    """
    for p in _LOGGED_PREFIX_SKIP:
        if path == p or path.startswith(p + "/"):
            return True
    return False


# ---- 主进程 werkzeug 访问日志降噪（2026-11-24 设计书）：只吞 307+轮询族 ----
# 前端/壳对 worker 族的轮询（lanzi/proxy/harness 版本）每 30s 一对，每条
# 307 转发都刷一行 werkzeug 访问日志（实测 800 条日志里 240 条是它）。
# 判据必须**带状态码**：只跳过 code==307 且路径命中轮询族的行——请求照常
# 转发，404/500/503 一条不少（同路径将来出错必须能看见）。不走
# _LOGGED_PREFIX_SKIP（那是纯路径一刀切，会连错误一起吞）。
# 注意：backend_log 的 stdout 过滤（_ACCESS_RE）挡不住这些行——werkzeug 的
# 彩色输出在引号后带 ANSI 转义（"\x1b[32mGET ..."），正则按 "GET 开头不匹配；
# 在 log_request 产生点拦截与输出格式无关，是设计书首选方案。
_QUIET_307_EXACT = ("/api/proxy/status", "/api/proxy/events",
                    "/api/harness/version")


def _is_quiet_307(code, path):
    """307 且路径命中轮询族 → True（该访问日志行不记）。纯函数供测试。"""
    try:
        if int(code) != 307:
            return False
    except (TypeError, ValueError):
        return False
    p = str(path or "").split("?", 1)[0]
    if p.startswith("/api/lanzi/"):
        return True
    return p in _QUIET_307_EXACT


class QuietAccessHandler(_WSGIRequestHandler):
    """主进程访问日志降噪 handler（设计书首选：handler 层过滤，不碰全局
    logger、不解析日志格式——日志格式漂移也失效不了）。"""

    def log_request(self, code="-", size="-"):
        try:
            if _is_quiet_307(code, getattr(self, "path", "")):
                return
        except Exception:
            pass
        super().log_request(code, size)


# ---- source map / devtools 探针静默（2026-11-19 用户问「这些 404 咋回事」）----
# cdp=True 时 DevTools 自动拉取 vendor 的 .map（vendor 不发货 sourcemap）
# 和 /.well-known/appspecific/com.chrome.devtools.json（工作区探针）——
# 全部 404 刷日志面板 + DevTools 控制台同步报「Could not load SourceMap」。
# 回一份**合法空 sourcemap**：浏览器不再告警，GET 200 也不进 api 日志
# （_log_api_outcome 只记非 2xx GET）。vendor 无真实 .map 文件，无遮蔽风险。
_EMPTY_SOURCEMAP = {"version": 3, "sources": [], "sourcesContent": [],
                    "names": [], "mappings": ""}


@app.route("/.well-known/appspecific/com.chrome.devtools.json")
def _fc_devtools_probe():
    return jsonify({})


@app.route("/<path:_p>.map")
def _fc_empty_sourcemap(_p):
    return jsonify(_EMPTY_SOURCEMAP)


@app.after_request
def _log_api_outcome(resp):
    try:
        from src.core import backend_log
        if not backend_log.installed():
            return resp
        path = request.path or ""
        # errorhandler 已带 traceback 记过（见 _api_unhandled），不再重复
        if resp.headers.get("X-BL-Logged"):
            return resp
        code = resp.status_code
        method = request.method
        # 跳过前缀只屏蔽「成功的常规轮询」；失败（>=400）一定要记——
        # 否则导出写盘失败、状态查询 500 这类真问题在日志里零痕迹。
        if _is_skip_logged(path) and code < 400:
            return resp
        # 只记非 2xx，或写操作
        if code < 300 and method == "GET":
            return resp
        if code < 400 and method not in ("POST", "PUT", "DELETE", "PATCH"):
            # a601 对抗审计 D6：3xx 重定向、HEAD/OPTIONS 探活都是**正常控制
            # 流**，原来一律落到下面的 else 分支记成 warn。实测 CLAUDE_OFFLOAD
            # 模式下 /api/harness/* 全走 307 relay、前端每 5s 轮询一次，加上
            # HEAD/OPTIONS 预检，把「仅警告」过滤刷成一片假警告。不记。
            return resp
        if code < 300 and method in ("POST", "PUT", "DELETE", "PATCH"):
            # 写操作成功：只记精简结果（body 太大不记）
            lvl = "info"
            detail = ""
            try:
                if resp.is_json:
                    j = resp.get_json()
                    if isinstance(j, dict):
                        if j.get("ok") is False:
                            lvl = "warn"
                        detail = str(j.get("err") or j.get("msg") or "")[:200]
            except Exception:
                pass
            backend_log.log("api", "%s %s → %d%s" % (
                method, path, code, ("  " + detail) if detail else ""), lvl)
        else:
            # 非 2xx：一定记，且带原因
            lvl = "error" if code >= 500 else "warn"
            detail = ""
            try:
                if resp.is_json:
                    j = resp.get_json()
                    if isinstance(j, dict):
                        detail = str(j.get("err") or "")[:300]
            except Exception:
                pass
            backend_log.log("api", "%s %s → %d%s" % (
                method, path, code,
                ("  " + detail) if detail else ""), lvl)
    except Exception:
        pass          # 日志失败绝不影响响应
    return resp


def _web_favs_clean(items):
    """网页收藏清洗（R-命名统一批次）：url/title 字符串白名单 + 截断
    （url≤2048 / title≤200）+ 上限 100，与前端 _webFavsSave 同口径。
    RC2（红队）：url 加 scheme 白名单——原仅查长度，file:// 收藏全链
    存活（服务端往返→种子回填→一次点击内嵌浏览器打开本地文件）。
    RC3（红队）：ts 非数值不再裸 int() 500。"""
    out = []
    if not isinstance(items, list):
        return out
    for it in items[:200]:
        if not isinstance(it, dict):
            continue
        url = str(it.get("url") or "").strip()
        # RC2：scheme 白名单（与前端 _webNormUrl 放行集一致）
        if not url or len(url) > 2048:
            continue
        if not url.startswith(("http://", "https://")):
            continue
        try:
            ts = int(it.get("ts") or 0)
        except (TypeError, ValueError, OverflowError):
            ts = 0   # RC3/RC6（红队复验）：畸形/inf 落 0，不再 500
        # RW7（终审）：巨整数钳位——10^400 位数字原样落 config = 膨胀攻击
        if ts < 0 or ts > 4102444800000:   # 2100 年上界
            ts = 0
        entry = {"url": url,
                 "title": str(it.get("title") or "").strip()[:200],
                 "ts": ts}
        note = str(it.get("note") or "").strip()[:100]
        if note:
            entry["note"] = note
        out.append(entry)
    return out[:100]


def _safe_cfg_int(v, lo, hi, default=0):
    """a565 审计：config 脏值安全取整（GET /api/theme 不因手工编辑的
    config.json 抛 TypeError/ValueError 而 500 连坐全前端初始化）。"""
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(hi, n))


def _web_session_clean(d):
    """网页导航栈会话清洗（a565，同 _web_favs_clean 口径）：
    {stack: [http(s) url ≤2048 ×≤50], idx: 钳到栈内}；非法输入回空栈。"""
    out = {"stack": [], "idx": -1}
    if not isinstance(d, dict):
        return out
    stack = [str(u) for u in (d.get("stack") or [])
             if isinstance(u, str) and u.startswith(("http://", "https://"))
             and len(u) <= 2048 and u != "about:blank"][:50]
    out["stack"] = stack
    if stack:
        try:
            idx = int(d.get("idx") or 0)
        except (TypeError, ValueError, OverflowError):   # a565 审计：Infinity→OverflowError 500
            idx = 0
        out["idx"] = max(0, min(idx, len(stack) - 1))
    return out


def _calc_hist_clean(items):
    """计算器历史清洗：只要 {expr,res} 均为字符串的条目，字符串截断 200 字符，上限 50。"""
    out = []
    if not isinstance(items, list):
        return out
    for it in items:
        if (isinstance(it, dict) and isinstance(it.get("expr"), str)
                and isinstance(it.get("res"), str)):
            out.append({"expr": it["expr"][:200], "res": it["res"][:200]})
            if len(out) >= 50:
                break
    return out


def _cdp_alive():
    """a473/审计修：本进程 CDP 端口是否在听（设置卡活态显示用，0.5s 探活）。"""
    try:
        import urllib.request as _u
        with _u.urlopen("http://127.0.0.1:9222/json/version", timeout=0.5) as r:
            return r.status == 200
    except Exception:
        return False


def _is_remote_session():
    """a468：当前是否跑在远程桌面会话里（RDP/ICA/Citrix）。

    无 GPU 加速场景的一次性建议依据（前端据此提示开 nogpu_mode，不自动
    开——用户在外网真机也用同一份配置，自动开会在切回真机时残留降级）。
    SESSIONNAME：Console=本机控制台 / RDP-Tcp#N=远程桌面 / ICA-*=Citrix。
    任何异常按本机会话处理（宁可漏提示不误报）。"""
    try:
        sn = (os.environ.get("SESSIONNAME") or "").strip().upper()
        if sn.startswith("RDP") or sn.startswith("ICA"):
            return True
        # CLIENTNAME：RDP 会话里是客户端机器名，控制台会话无此变量
        if os.environ.get("CLIENTNAME") and sn != "CONSOLE":
            return True
    except Exception:
        pass
    return False


# a565 审计：theme 字段级并发丢更新防线——_save_config({_load_config()}) 的
# load 在锁外，Flask threaded 下两个并发 POST 以后提交者快照覆盖先提交者字段。
# 各字段读改写整段进锁（nav_keys 同款思路，兑现其注释宣称的保护范围）
_theme_fields_lock = threading.Lock()

# AI 浏览器视口偏好的合法范围。前端 web/js/harness/ai-browser.js 的 AIBR_VIEW_LIMITS
# 是同一组数（tests/test_ai_browser.py 钉住两边一致）；数值与 ZCode 的
# BROWSER_VIEWPORT_LIMITS 相同
_AIBR_VIEW_LIMITS = {"min": 320, "max": 3840, "zoomMin": 50, "zoomMax": 300}


def _aibr_view_ok(v):
    """AI 浏览器视口偏好的形状校验：{mode, w, h}。

    mode："fit"（适应窗口）/ "fill"（平铺）/ 50~300 的整数（百分比）；w、h：320~3840
    的整数。bool 是 int 的子类，要单独挡。"""
    if not isinstance(v, dict):
        return False
    m, w, h = v.get("mode"), v.get("w"), v.get("h")
    L = _AIBR_VIEW_LIMITS
    if m not in ("fit", "fill"):
        if isinstance(m, bool) or not isinstance(m, int) or not L["zoomMin"] <= m <= L["zoomMax"]:
            return False
    return all(isinstance(x, int) and not isinstance(x, bool) and L["min"] <= x <= L["max"]
               for x in (w, h))


@app.route("/api/theme", methods=["GET", "POST"])
def api_theme():
    """主题持久化。localStorage 按 origin（127.0.0.1:端口）隔离，而 Flask 每次
    启动端口随机 → 换肤记忆永远读不到。走 config.json 跨端口稳定。
    兼职通用小配置读写：GET 带回 data_dir_prompted（首启引导标记）；
    POST body 含 data_dir_prompted 时写入（与主题字段互不干扰）。
    终端快捷键映射（term_keys）也在此兼职读写：
      right_action: ctrl_menu / right_menu / right_paste
      auto_copy: bool（选中即自动复制）
      term_font_size: int 10-24（终端字号，默认 13）
    计算器历史（calc_history）也在此兼职读写：[{expr, res}] 上限 50 条。
      ui_zoom: int 80-130（界面缩放百分比，默认 100）
    """
    if request.method == "GET":
        cfg = _load_config()
        tk = cfg.get("term_keys", {})
        _aibr_v = cfg.get("aibr_view")
        return jsonify({"ok": True, "theme": cfg.get("theme", "deepblue"),
                        "style": cfg.get("style", "default"),
                        "sidebar_w": int(cfg.get("sidebar_w") or 0),
                        "data_dir_prompted": bool(cfg.get("data_dir_prompted")),
                        "calc_history": _calc_hist_clean(cfg.get("calc_history", [])),
                        # R-命名统一：网页收藏服务端持久化——localStorage 按
                        # origin（含随机端口）隔离，跨启动必丢；走 config.json
                        "web_favs": _web_favs_clean(cfg.get("web_favs", [])),
                        # a563：TFTP 面板高度同款根因同款修——localStorage
                        # 跨启动（端口必变）必丢 = 面板恒回 CSS 50%
                        #（用户实锤"修了很多次未真正修复"的根源）。
                        # a565 审计：GET 侧 try（脏 config 不再连坐 500）
                        "tftp_pane_h": _safe_cfg_int(cfg.get("tftp_pane_h"), 0, 4000),
                        # a564：折叠态（只剩标题栏）跨启动记忆
                        "tftp_pane_collapsed": bool(cfg.get("tftp_pane_collapsed")),
                        # a565：网页导航栈会话（a475 会话恢复）同款根因同款修
                        # ——localStorage 跨启动（端口必变）必丢，恢复从未生效
                        "web_session": _web_session_clean(cfg.get("web_session")),
                        "close_to_tray": bool(cfg.get("close_to_tray", True)),
                        "tray_prompt_shown": bool(cfg.get("tray_prompt_shown", False)),
                        # 这里原有 AI 浏览器的总开关键（设置页「AI 浏览器」开关）。2026-12-03
                        # 用户令：AI 浏览器是常驻功能，不需要额外配置和控制——那个键
                        # 不再读也不再写。老 config 里残留的值（哪怕是 false）没有任何
                        # 代码再看，留着无害，不做迁移。
                        # 这里原有 claude_ui_mode（顶栏 Claude 按钮按它分派：harness /
                        # cli=内嵌终端）。2026-12-01 用户令：内嵌终端这种打开方式退役，
                        # 按钮固定开 harness，这个键不再读也不再写。老 config 里残留的
                        # 值（哪怕是 "cli"）没有任何代码再看，留着无害，不做迁移。
                        "custom_theme": cfg.get("custom_theme", {}),
                        "term_keys": {
                            "right_action": tk.get("right_action", "ctrl_menu"),
                            "auto_copy": bool(tk.get("auto_copy", False)),
                            "term_font_size": int(tk.get("term_font_size", 13)),
                            "ui_zoom": int(tk.get("ui_zoom", 100)),
                        },
                        "snip_hotkey": cfg.get("snip_hotkey", "ctrl+alt+a"),
                        # v3.5.310 可配置搜索快捷键（页面内 keydown，非系统热键）
                        "doc_search_hotkey": cfg.get("doc_search_hotkey", "ctrl+f"),
                        "notes_search_hotkey": cfg.get("notes_search_hotkey", "ctrl+alt+f"),
                        "perf_mode": bool(cfg.get("perf_mode", False)),
                        # a468：无 GPU 加速模式（虚机/远程桌面——动画降帧档）
                        "nogpu_mode": bool(cfg.get("nogpu_mode", False)),
                        # a468：远程会话检测（RDP/ICA）——前端据此一次性建议开启
                        "remote_session": _is_remote_session(),
                        # a473：L3 网页操作——CDP 端口常开（AI 经 devtools_* MCP
                        # 操作浏览器）；重启生效（Chromium 启动参数期决定）。
                        # web_cdp_live 由服务端探活（审计修：前端 fetch
                        # 127.0.0.1:9222 被 CORS 拒——/json/version 无 ACAO
                        # 头，跨源必败，live 态成了死码）
                        "web_cdp": bool(cfg.get("web_cdp", False)),
                        # RA12：密码管理器鉴权 token（本机同源可读，其他进程不可预知）

                        # a668：前端 CDP 状态卡已删除（a664），探活字段无人消费，
                        # 移除（避免每次 GET /api/theme 白跑 0.5s 探活）。
                        "md_preview_theme": cfg.get("md_preview_theme", "auto"),
                        # a346: 代码跳转快捷键（nav.js 消费；形如 'f12'/'ctrl+t'）
                        # a336：加 back/fwd（导航历史后退/前进）
                        "nav_keys": cfg.get("nav_keys", {"def": "f12",
                                                         "ref": "shift+f12",
                                                         "sym": "ctrl+t", "fsym": "ctrl+shift+o",
                                                         "back": "alt+arrowleft",
                                                         "fwd": "alt+arrowright"}),
                        # a286: Tab 栏模式——flat=Chrome 平铺收缩 / drawer=分组抽屉
                        "tab_mode": cfg.get("tab_mode", "flat"),
                        # AI 浏览器的视口预设与显示缩放（2026-12-01）：形状不对的
                        # 旧配置回 None，前端按默认处理
                        "aibr_view": _aibr_v if _aibr_v and _aibr_view_ok(_aibr_v) else None,
                        # a357：CPU 优先提升（perf_boost）——level: normal/above_normal/high
                        "boost": {"level": (cfg.get("boost") or {}).get("level", "normal"),
                                  "power_plan": bool((cfg.get("boost") or {}).get("power_plan"))}})
    data = request.get_json(force=True) or {}
    if "perf_mode" in data:
        _save_config({**_load_config(), "perf_mode": bool(data["perf_mode"])})
    # a468：无 GPU 加速模式——与 perf_mode（全禁大锤）分档共存
    if "nogpu_mode" in data:
        _save_config({**_load_config(), "nogpu_mode": bool(data["nogpu_mode"])})
    # a473：L3 网页操作——CDP 端口开关（重启生效；main.py 启动期读配置）
    if "web_cdp" in data:
        _save_config({**_load_config(), "web_cdp": bool(data["web_cdp"])})
    if "tab_mode" in data:
        # 白名单：只认 flat/drawer，防脏配置
        if str(data["tab_mode"]).strip() in ("flat", "drawer"):
            _save_config({**_load_config(), "tab_mode": str(data["tab_mode"]).strip()})
    if "aibr_view" in data:
        # AI 浏览器的视口预设与显示缩放（2026-12-01）：{mode: "fit" | "fill" | 百分比,
        # w, h}。形状不对的不落盘（防脏配置）；前端读到后还会再校验一次
        v = data["aibr_view"]
        if _aibr_view_ok(v):
            with _theme_fields_lock:       # 读改写整段进锁（见上方 _theme_fields_lock）
                _save_config({**_load_config(), "aibr_view": {
                    "mode": v["mode"], "w": int(v["w"]), "h": int(v["h"])}})
    if "md_preview_theme" in data:
        v = str(data["md_preview_theme"]).strip()
        if v in ("auto", "dark", "light", "paper", "github", "dracula",
                 "solarized", "nord", "sepia", "mint"):
            _save_config({**_load_config(), "md_preview_theme": v})
    if "data_dir_prompted" in data:
        # 仅写引导标记的轻请求（不带 theme 字段）
        _save_config({**_load_config(), "data_dir_prompted": bool(data["data_dir_prompted"])})
    if "term_keys" in data and isinstance(data["term_keys"], dict):
        tk = data["term_keys"]
        # 白名单校验：right_action 只认三个值；字号/缩放夹取到安全区间，防脏配置
        ra = tk.get("right_action")
        if ra in ("ctrl_menu", "right_menu", "right_paste"):
            def _clamp(v, lo, hi, dflt):
                try:
                    return max(lo, min(hi, int(v)))
                except (TypeError, ValueError):
                    return dflt
            _save_config({**_load_config(), "term_keys": {
                "right_action": ra,
                "auto_copy": bool(tk.get("auto_copy", False)),
                "term_font_size": _clamp(tk.get("term_font_size", 13), 10, 24, 13),
                "ui_zoom": _clamp(tk.get("ui_zoom", 100), 80, 130, 100),
            }})
    if "calc_history" in data and isinstance(data["calc_history"], list):
        # 计算器历史持久化：[{expr, res}]，字符串白名单 + 上限 50（防 config 膨胀）
        with _theme_fields_lock:
            _save_config({**_load_config(), "calc_history": _calc_hist_clean(data["calc_history"])})
    if "web_favs" in data and isinstance(data["web_favs"], list):
        # 网页收藏持久化：清洗口径同上（url 白名单 + 100 条上限，防 config 膨胀）
        with _theme_fields_lock:
            _save_config({**_load_config(), "web_favs": _web_favs_clean(data["web_favs"])})
    if "tftp_pane_h" in data:
        # a563：TFTP 面板高度持久化（int + 60..4000 钳制，防 config 膨胀）
        try:
            _h = int(data["tftp_pane_h"])
        except (TypeError, ValueError, OverflowError):
            _h = 0   # RC7（红队复验）：inf/超大值不再 500
        with _theme_fields_lock:
            _save_config({**_load_config(),
                          "tftp_pane_h": max(0, min(4000, _h))})
    if "tftp_pane_collapsed" in data:
        # a564：折叠态持久化（bool 白名单）
        with _theme_fields_lock:
            _save_config({**_load_config(),
                          "tftp_pane_collapsed": bool(data["tftp_pane_collapsed"])})
    if "web_session" in data:
        # a565：网页导航栈会话持久化（dict 白名单清洗，防 config 膨胀）
        with _theme_fields_lock:
            _save_config({**_load_config(),
                          "web_session": _web_session_clean(data["web_session"])})
    # 关闭到托盘（close_to_tray：设置页开关）+ 首次提示已展示标记（tray_prompt_shown）
    _tk = {}
    if "close_to_tray" in data:
        _tk["close_to_tray"] = bool(data["close_to_tray"])
    # AI 浏览器的总开关键 2026-12-03 随设置页那一块一起退役，见 GET 分支
    if "tray_prompt_shown" in data:
        _tk["tray_prompt_shown"] = bool(data["tray_prompt_shown"])
    # 这里原有一段按 claude_ui_mode（harness / cli）落盘并校验取值的分支，
    # 2026-12-01 随「内嵌终端」打开方式一起退役（见本路由 GET 分支的说明）。
    # 还在发这个键的旧页面（缓存未刷新）发过来也只是被忽略。
    if _tk:
        _save_config({**_load_config(), **_tk})
    # 截图全局热键（v2.3.12 设置页配置项）：值形如 'f1'/'ctrl+alt+a'/''（禁用）。
    # 先热替换注册（同步探测占用给前端即时反馈），成功才落 config。
    if "snip_hotkey" in data:
        import src.harness.snip as _snip
        val = str(data["snip_hotkey"] or "").strip().lower()
        ok, err = _snip.set_hotkey(val)
        if not ok:
            return jsonify({"ok": False, "err": err}), 400
        _save_config({**_load_config(), "snip_hotkey": val})
    # v3.5.310 可配置搜索快捷键：仅落 config（页面内 keydown 消费，前端
    # 热更新 window._HK），无系统级注册。白名单校验（复审 F4）：空串=禁用，
    # 否则 1-4 段小写字母数字以 + 相连——防直连 POST 塞 "win+f" 类脏值
    # （hkMatch 忽略未知修饰键，脏值会退化成裸键触发）
    _HK_RE = re.compile(r"^(|[a-z0-9]+(\+[a-z0-9]+){0,3})$")
    _hk_updates = {}
    for _hk_field in ("doc_search_hotkey", "notes_search_hotkey"):
        if _hk_field in data:
            _v = str(data[_hk_field] or "").strip().lower()
            if not _HK_RE.match(_v):
                return jsonify({"ok": False, "err": _hk_field + " 格式非法（形如 ctrl+f）"}), 400
            _hk_updates[_hk_field] = _v
    if _hk_updates:
        _save_config({**_load_config(), **_hk_updates})
    # a346：代码跳转快捷键（def=转定义 ref=查引用 sym=工作区符号
    # a336：back/fwd=导航历史后退/前进）——与搜索热键同法：仅落 config
    # （nav.js 页面内 keydown 消费+热应用）。
    # R21-3：主键白名单收紧（单字母/数字/f1-f12——录制框旧正则只锚首字符
    # 时 enter 等被落库，改键后该键无法输入）。
    # a336：方向键也合法（VSCode 的导航历史就是 Alt+←/→ 一类），但必须带
    # 修饰——裸方向键是编辑器/终端基础操作，落库会让整机输入瘫痪。
    # R21-6：写入加锁防并发丢更新
    if "nav_keys" in data and isinstance(data["nav_keys"], dict):
        import re as _re2
        nk = data["nav_keys"]
        _NK_KINDS = ("def", "ref", "sym", "fsym", "back", "fwd")   # S37-5：fsym 改键此前永不落盘
        _nk_out = {}
        for _nk_k in _NK_KINDS:
            _v = str(nk.get(_nk_k) or "").strip().lower()
            # a375R（审计 P3-2）：缺项要单独说「不能为空」，否则会落到主键
            # 校验处报「只支持字母/数字/F1-F12」，把调用方引向错误方向
            if not _v:
                return jsonify({"ok": False,
                                "err": "nav_keys.%s 不能为空" % _nk_k}), 400
            if not _HK_RE.match(_v):
                return jsonify({"ok": False,
                                "err": "nav_keys.%s 格式非法（形如 ctrl+t）" % _nk_k}), 400
            _segs = _v.split("+")
            _main = _segs[-1]
            if _re2.fullmatch(r"arrow(left|right|up|down)", _main):
                # a375R（审计 P2-7）：方向键只允许配给导航历史两项——配给
                # def/ref/sym 等于把「按词移动光标」抢成跳转（P1-1 同型）。
                if _nk_k not in ("back", "fwd"):
                    return jsonify({"ok": False,
                                    "err": "nav_keys.%s 方向键只可用于后退/前进"
                                           % _nk_k}), 400
                if len(_segs) < 2:
                    return jsonify({"ok": False,
                                    "err": "nav_keys.%s 方向键需搭配 Ctrl/Alt/Shift"
                                           % _nk_k}), 400
            elif not _re2.fullmatch(r"f([1-9]|1[0-2])|[a-z0-9]", _main):
                return jsonify({"ok": False,
                                "err": "nav_keys.%s 主键只支持 字母/数字/F1-F12/方向键"
                                       % _nk_k}), 400
            _nk_out[_nk_k] = _v
        if len(set(_nk_out.values())) != len(_NK_KINDS) or "" in _nk_out.values():
            return jsonify({"ok": False, "err": "跳转快捷键不能为空且互不冲突"}), 400
        with _nav_keys_lock:
            _save_config({**_load_config(), "nav_keys": _nk_out})
    # a357：CPU 优先提升——白名单档位 + 即时应用（含电源计划还原语义）
    if "boost" in data and isinstance(data["boost"], dict):
        from src.core import perf_boost as _pb
        lv = str(data["boost"].get("level") or "normal")
        if lv not in ("normal", "above_normal", "high"):
            return jsonify({"ok": False, "err": "boost.level 只认 normal/above_normal/high"}), 400
        pp = bool(data["boost"].get("power_plan"))
        _pb.apply(lv, pp)
        # R24-4（R21-6 同型：load→save 无锁丢更新）——并入 nav_keys 写锁
        #（同保护 /api/theme 的字段级并发写）
        with _nav_keys_lock:
            _save_config({**_load_config(), "boost": {"level": lv, "power_plan": pp}})
    if "custom_theme" in data and isinstance(data["custom_theme"], dict):
        # v2.25 自定义主题调色：键白名单 + 值格式校验（#rgb/#rrgggb、light 布尔），
        # 防 config 被塞脏数据（与 term_keys 白名单同思路）
        _CT_KEYS = {"bg-deep", "bg", "bg-panel", "bg-card", "bg-input", "border",
                    "fg", "fg-bright", "muted", "accent", "accent-2",
                    "term-bg", "term-fg"}
        ct = {}
        for k, v in data["custom_theme"].items():
            if k == "light":
                ct["light"] = bool(v)
            elif k in _CT_KEYS and isinstance(v, str) and \
                    re.fullmatch(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", v or ""):
                ct[k] = v.lower()
        _save_config({**_load_config(), "custom_theme": ct})
    theme = (data.get("theme") or "").strip()
    if theme:
        _save_config({**_load_config(), "theme": theme})
    # 风格维度（v4.1 桥接层 skins.css/skin.js）：与 theme 正交，字符集
    # 白名单防脏配置（合法 id 由前端 STYLES 表约束，后端不枚举——后续
    # 批次追加风格不用改这里）
    style = (data.get("style") or "").strip()
    if style and re.fullmatch(r"[a-z0-9-]{1,24}", style):
        _save_config({**_load_config(), "style": style})
    # a219：侧栏宽度记忆（180~1920 钳制防脏值）
    if "sidebar_w" in data:
        try:
            _w = int(data["sidebar_w"])
            if 180 <= _w <= 1920:
                _save_config({**_load_config(), "sidebar_w": _w})
        except (TypeError, ValueError):
            pass
    return jsonify({"ok": True, "theme": theme or _load_config().get("theme", "deepblue")})


# ============================================================
# 最近打开（SSH/串口/文件 快捷重开列表）
# ============================================================
# 存 config.json "recent" 键：[{type, key, label, ts, data{...}}...]，新→旧。
# key = 去重键（ssh:host:port:user / serial:COM3 / file:路径 / claude:session_id）；同 key 只留最新一条并置顶。


# ---- a507：Web 代理拆分至独立模块、a544：网页 tab 的注入脚本后端——二者
# 已随 net 域走插件挂载（src/net/plugin.py：web_proxy 的蓝图 + _setup 里的
# web_tabs.register(app)）。蓝图路由路径不变。----

# ---- a662 WebView2 页面心跳（日志 P0 盲区②：渲染进程崩溃/卡死）----
# 前端每 15s 上报一次；>60s 无心跳视为渲染进程异常（页面崩溃/挂死）。
# 纯内存，不落盘。进程自身退出时线程随之消失，不会误报。
_page_hb = {"last": 0.0, "t0": time.monotonic(), "warned": False}
_page_hb_lock = _threading.Lock()


@app.route("/api/open_url", methods=["POST"])
def api_open_url():
    """系统默认浏览器打开外部链接（v2.27.22）。WebView 内点链接若就地导航，
    整个工具被错误页替换（用户实锤：markdown linkify 把裸词 proxy.py 补成
    http://proxy.py，点击后 ERR_NAME_NOT_RESOLVED 占满窗口、无返回入口）。
    前端拦截一切 <a> 点击走这里，WebView 永不离开应用页面。只放行 http(s)。"""
    data = request.get_json(force=True, silent=True) or {}
    url = str(data.get("url") or "").strip()   # a238 P3：非字符串（数字/数组）原会 .strip() 崩 500
    if not (url.startswith("http://") or url.startswith("https://")):
        return jsonify({"ok": False, "err": "仅支持 http(s) 链接"}), 400
    try:
        import webbrowser
        webbrowser.open(url)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 400


@app.route("/api/page_heartbeat", methods=["POST"])
def api_page_heartbeat():
    import time as _t
    with _page_hb_lock:
        _page_hb["last"] = _t.monotonic()
        if _page_hb.get("warned"):
            _page_hb["warned"] = False
            try:
                from src.core import backend_log as _bl
                _bl.log("ui", "[webview] 页面心跳恢复")
            except Exception:
                pass
    return jsonify({"ok": True})


def _page_hb_watch():
    import time as _t
    while True:
        try:
            _t.sleep(30)
            gap = 0.0
            with _page_hb_lock:
                last = _page_hb["last"]
                # a668（审计 P2）：monotonic + 180s 阈值（托盘隐藏/睡眠时
                # Chromium 定时器节流到 ~60s，60s 阈值必误报）+ 只告警一次，
                # 心跳恢复时清 warned（不重复刷屏）。
                if (last > 0 and not _page_hb.get("warned")
                        and _t.monotonic() - last > 180):
                    gap = _t.monotonic() - last
                    _page_hb["warned"] = True
            if gap:
                from src.core import backend_log as _bl
                _bl.error("ui", "[webview] 页面心跳丢失 %.0f 秒（渲染进程可能崩溃/卡死）" % gap)
        except Exception:
            pass


_threading.Thread(target=_page_hb_watch, daemon=True).start()




# 前端性能计时上报（诊断启动慢）
_perf_last = {}
@app.route("/api/ai/perf", methods=["POST", "GET"])
def ai_perf():
    """前端上报页面加载各阶段耗时（ms）。GET 返回最近一次。"""
    global _perf_last
    if request.method == "GET":
        return jsonify({"ok": True, "perf": _perf_last})
    data = request.get_json(force=True, silent=True) or {}
    _perf_last = {**data, "ts": time.time()}
    return jsonify({"ok": True})


if not CLAUDE_OFFLOAD:
    pass   # a672：HikLink/额度端点已并入 lanzi 蓝图（上方已注册）
else:
    # ---- Claude worker 兜底重定向（307 保方法保 body）----
    # 前端已由 workerbase.js 直连 worker，这里只兜本机子进程（audit-hook /
    # ask-mcp 等沿用主端口地址的调用方）。worker 未就绪返回 503。
    _CW_METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]
    # claude_default 蓝图随 proxy 二期移驻 worker——它与 claude_setup 共享
    # /api/claude/ 前缀但分属两进程，不能整前缀转：精确枚举其端点+profiles
    # 一族子前缀（workerbase.js 的 PRE 同清单，两处必须同步改）
    _CW_CLAUDE_PATHS = ["/api/claude/api_config", "/api/claude/models_probe",
                        "/api/claude/settings_open", "/api/claude/provision"]

    @app.route("/api/harness", methods=_CW_METHODS)
    @app.route("/api/harness/<path:sub>", methods=_CW_METHODS)
    @app.route("/api/lanzi", methods=_CW_METHODS)
    @app.route("/api/lanzi/<path:sub>", methods=_CW_METHODS)
    @app.route("/api/proxy", methods=_CW_METHODS)
    @app.route("/api/proxy/<path:sub>", methods=_CW_METHODS)
    @app.route("/api/usage", methods=_CW_METHODS)
    @app.route("/api/usage/<path:sub>", methods=_CW_METHODS)
    @app.route("/api/claude/profiles", methods=_CW_METHODS)
    @app.route("/api/claude/profiles/<path:sub>", methods=_CW_METHODS)
    def claude_worker_relay(sub=""):
        if not WORKER_BASE:
            return jsonify({"ok": False, "err": "Claude 后端未就绪（worker 未启动）"}), 503
        tgt = WORKER_BASE + request.path
        if request.query_string:
            tgt += "?" + request.query_string.decode("latin-1")
        return redirect(tgt, code=307)

    # claude_default 的四个精确端点（与上面函数体同款,独立函数避免 Flask
    # 同 endpoint 多装饰器拼错）
    def _claude_default_relay():
        if not WORKER_BASE:
            return jsonify({"ok": False, "err": "Claude 后端未就绪（worker 未启动）"}), 503
        tgt = WORKER_BASE + request.path
        if request.query_string:
            tgt += "?" + request.query_string.decode("latin-1")
        return redirect(tgt, code=307)

    for _p in _CW_CLAUDE_PATHS:
        app.add_url_rule(_p, "claude_relay_" + _p.replace("/", "_"),
                         _claude_default_relay, methods=_CW_METHODS)

    @app.route("/api/worker_endpoint")
    def worker_endpoint():
        """前端/诊断用：worker 是否分离、基址是什么（workerbase.js 的对账口）。

        a669：offload 原来写死 True——CLAUDE_INLINE=1（未分离）时 base 永远
        是空串，启动壳的「等 worker 就绪」判据会白等到超时。如实回报本进程
        是否真的跑分离模式，前端据此决定要不要等。
        """
        return jsonify({"ok": True, "offload": bool(CLAUDE_OFFLOAD),
                        "base": WORKER_BASE})


if __name__ == "__main__":
    # 启动清理：idx/ 下超过 3 天未使用的索引文件（atime 由 _touch_idx 维护）
    try:
        from src.core.log_index import cleanup_stale_idx
        n = cleanup_stale_idx(3)
        if n:
            print(f"[idx] 已清理 {n} 个过期索引文件（3 天未使用）")
    except Exception:
        pass
    start_background()
    app.run(host="127.0.0.1", port=8765, threaded=True, debug=False,
            use_reloader=False, request_handler=QuietAccessHandler)
