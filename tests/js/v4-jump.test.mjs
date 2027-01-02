// 直达取页与缺口（v4store 的 loadPage / fillGap、convmodel 的 jumpTo、model 的 buildUnits 认缺口）：导轨点窗口外的
// 回合直接取包含目标行的那一页，任何距离一次往返；中间没取的历史登记成缺口，在行序上画成一条，点它或滚近时再取。
// 每条关键行为带变异对照（改坏一处源码再加载，对应断言必须红）。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { install } from './helpers/fake-dom.mjs';
import { clock } from './helpers/fake-clock.mjs';
import { rowMaker } from './helpers/flow-fixture.mjs';

const DOM = install();
const { V4Store } = await web('harness/v4store.js');
const model = await web('harness/flow/model.js');
const { convModel } = await web('harness/flow/convmodel.js');
const SRC = {
  store: fs.readFileSync(path.join(projectRoot, 'web/js/harness/v4store.js'), 'utf8'),
  model: fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/model.js'), 'utf8'),
  conv: fs.readFileSync(path.join(projectRoot, 'web/js/harness/flow/convmodel.js'), 'utf8'),
  proto: fs.readFileSync(path.join(projectRoot, 'web/js/harness/v4proto.js'), 'utf8'),
};
const NAME = { store: 'harness/v4store.js', model: 'harness/flow/model.js', conv: 'harness/flow/convmodel.js', proto: 'harness/v4proto.js' };

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(part, from, to) {
  const bad = SRC[part].replace(from, to);
  assert.notEqual(bad, SRC[part], '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', NAME[part]);
}

/** v4proto 没有导出、挂在与假 window 同一个全局上（root.V4P）：加载之后从那儿取。变异体也挂在那儿——
 *  用完要把真的挂回去，不然后面经仓库发帧的用例用到的是变异体。 */
const proto = async () => { await web('harness/v4proto.js'); return DOM.win.V4P; };

const T0 = 1730000000000;
const R = () => rowMaker();
/** 一个做完的回合：头、用户消息、正文（三行）。 */
const turn = (r, tid) => [r(tid, 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9000 }),
  r(tid, 'user_input', T0, { text: '问 ' + tid }),
  r(tid, 'assistant_text', T0, { text: '答 ' + tid })];
/** 把一批行的行号重编成从 from 起、每行隔 step（行号不挨着更像真实投影里隔了一段的样子）。 */
const renumber = (rows, from, step = 1) => { rows.forEach((x, i) => { x.rowId = from + i * step; }); return rows; };
const ids = (rows) => rows.map((x) => x.rowId);

// ---- 展示模型：行序上的缺口 --------------------------------------------------

function withGap(left, right) {
  const gap = { after: left[left.length - 1].rowId, before: right[0].rowId };
  return { rows: left.concat(right), gaps: [gap] };
}

test('缺口两侧：中间插一个缺口单元、后面的行重新起单元；同一个回合被切开的两截各有各的键', () => {
  const r = R();
  const left = [r('t1', 'turn_header', T0, { state: 'success' }), r('t1', 'user_input', T0, { text: '问1' }),
    r('t2', 'turn_header', T0, { state: 'success' }), r('t2', 'user_input', T0, { text: '问2' }),
    r('t2', 'assistant_text', T0, { text: '前半截' })];
  const right = [r('t2', 'assistant_text', T0, { text: '后半截' }),
    r('t3', 'turn_header', T0, { state: 'success' }), r('t3', 'user_input', T0, { text: '问3' })];
  renumber(left, 1);
  renumber(right, 101);
  const g = withGap(left, right);
  const units = model.buildUnits(g.rows, {}, 1000, model.newMemo(), undefined, g.gaps);
  assert.deepEqual(units.map((u) => u.key), ['t1', 't2', 'gap:101', 't2@101', 't3']);
  const gap = units[2];
  assert.equal(gap.gap, true);
  assert.equal(gap.loose, true, '缺口不装配、不进记忆');
  assert.deepEqual([gap.after, gap.before], [5, 101]);
  assert.deepEqual(gap.rows, []);
  assert.deepEqual(units[1].rows.map((x) => x.kind), ['turn_header', 'user_input', 'assistant_text']);
  assert.deepEqual(units[3].rows.map((x) => x.text), ['后半截'], '后半截自己是一个单元，没并进前半截');
  // 不给缺口：与原来完全一样，同一个回合的行归一个单元
  const plain = model.buildUnits(g.rows, {}, 1000, model.newMemo());
  assert.deepEqual(plain.map((u) => u.key), ['t1', 't2', 't3']);
  assert.equal(plain[1].rows.length, 4);
});

test('记忆按单元的键：后半截改了行，重新装配的是它自己，前半截那一截原样复用', () => {
  const r = R();
  const left = [r('t2', 'turn_header', T0, { state: 'success' }), r('t2', 'user_input', T0, { text: '问' }),
    r('t2', 'assistant_text', T0, { text: '前半截' })];
  const right = [r('t2', 'assistant_text', T0, { text: '后半截' })];
  renumber(left, 1);
  renumber(right, 101);
  const g = withGap(left, right);
  const memo = model.newMemo();
  const a = model.buildUnits(g.rows, {}, 1000, memo, undefined, g.gaps);
  right[0].text = '后半截（改过）';
  const b = model.buildUnits(g.rows, {}, 1000, memo, new Set(['t2@101']), g.gaps);
  assert.equal(b[0], a[0], '前半截没被点名：复用');
  assert.notEqual(b[2], a[2], '后半截被点名：重新装配');
  assert.equal(b[2].rows[0].text, '后半截（改过）');
});

test('对照：缺口判定拿掉——缺口单元不出、两截悄悄并成一个单元', async () => {
  const bad = await mutant('model', 'if (gaps && gaps.length && prev && hasGap(gaps, prev, row.rowId)) {', 'if (false) {');
  const r = R();
  const left = [r('t2', 'turn_header', T0, { state: 'success' }), r('t2', 'user_input', T0, { text: '问' })];
  const right = [r('t2', 'assistant_text', T0, { text: '后半截' })];
  renumber(left, 1);
  renumber(right, 101);
  const g = withGap(left, right);
  const units = bad.buildUnits(g.rows, {}, 1000, bad.newMemo(), undefined, g.gaps);
  assert.deepEqual(units.map((u) => u.key), ['t2']);
  assert.equal(units[0].rows.length, 3, '中间缺了历史却看不出来');
});

