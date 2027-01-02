// 会话流的虚拟列表：一轮一个单元，只把视口上下各两轮挂在页面上，其余的按量过的高度占位。最后一轮不进列表、
// 常驻文档流（照 ZCode）：它在跑的时候正文一拍拍长高，放在按高度占位的行里，底部会来回跳。
//
// 滚动容器是会话页自己的那一个（在 React 树外面，宿主交在 ctx.scrollEl 上——不从会话页的入口上取：主窗的入口里
// 有它、子窗格的入口里没有）：粘底标志、贴底都是会话页公共的（hooks.following /
// hooks.scrollBottom / hooks.follow），这里只管七件事——离顶不远就往前取页；前插之后把读着的位置按住；
// 切回来回到上次读到的地方；最后一轮长高时跟着贴底；挂着的行变了高度当场重排；用户点开的按钮按在原位
// （hooks.press / hooks.pressed，见 press.js 与 PressKeeper）；给导轨「跳到某个回合」与「视口在哪个回合」（见 useNav）。
import { useCallback, useContext, useEffect, useLayoutEffect, useReducer, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { elementScroll, useVirtualizer } from '@tanstack/react-virtual';
import { raf, rafSlot } from '../../core/raf.js';
import { applySizes, measureItem, remember, seekTo, sizeEstimate, sizeFor, startOffset } from './measure.js';
import { durationText } from './text.js';
import { FlowCtx, Icon, useNow, useSource } from './bits.js';
import { back, turnNode } from './reading.js';
import { AT_BOTTOM_PX } from './follow.js';
import { RAIL_ACTIVE_PX, jumpStep, startJump } from './railmodel.js';
import { Loading } from './loading.js';
import { landingStep, startLanding } from './landing.js';
import { gapFillDue, holdForResize, nearGap, olderWanted, prependShift } from './scrolling.js';
import { Turn } from './turn.js';

const OVERSCAN = 2;             // 视口上下各多挂几轮（再多会把缓冲放大成几十屏的排版）
const ACTIVE_MS = 420;          // 提交之后逐帧重量这么久：盖过过程段展开的高度过渡
const QUIET_FRAMES = 6;         // 连着这么多帧没一行变高度就停手
const MIN_HEIGHT = 72;          // 连视口都还量不出来时按这个估

export function Timeline() {
  const { model, vm, hooks, signal, nav, scrollEl } = useContext(FlowCtx);
  // 订的是结构那一份：逐字帧到来时它不换，时间线一次都不重画（只有正在流出的那几行自己订逐字的拍数）
  const snap = useSource(model.view);
  const units = snap.units;
  const last = units[units.length - 1];       // 最后一轮：常驻文档流
  const hist = units.slice(0, -1);            // 进虚拟列表的
  const heights = vm.mem.heights;
  const colRef = useRef(null);
  const vlistRef = useRef(null);
  const tailRef = useRef(null);
  // 提交之后才更新：渲染可能被丢弃，等帧之后才跑的那段（回到读到的地方）要找的是已经画上去的那一份
  const histRef = useRef(hist);
  const snapRef = useRef(snap);
  useLayoutEffect(() => { histRef.current = hist; snapRef.current = snap; });
  // 没量过的回合按行数估（见 measure.js 的 sizeEstimate）；最小是连视口都还量不出来时的那个底
  const minH = scrollEl.clientHeight || MIN_HEIGHT;
  const sizeOf = sizeEstimate(heights, units, minH, vm.mem.est);
  const [start] = useState(() => startOffset(units, heights, vm.mem.read, sizeOf));
  const getScrollElement = useCallback(() => scrollEl, [scrollEl]);
  // 下面两个在渲染的中途就被虚拟器调用：要用这一趟渲染自己的那一份，序号才与它拿到的个数同源。读上一次提交的
  // 那一份的话，前面刚插进更早的回合、序号全变了的那一拍，高度会按错的回合存取
  const getItemKey = useCallback((i) => { const u = hist[i]; return u ? u.key : i; }, [hist]);
  const estimateSize = useCallback((i) => (hist[i] ? sizeOf(hist[i]) : minH), [hist, sizeOf, minH]);
  // 回合号从节点身上读（见 measure.js），不看序号。量出来是零的那一下交回虚拟器此刻排的高度（见 sizeFor）：面板
  // 藏起来的那一拍虚拟器会来问，照实答零它就记下零
  const measureElement = useCallback((el, _entry, inst) =>
    sizeFor(el, measureItem(el, heights), inst ? inst.getMeasurements() : null), [heights]);
  // 虚拟器因某一行量出新高要补滚动位置时，原先从它自己记的滚动位置补——那个位置只靠滚动事件更新，脚本刚改过位置、
  // 滚动事件还没派发的那一拍它还没跟上，会把刚滚的量盖掉（贴底、导轨跳转的校准、回到读到的地方都撞得上）。
  // 要不要补还是它来问（下面那个函数）；写进来的时候改成从此刻真实的滚动位置补这一次的增量
  const adj = useRef(null);
  const scrollToFn = useCallback((offset, opts, instance) => {
    if (adj.current === null || !opts || opts.adjustments === undefined) return elementScroll(offset, opts, instance);
    scrollEl.scrollTop += adj.current;
    adj.current = null;
  }, [scrollEl]);
  const virtualizer = useVirtualizer({
    count: hist.length, getScrollElement, estimateSize, overscan: OVERSCAN, getItemKey, measureElement,
    initialOffset: start, scrollToFn,
  });
  virtualizer.shouldAdjustScrollPositionOnItemSizeChange = (item, delta) => {
    // 两个位置都现量：拿虚拟器自己记的滚动位置来比的话，跳转刚改过位置的那一拍它还没跟上，视口会被拽回原处。
    // 行尾取长高之前的（减掉这次长高的量）。那一行已经不在页面上了才退回按虚拟器记的坐标比
    const el = colRef.current ? itemOf(colRef.current, item.key) : null;
    const end = el ? el.getBoundingClientRect().bottom - delta : item.end;
    const viewTop = el ? scrollEl.getBoundingClientRect().top + scrollEl.clientTop : (virtualizer.scrollOffset ?? scrollEl.scrollTop);
    adj.current = holdForResize(end, viewTop, hooks.following()) ? delta : null;
    return adj.current !== null;
  };
  const land = useLand({ snap, units, model, vm, hooks, virtualizer, scrollEl, histRef, colRef, signal });
  useOlder({ scrollEl, snapRef, model, signal, snap, virtualizer, histRef });
  const resized = useResize({ colRef, virtualizer, heights, hooks, vlistRef });
  useAnchor({ snap, virtualizer, scrollEl, landed: land.landed, hooks, histRef });
  useTail({ el: tailRef, last, heights, hooks, signal });
  useStick({ snap, landed: land.landed, hooks });
  useNav({ nav, virtualizer, scrollEl, hooks, histRef, snapRef, colRef, signal, heights });

  const rows = virtualizer.getVirtualItems();
  const total = virtualizer.getTotalSize();
  // 回到上次读到的地方要先把那一页取回来：这期间不画列表，只留一句——列表的高度照占着，位置不会跳
  const olderBar = snap.older && snap.loading && !land.seeking;
  return (
    <div className={land.seeking ? 'fl-col fl-waiting' : 'fl-col'} ref={colRef}>
      {olderBar ? <div className="fl-more loading fl-older">正在加载更早的内容…</div> : null}
      {land.seeking ? <Loading text="正在回到上次读到的地方…" /> : null}
      <div className="fl-vlist" ref={vlistRef} style={{ height: total }}>
        {rows.map((v) => {
          const u = hist[v.index];
          if (!u) return null;
          return (
            <div key={u.key + ':' + snap.epoch} data-index={v.index} data-key={u.key} ref={virtualizer.measureElement}
                 className="fl-vitem" style={{ transform: `translateY(${v.start}px)` }}>
              <Turn unit={u} afterLoose={v.index > 0 && hist[v.index - 1].loose} />
            </div>
          );
        })}
      </div>
      {last ? (
        <div className="fl-vtail" ref={tailRef}>
          <Turn key={last.key + ':' + snap.epoch} unit={last}
                afterLoose={hist.length > 0 && hist[hist.length - 1].loose} />
        </div>
      ) : null}
      {snap.compact ? <CompactRow compact={snap.compact} /> : null}
      <PressKeeper poked={resized} />
      <TailStick />
    </div>
  );
}

// 时间线每提交一次就贴一回：粘着底的话这一拍提交完就贴底——贴在绘制之前，这一帧画出来的就是贴着底的；等尺寸观察器
// 报了再贴，贴底落在帧的渲染步骤里，那一帧开头量到的还是没贴的（逐字的一拍到达时离底几十像素）。切回标签页时时间线
// 因容器尺寸变了重画，也经这里，与列尾尺寸观察器里的那一手互为备份（见 useTail）。它自己什么都不画，订着逐字的拍数
// 只为跟着它重画
function TailStick() {
  const { model, hooks } = useContext(FlowCtx);
  useSource(model.live);
  useLayoutEffect(() => { if (hooks.following()) hooks.scrollBottom(false); });
  return null;
}

// 用户点开的那颗按钮按在原位（见 press.js）：视图记忆一变（点开、收起）就在提交之后按一回。它自己什么都不画，只为了
// 跟着视图记忆走一趟——时间线订的是结构那一份，点开不重画它，按住的事不能挂在时间线自己的提交后面。先把挂着的行
// 当场重量（长出来的高度不等帧的渲染步骤里的观察器，列表总高同步就位），再按
function PressKeeper({ poked }) {
  const { vm, hooks } = useContext(FlowCtx);
  useSource(vm.version);
  useLayoutEffect(() => { poked(); hooks.pressed(); });
  return null;
}

// 头一份快照落定，停在哪儿：上次从这个会话切走时读在别处就回到那儿，否则贴底。回不去（那个回合已经没了、页一直
// 取不到）才贴底。每一步做什么在 landing.js：回到那儿之前列表先不画（seeking，见 Timeline）；还没回去完用户自己
// 就动了，停在他动到的地方。之后用户翻到哪儿是用户的，不再替他回去
function useLand(o) {
  const landed = useRef(false);
  const back_ = useRef(null);         // 回到读到的位置这件事：没在做就是 null
  const queued = useRef(false);
  const [seeking, setSeeking] = useState(false);
  const [landing, setLanding] = useState(false);
  const finish = () => { back_.current = null; setLanding(false); setSeeking(false); };
  // 对一遍：那个回合挂着就摆过去，再照这一步的决定做
  const step = () => {
    const st = back_.current;
    if (!st) return;
    const col = o.colRef.current;
    const key = st.pos.key;
    const mounted = !!col && !!turnNode(col, key);
    const rest = mounted ? back(o.scrollEl, col, st.pos) : 0;
    const d = landingStep(st, {
      has: o.units.some((u) => u.key === key), older: o.snap.older, loading: o.snap.loading, mounted, rest,
      firstRowId: o.snap.firstRowId, now: performance.now(),
    });
    if (d.act === 'bottom') o.hooks.scrollBottom(true);
    else if (d.act === 'older') {
      // 读在老位置：刻度（服务端的回合清单）里有它就直达取回包含它的那一页，任何距离一次往返；没有刻度才一页页往前翻
      const ts = o.model.ticks && o.model.ticks.get ? o.model.ticks.get() : [];
      const t = ts.find((x) => x.key === key);
      if (t && o.model.jumpTo) o.model.jumpTo(t.at); else o.model.loadOlder();
    }
    else if (d.act === 'scroll') {
      // 滚到它那儿让它挂上。位置是按估高算的（它上头的回合多半还没量过），挂上之后下一帧再对
      const i = o.histRef.current.findIndex((u) => u.key === key);
      const at = i >= 0 ? o.virtualizer.getOffsetForIndex(i, 'start') : null;
      if (at) o.virtualizer.scrollToOffset(at[0] - st.pos.off);
    }
    if (d.done) { finish(); return; }
    setLanding(true);
    setSeeking(!st.placed);
  };
  // 没回去完的每帧再对一遍：挂上要等一帧，往前补页也会把位置挪了
  const kick = () => {
    if (!back_.current || queued.current) return;
    queued.current = true;
    raf(() => {
      queued.current = false;
      if (!back_.current) return;
      step();
      kick();
    }, o.signal);
  };
  useLayoutEffect(() => {
    // 这一份快照换掉的是带着缺口的直达页（同页重订阅只拿到尾窗；垫片存不下整份退到尾窗时也一样）：把原来那一页
    // 直达取回来。取到之后仓库把它清掉，不重发；取页在途时也不重发；取不回来时仓库计数、最多再要一次
    if (o.snap.jumpBack && !o.snap.loading && o.model.jumpTo) o.model.jumpTo(o.snap.jumpBack);
    if (o.snap.hasSnap && !landed.current) {
      landed.current = true;
      const pos = o.vm.mem.read;
      o.vm.mem.read = null;
      if (!pos) { o.hooks.scrollBottom(true); return; }
      back_.current = startLanding(pos);
      // 回到中间：之后的帧不许再拽底（真停在底上的，滚动监听会把粘底改回来）
      o.hooks.follow(false);
    }
    // 结构变了（换了一份快照、更早的页接上了）也走到这儿：那个回合可能被换掉了、也可能刚被带回来
    if (!back_.current) return;
    step();
    kick();
  }, [o.snap.hasSnap, o.snap.units, o.snap.loading, o.snap.jumpBack, o.model]);
  // 还在回去的路上用户自己动了：不替他回，停在他动到的地方
  useEffect(() => {
    if (!landing) return undefined;
    const ac = new AbortController();
    const giveUp = () => finish();
    for (const t of ['wheel', 'touchmove', 'pointerdown', 'keydown']) {
      o.scrollEl.addEventListener(t, giveUp, { signal: ac.signal, passive: true });
    }
    return () => ac.abort();
  }, [landing, o.scrollEl]);
  return { landed, seeking };
}

// 导轨要的两样能力：跳到 railTarget 给的那儿（回合的顶边落在视口顶上；最后一轮是贴底）、视口现在在哪个回合。
// 交给导轨的是 { jump, where }，挂上才有。每一跳都作废上一跳还在跑的校准：连点两枚时后一跳落它自己的地方。
//
// 跳转先按虚拟器知道的排位滚过去（没量过的回合按行数估高排，位置未必准），滚到它附近它才挂上、量出真高——所以落点要校准：
// 它没挂上时每帧照挂着的离它最近的那个回合估它在哪儿、往那儿逼近；挂上了每帧量它的顶边离视口顶多远、摆过去，
// 连着几帧不偏才算完（每一步做什么见 railmodel 的 jumpStep）。用户在这期间自己
// 动了就不替他校准。即时跳、不做平滑：十来万像素的会话平滑滚过去又慢、落点还要等滚动停了才校准（用户拍板「我只有
// 一个要求，跳转准确就行，怎么做你看着办」）。一次校准只认发起那一跳时的回合号：其间结构变了也不重头，量到哪儿
// 摆到哪儿。
/** 挂在页面上的那个回合的占位行，按回合号找。 */
function itemOf(col, key) {
  for (const n of col.querySelectorAll('.fl-vitem')) if (n.dataset.key === key) return n;
  return null;
}

/** 目标回合没挂在页面上：照挂着的离它最近的那个回合估它在哪儿，这一帧视口滚多少去逼近（见 measure 的 seekTo）。
 *  估不出来（一个挂着的回合都没有）给 0。 */
function seekStep(hist, virtualizer, heights, key, col, edge) {
  const i = hist.findIndex((u) => u.key === key);
  if (i < 0) return 0;
  let near = null;
  for (const v of virtualizer.getVirtualItems()) {
    if (!near || Math.abs(v.index - i) < Math.abs(near.index - i)) near = v;
  }
  const el = near ? itemOf(col, near.key) : null;
  if (!el) return 0;
  return seekTo(hist, heights, near.index, i, el.getBoundingClientRect().top - edge);
}

function useNav(o) {
  const [jumpKey, setJumpKey] = useState(null);     // 正在落定的那一跳（回合号）：有就挂着「用户动了就放手」的监听
  const jump = useCallback((t) => {
    if (!t) return false;
    const units = o.snapRef.current.units;
    const last = units.length - 1;
    if (t.bottom || (last >= 0 && t.key === units[last].key)) {
      setJumpKey(null);                      // 作废还在跑的校准，再贴底（贴底之后算跟着）
      o.hooks.scrollBottom();
      return true;
    }
    const i = units.findIndex((u) => u.key === t.key);
    if (i < 0) return false;
    o.hooks.follow(false);                   // 跳到中间：不再跟着底部走
    o.virtualizer.scrollToIndex(i, { align: 'start' });
    setJumpKey(t.key);
    return true;
  }, [o.snapRef, o.hooks, o.virtualizer]);
  // 为目标取历史的那段时间先别跟着底部走：页接上时列表总高变了，跟着的话会先贴到底、再从底下跳出去
  const stay = useCallback(() => o.hooks.follow(false), [o.hooks]);
  // 报的是那个回合第一行的行号：导轨的刻度是服务端给的清单，不认展示单元的序号
  const where = useCallback(() => {
    const units = o.snapRef.current.units;
    const firstOf = (u) => (u && u.rows && u.rows[0] ? u.rows[0].rowId : 0);
    const last = units[units.length - 1];
    const flow = o.scrollEl;
    if (!(flow.scrollHeight - flow.scrollTop - flow.clientHeight > AT_BOTTOM_PX)) return { at: firstOf(last), bottom: true };
    const top = flow.getBoundingClientRect().top + flow.clientTop + RAIL_ACTIVE_PX;
    const col = o.colRef.current;
    if (col) {
      for (const n of col.querySelectorAll('[data-turn]')) {
        if (n.getBoundingClientRect().bottom <= top) continue;
        const u = units.find((x) => x.key === n.dataset.turn);
        return { at: firstOf(u || last), bottom: false };
      }
    }
    return { at: firstOf(last), bottom: false };
  }, [o.snapRef, o.scrollEl, o.colRef]);
  useLayoutEffect(() => {
    o.nav.set({ jump, where, stay });
    return () => o.nav.set(null);
  }, [o.nav, jump, where, stay]);
  useEffect(() => {
    if (!jumpKey) return undefined;
    const flow = o.scrollEl;
    const col = o.colRef.current;
    const types = ['wheel', 'touchmove', 'pointerdown', 'keydown'];
    let live = true;
    const giveUp = () => { live = false; setJumpKey(null); };
    for (const t of types) flow.addEventListener(t, giveUp, { passive: true });
    const st = startJump(jumpKey);           // 进度跨帧记着：连着几帧不偏才算落定，没进展才放手
    raf(function step() {
      if (!live) return;
      const edge = flow.getBoundingClientRect().top + flow.clientTop;
      const node = col ? turnNode(col, jumpKey) : null;
      const rest = node ? node.getBoundingClientRect().top - edge : 0;
      const seek = node || !col ? 0 : seekStep(o.histRef.current, o.virtualizer, o.heights, jumpKey, col, edge);
      const d = jumpStep(st, { mounted: !!node, rest, seek, loading: o.snapRef.current.loading, now: performance.now() });
      if (d.act === 'place') flow.scrollTop += rest;
      else if (d.act === 'seek') flow.scrollTop += seek;
      if (d.done) { giveUp(); return; }
      raf(step, o.signal);
    }, o.signal);
    return () => {
      live = false;
      for (const t of types) flow.removeEventListener(t, giveUp);
    };
  }, [jumpKey]);
  return jumpKey;
}

// 离顶不远就往前取一页：滚动时看（一帧合一次），内容变了也看一次（刚打开、上一页刚接上）
// 视口下方快进视口的缺口（直达取页留下的，见 v4store 的 loadPage）：有就取靠右的一页接上——页插在视口之外，
// 读着的内容不动；条进了视口就不自动填，要填点它。缺口单元在虚拟列表里的位置按虚拟器此刻的排位算；
// 哪一道算「快进了」、同一道不连着填，见 scrolling.js 的 nearGap / gapFillDue
function useOlder(o) {
  const filled = useRef({ after: 0, scrolled: true });
  const maybe = useCallback(() => {
    const s = o.snapRef.current;
    if (s.loading) return;
    if (olderWanted(o.scrollEl.scrollTop, o.scrollEl.clientHeight, s.older, s.loading)) { o.model.loadOlder(); return; }
    const atOf = (i) => o.virtualizer.getOffsetForIndex(i, 'start');
    const gap = nearGap(o.histRef.current, atOf, o.scrollEl.scrollTop, o.scrollEl.clientHeight);
    if (!gapFillDue(gap, filled.current)) return;
    filled.current = { after: gap.after, scrolled: false };
    o.model.fillGap(gap.before);   // 发起就落账（不等于填完）：失败后若不落账，缺口还在时每个无关
                                   // 变化（流式落账、别的页收尾）都会驱动一次注定失败的重试；缺口条
                                   // 留着可点，用户滚一下就解锁再填
  }, [o.scrollEl, o.model, o.histRef, o.virtualizer]);
  useEffect(() => {
    const slot = rafSlot(maybe, o.signal);
    const onScroll = () => { filled.current.scrolled = true; slot.ask(); };
    o.scrollEl.addEventListener('scroll', onScroll, { signal: o.signal, passive: true });
    return () => slot.cancel();
  }, [o.scrollEl, maybe, o.signal]);
  useEffect(() => { maybe(); }, [maybe, o.snap.units, o.snap.loading]);
}

// 挂着的行内容变了高度（更早的页接上、过程段摊开），虚拟器要等帧的渲染步骤里尺寸观察器来报，收到也只是排队重画：
// 贴着底的那一拍列表总高还是旧的，视口停在内容的半截；不贴底时长出来的部分压在下一行上。这里让它在绘制之前就位——
// 提交之后当场重量（行里的内容是提交改的，这一下 React 当场重画）；之后的一小段时间每帧主动量（段展开的高度是过渡
// 出来的，一帧一帧在长，帧回调里量到的就是这一帧要画的）；观察器只当「有人在变」的信号，收到了把逐帧量续上
// （字体、图片加载这些不是提交改的，要等它报了才知道）。
// 观察器的回调里不动界面：在那里重画会挂上新行、新行又被观察，同一帧同一层的目标要通知第二次，浏览器报观察循环
//
// 重量出的高度必须不随重量本身变，两头都管：量的是布局高度，不是位移之后的盒子（见 measure.js 的 heightOf——占位行靠位移
// 排到位，位移之后的盒子在半像素上会来回跳）；挂着的回合里面不做屏外跳过排版（flow.css 里挂在页面上的回合那一段）——
// 屏外跳过的东西多高取决于视口挪到了哪儿。哪一个没管住都是量一次变一次，量与重画（这里的、虚拟器自己挂载时量的那一下）
// 在同一拍里一层层嵌下去，直到 React 放弃整棵树
function useResize(o) {
  const [, force] = useReducer((n) => n + 1, 0);
  const measure = useCallback(() => {
    const col = o.colRef.current;
    return col && col.isConnected ? applySizes(col.querySelectorAll('.fl-vitem'), o.heights, (i, h) => o.virtualizer.resizeItem(i, h)) : 0;
  }, [o.colRef, o.heights, o.virtualizer]);
  const wakeRef = useRef(() => {});
  useLayoutEffect(() => {
    const col = o.colRef.current;
    if (!col) return undefined;
    const seen = new Set();
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => wake());
    let until = 0;                 // 逐帧量到什么时候
    let quiet = QUIET_FRAMES;
    let busy = false;
    const watch = () => {
      if (!ro) return;
      for (const el of seen) if (!el.isConnected) { ro.unobserve(el); seen.delete(el); }
      for (const el of col.querySelectorAll('.fl-vitem')) {
        if (!seen.has(el)) { seen.add(el); ro.observe(el); }
      }
    };
    const tick = () => {
      busy = false;
      watch();
      let changed = 0;
      flushSync(() => { changed = measure(); if (changed) force(); });
      // 过渡是一帧一帧在长的：长在用户点开的那颗按钮上方时，每一帧都把它按回去（重画完列表总高才是新的，所以放在后面）
      o.hooks.pressed();
      quiet = changed ? 0 : quiet + 1;
      if (quiet < QUIET_FRAMES && performance.now() < until) { busy = true; raf(tick, o.signal); }
    };
    const wake = () => {
      until = Math.max(until, performance.now() + ACTIVE_MS);
      quiet = 0;
      if (busy) return;
      busy = true;
      raf(tick, o.signal);
    };
    wakeRef.current = wake;
    return () => { if (ro) ro.disconnect(); wakeRef.current = () => {}; };
  }, [o.colRef, o.signal]);
  // 每次提交之后：当场重量，再把逐帧量续上
  useLayoutEffect(() => { measure(); wakeRef.current(); });
  // 不是时间线的提交改的高度（用户点开一颗按钮：时间线不重画，上面那一下轮不到）从这里叫：当场重量，列表总高同步
  // 就位——不等重画，按住按钮要挪的滚动位置靠它才夹不到；再把逐帧量续上
  const poked = () => {
    if (!measure()) return;
    const box = o.vlistRef.current;
    if (box) box.style.height = o.virtualizer.getTotalSize() + 'px';
    wakeRef.current();
  };
  return poked;
}

