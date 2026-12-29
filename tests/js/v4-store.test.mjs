// 会话投影仓库（web/js/harness/v4store.js）：帧处理与重订阅的水位。
//
// 仓库在模块顶层取 window，所以先装假宿主再按 ES 模块加载真的它。连接换成假的事件流（测试决定
// 什么时候来 ack、来帧、断线），定时器换成假的，状态推进器（协议模块的 applyDeltas）换成记录器——
// 这里钉的是仓库「这一帧落不落、落下之后游标走到哪、断线重订阅带不带水位、本地垫片什么时候写」，推进器自己另有测试。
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
const PAD_DELAY = 300;        // 权威快照落定后隔这么一会儿才写本地垫片
const PAD_KEY = 'hg_v4snap:sid1:main';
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
  // 写垫片的每一次都记下（键、写的是第几号）：这一拍写没写、写了几回、写的是哪一份。
  // o.quota 给了就模拟配额：超过这么多字符的 setItem 抛 QuotaExceededError
  const puts = [];
  put('localStorage', { getItem: (k) => (items.has(k) ? items.get(k) : null),
                        removeItem: (k) => { items.delete(k); },
                        setItem: (k, v) => {
                          if (o.quota && v.length > o.quota) {
                            const e = new Error('quota'); e.name = 'QuotaExceededError'; throw e;
                          }
                          items.set(k, v); puts.push([k, JSON.parse(v).toSeq]);
                        } });
  put('setInterval', () => 0);                      // 静默判死不是这里测的：不让它真跑
  put('clearInterval', () => {});
  // 取页的请求：地址记进 calls；应答按 o.pages 的顺序出（给了 o.fetch 就由它定，测在途的那些用例用）
  const calls = [];
  const answer = o.fetch ? o.fetch : () => {
    const body = o.pages && o.pages.length ? o.pages.shift() : { ok: false, err: '没有这一页' };
    return Promise.resolve({ json: async () => body });
  };
  put('fetch', (url) => { calls.push(query(url)); return answer(url); });
  const realApply = V4P.applyDeltas;
  V4P.applyDeltas = (snap, deltas) => { applied.push([snap, deltas]); };
  const store = new Ctor('sid1', o.topic || 'sub:a', o.opt);
  store.subscribe((ev) => events.push(ev));
  t.after(() => {
    store.close();
    V4P.applyDeltas = realApply;
    for (const [k, v] of saved) { if (v === undefined) delete g[k]; else g[k] = v; }
  });
  return { c, applied, events, store, feeds: Feed.all, items, puts, calls };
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
  await w.c.advance(PAD_DELAY);                                // 权威快照隔一会儿才写回本地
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

test('主会话冷启动：先垫本地保存的上一份快照（可能过期），之后的权威快照整体覆盖', async (t) => {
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
  assert.equal(w.puts.length, 0, '快照到达这一拍不写：让视图先把这一列建出来');
  await w.c.advance(PAD_DELAY);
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

// ---- 本地垫片什么时候写 ----

test('本地垫片隔一会儿才写：快照到达那一拍不写；这期间落下的增量也算进去，游标与内容对得上', async (t) => {
  const w = world(t, { topic: 'main' });
  const f = live(w, { rows: [{ kind: 'user_input', cmd: 'c1' }], epoch: 'E1' });   // 游标 5
  assert.deepEqual(w.puts, [], '快照到达这一拍不写——视图正忙着把这一列建出来');
  f.deltas(5, 8, 'a');
  assert.deepEqual(w.puts, [], '增量落地这一拍也不写');
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [[PAD_KEY, 8]], '到点写一回，游标是到点那一刻的 8，不是快照那份的 5');
  assert.equal(JSON.parse(w.items.get(PAD_KEY)).inc, 'I1', '实例身份也带上：下次垫着它续传');
});

test('对照（变异）：垫片回到「快照一到就同步写」——到达这一拍就写了，跟重建挤在同一拍', async (t) => {
  const bad = await mutant("      this._notify({ kind: 'snapshot', snap: this.snap });\n      this._savePad();",
    "      this._notify({ kind: 'snapshot', snap: this.snap });\n"
    + "      try { localStorage.setItem('hg_v4snap:' + this.sid + ':main', JSON.stringify({ toSeq: f.toSeq })); }"
    + " catch (e) {} this._savePad();");
  const w = world(t, { topic: 'main' }, bad);
  live(w, snap0());
  assert.deepEqual(w.puts, [[PAD_KEY, 5]], '变异体：到达这一拍就写了');
});

test('这期间又来了一份快照：只写最后那份、只写一回', async (t) => {
  const w = world(t, { topic: 'main' });
  const f = live(w, snap0());
  f.emit('frame', { kind: 'snapshot', toSeq: 20, snapshot: snap0() });
  await w.c.advance(PAD_DELAY + 1);
  assert.deepEqual(w.puts, [[PAD_KEY, 20]]);
});

test('对照（变异）：来一份快照排一回写、不撤上一回——排了几回写几回', async (t) => {
  const bad = await mutant('    if (this._padTimer) clearTimeout(this._padTimer);', '');
  const w = world(t, { topic: 'main' }, bad);
  const f = live(w, snap0());
  f.emit('frame', { kind: 'snapshot', toSeq: 20, snapshot: snap0() });
  await w.c.advance(PAD_DELAY + 1);
  assert.deepEqual(w.puts, [[PAD_KEY, 20], [PAD_KEY, 20]], '变异体：写了两回');
});

test('到点时游标不可信（断档了、在等重订阅给的快照）：不写——不许留一份内容与游标对不上的垫片；下一份快照来了照常写', async (t) => {
  const w = world(t, { topic: 'main' });
  const f = live(w, snap0());
  f.deltas(6, 9, 'gap');                    // 断档：区间头对不上游标，游标转为不可信，重订阅
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [], '游标不可信：这一回不写');
  await w.c.advance(1000);                  // 重订阅连上了
  w.feeds[w.feeds.length - 1].emit('frame', { kind: 'snapshot', toSeq: 30, snapshot: snap0() });
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [[PAD_KEY, 30]]);
});

