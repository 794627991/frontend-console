// 会话流的宿主在帧到达时交给会话页的那几笔（harness/flow/convhost.js 的 createMainSide）：工具的起跑与收尾、回合的收尾、
// 会话结束或被打断时的收场；快照里带着的派生账、往前取到的一页只并新来的；档案整份换过之后重新对「谁已经结束」。
// 连着四处：实况那份「谁已经结束」的登记（harness/flow/agtlive.js）与 React 的子代理条目读它（items.jsx）；点「停止」的
// 本地收尾不往新画法的消息区放东西（harness/chatctl.js 的 stopGen）；注册表同步完给目录的回放档补代理号、告诉视图
// 档案换了（harness/registry.js）；回合收尾收掉在跑的子代理之后也告诉（harness/panel.js 的 _hgAgentsSweep）。
//
// 宿主里碰界面的依赖换成替身，只记调用；stopGen 与注册表同步从源码里切出来真跑。每条带变异对照。
// 只依赖 Node 内置模块与工程自己的依赖（vendor 的 React、工具链的转译器），不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { install } from './helpers/fake-dom.mjs';
import { cut, mutant, readWeb, run } from './helpers/async-rig.mjs';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

stubWeb('core/util.js', 'export const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;")\n'
  + '  .replace(/>/g, "&gt;").replace(/"/g, "&quot;");\nexport const showBanner = () => {};\n');
stubWeb('harness/fx.js', 'export const _hgCtxKey = (sid) => "ctx:" + sid;\nexport const setBusy = () => {};\n');
stubWeb('harness/agentslot.js', [
  'export const lived = [];',
  'export let sink = null;',
  'export function setAgentLiveSink(fn) { sink = fn; }',
  'export function agentLiveTo(pid, txt) { lived.push([pid, txt]); return true; }',
].join('\n'));
stubWeb('harness/v4paint.js', 'export function paintUsage() {}\nexport function paintSessionState() {}\n');
// 子代理条目要的几个：Markdown 与图标在这里用不上，给空的
stubWeb('harness/ask-md.js', 'export const _codeLazyEnhance = () => {};\nexport const codeBlockEnhance = () => {};\n'
  + 'export const copyText = () => Promise.resolve(true);\nexport const attChipsHtml = () => "";\nexport const renderMd = (s) => s;\n'
  + 'export const mdBlockStarts = () => [];\n');

install();
const render = await serverRenderer();
const { createElement } = await import('react');
const { createMainSide } = await web('harness/flow/convhost.js');
const { convModel } = await web('harness/flow/convmodel.js');
const { agentLive } = await web('harness/flow/agtlive.js');
const { FlowCtx } = await web('harness/flow/bits.js');
const { AgentRow } = await web('harness/flow/items.js');
const { agentStatus, quietKey } = await web('harness/flow/toolmeta.js');
const { viewMem, histOpen, segOpen } = await web('harness/flow/viewmem.js');
const { turnNode } = await web('harness/flow/reading.js');
const { addReplay, todoRowAt, todosOf } = await web('harness/flow/ledger.js');
const esbuild = await (await import(pathToFileURL(path.join(projectRoot, 'tools', 'web-build', 'esbuild.mjs')).href)).loadEsbuild(projectRoot);

const T0 = 1790000000000;
const read = (rel) => readWeb(rel).replace(/\r\n/g, '\n');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutantOf(rel, from, to) {
  const bad = mutant(read(rel), from, to);
  return loadSource(bad + '\n// ' + Math.random() + '\n', rel);
}

/** 同上，改的是 JSX 源：改坏之后走产品用的那个转译器（与 tools/web-build/build.mjs 同一个取法、同一组参数）。 */
async function mutantJsx(rel, from, to) {
  const bad = mutant(read(rel), from, to);
  const { code } = await esbuild.transform(bad, { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8',
    sourcefile: path.basename(rel) });
  return loadSource(code + '\n// ' + Math.random() + '\n', rel.replace(/\.jsx$/, '.js'));
}

/** 一个会话流的宿主：store 是假的（只记订阅），hooks 只记谁被调、带的是什么。make 给了就用它建宿主（变异对照）。 */
function host(t, hooksOver, make) {
  const listeners = [];
  const rows = [{ rowId: 1, turnId: 't1', kind: 'turn_header', state: 'success', startedAt: T0, endedAt: T0 + 4000, at: T0 },
    { rowId: 2, turnId: 't1', kind: 'user_input', text: '问', files: [], images: 0, at: T0 },
    { rowId: 3, turnId: 't1', kind: 'assistant_text', text: '答', model: 'm', at: T0 + 3000 }];
  const store = {
    snap: { rows, state: { busy: true }, seq: 0, epoch: 'e1' }, sid: 'sid1',
    subscribe(fn) { listeners.push(fn); return () => { const i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1); }; },
    push(ev) { for (const fn of listeners.slice()) fn(ev); },
  };
  const model = convModel(store, { quiet: true, now: () => T0 });
  const got = { opened: [], closed: [], turns: [], aborts: [], replays: [], todos: [], todoRow: null, settled: 0, watch: [], table: {} };
  const hooks = Object.assign({
    toolOpened: (row) => got.opened.push(row.tid),
    toolClosed: (row) => got.closed.push([row.tid, row.status]),
    turnEnd: (row, all) => got.turns.push([row.turnId, row.state, all === store.snap.rows]),
    turnAbort: (row) => got.aborts.push(row.mkind),
    replay: (list, added) => got.replays.push([list.map((r) => r.rowId), added]),
    agentSettled: () => { got.settled++; return got.table; },
    watchFiles: (fn) => { got.watch.push(fn); return () => { got.watch.push('off'); }; },
    todoList: (list, rowId) => { got.todos.push(list); got.todoRow = rowId; },
    agentRunning: () => {}, agentFinal: () => {},
  }, hooksOver || {});
  const ac = new AbortController();
  const agents = agentLive();
  const side = (make || createMainSide)({ store, model, hooks, signal: ac.signal, agents });
  t.after(() => { side.close(); model.dispose(); ac.abort(); });
  return { store, got, agents, side };
}
const append = (row) => ({ op: 'row.appended', row });
const upsert = (row) => ({ op: 'row.upserted', row });