test('对照：缺口处把用过的键清掉——被切开的后半截与前半截同键，记忆按键存就会串', async () => {
  const bad = await mutant('model', '      byTurn = byTurnOf();\n      last = null;',
    '      byTurn = byTurnOf();\n      used = new Set();\n      last = null;');
  const r = R();
  const left = [r('t2', 'turn_header', T0, { state: 'success' }), r('t2', 'user_input', T0, { text: '问' })];
  const right = [r('t2', 'assistant_text', T0, { text: '后半截' })];
  renumber(left, 1);
  renumber(right, 101);
  const g = withGap(left, right);
  const units = bad.buildUnits(g.rows, {}, 1000, bad.newMemo(), undefined, g.gaps);
  assert.deepEqual(units.map((u) => u.key), ['t2', 'gap:101', 't2']);
});

// ---- 仓库：直达取页与填缺口 --------------------------------------------------

class Feed {
  constructor(url) { this.url = url; this.l = {}; Feed.all.push(this); }
  addEventListener(type, fn) { (this.l[type] = this.l[type] || []).push(fn); }
  close() { this.closed = true; }
}
Feed.all = [];

/** 假的事件流 + 假的存储 + 记下取页请求的仓库。 */
function world(t, rows, o = {}) {
  const c = clock(t);
  const g = globalThis;
  const saved = new Map();
  const put = (k, v) => { saved.set(k, g[k]); g[k] = v; };
  Feed.all = [];
  put('EventSource', Feed);
  put('setInterval', () => 0);
  put('clearInterval', () => {});
  put('localStorage', { getItem: () => null, setItem() {}, removeItem() {} });
  const calls = [];
  const answer = (url) => Promise.resolve(o.fetch ? o.fetch(url)
    : (o.pages && o.pages.length ? o.pages.shift() : { ok: false, err: '没有这一页' }))
    .then((body) => ({ json: async () => body }));
  put('fetch', (url) => { calls.push(Object.fromEntries(new URL(url, 'http://x').searchParams)); return answer(url); });
  const events = [];
  const store = new (o.Ctor || V4Store)('sid1', 'main', { tail: 60 });
  store.snap = Object.assign({ rows, state: {}, seq: 0, epoch: 'e1', older: true,
    firstRowId: rows.length ? rows[0].rowId : 0 }, o.snap || {});
  store.subscribe((ev) => events.push(ev));
  t.after(() => {
    store.close();
    for (const [k, v] of saved) { if (v === undefined) delete g[k]; else g[k] = v; }
  });
  return { c, calls, events, store };
}
const olderEvents = (w) => w.events.filter((e) => e.kind === 'older').length;

test('直达：取回包含目标行的那一页接在最前面；页末与原来第一行不挨着就登记一道缺口', async (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const page = renumber(turn(R(), 't5'), 501);
  const w = world(t, have, { pages: [{ ok: true, rows: page, more: true }] });
  assert.equal(await w.store.loadPage(page[0].rowId), true);
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: String(501 + 200), limit: '200' }], '一次往返：目标行之后 200 行的那一页');
  const snap = w.store.snap;
  assert.deepEqual(ids(snap.rows), [501, 502, 503, 3001, 3002, 3003]);
  assert.deepEqual(snap.gaps, [{ after: 503, before: 3001 }]);
  assert.equal(snap.older, true);
  assert.equal(snap.firstRowId, 501);
  assert.equal(olderEvents(w), 1);
});

test('直达：页与手里原样接着的不留缺口；页之前到头了 older 为假', async (t) => {
  const have = renumber(turn(R(), 't9'), 301);
  const page = renumber(turn(R(), 't8'), 298);      // 页末 300、手里首行 301：接着的
  const w = world(t, have, { pages: [{ ok: true, rows: page, more: false }] });
  assert.equal(await w.store.loadPage(298), true);
  assert.deepEqual(w.store.snap.gaps, undefined);
  assert.equal(w.store.snap.older, false);
  assert.deepEqual(ids(w.store.snap.rows), [298, 299, 300, 301, 302, 303]);
});

test('直达：要的那一行已经在手里就不取；取不到（空页、行号空间对不上）手里的不动', async (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const w = world(t, have, { pages: [{ ok: true, rows: [], more: false }, { ok: true, rows: [], stale: true }] });
  assert.equal(await w.store.loadPage(have[1].rowId), true);
  assert.equal(w.calls.length, 0, '在手里：不发请求');
  assert.equal(await w.store.loadPage(100), false);
  assert.equal(await w.store.loadPage(100), false);
  assert.equal(w.calls.length, 2);
  assert.deepEqual(w.store.snap.rows, have);
  assert.equal(w.store.snap.gaps, undefined);
  assert.equal(olderEvents(w), 0);
});

test('直达：同一时刻只有一趟在途，谁要都是同一张回执', async (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const page = renumber(turn(R(), 't5'), 501);
  let give;
  const w = world(t, have, { fetch: () => new Promise((ok) => { give = ok; }) });
  const p1 = w.store.loadPage(501);
  const p2 = w.store.loadPage(600);
  assert.equal(p2, p1, '在途时谁要都是同一张回执');
  give({ ok: true, rows: page, more: true });
  assert.equal(await p1, true);
  assert.equal(w.calls.length, 1);
  assert.deepEqual(w.store.snap.gaps, [{ after: 503, before: 3001 }]);
});

test('有缺口时重订阅：照首屏尾窗要，不带已有的第一行（带着会让服务端把中间那一段全补出来）', (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const page = renumber(turn(R(), 't5'), 501);
  const w = world(t, have, { pages: [{ ok: true, rows: page, more: true }] });
  return w.store.loadPage(501).then(() => {
    w.store.connect();
    assert.deepEqual(Object.fromEntries(new URL(Feed.all[0].url, 'http://x').searchParams),
      { sid: 'sid1', topic: 'main', tail: '60' });
  });
});

