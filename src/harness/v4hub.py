# -*- coding: utf-8 -*-
"""v4 feed 注册中心：主/子 feed 懒建、冷启动重建、session.emit 与 watcher 的挂接桥。

主投影冷建只有一条路（v4rebuild.rebuild_main）：把事件按原序再喂一遍实时用的那个
归约器。事件来自持久日志；日志开始记之前的历史从转写合成回事件。没有第二套把
转写直接翻成投影行的代码。

子 feed：agentKey 懒建，首次从子代理转写候选路径全量 hydrate；watcher
扫到增量行继续喂（feed_jsonl_line）。子投影与主投影同协议同模型——
子 pane 与主窗口同一条消费管线。

挂接纪律：ingest 只在两处——session.emit（主）与
watcher/sub 路由（子），新增触发点必须经 v4hub，禁止绕过直调 feed。
逐字流式帧是另一个挂接点（v4_stream_main，只推进主投影、不进事件日志）。
"""
import json
import os
import re
import threading
import time

from . import v4feed as F
from . import v4rebuild as RB
from .consts import _sessions, _sessions_lock, log


_lock = threading.Lock()
_build_locks = {}           # sid -> 冷建串行锁（并发冷建双喂防）
_building = set()           # sid 集合：冷建进行中（门禁放行判据）
# 冷建窗口内的 live 事件**不能直投投影**（会让 live 行先占 rowId、历史
# append 到其后=行序倒挂）。改为 pending 队列：emit 只做 O(1) append 不阻塞，
# 冷建完成后按 seq 有序并入。
_building_pending = {}      # sid -> [env, ...]
_EMPTY_TTL = 30.0           # 零产出临时 feed 复用窗（防循环重建）
_empty_feeds = {}           # sid -> (epoch, at, feed)
_main_feeds = {}            # sid -> V4Feed
_sub_feeds = {}             # (sid, agentKey) -> V4Feed
# 子订阅意向表（FIFO 512）：watcher 按需 hydrate 的闸原本只认主 feed
# 在场，子 pane 先于主窗订阅/主 store 断连窗口期=闸死（转写出现也无人建
# feed，孤儿永不愈）。/v4/stream sub 订阅即登记，与主 feed 等价放行
_sub_wanted = []            # [(sid, agentKey), ...]

# 主投影订阅意向。无此集合的话，零 v4 客户端的会话每条 emit 都构建/重建
# 完整 v4 投影。使 ingest 在「无人订阅且 feed 未建」时直接返回：事件都在
# 持久日志里，订阅者到来时冷建照常重放，不丢数据。
_main_wanted = set()        # sid 集合（进程级，512 FIFO 上限同 _sub_wanted）


def v4_main_want(sid):
    """主 feed 订阅意向登记（/v4/stream 主 topic 订阅即登记）。"""
    with _lock:
        if sid in _main_wanted:
            return
        if len(_main_wanted) > 512:
            _main_wanted.clear()       # 简单兜底（session 数不可能过百）
        _main_wanted.add(sid)


def v4_sub_want(sid, agent_key):
    """子 feed 订阅意向登记（/v4/stream sub 分支调用）。"""
    with _lock:
        key = (sid, agent_key)
        if key in _sub_wanted:
            return
        _sub_wanted.append(key)
        while len(_sub_wanted) > 512:
            _sub_wanted.pop(0)


def v4_sub_wanted_has(sid, agent_key):
    with _lock:
        return (sid, agent_key) in _sub_wanted


def _drain_pending(feed, sid):
    """冷建窗口内 emit 收进 pending 的事件在此按 seq 有序并入——此时历史已落定，live 行
    自然排在它们之后（行序正确）。竞态收口：反复取空直到锁内一次性「取走最后一批 +
    摘标记 + 摘键」——三者同锁完成，之后 emit 只会走正常路径，不会有事件落在「列表已
    清空」与「标记已摘」之间被丢。
    循环必须有硬上界：退出条件是「连续两轮取空」，事件流不停（每秒上百条）则永不成立，
    blk 被长期占用 → 后续所有 v4_main_feed（新 SSE、对账、正常 ingest）全部阻塞，SSE
    无首帧 → 判死 → 重连死循环。限制：最多 3 轮、累计 60ms。超限后剩余 pending 由正常
    ingest 路径消费（标记摘掉后 emit 直接投 feed，不丢）。"""
    _deadline = time.time() + 0.06
    _fails = {}                      # seq -> 连续失败次数
    for _round in range(3):
        with _lock:
            _lst = _building_pending.get(sid)
            _batch = list(_lst) if _lst else []
            if _lst:
                del _lst[:]
            if not _batch and _round >= 1:
                _building.discard(sid)
                _building_pending.pop(sid, None)
                break
        if not _batch:
            time.sleep(0.02)
            continue
        for _env in sorted(_batch, key=lambda e: e.get("seq") or 0):
            try:
                feed.ingest(_env)
                _fails.pop(_env.get("seq"), None)
            except Exception:
                # 单条失败不静默丢，回队；回队必须计次——同一条永远失败时会每轮排在
                # 最前、吃光预算、挤掉新事件。同一 seq 失败 ≥2 次即丢弃并 warning。
                _sq = _env.get("seq")
                _fails[_sq] = _fails.get(_sq, 0) + 1
                if _fails[_sq] >= 2:
                    log.error("v4 冷建 pending 单条连续失败 %d 次，"
                              "丢弃 sid=%s seq=%s", _fails[_sq], sid, _sq)
                    continue
                log.exception("v4 冷建 pending 单条失败（回队） sid=%s seq=%s",
                              sid, _sq)
                with _lock:
                    _building_pending.setdefault(sid, []).append(_env)
        if time.time() >= _deadline:
            log.warning("v4 冷建 pending drain 达上界（余 %d 条） sid=%s",
                        len(_building_pending.get(sid) or []), sid)
            break


