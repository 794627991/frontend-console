// 会话投影里的会话状态怎么落到会话页（web/js/harness/v4paint.js 的 paintSessionState）：忙闲、hold 旗、提问、
// 排队、模型名、压缩提示。这些是会话页自己的状态，跟消息流怎么画无关——会话流的宿主（flow/convhost.js）收到
// 快照与增量的 state.updated 就交给它；子代理窗格那一侧不交（那些说的是主会话）。
//
// 直接按 ES 模块加载真的它；它依赖的那几个会话页模块换成只记调用的替身（load-web.mjs 的 stubWeb）。每条带变异
// 对照（改坏一处源码再加载，对应断言必须红）。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';

const ROOT = projectRoot;
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/harness/v4paint.js'), 'utf8').replace(/\r\n/g, '\n');
const HOST = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/convhost.js'), 'utf8').replace(/\r\n/g, '\n');
// 替身共用的调用记录：挂在 globalThis 上（替身模块之间不互相 import）
const LOG = 'globalThis.__paintLog = [];\n';
stubWeb('core/util.js', 'export const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;");\n'
  + 'export const showBanner = () => {};\n');
stubWeb('harness/state.js', LOG + 'export const _hgQ = () => globalThis.__chip || null;\n');
stubWeb('harness/base.js', 'export const _HG = { hold: false };\n');
stubWeb('harness/ask-md.js', 'export function askRender(a) { globalThis.__paintLog.push(["ask", a]); }\n'
  + 'export function askDone(x) { globalThis.__paintLog.push(["askDone", x]); }\n');
stubWeb('harness/fx.js', 'export const _hgCtxKey = () => "";\nexport const _hgDrawCtxRing = () => {};\n'
  + 'export function setBusy(b) { globalThis.__paintLog.push("busy:" + b); }\n');
stubWeb('harness/sessions.js', 'export const _hgQueueKey = () => "k1";\n'
  + 'export function renderQueue() { globalThis.__paintLog.push(["queue"]); }\n');
stubWeb('harness/panel.js', 'export function _hgInputState() { globalThis.__paintLog.push("input"); }\n');
const good = await web('harness/v4paint.js');
const { _HG } = await web('harness/base.js');
const log = () => globalThis.__paintLog;

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/v4paint.js');
}

/** 一个干净的现场：旗、模型名、调用记录、容量环都归零。 */
function fresh(hold) {
  log().length = 0;
  _HG.hold = !!hold;
  _HG.model = undefined;
  _HG.queues = {};
  _HG.tps = undefined;
  delete globalThis.__chip;
  return { lastBusy: undefined };
}
const paint = (mod, mem, patch, isSnapshot, state, compaction) =>
  mod.paintSessionState({ snap: { state: state || {} } }, patch, isSnapshot, mem, compaction || null);

test('hold 旗：增量帧置位——占位文案重算一次，同值重发不重复算', async () => {
  const mem = fresh(false);
  paint(good, mem, { held: true }, false);
  assert.equal(_HG.hold, true);
  paint(good, mem, { held: true }, false);
  assert.deepEqual(log(), ['input'], '旗变了才重算输入框占位');
  // 对照：整段不落旗——增量帧来了旗也立不起来
  const bad = await mutant('if (_HG.hold !== _held) {', 'if (false) {');
  fresh(false);
  paint(bad, mem, { held: true }, false);
  assert.equal(_HG.hold, false, '变异体不立旗');
});

test('hold 旗：收尾帧里运行态与 hold 同帧到达——运行态先落地，再摘旗', () => {
  const mem = fresh(true);
  mem.lastBusy = true;
  paint(good, mem, { busy: false, held: false }, false);
  assert.equal(_HG.hold, false);
  assert.deepEqual(log(), ['busy:false', 'input'], '先落运行态、再重算占位：占位文案读到的是落下之后的忙闲');
});

test('hold 旗：快照——hold 期间刷新或切回，旗跟着回来（快照帧带的是整份状态）；没有这个键就当没有', async () => {
  const mem = fresh(false);
  paint(good, mem, { busy: true, held: true }, true);
  assert.equal(_HG.hold, true, '快照里是 hold，旗要立起来');
  const again = fresh(true);
  paint(good, again, { busy: false }, true);
  assert.equal(_HG.hold, false, '快照里没有 hold：摘掉上一条连接留下的旗');
  // 对照：去掉「快照是全量真相」那半个条件——快照里没有 hold 时旧旗摘不掉
  const bad = await mutant("if (typeof patch.held === 'boolean' || isSnapshot) {",
    "if (typeof patch.held === 'boolean') {");
  const m = fresh(true);
  paint(bad, m, { busy: false }, true);
  assert.equal(_HG.hold, true, '变异体：旧旗留到了新连接上');
});

