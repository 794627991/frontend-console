// 批 12（编辑器 editor/* React 迁移）控制器行为（壳节点为替身）：挂壳顺序（先挂壳再取节点——conn.holder /
// infoEl / outline 等不能是 null）、hex-diff 工具条点击经 wrap 上的 data-hxd-action 委托走到 _hxdAction、
// diff 方式选择弹窗显示时外层 .modal 挂 show 类、Esc 关掉 = 取消、关闭时 show 类摘掉、挂壳抛错回滚。
// 用 stubs + minidom 假 DOM 真跑。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import fs from 'node:fs';
import path from 'node:path';
import { install } from './helpers/minidom.mjs';

const dom = install();
const doc = dom.document;
const fireDoc = (type, ev) => { for (const fn of (doc._l && doc._l[type] ? doc._l[type].slice() : [])) fn(ev); };
if (!doc.head) { doc.head = doc.createElement('head'); doc.documentElement.appendChild(doc.head); }
doc.addEventListener = doc.addEventListener.bind(doc);

// ---- 极小通用替身 ----
stubWeb('core/shell.js', `export const shell = { available: false, has: () => false, raw: null, onOpenFile() {} };`);
stubWeb('core/drag.js', `export function dragable() {}`);
stubWeb('core/splitter.js', `export function vSplitter() {}`);
stubWeb('core/dialog.js', `export async function _edConfirm() { return true; } export async function _ddConfirm() { return true; }`);
stubWeb('core/sense.js', `export function onUiAction() {}`);
stubWeb('core/file-open.js', `export function registerFileOpener() {} export function fileOpenerFor() { return null; } export function onRecentOpen() {} export function registerSmartOpener() {} export function smartOpen() {}`);
stubWeb('core/util.js', `
export const $ = () => null;
export const _HK = {};
export const _dropZoneOf = () => '';
export const _fmtSize = (n) => String(n);
export let activePortId = null;
export const connections = (globalThis.__hxdConnTable || (globalThis.__hxdConnTable = {}));
export const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;');
export const hkMatch = () => false;
export const notifyTask = () => 1;
export const notifyTaskDone = (id, o) => { if (typeof globalThis.__notifyDoneHook === 'function') globalThis.__notifyDoneHook(id, o); };
export const portList = globalThis.__portListEl;
export const set_activePortId = (v) => { activePortId = v; };
export const showBanner = () => {};
export const sortKeyFn = () => [0, ''];
export const tabs = globalThis.__tabsEl;
export const termArea = globalThis.__termAreaEl;
`);
stubWeb('core/tabs.js', `
export const _initTabDrag = () => {};
export const addTabMenuItems = () => {};
export const registerTabKind = () => {};
export const removeConn = (conn) => { if (conn && globalThis.__hxdConnTable) delete globalThis.__hxdConnTable[conn.portId]; };
export const runEditorCloseGuards = () => {};
export const runTabDisposed = () => {};
export const setEditorClose = () => {};
export const setEditorStatText = () => {};
export const switchTab = () => {};
export const tabKindApi = () => null;
export const tabKindSpec = () => null;
export const tabSignal = () => new AbortController().signal;
export const takeTabBack = () => null;
export const tabClose = () => {};
export const tabDispose = (pid, conn) => { globalThis.__disposes.push({ pid, conn, hasUnmount: typeof conn._shellUnmount === 'function' }); if (conn && typeof conn._shellUnmount === 'function') conn._shellUnmount(); };
export const extendTabKind = (kind, key, api) => { if (!globalThis.__tabKinds) globalThis.__tabKinds = {}; globalThis.__tabKinds[kind + ':' + key] = api; };
export const tabKind = () => null;
`);
stubWeb('editor/monaco-bridge.js', `
export function detectLangByShebang() { return null; }
export async function monacoCreate() { return null; }
export function monacoLangFor() { return 'plaintext'; }
export function _monacoThemeName() { return 'vs'; }
export async function monacoInit() { if (globalThis.__monacoFail) throw new Error('monaco load fail'); return { editor: { createDiffEditor() { throw new Error('x'); } } }; }
`);
stubWeb('editor/file-icons.js', `export function fileIconHtml() { return ''; } export function dirIconHtml() { return ''; }`);
stubWeb('term/sidebar.js', `export function _recentAdd() {} export function fcSidebarShow() {} export function refreshSidebar() {}`);
stubWeb('editor/ts-outline.js', `export function TS_LANG_EXT_HAS() { return false; } export async function tsOutline() { return []; }`);
stubWeb('editor/file-tree.js', `export async function addTreeRoot() { return true; } export function treeDecoRefresh() {} export function treeReveal() {} export const _TV = { roots: [] };`);
stubWeb('core/ctx-menu.js', `export function hideCtxMenu() {} export function buildCtxMenu() {}`);
stubWeb('core/icons.js', `export const ICO16 = new Proxy({}, { get: () => '' }); export const ICO = ICO16;`);
// 编辑器壳替身：真往 host 里放出控制器要 querySelector 的那几个节点（模拟 React 渲染结果）
stubWeb('editor/editor-view.js', `
import { editorShellApi } from './editor-state.js';
editorShellApi.flush = (fn) => fn();
editorShellApi.mount = (host, store, ctl) => {
  if (globalThis.__edMountFail) throw new Error('mount boom');
  globalThis.__edMounts.push({ host, store, ctl });
  host.innerHTML = '<div class="editor"><div class="log-viewer-toolbar"><span class="lv-info" data-ed-info=""></span><span class="ed-path" data-ed-path=""></span><select data-ed-lang=""></select></div>' +
    '<div class="ed-outline"><div class="ed-outline-list"></div><div class="ed-outline-stats"></div></div>' +
    '<div class="ed-scroll"><div class="ed-holder"></div></div>' +
    '<div class="ed-md-splitter" style="display:none"></div><div class="ed-md-preview" style="display:none"><div class="md-preview-body"></div></div>' +
    '<div class="term-search-splitter ed-search-splitter" style="display:none"></div>' +
    '<div class="term-search-pane ed-search-pane" style="display:none"><input class="ed-search-q"><input class="ed-search-ex"><button class="ed-search-collapse"></button></div></div>';
  return { root: {}, unmount() { globalThis.__edUnmounts += 1; } };
};
`);
stubWeb('editor/hex-diff-view.js', `
import { hxdShellApi } from './hex-diff-state.js';
hxdShellApi.mount = (host, store, ctl) => {
  if (globalThis.__hxdMountFail) throw new Error('mount boom');
  globalThis.__hxdMounts.push({ host, store, ctl });
  host.innerHTML = '<div class="log-viewer-toolbar"><button class="lv-btn" data-hxd-action="only-diff">only</button></div>' +
    '<div class="hx-scroll" data-hxd-scroll-a=""></div><div class="hx-canvas" data-hxd-canvas-a=""></div>' +
    '<div class="hx-scroll" data-hxd-scroll-b=""></div><div class="hx-canvas" data-hxd-canvas-b=""></div>';
  return { root: {}, unmount() { globalThis.__hxdUnmounts += 1; } };
};
`);
stubWeb('editor/hex-viewer-view.js', `
import { hexShellApi } from './hex-viewer-state.js';
hexShellApi.mount = (host) => {
  globalThis.__hexMounts.push({ host });
  host.innerHTML = '<div class="hx-goto-bar"></div><div class="hx-find-bar"></div>' +
    '<div data-hx-scroll=""></div><div data-hx-canvas=""></div><span data-hx-info=""></span>' +
    '<input data-hx-goto-input=""><input data-hx-find-input=""><span data-hx-find-count=""></span>' +
    '<div data-hx-insp=""></div><input type="radio" name="hx-be" value="le"><input type="radio" name="hx-be" value="be">' +
    '<select data-hx-view=""></select><input type="checkbox" data-hx-zero=""><span data-hx-head=""></span>';
  return { root: {}, unmount() { globalThis.__hexUnmounts += 1; } };
};
`);
stubWeb('editor/diff-viewer-view.js', `
import { diffShellApi } from './diff-viewer-state.js';
diffShellApi.mount = (host, store, ctl) => {
  if (globalThis.__diffMountFail) throw new Error('mount boom');
  globalThis.__diffMounts.push({ host, store, ctl });
  host.innerHTML = '<div class="log-viewer-toolbar"><button class="lv-btn" data-diff-action="inline">in</button></div><div class="diff-holder"></div>';
  return { root: {}, unmount() { globalThis.__diffUnmounts += 1; } };
};
diffShellApi.mountPick = (host, store, ctl) => ({ root: {}, unmount() {} });
`);
globalThis.__edMounts = [];
globalThis.__hxdMounts = [];
globalThis.__hexMounts = [];
globalThis.__diffMounts = [];
globalThis.__disposes = [];
globalThis.__hxdUnmounts = 0;
globalThis.__hexUnmounts = 0;
globalThis.__diffUnmounts = 0;
if (!doc.createDocumentFragment) doc.createDocumentFragment = () => doc.createElement('div');
doc.createDocumentFragment = () => doc.createElement('div');
globalThis.__tabsEl = doc.createElement('div');
globalThis.__tabsEl.innerHTML = '<div class="tab-bar-actions"></div>';
globalThis.__termAreaEl = doc.createElement('div');
globalThis.__portListEl = doc.createElement('div');
for (const id of ['tabs', 'portList']) { const e = doc.createElement('div'); e.setAttribute('id', id); doc.body.appendChild(e); }
doc.body.appendChild(globalThis.__tabsEl);
doc.body.appendChild(globalThis.__termAreaEl);

