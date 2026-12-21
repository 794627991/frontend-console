// 右侧分屏两页（动态页、子智能体目录）的视图模型与组件渲染：harness/subpane/model.js 的纯函数 + subpane/dyn.jsx /
// subpane/dir.jsx 的转译产物。
//   · 视图模型直接加载真的模块来测；带「对照（变异）」字样的都是真变异（改坏一处源码再加载，断言必须红）
//   · 组件经 helpers/react-server.mjs 渲染成 HTML 串，钉每块在每种状态下的类名与 data-hg-*（探针 / 样式 / 既有用例按它们找节点）
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadSource, web } from './helpers/load-web.mjs';
import { mutant, readWeb } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const MODEL_SRC = readWeb('harness/subpane/model.js').replace(/\r\n/g, '\n');
const MODEL = await web('harness/subpane/model.js');
const { _hgFmtDur } = await web('harness/duration.js');
const { _harnessRelTime } = await web('harness/base.js');
const { createStore } = await web('core/store.js');
const { DynPage } = await web('harness/subpane/dyn.js');
const { DirPage } = await web('harness/subpane/dir.js');
const { createElement } = await import('react');
const render = await serverRenderer();

async function spoil(from, to) {
  const bad = MODEL_SRC.replace(from, to);
  assert.notEqual(bad, MODEL_SRC, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/subpane/model.js');
}

const NOW = 10000000;

// ---------------------------------------------------------------- 视图模型：动态页

test('statView：状态词阶梯（压缩归属门控 / 子代理 / 后台命令 / 新会话 / 就绪 / 待命）', () => {
  const s = (inp) => MODEL.statView(inp, NOW).state;
  assert.equal(s({ sid: 's1', alive: true }), '就绪');
  assert.equal(s({ sid: 's1', alive: false }), '待命');
  assert.equal(s({ sid: null }), '新会话');
  assert.equal(s({ sid: 's1', alive: true, compacting: true, compactSid: 's1' }), '正在压缩上下文');
  assert.equal(s({ sid: 's1', alive: true, compacting: true, compactSid: 's2' }), '就绪', '别的会话在压缩：不串');
  assert.equal(s({ sid: 's1', busy: true, agRun: true }), '子代理执行中');
  assert.equal(s({ sid: 's1', busy: true }), '回复中');
  assert.equal(s({ sid: 's1', agRun: true }), '子代理后台执行中');
  assert.equal(s({ sid: 's1', bgSh: { n: 2, t0: 1 } }), '2 个后台命令');
  const run = (inp) => MODEL.statView(inp, NOW).run;
  assert.deepEqual([run({ sid: 's1', alive: true }), run({ sid: 's1', busy: true }), run({ sid: 's1', agRun: true }),
    run({ sid: 's1', bgSh: { n: 1, t0: 1 } })], [false, true, true, true], 'run 类：忙 / 子代理 / 后台命令');
});

test('statView：秒表起点四分支（忙→actStart、子代理→最早在跑、后台命令→t0、空转→最近成功回合）', async () => {
  const w = (inp) => { const v = MODEL.statView(inp, NOW); return [v.t0, v.tt]; };
  assert.deepEqual(w({ sid: 's1', busy: true, actStart: NOW - 5000 }), [NOW - 5000, _hgFmtDur(5)]);
  assert.deepEqual([w({ sid: 's1', busy: true }), w({ sid: 's1', busy: true, turns: [{ st: 'ok', dur: 40 }] })],
    [[0, ''], [0, '最近回合 ' + _hgFmtDur(40)]], '忙但不知道起跑点：不计时，落到空转那支');
  assert.deepEqual(w({ sid: 's1', agRun: true, agents: { a: { t0: NOW - 2000, done: false }, b: { t0: NOW - 9000, done: true },
    c: { t0: NOW - 4000, done: false } } }), [NOW - 4000, _hgFmtDur(4)], '取最早起跑的那个（已结束的不算）');
  assert.deepEqual(w({ sid: 's1', bgSh: { n: 1, t0: NOW - 3000 } }), [NOW - 3000, _hgFmtDur(3)]);
  assert.deepEqual(w({ sid: 's1', turns: [{ st: 'error', dur: 9 }, { st: 'ok', dur: 40 }] }), [0, '最近回合 ' + _hgFmtDur(40)]);
  assert.deepEqual(w({ sid: 's1' }), [0, '']);
  // 对照（变异）：后台命令那支不设起点——有后台命令时秒表不走，还错落到「最近回合」
  const bad = await spoil('  } else if (bgSh) {\n    t0 = bgSh.t0;\n    tt = _hgFmtDur(sec(now - t0));\n  } else {\n', '  } else {\n');
  const inp = { sid: 's1', bgSh: { n: 1, t0: NOW - 3000 }, turns: [{ st: 'ok', dur: 40 }] };
  assert.deepEqual([MODEL.statView(inp, NOW).t0, MODEL.statView(inp, NOW).tt], [NOW - 3000, _hgFmtDur(3)]);
  assert.deepEqual([bad.statView(inp, NOW).t0, bad.statView(inp, NOW).tt], [0, '最近回合 ' + _hgFmtDur(40)], '变异体：秒表不走');
});

test('statView：模型 / 思考 / 权限 / 目录（当前会话优先、回退新会话参数）与上下文文案、判色', async () => {
  const a = MODEL.statView({ sid: 's1', sessions: [{ sid: 's1', model: 'mm', think: 'high', permission: 'confirm', cwd: 'D:\\work\\proj' }] }, NOW);
  assert.deepEqual([a.model, a.modelTitle, a.think, a.perm, a.cwd, a.cwdTitle],
    ['mm', '当前会话模型（chip 改的是新会话）', '高', '每次确认', 'proj', 'D:\\work\\proj']);
  const b = MODEL.statView({ sid: 's1', model: 'xm', thinkLv: 'max', perm: 'auto', cwd: '' }, NOW);
  assert.deepEqual([b.model, b.modelTitle, b.think, b.perm, b.cwd, b.cwdTitle], ['xm', '当前会话模型（chip 改的是新会话）', '最高', '自动执行', '~', '']);
  const c = MODEL.statView({ sid: 's1' }, NOW);
  assert.deepEqual([c.model, c.modelTitle, c.think, c.perm], ['—', '', '默认', '自动执行'], '什么都没有：占位');
  // 会话值与新会话参数都给且不同：当前会话优先（chip 改的是新会话，状态卡要显示会话实际在用的）
  const bothInp = () => ({ sid: 's1', model: 'chip-model', thinkLv: 'low', perm: 'auto', cwd: 'D:\\chip',
    sessions: [{ sid: 's1', model: 'mm', think: 'high', permission: 'confirm', cwd: 'D:\\work\\proj' }] });
  const both = MODEL.statView(bothInp(), NOW);
  assert.deepEqual([both.model, both.think, both.perm, both.cwd, both.cwdTitle], ['mm', '高', '每次确认', 'proj', 'D:\\work\\proj'],
    '两者都给且不同：取当前会话的');
  // 对照（变异）：四处优先级各对调一次——状态卡显示成 chip 的新值
  for (const [what, from, to, key, chipVal] of [
    ['模型', "const model = (s && s.model) || i.model || '';", "const model = i.model || (s && s.model) || '';", 'model', 'chip-model'],
    ['思考', 'const think = (s && s.think) || i.thinkLv || null;', 'const think = i.thinkLv || (s && s.think) || null;', 'think', '低'],
    ['权限', "const perm = (s && s.permission) || i.perm || 'auto';", "const perm = i.perm || (s && s.permission) || 'auto';", 'perm', '自动执行'],
    ['目录', "const cwd = (s && s.cwd) || i.cwd || '';", "const cwd = i.cwd || (s && s.cwd) || '';", 'cwd', 'chip'],
  ]) {
    const bad = await spoil(from, to);
    assert.equal(bad.statView(bothInp(), NOW)[key], chipVal, '变异体：' + what + '对调后取了 chip 的新值');
  }
  // 上下文：忙时取实时圆环，空转取记忆；分母未知不出百分比
  const live = MODEL.statView({ sid: 's1', busy: true, ctxLive: { used: 850000, max: 1000000 }, compactBase: 90 }, NOW);
  assert.deepEqual([live.ctxText, live.ctxWarn], ['85% · 850.0K/1M', true]);
  const mem = MODEL.statView({ sid: 's1', ctxMem: { used: 427300, max: 1000000 }, ctxMemOk: true }, NOW);
  assert.deepEqual([mem.ctxText, mem.ctxWarn], ['42% · 427.3K/1M', false]);
  const noDenom = MODEL.statView({ sid: 's1', ctxMem: { used: 427300, max: 0 }, ctxMemOk: false }, NOW);
  assert.equal(noDenom.ctxText, '待统计');
  const noSid = MODEL.statView({ sid: null, ctxMem: { used: 1, max: 2 }, ctxMemOk: true }, NOW);
  assert.equal(noSid.ctxText, '待统计');
  const zeroMax = MODEL.statView({ sid: 's1', ctxMem: { used: 100, max: 0 }, ctxMemOk: true }, NOW);
  assert.equal(zeroMax.ctxText, '待统计', '记忆在而分母是 0：不出百分比');
  const badDenom = await spoil('    if (base > 0 && mx0 > 0) {', '    if (base > 0) {');
  assert.notEqual(badDenom.statView({ sid: 's1', ctxMem: { used: 100, max: 0 }, ctxMemOk: true }, NOW).ctxText, '待统计',
    '变异体：分母为 0 照样算出百分比');
  // 对照（变异）：判色不再看压缩基准（写死 80）
  const bad = await spoil('ctxWarn = Math.round(_p2) >= _hgWarnPct(mx, i.compactBase);', 'ctxWarn = Math.round(_p2) >= 80;');
  // compactBase 设 70：预警线跟着落（_hgWarnPct(1M, 70) = 65）→ 67% 时真实现橙、写死 80 的不亮
  const inp = { sid: 's1', busy: true, ctxLive: { used: 670000, max: 1000000 }, compactBase: 70 };
  assert.deepEqual([MODEL.statView(inp, NOW).ctxWarn, bad.statView(inp, NOW).ctxWarn], [true, false], '变异体：不跟压缩基准走');
});

test('shellsView：在飞后台命令——描述或命令截 70 字、悬浮给完整命令、已运行多久', async () => {
  const v = MODEL.shellsView([
    { desc: '跑测试', cmd: 'npm   test', t0: NOW - 3000 },
    { cmd: 'dir', t0: 0 },
    {},
  ], NOW);
  assert.deepEqual(v, [
    { text: '跑测试', title: '命令：npm test', t0: NOW - 3000, dur: _hgFmtDur(3) },
    { text: 'dir', title: 'dir', t0: 0, dur: '' },
    { text: '（无描述）', title: '', t0: 0, dur: '' },
  ]);
  assert.deepEqual(MODEL.shellsView(null, NOW), []);
  const long = MODEL.shellsView([{ desc: 'w'.repeat(80), cmd: 'x'.repeat(80), t0: 0 }], NOW)[0];
  assert.deepEqual([long.text, long.text.length, long.title], ['w'.repeat(70), 70, '命令：' + 'x'.repeat(80)], '截 70 字，悬浮给完整');
  // 对照（变异）：不截断
  const bad = await spoil("return { text: (d || c || '（无描述）').slice(0, 70), title: title || '', t0, dur: t0 ? _hgFmtDur(sec(now - t0)) : '' };",
    "return { text: (d || c || '（无描述）'), title: title || '', t0, dur: t0 ? _hgFmtDur(sec(now - t0)) : '' };");
  assert.equal(bad.shellsView([{ desc: 'w'.repeat(80), cmd: 'x', t0: 0 }], NOW)[0].text.length, 80, '变异体：没截断');
});

test('todosView：进行中 → / 待处理 ○（可折叠）/ 已完成 ✓（可折叠）、计数与进度', async () => {
  const todos = [
    { content: '甲', status: 'completed' },
    { content: '乙', status: 'in_progress', activeForm: '做乙' },
    { content: '丙', status: 'pending' },
  ];
  const v = MODEL.todosView(todos, { done: false, pend: true });
  assert.deepEqual([v.n, v.done], [3, 1]);
  assert.ok(Math.abs(v.pct - 100 / 3) < 1e-9);
  assert.deepEqual(v.prog.map((r) => [r.cls, r.ico, r.text]), [['hg-proc-row in_progress', '→', '做乙']], '进行中显示 activeForm');
  assert.deepEqual([v.pend.count, v.pend.open, v.pend.rows[0].text, v.pend.rows[0].ico], [1, true, '丙', '○']);
  assert.deepEqual([v.doneGrp.count, v.doneGrp.open, v.doneGrp.rows[0].cls], [1, false, 'hg-proc-row completed']);
  const closed = MODEL.todosView(todos, { done: true, pend: false });
  assert.deepEqual([closed.pend.open, closed.doneGrp.open], [false, true]);
  // 对照（变异）：已完成的被丢掉——计数、进度、已完成组全不对
  const bad = await spoil("const done = list.filter(t => t.status === 'completed');", 'const done = [];');
  const bv = bad.todosView(todos, { done: true, pend: true });
  assert.deepEqual([bv.done, bv.pct, bv.doneGrp.count], [0, 0, 0], '变异体：已完成的没算进去');
  assert.deepEqual([v.done, v.doneGrp.count], [1, 1]);
});

test('actsView：新的在上；耗时在跑按 t0 现算、做完写耗时、失败写失败；Bash 才给复制钮；行号缺了不给；预览截 60 字', async () => {
  const acts = [
    { tid: 't1', rowId: 11, name: 'Bash', label: 'Bash', kind: 'bash', preview: 'npm test', t0: NOW - 5000, done: false },
    { tid: 't2', rowId: 12, name: 'Read', label: 'Read', kind: 'file', preview: 'src/a.js', t0: 1000, doneAt: 4000, done: true, err: false },
    { tid: 't3', name: 'Bash', label: 'Bash', kind: 'bash', preview: 'x', t0: 1000, doneAt: 2000, done: true, err: true },
  ];
  const v = MODEL.actsView(acts, NOW);
  assert.deepEqual(v.map((a) => a.tid), ['t3', 't2', 't1'], '倒序：新的在上');
  assert.deepEqual([v[2].cls, v[2].dur, v[2].t0, v[2].cp, v[2].rowId], ['run', _hgFmtDur(5), NOW - 5000, true, 11]);
  assert.deepEqual([v[1].cls, v[1].dur, v[1].t0, v[1].cp, v[1].rowId, v[1].desc], ['done', _hgFmtDur(3), 0, false, 12, 'src/a.js']);
  assert.deepEqual([v[0].cls, v[0].dur, v[0].cp, v[0].rowId], ['fail', '失败', true, null], '没有行号就不给（不拿调用号冒充）；走完的 Bash 也能复制');
  assert.equal(MODEL.actsView([{ tid: 'x', name: 'Bash', kind: 'bash', done: false, t0: 0 }], NOW)[0].dur, '0s', '没起点的在跑写 0s');
  const longPv = 'p'.repeat(80);
  const long = MODEL.actsView([{ tid: 'z', name: 'Read', kind: 'file', preview: longPv, t0: 0, done: true, doneAt: 1000 }], NOW)[0];
  assert.deepEqual([long.desc, long.desc.length, long.title], [longPv.slice(0, 60), 60, longPv], '预览截 60 字，悬浮给完整');
  // 对照（变异）：预览不截断；行号缺了拿调用号顶
  const badLong = await spoil("desc: String(a.preview || '').slice(0, 60),", "desc: String(a.preview || ''),");
  assert.equal(badLong.actsView([{ tid: 'z', name: 'Read', preview: longPv, t0: 0, done: true, doneAt: 1000 }], NOW)[0].desc.length, 80, '变异体：没截断');
  const badRow = await spoil("rowId: (a.rowId != null && a.rowId !== '') ? a.rowId : null,", "rowId: a.rowId != null ? a.rowId : a.tid,");
  assert.equal(badRow.actsView([{ tid: 't3', name: 'Bash', kind: 'bash', preview: 'x', done: true, doneAt: 2000, t0: 1000 }], NOW)[0].rowId, 't3', '变异体：拿调用号冒充行号，点行会跳错');
});

test('turnsView / filesView：累计耗时、倒序与图标；当前文件最近 3 个去重', async () => {
  const t = MODEL.turnsView([{ n: 1, dur: 30, st: 'ok' }, { n: 2, dur: 12, st: 'error' }, { n: 3, dur: 4, st: 'interrupt' }]);
  assert.equal(t.sum, '累计 ' + _hgFmtDur(46));
  assert.deepEqual(t.rows.map((r) => [r.n, r.cls, r.ico]), [['#3', 'hg-dyn-turn interrupt', '⏹'], ['#2', 'hg-dyn-turn error', '✗'], ['#1', 'hg-dyn-turn ok', '✓']]);
  const f = MODEL.filesView([
    { name: 'Read', preview: 'D:\\a\\one.js' },
    { name: 'Edit', preview: 'D:\\a\\two.js' },
    { name: 'Bash', preview: 'ls' },
    { name: 'Read', preview: 'D:\\a\\one.js' },
    { name: 'Write', preview: 'D:\\a\\three.js' },
    { name: 'Read', preview: 'D:\\a\\four.js' },
  ]);
  assert.deepEqual(f, [{ name: 'four.js', title: 'D:\\a\\four.js' }, { name: 'three.js', title: 'D:\\a\\three.js' }, { name: 'one.js', title: 'D:\\a\\one.js' }],
    '最近 3 个、去重、新的在前');
  const dupInput = [
    { name: 'Read', preview: 'D:\\a\\a.js' },
    { name: 'Read', preview: 'D:\\a\\b.js' },
    { name: 'Edit', preview: 'D:\\a\\a.js' },
    { name: 'Read', preview: 'D:\\a\\a.js' },
  ];
  assert.deepEqual(MODEL.filesView(dupInput).map((x) => x.name), ['a.js', 'b.js'], '扫到的重复窗口不占位：同一个文件只列一次、不挤掉后面的');
  // 对照（变异）：不去重——同一个文件列两遍，占掉第三个位置
  const bad = await spoil(' && !files.includes(a.preview)', '');
  assert.deepEqual(bad.filesView(dupInput).map((x) => x.name), ['a.js', 'a.js', 'b.js'], '变异体：重复入列');
});

// ---------------------------------------------------------------- 视图模型：目录页

test('dirRows：一链一档去重（结束的让位运行中）、回放档让位、Task 无 id 不进、发号、两组排序', async () => {
  const agents = {
    a: { done: false, taskId: 'T1', desc: '甲', t0: 20 },
    b: { done: true, taskId: 'T1', desc: '甲', t0: 10, doneAt: 30 },
    c: { done: true, desc: '乙', t0: 5, doneAt: 40 },
    d: { done: true, t0: 6, doneAt: 50 },
    e: { done: false, collab: true, type: 'Task' },
    f: { done: true, replay: true },
  };
  const rpl = [
    { desc: '甲', agentId: '', done: true },
    { desc: '丙', agentId: 'aid-c', type: 'Task', done: true },
    { desc: '丁', agentId: '', type: 'Task', done: true },
    { desc: '戊', agentId: '', type: 'Explore', done: true },
  ];
  let n = 0;
  const res = MODEL.dirRows(agents, rpl, (a) => { a.rid = a.rid || ('rpl' + (++n)); });
  assert.deepEqual(res.running.map((r) => r.tid), ['a'], 'e（collab 无 id）不进目录；f 带 replay 跳过');
  assert.deepEqual(res.ended.map((r) => r.tid), ['d', 'c', 'rpl1', 'rpl2'], '结束的按 doneAt 倒序；回放条目发号后按 tid 进');
  assert.deepEqual(res.ended.slice(2).map((r) => r.rpl), [true, true]);
  assert.equal(res.ended[1].desc, '乙');
  // 运行中按起跑先后升序
  const ord = MODEL.dirRows({ m: { done: false, desc: '己', t0: 30 }, n: { done: false, desc: '晚', t0: 10 } }, [], () => {});
  assert.deepEqual(ord.running.map((r) => r.tid), ['n', 'm']);
  // 双运行中同链键：留先入的那一份（不按 t0 重排先后）
  const twins = { y: { done: false, taskId: 'T2', t0: 20 }, x: { done: false, taskId: 'T2', t0: 10 } };
  const tw = MODEL.dirRows(twins, [], () => {});
  assert.deepEqual(tw.running.map((r) => r.tid), ['y'], '双运行中留先入');
  // 对照（变异三）：去掉「同链键已见过」——同一条链的两份运行档都进了目录
  const badTwin = await spoil('      if (seenIds.has(cid)) continue;\n', '');
  assert.deepEqual(badTwin.dirRows(twins, [], () => {}).running.map((r) => r.tid), ['x', 'y'], '变异体：双运行中没去重');
  // 结束的让位与键序无关：结束的档先入时也得让位给运行中的同链档，不因键序不同反被挤掉
  const flip = { b: { done: true, taskId: 'T1', t0: 10, doneAt: 30 }, a: { done: false, taskId: 'T1', t0: 20 } };
  const fp = MODEL.dirRows(flip, [], () => {});
  assert.deepEqual([fp.running.map((r) => r.tid), fp.ended.map((r) => r.tid)], [['a'], []], '键序反转一样：结束的让位');
  // 回放档 agentId 撞在场的 live 档：让位（不发号、不列）；没撞的照进
  const withLive = { g: { done: true, agentId: 'AG1', desc: '庚', t0: 7, doneAt: 45 } };
  const rp = MODEL.dirRows(withLive, [{ desc: '回放庚', agentId: 'AG1', done: true }, { desc: '丙', done: true }], (r) => { r.rid = r.rid || 'R'; });
  assert.deepEqual(rp.ended.map((r) => r.tid), ['g', 'R'], '撞 agentId 的回放档让位');
  // 对照（变异一）：「结束的让位运行中」的判定拿掉——结束的先占住链，运行中的同链反被挤掉
  const badChain = await spoil('      if (chainLive.has(cid) && a.done) continue;\n', '');
  const bf = badChain.dirRows(flip, [], () => {});
  assert.deepEqual([bf.running.map((r) => r.tid), bf.ended.map((r) => r.tid)], [[], ['b']], '变异体：结束的没让位');
  // 对照（变异二）：回放的 agentId 对不上 live 档——同一档案列两遍
  const badRpl = await spoil('    if (a.agentId && seenIds.has(a.agentId)) continue;\n', '');
  assert.equal(badRpl.dirRows(withLive, [{ desc: '回放庚', agentId: 'AG1', done: true }], (r) => { r.rid = r.rid || 'R'; }).ended.length, 2, '变异体：回放档没让位');
});

test('dirRowView：状态三态与图标词、标题、摘要让位、时间位（在跑秒表、结束相对时间）、后缀', async () => {
  const labels = { reviewer: '审核者', worker: '实施者' };
  const run = MODEL.dirRowView({ tid: 'a', done: false, type: 'reviewer', desc: '看代码', t0: NOW - 3000 }, NOW, labels);
  assert.deepEqual([run.st, run.ico, run.state, run.title, run.time, run.tid, run.rpl],
    ['run', '◐', '运行中', '审核者 · 看代码', _hgFmtDur(3), 'a', '']);
  const rplRow = MODEL.dirRowView({ tid: 'rpl3', rpl: true, done: true, type: 'Explore', desc: 'x', doneAt: 1 }, NOW, labels);
  assert.equal(rplRow.rpl, '1', '回放档带标记（点行按代理号开回放）');
  const badRpl = await spoil("st, tid: r.tid, rpl: r.rpl ? '1' : '', title, ico,", "st, tid: r.tid, rpl: '', title, ico,");
  assert.equal(badRpl.dirRowView({ tid: 'rpl3', rpl: true, done: true, doneAt: 1 }, NOW, labels).rpl, '', '变异体：回放标记丢了');
  const done = MODEL.dirRowView({ tid: 'b', done: true, type: 'worker', desc: '改文件', result: '改完了', doneAt: NOW - 60000 }, NOW, labels);
  assert.deepEqual([done.st, done.ico, done.state, done.sum, done.time],
    ['ok', '✓', '已完成', '改完了', _harnessRelTime(NOW - 60000)]);
  assert.deepEqual([MODEL.dirRowView({ done: true, err: true }, NOW, labels).st, MODEL.dirRowView({ done: true, err: true }, NOW, labels).ico], ['err', '✗']);
  const stop = MODEL.dirRowView({ done: true, interrupted: true }, NOW, labels);
  assert.deepEqual([stop.st, stop.ico, stop.state], ['stop', '⏹', '已停止']);
  assert.equal(stop.title, '子代理', '类型都没有：兜底「子代理」');
  assert.equal(MODEL.dirRowView({ done: true, desc: '同一句', result: '同一句' }, NOW, labels).sum, '', '摘要与描述同文：让位');
  assert.equal(MODEL.dirRowView({ done: true, desc: '同一句', result: '同一句 补完' }, NOW, labels).sum, '', '互为前缀也让位');
  const long = MODEL.dirRowView({ done: true, result: 'x'.repeat(130) }, NOW, labels);
  assert.equal(long.sum.length, 121, '截 120 字加 …');
  const longT = MODEL.dirRowView({ done: true, type: 'reviewer', desc: 'x'.repeat(100), doneAt: 1 }, NOW, labels);
  assert.equal(longT.title.length, 80, '标题截 80 字');
  assert.ok(longT.title.startsWith('审核者 · xxx'));
  assert.equal(MODEL.dirRowView({ tid: 'c', done: false }, NOW, labels).time, '', '在跑但没有起点的：时间位空');
  // 对照（变异）：标题不截断
  const badT = await spoil("const title = ((labels[r.type] || r.type || '子代理') + (r.desc ? ' · ' + r.desc : '')).slice(0, 80);",
    "const title = ((labels[r.type] || r.type || '子代理') + (r.desc ? ' · ' + r.desc : ''));");
  assert.ok(badT.dirRowView({ done: true, type: 'reviewer', desc: 'x'.repeat(100), doneAt: 1 }, NOW, labels).title.length > 80, '变异体：标题没截断');
  const bits = MODEL.dirRowView({ done: true, bg: true, collab: true, rounds: 2 }, NOW, labels);
  assert.equal(bits.state, '已完成 · 后台 · 协作 · 第2轮');
  // 对照（变异）：出错的不判 err
  const bad = await spoil("const st = run ? 'run' : (r.interrupted ? 'stop' : (r.err ? 'err' : 'ok'));",
    "const st = run ? 'run' : (r.interrupted ? 'stop' : 'ok');");
  assert.equal(bad.dirRowView({ done: true, err: true }, NOW, labels).st, 'ok', '变异体：失败的画成已完成');
  // briefDupDesc 的自检：相等、描述比摘要长（摘要为前缀）、空、无关
  assert.deepEqual([MODEL.briefDupDesc('甲 乙', '甲 乙'), MODEL.briefDupDesc('甲 乙 丙', '甲 乙'), MODEL.briefDupDesc('', 'x'),
    MODEL.briefDupDesc('x', 'y')], [true, true, false, false]);
  const badDup = await spoil('return bs === ds || ds.indexOf(bs) === 0 || bs.indexOf(ds) === 0;', 'return bs === ds || bs.indexOf(ds) === 0;');
  assert.equal(badDup.briefDupDesc('甲 乙 丙', '甲 乙'), false, '变异体：描述比摘要长时让位判定丢了');
});

// ---------------------------------------------------------------- 组件渲染（SSR）

function sampleView() {
  return {
    stat: MODEL.statView({ sid: 's1', alive: true, busy: true, actStart: 1000, sessions: [{ sid: 's1', model: 'm1', permission: 'confirm' }] }, 6000),
    shells: MODEL.shellsView([{ desc: '跑测试', cmd: 'npm test', t0: 1000 }], 6000),
    todos: Object.assign(MODEL.todosView([
      { content: '甲', status: 'completed' }, { content: '乙', status: 'in_progress', activeForm: '做乙' }, { content: '丙', status: 'pending' },
    ], { done: false, pend: true }), { rowId: 42 }),
    acts: MODEL.actsView([{ tid: 't1', rowId: 9, name: 'Bash', label: 'Bash', kind: 'bash', preview: 'ls', t0: 5000, done: false }], 6000),
    turns: MODEL.turnsView([{ n: 1, dur: 40, st: 'ok' }]),
    files: MODEL.filesView([{ name: 'Read', preview: 'D:\\a\\b.js' }]),
    ticking: true,
  };
}
const dynOn = (view) => ({ view: () => view, jumpRow() {}, copy() {}, procToggle() {} });
const dynStore = (fields) => createStore(Object.assign({ capsuleRev: 0, subActive: '__dyn__' }, fields));

test('DynPage 渲染：六个分区的类名与 data-hg-* 原样（会话状态、进程、后台命令、最近工具、回合历史、当前文件）', () => {
  const html = render(createElement(DynPage, { store: dynStore({}), on: dynOn(sampleView()), tid: '__dyn__' }));
  assert.match(html, /<div class="hg-sub-dir-head">会话动态<\/div>/);
  assert.match(html, /<section class="hg-dyn-sec run" data-hg-sec="stat">/);
  assert.match(html, /<span class="hg-dyn-stlabel" data-hg-d-st="true">回复中<\/span>/);
  assert.match(html, /<b class="hg-dyn-dur" data-hg-d-stt="true" data-t0="1000">5s<\/b>/);
  assert.match(html, /data-hg-d-model="true" title="当前会话模型（chip 改的是新会话）">m1</);
  assert.match(html, /data-hg-d-think="true">默认</); assert.match(html, /data-hg-d-perm="true">每次确认</);
  assert.match(html, /data-hg-d-cwd="true" title="">~</); assert.match(html, /data-hg-d-ctx="true">待统计</);
  assert.match(html, /<section class="hg-dyn-sec" data-hg-sec="todos">/);   // 有清单：不 hidden
  assert.match(html, /data-hg-d-tdone="true">1\/3</);
  assert.match(html, /data-hg-d-tbar="true" style="width:33\.3333/);
  assert.match(html, /<button type="button" class="hg-proc-row in_progress" data-hg-todo="true" title="乙"><span class="hg-proc-ico">→<\/span><span class="hg-proc-tt">做乙<\/span><\/button>/);
  assert.match(html, /<button type="button" class="hg-proc-grp" data-hg-proc-tgl="pend">/);
  assert.match(html, /待处理 1 项/);
  assert.match(html, /data-hg-proc-tgl="done"/);
  assert.match(html, /data-hg-d-shn="true">1</); assert.match(html, /class="hg-dyn-sh" title="命令：npm test"/);
  assert.match(html, /data-hg-d-acts="true">/);
  assert.match(html, /<div class="hg-dyn-act run" data-hg-act="9" title="ls"><button type="button" class="hg-dyn-actb">/);
  assert.match(html, /<button type="button" class="hg-dyn-actcp" data-hg-actcp="t1" title="复制命令">⧉<\/button>/);
  const iCp = html.indexOf('data-hg-actcp="t1"'), iEl = html.indexOf('class="hg-dyn-el"', iCp);
  assert.ok(iCp > 0 && iEl > iCp, '行内次序：主钮 → 复制钮 → 耗时（耗时钟在行尾）');
  assert.match(html, /data-hg-d-tsum="true">累计 40s</); assert.match(html, /<div class="hg-dyn-turn ok">/);
  assert.match(html, /<div class="hg-dyn-file" title="D:\\a\\b\.js">b\.js<\/div>/);
  assert.ok(!/<button[^>]*>\s*<button/.test(html), '没有 button 套 button');
});

test('DynPage 渲染：空数据的分区带 hidden；没激活不画任何东西', () => {
  const empty = { stat: MODEL.statView({ sid: 's1' }, 6000), shells: [], todos: Object.assign(MODEL.todosView([], {}), { rowId: null }),
    acts: [], turns: MODEL.turnsView([]), files: [], ticking: false };
  const html = render(createElement(DynPage, { store: dynStore({}), on: dynOn(empty), tid: '__dyn__' }));
  for (const z of ['todos', 'shells', 'acts', 'turns', 'files']) {
    assert.match(html, new RegExp('data-hg-sec="' + z + '" hidden=""'), z + ' 空时不显示');
  }
  assert.ok(!/data-hg-sec="stat" hidden/.test(html), '状态卡永远在');
  const off = render(createElement(DynPage, { store: dynStore({ subActive: '__dir__' }), on: dynOn(sampleView()), tid: '__dyn__' }));
  assert.equal(off, '', '没激活（不在动态页上）什么都不画');
});

test('DirPage 渲染：正在运行 / 已结束两组、行是 button、展开全部钮与折叠文案、空态', () => {
  const labels = { worker: '实施者' };
  const ended = Array.from({ length: 21 }, (_, i) => ({ tid: 'e' + i, done: true, type: 'worker', desc: 'x', doneAt: 1000 + i }));
  const view = {
    running: [MODEL.dirRowView({ tid: 'a', done: false, type: 'worker', desc: '在跑', t0: 1000 }, 4000, labels)],
    endedN: 21, max: 20, folded: true,
    shown: ended.slice(0, 20).map((r) => MODEL.dirRowView(r, 4000, labels)),
    ticking: true,
  };
  const on = { view: () => view, dirClick() {}, dirToggle() {} };
  const html = render(createElement(DirPage, { store: createStore({ capsuleRev: 0, subActive: '__dir__' }), on, tid: '__dir__' }));
  assert.match(html, /<div class="hg-sub-dir-head">子智能体目录<\/div>/);
  assert.match(html, /<div class="hg-sub-dir-sec">正在运行 · 1<\/div>/);
  assert.match(html, /<button type="button" class="hg-sub-dir-row run" data-hg-dir="a" data-hg-dir-rpl="" title="实施者 · 在跑">/);
  assert.match(html, /<span class="hg-sub-dir-ico">◐<\/span>/);
  assert.match(html, /<span class="hg-sub-dir-st">运行中<\/span>/);
  assert.match(html, /已结束 · 21（显示前 20）/);
  assert.match(html, /<button type="button" class="hg-sub-dir-more" data-hg-dir-toggle="open">▼ 展开全部（还有 1 个）<\/button>/);
  // 展开态：不折叠、钮写「收起」、没有「显示前」
  const open = Object.assign({}, view, { folded: false, shown: view.shown });
  const html2 = render(createElement(DirPage, { store: createStore({ capsuleRev: 0, subActive: '__dir__' }), on: Object.assign({}, on, { view: () => open }), tid: '__dir__' }));
  assert.match(html2, /已结束 · 21</);
  assert.ok(!/显示前/.test(html2));
  assert.match(html2, /data-hg-dir-toggle="close">▲ 收起<\/button>/);
  // 空态
  const emptyView = { running: [], endedN: 0, max: 20, folded: false, shown: [], ticking: false };
  const html3 = render(createElement(DirPage, { store: createStore({ capsuleRev: 0, subActive: '__dir__' }), on: Object.assign({}, on, { view: () => emptyView }), tid: '__dir__' }));
  assert.match(html3, /没有正在运行的子智能体/); assert.match(html3, /还没有已结束的子智能体/);
  assert.ok(!/data-hg-dir-toggle/.test(html3), '没有可折叠的不画钮');
  // 回放档的行：标记传给按钮（点行按它分诊走回放）
  const rplView = Object.assign({}, view, { running: [MODEL.dirRowView({ tid: 'r7', rpl: true, done: false, type: 'worker', desc: '回放', t0: 1000 }, 4000, labels)] });
  const html4 = render(createElement(DirPage, { store: createStore({ capsuleRev: 0, subActive: '__dir__' }), on: Object.assign({}, on, { view: () => rplView }), tid: '__dir__' }));
  assert.match(html4, /data-hg-dir="r7" data-hg-dir-rpl="1"/);
  const off = render(createElement(DirPage, { store: createStore({ capsuleRev: 0, subActive: '__dyn__' }), on, tid: '__dir__' }));
  assert.equal(off, '');
});

// ---------------------------------------------------------------- 接线

test('接线：目录页与动态页都走 mountInto 挂根（卸根记 onDestroy）；旧的骨架串 / innerHTML / 秒表 / 委托都退役了', () => {
  const SUB = readWeb('harness/subpane.js');
  const PANEL = readWeb('harness/panel.js');
  const MAIN = readWeb('harness/main.js');
  assert.ok(SUB.includes('tb.onDestroy = mountInto(sc, DynPage, { store: _UI, on: _hgDynOn, tid: _SUB_DYN });'));
  assert.ok(SUB.includes('tb.onDestroy = mountInto(sc, DirPage, { store: _UI, on: _hgDirOn, tid: _SUB_DIR });'));
  assert.ok(!SUB.includes('_HG_DYN_SKELETON'), '动态页骨架串退役');
  assert.ok(!SUB.includes('_subDirPaint'), '目录整页 innerHTML 退役');
  assert.ok(!SUB.includes('_subDirTickStop'), '目录秒表退役');
  assert.ok(!/setInterval\s*\(/.test(SUB), 'subpane.js 里没有原生 setInterval');
  assert.ok(!PANEL.includes('_hgDynClick'), '动态页点击委托退役');
  assert.ok(!PANEL.includes('_hgDynRender'), '旧六分区编排退役');
  assert.ok(PANEL.includes('function renderSideStatus() {') && !/requestAnimationFrame\s*\(/.test(PANEL), 'renderSideStatus 瘦身：没有原生排帧');
  assert.ok(!MAIN.includes('_hgDynTick'), '动态页自愈链（走字定时器）退役');
  assert.ok(!/from '\.\.\/(fx|sessions|panel|subpane|state)\.js'/.test(readWeb('harness/subpane/dyn.jsx')), '组件只认 react / core/timers / useui');
  assert.ok(!/from '\.\.\/(fx|sessions|panel|subpane|state)\.js'/.test(readWeb('harness/subpane/dir.jsx')));
  assert.ok(!/document\.|window\.|fetch\(/.test(MODEL_SRC), '视图模型不碰界面、不发请求');
});
// ---------------------------------------------------------------- 分区隔离（一区异常不拖垮整页）

/** 从源码切出一个两格缩进的内部函数（到行首「两格 + 右花括号」为止）。 */
const cutTwo = (src, sig) => {
  const a = src.indexOf(sig);
  assert.ok(a >= 0, '源码里找不到 ' + sig);
  return src.slice(a, src.indexOf('\n  }\n', a) + 5);
};

/** panel.js 的 _dynSec 与 dynView 切出来真跑：视图模型用真的 model.js 函数。 */
function dynViewRig(opt = {}) {
  const PANEL = readWeb('harness/panel.js').replace(/\r\n/g, '\n');
  const src = opt.mut ? mutant(PANEL, opt.mut[0], opt.mut[1]) : PANEL;
  const code = cutTwo(src, 'function _dynSec(fn) {') + '\n' + cutTwo(src, 'function dynView(now) {') + '\nreturn dynView;';
  const HG = { sid: 's1', dyn: Object.assign({ acts: [], turns: [], turnN: 0, todoRowId: null, agentsRpl: [] }, opt.dyn || {}), todos: opt.todos || [] };
  const input = Object.assign({ sid: 's1', alive: true }, opt.stat || {});
  return new Function('_HG', 'statView', 'shellsView', 'todosView', 'actsView', 'turnsView', 'filesView',
    '_hgDynStatInput', '_hgBgShells', code)(
    HG, MODEL.statView, MODEL.shellsView, MODEL.todosView, MODEL.actsView, MODEL.turnsView, MODEL.filesView,
    () => { if (opt.statThrow) throw new Error('状态输入坏了'); return input; }, () => opt.shells || []);
}

test('分区隔离（视图模型层）：清单里混进 null 只 todos 一区交出 { err }；最近工具坏只 acts / files 两区坏；其余区照出、ticking 照算', () => {
  const v = dynViewRig({ todos: [{ content: '甲', status: 'pending' }, null] })(NOW);
  assert.equal(typeof v.todos.err, 'string', '清单数据坏了：只这一区交出异常占位');
  assert.deepEqual([v.stat.err, v.shells.err, v.acts.err, v.turns.err, v.files.err].filter(Boolean), [], '其余区照出');
  assert.deepEqual([typeof v.stat.state, Array.isArray(v.shells), Array.isArray(v.acts), typeof v.turns.sum, Array.isArray(v.files)],
    ['string', true, true, 'string', true], '其余区的数据都在（turns 是 { sum, rows } 对象）');
  const v2 = dynViewRig({ dyn: { acts: [null] } })(NOW);
  assert.deepEqual([typeof v2.acts.err, typeof v2.files.err, v2.ticking], ['string', 'string', false], '最近工具里一条坏了：acts 与 files 两区占位，ticking 不把它当真');
  assert.deepEqual([v2.stat.err, v2.todos.err, v2.shells.err, v2.turns.err].filter(Boolean), [], '其余区照出');
  const v3 = dynViewRig({ statThrow: true })(NOW);
  assert.equal(v3.stat.err, '状态输入坏了', '状态输入抛：只这一区占位');
  assert.deepEqual([v3.todos.err, v3.shells.err, v3.acts.err, v3.turns.err, v3.files.err].filter(Boolean), []);
  const v4 = dynViewRig({ todos: [null], dyn: { acts: [{ tid: 't1', name: 'Bash', kind: 'bash', preview: 'x', t0: NOW - 1000, done: false }] } })(NOW);
  assert.deepEqual([typeof v4.todos.err, v4.ticking], ['string', true], '一区坏不影响 ticking 照算（在跑的工具照走字）');
  const v5 = dynViewRig({ shells: [null] })(NOW);
  assert.deepEqual([typeof v5.shells.err, v5.ticking], ['string', false], '后台命令里一条坏了：只 shells 一区占位，ticking 遇 { err } 壳不抛');
  // 对照（变异）：_dynSec 的 catch 照抛——一区坏整份视图就没了
  const bad = dynViewRig({ todos: [null], mut: ["      console.error('[hg-dyn] 分区视图模型异常', e);\n      return { err: String((e && e.message) || e) };", '      throw e;'] });
  assert.throws(() => bad(NOW));
  // 对照（变异）：ticking 不防 { err } 壳——shells 坏时整份视图跟着抛
  const badTick = dynViewRig({ shells: [null], mut: ['(Array.isArray(v.shells) && v.shells.some(x => x.t0))', 'v.shells.some(x => x.t0)'] });
  assert.throws(() => badTick(NOW));
});

/** subpane.js 的 dirView 切出来真跑：dirRows / dirRowView 用真的 model.js 函数。 */
function dirViewRig(opt = {}) {
  const SUB = readWeb('harness/subpane.js').replace(/\r\n/g, '\n');
  const src = opt.mut ? mutant(SUB, opt.mut[0], opt.mut[1]) : SUB;
  const code = cutTwo(src, 'function dirView(now) {') + '\nreturn dirView;';
  const HG = { dyn: Object.assign({ agentsRpl: [] }, opt.dyn || {}), agents: opt.agents || {}, rplSeq: 0 };
  const fn = new Function('_HG', 'dirRows', 'dirRowView', '_AGENT_LABEL', '_dirExpanded', code)(
    HG, MODEL.dirRows, MODEL.dirRowView, { worker: '实施者' }, !!opt.expanded);
  return { fn, HG };
}

test('分区隔离（目录页视图模型）：回放档里混进 null 交出 { err, ticking: false }；正常时照出运行行与 ticking', () => {
  const ok = dirViewRig({ agents: { a: { done: false, desc: '在跑', t0: NOW - 1000, type: 'worker' } } }).fn(NOW);
  assert.deepEqual([ok.running.length, ok.running[0].st, ok.ticking, ok.err], [1, 'run', true, undefined]);
  const badRow = dirViewRig({ dyn: { agentsRpl: [null] } }).fn(NOW);
  assert.deepEqual([typeof badRow.err, badRow.ticking], ['string', false], '回放档坏：交出异常占位、不起钟');
  // 对照（变异）：dirView 的 catch 照抛——整页视图就没了
  const bad = dirViewRig({ dyn: { agentsRpl: [null] }, mut: ["      console.error('[hg-sub-dir] 目录视图模型异常', e);\n      return { err: String((e && e.message) || e), ticking: false };", '      throw e;'] });
  assert.throws(() => bad.fn(NOW));
});

test('分区隔离（组件层）：on.view 抛整页占位；某区 { err } 只那区占位；嵌套行数据坏只那一区占位', async () => {
  const boom = dynOn(null);
  boom.view = () => { throw new Error('boom'); };
  const h1 = render(createElement(DynPage, { store: dynStore({}), on: boom, tid: '__dyn__' }));
  assert.match(h1, /\[hg-dyn\] 分区渲染异常 动态页 boom/);
  assert.ok(!h1.includes('data-hg-sec="todos"') && !h1.includes('data-hg-sec="turns"'), '整页占位，不画其余分区');
  // 某区给 { err }：只那一区占位
  const v2 = Object.assign(sampleView(), { stat: { err: 'xx' } });
  const h2 = render(createElement(DynPage, { store: dynStore({}), on: dynOn(v2), tid: '__dyn__' }));
  assert.match(h2, /\[hg-dyn\] 分区渲染异常 stat xx/);
  assert.match(h2, /data-hg-sec="todos"/);
  assert.match(h2, /data-hg-sec="files"/);
  // 嵌套行数据坏（折叠组的 rows 不是数组）：只 todos 一区占位
  const v3 = Object.assign(sampleView(), {
    todos: Object.assign({}, sampleView().todos, { pend: { count: 1, open: true, rows: null } }),
  });
  const h3 = render(createElement(DynPage, { store: dynStore({}), on: dynOn(v3), tid: '__dyn__' }));
  assert.match(h3, /\[hg-dyn\] 分区渲染异常 todos/);
  assert.match(h3, /data-hg-sec="turns"/);
  assert.match(h3, /data-hg-sec="files"/);
  // 目录页：on.view 抛 → 整页占位；行数据坏 → 整页占位（目录整页一份 try）
  const bon = { view: () => { throw new Error('dirboom'); }, dirClick() {}, dirToggle() {} };
  const h4 = render(createElement(DirPage, { store: createStore({ capsuleRev: 0, subActive: '__dir__' }), on: bon, tid: '__dir__' }));
  assert.match(h4, /\[hg-dyn\] 分区渲染异常 目录 dirboom/);
  const v5 = { running: [null], endedN: 0, max: 20, folded: false, shown: [], ticking: false };
  const h5 = render(createElement(DirPage, { store: createStore({ capsuleRev: 0, subActive: '__dir__' }), on: Object.assign({}, bon, { view: () => v5 }), tid: '__dir__' }));
  assert.match(h5, /\[hg-dyn\] 分区渲染异常 目录/);
  // 对照（变异）：产物的 on.view 与 renderBody 的 catch 照抛——组件一异常整棵根就倒了
  const DYN_JS = readWeb('harness/subpane/dyn.js').replace(/\r\n/g, '\n');
  const DIR_JS = readWeb('harness/subpane/dir.js').replace(/\r\n/g, '\n');
  const badDyn = (await loadSource(mutant(DYN_JS,
    '    } catch (e) {\n      console.error("[hg-dyn] 视图模型异常", e);\n      return { err: String(e && e.message || e), ticking: false };\n    }',
    '    } catch (e) {\n      throw e;\n    }') + '\n// ' + Math.random() + '\n', 'harness/subpane/dyn.js')).DynPage;
  assert.throws(() => render(createElement(badDyn, { store: dynStore({}), on: boom, tid: '__dyn__' })), '变异体：on.view 抛照抛，没有整页占位');
  const badDir = (await loadSource(mutant(DIR_JS,
    '  } catch (e) {\n    console.error("[hg-sub-dir] 分区渲染异常 目录", e);\n    return errSec(String(e && e.message || e));\n  }',
    '  } catch (e) {\n    throw e;\n  }') + '\n// ' + Math.random() + '\n', 'harness/subpane/dir.js')).DirPage;
  assert.throws(() => render(createElement(badDir, { store: createStore({ capsuleRev: 0, subActive: '__dir__' }), on: Object.assign({}, bon, { view: () => v5 }), tid: '__dir__' })), '变异体：行数据坏照抛');
});

// ---------------------------------------------------------------- 秒表门控（组件层，桩链真跑 effect）

/** 把产物加载进来、react / timers / useui 换成桩：返回 { Comp, rig }。 */
async function pageRig(rel, name, opt = {}) {
  const src0 = readWeb(rel).replace(/\r\n/g, '\n');
  const src = opt.mut ? mutant(src0, opt.mut[0], opt.mut[1]) : src0;
  const rig = { effects: [], sets: 0, interval: [], cleared: [], tickFn: null };
  globalThis.__rig = rig;
  globalThis.clearInterval = (id) => rig.cleared.push(id);   // 组件里清定时器用的是全局 clearInterval
  // 每次给的桩都要是一个新的 URL：同一 URL 的 ES 模块只求值一次，桩里记下的 R 会一直指着第一个 rig
  const url = (s) => 'data:text/javascript;base64,' + Buffer.from(s + '\n// ' + Math.random() + '\n', 'utf8').toString('base64');
  const hooksUrl = url('const R = globalThis.__rig;\n'
    + 'export function useEffect(fn, deps) { R.effects.push(fn); }\n'
    + 'export function useMemo(fn) { return fn(); }\n'
    + 'export function useState(init) { const v = typeof init === "function" ? init() : init; return [v, () => { R.sets++; }]; }\n'
    + 'export const Fragment = Symbol("Fragment");\n');
  const jsxUrl = url('export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
    + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");\n');
  const timersUrl = url('const R = globalThis.__rig;\n'
    + 'export function interval(fn, ms) { R.interval.push(ms); R.tickFn = fn; return 7 + R.interval.length; }\n'
    + 'export function clearInterval(id) { R.cleared.push(id); }\n');
  const uiUrl = url('export function useUi(store, key) { return store.get()[key]; }\n');
  const code = src
    .replace('"react/jsx-runtime"', JSON.stringify(jsxUrl))
    .replace('"react"', JSON.stringify(hooksUrl))
    .replace('"../../core/timers.js"', JSON.stringify(timersUrl))
    .replace('"../useui.js"', JSON.stringify(uiUrl))
    + '\n// ' + Math.random() + '\n';
  const mod = await loadSource(code);
  return { Comp: mod[name], rig };
}

test('秒表门控（动态页 / 目录页组件）：分屏收着、没激活、没在跑计时都不起钟；页面藏着钟到点不补；重新展开补一拍', async (t) => {
  const origClear = globalThis.clearInterval;
  t.after(() => { globalThis.clearInterval = origClear; delete globalThis.__rig; });
  const cases = [['harness/subpane/dyn.js', 'DynPage', '__dyn__'], ['harness/subpane/dir.js', 'DirPage', '__dir__']];
  const run = async (rel, name, activeId, fields, ticking, opt = {}) => {
    const { Comp, rig } = await pageRig(rel, name, opt);
    Comp({
      store: createStore(Object.assign({ capsuleRev: 1, subActive: activeId, subOpen: true }, fields)),
      on: { view: () => ({ ticking }), jumpRow() {}, copy() {}, procToggle() {}, dirClick() {}, dirToggle() {} }, tid: activeId,
    });
    assert.equal(rig.effects.length, 2, name + '：两条 effect（补拍 + 秒表）');
    const cleanup = rig.effects[1]();
    return { rig, cleanup };
  };
  for (const [rel, name, activeId] of cases) {
    const a = await run(rel, name, activeId, {}, true);
    assert.deepEqual([a.rig.interval, typeof a.cleanup], [[1000], 'function'], name + '：齐了才起钟（1000ms）');
    a.cleanup();
    assert.deepEqual([a.rig.cleared.length, a.rig.cleared[0]], [1, 8], name + '：卸掉就清掉定时器');
    const b = await run(rel, name, activeId, { subOpen: false }, true);
    assert.deepEqual([b.rig.interval, b.cleanup], [[], undefined], name + '：分屏收着不起钟');
    const c = await run(rel, name, activeId, { subActive: '__other__' }, true);
    assert.deepEqual([c.rig.interval, c.cleanup], [[], undefined], name + '：没激活不起钟');
    const d = await run(rel, name, activeId, {}, false);
    assert.deepEqual([d.rig.interval, d.cleanup], [[], undefined], name + '：没有在跑的计时不起钟');
    // 重新展开补一拍：第一条 effect 在 active && subOpen 时才 setNow
    const e1 = await run(rel, name, activeId, {}, true);
    e1.rig.sets = 0; e1.rig.effects[0]();
    assert.equal(e1.rig.sets, 1, name + '：激活且分屏开着，补一拍');
    const e2 = await run(rel, name, activeId, { subOpen: false }, true);
    e2.rig.sets = 0; e2.rig.effects[0]();
    assert.equal(e2.rig.sets, 0, name + '：分屏收着不补拍');
    // 页面藏着：钟到点不动（Node 里没有 document 时算可见）
    const f = await run(rel, name, activeId, {}, true);
    f.rig.sets = 0;
    globalThis.document = { hidden: true };
    try { f.rig.tickFn(); assert.equal(f.rig.sets, 0, name + '：页面藏着钟到点不动'); } finally { delete globalThis.document; }
    f.rig.tickFn();
    assert.equal(f.rig.sets, 1, name + '：页面可见钟到点补一拍');
    // 对照（变异）：四道门控各拿掉一条
    const bad1 = await run(rel, name, activeId, { subOpen: false }, true,
      { mut: ['if (!active || !ticking || !subOpen) return void 0;', 'if (!active || !ticking) return void 0;'] });
    assert.equal(bad1.rig.interval.length, 1, name + ' 变异体：分屏收着也起钟');
    const bad2 = await run(rel, name, activeId, {}, false,
      { mut: ['if (!active || !ticking || !subOpen) return void 0;', 'if (!active || !subOpen) return void 0;'] });
    assert.equal(bad2.rig.interval.length, 1, name + ' 变异体：没在跑计时也起钟');
    const bad3 = await run(rel, name, activeId, { subOpen: false }, true,
      { mut: ['if (active && subOpen) setNow(Date.now());', 'if (active) setNow(Date.now());'] });
    bad3.rig.sets = 0; bad3.rig.effects[0]();
    assert.equal(bad3.rig.sets, 1, name + ' 变异体：分屏收着也补拍');
    const bad4 = await run(rel, name, activeId, {}, true,
      { mut: ['if (typeof document === "undefined" || !document.hidden) setNow(Date.now());', 'if (true) setNow(Date.now());'] });
    bad4.rig.sets = 0;
    globalThis.document = { hidden: true };
    try { bad4.rig.tickFn(); assert.equal(bad4.rig.sets, 1, name + ' 变异体：页面藏着钟到点也补拍'); } finally { delete globalThis.document; }
  }
});
