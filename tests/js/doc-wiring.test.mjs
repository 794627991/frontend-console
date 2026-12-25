// 批 11（文档查看器 doc/view）的接线行为：真 core-view.js / pane-view.js（转译产物）经
// 记录器 createRoot + 最小 hooks 桩展开元素树，量「挂壳 → 快照驱动 → 回调接线 → 卸载」——
// 不靠源码字符串匹配。做法照 vcs-wiring.test.mjs。
// 只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot } from './helpers/load-web.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');

const MK = 'data:text/javascript,' + encodeURIComponent(
  'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
  + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
const REACT = 'data:text/javascript,' + encodeURIComponent(`
export function useSyncExternalStore(sub, get, gs) { return (gs || get)(); }
export function useRef(v) { return { current: v }; }
export function useMemo(fn) { return fn(); }
export function useState(v) { return [v, () => {}]; }
export function useEffect() {}
export function useLayoutEffect() {}
`);
const ROOT = 'data:text/javascript,' + encodeURIComponent(`
export function createRoot(el) {
  const r = { el, renders: [], unmounted: 0,
    render(n) { this.renders.push(n); },
    unmount() { this.unmounted++; } };
  (globalThis.__dwRoots = globalThis.__dwRoots || []).push(r);
  return r;
}`);
const FLUSH = 'data:text/javascript,' + encodeURIComponent('export function flushSync(fn) { return fn(); }');

/** 加载转译产物并替换 React 三件套。mutate 可改源码做变异对照。 */
async function loadView(rel, mutate) {
  let src = read(rel);
  if (mutate) {
    const bad = mutate(src);
    assert.notEqual(bad, src, '变异没有命中：' + rel);
    src = bad;
  }
  src = src.replace('"react/jsx-runtime"', JSON.stringify(MK))
    .replace('"react"', JSON.stringify(REACT))
    .replace('"react-dom/client"', JSON.stringify(ROOT))
    .replace('"react-dom"', JSON.stringify(FLUSH));
  return loadSource(src + '\n// ' + Math.random(), rel);
}

/** 展开函数组件（jsx 桩只产出元素描述）得到宿主元素树。 */
function expand(node) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map(expand);
  if (typeof node.type === 'function') return expand(node.type(node.props));
  if (node.props && node.props.children !== undefined) return { ...node, props: { ...node.props, children: expand(node.props.children) } };
  return node;
}
function walk(node, pred, out = []) {
  if (!node || typeof node !== 'object') return out;
  if (Array.isArray(node)) { node.forEach((n) => walk(n, pred, out)); return out; }
  if (node.type && node.props) {
    if (pred(node)) out.push(node);
    walk(node.props.children, pred, out);
  }
  return out;
}
const byClass = (c) => (n) => typeof (n.props || {}).className === 'string' && n.props.className.split(/\s+/).includes(c);

function mkStore(init) {
  let snap = init;
  const subs = new Set();
  return {
    get: () => snap,
    set(patch) { snap = Object.assign({}, snap, patch); for (const fn of Array.from(subs)) fn(); return snap; },
    subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
  };
}

test('doc-wiring：mountDocShell 同步挂壳；store 变化驱动的查找条展开 / 计数更新 / 按钮回调接线 / 卸载卸根', async () => {
  globalThis.__dwRoots = [];
  const view = await loadView('doc/view/core-view.js');
  let qsCalls = 0;
  const host = { querySelector: (sel) => { qsCalls++; return sel === '.dv-root' ? { sel } : null; } };
  const store = mkStore({ path: 'D:/a/b.pdf', title: 'b.pdf', nameFlash: '', pos: '第 1 页，共 9 页', findOpen: false, findN: '', note: null, zoomPct: 100, zoomOn: false });
  const hits = [];
  const ctl = { toggleFind() { hits.push('toggleFind'); } };
  const m = view.mountDocShell(host, store, ctl);
  assert.equal(qsCalls, 1, '挂壳后取一次 .dv-root');
  assert.deepEqual(m.el, { sel: '.dv-root' }, 'mountDocShell 返回的 el 是 .dv-root（同步 flush 后即可取到）');
  const root = globalThis.__dwRoots[0];
  assert.equal(root.renders.length, 1, 'flushSync 同步 render 了一次');
  let tree = expand(root.renders[0]);
  assert.equal(walk(tree, byClass('dv-find-wrap'))[0].props.hidden, true, '初始查找条隐藏');
  // 快照变（findOpen true）→ 重展开
  store.set({ findOpen: true, findN: '1/3' });
  tree = expand(root.renders[0]);
  assert.equal(walk(tree, byClass('dv-find-wrap'))[0].props.hidden, false, '快照驱动：查找条展开');
  assert.equal(walk(tree, byClass('dv-find-n'))[0].props.children, '1/3');
  // 点击查找按钮 → ctl.toggleFind
  walk(tree, byClass('dv-find-btn'))[0].props.onClick();
  assert.deepEqual(hits, ['toggleFind'], '点击回调接到 ctl');
  m.unmount();
  assert.equal(root.unmounted, 1, 'unmount 卸载 React 根');
});

