// 批 10（版本管理 vcs）接线行为：真 React 根在「同一段 HTML 重渲染」时传给
// dangerouslySetInnerHTML 的对象引用不变（React 19 按引用比较——每次新建对象会把
// 整块 innerHTML 重写，控制器在动作条里捕获的输入框 / 按钮节点被换新、点击全失效）。
// 做法照 batch3-react：react-dom/client 的 createRoot 换成记录器，react 换成带槽位
// 的最小 hooks 桩（useSyncExternalStore 读当前快照、useMemo 按槽位缓存），把组件树
// 展开后直接量元素 props。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, loadSource, stubWeb } from './helpers/load-web.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');

// ---- 宿主替身（vcs-view.js 经 vcs-state / core/icons / 核心 util 取这些） ----
stubWeb('core/util.js', `
export const esc = (s) => String(s == null ? '' : s);
export const showBanner = () => {};
export const connections = {}; export const tabs = {}; export const termArea = {}; export const activePortId = null;
`);
stubWeb('core/tabs.js', `
export function _initTabDrag() {} export function addTabDisposed() {} export function registerTabKind() {}
export function switchTab() {} export function tabClose() {} export function tabSignal() { return new AbortController().signal; }
`);
stubWeb('term/sidebar.js', `export function refreshSidebar() {}`);
stubWeb('editor/diff-viewer.js', `export function buildDiffViewerTab() {}`);
stubWeb('harness/base.js', `export const _HG = { cwd: null, sessions: [] };`);
stubWeb('harness/modal.js', `export const _hgModalReg = null; export function hgModal() { return Promise.resolve(false); } export function hgModalTrack(ov, close) { return close; }`);
stubWeb('core/poll.js', `export function poller() { return { stop() {}, poke() {} }; }`);

