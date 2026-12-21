// 传输与下载（net/tftp.js、net/downloads.js 及各自的 pure 与 .jsx 组件）的测试：
// 纯函数（fmtSize / transferView / fileView / 脏检查 key；fmtBytes / stateText / rowPct / barClass / rowActs / orderedRows）、
// 控制器行为（refreshTftp 抓取落仓库与 live 门控、分区折叠记忆、目录/端口编辑、下载中心事件与横幅、对账的 live 门控）、
// 两个 React 组件的 SSR 结构（类名 / data-* / 文案）与事件接线（IME 合成态不提交）。
// 改端口串行链在 gaps-failure-handling.test.mjs 覆盖；高度记忆 / 折叠持久化（_rs* 纯函数与
// _rsApplySaved）在本文件末尾有用例。真机验收留待用户。只依赖 Node 内置模块与工程 vendor 的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');

// 顶层碰界面的宿主模块换成只记调用的替身
const T = (extra = {}) => ({ addEventListener() {}, removeEventListener() {}, appendChild() {}, remove() {}, style: {}, classList: { contains: () => false, add() {}, remove() {} }, ...extra });
globalThis.window = globalThis.window || T();
globalThis.document = globalThis.document || { body: T(), createElement: () => T(), querySelectorAll: () => [], getElementById: () => null };
stubWeb('core/util.js', `
export const $ = () => null;
export const showBanner = (text) => { (globalThis.__netLog.banners = globalThis.__netLog.banners || []).push(String(text)); };
`);
stubWeb('core/poll.js', `
export function poller(fn, opts) { globalThis.__netPoll = { fn, opts }; return { stop() {}, poke() {} }; }
`);
stubWeb('core/shell.js', `
export const shell = {
  get available() { return !!globalThis.__netShell.available; },
  has: (n) => !!(globalThis.__netShell.has || {})[n],
  dlCancel: (id) => { (globalThis.__netShell.cancels = globalThis.__netShell.cancels || []).push(id);
    return Promise.resolve(globalThis.__netShell.cancelOk !== false); },
};
`);
stubWeb('core/sense.js', `
export function onStreamKind(kind, fn) { (globalThis.__netLog.streams = globalThis.__netLog.streams || []).push([kind, fn]); }
`);
stubWeb('net/web-panel.js', `export function __webUiIsOwner() { return true; }`);
globalThis.__netLog = globalThis.__netLog || {};
globalThis.localStorage = (() => {
  const m = new Map();
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k), clear: () => m.clear() };
})();

const tftpPure = await web('net/tftp-pure.js');
const dlPure = await web('net/downloads-pure.js');
const tftpCtl = await web('net/tftp-ctl.js');
const { TftpPanel } = await web('net/tftp-panel.js');
const { DownloadPanel } = await web('net/downloads-panel.js');
const { createElement } = await import('react');
const render = await serverRenderer();

const makeStore = (init) => {
  let st = init;
  const subs = new Set();
  return { get: () => st, subscribe: (fn) => { subs.add(fn); return () => subs.delete(fn); },
    set: (p) => { st = Object.assign({}, st, p); for (const f of subs) f(st); return st; } };
};
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };

// ---- 纯函数 ----

test('tftp-pure：大小格式化、传输视图（完成/进行/未知总数）、文件视图、脏检查 key', () => {
  const { fmtSize, transferView, fileView, transfersKey, filesKey, secArrow, portText } = tftpPure;
  assert.equal(fmtSize(0), '0B');
  assert.equal(fmtSize(1536), '1.5KB');
  assert.equal(fmtSize(1048576), '1.0MB');
  assert.equal(fmtSize(1073741824), '1.00GB');
  const done = transferView({ status: 'done', kind: 'get', via: 'hfs', bytes: 2048, filename: 'a.bin', peer: '1.2.3.4' });
  assert.equal(done.iconText, '✓');
  assert.equal(done.statusCls, 'done');
  assert.equal(done.viaCls, 'via-hfs'); assert.equal(done.viaLabel, 'HFS');
  assert.equal(done.size, '2.0KB');
  assert.equal(done.title, '设备下载 · HFS · 1.2.3.4');
  const act = transferView({ status: 'progress', kind: 'get', via: 'tftp', bytes: 50, total: 100, filename: 'b', peer: 'p' });
  assert.equal(act.statusCls, 'active');
  assert.equal(act.hasTotal, true); assert.equal(act.pct, 50);
  assert.equal(act.size, '50B/100B · 50%');
  assert.match(act.iconHtml, /<svg/);
  const unk = transferView({ status: 'progress', kind: 'put', via: 'tftp', bytes: 10, total: 0, filename: 'c', peer: 'p' });
  assert.equal(unk.hasTotal, false);
  assert.equal(unk.viaLabel, 'TFTP');
  const err = transferView({ status: 'error', kind: 'put', via: 'tftp', bytes: 0, filename: 'd', peer: 'p', err: 'boom' });
  assert.equal(err.iconText, '✗'); assert.equal(err.title, '设备上传 · TFTP · p · boom');
  const f = fileView({ name: 'x.txt', size: 1024 });
  assert.deepEqual(f, { name: 'x.txt', size: '1.0KB', title: 'x.txt · 1.0KB' });
  assert.equal(transfersKey(true, []), '[true,[]]');
  assert.equal(transfersKey(false, []), '[false,[]]', '折叠态进脏检查 key');
  assert.equal(filesKey(true, [{ name: 'a', size: 1 }]), '[true,[["a",1]]]');
  assert.equal(secArrow(true), '▾'); assert.equal(secArrow(false), '▸');
  assert.equal(portText(8081), ' : 8081');
});