test('对照（变异）：写垫片不看游标可不可信——断档了还把旧游标写成垫片', async (t) => {
  const bad = await mutant('      if (!self._cur.resumable()) return;', '');
  const w = world(t, { topic: 'main' }, bad);
  const f = live(w, snap0());
  f.deltas(6, 9, 'gap');
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [[PAD_KEY, 5]], '变异体：写下了一份对不上的');
});

test('切走了也照写：切走之前刚到的那份快照要留下来，切回来才有得垫', async (t) => {
  const w = world(t, { topic: 'main' });
  live(w, snap0());
  w.store.close();
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [[PAD_KEY, 5]]);
});

test('对照（变异）：关闭时把排着的写取消——切回来没得垫', async (t) => {
  const bad = await mutant("  V4Store.prototype.close = function () {\n    this._closed = true;",
    "  V4Store.prototype.close = function () {\n    this._closed = true;\n"
    + "    if (this._padTimer) { clearTimeout(this._padTimer); this._padTimer = 0; }");
  const w = world(t, { topic: 'main' }, bad);
  live(w, snap0());
  w.store.close();
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [], '变异体：切走时取消了');
});

test('会话删掉了：排着的那一回写垫片收回来，到点不再写回——切走的旧仓库也一起收', async (t) => {
  const w = world(t, { topic: 'main' });
  live(w, snap0());
  const gone = new V4Store('sid1', 'main');            // 同一个会话先前的仓库：切走了，按约定它那一回照排
  gone.connect();
  w.feeds[1].ack({ epoch: 'E1', inc: 'I1', mode: 'snapshot' });
  w.feeds[1].emit('frame', { kind: 'snapshot', toSeq: 3, snapshot: snap0() });
  gone.close();
  V4Store.forgetPad('sid1');
  await w.c.advance(PAD_DELAY + 1);
  assert.deepEqual(w.puts, [], '两个仓库排着的都没写');
  assert.equal(w.items.has(PAD_KEY), false, '垫片键删掉之后没有被写回来');
  // 别的会话排着的不受影响
  const other = new V4Store('sid9', 'main');
  other.connect();
  w.feeds[2].ack({ epoch: 'E1', inc: 'I1', mode: 'snapshot' });
  w.feeds[2].emit('frame', { kind: 'snapshot', toSeq: 7, snapshot: snap0() });
  V4Store.forgetPad('sid1');
  await w.c.advance(PAD_DELAY + 1);
  assert.deepEqual(w.puts, [['hg_v4snap:sid9:main', 7]], '只收被删的那个会话的');
  other.close();
});

test('对照（变异）：删会话时找不到排着的写——垫片键刚删掉，到点又写回去', async (t) => {
  const bad = await mutant('    var group = _padWait[sid];\n    if (!group) return;', '    return;');
  const w = world(t, { topic: 'main' }, bad);
  live(w, snap0());
  bad.forgetPad('sid1');
  await w.c.advance(PAD_DELAY + 1);
  assert.deepEqual(w.puts, [[PAD_KEY, 5]], '变异体：写回了一份没人认的');
});

test('对照（变异）：排着写的仓库不登记——删会话时不知道有它，照样写回', async (t) => {
  const bad = await mutant('    if (group.indexOf(this) < 0) group.push(this);\n', '');
  const w = world(t, { topic: 'main' }, bad);
  live(w, snap0());
  bad.forgetPad('sid1');
  await w.c.advance(PAD_DELAY + 1);
  assert.deepEqual(w.puts, [[PAD_KEY, 5]], '变异体：写回了');
});

// 这一条读仓库的内部状态（「排着的」那张表）：到点之后表里留不留，从外面看不见，而留着就是关掉的仓库
// 连同它那一份投影一直被攥着——只能这么看
test('写没写都从「排着的」里摘掉：关掉的仓库不被这张表一直攥着', async (t) => {
  const src = SRC + '\nexport { _padWait as waiting };';
  const probe = await loadSource(src, 'harness/v4store.js');
  const w = world(t, { topic: 'main' }, probe.V4Store);
  live(w, snap0());
  assert.equal((probe.waiting.sid1 || []).length, 1, '前提：排着的时候在表里');
  await w.c.advance(PAD_DELAY);
  assert.equal(probe.waiting.sid1, undefined, '到点写完就摘掉');
  // 这一半写不了（游标不可信）：同样摘掉
  const f = live(w, snap0());
  f.deltas(6, 9, 'gap');
  assert.equal((probe.waiting.sid1 || []).length, 1, '前提：又排着一回');
  await w.c.advance(PAD_DELAY);
  assert.equal(probe.waiting.sid1, undefined, '没写也摘掉');
  // 对照：到点不摘
  const KEEP = '      var list = _padWait[self.sid];\n      if (list) {\n        var i = list.indexOf(self);\n'
    + '        if (i >= 0) { if (list.length === 1) delete _padWait[self.sid]; else list.splice(i, 1); }\n      }\n';
  assert.ok(SRC.includes(KEEP), '对照的原文不在了');
  const still = await loadSource(SRC.replace(KEEP, '') + '\nexport { _padWait as waiting };', 'harness/v4store.js');
  const w2 = world(t, { topic: 'main' }, still.V4Store);
  live(w2, snap0());
  await w2.c.advance(PAD_DELAY);
  assert.equal((still.waiting.sid1 || []).length, 1, '变异体：写完了还留在表里');
});

