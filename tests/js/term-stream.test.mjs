// 终端共用 SSE 的自测（web/js/term/terminal-core.js 的 connectSSE / ensureTermStream /
// dispatchStreamItem / closeTermStreamIfIdle）：从真实源码切出那一段，配上假的 EventSource、
// 假的连接表与调用记录真跑。
//
// 钉的是用户实锤「ssh 开启超过 4 个必定出问题，开启 4 个所有 ssh 都无法使用了」的修法：
//   · 不论开几个连接，整页只 new 一条 EventSource，地址不带 port_id；
//   · 一条流上的帧按 item.port 分发到对应连接（raw / screenctl / connstate），别人的帧不串；
//   · 帧缺 port 或连接已关：丢掉、不炸；
//   · 握手帧（type=hello）吃掉；
//   · 流断了：还有终端就 2 秒后重连（仍只有一条），没终端就不重连；
//   · 关掉一个连接不关流，关掉最后一个才关；全关后重开能再建一条；
//   · 旧连接的错误回调迟到（已换新流）不许把新流清掉——带对照：去掉身份判断，断言必红；
//   · 端口 ID 跨代复用（关掉 h1 后同主机重开，拿到的还是 ssh:h1:22）：旧连接堵在重连里迟到的
//     状态帧不许落到新终端上——帧里的连接代次与建连时拿到的不符就丢；缺一边无从判断，照常分发
//     ——带对照：去掉代次判断，迟到的「重连失败」会给新终端盖上遮罩。
// 只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { cut, mutant, readWeb, run } from './helpers/async-rig.mjs';

const SRC = readWeb('term/terminal-core.js');
const SEG = cut(SRC, '// 全部终端共用一条 SSE', '\n}\n\n// ---- 断连状态处理');
// 断连遮罩那一段（handleConnState）：要用它验「新终端有没有被盖上遮罩」时真跑
const STATE = cut(SRC, 'function handleConnState(portId, conn, item) {', '\n}\n');

/** 断连遮罩的替身：记下每次加进来的类名（show = 盖上）。 */
function overlay() {
  const o = { added: [], shown: [], nodes: {} };
  o.classList = {
    add: (c) => { o.added.push(c); o.shown.push(c); },
    remove: (c) => { o.shown = o.shown.filter((x) => x !== c); },
    contains: (c) => o.shown.includes(c),
  };
  o.querySelector = (sel) => (o.nodes[sel] ||= { textContent: '' });
  return o;
}

function rig(extra = {}) {
  const made = [];
  const timers = new Map();
  let seq = 0;
  class FakeES {
    constructor(url) { this.url = url; this.closed = 0; this.onmessage = null; this.onerror = null; made.push(this); }
    close() { this.closed++; }
    emit(obj) { this.onmessage({ data: JSON.stringify(obj) }); }
    fail() { this.onerror && this.onerror(); }
  }
  const conns = {};
  const calls = [];
  const logs = { banner: [], pops: [] };
  const handleConnState = extra.realConnState
    ? run(STATE, { notifyPop: (...a) => logs.pops.push(a) }, 'return handleConnState;')
    : (pid, c, it) => calls.push(['connstate', pid, it.state]);
  const api = run(SEG, {
    EventSource: FakeES,
    connections: conns,
    setTimeout: (fn, ms) => { const id = ++seq; timers.set(id, { fn, ms }); return id; },
    clearTimeout: (id) => { timers.delete(id); },
    appendRaw: (pid, d) => calls.push(['raw', pid, d]),
    exitScreen: (pid) => calls.push(['exitScreen', pid]),
    enterScreen: (pid) => calls.push(['enterScreen', pid]),
    handleConnState,
    notifyPop: (...a) => logs.banner.push(a),
  }, 'return { connectSSE, closeTermStreamIfIdle, dispatchStreamItem, addTermWatcher };');
  // meta 是建连响应交给 buildTerminal 的那一份（连接代次在 meta.gen）
  const add = (pid, meta) => { conns[pid] = { portId: pid, meta }; api.connectSSE(pid, conns[pid]); return conns[pid]; };
  const close = (pid) => { delete conns[pid]; api.closeTermStreamIfIdle(pid); };
  const fireTimers = () => { const list = [...timers.values()]; timers.clear(); list.forEach((t) => t.fn()); };
  return { api, made, conns, calls, add, close, fireTimers, timers, FakeES, logs };
}