globalThis.__edUnmounts = 0;
globalThis.fetch = async (url) => {
  const u = String(url || '');
  let body = { ok: true };
  if (u.includes('/api/bin/diff')) body = { ok: true, a: 'a.bin', b: 'b.bin', a_size: 32, b_size: 32, blocks: [{ a_start: 0, a_end: 4, b_start: 0, b_end: 4 }] };
  else if (u.includes('/api/hex/meta')) body = { ok: true, size: 10, ihex: false };
  else if (u.includes('/api/hex/read')) body = { ok: false, err: 'read fail' };
  else if (u.includes('/api/read_text')) body = { ok: true, name: 'x.txt', text: 'hello' };
  return { ok: true, status: 200, json: async () => body };
};
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
if (!globalThis.window) globalThis.window = {};

const edSrc = fs.readFileSync(path.join(projectRoot, 'web/js/editor/editor.js'), 'utf8');
const hxd = await web('editor/hex-diff.js');
const diff = await web('editor/diff-viewer.js');
const hex = await web('editor/hex-viewer.js');
const editor = await loadSource(edSrc + '\nexport { buildEditorTab };\n', 'editor/editor.js');

test('buildEditorTab：先挂 React 壳再取节点——conn.holder / infoEl / pathEl / outline / outlineList / outlineStats / langSel 都不是 null', async () => {
  const c = editor.buildEditorTab(null, 'hello', null, null, '.txt');
  for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r));   // 等 _edInitContent 的异步降级分支落定
  assert.ok(c, '建出连接');
  assert.equal(globalThis.__edMounts.length, 1, '壳挂了一次');
  assert.notEqual(c.holder, null, 'holder');
  assert.notEqual(c.infoEl, null, 'infoEl');
  assert.notEqual(c.pathEl, null, 'pathEl');
  assert.notEqual(c.outline, null, 'outline');
  assert.notEqual(c.outlineList, null, 'outlineList');
  assert.notEqual(c.outlineStats, null, 'outlineStats');
  assert.notEqual(c.langSel, null, 'langSel');
  assert.ok(c.infoEl.textContent.includes('保存') && c.infoEl.textContent.includes('字符'), '_edUpdateInfo 能写 infoEl：' + JSON.stringify(c.infoEl.textContent));
  editor._edCloseNow(c);
  assert.equal(globalThis.__edUnmounts, 1, '关闭时卸壳');
});

