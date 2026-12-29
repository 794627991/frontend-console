# -*- coding: utf-8 -*-
"""主投影冷建：重建 = 把事件按原序再喂一遍实时用的那个归约器。

刷新、重启之后看到的必须和实时看到的是同一份投影。保证这一点的办法只有一个
——两边走同一个归约器（V4Feed.ingest），区别只在事件从哪来：

  · 持久日志（SessionJournal）：从它开始记的那一刻起，实时归约吃过的事件原样
    都在，直接重放。日志覆盖了会话全程时，重建就是纯粹的重放。
  · 日志开始记之前的历史：那时没有日志，只能从 CLI 的转写 jsonl 把它「合成回
    事件」——转写规范行、团队卡的持久记录、hand-back 注入行翻成与实时同形的
    信封，再喂同一个归约器。

合成与重放的分界取日志里**第一次回合开始**：分界之前的历史全靠合成，从那一次
回合起全靠日志。分界落在回合起点上，所以没有哪个回合被劈成两半，也没有哪条
事件两边各算一遍。日志里一次回合开始都没有时，整段历史都合成。

合成出来的信封不占真实序号（seq=0）：它们是推出来的，不是当时记下来的；团队的
两张卡与日志开头段的 raw 提示行例外——它们带着自己的真实序号，重放段再投递一次
也不会画第二遍。合成
的那段历史在细节上只能逼近实时（工时按行时刻估算、没有 CLI 的 usage 读数），
从分界往后的回合同实时完全一致。

/rewind 换代另开的日志（rewound）只覆盖换代之后：它之前、被截断后保留的前段历史
在转写里，也要合成。痕迹文件（中断 / 退出、警示卡）不随回滚截断，回滚时往里记下这次
被丢弃的时间区间；合成时时刻落在任一被丢弃区间内的痕迹属于被回滚掉的回合，丢弃，
不并回保留段。区间从被丢弃回合的起始行起，保留段末回合自己的痕迹早于它、照旧留着。

日志不可信时（文件缺条、有残行、没有标记行、没写到账本水位……见 untrusted）整份不用：
那种缺的事件两边都没有，重放它只会得到一份永久少行的投影。历史全走合成。
"""
import datetime
import glob
import json
import logging
import os

log = logging.getLogger(__name__)

# 这两句文案由 transcript 定义（实时发的、转写回放给的都是它），这里只拿它当判据：超窗续接的注入消息在转写回放里
# 折成一行 renew，文案以 RENEW_TURN_PREFIX 开头——它是一条机器消息拉起的回合，其余 renew 行（压缩、自动续命摘要）
# 不开回合；trace 里的中断痕迹在转写回放里折成 role=exit 的行，靠 INTERRUPTED_TEXT 这句原文认回来
from .transcript import INTERRUPTED_TEXT, RENEW_TURN_PREFIX, TURN_ERROR_BRIEF
# 写类工具名单取归约器的那一份：合成出来的结果帧要过它同一个判据（见 v4feed.WRITE_TOOLS）。
# 重建本来就是把事件再喂一遍实时用的归约器，依赖方向只此一边，归约器不认识重建
from .v4feed import WRITE_TOOLS
# 同一次后台注入可能既留任务通知、又留 hand-back 正文（两条 user 行）：前后
# 这点时间内的第二条不再各开一个回合
_SAME_INJECTION_MS = 5000
# 子代理过程段行：子内容只在子窗格，不进主投影
_SUB_ROLES = ("sub_open", "sub_text", "sub_think", "sub_tool", "sub_result",
              "sub_note")
_TEAM_MARKS = ("team_direct", "team_reply")     # 与 team.marks.KINDS 是同一份（测试对拍）


def _ms(v):
    """转写行 ts → epoch 毫秒。ts 是 CLI jsonl 的 ISO-8601 字符串；按纯数字
    前缀截取会恒抛 ValueError 回落 0。数字形态兜底。"""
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


def _row_ms(l):
    """历史行的时刻：团队卡、hand-back 注入行与 raw 提示行带着收集时算好的毫秒数，
    其余行取转写上的时间戳。"""
    if l.get("role") in ("team_card", "handback", "raw"):
        return int(l.get("at") or 0)
    return _ms(l.get("ts"))


# 文件本身坏了的原因（SessionJournal.scan 报的）。有其中任何一个，这份日志就整份不可信
_BROKEN = ("unreadable", "no_head", "gap", "torn", "write_failed")


def untrusted(scan, ledger):
    """这份持久日志为什么不能拿来重建；能用返回空串。

    不能用的两种：文件本身坏了（缺条、残行、没有标记行、读不了、本进程写失败过），或者
    没写到账本水位（缺了尾巴）。这些情形下缺的事件两边都没有——日志里没有，转写合成
    又只管分界之前的那一段——重放它只会得到一份永久少行的投影。所以整份不用，历史全走
    转写合成：转写才是全程真源，代价只是那一段从精确重放降成合成逼近。这个会话的日志
    之后照旧往同一个文件里追加，到下一次换代为止，每次重建都是这样。"""
    if scan.get("reason") in _BROKEN:
        return scan["reason"]
    if int(scan.get("last_seq") or 0) < int(getattr(ledger, "last_seq", 0) or 0):
        return "behind"
    return ""