def v4_main_feed(s, acquire=False):
    """主 feed 懒建（feed 与 session 同生命周期；epoch 跟随账本）。

    初始化即重建：把事件按原序再喂一遍归约器（v4rebuild.rebuild_main）。日志
    覆盖全程的会话从第一条事件重放到最新；日志开始记之前的历史从转写合成。

    缓存键必须用 **harness sid（s.sid）**，绝不能用 `s.session_id`（claude
    uuid）——新会话首回合 session_id 从 None 被 CLI 首个 system/init 换成
    真 uuid，键一换 ingest 冷建新 feed 进注册表，用户
    已绑定的旧键 feed 成孤儿（页面的 SSE gen 循环还挂着它：ka 心跳照跳、
    帧永远没有，判死/重连全不触发=主窗永久冻结，刷新才拿到新键 feed 的
    全量快照假愈；用户实锤「新会话一直工作中、主窗什么都不显示，后台代理
    却在跑」）。子 feed 键（v4_sub_*）同批换 s.sid。
    acquire=True：所有返回路径的订阅计数在 hub
    锁内原子完成（含 TTL 复用/零产出临时/注册竞速各口），调用方随后
    sub_release；不采纳返回实例时必须自行 release。"""
    sid = s.sid
    with _lock:
        feed = _main_feeds.get(sid)
        if acquire and feed is not None \
                and feed.epoch == s.log.epoch:
            feed.sub_acquire()   # 锁内原子：reap 候选扫描同锁（快路径）
        blk = _build_locks.get(sid)
        # 重建没有产出时返回的临时 feed 不入册，而 routes 的对账
        # 每 5s 无条件再调本函数 → 空会话每 5s 打一次全量重建。TTL 内直接复用
        # 上次的临时 feed（仍不入册，零产出语义不变）；TTL 到期**不能转正入册**
        # ——转正在重建之前 return，该实例此后再也不会重建，该会话主窗永久没有
        # 历史。正确做法：正常重建。临时 feed 吃过的 live 行也在持久日志里，
        # 全量重放会把它们原样带回来。
        _e = _empty_feeds.get(sid)
        if _e is not None and _e[0] == s.log.epoch:
            if time.time() - _e[1] < _EMPTY_TTL:
                if acquire:
                    _e[2].sub_acquire()   # 临时实例同锁配对（不入册，reap 不可见）
                return _e[2]
            _empty_feeds.pop(sid, None)
        if blk is None:
            blk = _build_locks[sid] = threading.Lock()
    if feed is not None and feed.epoch == s.log.epoch:
        return feed
    with blk:                            # 冷建串行：并发冷建会双喂同一事件
        # （先建好的一方的补投与后一方的实时投递重叠，行画两遍）
        with _lock:
            feed = _main_feeds.get(sid)
            if acquire and feed is not None \
                    and feed.epoch == s.log.epoch:
                feed.sub_acquire()       # 双检早退口：锁内原子计数
            _building.add(sid)           # 冷建窗口内 emit 不得丢
            _building_pending.setdefault(sid, [])
        try:
            if feed is not None and feed.epoch == s.log.epoch:
                # 早返回：本次没有重建，pending 里的事件（若有）转投
                # 已存在的 feed，交由 finally 摘键兜底。
                with _lock:
                    _early = _building_pending.get(sid)
                    _evs = list(_early) if _early else []
                    if _early:
                        del _early[:]
                for _env in sorted(_evs, key=lambda e: e.get("seq") or 0):
                    try:
                        feed.ingest(_env)
                    except Exception:
                        # 单条失败不能吞掉整批——记异常后继续投递余下事件
                        # （丢掉一条 vs 丢掉一批，后者更糟）。
                        log.exception("v4 早返回 pending 单条失败 sid=%s seq=%s",
                                      sid, _env.get("seq"))
                return feed              # 双重检查：等锁期间他人已建好
            # 起点必须**严格大于**旧实例发过的任何 wseq。wseq 与账本 seq 都
            # 每事件 +1，按 `账本 last_seq + 余量` 推算时同额偏移会在特定
            # 事件数下撞出等号边界。现由 V4Feed 的**进程级高水位**兜底：
            # wseq_base 只是下界提示，实际起点取 max(提示, 进程已发放最大值
            # + 1)，从定义上严格递增。
            # 持久化小文件**不可信**：满盘/权限/被清会静默失败，失效形态
            # 不是「读回 0」而是「陈旧非零」（先成功写过、之后写失败 → 盘上
            # 是旧值）——陈旧值与真实水位有差时首批新事件拿到 ≤ 旧游标的
            # wseq，整批静默消失。故**无条件**取 max：`last_seq` 可作值下界
            # （每次 store.append 对应一次 ingest，上一代发过的 wseq 数
            # 不超过它）。代价只让**换代那一次**走整窗快照（换代本就该重对
            # 齐），快照 ack 的 toSeq 进入新空间后，后续重连全部安静续传。
            # 正确性主链是**实例身份匹配**（feed.incarnation，见 routes 的
            # base_inc 判据）——换实例必不匹配必快照。
            # **但数值单调不可删**：ack 与 snapshot frame 之间若断线，客户端
            # 会处于 (inc=新, seq=旧) 的撕裂态，身份判据放行；此时只有「起点
            # 高于旧游标 / 旧游标已越窗」能把它挡回去。数值单调是撕裂态的
            # **第二道兜底**，不是「次要属性」。
            _hint = max(int(getattr(s.log, "wseq_hwm", 0) or 0),
                        int(s.log.last_seq or 0))
            feed = F.V4Feed(epoch=s.log.epoch, wseq_base=_hint)
            # 让 feed 每次落账把 wseq 回写账本高水位（跨进程持久化见
            # store.wseq_hwm / session.to_meta 的 "wseq"）
            feed.log_store = s.log
            produced = False
            if (RB._needs_tail_first(s)
                    and _tail_give_up.get(sid, 0) <= time.time()):
                _tf = _cold_tail_first(s, sid, acquire, blk)
                if _tf is not None:
                    feed = _tf
                    return feed
            try:
                produced = RB.rebuild_main(feed, s)
            except Exception:
                log.exception("v4 主投影冷建失败 sid=%s", sid)
                # 不留半截：行和归约器的内部状态都停在出错的地方，之后的 live 事件
                # 会接在一个残缺的投影上。换一只空的，按零产出处理
                feed = F.V4Feed(epoch=s.log.epoch, wseq_base=_hint)
                feed.log_store = s.log
            _drain_pending(feed, sid)
            # 快照冷填 queue——不附 s.queue_list() 时，冷开/切回后的待发送
            # 队列条为空，直到下一条 queue 事件才恢复（用户切回来看到队列
            # 「消失」）。真源在 session._inbox。
            try:
                _q = s.queue_list()
                if _q:
                    feed.snap["state"]["queue"] = _q
            except Exception:
                pass
            with _lock:
                old = _main_feeds.get(sid)
                # 零产出而账本有历史（last_seq>0）= 这一次没能重建出来——空投影
                # **不缓存**（否则此后每次重连都发空 snapshot，前端整窗重建抹成
                # 空白）。本次请求仍返回（前端有空快照防御），下次冷建重试
                if not produced and (s.log.last_seq or 0) > 0:
                    log.warning("v4 主投影冷建零产出(不缓存) sid=%s "
                                "seq=%s", sid, s.log.last_seq)
                    # TTL 窗内复用本次结果，避免循环重建
                    _empty_feeds[sid] = (s.log.epoch, time.time(), feed)
                    if acquire:
                        feed.sub_acquire()   # 零产出临时口：锁内配对
                    return feed
                if old is None or old.epoch != s.log.epoch:
                    _main_feeds[sid] = feed
                    feed = _main_feeds[sid]
                    _empty_feeds.pop(sid, None)  # 正式入册：清零产出缓存
                else:
                    feed = old           # 锁内仍撞（epoch 竞速）：保留先入者
                if acquire:
                    feed.sub_acquire()   # 注册竞速口：给最终胜者计数
        finally:
            # add/discard 必须成对覆盖所有返回与异常路径——泄漏会让门禁对该
            # sid 永久放行，更糟的是该 sid 此后所有 emit 都进 pending 而没
            # 人消费（主窗永久冻结、无自愈，只能重启）。
            # drain 触及上界时可能仍有残留，摘标记**之前**必须把残留取走并
            # 投递。清理必须放 finally：用 for...else + break 的话，break 会
            # 跳过 else（Python 语义），恰好在上界路径上既不摘标记也不摘
            # pending = 事件黑洞。循环只为「尽量多投」，清理**永远**执行。
            _fd = time.time() + 0.05
            try:
                for _ in range(4):
                    with _lock:
                        _lst = _building_pending.get(sid)
                        _rest = list(_lst) if _lst else []
                        if _lst:
                            del _lst[:]
                        if not _rest:
                            break
                    for _env in sorted(_rest, key=lambda e: e.get("seq") or 0):
                        try:
                            feed.ingest(_env)
                        except Exception:
                            log.exception("v4 冷建残留 pending 单条失败 "
                                          "sid=%s seq=%s", sid, _env.get("seq"))
                    if time.time() >= _fd:
                        break
            finally:
                with _lock:
                    _left = _building_pending.get(sid)
                    _n = len(_left) if _left else 0
                    _building.discard(sid)
                    _building_pending.pop(sid, None)
                if _n:
                    log.warning("v4 冷建残留 pending 超上界丢弃 %d 条 sid=%s "
                                "（极端过载：新事件由正常 ingest 接管）",
                                _n, sid)
    return feed


