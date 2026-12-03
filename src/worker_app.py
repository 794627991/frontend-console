# -*- coding: utf-8 -*-
"""Claude 子系统 worker 进程（进程隔离，用户定调「Claude 随便占，串口不能卡」）。

背景（v4.0.0 串口卡顿排查实锤，2026-10-22）：harness v4 feed 每 SSE 连接
30ms 一轮的 frames_after 投影、子代理 watcher 的周期 glob 扫描、会话事件
ingest，全部与串口终端同进程抢 GIL；叠加 pywebview 对 '*' 注册的
WebResourceRequested 拦截（页面每个请求都要过 WinForms UI 线程的 Python
回调），Claude 一跑多会话/代理转发，串口敲键回显实测冻结 10~20s（trace：
响应头批量憋 8.8s/20.1s 后同一毫秒放行；串口日志：回显整批迟到 16~43s）。

本进程承载全部 Claude 系重负载——同进程内随便烧，烧不到主进程的串口：
- harness 蓝图（会话 / v4 feed / 子代理 watcher，from src.harness.routes）
- HikLink 机器人（bot 依赖 harness 会话，随迁 /api/hiklink/* 状态/激活
  路由 + 重启自恢复；8766 webhook app 跟 bot 走）

主进程侧配合（src/server.py + src/main.py）：
- CLAUDE_INLINE=1 可回落旧单进程形态（排障通道），默认分离；
- 主进程不注册上述路由，留 307 兜底重定向（audit-hook 等本机子进程沿
  用原地址无感跟随）；
- 前端 web/js/workerbase.js 按 __HG_WORKER__ 基址把 /api/harness、
  /api/hiklink 的 fetch/EventSource 直连本进程（绕开主进程转发开销）。

生命周期（防孤儿三保险）：
- 父进程 atexit/退出链 terminate + 关 stdin；
- 本进程每 3s 用 OpenProcess 探活父 PID，父亡（含被强杀）即 os._exit；
- 端口优先复用上次值（前端 SSE 自动重连不换地址），占用则回退随机端口
  并在 WORKER_READY 里上报实际端口。

就绪协议：stdout 首行 `WORKER_READY {"port": N}`，父进程解析后回填
server.WORKER_BASE 并写 data_dir/claude_worker.json。
"""
import ctypes
import json
import logging
import os
import re
import sys
import threading
import time

# a558：worker 以进程入口运行（python -m src.worker_app）时标记合法 bot
# 宿主/代理承载；被测试导入（build_app，见 test_route_smoke）时不标记——
# 测试实例不得自启 bot/自动登录（SSO 锁号防线）。
# a561 审计 F1：冻结 worker（exe --claude-worker → main 分发以模块身份
# import 本文件，__main__ 门不触发）原靠父进程 env 继承——链路脆弱且
# 注释与事实不符。_spawn_cmd 对两种形态都注入 CLAUDE_WORKER_PORT，
# 以它为准
if __name__ == "__main__" or os.environ.get("CLAUDE_WORKER_PORT"):
    os.environ.setdefault("FC_APP_BOOT", "1")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

log = logging.getLogger("claude_worker")

# ---------------------------------------------------------------------------
# 父进程探活：父亡即自杀（防孤儿占端口/占内存——「只要不泄露」的兜底层）
# 双保险：①stdin 亲缘带（_stdin_bond，父进程握管道写端，父亡即 EOF，无
# PID 复用误判）②父 PID 周期探活（OpenProcess，兜 stdin 不可用的形态）
# ---------------------------------------------------------------------------
_STILL_ACTIVE = 259
_KERNEL32 = ctypes.windll.kernel32
# 对抗审修：显式原型——HANDLE 是 64 位，默认 c_int restype 会截断句柄
# （CloseHandle 拿到残句柄=关错对象的风险）
_KERNEL32.OpenProcess.restype = ctypes.c_void_p
_KERNEL32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
_KERNEL32.GetExitCodeProcess.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
_KERNEL32.CloseHandle.argtypes = [ctypes.c_void_p]


def _parent_alive(pid):
    """Windows 下探活指定 PID（PROCESS_QUERY_LIMITED_INFORMATION 足够）。"""
    if not pid or pid <= 0:
        return True   # 没约定父 PID：不自杀（手动调试场景）
    h = _KERNEL32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not _KERNEL32.GetExitCodeProcess(h, ctypes.byref(code)):
            return True   # 查不动：保守活着，交给 stdin 亲缘带兜底
        return code.value == _STILL_ACTIVE
    finally:
        _KERNEL32.CloseHandle(h)


def _suicide_with_rollback(reason):
    """父亡自杀前尽力回滚 base_url（a238 P2-3 第5轮A3）。
    worker 里活着 bili(18788)+重试代理(37349)——主进程被强杀后 os._exit 跳过
    一切清理，settings.json 的 ANTHROPIC_BASE_URL 仍指向死端口，外部终端跑
    claude 全部打死端口且无人提示。回滚是毫秒级文件写，失败也不挡自杀。"""
    try:
        from src.net.proxy import proxy_shutdown
        proxy_shutdown(force_rollback=True)
    except Exception:
        pass
    log.warning("%s，worker 自杀", reason)
    os._exit(0)


def _stdin_bond():
    """父进程亲缘带：stdin 管道写端在父进程手里，父亡（含被强杀）写端
    关闭 → 读到 EOF → 自杀。与 PID 探活互补：PID 复用骗不过 EOF。手动
    控制台跑时 stdin 是终端——读到行不退，EOF 才退（不误杀调试场景）。

    仅在被 manage_start 派生（CLAUDE_WORKER_PARENT_PID 在场=确有父进程
    持管）时由 main 启用；脱离终端/后台重定向（stdin=/dev/null 立即 EOF）
    的独立运行形态不启用——那种场景没有可失联的父，PID 探活（pid=0 不
    自杀）本就不约束。"""
    try:
        st = sys.stdin
        if st is None:
            try:
                st = open(0, "r", encoding="utf-8")
            except Exception:
                return   # 无 stdin 可依的异常形态：仅剩 PID 探活兜底
        while True:
            if not st.read(1):
                _suicide_with_rollback("stdin EOF（父进程已退出）")
    except Exception:
        pass   # 读失败不自杀：误杀比晚杀伤害大


