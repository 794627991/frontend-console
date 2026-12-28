// 文件对比的「A→B 同步」与「保存 B」：网盘环境下把 A 的改动同步到 B 后必须能存回磁盘
// （用户拍板「A->B 把A的改动同步到B上，然后保存不了！必须修复」）。
// 做法同 editor-wiring.test.mjs：stubs + minidom 假 DOM 真跑真模块，monaco 替身记录调用。
// 只依赖 Node 内置模块，不写盘。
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
if (!doc.createDocumentFragment) doc.createDocumentFragment = () => doc.createElement('div');
doc.createDocumentFragment = () => doc.createElement('div');
if (!doc.getElementById) {
  doc.getElementById = (id) => {
    let found = null;
    const walk = (n) => {
      if (found) return;
      if (n.nodeType === 1 && n.attrs && n.attrs.id === id) { found = n; return; }
      for (const c of n.childNodes || []) walk(c);
    };
    walk(doc.body || doc);
    return found;
  };
}

// ---- 记录桩 ----
globalThis.__banners = [];
globalThis.__confirmAns = true;
globalThis.__confirmCalls = [];
globalThis.__fetches = [];
globalThis.__fetchReply = () => ({ ok: true, status: 200, json: async () => ({ ok: true }) });
stubWeb('core/shell.js', `export const shell = { available: false, has: () => false, raw: null, onOpenFile() {} };`);
stubWeb('core/drag.js', `export function dragable() {}`);
stubWeb('core/splitter.js', `export function vSplitter() {}`);
stubWeb('core/dialog.js', `
export async function _edConfirm(msg) { globalThis.__confirmCalls.push(msg); return globalThis.__confirmAns; }
export async function _ddConfirm() { return true; }`);
stubWeb('core/sense.js', `export function onUiAction() {}`);
stubWeb('core/file-open.js', `export function registerFileOpener() {} export function fileOpenerFor() { return null; } export function onRecentOpen() {} export function registerSmartOpener() {} export function smartOpen() {}`);
stubWeb('core/util.js', `
export const $ = () => null;
export const _HK = {};
export const _dropZoneOf = () => '';
export const _fmtSize = (n) => String(n);
export let activePortId = null;
export const connections = (globalThis.__dvConns || (globalThis.__dvConns = {}));
export const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;');
export const hkMatch = () => false;
export const notifyTask = () => 1;
export const notifyTaskDone = () => {};
export const portList = globalThis.__portListEl;
export const set_activePortId = (v) => { activePortId = v; };
export const showBanner = (msg, ms, isErr) => { globalThis.__banners.push({ msg, isErr: !!isErr }); };
export const sortKeyFn = () => [0, ''];
export const tabs = globalThis.__tabsEl;
export const termArea = globalThis.__termAreaEl;
`);
stubWeb('core/tabs.js', `
export const _initTabDrag = () => {};
export const addTabMenuItems = () => {};
export const registerTabKind = () => {};
export const removeConn = () => {};
export const runEditorCloseGuards = () => {};
export const runTabDisposed = () => {};
export const setEditorClose = () => {};
export const setEditorStatText = () => {};
export const switchTab = () => {};
export const tabKindApi = () => null;
export const tabKindSpec = () => null;
export const tabSignal = () => new AbortController().signal;
export const takeTabBack = () => null;
export const tabClose = (pid) => { delete globalThis.__dvConns[pid]; };
export const tabDispose = () => {};
export const extendTabKind = () => {};
export const tabKind = () => null;
`);
stubWeb('editor/monaco-bridge.js', `
export function monacoLangFor() { return 'plaintext'; }
export function _monacoThemeName() { return 'vs'; }
export async function monacoInit() { return globalThis.__monaco; }
`);
stubWeb('editor/file-icons.js', `export function fileIconHtml() { return ''; } export function dirIconHtml() { return ''; }`);
stubWeb('term/sidebar.js', `export function _recentAdd() {} export function fcSidebarShow() {} export function refreshSidebar() {}`);
stubWeb('core/ctx-menu.js', `export function hideCtxMenu() {} export function buildCtxMenu() {}`);
stubWeb('core/icons.js', `export const ICO16 = new Proxy({}, { get: () => '' }); export const ICO = ICO16;`);
stubWeb('editor/diff-viewer-view.js', `
import { diffShellApi } from './diff-viewer-state.js';
diffShellApi.mount = (host, store, ctl) => {
  globalThis.__dvMounts.push({ host, store, ctl });
  host.innerHTML = '<div class="log-viewer-toolbar"><button class="lv-btn" data-diff-action="sync">sync</button></div><div class="diff-holder"></div>';
  return { root: {}, unmount() { globalThis.__dvUnmounts += 1; } };
};
diffShellApi.mountPick = (host, store, ctl) => ({ root: {}, unmount() {} });`);
globalThis.__dvMounts = [];
globalThis.__dvUnmounts = 0;
globalThis.__tabsEl = doc.createElement('div');
globalThis.__tabsEl.innerHTML = '<div class="tab-bar-actions"></div>';
globalThis.__termAreaEl = doc.createElement('div');
globalThis.__portListEl = doc.createElement('div');
for (const id of ['tabs', 'portList']) { const e = doc.createElement('div'); e.setAttribute('id', id); doc.body.appendChild(e); }
doc.body.appendChild(globalThis.__tabsEl);
doc.body.appendChild(globalThis.__termAreaEl);

