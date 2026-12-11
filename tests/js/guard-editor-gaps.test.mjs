// 编辑器域四处「异步回来认过期 / 在途没挡住」的缺口，从真实源码里切出那一段、配上可控的假请求
// 真跑。断言只用可观察的行为，带变异对照。只依赖 Node 内置模块，不落盘。
//
//   打开方式弹窗（editor/editor.js 的 _showOpenModeDialog）：第二次打开之后点 ✕，这一趟也要有始有终
//   十六进制查看器的搜索（editor/hex-viewer.js）：大文件换词重搜先发的后到、同词连按不重复全扫、
//     关搜索栏之后在途的回来不动
//   转到定义 / 查找引用（editor/nav.js）：连着按两次，先查的后到不许把编辑器带走、不许盖掉后查的面板
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const EDITOR = readWeb('editor/editor.js');
const HEX = readWeb('editor/hex-viewer.js');
const NAV = readWeb('editor/nav.js');

/** 源码里有这个声明就带上（没有就当它不存在，照旧切出来跑）。 */
const decl = (src, re) => (src.match(re) || [''])[0];
/** 改坏第 nth 处（从 0 数）——同一句话在文件里出现好几处时，只拆要看的那一处。 */
function mutantNth(src, from, to, nth) {
  let i = -1;
  for (let k = 0; k <= nth; k++) {
    i = src.indexOf(from, i + 1);
    assert.ok(i >= 0, '变异没有命中第 ' + k + ' 处：' + from.slice(0, 50));
  }
  return src.slice(0, i) + to + src.slice(i + from.length);
}
const settle = (p) => Promise.race([Promise.resolve(p).then((v) => ({ done: true, v }), (e) => ({ done: true, e })),
  tick().then(() => ({ done: false }))]);

// ==================== 打开方式弹窗 ====================

function dialogRig(src) {
  let modal = null;
  const btns = {};
  const keys = new Map();                              // document 上挂着的按键监听（捕获阶段）
  const mkModal = () => {
    const m = { className: '', id: '', html: '', log: [], shown: false };
    m.classList = {
      add: (c) => { m.log.push('+' + c); if (c === 'show') m.shown = true; },
      remove: (c) => { m.log.push('-' + c); if (c === 'show') m.shown = false; },
      contains: (c) => c === 'show' && m.shown,
    };
    m.querySelector = (sel) => btns[sel] || (btns[sel] = { style: {}, textContent: '', onclick: null });
    return m;
  };
  const open = run(cut(src, 'function _showOpenModeDialog(path, sizeBytes, withHex, why) {', '\n}\n'), {
    $: (id) => (modal && modal.id === id ? modal : null),
    document: {
      createElement: () => (modal = mkModal()), body: { appendChild() {} },
      addEventListener: (type, fn, capture) => { keys.set(fn, { type, capture }); },
      removeEventListener: (type, fn) => { keys.delete(fn); },
    },
    ICO16: { hex: 'h', book: 'b', pencil: 'p' }, _fmtSize: (n) => n + 'B',
  }, 'return _showOpenModeDialog;');
  const esc = (key) => {
    let stopped = 0;
    for (const [fn, on] of [...keys]) { assert.equal(on.capture, true, '挂在捕获阶段'); fn({ key, stopPropagation: () => { stopped++; } }); }
    return stopped;
  };
  return { open, btns, modal: () => modal, esc, listeners: () => keys.size };
}

test('打开方式弹窗：第二次打开之后点 ✕——这一趟也以「取消」结束，调用方不会干等', async () => {
  const r = dialogRig(EDITOR);
  const first = r.open('D:/w/a.bin', 10, true, 'binary');
  r.btns['#openModeClose'].onclick();
  assert.equal(await first, null, '第一次：取消');
  const second = r.open('D:/w/b.bin', 10, true, 'binary');
  r.btns['#openModeClose'].onclick();
  assert.deepEqual(await settle(second), { done: true, v: null }, '第二次点 ✕：这一趟结束了');
  assert.equal(r.modal().log.filter((x) => x === '-show').length, 2, '两次都关了');
});

test('打开方式弹窗：第二次打开之后选一种打开方式——照常；说明与二进制选项按这一次的来', async () => {
  const r = dialogRig(EDITOR);
  const first = r.open('D:/w/a.bin', 10, true, 'binary');
  r.btns['#openModeEdit'].onclick();
  assert.equal(await first, 'edit');
  const second = r.open('D:/w/b.txt', 25 * 1024 * 1024, false);
  r.btns['#openModeView'].onclick();
  assert.equal(await second, 'view');
  assert.match(r.btns['#openModeDesc'].textContent, /b\.txt/);
  assert.equal(r.btns['#openModeHex'].style.display, 'none', '超过 20MB 的提示不给二进制');
  const third = r.open('D:/w/c.bin', null, true, 'mixed');
  assert.match(r.btns['#openModeDesc'].textContent, /既有可读文本/);
  r.btns['#openModeHex'].onclick();
  assert.equal(await third, 'hex');
});