# 后台全量建：尾部快建先注册了一份 feed 给首屏（只含最后几个回合）；全量建好后整份
# 换进注册表，已连的 SSE 在下一拍对账里换到新实例并收到一份快照（规则 1 整窗替换）。
# 快照的 rows 仍是尾窗（首屏本来就只要那一窗），但 turns / turnsTotal / older 出自
# 全量投影——导轨刻度齐了，往上翻页经 /v4/older 也从全量投影里取。
_full_builds = {}           # sid -> 正在后台全量的那份尾部 feed（并发只起一个）
_full_live = {}             # sid -> 后台全量重建期间实时落账的事件（换表时并进全量）
_full_tries = {}            # sid -> 后台全量失败/零产出的连续重试次数（见 _start_full_build）
_tail_give_up = {}          # sid -> 失效时刻：后台全量反复失败暂时退回同步全量
_TAIL_GIVE_UP_TTL = 600.0   # 降级有效期（秒）：过期后再给尾部先行一次机会
_FULL_RETRIES = 2           # 失败后最多再试几次；超过就降级走同步全量
_FULL_RETRY_DELAY = 2.0     # 重试间隔（秒）


def _schedule_full_retry(s, feed, hint, blk):
    """后台全量失败/零产出后延迟再试一次（_FULL_RETRIES 次封顶）。到点时这份
    尾部投影已换掉/删掉就不试了。"""
    sid = s.sid

    def go():
        try:
            with _lock:
                if _main_feeds.get(sid) is not feed or sid in _full_builds:
                    return
            if feed.epoch != s.log.epoch:
                return
            _start_full_build(s, feed, hint, blk)
        except Exception:
            log.exception("v4 后台全量重试起不来 sid=%s", sid)

    try:
        t = threading.Timer(_FULL_RETRY_DELAY, go)
        t.daemon = True
        t.start()
    except Exception:
        log.exception("v4 后台全量重试定时器起不来 sid=%s", sid)


