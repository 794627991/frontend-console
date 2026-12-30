// 代次凭据（core/guard.js）的接入：原来各处自己维护「最新一次的号」的地方，换成 claim() / live()。
//
// 从真实源码里切出那一段（模块级的声明 + 那个函数），配上可控的假请求与假的界面元素真跑。
// 钉的是「乱序回来」：两趟异步、后发先到，界面是后发那趟的结果；先发那趟迟到不覆盖；
// 失败分支同理；最新那趟失败照常提示。断言只用可观察的行为，不读内部变量。
// 日志全文搜索那一组另钉「只作废、不取号」（revoke()）：清空输入复位之后在途的那趟回来不动界面；
// 过期的那趟不许顺手摘掉「搜索中」，否则零命中的词反复回车会并发重发全量扫描。
// 每处带变异对照（把过期判定拆掉，断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web', rel), 'utf8');

// ---- 日志库列表（editor/logs-modal.js）----

function memStore(init) {
  // core/store.js 的最小替身：列表状态落在这里，测试只看最后一份快照
  let state = init || {};
  return {
    get: () => state,
    set(patch) {
      const d = typeof patch === 'function' ? patch(state) : patch;
      let next = null;
      for (const k of Object.keys(d)) {
        if (Object.is(d[k], state[k])) continue;
        if (!next) next = Object.assign({}, state);
        next[k] = d[k];
      }
      if (next) state = next;
      return state;
    },
    subscribe: () => () => {},
  };
}

function logsRig(src) {
  const decl = cut(src, 'const _logsReq = guard();', '\n') + '\n' +
               cut(src, "let logsDirPath = '';", '\n') + '\n' +
               cut(src, 'const _logsStore = createStore(', '\n');
  const fn = cut(src, 'async function loadLogsList() {', '\n}\n');
  const fx = fakeFetch();
  const els = {};
  const api = run(decl + fn, {
    $: (id) => els[id] || (els[id] = el('div')),
    esc: (s) => String(s), showBanner() {}, openLogFile() {}, openReplay() {}, buildLogViewer() {},
    ICO16: { log: 'L', folder: 'F' }, document: { createElement: () => el('div') },
    fetch: fx.fetch, guard, createStore: memStore,
  }, 'return { loadLogsList, dir: () => logsDirPath, state: () => _logsStore.get() };');
  return { api, fx };
}

const LOGS = 'js/editor/logs-modal.jsx';

test('日志库列表：连着切两次排序，先发后到的旧结果不覆盖新结果', async () => {
  const r = logsRig(read(LOGS));
  const slow = r.api.loadLogsList();
  const fast = r.api.loadLogsList();
  assert.equal(r.fx.queue.length, 2);
  await r.fx.reply(1, { ok: true, dir: '/新', logs: [] });
  await fast;
  assert.equal(r.api.dir(), '/新');
  await r.fx.reply(0, { ok: true, dir: '/旧', logs: [{ name: 'a.log', mtime: 0, size: 1 }] });
  await slow;
  assert.equal(r.api.dir(), '/新', '旧的那趟迟到：目录没被改回去');
  assert.deepEqual(r.api.state().logs, [], '旧的那趟迟到：状态没被它改掉');

});

test('日志库列表：旧请求失败晚到，不把新结果盖成「加载失败」', async () => {
  const r = logsRig(read(LOGS));
  const slow = r.api.loadLogsList();
  const fast = r.api.loadLogsList();
  await r.fx.reply(1, { ok: true, dir: '/新', logs: [] });
  await fast;
  await r.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.equal(r.api.dir(), '/新');
  assert.notEqual(r.api.state().status, 'fail', '旧的那趟失败晚到：不提示');
});

test('日志库列表：最新那趟失败，照常提示「加载失败」', async () => {
  const r = logsRig(read(LOGS));
  const p = r.api.loadLogsList();
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(r.api.state().status, 'fail');
});

// ---- 笔记全库搜索（editor/notes-nav.js）----

