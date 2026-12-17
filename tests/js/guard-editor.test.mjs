// 代次凭据（core/guard.js）的迁移——编辑器这一域：原先自己记号、各写各的地方换成公共件。
//
// 从真实源码里切出那一段（模块级的声明 + 那个函数），配上可控的假请求与假的界面元素真跑。
// 钉的是「乱序回来」：后发先到时界面是后发那趟的结果；先发那趟迟到不覆盖（成功、失败、请求
// 异常都要认）；最新那趟失败照常提示；宿主销毁之后回来的不动界面。断言只用可观察的行为。
// 每处带变异对照（把过期判定拆掉，断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');

// ---- 大纲渲染（editor/editor.js）：光标移动、保存都会触发重渲染，语法树解析是异步的 ----

function outlineRig(src) {
  const fns = cut(src, 'function _edOutlineReq(conn) {', '\n}\n') +
              cut(src, 'function _edOutlineRenderEntries(conn, mine, entries) {', '\n}\n') +
              cut(src, 'function _edRenderOutline(conn) {', '\n}\n');
  const fx = fakeFetch();                          // 每一趟语法树解析，由测试决定谁先回来、回什么
  const list = el('div'), stats = el('div');
  const ac = new AbortController();
  const conn = {
    meta: { label: 'a.py' }, outline: { style: { display: 'block' }, querySelector: () => null },
    outlineList: list, outlineStats: stats,
    _edSrcVer: 0, _edFold: {}, _src: '',
  };
  conn.monaco = { getValue: () => conn._src };
  const render = run(fns, {
    tsOutline: () => new Promise((resolve, reject) => { fx.queue.push({ resolve, reject }); }),
    esc: (s) => String(s),
    TS_LANG_EXT_HAS: () => true,
    _outlineCodeEntries: () => [{ kind: '函数', text: '正则回落', line: 1, level: 1 }],
    _CODE_OUTLINE_EXT: {}, _mdInstance: () => null,
    guard, tabSignal: () => ac.signal,
  }, 'return c => _edRenderOutline(c);');
  const settle = async (i, fn) => { fn(fx.queue[i]); await tick(); await tick(); };
  return {
    fx, ac, list: () => list,
    edit: (text) => { conn._src = text; conn._edSrcVer++; },
    render: () => render(conn),
    ok: (i, entries) => settle(i, (q) => q.resolve(entries)),
    bad: (i, err) => settle(i, (q) => q.resolve({ err })),
    reject: (i, e) => settle(i, (q) => q.reject(e)),
  };
}

const EDITOR = 'editor/editor.js';
const entry = (text, line) => [{ kind: '函数', text, line, level: 1 }];

test('大纲：连着重渲染，后发先到——大纲是后一次的；前一次迟到不覆盖', async () => {
  const r = outlineRig(readWeb(EDITOR));
  r.edit('第一版'); r.render();
  r.edit('第二版'); r.render();
  assert.equal(r.fx.queue.length, 2);
  await r.ok(1, entry('新版条目', 2));
  assert.ok(r.list().innerHTML.includes('新版条目'));
  await r.ok(0, entry('旧版条目', 1));
  assert.ok(!r.list().innerHTML.includes('旧版条目'), '前一次迟到：大纲没被换回去');
  assert.ok(r.list().innerHTML.includes('新版条目'));
});

test('大纲：前一次解析失败晚到，不把新大纲盖成「语法树解析失败」', async () => {
  const r = outlineRig(readWeb(EDITOR));
  r.edit('第一版'); r.render();
  r.edit('第二版'); r.render();
  await r.ok(1, entry('新版条目', 2));
  await r.bad(0, '第一版的语法树坏了');
  assert.ok(!r.list().innerHTML.includes('语法树解析失败'), '前一次解析失败晚到：新大纲没被盖掉');
  assert.ok(r.list().innerHTML.includes('新版条目'));
});

