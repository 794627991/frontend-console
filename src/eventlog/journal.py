# -*- coding: utf-8 -*-
"""会话持久日志：账本里每一条事件的逐行落盘。

账本（SessionEventStore）内存里只留一个保留窗，进程重启后事件体不在；CLI 的
转写 jsonl 里又没有 harness 自产的事件（回合起止、团队卡、提问、排队……）。
刷新与重启后的重建要和实时走同一个归约器，前提是有一份从头到尾都在的事件
记录——就是这里写的文件。

格式：一行一个信封（JSON，行内没有裸换行）。文件按会话与日志代际分：
<根>/<sid>.<epoch>.jsonl；换代（回退）即换文件，旧代文件留到会话删除时一起清。
只追加、不改写。每个文件的第一行是标记行 {"j": "open", "seq": N,
"rewound": bool}：N 是开写之前账本已经发到几号，rewound 标明这个文件是换代
新开的。

完整性由读侧按 seq 判：首条事件必须是开写号 +1，之后逐条 +1。不满足就是
「这个文件没有覆盖会话全程」——调用方据此改走别的重建来源，不在这里猜着补。

「没有覆盖全程」分两种，读侧分开报：中途才开始记（partial）是正常的，前面的历史由
别的来源补；文件本身坏了（缺条、残行、没有标记行、读不了、本进程写失败过）是整份
不可信——拿着它重放只会得到一份永久少行的投影，调用方整份不用。
"""
import json
import logging
import os
import re
import threading
import time

_log = logging.getLogger(__name__)

JOURNAL_VERSION = 1
_TAIL_CHUNK = 64 * 1024
_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]")
# 本进程里「改名失败且 .void 标记也没写成」的旧代日志路径：同进程内 restore /
# 尾部先行仍当它作废（跨进程重启后无从得知，只能靠盘上的标记）
VOID_MARK_LOST = set()


def safe_name(sid):
    """sid → 安全文件名片段（与 wseq 文件同一规则）。"""
    return _SAFE_RE.sub("_", str(sid or "anon"))[:80] or "anon"


def _as_int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _blame(info, why):
    """记下第一个坏原因。坏原因盖过「中途才开始记」（partial）：那样的文件再缺条、再残行，
    报的得是坏在哪——只报 partial 的话，调用方会把它当成正常的「前面没有」，照旧重放。"""
    if info["reason"] in ("", "partial"):
        info["reason"] = why