test('增量里该交出去的：工具起跑与收尾、回合收尾（连同这一刻的全量行）、会话结束或被打断的收场；别的帧不交', async (t) => {
  const h = host(t);
  h.store.push({ kind: 'deltas', deltas: [
    append({ rowId: 4, kind: 'tool_call', tid: 'c1', tool: 'Bash', status: 'running', input: { command: 'ls' } }),
    upsert({ rowId: 4, kind: 'tool_call', tid: 'c1', tool: 'Bash', status: 'running', input: { command: 'ls', x: 1 } }),
    upsert({ rowId: 4, kind: 'tool_call', tid: 'c1', tool: 'Bash', status: 'error', output: '炸' }),
    append({ rowId: 5, kind: 'marker', mkind: 'model_switched', text: 'm2' }),
    append({ rowId: 6, kind: 'tool_call', tid: 'c2', tool: 'TodoWrite', status: 'success', input: { todos: [{ content: '一件事', status: 'pending' }] } }),
    upsert({ rowId: 6, kind: 'marker', mkind: 'interrupted', text: '' }),
    append({ rowId: 7, kind: 'turn_header', turnId: 't2', state: 'running' }),
    { op: 'row.delta', rowId: 8, text: '逐字' },
    { op: 'row.removed', rowId: 3 },
    append({ rowId: 8, kind: 'assistant_text', text: '答', model: 'm' }),
    upsert({ rowId: 7, kind: 'turn_header', turnId: 't2', state: 'success', endedAt: T0 + 9000 }),
    append({ rowId: 9, kind: 'marker', mkind: 'exit', text: '' }),
    append({ rowId: 10, kind: 'marker', mkind: 'interrupted', text: '已中断' }),
  ] });
  assert.deepEqual([h.got.opened, h.got.closed, h.got.turns, h.got.aborts, h.got.todos, h.got.todoRow, h.got.settled],
    [['c1'], [['c1', 'error']], [['t2', 'success', true]], ['exit', 'interrupted'],
     [[{ content: '一件事', status: 'pending' }]], 6, 2],
    '起跑交一次（整行重发的仍是在跑，不重交）、收尾交一次；AI 更新的待办清单连同那一行的行号交出去；切模型的痕迹与不是新来的痕迹不交；结束、被打断各收一次场');
  // 对照：待办清单不交——实时回合里 AI 改了清单，待办区还是旧的
  const noTodo = await mutantOf('harness/flow/convhost.js',
    "      if (row.tool === 'TodoWrite' && row.input && Array.isArray(row.input.todos)) callHook(o.hooks.todoList, row.input.todos, row.rowId);\n", '');
  const b = host(t, {}, noTodo.createMainSide);
  b.store.push({ kind: 'deltas', deltas: [append({ rowId: 6, kind: 'tool_call', tid: 'c2', tool: 'TodoWrite', status: 'success', input: { todos: [] } })] });
  assert.deepEqual(b.got.todos, [], '变异体：待办清单没交出去');
  // 对照：清单交了但没带行号——点待办行跳不回那一行
  const noRow = await mutantOf('harness/flow/convhost.js',
    'callHook(o.hooks.todoList, row.input.todos, row.rowId);', 'callHook(o.hooks.todoList, row.input.todos);');
  const c = host(t, {}, noRow.createMainSide);
  c.store.push({ kind: 'deltas', deltas: [append({ rowId: 6, kind: 'tool_call', tid: 'c2', tool: 'TodoWrite', status: 'success', input: { todos: [] } })] });
  assert.ok(c.got.todoRow == null, '变异体：行号没交出去');
  // 对照：收场不交——会话被打断了，没人收，还在跑的子代理行照旧在转
  const noAbort = await mutantOf('harness/flow/convhost.js', '      callHook(o.hooks.turnAbort, row);\n', '');
  const a = host(t, {}, noAbort.createMainSide);
  a.got.table = { agent0001: 'failed' };
  a.store.push({ kind: 'deltas', deltas: [append({ rowId: 9, kind: 'marker', mkind: 'interrupted', text: '' })] });
  assert.deepEqual(a.got.aborts, [], '变异体：收场没交出去——没人通知会话页提问卡失效、子代理收尾、忙闲落定');
});

test('钩子抛错不拖垮这一层：这一笔丢了，同一批里后面的照交，错报到控制台', async (t) => {
  const errors = [];
  const real = console.error;
  console.error = (...a) => { errors.push(a.map(String).join(' ')); };
  t.after(() => { console.error = real; });
  const h = host(t, { toolOpened: () => { throw new Error('记账炸了'); } });
  h.store.push({ kind: 'deltas', deltas: [
    append({ rowId: 4, kind: 'tool_call', tid: 'c1', tool: 'Bash', status: 'running' }),
    upsert({ rowId: 4, kind: 'tool_call', tid: 'c1', tool: 'Bash', status: 'success' }),
  ] });
  assert.deepEqual([h.got.closed, errors.length, errors[0].includes('记账炸了')], [[['c1', 'success']], 1, true]);
});

