# -*- coding: utf-8 -*-
r"""AI 浏览器的脚本工具（browser_script）的后端：拉起一次性进程跑模型写的 JS，动作逐条交回本进程。

模型一次交一段 JS（Playwright 风格的 page / locator，可以顶层 await、顶层 return），这里在**一次操作锁**内
把它跑完：每个动作仍然调 ai_browser 端点的原函数——真实输入、光标 / 涟漪 / 状态条、发起会话的会话号全部
不变。十步的流程从一个「每步一个模型来回」压成一两个。

进程与协议
  · 运行器是 src/harness/ai_browser_script/worker.cjs，用随包 node 带 --permission 起，一次调用一个进程；
  · stdin 第一行是配置，之后每行是对一条动作的答复；stdout 每行一条 JSON：{type:call|log|done}；
  · 读与写各在一条线程上：主循环（持操作锁的这条）只从队列取，往运行器写永远不挡它——脚本卡在同步死循环里
    不读管道时，一个大的答复能把管道写满，直接写会把主循环挂住，到点就杀不成；
  · 页面那一侧的事只发生在本进程：运行器不碰 CDP、不碰 HTTP、不拿后端地址与端口。

预算（调用方 mcp_server 的 HTTP 超时公式对拍这里的常量）
  · 总预算默认 120 秒、上限 300 秒，只在每条动作**开始前**看剩余；执行中的那条不打断（它自己最多再跑
    ai_browser.RUN_STEP_WORST）。到点杀进程、放锁，带回已完成的步骤与日志，页面留在当时的状态。
    最后一步在预算内开始、做完已过点的，脚本算是正常结束——它的返回值照常带回，不报超时；
  · 拉起运行器到它有第一条输出，另有一段更宽的启动上限（node 冷启动不算「脚本不出声」）；
  · 带等待的参数压到剩余预算以内；动作条数每条脚本 ≤ MAX_STEPS。

安全边界：运行器的环境变量只带系统启动必需的几项（NODE_OPTIONS / NODE_PATH、方案密钥、FC_* 一概不带）；
脚本上下文里没有 require / process / fetch / import，宿主的对象一个都不递进去（见运行器的文件头）；
页内执行点都套离屏检测（ai_browser_locators）；不新增 cookie / 凭据一类的动作——脚本能做的没有超出各个
browser_* 工具之和。"""
import atexit
import json
import logging
import os
import queue
import subprocess
import threading
import time
from collections import deque

from src.harness import ai_browser as _ab
from src.harness import ai_browser_locators as _loc
from src.harness import ai_browser_refs as _refs
from src.harness.devtools_cdp import CdpError, DevtoolsError
from src.harness.zcode_conn import find_node, node_candidates

log = logging.getLogger(__name__)

DEFAULT_BUDGET = 120.0     # 一次脚本的总预算（秒）
MAX_BUDGET = 300.0
MIN_BUDGET = 5.0
MAX_STEPS = 400            # 每条脚本最多多少条动作
SCRIPT_MAX = 64 * 1024     # 脚本原文上限（UTF-8 字节）
RESULT_DEFAULT = 4000      # 返回值 JSON 的截断上限（字符）
RESULT_MIN, RESULT_MAX = 500, 20000
LOG_LINES, LOG_BYTES = 200, 20000    # 日志尾部最多留这么多行 / 这么多字符
LOG_LINE_MAX = 2000
STEP_TAIL = 60             # 结果里只回最后这么多条动作
IMAGE_MAX = 5              # 脚本里截图的图最多带回这么多张
SCENE_LINES = 60           # 失败现场的快照列前这么多行
SYNC_MAX = 5.0             # 答复发出去之后运行器最长可以不出声多久（秒）：过了就按「卡在同步代码里」杀。
                           # 运行器等定时器时每隔零点几秒发一条心跳；跑得动的浏览器脚本不会连着几秒做纯计算
