// 会话流的展示模型仓库（web/js/harness/flow/convmodel.js）：投影的帧怎么变成展示单元的快照、哪一帧重算哪一帧
// 不重算、开头被截断的回合怎么自动补齐、取页的状态怎么报。store 换成假的（测试决定什么时候来什么帧），状态
// 推进器不经过——这里钉的是仓库「这一帧换不换快照、动到的回合重新装配、没动的复用」，推进器自己另有测试。
// 推帧的件在 tests/js/helpers/flow-fixture.mjs。每条带变异对照。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { appendRow, delta, rowMaker, stateFrame } from './helpers/flow-fixture.mjs';
import { microtasks } from './helpers/fake-clock.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/convmodel.js'), 'utf8');
const { convModel } = await web('harness/flow/convmodel.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return (await loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/convmodel.js')).convModel;
}

/** 一场：假 store + 记下取页的调用。建出来的仓库用完就销毁。 */
function world(t, rows, o = {}) {
  const listeners = [];
  const models = [];
  const calls = [];
  const wants = [];              // 每一趟要的每页行数
  const store = {
    snap: Object.assign({ rows, state: {}, seq: 0, epoch: 'e1' }, o.snap || {}),
    subscribe(fn) { listeners.push(fn); return () => listeners.splice(listeners.indexOf(fn), 1); },
    push(ev) { for (const fn of listeners.slice()) fn(ev); },
    loadOlder(until, want) {
      calls.push(until || 0);
      wants.push(want);
      return o.loadOlder ? o.loadOlder(until, store, want) : Promise.resolve(false);
    },
  };
  t.after(() => { for (const m of models.splice(0)) m.dispose(); });
  return {
    store, calls, wants,
    mk(a, b) {
      const Ctor = typeof a === 'function' ? a : convModel;
      const m = Ctor(store, Object.assign({ quiet: true, now: () => 1000 }, typeof a === 'function' ? b : a));
      models.push(m);
      return m;
    },
    snapshot(snap = store.snap) { store.snap = snap; store.push({ kind: 'snapshot', snap }); },
    older(snap) { store.snap = snap; store.push({ kind: 'older', snap }); },
  };
}

const T0 = 1730000000000;         // 一个固定的时刻（毫秒）
const R = () => rowMaker();
const user = (r, tid, text) => r(tid, 'user_input', T0, { text: text || '做个功能' });
const head = (r, tid, state) => r(tid, 'turn_header', T0, { state: state || 'success', startedAt: T0, endedAt: T0 + 9000 });
const say = (r, tid, text) => r(tid, 'assistant_text', T0, { text });
const think = (r, tid, text, streaming) => r(tid, 'reasoning', T0, { text, streaming: !!streaming });
// 一个做完的回合：头、用户消息、正文
const turn = (r, tid) => [head(r, tid, 'success'), user(r, tid), say(r, tid, '做完了')];
const keys = (m) => m.get().units.map((u) => u.key);

// 替身照真实仓库的时序：在返回之前就把这一页接上并通知（v4store 的 loadOlder 是这样）。pages 是一趟一趟要接上的行；
// 给完了之后每一趟都「没接上」
function realStore(pages) {
  return (until, store) => new Promise((ok) => setTimeout(() => {
    const page = pages.shift();
    if (!page) { ok(false); return; }
    store.snap = Object.assign({}, store.snap, { rows: page.concat(store.snap.rows) });
    store.push({ kind: 'older', snap: store.snap });
    ok(true);
  }, 0));
}
const turns = async (n) => { for (let i = 0; i < n; i++) await new Promise((ok) => setTimeout(ok, 0)); };


test('建出来先按手里已有的投影出一版：还没收到快照，视图照它画「正在加载」', (t) => {
  const w = world(t, []);
  const m = w.mk();
  const s = m.get();
  assert.equal(s.hasSnap, false);
  assert.deepEqual(s.units, []);
  assert.equal(s.empty, false, '没收到快照不算「这个会话还没有消息」');
  assert.equal(m.get(), s, '没有帧的时候快照是同一个对象');
});

test('快照到了：按行装配成展示单元；零行的快照是「还没有消息」', (t) => {
  const r = R();
  const w = world(t, turn(r, 't1'));
  const m = w.mk();
  w.snapshot();
  const s = m.get();
  assert.equal(s.hasSnap, true);
  assert.deepEqual(keys(m), ['t1']);
  assert.equal(s.empty, false);
  assert.equal(s.epoch, 'e1');
  assert.equal(s.firstRowId, 1);
  const w2 = world(t, []);
  const m2 = w2.mk();
  w2.snapshot({ rows: [], state: {} });
  assert.equal(m2.get().empty, true, '头一份就是空的');
  assert.equal(m2.get().hasSnap, true);
});

