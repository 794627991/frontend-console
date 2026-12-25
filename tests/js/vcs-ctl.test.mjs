// 批 10（版本管理 React 迁移）控制器测试：vcs-panel.js 的数据流 / 面板交互 / 提交弹窗 / SSH 远端弹窗 /
// 对话框关闭与在途过期。渲染层用替身（vcs-view.js 不挂 React 根）：只测控制器把状态推给哪些仓库、
// 发了哪些请求、过期的响应有没有落。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { stubWeb, web } from './helpers/load-web.mjs';
import { fakeFetch, tick } from './helpers/async-rig.mjs';

// ---- 假 DOM ----
function mkEl(tag) {
  const e = {
    tagName: (tag || 'div').toUpperCase(), id: '', className: '', innerHTML: '', textContent: '', value: '',
    isConnected: true, style: {}, dataset: {}, children: [], listeners: {}, found: new Map(),
    classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, toggle(c, on) { if (on === undefined) on = !this._s.has(c); if (on) this._s.add(c); else this._s.delete(c); }, contains(c) { return this._s.has(c); } },
    appendChild(c) { e.children.push(c); c.parentNode = e; return c; },
    remove() { e.isConnected = false; },
    focus() {}, addEventListener(t, fn) { (e.listeners[t] = e.listeners[t] || []).push(fn); },
    removeEventListener() {},
    contains(x) { return x === e || e.children.includes(x); },
    querySelector(sel) { const list = e.querySelectorAll(sel); return list[0] || (sel.charAt(0) === '[' || sel.charAt(0) === '#' ? mkEl('x') : null); },
    querySelectorAll(sel) { return e.found.get(sel) || []; },
  };
  return e;
}
const docListeners = {};
globalThis.window = globalThis.window || {};
globalThis.document = {
  body: mkEl('body'),
  createElement: (tag) => mkEl(tag),
  getElementById: (id) => (id === 'hgVcsRemoteDlg' ? (globalThis.document.body.children.find(c => c.id === 'hgVcsRemoteDlg') || null) : null),
  contains: (x) => !!(x && x.isConnected),
  addEventListener(t, fn) { (docListeners[t] = docListeners[t] || []).push(fn); },
  removeEventListener(t, fn) { docListeners[t] = (docListeners[t] || []).filter(x => x !== fn); },
};
const ls = new Map();
globalThis.localStorage = { getItem: (k) => (ls.has(k) ? ls.get(k) : null), setItem: (k, v) => ls.set(k, String(v)), removeItem: (k) => ls.delete(k) };
globalThis.CSS = { escape: (s) => s };
let ACTIVE = 'other';
const banners = [];
const hgCalls = [];
const modalReg = { add(ov, close, host) { (modalReg.m ||= new Map()).set(ov, { close, host }); }, del(ov) { if (modalReg.m) modalReg.m.delete(ov); }, closeAll(h) { modalReg.closed = h; } };
let modalAnswer = false;
const tabsRef = { el: Object.assign(mkEl('tabs'), { insertBefore() {} }) };
const termAreaRef = { el: Object.assign(mkEl('termArea'), { querySelector: () => null }) };
const registered = { kinds: {}, disposed: [] };