# 拉起运行器到它有第一条输出的上限（秒）：读首行、建上下文、编译脚本都在这段里。随包 node 第一次冷读、
# 杀毒软件首次扫描 node.exe 时能到好几秒——这段不算「脚本不出声」，所以比 SYNC_MAX 宽得多
START_MAX = 30.0
# 最后一步跨过截止线之后，等运行器交回已经排着的日志与结束消息最多这么久（秒）：脚本做完了就要把返回值带回去
SETTLE_MAX = 2.0
# 失败现场（一份快照）最坏要这么久（秒）：建隔离世界两步各 10 秒、页内求值两次各 15 秒，都是 CDP 的等待上限
SCENE_WORST = 50.0
# 最后一步做完时这次调用已经超过「预算 + 这么多」就不再取失败现场：现场自己还要几十秒，再取下去调用方先超时。
# 两条路取其长：慢的最后一步（截图最坏 RUN_STEP_WORST）不取现场，取了现场的最后一步不超过它
SCENE_LATEST = 60.0
KILL_WAIT = 5.0            # 杀运行器之后等它退出最多这么久（秒）
WORKER_HEAP_MB = 256       # 运行器的堆上限：脚本把整页数据攒在变量里，超了自己崩，不拖垮整台机器

# 运行器进程的环境变量白名单。Node 在 Windows 上没有 SystemRoot 起不来；TEMP / TMP 原样带过去，
# 是为了它万一要落临时文件时落在后端自己那个位置（测试里就是沙箱）。别的都不带
_ENV_KEEP = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")

# 运行器进程的 Node 开关（--permission 之外）：前两个为什么是这两个，见 worker.cjs 的文件头；
# 最后一个给它一个堆上限（WORKER_HEAP_MB）
WORKER_FLAGS = ("--experimental-vm-modules", "--disable-warning=ExperimentalWarning",
                "--max-old-space-size=%d" % WORKER_HEAP_MB)

# 带等待的动作：参数名、上限、不给时的值、压到多小就不往下压。每条动作开始前，这些参数都被压到这次脚本
# 剩下的预算以内——脚本给了的夹到剩余以内，没给的按缺省值也压（缺省 3 秒的等待，剩余只有 1 秒时就等 1 秒）
_ACTION_TIMEOUT = ("timeout", 30.0, 3.0, 0.05)
_WAIT_SPECS = {
    "goto": ("timeout", 60.0, 10.0, 0.2), "reload": ("timeout", 10.0, 10.0, 0.2),
    "wait": ("timeout", 10.0, 3.0, 0.1), "console": ("live_seconds", 30.0, 0.0, 0.0),
    "downloads": ("wait", 60.0, 0.0, 0.0),
    "page_wait_url": ("timeout", 30.0, 3.0, 0.05), "page_wait_load": ("timeout", 30.0, 3.0, 0.05),
    "page_wait_selector": ("timeout", 30.0, 3.0, 0.05), "page_wait_function": ("timeout", 30.0, 3.0, 0.05),
    "loc_wait": ("timeout", 30.0, 3.0, 0.05), "loc_read": ("timeout", 30.0, 3.0, 0.05),
    "loc_eval": ("timeout", 30.0, 3.0, 0.05),
}
for _name in ("click", "type", "press", "hover", "scroll", "select", "check", "drag", "loc_option"):
    _WAIT_SPECS[_name] = _ACTION_TIMEOUT

# 动作卡在哪一条 → 归成哪一类错：脚本按 e.code 分支（等不到 / 被禁用 / 被挡住各走各的）
_REASONS = {"disabled": "disabled", "covered": "blocked", "outside-viewport": "blocked",
            "hidden": "not-found", "detached": "not-found", "missing": "not-found", "not-found": "not-found"}

# 脚本的门面直接交 ai_browser 端点的动作（运行器发 `goto`，不发单步工具的 `navigate`）
_BASE_OPS = (("snapshot", "_snapshot"), ("click", "_click"), ("type", "_type"),
             ("press", "_press"), ("hover", "_hover"), ("scroll", "_scroll"), ("select", "_select"),
             ("check", "_check"), ("drag", "_drag"), ("wait", "_wait"), ("console", "_console"),
             ("network", "_network"), ("back", "_back"), ("forward", "_forward"), ("reload", "_reload"))
