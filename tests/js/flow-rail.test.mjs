// 回合导航轨（harness/flow/ 的 railmodel、rail 与展示模型给的刻度）：刻度怎么来（快照带的回合清单 + 之后新到的提问）、
// 此刻高亮哪一枚、点一枚去哪儿、窗口之外的那一枚怎么等历史、跳过去的落点怎么校准；刻度画出来是什么样。
// 跳转本身要真实排版与虚拟器，在回归探针里拿超大会话两个数据源逐枚点着验（tests/regression/big_probe.py）。
// 每条带变异对照。只依赖 Node 内置模块与工程 vendor，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { install } from './helpers/fake-dom.mjs';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { rowMaker } from './helpers/flow-fixture.mjs';

const ROOT = projectRoot;
install();
const render = await serverRenderer();
const { createElement } = await import('react');
const M = await web('harness/flow/railmodel.js');
const { convModel } = await web('harness/flow/convmodel.js');
const { RailTicks } = await web('harness/flow/rail.js');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/railmodel.js'), 'utf8');
const SRC_MODEL = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/convmodel.js'), 'utf8');

/** 改坏一处纯逻辑再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + from.slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/railmodel.js');
}
/** 改坏展示模型里同步刻度的那一处再加载。 */
async function mutantModel(from, to) {
  const bad = SRC_MODEL.replace(from, to);
  assert.notEqual(bad, SRC_MODEL, '变异没有命中：' + from.slice(0, 60));
  return (await loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/convmodel.js')).convModel;
}

// ---- 纯逻辑 ----

// 服务端的清单：三个有提问的回合，第一行分别是 11、31、61 行，提问紧跟在头后面
const TURNS = [
  { t: 't1', f: 11, u: 12, x: '看看甲' },
  { t: 't2', f: 31, u: 32, x: '看看乙\n再来一行' },
  { t: 't3', f: 61, u: 62, x: '只有附件' },
];
const TICKS = M.railTicks(TURNS);

test('刻度：快照带的回合清单一项一枚，记回合号、第一行、提问行与预览；预览压成一行、太长截到 160', () => {
  assert.deepEqual(TICKS, [
    { key: 't1', at: 11, rowId: 12, text: '看看甲' },
    { key: 't2', at: 31, rowId: 32, text: '看看乙 再来一行' },
    { key: 't3', at: 61, rowId: 62, text: '只有附件' },
  ]);
  assert.equal(M.railTicks([{ t: 't9', f: 1, u: 2, x: '字'.repeat(200) }])[0].text, '字'.repeat(160) + '…', '太长的预览截到 160');
  assert.equal(M.railTicks([{ t: 't9', f: 1, u: 2, x: '' }])[0].text, '', '只有附件没有字的提问预览是空的');
  assert.deepEqual([M.railTicks(undefined), M.railTicks(null)], [[], []], '快照没带清单就没有刻度');
});

test('对照：刻度记的「第一行」写成了提问行', async () => {
  const bad = await mutant('tickOf(t.t, t.f, t.u, t.x)', 'tickOf(t.t, t.u, t.u, t.x)');
  assert.deepEqual(bad.railTicks(TURNS).map((t) => t.at), [12, 32, 62], '变异体：三个回合的第一行都成了提问行');
});

test('两份刻度一样不一样：逐项比；引用相同、内容相同都算一样', () => {
  const same = M.railTicks(TURNS);
  assert.equal(M.sameTicks(TICKS, TICKS), true);
  assert.equal(M.sameTicks(TICKS, same), true, '内容一样、不是同一个对象');
  assert.equal(M.sameTicks(TICKS, []), false, '枚数不同');
  assert.deepEqual([
    M.sameTicks(TICKS, [{ key: 't1', at: 12, rowId: 12, text: '看看甲' }].concat(TICKS.slice(1))),          // 第一行不同
    M.sameTicks(TICKS, TICKS.slice(0, 2).concat([{ key: 't3', at: 61, rowId: 63, text: '只有附件' }])),     // 提问行不同
    M.sameTicks(TICKS, TICKS.slice(0, 2).concat([{ key: 't3', at: 61, rowId: 62, text: '改了' }])),          // 预览不同
  ], [false, false, false]);
});

test('对照：只比枚数', async () => {
  const bad = await mutant('return a === b || (a.length === b.length && a.every((t, i) => {',
    'return a === b || a.length === b.length || (a.length === b.length && a.every((t, i) => {');
  assert.equal(bad.sameTicks(TICKS, TICKS.slice(0, 2).concat([{ key: 't3', at: 61, rowId: 62, text: '改了' }])), true, '变异体：预览改了也报一样');
});

test('这一帧里是不是一条新到的提问：追加上来的用户消息、有回合号、不是压缩续接的总结', () => {
  const CONT = 'This session is being continued from a previous conversation that ran out of context';
  const row = (patch) => Object.assign({ rowId: 5, turnId: 't3', kind: 'user_input', text: '接着做' }, patch);
  assert.equal(M.newAsk({ op: 'row.appended', row: row() }), true);
  assert.equal(M.newAsk({ op: 'row.appended', row: row({ text: '  ' + CONT }) }), false, '续接总结不是提问');
  assert.deepEqual([
    M.newAsk({ op: 'row.upserted', row: row() }),                 // 对账换上来的：不是新到的
    M.newAsk({ op: 'row.appended', row: row({ turnId: '' }) }),    // 没有回合号
    M.newAsk({ op: 'row.appended', row: row({ kind: 'tool_call' }) }),
    M.newAsk({ op: 'row.delta', rowId: 5, path: 'text', append: '字' }),
    M.newAsk(undefined),
  ], [false, false, false, false, false]);
});

test('对照：压缩续接的总结也当成新到的提问', async () => {
  const bad = await mutant("return !!(row && row.kind === 'user_input' && row.turnId && !isContinued(row));",
    "return !!(row && row.kind === 'user_input' && row.turnId);");
  const cont = 'This session is being continued from a previous conversation that ran out of context';
  assert.equal(bad.newAsk({ op: 'row.appended', row: { rowId: 5, turnId: 't3', kind: 'user_input', text: cont } }), true, '变异体');
});

test('此刻高亮哪一枚：贴底是最后一枚；读在没有提问的回合上是它前面最近的那枚，前面一枚都没有亮第一枚', () => {
  assert.equal(M.railActive(TICKS, 61, false), 2, '正好在第三问的起点上');
  assert.equal(M.railActive(TICKS, 45, false), 1, '读在第二回合中间');
  assert.equal(M.railActive(TICKS, 95, false), 2, '读在后面没有提问的大回合上：亮的还是第三枚');
  assert.equal(M.railActive(TICKS, 5, false), 0, '窗口开头截在第一问之前：前面一枚都没有');
  assert.equal(M.railActive(TICKS, 0, true), 2, '贴底');
  assert.equal(M.railActive([], 0, false), -1, '没有刻度');
});

test('对照：高亮只认正好落在刻度上的，读到它后面就不亮', async () => {
  const bad = await mutant('let k = 0;\n  for (let i = 0; i < ticks.length && ticks[i].at <= at; i++) k = i;\n  return k;\n',
    'let k = -1;\n  for (let i = 0; i < ticks.length && ticks[i].at <= at; i++) k = i;\n  return k;\n');
  assert.equal(bad.railActive(TICKS, 5, false), -1, '变异体：开头那一截什么都不亮');
  const edge = await mutant('ticks[i].at <= at; i++) k = i;', 'ticks[i].at < at; i++) k = i;');
  assert.equal(edge.railActive(TICKS, 61, false), 1, '变异体：正好在起点上的那一枚不亮');
});

test('点一枚去哪儿：开头在手里的回合现在跳，最后一轮的那一枚是贴底；窗口之外的那一枚先取历史、取到它的第一行为止', () => {
  // 手里有 t2（最后一轮）与它前面的 t9；t1、t3 都不在手里
  const units = [{ key: 't9', rows: [{ rowId: 50 }] }, { key: 't2', rows: [{ rowId: 31 }] }];
  assert.deepEqual(M.railTarget(TICKS, units, 0), { key: 't1', bottom: false, need: 11 }, '窗口之外：取到第 11 行');
  assert.deepEqual(M.railTarget(TICKS, units, 1), { key: 't2', bottom: true, need: 0 }, '最后一轮：贴底');
  assert.equal(M.railTarget(TICKS, units, 3), null, '没有这一枚');
  // 窗口正是从 t2 中间截断的：后半截在手里，那一问不在——照样先取到它的第一行
  assert.deepEqual(M.railTarget(TICKS, [{ key: 't2', rows: [{ rowId: 40 }] }, { key: 't9', rows: [{ rowId: 90 }] }], 1),
    { key: 't2', bottom: false, need: 31 }, '截断的那个回合：取到第 31 行');
  // 最后一轮自己被截断（首屏只有它的后半截）：先取，到了再贴底
  assert.deepEqual(M.railTarget(TICKS, [{ key: 't3', rows: [{ rowId: 70 }] }], 2), { key: 't3', bottom: true, need: 61 });
  // 开头几个没有回合号的散段不算任何回合的开头
  assert.deepEqual(M.railTarget(TICKS, [{ key: 't1', loose: true, rows: [{ rowId: 11 }] }], 0), { key: 't1', bottom: true, need: 11 });
  // 最后一轮没有提问时，末一枚不是贴底；手里有那个回合就不用取
  const hand = [{ key: 't1', rows: [{ rowId: 11 }] }, { key: 't3', rows: [{ rowId: 61 }] }, { key: 't9', rows: [{ rowId: 90 }] }];
  assert.deepEqual(M.railTarget(TICKS, hand, 0), { key: 't1', bottom: false, need: 0 });
  assert.deepEqual(M.railTarget(TICKS, hand, 1), { key: 't2', bottom: false, need: 31 });
  assert.deepEqual(M.railTarget(TICKS, hand, 2), { key: 't3', bottom: false, need: 0 });
});

test('对照：在手里也要取历史 / 最后一轮不贴底', async () => {
  const hand = [{ key: 't1', rows: [{ rowId: 11 }] }, { key: 't9', rows: [{ rowId: 90 }] }];
  const fetch = await mutant('need: whole ? 0 : t.at', 'need: t.at');
  assert.equal(fetch.railTarget(TICKS, hand, 0).need, 11, '变异体：回合开头在手里也报要取');
  const cut = await mutant('mine.rows[0].rowId <= t.at;', 'true;');
  assert.equal(cut.railTarget(TICKS, [{ key: 't1', rows: [{ rowId: 14 }] }], 0).need, 0,
    '变异体：从中间截断的回合也当成开头在手里，直接跳过去看不到那一问');
  const flat = await mutant('bottom: !!(last && last.key === t.key)', 'bottom: false');
  const last = [{ key: 't2', rows: [{ rowId: 31 }] }];
  assert.deepEqual(flat.railTarget(TICKS, last, 1), { key: 't2', bottom: false, need: 0 }, '变异体：最后一轮那一枚不贴底');
});

test('点了窗口之外的那一枚，每一步做什么：到了就跳；有页在途等着；没有就再发起一趟；到头了还没有、趟数用完了就放弃', () => {
  const step = (tries, o) => M.waitStep(tries, Object.assign({ has: false, older: true, loading: false }, o));
  assert.equal(step(1, { has: true, older: false, loading: true }), 'jump', '到了手里：别的都不看');
  assert.equal(step(1, { loading: true }), 'wait');
  assert.equal(step(1, {}), 'fetch');
  assert.equal(step(1, { older: false }), 'give', '已经取到头了还没有这个回合');
  assert.equal(step(M.FETCH_TRIES, {}), 'give', '趟数用完了');
  assert.equal(step(M.FETCH_TRIES - 1, {}), 'fetch', '还差一趟');
});

test('对照：趟数没有上限——接口一直取不到行也会没完没了地请', async () => {
  const bad = await mutant('if (!w.older || tries >= FETCH_TRIES) return', 'if (!w.older) return');
  const w = { older: true };
  assert.equal(bad.waitStep(99, w), 'fetch', '变异体：第九十九趟还要请');
  assert.equal(M.waitStep(99, w), 'give', '原样：放弃');
});

test('落点的校准：没挂上等着；有偏差就摆、连着六帧不偏才算完；页在途的那几帧不算；太久放手', () => {
  const st = M.startJump('t2');
  const calmFrame = (i) => ({ mounted: true, rest: 0, loading: false, now: 100 + i });
  assert.equal(M.jumpStep(st, { mounted: false, rest: 0, loading: false, now: 100 }).done, false, '没挂上：等着');
  assert.equal(M.jumpStep(st, { mounted: true, rest: 37.5, loading: false, now: 110 }).act, 'place', '有偏差：摆过去');
  assert.equal(M.jumpStep(st, { mounted: true, rest: 0, loading: true, now: 120 }).done, false, '页在途：这一帧不计');
  let done = false;
  for (let i = 1; i <= M.JUMP_SETTLE_FRAMES - 1; i++) done = M.jumpStep(st, calmFrame(i)).done;
  assert.equal(done, false, '差一帧不偏不算完');
  assert.equal(M.jumpStep(st, calmFrame(M.JUMP_SETTLE_FRAMES)).done, true, '连着六帧不偏：落定');
  const late = M.startJump('t2');
  assert.deepEqual([M.jumpStep(late, { mounted: true, rest: 2, loading: false, now: 10 }).act,
                    M.jumpStep(late, { mounted: true, rest: 2, loading: false, now: 10 + M.JUMP_MAX_MS + 1 }).done],
    ['place', true], '一直摆不到：到点就放手');
  // 目标没挂在页面上（前面的回合全没量过，按估高滚过去没到它）：调用方给了逼近的方向，这一帧滚过去
  assert.deepEqual(M.jumpStep(M.startJump('t2'), { mounted: false, rest: 0, seek: 1100, loading: false, now: 100 }),
    { act: 'seek', done: false });
  assert.deepEqual(M.jumpStep(M.startJump('t2'), { mounted: false, rest: 0, seek: 0, loading: false, now: 100 }),
    { act: 'none', done: false }, '一个挂着的回合都没有、估不出来：等着');
});

test('对照：目标没挂上也不逼近——干等到放手，停不到目标上', async () => {
  const bad = await mutant("{ act: w.seek ? 'seek' : 'none', done: false }", "{ act: 'none', done: false }");
  assert.equal(bad.jumpStep(bad.startJump('t2'), { mounted: false, rest: 0, seek: 1100, loading: false, now: 100 }).act, 'none', '变异体');
  // 进度跨帧记着：没挂上的那几帧之后挂上了，连着六帧不偏才落定；每帧都从头数的话永远落不了定
  const st = M.startJump('t2');
  M.jumpStep(st, { mounted: false, rest: 0, seek: 1100, loading: false, now: 100 });
  let done = false;
  for (let i = 1; i <= M.JUMP_SETTLE_FRAMES; i++) done = M.jumpStep(st, { mounted: true, rest: 0, seek: 0, loading: false, now: 100 + i }).done;
  assert.equal(done, true);
});

test('对照：页在途的那几帧也计入「不偏」——更早的页接上来会把位置挪走，它却报落定了', async () => {
  const bad = await mutant('st.calm = w.loading ? 0 : st.calm + 1;', 'st.calm = st.calm + 1;');
  const st = bad.startJump('t2');
  let done = false;
  for (let i = 0; i < M.JUMP_SETTLE_FRAMES; i++) done = bad.jumpStep(st, { mounted: true, rest: 0, loading: true, now: 100 }).done;
  assert.equal(done, true, '变异体：页一直在途也报落定');
  const good = M.startJump('t2');
  let mine = false;
  for (let i = 0; i < M.JUMP_SETTLE_FRAMES * 3; i++) mine = M.jumpStep(good, { mounted: true, rest: 0, loading: true, now: 100 }).done;
  assert.equal(mine, false, '原样：页一直在途就一直不报');
});

test('时间线交给导轨的能力是个数据源：交出来通知订阅者，同一份不重复通知，收回去也通知', () => {
  const nav = M.createNav();
  const seen = [];
  const off = nav.subscribe(() => seen.push(nav.get()));
  const a = { jump: 1, where: 2 };
  nav.set(a);
  nav.set(a);
  nav.set(null);
  off();
  nav.set(a);
  assert.deepEqual(seen, [a, null]);
  assert.equal(nav.get(), a);
});

// ---- 展示模型给的刻度 ----

/** 一场：假 store，记下每一趟取页要取到哪一行。建出来的仓库用完就销毁。 */
function world(t, rows, turns) {
  const listeners = [];
  const store = {
    snap: { rows, state: {}, seq: 0, epoch: 'e1', older: true, turns },
    subscribe(fn) { listeners.push(fn); return () => listeners.splice(listeners.indexOf(fn), 1); },
    push(ev) { for (const fn of listeners.slice()) fn(ev); },
    loadOlder() { return Promise.resolve(false); },
  };
  const models = [];
  t.after(() => { for (const m of models.splice(0)) m.dispose(); });
  return {
    store,
    mk(Ctor) {
      const m = (Ctor || convModel)(store, { quiet: true, now: () => 1000 });
      models.push(m);
      return m;
    },
    // 照数据层的契约追加一行：换新数组，再推一帧
    add(row) {
      store.snap = Object.assign({}, store.snap, { rows: store.snap.rows.concat([row]) });
      store.push({ kind: 'deltas', deltas: [{ op: 'row.appended', row }] });
    },
    snapshot(snap) { if (snap) store.snap = snap; store.push({ kind: 'snapshot', snap: store.snap }); },
  };
}
const T0 = 1730000000000;         // 一个固定的时刻（毫秒）
const CONT = 'This session is being continued from a previous conversation that ran out of context';
// 两问的会话：t1 占 1~3 行、t2 占 4~6 行；清单两枚
const twoTurns = (r) => [
  r('t1', 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9 }),
  r('t1', 'user_input', T0, { text: '问问一' }), r('t1', 'assistant_text', T0, { text: '答一' }),
  r('t2', 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9 }),
  r('t2', 'user_input', T0, { text: '问问二' }), r('t2', 'assistant_text', T0, { text: '答二' }),
];
const TWO = [{ t: 't1', f: 1, u: 2, x: '问问一' }, { t: 't2', f: 4, u: 5, x: '问问二' }];
const keys = (m) => m.ticks.get().map((x) => x.key);