def _parent_watchdog(pid):
    while True:
        time.sleep(3)
        try:
            if not _parent_alive(pid):
                _suicide_with_rollback("父进程 %d 已退出" % pid)
        except Exception:
            pass   # 探活自身异常不自杀：stdin 亲缘带兜底


# ---------------------------------------------------------------------------
# worker Flask 应用
# ---------------------------------------------------------------------------
def build_app():
    from flask import Flask, jsonify, request

    from src.core.registry import load_errors, mount_all

    app = Flask(__name__)
    # 二期（用户拍板「proxy 搬 worker 做掉，配置不常动」）：Claude proxy
    # 数据面+面板 API+用量统计+默认环境/凭据配置蓝图随迁——claude 流量的
    # json 解析/转发烧 worker 的 GIL，主进程只剩串口终端与轻量路由。
    # 全部功能域都走插件挂载（worker 角色）：src/harness/plugin.py 的 harness
    # （order=0，最先）、src/net/plugin.py 的 claude-proxy = proxy_bp + usage_bp、
    # src/harness/plugin.py 的 harness-config = claude_default_bp、src/lanzi/plugin.py
    # 的 lanzi（requires harness）。注册顺序与改造前逐项一致。
    mount_all(app, process="worker")
    # 坏掉的域（发现期或挂载期）被隔离跳过（其余照常）。worker 的日志走 stderr
    # 回传主进程进面板，所以 report_load_error 的 stderr 这一条在 worker 里就是用户可见的。
    for msg in load_errors():
        app.logger.error(msg)

    @app.route("/health")
    def health():
        return jsonify({"ok": True, "pid": os.getpid()})

    @app.route("/worker_shutdown", methods=["POST"])
    def worker_shutdown():
        """父进程退出链调用（manage_stop）：优雅收尾后自杀——先停 Claude
        proxy（停额度 worker/bili 压缩/重试代理+base_url 回滚直连，否则
        claude CLI 会连着一个死端口），再逐会话 kill_proc（杀 claude 进程
        + 清 peer 注册，防幽灵会话/孤儿 CLI）、停机器人，然后 os._exit。
        硬 terminate 是兜底不是首选（硬杀路径 base_url 不回滚，靠会话侧
        ensure_direct_if_proxy_down 下次启动自愈）。
        a681（退出 6s 实测优化）：响应立即返回（父进程 urlopen 毫秒级），
        收尾全部后台线程——会话 kill **并行**（每会话 proc.wait(2) 原串行
        2N 秒，并行后总窗 2.5s 封顶；各会话 proc/peer 独立，快照后无共享
        写）、bot 停止并入同一窗口、收尾完直接 os._exit（原 Timer(0.5)
        砍掉）。父进程 p.wait 等到本进程死 = base_url 回滚等收尾已完成，
        保序语义不变。"""
        def _fin():
            from src.lanzi import bot   # HikLink 机器人（worker 进程侧；见 lanzi/plugin.py）
            try:
                from src.net.proxy import proxy_shutdown
                proxy_shutdown()   # base_url 回滚=可靠性关键，保持最前串行
            except Exception:
                pass
            snaps = []
            try:
                from src.harness.consts import _sessions, _sessions_lock
                with _sessions_lock:
                    snaps = list(_sessions.values())
            except Exception:
                pass
            ths = []
            for s in snaps:
                def _k(s=s):
                    try:
                        s.kill_proc()
                    except Exception:
                        pass
                t = threading.Thread(target=_k, daemon=True)
                t.start()
                ths.append(t)
            try:
                t = threading.Thread(
                    target=lambda: bot.ensure_stopped(), daemon=True)
                t.start()
                ths.append(t)
            except Exception:
                pass
            for t in ths:
                t.join(timeout=2.5)
            os._exit(0)
        threading.Thread(target=_fin, daemon=True).start()
        return jsonify({"ok": True})

    # ---- CORS：只放行主进程页面来源（父进程注入的真实端口）+ 本 worker 自身 ----
    # 安全修复（a116 全审 P0）：原实现全站 `Access-Control-Allow-Origin: *`
    # ——浏览器里任一网页脚本都能跨源读 /api/claude/api_config（明文 token）、
    # 任意路径读 /api/harness/file、跨源驱动 /api/proxy/start|stop 与
    # /api/harness/send。worker 端口可扫描，改动前主进程无 CORS 头。
    # a117（用户实锤「重启后 Claude 面板全挂、会话列表空」）：a116 的白名单
    # **双死**——① _MAIN_ORIGIN 硬编码 8765，而主进程端口每次启动动态随机
    #（实测 63382/61580 各不相同）恒不命中；② _base 在 worker 进程内从未
    # 初始化（只有父进程侧 manage_start 会设它，worker 侧恒空串）恒不命中。
    # 白名单两条全死=零放行=合法主页面也被全拦（sessions 拉不到=「会话
    # 没了」假象，数据无损）。修：主来源改吃父进程注入的
    # CLAUDE_WORKER_MAIN_ORIGIN（manage_start 在主进程 write_endpoint(port)
    # 之后调用，真实端口在手）；worker 侧 main() 绑定后回填全局 _base。
    # 维持 MAJOR-6 安全判定：**不**放宽为「任意 loopback 端口」——本机
    # 恶意网页（http://127.0.0.1:9999 之类）依旧全拦，白名单精确到
    # 主页面来源 + worker 自身两个；无 Origin（同源/服务端调用）不设头
    _MAIN_ORIGIN = (os.environ.get("CLAUDE_WORKER_MAIN_ORIGIN") or "").strip()

    # 允许的来源集合（before_request 与 CORS 共用，两处必须一致——只松一边
    # 等于没修）。主机名等价变体（127.0.0.1/localhost/[::1]）放行、**端口
    # 精确不变**：既不误杀 localhost 打开的页面，也不放开本机任意网页。
    from urllib.parse import urlsplit as _urlsplit

    def _origin_variants(origin):
        o = (origin or "").strip().rstrip("/")
        if not o:
            return set()
        try:
            sp = _urlsplit(o)
        except Exception:
            return {o}
        if not sp.hostname:
            return {o}
        port = (":%d" % sp.port) if sp.port else ""
        out = {o}
        for h in ("127.0.0.1", "localhost", "[::1]"):
            out.add("%s://%s%s" % (sp.scheme, h, port))
        return out

    def _origin_allowed(origin):
        o = (origin or "").strip().rstrip("/")
        if not o:
            return False
        for src in (_MAIN_ORIGIN, _base):
            if src and o in _origin_variants(src):
                return True
        return False

    @app.before_request
    def _guard_host():
        """全站 Host 收口（对齐主进程 server.py 的 _guard_local_origin）。

        此前只有 /api/hiklink/credentials 自己校验，其余端点在 worker 形态下
        没有防线：/api/hiklink/status 现在回传明文 App Secret，DNS rebinding
        （evil.com 重绑到 127.0.0.1:worker端口）后同源 GET 即可读出密钥。

        写操作另校 Origin，**只放行精确来源**：主页面来源、worker 自身、
        以及它们的主机名等价变体（127.0.0.1 ↔ localhost ↔ [::1]，端口不变）。
        绝不放开「任意 loopback 端口」——那会让本机任意网页（127.0.0.1:9999）
        跨源驱动 harness/send、改 api_config（a116 既定安全判定）。
        """
        host = (request.host or "").strip()
        if not _LOCAL_HOST_RE.match(host):
            return jsonify({"ok": False, "msg": "forbidden host"}), 403
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            origin = (request.headers.get("Origin") or "").strip().rstrip("/")
            if origin and not _origin_allowed(origin):
                return jsonify({"ok": False, "msg": "forbidden origin"}), 403
        return None

    @app.after_request
    def _cors(resp):
        # 与 _guard_host 共用同一套放行集合：只松 before_request 不松 CORS
        # 等于没修——localhost 打开的页面在预检阶段就拿不到 ACAO
        origin = (request.headers.get("Origin") or "").strip()
        if origin and _origin_allowed(origin.rstrip("/")):
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Vary"] = "Origin"
            resp.headers["Access-Control-Allow-Methods"] = \
                "GET, POST, PUT, DELETE, PATCH, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "*"
        return resp

    return app