test('downloads-pure：字节格式化、状态文案（速度）、进度与按钮清单', () => {
  const { fmtBytes, stateText, rowPct, barClass, rowActs, orderedRows } = dlPure;
  assert.equal(fmtBytes(0), '0 B');
  assert.equal(fmtBytes(1536), '1.50 KB');
  assert.equal(fmtBytes(1024 * 1024 * 5), '5.00 MB');
  assert.equal(fmtBytes(1024 * 1024 * 50), '50.0 MB');
  assert.equal(fmtBytes(1024 * 1024 * 200), '200 MB');
  assert.equal(stateText({ state: 'completed', received: 2048 }), '已完成 · 2.00 KB');
  assert.equal(stateText({ state: 'cancelled' }), '已取消');
  assert.equal(stateText({ state: 'interrupted', error: '断了' }), '失败：断了');
  assert.equal(stateText({ state: 'interrupted' }), '失败：原因未知');
  assert.equal(stateText({ state: 'in_progress', received: 100, total: 0 }), '下载中 · 已收 100 B');
  assert.equal(stateText({ state: 'in_progress', received: 1024, total: 4096, ts: 100 }, 110), '下载中 · 1.00 KB / 4.00 KB · 102.4 B/s');
  assert.equal(stateText({ state: 'in_progress', received: 1024, total: 4096, ts: 100 }, 100.5), '下载中 · 1.00 KB / 4.00 KB');
  assert.equal(rowPct({ state: 'completed', received: 1, total: 100000 }), 100);
  assert.equal(rowPct({ state: 'in_progress', received: 1, total: 1 }), 99, '进行中最多 99');
  assert.equal(rowPct({ state: 'in_progress', received: 5, total: 0 }), 0);
  assert.equal(barClass({ state: 'completed' }), 'dl-bar done');
  assert.equal(barClass({ state: 'interrupted' }), 'dl-bar bad');
  assert.equal(barClass({ state: 'in_progress' }), 'dl-bar');
  assert.deepEqual(rowActs({ state: 'in_progress' }, true), ['cancel']);
  assert.deepEqual(rowActs({ state: 'in_progress' }, false), []);
  assert.deepEqual(rowActs({ state: 'completed' }, false), ['reveal', 'open', 'forget']);
  assert.deepEqual(rowActs({ state: 'cancelled' }, false), ['forget']);
  const m = new Map([['a', 1], ['b', 2]]);
  assert.deepEqual(orderedRows(m), [2, 1], '最新的在前');
});

// ---- 控制器：refreshTftp ----

test('tftp-ctl.refreshTftp：抓状态落仓库——运行态、端口、目录、传输与文件列表（含进度）', async () => {
  const calls = [];
  const oldFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    calls.push(String(url));
    if (String(url) === '/api/tftp/status') return { json: async () => ({ ok: true, running: true, root_dir: 'D:/t', files: [{ name: 'a.txt', size: 2048 }],
      transfers: [{ status: 'progress', kind: 'get', via: 'tftp', bytes: 10, total: 100, filename: 'a.txt', peer: 'p' }] }) };
    if (String(url) === '/api/httpfile/status') return { json: async () => ({ ok: true, port: 9090 }) };
    return { json: async () => ({ ok: false }) };
  };
  try {
    await tftpCtl.refreshTftp();
    const st = tftpCtl.tftpStore.get();
    assert.equal(st.running, true);
    assert.equal(st.httpPort, 9090);
    assert.equal(st.dirPath, 'D:/t');
    assert.equal(st.transfers.length, 1);
    assert.equal(st.transfers[0].statusCls, 'active');
    assert.equal(st.files.length, 1);
    assert.equal(st.files[0].size, '2.0KB');
    assert.equal(tftpCtl.tftpActive(), true, '有进行中传输');
    assert.equal(tftpCtl.tftpRunning(), true);
    // 第二轮相同数据：脏检查 key 不变，不重设数组
    const before = st.transfers;
    await tftpCtl.refreshTftp();
    assert.equal(tftpCtl.tftpStore.get().transfers, before, '数据没变不换快照');
    assert.ok(calls.includes('/api/tftp/status') && calls.includes('/api/httpfile/status'));
  } finally { globalThis.fetch = oldFetch; }
});

test('tftp-ctl：分区折叠写 localStorage 并即时重拉；目录内联编辑提交/取消（引号容忍）', async () => {
  const oldFetch = globalThis.fetch;
  const logged = [];
  globalThis.fetch = async (url, opts) => {
    logged.push([String(url), opts && opts.body]);
    if (String(url) === '/api/tftp/status') return { json: async () => ({ ok: true, running: false, transfers: [], files: [] }) };
    if (String(url) === '/api/httpfile/status') return { json: async () => ({ ok: true, port: 8081 }) };
    return { json: async () => ({ ok: true }) };
  };
  try {
    globalThis.localStorage.clear();
    tftpCtl.toggleSec('transfers');
    assert.equal(globalThis.localStorage.getItem('tftpSec_transfers'), '0', '默认展开 → 点一次记成收起');
    await flush();
    assert.equal(tftpCtl.tftpStore.get().transfersOpen, false, '折叠后重拉状态，分区收起');
    tftpCtl.toggleSec('transfers');
    assert.equal(globalThis.localStorage.getItem('tftpSec_transfers'), '1');
    await flush();
    assert.equal(tftpCtl.tftpStore.get().transfersOpen, true);
    // 目录内联编辑：提交带引号的路径 → 落 set_dir；取消 → 恢复原显示并重拉
    tftpCtl.tftpStore.set({ dirPath: 'D:/old', dirEditing: true, dirEditOld: 'D:/old' });
    tftpCtl.finishDirEdit(true, '"E:/shared/tftp"');
    assert.equal(tftpCtl.tftpStore.get().dirEditing, false);
    assert.equal(tftpCtl.tftpStore.get().dirPath, 'E:/shared/tftp', '两头引号被剥掉');
    await flush();
    assert.ok(logged.some(([u, b]) => u === '/api/tftp/set_dir' && String(b).includes('E:/shared/tftp')), '提交走 set_dir');
    tftpCtl.tftpStore.set({ dirPath: 'D:/old', dirEditing: true, dirEditOld: 'D:/old' });
    tftpCtl.finishDirEdit(false, '随便');
    assert.equal(tftpCtl.tftpStore.get().dirPath, 'D:/old', '取消回到原显示');
    // 再收尾一次不作数（dirEditing 已清）
    tftpCtl.finishDirEdit(true, 'E:/ghost');
    assert.equal(tftpCtl.tftpStore.get().dirPath, 'D:/old');
  } finally { globalThis.fetch = oldFetch; }
});