test('快照里带着的派生账整份换；往前取到的一页只并新来的那几行；换了一份快照之后重新认第一行', async (t) => {
  const h = host(t);
  h.store.push({ kind: 'snapshot', snap: h.store.snap });
  assert.deepEqual(h.got.replays, [[[1, 2, 3], false]], '快照：全量行，整份换');
  const page = (rows) => { h.store.snap.rows = rows.concat(h.store.snap.rows); h.store.push({ kind: 'older', snap: h.store.snap }); };
  page([{ rowId: -2 }, { rowId: -1 }]);
  page([{ rowId: -4 }, { rowId: -3 }]);
  h.store.push({ kind: 'older', snap: h.store.snap });           // 这一趟没取到：什么都不并
  assert.deepEqual(h.got.replays.slice(1), [[[-2, -1], true], [[-4, -3], true]], '取页：只给接在最前面的新行，按行序');
  h.store.snap = { rows: [{ rowId: 50 }, { rowId: 51 }], state: {} };
  h.store.push({ kind: 'snapshot', snap: h.store.snap });
  h.store.snap.rows = [{ rowId: 40 }].concat(h.store.snap.rows);
  h.store.push({ kind: 'older', snap: h.store.snap });
  assert.deepEqual(h.got.replays.slice(3), [[[50, 51], false], [[40], true]], '换了一份快照：第一行重新认');
  // 对照：取页之后不记第一行——上一页又并了一遍
  const noEdge = await mutantOf('harness/flow/convhost.js', '      firstRow = added.length ? added[0].rowId : firstRow;\n', '');
  const a = host(t, {}, noEdge.createMainSide);
  a.store.push({ kind: 'snapshot', snap: a.store.snap });
  a.store.snap.rows = [{ rowId: -1 }].concat(a.store.snap.rows);
  a.store.push({ kind: 'older', snap: a.store.snap });
  a.store.snap.rows = [{ rowId: -2 }].concat(a.store.snap.rows);
  a.store.push({ kind: 'older', snap: a.store.snap });
  assert.deepEqual(a.got.replays.slice(1), [[[-1], true], [[-2, -1], true]], '变异体：上一页又并了一遍');
});

test('档案整份换过之后重新对「谁已经结束」：视图建的时候在注册表那边登记，快照到了、收场了、注册表说换过了都对一遍；拆的时候摘掉', async (t) => {
  const h = host(t);
  assert.deepEqual([h.got.watch.length, typeof h.got.watch[0], h.agents.settled('agent0001')], [1, 'function', ''], '建的时候登记；档案里没有结束的');
  h.got.table = { agent0001: 'failed' };
  h.got.watch[0]();                                              // 注册表同步完：档案换了
  assert.deepEqual([h.got.settled, h.agents.settled('agent0001')], [1, 'failed']);
  h.store.push({ kind: 'snapshot', snap: h.store.snap });
  assert.deepEqual([h.got.settled, h.agents.settled('agent0001')], [2, 'failed'], '快照到了再对一遍（切回一个子代理已经结束的会话）');
  h.got.table = {};                                              // 续派复活：表里没有了
  h.got.watch[0]();
  assert.equal(h.agents.settled('agent0001'), '', '从表里出去，行照投影走');
  h.side.close();
  assert.equal(h.got.watch[1], 'off', '拆的时候摘掉自己登记的那一个');
  // 对照：快照到了不对——切回来时投影里还说是运行中的行照旧在转
  const noSync = await mutantOf('harness/flow/convhost.js', '      syncSettled();\n      return;\n', '      return;\n');
  const a = host(t, {}, noSync.createMainSide);
  a.got.table = { agent0001: 'done' };
  a.store.push({ kind: 'snapshot', snap: a.store.snap });
  assert.deepEqual([a.got.settled, a.agents.settled('agent0001')], [0, ''], '变异体：档案说结束了，没人告诉视图');
});

test('实况那份登记：谁结束了按整份表换，变了才通知订着它的行；没结束的不在表里', () => {
  const live = agentLive();
  const told = [];
  let acts = 0;
  live.of('a1').subscribe(() => { acts++; });
  live.state('a1').subscribe(() => { told.push(live.settled('a1')); });
  live.settleAll({ a1: 'failed', a2: 'done' });
  assert.deepEqual([live.settled('a1'), live.settled('a2'), live.settled('a3'), told], ['failed', 'done', '', ['failed']]);
  live.settleAll({ a1: 'failed', a2: 'done' });
  assert.deepEqual([told.length, acts], [1, 0], '表没变：不通知（订实况的也没被打扰）');
  live.settleAll({ a2: 'done' });
  assert.deepEqual([live.settled('a1'), told], ['', ['failed', '']]);
  live.settleAll(null);
  assert.equal(live.settled('a2'), '');
  live.put('a1', '正在读文件');
  assert.deepEqual([told.length, acts], [2, 1], '实况变了只叫订实况的，订「结束了没有」的不动');
});

test('React 的子代理条目：投影里它还说是运行中、档案说它已经结束了——画成停（不转、写状态词）；档案表里没有了照投影走', async () => {
  let n = 0;
  const draw = (agents, item, Ctor) => render(createElement(FlowCtx.Provider, { value: {
    model: null, vm: viewMem('live-' + (++n)), agents, hooks: {}, signal: new AbortController().signal,
    still: true, sub: null, scrollEl: null, nav: null,
  } }, createElement(Ctor || AgentRow, { item })));
  const item = { type: 'agent', key: 'r4', running: true,
    row: { rowId: 4, kind: 'tool_call', tid: 'c1', tool: 'Task', status: 'success', input: { subagent_type: 'Explore', description: '去看看' }, output: '' },
    sub: { rowId: 5, kind: 'subagent', tid: 'c1', status: 'running', summary: '', childTopic: 'sub:abcdef123456' } };
  const live = agentLive();
  const running = draw(live, item);
  assert.ok(running.includes('class="fl-agent run"') && running.includes('<span class="fl-tstate"></span>'), '在跑：转着、不写状态词');
  live.settleAll({ abcdef123456: 'failed' });
  const failed = draw(live, item);
  assert.ok(failed.includes('class="fl-agent fail"') && /<span class="fl-tstate"[^>]*>失败<\/span>/.test(failed), '档案说结束了：停、写「失败」');
  live.settleAll({ abcdef123456: 'stopped' });
  assert.ok(/<span class="fl-tstate"[^>]*>已停止<\/span>/.test(draw(live, item)));
  live.settleAll({});
  assert.ok(draw(live, item).includes('class="fl-agent run"'), '续派复活：又照投影走');
  const doneRow = Object.assign({}, item, { sub: Object.assign({}, item.sub, { status: 'success' }) });
  assert.equal(agentStatus(doneRow, 'failed'), 'done', '投影里已经是终态的以投影为准');
  // 对照：条目不问档案
  const bad = await mutantJsx('harness/flow/items.jsx', '  const st = agentStatus(item, settled);\n', '  const st = agentStatus(item);\n');
  live.settleAll({ abcdef123456: 'failed' });
  assert.ok(draw(live, item, bad.AgentRow).includes('class="fl-agent run"'), '变异体：档案说结束了，行还在转');
});

