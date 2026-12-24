// 会话流的宿主：会话页建它、销毁它，它不渲染、只管接线——建展示模型仓库与视图记忆、把 React 根挂到消息区、
// 把会话页的状态（容量环、忙闲、压缩）与入口（贴底、开子代理窗格、注册表与导轨同步、子代理的起跑与终态、
// 工具与回合的记账、会话收场）接进来、切走之前记下读在哪儿。会话页其它模块不认识 React，只认识它交回来的 { close }。
//
// 子代理窗格也是它建的（opt.sub）：同一个组件树画这个子代理自己的会话流。会话页的公共状态（粘底标志、容量环、
// 忙闲、压缩）一概不碰——那些说的是主会话；窗格自己的几件事（主窗里它那一行的实况、连接不动了重对齐、主窗说它
// 结束了、主代理发给它的消息）在这儿接。
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { raf } from '../../core/raf.js';
import { interval, timeout } from '../../core/timers.js';
import { showBanner } from '../../core/util.js';
import { _HG, _hgModelName } from '../base.js';
import { setAgentLiveSink, agentLiveTo } from '../agentslot.js';
import { _hgCtxKey } from '../fx.js';
import { paintSessionState, paintUsage } from '../v4paint.js';
import { agentLive } from './agtlive.js';
import { finalAgents } from './agentfile.js';
import { convModel } from './convmodel.js';
import { createNav } from './railmodel.js';
import { quietKey } from './toolmeta.js';
import { turnNode, where } from './reading.js';
import { NOTIFY_GRACE_MS, createSubShape, emptyNote, liveLine, watchStep } from './subshape.js';
import { histOpen, segOpen, viewMem } from './viewmem.js';
import { durationText } from './text.js';
import { FlowApp } from './conv.js';
import { AT_BOTTOM_PX, createFollow } from './follow.js';
import { createPress } from './press.js';

const TICK_MS = 60000;         // 隔一会儿看一眼日期：过了午夜，做完的回合上的时刻要改写成「昨天」
const WATCH_MS = 1000;         // 子窗格的看门狗每秒看一眼

/** 建视图：store 是投影仓库，host 是消息区（滚动容器），hooks 是会话页的入口。opt.sub 给了就是子代理窗格
 *  （{ agent, type, label, desc }）。返回 { toBottom, close, notify, note, reveal }。 */