# 截图不在这张表里：脚本里的截图要带上图（见 _shot），不能直接用端点原函数
_OPS = {}
# 定位引擎自己的动作（落点在参数 selector / label 里，不在 ref 里）
_LOC_OPS = frozenset(("loc_count", "loc_all", "loc_read", "loc_eval", "loc_wait", "loc_option"))


class RunnerError(Exception):
    """运行器起不来（找不到 node、文件不在）。message 是给模型看的、可操作的说明。"""


class _Logs(object):
    """脚本的日志：只留尾部，行数与字符数都有上限，超了丢最早的并记一笔丢了多少。"""

    def __init__(self):
        self.lines = deque(maxlen=LOG_LINES)
        self.size = 0
        self.dropped = 0

    def add(self, text):
        line = str(text)[:LOG_LINE_MAX]
        while self.lines and (self.size + len(line) > LOG_BYTES or len(self.lines) >= LOG_LINES):
            self.size -= len(self.lines.popleft())
            self.dropped += 1
        self.lines.append(line)
        self.size += len(line)

    def all(self):
        head = ["（更早的 %d 行已省略）" % self.dropped] if self.dropped else []
        return head + list(self.lines)


# 还没杀的运行器。产品形态下后端由 src/main.py 起，它启动时把自己放进了「句柄一关全组结束」的作业对象，
# 运行器作为子进程自动在组里，主进程被强杀也跟着走；这里那一层是给不经 main.py 的形态（排障、测试进程）
# 兜底：本进程正常退出时把还活着的运行器一并杀掉
_alive = set()
atexit.register(lambda: [w.kill() for w in list(_alive)])


class _Retry(Exception):
    """运行器起不来是因为这个 node 不认开关：换下一个候选再试一次（这时一步都没做）。"""


class _Worker(object):
    """一次性的运行器进程。读、写各一条线程；主循环只从 self.q 取消息、往 self.writes 放答复。
    held 是主循环取走又放回的一条输出（下一条动作，等预算判定之后再处理）。
    kill() 之后的调用都是空操作。"""

    def __init__(self, proc):
        self.proc = proc
        self.q = queue.Queue()
        self.writes = queue.Queue()
        self.stderr = deque(maxlen=20)
        self.dead = False
        self.held = None
        self.seen = False
        self.node = None
        _alive.add(self)
        for target in (self._read_out, self._read_err, self._write):
            threading.Thread(target=target, name="aibr-script-io", daemon=True).start()

    def _read_out(self):
        try:
            for raw in self.proc.stdout:
                self.q.put(raw)
        except Exception:
            pass
        finally:
            self.q.put(None)              # None = 它不再有输出了（EOF）

    def _read_err(self):
        try:
            for raw in self.proc.stderr:
                self.stderr.append(raw.decode("utf-8", "replace").strip()[:300])
        except Exception:
            pass

    def _write(self):
        while True:
            item = self.writes.get()
            if item is None:
                return
            try:
                self.proc.stdin.write(item)
                self.proc.stdin.flush()
            except Exception:
                return                      # 那头关了 / 管道断了：读线程随后会交回 EOF，主循环自己收尾

    def send(self, obj):
        """一行 JSON。非 ASCII 与孤代理字符一律写成 \\uXXXX：页面上被截断的 emoji 昵称之类带着孤代理字符，
        照原样按 UTF-8 编码会抛异常——答复发不出去，已完成的步骤与日志就全丢了。"""
        if not self.dead:
            self.writes.put((json.dumps(obj, ensure_ascii=True, default=str) + "\n").encode("utf-8"))

    def next(self, timeout):
        """下一条输出（bytes）；这一刻没有抛 queue.Empty；它退出了返回 None。"""
        return self.q.get(timeout=timeout)

    def take(self, timeout):
        """主循环取消息：先取放回去的那条，再取队列。seen 记运行器出过声没有：交回过消息才算，只到 EOF 不算。"""
        if self.held is not None:
            raw, self.held = self.held, None
        else:
            raw = self.next(timeout)
        if raw is not None:
            self.seen = True
        return raw

    def why_dead(self):
        """运行器启动即退出的原因（它没交回任何消息就没了）：node 不认运行器要的开关、堆超限；都不是返回 None。"""
        tail = "\n".join(self.stderr)
        code = self.proc.poll()
        if code == 9 and "bad option" in tail:
            return "option"
        if "heap out of memory" in tail:
            return "heap"
        return None

    def kill(self):
        if self.dead:
            return
        self.dead = True
        _alive.discard(self)
        try:
            self.proc.kill()
        except Exception:
            pass
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=KILL_WAIT)
        except Exception:
            pass
        for f in (self.proc.stdout, self.proc.stderr):
            try:
                f.close()
            except Exception:
                pass
        self.writes.put(None)


