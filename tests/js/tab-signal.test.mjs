// 标签页的销毁信号（web/js/core/tabs.js 的 tabSignal / runTabDisposed / removeConn）。
//
// 做法同 tab-registry.test.mjs：从真实的源码里切出那一段，放进 vm 上下文真的执行。
// 钉的是：各面板挂在标签连接上的监听随标签页一起消失——关标签页时先跑各域登记的清理钩子，
// 再作废信号；同一个连接只通知一次；出册只走 removeConn，出册之前一定通知过。
// 定时器随信号停的那一半在 timers.test.mjs。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/core/tabs.js'), 'utf8');

/** 切出销毁这一段（钩子表 + 信号表 + 通知 + 出册），在干净的上下文里求值；连接表是 conns。 */
function registry(src = SRC, conns = {}) {
  const a = src.indexOf('const _disposedHooks = [];');
  const k = src.indexOf('function removeConn(');
  const b = src.indexOf('\n}\n', k);
  assert.ok(a >= 0 && k > a && b > k, 'core/tabs.js 里找不到标签页销毁这一段');
  const ctx = { AbortController, connections: conns };
  vm.createContext(ctx);
  vm.runInContext(src.slice(a, b + 3)
    + '\nthis.__t = { hook: addTabDisposed, signal: tabSignal, dispose: runTabDisposed, remove: removeConn };', ctx);
  return ctx.__t;
}
/** 模拟一个面板挂在标签连接上的监听：返回「被叫了几次」。 */
function watch(r, conn) {
  let n = 0;
  r.signal(conn).addEventListener('abort', () => { n++; });
  return () => n;
}

test('同一个标签连接拿到的是同一把信号，不同连接的不一样；没关的时候是活的', () => {
  const r = registry();
  const a = { portId: 'a' }, b = { portId: 'b' };
  assert.equal(r.signal(a), r.signal(a));
  assert.notEqual(r.signal(a), r.signal(b));
  assert.equal(r.signal(a).aborted, false);
});

test('关标签页：先跑各域登记的清理钩子（按登记顺序），再作废信号——挂在信号上的监听被叫醒', () => {
  const r = registry();
  const seen = [];
  const conn = { portId: 'p' };
  r.hook(() => seen.push('一'));
  r.hook((c) => seen.push(['二', c === conn, r.signal(c).aborted]));   // 钩子里看到的信号还没作废
  const woken = watch(r, conn);
  assert.equal(woken(), 0);
  const sig = r.signal(conn);
  r.dispose(conn);
  assert.deepEqual(seen, ['一', ['二', true, false]], '钩子按登记顺序跑，跑的时候信号还是活的');
  assert.equal(sig.aborted, true);
  assert.equal(woken(), 1, '挂在信号上的监听被叫醒一次');
  // 关闭之后再对着这个连接取信号：还是那把已作废的——往上面挂东西不生效
  assert.equal(r.signal(conn), sig, '不会发一把新的活信号给已经关掉的标签页');
  let late = 0;
  r.signal(conn).addEventListener('abort', () => { late++; });
  assert.equal(late, 0, '已作废的信号上挂监听不生效');
});

test('同一个连接只通知一次：再通知不抛、不重复跑钩子；没取过信号的连接只跑钩子；别的标签页不受影响', () => {
  const r = registry();
  const conn = { portId: 'p' };                // 没取过信号：只有钩子可跑
  let n = 0;
  r.hook(() => { n++; });
  r.dispose(conn);
  assert.equal(n, 1);
  r.dispose(conn);
  assert.equal(n, 1, '通知过就不再通知');
  const other = { portId: 'q' };
  const otherWoken = watch(r, other);
  r.dispose(conn);
  assert.equal(r.signal(other).aborted, false, '别的标签页的信号不受影响');
  assert.equal(otherWoken(), 0);
});

test('出册只走 removeConn：先通知（钩子、作废信号）、后出册；钩子跑的时候连接还在表里', () => {
  const conns = { p: { portId: 'p' } };
  const r = registry(SRC, conns);
  const conn = conns.p;
  const seen = [];
  r.hook((c) => { if (c === conn) seen.push([c === conn, 'p' in conns]); });   // 各域的清理可能要按连接表查东西
  const woken = watch(r, conn);
  const sig = r.signal(conn);
  r.remove(conn);
  assert.deepEqual(seen, [[true, true]], '通知先于出册');
  assert.equal(sig.aborted, true);
  assert.equal(woken(), 1);
  assert.equal('p' in conns, false, '出册了');
  // 关闭链在拆 DOM 之前已经通知过的：出册时不重复通知
  conns.q = { portId: 'q' };
  r.dispose(conns.q);
  r.hook(() => seen.push('又'));
  r.remove(conns.q);
  assert.deepEqual(seen, [[true, true]], '通知过的连接出册时不重复通知');
  assert.equal('q' in conns, false);
});

