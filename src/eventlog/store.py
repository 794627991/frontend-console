# -*- coding: utf-8 -*-
"""每会话事件存储（方案对照 ZCode in-memory-session-event-store.ts）。

三件事：
1. seq 唯一来源——分配在锁内（修 v2.x 竞态：reader 线程/HTTP handler/
   peer 轮询并发 emit 时 `self._seq += 1` 在锁外，同号与乱序都会让前端
   防重放守卫吞事件）；
2. append-only 保留窗——deque(maxlen=retention)，逐出即推进 floor_seq
   （断点续传的有效 base 下界，对照 conversation-topic-publisher.ts:522）；
3. 纯函数投影——append 时顺手过 reducer，live/重放/快照共用同一归约
   （对照 event-reducer.ts：状态唯一所有者，业务侧不再散落 busy 旗）。

计数器只增不减：瞬态淘汰/窗口逐出都不回拨 last_seq——否则下次分配出
重复 seq，前端守卫整批吞事件（v2.35.2 事故的机制化防线）。
"""
from collections import deque
import logging as _logging
import os
import re as _re
import threading as _threading

_log = _logging.getLogger(__name__)

from .journal import SessionJournal
from . import journal as _j
from .types import (SessionEventType, make_envelope, new_epoch,
                    TurnWindowRetention)

# wseq 高水位独立小文件目录：放 HOME_DIR 下与 meta 同级
# （用户数据目录，重启存活）；不进 meta 是为了同步写——meta 是全量读写，
# 每条事件都同步会让流式 token 变成磁盘风暴。
from src import app_state as _st
_WSEQ_DIR = os.path.join(_st.STATE_DIR, "v4wseq")
# 会话持久日志的目录（每会话每代一个文件，见 journal.py）
_JOURNAL_DIR = os.path.join(_st.DATA_DIR, "journal")

# `_save_wseq` 的句柄/游标是**跨对象**共享的底层资源
# （`_commit` 持 feed._lock，`restore` 持 store._lock——两把不同的锁，
# 会并发进到这里）。lseek+write 是两步操作，并发下会互相穿插导致写错
# 位置，必须串行化。单把全局锁，临界区只有两次 syscall，开销可忽略。
_WSEQ_FD_LOCK = _threading.Lock()


def _safe_name(sid):
    """sid → 安全文件名（只保留字母数字与 -_，其余转下划线）。"""
    return _re.sub(r"[^A-Za-z0-9_-]", "_", str(sid or "anon"))[:80] or "anon"


def drop_wseq_file(sid):
    """会话删除时清掉它的 wseq 高水位文件（否则长期累积孤儿小文件）。
    幂等：文件不存在不算错。"""
    try:
        os.remove(os.path.join(_WSEQ_DIR, "%s.wseq" % _safe_name(sid)))
    except Exception:
        pass


def drop_journal(sid):
    """会话删除时清掉它的全部日志文件——含换代留下的旧代（它们到这一步
    才清：回退之后旧代文件还占着位，但读侧按当前代际找文件，不会读错）。
    主投影的冻结区（harness.v4freeze，日志前缀的物化）跟着日志走，一并清。幂等。"""
    import glob as _glob
    try:
        # 冻结区索引是先写 .tmp 再原子替换的：崩在替换之前留下的那个也一并清
        pats = ("%s.*.jsonl", "%s.*.jsonl.void", "%s.*.frozen.bin", "%s.*.frozen.json", "%s.*.frozen.json.tmp")
        for pat in pats:
            for p in _glob.glob(os.path.join(_JOURNAL_DIR, pat % _safe_name(sid))):
                try:
                    os.remove(p)
                    _j.VOID_MARK_LOST.discard(p)
                except Exception:
                    pass
        # 还留着的就是没删掉的（文件被占用）：说一声，别让它悄悄留在数据目录里
        left = [p for pat in pats for p in _glob.glob(os.path.join(_JOURNAL_DIR, pat % _safe_name(sid)))]
        if left:
            _log.warning("会话删除之后持久日志没删掉（文件被占用？）：%s", left)
    except Exception:
        pass