function notesRig(src) {
  const decl = cut(src, 'const _nnReq = guard();', '\n');
  const fn = cut(src, 'async function nnDoSearch() {', '\n}\n');
  const fx = fakeFetch();
  const ov = el('div');
  const q = el('input');
  const res = el('div');
  ov.querySelector = (sel) => ({
    '#nnSearchQ': q, '#nnSearchRes': res,
    '#nnSearchCase': { checked: false }, '#nnSearchRe': { checked: false },
  })[sel];
  const api = run(decl + fn, {
    document: { getElementById: (id) => (id === 'nnSearchOv' ? ov : null) },
    fetch: fx.fetch, esc: (s) => String(s), ICO16: { file: 'F' }, nnOpenAndJump() {}, guard,
  }, 'return nnDoSearch;');
  return { search: api, fx, q, res };
}

const NOTES = 'js/editor/notes-nav.js';

test('笔记搜索：连着搜两次，先发后到的旧结果不覆盖新结果', async () => {
  const r = notesRig(read(NOTES));
  r.q.value = '甲';
  const slow = r.search();
  r.q.value = '乙';
  const fast = r.search();
  assert.deepEqual(r.fx.queue.map((x) => x.url), ['/api/notes/search', '/api/notes/search']);
  await r.fx.reply(1, { ok: false, err: '第二批的结果' });
  await fast;
  assert.ok(r.res.innerHTML.includes('第二批的结果'));
  await r.fx.reply(0, { ok: false, err: '第一批的结果' });
  await slow;
  assert.ok(!r.res.innerHTML.includes('第一批的结果'), '旧的那趟迟到：界面不是它');
  assert.ok(r.res.innerHTML.includes('第二批的结果'));
});

test('笔记搜索：旧请求失败晚到，不把新结果盖成「搜索失败」', async () => {
  const r = notesRig(read(NOTES));
  r.q.value = '甲';
  const slow = r.search();
  r.q.value = '乙';
  const fast = r.search();
  await r.fx.reply(1, { ok: true, files: [], total_hits: 0 });
  await fast;
  assert.equal(r.res.innerHTML.includes('没有命中'), true);
  await r.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.equal(r.res.innerHTML.includes('搜索失败'), false, '旧的那趟失败晚到：不提示');
});

test('笔记搜索：最新那趟失败，照常提示「搜索失败」', async () => {
  const r = notesRig(read(NOTES));
  r.q.value = '甲';
  const p = r.search();
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.ok(r.res.innerHTML.includes('搜索失败'));
});

// ---- 会话列表（harness/sessions.js）----

function sessionsRig(src) {
  const now = src.includes('  let _sessReqHome = guard();');   // 凭据建在标签页的销毁信号上之后换了这个名字
  // 只取凭据那一行、绑信号的函数、没就绪时隔一秒再要的那一段、刷新函数四段（中间隔着排队条画完之后量高的那几个，不归这里）
  const seg = cut(src, now ? '  let _sessReqHome = guard();' : '  const _sessReq = guard();', '\n') + '\n' +
              cut(src, '  function _hgSessBind(signal) {', '\n') + '\n' +
              cut(src, '  const _SESS_RETRY_MS = 1000;', '\n  }\n') + '\n' +
              cut(src, '  async function refreshSessions(live) {', '\n  }\n');
  const fx = fakeFetch();
  const HG = { sid: '', connBySid: {} };
  let painted = 0;
  const refresh = run(seg, {
    _HG: HG, fetch: fx.fetch, _hgSessConn: () => ({}),
    // 列表怎么画在 composer/side.jsx（订阅界面状态仓库里的 sessions）；这里数的是落地之后跟着做的事：记一拍——
    // 列表里带了在飞的后台命令，胶囊与任务管理面板的「后台任务」分栏靠这一拍跟上
    harnessTitle() {}, renderSideStatus: () => { painted++; }, guard,
    timeout: () => 0,              // 没就绪时的重试不归这里（排重试的用例在 hg-poll-landing）
    document: { hidden: false },
  }, 'return refreshSessions;');
  return { refresh, fx, HG, painted: () => painted };
}

const SESSIONS = 'js/harness/sessions.js';

test('会话列表：轮询与事件并发时，先发后到的旧列表不覆盖新列表', async () => {
  const r = sessionsRig(read(SESSIONS));
  const slow = r.refresh();
  const fast = r.refresh();
  await r.fx.reply(1, { ok: true, sessions: [{ sid: '新' }] });
  await fast;
  assert.equal(r.HG.sessions[0].sid, '新');
  assert.equal(r.painted(), 1, '落地之后只记了一拍');
  const landed = r.HG.sessions;
  await r.fx.reply(0, { ok: true, sessions: [{ sid: '旧' }] });
  await slow;
  assert.equal(r.HG.sessions[0].sid, '新', '旧的那趟迟到：列表没被改回去');
  assert.equal(r.painted(), 1, '旧的那趟迟到：没有再记一拍');
  assert.equal(r.HG.sessions, landed, '旧的那趟迟到：仓库里的那份没被换');
});