def _number(raw, default):
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return default if v != v else v


def _clamp(v, low, top):
    return min(top, max(low, v))


def worker_path():
    """运行器文件的全路径：与本模块放在一起（安装包里随 src/harness/ai_browser_script/ 走）。"""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "worker.cjs")


def worker_env():
    """运行器进程的环境变量：只带 _ENV_KEEP 里有的几项。"""
    return {k: os.environ[k] for k in _ENV_KEEP if os.environ.get(k)}


def _spawn(argv, env, cwd):
    # 不弹控制台窗口；POSIX 上单独一个进程组
    kw = ({"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt"
          else {"start_new_session": True})
    return subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=env, cwd=cwd, **kw)


def _pick_node(skip):
    """挑一个 node：PATH 上的优先，其次工具目录里的候选。skip 里是不认运行器开关、刚试过的。"""
    first = find_node()
    if first and first not in skip:
        return first
    return next((p for p in node_candidates() if os.path.isfile(p) and p not in skip), "")


def _start(script, budget, max_len, skip=()):
    """拉起运行器并把配置交给它。起不来抛 RunnerError；进程拉起之后出的任何岔子都先把它杀掉再抛。

    开关：--permission 让它读不了文件、起不了子进程（万一从沙箱里出去了）；--experimental-vm-modules 让脚本里的
    import() 进运行器那个一律拒绝的回调（不带的话 Node 也拒绝，只是报一句英文技术错），它自带的实验警告关掉。"""
    node = _pick_node(skip)
    if not node:
        more = "。这台机器上的 Node.js 不认识运行器要用的开关（--permission），请换成 24 或更高的版本" if skip else ""
        raise RunnerError("找不到能用的 Node.js：browser_script 要用 node 跑脚本。请安装 Node.js（24 或更高）"
                          "并加入 PATH，或把 node.exe 放到 工具目录\\offline_runtime\\node\\ 下" + more)
    worker = worker_path()
    if not os.path.isfile(worker):
        raise RunnerError("脚本运行器的文件不在：%s——安装包可能不完整" % worker)
    try:
        proc = _spawn([node, "--permission", *WORKER_FLAGS, worker], worker_env(), os.path.dirname(worker))
    except OSError as e:
        raise RunnerError("拉不起脚本运行器：%s" % e)
    w = _Worker(proc)
    w.node = node
    try:
        w.send({"script": script, "budgetMs": int(budget * 1000), "maxLen": max_len})
    except BaseException:
        w.kill()
        raise
    return w


def _shot(cs, d):
    """脚本里的截图：图随结果回模型，与单步工具同一个口径——端点函数只在 attach 时把图放进返回值。"""
    return _ab._screenshot.__wrapped__(cs, dict(d, attach=True))


def ops():
    """脚本能调的动作表：ai_browser 端点的原函数（没套 _op——锁、会话、错误转换由这里的外层管）、
    定位引擎的动作、下载记录。第一次用到时建，之后不变。"""
    if not _OPS:
        for name, attr in _BASE_OPS:
            _OPS[name] = getattr(_ab, attr).__wrapped__
        _OPS["screenshot"] = _shot
        _OPS.update(_loc.OPS)
        _OPS["downloads"] = _ab._downloads_text
    return _OPS