test('出册按连接对象本身：漏写 portId、或者 portId 与登记的键对不上，照样出册、不留幽灵项', () => {
  const noPid = { meta: {} };                       // 连接对象漏写了 portId
  const conns = { p: noPid, q: { portId: 'q' } };
  const r = registry(SRC, conns);
  r.remove(noPid);
  assert.deepEqual(Object.keys(conns), ['q'], '按对象身份找到键，没有往 undefined 键上删');
  const wrong = { portId: '别的' };                 // portId 与登记的键对不上
  conns.w = wrong;
  r.remove(wrong);
  assert.deepEqual(Object.keys(conns), ['q'], '照样按对象身份出册，没有碰别的连接');
  assert.ok(!('undefined' in conns) && !('别的' in conns), '没有留下多余的键');
  r.remove({ portId: 'q' });                        // 一个从没登记过的对象
  assert.deepEqual(Object.keys(conns), ['q'], '不在表里的对象出册：不删别人');
  assert.equal(conns.q.portId, 'q');
});

test('对照（变异）：出册只认 portId——漏写的那个连接出不了册，连接表留下幽灵项', () => {
  const LOOKUP = [
    '  const keys = Object.keys(connections);',
    '  for (let i = 0; i < keys.length; i++) {',
    '    if (connections[keys[i]] === conn) return keys[i];',
    '  }',
    '  return null;',
  ].join('\n');
  const bad = SRC.replace(LOOKUP, '  return conn.portId;');
  assert.notEqual(bad, SRC, '变异没有命中');
  const noPid = { meta: {} };
  const conns = { p: noPid };
  registry(bad, conns).remove(noPid);
  assert.deepEqual(Object.keys(conns), ['p'], '变异体：漏写 portId 的那个连接出不了册，留在表里成了幽灵项');
  const wrong = { portId: '别的' };
  conns.w = wrong;
  registry(bad, conns).remove(wrong);
  assert.deepEqual(Object.keys(conns), ['p', 'w'], '变异体：portId 写错的也出不了册');
});

test('对照（变异）：通知里不作废信号——挂在信号上的监听没人叫', () => {
  const bad = SRC.replace("if (ac) { try { ac.abort(); } catch (_) {} }", '');
  assert.notEqual(bad, SRC, '变异没有命中');
  const r = registry(bad);
  const conn = { portId: 'p' };
  const woken = watch(r, conn);
  r.dispose(conn);
  assert.equal(woken(), 0, '变异体不作废信号，监听永远等着');
});

test('对照（变异）：通知不设防——同一个连接被通知两次', () => {
  const bad = SRC.replace('  if (_notified.has(conn)) return;         // 只通知一次\n', '');
  assert.notEqual(bad, SRC, '变异没有命中');
  const r = registry(bad);
  let n = 0;
  r.hook(() => { n++; });
  const conn = { portId: 'p' };
  r.dispose(conn);
  r.dispose(conn);
  assert.equal(n, 2, '变异体每通知一次钩子就跑一遍');
});

test('对照（变异）：出册时不通知——钩子没跑、信号没作废，连接就这么没了', () => {
  const bad = SRC.replace('function removeConn(conn) {\n  runTabDisposed(conn);\n', 'function removeConn(conn) {\n');
  assert.notEqual(bad, SRC, '变异没有命中');
  const conns = { p: { portId: 'p' } };
  const r = registry(bad, conns);
  let hooks = 0;
  r.hook(() => { hooks++; });
  const woken = watch(r, conns.p);
  r.remove(conns.p);
  assert.equal('p' in conns, false, '变异体照样出册');
  assert.equal(hooks, 0, '变异体：钩子没跑');
  assert.equal(woken(), 0, '变异体：信号没作废');
});

test('对照（变异）：先作废、后跑钩子——钩子跑的时候信号已经死了', () => {
  // 把「跑钩子」那一行从作废之前挪到之后
  const HEAD = '  for (let i = 0; i < _disposedHooks.length; i++) _disposedHooks[i](conn);\n';
  const TAIL = '  if (ac) { try { ac.abort(); } catch (_) {} }\n}';
  const bad = SRC.replace(HEAD, '').replace(TAIL, TAIL.replace('\n}', '\n' + HEAD + '}'));
  assert.notEqual(bad, SRC, '变异没有命中');
  const run = (src) => {
    const r = registry(src);
    const conn = { portId: 'p' };
    r.signal(conn);                        // 面板建立时就取好信号（常见的用法）
    let aliveInHook = null;
    r.hook((c) => { aliveInHook = !r.signal(c).aborted; });
    r.dispose(conn);
    return { aliveInHook, abortedAfter: r.signal(conn).aborted };
  };
  assert.deepEqual(run(bad), { aliveInHook: false, abortedAfter: true },
    '变异体：钩子跑的时候信号已经作废——想在钩子里靠这把信号做的收尾来不及');
  assert.deepEqual(run(SRC), { aliveInHook: true, abortedAfter: true }, '原版：钩子跑完才作废');
});