test('会话列表：请求失败什么都不动', async () => {
  const r = sessionsRig(read(SESSIONS));
  const p = r.refresh();
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(r.HG.sessions, undefined);
  assert.equal(r.painted(), 0);
});

// ---- 日志全文搜索（editor/log-viewer-ctl.js）：首扫 G 级文件要数秒，换词重搜不能取消请求 ----

function logSearchRig(src) {
  const fns = [
    cut(src, 'function lvSnapshot(ls) {', '\n}\n'),
    cut(src, 'function lvSync(conn) {', '\n}\n'),
    cut(src, 'function setSearchCount(conn, text) {', '\n}\n'),
    cut(src, 'function setSearchCountHtml(conn, html) {', '\n}\n'),
    cut(src, 'async function doLogSearch(conn) {', '\n}\n'),
    cut(src, 'function resetLogSearch(conn) {', '\n}\n'),
  ].join('\n');
  const fx = fakeFetch();
  const ls = { name: 'a.log', searchQ: '', searchExcludeQ: '', searchIdx: 0, curRow: -1,
    resultData: {}, resWinStart: 0, resWinEnd: 0, searchTotal: 0, resRenderStart: -1, resRenderEnd: -1,
    searchCountText: '', searchCountHtml: '', resRows: [], resSpacerH: 0, resTop: 0, paneShown: false };
  ls.searchReq = guard(new AbortController().signal);
  const conns = {};
  const conn = { portId: 'p', logState: ls, searchInput: el('input'), searchExclude: el('input'),
    searchResults: el('div') };
  conn._lvStore = { set(v) { conn._lv = v; } };
  conns.p = conn;
  const jumped = [];
  const api = run(fns, {
    connections: conns, fetch: fx.fetch, esc: (s) => String(s),
    toggleLogSearchPane() {}, resEnsureRange() {}, renderLogResults() {}, renderLogSlice() {},
    jumpToLogRow: (c, row) => { jumped.push(row); }, highlightLogSearchResult() {},
  }, 'return { enter: c => doLogSearch(c), reset: c => resetLogSearch(c) };');
  return {
    fx, ls, jumped, count: () => ls.searchCountText,
    spinning: () => /spin/.test((conn._lv && conn._lv.searchCountHtml) || ''),
    typing: (word) => { conn.searchInput.value = word; },
    exclude: (s) => { conn.searchExclude.value = s; },
    enter: () => api.enter(conn),
    reset: () => api.reset(conn),
  };
}

const LOGVIEWER = 'js/editor/log-viewer-ctl.js';
const hits = (total, firstRow) => ({ ok: true, total, lines: [{ row: firstRow }] });

test('日志搜索：连着搜两个词，先发后到的旧结果不覆盖新结果', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const slow = r.enter();
  r.typing('乙'); const fast = r.enter();
  assert.equal(r.fx.queue.length, 2);
  await r.fx.reply(1, hits(2, 20));
  await fast;
  assert.equal(r.count(), '命中 2 处');
  assert.deepEqual(r.jumped, [20]);
  await r.fx.reply(0, hits(1, 10));
  await slow;
  assert.equal(r.count(), '命中 2 处', '旧词那趟迟到：计数没被改');
  assert.deepEqual(r.jumped, [20], '旧词那趟迟到：没有跳到它的命中行');
});

test('日志搜索：旧的那趟失败晚到，不把新结果盖成「失败」', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const slow = r.enter();
  r.typing('乙'); const fast = r.enter();
  await r.fx.reply(1, hits(2, 20));
  await fast;
  await r.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.equal(r.count(), '命中 2 处', '旧的那趟失败晚到：计数没被盖成「失败」');
});

test('日志搜索：新搜索还在途，旧的那趟失败先回来——计数仍是「搜索中…」，不变成「失败」', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const slow = r.enter();
  r.typing('乙'); const fast = r.enter();
  await r.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.equal(r.count(), '', '旧的那趟失败晚到：新搜索还在途，计数没被写');
  await r.fx.reply(1, hits(3, 30));
  await fast;
  assert.equal(r.count(), '命中 3 处');
});