globalThis.fetch = async (url, opts) => {
  const u = String(url || '');
  globalThis.__fetches.push({ url: u, body: opts && opts.body ? JSON.parse(opts.body) : null });
  const r = globalThis.__fetchReply(u, opts);
  return r;
};

// ---- 可编的 monaco 替身：模型文本存在 model.text 上，executeEdits 改它 ----
function makeMonaco() {
  const created = { diffEd: null, models: [] };
  const mkModel = (text) => {
    const m = {
      text, edits: [], onContent: [],
      getValue(pref) { return this.text; },
      setValue(v) { this.text = v; for (const cb of this.onContent) cb(); },
      getLineCount() { return this.text.split('\n').length; },
      getLineMaxColumn() { const ls = this.text.split('\n'); return ls[ls.length - 1].length + 1; },
      getLineLength() { return 0; },
      getLinesContent() { return this.text.split('\n'); },
      dispose() {},
    };
    created.models.push(m);
    return m;
  };
  const monaco = {
    editor: {
      EndOfLinePreference: { TextDefined: 0, LF: 1, CRLF: 2 },
      createModel(text) { return mkModel(text); },
      createDiffEditor(holder, opts) {
        const ed = {
          opts, model: null, changeCbs: [], updateCbs: [],
          setModel(m) { this.model = m; },
          getModel() { return this.model; },
          updateOptions() {},
          onDidUpdateDiff(cb) { this.updateCbs.push(cb); },
          goToDiff() {},
          revealFirstDiff() {},
          getLineChanges() { return this.changes || []; },
          getOriginalEditor() { return { updateOptions() {}, focus() {} }; },
          getModifiedEditor() {
            const self = this;
            return {
              updateOptions() {}, focus() {},
              getModel() { return self.model && self.model.modified; },
              onDidChangeModelContent(cb) { self.changeCbs.push(cb); },
              executeEdits(source, edits) {
                for (const e of edits) {
                  self.lastEdit = { source, edits };
                  self.model.modified.text = e.text;
                  // 真实 Monaco 的 executeEdits 会派发 onDidChangeModelContent
                  for (const cb of self.changeCbs) cb();
                }
              },
            };
          },
          dispose() {},
        };
        created.diffEd = ed;
        return ed;
      },
    },
  };
  return { monaco, created };
}

async function openTab(aText, bText, extra = {}) {
  // 同 A/B 的旧连接会命中复用分支：每个用例重开前清掉连接表
  if (!globalThis.__dvConns) globalThis.__dvConns = {};
  for (const k of Object.keys(globalThis.__dvConns)) delete globalThis.__dvConns[k];
  globalThis.__dvMounts.length = 0;
  globalThis.__fetches.length = 0;
  globalThis.__banners.length = 0;
  globalThis.__confirmCalls.length = 0;
  const { monaco, created } = makeMonaco();
  globalThis.__monaco = monaco;
  globalThis.__fetchReply = (u) => {
    if (extra.reply) { const r = extra.reply(u); if (r) return r; }
    if (u.includes('/api/ed/open') || u.includes('/api/read_text')) {
      const isA = u.includes(encodeURIComponent('A.txt')) || u.includes('name=a.txt');
      const t = isA ? aText : bText;
      return { ok: true, status: 200, json: async () => ({ ok: true, name: isA ? 'A.txt' : 'B.txt', text: t,
        used_enc: extra.enc || 'utf-8', has_bom: !!extra.bom, mtime: extra.mtime == null ? 1000 : extra.mtime, path: isA ? 'D:/w/A.txt' : 'D:/w/B.txt' }) };
    }
    return { ok: true, status: 200, json: async () => ({ ok: true }) };
  };
  const diff = await import(pathToFileURLOf('editor/diff-viewer.js'));
  const conn = await diff.buildDiffViewerTab(extra.aPath || 'D:/w/A.txt', extra.bPath || 'D:/w/B.txt', true);
  return { conn, created, diff };
}
import { pathToFileURL } from 'node:url';
const pathToFileURLOf = (rel) => pathToFileURL(path.join(projectRoot, 'web/js', rel)).href;