// 每次提交之后看两件事，先分清是不是跟着底部走。跟着的时候列表总高一变就重新贴底——包括更早的页接到了的时候
// （前插也是总高在变）：先按住再贴底会有一拍停在半截。用户点开了一颗按钮的那一次不算：PressKeeper 在它之前已经把
// 跟随状态按「底部还在不在视口里」改对了。不跟着的时候：更早的页接到了（前插）滚动位置跟着挪，
// 读着的那一段不许跳，挪的量只是插进来的那一段（见 scrolling.js 的 prependShift）；没有前插、总高却变了（屏外的
// 回合量出真高、摊开收起）不动它，
// 视口上方那部分由虚拟器自己补
function useAnchor(o) {
  const prev = useRef(null);          // 上一次提交时头一个单元是哪一个、列表总高多少
  // 一个单元此刻排在列表里多高（量过的按量到的，没量的按估高）
  const atOf = useCallback((key) => {
    const i = o.histRef.current.findIndex((u) => u.key === key);
    const m = i >= 0 ? o.virtualizer.getMeasurements()[i] : null;
    return m ? m.start : null;
  }, [o.virtualizer]);
  useLayoutEffect(() => {
    const total = o.virtualizer.getTotalSize();
    const last = prev.current;
    prev.current = { first: o.snap.units[0] ? o.snap.units[0].key : null, total };
    if (!last || !o.landed.current) return;
    const moved = total !== last.total;
    if (o.hooks.following()) {
      if (moved) o.hooks.scrollBottom(false);
      return;
    }
    const shift = prependShift(last.first, o.snap.units, atOf);
    if (shift > 0) o.scrollEl.scrollTop += shift;
  });
}