def _cap_waits(op, d, remain):
    """带等待的参数压到这次脚本剩下的预算以内：给了的夹到剩余以内；没给的就按缺省值补上、同样压到剩余以内
    （缺省等 3 秒的动作，预算只剩 1 秒时就等 1 秒——到点报这一步超时，脚本接得住，好过整段脚本被预算打断）。
    给错了的值不动，交给那一步自己去报。"""
    spec = _WAIT_SPECS.get(op)
    if spec is None:
        return
    key, top, default, low = spec
    given = d.get(key)
    if given is None:
        if default is None:
            return
        v = default
    else:
        try:
            v = float(given)
        except (TypeError, ValueError):
            return
        if v != v:                         # nan
            return
    d[key] = min(max(v, low), top, remain)


def _prepare(op, params, remain):
    """运行器交来的参数 → 端点函数认的参数：落点对象化、等待夹限。
    运行器把落点写成 {selector, label}（ref / to_ref）：换成定位目标 Target 给 ai_browser 的动作函数；
    定位引擎自己的读取与等待认的是 selector / label，给它们摊平（两边认的参数名不同）。"""
    d = {k: v for k, v in params.items() if v is not None} if isinstance(params, dict) else {}
    for key in ("ref", "to_ref"):
        v = d.get(key)
        if isinstance(v, dict):
            d[key] = t = _loc.Target(v.get("selector"), v.get("label"))
            if key == "ref" and op in _LOC_OPS:      # 定位引擎自己的动作认的是 selector / label
                d["selector"], d["label"] = t.selector, t.label
    _cap_waits(op, d, remain)
    if op == "wait" and "ms" in d:         # page.waitForTimeout：固定等待也压到剩余以内（毫秒）
        try:
            d["ms"] = _clamp(float(d["ms"]), 0.0, max(0.0, min(10000.0, remain * 1000.0)))
        except (TypeError, ValueError):
            pass
    return d


def _classify(e, step, op):
    """动作抛的异常 → 交回脚本的结构化错误（code 见模块 ai_browser_locators.LocatorError 与 _REASONS）。"""
    name = "BrowserError"
    if isinstance(e, _loc.LocatorError):
        code = e.code
    elif isinstance(e, _ab.ActError):
        code = _REASONS.get(e.reason, "timeout")
    elif isinstance(e, _ab.NavError):
        code = "nav"
    elif isinstance(e, _ab.OffscreenError):
        code = "offscreen"
    elif isinstance(e, _ab.AiBrowserError):
        code = "page"
    elif isinstance(e, _refs.PageError):
        code, name = "page", "PageError"
    elif isinstance(e, (CdpError, DevtoolsError)):
        code, name = "cdp", "CdpError"
    elif isinstance(e, ValueError):
        code, name = "argument", "ValueError"
    else:
        log.warning("ai_browser script 第 %s 步（%s）失败: %r", step, op, e)
        code, name = "page", type(e).__name__
        return {"code": code, "name": name, "step": step, "op": op,
                "message": "AI 浏览器操作失败：%r" % e}
    return {"code": code, "name": name, "step": step, "op": op, "message": str(e)}


def _do(cs, op, params, step, remain, steps, logs, images):
    """做一条动作，返回给运行器的答复。动作失败不抛：转成结构化错误交回去，脚本接得住。"""
    fn = ops().get(op)
    if fn is None:
        return {"id": step, "ok": False, "err": {
            "code": "argument", "name": "BrowserError", "step": step, "op": op,
            "message": "没有这种动作：%s（脚本里能用的见技能 fc-ai-browser）" % op}}
    d = _prepare(op, params, remain)
    t0 = time.monotonic()
    try:
        r = fn(cs, d)
    except Exception as e:
        steps.append({"op": op, "ms": int((time.monotonic() - t0) * 1000), "ok": False})
        return {"id": step, "ok": False, "err": _classify(e, step, op)}
    steps.append({"op": op, "ms": int((time.monotonic() - t0) * 1000), "ok": True})
    return {"id": step, "ok": True, "result": _shrink(r, logs, images)}


def _shrink(r, logs, images):
    """动作的返回值里，图不交给脚本（收进 images 随结果回模型），提示进日志，其余原样给脚本。"""
    note = None
    if isinstance(r, _loc.WithNote):
        r, note = r.value, r.note
    if isinstance(r, dict):
        if r.get("image"):
            if len(images) < IMAGE_MAX:
                images.append({"path": r.get("path"), "image": r["image"]})
            r = {k: v for k, v in r.items() if k != "image"}
        elif note is None:
            note = r.get("note")
    if note:
        logs.add("【提示】" + str(note))
    return r