stubWeb('core/util.js', `
export const esc = (s) => String(s == null ? '' : s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
export const showBanner = (t) => { globalThis.__banners.push(t); };
export const connections = globalThis.__conns;
export const tabs = globalThis.__tabs;
export const termArea = globalThis.__termArea;
export const activePortId = 'other';
`);
stubWeb('core/tabs.js', `
export function _initTabDrag() {}
export function addTabDisposed(fn) { globalThis.__registered.disposed.push(fn); }
export function registerTabKind(k, spec) { globalThis.__registered.kinds[k] = spec; }
export function switchTab(pid) { globalThis.__switched = pid; }
export function tabClose() {}
export function tabSignal() { return new AbortController().signal; }
`);
stubWeb('term/sidebar.js', `export function refreshSidebar() {}`);
stubWeb('editor/diff-viewer.js', `export function buildDiffViewerTab(a, b) { globalThis.__diffCalls.push([a, b]); }`);
stubWeb('harness/base.js', `export const _HG = globalThis.__HG;`);
stubWeb('harness/modal.js', `
export const _hgModalReg = globalThis.__modalReg;
export function hgModal(title, body, buttons) { globalThis.__hgCalls.push({ title, body, buttons }); return Promise.resolve(globalThis.__modalAnswer); }
export function hgModalTrack(ov, close) { globalThis.__tracked.push(ov); const reg = globalThis.__modalReg; const wrapped = (v) => { try { reg.del(ov); } catch (_) {} close(v); }; reg.add(ov, wrapped, 'vcs:panel'); return wrapped; }
`);
stubWeb('core/timers.js', `export function interval(fn, ms, signal) { globalThis.__timers.push({ fn, ms, signal }); return 1; } export function timeout() { return 0; }`);
// 周期轮询走 core/poll.js 的 poller：只记下建出来的 poller（fn / opts），不排真定时器
stubWeb('core/poll.js', `export function poller(fn, opts) { const h = { fn, opts, stopped: 0, poke() {}, stop() { h.stopped++; } }; globalThis.__pollers.push(h); return h; }`);
// 渲染层替身：只登记挂载函数，不开 React 根（控制器在 vcsApi 挂载为空时只推仓库）
stubWeb('vcs/vcs-view.js', `
import { vcsApi } from './vcs-state.js';
vcsApi.mountPanel = (host, store, ctl) => { globalThis.__panelHost = host; globalThis.__panelCtl = ctl; return { unmount() { globalThis.__panelUnmounted = true; } }; };
vcsApi.mountHist = (ov, store, ctl) => { globalThis.__histOv = ov; globalThis.__histCtl = ctl; return { root: {}, unmount() { globalThis.__histUnmounted = true; } }; };
vcsApi.mountCommit = (ov, store, ctl) => { globalThis.__commitOv = ov; globalThis.__commitCtl = ctl; return { root: {}, unmount() { globalThis.__commitUnmounted = true; } }; };
vcsApi.mountRemote = (host, store, ctl) => { globalThis.__remoteCtl = ctl; const ov = host.children[host.children.length - 1]; globalThis.__remoteOv = ov; return { ov, unmount() { globalThis.__remoteUnmounted = true; ov.remove(); } }; };
vcsApi.mountDialogs = (ctl) => { globalThis.__dlgCtl = ctl;
  const parts = { '.hg-vcs-rdlg': { querySelector: (s) => parts[s] || null }, '.hg-vcs-rdlg-body': { querySelectorAll: () => [] }, '.hg-vcs-rdlg-acts': { querySelectorAll: () => [], querySelector: () => null } };
  globalThis.__dlgParts = parts;
  const host = { querySelector: (s) => parts[s] || null }; return { host, root: {} }; };
vcsApi.flush = (fn) => fn();
`);

globalThis.__banners = banners; globalThis.__modalReg = modalReg; globalThis.__hgCalls = hgCalls;
globalThis.__modalAnswer = false; globalThis.__tracked = []; globalThis.__timers = []; globalThis.__diffCalls = [];
globalThis.__pollers = [];
globalThis.__conns = {}; globalThis.__tabs = tabsRef.el; globalThis.__termArea = termAreaRef.el;
globalThis.__HG = { cwd: null, sessions: [] };
globalThis.__registered = registered;

// fetch 可控：每趟请求挂起，测试决定回什么
const fx = fakeFetch();
let fetchImpl = fx.fetch;
globalThis.fetch = (url, opts) => fetchImpl(url, opts);

const state = await web('vcs/vcs-state.js');
const panel = await web('vcs/vcs-panel.js');
const pure = await web('vcs/vcs-pure.js');
// vcs-panel 顶层登记了 vcs 类型的 onActivate 与关闭通知；vcs-git-ops 之后加载（登记对话框入口）
const ops = await web('vcs/vcs-git-ops.js');

const bodyOf = (i) => (fx.queue[i] && fx.queue[i].body ? JSON.parse(fx.queue[i].body) : {});
const find = (head, pred = () => true, from = 0) => fx.queue.findIndex((q, i) => i >= from && q.url === head && pred(q));
const reply = (i, j) => fx.reply(i, j);

test('控制器：装载后登记了 vcs tab 的激活钩子、关闭通知与操作层入口', () => {
  assert.equal(typeof registered.kinds.vcs.onActivate, 'function');
  assert.equal(registered.disposed.length, 1);
  for (const k of ['dlgClose', 'confirm', 'branchDialog', 'stashDialog', 'tagsDialog', 'discardSelected', 'reload', 'reloadLog']) {
    assert.equal(typeof state.VCS_OPS[k], 'function', 'VCS_OPS.' + k);
  }
  assert.equal(state.VCS.root, '', '未打开面板前不动全局状态');
});