test('子窗的主题从来不写垫片', async (t) => {
  const w = world(t, { topic: 'sub:a' });
  live(w, snap0());
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, []);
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

// ---- 首屏与往上取页（主窗首屏只有尾部一窗，更早的行由 loadOlder 一页一页往前取；子窗不带首屏选项，照旧一次拿整个回合窗口）----

const row = (rowId, cmd) => ({ rowId, kind: 'user_input', cmd });
const ids = (w) => w.store.snap.rows.map((r) => r.rowId);
const padRows = (w) => JSON.parse(w.items.get(PAD_KEY)).snapshot.rows.map((r) => r.rowId);
const TAIL = { tail: 60 };
/** 应答挂在测试手里：调 give() 才回。Ctor 给变异体用。返回 { w, give }。 */
function slow(t, body, Ctor) {
  let give = null;
  const w = world(t, { topic: 'main', opt: TAIL,
                       fetch: () => new Promise((ok) => { give = () => ok({ json: async () => body }); }) }, Ctor);
  return { w, give: () => give() };
}

test('新画法的主窗冷连接：报「首屏至少多少行」；它还没有内容，不报范围', (t) => {
  const w = world(t, { topic: 'main', opt: TAIL });
  w.store.connect();
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main', tail: '60' });
});

test('不带首屏选项的主窗：有垫片也不报范围，照旧', (t) => {
  const pad = { rows: [row(30, 'old')], epoch: 'E0' };
  const w = world(t, { topic: 'main',
                       storage: { [PAD_KEY]: JSON.stringify({ snapshot: pad, toSeq: 12, inc: 'I0' }) } });
  w.store.connect();
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main' });
});

test('带着垫片来：报它已有的第一行，服务端照这个范围出快照、只补它缺的那一段', (t) => {
  const pad = { rows: [row(30, 'a'), row(31, 'b')], epoch: 'E1' };
  const w = world(t, { topic: 'main', opt: TAIL,
                       storage: { [PAD_KEY]: JSON.stringify({ snapshot: pad, toSeq: 12, inc: 'I0' }) } });
  w.store.connect();
  assert.deepEqual(w.store.snap, pad, '垫片立现');
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main', from: '30' },
    '垫片的游标不拿来续传（没有代次），已有的范围报上去');
});

test('对照（变异）：有了内容也只报首屏行数——带着垫片来却被缩成尾部一窗', async (t) => {
  const Bad = await mutant("qs += '&from=' + this.snap.rows[0].rowId;", "qs += '&tail=' + this.tail;");
  const pad = { rows: [row(30, 'a'), row(31, 'b')], epoch: 'E1' };
  const w = world(t, { topic: 'main', opt: TAIL,
                       storage: { [PAD_KEY]: JSON.stringify({ snapshot: pad, toSeq: 12, inc: 'I0' }) } }, Bad);
  w.store.connect();
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main', tail: '60' }, '变异体：没报已有的范围');
});

test('取一页：接在投影最前面，只收排在它已有的第一行之前的；不动游标、不过状态推进器；另发一种通知', async (t) => {
  const pages = [{ ok: true, before: 30, more: true, atSeq: 5, rows: [row(12, 'x'), row(29, 'y'), row(30, 'a'), row(40, 'z')] },
                 { ok: true, before: 12, more: false, atSeq: 5, rows: [row(3, 'p')] }];
  const w = world(t, { topic: 'main', opt: TAIL, pages });
  const f = live(w, { rows: [row(30, 'a'), row(31, 'b')], epoch: 'E1', older: true });
  w.events.length = 0;
  assert.equal(await w.store.loadOlder(), true);
  assert.deepEqual(ids(w), [12, 29, 30, 31], '12、29 接在最前面；30 它已经有；40 排在它已有的第一行之后，不是这一页的');
  assert.deepEqual(kinds(w.events), ['older']);
  assert.equal(w.events[0].snap, w.store.snap, '通知带的是整份状态');
  assert.equal(w.store.snap.firstRowId, 12);
  assert.equal(w.store.snap.older, true, '后面还有页');
  assert.equal(w.store.seq, 5, '取页不推进游标');
  assert.deepEqual(w.applied, [], '取页不是增量');
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: '30' }], '报的是它已有的第一行；一页多少行由服务端定');
  assert.equal(await w.store.loadOlder(), true);
  assert.deepEqual(ids(w), [3, 12, 29, 30, 31]);
  assert.equal(w.store.snap.older, false, '补完了');
  assert.equal(w.store.snap.firstRowId, 3);
  assert.equal(await w.store.loadOlder(), false, '补完了再要：不去取');
  assert.equal(w.calls.length, 2);
  f.deltas(5, 8, 'a');
  assert.deepEqual(appliedTags(w), ['a'], '之后的增量照常');
});

