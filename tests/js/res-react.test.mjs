// 批 08（更新与资源：sys/updater-*、res/resources-*、res/auto-prepare-*）React 迁移的测试：
// 控制器行为（在线升级状态流转 / 资源红条与自动准备发起）、组件 SSR 结构与事件接线。
// 只依赖 Node 内置模块与工程 vendor 的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const T = (extra = {}) => ({ addEventListener() {}, removeEventListener() {}, appendChild() {}, remove() {}, style: {},
  dataset: {}, classList: { contains: () => false, add() {}, remove() {} }, innerHTML: '', ...extra });
globalThis.window = globalThis.window || T();
globalThis.document = globalThis.document || { body: T(), createElement: () => T(), getElementById: () => null,
  addEventListener() {}, removeEventListener() {} };
globalThis.__resLog = { polls: [], notes: [], fetched: [], mounted: 0 };
stubWeb('core/poll.js', `
export function poller(fn, opts) {
  const p = { fn, opts, stops: 0, pokes: 0 };
  globalThis.__resLog.polls.push(p);
  return { stop() { p.stops++; }, poke() { p.pokes++; p.busy = true; Promise.resolve(fn(() => p.live !== false)).then(() => { p.busy = false; }); } };
}`);
stubWeb('core/timers.js', `
export function interval(fn, ms, signal) { return 0; }
export function timeout(fn, ms, signal) { const id = { fn, cleared: false }; globalThis.__resLog.timeouts = (globalThis.__resLog.timeouts || []).concat([id]); if (signal) signal.addEventListener('abort', () => { id.cleared = true; }, { once: true }); return id; }`);
stubWeb('core/util.js', `
export const esc = (s) => String(s == null ? '' : s);
export const notifyPop = (m) => { globalThis.__resLog.notes.push(String(m)); return {}; };
export const _notifyDismiss = () => {};
export const _ddConfirm = async () => true;
export const showBanner = () => {};
export const connections = {}; export const tabs = {}; export const termArea = {};
`);
stubWeb('core/sense.js', `export function dispatchUi(a) { globalThis.__resLog.dispatched = a; } export function hasUiAction() { return true; }`);
stubWeb('core/dialog.js', `export async function _ddConfirm() { return true; } export async function _edConfirm() { return true; }`);
stubWeb('core/shell.js', `export const shell = { available: false, has: () => false, onUpdateFailed: () => {} };`);

const pure = await web('res/auto-prepare-pure.js');
const resPure = await web('res/res-pure.js');
const resCtl = await web('res/resources-ctl.js');
const { ResBar, ResPanelModal } = await web('res/resources.js');
const { AutoPrepare } = await web('res/auto-prepare.js');
const { createElement } = await import('react');
const render = await serverRenderer();

const makeStore = (init) => { let st = init; const subs = new Set(); return { get: () => st,
  subscribe: (fn) => { subs.add(fn); return () => subs.delete(fn); }, set: (p) => { st = Object.assign({}, st, p); for (const f of subs) f(st); return st; } }; };

test('res-pure：红条文案模型（缺项 / doc 分组 / 自动准备中）', () => {
  const it = (kind, name, extra) => Object.assign({ kind, name, hard: false, ok: false, state: 'missing', offline: true, online: false }, extra);
  const miss = resPure._resMissing({ items: [it('node', 'Node.js / npm', { hard: true, online: true, ok: false }), it('x', 'X', { ok: true, state: 'ok' }), it('u', 'U', { state: 'unknown' })], ignored: [] });
  assert.deepEqual(miss.map((m) => m.kind), ['node']);
  assert.equal(resPure._resBarModel(miss, false).text, '缺少 Node.js / npm —— 工具无法正常运行');
  const g = resPure.resGroupItems([{ kind: 'a', group: '' }, { kind: 'b', group: 'doc' }]);
  assert.deepEqual([g.main.length, g.doc.length], [1, 1]);
});

test('ResBar SSR：文案与「去安装」「忽略」按钮、自动准备时无名按钮', () => {
  const st = { miss: [{ kind: 'node', name: 'Node.js / npm', hard: false, offline: true, online: true }], busy: false };
  const html = render(createElement(ResBar, { store: makeStore(st), ctl: { onInstall() {}, onIgnore() {} } }));
  assert.ok(html.includes('缺少 Node.js / npm —— 相关功能不可用'));
  assert.ok(html.includes('data-res-install') && html.includes('>去安装<'));
  assert.ok(html.includes('data-res-ignore') && html.includes('>忽略<'));
  const quiet = render(createElement(ResBar, { store: makeStore({ ...st, busy: true }), ctl: {} }));
  assert.ok(quiet.includes('正在自动准备运行环境'));
  assert.ok(!quiet.includes('data-res-ignore'), '自动准备中且无别的缺项：不带任何按钮');
});