test('控制器：开面板 → 拉根候选 → 拉状态 → 快照推给面板仓库；无工程时显示空态', async () => {
  const conn = panel.buildVcsPanelTab();
  assert.equal(conn.portId, 'vcs:panel');
  assert.equal(globalThis.__switched, 'vcs:panel');
  assert.ok(globalThis.__panelHost, 'React 根挂上了');
  assert.equal(globalThis.__conns['vcs:panel'], conn);
  const iRoots = find('/api/tree/roots');
  assert.ok(iRoots >= 0);
  globalThis.__HG.cwd = 'D:/工程';
  await reply(iRoots, { ok: true, roots: ['D:/工程', 'D:/另一个'] });
  assert.equal(state.VCS.root, 'D:/工程', 'Claude 当前工程在候选里就用它');
  assert.deepEqual(state.panelStore.get().roots, ['D:/工程', 'D:/另一个']);
  assert.equal(ls.get('hg-vcs-root'), 'D:/工程');
  const iSt = find('/api/vcs/status');
  assert.deepEqual(bodyOf(iSt).root, 'D:/工程');
  await reply(iSt, { ok: true, vcs: 'git', tool: true, branch: 'main', files: [{ rel: 'a.js', st: 'M' }] });
  const snap = state.panelStore.get();
  assert.equal(snap.busy, false);
  assert.equal(snap.data.branch, 'main');
  assert.equal(snap.data.files.length, 1);
  // 激活后后台补拉最近提交
  const iLog = find('/api/vcs/log');
  assert.deepEqual(bodyOf(iLog), { root: 'D:/工程', limit: 100 });
  await reply(iLog, { ok: true, commits: [{ rev: 'r1', msg: '一' }], total: 1 });
  assert.deepEqual(state.panelStore.get().log.map(c => c.rev), ['r1']);
  assert.equal(state.panelStore.get().total, 1);
  // 60s 轻轮询走 core/poll.js 的 poller：间隔 60000、首拍不立刻发、带可见性判据与销毁信号
  assert.equal(globalThis.__pollers.length, 1);
  assert.equal(globalThis.__pollers[0].opts.ms, 60000);
  assert.equal(globalThis.__pollers[0].opts.immediate, false);
  assert.equal(typeof globalThis.__pollers[0].opts.visible, 'function');
  assert.equal(globalThis.__pollers[0].opts.visible(), false, '不在前台时那一拍跳过');
  assert.ok(globalThis.__pollers[0].opts.signal && globalThis.__pollers[0].opts.signal.aborted === false);
});

test('控制器：切工程先作废在途扫描链、清空展开态与勾选、再拉新工程', async () => {
  state.VCS.sel = new Set(['a.js']);
  state.VCS.exp = new Set(['r1']);
  state.VCS.cfCache = new Map([['r1', []]]);
  // 切工程前发起一条改动扫描（在途）
  state.VCS.data = { vcs: 'svn', tool: true, changes_pending: true, files: [] };
  state.VCS.chgBusy = false;
  const from = fx.queue.length;
  panel._vcsReloadChanges();
  const iChg = find('/api/vcs/changes', (q) => JSON.parse(q.body).shallow === 1, from);
  assert.ok(iChg >= from, '扫描已发出');
  state.VCS.chgBusy = false;   // 测试里直接切工程（不等这条链收尾）
  assert.equal(typeof globalThis.__panelCtl, 'object', 'mountPanel 应收到 ctl');
  globalThis.__panelCtl.switchRoot('D:/另一个');
  assert.equal(state.VCS.root, 'D:/另一个');
  assert.equal(ls.get('hg-vcs-root'), 'D:/另一个');
  assert.equal(state.VCS.sel.size, 0);
  assert.equal(state.VCS.exp.size, 0);
  assert.equal(state.VCS.cfCache.size, 0, '清单缓存换新 Map');
  assert.equal(state.panelStore.get().data, null);
  // 旧链的顶层次迟到返回：不落数据（作废了），且旧链收尾不重臂
  await reply(iChg, { ok: true, files: [{ rel: '旧.js', st: 'M' }], shallow_skipped: 0 });
  assert.equal(state.VCS.data, null, '切工程后旧工程在途的扫描不落地');
  assert.equal(state.VCS.chgBusy, false);
  // 新一轮 reload 先拉根候选，再拉新工程状态
  const iRoots2 = find('/api/tree/roots', () => true, iChg + 1);
  assert.ok(iRoots2 > iChg);
  await reply(iRoots2, { ok: true, roots: ['D:/工程', 'D:/另一个'] });
  const iSt2 = find('/api/vcs/status', (q) => JSON.parse(q.body).root === 'D:/另一个', iRoots2 + 1);
  assert.ok(iSt2 > iChg, '切工程后拉新工程状态');
  await reply(iSt2, { ok: true, vcs: 'git', tool: true, branch: 'dev', files: [] });
  // 切工程同时就发起了回补（不等状态回来）
  const iLog2 = find('/api/vcs/log', (q) => JSON.parse(q.body).root === 'D:/另一个', iChg + 1);
  assert.ok(iLog2 > iChg);
  await reply(iLog2, { ok: true, commits: [{ rev: 'n1', msg: '新' }], total: 1 });
  assert.deepEqual(panel.VCS.log.map(c => c.rev), ['n1']);
});

