// 「回到最新」钮与「滚到底」收口：按钮从模板改由 React 画（composer/jumpbtm.jsx 的
// JumpBtm，滚动容器由宿主经属性交进来，几个滚动事件合成一帧量一次、卸载时监听摘掉）；会话页的回底收成一个
// 入口 harness/scrollbtm.js 的 toBottom(force)——贴底只有会话流做（convhost.js 在视图的返回对象里交出
// toBottom），force 无条件贴、否则只认会话流的跟随状态（_HG.stickBtm），「最多追 8 帧」的循环退役。
//
// 分四层测，每条带变异对照（把源码改坏一处再加载，对应断言必须红）：
//   · toBottom(force)：直接 import 真的 scrollbtm.js（它只依赖 base.js，顶层不碰界面），_HG 摆成各种状态
//   · JumpBtm 画法：渲染成 HTML 串（helpers/react-server.mjs，effects 不跑）；改坏 .jsx 走产品用的转译器
//   · 滚动监听（effect 这段没有 JSX）：从 jumpbtm.jsx 切出来真跑——rafSlot 与 setShow 给替身，滚动容器是
//     能挂监听、能报滚动维度的假对象；量多远算「离底」、卸载摘不摘监听都在这条里钉
//   · 接线：七个调用方都经 toBottom（源码钉，钉子带自检——改坏它钉必须报）
// 排队条那条留白的量法与「条数变了且贴着底」的判据在 queue-bar.test.mjs 与 queue-pad.test.mjs。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { cut, readWeb, run } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const SCROLL_SRC = readWeb('harness/scrollbtm.js').replace(/\r\n/g, '\n');
const JUMP_SRC = readWeb('harness/composer/jumpbtm.jsx').replace(/\r\n/g, '\n');
const CONV = readWeb('harness/flow/convhost.js').replace(/\r\n/g, '\n');
const MAIN = readWeb('harness/main.js').replace(/\r\n/g, '\n');
const SESSIONS = readWeb('harness/sessions.js').replace(/\r\n/g, '\n');
const CHAT = readWeb('harness/chatctl.js').replace(/\r\n/g, '\n');
const ASK = readWeb('harness/ask/host.js').replace(/\r\n/g, '\n');