def _scene(cs, started, budget):
    """失败现场：失败之后自动取一份快照的前几十行，省模型一个来回。取不到就如实说；这次调用已经拖了很久
    （最后一步特别慢）就不再花这个时间——现场最坏还要 SCENE_WORST 这么久，再取下去调用方先超时。"""
    spent = time.monotonic() - started
    if spent > budget + SCENE_LATEST:
        return "（现场没取：这次调用已经用了 %d 秒——用 page.snapshot() 自己看一眼页面现在什么样）" % int(spent)
    try:
        text = _ab._snapshot.__wrapped__(cs, {}).get("text") or ""
    except Exception as e:
        return "（现场没取到：%s）" % str(e)[:120]
    lines = text.split("\n")
    more = "\n（现场只列了前 %d 行；完整的用 page.snapshot()）" % SCENE_LINES if len(lines) > SCENE_LINES else ""
    return "\n".join(lines[:SCENE_LINES]) + more


def _out(ran, started, steps, logs, images, budget, error=None, cs=None):
    """拼给 MCP 的结果。ran：脚本有没有正常跑完；失败时带 error 与现场。"""
    r = {"ok": True, "ran": ran, "result": None, "logs": logs.all(), "steps": steps[-STEP_TAIL:],
         "images": images, "n_steps": len(steps), "elapsed": round(time.monotonic() - started, 2),
         "budget": budget, "error": None, "scene": None}
    if error is not None:
        r["error"] = error
        if cs is not None and steps:
            r["scene"] = _scene(cs, started, budget)
    return r


def _parse(raw):
    try:
        msg = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return msg if isinstance(msg, dict) else None


def _kind(msg, logs):
    """归类一条运行器的消息：log（顺手记下）/ ping / done / call（下一条动作）/ skip（不认识的，丢掉）。"""
    kind = msg.get("type")
    if kind == "log":
        logs.add("[%s] %s" % (msg.get("level") or "log", msg.get("text") or ""))
        return "log"
    if kind in ("ping", "done"):
        return kind
    if kind != "call" or isinstance(msg.get("id"), bool) or not isinstance(msg.get("id"), int):
        return "skip"
    return "call"


def _runner_died(w, started, steps, logs, images, budget, cs):
    """运行器没交回结束就退出了（崩了、被别的什么杀了、参数没认、堆超限）。"""
    why = w.why_dead()
    # 换 node 重来只给「起来就退」的进程：已经交回过消息的再退出，做过的动作都在页面上生效了，重来就是把它们再做一遍
    if why == "option" and not w.seen:
        raise _Retry()             # node 自己不认运行器要的开关：这个进程从头到尾没起来过，一步都没做
    if why == "heap":
        error = {"code": "runner", "name": "Error", "step": None, "op": None, "message":
                 "脚本占的内存超过了上限（%d MB），运行器已被结束——别把整页的数据攒在变量里：每取一批就处理一批，"
                 "或把流程拆成几条脚本" % WORKER_HEAP_MB}
    else:
        tail = "；".join(list(w.stderr)[-3:])
        error = {"code": "runner", "name": "Error", "step": None, "op": None, "message":
                 "脚本运行器意外退出（退出码 %s）%s" % (w.proc.poll(), "：%s" % tail if tail else "")}
    return _out(False, started, steps, logs, images, budget, error, cs)


def _not_started(text):
    return {"code": "runner", "name": "Error", "step": None, "op": None, "message": text}


def _start_out(w, started, steps, logs, images, budget):
    error = _not_started("脚本运行器 %d 秒里没有启动（机器太忙，或 node 被安全软件拦住了）——稍后重试；还是不行就把 "
                         "node.exe 放到 工具目录\\offline_runtime\\node\\ 下" % int(START_MAX))
    return _out(False, started, steps, logs, images, budget, error)


