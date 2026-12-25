// 批 13（终端 term/* React 迁移）控制器行为：终端工具栏动作写仓库（暂停 / 时间戳）、
// 搜索分栏开合写仓库（search.js）、命中点击写 searchActive、分析面板卡片与条目写仓库、
// 命令面板写命令库 / 最近命令仓库。用 cut 从真实源码切出函数、配假节点真跑。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, readWeb, run } from './helpers/async-rig.mjs';

const { newTermStore } = await web('term/term-shell-state.js');
const { newAnalyzeStore, newCmdStore } = await web('term/term-assist-state.js');
const tc = readWeb('term/terminal-core.js');
const se = readWeb('term/search.js');
const an = readWeb('term/analyze.js');

test('_termAction：pause 写仓库 paused 并切图标文案；ts 写仓库 ts', () => {
  const store = newTermStore();
  const calls = [];
  const conn = { _termStore: store, paused: false, tsEnabled: false, autoScroll: false,
    term: { scrollToBottom: () => calls.push('scroll'), clear: () => calls.push('clear') }, kwDecorations: [] };
  const fn = run(cut(tc, 'function _termAction(conn, portId, act) {', '\n}\n') + '\nreturn _termAction;', {
    termSendBreak: (pid) => calls.push(['brk', pid]), termSendRaw: (pid, b) => calls.push(['raw', pid, b]),
    jumpToBottom: (pid) => calls.push(['jump', pid]), showBanner: (t) => calls.push(['banner', t]), fetch: async () => ({}) ,
  }, 'return _termAction;');
  fn(conn, 'COM3', 'pause');
  assert.equal(conn.paused, true);
  assert.equal(store.get().paused, true);
  assert.equal(conn.autoScroll, false, '暂停时不自动滚底');
  fn(conn, 'COM3', 'pause');
  assert.equal(conn.paused, false);
  assert.equal(store.get().paused, false);
  assert.equal(conn.autoScroll, true, '恢复时回到自动滚底');
  assert.deepEqual(calls.filter((c) => c === 'scroll').length, 1);
  fn(conn, 'COM3', 'ts');
  assert.equal(conn.tsEnabled, true);
  assert.equal(store.get().ts, true);
  fn(conn, 'COM3', 'brk');
  assert.deepEqual(calls.find((c) => Array.isArray(c) && c[0] === 'brk'), ['brk', 'COM3']);
  fn(conn, 'COM3', 'jump');
  assert.deepEqual(calls.find((c) => Array.isArray(c) && c[0] === 'jump'), ['jump', 'COM3']);
  fn(conn, 'COM3', 'ctrlc');
  assert.deepEqual(calls.find((c) => Array.isArray(c) && c[0] === 'raw'), ['raw', 'COM3', [3]]);
});

test('toggleTermSearchPane：写仓库 searchOpen（渲染层订阅到），展开了才聚焦输入框', () => {
  const store = newTermStore();
  const seen = [];
  store.subscribe((s) => seen.push(s.searchOpen));
  let focused = 0, fit = 0;
  const conn = { _termStore: store, _safeFit: () => { fit++; },
    termSearchInput: { focus() { focused++; } } };
  const fn = run(cut(se, 'function toggleTermSearchPane(conn, show) {', '\n}\n') + '\nreturn toggleTermSearchPane;', {
    termShellApi: { flush: (f) => f() }, raf: (f) => f(), tabSignal: () => new AbortController().signal,
  }, 'return toggleTermSearchPane;');
  fn(conn);
  assert.deepEqual(seen, [true]);
  assert.equal(focused, 1, '展开时聚焦查找输入框');
  assert.ok(fit >= 2, '当场 + 下一帧各 fit 一次');
  fn(conn, false);
  assert.deepEqual(seen, [true, false]);
  assert.equal(focused, 1, '关闭时不抢焦点');
});

test('highlightTermHit：有仓库写 searchActive（不碰 DOM）；无仓库回退 classList', () => {
  const store = newTermStore();
  const conn = { _termStore: store };
  const fn = run(cut(se, 'function highlightTermHit(conn, idx) {', '\n}\n') + '\nreturn highlightTermHit;', {}, 'return highlightTermHit;');
  fn(conn, 2);
  assert.equal(store.get().searchActive, 2);
  const toggled = [];
  const conn2 = { termSearchResults: { querySelectorAll: () => [{ classList: { toggle: (c, v) => toggled.push([c, v]) } }, { classList: { toggle: (c, v) => toggled.push([c, v]) } }] } };
  fn(conn2, 1);
  assert.deepEqual(toggled, [['active', false], ['active', true]]);
});

