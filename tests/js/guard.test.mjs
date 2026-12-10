// 代次凭据（web/js/core/guard.js）：异步回来时认「这一趟是不是已经过期」。
//
// 直接按 ES 模块加载真的它来测（helpers/load-web.mjs）。钉的是：新的一趟开始，旧的过期；
// 只作废、不取号（作废不发号、不是永久作废，取号才解除）；按代取凭据（同一代的多个回调都有效，
// 作废即换代）；永久作废之后全不作数；宿主的销毁信号作废即永久作废；各面板各用各的互不影响。
// 每条带变异对照（拆掉一处，对应断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/core/guard.js'), 'utf8');
const { guard } = await web('core/guard.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return (await loadSource(bad)).guard;
}

test('还没取过凭据：什么都不作数；取一张，它作数', () => {
  const g = guard();
  assert.equal(g.live(0), false);
  assert.equal(g.live(1), false, '凭据只能来自 claim()');
  assert.equal(g.live(undefined), false);
  const first = g.claim();
  assert.equal(first, 1);
  assert.equal(g.live(first), true);
});

test('新的一趟开始，之前开始的那些过期', () => {
  const g = guard();
  const a = g.claim();
  const b = g.claim();
  assert.equal(b, 2);
  assert.equal(g.live(b), true);
  assert.equal(g.live(a), false, '旧的那一趟不再作数');
  assert.equal(g.live(1), false);
});

test('两趟异步乱序回来：先发后到的那一趟过期，后发先到的作数', () => {
  const g = guard();
  const slow = g.claim();              // 先发、慢
  const fast = g.claim();              // 后发、快
  assert.equal(g.live(fast), true, '后发的先回：作数');
  assert.equal(g.live(slow), false, '先发的后回：过期，不许拿旧结果盖掉新的');
});

test('永久作废：现有的全部失效，之后取的也不作数', () => {
  const g = guard();
  const a = g.claim();
  g.kill();
  assert.equal(g.live(a), false);
  const b = g.claim();
  assert.equal(b, 2);
  assert.equal(g.live(b), false, '作废之后取的也不作数');
});

test('宿主的销毁信号：作废即永久作废；建出来时已经作废的，从头就是死的', () => {
  const ac = new AbortController();
  const g = guard(ac.signal);
  const a = g.claim();
  assert.equal(g.live(a), true);
  ac.abort();
  assert.equal(g.live(a), false, '宿主销毁了：在途的那一趟不作数');
  assert.equal(g.live(g.claim()), false, '之后也不许再发起有效的');

  const gone = new AbortController();
  gone.abort();
  const g2 = guard(gone.signal);
  assert.equal(g2.live(g2.claim()), false);
});

test('各用各的：一个面板作废，不影响另一个；不给信号的不受销毁影响', () => {
  const ac = new AbortController();
  const a = guard(ac.signal);
  const b = guard();
  const c = guard(ac.signal);
  const ta = a.claim();
  const tb = b.claim();
  const tc = c.claim();
  ac.abort();
  assert.equal(a.live(ta), false);
  assert.equal(b.live(tb), true);
  assert.equal(c.live(tc), false, '挂在同一个信号上的都作废');
});

test('作废的监听只挂一次：宿主销毁之后信号上不留监听', () => {
  const ac = new AbortController();
  const listeners = [];
  ac.signal.addEventListener = (type, fn, opts) => { listeners.push([type, fn, opts]); };
  guard(ac.signal);
  guard(ac.signal);
  assert.equal(listeners.length, 2);
  assert.ok(listeners.every(([, , o]) => o && o.once === true), '只听一次');
});

test('只作废、不取号：在途的全部过期；之后取的照常作数', () => {
  const g = guard();
  const a = g.claim();
  const b = g.claim();
  g.revoke();
  assert.equal(g.live(a), false, '作废：在途的那一趟回来不许再动界面');
  assert.equal(g.live(b), false);
  const c = g.claim();
  assert.equal(g.live(c), true, '作废不是永久作废：之后取的照常');
});

test('没取过凭据时作废：什么都不变，之后取的照常作数', () => {
  const g = guard();
  g.revoke();
  assert.equal(g.live(1), false, '作废不产生凭据');
  assert.equal(g.live(g.claim()), true);
});