test('控制器：最近提交点行展开（走缓存 / 在途去重 / 失败提示），勾选与未版本控制折叠推快照', async () => {
  const ctl = globalThis.__panelCtl;
  state.VCS.log = [{ rev: 'n1', msg: '新' }];
  ctl.toggleExp('n1');
  assert.equal(state.VCS.exp.has('n1'), true);
  assert.match(state.panelStore.get().cfHtml.n1, /加载中…/);
  const iCf = find('/api/vcs/commit_files', (q) => JSON.parse(q.body).rev === 'n1');
  assert.ok(iCf >= 0);
  ctl.toggleExp('n2');   // 并发另一个提交
  const iCf2 = find('/api/vcs/commit_files', (q) => JSON.parse(q.body).rev === 'n2');
  assert.ok(iCf2 > iCf);
  await reply(iCf, { ok: true, files: [{ path: 'x.js', st: 'M', ins: 1, del: 2 }] });
  assert.deepEqual(state.VCS.cfCache.get('n1'), [{ path: 'x.js', st: 'M', ins: 1, del: 2 }]);
  assert.match(state.panelStore.get().cfHtml.n1, /data-path="x\.js"/);
  assert.match(state.panelStore.get().cfHtml.n2, /加载中…/, '并发展开的另一个还停在加载中');
  await reply(iCf2, { ok: false, err: '坏' });
  assert.match(state.panelStore.get().cfHtml.n2, /坏/);
  ctl.toggleExp('n1');   // 再点收起
  assert.equal(state.VCS.exp.has('n1'), false);
  ctl.toggleExp('n1');   // 再展开：走缓存，不发请求
  const cfCount = fx.queue.filter(q => q.url === '/api/vcs/commit_files').length;
  ctl.toggleExp('n3');
  ctl.toggleExp('n1');
  assert.equal(fx.queue.filter(q => q.url === '/api/vcs/commit_files').length, cfCount + 1, '缓存的 n1 不再拉');
  await reply(find('/api/vcs/commit_files', (q) => JSON.parse(q.body).rev === 'n3', fx.queue.length - 3), { ok: true, files: [] });
  // 勾选
  ctl.toggleFile('x.js', true);
  assert.equal(state.VCS.sel.has('x.js'), true);
  assert.equal(state.panelStore.get().selSize, 1);
  ctl.toggleFile('x.js', false);
  assert.equal(state.panelStore.get().selSize, 0);
  // 未版本控制折叠（svn）
  state.VCS.data = { vcs: 'svn', tool: true, files: [{ rel: 'u', st: '?' }] };
  ctl.toggleUnv();
  assert.equal(state.panelStore.get().showUnv, true);
  ctl.toggleUnv();
  assert.equal(state.panelStore.get().showUnv, false);
  ctl.toggleFile('x.js', false);
});

test('控制器：改动扫描（远端全量一段就收：不补扫二段、不置 pending）', async () => {
  state.VCS.root = 'D:/工程';
  state.VCS.data = { vcs: 'svn', tool: true, changes_pending: true };
  state.VCS.chgBusy = false; state.VCS.chgRetry = 0;
  const from = fx.queue.length;
  panel._vcsReloadChanges();
  assert.equal(state.VCS.chgBusy, true);
  assert.equal(state.panelStore.get().chgBusy, true);
  const i1 = find('/api/vcs/changes', (q) => JSON.parse(q.body).shallow === 1, from);
  assert.ok(i1 >= from);
  await reply(i1, { ok: true, files: [{ rel: '顶', st: 'M' }], shallow_skipped: true });
  assert.deepEqual(state.VCS.data.files.map(f => f.rel), ['顶']);
  assert.equal(state.VCS.data.changes_shallow, false);
  assert.equal(state.VCS.data.changes_pending, false);
  assert.equal(state.VCS.chgBusy, false);
  assert.equal(state.panelStore.get().chgBusy, false);
  assert.equal(find('/api/vcs/changes', (q) => JSON.parse(q.body).shallow === 0, from), -1, '远端全量不补扫二段');
});