test('订阅：快照换了才通知，一帧一次；摘了就不再收', (t) => {
  const w = world(t, []);
  const m = w.mk();
  let n = 0;
  const off = m.subscribe(() => n++);
  w.snapshot();
  assert.equal(n, 1);
  w.store.push({ kind: 'status' });
  w.store.push({ kind: 'deltas', deltas: [] });
  assert.equal(n, 1, '连接状态与空帧不换快照');
  off();
  w.snapshot({ rows: [], state: {} });
  assert.equal(n, 1);
});

test('整行到达：重算；动到的回合重新装配，没动的回合还是原来那个对象', (t) => {
  const r = R();
  const rows = turn(r, 't1').concat(turn(r, 't2'));
  const w = world(t, rows);
  const m = w.mk();
  w.snapshot();
  const [a, b] = m.get().units;
  appendRow(w, user(r, 't3'));
  const s = m.get();
  assert.deepEqual(keys(m), ['t1', 't2', 't3']);
  assert.equal(s.units[0], a, 't1 没被这一帧点到：复用');
  assert.equal(s.units[1], b, 't2 同上');
  assert.notEqual(s.units[2], undefined);
  assert.equal(s.units[2].running, false, 't3 没有回合头，会话也不忙：不在跑');
});

test('做完的回合里迟来的整行：那一个回合重新装配，别的照旧复用', (t) => {
  const r = R();
  const toolRow = r('t1', 'tool_call', T0, { tool: 'Custom__Thing', status: 'success', input: {} });
  const rows = [head(r, 't1'), user(r, 't1'), toolRow, say(r, 't1', '做完了')].concat(turn(r, 't2'));
  const late = Object.assign({}, toolRow, { output: 'a.txt' });
  const w = world(t, rows);
  const m = w.mk();
  w.snapshot();
  const [a, b] = m.get().units;
  w.store.snap.rows = rows.map((x) => (x === toolRow ? late : x));
  w.store.push({ kind: 'deltas', deltas: [{ op: 'row.upserted', row: late }] });
  const toolOf = m.get().units[0].items.find((it) => it.type === 'tool');
  assert.notEqual(m.get().units[0], a, 't1 被这一帧点到：重新装配');
  assert.equal(toolOf.row.output, 'a.txt', '画面上是迟来的那一行');
  assert.equal(m.get().units[1], b, 't2 没被点到：还是原来那个对象');
});

test('忙闲变了：重算——没有回合头的回合在不在跑看会话忙闲', (t) => {
  const r = R();
  const w = world(t, [user(r, 't1')]);
  const m = w.mk();
  w.snapshot({ rows: [user(r, 't1')], state: { busy: true, curTurn: 't1' } });
  assert.equal(m.get().units[0].running, true);
  stateFrame(w, { busy: false, curTurn: '' });
  assert.equal(m.get().units[0].running, false);
});

test('最后一轮里的逐字追加：不重算展示单元，只把逐字的拍数加一', (t) => {
  const r = R();
  const th = think(r, 't1', '先想', true);
  const rows = turn(r, 't0').concat([head(r, 't1', 'running'), th]);
  const w = world(t, rows, { snap: { state: { busy: true, curTurn: 't1' } } });
  const m = w.mk();
  w.snapshot();
  const before = m.get();
  assert.equal(before.units[1].running, true);
  delta(w, th, '一想');
  const s = m.get();
  assert.equal(s.units, before.units, '展示单元没重算');
  assert.equal(s.live, before.live + 1, '逐字的拍数加一');
  assert.notEqual(s, before, '快照换了对象：订阅的视图重画');
  assert.equal(s.units[1].items[0].row.text, '先想一想', '行是就地改的：单元里的行就是账上那一行');
  assert.equal(m.view.get(), before, '结构没变：时间线订的那一份还是逐字前的那一个，它一次都不重画');
  assert.equal(m.live.get(), before.live + 1);
  appendRow(w, say(r, 't2', '新的一行'));
  assert.notEqual(m.view.get(), before, '结构变了（多了一行）：换了');
});

test('对照（变异）：逐字追加也重算——思考一秒几十拍，每拍都把展示模型重算一遍', async (t) => {
  const Bad = await mutant('if (streamingOnly(deltas, out && out.units[out.units.length - 1], rowUnit)) {', 'if (false) {');
  const r = R();
  const th = think(r, 't1', '先想', true);
  const rows = turn(r, 't0').concat([head(r, 't1', 'running'), th]);
  const w = world(t, rows, { snap: { state: { busy: true, curTurn: 't1' } } });
  const m = w.mk(Bad);
  w.snapshot();
  const before = m.get();
  delta(w, th, '一想');
  assert.notEqual(m.get().units, before.units, '变异体：重算了');
  assert.equal(m.get().live, 0);
});

