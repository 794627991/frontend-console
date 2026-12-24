// 批 11（文档查看器 doc/view React 迁移）控制器测试：DocInstance 挂 React 壳（渲染层替身）、
// 查找计数写仓库、说明条 / 复制路径闪烁、滚动合帧、变更轮询走 poller、destroy 收尾。
// 只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { stubWeb, web } from './helpers/load-web.mjs';
import { tick } from './helpers/async-rig.mjs';

// ---- 假 DOM ----
function mkEl(tag) {
  const e = {
    tagName: (tag || 'div').toUpperCase(), className: '', textContent: '', innerHTML: '', isConnected: true,
    style: {}, dataset: {}, children: [], listeners: {}, parentNode: null,
    classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, contains(c) { return this._s.has(c); } },
    appendChild(c) { e.children.push(c); c.parentNode = e; return c; },
    insertBefore(c, ref) { e.children.unshift(c); c.parentNode = e; return c; },
    remove() { e.isConnected = false; if (e.parentNode) e.parentNode.children = e.parentNode.children.filter((x) => x !== e); },
    addEventListener(t, fn) { (e.listeners[t] = e.listeners[t] || []).push(fn); },
    removeEventListener(t, fn) { e.listeners[t] = (e.listeners[t] || []).filter((x) => x !== fn); },
    fire(t, ev) { for (const fn of (e.listeners[t] || []).slice()) fn(Object.assign({ preventDefault() {} }, ev)); },
    querySelector(sel) { return e.found && e.found[sel] ? e.found[sel] : null; },
  };
  return e;
}
globalThis.window = globalThis.window || {};
globalThis.document = {
  body: mkEl('body'), visibilityState: 'visible',
  createElement: (tag) => mkEl(tag),
  addEventListener() {}, removeEventListener() {},
};
const frames = [];
globalThis.requestAnimationFrame = (fn) => { frames.push(fn); return frames.length; };
globalThis.cancelAnimationFrame = () => {};
const fetchLog = [];
let statRev = '10:1000';
globalThis.fetch = async (url, opts) => {
  fetchLog.push([String(url), opts && opts.body ? JSON.parse(opts.body) : null]);
  if (String(url).startsWith('/api/doc/stat')) return { ok: true, json: async () => ({ ok: true, revision: statRev }) };
  if (String(url).startsWith('/api/office/read')) return { ok: true, arrayBuffer: async () => new ArrayBuffer(10) };
  return { ok: true, json: async () => ({ ok: true }) };
};
try { Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async () => {} } }, configurable: true }); } catch (_) {}

const shell = { mounts: [], unmounts: 0, els: [] };
const registed = [];
stubWeb('doc/office-viewer.js', `export async function openOfficeFile() { return false; }`);
stubWeb('core/file-open.js', `export function smartOpen(p) { globalThis.__smart = p; }`);
stubWeb('doc/view/outline.js', `
export const docxOutline = () => []; export const docxUnits = () => [];
export const pdfOutline = () => []; export const pdfUnits = () => [];
export const pptxOutline = () => []; export const pptxUnits = () => [];
export const xlsxOutline = () => []; export const xlsxUnits = () => [];
export const imageOutline = () => [];
`);
stubWeb('doc/view/hl.js', `
export function clearHighlight() {}
export function paintRanges() {}
export function findTextRange() { return null; }
export function scrollRangeIntoView() {}
`);
stubWeb('doc/view/text.js', `export async function httpErrorText() { return ''; }
export function normalize(s) { return s; }`);
stubWeb('doc/view/core-view.js', `
import { docShellApi } from './core-state.js';
docShellApi.mountShell = (host, store, ctl) => {
  globalThis.__shell.mounts.push({ host, store, ctl });
  const mkEl = (tag) => ({ tagName: tag, children: [], listeners: {}, isConnected: true, style: {}, dataset: {},
    appendChild(c) { this.children.push(c); return c; }, insertBefore(c) { this.children.unshift(c); return c; }, remove() { this.isConnected = false; },
    querySelector() { return null; }, querySelectorAll() { return []; },
    fire(t, ev) { for (const fn of (this.listeners[t] || []).slice()) fn(Object.assign({ preventDefault() {} }, ev)); },
    addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); },
    removeEventListener(t, fn) { this.listeners[t] = (this.listeners[t] || []).filter((x) => x !== fn); } });
  const els = { '.dv-body': mkEl('div'), '.dv-note': mkEl('span'), '.dv-pos': mkEl('span'), '.dv-find': mkEl('input') };
  globalThis.__shell.els.push(els);
  const el = { querySelector: (s) => els[s] || null };
  return { root: {}, el, unmount() { globalThis.__shell.unmounts += 1; } };
};
`);
globalThis.__shell = shell;
globalThis.__reg = registed;