const SCROLL = await web('harness/scrollbtm.js');
const JUMPB = await web('harness/composer/jumpbtm.js');
const { _HG } = await web('harness/base.js');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 改坏一处源码；没命中就说明对照自己失效了。 */
const swap = (src, from, to) => {
  assert.ok(src.includes(from), '变异没有命中：' + String(from).slice(0, 70));
  return src.replace(from, to);
};
/** scrollbtm.js 的变异对照：改坏一处再加载（相对 import 经 rel 解析回真的 base.js，_HG 还是同一份）。 */
const badScroll = async (from, to) =>
  loadSource(swap(SCROLL_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/scrollbtm.js');
/** jumpbtm.jsx 的变异对照：走产品用的转译器再加载。 */
const esbuild = await (await import(pathToFileURL(path.join(projectRoot, 'tools', 'web-build', 'esbuild.mjs')).href))
  .loadEsbuild(projectRoot);
const badJump = async (from, to) => {
  const { code } = await esbuild.transform(swap(JUMP_SRC, from, to),
    { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8', sourcefile: 'jumpbtm.jsx' });
  return loadSource(code + '\n// ' + Math.random() + '\n', 'harness/composer/jumpbtm.js');
};
const COLOR_EMOJI = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{26FF}\u{2705}\u{274C}\u{2757}\u{FE0F}]/u;

// ---------------------------------------------------------------- 滚到底的唯一入口（scrollbtm.js）

/** 把 _HG 的会话流状态摆成给定样子，用例结束还原。 */
function hold(t, cur, sticky) {
  const saved = { cur: _HG.v4Cur, stick: _HG.stickBtm };
  _HG.v4Cur = cur;
  _HG.stickBtm = sticky;
  t.after(() => { _HG.v4Cur = saved.cur; _HG.stickBtm = saved.stick; });
  return (cur && cur.render && cur.render.toBottom) || (() => {});
}

test('toBottom：会话流跟着底部走就贴；force 无条件贴；翻着历史时非 force 不抢滚动条', async (t) => {
  let calls = [];
  const go = () => { calls.push('go'); };
  hold(t, { render: { toBottom: go } }, true);
  SCROLL.toBottom();
  assert.deepEqual(calls, ['go'], '跟着底部走：贴');
  _HG.stickBtm = false;
  SCROLL.toBottom();
  assert.deepEqual(calls, ['go'], '翻着历史：非 force 不拽（判据只认跟随状态，不按离底多远另判）');
  SCROLL.toBottom(true);
  assert.deepEqual(calls, ['go', 'go'], 'force：无条件贴');
  // 对照（变异）两处：判据改「且」——跟着也不贴了；判据拆了——翻着历史也被拽
  const and = await badScroll('(force || _HG.stickBtm)', '(force && _HG.stickBtm)');
  calls = [];
  and.toBottom();
  assert.deepEqual(calls, [], '变异体：跟着底部走也不贴了');
  const always = await badScroll('(force || _HG.stickBtm)', 'true');
  calls = [];
  always.toBottom();
  assert.deepEqual(calls, ['go'], '变异体：翻着历史也被拽回底');
});

test('会话流没建（欢迎页）或已经拆了：不抛也不贴；render 上还没挂 toBottom 也不抛', async (t) => {
  let calls = [];
  hold(t, null, true);
  assert.doesNotThrow(() => SCROLL.toBottom());
  _HG.v4Cur = {};
  assert.doesNotThrow(() => SCROLL.toBottom(true));
  _HG.v4Cur = { render: {} };
  assert.doesNotThrow(() => SCROLL.toBottom(true));
  assert.deepEqual(calls, []);
  // 对照（变异）：不看有没有会话流——没有 render 可滚的那一拍当场抛
  const blind = await badScroll('const go = cur && cur.render && cur.render.toBottom;', 'const go = true;');
  _HG.v4Cur = null;
  assert.throws(() => blind.toBottom(), TypeError, '变异体：没有会话流也照滚');
});

test('convhost：会话流把贴底入口交出来——mountConversation 的返回对象带 toBottom（源码钉）', () => {
  assert.match(CONV, /\n    toBottom: follow\.toBottom,\n/,
    '会话页别处要滚到底经这里，贴底只有会话流做');
  assert.doesNotMatch(swap(CONV, 'toBottom: follow.toBottom,', 'toBottom: null,'), /toBottom: follow\.toBottom/,
    '自检：钉子报得出入口被换掉');
});

// ---------------------------------------------------------------- JumpBtm 画法（jumpbtm.jsx）

test('JumpBtm 画出来：类名与数据位、内联 SVG 箭头、初始不带 show；点击经 on.toBottom(true) 交回去', async () => {
  const html = render(createElement(JUMPB.JumpBtm, { flow: null, on: { toBottom() {} } }));
  assert.match(html, /^<button type="button" class="hg-jumpbtm" data-hg-jumpbtm="true"/,
    '类名与数据位照旧（探针、样式、单测找它）');
  assert.ok(!/\bshow\b/.test(html), '初始不带 show（显隐归滚动事件）');
  assert.match(html, /<path d="M12 4v14"><\/path><path d="M5 12l7 7 7-7"><\/path>/, '箭头是内联 SVG');
  assert.doesNotMatch(html, COLOR_EMOJI, '没有彩色 emoji');
  assert.match(JUMP_SRC, /onClick=\{\(\) => on\.toBottom\(true\)\}/, '点击无条件回底');
  // 对照（变异）两处：常亮；点击不交 force
  const lit = await badJump("'hg-jumpbtm' + (show ? ' show' : '')", "'hg-jumpbtm show'");
  assert.ok(/\bshow\b/.test(render(createElement(lit.JumpBtm, { flow: null, on: {} }))), '变异体：不离底也常亮');
  assert.doesNotMatch(swap(JUMP_SRC, 'on.toBottom(true)', 'on.toBottom()'), /on\.toBottom\(true\)/,
    '自检：钉子报得出 force 丢了');
});

// ---------------------------------------------------------------- 滚动监听（effect 这段没有 JSX，切出来真跑）

/** 假的滚动容器：能挂监听、能报滚动维度，量在 measure 里发生。 */
function jumpFlow(scrollHeight, clientHeight, top0) {
  const ls = {};
  const flow = {
    scrollHeight, clientHeight,
    addEventListener: (t, fn) => { (ls[t] = ls[t] || []).push(fn); },
    removeEventListener: (t, fn) => { const a = ls[t] || []; const i = a.indexOf(fn); if (i >= 0) a.splice(i, 1); },
  };
  let top = top0;
  Object.defineProperty(flow, 'scrollTop', { get: () => top, set: (v) => { top = v; }, enumerable: true });
  return {
    flow,
    count: (t) => (ls[t] || []).length,
    fire: () => (ls['scroll'] || []).slice().forEach((fn) => fn({})),
  };
}

/** 把 effect 切出来跑一遍：rafSlot 与 setShow 给替身，返回的东西记账、能手动跑量。 */
function jumpRig(t, { flow = null, src = JUMP_SRC } = {}) {
  const st = { shows: [], asks: 0, cancelled: 0, measure: null, cleanup: '没跑' };
  const rafSlot = (fn) => { st.measure = fn; return { ask: () => { st.asks++; }, cancel: () => { st.cancelled++; } }; };
  run(cut(src, 'useEffect(() => {', '}, [flow]);'), {
    useEffect: (fn) => { st.effect = fn; },
    rafSlot,
    setShow: (v) => st.shows.push(v),
    flow,
  }, '');
  st.cleanup = st.effect ? st.effect() : undefined;
  return st;
}

test('离底超过 350 像素才亮、贴回底部自己隐去；滚动事件只排量、几回合成一帧量一次', (t) => {
  const c = jumpFlow(2000, 600, 1000);          // 离底 400
  const r = jumpRig(t, { flow: c.flow });
  assert.equal(typeof r.cleanup, 'function', '挂着监听时卸载回调在');
  assert.equal(c.count('scroll'), 1, '监听挂在容器上');
  c.fire();
  assert.deepEqual([r.asks, r.shows], [1, []], '滚动事件只排量：不量、不改显隐');
  r.measure();
  assert.deepEqual(r.shows, [true], '帧到量一次：超过 350，亮');
  c.flow.scrollTop = 1400;                      // 贴回底部：离底 0
  c.fire();
  r.measure();
  assert.deepEqual(r.shows, [true, false], '贴回底部由滚动事件自己隐去');
  c.flow.scrollHeight = 1950;                   // 离底恰好 350
  c.fire();
  r.measure();
  assert.deepEqual(r.shows, [true, false, false], '恰好 350：不算超过，不亮');
  // 对照（变异）：边界并进 show
  const edge = jumpRig(t, { flow: jumpFlow(1950, 600, 1000).flow, src: swap(JUMP_SRC, '> 350', '>= 350') });
  edge.measure();
  assert.deepEqual(edge.shows, [true], '变异体：恰好 350 也亮');
});

test('卸载：监听摘掉、排着的量撤销；再滚不再排量', (t) => {
  const c = jumpFlow(2000, 600, 0);
  const r = jumpRig(t, { flow: c.flow });
  r.cleanup();
  assert.deepEqual([c.count('scroll'), r.cancelled], [0, 1], '监听摘了、量槽撤销了');
  c.fire();
  assert.equal(r.asks, 0, '卸载后再滚：监听已摘，不再排量');
  // 对照（变异）：卸载不摘监听
  const c2 = jumpFlow(2000, 600, 0);
  const leaky = jumpRig(t, { flow: c2.flow,
    src: swap(JUMP_SRC, "return () => { flow.removeEventListener('scroll', onScroll); slot.cancel(); };",
      'return () => { slot.cancel(); };') });
  leaky.cleanup();
  assert.equal(c2.count('scroll'), 1, '变异体：监听留在容器上');
});

test('容器没交进来（面板拆到一半）：不挂监听、不抛', (t) => {
  const r = jumpRig(t, { flow: null });
  assert.equal(r.cleanup, undefined, 'effect 直接返回，什么都不挂');
  assert.deepEqual([r.shows, r.asks], [[], 0]);
  // 对照（变异）：守卫拆了——没有容器当场抛
  assert.throws(() => jumpRig(t, { flow: null, src: swap(JUMP_SRC, 'if (!flow) return undefined;', '') }),
    TypeError, '变异体：没有容器也照挂');
});

// ---------------------------------------------------------------- 接线（源码钉）

const gone = (src, names) => names.filter((n) => new RegExp('\\b' + n + '\\b').test(src));

test('接线：回底的六个调用方都经 scrollbtm 的 toBottom；旧入口与「滚第二次」零残留；切回标签页不再由会话页强贴', () => {
  // 提问卡来了、提问卡收走且用户贴着底（ask/host.js 两处）
  assert.match(ASK, /if \(isNearBottom\(\)\) toBottom\(true\);/, '收卡：贴着底才跟到底');
  assert.equal((ASK.match(/\btoBottom\(/g) || []).length, 2, 'ask/host.js 恰好两处（建卡与收卡）');
  // 队列条数变了且贴着底（sessions.js 的 _qsRoll）
  assert.match(SESSIONS, /if \(roll\) toBottom\(true\);/);
  // 斜杠命令的系统卡（chatctl.js 的 renderSysCard）：不再自己回底——卡到 React 提交才落 DOM，写状态的这一拍滚不到卡；
  // 卡落进 DOM 之后由 page/syscards.jsx 的 layout effect 经 on.cardsLanded 回底（入口表转 scrollbtm 的 toBottom；贴底才滚）
  assert.equal((CHAT.match(/\btoBottom\(/g) || []).length, 0, 'chatctl 不再自己回底');
  const sys = cut(CHAT, 'function renderSysCard(title, rows) {', '\n  }');
  assert.ok(!/\btoBottom\b/.test(sys), 'renderSysCard 不在写状态的同拍回底');
  const SCARDS = readWeb('harness/page/syscards.js');
  assert.match(SCARDS, /if \(list && list\.length && on && on\.cardsLanded\) on\.cardsLanded\(\);/,
    '卡落进 DOM 之后回底：SysCards 的 layout effect 调 on.cardsLanded');
  assert.doesNotMatch(swap(SCARDS, 'on.cardsLanded();', ''), /on\.cardsLanded\(\)/, '自检：删掉回底调用，钉报得出');
  assert.match(MAIN, /cardsLanded: \(\) => toBottom\(\),/, '入口表：cardsLanded 转 scrollbtm 的 toBottom');
  assert.doesNotMatch(swap(MAIN, 'cardsLanded: () => toBottom(),', ''), /cardsLanded: \(\) => toBottom\(\),/, '自检：入口表删掉 cardsLanded，钉报得出');
  // 编辑重发、入口表（main.js 两处）。切回标签页不归会话页强贴：贴不贴由会话流按跟随状态定（flow/timeline.jsx 的
  // useTail）；会话页里「切走时记离底多远、切回时强贴」的那一套零残留——藏起来的容器尺寸全是 0，记下来的永远是贴着底
  assert.deepEqual(gone(MAIN, ['_hgLeftNearBottom', 'set__hgLeftNearBottom', 'isNearBottom', 'MutationObserver']), [],
    'main.js 里切回标签页强贴的那一套零残留');
  assert.deepEqual(gone(MAIN + '\nnew MutationObserver(() => { if (isNearBottom()) raf(() => toBottom(true), null, 2); })'
    + '.observe(_hgWrap);', ['isNearBottom', 'MutationObserver']), ['isNearBottom', 'MutationObserver'],
    '自检：这个查法报得出它回来');
  assert.match(cut(MAIN, '    msgEdit(row) {', '\n    },'), /\btoBottom\(\);/, '编辑重发');
  assert.match(MAIN, /\n    toBottom,\n/, '入口表：「回到最新」钮点了滚到底');
  // 旧的两套回底零残留
  assert.deepEqual(gone(MAIN, ['_hgScrollBottom']), [], 'main.js 不再有旧入口 _hgScrollBottom');
  assert.ok(!/\brequestAnimationFrame\b/.test(MAIN), 'main.js 不再有原生的一帧回调');
  assert.deepEqual(gone(MAIN + '\nfunction _hgScrollBottom() { requestAnimationFrame(() => {}); }',
    ['_hgScrollBottom']), ['_hgScrollBottom'], '自检：这个查法报得出残留');
  // 对照（变异）两处：钉住的写法改坏，钉必须报
  assert.doesNotMatch(swap(ASK, 'if (isNearBottom()) toBottom(true);', 'toBottom(true);'),
    /if \(isNearBottom\(\)\) toBottom/, '收卡不看贴底：钉没报');
  assert.doesNotMatch(swap(SESSIONS, 'if (roll) toBottom(true);', 'toBottom(true);'),
    /if \(roll\) toBottom/, '队列那一拍不看贴底：钉没报');
});