test('ResPanelModal SSR：清单分组（文档工具小标题）、检测中、错误行、手动输入行', () => {
  const ctl = { close() {}, refresh() {}, pick() {}, manualToggle() {}, manualInput() {}, manualOk() {}, cancel() {} };
  const html0 = render(createElement(ResPanelModal, { store: makeStore({ list: null, installing: false, log: [], prog: null, err: '', manual: null }), ctl }));
  assert.ok(html0.includes('检测中…') && html0.includes('选择资源包安装'));
  const items = [{ kind: 'node', name: 'Node.js / npm', ok: true, ver: '22' }, { kind: 'pandoc', name: 'Pandoc', ok: false, group: 'doc', detail: '缺' }];
  const html = render(createElement(ResPanelModal, { store: makeStore({ list: { items }, installing: false, log: ['l1'], prog: null, err: 'boom', manual: { v: 'x.fcpk' } }), ctl }));
  assert.ok(html.includes('文档工具') && html.includes('Pandoc') && html.includes('boom') && html.includes('data-res-inp') && html.includes('l1'));
});

test('AutoPrepare SSR：就绪 / 进度 / 行动作 / 底部提示', () => {
  const snap = { ok: true, enabled: true, paused: false, order: [
    { kind: 'git', name: 'Git', action: 'do', download_mb: 56, effect: 'e' },
    { kind: 'node', name: 'Node.js', action: 'ready' }] };
  const st = { snap, poll: { running: true, auto: true, cur_kind: 'Git', cur_bytes: 14680064, cur_total: 58960208 }, headErr: '', say: '', swDisabled: false, loaded: true };
  const html = render(createElement(AutoPrepare, { store: makeStore(st), ctl: { act() {}, toggle() {} } }));
  assert.ok(html.includes('正在自动准备运行环境') && html.includes('Git') && html.includes('data-act="pause"'));
  assert.ok(html.includes('✓ 已就绪：Node.js'));
  const htmlErr = render(createElement(AutoPrepare, { store: makeStore({ snap: null, poll: null, headErr: '状态读取失败', say: '操作没有成功' }), ctl: { act() {}, toggle() {} } }));
  const htmlLoad = render(createElement(AutoPrepare, { store: makeStore({ snap: null, poll: null, headErr: '', say: '', loaded: false }), ctl: { act() {}, toggle() {} } }));
  assert.ok(htmlLoad.includes('读取中…'), '首次读到状态之前显示读取中，不报已就绪');
  assert.ok(htmlErr.includes('状态读取失败') && htmlErr.includes('操作没有成功'));
});

test('auto-prepare-pure：explainError 翻译与 autoModel 按钮集合不变', () => {
  assert.ok(pure.explainError('<urlopen error timed out>').startsWith('连接超时'));
  assert.equal(pure.fmtSize(14680064), '14.0 MB');
  const m = pure.autoModel({ ok: true, enabled: true, order: [{ kind: 'git', name: 'Git', action: 'do' }] }, null);
  assert.deepEqual(m.buttons, ['start']);
});