// 最后一轮长高了、又不是提交改的（字体换上、图片到位、过程段展开的高度过渡一帧一帧在长）：粘着底的话当场贴底；
// 量出来的高度记下。提交改的那两种在提交里就贴了（新行、新回合见 useStick，逐字的一拍见 TailStick），这里兜的是
// 不经过提交的长高，只能放在尺寸观察器的回调里（帧的渲染步骤、绘制之前）。只改滚动位置、不改任何东西的尺寸，
// 不会把观察器再触发一次（量挂着的行是另一回事，见 useResize）。用户点开的那颗按钮还按着的时候不贴：按它（见 press.js）
// 面板藏起来（切到别的标签页）再露出来，列尾的尺寸从 0 变回来会再触发一次：跟着底部的贴回去，翻着历史的原地不动。
// 这一手不靠时间线重画，与重画之后贴底的 TailStick 互为备份（切回来贴底两手里有其一就够；逐字的那一帧只靠 TailStick）。
// 会话页那边不在切走时记「离底多远」、切回时强贴：藏起来的容器尺寸全是 0，那一刻读到的永远是「贴着底」，
// 翻着历史的会被拽到底
function useTail(o) {
  const key = o.last && o.last.key;
  useEffect(() => {
    const el = o.el.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver((entries) => {
      const box = entries[0] && entries[0].borderBoxSize && entries[0].borderBoxSize[0];
      const h = Math.round(box ? box.blockSize : el.getBoundingClientRect().height);
      if (key && h > 0) remember(o.heights, key, h);
      if (o.hooks.pressed()) return;
      if (o.hooks.following()) o.hooks.scrollBottom(false);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [key]);
}

// 新行、新回合到了：粘着底的话这一拍提交完就贴底（贴在绘制之前，同 TailStick）。头一份快照那一次不算——停在哪儿由
// 落定那段定
function useStick(o) {
  const first = useRef(true);
  useLayoutEffect(() => {
    if (first.current) { first.current = false; return; }
    if (o.landed.current && o.hooks.following()) o.hooks.scrollBottom(false);
  }, [o.snap.units]);
}

// 正在压缩上下文的提示：挂在列尾，计时每秒跳
function CompactRow({ compact }) {
  const { signal } = useContext(FlowCtx);
  const now = useNow(true, signal);
  const scale = compact.used ? ' · 压缩前约 ' + (compact.used / 1000).toFixed(0) + 'K tokens' : '';
  return (
    <div className="fl-mark warn fl-compact"><Icon n="warn" /><span>{'正在压缩上下文 · 已 ' + durationText(now - compact.t0) + scale}</span></div>
  );
}