test('打开方式弹窗：前一趟还开着又来了一趟（跳转历史、查定义这些键盘入口不看弹窗）——前一趟按「取消」收尾，后一趟照常', async () => {
  const r = dialogRig(EDITOR);
  const first = r.open('D:/w/a.bin', 10, true, 'binary');
  assert.equal(await settle(first).then((x) => x.done), false, '前一趟还在等用户选');
  const second = r.open('D:/w/b.bin', 10, true, 'binary');
  assert.deepEqual(await settle(first), { done: true, v: null }, '前一趟：按取消收尾，没有一直悬着');
  assert.match(r.btns['#openModeDesc'].textContent, /b\.bin/, '弹窗说的是后一趟的文件');
  assert.equal(r.listeners(), 1, '监听只有后一趟的那一个');
  r.btns['#openModeEdit'].onclick();
  assert.equal(await second, 'edit');
  assert.equal(r.modal().log.filter((x) => x === '-show').length, 2, '两趟都关了');
});

test('打开方式弹窗：Esc 关掉 = 取消；收尾之后 document 上的按键监听摘掉', async () => {
  const r = dialogRig(EDITOR);
  const p = r.open('D:/w/a.bin', 10, true, 'binary');
  assert.equal(r.listeners(), 1, '开着的时候挂着按键监听');
  assert.equal(r.esc('Enter'), 0);
  assert.equal(await settle(p).then((x) => x.done), false, '别的键不关');
  assert.equal(r.esc('Escape'), 1, 'Esc 被拦下，不再往后面的监听传');
  assert.equal(await p, null, 'Esc：按取消收尾');
  assert.equal(r.listeners(), 0, '收尾后按键监听摘掉，不在 document 上留着');
  const q = r.open('D:/w/b.bin', 10, true, 'binary');
  assert.equal(r.listeners(), 1);
  r.btns['#openModeClose'].onclick();
  assert.equal(await q, null);
  assert.equal(r.listeners(), 0, '点按钮收尾同样摘');
});

// ==================== 十六进制查看器的搜索 ====================

const HEX_CHUNK = 524288;
const enc = (s) => new TextEncoder().encode(s);

function hexRig(src, q) {
  const heads = ['function _hxParseQuery(q) {', 'function _hxSearchBuf(buf, pat, base, hits) {',
    'async function _hxSearchAll(conn, pat) {', 'function _hxFindReq(conn) {', 'function _hxFindStart(conn, pat, q) {',
    'async function _hxFindNext(conn) {', 'async function _hxFindAll(conn) {'];
  const fns = heads.filter((h) => src.includes(h)).map((h) => cut(src, h, '\n}\n')).join('\n');
  const chunks = [];                               // 每一块的拉取都挂起，测试决定谁先回来
  const jumps = [], paints = [];
  const conn = { portId: 'p1', bytes: null, size: HEX_CHUNK * 2, findInput: { value: q }, findBar: { style: {} },
    findCount: el('span'), findHits: [], findIdx: -1, _findQ: null, renderedFrom: 0, renderedTo: 16 };
  const ac = new AbortController();
  const api = run('const HEX_CHUNK = ' + HEX_CHUNK + ';\n' + fns, {
    guard, connections: { p1: conn }, tabSignal: () => ac.signal,
    _hxRenderRows() {}, _hxPaintHits: () => { paints.push(1); }, _hxJumpHit: (c, off) => { jumps.push(off); },
  }, 'return { findNext: _hxFindNext, findAll: _hxFindAll, req: typeof _hxFindReq === "function" ? _hxFindReq : null };');
  // 连接自己的拉块方法：源码里是 conn.fetchChunk(...)，直接挂在假连接上
  conn.fetchChunk = (off, n) => new Promise((resolve, reject) => { chunks.push({ off, resolve, reject }); });
  const type = (v) => { conn.findInput.value = v; };
  const block = async (i, text) => { chunks[i].resolve(enc(text)); await tick(); await tick(); };
  const failBlock = async (i, e) => { chunks[i].reject(e); await tick(); await tick(); };
  // 关搜索栏：界面搭建那一段里只切出 findCancel 这一个分支的语句来跑
  const barAct = src.match(/else if \(act === 'findCancel'\) \{ (.*) \}\n/);
  assert.ok(barAct, '找不到关搜索栏那一段');
  const closeBar = () => run(barAct[1], { conn, _hxFindReq: api.req, _hxRenderRows() {} }, '');
  return { ...api, chunks, jumps, paints, conn, ac, type, block, failBlock, closeBar,
    state: () => ({ q: conn._findQ, hits: conn.findHits.slice(), idx: conn.findIdx, count: conn.findCount.textContent }) };
}