def _start_full_build(s, feed, hint, blk=None):
    """尾部先行之后，后台把全量历史重放进一份新 feed，建好后换进注册表。
    blk 是冷建串行锁（_build_locks[sid]）：替换与补投在它里面做——外层冷建还在
    finally 收尾（pending 摘键）时不会和这里撞上（两处同时在动 _building/待投表）。"""
    sid = s.sid
    with _lock:
        if sid in _full_builds:
            return
        _full_builds[sid] = feed
        _full_live[sid] = []
    # 分界不再预先猜（账本水位 - 8）：全量重建实际读了哪些日志事件，由 rebuild_main
    # 落在 full.log_replayed / full.log_seq_last 上——走转写合成时它没读过日志，
    # 拿日志尾去补投只会把已经合成过的回合再画一遍。

    def run():
        full = None
        try:
            full = F.V4Feed(epoch=s.log.epoch, wseq_base=hint)
            full.log_store = s.log
            try:
                produced = RB.rebuild_main(full, s, live_tail=True, tail_broken=True)
            except Exception:
                log.exception("v4 后台全量重建失败 sid=%s", sid)
                return
            if not produced and (s.log.last_seq or 0) > 0:
                log.warning("v4 后台全量重建零产出(不替换) sid=%s", sid)
                return
            _swap_full(s, sid, feed, full, None, blk)
        finally:
            again = None
            retry = False
            with _lock:
                if _full_builds.get(sid) is feed:
                    _full_builds.pop(sid, None)
                    _full_live.pop(sid, None)
                cur = _main_feeds.get(sid)
                if (cur is not None and cur is not feed and cur is not full
                        and getattr(cur, "tail_only", False)
                        and cur.epoch == s.log.epoch):
                    again = cur
                elif cur is not None and cur is full:
                    _full_tries.pop(sid, None)
                elif cur is feed and getattr(cur, "tail_only", False):
                    # 失败/零产出：注册表还停在尾部投影。有限次退避重试，超过就把
                    # 这份尾部投影撤下，下次请求走同步全量（不再永远停在尾段）
                    n = _full_tries.get(sid, 0) + 1
                    if n <= _FULL_RETRIES:
                        _full_tries[sid] = n
                        retry = True
                    else:
                        _full_tries.pop(sid, None)
                        _main_feeds.pop(sid, None)
                        _tail_give_up[sid] = time.time() + _TAIL_GIVE_UP_TTL
                        log.warning("v4 后台全量重建 %d 次失败，撤下尾部投影改走同步全量 sid=%s",
                                    n, sid)
            if again is not None:
                _start_full_build(s, again, max(
                    int(getattr(s.log, "wseq_hwm", 0) or 0),
                    int(s.log.last_seq or 0)), blk)
            elif retry:
                _schedule_full_retry(s, feed, hint, blk)

    try:
        threading.Thread(target=run, name="v4-full-build-%s" % sid,
                         daemon=True).start()
    except Exception:
        log.exception("v4 后台全量重建线程起不来 sid=%s", sid)
        with _lock:
            if _full_builds.get(sid) is feed:
                _full_builds.pop(sid, None)
                _full_live.pop(sid, None)


def _swap_full(s, sid, tail_feed, full, cut, blk):
    """后台全量建好了：换进注册表，把后台重建期间落账的事件并进新投影。整段在冷建
    串行锁里（blk 一律取 _build_locks 的那一把，绝不新造——新造的锁只锁得住自己）。
    换的那一瞬起 emit 先排 pending，等并入完按 seq 有序放进，新事件不会抢在补投行
    前面占 rowId 造成行序倒挂。

    补投来源两路：后台线程跑着时实时 emit 的事件副本（_full_live，不依赖再读日志），
    以及全量实际重放过日志时按真实 seq 接着日志尾补（幂等，_seen_seq 判重）。走
    转写合成的全量（日志不可信）没有真实 seq，不能回放日志——只收合成之后落账的
    实时事件（ts 晚于合成读完转写那一刻），否则会把已经合成进历史的回合再画一遍。"""
    if blk is None:
        blk = _build_locks.setdefault(sid, threading.Lock())
    with blk:
        with _lock:
            cur = _main_feeds.get(sid)
            if cur is not tail_feed or tail_feed.epoch != s.log.epoch:
                # 期间被换掉/删掉了：丢弃。只清自己这条登记——同 sid 重建后新线程
                # 已经建了新的 _full_live，不能误清
                if _full_builds.get(sid) is tail_feed:
                    _full_live.pop(sid, None)
                return
            _main_feeds[sid] = full
            _empty_feeds.pop(sid, None)
            _building.add(sid)
            _building_pending.setdefault(sid, [])
            _live = _full_live.pop(sid, None) or []
        try:
            # 没打标记的（测试/直调喂出来的）按日志重放看待，照 cut 回放日志尾
            _replayed = bool(getattr(full, "log_replayed", True))
            _from = int(cut or 0) if cut is not None else int(
                getattr(full, "log_seq_last", 0) or 0)
            if _replayed:
                _ingest_sorted(s, full, _live)
                _catch_up(s, full, _from, getattr(full, "log_skip", None))
            else:
                _done_ms = int(getattr(full, "synth_done_ms", 0) or 0)
                if _done_ms:
                    # 同毫秒的事件也算「合成读过之后」的（投影末行 at 与它相等时合成
                    # 未含它）；合成末行的源事件不在 _full_live 里，不会重复
                    _live = [e for e in _live
                             if int(e.get("ts") or 0) >= _done_ms]
                _ingest_sorted(s, full, _live)
        finally:
            # 残留 pending 投完再摘 _building 标记：先摘标记的话新到事件会直投
            # full、抢在 seq 更小的补投事件前落账（行序倒挂）。投完一批在锁内
            # 复查 pending，空了才摘（与 v4_main_feed 收尾同款，带上界）。上界
            # 用尽后也必须在锁内成对摘掉 _building 与 pending 键：只清列表不摘键
            # 的话，之后 v4_ingest_main 见 pending 非 None 就把事件全 append 进来
            # 而没人 drain，该会话主投影永久冻结
            _fd = time.time() + 0.05
            _rest = []
            try:
                for _ in range(4):
                    with _lock:
                        _lst = _building_pending.get(sid)
                        _rest = list(_lst) if _lst else []
                        if _lst:
                            del _lst[:]
                    if not _rest:
                        break
                    _ingest_sorted(s, full, _rest)
                    _rest = []
                    if time.time() >= _fd:
                        break
            finally:
                with _lock:
                    _left = _building_pending.pop(sid, None)
                    _building.discard(sid)
                    if _left:
                        _rest.extend(_left)
                if _rest:
                    _ingest_sorted(s, full, _rest)


