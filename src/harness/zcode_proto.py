# -*- coding: utf-8 -*-
"""harness.zcode_proto —— ZCode app-server（stdio）的协议客户端 ZcodeClient。

一个 ZcodeClient 对应一个常驻的 `node zcode.cjs app-server` 子进程：宿主经它的
stdin / stdout 收发 NDJSON（一行一帧、只按 LF 分），通知与反向请求由后台线程分发。
会话层只认 call / notify / close 与 on_event，不碰管道。

线格式（CLI 那头是严格 schema：宿主只发协议里有的键，可选字段不传时整个键不写——
把 None 序列化成 null 塞进去会被判非法帧）：
    请求      {"id": <整数>, "method": "...", "params": {...}}
    通知      {"method": "...", "params": {...}}
    响应      {"id": ..., "result": ...} / {"id": ..., "error": {"code", "message", "data?"}}
    反向请求  {"id": "server-N", "method": "...", "params": {...}} → 宿主用同一个 id 应答

四条规则（破一条就是死等）：
  · 读线程只管读与分派：反向请求的处理器另起线程跑，通知排队交给派发线程——处理器与
    on_event 里都可以再调 call()，不会卡住读线程；
  · 反向请求必须应答：不认识的一律回 -32601（CLI 把它当「旧宿主、走内置默认」的信号），
    不应答在 CLI 那头是超时失败，权限 / 提问类更是整回合挂住；
  · 交互类请求（带 requestId）CLI 会周期性换 id 重发同一条：同一 requestId 只起一个
    处理器，应答回最新的那个 id，答过之后又收到重发就把同一份应答补发过去；
  · 进程输出流关闭（EOF）时，在途的 call 立即以 "closed" 失败，不等各自超时。

stderr 是 CLI 的日志通道（不是协议）：单独一条线程持续排空并留最后几行备查——不读的
话管道写满会把它憋死。stderr 里可能有上游报错详情，别整段打进日志。

实测得到的时序事实（会话层判定回合用得上）：
  · 一次回合里 turn.completed 事件先到，约半秒后才是 state.updated(prompt_completed)；
    两者之间发下一条会被 -32010 拒——「可以发下一条」以 state.updated 为准；
  · 被 session/stop 中断的回合：turn.completed 带 resultType "cancelled"，随后那条
    state.updated 的 reason 是 prompt_failed，不是 prompt_completed；
  · 同一条 stdout 上大半是别家的通知（v4/telemetry/*、startup/storageState、
    computer-use/operation-event……），按 method 过滤；
  · 不带 requestId 的反向请求（session/requestRuntimePreferences、session/readReplyLanguage）
    不重发；交互类（权限 / 提问）才按 requestId 重发。
"""
from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
import time
from collections import deque
from inspect import signature as _signature

_log = logging.getLogger(__name__)

# CLI 的「方法不存在」。宿主回它 = 请 CLI 走内置默认
METHOD_NOT_FOUND = -32601
# 宿主自己的处理器出了错：用内部错误的码回过去，别让 CLI 干等
HOST_HANDLER_FAILED = -32603

# 对 session/requestRuntimePreferences 的应答。CLI 那头的缺省值是「提问 5 分钟后自动
# 继续」，这里显式关掉：本工程的提问卡片要等用户等到满额才回「未作答」，不能让 CLI
# 抢先替用户把问题答了。其余几项照桌面宿主的给法；其中只有 nativeSearchEnhancementsEnabled
# 是 CLI 真正必填的（漏了整个应答被判非法，建会话直接失败）。
RUNTIME_PREFS = {
    "askUserQuestionAutoResolutionEnabled": False,
    "nativeSearchEnhancementsEnabled": True,
    "memoryEnabled": False,
    "toolSearchMode": "off",
    "totalTokensReminderEnabled": False,
    "agentAlwaysBackgroundEnabled": True,
    "modelContextBudgetStrategy": "preflight-v1",
}

# 宿主接不了提问时的应答：action 只能是 accept / decline / cancel，非 accept 一律落成
# 「工具被拒」，模型拿到理由后按未作答继续往下走。不应答的话回合永远卡在这里。
USER_INPUT_DECLINED = {
    "action": "decline",
    "reason": "The host cannot collect user input for this session.",
}

