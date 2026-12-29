/* v4paint —— 投影里的会话状态落到会话页：容量环、忙闲、输入框占位、提问、排队、模型名、压缩。
 *
 * 这些是会话页自己的状态，跟消息流怎么画无关，所以单独成一份：消息流的渲染层共用它，换了画法这些
 * 状态的处理不跟着走。只读投影（store 上的快照与增量补丁），不碰消息流的 DOM；压缩怎么提示由
 * 调用方给。 */
import { _HG, _hgModelName } from './base.js';
import { askFinish, askLand } from './ask/host.js';
import { _hgCtxKey, _hgDrawCtxRing, setBusy } from './fx.js';
import { _hgQueueKey, refreshSessions, setQueue } from './sessions.js';
import { _hgInputState } from './panel.js';

/** 容量环。子窗格的投影不画环（环是主窗的东西）。 */
export function paintUsage(store, patch, isSub) {
  if (patch.tps === undefined || isSub) return;
  // 尾部快建阶段的投影（tailOnly）：tps 只累加了最后几回合，不是会话口径——
  // 等后台全量换上来那份快照/增量再画
  if (store && store.snap && store.snap.tailOnly) return;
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
    // ctxLive=0（网关不给 assistant usage）时回落上一帧环值。画的是实时读数就标成实时链给的：
    // 忙时轮询只升不降，管的就是这个数（见 fx.js 的 _hgCtxPoll）
    var _tru = live > 0 ? live : _HG.ctxRing.used;
    // 真值锚同样要过同一阈值：live=0 时取的是上一帧的环值，若那帧已被
    // 累计口径污染过，这里会把坏值一直当锚传下去
    if (!(_tru > 0) || (_bm > 0 && _tru > _bm)) _tru = 0;
    // （用户定调）：圆环只画真值，不叠 est——估值要下一轮才成为 input，
    // CLI 压缩判定也只看真实 input，叠上去会虚高（427K 显示成 96%）。
    // est 只在容量卡下方以旁注显示。分母未知时它写回的是 { used: 0, max: 0 }：
    // 真值不留在一个没有分母的环里——容量卡、下一拍真值锚都会拿那个值去算，
    // 画出假的 100% 红条
    try { _rr(_tru, _HG.ctxRing.max, live > 0); } catch (e) {}
  }
}

/** 忙闲、hold、提问、排队、模型名：增量补丁来哪条处理哪条，快照按整份状态处理。
 *  mem 是调用方的实例记忆（忙闲只在变化时才下发）；compaction(active, t0, failed) 由调用方给，
 *  failed = 这一拍是没压成的收尾。 */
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
  if (patch.ask) {
    // 提问进卡（ask/host.js）。侧栏「待答」徽章的数据在 /sessions，建了卡立刻刷一次列表（否则要等轮询那一拍）
    var landed = false;
    try { landed = askLand(patch.ask); } catch (e) {}
    if (landed) { try { refreshSessions(); } catch (e) {} }
  }
  if (patch.ask_done) {
    // 答完的那一帧：卡定稿收起。列表照刷——卡不在场（别的窗口答的）时徽章也要立刻消失
    try { askFinish(patch.ask_done); } catch (e) {}
    try { refreshSessions(); } catch (e) {}
  }
  if (Array.isArray(patch.queue)) {
    // 队列条真源是排队账本里这个会话的那一桶（按会话分桶；读只经 sessions.js 的 queueOf，画它的组件订阅这一桶）
    var qk = _hgQueueKey();
    setQueue(qk, patch.queue);
  }
  // 这里是投影里的模型名进会话页公共状态的唯一入口，进来先还原成模型名本身（规则在 base.js）：换基座
  // 之前落盘的状态帧重放出来还带着供应方标识，而这个状态是新建会话发给后端的模型名、/status 卡、
  // 容量环取名字的地方——带标识的名字发给后端会被拒，芯片上显示的却看不出是哪来的
  if (patch.model) _HG.model = _hgModelName(patch.model);
  // compactFailed：没压成的收尾（投影在收尾的状态补丁里带的标记），一并交给调用方
  if (typeof patch.compacting === 'boolean' && compaction) compaction(patch.compacting, patch.compactT0, patch.compactFailed === true);
}