def _bot_restore():
    """机器人重启自恢复（自 server.py start_background 随迁，逻辑同款）。"""
    time.sleep(8)   # 让端口/网络就绪，避开启动高峰
    try:
        from src.lanzi import bot as hb
        # 机器人只认凭证登录（SSO 自动注册已退役）：没有 app_id/app_secret
        # 就不要去调 ensure_started，否则每次开机刷一行「启动自恢复失败」
        if hb.is_manual_mode():
            ok, msg = hb.ensure_started()
            log.info("启动自恢复机器人: %s (%s)", "成功" if ok else "失败", msg)
    except Exception as e:
        log.warning("启动自恢复机器人异常: %s", e)


def main():
    # 日志落 data_dir（worker 无控制台；stdout 只走就绪协议，防污染解析）
    from src.app_state import DATA_DIR
    os.makedirs(DATA_DIR, exist_ok=True)
    _fmt = "%(asctime)s %(levelname)s %(name)s %(message)s"
    logging.basicConfig(
        level=logging.INFO,
        format=_fmt,
        filename=os.path.join(DATA_DIR, "claude_worker.log"),
        filemode="a", encoding="utf-8")
    # a627（用户令「harness 的错误/调试信息也放 log 系统，性能必须保障」）：
    # harness 全模块走标准 logging（session/routes/v4hub/bridges...），但此前
    # 只有文件通道——主进程日志面板看不到。加 stderr 流 handler：worker 的
    # stderr=PARENT 管道（stderr=STDOUT）→ 主进程排空线程（worker_app.py
    # manage 侧逐行 logging 回传）→ logging 桥 → 主进程 backend_log 面板。
    # 性能：①频次审计过——harness 无 per-token/per-tool 日志点（session.py
    # 1 处/routes.py 1 处，事件级）；②管道 write 是 µs 级 syscall 且排空在
    # 独立线程异步消化，不阻塞 worker 主流程；③同格式双 handler（文件+回传）。
    # 终审 P3（存疑项收口）：打包 windowed 下 sys.stderr 可能为 None——
    # StreamHandler(None) 每次 emit 静默 AttributeError，回传链无声失效
    if sys.stderr is not None:
        _stream_h = logging.StreamHandler(sys.stderr)
        _stream_h.setFormatter(logging.Formatter(_fmt))
        logging.getLogger().addHandler(_stream_h)
    # werkzeug 访问日志降噪（SSE 心跳每 15s 一条，量大无信息）
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    # 日志审计盲区#2（2026-11-17）：worker 未装全局异常钩子——worker 进程
    # 崩溃只留 data_dir 文件日志且 crash 不回传主进程面板。
    # a635（对抗审计 P1-3）：a624 只装了 logging 桥 + excepthook，**没装流
    # 接管**——backend_log.log()/exception() 是直接写内存环形缓冲的，不产生
    # 任何 stderr 字节，主进程排空线程读不到 → worker 崩溃时面板仍是空的，
    # 与修复前无差别。这里补 install()：接管后 log() 与 traceback 才真正
    # 落到 stderr=PARENT 管道，由主进程 _drain 回传。
    # 注意顺序：basicConfig(filename=...) 之上再加 stderr handler 已在本函数
    # 前半段完成；install() 只包 sys.stdout/sys.stderr，不影响文件日志。
    try:
        from src.core import backend_log as _bl
        _bl.install()
        _bl.install_logging_bridge(logging.INFO)
        _bl.install_excepthooks()
        _bl.log("worker", "worker 日志链已装（流接管+excepthook+logging 桥）"
                " installed=%s" % _bl.installed())
        # 终审 P2-5：harness 版本落 config（主进程 boot 行不 import harness，
        # 读此缓存）
        try:
            from src.harness.version import HARNESS_VERSION as _HV
            from src.app_state import _load_config as _lc, _save_config as _sc
            _cfg = _lc()
            if _cfg.get("harness_version") != _HV:
                _cfg["harness_version"] = _HV
                _sc(_cfg)
        except Exception:
            pass
    except Exception:
        pass

    app = build_app()
    # worker 身份标记：proxy 的托盘 tooltip 线程等主进程专属集成据此跳过
    os.environ["CLAUDE_WORKER"] = "1"
    # Claude Proxy 模块初始化（额度 worker/bili stats；不自动启动代理）
    try:
        from src.net.proxy import proxy_module_init
        proxy_module_init()
    except Exception as e:
        log.warning("proxy_module_init 失败: %s", e)
    threading.Thread(target=_bot_restore, daemon=True,
                     name="hiklink-bot-restore").start()
    # a602：凭据镜像也必须在本进程启动——bot / lanz 凭据 / 代理状态都由
    # worker 写，主进程的钩子表看不到这里的写入（此前镜像永远停在启动快照，
    # 升级恢复出来的是旧 app_secret）。两进程写同一 home 目录靠唯一 tmp 名
    # + 内容校验兜住，不会互相踩。
    try:
        from src.sys.cred_mirror import start as _cm_start
        _cm_start()
    except Exception as e:
        log.warning("凭据镜像启动失败: %s", e)
    # 子代理 watcher 预热（不预热也能被会话 lifecycle 懒拉起，这里只是
    # 让 worker 一活就具备 sub feed 服务能力）
    try:
        from src.harness.subagent_watch import ensure_started as _sw
        _sw()
    except Exception:
        pass

    from werkzeug.serving import make_server
    prefer = int(os.environ.get("CLAUDE_WORKER_PORT") or 0)
    port = prefer
    for _try in range(2):
        try:
            srv = make_server("127.0.0.1", port, app, threaded=True)
            break
        except OSError:
            if _try == 0 and prefer:
                port = 0   # 期望端口被占（上次 worker 还没死透）→ 随机
                continue
            raise
    actual = srv.server_port
    # a117：worker 侧回填自身来源（_cors 白名单第二条此前恒空串——模块级
    # _base 只有父进程侧 manage_start 会设，worker 进程内从未初始化）
    global _base
    _base = "http://127.0.0.1:%d" % actual

    parent_pid = int(os.environ.get("CLAUDE_WORKER_PARENT_PID") or 0)
    if parent_pid > 0:
        # 有父（manage_start 派生）：stdin 亲缘带上岗（父亡即 EOF 即自杀）
        threading.Thread(target=_stdin_bond, daemon=True,
                         name="stdin-bond").start()
    threading.Thread(target=_parent_watchdog, args=(parent_pid,),
                     daemon=True, name="parent-watchdog").start()
    # 心跳文件（2026-12-01）：给主进程区分「真挂死」与「探活客户端坏了」
    threading.Thread(target=_heartbeat_loop, daemon=True,
                     name="worker-heartbeat").start()

    # 就绪协议必须走**原始** stdout——install() 已把它包成 _TeeStream
    # （TeeStream 会透传给原流，但显式取原始引用更稳，避免将来 TeeStream
    # 做缓冲导致握手行被延迟）。
    try:
        from src.core import backend_log as _blrdy
        _rdy_out = _blrdy._orig_stdout or sys.stdout
    except Exception:
        _rdy_out = sys.stdout
    _rdy_out.write("WORKER_READY %s\n" % json.dumps(
        {"port": actual, "pid": os.getpid()}))
    _rdy_out.flush()
    log.info("worker 就绪 port=%s pid=%s prefer=%s", actual, os.getpid(), prefer)
    srv.serve_forever()


