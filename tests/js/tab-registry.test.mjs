// tab 类型注册表（web/js/core/tabs.js 的 registerTabKind / extendTabKind / tabKindApi）
//
// 做法同 doc-dispatch.test.mjs：从**真实的**源码里切出代码段，放进 vm 上下文
// 真的执行。只依赖 Node 内置模块，不落盘。
//
// 为什么要有它（2026-12-03 对抗审计 A）：这组扩展点一个测试都没有——
// extendTabKind 的 kind 若没有宿主的 registerTabKind，扩展永远滞留在 _pendingExt
// 里，tabKindApi 取到 null，打开那类文件时抛 TypeError，而没有任何测试会报。
// 静态一侧由分析器钉着（tabKindExt，循环变量登记的清单会展开）；这里钉运行期
// 语义：求值先后无关、同 key 合并、同 kind 多次登记互不覆盖、非法入参抛。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

/** 切出注册表那一段（两张表 + 四个函数），在一个干净的上下文里求值。 */
function registry() {
  const src = fs.readFileSync(path.join(ROOT, 'web/js/core/tabs.js'), 'utf8');
  const a = src.indexOf('const _kinds = new Map();');
  const k = src.indexOf('function tabKindApi(');
  const b = src.indexOf('\n}\n', k);
  assert.ok(a >= 0 && k > a && b > k, 'core/tabs.js 里找不到 tab 类型注册表');
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(src.slice(a, b + 3)
    + '\nthis.__t = { reg: registerTabKind, spec: tabKindSpec, ext: extendTabKind,'
    + ' api: tabKindApi, pending: _pendingExt, kinds: _kinds };', ctx);
  return ctx.__t;
}

test('注册表：先登记后扩展——扩展挂到宿主类型的注册项上', () => {
  const r = registry();
  r.reg('diff', { closeForGroup() {} });
  const build = () => 1;
  r.ext('diff', 'viewer', { build });
  assert.equal(r.api('diff', 'viewer').build, build);
  assert.equal(r.pending.size, 0, '宿主已登记时扩展不该滞留');
  // 宿主原有的钩子还在
  assert.equal(typeof r.spec('diff').closeForGroup, 'function');
});

test('注册表：先扩展后登记（扩展模块先于宿主求值）——暂存，登记时并入', () => {
  const r = registry();
  const build = () => 2;
  r.ext('log', 'viewer', { build });
  assert.equal(r.api('log', 'viewer'), null, '宿主还没登记：取用方自己判空');
  assert.equal(r.pending.size, 1, '先到的扩展要暂存');
  r.reg('log', { onActivate() {} });
  assert.equal(r.api('log', 'viewer').build, build);
  assert.equal(r.pending.size, 0, '登记后暂存要清掉');
  assert.equal(typeof r.spec('log').onActivate, 'function');
});

test('注册表：配对失败的形态——扩展没人接就永远滞留（静态守卫 tabKindExt 存在的原因）', () => {
  const r = registry();
  r.ext('zzz', 'viewer', { build: () => 3 });
  assert.equal(r.api('zzz', 'viewer'), null);
  assert.equal(r.api('zzz', 'viewer') && r.api('zzz', 'viewer').build, null);
  assert.ok(r.pending.has('zzz'));
  // 另一个类型的登记救不了它
  r.reg('other', {});
  assert.equal(r.api('zzz', 'viewer'), null);
  assert.equal(r.pending.has('zzz'), true);
});

test('注册表：同一个 key 扩展两次是合并，不是覆盖', () => {
  const r = registry();
  r.ext('diff', 'viewer', { build: () => 'b' });
  r.ext('diff', 'viewer', { pickDrop: () => 'p' });
  r.reg('diff', {});
  assert.equal(r.api('diff', 'viewer').build(), 'b');
  assert.equal(r.api('diff', 'viewer').pickDrop(), 'p');
  // 宿主登记之后再扩展同样合并
  r.ext('diff', 'viewer', { extra: () => 'e' });
  assert.equal(r.api('diff', 'viewer').extra(), 'e');
  assert.equal(r.api('diff', 'viewer').build(), 'b');
});

test('注册表：同一个 kind 多次登记互不覆盖（各域登记自己的钩子）', () => {
  const r = registry();
  const a = () => 'a', b = () => 'b';
  r.reg('vcs', { closeForGroup: a });
  r.reg('vcs', { onActivate: b });
  assert.equal(r.spec('vcs').closeForGroup, a);
  assert.equal(r.spec('vcs').onActivate, b);
  // 没登记过的类型与没登记过的 key：null，不抛
  assert.equal(r.spec('nope'), null);
  assert.equal(r.api('vcs', 'nope'), null);
  assert.equal(r.api(null, 'viewer'), null);
});

