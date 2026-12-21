// 日志查看器的自测：纯函数（log-viewer-pure.js，滚动映射在 log-viewer-scroll.test.mjs 另测）、
// 控制器（log-viewer-ctl.js）的行为、组件（log-viewer.jsx 转译产物）SSR 结构与 buildLogViewer 装配。
// 过期保护 / 接线 / 关闭链 / 激活排帧仍由 guard-wiring、log-viewer-wiring、tab-signal、raf-wiring 覆盖。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');

// 宿主模块换成只记调用的替身（组件与控制器顶层就要 import 它们）
// 组件模块顶层就挂 window / document 监听（拖拽遮罩）：给假宿主让它在 node 里能加载
const T = (extra = {}) => ({ addEventListener() {}, removeEventListener() {}, appendChild() {}, remove() {}, style: {}, classList: { contains: () => false }, ...extra });
globalThis.window = globalThis.window || T();
globalThis.document = globalThis.document || { body: T(), createElement: () => T(), querySelectorAll: () => [] };
const LOG = 'globalThis.__lvLog = globalThis.__lvLog || {};\n';
stubWeb('core/util.js', LOG + `
export const $ = () => null;
export const activePortId = null;
export const connections = (globalThis.__lvConn = globalThis.__lvConn || {});
export const tabs = { get children() { return globalThis.__lvTabs.children; },
  querySelector: (...a) => globalThis.__lvTabs.querySelector(...a),
  insertBefore: (...a) => globalThis.__lvTabs.insertBefore(...a) };
export const termArea = { get children() { return globalThis.__lvTerm.children; },
  querySelector: (...a) => globalThis.__lvTerm.querySelector(...a),
  appendChild: (...a) => globalThis.__lvTerm.appendChild(...a) };
export function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;'); }
export function fcDropZoneOf() { return ''; }
export function fmtTs(ms) { return 'T' + ms; }
export function showBanner(text) { (globalThis.__lvLog.banners = globalThis.__lvLog.banners || []).push(String(text)); }
export function sortKeyFn(a) { return [2, a]; }
export function set_activePortId(v) { globalThis.__lvLog.active = v; }
export function switchTab(pid) { (globalThis.__lvLog.switched = globalThis.__lvLog.switched || []).push(pid); }`);
stubWeb('core/tabs.js', LOG + `
export function addTabDisposed(fn) { (globalThis.__lvDisposed = globalThis.__lvDisposed || []).push(fn); }
export function runTabDisposed() {}
export function removeConn(c) { delete globalThis.__lvConn[c.portId]; }
export function _initTabDrag() {}
export function switchTab(pid) { (globalThis.__lvLog.switched = globalThis.__lvLog.switched || []).push(pid); }
export function takeTabBack() { return null; }
export function extendTabKind() {}
export function registerTabKind() {}
const map = new WeakMap();
export function tabSignal(conn) {
  let ac = map.get(conn);
  if (!ac) { ac = new AbortController(); map.set(conn, ac); }
  return ac.signal;
}`);
stubWeb('term/sidebar.js', LOG + `
export function refreshSidebar() { globalThis.__lvLog.refresh = (globalThis.__lvLog.refresh || 0) + 1; }
export function refreshGlobalStatus() {}
export function _recentAdd(x) { (globalThis.__lvLog.recent = globalThis.__lvLog.recent || []).push(x); }`);

const pure = await web('editor/log-viewer-pure.js');
const ctl = await web('editor/log-viewer-ctl.js');
const { LogViewerApp } = await web('editor/log-viewer.js');
const { createElement } = await import('react');
const render = await serverRenderer();

const { hlSearchText, logScrollToRow, logRowToScroll, esc } = pure;
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };

// ---- 纯函数 ----

test('行文本高亮：原文上找命中、逐段转义、实体片段不被错切', () => {
  assert.equal(hlSearchText('a<b>c', 'b'), 'a&lt;<mark class="hl-hit">b</mark>&gt;c');
  assert.equal(hlSearchText('x amp; y', 'amp;'), 'x <mark class="hl-hit">amp;</mark> y');
  assert.equal(hlSearchText('Foo foo', 'FOO'), '<mark class="hl-hit">Foo</mark> <mark class="hl-hit">foo</mark>');
  assert.equal(hlSearchText('abc', ''), 'abc');
  assert.equal(hlSearchText('<a&b>', 'zz'), '&lt;a&amp;b&gt;');
  assert.equal(esc('"\'&<>'), '&quot;&#39;&amp;&lt;&gt;');
});