test('点「停止」的本地收尾：消息区是会话流自己的——不放痕迹行、不定稿组；忙闲落定、子代理收尾、回合记账、窗格收起照做', async () => {
  const stopRig = (src) => {
    const calls = [];
    const name = (k) => () => { calls.push(k); };
    const stop = run(cut(src, '  async function stopGen() {', '\n  }\n'), {
      _HG: { sid: 's1', grp: null },
      setBusy: name('busy'), showBanner: name('banner'), askSweep: name('ask'),
      _hgAgentsSweep: name('sweep'), _hgTurnEnd: name('turn'), _subEnd: name('subEnd'),
      document: {
        dispatchEvent() {},
        querySelector: () => ({ insertAdjacentHTML: () => { calls.push('游离的行'); } }),
      },
      fetch: () => Promise.resolve({ json: async () => ({ ok: true }) }),
    }, 'return stopGen;');
    return { calls, go: () => stop() };
  };
  const src = read('harness/chatctl.js');
  const good = stopRig(src);
  await good.go();
  assert.deepEqual(good.calls, ['busy', 'banner', 'ask', 'sweep', 'turn', 'subEnd'], '收尾照做，消息区里不放东西');
  // 对照：收尾前往会话流的消息区里塞一行——挂到它下面成了一行游离文字
  const at = "      _HG._stopLocalAt = _HG._stopReqAt || Date.now();\n";
  const bad = stopRig(mutant(src, at,
    "      try { document.querySelector('[data-hg-flow]').insertAdjacentHTML('beforeend', '<div class=\"h-exit\">已停止</div>'); } catch (_) {}\n" + at));
  await bad.go();
  assert.equal(bad.calls[0], '游离的行', '变异体：往消息区里塞了');
  // 旧消息流的两个入口（痕迹行、定稿组）这个文件不再引、不再调
  assert.equal(/\brenderExit\s*\(/.test(src), false, '本地收尾不再画痕迹行');
  assert.equal(/\bgrpFinalize\s*\(/.test(src), false, '本地收尾不再定稿组');
  assert.equal(/import \{[^}]*\b(renderExit|grpFinalize|_hgTailAdopt)\b[^}]*\} from/.test(src), false, '不再引这两个入口');
});

test('注册表同步完：目录的回放档补上代理号（同类型、描述前 40 字相同的），告诉视图档案换了', async () => {
  const REG = read('harness/registry.js');
  const src = cut(REG, '  async function _hgRegSync(sid, opts) {', '\n  }\n')
    + '\n' + cut(REG, '  function _regRplBackfill(tm, ags) {', '\n  }\n')
    + '\n' + cut(REG, '  function setAgentFileSink(fn) {', '\n  }\n')
    + '\n' + cut(REG, '  function notifyAgentFiles() {', '\n  }\n') + '\nvar _fileSink = null;\n';
  const LONG = '去看看 a.py，再看一眼 b.py，顺便把 c.py 也过一遍，不急，然后收工';
  /** 目录里现成的回放档。第二条与注册表里那一条只有第 41 个字往后不同：描述只比前 40 个字，算同一条路。 */
  const mkList = () => [
    { type: 'Explore', desc: '去看看 a.py', doneAt: 1, replay: true },
    { type: 'Explore', desc: LONG + '！', doneAt: 2, replay: true },
    { type: 'Explore', desc: '在跑的', doneAt: 3, replay: true },
    { type: 'Explore', desc: '对不上的', doneAt: 4, replay: true },
    { type: 'Explore', desc: '早就有的', doneAt: 5, replay: true, agentId: 'agentzzzz9999' },
    { type: 'general-purpose', desc: '去看看 a.py', doneAt: 6, replay: true },
  ];
  /** 条目上的代理号带计数：被写了几回看得见。 */
  const counted = (item) => {
    let n = 0;
    const first = item.agentId || '';
    Object.defineProperty(item, 'agentId', { get: () => item._aid || '', set: (v) => { n++; item._aid = v; }, configurable: true });
    item._aid = first;
    return () => n;
  };
  /** 跑一遍注册表同步。code 给了就用它（变异对照）。 */
  const sync = async (list, code) => {
    const HG = { sid: 's1', agents: {}, tidMap: {}, aidKey: {}, dyn: { agentsRpl: list } };
    const calls = { paint: 0, told: 0 };
    const api = run(code || src, {
      _regFetchAgents: async () => ({ ok: true, tidMap: { toolu_1: 'agent0001', toolu_9: 'agent0001', toolu_2: 'agent0002', toolu_3: 'agent0003' }, agents: {
        agent0001: { status: 'done', type: 'Explore', desc: LONG + '。', doneAt: 5, agentId: 'agent0001', t0: 1 },
        agent0002: { status: 'running', type: 'Explore', desc: '在跑的', agentId: 'agent0002', t0: 9 },
        agent0003: { status: 'done', type: 'Explore', desc: '去看看 a.py', doneAt: 6, agentId: 'agent0003', t0: 1 } } }),
      _HG: HG,
      _hgRegToLocal: (e, sid) => ({ type: e.type, desc: e.desc, t0: e.t0 || 0, done: e.status !== 'running', err: e.status === 'err',
        stopped: e.status === 'stopped', taskId: e.agentId, agentId: e.agentId, tids: [], sid }),
      _regCid: (k, a) => (a && (a.taskId || a.agentId)) || k, _regLiveOf: () => null, _regFence: () => false,
      _regInterruptedStale: () => false, renderSideStatus: () => { calls.paint++; },
    }, 'return { sync: _hgRegSync, watch: setAgentFileSink };');
    api.watch(() => { calls.told++; });
    await api.sync('s1');
    return { HG, calls };
  };
  const list = mkList();
  const writes = list.map(counted);
  const r = await sync(list);
  assert.deepEqual(list.map((x) => x.agentId), ['agent0003', 'agent0001', 'agent0002', '', 'agentzzzz9999', ''],
    '前三条补上（第二条与注册表里那条只比描述的前 40 个字，在跑的也补）；对不上的、别的类型的、早就有的不动');
  assert.deepEqual(list.slice(0, 3).map((x) => x.taskId), ['agent0003', 'agent0001', 'agent0002']);
  assert.deepEqual([writes[0](), writes[1](), writes[4](), r.calls.told, r.calls.paint],
    [1, 1, 0, 1, 1], '同一个代理号有两个调用号，匹配上的那条只写一回；早就有的没被碰；视图被告知一次，侧栏重画一次');
  // 对照：不补代理号 / 不告诉视图 / 描述整段比
  for (const [from, to, what, probe] of [
    ['          r.agentId = aid;\n', '', '回放档没补上代理号', (x) => x.list[0].agentId === ''],
    ['      notifyAgentFiles();\n', '', '视图不知道档案换了', (x) => x.calls.told === 0],
    ["String(r.desc || '').slice(0, 40) === String(ent.desc || '').slice(0, 40)", 'r.desc === ent.desc', '描述整段比', (x) => x.list[1].agentId === ''],
  ]) {
    const list2 = mkList();
    const writes2 = list2.map(counted);
    const b = await sync(list2, mutant(src, from, to));
    assert.equal(probe({ list: list2, writes: writes2, calls: b.calls }), true, '变异体没改坏：' + what);
  }
});