test('十六进制搜索：大文件换词重搜，先发的后到——留的是后发那一趟的结果', async () => {
  const r = hexRig(HEX, 'abc');
  const old = r.findNext(r.conn);                  // 「abc」：开始分块拉
  r.type('xyz');
  const cur = r.findNext(r.conn);                  // 「xyz」：又从头拉
  assert.equal(r.chunks.length, 2, '两趟各拉了第一块');
  await r.block(1, 'xxxyzxx');                     // 「xyz」那一趟先走完
  await r.block(2, '........');
  await cur;
  assert.deepEqual(r.state(), { q: 'xyz', hits: [2], idx: 0, count: '1/1' }, '先到的是「xyz」的结果');
  await r.block(0, 'abc...abc');                   // 「abc」那一趟迟到了
  await r.block(3, '........');
  await old;
  assert.deepEqual(r.state().q, 'xyz', '迟到的没把查询词换回去');
  assert.deepEqual(r.state().hits, [2], '迟到的没把结果盖掉');
  assert.deepEqual(r.jumps, [2], '迟到的没把光标带走');
});

test('十六进制搜索：同一个词连着按回车——不重复全扫，搜完各跳一下', async () => {
  const r = hexRig(HEX, 'ab');
  const p1 = r.findNext(r.conn);
  const p2 = r.findNext(r.conn);
  assert.equal(r.chunks.length, 1, '第二下没有再从头拉一遍');
  await r.block(0, '..ab..ab');
  await r.block(1, '..ab');
  await Promise.all([p1, p2]);
  assert.deepEqual(r.state(), { q: 'ab', hits: [2, 6, HEX_CHUNK + 2], idx: 1, count: '2/3' }, '连按两下：停在第二处');
  const p3 = r.findNext(r.conn);
  await p3;
  assert.equal(r.state().idx, 2, '搜完了再按：在已有结果里走，不重搜');
  assert.equal(r.chunks.length, 2);
});

test('十六进制搜索：没命中的词再按回车——重扫一遍，这次搜到了就算数', async () => {
  const r = hexRig(HEX, 'abc');
  const first = r.findNext(r.conn);
  await r.block(0, '.....');
  await r.block(1, '.....');
  await first;
  assert.equal(r.state().count, '无命中');
  const again = r.findNext(r.conn);
  assert.equal(r.chunks.length, 3, '没命中：每按一回车都重扫');
  await r.block(2, 'abc');
  await r.block(3, 'abc');
  await again;
  assert.deepEqual(r.state(), { q: 'abc', hits: [0, HEX_CHUNK], idx: 0, count: '1/2' }, '这次的结果落了地');
});

test('十六进制搜索：关搜索栏的这会儿还有一趟在途——回来不写结果、不重画高亮', async () => {
  const r = hexRig(HEX, 'abc');
  const p = r.findNext(r.conn);
  r.closeBar();
  await r.block(0, 'abc');
  await r.block(1, 'abc');
  await p;
  assert.deepEqual(r.state(), { q: null, hits: [], idx: -1, count: '' }, '关了之后：什么都没留下');
  assert.deepEqual(r.jumps, []);
  assert.equal(r.paints.length, 0);
});

test('十六进制搜索：扫描还在途时关掉搜索栏再打开，输入框里还是那个词——回车一次就出结果', async () => {
  const r = hexRig(HEX, 'abc');
  const p = r.findNext(r.conn);
  r.closeBar();                                    // 扫描没完就关了搜索栏
  const again = r.findNext(r.conn);                // 重开、回车
  assert.equal(r.chunks.length, 2, '关栏作废了在途的那趟：这一下重新搜，没有去接它');
  await r.block(1, 'abc...abc');                   // 新的那趟先走完
  await r.block(2, 'abc');
  await again;
  assert.deepEqual(r.state(), { q: 'abc', hits: [0, 6, HEX_CHUNK], idx: 0, count: '1/3' }, '一次回车就出结果');
  await r.block(0, '........');                    // 关栏之前那一趟迟到了
  await r.block(3, '........');
  await p;
  assert.deepEqual(r.state(), { q: 'abc', hits: [0, 6, HEX_CHUNK], idx: 0, count: '1/3' }, '迟到的没动界面');
  assert.deepEqual(r.jumps, [0]);
});