test('开 4 个 SSH（再多也一样）整页只开一条 EventSource，且不带 port_id', () => {
  const r = rig();
  for (let i = 1; i <= 8; i++) r.add('ssh:h' + i + ':22');
  assert.equal(r.made.length, 1, '只建一条共用流');
  assert.equal(r.made[0].url, '/api/stream', '不带 port_id');
  assert.ok(!r.made[0].url.includes('?'), '没有查询串');
  assert.equal(r.made[0].closed, 0);
});

test('帧按 item.port 分发：raw / screenctl / connstate 各归各的连接，别人的不串、缺 port 丢掉、握手帧不落地', () => {
  const r = rig();
  const a = r.add('ssh:h1:22');
  const b = r.add('ssh:h2:22');
  const es = r.made[0];
  es.emit({ type: 'hello' });
  assert.deepEqual(r.calls, [], '握手帧不吃进业务');
  es.emit({ kind: 'raw', port: 'ssh:h1:22', data: 'ls\r\n' });
  es.emit({ kind: 'raw', port: 'ssh:h2:22', data: 'pwd\r\n' });
  es.emit({ kind: 'screenctl', port: 'ssh:h2:22', state: 'enter' });
  es.emit({ kind: 'screenctl', port: 'ssh:h2:22', state: 'exit' });
  es.emit({ kind: 'connstate', port: 'ssh:h1:22', state: 'down', detail: 'x' });
  es.emit({ kind: 'raw', data: '无主' });                     // 没有 port
  es.emit({ kind: 'raw', port: 'ssh:gone:22', data: 'ghost' });  // 连接不在表里
  es.emit({ kind: 'raw', port: 'ssh:h1:22', data: 'after' });
  assert.deepEqual(r.calls, [
    ['raw', 'ssh:h1:22', 'ls\r\n'],
    ['raw', 'ssh:h2:22', 'pwd\r\n'],
    ['enterScreen', 'ssh:h2:22'],
    ['exitScreen', 'ssh:h2:22'],
    ['connstate', 'ssh:h1:22', 'down'],
    ['raw', 'ssh:h1:22', 'after'],
  ]);
  void a; void b;
});

test('非 JSON / 空帧不炸；流断了仍有终端：2 秒后重连仍只有一条，没终端就不重连', () => {
  const r = rig();
  r.add('ssh:h1:22');
  const es = r.made[0];
  es.onmessage({ data: 'not json' });
  es.onmessage({ data: 'null' });
  es.fail();
  assert.equal(es.closed, 1, '断的旧流关掉');
  assert.equal(r.made.length, 1, '等到 2 秒再重连');
  assert.equal(r.timers.size, 1);
  assert.equal([...r.timers.values()][0].ms, 2000);
  r.fireTimers();
  assert.equal(r.made.length, 2, '重连建新流');
  assert.equal(r.made[1].url, '/api/stream');
  // 新流断了但终端都关了：不重连
  r.close('ssh:h1:22');
  assert.equal(r.made[1].closed, 1, '关最后一条终端 → 关流');
  r.made[1].fail();
  assert.equal(r.timers.size, 0, '没终端不排重连');
  assert.equal(r.made.length, 2);
});

