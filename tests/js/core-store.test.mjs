// 状态仓库（web/js/core/store.js）：快照、变更判定、订阅的规则本体。
//
// 直接按 ES 模块加载真的它来测（helpers/load-web.mjs）。钉的是：改状态只有 set 一个口且是浅合并、
// 哪个键的值没变就不算改（不换快照、不通知）、换了就换一份新的而旧快照原样留着、订阅者抛错不拖垮
// 同批其余的、这一趟通知到谁不随订阅者在回调里的增减而变、认销毁信号。
// 每条带变异对照（拆掉一条，对应断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/core/store.js'), 'utf8');
const { createStore } = await web('core/store.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return (await loadSource(bad, 'core/store.js')).createStore;
}

/** 建一个仓库，挂一个记下每次收到的快照的订阅者。 */
function rigged(init, make = createStore) {
  const store = make(init);
  const got = [];
  const off = store.subscribe((s) => got.push(s));
  return { store, got, off };
}

test('起步：快照就是建仓库时给的那一份；没人看的时候 set 照样换', async () => {
  const init = { a: 1 };
  const store = createStore(init);
  assert.equal(store.get(), init);
  const next = store.set({ a: 2 });
  assert.equal(store.get(), next);
  assert.equal(next.a, 2);
});

test('set 是浅合并：没提到的键原样留着，旧快照不被改', async () => {
  const init = { a: 1, deep: { x: 1 } };
  const { store } = rigged(init);
  const next = store.set({ a: 2, b: 'b' });
  assert.deepEqual(next, { a: 2, b: 'b', deep: { x: 1 } });
  assert.equal(next.deep, init.deep, '浅合并：嵌套的对象是同一个引用');
  assert.deepEqual(init, { a: 1, deep: { x: 1 } }, '旧快照原样留着');
  // 对照：合并时把原来的键丢了
  const bad = await mutant('next = Object.assign({}, state);', 'next = {};');
  const b = bad({ a: 1, keep: 'k' }).set({ a: 2 });
  assert.equal(b.keep, undefined, '丢了原来的键时这里该是 undefined');
  // 对照：新值没写进去
  const bad2 = await mutant('next[k] = delta[k];', '');
  assert.equal(bad2({ a: 1 }).set({ a: 2 }).a, 1);
});

test('哪个键的值没变就不算改：快照还是原来那一份，不通知', async () => {
  const obj = { k: 1 };
  const { store, got } = rigged({ n: 1, obj, u: undefined });
  const before = store.get();
  assert.equal(store.set({ n: 1 }), before, '同一个值：还是原来那一份');
  assert.equal(store.set({ n: 1, obj }), before, '同一个引用也算没变');
  assert.equal(store.set({ u: undefined }), before, 'undefined → undefined 没变');
  assert.equal(store.set({}), before, '空补丁');
  assert.equal(got.length, 0, '没变不通知');
  // 变了的那个键写进去，没变的那个不凑数
  const after = store.set({ n: 1, obj: {} });
  assert.notEqual(after, before);
  assert.equal(after.n, 1);
  assert.equal(got.length, 1);
  // 对照：不比了，一律当变了
  const bad = await mutant('if (Object.is(delta[k], state[k])) continue;', '');
  const b = rigged({ n: 1 }, bad);
  assert.equal(b.store.set({ n: 1 }), b.store.get());
  assert.equal(b.got.length, 1, '不比的话同一个值也会通知');
});

test('变没变按 Object.is 比：NaN 没变，+0 换成 -0 算变', async () => {
  const { store, got } = rigged({ n: NaN, z: 0 });
  const before = store.get();
  assert.equal(store.set({ n: NaN }), before, 'NaN 与 NaN 是同一个值');
  assert.equal(got.length, 0);
  store.set({ z: -0 });
  assert.equal(got.length, 1, '+0 换成 -0 算变');
  assert.ok(Object.is(store.get().z, -0));
  // 对照：换成 === 比
  const bad = await mutant('Object.is(delta[k], state[k])', 'delta[k] === state[k]');
  const b = rigged({ n: NaN }, bad);
  assert.equal(b.got.length, 0);
  b.store.set({ n: NaN });
  assert.equal(b.got.length, 1, '用 === 比时 NaN 会被当成变了');
});

test('补丁可以是一个函数：收到当前快照，返回要合并的键', async () => {
  const { store, got } = rigged({ n: 1, tag: 'a' });
  const next = store.set((s) => ({ n: s.n + 1, tag: s.tag }));
  assert.deepEqual(next, { n: 2, tag: 'a' });
  assert.equal(got.length, 1, '没变的 tag 不另算一次');
  // 对照：函数不当函数用
  const bad = await mutant('typeof patch === \'function\' ? patch(state) : patch', 'patch');
  const bs = bad({ n: 1 });
  assert.equal(bs.set((s) => ({ n: s.n + 1 })).n, 1, '补丁函数被当成补丁对象时什么都没写进去');
});