const core = await web('doc/view/core.js');

function makeRenderer(log) {
  return {
    async parse() { return { outline: [{ at: 'p:1', text: 't' }], units: [{ at: 'p:1', text: 't' }] }; },
    async render(root, inst) { log.push(['render', inst.kind]); },
    goTo() { return true; },
    position() { return '第 1 页，共 3 页'; },
    zoom(d) { log.push(['zoom', d]); return 120; },
    resize() { log.push('resize'); },
    destroy() { log.push('destroy'); },
  };
}

test('挂载：壳经 docShellApi 挂 React 根，快照带 path / title，装载完成走 renderer.render', async () => {
  const log = [];
  core.registerRenderer('md', () => makeRenderer(log));
  const host = mkEl('div');
  const t0 = shell.mounts.length;
  const inst = await core.mount(host, { path: 'D:/a/b.md' });
  assert.equal(shell.mounts.length, t0 + 1);
  const m = shell.mounts[t0];
  assert.equal(m.host, host);
  assert.equal(m.store.get().path, 'D:/a/b.md');
  assert.equal(m.store.get().title, 'b.md');
  await inst.ready;
  assert.deepEqual(log, [['render', 'md']]);
  assert.equal(inst.info.outline.length, 1);
  assert.equal(inst.info.revision, '10:1000');
  assert.ok(inst._poller, '装载后变更轮询已启动（poller）');
  assert.equal(fetchLog.filter((f) => f[0].startsWith('/api/doc/stat')).length >= 1, true);
  assert.equal(inst.bodyEl, shell.els[t0]['.dv-body']);
  inst.destroy();
});

test('查找计数与说明条：_findN 写仓库 findN；setNote / _closeNote 写 note 与 _dismissedSeq', async () => {
  const log = [];
  core.registerRenderer('md', () => makeRenderer(log));
  const t0 = shell.mounts.length;
  const inst = await core.mount(mkEl('div'), { path: 'D:/a/b.md' });
  await inst.ready;
  const store = shell.mounts[t0].store;
  inst._findN.textContent = '1/3';
  assert.equal(store.get().findN, '1/3');
  assert.equal(inst._findN.textContent, '1/3');
  inst.reveal([{ anchor: 'p:1', quote: '' }], '看这里', 7);
  assert.deepEqual(store.get().note, { text: '看这里' });
  inst._closeNote();
  assert.equal(store.get().note, null);
  assert.equal(inst._dismissedSeq, 7);
  assert.deepEqual(inst.reveal([{ anchor: 'p:1', quote: '' }], '', 7), { found: false, at: '' }, '关掉的 seq 不再弹');
  inst.setNote('短句', 0);
  assert.deepEqual(store.get().note, { text: '短句' });
  inst.destroy();
});

