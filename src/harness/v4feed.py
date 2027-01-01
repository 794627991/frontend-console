# -*- coding: utf-8 -*-
"""v4 投影 feed：CLI 事件 → 行 delta 归约 + delta log + 订阅帧（拉模式）。

对照 ZCode bootstrap/zcode-protocol-v4/{product-projection,
conversation-topic-publisher}.ts 的 SSE 化移植：

- V4Feed 每会话一只（主会话 + 每个子代理各一只）。ingest(env) 把信封
  事件归约成封闭五操作 delta，用 v4proto.apply 推进自身快照（投影与
  delta 流逐字节一致是构造保证——服务端快照就是 apply 的产物）。
- 发布采用「共享 delta log + 订阅者游标」而非逐订阅者 push buffer：
  SSE 生成器每 30ms（FLUSH_MS）拉 frames_after(sent_seq)，对区间内 delta
  做 coalesce 打一帧。订阅者落后越出保留窗（floor）→ 拉 None → 发
  snapshot 帧重对齐（服务端单方裁决整窗替换，客户端没有猜结构路径）。
- 挂接顺序（persist-before-publish）：HarnessSession.emit → log.emit
  （store 锁内 seq 落账）→ 本 feed.ingest(env)。前端永远只消费投影。
- epoch：/rewind bump_epoch 时 feed 重建（_reset），旧订阅携旧 epoch
  重连只能拿 snapshot。
- 子代理 feed（V4AgentFeeds）：watcher 扫描 CLI 子代理转写 jsonl 的增量
  行 → feed_jsonl_line 归约入子投影；首次访问（hydrate）从文件全量重建。
  子投影与主投影共用 V4Feed 的行模型与帧协议——子 pane 与主窗口同管线。

行粒度对齐（.hg-unify-plan.md 核对结论）：assistant text/thinking 块级
一行；tool_use 一行、tool_result 终态 upsert。思考 / 正文逐字流出：流式帧
经 stream() 追加到这一行（row.delta），定稿帧到了换成整行；流式帧不进事件
日志，重放时只有定稿帧，行与实时一致（见 _final_text）。
"""
import bisect
import json
import logging
import os

import re
import threading
import time

import uuid

from . import v4proto as P
from . import v4freeze as FZ
from .transcript import COMPACT_MARK_TEXT

log = logging.getLogger(__name__)

FLUSH_MS = 30                  # 订阅帧合并窗口（ZCode continuous profile）
LOG_RETAIN = 600               # delta log 保留条数（越窗订阅者转 snapshot）

# CLI 逐字流式帧里哪些块在主投影上占行。工具块不占：它的行等定稿帧再建
_STREAM_KINDS = {"thinking": "reasoning", "text": "assistant_text"}

# 回合头上的来源（turn_header.origin）。谁开的这一回合由开回合的那一方声明，
# 前端照着画来源头，不从消息文本里猜。词表外的值一律按用户输入。
_EDIT_TOOLS = ("Edit", "MultiEdit")     # 改动类工具：行上带各处编辑在文件里的起始行
# 写文件类工具：成功的结果所带 filePath 才记进回合的变更集——归约器实时按它判（工具名明知不在
# 名单里的结果不记），重建合成结果帧时按它筛（v4rebuild._Synth._tool）。两处认这一份，各写一遍
# 的话改了一处另一处静默失配
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
_TURN_WINDOW = 21                       # 出线快照保最后这么多回合（20 回合窗 + 1 回合做归档条的锚）
TURN_ORIGINS = (
    "userInput",          # 用户手打的消息（排队后被发出的也是）
    "backgroundResult",   # CLI 自发：后台任务完成通知
    "renew",              # 上下文超窗后的自动续接
)
# TAIL_ROWS 行数闸已删除（与回合窗并存必打架，见 snapshot_wire 注释）；
# wire_snapshot 的 tail 参数保留仅供单测直接调用


