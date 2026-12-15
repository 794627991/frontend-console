// 会话流的视图记忆（web/js/harness/flow/memory.js 与 viewmem.js）：点开过什么、读到哪儿了、各回合上次多高——按会话存。
//
// memory.js 是纯数据（只存用户亲手点过的，不存默认值）；viewmem.js 在它上面加「变了通知」与开合的默认规则——过程段此刻
// 摊开着没有、工具行的详情此刻该不该在。直接按 ES 模块加载真的它们来测，每条带变异对照（改坏一处源码再加载，对应
// 断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const ROOT = projectRoot;
const MEM = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/memory.js'), 'utf8').replace(/\r\n/g, '\n');
const VM = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/viewmem.js'), 'utf8').replace(/\r\n/g, '\n');
const mem = await web('harness/flow/memory.js');
const vmMod = await web('harness/flow/viewmem.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutantOf(src, rel, from, to) {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', rel);
}
const badVm = (from, to) => mutantOf(VM, 'harness/flow/viewmem.js', from, to);
const badMem = (from, to) => mutantOf(MEM, 'harness/flow/memory.js', from, to);

let n = 0;
const sid = () => 'vm-test-' + (++n);
const seg = (key, open) => ({ type: 'work', key, open, items: [{ type: 'think' }] });

// ---- memory.js ----

test('记忆按会话各存一份：同一个会话取到同一份；形状是那几样', () => {
  const a = mem.sessionMemory(sid());
  assert.equal(mem.sessionMemory('vm-shape'), mem.sessionMemory('vm-shape'));
  assert.notEqual(mem.sessionMemory(sid()), a, '别的会话是另一份');
  assert.deepEqual(Object.keys(a).sort(), ['est', 'fold', 'groups', 'heights', 'hist', 'open', 'read', 'think', 'todo', 'tools']);
  assert.ok(a.open instanceof Map && a.hist instanceof Map && a.tools instanceof Map && a.heights instanceof Map && a.est instanceof Map);
  assert.ok(a.think instanceof Set && a.groups instanceof Set && a.todo instanceof Set && a.fold instanceof Set);
  assert.equal(a.read, null);
});

test('取过就排到最近用过；超了上限挤掉最久没看的', async () => {
  const tag = 'lru-' + (++n) + '-';
  const refs = [];
  for (let i = 0; i < 50; i++) refs.push(mem.sessionMemory(tag + i));
  assert.equal(mem.sessionMemory(tag + 0), refs[0], '再取一次还是原来那一份');
  mem.sessionMemory(tag + 'new');                          // 第 51 个：挤掉最久没看的（第 1 个）
  assert.equal(mem.sessionMemory(tag + 49), refs[49], '靠后的还在');
  assert.equal(mem.sessionMemory(tag + 0), refs[0], '刚取过的还在');
  assert.notEqual(mem.sessionMemory(tag + 1), refs[1], '最久没看的被挤掉了：再取是新的一份');
  // 对照一：取过不重排——刚取过的那个还排在最前，被挤掉的是它
  const noMove = await badMem("    bySid.delete(key);\n    bySid.set(key, mem);\n", '');
  const t1 = 'lru-b1-' + (++n);
  const r1 = [];
  for (let i = 0; i < 50; i++) r1.push(noMove.sessionMemory(t1 + i));
  noMove.sessionMemory(t1 + 0);
  noMove.sessionMemory(t1 + 'new');
  assert.equal(noMove.sessionMemory(t1 + 1), r1[1], '变异体：没再用的第 1 个反而留着');
  assert.equal(noMove.sessionMemory(t1 + 0) === r1[0], false, '对照自己失效了：不重排时被挤掉的是刚取过的那个');
  // 对照二：不设上限——谁都不挤
  const noCap = await badMem("    if (bySid.size > MAX_SESSIONS) bySid.delete(bySid.keys().next().value);\n", '');
  const t2 = 'lru-b2-' + (++n);
  const r2 = [];
  for (let i = 0; i < 50; i++) r2.push(noCap.sessionMemory(t2 + i));
  noCap.sessionMemory(t2 + 'new');
  assert.equal(noCap.sessionMemory(t2 + 1), r2[1], '对照自己失效了：不设上限时最久没看的也还在');
});

test('删了会话，记忆跟着删：再取是新的一份', async () => {
  const s = sid();
  mem.sessionMemory(s).open.set('k', true);
  mem.forgetSession(s);
  assert.equal(mem.sessionMemory(s).open.size, 0);
  // 对照：不删
  const bad = await badMem("export function forgetSession(sid) { bySid.delete(String(sid || '')); }",
    "export function forgetSession(sid) {}");
  const t = sid();
  bad.sessionMemory(t).open.set('k', true);
  bad.forgetSession(t);
  assert.equal(bad.sessionMemory(t).open.size, 1, '对照自己失效了：不删时再取还是原来那一份');
});

// ---- viewmem.js：开合的默认规则 ----