// ---- React 组件 SSR ----

test('TftpPanel · 结构：标题栏（端口/开关）、目录行、两个分区与空态、传输条与文件行', () => {
  const store = makeStore({ running: true, httpPort: 9090, dirPath: 'D:/tftp', dirEditing: false, dirEditOld: '',
    portEditing: false, portEditOld: '', transfersOpen: true, filesOpen: true,
    transfers: [
      tftpPure.transferView({ status: 'progress', kind: 'get', via: 'hfs', bytes: 50, total: 100, filename: 'a.bin', peer: '1.2.3.4' }),
      tftpPure.transferView({ status: 'done', kind: 'put', via: 'tftp', bytes: 1024, filename: 'b.bin', peer: '1.2.3.5' }),
    ],
    files: [tftpPure.fileView({ name: 'x.txt', size: 1024 })] });
  const ctl = { onHeadClick() {}, toggleSec() {}, toggleTftp() {}, pickDir() {}, startDirEdit() {}, finishDirEdit() {},
    startPortEdit() {}, finishPortEdit() {} };
  const html = render(createElement(TftpPanel, { store, ctl }));
  assert.ok(html.includes('class="tftp-head"'));
  assert.ok(html.includes('id="httpFilePort"') && html.includes(' : 9090'));
  assert.ok(html.includes('class="tftp-toggle on"') && html.includes('>已运行<'));
  assert.ok(html.includes('id="tftpDirPath"') && html.includes('D:/tftp'));
  assert.ok(html.includes('id="tftpPickDir"') && html.includes('id="tftpTypeDir"'));
  assert.ok(html.includes('id="tftpTransfers"') && html.includes('id="tftpFiles"'));
  assert.ok(html.includes('▾ 最近传输') && html.includes('<span>2</span>'));
  assert.ok(html.includes('class="tftp-item active"') && html.includes('class="tftp-via via-hfs"') && html.includes('HFS'));
  assert.ok(html.includes('50B/100B · 50%'));
  assert.ok(html.includes('class="tftp-item done"') && html.includes('1.0KB'));
  assert.ok(html.includes('class="tftp-file"') && html.includes('x.txt'));
  const empty = render(createElement(TftpPanel, { store: makeStore({ running: false, httpPort: 8081, dirPath: '选择目录…',
    transfersOpen: false, filesOpen: true, transfers: [], files: [] }), ctl }));
  assert.ok(empty.includes('>未运行<'));
  assert.ok(empty.includes('▸ 最近传输'));
  assert.ok(empty.includes('目录为空或未选择'));
  assert.ok(!empty.includes('暂无传输'), '折叠的分区不画内容');
});

test('DownloadPanel · 结构：标题栏（目录/清空/关闭）、记录行（进度/状态/按钮）、空态、页脚', () => {
  const store = makeStore({ dir: 'D:/dl', rows: [
    { id: 'd1', filename: 'a.zip', state: 'in_progress', received: 50, total: 100, path: 'D:/dl/a.zip', ts: 2000 },
    { id: 'd2', filename: 'b.zip', state: 'completed', received: 2048, path: 'D:/dl/b.zip' },
  ] });
  const ctl = { onClose() {}, onClear() {}, onDirClick() {}, onAct() {}, canCancel: () => true };
  const html = render(createElement(DownloadPanel, { store, ctl }));
  assert.ok(html.includes('class="dl-head"') && html.includes('data-dl="dir"') && html.includes('D:/dl'));
  assert.ok(html.includes('data-dl="clear"') && html.includes('data-dl="close"'));
  assert.ok(html.includes('class="dl-row" data-id="d1"'));
  assert.ok(html.includes('class="dl-size">50%<'));
  assert.ok(html.includes('class="dl-bar"') && html.includes('width:50%'));
  assert.ok(html.includes('data-act="cancel"') && html.includes('class="dl-btn warn"'));
  assert.ok(html.includes('data-act="reveal"') && html.includes('data-act="open"') && html.includes('data-act="forget"'));
  assert.ok(html.includes('class="dl-bar done"') && html.includes('width:100%'));
  assert.ok(html.includes('class="dl-foot"') && html.includes('删除下载文件请到 设置 → 数据目录。'));
  const empty = render(createElement(DownloadPanel, { store: makeStore({ dir: '', rows: [] }), ctl }));
  assert.ok(empty.includes('class="dl-empty">还没有下载记录<'));
});

// ---- 组件事件接线（jsx-runtime 与 hooks 换成最小桩：拿到元素树后直接调 handler）----

