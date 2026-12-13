/* v4paint —— 投影里的会话状态落到会话页：容量环、忙闲、输入框占位、提问、排队、模型名、压缩。
 *
 * 这些是会话页自己的状态，跟消息流怎么画无关，所以单独成一份：消息流的渲染层共用它，换了画法这些
 * 状态的处理不跟着走。只读投影（store 上的快照与增量补丁），不碰消息流的 DOM；压缩怎么提示由
 * 调用方给。 */
import { esc } from '../core/util.js';
import { _hgQ } from './state.js';
import { _HG } from './base.js';
import { askDone, askRender } from './ask-md.js';
import { _hgCtxKey, _hgDrawCtxRing, setBusy } from './fx.js';
import { _hgQueueKey, renderQueue } from './sessions.js';
import { _hgInputState } from './panel.js';

/** 容量环。子窗格的投影不画环（环是主窗的东西）。 */
export function paintUsage(store, patch, isSub) {
  if (patch.tps === undefined || isSub) return;
  _HG.tps = patch.tps;
  var t = _HG.tps || {};
  var live = t.ctxLive || 0;
  // （用户实锤 1.3M/500.0K 假 100%）：CLI result 帧的 usage 可能是
  // 全回合/全会话累计口径（实测 ~20轮×70K≈1.4M 同签名）——单轮真实
  // 用量物理不可能超窗。renderCtxRing 有此守卫，ctxLive 这条路同样要：
  // 累计值直写环=恒 100% 红条。超窗即判坏数据丢弃，环保留 jsonl 真值
  //（5s 轮询链）。
  // 判据优先级：会话级权威 badMax（/ctx 写）→ 持久化记忆里的阈值/分母
  // → 当前环分母。都不要用固定 2M：实测累计口径约 1.4M（20 轮×70K），
  // 2M 拦不住等于放行。
  // 注意 ctxWinBy 与 ctxBadMaxBy 由同一 /ctx 响应写入，前者有值后者必有值，
  // 拿窗口当第二源是死分支
  // （用户实锤「1.0M/1M（96%）」假满）：根因已在后端摘除——result 帧
  // 不再写 ctxLive，ctxLive 只来自 assistant 帧
  // 的单次请求口径。这里的超窗判坏是第二道防线：它拦不住窗口以内的累加值
  // （两次请求的回合在上下文过半时正好留下 ~96%）。
  var _bmBy = _HG.ctxBadMaxBy || {};
  var _bm = (_HG.sid && _bmBy[_HG.sid]) || 0;
  if (!(_bm > 0)) {
    try {
      // 只认 badMax：记忆里的 max 可能是按名字猜的兜底值
      // （1M 会话存 256K → 420K 被当坏数据丢弃），有权威 badMax
      // 才有 max，反之不成立
      var _rec = JSON.parse(localStorage.getItem('hg-ctx:' + _HG.sid) || 'null');
      if (_rec && _rec.badMax > 0) _bm = _rec.badMax;
    } catch (e) {}
  }
  // 末级用当前显示分母：fx.js 只在分母权威时才会写进 ctxRing
  if (!(_bm > 0) && _HG.ctxRing && _HG.ctxRing.max > 0) _bm = _HG.ctxRing.max;
  // _bm 为 0 = 还没有任何权威阈值（冷启动 + 遗留记忆）：此时只跳过绘制，
  // 不写 t.ctxLive=0——否则会把共享的 _HG.tps 真值抹掉，/ctx 到达后
  // 也拿不回来，白白多空窗一拍
  var _bmKnown = _bm > 0;
  if (_bmKnown && live > 0 && live > _bm) {
    live = 0;
    t.ctxLive = 0;
  }
  var _rr = _hgDrawCtxRing;
  if (_rr && _HG.ctxRing) {
    // 真值锚先于 _rr 取——_hgDrawCtxRing 会把入参
    // used 无条件写回 _HG.ctxRing，故先取真值再画，备忘只记真值。
    // ctxLive=0（网关不给 assistant usage）时回落上一帧环值
    var _tru = live > 0 ? live : _HG.ctxRing.used;
    // 真值锚同样要过同一阈值：live=0 时取的是上一帧的环值，若那帧已被
    // 累计口径污染过，这里会把坏值一直当锚传下去
    if (!(_tru > 0) || (_bm > 0 && _tru > _bm)) _tru = 0;
    var base = _tru;
    // （用户定调）：圆环只画真值 base，不叠 est——估值要下一轮才
    // 成为 input，CLI 压缩判定也只看真实 input，叠上去会虚高（427K 显示
    // 成 96%）。est 只在容量卡下方以旁注显示。
    try { _rr(base, _HG.ctxRing.max); } catch (e) {}
    // 分母未知时 _rr 走清环分支（ctxRing 变 {0,0}），此时**不能**把真值
    // 留在 used 里：会形成「圆环空 / 备忘录有值」的分叉，容量卡、下一拍
    // 真值锚都会拿这个没有分母的值去算，画出假的 100% 红条
    _HG.ctxRing.used = (_HG.ctxRing.max > 0) ? _tru : 0;
  }
}

/** 忙闲、hold、提问、排队、模型名：增量补丁来哪条处理哪条，快照按整份状态处理。
 *  mem 是调用方的实例记忆（忙闲只在变化时才下发）；compaction(active, t0) 由调用方给。 */
export function paintSessionState(store, patch, isSnapshot, mem, compaction) {
  var st = (store && store.snap && store.snap.state) || {};
  if (typeof patch.busy === 'boolean' || isSnapshot) {
    var b = typeof patch.busy === 'boolean' ? patch.busy : !!st.busy;
    if (b !== mem.lastBusy) {
      mem.lastBusy = b;
      var sb = setBusy;
      if (sb) { try { sb(b); } catch (e) {} }
    }
  }
  // 快照同理：hold 期间刷新 / 切走再切回，输入框文案要跟着回来
  if (typeof patch.held === 'boolean' || isSnapshot) {
    var _held = typeof patch.held === 'boolean' ? patch.held : !!st.held;
    if (_HG.hold !== _held) {
      _HG.hold = _held;
      // 输入框占位随 hold 变——占位文案由 panel 的 _hgInputState 统一算
      var ph = _hgInputState;
      if (ph) { try { ph(); } catch (e) {} }
    }
  }
  if (patch.ask !== undefined) {
    var ar = askRender;
    if (ar && patch.ask) { try { ar(patch.ask); } catch (e) {} }
  }
  if (patch.ask_done) {
    var ad = askDone;
    if (ad) { try { ad(patch.ask_done); } catch (e) {} }
  }
  if (Array.isArray(patch.queue)) {
    // 队列条真源=_HG.queues[_hgQueueKey()]（按会话分桶，renderQueue 读它）
    // ——a19 写错字段 _HG.queue 从未生效（用户实测：promoted 后队列条不摘）
    var qk = _hgQueueKey();
    _HG.queues[qk] = patch.queue;
    var rq = renderQueue;
    if (rq) { try { rq(); } catch (e) {} }
  }
  if (patch.model) {
    _HG.model = patch.model;
    var q = (typeof _hgQ !== 'undefined') ? _hgQ : null;
    var chip = q ? q('[data-hg-model]') : null;
    // 模型名来自投影/转写派生文本，必须转义（同字段 v4main/chatctl 都走 esc）。
    if (chip) chip.innerHTML = esc(String(patch.model)) + ' ▾';
  }
  if (typeof patch.compacting === 'boolean' && compaction) compaction(patch.compacting, patch.compactT0);
}