test('回合收尾把在跑的子代理都收掉之后，告诉视图档案换了；一个都没收掉就不告诉', () => {
  const PANEL = read('harness/panel.js');
  const sweep = (agents, src) => {
    const calls = { paint: 0, soon: 0, told: 0 };
    const f = run(cut(src, '  function _hgAgentsSweep(markErr, forceBg) {', '\n  }\n'), {
      _HG: { sid: 's1', agents }, _sub: { tabs: {} }, _subTid: (x) => x, _subFinMark() {},
      renderSideStatus: () => { calls.paint++; }, _hgRegSyncSoon: () => { calls.soon++; },
      notifyAgentFiles: () => { calls.told++; },
    }, 'return _hgAgentsSweep;');
    f(true);
    return calls;
  };
  const a = { x: { done: false, bg: true }, y: { done: true } };
  assert.deepEqual([sweep(a, PANEL), a.x.done, a.x.err, a.x.interrupted],
    [{ paint: 1, soon: 1, told: 1 }, true, true, true], '会话被打断：在跑的收成出错、失联，三处都告诉');
  assert.deepEqual(sweep({ y: { done: true } }, PANEL), { paint: 0, soon: 0, told: 0 }, '没有在跑的：什么都不做');
  assert.deepEqual(sweep({}, PANEL), { paint: 0, soon: 0, told: 0 });
  const bad = sweep({ x: { done: false } }, mutant(PANEL, '    if (swept) notifyAgentFiles();', ''));
  assert.deepEqual(bad, { paint: 1, soon: 1, told: 0 }, '变异体：收掉了也没告诉视图——子代理行接着转');
});
test('常驻文档流的那一轮跟着快照的代次重挂，与虚拟列表里的行同一个约定——快照整体替换、行对象换新时实例不沿用', async () => {
  const TL = read('harness/flow/timeline.jsx');
  const tail = "<Turn key={last.key + ':' + snap.epoch} unit={last}\n";
  assert.equal(TL.includes(tail), true, '文档流里的最后一轮没有带随代次变化的 key');
  const tailLess = await mutantJsx('harness/flow/timeline.jsx', tail, '<Turn unit={last}\n');
  assert.equal(typeof tailLess.Timeline, 'function', '对照的前提：去掉 key 之后模块照样加载得出来（钉的不是语法）');
});

test('时间线：文档流里的最后一轮与虚拟列表里的行带同一种 key（单元键 + 快照代次）', async () => {
  const TL = read('harness/flow/timeline.jsx');
  const inList = "key={u.key + ':' + snap.epoch}";
  const inTail = "key={last.key + ':' + snap.epoch}";
  assert.equal(TL.includes(inList), true, '虚拟列表里的行：键随代次变');
  assert.equal(TL.includes(inTail), true, '文档流里的最后一轮：键随代次变');
  // 两处之外没有别的 Turn：没有一处漏掉这个约定
  const turns = TL.split('\n').filter((l) => l.includes('<Turn '));
  assert.equal(turns.length, 2, '时间线里画 Turn 的地方只有这两处');
});

test('被叫停的回合：尾巴上的痕迹行写「已停止」，不把账本里那句标识原文拼上去；悬停仍是原文（用户拍板「已中断」一并改成「已停止」）', async () => {
  const { MarkRow } = await web('harness/flow/bits.js');
  const row = { rowId: 12, kind: 'marker', mkind: 'interrupted', text: '已中断回复' };
  const html = render(createElement(MarkRow, { row }));
  assert.deepEqual([/<span>已停止<\/span>/.test(html), />[^<]*已中断/.test(html), /title="已中断回复"/.test(html), /fl-mark stop/.test(html)],
    [true, false, true, true], '状态词是已停止；标识原文只留在悬停里');
  // 对照：照旧把原文拼在状态词后面
  const bad = await mutantJsx('harness/flow/bits.jsx', "text = '已停止'; }", "text = '已中断' + (raw ? ' · ' + oneLine(raw, 120) : ''); }");
  assert.equal(/已中断 · 已中断回复/.test(render(createElement(bad.MarkRow, { row }))), true, '变异体：拼了原文');
});

