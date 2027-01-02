# -*- coding: utf-8 -*-
"""主投影的冻结区：掉出热区窗口的行按块存到盘上，内存里只留块索引与回合刻度。

冻结区是持久日志前缀的物化，不是事实的来源——日志才是。所以它随时可以整个丢掉重建：
索引读不出、数据文件对不上，冷建就退回整份日志重放，顺手把它重建一遍。

两个文件，与日志同目录、同前缀（<sid>.<epoch>.frozen.*）：
  .frozen.bin    块数据连续存放：每块是一个 JSON 数组的 UTF-8 字节；只追加、不改写旧块
  .frozen.json   索引：块表（偏移 / 长度 / 首末行号）、全量统计、刻度账、回合头行号表、冻结点、回合起点位置
先写块数据、后原子替换索引：崩在中间只会有索引不认的孤儿块，下次追加前按索引记的长度截掉。
块里的行不要求行号连续——没到终态的行不冻（留在内存里当游离行，见 v4feed），块里给它留空位。
回退砍后缀在现行基座走换代（换日志文件），冻结区随之作废，所以这里没有截断。
"""
import bisect
import json
import os

from src import app_state as _st

from . import v4proto as P

BLOCK_ROWS = 256          # 一块多少行：取页的上限 200 行最多跨两块
_VERSION = 3


class FrozenBroken(Exception):
    """冻结区与盘上的数据对不上（读出来的行数、行号与索引记的不同）。当作没有冻结区、重建。"""


def _dumps(rows):
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _paths(journal_path):
    """日志文件路径 → (目录, 文件名前缀)。冻结区的两个文件跟着日志的名字走。"""
    root, base = os.path.split(journal_path)
    return root, base[:-len(".jsonl")] if base.endswith(".jsonl") else base


def _empty_idx(epoch):
    return {"v": _VERSION, "epoch": epoch, "blocks": [], "n": 0, "first_row": 0, "first_at": 0,
            "last_row": 0, "user": 0, "ledger": {}, "heads": {}, "resume": None, "marks": [],
            "data_len": 0, "carry": {}, "loose": [], "hot_first": 0}


def _well_formed(idx):
    """索引的形状与块表是否自洽：块从 0 起首尾相接、行号一块比一块靠后，有效长度等于最后一块的末尾，行数等于
    各块之和；账与表是字典、游离行与位置表是列表、热区起点是个数且在已冻行之后。块首行号单调是读页时二分找块的
    前提。"""
    if not isinstance(idx, dict) or idx.get("v") != _VERSION:
        return False
    blocks = idx.get("blocks")
    if not isinstance(blocks, list):
        return False
    if not isinstance(idx.get("ledger"), dict) or not isinstance(idx.get("heads"), dict) \
            or not isinstance(idx.get("carry"), dict):
        return False
    if not isinstance(idx.get("loose"), list) or not isinstance(idx.get("marks"), list):
        return False
    if not isinstance(idx.get("hot_first"), int) or idx["hot_first"] < 0:
        return False
    off, n, last = 0, 0, None
    for b in blocks:
        try:
            if (int(b["off"]) != off or int(b["len"]) <= 0 or int(b["n"]) <= 0
                    or int(b["first"]) > int(b["last"])):
                return False
            if last is not None and not int(b["first"]) > last:
                return False
            last = int(b["last"])
            off += int(b["len"])
            n += int(b["n"])
        except (KeyError, TypeError, ValueError):
            return False
    if int(idx.get("n", -1)) != n:
        return False
    # 块表非空则切点在已冻行之后（冻结时切点恒在它们后面）：不大于末行的只会是外部改坏，装回去会吞掉窗口
    # 第一个回合的头（见 V4Feed.attach_frozen）
    if last is not None and not int(idx["hot_first"]) > last:
        return False
    return int(idx.get("data_len", -1)) == off


