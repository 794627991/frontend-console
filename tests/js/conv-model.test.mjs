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
  const Bad = await mutant('if (got) fillLeading();', 'fillLeading();');
  const r = R();
  let n = 0;
  // 要到第 10 趟之后挂着不回：变异体空转起来在这里停住，数得出要了多少回
  const w = world(t, [say(r, 't1', '做完了')], { snap: { older: true },
    loadOlder: () => { n++; return n > 10 ? new Promise(() => {}) : Promise.resolve(false); } });
  const m = w.mk(Bad);
  w.snapshot();
  await microtasks();
  assert.equal(n, 11, '变异体：没接上也一直要');
  // 正经的：没接上就要一回，停在那儿
  let k = 0;
  const w2 = world(t, [say(r, 't1', '做完了')], { snap: { older: true }, loadOlder: () => { k++; return Promise.resolve(false); } });
  const m2 = w2.mk();
  w2.snapshot();
  await turns(4);
  assert.equal(k, 1, '没接上：不再要');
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
  const Bad = await mutant('return !!(hasOlder && first && (first.loose || !first.header));',
    'return !!(hasOlder && first && !first.loose && !first.header);');
  const w2 = world(t, [line, last], { snap: { older: true }, loadOlder: () => Promise.resolve(true) });
  w2.mk(Bad);
  w2.snapshot();
  assert.deepEqual(w2.calls, [], '变异体：没取');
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
  assert.deepEqual(w.calls, [0, 0], '变异体：t1 齐了还接着为 t0 取');
});

test('对照（变异）：开头被截断也不取页——第一行的回合永远没有头，状态与工时都是空的', async (t) => {
  const Bad = await mutant('return !!(hasOlder && first && (first.loose || !first.header));', 'return false;');
  const r = R();
  const w = world(t, [say(r, 't1', '做完了')], { snap: { older: true }, loadOlder: () => Promise.resolve(true) });
  w.mk(Bad);
  w.snapshot();
  assert.deepEqual(w.calls, [], '变异体：没取');
});

test('对照（变异）：收尾之后不接着补——页到达的通知先于收尾，连锁在「older」那一步被在途的单飞挡住，只补一页就停', async (t) => {
  const Bad = await mutant('if (got) fillLeading();', '');
  const r = R();
  const w = world(t, [say(r, 't1', '做完了')], { snap: { older: true }, loadOlder: realStore([[user(r, 't1')], [head(r, 't1')]]) });
  const m = w.mk(Bad);
  w.snapshot();
  await turns(8);
  assert.deepEqual(w.calls, [0], '变异体：只补了一页');
  assert.equal(m.get().units[0].header, null, '开头那个回合还是没有头');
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