test('关一个连接不断流；关最后一个才关流；全关后再开能再建一条', () => {
  const r = rig();
  r.add('ssh:h1:22');
  r.add('ssh:h2:22');
  r.close('ssh:h1:22');
  assert.equal(r.made[0].closed, 0, '还有终端：流不断');
  // 已关连接的帧不再分发（连接已出表）
  r.made[0].emit({ kind: 'raw', port: 'ssh:h1:22', data: 'late' });
  assert.deepEqual(r.calls, [], '已关连接的迟到帧丢掉');
  r.made[0].emit({ kind: 'raw', port: 'ssh:h2:22', data: 'ok' });
  assert.equal(r.calls.length, 1);
  r.close('ssh:h2:22');
  assert.equal(r.made[0].closed, 1, '最后一条关 → 流关');
  r.add('ssh:h3:22');
  assert.equal(r.made.length, 2, '全关后重开会建新流');
  assert.equal(r.made[1].url, '/api/stream');
});

test('关最后一个连接时清掉挂着的重连定时器；全关后再开不等旧定时器，直接建流', () => {
  const r = rig();
  r.add('ssh:h1:22');
  r.made[0].fail();                       // 排了 2 秒重连
  assert.equal(r.timers.size, 1);
  r.close('ssh:h1:22');
  assert.equal(r.timers.size, 0, '关掉最后一条：重连定时器取消');
  r.add('ssh:h2:22');
  assert.equal(r.made.length, 2, '重开立即建流');
  r.fireTimers();
  assert.equal(r.made.length, 2, '旧定时器不会再建一条');
});

test('旧流的 error 迟到（已换成新流）不许动新流', () => {
  const r = rig();
  r.add('ssh:h1:22');
  const es1 = r.made[0];
  es1.fail();                             // _termES 清空、排重连
  r.fireTimers();                         // 建了 es2
  const es2 = r.made[1];
  es1.onerror();                          // 旧流再报错（迟到）
  assert.equal(es2.closed, 0, '新流没被旧流的迟到错误关掉');
  assert.equal(r.made.length, 2, '没有多建一条');
  assert.equal(r.timers.size, 0, '旧流迟到也没有排重连');
  // 对照：去掉身份判断后，同样的迟到会把新流清掉并多排一次重连
  const bad = mutant(SEG, '    if (_termES !== es) return;\n', '');
  const made = [];
  class ES2 { constructor(u) { this.url = u; made.push(this); } close() { this.c = 1; } }
  let id = 0; const ts = new Map();
  const api2 = run(bad, {
    EventSource: ES2, connections: {}, setTimeout: (fn) => { ts.set(++id, fn); return id; },
    clearTimeout: (i) => ts.delete(i), appendRaw() {}, exitScreen() {}, enterScreen() {},
    handleConnState() {}, notifyPop() {},
  }, 'return { connectSSE, closeTermStreamIfIdle };');
  api2.connectSSE('p', {});
  const m1 = made[0];
  m1.onerror();                           // 排重连
  [...ts.values()].forEach((f) => f());   // 建出第二条
  ts.clear();
  m1.onerror();                           // 旧流迟到：对照版会把新流清掉并再排重连
  [...ts.values()].forEach((f) => f());
  assert.ok(made.length > 2, '变异体（无身份判断）会多建流：' + made.length);
});

test('同一连接重复 connectSSE 幂等；close 一个没登记过的 id 不误关别人的流', () => {
  const r = rig();
  r.add('ssh:h1:22');
  r.add('ssh:h1:22');
  assert.equal(r.made.length, 1);
  r.api.closeTermStreamIfIdle('ssh:never:22');
  assert.equal(r.made[0].closed, 0, '没登记过的 id 不影响流');
});

// ---- 端口 ID 跨代复用：旧连接的迟到帧不许落到同 ID 的新终端上 ----

