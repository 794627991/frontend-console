// 会话投影仓库（web/js/harness/v4store.js）：帧处理与重订阅的水位。
//
// 仓库在模块顶层取 window，所以先装假宿主再按 ES 模块加载真的它。连接换成假的事件流（测试决定
// 什么时候来 ack、来帧、断线），定时器换成假的，状态推进器（协议模块的 applyDeltas）换成记录器——
// 这里钉的是仓库「这一帧落不落、落下之后游标走到哪、断线重订阅带不带水位」，推进器自己另有测试。
// 断言全用可观察的行为，不读仓库的内部字段。游标判定的规则本体在 core/seqstate.js（另有测试），
// 这里每条关键行为带变异对照，另读源码钉住接线。
// 只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { install } from './helpers/fake-dom.mjs';
import { clock } from './helpers/fake-clock.mjs';

const host = install();                             // 整个文件用同一套宿主，不卸
const { V4Store } = await web('harness/v4store.js');
const V4P = host.win.V4P;                           // 协议模块把状态推进器挂在 window 上
const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/harness/v4store.js'), 'utf8');

/** 改坏仓库的一处再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + from.slice(0, 60));
  return (await loadSource(bad, 'harness/v4store.js')).V4Store;
}

const snap0 = () => ({ rows: [], epoch: 'E1' });
const query = (url) => Object.fromEntries(new URL(url, 'http://x').searchParams);
const kinds = (events) => events.map((e) => e.kind || 'status');

/** 假的事件流：每个实例记下地址与监听器，由测试发 ack、发帧、断线。 */
class Feed {
  constructor(url) {
    this.url = url;
    this.l = {};
    this.onerror = null;
    Feed.all.push(this);
  }
  addEventListener(type, fn) { (this.l[type] = this.l[type] || []).push(fn); }
  close() { this.closed = true; }
  ack(a) { this.emit('ack', a); }
  emit(type, data) { for (const fn of this.l[type] || []) fn({ data: JSON.stringify(data) }); }
  deltas(fromSeq, toSeq, tag) {
    this.emit('frame', { kind: 'deltas', fromSeq, toSeq, deltas: [{ tag }] });
  }
}
Feed.all = [];

/** 假的事件流 + 假的存储 + 记录型的状态推进器；返回仓库与各项记录。一条用例只建一个。
 *  Ctor 给变异体用（对照）。 */
function world(t, o = {}, Ctor = V4Store) {
  const c = clock(t);
  const applied = [];
  const events = [];
  const items = new Map(Object.entries(o.storage || {}));
  const g = globalThis;
  const saved = new Map();
  const put = (k, v) => { saved.set(k, g[k]); g[k] = v; };
  Feed.all = [];
  put('EventSource', Feed);
  put('localStorage', { getItem: (k) => (items.has(k) ? items.get(k) : null),
                        setItem: (k, v) => { items.set(k, v); } });
  put('setInterval', () => 0);                      // 静默判死不是这里测的：不让它真跑
  put('clearInterval', () => {});
  const realApply = V4P.applyDeltas;
  V4P.applyDeltas = (snap, deltas) => { applied.push([snap, deltas]); };
  const store = new Ctor('sid1', o.topic || 'sub:a');
  store.subscribe((ev) => events.push(ev));
  t.after(() => {
    store.close();
    V4P.applyDeltas = realApply;
    for (const [k, v] of saved) { if (v === undefined) delete g[k]; else g[k] = v; }
  });
  return { c, applied, events, store, feeds: Feed.all, items };
}

/** 连上并拿到第一份快照：仓库进入 live，游标在 5。 */
function live(w, snap = snap0()) {
  w.store.connect();
  const f = w.feeds[0];
  f.ack({ epoch: 'E1', inc: 'I1', mode: 'snapshot' });
  f.emit('frame', { kind: 'snapshot', toSeq: 5, snapshot: snap });
  w.events.length = 0;
  return f;
}
const appliedTags = (w) => w.applied.map((x) => x[1][0].tag);

// ---- 帧落不落 ----

test('冷连接：只报会话与主题，不带水位；状态是 connecting', (t) => {
  const w = world(t);
  w.store.connect();
  assert.equal(w.store.status, 'connecting');
  assert.equal(w.feeds.length, 1);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' });
});

test('快照落账：整体替换、游标走到 toSeq、进入 live、通知一次快照', (t) => {
  const w = world(t);
  const snap = { rows: [{ kind: 'user_input', cmd: 'c1' }], epoch: 'E1' };
  const before = w.store.snap;
  live(w, snap);
  assert.equal(w.store.status, 'live');
  assert.deepEqual(w.store.snap, snap);
  assert.notEqual(w.store.snap, before, '整体换成快照那一份，不在旧状态上改');
  assert.equal(w.store.seq, 5);
  assert.deepEqual(w.applied, [], '快照不经过增量推进器');
});