test('刻度是展示模型的一份数据源：建出来先按手里已有的那份出（冷连接的本地垫片），快照带了清单照它换', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  assert.deepEqual(keys(m), ['t1', 't2'], '还没收快照：垫片里带的清单先出刻度');
  const before = m.ticks.get();
  const r2 = rowMaker();
  w.snapshot({ rows: twoTurns(r2), state: {}, turns: TWO.slice(0, 1), older: false });
  assert.deepEqual(keys(m), ['t1'], '新快照带的清单只有一问');
  assert.notEqual(m.ticks.get(), before, '刻度变了才换对象');
  // 对照：展示模型不看快照带的清单
  return mutantModel('const next = railTicks(turns).concat(', 'const next = railTicks([]).concat(').then((Bad) => {
    const w2 = world(t, twoTurns(rowMaker()), TWO);
    assert.deepEqual(keys(w2.mk(Bad)), [], '变异体：清单带着也不出刻度');
  });
});

test('刻度没变不换对象：追加一行、改一行、取一页回来，导轨不跟着重画', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  const before = m.ticks.get();
  w.add(r('t2', 'tool_call', T0, { text: '跑一下', status: 'success' }));
  assert.equal(m.ticks.get(), before, '追加一行');
  const changed = w.store.snap.rows[2];
  w.store.snap = Object.assign({}, w.store.snap, { rows: w.store.snap.rows.map((x) => (x === changed ? Object.assign({}, x, { text: '改了' }) : x)) });
  w.store.push({ kind: 'deltas', deltas: [{ op: 'row.upserted', row: w.store.snap.rows[2] }] });
  assert.equal(m.ticks.get(), before, '改一行');
  w.store.push({ kind: 'older', snap: Object.assign({}, w.store.snap, { older: false }) });
  assert.equal(m.ticks.get(), before, '取一页回来：清单是全量的，不随它变');
});