test('没有缺口时重订阅照旧带已有的第一行', (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const w = world(t, have);
  w.store.connect();
  assert.deepEqual(Object.fromEntries(new URL(Feed.all[0].url, 'http://x').searchParams),
    { sid: 'sid1', topic: 'main', from: '3001' });
});

test('对照：直达不登记缺口', async (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const page = renumber(turn(R(), 't5'), 501);
  const w = world(t, have, { pages: [{ ok: true, rows: page, more: true }],
    Ctor: (await mutant('store', 'if (end + 1 < rows[0].rowId) self.snap.gaps', 'if (false) self.snap.gaps')).V4Store });
  await w.store.loadPage(501);
  assert.deepEqual(w.store.snap.gaps, undefined);
});

test('填缺口：取靠右的一页接上，接上了左侧缺口合上', async (t) => {
  const left = renumber(turn(R(), 't5'), 501);       // 501..503
  const right = renumber(turn(R(), 't30'), 3001);    // 3001..3003
  const fill = [make(504), make(505), make(3000)];    // 一页里既有紧挨左侧的、也有紧挨右侧的
  function make(id) { return { rowId: id, kind: 'assistant_text', turnId: 'x' + id, text: '行' + id, at: T0 }; }
  const w = world(t, left.concat(right), { snap: { gaps: [{ after: 503, before: 3001 }] },
    pages: [{ ok: true, rows: fill, more: false }] });
  assert.equal(await w.store.fillGap(3001), true);
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: '3001', limit: '200' }]);
  assert.deepEqual(ids(w.store.snap.rows), [501, 502, 503, 504, 505, 3000, 3001, 3002, 3003]);
  assert.deepEqual(w.store.snap.gaps, []);
});

test('填缺口：没接上左侧就变窄，缺口还在原来的位置', async (t) => {
  const left = renumber(turn(R(), 't5'), 501);
  const right = renumber(turn(R(), 't30'), 3001);
  const fill = [{ rowId: 2900, kind: 'assistant_text', turnId: 'x', text: '行', at: T0 }];
  const w = world(t, left.concat(right), { snap: { gaps: [{ after: 503, before: 3001 }] },
    pages: [{ ok: true, rows: fill, more: true }] });
  await w.store.fillGap(3001);
  assert.deepEqual(ids(w.store.snap.rows), [501, 502, 503, 2900, 3001, 3002, 3003]);
  assert.deepEqual(w.store.snap.gaps, [{ after: 503, before: 2900 }]);
});

test('填缺口：到头了没取到行，缺口合上', async (t) => {
  const left = renumber(turn(R(), 't5'), 501);
  const right = renumber(turn(R(), 't30'), 3001);
  const w = world(t, left.concat(right), { snap: { gaps: [{ after: 503, before: 3001 }] },
    pages: [{ ok: true, rows: [], more: false }] });
  assert.equal(await w.store.fillGap(3001), false);
  assert.deepEqual(w.store.snap.gaps, []);
  assert.deepEqual(w.store.snap.rows, left.concat(right));
  assert.equal(await w.store.fillGap(3001), false);
  assert.equal(w.calls.length, 1, '缺口没了就不再取');
});

// ---- 目标落在缺口里（上一次直达留下的）----------------------------------------

const mk = (id) => ({ rowId: id, kind: 'assistant_text', turnId: 'x' + id, text: '行' + id, at: T0 });
const range = (a, b) => { const out = []; for (let id = a; id <= b; id++) out.push(mk(id)); return out; };
const GAP = [{ after: 503, before: 600 }];

test('目标落在缺口里：页插进那道缺口的位置、缺口拆成两道；首行、older 都不动', async (t) => {
  const have = [mk(501), mk(503), mk(600), mk(601)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(550), mk(551)], more: true }] });
  assert.equal(await w.store.loadPage(550), true);
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: '750', limit: '200' }], '与接在最前面同一个接口、同一次往返');
  const s = w.store.snap;
  assert.deepEqual(ids(s.rows), [501, 503, 550, 551, 600, 601]);
  assert.deepEqual(s.gaps, [{ after: 503, before: 550 }, { after: 551, before: 600 }]);
  assert.equal(s.firstRowId, 501, '首行不变');
  assert.equal(s.older, true, '页说前头没有了也不动它：这一页不是接在最前面的');
  assert.equal(olderEvents(w), 1);
});

test('目标落在缺口里、页把整个缺口填满：缺口合上；页越过两侧的行不重复插', async (t) => {
  const have = [mk(501), mk(503), mk(600), mk(601)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: range(504, 603), more: false }] });
  assert.equal(await w.store.loadPage(550), true);
  assert.deepEqual(ids(w.store.snap.rows), [501, 503].concat(range(504, 599).map((r) => r.rowId), [600, 601]),
    '504..599 插进来；600、601 本来就在，不重复');
  assert.deepEqual(w.store.snap.gaps, []);
});

test('目标落在缺口里、页里没有目标（到头了）：当没取到，什么都不动', async (t) => {
  const have = [mk(501), mk(503), mk(600)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(504), mk(505)], more: false }] });
  assert.equal(await w.store.loadPage(550), false);
  assert.deepEqual(w.store.snap.rows, have);
  assert.deepEqual(w.store.snap.gaps, GAP);
  assert.equal(olderEvents(w), 0);
});

test('缺口右边那一行已经不在了：页到了也不插，这一趟当没取到', async (t) => {
  const have = [mk(501), mk(503)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(550)], more: false }] });
  assert.equal(await w.store.loadPage(550), false);
  assert.deepEqual(w.store.snap.rows, have);
  assert.deepEqual(w.store.snap.gaps, GAP);
});

test('目标在上一次插进缺口里的那一页上：在手里，不取', async (t) => {
  const have = [mk(501), mk(503), mk(550), mk(600)];
  const w = world(t, have, { snap: { gaps: [{ after: 503, before: 550 }, { after: 550, before: 600 }] } });
  assert.equal(await w.store.loadPage(550), true);
  assert.equal(w.calls.length, 0);
});