test('对照（变异）：取页不过滤——它已有的行、排在后面的行也被塞到最前面', async (t) => {
  const Bad = await mutant('return r.rowId < first;', 'return true;');
  const w = world(t, { topic: 'main', opt: TAIL,
                       pages: [{ ok: true, more: true, rows: [row(12, 'x'), row(30, 'a'), row(40, 'z')] }] }, Bad);
  live(w, { rows: [row(30, 'a'), row(31, 'b')], epoch: 'E1', older: true });
  assert.equal(await w.store.loadOlder(), true);
  assert.deepEqual(ids(w), [12, 30, 40, 30, 31], '变异体：重复的、靠后的都进来了');
});

test('对照（变异）：取页也当成通知之外的事——渲染层不知道内容长了', async (t) => {
  const Bad = await mutant("self._notify({ kind: 'older', snap: self.snap });", '');
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: false, rows: [row(12, 'x')] }] }, Bad);
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  await w.store.loadOlder();
  assert.deepEqual(ids(w), [12, 30], '状态是长了');
  assert.deepEqual(w.events, [], '变异体：界面不知道');
});

test('单飞：在途时谁要都是同一张回执、只去取一回、只通知一回；接上了之后再要才是新的一趟', async (t) => {
  const { w, give } = slow(t, { ok: true, more: true, rows: [row(20, 'x')] });
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  const p1 = w.store.loadOlder();
  const p2 = w.store.loadOlder(1);
  assert.equal(p2, p1, '同一张回执');
  give();
  assert.deepEqual([await p1, await p2], [true, true]);
  assert.deepEqual(ids(w), [20, 30]);
  assert.deepEqual(kinds(w.events), ['older']);
  assert.equal(w.calls.length, 1);
  const p3 = w.store.loadOlder();
  assert.notEqual(p3, p1);
  give();
  assert.equal(await p3, false, '服务端把同一页又给了一遍：它已有的行不叠成两遍');
  assert.deepEqual(ids(w), [20, 30]);
});

test('前头没有页了、投影是空的：不去取，回执是「没接上」', async (t) => {
  const w = world(t, { topic: 'main', opt: TAIL, pages: [] });
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: false });
  assert.equal(await w.store.loadOlder(), false, '前头没有页了');
  live(w, { rows: [], epoch: 'E1', older: true });
  assert.equal(await w.store.loadOlder(), false, '投影是空的');
  live(w, snap0());
  assert.equal(await w.store.loadOlder(), false, '快照没说有没有更早的');
  assert.equal(w.calls.length, 0);
});

test('转在后台时不去取', async (t) => {
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: false, rows: [row(12, 'x')] }] });
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  w.store.pause();
  assert.equal(await w.store.loadOlder(), false);
  assert.equal(w.calls.length, 0);
});

test('切走之后不去取；在途时切走，回来什么都不动', async (t) => {
  const { w, give } = slow(t, { ok: true, more: false, rows: [row(12, 'x')] });
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  const p = w.store.loadOlder();
  w.store.close();
  w.events.length = 0;
  give();
  assert.equal(await p, false);
  assert.deepEqual(ids(w), [30]);
  assert.deepEqual(w.events, []);
  assert.equal(await w.store.loadOlder(), false, '关着的仓库');
  assert.equal(w.calls.length, 1);
});

test('一路往前取（要第 1 行在手里）：一页 200 行地取到投影的第一行，只通知一回；取完前头没有页了', async (t) => {
  const page = (a, b, more) => ({ ok: true, more, rows: Array.from({ length: b - a + 1 }, (_, i) => row(a + i)) });
  const w = world(t, { topic: 'main', opt: TAIL,
                       pages: [page(620, 819, true), page(420, 619, true), page(300, 419, false)] });
  live(w, { rows: page(820, 829).rows, epoch: 'E1', older: true });
  assert.equal(await w.store.loadOlder(1), true);
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: '820', limit: '200' }, { sid: 'sid1', before: '620', limit: '200' },
                             { sid: 'sid1', before: '420', limit: '200' }], '每页从它已有的第一行往前要 200 行');
  const got = ids(w);
  assert.equal(got.length, 530);
  assert.deepEqual([got[0], got.at(-1)], [300, 829]);
  assert.deepEqual(kinds(w.events), ['older'], '取完只通知一回');
  assert.equal(w.store.snap.older, false);
});

test('对照（变异）：一路往前取却只取一页就停', async (t) => {
  const Bad = await mutant('if (!far || !more) break;', 'break;');
  const w = world(t, { topic: 'main', opt: TAIL,
                       pages: [{ ok: true, more: true, rows: [row(620, 'x')] }, { ok: true, more: false, rows: [row(500, 'y')] }] }, Bad);
  live(w, { rows: [row(820, 'a')], epoch: 'E1', older: true });
  await w.store.loadOlder(1);
  assert.equal(w.calls.length, 1, '变异体：第二页没去取');
  assert.deepEqual(ids(w), [620, 820]);
});