test('分析面板：_renderAnaCards 写仓库 cards；showAnalyzeList 写 listKw / items；无活动连接 cards 置 null', async () => {
  const store = newAnalyzeStore();
  const fn = run(cut(an, 'function _renderAnaCards(c) {', '\n}\n') + '\nreturn _renderAnaCards;', {
    analyzeApi: { flush: (f) => f() }, analyzeStore: store,
  }, 'return _renderAnaCards;');
  fn({ error: 1, warning: 2, info: 3, success: 4 });
  assert.deepEqual(store.get().cards, { error: 1, warning: 2, info: 3, success: 4 });
  const lines = ['boot ok', 'ERROR: fail here', 'WARN: timeout', 'error again'];
  const buf = { length: lines.length, getLine: (r) => ({ translateToString: () => lines[r] }) };
  const conn = { term: { buffer: { active: buf } } };
  const fakeConnections = { p1: conn };
  const titleEl = { textContent: '' };
  const fnShow = run(cut(an, 'function showAnalyzeList(kw) {', '\n}\n') + '\nreturn showAnalyzeList;', {
    activePortId: 'p1', connections: fakeConnections, ANALYZE_RE: { error: /\b(error|fail)\b/i, warning: /\b(warn|timeout)\b/i },
    ANALYZE_LABEL: { error: 'ERROR', warning: 'WARNING' },
    $: () => titleEl, analyzeApi: { flush: (f) => f() }, analyzeStore: store,
  }, 'return showAnalyzeList;');
  fnShow('error');
  assert.equal(titleEl.textContent, '最近 ERROR（2 条）');
  assert.equal(store.get().listKw, 'error');
  assert.deepEqual(store.get().items.map((x) => x.text), ['error again', 'ERROR: fail here'], '最近的在前、倒序');
  assert.equal(store.get().items[0].row, 3);
  // 无活动连接：renderAnalyze 把 cards 置 null（显示「无活动连接」）
  const store2 = newAnalyzeStore();
  store2.set({ cards: { error: 9, warning: 0, info: 0, success: 0 } });
  const fnRender = run(cut(an, 'function renderAnalyze() {', '\n}\n') + '\nreturn renderAnalyze;', {
    activePortId: null, analyzeApi: { flush: (f) => f() }, analyzeStore: store2,
  }, 'return renderAnalyze;');
  fnRender();
  assert.equal(store2.get().cards, null);
});

test('命令面板：renderCmdPane 先写 lib 仓库，无活动连接时 recent 置 false', async () => {
  const store = newCmdStore();
  const calls = [];
  const fn = run(cut(readWeb('term/cmd-lib.js'), 'async function renderCmdPane() {', '\n}\n') + '\nreturn renderCmdPane;', {
    activePortId: null, loadCmdLib: async () => [{ name: '重启', cmd: 'reboot' }],
    cmdLibApi: { flush: (f) => f() }, cmdStore: store, fetch: async () => ({ json: async () => ({}) }),
  }, 'return renderCmdPane;');
  await fn();
  assert.deepEqual(store.get().lib, [{ name: '重启', cmd: 'reboot' }]);
  assert.equal(store.get().recent, false, '无活动连接：显示「无活动连接」');
  assert.deepEqual(calls, []);
});

test('_termCtl：命中行点击写 idx 并回调 jump/highlight；折叠按钮回调 toggleSearch', () => {
  const conn = { termSearchState: { q: '', ex: '', results: [{ row: 1 }], idx: 0 } };
  const calls = [];
  const ctl = run(cut(tc, 'function _termCtl(conn, portId) {', '\n}\n') + '\nreturn _termCtl;', {
    _termAction: (c, p, a) => calls.push(['action', p, a]),
    _termSearchHooks: {
      toggle: (c) => calls.push(['toggle', c === conn]),
      jump: (c, i) => calls.push(['jump', i]),
      highlight: (c, i) => calls.push(['highlight', i]),
    },
  }, 'return _termCtl;')(conn, 'COM3');
  ctl.hitClick(3);
  assert.equal(conn.termSearchState.idx, 3);
  assert.deepEqual(calls, [['jump', 3], ['highlight', 3]]);
  ctl.toggleSearch();
  ctl.action('brk');
  assert.deepEqual(calls.slice(2), [['toggle', true], ['action', 'COM3', 'brk']]);
});