export function mountConversation(store, host, hooks, opt) {
  const sub = (opt && opt.sub) || null;
  // 子窗格的记忆按窗格自己记：它的会话号与主会话是同一个，按会话号记会串
  const vm = viewMem(sub ? store.topic : store.sid);
  const shape = sub ? createSubShape({
    // 来向消息被子投影里的那一行换掉了：告诉会话页销账（消息记在它的账上，见 flow/notelog.js）
    onTaken: (text) => callHook(hooks.noteTaken, sub.agent, text),
  }) : null;
  const model = convModel(store, shape ? { shape } : undefined);
  const agents = agentLive();
  const ac = new AbortController();
  const signal = ac.signal;
  // 跟着底部走的状态由这一层自己掌握（只认用户输入与位置真的往上挪，见 follow.js），变了写回会话页公共的粘底标志；
  // 贴底也走它：贴底、跟随、粘底标志这三样入口由这一层给（会话页传进来的入口里没有它们）——会话页那个「粘着才滚」的
  // 公共函数在跟随还没建立的那一拍不滚。子窗格没有那个标志
  const follow = createFollow(host, sub ? () => {} : (on) => { _HG.stickBtm = on; }, signal);
  // 用户点开的按钮按在原位（见 press.js）：量尺寸、写滚动位置归它，跟着还是撒手经上面的 follow
  const press = createPress(host, follow.set, AT_BOTTOM_PX);
  const flowHooks = Object.assign({}, hooks, {
    scrollBottom: follow.toBottom, following: follow.is, follow: follow.set,
    press: press.press, pressed: press.pressed,
  });
  // 容器里还有页面骨架 React 画的欢迎页与系统卡（page/frame.jsx 的 FlowExtras）：只摘上一次会话流自己挂的
  // .fl-root——上一个会话的内容不留在这里冒充这一个（新根的「加载中」盖住整个会话流）
  const prevRoot = host.querySelector('.fl-root');
  if (prevRoot) prevRoot.remove();
  const el = document.createElement('div');
  el.className = 'fl-root';
  host.appendChild(el);
  const root = createRoot(el);
  const nav = createNav();
  root.render(createElement(FlowApp, { ctx: {
    model, vm, agents, hooks: flowHooks, signal, nav, sub,
    scrollEl: host,
    still: !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches),
  } }));
  const side = sub
    ? createSubSide({ store, model, shape, agent: sub.agent, hooks, signal })
    : createMainSide({ store, model, hooks, signal, agents });
  // 右侧面板点了某一行：把它所在的「已工作」、过程段、查阅组逐层摊开（全走视图记忆的写口），
  // 回合还没挂到页面上就照导轨同款跳过去，等那一行落到页面上再居中、闪一下。行不在手里（更早的页还没取回）返回 false
  function reveal(rowId) {
    const id = Number(rowId) || 0;
    if (!id) return false;
    const units = (model.get() && model.get().units) || [];
    const unit = units.find((x) => (x.rows || []).some((r) => r.rowId === id));
    if (!unit) return false;
    if (!histOpen(vm.mem, unit, !!sub)) vm.toggle('hist', unit.key);
    let target = id;                         // 真要去落到的那一行：查阅组里被同键去重掉的行改落到那组的第一条上
    for (const it of unit.items || []) {
      if (it.type === 'work') {
        if (!(it.rows || []).some((r) => r.rowId === id)) continue;
        if (!segOpen(vm.mem, it)) vm.toggle('open', it.key);
        for (const g of it.items || []) {
          if (g.type !== 'group') continue;
          const mine = (g.rows || []).find((x) => x.row && x.row.rowId === id);
          if (!mine) continue;
          if (!vm.mem.groups.has(g.key)) vm.flip('groups', g.key);
          const qk = quietKey(mine.row.tool, mine.row.input);
          const rep = g.rows.find((x) => x.row && quietKey(x.row.tool, x.row.input) === qk);
          if (rep && rep.row && rep.row.rowId) target = rep.row.rowId;
          break;
        }
        break;
      }
    }
    // 不预先把「跟底」关掉：真要离开底部时 jump（它的 follow(false)）或滚动事件自己会关；行就在屏上不滚时照旧跟底
    const api = nav.get();
    const col = () => host.querySelector('.fl-col');
    const jumped = !!(api && !(col() && turnNode(col(), unit.key)) && api.jump({ key: unit.key, bottom: false }));
    const sel = '[data-row="r' + target + '"]';
    let frames = 0, calm = 0, lastTop = 0;
    raf(function step() {
      frames++;
      const node = host.querySelector(sel);
      if (node) {
        const top = host.scrollTop;
        if (!jumped || (calm >= 3 && Math.abs(top - lastTop) <= 1)) {
          node.scrollIntoView({ block: 'center', behavior: 'smooth' });
          // 重闪：先摘属性再写（只换值不重启 CSS 动画），上一次还没到点的摘除定时器作废
          if (node.__flFlashT) clearTimeout(node.__flFlashT);
          node.removeAttribute('data-fl-flash');
          void node.offsetWidth;
          node.setAttribute('data-fl-flash', String(Date.now()));
          node.__flFlashT = timeout(() => { try { node.removeAttribute('data-fl-flash'); } catch (e) {} node.__flFlashT = 0; }, 1600, signal);
          return;
        }
        calm = Math.abs(top - lastTop) <= 1 ? calm + 1 : 0;
        lastTop = top;
      }
      if (frames < 180) raf(step, signal);
    }, signal);
    return true;
  }
  return {
    // 会话页别处要滚到底经这里（harness/scrollbtm.js 找的就是它）：贴底只有会话流做
    toBottom: follow.toBottom,
    /** 切走或关库：先量下这个视图读在哪儿（这一刻内容还在页面上，量得到），再拆。 */
    close() {
      vm.mem.read = where(host, host.querySelector('.fl-col'));
      ac.abort();                    // 定时器、帧、监听随销毁信号停
      side.close();
      model.dispose();
      try { root.unmount(); } finally { el.remove(); }   // 自己那一个 .fl-root 随手摘掉（unmount 抛了也摘；容器里别的东西是页面骨架的，不碰）
    },
    /** 主窗说这个子代理结束了（只有子窗格有；会话流上是 null）。 */
    notify: side.notify,
    /** 主窗说主代理给这个子代理发了一条消息：窗格里立刻显示它、开新的一轮（只有子窗格有；会话流上是 null）。 */
    note: side.note,
    /** 右侧面板点活动行 / 待办行：摊开折叠、跳到那一回合并居中闪一下。行不在手里返回 false。 */
    reveal,
  };
}