test('对照：落在缺口里的目标当成在手里——不取、不插，导轨点那一枚没有反应', async (t) => {
  const have = [mk(501), mk(503), mk(600)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(550), mk(551)], more: true }],
    Ctor: (await mutant('store', '    if (at >= rows[0].rowId && !this._gapAt(at)) {\n      // 要的那一行已经在手里：这一趟就是为 jumpBack 直达的那一页、被逐页翻出来接上了的话，账要清——\n      // 与成功取页同口径；不清的话残留目标每次 effect 重跑都要一次空调用，还会被下一份快照沿用\n      if (at === this.snap.jumpBack) {\n        this.snap.jumpBack = 0;\n        this.snap.jumpBackTries = 0;\n        this._notify({ kind: \'older\', snap: this.snap });\n      }\n      return Promise.resolve(true);\n    }',
      '    if (at >= rows[0].rowId) return Promise.resolve(true);')).V4Store });
  assert.equal(await w.store.loadPage(550), true, '变异体：说在手里');
  assert.equal(w.calls.length, 0, '变异体：没取');
  assert.deepEqual(w.store.snap.rows, have);
});

test('对照：页插进缺口、接不上左侧的那道不记——中间那段历史在行序上再也翻不到', async (t) => {
  const have = [mk(501), mk(503), mk(600)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(550), mk(551)], more: true }],
    Ctor: (await mutant('store', 'if (first > gap.after + 1) gaps.push({ after: gap.after, before: first });',
      'if (false) gaps.push({ after: gap.after, before: first });')).V4Store });
  await w.store.loadPage(550);
  assert.deepEqual(w.store.snap.gaps, [{ after: 551, before: 600 }], '变异体：左边那道没了');
  assert.deepEqual(ids(w.store.snap.rows), [501, 503, 550, 551, 600]);
});

test('对照：页里越过缺口两边的行不过滤——右边的行重复出现', async (t) => {
  const have = [mk(501), mk(503), mk(600), mk(601)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: range(504, 603), more: false }],
    Ctor: (await mutant('store', 'var lo = gap ? gap.after : -Infinity, hi = gap ? gap.before : rows[0].rowId;',
      'var lo = -Infinity, hi = Infinity;')).V4Store });
  await w.store.loadPage(550);
  assert.deepEqual(ids(w.store.snap.rows).slice(-3), [603, 600, 601], '变异体：600、601 各出现两次');
});

test('填缺口：读到坏的那一页（broken）不动缺口、不通知——等对账那一拍重发整窗快照', async (t) => {
  const have = [mk(501), mk(503), mk(600)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(550)], more: false, broken: true }] });
  assert.equal(await w.store.fillGap(600), false);
  assert.deepEqual(w.store.snap.rows, have);
  assert.deepEqual(w.store.snap.gaps, GAP);
  assert.equal(olderEvents(w), 0);
});

test('对照：坏页也当「到头了」合上——中间那段历史没了却看不出来', async (t) => {
  const have = [mk(501), mk(503), mk(600)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(550)], more: false, broken: true }],
    Ctor: (await mutant('store', 'if (!j || j.broken) return false;', 'if (!j) return false;')).V4Store });
  await w.store.fillGap(600);
  assert.deepEqual(w.store.snap.gaps, [], '变异体：缺口合上了');
  assert.deepEqual(ids(w.store.snap.rows), [501, 503, 550, 600], '只插进来一行：504..549 不在手里，却已经合上、再也翻不到');
});

test('填缺口：缺口右边那一行已经不在了，缺口留着、这一趟当没取到（与插进缺口同口径：行没接上就不许合上）', async (t) => {
  const have = [mk(501), mk(503)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(550)], more: false }] });
  assert.equal(await w.store.fillGap(600), false);
  assert.deepEqual(w.store.snap.gaps, GAP, '记录还在：行没插进去就不许把缺口合上');
  assert.deepEqual(w.store.snap.rows, have);
  assert.equal(olderEvents(w), 0, '什么都没动就不通知');
});

test('对照：右边那一行不在也把缺口合上——中间那段历史没了却看不出来', async (t) => {
  const have = [mk(501), mk(503)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(550)], more: false }],
    Ctor: (await mutant('store', 'if (at < 0) return false;\n        self.snap.gaps = (self.snap.gaps || []).filter(function (g) { return g !== gap; });',
      'self.snap.gaps = (self.snap.gaps || []).filter(function (g) { return g !== gap; });\n        if (at < 0) return false;')).V4Store });
  await w.store.fillGap(600);
  assert.deepEqual(w.store.snap.gaps, [], '变异体：先删了缺口再发现接不上');
});

test('后缀被砍：右边落在砍掉那一段里的缺口跟着作废，左边那截上的不动', async () => {
  const real = await proto();
  const snap = { rows: [mk(501), mk(503), mk(550), mk(600), mk(601)], total: 5,
    gaps: [{ after: 503, before: 550 }, { after: 550, before: 600 }, { after: 601, before: 900 }] };
  real.applyDelta(snap, { op: 'row.removed', fromRowId: 600 });
  assert.deepEqual(ids(snap.rows), [501, 503, 550]);
  assert.deepEqual(snap.gaps, [{ after: 503, before: 550 }], '右边在砍掉那一段里的两道都没了');
  // 对照：不摘——留着右边已经不在的缺口，点它取不到、合不上
  await mutant('proto', "if (snap.gaps) snap.gaps = snap.gaps.filter(function (g) { return g.before < d.fromRowId; });", '');
  const s2 = { rows: [mk(501), mk(503), mk(550), mk(600), mk(601)], total: 5,
    gaps: [{ after: 503, before: 550 }, { after: 550, before: 600 }, { after: 601, before: 900 }] };
  try { DOM.win.V4P.applyDelta(s2, { op: 'row.removed', fromRowId: 600 }); }
  finally { DOM.win.V4P = real; }
  assert.deepEqual(s2.gaps, [{ after: 503, before: 550 }, { after: 550, before: 600 }, { after: 601, before: 900 }], '变异体：都留着');
});