test('快照之后新到的提问补一枚刻度：记那个回合在手里从哪一行起；头还没到就记提问行', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  w.snapshot();
  const before = m.ticks.get();
  w.add(r('t3', 'turn_header', T0, { state: 'running', startedAt: T0 }));
  assert.equal(m.ticks.get(), before, '只到了回合头：还没有提问');
  w.add(r('t3', 'user_input', T0, { text: '问问三' }));
  assert.deepEqual(m.ticks.get(), [
    { key: 't1', at: 1, rowId: 2, text: '问问一' },
    { key: 't2', at: 4, rowId: 5, text: '问问二' },
    { key: 't3', at: 7, rowId: 8, text: '问问三' },            // 头是第 7 行、提问是第 8 行
  ]);
  const three = m.ticks.get();
  w.add(r('t3', 'user_input', T0 + 1, { text: '进行中续话' }));
  assert.equal(m.ticks.get(), three, '一个回合里的第二条提问不另列');
  // 只有总结的回合（上下文压缩后的续接）不是一个回合；没有回合号的提问没有刻度
  w.add(r('t4', 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9 }));
  w.add(r('t4', 'user_input', T0, { text: CONT }));
  w.add(r('', 'user_input', T0, { text: '散的' }));
  assert.equal(m.ticks.get(), three);
  // 提问先到、头还没到（窗口正好从它开头）：先记提问行
  w.add(r('t5', 'user_input', T0, { text: '问问五' }));
  assert.deepEqual(m.ticks.get().slice(-1), [{ key: 't5', at: 13, rowId: 13, text: '问问五' }]);
  assert.deepEqual(m.ticks.get().length, 4, '散的提问没有刻度');
});