test('日志搜索：零命中的词反复回车——旧词那趟迟到之后，重复回车仍然不重发全量扫描', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const stale = r.enter();        // 旧词那趟（慢）
  r.typing('乙'); const first = r.enter();
  await r.fx.reply(1, hits(0, 0));                // 「乙」零命中
  await first;
  const inflight = r.enter();                     // 「乙」再搜一次（在途）
  r.enter();                                      // 同词重复回车：忽略
  assert.equal(r.fx.queue.length, 3, '重复回车没有重发');
  await r.fx.reply(0, hits(5, 50));               // 旧词「甲」那趟这才回来
  await stale;
  assert.equal(r.count(), '命中 0 处', '旧词那趟迟到：计数没被改');
  r.enter();                                      // 新的那趟还在途：同词回车仍然要挡住
  assert.equal(r.fx.queue.length, 3, '旧的那趟迟到把「搜索中」摘掉了——重复回车又发了一趟');
  await r.fx.reply(2, hits(0, 0));
  await inflight;
});

test('日志搜索：输入改来改去，被换掉的那趟回来时输入恰好又等于它的词——照样丢弃', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const slow = r.enter();
  r.typing('乙'); const fast = r.enter();
  r.typing('甲');                                  // 改回去了，但没回车：输入和被换掉的那趟一样了
  await r.fx.reply(0, hits(9, 90));
  await slow;
  assert.equal(r.count(), '', '被换掉的那趟迟到：结果没落地');
  assert.deepEqual(r.jumped, []);
  await r.fx.reply(1, hits(2, 20));
  await fast;
  assert.equal(r.count(), '', '在途那趟的词和输入对不上：结果也不落地（输入没回车就不算数）');
  r.typing('丙'); const next = r.enter();
  await r.fx.reply(2, hits(1, 3));
  await next;
  assert.equal(r.count(), '命中 1 处', '之后回车的照常');
});

test('日志搜索：清空输入复位之后，在途的那趟回来不动界面', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const p = r.enter();
  r.reset();
  r.typing('');
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(r.count(), '', '复位之后：不写「失败」');
  assert.equal(r.ls.searchQ, '');
  r.typing('乙'); const next = r.enter();
  await r.fx.reply(1, hits(1, 7));
  await next;
  assert.equal(r.count(), '命中 1 处', '复位之后再搜照常');
});

test('日志搜索：输入改了词但没回车——这一趟回来被丢弃、「搜索中」的转圈摘掉，新词回车照常发', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const p = r.enter();
  assert.equal(r.spinning(), true, '搜的时候转着圈');
  r.typing('乙');
  await r.fx.reply(0, hits(4, 40));
  await p;
  assert.equal(r.count(), '', '结果对不上输入：丢弃');
  assert.equal(r.spinning(), false, '没有别的在途：转圈摘掉，不留一个永远转着的「搜索中」');
  r.enter();
  assert.equal(r.fx.queue.length, 2, '「搜索中」已摘：新词回车照常发');
});

test('日志搜索：在途时改了排除框没回车——这一趟回来同样丢弃（结果对不上排除串）', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const p = r.enter();
  r.exclude('debug');                               // 排除框在途时被改了，没回车
  await r.fx.reply(0, hits(4, 40));
  await p;
  assert.equal(r.count(), '', '按旧排除串搜出来的结果：不落地');
  assert.equal(r.spinning(), false);
  assert.equal(r.ls.searchTotal, 0, '状态里也没落下结果');
  assert.deepEqual(r.jumped, []);
});

test('日志搜索：最新那趟失败，照常提示「失败」', async () => {
  const r = logSearchRig(read(LOGVIEWER));
  r.typing('甲'); const p = r.enter();
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(r.count(), '失败：Error: 网络断了');
});

// ---- 日志可视区切片渲染（editor/log-viewer-ctl.js）：滚动中一拍接一拍，回载有快有慢 ----