test('换一份快照：换掉的是带着缺口的直达页、新来的只是尾窗——记下原来那一页的首行，视图直达回去；取到之后清掉', async (t) => {
  const have = [mk(501), mk(503), mk(550), mk(600)];
  const w = world(t, have, { snap: { gaps: GAP }, pages: [{ ok: true, rows: [mk(501), mk(502)], more: true }] });
  w.store.status = 'live';
  w.store._onFrame({ kind: 'snapshot', toSeq: 5, snapshot: { rows: range(5001, 5003), epoch: 'e2', older: true } });
  assert.deepEqual(ids(w.store.snap.rows), [5001, 5002, 5003]);
  assert.equal(w.store.snap.jumpBack, 501, '要回到的那一页的首行');
  assert.equal(await w.store.loadPage(w.store.snap.jumpBack), true);
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: '701', limit: '200' }]);
  assert.deepEqual(w.store.snap.gaps, [{ after: 502, before: 5001 }]);
  assert.equal(w.store.snap.jumpBack, 0, '回到了：不再记');
});

test('换一份快照：手里没有缺口、或者新来的自己带着缺口，都不记', async (t) => {
  const have = [mk(501), mk(503)];
  const w = world(t, have);
  w.store.status = 'live';
  w.store._onFrame({ kind: 'snapshot', toSeq: 5, snapshot: { rows: range(5001, 5003), epoch: 'e2', older: true } });
  assert.equal(w.store.snap.jumpBack || 0, 0, '没换掉直达页');
  w.store.snap.gaps = [{ after: 5003, before: 6001 }];
  w.store.snap.rows = range(5001, 5003).concat(range(6001, 6002));
  w.store._onFrame({ kind: 'snapshot', toSeq: 6, snapshot: { rows: range(7001, 7003), epoch: 'e3', older: true, gaps: [{ after: 7002, before: 8001 }] } });
  assert.equal(w.store.snap.jumpBack || 0, 0, '新来的也带着缺口：读的东西还在它的行序里');
});

test('对照：换掉带缺口的直达页不记——那一页从此找不回来', async (t) => {
  const have = [mk(501), mk(503), mk(550), mk(600)];
  const w = world(t, have, { snap: { gaps: GAP },
    Ctor: (await mutant('store', '        this.snap.jumpBack = back;\n', '')).V4Store });
  w.store.status = 'live';
  w.store._onFrame({ kind: 'snapshot', toSeq: 5, snapshot: { rows: range(5001, 5003), epoch: 'e2', older: true } });
  assert.equal(w.store.snap.jumpBack || 0, 0, '变异体：没记');
});

/** 换一份尾窗快照、手里原先是带着缺口的直达页：仓库记下要直达回去的那一页。 */
function swapped(t, have, o) {
  const w = world(t, have, Object.assign({ snap: { gaps: GAP } }, o));
  w.store.status = 'live';
  w.store._onFrame({ kind: 'snapshot', toSeq: 5, snapshot: { rows: range(5001, 5003), epoch: 'e2', older: true } });
  assert.equal(w.store.snap.jumpBack, 501);
  return w;
}

test('直达回去的那一页取不回来（接口失败、空页、坏页、断网）：仓库计数并通知，最多再试一次就停——视图手里的目标跟着清掉，不会一拍一要', async (t) => {
  for (const fail of [{ ok: false }, { ok: true, rows: [], more: false }, { ok: true, rows: [], more: false, broken: true }]) {
    const w = swapped(t, [mk(501), mk(503)], { pages: [fail, fail, fail] });
    assert.equal(await w.store.loadPage(501), false, JSON.stringify(fail));
    assert.equal(w.store.snap.jumpBack, 501, '第一次失败：留着再试一次');
    assert.equal(w.store.snap.jumpBackTries, 1);
    assert.equal(olderEvents(w), 1, '通知了：视图这一拍才知道还在、要再要一次');
    assert.equal(await w.store.loadPage(501), false);
    assert.equal(w.store.snap.jumpBack, 0, '第二次失败：清掉');
    assert.equal(w.store.snap.jumpBackTries, 0);
    assert.equal(olderEvents(w), 2, '清掉也通知：视图不再要');
    assert.equal(await w.store.loadPage(501), false, '账清了之后再要只是普通直达：接口还是失败就还是失败，不再记账');
    assert.equal(w.store.snap.jumpBack || 0, 0);
    assert.equal(w.calls.length, 3, '视图那一拍看 out.jumpBack 已经是 0，不会再要；这里是手动调的第三次');
  }
  // 断网（fetch 拒绝）同一条路
  const w = swapped(t, [mk(501), mk(503)], { fetch: () => Promise.reject(new Error('断网')) });
  assert.equal(await w.store.loadPage(501), false);
  assert.equal(w.store.snap.jumpBack, 501);
  assert.equal(await w.store.loadPage(501), false);
  assert.equal(w.store.snap.jumpBack, 0);
  assert.equal(olderEvents(w), 2);
});

test('目标已经在手里（快速路径）也要把 jumpBack 账清掉：不发请求，通知展示模型那一拍跟上', async (t) => {
  // 用户把那一页逐页翻了出来（rows[0] <= 目标）：这一趟「直达」命中快速路径，不用发请求——
  // 但账要清，与成功取页同口径；不清的话残留目标每次 effect 重跑都要一次空调用，还会被下一份快照沿用
  const w = world(t, [mk(501), mk(503)]);
  w.store.status = 'live';
  w.store.snap.jumpBack = 501;
  w.store.snap.jumpBackTries = 1;
  assert.equal(await w.store.loadPage(501), true, '快速路径：不发请求');
  assert.equal(w.calls.length, 0, '没有请求');
  assert.equal(w.store.snap.jumpBack, 0, '账清了');
  assert.equal(w.store.snap.jumpBackTries, 0);
  assert.equal(olderEvents(w), 1, '通知了：展示模型那一拍跟上');
});
test('对照：快速路径不清账——残留目标留在手里，下一份快照把它沿用下去', async (t) => {
  const bad = (await mutant('store', "      if (at === this.snap.jumpBack) {\n        this.snap.jumpBack = 0;\n        this.snap.jumpBackTries = 0;\n        this._notify({ kind: 'older', snap: this.snap });\n      }\n      return Promise.resolve(true);\n",
    "      return Promise.resolve(true);\n")).V4Store;
  const w = world(t, [mk(501), mk(503)], { Ctor: bad });
  w.store.status = 'live';
  w.store.snap.jumpBack = 501;
  w.store.snap.jumpBackTries = 1;
  await w.store.loadPage(501);
  assert.equal(w.store.snap.jumpBack, 501, '变异体：残留');
  assert.equal(w.store.snap.jumpBackTries, 1);
});