test('控制器：提交弹窗（登记收口、空说明拦截、提交后清勾选；收口表关闭连 React 根一起卸）', async () => {
  state.VCS.root = 'D:/R';
  state.VCS.data = { vcs: 'git', tool: true, files: [{ rel: 'a.js', st: 'M' }, { rel: 'b.js', st: '?' }] };
  state.VCS.sel = new Set(['a.js', 'b.js']);
  const ctl = globalThis.__panelCtl;
  ctl.commit();
  const st = state.commitStore.get();
  assert.equal(st.open, true);
  assert.match(st.title, /提交 2 个文件（git）/);
  assert.match(st.listHtml, /a\.js/);
  assert.match(st.newHtml, /其中 1 个新文件将自动 git add 纳入/);
  assert.ok(globalThis.__commitOv, '挂进 body 的遮罩');
  assert.equal(globalThis.__tracked.includes(globalThis.__commitOv), true, '登记了收口表');
  assert.ok(modalReg.m && modalReg.m.has(globalThis.__commitOv));
  const cctl = globalThis.__commitCtl;
  cctl.doCommit();
  assert.equal(banners[banners.length - 1], '提交说明必填');
  assert.equal(state.commitStore.get().open, true, '空说明不关窗');
  cctl.setMsg('  修一个错  ');
  cctl.doCommit();
  assert.equal(state.commitStore.get().open, false);
  assert.equal(globalThis.__commitUnmounted, true);
  assert.equal(globalThis.__commitOv.isConnected, false);
  assert.equal(modalReg.m.has(globalThis.__commitOv), false, '手动关也退册');
  const iC = find('/api/vcs/commit', () => true, fx.queue.length - 1);
  assert.deepEqual(bodyOf(iC), { root: 'D:/R', paths: ['a.js', 'b.js'], message: '修一个错' });
  await reply(iC, { ok: true, rev: 'abc123' });
  assert.equal(state.VCS.sel.size, 0, '提交成功清勾选');
  assert.match(banners[banners.length - 1], /已提交 abc123/);
});

test('控制器：SSH 远端弹窗（探测 → 渲染字段 → 保存/测试/断开；重开旧弹窗在途结果作废）', async () => {
  state.VCS.root = 'D:/另一个';
  state.VCS.data = { vcs: 'svn', tool: true, remote_used: 'smb' };
  const ctl = globalThis.__panelCtl;
  ctl.remote();
  assert.equal(state.remoteStore.get().open, true);
  assert.equal(state.remoteStore.get().loading, true);
  const iP = find('/api/vcs/remote/probe', () => true, fx.queue.length - 1);
  const ov1 = globalThis.__remoteOv;
  await reply(iP, { ok: true, is_network: true, configured: false, drive: 'Z:', hint: '回退原因', profiles: [{ id: 1, host: 'h1', user: 'u1', port: 2222, auth: 'key', key_path: 'k.pem' }], entry: {} });
  const st = state.remoteStore.get();
  assert.equal(st.loading, false);
  assert.equal(st.profileId, '1');
  assert.equal(st.newConn, false);
  assert.equal(st.fields.host, 'h1');
  assert.equal(st.fields.port, '2222');
  assert.equal(st.fields.auth, 'key');
  assert.equal(st.fields.key_path, 'k.pem');
  assert.match(st.msg, /回退原因/);
  // 测试连接：保存 → 测试 两步
  globalThis.__remoteCtl.act('test');
  const iSave = find('/api/vcs/remote/save', () => true, iP + 1);
  assert.equal(bodyOf(iSave).profile_id, 1);
  assert.equal(bodyOf(iSave).enabled, true);
  await reply(iSave, { ok: true });
  assert.equal(state.remoteStore.get().msg, '正在测试连接…');
  const iTest = find('/api/vcs/remote/test', () => true, iSave + 1);
  await reply(iTest, { ok: true, latency_ms: 12, svn_version: '1.14' });
  assert.match(state.remoteStore.get().msg, /连接成功（12 ms）/);
  assert.equal(state.remoteStore.get().busy, false);
  // 断开：落 asked 键、关窗
  globalThis.__remoteCtl.act('del');
  const iDel = find('/api/vcs/remote/delete', () => true, iTest + 1);
  await reply(iDel, { ok: true });
  assert.equal(state.remoteStore.get().open, false);
  assert.equal(ls.get('hg-vcs-ssh-asked:D:/另一个'), '1');
  assert.equal(globalThis.__remoteUnmounted, true);
  // 重开：旧探测结果迟到不写
  ctl.remote();
  const iP2 = find('/api/vcs/remote/probe', () => true, iDel + 1);
  const ov2 = globalThis.__remoteOv;
  ctl.remote();   // 立刻重开，取代上一个
  const iP3 = find('/api/vcs/remote/probe', () => true, iP2 + 1);
  await reply(iP3, { ok: true, is_network: false, configured: false, drive: 'D:', profiles: [], entry: {} });
  assert.equal(state.remoteStore.get().loading, false);
  await reply(iP2, { ok: true, is_network: true, configured: true, drive: 'Z:', profiles: [], entry: { remote_root: '/old' } });
  assert.equal(state.remoteStore.get().probe.is_network, false, '被取代的旧探测不覆盖');
  assert.equal(state.remoteStore.get().remoteRoot, '');
  globalThis.__remoteCtl.act('cancel');
  assert.equal(state.remoteStore.get().open, false);
  assert.equal(globalThis.__remoteUnmounted, true);
  assert.equal(ov1.isConnected, false, '旧弹窗 DOM 已摘');
  assert.equal(ov2.isConnected, false, '旧弹窗 DOM 已摘');
});