/** 切出 switchTab 与它用到的注册表函数，配最小的 util / DOM 桩。
 *  activePortId 等必须是上下文里的词法绑定（switchTab 直接读它），所以桩也写在 vm 脚本里。 */
function switchCore() {
  const src = fs.readFileSync(path.join(ROOT, 'web/js/core/tabs.js'), 'utf8');
  const cut = (from, last) => {
    const a = src.indexOf(from);
    assert.ok(a >= 0, 'core/tabs.js 里找不到 ' + from);
    const k = src.indexOf(last, a);
    const b = src.indexOf('\n}\n', k);
    assert.ok(k >= a && b > k, 'core/tabs.js 里 ' + last + ' 没有按预期收尾');
    return src.slice(a, b + 3);
  };
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext([
    'let activePortId = null; let _tabTouch = null; let _tabDrawerUpdate = null;',
    'const connections = {};',
    'function set_activePortId(p) { activePortId = p; }',
    'function setTabBack(p) {}',
    'const tabs = { querySelectorAll: () => [] }, termArea = { querySelectorAll: () => [] },',
    '      portList = { querySelectorAll: () => [] };',
    'const requestAnimationFrame = () => {};',
    cut('const _kinds = new Map();', 'function tabKindApi('),
    cut('function addSwitchGuard(fn)', 'function runSwitchFollows('),
    cut('function switchTab(portId, auto) {', 'function switchTab(portId, auto) {'),
    'this.__t = { switchTab, addSwitchGuard, addSwitchFollow, get active() { return activePortId; } };',
  ].join('\n'), ctx);
  return Object.assign(ctx.__t, { guard: ctx.__t.addSwitchGuard, follow: ctx.__t.addSwitchFollow });
}

test('switchTab：守卫在核心之前（activePortId 还是旧值），跟随在核心之后，auto 参数照传', () => {
  // 这是原包装链的两条审计修的语义：a453（包装器吞掉 auto 参 → 自动回切污染 MRU）
  // 与「前置段在核心之前」（harness 的 flow 快照要读旧 activePortId）
  const c = switchCore();
  const seen = [];
  c.guard((pid, auto) => seen.push(['guard', pid, c.active, auto]));
  c.follow((pid, auto) => seen.push(['follow', pid, c.active, auto]));
  c.switchTab('a');
  c.switchTab('b', true);
  assert.deepEqual(seen, [
    ['guard', 'a', null, undefined], ['follow', 'a', 'a', undefined],
    ['guard', 'b', 'a', true], ['follow', 'b', 'b', true],
  ]);
});

test('switchTab：每次调用各有一帧——同步重入时外层的帧不被内层覆盖', () => {
  // 原包装器用闭包局部变量记「切换前的活动网页 tab」，天然重入安全；改成注册表
  // 钩子后中间值必须记在本次调用的帧上，不能用模块级变量（2026-12-03 抽查发现
  // 网页面板就是这么记的，内层会覆盖外层）
  const c = switchCore();
  const log = [];
  c.guard((pid, auto, frame) => { frame.tag = pid; });
  c.follow((pid, auto, frame) => {
    if (pid === 'a') c.switchTab('b');          // 跟随期同步重入：内层先跑完
    log.push([pid, frame.tag]);                 // 重入返回后再读：外层仍是自己的
  });
  c.switchTab('a');
  // 内层先记（b / b）；外层后记，且读到的仍是自己那一帧的 a——若帧是共享的，
  // 这里会读到内层写下的 b
  assert.deepEqual(log, [['b', 'b'], ['a', 'a']]);
});

test('注册表：非法入参抛错（不静默吞成一个永远查不到的登记）', () => {
  const r = registry();
  assert.throws(() => r.reg('', {}), /kind 非法/);
  assert.throws(() => r.reg(42, {}), /kind 非法/);
  assert.throws(() => r.ext('', 'viewer', {}), /extendTabKind: kind \/ key 非法/);
  assert.throws(() => r.ext('diff', '', {}), /extendTabKind: kind \/ key 非法/);
  assert.throws(() => r.ext(7, 'viewer', {}), /extendTabKind: kind \/ key 非法/);
  // 第三参缺省不算错：等于没挂任何函数（宿主登记项上有个空对象）
  r.reg('diff', {});
  assert.doesNotThrow(() => r.ext('diff', 'viewer', null));
  assert.deepEqual(Object.keys(r.api('diff', 'viewer')), []);
});

