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
stubWeb('harness/fx.js', 'export const acts = [];\nexport const _hgCtxKey = (sid) => "ctx:" + sid;\n'
  + 'export function actWord(w) { acts.push(w); }\nexport const setBusy = () => {};\n');
stubWeb('harness/agentslot.js', [
  'export const lived = [];',
  'export let sink = null;',
  'export function setAgentLiveSink(fn) { sink = fn; }',
  'export function agentLiveTo(pid, txt) { lived.push([pid, txt]); return true; }',
].join('\n'));
stubWeb('harness/v4paint.js', 'export function paintUsage() {}\nexport function paintSessionState() {}\n');
// 子代理条目要的几个：Markdown 与图标在这里用不上，给空的
stubWeb('harness/ask-md.js', 'export const _codeLazyEnhance = () => {};\nexport const codeBlockEnhance = () => {};\n'
  + 'export const copyText = () => Promise.resolve(true);\nexport const attChipsHtml = () => "";\nexport const renderMd = (s) => s;\n');
stubWeb('harness/teamdirect.js', 'export const renderTeamDirect = () => {};\nexport const renderTeamReply = () => {};\n');

install();
const render = await serverRenderer();
const { createElement } = await import('react');
const { createMainSide } = await web('harness/flow/convhost.js');
const { convModel } = await web('harness/flow/convmodel.js');
const { agentLive } = await web('harness/flow/agtlive.js');
const { FlowCtx } = await web('harness/flow/bits.js');
const { AgentRow } = await web('harness/flow/items.js');
const { agentStatus } = await web('harness/flow/toolmeta.js');
const { viewMem } = await web('harness/flow/viewmem.js');
const esbuild = (await import(pathToFileURL(path.join(projectRoot, 'tools', 'js-tooling', 'node_modules', 'esbuild', 'lib', 'main.js')).href)).default;

const T0 = 1790000000000;
const read = (rel) => readWeb(rel).replace(/\r\n/g, '\n');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutantOf(rel, from, to) {
  const bad = mutant(read(rel), from, to);
  return loadSource(bad + '\n// ' + Math.random() + '\n', rel);
}