test('已经永久作废的，再作废也还是全不作数', () => {
  const g = guard();
  g.kill();
  g.revoke();
  assert.equal(g.live(g.claim()), false, '作废不能把永久作废的救活');
  const ac = new AbortController();
  const h = guard(ac.signal);
  const mine = h.claim();
  ac.abort();
  h.revoke();
  assert.equal(h.live(mine), false);
  assert.equal(h.live(h.claim()), false, '宿主已经没了：之后取的也不作数');
});

// ---- 按代取凭据：同一个分区界面的代际，属于某一代的回调各自取一张，同一代里都有效 ----

test('按代取凭据：同一代里取到的都作数，互相不让对方过期；第一代就作数', () => {
  const g = guard();
  const a = g.stamp();
  const b = g.stamp();
  assert.equal(a, b, '同一代取到同一张');
  assert.equal(g.live(a), true, '第一代就作数，不用先取号');
  assert.equal(g.live(b), true, '后取的不让先取的过期');
});

test('按代取凭据：作废即换代——旧代的全不作数，之后取到的是新的一代', () => {
  const g = guard();
  const a1 = g.stamp(), a2 = g.stamp();
  g.revoke();
  assert.equal(g.live(a1), false, '作废：旧代的回调回来不许再动界面');
  assert.equal(g.live(a2), false);
  const b1 = g.stamp();
  assert.notEqual(b1, a1, '新的一代');
  assert.equal(g.live(b1), true);
  assert.equal(g.live(a1), false, '旧代的还是不作数');
  assert.equal(g.stamp(), b1, '新一代里再取还是同一张');
});

test('按代取凭据时作废同样不发号：作废之后、下一次取之前，没有任何有效凭据', () => {
  const g = guard();
  const a = g.stamp();
  g.revoke();
  assert.equal(g.live(a + 1), false, '作废不凭空多出一张有效凭据');
  const b = g.stamp();
  assert.equal(b, a + 1);
  assert.equal(g.live(b), true);
});

test('两种取法共用一个凭据空间：取号是「新的一趟」，之前的都过期；之后按代取接到当前这一代上', () => {
  const g = guard();
  const a = g.stamp();
  const c = g.claim();
  assert.equal(c, 2);
  assert.equal(g.live(a), false, '取号：之前按代取的那张过期');
  const s = g.stamp();
  assert.equal(s, c, '按代取不另起一代');
  assert.equal(g.live(s), true);
  assert.equal(g.live(c), true, '同一代：取号那一趟也还作数');
});

test('按代取凭据遇到永久作废：取到的也不作数；宿主销毁同理', () => {
  const g = guard();
  const a = g.stamp();
  g.kill();
  assert.equal(g.live(a), false);
  assert.equal(g.live(g.stamp()), false, '永久作废之后取的也不作数');
  const ac = new AbortController();
  const h = guard(ac.signal);
  const b = h.stamp();
  assert.equal(h.live(b), true);
  ac.abort();
  assert.equal(h.live(b), false, '宿主销毁了：这一代的回调不作数');
  assert.equal(h.live(h.stamp()), false);
});

// ---- 对照（变异）：拆掉一处，对应断言必须红 ----

const LIVE = '    live(ticket) { return !dead && !revoked && cur > 0 && ticket === cur; },';
const CLAIM = '    claim() { cur++; revoked = false; return cur; },';
const REVOKE = '    revoke() { revoked = true; },';
const STAMP = '    stamp() { if (revoked || cur === 0) { cur++; revoked = false; } return cur; },';

test('对照（变异）：按代取每次都换号——同一代的回调只剩最后一个作数', async () => {
  const bad = await mutant(STAMP, '    stamp() { cur++; revoked = false; return cur; },');
  const g = bad();
  const a = g.stamp();
  const b = g.stamp();
  assert.equal(g.live(a), false, '变异体：先取的那张不作数');
  assert.equal(g.live(b), true);
});

test('对照（变异）：按代取不看作废——作废之后再也取不到有效凭据', async () => {
  const bad = await mutant(STAMP, '    stamp() { if (cur === 0) { cur++; revoked = false; } return cur; },');
  const g = bad();
  g.stamp();
  g.revoke();
  assert.equal(g.live(g.stamp()), false, '变异体：新一代的回调永远等不到结果');
});

