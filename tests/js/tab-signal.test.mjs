// 标签页的销毁信号（web/js/core/tabs.js 的 tabSignal / runTabDisposed）。
//
// 做法同 tab-registry.test.mjs：从真实的源码里切出那一段，放进 vm 上下文真的执行。
// 钉的是：各面板挂在标签连接上的监听随标签页一起消失——关标签页时先跑各域登记的清理钩子，
// 再作废信号；各面板不必自己记得清。定时器随信号停的那一半在 timers.test.mjs。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/core/tabs.js'), 'utf8');

/** 切出销毁这一段（钩子表 + 信号表 + 三个函数），在干净的上下文里求值。 */
function registry(src = SRC) {
  const a = src.indexOf('const _disposedHooks = [];');
  const k = src.indexOf('function runTabDisposed(');
  const b = src.indexOf('\n}\n', k);
  assert.ok(a >= 0 && k > a && b > k, 'core/tabs.js 里找不到标签页销毁这一段');
  const ctx = { AbortController };
  vm.createContext(ctx);
  vm.runInContext(src.slice(a, b + 3)
    + '\nthis.__t = { hook: addTabDisposed, signal: tabSignal, dispose: runTabDisposed };', ctx);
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

test('再通知一次不抛；没有信号的连接只跑钩子；别的标签页不受影响', () => {
  const r = registry();
  const conn = { portId: 'p' };
  let n = 0;
  r.hook(() => { n++; });
  r.dispose(conn);
  assert.equal(n, 1);
  r.dispose(conn);
  assert.equal(n, 2);
  const other = { portId: 'q' };
  const otherWoken = watch(r, other);
  r.dispose(conn);
  assert.equal(r.signal(other).aborted, false, '别的标签页的信号不受影响');
  assert.equal(otherWoken(), 0);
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
