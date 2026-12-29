// 会话投影里的会话状态怎么落到会话页（web/js/harness/v4paint.js 的 paintSessionState）：忙闲、hold 旗、提问、
// 排队、模型名、压缩提示。这些是会话页自己的界面状态（_HG 上受管的字段），怎么画归组件；会话流的宿主
// （flow/convhost.js）收到快照与增量的 state.updated 就交给它；子代理窗格那一侧不交（那些说的是主会话）。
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
const BASE = fs.readFileSync(path.join(ROOT, 'web/js/harness/base.js'), 'utf8').replace(/\r\n/g, '\n');
// 模型名的还原规则用真的：从 base.js 按标记切出那一段（一组纯函数）拼进替身，行为在 tests/js/model-menu.test.mjs 里钉
const RULES = BASE.slice(BASE.indexOf('// <model-pick-rules>'), BASE.indexOf('// </model-pick-rules>'));
// 替身共用的调用记录：挂在 globalThis 上（替身模块之间不互相 import）；初始化放在 base.js 的替身里——
// v4paint.js 一定会加载它
const LOG = 'globalThis.__paintLog = [];\n';
stubWeb('harness/base.js', LOG + 'export const _HG = { hold: false };\n' + RULES + '\nexport { _hgModelName };\n');
// 提问卡的状态在 ask/host.js：建没建成卡由它回话（题面里带 no-card 的当没建成）
stubWeb('harness/ask/host.js', 'export function askLand(a) { globalThis.__paintLog.push(["ask", a]); return !a || a.q !== "no-card"; }\n'
  + 'export function askFinish(x) { globalThis.__paintLog.push(["askDone", x]); return false; }\n');
stubWeb('harness/fx.js', 'export const _hgCtxKey = () => "";\nexport const _hgDrawCtxRing = () => {};\n'
  + 'export function setBusy(b) { globalThis.__paintLog.push("busy:" + b); }\n');
stubWeb('harness/sessions.js', 'export const _hgQueueKey = () => "k1";\n'
  + 'export function setQueue(k, v) { globalThis.__paintLog.push(["setQueue", k, v]); }\n'
  + 'export function refreshSessions() { globalThis.__paintLog.push(["refresh"]); }\n');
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

test('提问、排队、模型名、压缩提示：各归各的入口', async () => {
  const mem = fresh(false);
  const compactions = [];
  paint(good, mem, { ask: { q: '做吗' }, ask_done: { id: 1 }, queue: [{ text: '等一下' }], model: 'glm<5>',
    compacting: true, compactT0: 123 }, false, {}, (a, t) => compactions.push([a, t]));
  assert.deepEqual(log(), [['ask', { q: '做吗' }], ['refresh'], ['askDone', { id: 1 }], ['refresh'], ['setQueue', 'k1', [{ text: '等一下' }]]],
    '提问进卡之后刷一次列表（侧栏的「待答」徽章立刻出现）、答完的那一帧收卡之后照刷（卡不在场徽章也要消失）、'
    + '排队经会话页的写入口按会话键落账（画它的组件订阅那一桶，不用谁再叫重画）');
  assert.deepEqual(_HG.queues, {}, '排队的内容不直接写到 _HG.queues 上——换引用归会话页的写入口');
  assert.equal(_HG.model, 'glm<5>');
  assert.deepEqual(compactions, [[true, 123]], '压缩的开始与起点交给调用方');
  // 建卡的说没建成（同一张卡已经在场、或者题面是空的）：不刷列表
  const again = fresh(false);
  paint(good, again, { ask: { q: 'no-card' } }, false);
  assert.deepEqual(log(), [['ask', { q: 'no-card' }]], '没建成卡就不刷列表');
  const empty = fresh(false);
  paint(good, empty, { ask: null, ask_done: 0, queue: 'not-an-array', compacting: 'yes' }, false, {}, () => compactions.push('x'));
  assert.deepEqual([log(), compactions.length], [[], 1], '空的提问不进卡、空答不收、不是数组的不当队列、不是布尔的压缩不报');
  // 模型名原样落进界面状态：它来自投影派生的文本，转义归画它的组件
  paint(good, empty, { model: 'a<b & c' }, false);
  assert.equal(_HG.model, 'a<b & c');
  // 对照：不落
  const bad = await mutant('_HG.model = _hgModelName(patch.model);', '_HG.model = "模型";');
  paint(bad, empty, { model: 'a<b' }, false);
  assert.equal(_HG.model, '模型', '变异体：投影里的模型名没落下来');
  // 对照：答完那一帧之后不刷列表——卡不在场（别的窗口答的）时侧栏的「待答」徽章要等到下一拍轮询才消失
  const quiet = fresh(false);
  paint(await mutant("    try { askFinish(patch.ask_done); } catch (e) {}\n    try { refreshSessions(); } catch (e) {}\n",
                     "    try { askFinish(patch.ask_done); } catch (e) {}\n"), quiet, { ask_done: { id: 1 } }, false);
  assert.deepEqual(log(), [['askDone', { id: 1 }]], '变异体：收卡之后没刷列表');
});