test('对照（变异）：第一代不开号——第一次按代取到的不作数', async () => {
  const bad = await mutant(STAMP, '    stamp() { if (revoked) { cur++; revoked = false; } return cur; },');
  const g = bad();
  assert.equal(g.live(g.stamp()), false, '变异体：没作废过的时候取到的凭据不作数');
});

test('对照（变异）：按代取只解除作废、不换代——旧代的回调又活了', async () => {
  const bad = await mutant(STAMP, '    stamp() { if (cur === 0) cur++; revoked = false; return cur; },');
  const g = bad();
  const a = g.stamp();
  g.revoke();
  assert.equal(g.live(a), false);
  g.stamp();
  assert.equal(g.live(a), true, '变异体：别的回调一取，旧代的这张又作数了');
});

test('对照（变异）：作废不置标记——按代取的凭据作废之后仍然作数', async () => {
  const bad = await mutant(REVOKE, '    revoke() {},');
  const g = bad();
  const a = g.stamp();
  g.revoke();
  assert.equal(g.live(a), true, '变异体：分区重建之后，旧一代的回调回来还能动界面');
});

test('对照（变异）：取凭据不换号——取到的永远不等于当前号，什么都不作数', async () => {
  const bad = await mutant(CLAIM, '    claim() { return cur + 1; revoked = false; },');
  const g = bad();
  const a = g.claim();
  assert.equal(a, 1);
  assert.equal(g.live(a), false, '变异体：取到的凭据不作数——界面永远等不到结果');
  g.claim();
  assert.equal(g.live(a), false);
});

test('对照（变异）：过期判定不严格——旧凭据也算作数', async () => {
  const bad = await mutant(LIVE, '    live(ticket) { return !dead && !revoked && ticket <= cur; },');
  const g = bad();
  const a = g.claim();
  g.claim();
  assert.equal(g.live(a), true, '变异体：旧的那一趟作数');
  assert.equal(g.live(0), true, '变异体：没取过凭据的 0 也作数');
});

test('对照（变异）：过期判定不看作废——永久作废之后在途的那一趟仍然作数', async () => {
  const bad = await mutant(LIVE, '    live(ticket) { return !revoked && cur > 0 && ticket === cur; },');
  const g = bad();
  const a = g.claim();
  g.kill();
  assert.equal(g.live(a), true, '变异体：面板没了，在途的那一趟回来还能动界面');
});

test('对照（变异）：不盯销毁信号——宿主销毁了，凭据照旧有效', async () => {
  const bad = await mutant("    else signal.addEventListener('abort', () => { dead = true; }, { once: true });\n",
                           '');
  const ac = new AbortController();
  const g = bad(ac.signal);
  const a = g.claim();
  ac.abort();
  assert.equal(g.live(a), true, '变异体：信号作废之后仍作数');
});

test('对照（变异）：没取过凭据时 0 也当凭据', async () => {
  const bad = await mutant(LIVE, '    live(ticket) { return !dead && !revoked && ticket === cur; },');
  const g = bad();
  assert.equal(g.live(0), true, '变异体：没发起过，却有一张「有效凭据」');
});

test('对照（变异）：建出来时信号已经作废也不管——宿主已经没了还能发起有效的', async () => {
  const bad = await mutant('    if (signal.aborted) dead = true;\n    else ', '');
  const gone = new AbortController();
  gone.abort();
  const g = bad(gone.signal);
  assert.equal(g.live(g.claim()), true, '变异体：宿主已经没了，取到的凭据还作数');
});

test('对照（变异）：只作废是空的——在途的那一趟回来还能动界面', async () => {
  const bad = await mutant(REVOKE, '    revoke() {},');
  const g = bad();
  const mine = g.claim();
  g.revoke();
  assert.equal(g.live(mine), true, '变异体：复位之后，在途的那一趟仍作数');
});

test('对照（变异）：只作废做成了永久作废——复位之后再搜索，界面永远等不到结果', async () => {
  const bad = await mutant(REVOKE, '    revoke() { dead = true; },');
  const g = bad();
  g.claim();
  g.revoke();
  assert.equal(g.live(g.claim()), false, '变异体：复位之后取的凭据不作数');
});

test('对照（变异）：取号不解除作废——作废过一次的面板再也等不到结果', async () => {
  const bad = await mutant(CLAIM, '    claim() { cur++; return cur; },');
  const g = bad();
  g.claim();
  g.revoke();
  assert.equal(g.live(g.claim()), false, '变异体：复位之后新发起的那一趟不作数');
});
