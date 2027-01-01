// 子代理窗格（harness/flow/ 的 subshape、agentfile 与宿主里子窗格那一侧；会话流那一侧交出去的子代理帧）：子代理的
// 投影怎么翻成会话流的行形态、同套组件在窗格里画出什么、子代理的档案怎么落。
// 超大会话上「子形态与主形态逐回合对得上」在 big-session.test.mjs 里，两个数据源各一份。
// 每条带变异对照。只依赖 Node 内置模块与工程 vendor，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { MD_BLOCK_STARTS } from './helpers/ask-md-stub.mjs';
import { install } from './helpers/fake-dom.mjs';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { cut, mutant as mutantSrc, run } from './helpers/async-rig.mjs';

const ROOT = projectRoot;
const read = (rel) => fs.readFileSync(path.join(ROOT, 'web/js', rel), 'utf8').replace(/\r\n/g, '\n');

// 宿主里会碰界面的几个依赖换成替身：只记调用
stubWeb('core/util.js', 'export const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;")\n'
  + '  .replace(/>/g, "&gt;").replace(/"/g, "&quot;");\nexport const showBanner = () => {};\n');
// Markdown 取实例与围栏归一化走真的（base.js），省掉的只有出 HTML 之后那几步改 DOM 的——它们要真界面
stubWeb('harness/ask-md.js',
  "import MarkdownIt from '../../../vendor/markdown-it/dist/markdown-it.min.js';\n"
  + "import { _harnessMdInstance, _hgNormalizeFences } from './base.js';\n"
  + 'window.markdownit = MarkdownIt;\n'
  + MD_BLOCK_STARTS
  + 'export function renderMd(text) {\n'
  + '  const md = _harnessMdInstance();\n'
  + "  return md ? md.render(_hgNormalizeFences(text || '')) : '<p>' + esc(text) + '</p>';\n"
  + '}\n'
  + 'export const _codeLazyEnhance = () => {};\nexport const codeBlockEnhance = () => {};\n'
  + "export function attChipsHtml() { return ''; }\nexport function copyText() { return Promise.resolve(true); }\n");
stubWeb('harness/fx.js', 'export const _hgCtxKey = (sid) => "ctx:" + sid;\n');
stubWeb('harness/agentslot.js', [
  'export const lived = [];',
  'export let sink = null;',
  'export function setAgentLiveSink(fn) { sink = fn; }',
  'export function agentLiveTo(pid, txt) { lived.push([pid, txt]); return true; }',
].join('\n'));
stubWeb('harness/v4paint.js', [
  'export const paints = [];',
  'export function paintUsage() {}',
  'export function paintSessionState(store, patch, full, mem, onCompact) { paints.push({ patch, full, onCompact }); }',
].join('\n'));

install();
const render = await serverRenderer();
const { createElement } = await import('react');
const { createSubShape, liveLine, emptyNote, watchStep, subStateWord, STREAM_FIELDS } = await web('harness/flow/subshape.js');
const { createNoteLog } = await web('harness/flow/notelog.js');
const { finalAgents, fileRunning, closeAgent } = await web('harness/flow/agentfile.js');
const { convModel } = await web('harness/flow/convmodel.js');
const { createSubSide, createMainSide } = await web('harness/flow/convhost.js');
const { FlowCtx, MarkRow } = await web('harness/flow/bits.js');
const { SubFlow } = await web('harness/flow/subflow.js');
const { Turn, TurnItem } = await web('harness/flow/turn.js');
const { viewMem } = await web('harness/flow/viewmem.js');
const { agentLive } = await web('harness/flow/agtlive.js');
const { _HG } = await web('harness/base.js');
const slot = await web('harness/agentslot.js');
const paints = (await web('harness/v4paint.js')).paints;
const { WATCH_SILENT_MS, WATCH_DEAD_MS, WATCH_EMPTY_MS } = await web('harness/flow/subshape.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(rel, from, to) {
  const src = read(rel);
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 70));
  return loadSource(bad + '\n// ' + Math.random() + '\n', rel);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---- 翻译层 ----

const T0 = 1730000000000;
/** 子代理投影里的行（服务端出的形态）：行上没有回合号——都是同一个。行号从 1 起。 */
const subRow = () => {
  let n = 0;
  return (kind, at, f) => Object.assign({ rowId: ++n, turnId: 's', kind, at, atSeq: n }, f);
};
// 三轮：前两轮各是一条派发消息、一条思考、一个工具、一条正文，都做完了；第三轮刚起跑
const threeRounds = (r) => [
  r('user_input', T0, { text: '第一趟任务' }),
  r('reasoning', T0 + 1000, { text: '想一想', model: 'm1' }),
  r('tool_call', T0 + 2000, { tool: 'Read', input: { file_path: 'a.js' }, status: 'success', endedAt: T0 + 3000 }),
  r('assistant_text', T0 + 4000, { text: '第一趟的结论', model: 'm1' }),
  r('user_input', T0 + 60000, { text: 'The coordinator sent a message while you were working:\n再跑一趟' }),
  r('reasoning', T0 + 61000, { text: '再想想', model: 'm1' }),
  r('tool_call', T0 + 62000, { tool: 'Bash', input: { command: 'ls' }, status: 'success', endedAt: T0 + 63000 }),
  r('assistant_text', T0 + 64000, { text: '第二趟的结论', model: 'm1' }),
  r('user_input', T0 + 120000, { text: '第三趟任务' }),
  r('reasoning', T0 + 121000, { text: '想想', model: 'm2' }),
];
const RUN = { done: false, final: '', err: false };
const DONE = { done: true, final: '第三趟的结论', err: false, _doneAt: T0 + 130000 };
const kinds = (out) => out.rows.map((x) => x.kind);
const heads = (out) => out.rows.filter((x) => x.kind === 'turn_header');

test('快照翻成会话流的行形态：每条派发消息开一个回合、回合开头补一条头；行是投影里那一行的整行拷贝', async () => {
  const rows = threeRounds(subRow());
  const out = createSubShape().snapshot({ rows, state: RUN });
  assert.deepEqual(kinds(out), ['turn_header', 'user_input', 'reasoning', 'tool_call', 'assistant_text',
    'turn_header', 'user_input', 'reasoning', 'tool_call', 'assistant_text', 'turn_header', 'user_input', 'reasoning']);
  assert.deepEqual(out.rows.map((x) => x.turnId), ['s1', 's1', 's1', 's1', 's1', 's2', 's2', 's2', 's2', 's2', 's3', 's3', 's3']);
  // 中间几轮按各自末行的时刻定格；最后一轮在跑，没有结束时刻
  assert.deepEqual(heads(out).map((h) => [h.state, h.startedAt, h.endedAt, h.activeMs, h.model]),
    [['success', T0, T0 + 4000, 4000, 'm1'], ['success', T0 + 60000, T0 + 64000, 4000, 'm1'], ['running', T0 + 120000, 0, 0, 'm2']]);
  // 合成的头排在回合第一行之前
  assert.ok(out.rows[0].rowId < rows[0].rowId && out.rows[10].rowId > rows[7].rowId && out.rows[10].rowId < rows[8].rowId);
  assert.deepEqual([out.state.busy, out.state.done, out.state.model, out.state.note], [true, false, 'm2', '']);
  assert.equal(out.state.curTurn, undefined, '不给「当前回合号」：给了的话每开一轮展示模型的记忆键就变、全部重算');
  assert.deepEqual(out.turns.map((x) => [x.t, x.f, x.u]), [['s1', 1, 1], ['s2', 5, 5], ['s3', 9, 9]]);
  // 行是投影里那一行的整行拷贝：字段都在译文自己身上（拿投影行当原型的话每行各不相同，读字段全走慢路径），只改了
  // 回合号（和派发消息的正文）；投影里的行没被动
  assert.equal(Object.getPrototypeOf(out.rows[2]), Object.prototype);
  assert.deepEqual(Object.keys(out.rows[2]), Object.keys(rows[1]));
  assert.equal(out.rows[2].text, '想一想', '字段读得到');
  assert.equal(rows[1].turnId, 's', '投影里的行没被动');
  // 对照：派发消息不开新回合
  const bad = await mutant('harness/flow/subshape.js', 'if (!r || isOpening(row)) {', 'if (!r) {');
  const one = bad.createSubShape().snapshot({ rows: threeRounds(subRow()), state: RUN });
  assert.equal(one.rows.filter((x) => x.kind === 'turn_header').length, 1, '变异体：只有第一行开了一个回合');
  assert.deepEqual([...new Set(one.rows.map((x) => x.turnId))], ['s1']);
});

test('同一行永远翻成同一个对象：行上就地改了的照旧读最新的，整行换了对象才换，换一份快照全部重翻', async () => {
  const sh = createSubShape();
  const rows = threeRounds(subRow());
  const a = sh.snapshot({ rows, state: RUN }).rows;
  const b = sh.snapshot({ rows, state: RUN }).rows;
  assert.ok(a.length === b.length && a.every((x, i) => x === b[i]), '投影没动：逐行同一个对象（头与结论行也是）');
  rows[9].text += '，又想了一段';                      // 逐字追加：数据层就地改
  const c = sh.snapshot({ rows, state: RUN }).rows;
  assert.equal(c[c.length - 1].text, '想想，又想了一段');
  assert.ok(c.every((x, i) => x === b[i]), '就地改的不换对象');
  const rows2 = rows.slice();
  rows2[9] = Object.assign({}, rows[9], { text: '定稿' });   // 整行更新：数据层换了一个对象
  const d = sh.snapshot({ rows: rows2, state: RUN }).rows;
  assert.equal(d[d.length - 1].text, '定稿');
  assert.notEqual(d[d.length - 1], c[c.length - 1], '换了对象的那一行重翻');
  assert.ok(d.slice(0, -1).every((x, i) => x === c[i]), '别的行不动');
  const e = sh.snapshot({ rows: threeRounds(subRow()), state: RUN }).rows;
  assert.ok(e.length === d.length && e.every((x, i) => (x.kind === 'turn_header' ? x === d[i] : x !== d[i])),
    '换了一份快照（全新的行对象）：行全部重翻；合成的头内容没变，还是同一个对象');
  // 对照：每次都新建行对象
  const bad = await mutant('harness/flow/subshape.js', 'const out = e.out;', 'const out = shape(row, r.turn);');
  const sh2 = bad.createSubShape();
  const r2 = threeRounds(subRow());
  const f = sh2.snapshot({ rows: r2, state: RUN }).rows;
  const g = sh2.snapshot({ rows: r2, state: RUN }).rows;
  assert.ok(f.some((x, i) => x !== g[i]), '变异体：投影没动也换了对象——展示模型靠引用认「这一帧没点名的回合」，这样每帧都全量重算');
});