def _budget_out(w, started, steps, logs, images, budget, cs, last):
    if not w.seen:
        error = _not_started("脚本没能开始：%g 秒的预算内运行器没有启动（机器太忙，或 node 被安全软件拦住了）——稍后重试"
                             % budget)
    else:
        error = {"code": "budget", "name": "BrowserError", "step": None, "op": last, "message":
                 "脚本超时（预算 %d 秒），已做 %d 步%s。页面留在当时的状态、没有回滚——先 page.snapshot() "
                 "看页面现在什么样，再决定接着做哪一段" % (
                     int(budget), len(steps), "，最后一步是 " + last if last else "")}
    return _out(False, started, steps, logs, images, budget, error, cs)


def _sync_out(started, steps, logs, images, budget, cs, last):
    error = {"code": "sync-loop", "name": "Error", "step": None, "op": last, "message":
             "脚本有停不下来的同步代码（%d 秒里一步都没让出来，多半是死循环），已被打断；已做 %d 步%s。"
             "检查脚本里的循环：每一轮都要 await 一个动作或等待" % (
                 int(SYNC_MAX), len(steps), "，最后一步是 " + last if last else "")}
    return _out(False, started, steps, logs, images, budget, error, cs)


def _result_of(msg):
    """脚本的返回值：JSON 原样解开；过长的带回截断标记（与页内取值的标记是同一个）。"""
    trunc = msg.get("truncated")
    if isinstance(trunc, dict):
        return {_loc.TRUNCATED: True, "total": trunc.get("total"), "head": trunc.get("head")}
    text = msg.get("result")
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def _done(msg, started, steps, logs, images, budget, cs):
    """运行器交回的结束消息 → 结果。"""
    if msg.get("ok"):
        r = _out(True, started, steps, logs, images, budget)
        r["result"] = _result_of(msg)
        return r
    error = dict(msg.get("error") or {})
    if not error.get("code"):
        error["code"] = "throw"          # 运行器没归类的是脚本自己抛出来的
    error.setdefault("message", "脚本失败")
    error.setdefault("name", "Error")
    return _out(False, started, steps, logs, images, budget, error, cs)


def _settle(w, started, steps, logs, images, budget, cs):
    """最后一步跨过截止线之后：等运行器把已经排着的日志与结束消息交回来（最多 SETTLE_MAX）。
    脚本做完了就按结果收尾——它的返回值照常带回，不报超时；下一条又是动作就放回去，交给主循环按预算处理。"""
    until = time.monotonic() + SETTLE_MAX
    while True:
        left = until - time.monotonic()
        if left <= 0:
            return None
        try:
            raw = w.take(left)
        except queue.Empty:
            return None
        if raw is None:
            return _runner_died(w, started, steps, logs, images, budget, cs)
        msg = _parse(raw)
        if msg is None:
            continue
        kind = _kind(msg, logs)
        if kind == "done":
            return _done(msg, started, steps, logs, images, budget, cs)
        if kind == "call":
            w.held = raw
            return None