test('过程段此刻摊开着没有：用户点过的听用户的，没点过的听默认值', async () => {
  const m = mem.sessionMemory(sid());
  assert.equal(vmMod.segOpen(m, seg('a', true)), true, '默认摊开');
  assert.equal(vmMod.segOpen(m, seg('a', false)), false, '默认收着');
  m.open.set('a', false);
  assert.equal(vmMod.segOpen(m, seg('a', true)), false, '点成收起：默认摊开也不摊');
  m.open.set('b', true);
  assert.equal(vmMod.segOpen(m, seg('b', false)), true, '点成摊开：默认收着也摊');
  // 对照：只认默认值、不看点过的
  const bad = await badVm("  const v = mem.open.get(seg.key);\n  return v === undefined ? !!seg.open : v;\n",
    "  return !!seg.open;\n");
  assert.equal(bad.segOpen(m, seg('a', true)), true, '对照自己失效了：不看点过的时默认摊开就摊');
});

test('回合的「已工作」收得起来吗、此刻摊开着没有：在跑、失败的、做完却没有结论的收不起来（都摊开）；被停的回合没有结论也收（用户拍板「停止时，会话的全部执行过程都展开了，不要展开」）；收得起来的做完后默认收着，点过的听用户；子代理窗格里一律不收', async () => {
  const done = (extra) => Object.assign({ key: 't1', running: false, state: 'success', abnormal: false, final: {}, histCount: 3 }, extra);
  const m = mem.sessionMemory(sid());
  assert.equal(vmMod.histFoldable(done()), true, '做完、没出事、有结论、结论之前有东西');
  assert.equal(vmMod.histOpen(m, done()), false, '做完、没点过：收着');
  m.hist.set('t1', true);
  assert.equal(vmMod.histOpen(m, done()), true, '点开的听用户');
  m.hist.set('t1', false);
  assert.equal(vmMod.histOpen(m, done()), false, '点成收起的');
  const stopped = done({ state: 'cancelled', stopped: true, abnormal: true, final: null });
  assert.equal(vmMod.histFoldable(stopped), true, '被停的：没有结论也收得起来');
  assert.equal(vmMod.histOpen(mem.sessionMemory(sid()), stopped), false, '被停的：默认收着');
  const SUB = { agent: 'a', type: 'Task' };
  assert.equal(vmMod.histFoldable(done(), SUB), false, '子代理窗格里收不起来');
  assert.equal(vmMod.histOpen(m, done(), SUB), true, '窗格里摊开');
  for (const [label, extra] of [['在跑', { running: true }], ['失败的', { state: 'error', abnormal: true }], ['做完却没有结论', { final: null }],
    ['结论之前什么都没有', { histCount: 0 }]]) {
    assert.equal(vmMod.histFoldable(done(extra)), false, label + '：收不起来');
    assert.equal(vmMod.histOpen(mem.sessionMemory(sid()), done(extra)), true, label + '：摊开');
  }
  assert.equal(vmMod.histFoldable(done({ state: 'error', abnormal: true, stopped: true })), false,
    '失败的就算带着被停也不收：收起之后出错的行就看不到了');
  assert.equal(vmMod.histFoldable(done({ final: '' })), false, '交回的是 false，不是别的假值');
  // 对照一：在跑的也算收得起来
  const live = await badVm("  return !sub && !unit.running && unit.state !== 'error' && unit.histCount > 0 && (!!unit.final || !!unit.stopped);\n",
    "  return !sub && unit.state !== 'error' && unit.histCount > 0 && (!!unit.final || !!unit.stopped);\n");
  assert.equal(live.histFoldable(done({ running: true })), true, '对照自己失效了：在跑的也收得起来');
  // 对照一之二：被停的也不收
  const stiff = await badVm("&& (!!unit.final || !!unit.stopped);\n", "&& !!unit.final;\n");
  assert.equal(stiff.histFoldable(stopped), false, '对照自己失效了：被停的收不起来了');
  // 对照二：子代理窗格里也收
  const anyWhere = await badVm("  return !sub && !unit.running", "  return !unit.running");
  assert.equal(anyWhere.histFoldable(done(), SUB), true, '对照自己失效了：窗格里也收得起来');
  // 对照三：做完之后默认摊开
  const defaultOpen = await badVm("  return mem.hist.get(unit.key) === true;\n", "  return mem.hist.get(unit.key) !== false;\n");
  assert.equal(defaultOpen.histOpen(mem.sessionMemory(sid()), done()), true, '对照自己失效了：没点过也摊开');
});