def _ingest_sorted(s, feed, evs):
    """按真实 seq 升序把一批事件喂进投影（重复的由 feed 的 _seen_seq 判重挡掉）。"""
    try:
        items = sorted(evs or [], key=lambda x: int(x.get("seq") or 0))
    except Exception:
        items = list(evs or [])
    for e in items:
        try:
            feed.ingest(e)
        except Exception:
            log.exception("v4 后台全量补投单条失败 sid=%s seq=%s",
                          s.sid if hasattr(s, "sid") else "?",
                          e.get("seq") if isinstance(e, dict) else "?")


def _catch_up(s, feed, from_seq, skip=None):
    """换进注册表之后，把分界之后落账的事件补投进全量投影（最多几轮，每轮只读日志尾）。
    日志尾读出来的最早一条比要补的还大（分界之后落得太多、超出尾窗）时退回按 seq 读全份
    日志——只在极端重负载下发生，正确性优先。

    skip：重放段之前已由转写合成覆盖的日志事件 (seq, ts) 集——倒退的 gap 会令它们
    的号大于重放段末号，只按 `seq > last` 过滤会把它们再补一遍（合成段已画过，重复）。
    跳过它们；跳过的号不推动游标（重放段末号仍是基准）。"""
    last = int(from_seq or 0)
    skip = skip or frozenset()
    try:
        for _ in range(6):
            evs = [e for e in s.log.journal_tail(3000)
                   if int(e.get("seq") or 0) > last
                   and (int(e.get("seq") or 0), e.get("ts")) not in skip]
            if not evs:
                # 账本号先发、盘上那行后写（append 锁内两步）：号已经走到前面而日志尾
                # 里还没有它——稍等再读，不要一次读空就收工
                if int(getattr(s.log, "last_seq", 0) or 0) > last:
                    time.sleep(0.01)
                    continue
                break
            evs.sort(key=lambda e: int(e.get("seq") or 0))
            if int(evs[0].get("seq") or 0) > last + 1:
                # 尾窗里最早一条已经跳过了要补的号（分界之后落得太多超出尾窗）：按 seq
                # 读全份日志。读出来还是接不上（日志被清/换写过）：不猜，到此为止。
                evs = [e for e in s.log.journal_events(last)
                       if (int(e.get("seq") or 0), e.get("ts")) not in skip]
                evs.sort(key=lambda e: int(e.get("seq") or 0))
                if not evs or int(evs[0].get("seq") or 0) > last + 1:
                    break
            for e in evs:
                try:
                    feed.ingest(e)
                except Exception:
                    log.exception("v4 后台全量补投单条失败 sid=%s seq=%s",
                                  s.sid, e.get("seq"))
            last = int(evs[-1].get("seq") or 0)
        if last < int(getattr(s.log, "last_seq", 0) or 0):
            log.warning("v4 后台全量补投到第 %s 号为止，仍落后账本（%s） sid=%s",
                        last, s.log.last_seq, s.sid)
    except Exception:
        log.exception("v4 后台全量补投失败 sid=%s", s.sid)


def _cold_tail_first(s, sid, acquire, blk=None):
    """大日志的冷建先走尾部：读文件尾、只重放最后几个回合，建好立刻注册给首屏；
    全量历史在后台重放，建好再换进注册表。返回尾部 feed（尾部建不出时返回 None，
    调用方退回同步全量）。"""
    _hint = max(int(getattr(s.log, "wseq_hwm", 0) or 0),
                int(s.log.last_seq or 0))
    feed = F.V4Feed(epoch=s.log.epoch, wseq_base=_hint)
    feed.log_store = s.log
    try:
        if not RB.rebuild_tail(feed, s):
            return None
    except Exception:
        log.exception("v4 主投影尾部快建失败 sid=%s", sid)
        return None
    need_build = True
    with _lock:
        # 注册进表：全量建好之前，SSE 订阅就挂在这份尾部投影上
        old = _main_feeds.get(sid)
        if old is not None and old.epoch == s.log.epoch:
            feed = old
            need_build = bool(getattr(feed, "tail_only", False))
        else:
            _main_feeds[sid] = feed
            feed = _main_feeds[sid]
            _empty_feeds.pop(sid, None)
        if acquire:
            feed.sub_acquire()
    if need_build:
        # 全量建好再换进注册表：后台线程做，不占请求线程
        _start_full_build(s, feed, _hint, blk)
    try:
        _q = s.queue_list()
        if _q:
            feed.snap["state"]["queue"] = _q
    except Exception:
        pass
    return feed


