// 传输与下载（net/tftp.js、net/downloads.js 及各自的 pure 与 .jsx 组件）迁 React 后的自测：
// 纯函数（fmtSize / transferView / fileView / 脏检查 key；fmtBytes / stateText / rowPct / barClass / rowActs / orderedRows）、
// 控制器行为（refreshTftp 抓取落仓库、分区折叠记忆、目录内联编辑）、
// 两个 React 组件的 SSR 结构（类名 / data-* / 文案与旧模板一致）。只依赖 Node 内置模块与工程 vendor 的 React，不写盘。
// 改端口串行链 / 端口编辑收尾 / 下载中心事件与横幅在 gaps-failure-handling.test.mjs 与真机验收里覆盖。
import test from 'node:test';
import assert from 'node:assert/strict';
import { stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

// 顶层碰界面的宿主模块换成只记调用的替身
const T = (extra = {}) => ({ addEventListener() {}, removeEventListener() {}, appendChild() {}, remove() {}, style: {}, classList: { contains: () => false, add() {}, remove() {} }, ...extra });
globalThis.window = globalThis.window || T();
globalThis.document = globalThis.document || { body: T(), createElement: () => T(), querySelectorAll: () => [], getElementById: () => null };
stubWeb('core/util.js', `
export const $ = () => null;
export const showBanner = (text) => { (globalThis.__netLog.banners = globalThis.__netLog.banners || []).push(String(text)); };
export const shell = { available: false, has: () => false };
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