def journal_plan(s, live_tail=False, tail_broken=False):
    """这个会话的持久日志能直接重放多少。

    返回 (events, head, full)：events 是盘上全部事件；full 为真表示它覆盖了会话
    全程，原样重放即可；为假时只从第 head 条起重放（那一条是一次回合开始），
    前面的历史要合成。日志不可信时 events 是空的（见 untrusted）。

    live_tail：调用方是全量重建期间还会有新事件落账的后台路径（尾部先行之后的后台
    全量）。这时「日志落后账本水位」是正在写的尾巴（append 先发号、再落盘），不算
    不可信——缺的那几条由调用方补投。其它坏相（gap / torn / write_failed）照旧不
    信：日志本身坏了重放只会得到一份永久少行的投影。

    tail_broken：允许把「最后一个断点之后、seq 连续的那一段尾部」拿来回放（断点是
    重号/缺号/残行）。文件前面坏了不代表尾部坏：scan 的 tail_start 后的段本身完整，
    从它的第一个回合开始起重放，前面交给合成——和尾部先行投影看的是同一段日志，
    两份投影对得上。尾段没有回合开始（或坏相是 write_failed / unreadable / no_head）
    时照旧整份不用（no_head 与 _tail_segment 同口径：没有标记行的文件不走尾段）。"""
    scan = s.log.journal_scan()
    events = scan.get("events") or []
    if not events:
        # 没有日志可重放：历史只可能在转写里。水位也是 0 的会话多半什么都没有，
        # 但水位没随档案留下来的老会话同样长这样——一律去合成，转写是空的就
        # 合成不出东西，结果还是空投影
        return [], 0, False
    why = untrusted(scan, s.log)
    if live_tail and why == "behind":
        why = ""                       # 落后的是正被 emit 的尾巴，由调用方补投
    if why:
        if tail_broken and why in ("gap", "torn"):
            tail = events[int(scan.get("tail_start") or 0):]
            for i, e in enumerate(tail):
                if e.get("type") == "turn_started":
                    log.warning("会话的持久日志中部损坏（%s），只重放最后一个断点之后的"
                                "尾段（前面合成） sid=%s", why, s.sid)
                    return events, int(scan.get("tail_start") or 0) + i, False
        log.warning("会话的持久日志不可信（%s），这次重建历史全走转写合成 sid=%s", why, s.sid)
        return [], 0, False
    if scan.get("complete") and not scan.get("rewound"):
        # 换代新开的日志（rewound，/rewind 截断转写后另开的）只覆盖换代之后：它之前
        # 的历史——截断后保留的前段——在转写里，要从转写合成（见 synthesize_history）。
        # 当「全程」整份重放的话，回滚之后投影只剩换代后那几条事件，历史全部从
        # 界面上消失（切会话、重开重建也走同一条路，一样取不回）。rewound 落到
        # 下面：有换代后的 turn_started 就从它起重放、之前合成；没有就整段合成。
        return events, 0, True
    for i, e in enumerate(events):
        if e.get("type") == "turn_started":
            return events, i, False
    return events, len(events), False


def _live_turn(s, events):
    """会话当前回合的回合号——仅当它是「日志开始记之前开的」（它的回合开始事件
    不在日志里）时返回，否则空串。"""
    tid = (getattr(s, "_turn_id", "") or "") if getattr(s, "busy", False) else ""
    if not tid:
        return ""
    if any(e.get("type") == "turn_started" and e.get("turn") == tid
           for e in events):
        return ""
    return tid


def rebuild_main(feed, s, live_tail=False, tail_broken=False):
    """主投影冷建的唯一入口。调用方已持建锁、已登记冷建窗口。

    live_tail：后台全量重建（尾部先行之后），期间仍有事件落账——日志「落后账本水位」
    不算不可信，缺的那几条由调用方补投。返回这次重建有没有实质产出
    （见 has_substance）。

    tail_broken：见 journal_plan。返回这次重建有没有实质产出（见 has_substance）；
    成功落过哪些真实 seq 记在 feed.log_replayed / log_seq_last / log_skip 上。"""
    events, head, full = journal_plan(s, live_tail=live_tail,
                                      tail_broken=tail_broken)
    live, tail = "", events
    if full:
        pass
    else:
        upto = int(events[head].get("ts") or 0) if head < len(events) else None
        live = _live_turn(s, events)
        for env in synthesize_history(s, upto, events[:head], live):
            feed.ingest(env)
        tail = events[head:]
    for env in tail:
        feed.ingest(env)
    # 合成读完转写的时刻：后台期间落账的实时事件只有晚于它的才是「合成没包含的」
    # ——走转写合成的全量没有真实 seq，不能拿日志尾回放（会把已合成的回合再画一遍），
    # 只收这一批（见 v4hub._swap_full）。
    feed.synth_done_ms = (int(feed.snap["rows"][-1].get("at") or 0)
                          if (not full and feed.snap["rows"]) else 0)
    # 这份全量投影里实际落过哪些真实 seq：调用方据此决定补投分界（以及要不要按
    # 日志补投——走转写合成的那份里没有任何真实 seq，日志不可信，不能拿它回放）
    feed.log_replayed = False
    feed.log_seq_last = 0
    if tail:
        seqs = [int(e.get("seq") or 0) for e in tail if int(e.get("seq") or 0) > 0]
        if seqs:
            feed.log_replayed = True
            feed.log_seq_last = max(seqs)
    if live:
        _mark_in_flight(feed, live)
    # 重放段之外、已由转写合成覆盖的日志事件（seq, ts）：后台换表补投时按这份跳过
    # ——倒退的 gap 会令断点前的旧事件号码（更大）出现在重放段号码之后，只按
    # 「seq > 重放末号」过滤会把它们再补投一遍（合成段已画过，重复）
    try:
        feed.log_skip = frozenset(
            (int(e.get("seq") or 0), e.get("ts")) for e in events[:head]
        ) if not full else frozenset()
    except Exception:
        feed.log_skip = frozenset()
    return has_substance(feed, full)


