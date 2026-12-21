# -*- coding: utf-8 -*-
"""连接基类：串口/SSH 共用的通用层。
IO 层（打开/读/写/关闭/重连）由子类实现 _io_* 方法。通用层负责：
环形 buf、SSE 客户端、日志落盘、行切分入 buf、全屏检测、AI 感知挂载点。
v0.3.0：终端渲染走前端 xterm.js，后端推 raw 字节流 + 切逻辑行入 buf/日志。
"""
import os, queue, re, time, threading, uuid
from collections import deque
from datetime import datetime

from src import app_state as _st
from src.app_state import _next_seq
from .ansi_utils import strip_ansi, classify_line, _SCREEN_STRONG_RE, _SCREEN_ANY_RE


# ---- 日志定时兜底落盘 ----------------------------------------------
# 为什么不是每个连接起一个线程：连接数少（串口/SSH 通常个位数），但线程
# 每个都要一份栈+调度；模块级单例巡检所有活连接，开销恒定。
# 为什么 FLUSH_IDLE=3s：用户定调「超过 3s 没冲满 64K 就写」。实测单次
# flush 到内核 0.006ms（p95 0.007ms，不 fsync），3s 一次对 CPU/磁盘完全
# 无感；同时把「日志看不到最新几分钟」压到最多 3 秒。
FLUSH_IDLE = 3.0
_FLUSH_CHECK = 1.0        # 巡检间隔（1s 轮一次，命中条件才真 flush）
_flusher_started = False
_flusher_lock = threading.Lock()
_live_conns = []          # 弱引用不了（连接无 __weakref__ 顾虑），直接持引用
_live_conns_lock = threading.Lock()
# 所有连接共用的 SSE 订阅队列（前端终端只开一条 EventSource，按 item.port 分发）。
# 为什么共用：浏览器对同一来源的 HTTP/1.1 只给 6 条连接，额度按「AI 流 1 条 + harness 流
# 1～2 条 + 每个终端 1 条」来数——开到第 3～4 个 SSH 就占满，之后所有请求静默排队。
# 共用一条流后终端这一项恒定是 1 条，与开了几个无关。
_all_clients = []
_all_clients_lock = threading.Lock()
_CLIENT_Q_MAX = 10000


def _lane_key(item):
    """帧在订阅队列里的车道：输出按端口一条，控制帧按端口 + 类型一条。"""
    kind = item.get("kind")
    return ("raw", item.get("port")) if kind == "raw" else ("ctl", item.get("port"), kind)