# ---------------------------------------------------------------------------
# 父进程侧管理（dev/打包 两形态拉起、就绪握手、崩溃/挂死重启、退出回收）
# ---------------------------------------------------------------------------
_proc = None
_stop = threading.Event()
_base = ""
# 与主进程 server.py 的 _LOCAL_HOST_RE 同款：全站 Host 收口用（见 _guard_host）
# 注：**不要**再引入「任意 loopback 端口」的 Origin 正则——那会放开本机任意
# 网页对 worker 的跨源写面（a116 既定安全判定）。来源白名单见 _origin_allowed
_LOCAL_HOST_RE = re.compile(
    r"^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.I)
_MAIN_PORT = 0            # a117：主进程服务端口（CORS 白名单注入用；manage_start 传入）
_last_port = 0            # 最近一次实际端口（respawn 期望值跟随 fallback）
_hung = 0                 # 连续 health 探活失败计数（挂死检测）
_hb_episodes = 0          # 「6 连败但心跳新鲜」已发生几轮（审计 P1：心跳只做有限宽限）
_lock = threading.Lock()
# a668：首次拉起改为后台线程——主线程原来 join 等 READY 握手（实测 1140ms）
# 才继续开窗，这段时间用户盯着空白桌面。异步后主线程立即往下走开窗。
_initial_done = threading.Event()


def _spawn_cmd(prefer_port):
    env = dict(os.environ)
    env["CLAUDE_WORKER_PORT"] = str(prefer_port)
    env["CLAUDE_WORKER_PARENT_PID"] = str(os.getpid())
    # a643（用户实锤日志乱码）：worker 的 stdout 中文按系统默认编码（中文
    # Windows = GBK）写出，而父进程按 UTF-8 decode(errors="replace") →
    # 每条中文日志都变成一串替代符方块。子进程强制 UTF-8 输出，两端对齐。
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # a117：主页面真实来源随拉起注入（主进程端口动态随机，硬编码必死）
    if _MAIN_PORT:
        env["CLAUDE_WORKER_MAIN_ORIGIN"] = "http://127.0.0.1:%d" % _MAIN_PORT
    # 网页转 PDF 的令牌、内置技能的同步状态：真源在主进程，worker 经内部通道
    # 送过来（/api/doc/page/bridge）。每次拉起换一把随机密钥，主进程只留在
    # 自己的内存里（doc_store），不进环境变量；worker 那边构造 AI 子进程的
    # 环境时必须把它剔掉（harness/session.py）。见 src/doc_api.py 文件头
    # 「进程拓扑」
    import secrets as _secrets
    env["FC_INTERNAL_SECRET"] = _secrets.token_hex(32)
    try:
        from src.doc import doc_store as _ds
        _ds.set_internal_secret(env["FC_INTERNAL_SECRET"])
    except Exception:
        pass
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--claude-worker"]
        cwd = None
    else:
        cmd = [sys.executable, "-u", "-m", "src.worker_app"]
        cwd = _ROOT
    return cmd, env, cwd


def _write_endpoint(port, pid):
    try:
        from src.app_state import DATA_DIR
        with open(os.path.join(DATA_DIR, "claude_worker.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"pid": pid or 0, "port": port}, f)
    except Exception:
        pass


def _apply_base(port, pid):
    global _base
    _base = "http://127.0.0.1:%d" % port
    try:
        from src import server as _srv
        _srv.WORKER_BASE = _base   # index 注入 + 307 兜底重定向用
    except Exception:
        pass
    _write_endpoint(port, pid)


def _decode_worker_line(raw):
    """worker 输出行解码（a643）。子进程已强制 UTF-8（见 _spawn_cmd），
    但升级残留的旧 worker 进程仍可能按 GBK 写——先严格 UTF-8，失败再
    GBK，最后才 replace，保证中文不变成方块。"""
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _spawn_once(prefer_port, ready_timeout=25):
    """拉起一个 worker 实例并等 WORKER_READY。返回 (proc, port) 或抛异常。"""
    import subprocess
    cmd, env, cwd = _spawn_cmd(prefer_port)
    flags = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, env=env, cwd=cwd,
                         creationflags=flags)
    # readline 在无输出时会无限阻塞——放后台线程读，主线程限时 join，
    # 超时（worker 卡死/静默）杀进程按失败处理，不拖启动
    got = {}

    def _wait_ready():
        while True:
            line = p.stdout.readline()
            if not line:
                got["eof"] = True
                return
            s = _decode_worker_line(line).strip()
            if s.startswith("WORKER_READY"):
                try:
                    got["port"] = json.loads(s[len("WORKER_READY"):]).get("port")
                except Exception:
                    pass
                return

    th = threading.Thread(target=_wait_ready, daemon=True)
    th.start()
    th.join(ready_timeout)
    if "port" not in got:
        try:
            p.kill()
        except Exception:
            pass
        raise RuntimeError("worker 就绪握手超时（%ss）" % ready_timeout)
    port = got["port"]
    # 常驻排空线程：不排空 stdout 管道写满会卡死 worker（泄漏面）。
    # 终审 P2-3：按行内容定级（ERROR/Traceback → error）——worker 的错误行
    # 回传后在「仅错误」过滤视图可见，不再恒 info 隐形；除重试防静默死亡
    # （一次异常即 pass=管道满后 worker 所有 logging 写阻塞=假死无日志）
    def _drain():
        _retry = 0
        while True:
            try:
                for ln in p.stdout:
                    _txt = _decode_worker_line(ln).rstrip()
                    logging.getLogger("claude_worker.stdout").log(
                        40 if ("ERROR" in _txt or "Traceback" in _txt) else 20,
                        _txt)
                # a635（对抗审计 P1-4）：管道 EOF = worker 进程已退出，循环
                # 必须结束。原来 for 正常遍历完走不到 except，_retry 恒 0，
                # `while True` 永不退出——每次 watchdog 重启泄漏一个 5Hz
                # 空转线程。保留「异常重试」只针对真正的读错误。
                return
            except Exception as _e:
                _retry += 1
                if _retry > 3:
                    return   # 连续 3 次失败放弃（管道毁——极端兜底）
                time.sleep(0.2)
    threading.Thread(target=_drain, daemon=True).start()
    return p, port


def _http_quick(method, base, path, timeout, body=None):
    """用 http.client 直连打 worker（不经 urllib 的全局 opener / 代理环境层）。

    2026-12-01 对抗审计 P2：探活修成直连后，退出链（manage_stop / manage_restart）
    仍走 urllib——若 2026-12-01 那次的根因确实在环境层，退出链会以同一方式坏掉：
    /worker_shutdown 收不到就硬杀（跳过 base_url 回滚与会话收尾）、收尾阶段的
    /health 分流也会反向选择。三处统一走这里。返回响应体（截断），异常向上抛。"""
    from urllib.parse import urlsplit
    import http.client
    u = urlsplit(base + path)
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        conn.request(method, path, body=body, headers=headers)
        return conn.getresponse().read(65536)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _health_ok():
    """worker /health 探活（挂死检测：GIL 死锁但进程活着时 poll() 恒活）。

    2026-12-01 用户机器实锤（探活误报连环杀）：连续 6 次探活失败、每 90 秒把
    健康的 worker 杀一遍重启（会话反复中断、ask 卡片成孤儿），而**同一时刻**
    从其他进程 curl / urllib 请求同一个 `/health` 都是 1~20ms 返回 200。
    原实现用 urllib.request.urlopen：异常被静默吞掉，看不到为什么失败；
    且 urlopen 会经过全局 opener / 代理等环境层。改成 http.client 直连
    （只要 host:port 的裸 TCP+HTTP，不经任何环境层），失败时**记一行异常
    与耗时**——下一步排查靠它取证。

    a663：2s 太激进——会话生成/压缩重活时 worker 偶发 2s 内无响应，
    曾被误判挂死连杀重启，直接切断正在输出的回复（用户实锤）。保持 5s。
    """
    b = _base
    if not b:
        return True
    import time as _time
    t0 = _time.time()
    conn = None
    try:
        from urllib.parse import urlsplit
        u = urlsplit(b + "/health")
        import http.client
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=5)
        conn.request("GET", "/health")
        r = conn.getresponse()
        body = r.read(4096)
        if r.status != 200:
            # 「连上了、有响应、但不是 200」也是失败——原来这条分支无任何记录
            logging.getLogger("claude_worker").warning(
                "worker health 非 200（%.1fs，%s）：status=%s body=%r",
                _time.time() - t0, b, r.status, body[:120])
            return False
        return True
    except Exception as e:
        logging.getLogger("claude_worker").warning(
            "worker health 请求异常（%.1fs，%s）：%s: %s",
            _time.time() - t0, b, type(e).__name__, e)
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _heartbeat_path():
    """worker 心跳文件（主进程与 worker 共享 DATA_DIR；同一模块两进程共用）。"""
    try:
        from src.app_state import DATA_DIR
        return os.path.join(DATA_DIR, "claude_worker.heartbeat")
    except Exception:
        return ""


_HEARTBEAT_EVERY = 10.0      # worker 写心跳的间隔（秒）
_HEARTBEAT_MAX_AGE = 35.0    # 主进程认定心跳「新鲜」的上限：10s × 3 + 余量


def _heartbeat_loop():
    """worker 侧的守护线程：每 10 秒原子写一次心跳文件。

    2026-12-01 用户机器实锤（探活误报连环杀）：主进程的探活请求连续失败，
    而同一 worker 对其他客户端（浏览器、curl、其他 Python 进程）完全正常，
    90 秒后健康 worker 被反复杀掉重启、会话连环中断。心跳由 **worker 自己
    的线程写文件**——GIL 死锁时连它一起停，所以主进程能据此区分「worker 真
    挂死」与「探活客户端自己坏了」。"""
    p = _heartbeat_path()
    if not p:
        logging.getLogger("claude_worker").warning(
            "worker 心跳：拿不到 DATA_DIR——心跳保护将静默失效（退回纯探活判据）")
        return
    fails = 0
    last_warn = 0.0
    while True:
        try:
            tmp = p + ".tmp%d" % os.getpid()
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": time.time(), "pid": os.getpid()}, f)
            # 高频小文件：沿用 replace_retry 的默认短重试（不给 budget）。原来失败后
            # 还会裸调 os.replace 再试一次——重试都失败时它必然也失败，删掉
            from src import app_state as _st
            _st.replace_retry(tmp, p)
            if fails:
                logging.getLogger("claude_worker").info(
                    "worker 心跳恢复写入（此前连续失败 %d 次）", fails)
                fails = 0
        except Exception as e:
            fails += 1
            now = time.time()
            # 失败必须可见（审计 P2）：磁盘满/被杀软锁/目录只读时心跳静默失效，
            # 主进程会把「读不到心跳」当成挂死嫌疑。限频 60 秒最多一条。
            if now - last_warn >= 60:
                last_warn = now
                logging.getLogger("claude_worker").warning(
                    "worker 心跳写入失败（连续 %d 次，%s）：%s: %s",
                    fails, p, type(e).__name__, e)
        time.sleep(_HEARTBEAT_EVERY)


def _heartbeat_fresh(max_age=_HEARTBEAT_MAX_AGE):
    """主进程侧：worker 心跳是否新鲜且属于当前 worker 进程。

    心跳过期（或读不到 / 解析失败）才说明 worker 可能真挂死；心跳新鲜而探活
    失败，说明问题在探活客户端，**不要重启 worker**。pid 校验防残留旧文件的
    误判（每次重启都是新进程写新心跳）。"""
    p = _heartbeat_path()
    if not p:
        return False
    try:
        with open(p, "r", encoding="utf-8") as f:
            hb = json.load(f)
        ts = float(hb.get("ts") or 0)
        pid = int(hb.get("pid") or 0)
    except Exception:
        return False
    if ts <= 0:
        return False
    with _lock:
        p0 = _proc
    if p0 is not None and pid != p0.pid:
        return False        # 残留的旧 worker 心跳或缺少 pid
    return (time.time() - ts) <= max_age


def _heartbeat_fresh_retry():
    """判死前复核心跳：2-3 次小重试（Windows 共享模式/杀软瞬时锁会导致单次读失败，
    单次采样会把健康 worker 杀掉——审计 P2）。任一成功即视为新鲜。"""
    for i in range(3):
        if _heartbeat_fresh():
            return True
        if i < 2:
            time.sleep(0.2)
    return False


def _hung_should_restart(hung, hb_fresh, episodes=0):
    """探活连续失败到阈值后是否重启 worker（纯函数，测试直接测行为）。

    **心跳新鲜 = worker 活着 → 暂不重启**（哪怕探活 6 连败）。真正的 GIL
    挂死会让心跳一起停，恢复重启语义。
    **但只宽限有限轮次**（对抗审计 P1，2026-12-01）：心跳线程证明的是
    「解释器调度没冻死」，/health 还要经过 WSGI accept/线程创建/分发——
    「HTTP 层挂死、心跳照写」的坏状态若无上限就永不自愈。同一进程连续
    第 3 次「6 连败 + 心跳新鲜」照常重启（episodes 由调用方累计，重启/恢复
    正常时清零）。"""
    return hung >= 6 and (not hb_fresh or episodes >= 2)


def _supervisor(prefer_port):
    """监护：进程死(poll)/挂死(health 连败)→指数退避重启。

    对抗审修（锁纪律）：spawn 全程在锁外（握手最长 25s，持锁会堵死
    manage_stop/退出链——实测风险：关工具卡半分钟）；spawn 完成后锁内
    复查 _stop，已停则就地处决新子进程（不留「停止后又复活」的孤儿）。
    期望端口跟随最近实际端口（fallback 换过口后续 respawn 不再死磕旧口）。"""
    global _proc, _last_port, _hung, _hb_episodes
    backoff = 2.0
    tick = 0
    while not _stop.is_set():
        _stop.wait(5)
        if _stop.is_set():
            return
        tick += 1
        with _lock:
            p = _proc
        if p is not None and p.poll() is None:
            restart = False
            # P1-5 修复（a116）：计数清零必须在「本次确实做了 health 检查
            # 且成功」时发生。原 `if tick%3==0 and not health: ++ else: =0`
            # ——两次检查之间必有两个非 %3 的 tick 走 else 清零，计数永远
            # 到不了 2（逐 tick 模拟 60 次恒失败反证：触发点为空集），
            # worker GIL 挂死（进程活着 poll 恒 None）时永不重启。
            if tick % 3 == 0:
                if not _health_ok():
                    _hung += 1
                    logging.getLogger("claude_worker").warning(
                        "worker health 探活失败 %d/6（6 连败后核对心跳；心跳新鲜先宽限 2 轮，第 3 轮仍会重启）",
                        _hung)
                    # a664：失败代价是掐断所有会话，必须保守——6 连败≈90s
                    # 完全不响应才重启；繁忙/压缩/长流导致的短时无响应只告警。
                    # 2026-12-01：6 连败也不再直接杀——先看 worker 心跳文件
                    # （由 worker 自己的线程写；GIL 死锁时会一起停）。心跳新鲜
                    # = worker 活着、是探活客户端坏了，重启只会连环误杀健康
                    # 会话。心跳过期/读不到才按挂死处理。
                    # 审计 P1（同日）：心跳只当**有限宽限**，不是永久否决——
                    # 「解释器活、HTTP 服务已不可用」（accept/分发层卡死、线程
                    # 资源耗尽）时心跳照写而 /health 全超时，若无上限就永远
                    # 不自愈了。前 2 次心跳新鲜 → 不重启（30 分钟前的误杀形态
                    # 留足观察）；同一进程连续第 3 次 → 照常重启并记录两种信号。
                    hb = _heartbeat_fresh_retry() if _hung >= 6 else True
                    if _hung_should_restart(_hung, hb, _hb_episodes):
                        logging.getLogger("claude_worker").warning(
                            "worker 探活连续失败 %d 次，准备重启（heartbeat=%s, episodes=%d/2, pid=%s）",
                            _hung, "新鲜但宽限用尽" if hb else "过期或不可读",
                            _hb_episodes, getattr(p, "pid", None))
                        try:
                            p.kill()
                        except Exception:
                            pass
                        restart = True
                    elif _hung >= 6:
                        _hb_episodes += 1
                        logging.getLogger("claude_worker").warning(
                            "探活已连续失败 %d 次，但 worker 心跳新鲜（%s）——"
                            "按「探活客户端异常」处理，暂不重启（第 %d/3 次结论；"
                            "第 3 次起仍会重启，防 HTTP 层挂死永不自愈）",
                            _hung, _heartbeat_path(), _hb_episodes)
                        _hung = 0     # 重新累计，避免每 15s 重复刷同一条
                else:
                    _hung = 0
                    _hb_episodes = 0   # 探活恢复正常：宽限计数一并复位
            if not restart:
                backoff = 2.0
                continue
        # 进程死(poll)或挂死(health 连败)→ 新一代 worker 一律以零计数起步，
        # 防止上一代的自然死亡把 _hung / _hb_episodes 遗留给健康的新进程
        _hung = 0
        _hb_episodes = 0
        # 退避等待后锁外重启
        _stop.wait(backoff)
        if _stop.is_set():
            return
        try:
            p2, port = _spawn_once(_last_port or prefer_port)
            with _lock:
                if _stop.is_set():
                    try:
                        p2.kill()
                    except Exception:
                        pass
                    return
                _proc = p2
            _apply_base(port, p2.pid)
            _last_port = port
            backoff = min(backoff * 2, 30.0)
            logging.getLogger("claude_worker").warning(
                "worker 已重启 port=%s pid=%s", port, p2.pid)
        except Exception as e:
            logging.getLogger("claude_worker").warning("worker 重启失败: %s", e)
            # a238 P3-4：失败同样增长退避——原仅成功路径翻倍，失败时 backoff
            # 恒 2s → 每 ~7s 一次真实进程生灭循环（Popen+25s 等待）常驻 churn
            backoff = min(backoff * 2, 30.0)


def manage_start(prefer_port=0, main_port=0, blocking=False):
    """主进程开窗前调用：拉起 worker 并进入监护。失败不抛（终端优先）。
    main_port（a117）：主进程服务端口——worker CORS 白名单的注入源（主页面
    来源动态随机，硬编码必拦；调用点在 write_endpoint(port) 之后端口在手）。

    a668（启动优化）：默认**异步**拉起——Popen + READY 握手（实测 1140ms）
    跑在后台线程，主线程立即返回去开窗，用户不用盯着空白桌面等 worker。
    握手完成前 /api/harness、/api/hiklink 族由 server.py 的 307 兜底转发
    （WORKER_BASE 为空时返回 503，前端 workerbase.js 早已按「未就绪」处理）。
    blocking=True 保留同步语义（诊断/测试用）。
    """
    global _proc, _last_port, _MAIN_PORT
    if main_port:
        _MAIN_PORT = main_port
    if os.environ.get("CLAUDE_INLINE") == "1":
        return
    try:
        import socket
        if not prefer_port:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            prefer_port = s.getsockname()[1]
            s.close()
        _initial_done.clear()

        def _bring_up():
            # a668 修复：这三个名字必须显式 global——嵌套函数里裸赋值只会
            # 创建局部变量，模块级 _proc 永远是 None。supervisor 第一轮
            # （5s 后）读到 _proc is None 就判「进程死了」，又拉起第二个
            # worker：13344 与 19792 同时活着，后者被机器人单飞锁拦下，
            # 端口/代理/会话状态全部分裂。
            global _proc, _last_port
            try:
                p, port = _spawn_once(prefer_port)
                with _lock:
                    if _stop.is_set():
                        # 握手期间已经要求退出：就地回收，不留孤儿
                        try:
                            p.kill()
                        except Exception:
                            pass
                        return
                    _proc = p
                _last_port = port
                _apply_base(port, p.pid)
                threading.Thread(target=_supervisor, args=(prefer_port,),
                                 daemon=True,
                                 name="claude-worker-supervisor").start()
            except Exception as e:
                logging.getLogger("claude_worker").warning(
                    "worker 拉起失败（Claude 对话功能将不可用，串口不受影响）: %s", e)
            finally:
                _initial_done.set()

        import atexit
        atexit.register(manage_stop)
        th = threading.Thread(target=_bring_up, daemon=True,
                              name="claude-worker-bringup")
        th.start()
        if blocking:
            th.join(30)
    except Exception as e:
        logging.getLogger("claude_worker").warning(
            "worker 拉起失败（Claude 面板将不可用，串口不受影响）: %s", e)


def manage_restart():
    """数据目录迁移后让 worker 重新绑定路径（2026-11-23 评审修复 A）。

    背景：harness / lanzi / proxy / claude_default 的蓝图和凭据写端都在本
    worker 进程，路径常量是按值导入的——主进程迁移函数里的补绑够不到这里。
    迁移前 worker 一直读写旧数据目录，而旧目录迁移完就被删：迁移后到重启
    之间新写入落回（被删后重建的）旧路径，重启后读到的是新目录里迁移时刻
    的快照，这段时间的改动静默回退。

    做法：只让 worker 进程**优雅退出**，不碰 _stop / _proc。supervisor 的
    既有重拉路径（poll 发现死亡 → 退避 → _spawn_once → _apply_base）会拉
    起新进程，新进程启动时读 config 自然绑到新数据目录。
    为什么不走 manage_stop()+manage_start()：_stop 置位后从不清除，旧
    supervisor 线程也没有退出同步——硬清有「旧 supervisor 复活 + 新 bringup
    双拉」的风险（a668 修过的事故形态）。

    代价（调用方需告知用户）：进行中的 AI 会话被收尾、代理短暂中断后按
    autostart 记忆恢复、机器人重连；重拉最坏约 8s（supervisor 5s 巡检 +
    2s 退避 + 握手），期间 harness 请求走既有的 503「未就绪」。

    返回 "restarted"（已退出，等 supervisor 重拉）/ "inline"（单进程形态，
    路径补绑已在主进程生效，无需重启）/ "not_running"（worker 本来就不在
    跑，多半正处于重拉途中——调用方应提示用户重启工具兜底）。"""
    if os.environ.get("CLAUDE_INLINE") == "1":
        return "inline"
    with _lock:
        p = _proc
    if p is None or p.poll() is not None:
        return "not_running"
    base = _base
    _log = logging.getLogger("claude_worker")
    try:
        if base:
            # 同 manage_stop：POST（不是 GET）才触发 /worker_shutdown 的
            # 优雅收尾——base_url 回滚、逐会话 kill、停 bot。走 _http_quick
            # 直连（审计 P2：与探活同款，不经 urllib 环境层）
            _http_quick("POST", base, "/worker_shutdown", 3, body=b"{}")
        try:
            p.wait(timeout=3)       # 收尾并行、2.5s 封顶；给 3s 余量
        except Exception:
            pass
        if p.poll() is None:
            p.kill()                # 仍不退：硬杀兜底，supervisor 照样重拉
    except Exception as e:
        try:
            p.kill()
        except Exception:
            pass
        _log.warning("worker 重启：优雅退出失败，已硬杀（%s）", e)
    _log.warning("数据目录已迁移：worker 已退出，等 supervisor 重拉"
                 "（新进程启动即读新 config）")
    return "restarted"


def manage_stop():
    _stop.set()
    global _proc
    with _lock:
        p = _proc
        _proc = None
    base = _base
    if p is not None and p.poll() is None:
        # 先优雅（/worker_shutdown：杀会话进程+清 peer 注册+停 bot），
        # 2s 不退再硬杀 terminate
        try:
            if base:
                # P1-2 修复（a116）：原用无 body 的 urlopen（=GET）打
                # POST-only 的 /worker_shutdown → 405，优雅收尾整段不执行：
                # proxy_shutdown（停额度/bili/重试代理 + **base_url 回滚
                # 直连**）、逐会话 kill_proc、hiklink_bot 全被跳过，紧接着
                # stdin 关闭让 worker 0.05s 内 os._exit → base_url 长期指向
                # 已死端口，下次开 Claude Code 直接连不上；claude CLI 成孤儿。
                # 2026-12-01 审计 P2：改 _http_quick 直连（同探活，不经 urllib 层）
                _http_quick("POST", base, "/worker_shutdown", 3, body=b"{}")
                # a681：worker 收尾（base_url 回滚/杀会话/停 bot）在
                # os._exit 调用点之前已全部完成（/worker_shutdown 后台
                # 线程实测 0.2s 内到 os._exit）。实测 p.wait 仍要 2s+：
                # os._exit 的 ExitProcess 要跑全部 DLL_PROCESS_DETACH，
                # worker 某依赖 DLL 的 detach 拖 ~2s（分步探针实锤
                # urlopen 2ms / wait 2.086s）。detach 阶段无任何数据操作，
                # 等它不值——wait 预算 1s：正常收尾 0.3s 内返回；detach
                # 拖延时 1s 超时走 terminate（对已过收尾点的进程无害）。
                p.wait(timeout=1)
        except Exception:
            pass
        if p.poll() is None and base:
            # a681-R1（审计采纳）：1s 超时分不清「收尾中」与「detach 中」
            # ——/health 探活分流：有响应=Flask 循环活着=收尾线程仍在跑
            # （_fin 与 Flask 并行，join(2.5) 上限），补等 2s 让优雅收尾
            # 走完；无响应=进程已进 ExitProcess 的 detach 阶段（收尾必已
            # 完成，os._exit 已调），直接 terminate 无数据风险。
            try:
                _http_quick("GET", base, "/health", 0.5)
                p.wait(timeout=2)   # 有响应：收尾中，让 _fin 跑完
            except Exception:
                pass
        if p.poll() is None:
            try:
                p.stdin.close()
            except Exception:
                pass
            try:
                p.terminate()
            except Exception:
                pass
            try:
                # a681：terminate 后 Windows 立即 signal 进程对象——
                # 1s 足够（原来 3s 纯属陪 detach 拖延）
                p.wait(timeout=1)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
    try:
        from src import server as _srv
        _srv.WORKER_BASE = ""
    except Exception:
        pass
    try:
        from src.app_state import DATA_DIR
        ep = os.path.join(DATA_DIR, "claude_worker.json")
        if os.path.exists(ep):
            os.remove(ep)   # 过期档案不清会误导排查（pid 已死/端口已换）
    except Exception:
        pass


if __name__ == "__main__":
    main()