test('衔接的增量：应用、游标前进、通知带上线性与整份状态', (t) => {
  const w = world(t);
  const f = live(w);
  const held = w.store.snap;           // 帧与快照都经过序列化，仓库拿到的是新对象：落账后再取
  f.deltas(5, 8, 'a');
  assert.equal(w.applied.length, 1);
  assert.equal(w.applied[0][0], held, '增量落在当前这份状态上');
  assert.deepEqual(w.applied[0][1], [{ tag: 'a' }]);
  assert.equal(w.store.seq, 8);
  assert.equal(w.store.snap, held, '增量不换状态对象');
  assert.deepEqual(kinds(w.events), ['deltas']);
  assert.deepEqual(w.events[0].deltas, [{ tag: 'a' }]);
  assert.equal(w.events[0].snap, held);
});

test('区间头对上了、但区间不前进的增量（空的、倒退的）：不应用、游标不动、不通知，也不重连', (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  w.events.length = 0;
  f.deltas(8, 8, 'repeat');            // 空区间
  f.deltas(8, 7, 'behind');            // 区间倒着走
  f.deltas(8, 8, 'repeat2');
  assert.deepEqual(appliedTags(w), ['a']);
  assert.equal(w.store.seq, 8);
  assert.deepEqual(w.events, []);
  assert.equal(w.store.status, 'live', '区间不前进不是断档：还在线上，不去重订阅');
  assert.equal(w.feeds.length, 1, '没有新开事件流');
});

test('同一帧原样再来一次：按断档处理——不叠上去，重订阅不带水位', async (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  w.events.length = 0;
  w.feeds.length = 0;
  f.deltas(5, 8, 'a');                 // 游标已经在 8：这一帧的区间头已经走过
  assert.deepEqual(appliedTags(w), ['a'], '同一段内容没有叠成两遍');
  assert.equal(w.store.seq, 8);
  assert.equal(w.store.status, 'reconnecting');
  await w.c.advance(1000);
  assert.equal(w.feeds.length, 1);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' }, '不带水位：让服务端给一份快照对齐');
});

test('坏帧（不是 JSON）不动状态', (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  f.l.frame.forEach((fn) => fn({ data: '{坏的' }));
  assert.equal(w.store.seq, 8);
  assert.equal(w.store.status, 'live');
});

test('断档：不应用、立即重订阅，且重订阅不带水位（让服务端给一份快照）', async (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  w.events.length = 0;
  w.feeds.length = 0;
  f.deltas(6, 9, 'gap');               // 本地游标是 8，这一帧从 6 开始：中间断了一截
  assert.deepEqual(appliedTags(w), ['a'], '断档的那一帧不猜、不应用');
  assert.equal(w.store.seq, 8, '游标停在断档前');
  assert.equal(w.store.status, 'reconnecting');
  assert.deepEqual(kinds(w.events), ['status']);
  await w.c.advance(1000);             // 重连退避
  assert.equal(w.feeds.length, 1);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' }, '不带 epoch / seq / inc');
  assert.equal(w.store.status, 'connecting');
});

test('增量推进器抛错：异常冒泡、游标不动；服务端的下一帧按断档处理', async (t) => {
  const w = world(t);
  const f = live(w);
  const real = V4P.applyDeltas;
  V4P.applyDeltas = () => { throw new Error('坏增量'); };
  assert.throws(() => f.deltas(5, 8, 'bad'), /坏增量/);
  assert.equal(w.store.seq, 5, '状态没落下，游标也不许走');
  V4P.applyDeltas = real;
  w.feeds.length = 0;
  f.deltas(8, 11, 'next');             // 服务端以为 5~8 已经落了
  assert.deepEqual(w.applied, [], '不猜');
  assert.equal(w.store.status, 'reconnecting');
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' }, '不带水位');
});

// ---- 重订阅带不带水位 ----

test('正常断线（游标没断）：重订阅带着水位', async (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  w.feeds.length = 0;
  f.onerror();                         // 连接断了
  assert.equal(w.store.status, 'reconnecting');
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url),
    { sid: 'sid1', topic: 'sub:a', epoch: 'E1', seq: '8', inc: 'I1' }, '携水位续传');
});

test('强制重对齐：重订阅不带水位，让服务端给一份权威快照', async (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  w.feeds.length = 0;
  w.store.realign();
  assert.equal(w.store.status, 'reconnecting');
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' }, '强制重对齐之后');
});