test('不在最后一轮里的逐字、逐字里混着整行：照常重算；对照（变异）：只认是逐字就放过', async (t) => {
  const r = R();
  const th = think(r, 't1', '先想', true);
  const rows = [head(r, 't1', 'running'), th].concat(turn(r, 't2'));
  const piece = { op: 'row.delta', rowId: th.rowId, path: 'text', append: 'x' };
  const w = world(t, rows);
  const m = w.mk();
  w.snapshot();
  const before = m.get();
  w.store.push({ kind: 'deltas', deltas: [piece] });
  assert.notEqual(m.get().units, before.units, '这一行不在最后一轮：拿不准结构变没变，重算');
  const before2 = m.get();
  const more = rows.concat([say(r, 't2', '又一句')]).pop();
  w.store.snap.rows = rows.concat([more]);
  w.store.push({ kind: 'deltas', deltas: [piece, { op: 'row.appended', row: more }] });
  assert.notEqual(m.get().units, before2.units, '逐字里混着整行到达：重算');
  const Bad = await mutant("if (rowUnit.get(d.rowId) !== tail.key) return false;", '');
  const w2 = world(t, rows);
  const m2 = w2.mk(Bad);
  w2.snapshot();
  const before3 = m2.get();
  w2.store.push({ kind: 'deltas', deltas: [piece] });
  assert.equal(m2.get().units, before3.units, '变异体：最后一轮之外的逐字也没重算');
  assert.equal(m2.get().live, 1);
});

test('不认得的操作、没有回合号的行：拿不准就整趟重算', (t) => {
  const r = R();
  const rows = turn(r, 't1').concat(turn(r, 't2'));
  const w = world(t, rows);
  const m = w.mk();
  w.snapshot();
  w.store.push({ kind: 'deltas', deltas: [{ op: 'row.removed', fromRowId: 99 }] });
  const s = m.get();
  assert.deepEqual(keys(m), ['t1', 't2']);
  assert.equal(s.live, 0);
});

test('空快照防御：这个会话已经有内容、快照却零行——保留现有的，等下一份权威快照', (t) => {
  const r = R();
  const w = world(t, turn(r, 't1'));
  const m = w.mk();
  w.snapshot();
  const before = m.get();
  let n = 0;
  m.subscribe(() => n++);
  w.snapshot({ rows: [], state: {}, epoch: 'e2' });
  assert.equal(m.get(), before, '快照没换');
  assert.equal(n, 0);
});

test('对照（变异）：不防空快照——投影重建失败的那一下，界面上的内容全没了', async (t) => {
  const Bad = await mutant('if (!rows.length && out && out.units.length) return;', 'if (false) return;');
  const r = R();
  const w = world(t, turn(r, 't1'));
  const m = w.mk(Bad);
  w.snapshot();
  w.snapshot({ rows: [], state: {}, epoch: 'e2' });
  assert.deepEqual(m.get().units, [], '变异体：清空了');
  assert.equal(m.get().empty, true);
});

test('快照从回合中间截断：开头那个回合在手里没有头，自动再取一页把它补齐；补齐了就不再取', async (t) => {
  const r = R();
  const rows = [user(r, 't1'), say(r, 't1', '做完了'), user(r, 't2'), say(r, 't2', '好')];
  const w = world(t, rows, { snap: { older: true }, loadOlder: realStore([[head(r, 't1')]]) });
  const m = w.mk();
  w.snapshot();
  assert.equal(m.get().units[0].header, null, 't1 没有头');
  assert.deepEqual(w.calls, [0], '取一页');
  assert.equal(w.wants[0], 200, '补齐用大页：一个回合上千行时，按默认的一页要来回十几次才见得到头');
  assert.equal(m.get().loading, true, '在途');
  await turns(6);
  assert.ok(m.get().units[0].header, '这一页把 t1 的头带来了');
  assert.equal(m.get().loading, false);
  assert.deepEqual(w.calls, [0], '补齐了：不再取');
  assert.equal(w.calls[0], 0, '不是一路往前取，只取一页');
});

test('补了一页开头还是被截断的：接着取；取到投影的第一行才停', async (t) => {
  const r = R();
  const rows = [say(r, 't1', '做完了'), user(r, 't2')];
  // 真实的时序：页到达的通知先于这一趟收尾（仓库在返回之前就通知）——连锁靠收尾之后那一步接上
  const w = world(t, rows, { snap: { older: true }, loadOlder: realStore([[user(r, 't1')], [head(r, 't1')]]) });
  const m = w.mk();
  w.snapshot();
  assert.equal(m.get().loading, true);
  await turns(10);
  assert.ok(m.get().units[0].header, '两页之后开头那个回合有头了');
  assert.deepEqual(w.calls, [0, 0], '第一页还是截断的：再取；有头了：停');
  assert.deepEqual(w.wants, [200, 200], '两趟都是补齐用的大页');
  assert.equal(m.get().loading, false);
  // 前头到头了却还是没有头（最早的回合本来就没有头）：不取了
  const w2 = world(t, [say(r, 't9', '早')], { snap: { older: false }, loadOlder: () => Promise.resolve(true) });
  w2.mk();
  w2.snapshot();
  assert.deepEqual(w2.calls, [], '前头没有页了：不取');
});

