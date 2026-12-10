// 等渲染帧的公共件（web/js/core/raf.js）。
//
// 直接按 ES 模块加载真的它来测（它不碰 document / window，只用两个全局的帧函数与
// AbortSignal），不剪源码、不改源码。为什么要有它：浏览器的一帧回调不认销毁信号，排下去
// 的那一帧宿主没了也照跑。帧函数换成假的：排了什么、撤销了什么都看得见，帧什么时候到由
// 测试决定。每条关键行为带变异对照（改坏源码的那一份用 data: 地址加载，断言必须跟着变）。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { getEventListeners } from 'node:events';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web', 'js', 'core', 'raf.js'), 'utf8');
const GOOD = await web('core/raf.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad);
}

/** 装上假的帧函数：队列里是排着还没到的帧。 */
function frames(t) {
  const hadRaf = 'requestAnimationFrame' in globalThis, hadCaf = 'cancelAnimationFrame' in globalThis;
  const prevRaf = globalThis.requestAnimationFrame, prevCaf = globalThis.cancelAnimationFrame;
  const q = new Map();
  let seq = 0;
  globalThis.requestAnimationFrame = (fn) => { q.set(++seq, fn); return seq; };
  globalThis.cancelAnimationFrame = (id) => { q.delete(id); };
  t.after(() => {
    if (hadRaf) globalThis.requestAnimationFrame = prevRaf; else delete globalThis.requestAnimationFrame;
    if (hadCaf) globalThis.cancelAnimationFrame = prevCaf; else delete globalThis.cancelAnimationFrame;
  });
  return {
    get size() { return q.size; },
    /** 一帧到了：这一帧排着的挨个跑。跑的过程中新排的留到下一帧；已经出队的撤销不掉
     *  （真浏览器也是：帧开始时定下这一帧跑哪些）。 */
    flush() { const cur = [...q.values()]; q.clear(); cur.forEach((fn) => fn()); },
  };
}

const onAbort = (sig) => getEventListeners(sig, 'abort').length;

// ---- raf：下一帧跑一次 ----

test('raf：排到下一帧、只跑一次', (t) => {
  const f = frames(t);
  let ran = 0;
  GOOD.raf(() => { ran++; });
  assert.equal(f.size, 1, '排上了一帧');
  f.flush();
  assert.equal(ran, 1);
  assert.equal(f.size, 0, '跑完不再排');
  f.flush();
  assert.equal(ran, 1, '只跑一次');
});

test('raf：帧没到时宿主销毁——排着的那一帧撤销，之后不再跑', (t) => {
  const f = frames(t);
  const ac = new AbortController();
  let ran = 0;
  GOOD.raf(() => { ran++; }, ac.signal);
  ac.abort();
  assert.equal(f.size, 0, '排着的那一帧被撤销，不挂在队列里');
  f.flush(); f.flush();
  assert.equal(ran, 0);
});

test('raf：信号已经作废的——一次都不排、不调，也不在信号上留监听', (t) => {
  const f = frames(t);
  const ac = new AbortController();
  ac.abort();
  let ran = 0;
  GOOD.raf(() => { ran++; }, ac.signal);
  assert.equal(f.size, 0);
  assert.equal(onAbort(ac.signal), 0);
  f.flush();
  assert.equal(ran, 0);
});

test('raf：frames 给 2——隔一帧才跑；两帧之间销毁就不跑', (t) => {
  const f = frames(t);
  let ran = 0;
  GOOD.raf(() => { ran++; }, null, 2);
  f.flush();
  assert.equal(ran, 0, '第一帧不跑');
  f.flush();
  assert.equal(ran, 1, '第二帧跑');

  const ac = new AbortController();
  let ran2 = 0;
  GOOD.raf(() => { ran2++; }, ac.signal, 2);
  f.flush();
  assert.equal(ran2, 0, '先证明它还隔着一帧没跑');
  ac.abort();
  assert.equal(f.size, 0, '隔的那一帧被撤销');
  f.flush(); f.flush();
  assert.equal(ran2, 0);
});

test('raf：同一帧里排在前面的回调销毁了宿主——撤销已经晚了，这一下也不跑', (t) => {
  const f = frames(t);
  const ac = new AbortController();
  GOOD.raf(() => ac.abort());
  let ran = 0;
  GOOD.raf(() => { ran++; }, ac.signal);
  f.flush();
  assert.equal(ran, 0, '宿主在这一帧里没了：后面的那一帧不跑');
});

test('raf：跑完之后不在信号上留监听', (t) => {
  const f = frames(t);
  const ac = new AbortController();
  GOOD.raf(() => {}, ac.signal);
  assert.equal(onAbort(ac.signal), 1, '等着作废');
  f.flush();
  assert.equal(onAbort(ac.signal), 0, '跑完了监听摘掉');
});