function sliceRig(src) {
  const fn = cut(src, 'function lvSync(conn) {', '\n}\n') + '\n' +
             cut(src, 'async function renderLogSlice(conn) {', '\n}\n');
  const fx = fakeFetch();                          // 每一拍的回载，由测试决定谁先回来
  const vp = el('div');
  const ac = new AbortController();
  const ls = { name: 'a.log', total: 5000, rows: new Map(), renderedStart: -1, renderedEnd: -1,
    curRow: -1, searchQ: '', viewRows: [], vpTop: 0 };
  ls.renderReq = guard(ac.signal);
  for (let r = 0; r < 5000; r++) ls.rows.set(r, { text: '第' + r + '行', tag: 'info', ts: 0 });
  const conn = { logState: ls, vlist: { scrollTop: 0, clientHeight: 180 } };
  conn._lvStore = { set() {} };
  const render = run(fn, {
    HIST_ROW_H: 18, HIST_BUF: 10, HIST_CACHE_MAX: 5000,
    logScrollToRow: (c, st) => Math.floor(st / 18),
    ensureLogRange: (c, s) => new Promise((resolve) => { fx.queue.push({ url: String(s), resolve }); }),
    hlSearchText: (t) => t, fmtTs: String, esc: String, refreshLogStatus() {}, startFlash() {},
  }, 'return renderLogSlice;');
  const rowsHtml = () => (ls.viewRows || []).map((x) => 'data-row="' + x.r + '"').join(' ');
  return {
    fx, vp, ls, ac, rowsHtml,
    scrollTo: (row) => { conn.vlist.scrollTop = row * 18; },
    render: () => render(conn),
  };
}

test('日志可视区：滚动中连续两拍回载，后发先到——界面是后一拍的区间，前一拍迟到不覆盖', async () => {
  const r = sliceRig(read(LOGVIEWER));
  r.scrollTo(0); const slow = r.render();
  r.scrollTo(1000); const fast = r.render();
  assert.equal(r.fx.queue.length, 2);
  r.fx.queue[1].resolve(); await fast;
  assert.match(r.rowsHtml(), /data-row="1000"/);
  assert.equal(r.ls.vpTop, 1000 * 18);
  r.fx.queue[0].resolve(); await slow;
  assert.doesNotMatch(r.rowsHtml(), /data-row="0"/, '前一拍迟到：区间没被换回去');
  assert.match(r.rowsHtml(), /data-row="1000"/);
  assert.equal(r.ls.vpTop, 1000 * 18, '前一拍迟到：视口没被挪回去');
});

test('日志可视区：标签页关了之后回载才回来，不渲染', async () => {
  const r = sliceRig(read(LOGVIEWER));
  r.scrollTo(0); const p = r.render();
  r.ac.abort();                                    // 宿主销毁
  r.fx.queue[0].resolve(); await p;
  assert.equal(r.rowsHtml(), '', '宿主销毁之后回来：没渲染');
});