test('主视图滚动映射：未缩放按行高直算，缩放分支可达末行并钳制', () => {
  const small = { logState: { total: 100, scaled: false }, vlist: { clientHeight: 180 } };
  assert.equal(logScrollToRow(small, 36), 2);
  assert.equal(logRowToScroll(small, 5), 90);
  assert.equal(logRowToScroll(small, 99), 99 * 18, '未超限末尾行可直达');
  const big = { logState: { total: 700000, scaled: true }, vlist: { clientHeight: 180 } };
  const maxRow = 700000 - Math.ceil(180 / 18);
  const maxScroll = 10000000 - 180;
  assert.equal(logScrollToRow(big, 0), 0);
  assert.equal(logScrollToRow(big, maxScroll), maxRow);
  assert.equal(logRowToScroll(big, maxRow), maxScroll);
  assert.equal(logScrollToRow(big, maxScroll * 2), maxRow, '越界钳到 maxRow');
});

// ---- 控制器 ----

function rig() {
  const fetches = [];
  const conns = globalThis.__lvConn;
  for (const k of Object.keys(conns)) delete conns[k];
  const conn = { portId: 'log:a.log:1', meta: { kind: 'log', label: 'a.log', path: 'a.log' }, wrap: null };
  conns[conn.portId] = conn;
  ctl.initLogViewer(conn, 'a.log');
  const vlist = { scrollTop: 0, clientHeight: 180 };
  const results = { scrollTop: 0, clientHeight: 200 };
  conn.vlist = vlist;
  conn.vlistInner = { offsetHeight: 900 };
  conn.searchResults = results;
  conn.searchInput = { value: '', focus() {}, select() {} };
  conn.searchExclude = { value: '' };
  conn.jumpInput = { value: '' };
  conn.searchPane = {};
  const fetch = (url) => {
    fetches.push(String(url));
    let body = { ok: true };
    if (url.startsWith('/api/log_count')) body = { ok: true, total: 100 };
    else if (url.startsWith('/api/log_page')) {
      const u = new URL('http://x' + url);
      const off = +u.searchParams.get('offset');
      const lim = +u.searchParams.get('limit');
      body = { ok: true, lines: Array.from({ length: lim }, (_, i) => ({ text: '第' + (off + i) + '行', tag: i % 3 === 0 ? 'info' : '', ts: 0 })) };
    } else if (url.startsWith('/api/log_search')) {
      body = { ok: true, total: 2, lines: [{ row: 5 }, { row: 90 }] };
    }
    return Promise.resolve({ json: async () => body });
  };
  return { conn, fetches, fetch, vlist, results };
}

test('索引与首屏：log_count 之后填状态条、高度与可视区行；工具栏底部跳到末尾', async () => {
  const r = rig();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = r.fetch;
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    const st = r.conn._lvStore.get();
    assert.equal(r.conn.logState.total, 100);
    assert.equal(st.innerH, 100 * 18);
    assert.match(st.status, /^共 100 行 · 显示 0-19/);
    assert.ok(st.viewRows.length >= 10, '首屏行已渲染');
    assert.equal(st.viewRows[0].r, 0);
    assert.equal(st.viewRows[0].kc, 'kw-info');
    assert.match(st.viewRows[0].html, /<span class="hrow">0<\/span><span class="htag">info<\/span>第0行/);
    ctl.onToolbarAction(r.conn, 'bottom');
    assert.equal(r.vlist.scrollTop, 900);
    ctl.onToolbarAction(r.conn, 'top');
    assert.equal(r.vlist.scrollTop, 0);
  } finally { globalThis.fetch = oldFetch; }
});

test('行定位：滚动到目标行并亮闪烁标记，状态条带「已定位第 N 行」', async () => {
  const r = rig();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = r.fetch;
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    ctl.gotoLogLine(r.conn, 40);
    await flush();
    const st = r.conn._lvStore.get();
    assert.match(st.status, /已定位第 40 行/);
    assert.ok(r.vlist.scrollTop > 0, '滚到了目标附近');
    const target = st.viewRows.find((x) => x.r === 39);
    assert.ok(target, '目标行（第 40 行即索引 39）在可视区');
    assert.equal(st.flashRow, 39, '目标行带闪烁标记');
  } finally { globalThis.fetch = oldFetch; }
});