test('关 h1 后同 id 重开，再喂旧连接的 connstate：新 conn 不许 show（代次对不上就丢）', () => {
  const r = rig({ realConnState: true });
  r.add('ssh:h1:22', { gen: 'G1' });
  r.close('ssh:h1:22');
  const fresh = r.add('ssh:h1:22', { gen: 'G2' });       // 同主机重开：port_id 一样，代次是新的
  fresh.discOverlay = overlay();
  const es = r.made[0];
  // 旧连接的读线程还堵在重连里：醒来后发出「重连失败」
  es.emit({ kind: 'connstate', port: 'ssh:h1:22', state: 'retrying', detail: '重连失败，6s 后自动重试（按 R 立即重连）', gen: 'G1' });
  es.emit({ kind: 'connstate', port: 'ssh:h1:22', state: 'down', detail: 'SSH channel EOF', gen: 'G1' });
  assert.deepEqual(fresh.discOverlay.added, [], '新终端没被盖上断连遮罩');
  es.emit({ kind: 'raw', port: 'ssh:h1:22', data: '旧连接的尾巴', gen: 'G1' });
  es.emit({ kind: 'screenctl', port: 'ssh:h1:22', state: 'enter', gen: 'G1' });
  assert.deepEqual(r.calls, [], '旧连接的 raw / screenctl 也一并不分发');
  // 新连接自己的帧照常
  es.emit({ kind: 'raw', port: 'ssh:h1:22', data: '新连接的输出', gen: 'G2' });
  assert.deepEqual(r.calls, [['raw', 'ssh:h1:22', '新连接的输出']]);
  es.emit({ kind: 'connstate', port: 'ssh:h1:22', state: 'down', detail: '新连接断了', gen: 'G2' });
  assert.deepEqual(fresh.discOverlay.added, ['show'], '新连接自己断了才盖遮罩');
  es.emit({ kind: 'connstate', port: 'ssh:h1:22', state: 'up', detail: '重连成功', gen: 'G2' });
  assert.deepEqual(fresh.discOverlay.shown, [], '自己的重连成功：撤遮罩');
  assert.deepEqual(r.logs.pops, [['ssh:h1:22 重连成功', 4000, false, 'ssh']], '只提示这一次重连成功');

  // 对照：去掉代次判断，同一个迟到的「重连失败」就给新终端盖上遮罩
  const bad = mutant(SEG, '  if (_frameStale(item, conn)) return;\n', '');
  const conn = { portId: 'ssh:h1:22', meta: { gen: 'G2' }, discOverlay: overlay() };
  const api2 = run(bad, {
    connections: { 'ssh:h1:22': conn }, appendRaw() {}, exitScreen() {}, enterScreen() {},
    handleConnState: run(STATE, { notifyPop() {} }, 'return handleConnState;'), notifyPop() {},
  }, 'return dispatchStreamItem;');
  api2({ kind: 'connstate', port: 'ssh:h1:22', state: 'retrying', detail: '重连失败', gen: 'G1' });
  assert.deepEqual(conn.discOverlay.added, ['show'], '变异体（不比代次）：旧连接的状态帧盖到了新终端上');
});

test('帧或连接缺代次：无从判断，照常分发', () => {
  const r = rig();
  r.add('ssh:old:22');                            // 这条连接建连时没拿到代次
  r.add('ssh:new:22', { gen: 'G9' });
  r.api.dispatchStreamItem({ kind: 'raw', port: 'ssh:old:22', data: 'a', gen: 'G1' });
  r.api.dispatchStreamItem({ kind: 'raw', port: 'ssh:new:22', data: 'b' });     // 帧里没带代次
  r.api.dispatchStreamItem({ kind: 'raw', port: 'ssh:new:22', data: 'c', gen: 'G9' });
  r.api.dispatchStreamItem({ kind: 'raw', port: 'ssh:new:22', data: 'd', gen: 'G1' });
  assert.deepEqual(r.calls, [
    ['raw', 'ssh:old:22', 'a'],
    ['raw', 'ssh:new:22', 'b'],
    ['raw', 'ssh:new:22', 'c'],
  ], '缺一边的分发，两边都有且对得上的分发，对不上的丢');
});