test('读入时记录 B 的编码 / BOM / 换行 / mtime 基线（_diffMetaOf 经 buildDiffViewerTab 落 conn）', async () => {
  const { conn } = await openTab('a\n', 'b1\r\nb2\r\n', { enc: 'gb18030', bom: true, mtime: 1234.5 });
  assert.equal(conn._bMeta.enc, 'gb18030');
  assert.equal(conn._bMeta.bom, true);
  assert.equal(conn._bMeta.eol, 'crlf');
  assert.equal(conn._bMeta.mtime, 1234.5);
  assert.equal(conn._bMeta.realPath, 'D:/w/B.txt');
  assert.equal(conn.dirty, false);
});

test('A→B 同步：两侧一致不动作；有差异时用 A 原文替换 B 的 model 并标脏；不改磁盘', async () => {
  const { conn, created } = await openTab('A1\nA2\n', 'B1\n');
  const diffEd = created.diffEd;
  // 一致：不写 model、不改脏
  diffEd.changes = [];
  await globalThis.__dvMounts[0].ctl.action('sync');
  assert.equal(conn.dirty, false);
  assert.equal(diffEd.model.modified.text, 'B1\n');
  // 有差异：executeEdits 把 A 原文同步进 B 的 model
  diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 2, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  assert.equal(diffEd.model.modified.text, 'A1\nA2\n');
  assert.equal(conn.dirty, true);
  assert.ok(globalThis.__banners.some((b) => b.msg.includes('同步到 B')), '有提示');
  assert.ok(!globalThis.__fetches.some((f) => f.url.includes('/api/ed/save')), '同步只改 model 不写盘');
  // tab 标题带 * 标脏、仓库 dirty 为真
  assert.equal(conn.tab.querySelector('.label').textContent, '*A.txt ↔ B.txt');
  assert.equal(conn._diffStore.get().dirty, true);
});

test('同步失败兜底：executeEdits 不可用时 setValue 整套写入（结果等价）', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n');
  const diffEd = created.diffEd;
  diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  diffEd.getModifiedEditor().executeEdits = () => { throw new Error('no edits'); };
  await globalThis.__dvMounts[0].ctl.action('sync');
  assert.equal(diffEd.model.modified.text, 'A1\n');
  assert.equal(conn.dirty, true);
});

test('保存 B：CRLF 原样还原、带 enc / bom / expect_mtime 走 /api/ed/save；成功后清脏并更新 mtime', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\r\nB2\r\n', { enc: 'gb18030', bom: true, mtime: 2000 });
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 2 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  globalThis.__fetchReply = (u) => (u.includes('/api/ed/save')
    ? { ok: true, status: 200, json: async () => ({ ok: true, path: 'D:/w/B.txt', mtime: 2001 }) }
    : { ok: true, status: 200, json: async () => ({ ok: true }) });
  globalThis.__fetches.length = 0;
  await globalThis.__dvMounts[0].ctl.action('save');
  const f = globalThis.__fetches.find((x) => x.url.includes('/api/ed/save'));
  assert.ok(f, '发了保存请求');
  assert.equal(f.body.path, 'D:/w/B.txt');
  assert.equal(f.body.text, 'A1\r\n', '按 B 原本的 CRLF 写回（B 是 CRLF 文件，不改成 LF）');
  assert.equal(f.body.enc, 'gb18030');
  assert.equal(f.body.bom, true);
  assert.equal(f.body.expect_mtime, 2000);
  assert.equal(conn.dirty, false);
  assert.equal(conn._bMeta.mtime, 2001);
  assert.equal(conn.tab.querySelector('.label').textContent, 'A.txt ↔ B.txt', '保存后去掉 *');
});