test('对照（变异）：收尾之后不看接没接上就接着要——没接上时同一页被无限地要下去', async (t) => {
  const Bad = await mutant('if (got) { o.fill(); return; }', 'o.fill();');
  const r = R();
  let n = 0;
  // 要到第 10 趟之后挂着不回：变异体空转起来在这里停住，数得出要了多少回
  const w = world(t, [say(r, 't1', '做完了')], { snap: { older: true },
    loadOlder: () => { n++; return n > 10 ? new Promise(() => {}) : Promise.resolve(false); } });
  const m = w.mk(Bad);
  w.snapshot();
  await microtasks();
  assert.equal(n, 11, '变异体：没接上也一直要');
  // 正经的：没接上只为这份开头再要一回，还接不上就停在那儿
  let k = 0;
  const w2 = world(t, [say(r, 't1', '做完了')], { snap: { older: true }, loadOlder: () => { k++; return Promise.resolve(false); } });
  const m2 = w2.mk();
  w2.snapshot();
  await turns(4);
  assert.equal(k, 2, '没接上再试一回，还接不上：不再要');
  assert.equal(m2.get().loading, false);
  assert.equal(m2.get().older, true, '前头还有页：下次滚到顶再取');
});

test('补齐越过了那个回合的头、顺带带回更早回合的尾巴：收工，不为更早的回合接着取', async (t) => {
  const r = R();
  const t0 = say(r, 't0', '更早的尾巴');
  const h1 = head(r, 't1');
  const u1 = user(r, 't1');
  const last = say(r, 't1', '做完了');
  const w = world(t, [last], { snap: { older: true }, loadOlder: realStore([[t0, h1, u1]]) });
  const m = w.mk();
  w.snapshot();
  await turns(8);
  assert.deepEqual(w.calls, [0], '只补一页：那一页里有 t1 的头，也有更早的 t0 的尾巴');
  assert.equal(m.get().units[0].turnId, 't0');
  assert.equal(m.get().units[0].header, null, '窗口顶上露出来一个没有头的回合：定格的，滚到顶预取时再补');
  assert.ok(m.get().units[1].header, '要补齐的那个回合有头了');
  assert.equal(m.get().loading, false);
});

test('补齐收工之后，滚到顶预取带回的还是那个没有头的回合的中间：接着把它补齐（大页），补到它的头', async (t) => {
  const r = R();
  const h0 = head(r, 't0');
  const e0 = say(r, 't0', '还要更早');
  const t0 = say(r, 't0', '更早的尾巴');
  const h1 = head(r, 't1');
  const u1 = user(r, 't1');
  const last = say(r, 't1', '做完了');
  const w = world(t, [last], { snap: { older: true }, loadOlder: realStore([[t0, h1, u1], [e0], [h0]]) });
  const m = w.mk();
  w.snapshot();
  await turns(8);
  assert.deepEqual(w.calls, [0], '第一趟：t1 齐了就收工');
  assert.equal(await m.loadOlder(), true, '预取一趟');
  await turns(10);
  assert.deepEqual(w.calls, [0, 0, 0]);
  assert.deepEqual(w.wants, [200, undefined, 200], '补齐一趟、预取一趟、补齐一趟');
  assert.ok(m.get().units[0].header, 't0 也有头了');
  assert.equal(m.get().loading, false);
});

test('开头是一截分割线（它所属的回合还没到）：照样取页，补到它并进那个回合、那个回合有了头为止', async (t) => {
  const r = R();
  const line = r('', 'marker', T0, { mkind: 'renew', text: '上下文压缩' });
  const h1 = head(r, 't1');
  const u1 = user(r, 't1');
  const last = say(r, 't1', '做完了');
  const w = world(t, [line, last], { snap: { older: true }, loadOlder: realStore([[h1, u1]]) });
  const m = w.mk();
  assert.equal(m.get().units[0].loose, true, '手里还没有它可并的回合');
  w.snapshot();
  await turns(8);
  assert.deepEqual(w.calls, [0], '开头不完整：取一页');
  assert.deepEqual(keys(m), ['t1']);
  assert.ok(m.get().units[0].header);
  assert.equal(m.get().units[0].rows.some((x) => x === line), true, '分割线并进了它的回合');
  assert.equal(m.get().loading, false);
  // 对照：开头是散段就不补——那条分割线孤零零挂在顶上，它所属的回合要滚到顶才来
  const Bad = await mutant('return !!(hasOlder && first && !first.gap && (first.loose || !first.header));',
    'return !!(hasOlder && first && !first.gap && !first.loose && !first.header);');
  const w2 = world(t, [line, last], { snap: { older: true }, loadOlder: () => Promise.resolve(true) });
  w2.mk(Bad);
  w2.snapshot();
  assert.deepEqual(w2.calls, [], '变异体：没取');
});