def _drive(cs, w, deadline, started, steps, logs, images, budget):
    """主循环：取运行器的输出，逐条处理；到点、它退出、它不出声或起不来为止。

    不出声：答复发出去之后运行器就该回来（下一条动作、日志，或等定时器时的心跳）；过了一个同步段的时长还一点
    动静没有，脚本就是卡在停不下来的同步代码里——运行器打断不了它，这里杀。动作在途的时间不算：那一段是
    本进程自己在做，不读它的输出。第一条输出之前不计不出声，只受启动上限（START_MAX）管。"""
    last, full = None, False
    quiet_since = None                          # 第一条输出到了才起算「不出声」
    stop = min(deadline, started + START_MAX)   # 还没见到第一条输出时，等到这个时刻为止
    while True:
        now = time.monotonic()
        if now - deadline >= 0:
            return _budget_out(w, started, steps, logs, images, budget, cs, last)
        if quiet_since is not None and now - quiet_since >= SYNC_MAX:
            return _sync_out(started, steps, logs, images, budget, cs, last)
        if quiet_since is None and now - stop >= 0:
            return _start_out(w, started, steps, logs, images, budget)
        limit = deadline if quiet_since is None else min(deadline, quiet_since + SYNC_MAX)
        try:
            raw = w.take(max(0.0, min(limit, stop) - now))
        except queue.Empty:
            continue
        if raw is None:
            return _runner_died(w, started, steps, logs, images, budget, cs)
        msg = _parse(raw)
        if msg is None:
            continue
        quiet_since = time.monotonic()
        kind = _kind(msg, logs)
        if kind == "done":
            return _done(msg, started, steps, logs, images, budget, cs)
        if kind != "call":
            continue
        step, op = msg["id"], str(msg.get("op") or "")
        if full:
            continue
        if len(steps) >= MAX_STEPS:
            # 步数超限：答复带 fatal，运行器随即交回结束；这类错脚本接不住
            full = True
            w.send({"id": step, "ok": False, "fatal": True, "err": {
                "code": "steps", "name": "BrowserError", "step": step, "op": op, "message":
                "脚本的动作超过 %d 条的上限，已做 %d 步——把流程拆成几条脚本，或减少循环里的动作" % (
                    MAX_STEPS, len(steps))}})
            continue
        rep = _do(cs, op, msg.get("params"), step, max(0.0, deadline - time.monotonic()), steps, logs, images)
        last = op
        w.send(rep)
        quiet_since = time.monotonic()
        if time.monotonic() - deadline >= 0:
            # 这一步在预算内开始、做完已过点：先把运行器排着的日志与结束消息收走，再决定是不是真的超时
            settled = _settle(w, started, steps, logs, images, budget, cs)
            if settled is not None:
                return settled


def run_script(cs, script, budget, max_len):
    """跑一段脚本（预算秒数、返回值截断字符数由调用方夹好）。任何情况都杀干净运行器；
    驱动自己的意外不抛给调用方——带着已完成的步骤与日志收尾。"""
    started = time.monotonic()
    skip = []                      # 不认运行器开关的 node：换下一个候选再试（那时一步都没做）
    while True:
        steps, logs, images = [], _Logs(), []
        w = None
        try:
            w = _start(script, budget, max_len, skip)
            return _drive(cs, w, started + budget, started, steps, logs, images, budget)
        except _Retry:
            skip.append(w.node)
        except RunnerError as e:
            return _out(False, started, steps, logs, images, budget,
                        {"code": "runner", "name": "BrowserError", "step": None, "op": None, "message": str(e)})
        except Exception as e:
            log.warning("ai_browser script 驱动出了问题: %r", e, exc_info=True)
            error = {"code": "runner", "name": type(e).__name__, "step": None, "op": None, "message":
                     "脚本驱动出了问题（%s：%s）——已做的步骤照常带回" % (type(e).__name__, str(e)[:200])}
            return _out(False, started, steps, logs, images, budget, error, cs)
        finally:
            if w is not None:
                w.kill()


def run(cs, d):
    """端点 /api/ai_browser/script 的本体（套 ai_browser._op）：参数夹限 → run_script。"""
    script = d.get("script")
    if not isinstance(script, str) or not script.strip():
        return _arg_error("缺少必填参数 script（一段 JS：函数体的写法，可以顶层 await、顶层 return）")
    if len(script.encode("utf-8", "replace")) > SCRIPT_MAX:
        return _arg_error("脚本太长（上限 %d KB，给了 %d KB）" % (
            SCRIPT_MAX // 1024, (len(script.encode("utf-8", "replace")) + 1023) // 1024))
    budget = _clamp(_number(d.get("timeout"), DEFAULT_BUDGET), MIN_BUDGET, MAX_BUDGET)
    max_len = int(_clamp(_number(d.get("max_len"), RESULT_DEFAULT), RESULT_MIN, RESULT_MAX))
    _ab._ui("ai_browser_op", op="script", text="")
    return run_script(cs, script, budget, max_len)


def _arg_error(text):
    return {"ok": True, "ran": False, "result": None, "logs": [], "steps": [], "images": [], "n_steps": 0,
            "elapsed": 0.0, "budget": 0.0, "error": {"code": "argument", "name": "BrowserError", "step": None,
                                                     "op": None, "message": text}, "scene": None}