// ---- 页签分组元数据登记（registerTabGroup）与排序桶登记（registerSortBucket）----
// 发行版可裁剪的模块自己登记标题 / 图标 / 组序 / 是否单例，核心不再认识具体的可选
// 类型（对外版零残留）。这里钉运行期语义：登记进表、重复登记覆盖、非法入参抛、
// 排序桶随组序一并登记；以及 util.js 的真身 sortKeyFn 认登记过的前缀、内置类型不受影响。

/** 切出分组元数据登记那一段；排序桶登记（util.js 的）换成记录桩。 */
function groups() {
  const src = fs.readFileSync(path.join(ROOT, 'web/js/core/tabs.js'), 'utf8');
  const a = src.indexOf('// 可选功能模块的页签分组元数据（模块顶层');
  const k = src.indexOf('function registerTabGroup(');
  const b = src.indexOf('\n}\n', k);
  assert.ok(a >= 0 && k > a && b > k, 'core/tabs.js 里找不到页签分组元数据登记');
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(src.slice(a, b + 3)
    + '\nconst buckets = {}; function registerSortBucket(p, b) { buckets[p] = b; }'
    + '\nthis.__g = { reg: registerTabGroup, meta: _groupMeta, buckets };', ctx);
  return ctx.__g;
}

test('页签分组元数据：可选模块自己登记——存进登记表、重复登记覆盖、非法入参抛、排序桶一并登记', () => {
  const g = groups();
  assert.equal(g.meta.size, 0, '核心不预置任何可选类型（内置类型在它自己的四张表里）');
  const m = g.reg('opt', { label: '可选', icon: '<i></i>', order: 6, single: true });
  assert.equal(g.meta.get('opt').label, '可选');
  assert.equal(g.meta.get('opt').single, true);
  assert.equal(g.buckets['opt:'], 6, 'pid 前缀的排序桶要跟着组序一起登记');
  assert.equal(m, g.meta.get('opt'), '登记的元数据与表里存的是同一份（调用方改它 = 改表）');
  // 重复登记 = 整份覆盖（不是逐字段合并——模块重载后不该留着上一版的字段）
  g.reg('opt', { label: '改名', order: 7 });
  assert.equal(g.meta.get('opt').label, '改名');
  assert.equal(g.meta.get('opt').single, undefined);
  assert.equal(g.buckets['opt:'], 7);
  assert.equal(g.meta.size, 1);
  assert.throws(() => g.reg('', {}), /kind 非法/);
  assert.throws(() => g.reg(null, {}), /kind 非法/);
  assert.doesNotThrow(() => g.reg('bare'), '不带元数据不算错：只占一个类型名');
  assert.deepEqual({ ...g.meta.get('bare') }, {});
});

/** 切出 util.js 的排序桶登记与 sortKeyFn 真身。 */
function sorter() {
  const src = fs.readFileSync(path.join(ROOT, 'web/js/core/util.js'), 'utf8');
  const a = src.indexOf('const _sortBuckets = new Map();');
  const k = src.indexOf('function sortKeyFn(pid) {');
  const b = src.indexOf('\n}\n', k);
  assert.ok(a >= 0 && k > a && b > k, 'core/util.js 里找不到排序桶登记 / sortKeyFn');
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(src.slice(a, b + 3)
    + '\nthis.__s = { sortKeyFn, registerSortBucket };', ctx);
  return ctx.__s;
}

test('排序桶：登记过的前缀落进自己的桶，内置类型不受影响，桶号不是数字按 9，前缀不带冒号抛', () => {
  const s = sorter();
  assert.deepEqual([...s.sortKeyFn('harness:gui')], [5, 'harness:gui']);
  assert.deepEqual([...s.sortKeyFn('proxy:main')], [6, 'proxy:main']);
  assert.deepEqual([...s.sortKeyFn('opt:main')], [1, 'opt:main'], '没登记过的前缀落默认桶');
  s.registerSortBucket('opt:', 6);
  assert.deepEqual([...s.sortKeyFn('opt:main')], [6, 'opt:main']);
  assert.deepEqual([...s.sortKeyFn('harness:gui')], [5, 'harness:gui'], '内置类型的桶不受登记影响');
  assert.deepEqual([...s.sortKeyFn('ssh:x')], [1, 'ssh:x']);
  assert.throws(() => s.registerSortBucket('opt', 3), /冒号结尾/);
  s.registerSortBucket('n:', NaN);
  assert.deepEqual([...s.sortKeyFn('n:1')], [9, 'n:1'], '桶号不是有限数字：排最后');
});