def _bind_journal(store, epoch, rewound=False):
    """给账本换一份日志。新建、按 meta 续代、换代三种情形都只走这里——
    开写号在这一个点定下来：之后才新建文件的话，标记行写的就是这个号。"""
    old = getattr(store, "journal", None)
    if old is not None:
        old.close()
    store._journal_head = store._last_seq
    store.journal = SessionJournal(store.sid, epoch, _JOURNAL_DIR,
                                   rewound=rewound)

# microcompact 阈值：保留窗字节总量超过 COMPACT_BYTES 且新回合
# 已开跑时，把**旧回合**的超大 cli_stream 负载就地折叠（正文/工具输出留
# 头尾各 200 字符）。只影响后来者（断线重连 replay / 慢订阅者回放）——已
# 广播出去的 live 流不受影响；live DOM 渲染兜底在持久真源（转写 jsonl）。
COMPACT_BYTES = 1536 * 1024          # 保留窗字节上限（约 1.5MB）——超过它且新回合开始时折叠旧回合的超大事件
COMPACT_EVENT_BYTES = 4096           # 单事件超过该值才算「超大」
COMPACT_KEEP = 200                   # 折叠保留的头/尾字符数
# 字节硬上限：折叠只管旧回合的超大 cli_stream，折不下去的（别的大事件）由它兜底——超了从最老的整条丢，
# 当前回合的不丢（它自己超限时等它收口、下一回合开始再丢）。丢过之后 floor 跟着推进（按序号轮询的订阅者据此
# 知道自己越窗了）
WINDOW_BYTES_MAX = 8 * 1024 * 1024


def _fold_text(s, keep=COMPACT_KEEP):
    """头尾各留 keep 字符，中间替换为折叠标记。返回 (新文本, 折掉的字节数)。"""
    s = str(s)
    if len(s) <= keep * 2 + 64:
        return s, 0
    marker = "\n…（旧回合输出已折叠 %d 字节，完整内容见消息流/转写）…\n" % len(s.encode("utf-8"))
    return s[:keep] + marker + s[-keep:], len(s.encode("utf-8"))