def v4_ingest_main(s, env):
    """session.emit 挂接（store 落账之后调用——persist-before-publish）。"""
    try:
        # 门禁：无订阅者且 feed 未建 → 不跑投影（没有订阅者的会话零开销）。
        # 事件都在持久日志里，订阅者到达时 v4_main_feed 重放重建。
        sid = s.sid
        with _lock:
            # 冷建进行中也必须收下：重建读的是它开始那一刻的日志，之后到收尾
            # 之间落账的事件不在那份快照里——不收就得等下一次重建才看得到。
            if (sid not in _main_wanted and sid not in _main_feeds
                    and sid not in _building):
                # 无人订阅、无 feed、非冷建：清掉后台全量的失败计数（feed 已经
                # 不在了，计数留着只会让下一次冷建少一次重试）
                _full_tries.pop(sid, None)
                return
            # 冷建进行中**不投给 feed、也不等 blk**（等 blk 会把
            # session.emit 的 reader 线程拖住；直投会让 live 行
            # 先占 rowId 造成行序倒挂）。改为 O(1)
            # 入 pending 队列，冷建收尾时按 seq 有序并入。
            # **append 必须在本锁内**：只取引用、出锁再 append 的话，与收尾
            # 的 `pop(sid)`（finally 块）之间存在窗口——收尾先摘键，随后的
            # append 落进孤儿 list → 既没进 pending 也没走 live 路径 → 事件
            # 永久消失且无自愈。
            # 后台全量重建期间落账的事件：副本进 _full_live（换表时并进全量）。
            # 放在 pending 判断之前——冷建外层收尾还在 drain、_building 未摘的那一小段，
            # 事件会被放进 pending（只喂尾部 feed），不在这里留副本的话全量换表时
            # 合成路径（不回放日志）就永久缺这条
            _fl = _full_live.get(sid)
            if _fl is not None:
                _fl.append(env)
            _pend = _building_pending.get(sid)
            if _pend is not None:
                _pend.append(env)
                return
        _f = v4_main_feed(s)
        # wseq 高水位由 `store.wseq_hwm` 的 setter **同步**落独立小文件
        # （见 eventlog/store.py）。这里不需要任何异步落盘——`_commit` 无论
        # 来自实时投递还是冷建之后的补投，都经过同一个 setter，不存在「某条路径忘了
        # 持久化」的缺口。
        _f.ingest(env)      # 重复 seq 由 _seen_seq 判重幂等丢弃
    except Exception:
        log.exception("v4 ingest main 失败 sid=%s seq=%s",
                      getattr(s, "session_id", "?"), env.get("seq"))


_stream_errs = 0            # 流式挂接的失败累计（日志限频用）


def v4_stream_main(s, frames, turn):
    """逐字流式帧挂接（HarnessSession._flush_stream 调用，frames 是读线程按时间窗
    攒的一批 [(事件, 毫秒), …]）。门禁同 v4_ingest_main：没人订阅、投影没建就不
    归约。冷建进行中直接丢——定稿帧会补投，丢的只是这一段不逐字显示；流式帧不进
    事件日志，所以也不进 pending。"""
    global _stream_errs
    sid = s.sid
    with _lock:
        if (sid not in _main_wanted and sid not in _main_feeds
                and sid not in _building):
            return
        if sid in _building:
            return
    try:
        v4_main_feed(s).stream(frames, turn)
    except Exception:
        # 一秒几十帧，逐帧打日志自己就能把盘刷满：前 3 次带栈，之后每 1000 次记一笔
        _stream_errs += 1
        if _stream_errs <= 3 or _stream_errs % 1000 == 0:
            log.exception("v4 stream main 失败 sid=%s（累计 %d 次）",
                          sid, _stream_errs)


def v4_invalidate_main(sid):
    """epoch 没换成功（/rewind 失败分支）：把主 feed 从注册表摘掉，逼下一次冷建
    按已截断的转写重建——否则旧 feed 的 epoch 仍等于 s.log.epoch，realign 后拿到
    的还是回滚前的全量快照。只摘 feed 与全量后台登记，不碰 _main_wanted（订阅
    意向留着，下一次对账重建即恢复）。"""
    with _lock:
        _main_feeds.pop(sid, None)
        _empty_feeds.pop(sid, None)
        _full_live.pop(sid, None)
        _full_builds.pop(sid, None)
        _full_tries.pop(sid, None)
        _tail_give_up.pop(sid, None)


def v4_drop_main(sid):
    with _lock:
        _f = _main_feeds.pop(sid, None)
        # 订阅意向一并回收，_main_wanted 不再无界。
        # **不 pop _build_locks**——删除瞬间另一线程可能正持该锁，随后第三个
        # 线程 get 到 None 会新建一把，两把锁并行冷建=双喂。锁对象开销可
        # 忽略，保锁更安全。
        _main_wanted.discard(sid)
        _building.discard(sid)
        _building_pending.pop(sid, None)
        _empty_feeds.pop(sid, None)
        _full_live.pop(sid, None)
        _full_builds.pop(sid, None)
        _full_tries.pop(sid, None)
        _tail_give_up.pop(sid, None)
    # wseq 高水位已在 store 的 setter 里同步落盘，drop 时无需兜底写。


# ---------------------------------------------------------------------------
# 子代理 feed
# ---------------------------------------------------------------------------