// 没有回合号的原始输出行：基座在一回合收口之后才打出来的东西（一段报错堆栈），不成单元
const raws = (r, n, from = 1) => Array.from({ length: n }, (_, i) => r('', 'marker', T0, { mkind: 'raw', text: '    at frame ' + (from + i) }));
// 一页一页往前取的替身：每页给 { rows, more }（more 是取完这一页之后前头还有没有）
function paged(pages) {
  return (until, store) => new Promise((ok) => setTimeout(() => {
    const pg = pages.shift();
    if (!pg) { ok(false); return; }
    store.snap = Object.assign({}, store.snap, { rows: pg.rows.concat(store.snap.rows), older: !!pg.more });
    store.push({ kind: 'older', snap: store.snap });
    ok(true);
  }, 0));
}

test('首屏一窗全是没有回合号的原始输出行：一个单元都没有、前头还有，照样往前取——取到出现单元为止，不再当成空会话', async (t) => {
  const r = R();
  const w = world(t, raws(r, 3), { snap: { older: true }, loadOlder: realStore([turn(r, 't1')]) });
  const m = w.mk();
  w.snapshot();
  assert.deepEqual(m.get().units, [], '原始输出行不成单元');
  assert.equal(m.get().empty, true, '此刻看起来是空的');
  assert.deepEqual(w.calls, [0], '一个单元都没有也取一页');
  assert.equal(w.wants[0], 200, '补页用大页');
  await turns(6);
  assert.deepEqual(keys(m), ['t1'], '那一页里有回合');
  assert.ok(m.get().units[0].header, '它的头在');
  assert.deepEqual([m.get().empty, m.get().loading], [false, false]);
  assert.deepEqual(w.calls, [0], '有单元了：不再取');
});

test('取回来的还是原始输出行：接着取；取到头了（前头没有了）才停在那个空态', async (t) => {
  const r = R();
  const w = world(t, raws(r, 2, 5), { snap: { older: true }, loadOlder: paged([
    { rows: raws(r, 2, 3), more: true }, { rows: raws(r, 2, 1), more: false },
  ]) });
  const m = w.mk();
  w.snapshot();
  await turns(12);
  assert.deepEqual(w.calls, [0, 0], '第一页到了还是没有单元、前头还有：再取一页');
  assert.deepEqual([m.get().units.length, m.get().empty, m.get().snap.older, m.get().loading], [0, true, false, false],
    '到头了：这时才是真的没有可画的内容');
});

test('一个单元都没有但取不到页（接口失败）：再试一回就停，不空转', async (t) => {
  const r = R();
  const w = world(t, raws(r, 2), { snap: { older: true }, loadOlder: () => Promise.resolve(false) });
  const m = w.mk();
  w.snapshot();
  await turns(6);
  assert.deepEqual(w.calls, [0, 0], '没接上为这份开头再试一回，还接不上：停');
  assert.equal(m.get().empty, true);
});

test('真空会话（零行的快照）：不取页', (t) => {
  const r = R();
  const w = world(t, []);
  const m = w.mk();
  w.snapshot({ rows: [], state: {}, epoch: 'e1' });
  assert.deepEqual([m.get().empty, w.calls], [true, []]);
});

test('对照（变异）：一个单元都不取——首屏全是原始输出行的会话被当成空的，前头的历史翻不到', async (t) => {
  const Bad = await mutant('if (out.older && !out.units.length) {', 'if (false) {');
  const r = R();
  const w = world(t, raws(r, 3), { snap: { older: true }, loadOlder: realStore([turn(r, 't1')]) });
  const m = w.mk(Bad);
  w.snapshot();
  await turns(6);
  assert.deepEqual(w.calls, [], '变异体：没取');
  assert.equal(m.get().empty, true, '变异体：停在空态');
});

test('零行的快照却还说前头有（服务端不该这么给）：没有首行号可对照，不取页', (t) => {
  const r = R();
  const w = world(t, [], { snap: { older: true } });
  const m = w.mk();
  w.snapshot();
  assert.deepEqual(w.calls, []);
  assert.equal(m.get().empty, true);
});