test('保存 B：CRLF 文件多行内容按 CRLF 还原写回（不把整文件 EOL 改掉）', async () => {
  const { conn, created } = await openTab('A1\nA2\n', 'B1\r\nB2\r\n');
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 2, modifiedStartLineNumber: 1, modifiedEndLineNumber: 2 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  // 模型被同步为 LF（getValue(LF) 口径），保存时还原成 B 原本的 CRLF
  const mod = created.diffEd.model.modified;
  const origGet = mod.getValue.bind(mod);
  mod.getValue = () => 'A1\nA2\n';
  globalThis.__fetches.length = 0;
  globalThis.__fetchReply = () => ({ ok: true, status: 200, json: async () => ({ ok: true, mtime: 9 }) });
  await globalThis.__dvMounts[0].ctl.action('save');
  const f = globalThis.__fetches.find((x) => x.url.includes('/api/ed/save'));
  assert.equal(f.body.text, 'A1\r\nA2\r\n');
  mod.getValue = origGet;
});

test('保存 B：没有修改不请求；409 冲突走确认（取消不重发、同意带 force 重发）', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n');
  // 无修改
  globalThis.__fetches.length = 0;
  await globalThis.__dvMounts[0].ctl.action('save');
  assert.ok(!globalThis.__fetches.some((x) => x.url.includes('/api/ed/save')), '没改不发请求');
  // 同步后保存 → 409
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  globalThis.__fetches.length = 0;
  globalThis.__confirmAns = false;
  globalThis.__fetchReply = (u) => (u.includes('/api/ed/save')
    ? { ok: false, status: 409, json: async () => ({ ok: false, err: '磁盘文件已被其他程序修改', conflict: true }) }
    : { ok: true, status: 200, json: async () => ({ ok: true }) });
  await globalThis.__dvMounts[0].ctl.action('save');
  assert.equal(globalThis.__fetches.filter((x) => x.url.includes('/api/ed/save')).length, 1, '取消后不重发');
  assert.equal(conn.dirty, true, '取消后仍脏');
  assert.ok(globalThis.__confirmCalls.length === 1 && globalThis.__confirmCalls[0].includes('已被其他程序修改'));
  // 同意覆盖 → 带 force 重发（expect_mtime 不再带）
  globalThis.__confirmAns = true;
  globalThis.__fetches.length = 0;
  let n = 0;
  globalThis.__fetchReply = (u) => {
    if (!u.includes('/api/ed/save')) return { ok: true, status: 200, json: async () => ({ ok: true }) };
    n++;
    return n === 1
      ? { ok: false, status: 409, json: async () => ({ ok: false, conflict: true }) }
      : { ok: true, status: 200, json: async () => ({ ok: true, mtime: 3000 }) };
  };
  await globalThis.__dvMounts[0].ctl.action('save');
  const saves = globalThis.__fetches.filter((x) => x.url.includes('/api/ed/save'));
  assert.equal(saves.length, 2);
  assert.equal(saves[0].body.expect_mtime, 1000);
  assert.equal(saves[1].body.expect_mtime, undefined, '强制覆盖不带 CAS');
  assert.equal(conn.dirty, false);
});

test('保存 B：后端报错时保持脏态并提示；取不到 B 内容时不拿空串存盘', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n');
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  globalThis.__fetches.length = 0;
  globalThis.__banners.length = 0;
  globalThis.__fetchReply = (u) => ({ ok: false, status: 500, json: async () => ({ ok: false, err: '拒绝访问' }) });
  await globalThis.__dvMounts[0].ctl.action('save');
  assert.equal(conn.dirty, true, '失败保持脏态');
  assert.ok(globalThis.__banners.some((b) => b.isErr && b.msg.includes('保存失败') && b.msg.includes('拒绝访问')));
  // 模型没了（取不到文本）→ 不发保存请求
  globalThis.__fetches.length = 0;
  const bad = { ...conn, diffEd: { getModel: () => ({ original: null, modified: null }) }, _saving: false };
  globalThis.__dvConns[conn.portId] = conn;
  const before = conn.diffEd;
  conn.diffEd = bad.diffEd;
  await globalThis.__dvMounts[0].ctl.action('save');
  assert.ok(!globalThis.__fetches.some((x) => x.url.includes('/api/ed/save')), '取不到文本不写盘');
  conn.diffEd = before;
});

test('保存 B：未保存时互换 / 切二进制对比先确认（取消则不动）；保存成功才清脏', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n');
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  assert.equal(conn.dirty, true);
  globalThis.__confirmAns = false;
  await globalThis.__dvMounts[0].ctl.action('swap');
  assert.equal(conn.aName, 'A.txt', '取消互换：没换侧');
  assert.equal(globalThis.__confirmCalls.length, 1, '弹了确认');
  globalThis.__confirmAns = true;
  await globalThis.__dvMounts[0].ctl.action('swap');
  assert.equal(conn.bName, 'A.txt', '同意互换：B 侧变成原 A');
  assert.equal(conn._bMeta.enc, 'utf-8', '元信息随侧换');
});