def v4_sub_feed(sid, agent_key, hydrate_paths=None, acquire=False):
    """子 feed 懒建：首次依序尝试 hydrate_paths（三源候选）全量重建。

    hydrate 颗粒无果（候选全 miss）时
    **不缓存**——空 feed 一旦缓存，此后 paths 修正也永远命中空实例（回放
    永远空白；用户实测「回放点开是空的」）。下次订阅携修正 paths 重试。
    hydrate 判据是「产出行数」不是「文件可读」：tasks/*.output 等
    候选可读但 feed_jsonl_line 零产出（格式不匹配），按可读判会停止尝试
    后续候选并缓存空实例；逐候选判 rows，空则换下一个。
    acquire=True：**取引用与订阅计数在 hub 锁内
    原子完成**——调用方（/v4/stream）随后才 sub_release。返回的实例
    （在册或零产出临时）计数已 +1，调用方不采纳时必须自行 release。"""
    key = (sid, agent_key)
    with _lock:
        feed = _sub_feeds.get(key)
        if feed is not None:
            if acquire:
                feed.sub_acquire()   # 锁内原子：v4_reap_idle 候选扫描同锁
            return feed
    # 子 feed 起点交给 V4Feed 的**类级高水位**分配（wseq_base=0 → 取
    # max(0, 进程 hwm+1)）：用毫秒时间戳作起点的话，时钟回拨或同毫秒两次
    # 重建会拿到 ≤ 旧 max 的起点，旧游标遂可落进新空间（同 epoch "sub" →
    # 永不回退快照）。
    feed = F.V4Feed(epoch="sub")
    _hit = None
    if hydrate_paths:
        for p in hydrate_paths:
            if not p:
                continue
            feed.hydrate_jsonl(p)
            if feed.snap["rows"]:
                _hit = p          # 产出过行的候选：整文件已被消费
                break           # 产出行即权威候选
    if _hit:
        _finish_if_orphaned(feed, sid)     # 重建出来还「在跑」的，先看派它的进程还在不在
        # 命中文件已整读（用户实测「打开子代理卡顿」）——offset 直推
        # 文件尾，订阅时刻对账（push_paths_once）零重读（每开一次 pane 都
        # 归零全量重读的话是 MB 级转写+逐行解析）。未产出候选不标，
        # 留给对账首读（幂等）
        try:
            from .subagent_watch import mark_offsets
            mark_offsets([_hit])
        except Exception:
            pass
    with _lock:
        if not feed.snap["rows"]:
            if acquire:
                feed.sub_acquire()   # 临时实例（不入册）同样配对计数
            return feed          # 全候选零产出：不缓存（下次携修正 paths 重试）
        got = _sub_feeds.setdefault(key, feed)
        if acquire:
            got.sub_acquire()        # 胜者（竞速输给在册实例时是旧者）
        return got


def v4_sub_ingest(sid, agent_key, obj):
    """watcher 增量行喂入（缺 feed 时静默——未订阅的子代理不建投影）。"""
    with _lock:
        feed = _sub_feeds.get((sid, agent_key))
    if feed is None:
        return False
    try:
        return feed.feed_jsonl_line(obj)
    except Exception:
        log.exception("v4 sub ingest 失败 %s/%s", sid, agent_key)
        return False


def v4_drop_sub(sid, agent_key=None):
    with _lock:
        if agent_key is None:
            for k in list(_sub_feeds):
                if k[0] == sid:
                    _sub_feeds.pop(k, None)
        else:
            _sub_feeds.pop((sid, agent_key), None)


# 会话进程结束时，还没结稿的子代理的合成结论（v4_sub_finish_all）
SUB_ORPHAN_FINAL = "（会话进程已结束，没有收到这个子代理的结论）"


def _finish_if_orphaned(feed, sid):
    """子投影冷建出来，它还没结稿，而派它的那个进程已经不在了：当场结稿。进程结束时推的合成结论只在
    内存里——子投影被回收之后、或工具重启之后再点开，是从转写重建的，不补这一下又是「工作中」。
    属于已经不在的进程：会话眼下没有进程；或转写最后一行早于当前进程的启动时刻（上一代进程派的。
    同一毫秒算本代：进程先起来才派得出）。当前进程派的、确实还在跑的不动；进程在跑却拿不到启动
    时刻的、或启动时刻晚于此刻的（墙钟回拨到了进程启动之前，锚点落在回拨前的时间轴上，回拨后写的
    行都「早于」它，没有依据判是上一代写的——读模型的代次锚点同此判定）也没有依据，不动。
    返回是否结稿了。"""
    if feed.snap["state"].get("done"):
        return False
    with _sessions_lock:
        s = _sessions.get(sid)
    if s is not None and getattr(s, "alive", False):
        started = int(getattr(s, "_proc_started_ms", 0) or 0)
        if not started or started > int(time.time() * 1000):
            return False
        rows = feed.snap["rows"]
        last = int((rows[-1].get("at") if rows else 0) or 0)
        if not last or last >= started:
            return False
    return bool(feed.finish_stopped(SUB_ORPHAN_FINAL))


def v4_sub_finish_all(sid, reason=SUB_ORPHAN_FINAL):
    """会话的进程结束了：它派出的子代理随之全部停下，转写里不会再有它们的结论行。还没结稿的
    子投影各推一条合成终态，开着这个窗格的人当场看到它停了（用户实测「已经失败的子代理还一直
    显示工作中（停不下来）」）。返回结稿了几份。"""
    n = 0
    with _lock:
        feeds = [fd for k, fd in list(_sub_feeds.items()) if k[0] == sid]
    for fd in feeds:
        try:
            if fd.finish_stopped(reason):
                n += 1
        except Exception:
            log.exception("子代理结稿失败 %s", sid)
    return n


def v4_main_has(sid):
    """该会话的 v4 主投影是否已建（watcher 按需 hydrate 的启用闸——
    主 feed 在场=有 v4 客户端订阅过本会话，子投影按需冷建才有意义；V3
    模式恒 False，watcher 行为与旧版完全一致）。"""
    with _lock:
        return _main_feeds.get(sid) is not None


def v4_sub_has(sid, agent_key):
    with _lock:
        return _sub_feeds.get((sid, agent_key)) is not None


def v4_sub_hydrate(sid, agent_key, paths):
    """watcher 按需冷建子 feed——pane 先开而转写后到（刚派发的代理
    CLI 尚未落盘）时，快照恒空；转写首行出现即按候选全量 hydrate 建出
    有内容的 feed 并缓存，此后 watcher 增量正常续喂（调用方须把本轮
    offset 推到文件尾——hydrate 已消费全量，增量跳过防重复）。
    返回是否建出有内容的 feed。"""
    if v4_sub_has(sid, agent_key):
        return True
    v4_sub_feed(sid, agent_key, paths)
    return v4_sub_has(sid, agent_key)


def v4_drop_session(sid):
    """会话删除/回收时清全部 feed。"""
    v4_drop_main(sid)
    v4_drop_sub(sid)