test('大纲：前一次的解析请求异常晚到，同样不盖', async () => {
  const r = outlineRig(readWeb(EDITOR));
  r.edit('第一版'); r.render();
  r.edit('第二版'); r.render();
  await r.ok(1, entry('新版条目', 2));
  await r.reject(0, new Error('worker 挂了'));
  assert.ok(!r.list().innerHTML.includes('语法树解析失败'), '前一次请求异常晚到：新大纲没被盖掉');
});

test('大纲：标签页关了之后解析才回来，不动界面', async () => {
  const r = outlineRig(readWeb(EDITOR));
  r.edit('第一版'); r.render();
  r.ac.abort();                                    // 宿主销毁
  await r.ok(0, entry('关了之后才回来的条目', 1));
  assert.equal(r.list().innerHTML, '', '宿主销毁之后回来：没渲染');
});

test('大纲：最新那次解析失败，照常提示；一次回来后再触发照常渲染', async () => {
  const r = outlineRig(readWeb(EDITOR));
  r.edit('第一版'); r.render();
  await r.bad(0, '语法树坏了');
  assert.ok(r.list().innerHTML.includes('语法树解析失败'));
  r.edit('第二版'); r.render();
  await r.reject(1, new Error('worker 挂了'));
  assert.ok(r.list().innerHTML.includes('worker 挂了'), '最新那次请求异常：照常提示');
  r.edit('第三版'); r.render();
  await r.ok(2, entry('第三版条目', 3));
  assert.ok(r.list().innerHTML.includes('第三版条目'));
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须红 ----

const OUT_THEN = '      tsOutline(src, ext).then(entries => {\n        if (!_edOutlineReq(conn).live(mine)) return;';
const OUT_CATCH = '      }).catch(e => {\n        if (!_edOutlineReq(conn).live(mine)) return;';
const OUT_INNER = "  if (!_edOutlineReq(conn).live(mine)) return false;   // 已被更新的渲染取代\n";
const OUT_SIGNAL = 'return conn._edOutlineReq || (conn._edOutlineReq = guard(tabSignal(conn)));';

test('对照（变异）：大纲不认过期——前一次解析失败晚到盖成「语法树解析失败」', async () => {
  const src = readWeb(EDITOR);
  const a = outlineRig(mutant(src, OUT_THEN, '      tsOutline(src, ext).then(entries => {'));
  a.edit('第一版'); a.render();
  a.edit('第二版'); a.render();
  await a.ok(1, entry('新版条目', 2));
  await a.bad(0, '第一版的语法树坏了');
  assert.ok(a.list().innerHTML.includes('语法树解析失败'), '变异体：前一次解析失败晚到盖掉了新大纲');

  const b = outlineRig(mutant(src, OUT_CATCH, '      }).catch(e => {'));
  b.edit('第一版'); b.render();
  b.edit('第二版'); b.render();
  await b.ok(1, entry('新版条目', 2));
  await b.reject(0, new Error('worker 挂了'));
  assert.ok(b.list().innerHTML.includes('worker 挂了'), '变异体：前一次请求异常晚到盖掉了新大纲');
});

test('对照（变异）：大纲的成功与失败两处判定都拆了——前一次的结果迟到把新大纲换回去', async () => {
  const r = outlineRig(mutant(mutant(readWeb(EDITOR), OUT_THEN, '      tsOutline(src, ext).then(entries => {'),
                                OUT_INNER, ''));
  r.edit('第一版'); r.render();
  r.edit('第二版'); r.render();
  await r.ok(1, entry('新版条目', 2));
  assert.ok(r.list().innerHTML.includes('新版条目'));
  await r.ok(0, entry('旧版条目', 1));
  assert.ok(r.list().innerHTML.includes('旧版条目'), '变异体：前一次迟到把大纲换回了旧的');
});

test('对照（变异）：大纲不认标签页的销毁信号——关了之后解析回来照写', async () => {
  const r = outlineRig(mutant(readWeb(EDITOR), OUT_SIGNAL, 'return conn._edOutlineReq || (conn._edOutlineReq = guard());'));
  r.edit('第一版'); r.render();
  r.ac.abort();
  await r.ok(0, entry('关了之后才回来的条目', 1));
  assert.ok(r.list().innerHTML.includes('关了之后才回来的条目'), '变异体：不认销毁信号，宿主销毁后照写');
});

// 等目录列表时那一处过期判定：连同它外面的两级收尾一起摘掉（只删条件会留下孤立 return false）
const REV_INNER = '        // 丢弃本次（否则先发慢完成的会把高亮/滚动覆盖回旧的）\n        if (o._mine !== undefined && !_tvRevealReq.live(o._mine)) return false;\n      }\n    }';
const REV_INNER_OFF = '      }\n    }';
const REV_FINAL = '  // 落笔前再认一次\n  if (o._mine !== undefined && !_tvRevealReq.live(o._mine)) return false;';

test('对照（变异）：文件树定位不认过期——前一个等到目录列表后把高亮和滚动换回去', async () => {
  const src = mutant(mutant(readWeb(FILE_TREE), REV_INNER, REV_INNER_OFF),
                     REV_FINAL, '  // 落笔前');
  const r = revealRig(src);
  r.slow(); const slow = r.reveal('D:\\proj\\a.py', { scroll: true });
  r.fast(); await r.reveal('D:\\proj\\b.py', { scroll: true });
  assert.equal(r.active(), 'D:\\proj\\b.py');
  r.wake();
  assert.equal(await slow, true, '变异体：被取代的那一次照样落了笔');
  assert.equal(r.active(), 'D:\\proj\\a.py', '变异体：高亮被换回了前一个');
  assert.deepEqual(r.scrolled, ['D:\\proj\\b.py', 'D:\\proj\\a.py'], '变异体：滚回了前一个');
});

// ---- 文件树搜索（editor/tree-search.js）：改词重搜，旧的那次还在跑 ----

function treeSearchRig(src) {
  const head = 'let lastTruncated = false;\n' + cut(src, '  const runReq = guard();', '\n');
  const fn = cut(src, '  async function run() {', '\n  }\n');
  const stat = el('span'), res = el('div'), q = el('input');
  const cls = [];
  stat.classList = { add: (c) => { cls.push('+' + c); }, remove: (c) => { cls.push('-' + c); }, contains: () => false };
  const runs = [];                                // 每一趟搜索（假的那一个根）
  const st = { scope: '', ctrl: null, files: 0, hits: 0, domMatches: 0 };
  const search = run(head + fn, {
    qEl: q, statEl: stat, resEl: res, st, guard, clearTimeout() {}, _deb: 0, AbortController,
    roots: () => [{ path: 'D:\\proj' }],
    cancel() { if (st.ctrl) st.ctrl.abort(); },   // 新搜索开始：中止旧的那一次
    one: (scope, word) => new Promise((resolve, reject) => { runs.push({ word, resolve, reject }); }),
  }, 'return run;');
  const done = async (i, files, hits) => { st.files = files; st.hits = hits; runs[i].resolve(); await tick(); await tick(); };
  return {
    st, stat: () => stat.textContent, cls: () => cls, runs,
    type: (word) => { q.value = word; },
    search: () => search(),
    done,
    fail: async (i, e) => { runs[i].reject(e); await tick(); await tick(); },
  };
}

const TREE_SEARCH = 'editor/tree-search.js';

test('文件树搜索：连着搜两个词，前一次还在跑、后一次先完成——状态行是后一次的，前一次完成后不改', async () => {
  const r = treeSearchRig(readWeb(TREE_SEARCH));
  r.type('甲'); const slow = r.search();
  r.type('乙'); const fast = r.search();
  assert.deepEqual(r.runs.map((x) => x.word), ['甲', '乙']);
  assert.equal(r.stat(), '搜索中…');
  await r.done(1, 2, 5); await fast;
  assert.match(r.stat(), /^2 文件 \/ 5 命中/);
  await r.done(0, 9, 9); await slow;
  assert.match(r.stat(), /^2 文件 \/ 5 命中/, '前一次完成：状态行没被改');
  assert.equal(r.cls().filter((c) => c === '-run').length, 1, '前一次完成：没有多收一次尾');
});

test('文件树搜索：前一次失败晚到，不把后一次的状态行盖成「搜索失败」', async () => {
  const r = treeSearchRig(readWeb(TREE_SEARCH));
  r.type('甲'); const slow = r.search();
  r.type('乙'); const fast = r.search();
  await r.done(1, 2, 5); await fast;
  await r.fail(0, new Error('网络断了')); await slow;
  assert.match(r.stat(), /^2 文件 \/ 5 命中/, '前一次失败晚到：状态行没被盖');
});

test('文件树搜索：后一次还在跑、前一次失败先回来——后一次照常出结果，不带上前一次的错误', async () => {
  const r = treeSearchRig(readWeb(TREE_SEARCH));
  r.type('甲'); const slow = r.search();
  r.type('乙'); const fast = r.search();
  await r.fail(0, new Error('网络断了')); await slow;
  assert.equal(r.stat(), '搜索中…', '前一次失败：后一次还在跑，状态行没被动');
  await r.done(1, 2, 5); await fast;
  assert.match(r.stat(), /^2 文件 \/ 5 命中/, '前一次的失败没有跟着后一次显示出来');
});

test('文件树搜索：最新那次失败，照常提示「错误」；一次完成后再搜照常', async () => {
  const r = treeSearchRig(readWeb(TREE_SEARCH));
  r.type('甲'); const p = r.search();
  await r.fail(0, new Error('网络断了')); await p;
  assert.equal(r.stat(), '错误：Error: 网络断了', '失败不能显示成「0 命中」');
  r.type('乙'); const next = r.search();
  assert.equal(r.stat(), '搜索中…');
  await r.done(1, 1, 3); await next;
  assert.match(r.stat(), /^1 文件 \/ 3 命中/);
});

test('文件树搜索：没有登记任何根目录时不发请求', async () => {
  const src = readWeb(TREE_SEARCH);
  const fn = cut(src, '  async function run() {', '\n  }\n');
  const stat = el('span');
  const search = run('let lastTruncated = false;\n' + cut(src, '  const runReq = guard();', '\n') + fn, {
    qEl: Object.assign(el('input'), { value: '甲' }), statEl: stat, resEl: el('div'),
    st: { scope: '', ctrl: null, files: 0, hits: 0 }, guard, clearTimeout() {}, _deb: 0, AbortController,
    roots: () => [], cancel() {}, one() { assert.fail('没有根目录不该发请求'); },
  }, 'return run;');
  await search();
  assert.equal(stat.textContent, '未登记任何根目录（文件树先添加文件夹）');
});

const TS_STALE = '    if (!runReq.live(mine)) return;   // 已被更新搜索取代——不覆写新状态';
const TS_FAIL = '      if (!runReq.live(mine)) return;\n      st.errMsg = st.errMsg || String(e);';

test('对照（变异）：文件树搜索不认过期——前一次完成后把状态行改回去；前一次的失败跟着后一次显示出来', async () => {
  const src = readWeb(TREE_SEARCH);
  const a = treeSearchRig(mutant(src, TS_STALE, ''));
  a.type('甲'); const slow = a.search();
  a.type('乙'); const fast = a.search();
  await a.done(1, 2, 5); await fast;
  await a.done(0, 9, 9); await slow;
  assert.match(a.stat(), /^已取消 · 9 文件 \/ 9 命中/, '变异体：前一次完成把状态行改回了它的结果（还带着「已取消」）');

  const b = treeSearchRig(mutant(src, TS_FAIL, '      st.errMsg = st.errMsg || String(e);'));
  b.type('甲'); const slow2 = b.search();
  b.type('乙'); const fast2 = b.search();
  await b.fail(0, new Error('网络断了')); await slow2;
  await b.done(1, 2, 5); await fast2;
  assert.equal(b.stat(), '错误：Error: 网络断了', '变异体：前一次的失败跟着后一次显示出来了');
});

/** 真跑「一个根的请求」（one）：fetch 换成可控的假请求，看它把什么记进 st.errMsg。 */
function oneRig(src) {
  const fx = fakeFetch();
  const stat = el('span');
  const st = { ctrl: new AbortController(), caseOn: false, regexOn: false, wordOn: false, fnOn: false, errMsg: '' };
  const one = run(cut(src, '  function one(scope, q, isAborted) {', '\n  }\n'), {
    fetch: fx.fetch, st, statEl: stat, TextDecoder, onEvent() {},
  }, 'return one;');
  return { fx, st, stat: () => stat.textContent, one: (isAborted) => one('D:\\proj', '甲', isAborted || (() => false)) };
}

test('文件树搜索：一个根的请求网络级失败（断网、后端没起）——记成错误，不当成「这个根 0 命中」', async () => {
  const r = oneRig(readWeb(TREE_SEARCH));
  const p = r.one();
  await r.fx.fail(0, new TypeError('Failed to fetch'));
  assert.equal(await p, undefined, '不往外抛：收尾交给 run');
  assert.equal(r.st.errMsg, 'Failed to fetch', '记下了：终态是「错误：…」，不是一句正常的「0 文件 / 0 命中」');
});

test('文件树搜索：读流读到一半断了同样记错；HTTP 非 200 照旧记状态码；被取消而断的不算错', async () => {
  const cut_ = oneRig(readWeb(TREE_SEARCH));
  const p = cut_.one();
  await cut_.fx.raw(0, { ok: true, body: { getReader: () => ({ read: () => Promise.reject(new Error('流断了')) }) } });
  await p;
  assert.equal(cut_.st.errMsg, '流断了', '流中断：记成错误');

  const http = oneRig(readWeb(TREE_SEARCH));
  const p2 = http.one();
  await http.fx.raw(0, { ok: false, status: 500 });
  await p2;
  assert.equal(http.st.errMsg, 'HTTP 500');
  assert.equal(http.stat(), '部分根搜索失败: HTTP 500');

  let aborted = false;
  const gone = oneRig(readWeb(TREE_SEARCH));
  const p3 = gone.one(() => aborted);
  aborted = true;                                  // 用户点了取消，或者被新的一次搜索取代
  await gone.fx.fail(0, new Error('The user aborted a request.'));
  await p3;
  assert.equal(gone.st.errMsg, '', '取消不是错误：不跟着现在在途的那一趟显示出来');
});

const TS_ERR_LINE = "if (!isAborted()) st.errMsg = st.errMsg || String((e && e.message) || e);";
const TS_NET_FETCH = '        ' + TS_ERR_LINE + '\n        resolve();';     // 请求本身失败那一处
const TS_NET_STREAM = '          ' + TS_ERR_LINE + '\n          resolve();';   // 读流中断那一处

test('对照（变异）：文件树搜索的网络级失败静默吞掉——终态显示成正常的「0 命中」', async () => {
  const src = readWeb(TREE_SEARCH);
  const r = oneRig(mutant(src, TS_NET_FETCH, '        resolve();'));
  const p = r.one();
  await r.fx.fail(0, new TypeError('Failed to fetch'));
  await p;
  assert.equal(r.st.errMsg, '', '变异体：断网被当成了「这个根 0 命中」');
  const silent = oneRig(mutant(src, TS_NET_STREAM, '          resolve();'));
  const p2 = silent.one();
  await silent.fx.raw(0, { ok: true, body: { getReader: () => ({ read: () => Promise.reject(new Error('流断了')) }) } });
  await p2;
  assert.equal(silent.st.errMsg, '', '变异体：流中断也被吞了');
});

// ---- 文件树定位（editor/file-tree.js）：编辑器切换文件时定位到文件树，要等目录列表 ----

function revealRig(src) {
  const fns = cut(src, 'const _tvRevealReq = guard();', '\n') + '\n' +
              cut(src, 'async function _treeRevealRaw(path, opts) {', '\n}\n') + '\n' +
              cut(src, 'function _tvNormPath(p) {', '\n}\n') + '\n' +
              cut(src, 'function treeReveal(path, opts) {', '\n}\n');
  const timers = [];                              // 等目录列表的那几拍
  const painted = [], scrolled = [];
  const TV = { roots: [{ path: 'D:\\proj' }], open: new Set(), cache: new Map(),
    idx: new Map([['D:\\proj\\a.py', {}], ['D:\\proj\\b.py', {}]]), idxLower: new Map(),
    active: '', rendered: [0, 0] };
  let slow = false;
  const api = run(fns, {
    _TV: TV, guard, showBanner() {},
    // 慢的那一次：目录列表迟迟不到（要等轮询）；快的立刻到
    _tvExpand: (dir) => { if (!slow) TV.cache.set(dir, { entries: [
      { name: 'a.py', path: 'D:\\proj\\a.py' }, { name: 'b.py', path: 'D:\\proj\\b.py' }] }); },
    _tvPaint: () => { painted.push(TV.active); },
    _tvScrollToPath: (p) => { scrolled.push(p); },
    setTimeout: (fn) => { timers.push(fn); return 0; },
    window: { console: { warn() {} } },
  }, 'return { reveal: (p, o) => treeReveal(p, o) };');
  return {
    painted, scrolled, active: () => TV.active,
    reveal: (p, o) => api.reveal(p, o),
    slow: () => { slow = true; },
    fast: () => { slow = false; },
    wake: () => { timers.shift()(); },            // 等的那一拍到了
  };
}

const FILE_TREE = 'editor/file-tree.jsx';

test('文件树定位：前一个还在等目录列表、后一个先到——高亮停在后者，前者等到之后不再落笔', async () => {
  const r = revealRig(readWeb(FILE_TREE));
  r.slow(); const slow = r.reveal('D:\\proj\\a.py', { scroll: true });
  r.fast(); const fast = r.reveal('D:\\proj\\b.py', { scroll: true });
  assert.equal(await fast, true);
  assert.equal(r.active(), 'D:\\proj\\b.py');
  r.wake();
  assert.equal(await slow, false, '前一个已被取代：不再落笔');
  assert.equal(r.active(), 'D:\\proj\\b.py', '前一个迟到：高亮没被换回去');
  assert.deepEqual(r.painted, ['D:\\proj\\b.py'], '前一个迟到：没有重画');
  assert.deepEqual(r.scrolled, ['D:\\proj\\b.py'], '前一个迟到：没有滚回去');
});

test('文件树定位：一次落定后再定位另一个照常；不在任何根下的文件不打扰', async () => {
  const r = revealRig(readWeb(FILE_TREE));
  r.fast();
  assert.equal(await r.reveal('D:\\proj\\a.py', { scroll: true }), true);
  assert.equal(await r.reveal('D:\\proj\\b.py', {}), true);
  assert.equal(r.active(), 'D:\\proj\\b.py');
  assert.equal(r.scrolled.length, 1, '没让滚就不滚');
  assert.equal(await r.reveal('E:\\别处\\c.py', { scroll: true }), false);
  assert.equal(r.active(), 'D:\\proj\\b.py', '根外的文件：高亮不动');
});