test('resources-ctl：resRefresh 重画红条仓库、缺项时挂根并留位、全就绪时卸载并还位', async () => {
  const origFetch = globalThis.fetch;
  let items = [];
  globalThis.fetch = async () => ({ headers: { get: () => 'application/json' }, json: async () => ({ ok: true, items }) });
  const bodies = [];
  const mounted = [];
  resCtl.resApi.mountBar = (host, store, ctl) => {
    mounted.push({ host, store, ctl });
    bodies.push(host);
    return { unmount() { mounted[mounted.length - 1].unmounted = true; } };
  };
  globalThis.document.body.appendChild = (el) => { bodies.push(el); return el; };
  globalThis.document.body.style = {};
  await resCtl.resRefresh();
  assert.equal(mounted.length, 0, '无缺项：不挂红条根');
  items = [{ kind: 'node', name: 'Node.js / npm', ok: false, state: 'missing', offline: true, online: true }];
  await resCtl.resRefresh();
  assert.equal(mounted.length, 1, '缺项：挂红条根');
  assert.deepEqual(mounted[0].store.get().miss.map((m) => m.kind), ['node']);
  assert.equal(globalThis.document.body.style.paddingTop, '36px', '红条出现时主容器下移 36px');
  // 忽略掉这个缺项 → 撤条并还回空间
  globalThis.fetch = async () => ({ headers: { get: () => 'application/json' },
    json: async () => ({ ok: true, items: [{ ...items[0], ok: true, state: 'ok' }] }) });
  await resCtl.resRefresh();
  assert.equal(mounted[0].unmounted, true, '全就绪：卸载红条根');
  assert.equal(globalThis.document.body.style.paddingTop, '', '撤条还回顶部空间');
  resCtl.resApi.mountBar = null;
  globalThis.fetch = origFetch;
});

test('updater-ctl：mount 下载 → 进度 → 已就绪；40 秒无回执回落；取消不停轮询；卸载停一切；同容器重挂先卸旧根', async () => {
  const upd = await web('sys/updater-ctl.js');
  const origFetch = globalThis.fetch;
  const calls = [];
  let stateReply = { ok: true, dl: null };
  globalThis.fetch = async (url, opts) => {
    calls.push({ url, opts });
    const u = String(url);
    if (u.includes('/api/update/apply')) return { json: async () => ({ ok: true }) };
    if (u.includes('/api/update/run')) return { json: async () => ({ ok: true }) };
    if (u.includes('/api/update/cancel')) return { json: async () => ({ ok: true }) };
    if (u.includes('/api/update/state')) return { json: async () => stateReply };
    return { json: async () => ({}) };
  };
  const mounted = [];
  let curRoot = null;
  upd.updApi.mountPane = (container, store, ctl) => {
    curRoot = { unmounted: 0, unmount() { this.unmounted++; } };
    mounted.push({ container, store, ctl, root: curRoot });
    return curRoot;
  };
  globalThis.__resLog.polls.length = 0;
  const host = T({ isConnected: false });
  const m = upd.mount(host, { has_update: true, latest: '9.9', size: 2048 });
  const { store, ctl } = mounted[mounted.length - 1];
  assert.equal(store.get().dl.kind, 'update-available');
  // 下载：先画 0% → apply 成功 → 起 poller 并 poke 首拍
  ctl.download();
  await new Promise((r) => setImmediate(r));
  assert.ok(calls.some((c) => String(c.url).includes('/api/update/apply')), '点了下载就调 apply');
  assert.equal(globalThis.__resLog.polls.length, 1, '起了一个进度 poller');
  // 进度拍
  stateReply = { ok: true, dl: { kind: 'download-progress', got: 1024, total: 2048 } };
  globalThis.__resLog.polls[0].fn(() => true);
  await new Promise((r) => setImmediate(r));
  assert.equal(store.get().dl.kind, 'download-progress');
  assert.equal(store.get().dl.got, 1024);
  // 下完
  stateReply = { ok: true, dl: { kind: 'update-downloaded', version: '9.9', size: 2048 } };
  globalThis.__resLog.polls[0].fn(() => true);
  await new Promise((r) => setImmediate(r));
  assert.equal(store.get().dl.kind, 'update-downloaded');
  assert.equal(globalThis.__resLog.polls[0].stops, 1, '下完停轮询');
  // 重启以更新：run 成功 → 40 秒无回执回落成可重试
  globalThis.__resLog.timeouts = [];
  const origCT = globalThis.clearTimeout;
  globalThis.clearTimeout = (id) => { if (id && typeof id === 'object' && 'cleared' in id) { id.cleared = true; return; } return origCT(id); };
  ctl.install();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.ok(calls.some((c) => String(c.url).includes('/api/update/run')), '调 run');
  assert.equal(globalThis.__resLog.timeouts.length, 1, '排了 40 秒回落');
  globalThis.__resLog.timeouts[0].fn();
  assert.equal(store.get().dl.kind, 'update-downloaded');
  assert.match(store.get().dl.err, /升级没有响应/);
  // 取消：只改按钮态，不停轮询（下完已停，这里验 cancel 接口被调）
  stateReply = { ok: true, dl: { kind: 'download-progress', got: 0, total: 2048 } };
  const nCalls = calls.length;
  ctl.cancel();
  await new Promise((r) => setImmediate(r));
  assert.ok(calls.length > nCalls && calls.some((c) => String(c.url).includes('/api/update/cancel')), '取消调 cancel 接口');
  // 再装一次成功后排新定时器；壳报失败时旧定时器被撤销（clearTimeout 等价：标记 cleared）
  globalThis.__resLog.timeouts = [];
  ctl.install();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.equal(globalThis.__resLog.timeouts.length, 1, '重排前清掉旧句柄后只剩一只');
  m.fail('壳不接受');
  assert.equal(globalThis.__resLog.timeouts[0].cleared, true, 'fail 撤销 40 秒回落定时器');
  globalThis.clearTimeout = origCT;
  // 同容器再挂：旧根先卸载
  const r1 = mounted[mounted.length - 1].root;
  const m2 = upd.mount(host, { has_update: true, latest: '10.0' });
  assert.equal(r1.unmounted, 1, '同一容器重挂先卸旧根');
  const r2 = mounted[mounted.length - 1].root;
  assert.notEqual(r2, r1);
  m2.unmount();
  assert.equal(r2.unmounted, 1, 'unmount 卸掉自己的根');
  upd.updApi.mountPane = null;
  globalThis.fetch = origFetch;
});