def _measure(env):
    """一条信封落盘占多少字节（与日志追加的序列化同一口径；算不出来按 256 粗估）。"""
    import json as _json
    try:
        return len(_json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
    except Exception:
        return 256


class SessionEventStore(object):
    """单会话 append-only 事件日志：内存里一个保留窗（续传、轮询用）+ 盘上
    一份逐条追加的持久日志（SessionJournal，重建用）。窗口会丢掉旧事件，
    盘上那份不会。"""

    def __init__(self, sid, retention=2000, epoch=None, start_seq=0):
        self.sid = sid
        self.retention = int(retention)
        self._lock = __import__("threading").Lock()
        self._events = deque(maxlen=self.retention)
        self._wlen = deque(maxlen=self.retention)   # 与事件窗平行：每条此刻的字节数（字节账摘账用；折叠后按折完的改）
        self._last_seq = int(start_seq)
        self._floor_seq = self._last_seq      # 保留窗内最老 seq-1 语义：base >= floor 才可续传
        self.epoch = epoch or new_epoch()
        self.retention_policy = TurnWindowRetention()
        self.evicted_events = 0
        self._bytes = 0                 # 保留窗的字节账（append 累加每条的字节数；写不成的那条按它本来会落盘的字节数记）
        # v4 投影投递序号的高水位。v4 客户端的续传游标
        # 是「投递序号 wseq」而不是事件 seq，两者空间独立。重建 feed 时
        # 新起点必须严格大于**上一代发过的任何 wseq**，否则旧游标会合法
        # 落进新空间（静默丢历史 + rowId 撞号）。账本 seq 无法推算该值
        # （wseq 与 seq 的偏移逐代累积），必须持久化。
        self._wseq_hwm = 0
        # wseq 高水位**同步**落独立小文件。
        # 为什么不能靠 meta 的异步 sync_meta：
        #   ① 冷建补放走的是 feed.ingest→_commit，不经 v4_ingest_main，
        #      异步路径根本不知道有变更（实测 40 条补放的 wseq 从不落盘）；
        #   ② 异步窗口内崩溃，重启 base = persisted+2 可能 ≤ 客户端游标，
        #      首批新事件拿到已被消费的 wseq → 静默吞消息（实测 lag≥3 丢 1-2 条）。
        # 独立小文件（每 sid 一个，几十字节）同步写，代价远低于全量 meta
        # 读盘+合并+原子写；且删除会话时随 meta 一起清，不会复活幽灵。
        self._wseq_path = os.path.join(_WSEQ_DIR, "%s.wseq" % _safe_name(sid))
        self._wseq_written = 0          # 已落盘值（避免无变更重复写）
        self._wseq_fd = None            # 常开的定长覆盖句柄（见 _save_wseq）
        self._wseq_closed = False       # 会话删除后置位：拒绝重建孤儿文件
        self._load_wseq()
        self.compacted_events = 0       # microcompact 命中计数（stats/测试观测）
        self.byte_dropped = 0           # 字节硬上限兜底丢掉的事件条数（测试观测）
        self.journal = None
        _bind_journal(self, self.epoch)

    # ---- wseq 高水位持久化 ----
    @property
    def wseq_hwm(self):
        return self._wseq_hwm

    @wseq_hwm.setter
    def wseq_hwm(self, v):
        """**同步**落盘：所有写入方（v4feed._commit 的 live 与冷建补放、
        restore、v4hub）一律经过这里，不存在「某条路径忘了持久化」。
        只写增长值（`_save_wseq` 内部比 `_wseq_written`）。"""
        v = int(v or 0)
        self._wseq_hwm = max(self._wseq_hwm, v)
        self._save_wseq(self._wseq_hwm)

    def _load_wseq(self):
        try:
            with open(self._wseq_path, encoding="utf-8") as f:
                self.wseq_hwm = max(self._wseq_hwm,
                                    int((f.read() or "0").strip()))
        except Exception:
            pass
        self._wseq_written = self._wseq_hwm

    def close_wseq(self):
        """释放常开句柄并**永久关停**本对象的 wseq 落盘（会话删除时调）。
        幂等。置 `_wseq_closed` 后，在飞的 `_commit` 迟到调 setter 也不会
        `O_CREAT` 重建孤儿文件（十六次全审，一般级）。"""
        with _WSEQ_FD_LOCK:
            self._wseq_closed = True
            fd, self._wseq_fd = self._wseq_fd, None
            if fd is not None:
                try:
                    os.close(fd)
                except Exception:
                    pass

    def _read_disk_wseq(self):
        """读盘上当前高水位（供跨对象单调守卫用）。失败返回 0。

        有常开句柄就在它上面读：每条事件提交都会走到这里，另开一次文件要两三百微秒，句柄上定位加读
        只有几微秒——重放一个上万条事件的会话，光这一项就差两三秒。调用方持 _WSEQ_FD_LOCK，
        这里的定位不会和写交错。"""
        fd = self._wseq_fd
        if fd is not None:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                return int(os.read(fd, 64).strip() or b"0")
            except Exception:
                return 0
        try:
            with open(self._wseq_path, encoding="utf-8") as f:
                return int((f.read() or "0").strip() or 0)
        except Exception:
            return 0

    def _save_wseq(self, v):
        """同步落盘。**性能关键**：常开 fd + 定长文本覆盖写（实测 0.01ms，
        而 ``open+write+os.replace`` 是 15ms——流式 token 每秒数十条事件，
        后者会直接拖垮对话）。

        定长编码：20 位零填充整数。高位补零后写入，读侧 ``int()`` 天然吃
        前导零；字符串总是 20 字节，``lseek(0)+write`` 完整覆盖旧值，不会
        出现「新值比旧值短 → 尾部残留旧数字」（如 1000 覆盖 999 变 10009）。

        失败不抛：持久化是正确性增强而非前置条件。但**失败必须留痕**
        （十六次全审：实测静默失败 → 重启后旧游标被放行 → 40 条消息
        全部静默丢失且无任何日志）。调用方另有账本 seq 作第二下界，
        见 v4hub 建 feed 处的 `max(wseq_hwm, last_seq)`。"""
        v = int(v)
        blob = ("%020d" % v).encode("ascii")
        with _WSEQ_FD_LOCK:      # 守卫 + lseek+write 必须整体原子
            # 单调守卫必须在锁内（十六次全审，一般级）。
            # 二十一次全审（一般级）：守卫还必须**读当前盘值**——`_wseq_written`
            # 是每对象私有的，GC 重建窗口内同一 sid 可短暂并存两个 store
            # （旧对象仍被在飞 `_commit` 持有）→ 旧对象的小值会覆盖新对象的
            # 大值（实测 a=100,b=500,a=300 后盘上 300）。
            if not v or v <= self._wseq_written:
                return
            if self._wseq_closed:
                return           # 会话已删除：不再重建孤儿文件
            disk = self._read_disk_wseq()
            if disk and v <= disk:
                self._wseq_written = disk      # 同步本对象视图，避免重复尝试
                return
            try:
                if self._wseq_fd is None:
                    os.makedirs(_WSEQ_DIR, exist_ok=True)
                    self._wseq_fd = os.open(
                        self._wseq_path,
                        os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0),
                        0o644)
                os.lseek(self._wseq_fd, 0, os.SEEK_SET)
                n = os.write(self._wseq_fd, blob)
                if n != len(blob):          # 短写（理论上普通文件不会）
                    raise OSError("short write %r/%r" % (n, len(blob)))
                self._wseq_written = v
            except Exception:
                # 句柄失效（目录被清/权限变/满盘）→ 丢弃，下次重建
                try:
                    if self._wseq_fd is not None:
                        os.close(self._wseq_fd)
                except Exception:
                    pass
                self._wseq_fd = None
                # 首次失败打一次警告（不刷屏）：这条日志是「持久化已不可信，
                # 依赖账本 seq 下界兜底」的唯一现场线索。
                if not getattr(self, "_wseq_warned", False):
                    self._wseq_warned = True
                    try:
                        _log.warning(
                            "v4 wseq 高水位落盘失败 path=%s（后续降级为"
                            "账本 seq 下界兜底，不再重复告警）",
                            self._wseq_path, exc_info=True)
                    except Exception:
                        pass

    # ---- 基本 view ----
    @property
    def last_seq(self):
        return self._last_seq

    @property
    def floor_seq(self):
        return self._floor_seq

    def stats(self):
        with self._lock:
            return {"sid": self.sid, "events": len(self._events),
                    "last_seq": self._last_seq, "floor_seq": self._floor_seq,
                    "epoch": self.epoch, "evicted": self.evicted_events,
                    "bytes": self._bytes, "compacted": self.compacted_events}

    # ---- 写入 ----
    def envelope_for(self, item, seq=0, turn=None):
        """只盖章、不落账、不占号：重建投影时合成出来的历史事件靠它变成信封。
        与落账的事件走同一个盖章函数——信封长什么样只有一处说了算。"""
        with self._lock:
            env = make_envelope(item, self.sid, self.epoch, turn)
        env["seq"] = seq
        return env

    def append(self, item, turn=None, now_ms=None):
        """信封注入 + 锁内分配 seq + 落缓冲 + 瞬态淘汰 + 投影归约。

        返回盖好章的事件（调用方拿去广播——先落 store 再广播，对照
        v4-bridge.ts:529 的顺序约定）。item 本体不被持有（make_envelope
        已拷贝）。
        """
        import time as _time
        now_ms = now_ms if now_ms is not None else int(_time.time() * 1000)
        with self._lock:
            self._last_seq += 1
            env = make_envelope(item, self.sid, self.epoch, turn)
            env["seq"] = self._last_seq
            if len(self._events) == self.retention:
                # 窗满：最老的那条要让位（deque 满了自动丢），它的字节从账上摘掉——账只增不减的话
                # 硬上限会被高估的账误触发
                self._bytes = max(0, self._bytes - self._wlen[0])
            self._events.append(env)
            # 持久日志在锁内写：seq 是这里发的，落盘次序必须与它一致。
            # 写失败不抛（见 SessionJournal）——会话不能因为磁盘出问题说不了话
            # 字节账记它实际落盘的字节数：那一份已经序列化过了，不再序列化第二遍
            written = self.journal.append(env, self._journal_head)
            if written is None:
                written = _measure(env)      # 日志写不成：按它本来会落盘的字节数记，硬上限才准
            elif env.get("type") in _j.MARK_TYPES:
                self.journal.mark(env["seq"])   # 回合起点：记它在文件里的位置
            self._wlen.append(written)          # 与事件窗平行：这条让位时从字节账上摘掉
            self._bytes += written
            if len(self._events) == self.retention:
                # deque 满后再 append 会自动丢最老；这里同步推进 floor
                self._floor_seq = self._events[0]["seq"] - 1
            # 新回合开跑 = 旧回合定格，此刻判定是否折叠旧负载；折完还超硬上限的整条丢
            if env.get("type") == "turn_started":
                self._maybe_compact(env.get("turn"))
                self._cap_bytes(env.get("turn"))
            # turn 窗口瞬态淘汰（本期 TRANSIENT 集合为空，机制预埋）
            evict_turns = self.retention_policy.on_append(env, now_ms)
            if evict_turns:
                self._evict_transient(set(evict_turns))
            return env

    # ---- microcompact（#13）----
    def _cap_bytes(self, cur_turn):
        """保留窗的字节硬上限：从最老的整条丢到不超为止，当前回合的不丢（它还要接着写）。
        丢过之后 floor 跟着推进（按序号轮询的订阅者据此知道自己越窗了）。"""
        if self._bytes <= WINDOW_BYTES_MAX:
            return
        while (self._bytes > WINDOW_BYTES_MAX and len(self._events) > 1
               and self._events[0].get("turn") != cur_turn):
            self._bytes = max(0, self._bytes - self._wlen[0])
            self._events.popleft()
            self._wlen.popleft()
            self.byte_dropped += 1
        self._floor_seq = self._events[0]["seq"] - 1

    def _maybe_compact(self, current_turn):
        """保留窗字节超阈时折叠**旧回合**的超大 cli_stream 负载。

        就地改 deque 内事件（锁内、单线程安全）：正文/工具输出块留头尾
        COMPACT_KEEP 字符，标记 _folded 便于消费端识别。live 已广播流零
        影响——折叠只利好 replay/慢订阅补发与内存占用。
        """
        if self._bytes <= COMPACT_BYTES or not current_turn:
            return
        for i, env in enumerate(self._events):
            if env.get("_folded") or env.get("type") != "cli_stream":
                continue
            if env.get("turn") in (None, current_turn):
                continue
            if _measure(env) <= COMPACT_EVENT_BYTES:
                continue
            data = env.get("data")
            if not isinstance(data, dict):
                continue
            msg = data.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            blocks = content if isinstance(content, list) else None
            saved = 0
            if blocks is not None:
                for b in blocks:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text" and isinstance(b.get("text"), str):
                        new, drop = _fold_text(b["text"])
                        if drop:
                            b["text"] = new
                            saved += drop
                    elif b.get("type") == "tool_result":
                        c = b.get("content")
                        if isinstance(c, str):
                            new, drop = _fold_text(c)
                            if drop:
                                b["content"] = new
                                saved += drop
                        elif isinstance(c, list):
                            for cb in c:
                                if isinstance(cb, dict) and cb.get("type") == "text" \
                                        and isinstance(cb.get("text"), str):
                                    new, drop = _fold_text(cb["text"])
                                    if drop:
                                        cb["text"] = new
                                        saved += drop
            if isinstance(content, str):
                new, drop = _fold_text(content)
                if drop:
                    msg["content"] = new
                    saved += drop
            if saved > 0:
                env["_folded"] = True
                data["_folded"] = True
                env["folded_bytes"] = 0
                # 账上与那条的落盘字节数都按折完之后的实际大小改：它之后被逐出时按这个数摘，账才是准的
                env["folded_bytes"] = max(0, self._wlen[i] - _measure(env))
                now = _measure(env)
                self._bytes = max(0, self._bytes - max(0, self._wlen[i] - now))
                self._wlen[i] = now
                self.compacted_events += 1

    def _evict_transient(self, turn_ids):
        if not self.retention_policy.transient_types:
            return
        keep = deque(maxlen=self.retention)
        keep_w = deque(maxlen=self.retention)
        for ev, n in zip(self._events, self._wlen):
            if self.retention_policy.is_transient(ev) and ev.get("turn") in turn_ids:
                self.evicted_events += 1
                self._bytes = max(0, self._bytes - n)
                continue
            keep.append(ev)
            keep_w.append(n)
        self._events = keep
        self._wlen = keep_w

    def prune_transient(self, now_ms, grace_ms=None):
        """60s tick 兜底：单 turn 内再无后续 turn 的子会话按宽限淘汰。"""
        expired = self.retention_policy.collect_expired(
            now_ms, grace_ms) if hasattr(self.retention_policy, "collect_expired") else []
        if expired:
            with self._lock:
                self._evict_transient(set(expired))

    # ---- 读取 ----
    def events_after(self, after_seq, limit=None):
        with self._lock:
            res = [e for e in self._events if e["seq"] > after_seq]
        return res[-limit:] if limit else res

    def journal_events(self, after_seq=0):
        """盘上 seq 大于 after_seq 的全部事件（旧 → 新），不受内存保留窗限制。
        文件不存在或不可读即空列表。"""
        j = self.journal
        return list(j.iter_after(after_seq)) if j is not None else []

    def journal_scan(self):
        """持久日志的完整性与盘上的事件（见 SessionJournal.scan）；没有绑定时报缺失。"""
        j = self.journal
        return j.scan() if j is not None else {
            "exists": False, "complete": False, "reason": "missing",
            "count": 0, "first_seq": 0, "last_seq": 0, "head_seq": 0,
            "rewound": False}

    def journal_tail(self, n):
        """盘上最后 n 条事件（旧 → 新）。只从文件尾按块回读，不读全文——冷建先给尾部窗口的那条快路用它。"""
        j = self.journal
        return j.tail(n) if j is not None else []

    def journal_size(self):
        """持久日志文件多大（字节）。读不出/没有文件 → 0。冷建据它判「同步全量会不会慢到要等」。"""
        j = self.journal
        try:
            return os.path.getsize(j.path) if j is not None else 0
        except Exception:
            return 0

    def journal_tail_seq(self):
        """持久日志最后一条完整事件的序号；没有文件、空的、读不出都返回 None。"""
        j = self.journal
        return j.tail_seq() if j is not None else None

    def journal_is_void(self):
        """持久日志作废了吗（换代失败留下的 `.void` 标记；见 SessionJournal.is_void）。真就不许采信它。"""
        j = self.journal
        return bool(j is not None and j.is_void())

    def shutdown_journal(self):
        """会话删除时关停持久日志：之后再来的事件不写、不重开文件（见 SessionJournal.shutdown）。"""
        j = self.journal
        if j is not None:
            j.shutdown()

    def snapshot(self):
        """事件缓冲浅拷贝（测试/巡检访问器；旧 SSE 订阅协议的
        resume_mode 三态判定已随批G 退役，v4 客户端由 /v4/stream 的
        ack 三态 + epoch 对账承担同职责）。"""
        with self._lock:
            return list(self._events)

    # ---- 日志重写 ----
    def bump_epoch(self, epoch=None, on_prepare=None):
        """/rewind 截断转写后调用：换代 + 清缓冲。seq 计数继续（计数器只增
        不减）；floor 推到 last——旧 seq 空间即刻作废，任何旧 base 都只能
        reset。

        on_prepare：回调在锁外调（/rewind 传 sync_meta 把新 epoch 先落盘）——
        回调前已绑好新代的日志对象（文件第一次 append 才建），并发 emit 因此落在
        新代文件里。不先落 meta 的话，bump 之后、sync_meta 之前崩溃会留下
        meta=旧 epoch ——重启 restore(旧 epoch) 会打开旧代文件（回滚前的历史），
        取它的末号续号、journal_plan 整份重放 → 回滚被撤销。先落 meta 再建文件，
        这个窗口里重启只会看到「新 epoch 没有日志」→ 历史走转写合成（已截断）→
        回滚保留。

        回调返回假（meta 没落成）抛 RuntimeError：转写已截断而 meta 没落成，
        旧代日志不能原样沿用（restore 会采信整个旧代文件）——见 _void_old_journal：
        旧代文件改名作废（或落 void 标记），旧 epoch 以 rewound 新开，回滚保留。"""
        with self._lock:
            new_ep = epoch or new_epoch()
            old_ep = self.epoch
            old_journal = self.journal
            self.epoch = new_ep
            # 日志换代：另开一份，标记行注明是换代新开的——它的开写号不是 0，
            # 但同样覆盖换代之后的全程（文件在第一次 append 时才建）
            _bind_journal(self, self.epoch, rewound=True)
        if on_prepare is not None:
            try:
                ok = on_prepare()
                if ok is False:
                    raise RuntimeError("meta 落盘未成")
            except Exception as e:
                # 转写已经截断而 meta 没落成：不能沿用旧代日志——它是从头记、
                # 非 rewound 的全程文件，重启 restore(旧代) 会采信它的末号并整份
                # 重放，回滚掉的历史随旧代日志复活。把旧代文件改名作废（restore
                # 按代际找文件找不到它 → 走转写合成，回滚保留），再以 rewound
                # 新开这一代，让之后的事件照常落盘。
                self._void_old_journal(old_journal, old_ep, new_ep)
                raise RuntimeError("换代前写 meta 失败：%s" % e)
        with self._lock:
            self._events.clear()
            self._wlen.clear()
            self._bytes = 0                 # 缓冲清空，字节估算归零（#13）
            self._floor_seq = self._last_seq

    def _void_old_journal(self, old_journal, old_ep, new_ep=None):
        """换代半途失败：关掉旧代日志、改名成作废文件（不被 restore 读），再以
        rewound 新开这一代。改名失败（仍被占用）时在旧文件旁落一个 `.void` 标记
        文件，restore 的 head_info 见到就报 void、journal_plan 判不可信——回滚
        历史不靠改名成功才守得住。新代在回调窗口里可能已建出的文件一并删掉
        （否则成了孤儿文件）。"""
        with self._lock:
            try:
                old_journal.close()
            except Exception:
                pass
            _p = old_journal.path
            _void = _p[:-len(".jsonl")] + ".void.jsonl" if _p.endswith(".jsonl") else _p + ".void"
            try:
                if os.path.exists(_p):
                    _st.replace_retry(_p, _void, budget=_st.REPLACE_WAIT)
            except Exception:
                try:
                    with open(_p + ".void", "w", encoding="utf-8") as f:
                        f.write("%s\n" % new_ep)
                except Exception:
                    _log.error("回滚换代失败且旧代日志作废标记也没写成 path=%s",
                               _p, exc_info=True)
                    # 本进程内仍当它作废（restore/尾段重放不信它）；重启后无从得知
                    _j.VOID_MARK_LOST.add(_p)
            else:
                # 上一回换代改名没成时留下的作废来源（盘上的标记、本进程的登记）指着的就是这个路径：
                # 接下来以 rewound 新开的日志还用它，不清掉会把一份好的日志一直当废的
                try:
                    if os.path.exists(_p + ".void"):
                        os.remove(_p + ".void")
                    _j.VOID_MARK_LOST.discard(_p)
                except Exception:
                    # 标记文件被占用没删掉：登记也不摘——两个来源保持一致，这份日志仍被当作废
                    # （保守：宁可继续走合成，不让半清的孤儿状态让回滚历史复活）
                    _log.warning("回滚换代：上一回的作废标记没清掉（被占用？）path=%s", _p, exc_info=True)
            try:
                _np = SessionJournal(self.sid, new_ep, _JOURNAL_DIR).path \
                    if new_ep and new_ep != old_ep else ""
            except Exception:
                _np = ""
            self.epoch = old_ep
            _bind_journal(self, self.epoch, rewound=True)
            # 孤儿新代文件在 _bind_journal 之后删（它已关掉回调窗口里可能打开的
            # 句柄，Windows 下才删得掉）
            if _np:
                for _pp in (_np, _np + ".void"):
                    try:
                        if os.path.exists(_pp):
                            os.remove(_pp)
                        _j.VOID_MARK_LOST.discard(_pp)
                    except Exception:
                        pass
            # 换代失败同样清保留窗、推 floor（旧 seq 空间即时作废）
            self._events.clear()
            self._wlen.clear()
            self._bytes = 0
            self._floor_seq = self._last_seq

    def restore(self, epoch, seq, wseq_hwm=0):
        """会话对象被重建（闲置回收/重启后 _get_or_create）时续号续代。

        meta 有 epoch → 沿用（GC 重建不是日志重写，代际不变，前端快照的
        base 仍可 resume）；无 epoch（升级前旧 meta）→ 新代（前端旧水位
        作废，走 snapshot 重建一次，代价一次性）。
        """
        with self._lock:
            self.epoch = epoch or new_epoch()
            # 续号还要看盘上这一代日志写到哪儿了：meta 里的 seq 只在部分操作时才
            # 落盘（sync_meta 不是每条事件都调），比日志旧时直接拿它续号会重发已用过
            # 的号，日志里出现重号/倒退 → scan 判 gap → 整份日志不可信，之后每次
            # 重建都只能全量合成转写。盘上这一代日志的末号不小于 meta 记的水位。
            # 自洽校验：只有当这一代日志不是换代新开的（rewound；那它是 /rewind 之后
            # 只覆盖新一代的）、没有被作废（void，见 _void_old_journal 改名失败时的
            # .void 标记）且开写号 head_seq ≤ meta.seq 时才采信盘上末号——否则绝不
            # 拿旧代末号把新事件续写旧代（那会让回滚掉的历史随旧代日志一起复活）。
            _disk_last = 0
            try:
                _j = SessionJournal(self.sid, self.epoch, _JOURNAL_DIR)
                # 只读首行标记 + 尾读末号，不扫全文：restore 跑在会话冷建的
                # 全局锁里，几百 MB 日志整份 scan 要几秒，期间所有会话请求排队
                _hi = _j.head_info()
                if (_hi.get("exists") and not _hi.get("rewound")
                        and not _hi.get("void")
                        and int(_hi.get("head_seq") or 0) <= int(seq or 0)):
                    _disk_last = int(_j.last_seq() or 0)
            except Exception:
                _disk_last = 0
            self._last_seq = max(self._last_seq, int(seq or 0), _disk_last)
            self._floor_seq = self._last_seq
            # v4 投递序号高水位跨重启续用（见 __init__ 注释）
            self.wseq_hwm = max(self.wseq_hwm, int(wseq_hwm or 0))
            self._save_wseq(self.wseq_hwm)
            # 日志绑到沿用下来的那一代上；还没写过文件的老会话从这里接着写，
            # 开写号就是续上的水位
            _bind_journal(self, self.epoch)