# 尾部快建：从日志尾读这么多条事件（从尾往前连续、seq 连贯的一段）重放，给首屏先画
# 尾部；整段尾段都重放（从最早的回合开始起放），首屏尾窗之外更早的行前端往上翻页取
TAIL_BUILD_EVENTS = 8000
TAIL_BUILD_MAX_CHUNK = 24000  # 尾窗里找不到回合开始时，一次往前多读这么多条，最多三次


def _tail_segment(s, evs):
    """这个尾窗能不能拿来重放：返回 (可用, 有效起点下标)。

    write_failed 的日志不信；没有标记行的文件（no_head）不信——那种文件从头就没
    盖过章。尾窗内 seq 有断点（重号/缺号）时只认最后一个断点之后的那一段：段内
    连续，就是完整的一串事件；断在那一段里的才不能用。"""
    j = getattr(getattr(s.log, "store", None), "journal", None)
    if j is not None:
        if getattr(j, "_broken", False):
            return False, 0
        try:
            if os.path.exists(j.path + ".void"):
                return False, 0
            with open(j.path, "r", encoding="utf-8", errors="replace") as f:
                head = json.loads(f.readline() or "null")
        except Exception:
            return False, 0
        if not isinstance(head, dict) or head.get("j") != "open":
            return False, 0
    seqs = [int(e.get("seq") or 0) for e in evs]
    bad = [k for k in range(1, len(seqs)) if seqs[k] != seqs[k - 1] + 1]
    if not bad:
        return True, 0
    return True, bad[-1]


def _turn_starts(evs):
    return [i for i, e in enumerate(evs)
            if isinstance(e, dict) and e.get("type") == "turn_started"]


def tail_plan(s, n=TAIL_BUILD_EVENTS, turns=None):
    """冷建先给首屏的那一段要重放的事件：日志尾读 n 条（journal_tail 只返回从文件尾
    往前连续、seq 连贯的一段——遇断点/残行即停），从最早的回合开始处起放整段尾段
    （整回合起，不劈半）。读不出日志（没有文件、替身没这个方法）返回 []。

    turns 给了（测试/调用方指定）就只从倒数第 turns 个回合的开始起放。没给就把整段
    可信尾段都放了：尾部快建阶段的投影装下整段尾段，前端往上翻页（/v4/older）能
    逐页取到更早的回合，不用等后台全量建完。

    尾段要从某个回合起点起才重放（从回合中间起放会补出「运行中」的回合头）；
    尾窗里没有回合起点（长回合，上万条 cli_stream）时往前扩窗，一次多读
    TAIL_BUILD_MAX_CHUNK 条、最多三次。扩到头仍没有的，宁可不给（返回 []，调用方
    退回同步全量）。"""
    try:
        evs = s.log.journal_tail(n)
    except Exception:
        return []
    if not isinstance(evs, list) or not evs:
        return []
    try:
        ok, tail_from = _tail_segment(s, evs)
    except Exception:
        return []
    if not ok:
        return []
    if tail_from:
        evs = evs[tail_from:]
        if not evs:
            return []
    starts = _turn_starts(evs)
    total = n
    for _ in range(3):
        if starts:
            break
        total += TAIL_BUILD_MAX_CHUNK
        try:
            more = s.log.journal_tail(total)
        except Exception:
            break
        if not isinstance(more, list) or len(more) <= len(evs):
            break
        ok2, tf2 = _tail_segment(s, more)
        if not ok2:
            break
        if tf2:
            more = more[tf2:]
        evs, starts = more, _turn_starts(more)
        if len(evs) >= total:
            break
    if not starts:
        return []
    if turns is None:
        return evs[starts[0]:]
    i = starts[-turns] if len(starts) >= turns else starts[0]
    return evs[i:]