# 无订阅者的 feed 延迟回收（用户定调「子代理可无条件点开 ≠ feed 永久驻留」）。
# 只在显式 /delete 清的话，长期运行的工具进程里每个开过的会话都留下一份
# 全量投影（实测 8×2.6MB 子转写=30MB、大主会话 8320 行=67MB），跨会话
# 累积无上界。
_SUB_FEED_GRACE_S = 600.0     # 子 feed：无订阅者且 10 分钟无落账
_MAIN_FEED_GRACE_S = 300.0    # 主 feed：无订阅者且 5 分钟无落账。内存里只留最近一窗的行
                              # （更早的在冻结区），切回来只放冻结点之后的那一段，不必再给长宽限
# 主 feed 订阅刚归零的重连宽限。刷新页面 / 判死重连会让订阅断开一两秒再回来，「无落账」
# 的宽限挡不住这个：空闲会话早就满足了它，订阅一断、恰逢本循环扫描就被收走，页面回来
# 只能冷建（用户实锤「刚才还在，突然就没了，没切会话」）。归零不满这段一律不收
_MAIN_RESUB_GRACE_S = 120.0


def _resub_over(fd, now):
    """主 feed 的订阅归零是否已过重连宽限。没归零过（从没被订阅）不适用，算过。"""
    q = fd.subs_quiet_s(now)
    return q is None or q > _MAIN_RESUB_GRACE_S


def v4_reap_idle(now=None):
    """闲置 feed 回收（lifecycle._gc_loop 每 60s 调用一次）。

    回收判据（同时成立才收）：
      ① feed 当前无 SSE 订阅者（_subs_n==0——pane 关/页切走/无 v4 客户端）；
         主 feed 另要求归零已满重连宽限（_MAIN_RESUB_GRACE_S）——刷新页面 /
         判死重连的那一两秒里订阅是断开的，恰好撞上本循环就收走的话，页面回来只能
         冷建
      ② 距最后一次落账超过宽限——运行中代理的 feed 持续被 watcher 喂入
         增量、busy 会话的主 feed 持续被 emit 喂，天然免收（零抖动）
      ③ 主 feed 额外要求会话不在 busy（busy 期事件在流，天然不满足 ②；
         此闸是 busy 翻转 TOCTOU 的第二道防线）
    回收后的重开路径即既有冷建（功能不变，用户红线「必须能点开」）：
    子 pane 点击 → v4_sub_feed(paths) 全量 hydrate；主窗切回 →
    v4_main_feed 冷建（重放持久日志）。在飞订阅者的换 feed 感知由
    既有对账整窗快照自愈链承担（孤儿替换 / 实例身份比对）。

    门禁处置（主/子**有意不对称**）：
    - 主 feed：**保留 `_main_wanted`**。harness 自产镜像事件
      （subagent_started/subagent_result/turn_*）**永不落 CLI 转写**——
      无人观看期迟到的这类事件若被门禁丢弃，其 seq 在重开冷建的水位之下
      （`events_after` 严格 >），投影内永久缺失。保留门禁 → 下一条 emit
      经 v4_ingest_main 触发冷建并就地 ingest 自己，窗口内事件逐条自愈；
      这不是抖动：重建一次后 feed 存活，静默期再无重建。
    - 子 feed：**对称清 `_sub_wanted`**。子投影真源=转写文件（hydrate
      全量重建权威），watcher 门禁留键会在「续派/迟到 flush 每写一行」
      时无人观看地全量重析 MB 级转写（建了又收的 IO 循环）；重开 pane
      时 routes 会重新登记，链路无损。
    - `_empty_feeds`：零产出临时 feed 同窗回收（TTL 复用语义不受影响
      ——过期本就重建）。
    """
    now = time.time() if now is None else now
    # ① hub 锁内快照候选（不持锁查 _sessions——两把锁的获取序必须单向）
    with _lock:
        cand_sub = [k for k, fd in _sub_feeds.items()
                    if fd.subs_n() == 0
                    and now - fd.last_ingest_at > _SUB_FEED_GRACE_S]
        cand_main = [sid for sid, fd in _main_feeds.items()
                     if fd.subs_n() == 0
                     and now - fd.last_ingest_at > _MAIN_FEED_GRACE_S
                     and _resub_over(fd, now)]
        stale_empty = [sid for sid, e in _empty_feeds.items()
                       if now - e[1] > _MAIN_FEED_GRACE_S]
    if not cand_sub and not cand_main and not stale_empty:
        return
    # ② 主 feed 候选过会话 busy 闸（锁外独立取 _sessions）
    idle_main = []
    for sid in cand_main:
        s = v4_session_for(sid)
        if s is None or not bool(getattr(s, "busy", False)):
            idle_main.append(sid)
    # ③ 二次校验后回收（快照与查会话之间可能有新订阅/新落账，重验才收）
    with _lock:
        for k in cand_sub:
            fd = _sub_feeds.get(k)
            if fd is None or fd.subs_n() > 0 \
                    or now - fd.last_ingest_at <= _SUB_FEED_GRACE_S:
                continue
            _sub_feeds.pop(k, None)
            try:
                _sub_wanted.remove(k)   # 对称关门禁（见 docstring；重订阅再登记）
            except ValueError:
                pass
        for sid in idle_main:
            fd = _main_feeds.get(sid)
            if fd is None or fd.subs_n() > 0 \
                    or now - fd.last_ingest_at <= _MAIN_FEED_GRACE_S \
                    or not _resub_over(fd, now):
                continue
            _main_feeds.pop(sid, None)
            # 注意：**不 discard `_main_wanted`**——迟到的转写外镜像事件
            # 靠它维持入投影的通路（见 docstring）
            _empty_feeds.pop(sid, None)
        for sid in stale_empty:
            e = _empty_feeds.get(sid)
            if e is not None and now - e[1] > _MAIN_FEED_GRACE_S:
                _empty_feeds.pop(sid, None)


def v4_session_for(sid):
    with _sessions_lock:
        return _sessions.get(sid)
