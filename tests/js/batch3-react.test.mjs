// 侧栏 / 文件树 / 文件操作层 / 日志库弹窗 / 感知面板的自测：五个模块（term/sense-panel、editor/logs-modal、term/sidebar、
// editor/file-tree、editor/tree-fileops）的转译产物在 node 里的装配、组件结构与事件接线。
// 宿主（core/util、core/tabs 等）换成只记调用的替身；React 的 jsx-runtime / hooks 换成最小桩，
// 组件以「展开函数树」的方式直接量输出与 handler——不跑 React 调度。
// 要量「渲染成什么 HTML」的用例（删除弹窗结构）用 vendor 里的真 React 渲染成静态 HTML。
// 行为层的旧用例（guard-wiring 的过期保护、tab-signal 的关闭链、guard-editor 的定位）仍在各自文件里。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const render = await serverRenderer();

// ---- 宿主替身：只记调用、给 DOM 假节点 ----
const LOG = 'globalThis.__b3Log = globalThis.__b3Log || {};\n';
const MK = `
function mkEl(id) {
  return { id: id || '', className: '', style: {}, dataset: {}, children: [], removed: 0, value: '',
    classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); },
      toggle(c, on) { if (on === undefined) on = !this._s.has(c); on ? this._s.add(c) : this._s.delete(c); return on; },
      contains(c) { return this._s.has(c); } },
    addEventListener() {}, removeEventListener() {}, appendChild(c) { this.children.push(c); },
    insertBefore(c) { this.children.unshift(c); }, remove() { this.removed++; },
    querySelector() { return null; }, querySelectorAll() { return []; }, closest() { return null; },
    getBoundingClientRect() { return { x: 0, y: 0, width: 0, height: 0 }; },
    focus() {}, select() {}, click() {},
    set innerHTML(v) { this._html = v; }, get innerHTML() { return this._html || ''; },
    set textContent(v) { this._t = v; }, get textContent() { return this._t || ''; } };
}
`;

const stubBase = LOG + MK + `
export const connections = (globalThis.__b3Conn = globalThis.__b3Conn || {});
export const activePortId = null;
export const termArea = mkEl('termArea');
export const portList = new Proxy({}, { get: (_t, k) => { const el = globalThis.__b3Els && globalThis.__b3Els.portList; const v = el ? el[k] : undefined; return typeof v === 'function' ? v.bind(el) : v; } });
export const $ = (id) => (globalThis.__b3Els[id] = globalThis.__b3Els[id] || globalThis.__b3Doc.getElementById(id));
export function esc(s) { return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;'); }
export function showBanner(t) { (globalThis.__b3Log.banners = globalThis.__b3Log.banners || []).push(String(t)); }
export function sortKeyFn(a) { return (globalThis.__b3Sort || (() => [9, a]))(a); }
export function set_activePortId(v) { (globalThis.__b3Log.active = globalThis.__b3Log.active || []).push(v); }
export function notifyTask() { return 1; }
export function notifyTaskDone() {}
export function notifyPop() {}
export function _HK() { return 0; }
export function hkMatch() { return false; }
`;

function installDoc() {
  const els = {};
  const mk = (id) => {
    const e = { id, className: '', style: {}, dataset: {}, children: [], removed: 0, hidden: false, value: '',
      classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); },
        toggle(c, on) { if (on === undefined) on = !this._s.has(c); on ? this._s.add(c) : this._s.delete(c); return on; },
        contains(c) { return this._s.has(c); } },
      addEventListener() {}, removeEventListener() {}, appendChild(c) { this.children.push(c); },
      insertBefore(c) { this.children.unshift(c); }, remove() { this.removed++; },
      querySelector() { return null; }, querySelectorAll() { return []; }, closest() { return null; },
      getBoundingClientRect() { return { x: 0, y: 0, width: 0, height: 0 }; },
      focus() {}, select() {}, click() {},
      set innerHTML(v) { this._html = v; }, get innerHTML() { return this._html || ''; },
      set textContent(v) { this._t = v; }, get textContent() { return this._t || ''; } };
    e.clientHeight = 0; e.scrollTop = 0; e.scrollHeight = 0;
    return e;
  };
  const doc = {
    getElementById: (id) => els[id] || (els[id] = mk(id)),
    createElement: () => mk(''),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {}, removeEventListener() {},
    documentElement: { toggleAttribute() {} },
    body: { classList: { add() {}, remove() {}, toggle() {}, contains: () => false }, appendChild() {} },
    hidden: false,
  };
  globalThis.__b3Els = els;
  globalThis.__b3Doc = doc;
  return doc;
}

function setDoc() {
  const doc = installDoc();
  globalThis.document = doc;
  return doc;
}
function clearConn() {
  const c = globalThis.__b3Conn || {};
  for (const k of Object.keys(c)) delete c[k];
}

globalThis.__b3Conn = globalThis.__b3Conn || {};
setDoc();
globalThis.window = globalThis.window || { console, pywebview: null, addEventListener() {}, removeEventListener() {} };
globalThis.localStorage = { _m: {}, getItem(k) { return this._m[k] ?? null; }, setItem(k, v) { this._m[k] = String(v); } };
globalThis.CSS = globalThis.CSS || { escape: (s) => String(s).replace(/["\\]/g, '\\$&') };
// Node 24 的 navigator 是只读 getter：不覆盖，只在缺 clipboard 时补上（复制路径那几处不测写剪贴板）
if (!globalThis.navigator || !globalThis.navigator.clipboard) {
  try { Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText() {} } }, configurable: true }); } catch (_) {}
}

stubWeb('core/util.js', stubBase);
stubWeb('core/tabs.js', LOG + `
export function editorStatText() { return 0; }
export function pathTail(p) { return String(p); }
export function removeConn(c) { delete globalThis.__b3Conn[c.portId]; }
export function runTabDisposed(conn) { (globalThis.__b3Log.disposed = globalThis.__b3Log.disposed || []).push(conn && conn.portId); }
export function setDefaultTabGroupClose(fn) { (globalThis.__b3Log.groupClose = globalThis.__b3Log.groupClose || []).push(fn); }
export function setPathTail(fn) { (globalThis.__b3Log.pathTail = globalThis.__b3Log.pathTail || []).push(fn); }
export function switchTab(pid) { (globalThis.__b3Log.switched = globalThis.__b3Log.switched || []).push(pid); }
export function tabClose(pid) { (globalThis.__b3Log.closed = globalThis.__b3Log.closed || []).push(pid); }
export function tabKindSpec() { return null; }
export function takeTabBack() { return null; }
`);
stubWeb('core/file-open.js', LOG + `
export function openRecent(it) { (globalThis.__b3Log.recentOpen = globalThis.__b3Log.recentOpen || []).push(it); }
export function smartOpen(p, mode) { (globalThis.__b3Log.smart = globalThis.__b3Log.smart || []).push([p, mode]); }
`);
stubWeb('core/ctx-menu.js', LOG + `
export function buildCtxMenu(x, y, items) { (globalThis.__b3Log.ctx = globalThis.__b3Log.ctx || []).push(items.map(i => i.label || '-')); }
`);
stubWeb('core/sense.js', LOG + `
const st = { lines: [] };
globalThis.__b3Sense = st;
export function onSenseLine(fn) { (globalThis.__b3Log.senseSub = globalThis.__b3Log.senseSub || []).push(fn); }
export function senseLines() { return st.lines; }
`);
stubWeb('term/replay.js', LOG + `export function openReplay(name) { (globalThis.__b3Log.replay = globalThis.__b3Log.replay || []).push(name); }`);
stubWeb('editor/log-viewer.js', LOG + `export function buildLogViewer(name) { (globalThis.__b3Log.viewer = globalThis.__b3Log.viewer || []).push(name); }`);
stubWeb('term/terminal-core.js', LOG + `export function buildTerminal() { return { tab: mkEl(), wrap: mkEl() }; }\nexport function triggerReconnect() {}\nexport function closeTermStreamIfIdle() {}`);
stubWeb('term/history.js', LOG + `export function jumpToBottom() {}`);
stubWeb('editor/file-icons.js', LOG + `export function dirIconHtml() { return '<i-dir>'; }\nexport function fileIconHtml(n) { return '<i>' + n + '</i>'; }`);
stubWeb('editor/diff-viewer.js', LOG + `export function _diffCtxNameOf(p) { return p; }\nexport function diffPickA() { return ''; }\nexport function diffPickCompare() {}\nexport function diffPickSetA() {}`);
stubWeb('editor/nav.js', LOG + `export const NavJump = {};`);
stubWeb('editor/tree-search.js', LOG + `export function tsSearchIn() {}`);