// ---- AI 同屏终端的观察者：与左侧终端共用一条合并流，互不误关 ----
test('观察者与左侧终端共用合并流：注销观察者不关流、不改左侧登记；左侧关掉才关流', () => {
  const r = rig();
  r.add('COM3');
  const got = [];
  const off = r.api.addTermWatcher('COM3', { raw: (t) => got.push(t), state: (it) => got.push('S:' + it.state) });
  assert.equal(r.made.length, 1, '复用已有的合并流');
  const es = r.made[0];
  es.emit({ kind: 'raw', port: 'COM3', data: 'left+right\r\n' });
  es.emit({ kind: 'connstate', port: 'COM3', state: 'down' });
  assert.deepEqual(r.calls, [['raw', 'COM3', 'left+right\r\n'], ['connstate', 'COM3', 'down']], '左侧照常收');
  assert.deepEqual(got, ['left+right\r\n', 'S:down'], '观察者也收到同一份帧');
  // 用户关掉分屏（注销观察者）：左侧终端还开着——流不关，左登记还在，后续输出还到
  off();
  assert.equal(es.closed, 0, '左侧还在：流不关');
  es.emit({ kind: 'raw', port: 'COM3', data: 'after\r\n' });
  assert.deepEqual(r.calls[r.calls.length - 1], ['raw', 'COM3', 'after\r\n'], '左侧继续收输出');
  assert.equal(got.length, 2, '观察者注销后不再收');
  // 再关左侧：流这才关
  r.close('COM3');
  assert.equal(es.closed, 1, '左侧也关了：流关');
});

test('只有观察者（左侧没有终端 tab）：流按需建、帧转发给它；注销后流关', () => {
  const r = rig();
  const got = [];
  const off = r.api.addTermWatcher('ssh:h:22', { raw: (t) => got.push(t), state: () => {} });
  assert.equal(r.made.length, 1, '没有左侧连接也建一条合并流');
  r.made[0].emit({ kind: 'raw', port: 'ssh:h:22', data: 'ai\r\n' });
  assert.deepEqual(got, ['ai\r\n'], '连接表里没有它，帧按观察者表转发');
  assert.deepEqual(r.calls, [], '左侧没有这条连接：不往左侧分发');
  off();
  assert.equal(r.made[0].closed, 1, '最后一个观察者注销：流关');
});

test('先关左侧、观察者还在：流留着；观察者注销才关', () => {
  const r = rig();
  r.add('COM3');
  const off = r.api.addTermWatcher('COM3', { raw: () => {}, state: () => {} });
  r.close('COM3');
  assert.equal(r.made[0].closed, 0, '观察者还在看这条连接：左侧关闭不关流');
  off();
  assert.equal(r.made[0].closed, 1, '观察者也没了：流关');
});

test('对照（变异）：观察者注销时调 closeTermStreamIfIdle —— 把左侧还在用的流关掉', () => {
  const bad = mutant(SEG, '      if (!_streamWanted()) _closeTermStream();',
                     '      closeTermStreamIfIdle(portId);');
  let made = null;
  class FakeES { constructor(u) { this.url = u; this.closed = 0; } close() { this.closed++; } }
  const conns = {};
  const api = run(bad, {
    EventSource: FakeES, connections: conns,
    setTimeout: () => 1, clearTimeout() {},
    appendRaw() {}, exitScreen() {}, enterScreen() {}, handleConnState() {},
  }, 'return { connectSSE, closeTermStreamIfIdle, dispatchStreamItem, addTermWatcher, _termStreamPorts };');
  conns.COM3 = { portId: 'COM3', meta: {} };
  api.connectSSE('COM3', conns.COM3);
  const off = api.addTermWatcher('COM3', { raw() {}, state() {} });
  off();
  assert.equal(api._termStreamPorts.size, 0, '变异体：左侧 COM3 的流登记被观察者注销删了');
});
