// 周期性向后端要数据的公共轮询器（web/js/core/poll.js）。
//
// 直接按 ES 模块加载真的它来测（helpers/load-web.mjs）；定时器换成假的（helpers/fake-clock.mjs），
// 时间由测试推进。钉的是四项保护各自由公共件负责：可见才发、在途不叠、过期的那一拍不动界面、
// 停了就不再发。每条关键行为带变异对照（拆掉一处保护，对应的断言必须红）。
// 只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { clock, deferred, microtasks as tick0 } from './helpers/fake-clock.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/core/poll.js'), 'utf8');
const { poller } = await web('core/poll.js');

/** 改坏一处源码再加载；没命中就说明测试自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return (await loadSource(bad, 'core/poll.js')).poller;
}

test('第一拍立刻发；一拍回来之后过一个间隔才发下一拍', async (t) => {
  const c = clock(t);
  let calls = 0;
  const p = poller(() => { calls++; }, { ms: 1000 });
  assert.equal(calls, 1, '建出来就发第一拍');
  await c.advance(999);
  assert.equal(calls, 1, '不到间隔不发');
  await c.advance(1);
  assert.equal(calls, 2);
  await c.advance(3000);
  assert.equal(calls, 5, '每过一个间隔一拍');
  assert.equal(c.pending(), 1, '任意时刻只排着下一拍');
  p.stop();
  assert.equal(c.pending(), 0, '停了之后不留排着的拍');
});

test('建出来立刻销毁：那一拍请求不出去', (t) => {
  const c = clock(t);
  let calls = 0;
  poller(() => { calls++; }, { ms: 1000 }).stop();
  const gone = new AbortController();
  gone.abort();
  const q = poller(() => { calls++; }, { ms: 1000, signal: gone.signal });
  assert.equal(calls, 1, '第一拍是同步发出的；宿主已经没了的那一个不发');
  assert.equal(c.pending(), 0);
  q.stop();
});

test('在途不叠：上一拍没回来，推进多少个间隔都不发下一拍', async (t) => {
  const c = clock(t);
  const wait = deferred();
  let calls = 0;
  const p = poller(() => { calls++; return wait.promise; }, { ms: 1000, maxWait: 60000 });
  await c.advance(10000);
  assert.equal(calls, 1, '请求一直没回来：只有第一拍');
  assert.equal(c.pending(), 1, '在途中只挂着看门狗，不排下一拍');
  wait.ok();
  await c.advance(0);
  assert.equal(c.pending(), 1, '回来了才排下一拍');
  await c.advance(1000);
  assert.equal(calls, 2);
  p.stop();
});

test('看门狗：请求挂死，到一个上限就放开并照常排后面的拍；默认上限是间隔的四倍、不少于 8000 毫秒', async (t) => {
  const c = clock(t);
  const hang = deferred();
  let calls = 0;
  const slow = () => { calls++; return hang.promise; };
  const p = poller(slow, { ms: 1000, maxWait: 5000 });
  await c.advance(4999);
  assert.equal(calls, 1);
  await c.advance(1);
  assert.equal(c.pending(), 1, '等满上限：不再等它，下一拍已经排上');
  await c.advance(1000);
  assert.equal(calls, 2);
  p.stop();
  calls = 0;
  const short = poller(slow, { ms: 200 });                 // 间隔很短：上限抬到 8000
  await c.advance(7999);
  assert.equal(calls, 1);
  await c.advance(1 + 200);
  assert.equal(calls, 2, '间隔 200 毫秒：到 8000 才放开');
  short.stop();
  calls = 0;
  const long = poller(slow, { ms: 5000 });                 // 间隔很长：上限是四倍
  await c.advance(19999);
  assert.equal(calls, 1);
  await c.advance(1 + 5000);
  assert.equal(calls, 2, '间隔 5000 毫秒：到 20000 才放开');
  long.stop();
});

test('可见才发：不可见的那一拍跳过；visible 抛错也当看不见', async (t) => {
  const c = clock(t);
  let shown = false, calls = 0;
  const p = poller(() => { calls++; }, { ms: 1000, visible: () => shown });
  assert.equal(calls, 0, '一建出来就藏着：第一拍也不发');
  await c.advance(5000);
  assert.equal(calls, 0);
  shown = true;
  await c.advance(1000);
  assert.equal(calls, 1, '看得见了才发');
  p.stop();
  const broken = poller(() => { calls++; }, { ms: 1000, visible: () => { throw new Error('量不到'); } });
  await c.advance(3000);
  assert.equal(calls, 1, '判不了可见性就不发');
  broken.stop();
});

test('immediate: false——先等一个间隔再发第一拍（建面板时自己已经拉过一次的用它）', async (t) => {
  const c = clock(t);
  let calls = 0;
  const p = poller(() => { calls++; }, { ms: 1000, immediate: false });
  assert.equal(calls, 0);
  await c.advance(1000);
  assert.equal(calls, 1);
  p.stop();
});

test('stop：之后不再发；在途那一拍回来时 live() 为 false；排着的下一拍取消', async (t) => {
  const c = clock(t);
  const wait = deferred();
  let liveAfterStop = null;
  const p = poller((live) => wait.promise.then(() => { liveAfterStop = live(); }), { ms: 1000 });
  p.stop();
  assert.equal(c.pending(), 0, '在途那一拍的看门狗也撤了');
  wait.ok();
  await c.advance(5000);
  assert.equal(liveAfterStop, false, '停了之后在途那一拍回来：不作数');
  assert.equal(c.pending(), 0, '停了之后不再排任何拍');
  p.poke();
  await c.advance(5000);
  assert.equal(c.pending(), 0, '停了之后 poke 也不响');
});

test('销毁信号：作废即停', async (t) => {
  const c = clock(t);
  const ac = new AbortController();
  let calls = 0;
  const p = poller(() => { calls++; }, { ms: 1000, signal: ac.signal });
  assert.equal(calls, 1);
  ac.abort();
  assert.equal(c.pending(), 0, '信号作废：排着的拍取消');
  await c.advance(5000);
  assert.equal(calls, 1, '信号作废之后不再发');
  p.stop();
});

test('乱序：后面又发过一拍之后，旧一拍回来 live() 为 false', async (t) => {
  const c = clock(t);
  const first = deferred(), second = deferred();
  const waits = [first, second];
  const lives = [];
  const p = poller((live) => waits.shift().promise.then(() => lives.push(live())), { ms: 1000, maxWait: 3000 });
  await c.advance(4000);                    // 第一拍到上限被放开；间隔到了，第二拍发出
  assert.equal(waits.length, 0);
  second.ok();                              // 新的那一拍先回来
  await tick0();
  first.ok();                               // 旧的那一拍这才回来
  await tick0();
  assert.deepEqual(lives, [true, false], '新一拍有效，旧一拍过期');
  p.stop();
});

test('看门狗放开之后、下一拍还没发：挂死的那一拍这时候回来，live() 为 false', async (t) => {
  const c = clock(t);
  const hang = deferred();
  let late = null;
  const p = poller((live) => hang.promise.then(() => { late = live(); }), { ms: 5000, maxWait: 3000 });
  await c.advance(3000);                     // 到上限：放开，下一拍排在 5 秒之后
  assert.equal(c.pending(), 1, '下一拍排着，还没发');
  hang.ok();                                 // 挂死的那一拍偏偏这时候回来了
  await tick0();
  assert.equal(late, false, '已经放开的那一拍不作数：不动界面');
  p.stop();
});

test('间隔必须给、且是正数：不给就抛，不许悄悄变成忙轮询', (t) => {
  clock(t);
  let calls = 0;
  const fn = () => { calls++; };
  for (const opts of [undefined, {}, { ms: 0 }, { ms: -1 }, { ms: NaN }, { ms: '1000' }]) {
    assert.throws(() => poller(fn, opts), TypeError, 'opts=' + JSON.stringify(opts));
  }
  assert.equal(calls, 0, '抛在发第一拍之前');
  poller(fn, { ms: 1000 }).stop();
});

test('一拍抛错、请求失败，都不影响后面的拍', async (t) => {
  const c = clock(t);
  let calls = 0;
  const p = poller(() => {
    calls++;
    if (calls === 1) throw new Error('同步抛');
    if (calls === 2) return Promise.reject(new Error('请求失败'));
  }, { ms: 1000 });
  await c.advance(2000);
  assert.equal(calls, 3);
  p.stop();
});

test('poke：立刻补一拍；在途中不重复发', async (t) => {
  const c = clock(t);
  const wait = deferred();
  let calls = 0;
  const p = poller(() => { calls++; return calls === 1 ? wait.promise : undefined; }, { ms: 60000 });
  p.poke();
  assert.equal(calls, 1, '在途中 poke 不叠加');
  wait.ok();
  await tick0();
  assert.equal(c.pending(), 1, '回来后排的是正常间隔');
  p.poke();
  await tick0();
  assert.equal(calls, 2, '不在途时 poke 立刻发');
  p.stop();
});

// ---- 对照（变异）：拆掉一处保护，对应的断言必须红 ----

test('对照（变异）：在途不叠——退回 setInterval 的行为，请求没回来也一拍一拍往外发', async (t) => {
  const bad = await mutant('    Promise.resolve(r).then(done, done);',
                           '    Promise.resolve(r).then(done, done); schedule();');
  const c = clock(t);
  let calls = 0;
  const p = bad(() => { calls++; return deferred().promise; }, { ms: 1000 });
  await c.advance(5000);
  assert.equal(calls, 6, '变异体：请求一直没回来，仍然发了 6 拍');
  p.stop();
});

test('对照（变异）：第一拍排到微任务里——建出来立刻销毁，那一拍还是出去了', async (t) => {
  const bad = await mutant("    try { r = fn(() => ticket.live(my)); } catch (_) { done(); return; }\n    Promise.resolve(r).then(done, done);",
                           "    r = Promise.resolve().then(() => fn(() => ticket.live(my)));\n    Promise.resolve(r).then(done, done);");
  clock(t);
  let calls = 0;
  bad(() => { calls++; }, { ms: 1000 }).stop();
  assert.equal(calls, 0, '变异体：建出来的时候还没发');
  await tick0();
  assert.equal(calls, 1, '变异体：销毁之后那一拍才发出去——面板都没了还在请求');
});

test('对照（变异）：可见才发——藏着也发', async (t) => {
  const bad = await mutant('    if (hidden()) { schedule(); return; }', '');
  const c = clock(t);
  let calls = 0;
  const p = bad(() => { calls++; }, { ms: 1000, visible: () => false });
  await c.advance(5000);
  assert.equal(calls, 6, '变异体：面板藏着照样发了 6 拍');
  p.stop();
});

test('对照（变异）：看门狗——请求挂死，轮询就此卡住', async (t) => {
  const bad = await mutant(/    watchdog = setTimeout\(\(\) => \{[\s\S]*?\}, maxWait\);/, '    watchdog = 0;');
  const c = clock(t);
  let calls = 0;
  const p = bad(() => { calls++; return deferred().promise; }, { ms: 1000, maxWait: 3000 });
  await c.advance(60000);
  assert.equal(calls, 1, '变异体：一分钟过去只发了第一拍');
  p.stop();
});

test('对照（变异）：过期判定不看期号——旧一拍回来仍算作数，会拿旧结果盖掉新的', async (t) => {
  const bad = await mutant('fn(() => ticket.live(my))', 'fn(() => !stopped)');
  const c = clock(t);
  const first = deferred(), second = deferred();
  const waits = [first, second];
  const lives = [];
  const p = bad((live) => waits.shift().promise.then(() => lives.push(live())), { ms: 1000, maxWait: 3000 });
  await c.advance(4000);
  second.ok();
  await tick0();
  first.ok();
  await tick0();
  assert.deepEqual(lives, [true, true], '变异体：旧一拍回来 live() 仍是 true');
  p.stop();
});

test('对照（变异）：过期判定不看停没停——面板销毁了，在途那一拍回来还能动界面', async (t) => {
  const bad = await mutant('fn(() => ticket.live(my))', 'fn(() => my === my)');
  clock(t);
  const wait = deferred();
  let late = null;
  const p = bad((live) => wait.promise.then(() => { late = live(); }), { ms: 1000 });
  p.stop();
  wait.ok();
  await tick0();
  assert.equal(late, true, '变异体：停了之后在途那一拍仍算作数');
});

test('对照（变异）：第一拍不立刻发', async (t) => {
  const bad = await mutant("if (o.immediate === false) schedule(); else tick();", 'schedule();');
  clock(t);
  let calls = 0;
  const p = bad(() => { calls++; }, { ms: 1000 });
  assert.equal(calls, 0, '变异体：建出来不先拉一次');
  p.stop();
});

test('对照（变异）：不盯销毁信号——宿主销毁了轮询还在发', async (t) => {
  const bad = await mutant("o.signal.addEventListener('abort', stop, { once: true });", '');
  const c = clock(t);
  const ac = new AbortController();
  let calls = 0;
  const p = bad(() => { calls++; }, { ms: 1000, signal: ac.signal });
  ac.abort();
  await c.advance(3000);
  assert.equal(calls, 4, '变异体：信号作废之后又发了 3 拍');
  p.stop();
});

test('对照（变异）：poke 不看在途', async (t) => {
  const bad = await mutant('    if (stopped || running) return;', '    if (stopped) return;');
  clock(t);
  let calls = 0;
  const p = bad(() => { calls++; return calls === 1 ? deferred().promise : undefined; }, { ms: 60000 });
  p.poke();
  assert.equal(calls, 2, '变异体：在途中 poke 又发了一拍');
  p.stop();
});

test('对照（变异）：看门狗只放开、不作废——挂死的那一拍在下一拍发出前回来，还当作数', async (t) => {
  const bad = await mutant('      ticket.revoke();\n', '');
  const c = clock(t);
  const hang = deferred();
  let late = null;
  const p = bad((live) => hang.promise.then(() => { late = live(); }), { ms: 5000, maxWait: 3000 });
  await c.advance(3000);
  hang.ok();
  await tick0();
  assert.equal(late, true, '变异体：下一拍还没发，旧的那一拍还作数');
  p.stop();
});

test('对照（变异）：不查间隔——间隔为 0 的轮询悄悄成了忙轮询', async (t) => {
  const bad = await mutant("  if (!(typeof ms === 'number' && ms > 0)) {\n" +
                           "    throw new TypeError('poller：opts.ms（间隔，毫秒）必须给、且是正数');\n  }\n", '');
  const c = clock(t);
  let calls = 0;
  const p = bad(() => { calls++; }, { ms: 0 });
  // 间隔按 0 算：一拍接一拍排不完，假时钟到上限就抛（不是悄悄停下——那的话这条对照永远绿）
  await assert.rejects(c.advance(10), /忙轮询/, '变异体：一拍接一拍排不完');
  assert.ok(calls > 100, '变异体：忙轮询（抛之前已经发了 ' + calls + ' 拍）');
  p.stop();
});

test('假时钟：被测代码自己排自己——推进时抛错，不悄悄停下', async (t) => {
  const c = clock(t);
  let fired = 0;
  const loop = () => { fired++; setTimeout(loop, 0); };
  setTimeout(loop, 0);
  // 悄悄停下的话，后面那一串定时器没跑，用例却照常通过
  await assert.rejects(c.advance(5), /忙轮询/, '到上限还没排完必须抛');
  assert.ok(fired > 900, '抛之前确实触发了这么多（' + fired + '）');
});

test('假时钟：排得完的就不抛——自己排自己但有限次', async (t) => {
  const c = clock(t);
  let fired = 0;
  const step = () => { fired++; if (fired < 900) setTimeout(step, 0); };
  setTimeout(step, 0);
  await c.advance(5);
  assert.equal(fired, 900);
  assert.equal(c.pending(), 0, '都跑完了');
});