class _SseQueue:
    """终端 SSE 的订阅队列：按到达顺序出队、总长有界，满了丢谁由这里定。

    合并流的每条订阅收的是全部连接的帧，「丢最旧」不能不分是谁的：
      · raw（输出）满时丢最旧的一条，从「队列里占得最多的端口」丢起，并列时丢正往里推的
        这个端口的——输出风暴只会丢自己的旧输出，安静终端已经排上的帧不动，中途才开始
        输出的终端也能占到一半；
      · connstate / screenctl 是状态不是数据，丢一条前端就停在旧状态上（断连遮罩撤不掉），
        不参与上面的丢弃；只有队列里一条 raw 都没有还是满了，才丢控制帧——覆盖同端口同类型
        的上一条，本车道没有上一条时丢全局最旧的一条。
    消费方只用 get / get_nowait / empty，语义同 queue.Queue 的这几个。
    """

    def __init__(self, maxsize):
        self._maxsize = maxsize
        self._cv = threading.Condition()
        self._head = None          # 双向链表，最旧在头；节点 = [前一个, 后一个, 帧, 车道键]
        self._tail = None
        self._size = 0
        self._lanes = {}           # 车道键 → deque[节点]；车道内次序与链表一致，头就是最旧的

    def put_nowait(self, item):
        key = _lane_key(item)
        with self._cv:
            # 新节点的前驱必须在锁内读：各连接的读线程并发投帧，锁外读到的前驱可能已经不是
            # 队尾——节点带着过期的前驱入链，之后删它会把别的节点从链表上摘掉
            e = [self._tail, None, item, key]
            if self._tail is None:
                self._head = e
            else:
                self._tail[1] = e
            self._tail = e
            self._size += 1
            self._lanes.setdefault(key, deque()).append(e)
            if self._size > self._maxsize:
                self._drop(self._victim(key))
            self._cv.notify()

    def get(self, timeout=None):
        with self._cv:
            end = None if timeout is None else time.monotonic() + timeout
            while self._head is None:
                if end is None:
                    self._cv.wait()
                    continue
                left = end - time.monotonic()
                if left <= 0 or not self._cv.wait(left):
                    raise queue.Empty
            e = self._head
            self._drop(e)
            return e[2]

    def get_nowait(self):
        return self.get(0)

    def empty(self):
        with self._cv:
            return self._head is None

    def qsize(self):
        with self._cv:
            return self._size

    def _victim(self, incoming):
        """该腾出去的节点（调用方持锁）。"""
        raws = [dq for k, dq in self._lanes.items() if k[0] == "raw"]
        if incoming[0] == "ctl" and not raws:
            own = self._lanes[incoming]
            # 全是控制帧：覆盖同类型的上一条；本车道只有刚来的这一条时丢全局最旧的一条
            return own[0] if len(own) > 1 else self._head
        biggest = max(len(dq) for dq in raws)
        if incoming[0] == "raw" and len(self._lanes[incoming]) == biggest:
            return self._lanes[incoming][0]    # 并列最大：丢自己的，正往里推的这个端口先让
        return next(dq for dq in raws if len(dq) == biggest)[0]

    def _drop(self, e):
        prev, nxt = e[0], e[1]
        if prev is None:
            self._head = nxt
        else:
            prev[1] = nxt
        if nxt is None:
            self._tail = prev
        else:
            nxt[0] = prev
        dq = self._lanes[e[3]]
        dq.popleft()                            # 车道头必是它自己：车道与链表同序
        if not dq:
            del self._lanes[e[3]]
        self._size -= 1


def register_conn(conn):
    """登记活跃连接（供定时 flush 巡检）。重复登记幂等。"""
    with _live_conns_lock:
        if conn not in _live_conns:
            _live_conns.append(conn)


def unregister_conn(conn):
    with _live_conns_lock:
        try:
            _live_conns.remove(conn)
        except ValueError:
            pass