class SessionJournal(object):
    """单会话单代际的追加日志。

    写失败不抛：持久化是正确性的增强，不是发事件的前置条件——磁盘满、目录被清
    都不许让会话说不了话。失败后这份文件不再可信，由 scan 的完整性判定显形。
    """

    def __init__(self, sid, epoch, root, rewound=False):
        self.sid = sid
        self.epoch = str(epoch or "epoch")
        self.root = root
        self.rewound = bool(rewound)
        self._path = os.path.join(
            root, "%s.%s.jsonl" % (safe_name(sid), self.epoch))
        self._fd = None
        self._broken = False
        self._closed = False       # 永久关停（会话删除后）：之后不再写、不再重开文件
        self._lock = threading.Lock()

    @property
    def path(self):
        return self._path

    # ---- 写 ----
    def append(self, env, head_seq):
        """追加一行，返回落盘的字节数。head_seq 只在新建文件时写进标记行。

        写不了返回 None：关停之后、事件序列化不了、写失败。只写进去一部分也算写失败
        ——文件里留下的是半行，由 scan 报成残行。"""
        if self._closed:
            return None
        try:
            blob = (json.dumps(env, ensure_ascii=False,
                               separators=(",", ":")) + "\n").encode("utf-8")
        except Exception:
            self._mark_broken("事件无法序列化 seq=%s", env.get("seq"))
            return None
        try:
            with self._lock:
                if self._fd is None:
                    self._open_for_append(head_seq)
                written = os.write(self._fd, blob)
            if written != len(blob):
                raise OSError("只写进去 %s / %s 字节" % (written, len(blob)))
            return written
        except Exception:
            self._mark_broken("追加失败 path=%s seq=%s", self._path, env.get("seq"))
            self.close()
            return None

    def _open_for_append(self, head_seq):
        os.makedirs(self.root, exist_ok=True)
        fresh = not os.path.exists(self._path)
        self._fd = os.open(
            self._path,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND
            | getattr(os, "O_BINARY", 0), 0o644)
        if fresh:
            head = {"j": "open", "v": JOURNAL_VERSION, "seq": _as_int(head_seq),
                    "ts": int(time.time() * 1000)}
            if self.rewound:
                head["rewound"] = True
            os.write(self._fd, (json.dumps(head) + "\n").encode("ascii"))

    def _mark_broken(self, fmt, *a):
        if self._broken:
            return
        self._broken = True
        try:
            _log.warning("会话日志写入中断（此后该文件不再完整）" + fmt, *a,
                         exc_info=True)
        except Exception:
            pass

    # ---- 读 ----
    @staticmethod
    def _decode(raw):
        """一行 → 信封（文本行与字节行都认）。标记行与残行都返回 None。"""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        try:
            obj = json.loads(raw)
        except Exception:
            return None
        if not isinstance(obj, dict) or "j" in obj:
            return None
        return obj

    def iter_after(self, after_seq=0):
        """按 seq 升序给出盘上 seq 大于 after_seq 的事件；没有文件即空。"""
        try:
            f = open(self._path, "r", encoding="utf-8", errors="replace")
        except OSError:
            return
        with f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                obj = self._decode(raw)
                if obj is not None and _as_int(obj.get("seq")) > after_seq:
                    yield obj

    def head_info(self):
        """只读文件首行标记（不读全文）：{"exists", "rewound", "head_seq", "void"}。

        没有标记行/读不出的文件按 head_seq=0、rewound=False 报——与 scan 的口径
        一致（无头文件的这些字段保持初值）。文件首行解析不出来的不当标记行。
        void：同目录有 `<path>.void` 标记（换代失败、旧代日志改名不成时落的作废
        标记，见 store._void_old_journal）——调用方不得采信这份日志。"""
        _void = False
        try:
            _void = os.path.exists(self._path + ".void") or self._path in VOID_MARK_LOST
        except Exception:
            _void = False
        try:
            f = open(self._path, "r", encoding="utf-8", errors="replace")
        except OSError:
            return {"exists": False, "rewound": False, "head_seq": 0, "void": _void}
        with f:
            raw = f.readline().strip()
        try:
            obj = json.loads(raw) if raw else None
        except Exception:
            obj = None
        if not isinstance(obj, dict) or obj.get("j") != "open":
            return {"exists": True, "rewound": False, "head_seq": 0, "void": _void}
        return {"exists": True, "rewound": bool(obj.get("rewound")),
                "head_seq": _as_int(obj.get("seq")), "void": _void}

    def last_seq(self):
        """盘上最后一条信封的 seq（没有文件或读不出 → 0）。从文件尾按块回读，
        不读全文——会话对象重建续号时调用：meta 里的 seq 只在部分操作时才落盘，
        比盘上日志旧时拿它续号会发出已用过的号（日志重号/倒退 → scan 判 gap →
        整份日志不可信，之后每次重建都只能全量合成）。只看文件尾，坏行（半截）
        跳过往前找。"""
        try:
            size = os.path.getsize(self._path)
            f = open(self._path, "rb")
        except OSError:
            return 0
        with f:
            pos, carry = size, b""
            while pos > 0:
                step = min(_TAIL_CHUNK, pos)
                pos -= step
                f.seek(pos)
                lines = (f.read(step) + carry).split(b"\n")
                carry = lines[0]
                for raw in reversed(lines[1:]):
                    obj = self._decode(raw)
                    if obj is not None:
                        return _as_int(obj.get("seq"))
            if carry.strip():
                obj = self._decode(carry)
                if obj is not None:
                    return _as_int(obj.get("seq"))
        return 0

    def tail(self, n):
        """盘上最后 n 条事件（旧 → 新）。从文件尾按块回读，不读全文。

        只取**从文件尾往前连续且 seq 连贯**的那一段：遇到残行（解析不了的行）或
        seq 断档就停——那之前的内容不在这一段里。这样读出来的永远是完整可重放
        的一串事件（尾段），用它重放不会把断点另一侧的东西混进来。"""
        out = []
        try:
            size = os.path.getsize(self._path)
            f = open(self._path, "rb")
        except OSError:
            return []
        expect = None                   # 下一行（更靠上一条）应有的 seq
        with f:
            pos, carry = size, b""
            while pos > 0 and len(out) < n:
                step = min(_TAIL_CHUNK, pos)
                pos -= step
                f.seek(pos)
                lines = (f.read(step) + carry).split(b"\n")
                carry = lines[0]        # 头段可能被块边界切断，留给更前面的块
                for raw in reversed(lines[1:]):
                    if not raw.strip():
                        continue
                    obj = self._decode(raw)
                    if obj is None:
                        # 文件尾的半行（正在写）：它不属于任何一段，跳过接着往前；
                        # 尾部已有事件之后再遇残行：中间的坏行把前后隔断，停
                        if out:
                            return list(reversed(out))
                        continue
                    sq = _as_int(obj.get("seq"))
                    if expect is not None and sq != expect:
                        return list(reversed(out))   # 断档：停
                    expect = sq - 1
                    out.append(obj)
                    if len(out) >= n:
                        break
            if pos == 0 and len(out) < n and carry.strip():
                obj = self._decode(carry)
                if obj is not None:
                    sq = _as_int(obj.get("seq"))
                    if expect is None or sq == expect:
                        out.append(obj)
        out.reverse()
        return out

    def scan(self):
        """完整性扫描，顺带把盘上的事件读出来（events，旧 → 新）：调用方就不用把同一个
        文件再读一遍。

        complete 为真 ⇔ 文件存在、首行是标记行、开写号是 0 或本文件是换代新开的、
        事件 seq 从开写号 +1 起逐条连续、没有残行、本进程没写失败过。
        它只说明「这份日志覆盖了它该覆盖的范围」；有没有一直写到账本水位，由
        调用方拿 last_seq 与账本比。

        reason 是第一个坏原因（unreadable / no_head / gap / torn / write_failed）；
        没有坏原因、只是中途才开始记的报 partial。坏原因盖过 partial（见 _blame）。

        tail_start：最后一次断点（gap / torn / no_head）之后的第一条事件在 events 里的
        下标。文件坏了但尾部这一段本身 seq 连续——这一段的事件是完整可信的，前面坏
        掉的部分才不能用。整份没有坏原因时为 0。"""
        info = {"exists": False, "complete": False, "reason": "", "count": 0,
                "first_seq": 0, "last_seq": 0, "head_seq": 0, "rewound": False,
                "tail_start": 0, "void": False, "events": []}
        if not os.path.exists(self._path):
            info["reason"] = "missing"
            return info
        info["exists"] = True
        try:
            info["void"] = os.path.exists(self._path + ".void") or self._path in VOID_MARK_LOST
        except Exception:
            info["void"] = False
        if self._broken:
            info["reason"] = "write_failed"
        elif info["void"]:
            info["reason"] = "write_failed"
        expect, last = None, 0
        seg_start = 0                    # 最后一个断点之后第一条事件在 events 里的下标
        torn_pending = False             # 遇到过残行、还没等到它之后的事件
        try:
            f = open(self._path, "r", encoding="utf-8", errors="replace")
        except OSError:
            _blame(info, "unreadable")
            info["tail_start"] = 0
            return info
        with f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except Exception:
                    _blame(info, "torn")
                    torn_pending = True
                    continue
                if not isinstance(obj, dict):
                    _blame(info, "torn")
                    torn_pending = True
                    continue
                if "j" in obj:
                    if expect is None and obj.get("j") == "open":
                        self._read_head(obj, info)
                        expect = info["head_seq"] + 1
                    continue
                if torn_pending:
                    # 残行之后的事件才属于新的一段；残行在文件尾（之后没有事件）
                    # 不算段起点——它前面那一段仍是完整连续的
                    seg_start = len(info["events"])
                    torn_pending = False
                seq = _as_int(obj.get("seq"))
                if expect is None or seq != expect:
                    _blame(info, "no_head" if expect is None else "gap")
                    # 断点事件本身算新段起点（与 tail() 一致：它从尾往前读到断号处
                    # 停在这一条之后返回，含这条）
                    seg_start = len(info["events"])
                    expect = seq + 1
                else:
                    expect += 1
                if not info["first_seq"]:
                    info["first_seq"] = seq
                last = seq
                info["count"] += 1
                info["events"].append(obj)
        info["last_seq"] = last
        info["tail_start"] = seg_start if info["reason"] else 0
        info["complete"] = not info["reason"]
        return info

    @staticmethod
    def _read_head(obj, info):
        info["head_seq"] = _as_int(obj.get("seq"))
        info["rewound"] = bool(obj.get("rewound"))
        if info["head_seq"] > 0 and not info["rewound"]:
            info["reason"] = info["reason"] or "partial"

    # ---- 生命周期 ----
    def close(self):
        with self._lock:
            fd, self._fd = self._fd, None
            if fd is not None:
                try:
                    os.close(fd)
                except Exception:
                    pass

    def shutdown(self):
        """永久关停（会话删除时用）：之后再来追加一律不写、也不重开文件。close 只是放掉手里的
        句柄，之后有事件还会把文件重开——删会话时读线程可能还在途，没有这道闸，刚删掉的文件
        会被晚到的事件重建出来，成了谁也不认的孤儿。"""
        self._closed = True
        self.close()