test('hex-diff 工具条：[data-hxd-action] 点击经 wrap 委托走到 _hxdAction（P1-2）', async () => {
  globalThis.__hxdMounts.length = 0;
  const c = await globalThis.__tabKinds['bindiff:viewer'].build(a2p('x.bin'), a2p('y.bin'));
  assert.ok(c, '建出 bindiff 连接');
  assert.equal(globalThis.__hxdMounts.length, 1, '壳挂了一次');
  const wrap = c.wrap;
  const btn = wrap.querySelector('[data-hxd-action="only-diff"]');
  assert.ok(btn, '工具条按钮在壳里');
  // 点击按钮（冒泡到 wrap 上的委托，与旧 onclick 等价）
  wrap.fire('click', { target: btn });
  assert.equal(c.onlyDiff, true, '点「只看差异」切了状态');
  assert.equal(c._hxdStore.get().onlyDiff, true, '写入仓库（active 态跟手）');
  wrap.fire('click', { target: wrap });   // 点在非按钮处不动作
  assert.equal(c.onlyDiff, true);
  // 关闭链：_edCloseNow 调 _shellUnmount 卸壳
  const un0 = globalThis.__hxdUnmounts;
  editor._edCloseNow(c);
  assert.equal(globalThis.__hxdUnmounts, un0 + 1, '关闭时卸壳');
});

