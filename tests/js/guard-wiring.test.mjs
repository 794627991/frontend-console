// 代次凭据（core/guard.js）的接入：原来各处自己维护「最新一次的号」的地方，换成 claim() / live()。
//
// 从真实源码里切出那一段（模块级的声明 + 那个函数），配上可控的假请求与假的界面元素真跑。
// 钉的是「乱序回来」：两趟异步、后发先到，界面是后发那趟的结果；先发那趟迟到不覆盖；
// 失败分支同理；最新那趟失败照常提示。断言只用可观察的行为，不读内部变量。
// 每处带变异对照（把过期判定拆掉，断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, web } from './helpers/load-web.mjs';

const { guard } = await web('core/guard.js');
const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web', rel), 'utf8');

/** 从 from 起、到其后第一处 end 为止，切出一段源码（含首尾）。 */
function cut(src, from, end) {
  const a = src.indexOf(from);
  assert.ok(a >= 0, '找不到 ' + from);
  const b = src.indexOf(end, a + from.length);
  assert.ok(b > a, '找不到收尾 ' + JSON.stringify(end));
  return src.slice(a, b + end.length);
}

/** 让微任务排空。 */
const tick = () => new Promise((r) => setImmediate(r));

/** 可控的请求：每一趟都挂起，测试决定谁先回来、回什么。 */
function fakeFetch() {
  const queue = [];
  const fetch = (url) => new Promise((resolve, reject) => {
    queue.push({ url: String(url), resolve, reject });
  });
  const settle = async (i, fn) => { fn(queue[i]); await tick(); await tick(); };
  return {
    fetch, queue,
    reply: (i, payload) => settle(i, (q) => q.resolve({ json: async () => payload })),
    fail: (i, err) => settle(i, (q) => q.reject(err)),
  };
}

/** 假元素：innerHTML 每次赋值都记下来，子元素记得住。 */
function el(tag) {
  const e = {
    tag, html: [], children: [], dataset: {}, style: {}, value: '', checked: false,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    appendChild: (c) => { e.children.push(c); },
    querySelector: () => el('span'),
    querySelectorAll: () => [],
  };
  Object.defineProperty(e, 'innerHTML', {
    set: (v) => { e.html.push(String(v)); },
    get: () => e.html[e.html.length - 1] || '',
  });
  return e;
}

/** 把切出来的源码当函数体执行；deps 的每个键是函数体里能直接用的名字。 */
function run(body, deps, tail) {
  return new Function(...Object.keys(deps), body + '\n' + tail)(...Object.values(deps));
}

// ---- 日志库列表（editor/logs-modal.js）----

function logsRig(src) {
  const decl = cut(src, 'const _logsReq = guard();', '\n') + '\n' +
               cut(src, '// ---- 闭包内赋值的导出', "let logsDirPath = '';\n");
  const fn = cut(src, 'async function loadLogsList() {', '\n}\n');
  const fx = fakeFetch();
  const els = {};
  const api = run(decl + fn, {
    $: (id) => els[id] || (els[id] = el('div')),
    esc: (s) => String(s), showBanner() {}, openLogFile() {}, openReplay() {}, buildLogViewer() {},
    ICO16: { log: 'L', folder: 'F' }, document: { createElement: () => el('div') },
    fetch: fx.fetch, guard,
  }, 'return { loadLogsList, dir: () => logsDirPath };');
  return { api, fx, list: () => els.logsList };
}

const LOGS = 'js/editor/logs-modal.js';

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
  assert.deepEqual(r.list().children, [], '旧的那趟迟到：没有往列表里追加条目');
  assert.ok(!r.list().innerHTML.includes('a.log'), '旧的那趟迟到：列表不是它');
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
  assert.equal(r.list().innerHTML.includes('加载失败'), false, '旧的那趟失败晚到：不提示');
});

test('日志库列表：最新那趟失败，照常提示「加载失败」', async () => {
  const r = logsRig(read(LOGS));
  const p = r.api.loadLogsList();
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(r.list().innerHTML, '加载失败');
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
  const seg = cut(src, '  const _sessReq = guard();', '\n  }\n');
  const fx = fakeFetch();
  const HG = { sid: '', connBySid: {} };
  let rendered = 0;
  const refresh = run(seg, {
    _HG: HG, fetch: fx.fetch, _hgSessConn: () => ({}),
    renderList: () => { rendered++; }, renderSideStatus() {}, guard,
  }, 'return refreshSessions;');
  return { refresh, fx, HG, rendered: () => rendered };
}

const SESSIONS = 'js/harness/sessions.js';

test('会话列表：轮询与事件并发时，先发后到的旧列表不覆盖新列表', async () => {
  const r = sessionsRig(read(SESSIONS));
  const slow = r.refresh();
  const fast = r.refresh();
  await r.fx.reply(1, { ok: true, sessions: [{ sid: '新' }] });
  await fast;
  assert.equal(r.HG.sessions[0].sid, '新');
  assert.equal(r.rendered(), 1, '只重画了一次');
  await r.fx.reply(0, { ok: true, sessions: [{ sid: '旧' }] });
  await slow;
  assert.equal(r.HG.sessions[0].sid, '新', '旧的那趟迟到：列表没被改回去');
  assert.equal(r.rendered(), 1, '旧的那趟迟到：没有再重画');
});

test('会话列表：请求失败什么都不动', async () => {
  const r = sessionsRig(read(SESSIONS));
  const p = r.refresh();
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(r.HG.sessions, undefined);
  assert.equal(r.rendered(), 0);
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须看得见坏结果 ----

/** 改坏一处源码；没命中就说明对照自己失效了。 */
function mutant(src, from, to) {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + from.slice(0, 60));
  return bad;
}

const LOGS_STALE = '    if (!_logsReq.live(my)) return;';
const LOGS_FAIL = 'if (_logsReq.live(my)) list.innerHTML = \'加载失败\';';
const NOTES_STALE = '  if (!_nnReq.live(my)) return;';
const NOTES_FAIL = "if (_nnReq.live(my)) res.innerHTML = '<div class=\"nn-search-empty\">搜索失败: '";
const SESS_STALE = '      if (!_sessReq.live(my)) return;';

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
  assert.equal(a.list().children.length, 1, '变异体：旧的那趟迟到往列表里追加了条目');

  const b = logsRig(mutant(src, LOGS_FAIL, "list.innerHTML = '加载失败';"));
  const slow2 = b.api.loadLogsList();
  const fast2 = b.api.loadLogsList();
  await b.fx.reply(1, { ok: true, dir: '/新', logs: [] });
  await fast2;
  await b.fx.fail(0, new Error('网络断了'));
  await slow2;
  assert.equal(b.list().innerHTML, '加载失败', '变异体：旧的那趟失败晚到盖掉了新结果');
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
  const r = sessionsRig(mutant(read(SESSIONS), SESS_STALE, ''));
  const slow = r.refresh();
  const fast = r.refresh();
  await r.fx.reply(1, { ok: true, sessions: [{ sid: '新' }] });
  await fast;
  await r.fx.reply(0, { ok: true, sessions: [{ sid: '旧' }] });
  await slow;
  assert.equal(r.HG.sessions[0].sid, '旧', '变异体：旧的那趟迟到把列表改了回去');
  assert.equal(r.rendered(), 2, '变异体：多重画了一次');
});