function loadComp(rel) {
  const mk = 'data:text/javascript,' + encodeURIComponent(
    'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
    + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
  const reactStub = 'data:text/javascript,' + encodeURIComponent(
    'export function useRef(v) { return { current: v }; }\n'
    + 'export function useState(v) { return [v, () => {}]; }\n'
    + 'export function useSyncExternalStore(sub, get, gs) { return (get || get)(); }\n'
    + 'export function useEffect() {}\nexport function useLayoutEffect() {}\nexport function createContext(v) { return { _v: v }; }');
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { return { el, renders: [], render(n) { this.renders.push(n); }, unmount() {} }; }');
  const src = read(rel)
    .replace('"react/jsx-runtime"', JSON.stringify(mk))
    .replace('"react"', JSON.stringify(reactStub))
    .replace('"react-dom/client"', JSON.stringify(rootMod));
  return loadSource(src + '\n// ' + Math.random(), rel);
}

function expand(node) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map(expand);
  if (typeof node.type === 'function') return expand(node.type(node.props));
  if (node.props && node.props.children !== undefined) {
    return { ...node, props: { ...node.props, children: expand(node.props.children) } };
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
const byEl = (key, val) => (n) => n.props[key] === val;

test('TftpPanel · 事件接线：端口/目录内联编辑（Enter/Esc/blur、IME 合成态不提交）与各按钮绑定', async () => {
  const mod = await loadComp('net/tftp-panel.js');
  const calls = [];
  const ctl = new Proxy({}, { get: (_t, k) => (...a) => calls.push([String(k), ...a]) });
  const st0 = { running: true, httpPort: 8081, dirPath: 'D:/t', dirEditing: false, dirEditOld: '',
    portEditing: false, portEditOld: '', transfersOpen: true, filesOpen: true, transfers: [], files: [] };
  const mk = (st) => ({ get: () => st, subscribe: () => () => {} });

  // 端口编辑：Enter 提交 / Esc 取消 / IME 合成态不提交 / blur 按回车算
  let tree = expand(mod.TftpPanel({ store: mk({ ...st0, portEditing: true, portEditOld: '8081' }), ctl }));
  let inp = walk(tree, byEl('type', 'text'))[0];
  assert.ok(inp && inp.props.onKeyDown && inp.props.onBlur, '端口编辑态出现输入框');
  let stopped = 0;
  inp.props.onKeyDown({ key: 'Enter', stopPropagation() { stopped++; }, target: { value: '8082' } });
  assert.deepEqual(calls.pop(), ['finishPortEdit', true, '8082']);
  inp.props.onKeyDown({ key: 'Escape', stopPropagation() { stopped++; }, target: { value: '8082' } });
  assert.deepEqual(calls.pop(), ['finishPortEdit', false, '8082']);
  inp.props.onKeyDown({ key: 'Enter', nativeEvent: { isComposing: true }, stopPropagation() { stopped++; }, target: { value: '8082' } });
  assert.equal(calls.length, 0, 'IME 合成态不提交');
  assert.equal(stopped, 3, 'stopPropagation 先拦');
  inp.props.onBlur({ target: { value: '8083' } });
  assert.deepEqual(calls.pop(), ['finishPortEdit', true, '8083']);
  // 点端口号进入编辑
  tree = expand(mod.TftpPanel({ store: mk(st0), ctl }));
  const port = walk(tree, byEl('id', 'httpFilePort'))[0];
  port.props.onClick({ stopPropagation() {} });
  assert.equal(calls.pop()[0], 'startPortEdit');
  assert.equal(walk(tree, byEl('type', 'text')).length, 0, '非编辑态没有输入框');

  // 目录编辑：Enter / Esc / IME / blur；非编辑态点路径走 pickDir
  tree = expand(mod.TftpPanel({ store: mk({ ...st0, dirEditing: true, dirEditOld: 'D:/t' }), ctl }));
  inp = walk(tree, byEl('type', 'text'))[0];
  assert.ok(inp, '目录编辑态出现输入框');
  inp.props.onKeyDown({ key: 'Enter', stopPropagation() {}, target: { value: 'E:/x' } });
  assert.deepEqual(calls.pop(), ['finishDirEdit', true, 'E:/x']);
  inp.props.onKeyDown({ key: 'Escape', stopPropagation() {}, target: { value: 'E:/x' } });
  assert.deepEqual(calls.pop(), ['finishDirEdit', false, 'E:/x']);
  inp.props.onKeyDown({ key: 'Enter', nativeEvent: { isComposing: true }, stopPropagation() {}, target: { value: 'E:/x' } });
  assert.equal(calls.length, 0, '目录 IME 合成态不提交');
  inp.props.onBlur({ target: { value: 'E:/y' } });
  assert.deepEqual(calls.pop(), ['finishDirEdit', true, 'E:/y']);
  tree = expand(mod.TftpPanel({ store: mk(st0), ctl }));
  walk(tree, byEl('id', 'tftpDirPath'))[0].props.onClick();
  assert.equal(calls.pop()[0], 'pickDir');
  walk(tree, byEl('id', 'tftpPickDir'))[0].props.onClick();
  assert.equal(calls.pop()[0], 'pickDir');
  walk(tree, byEl('id', 'tftpTypeDir'))[0].props.onClick();
  assert.equal(calls.pop()[0], 'startDirEdit');
  walk(tree, byEl('id', 'tftpToggle'))[0].props.onClick();
  assert.equal(calls.pop()[0], 'toggleTftp');
  const head = walk(tree, (n) => n.props.className === 'tftp-head')[0];
  head.props.onClick({});
  assert.equal(calls.pop()[0], 'onHeadClick');
  // 分区折叠：点中 .tftp-sec 才 toggleSec；点别的（列表空白/子项）不触发
  const lists = walk(tree, (n) => typeof n.props.className === 'string' && n.props.className.includes('tftp-list'));
  assert.equal(lists.length, 2);
  lists[1].props.onClick({ target: { closest: () => ({ dataset: { sec: 'files' } }) } });
  assert.deepEqual(calls.pop(), ['toggleSec', 'files']);
  lists[0].props.onClick({ target: { closest: () => null } });
  assert.equal(calls.length, 0);
});

test('DownloadPanel · 事件接线：目录/清空/关闭与行内按钮（cancel / reveal / open / forget）', async () => {
  const mod = await loadComp('net/downloads-panel.js');
  const calls = [];
  const ctl = { onDirClick() { calls.push(['dir']); }, onClear() { calls.push(['clear']); },
    onClose() { calls.push(['close']); }, onAct(id, a) { calls.push(['act', id, a]); }, canCancel: () => true };
  const rows = [
    { id: 'd1', filename: 'a.zip', state: 'in_progress', received: 1, total: 2, ts: 1 },
    { id: 'd2', filename: 'b.zip', state: 'completed', received: 2, path: 'D:/b' },
  ];
  const store = makeStore({ dir: 'D:/dl', rows });
  const tree = expand(mod.DownloadPanel({ store, ctl }));
  walk(tree, byEl('data-dl', 'dir'))[0].props.onClick();
  walk(tree, byEl('data-dl', 'clear'))[0].props.onClick();
  walk(tree, byEl('data-dl', 'close'))[0].props.onClick();
  assert.deepEqual(calls, [['dir'], ['clear'], ['close']]);
  calls.length = 0;
  for (const act of ['cancel', 'reveal', 'open', 'forget']) {
    const btn = walk(tree, (n) => n.props['data-act'] === act)[0];
    assert.ok(btn, '有按钮 ' + act);
    btn.props.onClick();
  }
  assert.deepEqual(calls, [['act', 'd1', 'cancel'], ['act', 'd2', 'reveal'], ['act', 'd2', 'open'], ['act', 'd2', 'forget']]);
});

// ---- 下载控制器（downloads.js）：事件、横幅、自动弹出、对账的 live 门控 ----

function loadDownloads() {
  const mkBtn = () => {
    const b = { _cls: new Set(), _rect: { left: 100, bottom: 50, width: 20, height: 20 }, isConnected: true,
      dataset: {}, children: [],
      classList: { add(c) { b._cls.add(c); }, remove(c) { b._cls.delete(c); }, contains(c) { return b._cls.has(c); } },
      appendChild(el) { b.children.push(el); }, querySelector(sel) { return b.children.find((c) => '.' + c.className === sel) || null; },
      contains() { return false; }, getBoundingClientRect() { return b._rect; } };
    return b;
  };
  const btns = [mkBtn()];
  const listeners = {};
  const panel = { id: '', className: '', style: {}, children: [], contained: false,
    appendChild(c) { panel.children.push(c); }, contains(t) { return t === panel.contained; },
    querySelector() { return null; } };
  const doc = {
    createElement(tag) { return tag === 'div' ? panel : { className: '', textContent: '', style: {}, title: '' }; },
    body: { appendChild() {} },
    querySelectorAll: (sel) => (sel === '[data-web="dl"]' ? btns : []),
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
  };
  globalThis.document = doc;
  globalThis.window = globalThis.window || {};
  globalThis.window.innerWidth = 1000; globalThis.window.innerHeight = 700;
  const posts = [];
  globalThis.fetch = (url, o) => {
    posts.push([String(url), o && o.body ? JSON.parse(o.body) : null]);
    if (globalThis.__dlFetchImpl) return globalThis.__dlFetchImpl(String(url), o);
    return Promise.resolve({ json: async () => ({ ok: true, dir: 'D:/dl', downloads: [] }) });
  };
  globalThis.__netShell = { available: true, has: { dlCancel: true }, cancelOk: true };
  globalThis.__netLog = {};
  const stubUrl = 'data:text/javascript;base64,' + Buffer.from(
    'export function mountDownloadPanel(panel, store, ctl) { globalThis.__dlMount = { panel, store, ctl }; return {}; }').toString('base64');
  const src = read('net/downloads.js').replace("from './downloads-panel.js'", 'from "' + stubUrl + '"');
  return loadSource(src, 'net/downloads.js')
    .then(async (m) => { await flush(); return { mod: m, btns, listeners, panel, posts }; });
}

const dlEv = (o) => ({ kind: 'download', filename: 'a.zip', received: 0, total: 100, ts: 1, ...o });

test('downloads 控制器：started 自动弹面板并挂角标；用户关掉后不再自动弹；done 时面板关着走横幅', async () => {
  const { mod, btns, listeners, panel, posts } = await loadDownloads();
  const DL = mod.DL;
  const ev = (o) => ({ kind: 'download', filename: 'a.zip', received: 0, total: 100, ts: 1, ...o });
  DL.onEvent(ev({ id: 'd1', event: 'started', state: 'in_progress', received: 10, total: 100 }));
  assert.equal(panel.style.display, 'flex', '自动弹出');
  assert.ok(globalThis.__dlMount, '面板挂载一次');
  const badge = btns[0].querySelector('.dl-badge');
  assert.equal(badge.textContent, '1', '挂进行中角标');
  assert.ok(btns[0].classList.contains('on'));
  assert.equal(panel.style.left, '100px');
  assert.equal(panel.style.top, '56px');
  // 用户关掉（Escape 或 onClose）：收起
  globalThis.__dlMount.ctl.onClose();
  assert.equal(panel.style.display, 'none');
  assert.ok(!btns[0].classList.contains('on'));
  // 已弹过一轮：再来一个 started 不再抢
  DL.onEvent(ev({ id: 'd2', event: 'started', state: 'in_progress', received: 0, total: 10 }));
  assert.equal(panel.style.display, 'none', '用户关掉后这一轮不再自动弹');
  // done 时面板关着 -> 横幅；最后一条结束 -> 下一轮可再自动弹
  DL.onEvent(ev({ id: 'd1', event: 'done', state: 'completed', received: 100, total: 100 }));   // 先收掉 d1
  globalThis.__netLog.banners = [];
  DL.onEvent(ev({ id: 'd2', event: 'done', state: 'completed', received: 100, total: 100 }));
  assert.match(globalThis.__netLog.banners.at(-1), /^下载完成：a\.zip（100 B），网页标签页工具栏/);
  DL.onEvent(ev({ id: 'd3', event: 'done', state: 'interrupted', error: '断了' }));
  assert.match(globalThis.__netLog.banners.at(-1), /^下载失败：a\.zip（断了）/);
  DL.onEvent(ev({ id: 'd4', event: 'done', state: 'cancelled' }));
  assert.match(globalThis.__netLog.banners.at(-1), /^已取消下载：a\.zip$/);
  // 新一轮自动弹
  DL.onEvent(ev({ id: 'd5', event: 'started', state: 'in_progress', received: 0, total: 5 }));
  assert.equal(panel.style.display, 'flex');
  // 面板开着时 done 不弹横幅
  globalThis.__netLog.banners = [];
  DL.onEvent(ev({ id: 'd5', event: 'done', state: 'completed', received: 5, total: 5 }));
  assert.equal(globalThis.__netLog.banners.length, 0);
  // 行内动作：cancel 调壳、reveal/open 打 open 接口、forget 先删行再打 forget
  globalThis.__dlMount.ctl.onAct('d1', 'cancel');
  await flush();
  assert.deepEqual(globalThis.__netShell.cancels, ['d1']);
  await globalThis.__dlMount.ctl.onAct('d5', 'open');
  assert.ok(posts.some(([u, b]) => u === '/api/downloads/open' && b.reveal === false));
  // 初始 refresh 的迟到响应已把表归零：显式塞回一行再验 forget 的真删行
  DL.onEvent(ev({ id: 'd7', event: 'started', state: 'in_progress', received: 0, total: 3 }));
  assert.equal(globalThis.__dlMount.store.get().rows.length, 1, 'forget 前有一条');
  await globalThis.__dlMount.ctl.onAct('d7', 'forget');
  assert.equal(globalThis.__dlMount.store.get().rows.length, 0, 'forget 立刻删行');
  assert.ok(posts.some(([u, b]) => u === '/api/downloads/forget' && b && b.id === 'd7'), 'forget 打 forget 接口');
  // 点面板外收起；点内部不收；toggleFrom 同一按钮再点收起
  listeners.mousedown[0]({ target: {} });
  assert.equal(panel.style.display, 'none');
  DL.toggleFrom(btns[0]);
  assert.equal(panel.style.display, 'flex');
  listeners.mousedown[0]({ target: panel.contained });
  assert.equal(panel.style.display, 'flex');
  listeners.mousedown[0]({ target: {} });
  assert.equal(panel.style.display, 'none');
  DL.toggleFrom(btns[0]);
  assert.equal(panel.style.display, 'flex');
  DL.toggleFrom(btns[0]);
  assert.equal(panel.style.display, 'none');
  // 流式帧登记：kind=download 才转给 onEvent
  const [kind, fn] = globalThis.__netLog.streams[0];
  assert.equal(kind, 'download');
  fn({ kind: 'download', id: 'd6', event: 'started', state: 'in_progress', filename: 'z.bin', received: 0, total: 1 });
  assert.equal(globalThis.__dlMount.store.get().rows[0].id, 'd6');
});

test('downloads 对账：poller 挂着可见性门控；refresh 在 live() 已作废时不动行与仓库', async () => {
  const { mod } = await loadDownloads();
  assert.ok(globalThis.__netPoll, 'ensurePanel 建了 poller');
  assert.equal(globalThis.__netPoll.opts.ms, 2000);
  assert.equal(globalThis.__netPoll.opts.immediate, false);
  assert.equal(globalThis.__netPoll.opts.visible(), false, '面板收起时不发');
  const DL = mod.DL;
  DL.onEvent({ kind: 'download', id: 'd1', event: 'started', state: 'in_progress', filename: 'a', received: 0, total: 10 });
  DL.onEvent({ kind: 'download', id: 'd2', event: 'started', state: 'in_progress', filename: 'b', received: 0, total: 10 });
  // 对账请求挂起；响应回来时 live 已作废 -> 不许把行覆盖
  const oldFetch = globalThis.fetch;
  let release;
  globalThis.fetch = () => new Promise((res) => {
    release = () => res({ json: async () => ({ ok: true, dir: 'D:/dl', downloads: [{ id: 'd1', state: 'completed', received: 10, total: 10, filename: 'a' }] }) });
  });
  try {
    const p = DL.refresh(() => false);
    assert.ok(release, '对账请求已发出');
    release();
    await p;
    await flush();
    const rows = globalThis.__dlMount.store.get().rows;
    assert.equal(rows.length, 2, '作废的一拍没覆盖');
    assert.equal(rows.find((r) => r.id === 'd1').state, 'in_progress', '旧响应没改行');
  } finally { globalThis.fetch = oldFetch; }
});


// ---- 审计整改补充：downloads 在途刷新与移除/清空、refreshTftp 第二个 await 的 live 门控、高度记忆 ----

test('downloads：对账在途时用户移除一行——迟到的旧响应不许把行复活', async () => {
  const { mod } = await loadDownloads();
  const DL = mod.DL;
  DL.onEvent(dlEv({ id: 'd1', event: 'started', state: 'in_progress' }));
  DL.onEvent(dlEv({ id: 'd2', event: 'started', state: 'in_progress' }));
  const rowsBefore = globalThis.__dlMount.store.get().rows.length;
  assert.equal(rowsBefore, 2);
  let release;
  globalThis.__dlFetchImpl = (url) => {
    if (url === '/api/downloads/list') {
      return new Promise((res) => { release = () => res({ json: async () => ({ ok: true, dir: 'D:/dl',
        downloads: [{ id: 'd1', state: 'in_progress', received: 1, total: 2, filename: 'a.zip' },
                    { id: 'd2', state: 'in_progress', received: 1, total: 2, filename: 'a.zip' }] }) }); });
    }
    return Promise.resolve({ json: async () => ({ ok: true }) });
  };
  try {
    const p = DL.refresh();
    assert.ok(release, 'refresh 请求已发出');
    await globalThis.__dlMount.ctl.onAct('d2', 'forget');
    assert.equal(globalThis.__dlMount.store.get().rows.length, 1, '移除立刻少一行');
    release();
    await p; await flush();
    const rows = globalThis.__dlMount.store.get().rows;
    assert.deepEqual(rows.map((x) => x.id), ['d1'], '迟到的旧响应没有把 d2 复活');
  } finally { globalThis.__dlFetchImpl = null; }
});

test('downloads：清空时在途刷新作废，迟到响应不覆盖；新的 refresh 正常落', async () => {
  const { mod } = await loadDownloads();
  const DL = mod.DL;
  DL.onEvent(dlEv({ id: 'd1', event: 'started', state: 'in_progress' }));
  globalThis.__dlMount.ctl.onClose();
  const pend = [];
  globalThis.__dlFetchImpl = (url) => {
    if (url === '/api/downloads/list') {
      return new Promise((res) => pend.push((rows) => res({ json: async () => ({ ok: true, dir: 'D:/dl', downloads: rows }) })));
    }
    return Promise.resolve({ json: async () => ({ ok: true }) });
  };
  const staleRows = [{ id: 'd1', state: 'in_progress', received: 5, total: 10, filename: 'a.zip' }];
  try {
    const p1 = DL.refresh();
    assert.equal(pend.length, 1);
    const clearing = globalThis.__dlMount.ctl.onClear();
    await flush();
    assert.equal(pend.length, 2, '清空后重拉一次');
    // 旧的那趟先回来（还带着 d1）——已作废，不许覆盖
    pend[0](staleRows); await p1; await flush();
    assert.equal(globalThis.__dlMount.store.get().rows.length, 1, '旧响应未覆盖（清空请求已在途）');
    // 新那趟回来是空的
    pend[1]([]);
    await clearing; await flush();
    assert.equal(globalThis.__dlMount.store.get().rows.length, 0, '空表落定，旧响应没把行写回来');
  } finally { globalThis.__dlFetchImpl = null; }
});

test('tftp-ctl.refreshTftp：第二个 await 回来时这一拍已作废 → 端口/目录/传输/文件都不写', async () => {
  const st = tftpCtl.tftpStore.get();
  const before = { dirPath: st.dirPath, httpPort: st.httpPort, files: st.files, transfers: st.transfers };
  let n = 0;
  const oldFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (String(url) === '/api/tftp/status') return { json: async () => ({ ok: true, running: true,
      root_dir: 'E:/stale', files: [{ name: 'stale.txt', size: 9 }],
      transfers: [{ status: 'done', kind: 'get', via: 'tftp', bytes: 1, filename: 's', peer: 'p' }] }) };
    if (String(url) === '/api/httpfile/status') return { json: async () => ({ ok: true, port: 9999 }) };
    return { json: async () => ({ ok: false }) };
  };
  try {
    await tftpCtl.refreshTftp(() => { n++; return n === 1; });   // 第一次检还真，第二次已作废
    const after = tftpCtl.tftpStore.get();
    assert.equal(n >= 2, true, 'live 在第二个 await 后被再检一次');
    assert.notEqual(after.dirPath, 'E:/stale', '作废的拍不写目录');
    assert.notEqual(after.httpPort, 9999, '作废的拍不写端口');
    assert.equal(after.files, before.files, '作废的拍不换文件快照');
    assert.equal(after.transfers, before.transfers, '作废的拍不换传输快照');
  } finally { globalThis.fetch = oldFetch; }
});

test('tftp-ctl 高度记忆：_rsClampPaneH 上下限、_rsApplySaved 套用/幂等/折叠态让位', () => {
  const pane = { style: {}, offsetHeight: 200, className: '',
    classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, contains(c) { return this._s.has(c); } },
    parentElement: { clientHeight: 500 } };
  globalThis.window.innerHeight = 700;    // 上限 min(700-200, 500-60)=440；下限 min(60,440)=60
  const rs = { pane, savedH: 0, dragging: false, collapsed: false, appliedLog: false, uploadTimer: 0 };
  const clamp = tftpCtl._rsClampPaneH;
  assert.equal(clamp(rs, 10), 60, '低于下限钳到 60');
  assert.equal(clamp(rs, 9999), 440, '高于上限钳到 440');
  assert.equal(clamp(rs, 180), 180, '区间内原样');
  const hidden = { ...rs, pane: { ...pane, parentElement: { clientHeight: 0 } } };
  assert.equal(clamp(hidden, 180), null, '父容器不可测返回 null（不硬钳成 0）');
  globalThis.localStorage.clear();
  globalThis.localStorage.setItem('tftpPaneH', '240');
  tftpCtl._rsApplySaved(rs);
  assert.equal(pane.style.height, '240px', '按记忆高度套用');
  tftpCtl._rsApplySaved(rs);
  assert.equal(pane.style.height, '240px', '已套用幂等');
  rs.collapsed = true;
  pane.style.height = '';
  tftpCtl._rsApplySaved(rs);
  assert.equal(pane.style.height, '', '折叠态不套用高度（交还 CSS）');
  rs.collapsed = false; rs.dragging = true;
  tftpCtl._rsApplySaved(rs);
  assert.equal(pane.style.height, '', '拖拽中不干预');
});