test('一路取到某一行在手里为止（导轨点了窗口之外的一个回合）：那一行所在的页取回来就停，不多取；只通知一回', async (t) => {
  const page = (a, b, more) => ({ ok: true, more, rows: Array.from({ length: b - a + 1 }, (_, i) => row(a + i)) });
  const w = world(t, { topic: 'main', opt: TAIL, pages: [page(620, 819, true), page(420, 619, true), page(300, 419, false)] });
  live(w, { rows: page(820, 829).rows, epoch: 'E1', older: true });
  assert.equal(await w.store.loadOlder(500), true);
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: '820', limit: '200' }, { sid: 'sid1', before: '620', limit: '200' }],
    '取到第 500 行所在的那一页就停');
  assert.deepEqual([ids(w)[0], ids(w).at(-1)], [420, 829]);
  assert.deepEqual(kinds(w.events), ['older'], '取完只通知一回');
  assert.equal(w.store.snap.older, true, '前头还有页：没取到头');
  // 要的那一行正好是某一页的第一行：也是那一页回来就停
  const w2 = world(t, { topic: 'main', opt: TAIL, pages: [page(620, 819, true), page(420, 619, false)] });
  live(w2, { rows: page(820, 829).rows, epoch: 'E1', older: true });
  assert.equal(await w2.store.loadOlder(620), true);
  assert.equal(w2.calls.length, 1);
  // 要的那一行已经在手里：不去取、不通知
  w.calls.length = 0;
  w.events.length = 0;
  assert.equal(await w.store.loadOlder(900), true);
  assert.equal(await w.store.loadOlder(500), true, '上一步已经取到第 420 行，第 500 行也在手里了');
  assert.deepEqual([w.calls, w.events], [[], []]);
});

test('对照（变异）：一路取到某一行——取到了那一行也不停，一直取到头', async (t) => {
  const Bad = await mutant('          if (rows[0].rowId <= until) break;', '          if (false) break;');
  const page = (a, b, more) => ({ ok: true, more, rows: Array.from({ length: b - a + 1 }, (_, i) => row(a + i)) });
  const w = world(t, { topic: 'main', opt: TAIL, pages: [page(620, 819, true), page(420, 619, true), page(300, 419, false)] }, Bad);
  live(w, { rows: page(820, 829).rows, epoch: 'E1', older: true });
  assert.equal(await w.store.loadOlder(500), true);
  assert.equal(w.calls.length, 3, '变异体：第三页也去取了');
});

test('对照（变异）：要的那一行已经在手里也去取一页', async (t) => {
  const Bad = await mutant('    if (far && until >= first) return Promise.resolve(true);', '');
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: true, rows: [row(620, 'x')] }] }, Bad);
  live(w, { rows: [row(820, 'a'), row(830, 'b')], epoch: 'E1', older: true });
  assert.equal(await w.store.loadOlder(900), true);
  assert.equal(w.calls.length, 1, '变异体：白取了一页');
});

test('指定每页行数（补齐开头被截断的回合用大页）：只取这一页、带上 limit；一路往前取时也以指定的为准', async (t) => {
  const page = (a, b, more) => ({ ok: true, more, rows: Array.from({ length: b - a + 1 }, (_, i) => row(a + i)) });
  const w = world(t, { topic: 'main', opt: TAIL, pages: [page(620, 819, true), page(570, 619, false)] });
  live(w, { rows: page(820, 829).rows, epoch: 'E1', older: true });
  assert.equal(await w.store.loadOlder(0, 200), true);
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: '820', limit: '200' }], '带上了每页行数；不是一路往前取，只取这一页');
  assert.deepEqual([ids(w)[0], ids(w).at(-1)], [620, 829]);
  assert.equal(w.store.snap.older, true, '前头还有页');
  assert.equal(await w.store.loadOlder(1, 50), true);
  assert.deepEqual(w.calls[1], { sid: 'sid1', before: '620', limit: '50' }, '一路往前取时也以指定的为准');
});

test('对照（变异）：每页行数只认一路往前取那一个值', async (t) => {
  const Bad = await mutant('var limit = want > 0 ? want : (far ? OLDER_BIG_PAGE : 0);', 'var limit = far ? OLDER_BIG_PAGE : 0;');
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: false, rows: [row(12, 'x')] }] }, Bad);
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  await w.store.loadOlder(0, 200);
  assert.deepEqual(w.calls, [{ sid: 'sid1', before: '30' }], '变异体：没带 limit');
});

test('在途时来了新快照：取页回来一页都不叠上去——它取的是换掉之前的那一份', async (t) => {
  const { w, give } = slow(t, { ok: true, more: false, rows: [row(12, 'x')] });
  const f = live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  const p = w.store.loadOlder();
  w.events.length = 0;
  f.emit('frame', { kind: 'snapshot', toSeq: 9, snapshot: { rows: [row(500, 'new')], epoch: 'E2', older: true } });
  give();
  assert.equal(await p, false, '这一趟作废');
  assert.deepEqual(ids(w), [500], '新快照原样，旧投影的页没叠上来');
  assert.deepEqual(kinds(w.events), ['snapshot'], '除了快照自己，没有别的通知');
});