def _unique_log_path(path):
    """原子占用一个不存在的日志文件名。

    原实现先 `os.path.exists` 再 `open(..., "w")`——检查和创建之间有竞态，
    且 999 个候选全撞后 path 仍是原值，照样截断覆盖。既然注释宣称「绝不
    覆盖」，代码就必须真的有这个保证：
      · O_CREAT|O_EXCL 是原子「创建或失败」，两个进程/线程抢同一名字只有
        一个拿到；
      · 拿不到就换 `<base>_1.log`、`_2.log`……由调用方接着试；
      · 极端情况（同一秒被占用上千次）退到 pid+纳秒后缀，仍不会覆盖。
    """
    base, ext = os.path.splitext(path)
    for cand in [path] + ["%s_%d%s" % (base, i, ext) for i in range(1, 1000)]:
        try:
            fd = os.open(cand, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            continue
        except OSError:
            break              # 目录不可写等：交给调用方的 open() 报真错
        else:
            os.close(fd)
            return cand
    # 病态兜底：纳秒级唯一名，绝不复用已存在的文件
    return "%s_%d_%d%s" % (base, os.getpid(), time.time_ns(), ext)


def _flusher_loop():
    """模块级巡检线程：只对「有未落盘数据且已静默 > FLUSH_IDLE 秒」的连接
    flush。风暴期块满自动落盘，这里缓冲区是空的或刚写过，代价为零。"""
    global _flusher_started
    while True:
        try:
            time.sleep(_FLUSH_CHECK)
            with _live_conns_lock:
                conns = list(_live_conns)
            now = time.time()
            for c in conns:
                if not getattr(c, "recording", False):
                    continue
                fp = getattr(c, "log_fp", None)
                if not fp or fp.closed:
                    continue
                at = getattr(c, "_log_dirty_at", 0)
                # 这一读故意在锁外：脏读的后果只有「这轮
                # 少 flush 或多 flush 一次」——下一轮把 `晚/早一轮` 抹平，
                # 而 flush 本身幂等。若把读挪进 log_lock，巡检就要持有每个
                # 连接的锁做判断，反而和写入路径抢锁。写侧置位在锁内，读侧
                # 锁外只看单调时间戳，不会读到撕裂值（GIL 下 float 赋值原子）。
                if not at or now - at < FLUSH_IDLE:
                    continue
                with c.log_lock:
                    try:
                        fp.flush()
                        c._log_dirty_at = 0     # 已落盘，等下次写入再置
                    except Exception:
                        pass
        except Exception:
            pass


def _ensure_flusher():
    """懒启动巡检线程（首次开日志时才起，纯 claude 会话不占线程）。"""
    global _flusher_started
    if _flusher_started:
        return
    with _flusher_lock:
        if _flusher_started:
            return
        _flusher_started = True
    threading.Thread(target=_flusher_loop, daemon=True,
                     name="log-flusher").start()



def _fanout(queues, item):
    """向一组 SSE 队列投递。队列满时丢谁由 _SseQueue 自己定，这里只管投，永不丢订阅者。"""
    for q in queues:
        try:
            q.put_nowait(item)
        except Exception:
            pass


def _snapshot_all_clients():
    with _all_clients_lock:
        return list(_all_clients)


def conn_state_frame(port_id, gen, state, detail=""):
    """合并流上的一帧连接状态。字段与 BaseConnection._emit_conn_state 发的一样：前端只有一处
    按状态分发，分不清也不需要分「这帧是谁发的」。建连还没出连接对象时（建成了、没建成）
    用它——没有 self 可依附。"""
    return {"kind": "connstate", "port": port_id, "ts": int(time.time() * 1000),
            "state": state, "detail": detail, "gen": gen}


def push_conn_state(port_id, gen, state, detail=""):
    """把一帧连接状态只投给合并流的订阅者（不带单连接订阅：没有连接对象，无从取它的订阅表）。"""
    _fanout(_snapshot_all_clients(), conn_state_frame(port_id, gen, state, detail))


def add_all_client():
    """登记一条覆盖全部连接的 SSE 订阅（/api/stream 不带 port_id）。"""
    q = _SseQueue(_CLIENT_Q_MAX)
    with _all_clients_lock:
        _all_clients.append(q)
    return q


def remove_all_client(q):
    with _all_clients_lock:
        try:
            _all_clients.remove(q)
        except ValueError:
            pass

class BaseConnection:
    kind = "serial"  # 子类覆盖
    gen = None       # 连接代次；__init__ 里每条连接取一个不重复的值
    # 判存活的类默认值：绕过 __init__ 造出来的对象没有实例属性，按活的办（与代次缺一边
    # 照常发同一口径）。真实连接在 __init__ 里置 True、close() 里置 False，轮不到它
    alive = True

    def __init__(self, port_id, gen=None):
        self.port_id = port_id
        self.port = port_id
        self.baud = None
        self.lock = threading.Lock()
        self.buf = deque(maxlen=200000)
        self.buf_lock = threading.Lock()
        self.clients = []          # SSE 队列列表
        self.clients_lock = threading.Lock()
        self.cmd_history = deque(maxlen=200)
        self.recording = True
        self.log_fp = None
        self.log_lock = threading.Lock()
        self.log_path = None
        self.alive = True
        # 连接代次：端口 ID 关掉后会被同目标的下一次连接原样复用，而合并流只按 ID 路由——
        # 旧连接的读线程还堵在重连的网络 IO 里时发出来的帧，会落到同 ID 的新终端上。
        # 这个值随建连响应交给前端、随每一帧带回，前端对不上就丢。建连走接口时由发起方
        # 先定好传进来：接口在连接建好之前就要把它交给前端（响应里带着），读线程发第一帧
        # 之前它必须已经是这一个值，所以不能等构造完再改
        self.gen = gen or uuid.uuid4().hex
        # 全屏应用（top/htop）期间：buf 不追加逐行，但 raw 流照推
        self.screen_mode = False
        self.screen_last = 0.0
        # 智能流式解码缓冲：疑似跨 chunk 的不完整 UTF-8 尾部（见
        # _smart_decode——替代原 codecs replace 增量解码器，二进制流不再
        # 把 ASCII 卷进替换字符）
        self._dec_buf = b""
        # IO 句柄（子类在 _io_open 中设置）
        self._io_handle = None
        # 重连节奏控制：首次异常报原因，失败退避 3s 起指数翻倍至 60s；
        # _reconn_kick 被外部（按 R）置位可中断等待立即重试
        self._reconn_first = True
        self._reconn_backoff = 3
        self._reconn_kick = threading.Event()
        self._reconn_lock = threading.Lock()
        self._reconn_inflight = False

    # ---- IO 层：子类实现 ----
    # （_smart_decode 为模块级函数，见文件尾）
    def _io_open(self):
        """打开连接，设置 self._io_handle。子类实现。"""
        raise NotImplementedError
    def _io_read_chunk(self):
        """读一块字节，返回 bytes（无数据返回 b''）。子类实现。"""
        raise NotImplementedError
    def _io_write(self, data: bytes):
        """写字节。子类实现。"""
        raise NotImplementedError
    def _io_close(self):
        """关闭连接。子类实现。"""
        raise NotImplementedError
    def _io_reconnect(self):
        """重连。子类实现。返回 True 表示成功。"""
        raise NotImplementedError
    def _io_break(self):
        """发送 BREAK 信号（链路层中断，不是 Ctrl-C 字符）。

        默认不支持——抛 NotImplementedError，由 API 层转成「该连接类型不支持」。
        物理串口：pyserial 的 send_break（TX 拉低一段时长，正是设备侧识别 magic
        key / bootloader 中断的方式）。Telnet：IAC BRK（RFC 854）。
        SSH：paramiko 没有通道 BREAK，只能按 Ctrl-C 字符语义处理，不在此声明。
        """
        raise NotImplementedError("该连接类型不支持 BREAK")

    def _start_log(self):
        log_dir = _st.LOG_DIR  # 模块属性访问：跟随 api_log_dir 运行时改目录（立即生效）
        os.makedirs(log_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe = re.sub(r"[^a-zA-Z0-9_]", "_", self.port_id)
        path = os.path.join(log_dir, f"serial_{safe}_{ts}.log")
        # 同一秒内连续 new_log（或同端口名并发重连）会撞名——
        # open(..., "w") 直接把正在用的旧日志**截断覆盖**，等于静默丢日志
        #（用户实锤「日志缺失」的一个隐蔽来源）。撞名就加序号，绝不覆盖。
        # 999 次全撞后 path 保持原值再 open("w") 会覆盖已有日志——
        # 照样截断，注释比代码强硬。改为用 O_EXCL 原子占位：谁先创建谁用，
        # 撞了换下一个名字，永不可能落到「覆盖已有文件」的分支。
        self.log_path = _unique_log_path(path)
        # 原子占位（O_EXCL）已建出空文件；下面用 "w" 打开它——占位保证这个
        # 名字属于本连接，不存在他人的内容可被截断。
        # buffering 1(行缓冲)→64KB 块缓冲：行缓冲+append_line 的
        # 显式 flush 让每行日志刷盘两次（SSH 输出风暴实锤）
        # 时每秒数千次刷盘打满磁盘 IO，多连接场景整机卡顿分钟级。块缓冲后
        # 系统调用降 ~千倍；代价：进程异常退出丢尾部 <64KB 日志（可接受，
        # 崩溃排查另有 traceback 渠道），正常关闭/停止记录不受影响
        #
        # 64KB 块缓冲不落盘的话「SSH 没断、日志缺最新几分钟」（用户实锤）。
        # 缓冲在**低频**日志下永远攒不满——实测一行典型设备日志约 68 字节，
        # 要 952 行才落一次盘；几秒一行的设备跑几分钟只有几 KB，全躺在
        # Python 用户态缓冲里，磁盘上一个字都没有。这跟「日志实时性」是
        # 两回事：读线程一直在实时收，只是不落盘。
        # 修：保留 64KB 缓冲（风暴防护不动），另加**定时兜底 flush**——
        # 每秒巡检，超过 FLUSH_IDLE 秒没有新数据落盘就 flush 一次。实测
        # flush 到内核（不 fsync）单次 0.006ms / p95 0.007ms，比写一行日志
        # 本身还便宜；风暴期块满自然落盘，定时器到点时缓冲区是空的，
        # 代价为零。低频场景最多滞后 FLUSH_IDLE 秒。
        self.log_fp = open(self.log_path, "w", encoding="utf-8", buffering=65536)
        self.log_fp.write(f"# 串口日志 {self.port_id} 开始 {datetime.now().isoformat()}\n")
        self._log_dirty_at = time.time()   # 上次写入数据（未落盘）的时刻
        _ensure_flusher()

    def append_line(self, raw_line, local_echo=False):
        """把一行逻辑文本追加进 buf/日志。raw_line 为含 ANSI 的原始行文本。

        注意：终端 SSE 走 raw 流（_push_raw），不经过这里；AI 全局流由
        下方的 _patched_append hook 转发，这里只管 buf + 日志。
        """
        ts_ms = int(time.time() * 1000)
        clean = strip_ansi(raw_line)
        tag = "input" if local_echo else classify_line(clean)
        item = {"seq": _next_seq(), "ts": ts_ms, "text": clean, "tag": tag, "port": self.port_id}
        with self.buf_lock:
            self.buf.append(item)
        if self.recording and self.log_fp:
            with self.log_lock:
                try:
                    # 写 clean（已去 ANSI）而非 raw_line，否则日志回看会带 \x1b[...m 转义码
                    # 去显式 flush（块缓冲批量落盘；风暴期每行两次刷盘
                    # 是多连接整机卡顿的主凶）
                    self.log_fp.write(f"{ts_ms}\t{tag}\t{clean}\n")
                    # 只记时间戳，不 flush——由模块级巡检线程按 FLUSH_IDLE
                    # 兜底落盘（见 _flusher_loop）
                    self._log_dirty_at = time.time()
                except Exception:
                    pass

    def _push_raw(self, text, last=False):
        """把一段原始字节流（已 decode 为 str）推给本连接所有 SSE 客户端。
        队列满时丢谁见 _SseQueue；客户端不会被移除——它仍在消费，只是瞬时积压。"""
        ts_ms = int(time.time() * 1000)
        item = {"kind": "raw", "port": self.port_id, "ts": ts_ms, "data": text, "last": last,
                "gen": self.gen}
        with self.clients_lock:
            targets = list(self.clients)
        _fanout(targets + _snapshot_all_clients(), item)

    def _emit_screen_control(self, state):
        """推全屏模式控制事件（enter/exit）。"""
        ts_ms = int(time.time() * 1000)
        item = {"kind": "screenctl", "port": self.port_id, "ts": ts_ms, "state": state,
                "gen": self.gen}
        with self.clients_lock:
            targets = list(self.clients)
        _fanout(targets + _snapshot_all_clients(), item)

    def _emit_conn_state(self, state, detail=""):
        """推连接状态事件给前端（断连 overlay / 重连提示）。
        state: "down"（断连，overlay 盖终端）/ "retrying"（自动重连中）/
        "up"（重连成功，撤 overlay）。detail 为人类可读原因。
        已关闭的连接不发：读线程还堵在重连的网络 IO 里时 close() 到达，它醒来后照样走到
        「重连失败」——这一帧发出去，按端口 ID 路由的合并流会把它交给同 ID 的新终端。"""
        if not self.alive:
            return
        item = conn_state_frame(self.port_id, self.gen, state, detail)
        with self.clients_lock:
            targets = list(self.clients)
        _fanout(targets + _snapshot_all_clients(), item)

    def reconnect_now(self):
        """外部触发立即重连（前端按 R）：置 kick 事件中断当前退避等待，
        并在独立线程跑一次重连——不阻塞 API 调用方。手动断开(alive=False)时无效。
        返回 True 表示已触发（alive 且允许重连）。"""
        if not self.alive:
            return False
        # 子类声明不重连（_io_reconnect 返回 False）时也允许试——统一走 _io_reconnect
        self._reconn_kick.set()
        threading.Thread(target=self._reconnect_once, daemon=True).start()
        return True

    def _reconnect_once(self):
        """立即重连一次（不占用 reader 的退避节奏）：与 reader 的重连互斥靠
        _reconn_inflight 标志——两路并发重连会交叉 close/open 同一通道，必炸。
        reader 侧进入 _io_reconnect 前同样检查该标志（见 _reader_loop）。"""
        with self._reconn_lock:
            if self._reconn_inflight:
                return
            self._reconn_inflight = True
        try:
            try:
                if self._io_reconnect():
                    self._reconn_first = True
                    self._reconn_backoff = 3
                    self._emit_conn_state("up", "重连成功")
                else:
                    self._emit_conn_state("retrying", "重连失败，将继续自动重试")
            except Exception as re:
                self._emit_conn_state("retrying", f"重连失败: {re}")
        finally:
            self._reconn_inflight = False

    def _reader_reconnect(self):
        """reader 循环的重连入口：与手动 R 的 _reconnect_once 互斥。
        手动重连进行中时跳过本轮（手动路径已 emit 状态，不重复）。"""
        with self._reconn_lock:
            if self._reconn_inflight:
                return None   # 手动重连在跑：本轮跳过
            self._reconn_inflight = True
        try:
            try:
                return self._io_reconnect()
            finally:
                self._reconn_inflight = False
        except Exception:
            self._reconn_inflight = False
            raise

    def _reader_loop(self):
        """通用读循环：取字节 → 全屏检测 → 解码 → 推 raw → 切行入 buf/日志。
        IO 层由 _io_read_chunk 提供；异常由 _io_reconnect 处理。
        v2.2.1：解码改走 _smart_decode（ASCII 永不被吞、非法高位字节输出
        '.'），行缓冲随之为字符级——cat 二进制分区（如 /dev/part/env 的
        GBK 内容）不再整屏 � 且 ASCII 全可见（用户实锤）。"""
        partial = ""   # 尚未遇到 \n 的字符累积（行缓冲，已解码）
        while self.alive:
            try:
                chunk = self._io_read_chunk()
                if chunk:
                    # ---- 全屏应用检测（仅控制前端 xterm 提示条，不再抑制 buf）----
                    if not self.screen_mode and _SCREEN_STRONG_RE.search(chunk):
                        self.screen_mode = True
                        self.screen_last = time.time()
                        self._emit_screen_control("enter")
                    if self.screen_mode:
                        if _SCREEN_ANY_RE.search(chunk):
                            self.screen_last = time.time()
                        if b"\n" in chunk and not _SCREEN_ANY_RE.search(chunk):
                            self.screen_mode = False
                            self._emit_screen_control("exit")
                        elif (time.time() - self.screen_last) > 12:
                            self.screen_mode = False
                            self._emit_screen_control("exit")
                    # ---- 解码一次，raw 流与行缓冲共用（同源一致）----
                    text, self._dec_buf = _smart_decode(self._dec_buf, chunk)
                    self._push_raw(text)
                    partial += text
                    if len(partial) > 65536:
                        self.append_line(partial)
                        partial = ""
                    while "\n" in partial:
                        line, partial = partial.split("\n", 1)
                        if line.endswith("\r"): line = line[:-1]
                        if "\r" in line: line = line.rsplit("\r", 1)[-1]
                        self.append_line(line)
                    while "\r" in partial:
                        idx = partial.rfind("\r")
                        if idx == len(partial) - 1:
                            break
                        # \r 前的内容（进度条覆盖的旧行）也保留，\r 后的是新内容
                        before = partial[:idx]
                        after = partial[idx+1:]
                        if before:
                            self.append_line(before)
                        if after:
                            self.append_line(after)
                        partial = ""
                else:
                    if self.screen_mode and (time.time() - self.screen_last) > 12:
                        self.screen_mode = False
                        self._emit_screen_control("exit")
                    # 空转 sleep 50ms：数据到达最坏延迟 50ms（低于人感知阈值 ~100ms），
                    # 空闲唤醒频率 ~20 次/秒，兼顾交互响应与 CPU 占用（之前 0.2s 阻塞读太迟钝）
                    time.sleep(0.05)
            except Exception as e:
                # IO 异常：持续重连直至成功或手动断开（仅 alive 时）。
                # 首次异常报原因 + 推「断连」状态给前端盖 overlay；后续重试只报节奏。
                # 按 R 置 _reconn_kick 可随时中断退避等待立即重试。
                if not self.alive:
                    break
                if self._reconn_first:
                    self._reconn_first = False
                    self.append_line(f"[reader] 连接异常: {e}，开始自动重连...")
                    self._emit_conn_state("down", str(e))
                    # 2.4.4：断连原因进调试日志（排障第一现场）
                    try:
                        from src.core import backend_log
                        backend_log.warn("conn", "%s 连接异常：%s: %s" % (
                            self.port_id, e.__class__.__name__, e))
                    except Exception:
                        pass
                # 可中断等待（kick 置位立即醒）
                self._reconn_kick.wait(2)
                self._reconn_kick.clear()
                if not self.alive:
                    break
                try:
                    ok = self._reader_reconnect()
                    if ok is None:
                        # 手动 R 的重连正在跑：短等它出结果（它成功会 emit up）
                        self._reconn_kick.wait(1)
                        self._reconn_kick.clear()
                    elif ok:
                        self._reconn_first = True  # 重连成功：下次异常重新报原因
                        self._reconn_backoff = 3
                        self.append_line(f"[reader] 重连成功")
                        self._emit_conn_state("up", "重连成功")
                    else:
                        # 子类 _io_reconnect 内部已做指数退避等待；失败后稍歇再进入下一轮，
                        # 现在读层句柄为 None 会抛 EOFError 驱回这里，重试不再中断
                        self.append_line(f"[reader] 重连失败，{self._reconn_backoff}s 后重试...")
                        self._emit_conn_state("retrying", f"重连失败，{self._reconn_backoff}s 后自动重试（按 R 立即重连）")
                        self._reconn_kick.wait(self._reconn_backoff)
                        self._reconn_kick.clear()
                        self._reconn_backoff = min(self._reconn_backoff * 2, 60)
                except Exception as re:
                    self.append_line(f"[reader] 重连失败: {re}，{self._reconn_backoff}s 后重试...")
                    self._emit_conn_state("retrying", f"重连失败: {re}（按 R 立即重连）")
                    self._reconn_kick.wait(self._reconn_backoff)
                    self._reconn_kick.clear()
                    self._reconn_backoff = min(self._reconn_backoff * 2, 60)

    def send_raw(self, data: bytes):
        self._io_write(data)

    def send_break(self):
        """发 BREAK（魔法键 / bootloader 中断）。子类实现 _io_break。"""
        self._io_break()

    def send_cmd(self, cmd, newline=True):
        with self.buf_lock:
            if cmd.strip():
                self.cmd_history.append(cmd)
        payload = cmd.encode("utf-8")
        if newline: payload += b"\r\n"
        self.send_raw(payload)

    def add_client(self):
        q = _SseQueue(_CLIENT_Q_MAX)
        with self.clients_lock:
            self.clients.append(q)
        return q

    def remove_client(self, q):
        with self.clients_lock:
            try: self.clients.remove(q)
            except Exception: pass

    def get_buffer(self, n=500):
        with self.buf_lock:
            return list(self.buf)[-n:]

    def get_buffer_after(self, after_seq, n=500):
        """取 seq > after_seq 的所有行（时间正序），用于取某次命令后的新输出。"""
        with self.buf_lock:
            return [it for it in self.buf if it["seq"] > after_seq]

    def get_buffer_before(self, before_seq, n=500):
        """取 seq < before_seq 的最近 n 行（时间正序），返回 (lines, has_more)。"""
        res = []
        with self.buf_lock:
            for it in reversed(self.buf):
                if it["seq"] < before_seq:
                    res.append(it)
                    if len(res) >= n:
                        break
        res.reverse()
        has_more = len(res) == n
        return res, has_more

    def search_lines(self, q, limit=200, before_seq=0):
        """在 buf 全量搜索关键字，返回命中行 + 总数。大小写不敏感。"""
        if not q:
            return {"total": 0, "lines": [], "has_more": False}
        pat = re.compile(re.escape(q), re.IGNORECASE)
        res = []
        total = 0
        with self.buf_lock:
            for it in self.buf:
                if it["seq"] < before_seq:
                    continue
                if pat.search(it["text"]):
                    total += 1
                    if len(res) < limit:
                        res.append(it)
        has_more = total > limit
        return {"total": total, "lines": res, "has_more": has_more}

    def get_history(self):
        with self.buf_lock:
            return list(self.cmd_history)

    def clear_buffer(self):
        with self.buf_lock:
            self.buf.clear()

    def new_log(self):
        with self.log_lock:
            if self.log_fp:
                try:
                    self.log_fp.flush()   # 切文件前先落盘，别丢尾巴
                    self.log_fp.close()
                except Exception: pass
        self._start_log()
        return self.log_path

    def start(self):
        """打开 IO + 启动读线程 + 开始日志。子类 __init__ 后调用。
        _start_log 失败（如 LOG_DIR 指向的网络盘掉线）降级为无日志继续跑——
        异常逃逸会留下半构造对象（已开句柄+读线程）无人 close，COM 口占死。"""
        self._io_open()
        self.reader = threading.Thread(target=self._reader_loop, daemon=True)
        self.reader.start()
        try:
            self._start_log()
        except Exception:
            self.log_fp = None
        register_conn(self)   # 供定时 flush 巡检

    def close(self):
        self.alive = False
        # 2.4.4：连接生命周期进调试日志（点版本号查看）——断连时刻/端口是
        # 排障最常问的两个信息，此前只散在各自模块的 print 里。
        try:
            from src.core import backend_log
            backend_log.log("conn", "关闭连接 %s（kind=%s）"
                            % (self.port_id, getattr(self, "kind", "?")), "info")
        except Exception:
            pass
        # 唤醒滞留在退避等待的 reader（kick.wait 立即返回，alive=False 让它退出）
        self._reconn_kick.set()
        time.sleep(0.1)
        try:
            self._io_close()
        except Exception: pass
        # join 读线程，避免它在已关的句柄上继续读并触发隐式重连
        try:
            if hasattr(self, "reader") and self.reader.is_alive():
                self.reader.join(timeout=1.0)
        except Exception: pass
        with self.log_lock:
            if self.log_fp:
                try:
                    # 关闭必 flush——64KB 缓冲里可能压着最后几 KB，
                    # 直接 close 会丢（用户实锤「日志缺最新内容」的同族问题）
                    self.log_fp.flush()
                    self.log_fp.close()
                except Exception: pass
                self.log_fp = None
        unregister_conn(self)   # 移出定时 flush 巡检表


# ---------------------------------------------------------------------------
# 智能流式解码：UTF-8 优先、逐字节兜底（用户定调「能显示的 ASCII 全显示」）
# 替代 codecs utf-8 errors=replace 增量解码：后者遇 GBK 等非 UTF-8 流整屏
# U+FFFD，且 0xC2+ 起始字节会把后续 ASCII 卷进替换序列吞掉。规则：
# - ASCII（含 \r\n\t/ESC 等控制字符）逐字节透传——xterm/日志链原有行为不变
# - 合法 UTF-8 多字节序列（中文等）整段解码原样输出
# - 非法/孤立高位字节输出 '.'（可见占位，hexdump 观感）；尾部疑似跨 chunk
#   的不完整序列留缓冲下轮续（上限 8 字节，防乱码流死攒）
# ---------------------------------------------------------------------------
def _smart_decode(buf, chunk):
    """buf=上轮遗留尾部字节，chunk=本轮新字节。返回 (text, rest)。"""
    data = buf + chunk
    out = []
    i, n = 0, len(data)
    while i < n:
        b = data[i]
        if b < 0x80:
            out.append(chr(b))
            i += 1
            continue
        ln = 2 if b <= 0xDF else 3 if b <= 0xEF else 4 if b <= 0xF7 else 0
        if ln == 0:
            out.append(".")     # 0x80-0xBF 孤立续字节 / 0xF8+ 非法起始
            i += 1
            continue
        if i + ln > n:
            rest = data[i:]
            if len(rest) > 8:   # 攒超 8B 仍不完整=乱码流，可见化清空
                out.append("." * len(rest))
                return "".join(out), b""
            return "".join(out), rest
        try:
            out.append(data[i:i + ln].decode("utf-8"))
            i += ln
        except UnicodeDecodeError:   # overlong/非法序列（0xC0 0xC1 0xF5-0xF7 等）
            out.append(".")
            i += 1
    return "".join(out), b""