/** 会话流这一侧的接线：投影的帧到了，会话状态怎么画交给会话页（v4paint），子代理的起跑与终态交给会话页的入口
 *  （hooks.agentRunning / agentFinal）落档案；会话页别处的派生账（最近工具、回合历史、待办清单、回放档）与会话
 *  结束、被打断时的收场也经 hooks 交给会话页。o：{ store, model, hooks, signal, agents }。返回 { close }。 */
export function createMainSide(o) {
  const paintMem = { lastBusy: undefined };      // 忙闲只在变化时下发
  setAgentLiveSink((pid, txt) => o.agents.put(pid, txt));
  const unsub = o.store.subscribe(onFrame);
  // 档案整份换过之后（注册表同步、回合收尾）重新对一遍：哪些子代理已经结束，投影里还说是运行中的行不再转
  const unwatch = callHook(o.hooks.watchFiles, syncSettled);
  interval(() => o.model.tick(), TICK_MS, o.signal);
  const onCompact = compactPaint(o.model, o.signal);
  let firstRow = Infinity;       // 手里这一份投影的第一行：往前取页接上来时，认哪些是新来的

  // 会话状态怎么画不归会话流（v4paint 只读投影、改会话页的公共状态）；压缩提示在流里怎么画才是这里的事
  function onFrame(ev) {
    if (ev.kind === 'snapshot') {
      const rows = (ev.snap && ev.snap.rows) || [];
      const state = (ev.snap && ev.snap.state) || {};
      paintUsage(o.store, state, false);
      paintSessionState(o.store, state, true, paintMem, onCompact);
      // 这条会话已经有内容，就不是可以随手丢弃的新会话：权限 / 思考档 chip 里「新会话才生效」的那个分支靠它判断
      if (o.model.get().units.length) _HG.dirty = true;
      // 会话号用 store 自己记的，不读 _HG.sid：冷连接的本地垫片在 connect() 里同步到达，那时调用方还没换过去
      callHook(o.hooks.regSync, o.store.sid);
      // 快照里带着的派生账（待办清单、子代理的回放档）：快照是这一刻的全貌，整份换
      callHook(o.hooks.replay, rows, false);
      firstRow = rows.length ? rows[0].rowId : Infinity;
      // 还在跑的子代理补建档案：切回一个没跑完的会话，胶囊和窗格 tab 才知道有子代理在跑
      for (const row of rows) {
        if (row.kind === 'subagent' && row.status === 'running') callHook(o.hooks.agentRunning, row);
      }
      syncSettled();
      return;
    }
    if (ev.kind === 'older') {
      // 往前取到的一页接在了最前面：只把新来的行并进派生账
      const rows = (ev.snap && ev.snap.rows) || [];
      const added = rows.filter((r) => r.rowId < firstRow);
      firstRow = added.length ? added[0].rowId : firstRow;
      if (added.length) callHook(o.hooks.replay, added, true);
      return;
    }
    if (ev.kind !== 'deltas') return;
    for (const d of ev.deltas || []) {
      if (d.op === 'state.updated') {
        paintUsage(o.store, d.patch || {}, false);
        paintSessionState(o.store, d.patch || {}, false, paintMem, onCompact);
        continue;
      }
      handOver(d);
    }
  }

  // 一条增量里会话页别处要跟着动的：子代理的档案、工具的起跑与收尾、AI 刚更新的待办清单、回合的收尾、会话结束或
  // 被打断时的收场。怎么画在流里不归这儿
  function handOver(d) {
    const row = (d.op === 'row.appended' || d.op === 'row.upserted') && d.row;
    if (!row) return;
    if (row.kind === 'subagent') {
      // 起跑的帧（含代理号后到、整行重发的）交给会话页；终态另算
      if (row.status === 'running') { callHook(o.hooks.agentRunning, row); return; }
      // 终态：档案落定、tab 停转、通知它的窗格（子投影的尾段丢了的话窗格永远显示在跑）
      const finals = finalAgents([d]);
      if (finals.length) callHook(o.hooks.agentFinal, finals[0]);
      return;
    }
    if (row.kind === 'tool_call') {
      // 待办清单跟着最新的一条走：这一行就是 AI 刚更新的那一份
      if (row.tool === 'TodoWrite' && row.input && Array.isArray(row.input.todos)) callHook(o.hooks.todoList, row.input.todos, row.rowId);
      if (d.op === 'row.appended' && row.status === 'running') callHook(o.hooks.toolOpened, row);
      else if (d.op === 'row.upserted' && row.status && row.status !== 'running') callHook(o.hooks.toolClosed, row);
      return;
    }
    if (d.op === 'row.appended' && row.kind === 'marker'
        && (row.mkind === 'exit' || row.mkind === 'interrupted')) {
      // 会话结束或被打断：没答的提问、还在跑的子代理、忙闲，都由会话页收场
      callHook(o.hooks.turnAbort, row);
      syncSettled();
    } else if (d.op === 'row.upserted' && row.kind === 'turn_header' && row.state && row.state !== 'running') {
      callHook(o.hooks.turnEnd, row, (o.store.snap && o.store.snap.rows) || []);
    }
  }

  // 档案里已经结束的子代理，按会话页给的表对到实况那份登记上（见 agtlive.js）
  function syncSettled() {
    const table = callHook(o.hooks.agentSettled);
    o.agents.settleAll(table && typeof table === 'object' ? table : null);
  }

  return {
    notify: null,
    note: null,
    close() {
      unsub();
      setAgentLiveSink(null);
      if (typeof unwatch === 'function') unwatch();
    },
  };
}