test('raf：帧里抛的错照常冒出去（同原生）', (t) => {
  const f = frames(t);
  GOOD.raf(() => { throw new Error('帧里出的错'); });
  assert.throws(() => f.flush(), /帧里出的错/);
});

test('对照（变异）：raf 去掉「作废即撤销」——宿主销毁后那一帧还挂在队列里', async (t) => {
  const bad = await mutant("signal.addEventListener('abort', stop, { once: true });", '');
  const f = frames(t);
  const ac = new AbortController();
  bad.raf(() => {}, ac.signal);
  ac.abort();
  assert.equal(f.size, 1, '变异体销毁后那一帧没有撤销');
});

test('对照（变异）：raf 去掉「已经作废的不排」——销毁过的宿主上照样排', async (t) => {
  const bad = await mutant('if (signal.aborted) return;', '');
  const f = frames(t);
  const ac = new AbortController();
  ac.abort();
  bad.raf(() => {}, ac.signal);
  assert.equal(f.size, 1, '变异体在已销毁的宿主上照样排了一帧');
});

test('对照（变异）：raf 去掉帧里的「宿主还在吗」——同一帧里销毁了也照跑', async (t) => {
  const bad = await mutant('if (signal && signal.aborted) return;', '');
  const f = frames(t);
  const ac = new AbortController();
  bad.raf(() => ac.abort());
  let ran = 0;
  bad.raf(() => { ran++; }, ac.signal);
  f.flush();
  assert.equal(ran, 1, '变异体在宿主没了之后照样跑');
});

test('对照（变异）：raf 不认隔帧——frames 给 2 也当帧就跑', async (t) => {
  const bad = await mutant('let left = frames > 1 ? frames : 1;', 'let left = 1;');
  const f = frames(t);
  let ran = 0;
  bad.raf(() => { ran++; }, null, 2);
  f.flush();
  assert.equal(ran, 1, '变异体没隔帧');
});

test('对照（变异）：raf 跑完不摘监听——信号上留着一个没用的', async (t) => {
  const bad = await mutant("if (signal) signal.removeEventListener('abort', stop);", '');
  const f = frames(t);
  const ac = new AbortController();
  bad.raf(() => {}, ac.signal);
  f.flush();
  assert.equal(onAbort(ac.signal), 1, '变异体跑完还留着监听');
});

// ---- rafSlot：这一帧里排多少次只跑一次 ----

test('rafSlot：同一帧里排三次只跑一次，拿到的是最后一次带的参数', (t) => {
  const f = frames(t);
  const got = [];
  const slot = GOOD.rafSlot((...a) => { got.push(a); });
  slot.ask(1); slot.ask(2, 'x'); slot.ask(3);
  assert.equal(f.size, 1, '只排了一帧');
  f.flush();
  assert.deepEqual(got, [[3]]);
});

test('rafSlot：跑完之后再排照常；帧没到时取消就撤销', (t) => {
  const f = frames(t);
  let n = 0;
  const slot = GOOD.rafSlot(() => { n++; });
  slot.ask();
  f.flush();
  assert.equal(n, 1);
  slot.ask();
  assert.equal(f.size, 1);
  slot.cancel();
  assert.equal(f.size, 0, '排着的那一帧撤销了');
  f.flush();
  assert.equal(n, 1, '取消了就不跑');
  slot.ask();
  f.flush();
  assert.equal(n, 2, '取消过之后还能再排');
});

test('rafSlot：同一帧里排在前面的回调取消了它——撤销已经晚了，这一帧不跑、不抛错', (t) => {
  const f = frames(t);
  let n = 0;
  const slot = GOOD.rafSlot(() => { n++; });
  GOOD.raf(() => slot.cancel());
  slot.ask();
  f.flush();
  assert.equal(n, 0, '这一帧里取消的：不跑');
  slot.ask();
  f.flush();
  assert.equal(n, 1, '取消过之后还能再排');
});

test('rafSlot：帧没到时宿主销毁——排着的撤销，之后再排也不排、不跑', (t) => {
  const f = frames(t);
  const ac = new AbortController();
  let n = 0;
  const slot = GOOD.rafSlot(() => { n++; }, ac.signal);
  slot.ask();
  ac.abort();
  assert.equal(f.size, 0, '排着的那一帧撤销了');
  f.flush();
  assert.equal(n, 0);
  slot.ask(); slot.ask();
  assert.equal(f.size, 0, '宿主没了：再排也不排');
  f.flush();
  assert.equal(n, 0);
});

