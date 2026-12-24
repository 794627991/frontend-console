// 会话流的宿主（web/js/harness/flow/convhost.js）里不碰界面、可以在 node 里直接调的那两段：
//   · compactPaint——上下文压缩开始 / 结束时会话页的公共状态怎么置、压缩结束后「先压缩再切」的接力怎么交出去；
//   · 流里压缩提示的画法（timeline.jsx 里挂在列尾的那一行，经展示模型仓库的 setCompact 报给视图）。
// 宿主依赖的那几个会话页模块换成只记调用的替身（load-web.mjs 的 stubWeb）；时刻与定时器走 node 的 mock.timers
// （接力的 300 毫秒、提示行上的秒表）。每条带变异对照（改坏一处源码再加载，对应断言必须红）。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { install } from './helpers/fake-dom.mjs';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { watchErrors } from './helpers/flow-rig.mjs';

const ROOT = projectRoot;
const read = (rel) => fs.readFileSync(path.join(ROOT, 'web/js', rel), 'utf8').replace(/\r\n/g, '\n');
// 替身共用的调用记录：挂在 globalThis 上（替身模块之间不互相 import）
const LOG = 'globalThis.__hostLog = [];\n';
const esc = '(s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")';
stubWeb('core/util.js', LOG + 'export const esc = ' + esc + ';\n'
  + 'export function showBanner(text, ms) { globalThis.__hostLog.push(["banner", text, ms]); }\n');
stubWeb('harness/ask-md.js',
  'export function renderMd(s) { return "<p>" + String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;") + "</p>"; }\n'
  + 'export const _codeLazyEnhance = () => {};\nexport const codeBlockEnhance = () => {};\n'
  + 'export function attChipsHtml() { return ""; }\nexport function copyText() { return Promise.resolve(true); }\n'
  // 这里不做按块稳定：找顶层块给空的（永远只有还在长的那一块，整段重画）
  + 'export const mdBlockStarts = () => [];\n');
stubWeb('harness/agentslot.js', 'export const lived = [];\nexport function setAgentLiveSink() {}\n'
  + 'export function agentLiveTo() { return true; }\n');
stubWeb('harness/fx.js', LOG + 'export const _hgCtxKey = (sid) => "ctx:" + sid;\n');
stubWeb('harness/v4paint.js', 'export const paintSessionState = () => {};\nexport const paintUsage = () => {};\n');

install();
const render = await serverRenderer();
const { createElement } = await import('react');
const { compactPaint } = await web('harness/flow/convhost.js');
const { _HG } = await web('harness/base.js');
const { convModel } = await web('harness/flow/convmodel.js');
const { viewMem } = await web('harness/flow/viewmem.js');
const { agentLive } = await web('harness/flow/agtlive.js');
const { FlowCtx } = await web('harness/flow/bits.js');
const { Conversation } = await web('harness/flow/conv.js');
const log = () => globalThis.__hostLog;