test('第一次失败可能只是瞬态：再试一次取到了，目标清掉、缺口照登记', async (t) => {
  const w = swapped(t, [mk(501), mk(503)], { pages: [{ ok: false }, { ok: true, rows: [mk(501), mk(502)], more: true }] });
  assert.equal(await w.store.loadPage(501), false);
  assert.equal(w.store.snap.jumpBack, 501, '留着再试一次');
  assert.equal(await w.store.loadPage(501), true);
  assert.equal(w.store.snap.jumpBack, 0);
  assert.equal(w.store.snap.jumpBackTries, 0);
  assert.deepEqual(ids(w.store.snap.rows), [501, 502, 5001, 5002, 5003]);
  assert.deepEqual(w.store.snap.gaps, [{ after: 502, before: 5001 }]);
  assert.equal(w.calls.length, 2);
});

test('连续两份快照：第一份记下的目标在页取回之前被第二份换掉，目标沿用——在途那趟作废不算失败，页照样取回', async (t) => {
  let give;
  const w = swapped(t, [mk(501), mk(503), mk(550), mk(600)], { fetch: () => new Promise((ok) => { give = ok; }) });
  const p = w.store.loadPage(501);                       // 在途
  w.store._onFrame({ kind: 'snapshot', toSeq: 6, snapshot: { rows: range(6001, 6003), epoch: 'e3', older: true } });
  assert.equal(w.store.snap.jumpBack, 501, '第二份快照沿用还没取回的目标');
  give({ ok: true, rows: [mk(501)], more: true });
  assert.equal(await p, false, '在途那趟被作废');
  assert.equal(w.store.snap.jumpBack, 501, '作废不算失败：目标还在');
  assert.equal(w.store.snap.jumpBackTries || 0, 0, '也不计 tries');
  assert.equal(olderEvents(w), 0, '作废不通知');
  // 之后视图再要一次：取回
  const w2 = world(t, w.store.snap.rows, { snap: w.store.snap, pages: [{ ok: true, rows: [mk(501), mk(502)], more: true }] });
  w2.store.status = 'live';
  assert.equal(await w2.store.loadPage(501), true);
  assert.deepEqual(ids(w2.store.snap.rows), [501, 502, 6001, 6002, 6003]);
  assert.equal(w2.store.snap.jumpBack, 0);
});

test('取不回来的收尾对普通直达不动那本账：导轨点窗口外的刻度失败了不碰 jumpBack', async (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const w = swapped(t, [mk(501), mk(503)].concat(have), { pages: [{ ok: false }] });
  assert.equal(await w.store.loadPage(100), false);
  assert.equal(w.store.snap.jumpBack, 501, '别的目标失败不动它');
  assert.equal(w.store.snap.jumpBackTries || 0, 0);
});

test('对照：取不回来不通知——视图手里的目标还是旧值，收尾那一拍又要一次、永不停止', async (t) => {
  const w = swapped(t, [mk(501), mk(503)], { pages: [{ ok: false }, { ok: false }],
    Ctor: (await mutant('store', "          self._notify({ kind: 'older', snap: self.snap });\n        }\n        return false;\n      };",
      "        }\n        return false;\n      };")).V4Store });
  await w.store.loadPage(501);
  assert.equal(olderEvents(w), 0, '变异体：没通知');
});

test('对照：取不回来没有上限——第二次失败了目标还留着，第三次还去取', async (t) => {
  const w = swapped(t, [mk(501), mk(503)], { pages: [{ ok: false }, { ok: false }, { ok: false }],
    Ctor: (await mutant('store', '          if (tries >= JUMP_BACK_TRIES) self.snap.jumpBack = 0;\n', '')).V4Store });
  await w.store.loadPage(501);
  await w.store.loadPage(501);
  assert.equal(w.store.snap.jumpBack, 501, '变异体：还留着');
  await w.store.loadPage(501);
  assert.equal(w.calls.length, 3, '变异体：第三次还去取');
});

test('对照：坏页当到头了——不计数、不清、不通知，视图照样一拍一要', async (t) => {
  const w = swapped(t, [mk(501), mk(503)], { pages: [{ ok: true, rows: [], more: false, broken: true }],
    Ctor: (await mutant('store', '        if (j.broken) return bail();\n', '        if (j.broken) return false;\n')).V4Store });
  await w.store.loadPage(501);
  assert.equal(w.store.snap.jumpBack, 501, '变异体：没清');
  assert.equal(olderEvents(w), 0, '变异体：没通知');
});

test('对照：连续两份快照不沿用——第一份记下的目标被第二份冲掉', async (t) => {
  const w = world(t, [mk(501), mk(503), mk(550), mk(600)], { snap: { gaps: GAP },
    Ctor: (await mutant('store', '(hadGaps ? old.firstRowId : (old.jumpBack || 0))', '(hadGaps ? old.firstRowId : 0)')).V4Store });
  w.store.status = 'live';
  w.store._onFrame({ kind: 'snapshot', toSeq: 5, snapshot: { rows: range(5001, 5003), epoch: 'e2', older: true } });
  assert.equal(w.store.snap.jumpBack, 501);
  w.store._onFrame({ kind: 'snapshot', toSeq: 6, snapshot: { rows: range(6001, 6003), epoch: 'e3', older: true } });
  assert.equal(w.store.snap.jumpBack || 0, 0, '变异体：冲掉了');
});