test('rafSlot：信号已经作废的——排不进去，也不在信号上留监听', (t) => {
  const f = frames(t);
  const ac = new AbortController();
  ac.abort();
  let n = 0;
  const slot = GOOD.rafSlot(() => { n++; }, ac.signal);
  slot.ask();
  assert.equal(f.size, 0);
  assert.equal(onAbort(ac.signal), 0);
  f.flush();
  assert.equal(n, 0);
});

test('rafSlot：fn 里再排——下一帧再跑一次，本帧不重入', (t) => {
  const f = frames(t);
  let n = 0;
  const slot = GOOD.rafSlot(() => { n++; if (n < 3) slot.ask(); });
  slot.ask();
  assert.deepEqual([f.size, n], [1, 0]);
  f.flush();
  assert.deepEqual([f.size, n], [1, 1]);
  f.flush();
  assert.deepEqual([f.size, n], [1, 2]);
  f.flush();
  assert.deepEqual([f.size, n], [0, 3], '不再排了');
  f.flush();
  assert.equal(n, 3);
});

test('rafSlot：同一帧里排在前面的回调销毁了宿主——撤销已经晚了，这一下也不跑', (t) => {
  const f = frames(t);
  const ac = new AbortController();
  GOOD.raf(() => ac.abort());
  let n = 0;
  GOOD.rafSlot(() => { n++; }, ac.signal).ask();
  f.flush();
  assert.equal(n, 0, '宿主在这一帧里没了：这一下不跑');
});

test('对照（变异）：rafSlot 去掉「排着就不重排」——同一帧里排三次挂了三帧', async (t) => {
  const bad = await mutant('if (!id) id = requestAnimationFrame(run);', 'id = requestAnimationFrame(run);');
  const f = frames(t);
  const slot = bad.rafSlot(() => {});
  slot.ask(); slot.ask(); slot.ask();
  assert.equal(f.size, 3, '变异体没合帧');
});

test('对照（变异）：rafSlot 跑完不清「排着」——之后再也排不进去', async (t) => {
  const bad = await mutant('const run = () => {\n    id = 0;\n', 'const run = () => {\n');
  const f = frames(t);
  let n = 0;
  const slot = bad.rafSlot(() => { n++; });
  slot.ask();
  f.flush();
  slot.ask();
  f.flush();
  assert.equal(n, 1, '变异体第二次没跑');
});

test('对照（变异）：rafSlot 去掉「作废即撤销」——宿主销毁之后还能排', async (t) => {
  const bad = await mutant("if (!dead) signal.addEventListener('abort', () => { dead = true; cancel(); }, { once: true });", '');
  const f = frames(t);
  const ac = new AbortController();
  let n = 0;
  const slot = bad.rafSlot(() => { n++; }, ac.signal);
  slot.ask();
  ac.abort();
  f.flush();
  slot.ask();
  f.flush();
  assert.equal(n, 2, '变异体销毁后照样排、照样跑');
});

test('对照（变异）：rafSlot 不认「已经作废」——销毁过的宿主上照样排、照样跑', async (t) => {
  const bad = await mutant('dead = signal.aborted;', 'dead = false;');
  const f = frames(t);
  const ac = new AbortController();
  ac.abort();
  let n = 0;
  const slot = bad.rafSlot(() => { n++; }, ac.signal);
  slot.ask();
  f.flush();
  assert.equal(n, 1, '变异体在已销毁的宿主上照样跑');
});

test('对照（变异）：rafSlot 销毁时不作废排着的那一次——同一帧里销毁了也照跑', async (t) => {
  const bad = await mutant("signal.addEventListener('abort', () => { dead = true; cancel(); }, { once: true });",
                           "signal.addEventListener('abort', () => { dead = true; }, { once: true });");
  const f = frames(t);
  const ac = new AbortController();
  GOOD.raf(() => ac.abort());
  let n = 0;
  bad.rafSlot(() => { n++; }, ac.signal).ask();
  f.flush();
  assert.equal(n, 1, '变异体在宿主没了之后照样跑');
});

test('对照（变异）：rafSlot 的取消不撤销队列里的那一帧——取消了还挂在队列里', async (t) => {
  const bad = await mutant('if (id) cancelAnimationFrame(id);', '');
  const f = frames(t);
  const slot = bad.rafSlot(() => {});
  slot.ask();
  slot.cancel();
  assert.equal(f.size, 1, '变异体取消了那一帧还在队列里');
});

test('对照（变异）：rafSlot 取消时不清参数——同一帧里取消了也照跑', async (t) => {
  const bad = await mutant('    args = null;                         // 排着的那一次作废：帧已经出队撤销不掉，跑到时看这里\n', '');
  const f = frames(t);
  let n = 0;
  const slot = bad.rafSlot(() => { n++; });
  GOOD.raf(() => slot.cancel());
  slot.ask();
  f.flush();
  assert.equal(n, 1, '变异体取消了还跑');
});