test('日志可视区：一拍回来后再滚照常渲染；区间没变不回载', async () => {
  const r = sliceRig(read(LOGVIEWER));
  r.scrollTo(0); const first = r.render();
  r.fx.queue[0].resolve(); await first;
  assert.match(r.rowsHtml(), /data-row="0"/);
  await r.render();                               // 没滚动：区间没变
  assert.equal(r.fx.queue.length, 1, '区间没变：不回载');
  r.scrollTo(2000); const second = r.render();
  assert.equal(r.fx.queue.length, 2);
  r.fx.queue[1].resolve(); await second;
  assert.match(r.rowsHtml(), /data-row="2000"/);
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须看得见坏结果 ----

const LOGS_STALE = '    if (!_logsReq.live(my)) return;';
const LOGS_FAIL = "if (_logsReq.live(my)) _logsStore.set({ status: 'fail', logs: [] });";
const NOTES_STALE = '  if (!_nnReq.live(my)) return;';
const NOTES_FAIL = "if (_nnReq.live(my)) res.innerHTML = '<div class=\"nn-search-empty\">搜索失败: '";
const SESS_STALE = '      if (!_sessReq.live(my)) return;';
const SESS_STALE_NOW = '      if (!req.live(my) || (live && !live())) return;';

test('对照（变异）：日志库列表不认过期——旧结果盖掉新结果；旧请求失败晚到把界面盖成「加载失败」', async () => {
  const src = read(LOGS);
  const a = logsRig(mutant(src, LOGS_STALE, ''));
  const slow = a.api.loadLogsList();
  const fast = a.api.loadLogsList();
  await a.fx.reply(1, { ok: true, dir: '/新', logs: [] });
  await fast;
  await a.fx.reply(0, { ok: true, dir: '/旧', logs: [{ name: 'a.log', mtime: 0, size: 1 }] });
  await slow;
  assert.equal(a.api.dir(), '/旧', '变异体：旧的那趟迟到把目录改了回去');
  assert.equal(a.api.state().logs.length, 1, '变异体：旧的那趟迟到把状态改成了它');

  const b = logsRig(mutant(src, LOGS_FAIL, "_logsStore.set({ status: 'fail', logs: [] });"));
  const slow2 = b.api.loadLogsList();
  const fast2 = b.api.loadLogsList();
  await b.fx.reply(1, { ok: true, dir: '/新', logs: [] });
  await fast2;
  await b.fx.fail(0, new Error('网络断了'));
  await slow2;
  assert.equal(b.api.state().status, 'fail', '变异体：旧的那趟失败晚到盖掉了新结果');
});

test('对照（变异）：笔记搜索不认过期——旧结果盖掉新结果；旧请求失败晚到盖成「搜索失败」', async () => {
  const src = read(NOTES);
  const a = notesRig(mutant(src, NOTES_STALE, ''));
  a.q.value = '甲';
  const slow = a.search();
  a.q.value = '乙';
  const fast = a.search();
  await a.fx.reply(1, { ok: false, err: '第二批的结果' });
  await fast;
  await a.fx.reply(0, { ok: false, err: '第一批的结果' });
  await slow;
  assert.ok(a.res.innerHTML.includes('第一批的结果'), '变异体：旧的那趟迟到盖掉了新结果');

  const b = notesRig(mutant(src, NOTES_FAIL, "res.innerHTML = '<div class=\"nn-search-empty\">搜索失败: '"));
  b.q.value = '甲';
  const slow2 = b.search();
  b.q.value = '乙';
  const fast2 = b.search();
  await b.fx.reply(1, { ok: true, files: [], total_hits: 0 });
  await fast2;
  await b.fx.fail(0, new Error('网络断了'));
  await slow2;
  assert.ok(b.res.innerHTML.includes('搜索失败'), '变异体：旧的那趟失败晚到盖掉了新结果');
});

test('对照（变异）：会话列表不认过期——旧列表盖掉新列表，还多重画一次', async () => {
  const src = read(SESSIONS);
  const r = sessionsRig(mutant(src, src.includes(SESS_STALE_NOW) ? SESS_STALE_NOW : SESS_STALE, ''));
  const slow = r.refresh();
  const fast = r.refresh();
  await r.fx.reply(1, { ok: true, sessions: [{ sid: '新' }] });
  await fast;
  await r.fx.reply(0, { ok: true, sessions: [{ sid: '旧' }] });
  await slow;
  assert.equal(r.HG.sessions[0].sid, '旧', '变异体：旧的那趟迟到把列表改了回去');
  assert.equal(r.painted(), 2, '变异体：多记了一拍');
});

const LOG_STALE = '    if (!ls.searchReq.live(mine)) return;\n    // 输入框改了词、排除框改了串，但没回车';
const LOG_FAIL = '  } catch(e) {\n    // 过期的失败同样什么都不动：复位之后、新搜索还在途时，都不该冒出一条「失败」\n    if (!ls.searchReq.live(mine)) return;';
const LOG_ORDER = '    if (!ls.searchReq.live(mine)) return;\n    // 输入框改了词、排除框改了串，但没回车：结果对不上输入，丢掉。没有别的在途，「搜索中」\n' +
  '    // 摘掉——不摘它就一直转着\n' +
  "    if (conn.searchInput.value.trim() !== myInput\n        || (conn.searchExclude ? conn.searchExclude.value.trim() : '') !== ex) {";
const LOG_DROP = LOG_ORDER + "\n      ls.searching = false;\n      setSearchCount(conn, '');\n      return;\n    }";   // 整个丢弃分支（头 + 体）
const LOG_DROP_BODY = "      ls.searching = false;\n      setSearchCount(conn, '');\n      return;\n    }\n    ls.searching = false;";
const LOG_REVOKE = "  ls.searchReq.revoke();\n  ls.searching = false;\n  ls.searchQ = ''; ls.searchExcludeQ";

test('对照（变异）：日志搜索的成功分支不认过期——被换掉的那趟回来时输入恰好等于它的词，旧结果照样落地', async () => {
  const r = logSearchRig(mutant(read(LOGVIEWER), LOG_STALE, '    // 输入框改了词、排除框改了串，但没回车'));
  r.typing('甲'); const slow = r.enter();
  r.typing('乙'); const fast = r.enter();
  r.typing('甲');
  await r.fx.reply(0, hits(9, 90));
  await slow;
  assert.equal(r.count(), '命中 9 处', '变异体：被换掉的那趟把旧词的结果落了地');
  assert.deepEqual(r.jumped, [90], '变异体：还跳到了旧词的命中行');
  await r.fx.reply(1, hits(2, 20));
  await fast;
});

test('对照（变异）：日志搜索的失败分支不认过期——旧的那趟失败晚到盖成「失败」；复位之后也冒出一条「失败」', async () => {
  const src = read(LOGVIEWER);
  const a = logSearchRig(mutant(src, LOG_FAIL, '  } catch(e) {'));
  a.typing('甲'); const slow = a.enter();
  a.typing('乙'); const fast = a.enter();
  await a.fx.reply(1, hits(2, 20));
  await fast;
  await a.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.equal(a.count(), '失败：Error: 网络断了', '变异体：旧的那趟失败晚到盖掉了新结果');

  const b = logSearchRig(mutant(src, LOG_REVOKE, "  ls.searching = false;\n  ls.searchQ = ''; ls.searchExcludeQ"));
  b.typing('甲'); const p = b.enter();
  b.reset();
  await b.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(b.count(), '失败：Error: 网络断了', '变异体：复位不作废在途的，复位之后冒出一条「失败」');
});

test('对照（变异）：过期的时候顺手把「搜索中」摘掉——重复回车又发了一趟全量扫描', async () => {
  const r = logSearchRig(mutant(read(LOGVIEWER), LOG_DROP,
    "    if (!ls.searchReq.live(mine) || conn.searchInput.value.trim() !== myInput) { ls.searching = false; setSearchCount(conn, ''); return; }"));
  r.typing('甲'); const stale = r.enter();
  r.typing('乙'); const first = r.enter();
  await r.fx.reply(1, hits(0, 0));
  await first;
  const inflight = r.enter();
  r.enter();
  assert.equal(r.fx.queue.length, 3);
  await r.fx.reply(0, hits(5, 50));
  await stale;
  r.enter();
  assert.equal(r.fx.queue.length, 4, '变异体：旧的那趟迟到摘掉了「搜索中」，同词回车又发了一趟');
  await r.fx.fail(2, new Error('收尾'));
  await inflight;
});

test('对照（变异）：日志搜索丢弃时不摘「搜索中」——转圈永远转着', async () => {
  const r = logSearchRig(mutant(read(LOGVIEWER), LOG_DROP_BODY,
    "      ls.searching = false;\n      return;\n    }\n    ls.searching = false;"));
  r.typing('甲'); const p = r.enter();
  r.typing('乙');
  await r.fx.reply(0, hits(4, 40));
  await p;
  assert.equal(r.count(), '', '变异体：结果照样丢弃');
  assert.equal(r.spinning(), true, '变异体：「搜索中…」的转圈没人摘');
});

test('对照（变异）：日志搜索丢弃时只比关键字——排除框改了串，按旧排除串搜出来的结果照样落地', async () => {
  const r = logSearchRig(mutant(read(LOGVIEWER), LOG_ORDER,
    "    if (!ls.searchReq.live(mine)) return;\n    if (conn.searchInput.value.trim() !== myInput) {"));
  r.typing('甲'); const p = r.enter();
  r.exclude('debug');
  await r.fx.reply(0, hits(4, 40));
  await p;
  assert.equal(r.count(), '命中 4 处', '变异体：排除框里是 debug，列表却是不排除 debug 的结果');
});

test('对照（变异）：日志可视区不认过期——前一拍迟到把区间换回去', async () => {
  const r = sliceRig(mutant(read(LOGVIEWER), '  if (!ls.renderReq.live(mine)) return;', ''));
  r.scrollTo(0); const slow = r.render();
  r.scrollTo(1000); const fast = r.render();
  r.fx.queue[1].resolve(); await fast;
  assert.match(r.rowsHtml(), /data-row="1000"/);
  r.fx.queue[0].resolve(); await slow;
  assert.match(r.rowsHtml(), /data-row="0"/, '变异体：前一拍迟到把区间换回了起点');
  assert.equal(r.ls.vpTop, 0, '变异体：视口被挪了回去');
});