test('控制器：关闭面板收尾（弹窗、确认框表、定时器、React 根），之后到的回调不再动界面', () => {
  state.VCS.data = { vcs: 'git', tool: true };
  state.VCS.out = 'out';
  registered.disposed[0]({ meta: { kind: 'vcs' } });
  assert.equal(modalReg.closed, 'vcs:panel');
  assert.equal(globalThis.__panelUnmounted, true);
  assert.equal(state.VCS.data, null);
  assert.equal(state.VCS.out, '');
  assert.equal(globalThis.__pollers[0].stopped, 1, '轻轮询 poller 已停');
  assert.equal(globalThis.__pollers[0].opts.signal.aborted, true, '轻轮询的销毁信号作废');
  assert.equal(state.panelStore.get().data, null);
  // 别的类型的 tab 关闭不触发
  registered.disposed[0]({ meta: { kind: 'editor' } });
});

test('控制器：操作层对话框（分支 / Stash / 标签）壳与正文、关闭收确认框', async () => {
  state.VCS.data = { vcs: 'git', tool: true, branch: 'main' };
  state.VCS.root = 'D:/R';
  ops._vcsBranchDialog();
  assert.equal(state.dlgStore.get().open, true);
  assert.equal(state.dlgStore.get().title, '分支');
  assert.ok(state.dlgStore.get().bodyHtml.includes('读取分支列表…'));
  const iB = find('/api/vcs/branches', () => true, fx.queue.length - 1);
  assert.deepEqual(bodyOf(iB), { root: 'D:/R' });
  // 在途结果：对话框关了之后才回来，不写仓库
  globalThis.__dlgCtl.closeDlg();
  assert.equal(state.dlgStore.get().open, false);
  const beforeClose = state.dlgStore.get();
  await reply(iB, { ok: true, local: [{ name: 'main', current: true, rev: 'abc', subject: 's' }], remote: [] });
  assert.equal(state.dlgStore.get().bodyHtml, beforeClose.bodyHtml, '关了之后在途结果不写');
  // 重开：正常画
  ops._vcsBranchDialog();
  const iB2 = find('/api/vcs/branches', () => true, iB + 1);
  await reply(iB2, { ok: true, local: [{ name: 'main', current: true, rev: 'abc', subject: 's' }], remote: [] });
  assert.match(state.dlgStore.get().bodyHtml, /hg-vcs-brrow cur/);
  // svn 下不打开
  state.VCS.data = { vcs: 'svn', tool: true };
  ops._vcsStashDialog();
  assert.match(banners[banners.length - 1], /svn 无 stash/);
  state.VCS.data = { vcs: 'git', tool: true };
  ops._vcsStashDialog();
  assert.equal(state.dlgStore.get().title, 'Stash 暂存');
  const iS = find('/api/vcs/stash', () => true, iB2 + 1);
  await reply(iS, { ok: true, stashes: [] });
  assert.match(state.dlgStore.get().bodyHtml, /暂无 stash/);
  // 关闭对话框：React 壳的关闭回调走 dlgStore
  globalThis.__dlgCtl.closeDlg();
  assert.equal(state.dlgStore.get().open, false);
});

test('控制器：确认框（cfmStore 开/选/取消），关闭对话框时一并收掉', () => {
  let got = 'pending';
  state.VCS_OPS.confirm('丢弃工作区改动（不可逆）', '<b>1</b> 个文件', '确认丢弃').then(v => { got = v; });
  return tick().then(() => {
    assert.equal(state.cfmStore.get().open, true);
    assert.equal(state.cfmStore.get().title, '丢弃工作区改动（不可逆）');
    assert.equal(state.cfmStore.get().buttons.length, 2);
    globalThis.__dlgCtl.cfmPick(1);
    return tick().then(() => {
      assert.equal(got, true);
      assert.equal(state.cfmStore.get().open, false);
    });
  });
});