test('doTermSearch 仓库分支：写 searchHits / searchActive / searchCount / searchDone，并按首命中定位', async () => {
  const store = newTermStore();
  const lines = ['boot ok', 'ERROR: fail here', 'all good', 'another error line'];
  const buf = { length: lines.length, getLine: (r) => ({ translateToString: () => lines[r] }) };
  const conn = {
    _termStore: store, termSearchState: { q: '', ex: '', results: [], idx: 0 },
    termSearchInput: { value: 'error', focus() {}, select() {} },
    termSearchExclude: { value: '' },
    term: { buffer: { active: buf }, scrollToLine() {}, select() {}, cols: 80 },
    portId: 'p1', autoScroll: true,
  };
  const calls = [];
  const fn = run(cut(se, 'async function doTermSearch(conn) {', '\n}\n') + '\nreturn doTermSearch;', {
    termShellApi: { flush: (f) => f() }, esc: (x) => x,
    jumpToTermHit: (c, i) => calls.push(['jump', i]), highlightTermHit: (c, i) => calls.push(['highlight', i]),
  }, 'return doTermSearch;');
  await fn(conn);
  assert.equal(store.get().searchCount, '命中 2 处');
  assert.equal(store.get().searchDone, true);
  assert.deepEqual(store.get().searchHits.map((h) => h.row), [1, 3]);
  assert.equal(store.get().searchActive, 0);
  assert.deepEqual(calls, [['jump', 0], ['highlight', 0]]);
});

test('命令库拖拽重排：drop(from,to,before) 改缓存数组并保存；丢到自身不动', async () => {
  const store = newCmdStore();
  const lib = () => [{ name: 'a', cmd: '1' }, { name: 'b', cmd: '2' }, { name: 'c', cmd: '3' }];
  const saved = {};
  const src = cut(readWeb('term/cmd-lib.js'), 'cmdLibApi.drop = async (dragFrom, toIdx, before) => {', '\n};\n') + '\nreturn cmdLibApi.drop;';
  const deps = {
    cmdLibApi: { flush: (f) => f() }, cmdStore: store,
    loadCmdLib: async () => lib(), saveCmdLib: async (l) => { saved.last = l.map((x) => x.name); return true; },
    renderCmdPane: async () => {},
  };
  const drop = run(src, deps, 'return cmdLibApi.drop;');
  await drop(0, 2, true);          // a 放到 c 前：b, a, c
  assert.deepEqual(saved.last, ['b', 'a', 'c']);
  await drop(2, 0, false);         // c 放到 a 后（目标下标 0，后半 → 插入位 1）：a, c, b
  assert.deepEqual(saved.last, ['a', 'c', 'b']);
  const before = saved.last;
  await drop(1, 1, true);          // 丢到自身：不动
  assert.deepEqual(saved.last, before);
});

test('_termAction：clear 清屏并通知后端；newlog 拉新日志并提示；ctrld 发 [4]', async () => {
  const store = newTermStore();
  const calls = [];
  const fetches = [];
  const conn = { _termStore: store, paused: false, kwDecorLastRow: 5,
    kwDecorations: [{ dispose() { calls.push('dispose'); } }],
    term: { clear: () => calls.push('termClear') } };
  const fn = run(cut(tc, 'function _termAction(conn, portId, act) {', '\n}\n') + '\nreturn _termAction;', {
    termSendBreak: (pid) => calls.push(['brk', pid]),
    termSendRaw: (pid, b) => calls.push(['raw', pid, b]),
    jumpToBottom: (pid) => calls.push(['jump', pid]),
    showBanner: (t) => calls.push(['banner', t]),
    fetch: (url, opts) => {
      fetches.push([url, JSON.parse(opts.body)]);
      return Promise.resolve({ json: async () => ({ log_path: 'D:/logs/new.log' }) });
    },
  }, 'return _termAction;');
  fn(conn, 'COM3', 'clear');
  assert.ok(calls.includes('termClear'), '清屏走 term.clear');
  assert.ok(calls.includes('dispose'), '关键字高亮装饰被清');
  assert.equal(conn.kwDecorLastRow, 0);
  assert.deepEqual(conn.kwDecorations, []);
  assert.deepEqual(fetches[0], ['/api/clear_buffer', { port_id: 'COM3' }]);
  fn(conn, 'COM3', 'ctrld');
  assert.deepEqual(calls.find((c) => Array.isArray(c) && c[0] === 'raw'), ['raw', 'COM3', [4]]);
  fn(conn, 'COM3', 'newlog');
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(fetches[1], ['/api/new_log', { port_id: 'COM3' }]);
  assert.ok(calls.some((c) => Array.isArray(c) && c[0] === 'banner' && /已开新日志/.test(c[1])), '开新日志成功有提示');
});