/** tftp.js 入口：三档 poller 的接线与 live 透传。把四个依赖换成 data: 桩加载真实入口源码。 */
async function loadTftpEntry(paneOverride) {
  const mk = (code) => 'data:text/javascript;base64,' + Buffer.from(code).toString('base64');
  const pollStub = mk(`export function poller(fn, opts) { globalThis.__tftpEntry.polls.push({ fn, opts }); return { stop() {}, poke() {} }; }`);
  const utilStub = mk(`export const $ = (id) => (id === 'tftpPane' ? globalThis.__tftpEntry.pane : globalThis.__tftpEntry.resizer);`);
  const panelStub = mk(`export function mountTftpPanel(pane, store, ctl) { globalThis.__tftpEntry.mounts.push([pane, store, ctl]); }`);
  const pane = paneOverride === undefined ? { offsetHeight: 300, classList: { contains: () => false }, style: {} } : paneOverride;
  globalThis.__tftpEntry = { pane, resizer: { id: 'r' }, polls: [], mounts: [], refreshed: [], running: false, active: false };
  globalThis.document = { hidden: false };
  const ctlStub = mk(`export const tftpStore = { get: () => ({}), set() {} };
export const refreshTftp = (live) => { globalThis.__tftpEntry.refreshed.push(live); };
export const tftpRunning = () => globalThis.__tftpEntry.running;
export const tftpActive = () => globalThis.__tftpEntry.active;
export const initTftpResizer = (a, b) => { globalThis.__tftpEntry.resizerInit = [a, b]; };
export const onHeadClick = () => 'head'; export const toggleSec = () => {}; export const toggleTftp = () => {};
export const pickTftpDir = () => {}; export const _tftpInlineDirInput = () => {}; export const finishDirEdit = () => {};
export const startPortEdit = () => {}; export const finishPortEdit = () => {};`);
  const src = read('net/tftp.js')
    .replace("from '../core/poll.js'", 'from "' + pollStub + '"')
    .replace("from '../core/util.js'", 'from "' + utilStub + '"')
    .replace("from './tftp-panel.js'", 'from "' + panelStub + '"')
    .replace("from './tftp-ctl.js'", 'from "' + ctlStub + '"');
  await loadSource(src + '\n// ' + Math.random(), 'net/tftp.js');
  return globalThis.__tftpEntry;
}

