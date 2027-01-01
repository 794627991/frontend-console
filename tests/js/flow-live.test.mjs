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
const { agentStatus } = await web('harness/flow/toolmeta.js');
const { viewMem } = await web('harness/flow/viewmem.js');
const { addReplay } = await web('harness/flow/ledger.js');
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
  const got = { opened: [], closed: [], turns: [], aborts: [], replays: [], todos: [], todoRow: null, settled: 0, watch: [], table: {}, stops: [] };
  const hooks = Object.assign({
    toolOpened: (row) => got.opened.push(row.tid),
    toolClosed: (row) => got.closed.push([row.tid, row.status]),
    turnEnd: (row, all) => got.turns.push([row.turnId, row.state, all === store.snap.rows]),
    turnAbort: (row) => got.aborts.push(row.mkind),
    replay: (list, added) => got.replays.push([list.map((r) => r.rowId), added]),
    agentSettled: () => { got.settled++; return got.table; },
    agentStops: () => got.stops,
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

test('增量里该交出去的：工具起跑、会话结束或被打断的收场；别的帧不交——工具的收尾、回合收尾、待办清单随动态页的账退役，不再交', async (t) => {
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
    [['c1'], [], [], ['exit', 'interrupted'], [], null, 2],
    '起跑交一次（整行重发的仍是在跑，不重交）；收尾、回合收尾、待办清单都不交；切模型的痕迹与不是新来的痕迹不交；结束、被打断各收一次场');
  // 会话流这一侧不再调那三个钩子（宿主给了也不调）
  for (const gone of ['toolClosed', 'turnEnd', 'todoList']) {
    assert.equal(read('harness/flow/convhost.js').includes('hooks.' + gone), false, '会话流还调着 ' + gone);
  }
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
  const later = [];
  const h = host(t, { toolOpened: (row) => { if (row.tid === 'c1') throw new Error('记账炸了'); later.push(row.tid); } });
  h.store.push({ kind: 'deltas', deltas: [
    append({ rowId: 4, kind: 'tool_call', tid: 'c1', tool: 'Bash', status: 'running' }),
    append({ rowId: 5, kind: 'tool_call', tid: 'c2', tool: 'Read', status: 'running' }),
  ] });
  assert.deepEqual([later, errors.length, errors[0].includes('记账炸了')], [['c2'], 1, true], '这一笔丢了，同一批里后面的照交');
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
  // 此刻停得了的清单同一个时机对上：注册表同步完、快照到了
  h.got.stops = ['agent0001'];
  h.got.watch[0]();
  assert.equal(h.agents.canStop('agent0001').get(), true, '清单里有它：行尾画停止键');
  h.got.stops = [];
  h.store.push({ kind: 'snapshot', snap: h.store.snap });
  assert.equal(h.agents.canStop('agent0001').get(), false, '摘了登记：下一拍就不画');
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

test('「停得了吗」那份登记：按整份清单换，变了才通知订着它的行；与实况、结束状态互不打扰', () => {
  const live = agentLive();
  const told = [];
  let acts = 0, ends = 0;
  live.canStop('a1').subscribe(() => { told.push(live.canStop('a1').get()); });
  live.of('a1').subscribe(() => { acts++; });
  live.state('a1').subscribe(() => { ends++; });
  assert.equal(live.canStop('a1').get(), false, '没清单：停不了');
  live.stopAll(['a1', 'a2']);
  assert.deepEqual([live.canStop('a1').get(), live.canStop('a2').get(), live.canStop('a3').get(), told], [true, true, false, [true]]);
  live.stopAll(['a2', 'a1']);
  assert.deepEqual([told.length, live.canStop('a1').get()], [1, true], '同一份清单换个次序：没变，不通知');
  live.stopAll(['a2']);
  assert.deepEqual([told, live.canStop('a2').get()], [[true, false], true], '摘了 a1、留着 a2');
  live.stopAll(null);
  assert.equal(live.canStop('a2').get(), false, '没有清单按空算');
  live.settleAll({ a1: 'done' });
  live.put('a1', 'x');
  assert.deepEqual([told.length, acts, ends], [2, 1, 1], '另两样变了不叫订「停得了吗」的，反过来也不');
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

test('点「停止」的本地收尾：消息区是会话流自己的——不放痕迹行、不定稿组；忙闲落定、子代理收尾、窗格收起照做', async () => {
  const stopRig = (src) => {
    const calls = [];
    const name = (k) => () => { calls.push(k); };
    const stop = run(cut(src, '  async function stopGen() {', '\n  }\n'), {
      _HG: { sid: 's1', grp: null },
      setBusy: name('busy'), showBanner: name('banner'), askSweep: name('ask'),
      _hgAgentsSweep: name('sweep'), _subEnd: name('subEnd'),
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
  assert.deepEqual(good.calls, ['busy', 'banner', 'ask', 'sweep', 'subEnd'], '收尾照做，消息区里不放东西；回合记账不做（账随动态页退役）');
  // 对照：收尾前往会话流的消息区里塞一行——挂到它下面成了一行游离文字
  const at = "      try { _hgAgentsSweep(true); } catch (_) {}\n      try { _subEnd(); } catch (_) {}\n";
  const bad = stopRig(mutant(src, at,
    "      try { document.querySelector('[data-hg-flow]').insertAdjacentHTML('beforeend', '<div class=\"h-exit\">已停止</div>'); } catch (_) {}\n" + at));
  await bad.go();
  assert.deepEqual([bad.calls.includes('游离的行'), bad.calls[0]], [true, 'busy'], '变异体：往消息区里塞了（塞在子代理收尾之前）');
  // 旧消息流的两个入口（痕迹行、定稿组）这个文件不再引、不再调
  assert.equal(/\brenderExit\s*\(/.test(src), false, '本地收尾不再画痕迹行');
  assert.equal(/\bgrpFinalize\s*\(/.test(src), false, '本地收尾不再定稿组');
  assert.equal(/import \{[^}]*\b(renderExit|grpFinalize|_hgTailAdopt)\b[^}]*\} from/.test(src), false, '不再引这两个入口');
  assert.equal(/_stopLocalAt|_stopLocalSid/.test(src), false, '本地收尾不再记「点过停止的时刻」（那是回合记账用的）');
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

test('回合收尾把在跑的前台子代理收掉之后，告诉视图档案换了；后台的不由它落定；一个都没收掉就不告诉', () => {
  const PANEL = read('harness/panel.js');
  const sweep = (agents, src) => {
    const calls = { paint: 0, soon: 0, told: 0 };
    const f = run(cut(src, '  function _hgAgentsSweep(markErr) {', '\n  }\n'), {
      _HG: { sid: 's1', agents }, _sub: { tabs: {} }, _subTid: (x) => x, _subFinMark() {},
      renderSideStatus: () => { calls.paint++; }, _hgRegSyncSoon: () => { calls.soon++; },
      notifyAgentFiles: () => { calls.told++; },
    }, 'return _hgAgentsSweep;');
    f(true);
    return calls;
  };
  const a = { x: { done: false, bg: true }, f: { done: false }, y: { done: true } };
  assert.deepEqual([sweep(a, PANEL), a.f.done, a.f.err, a.f.interrupted, a.x.done, a.x.err],
    [{ paint: 1, soon: 1, told: 1 }, true, true, true, false, undefined],
    '会话被打断：前台在跑的收成出错、失联，三处都告诉；后台的还在跑（主停止只停前台），等基座的终态');
  // 对照：连后台一起收（先红、两秒后被权威态翻回来的那种闪）
  const old = { x: { done: false, bg: true }, f: { done: false } };
  sweep(old, mutant(PANEL, 'if (!a.done && !a.bg) {', 'if (!a.done) {'));
  assert.deepEqual([old.x.done, old.f.done], [true, true], '变异体：后台也被本地收尾落定了');
  assert.deepEqual(sweep({ x: { done: false, bg: true } }, PANEL), { paint: 0, soon: 0, told: 0 },
    '只有后台在跑：这里什么都不做、也不触发同步——进程没了的那一拍去问权威态是宿主的事（下一条）');
  assert.deepEqual(sweep({ y: { done: true } }, PANEL), { paint: 0, soon: 0, told: 0 }, '没有在跑的：什么都不做');
  assert.deepEqual(sweep({}, PANEL), { paint: 0, soon: 0, told: 0 });
  const bad = sweep({ x: { done: false } }, mutant(PANEL, '    if (swept) notifyAgentFiles();', ''));
  assert.deepEqual(bad, { paint: 1, soon: 1, told: 0 }, '变异体：收掉了也没告诉视图——子代理行接着转');
});

test('延后的注册表同步：同一会话接连调用只排一次、到点只同步一次；换了会话重排，旧排程作废', () => {
  // 运行中子代理行的每次更新都调它（v4main.js 的 agentRunning 钩子）：每次重设定时器的话，
  // 行一直更新同步就一直排不出去，停止键要等行停下来才出现
  const REG = read('harness/registry.js');
  const body = cut(REG, '  function _hgRegSyncSoon(sid) {', '\n  }\n');
  const rig = (src) => {
    const st = { armed: 0, cleared: 0, calls: [], HG: { sid: 's1' }, timers: new Map() };
    st.fire = () => {
      assert.equal(st.timers.size, 1, '前提：到点的时候只排着一个');
      const [id, t] = [...st.timers.entries()][0];
      st.timers.delete(id);
      t.fn();
    };
    st.pending = () => [...st.timers.values()].map((t) => t.ms);
    st.soon = run(src, {
      _HG: st.HG, _hgRegSync: (sid) => { st.calls.push(sid); },
      _regSyncTimer: null, _regSyncSid: null,
      setTimeout: (fn, ms) => { st.armed++; const id = st.armed; st.timers.set(id, { fn, ms }); return id; },
      clearTimeout: (id) => { st.cleared++; st.timers.delete(id); },
    }, 'return _hgRegSyncSoon;');
    return st;
  };
  const a = rig(body);
  a.soon('s1'); a.soon('s1'); a.soon('s1');
  assert.deepEqual([a.armed, a.cleared, a.pending()], [1, 0, [2000]], '同一会话接连调用只排一次');
  a.fire();
  assert.deepEqual([a.calls, a.pending()], [['s1'], []]);
  const b = rig(body);
  b.soon('s1'); b.HG.sid = 's2'; b.soon('s2');
  assert.deepEqual([b.armed, b.cleared, b.pending()], [2, 1, [2000]], '换了会话重排：新会话那一次不许被旧排程吞掉');
  b.fire();
  assert.deepEqual(b.calls, ['s2']);
  const c = rig(body);
  c.soon('s1'); c.HG.sid = 's2'; c.fire();
  assert.deepEqual([c.calls, c.soon('s1'), c.armed, c.pending()], [[], undefined, 1, []],
    '到点时会话已切走就不发；对着旧会话号发的不排');
  // 对照：改回去抖（每次重设）——接连三次调用排了三次
  const d = rig(mutant(body, 'if (_regSyncTimer && _regSyncSid === sid) return;', ''));
  d.soon('s1'); d.soon('s1'); d.soon('s1');
  assert.deepEqual([d.armed, d.cleared, d.pending()], [3, 2, [2000]], '变异体：每次调用都重设');
});

test('进程退出的痕迹行到达：本地收尾不落定后台子代理，宿主在这一拍去问一次权威态；回合被打断（进程还在）不问', () => {
  const V4 = read('harness/v4main.js');
  const EXIT_ASK = "        if (row && row.mkind === 'exit') { try { _hgRegSync(_HG.sid); } catch (e) {} }\n";
  const abort = (row, src) => {
    const calls = { ask: 0, sweep: [], sync: [], busy: [] };
    const hooks = run('const h = {' + cut(src, '      turnAbort: function (row) {', '\n      }\n') + '};', {
      askSweep: () => { calls.ask++; }, _hgAgentsSweep: (m) => { calls.sweep.push(m); },
      _hgRegSync: (sid) => { calls.sync.push(sid); }, _HG: { sid: 's1' },
      setBusy: (b) => { calls.busy.push(b); },
    }, 'return h;');
    hooks.turnAbort(row);
    return calls;
  };
  const exitRow = { kind: 'marker', mkind: 'exit' };
  assert.deepEqual(abort(exitRow, V4), { ask: 1, sweep: [true], sync: ['s1'], busy: [false] },
    '进程没了：收场照做，并去问一次权威态——只有后台在飞时本地收尾一条都不收，没人问就会一直画成运行中');
  assert.deepEqual(abort({ kind: 'marker', mkind: 'interrupted' }, V4).sync, [],
    '回合被打断、进程还在：后台子代理真在跑，不问');
  // 对照：宿主不问 / 不分痕迹行都问
  assert.deepEqual(abort(exitRow, mutant(V4, EXIT_ASK, '')).sync, [], '变异体没改坏：exit 时不问');
  assert.deepEqual(abort({ kind: 'marker', mkind: 'interrupted' }, mutant(V4, "row.mkind === 'exit'", 'true')).sync, ['s1'],
    '变异体没改坏：被打断也问');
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
  const p = path.join(projectRoot, 'web', 'js', 'harness', 'taskpane', 'model.js');
  const one = fs.readFileSync(p, 'utf8').replace("'已停止'", "'已中断'");
  assert.notEqual(one, fs.readFileSync(p, 'utf8'), '变异没有命中');
  const hit = staleStopWords({ [p]: one });
  assert.deepEqual([hit.length, hit[0].startsWith('harness/taskpane/model.js:')], [1, true], '变异体：' + hit.join());
});
// ---- 跳回某一行的入口退役：动态页 / 目录页（点活动行、待办行跳回消息流）随页面一起没了 ----

test('会话流不再有「跳到某一行并闪一下」的 reveal，会话页也没有转调它的 _hgJumpRow：唯一的消费者是退役的动态页', () => {
  const CV = read('harness/flow/convhost.js');
  assert.equal(/function reveal\(/.test(CV), false, 'convhost.js 里没有 reveal');
  assert.equal(/\breveal[,:]/.test(CV), false, '宿主交出来的入口里没有 reveal');
  assert.ok(!read('harness/panel.js').includes('_hgJumpRow'), '会话页没有跳行入口');
  const CSS = fs.readFileSync(path.join(projectRoot, 'web', 'style', 'flow.css'), 'utf8');
  assert.equal(CSS.includes('[data-fl-flash]'), false, '闪一下的样式随入口一起退役');
  assert.equal(fs.readFileSync(path.join(projectRoot, 'web', 'style', 'base.css'), 'utf8').includes('hgDynJump'), false);
});

// ---- v4main 的 replay 钩子：只记子智能体的回放档 ----

/** 把 v4main.js 的 replay 钩子切出来真跑：addReplay 用真函数，派生账写进假仓库。 */
function replayRig(opt = {}) {
  const V4 = read('harness/v4main.js');
  let body = cut(V4, '      replay: function (rows, added) {', '\n      },');
  if (opt.mut) body = mutant(body, opt.mut[0], opt.mut[1]);
  const d = { agentsRpl: opt.rpl ? opt.rpl.slice() : [] };
  const HG = { todos: null, agents: {} };
  const calls = { status: 0 };
  const api = new Function('_hgDyn', '_HG', 'addReplay', '_peerDesc', 'renderSideStatus',
    'return {' + body + '\n};')(() => d, HG, addReplay, () => '', () => { calls.status++; });
  const descs = () => [...d.agentsRpl].map((x) => x.desc);
  return { api, d, HG, calls, descs };
}

test('v4main 的 replay 钩子：只记子智能体的回放档——快照整份换、往前取页只并新来的；每趟记一拍；不再往界面状态里写待办清单', () => {
  const task = (rowId, desc) => ({ rowId, kind: 'tool_call', tool: 'Task', status: 'success', input: { description: desc, subagent_type: 'Explore' } });
  const todo = (rowId, content) => ({ rowId, kind: 'tool_call', tool: 'TodoWrite', status: 'success', input: { todos: [{ content, status: 'pending' }] } });
  const older = [task(30, '更早的事'), todo(31, '旧事')];
  const full = [task(90, '旧事'), todo(101, '今日事'), task(100, '今日事')];
  // 快照：手里的回放档整份换掉
  const a = replayRig({ rpl: [{ type: 'Explore', desc: '上一场的', replay: true, done: true, t0: 0, doneAt: 1 }] });
  a.api.replay(full, false);
  assert.deepEqual(a.descs(), ['旧事', '今日事'], '快照：整份换；TodoWrite 的行不进回放档');
  assert.deepEqual([a.HG.todos, a.HG.agents], [null, {}], '待办清单不再由会话流记（任务管理面板问后端要）');
  assert.equal(a.calls.status, 1, '记了一拍：任务管理面板的「子智能体」分栏靠它知道回放档换了');
  // 往前取页（added）：只并新来的
  a.api.replay(older, true);
  assert.deepEqual(a.descs(), ['旧事', '今日事', '更早的事'], '往前取页：只并新来的那几行');
  assert.equal(a.calls.status, 2, '两趟都记了这一拍');
  // 对照（变异）：往前取页也整份换——手里的回放档被更早的一页冲掉，面板里刚才那几个子智能体没了
  const bad = replayRig({ mut: ['          if (!added) d.agentsRpl = [];\n', '          d.agentsRpl = [];\n'] });
  bad.api.replay(full, false);
  bad.api.replay(older, true);
  assert.deepEqual(bad.descs(), ['更早的事'], '变异体：往前取页把回放档整份冲掉了');
  // 对照（变异）：不记一拍——面板不知道回放档换了
  const mute = replayRig({ mut: ['          renderSideStatus();\n', ''] });
  mute.api.replay(full, false);
  assert.equal(mute.calls.status, 0, '变异体：没记一拍');
});
