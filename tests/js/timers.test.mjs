// 随宿主消失的定时器（web/js/core/timers.js）。
//
// 直接按 ES 模块加载真的它来测（它不碰 document / window，只用定时器与 AbortSignal），
// 不剪源码、不改源码。为什么要有它：浏览器原生的 setTimeout / setInterval 在这个运行环境里
// 不认销毁信号（隔离的 Electron 里实测，三种写法作废后都照跑）——监听原生认，定时器不认。
// 每条用例起的定时器都在用例结束时兜底清掉，断言没走到也不会把进程挂住。
import test from 'node:test';
import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'core', 'timers.js'), 'utf8');
const { interval, timeout } = await web('core/timers.js');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const onAbort = (sig) => getEventListeners(sig, 'abort').length;

async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad);
}

test('interval：信号作废即停', async (t) => {
  const ac = new AbortController();
  let ticks = 0;
  const id = interval(() => { ticks++; }, 5, ac.signal);
  t.after(() => clearInterval(id));
  await sleep(40);
  assert.ok(ticks >= 2, '先证明它在跑（空转对照：下面要证明它真的会停）');
  ac.abort();
  const n = ticks;
  await sleep(50);
  assert.equal(ticks, n, '作废之后一次都没再走');
});

test('timeout：到点之前作废就不触发；到点跑完之后不在信号上留监听', async (t) => {
  const ac = new AbortController();
  let ran = 0;
  const id = timeout(() => { ran++; }, 40, ac.signal);
  t.after(() => clearTimeout(id));
  assert.equal(onAbort(ac.signal), 1, '等着作废');
  ac.abort();
  await sleep(90);
  assert.equal(ran, 0, '作废了就不触发');
  assert.equal(onAbort(ac.signal), 0, '作废之后监听摘掉');

  const ac2 = new AbortController();
  let ran2 = 0;
  const id2 = timeout(() => { ran2++; }, 10, ac2.signal);
  t.after(() => clearTimeout(id2));
  await sleep(50);
  assert.equal(ran2, 1, '没作废：照常触发一次');
  assert.equal(onAbort(ac2.signal), 0, '跑完了监听也摘掉');
});

test('信号已经作废的：一次都不排、也不调，不在信号上留监听', async () => {
  const ac = new AbortController();
  ac.abort();
  let ran = 0;
  interval(() => { ran++; }, 5, ac.signal);
  timeout(() => { ran++; }, 5, ac.signal);
  assert.equal(onAbort(ac.signal), 0);
  await sleep(40);
  assert.equal(ran, 0);
});

test('不给信号：照常；返回的号可以提前停', async (t) => {
  let ran = 0;
  const a = interval(() => { ran++; }, 5);
  t.after(() => clearInterval(a));
  const b = timeout(() => { ran++; }, 20);
  t.after(() => clearTimeout(b));
  await sleep(12);
  const n = ran;
  clearInterval(a);
  clearTimeout(b);
  await sleep(40);
  assert.ok(n >= 1, '没信号的时候照常在跑');
  assert.equal(ran, n, '调用方拿号自己停得住');
});

test('对照（变异）：interval 去掉「作废即停」——信号作废后还在走', async (t) => {
  const bad = await mutant("if (signal) signal.addEventListener('abort', () => clearInterval(id), { once: true });", '');
  const ac = new AbortController();
  let ticks = 0;
  const id = bad.interval(() => { ticks++; }, 5, ac.signal);
  t.after(() => clearInterval(id));
  await sleep(30);
  ac.abort();
  const n = ticks;
  await sleep(40);
  assert.ok(ticks > n, '变异体作废后还在走');
});

test('对照（变异）：timeout 去掉「作废即取消」——作废了照样触发', async (t) => {
  const bad = await mutant("if (signal) signal.addEventListener('abort', stop, { once: true });", '');
  const ac = new AbortController();
  let ran = 0;
  const id = bad.timeout(() => { ran++; }, 30, ac.signal);
  t.after(() => clearTimeout(id));
  ac.abort();
  await sleep(70);
  assert.equal(ran, 1, '变异体作废了照样触发');
});