test('工具行的详情此刻该不该在：没点过的一律收着，进行中的回合里改动的也一样；点过的听用户', async () => {
  const m = mem.sessionMemory(sid());
  assert.equal(vmMod.toolOpen(m, 1), false, '没点过：收着');
  assert.equal(vmMod.toolOpen(m, 77), false, '连这一行都没见过：收着');
  m.tools.set(1, true);
  assert.equal(vmMod.toolOpen(m, 1), true, '点开的听用户');
  m.tools.set(2, false);
  assert.equal(vmMod.toolOpen(m, 2), false, '点成收起的');
  // 对照：没点过的当作摊开
  const anyOpen = await badVm("  return v === undefined ? false : v;\n", "  return v === undefined ? true : v;\n");
  assert.equal(anyOpen.toolOpen(mem.sessionMemory(sid()), 1), true, '对照自己失效了：不拦没点过的');
  // 对照：只看「点过」这一个事实，点成收起的也算开
  const seen = await badVm("  const v = mem.tools.get(rowId);\n  return v === undefined ? false : v;\n", "  return mem.tools.has(rowId);\n");
  assert.equal(seen.toolOpen(m, 2), true, '对照自己失效了：点成收起的也摊开');
});

// ---- viewmem.js：写与通知 ----

test('视图记忆的写：过程段、「已工作」与工具详情存开没开，思考 / 查阅组 / 待办 / 超长消息存点开过没有；写的都是那个会话的那一份', () => {
  const s = sid();
  const vm = vmMod.viewMem(s);
  assert.equal(vm.mem, mem.sessionMemory(s));
  assert.equal(vm.sid, s);
  vm.toggle('open', 'seg1');
  assert.deepEqual([...vm.mem.open], [['seg1', true]]);
  vm.toggle('open', 'seg1');
  assert.equal(vm.mem.open.get('seg1'), false, '再点一下：开 ↔ 合');
  vm.toggle('tools', 7);
  assert.equal(vm.mem.tools.get(7), true);
  vm.flip('think', 3);
  assert.equal(vm.mem.think.has(3), true);
  vm.flip('think', 3);
  assert.equal(vm.mem.think.has(3), false, '再点一下：点开 ↔ 收起');
  vm.flip('groups', 'g');
  assert.equal(vm.mem.groups.has('g'), true);
  vm.flip('todo', 't');
  assert.equal(vm.mem.todo.has('t'), true);
  vm.flip('fold', 9);
  assert.equal(vm.mem.fold.has(9), true);
  vm.toggle('hist', 't1');
  assert.equal(vm.mem.hist.get('t1'), true, '回合的「已工作」存开没开');
  assert.equal(mem.sessionMemory(sid()).open.size, 0, '别的会话没被写');
});

test('变了就通知：每次写通知一回，没写不通知；摘了就不再收；通知按会话发', async () => {
  const a = vmMod.viewMem(sid());
  const b = vmMod.viewMem(sid());
  assert.equal(a.version.get(), 0);
  const got = [];
  const off = a.version.subscribe(() => got.push(a.version.get()));
  b.version.subscribe(() => got.push('b'));
  assert.equal(a.version.get(), 0, '挂订阅不算改');
  a.toggle('open', 'k');
  assert.equal(a.version.get(), 1);
  a.flip('think', 1);
  assert.equal(a.version.get(), 2);
  assert.equal(b.version.get(), 0, '别的会话的改过几回不动');
  a.toggle('hist', 't1');
  assert.deepEqual(got, [1, 2, 3], '同一会话：每次写通知一回；别的会话的订阅者不收');
  off();
  a.toggle('open', 'k');
  assert.deepEqual(got, [1, 2, 3], '摘了之后不再收');
  // 对照：写完不通知
  const bad = await badVm("      mem[map].set(id, !mem[map].get(id));\n      touch(key);\n    },\n",
    "      mem[map].set(id, !mem[map].get(id));\n    },\n");
  const q = bad.viewMem(sid());
  const hits = [];
  q.version.subscribe(() => hits.push(1));
  q.toggle('open', 'k');
  assert.deepEqual(hits, [], '对照自己失效了：不通知时订阅者收不到');
  q.flip('think', 1);
  assert.deepEqual(hits, [1], '前提：没改坏的那一种写照样通知');
});

test('订阅者出的错不伤仓库：报出来，别的订阅者照常收到', async () => {
  const a = vmMod.viewMem(sid());
  const boom = new Error('订阅者坏了');
  const rest = [];
  const errors = [];
  const was = console.error;
  console.error = (...args) => errors.push(args);
  try {
    a.version.subscribe(() => { throw boom; });
    a.version.subscribe(() => rest.push(1));
    assert.doesNotThrow(() => a.toggle('open', 'k'));
  } finally {
    console.error = was;
  }
  assert.deepEqual(rest, [1]);
  assert.equal(errors.length, 1);
  assert.equal(errors[0][0], '[flow] 视图记忆的订阅者出错');
  assert.equal(errors[0][1], boom);
  assert.equal(a.version.get(), 1, '计数照常走');
  // 对照：不包住
  const bad = await badVm("    try { fn(); }\n    catch (e) { console.error('[flow] 视图记忆的订阅者出错', e); }\n", "    fn();\n");
  const q = bad.viewMem(sid());
  q.version.subscribe(() => { throw boom; });
  assert.throws(() => q.toggle('open', 'k'), boom, '对照自己失效了：不包住时错误应当冒出来');
});
