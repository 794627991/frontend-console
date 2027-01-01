# -*- coding: utf-8 -*-
"""SessionEventLog：store + stash 的每会话门面（bus 随旧 SSE 链退役）。

HarnessSession 只对接这一个类——组装细节不外泄（架构治理：
eventlog 模块唯一公开入口，见 architecture-policy.yaml）。
"""
from .store import SessionEventStore
from .truncate import ToolOutputStash, truncate_tool_output, PROTOCOL_LIMITS
from .types import SessionEventType


class SessionEventLog(object):
    def __init__(self, sid, retention=2000, epoch=None, start_seq=0):
        self.store = SessionEventStore(sid, retention=retention,
                                       epoch=epoch, start_seq=start_seq)
        self.stash = ToolOutputStash()

    # ---- 语义属性（门面直通）----
    @property
    def sid(self):
        return self.store.sid

    @property
    def epoch(self):
        return self.store.epoch

    @property
    def last_seq(self):
        return self.store.last_seq

    @property
    def floor_seq(self):
        return self.store.floor_seq


    # ---- 写入（HarnessSession.emit 的全部职责）----
    def emit(self, item, turn=None):
        """协议出口统一截断 → 锁内盖章落 store。返回已盖章事件。"""
        if item.get("kind") == "event" and isinstance(item.get("data"), dict):
            item = dict(item)
            item["data"] = truncate_tool_output(item["data"], self.stash)
        env = self.store.append(item, turn=turn)
        return env

    def envelope_for(self, item, seq=0, turn=None):
        """给一条没有落过账的事件盖章（不落账、不占号）。信封的形态与落账的事件
        由同一个函数决定。"""
        return self.store.envelope_for(item, seq=seq, turn=turn)

    # ---- 旧接口兼容（hiklink 轮询沿用；只看得到内存保留窗内的那一段）----
    def events_after(self, after_seq=0, limit=None):
        return self.store.events_after(after_seq, limit=limit)

    def journal_events(self, after_seq=0):
        """盘上 seq 大于 after_seq 的全部事件——不受内存保留窗限制，进程重启
        后照样读得到。重建投影只认它。"""
        return self.store.journal_events(after_seq)

    def journal_scan(self):
        return self.store.journal_scan()

    def journal_tail(self, n):
        """盘上最后 n 条事件（旧 → 新）——冷建尾部快路径用。"""
        return self.store.journal_tail(n)

    def journal_size(self):
        """持久日志文件字节数（没有/读不出为 0）。"""
        return self.store.journal_size()

    def journal_path(self):
        """持久日志文件的路径；没有日志返回 None。"""
        j = self.store.journal
        return j.path if j is not None else None

    def journal_tail_seq(self):
        """盘上最后一条完整事件的序号（从文件尾按块回读，残行不认）；没有文件、空的、读不出返回 None。"""
        return self.store.journal_tail_seq()

    def journal_is_void(self):
        """持久日志作废了吗（换代失败留下的 `.void` 标记）：真就不许采信它——文件完好、序号连续也不行。"""
        return self.store.journal_is_void()

    # ---- 回合起点在日志文件里的位置（主投影冻结区的续放与往下冻用，见 harness.v4freeze）----
    def journal_marks(self):
        """[(seq, off)]：各回合起点事件的起始字节位置。没有日志是空表。"""
        j = self.store.journal
        return j.marks() if j is not None else []

    def journal_set_marks(self, marks):
        j = self.store.journal
        if j is not None:
            j.set_marks(marks)

    def journal_offset_of(self, seq):
        """这个号的回合起点事件在文件里的起始位置；没记过或没有日志返回 None。"""
        j = self.store.journal
        return j.offset_of(seq) if j is not None else None

    def journal_read_from(self, off):
        """从日志文件的这个字节起读到文件尾（旧 → 新）。没有文件返回空表；读不出抛 OSError。"""
        j = self.store.journal
        if j is None:
            return []
        return j.read_from(off)

    # ---- 日志重写 / 对象重建 ----
    def bump_epoch(self, on_prepare=None):
        """换代；on_prepare 在切到新日志文件之前调（见 store.bump_epoch）。"""
        self.store.bump_epoch(on_prepare=on_prepare)

    def restore(self, epoch, seq, wseq_hwm=0):
        """对象重建（GC/重启）时续号续代。`wseq_hwm` 是 v4 投递序号高水位
        必须一并直通 store，否则 `_claim_base` 读不到
        真实高水位、重启后起点回落 → 旧客户端游标落进新空间丢历史。"""
        self.store.restore(epoch, seq, wseq_hwm)

    # ---- v4 投递序号高水位 ----
    # 必须**代理到 store**：写入方（v4feed._commit）与读取方（v4hub 建 feed、
    # session.to_meta）都拿的是本门面对象。原实现在门面上挂实例属性，
    # 而 restore 写的是 store 的同名属性 → 两个对象各存一份，重启永远读 0。
    @property
    def wseq_hwm(self):
        return getattr(self.store, "wseq_hwm", 0)

    @wseq_hwm.setter
    def wseq_hwm(self, v):
        self.store.wseq_hwm = int(v or 0)

    # ---- 截断全文按需拉取 ----
    def full_output(self, ref):
        return self.stash.get(ref)