test('doc-wiring：mountDocOpenPane 挂壳、点击回调接线、最近行点击传原始路径、unmount 卸根', async () => {
  globalThis.__dwRoots = [];
  const view = await loadView('doc/view/pane-view.js');
  const host = { querySelector: () => null };
  const store = mkStore({ recents: [], note: '打开后…', noteWarn: false, hot: false });
  const hits = [];
  const ctl = { pick() { hits.push('pick'); }, openRecent(p) { hits.push('open:' + p); } };
  const m = view.mountDocOpenPane(host, store, ctl);
  const root = globalThis.__dwRoots[0];
  assert.equal(root.renders.length, 1);
  let tree = expand(root.renders[0]);
  walk(tree, byClass('dv-open-pick'))[0].props.onClick();
  assert.deepEqual(hits, ['pick']);
  // 最近列表非空时点击行 → ctl.openRecent(原始路径，不依赖解码)
  store.set({ recents: [{ path: 'D:/w/a b.md', name: 'a b.md', kind: 'md' }] });
  tree = expand(root.renders[0]);
  const row = walk(tree, byClass('dv-open-row'))[0];
  assert.ok(row, '最近行渲染');
  row.props.onClick();
  assert.deepEqual(hits, ['pick', 'open:D:/w/a b.md']);
  m.unmount();
  assert.equal(root.unmounted, 1);
});

test('doc-wiring：mountDocOpenPane 渲染期同步抛错时卸掉刚建的根再抛；缺 unmount 回滚的变异体必红', async () => {
  const host = { querySelector: () => null };
  const store = mkStore({ recents: [], note: '', noteWarn: false, hot: false });
  const ctl = { pick() {} };
  // 让 render 同步抛错：变异体把 flush 换成会抛的
  const THROW_FLUSH = 'data:text/javascript,' + encodeURIComponent(
    'export function flushSync(fn) { throw new Error("render boom"); }');
  async function loadThrowing(mutate) {
    let src = read('doc/view/pane-view.js');
    if (mutate) { const b = mutate(src); assert.notEqual(b, src); src = b; }
    src = src.replace('"react/jsx-runtime"', JSON.stringify(MK)).replace('"react"', JSON.stringify(REACT))
      .replace('"react-dom/client"', JSON.stringify(ROOT)).replace('"react-dom"', JSON.stringify(THROW_FLUSH));
    return loadSource(src + '\n// ' + Math.random(), 'doc/view/pane-view.js');
  }
  globalThis.__dwRoots = [];
  const okView = await loadThrowing();
  assert.throws(() => okView.mountDocOpenPane(host, store, ctl), /render boom/);
  assert.equal(globalThis.__dwRoots.length, 1, '根已建');
  assert.equal(globalThis.__dwRoots[0].unmounted, 1, '抛错前卸了刚建的根');

  // 对照：把 catch 里的 root.unmount 删掉 → 根没卸，证明断言不是恒真
  globalThis.__dwRoots = [];
  const badView = await loadThrowing((src) => {
    // 变异：把 catch 回滚里那一处 root.unmount() 换成空操作（只撞首处；不依赖缩进格式）
    const i = src.indexOf('root.unmount();');
    assert.ok(i >= 0 && src.indexOf('catch (e)') < i, '找不到 catch 回滚里的 root.unmount');
    return src.slice(0, i) + 'void 0;' + src.slice(i + 'root.unmount();'.length);
  });
  assert.throws(() => badView.mountDocOpenPane(host, store, ctl), /render boom/);
  assert.equal(globalThis.__dwRoots[0].unmounted, 0, '变异体：根没卸');
});