/** 前端源码里写给人看的「已中断」还有哪些：逐行看代码（行注释不算）。 */
function staleStopWords(override) {
  const hits = [];
  const base = path.join(projectRoot, 'web', 'js');
  const walk = (dir) => {
    for (const n of fs.readdirSync(dir).sort()) {
      const p = path.join(dir, n);
      if (fs.statSync(p).isDirectory()) { if (n !== 'vendor') walk(p); continue; }
      if (!/\.(jsx?)$/.test(n)) continue;
      ((override && override[p]) || fs.readFileSync(p, 'utf8')).split('\n').forEach((l, i) => {
        if (/^\s*(\/\/|\*|\/\*)/.test(l)) return;        // 行注释、块注释里的引文不算
        const code = l;
        if (!code.includes('已中断')) return;
        hits.push(path.relative(base, p).replace(/\\/g, '/') + ':' + (i + 1));
      });
    }
  };
  walk(base);
  return hits.sort();
}

test('界面上的状态词不再有「已中断」：全前端一处不留（用户拍板「已中断」一并改成「已停止」）', () => {
  assert.deepEqual(staleStopWords(), []);
  // 对照：别处再写一个「已中断」——这条断言必须报
  const p = path.join(projectRoot, 'web', 'js', 'harness', 'subpane', 'model.js');
  const one = fs.readFileSync(p, 'utf8').replace("'已停止'", "'已中断'");
  assert.notEqual(one, fs.readFileSync(p, 'utf8'), '变异没有命中');
  const hit = staleStopWords({ [p]: one });
  assert.deepEqual([hit.length, hit[0].startsWith('harness/subpane/model.js:')], [1, true], '变异体：' + hit.join());
});
// ---- 右侧面板点活动行 / 待办行：会话流的 reveal（convhost.js）----

/** 假节点：记滚动、属性与摘除次数。 */
function makeNode() {
  const n = {
    attrs: {}, removed: 0, scrolls: [], offsetWidth: 10,
    scrollIntoView(o) { n.scrolls.push(o); },
    setAttribute(k, v) { n.attrs[k] = v; },
    removeAttribute(k) { n.removed++; delete n.attrs[k]; },
  };
  return n;
}

/** 把 convhost.js 的 reveal 切出来真跑：假宿主 / 帧队列 / 定时器，视图记忆与三个判定用真函数。
 *  opt：mounted（回合已挂）· jump（nav.jump 返回什么）· nodes（按 'r5' 键的节点表）· mut([from,to] 变异) */
function revealRig(opt = {}) {
  const CV = read('harness/flow/convhost.js');
  let body = cut(CV, '  function reveal(rowId) {', '\n  }\n');
  if (opt.mut) body = mutant(body, opt.mut[0], opt.mut[1]);
  const unit = {
    key: 'u1', running: false, state: 'success', histCount: 1, final: '答',
    rows: [{ rowId: 5 }, { rowId: 6 }],
    items: [
      { type: 'work', key: 'w1', open: false, rows: [{ rowId: 5 }, { rowId: 6 }], items: [
        { type: 'group', key: 'g1', open: false, rows: [
          { row: { rowId: 5, tool: 'Read', input: { file_path: 'a.js' } } },
          { row: { rowId: 6, tool: 'Read', input: { file_path: 'a.js' } } },
        ] },
      ] },
    ],
  };
  const calls = { jump: [], toggles: [], flips: [], clear: [], timeouts: [], rafs: [] };
  const vm = {
    mem: { hist: new Map(), open: new Map(), groups: new Set() },
    toggle(map, id) { calls.toggles.push([map, id]); const m = vm.mem[map]; m.set(id, !m.get(id)); },
    flip(set, id) { calls.flips.push([set, id]); const s = vm.mem[set]; if (!s.delete(id)) s.add(id); },
  };
  const nav = { get: () => ({ jump: (o) => { calls.jump.push(o); return opt.jump !== false; } }) };
  const nodes = opt.nodes || { r5: makeNode() };
  const col = opt.mounted ? { querySelectorAll: () => [{ dataset: { turn: 'u1' } }] } : null;
  const host = {
    scrollTop: 0,
    querySelector(sel) {
      if (sel === '.fl-col') return col;
      const m = /^\[data-row="r(\d+)"\]$/.exec(sel);
      return m ? (nodes['r' + m[1]] || null) : null;
    },
  };
  const queue = [];
  const raf = (fn, sig) => { calls.rafs.push(sig); queue.push(fn); return calls.rafs.length; };
  let tid = 0;
  const timeout = (fn, ms, sig) => { calls.timeouts.push({ fn, ms, sig }); return ++tid; };
  const clearTimeout = (id) => { calls.clear.push(id); };
  const signal = opt.signal || { aborted: false };
  const fn = new Function('model', 'sub', 'vm', 'nav', 'host', 'raf', 'timeout', 'clearTimeout', 'signal',
    'histOpen', 'segOpen', 'turnNode', 'quietKey', body + '\nreturn reveal;')(
    { get: () => ({ units: [unit] }) }, false, vm, nav, host, raf, timeout, clearTimeout, signal,
    histOpen, segOpen, turnNode, quietKey);
  const step = () => { const f = queue.shift(); if (f) f(); };
  return { fn, calls, vm, nodes, host, queue, step, signal, body };
}