const T0 = 1790000000000;
/** 时刻与定时器都归这条用例掌握：Date 从 at 起走，setTimeout 到点才跑。 */
const clock = (t, at) => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'] });
  t.mock.timers.setTime(at);
  return t.mock.timers;
};
/** 一个干净的现场：会话号、忙闲、压缩状态、接力、调用记录都归零；回一个只记调用的展示模型仓库。 */
function fresh() {
  log().length = 0;
  Object.assign(_HG, { sid: 's1', busy: false, compacting: false, compactSid: null, compactT0: 0, compactUsed: 0, onIdle: null });
  delete globalThis.localStorage;
  return {
    calls: [],
    setCompact(active, t0, used) { this.calls.push([active, t0, used]); },
  };
}
/** 压一轮：开始、结束各一下。 */
const cycle = (on, at) => { on(true, at || T0); on(false); };
/** 改坏宿主的一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const src = read('harness/flow/convhost.js');
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 70));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/convhost.js');
}

// ---- 压缩开始 / 结束时的公共状态 ----

test('压缩开始：记下哪个会话在压、起点、规模（照存量里记的上下文用量），并报给视图；不给起点就用此刻', async (t) => {
  clock(t, T0 + 100);
  const m = fresh();
  const on = compactPaint(m, new AbortController().signal);
  globalThis.localStorage = { getItem: (k) => (k === 'ctx:s1' ? '{"used":12345}' : 'null') };
  on(true, T0);
  assert.deepEqual([_HG.compacting, _HG.compactSid, _HG.compactT0, _HG.compactUsed], [true, 's1', T0, 12345]);
  assert.deepEqual(m.calls, [[true, T0, 12345]], '视图照这三个值画提示行');
  // 不给起点：用此刻；没有存量就是 0
  const m2 = fresh();
  compactPaint(m2, new AbortController().signal)(true);
  assert.deepEqual([_HG.compactT0, m2.calls], [T0 + 100, [[true, T0 + 100, 0]]]);
  // 存量是坏的、或者根本取不到：不抛，当 0
  const m3 = fresh();
  globalThis.localStorage = { getItem: () => '{坏的' };
  compactPaint(m3, new AbortController().signal)(true, T0);
  assert.deepEqual([_HG.compactUsed, m3.calls], [0, [[true, T0, 0]]]);
  // 对照：不给起点也不用此刻——秒表没有起点，提示行上的「已 N 秒」无从算起
  const bad = await mutant('_HG.compactT0 = t0 || Date.now();', '_HG.compactT0 = t0;');
  const m4 = fresh();
  bad.compactPaint(m4, new AbortController().signal)(true);
  assert.equal(m4.calls[0][1], undefined, '对照自己失效了：起点有了');
});

test('压缩结束：公共状态收起、弹一句带用时的完成提示，并报给视图收掉提示行；没在压缩时收到结束只报视图', async (t) => {
  const timers = clock(t, T0);
  const m = fresh();
  const on = compactPaint(m, new AbortController().signal);
  on(true, T0);
  timers.setTime(T0 + 65000);
  on(false);
  assert.deepEqual([_HG.compacting, _HG.compactSid], [false, null]);
  assert.deepEqual(log(), [['banner', '上下文压缩完成 · 用时 1 分 5 秒', 3000]]);
  assert.deepEqual(m.calls, [[true, T0, 0], [false, T0, 0]]);
  // 没在压缩时又收到结束：不弹提示，只把「没在压缩」报给视图
  log().length = 0;
  on(false);
  assert.deepEqual([log(), m.calls.length], [[], 3]);
  // 对照：完成提示不带用时
  const bad = await mutant("'上下文压缩完成 · 用时 ' + used", "'上下文压缩完成'");
  const m2 = fresh();
  const on2 = bad.compactPaint(m2, new AbortController().signal);
  on2(true, T0);
  timers.setTime(T0 + 65000);
  on2(false);
  assert.equal(log()[0][1], '上下文压缩完成', '对照自己失效了：带上了用时');
});

test('压缩没成：公共状态照常收起、提示行照常收掉，但不报「完成」、也不在压缩结束这一拍接力「先压缩再切」', async (t) => {
  const timers = clock(t, T0);
  const m = fresh();
  const on = compactPaint(m, new AbortController().signal);
  let handed = 0;
  _HG.onIdle = () => { handed++; };
  on(true, T0);
  timers.setTime(T0 + 4000);
  on(false, undefined, true);
  assert.deepEqual([_HG.compacting, _HG.compactSid], [false, null], '没压成也是收尾：压缩中要收起');
  assert.deepEqual(log(), [], '不报「上下文压缩完成」——上下文没换');
  assert.deepEqual(m.calls, [[true, T0, 0], [false, T0, 0]], '提示行照常收掉');
  timers.tick(300);
  timers.tick(3000);
  assert.deepEqual([handed, typeof _HG.onIdle], [0, 'function'],
    '压缩结束这一拍不接力：等着的那个回调原样留着，由忙闲落下的那一刻给出如实的失败提示');
  // 对照一：不看标记照报完成
  const loud = await mutant('if (!failed) {\n        showBanner(', 'if (true) {\n        showBanner(');
  const m2 = fresh();
  const on2 = loud.compactPaint(m2, new AbortController().signal);
  on2(true, T0);
  timers.setTime(T0 + 4000);
  on2(false, undefined, true);
  assert.deepEqual(log(), [['banner', '上下文压缩完成 · 用时 4 秒', 3000]], '对照自己失效了：没弹完成');
  // 对照二：不看标记照接力——切过去照样放不进的那一趟切换又走了一遍
  const eager = await mutant('if (!failed) {\n        showBanner(', 'if (true || !failed) {\n        showBanner(');
  const m3 = fresh();
  const on3 = eager.compactPaint(m3, new AbortController().signal);
  let early = 0;
  _HG.onIdle = () => { early++; };
  on3(true, T0);
  on3(false, undefined, true);
  timers.tick(300);
  assert.deepEqual([early, _HG.onIdle], [1, null], '对照自己失效了：没压成也接力了');
});

// ---- 「先压缩再切」的接力 ----

test('接力：压缩结束时有人等着、会话也空闲，压 300 毫秒交出去，交了就取走；仍忙着的到点也不交，接着等', async (t) => {
  const timers = clock(t, T0);
  const m = fresh();
  const on = compactPaint(m, new AbortController().signal);
  let handed = 0;
  _HG.onIdle = () => { handed++; };
  cycle(on);
  timers.tick(299);
  assert.equal(handed, 0, '压着 300 毫秒再交（等界面稳一下）');
  timers.tick(1);
  assert.deepEqual([handed, _HG.onIdle], [1, null], '空闲了：交出去，交了就取走');
  // 仍忙着的（压缩刚结束、回合还在跑）：留给忙闲落下的那一刻去消费
  let waited = 0;
  _HG.onIdle = () => { waited++; };
  _HG.busy = true;
  cycle(on, T0 + 1000);
  timers.tick(1000);
  assert.deepEqual([waited, typeof _HG.onIdle], [0, 'function'], '仍忙着：不交，接着等');
  // 对照一：不等空闲就交——会话还忙着，接力先跑了
  const nowait = await mutant('if (_HG.onIdle && !_HG.busy) {', 'if (_HG.onIdle) {');
  const m2 = fresh();
  const on2 = nowait.compactPaint(m2, new AbortController().signal);
  let early = 0;
  _HG.onIdle = () => { early++; };
  _HG.busy = true;
  cycle(on2);
  timers.tick(300);
  assert.equal(early, 1, '对照自己失效了：仍忙也交了');
  // 对照二：压缩结束不接力——只剩忙闲落下的那一刻一个观测点，边沿丢一次就永远不再重试
  const norelay = await mutant('if (_HG.onIdle) {\n          timeout(', 'if (false) {\n          timeout(');
  const m3 = fresh();
  const on3 = norelay.compactPaint(m3, new AbortController().signal);
  let never = 0;
  _HG.onIdle = () => { never++; };
  cycle(on3);
  timers.tick(300);
  assert.equal(never, 0, '对照自己失效了：不接力也交了');
});

test('接力：压缩结束那一刻没人等着就不排这一拍——之后才登记的接力不被早先那一轮压缩收走；销毁信号作废了也不交', async (t) => {
  const timers = clock(t, T0);
  const m = fresh();
  const on = compactPaint(m, new AbortController().signal);
  cycle(on);
  // 压缩已经结束才有人登记接力（用户又选了放不下的模型）：那是另一轮压缩的事，不被收走
  let late = 0;
  _HG.onIdle = () => { late++; };
  timers.tick(300);
  assert.equal(late, 0, '没人等：不排这一拍');
  // 排下去之后标签页关了（信号作废）：到点也不交
  const ac = new AbortController();
  const m2 = fresh();
  const on2 = compactPaint(m2, ac.signal);
  let gone = 0;
  _HG.onIdle = () => { gone++; };
  cycle(on2);
  ac.abort();
  timers.tick(300);
  assert.deepEqual([gone, typeof _HG.onIdle], [0, 'function'], '信号作废：不交');
  // 信号早就作废了的：一次都不排
  const m3 = fresh();
  const on3 = compactPaint(m3, ac.signal);
  let never = 0;
  _HG.onIdle = () => { never++; };
  cycle(on3);
  timers.tick(300);
  assert.equal(never, 0);
  // 对照一：不管有没有人等都排这一拍——之后登记的接力被早先那轮压缩收走了
  const stale = await mutant('if (_HG.onIdle) {\n          timeout(', 'if (true) {\n          timeout(');
  const m4 = fresh();
  const on4 = stale.compactPaint(m4, new AbortController().signal);
  let took = 0;
  cycle(on4);
  _HG.onIdle = () => { took++; };
  timers.tick(300);
  assert.equal(took, 1, '对照自己失效了：没被收走');
  // 对照二：定时器不认销毁信号——标签页关了，300 毫秒后那一拍照跑
  const nosig = await mutant('}, 300, signal);', '}, 300);');
  const m5 = fresh();
  const ac2 = new AbortController();
  const on5 = nosig.compactPaint(m5, ac2.signal);
  let ran = 0;
  _HG.onIdle = () => { ran++; };
  cycle(on5);
  ac2.abort();
  timers.tick(300);
  assert.equal(ran, 1, '对照自己失效了：作废之后也没交');
});

// ---- 流里的压缩提示 ----

test('流里的压缩提示：压缩中挂在列尾——「正在压缩上下文 · 已 N 秒」，知道规模就带上「压缩前约 NK tokens」；结束后撤掉', async (t) => {
  watchErrors(t);
  clock(t, T0);
  const rows = [
    { rowId: 1, turnId: 't', kind: 'turn_header', at: T0 - 3600e3, atSeq: 1, state: 'success', origin: 'userInput', startedAt: T0 - 3600e3, endedAt: T0 - 3600e3 + 9000 },
    { rowId: 2, turnId: 't', kind: 'user_input', at: T0 - 3600e3 + 10, atSeq: 2, text: '看看', files: [], images: 0 },
    { rowId: 3, turnId: 't', kind: 'assistant_text', at: T0 - 3600e3 + 1000, atSeq: 3, text: '好', model: 'm[1m]' },
  ];
  const listeners = [];
  const store = {
    snap: { rows, state: {}, seq: 0, epoch: 'e1' }, sid: 'compact-1',
    subscribe(fn) { listeners.push(fn); return () => {}; },
  };
  const model = convModel(store, { quiet: true, now: () => T0 });
  for (const fn of listeners.slice()) fn({ kind: 'snapshot', snap: store.snap });
  const ctx = { model, vm: viewMem(store.sid), agents: agentLive(), hooks: {}, signal: new AbortController().signal, still: true,
    scrollEl: { clientHeight: 600, clientTop: 0, scrollTop: 0, getBoundingClientRect: () => ({ top: 0 }) } };
  const html = () => render(createElement(FlowCtx.Provider, { value: ctx }, createElement(Conversation)));
  assert.equal(html().includes('fl-compact'), false, '没在压缩：没有这一行');

  model.setCompact(true, T0 - 5000, 12345);
  const on = html();
  assert.ok(on.includes('<div class="fl-mark warn fl-compact">'), '压缩中：列尾出这一行');
  assert.ok(on.includes('<span>正在压缩上下文 · 已 5 秒 · 压缩前约 12K tokens</span>'), '秒表与规模');
  assert.ok(on.indexOf('fl-compact') > on.indexOf('data-turn="t"'), '挂在列尾（最后一个回合之后）');

  model.setCompact(false);
  model.setCompact(true, T0 - 5000, 0);
  const bare = html();
  assert.ok(bare.includes('<span>正在压缩上下文 · 已 5 秒</span>'), '不知道规模：只写秒表');
  assert.equal(bare.includes('压缩前约'), false);

  model.setCompact(false);
  assert.equal(html().includes('fl-compact'), false, '结束了：撤掉');

  // 对照（直接画时间线）：压缩中也不画这一行 / 规模那半句写漏了
  model.setCompact(true, T0 - 5000, 12345);
  const drawn = (Ctor) => render(createElement(FlowCtx.Provider, { value: ctx }, createElement(Ctor)));
  assert.ok(drawn((await web('harness/flow/timeline.js')).Timeline).includes('压缩前约 12K tokens'), '直接画时间线也看得到这一行');
  const none = await mutantTl('snap.compact ? /* @__PURE__ */ jsx(CompactRow, { compact: snap.compact }) : null,', 'null,');
  assert.equal(drawn(none.Timeline).includes('fl-compact'), false, '对照自己失效了：提示行还在');
  const noscale = await mutantTl('+ "K tokens"', '');
  assert.ok(drawn(noscale.Timeline).includes('<span>正在压缩上下文 · 已 5 秒 · 压缩前约 12</span>'), '对照自己失效了：规模写全了');
});

/** 改坏时间线产物的一处源码再加载，回它的导出。 */
async function mutantTl(from, to) {
  const src = read('harness/flow/timeline.js');
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 70));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/timeline.js');
}