test('行定位：3.2 秒后清掉「已定位」提示并刷新状态条', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const r = rig();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = r.fetch;
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    ctl.gotoLogLine(r.conn, 40);
    t.mock.timers.tick(3300);
    const st = r.conn._lvStore.get();
    assert.doesNotMatch(st.status, /已定位/, '3.2 秒后提示清掉');
    assert.match(st.status, /^共 100 行 · 显示/, '状态条照常刷新');
  } finally { globalThis.fetch = oldFetch; }
});

test('查找分栏：搜索画命中计数与结果窗口，点击命中切换选中并跳主视图', async () => {
  const r = rig();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = r.fetch;
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    r.conn.searchInput.value = '第';
    await ctl.doLogSearch(r.conn);
    await flush();
    let st = r.conn._lvStore.get();
    assert.equal(st.paneShown, true);
    assert.equal(r.conn.logState.searchTotal, 2);
    assert.match(st.searchCountHtml, /命中 2 处/);
    assert.equal(st.resRows.length, 2);
    assert.equal(st.searchIdx, 0);
    assert.equal(st.resRows[1].row, 90);
    ctl.onResultClick(r.conn, 1, 90);
    st = r.conn._lvStore.get();
    assert.equal(r.conn.logState.searchIdx, 1);
    assert.equal(st.searchIdx, 1);
    ctl.toggleLogSearchPane(r.conn, false);
    assert.equal(r.conn._lvStore.get().paneShown, false);
    assert.equal(r.conn._lvStore.get().focusSeq, 1);
  } finally { globalThis.fetch = oldFetch; }
});

test('工具栏搜索：展开分栏并推进焦点序号；折叠按钮切显隐', () => {
  const r = rig();
  ctl.onToolbarAction(r.conn, 'search');
  let st = r.conn._lvStore.get();
  assert.equal(st.paneShown, true);
  assert.equal(st.focusSeq > 0, true);
  assert.equal(st.selectSeq, st.focusSeq, '工具栏搜索会全选输入框');
  ctl.onCollapseClick(r.conn);
  st = r.conn._lvStore.get();
  assert.equal(st.paneShown, false, '折叠按钮收起分栏');
});

test('输入清空复位：作废在途、迟到响应不再写回，清空搜索状态与计数', async () => {
  const r = rig();
  const oldFetch = globalThis.fetch;
  const oldRaf = globalThis.requestAnimationFrame;
  globalThis.requestAnimationFrame = (fn) => { fn(); return 1; };
  let release;   // 挂起的 log_search 响应：清空之后再放行，模拟「清空取消不了请求」
  globalThis.fetch = (url) => {
    if (String(url).startsWith('/api/log_search')) {
      return new Promise((res) => { release = () => res({ json: async () => ({ ok: true, total: 2, lines: [{ row: 5 }, { row: 90 }] }) }); });
    }
    return r.fetch(url);
  };
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    r.conn.logState.searchTotal = 3;                 // 复位前日志里已有上一轮的状态
    r.conn.logState.searchQ = '旧词';
    r.conn.logState.resultData = { 0: { row: 1 } };
    r.conn.searchInput.value = '第';
    const pending = ctl.doLogSearch(r.conn);         // 在途：fetch 还没回来
    await flush();
    assert.ok(release, '搜索请求已发出');
    r.conn.searchInput.value = '';
    ctl.onSearchInput(r.conn, '');
    r.conn.searchInput.value = '第';                  // 清空后又打了同样的词、还没回车
    release();                                       // 迟到的响应现在回来
    await pending;
    await flush();
    const st = r.conn._lvStore.get();
    assert.equal(r.conn.logState.searchQ, '', '迟到响应没有把旧词写回');
    assert.equal(r.conn.logState.searchTotal, 0, '结果计数仍为 0');
    assert.equal(r.conn.logState.searching, false);
    assert.equal(st.searchCountText, '');
    assert.equal(st.resRows.length, 0);
  } finally { globalThis.fetch = oldFetch; globalThis.requestAnimationFrame = oldRaf; }
});