test('reveal：行不在手里返回 false；行在：逐层摊开已工作 / 过程段 / 查阅组，被同键去重掉的行走代表行；回合没挂就跳过去；稳住四帧后居中闪一下，1.6 秒后摘掉', () => {
  const r = revealRig({ mounted: false, jump: true });
  assert.equal(r.fn(999), false, '行不在手里：返回 false（面板据此给提示）');
  assert.equal(r.fn(0), false, '没有行号：不跳');
  assert.equal(r.fn('abc'), false);
  assert.deepEqual([r.queue.length, r.calls.jump.length], [0, 0], '不在手里不排帧、不跳');
  assert.equal(r.fn(6), true, '行在手里：true');
  assert.deepEqual(r.calls.toggles, [['hist', 'u1'], ['open', 'w1']], '已工作与过程段各摊开一次');
  assert.deepEqual(r.calls.flips, [['groups', 'g1']], '查阅组摊开');
  assert.deepEqual(r.calls.jump, [{ key: 'u1', bottom: false }], '回合没挂：照导轨跳过去');
  const node = r.nodes.r5;
  assert.equal(r.calls.rafs.length, 1, '排了一帧');
  assert.equal(r.calls.rafs[0], r.signal, '排帧带销毁信号');
  assert.ok(r.calls.rafs.every((s) => s === r.signal), '首帧与续帧都带销毁信号');
  r.step(); assert.equal(node.scrolls.length, 0, '第 1 帧：还在等滚动停稳');
  r.step(); assert.equal(node.scrolls.length, 0);
  r.step(); assert.equal(node.scrolls.length, 0);
  r.step();
  assert.deepEqual(node.scrolls, [{ block: 'center', behavior: 'smooth' }], '第 4 帧：滚到视口中央');
  assert.ok(node.attrs['data-fl-flash'], '打上闪的标记');
  assert.equal(r.calls.timeouts.length, 1);
  assert.deepEqual([r.calls.timeouts[0].ms, r.calls.timeouts[0].sig], [1600, r.signal], '摘除定时器挂销毁信号');
  r.calls.timeouts[0].fn();
  assert.equal(node.attrs['data-fl-flash'], undefined, '1.6 秒后摘掉属性');
  assert.equal(r.queue.length, 0, '落地后不再排帧');
  assert.deepEqual([r.calls.rafs.length, r.calls.rafs.every((s) => s === r.signal)], [4, true], '四帧（首帧 + 三次续帧）每一帧都带销毁信号');
});