def rebuild_tail(feed, s):
    """尾部快建：只重放日志尾部（见 tail_plan）。返回有没有产出。"""
    # 这份投影不是全量（只有最后几个回合）：出线快照不能按「前端已有的第一行」做
    # since_row 过滤——尾部投影的行号是新的小号空间，跟垫片里旧 feed 的大行号对不上
    # （过滤会得出空窗）。标上它，路由层遇到它一律按尾窗出快照；全量换上来之后这个
    # 标记自然不在新 feed 上。
    feed.tail_only = True
    for env in tail_plan(s):
        feed.ingest(env)
    return bool(feed.snap["rows"])


# 日志大到同步全量重建会让人干等的线：超过它先给尾部快窗口，全量在后台建好再整窗替换。
# 2MB 的日志 scan+重放通常不到半秒；再往上（几十上百 MB）动辄数秒到十几秒。事件条数
# 是第二道：转写大、需合成的会话（日志 gap）耗时跟着账本水位走，水位过线也算大。
# 转写文件大小是第三道：日志坏了要读整份转写合成时，耗时跟着转写大小走。
TAIL_FIRST_BYTES = 2 * 1024 * 1024
TAIL_FIRST_EVENTS = 20000
TAIL_FIRST_TRANSCRIPT_BYTES = 16 * 1024 * 1024


def _needs_tail_first(s):
    """这个会话的冷建要不要走「尾部先行」：日志 ≥2MB，或账本水位 ≥20000 条，或
    转写文件 ≥16MB（日志坏了要整份读转写合成）。转写按 session_id 找当前文件；
    读不出/找不到不算。"""
    try:
        if int(s.log.journal_size() or 0) >= TAIL_FIRST_BYTES:
            return True
    except Exception:
        pass
    try:
        if int(getattr(s.log, "last_seq", 0) or 0) >= TAIL_FIRST_EVENTS:
            return True
    except Exception:
        pass
    try:
        sid = getattr(s, "session_id", "") or ""
        if sid:
            import glob as _g
            for p in _g.glob(os.path.join(
                    os.path.expanduser("~"), ".claude", "projects", "*",
                    _g.escape(sid) + ".jsonl")):
                try:
                    if os.path.getsize(p) >= TAIL_FIRST_TRANSCRIPT_BYTES:
                        return True
                except OSError:
                    pass
    except Exception:
        pass
    return False


def _mark_in_flight(feed, turn):
    """在飞回合的回合开始事件不在日志里时，「忙」这个状态也没有来源——补上，
    并让回合头是进行中的样子。"""
    with feed._lock:
        feed.snap["state"]["busy"] = True
        feed.snap["state"]["curTurn"] = turn
        with feed._cv:
            feed._ver += 1
            feed._cv.notify_all()


def has_substance(feed, full):
    """冷建有没有实质产出。

    日志覆盖全程的会话（full）：重放出来的任何行都算——之后也不再需要读转写。

    需要合成历史的会话：团队卡与 raw 提示行不算。团队卡（新开的负责人会话里直接
    @ 成员，转写是空的）重启后只剩这几张卡；raw 提示行是 /rewind 换代的 ⏪ 行或
    转写读不出来时只剩的合成行——投影要是缓存了，之后转写落盘的历史就进不来：
    按零产出处理，过一会儿重建。"""
    if full:
        return bool(feed.snap["rows"])
    for r in feed.snap["rows"]:
        if r.get("kind") == "marker" and r.get("mkind") in _TEAM_MARKS + ("raw",):
            continue
        return True
    return False


# ---------------------------------------------------------------------------
# 历史行的收集：转写规范行 + 团队卡记录 + 日志开头段的 raw 提示行 + hand-back 注入行
# ---------------------------------------------------------------------------
def _team_card_rows(s, head_events):
    """团队两张卡 → 历史行。它们不进 CLI 转写（用户拍板「这个红框内的回来的
    通知卡我很喜欢，务必保留」）：发出事件时记在盘上，事件本身在日志里。

    两个来源取并集、同一张只留一份（team.marks.key 判）：盘上的持久记录，和
    日志开头那一段（第一次回合开始之前，那一段不重放）里的卡事件。后者带着
    真实序号，原样保留——合成进投影后归约器按序号记账，同一条事件再投递一次
    不会画第二遍。"""
    from src.harness.team import marks as _M
    out, seen = [], set()
    try:
        for env in head_events:
            m = _M.from_ledger(env)
            if m is None or _M.key(m) in seen:
                continue
            seen.add(_M.key(m))
            out.append((m, int(env.get("seq") or 0)))
    except Exception:
        log.exception("v4 重建取两张卡的日志记录失败 sid=%s", s.sid)
    try:
        for m in _M.load(s.sid):
            if _M.key(m) not in seen:
                seen.add(_M.key(m))
                out.append((m, 0))
    except Exception:
        log.exception("v4 重建读两张卡的持久记录失败 sid=%s", s.sid)
    return [{"role": "team_card", "kind": m["kind"], "text": m.get("text") or "",
             "at": int(m.get("at") or 0), "seq": seq,
             "fields": {k: m[k] for k in _M.FIELDS[m["kind"]]}}
            for m, seq in out]