_TAIL = 200              # 诊断用的各类留底条数
_KEEP_BYTES = 4096       # 不是协议帧的行最多留多少字节
_PRUNE_AFTER = 60.0      # 已应答的交互条目留多久（秒）——CLI 收到应答后就不重发了


def default_handlers(on_user_input=None, runtime_prefs=None):
    """默认的反向请求处理器表：method → callable(params) → ("result", 对象) / ("error", 码, 文案)。

    on_user_input     接 interaction/requestUserInput 的回调：收 params、回上面那两种元组
                      （或直接回应答对象）；回 None 表示这次先不答，稍后用 reply() 补。
                      回调若声明了第二个参数，调用时把这条请求的 id 一并给它。
    runtime_prefs     覆盖 RUNTIME_PREFS 里的若干项。
    调用方传入的 handlers 会盖在这张表上；某一项显式给 None 表示「这条不应答」。"""
    prefs = dict(RUNTIME_PREFS)
    prefs.update(runtime_prefs or {})

    def _unhandled(method):
        return lambda params: ("error", METHOD_NOT_FOUND, "Method not found: " + method)

    table = {
        "session/requestRuntimePreferences": lambda params: ("result", dict(prefs)),
        "session/readReplyLanguage": _unhandled("session/readReplyLanguage"),
        # 会话建在 yolo 模式下普通工具不问；真问到的（必问类工具）M1 一律放行
        "interaction/requestPermission": lambda params: ("result", {"decision": "allow"}),
    }
    if on_user_input is None:
        table["interaction/requestUserInput"] = lambda params: ("result", dict(USER_INPUT_DECLINED))
    else:
        table["interaction/requestUserInput"] = _call_with_rid(on_user_input)
    return table


def _call_with_rid(fn):
    """把 on_user_input 包成处理器：按它声明的参数个数决定给不给请求 id。"""
    if _arity(fn) >= 2:
        return lambda params, rid: fn(params, rid)
    return lambda params, rid: fn(params)


def _arity(fn):
    """一个可调用对象最多收几个位置参数。数不出来的（内建、C 实现）按 1 个算。"""
    try:
        params = list(_signature(fn).parameters.values())
    except (TypeError, ValueError):
        return 1
    n = 0
    for p in params:
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD):
            n += 1
        elif p.kind == p.VAR_POSITIONAL:
            return 2
        else:
            break
    return n


def _error_obj(error):
    """reply / 处理器的 error 有三种给法：整数码（配通用文案）、(码, 文案)、现成的 dict。
    统一成错误帧里的对象：code 必须是整数、message 必须是非空串。"""
    if isinstance(error, dict):
        code = error.get("code", HOST_HANDLER_FAILED)
        message = str(error.get("message") or "Host error")
        obj = {"code": int(code), "message": message}
        if error.get("data") is not None:
            obj["data"] = error["data"]
        return obj
    if isinstance(error, (tuple, list)):
        code, message = error[0], error[1]
    else:
        code, message = error, "Host error"
    return {"code": int(code), "message": str(message)}


class ZcodeProtoError(Exception):
    """一次协议调用失败。code 是 CLI 回的错误码（负整数），或本地失败的 "timeout" /
    "closed" / "write" / "not_started" / "spawn" / "started"；data 是错误帧里的 data；
    method 是发起调用的方法名（本地失败时也可能有）。"""

    def __init__(self, code, message, data=None, method=None):
        super().__init__(str(message))
        self.code = code
        self.message = str(message)
        self.data = data
        self.method = method

    def __str__(self):
        head = "%s " % self.method if self.method else ""
        return "%s失败：[%s] %s" % (head, self.code, self.message)


class _Pending:
    """一条在途请求：响应到了由读线程放进 msg 并置位。"""
    __slots__ = ("event", "msg")

    def __init__(self):
        self.event = threading.Event()
        self.msg = None


class _Interaction:
    """一条反向请求的账。CLI 会周期性换 id 重发同一条（requestId 不变），所以记住最新的
    id、见过的全部 id 与已经发出的应答：重发时要么把应答补发给新 id，要么让还在跑的
    处理器结束时回最新的 id。"""
    __slots__ = ("method", "rid", "ids", "started", "frame", "at")

    def __init__(self, method, rid):
        self.method = method
        self.rid = rid
        self.ids = {rid}
        self.started = False     # 处理器已经起过了
        self.frame = None        # 已发出的应答帧（id 以外的那部分）
        self.at = time.monotonic()