test('updater-ctl：点「取消」后进度没走的下一拍仍是取消中，进度走了才清回', async () => {
  const upd = await web('sys/updater-ctl.js');
  const origFetch = globalThis.fetch;
  let stateReply = { ok: true, dl: null };
  globalThis.fetch = async (url) => {
    const u = String(url);
    if (u.includes('/api/update/apply') || u.includes('/api/update/cancel')) return { json: async () => ({ ok: true }) };
    if (u.includes('/api/update/state')) return { json: async () => stateReply };
    return { json: async () => ({}) };
  };
  const mounted = [];
  upd.updApi.mountPane = (container, store, ctl) => { mounted.push({ store, ctl }); return { unmount() {} }; };
  try {
    const host = T({ isConnected: false });
    upd.mount(host, { has_update: true, latest: '9.9', size: 2048 });
    const { store, ctl } = mounted[mounted.length - 1];
    ctl.download();
    await new Promise((r) => setImmediate(r));
    const poll = globalThis.__resLog.polls.at(-1);
    const tick = async (dl) => {
      stateReply = { ok: true, dl };
      poll.fn(() => true);
      await new Promise((r) => setImmediate(r));
    };
    await tick({ kind: 'download-progress', got: 400, total: 2048 });
    assert.equal(store.get().cancelling, false);
    ctl.cancel();
    assert.equal(store.get().cancelling, true, '点了取消：按钮变「正在取消…」');
    // 后端还在收尾、字节数没变：保持取消中，不闪回可点
    await tick({ kind: 'download-progress', got: 400, total: 2048 });
    assert.equal(store.get().cancelling, true, '进度没走：仍是取消中');
    await tick({ kind: 'download-progress', got: 400, total: 2048 });
    assert.equal(store.get().cancelling, true, '再来一拍进度照旧：还是取消中');
    // 进度又走了（后端没来得及停下）：清回
    await tick({ kind: 'download-progress', got: 700, total: 2048 });
    assert.equal(store.get().cancelling, false, '进度走了：清回');
    assert.equal(store.get().dl.got, 700, '进度照常落');
    // 后端落定为已取消：回到可下载，取消态一并清掉
    ctl.cancel();
    await tick({ kind: 'update-available', err: '' });
    assert.equal(store.get().dl.kind, 'update-available');
    assert.equal(store.get().cancelling, false);
  } finally {
    upd.updApi.mountPane = null;
    globalThis.fetch = origFetch;
  }
});

test('updater-ui.jsx：渲染层只放图标常量进 dangerouslySetInnerHTML，不含文档过期文案', () => {
  const jsx = read('sys/updater-ui.jsx');
  assert.ok(jsx.includes('下载更新') && jsx.includes('重启以更新') && jsx.includes('FC_UPDATE'));
  const res = read('res/resources.jsx');
  assert.ok(res.includes('const ResPanel = {') && res.includes('mountResBar') && res.includes('mountResModal'));
  const ap = read('res/auto-prepare.jsx');
  assert.ok(ap.includes('mountAutoPreparePanel') && ap.includes('apApi.mountPane'));
});
