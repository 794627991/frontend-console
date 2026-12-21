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
//   · 旧连接的错误回调迟到（已换新流）不许把新流清掉——带对照：去掉身份判断，断言必红。
// 只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { cut, mutant, readWeb, run } from './helpers/async-rig.mjs';

const SRC = readWeb('term/terminal-core.js');
const SEG = cut(SRC, '// 全部终端共用一条 SSE', '\n}\n\n// ---- 断连状态处理');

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
  const logs = { banner: [] };
  const api = run(SEG, {
    EventSource: FakeES,
    connections: conns,
    setTimeout: (fn, ms) => { const id = ++seq; timers.set(id, { fn, ms }); return id; },
    clearTimeout: (id) => { timers.delete(id); },
    appendRaw: (pid, d) => calls.push(['raw', pid, d]),
    exitScreen: (pid) => calls.push(['exitScreen', pid]),
    enterScreen: (pid) => calls.push(['enterScreen', pid]),
    handleConnState: (pid, c, it) => calls.push(['connstate', pid, it.state]),
    notifyPop: (...a) => logs.banner.push(a),
  }, 'return { connectSSE, closeTermStreamIfIdle, dispatchStreamItem };');
  const add = (pid) => { conns[pid] = { portId: pid }; api.connectSSE(pid, conns[pid]); return conns[pid]; };
  const close = (pid) => { delete conns[pid]; api.closeTermStreamIfIdle(pid); };
  const fireTimers = () => { const list = [...timers.values()]; timers.clear(); list.forEach((t) => t.fn()); };
  return { api, made, conns, calls, add, close, fireTimers, timers, FakeES };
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