// 压缩中的那几个公共状态（哪个会话在压、起点、规模、压缩结束后接力「先压缩再切」）照公共的做法置；
// 流里的那一条提示由展示模型仓库报给视图。返回的是交给 v4paint 的那一个回调：onCompact(active, t0, failed)，
// failed = 这一拍是没压成的收尾
export function compactPaint(model, signal) {
  return function onCompact(active, t0, failed) {
    if (active) {
      _HG.compacting = true;
      _HG.compactSid = _HG.sid;
      _HG.compactT0 = t0 || Date.now();
      try {
        _HG.compactUsed = (JSON.parse(localStorage.getItem(_hgCtxKey(_HG.sid) || 'null') || 'null') || {}).used || 0;
      } catch (e) { _HG.compactUsed = 0; }
    } else if (_HG.compacting) {
      const used = _HG.compactT0 ? durationText(Date.now() - _HG.compactT0) : '';
      _HG.compacting = false;
      _HG.compactSid = null;
      // 没压成（上下文没换）：不报「完成」，也不在这里接力「先压缩再切」——切过去照样放不进。没压成的
      // 那一句由会话流里跟着的系统行说；等着的那个回调留给忙闲落下的那一刻，由它给出如实的失败提示
      if (!failed) {
        showBanner('上下文压缩完成 · 用时 ' + used, 3000);
        // 「先压缩再切」的延迟切换别只在忙闲落下的那一刻被取走：忙闲边沿丢一次就永远不再重试，
        // 压缩结束是同一件事的第二个观测点，空闲着就接力（仍忙的留给忙闲去消费）
        if (_HG.onIdle) {
          timeout(() => {
            if (_HG.onIdle && !_HG.busy) {
              const idle = _HG.onIdle;
              _HG.onIdle = null;
              idle();
            }
          }, 300, signal);
        }
      }
    }
    model.setCompact(!!active, _HG.compactT0, _HG.compactUsed);
  };
}