test('命令发出后投影迟迟不动的看门狗：到点强制重对齐', async (t) => {
  const w = world(t);
  live(w);
  w.store.markPending('cmd-1');
  await w.c.advance(1999);
  assert.equal(w.store.status, 'live', '没到点不动');
  await w.c.advance(1);
  assert.equal(w.store.status, 'reconnecting', '等满看门狗：强制重对齐');
  w.feeds.length = 0;
  await w.c.advance(1000);
  assert.equal(w.feeds.length, 1);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' }, '不带水位');
});

test('命令已经在投影里对上了账：看门狗到点也不重对齐', async (t) => {
  const w = world(t);
  const f = live(w);
  w.store.markPending('cmd-2');
  f.emit('frame', { kind: 'snapshot', toSeq: 6,
                    snapshot: { rows: [{ kind: 'user_input', cmd: 'cmd-2' }], epoch: 'E1' } });
  await w.c.advance(5000);
  assert.equal(w.store.status, 'live');
  assert.equal(w.feeds.length, 1);
});

test('服务端要从头来（ack 说给的是快照）：游标作废，快照帧到达才恢复', async (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  w.feeds.length = 0;
  f.onerror();
  await w.c.advance(1000);
  const f2 = w.feeds[0];
  assert.equal(query(f2.url).seq, '8', '先带着水位去续传');
  f2.ack({ epoch: 'E1', inc: 'I9', mode: 'snapshot' });   // 服务端：换了实例，续传不了
  assert.equal(w.store.seq, 0, '游标作废');
  assert.equal(w.store.status, 'reconnecting', '快照帧还没到，不算连上');
  f2.emit('frame', { kind: 'snapshot', toSeq: 30, snapshot: snap0() });
  assert.equal(w.store.status, 'live');
  assert.equal(w.store.seq, 30);
  w.feeds.length = 0;
  f2.onerror();
  await w.c.advance(1000);
  assert.equal(query(w.feeds[0].url).seq, '30', '快照落账后不再等快照：重订阅带新水位');
});

test('主会话游标作废后重连：重新垫上本地保存的那份快照', async (t) => {
  const KEY = 'hg_v4snap:sid1:main';
  const pad = { rows: [{ kind: 'user_input', cmd: 'old' }], epoch: 'E0' };
  const w = world(t, { topic: 'main', storage: { [KEY]: JSON.stringify({ snapshot: pad, toSeq: 12, inc: 'I0' }) } });
  const f = live(w);
  const auth = { rows: [{ kind: 'user_input', cmd: 'new' }], epoch: 'E1' };
  f.emit('frame', { kind: 'snapshot', toSeq: 20, snapshot: auth });
  assert.equal(JSON.parse(w.items.get(KEY)).toSeq, 20, '权威快照已写回本地');
  w.events.length = 0;
  w.feeds.length = 0;
  f.onerror();
  await w.c.advance(1000);
  assert.equal(query(w.feeds[0].url).seq, '20');
  const f2 = w.feeds[0];
  f2.ack({ inc: 'I9', mode: 'snapshot' });   // 游标作废
  w.feeds.length = 0;
  f2.onerror();
  await w.c.advance(1000);
  assert.deepEqual(kinds(w.events).slice(-2), ['snapshot', 'status'], '重连时重新垫片');
  assert.deepEqual(w.store.snap, auth, '垫的是本地最新那份权威快照');
  assert.equal(w.store.seq, 20);
  assert.equal(w.store.status, 'connecting');
});

test('游标作废之后快照没到就断了：重订阅不许带旧游标', async (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  w.feeds.length = 0;
  f.onerror();
  await w.c.advance(1000);
  const f2 = w.feeds[0];
  f2.ack({ inc: 'I9', mode: 'snapshot' });
  w.feeds.length = 0;
  f2.onerror();
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' });
});

test('续传的 ack 一到就算连上；游标还是零的时候断线，重订阅不带水位', async (t) => {
  const w = world(t);
  w.store.connect();
  const f = w.feeds[0];
  f.ack({ epoch: 'E1', inc: 'I1', mode: 'resume' });
  assert.equal(w.store.status, 'live');
  w.feeds.length = 0;
  f.onerror();
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' }, '没有游标可续');
});

test('断档后重订阅（不带水位），服务端说其实能续传：以它为准，清掉「等快照」——再断线就带水位', async (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 8, 'a');
  w.feeds.length = 0;
  f.deltas(6, 9, 'gap');               // 断档：置「等快照」、重订阅（不带水位）
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'sub:a' });
  const f2 = w.feeds[0];
  f2.ack({ epoch: 'E1', inc: 'I1', mode: 'resume' });
  assert.equal(w.store.status, 'live');
  w.feeds.length = 0;
  f2.onerror();
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url),
    { sid: 'sid1', topic: 'sub:a', epoch: 'E1', seq: '8', inc: 'I1' }, '游标还在，只是刚才不被信任');
});