test('对照（变异）：快照到达不作废在途的取页——还有「投影的开头换了」这一道拦着', async (t) => {
  const Bad = await mutant("      this._olderGuard.revoke();\n      this.snap = f.snapshot;", "      this.snap = f.snapshot;");
  const { w, give } = slow(t, { ok: true, more: false, rows: [row(12, 'x')] }, Bad);
  const f = live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  const p = w.store.loadOlder();
  f.emit('frame', { kind: 'snapshot', toSeq: 9, snapshot: { rows: [row(500, 'new')], epoch: 'E2', older: true } });
  give();
  assert.equal(await p, false);
  assert.deepEqual(ids(w), [500]);
});

test('对照（变异）：只拿掉「投影的开头换了」这一道——快照到达的作废仍拦着', async (t) => {
  const Bad = await mutant(" && self.snap.rows[0].rowId === first",
                           "");
  const { w, give } = slow(t, { ok: true, more: false, rows: [row(12, 'x')] }, Bad);
  const f = live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  const p = w.store.loadOlder();
  f.emit('frame', { kind: 'snapshot', toSeq: 9, snapshot: { rows: [row(500, 'new')], epoch: 'E2', older: true } });
  give();
  assert.equal(await p, false);
  assert.deepEqual(ids(w), [500]);
});

test('对照（变异）：两道都拿掉——旧投影的页叠到了新快照上', async (t) => {
  const Bad = await mutant("      return self._olderGuard.live(ticket) && self.snap.rows[0].rowId === first\n        && !!self.snap.tailOnly === tailOnly;",
                           '      return true;');
  const { w, give } = slow(t, { ok: true, more: false, rows: [row(12, 'x')] }, Bad);
  const f = live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  const p = w.store.loadOlder();
  f.emit('frame', { kind: 'snapshot', toSeq: 9, snapshot: { rows: [row(500, 'new')], epoch: 'E2', older: true } });
  give();
  assert.equal(await p, true, '变异体：当它接上了');
  assert.deepEqual(ids(w), [12, 500]);
});

test('取不到就照旧停在这一页：网络抛错、服务端说不行、回来的不是 JSON——投影不动、不通知、不进错误态，之后还能再取', async (t) => {
  let how = 'throw';
  const w = world(t, { topic: 'main', opt: TAIL, fetch: () => {
    if (how === 'throw') return Promise.reject(new Error('断网'));
    if (how === 'notok') return Promise.resolve({ json: async () => ({ ok: false, err: '会话不存在' }) });
    if (how === 'badjson') return Promise.resolve({ json: async () => { throw new SyntaxError('坏的'); } });
    return Promise.resolve({ json: async () => ({ ok: true, more: false, rows: [row(12, 'x')] }) });
  } });
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  w.events.length = 0;
  for (const kind of ['throw', 'notok', 'badjson']) {
    how = kind;
    assert.equal(await w.store.loadOlder(), false, kind);
  }
  assert.deepEqual(ids(w), [30]);
  assert.deepEqual(w.events, []);
  assert.equal(w.store.snap.older, true, '前头还有页：下次滚到顶再取');
  assert.equal(w.store.status, 'live');
  how = 'ok';
  assert.equal(await w.store.loadOlder(), true, '之后能再取');
  assert.deepEqual(ids(w), [12, 30]);
});

test('服务端说前面还有、给出来的却是空的：停下、当前头没有了，不空转', async (t) => {
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: true, rows: [] }] });
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  w.events.length = 0;
  assert.equal(await w.store.loadOlder(1), false);
  assert.equal(w.calls.length, 1);
  assert.deepEqual(ids(w), [30]);
  assert.equal(w.store.snap.older, false);
  assert.deepEqual(kinds(w.events), ['older'], '「前头没有了」也是一次变化：视图照它收起加载条');
});

test('补页之后隔一会儿把补全的写进垫片', async (t) => {
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: true, rows: [row(12, 'x'), row(29, 'y')] }] });
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(padRows(w), [30], '首屏先写了一回');
  w.puts.length = 0;
  await w.store.loadOlder();
  assert.deepEqual(w.puts, [], '页到达这一拍不写');
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [[PAD_KEY, 5]]);
  assert.deepEqual(padRows(w), [12, 29, 30], '垫片里是补全的');
});

test('对照（变异）：补页之后不排写垫片——下次冷启动垫的还是首屏那一截', async (t) => {
  const Bad = await mutant("        self._notify({ kind: 'older', snap: self.snap });\n        self._savePad();\n",
                           "        self._notify({ kind: 'older', snap: self.snap });\n");
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: false, rows: [row(12, 'x'), row(29, 'y')] }] }, Bad);
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  await w.c.advance(PAD_DELAY);
  w.puts.length = 0;
  await w.store.loadOlder();
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [], '变异体：补页之后没写');
});

test('补过页之后重连：报的第一行是补页之后的；要求重对齐时范围照报、不带水位', async (t) => {
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: false, rows: [row(12, 'x')] }] });
  const f = live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  await w.store.loadOlder();
  w.feeds.length = 0;
  f.onerror();
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main', from: '12', epoch: 'E1', seq: '5', inc: 'I1' },
    '正常断线：带水位，范围是补页之后的');
  w.feeds.length = 0;
  w.store.realign();
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main', from: '12' },
    '游标不可信：不带水位，已有的范围照报');
});