test('对照：被快照作废的那趟算失败——目标白白少一次机会（在途时快照到、请求随后断掉：走的是异常那条路）', async (t) => {
  let fail;
  const w = swapped(t, [mk(501), mk(503)], { fetch: () => new Promise((_, no) => { fail = no; }),
    Ctor: (await mutant('store', '        if (at === self.snap.jumpBack && c.live()) {\n', '        if (at === self.snap.jumpBack) {\n')).V4Store });
  const p = w.store.loadPage(501);
  w.store._onFrame({ kind: 'snapshot', toSeq: 6, snapshot: { rows: range(6001, 6003), epoch: 'e3', older: true } });
  fail(new Error('断网'));
  await p;
  assert.equal(w.store.snap.jumpBackTries, 1, '变异体：计了一次');
});

test('fetch 同步抛出（CSP 违规、扩展拦截）不会把单飞锁永久占住：这一趟当没取到，之后照常发请求', async (t) => {
  const have = [mk(501), mk(503), mk(600)];
  let n = 0;
  const w = world(t, have, { snap: { gaps: GAP }, fetch: (url) => {
    n++;
    if (n === 1) throw new Error('connect-src');
    return Promise.resolve({ ok: true, rows: [mk(550), mk(551)], more: false });
  } });
  assert.equal(await w.store.fillGap(600), false);
  assert.equal(await w.store.fillGap(600), true, '锁没被占住');
  assert.equal(n, 2);
  assert.deepEqual(ids(w.store.snap.rows), [501, 503, 550, 551, 600]);
  // 对照：清锁只写在函数体的 finally 里（同步抛出时回执还没登记、清不到）
  const bad = (await mutant('store', '    p.then(clear, clear);\n', '')).V4Store;
  const w2 = world(t, have, { snap: { gaps: GAP }, Ctor: bad, fetch: (url) => {
    n++;
    if (n === 3) throw new Error('connect-src');
    return Promise.resolve({ ok: true, rows: [mk(550), mk(551)], more: false });
  } });
  assert.equal(await w2.store.fillGap(600), false);
  assert.equal(await w2.store.fillGap(600), false, '变异体：再调返回的是那张旧回执');
  assert.equal(n, 3, '变异体：第二次没发请求');
});

// ---- 展示模型仓库：导轨与落地链走直达 ----------------------------------------

/** 假的投影仓库 + 记下取页的调用。Ctor 给变异体用。 */
function cm(t, rows, o = {}, Ctor = convModel) {
  const listeners = [];
  const calls = [];
  const store = {
    snap: Object.assign({ rows, state: {}, seq: 0, epoch: 'e1', older: true }, o.snap || {}),
    subscribe(fn) { listeners.push(fn); return () => listeners.splice(listeners.indexOf(fn), 1); },
    push(ev) { for (const fn of listeners.slice()) fn(ev); },
    loadPage(at) {
      calls.push(['loadPage', at]);
      return o.loadPage ? o.loadPage(at, store) : Promise.resolve(false);
    },
    fillGap(before) {
      calls.push(['fillGap', before]);
      return o.fillGap ? o.fillGap(before, store) : Promise.resolve(false);
    },
    loadOlder(until, want) {
      calls.push(['loadOlder', until || 0, want]);
      return o.loadOlder ? o.loadOlder(until, store, want) : Promise.resolve(false);
    },
  };
  const m = Ctor(store, { quiet: true, now: () => 1000 });
  t.after(() => m.dispose());
  return { store, calls, m };
}
const turns = async (n) => { for (let i = 0; i < n; i++) await new Promise((ok) => setTimeout(ok, 0)); };

test('导轨直达：取包含目标行的那一页，页到了重算、单元里有那个回合；目标在不在手里由仓库判', async (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const page = renumber(turn(R(), 't5'), 501);
  const w = cm(t, have, { loadPage: (at, store) => new Promise((ok) => setTimeout(() => {
    store.snap = Object.assign({}, store.snap, { rows: page.concat(store.snap.rows), gaps: [{ after: 503, before: 3001 }] });
    store.push({ kind: 'older', snap: store.snap });
    ok(true);
  }, 0)) });
  const p = w.m.jumpTo(page[0].rowId);
  assert.equal(w.m.get().loading, true, '在途时报出来');
  assert.equal(await p, true);
  assert.deepEqual(w.calls, [['loadPage', 501]]);
  const s = w.m.get();
  assert.equal(s.loading, false);
  assert.deepEqual(s.units.map((u) => u.key), ['t5', 'gap:3001', 't30']);
  await w.m.jumpTo(have[1].rowId);
  assert.deepEqual(w.calls[1], ['loadPage', 3002], '展示模型不自己判在不在手里：原样交给仓库，在手里不取是仓库的口径');
});

test('直达在途时又点了一枚：在途收尾后为它取', async (t) => {
  const have = renumber(turn(R(), 't30'), 3001);
  const pages = [renumber(turn(R(), 't5'), 501), renumber(turn(R(), 't2'), 201)];
  const w = cm(t, have, { loadPage: (at, store) => new Promise((ok) => setTimeout(() => {
    const pg = pages.shift();
    store.snap = Object.assign({}, store.snap, { rows: pg.concat(store.snap.rows) });
    store.push({ kind: 'older', snap: store.snap });
    ok(true);
  }, 0)) });
  const p1 = w.m.jumpTo(501);
  const p2 = w.m.jumpTo(201);
  assert.equal(p2, p1, '在途时谁要都是同一张回执');
  await p1;
  await turns(4);
  assert.deepEqual(w.calls, [['loadPage', 501], ['loadPage', 201]]);
  assert.deepEqual(ids(w.store.snap.rows), [201, 202, 203, 501, 502, 503, 3001, 3002, 3003]);
});

test('排着的那一行落在缺口里：在第一行之后、却不在手里的也要为它取；没有缺口就不取', async (t) => {
  const have = [mk(501), mk(503), mk(600)];
  const fetched = [];
  const w = cm(t, have, { snap: { gaps: GAP }, loadPage: (at) => new Promise((ok) => setTimeout(() => { fetched.push(at); ok(false); }, 0)) });
  const p = w.m.loadOlder();              // 往前翻在途
  assert.equal(w.m.jumpTo(550), p, '在途：排着');
  await p; await turns(4);
  assert.deepEqual(fetched, [550], '落在缺口里：为它直达取页');
  assert.equal(w.m.get().gaps, true, '报给视图：中间有缺口，导轨点缺口里的刻度也取得到');
  const plain = cm(t, have);
  const p2 = plain.m.loadOlder();
  plain.m.jumpTo(503);
  await p2; await turns(4);
  assert.deepEqual(plain.calls.filter((c) => c[0] === 'loadPage'), [], '没有缺口：那一行在手里');
  assert.equal(plain.m.get().gaps, false);
});