test('取回来的一页一行都接不上（全是手里已有的行）、服务端却还说前头有：为这份开头再试一回就停，不空转', async (t) => {
  const r = R();
  // 照真实仓库的时序：接不上任何行时行与首行号都不变、older 照服务端说的置真、照常通知，然后这一趟才收尾（返回没接上）
  const w = world(t, raws(r, 3), { snap: { older: true }, loadOlder: () => new Promise((ok) => setTimeout(() => {
    w.store.snap = Object.assign({}, w.store.snap, { older: true });
    w.store.push({ kind: 'older', snap: w.store.snap });
    ok(false);
  }, 0)) });
  const m = w.mk();
  w.snapshot();
  await turns(12);
  assert.deepEqual(w.calls, [0, 0], '页到达的那一下在途还没收、被单飞挡回；收尾时没接上，为这份开头再试一回，还接不上：停');
  assert.equal(m.get().loading, false);
});

// 垫片先到、权威快照随后把它换掉的那一场（切回一个首屏全是原始输出行的会话）：垫片发起的取页在途时权威快照到了
// （同一份开头、还是 0 个单元），这一趟被仓库作废、回来没接上；之后的每一趟照常接上 page 并通知
function voidedWorld(t) {
  const r = R();
  const page = turn(r, 't1');                 // 更早的那个回合：行号在垫片之前
  const pad = raws(r, 3);
  const w = world(t, pad, { snap: { older: true }, loadOlder: realStore([false, page]) });
  return {
    w,
    async play(Ctor) {
      const m = w.mk(Ctor);
      w.snapshot();                                                   // 垫片：全是原始输出行 → 发起取页
      w.snapshot({ rows: pad, state: {}, epoch: 'e1', older: true }); // 权威快照
      await turns(12);
      return m;
    },
  };
}

test('在途的取页被随后到达的快照作废（垫片先到、权威快照随后）：没接上之后再判一回，新快照照常补页——不停在空会话', async (t) => {
  const { w, play } = voidedWorld(t);
  const m = await play();
  assert.deepEqual(w.calls, [0, 0], '垫片发起一回（权威快照到的时候在途、被单飞挡回）；被作废没接上之后再试一回');
  assert.deepEqual(keys(m), ['t1'], '再试的那一回接上了');
  assert.deepEqual([m.get().empty, m.get().loading], [false, false]);
});

test('对照（变异）：没接上之后不再判——被权威快照作废的那一轮补页就丢了，会话停在空态', async (t) => {
  const Bad = await mutant('if (retryOnMiss && o.hasOut() && o.retry()) o.fill();', '');
  const { w, play } = voidedWorld(t);
  const m = await play(Bad);
  assert.deepEqual(w.calls, [0], '变异体：被作废之后没有再试');
  assert.equal(m.get().empty, true, '变异体：停在空态');
});

test('「再试一回」用掉之后新快照到了：名额清零——新快照那一轮没接上照样再试一回，不停在空态', async (t) => {
  // 三趟都没接上（在途时被下一份快照作废、接口失败都算），第四趟才接上
  const setup = (Ctor) => {
    const r = R();
    const page = turn(r, 't1');
    const pad = raws(r, 3);
    const w = world(t, pad, { snap: { older: true }, loadOlder: realStore([false, false, false, page]) });
    const m = w.mk(Ctor);
    w.snapshot();
    return { w, m, pad };
  };
  const a = setup();
  await turns(4);
  assert.deepEqual(a.w.calls, [0, 0], '同一份开头：首发加再试，停');
  assert.equal(a.m.get().empty, true, '还没接上：此刻是空的');
  a.w.snapshot({ rows: a.pad, state: {}, epoch: 'e1', older: true });   // 新快照：同一份开头，还是 0 个单元
  await turns(12);
  assert.deepEqual(a.w.calls, [0, 0, 0, 0], '换了一份快照：新快照触发一回、没接上再试一回，第四趟接上');
  assert.deepEqual(keys(a.m), ['t1']);
  assert.deepEqual([a.m.get().empty, a.m.get().loading], [false, false]);
  // 对照（变异）：换快照不清名额——新快照那一轮没接上就不再试，还是停在空态
  const Bad = await mutant('lead.reset();', '');
  const b = setup(Bad);
  await turns(4);
  b.w.snapshot({ rows: b.pad, state: {}, epoch: 'e1', older: true });
  await turns(12);
  assert.deepEqual(b.w.calls, [0, 0, 0], '变异体：新快照之后没再试');
  assert.equal(b.m.get().empty, true, '变异体：停在空态');
});