function a2p(name) { return 'D:/tmp/' + name; }
const hxdConns = globalThis.__hxdConnTable;

test('diff-viewer：挂载失败回滚路径（tabDispose 之前 _shellUnmount 已就位）并卸壳（P2-2）', async () => {
  globalThis.__monacoFail = true;
  globalThis.__diffMounts.length = 0;
  const un0 = globalThis.__diffUnmounts;
  const before = globalThis.__disposes.length;
  const conn = await diff.buildDiffViewerTab(a2p('a.txt'), a2p('b.txt'));
  assert.equal(conn, undefined, 'monaco 失败返回 undefined');
  assert.equal(globalThis.__diffMounts.length, 1, '壳挂了一次');
  assert.equal(globalThis.__disposes.length, before + 1, '走 tabDispose');
  const d = globalThis.__disposes[globalThis.__disposes.length - 1];
  assert.equal(d.hasUnmount, true, 'tabDispose 时 conn 已有 _shellUnmount');
  assert.equal(globalThis.__diffUnmounts, un0 + 1, 'tabDispose 的关闭链自己卸壳一次');
  globalThis.__monacoFail = false;
});

test('hex-viewer：数据加载失败回滚路径卸壳（tabDispose 前 _shellUnmount 已就位）（P2-2）', async () => {
  globalThis.__hexMounts.length = 0;
  const un0 = globalThis.__hexUnmounts;
  const before = globalThis.__disposes.length;
  // /api/hex/read 失败（fetch 桩返回 ok:false）→ catch 里 tabDispose
  const conn = await hex.buildHexViewerTab(a2p('z.bin'), 'z.bin');
  assert.equal(conn, undefined, '读取失败返回 undefined');
  assert.equal(globalThis.__hexMounts.length, 1, '壳挂了一次');
  assert.equal(globalThis.__disposes.length, before + 1, '走 tabDispose');
  const d = globalThis.__disposes[globalThis.__disposes.length - 1];
  assert.equal(d.hasUnmount, true, 'tabDispose 时 conn 已有 _shellUnmount');
  assert.equal(globalThis.__hexUnmounts, un0 + 1, 'tabDispose 的关闭链自己卸壳一次');
});

test('diffModeHost：显示时外层 .modal 挂 show 类、关闭摘掉、Esc = 取消、重入取消前一趟（P1-3 / P2-3）', async () => {
  const { createDiffModeHost } = await web('editor/diff-mode-host.js');
  const seen = [];
  const h = createDiffModeHost((host, names) => { seen.push(names); host.innerHTML = '<button id="diffModeHex">hex</button>'; });
  const got = [];
  h.open('a ↔ b', (v) => got.push(v));
  const host = doc.body.querySelector('.modal');
  assert.ok(host, '宿主 div.modal 追加到 body');
  assert.equal(host.className, 'modal show');
  assert.equal(host.classList.contains('show'), true, '外层 .modal 挂 show 类');
  assert.equal(h.isShown(), true);
  assert.deepEqual(seen, ['a ↔ b']);
  // Esc = 取消：resolve('cancel') 并摘 show
  fireDoc('keydown', { key: 'Escape', preventDefault() {} });
  assert.deepEqual(got, ['cancel']);
  assert.equal(host.classList.contains('show'), false, '关闭后摘掉 show');
  assert.equal(h.isShown(), false);
  // 重开：点 hex 按钮（finish）→ resolve('hex')、摘 show
  h.open('c ↔ d', (v) => got.push(v));
  assert.equal(host.classList.contains('show'), true);
  h.finish('hex');
  assert.deepEqual(got, ['cancel', 'hex']);
  assert.equal(host.classList.contains('show'), false);
  // 重入：前一趟未关时再 open → 前一趟以 cancel 收尾
  h.open('e ↔ f', (v) => got.push('p1:' + v));
  h.open('g ↔ h', (v) => got.push('p2:' + v));
  assert.deepEqual(got, ['cancel', 'hex', 'p1:cancel']);
  h.finish('text');
  assert.deepEqual(got, ['cancel', 'hex', 'p1:cancel', 'p2:text']);
  assert.equal(host.classList.contains('show'), false);
  // 非 Escape 键不关
  h.open('i ↔ j', (v) => got.push('p3:' + v));
  fireDoc('keydown', { key: 'Enter' });
  assert.equal(h.isShown(), true);
  h.finish('cancel');
});