test('对照：排着的行不看缺口——落在缺口里的那一行当成在手里，永远不为它取', async (t) => {
  const bad = (await mutant('conv', 'return (gaps || []).some((g) => g.after < w && w < g.before) ? w : 0;', 'return 0;')).convModel;
  const have = [mk(501), mk(503), mk(600)];
  const fetched = [];
  const w = cm(t, have, { snap: { gaps: GAP }, loadPage: (at) => new Promise((ok) => setTimeout(() => { fetched.push(at); ok(false); }, 0)) }, bad);
  const p = w.m.loadOlder();
  w.m.jumpTo(550);
  await p; await turns(4);
  assert.deepEqual(fetched, [], '变异体：没取');
});

test('仓库记着「要直达回去的那一页」时报给视图，仓库清掉就跟着没有', (t) => {
  const have = [mk(501), mk(503)];
  const w = cm(t, have);
  assert.equal(w.m.get().jumpBack, 0, '没有要回去的');
  w.store.snap = Object.assign({}, w.store.snap, { jumpBack: 501 });
  w.store.push({ kind: 'older', snap: w.store.snap });
  assert.equal(w.m.get().jumpBack, 501);
  w.store.snap = Object.assign({}, w.store.snap, { jumpBack: 0 });
  w.store.push({ kind: 'older', snap: w.store.snap });
  assert.equal(w.m.get().jumpBack, 0);
});

test('填缺口走仓库的 fillGap；合上之后缺口单元没了', async (t) => {
  const left = renumber(turn(R(), 't5'), 501);
  const right = renumber(turn(R(), 't30'), 3001);
  const rows = left.concat(right);
  const w = cm(t, rows, { snap: { gaps: [{ after: 503, before: 3001 }] },
    fillGap: (before, store) => new Promise((ok) => setTimeout(() => {
      store.snap = Object.assign({}, store.snap, { gaps: [] });
      store.push({ kind: 'older', snap: store.snap });
      ok(true);
    }, 0)) });
  assert.deepEqual(w.m.get().units.map((u) => u.key), ['t5', 'gap:3001', 't30']);
  assert.equal(await w.m.fillGap(3001), true);
  assert.deepEqual(w.calls, [['fillGap', 3001]]);
  assert.deepEqual(w.m.get().units.map((u) => u.key), ['t5', 't30']);
});

test('对照：导轨直达走成一页页往前翻', async (t) => {
  const bad = (await mutant('conv', 'return finish(store.loadPage(at));', 'return finish(store.loadOlder(at));')).convModel;
  const have = renumber(turn(R(), 't30'), 3001);
  const calls = [];
  const store = { snap: { rows: have, state: {}, seq: 0, epoch: 'e1', older: true },
    subscribe() { return () => {}; },
    loadPage: (at) => { calls.push(['loadPage', at]); return Promise.resolve(false); },
    loadOlder: (until) => { calls.push(['loadOlder', until]); return Promise.resolve(false); } };
  const m = bad(store, { quiet: true, now: () => 1000 });
  t.after(() => m.dispose());
  await m.jumpTo(501);
  assert.deepEqual(calls, [['loadOlder', 501]]);
});

test('走真仓库 + 展示模型：直达回去的那一页取不回来时视图照规则再要，两次之后 out.jumpBack 归零、不再要', async (t) => {
  const w = world(t, [mk(501), mk(503)], { snap: { gaps: GAP }, pages: [{ ok: false }, { ok: false }, { ok: false }] });
  w.store.status = 'live';
  const m = convModel(w.store, { quiet: true, now: () => 1000 });
  t.after(() => m.dispose());
  const asks = [];
  // 视图那一行（timeline.jsx 的 useLand）：仓库每报一回就看一眼——目标在、没在途就 jumpTo
  m.subscribe(() => {
    const o = m.get();
    if (o.jumpBack && !o.loading) { asks.push(o.jumpBack); m.jumpTo(o.jumpBack); }
  });
  w.store._onFrame({ kind: 'snapshot', toSeq: 5, snapshot: { rows: range(5001, 5003), epoch: 'e2', older: true } });
  for (let i = 0; i < 4; i++) await w.c.advance(0);
  assert.deepEqual(asks, [501, 501], '要了两次就停');
  assert.equal(m.get().jumpBack, 0);
  assert.equal(w.calls.filter((q) => q.before === '701').length, 2, '为这一条目标发的直达请求恰好两次（开头补页排着的那一行各走各的，不算）');
});

test('对照：空页清了目标却不通知展示模型——视图手里的 jumpBack 还是旧值，一拍一要、没有上限', async (t) => {
  const bad = (await mutant('store', "          self._notify({ kind: 'older', snap: self.snap });\n        }\n        return false;\n      };",
    "        }\n        return false;\n      };")).V4Store;
  const w = world(t, [mk(501), mk(503)], { snap: { gaps: GAP }, Ctor: bad, pages: new Array(12).fill({ ok: false }) });
  w.store.status = 'live';
  const m = convModel(w.store, { quiet: true, now: () => 1000 });
  t.after(() => m.dispose());
  const asks = [];
  m.subscribe(() => {
    const o = m.get();
    if (o.jumpBack && !o.loading && asks.length < 12) { asks.push(o.jumpBack); m.jumpTo(o.jumpBack); }
  });
  w.store._onFrame({ kind: 'snapshot', toSeq: 5, snapshot: { rows: range(5001, 5003), epoch: 'e2', older: true } });
  for (let i = 0; i < 12; i++) await w.c.advance(0);
  assert.equal(asks.length, 12, '变异体：撞上限，没有自己停');
});