test('销毁之后在途的取页才回来：不管接没接上都不再往前取', async (t) => {
  const setup = (Ctor) => {
    const r = R();
    const w = world(t, raws(r, 3), { snap: { older: true }, loadOlder: realStore([false, turn(r, 't1')]) });
    const m = w.mk(Ctor);               // 垫片在手：发起第一趟
    w.snapshot();
    return { w, m };
  };
  const a = setup();
  a.m.dispose();                        // 切走了
  await turns(8);
  assert.deepEqual(a.w.calls, [0], '那一趟回来没接上：销毁了就不再试');
  // 对照（变异）：不看销毁——已经切走的视图还去要页（没接上再试一回；接上之后手里那份过期的快照又让续链发一趟）
  const Bad = await mutant('retry: () => !disposed && !!out && lead.retry(out.firstRowId),',
    'retry: () => !!out && lead.retry(out.firstRowId),');
  const b = setup(Bad);
  b.m.dispose();
  await turns(8);
  assert.deepEqual(b.w.calls, [0, 0, 0], '变异体：销毁了还去要');
});

test('对照（变异）：补齐不锁定回合、每次照首行所在的回合重判——越过头也不停，更早的回合被一路补下去', async (t) => {
  const Bad = await mutant('if (!fillFor) fillFor = out.units[0].turnId;', 'fillFor = out.units[0].turnId;');
  const r = R();
  const t0 = say(r, 't0', '更早的尾巴');
  const h1 = head(r, 't1');
  const u1 = user(r, 't1');
  const last = say(r, 't1', '做完了');
  const w = world(t, [last], { snap: { older: true }, loadOlder: realStore([[t0, h1, u1]]) });
  const m = w.mk(Bad);
  w.snapshot();
  await turns(8);
  // 第三趟是没接上之后的再试一回（替身的页给完了）：变异体把更早的 t0 也当成要补齐的，没接上还再要
  assert.deepEqual(w.calls, [0, 0, 0], '变异体：t1 齐了还接着为 t0 取，没接上再试一回');
});

test('对照（变异）：开头被截断也不取页——第一行的回合永远没有头，状态与工时都是空的', async (t) => {
  const Bad = await mutant('return !!(hasOlder && first && !first.gap && (first.loose || !first.header));', 'return false;');
  const r = R();
  const w = world(t, [say(r, 't1', '做完了')], { snap: { older: true }, loadOlder: () => Promise.resolve(true) });
  w.mk(Bad);
  w.snapshot();
  assert.deepEqual(w.calls, [], '变异体：没取');
});

test('接上了的那一趟只续链、不占「再试一回」的名额：之后同一份开头的取页被作废，照样再试一回，补到头为止', async (t) => {
  // 第一页接上了（开头还是截断的），第二趟没接上，第三页才有头
  const setup = (Ctor) => {
    const r = R();
    const w = world(t, [say(r, 't1', '做完了')], { snap: { older: true }, loadOlder: realStore([[user(r, 't1')], false, [head(r, 't1')]]) });
    const m = w.mk(Ctor);
    w.snapshot();
    return { w, m };
  };
  const a = setup();
  await turns(10);
  assert.deepEqual(a.w.calls, [0, 0, 0], '接上一页、没接上再试一回、补到头');
  assert.ok(a.m.get().units[0].header, '开头那个回合有头了');
  // 对照（变异）：收尾之后不看接没接上，接上的那一趟也走到「再试一回」那儿——名额被它占了，没接上之后不再试，
  // 开头停在截断的地方
  const Bad = await mutant('if (got) { o.fill(); return; }', '');
  const b = setup(Bad);
  await turns(10);
  assert.deepEqual(b.w.calls, [0, 0], '变异体：没接上之后不再试');
  assert.equal(b.m.get().units[0].header, null, '变异体：开头那个回合还是没有头');
});

test('取到某一行在手里为止（导轨点了窗口之外的一个回合）：行号原样交给仓库；那一页到了，那个回合就在展示单元里', async (t) => {
  const r = R();
  const last = turn(r, 't9')[0];
  const w = world(t, [last], { snap: { older: true }, loadOlder: realStore([turn(rowMaker(), 't1')]) });
  const m = w.mk();
  assert.deepEqual(keys(m), ['t9']);
  assert.equal(await m.loadOlder(3), true);
  assert.deepEqual(w.calls, [3], '取到第 3 行在手里为止');
  assert.deepEqual(keys(m), ['t1', 't9']);
  assert.equal(m.get().loading, false, '取完收起加载条');
});