test('tftp.js 入口：三档 poller（0.5s/2s/10s）的可见性门控与 live 透传；没有面板节点时什么都不挂', async () => {
  const E = await loadTftpEntry();
  assert.equal(E.polls.length, 3, '三档轮询');
  assert.deepEqual(E.polls.map((p) => p.opts.ms), [500, 2000, 10000]);
  assert.equal(E.polls.every((p) => p.opts.immediate === false), true, '建面板时已自己拉过，不立刻再发');
  assert.equal(E.mounts.length, 1, '挂了 React 根');
  assert.equal(E.resizerInit && E.resizerInit[1], E.resizer, '分隔条初始化');
  assert.equal(E.refreshed.length, 1, 'boot 后先自己拉一次');
  // 每档的 fn 都把 poller 给的 live 原样透传给 refreshTftp
  const sentinel = () => 1;
  E.polls.forEach((p) => p.fn(sentinel));
  assert.equal(E.refreshed.length, 4);
  assert.equal(E.refreshed.slice(1).every((f) => f === sentinel), true, 'live 原样透传');
  // 0.5s 档：只在有进行中传输时发
  E.active = false; assert.equal(E.polls[0].opts.visible(), false, '无进行中传输不查');
  E.active = true; assert.equal(E.polls[0].opts.visible(), true);
  // 2s 档：运行中、非进行中、页面可见、面板可见且未折叠
  E.active = false;
  E.running = false; assert.equal(E.polls[1].opts.visible(), false, '未运行不查');
  E.running = true; assert.equal(E.polls[1].opts.visible(), true);
  E.pane.offsetHeight = 0; assert.equal(E.polls[1].opts.visible(), false, '面板收起不查');
  E.pane.offsetHeight = 300;
  E.pane.classList = { contains: (c) => c === 'collapsed' };
  assert.equal(E.polls[1].opts.visible(), false, '折叠不查');
  E.pane.classList = { contains: () => false };
  E.running = true; E.active = true; assert.equal(E.polls[1].opts.visible(), false, '进行中让给 0.5s 档');
  E.active = false;
  globalThis.document.hidden = true; assert.equal(E.polls[1].opts.visible(), false, '页面不可见不查');
  globalThis.document.hidden = false;
  // 10s 档：停机哨兵——只在未运行且非进行中时发
  E.running = true; assert.equal(E.polls[2].opts.visible(), false);
  E.running = false; assert.equal(E.polls[2].opts.visible(), true);
  E.active = true; assert.equal(E.polls[2].opts.visible(), false);
  E.active = false;
  globalThis.document.hidden = true; assert.equal(E.polls[2].opts.visible(), false);
  globalThis.document.hidden = false;
  // 对照：pane 为 null（页面没有该面板）→ 什么都不挂
  const E2 = await loadTftpEntry(null);
  assert.deepEqual([E2.polls.length, E2.mounts.length, E2.refreshed.length], [0, 0, 0], '没有面板节点就什么都不挂');
});