test('搜索回车入口：onSearchEnter 用输入框的词发起搜索', async () => {
  const r = rig();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = r.fetch;
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    r.conn.searchInput.value = '第';
    ctl.onSearchEnter(r.conn);
    await flush();
    assert.equal(r.conn.logState.searchQ, '第');
    assert.equal(r.conn.logState.searchTotal, 2);
  } finally { globalThis.fetch = oldFetch; }
});

test('主视图滚动：onVlistScroll 节流合帧（连续滚动只排一拍），到点重画可视区切片', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const r = rig();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = r.fetch;
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    r.vlist.scrollTop = 500;
    ctl.onVlistScroll(r.conn);
    assert.ok(r.conn._scrollTimer, '排了一拍');
    r.vlist.scrollTop = 700;
    ctl.onVlistScroll(r.conn);
    assert.ok(r.conn._scrollTimer, '在途时不重复排拍');
    t.mock.timers.tick(50);
    await flush();
    assert.equal(r.conn._scrollTimer, null, '到点跑完清掉');
    const st = r.conn._lvStore.get();
    assert.ok(st.viewRows.some((x) => x.r >= 30 && x.r < 50), '按新位置重画了可视区');
  } finally { globalThis.fetch = oldFetch; }
});

test('跳转输入：Enter 越界 / 无结果给提示；合法序号改选中并滚到缩放映射位置；IME 合成态不处理', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const r = rig();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = r.fetch;
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    globalThis.__lvLog.banners = [];
    r.conn.jumpInput.value = '1';
    let prevented = 0;
    const ent = { key: 'Enter', preventDefault() { prevented++; } };
    ctl.onJumpKeyDown(r.conn, ent);
    assert.match(globalThis.__lvLog.banners.at(-1), /请先搜索/);
    assert.equal(prevented, 1);
    r.conn.searchInput.value = '第';
    await ctl.doLogSearch(r.conn);
    await flush();
    r.conn.jumpInput.value = '99';
    ctl.onJumpKeyDown(r.conn, ent);
    assert.match(globalThis.__lvLog.banners.at(-1), /1 - 2/);
    // 非 Enter / IME 合成态：什么都不做，也不拦默认行为
    const other = { key: 'a', preventDefault() { prevented++; } };
    const before = prevented;
    ctl.onJumpKeyDown(r.conn, other);
    ctl.onJumpKeyDown(r.conn, { key: 'Enter', nativeEvent: { isComposing: true }, preventDefault() { prevented++; } });
    assert.equal(prevented, before);
    assert.equal(r.conn.logState.searchIdx, 0);
    // 合法序号 2 → 选中第 2 条（序号 1）并滚到映射出的位置
    r.conn.jumpInput.value = '2';
    ctl.onJumpKeyDown(r.conn, ent);
    await flush();
    const ls = r.conn.logState;
    assert.equal(ls.searchIdx, 1);
    assert.equal(r.results.scrollTop, 20, '非缩放：命中 1 → scrollTop = 1 × 20');
    assert.equal(r.conn._lvStore.get().resRows.find((x) => x.i === 1).row, 90);
  } finally { globalThis.fetch = oldFetch; }
});

test('搜索结果窗口：超限命中走缩放映射，spacer 钳到 RES_MAX_H，窗口起点按缩放序号算', () => {
  const r = rig();
  const ls = r.conn.logState;
  ls.searchTotal = 600000;                         // 600000 × 20 > RES_MAX_H：缩放分支
  ls.searchQ = 'x';
  ls.resultData = { 300000: { row: 300000, text: 'hit300000' } };
  r.results.clientHeight = 200;
  const scrollTop = ctl.resHitToScroll(r.conn, 300000);
  r.results.scrollTop = scrollTop;
  const startHit = ctl.resScrollToHit(r.conn, scrollTop);
  assert.ok(startHit > 299000 && startHit < 301000, '缩放映射落在目标附近');
  ctl.renderLogResults(r.conn);
  const st = r.conn._lvStore.get();
  assert.equal(st.resSpacerH, 10000000, '占位钳到上限');
  assert.equal(ls.resRenderStart, startHit - 5, '缩放模式下窗口起点 = 缩放命中 − 5');
  assert.equal(ls.resRenderEnd, startHit + Math.ceil(200 / 20) + 10, '终点按缩放命中向后取一屏');
  const mine = st.resRows.find((x) => x.i === 300000);
  assert.ok(mine && /hit300000/.test(mine.html), '窗口内的命中行被渲染');
  assert.equal(st.resTop, scrollTop, 'viewport 平移到当前 scrollTop');
});