test('Ctrl+S 经 conn._dvKey 走保存（仅当前活动 tab）', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n');
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  // 让这个 tab 成为活动 tab（util.js 替身的 activePortId 是模块内 let，经 set_activePortId 写）
  const util = await import(pathToFileURLOf('core/util.js'));
  util.set_activePortId(conn.portId);
  globalThis.__fetches.length = 0;
  globalThis.__fetchReply = () => ({ ok: true, status: 200, json: async () => ({ ok: true, mtime: 55 }) });
  let prevented = false;
  fireDoc('keydown', { ctrlKey: true, key: 's', preventDefault() { prevented = true; } });
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.equal(prevented, true, '活动 tab 拦下 Ctrl+S');
  assert.ok(globalThis.__fetches.some((x) => x.url.includes('/api/ed/save')), 'Ctrl+S 走到保存');
  assert.equal(conn._bMeta.mtime, 55);
});

test('手改 B 侧文本：经 onDidChangeModelContent 回调变脏（撤销回原样 auto 变干净）', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n');
  const diffEd = created.diffEd;
  assert.equal(conn.dirty, false);
  // 模拟用户直接改 modified model（不同于 A→B 同步：不调 _diffSyncToB）
  diffEd.model.modified.text = 'B1-edited\n';
  for (const cb of diffEd.changeCbs) cb();
  assert.equal(conn.dirty, true, '手改后脏');
  assert.equal(conn.tab.querySelector('.label').textContent, '*A.txt ↔ B.txt');
  assert.equal(conn._diffStore.get().dirty, true);
  // 撤销回原内容 → 自动变干净
  diffEd.model.modified.text = 'B1\n';
  for (const cb of diffEd.changeCbs) cb();
  assert.equal(conn.dirty, false, '改回原内容自动变干净');
  assert.equal(conn.tab.querySelector('.label').textContent, 'A.txt ↔ B.txt');
});

test('原文件无法无损解码（utf-8(replace)）：拒绝保存并不发请求', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n', { enc: 'utf-8(replace)' });
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  globalThis.__fetches.length = 0;
  globalThis.__banners.length = 0;
  await globalThis.__dvMounts[0].ctl.action('save');
  assert.ok(!globalThis.__fetches.some((x) => x.url.includes('/api/ed/save')), '拒发保存请求');
  assert.ok(globalThis.__banners.some((b) => b.isErr && b.msg.includes('无法无损解码')));
  assert.equal(conn.dirty, true);
});

test('保存往返期间互换：结果不落到新侧元信息上', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n');
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  // 保存请求挂起：先不发回
  let release;
  const gate = new Promise((r) => { release = r; });
  globalThis.__fetchReply = () => ({ ok: true, status: 200, json: async () => { await gate; return { ok: true, mtime: 888 }; } });
  const p = globalThis.__dvMounts[0].ctl.action('save');
  // 在途期间点互换：应被拦下
  await globalThis.__dvMounts[0].ctl.action('swap');
  assert.equal(conn.aName, 'A.txt', '保存中不接受互换');
  release();
  await p;
  assert.equal(conn._bMeta.mtime, 888, '保存结果落到原 B');
});

test('files/ 站内文件：保存走 name 分支并带 expect_mtime（与外部路径同口径）', async () => {
  const { conn, created } = await openTab('A1\n', 'B1\n', { aPath: 'files/a.txt', bPath: 'files/b.txt' });
  assert.equal(conn._bMeta.realPath, null);
  created.diffEd.changes = [{ originalStartLineNumber: 1, originalEndLineNumber: 1, modifiedStartLineNumber: 1, modifiedEndLineNumber: 1 }];
  await globalThis.__dvMounts[0].ctl.action('sync');
  globalThis.__fetches.length = 0;
  globalThis.__fetchReply = (u) => (u.includes('/api/ed/save')
    ? { ok: true, status: 200, json: async () => ({ ok: true, mtime: 77 }) }
    : { ok: true, status: 200, json: async () => ({ ok: true }) });
  await globalThis.__dvMounts[0].ctl.action('save');
  const f = globalThis.__fetches.find((x) => x.url.includes('/api/ed/save'));
  assert.ok(f);
  assert.equal(f.body.name, 'b.txt');
  assert.equal(f.body.path, undefined);
  assert.equal(f.body.expect_mtime, 1000);
  assert.equal(conn.dirty, false);
  assert.equal(conn._bMeta.mtime, 77);
});