class Frozen(object):
    """一份冻结区。读不加锁——投影在它自己的锁里调这里的方法。"""

    def __init__(self, root, stem, idx):
        self.root = root
        self.stem = stem
        self.data_path = os.path.join(root, stem + ".frozen.bin")
        self.idx_path = os.path.join(root, stem + ".frozen.json")
        self.idx = idx
        # idx 为 None 是 open 读索引之前的那只空壳
        self._firsts = [b["first"] for b in idx["blocks"]] if idx else []

    # ---- 开 / 建 / 删 ----
    @classmethod
    def open(cls, journal_path):
        """读一份已有的冻结区。没有、读不出、形状不自洽、标了坏、数据文件比索引记的短，都返回 None。"""
        obj = cls(*_paths(journal_path), idx=None)
        try:
            with open(obj.idx_path, "r", encoding="utf-8") as f:
                idx = json.load(f)
        except (OSError, ValueError):
            return None
        if not _well_formed(idx) or idx.get("broken"):
            return None
        try:
            if os.path.getsize(obj.data_path) < int(idx["data_len"]):
                return None
        except OSError:
            return None
        return cls(obj.root, obj.stem, idx)

    @classmethod
    def create(cls, journal_path, epoch):
        """新建一份空的冻结区（整份重放之前调）：旧的先删掉。建不成抛 OSError。"""
        root, stem = _paths(journal_path)
        obj = cls(root, stem, _empty_idx(epoch))
        obj.drop()
        os.makedirs(root, exist_ok=True)
        with open(obj.data_path, "wb"):
            pass
        obj._write_idx()
        return obj

    @classmethod
    def discard(cls, journal_path):
        """删掉这个会话这一代的冻结区（整份重放之前、会话删除时）。没有也不算错。"""
        cls(*_paths(journal_path), idx=_empty_idx("")).drop()

    def drop(self):
        for p in (self.data_path, self.idx_path, self.idx_path + ".tmp"):
            try:
                os.remove(p)
            except OSError:
                pass

    # ---- 统计（出线快照与刻度从这里取，不再扫全量行）----
    @property
    def epoch(self):
        return self.idx.get("epoch")

    @property
    def n(self):
        return int(self.idx["n"])

    @property
    def first_row(self):
        return int(self.idx["first_row"])

    @property
    def first_at(self):
        return int(self.idx["first_at"])

    @property
    def last_row(self):
        return int(self.idx["last_row"])

    @property
    def user(self):
        return int(self.idx["user"])

    @property
    def resume(self):
        return self.idx.get("resume")

    @property
    def marks(self):
        return list(self.idx.get("marks") or [])

    def ledger(self):
        """刻度账的状态（冻结区这一摊的）：拿它起一本账、再喂热区的行，就是全量的刻度。"""
        return P.TurnLedger(self.idx.get("ledger"))

    def heads(self):
        """冻结区里各回合的回合头行号：回合号 → 行号。续放时装回投影的回合头表。"""
        return dict(self.idx.get("heads") or {})

    @property
    def hot_first(self):
        """冻结时热区的起点（切到回合头的那个行号）。续放的热区起点与行号计数器都从它起——冻结区的末行与它
        之间可能留着游离行，从末行接着编会撞上它们。"""
        return int(self.idx.get("hot_first") or 0)

    # ---- 读 ----
    def _block_rows(self, i):
        b = self.idx["blocks"][i]
        try:
            with open(self.data_path, "rb") as f:
                f.seek(int(b["off"]))
                raw = f.read(int(b["len"]))
        except OSError as e:
            # 数据文件读不出（会话删除连带清冻结区与翻页并发、外部删文件、被占用）：读者们
            # 只接 FrozenBroken，当作「冻结区读坏了」走既有口径，不让 OSError 漏成 500
            raise FrozenBroken("块 %s 读不出：%s" % (i, e))
        if len(raw) != int(b["len"]):
            raise FrozenBroken("块 %s 不够长" % i)
        try:
            rows = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise FrozenBroken("块 %s 解析不出来：%s" % (i, e))
        if (not isinstance(rows, list) or len(rows) != int(b["n"])
                or rows[0]["rowId"] != b["first"] or rows[-1]["rowId"] != b["last"]):
            raise FrozenBroken("块 %s 与索引对不上" % i)
        return rows

    def rows_before(self, before, need=0):
        """行号小于 before 的行里，从末尾往前取 need 行（need 为 0 全要）。"""
        i = bisect.bisect_left(self._firsts, before) - 1
        out = []
        if i >= 0:
            out = [r for r in self._block_rows(i) if r["rowId"] < before]
            i -= 1
        while i >= 0 and (not need or len(out) < need):
            out = self._block_rows(i) + out
            i -= 1
        return out[-need:] if need and len(out) > need else out

    def rows_between(self, lo, hi):
        """行号在 [lo, hi) 里的全部行。"""
        out = []
        for i in range(max(0, bisect.bisect_right(self._firsts, lo) - 1), len(self._firsts)):
            b = self.idx["blocks"][i]
            if b["first"] >= hi:
                break
            rows = self._block_rows(i)
            if b["first"] < lo or b["last"] >= hi:
                rows = [r for r in rows if lo <= r["rowId"] < hi]
            out.extend(rows)
        return out

    # ---- 写 ----
    def append(self, rows, resume, marks, carry=None, loose=None, hot_first=0):
        """一批行（行号升序、都在已冻的行之后）切块追加，重写索引。resume 是冻结点（之后第一条事件的 seq 与
        字节位置）；marks 是冻结点之后各回合起点的位置；carry 是会话累计账里冻结点之前的那一段（续放只放冻结点
        之后的，这一段要跨过冻结点接着记）；loose 是此刻的游离行（没到终态、留在内存里的那些，整份快照）；
        hot_first 是冻结时热区的起点；没给就当这一批的末行之后紧挨着（没有游离行时的切点）。刻度账与回合头表由
        这批行喂进索引里记着的那本账。
        任何一步失败都抛出：调用方把行留在内存里，下一次再冻——持久化是增强，不是前置条件。索引落不了的话
        数据文件退回这一批之前，这一批当没写过（内存里的索引只在索引落盘之后才换，不然那批行既在块里、
        又被当成还没冻的）。"""
        if not rows:
            return 0
        off = int(self.idx["data_len"])
        if os.path.getsize(self.data_path) < off:
            raise FrozenBroken("数据文件比索引记的短")
        blocks = list(self.idx["blocks"])
        with open(self.data_path, "r+b") as f:
            f.truncate(off)                 # 上次崩在索引替换之前留下的孤儿块
            f.seek(off)
            for i in range(0, len(rows), BLOCK_ROWS):
                chunk = rows[i:i + BLOCK_ROWS]
                raw = _dumps(chunk)
                f.write(raw)
                blocks.append({"off": off, "len": len(raw), "first": chunk[0]["rowId"],
                               "last": chunk[-1]["rowId"], "n": len(chunk)})
                off += len(raw)
            f.flush()
        heads = dict(self.idx.get("heads") or {})
        for tid, rid in P.head_rows(rows).items():
            heads.setdefault(tid, rid)
        idx = dict(self.idx, blocks=blocks, data_len=off)
        idx["n"] = self.n + len(rows)
        idx["first_row"] = self.first_row or rows[0]["rowId"]
        idx["first_at"] = self.first_at or int(rows[0].get("at") or 0)
        idx["last_row"] = rows[-1]["rowId"]
        idx["user"] = self.user + sum(1 for r in rows if P._user_turn(r))
        idx["ledger"] = self.ledger().feed(rows).dump()
        idx["heads"] = heads
        idx["resume"] = resume
        idx["marks"] = [[int(a), int(b)] for a, b in (marks or [])]
        idx["carry"] = dict(carry) if isinstance(carry, dict) else {}
        idx["loose"] = list(loose or [])
        idx["hot_first"] = int(hot_first or (rows[-1]["rowId"] + 1))
        try:
            self._write_idx(idx)
        except Exception:
            with open(self.data_path, "r+b") as f:
                f.truncate(int(self.idx["data_len"]))
            raise
        self.idx = idx
        self._firsts = [b["first"] for b in blocks]
        return len(rows)

    def loose_rows(self):
        """索引里存着的游离行（冷建装回内存用）。"""
        return list(self.idx.get("loose") or [])

    def write_loose(self, rows):
        """只换索引里的游离行（它们被改了状态、又没赶上冻结）：整份重写索引，不动块数据。落盘之后再换内存里的。"""
        idx = dict(self.idx, loose=list(rows or []))
        self._write_idx(idx)
        self.idx = idx

    def mark_broken(self, why):
        """读块时发现对不上：在索引里记坏，下一次冷建整份重放重建。记不上也不抛——
        调用方已经把这一份当作没有了。"""
        try:
            with open(self.idx_path, "r", encoding="utf-8") as f:
                idx = json.load(f)
            idx["broken"] = why
            with open(self.idx_path, "w", encoding="utf-8") as f:
                json.dump(idx, f, ensure_ascii=False)
        except Exception:
            pass
        self.idx = _empty_idx(self.idx.get("epoch"))
        self._firsts = []

    def _write_idx(self, idx=None):
        idx = self.idx if idx is None else idx
        tmp = self.idx_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False, separators=(",", ":"))
        _st.replace_retry(tmp, self.idx_path)