test('订阅：快照换了才调，给的是新快照；摘除函数调过就不再收', async () => {
  const { store, got, off } = rigged({ n: 0 });
  store.set({ n: 1 });
  store.set({ n: 1 });
  store.set({ n: 2 });
  assert.deepEqual(got.map((s) => s.n), [1, 2]);
  assert.equal(got[1], store.get(), '给的是换上去的那一份');
  off();
  off();
  store.set({ n: 3 });
  assert.deepEqual(got.map((s) => s.n), [1, 2], '摘掉之后不再收；摘两次不报错');
  // 对照：摘除函数是空的
  const bad = await mutant('return () => { subs.delete(fn); };', 'return () => {};');
  const b = rigged({ n: 0 }, bad);
  b.off();
  b.store.set({ n: 1 });
  assert.equal(b.got.length, 1, '摘不掉的话还会收');
});

test('一个订阅者抛错不拖垮同批其余的：错误报到控制台，状态照常换', async () => {
  const store = createStore({ n: 0 });
  const seen = [];
  const boom = new Error('boom');
  const errors = [];
  const orig = console.error;
  console.error = (...a) => errors.push(a);
  try {
    store.subscribe(() => { throw boom; });
    store.subscribe((s) => seen.push(s.n));
    const next = store.set({ n: 1 });
    assert.equal(next.n, 1, '状态换了');
  } finally {
    console.error = orig;
  }
  assert.deepEqual(seen, [1], '后面的订阅者照常收到');
  assert.equal(errors.length, 1);
  assert.ok(errors[0].includes(boom), '报的是那个错');
  // 对照：不兜
  const bad = await mutant('try { fn(state); } catch (e) { console.error(\'[store] 订阅者抛错\', e); }',
                            'fn(state);');
  const bs = bad({ n: 0 });
  const bseen = [];
  bs.subscribe(() => { throw boom; });
  bs.subscribe((s) => bseen.push(s.n));
  assert.throws(() => bs.set({ n: 1 }), boom, '不兜的话错会抛到 set 的调用处');
  assert.deepEqual(bseen, [], '后面的订阅者收不到');
});

test('这一趟通知到谁，不随订阅者在回调里摘自己 / 摘别人 / 挂新的而变', async () => {
  const store = createStore({ n: 0 });
  const order = [];
  const late = (s) => order.push('late' + s.n);
  let offB = () => {};
  store.subscribe(function a(s) {
    order.push('a' + s.n);
    offB();
    store.subscribe(late);
  });
  offB = store.subscribe((s) => order.push('b' + s.n));
  store.set({ n: 1 });
  assert.deepEqual(order, ['a1', 'b1'], '这一趟：新挂的不收，被摘的照收（名单是通知前抄的）');
  order.length = 0;
  store.set({ n: 2 });
  assert.deepEqual(order, ['a2', 'late2'], '下一趟起：摘掉的不再收，新挂的收');
  // 对照：不抄名单，直接遍历订阅者
  const bad = await mutant('for (const fn of Array.from(subs)) {', 'for (const fn of subs) {');
  const bs = bad({ n: 0 });
  const border = [];
  bs.subscribe(function ba(s) { border.push('a' + s.n); bs.subscribe((x) => border.push('late' + x.n)); });
  bs.subscribe((s) => border.push('b' + s.n));
  bs.set({ n: 1 });
  bs.set({ n: 2 });
  const first = border.slice(0, 3).join(',');
  assert.notEqual(first, 'a1,b1,a2', '不抄名单时这一趟的通知次序会变');
});

test('认销毁信号：作废即摘；挂的时候已经作废的不挂', async () => {
  const { store, got } = rigged({ n: 0 });
  const ac = new AbortController();
  const got2 = [];
  const off2 = store.subscribe((s) => got2.push(s.n), ac.signal);
  assert.equal(typeof off2, 'function', '返回值与不带孩子的时候一样是摘除函数');
  store.set({ n: 1 });
  assert.deepEqual(got2, [1]);
  ac.abort();
  store.set({ n: 2 });
  assert.deepEqual(got2, [1], '作废之后不再收');
  assert.deepEqual(got.map((s) => s.n), [1, 2], '没带信号的照常收');
  const gone = new AbortController();
  gone.abort();
  const got3 = [];
  const off3 = store.subscribe((s) => got3.push(s.n), gone.signal);
  store.set({ n: 3 });
  assert.deepEqual(got3, [], '挂的时候信号已经作废：不挂');
  assert.doesNotThrow(() => off3(), '摘除函数照样能调');
  // 对照：不听作废
  const bad = await mutant('if (signal) signal.addEventListener(\'abort\', () => { subs.delete(fn); }, { once: true });', '');
  const b = rigged({ n: 0 }, bad);
  const bc = new AbortController();
  const bgot = [];
  b.store.subscribe((s) => bgot.push(s.n), bc.signal);
  bc.abort();
  b.store.set({ n: 1 });
  assert.deepEqual(bgot, [1], '不听作废的话作废之后还收');
  // 对照：已作废的也照挂
  const bad2 = await mutant('if (signal && signal.aborted) return () => {};', '');
  const b2 = rigged({ n: 0 }, bad2);
  const gc = new AbortController();
  gc.abort();
  const g2 = [];
  b2.store.subscribe((s) => g2.push(s.n), gc.signal);
  b2.store.set({ n: 1 });
  assert.deepEqual(g2, [1], '已作废的照挂的话：挂上去永远摘不掉，还会收');
});

test('没给初始快照：从空的一份起步', () => {
  const store = createStore();
  assert.deepEqual(store.get(), {});
  assert.equal(Object.keys(store.set({ a: 1 })).join(), 'a');
});