test('没等到 ack 就来了首帧（衔接的增量）：直接进入 live；没有代次时断线不带水位，有了才带', async (t) => {
  const w = world(t);
  w.store.connect();
  const f = w.feeds[0];
  f.deltas(0, 2, 'no-ack');
  assert.equal(w.store.status, 'live');
  assert.deepEqual(appliedTags(w), ['no-ack']);
  assert.equal(w.store.seq, 2);
  f.ack({ epoch: 'E1', inc: 'I1', mode: 'resume' });
  w.feeds.length = 0;
  f.onerror();
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url),
    { sid: 'sid1', topic: 'sub:a', epoch: 'E1', seq: '2', inc: 'I1' });
});

// ---- 不是活动中的连接 ----

test('已暂停、已关闭的仓库不收增量', (t) => {
  const w = world(t);
  const f = live(w);
  f.deltas(5, 6, 'a');
  w.store.pause();
  assert.equal(w.store.status, 'paused');
  f.deltas(6, 7, 'paused');
  w.store.close();
  f.deltas(6, 7, 'closed');
  assert.deepEqual(appliedTags(w), ['a']);
  assert.equal(w.store.seq, 6);
});

test('从没连过的仓库不收增量，状态也不动', (t) => {
  const w = world(t);
  w.store._onFrame({ kind: 'deltas', fromSeq: 0, toSeq: 1, deltas: [{ tag: 'idle' }] });
  assert.deepEqual(w.applied, []);
  assert.equal(w.store.status, 'idle');
  assert.equal(w.store.seq, 0);
});

// ---- 冷启动的垫片 ----

test('主会话冷启动：先垫本地保存的上一份快照（可能过期），之后的权威快照整体覆盖', (t) => {
  const pad = { rows: [{ kind: 'user_input', cmd: 'old' }], epoch: 'E0' };
  const w = world(t, { topic: 'main',
                       storage: { 'hg_v4snap:sid1:main': JSON.stringify({ snapshot: pad, toSeq: 12, inc: 'I0' }) } });
  w.store.connect();
  assert.deepEqual(w.store.snap, pad, '垫片立现');
  assert.equal(w.store.seq, 12);
  assert.deepEqual(kinds(w.events), ['snapshot', 'status']);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main' }, '垫片的游标不拿来续传（没有代次）');
  const padded = w.store.snap;
  const auth = { rows: [{ kind: 'user_input', cmd: 'new' }], epoch: 'E1' };
  w.feeds[0].emit('frame', { kind: 'snapshot', toSeq: 40, snapshot: auth });
  assert.deepEqual(w.store.snap, auth, '权威快照整体替换，不与垫片合并');
  assert.notEqual(w.store.snap, padded);
  assert.deepEqual(w.store.snap.rows.map((r) => r.cmd), ['new']);
  assert.equal(JSON.parse(w.items.get('hg_v4snap:sid1:main')).toSeq, 40, '权威快照写回本地');
});

test('垫片坏了、空的，按没有处理', (t) => {
  const w = world(t, { topic: 'main', storage: { 'hg_v4snap:sid1:main': '{坏的' } });
  w.store.connect();
  assert.equal(w.store.seq, 0);
  assert.deepEqual(w.events.map((e) => e.kind || 'status'), ['status']);
});

test('垫片是一份没有行的快照：不垫，按没有处理', (t) => {
  const empty = JSON.stringify({ snapshot: { rows: [], epoch: 'E0' }, toSeq: 12, inc: 'I0' });
  const w = world(t, { topic: 'main', storage: { 'hg_v4snap:sid1:main': empty } });
  w.store.connect();
  assert.equal(w.store.seq, 0);
  assert.deepEqual(kinds(w.events), ['status']);
});

test('垫着本地快照、还没对上服务端就断线：重来报的是重连中，但仍然不带水位（没有代次）', async (t) => {
  const pad = { rows: [{ kind: 'user_input', cmd: 'old' }], epoch: 'E0' };
  const w = world(t, { topic: 'main',
                       storage: { 'hg_v4snap:sid1:main': JSON.stringify({ snapshot: pad, toSeq: 12, inc: 'I0' }) } });
  w.store.connect();
  assert.equal(w.store.status, 'connecting');
  const f = w.feeds[0];
  w.feeds.length = 0;
  f.onerror();
  await w.c.advance(1000);
  assert.equal(w.store.status, 'reconnecting');
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main' });
});