/** 同上，改的是 JSX 源：改坏之后走产品用的那个转译器（与 tools/web-build/build.mjs 同一份、同一组参数）。 */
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
  const got = { opened: [], closed: [], turns: [], aborts: [], replays: [], todos: [], settled: 0, watch: [], table: {} };
  const hooks = Object.assign({
    toolOpened: (row) => got.opened.push(row.tid),
    toolClosed: (row) => got.closed.push([row.tid, row.status]),
    turnEnd: (row, all) => got.turns.push([row.turnId, row.state, all === store.snap.rows]),
    turnAbort: (row) => got.aborts.push(row.mkind),
    replay: (list, added) => got.replays.push([list.map((r) => r.rowId), added]),
    agentSettled: () => { got.settled++; return got.table; },
    watchFiles: (fn) => { got.watch.push(fn); return () => { got.watch.push('off'); }; },
    todoList: (list) => got.todos.push(list),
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
  assert.deepEqual([h.got.opened, h.got.closed, h.got.turns, h.got.aborts, h.got.todos, h.got.settled],
    [['c1'], [['c1', 'error']], [['t2', 'success', true]], ['exit', 'interrupted'],
     [[{ content: '一件事', status: 'pending' }]], 2],
    '起跑交一次（整行重发的仍是在跑，不重交）、收尾交一次；AI 更新的待办清单交出去；切模型的痕迹与不是新来的痕迹不交；结束、被打断各收一次场');
  // 对照：待办清单不交——实时回合里 AI 改了清单，待办区还是旧的
  const noTodo = await mutantOf('harness/flow/convhost.js',
    "      if (row.tool === 'TodoWrite' && row.input && Array.isArray(row.input.todos)) callHook(o.hooks.todoList, row.input.todos);\n", '');
  const b = host(t, {}, noTodo.createMainSide);
  b.store.push({ kind: 'deltas', deltas: [append({ rowId: 6, kind: 'tool_call', tid: 'c2', tool: 'TodoWrite', status: 'success', input: { todos: [] } })] });
  assert.deepEqual(b.got.todos, [], '变异体：待办清单没交出去');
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
      setBusy: name('busy'), showBanner: name('banner'), _hgAskDismiss: name('ask'), _hgAskDockEl: null,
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

test('注册表同步完：目录的回放档补上代理号（同类型、描述前 40 字相同的），告诉视图档案换了，在跑的条目照旧回绑行卡', async () => {
  const REG = read('harness/registry.js');
  const src = cut(REG, '  async function _hgRegSync(sid, opts) {', '\n  }\n')
    + '\n' + cut(REG, '  function _regRowBind(agents) {', '\n  }\n')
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
    const row = { dataset: {}, classList: { contains: () => true } };
    const HG = { sid: 's1', agents: {}, tidMap: {}, aidKey: {}, rowById: {}, dyn: { agentsRpl: list } };
    const calls = { paint: 0, restart: [], told: 0, bind: 0 };
    const api = run(code || src, {
      _regFetchAgents: async () => ({ ok: true, tidMap: { toolu_1: 'agent0001', toolu_9: 'agent0001', toolu_2: 'agent0002', toolu_3: 'agent0003' }, agents: {
        agent0001: { status: 'done', type: 'Explore', desc: LONG + '。', doneAt: 5, agentId: 'agent0001', t0: 1 },
        agent0002: { status: 'running', type: 'Explore', desc: '在跑的', agentId: 'agent0002', t0: 9 },
        agent0003: { status: 'done', type: 'Explore', desc: '去看看 a.py', doneAt: 6, agentId: 'agent0003', t0: 1 } } }),
      _HG: HG,
      _hgRegToLocal: (e, sid) => ({ type: e.type, desc: e.desc, t0: e.t0 || 0, done: e.status !== 'running', err: e.status === 'err',
        stopped: e.status === 'stopped', taskId: e.agentId, agentId: e.agentId, tids: [], sid }),
      _regCid: (k, a) => (a && (a.taskId || a.agentId)) || k, _regLiveOf: () => null, _regFence: () => false,
      _regInterruptedStale: () => false, _hgAgentRowFindByDesc: () => row,
      _hgAgentRowTimerRestart: (r, t0) => { calls.restart.push([r, t0]); },
      _hgAgentRowBindAid: () => { calls.bind++; }, renderSideStatus: () => { calls.paint++; },
    }, 'return { sync: _hgRegSync, watch: setAgentFileSink };');
    api.watch(() => { calls.told++; });
    await api.sync('s1');
    return { HG, calls, row };
  };
  const list = mkList();
  const writes = list.map(counted);
  const r = await sync(list);
  assert.deepEqual(list.map((x) => x.agentId), ['agent0003', 'agent0001', 'agent0002', '', 'agentzzzz9999', ''],
    '前三条补上（第二条与注册表里那条只比描述的前 40 个字，在跑的也补）；对不上的、别的类型的、早就有的不动');
  assert.deepEqual(list.slice(0, 3).map((x) => x.taskId), ['agent0003', 'agent0001', 'agent0002']);
  assert.deepEqual([writes[0](), writes[1](), writes[4](), r.calls.told, r.calls.paint],
    [1, 1, 0, 1, 1], '同一个代理号有两个调用号，匹配上的那条只写一回；早就有的没被碰；视图被告知一次，侧栏重画一次');
  assert.deepEqual([r.calls.restart, r.calls.bind, r.HG.rowById.agent0002, r.row.dataset.hgSubr, r.HG.agents.agent0001.done],
    [[[r.row, 9]], 1, r.row, 'agent0002', true], '在跑的条目照旧回绑行卡；已结束的不动行卡');
  // 对照：不补代理号 / 不告诉视图 / 不回绑 / 描述整段比
  for (const [from, to, what, probe] of [
    ['          r.agentId = aid;\n', '', '回放档没补上代理号', (x) => x.list[0].agentId === ''],
    ['      notifyAgentFiles();\n', '', '视图不知道档案换了', (x) => x.calls.told === 0],
    ['      _regRowBind(agents);\n', '', '在跑的没回绑', (x) => x.calls.restart.length === 0],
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
      _HG: { sid: 's1', agents }, _sub: { tabs: {} }, _subTid: (x) => x, _subTlFinalize() {}, _hgAgentRowState() {},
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
test('团队卡重建时先清容器：内容签名变了（快照整体替换、行对象换新）再挂，旧的节点不留', async () => {
  const { mountForeign } = await web('harness/flow/bits.js');
  const shell = () => ({ kids: [], cleared: 0, replaceChildren() { this.cleared++; this.kids.length = 0; },
    appendChild(n) { this.kids.push(n); } });
  const card = (txt) => (give) => give({ txt });           // 每回新建节点，与真的渲染函数一样
  const ok = shell();
  mountForeign(ok, card('甲'));
  mountForeign(ok, card('乙'));
  assert.deepEqual([ok.kids.map((n) => n.txt), ok.cleared], [['乙'], 2], '后挂的顶掉先挂的');
  // 对照：挂载逻辑里不先清容器（原先的写法）——签名变了再挂就是两份
  const bad = await mutantJsx('harness/flow/bits.jsx', '  host.replaceChildren();\n', '');
  const twice = shell();
  bad.mountForeign(twice, card('甲'));
  bad.mountForeign(twice, card('乙'));
  assert.deepEqual(twice.kids.map((n) => n.txt), ['甲', '乙'], '变异体没改坏：没清容器');
  // 接线：组件的挂载副作用调的是它，不自己追加
  const BITS = read('harness/flow/bits.jsx');
  const call = '    mountForeign(host.current, last.current);\n';
  assert.equal(BITS.includes(call), true, 'Foreign 的挂载副作用没有走 mountForeign');
  assert.equal(mutant(BITS, call, '    last.current((n) => host.current.appendChild(n));\n').includes(call), false,
    '对照自己失效了：组件自己追加的时候，上面那条接线断言应当报');
  // 修法的后半句：常驻文档流的那一轮（虚拟列表之外、文档流里的最后一轮）跟着快照的代次重挂，与虚拟列表里的行
  // 同一个约定——快照整体替换、行对象换新时实例不沿用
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

test('旧画法的痕迹行入口：账本里的标识原文到界面上写「已停止」，别的原文（进程退出的那句）照写', () => {
  const src = read('harness/relay.js');
  const paint = (s, text) => {
    const d = {};
    const fn = run(cut(s, "  const STOP_TRACE = '已中断回复';", '\n  }\n'),
      { document: { createElement: () => d }, _sysRowIntoGroup: () => true, _hgScrollBottom: () => {} }, 'return renderExit;');
    fn(text);
    return [d.className, d.textContent];
  };
  assert.deepEqual([paint(src, '已中断回复'), paint(src, '会话进程已结束（发送消息将自动恢复）')],
    [['h-exit', '已停止'], ['h-exit', '会话进程已结束（发送消息将自动恢复）']]);
  // 对照：不认这句标识——标识原文上了界面
  const bad = mutant(src, "d.textContent = text === STOP_TRACE ? '已停止' : text;", 'd.textContent = text;');
  assert.equal(paint(bad, '已中断回复')[1], '已中断回复', '变异体');
});

/** 前端源码里写给人看的「已中断」还有哪些：逐行看代码（行注释不算）。认账本里那句标识原文的判断不算——那不是写给人看的。 */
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
        if (code.includes("STOP_TRACE = '已中断回复'") || code.includes("indexOf('已中断回复') === 0")) return;
        hits.push(path.relative(base, p).replace(/\\/g, '/') + ':' + (i + 1));
      });
    }
  };
  walk(base);
  return hits.sort();
}

test('界面上的状态词不再有「已中断」：全前端只剩认账本标识原文的两处判断（用户拍板「已中断」一并改成「已停止」）', () => {
  assert.deepEqual(staleStopWords(), []);
  // 对照：别处再写一个「已中断」——这条断言必须报
  const p = path.join(projectRoot, 'web', 'js', 'harness', 'subpane.js');
  const one = fs.readFileSync(p, 'utf8').replace("'已停止'", "'已中断'");
  assert.notEqual(one, fs.readFileSync(p, 'utf8'), '变异没有命中');
  const hit = staleStopWords({ [p]: one });
  assert.deepEqual([hit.length, hit[0].startsWith('harness/subpane.js:')], [1, true], '变异体：' + hit.join());
});