test('取页：在途时谁要都是同一张回执；状态报给视图；前头没有页、或者投影是空的就不去取', async (t) => {
  const r = R();
  const w = world(t, turn(r, 't1'), { snap: { older: true }, loadOlder: () => Promise.resolve(true) });
  const m = w.mk();
  w.snapshot();
  const p1 = m.loadOlder();
  const p2 = m.loadOlder(1);
  assert.equal(p2, p1, '同一张回执');
  assert.equal(m.get().loading, true);
  assert.deepEqual(w.calls, [0], '在途时导轨要的「一路取到某一行」不另发起：拿同一张回执；那一行已经在手里，收尾后也不再取');
  assert.equal(w.wants[0], undefined, '滚到顶取的那种：每页行数用服务端的默认值');
  await p1;
  assert.equal(m.get().loading, false);
  assert.deepEqual(w.calls, [0]);
  const w2 = world(t, [], { snap: { older: true }, loadOlder: () => Promise.resolve(true) });
  const m2 = w2.mk();
  w2.snapshot();
  assert.deepEqual(await m2.loadOlder(), false);
  w2.snapshot({ rows: turn(r, 't1'), state: {} });
  assert.deepEqual(await m2.loadOlder(1), false, '前头没有页了');
  assert.deepEqual(w2.calls, [], '不去取');
});

test('对照（变异）：取页不单飞——滚到顶连着要几回，同一页叠上来好几遍', async (t) => {
  const Bad = await mutant("if (loading) {\n      if (until) want.add(until);\n      return loading;\n    }\n", '');
  const r = R();
  let n = 0;
  const w = world(t, turn(r, 't1'), { snap: { older: true },
                                      loadOlder: () => { n++; return new Promise((ok) => setTimeout(() => ok(true), 0)); } });
  const m = w.mk(Bad);
  w.snapshot();
  const p1 = m.loadOlder();
  const p2 = m.loadOlder();
  assert.notEqual(p2, p1, '变异体：各走各的');
  assert.equal(n, 2);
  await Promise.all([p1, p2]);
});

test('取页没接上：前头还有页，状态照旧回到「没在途」', async (t) => {
  const r = R();
  const w = world(t, turn(r, 't1'), { snap: { older: true } });
  const m = w.mk();
  w.snapshot();
  assert.equal(m.get().older, true);
  assert.deepEqual(await m.loadOlder(), false);
  assert.equal(m.get().loading, false);
  assert.equal(m.get().older, true, '没接上：前头还有');
});

test('压缩提示：什么时候开始、什么时候结束都报给视图；状态没变不通知', (t) => {
  const w = world(t, []);
  const m = w.mk({ now: () => 5000 });
  w.snapshot();
  let n = 0;
  m.subscribe(() => n++);
  m.setCompact(false);
  assert.equal(n, 0, '本来就没在压缩');
  m.setCompact(true);
  assert.deepEqual(m.get().compact, { active: true, t0: 5000, used: 0 });
  m.setCompact(true);
  assert.deepEqual(m.get().compact, { active: true, t0: 5000, used: 0 }, '已经在压缩、没给起点：沿用原来的');
  assert.equal(n, 1, '状态没变：不通知');
  m.setCompact(true, 9000);
  assert.deepEqual(m.get().compact, { active: true, t0: 9000, used: 0 }, '又来一次「开始」带了起点：以它为准');
  assert.equal(n, 2);
  m.setCompact(true, 9000, 42000);
  assert.deepEqual(m.get().compact, { active: true, t0: 9000, used: 42000 }, '压缩前的规模到了：提示里带上');
  assert.equal(n, 3);
  m.setCompact(false);
  assert.equal(m.get().compact, null);
  assert.equal(n, 4);
  m.setCompact(false);
  assert.equal(n, 4, '已经结束了：不通知');
});

test('过了午夜：日期变了就通知视图（做完的回合上的时刻要改写）；同一天不通知', (t) => {
  let at = new Date(2026, 11, 12, 23, 59, 50).getTime();
  const w = world(t, []);
  const m = w.mk({ now: () => at });
  w.snapshot();
  let n = 0;
  m.subscribe(() => n++);
  m.tick();
  assert.equal(n, 0, '还是这一天');
  at += 20000;
  m.tick();
  assert.equal(n, 1);
  assert.equal(m.get().day, '2026/11/13');
});

test('订阅者出的错不伤仓库：报出来，别的订阅者照常收到', (t) => {
  const w = world(t, []);
  const m = w.mk({ quiet: false });
  const said = console.error;
  const errs = [];
  console.error = (...a) => errs.push(String(a[0]));
  t.after(() => { console.error = said; });
  let got = 0;
  m.subscribe(() => { throw new Error('视图炸了'); });
  m.subscribe(() => got++);
  w.snapshot();
  assert.equal(got, 1);
  assert.equal(errs.length, 1);
  assert.match(errs[0], /订阅者出错/);
});

test('销毁之后：帧一概不理，不再通知', (t) => {
  const r = R();
  const w = world(t, []);
  const m = w.mk();
  w.snapshot();
  let n = 0;
  m.subscribe(() => n++);
  m.dispose();
  w.snapshot({ rows: turn(r, 't1'), state: {} });
  assert.equal(n, 0);
  assert.deepEqual(m.get().units, []);
});