// ---- 接线 ----
// （会话域别处不许置旧标志、不许调仓库私有的重连——那是全量扫描，归
//  tests/test_state_guards.py；这里只钉仓库文件自己）

const count = (s, k) => s.split(k).length - 1;

test('接线：仓库把帧交给公共件判，自己不再比较区间头', () => {
  assert.match(SRC, /^import \{ seqState \} from '\.\.\/core\/seqstate\.js';$/m);
  assert.ok(!SRC.includes('f.fromSeq !=='), '「区间衔接不衔接」在公共件里判');
  assert.ok(!SRC.includes('f.toSeq >'), '「序号有没有前进」在公共件里判');
  assert.equal(count(SRC, 'this._cur.advance('), 1, '增量的判定只有一个入口');
  assert.equal(count(SRC, 'this._cur.land('), 1, '快照落账只有一个入口');
});

// ---- 对照（变异）：改坏仓库的一处，对应的行为断言必须红 ----

test('对照（变异）：断档后只丢帧、不重订阅', async (t) => {
  const Bad = await mutant("if (applied === 'gap') this._scheduleReconnect();", "if (applied === 'gap') return;");
  const w = world(t, {}, Bad);
  const f = live(w);
  w.feeds.length = 0;
  f.deltas(6, 9, 'gap');
  assert.equal(w.store.status, 'live', '变异体：断档之后还装作连着');
  await w.c.advance(1000);
  assert.equal(w.feeds.length, 0, '变异体：没有重订阅');
});

test('对照（变异）：区间不前进也当断档——一个空区间一来就去重订阅', async (t) => {
  const Bad = await mutant("if (applied === 'gap') this._scheduleReconnect();",
                           "if (applied !== 'applied') this._scheduleReconnect();");
  const w = world(t, {}, Bad);
  const f = live(w);
  w.feeds.length = 0;
  f.deltas(8, 8, 'repeat');
  assert.equal(w.store.status, 'reconnecting', '变异体：空区间把还连着的连接判成了断档');
  await w.c.advance(1000);
  assert.equal(w.feeds.length, 1, '变异体：去重订阅了');
});

test('对照（变异）：重订阅带不带水位只看有没有游标、不看可不可信', async (t) => {
  const Bad = await mutant('if (this.epoch && this._cur.resumable()) {', 'if (this.epoch && this._cur.seq > 0) {');
  const w = world(t, {}, Bad);
  live(w);
  w.feeds.length = 0;
  w.store.realign();
  await w.c.advance(1000);
  assert.equal(query(w.feeds[0].url).seq, '5', '变异体：说了要权威快照，却带着旧水位去续传');
});

test('对照（变异）：realign 只重连、不取消对游标的信任', async (t) => {
  const Bad = await mutant('    this._cur.distrust();\n    this._scheduleReconnect();', '    this._scheduleReconnect();');
  const w = world(t, {}, Bad);
  live(w);
  w.feeds.length = 0;
  w.store.realign();
  await w.c.advance(1000);
  assert.equal(query(w.feeds[0].url).seq, '5', '变异体：带着旧水位去续传');
});

test('对照（变异）：服务端说要从头来，游标不归零（主会话就不会重新垫片）', async (t) => {
  const Bad = await mutant('          self._cur.reset();', '          self._cur.distrust();');
  const pad = { rows: [{ kind: 'user_input', cmd: 'old' }], epoch: 'E0' };
  const w = world(t, { topic: 'main',
                       storage: { 'hg_v4snap:sid1:main': JSON.stringify({ snapshot: pad, toSeq: 12, inc: 'I0' }) } }, Bad);
  const f = live(w);
  w.events.length = 0;
  w.feeds.length = 0;
  f.onerror();
  await w.c.advance(1000);
  const f2 = w.feeds[0];
  f2.ack({ inc: 'I9', mode: 'snapshot' });
  w.feeds.length = 0;
  f2.onerror();
  await w.c.advance(1000);
  assert.equal(w.feeds.length, 1, '先确认变异体也走到了重连');
  assert.ok(!kinds(w.events).includes('snapshot'), '变异体：游标没作废，重连时没有重新垫片');
});

test('对照（变异）：增量落了账不通知渲染层', async (t) => {
  const Bad = await mutant("if (applied !== 'applied') return;", 'return;');
  const w = world(t, {}, Bad);
  const f = live(w);
  f.deltas(5, 8, 'a');
  assert.deepEqual(appliedTags(w), ['a'], '状态是落了');
  assert.deepEqual(w.events, [], '变异体：界面不知道');
});