test('对照（变异）：有了内容也只报首屏行数——补过页再重连，服务端不知道它已经有到哪一行', async (t) => {
  const Bad = await mutant("qs += '&from=' + this.snap.rows[0].rowId;", "qs += '&tail=' + this.tail;");
  const w = world(t, { topic: 'main', opt: TAIL, pages: [{ ok: true, more: false, rows: [row(12, 'x')] }] }, Bad);
  live(w, { rows: [row(30, 'a')], epoch: 'E1', older: true });
  await w.store.loadOlder();
  w.feeds.length = 0;
  w.store.realign();
  await w.c.advance(1000);
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main', tail: '60' }, '变异体：范围丢了');
});

test('接线：只有主窗带首屏选项', () => {
  const M = fs.readFileSync(path.join(projectRoot, 'web/js/harness/v4main.js'), 'utf8');
  assert.ok(M.includes("new V4Store(sid, 'main', { tail: FIRST_SCREEN_ROWS })"), '主窗带首屏选项');
  // 主窗一处、子窗一处、子代理主区详情（焦点视图）一处；后两处都不带首屏选项（照子窗格：全量铺底）
  assert.equal(count(M, 'new V4Store('), 3, '主窗 / 子窗格 / 焦点视图各一处');
  assert.equal((M.match(/new V4Store\([^)]*, \{ tail:/g) || []).length, 1, '带首屏选项的只有主窗那一处');
});

test('接线：flowHooks / allHooks 把 main.js 注册的 flowAct 并进会话流的 hooks（退回 agentHooks 的变异要报）', () => {
  const M = fs.readFileSync(path.join(projectRoot, 'web/js/harness/v4main.js'), 'utf8');
  assert.ok(M.includes('function allHooks() { return Object.assign({}, agentHooks, _flowExtra || {}); }'),
    'allHooks = agentHooks + _flowExtra（main.js 注册的 flowAct）');
  assert.ok(M.includes('function flowHooks() {\n    return Object.assign({}, allHooks(), {'),
    '主窗的 hooks 并上 allHooks');
  // 真跑 allHooks：_flowExtra 的九个入口原样并进来，agentHooks 的键不丢
  const a = M.indexOf('  function allHooks() {');
  assert.ok(a > 0, 'v4main.js 里找不到 allHooks');
  const fn = M.slice(a, M.indexOf('\n', a) + 1);
  const NINE = { msgCopy() {}, msgResend() {}, msgEdit() {}, msgRewind() {}, copyCode() {}, openDocLink() {}, openImg() {}, quoteMenu() {}, teamGo() {} };
  const run = (extra) => new Function('agentHooks', '_flowExtra', fn + '\nreturn allHooks();')(
    { agentRunning() {}, agentFinal() {} }, extra);
  const got = run(NINE);
  assert.deepEqual(['agentRunning', 'agentFinal', ...Object.keys(NINE)].filter((k) => typeof got[k] === 'function').sort(),
    ['agentFinal', 'agentRunning', ...Object.keys(NINE)].sort(), '主窗与子窗格的 hooks 都带着 flowAct 的九个入口');
  assert.deepEqual(Object.keys(run(null)).sort(), ['agentFinal', 'agentRunning'], '没注册时只有 agentHooks');
  // 对照（变异）：主窗退回 agentHooks——flowAct 的入口一个都递不到组件手里
  const bad = M.replace('return Object.assign({}, allHooks(), {', 'return Object.assign({}, agentHooks, {');
  assert.notEqual(bad, M, '变异没有命中');
  assert.ok(!bad.includes('return Object.assign({}, allHooks(), {'), '自检：变异之后正面断言会报');
});

test('接线：画法只有 React 一种，没有开关（用户拍板「全落地，不留回退」）', () => {
  const dir = path.join(projectRoot, 'web/js/harness');
  const M = fs.readFileSync(path.join(dir, 'v4main.js'), 'utf8');
  assert.ok(M.includes('render = mountConversation(store, flow, flowHooks());'), '主窗是会话流');
  assert.ok(M.includes('var render = mountConversation(store, el, allHooks(), { sub: {'), '子窗格是同一套会话流');
  assert.equal(M.includes('data-flow'), false, '会话流是唯一画法：样式不再靠根元素上的作用域属性');
  for (const name of ['V4Bridge', 'FlowView', 'flowMode', "localStorage.getItem('hg_flow')", 'railSync', "mode === '1'"]) {
    assert.equal(M.includes(name), false, '接线器里不该再有：' + name);
  }
  // 手写的那一套（桥与手写装配的视图）文件不在了：留着就还有第二条路可走
  for (const gone of ['v4bridge.js', path.join('flow', 'view.js')]) {
    assert.equal(fs.existsSync(path.join(dir, gone)), false, '旧画法的文件还在：' + gone);
  }
  // 全前端不再读画法开关；窗格的管理那一层不再问「是不是 React」
  const walk = (d) => fs.readdirSync(d, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? walk(path.join(d, e.name)) : (/\.(js|jsx)$/.test(e.name) ? [path.join(d, e.name)] : []));
  for (const f of walk(dir)) {
    const src = fs.readFileSync(f, 'utf8');
    assert.equal(src.includes('hg_flow'), false, '还在读画法开关：' + path.relative(dir, f));
    assert.equal(src.includes('V4Main.mode'), false, '还在问「此刻用哪一种画法」：' + path.relative(dir, f));
  }
});

// ---- 垫片存不下整份：退而只存尾部一窗；尾部快建阶段的快照不当垫片 ----

test('配额满了整份存不下：垫片退而只存尾部 60 行（older 置真、firstRowId 跟着换），首屏照样能垫显', async (t) => {
  const big = { rows: Array.from({ length: 100 }, (_, i) => row(i + 1, 'c' + (i + 1))), epoch: 'E1' };
  const w = world(t, { topic: 'main', opt: TAIL, quota: 4000 });
  live(w, big);
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [[PAD_KEY, 5]], '退而写了一份');
  const saved = JSON.parse(w.items.get(PAD_KEY));
  assert.equal(saved.snapshot.rows.length, 60, '只留尾部 60 行');
  assert.equal(saved.snapshot.rows[0].rowId, 41, '是尾部那 60 行');
  assert.equal(saved.snapshot.rows[59].rowId, 100);
  assert.equal(saved.snapshot.firstRowId, 41, '首行号跟着尾部窗口换');
  assert.equal(saved.snapshot.older, true, '前面还有行没存进来，能往上翻页');
  assert.equal(saved.toSeq, 5, '游标与实例身份照带');
});