test('命令库拖拽委托：dragstart 记 dragFrom、dragover 跳过自身并设 dropEffect、dragleave 判 contains、drop 调 drop', () => {
  const src = cut(readWeb('term/cmd-lib.js'), '(function _cmdBindLibDrag() {', '\n})();\n');
  const store = newCmdStore();
  const calls = [];
  const listeners = {};
  const rects = [{ top: 0, bottom: 20, height: 20 }, { top: 20, bottom: 40, height: 20 }, { top: 40, bottom: 60, height: 20 }];
  const items = rects.map((r, i) => ({ dataset: { i: String(i) }, closest: () => items[i], getBoundingClientRect: () => r }));
  const libEl = {
    _cmdDragBound: false, isConnected: true,
    addEventListener(t, fn) { (listeners[t] = listeners[t] || []).push(fn); },
    contains: (n) => n === libEl || items.includes(n),
    querySelectorAll: () => items,
  };
  const fire = (t, ev) => { for (const fn of listeners[t] || []) fn(Object.assign({ preventDefault() {} }, ev)); };
  const api = run('let _cmdDragFrom = -1;\n' + src
    + '\ncmdLibApi.dragStart = (i) => { _cmdDragFrom = i; cmdStore.set({ dragFrom: i }); calls.push(["start", i]); };'
    + '\ncmdLibApi.dragEnd = () => { _cmdDragFrom = -1; cmdStore.set({ dragFrom: -1, dropIdx: -1, dropAfter: false }); calls.push(["end"]); };'
    + '\ncmdLibApi.drop = (f, t, b) => calls.push(["drop", f, t, b]);'
    + '\nreturn { get from() { return _cmdDragFrom; } };', {
    $: () => libEl, cmdLibApi: { flush: (f) => f() }, cmdStore: store, calls,
  }, '');
  assert.equal(libEl._cmdDragBound, true, '绑过一次后打上标记（防重入）');
  // dragstart：取 .cmd-item 下标并开始拖
  fire('dragstart', { target: items[0], dataTransfer: { setData() {}, effectAllowed: '' } });
  assert.equal(api.from, 0);
  assert.deepEqual(calls, [['start', 0]]);
  // dragover：悬停在自身（下标 0）不算落点 → dropIdx=-1；悬停在另一条的下半 → dropIdx=1, after=true
  const dt1 = {};
  fire('dragover', { clientY: 10, dataTransfer: dt1 });
  assert.equal(dt1.dropEffect, 'move');
  assert.deepEqual(store.get(), { lib: null, recent: false, dragFrom: 0, dropIdx: -1, dropAfter: false });
  const dt2 = {};
  fire('dragover', { clientY: 35, dataTransfer: dt2 });
  assert.deepEqual(store.get(), { lib: null, recent: false, dragFrom: 0, dropIdx: 1, dropAfter: true });
  // dragleave：relatedTarget 在容器内不清；在容器外清
  fire('dragleave', { relatedTarget: items[1] });
  assert.equal(store.get().dropIdx, 1, '还在容器里：落点保留');
  fire('dragleave', { relatedTarget: { other: 1 } });
  assert.equal(store.get().dropIdx, -1, '离开容器：落点清掉');
  // drop：从 0 丢到下标 2 的上半 → before=true；仓库拖拽态由处理函数自己复位（dropIdx / dropAfter）
  fire('drop', { clientY: 45 });
  assert.ok(calls.some((c) => c[0] === 'drop' && c[1] === 0 && c[2] === 2 && c[3] === true), 'drop 调 cmdLibApi.drop(0, 2, true)');
  assert.equal(store.get().dragFrom, -1);
  assert.equal(store.get().dropIdx, -1);
});