// ---- React 组件 SSR ----

function makeConn(state = {}) {
  const ls = Object.assign({
    status: '共 100 行 · 显示 0-12', innerH: 1800, vpTop: 0, viewRows: [], paneShown: false,
    searchCountHtml: '', resSpacerH: 0, resTop: 0, resRows: [], focusSeq: 0, selectSeq: 0,
  }, state);
  const store = { get: () => ls, subscribe: () => () => {} };
  return { wrap: { querySelector: () => null }, logState: ls, _lvStore: store };
}

test('组件 · 结构与类名：工具栏三钮、虚拟列表、查找分栏、状态条与初始态一致', () => {
  const html = render(createElement(LogViewerApp, { conn: makeConn() }));
  assert.ok(html.includes('class="log-viewer"'));
  assert.ok(html.includes('data-lv-action="search"'));
  assert.ok(html.includes('data-lv-action="top"') && html.includes('data-lv-action="bottom"'));
  assert.ok(html.includes('class="vlist"') && html.includes('class="vlist-inner" style="height:1800px"'));
  assert.ok(html.includes('class="vlist-viewport" style="top:0px"'));
  assert.ok(html.includes('class="log-search-input"') && html.includes('class="log-search-exclude"'));
  assert.ok(html.includes('log-search-btn') && html.includes('log-jump-input'));
  assert.ok(html.includes('log-search-collapse'));
  assert.ok(html.includes('class="log-viewer-status">共 100 行 · 显示 0-12<'));
  assert.ok(html.includes('log-search-pane') && html.includes('display:none'));
});

test('组件 · 渲染行与结果行：主视图 hline 带 data-row/等级/cur/闪烁，结果行带 data-i/data-row/active/加载中', () => {
  const conn = makeConn({
    paneShown: true,
    vpTop: 360,
    viewRows: [
      { r: 20, top: 0, kc: 'kw-error', cur: true, title: '坏<行>', html: 'A' },
      { r: 21, top: 18, kc: '', cur: false, title: 'b', html: 'B' },
    ],
    resSpacerH: 40,
    resTop: 100,
    resRows: [
      { i: 0, top: 0, row: 5, title: 'x', html: 'R0' },
      { i: 1, top: 20, loading: true },
    ],
    flashRow: 21,
    searchIdx: 0,
  });
  const html = render(createElement(LogViewerApp, { conn }));
  assert.ok(html.includes('class="hline kw-error cur" style="top:0px" data-row="20" title="坏&lt;行&gt;"'));
  assert.ok(html.includes('class="hline  lv-goto-flash" style="top:18px" data-row="21"'));
  assert.ok(html.includes('class="hline active" data-i="0" data-row="5" style="position:absolute;top:0px"'));
  assert.ok(html.includes('class="hline res-loading" style="position:absolute;top:20px"'));
  assert.ok(html.includes('class="res-spacer" style="height:40px"'));
  assert.ok(html.includes('class="res-viewport" style="top:100px"'));
  assert.ok(html.includes('style="display:flex"'), '分栏展开时 pane 显示');
  assert.ok(html.includes('title="折叠分栏"') && html.includes('>▾<'));
});

test('展开分栏：先提交显示再量高度——下一帧按真实 clientHeight 重算结果窗口（不会只画十几行）', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const frames = [];
  const prevRaf = globalThis.requestAnimationFrame;
  const prevCaf = globalThis.cancelAnimationFrame;
  globalThis.requestAnimationFrame = (fn) => { frames.push(fn); return frames.length; };
  globalThis.cancelAnimationFrame = () => {};
  const r = rig();
  const oldFetch = globalThis.fetch;
  globalThis.fetch = r.fetch;
  try {
    await ctl.openLogInViewer(r.conn);
    await flush();
    r.conn.searchInput.value = '第';
    await ctl.doLogSearch(r.conn);
    await flush();
    r.conn.logState.searchTotal = 200;               // 命中多到一屏放不下：窗口高度必须真的被量到
    ctl.toggleLogSearchPane(r.conn, false);
    assert.equal(r.conn._lvStore.get().paneShown, false);
    // 收起时容器高度归零；展开必须等 DOM 提交后（下一帧）才有真实高度
    r.results.clientHeight = 0;
    ctl.toggleLogSearchPane(r.conn, true);
    assert.equal(frames.length, 1, '展开时排了一帧去重算');
    assert.equal(r.conn.logState.resRenderEnd, -1, '这一拍还没按 0 高度算窗口');
    r.results.clientHeight = 600;                    // 这一帧时 pane 已经显示出来
    frames.shift()();
    const st = r.conn._lvStore.get();
    // 600px 高：起点 0 → 可见 30 行 + 预读 10 行 = 40（按 0 高度算只有 15）
    assert.equal(r.conn.logState.resRenderEnd, 40, '按 600px 高度算窗口');
    assert.equal(st.resRows.length, 40, '高度真的量到了（0 高度只会画 15 行）');
  } finally {
    globalThis.fetch = oldFetch;
    globalThis.requestAnimationFrame = prevRaf;
    globalThis.cancelAnimationFrame = prevCaf;
  }
});