test('整份存得下：照整份存，不做尾部截断（退化只在超配额时发生）', async (t) => {
  const rows = Array.from({ length: 30 }, (_, i) => row(i + 1, 'c'));
  const w = world(t, { topic: 'main', opt: TAIL });
  live(w, { rows, epoch: 'E1', older: true });
  await w.c.advance(PAD_DELAY);
  const saved = JSON.parse(w.items.get(PAD_KEY));
  assert.equal(saved.snapshot.rows.length, 30, '没超配额：整份都在');
  assert.equal(saved.snapshot.older, true, '原来的 older 原样保留');
});

test('尾部快建阶段的快照（tailOnly）不拿去当垫片：等全量快照落下来再写', async (t) => {
  const w = world(t, { topic: 'main', opt: TAIL });
  const tail = { rows: [row(1, 'a'), row(2, 'b')], epoch: 'E1', tailOnly: true, older: true };
  live(w, tail);
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [], '尾部投影的快照不写垫片');
  const f = w.feeds[w.feeds.length - 1];
  f.emit('frame', { kind: 'snapshot', toSeq: 9, snapshot: { rows: [row(300, 'a')], epoch: 'E1', older: true } });
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [[PAD_KEY, 9]], '全量快照落下来才写');
  assert.equal(JSON.parse(w.items.get(PAD_KEY)).snapshot.tailOnly, undefined, '没带 tailOnly 标记');
});

test('对照（变异）：尾部快照照拿去当垫片——下一轮拿它的首行号当 from，对不上全量投影的行号', async (t) => {
  const bad = await mutant("      if (self.snap && self.snap.tailOnly) return;", '');
  const w = world(t, { topic: 'main', opt: TAIL }, bad);
  live(w, { rows: [row(1, 'a'), row(2, 'b')], epoch: 'E1', tailOnly: true, older: true });
  await w.c.advance(PAD_DELAY);
  assert.deepEqual(w.puts, [[PAD_KEY, 5]], '变异体：尾部快照写成了垫片');
});

test('配额只够更小的窗：60 行存不下就缩到 20 行，旧垫片留着不动（不删）', async (t) => {
  // 每行 text 约 400 字符：整份 100 行与尾 60 行都超 9000，尾 20 行（~8000）存得下
  const big = { rows: Array.from({ length: 100 }, (_, i) => row(i + 1, 'x'.repeat(400))), epoch: 'E1' };
  const w = world(t, { topic: 'main', opt: TAIL, quota: 9000 });
  live(w, big);
  await w.c.advance(PAD_DELAY);
  const saved = JSON.parse(w.items.get(PAD_KEY));
  assert.equal(saved.snapshot.rows.length, 20, '缩到 20 行的窗');
  assert.equal(saved.snapshot.rows[0].rowId, 81, '尾部 20 行');
  assert.equal(saved.snapshot.firstRowId, 81);
  assert.equal(saved.snapshot.older, true);
});

test('尾 10 行都存不下：旧垫片留着不动（不删；过期也按规则 1 整窗覆盖）', async (t) => {
  const old = JSON.stringify({ snapshot: { rows: [row(1, '旧')], epoch: 'E1' }, toSeq: 3, inc: 'I0' });
  const big = { rows: Array.from({ length: 30 }, (_, i) => row(i + 1, 'x'.repeat(9000))), epoch: 'E1' };
  const w = world(t, { topic: 'main', opt: TAIL, quota: 5000, storage: { [PAD_KEY]: old } });
  live(w, big);
  await w.c.advance(PAD_DELAY);
  assert.equal(w.items.get(PAD_KEY), old, '旧垫片原样留着');
  assert.equal(w.puts.length, 0, '没有成功写入新垫片（也没把旧垫片删掉）');
});

test('垫着的是尾部快照（tailOnly）：重连不拿它的首行号当 from，仍按首屏尾窗要', async (t) => {
  const tail = { rows: [row(60, 'a'), row(61, 'b')], epoch: 'E1', tailOnly: true, older: true };
  const w = world(t, { topic: 'main', opt: TAIL,
                       storage: { [PAD_KEY]: JSON.stringify({ snapshot: tail, toSeq: 5, inc: 'I0' }) } });
  w.store.connect();
  assert.deepEqual(query(w.feeds[0].url), { sid: 'sid1', topic: 'main', tail: '60' },
    'tailOnly 垫片不当成已有范围（它的行号是另一套空间）');
});