def _txt(content):
    """CLI content 块列表 → 纯文本（str 直通；list 拼 text 块）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(b.get("text") or "")
        return "\n".join(parts)
    return ""


_BG_ACK_RE = re.compile(
    r"^\s*(?:Async\s+)?agent\s+launched\s+successfully"
    r"|^\s*\{[^\n]{0,40}\"?agentId\"?\s*:", re.I)


def is_bg_ack(text):
    """后台派发回执判据（单点）。真实回执两种形态：
    ① "Async agent launched successfully. (This tool result is internal
    metadata and not a final result)…"
    ② JSON 对象 `{"agentId": "...", "status": "success"}`。
    必须行首锚定：审计/复盘类结论里**提到** "launched successfully"、
    "for internal use" 的文本若按子串匹配会被误判成 ACK → 真完成卡
    永久 running、秒表永跑。"""
    return bool(_BG_ACK_RE.search(str(text or "")[:400]))


_HB_META_PREFIXES = (    # 元数据判定单点：真实转写里有两种投递元数据文案（CLI 版本
    # 差异），且多数带 2 空格缩进。v4hub 与 v4feed 共用此处，CLI 改文案只改
    # 一处；调用方一律先 strip。
    "This agent's report was delivered",
    "The agent's report was delivered",
    "delivered to you as a message from",
)


def hb_is_meta(text):
    """hand-back/任务回执文本是否为「投递元数据」而非真结论。
    只认 strip 后 startswith：子串包含会把真结论正文里**提到**该短语的
    文本也判成元数据丢弃（丢真结论）。只有整段以元数据前缀开头的才是
    CLI 的投递说明。"""
    s = str(text or "").strip()
    return any(s.startswith(p) for p in _HB_META_PREFIXES)


def _in_obj(inp, cap=4000, cut=None):
    """tool_use input → 可渲染对象：超长字符串值截断防爆，列表里的对象下到一层（多处编辑的每一处走同一条
    规则，不然防爆防不到它们）。截过的字段在 cut 里记下原文的行数（键是字段路径），行上另带着——读的人要
    知道自己看到的只是开头一段。"""
    if not isinstance(inp, dict):
        return {}
    return {k: _in_val(v, cap, cut, k, 1) for k, v in inp.items()}


def _in_val(v, cap, cut, path, depth):
    if isinstance(v, str):
        if len(v) <= cap:
            return v
        if cut is not None:
            cut[path] = v.count("\n") + 1
        return v[:cap] + "…"
    if depth < 3 and isinstance(v, list):
        return [_in_val(x, cap, cut, "%s[%d]" % (path, i), depth + 1) for i, x in enumerate(v)]
    if depth < 3 and isinstance(v, dict):
        return {k: _in_val(x, cap, cut, "%s.%s" % (path, k), depth + 1) for k, x in v.items()}
    try:
        json.dumps(v, ensure_ascii=False)
        return v
    except Exception:
        return str(v)


def usage_input_side(u):
    """**一次**模型请求的输入侧 tokens = input + cache_read + cache_creation。
    它才是「这次请求时上下文有多大」；读不到、不是正数一律回 0。

    只许用在单次请求的 usage 上（assistant 帧、jsonl 里的一条 assistant 行）。
    result 帧的 usage 不是单次口径，见 _settle_result_usage。"""
    try:
        if not isinstance(u, dict):
            return 0
        v = (int(u.get("input_tokens") or 0)
             + int(u.get("cache_read_input_tokens") or 0)
             + int(u.get("cache_creation_input_tokens") or 0))
    except (TypeError, ValueError):
        return 0
    return v if v > 0 else 0


_MIN_GEN_MS = 200        # 生成窗口下限：比这短评不出速率（zcode 同款判定）
_MAX_GEN_MS = 3600000    # 生成窗口上限（1 小时）：超了按不可评分处理
_RATE_WIN_MS = 2000      # 实时速率滑窗：只看最近 2 秒的字符增量
_RATE_MIN_SPAN_MS = 200  # 滑窗跨度不足评不出速率（首个字刚出来那一拍）
_RATE_MIN_TOK = 40       # chars/token 校准门槛：流式字符与输出都够 40 才校准
_C2T_DEF = 2.0           # 默认每 token 几个字符（中英混合，zcode 同值）——首回合校准前实时速率按它换算
_C2T_MIN, _C2T_MAX = 1.0, 6.0
_C2T_ALPHA = 0.35        # 校准平滑：新值占 0.35、旧值占 0.65


_RATE_PUSH_MS = 400      # 实时速率推帧节流：稳态 0.4 秒一次（快照每 30ms 合并一次，逐帧推没必要）

_USAGE_LOG_MAX = 4000    # 用量增量按账本序号最多记这么多条：回退要的是「最近一次冻结点之后」那一段。超限时只截
                         # 窗口外的（_usage_trim），冻结成功后之前的折成一条（_usage_fold）——窗口内的结算本身
                         # 就超限时照留，上限是防泄漏的、不是硬界


def _usage_note(red, seq, before, state):
    """把这一次结算给账添了多少、添完之后「最近一次」的值是多少，按账本序号记下来（见 V4Feed._carry_out）。
    before 是结算前那几本账的快照。没有账本序号的结算不记。"""
    log = getattr(red, "_usage_log", None)
    if log is None or not seq:
        return
    log.append((int(seq), {"all": red._tps["all"] - before[0], "rated": red._rated_out - before[1],
                           "gen": red._all_gen_ms - before[2], "cr": red._cache_r - before[3],
                           "cn": red._cache_n - before[4], "sub": red._tps["sub"] - before[5]}, state))
    if len(log) > _USAGE_LOG_MAX:
        _usage_trim(red, log)


def _usage_trim(red, log):
    """超限时只截永远不会再被减的：序号在热区窗口首行之前的增量（之后的冻结点不会早于那一行）。按条数
    截最早的会把窗口内那一段的开头截掉——回退不全，续放把那些结算再来一遍，冷建后累计输出偏大。"""
    first = red._window_first_seq()
    k = next((i for i, (seq, _d, _s) in enumerate(log) if first and seq >= first), len(log))
    del log[:min(k, len(log) - _USAGE_LOG_MAX)]


def _settle_result_usage(red, data, ms, turn, seq=0):
    """result 帧的账务结算：TPS 累计、缓存命中率、估值清零。单独成函数：收口分支已经很长，
    账务这一段自成一体。

    **不写 ctxLive**（用户实锤「容量卡 1.0M/1M（96%）假满」）。CLI result
    帧的 usage 是整个回合里主循环各次请求的**累加**，不是任何一次请求的
    输入大小——本机 CLI 对这个字段的说明原文是「MAIN AGENT LOOP ONLY
    … per-turn」；实测一个两次请求的回合 507620 + 507821 = 1015441，正是
    96% 的假满。有工具调用的回合至少两次请求，累加值至少是真值的两倍：
    超窗判坏只丢得掉 >100% 的那部分，上下文过了窗口三分之一之后，两次
    请求的回合留下的 67%~100% 假值全部漏网。ctxLive 只认 assistant 帧的
    单次请求口径（_reduce_cli），与 jsonl 真值同源。
    """
    sig = (turn, json.dumps(data, sort_keys=True, ensure_ascii=False, default=str))
    seen = getattr(red, "_result_sigs", None)
    if seen is None:
        seen = set()
        red._result_sigs = seen
    if sig in seen:
        return      # 同一回合的同一个结果帧再来一遍（重复 / 补发）：不重算
    before = (red._tps["all"], red._rated_out, red._all_gen_ms, red._cache_r, red._cache_n, red._tps["sub"])
    u = data.get("usage") or {}
    ot = int(u.get("output_tokens") or 0)
    if ot > 0:
        red._tps["toks"] = ot
        red._tps["all"] += ot
        # 速率分母用「纯生成窗口」（参考 zcode：分子 output_tokens 含思考，分母按段累加、
        # 段间工具等待不计入）。结果帧的 duration_ms 是整轮墙钟，含 Bash 等工具执行与请求间
        # 等待，拿它当分母会把速率严重低估（实测同一回合 20 / 112 tok/s）。流式帧记下的
        # thinking / text 块区间由 _assistant_deltas 累进 _turn_gen_ms；没有流式时间（旧日志、
        # 无定稿帧）才退回结果帧时长，并按 zcode 的 [200ms, 1h) 窗口拒掉不可评分的段
        gen = getattr(red, "_turn_gen_ms", 0) or 0
        if not (_MIN_GEN_MS <= gen < _MAX_GEN_MS):
            gen = ms if (isinstance(ms, (int, float)) and _MIN_GEN_MS <= ms < _MAX_GEN_MS) else 0
        red._turn_gen_ms = 0      # 这一回合的生成窗口已结算（同一结果帧重复由 _result_sigs 挡住不重算）
        if gen:
            red._tps["last"] = round(ot * 1000.0 / gen, 1)
            # 会话均速：全会话加权（Σ可评分输出 ÷ Σ生成窗口），不被碎片小段拉偏；
            # 不可评分的输出（没有窗口的）既不进分子也不进分母
            red._rated_out = getattr(red, "_rated_out", 0) + ot
            red._all_gen_ms = getattr(red, "_all_gen_ms", 0) + gen
            red._tps["avg"] = round(red._rated_out * 1000.0 / red._all_gen_ms, 1)
        # chars/token 校准（参考 zcode）：本回合逐字流出的字符数（正文 + 思考 + 工具入参，_live_chars
        # 按定稿全文累加、流式期不计，不重不漏）÷ 实报 output_tokens 才是这个模型的真实换算比；
        # 两个都够 40 才校准（太小的数被一个标点 / 一个工具调用的 JSON 包壳带偏），比值落在 [0.6, 8]
        # 之外判坏不采（输出几乎全被截断 / 只产出工具块时会出现），按模型记住并平滑，下回合流式就用它。
        # 同一回合只校准一次：同一回合的第二条结果帧里 output_tokens 是整回合累加值，字符分子
        # 却只剩残余一段，拿它再平滑一次会把口径带偏（参考 zcode 同样按 turn 去重）。
        key = getattr(red, "_turn_model", "") or ""
        if key and not (turn and getattr(red, "_c2t_turn", None) == turn):
            chars = getattr(red, "_live_chars", 0) or 0
            if ot >= _RATE_MIN_TOK and chars >= _RATE_MIN_TOK:
                raw = chars / float(ot)
                if 0.6 <= raw <= 8.0:
                    cl = max(_C2T_MIN, min(_C2T_MAX, raw))
                    base = red._c2t_by_model.get(key, _C2T_DEF)
                    nxt = _C2T_ALPHA * cl + (1.0 - _C2T_ALPHA) * base
                    red._c2t_by_model[key] = nxt
                    red._c2t = nxt
                    red._c2t_turn = turn
    # 缓存命中率累计（只在 result 帧记——assistant 中间帧的 usage 是过程值，
    # 重复入账会虚高）。回合的累计口径在这里恰好是对的：整回合读了多少缓存、
    # 总共进了多少输入——这是 result 帧的累加值唯一正确的用法
    fin = usage_input_side(u)
    if fin > 0:
        red._cache_r += int(u.get("cache_read_input_tokens") or 0)
        red._cache_n += fin
        red._tps["hit"] = round(red._cache_r * 100.0 / red._cache_n, 1)
    # 首字延迟（最近回合）：结果帧自带 ttft_stream_ms（流式首个内容帧），缺了退回 ttft_ms；
    # 两个都没有就不动（不按 0 显示）
    _tt = data.get("ttft_stream_ms")
    if not isinstance(_tt, (int, float)) or _tt < 0:
        _tt = data.get("ttft_ms")
    if isinstance(_tt, (int, float)) and _tt >= 0:
        red._tps["ttft"] = int(_tt)
    # 估值清零
    red._live_chars = 0
    red._tps["liveToks"] = 0
    red._reset_live_rate()
    _usage_note(red, seq, before, {"ttft": red._tps["ttft"]})
    seen.add(sig)       # 账务做完才登记：中途抛异常的坏帧回队重试仍会重新结算 / 照旧抛错，不被签名吞掉


def _live_rate_of(samples, at, c2t):
    """滑动窗字符速率 ÷ chars/token → tok/s（参考 zcode 的 windowRate）：窗首样本到当前时刻的
    字符增量 ÷ 跨度；跨度不足 200ms（首个字刚出来那一拍）、或末样本停更超过 2 秒 → 0。"""
    if not samples:
        return 0
    if at - samples[-1][0] > _RATE_WIN_MS:
        return 0
    if at < samples[-1][0]:
        at = samples[-1][0]       # 时钟回拨：采样时刻不早于末样本
    span = at - samples[0][0]
    if span < _RATE_MIN_SPAN_MS:
        return 0
    delta = samples[-1][1] - samples[0][1]
    if delta <= 0:
        return 0
    return round(delta * 1000.0 / span / (c2t or _C2T_DEF), 1)


class V4Feed(object):
    """单会话投影 feed（主会话与子代理共用）。线程安全：ingest 与取帧
    并发（ingest 来自 session 线程，取帧来自 SSE 生成器），锁内推进。"""

    # **进程级** wseq 高水位。任何实例分配 wseq 都在此推进，任何新实例的
    # 起点都不低于它 +1。这样「重建后旧游标落在新空间」在定义上不可能——
    # 不需要靠调用方推算偏移（账本 seq 与 wseq 同额增长时，任何固定偏移
    # 都会在某个 k 上撞出等号边界）。
    # 按 **epoch 分桶**：全局单桶会让活跃会话把无关会话的起点推得虚高，
    # 数值失真且放大排查难度。桶键 = epoch（同会话重建时 epoch 相同，
    # 正是需要单调续号的场景）。
    _hwm = {}
    _hwm_floor = 0          # 桶淘汰时的全局兜底（被淘汰桶的最大值）
    _hwm_lock = threading.Lock()
    # 墙钟**可回拨**（NTP 校时/手动改钟），回拨量落在「重启耗时」的邻域内
    # 时，新 base 会掉到旧游标下方 → 旧游标被判可续传 → 整批消息静默丢失。
    # 修法：给序号空间加**持久化的启动序号**作高位——每次进程启动 +1，
    # 与时钟完全无关。`base = boot * STRIDE + (墙钟微秒 % STRIDE)`：
    #   * 跨重启：boot 递增 ⇒ base 至少跳 STRIDE，远超上代任何水位；
    #   * 同一启动内：低 STRIDE 位按墙钟微秒递增，仍单调；
    #   * 回拨：只影响低位（≤1e9 µs = 1000 秒），不可能跨过 boot 高位。
    _BOOT_STRIDE = 10 ** 9      # 一代内事件数 << 10 亿，绝不溢出
    # boot 上限：`boot * _BOOT_STRIDE + 低位` 必须严格 < 2^53，且必须预留
    # 整个低位域（低位取值 0..STRIDE-1）——只按一次除会有大量低位取值越界。
    _BOOT_MAX = ((2 ** 53) - 1 - _BOOT_STRIDE) // _BOOT_STRIDE
    # 最终起点上限（JS Number 安全整数内，留 100 万条余量——钳制后还要继续
    # _commit 递增，顶格钳会让紧接着的第一条事件就重新越界）。`_claim_base`
    # 末尾对 max(guess, hi, floor, boot 量) 统一兜底——guess 可能来自被
    # 污染的持久化文件。
    _BASE_MAX = (2 ** 53) - 1 - 10 ** 6
    _boot = None                # 进程内缓存的启动序号（None = 未初始化）
    _boot_lock = threading.Lock()

    def __init__(self, epoch="", wseq_base=0):
        self._lock = threading.Lock()
        # 事件驱动订阅：帧版本号 + 条件变量——ingest 落账 bump 版本并广播，
        # SSE 生成器 wait_frames 阻塞等到有新帧（或对账/keepalive 到点），
        # 空闲期零唤醒
        self._cv = threading.Condition()
        self._ver = 0
        self._wseq_base = self._claim_base(epoch, wseq_base)
        self._reset(epoch)

    @classmethod
    def _claim_base(cls, epoch="", floor_guess=0):
        """领取本实例的 wseq 起点：**严格大于**任何旧游标可能落到的位置。

        三源取最大，再 +2：
          ① `floor_guess`（调用方提示，主 feed = 账本 last_seq）
          ② 同 epoch 桶的 hwm（本进程发过的最大值）
          ③ 全局兜底 `_hwm_floor`（桶被淘汰后的残留高水位）
        `floor_guess=0` 且无历史时取 0（首个实例从 1 起编，保持既有语义）。

        为什么是 **+2** 而不是 +1：
        上一代的起点是 `上代账本水位 + 1`，它发过 m 个事件后游标 =
        `上代水位 + 1 + m`；而本代的账本水位 = `上代水位 + m`（每事件 +1）。
        于是「旧游标 == 本代账本水位 + 1」**恒成立**——+1 会稳定撞等号，
        且不随代数消散。+2 使 base = `当前水位 + 2` = 旧游标 + 1，恒安全；
        又因为每代都以**账本水位**为基准（不是在上代 base 上累加），
        偏移不会逐代膨胀。

        取等为什么危险：`_in_window` 的下界是 `_wseq_base`，游标 == 起点
        会被判可续传 → 重建后旧游标合法落进新空间 → 整段历史当增量重放
        → 前端 rowId 撞号、静默丢行（审计实测吞 10 行）。"""
        key = epoch or ""
        with cls._hwm_lock:
            hi = cls._hwm.get(key, 0)
            guess = int(floor_guess or 0)
            # hint 依赖持久化（`max(持久化值, 账本last_seq)`）不可靠：持久化
            # 一旦失效就退化为 last_seq，而 last_seq 恒比上代水位小 offset，
            # offset 每代 +2 且不回退，几代之后旧游标会越过起点、新消息
            # 静默丢失——「起点严格递增」不能寄托在会被清零的外部状态上。
            # 换用**与状态无关的单调源**：墙钟微秒。它跨进程、跨崩溃、
            # 跨 epoch 天然单调（除系统时钟回拨，见下），不依赖任何持久化
            # 文件是否可写。数值 1.79e15 < 2^53，JS Number 精确表示无虞。
            _wall = int(time.time() * 1000000)
            # 墙钟可回拨 → 用**持久化启动序号**作高位，详见类属性
            # `_BOOT_STRIDE` 处的注释。低位取墙钟微秒对 STRIDE 取模，保证
            # 同一启动内仍按墙钟递增；跨启动由 boot 递增保证跳变。
            _boot = cls._next_boot()
            _namespaced = _boot * cls._BOOT_STRIDE + (_wall % cls._BOOT_STRIDE)
            # 这里**不能**有 `return 0` 早退：旧游标的真源不止 wseq 文件——
            # 前端把游标存在 `localStorage['hg_v4snap:<sid>:main']`，与后端
            # 状态完全独立。后端全丢（进程重启 + 盘清 + meta 归零）而前端
            # 仍持游标时，三条件全 0 → base=0 → 新事件从 1 起编 → 与旧游标
            # 空间重叠（丢历史）。`base=0` 的唯一用途是「客户端本地无内容」，
            # routes 层 `base_seq > 0` 门已保证游标 0 不进 resume_probe。
            base = max(guess, hi, cls._hwm_floor, _namespaced) + 2
            # 对**最终 base** 统一做上限兜底：持久化文件可能存着被污染的
            # 大值（~1.79e18 量级），经 `_hint` 注入 guess 会让 base 越过
            # JS 安全整数、前端 Number 精度失真，且 `_save_wseq` 的
            # `v <= _wseq_written` 守卫会让该大值永远留在盘上（低位域已由
            # _BOOT_MAX 预留，正常路径不会触顶；触顶说明输入来自被污染的
            # 持久化数据）。
            if base > cls._BASE_MAX:
                log.warning("v4 wseq 起点越界 %s（来源 guess=%s hi=%s），"
                            "钳制到 JS 安全整数上限 %s",
                            base, guess, hi, cls._BASE_MAX)
                base = cls._BASE_MAX
            if base > hi:
                # LRU 语义：重插到末尾（dict 保序），淘汰时先删最久未用的
                cls._hwm.pop(key, None)
                cls._hwm[key] = base
            # 桶数无界防护：超 512 时淘汰**最久未用**的前一半，并把他们
            # 的最大值汇入全局兜底（单调不减）。
            if len(cls._hwm) > 512:
                _dead = list(cls._hwm)[:256]
                for _k in _dead:
                    _v = cls._hwm.pop(_k, 0)
                    if _v > cls._hwm_floor:
                        cls._hwm_floor = _v
            return base

    @classmethod
    def _next_boot(cls):
        """本进程的启动序号（进程内只算一次，之后缓存）。

        **持久化的**单调计数器：进程启动时读文件 +1 写回。与时钟无关，
        因此 NTP 校时/手动改钟的回拨不可能让它倒退。
        写失败时退化为「墙钟秒」（仍单调，只是不再跨重启保证），并打一次
        告警——不阻塞会话创建。
        """
        if cls._boot is not None:
            return cls._boot
        with cls._boot_lock:
            if cls._boot is not None:
                return cls._boot
            path = cls._boot_path()
            cur = 0
            try:
                with open(path, encoding="utf-8") as f:
                    cur = int((f.read() or "0").strip() or 0)
            except Exception:
                cur = 0
            # boot **必须是小序号**：从 1 起编、每次启动 +1，只承担「跨重启
            # 严格递增」、不带时间含义——混入时间戳（~1.79e9 量级）会让
            # `base = boot*1e9 + 低位` 超出 JS 安全整数两百倍，前端 Number
            # 精度丢失（低 3 位归零），游标比较/判等全部失真。
            # BOOT 文件被清/损坏时回落到「现存 wseq 文件的最大 boot 头」：
            # 否则 boot 归 1，在时钟回拨叠加时起点会掉到旧游标下方。
            nxt = max(cur, cls._boot_floor_from_wseq()) + 1
            # BOOT 文件被写入极大值时（损坏/人为），`boot*1e9` 会逼近甚至
            # 超出 JS 安全整数 2^53，钳到 `_BOOT_MAX`。
            if nxt > cls._BOOT_MAX:
                try:
                    log.warning("v4 BOOT 计数超出安全范围 %s，钳制到 %s",
                                nxt, cls._BOOT_MAX)
                except Exception:
                    pass
                nxt = cls._BOOT_MAX
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(str(nxt))
                os.replace(tmp, path)
            except Exception:
                try:
                    log.warning("v4 boot 序号落盘失败 path=%s；跨重启单调"
                                "退化为墙钟秒（回拨风险复现）", path,
                                exc_info=True)
                except Exception:
                    pass
            cls._boot = nxt
            return nxt

    @classmethod
    def _boot_floor_from_wseq(cls):
        """BOOT 文件被清/损坏时的兜底：扫现存 wseq 文件，取它们隐含的
        boot 高位（`值 // _BOOT_STRIDE`）的最大值。这样即使 BOOT 丢失，
        只要还有任一会话的 wseq 文件，新 boot 也不会低于上一代。
        扫描失败/目录不存在 → 0。"""
        try:
            d = os.path.dirname(cls._boot_path())
            best = 0
            for name in os.listdir(d):
                if not name.endswith(".wseq"):
                    continue
                try:
                    with open(os.path.join(d, name), encoding="utf-8") as f:
                        best = max(best, int((f.read() or "0").strip() or 0)
                                   // cls._BOOT_STRIDE)
                except Exception:
                    continue
            return best
        except Exception:
            return 0

    @staticmethod
    def _boot_path():
        from src import app_state as _st
        return os.path.join(_st.STATE_DIR, "v4wseq", "BOOT")

    def _bump_hwm(self, w):
        """落账后推进本 epoch 桶的高水位（LRU：提到末尾）。"""
        with self.__class__._hwm_lock:
            key = self.epoch or ""
            cls = self.__class__
            if w > cls._hwm.get(key, 0):
                cls._hwm.pop(key, None)
                cls._hwm[key] = w

    def _reset(self, epoch):
        self.epoch = epoch
        # feed 实例身份。客户端游标必须同时携带它——**身份匹配**取代
        # 「数值严格单调」：「起点永远大于旧游标」在「持久化可丢 + 时钟可
        # 回拨 + 并发可撞号」下不可达；而身份匹配不依赖任何可失效状态：
        # 换了实例就是换了空间，客户端游标一律作废走快照。
        self.incarnation = uuid.uuid4().hex[:16]
        self.snap = P.new_snapshot(epoch)
        self._ix = P.Index()     # 投影的加速索引：推进、找行、算出线窗口起点都带着它
        # 快照 toSeq 必须从注入起点起步（不能是 0）——客户端拿到的
        # toSeq 就是它下一次续传的游标，若发 0 会让旧游标「合法」落进新
        # 空间（同上文丢历史）。
        self.snap["seq"] = self._wseq_base
        self._row_id = 0
        # 逐字流式（见 stream）：这条助手消息里逐字流出中的块（块序号 → 块）
        self._stream = {}
        # 流式里的工具入参块按块序号登记（content_block_start 的 tool_use 块）：工具块在主投影上
        # 不占行（见 _STREAM_KINDS），它后续的 input_json_delta 只凭块序号在 _stream 里查不到，
        # 靠这份登记才认得出是工具入参、把字符计进速率滑窗
        self._stream_tools = {}
        self._log = []                 # [(wseq, [delta,...]), ...]
        self._seqs = []                # 与 _log 平行的 **wseq** 列表（bisect 游标用）
        # 投递序号（wire seq）与真实事件 seq 分离：
        #   * 真实 seq（信封里的 store seq）只用于**判重**：同一事件重复摄入
        #     （补放/live 双喂/重连重放）必须幂等丢弃；
        #   * wseq 是**投递序号**，单调递增、只增不减，客户端游标/快照 toSeq
        #     一律用它。迟到事件拿到一个**新的末尾 wseq**，天然落在任何游标
        #     之后 → frames_after 一定能投递。
        # 若让 snap["seq"] 同时兼任两者，迟到时只能靠「哨兵 +1」让快照前进
        # ——而 store 的 seq 是连续的，哨兵后的水位恰好等于下一笔真实 seq，
        # 该真实事件必然再被判「迟到」，此后每个事件都退化为整窗快照。分离
        # 后该循环不可能发生。
        # 跨实例单调：wseq **绝不能**每次从 1 重编号。feed 会被重建（TTL
        # 换空 feed、临时 feed 转正式、进程重启后 lifecycle restore 沿用
        # 同一 epoch），而客户端持久化的游标是旧实例的 wseq。若新实例从 1
        # 起编，旧游标 3 在新空间里 map 到「第 3 个事件」→ resume_probe
        # 返回 ok → 只发增量 → **旧游标之前的行永久缺失且永不回退快照**。
        # 解法：起点由调用方注入（主 feed 用账本水位 + 余量，子 feed 用毫秒
        # 时间戳），保证新实例的 wseq 严格大于任何旧实例发过的值。
        self._wseq = self._wseq_base    # 最后分配的投递序号（= snap["seq"]）
        self._seq_set = set()          # 已摄入的**真实** seq（判重）
        self._seq_fifo = []            # 真实 seq 的到达序（有界回收用）
        self._resnap_ver = 0           # 保留但恒为 0（分离后无需重对齐）——
                                        # test_v4feed 两处以它为不变量探针
        self._late_lo = 0              # 保留字段（恒 0）
        self._late_snap = 0
        # 空 log 时下界必须是**起点**而非 0——否则旧实例的游标（3）满足
        # `3 >= 0` 被判可续传，而新实例从 500 起编 → 3..499 的事件永远取
        # 不到。起点即「本实例已知的最早可投递位置」，语义与 _trim 后的
        # log[0][0] 一致。
        self._floor_seq = self._wseq_base   # log 内最老条目的 **wseq**
        # 帧文本缓存（多订阅者同 (fromSeq,toSeq) 只 json.dumps 一次——同帧
        # 广播；racy 单槽，最坏重复序列化，无害）。_trim 越窗丢弃时失效
        self._frm_cache = None         # ((frm, to), sse_text)
        self._snap_txt = None          # (seq, sse_text)
        # SSE 订阅者计数 + 最后落账时刻——v4hub.v4_reap_idle 的回收判据
        # （用户定调「可无条件点开 ≠ 永久驻留」）。计数在 /v4/stream 生成器
        # 首尾增减（含循环内换 feed 的配对迁移）；last_ingest_at 由 _commit
        # 推进（活跃 feed 永不满足闲置判据，运行中代理零误收）
        self._subs_n = 0
        self._subs_zero_at = 0.0     # 订阅计数最近一次归零的时刻；0 = 没有归零过
        self.last_ingest_at = time.time()
        self._pending_tools = {}       # tool_use id -> rowId（终态配对）
        # 冻结区（主投影，见 v4freeze）：掉出热区窗口的行在盘上，内存里只留最近 _TURN_WINDOW 回合。
        # _hot_first 是热区第一行的行号（0 = 没有冻结区、行全在内存里）；它前面的行是没到终态的游离行
        self._frozen = None
        self._hot_first = 0
        self.frozen_broken = False     # 冻结区读出来与索引对不上：这份投影要整个重建
        self._edit_inp = {}            # 改动类工具行 → 没截断的原始输入（结果到达时拿它定位起始行，用完即删）
        self._edit_rows = {}           # 文件 → [(行号, 各处编辑的新文本)]：回合窗口里还在的编辑，文件再被改时跟着重新定位
        self._dln_follow = []          # 重新定位时行号变了的行：调用方紧接着把它们发出去
        self._pending_agents = {}      # Task tool_use id -> (sub行, tool行)
        self._exit_marker_row = None   # 最近 exit marker 行（interrupted 合并锚）
        self._steer_rows = {}          # 插话号 → 等待中的插话行 rowId（被吸收 / 作废时按号翻状态）
        self._turn_rows = {}           # turnId -> turn_header rowId
        self._turn_changed = {}        # turnId -> {"keys": set, "list": [路径]}：本回合写成功的文件
        # TPS 账（上下文圆环悬浮展示）。口径：last=本回合 output_tokens/[纯生成窗口]（只算产出——
        # total 含输入会虚高到无意义；纯生成窗口=流式块区间累加，工具等待不计入，无流式时间才
        # 退回 result 的 duration_ms）；avg=全会话加权均速（Σ输出 ÷ Σ生成窗口）；
        # 子代理 token 不进主窗 TPS（独立进程独立上下文，并行路数不固定，
        # 合并=系统总吞吐而非会话速度），只累计展示
        self._tps = {"last": 0, "avg": 0, "toks": 0, "all": 0, "sub": 0,
                     "ctxLive": 0, "liveToks": 0, "hit": 0, "ttft": 0,
                     "live": 0, "liveAt": 0}
        self._turn_gen_ms = 0        # 本回合生成中：各 thinking/text 块的流式区间之和（毫秒）
        self._result_sigs = set()    # 本回合已结算的结果帧签名（同一帧重复不重算）
        self._all_gen_ms = 0         # 会话累计已评分生成窗口（avg 的分母）
        self._rated_out = 0          # 会话累计已评分输出（avg 的分子）
        self._live_chars = 0         # 本回合实时字符账（估 liveToks）
        self._c2t_by_model = {}      # 模型名 → chars/token（各模型字宽不同，分开记）
        self._c2t = _C2T_DEF         # 当前换算比（本会话最近一次校准后的值，未校准用默认）
        self._turn_model = ""        # 本回合的模型名（校准按它分桶）
        self._reset_live_rate()      # 实时速率滑窗与 tps.live / liveAt 归零
        # 缓存命中账（容量卡「缓存命中率」行）——result 帧三输入分量
        # 的会话累计：cache_read / 全部输入。累计口径=「本会话平均」，摊平
        # 首回合必 miss 的单回合抖动
        self._cache_r = 0
        self._cache_n = 0
        # 用量增量按账本序号记着：冻结时把序号在冻结点之后的那些从账里减掉，索引里带的才是冻结点之前
        # 那一段的账（见 _carry_out）
        self._usage_log = []
        # 子 feed uuid 去重：watcher 增量与全量重建并发喂同一文件时同一行会
        # 双画；CLI jsonl 行 uuid 是稳定键（主 feed 无此问题：信封 seq 天然幂等）
        self._seen_uuid = set()
        # reset 后让所有等待者重新对账（feed 重建=内容全变）
        with self._cv:
            self._ver += 1
            self._cv.notify_all()

    # ------------------------------------------------------------------
    # 实时速率（流式期估算，参考 zcode 的 windowRate + chars/token 校准）
    # ------------------------------------------------------------------
    def _reset_live_rate(self):
        """实时速率账归零：滑窗样本、节流时刻、已推值，以及 tps.live / liveAt。
        调用方持锁（__init__ 里无锁、单线程）。"""
        self._rate_samples = []      # [(毫秒, 累计字符)]：只留最近 2 秒
        self._rate_at = 0            # 上次推实时速率的时刻（节流）
        self._rate_out = 0           # 上一次推给前端的 live 值（去重）
        self._tps["live"] = 0
        self._tps["liveAt"] = 0

    def _rate_add(self, ts, n):
        """流式来了 n 个字符：往滑窗加一样本，只留最近 2 秒的样本（窗口之前的丢掉）。
        窗口内只剩一个样本时评不出速率（首个字刚出来），自然回 0——前端那一行就不出。
        时钟回拨（ts 比上一样本早）：滑窗整段作废、以这一帧重起基线，节流时刻也归零——
        不然样本钉在同一时刻永远评不出速率，节流差值为负又永远放行不了。"""
        if self._rate_samples and ts < self._rate_samples[-1][0]:
            self._rate_samples = []
            self._rate_at = 0
            self._rate_out = 0
        prev = self._rate_samples[-1][1] if self._rate_samples else 0
        self._rate_samples.append((ts, prev + n))
        cut = ts - _RATE_WIN_MS
        while self._rate_samples and self._rate_samples[0][0] < cut:
            self._rate_samples.pop(0)

    def _set_turn_model(self, model):
        """本回合模型名：chars/token 按模型分桶，换模型立刻换回该模型的校准值（没校准过用默认）。"""
        if not model or model == self._turn_model:
            return
        self._turn_model = model
        self._c2t = self._c2t_by_model.get(model, _C2T_DEF)

    def _push_live_rate(self, ts):
        """按滑窗算此刻的 tok/s，过得了节流才推一帧 tps。返回 delta 或 None。
        节流：正值之间（含值没变、只是还在流）至少隔 400ms 一帧——同值也要推，`liveAt`
        不刷新的话前端 2 秒时效一到就把恒速的流的「实时」那一行收掉。降到 0 与 0 升正不拘。
        时钟回拨（ts 早于上次推帧）当 0 算：这一拍立刻推、重起节流基线，不被负差值卡住。"""
        rate = _live_rate_of(self._rate_samples, ts, self._c2t)
        # 已经降到 0 且前端也是 0：别重复推。正值即使值没变也推（只是刷新 liveAt），受节流管
        if rate == 0 and self._tps["live"] == 0 and self._rate_out == 0:
            return None
        if rate > 0 and self._rate_out > 0 and ts - self._rate_at < _RATE_PUSH_MS:
            return None
        self._rate_at = ts
        self._rate_out = rate
        self._tps["live"] = rate
        self._tps["liveAt"] = ts if rate > 0 else 0
        return P.d_state({"tps": dict(self._tps)})

    # ------------------------------------------------------------------
    # 行构造（reducer 内部）
    # ------------------------------------------------------------------
    def _row(self, turn, kind, at, at_seq, **fields):
        self._row_id += 1
        row = P.mk_row(self._row_id, turn or "", kind, at, at_seq, **fields)
        return P.d_row_appended(row), self._row_id

    def _upsert(self, row_id, **fields):
        """按 rowId 换整行（保留行原有字段——从当前快照行取）。"""
        i = P.row_at(self.snap, row_id, self._ix)
        if i < 0:
            return None, None
        nr = dict(self.snap["rows"][i])
        nr.update(fields)
        return P.d_row_upserted(nr), nr

    # ------------------------------------------------------------------
    # ingest：信封事件 → deltas（主会话 reducer）
    # ------------------------------------------------------------------
    def ingest(self, env):
        t = env.get("type")
        # 字段合并视图：V3 事件的业务字段有两种布局——user_echo/renew/queue
        # 族在**信封顶层**（session.py emit {"kind":"user_echo",
        # "text":...}），cli_stream 族在 data 里。只查 data 会全部取空
        # （用户消息行 text 全空=气泡空白根因）。合并：顶层非信封字段打底，
        # data 覆盖（cli_stream 的 data 无顶层重名，安全）
        data = env.get("data") if isinstance(env.get("data"), dict) else {}
        _top = {k: v for k, v in env.items()
                if k not in ("type", "kind", "seq", "ts", "epoch",
                             "sid", "turn", "data")}
        if _top:
            _m = dict(_top)
            _m.update(data)
            data = _m
        seq = env.get("seq") or 0
        turn = env.get("turn") or ""
        ts = env.get("ts") or 0
        h = self._HANDLERS.get(t)
        if h is None:
            return
        with self._lock:
            # 判重必须在应用**之前**：重复摄入若先 apply 再丢弃，投影会
            # 二次应用（同一 env 喂两次 rows 两份 HELLO）。但**登记**必须
            # 在成功之后——`_commit` 里登记，异常时调用方回队重试仍能放行。
            if self._seen_seq(seq):
                return
            ds = h(self, t, data, turn, ts, seq)
            if not ds:
                return
            P.apply_deltas(self.snap, ds, self._ix)
            for d in ds:
                if d.get("op") == "row.removed":
                    self._rows_removed(d["fromRowId"])
            self._commit(seq, ds)          # F4：水位由 _commit 只增维护

    def _on_user_echo(self, t, data, turn, ts, seq):
        """用户手打的消息：用户气泡行（先补回合头）。"""
        ds = []
        self._exit_marker_row = None   # 开口就是新的一轮：合并锚失效（进行中续话这类不开新头的开口也从这里清）
        hd, _hr = self._ensure_header(turn, ts, seq)
        if hd:
            ds.append(hd)     # 组头先于用户气泡（顺序即渲染序）
        d, _ = self._row(turn, "user_input", ts, seq,
                         text=data.get("text") or "",
                         files=data.get("files") or [],
                         images=data.get("images") or 0,
                         cmd=data.get("cmd") or "")
        ds.append(d)
        return ds

    def _on_cli_stream(self, t, data, turn, ts, seq):
        """CLI 的一帧。"""
        return self._reduce_cli(data, turn, ts, seq)

    def _on_turn_started(self, t, data, turn, ts, seq):
        """回合起跑：建回合头（带来源）、置忙、清上一回合的估值账。"""
        ds = []
        if turn and turn not in self._turn_rows:
            # 开了新的回合：上一回合留下的退出痕迹行不再当合并锚（锚见 _on_marker）。它只管「退出之后
            # 紧跟的中断」这一种同回合的连发；被叫醒的回合没有人开口、不经 user_echo，不清的话它被中断时
            # 会把上一回合的退出痕迹行就地改成中断
            self._exit_marker_row = None
            origin = data.get("origin")
            d, rid = self._row(turn, "turn_header", ts, seq,
                               state="running",
                               origin=origin if origin in TURN_ORIGINS
                               else "userInput",
                               model=data.get("model") or "",
                               startedAt=ts)
            ds.append(d)
            self._turn_rows[turn] = rid
        self._live_chars = 0       # 新回合实时字符账归零
        self._turn_gen_ms = 0      # 新回合的纯生成窗口从零起算
        self._result_sigs.clear()      # 新回合：已结算的结果帧签名清零
        self._turn_model = ""      # 新回合的模型未知（真帧 turn_started 不带 model）：回到默认换算比，
        self._c2t = _C2T_DEF       # 等 message_start / assistant 帧带模型名再切到该模型的桶
        self._set_turn_model(data.get("model") or "")
        self._reset_live_rate()
        # 只清字符账不清估值：上回合被中断/报错（没有 result 帧）时
        # liveToks 留着旧值，新回合若输出不足 32 档不刷新，整回合
        # 旁注都显示上回合的「生成中 +X」。
        self._tps["liveToks"] = 0
        # 清零必须随 state 帧下发——只改内存，前端与快照都拿不到。
        ds.append(P.d_state({"busy": True, "curTurn": turn,
                             "tps": dict(self._tps)}))
        return ds

    def _on_turn_complete(self, t, data, turn, ts, seq):
        """回合正常收口：回合头翻 success、记权威工时、置闲。"""
        ds = self.seal_streaming()
        rid = self._turn_rows.get(turn)
        if rid is None and turn:
            hd, rid = self._ensure_header(turn, ts, seq)
            if hd:
                ds.append(hd)
        if rid:
            _flds = {"state": "success", "endedAt": ts}
            _ms = data.get("duration_ms")
            if _ms is not None:   # 生产 turn_complete 无 duration——
                _flds["activeMs"] = _ms   # 不带时长则保真 result 帧刚写的值
            d, _ = self._upsert(rid, **_flds)
            if d:
                ds.append(d)
        # 正常顺序 result 帧已先结算清零；没有 result 直接 complete 的路径（或 result 之后
        # 迟到的流式帧）不许拿旧滑窗继续算速率。清零要随 state 帧下发
        self._reset_live_rate()
        ds.append(P.d_state({"tps": dict(self._tps)}))
        ds.append(P.d_state({"busy": False}))
        return ds

    def _on_turn_error(self, t, data, turn, ts, seq):
        """回合报错收口。带 stopped 的是用户叫停：回合头记「已停止」，不记出错。"""
        ds = self.seal_streaming()
        # 报错的回合没有 result 帧，估值账必须在这里清，否则下一
        # 回合旁注串上一回合的「生成中 +X」。
        self._live_chars = 0
        self._turn_gen_ms = 0
        self._result_sigs.clear()
        self._reset_live_rate()
        self._tps["liveToks"] = 0
        rid = self._turn_rows.get(turn)
        if rid:
            stopped = bool(data.get("stopped"))
            d, _ = self._upsert(rid,
                                state="cancelled" if stopped else "error",
                                endedAt=ts,
                                err="" if stopped else (data.get("brief") or ""))
            if d:
                ds.append(d)
        # 清零必须随 state 帧下发（见 turn_started 同条注释）
        ds.append(P.d_state({"busy": False, "tps": dict(self._tps)}))
        return ds

    def _on_subagent_started(self, t, data, turn, ts, seq):
        """子代理起跑镜像 → subagent 行。"""
        ds = []
        # 镜像不复活终态链（用户实锤「出错的子代理刷新后复活成
        # 运行中」）：迟到的起跑镜像（重连重放、事件乱序）若携带的 tid
        # 已有终态 SUB 行（error/success/cancelled），即陈旧重发，整条丢弃。
        # 判 tid 不判 childTopic：续派 resume（合法复活）带**新包装 tid**，
        # 不命中终态行——放行
        _tid0 = data.get("tid") or ""
        if _tid0 and any(r.get("kind") == "subagent"
                         and r.get("tid") == _tid0
                         and r.get("status") not in (None, "", "running")
                         for r in self.snap["rows"]):
            return None
        hd, _hr = self._ensure_header(turn, ts, seq)
        if hd:
            ds.append(hd)
        agent = data.get("task_id") or data.get("aid") or ""
        _tid = data.get("tid") or ""
        _inp = data.get("input") or {}
        _desc = (data.get("desc") or _inp.get("description") or "")
        _prev = self._pending_agents.get(_tid) if _tid else None
        if _prev:
            # readmodel 2s Sync 重发同 tid 镜像（aid 后到）：只
            # upsert subagent 行（summary/childTopic 补绑），**不建
            # tool_call 行**——转写里的 Task tool_use 才是权威卡，
            # 镜像建行=同子代理双卡且镜像行永无终态
            srid = _prev[0]
            _f = {"summary": _desc}
            if agent:
                _f["childTopic"] = "sub:" + agent
            d, _ = self._upsert(srid, **_f)
            if d:
                ds.append(d)
        else:
            d, rid = self._row(turn, "subagent", ts, seq,
                               tid=_tid,
                               agentType=data.get("agent_type") or data.get("type") or "Agent",
                               status="running",
                               summary=_desc,
                               childTopic="sub:" + agent if agent else "")
            ds.append(d)
            # 不镜像建 tool_call 行：权威卡=转写 Task tool_use
            # （cli_stream 归约建行），镜像行是「永无终态的第二张
            # 卡」。档案回写由前端 bridge 终态帧 childTopic 直取
            if _tid:
                self._pending_agents[_tid] = (rid, None)
        return ds

    def _on_subagent_result(self, t, data, turn, ts, seq):
        """子代理收尾镜像：subagent 行与权威工具行翻终态。"""
        ds = []
        # 子代理 token 累计进 A 区（task_notification 的
        # total_tokens 真源；不含主窗 TPS——见 _reset 口径注释）
        _stoks = int(data.get("tokens") or 0)
        if _stoks > 0:
            before = (self._tps["all"], self._rated_out, self._all_gen_ms, self._cache_r,
                      self._cache_n, self._tps["sub"])
            self._tps["sub"] += _stoks
            _usage_note(self, seq, before, {"ttft": self._tps["ttft"]})
            ds.append(P.d_state({"tps": dict(self._tps)}))
        tid = data.get("tid") or ""
        pair = self._pending_agents.pop(tid, None)
        ok = bool(data.get("ok"))
        # 停止 ≠ 失败（用户实锤「已停止的子代理胶囊还显示运行中」）。
        # stopped 用 v4proto 词表里的 "cancelled" 表达「被主动停」
        # ——伪装成 success 会被摘要/统计消费方误读成「有交付结论」。
        _stopped = bool(data.get("stopped"))
        _st = ("cancelled" if _stopped
               else ("success" if ok else "failed"))
        _brief = (data.get("brief") or "").strip()
        # 空 tid 的停止通知只按 aid 翻 SUB 行，
        # 权威 Task tool 行（tid 非空）却永停 running——刷新后重建
        # 仍是假运行。反过来，空 tid 也不能直接拿去
        # 查 tool_call 行（会误中 tid 为空的行）。这里用 **aid 反查
        # 该子代理对应的 tool 行**：SUB 行的 childTopic==sub:<aid>，
        # 同 aid 的 tool 行就是它的派发卡。
        _tool_tid = tid
        if not _tool_tid:
            _aid_t = str(data.get("task_id") or data.get("aid") or "")
            if _aid_t:
                for _r in self.snap["rows"]:
                    if (_r.get("kind") == "subagent"
                            and str(_r.get("childTopic") or "")
                            .replace("sub:", "") == _aid_t
                            and _r.get("tid")):
                        _tool_tid = _r.get("tid")
                        break
        if pair is None:
            # 空 tid 时上面 pop("") 落空，而该子代理的旧派发键
            # （_tool_tid）仍留在 _pending_agents——残留会跨会话
            # 累积，按反查到的 tid 补一次清理。
            if _tool_tid:
                self._pending_agents.pop(_tool_tid, None)
            # 兜底：停止通知可能不带 tool-use-id（session 侧已尽量
            # 反查 tid，但冷启动窗口内反查可能落空）——按
            # **agentId（task_id/aid）** 找本 feed 里 running 的
            # SUB 行，它就是同一个子代理。找不到就放弃（无行可翻）。
            # **不能 return**：reducer 的 return 语义是「本条变更
            # 生成完毕」而非「跳过剩余分支」——下面 tool 行回填与
            # 其它副作用仍需执行。用 _rid_x 是否命中决定是否 upsert。
            _aid_x = str(data.get("task_id") or data.get("aid") or "")
            _rid_x = None
            if _aid_x:
                for _r in self.snap["rows"]:
                    if (_r.get("kind") != "subagent" or _r.get("status")
                            not in (None, "", "running")):
                        continue
                    if (str(_r.get("childTopic") or "")
                            .replace("sub:", "") == _aid_x):
                        _rid_x = _r.get("rowId")
                        break
            if _rid_x is not None:
                # brief 空时**不能**覆盖 summary——停止通知通常不带
                # 摘要，写成空串会把行卡标题抹掉（实测派发后变空）。
                _f = {"status": _st, "endedAt": ts}
                if _stopped:
                    _f["stopped"] = True    # 前端据此画「已停止」
                if _brief:
                    _f["summary"] = _brief
                d, _ = self._upsert(_rid_x, **_f)
                if d:
                    ds.append(d)
        if pair:
            srid = pair[0]
            _f2 = {"status": _st, "endedAt": ts}
            if _stopped:
                _f2["stopped"] = True
            if _brief:
                _f2["summary"] = _brief
            d, _ = self._upsert(srid, **_f2)
            if d:
                ds.append(d)
        # 真结论回填权威 tool 行。CLI 的 task_notification.summary
        # 本身就是投递元数据（"This agent's report was delivered…"），
        # 元数据 brief 不回填（还会误覆盖后台 Bash 行的真实输出——
        # bg bash 完成也走 notification 镜像）。停止通知通常不带
        # summary，门控 `_brief` 非空会让 Task 工具行永停 running、
        # 切回重建后主窗 SUB 行又变绿「完成」——停止必须翻（用固定
        # 文案）；正常完成仍按 brief 门控防元数据误覆盖。
        _flip_tool = (_stopped and _tool_tid) or (
            _brief and _tool_tid and not hb_is_meta(_brief))
        if _flip_tool:
            _trid = next((r["rowId"] for r in self.snap["rows"]
                          if r.get("kind") == "tool_call"
                          and r.get("tid") == _tool_tid), None)
            if _trid:
                # 真终态带 status/endedAt——ack 被抑制后 tool 行从
                # 派发起保持 running，此处是它的终态翻转点（回放/
                # 重建按 status 定形态，缺 status=假运行）；被停的
                # 行标 cancelled（不是 failed=出错，也不是
                # success=有交付）
                d3, _ = self._upsert(
                    _trid,
                    status=("cancelled" if _stopped
                            else ("success" if ok else "failed")),
                    output=("⏹ 已停止" if _stopped
                            else _brief[:2000]),
                    endedAt=ts)
                if d3:
                    ds.append(d3)
        return ds

    def _on_interrupted(self, t, data, turn, ts, seq):
        """中断：与 exit 合并成一行，未定稿的回合头翻 cancelled。"""
        ds = self.seal_streaming()
        # 中断与 exit 连发（杀进程中断=exit 先到 interrupted 后到）合并
        # 为一行：双行会在回放侧触发 turn_interrupted 编排两次建组
        #（store.js grpEnsure）——第二条凭空建空组定稿=「已工作 0 秒」
        # 孤儿组（用户实测）。V3 转写侧本就只补一条中断痕迹行
        text = data.get("text") or data.get("msg") or ""
        rid_ex = self._exit_marker_row
        if rid_ex:
            d, _ = self._upsert(rid_ex, mkind="interrupted", text=text)
        else:
            d, _ = self._row("", "marker", ts, seq,
                             mkind="interrupted", text=text)
        if d:
            ds.append(d)
        # 组头只在本回合尚未定稿时才翻 cancelled——
        # 已完成（success/error）的组不得被后到的中断信号改写。
        rid = self._turn_rows.get(self.snap["state"].get("curTurn"))
        if rid:
            cur = next((r for r in self.snap["rows"]
                        if r["rowId"] == rid), None)
            if cur is None or cur.get("state") not in ("success", "error"):
                d2, _ = self._upsert(rid, state="cancelled", endedAt=ts)
                if d2:
                    ds.append(d2)
        ds.append(P.d_state({"busy": False}))
        # 中断的回合没有 result 帧，估值账在这里清，
        # 否则下一回合旁注显示上一回合的「生成中 +X」。
        self._live_chars = 0
        self._turn_gen_ms = 0
        self._result_sigs.clear()
        self._reset_live_rate()
        self._tps["liveToks"] = 0
        # 清零必须随 state 帧下发（见 turn_started 同条注释）
        ds.append(P.d_state({"tps": dict(self._tps)}))
        return ds

    def _on_sysnote(self, t, data, turn, ts, seq):
        """系统提示 → marker 行。"""
        ds = []
        # 系统提示不占位（用户拍板）：skind 标出有摘要信息量的那一种。任务通知（后台任务完成、CLI 注入的
        # <task-notification> user 行）由前端挂到它叫醒的那个回合的标题上——实时（session 读线程
        # _note_task_notification）与重建（v4rebuild 合成）都发这一条。其余纯注入提示行前端不画
        text = str(data.get("text") or data.get("msg") or "")
        _sk = "task-notification" if ("<task-notification" in text or "任务通知" in text) else ""
        d, _ = self._row("", "marker", ts, seq, mkind=t, text=text,
                         skind=_sk)
        ds.append(d)
        return ds

    def _on_raw(self, t, data, turn, ts, seq):
        """raw 提示行 → marker 行。"""
        ds = []
        # raw 提示行（/rewind 换代 ⏪ 行、CLI stderr 良性提示）必须
        # 透传：marker(mkind='raw') 走 rowToLine L.role='raw' →
        # renderHistLine → renderRaw 渲染，无分支即静默丢弃
        text = data.get("text") or ""
        if text:
            d, _ = self._row("", "marker", ts, seq, mkind="raw",
                             text=text)
            ds.append(d)
        return ds

    def _on_marker(self, t, data, turn, ts, seq):
        """renew / audit / exit / 模型切换 → marker 行。"""
        ds = []
        text = data.get("text") or data.get("msg") or ""
        # 旧日志里的保活卡（[保活]/[限流] 催促）回放时不进投影——那套卡已经不发，用户定调
        # 「这个不显示」；现在只剩历史日志里还有这种行
        if t == "audit" and text.startswith(("[保活", "[限流")):
            return None
        d, rid = self._row("", "marker", ts, seq, mkind=t, text=text)
        ds.append(d)
        # 记录最近 exit marker 行（interrupted 合并锚；新 exit 覆盖）
        if t == "exit":
            self._exit_marker_row = rid
        return ds

    def _on_ask(self, t, data, turn, ts, seq):
        """交互提问进 A 区（面板，不是消息行）。"""
        ds = []
        # 交互提问进会话状态区（面板，不是消息行）：前端由 v4paint 的 paintSessionState 交给 askRender 画，
        # 新旧两套画法共用；同一个请求重复到达只留一份（askRender 按请求号查重）
        ds.append(P.d_state({"ask": {
            "req_id": data.get("req_id") or "",
            "title": data.get("title") or "",
            "questions": data.get("questions") or [],
        }}))
        return ds

    def _on_ask_done(self, t, data, turn, ts, seq):
        """提问已作答。"""
        ds = []
        ds.append(P.d_state({
            "ask": None,
            "ask_done": {"req_id": data.get("req_id") or "",
                         "answer": data.get("answer")},
        }))
        return ds

    def _on_queue_event(self, t, data, turn, ts, seq):
        """排队输入的变化：仅当事件携带全量 queue 时更新 A 区。"""
        ds = []
        # queue 真源在 durable 排队账本；仅当事件携带全量 queue 时才
        # 更新 A 区（否则等路由订阅时冷填）
        if isinstance(data.get("queue"), list):
            ds.append(P.d_state({"queue": data["queue"]}))
        return ds

    def _on_steer(self, t, data, turn, ts, seq):
        """回合中的插话：进当前回合的组，状态原地翻。先出「等待中」一行；被当前回合吸收或作废时
        按插话号找到那一行整行换掉——条目留在它发出的位置上，不挪到吸收点。只来了终态、对不上号
        （重放丢了前一条，或历史从会话库合成时只有「已插入」这一条）就直接出一行终态的：条目
        不能因为对不上号而整条不见。"""
        state = str(data.get("state") or "")
        if state not in ("queued", "drained", "dropped"):
            return
        sid = str(data.get("id") or "")
        fields = {"state": state, "text": data.get("text") or "", "mid": data.get("mid") or ""}
        ds = []
        hd, _hr = self._ensure_header(turn, ts, seq)   # 只来终态的那一条也要有组可归
        if hd:
            ds.append(hd)
        if state == "queued":
            d, rid = self._row(turn, "steer_input", ts, seq, steerId=sid, **fields)
            ds.append(d)
            if sid:
                self._steer_rows[sid] = rid
            return ds
        rid = self._steer_rows.pop(sid, None) if sid else None
        if rid is None:
            d, _r = self._row(turn, "steer_input", ts, seq, steerId=sid, **fields)
            ds.append(d)
            return ds
        d, _nr = self._upsert(rid, **fields)
        if d:
            ds.append(d)
        return ds

    # 事件分派表：每类事件一个方法（对位 ZCode ProductProjection 的事件分派）。
    # 方法返回本条事件的 delta 列表；空列表 / None = 本条不产生变更、整条丢弃。
    # 新增一类事件只在这里登记一个方法，不在 ingest 里加分支。查不到处理方法的
    # 类型直接丢弃——machine_turn（机器续接并回上一回合的标记）就是这样：并回
    # 机制随「被叫醒的回合独立成段」退役，存量日志里还有它，丢掉即无效果。存量
    # 日志里的协作回传（peer）与团队卡（team_direct / team_reply）同理：没有处理
    # 方法就不落行，旧会话重放时这两样不再出现。
    _HANDLERS = {
        "user_echo": _on_user_echo,
        "cli_stream": _on_cli_stream,
        "turn_started": _on_turn_started,
        "turn_complete": _on_turn_complete,
        "turn_error": _on_turn_error,
        "subagent_started": _on_subagent_started,
        "subagent_result": _on_subagent_result,
        "interrupted": _on_interrupted,
        "sysnote": _on_sysnote,
        "raw": _on_raw,
        "renew": _on_marker,
        "audit": _on_marker,
        "exit": _on_marker,
        "model_switched": _on_marker,
        "ask": _on_ask,
        "ask_done": _on_ask_done,
        "input_admitted": _on_queue_event,
        "input_promoted": _on_queue_event,
        "input_discarded": _on_queue_event,
        "steer": _on_steer,
    }

    @staticmethod
    def _is_sub_mirror(o):
        """子代理镜像/注入行判据（与 live 流渲染层同口径）。

        红线：子代理正文/工具绝不允许进主投影。CLI 把子代理事件镜像到主
        会话 stdout（带 parent_tool_use_id），live 侧靠这些字段分流到子窗格；
        主 feed 若不过滤，子内容会直接流进主窗口。

        分层（不做统一加宽，防误杀主链）：
        - assistant/user/result 等业务事件：parent_tool_use_id / isSidechain
          / isMeta（CLI 对 sidechain 元行打 isMeta，live 侧同款丢弃）
        - system 生命周期事件：另加 agent_id（嵌套派发的唯一标记）
        """
        if o.get("parent_tool_use_id") or o.get("isSidechain") or o.get("isMeta"):
            return True
        return o.get("type") == "system" and bool(o.get("agent_id"))

    def _ensure_header(self, turn, ts, seq, model="", extra=None):
        """组头懒建（turn_started 缺失兜底）：任何带 turn 的行到达时补建，
        否则组头永远不出现（「工作组头不出现」红线的构造性防线）。extra 并入新建行
        （同一条事件要往头上带字段时用，如变更集首条路径）。"""
        if not turn or turn in self._turn_rows:
            return None, None
        d, rid = self._row(turn, "turn_header", ts, seq,
                           state="running", origin="userInput",
                           model=model, startedAt=ts, **(extra or {}))
        self._turn_rows[turn] = rid
        return d, rid

    def _compact_status_deltas(self, status, ts, seq, failed=False):
        """CLI 的压缩状态帧（system/status）→ 状态补丁；压缩完成时另落一条分割线。

        状态进 A 区——每个会话一份投影，天然隔离；前端据它置压缩提示与起点时刻。

        CLI 自己的压缩（自动压缩、/compact）在流里只留下这两帧状态：压缩完的摘要是一条字符串正文的
        user 消息，不落行。这里不落分割线的话，这一段历史里就没有「压缩发生过」的痕迹——切走再切回、
        刷新之后重放，都看不到（用户实测「压缩的分割，切会话就看不到」）。换代重建时日志开始之前的那段
        历史由转写合成，分割线来自转写里的压缩摘要行；从日志重放的这一段靠这里——分界落在回合起点上，
        同一段历史只走一边，不会出两条。

        failed：这一拍是没压成的收尾（失败、被打断；收尾帧上带 compact=failed，只有 ZCode 基座的
        翻译层出）。只收状态、不落分割线，另置 compactFailed 告诉前端——上下文没换，落了线就是这段
        历史里凭空多一道「已压缩」，而照会话库重放出来的同一段又没有它；前端据它不报「压缩完成」、
        不在这里接力「先压缩再切」。下一次压缩开始时这个标记作废。"""

        ds = []
        if status == "compacting" and not self.snap["state"].get("compacting"):
            self.snap["state"]["compacting"] = True
            self.snap["state"]["compactT0"] = ts or int(ts) or 0
            self.snap["state"]["compactFailed"] = False
            # 压缩开始：压缩前的上下文读数作废（下一次请求带来新读数）。
            # 与 session._track_ctx_usage 同步——后端两处读数同一口径。
            # 清零后要推一帧：快照里的 tps 是推帧时合并进去的副本，只改
            # _tps 不推，前端拿到的还是压缩前的读数
            self._tps["ctxLive"] = 0
            ds.append(P.d_state({"compacting": True,
                                 "compactT0": ts or 0,
                                 "compactFailed": False}))
            ds.append(P.d_state({"tps": dict(self._tps)}))
        elif status != "compacting" and self.snap["state"].get("compacting"):
            self.snap["state"]["compacting"] = False
            if failed:
                self.snap["state"]["compactFailed"] = True
                ds.append(P.d_state({"compacting": False, "compactFailed": True}))
                return ds
            ds.append(P.d_state({"compacting": False}))
            d, _ = self._row("", "marker", ts, seq, mkind="renew", text=COMPACT_MARK_TEXT)
            ds.append(d)
        return ds

    def _tool_name_of(self, tid):
        """tool_use id → 它那一行的工具名。结果帧处理到这里时还没配对，_pending_tools 里查得到。
        没登记过（结果对不上任何调用）或那一行已经不在快照里，回空串 = 确定不了。调用方持锁。"""
        rid = self._pending_tools.get(tid) if isinstance(tid, str) else None
        if rid is None:
            return ""
        i = P.row_at(self.snap, rid, self._ix)
        return str(self.snap["rows"][i].get("tool") or "") if i >= 0 else ""

    def _writing_result(self, content):
        """user 帧的 tool_result 块里，有没有一个成功的结果算得上「写了文件」：
        那一块不是 is_error，并且它的工具在写类白名单里，或者确定不了是哪个工具。
        确定不了的一律算——只有明知是白名单之外的才拦；拦错的代价是改过的文件
        不出卡，比多出一张卡重。一块工具结果都没有的帧无从按块判，同样算。
        调用方持锁。"""
        seen = False
        for b in content:
            if not isinstance(b, dict) or b.get("type") != "tool_result":
                continue
            seen = True
            if b.get("is_error"):
                continue
            name = self._tool_name_of(b.get("tool_use_id"))
            if not name or name in WRITE_TOOLS:
                return True
        return not seen

    def _changed_file_deltas(self, data, turn, ts, seq):
        """CLI 的 user 帧上，写文件类工具成功的结果带 tool_use_result.filePath。
        把本回合写成功的文件路径攒起来挂到回合头的 changedFiles 上——结论附件卡片据此出卡，
        正文不一定提到这个文件（用户拍板「本轮会话所有创建/修改过的文件的路径可以直接记录下来」）。
        记不记按结果块判（见 _writing_result）：失败的结果块不算，成功的那一块明知属于写类白名单
        之外的工具也不算，其余的成功就记。
        子代理镜像帧（带主回合 turn 的）写的文件也算本回合改过，但它们照旧不进主投影的行；
        信封没带 turn（收尾后迟到的后台帧）就挂到当前回合 / 最近一个回合头上。重复路径不重复记。"""
        tr = data.get("tool_use_result")
        if not isinstance(tr, dict):
            return []
        fp = tr.get("filePath")
        if not isinstance(fp, str) or not fp.strip():
            return []
        m = data.get("message")
        if not self._writing_result((m.get("content") if isinstance(m, dict) else None) or []):
            return []
        if not turn:
            # 优先用最后建出来的回合头（懒建头也算），而不是可能停在旧回合的 curTurn
            turn = next(reversed(self._turn_rows), "") or self.snap["state"].get("curTurn") or ""
            if not turn:
                return []
        norm = fp.strip().replace("\\", "/")
        seen = self._turn_changed.setdefault(turn, {"keys": set(), "list": []})
        key = norm.lower()
        if key in seen["keys"]:
            return []
        want = seen["list"] + [norm]
        ds = []
        rid = self._turn_rows.get(turn)
        if rid is None:
            # 回合头懒建：路径直接并进新建行（头还没进 snap，紧接着 upsert 找不到它）
            hd, rid = self._ensure_header(turn, ts, seq, extra={"changedFiles": list(want)})
            if hd:
                seen["keys"].add(key)
                seen["list"].append(norm)
                ds.append(hd)
            return ds
        d, _ = self._upsert(rid, changedFiles=list(want))
        if d:
            seen["keys"].add(key)
            seen["list"].append(norm)
            ds.append(d)
        return ds

    def _reduce_cli(self, data, turn, ts, seq):
        """CLI stream-json 事件 → deltas。"""
        typ = data.get("type")
        ds = self._changed_file_deltas(data, turn, ts, seq) if typ == "user" else []
        if self._is_sub_mirror(data):
            return ds                   # 子代理镜像帧不落主投影的行；它写成功的文件仍记在本回合变更集里
        if typ == "assistant":
            m = data.get("message")
            if not isinstance(m, dict):
                m = {}   # 防 str（CLI legacy 形态）——裸 .get 崩则整流断
            ds.extend(self._assistant_deltas(m, turn, ts, seq,
                                             data.get("timing")))
        elif typ == "user":
            m = data.get("message")
            if not isinstance(m, dict):
                m = {}
            for b in (m.get("content") or []):
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    rid = self._pending_tools.pop(b.get("tool_use_id"), None)
                    if rid is None:
                        continue
                    err = bool(b.get("is_error"))
                    out = _txt(b.get("content"))[:8000]
                    _i = P.row_at(self.snap, rid, self._ix)
                    _tr = self.snap["rows"][_i] if _i >= 0 else None
                    # run_in_background 的 Task/Agent 派发后 CLI 立即回一条
                    # tool_result（"agent launched successfully… for internal
                    # use…"）——那是「已派出」内部回执，不是任务结果：无条件
                    # 终结行会让 Agent 行在派发时刻就定格「完成」（假完成，
                    # 过程文本同步全停，重建/切回吃快照同样假完成）。真终态=
                    # task_notification（subagent_result 镜像，下方回填真摘要）。
                    # ACK 判据按**回执文本形态**判定（is_bg_ack，tools.js
                    # _hgIsBgLaunchAck 同款），不能依赖 run_in_background
                    # 字段：大量真实 tool_use 没有该字段（CLI 版本差异），
                    # 按字段判定漏检率过半，Agent 行在派发时刻即定格「完成」。
                    # ACK 文案是 CLI 固定串，与字段无关。
                    _ack_out = _txt(b.get("content"))[:4000]
                    _is_ack_txt = is_bg_ack(_ack_out)
                    if (_tr is not None
                            and _tr.get("tool") in ("Task", "Agent")
                            and not err
                            and ((_tr.get("input") or {}).get("run_in_background")
                                 or _is_ack_txt)):
                        continue          # 已派出回执：保持 running，等真终态
                    # SendMessage 行卡的语义=**续派链**而非该 tool 调用本身
                    # （用户要求「sendmessage 的子代理格也要同步」）：送达回执
                    # （resumedAgentId…）只是「已转交」，链在跑它就必须 running+同步。
                    # 真终态=链的 task_notification（tid=包装 SendMessage call id，
                    # subagent_result 回填分支按 tid 扫描精确命中本行）
                    if (_tr is not None
                            and _tr.get("tool") == "SendMessage"
                            and not err):
                        continue
                    # ask_user 的回答在后端人类可读化——原始 JSON
                    # {"问题":"答案"} → 「回答：问题 → 答案；…」（无 emoji
                    # 前缀，与前端幂等契约同步）。数据在后端整合（红线），
                    # 前端 live/回放全场景直接吃到成品文本
                    _tn = _tr.get("tool") if _tr else ""
                    if _tn == "mcp__harness__ask_user" and not err:
                        try:
                            _oj = json.loads(out)
                            if isinstance(_oj, dict):
                                out = "；".join(
                                    "%s → %s" % (k, v)
                                    for k, v in _oj.items()) or out
                        except Exception:
                            pass
                        out = "回答：" + out
                    d, _ = self._upsert(
                        rid, status="error" if err else "success",
                        output=out,
                        endedAt=ts, **self._edit_dln(rid, _tr))
                    if d:
                        ds.append(d)
                    # 同一个文件里在它之前的各次编辑：位置被这次改动挪了的已经换过行，增量在这里发出去
                    ds.extend(self._dln_follow)
        elif typ == "system":
            # 压缩状态事件（{"type":"system","subtype":"status",
            # "status":"compacting"|"requesting"}）进 A 区 state——per-sid
            # 投影天然隔离，前端 bridge 消费置 _HG.compacting/compactT0
            # 并驱动压缩线
            if data.get("subtype") == "status":
                ds.extend(self._compact_status_deltas(data.get("status") or "", ts, seq,
                                                      failed=data.get("compact") == "failed"))
            m = data.get("message")
            if not isinstance(m, dict):
                m = {}
            md = m.get("model") or ""
            if md:
                ds.append(P.d_state({"model": md}))
        elif typ == "result":
            # 兜底收口：turn_started/turn_complete 缺失（基座自发回合、旧版
            # CLI）时也要有组头终态——否则前端组永远停在「工作中」。
            ds.extend(self.seal_streaming())
            # _ms 在 if rid 之外取：只在分支内赋值时，rid 为假的结算路径
            # 引用它会 UnboundLocalError。
            _ms = data.get("duration_ms")
            rid = self._turn_rows.get(turn) if turn else None
            if rid:
                _flds = {"state": "error" if data.get("is_error") else "success",
                         "endedAt": ts}
                if _ms is not None:   # 不带时长则保真（CLI result 兜底刚写的值）
                    _flds["activeMs"] = _ms
                d, _ = self._upsert(rid, **_flds)
                if d:
                    ds.append(d)
            _settle_result_usage(self, data, _ms, turn, seq)
            ds.append(P.d_state({"tps": dict(self._tps)}))
        return ds

    def _assistant_deltas(self, m, turn, ts, seq, timing=None):
        """assistant 帧：补回合头（带模型名），正文 / 思考 / 工具调用各落一行，
        顺带记这一刻的上下文读数与「生成中」估值。timing 是各个块逐字流出过的
        起止毫秒，随这条帧落在日志里（HarnessSession._emit_cli）。"""
        ds = []
        timing = timing if isinstance(timing, dict) else {}
        # 纯生成窗口：这一条消息里逐字流出过的 thinking / text 块区间（工具块不记 timing，
        # 块与块之间的工具执行也不在其内）——result 结算时当速率分母
        for _sp in timing.values():
            if isinstance(_sp, (list, tuple)) and len(_sp) == 2:
                try:
                    _a, _b = int(_sp[0]), int(_sp[1])
                except (TypeError, ValueError):
                    continue
                if _b > _a:
                    self._turn_gen_ms = getattr(self, "_turn_gen_ms", 0) + (_b - _a)
        model = m.get("model") or ""
        self._set_turn_model(model)
        hd, _hr = self._ensure_header(turn, ts, seq, model)
        if hd:
            ds.append(hd)
        # 实时上下文——assistant 事件自带这次请求的 usage（输入侧=此刻
        # 真实上下文），比 5s 轮询的 jsonl 尾扫更即时；同回合逐块累计字符给
        # 「生成中」估值（result 到达即清估值；result 自己的 usage 是整回合的
        # 累加值，不进 ctxLive，见 _settle_result_usage）
        _uu = m.get("usage") or {}
        _in = ((_uu.get("input_tokens") or 0)
               + (_uu.get("cache_read_input_tokens") or 0)
               + (_uu.get("cache_creation_input_tokens") or 0))
        if isinstance(_in, int) and _in > 0:
            self._tps["ctxLive"] = _in
            ds.append(P.d_state({"tps": dict(self._tps)}))
        text_seen = False
        for i, b in enumerate(m.get("content") or []):
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text" and (b.get("text") or "").strip():
                self._live_chars += len(b["text"])
                text_seen = True
                d, _ = self._final_text("assistant_text", turn, ts, seq,
                                        b["text"], timing.get(str(i)), model=model)
                ds.append(d)
            elif bt == "thinking" and (b.get("thinking") or "").strip():
                self._live_chars += len(b["thinking"])
                text_seen = True
                d, _ = self._final_text("reasoning", turn, ts, seq,
                                        b["thinking"], timing.get(str(i)))
                ds.append(d)
            elif bt == "tool_use":
                ds.extend(self._tool_call_deltas(b, turn, ts, seq))
        # 这一帧带了思考 / 正文块才清点块表。一步「正文 + 工具调用」的定稿会翻成正文帧与只含工具的
        # 工具帧两帧，两帧谁先到不定（用户实锤「流式过程中总出现重复」：工具帧先到的那一步正文画了两份）——
        # 只含工具的帧不碰块表：表里的流式块还在等它的正文帧认领，这时清点会把没认领的当成定稿里没有的
        # 封口清掉，正文帧随后到了认领不到、另起一行
        if text_seen:
            ds.extend(self._stream_retire())
        # 流式估値入 A 区（4 字符≈1 token，中英混合口径）——
        # 在内容循环**之后**发射（含本块字符，不滞后一拍）；32 token
        # 一档防抖（行级事件天然限频，无需定时器）
        _est = self._live_chars // 4
        if _est >= 32 and _est != self._tps.get("liveToks"):
            self._tps["liveToks"] = _est
            ds.append(P.d_state({"tps": dict(self._tps)}))
        return ds

    def _final_text(self, kind, turn, ts, seq, text, span, **fields):
        """助手消息定稿：一个思考 / 正文块落成一行。这一块逐字流出过的话，实时
        路径上它已经占了一行（stream 建的）——换成定稿全文，不另起一行；重建
        路径重放时没有那一行，按同样的字段新建。span 是它逐字流出的起止毫秒，
        只有实时看得到：行上的时刻、思考时长都取自它，刷新后秒数才不丢。"""
        if span:
            at, at_seq, dur = int(span[0]), 0, max(0, int(span[1]) - int(span[0]))
        else:
            at, at_seq, dur = ts, seq, 0
        rid = self._stream_take(kind)
        if rid is not None:
            return self._upsert(rid, text=text, at=at, atSeq=at_seq, durMs=dur,
                                streaming=False, **fields)
        return self._row(turn, kind, at, at_seq, text=text, durMs=dur,
                         streaming=False, **fields)

    def _stream_take(self, kind):
        """认领下一个逐字流出时建了行的块（按块序）。调用方持锁。"""
        for idx in sorted(self._stream):
            s = self._stream[idx]
            if s["rid"] is not None and not s["taken"] and s["kind"] == kind:
                s["taken"] = True
                return s["rid"]
        return None

    def _stream_retire(self):
        """定稿帧处理完：逐字流出时建了行、定稿里却没有这一块的（流式帧与定稿
        对不上时才会这样）原样留着，只标成不再流。调用方持锁。"""
        ds = []
        for idx in sorted(self._stream):
            s = self._stream[idx]
            if s["rid"] is not None and not s["taken"]:
                d, _ = self._upsert(s["rid"], streaming=False)
                if d:
                    ds.append(d)
        self._stream = {}
        self._stream_tools = {}
        return ds

    def stream(self, frames, turn):
        """一批 CLI 的逐字流式帧（stream_event，[(事件, 毫秒), …]）：只推进投影，
        不进事件日志、不占真实序号。定稿的整条助手消息随后照常经 ingest 到达，
        以它为准。

        调用方按时间窗攒（HarnessSession._on_stream_event）：一次提交占保留窗
        一条，逐字一提交的话越窗的订阅者要整窗重拉快照。定稿帧到达前必须先把
        它之前的流式帧冲进来——晚了的话定稿另起一行，迟到的新量再建一行。"""
        with self._lock:
            for ev, ts in frames:
                if isinstance(ev, dict):
                    self._stream_step(ev, ts)
            ds = self._stream_flush(turn or "")
            # 实时速率（参考 zcode 的 windowRate + chars/token 校准）：本批有字符进来，或上一帧推的还是
            # 非零值而窗口已过期，就按滑窗算一次 tok/s 推给前端；末样本停更超 2 秒，这一拍评 0（工具执行 /
            # 思考停顿 / 下一条请求首字前），所以速率里不含 Bash 之类的等待。后端没有定时器，只在帧到达
            # 时重算：流停到下一帧之间不推，那一段的归零靠前端 liveAt 的 2 秒时效。没有行变化也要推
            # （思考块首字前进度条可能还是空白的，这时就有速率了）
            last_ts = None
            for _ev, ts in frames:
                if last_ts is None or ts > last_ts:
                    last_ts = ts
            if last_ts is not None and self._rate_samples:
                r = self._push_live_rate(last_ts)
                if r:
                    ds.append(r)
            if not ds:
                return
            P.apply_deltas(self.snap, ds, self._ix)
            self._commit(0, ds)         # 真实序号 0：不判重、不登记

    def _stream_step(self, ev, ts):
        """一帧流式事件归到块上。调用方持锁。"""
        et = ev.get("type")
        idx = ev.get("index")
        if et == "message_start":
            self._stream = {}       # 新的一条助手消息：上一条没等到定稿的块作废
            self._stream_tools = {}
            # 流式期拿不到定稿帧的 model，message_start 里通常带着：chars/token 按模型分桶，先切到它
            # （legacy / 异常帧的 message 可能不是 dict：防御与 _reduce_cli 的 assistant 帧同款）
            _m = ev.get("message")
            self._set_turn_model((_m.get("model") if isinstance(_m, dict) else "") or "")
        elif et == "content_block_start":
            cb = ev.get("content_block")
            if not isinstance(cb, dict):
                return
            bt = cb.get("type")
            kind = _STREAM_KINDS.get(bt)
            if kind and isinstance(idx, int):
                self._stream[idx] = {"kind": kind, "buf": "", "rid": None,
                                     "at": ts, "taken": False, "ws": 0}
            elif bt == "tool_use" and isinstance(idx, int):
                # 工具入参：start 里可能已经带一部分 input（小入参不走 delta）；按 JSON 串计字符，
                # 口径与定稿 _tool_call_deltas 的 json.dumps(input or {}) 一致（空入参也算 "{}" 两字）
                _inp = cb.get("input") if "input" in cb else {}
                try:
                    _n = len(json.dumps(_inp or {}, ensure_ascii=False))
                except Exception:
                    _n = 0
                self._stream_tools[idx] = True
                if _n:
                    self._rate_add(ts, _n)
        elif et == "content_block_delta":
            s = self._stream.get(idx)
            d = ev.get("delta")
            if not isinstance(d, dict):
                return
            piece = d.get("thinking" if s and s["kind"] == "reasoning" else "text")
            if s is not None and piece:
                if not s["buf"]:
                    s["at"] = ts      # 行的时刻 = 第一个字的时刻，与读线程记的起点是同一帧
                s["buf"] += piece
                # 纯空白块定稿时不落行、不进校准分子（_assistant_deltas 的 strip 判空）：只在块里
                # 出现过非空白字符时才计它——先来的空白先攒着，等到第一片非空白到来一并补上
                if piece.strip():
                    n = len(piece) + s["ws"]
                    s["ws"] = 0
                    self._rate_add(ts, n)
                else:
                    s["ws"] += len(piece)
            elif s is None and d.get("type") == "input_json_delta":
                pj = d.get("partial_json")
                if idx in self._stream_tools and pj:
                    self._rate_add(ts, len(pj))

    def _stream_flush(self, turn):
        """把攒下的字符落成增量：块的第一批字符建成行，之后的追加到那一行。
        整块都是空白的不建行——定稿时这样的块也不落行，两条路径才对得上。
        调用方持锁。"""
        ds = []
        for idx in sorted(self._stream):
            s = self._stream[idx]
            if not s["buf"]:
                continue
            if s["rid"] is None:
                if not s["buf"].strip():
                    continue
                hd, _hr = self._ensure_header(turn, s["at"], 0)   # 回合头缺失时补建，头在行前
                if hd:
                    ds.append(hd)
                d, s["rid"] = self._row(turn, s["kind"], s["at"], 0,
                                        text=s["buf"], streaming=True)
            else:
                d = P.d_row_delta(s["rid"], "text", s["buf"])
            ds.append(d)
            s["buf"] = ""
        return ds

    def seal_streaming(self):
        """回合收口：还标着「逐字流出中」的行一律封口——没等到定稿帧（被中断、
        进程退出）的思考 / 正文不许一直显示成正在流。调用方持锁。"""
        ds = []
        for r in self.snap["rows"]:
            if r.get("streaming"):
                d, _ = self._upsert(r["rowId"], streaming=False)
                if d:
                    ds.append(d)
        self._stream = {}
        self._stream_tools = {}
        self._edit_inp = {}       # 回合收口：结果没到的改动不再等
        return ds

    def _tool_call_deltas(self, b, turn, ts, seq):
        """一个 tool_use 块 → 一条运行中的工具行。块上带 _dln（重建时合成的帧
        才有：转写里记着这次编辑的真实行号）就落到行上。"""
        try:
            self._live_chars += len(json.dumps(
                b.get("input") or {}, ensure_ascii=False))
        except Exception:
            pass
        _extra = {"dln": b["_dln"]} if b.get("_dln") else {}
        _cut = {}
        _inp = _in_obj(b.get("input") or {}, 4000, _cut)
        if _cut:
            _extra["trunc"] = _cut     # 截过的字段连同原文行数随行下发
        d, rid = self._row(turn, "tool_call", ts, seq,
                           tool=b.get("name") or "", status="running",
                           input=_inp,
                           startedAt=ts,
                           tid=b.get("id") or "", **_extra)
        if b.get("id"):
            self._pending_tools[b["id"]] = rid
        # 行上的输入是截过防爆的，拿它去文件里对不上原文；起始行要等结果到了用原文定位，先留一份
        if (b.get("name") or "") in _EDIT_TOOLS:
            self._edit_inp[rid] = b.get("input")
        return [d]

    def _edit_dln(self, rid, tr):
        """编辑的起始行，随结果的终态一起落到行上：结果刚到、文件刚写完，这一刻读文件定位最准。与重建路
        用同一个定位函数（transcript._dln_locate），两条路上的行才一样（用户令「完全参考 ZCode，反反复复修
        不好」）。同一个文件再被改，窗口里它之前的那些编辑的位置可能被挪了：一并重新定位，行号变了的直接
        换行，增量留在 _dln_follow、调用方紧接着发出去（用户拍板「允许一开始行号不对，后续取到真号再更新」）。
        整份写出自己不带起始行，但它改完也要把这个文件之前的编辑重新定位。重建合成的帧带着行号，重放时
        只入册、不重算。定位要读文件，是在归约线程里做的：它只认八兆以内的文件。
        返回给随后那次 upsert 的字段，没有就是空。调用方持锁。"""
        self._dln_follow = []
        raw = self._edit_inp.pop(rid, None)
        if not isinstance(tr, dict) or tr.get("tool") not in _EDIT_TOOLS + ("Write",):
            return {}
        try:
            return self._relocate_edits(rid, tr, raw)
        except Exception:
            return {}

    def _relocate_edits(self, rid, tr, raw):
        """文件再被改之后，它在回合窗口里的每一次编辑重新定位起始行。本条自己的行号交给调用方，其余行号
        变了的直接换行。调用方持锁。"""
        # 函数内导入：转写模块的依赖不压到归约器的加载链上
        from .transcript import _dln_locate, _edit_news
        inp = raw if isinstance(raw, dict) else tr.get("input")
        fp = str(inp.get("file_path") or "") if isinstance(inp, dict) else ""
        if not fp or not os.path.isfile(fp):
            return {}
        rows = self._edit_rows.setdefault(fp, [])
        if tr.get("tool") in _EDIT_TOOLS:
            rows.append((rid, _edit_news(tr.get("tool"), inp)))
        if tr.get("dln") or not rows:
            return {}           # 行号是重建时注入的；这个文件窗口里没有别的编辑
        # 出线窗口之外的行、已经不在投影里的行，前端看不到了，不再跟着定位
        first = P.wire_first(self.snap["rows"], _TURN_WINDOW, self._ix)
        live = {}
        for rid2, _news in rows:
            i = P.row_at(self.snap, rid2, self._ix)
            if i >= 0:
                live[rid2] = self.snap["rows"][i]
        rows[:] = [x for x in rows if x[0] >= first and x[0] in live]
        mine = {}
        hits = _dln_locate(fp, [news for _rid, news in rows])
        for (rid2, _news), hit in zip(rows, hits):
            if rid2 == rid:
                mine = {"dln": hit}
            elif live[rid2].get("dln") != hit:
                d, _ = self._upsert(rid2, dln=hit)
                if d:
                    self._dln_follow.append(d)
        return mine

    # ------------------------------------------------------------------
    # 子代理 jsonl 行归约（watcher 增量与 hydrate 共用）
    # ------------------------------------------------------------------
    def _sub_new_round(self, content, ts, ds):
        """这条 user 行是不是续派的新一轮的起点：上一轮已结稿、行里带文本（按「没有 tool_result 块」判会漏
        文本与 tool_result 混合的行）、时刻不早于上一轮定稿（同毫秒续派也算）。是就复位结稿状态——不复位的话
        续派后的任何重建都会立刻定稿新轮头（「已工作 0s」），后续的行也落进已定稿的轮；
        快照与看门狗重订阅还会带着旧的 done 和旧结论回放，进行中的新轮被定稿、旧结论顶上来。
        结稿状态**只在这里复位**：别处再写一处只看 done、不看时刻的，早于定稿时刻的行就会把
        已经结束的代理翻回进行中（比如进程被结束后才读到的、它生前写下的最后一行）。"""
        st = self.snap["state"]
        if not st.get("done") or ts < int(st.get("_doneAt") or 0):
            return False
        if not _txt(content).strip():
            return False
        st["done"] = False
        st["final"] = ""
        st["err"] = False
        st.pop("_doneAt", None)
        ds.append(P.d_state({"done": False, "final": "", "err": False}))
        return True

    def _sub_api_error(self, m, ts, ds):
        """API 出错时 CLI 写进转写的合成行（isApiErrorMessage）：这一轮到此为止，后面不会有结论行——
        当场结稿、记为出错（用户实测「已经失败的子代理还一直显示工作中（停不下来）」）。只认这个标志：
        模型名是 <synthetic> 的行不都是出错，「No response requested.」那种占位行没有它，不算。"""
        text = _txt(m.get("content")).strip()
        st = self.snap["state"]
        st["done"] = True
        st["_doneAt"] = ts
        st["final"] = (text or "API 请求出错")[:8000]
        st["err"] = True
        ds.append(P.d_state({"done": True, "final": st["final"], "err": True}))

    def finish_stopped(self, reason):
        """会话的进程结束了，这个子代理还没结稿（转写里没有它的结论行）：推一条合成终态。调用方不持锁
        （本方法自己拿 self._lock）。定稿时刻取现在：此后才到达的、早于这一刻的 user 行不会被当成续派的新一轮（见
        _sub_new_round）——进程重拉之后的续派行晚于它，照常复位。"""
        with self._lock:
            st = self.snap["state"]
            if st.get("done"):
                return False
            st["done"] = True
            st["_doneAt"] = int(time.time() * 1000)
            st["err"] = True
            st["final"] = reason
            ds = [P.d_state({"done": True, "final": reason, "err": True})]
            P.apply_deltas(self.snap, ds, self._ix)
            self._commit(0, ds)         # 合成的终态不占真实序号
        return True

    def feed_jsonl_line(self, obj, hydrate=False):
        """CLI 转写 jsonl 单行（dict）→ deltas 入子投影。返回是否消费。"""
        if not isinstance(obj, dict):
            return False
        # uuid 去重：hydrate 全量与 watcher 增量重叠窗口的同行双喂，
        # 同 uuid no-op（行级幂等由 _log seq 承担，这里是入馈闸）
        _u = obj.get("uuid")
        if isinstance(_u, str) and _u:
            if _u in self._seen_uuid:
                return False
            self._seen_uuid.add(_u)
            if len(self._seen_uuid) > 4096:
                self._seen_uuid = set(list(self._seen_uuid)[-4096:])
        ds = []
        # seq 必须在锁内分配——锁外 +1 会让并发调用撞号，而 _commit 对重复
        # seq 幂等丢弃（会静默吞掉一条真实事件）。这里先占位，进锁后立即
        # 重算（uuid 去重在锁外已完成）。
        seq = 0
        # 行时刻优先取行自身 timestamp（ISO/数字两形态）——喂入时刻
        # 是 hydrate/扫描的时钟（全文件同毫秒），据此算的轮时长恒「0 秒」；
        # jsonl 的 timestamp 才是事件真实时刻（V3 回放同源）。缺省回落 now
        ts = 0
        try:
            import time as _t
            ts = int(_t.time() * 1000)
            _tsv = obj.get("timestamp")
            if isinstance(_tsv, str) and _tsv.strip():
                import datetime
                ts = int(datetime.datetime.fromisoformat(
                    _tsv.replace("Z", "+00:00")).timestamp() * 1000)
            elif isinstance(_tsv, (int, float)) and _tsv > 0:
                ts = int(_tsv) if _tsv > 1e12 else int(_tsv * 1000)
        except Exception:
            pass
        typ = obj.get("type")
        with self._lock:
            # 锁内判重（真实 seq 判重与投递序号分离；jsonl 行 seq 恒为
            # 0 → 恒放行，重复喂由上面的 uuid 去重闸住）。
            # 登记推迟到 `_commit` 成功后。
            if self._seen_seq(seq):
                return False
            if typ == "result":
                self.snap["state"]["done"] = True
                self.snap["state"]["_doneAt"] = ts
                self.snap["state"]["final"] = (obj.get("result") or "")[:8000]
                self.snap["state"]["err"] = bool(obj.get("is_error"))
                ds.append(P.d_state({"done": True,
                                     "final": self.snap["state"]["final"],
                                     "err": self.snap["state"]["err"]}))
            elif typ in ("assistant", "user"):
                m = obj.get("message")
                if not isinstance(m, dict):
                    m = {}
                content = m.get("content")
                blocks = content if isinstance(content, list) else []
                # 代理**重新在活动**时必须复位 done/final：续派（SendMessage
                # resume）后 feed 实例按 (sid,agent) 缓存复用，done 只置 True
                # 不复位的话，续派后的任何重建都会立刻定稿新轮头（「已工作
                # 0s」）且后续行落进已定稿轮。
                #
                # 续派的新一轮起点：user 行、**含文本块**（按「无 tool_result
                # 块」判会漏 text+tool_result 混合块）、且 ts 不早于定稿时刻
                # （同毫秒续派也算，用 >=）。
                if typ == "user":
                    self._sub_new_round(content, ts, ds)
                if typ == "assistant":
                    # 出错的合成行照样落成一行正文（窗格里看得到错在哪），只是先结稿
                    if obj.get("isApiErrorMessage"):
                        self._sub_api_error(m, ts, ds)
                    model = m.get("model") or ""
                    for b in blocks:
                        if not isinstance(b, dict):
                            continue
                        bt = b.get("type")
                        if bt == "text" and (b.get("text") or "").strip():
                            d, _ = self._row("s", "assistant_text", ts, seq,
                                             text=b["text"][:2000], model=model)
                            ds.append(d)
                        elif bt == "thinking" and (b.get("thinking") or "").strip():
                            # model 随行——每条 assistant 消息都带
                            # message.model，只挂 text 行的话「零正文纯思考+
                            # 工具」的代理（审计类常态）头部模型槽永远空
                            d, _ = self._row("s", "reasoning", ts, seq,
                                             text=b["thinking"][:2000],
                                             model=model)
                            ds.append(d)
                        elif bt == "tool_use":
                            if b.get("name") == "SubagentHandback":
                                # 结论单一真源：只进 state.final（不落行流），
                                # 否则子 pane 时间线与结论区会各画一份（红线）
                                rep = ""
                                for v in (b.get("input") or {}).values():
                                    if isinstance(v, str) and len(v) > len(rep):
                                        rep = v
                                if rep.strip():
                                    self.snap["state"]["final"] = rep[:8000]
                                    self.snap["state"]["_doneAt"] = ts
                                    ds.append(P.d_state({"final": rep[:8000],
                                                         "done": True}))
                                    continue
                            d, rid = self._row("s", "tool_call", ts, seq,
                                               tool=b.get("name") or "",
                                               status="running",
                                               tid=b.get("id") or "",
                                               # input 随行（用户实锤「bash
                                               # 看不到执行命令/与主窗不一
                                               # 致」）——卡头 hint
                                               # （command/file_path）/diff
                                               # 改动体/查阅聚组判定全靠它，
                                               # 与主投影 tool_use 同构
                                               # （_in_obj 截断防爆同款）
                                               input=_in_obj(b.get("input") or {}))
                            ds.append(d)
                            if b.get("id"):
                                self._pending_tools[b["id"]] = rid
                else:
                    t = _txt(content).strip()
                    # [handback-send-enforce] 是 CLI 的强制投递指令（agent
                    # 报告写成正文没调 SubagentHandback 时注入）——机器噪音，
                    # 不进行流（否则 pane 多一轮+结论双份）
                    if t and not t.startswith("<") \
                            and not t.startswith("[handback-send-enforce]"):
                        d, _ = self._row("s", "user_input", ts, seq, text=t[:1200])
                        ds.append(d)
                    for b in blocks:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            rid = self._pending_tools.pop(
                                b.get("tool_use_id"), None)
                            if rid is None:
                                continue
                            err = bool(b.get("is_error"))
                            d, _ = self._upsert(
                                rid, status="error" if err else "success",
                                output=_txt(b.get("content"))[:8000],
                                endedAt=ts)
                            if d:
                                ds.append(d)
            if not ds:
                return False
            P.apply_deltas(self.snap, ds, self._ix)
            self._commit(seq, ds)          # F4：水位由 _commit 只增维护
            return True

    def hydrate_jsonl(self, path):
        """从子代理转写文件全量重建（子投影冷启动）。
        性能批：分片水合——每 512 行让行 2ms，长转写（数 MB）不再把 worker
        GIL 独占秒级（期间其他 feed 的 SSE/ingest 全卡）。正确性不变：
        逐行顺序喂，只是插入喘气点。"""
        try:
            n = 0
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        o = json.loads(raw)
                    except Exception:
                        continue
                    self.feed_jsonl_line(o, hydrate=True)
                    n += 1
                    if n % 512 == 0:
                        time.sleep(0.002)
            return True
        except OSError:
            return False
        except Exception:
            # 分片水合中途异常会留下半成品 feed，而 v4_sub_feed 只判「rows
            # 非空就缓存」→ 半成品被永久固化。返回 False 并清空，让调用方
            # 丢弃重来。uuid 去重集也必须清空：它在 feed_jsonl_line 里**先于
            # 落账**登记，失败重试时前半段行会被判「已见过」整段跳过，
            # 重试成功了也只剩后半段。
            log.exception("hydrate_jsonl 中途失败 path=%s", path)
            with self._lock:
                self.snap["rows"] = []
                self.snap["total"] = 0
                self._seen_uuid = set()
            return False

    # ------------------------------------------------------------------
    # 订阅帧（拉模式；SSE 生成器事件驱动——wait_frames 等新帧，不再轮询）
    # ------------------------------------------------------------------
    def _commit(self, seq, ds):
        """统一落账：分配**投递序号 wseq** 并追加，成功后才登记真实 seq 判重。

        关键不变量：
          ① `_seqs` 是 wseq 的**严格递增**序列（追加即有序，不再 bisect 插入）
             → 迟到事件追加到末尾，任何游标都能取到它；
          ② `snap["seq"]` == 最后一个 wseq，只增不减，只作为客户端游标；
          ③ 真实 seq 只进判重集，且**登记点在成功之后**：在 apply 之前
             登记的话，`apply_deltas`/reducer 抛瞬态异常、调用方回队重试
             （v4hub 的重试机制）就会被判重拒掉，该事件永久丢失。失败即
             不登记，重试可正常放行。
        """
        self._wseq += 1
        w = self._wseq
        self._log.append((w, ds))
        self._seqs.append(w)
        self.snap["seq"] = w
        self.last_ingest_at = time.time()   # 内存批：回收判据（活跃即免收）
        self._bump_hwm(w)          # 推进进程级高水位（跨实例单调）
        # 跨**进程**持久化：把 wseq 高水位写回会话账本（随 meta 落盘），
        # 下一代的起点据此严格递增。仅主 feed 有 log_store（子 feed 为 None，
        # 其跨重建单调由类级 HWM 承担）。
        _st = getattr(self, "log_store", None)
        if _st is not None and w > getattr(_st, "wseq_hwm", 0):
            try:
                _st.wseq_hwm = w
            except Exception:
                log.exception("v4 wseq_hwm 回写失败")
        # 登记紧跟 append——此刻事件已确定进入 log/游标，
        # 即便后续 _trim/notify 抛错，投影与 log 也已一致，重试若再应用
        # 会二次画行，所以必须已登记。反过来（登记在 append 之前）会让
        # apply 阶段的瞬态异常把事件永久吃掉——两害相权取此。
        self._remember_seq(seq)
        try:
            self._trim()
        except Exception:
            log.exception("v4 _trim 失败（不影响本次落账）seq=%s", seq)
        self._maybe_freeze(ds)
        with self._cv:
            self._ver += 1
            self._cv.notify_all()
        return True

    def _seen_seq(self, seq):
        """真实 seq 是否已成功摄入。调用方持锁。"""
        return bool(seq) and seq in self._seq_set

    def _remember_seq(self, seq):
        """登记真实 seq（**仅在成功落账后**调用）。调用方持锁。
        有界回收：只保留最近 8192 个真实 seq 的判重能力（内存有界）；
        更老的重复摄入概率极低（账本 retention=2000 < 8192，实际重放
        不会触发），且重复后果是「多画一行」而非丢数据。"""
        if not seq or seq in self._seq_set:
            return
        self._seq_set.add(seq)
        self._seq_fifo.append(seq)
        if len(self._seq_fifo) > 8192:
            _drop = len(self._seq_fifo) - 8192
            for _s in self._seq_fifo[:_drop]:
                self._seq_set.discard(_s)
            del self._seq_fifo[:_drop]

    def frame_version(self):
        """当前帧版本号（wait_frames 的配套锚点）。"""
        with self._cv:
            return self._ver

    # ---- 订阅者计数（内存批：v4hub.v4_reap_idle 的回收判据）----
    def sub_acquire(self):
        """/v4/stream 生成器入场 +1（含循环内换 feed 的迁入）。"""
        with self._lock:
            self._subs_n += 1
            self._subs_zero_at = 0.0

    def sub_release(self):
        """生成器退场 -1（下限 0：防御性配对，早退路径多 release 不致负）。
        归零的那一刻记下来——刷新页面 / 判死重连都会让订阅断开一两秒再回来，
        回收判据要认得「刚断开」和「早就没人看」（见 subs_quiet_s）。"""
        with self._lock:
            if self._subs_n > 0:
                self._subs_n -= 1
            if self._subs_n == 0 and not self._subs_zero_at:
                self._subs_zero_at = time.time()

    def subs_n(self):
        with self._lock:
            return self._subs_n

    def subs_quiet_s(self, now=None):
        """订阅计数归零至今多少秒。有人订阅、或者从没归零过（从没被订阅的 feed）给
        None：回收判据对这两种不设重连宽限。"""
        with self._lock:
            if self._subs_n > 0 or not self._subs_zero_at:
                return None
            return (time.time() if now is None else now) - self._subs_zero_at

    def wait_frames(self, ver, timeout):
        """阻塞等 ver 之后的新帧（超时返回当时的版本号）。SSE 生成器的
        事件驱动等待口：空闲期线程挂条件变量上零 CPU，新帧落账即醒。"""
        with self._cv:
            if self._ver != ver:
                return self._ver
            self._cv.wait(timeout)
            return self._ver

    def _trim(self):
        """裁剪保留窗并**每次**同步 `_floor_seq`。

        floor 必须无条件反映「本实例已知的最早可投递位置」：有 log 就是
        首条 wseq，无 log 就是注入起点——若只在裁剪块内更新，log 非空但
        未满窗时 floor 恒停在起点，落后于 `_log[0][0]`，「旧游标 == 注入
        起点」在最常见的新实例小流量窗口内被放行 → 整段历史当增量重放 →
        前端 rowId 撞号、静默丢行。
        """
        if len(self._log) > LOG_RETAIN:
            drop = len(self._log) - LOG_RETAIN
            del self._log[:drop]
            del self._seqs[:drop]
            # `_log/_seqs` 装的是**投递序号 wseq**，与判重用的真实 seq 集合
            # 完全无关——这里**不得**重建 `_seq_set`：越窗真实 seq 会失去
            # 判重能力，同一事件二次投递多画一行。
            self._frm_cache = None   # 缓存帧的 from 已越窗：失效防引用已删 log
        # 无条件同步（不能放在上面的 if 里，见 docstring）
        self._floor_seq = (self._log[0][0] if self._log
                           else self._wseq_base)

    def frames_after(self, after_seq):
        """(after_seq, last] 合并帧（**投递序号**区间）。越窗/落后 → None
        （调用方发 snapshot）。epoch 校验由路由层做。
        `_seqs` 严格递增且迟到事件追加在末尾，所以迟到天然落在任何游标
        之后、常规增量路径必然取到。
        注意：安静 feed（无新帧）也返回 None——「无新帧」与「不可续传」
        的区分用 can_resume。"""
        with self._lock:
            if not self._in_window(after_seq):
                return None
            i = bisect.bisect_right(self._seqs, after_seq)
            ds = []
            for _w, dl in self._log[i:]:
                ds.extend(dl)
            if not ds:
                return None
            return P.coalesce(ds), self.snap["seq"]

    def _in_window(self, seq):
        """续传游标是否可**完整**续传。调用方持锁。

        两个条件必须同时成立：

        ① `seq >= _wseq_base`——不得低于本实例的空间起点。
        ② 有 log 且 `seq >= _floor_seq - 1`——`_trim` 只保留最近 600 条，
           floor 之前的增量**已经不存在**。若放行 `floor` 以下的游标，
           `frames_after` 只会返回 `(floor, last]` 这一截，客户端缺掉的
           中间段**永远不会补**（实测 700 条后 `frames_after(5)` 返回
           to=700 看着正常，实际漏掉 5..100）。允许 `floor - 1`：它表示
           「还没消费 floor 那条」，增量 `(floor-1, last]` 里 floor 本身
           仍在 log 中，完整。空 log 时无此约束（没有任何内容会漏）。

        `seq == _wseq_base` 是**合法**游标：快照 ack 下发的 `toSeq` 就是
        `snap["seq"]`，空 feed 时正是 `base`；客户端拿着它回来续传必须
        被放行，否则「拿快照后断开、期间来一条事件」的每次重连都要重新
        整窗快照 + 前端全量重渲。「旧实例游标恰好等于新 base」这个风险
        **只能**由 `_claim_base` 保证起点严格大于旧游标来消除——那是
        唯一有信息量的地方。
        """
        if seq < self._wseq_base or seq > self.snap["seq"] or seq < 0:
            return False
        # 撞等号的结构性防线：`base` 是「空间起点」，上一代旧游标可能恰好
        # 等于它（无条件 max 兜底时 `hint` 取到上代 `last_seq` ⇒
        # `base = hint + 2` 可能 == 旧游标）。仅靠 base 判定会放行 → 旧
        # 游标落进新空间 → 静默丢行。用「本代首条」作尺：凡小于本代首条
        # 的游标，都缺了本代已发放的内容，不能算「完整续传」。
        # 空 feed 不受限——快照 ack 的 toSeq 恰是 base，必须放行。
        # `seq == 0` 的例外在此**不起作用**（`0 < _wseq_base` 会先被上面
        # 的下界判据拒掉）——保留它只是为了让判据在「base 恰为 0」的
        # 构造型场景里语义自洽；生产路径上 routes 层 `base_seq > 0` 门已
        # 保证游标 0 不进 resume_probe。
        if self._log and seq < self._floor_seq - 1:
            return False
        return True

    def can_resume(self, base_seq):
        """base_seq（客户端游标 = 投递序号）是否可续传。与 frames_after 的
        None 二义性解耦：安静 feed（无新帧但水位在窗内）应 resume 空转，
        不该整窗 snapshot。

        floor 是「本实例已知的最早可投递位置」。游标**等于** floor 意味着
        客户端已消费到 floor 这个位置，而 floor 之前的内容它未必有——feed
        换代（重建/重启/TTL）后旧游标恰好落在新 floor 上时，`>=` 会放行 →
        只发增量 → 旧游标之前的行永久缺失且（同 epoch）永不回退快照。
        严格 `>` 让这种边界一律走整窗快照。"""
        with self._lock:
            return self._in_window(base_seq)

    def poll(self, after_seq):
        """原子取帧。返回 `frame`，与 `frames_after` 同语义
        （None = 无增量或越窗）。"""
        with self._lock:
            if not self._in_window(after_seq):
                return None
            i = bisect.bisect_right(self._seqs, after_seq)
            ds = []
            for _w, dl in self._log[i:]:
                ds.extend(dl)
            if not ds:
                return None
            return P.coalesce(ds), self.snap["seq"]

    def resume_probe(self, base_seq):
        """起始续传裁决的原子版（can_resume + frames_after）。
        返回 `(ok, frame, last)`：
        - `ok=False` → 调用方发整窗 snapshot；
        - `ok=True, frame=None` → 可续传但无增量（安静 feed，只 ack）；
        - `ok=True, frame=(deltas, to)` → 有增量。"""
        with self._lock:
            if not self._in_window(base_seq):
                return False, None, 0
            i = bisect.bisect_right(self._seqs, base_seq)
            ds = []
            for _w, dl in self._log[i:]:
                ds.extend(dl)
            last = self.snap["seq"]
            if not ds:
                return True, None, last
            return True, (P.coalesce(ds), last), last

    # ------------------------------------------------------------------
    # 冻结区（主投影）：掉出热区窗口的行落盘（见 v4freeze），这里管什么时候冻、怎么与热区合并着读
    # ------------------------------------------------------------------
    def _journal_path(self):
        st = getattr(self, "log_store", None)
        return getattr(st, "journal_path", lambda: None)() if st is not None else None

    def _freeze_ready(self):
        """能不能冻结：主投影（有账本）、不是子投影、不是尾部快建（尾部投影的行号是另一套空间）。"""
        return (getattr(self, "log_store", None) is not None
                and self.epoch != "sub" and not getattr(self, "tail_only", False))

    @staticmethod
    def _unsettled(row):
        """没到终态的行：冻进只读的冻结区之后再翻状态就没人找得到它——留在内存里当游离行。"""
        k, st = row.get("kind"), row.get("status")
        if k in ("tool_call", "subagent"):
            return st in (None, "", "running", "streaming_input")
        if k == "steer_input":
            return row.get("state") == "queued"
        return k == "turn_header" and row.get("state") == "running"

    def _cut_row(self, user_row_id):
        """窗口起点那条提问所属回合的第一行：有回合头就是头——窗口的第一个回合带着头整个留在内存里。"""
        i = P.row_at(self.snap, user_row_id, self._ix)
        tid = self.snap["rows"][i].get("turnId") if i >= 0 else ""
        hd = self._turn_rows.get(tid) if tid else None
        return hd if hd and hd <= user_row_id else user_row_id

    def _resume_after(self, cut, going=()):
        """冻结点：窗口第一行是哪条事件建的、那条事件在日志文件里的哪儿。定不下来返回 None（这次不冻）：
        位置没记到；窗口里有「事件排在冻结点之前、行却在窗口里」的行（迟到事件建的）——那种行续放时
        经过不到，等它掉出窗口再冻；或者这一轮要冻的行里有「事件号不比冻结点小」的（切点那一行自己迟到，
        同回合里比它晚落账的行排在了它前面）——冻进去的话续放会把那一行再建一遍。going 是这一轮要冻的行。
        调用方持锁。"""
        i = P.row_at(self.snap, cut, self._ix)
        seq = int(self.snap["rows"][i].get("atSeq") or 0) if i >= 0 else 0
        if not seq:
            return None
        for r in self.snap["rows"][i:]:
            at = int(r.get("atSeq") or 0)
            if at and at < seq:
                return None
        for r in going:
            at = int(r.get("atSeq") or 0)
            if at and at >= seq:
                return None
        off = self.log_store.journal_offset_of(seq)
        return {"seq": seq, "off": int(off)} if off is not None else None

    def _carry_out(self, resume_seq):
        """会话累计账里冻结点之前的那一段（续放只放冻结点之后的，这一段要跨过冻结点接着记）。账是按归约器
        全程累加的，此刻的账已经含冻结点之后那些事件的用量——直接带走的话续放再把那段重放一遍就算了两次。
        这里按账本序号把冻结点之后的增量减掉；比值（命中率、均速）按减剩的分子分母重算，「最近一次」的
        首字延迟取冻结点之前最后一次结算留下的。调用方持锁。"""
        t = self._tps
        drop = {"all": 0, "rated": 0, "gen": 0, "cr": 0, "cn": 0, "sub": 0}
        last = None
        for seq, d, state in self._usage_log:
            if seq >= resume_seq:
                for k in drop:
                    drop[k] += d.get(k, 0)
            else:
                last = state
        rated, gen = self._rated_out - drop["rated"], self._all_gen_ms - drop["gen"]
        cr, cn = self._cache_r - drop["cr"], self._cache_n - drop["cn"]
        return {"all": max(0, t["all"] - drop["all"]), "sub": max(0, t["sub"] - drop["sub"]),
                "rated": max(0, rated), "gen": max(0, gen), "cr": max(0, cr), "cn": max(0, cn),
                "c2t": dict(self._c2t_by_model), "cur": self._c2t,
                "ttft": (last or {}).get("ttft", t["ttft"]),
                "hit": round(cr * 100.0 / cn, 1) if cn > 0 else t["hit"],
                "avg": round(rated * 1000.0 / gen, 1) if gen > 0 else t["avg"]}

    def _window_first_seq(self):
        """热区窗口首行的事件序号（没有窗口给 0）：之后的冻结点不会早于它，序号在它之前的用量增量永远不会再被减。
        调用方持锁。"""
        rows = self.snap["rows"]
        start = P.wire_first(rows, _TURN_WINDOW, self._ix)
        i = P.row_at(self.snap, start, self._ix) if start else -1
        return int(rows[i].get("atSeq") or 0) if i >= 0 else 0

    def _usage_fold(self, resume_seq):
        """冻结成功之后：冻结点之前的那些增量再也不会被减掉，折成一条、只留「最近一次」的首字延迟——账本里
        从此只有最近一次冻结点之后那一段，不随会话变长。调用方持锁。"""
        keep, last = [], None
        for seq, d, state in self._usage_log:
            if seq >= resume_seq:
                keep.append((seq, d, state))
            else:
                last = state
        if last is not None:
            keep.insert(0, (0, {}, last))
        self._usage_log[:] = keep

    def _carry_in(self, c):
        if not isinstance(c, dict):
            return
        t = self._tps
        t["all"] = c.get("all") or 0
        t["sub"] = c.get("sub") or 0
        t["ttft"] = c.get("ttft") or 0
        t["hit"] = c.get("hit") or 0
        t["avg"] = c.get("avg") or 0
        self._rated_out = c.get("rated") or 0
        self._all_gen_ms = c.get("gen") or 0
        self._cache_r = c.get("cr") or 0
        self._cache_n = c.get("cn") or 0
        self._c2t_by_model = dict(c.get("c2t") or {})
        self._c2t = c.get("cur") or _C2T_DEF

    def _loose_now(self):
        """此刻的游离行：热区首行之前还留在内存里的那些。调用方持锁。"""
        hf = self._hot_first
        return [r for r in self.snap["rows"] if hf and r["rowId"] < hf]

    def _touched_loose(self, ds):
        """这批 delta 有没有动到游离行（它被改了状态、又没赶上这一轮冻结）。"""
        hf = self._hot_first
        if not hf or not ds:
            return False
        for d in ds:
            rid = d["row"]["rowId"] if d.get("row") is not None else d.get("rowId")
            if d.get("op") in ("row.upserted", "row.appended", "row.delta") and isinstance(rid, int) and rid < hf:
                return True
        return False

    def _maybe_freeze(self, ds=None):
        """回合收口后把掉出热区窗口的行冻进冻结区；没赶上冻结、状态却变了的游离行单独刷进索引
        （游离行只存在索引里——它们的事件排在冻结点之前，续放经过不到，不带上重启后就没了）。
        冻不成（盘满、冻结点定不下来）就把行留在内存里，下一次收口再冻——持久化是增强，不是前置条件。
        调用方持锁。"""
        try:
            wrote = self._freeze_step()
            if not wrote and self._frozen is not None and self._touched_loose(ds):
                self._frozen.write_loose(self._loose_now())
        except Exception:
            log.exception("v4 冻结区写入失败（行留在内存里，下一次再冻）sid=%s",
                          getattr(getattr(self, "log_store", None), "sid", ""))

    def _freeze_step(self):
        """这一轮的冻结。返回有没有写索引（写了的话游离行的快照已经在里面）。调用方持锁。"""
        if not self._freeze_ready() or self.snap["state"].get("busy") or self._stream:
            return False
        # 读坏之后、路由层请注册表重建之前这份投影只剩热区：不许拿它再建一份自洽的索引盖掉标坏的那份
        if self.frozen_broken:
            return False
        rows = self.snap["rows"]
        start = P.wire_first(rows, _TURN_WINDOW, self._ix)
        if not start:
            return False
        cut = self._cut_row(start)
        # 这一轮能冻的只有「上一次冻到之后、这次切点之前」的行。更早的行还留在内存里的全是游离行——
        # 它们永远游离：行号比已冻的行小，追加进冻结区会让块表的行号序错掉。没到终态的新行也进游离
        last = self._frozen.last_row if self._frozen is not None else 0
        going, loose = [], []
        for r in rows:
            if r["rowId"] >= cut:
                break
            if last < r["rowId"] and not self._unsettled(r):
                going.append(r)
            else:
                loose.append(r)
        if not going:
            return False
        # 攒满一块再冻：每个回合收口都追加一小块的话块数多、读一页要开好几次文件
        if len(going) < FZ.BLOCK_ROWS:
            return False
        resume = self._resume_after(cut, going)
        if resume is None:
            return False
        if self._frozen is None:
            path = self._journal_path()
            if not path:
                return False
            self._frozen = FZ.Frozen.create(path, self.epoch)
        marks = [[int(s), int(o)] for s, o in self.log_store.journal_marks() if int(s) > resume["seq"]]
        self._frozen.append(going, resume, marks, self._carry_out(resume["seq"]), loose, hot_first=cut)
        self._usage_fold(resume["seq"])
        self.snap["rows"][:] = loose + [r for r in rows if r["rowId"] >= cut]
        P._resync(self._ix, self.snap["rows"])
        self._hot_first = cut
        return True

    def attach_frozen(self, fz):
        """冷建装上冻结区（v4rebuild 的续放路径）：行号与热区起点都从冻结时的切点接着记，游离行从索引里装回
        内存，累计账从索引里带来的接着记，回合头表装回冻结区里开过的回合——同一个回合号第二次起跑（上下文
        压缩后基座沿用原回合号）不另建头，这条规矩在实时路靠这张表认，续放只放冻结点之后的事件，不装回来
        就会多出一个头。
        热区起点是切点、不是冻结区的末行加一：末行与切点之间留着游离行，从末行接着编的话续放建的第一行
        会与它们同号、被幂等判重吞掉，窗口第一个回合的头就没了。索引里的切点就是唯一的来源（块表非空而切点
        不在已冻行之后的索引被 _well_formed 拒掉），不按末行兜——兜回去就是原先那个错。"""
        with self._lock:
            self._frozen = fz
            self._hot_first = fz.hot_first
            self._row_id = self._hot_first - 1
            self._turn_rows.update(fz.heads())
            self.snap["rows"][:] = [P._deepcopy_json(r) for r in fz.loose_rows()] + self.snap["rows"]
            P._resync(self._ix, self.snap["rows"])
            self.snap["total"] = fz.n + len(self.snap["rows"])
            self._carry_in(fz.idx.get("carry"))

    def reset_frozen(self):
        """整份重放之前：旧冻结区一并作废，重放过程中会重建。"""
        with self._lock:
            self._frozen = None
            self._hot_first = 0
            p = self._journal_path()
            if p:
                FZ.Frozen.discard(p)

    def _frozen_fail(self, err):
        """冻结区读出来与索引对不上：这份投影缺了前半截。标坏、与冻结区脱钩；重建由调用方在锁外请注册表做
        （v4hub.v4_invalidate_main——注册表拿它自己的锁时会进投影的锁，这里不能反过来拿）。调用方持锁。"""
        log.error("v4 冻结区损坏，投影待重建 sid=%s：%s",
                  getattr(getattr(self, "log_store", None), "sid", ""), err)
        self.frozen_broken = True
        if self._frozen is not None:
            self._frozen.mark_broken(str(err))
        self._frozen = None

    def _rows_removed(self, from_row):
        """砍后缀砍进了冻结区：现行基座没有这条路（回退走换代、换日志文件），真来了这份投影就不对了——
        冻结区是日志前缀的物化，前缀被砍它就不成立。作废冻结区并请注册表重建。调用方持锁。"""
        if self._frozen is not None and from_row <= self._frozen.last_row:
            self._frozen_fail(FZ.FrozenBroken("后缀从第 %s 行砍起，砍进了冻结区" % from_row))

    def _meta(self):
        """出线快照要的全量统计：有冻结区时从它和热区拼，没有返回 None（照旧从全量行推）。
        win_row 是出线窗口的起点，与没有冻结区时同一个算法（倒数第 22 个提问行）：热区里至少留着窗口的
        全部回合，在热区上算与在全量上算一样；窗口第一个回合的头留在热区里不出线，翻页时取得到。
        刻度是全量规则（一个回合一枚、续接总结的回合不列），冻结区的账在索引里，这里拿它起账再把热区的行
        （连同游离行）喂一遍——每一摊各算一遍再拼会多出刻度。
        调用方持锁。"""
        fz = self._frozen
        if not fz:
            return None
        rows = self.snap["rows"]
        start = P.wire_first(rows, _TURN_WINDOW, self._ix)
        return {"first_row": fz.first_row, "first_at": fz.first_at,
                "win_row": start or self._hot_first,
                "turns": fz.ledger().feed(rows).items(),
                "turns_total": fz.user + sum(1 for r in rows if P._user_turn(r))}

    def _page(self, before, limit):
        """某一行之前更早的一页：行号轴上往前数 limit 个还存在的行——热区行、冻结行、游离行合并着数，
        游离行也占名额（页就是「这一行之前的最后 limit 行」，与不分层时切出来的一样）。
        返回 (页, 前面还有没有行)。调用方持锁。"""
        rows = self.snap["rows"]
        fz = self._frozen
        hf = self._hot_first
        first = fz.first_row if fz else (rows[0]["rowId"] if rows else 0)
        hot = [r for r in rows if hf <= r["rowId"] < before] if hf else [r for r in rows if r["rowId"] < before]
        if len(hot) >= limit or not fz:
            page = hot[-limit:]
            return page, bool(page) and page[0]["rowId"] > first
        # 热区不够，差的名额从冻结区取；游离行散在冻结区的行号里，合并排序后取末尾 limit 个——它们把同样多的
        # 冻结行挤出去（冻结区多读的那几行不进页）
        need = limit - len(hot)
        hi = min(before, hf)
        frozen = fz.rows_before(hi, need)
        page = sorted(frozen + [r for r in rows if r["rowId"] < hi], key=lambda r: r["rowId"])[-need:] + list(hot)
        return page, bool(page) and page[0]["rowId"] > first

    def older_page(self, before, limit=0):
        """这一行之前更早的一页，给前端往上翻时取（/v4/older）：热区里的行直接切，更早的从冻结区读（见 _page）。
        limit 不传取默认的，最大不超过协议上限。在锁内取，取到的就是此刻的样子；行是深拷的，不与投影共享引用。"""
        with self._lock:
            try:
                page, more = self._page(before, max(1, min(limit or P.OLDER_PAGE_ROWS, P.OLDER_MAX_ROWS)))
            except FZ.FrozenBroken as e:
                self._frozen_fail(e)
                return {"before": before, "more": False, "atSeq": self.snap["seq"], "epoch": self.epoch,
                        "rows": [], "broken": True}
            return {"before": before, "more": more, "atSeq": self.snap["seq"], "epoch": self.epoch,
                    "rows": [P._deepcopy_json(r) for r in page]}

    def _frozen_since(self, w, since_row):
        """带着已有的第一行重订阅：冻结区里从那一行到热区开头的那一段补进快照，前端已有的范围不变。
        调用方持锁。"""
        fz = self._frozen
        if not fz or since_row is None or since_row >= self._hot_first:
            return w
        try:
            lead = fz.rows_between(since_row, self._hot_first)
        except FZ.FrozenBroken as e:
            self._frozen_fail(e)
            return w
        if not lead:
            return w
        rows = sorted([P._deepcopy_json(r) for r in lead] + w["rows"], key=lambda r: r["rowId"])
        return dict(w, rows=rows, firstRowId=rows[0]["rowId"], older=rows[0]["rowId"] > fz.first_row)

    def snapshot_wire(self, tail_turns=_TURN_WINDOW, tail=0, since_row=None, last_rows=0):
        """出线快照。since_row / last_rows 是按范围出（见 v4proto.wire_snapshot）：主窗的首屏只要尾部一窗，
        或者从前端已有的第一行起；都不给就是整个回合窗。有冻结区时全量统计（刻度、轮数、首行）来自它。"""
        with self._lock:
            # 回合窗是唯一裁剪（用户定调「放大不是办法」）：投影「行」有天然
            # 上界（一轮=思考段+工具调用+正文，工具输出截断在字段级非行级），
            # 行数闸与回合闸并存必打架（21 回合恰卡 400 行被二次裁回 10 轮）。
            # 21=V3 窗 20 轮+1（多 1 轮做前端 start>0 归档条判定锚）。
            # tail 出参（用户实测「打开子代理卡顿」）：子 feed 大子会话 21
            # 回合窗仍全量下发，前端渲染完又裁回 220 行＝白干——子 topic 由
            # routes 传 tail=220，主流不传维持回合窗唯一裁剪。
            _w = P.wire_snapshot(self.snap, tail_turns=tail_turns, tail=tail,
                                 since_row=since_row, last_rows=last_rows, meta=self._meta())
            _w = self._frozen_since(_w, since_row)
            # 任何裁剪（行数尾窗/回合窗）都不得丢 user_input 轮次锚点（用户
            # 实锤「重开窗格：续派消息正常，首条派发消息不见」→ 拍板「必须
            # 全有」）——锚一丢，前端按 user 行切轮的渲染就整轮消失。锚点
            # 一轮一条、量少（上界 60 防御），全量随窗下发；其余行按窗裁。
            # 锚点全部落在窗前，prepend 保序。rowId 匹配（wire 行是深拷，
            # 身份比对永不中=重复锚点）。
            # (tail or tail_turns) and ... → 限定子 feed：主窗的归档条语义
            # （窗外轮只计数不下发）依赖轮窗裁剪，不得 prepend。
            if ((tail or (tail_turns and self.epoch == "sub"))
                    and _w.get("rows")):
                _rids = {r.get("rowId") for r in _w["rows"]}
                _anc = [r for r in self.snap["rows"]
                        if r.get("kind") == "user_input"
                        and r.get("rowId") not in _rids][-60:]
                if _anc:
                    _w["rows"] = [P._deepcopy_json(r) for r in _anc] + _w["rows"]
            return _w

    @property
    def last_seq(self):
        with self._lock:
            return self.snap["seq"]