test('不带这个键的增量帧不动旗', () => {
  const mem = fresh(true);
  paint(good, mem, {}, false);
  assert.equal(_HG.hold, true);
  assert.deepEqual(log(), []);
});

test('忙闲：只在变化时下发（快照按整份状态算）；变了才叫 setBusy', async () => {
  const mem = fresh(false);
  paint(good, mem, { busy: true }, false);
  paint(good, mem, { busy: true }, false);
  assert.deepEqual(log(), ['busy:true'], '同值重发不重复下发');
  paint(good, mem, { busy: false }, false);
  assert.deepEqual(log(), ['busy:true', 'busy:false']);
  // 快照里不带 busy 这个键：按投影里存着的整份状态算
  paint(good, mem, {}, true, { busy: true });
  assert.deepEqual(log().slice(-1), ['busy:true']);
  paint(good, mem, {}, true, { busy: true });
  assert.equal(log().length, 3, '快照的忙闲没变：不再下发');
  // 对照：不比对、每次都下发
  const bad = await mutant('if (b !== mem.lastBusy) {', 'if (true) {');
  const m = fresh(false);
  paint(bad, m, { busy: true }, false);
  paint(bad, m, { busy: true }, false);
  assert.equal(log().length, 2, '变异体：同值也下发了');
});

test('提问、排队、模型名、压缩提示：各归各的入口', () => {
  const mem = fresh(false);
  const compactions = [];
  paint(good, mem, { ask: { q: '做吗' }, ask_done: { id: 1 }, queue: [{ text: '等一下' }], model: 'glm<5>',
    compacting: true, compactT0: 123 }, false, {}, (a, t) => compactions.push([a, t]));
  assert.deepEqual(log(), [['ask', { q: '做吗' }], ['askDone', { id: 1 }], ['queue']], '提问进卡、答了的收卡、排队重画');
  assert.deepEqual(_HG.queues.k1, [{ text: '等一下' }], '队列按会话键落账');
  assert.equal(_HG.model, 'glm<5>');
  assert.deepEqual(compactions, [[true, 123]], '压缩的开始与起点交给调用方');
  const empty = fresh(false);
  paint(good, empty, { ask: null, ask_done: 0, queue: 'not-an-array', compacting: 'yes' }, false, {}, () => compactions.push('x'));
  assert.deepEqual([log(), compactions.length], [[], 1], '空的提问不进卡、空答不收、不是数组的不当队列、不是布尔的压缩不报');
  // 模型名写进顶栏的 chip 时要转义：它来自投影派生的文本
  globalThis.__chip = { innerHTML: '' };
  paint(good, empty, { model: 'a<b & c' }, false);
  assert.equal(globalThis.__chip.innerHTML, 'a&lt;b &amp; c ▾');
  // 对照：不转义
  const bad = mutant('if (chip) chip.innerHTML = esc(String(patch.model)) + \' ▾\';', 'if (chip) chip.innerHTML = String(patch.model) + \' ▾\';');
  return bad.then((m) => {
    globalThis.__chip = { innerHTML: '' };
    paint(m, empty, { model: 'a<b' }, false);
    assert.equal(globalThis.__chip.innerHTML, 'a<b ▾', '对照自己失效了：不转义时原样写进去');
  });
});

test('容量环：子窗格的投影不画环（环是主窗的东西）', () => {
  fresh(false);
  _HG.ctxRing = { used: 0, max: 0 };
  good.paintUsage({ snap: { state: {} } }, { tps: { ctxLive: 5 } }, true);
  assert.equal(_HG.tps, undefined, '子窗格：一个字都不写');
  good.paintUsage({ snap: { state: {} } }, { tps: { ctxLive: 5 } }, false);
  assert.equal(_HG.tps.ctxLive, 5, '主窗：落到会话页的公共状态上');
  delete _HG.ctxRing;
});

test('接线：会话流的宿主把快照与增量的会话状态交给它；子窗格那一侧不交（源码钉住）', () => {
  const main = HOST.slice(HOST.indexOf('export function createMainSide('), HOST.indexOf('// 压缩中的那几个公共状态'));
  assert.match(main, /paintSessionState\(o\.store, state, true, paintMem, onCompact\)/, '快照：整份状态');
  assert.match(main, /paintSessionState\(o\.store, d\.patch \|\| \{\}, false, paintMem, onCompact\)/, '增量的 state.updated');
  const sub = HOST.slice(HOST.indexOf('export function createSubSide('));
  assert.equal(/paintSessionState|paintUsage/.test(sub), false, '子窗格不碰主会话的忙闲、hold 旗与容量环');
});