test('滚动合帧走 rafSlot：连续滚动只排一帧，帧里更新位置写仓库 pos', async () => {
  const log = [];
  core.registerRenderer('md', () => makeRenderer(log));
  const t0 = shell.mounts.length;
  const inst = await core.mount(mkEl('div'), { path: 'D:/a/b.md' });
  await inst.ready;
  const store = shell.mounts[t0].store;
  frames.length = 0;
  inst.bodyEl.fire('scroll');
  inst.bodyEl.fire('scroll');
  inst.bodyEl.fire('scroll');
  assert.equal(frames.length, 1, '三连滚动只排一帧');
  const frame = frames[0];
  const i = frames.length;
  frame();
  assert.equal(frames.length, i, '合帧跑完不再自己排下一帧');
  assert.equal(store.get().pos, '第 1 页，共 3 页');
  assert.ok(inst._viewTimer, '位置变化排了视图上报（800ms 防抖）');
  inst.destroy();
  assert.ok(inst._viewTimer === 0 || inst._viewTimer._destroyed === true, '销毁时撤掉排着的上报');
});

test('Ctrl+滚轮：缩放写仓库 zoomPct / zoomOn；xlsx 不接', async () => {
  const log = [];
  core.registerRenderer('md', () => makeRenderer(log));
  const t0 = shell.mounts.length;
  const inst = await core.mount(mkEl('div'), { path: 'D:/a/b.md' });
  await inst.ready;
  const store = shell.mounts[t0].store;
  let prevented = 0;
  inst.bodyEl.fire('wheel', { ctrlKey: true, deltaY: -1, preventDefault() { prevented++; } });
  assert.equal(prevented, 1);
  assert.equal(store.get().zoomPct, 120);
  assert.equal(store.get().zoomOn, true);
  core.registerRenderer('xlsx', () => makeRenderer([]));
  const inst2 = await core.mount(mkEl('div'), { path: 'D:/a/b.xlsx' });
  await inst2.ready;
  let prevented2 = 0;
  inst2.bodyEl.fire('wheel', { ctrlKey: true, deltaY: -1, preventDefault() { prevented2++; } });
  assert.equal(prevented2, 0, 'xlsx 不拦 Ctrl+滚轮');
  inst.destroy();
  inst2.destroy();
});

test('destroy：停 poller、作废销毁信号、销毁渲染器、卸 React 根；离屏实例不上报关闭', async () => {
  const log = [];
  core.registerRenderer('md', () => makeRenderer(log));
  const t0 = shell.mounts.length;
  const u0 = shell.unmounts;
  const inst = await core.mount(mkEl('div'), { path: 'D:/a/b.md' });
  await inst.ready;
  const sig = inst._signal;
  inst.ready = null;
  const statBefore = fetchLog.filter((f) => f[0].startsWith('/api/doc/stat')).length;
  inst.destroy();
  assert.equal(sig.aborted, true, '销毁信号已作废');
  assert.equal(inst._poller, null);
  assert.equal(inst._store, null, '壳仓库一并释放');
  assert.ok(log.includes('destroy'));
  assert.equal(shell.unmounts, u0 + 1);
  assert.equal(inst.bodyEl, null);
  assert.equal(fetchLog.filter((f) => f[0].startsWith('/api/doc/stat')).length, statBefore, '停轮询后不再查 stat');
  assert.equal(fetchLog.filter((f) => f[0] === '/api/doc/report_view').length, 0, '主界面实例销毁不上报空视图');
  void t0;
});

test('挂载失败：未知类型拒绝；壳渲染层没挂上时显报（不静默空转）', async () => {
  await assert.rejects(() => core.mount(mkEl('div'), { path: 'D:/a/unknown' }), /不支持的文档类型/);
  core.registerRenderer('md', () => makeRenderer([]));
  const st = await web('doc/view/core-state.js');
  const prev = st.docShellApi.mountShell;
  st.docShellApi.mountShell = null;
  try {
    await assert.rejects(() => core.mount(mkEl('div'), { path: 'D:/a/b.md' }), /面板壳渲染层未挂载/);
  } finally {
    st.docShellApi.mountShell = prev;
  }
});