/** 子窗格这一侧的接线：主窗里这个子代理那一行的实况、实跑的模型回写档案、空窗格的一句说明、看门狗、主窗告知的
 *  终态与来向消息。o：{ store, model, shape, agent, hooks, signal }，另有 grace（主窗告知终态后等多久，毫秒）与 watchMs（看门狗
 *  的周期）两项不给就用产品里的值。返回 { close, notify }。 */
export function createSubSide(o) {
  const now = o.now || Date.now;
  const book = { lastRowAt: 0, emptyAt: 0 };     // 看门狗的账（毫秒；0 = 没有这一笔）
  let waiting = false;                            // 主窗说它结束了，还在等子投影自己的尾段
  const unsub = o.store.subscribe(onFrame);
  interval(watch, o.watchMs || WATCH_MS, o.signal);

  // 过程一行都没有的时候，窗格里写一句说明；有行了就摘掉
  function setEmpty(empty, state) {
    if (empty === !!book.emptyAt) return;
    book.emptyAt = empty ? now() : 0;
    o.shape.setNote(empty ? emptyNote(state, o.hooks.agentInfo ? o.hooks.agentInfo(o.agent) : null) : '');
    o.model.reshape();
  }

  // 行上带着实跑的模型：写回档案（窗格 tab 的角标、目录读它）。写回的是模型名本身——读会话库
  // 补回来的行上还带着供应方标识（规则在 base.js）
  function learn(row) {
    if (row.model && o.hooks.agentModel) o.hooks.agentModel(o.agent, _hgModelName(row.model));
  }

  function onFrame(ev) {
    if (ev.kind === 'snapshot') {
      const rows = (ev.snap && ev.snap.rows) || [];
      setEmpty(!rows.length, (ev.snap && ev.snap.state) || {});
      book.lastRowAt = now();
      for (const row of rows) learn(row);
      return;
    }
    if (ev.kind !== 'deltas') return;
    let lived = '';
    for (const d of ev.deltas || []) {
      if (d.op !== 'row.appended' || !d.row) continue;
      book.lastRowAt = now();
      const line = liveLine(d.row);
      if (line) lived = line;
      learn(d.row);
    }
    if (book.emptyAt) setEmpty(false, {});
    // 实况交给主窗里这个子代理的那一行（用户铁律「子代理后台还在运行，无条件要能够同步」）：同一拍里最后一条说了算
    if (lived) agentLiveTo(o.agent, lived);
  }

  // 运行中太久没有新行、连心跳都停了，或者空窗格太久还是空的：重拿一份权威快照（连接已关、转后台时它自己不重连）
  function watch() {
    const units = o.model.get().units || [];
    const last = units[units.length - 1];
    const snap = o.store.snap || {};
    const act = watchStep(book, {
      rows: !!(snap.rows && snap.rows.length),
      running: !!(last && last.running),
      frameAt: o.store._lastFrameAt || 0,
      now: now(),
    });
    if (act === 'count') book.lastRowAt = now();
    else if (act === 'dead') { book.lastRowAt = now(); o.store.realign(); }
    else if (act === 'empty') { book.emptyAt = 0; o.store.realign(); }
  }

  function notify(err, summary, stopped) {
    if (waiting) return;
    waiting = true;
    // 主窗的终态常先于子投影的尾段到：等一会儿让尾段自己收口，等不到才按主窗说的定
    timeout(() => {
      waiting = false;
      const st = (o.model.get() || {}).state || {};
      // 子投影已经自己定了就不动它。翻译层也有同一道判断（它以子投影为准），这里再拦一次只为省一趟重算
      if (st.done) return;
      o.shape.settle(err, summary, stopped);
      o.model.reshape();
    }, o.grace || NOTIFY_GRACE_MS, o.signal);
  }

  // 主窗说主代理给这个子代理发了一条消息：翻译层记下，照此刻的投影重算——新的一轮在跑
  function note(text) {
    if (o.shape.incoming(text, now())) o.model.reshape();
  }

  return { notify, note, close: unsub };
}

// 钩子是外面会话页的入口：它们抛错不许拖垮这一层，报到控制台就够。返回钩子给的（没有钩子、或者它抛了，是 undefined）
function callHook(fn, arg, arg2) {
  if (!fn) return undefined;
  try { return fn(arg, arg2); }
  catch (e) { console.error('[flow] 钩子出错', e); }
}