test('投影行上的流式字段是就地追加的（对象不换）：每趟翻的时候译文跟上；只有逐字的那一帧仓库不重算、先让翻译层补；认的字段与投影协议是同一份', async (t) => {
  const rows = threeRounds(subRow());
  const sh = createSubShape();
  const at = (out, rowId) => out.find((x) => x.rowId === rowId);     // 翻出来的行里夹着合成的回合头：按行号找
  const a = sh.snapshot({ rows, state: RUN }).rows;
  const think = rows[9];
  think.text += '，又想了一段';
  think.inputText = '命令敲了一半';                 // 工具入参的流式路径：这里只验它也跟
  const b = sh.snapshot({ rows, state: RUN }).rows;
  assert.deepEqual([at(b, think.rowId).text, at(b, think.rowId).inputText], ['想想，又想了一段', '命令敲了一半'], '翻的时候对上了');
  assert.ok(b.every((x, i) => x === a[i]), '还是同一批对象（只改值）');
  // 对照：翻的时候不对
  const bad = await mutant('harness/flow/subshape.js', 'if (e && e.src === row) syncStream(e);', 'if (e && e.src === row) { /* 不对 */ }');
  const r2 = threeRounds(subRow());
  const q = bad.createSubShape();
  q.snapshot({ rows: r2, state: RUN });
  r2[9].text += '，又想了一段';
  assert.equal(at(q.snapshot({ rows: r2, state: RUN }).rows, r2[9].rowId).text, '想想', '变异体：译文停在上一次见到的文本');
  // 仓库带着翻译层：只有逐字追加的那一帧不重算展示单元，译文由仓库先让翻译层补
  const thinkIn = (unit) => {
    const stack = unit.items.slice();
    while (stack.length) {
      const it = stack.shift();
      if (it.type === 'think') return it;
      if (it.items) stack.unshift(...it.items);
    }
    return null;
  };
  // 末轮那条思考行逐字追加一截：行上的文本就地改，再推一帧只有这一条增量的
  const stream = (w, piece) => {
    const row = w.store.snap.rows[9];
    row.text += piece;
    w.store.push({ kind: 'deltas', deltas: [{ op: 'row.delta', rowId: row.rowId, path: 'text', append: piece }] });
  };
  const w = subWorld(t, threeRounds(subRow()), RUN);
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  const first = thinkIn(lastTurn(w.model));
  stream(w, '，又');
  assert.deepEqual([thinkIn(lastTurn(w.model)), thinkIn(lastTurn(w.model)).row.text, w.model.live.get()],
    [first, '想想，又', 1], '逐字的那一帧：条目没换、文本跟上了');
  // 对照：仓库不让翻译层补
  const quiet = await mutant('harness/flow/convmodel.js', 'if (shape && shape.sync) shape.sync(deltas);', '');
  const w2 = subWorld(t, threeRounds(subRow()), RUN, quiet.convModel);
  w2.store.push({ kind: 'snapshot', snap: w2.store.snap });
  stream(w2, '，又');
  assert.equal(thinkIn(lastTurn(w2.model)).row.text, '想想', '变异体：逐字的那一帧文本停在原地');
  // 认的字段与投影协议是同一份
  const paths = /STREAM_PATH_LIST = \[([^\]]*)\]/.exec(fs.readFileSync(path.join(ROOT, 'web/js/harness/v4proto.js'), 'utf8'));
  assert.ok(paths, '对照自己失效了：投影协议的流式路径表认不出来');
  assert.deepEqual(STREAM_FIELDS, paths[1].split(',').map((x) => x.trim().replace(/['"]/g, '')));
});

test('结论补成最后一轮的最后一条正文：正文就是它的不补；正文顶到字数上限又是结论的开头，只画结论；正文是中途说明的各画各的', async () => {
  const sh = createSubShape();
  const rows = threeRounds(subRow());
  const out = sh.snapshot({ rows, state: DONE });
  const last = out.rows[out.rows.length - 1];
  assert.deepEqual([last.kind, last.turnId, last.text, last.model, last.rowId], ['assistant_text', 's3', '第三趟的结论', 'm2', rows[9].rowId + 0.25]);
  assert.deepEqual([heads(out)[2].state, heads(out)[2].endedAt], ['success', T0 + 130000], '定稿之后最后一轮的头也定格');
  assert.equal(out.state.done, true);
  assert.equal(out.state.busy, false);
  // 正文就是结论
  const same = rows.slice();
  same[9] = Object.assign({}, rows[9], { kind: 'assistant_text', text: '第三趟的结论\n' });
  const b = sh.snapshot({ rows: same, state: DONE }).rows;
  assert.equal(b[b.length - 1].text, '第三趟的结论\n', '不另补一条');
  assert.equal(b.length, out.rows.length - 1, '不补那一条');
  // 正文是结论被截断的那一截（服务端把正文行截到两千字）
  const cut = '字'.repeat(2000);
  const rows3 = rows.slice();
  rows3[9] = Object.assign({}, rows[9], { kind: 'assistant_text', text: cut });
  const c = sh.snapshot({ rows: rows3, state: Object.assign({}, DONE, { final: cut + '还有尾巴' }) }).rows;
  assert.equal(c.filter((x) => x.kind === 'assistant_text').length, 3, '那一截不画');
  // 末尾三样：这一轮的头、派发消息、结论——那一截正文不在
  assert.deepEqual(c.slice(-3).map((x) => x.kind), ['turn_header', 'user_input', 'assistant_text']);
  assert.equal(c[c.length - 1].text.slice(2000), '还有尾巴');
  // 正文是中途说明、结论另有一份：两条都画
  const mid = rows.slice();
  mid[9] = Object.assign({}, rows[9], { kind: 'assistant_text', text: '我先看了一眼，报告在下面' });
  const d = sh.snapshot({ rows: mid, state: DONE }).rows;
  assert.deepEqual(d.slice(-2).map((x) => x.text), ['我先看了一眼，报告在下面', '第三趟的结论']);
  // 对照：不看正文是不是已经就是结论
  const bad = await mutant('harness/flow/subshape.js', 'if (a === b) return null;', '');
  const twice = bad.createSubShape().snapshot({ rows: same, state: DONE }).rows;
  assert.deepEqual(twice.slice(-2).map((x) => x.text.trim()), ['第三趟的结论', '第三趟的结论'], '变异体：同一条结论画了两遍');
});

test('续派消息去掉协调者的包装；压缩续接的总结也是用户消息，但它并进所在的回合', async () => {
  const r = subRow();
  const CONT = 'This session is being continued from a previous conversation that ran out of context';
  const out = createSubShape().snapshot({ rows: [
    r('user_input', T0, { text: '第一趟任务' }),
    r('assistant_text', T0 + 1000, { text: '中途压缩了' }),
    r('user_input', T0 + 2000, { text: CONT + '……总结' }),
    r('assistant_text', T0 + 3000, { text: '压缩之后接着做' }),
    r('user_input', T0 + 5000, { text: 'The coordinator sent a message while you were working:\n再跑一趟' }),
    r('reasoning', T0 + 6000, { text: '再想想' }),
  ], state: RUN });
  // 头、派发消息、正文、总结、压缩后的正文；头、续派消息、思考
  assert.deepEqual(kinds(out), ['turn_header', 'user_input', 'assistant_text', 'user_input', 'assistant_text', 'turn_header', 'user_input', 'reasoning']);
  assert.deepEqual(out.rows.map((x) => x.turnId), ['s1', 's1', 's1', 's1', 's1', 's2', 's2', 's2']);
  assert.equal(out.rows[6].text, '再跑一趟', '窗格里只给人看原文（包装连它后面的换行一起剥掉）');
  assert.equal(out.rows[1].text, '第一趟任务', '首轮的派发消息原样');
  assert.deepEqual(out.turns.map((x) => x.t), ['s1', 's2'], '清单里只有真开口的回合');
  // 对照：包装不剥
  const bad = await mutant('harness/flow/subshape.js', ".replace(COORD, '')", '');
  const r2 = subRow();
  const wrapped = bad.createSubShape().snapshot({ rows: [r2('user_input', T0, { text: 'The coordinator sent a message while you were working:\n再跑一趟' })], state: RUN });
  assert.ok(wrapped.rows[1].text.startsWith('The coordinator'), '变异体：包装留在了气泡里');
});

test('主窗说它结束了：子投影自己没给终态时按主窗说的定；子投影给了的以它为准；告知之后又有行到的，告知作废', async () => {
  const sh = createSubShape();
  const rows = threeRounds(subRow());
  sh.snapshot({ rows, state: RUN });
  sh.settle(true, '主窗转述的结论');
  const told = sh.snapshot({ rows, state: RUN });
  assert.deepEqual([told.state.done, told.state.err, told.state.final, heads(told)[2].state], [true, true, '主窗转述的结论', 'error']);
  assert.equal(told.rows[told.rows.length - 1].text, '主窗转述的结论');
  // 子投影自己的终态先到：它才是这份投影的事实
  const own = sh.snapshot({ rows, state: DONE });
  assert.deepEqual([own.state.done, own.state.err, own.state.final], [true, false, '第三趟的结论']);
  // 告知之后又有行到了（续派的新一轮）：不能再按上一次告知的定
  const sh2 = createSubShape();
  const before = threeRounds(subRow());
  sh2.snapshot({ rows: before, state: RUN });
  sh2.settle(false, '主窗转述的结论');
  const after = before.concat([subRow()( 'user_input', T0 + 200000, { text: '第四趟' })]);
  after[after.length - 1].rowId = 11;
  const next = sh2.snapshot({ rows: after, state: Object.assign({}, RUN, { final: '' }) });
  assert.deepEqual([next.state.done, heads(next)[3].state, next.rows[next.rows.length - 1].kind], [false, 'running', 'user_input']);
  // 对照：子投影自己给了终态也还被主窗说的盖着
  const bad = await mutant('harness/flow/subshape.js', 'if (told && (st.done || lastRowId > told.at)) told = null;', 'if (false) told = null;');
  const sh3 = bad.createSubShape();
  sh3.snapshot({ rows, state: RUN });
  sh3.settle(true, '主窗转述的结论');
  assert.equal(sh3.snapshot({ rows, state: DONE }).state.err, true, '变异体：子投影说没出错，窗格里仍按出错了画');
});

test('主窗说这个子代理是被叫停的：窗格头写「已停止」，那一轮的头也是已停止，不算出错也不算做完', async () => {
  const sh = createSubShape();
  const rows = threeRounds(subRow());
  sh.snapshot({ rows, state: RUN });
  sh.settle(false, '', true);
  const told = sh.snapshot({ rows, state: RUN });
  assert.deepEqual([told.state.done, told.state.stopped, told.state.err, heads(told)[2].state, subStateWord(told.state, false)],
    [true, true, false, 'cancelled', '已停止']);
  assert.deepEqual([told.state.final, told.rows.length], ['', rows.length + 3], '被叫停的没有结论可补：只多出每轮前面的一条头');
  // 对照：「被叫停」没记到那一轮上——窗格头写着已停止，那一轮的头却按做完画
  const bad = await mutant('harness/flow/subshape.js', 'if (own && settled && stopped) own.stopped = true;', '');
  const sh2 = bad.createSubShape();
  sh2.snapshot({ rows, state: RUN });
  sh2.settle(false, '', true);
  const b = sh2.snapshot({ rows, state: RUN });
  assert.deepEqual([b.state.stopped, heads(b)[2].state], [true, 'success'], '变异体：头是做完');
});

test('主窗说主代理发了消息：窗格里立刻有那条消息、开新的一轮；子投影里对应的那一条到了就换成它；同一句话只算一次', async () => {
  const sh = createSubShape();
  // 前两轮做完了、第三轮在跑，主代理这时给它续派
  const rows = threeRounds(subRow());
  sh.snapshot({ rows, state: RUN });
  assert.deepEqual([sh.incoming('  再看一眼\n细节再说  ', T0 + 130000), sh.incoming('再看一眼\n细节再说', T0 + 130000)],
    [true, false], '同一句告知两次只算一次');
  const live = sh.snapshot({ rows, state: RUN });
  const tail = live.rows[live.rows.length - 1];
  assert.deepEqual([kinds(live).slice(-2), tail.text, tail.turnId, heads(live)[3].state, tail.at, tail.rowId, heads(live)[3].rowId, live.state.busy],
    [['turn_header', 'user_input'], '再看一眼\n细节再说', 's4', 'running', T0 + 130000, 11.25, 10.75, true], '原文照给（只去首尾空白），排在末行之后，这一轮在跑');
  assert.deepEqual(live.turns.map((x) => x.t), ['s1', 's2', 's3', 's4'], '清单里多出这一轮');
  // 子投影里那一条到了（带协调者的包装，行里压掉了空白）：合成的那条撤掉，换成投影里的——行号是它自己的
  const came = { rowId: 11, turnId: 's', kind: 'user_input', at: T0 + 130400, atSeq: 11, text: 'The coordinator sent a message while you were working: 再看一眼 细节再说' };
  const real = sh.snapshot({ rows: rows.concat([came]), state: RUN });
  assert.deepEqual([real.rows[real.rows.length - 1].text, real.rows[real.rows.length - 1].rowId, real.rows[real.rows.length - 1].at, heads(real).length],
    ['再看一眼 细节再说', 11, T0 + 130400, 4], '投影里那一条到了就换成它');
  // 对不上的不撤：投影里新到的是另一句话，告知的那条还排在最后
  const sh2 = createSubShape();
  sh2.snapshot({ rows, state: RUN });
  sh2.incoming('另一件事', T0 + 130000);
  const fourth = Object.assign({}, came, { text: '第四趟' });
  const other = sh2.snapshot({ rows: rows.concat([fourth]), state: RUN });
  assert.deepEqual([other.rows[other.rows.length - 1].text, heads(other).length, heads(other)[4].state], ['另一件事', 5, 'running']);
  // 主窗说它结束了、告知之后没有新行：来向消息那一轮照它说的定
  sh2.settle(true, '被停了');
  const stopped = sh2.snapshot({ rows: rows.concat([fourth]), state: RUN });
  const all = heads(stopped);
  assert.deepEqual([stopped.state.done, all.map((h) => h.state), stopped.rows[stopped.rows.length - 1].text, stopped.rows[stopped.rows.length - 1].rowId],
    [true, ['success', 'success', 'success', 'error', 'error'], '被停了', 12.5], '结论补在来向消息之后，行号与它那一轮的头错得开；被停时在跑的都记出错');
  // 对照：投影里那一条到了也不撤——同一句话画两遍
  const bad = await mutant('harness/flow/subshape.js', "if (!opens.some((text) => sameHead(text, pend[i].text))) continue;", 'continue;');
  const twice = bad.createSubShape();
  twice.snapshot({ rows, state: RUN });
  twice.incoming('再看一眼', T0 + 130000);
  assert.equal(twice.snapshot({ rows: rows.concat([Object.assign({}, came, { text: '再看一眼' })]), state: RUN }).rows.filter((x) => x.kind === 'user_input').length, 5,
    '变异体：同一句话画了两遍');
  // 对照：告知了也不合成那一行——窗格里没有这一轮
  const none = await mutant('harness/flow/subshape.js', 'pend.forEach((n, i) => {', 'if (false) pend.forEach((n, i) => {');
  const gone = none.createSubShape();
  gone.snapshot({ rows, state: RUN });
  gone.incoming('再看一眼', T0 + 130000);
  assert.equal(gone.snapshot({ rows, state: RUN }).turns.length, 3, '变异体：续派的消息没进窗格');
});

test('来向消息被子投影里的那一行换掉时，告诉记账的那一头；没到的不告诉、同一件事只告诉一次', async () => {
  const told = [];
  const sh = createSubShape({ onTaken: (text) => told.push(text) });
  const rows = threeRounds(subRow());
  sh.snapshot({ rows, state: RUN });
  sh.incoming('再看一眼', T0 + 130000);
  sh.incoming('另一件事', T0 + 130000);
  assert.deepEqual(told, [], '投影里对应的那一行还没到：不告诉');
  const came = { rowId: 11, turnId: 's', kind: 'user_input', at: T0 + 130400, atSeq: 11,
                 text: 'The coordinator sent a message while you were working: 再看一眼 细节再说' };
  sh.snapshot({ rows: rows.concat([came]), state: RUN });
  assert.deepEqual(told, ['再看一眼'], '到了的那一条告诉了（告知时的原话）；没到的那条不告诉');
  sh.snapshot({ rows: rows.concat([came]), state: RUN });
  assert.deepEqual(told, ['再看一眼'], '同一件事只告诉一次');
  // 不给回调也照常工作
  const plain = createSubShape();
  plain.snapshot({ rows, state: RUN });
  plain.incoming('再看一眼', T0 + 130000);
  assert.equal(plain.snapshot({ rows: rows.concat([came]), state: RUN }).rows.filter((x) => x.kind === 'user_input').length, 4,
    '不给回调：对上的照样换成投影里那一条');
  // 对照：换掉的时候不告诉——账上那一条永远销不掉
  const bad = await mutant('harness/flow/subshape.js', '      if (onTaken) onTaken(taken);\n', '');
  const quiet = [];
  const q = bad.createSubShape({ onTaken: (text) => quiet.push(text) });
  q.snapshot({ rows, state: RUN });
  q.incoming('再看一眼', T0 + 130000);
  q.snapshot({ rows: rows.concat([came]), state: RUN });
  assert.deepEqual(quiet, [], '变异体：换掉了也不告诉');
});

test('来向消息的账：代理号、调用号、桥到它的调用号都算它的；按记下的先后交；子投影里那一行到了才销；同一句只记一次', async () => {
  const log = createNoteLog();
  const bridge = { 'task-9': 'agentA' };          // 调用号 → 代理号
  assert.deepEqual([log.put('task-9', '  去看看 '), log.put('task-9', '去看看'), log.put('agentA', '再看一眼'),
                    log.put('', '有键才记'), log.put('agentA', '   ')],
    [true, false, true, false, false], '记上的返回真；同一句第二次、空键、空话不记');
  assert.deepEqual(log.due('agentA', 'task-9', bridge), ['去看看', '再看一眼'],
    '发出时一个用调用号一个用代理号、开窗格时用的键是调用号：都是它的，按先后');
  assert.deepEqual(log.due('agentA', '', bridge), ['去看看', '再看一眼'], '不传这次的键，桥到它的调用号也算');
  assert.deepEqual([log.due('agentB', 'task-77', bridge), log.due('agentA', 'task-8', {})],
    [[], ['再看一眼']], '别的子代理拿不到（拿它自己的键来问）；没有桥就只认代理号本身');
  assert.deepEqual([log.taken('agentA', '再看一眼', bridge), log.taken('agentA', '去看看', bridge),
                    log.due('agentA', '', bridge), log.taken('agentA', '去看看', bridge)],
    [1, 1, [], 0], '子投影里那一行到了就销（按原话）；销完再销返回 0');
  // 同一句话两处记着（调用号一处、代理号一处）：一次销最早的那一条，另一条还在
  log.put('task-9', '继续');
  log.put('agentA', '继续');
  assert.deepEqual([log.taken('agentA', '继续', bridge), log.due('agentA', '', bridge), log.taken('agentA', '继续', bridge), log.due('agentA', '', bridge)],
    [1, ['继续'], 1, []]);
  log.put('agentA', '最后一条');
  log.clear();
  assert.deepEqual(log.due('agentA', '', bridge), [], '切会话一次清');
  // 对照：销账不看是谁的——别的子代理的那一条被销掉
  const bad = await mutant('harness/flow/notelog.js', "rows.findIndex((r) => r.text === t && mine(r, aid, '', bridge))", "rows.findIndex((r) => r.text === t)");
  const b = bad.createNoteLog();
  b.put('agentB', '继续');
  assert.equal(b.taken('agentA', '继续', {}), 1, '变异体：别的子代理的那一条被销了');
  // 宿主把两头接上：翻译层换掉一条就告诉会话页，会话页销账（视图重建之后账上没销的会再交一遍，所以销账只能认这一处）
  assert.ok(read('harness/flow/convhost.js').includes('onTaken: (text) => callHook(hooks.noteTaken, sub.agent, text),')
            && read('harness/v4main.js').includes('noteTaken: function (agent, text) { v4SubNoteTaken(agent, text); }'),
    '对照自己失效了：来向消息销账的接线不在了');
});

test('来向消息那一轮的行号与上一轮的结论、各轮的头都错得开；上一轮定稿时的结论记着，续派之后补回上一轮', async () => {
  // 两轮都做完了、第二轮的结论补在末尾：主代理这时又续派，子投影还停在上一轮定稿的样子
  const rows = threeRounds(subRow()).slice(0, 8);
  const sh = createSubShape();
  const was = sh.snapshot({ rows, state: { done: true, final: '第二趟的结论：已完成', err: false, _doneAt: T0 + 64000 } });
  assert.deepEqual([was.rows[was.rows.length - 1].text, was.rows[was.rows.length - 1].rowId], ['第二趟的结论：已完成', 8.25], '对照的前提：结论补在末尾');
  sh.incoming('再看一眼', T0 + 200000);
  const live = sh.snapshot({ rows, state: { done: true, final: '', err: false } });
  assert.deepEqual([kinds(live).slice(-4), live.rows.slice(-4).map((x) => x.rowId), live.rows[live.rows.length - 3].text, heads(live)[2].state, live.state.done],
    [['assistant_text', 'assistant_text', 'turn_header', 'user_input'], [8, 8.25, 8.75, 9.25], '第二趟的结论：已完成', 'running', false],
    '上一轮的结论留在它自己那一轮里，来向消息开的那一轮排在最后、在跑');
  // 出错的上一轮：续派之后错还是它的
  // 定稿时刻与末行的时刻错开：续派之后这一轮的结束时刻换了算法，头要重算
  const over = { done: true, final: '', err: true, _doneAt: T0 + 65000 };
  const sh2 = createSubShape();
  sh2.snapshot({ rows, state: over });
  sh2.incoming('再看一眼', T0 + 200000);
  assert.deepEqual(heads(sh2.snapshot({ rows, state: over })).map((h) => h.state), ['success', 'error', 'running']);
  // 对照：上一轮定稿时的结论没趁它还是最后一轮的时候记下——续派之后它就没了
  const bad = await mutant('harness/flow/subshape.js', 'if (own && settled && final) kept.set(own.turn, final);', '');
  const lost = bad.createSubShape();
  lost.snapshot({ rows, state: { done: true, final: '第二趟的结论：已完成', err: false, _doneAt: T0 + 64000 } });
  lost.incoming('再看一眼', T0 + 200000);
  assert.deepEqual(kinds(lost.snapshot({ rows, state: { done: true, final: '', err: false } })).slice(-3), ['assistant_text', 'turn_header', 'user_input'],
    '变异体：续派之后上一轮的结论没了');
  // 对照：错记在「最后一轮」上——续派之后上一轮往后挪了一位，错挪到了新的一轮
  const bad2 = await mutant('harness/flow/subshape.js', "state: running ? 'running' : (rd.stopped ? 'cancelled' : (rd.err ? 'error' : 'success')),", "state: running ? 'running' : ((isLast && st.err) ? 'error' : 'success'),");
  const moved = bad2.createSubShape();
  moved.snapshot({ rows, state: over });
  moved.incoming('再看一眼', T0 + 200000);
  assert.deepEqual(heads(moved.snapshot({ rows, state: over })).map((h) => h.state), ['success', 'success', 'running'],
    '变异体：上一轮明明出错了，却画成了做完');
});

test('过程一行都没有：只有结论的给一个只装结论的回合；什么都没有的就是空的', () => {
  const only = createSubShape().snapshot({ rows: [], state: { done: true, final: '只有结论', _doneAt: T0 } });
  assert.deepEqual(kinds(only), ['turn_header', 'assistant_text']);
  assert.deepEqual([only.rows[0].state, only.rows[0].endedAt, only.rows[1].text, only.rows[1].turnId], ['success', T0, '只有结论', 's1']);
  assert.deepEqual(createSubShape().snapshot({ rows: [], state: { done: true } }).rows, []);
  assert.deepEqual(createSubShape().snapshot(null).rows, []);
});

test('最后一轮出错了头就是出错；还没定下来的头定格为做完；注记原样带在状态里', async () => {
  const sh = createSubShape();
  const rows = threeRounds(subRow());
  sh.setNote('一句说明');
  const err = sh.snapshot({ rows, state: { done: true, err: true, final: '' } });
  assert.deepEqual([heads(err)[2].state, err.state.err, err.state.note], ['error', true, '一句说明']);
  sh.setNote('');
  assert.equal(sh.snapshot({ rows, state: RUN }).state.note, '');
  const bad = await mutant('harness/flow/subshape.js', "state: running ? 'running' : (rd.stopped ? 'cancelled' : (rd.err ? 'error' : 'success')),", "state: 'success',");
  const wrong = bad.createSubShape().snapshot({ rows, state: RUN });
  assert.deepEqual(heads(wrong).map((h) => h.state), ['success', 'success', 'success'], '变异体：在跑的那一轮被画成做完了');
});

// ---- 展示模型仓库带着翻译层 ----

/** 一场子窗格的仓库：假 store，记下取页的调用。建出来的仓库用完就销毁。 */
function subWorld(t, rows, state, opt) {
  const Ctor = typeof opt === 'function' ? opt : (opt && opt.Ctor);       // 变异的仓库
  const listeners = [];
  const calls = { older: 0 };
  const shape = (opt && opt.shape) || createSubShape();                    // 变异的翻译层从这里给
  const store = {
    sid: 'sid1', topic: 'sub:agent1',
    snap: { rows, state, seq: 0, epoch: 'e1', older: true },
    subscribe(fn) { listeners.push(fn); return () => listeners.splice(listeners.indexOf(fn), 1); },
    push(ev) { for (const fn of listeners.slice()) fn(ev); },
    loadOlder() { calls.older++; return Promise.resolve(false); },
  };
  const model = (Ctor || convModel)(store, { shape, quiet: true, now: () => T0 + 400000 });
  t.after(() => model.dispose());
  const api = {
    store, calls, shape, model,
    // 照数据层的契约追加一行：换新数组，再推一帧
    add(row) {
      store.snap = Object.assign({}, store.snap, { rows: store.snap.rows.concat([row]) });
      store.push({ kind: 'deltas', deltas: [{ op: 'row.appended', row }] });
    },
    patch(patch) {
      store.snap = Object.assign({}, store.snap, { state: Object.assign({}, store.snap.state, patch) });
      store.push({ kind: 'deltas', deltas: [{ op: 'state.updated', patch }] });
    },
  };
  if (Ctor) api.Ctor = Ctor;
  return api;
}
const lastTurn = (m) => { const u = m.get().units; return u[u.length - 1]; };
const lastRow = (unit) => unit.items[unit.items.length - 1];

test('仓库带着翻译层：子代理的帧一路推过去，画面结构与主会话一样——新一轮开口时上一轮定格、定稿时结论落在末尾、续派后上一轮的结论留在它自己的回合里', async (t) => {
  const w = subWorld(t, threeRounds(subRow()), RUN);
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  assert.deepEqual(w.model.get().units.map((u) => [u.key, u.running]), [['s1', false], ['s2', false], ['s3', true]]);
  assert.deepEqual([w.model.get().hasSnap, w.model.get().older, w.model.get().state.done], [true, false, false]);
  const s1 = w.model.get().units[0];
  w.add({ rowId: 11, turnId: 's', kind: 'user_input', at: T0 + 200000, text: '第四趟' });
  let u = w.model.get().units;
  assert.deepEqual(u.map((x) => [x.key, x.running]), [['s1', false], ['s2', false], ['s3', false], ['s4', true]], '新一轮开口：上一轮的头跟着定格');
  assert.equal(u[2].endedAt, T0 + 121000, '上一轮按它末行的时刻定格');
  assert.equal(u[0], s1, '没点名的定格回合还是原来那个对象（不重新装配）');
  w.add({ rowId: 12, turnId: 's', kind: 'assistant_text', at: T0 + 201000, text: '我先看了一眼，报告在下面', model: 'm3' });
  w.patch({ done: true, final: '第四趟的结论', err: false, _doneAt: T0 + 202000 });
  u = w.model.get().units;
  assert.deepEqual([lastTurn(w.model).running, lastRow(lastTurn(w.model)).row.text, w.model.get().state.done], [false, '第四趟的结论', true]);
  assert.equal(lastRow(lastTurn(w.model)).row.rowId, 12.25, '结论是补出来的一行，排在它那一轮的末行之后');
  assert.deepEqual(u.map((x) => x.hasText), [true, true, false, true], '前两轮各有一条正文，第三轮只有思考，第四轮有中途的说明与结论');
  assert.equal(u[3].items.filter((x) => x.type === 'text').length, 2, '第四轮：中途的说明与结论各一条');
  w.patch({ done: false, final: '' });
  w.add({ rowId: 13, turnId: 's', kind: 'user_input', at: T0 + 300000, text: '再派一趟' });
  w.add({ rowId: 14, turnId: 's', kind: 'reasoning', at: T0 + 301000, text: '想', model: 'm3' });
  u = w.model.get().units;
  assert.deepEqual(u.map((x) => x.running), [false, false, false, false, true]);
  assert.deepEqual(u[3].items.map((x) => x.type), ['text', 'text'], '上一轮：中途的说明与结论各一条，都还在');
  assert.equal(lastRow(u[3]).row.text, '第四趟的结论', '上一轮的结论留在它自己的回合里');
  assert.equal(lastTurn(w.model).hasText, false);
  // 对照：翻译层不记着见过的结论（投影里只留最新那一份）
  const noKeep = await mutant('harness/flow/subshape.js', 'if (own && settled && final) kept.set(own.turn, final);', '');
  const w4 = subWorld(t, threeRounds(subRow()), RUN, { shape: noKeep.createSubShape() });
  w4.store.push({ kind: 'snapshot', snap: w4.store.snap });
  w4.add({ rowId: 11, turnId: 's', kind: 'user_input', at: T0 + 200000, text: '第四趟' });
  w4.add({ rowId: 12, turnId: 's', kind: 'assistant_text', at: T0 + 201000, text: '我先看了一眼，报告在下面' });
  w4.patch({ done: true, final: '第四趟的结论' });
  w4.patch({ done: false, final: '' });
  w4.add({ rowId: 13, turnId: 's', kind: 'user_input', at: T0 + 300000, text: '再派一趟' });
  assert.deepEqual(w4.model.get().units[3].items.map((x) => x.type), ['text'], '变异体：续派之后上一轮只剩中途的说明，结论没了');
  // 子代理的投影一次全给：前头没有页，就算快照上带着「还有更早的」也不往前取
  assert.equal(await w.model.loadOlder(), false);
  assert.equal(w.calls.older, 0);
  // 对照：仓库不认翻译层（直接拿投影的行算）
  const bad = await mutant('harness/flow/convmodel.js',
    'buildUnits(sh ? sh.rows : (snap.rows || []), sh ? sh.state : snap.state, at, memo, stale || undefined,\n      sh ? null : snap.gaps)',
    'buildUnits(snap.rows || [], snap.state, at, memo, stale || undefined, snap.gaps)');
  const w2 = subWorld(t, threeRounds(subRow()), RUN, bad.convModel);
  w2.store.push({ kind: 'snapshot', snap: w2.store.snap });
  assert.deepEqual(w2.model.get().units.map((x) => x.key), ['s'], '变异体：没有回合，也没有头');
  assert.equal(w2.model.get().units[0].header, null);
  // 对照：子窗格也往前取页
  const bad2 = await mutant('harness/flow/convmodel.js',
    'if (o.shape || !snap.older || !(snap.rows || []).length) { want.clear(); return Promise.resolve(false); }',
    'if (!snap.older || !(snap.rows || []).length) { want.clear(); return Promise.resolve(false); }');
  const w3 = subWorld(t, threeRounds(subRow()), RUN, bad2.convModel);
  w3.store.push({ kind: 'snapshot', snap: w3.store.snap });
  assert.equal(await w3.model.loadOlder(), false);
  assert.equal(w3.calls.older, 1, '变异体：去取了主会话的更早一页');
});

// ---- 小件：实况、注记、看门狗、状态词 ----

test('行到达时主窗里这个子代理那一行写的实况：思考、正文、工具各一句，别的行不写', async () => {
  assert.equal(liveLine({ kind: 'reasoning', text: '想一想' }), '思考中…');
  assert.equal(liveLine({ kind: 'assistant_text', text: '第一行的说明\n第二行还有\n' }), '正文 · 第一行的说明 第二行还有');
  assert.ok(/^读文件 · a\.js$|^Read · a\.js$|· a\.js$/.test(liveLine({ kind: 'tool_call', tool: 'Read', input: { file_path: 'a.js' }, status: 'running' })),
    '工具行：类别词 + 它读的那个文件');
  assert.equal(liveLine({ kind: 'user_input', text: '派发' }), '');
  assert.equal(liveLine(null), '');
  const bad = await mutant('harness/flow/subshape.js', "if (row.kind === 'reasoning') return '思考中…';", '');
  assert.equal(bad.liveLine({ kind: 'reasoning', text: '想一想' }), '', '变异体：思考行不写实况');
});

test('空窗格写的那一句：有结论的说行流用不上、在跑的说等转写、其余的如实说没有', async () => {
  assert.equal(emptyNote({ final: '结论' }, { running: true }), '行流不可用，已出示结论');
  assert.equal(emptyNote({}, { running: true }), '转写尚未生成——实况跟随中');
  assert.equal(emptyNote({}, { running: false }), '没有找到这个子代理的过程记录');
  assert.equal(emptyNote({}, null), '没有找到这个子代理的过程记录');
  assert.equal(emptyNote(undefined, undefined), '没有找到这个子代理的过程记录');
  const bad = await mutant('harness/flow/subshape.js', "if (agent && agent.running) return '转写尚未生成——实况跟随中';", '');
  assert.equal(bad.emptyNote({}, { running: true }), '没有找到这个子代理的过程记录', '变异体：还在跑的也说没有');
});

test('看门狗：空窗格太久重拿权威快照；在跑而太久没有新行的，连接死了才重对齐、连接活着只把账记到此刻', async () => {
  const now = 9_000_000;
  assert.equal(watchStep({ lastRowAt: 0, emptyAt: now - WATCH_EMPTY_MS - 1 }, { rows: false, running: true, frameAt: now, now }), 'empty');
  assert.equal(watchStep({ lastRowAt: 0, emptyAt: now - WATCH_EMPTY_MS + 500 }, { rows: false, running: true, frameAt: now, now }), '', '还没到时候');
  assert.equal(watchStep({ lastRowAt: 0, emptyAt: now - WATCH_EMPTY_MS - 1 }, { rows: true, running: true, frameAt: now, now }), '', '有行了就不是空窗格');
  const silent = now - WATCH_SILENT_MS - 1;
  assert.equal(watchStep({ lastRowAt: silent, emptyAt: 0 }, { rows: true, running: true, frameAt: now - WATCH_DEAD_MS - 1, now }), 'dead');
  assert.equal(watchStep({ lastRowAt: silent, emptyAt: 0 }, { rows: true, running: true, frameAt: now - 1000, now }), 'count');
  assert.equal(watchStep({ lastRowAt: silent, emptyAt: 0 }, { rows: true, running: false, frameAt: now - WATCH_DEAD_MS - 1, now }), '', '不在跑的不管');
  assert.equal(watchStep({ lastRowAt: now - 1000, emptyAt: 0 }, { rows: true, running: true, frameAt: 0, now }), '', '行没静默这么久');
  assert.equal(watchStep({ lastRowAt: 0, emptyAt: 0 }, { rows: true, running: true, frameAt: 0, now }), '', '还没记过行的不管');
  const bad = await mutant('harness/flow/subshape.js', "return (w.now - w.frameAt > WATCH_DEAD_MS) ? 'dead' : 'count';", "return 'dead';");
  assert.equal(bad.watchStep({ lastRowAt: silent, emptyAt: 0 }, { rows: true, running: true, frameAt: now - 1000, now }), 'dead', '变异体：连接活着也拆');
});

test('窗格头上的状态词', async () => {
  assert.deepEqual([subStateWord({ done: false }, true), subStateWord({ done: true, err: false }, false), subStateWord({ done: true, err: true }, false),
    subStateWord({ done: true, stopped: true }, false), subStateWord({ done: true, stopped: true, err: true }, false), subStateWord({}, false)],
    ['工作中', '已完成', '执行失败', '已停止', '已停止', ''], '被叫停的排在出错前面：叫停不是出错');
  const bad = await mutant('harness/flow/subshape.js', "return state.err ? '执行失败' : '已完成';", "return '已完成';");
  assert.equal(bad.subStateWord({ done: true, err: true }, false), '已完成', '变异体：出错了也写已完成');
  const bad2 = await mutant('harness/flow/subshape.js', "if (state.stopped) return '已停止';\n", '');
  assert.equal(bad2.subStateWord({ done: true, stopped: true }, false), '已完成', '变异体：被叫停的写成了已完成');
});

// ---- 档案链 ----

/** 假的档案入口：档案表是普通的对象，每一样调用都记下来。 */
function fakeFiles() {
  const calls = [];
  const files = {};
  const env = {
    file(tid) { calls.push(['file', tid]); return files[tid] || (files[tid] = {}); },
    resolve(key) { calls.push(['resolve', key]); return files[key] || null; },
    byAid(aid) { calls.push(['byAid', aid]); return files[aid] || null; },
    bridge(tid, aid) { calls.push(['bridge', tid, aid]); },
    open(tid) { calls.push(['open', tid]); },
    tabDone(f, err) { calls.push(['tabDone', f.tid, err]); },
    now: () => 5000,
  };
  return { env, calls, files };
}
const SUB = (f) => Object.assign({ kind: 'subagent', tid: 'call1', childTopic: 'sub:agentabcd', status: 'running' }, f);

test('增量帧里哪些是子代理的终态：运行中的、别的种类的行、没有调用号的都不算', async () => {
  const deltas = [
    { op: 'row.upserted', row: SUB({ status: 'success', summary: '做完了' }) },
    { op: 'row.upserted', row: SUB({ tid: 'call2', status: 'failed', summary: '炸了' }) },
    { op: 'row.upserted', row: SUB({ tid: 'call3', status: 'cancelled', stopped: true }) },
    { op: 'row.appended', row: SUB({ tid: 'call4' }) },
    { op: 'row.appended', row: { kind: 'tool_call', tid: 'call5', status: 'success' } },
    { op: 'row.appended', row: { kind: 'subagent', status: 'success' } },
    { op: 'state.updated', patch: { busy: false } },
  ];
  assert.deepEqual(finalAgents(deltas), [
    { tid: 'call1', aid: 'agentabcd', err: false, stopped: false, summary: '做完了' },
    { tid: 'call2', aid: 'agentabcd', err: true, stopped: false, summary: '炸了' },
    { tid: 'call3', aid: 'agentabcd', err: false, stopped: true, summary: '' },
  ]);
  assert.deepEqual(finalAgents([]), []);
  const bad = await mutant('harness/flow/agentfile.js', "if (!row.status || row.status === 'running') continue;", "if (!row.status) continue;");
  assert.equal(bad.finalAgents(deltas).length, 4, '变异体：运行中的那一帧也算终态——刚派出去的子代理立刻被落成已结束');
});

test('子代理起跑：建档、记键桥、把代理号给出去开窗格；已落定的终态不翻案；代理号不合法的不认', async () => {
  const f = fakeFiles();
  assert.equal(fileRunning(SUB({ agentType: 'Explore', summary: '去看看', at: T0 }), f.env), true);
  assert.deepEqual(f.files.call1, { type: 'Explore', desc: '去看看', t0: T0, taskId: 'agentabcd' });
  assert.ok(f.calls.some((c) => c[0] === 'bridge' && c[1] === 'call1' && c[2] === 'agentabcd'), '调用号 ↔ 代理号');
  assert.ok(f.calls.some((c) => c[0] === 'open' && c[1] === 'call1'), '代理号到手就开窗格');
  // 已经落定了的档案：这一支不写 done / doneAt
  f.files.call1.done = true;
  f.files.call1.doneAt = 1;
  f.files.call1.t0 = 7;
  f.calls.length = 0;
  fileRunning(SUB({ at: T0 }), f.env);
  assert.deepEqual([f.files.call1.done, f.files.call1.doneAt, f.files.call1.t0], [true, 1, 7], '终态与起跑时刻都是原来的');
  assert.equal(f.calls.filter((c) => c[0] === 'open').length, 1, '窗格该开就开（幂等的入口照样交过去）');
  // 行上的时刻读不出来：起跑时刻只能是此刻
  fileRunning(SUB({ tid: 'call9', at: '不是时刻' }), f.env);
  assert.equal(f.files.call9.t0, 5000);
  // 代理号不合法（包装的调用号、没解析出来的）：不记键桥、不开窗格
  f.calls.length = 0;
  fileRunning(SUB({ tid: 'call8', childTopic: 'sub:wrap-1' }), f.env);
  assert.deepEqual(f.calls.map((c) => c[0]), ['file'], '只建了档');
  assert.equal(f.files.call8.taskId, undefined);
  assert.equal(fileRunning({ kind: 'subagent', childTopic: 'sub:agentabcd' }, f.env), false, '没有调用号：什么都不做');
  const bad = await mutant('harness/flow/agentfile.js', 'a.t0 = a.t0 || toMs(row.at) || env.now();', 'a.t0 = toMs(row.at) || env.now();');
  const g = fakeFiles();
  g.files.call1 = { done: true, doneAt: 1, t0: 7 };
  bad.fileRunning(SUB({ at: T0 }), g.env);
  assert.equal(g.files.call1.t0, T0, '变异体：起跑时刻被后来的帧改写');
});

test('子代理终态：档案落定（错了、停了、结论摘要截到四百字）、tab 停转；已经落定的不重复落；完成得太快没建档的就地建', async () => {
  const f = fakeFiles();
  f.files.call1 = { type: 'Task' };
  const done = { tid: 'call1', aid: 'agentabcd', err: false, stopped: true, summary: '  结论的摘要  ' };
  assert.equal(closeAgent(done, f.env), true);
  assert.deepEqual(f.files.call1, { type: 'Task', done: true, doneAt: 5000, err: false, stopped: true, interrupted: true, result: '结论的摘要', taskId: 'agentabcd' });
  assert.deepEqual(f.calls.map((c) => c[0]), ['resolve', 'bridge', 'tabDone']);
  assert.equal(f.calls[2][2], false, 'tab 上不标出错');
  // 再来一回同一帧：档案不动；停 tab 的入口再交一次（已经在转的才重画）
  f.calls.length = 0;
  assert.equal(closeAgent(done, f.env), false);
  assert.deepEqual(f.calls.map((c) => c[0]), ['resolve', 'tabDone'], '档案不动');
  // 档案按代理号挂着（注册表同步过之后键是代理号）
  f.calls.length = 0;
  f.files.agentabcd = { type: 'Task', taskId: 'agentabcd' };
  assert.equal(closeAgent({ tid: 'call7', aid: 'agentabcd', err: true, stopped: false, summary: 'x'.repeat(450) }, f.env), true);
  assert.deepEqual([f.files.agentabcd.done, f.files.agentabcd.err, f.files.agentabcd.result.length, f.files.agentabcd.interrupted], [true, true, 400, false]);
  assert.deepEqual(f.calls.map((c) => c[0]), ['resolve', 'byAid', 'bridge', 'tabDone']);
  // 完成得太快，运行中的帧没来得及建档
  assert.equal(closeAgent({ tid: 'call5', aid: 'agentwxyz', err: false, stopped: false, summary: '' }, f.env), true);
  assert.deepEqual([f.files.call5.done, f.files.call5.taskId, f.files.call5.unresolved], [true, 'agentwxyz', undefined]);
  // 建了档却拿不到真身
  assert.equal(closeAgent({ tid: 'call6', aid: 'wrap-1', err: false, stopped: false, summary: '' }, f.env), true);
  assert.deepEqual([f.files.call6.done, f.files.call6.unresolved, f.files.call6.taskId], [true, true, undefined]);
  // 对照：已经落定的被再落一回
  const bad = await mutant('harness/flow/agentfile.js', 'if (a.done) { env.tabDone(f, !!a.err); return false; }', 'if (false) { env.tabDone(f, !!a.err); return false; }');
  const g = fakeFiles();
  g.files.call1 = { done: true, doneAt: 1, stopped: true };
  assert.equal(bad.closeAgent({ tid: 'call1', aid: 'agentabcd', err: false, stopped: false, summary: '后来才到的帧' }, g.env), true);
  assert.deepEqual([g.files.call1.doneAt, g.files.call1.stopped], [5000, false], '变异体：「用户主动停的」被迟到的帧改写了');
  // 档案是注册表先落定的：终态帧到了不改档案，把它的 tab 停下
  const e = fakeFiles();
  e.files.call1 = { done: true, doneAt: 1, err: true, result: '注册表说的结论' };
  const late = { tid: 'call1', aid: 'agentabcd', err: false, stopped: false, summary: '后来才到的帧' };
  assert.equal(closeAgent(late, e.env), false);
  assert.deepEqual([e.files.call1, e.calls.map((c) => c.slice(0, 2))],
    [{ done: true, doneAt: 1, err: true, result: '注册表说的结论' }, [['resolve', 'call1'], ['tabDone', 'call1']]], '档案不动，tab 按档案里记着的出错与否停转');
  assert.equal(e.calls[1][2], true);
  // 对照：档案已落定就什么都不做——tab 条上那个运行点一直转到回合结束
  const noStop = await mutant('harness/flow/agentfile.js', 'if (a.done) { env.tabDone(f, !!a.err); return false; }', 'if (a.done) return false;');
  const h = fakeFiles();
  h.files.call1 = { done: true, doneAt: 1, err: false };
  assert.deepEqual([noStop.closeAgent(late, h.env), h.calls.map((c) => c[0])], [false, ['resolve']], '变异体：tab 没人停');
});

// ---- 宿主里两侧的接线 ----

/** 建子窗格那一侧的接线：时钟由用例拨，看门狗的周期与等待的时长用短的。 */
function subSide(t, w, hooks, o = {}) {
  const clock = { at: o.t0 || 1_000_000 };
  const ac = new AbortController();
  const side = createSubSide(Object.assign({
    store: w.store, model: w.model, shape: w.shape, agent: 'agent1', hooks, signal: ac.signal,
    now: () => clock.at, watchMs: 1e9, grace: 20,
  }, o.side || {}));
  t.after(() => { side.close(); ac.abort(); });
  return { side, clock };
}

test('子窗格这一侧：主窗说主代理发了消息，窗格立刻多出一轮在跑；子投影里那一条到了就换成它；同一句再说一遍不动', async (t) => {
  const w = subWorld(t, threeRounds(subRow()), RUN);
  const { side, clock } = subSide(t, w, {});
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  const n = w.model.get().units.length;
  clock.at = T0 + 130000;
  side.note('  再看一眼  ');
  let u = w.model.get().units;
  assert.deepEqual([u.length, u.map((x) => x.running), lastTurn(w.model).rows.map((x) => [x.rowId, x.text]), lastTurn(w.model).items.length, w.model.get().state.done],
    [n + 1, [false, false, false, true], [[10.75, undefined], [11.25, '再看一眼']], 0, false], '告知一到就重算：新的一轮只有这条派发消息，在跑');
  const again = w.model.get();
  side.note('再看一眼');
  assert.equal(w.model.get(), again, '同一句再说一遍：没东西变，不重算');
  w.add({ rowId: 11, turnId: 's', kind: 'user_input', at: T0 + 130400, text: 'The coordinator sent a message while you were working:\n再看一眼' });
  u = w.model.get().units;
  assert.deepEqual([u.length, lastTurn(w.model).rows.map((x) => x.rowId), w.model.get().state.done], [n + 1, [10.5, 11], false], '投影里那一条到了：换成它，还是这一轮');
  // 对照：告知了不重算——窗格里要等子投影自己那一行
  const bad = await mutant('harness/flow/convhost.js', 'if (o.shape.incoming(text, now())) o.model.reshape();', 'o.shape.incoming(text, now());');
  const w2 = subWorld(t, threeRounds(subRow()), RUN);
  const ac = new AbortController();
  const s2 = bad.createSubSide({ store: w2.store, model: w2.model, shape: w2.shape, agent: 'agent1', hooks: {}, signal: ac.signal, watchMs: 1e9, grace: 20 });
  t.after(() => { s2.close(); ac.abort(); });
  w2.store.push({ kind: 'snapshot', snap: w2.store.snap });
  s2.note('再看一眼');
  assert.equal(w2.model.get().units.length, 3, '变异体：告知到了窗格不动');
});

test('子窗格这一侧：空窗格按档案写一句说明，行到了就摘掉；每条到达的行把实况交给主窗里它那一行、把实跑的模型写回档案', async (t) => {
  const w = subWorld(t, [], RUN);
  const seen = { models: [] };
  const { side } = subSide(t, w, {
    agentInfo: (a) => (a === 'agent1' ? { running: true } : null),
    agentModel: (a, m) => seen.models.push([a, m]),
  });
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  assert.equal(w.model.get().state.note, '转写尚未生成——实况跟随中');
  slot.lived.length = 0;
  w.add({ rowId: 1, turnId: 's', kind: 'reasoning', at: T0, text: '想', model: 'm-x' });
  w.add({ rowId: 2, turnId: 's', kind: 'tool_call', at: T0, tool: 'Read', input: { file_path: 'b.js' }, status: 'running' });
  assert.equal(w.model.get().state.note, '', '有行了说明就摘掉');
  assert.deepEqual(seen.models, [['agent1', 'm-x']]);
  assert.deepEqual(slot.lived.slice(-2).map((x) => x[0]), ['agent1', 'agent1']);
  assert.equal(slot.lived[slot.lived.length - 2][1], '思考中…');
  assert.ok(slot.lived[slot.lived.length - 1][1].endsWith('b.js'), slot.lived[slot.lived.length - 1][1]);
  // 已结束又没有过程的：如实说没有
  const w2 = subWorld(t, [], { done: true, final: '' });
  subSide(t, w2, { agentInfo: () => ({ running: false }) });
  w2.store.push({ kind: 'snapshot', snap: w2.store.snap });
  assert.equal(w2.model.get().state.note, '没有找到这个子代理的过程记录');
  side.close();
  slot.lived.length = 0;
  w.add({ rowId: 3, turnId: 's', kind: 'reasoning', at: T0, text: '关了之后又来一行' });
  assert.equal(slot.lived.length, 0, '视图关了之后不再往主窗写');
  // 对照：实况不交
  const bad = await mutant('harness/flow/convhost.js', 'if (lived) agentLiveTo(o.agent, lived);', '');
  slot.lived.length = 0;
  const w3 = subWorld(t, [{ rowId: 1, turnId: 's', kind: 'reasoning', at: T0, text: '想' }], RUN);
  const ac = new AbortController();
  const s3 = bad.createSubSide({ store: w3.store, model: w3.model, shape: w3.shape, agent: 'agent1', hooks: {}, signal: ac.signal, watchMs: 1e9 });
  t.after(() => { s3.close(); ac.abort(); });
  w3.add({ rowId: 2, turnId: 's', kind: 'reasoning', at: T0, text: '再想' });
  assert.equal(slot.lived.length, 0, '变异体：主窗里这个子代理那一行没有实况');
});

test('子窗格这一侧：主窗说它结束了——宽限里子投影自己收了口就以它为准，等不到才按主窗说的定', async (t) => {
  const rows = threeRounds(subRow());
  const w = subWorld(t, rows, RUN);
  const { side } = subSide(t, w, {});
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  side.notify(true, '主窗转述的结论');
  await sleep(60);
  assert.deepEqual([w.model.get().state.done, w.model.get().state.err, lastRow(lastTurn(w.model)).row.text], [true, true, '主窗转述的结论']);
  // 宽限里子投影自己的尾段到了
  const w2 = subWorld(t, rows, RUN);
  subSide(t, w2, {}).side.notify(false, '主窗转述的结论');
  w2.patch({ done: true, err: false, final: '自己的结论', _doneAt: T0 + 130000 });
  await sleep(60);
  assert.deepEqual([w2.model.get().state.done, w2.model.get().state.final], [true, '自己的结论']);
  assert.equal(lastRow(lastTurn(w2.model)).row.text, '自己的结论');
  // 对照：主窗说的不落进来（宿主那一道「子投影已经定了就不动」另有一道同样的判断在翻译层，结果上分不出来，不在这里对照）
  const bad = await mutant('harness/flow/convhost.js', 'o.shape.settle(err, summary, stopped);\n      o.model.reshape();', 'o.model.reshape();');
  const w3 = subWorld(t, rows, RUN);
  const ac = new AbortController();
  const s3 = bad.createSubSide({ store: w3.store, model: w3.model, shape: w3.shape, agent: 'agent1', hooks: {}, signal: ac.signal, watchMs: 1e9, grace: 20 });
  t.after(() => { s3.close(); ac.abort(); });
  w3.store.push({ kind: 'snapshot', snap: w3.store.snap });
  s3.notify(true, '主窗转述的结论');
  await sleep(60);
  assert.equal(w3.model.get().state.done, false, '变异体：子投影的尾段丢了，主窗说它结束了窗格还显示在跑');
});

test('子窗格这一侧：主窗说这个子代理是被叫停的——窗格头写「已停止」', async (t) => {
  const rows = threeRounds(subRow());
  const w = subWorld(t, rows, RUN);
  const { side } = subSide(t, w, {});
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  side.notify(false, '', true);
  await sleep(60);
  assert.deepEqual([w.model.get().state.done, w.model.get().state.stopped, subStateWord(w.model.get().state, false)], [true, true, '已停止']);
  // 对照：宿主没把「被叫停」交给翻译层——写成了已完成
  const bad = await mutant('harness/flow/convhost.js', 'o.shape.settle(err, summary, stopped);', 'o.shape.settle(err, summary);');
  const w2 = subWorld(t, rows, RUN);
  const ac = new AbortController();
  const s2 = bad.createSubSide({ store: w2.store, model: w2.model, shape: w2.shape, agent: 'agent1', hooks: {}, signal: ac.signal,
    watchMs: 1e9, grace: 20 });
  t.after(() => { s2.close(); ac.abort(); });
  w2.store.push({ kind: 'snapshot', snap: w2.store.snap });
  s2.notify(false, '', true);
  await sleep(60);
  assert.equal(subStateWord(w2.model.get().state, false), '已完成', '变异体：被叫停的写成了已完成');
});

test('接线：「被叫停」从主窗的终态帧一路交到窗格（终态清单一处、会话页管理对象两处）', () => {
  const M = read('harness/v4main.js'), A = read('harness/flow/agentfile.js');
  // 每一条：接着的写法、拿掉之后的写法
  const wires = [
    [A, "stopped: !!row.stopped || row.status === 'cancelled',", 'stopped: !!row.stopped,'],
    [M, 'v4SubNotify(f.aid, f.err, f.summary, f.stopped);', 'v4SubNotify(f.aid, f.err, f.summary, f.err);'],
    [M, "e.render.notify(!!err, summary || '', !!stopped);", "e.render.notify(!!err, summary || '', false);"],
  ];
  const has = (src, x) => (x instanceof RegExp ? x.test(src) : src.includes(x));
  assert.deepEqual(wires.map(([src, on]) => has(src, on)), [true, true, true], '三处接线都在');
  // 对照自己失效了没有：拿掉之后的样子在源码里都不存在——上面那条确实是照接线认的
  assert.deepEqual(wires.map(([src, , off]) => has(src, off)), [false, false, false]);
});

test('子窗格这一侧的看门狗：空窗格太久重拿权威快照；在跑而太久没有新行，连接死了才重对齐', async (t) => {
  const w = subWorld(t, [], RUN);
  const realigns = [];
  w.store.realign = () => realigns.push(1);
  const { side, clock } = subSide(t, w, {}, { side: { watchMs: 5 } });
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  await sleep(30);
  assert.equal(realigns.length, 0, '还没到时候');
  clock.at += WATCH_EMPTY_MS + 1;
  await sleep(40);
  assert.equal(realigns.length, 1, '空窗格太久');
  clock.at += WATCH_EMPTY_MS + 1;
  await sleep(40);
  assert.equal(realigns.length, 1, '重拿过一回就不再重复（等下一份快照来重新算）');
  side.close();
  // 在跑、太久没有新行：心跳还在的只记账，心跳也停了才重对齐
  const rows = threeRounds(subRow());
  const w2 = subWorld(t, rows, RUN);
  const realigns2 = [];
  w2.store.realign = () => realigns2.push(1);
  const s2 = subSide(t, w2, {}, { side: { watchMs: 5 } });
  w2.store._lastFrameAt = s2.clock.at;
  w2.store.push({ kind: 'snapshot', snap: w2.store.snap });
  s2.clock.at += WATCH_SILENT_MS + 1;
  w2.store._lastFrameAt = s2.clock.at - 1000;
  await sleep(40);
  assert.equal(realigns2.length, 0, '连接活着：子代理在跑一个长工具，不动连接');
  s2.clock.at += WATCH_SILENT_MS + 1;            // 上一拍只把账记到了那一刻：又静默了这么久
  w2.store._lastFrameAt = s2.clock.at - WATCH_DEAD_MS - 1;
  await sleep(40);
  assert.equal(realigns2.length, 1, '心跳都停了');
});

test('会话流这一侧：帧里子代理的起跑与终态交给会话页的入口落档案；会话状态交给会话页画；实况的写入口建的时候登记、关的时候摘', (t) => {
  const dirty0 = _HG.dirty;
  t.after(() => { _HG.dirty = dirty0; });
  const r = subRow();
  const rows = [r('turn_header', T0, { state: 'success' }), r('user_input', T0, { text: '问' }),
    Object.assign(r('subagent', T0 + 10, { tid: 'c1', childTopic: 'sub:agent0001', status: 'running' }), { turnId: 't1' })];
  const listeners = [];
  const store = {
    snap: { rows, state: { busy: true }, seq: 0, epoch: 'e1' }, sid: 'sid9',
    subscribe(fn) { listeners.push(fn); return () => listeners.splice(listeners.indexOf(fn), 1); },
    push(ev) { for (const fn of listeners.slice()) fn(ev); },
  };
  const model = convModel(store, { quiet: true, now: () => T0 });
  const got = { reg: [], running: [], finals: [] };
  const hooks = {
    regSync: (sid) => got.reg.push(sid),
    agentRunning: (row) => got.running.push(row.tid),
    agentFinal: (f) => got.finals.push(f),
  };
  const ac = new AbortController();
  const side = createMainSide({ store, model, hooks, signal: ac.signal, agents: agentLive() });
  t.after(() => { side.close(); model.dispose(); ac.abort(); });
  assert.equal(typeof slot.sink, 'function', '子窗格把实况交到这儿');
  store.push({ kind: 'snapshot', snap: store.snap });
  assert.deepEqual([got.reg, got.running, _HG.dirty], [['sid9'], ['c1'], true]);
  paints.length = 0;
  store.push({ kind: 'deltas', deltas: [
    { op: 'row.appended', row: { kind: 'subagent', tid: 'c2', childTopic: 'sub:agent0002', status: 'running' } },
    { op: 'row.upserted', row: { kind: 'subagent', tid: 'c2', childTopic: 'sub:agent0002', status: 'failed', summary: '炸了' } },
    { op: 'row.appended', row: { kind: 'assistant_text', tid: 'c3', status: 'failed' } },
    { op: 'state.updated', patch: { busy: false } },
  ] });
  assert.deepEqual(got.running, ['c1', 'c2'], '起跑的帧交给会话页');
  assert.deepEqual(got.finals, [{ tid: 'c2', aid: 'agent0002', err: true, stopped: false, summary: '炸了' }], '终态的帧交给会话页');
  assert.equal(paints[paints.length - 1].patch.busy, false, '会话状态还是交给会话页画');
  side.close();
  assert.equal(slot.sink, null, '视图关了，写入口摘掉');
  // 对照：终态的帧不交
  paints.length = 0;
  got.finals.length = 0;
  return mutant('harness/flow/convhost.js', 'const finals = finalAgents([d]);', 'const finals = [];').then((bad) => {
    const ac2 = new AbortController();
    const model2 = convModel(store, { quiet: true, now: () => T0 });
    const side2 = bad.createMainSide({ store, model: model2, hooks, signal: ac2.signal, agents: agentLive() });
    store.push({ kind: 'deltas', deltas: [{ op: 'row.upserted', row: { kind: 'subagent', tid: 'c4', childTopic: 'sub:agent0004', status: 'failed', summary: '炸了' } }] });
    side2.close();
    model2.dispose();
    ac2.abort();
    assert.deepEqual(got.finals, [], '变异体：终态的帧没交出去——档案永远停在运行中');
  });
});

// ---- 画出来 ----

let paneN = 0;
/** 一个子窗格视图的上下文。sub 为 null 时是会话流的（对照用）。 */
function paneCtx(w, sub) {
  const vm = viewMem('subpane-' + (++paneN));
  return { vm, ctx: { model: w.model, vm, agents: agentLive(), scrollEl: { clientHeight: 600 }, hooks: {},
    signal: new AbortController().signal, still: true, sub } };
}
const SUBINFO = { agent: 'agent1', type: 'Explore', label: '探查', desc: '去看看那个文件' };
const draw = (ctx, Ctor, props = {}) => render(createElement(FlowCtx.Provider, { value: ctx }, createElement(Ctor, props)));

test('换模型那一行：两头各自写模型名本身，悬浮里的全文同样还原（带着供应方标识的写法不上界面）', async () => {
  const text = 'fc-90fd8f044d/glm-5.3-flash → fc-90fd8f044d/glm-5.4';
  const html = render(createElement(MarkRow, { row: { rowId: 7, mkind: 'model_switched', text } }));
  assert.ok(/已切换模型 · glm-5.3-flash → glm-5.4<\/span>/.test(html), html);
  assert.ok(html.includes('title="glm-5.3-flash → glm-5.4"'), '悬浮里的全文同样还原');
  const plain = render(createElement(MarkRow, { row: { rowId: 8, mkind: 'model_switched', text: 'glm-5.3 → kimi/k2' } }));
  assert.ok(/已切换模型 · glm-5.3 → kimi\/k2<\/span>/.test(plain), '本来就是模型名的原样');
  // 别的标记行（压缩分割线）的悬浮全文照原样：还原只认换模型那一行
  const renew = render(createElement(MarkRow, { row: { rowId: 81, mkind: 'renew', text: '上下文已压缩 fc-90fd8f044d/x' } }));
  assert.ok(renew.includes('title="上下文已压缩 fc-90fd8f044d/x"'), '别的标记行的悬浮全文不动');
  // 对照一（内存里改坏那一处、不落盘）：不还原的话两头都带着供应方标识
  const badBits = await mutant('harness/flow/bits.js', 'const t = _hgModelArrow(raw);', 'const t = raw;');
  assert.ok(/已切换模型 · fc-90fd8f044d\/glm-5.3-flash → fc-90fd8f044d\/glm-5.4<\/span>/.test(
    render(createElement(badBits.MarkRow, { row: { rowId: 9, mkind: 'model_switched', text } }))), '变异体：两头都带着供应方标识');
  // 对照二：悬浮全文不还原
  const badTip = await mutant('harness/flow/bits.js', 'title: clipChars(k === "model_switched" ? _hgModelArrow(raw) : raw, 8e3)',
    'title: clipChars(raw, 8e3)');
  assert.ok(render(createElement(badTip.MarkRow, { row: { rowId: 10, mkind: 'model_switched', text } }))
    .includes('title="' + text + '"'), '变异体：悬浮全文带着供应方标识');
});

test('子窗格画出来：头上一行是类型、短题、状态、实跑的模型，头上不写耗时（用户令「取消头部的时间」）；内容就是会话流；空窗格带着那一句', async (t) => {
  const done = subWorld(t, threeRounds(subRow()), DONE);
  done.store.push({ kind: 'snapshot', snap: done.store.snap });
  const html = draw(paneCtx(done, SUBINFO).ctx, SubFlow);
  assert.ok(html.indexOf('class="fl-subhead"') > 0, '有头');
  assert.ok(/class="fl-subty">探查</.test(html), '类型');
  assert.ok(html.includes('去看看那个文件'), '短题');
  assert.ok(html.includes('<span class="fl-subst">已完成</span>'), '状态词后面不带耗时：' + (html.match(/fl-subst[^>]*>([^<]*)</) || [])[1]);
  assert.ok(/class="fl-submodel">m2</.test(html), '实跑的模型');
  assert.ok(/class="fl-col"/.test(html), '下面是会话流');
  assert.ok(html.includes('第三趟的结论'), '结论在流里');
  assert.equal(html.includes('fl-subnote'), false, '有过程就没有说明');
  const run = subWorld(t, threeRounds(subRow()), RUN);
  run.store.push({ kind: 'snapshot', snap: run.store.snap });
  const running = draw(paneCtx(run, SUBINFO).ctx, SubFlow);
  assert.ok(/class="fl-subhead run"/.test(running) && /class="fl-subst fl-flow">工作中</.test(running), '在跑的：只有状态词，没有耗时');
  // 模型名是合成出来的 <synthetic>（出错的回合 CLI 把行里报的模型名写成这样）：不是模型，不画。
  // 窗格头的模型名取自最后一个回合的行，所以夹具要改在行上
  const synthRows = threeRounds(subRow());
  synthRows[synthRows.length - 1] = Object.assign({}, synthRows[synthRows.length - 1], { model: '<synthetic>' });
  const synth = subWorld(t, synthRows, { done: true, err: true, final: '' });
  synth.store.push({ kind: 'snapshot', snap: synth.store.snap });
  assert.equal(draw(paneCtx(synth, SUBINFO).ctx, SubFlow).includes('fl-submodel'), false, '<synthetic> 不当模型名画');
  // 行上的模型名带着供应方标识（fc-<方案的标签>/模型名：读会话库补回来的子代理行是这样）：头上只写模型名本身
  const refRows = threeRounds(subRow());
  refRows[refRows.length - 1] = Object.assign({}, refRows[refRows.length - 1], { model: 'fc-90fd8f044d/m2' });
  const refd = subWorld(t, refRows, DONE);
  refd.store.push({ kind: 'snapshot', snap: refd.store.snap });
  const refHtml = draw(paneCtx(refd, SUBINFO).ctx, SubFlow);
  assert.ok(/class="fl-submodel">m2</.test(refHtml) && refHtml.includes('fl-submodel') && !refHtml.includes('fc-90fd8f044d'),
    '供应方标识不上头：' + (refHtml.match(/fl-submodel[^>]*>[^<]*/) || [])[0]);
  // 对照（内存里改坏那一处、不落盘）：不还原的话供应方标识上了头
  const badSub = await mutant('harness/flow/subflow.js', 'const raw = _hgModelName(state.model).split("[")[0].trim();',
    'const raw = String(state.model || "").split("[")[0].trim();');
  assert.ok(/class="fl-submodel">fc-90fd8f044d\/m2</.test(draw(paneCtx(refd, SUBINFO).ctx, badSub.SubFlow)),
    '变异体：供应方标识上了头');
  // 子窗格的行把实跑模型写回档案（窗格 tab 的角标、目录读它）时同样只写模型名本身
  assert.ok(read('harness/flow/convhost.js').includes('o.hooks.agentModel(o.agent, _hgModelName(row.model));'));
  const failed = subWorld(t, threeRounds(subRow()), { done: true, err: true, final: '' });
  failed.store.push({ kind: 'snapshot', snap: failed.store.snap });
  assert.ok(/class="fl-subhead fail"/.test(draw(paneCtx(failed, SUBINFO).ctx, SubFlow)) && draw(paneCtx(failed, SUBINFO).ctx, SubFlow).includes('执行失败'));
  // 空窗格
  const empty = subWorld(t, [], { done: false });
  empty.shape.setNote('转写尚未生成——实况跟随中');
  empty.store.push({ kind: 'snapshot', snap: empty.store.snap });
  const blank = draw(paneCtx(empty, SUBINFO).ctx, SubFlow);
  assert.ok(/class="fl-subnote">转写尚未生成——实况跟随中</.test(blank), blank.slice(0, 400));
  assert.equal(/class="fl-col"/.test(blank), false, '没有过程就没有时间线');
  // 快照还没到
  const fresh = subWorld(t, [], RUN);
  assert.ok(draw(paneCtx(fresh, SUBINFO).ctx, SubFlow).includes('正在加载'));
});

test('主区详情（焦点视图）不画会话流自己那一行头——顶栏面包屑已经写了它是谁（用户拍板「这两去掉吧，多余了」）；右分屏的窗格照画；过程与说明两处一样', async (t) => {
  const FOCUS = Object.assign({}, SUBINFO, { focus: true });
  const done = subWorld(t, threeRounds(subRow()), DONE);
  done.store.push({ kind: 'snapshot', snap: done.store.snap });
  const pane = draw(paneCtx(done, SUBINFO).ctx, SubFlow);
  const focus = draw(paneCtx(done, FOCUS).ctx, SubFlow);
  assert.ok(pane.includes('class="fl-subhead"') && pane.includes('去看看那个文件'), '窗格里有头（窗格没有面包屑，头是它唯一的身份标识）');
  assert.ok(!focus.includes('fl-subhead') && !focus.includes('去看看那个文件'), '焦点视图没有头：' + focus.slice(0, 240));
  assert.ok(focus.includes('第三趟的结论') && /class="fl-col"/.test(focus), '过程照画');
  // 空窗格的那一句说明不是头：两处都画
  const empty = subWorld(t, [], { done: false });
  empty.shape.setNote('转写尚未生成——实况跟随中');
  empty.store.push({ kind: 'snapshot', snap: empty.store.snap });
  assert.ok(draw(paneCtx(empty, FOCUS).ctx, SubFlow).includes('转写尚未生成'), '说明照画');
  // 对照（内存里改坏那一处、不落盘）：头恒画——焦点视图里就回来了
  const bad = await mutant('harness/flow/subflow.js', 'sub && sub.focus ? null :', 'false ? null :');
  assert.ok(draw(paneCtx(done, FOCUS).ctx, bad.SubFlow).includes('fl-subhead'), '变异体：焦点视图里头又回来了');
  // 挂载处：焦点视图建视图时带 focus，右窗格的那一处不带
  const v4 = read('harness/v4main.js');
  const focusCall = cut(v4, 'mountConversation(store, fsub, allHooks(), { sub: {', '});');
  assert.ok(focusCall.includes('focus: true'), '焦点视图的 sub 带 focus');
  assert.ok(!cut(v4, 'mountConversation(store, el, allHooks(), { sub: {', '});').includes('focus'), '右窗格的 sub 不带 focus');
});

test('子窗格里的回合：派给它的任务没有复制、重发、编辑，结论没有回滚；会话流里这些都还在', async (t) => {
  const r = subRow();
  // 两趟：第一趟有下文才有回滚按钮可比（最新一趟的结论本来就不带）
  const rows = [r('user_input', T0, { text: '字'.repeat(400) }), r('assistant_text', T0 + 1000, { text: '结论', model: 'm' }),
    r('user_input', T0 + 5000, { text: '第二趟' }), r('assistant_text', T0 + 6000, { text: '末尾', model: 'm' })];
  const w = subWorld(t, rows, { done: true, final: '', err: false });
  const units = w.model.get().units;
  assert.ok(units.length >= 2, '有这两趟');
  const unit = units[0];
  const inPane = draw(paneCtx(w, SUBINFO).ctx, Turn, { unit });
  const inFlow = draw(paneCtx(w, null).ctx, Turn, { unit });
  for (const mark of ['data-hg-rewind', 'can-rewind']) {
    assert.equal(inPane.includes(mark), false, '子窗格里不该有：' + mark);
    assert.equal(inFlow.includes(mark), true, '会话流里该有：' + mark);
  }
  assert.equal(inPane.includes('h-acopy'), true, '结论上的复制还在');
  assert.ok(inPane.includes('title="复制"') && inPane.includes('class="fl-fold"'), '派给它的任务很长：照样折叠');
  // 用户消息的操作栏：子窗格里整块不画（会话流里三颗在）
  const ubItem = { type: 'user', key: 'r' + unit.user.rowId, row: unit.user };
  const ubPane = draw(paneCtx(w, SUBINFO).ctx, TurnItem, { it: ubItem, unit });
  const ubFlow = draw(paneCtx(w, null).ctx, TurnItem, { it: ubItem, unit });
  for (const tt of ['复制', '重新发送', '编辑后重发']) {
    assert.equal(ubPane.includes('title="' + tt + '"'), false, '子窗格里派给它的任务没有：' + tt);
    assert.equal(ubFlow.includes('title="' + tt + '"'), true, '会话流里该有：' + tt);
  }
  // 对照（变异）：不看 sub——子窗格里也出回滚（把 items.js 改坏一处再加载，直接画结论行）
  const src = read('harness/flow/items.js');
  const from = 'const rewind = done && !sub && !(lastTurn && lastTurn.key === unit.key);';
  assert.ok(src.includes(from), '变异没有命中');
  const bad = await loadSource(src.replace(from, 'const rewind = done && !(lastTurn && lastTurn.key === unit.key);') + '\n// ' + Math.random() + '\n', 'harness/flow/items.js');
  const mutPane = draw(paneCtx(w, SUBINFO).ctx, bad.TextRow, { item: unit.final, unit, isLast: true });
  assert.equal(String(mutPane).includes('data-hg-rewind'), true, '变异体：子窗格里也出了回滚');
});

// ---- 激活 tab 时窗格的流 ----
test('激活子代理 tab 传的是任务号：这个窗格的流要起、别的要停；只认代理号的话每次激活都把自己停掉', () => {
  const M = read('harness/v4main.js'), S = read('harness/subpane.js'), P = read('harness/panel.js');
  // 真的三段（开窗格、聚焦、关窗格）与激活 tab 时同步界面状态的那一段，配上只记状态的仓库替身
  const SRC = 'var _subs = {}; var _subNotesHand = function () {}; var _cur = null;\n'
    + cut(M, '  function v4SubFocus(key) {', '\n  }\n') + '\n'
    + cut(M, '  function v4SubOpen(el, agentKey, opt) {', '\n  }\n') + '\n'
    + cut(M, '  function v4SubClose(el) {', '\n  }\n');
  const SYNC = cut(S, '  function _subSyncChrome(tid) {', '\n  }\n');
  const TICK = "if (k === key || e.tid === key) { try { e.store.resume(); } catch (err) {} }";
  const TID = "_subs[agentKey] = { store: store, render: render, el: el, tid: opt.tid || '' };";
  const CALL = "if (V4Main.subFocus) { try { V4Main.subFocus(tid); } catch (_) {} }";
  function world(src, syncSrc) {
    const stores = {};
    class V4Store {
      constructor(sid, topic) { this.topic = topic; this.on = false; stores[topic] = this; }
      resume() { this.on = true; }
      pause() { this.on = false; }
      close() { this.on = false; }
    }
    const api = run(src, { V4Store, mountConversation: () => ({ close() {} }), agentHooks: {}, allHooks: () => ({}),
      agentFiles: () => ({ label: () => 'X' }), _HG: { sid: 's1' } },
      'return { open: v4SubOpen, focus: v4SubFocus, close: v4SubClose, subs: _subs };');
    const tabs = {};
    const sync = run(syncSrc, { nodes: { subBody: { querySelectorAll: () => [] } }, _hgSubPctApply() {}, _hgSubPctGet: () => 0,
      _sub: { tabs }, V4Main: { subFocus: api.focus } }, 'return _subSyncChrome;');
    return { api, sync, tabs, on: (a) => stores['sub:' + a].on };
  }
  const elA = {}, elB = {};
  const w = world(SRC, SYNC);
  w.tabs.tA = w.tabs.tB = {};
  assert.equal(w.api.open(elA, 'agentA', { tid: 'tA' }), true);
  assert.equal(w.api.open(elB, 'agentB', { tid: 'tB' }), true);
  assert.deepEqual([w.on('agentA'), w.on('agentB')], [false, true], '开第二个窗格即聚焦：第一个的流停掉');
  w.sync('tA');
  assert.deepEqual([w.on('agentA'), w.on('agentB')], [true, false], '激活 tab A：A 的流起、B 的停');
  w.sync('tB');
  assert.deepEqual([w.on('agentA'), w.on('agentB')], [false, true]);
  w.api.focus('agentA');
  assert.deepEqual([w.on('agentA'), w.on('agentB')], [true, false], '按代理号聚焦照旧认');
  w.api.close('agentA');
  assert.deepEqual(Object.keys(w.api.subs), ['agentB'], '关掉 A 之后登记里只剩 B');
  // 对照：聚焦处不认任务号——激活谁就把谁停掉（窗格停在「正在加载…」、运行中的不再更新）
  const blind = world(mutantSrc(SRC, TICK, "if (k === key) { try { e.store.resume(); } catch (err) {} }"), SYNC);
  blind.tabs.tA = blind.tabs.tB = {};
  blind.api.open(elA, 'agentA', { tid: 'tA' });
  blind.api.open(elB, 'agentB', { tid: 'tB' });
  blind.sync('tA');
  assert.deepEqual([blind.on('agentA'), blind.on('agentB')], [false, false], '变异体：激活 A 之后 A 的流也被停了');
  // 对照：登记时不记任务号，聚焦处认不出来
  const noTid = world(mutantSrc(SRC, TID, "_subs[agentKey] = { store: store, render: render, el: el };"), SYNC);
  noTid.tabs.tA = noTid.tabs.tB = {};
  noTid.api.open(elA, 'agentA', { tid: 'tA' });
  noTid.api.open(elB, 'agentB', { tid: 'tB' });
  noTid.sync('tA');
  assert.deepEqual([noTid.on('agentA'), noTid.on('agentB')], [false, false], '变异体：没记任务号，激活之后 A 的流没起');
  // 对照：激活 tab 时不再告诉宿主聚焦——开第二个窗格时被停掉的那个，激活它也起不来
  const noCall = world(SRC, mutantSrc(SYNC, CALL, ''));
  noCall.tabs.tA = noCall.tabs.tB = {};
  noCall.api.open(elA, 'agentA', { tid: 'tA' });
  noCall.api.open(elB, 'agentB', { tid: 'tB' });
  noCall.sync('tA');
  assert.deepEqual([noCall.on('agentA'), noCall.on('agentB')], [false, true], '变异体：激活 A 之后起流的还是 B');
  // 没有开关了：宿主不再交恒真的 on()，调用点的守卫一并摘掉
  assert.ok(!/v4On|on: v4On/.test(M) && !/V4Main\.on\b/.test(S + P), '开关的残留还在');
});

// ---- 协作占位窗格升级为实况 / 回放流：占位时手画的节点先清掉 ----
test('占位窗格升级成实况流：清掉占位身份行 / 说明 / 旧结论，再挂会话流（不上下堆叠）', () => {
  const S = read('harness/subpane.js');
  const code = cut(S, '  function _subReplay(tid, type, desc, agentId, force, alive, silent) {', '\n  }\n');
  const mk = (cls) => ({ cls, gone: false, remove() { this.gone = true; } });
  const placeholders = {
    '.hg-sub-headline': mk('hg-sub-headline'),
    '.hg-sub-replay-note': mk('hg-sub-replay-note'),
    '.hg-sub-concl': mk('hg-sub-concl'),
  };
  const sc = {
    dataset: { collabNote: '1' },
    querySelector(sel) { return placeholders[sel] || null; },
  };
  const opened = [];
  const deps = (src) => ({
    nodes: { subPane: {} },
    _sub: { tabs: { t1: { sc } }, manual: false },
    _HG: { agents: { t1: { collab: true, taskId: 'agent_x', done: true } } },
    _subTid: (x) => x, _hgAg: () => ({}), _subOpen() {}, _subResolveOpen() {},
    _subIdline() {}, _subFinMark() {}, mdBubble: () => '',
    V4Main: { subOpen: (...a) => opened.push(a) },
  });
  const fn = run(code, deps(), 'return _subReplay;');
  fn('t1', 'Task', '', '', true, true, true);
  assert.deepEqual(Object.values(placeholders).map((n) => n.gone), [true, true, true], '占位节点全部移除');
  assert.equal(sc.dataset.collabNote, undefined, '占位标记删掉（升级后不再当占位）');
  assert.equal(opened.length, 1, '会话流照常挂');
  assert.deepEqual([opened[0][0], opened[0][1]], [sc, 'agent_x']);
  // 对照（变异）：不清占位节点——节点还留着就挂会话流（上下堆叠）
  const bad = mutantSrc(code, 'if (sc.dataset.collabNote === \'1\') {', 'if (false) {');
  const nodes2 = {
    '.hg-sub-headline': mk('hg-sub-headline'),
    '.hg-sub-replay-note': mk('hg-sub-replay-note'),
    '.hg-sub-concl': mk('hg-sub-concl'),
  };
  const sc2 = { dataset: { collabNote: '1' }, querySelector(sel) { return nodes2[sel] || null; } };
  const d2 = deps();
  d2._sub.tabs.t1.sc = sc2;
  const badFn = run(bad, d2, 'return _subReplay;');
  badFn('t1', 'Task', '', '', true, true, true);
  assert.deepEqual(Object.values(nodes2).map((n) => n.gone), [false, false, false], '变异体：占位节点还留着');
  assert.equal(sc2.dataset.collabNote, '1');
});