test('reveal：回合已挂在页面上不跳；节点一直不出现等满 180 帧就停；重闪先清旧定时器并先摘属性；不预先关跟底', () => {
  // 已挂：不调 jump，第一帧就落（jumped 为假不等停稳）
  const m = revealRig({ mounted: true, jump: true });
  assert.equal(m.fn(5), true);
  assert.deepEqual(m.calls.jump, [], '回合已挂：不跳');
  assert.deepEqual(m.calls.flips, [['groups', 'g1']]);
  m.step();
  assert.equal(m.nodes.r5.scrolls.length, 1, '已挂：第一帧就落到');
  // 不预先关跟底：reveal 不碰 follow（真离开底部时 jump 或滚动事件自己会关）
  assert.ok(!/follow\.set\(/.test(m.body), 'reveal 不预先动跟底（注释里提到的不算）');
  // 节点一直不出现：180 帧停手，不闪、不设摘除定时器
  const dead = revealRig({ mounted: false, nodes: {} });
  dead.fn(5);
  let n = 0;
  while (dead.queue.length && n < 500) { dead.step(); n++; }
  assert.deepEqual([n, dead.calls.rafs.length, dead.queue.length], [180, 180, 0], '等满 180 帧就停，不再排');
  assert.equal(dead.calls.timeouts.length, 0, '没落地的没设摘除定时器');
  assert.ok(dead.calls.rafs.every((s) => s === dead.signal), '180 帧每一帧都带销毁信号');
  // 对照（变异）：续帧不带销毁信号（首帧带）——销毁后那趟等停稳的循环还会排到 180 帧
  const noSig = revealRig({ mut: ['if (frames < 180) raf(step, signal);', 'if (frames < 180) raf(step);'] });
  noSig.fn(5);
  noSig.step();
  assert.deepEqual([noSig.calls.rafs.length, noSig.calls.rafs[0], noSig.calls.rafs[1]], [2, noSig.signal, undefined],
    '变异体：续帧没带信号');
  // 重闪：同一行连点两次——第二趟先清掉旧的摘除定时器（__flFlashT），并先摘属性再重写
  const reflash = (mut) => {
    const g = revealRig(mut ? { mut } : {});
    g.fn(5); for (let i = 0; i < 4; i++) g.step();
    const t1 = g.nodes.r5.__flFlashT;
    g.fn(5); for (let i = 0; i < 4; i++) g.step();
    return { g, t1 };
  };
  const ok = reflash(null);
  assert.deepEqual([ok.g.calls.clear, ok.g.calls.timeouts.length, ok.g.nodes.r5.removed], [[ok.t1], 2, 2],
    '旧定时器被清掉、新定时器排上、属性先摘再写各一次');
  const noClear = reflash(['          if (node.__flFlashT) clearTimeout(node.__flFlashT);\n', '']);
  assert.deepEqual(noClear.g.calls.clear, [], '变异体：没清旧的摘除定时器（旧的那个到点会把新闪提前摘掉）');
  const noRemove = reflash(["          node.removeAttribute('data-fl-flash');\n", '']);
  assert.equal(noRemove.g.nodes.r5.removed, 0, '变异体：属性没先摘——只换值不重启 CSS 动画');
  // 对照（变异）：回合已挂也硬跳
  const badJump = revealRig({ mounted: true, mut: ['!(col() && turnNode(col(), unit.key)) && api.jump({ key: unit.key, bottom: false })',
    'true && api.jump({ key: unit.key, bottom: false })'] });
  badJump.fn(5);
  assert.equal(badJump.calls.jump.length, 1, '变异体：已挂也跳');
  // 对照（变异）：不认查阅组的代表行——去重掉的行在页面上没有节点，一直等不到
  const badTarget = revealRig({ nodes: { r5: makeNode() }, mut: ['          if (rep && rep.row && rep.row.rowId) target = rep.row.rowId;\n', ''] });
  badTarget.fn(6);
  for (let i = 0; i < 180; i++) badTarget.step();
  assert.deepEqual([badTarget.nodes.r5.scrolls.length, badTarget.calls.timeouts.length, badTarget.queue.length], [0, 0, 0],
    '变异体：落到被去重掉的 r6 上，页面上没有这个节点');
  // 对照（变异）：jumped 时不等滚动停稳，第一帧就落
  const badCalm = revealRig({ mounted: false, mut: ['        if (!jumped || (calm >= 3 && Math.abs(top - lastTop) <= 1)) {', '        if (true) {'] });
  badCalm.fn(5);
  badCalm.step();
  assert.equal(badCalm.nodes.r5.scrolls.length, 1, '变异体：没等滚动停稳就落了（导轨还在校准）');
});

// ---- v4main 的 replay 钩子：清单与行号同出同进 ----

/** 把 v4main.js 的 replay 钩子切出来真跑：todosOf / todoRowAt 用真函数，派生账写进假仓库。 */
function replayRig(opt = {}) {
  const V4 = read('harness/v4main.js');
  let body = cut(V4, '      replay: function (rows, added) {', '\n      },');
  if (opt.mut) body = mutant(body, opt.mut[0], opt.mut[1]);
  const d = { agentsRpl: [], todoRowId: opt.todoRowId === undefined ? null : opt.todoRowId };
  const HG = { todos: opt.todos === undefined ? null : opt.todos };
  const calls = { status: 0, rpl: [] };
  const api = new Function('_hgDyn', '_HG', 'addReplay', '_peerDesc', 'todosOf', 'todoRowAt', 'renderSideStatus',
    'return {' + body + '\n};')(
    () => d, HG, (list, row) => { calls.rpl.push(row.rowId); return true; }, () => '', todosOf, todoRowAt,
    () => { calls.status++; });
  return { api, d, HG, calls };
}

test('v4main 的 replay 钩子：清单与它的行号同出同进——往前翻页取到更早的清单不换掉面板上那份的行号', () => {
  const older = [{ rowId: 30, kind: 'tool_call', tool: 'TodoWrite', input: { todos: [{ content: '旧事', status: 'pending' }] } }];
  const full = [
    { rowId: 90, kind: 'tool_call', tool: 'TodoWrite', input: { todos: [{ content: '旧事', status: 'completed' }] } },
    { rowId: 100, kind: 'tool_call', tool: 'TodoWrite', input: { todos: [{ content: '今日事', status: 'pending' }] } },
  ];
  // 快照：没有清单时整份落，清单与行号一起给（取最后一条）
  const a = replayRig();
  a.api.replay(full, false);
  assert.deepEqual([a.HG.todos, a.d.todoRowId], [full[1].input.todos, 100], '快照：清单与行号一起落（最后一条）');
  // 往前取页（added）：更早的页里也有清单，可它是更早的那一份——面板上画的那份与它的行号都不许被换掉
  a.api.replay(older, true);
  assert.deepEqual([a.HG.todos, a.d.todoRowId], [full[1].input.todos, 100], '往前取页：不换掉面板上那份的行号');
  assert.equal(a.calls.status, 2, '两趟都记了这一拍');
  // 还没清单时取到一页（added）：照落，同出同进
  const b = replayRig();
  b.api.replay(older, true);
  assert.deepEqual([b.HG.todos, b.d.todoRowId], [older[0].input.todos, 30]);
  // 对照（变异）：行号无条件跟着每一页重写——翻到更早的页后点待办行跳去旧行或没反应
  const bad = replayRig({ mut: ['          if (!_HG.todos) { _HG.todos = todosOf(rows); d.todoRowId = todoRowAt(rows); }',
    '          if (!_HG.todos) _HG.todos = todosOf(rows);\n          d.todoRowId = todoRowAt(rows);'] });
  bad.api.replay(full, false);
  bad.api.replay(older, true);
  assert.deepEqual([bad.HG.todos, bad.d.todoRowId], [full[1].input.todos, 30], '变异体：清单还是那份，行号被更早的页换掉了');
});

// ---- 面板的跳行入口：行不在手里时给提示 ----

test('panel._hgJumpRow：会话流说那一行不在手里（更早的页还没取回）时给一句横幅；在手里不吭声', () => {
  const PANEL = read('harness/panel.js');
  const body = cut(PANEL, '  function _hgJumpRow(rowId) {', '\n  }\n') + '\nreturn _hgJumpRow;';
  const make = (src, HG, banner) => new Function('_HG', 'showBanner', src)(HG, banner);
  const seen = [];
  const banner = (msg, ms) => seen.push([msg, ms]);
  const hit = [];
  const HG = { v4Cur: { render: { reveal: (id) => { hit.push(id); return false; } } } };
  make(body, HG, banner)(42);
  assert.deepEqual(hit, [42]);
  assert.deepEqual(seen, [['那一行还没取回来，往上翻一翻再看', 2400]], '行不在手里：给横幅告诉用户');
  const HG2 = { v4Cur: { render: { reveal: () => true } } };
  make(body, HG2, banner)(42);
  assert.deepEqual(seen.length, 1, '跳到了就不弹');
  for (const [rowId, hg] of [[0, HG], [null, HG], [42, {}], [42, { v4Cur: { render: {} } }]]) make(body, hg, banner)(rowId);
  assert.deepEqual([seen.length, hit.length], [1, 1], '空号 / 没有会话流 / 没有 reveal：什么都不做，也不弹');
  // 对照（变异）：不看 reveal 的返回值——行不在手里时点待办行毫无反应、也没人说一声
  const bad = mutant(body, "    if (!cur.render.reveal(rowId)) showBanner('那一行还没取回来，往上翻一翻再看', 2400);", '    cur.render.reveal(rowId);');
  make(bad, HG, banner)(42);
  assert.deepEqual(seen.length, 1, '变异体：没弹横幅');
});