class ZcodeClient:
    """ZCode app-server 子进程的协议客户端。

    argv / env / cwd   原样交给 Popen（env 是子进程的整份环境，调用方自己拼，见
                       zcode_launch_cfg.prepare_session_env）
    on_event           callable(method, params)——通知（没有 id 的帧）在这里出；在派发
                       线程上按收到的顺序调用，里面可以再调 call / notify
    handlers           盖在默认处理器表上的反向请求处理器：method → callable(params)，
                       回 ("result", 对象) 或 ("error", 码, 文案)；回 None 表示稍后自己
                       reply()；值给 None 表示这条不应答。处理器若声明了第二个参数，
                       调用时把这条请求的 id 一并给它
    on_user_input      interaction/requestUserInput 的回调（不给 = 一律按「拒绝」形状应答）
    runtime_prefs      覆盖对 session/requestRuntimePreferences 的应答里的若干项
    on_stderr          callable(一行)——CLI 日志的旁路（不关心就只进 stderr_tail）

    用法：start() → call(...) / notify(...) → close()。一个实例只管一个进程，
    关了之后要重起就另建一个。"""

    def __init__(self, argv, env, cwd, on_event=None, handlers=None, *,
                 on_user_input=None, runtime_prefs=None, on_stderr=None):
        self.argv = [str(a) for a in argv]
        self.env = dict(env)
        self.cwd = cwd
        self.on_event = on_event
        self.on_stderr = on_stderr
        self.handlers = default_handlers(on_user_input=on_user_input, runtime_prefs=runtime_prefs)
        self.handlers.update(handlers or {})
        self._proc = None
        self._closed = False
        self._eof = False
        self._next_id = 0
        self._pending = {}            # 请求 id → _Pending
        self._inter = {}              # (method, requestId) → _Interaction
        self._queue = deque()         # 待派发的通知
        self._busy = 0                # 派发线程手上正在派发的条数
        self._qeof = False            # 读线程读到了 EOF
        self._qdone = False           # 派发线程收尾（EOF 之后排队的都交出去了）
        self._dispatch_thread = None
        self._wlock = threading.Lock()      # 写锁：stdin 一次只写一帧
        self._slock = threading.RLock()     # 状态锁：在途请求、交互账、请求 id
        self._qcond = threading.Condition()  # 通知队列 + EOF 标志
        # 诊断留底（都不进日志，调用方按需取）
        self.stderr_tail = deque(maxlen=_TAIL)
        self.bad_lines = deque(maxlen=_TAIL)          # 不是协议帧的行
        self.late_responses = deque(maxlen=_TAIL)     # 超时后才到 / 不认识的响应
        self.reverse_seen = deque(maxlen=_TAIL)       # (method, id) 收到的反向请求
        self.event_errors = deque(maxlen=_TAIL)       # on_event 抛过的异常

    def __repr__(self):
        return "<ZcodeClient pid=%s alive=%s>" % (self.pid, self.alive)

    # ---- 生命周期 ----

    @property
    def alive(self):
        """子进程还在跑（还没 start() 过、或已经退出的都是 False）。"""
        p = self._proc
        return p is not None and p.poll() is None

    @property
    def proc(self):
        """子进程的 Popen 对象（没 start() 过是 None）。会话层要把它当成自己的进程：别的
        进程靠父进程链认「是哪个会话的 AI 在调用」，链上得是这个 node 进程。只读。"""
        return self._proc

    @property
    def pid(self):
        p = self._proc
        return p.pid if p is not None else None

    @property
    def returncode(self):
        """子进程的退出码；还没退（或没起过）是 None。"""
        p = self._proc
        return p.returncode if p is not None else None

    def start(self):
        """拉起子进程并开读 / 派发线程。拉不起（可执行文件不存在、cwd 不存在）抛
        ZcodeProtoError("spawn")。"""
        with self._slock:
            if self._proc is not None:
                raise ZcodeProtoError("started", "这个客户端已经启动过；要重起请另建一个")
            self._proc = self._spawn()
        for name, target in (("zcode-reader", self._read_loop),
                             ("zcode-stderr", self._stderr_loop),
                             ("zcode-dispatch", self._dispatch_loop)):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            if name == "zcode-dispatch":
                self._dispatch_thread = t

    def _spawn(self):
        # 不弹控制台窗口；POSIX 上单独一个进程组，close 时能整组收掉
        kw = ({"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt"
              else {"start_new_session": True})
        try:
            return subprocess.Popen(self.argv, cwd=self.cwd, env=self.env,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, **kw)
        except OSError as e:
            raise ZcodeProtoError("spawn", "拉不起 ZCode 基座进程：%s" % e) from e

    def close(self, timeout=5.0):
        """收尾：关 stdin（CLI 读到 EOF 会自己退出）→ 等它退 → 超时杀整棵进程树 →
        把 stdout 里还排着的通知派发完。可以重复调；没 start() 过是空操作。"""
        with self._slock:
            p = self._proc
            if p is None or self._closed:
                return
            self._closed = True
        end = time.monotonic() + max(0.0, float(timeout))
        try:
            if p.stdin is not None:
                p.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            p.wait(timeout=max(0.0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            self._kill_tree(p)
            try:
                p.wait(timeout=max(1.0, end - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass
        # 进程退了，读线程随后读到 EOF：把还排着的通知派发完再返回
        self._wait_drained(max(0.0, end - time.monotonic()), need_eof=True)

    def wait_flushed(self, timeout=5.0):
        """等已经收到的通知都交给了 on_event（派发线程空闲下来：队列空、手上也没有正在
        派发的）。超时返回 False。先做一次往返（比如 call）再调它才有意义：那一次的
        响应排在关心的通知之后。"""
        return self._wait_drained(timeout, need_eof=False)

    def _wait_drained(self, timeout, need_eof):
        end = time.monotonic() + max(0.0, float(timeout))
        # 从派发线程自己里头调进来时不能等它空闲——正在派发的正是它自己；只等读线程收尾
        self_drain = threading.current_thread() is self._dispatch_thread
        with self._qcond:
            while True:
                if need_eof:
                    settled = self._qdone or (self_drain and self._qeof)
                else:
                    settled = not self._queue and not self._busy
                if settled:
                    return True
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._qcond.wait(left)

    def _kill_tree(self, p):
        """强杀。CLI 会拉起 MCP / 插件子进程，只杀父进程会留孤儿——Windows 上按进程树
        杀；只有父进程还活着才按 pid 找树（pid 退出后可能被别的进程复用）。"""
        if os.name == "nt":
            if p.poll() is None:
                try:
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                                   capture_output=True, timeout=15,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                except Exception:
                    _log.warning("按进程树结束 ZCode 基座失败，改为只结束它自己", exc_info=True)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
        if p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

    # ---- 收发 ----

    def call(self, method, params=None, timeout=30.0):
        """发一条请求等它的响应：成功回 result；CLI 回错误帧、超时、进程退出都抛
        ZcodeProtoError。params 为 None 时不带 params 键。timeout 为 None 一直等。
        多线程可同时调：请求 id 不串、写入一次一帧。"""
        method = str(method)
        with self._slock:
            if self._proc is None:
                raise ZcodeProtoError("not_started", "还没有 start()", method=method)
            self._next_id += 1
            rid = self._next_id
            frame = {"id": rid, "method": method}
            if params is not None:
                frame["params"] = params
            pend = _Pending()
            self._pending[rid] = pend          # 先登记再写：响应可能在写完之前就到
        try:
            self._send(frame)
        except ZcodeProtoError:
            with self._slock:
                self._pending.pop(rid, None)
            raise
        if not pend.event.wait(timeout):
            with self._slock:
                self._pending.pop(rid, None)
            raise ZcodeProtoError("timeout", "%s 秒内没有等到响应" % timeout, method=method)
        msg = pend.msg
        if "error" in msg:
            err = msg["error"] or {}
            raise ZcodeProtoError(err.get("code"), err.get("message"), err.get("data"), method=method)
        return msg.get("result")

    def notify(self, method, params=None):
        """发一条通知（不等回应）。"""
        frame = {"method": str(method)}
        if params is not None:
            frame["params"] = params
        self._send(frame)

    def reply(self, rid, result=None, error=None):
        """应答一条反向请求（处理器想稍后再答时用）。rid 给这条请求的任意一个 id 都行：
        CLI 换 id 重发过的，这里会回最新的那个。error 的给法见 _error_obj。"""
        frame = {"error": _error_obj(error)} if error is not None else {"result": result}
        self._respond(self._find_interaction(rid), frame, rid)

    def _send(self, obj):
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
        data = line.encode("utf-8")
        with self._wlock:
            if self._proc is None:
                raise ZcodeProtoError("not_started", "还没有 start()", method=obj.get("method"))
            if self._closed or self._eof:
                raise ZcodeProtoError("closed", "ZCode 基座进程已经关闭", method=obj.get("method"))
            try:
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
            except (OSError, ValueError) as e:
                raise ZcodeProtoError("write", "ZCode 基座进程的输入流已经断了：%s" % e,
                                      method=obj.get("method")) from e

    # ---- 读线程 ----

    def _read_loop(self):
        stream = self._proc.stdout
        try:
            # 只按 b"\\n" 切：文本行的读法会把 U+2028 / U+2029 也当换行，模型文本里
            # 带这两个字符时会把一帧合法 JSON 切坏。单行可到十几 MB，readline 不设上限
            for raw in iter(stream.readline, b""):
                self._on_line(raw)
        except Exception:
            _log.exception("读 ZCode 基座的输出流出错")
        finally:
            try:
                stream.close()
            except Exception:
                pass
            self._on_eof()

    def _on_line(self, raw):
        line = raw.strip()
        if not line:
            return
        try:
            msg = json.loads(line.decode("utf-8", errors="replace"))
            if not isinstance(msg, dict):
                raise ValueError("不是 JSON 对象")
        except ValueError:
            self.bad_lines.append(line[:_KEEP_BYTES].decode("utf-8", "replace"))
            _log.warning("ZCode 基座输出了一行不是协议帧的内容（%d 字节），已忽略", len(line))
            return
        if "id" in msg:
            if "method" in msg:
                self._on_reverse(msg)
            else:
                self._on_response(msg)
        elif "method" in msg:
            params = msg.get("params")
            self._enqueue(str(msg["method"]), params if isinstance(params, dict) else {})
        else:
            self.bad_lines.append(line[:_KEEP_BYTES].decode("utf-8", "replace"))
            _log.warning("ZCode 基座输出了一帧既没有 id 也没有 method 的内容，已忽略")

    def _on_response(self, msg):
        with self._slock:
            pend = self._pending.pop(msg["id"], None)
        if pend is None:
            self.late_responses.append(msg)     # 超时之后才到、或 id 不认识：留作排查
            return
        pend.msg = msg
        pend.event.set()

    def _on_eof(self):
        """输出流关了（进程退出或崩溃）：在途的 call 立刻失败，别让它们傻等超时。"""
        with self._slock:
            self._eof = True
            pending, self._pending = list(self._pending.values()), {}
        for pend in pending:
            pend.msg = {"error": {"code": "closed",
                                  "message": "ZCode 基座进程已经结束，没有等到响应"}}
            pend.event.set()
        with self._qcond:
            self._qeof = True
            self._qcond.notify_all()

    # ---- 反向请求 ----

    def _on_reverse(self, msg):
        rid, method = msg["id"], str(msg["method"])
        params = msg.get("params")
        params = params if isinstance(params, dict) else {}
        self.reverse_seen.append((method, rid))
        inter = self._touch(method, params.get("requestId"), rid)
        if inter is not None:
            if inter.frame is not None:
                # 答过了，CLI 在收到应答之前又重发了一次：同一份应答补发给新 id
                self._resend(inter, rid)
                return
            if inter.started:
                return                      # 处理器还在跑，结束时它回最新的 id
            inter.started = True
        threading.Thread(target=self._run_handler, args=(method, params, rid, inter),
                         name="zcode-handler", daemon=True).start()

    def _resend(self, inter, rid):
        """把已经发出的应答补发给重发的新 id。客户端关了（close 之后、输出流到头之后）
        就没什么可补的：这里抛出去会打断读线程，排在后面的通知跟着丢——close 说好的
        「把还排着的通知派发完」就不成立了。"""
        try:
            self._send(dict(inter.frame, id=rid))
        except ZcodeProtoError as e:
            _log.warning("补发 %s 的应答没发出去：%s", inter.method, e)

    def _touch(self, method, request_id, rid):
        """按 (method, requestId) 认领一条交互；第一次见就建账，重发就更新最新 id。"""
        if request_id is None:
            return None
        key = (method, str(request_id))
        self._prune()
        with self._slock:
            inter = self._inter.get(key)
            if inter is None:
                inter = self._inter[key] = _Interaction(method, rid)
            inter.rid = rid
            inter.ids.add(rid)
            inter.at = time.monotonic()
        return inter

    def _prune(self):
        """已应答、且一阵子没再被重发的交互条目清掉（账不能无限长）。"""
        now = time.monotonic()
        with self._slock:
            dead = [k for k, i in self._inter.items() if i.frame is not None and now - i.at > _PRUNE_AFTER]
            for k in dead:
                del self._inter[k]

    def _find_interaction(self, rid):
        with self._slock:
            return next((i for i in self._inter.values() if rid in i.ids), None)

    def _run_handler(self, method, params, rid, inter):
        try:
            self._handle(method, params, rid, inter)
        except ZcodeProtoError as e:
            _log.warning("应答反向请求 %s 没发出去：%s", method, e)
        except Exception:
            _log.exception("处理反向请求 %s 出错", method)

    def _handle(self, method, params, rid, inter):
        if method not in self.handlers:
            self._respond(inter, {"error": {"code": METHOD_NOT_FOUND,
                                            "message": "Method not found: " + method}}, rid)
            return
        handler = self.handlers[method]
        if handler is None:
            return                  # 调用方显式设了不应答（复现 CLI 超时用）
        try:
            out = handler(*((params, rid) if _arity(handler) >= 2 else (params,)))
        except Exception as e:
            _log.exception("反向请求 %s 的处理器抛了异常", method)
            out = ("error", HOST_HANDLER_FAILED, "Host handler failed: %s" % type(e).__name__)
        if out is None:
            return                  # 处理器稍后自己 reply()
        if isinstance(out, dict):
            self._respond(inter, {"result": out}, rid)
        elif out and out[0] == "error":
            self._respond(inter, {"error": _error_obj(out[1:3])}, rid)
        else:
            self._respond(inter, {"result": out[1] if len(out) > 1 else None}, rid)

    def _respond(self, inter, frame, rid):
        """发一条应答。属于某条交互的（inter 不为 None）先记账：同一条只答一次，id 取它
        最新的那个（CLI 重发会换 id）；不在账上的按原 id 发。"""
        if inter is None:
            self._send(dict(frame, id=rid))
            return
        with self._slock:
            if inter.frame is not None:
                return               # 已经答过
            inter.frame = frame
            target = inter.rid
            inter.at = time.monotonic()
        self._send(dict(frame, id=target))

    # ---- 通知派发与 stderr ----

    def _enqueue(self, method, params):
        if self.on_event is None:
            return
        with self._qcond:
            self._queue.append((method, params))
            self._qcond.notify()

    def _dispatch_loop(self):
        while True:
            with self._qcond:
                while not self._queue and not self._qeof:
                    self._qcond.wait()
                if not self._queue:
                    self._qdone = True          # EOF 了，排着的都派发完了
                    self._qcond.notify_all()
                    return
                item = self._queue.popleft()
                self._busy += 1
            self._deliver(item)
            with self._qcond:
                self._busy -= 1
                self._qcond.notify_all()

    def _deliver(self, item):
        cb = self.on_event
        if cb is None:
            return
        try:
            cb(item[0], item[1])
        except Exception as e:
            self.event_errors.append("%s: %s" % (type(e).__name__, e))
            _log.exception("on_event 处理通知 %s 出错", item[0])

    def _stderr_loop(self):
        stream = self._proc.stderr
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    continue
                self.stderr_tail.append(line)
                cb = self.on_stderr
                if cb is not None:
                    try:
                        cb(line)
                    except Exception:
                        _log.exception("on_stderr 出错")
        except Exception:
            _log.exception("读 ZCode 基座的 stderr 出错")
        finally:
            try:
                stream.close()
            except Exception:
                pass