def _handback_rows(s):
    """主转写里的 hand-back 注入行 [(时刻毫秒, 原文)]。

    transcript_for 不出这种行（它的正文是子代理报告，不该成为用户气泡）；但
    归约器要靠它把报告回填到对应的派发工具行上，所以这里单独取出来交给它。
    只扫当前这一代的转写。"""
    out = []
    try:
        if not s.session_id:
            return out
        cands = [p for p in glob.glob(os.path.join(
            os.path.expanduser("~"), ".claude", "projects", "*",
            s.session_id + ".jsonl")) if os.path.isfile(p)]
        for fp in cands:
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                for ln in f:
                    if "[Subagent hand-back]" not in ln:
                        continue
                    try:
                        o = json.loads(ln)
                    except Exception:
                        continue
                    c = (o.get("message") or {}).get("content")
                    if isinstance(c, str):
                        text = c
                    elif isinstance(c, list):
                        text = next((str(b.get("text") or "") for b in c
                                     if isinstance(b, dict) and "[Subagent hand-back]"
                                     in str(b.get("text") or "")), "")
                    else:
                        text = ""
                    if "[Subagent hand-back]" not in text:
                        continue
                    try:
                        at = int(datetime.datetime.fromisoformat(
                            str(o.get("timestamp") or "").replace(
                                "Z", "+00:00")).timestamp() * 1000)
                    except Exception:
                        at = 0
                    out.append((at, text))
    except Exception:
        log.exception("v4 重建取 hand-back 注入行失败 sid=%s", s.sid)
    return out


def _next_timed(ms_of):
    """每一行之后最近一条读得出时刻的行的时刻（自己不算；后面没有给 None）。"""
    out = [None] * len(ms_of)
    last = None
    for i in range(len(ms_of) - 1, -1, -1):
        out[i] = last
        if ms_of[i]:
            last = ms_of[i]
    return out


def _guessed_ms(prev_ms, next_ms, upto):
    """读不出时刻的行按邻居估一个时刻：先跟前一条（转写按时间追加，它排在那一条之后）；
    前面没有读得出时刻的行就跟后一条。夹在分界两侧的（前一条早于分界、后一条已经进日志）
    归到后一条——它多半属于日志里那一个回合，重放会画它的真身，合成段再画就是两遍。
    两边都没有（整份都读不出）给 0：照原先留着。"""
    if prev_ms is None and next_ms is None:
        return 0
    if prev_ms is None or (upto is not None and next_ms is not None and prev_ms < upto <= next_ms):
        return next_ms
    return prev_ms


