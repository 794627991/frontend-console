# -*- coding: utf-8 -*-
"""v4 feed 注册中心：主/子 feed 懒建、冷启动重建（账本重放或 transcript
hydration）、session.emit 与 watcher 的挂接桥。

初始化两路（对照 ZCode resume/snapshot 服务端单方裁决）：
- 账本有事件（live 会话/近期）→ store.events_after(0) 逐条 ingest 重放——
  seq 连续，与后续 live 事件无缝（同源同序，无落盘滞后竞态）。
- 账本空（后端重启/旧会话冷开）→ transcript_for lines hydration 重建行
  （历史全终态；此后新事件按账本新序接续，无旧 live 残留）。

子 feed：agentKey 懒建，首次从子代理转写候选路径全量 hydrate；watcher
扫到增量行继续喂（feed_jsonl_line）。子投影与主投影同协议同模型——
子 pane 与主窗口同一条消费管线。

挂接纪律（404 精神）：ingest 只在两处——session.emit（主）与
watcher/sub 路由（子），新增触发点必须经 v4hub，禁止绕过直调 feed。
"""
import json
import os
import re
import threading
import time

from . import v4feed as F
from .consts import _sessions, _sessions_lock, log


def _ts_ms(v):
    """transcript 行 ts → epoch ms。ts 是 CLI jsonl 的 ISO-8601 字符串
    （直取 o['timestamp']）；按纯数字前缀截取会恒抛 ValueError 回落 0
    ——hydration 行全部无时刻，补放去重的末轮边界失效。
    与 subagent_projection._ts_ms 同款（ISO 优先、数字兜底）。"""
    import datetime
    s = str(v or "").strip()
    if not s:
        return 0
    try:
        return int(datetime.datetime.fromisoformat(
            s.replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        try:
            return int(float(s))
        except Exception:
            return 0

_lock = threading.Lock()
_build_locks = {}           # sid -> 冷建串行锁（并发冷建双喂防）
_building = set()           # sid 集合：冷建进行中（门禁放行判据）
# 冷建窗口内的 live 事件**不能直投投影**（会让 live 行先占 rowId、历史
# append 到其后=行序倒挂；且 snap["rows"] 被污染会让 _zero 判据失效、账本
# 前半段永久丢）。改为 pending 队列：emit 只做 O(1) append 不阻塞，冷建
# 完成后按 seq 有序并入（_claim_seq 挡住与 _replay_from 补放的重叠）。
_building_pending = {}      # sid -> [env, ...]
_EMPTY_TTL = 30.0           # 零产出临时 feed 复用窗（防循环水化）
_empty_feeds = {}           # sid -> (epoch, at, feed)
_main_feeds = {}            # sid -> V4Feed
_sub_feeds = {}             # (sid, agentKey) -> V4Feed
# 子订阅意向表（FIFO 512）：watcher 按需 hydrate 的闸原本只认主 feed
# 在场，子 pane 先于主窗订阅/主 store 断连窗口期=闸死（转写出现也无人建
# feed，孤儿永不愈）。/v4/stream sub 订阅即登记，与主 feed 等价放行
_sub_wanted = []            # [(sid, agentKey), ...]

# 主投影订阅意向。无此集合的话，零 v4 客户端的会话每条 emit 都构建/重建
# 完整 v4 投影（零订阅者 last_seq>0 时几次 emit 就触发几次全量 hydration）。
# 使 ingest 在「无人订阅且 feed 未建」时直接返回：账本是唯一真源，订阅者
# 到来时冷建照常从转写+账本重建，不丢数据。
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


def v4_main_feed(s, acquire=False):
    """主 feed 懒建（feed 与 session 同生命周期；epoch 跟随账本）。

    初始化（ZCode transcript-hydration 对位）：**transcript hydration 永远
    打底**（CLI 落盘转写是历史权威），账本只补「取水位时刻之后」的在飞事件
    ——重启后账本恢复 seq 水位但事件体不在，只按 `last_seq>0` 走重放的
    话投影只剩当前 turn（白屏根因）。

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
        # 零产出块挡（空投影不缓存）返回的临时 feed 不入册，而 routes 的对账
        # 每 5s 无条件再调本函数 → 空会话每 5s 打一次全量转写扫描（实测
        # 1.5~4.2s/次，持 blk）。TTL 内直接复用上次的临时 feed（仍不入册，
        # 零产出语义不变）；TTL 到期**不能转正入册**——转正在 hydration
        # 之前 return，该实例此后再也不会跑 hydration，该会话主窗永久没有
        # 历史。正确做法：正常重建，同时把旧临时 feed 的 live 行显式纳入
        # 重放范围——它们本来就来自账本（emit 先落 store 再 ingest），从 0
        # 全量重放即可原样重建，配合 _replay/_dup_hist 与 hydration 历史去重。
        _e = _empty_feeds.get(sid)
        _prev_empty = None
        if _e is not None and _e[0] == s.log.epoch:
            if time.time() - _e[1] < _EMPTY_TTL:
                if acquire:
                    _e[2].sub_acquire()   # 临时实例同锁配对（不入册，reap 不可见）
                return _e[2]
            if _e[2].snap["rows"]:
                _prev_empty = _e[2]      # 有过 live 行：重建后需从 0 重放
                _empty_feeds.pop(sid, None)
        if blk is None:
            blk = _build_locks[sid] = threading.Lock()
    if feed is not None and feed.epoch == s.log.epoch:
        return feed
    with blk:                            # 冷建串行（复审G1：并发冷建会双喂
        # 同一事件——先存者补放窗与后存者 live ingest 重叠=行双画）
        with _lock:
            feed = _main_feeds.get(sid)
            if acquire and feed is not None \
                    and feed.epoch == s.log.epoch:
                feed.sub_acquire()       # 双检早退口：锁内原子计数
            _building.add(sid)           # 冷建窗口内 emit 不得丢
            _building_pending.setdefault(sid, [])
        try:
            if feed is not None and feed.epoch == s.log.epoch:
                # 早返回：本次没有进行水化，pending 里的事件（若有）转投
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
            # （每个 store.append 对应一次 ingest/补放，上一代发过的 wseq 数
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
            h = s.log.last_seq           # hydration 起点水位
            _hydrate_main(feed, s)       # 转写全量打底（历史权威）
            # 零产出 = CLI 尚未把 jsonl 落盘（新会话首回合的常态），此时**账本
            # 才是唯一真源**，必须从 0 重放全量事件——只从 h 补放的话 h 已
            # 越过本回合全部事件，turn_started/user_echo/ask/turn_complete
            # 永久不可恢复（state 空、ask 丢、行只剩三条）。零产出时
            # h 不能被用作前置门：置 0 后 `if h > 0:` 会把整个补放块跳过。
            _zero = not _has_rows(feed) and h > 0
            if _zero:
                log.info("v4 主投影 hydration 零产出(账本全量重放) "
                         "sid=%s seq=%s", sid, h)
            if _zero:
                _replay_from(feed, s, 0, sid)      # 账本全量（唯一真源）
            elif h > 0:
                # 上一次是「有 live 行但零产出」的临时 feed（转写当时还没
                # 落盘）时，本轮起手水位虽 > 0，但这段历史只在账本里、不在
                # 转写里 → 必须从 0 全量重放才能取回。
                _lo = 0 if _prev_empty is not None else h
                _replay_from(feed, s, _lo, sid)
            # 冷建窗口内 emit 收进 pending 的事件在此**按 seq 有序并入**——
            # 此时 history/补放已落定，live 行自然排在它们之后（行序正确），
            # 且上方的 _zero 判据是在 hydration 与补放之后取的、不被 live
            # 污染。与 _replay_from 的重叠由 feed._claim_seq 的 seq 判重挡住。
            # 竞态收口：反复取空直到锁内一次性「取走最后一批 + 摘标记 +
            # 摘键」——三者同锁完成，之后 emit 只会走正常路径，不会有事件
            # 落在「列表已清空」与「标记已摘」之间被丢。
            # 循环**必须有硬上界**：退出条件是「连续两轮取空」，事件流不停
            # （每秒上百条）则永不成立，blk 被长期占用 → 后续所有
            # v4_main_feed（新 SSE、对账、正常 ingest）全部阻塞，SSE 无首帧
            # → 判死 → 重连死循环。限制：最多 3 轮、累计 60ms。超限后剩余
            # pending 由正常 ingest 路径消费（标记摘掉后 emit 直接投 feed，
            # 不丢）。
            _deadline = time.time() + 0.06
            _fails = {}                  # seq -> 连续失败次数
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
                        # 单条失败不静默丢，回队；回队必须**计次**——同一条
                        # 永远失败时会每轮排在最前、吃光预算、挤掉新事件。
                        # 同一 seq 失败 ≥2 次即丢弃并 warning。
                        _sq = _env.get("seq")
                        _fails[_sq] = _fails.get(_sq, 0) + 1
                        if _fails[_sq] >= 2:
                            log.error("v4 冷建 pending 单条连续失败 %d 次，"
                                      "丢弃 sid=%s seq=%s", _fails[_sq],
                                      sid, _sq)
                            continue
                        log.exception("v4 冷建 pending 单条失败（回队）"
                                      " sid=%s seq=%s", sid, _sq)
                        with _lock:
                            _building_pending.setdefault(sid, []).append(_env)
                if time.time() >= _deadline:
                    log.warning("v4 冷建 pending drain 达上界（余 %d 条）"
                                " sid=%s", len(_building_pending.get(sid) or []),
                                sid)
                    break
            try:
                _reconcile_live(feed, s)  # 在飞回合状态对账（busy/组头/hold）
            except Exception:
                log.exception("v4 冷建对账失败 sid=%s", sid)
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
                # hydration 零
                # 产出且账本有历史（last_seq>0）=定位失败——空投影**不缓存**
                # （否则此后每次重连都发空 snapshot，前端整窗重建抹成空白）。
                # 本次请求仍返回（前端有空快照防御），下次冷建重试 hydration
                if not _has_rows(feed) and (s.log.last_seq or 0) > 0:
                    log.warning("v4 主投影 hydration 零产出(不缓存) sid=%s "
                                "seq=%s", sid, s.log.last_seq)
                    # 严重8/MAJOR-4：TTL 窗内复用本次结果，避免循环全量水化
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


def _replay_from(feed, s, lo, sid):
    """账本补放：ingest 严格 > lo 的事件。补放期 _replay=True（与 hydration
    重叠的行不重画）。重复 seq 由 feed 侧的入口判重幂等丢弃。

    补放必须按 lo 原样、不许把水位抬到水化结束时的 last_seq：冷建期间
    `_main_wanted` 尚未登记（routes 先建 feed 后登记），`v4_ingest_main`
    会直接 return——抬水位的话那段事件两头都没人消费，消息彻底消失。
    (lo, h2] 与 live 份重叠由 seq 判重兜住。"""
    try:
        feed._replay = True
        for env in s.log.events_after(lo):
            feed.ingest(env)
        feed._replay = False
    except Exception:
        feed._replay = False
        log.exception("v4 账本补放失败 sid=%s lo=%s", sid, lo)


def _reconcile_live(feed, s):
    """冷建后与 session 真源对账，回填在飞回合的投影状态（用户实锤「新会话
    一直在工作中、主窗却定稿折叠成『已工作 22 分 13 秒』」）。

    根因：turn_started/turn_hold 是 harness 自产事件，**永不落 CLI 转写**
    ——hydration（转写打底）天然没有它们；账本补放又只回放水位之后
    （events_after 严格 >）。后端重启（账本恢复的水位在事件体之上）/回合一
    进行到一半才首次冷建 feed 时，turn_started 恒在水位之下 → busy/curTurn/
    _turn_rows/_held 永久丢失 → 前端 state.busy 缺省 false，把在飞回合当已
    完结定稿折叠（19 张工具卡全被藏起），而后台子代理实际还在跑（后台代理
    面板可见）。对账：busy 的会话末组头翻回 running、_turn_rows 登记（真
    turn_complete 到达收口既有组头，而非 _ensure_header 凭空建幽灵空组）、
    A 区补 busy/curTurn、_held 抑制迟到 result 兜底——「子代理结束，主窗
    同步结束」的链路由此闭环。"""
    tid = ""
    try:
        tid = (getattr(s, "_turn_id", "") or "").strip()
    except Exception:
        pass
    held = bool(getattr(s, "_held", False))
    busy = bool(getattr(s, "busy", False)) or bool(tid) or held
    if not busy:
        return
    bs = int(getattr(s, "busy_since", 0) or 0)
    with feed._lock:
        rows = feed.snap["rows"]
        # 翻转条件：转写已覆盖当前回合（末行时刻 ≥ 回合起点-2s 容差）。CLI
        # 尚未落盘当前回合时不翻——上一轮的定稿组头不能误伤，当前回合组头
        # 由后续带 turn 的行 _ensure_header 懒建。直插的卡不作数：成员答复的
        # 回显卡就贴着被它叫醒的那个回合的起点，算进去等于恒满足。
        last_at = max([int(r.get("at") or 0) for r in rows
                       if not _is_placed_mark(r)] or [0])
        hdr = None
        if rows and (not bs or last_at >= bs - 2000):
            for r in reversed(rows):
                if r.get("kind") == "turn_header":
                    hdr = r
                    break
        if hdr is not None:
            nr = dict(hdr)
            nr["state"] = "running"
            if not nr.get("startedAt"):
                nr["startedAt"] = nr.get("at") or bs
            nr.pop("endedAt", None)
            for i, r in enumerate(rows):
                if r.get("rowId") == nr["rowId"]:
                    rows[i] = nr
                    break
            if tid:
                feed._turn_rows[tid] = nr["rowId"]
            # 回填并回目标——冷建重放窗口里
            # machine_turn 已落账、turn_started 在水位之上时，补放的
            # turn_started 靠它并回原头，不再拆分
            feed._last_turn_rid = nr["rowId"]
        feed.snap["state"]["busy"] = True
        if tid:
            feed.snap["state"]["curTurn"] = tid
        feed._held = held
        # 对账直接改 snap 不经过 _commit，必须手动
        # bump 帧版本，否则 snapshot/帧文本缓存键（以 _ver 为准）认为
        # 「没变」，对账结果对后续订阅者不可见。
        with feed._cv:
            feed._ver += 1
            feed._cv.notify_all()


def v4_ingest_main(s, env):
    """session.emit 挂接（store 落账之后调用——persist-before-publish）。"""
    try:
        # 门禁：无订阅者且 feed 未建 → 不跑投影（V3 会话零开销）。
        # 账本是唯一真源，订阅者到达时 v4_main_feed 从转写+账本全量重建。
        sid = s.sid
        with _lock:
            # 冷建进行中也必须放行——冷建窗口内落账的事件若在此丢弃，而补放
            # 又按「已交给 live 线程」的假设跳过了它，则该事件永久消失。
            if (sid not in _main_wanted and sid not in _main_feeds
                    and sid not in _building):
                return
            # 冷建进行中**不投给 feed、也不等 blk**（等 blk 会把
            # session.emit 的 reader 线程拖住；直投会让 live 行
            # 先占 rowId 造成行序倒挂、并让 _zero 判据失效）。改为 O(1)
            # 入 pending 队列，冷建收尾时按 seq 有序并入。
            # **append 必须在本锁内**：只取引用、出锁再 append 的话，与收尾
            # 的 `pop(sid)`（finally 块）之间存在窗口——收尾先摘键，随后的
            # append 落进孤儿 list → 既没进 pending 也没走 live 路径 → 事件
            # 永久消失且无自愈。
            _pend = _building_pending.get(sid)
            if _pend is not None:
                _pend.append(env)
                return
        _f = v4_main_feed(s)
        # wseq 高水位由 `store.wseq_hwm` 的 setter **同步**落独立小文件
        # （见 eventlog/store.py）。这里不需要任何异步落盘——`_commit` 无论
        # 来自 live 还是冷建补放，都经过同一个 setter，不存在「某条路径忘了
        # 持久化」的缺口。
        _f.ingest(env)      # 重复 seq 由 _claim_seq 判重幂等丢弃
    except Exception:
        log.exception("v4 ingest main 失败 sid=%s seq=%s",
                      getattr(s, "session_id", "?"), env.get("seq"))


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
    # wseq 高水位已在 store 的 setter 里同步落盘，drop 时无需兜底写。


def _handback_texts(s):
    """扫主转写，取 hand-back 报告正文 {aid: 正文}，给 _hydrate_main 回填 Task 行用。
    扫盘（逐行扫大转写，112MB 会话实测 0.44s）必须**在 feed._lock 之外**做：持锁执行的
    话冷建期间所有 frames_after/snapshot_wire 阻塞（首帧延迟、订阅者空转）。所以单成
    一个函数，锁外调完再把结果带进锁里。"""
    _hb = {}
    try:
        import glob as _g
        # 新会话 session_id 为 None：拼接会 TypeError 被 except 吞掉、每次冷建打一条栈。
        # 无 sid 时无路径可扫，直接跳过（hand-back 回填由 live 事件路径覆盖）。
        if not s.session_id:
            _cands = []
        else:
            _cands = [p for p in _g.glob(os.path.join(
                os.path.expanduser("~"), ".claude", "projects", "*",
                s.session_id + ".jsonl")) if os.path.isfile(p)]
        for _fp in _cands:
            with open(_fp, "r", encoding="utf-8", errors="replace") as f:
                for _ln in f:
                    if "[Subagent hand-back]" not in _ln:
                        continue
                    try:
                        _o = json.loads(_ln)
                    except Exception:
                        continue
                    _c = (_o.get("message") or {}).get("content")
                    _t = _c if isinstance(_c, str) else \
                        next((str(b.get("text") or "") for b in _c
                              if isinstance(b, dict)
                              and "[Subagent hand-back]" in str(b.get("text") or "")), "") \
                        if isinstance(_c, list) else ""
                    if "[Subagent hand-back]" not in _t:
                        continue
                    _m = F.HB_AID_RE.search(_t)
                    if _m:
                        _hb[_m.group(1)] = F.hb_report_body(_t)
        if _cands:
            log.debug("v4 hydration 扫 %d 份转写取 hand-back sid=%s",
                      len(_cands), s.session_id)
    except Exception:
        log.exception("v4 hydration hand-back 扫描失败 sid=%s", s.session_id)
        _hb = {}
    return _hb


# 负责人会话流里的两张卡：用户 @ 成员的那一行、成员答复的回显那一行。它们不进 CLI 转写
# （用户拍板「这个红框内的回来的通知卡我很喜欢，务必保留」）——转写打底的重建靠
# 账本里还留着的、和 team/marks 的持久记录把它们放回来
_TEAM_MARKS = ("team_direct", "team_reply")     # 与 team.marks.KINDS 是同一份（测试对拍）


def _team_marks_before(s, h, with_ledger=True):
    """重建时要放回转写行之间的两张卡，按时刻升序。账本里还留着的水位 h 及之前的那些
    最权威；盘上的持久记录补账本里已经没有的（后端重启过、或被新事件挤出）。两条记录
    是不是同一张卡由 team.marks.key 判，两者同源于事件信封上的时刻。哪一路读失败都
    只是这次重建少几张卡，不挡重建本身。

    with_ledger=False 只给盘上独有的那几张（见 _bare_marks）：账本来源的仍要扫——
    盘上有、账本里也有的那几张得靠它认出来，否则同一个会重画。"""
    from src.harness.team import marks as _M
    out, seen = [], set()
    try:
        for env in s.log.events_after(0):
            seq = int(env.get("seq") or 0)
            m = _M.from_ledger(env) if seq <= h else None
            if m is None:
                continue
            seen.add(_M.key(m))
            if with_ledger:
                m["seq"] = seq
                out.append(m)
    except Exception:
        log.exception("v4 重建取两张卡的账本记录失败 sid=%s", s.sid)
    try:
        for m in _M.load(s.sid):
            if _M.key(m) not in seen:
                out.append(m)
    except Exception:
        log.exception("v4 重建读两张卡的持久记录失败 sid=%s", s.sid)
    out.sort(key=lambda m: m["at"])
    return out


def _place_marks(feed, marks, upto):
    """把时刻不晚于 upto 的卡（upto 为 None = 剩下的全部）接在投影行末尾——与转写行同
    一种直插写法：它们来自账本水位之前或盘上的记录，没有可重放的投递序号。调用方持
    feed._lock。账本里还在的那几条顺手登记为已见：补放再碰到同一个序号不会画第二遍。"""
    from src.harness.team import marks as _M
    while marks and (upto is None or marks[0]["at"] <= upto):
        m = marks.pop(0)
        feed._row_id += 1
        feed.snap["rows"].append(F.P.mk_row(
            feed._row_id, "", "marker", m["at"], 0, mkind=m["kind"], text=m["text"],
            **{k: m[k] for k in _M.FIELDS[m["kind"]]}))
        feed.snap["total"] += 1
        if m.get("seq"):
            feed._remember_seq(m["seq"])


def _is_placed_mark(r):
    """转写打底时直插进去的那张卡：没有投递序号（账本重放画的带）。"""
    return r.get("mkind") in _TEAM_MARKS and not r.get("atSeq")


def _has_rows(feed):
    """冷建到这一步有没有产出：直插的卡不算——它们既不来自转写也不来自账本重放，
    算进去的话零产出的判据就被破坏（转写还没落盘时会话里只有这两张卡是常态）。"""
    return any(not _is_placed_mark(r) for r in feed.snap["rows"])


def _bare_marks(feed, s):
    """转写读不出来、或是空的：没有行可以穿插，只把盘上独有的卡按时刻接在前头。这种
    投影按零产出走账本全量重放（v4_main_feed）——账本里还留着的卡由重放按序号画出来，
    直插的话会排到更早的事件前面。"""
    with feed._lock:
        _place_marks(feed, _team_marks_before(s, s.log.last_seq, False), None)


def _hydrate_main(feed, s):
    """transcript_for lines → 行（历史全终态；sub_* 段不进主投影——
    子内容走子 pane 是红线）。user 行开新轮。"""
    from .transcript import transcript_for
    try:
        lines = transcript_for(s)
    except Exception:
        log.exception("v4 hydrate main 失败 sid=%s", s.session_id)
        lines = []
    if not lines:
        _bare_marks(feed, s)
        return
    # Edit/MultiEdit 真实行号注入（用户实锤「所有编辑的代码行数又都不对了」）
    # ——_dln_inject 只挂在 V3 /transcript 端点，v4 hydration 直接调
    # transcript_for 漏了这一步的话 Edit 行 dln 全空=回放行号全错。
    # 懒导入避循环（routes 也 import 本模块）；注入逻辑/缓存与 V3 同源同口径
    try:
        from .routes import _dln_inject
        _dln_inject(lines)
    except Exception:
        pass
    _hb = _handback_texts(s)
    # 两张卡（team_direct / team_reply）不进转写，光靠转写打底会没：按时刻穿插回转写行之间
    _marks = _team_marks_before(s, s.log.last_seq)
    with feed._lock:
        turn_n = 0
        for l in lines:
            role = l.get("role")
            ts = _ts_ms(l.get("ts"))
            _place_marks(feed, _marks, ts)      # 时刻不晚于这一行的卡，排在它前面
            if turn_n == 0 and role != "user":
                # 开场非 user 行（sysnote/renew/开场白）归入 t1——先建 t1
                # header。否则该组无 turn_header（实测 a12：189 行挤无头组，
                # 前端把无头组当 running 渲染「工作中 6时2分」假秒表）
                turn_n = 1
                feed._row_id += 1
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "t1", "turn_header", ts, 0, state="success"))
                feed.snap["total"] += 1
            if role == "user":
                turn_n += 1
                feed._row_id += 1
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "t%d" % turn_n, "turn_header", ts, 0,
                    state="success"))
                feed.snap["total"] += 1
                feed._row_id += 1
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "t%d" % turn_n, "user_input", ts, 0,
                    text=l.get("text") or "", files=l.get("files") or [],
                    images=l.get("images") or []))
                feed.snap["total"] += 1
            elif role == "assistant":
                feed._row_id += 1
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "t%d" % max(turn_n, 1), "assistant_text",
                    ts, 0, text=l.get("text") or "", model=l.get("model") or ""))
                feed.snap["total"] += 1
            elif role == "thinking":
                feed._row_id += 1
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "t%d" % max(turn_n, 1), "reasoning",
                    ts, 0, text=l.get("text") or ""))
                feed.snap["total"] += 1
            elif role == "tool":
                feed._row_id += 1
                # Task/Agent/SendMessage 行在 hydration 时一律落 success 会让
                # 刷新后仍在跑的卡先按「完成」画（dataset.final 会摘掉同步
                # 标），冷同步失败/竞速窗口内用户看到假完成。无终态证据时落
                # running，由后续 feed 终态帧/冷同步收口。
                _tname = l.get("text") or ""
                _tres = l.get("result") or ""
                _stat = "success"
                # 判据不能只看「result 为空」——真实后台派发回执**文本非空**
                # （"Async agent launched successfully. (This tool result is
                # internal metadata and not a final result)…"，主转写实测
                # result 为空者不足 1%）。与 v4feed 同口径用 is_bg_ack
                # 判文本形态，命中即落 running，等真终态帧/冷同步收口。
                if (_tname in ("Task", "Agent", "SendMessage")
                        and (not str(_tres).strip()
                             or F.is_bg_ack(_tres))):
                    _stat = "running"
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "t%d" % max(turn_n, 1), "tool_call", ts, 0,
                    tool=_tname, status=_stat,
                    summary=l.get("summary") or "", input=l.get("input") or "",
                    output=_tres, tid=l.get("tid") or "",
                    dln=l.get("dln") or None))   # Edit 真实行号透传
                feed.snap["total"] += 1
            elif role in ("renew", "sysnote", "audit", "exit"):
                _tx = l.get("text") or ""
                # 后台保活探活卡不进投影（用户定调「这个不显示」）
                #（与 v4feed live 侧同滤；hydration 从 audit log 并入的回放行
                # 同样不落行）
                if role == "audit" and (_tx.startswith("[保活")
                                        or _tx.startswith("[限流")):
                    continue
                feed._row_id += 1
                # 系统提示行带上子类型（与 v4feed 的 live 侧同口径）：前端只画
                # task-notification（用户拍板，后台代理完成通知有摘要信息量），别的
                # 注入提示不画。不带的话刷新之后任务通知行会消失
                _extra = {}
                if role == "sysnote":
                    _extra["skind"] = ("task-notification"
                                       if l.get("kind") == "task-notification" else "")
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "", "marker", ts, 0, mkind=role,
                    text=_tx, **_extra))
                feed.snap["total"] += 1
            elif role == "peer":
                feed._row_id += 1
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "", "peer_notify", ts, 0,
                    title=l.get("title") or "协作回传",
                    brief=l.get("brief") or ""))
                feed.snap["total"] += 1
            elif role == "vision_relay":
                feed._row_id += 1
                feed.snap["rows"].append(F.P.mk_row(
                    feed._row_id, "t%d" % max(turn_n, 1), "vision", ts, 0,
                    prompt=l.get("prompt") or "", src=l.get("src") or "",
                    chan=l.get("chan") or "", tid=l.get("tid") or "",
                    dur=l.get("dur") or 0, status="done"))
                feed.snap["total"] += 1
            # sub_open/sub_text/... 不进主投影（红线：子内容只在子 pane）
        _place_marks(feed, _marks, None)         # 比转写最后一行还晚的，放末尾
        # hand-back 回填：重启后历史 Task 卡摘要永远显示「This agent's
        # report was delivered…」投递元数据（用户实锤）——live 事件路径的
        # 回填覆盖不到 hydration 重建的行，而主转写里 hand-back 注入行
        # （origin.kind=peer，transcript_for 不含）带 from aid+报告全文，
        # Task 行的元数据 output 自带同 aid，hydration 时就地配对回填。
        # 扫盘已在锁外完成（_hb），此处仅剩行遍历+字符串替换。
        try:
            if _hb:
                for _r in feed.snap["rows"]:
                    if _r.get("kind") != "tool_call" \
                            or _r.get("tool") not in ("Task", "Agent"):
                        continue
                    _out = str(_r.get("output") or "")
                    if not F.hb_is_meta(_out):
                        continue
                    _m2 = re.search(
                        r'delivered to you as a message from .([0-9a-zA-Z_-]{8,64})',
                        _out)
                    if _m2 and _m2.group(1) in _hb:
                        _r["output"] = _hb[_m2.group(1)][:4000]
        except Exception:
            # 这里不能 `except Exception: pass`：NameError 级别的缺陷会完全
            # 静默，回填实际失效却无人察觉。
            log.exception("v4 hydration hand-back 回填失败 sid=%s",
                          s.session_id)
        # 水位补放的去重键：hydration 已呈现的历史行不得被账本尾部补放重复
        # （rows 按 rowId 幂等，但 hydration 的行 rowId 与账本 delta 不是同一
        # 命名空间——用内容指纹兜底）
        try:
            feed._hydrated = True
            feed._hyd_keys = set(
                (r.get("kind"), (r.get("text") or "")[:200])
                for r in feed.snap["rows"])
            # 补放去重的单向上界：hydration 已呈现行的最大时刻。直插的卡不算——它们不
            # 参与补放去重，算进去会把上界抬到最近一张卡的时刻
            feed._hyd_max_at = max(
                [int(r.get("at") or 0) for r in feed.snap["rows"]
                 if not _is_placed_mark(r)] or [0])
        except Exception:
            pass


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
_MAIN_FEED_GRACE_S = 900.0    # 主 feed：无订阅者且 15 分钟无落账（大会话
                              # 冷建贵，宽限放长）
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
    v4_main_feed 冷建（hydration+账本重放）。在飞订阅者的换 feed 感知由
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