test('buildEditorTab / buildDiffViewerTab / buildHexDiffTab：挂壳抛错时不留在 DOM 里的半成品 tab / wrap，空态放回，通知收尾，连接表无残留', async () => {
  const tabCount = () => globalThis.__tabsEl.querySelectorAll('.tab').length;
  const wrapCount = () => globalThis.__termAreaEl.querySelectorAll('.term-area').length;
  const esCount = () => globalThis.__termAreaEl.querySelectorAll('.empty-state').length;
  const t0 = tabCount(), w0 = wrapCount();
  // 空态：先放一个进终端区（建 tab 时会移除，回滚必须放回）
  const esEl = doc.createElement('div');
  esEl.className = 'empty-state';
  globalThis.__termAreaEl.appendChild(esEl);
  assert.equal(esCount(), 1);
  try {
    globalThis.__edMountFail = true;
    let err = null;
    try { editor.buildEditorTab(null, 'hello', null, null, '.txt'); } catch (e) { err = e; }
    globalThis.__edMountFail = false;
    assert.ok(err && /mount boom/.test(err.message), '挂壳异常原样抛出');
    assert.equal(tabCount(), t0, 'tab 已回滚');
    assert.equal(wrapCount(), w0, 'wrap 已回滚');
    assert.equal(esCount(), 1, '空态已放回');
  } finally { globalThis.__edMountFail = false; }

  try {
    globalThis.__diffMountFail = true;
    let err = null;
    try { await diff.buildDiffViewerTab(a2p('mountfail-a.txt'), a2p('mountfail-b.txt')); } catch (e) { err = e; }
    globalThis.__diffMountFail = false;
    assert.ok(err && /mount boom/.test(err.message), '对比壳挂载异常原样抛出');
    assert.equal(tabCount(), t0, '对比 tab 已回滚');
    assert.equal(wrapCount(), w0, '对比 wrap 已回滚');
    assert.equal(esCount(), 1, '空态已放回');
  } finally { globalThis.__diffMountFail = false; }

  try {
    globalThis.__hxdMountFail = true;
    const before = Object.keys(hxdConns).length;
    let err = null;
    try { await globalThis.__tabKinds['bindiff:viewer'].build(a2p('mountfail-x.bin'), a2p('mountfail-y.bin')); } catch (e) { err = e; }
    globalThis.__hxdMountFail = false;
    assert.ok(err && /mount boom/.test(err.message), '二进制对比壳挂载异常原样抛出');
    assert.equal(tabCount(), t0, '二进制对比 tab 已回滚');
    assert.equal(wrapCount(), w0, '二进制对比 wrap 已回滚');
    assert.equal(esCount(), 1, '空态已放回');
    assert.equal(Object.keys(hxdConns).length, before, '连接表无残留');
  } finally { globalThis.__hxdMountFail = false; }
});

test('buildDiffViewerTab 挂壳失败：任务通知收尾（不留常驻转圈）', async () => {
  const done = [];
  // notifyTaskDone 桩由 core/util 的 stub 导出：这里经钩子记录
  globalThis.__notifyDoneHook = (id, o) => done.push(o);
  try {
    globalThis.__diffMountFail = true;
    let err = null;
    try { await diff.buildDiffViewerTab(a2p('nf-a.txt'), a2p('nf-b.txt')); } catch (e) { err = e; }
    assert.ok(err, '抛错');
    assert.ok(done.length >= 1 && done[done.length - 1].ok === false, '失败分支调了 notifyTaskDone');
  } finally { globalThis.__diffMountFail = false; globalThis.__notifyDoneHook = null; }
});