def _ms_to_iso(ms):
    """毫秒 → 转写同款的时刻写法（UTC、毫秒）：估出来的时刻要写回行上，下游一律按行上的 ts 办。"""
    dt = datetime.datetime.fromtimestamp(ms // 1000, tz=datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (ms % 1000)


def _env_drop_from(env):
    """回滚提示行带的丢弃起点时刻（毫秒，被丢弃部分第一行的时刻）；没带是 0。提示行
    只带当次回滚的起点，是痕迹文件里区间记录之外的一道：那次记录没写成时，最新一次
    回滚仍拦得住。早先的提示行只带 cut_ms（保留段末条内容行的时刻，比丢弃起点略早）
    ——沿用它的值，行为与当时一致；代价是那些会话保留段末回合自己的痕迹照旧被误丢。"""
    return int(env.get("drop_from_ms") or env.get("cut_ms") or 0)


def _head_raw_rows(head_events):
    """日志开头不重放那一段里的 raw 提示行（/rewind 换代的 ⏪ 行、stdout 上解析不了
    JSON 的行、未被良性过滤的 stderr 行）：它们不属于任何回合，重放段不收、合成段
    也不产——不在这里收进来，回滚之后这条提示就在重建里丢了。带着自己的真实序号
    （重放段再投递一次不画第二遍）。"""
    out = []
    for env in head_events:
        if env.get("type") != "raw":
            continue
        text = env.get("text") or ""
        if text:
            out.append({"role": "raw", "text": text, "at": int(env.get("ts") or 0),
                        "seq": int(env.get("seq") or 0)})
    return out


# 只带丢弃起点的提示行：右端取到无穷——它之后的痕迹属于换代后的回合，本来就不进合成段
_FOREVER = 1 << 62
# 叫停留下的两条痕迹（退出、中断）由两个线程写，相隔不超过进程退出等待的时长
_STOP_PAIR_GAP_MS = 5000


def _trace_is_dropped(ms, ts, ranges):
    """这条痕迹属不属于被回滚掉的部分：时刻落在任一被丢弃区间内就是。带毫秒的时刻
    精确比；秒级的（字符串里没有小数点）同一秒里的先后它自己说不清，那一秒整段都算
    模糊带——与任一区间有交叠就当被回滚的：区间起点恰好落在这一秒时宁可丢（留着会
    把保留段末回合错标成「已停止」，代价是保留段末回合自己写在同一秒里的秒级痕迹
    也被丢、回滚后变回正常完成）；区间右端落在这一秒之内时也宁可丢（否则被回滚回合
    自己的秒级痕迹会漏回来并回）。换代后一秒内的新痕迹属于之后的回合、本来就不进
    合成段。"""
    pad = 0 if "." in str(ts or "") else 999
    return any(ms <= b and ms + pad >= a for a, b in ranges)


def _rewind_dropped(s, head_events):
    """历次回滚被丢弃的时间区间 [(起点毫秒, 回滚时刻毫秒)]：痕迹文件里记的历代区间
    （见 transcript._rewind_mark），加上回滚提示行带的当次起点。没有回滚是空列表。"""
    from .transcript import _rewind_marks
    try:
        ranges = list(_rewind_marks(s.sid))
    except Exception:
        ranges = []
    for env in head_events or ():
        if env.get("type") == "raw":
            start = _env_drop_from(env)
            if start:
                ranges.append((start, _FOREVER))
    return ranges


def _history_rows(s, upto, head_events):
    """合成要用的全部历史行，按时刻升序（同一时刻保持原有先后）。只取时刻早于
    upto 的行；upto 为 None 表示不截断。读不出时刻的行按邻居估（_guessed_ms），
    估出来的写回行上的 ts——原先它得 0、排在历史最前面：有分界时要么恒被截进合成段
    （叫醒的回合在日志里的通知行因此画两遍），要么整类不合成（换代之前的历史里
    没有重放的真身，那一行就丢了）。

    历次回滚被丢弃的时间区间（见 _rewind_dropped）：时刻落在任一区间内的进程退出 /
    中断痕迹（exit）与警示卡（audit）属于被回滚掉的回合，丢弃——不再并回保留段把末
    回合错标成「已停止」，也不留下指向已不存在回合的卡。区间从被丢弃回合的起始行起、
    到那次回滚的时刻止；保留段末回合自己的痕迹写在该回合收尾时（被叫停、进程退出、
    旧审计结算），早于下一回合的起始——拿末条正文的时刻当分界会把它们误丢，被叫停的
    回合回滚后就从「已停止」变回正常完成。历代区间都从痕迹文件里来，所以两次以上回滚
    时更早被回滚回合的痕迹也丢得掉（每次回滚都换代另开日志，提示行只能带当次的起点）。
    日志开头段的 raw 提示行本来就落在分界之前，不受 upto 截断（同刻也不丢）。
    痕迹文件里早先写入的行是秒级时刻（没有毫秒位）：同一秒里的先后它自己说不清，
    那一秒整段都算模糊带、与任一区间有交叠就当被回滚的（见 _trace_is_dropped）——
    区间起点或右端落在这一秒时都宁可丢。"""
    from .transcript import transcript_for
    try:
        lines = [l for l in (transcript_for(s) or [])
                 if l.get("role") not in _SUB_ROLES]
    except Exception:
        log.exception("v4 重建解析转写失败 sid=%s", s.session_id)
        lines = []
    # Edit / MultiEdit 的真实行号（用户实锤「所有编辑的代码行数又都不对了」）：
    # 定位逻辑与 /transcript 端点同一份，这里不注入的话合成出来的行号全空
    try:
        from .transcript import _dln_inject
        _dln_inject(lines)
    except Exception:
        log.exception("v4 重建注入编辑行号失败 sid=%s", s.session_id)
    dropped = _rewind_dropped(s, head_events)
    ms_of = [_ms(l.get("ts")) for l in lines]
    after = _next_timed(ms_of)
    rows = []
    prev = None                 # 前一条读得出时刻的行的时刻
    for i, l in enumerate(lines):
        ms = ms_of[i]
        if not ms:
            ms = _guessed_ms(prev, after[i], upto)
            if ms:
                l = dict(l, ts=_ms_to_iso(ms))
        else:
            prev = ms
        if dropped and l.get("role") in ("exit", "audit") \
                and _trace_is_dropped(ms, l.get("ts"), dropped):
            continue            # 被回滚回合的痕迹
        rows.append((ms, 0, l, False))
    for r in _team_card_rows(s, head_events):
        rows.append((r["at"], 1, r, False))
    for r in _head_raw_rows(head_events):
        rows.append((r["at"], 1, r, True))
    for at, text in _handback_rows(s):
        rows.append((at, 2, {"role": "handback", "text": text, "at": at}, False))
    if upto is not None:
        rows = [x for x in rows if x[3] or x[0] < upto]
    rows.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in rows]


# ---------------------------------------------------------------------------
# 合成：历史行 → 信封
# ---------------------------------------------------------------------------