test('控制器：提交历史弹窗壳走 ctl 回调（页大小 / 图形 / 快捷档 / 刷新 / 关闭），关闭先卸根再摘遮罩', async () => {
  state.VCS.root = 'D:/工程';
  state.VCS.data = { vcs: 'git', tool: true, branch: 'main', files: [] };
  state.VCS.log = [];
  panel._vcsHistOpen();
  assert.equal(state.histStore.get().open, true);
  assert.equal(state.histStore.get().vcs, 'git');
  assert.equal(state.histStore.get().size, 20);
  assert.ok(globalThis.__histOv.isConnected);
  assert.equal(globalThis.__histOv.className, 'hg-modal-ov');
  assert.ok(globalThis.__histCtl, 'mountHist 收到 ctl');
  const ctl = globalThis.__histCtl;
  const from = fx.queue.length;
  ctl.size('50');
  assert.equal(state.histStore.get().size, 50, '页大小写回仓库（受控）');
  assert.equal(ls.get('hg-vcs-histsize'), '50');
  assert.equal(state.histStore.get().graph, false, '初始图形开关关');
  ctl.graph();
  assert.equal(state.histStore.get().graph, true, '图形开关写回仓库（受控）');
  const iG = find('/api/vcs/log', (q) => JSON.parse(q.body).graph === 1, from);
  assert.ok(iG >= from, '图形模式带 --graph --all 取数');
  assert.deepEqual(bodyOf(iG).all, 1);
  assert.equal(bodyOf(iG).limit, 50);
  await reply(iG, { ok: true, commits: [{ rev: 'g1', graph: '* ', msg: 'm' }] });
  ctl.chip('7d');
  assert.equal(state.histStore.get().chipOn, '7d');
  assert.equal(state.histStore.get().clearShow, true, '有筛选后清除按钮可见');
  const iQ = find('/api/vcs/log', (q) => JSON.parse(q.body).since, from);
  assert.ok(iQ >= from);
  assert.equal(bodyOf(iQ).graph, 1, '查询带着图形模式');
  await reply(iQ, { ok: true, commits: [] });
  ctl.prev();
  ctl.next();
  ctl.refresh();
  assert.ok(find('/api/vcs/log', (q) => JSON.parse(q.body).since && JSON.parse(q.body).skip === 0, fx.queue.length - 3) >= 0, '查询态点 ⟳ 走 fetch(reset)');
  ctl.close();
  assert.equal(globalThis.__histUnmounted, true, '关闭先卸 React 根');
  assert.equal(globalThis.__histOv.isConnected, false);
  assert.equal(state.histStore.get().open, false, '关闭后仓库的 open 复位');
});

test('控制器：Push 与丢弃改动确认走 cfmStore（取消不发写请求）', async () => {
  state.VCS.data = { vcs: 'git', tool: true, branch: 'main', files: [{ rel: 'a.js', st: 'M' }, { rel: 'b.js', st: 'M' }] };
  state.VCS.sel = new Set(['a.js', 'b.js']);
  const before = fx.queue.length;
  state.VCS_OPS.discardSelected();
  await tick();
  assert.equal(state.cfmStore.get().open, true);
  assert.match(state.cfmStore.get().bodyHtml, /a\.js/);
  globalThis.__dlgCtl.cfmPick(0);
  await tick(); await tick();
  assert.equal(state.cfmStore.get().open, false);
  assert.equal(fx.queue.length, before, '取消不发丢弃请求');
  // Push：确认框走 cfmStore，取消同样不发请求
  globalThis.__panelCtl.push();
  await tick();
  assert.equal(state.cfmStore.get().open, true);
  assert.match(state.cfmStore.get().title, /Push 推送到远端/);
  assert.match(state.cfmStore.get().bodyHtml, /git push origin main/);
  globalThis.__dlgCtl.cfmDismiss();
  await tick(); await tick();
  assert.equal(state.cfmStore.get().open, false);
  assert.equal(fx.queue.length, before);
});

test('控制器：_vcsReload 过期拍——作废后迟到的失败不把面板盖成错误块（live 判据对成功与失败两条路都管用）', async () => {
  state.VCS.root = 'D:/工程';
  state.VCS.data = { vcs: 'git', tool: true, branch: 'main', files: [] };
  let live = true;
  const from = fx.queue.length;
  const p = panel._vcsReload(true, () => live);
  const iRoots = find('/api/tree/roots', () => true, from);
  assert.ok(iRoots >= from);
  await reply(iRoots, { ok: true, roots: ['D:/工程'] });
  const iSt = find('/api/vcs/status', () => true, iRoots + 1);
  assert.ok(iSt > iRoots, '状态请求已发出');
  live = false;   // 看门狗 / 新拍到的作废判据
  await fx.fail(iSt, new Error('网络中断(迟到)'));
  await p;
  assert.equal(state.VCS.data.branch, 'main', '过期的失败拍不覆盖当前数据');
  assert.equal(state.VCS.data.err, undefined, '不出错误块');
  assert.equal(state.VCS.busy, false);
});