test('容量环：子窗格的投影不画环（环是主窗的东西）', () => {
  fresh(false);
  _HG.ctxRing = { used: 0, max: 0 };
  good.paintUsage({ snap: { state: {} } }, { tps: { ctxLive: 5 } }, true);
  assert.equal(_HG.tps, undefined, '子窗格：一个字都不写');
  good.paintUsage({ snap: { state: {} } }, { tps: { ctxLive: 5 } }, false);
  assert.equal(_HG.tps.ctxLive, 5, '主窗：落到会话页的公共状态上');
  _HG.ctxRing = null;
});

test('模型名：投影里的名字带着供应方标识时，落进会话页公共状态之前还原成模型名本身', async () => {
  // 这里是投影里的模型名进公共状态的唯一入口。旧会话的状态帧重放出来还带着标识；这个状态是新建会话
  // 发给后端的模型名——带标识的名字不在任何方案里，后端拒，会话建不成，而芯片上显示的名字看不出是哪来的
  const mem = fresh(false);
  paint(good, mem, { model: 'fc-a3aaaa0001/glm-5.3-flash' }, true);
  assert.equal(_HG.model, 'glm-5.3-flash', '快照：标识剥掉');
  paint(good, mem, { model: 'fc-a3aaaa0001/glm-5.4' }, false);
  assert.equal(_HG.model, 'glm-5.4', '增量：同样');
  paint(good, mem, { model: 'glm-5.3-flash' }, false);
  assert.equal(_HG.model, 'glm-5.3-flash', '本来就不带的：原样');
  paint(good, mem, { model: 'deepseek/DeepSeek-V3' }, false);
  assert.equal(_HG.model, 'deepseek/DeepSeek-V3', '用户手填的斜杠名字不是标识：原样');
  paint(good, mem, { model: 'FC-abc/x' }, false);
  assert.equal(_HG.model, 'FC-abc/x', '大小写不对的不是标识：原样');
  // 对照：写入口不过还原——带标识的名字原样进了公共状态
  const bad = await mutant('_HG.model = _hgModelName(patch.model);', '_HG.model = patch.model;');
  const m = fresh(false);
  paint(bad, m, { model: 'fc-a3aaaa0001/glm-5.3-flash' }, true);
  assert.equal(_HG.model, 'fc-a3aaaa0001/glm-5.3-flash', '变异体：标识进了公共状态');
});

test('压缩没成的收尾：投影带的标记随压缩状态一并交给调用方', async () => {
  const mem = fresh(false);
  const got = [];
  paint(good, mem, { compacting: true, compactT0: 7, compactFailed: false }, false, {}, (a, t, failed) => got.push([a, t, failed]));
  paint(good, mem, { compacting: false, compactFailed: true }, false, {}, (a, t, failed) => got.push([a, t, failed]));
  paint(good, mem, { compacting: false }, false, {}, (a, t, failed) => got.push([a, t, failed]));
  assert.deepEqual(got, [[true, 7, false], [false, undefined, true], [false, undefined, false]],
    '压成了（或没这个标记）交出去的是 false；没压成的那一拍是 true');
  // 快照带着整份状态：同一条路
  got.length = 0;
  paint(good, mem, { compacting: false, compactFailed: true }, true, {}, (a, t, failed) => got.push([a, t, failed]));
  assert.deepEqual(got, [[false, undefined, true]]);
  // 对照：标记不跟着走——调用方分不出压成没压成
  const bad = await mutant('compaction(patch.compacting, patch.compactT0, patch.compactFailed === true);',
    'compaction(patch.compacting, patch.compactT0, false);');
  const seen = [];
  paint(bad, mem, { compacting: false, compactFailed: true }, false, {}, (a, t, failed) => seen.push(failed));
  assert.deepEqual(seen, [false], '变异体：标记丢了');
});

test('接线：会话流的宿主把快照与增量的会话状态交给它；子窗格那一侧不交（源码钉住）', () => {
  const main = HOST.slice(HOST.indexOf('export function createMainSide('), HOST.indexOf('// 压缩中的那几个公共状态'));
  assert.match(main, /paintSessionState\(o\.store, state, true, paintMem, onCompact\)/, '快照：整份状态');
  assert.match(main, /paintSessionState\(o\.store, d\.patch \|\| \{\}, false, paintMem, onCompact\)/, '增量的 state.updated');
  const sub = HOST.slice(HOST.indexOf('export function createSubSide('));
  assert.equal(/paintSessionState|paintUsage/.test(sub), false, '子窗格不碰主会话的忙闲、hold 旗与容量环');
});
