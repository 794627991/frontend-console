// 传输与下载（net/tftp.js、net/tftp-ctl.js、net/downloads.js 及各自的 pure 与 .jsx 组件）的测试：
// 纯函数（fmtSize / transferView / fileView / 脏检查 key；fmtBytes / stateText / rowPct / barClass / rowActs / orderedRows）、
// 控制器行为（refreshTftp 抓取落仓库与 live 门控、端口显示口径、分区折叠记忆、目录/端口编辑与端口的严格解析、
// 合并开关的启停、停止开关作废在途的改端口链、请求超时、选目录、高度记忆 / 折叠持久化的 _rs* 全部函数、标题栏点击；
// 下载中心事件与横幅、对账的 poller 门控与 live 门控）、
// 两个 React 组件的 SSR 结构（类名 / data-* / 文案）与事件接线（IME 合成态不提交、窗口失焦不提交）。
// 改端口串行链本身的成功 / 失败 / 排队 / 退回、端口编辑收尾在 gaps-failure-handling.test.mjs 覆盖，这里不重复。
// 真机验收留待用户。只依赖 Node 内置模块与工程 vendor 的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { mutant } from './helpers/async-rig.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');

// 顶层碰界面的宿主模块换成只记调用的替身
const T = (extra = {}) => ({ addEventListener() {}, removeEventListener() {}, appendChild() {}, remove() {}, style: {}, classList: { contains: () => false, add() {}, remove() {} }, ...extra });
globalThis.window = globalThis.window || T();
globalThis.document = globalThis.document || { body: T(), createElement: () => T(), querySelectorAll: () => [], getElementById: () => null };
stubWeb('core/util.js', `
export const $ = (id) => (globalThis.__netEls || {})[id] || null;
export const showBanner = (text, ms, err) => {
  (globalThis.__netLog.banners = globalThis.__netLog.banners || []).push(String(text));
  (globalThis.__netLog.bannerArgs = globalThis.__netLog.bannerArgs || []).push([text, ms, !!err]);
};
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
stubWeb('net/web-panel.js', `export function __webUiIsOwner() { return globalThis.__netOwner !== false; }`);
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
  // blur 按回车算——前提是焦点真的去了页面里别处；窗口整个失去焦点（切到别的程序）时输入框也收到
  // blur，那不是提交：半截的端口不能就这样写进后端
  const doc = globalThis.document, hadFocus = doc.hasFocus;
  doc.hasFocus = () => false;
  inp.props.onBlur({ target: { value: '8082' } });
  assert.equal(calls.length, 0, '窗口失焦：不提交');
  doc.hasFocus = () => true;
  inp.props.onBlur({ target: { value: '8083' } });
  assert.deepEqual(calls.pop(), ['finishPortEdit', true, '8083']);
  if (hadFocus === undefined) delete doc.hasFocus; else doc.hasFocus = hadFocus;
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
  doc.hasFocus = () => false;
  inp.props.onBlur({ target: { value: 'E:/half' } });
  assert.equal(calls.length, 0, '目录：窗口失焦不提交');
  doc.hasFocus = () => true;
  inp.props.onBlur({ target: { value: 'E:/y' } });
  assert.deepEqual(calls.pop(), ['finishDirEdit', true, 'E:/y']);
  if (hadFocus === undefined) delete doc.hasFocus; else doc.hasFocus = hadFocus;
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
  const { mod, btns } = await loadDownloads();
  const DL = mod.DL;
  // 对账的 poller 是建面板（ensurePanel）时挂的，发不发看「面板开着且有进行中的下载」。
  // 面板是控制器模块级的，前一条用例收尾时开着还是收着不定：这里对着一个新按钮 toggle——
  // 它不是面板当前的基准按钮，必走 show，不靠上一条用例留下的状态
  DL.toggleFrom(btns[0]);
  DL.onEvent({ kind: 'download', id: 'd1', event: 'started', state: 'in_progress', filename: 'a', received: 0, total: 10 });
  assert.ok(globalThis.__netPoll, '面板建出来时挂了对账的 poller');
  assert.equal(globalThis.__netPoll.opts.ms, 2000);
  assert.equal(globalThis.__netPoll.opts.immediate, false);
  assert.equal(globalThis.__netPoll.opts.visible(), true, '面板开着且有进行中的下载：对账');
  globalThis.__dlMount.ctl.onClose();
  assert.equal(globalThis.__netPoll.opts.visible(), false, '面板收起时不发');
  await flush();                      // 打开面板那一下带出来的全量拉取先落定（它拿到的是空表）
  DL.onEvent({ kind: 'download', id: 'd1', event: 'started', state: 'in_progress', filename: 'a', received: 0, total: 10 });
  DL.onEvent({ kind: 'download', id: 'd2', event: 'started', state: 'in_progress', filename: 'b', received: 0, total: 10 });
  assert.equal(globalThis.__dlMount.store.get().rows.length, 2, '前提：两条进行中');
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


// ---- downloads 在途刷新与移除/清空、refreshTftp 第二个 await 的 live 门控、高度记忆 ----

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

// ---- TFTP 控制器：合并开关、改端口链与停止的先后、请求超时、端口显示口径、端口解析、选目录、高度记忆 ----
// 每条用例另起一份控制器（loadCtl）：运行态、端口、链的在途标记都是模块级状态，不与别的用例串

/** 另起一份控制器；给了源码就用它（变异对照、缩短超时）。 */
const loadCtl = (src) => loadSource((src || read('net/tftp-ctl.js')) + '\n// ' + Math.random(), 'net/tftp-ctl.js');
const banners = () => globalThis.__netLog.banners || [];
const resetBanners = () => { globalThis.__netLog = { banners: [], bannerArgs: [] }; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
/** 等一件事收尾：收不了就回报 hung——挂死的实现不许把整条用例挂住。 */
const settles = (p) => Promise.race([Promise.resolve(p).then(() => 'done', (e) => 'threw: ' + e), sleep(2000).then(() => 'hung')]);
async function withFetch(fetch, fn) {
  const old = globalThis.fetch;
  globalThis.fetch = fetch;
  try { return await fn(); } finally { globalThis.fetch = old; }
}

/** 假的后端，照真后端的语义：停=置停；起=端口在 busy 里就起不来（端口留在原值），否则记端口、置运行。
 *  hold 是 { 接口: 开头几次先扣着 }，扣住的请求到 release() 才真到后端——真后端的停要等服务循环
 *  退出才回（平均 0.25 秒），用它摆出「停止在途」的那段窗口。请求一发出就算后端处理了，不等被测代码读不读响应体。 */
function fakeBackend(opts = {}) {
  const st = { hfs: !!opts.hfs, tftp: !!opts.tftp, port: opts.port || 8081, calls: [] };
  const held = [];
  const hold = Object.assign({}, opts.hold || {});
  const handle = (url, o) => {
    if (url === '/api/httpfile/stop') { st.calls.push('hfs:stop'); st.hfs = false; return { ok: true }; }
    if (url === '/api/httpfile/start') {
      const port = JSON.parse(o.body).port;
      st.calls.push('hfs:start:' + port);
      if ((opts.busy || []).includes(port)) return { ok: false, msg: '端口 ' + port + ' 占用' };
      st.port = port; st.hfs = true;
      return { ok: true, msg: 'ok' };
    }
    if (url === '/api/tftp/stop') { st.calls.push('tftp:stop'); st.tftp = false; return { ok: true }; }
    if (url === '/api/tftp/start') {
      st.calls.push('tftp:start');
      if (opts.tftpFail) return { ok: false, msg: opts.tftpFail };
      st.tftp = true;
      return { ok: true };
    }
    if (url === '/api/httpfile/status') return { ok: true, port: st.port, running: st.hfs };
    if (url === '/api/tftp/status') return { ok: true, running: st.tftp, root_dir: 'D:/t', files: [], transfers: [] };
    if (url === '/api/tftp/set_dir') { st.calls.push('set_dir:' + JSON.parse(o.body).root_dir); return { ok: true }; }
    return { ok: true };
  };
  const fetch = (url, o) => {
    const u = String(url);
    if (hold[u] > 0) {
      hold[u] -= 1;
      return new Promise((resolve) => held.push(() => resolve({ json: async () => handle(u, o) })));
    }
    const payload = handle(u, o);
    return Promise.resolve({ json: async () => payload });
  };
  return { st, fetch, held, release: () => held.shift()(), releaseAll: () => { while (held.length) held.shift()(); } };
}

test('运行中改端口、紧接着点停止：改端口链的「起」不许落在停止之后——HFS 最后一定是停的，排着的那一次也丢下', async () => {
  resetBanners();
  // 失焦提交先起链，链的「停 HFS」还在途（真后端平均 0.25 秒才回）——开关的停止就落在这段窗口里
  const be = fakeBackend({ hfs: true, tftp: true, hold: { '/api/httpfile/stop': 1 } });
  await withFetch(be.fetch, async () => {
    const C = await loadCtl();
    await C.refreshTftp();
    assert.equal(C.tftpRunning(), true, '前提：运行中');
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');
    assert.equal(be.held.length, 1, '链的「停 HFS」已发出、还没到后端');
    C.tftpStore.set({ portEditing: true, portEditOld: '9090' });
    C.finishPortEdit(true, '7070');                 // 链在途时又改了一次：排着
    const stopping = C.toggleTftp();                // 紧接着点停止
    await flush();
    assert.deepEqual(be.st.calls, ['hfs:stop', 'tftp:stop'], '开关的两个停照发');
    assert.equal(C.tftpRunning(), false, '界面：未运行');
    be.release();                                   // 链的停这会儿才到后端
    await stopping; await flush(); await flush();
    assert.equal(be.st.hfs, false, 'HFS 被改端口链重新起回来了：界面说停了，局域网还能下它的目录');
    assert.ok(!be.st.calls.some((c) => c.startsWith('hfs:start:')), '作废的链与排着的那一次都没起 HFS：' + be.st.calls);
    assert.equal(be.st.calls.at(-1), 'hfs:stop', '最后一个动 HFS 的请求是停');
    assert.deepEqual(banners(), ['TFTP/HFS 已停止']);
    const st = C.tftpStore.get();
    assert.deepEqual([st.httpPort, st.httpPortPending, st.running], [7070, true, false],
      '停着时显示的就是下次启动要用的端口，开关是「未运行」');
  });
});

test('改端口的「起」已经在途时点停止：起回来之后链自己把 HFS 停掉，也不说「已切换」', async () => {
  resetBanners();
  const be = fakeBackend({ hfs: true, tftp: true, hold: { '/api/httpfile/start': 1 } });
  await withFetch(be.fetch, async () => {
    const C = await loadCtl();
    await C.refreshTftp();
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');
    await flush();                                  // 链：停已到，起已发出（被扣住）
    const stopping = C.toggleTftp();
    await flush();                                  // 开关的停都到了、报了「已停止」
    be.release();                                   // 起这才到后端：HFS 被起回来
    await stopping; await flush(); await flush();
    assert.ok(be.st.calls.includes('hfs:start:9090'), '前提：起确实落在停止之后');
    assert.equal(be.st.hfs, false, '链收尾时把 HFS 停了');
    assert.equal(be.st.calls.at(-1), 'hfs:stop');
    assert.deepEqual(banners(), ['TFTP/HFS 已停止'], '不说「已切换」');
    assert.deepEqual([C.tftpStore.get().httpPort, C.tftpStore.get().httpPortPending], [9090, true]);
  });
});

test('被作废的链、「起」还失败了：不按原端口起回来、不说「切换失败」——端口退回，服务停着', async () => {
  resetBanners();
  const be = fakeBackend({ hfs: true, tftp: true, busy: [9090], hold: { '/api/httpfile/start': 1 } });
  await withFetch(be.fetch, async () => {
    const C = await loadCtl();
    await C.refreshTftp();
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');
    await flush();
    const stopping = C.toggleTftp();
    await flush();
    be.release();
    await stopping; await flush(); await flush();
    assert.ok(!be.st.calls.includes('hfs:start:8081'), '没有按原端口把服务起回来：' + be.st.calls);
    assert.equal(be.st.hfs, false);
    assert.deepEqual(banners(), ['TFTP/HFS 已停止']);
    assert.deepEqual([C.tftpStore.get().httpPort, C.tftpStore.get().httpPortPending], [8081, true],
      '起不来的端口不留给下次启动');
  });
});

test('点停止的在途期间提交了端口：这条链一出生就作废，不会把正在停的 HFS 起回来', async () => {
  resetBanners();
  const be = fakeBackend({ hfs: true, tftp: true, hold: { '/api/httpfile/stop': 2 } });
  await withFetch(be.fetch, async () => {
    const C = await loadCtl();
    await C.refreshTftp();
    const stopping = C.toggleTftp();                // 开关的停被扣住：界面还是「已运行」
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');                 // 这一会儿提交的端口也走链
    be.releaseAll();
    await stopping; await flush(); await flush();
    assert.ok(!be.st.calls.some((c) => c.startsWith('hfs:start:')), '一出生就作废：没起 HFS：' + be.st.calls);
    assert.equal(be.st.hfs, false);
    assert.deepEqual(banners(), ['TFTP/HFS 已停止']);
    assert.deepEqual([C.tftpStore.get().httpPort, C.tftpStore.get().httpPortPending], [9090, true]);
  });
});

test('对照（变异）：停止开关不作废在途的改端口链——链的「起」落在停止之后，HFS 被起回来而界面报「已停止」', async () => {
  resetBanners();
  const src = mutant(read('net/tftp-ctl.js'), '      _hfsChainStop = true;\n', '');
  const be = fakeBackend({ hfs: true, tftp: true, hold: { '/api/httpfile/stop': 1 } });
  await withFetch(be.fetch, async () => {
    const C = await loadCtl(src);
    await C.refreshTftp();
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');
    const stopping = C.toggleTftp();
    await flush();
    be.release();
    await stopping; await flush(); await flush();
    assert.equal(be.st.hfs, true, '变异体：HFS 还在 0.0.0.0 上听着');
    assert.ok(banners().includes('HFS 端口已切换为 9090'), '变异体：还说了「已切换」');
    assert.equal(C.tftpRunning(), false, '变异体：界面却是「未运行」');
  });
});

test('改端口的请求挂死：到点自断、按原端口把服务起回来并说清楚——链不会永久卡在在途', async () => {
  resetBanners();
  let first = true, aborted = 0;
  const be = fakeBackend({ hfs: true, tftp: true });
  const hang = (url, o) => {
    if (String(url) === '/api/httpfile/stop' && first) {
      first = false;
      return new Promise((_, rej) => o.signal.addEventListener('abort', () => { aborted++; rej(o.signal.reason); }));
    }
    return be.fetch(url, o);
  };
  await withFetch(hang, async () => {
    const C = await loadCtl(mutant(read('net/tftp-ctl.js'), 'const REQ_TIMEOUT_MS = 4000;', 'const REQ_TIMEOUT_MS = 30;'));
    assert.equal(await settles(C._hfsRestartOn(9090, 8081)), 'done', '链收尾了');
    assert.equal(aborted, 1, '挂死的停请求被超时信号断掉');
    assert.ok(be.st.calls.includes('hfs:start:8081'), '按原端口把服务起回来');
    assert.deepEqual(banners(), ['HFS 端口切换失败：后端没有响应，已退回 8081']);
    assert.deepEqual([C.tftpStore.get().httpPort], [8081], '端口退回原值');
    banners().length = 0;
    assert.equal(await settles(C._hfsRestartOn(7070, 8081)), 'done', '链不在途了：再改一次照常走');
    assert.deepEqual([be.st.port, banners()], [7070, ['HFS 端口已切换为 7070']]);
  });
});

test('状态刷新的第二个请求挂死：整拍到点自断，在飞守卫放开——轮询不会永久卡住', async () => {
  resetBanners();
  let hang = true;
  const be = fakeBackend({ hfs: true, tftp: true, port: 9090 });
  const fetch = (url, o) => {
    if (String(url) === '/api/httpfile/status' && hang) {
      return new Promise((_, rej) => o.signal.addEventListener('abort', () => rej(o.signal.reason)));
    }
    return be.fetch(url, o);
  };
  await withFetch(fetch, async () => {
    const C = await loadCtl(mutant(read('net/tftp-ctl.js'), 'const REQ_TIMEOUT_MS = 4000;', 'const REQ_TIMEOUT_MS = 30;'));
    assert.notEqual(await settles(C.refreshTftp()), 'hung', '挂死的这一拍自己收了');
    assert.equal(C.tftpStore.get().running, true, '第一个请求的结果照常落库');
    hang = false;
    assert.equal(await settles(C.refreshTftp()), 'done', '下一拍照常（在飞守卫已放开）');
    assert.equal(C.tftpStore.get().httpPort, 9090);
  });
});

test('停着时改端口：显示留着本地这一格，慢速哨兵不拿后端上一次用的端口盖回来；启动用过后才跟后端走', async () => {
  resetBanners();
  const be = fakeBackend();
  await withFetch(be.fetch, async () => {
    const C = await loadCtl();
    await C.refreshTftp();
    assert.equal(C.tftpStore.get().httpPort, 8081, '停机、本地没改过：显示后端的');
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');
    await flush();
    assert.deepEqual([C.tftpStore.get().httpPort, banners().at(-1)], [9090, 'HFS 端口已设为 9090，启动后生效']);
    await C.refreshTftp();                          // 停机哨兵那一拍：后端仍报 8081
    assert.equal(C.tftpStore.get().httpPort, 9090, '被后端旧端口盖回来了：显示与点启动真正用的端口对不上');
    await C.toggleTftp(); await flush();
    assert.ok(be.st.calls.includes('hfs:start:9090'), '启动用的就是显示的这一格');
    assert.equal(C.tftpStore.get().httpPortPending, false, '本地改的端口这下真用上了');
    be.st.port = 8081;                              // 之后服务端口被别处改了
    await C.refreshTftp();
    assert.equal(C.tftpStore.get().httpPort, 8081, '没有待生效的本地端口：跟后端走');
  });
});

test('端口只认 1 到 5 位数字：「80.9」「1e3」「90.9.9」不静默截成别的合法端口', async () => {
  resetBanners();
  const be = fakeBackend({ hfs: true, tftp: true });
  await withFetch(be.fetch, async () => {
    const C = await loadCtl();
    await C.refreshTftp();                          // 运行中：有效端口会起链，看请求就知道提没提交
    for (const bad of ['80.9', '1e3', '90.9.9', '0x1F90', '-1', '+8081', '0', '65536', '８０８１']) {
      C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
      banners().length = 0;
      C.finishPortEdit(true, bad);
      assert.deepEqual(banners(), ['端口号无效（1-65535）'], JSON.stringify(bad));
    }
    assert.deepEqual(be.st.calls, [], '无效端口一次都没碰服务');
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, ' 9090 ');
    await flush();
    assert.deepEqual([be.st.port, C.tftpStore.get().portEditing], [9090, false], '首尾空白照旧容忍、有效端口照常切');
  });
});

test('合并开关：启动先 TFTP 后 HFS；TFTP 起不来就停在那儿、不碰 HFS；HFS 起不来如实说、TFTP 照常', async () => {
  resetBanners();
  const ok = fakeBackend();
  await withFetch(ok.fetch, async () => {
    const C = await loadCtl();
    await C.refreshTftp();
    assert.equal(C.tftpRunning(), false, '前提：停机');
    await C.toggleTftp(); await flush();
    assert.deepEqual(ok.st.calls, ['tftp:start', 'hfs:start:8081']);
    assert.deepEqual([C.tftpRunning(), C.tftpStore.get().running], [true, true], '收尾刷新：开关亮');
    assert.deepEqual(globalThis.__netLog.bannerArgs.at(-1), ['TFTP/HFS 已启动（HFS 端口 8081）', 3000, false]);
  });
  resetBanners();
  const noTftp = fakeBackend({ tftpFail: '目录无效' });
  await withFetch(noTftp.fetch, async () => {
    const C = await loadCtl();
    await C.toggleTftp(); await flush();
    assert.deepEqual(noTftp.st.calls, ['tftp:start'], 'TFTP 没起来就不去起 HFS');
    assert.deepEqual([banners(), C.tftpRunning()], [['目录无效'], false]);
    assert.deepEqual(globalThis.__netLog.bannerArgs.at(-1), ['目录无效', 4000, true]);
  });
  resetBanners();
  const noHfs = fakeBackend({ busy: [9090] });
  await withFetch(noHfs.fetch, async () => {
    const C = await loadCtl();
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');                 // 停着时先把端口改了
    await C.toggleTftp(); await flush();
    assert.deepEqual(noHfs.st.calls, ['tftp:start', 'hfs:start:9090']);
    assert.deepEqual([noHfs.st.tftp, C.tftpRunning()], [true, true], 'TFTP 正常');
    assert.deepEqual(globalThis.__netLog.bannerArgs.at(-1), ['端口 9090 占用', 4000, true]);
    assert.deepEqual([C.tftpStore.get().httpPort, C.tftpStore.get().httpPortPending], [9090, true],
      '没起来的端口不当作「已生效」：下次启动还试它，显示也是它');
  });
});

test('点端口号进编辑：输入框里只放数字，这一格读不出来时用变量里的现行端口；已在编辑不重开', async () => {
  const C = await loadCtl();
  globalThis.__netEls = { httpFilePort: { textContent: ' : 8081' } };
  try {
    let stopped = 0;
    C.startPortEdit({ stopPropagation() { stopped++; } });
    assert.deepEqual([stopped, C.tftpStore.get().portEditing, C.tftpStore.get().portEditOld], [1, true, '8081']);
    C.startPortEdit();
    assert.equal(C.tftpStore.get().portEditOld, '8081', '已在编辑：不重开、不丢输入');
    C.finishPortEdit(false);
    assert.equal(C.tftpStore.get().portEditing, false);
    C.finishPortEdit(true, '9090');
    assert.equal(C.tftpStore.get().httpPort, 8081, '不在编辑里：提交不算数');
    C.startPortEdit();
    C.finishPortEdit(true, '9090');                 // 停着：改了端口
    assert.equal(C.tftpStore.get().httpPort, 9090, '进编辑再提交才算改');
    globalThis.__netEls.httpFilePort.textContent = '';   // 这一格还没重画（或读不出数字）
    C.startPortEdit();
    assert.equal(C.tftpStore.get().portEditOld, '9090', '读不出来 → 用变量里的现行端口');
    C.finishPortEdit(false);
  } finally { delete globalThis.__netEls; }
});

test('选目录：原生对话框给了路径就切；取消什么都不做；桥给回数组归一化；桥不可用退回内联输入', async () => {
  resetBanners();
  const be = fakeBackend();
  const C = await loadCtl();
  const win = globalThis.window;
  const picks = { api: { pick_dir: async () => 'D:/picked' } };   // 桥的形状：pywebview.api.pick_dir
  globalThis.window = Object.assign(T(), { pywebview: picks });
  globalThis.pywebview = picks;
  try {
    await withFetch(be.fetch, async () => {
      await C.pickTftpDir(); await flush();
      assert.deepEqual([be.st.calls, banners().at(-1), C.tftpStore.get().dirPath],
        [['set_dir:D:/picked'], 'TFTP 目录已切换: D:/picked', 'D:/t'], '给了路径：切目录并重拉');
      picks.api.pick_dir = async () => '';
      be.st.calls.length = 0; banners().length = 0;
      await C.pickTftpDir(); await flush();
      assert.deepEqual([be.st.calls, banners(), C.tftpStore.get().dirEditing], [[], [], false], '取消对话框：什么都不做');
      picks.api.pick_dir = async () => ['D:/arr'];
      await C.pickTftpDir(); await flush();
      assert.deepEqual(be.st.calls, ['set_dir:D:/arr'], '桥序列化异常给回数组：取第一个');
      delete globalThis.window.pywebview;
      delete globalThis.pywebview;
      C.tftpStore.set({ dirPath: 'D:/picked' });
      await C.pickTftpDir();
      assert.deepEqual([C.tftpStore.get().dirEditing, C.tftpStore.get().dirEditOld], [true, 'D:/picked'], '桥不可用：内联输入');
      C.finishDirEdit(false);
    });
  } finally {
    globalThis.window = win;
    delete globalThis.pywebview;
  }
});

const mkPane = (h, parentH = 500) => ({ style: {}, offsetHeight: h,
  classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, contains(c) { return this._s.has(c); } },
  parentElement: { clientHeight: parentH } });

test('高度记忆 / 折叠持久化：折叠态与拖过的高度落 localStorage 并上传；服务端种子迟到不盖本地', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });       // 上传是 500ms 去抖：拨表，不等真时间
  globalThis.__netOwner = true;
  globalThis.localStorage.clear();
  globalThis.window.innerHeight = 700;
  const posts = [];
  let seed = { ok: true, tftp_pane_h: 300, tftp_pane_collapsed: false };
  await withFetch(async (url, o) => {
    if (!o || !o.body) return { json: async () => seed };
    posts.push([String(url), JSON.parse(o.body)]);
    return { json: async () => ({ ok: true }) };
  }, async () => {
    const C = await loadCtl();
    const rs = { pane: mkPane(200), savedH: 0, dragging: false, collapsed: false, appliedLog: true, uploadTimer: 0 };
    C._rsSetCollapsed(rs, true);
    assert.deepEqual([rs.collapsed, rs.pane.classList.contains('collapsed'), rs.pane.style.height, localStorage.getItem('tftpPaneCollapsed')],
      [true, true, '', '1'], '折叠：类名、高度交还样式、记在 localStorage');
    t.mock.timers.tick(600);
    assert.deepEqual(posts.pop(), ['/api/theme', { tftp_pane_collapsed: true }], '折叠态强制上传；没有可存的高度就不带高度');
    rs.pane.offsetHeight = 40;
    C._rsSaveDraggedH(rs);
    assert.deepEqual([rs.collapsed, localStorage.getItem('tftpPaneH'), localStorage.getItem('tftpPaneCollapsed')], [false, null, '0'],
      '拖完不足 60：不存坏值，折叠照样解开');
    t.mock.timers.tick(600);
    assert.equal(posts.length, 0, '坏高度不上传');
    rs.pane.offsetHeight = 240;
    C._rsSaveDraggedH(rs);
    assert.deepEqual([localStorage.getItem('tftpPaneH'), rs.savedH], ['240', 240]);
    t.mock.timers.tick(600);
    assert.deepEqual(posts.pop(), ['/api/theme', { tftp_pane_collapsed: false, tftp_pane_h: 240 }]);
    C._rsSeedFromServer(rs);                           // 迟到的种子：本地已有 240、服务端说 300
    await flush();
    assert.deepEqual([rs.savedH, localStorage.getItem('tftpPaneH'), rs.pane.style.height], [240, '240', ''], '本地为准：面板没动');
    t.mock.timers.tick(600);
    assert.deepEqual(posts.pop(), ['/api/theme', { tftp_pane_collapsed: false, tftp_pane_h: 240 }], '本地为准：回传对齐');
    localStorage.removeItem('tftpPaneH');
    Object.assign(rs, { savedH: 0 });
    C._rsSeedFromServer(rs);                           // 本地没有：采用服务端的
    await flush();
    assert.deepEqual([rs.savedH, localStorage.getItem('tftpPaneH'), rs.pane.style.height], [300, '300', '300px'], '服务端的高度种到本地并套用');
    localStorage.removeItem('tftpPaneCollapsed');
    seed = { ok: true, tftp_pane_h: 300, tftp_pane_collapsed: true };
    C._rsSeedFromServer(rs);                           // 折叠的种子：本地没记过 → 跟服务端
    await flush();
    assert.deepEqual([rs.collapsed, rs.pane.classList.contains('collapsed'), rs.pane.style.height, localStorage.getItem('tftpPaneCollapsed')],
      [true, true, '', '1']);
    localStorage.setItem('tftpPaneCollapsed', '0');    // 本地要展开，服务端仍说折叠
    posts.length = 0;
    C._rsSeedFromServer(rs);
    await flush();
    assert.equal(rs.collapsed, true, '本地记过：不再拿服务端的改面板');
    t.mock.timers.tick(600);
    assert.deepEqual(posts.pop(), ['/api/theme', { tftp_pane_collapsed: true, tftp_pane_h: 300 }], '回传对齐：传的是面板现状');
  });
  globalThis.__netOwner = true;
});

test('高度记忆的判定：套用前重读 localStorage、默认展开高度、上传的两道门与去抖', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  globalThis.__netOwner = true;
  globalThis.localStorage.clear();
  globalThis.window.innerHeight = 700;
  const posts = [];
  await withFetch(async (url, o) => {
    posts.push([String(url), o && o.body ? JSON.parse(o.body) : null]);
    return { json: async () => ({ ok: true }) };
  }, async () => {
    const C = await loadCtl();
    const rs = { pane: mkPane(200), savedH: 0, dragging: false, collapsed: false, appliedLog: true, uploadTimer: 0 };
    localStorage.setItem('tftpPaneH', '240');
    C._rsReadSaved(rs);
    assert.equal(rs.savedH, 240, '每次套用前重读：首读撞上存储暂空也不会整页丢记忆');
    localStorage.setItem('tftpPaneH', 'abc');
    C._rsReadSaved(rs);
    assert.equal(rs.savedH, 0, '读不出来当没有');
    localStorage.clear();
    assert.equal(C._rsDefaultExpandH({ ...rs, savedH: 240 }), 240, '有记忆用记忆');
    assert.equal(C._rsDefaultExpandH({ ...rs, savedH: 0 }), 175, '没有记忆：父容器 500 的 35%');
    assert.equal(C._rsDefaultExpandH({ ...rs, savedH: 0, pane: mkPane(200, 0) }), 300, '父容器不可测：固定值');
    const up = { ...rs };
    C._rsUploadSaved(up);
    t.mock.timers.tick(600);
    assert.equal(posts.length, 0, '没有可存的高度、也没折叠：不上传');
    up.savedH = 240;
    globalThis.__netOwner = false;                   // 第二个 UI
    C._rsUploadSaved(up);
    t.mock.timers.tick(600);
    assert.equal(posts.length, 0, '非 owner 不写 config');
    globalThis.__netOwner = true;
    C._rsUploadSaved(up);
    C._rsUploadSaved(up);
    t.mock.timers.tick(600);
    assert.deepEqual(posts, [['/api/theme', { tftp_pane_collapsed: false, tftp_pane_h: 240 }]], '去抖：连着两次只传一次');
  });
  globalThis.__netOwner = true;
});

test('标题栏：点一下折叠 / 展开（展开套回记忆的高度）；点在开关或端口号上不算；没挂过面板时什么都不做', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });   // 面板的慢扫与重套用不占真时间
  globalThis.__netOwner = true;
  globalThis.localStorage.clear();
  localStorage.setItem('tftpPaneH', '240');
  localStorage.setItem('tftpPaneCollapsed', '0');
  globalThis.window.innerHeight = 700;
  const prevRaf = [globalThis.requestAnimationFrame, globalThis.cancelAnimationFrame];
  const debug = console.debug;                   // 控制器第一次套用高度会打一行调试日志：别混进测试输出
  console.debug = () => {};
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
  try {
    await withFetch(async () => ({ json: async () => ({ ok: true, tftp_pane_h: 240, tftp_pane_collapsed: false }) }), async () => {
      const C = await loadCtl();
      const pane = mkPane(240);
      C.initTftpResizer(pane, T());
      await flush();
      assert.equal(pane.style.height, '240px', '启动套上记忆的高度');
      C.onHeadClick({ target: { closest: (sel) => (sel ? {} : null) } });
      assert.equal(pane.classList.contains('collapsed'), false, '点在开关 / 端口号上：豁免，不折叠');
      C.onHeadClick({ target: { closest: () => null } });
      assert.deepEqual([pane.classList.contains('collapsed'), pane.style.height, localStorage.getItem('tftpPaneCollapsed')],
        [true, '', '1'], '点标题栏空白：折叠');
      C.onHeadClick();
      assert.deepEqual([pane.classList.contains('collapsed'), pane.style.height, localStorage.getItem('tftpPaneCollapsed')],
        [false, '240px', '0'], '再点：展开并套回记忆的高度');
      const bare = await loadCtl();                  // 没挂过面板（页面上没有这个节点）
      bare.onHeadClick({});
      bare.onHeadClick({ target: { closest: () => null } });
    });
  } finally {
    [globalThis.requestAnimationFrame, globalThis.cancelAnimationFrame] = prevRaf;
    console.debug = debug;
  }
});

// ---- 改端口 / 启动在途时与别的动作交错；一次性请求的超时 ----

test('改端口的链在途时，状态刷新不拿后端报的旧端口盖回端口格', async () => {
  resetBanners();
  const run = async (C, be) => {
    await C.refreshTftp();
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');
    await flush();                                  // 链：停已到，起被扣住
    assert.deepEqual([be.st.hfs, be.st.port], [false, 8081], '前提：HFS 停着、后端报的还是 8081');
    await C.refreshTftp();                          // 轮询的一拍落在链在途里
    return C.tftpStore.get().httpPort;
  };
  const be = fakeBackend({ hfs: true, tftp: true, hold: { '/api/httpfile/start': 1 } });
  await withFetch(be.fetch, async () => {
    const C = await loadCtl();
    assert.equal(await run(C, be), 9090, '端口格被轮询盖回了链动手之前的端口');
    be.release();
    await flush(); await flush();
    assert.deepEqual([be.st.port, banners().at(-1), C.tftpStore.get().httpPort], [9090, 'HFS 端口已切换为 9090', 9090],
      '链收尾：后端、提示、端口格是同一个端口');
  });
  // 对照：链在途时照盖
  resetBanners();
  const be2 = fakeBackend({ hfs: true, tftp: true, hold: { '/api/httpfile/start': 1 } });
  await withFetch(be2.fetch, async () => {
    const C = await loadCtl(mutant(read('net/tftp-ctl.js'), 'portEditing && !_hfsRestartBusy) {', 'portEditing) {'));
    assert.equal(await run(C, be2), 8081, '变异体：轮询把端口格盖回了旧值');
    be2.releaseAll();
    await flush(); await flush();
  });
});

test('起的在途时又改了端口：提示说的是真正起来的那个端口；后来改的仍等下次启动、停机后显示它', async () => {
  resetBanners();
  const be = fakeBackend({ hold: { '/api/httpfile/start': 1 } });
  await withFetch(be.fetch, async () => {
    const C = await loadCtl();
    await C.refreshTftp();
    const starting = C.toggleTftp();                 // 停机 → 启动
    await flush();                                   // TFTP 已起，HFS 的起被扣住（发请求那一刻是 8081）
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');                  // 这一会儿改的：服务还没起来，按「启动后生效」记
    be.release();
    await starting; await flush();
    assert.deepEqual(be.st.calls.filter((c) => c.startsWith('hfs:start:')), ['hfs:start:8081'], '真正起来的是发请求那一刻的端口');
    assert.equal(banners().at(-1), 'TFTP/HFS 已启动（HFS 端口 8081）', '提示不许照着后来的值说');
    assert.deepEqual([C.tftpStore.get().httpPortPending, C.tftpStore.get().httpPort], [true, 8081],
      '运行中显示实际在听的端口；后来改的那个没生效，仍记成待生效');
    await C.toggleTftp(); await flush(); await flush();   // 停机
    assert.deepEqual([C.tftpStore.get().httpPort, C.tftpStore.get().httpPortPending], [9090, true],
      '停机后显示的就是下次启动要用的端口');
    await C.toggleTftp(); await flush();
    assert.ok(be.st.calls.includes('hfs:start:9090'), '下次启动用的就是显示的这一格');
  });
  // 对照：提示照着后来的值说
  resetBanners();
  const be2 = fakeBackend({ hold: { '/api/httpfile/start': 1 } });
  await withFetch(be2.fetch, async () => {
    const C = await loadCtl(mutant(read('net/tftp-ctl.js'), '（HFS 端口 ${port}）', '（HFS 端口 ${_httpFilePort}）'));
    await C.refreshTftp();
    const starting = C.toggleTftp();
    await flush();
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');
    be2.release();
    await starting; await flush();
    assert.equal(banners().at(-1), 'TFTP/HFS 已启动（HFS 端口 9090）', '变异体：说的是后来改的端口，真正起来的是 8081');
  });
  // 对照：起来就把「待生效」清掉，不管起的是不是现行端口
  resetBanners();
  const be3 = fakeBackend({ hold: { '/api/httpfile/start': 1 } });
  await withFetch(be3.fetch, async () => {
    const C = await loadCtl(mutant(read('net/tftp-ctl.js'), 'if (j2.ok && _httpFilePort === port) ', 'if (j2.ok) '));
    await C.refreshTftp();
    const starting = C.toggleTftp();
    await flush();
    C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
    C.finishPortEdit(true, '9090');
    be3.release();
    await starting; await flush(); await flush();
    await C.toggleTftp(); await flush(); await flush();
    assert.equal(C.tftpStore.get().httpPort, 8081, '变异体：没生效的端口被当成已生效，停机后显示与下次启动用的端口对不上');
  });
});

test('/api/theme 的两个请求都带超时信号：后端挂死时到点自断，不留没人接的拒绝', async () => {
  globalThis.__netOwner = true;
  const rs = { pane: mkPane(200), savedH: 240, dragging: false, collapsed: false, appliedLog: true, uploadTimer: 0 };
  const hanging = (o) => new Promise((_, rej) => {
    if (o && o.signal) o.signal.addEventListener('abort', () => { globalThis.__themeAborted++; rej(o.signal.reason); });
  });                                             // 没带信号的请求：永远挂着
  const rejections = [];
  const onRej = (e) => rejections.push(e);
  process.on('unhandledRejection', onRej);
  try {
    await withFetch((url, o) => hanging(o), async () => {
      const C = await loadCtl(mutant(read('net/tftp-ctl.js'), 'const REQ_TIMEOUT_MS = 4000;', 'const REQ_TIMEOUT_MS = 30;'));
      globalThis.__themeAborted = 0;
      C._rsSeedFromServer(rs);                     // 启动种子（GET）
      C._rsUploadSaved(rs);                        // 上传（POST）：500ms 去抖后才发
      await sleep(700);
      assert.equal(globalThis.__themeAborted, 2, '两个请求都被超时信号断掉');
    });
    await sleep(30);
    assert.deepEqual(rejections, [], '断掉的请求各有 catch，不冒成没人接的拒绝');
  } finally { process.off('unhandledRejection', onRej); }
  // 对照：种子请求不带信号——挂死的那一个永远不断
  rejections.length = 0;
  process.on('unhandledRejection', onRej);
  try {
    await withFetch((url, o) => hanging(o), async () => {
      const C = await loadCtl(mutant(
        mutant(read('net/tftp-ctl.js'), 'const REQ_TIMEOUT_MS = 4000;', 'const REQ_TIMEOUT_MS = 30;'),
        "fetch('/api/theme', { signal: AbortSignal.timeout(REQ_TIMEOUT_MS) }).then(", "fetch('/api/theme').then("));
      globalThis.__themeAborted = 0;
      C._rsSeedFromServer(rs);
      C._rsUploadSaved(rs);
      await sleep(700);
      assert.equal(globalThis.__themeAborted, 1, '变异体：只有上传那一个被断掉，种子的请求还挂着');
    });
  } finally { process.off('unhandledRejection', onRej); }
});

// 「链冒出的异常有人接」的正向断言在这里；对照是手工的（去掉 .catch 后 node --test 报 1 条未处理拒绝、本用例红）：
// 测试运行器自己也监听未处理拒绝并把它算作当前用例失败，文件内置的对照抓到它时就已经是红的了
test('改端口的链自己冒出异常：不成为没人接的拒绝，在途标记照样放开', async () => {
  const rejections = [];
  const onRej = (e) => rejections.push(e);
  process.on('unhandledRejection', onRej);
  try {
    const be = fakeBackend({ hfs: true, tftp: true });
    await withFetch(be.fetch, async () => {
      const C = await loadCtl();
      await C.refreshTftp();
      globalThis.__netLog = Object.freeze({});        // 让提示抛：横幅替身往它上面记
      try {
        C.tftpStore.set({ portEditing: true, portEditOld: '8081' });
        C.finishPortEdit(true, '9090');
        await flush(); await flush();
        assert.ok(be.st.calls.includes('hfs:start:9090'), '前提：链走到了起');
      } finally { resetBanners(); }
      // 在途标记放开了：再改一次照常走链
      be.st.calls.length = 0;
      C.tftpStore.set({ portEditing: true, portEditOld: '9090' });
      C.finishPortEdit(true, '7070');
      await flush(); await flush();
      assert.deepEqual([be.st.port, banners().at(-1)], [7070, 'HFS 端口已切换为 7070']);
    });
    await sleep(30);
    assert.deepEqual(rejections, [], '链冒出的异常由提交端口的那一处接住');
  } finally { process.off('unhandledRejection', onRej); }
});