test('对照：压缩续接的总结也补了一枚', async (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const Bad = await mutantModel("import { newAsk, railTicks, sameTicks, tickOf } from './railmodel.js';",
    "import { railTicks, sameTicks, tickOf } from './railmodel.js';\nconst newAsk = (d) => !!(d && d.op === 'row.appended' && d.row && d.row.kind === 'user_input' && d.row.turnId);");
  const m = w.mk(Bad);
  w.snapshot();
  w.add(r('t4', 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9 }));
  w.add(r('t4', 'user_input', T0, { text: CONT }));
  assert.deepEqual(keys(m), ['t1', 't2', 't4'], '变异体：总结那一回合也有刻度');
});

test('换了一份快照：清单以快照带的为准，之前补的不留', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  w.snapshot();
  w.add(r('t3', 'user_input', T0, { text: '问问三' }));
  assert.deepEqual(keys(m), ['t1', 't2', 't3']);
  const r2 = rowMaker();
  w.snapshot({ rows: twoTurns(r2), state: {}, turns: TWO, older: false });
  assert.deepEqual(keys(m), ['t1', 't2']);
});

// ---- 刻度画出来 ----

const none = () => {};

test('刻度画出来：几枚就是几个按钮，高亮的那枚带 act、等历史的那枚带 wait，预览与回合号挂在按钮上，翻页钮按溢出显隐', () => {
  const html = render(createElement(RailTicks, { ticks: TICKS, active: 1, wait: 't1', flip: { up: true, dn: false }, onPick: none, onScroll: none, scrollRef: { current: null } }));
  assert.equal((html.match(/ class="fl-rail-t(?: act| wait)?"/g) || []).length, 3);
  assert.ok(html.includes('class="fl-rail-t wait" data-turn="t1" title="看看甲"'), '正在等历史的那一枚');
  assert.ok(html.includes('class="fl-rail-t act" data-turn="t2" title="看看乙 再来一行"'), '高亮的那一枚');
  assert.ok(html.includes('class="fl-rail-t" data-turn="t3" title="只有附件"'), '其余的');
  assert.ok(/class="fl-rail-pg up" title="更早">▲<\/button>/.test(html), '装不下时上面的翻页钮出来');
  assert.ok(/class="fl-rail-pg dn" title="更近" hidden="">▼<\/button>/.test(html), '下面还有空：下面的翻页钮收着');
  const at = html.indexOf('data-turn="t1"');
  assert.ok(at < html.indexOf('data-turn="t2"') && html.indexOf('data-turn="t2"') < html.indexOf('data-turn="t3"'), '按行序');
  // 对照：没有刻度时只剩两个翻页钮
  const empty = render(createElement(RailTicks, { ticks: [], active: -1, wait: '', flip: { up: false, dn: false }, onPick: none, onScroll: none, scrollRef: { current: null } }));
  assert.equal((empty.match(/ class="fl-rail-t/g) || []).length, 0);
});