test('命令面板：_cmdLoadRecent 正常写 recent / 切走按当前连接重拉 / 切到空连接置 false / 失败收敛 false', async () => {
  const fnSrc = cut(readWeb('term/cmd-lib.js'), 'function _cmdLoadRecent(port) {', '\n}\n');
  const flushT = () => new Promise((s) => setTimeout(s, 0));
  // activePortId 不传 deps：函数体里的自由标识符解析到 globalThis（测试里动态改它模拟切连接）
  const runOne = ({ active, after }) => {
    const st = newCmdStore();
    const reqs = [];
    const store = { get: () => st.get(), set: (o) => st.set(o) };
    const fetch = (url) => new Promise((resolve, reject) => {
      reqs.push(url);
      if (globalThis.__cmdFailNext) { globalThis.__cmdFailNext = false; reject(new Error('net')); return; }
      const p = decodeURIComponent(url.split('port_id=')[1] || '');
      resolve({ json: async () => ({ history: p === 'A' ? ['a1', 'a2'] : ['b1'] }) });
    });
    globalThis.activePortId = active;
    new Function('cmdLibApi', 'cmdStore', 'fetch', fnSrc + '\n_cmdLoadRecent("A");')(
      { flush: (f) => f() }, store, fetch);
    if (after !== undefined) globalThis.activePortId = after;
    return { st, reqs };
  };
  // 场景 1：正常写 recent（倒序）
  {
    const { st, reqs } = runOne({ active: 'A' });
    await flushT();
    assert.deepEqual(st.get().recent, ['a2', 'a1']);
    assert.equal(reqs.length, 1);
  }
  // 场景 2：回来时活动连接已切走 → 按当前连接重拉一次
  {
    const { st, reqs } = runOne({ active: 'A', after: 'B' });
    await flushT();
    assert.equal(reqs.length, 2, '切走后重拉');
    assert.match(reqs[1], /port_id=B/);
    assert.notDeepEqual(st.get().recent, ['a2', 'a1'], '旧结果不写');
    await flushT();
    assert.deepEqual(st.get().recent, ['b1']);
  }
  // 场景 3：切到空连接 → recent false（不重拉）
  {
    const { st, reqs } = runOne({ active: 'A', after: null });
    await flushT();
    assert.equal(st.get().recent, false);
    assert.equal(reqs.length, 1, '不重拉');
  }
  // 场景 4：网络失败 → 收敛 recent:false（不留在 null 加载态）
  {
    globalThis.__cmdFailNext = true;
    const { st } = runOne({ active: 'A' });
    await flushT();
    assert.equal(st.get().recent, false);
  }
});

test('命令面板：_cmdLoadRecent 切走后旧请求失败 → 按当前连接重拉（与成功分支同构，不留 null）', async () => {
  const fnSrc = cut(readWeb('term/cmd-lib.js'), 'function _cmdLoadRecent(port) {', '\n}\n');
  const flushT = () => new Promise((s) => setTimeout(s, 0));
  const st = newCmdStore();
  const reqs = [];
  const store = { get: () => st.get(), set: (o) => st.set(o) };
  const fetch = (url) => new Promise((resolve, reject) => {
    reqs.push(url);
    const p = decodeURIComponent(url.split('port_id=')[1] || '');
    if (p === 'A') { reject(new Error('net')); return; }
    resolve({ json: async () => ({ history: ['b1'] }) });
  });
  globalThis.activePortId = 'A';
  new Function('cmdLibApi', 'cmdStore', 'fetch', fnSrc + '\n_cmdLoadRecent("A");')({ flush: (f) => f() }, store, fetch);
  globalThis.activePortId = 'B';
  await flushT();
  assert.equal(reqs.length, 2, '旧请求失败后按当前连接重拉');
  assert.match(reqs[1], /port_id=B/);
  await flushT();
  assert.deepEqual(st.get().recent, ['b1']);
});