test('十六进制搜索：「全部」同样——扫描在途时关栏再打开，一次就出结果并跳到第一处', async () => {
  const r = hexRig(HEX, 'abc');
  const p = r.findAll(r.conn);
  r.closeBar();
  const again = r.findAll(r.conn);
  assert.equal(r.chunks.length, 2, '没有去接已作废的那趟');
  await r.block(1, '..abc');
  await r.block(2, '..abc');
  await again;
  assert.deepEqual(r.state(), { q: 'abc', hits: [2, HEX_CHUNK + 2], idx: -1, count: '2 处' });
  assert.deepEqual(r.jumps, [2]);
  await r.block(0, '.....');
  await r.block(3, '.....');
  await p;
  assert.equal(r.state().count, '2 处', '迟到的没动界面');
  assert.deepEqual(r.jumps, [2]);
});

test('十六进制搜索：标签页关了之后在途的那一趟回来——不动界面', async () => {
  const r = hexRig(HEX, 'abc');
  const p = r.findNext(r.conn);
  r.ac.abort();                                    // 宿主销毁
  await r.block(0, 'abc');
  await r.block(1, 'abc');
  await p;
  assert.deepEqual(r.state(), { q: null, hits: [], idx: -1, count: '' });
});

test('十六进制搜索：「全部」同样认这一趟；小文件（整份在内存里）照常', async () => {
  const r = hexRig(HEX, 'abc');
  const old = r.findAll(r.conn);
  r.type('xyz');
  const cur = r.findAll(r.conn);
  await r.block(1, '..xyz');
  await r.block(2, '..xyz');
  await cur;
  assert.deepEqual(r.state(), { q: 'xyz', hits: [2, HEX_CHUNK + 2], idx: -1, count: '2 处' });
  await r.block(0, 'abc');
  await r.block(3, 'abc');
  await old;
  assert.equal(r.state().q, 'xyz');
  assert.deepEqual(r.state().hits, [2, HEX_CHUNK + 2], '迟到的（它的命中在 0 和整块处）没把结果盖掉');
  const small = hexRig(HEX, 'ab');
  small.conn.bytes = enc('zzabzzab');
  await small.findNext(small.conn);
  assert.deepEqual(small.state().hits, [2, 6]);
  assert.equal(small.chunks.length, 0, '整份在内存里：不拉块');
});

// ==================== 转到定义 / 查找引用 ====================