class _Synth(object):
    """把历史行翻成与实时同形的事件。回合由这里管：什么行开回合、开回合时声明
    什么来源、没有人收尾的回合在末尾按行时刻估算工时收口。

    这里只决定「发什么事件、什么时刻、算哪个回合」；事件长成什么样的信封由
    账本盖章（envelope_for），与落账的事件同一个函数，不在这里另拼一份。"""

    def __init__(self, s):
        self.log = s.log
        self.sid = s.sid
        self.out = []
        self.n = 0                 # 合成到第几个回合
        self.turn = ""             # 当前开着的合成回合号；空 = 没有回合开着
        self.origin = ""
        self.started = 0
        self.last = 0              # 本回合最后一条事件的时刻（估算工时用）
        self.waiting = False       # 本回合有工具调用还没等到结果
        self._skip_stop_peer = False   # 下一行是与上一行同一次叫停的那条痕迹，已一起合成

    def _emit(self, kind, ts, turn=None, seq=0, payload=None, counts=True, **data):
        """counts=False 的事件不算这一回合的工作内容（收口估工时时不看它）。"""
        body = dict(payload or {})
        body.update(data)
        t = self.turn if turn is None else turn
        self.out.append(self.log.envelope_for(
            {"kind": kind, "data": body, "ts": ts}, seq=seq, turn=t or None))
        if counts and t and t == self.turn:
            self.last = ts

    def _frame(self, ts, mtype, content, model="", extra=None):
        """一帧 CLI 消息（与 stream-json 的 assistant / user 帧同形）。extra 是帧顶层另带的字段。"""
        msg = {"role": mtype, "content": content}
        if model:
            msg["model"] = model
        payload = {"type": mtype, "message": msg}
        if extra:
            payload.update(extra)
        self._emit("event", ts, payload=payload)

    def _open(self, ts, origin):
        self._close(ts)
        self.n += 1
        self.turn = "h%d" % self.n
        self.origin = origin
        self.started = self.last = ts
        self.waiting = False
        self._emit("turn_started", ts, origin=origin)

    def _close(self, ts, err=False, stopped=False):
        """收口落在这一回合最后一条内容行上：下一回合何时开始、进程何时退出，
        都不是这一回合的工作时间（实时的工时是 CLI 报的，这里只能这样估）。
        stopped：这一回合是被用户叫停的，收尾事件的形态与实时相同（见 session 的 _turn_end）。"""
        if not self.turn:
            return
        end = min(self.last, ts) if ts else self.last
        worked = max(0, end - self.started)
        if stopped:
            self._emit("turn_error", end, duration_ms=worked, stopped=True)
        elif err:
            # 出错的原因与实时发的是同一句：投影把它写在回合头上，刷新前后得一样
            self._emit("turn_error", end, duration_ms=worked, brief=TURN_ERROR_BRIEF)
        else:
            self._emit("turn_complete", end, duration_ms=worked)
        self.turn = ""

    def _ensure(self, ts):
        """还没有回合就有内容行（开场白之类）：归到一个 CLI 自起的回合里。"""
        if not self.turn:
            self._open(ts, "backgroundResult")

    def _user(self, l, ts):
        self._open(ts, "userInput")
        self._emit("user_echo", ts, text=l.get("text") or "",
                   files=l.get("files") or [], images=[])

    def _sysnote(self, l, ts):
        kind = l.get("kind")
        if kind == "team-note":
            self._open(ts, "team_notice")
            # 实时在这之后发一条系统提示（回合头下面那一句摘要靠它），这里同口径
            self._emit("sysnote", ts, text=l.get("text") or "")
        elif kind == "task-notification":
            self._open(ts, "backgroundResult")
            # 与实时同口径（session 读线程补发）：后台任务完成的摘要挂到叫醒这一回合的标题上
            self._emit("sysnote", ts, text=l.get("text") or "")
        # 其余（系统提醒、注入的机器上下文）实时不产行，这里也不产

    def _renew(self, l, ts):
        if (l.get("text") or "").startswith(RENEW_TURN_PREFIX):
            self._open(ts, "renew")
        # 压缩、续命的标记落在回答之后很久，不是这一回合干活的时刻
        self._emit("renew", ts, counts=False, text=l.get("text") or "")

    def _tool(self, l, ts, ts_after):
        self._ensure(ts)
        blk = {"type": "tool_use", "id": l.get("tid") or "",
               "name": l.get("text") or "", "input": l.get("input") or {}}
        if l.get("dln"):
            blk["_dln"] = l["dln"]      # 归约器把它带到工具行上
        self._frame(ts, "assistant", [blk])
        if l.get("result") is None:
            self.waiting = True     # 进程没等到结果就没了
            return
        # 结果晚于调用才到：时刻取下一行的，没有下一行就与调用同刻。
        # 写文件类工具成功的结果带上 tool_use_result.filePath（与实时 CLI 帧同形）：
        # 否则合成出来的回合头没有变更集，重启后附件卡片只能靠 mtime 那一路兜。
        # 只补主链自己的写类工具：子代理写的文件这里不补（子代理工具行不进主转写，
        # 哪个回合派的、有没有被回滚掉都得另判），这类文件重建后只靠正文引用的 mtime 那一路出卡。
        extra = {}
        if not l.get("err") and (l.get("text") or "") in WRITE_TOOLS:
            inp = l.get("input") or {}
            fp = inp.get("file_path") or inp.get("notebook_path") or ""
            if isinstance(fp, str) and fp.strip():
                extra["tool_use_result"] = {"filePath": fp}
        self._frame(ts_after if ts_after and ts_after > ts else ts, "user",
                    [{"type": "tool_result", "tool_use_id": l.get("tid") or "",
                      "content": l["result"], "is_error": bool(l.get("err"))}], extra=extra)
        self.waiting = False

    def _peer(self, l, ts):
        self._open(ts, "backgroundResult")
        self._emit("peer", ts, turn="", name=l.get("name") or "其他会话",
                   text=l.get("text") or "")

    def _stop_peer(self, l, other):
        """另一条 exit 行是不是同一次叫停留下的那一条：一条是中断痕迹（INTERRUPTED_TEXT）、
        一条是退出提示，相隔不超过 _STOP_PAIR_GAP_MS。叫停时读线程写退出、中断线程写
        中断，谁先落盘不定。只看相隔、不看方向——合成的行序不保证按时刻排好。"""
        if other is None or other.get("role") != "exit":
            return False
        return abs(_row_ms(other) - _row_ms(l)) <= _STOP_PAIR_GAP_MS and \
            (l.get("text") == INTERRUPTED_TEXT) != (other.get("text") == INTERRUPTED_TEXT)

    def _exit(self, l, ts, nxt):
        text = l.get("text") or ""
        if self._skip_stop_peer:
            self._skip_stop_peer = False      # 这一对的前一条已经把两条一起合成了
            return
        if self._stop_peer(l, nxt):
            # 同一次叫停的两条痕迹，按实时到达的次序合成：退出提示先到、中断后到，回合由
            # 中断按已停止收口（归约器把这两条合成一行标记）。落盘顺序反过来也走这一条——
            # 先按退出把回合关掉的话，后一条找不到开着的回合，被叫停的回合就成了正常完成
            self._skip_stop_peer = True
            stop_row = l if text == INTERRUPTED_TEXT else nxt
            exit_row = nxt if stop_row is l else l
            self._emit("exit", _row_ms(exit_row), turn="", text=exit_row.get("text") or "")
            self._emit("interrupted", _row_ms(stop_row), turn="", text=INTERRUPTED_TEXT)
            if self.turn:
                self._close(_row_ms(stop_row), stopped=True)
            return
        if text == INTERRUPTED_TEXT:
            if self.turn:
                self._emit("interrupted", ts, turn="", text=text)
                self._close(ts, stopped=True)
            else:
                self._emit("interrupted", ts, turn="", text=text)
            return
        # 进程结束时回合还开着：转写里没有「回答完了」这一行，只能看它是不是还
        # 在等工具结果——在等的是被打断的，其余按做完算（回答完之后进程才退出
        # 是常态，标成出错就是冤枉）
        self._close(ts, err=self.waiting)
        self._emit("exit", ts, turn="", text=text)

    def _handback(self, l, ts):
        same = (self.turn and self.origin == "backgroundResult"
                and ts - self.started <= _SAME_INJECTION_MS)
        if not same:
            self._open(ts, "backgroundResult")
        self._frame(ts, "user", [{"type": "text", "text": l["text"]}])

    def line(self, l, nxt):
        role = l.get("role")
        ts = _row_ms(l)
        ts_after = _row_ms(nxt) if (nxt is not None and role == "tool") else 0
        if role == "user":
            self._user(l, ts)
        elif role == "sysnote":
            self._sysnote(l, ts)
        elif role == "renew":
            self._renew(l, ts)
        elif role == "thinking":
            self._ensure(ts)
            self._frame(ts, "assistant",
                        [{"type": "thinking", "thinking": l.get("text") or ""}])
        elif role == "assistant":
            self._ensure(ts)
            self._frame(ts, "assistant", [{"type": "text", "text": l.get("text") or ""}],
                        model=l.get("model") or "")
        elif role == "tool":
            self._tool(l, ts, ts_after)
        elif role == "peer":
            self._peer(l, ts)
        elif role == "exit":
            self._exit(l, ts, nxt)
        elif role == "audit":
            # 后台保活、限流提示不进投影（用户定调「这个不显示」）
            if not (l.get("text") or "").startswith(("[保活", "[限流")):
                self._emit("audit", ts, turn="", text=l.get("text") or "")
        elif role == "team_card":
            self._emit(l["kind"], ts, turn="", seq=l.get("seq") or 0,
                       text=l["text"], **l["fields"])
        elif role == "raw":
            self._emit("raw", ts, turn="", seq=l.get("seq") or 0, text=l.get("text") or "")
        elif role == "handback":
            self._handback(l, ts)

    def finish(self, open_turn=""):
        """收掉没有人收尾的最后一个回合。open_turn 非空表示它其实就是会话当前
        在飞的那个回合（回合开始事件没记到）：不收口，回合号改成它的，之后
        日志里带这个回合号的事件才接得上。"""
        if self.turn and open_turn:
            for env in self.out:
                if env.get("turn") == self.turn:
                    env["turn"] = open_turn
            return
        self._close(self.last)


def synthesize_history(s, upto, head_events=(), open_turn=""):
    """日志开始记之前的那段历史 → 信封序列。upto 是分界时刻，None 表示不截断；
    head_events 是日志开头不重放的那一段；open_turn 见 _Synth.finish。

    合成的信封不占真实序号（seq=0），只有原样并进来的团队卡事件带着自己的。"""
    rows = _history_rows(s, upto, head_events)
    synth = _Synth(s)
    for i, r in enumerate(rows):
        synth.line(r, rows[i + 1] if i + 1 < len(rows) else None)
    synth.finish(open_turn)
    return synth.out