test('组件 · 未展开分栏：折叠按钮显示 ▴、splitter/pane 隐藏', () => {
  const html = render(createElement(LogViewerApp, { conn: makeConn({ paneShown: false }) }));
  assert.ok(html.includes('class="log-search-splitter" style="display:none"'));
  assert.ok(/log-search-collapse[^>]*>▴</.test(html));
});

// ---- buildLogViewer 装配（转译产物，core 替身 + createRoot 换成记录器） ----

test('buildLogViewer：建 tab 与 wrap、登记 connections、init 状态仓库并挂 React 根；重开同名只切回', () => {
  for (const k of Object.keys(globalThis.__lvConn)) delete globalThis.__lvConn[k];
  globalThis.__lvLog = {};
  globalThis.fetch = () => Promise.resolve({ json: async () => ({ ok: true }) });
  globalThis.__lvTabs = { children: [], querySelector: () => null, insertBefore(el) { this.children.push(el); } };
  globalThis.__lvTerm = { children: [], querySelector: () => null, appendChild(el) { this.children.push(el); } };
  globalThis.__lvRoots = [];
  const mk = (tag) => ({ tag, dataset: {}, style: {}, className: '', innerHTML: '', children: [], removed: 0,
    classList: { contains: () => false }, onclick: null, appendChild(c) { this.children.push(c); }, remove() { this.removed++; } });
  globalThis.document = { body: T(), createElement: mk };
  const rootMod = 'data:text/javascript,' + encodeURIComponent(
    'export function createRoot(el) { const r = { el, renders: [], unmounted: 0, render(n) { this.renders.push(n); },'
    + ' unmount() { this.unmounted++; } }; (globalThis.__lvRoots = globalThis.__lvRoots || []).push(r); return r; }');
  const src = read('editor/log-viewer.js').replace('"react-dom/client"', JSON.stringify(rootMod));
  return loadSource(src, 'editor/log-viewer.js').then((mod) => {
    mod.buildLogViewer('D:\\logs\\a.log');
    const conn = globalThis.__lvConn[Object.keys(globalThis.__lvConn)[0]];
    assert.ok(conn, '建出了连接');
    assert.ok(conn.portId.startsWith('log:a.log:'));
    assert.deepEqual(conn.meta, { kind: 'log', label: 'a.log', path: 'D:\\logs\\a.log' });
    assert.ok(globalThis.__lvConn[conn.portId] === conn, '登记进连接表');
    assert.ok(conn._lvRoot && globalThis.__lvRoots.includes(conn._lvRoot), '挂了 React 根');
    assert.equal(globalThis.__lvRoots[0].renders.length, 1);
    assert.equal(conn._lvRoot.renders[0].type, mod.LogViewerApp);
    assert.ok(globalThis.__lvTerm.children.includes(conn.wrap), 'wrap 挂进 termArea');
    assert.ok(globalThis.__lvLog.switched.includes(conn.portId), '切到新 tab');
    assert.equal(globalThis.__lvLog.recent[0].key, 'file:a.log');
    // 同名重开：只切回，不新建
    mod.buildLogViewer('D:/logs/A.LOG');
    assert.equal(Object.keys(globalThis.__lvConn).length, 1, '没有开第二个 tab');
    assert.equal(globalThis.__lvLog.switched.length, 2, '切回了已开的那个');
  });
});