const MK = 'data:text/javascript,' + encodeURIComponent(
  'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
  + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
// hooks 桩：槽位按「组件位置 + 类型 + key」持久在根上（与 React 的复用判据一致）
const REACT = 'data:text/javascript,' + encodeURIComponent(`
export function useSyncExternalStore(sub, get, gs) { return (gs || get)(); }
export function useMemo(fn, deps) {
  const h = globalThis.__vwH; if (!h) return fn();
  const i = globalThis.__vwC++;
  const p = h[i];
  if (p && p.deps.length === deps.length && p.deps.every((d, k) => Object.is(d, deps[k]))) return p.v;
  const v = fn(); h[i] = { v, deps }; return v;
}
export function useRef(v) { return { current: v }; }
export function useState(v) { return [v, () => {}]; }
export function useEffect() {}
export function useLayoutEffect() {}
`);
const ROOT = 'data:text/javascript,' + encodeURIComponent(`
export function createRoot(el) {
  const r = { el, renders: [], unmounted: 0, render(n) { this.renders.push(n); }, unmount() { this.unmounted++; } };
  (globalThis.__vwRoots = globalThis.__vwRoots || []).push(r);
  return r;
}`);
const FLUSH = 'data:text/javascript,' + encodeURIComponent('export function flushSync(fn) { return fn(); }');

/** 加载 vcs-view.js（转译产物）：可传 mutate 做对照。 */
async function loadView(mutate) {
  let src = read('vcs/vcs-view.js');
  if (mutate) { const bad = mutate(src); assert.notEqual(bad, src, '变异没有命中'); src = bad; }
  src = src.replace('"react/jsx-runtime"', JSON.stringify(MK))
    .replace('"react"', JSON.stringify(REACT))
    .replace('"react-dom/client"', JSON.stringify(ROOT))
    .replace('"react-dom"', JSON.stringify(FLUSH));
  globalThis.__vwRoots = [];
  return loadSource(src + '\n// ' + Math.random(), 'vcs/vcs-view.js');
}

/** 展开函数组件（jsx 桩只产出元素描述）：实例表按位置持久，同位置同类型复用 hook 槽。 */
function expand(node, at = '', inst = new Map()) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map((n, i) => expand(n, at + '/' + i, inst));
  if (typeof node.type === 'function') {
    const here = at + '<' + (node.type.name || '') + '#' + (node.key === undefined ? '' : 'k' + node.key) + '>';
    const slot = inst.get(here) || { hooks: [] };
    inst.set(here, slot);
    globalThis.__vwH = slot.hooks;
    globalThis.__vwC = 0;
    let out;
    try { out = expand(node.type(node.props), here, inst); }
    finally { globalThis.__vwH = undefined; globalThis.__vwC = 0; }
    if (node.key !== undefined && out && typeof out === 'object') out.key = node.key;
    return out;
  }
  if (node.props && node.props.children !== undefined) {
    return { ...node, props: { ...node.props, children: expand(node.props.children, at, inst) } };
  }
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
const byClass = (c) => (n) => n.type !== Symbol.for('Fragment') && typeof (n.props || {}).className === 'string'
  && n.props.className.split(/\s+/).includes(c);

/** 展开一次根当前渲染的元素树（根上的实例表持久——模拟 React 复用组件实例）。 */
function draw(root, comp, props) {
  root.inst = root.inst || new Map();
  root.comp = comp; root.props = props;
  return expand({ type: comp, props }, '', root.inst);
}

test('vcs-wiring：对话框动作条同一段 HTML 重渲染时 dangerouslySetInnerHTML 对象引用不变（body 变化不牵动 acts）', async () => {
  const view = await loadView();
  const state = await import('../../web/js/vcs/vcs-state.js');
  const dlg = state.dlgStore;
  const cfm = state.cfmStore;
  dlg.set({ open: true, title: '分支', sub: 'R', bodyHtml: '<div>读取中…</div>', actsHtml: '<input name="newbr"><button name="mkbr">新建</button>' });
  cfm.set({ open: false });
  const root = { el: {}, inst: new Map() };
  const props = { store: dlg, cfm, ctl: {} };
  // 第 1 次渲染：展开
  let tree = draw(root, view.VcsDialogs, props);
  const acts1 = walk(tree, byClass('hg-vcs-rdlg-acts'))[0];
  assert.ok(acts1, '渲染出动作条容器');
  const body1 = walk(tree, byClass('hg-vcs-rdlg-body'))[0];
  // 列表到达：正文变了，动作条 HTML 没变 → 再展开一次（同一实例槽）
  dlg.set({ open: true, title: '分支', sub: 'R', bodyHtml: '<div>main</div>', actsHtml: '<input name="newbr"><button name="mkbr">新建</button>' });
  tree = draw(root, view.VcsDialogs, props);
  const acts2 = walk(tree, byClass('hg-vcs-rdlg-acts'))[0];
  const body2 = walk(tree, byClass('hg-vcs-rdlg-body'))[0];
  assert.equal(acts2.props.dangerouslySetInnerHTML, acts1.props.dangerouslySetInnerHTML,
    '动作条 HTML 未变时对象引用必须不变（否则 React 19 会重写 innerHTML、换掉控制器捕获的节点）');
  assert.notEqual(body2.props.dangerouslySetInnerHTML, body1.props.dangerouslySetInnerHTML, '正文变了要换对象');
  assert.equal(acts2.props.dangerouslySetInnerHTML.__html, acts1.props.dangerouslySetInnerHTML.__html);
  // 动作条 HTML 真变了 → 换新对象
  dlg.set({ open: true, title: '分支', sub: 'R', bodyHtml: '<div>main</div>', actsHtml: '<input name="newbr"><button name="mkbr">新建</button>!' });
  tree = draw(root, view.VcsDialogs, props);
  const acts3 = walk(tree, byClass('hg-vcs-rdlg-acts'))[0];
  assert.notEqual(acts3.props.dangerouslySetInnerHTML, acts2.props.dangerouslySetInnerHTML, '动作条 HTML 变了要换新对象');
  assert.match(acts3.props.dangerouslySetInnerHTML.__html, /!$/);
  dlg.set({ open: false });
});

test('vcs-wiring：同一份 HTML 还喂给多个渲染点——提交确认弹窗 / 展开清单 / 确认框都按引用稳定', async () => {
  const view = await loadView();
  const mk = (snap) => ({ get: () => snap, subscribe: () => () => {} });
  // ---- 确认框：同一 bodyHtml 展开两次 → 引用不变；bodyHtml 变了才换新对象
  const cfmStore1 = mk({ open: true, title: '确认', bodyHtml: '<b>B</b>', buttons: [] });
  const dlgStore1 = mk({ open: false });
  const root = { el: {}, inst: new Map() };
  const p = { store: dlgStore1, cfm: cfmStore1, ctl: {} };
  let tree = draw(root, view.VcsDialogs, p);
  const c1 = walk(tree, byClass('hg-pre'))[0];
  assert.ok(c1 && c1.props.dangerouslySetInnerHTML, '确认框正文容器');
  tree = draw(root, view.VcsDialogs, p);
  const c2 = walk(tree, byClass('hg-pre'))[0];
  assert.equal(c2.props.dangerouslySetInnerHTML, c1.props.dangerouslySetInnerHTML, '同一段确认正文重渲染引用不变');
  cfmStore1.get = () => ({ open: true, title: '确认', bodyHtml: '<b>B2</b>', buttons: [] });
  tree = draw(root, view.VcsDialogs, p);
  const c3 = walk(tree, byClass('hg-pre'))[0];
  assert.notEqual(c3.props.dangerouslySetInnerHTML, c2.props.dangerouslySetInnerHTML, '确认正文变了要换新对象');

  // ---- 提交确认弹窗：listHtml / newHtml 各按自己的字符串稳定；只变 newHtml 不牵动 listHtml
  const commitSnap = { open: true, title: '提交 1 个文件（git）', listHtml: '<div class="l">a.js</div>', newHtml: '<div class="n">新文件</div>', msg: '' };
  const cStore = mk(commitSnap);
  const cRoot = { el: {}, inst: new Map() };
  const cp = { store: cStore, ctl: {} };
  let ct = draw(cRoot, view.VcsCommitModal, cp);
  const htmls = (t) => walk(t, (n) => n.props && n.props.dangerouslySetInnerHTML).map((n) => n.props.dangerouslySetInnerHTML);
  const h1 = htmls(ct);
  assert.equal(h1.length, 2, '提交弹窗两段 HTML 容器（改动清单 / 新文件提示）');
  ct = draw(cRoot, view.VcsCommitModal, cp);
  const h2 = htmls(ct);
  assert.equal(h2[0], h1[0], 'listHtml 未变 → 引用不变');
  assert.equal(h2[1], h1[1], 'newHtml 未变 → 引用不变');
  cStore.get = () => Object.assign({}, commitSnap, { newHtml: '<div class="n">新文件 +1</div>' });
  ct = draw(cRoot, view.VcsCommitModal, cp);
  const h3 = htmls(ct);
  assert.equal(h3[0], h2[0], '只变 newHtml 不牵动 listHtml');
  assert.notEqual(h3[1], h2[1], 'newHtml 变了要换新对象');
  assert.equal(h3[1].__html, '<div class="n">新文件 +1</div>');

  // ---- 展开清单（CfBlock）：同 html 引用稳定；on 从 false 切 true 才换
  const cbase = { roots: ['A'], root: 'A', busy: false, data: { vcs: 'git', tool: true, branch: 'main', files: [] },
    log: [{ rev: 'r1', short: 'r1', msg: 'm' }], total: 1, out: '', selSet: new Set(), selSize: 0,
    expSet: new Set(), cfHtml: { r1: '<div data-vcs-cfiles="r1">files</div>' }, showUnv: false, chgBusy: false };
  const pStore = mk(cbase);
  const pRoot = { el: {}, inst: new Map() };
  const pp = { store: pStore, ctl: {} };
  let pt = draw(pRoot, view.VcsPanel, pp);
  const cf = (t) => walk(t, byClass('hg-vcs-cfiles'))[0];
  const f1 = cf(pt);
  assert.ok(f1 && f1.props.dangerouslySetInnerHTML, '展开清单容器');
  pt = draw(pRoot, view.VcsPanel, pp);
  const f2 = cf(pt);
  assert.equal(f2.props.dangerouslySetInnerHTML, f1.props.dangerouslySetInnerHTML, '展开清单 HTML 未变 → 引用不变');
  pStore.get = () => Object.assign({}, cbase, { expSet: new Set(['r1']) });
  pt = draw(pRoot, view.VcsPanel, pp);
  const f3 = cf(pt);
  assert.notEqual(f3.props.dangerouslySetInnerHTML, f2.props.dangerouslySetInnerHTML, '展开后清单 HTML 才有内容——换新对象');
  assert.equal(f3.props.dangerouslySetInnerHTML.__html, cbase.cfHtml.r1);
});

test('vcs-wiring：图标（Icon）在面板重渲染时对象引用不变；变异体（每次新建对象）必红', async () => {
  const view = await loadView();
  const state = await import('../../web/js/vcs/vcs-state.js');
  const base = { roots: ['A'], root: 'A', busy: false, data: { vcs: 'git', tool: true, branch: 'main', files: [] },
    log: null, total: undefined, out: '', selSet: new Set(), selSize: 0, expSet: new Set(), cfh: {}, cfHtml: {}, showUnv: false, chgBusy: false };
  const store = { get: () => base, subscribe: () => () => {} };
  const root = { el: {}, inst: new Map() };
  let tree = draw(root, view.VcsPanel, { store, ctl: {} });
  const icons1 = walk(tree, (n) => n.props && n.props.dangerouslySetInnerHTML && n.type === 'span');
  assert.ok(icons1.length, '面板里有图标');
  const ref1 = icons1.map((n) => n.props.dangerouslySetInnerHTML);
  tree = draw(root, view.VcsPanel, { store, ctl: {} });
  const icons2 = walk(tree, (n) => n.props && n.props.dangerouslySetInnerHTML && n.type === 'span');
  assert.equal(icons2.length, icons1.length);
  icons2.forEach((n, i) => assert.equal(n.props.dangerouslySetInnerHTML, ref1[i], '图标对象引用在重渲染时不变'));
  void state;

  // 对照：把 useHtml 改回每次新建对象 → 引用必变（证明上面的断言真的能报）
  const bad = await loadView((src) => {
    const re = /function useHtml\(html\) \{[\s\S]*?\n\}/;
    assert.match(src, re, '找不到 useHtml');
    return src.replace(re, 'function useHtml(html) { return { __html: html || "" }; }');
  });
  const badRoot = { el: {}, inst: new Map() };
  const badStore = { get: () => base, subscribe: () => () => {} };
  const b1 = walk(draw(badRoot, bad.VcsPanel, { store: badStore, ctl: {} }), (n) => n.type === 'span' && n.props && n.props.dangerouslySetInnerHTML).map((n) => n.props.dangerouslySetInnerHTML);
  const b2 = walk(draw(badRoot, bad.VcsPanel, { store: badStore, ctl: {} }), (n) => n.type === 'span' && n.props && n.props.dangerouslySetInnerHTML).map((n) => n.props.dangerouslySetInnerHTML);
  assert.ok(b1.length > 0);
  assert.notEqual(b2[0], b1[0], '变异体：每次新建对象，引用不等');
});