function navRig(src, file) {
  const fx = fakeFetch();
  const defs = [];                                 // 每一趟「查定义」都挂起，测试决定谁先回来
  let path = file === undefined ? 'D:/w/a.c' : file;   // 编辑器里这一份文件的路径（'' = 未命名）
  const banners = [], panels = [], cands = [], jumps = [];
  const mkEl = (tag, text) => ({ tag, style: {}, className: '', textContent: text || '', children: [],
    appendChild(c) { this.children.push(c); }, addEventListener() {} });
  const editor = (word) => ({ word, getModel: () => ({}), getPosition: () => ({ word, lineNumber: 1, column: 1 }) });
  const candsOf = (paths) => paths.map((path) => ({ path, line: 20, rel: path.split('/').pop(), kind: 'func' }));
  const indexed = src.match(/^  function _navIndexedPath\(file\) \{.*$/m);   // 单行函数
  const api = run(decl(src, /^  const _navQueryReq = guard\(\);.*$/m) + '\n' + (indexed ? indexed[0] + '\n' : '') +
    cut(src, '  async function gotoDefinition(editor) {', '\n  }\n') + '\n' +
    cut(src, '  async function findReferences(ed) {', '\n  }\n'), {
    guard,
    queryDefinition: (model, pos) => new Promise((resolve, reject) => { defs.push({ word: pos.word, resolve, reject }); }),
    showBanner: (...a) => banners.push(a),
    _showCandidates: (j, ed) => cands.push(j.symbol),
    _jumpOpen: (ed, path, opts) => { jumps.push([path, opts.line]); },
    monacoWordAt: (model, pos) => pos.word,
    modelFilePath: () => path,
    fetch: fx.fetch,
    _closeCands: () => { panels.length = 0; },
    _h: mkEl,
    document: { createElement: mkEl, getElementById: () => null,
      body: { appendChild: (ov) => { panels.push(ov); } } },
  }, 'return { gotoDefinition, findReferences };');
  const defOk = async (i, symbol, cands, auto) => {
    const list = typeof cands === 'string' ? candsOf([cands]) : candsOf(cands);
    defs[i].resolve({ symbol, auto: !!auto, candidates: list.map((c, k) => Object.assign(c, { line: k ? 21 : 20 })) });
    await tick(); await tick();
  };
  return { ...api, fx, defs, jumps, banners, cands, panels, editor, defOk,
    setFile: (f) => { path = f; },
    refs: (word) => api.findReferences(editor(word)),
    refTitle: () => (panels.length ? panels[panels.length - 1].children[0].children[0].textContent : null) };
}
const REF = (rel, line) => ({ ok: true, items: [{ rel, line, path: 'D:/w/' + rel }] });

test('转到定义：连着按两次，先查的后到——编辑器停在第二次那个符号的定义上', async () => {
  const r = navRig(NAV);
  const slow = r.gotoDefinition(r.editor('aaa'));
  const fast = r.gotoDefinition(r.editor('bbb'));
  await r.defOk(1, 'bbb', 'D:/w/b.c', true);
  await fast;
  assert.deepEqual(r.jumps, [['D:/w/b.c', 20]]);
  await r.defOk(0, 'aaa', 'D:/w/a.c', true);
  await slow;
  assert.deepEqual(r.jumps, [['D:/w/b.c', 20]], '先查的那趟迟到：没把编辑器带走');
});

test('转到定义：后查的是多个候选——面板留的是后查的；迟到的那个不另弹面板', async () => {
  const r = navRig(NAV);
  const slow = r.gotoDefinition(r.editor('aaa'));
  const fast = r.gotoDefinition(r.editor('bbb'));
  await r.defOk(1, 'bbb', ['D:/w/b1.c', 'D:/w/b2.c']);
  await fast;
  await r.defOk(0, 'aaa', ['D:/w/a1.c', 'D:/w/a2.c']);
  await slow;
  assert.deepEqual(r.cands, ['bbb'], '只给后查的那个弹了候选面板');
  assert.deepEqual(r.jumps, []);
});

test('转到定义：迟到的「没找到」不再弹提示', async () => {
  const r = navRig(NAV);
  const slow = r.gotoDefinition(r.editor('aaa'));
  const fast = r.gotoDefinition(r.editor('bbb'));
  r.defs[0].resolve(null);
  await tick(); await tick();
  await slow;
  assert.equal(r.banners.length, 0, '过期的那趟：不弹「未找到定义」');
  await r.defOk(1, 'bbb', 'D:/w/b.c', true);
  await fast;
  assert.deepEqual(r.jumps, [['D:/w/b.c', 20]]);
  const alone = navRig(NAV);
  const p = alone.gotoDefinition(alone.editor('zzz'));
  alone.defs[0].resolve(null);
  await p;
  assert.equal(alone.banners.length, 1, '没人取代它的时候：照常提示');
  assert.match(alone.banners[0][0], /未找到定义/);
});

test('转到定义 / 查找引用：文件不在本地磁盘上（未命名、网络路径）——如实说查不了，不报「没有索引」', async () => {
  const draft = navRig(NAV, '');                     // 未命名的新文件
  assert.deepEqual(await settle(draft.gotoDefinition(draft.editor('aaa'))).then((x) => ({ done: x.done })),
    { done: true }, '当场就给了话，没有去查');
  assert.deepEqual(draft.banners.map((b) => b[0]), ['当前文件不在本地磁盘上（未命名或网络路径），查不了定义']);
  assert.equal(draft.defs.length, 0, '没有去查');
  await draft.refs('aaa');
  assert.match(draft.banners[1][0], /查不了引用/);
  assert.equal(draft.fx.queue.length, 0, '查引用的请求也没发');

  const unc = navRig(NAV, '\\\\server\\share\\a.c');   // 网络路径：索引查不了
  await unc.gotoDefinition(unc.editor('aaa'));
  assert.match(unc.banners[0][0], /查不了定义/);

  // 不占凭据：另一趟在途的查询不被它作废
  const mixed = navRig(NAV);
  const inflight = mixed.gotoDefinition(mixed.editor('bbb'));
  mixed.setFile('');                                // 用户切到一个未命名的编辑器，也按了 F12
  await mixed.gotoDefinition(mixed.editor('zzz'));
  assert.equal(mixed.banners.length, 1);
  await mixed.defOk(0, 'bbb', 'D:/w/b.c', true);
  await inflight;
  assert.deepEqual(mixed.jumps, [['D:/w/b.c', 20]], '在途的那趟照常跳过去');
});

test('对照（变异）：文件不在盘上也去查——未命名的文件里按 F12，报的是「没有索引、去建索引」', async () => {
  const src = mutant(mutant(NAV,
    "    if (!_navIndexedPath(modelFilePath(model))) {\n      showBanner('当前文件不在本地磁盘上（未命名或网络路径），查不了定义', 3200); return;\n    }\n", ''),
    "    if (!file) { showBanner('当前文件不在本地磁盘上（未命名或网络路径），查不了引用', 3200); return; }\n", '');
  const draft = navRig(src, '');
  const p = draft.gotoDefinition(draft.editor('aaa'));
  assert.equal(draft.defs.length, 1, '变异体：照样去查了');
  draft.defs[0].resolve(null);
  await p;
  assert.match(draft.banners[0][0], /未找到定义（无索引/, '变异体：把用户指去建索引——建了也没用');
  draft.refs('aaa');                                 // 变异体会发请求：不等它，只看有没有提示
  await tick(); await tick();
  assert.equal(draft.banners.length, 1, '变异体：查引用一点反应没有');
});

test('查找引用：连着查两个词，先查的后到——面板留的是后查的那个', async () => {
  const r = navRig(NAV);
  const slow = r.refs('xxx');
  const fast = r.refs('yyy');
  await r.fx.reply(1, REF('y.c', 5));
  await fast;
  assert.equal(r.refTitle(), '「yyy」的引用 1 处（定义行已排除）');
  await r.fx.reply(0, REF('x.c', 9));
  await slow;
  assert.equal(r.refTitle(), '「yyy」的引用 1 处（定义行已排除）', '先查的那趟迟到：没把面板换掉');
});

test('查找引用：迟到的失败不弹横幅；没人取代它的时候照常提示', async () => {
  const r = navRig(NAV);
  const slow = r.refs('xxx');
  const fast = r.refs('yyy');
  await r.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.equal(r.banners.length, 0, '过期的那趟：不弹「引用查询失败」');
  await r.fx.reply(1, REF('y.c', 5));
  await fast;
  assert.equal(r.refTitle(), '「yyy」的引用 1 处（定义行已排除）');
  const alone = navRig(NAV);
  const p = alone.refs('zzz');
  await alone.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(alone.banners.length, 1);
});

test('查找引用：词太短、文件不在盘上——不发请求', () => {
  const r = navRig(NAV);
  r.refs('x');
  assert.equal(r.fx.queue.length, 0);
});

// ==================== 对照（变异）：把某一道保护拆掉，坏结果必须发生 ====================

const CLOSE_BIND = "m.querySelector('#openModeClose').onclick = () => finish(null);";
const RUN_SHARE = "  if (old && old.q === q && _hxFindReq(conn).live(old.mine)) return old;";
const RUN_SHARE_BLIND = "  if (old && old.q === q) return old;";   // 接在途的那趟时不看它还作不作数
const RUN_LIVE_NEXT = '    if (!_hxFindReq(conn).live(run.mine)) return;\n    if (hits.failed) { conn.findCount.textContent = \'搜索失败\'; return; }\n    if (!switched || conn._findQ !== q) {';
const RUN_LIVE_ALL = '  if (!_hxFindReq(conn).live(run.mine)) return;\n  if (hits.failed) { conn.findCount.textContent = \'搜索失败\'; return; }\n  conn.findHits = hits;';
const BAR_REVOKE = "conn.findCount.textContent = ''; _hxFindReq(conn).revoke(); _hxRenderRows(";
const HOST_SIGNAL = 'conn._findReq = guard(tabSignal(conn))';
const KEEP_POS = '    if (!switched || conn._findQ !== q) {';
const NAV_LIVE = 'if (!_navQueryReq.live(mine)) return;';

test('对照（变异）：关闭键不给这一趟绑收尾——第二次打开之后点它，这一趟没有下文', async () => {
  const r = dialogRig(mutant(EDITOR, CLOSE_BIND, ''));
  const first = r.open('D:/w/a.bin', 10, true, 'binary');
  r.btns['#openModeEdit'].onclick();
  assert.equal(await first, 'edit', '选打开方式的那三个按钮照常');
  const second = r.open('D:/w/b.bin', 10, true, 'binary');
  assert.equal(r.btns['#openModeClose'], undefined, '变异体：这一趟没人向关闭键要过收尾');
  assert.deepEqual(await settle(second), { done: false }, '变异体：这一趟永远等不到');
});

test('对照（变异）：打开方式弹窗重入不管前一趟——它的按钮被改绑，前一趟永远没有人收尾', async () => {
  const r = dialogRig(mutant(EDITOR, "    if (m && m.classList.contains('show')) m._openModeFinish(null);\n", ''));
  const first = r.open('D:/w/a.bin', 10, true, 'binary');
  const second = r.open('D:/w/b.bin', 10, true, 'binary');
  r.btns['#openModeClose'].onclick();                  // 用户点了关闭键：结束的是后一趟
  assert.equal(await second, null);
  assert.deepEqual(await settle(first), { done: false }, '变异体：前一趟还悬着，调用方一直等在这里');
});

test('对照（变异）：打开方式弹窗不认 Esc——键盘用户关不掉', async () => {
  const r = dialogRig(mutant(EDITOR, "    document.addEventListener('keydown', onKey, true);\n", ''));
  const p = r.open('D:/w/a.bin', 10, true, 'binary');
  r.esc('Escape');
  assert.deepEqual(await settle(p), { done: false }, '变异体：按了 Esc 还开着');
  r.btns['#openModeClose'].onclick();
  await p;
});

test('十六进制搜索：大文件搜到一半有一块拉不下来——这一趟以「搜索失败」收场，不冒没人接的异常', async () => {
  const r = hexRig(HEX, 'abc');
  const p = r.findNext(r.conn);
  await r.failBlock(0, new Error('读文件失败'));
  const how = await settle(p);
  assert.equal(how.done && how.e, undefined, '这一趟正常收场（没有往外抛）');
  assert.equal(r.state().count, '搜索失败', '计数栏如实写失败，不停在旧值');
  assert.deepEqual(r.state().hits, [], '没有把半截结果当成这次的');
  const retry = r.findNext(r.conn);                   // 再按回车：重新搜一遍
  assert.equal(r.chunks.length, 2, '失败之后可以重试');
  await r.block(1, '.abc.');
  await r.block(2, '');                               // 第二块没有命中
  assert.equal(await settle(retry).then((x) => x.e), undefined);
  assert.deepEqual(r.state(), { q: 'abc', hits: [1], idx: 0, count: '1/1' }, '重试成功：结果落地');

  const all = hexRig(HEX, 'abc');
  const q = all.findAll(all.conn);                    // 「全部」那一条路同样
  await all.failBlock(0, new Error('读文件失败'));
  assert.equal(await settle(q).then((x) => x.e), undefined);
  assert.equal(all.state().count, '搜索失败');
  assert.equal(all.jumps.length, 0, '没有可跳的命中');
});

test('对照（变异）：十六进制搜索失败照样往外抛——按键处理里不接，冒成没人接的异常', async () => {
  const r = hexRig(mutant(HEX, '    hits: _hxSearchAll(conn, pat).catch(() => ({ failed: true })) };',
                         '    hits: _hxSearchAll(conn, pat) };'), 'abc');
  const p = r.findNext(r.conn);
  const how = settle(p);                              // 先接住它——变异体里这一趟是要往外抛的
  await r.failBlock(0, new Error('读文件失败'));
  assert.match(String((await how).e), /读文件失败/, '变异体：异常冒到了调用方');
  assert.equal(r.state().count, '', '变异体：计数栏停在旧值，用户不知道搜索没成');
});

test('对照（变异）：搜索不认「换了词」——先发的那趟回来把结果换成旧的', async () => {
  const r = hexRig(mutant(HEX, RUN_LIVE_NEXT, '    if (!switched || conn._findQ !== q) {'), 'abc');
  const old = r.findNext(r.conn);
  r.type('xyz');
  const cur = r.findNext(r.conn);
  await r.block(1, 'xxxyzxx');
  await r.block(2, '........');
  await cur;
  await r.block(0, 'abc...abc');
  await r.block(3, '........');
  await old;
  assert.equal(r.state().q, 'abc', '变异体：查询词被换回旧的');
  assert.deepEqual(r.state().hits, [0, 6], '变异体：结果是先发那趟的');
});

test('对照（变异）：「全部」不认「换了词」——同样被换成旧的', async () => {
  const r = hexRig(mutant(HEX, RUN_LIVE_ALL, '  conn.findHits = hits;'), 'abc');
  const old = r.findAll(r.conn);
  r.type('xyz');
  const cur = r.findAll(r.conn);
  await r.block(1, '..xyz');
  await r.block(2, '..xyz');
  await cur;
  await r.block(0, 'abc');
  await r.block(3, 'abc');
  await old;
  assert.deepEqual(r.state().hits, [0, HEX_CHUNK], '变异体：结果是先发那趟的');
});

test('对照（变异）：同一个词的搜索不共用——连按两下把文件扫了两遍', async () => {
  const r = hexRig(mutant(HEX, RUN_SHARE, ''), 'ab');
  const p1 = r.findNext(r.conn);
  const p2 = r.findNext(r.conn);
  assert.equal(r.chunks.length, 2, '变异体：又从头拉了一遍');
  await r.block(0, '..ab..ab');
  await r.block(1, '..ab');
  await r.block(2, '..ab..ab');
  await r.block(3, '..ab');
  await Promise.all([p1, p2]);
});

test('对照（变异）：接上在途的搜索时不看它的凭据还作不作数——关栏重开后回车接到一趟已作废的，白按', async () => {
  const r = hexRig(mutant(HEX, RUN_SHARE, RUN_SHARE_BLIND), 'abc');
  const p = r.findNext(r.conn);
  r.closeBar();
  const again = r.findNext(r.conn);
  assert.equal(r.chunks.length, 1, '变异体：这一下接回了已作废的那趟，没有重新搜');
  await r.block(0, 'abc...abc');
  await r.block(1, 'abc');
  await Promise.all([p, again]);
  assert.deepEqual(r.state(), { q: null, hits: [], idx: -1, count: '' }, '变异体：回车没反应，界面什么都没有');
  assert.deepEqual(r.jumps, []);
});

test('对照（变异）：关搜索栏不作废——关了之后在途的那趟回来照样写结果', async () => {
  const r = hexRig(mutant(HEX, BAR_REVOKE, "conn.findCount.textContent = ''; _hxRenderRows("), 'abc');
  const p = r.findNext(r.conn);
  r.closeBar();
  await r.block(0, 'abc');
  await r.block(1, 'abc');
  await p;
  assert.deepEqual(r.state().hits, [0, HEX_CHUNK], '变异体：关了搜索栏，结果还是写进来了');
});

test('对照（变异）：搜索的凭据不绑标签页的销毁信号——标签页关了之后回来照样写', async () => {
  const r = hexRig(mutant(HEX, HOST_SIGNAL, 'conn._findReq = guard()'), 'abc');
  const p = r.findNext(r.conn);
  r.ac.abort();
  await r.block(0, 'abc');
  await r.block(1, 'abc');
  await p;
  assert.equal(r.state().count, '1/2', '变异体：宿主都没了，界面还是被写了');
});

test('对照（变异）：共用一趟的后一下照旧落地——连按两下停在第一处，第二下白按', async () => {
  const r = hexRig(mutant(HEX, KEEP_POS, '    if (true) {'), 'ab');
  const p1 = r.findNext(r.conn);
  const p2 = r.findNext(r.conn);
  await r.block(0, '..ab..ab');
  await r.block(1, '..ab');
  await Promise.all([p1, p2]);
  assert.equal(r.state().idx, 0, '变异体：第二下把位置重置回了第一处');
});

test('对照（变异）：转到定义不认过期——先查的那趟迟到，把编辑器带走了', async () => {
  const r = navRig(mutantNth(NAV, NAV_LIVE, '', 0));
  const slow = r.gotoDefinition(r.editor('aaa'));
  const fast = r.gotoDefinition(r.editor('bbb'));
  await r.defOk(1, 'bbb', 'D:/w/b.c', true);
  await fast;
  await r.defOk(0, 'aaa', 'D:/w/a.c', true);
  await slow;
  assert.deepEqual(r.jumps, [['D:/w/b.c', 20], ['D:/w/a.c', 20]], '变异体：先查的符号把编辑器带走了');
});

test('对照（变异）：转到定义迟到的「没找到」照样弹提示', async () => {
  const r = navRig(mutantNth(NAV, NAV_LIVE, '', 0));
  const slow = r.gotoDefinition(r.editor('aaa'));
  const fast = r.gotoDefinition(r.editor('bbb'));
  r.defs[0].resolve(null);
  await tick(); await tick();
  await slow;
  assert.equal(r.banners.length, 1, '变异体：后一次查询还没回来就先弹了「未找到定义」');
  r.defs[1].resolve(null);
  await fast;
});

test('对照（变异）：查找引用不认过期——先查的那趟迟到，把面板换成了旧词的', async () => {
  const r = navRig(mutantNth(NAV, NAV_LIVE, '', 2));
  const slow = r.refs('xxx');
  const fast = r.refs('yyy');
  await r.fx.reply(1, REF('y.c', 5));
  await fast;
  await r.fx.reply(0, REF('x.c', 9));
  await slow;
  assert.equal(r.refTitle(), '「xxx」的引用 1 处（定义行已排除）', '变异体：面板被换成先查的那个词');
});

test('对照（变异）：查找引用迟到的失败照样弹横幅', async () => {
  const r = navRig(mutantNth(NAV, NAV_LIVE, '', 1));
  const slow = r.refs('xxx');
  const fast = r.refs('yyy');
  await r.fx.fail(0, new Error('网络断了'));
  await slow;
  assert.equal(r.banners.length, 1, '变异体：被取代的那趟的失败弹了横幅');
  await r.fx.reply(1, REF('y.c', 5));
  await fast;
});

test('接线：关搜索栏那一处作废在途的搜索；凭据建在连接上、绑销毁信号；两个导航入口共用一个凭据', () => {
  assert.ok(HEX.includes("else if (act === 'findCancel') { conn.findBar.style.display = 'none'; conn.findHits = []; conn._findQ = null; conn.findCount.textContent = ''; _hxFindReq(conn).revoke();"));
  assert.ok(HEX.includes("import { _initTabDrag, extendTabKind, switchTab, tabClose, tabDispose, tabSignal } from '../core/tabs.js';"));
  assert.equal(NAV.split(NAV_LIVE).length - 1, 3, '转到定义一处、查找引用的成功与失败各一处');
  assert.equal(NAV.split('_navQueryReq.claim()').length - 1, 2);
  assert.ok(EDITOR.includes("    m.querySelector('#openModeClose').onclick = () => finish(null);\n    m.querySelector('#openModeEdit').onclick = () => finish('edit');"),
    '关闭键与三个打开方式按钮并排，每次打开都绑');
});