// ---- React 桩：jsx-runtime 产出元素描述；hooks 最小实现（订阅在展开时读当前快照，并记下订阅与
// effect，供 rerender / runEffects 在仓库变化后按新快照重画） ----
/** 加载一个转译产物。opt.realReact：jsx-runtime 与 hooks 用真的（元素交给 renderToStaticMarkup 量结构），
 *  只把 createRoot / flushSync 换成不碰 DOM 的；opt.mutate(src)：对照用——返回改坏的源码，不落盘。 */
function loadStub(modPath, opt = {}) {
  const mk = 'data:text/javascript,' + encodeURIComponent(
    'export function jsx(type, props, key) { return { type, props: props || {}, key, __seq: (globalThis.__b3Seq = (globalThis.__b3Seq || 0) + 1) }; }\n'
    + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
  const reactStub = 'data:text/javascript,' + encodeURIComponent(
    'export function useRef(v) { const h = globalThis.__b3H; if (!h) return { current: v };'
    + ' const i = globalThis.__b3C++; if (!(i in h)) h[i] = { current: v }; return h[i]; }\n'
    + 'export function useState(v) { const h = globalThis.__b3H; if (!h) return [v, () => {}];'
    + ' const i = globalThis.__b3C++; if (!(i in h)) h[i] = v; return [h[i], () => {}]; }\n'
    + 'export function useSyncExternalStore(sub, get, gs) { if (globalThis.__b3Subs) globalThis.__b3Subs.push(sub); return (gs || get)(); }\n'
    + 'export function useEffect(fn, deps) { if (globalThis.__b3Fx) globalThis.__b3Fx.push([fn, deps]); }\n'
    + 'export function useLayoutEffect(fn, deps) { if (globalThis.__b3Fx) globalThis.__b3Fx.push([fn, deps]); }\n'
    + 'export function createContext(v) { return { _v: v }; }');
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { const r = { el, renders: [], unmounted: 0, comp: null, props: null, subs: [], fx: [],'
    + ' render(n) { this.renders.push(n); this.comp = n.type; this.props = n.props; }, unmount() { this.unmounted++; } };'
    + ' (globalThis.__b3Roots = globalThis.__b3Roots || []).push(r); return r; }');
  const flushStub = 'data:text/javascript,' + encodeURIComponent('export function flushSync(fn) { fn(); }');
  let src = read(modPath);
  if (opt.mutate) {
    const bad = opt.mutate(src);
    assert.notEqual(bad, src, '变异没有命中：' + modPath);
    src = bad;
  }
  src = src.replace('"react-dom/client"', JSON.stringify(rootMod));
  if (opt.realReact) src = src.replace('"react-dom"', JSON.stringify(flushStub));
  else src = src.replace('"react/jsx-runtime"', JSON.stringify(mk)).replace('"react"', JSON.stringify(reactStub));
  return loadSource(src + '\n// ' + Math.random(), modPath);
}

/** 按根上记下的组件与 props 重新展开：subs 收本轮订阅，fx 收本轮登记的 effect。
 *  组件实例（连同它的 hook 槽）按「位置 + 类型 + key」持久在根上：同位置同类型同 key 才复用，key 变了就是
 *  新实例、hook 从初值重来——React 也是按这个决定复用还是重新挂载的。 */
function rerender(root) {
  globalThis.__b3Subs = [];
  globalThis.__b3Fx = [];
  root.inst = root.inst || new Map();
  let out;
  try { out = expand({ type: root.comp, props: root.props }, '', root.inst); }
  finally { globalThis.__b3H = undefined; globalThis.__b3C = 0; }
  root.subs = globalThis.__b3Subs;
  root.fx = globalThis.__b3Fx;
  return out;
}
function runEffects(root) {
  for (const [fn] of root.fx) fn();
}

/** 展开函数组件（jsx 桩只产出元素描述，不跑 React 调度），得到最终宿主元素树。
 *  inst 是组件实例表（位置 + 类型 + key → { hooks }）；不传就每次都是新的，等于全部重新挂载。 */
function expand(node, at = '', inst = new Map()) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map((n, i) => expand(n, at + '/' + i, inst));
  if (typeof node.type === 'function') {
    const here = at + '<' + (node.type.name || '') + '#' + (node.key === undefined ? '' : 'k' + node.key) + '>';
    const slot = inst.get(here) || { hooks: [] };
    inst.set(here, slot);
    globalThis.__b3H = slot.hooks;
    globalThis.__b3C = 0;
    let out;
    try { out = expand(node.type(node.props), here, inst); }
    finally { globalThis.__b3H = undefined; globalThis.__b3C = 0; }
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
const byClass = (c) => (n) => typeof n.props.className === 'string' && n.props.className.split(/\s+/).includes(c);
const byTag = (t) => (n) => n.type === t;
const byId = (id) => (n) => n.props.id === id;
const flush = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };

// ============================================================
// 一、sense-panel
// ============================================================

async function loadSense() {
  globalThis.__b3Roots = [];
  globalThis.__b3Log = {};
  setDoc();
  if (globalThis.__b3Sense) globalThis.__b3Sense.lines.length = 0;   // mount 时 renderSense 会读现值
  const mod = await loadStub('term/sense-panel.js');
  return mod;
}

test('感知面板 · 装配：两个容器各挂一个根，订阅了感知流，新行到达写仓库（新数组）', async () => {
  const mod = await loadSense();
  globalThis.__b3Sense.lines.length = 0;
  assert.equal(globalThis.__b3Roots.length, 2, '两个根：#senseFilter / #senseList');
  assert.deepEqual(globalThis.__b3Roots.map(r => r.el.id).sort(), ['senseFilter', 'senseList']);
  assert.equal(globalThis.__b3Log.senseSub.length, 1, '订阅了感知流');
  globalThis.__b3Sense.lines.push({ port: 'COM1', text: 'hello error' });
  globalThis.__b3Log.senseSub[0]();
  assert.equal(mod.kwClassOf('ERROR failed'), 'kw-error');
  assert.equal(mod.kwClassOf('warn timeout'), 'kw-warning');
  assert.equal(mod.kwClassOf('info ready'), 'kw-info');
  assert.equal(mod.kwClassOf('nothing'), '');
});

test('感知面板 · 组件结构：chip 带 active 与 data-port；行带类名与端口标记、文本截断 200', async () => {
  await loadSense();
  globalThis.__b3Sense.lines.length = 0;
  const Chips = globalThis.__b3Roots[0].renders[0];
  const Lines = globalThis.__b3Roots[1].renders[0];
  // 空态：只有「全部」一个 chip
  let chips = walk(expand(Chips), byClass('chip'));
  assert.deepEqual(chips.map(c => c.props.children), ['全部']);
  assert.ok(chips[0].props.className.includes('active'));
  // 造两行
  globalThis.__b3Sense.lines.push({ port: 'COM1', text: 'x'.repeat(250) + ' error boom' });
  globalThis.__b3Sense.lines.push({ port: 'COM2', text: 'plain' });
  globalThis.__b3Log.senseSub[0]();
  chips = walk(expand(Chips), byClass('chip'));
  assert.deepEqual(chips.map(c => c.props.children), ['全部', 'COM1', 'COM2']);
  const rows = walk(expand(Lines), byClass('sense-line'));
  assert.equal(rows.length, 2);
  assert.ok(rows[0].props.className.includes('kw-error'), '首行带错误级别');
  assert.equal(rows[0].props.children[1].length, 200, '文本截断 200');
  assert.equal(JSON.stringify(rows[0].props.children[0]).includes('COM1'), true, '带端口标记');
  assert.equal(rows[1].props.className, 'sense-line', '普通行没有级别类（首尾无多余空格）');
});

test('感知面板 · 事件：点 chip 筛端口、点行切到该端口标签（不在连接表就不切）', async () => {
  clearConn();
  await loadSense();
  globalThis.__b3Sense.lines.length = 0;
  const Chips = globalThis.__b3Roots[0].renders[0];
  const Lines = globalThis.__b3Roots[1].renders[0];
  globalThis.__b3Sense.lines.push({ port: 'COM1', text: 'a' }, { port: 'COM2', text: 'b' });
  globalThis.__b3Log.senseSub[0]();
  walk(expand(Chips), byClass('chip')).find(c => c.props.children === 'COM1').props.onClick();
  const rows1 = walk(expand(Lines), byClass('sense-line'));
  assert.ok(rows1.length === 1 && rows1[0].props['data-port'] === 'COM1', '只剩 COM1 的行');
  globalThis.__b3Conn.COM1 = { portId: 'COM1' };
  rows1[0].props.onClick();
  assert.deepEqual(globalThis.__b3Log.switched, ['COM1']);
  delete globalThis.__b3Conn.COM1;
  rows1[0].props.onClick();
  assert.equal((globalThis.__b3Log.switched || []).length, 1, '没有该连接不切');
});

// ============================================================
// 二、logs-modal
// ============================================================

async function loadLogsModal(routes) {
  globalThis.__b3Roots = [];
  globalThis.__b3Log = {};
  setDoc();
  globalThis.__b3Els = globalThis.__b3Els || {};
  const oldFetch = globalThis.fetch;
  globalThis.fetch = (url) => {
    const u = String(url);
    for (const k of Object.keys(routes || {})) {
      if (u.includes(k)) return Promise.resolve({ json: async () => routes[k] });
    }
    return Promise.resolve({ json: async () => ({ ok: true }) });
  };
  try {
    const mod = await loadStub('editor/logs-modal.js');
    return { mod, els: globalThis.__b3Els, roots: globalThis.__b3Roots, restore: () => { globalThis.fetch = oldFetch; } };
  } catch (e) { globalThis.fetch = oldFetch; throw e; }
}

test('日志库 · 装配：列表根挂上 #logsList，目录栏/排序/关闭按钮接线', async () => {
  const r = await loadLogsModal();
  try {
    assert.equal(r.roots.length, 1);
    assert.equal(r.roots[0].el.id, 'logsList');
    assert.equal(typeof r.els.btnLogs.onclick, 'function');
    assert.equal(typeof r.els.logsClose.onclick, 'function');
    assert.equal(typeof r.els.logsSort.onchange, 'function');
    assert.equal(typeof r.els.btnLogDirApply.onclick, 'function');
    assert.equal(typeof r.els.btnLogDirReset.onclick, 'function');
  } finally { r.restore(); }
});

test('日志库 · 列表：正常条目（.item + 三个 act-btn 的 data-*）、空库提示、失败提示', async () => {
  let r = await loadLogsModal({
    '/api/log_dir': { ok: true, dir: 'D:\\logs' },
    '/api/logs': { ok: true, dir: 'D:\\logs', logs: [{ name: 'a.log', mtime: 1765760000, size: 4300 }] },
  });
  try {
    await r.els.btnLogs.onclick();
    const tree = expand(r.roots[0].renders[0]);
    const rows = walk(tree, byClass('item'));
    assert.equal(rows.length, 1);
    const row = rows[0];
    assert.equal(walk(row, (n) => n.props['data-view'] === 'a.log').length, 1);
    assert.equal(walk(row, (n) => n.props['data-open'] === 'a.log').length, 1);
    assert.equal(walk(row, (n) => n.props['data-replay'] === 'a.log').length, 1);
    const txt = JSON.stringify(row);
    assert.ok(txt.includes('a.log') && txt.includes('KB'), '有文件名与大小');
    assert.equal(r.els.logsModal.classList.contains('show'), true, '点开弹窗加 show');
  } finally { r.restore(); }

  r = await loadLogsModal({
    '/api/log_dir': { ok: true, dir: 'D:\\logs' },
    '/api/logs': { ok: true, dir: 'D:\\logs', logs: [] },
  });
  try {
    await r.els.btnLogs.onclick();
    const tree = expand(r.roots[0].renders[0]);
    assert.ok(JSON.stringify(tree).includes('暂无日志'));
  } finally { r.restore(); }

  r = await loadLogsModal({ '/api/log_dir': { ok: true, dir: 'D:\\logs' } });
  globalThis.fetch = () => Promise.reject(new Error('net'));
  try {
    await r.els.btnLogs.onclick();
    const tree = expand(r.roots[0].renders[0]);
    assert.equal(tree, '加载失败');
  } finally { r.restore(); }
});

test('日志库 · 事件：点打开调 buildLogViewer 并关弹窗；点回放调 openReplay；点定位调 open_log_file', async () => {
  const posts = [];
  const r = await loadLogsModal({
    '/api/log_dir': { ok: true, dir: 'D:\\logs' },
    '/api/logs': { ok: true, dir: 'D:\\logs', logs: [{ name: 'a.log', mtime: 0, size: 1 }] },
  });
  const oldFetch = globalThis.fetch;
  globalThis.fetch = (url, o) => { posts.push(String(url)); return oldFetch(url, o); };
  try {
    await r.els.btnLogs.onclick();
    let tree = expand(r.roots[0].renders[0]);
    walk(tree, (n) => n.props['data-view'] === 'a.log')[0].props.onClick({ stopPropagation() {} });
    assert.deepEqual(globalThis.__b3Log.viewer, ['a.log']);
    assert.equal(r.els.logsModal.classList.contains('show'), false, '打开查看器就关弹窗');
    tree = expand(r.roots[0].renders[0]);
    walk(tree, (n) => n.props['data-replay'] === 'a.log')[0].props.onClick({ stopPropagation() {} });
    assert.deepEqual(globalThis.__b3Log.replay, ['a.log']);
    tree = expand(r.roots[0].renders[0]);
    walk(tree, (n) => n.props['data-open'] === 'a.log')[0].props.onClick({ stopPropagation() {} });
    await flush();
    assert.ok(posts.some(u => u.includes('/api/open_log_file')), '定位走 open_log_file');
  } finally { globalThis.fetch = oldFetch; r.restore(); }
});

// ============================================================
// 三、sidebar 两个列表
// ============================================================

async function loadSidebar(routes) {
  globalThis.__b3Roots = [];
  globalThis.__b3Log = {};
  setDoc();
  clearConn();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = (url) => {
    const u = String(url);
    for (const k of Object.keys(routes || {})) {
      if (u.includes(k)) return Promise.resolve({ json: async () => routes[k] });
    }
    return Promise.resolve({ json: async () => ({ ok: true }) });
  };
  try {
    const mod = await loadStub('term/sidebar.js');
    return { mod, roots: globalThis.__b3Roots, els: globalThis.__b3Els, restore: () => { globalThis.fetch = oldFetch; } };
  } catch (e) { globalThis.fetch = oldFetch; throw e; }
}

test('侧栏 · 装配：两个列表各一个根，#portList/#recentList；默认关闭分派登记在册', async () => {
  const r = await loadSidebar();
  try {
    assert.equal(r.roots.length, 2);
    assert.deepEqual(r.roots.map(x => x.el.id).sort(), ['portList', 'recentList']);
    assert.equal(typeof (globalThis.__b3Log.groupClose || [])[0], 'function', 'setDefaultTabGroupClose 登记了');
  } finally { r.restore(); }
});

test('侧栏 · 已打开列表：空态引导；refreshSidebar 产出行快照（dirty 名字带 *、行数在 desc 里、关闭去向）', async () => {
  const r = await loadSidebar();
  try {
    const el = r.roots.find(x => x.el.id === 'portList').renders[0];
    let tree = expand(el);
    assert.equal(walk(tree, byClass('empty-state')).length, 1, '空态引导');
    const fakeTab = { remove() {} }, fakeWrap = { remove() {} };
    globalThis.__b3Conn.COM1 = { portId: 'COM1', meta: { kind: 'serial', baud: 115200, label: 'COM1' },
      term: { buffer: { active: { length: 12 } }, dispose() {} }, tab: fakeTab, wrap: fakeWrap };
    globalThis.__b3Conn['edit:a.c'] = { portId: 'edit:a.c', meta: { kind: 'editor', label: 'a.c' }, dirty: true, extPath: 'D:\\p\\a.c' };
    r.mod.refreshSidebar();
    tree = expand(el);
    const items = walk(tree, byClass('port-item'));
    assert.equal(items.length, 2);
    const ed = items.find(i => i.props['data-port-id'] === 'edit:a.c');
    assert.ok(ed.props.className.includes('dirty'));
    assert.ok(JSON.stringify(ed).includes('*a.c'), 'dirty 名字带 *');
    assert.ok(JSON.stringify(ed).includes('data-rows'), 'desc 里带行数 span');
    const com = items.find(i => i.props['data-port-id'] === 'COM1');
    assert.ok(JSON.stringify(com).includes('115200'), '串口 desc 带波特率');
    assert.equal(walk(com, (n) => n.props['data-close'] === 'COM1').length, 1, '有断开按钮');
    // 行点击分派：点行身 → switchTab；点关闭按钮 → viaTab ? tabClose : closeConnection
    const calls = [];
    const oldFetch = globalThis.fetch;
    globalThis.fetch = (url) => { calls.push(String(url)); return oldFetch(url); };
    try {
      items.find(i => i.props['data-port-id'] === 'edit:a.c').props.onClick({ target: { dataset: {} } });
      assert.deepEqual(globalThis.__b3Log.switched, ['edit:a.c'], '点行身切到该 tab');
      // 编辑器行：viaTab=true → tabClose（不走 closeConnection 的 /api/disconnect）
      ed.props.onClick({ target: { dataset: { close: 'edit:a.c' } }, stopPropagation() {} });
      assert.deepEqual(globalThis.__b3Log.closed, ['edit:a.c'], '编辑器行关闭走 tabClose');
      assert.equal(calls.length, 0, 'viaTab 行不发 /api/disconnect');
      // 串口行：viaTab=false → closeConnection（发 /api/disconnect 并 removeConn 出册）
      com.props.onClick({ target: { dataset: { close: 'COM1' } }, stopPropagation() {} });
      assert.ok(calls.some(u => u.includes('/api/disconnect')), '串口行关闭走 closeConnection');
      assert.equal(globalThis.__b3Conn.COM1, undefined, '连接已出册');
    } finally { globalThis.fetch = oldFetch; }
  } finally { r.restore(); }
});

test('侧栏 · 最近列表：renderRecentList 快照（置顶区、分组头、data-del、悬停提示），claude 条目被丢', async () => {
  const r = await loadSidebar({ '/api/recent': { ok: true, recent: [
    { type: 'serial', label: 'COM1 @115200', pin: true, key: 'serial:COM1' },
    { type: 'ssh', label: 'me@h:22', key: 'ssh:h' },
    { type: 'claude', label: '旧会话' },
  ] } });
  try {
    await r.mod.loadRecentList();
    const el = r.roots.find(x => x.el.id === 'recentList').renders[0];
    const tree = expand(el);
    const items = walk(tree, byClass('recent-item'));
    assert.equal(items.length, 2, 'claude 条目被丢掉');
    assert.ok(items[0].props.className.includes('pinned'));
    assert.ok(JSON.stringify(items[0]).includes('data-del'), '有移除按钮');
    assert.ok(JSON.stringify(items[0]).includes('串口 · COM1 @115200（点击快速打开）'));
    const heads = walk(tree, (n) => typeof n.props.className === 'string' && n.props.className.includes('recent-group-head'));
    assert.ok(heads.length >= 2, '置顶头 + SSH 头');
    // 点非固定区项 → openRecentItem → type === 'ssh' 走 connectSSH（fetch /api/connect）
    const ssh = items.find(i => (i.props.className || '').includes('t-ssh'));
    assert.ok(ssh, '有 ssh 条目');
    const posts = [];
    const restores = [];
    const oldFetch = globalThis.fetch;
    globalThis.fetch = (url, o) => { posts.push([String(url), o && o.body]); return oldFetch(url, o); };
    const oldSetTimeout = globalThis.setTimeout;
    globalThis.setTimeout = (fn) => { restores.push(fn); return 0; };
    try {
      ssh.props.onClick({ target: { dataset: {} } });
      await new Promise((r) => setImmediate(r));
      const hit = posts.find(p => p[0].includes('/api/connect'));
      assert.ok(hit, '点 ssh 条目走 /api/connect');
      assert.ok(String(hit[1]).includes('"kind":"ssh"'), 'SSH 连接请求');
      // 点移除按钮（button 冒泡到行 div 的 onClick，e.target.dataset.del 有值）→ removeRecentItem → POST /api/recent {replace}
      items[0].props.onClick({ target: { dataset: { del: '0' } }, stopPropagation() {} });
      await new Promise((r) => setImmediate(r));
      assert.ok(posts.some(p => p[0].includes('/api/recent') && String(p[1]).includes('replace')), '点移除按钮走 /api/recent replace');
    } finally { globalThis.fetch = oldFetch; globalThis.setTimeout = oldSetTimeout; }
  } finally { r.restore(); }
});

// ============================================================
// 四、file-tree
// ============================================================

async function loadTree(opt = {}) {
  globalThis.__b3Roots = [];
  globalThis.__b3Log = {};
  clearConn();
  const doc = setDoc();
  doc.getElementById('treeRoots').clientHeight = 300;
  doc.getElementById('treeRoots').scrollTop = 0;
  const oldFetch = globalThis.fetch;
  globalThis.fetch = (url) => {
    const u = String(url);
    if (u.includes('/api/tree/roots')) return Promise.resolve({ json: async () => ({ ok: true, roots: ['D:\\proj'] }) });
    if (u.includes('/api/tree/list')) return Promise.resolve({ json: async () => ({ ok: true, entries: [
      { dir: true, name: 'src', path: 'D:\\proj\\src' },
      { dir: false, name: 'a.py', path: 'D:\\proj\\a.py' },
      { dir: false, name: 'b.py', path: 'D:\\proj\\b.py' },
    ], truncated: 0 }) });
    return Promise.resolve({ json: async () => ({ ok: true }) });
  };
  try {
    const mod = await loadStub('editor/file-tree.js', opt);
    await flush();
    return { mod, roots: globalThis.__b3Roots, restore: () => { globalThis.fetch = oldFetch; } };
  } catch (e) { globalThis.fetch = oldFetch; throw e; }
}

test('文件树 · 装配：根挂 #treeRoots、refreshTree 拉根写入 _TV、组件树出根行（root-wrap + root-path + root-x + sizer）', async () => {
  const r = await loadTree();
  try {
    assert.equal(r.roots.length, 1);
    assert.equal(r.roots[0].el.id, 'treeRoots');
    assert.deepEqual(r.mod._TV.roots.map(x => x.path), ['D:\\proj']);
    assert.equal(r.mod._TV.rows.length, 1);
    assert.equal(r.mod._TV.rows[0].t, 'root');
    const tree = expand(r.roots[0].renders[0]);
    const wrap = walk(tree, byClass('tree-root-wrap'));
    assert.equal(wrap.length, 1);
    assert.equal(wrap[0].props['data-path'], 'D:\\proj');
    assert.equal(walk(tree, byClass('tree-root-path')).length, 1);
    assert.equal(walk(tree, byClass('root-x')).length, 1);
    assert.equal(walk(tree, byClass('tree-sizer')).length, 1, '有 sizer');
  } finally { r.restore(); }
});

test('文件树 · 展开：_tvExpand 拉一层写入 cache/rows，箭头转 90°、行带 data-dir 与缩进、active 行高亮', async () => {
  const r = await loadTree();
  try {
    await r.mod._tvExpand('D:\\proj');
    const rows = r.mod._TV.rows;
    assert.equal(rows.length, 4, '根 + src + a.py + b.py');
    assert.deepEqual(rows.map(x => x.t), ['root', 'dir', 'file', 'file']);
    assert.deepEqual(rows.map(x => x.depth), [0, 1, 1, 1]);
    r.mod._TV.active = 'D:\\proj\\a.py';
    r.mod._tvPaint();
    const tree = expand(r.roots[0].renders[0]);
    const srcRow = walk(tree, (n) => typeof n.props.className === 'string' && n.props.className.includes('tree-row') && n.props['data-path'] === 'D:\\proj\\src');
    assert.equal(srcRow.length, 1);
    assert.equal(srcRow[0].props['data-dir'], '1');
    assert.equal(srcRow[0].props['data-depth'], 1);
    const arrow = srcRow[0].props.children[0];
    assert.ok(!arrow.props.style, '没展开的目录箭头不旋转');
    const rootHead = walk(tree, (n) => typeof n.props.className === 'string'
      && n.props.className.split(/\s+/).includes('tree-root-head') && n.props.className.split(/\s+/).includes('tree-row'))[0];
    assert.ok(rootHead, '有根行头');
    const rootArrow = rootHead.props.children[0];
    assert.ok(rootArrow.props.style && String(rootArrow.props.style.transform).includes('90deg'), '展开的根箭头旋转');
    const activeRows = walk(tree, (n) => typeof n.props.className === 'string' && n.props.className.includes('active'));
    assert.ok(activeRows.some(n => n.props['data-path'] === 'D:\\proj\\a.py'), '高亮在 active 行');
  } finally { r.restore(); }
});

test('文件树 · 窗口：展开 4 行时窗口内 4 行；200 行时只渲染可见区间', async () => {
  const r = await loadTree();
  try {
    await r.mod._tvExpand('D:\\proj');
    r.mod._tvPaint();
    const countRows = (t) => walk(t, (n) => typeof n.props.className === 'string'
      && n.props.className.split(/\s+/).includes('tree-row')).length;
    assert.equal(countRows(expand(r.roots[0].renders[0])), 4, '4 行全在窗口中（根 + 3 项）');
    // 造大量行：直接塞 rows（验窗口裁剪，不依赖 fetch）
    const many = r.mod._TV.rows.slice();
    for (let i = 0; i < 200; i++) many.push({ t: 'file', path: 'D:\\proj\\f' + i, name: 'f' + i, dir: false, depth: 1, open: false });
    r.mod._TV.rows = many;
    r.mod._TV.tops = many.map((_, i) => i * 22);
    r.mod._TV.totalH = many.length * 22;
    r.mod._tvPaint();
    const n = countRows(expand(r.roots[0].renders[0]));
    assert.ok(n < many.length / 2, '只渲染可见区间（' + n + ' / ' + many.length + '）');
    assert.ok(n > 4, '可见区间至少包含视口内的行');
  } finally { r.restore(); }
});

test('文件树 · 内联输入：treeInlineInput 写仓库、树里出现 input；关掉后没有 input；spec 每次换 id', async () => {
  const r = await loadTree();
  try {
    r.mod.treeInlineInput({ top: 10, pad: 20, height: 20, placeholder: 'p', initial: 'x', onDone() {} });
    r.mod.treeInlineInput({ top: 10, pad: 20, height: 20, placeholder: 'p', initial: 'y', onDone() {} });
    r.mod._tvPaint();
    const tree = expand(r.roots[0].renders[0]);
    const inp = walk(tree, byTag('input'));
    assert.equal(inp.length, 1, '树里出现一个内联输入框');
    assert.equal(inp[0].props.placeholder, 'p');
    assert.equal(inp[0].props.value, 'y');
    r.mod.treeInlineInput(null);
    r.mod._tvPaint();
    const tree2 = expand(r.roots[0].renders[0]);
    assert.equal(walk(tree2, byTag('input')).length, 0, '关掉后没有输入框');
  } finally { r.restore(); }
});

// ============================================================
// 五、tree-fileops
// ============================================================

async function loadFileops(opt = {}) {
  globalThis.__b3Roots = [];
  globalThis.__b3Log = {};
  setDoc();
  // tree-fileops 依赖的 file-tree 内核只取几个导出：换成替身（不加载真实模块，避免它在假 document 上建 React 根）
  stubWeb('editor/file-tree.js', LOG + `
export const _TV = { roots: [], rows: [], idx: new Map(), tops: [], ROW_H: 22, active: '' };
export function _tvExpand() {}
export function _tvPad(d) { return 6 + d * 14; }
export function _tvPaint() {}
export function _tvRebuild() {}
export function onTreeRebuilt(fn) { (globalThis.__b3Log.rebuiltHooks = globalThis.__b3Log.rebuiltHooks || []).push(fn); }
export function treeDecoRefresh() {}
export function treeInvalidate() {}
export function treeInlineInput(spec) { (globalThis.__b3Log.inline = globalThis.__b3Log.inline || []).push(spec); }
`);
  const doc = globalThis.__b3Doc;
  const appended = [];
  doc.body.appendChild = (el) => appended.push(el);
  const oldFetch = globalThis.fetch;
  globalThis.fetch = () => Promise.resolve({ json: async () => ({ ok: true, roots: [], entries: [] }) });
  try {
    const mod = await loadStub('editor/tree-fileops.js', opt);
    return { mod, appended, roots: globalThis.__b3Roots, doc, restore: () => { globalThis.fetch = oldFetch; } };
  } catch (e) { globalThis.fetch = oldFetch; throw e; }
}

test('文件操作层 · 装配：删除弹窗节点 .modal#treeDelModal 建在 body，根挂在它上面；工具条接线；导出两个名字', async () => {
  const r = await loadFileops();
  try {
    assert.equal(typeof r.mod._treeConfirmDelete, 'function');
    assert.equal(typeof r.mod._treeToggleExpand, 'function');
    const modal = r.appended.find(e => e.id === 'treeDelModal');
    assert.ok(modal, '删除弹窗节点建在 body');
    assert.equal(modal.className, 'modal');
    assert.equal((globalThis.__b3Log.pathTail || []).length, 1, 'setPathTail(rootOf) 登记了');
    assert.equal(typeof globalThis.__b3Els.treeNewFile.onclick, 'function');
    assert.equal(typeof globalThis.__b3Els.treeNewFolder.onclick, 'function');
    assert.equal(typeof globalThis.__b3Els.treeCollapse.onclick, 'function');
  } finally { r.restore(); }
});

test('文件操作层 · 删除弹窗：确认 true / 取消 false，show 类开关、文件名与路径、根只渲染 .box', async () => {
  const r = await loadFileops();
  try {
    const modal = r.appended.find(e => e.id === 'treeDelModal');
    let p = r.mod._treeConfirmDelete('D:\\proj\\x.py');
    assert.ok(modal.classList.contains('show'), '请求进来就显示');
    const root = r.roots.find(x => x.el === modal);
    assert.ok(root, '根挂在弹窗节点上');
    let tree = expand(root.renders[root.renders.length - 1]);
    assert.equal(walk(tree, (n) => n.type === 'div' && n.props.className === 'box').length, 1, '根只渲染 .box（不是再套一层 .modal）');
    assert.equal(walk(tree, byId('treeDelName'))[0].props.children, 'x.py');
    assert.equal(walk(tree, byId('treeDelPath'))[0].props.children, 'D:\\proj\\x.py');
    walk(tree, byId('treeDelYes'))[0].props.onClick();
    assert.equal(await p, true);
    assert.equal(modal.classList.contains('show'), false, '确认后关掉');
    p = r.mod._treeConfirmDelete('D:\\proj\\y.py');
    tree = expand(root.renders[root.renders.length - 1]);
    walk(tree, byId('treeDelNo'))[0].props.onClick();
    assert.equal(await p, false);
    p = r.mod._treeConfirmDelete('D:\\proj\\z.py');
    tree = expand(root.renders[root.renders.length - 1]);
    walk(tree, byId('treeDelClose'))[0].props.onClick();
    assert.equal(await p, false);
  } finally { r.restore(); }
});

test('文件操作层 · 删除弹窗结构（真 React 渲染成 HTML）：根渲染的就是 .box 本身，不再套一层 .modal；删除钮自动聚焦', async () => {
  // 时序（flushSync 先把 .box 提交进 DOM 再加 show）在 node 里量不了：这里的 createRoot / flushSync 是不碰 DOM 的替身，
  // 量的是「根渲染出来的是什么」——回退成「根渲染 .modal > .box」会套出两层遮罩，这里必红
  const r = await loadFileops({ realReact: true });
  try {
    const modal = r.appended.find((e) => e.id === 'treeDelModal');
    r.mod._treeConfirmDelete('D:\\proj\\a&b< c>.py');
    assert.equal(modal.classList.contains('show'), true);
    const html = render(r.roots[0].renders.at(-1));
    assert.match(html, /^<div class="box" style="max-width:420px">/, '根元素就是 .box');
    assert.ok(!html.includes('class="modal"') && !html.includes('treeDelModal'),
      '不再套一层 .modal（.modal 与 show 类挂在宿主节点上）');
    const yes = /<button[^>]*id="treeDelYes"[^>]*>/.exec(html);
    assert.ok(yes, '有删除钮');
    assert.ok(yes[0].includes('class="btn danger"') && yes[0].includes('autofocus=""'), '删除钮自动聚焦：Enter 直接确认');
    assert.ok(/<button[^>]*id="treeDelNo"[^>]*>/.test(html) && /<button[^>]*id="treeDelClose"[^>]*>/.test(html), '取消与关闭各一个');
    assert.ok(html.includes('>a&amp;b&lt; c&gt;.py</div>'), '文件名转义后画出');
    assert.ok(html.includes('D:\\proj\\a&amp;b&lt; c&gt;.py'), '完整路径转义后画出');
    assert.ok(html.includes('本地盘移入回收站可恢复'), '回收站提示在');
  } finally { r.restore(); }
});

// ---- 行为断言（桩的订阅与 effect 真的接进仓库：rerender 按新快照重画）----

test('侧栏 · 行为：_sidebarKey 脏检查（key 不变不换快照、只轻量改行数文本；key 变了换新快照）、title 原值', async () => {
  const r = await loadSidebar();
  try {
    const root = r.roots.find(x => x.el.id === 'portList');
    globalThis.__b3Conn.COM1 = { portId: 'COM1', meta: { kind: 'serial', baud: 115200, label: 'COM1' },
      term: { buffer: { active: { length: 12 } }, dispose() {} }, tab: { remove() {} }, wrap: { remove() {} } };
    globalThis.__b3Conn['edit:a.c'] = { portId: 'edit:a.c', meta: { kind: 'editor', label: 'a.c' }, dirty: true, extPath: 'D:\\p\\a&b.c' };
    r.mod.refreshSidebar();
    let tree = rerender(root);
    let items = walk(tree, byClass('port-item'));
    assert.equal(items.length, 2);
    const ed = items.find(i => i.props['data-port-id'] === 'edit:a.c');
    const desc = walk(ed, byClass('desc'))[0];
    assert.equal(desc.props.title, 'D:\\p\\a&b.c', 'title 是原值（& 不转义）');
    let fired = 0;
    assert.equal(typeof root.subs[0], 'function', '组件订阅了仓库');
    root.subs[0](() => fired++);
    // key 不变：行数变化只轻量改 DOM 文本（querySelector 拿到的 data-rows span），仓库不通知、快照不换
    const span = { textContent: '12 行' };
    globalThis.__b3Els.portList.querySelector = (sel) => (sel.includes('COM1') ? span : null);
    globalThis.__b3Conn.COM1.term.buffer.active.length = 20;
    r.mod.refreshSidebar();
    assert.equal(fired, 0, 'key 不变不换快照');
    assert.equal(span.textContent, '20 行', '行数文本被轻量更新');
    tree = rerender(root);
    assert.ok(JSON.stringify(walk(tree, byClass('port-item'))).includes('12 行'), '快照里仍是旧行数（没重建）');
    // key 变：重建行快照、通知订阅者，新快照带新行
    globalThis.__b3Conn['edit:b.c'] = { portId: 'edit:b.c', meta: { kind: 'editor', label: 'b.c' } };
    r.mod.refreshSidebar();
    assert.equal(fired, 1, 'key 变则通知');
    tree = rerender(root);
    assert.equal(walk(tree, byClass('port-item')).length, 3, '新快照含新行');
    assert.ok(JSON.stringify(walk(tree, byClass('port-item')).find(i => i.props['data-port-id'] === 'COM1')).includes('20 行'), '新快照行数是新的');
  } finally { r.restore(); }
});

test('感知面板 · 行为：mount 初值读现值、新行到达写新数组并通知订阅者、按端口筛选', async () => {
  globalThis.__b3Roots = [];
  globalThis.__b3Log = {};
  setDoc();
  const sense = globalThis.__b3Sense;
  sense.lines.length = 0;
  sense.lines.push({ port: 'COM9', text: 'boot line' });
  await loadStub('term/sense-panel.js');
  const chipsRoot = globalThis.__b3Roots.find(x => x.el.id === 'senseFilter');
  const listRoot = globalThis.__b3Roots.find(x => x.el.id === 'senseList');
  let tree = rerender(chipsRoot);
  assert.deepEqual(walk(tree, byClass('chip')).map(c => c.props.children), ['全部', 'COM9'], '初始仓库已有 mount 前的那行');
  let fired = 0;
  chipsRoot.subs[0](() => fired++);
  sense.lines.push({ port: 'COM1', text: 'second' });
  globalThis.__b3Log.senseSub[0]();
  assert.equal(fired, 1, '新行到达写新数组（同引用不通知）');
  tree = rerender(chipsRoot);
  assert.deepEqual(walk(tree, byClass('chip')).map(c => c.props.children), ['全部', 'COM9', 'COM1']);
  let rows = walk(rerender(listRoot), byClass('sense-line'));
  assert.equal(rows.length, 2);
  // 按端口筛选：点 COM1 chip 后列表只剩 COM1 那一行，chip 的 active 跟着换
  walk(rerender(chipsRoot), byClass('chip')).find(c => c.props.children === 'COM1').props.onClick();
  tree = rerender(chipsRoot);
  assert.equal(walk(tree, byClass('chip')).find(c => c.props.children === 'COM1').props.className, 'chip active');
  rows = walk(rerender(listRoot), byClass('sense-line'));
  assert.equal(rows.length, 1, '筛选后只剩 COM1 的行');
  assert.equal(rows[0].props['data-port'], 'COM1');
});

test('文件树 · 行为：_tvLastWin 早退复用行元素；active 变才重建；树顶 flow 内联框排到 sizer 前面', async () => {
  const r = await loadTree();
  try {
    await r.mod._tvExpand('D:\\proj');
    const root = r.roots[0];
    const rowCount = (t) => walk(t, n => typeof n.props.className === 'string' && n.props.className.includes('tree-row')).length;
    const rowRef = () => {
      const hs = [...root.inst.values()].flatMap((s) => s.hooks).filter((h) => h && Array.isArray(h.current));
      assert.equal(hs.length, 1, 'TreeRows 的行引用槽只有一处');
      return hs[0].current;
    };
    let tree = rerender(root);
    assert.equal(rowCount(tree), 4);
    const a = rowRef();
    tree = rerender(root);
    assert.equal(rowRef(), a, '窗口与签名没变：早退复用上一轮的行元素数组');
    assert.equal(rowCount(tree), 4);
    r.mod._TV.active = 'D:\\proj\\a.py';
    r.mod._tvPaint();
    tree = rerender(root);
    assert.notEqual(rowRef(), a, 'active 变：重建行数组');
    assert.equal(rowCount(tree), 4);
    // 兜底顶输入（flow）在 sizer 之前独立成行
    r.mod.treeInlineInput({ flow: true, top: 0, pad: 14, height: 20, placeholder: 'p', initial: '', onDone() {} });
    const tree2 = expand(rerender(root));
    const kids = Array.isArray(tree2) ? tree2 : (tree2.props && tree2.props.children);
    assert.ok(Array.isArray(kids) && kids.length === 2, 'flow 输入与 sizer 并列两个子节点');
    assert.equal(kids[0].type, 'input', '输入框在前');
    assert.ok(String(kids[1].props.className).includes('tree-sizer'), 'sizer 在后');
    r.mod.treeInlineInput(null);
  } finally { r.restore(); }
});

test('文件树 · _tvWindow 边界：空树 / 顶部钳 0 / 中间回退 BUF / 到底不越 total', async () => {
  const r = await loadTree();
  try {
    const src = read('editor/file-tree.js');
    const i = src.indexOf('function _tvWindow(');
    assert.ok(i > 0, '找到 _tvWindow');
    const j = src.indexOf('\n}\n', i);
    const fn = new Function('_TV', src.slice(i, j + 2) + '\nreturn _tvWindow;')(r.mod._TV);
    const tops = Array.from({ length: 100 }, (_, k) => k * 22);
    assert.deepEqual(fn(0, 300, 0, tops), { from: 0, to: 0 }, '空树');
    const top = fn(0, 300, 100, tops);
    assert.equal(top.from, 0, '顶部不越界（10 − BUF 钳到 0）');
    assert.equal(top.to, Math.ceil((300 + 12 * 22) / 22), '可见区 + BUF');
    const mid = fn(50 * 22, 220, 100, tops);
    assert.equal(mid.from, 50 - 12, '起点回退 BUF 行');
    assert.equal(mid.to, 50 + 10 + 12, '终点 = 可见底 + BUF');
    const bot = fn(100 * 22, 300, 100, tops);
    assert.equal(bot.to, 100, '到底不越 total');
  } finally { r.restore(); }
});

test('文件树 · 内联输入行为：每次开输入框都是新实例（key 换了，按新初值挂）；Enter / Esc / blur 收尾；IME 合成态不收尾；重复收尾只触发一次', async () => {
  const r = await loadTree();
  try {
    const root = r.roots[0];
    const done = [];
    const mkSpec = (initial, tag) => ({ top: 10, pad: 20, height: 20, placeholder: 'p', initial, onDone(v) { done.push([tag, v]); } });
    r.mod.treeInlineInput(mkSpec('abc', 1));
    let inp = walk(rerender(root), byTag('input'))[0];
    const key1 = inp.key;
    assert.ok(key1 !== undefined, '输入框带 key（spec.id）');
    assert.equal(inp.props.value, 'abc', '按这一格的初值挂');
    r.mod.treeInlineInput(mkSpec('xyz', 2));
    // hook 槽不清：桩按「位置 + 类型 + key」认组件实例，key 变了自然就是新实例
    inp = walk(rerender(root), byTag('input'))[0];
    assert.notEqual(inp.key, key1, '每次开输入框换新 id');
    assert.equal(inp.props.value, 'xyz', '新输入框按新初值挂，没有上一格的残留');
    // IME 合成态的 Enter / Esc 是输入法在确认、取消候选：都不收尾
    let prevented = 0;
    inp.props.onKeyDown({ key: 'Enter', nativeEvent: { isComposing: true }, stopPropagation() {}, preventDefault() { prevented++; } });
    inp.props.onKeyDown({ key: 'Escape', nativeEvent: { isComposing: true }, stopPropagation() {}, preventDefault() { prevented++; } });
    assert.equal(done.length, 0, 'IME 合成态不收尾');
    assert.equal(prevented, 0);
    // 正常 Enter：提交当前值并 preventDefault
    inp.props.onKeyDown({ key: 'Enter', nativeEvent: { isComposing: false }, stopPropagation() {}, preventDefault() { prevented++; } });
    assert.deepEqual(done, [[2, 'xyz']]);
    assert.equal(prevented, 1);
    // 关掉后 blur 再来一次：身份守卫拦住，不重复回调
    inp.props.onBlur();
    assert.equal(done.length, 1, 'blur 与 Enter 连发只收尾一次');
    assert.equal(walk(rerender(root), byTag('input')).length, 0, '收尾后输入框消失');
    // Esc：取消（onDone 收到 null）
    r.mod.treeInlineInput(mkSpec('q', 3));
    inp = walk(rerender(root), byTag('input'))[0];
    assert.equal(inp.props.value, 'q', '第三格：又是新实例');
    inp.props.onKeyDown({ key: 'Escape', stopPropagation() {}, preventDefault() {} });
    assert.deepEqual(done.at(-1), [3, null], 'Esc 取消');
    // blur：视为取消（onDone(null)）
    r.mod.treeInlineInput(mkSpec('w', 4));
    inp = walk(rerender(root), byTag('input'))[0];
    inp.props.onBlur();
    assert.deepEqual(done.at(-1), [4, null], 'blur 取消');
  } finally { r.restore(); }
});

test('对照（变异）：输入框不带 key——同一位置的实例被复用，新输入框里是上一格的残留', async () => {
  const r = await loadTree({ mutate: (s) => s.replace('jsx(InlineInputBox, { spec }, spec.id)', 'jsx(InlineInputBox, { spec })') });
  try {
    const root = r.roots[0];
    const spec = (initial) => ({ top: 10, pad: 20, height: 20, placeholder: 'p', initial, onDone() {} });
    r.mod.treeInlineInput(spec('abc'));
    assert.equal(walk(rerender(root), byTag('input'))[0].props.value, 'abc');
    r.mod.treeInlineInput(spec('xyz'));
    const inp = walk(rerender(root), byTag('input'))[0];
    assert.equal(inp.key, undefined, '变异体：输入框没有 key');
    assert.equal(inp.props.value, 'abc', '变异体：实例被复用，新输入框里还是上一格的初值');
  } finally { r.restore(); }
});

test('文件树 · 装饰刷新：内联编辑中只更新数据、不重绘（输入框不被冲掉）；不在编辑中照常通知重绘', async () => {
  const r = await loadTree();
  try {
    await r.mod._tvExpand('D:\\proj');
    const root = r.roots[0];
    rerender(root);
    let fired = 0;
    root.subs[0](() => fired++);                      // 订阅「重绘号」
    const host = globalThis.__b3Doc.getElementById('treeRoots');
    globalThis.__b3Conn['edit:a.py'] = { portId: 'edit:a.py', meta: { kind: 'editor' }, extPath: 'D:\\proj\\a.py', dirty: true };
    host.dataset.editing = '1';                       // 正在内联编辑
    r.mod.treeDecoRefresh();
    assert.equal(fired, 0, '编辑中不通知重绘');
    assert.deepEqual(r.mod._TV.decos.get('D:\\proj\\a.py'), { open: true, dirty: true }, '装饰数据照常更新');
    delete host.dataset.editing;
    r.mod.treeDecoRefresh();
    assert.equal(fired, 1, '不在编辑中：照常通知重绘（上一条不通知，是因为编辑中）');
    const row = walk(rerender(root), (n) => n.props['data-path'] === 'D:\\proj\\a.py')[0];
    assert.equal(row.props.className, 'tree-row tree-open', '编辑结束后的重绘带上「已打开」');
    assert.equal(walk(row, byClass('tree-dot-dirty')).length, 1, '未保存的点画出来');
  } finally { r.restore(); }
});

test('文件树 · 容器尺寸变化：观察器的回调走整树重绘入口（通知重绘号），面包屑随之刷新；内联编辑中不重绘；卸载时断开', async () => {
  const r = await loadTree();
  try {
    await r.mod._tvExpand('D:\\proj');
    const doc = globalThis.__b3Doc;
    const root = r.roots[0];
    const made = [];
    const prevRO = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
      constructor(cb) { this.cb = cb; made.push(this); }
      observe() {}
      disconnect() { this.off = true; }
    };
    try {
      const wrap = globalThis.__b3Els.treeScrollWrap = root.el;
      const crumbs = doc.getElementById('treeCrumbs');
      crumbs.closest = () => wrap;
      const host = doc.getElementById('treeRoots');
      host.scrollTop = 60;                            // 滚出根行：面包屑显示
      rerender(root);
      runEffects(root);
      assert.equal(made.length, 1, '挂了一个观察器');
      assert.equal(crumbs.hidden, false);
      let fired = 0;
      root.subs[0](() => fired++);
      host.scrollTop = 0;                             // 滚回根行，但不发滚动事件——只让容器尺寸变
      made[0].cb();
      assert.equal(fired, 1, '尺寸变化的回调通知了重绘号（走 _tvPaint）');
      rerender(root);
      runEffects(root);
      assert.equal(crumbs.hidden, true, '整树重绘：面包屑跟着刷新，回到根行就隐藏');
      host.dataset.editing = '1';                     // 内联编辑中
      made[0].cb();
      assert.equal(fired, 1, '内联编辑中不重绘');
      delete host.dataset.editing;
      const offs = root.fx.map(([fn]) => fn()).filter((x) => typeof x === 'function');
      assert.equal(offs.length, 1, '只有观察器那一处 effect 带清理');
      offs[0]();
      assert.equal(made.at(-1).off, true, '卸载时断开观察器');
    } finally { globalThis.ResizeObserver = prevRO; }
  } finally { r.restore(); }
});

test('文件树 · 目录对话框不可用时的树顶输入：回车确认、Esc 取消；输入法合成态的回车与 Esc 都不收尾', async () => {
  const r = await loadTree();
  try {
    const doc = globalThis.__b3Doc;
    let input = null;
    doc.createElement = (tag) => {
      input = { tag, listeners: {}, style: {},
        addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); },
        focus() { this.focused = true; },
        remove() { this.removed = true; } };
      return input;
    };
    const host = doc.getElementById('treeRoots');
    assert.equal(globalThis.window.pywebview, null, '原生对话框不可用');
    const root = r.roots[0];
    rerender(root);
    let fired = 0;
    root.subs[0](() => fired++);                      // 订阅「重绘号」
    globalThis.__b3Els.treeAddRoot.onclick();
    assert.ok(input && input.focused, '树顶开了内联输入并聚焦');
    assert.equal(host.dataset.editing, '1');
    assert.ok(host.children.includes(input), '插在树的最前面');
    const keydown = (key, isComposing) => input.listeners.keydown[0]({ key, isComposing, stopPropagation() {} });
    keydown('Enter', true);
    keydown('Escape', true);
    assert.equal(host.dataset.editing, '1', '合成态的回车 / Esc 不收尾：输入框还在');
    assert.notEqual(input.removed, true);
    assert.equal(fired, 0);
    keydown('Escape', false);
    assert.equal(host.dataset.editing, undefined, 'Esc 取消：收尾');
    assert.equal(input.removed, true);
    assert.equal(fired, 1, '收尾时补一次重绘：编辑期间被 editing 门挡下的重绘在这里补上');
    // 再开一次：回车确认，去掉两端的引号后作为路径去添加根
    const posts = [];
    const oldFetch = globalThis.fetch;
    globalThis.fetch = (url, o) => { posts.push([String(url), o && o.body]); return oldFetch(url, o); };
    try {
      globalThis.__b3Els.treeAddRoot.onclick();
      input.value = '  "D:\\新目录"  ';
      keydown('Enter', false);
      assert.deepEqual(posts[0], ['/api/tree/add_root', JSON.stringify({ path: 'D:\\新目录' })], '回车确认：按路径添加根');
    } finally { globalThis.fetch = oldFetch; }
    assert.equal(host.dataset.editing, undefined, '回车确认：收尾');
    assert.equal(input.removed, true);
  } finally { r.restore(); }
});

test('文件树 · 面包屑行为：滚出根行后 useLayoutEffect 刷出祖先链、加 has-crumbs；回到根行清掉', async () => {
  const r = await loadTree();
  try {
    await r.mod._tvExpand('D:\\proj');
    const doc = globalThis.__b3Doc;
    const root = r.roots[0];
    const wrap = globalThis.__b3Els.treeScrollWrap = r.roots[0].el;
    const crumbs = doc.getElementById('treeCrumbs');
    crumbs.closest = () => wrap;
    const host = doc.getElementById('treeRoots');
    host.scrollTop = 60;   // 越过根行（36px），顶部是 src 行
    rerender(root);
    runEffects(root);
    assert.equal(wrap.classList.contains('has-crumbs'), true, '显示面包屑时 wrap 带 has-crumbs');
    assert.equal(crumbs.hidden, false);
    assert.ok(crumbs.innerHTML.includes('data-crumb-path="D:\\proj"'), '祖先链含根目录');
    host.scrollTop = 0;
    rerender(root);
    runEffects(root);
    assert.equal(wrap.classList.contains('has-crumbs'), false, '回到根行就隐藏');
    assert.equal(crumbs.hidden, true);
  } finally { r.restore(); }
});