test('控制器：手动刷新与在途轻拍乱序——后回的旧拍不覆盖新数据，忙态由最新一趟收', async () => {
  state.VCS.root = 'D:/工程';
  state.VCS.data = { vcs: 'git', tool: true, branch: 'OLD', files: [] };
  const from = fx.queue.length;
  const pOld = panel._vcsReload(true, () => true);   // 在途轻拍（仍有效）
  const iRootsOld = find('/api/tree/roots', () => true, from);
  await reply(iRootsOld, { ok: true, roots: ['D:/工程'] });
  const iStOld = find('/api/vcs/status', () => true, iRootsOld + 1);
  const pNew = panel._vcsReload();                   // 手动刷新：一开始旧拍就过期
  const iRootsNew = find('/api/tree/roots', () => true, iStOld + 1);
  await reply(iRootsNew, { ok: true, roots: ['D:/工程'] });
  const iStNew = find('/api/vcs/status', () => true, iRootsNew + 1);
  await reply(iStNew, { ok: true, vcs: 'git', tool: true, branch: 'NEW', files: [] });
  await pNew;
  assert.equal(state.VCS.data.branch, 'NEW');
  await reply(iStOld, { ok: true, vcs: 'git', tool: true, branch: 'OLD', files: [] });
  await pOld;
  assert.equal(state.VCS.data.branch, 'NEW', '后回的旧拍不覆盖新数据');
  assert.equal(state.VCS.busy, false);
});

test('控制器：state not_wc 的 code 原样落进状态（前端据它区分「非版本控制目录」与真失败）', async () => {
  state.VCS.root = 'D:/工程';
  const from = fx.queue.length;
  panel._vcsReload();
  const iRoots = find('/api/tree/roots', () => true, from);
  await reply(iRoots, { ok: true, roots: ['D:/工程'] });
  const iSt = find('/api/vcs/status', () => true, iRoots + 1);
  await reply(iSt, { ok: false, err: '该目录不是 git / svn 工作副本', code: 'not_wc' });
  assert.equal(state.VCS.data.code, 'not_wc');
  assert.equal(state.VCS.data.vcs, null);
  assert.equal(state.VCS.busy, false);
});

test('控制器：轻拍被看门狗作废（请求挂死）后，下一拍接管忙态并照常发请求', async () => {
  state.VCS.root = 'D:/工程';
  state.VCS.data = { vcs: 'git', tool: true, branch: 'main', files: [] };
  state.VCS.busy = false;
  // 前序用例已关面板（_vpAlive=false、poller 停）：先清掉测试桩连接表里的旧单例，再重开面板建新 poller
  delete globalThis.__conns['vcs:panel'];
  const from0 = fx.queue.length;
  { const c = panel.buildVcsPanelTab(); void c; }
  const iR0 = find('/api/tree/roots', () => true, from0);
  await reply(iR0, { ok: true, roots: ['D:/工程'] });
  const iS0 = find('/api/vcs/status', () => true, iR0 + 1);
  await reply(iS0, { ok: true, vcs: 'git', tool: true, branch: 'main', files: [] });
  const iL0 = find('/api/vcs/log', () => true, iS0 + 1);
  if (iL0 > 0) await reply(iL0, { ok: true, commits: [], total: 0 });
  const p = globalThis.__pollers[globalThis.__pollers.length - 1];
  const from = fx.queue.length;
  p.opts.visible = () => true;   // 模拟面板在前台
  let live1 = true;
  const r1 = p.fn(() => live1);   // 第 1 拍：请求发出并挂起
  const iRoots1 = find('/api/tree/roots', () => true, from);
  assert.ok(iRoots1 >= from && state.VCS.busy, '第 1 拍在途、忙态为真');
  live1 = false;                   // 看门狗作废票（请求仍未 settle）
  const r2 = p.fn(() => true);     // 第 2 拍：上一拍已作废 → 不该被 busy 挡死
  const iRoots2 = find('/api/tree/roots', () => true, iRoots1 + 1);
  assert.ok(iRoots2 > iRoots1, '第 2 拍发出了新请求（接管恢复）');
  await reply(iRoots2, { ok: true, roots: ['D:/工程'] });
  const iSt2 = find('/api/vcs/status', () => true, iRoots2 + 1);
  await reply(iSt2, { ok: true, vcs: 'git', tool: true, branch: 'NEW', files: [] });
  await r2;
  assert.equal(state.VCS.data.branch, 'NEW');
  assert.equal(state.VCS.busy, false);
  await reply(iRoots1, { ok: true, roots: ['D:/工程'] });
  await r1;
  assert.equal(state.VCS.data.branch, 'NEW', '旧拍回来后不影响新数据');
  assert.equal(state.VCS.busy, false);
});
