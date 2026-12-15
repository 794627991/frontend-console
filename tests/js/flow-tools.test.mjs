// 会话流里的工具行（web/js/harness/flow/work.jsx 的 ToolRow / ToolDetail / GroupRow）：一行摘要写什么、详情体点开才建
// 且默认开合怎么定、各类详情体长什么样、查阅统计组怎么汇总与去重。
//
// 用 helpers/flow-rig.mjs 把投影行装成展示单元，再按 ES 模块加载真的组件渲染成 HTML 串（react-dom/server）。
// 每条带变异对照（改坏一处产物源码再加载，对应断言必须红）。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { flowRig, mutantOf, watchErrors } from './helpers/flow-rig.mjs';

const rig = await flowRig();
const { world, draw, work } = rig;
const T0 = 1790000000000;
let rid = 0;
const R = (turnId, kind, at, f) => Object.assign({ rowId: ++rid, turnId, kind, at, atSeq: rid }, f);
const flatOf = (unit) => unit.items.flatMap((it) => (it.type === 'work' ? it.items : [it]));
const toolOf = (unit, name) => {
  const it = flatOf(unit).find((x) => x.type === 'tool' && x.row.tool === name);
  assert.ok(it, '这个回合里没有工具行 ' + name);
  return it;
};
const groupOf = (unit) => flatOf(unit).find((x) => x.type === 'group');
const rowHtml = (w, item, mod) => draw(w.ctx, (mod || work).ToolRow, { item, unit: w.units()[0] });
const groupHtml = (w, item, mod) => draw(w.ctx, (mod || work).GroupRow, { item, unit: w.units()[0] });
const tool = (id, name, status, input, extra) => R('t1', 'tool_call', T0 + 1000 + id * 100,
  Object.assign({ tool: name, status, input, startedAt: T0 + 1000 + id * 100, endedAt: T0 + 1090 + id * 100, tid: 'call_' + id }, extra));
const open_ = (html) => (html.match(/ class="fl-tbody[^"]*"/g) || []);

/** 一个做完的回合：用户问、两条查阅、一条命令、一处编辑、一句结论。 */
function doneTurn(extraTools) {
  return [R('t1', 'turn_header', T0, { state: 'success', origin: 'userInput', startedAt: T0, endedAt: T0 + 9000 }),
    R('t1', 'user_input', T0, { text: '看看', files: [], images: 0 }),
    ...extraTools,
    R('t1', 'assistant_text', T0 + 8000, { text: '好了', model: 'm' })];
}
const READ = (id, file, status) => tool(id, 'Read', status || 'success', { file_path: '/p/' + file });
const BASH = (id, status, extra) => tool(id, 'Bash', status || 'success', { command: 'npm test' },
  Object.assign({ output: 'ok' }, extra));
const EDIT = (id, status, extra) => tool(id, 'Edit', status || 'success', { file_path: '/p/a.py', old_string: 'x', new_string: 'y' }, extra);
const RUNNING = { busy: true, curTurn: 't1' };
/** 还在跑的回合：用户问、命令与编辑都做完了、回合还没收尾。 */
function runningTurn() {
  return [R('t1', 'turn_header', T0, { state: 'running', origin: 'userInput', startedAt: T0 }),
    R('t1', 'user_input', T0, { text: '看看', files: [], images: 0 }),
    READ(1, 'a.py'), BASH(2), EDIT(3, 'success', { dln: [] })];
}

test('详情体点开才建；默认一律收着：做完的回合收着，进行中的回合里改动的详情也不自动摊开；还在跑的工具不出详情；点过的听用户', async (t) => {
  watchErrors(t);
  const done = world(doneTurn([READ(1, 'a.py'), BASH(2), EDIT(3)]));
  assert.deepEqual([open_(rowHtml(done, toolOf(done.units()[0], 'Bash'))), open_(rowHtml(done, toolOf(done.units()[0], 'Edit')))], [[], []],
    '做完的回合：命令与改动都收着');
  const run = world(runningTurn(), RUNNING);
  const u = run.units()[0];
  assert.equal(u.running, true, '前提：回合在跑');
  assert.deepEqual(open_(rowHtml(run, toolOf(u, 'Edit'))), [], '进行中的回合里改动的详情也不自动摊开');
  assert.deepEqual([open_(rowHtml(run, toolOf(u, 'Bash'))), open_(rowHtml(run, toolOf(u, 'Read')))], [[], []], '命令、查阅收着');
  assert.deepEqual(open_(rowHtml(run, { type: 'tool', key: 'x', row: { rowId: 99, tool: 'Edit', status: 'running', input: {} } })), [],
    '工具自己还在跑：不出详情');
  run.vm.mem.tools.set(u.rows.find((r) => r.tool === 'Bash').rowId, true);
  run.vm.mem.tools.set(u.rows.find((r) => r.tool === 'Edit').rowId, false);
  assert.deepEqual([open_(rowHtml(run, toolOf(u, 'Bash'))), open_(rowHtml(run, toolOf(u, 'Edit')))],
    [[' class="fl-tbody"'], []], '点过的听用户：命令点开了在、改动点成收起不在');
  // 对照：做完就开（不看回合在不在跑、不看类别、不看点过的）
  const bad = await mutantOf('harness/flow/work.js', 'const open = toolOpen(vm.mem, row.rowId);', 'const open = !!row.endedAt;');
  assert.deepEqual(open_(rowHtml(run, toolOf(u, 'Edit'), bad)), [' class="fl-tbody diff"'],
    '对照自己失效了：换成「做完就开」时进行中的回合里改动的详情摊开了');
  assert.deepEqual([open_(rowHtml(done, toolOf(done.units()[0], 'Bash'), bad)), open_(rowHtml(run, toolOf(u, 'Bash'), bad))],
    [[' class="fl-tbody"'], [' class="fl-tbody"']], '对照自己失效了：只看做完没做完时做完的回合也开、命令也开');
});

test('命令的详情体：命令照写、输出在后；输出截到 8000 字加省略号', async (t) => {
  watchErrors(t);
  const w = world(doneTurn([BASH(2, 'success', { output: 'x'.repeat(9000) })]), RUNNING);
  const u = w.units()[0];
  const item = toolOf(u, 'Bash');
  w.vm.mem.tools.set(item.row.rowId, true);
  const html = rowHtml(w, item);
  assert.ok(html.includes('<pre class="fl-tout">npm test</pre>'), '命令照写');
  assert.ok(html.includes('<pre class="fl-tout">' + 'x'.repeat(8000) + '…</pre>'), '输出截到 8000 字加省略号');
  assert.equal(html.includes('x'.repeat(8001)), false, '没有整段照搬');
  // 命令多长都照写
  const long = 'echo ' + 'y'.repeat(9000);
  const w2 = world(doneTurn([BASH(2, 'success', { input: { command: long }, output: '' })]), RUNNING);
  const it2 = toolOf(w2.units()[0], 'Bash');
  w2.vm.mem.tools.set(it2.row.rowId, true);
  const h2 = rowHtml(w2, it2);
  assert.ok(h2.includes('<pre class="fl-tout">' + long + '</pre>'), '命令不截');
  assert.equal(open_(h2).length + (h2.match(/<pre class="fl-tout">/g) || []).length, 2, '没有输出就不出第二块');
  // 对照：输出不截
  const bad = await mutantOf('harness/flow/work.js', 'children: clip(out, OUT_MAX)', 'children: out');
  assert.equal(rowHtml(w, item, bad).includes('x'.repeat(9000)), true, '对照自己失效了：不截时整段都在');
});

test('出错的命令：行标红、行尾写「执行失败」、输出那一块标红、悬停是出错输出的前 400 字', async (t) => {
  watchErrors(t);
  const out = 'e'.repeat(600);
  const w = world(doneTurn([BASH(2, 'error', { output: out })]));
  const item = toolOf(w.units()[0], 'Bash');
  const html = rowHtml(w, item);
  assert.match(html, /^<div class="fl-tool fail" data-row="r\d+">/, '行标红');
  assert.ok(html.includes('<span class="fl-tstate" title="' + 'e'.repeat(400) + '…">执行失败</span>'), '状态词与悬停');
  w.vm.mem.tools.set(item.row.rowId, true);
  assert.ok(rowHtml(w, item).includes('<pre class="fl-tout err">' + 'e'.repeat(600) + '</pre>'), '点开后出错的那块标红、全文在');
  // 被取消的写「已停止」；做完的不写状态词
  const gone = world(doneTurn([BASH(2, 'cancelled'), BASH(3, 'success')]));
  const gu = gone.units()[0];
  assert.ok(rowHtml(gone, toolOf(gu, 'Bash')).includes('>已停止</span>'), '被取消的写已停止');
  const quiet = rowHtml(gone, gu.items.length && flatOf(gu).filter((x) => x.type === 'tool' && x.row.status === 'success')[0]);
  assert.equal(quiet.includes('fl-tstate'), false, '做完的不写状态词');
  // 对照：出错的悬停不截
  const bad = await mutantOf('harness/flow/work.js', 'title: fail ? clip(row.output, 400) : void 0', 'title: fail ? row.output : void 0');
  assert.ok(rowHtml(w, item, bad).includes('<span class="fl-tstate" title="' + 'e'.repeat(600) + '">'), '对照自己失效了：不截时悬停是全文');
});

test('命令行有描述：行上写描述（普通文字的样式），悬停是命令；点开的详情体里命令照写', async (t) => {
  watchErrors(t);
  const w = world(doneTurn([BASH(2, 'success', { input: { command: 'npm test', description: '跑一遍测试' } })]), RUNNING);
  const item = toolOf(w.units()[0], 'Bash');
  const html = rowHtml(w, item);
  assert.ok(html.includes('<span class="fl-ttitle" title="npm test">跑一遍测试</span>'), '行上是描述，悬停是命令');
  assert.equal(html.includes('>npm test</span>'), false, '行上不露整条命令');
  w.vm.mem.tools.set(item.row.rowId, true);
  assert.ok(rowHtml(w, item).includes('<pre class="fl-tout">npm test</pre>'), '点开的详情体里命令照写');
  // 对照：正文不看「普通文字」的标记，描述按命令的等宽样式画（描述本身认不认的对照在 flow-model 的 toolBrief 用例里）
  const mono = await mutantOf('harness/flow/work.js', 'b.plain ? b.clip ? "fl-ttitle" : "fl-tsub" : "fl-ttext"', '"fl-ttext"');
  assert.ok(rowHtml(w, item, mono).includes('<span class="fl-ttext" title="npm test">跑一遍测试</span>'), '对照自己失效了：样式没变回等宽');
});

test('没归到三类里的工具：详情体是入参（原样）加输出；入参还没到齐当空的，不抛', async (t) => {
  watchErrors(t);
  const MCP = (id, input, extra) => tool(id, 'mcp__serial__send_burst', 'success', input, Object.assign({ output: 'sent' }, extra));
  const w = world(doneTurn([MCP(2, { port: 'COM3', text: 'hi' })]), RUNNING);
  const item = toolOf(w.units()[0], 'mcp__serial__send_burst');
  assert.match(rowHtml(w, item), /<span class="fl-tname">MCP<\/span>/, '类别词写 MCP');
  w.vm.mem.tools.set(item.row.rowId, true);
  const html = rowHtml(w, item);
  assert.ok(html.includes('<pre class="fl-tin">' + ['{', '  &quot;port&quot;: &quot;COM3&quot;,', '  &quot;text&quot;: &quot;hi&quot;', '}'].join('\n') + '</pre>'),
    '入参缩进打印、原样');
  assert.ok(html.includes('<pre class="fl-tout">sent</pre>'), '输出在后');
  // 入参没到齐（模型给少了字段、工具刚起跑）：当空的
  for (const input of [undefined, {}, null]) {
    const w2 = world(doneTurn([MCP(2, input, { output: '' })]), RUNNING);
    const it2 = toolOf(w2.units()[0], 'mcp__serial__send_burst');
    w2.vm.mem.tools.set(it2.row.rowId, true);
    const h2 = rowHtml(w2, it2);
    assert.equal((h2.match(/<pre /g) || []).length, 0, '入参是 ' + String(input) + '：详情体里一块都没有');
  }
  // 对照：入参当对象丢掉不画
  const bad = await mutantOf('harness/flow/work.js', 'v && typeof v !== "object" ? /* @__PURE__ */ jsx("pre", { className: "fl-tin", children: String(v) }) : null',
    'null');
  assert.equal(rowHtml(w, item, bad).includes('fl-tin'), false, '对照自己失效了：不画时没有入参那一块');
});

test('改动类工具的详情体是真的 diff（带限高的外壳）；出错的编辑照样看得到它想改什么；起始行后到，行号跟着变对', async (t) => {
  watchErrors(t);
  const mk = (status, extra) => world(doneTurn([EDIT(3, status, Object.assign({
    input: { file_path: '/p/a.py', old_string: 'def f():\n    return 1\n', new_string: 'def f():\n    return 2\n' } }, extra))]), RUNNING);
  const openIt = (w) => {
    const item = toolOf(w.units()[0], 'Edit');
    w.vm.mem.tools.set(item.row.rowId, true);
    return rowHtml(w, item);
  };
  const ok = openIt(mk('success'));
  assert.ok(ok.includes('<div class="fl-tbody diff"><div class="h-diff"'), '改动类的外壳带限高的类');
  assert.equal((ok.match(/<span class="d-ln">[^<]+<\/span>/g) || []).length, 0, '没有起始行：行号列空着，不拿第 1 行冒充');
  const failed = openIt(mk('error'));
  assert.ok(failed.includes('<div class="h-diff"'), '出错的编辑照样画它想改什么');
  assert.ok(failed.includes('return 2'), '新文本在 diff 里');
  const late = openIt(mk('success', { dln: [259] }));
  assert.ok(late.includes('<span class="d-ln">259</span>'), '起始行后到：行号是文件里的行号');
  // 对照：改动类不画 diff、画成入参与输出
  const bad = await mutantOf('harness/flow/work.js', 'if (cfg.kind === "diff") return /* @__PURE__ */ jsx("div", { className: "h-diff", dangerouslySetInnerHTML: { __html: diffHtmlFor(row) } });',
    'if (cfg.kind === "diff") return null;');
  const w = mk('success', { dln: [259] });
  const item = toolOf(w.units()[0], 'Edit');
  w.vm.mem.tools.set(item.row.rowId, true);
  assert.equal(rowHtml(w, item, bad).includes('h-diff'), false, '对照自己失效了：不画 diff 时详情体里没有它');
});

test('提问的记录（照 ZCode）：行里只有类别词和几个问题；点开是「问题 + 答案」，当时给的选项不列；都没答的写明', async (t) => {
  watchErrors(t);
  const ASK = 'mcp__harness__ask_user';
  const q = (id, status, output) => tool(id, ASK, status, { questions: [{ question: '用哪一种？', options: [{ label: '甲' }, { label: '乙' }] },
    { question: '要不要继续？', options: [] }] }, { output });
  const w = world(doneTurn([q(2, 'success', '回答：用哪一种？ → 甲；要不要继续？ → 不要')]));
  const item = toolOf(w.units()[0], ASK);
  const line = rowHtml(w, item);
  assert.ok(line.includes('<span class="fl-tname">已询问</span>'), '做完的写已询问');
  assert.ok(line.includes('>2 个问题</span>'), '行里只写几个问题，不写问题本身');
  assert.equal(line.includes('用哪一种'), false, '问题本身点开才见');
  w.vm.mem.tools.set(item.row.rowId, true);
  const html = rowHtml(w, item);
  assert.ok(html.includes('<p class="fl-ask-qtext">用哪一种？</p><p class="fl-ask-ans">甲</p>'), '问题 + 答案');
  assert.ok(html.includes('<p class="fl-ask-ans">不要</p>'), '第二题的答案');
  assert.equal((html.match(/甲/g) || []).length, 1, '选项「甲」不另列');
  // 都没答的：行里写明，点开每题写「未提供回答」
  const none = world(doneTurn([q(2, 'success', '')]));
  const ni = toolOf(none.units()[0], ASK);
  assert.ok(rowHtml(none, ni).includes('>未提供回答</span>'));
  none.vm.mem.tools.set(ni.row.rowId, true);
  assert.equal((rowHtml(none, ni).match(/>未提供回答<\/p>/g) || []).length, 2);
  // 还在问的写正在询问
  const ask = world(runningTurn().slice(0, 2).concat([q(3, 'running', '')]), RUNNING);
  assert.ok(rowHtml(ask, toolOf(ask.units()[0], ASK)).includes('<span class="fl-tname fl-flow">正在询问</span>'));
  // 对照：点开也不画问答
  const bad = await mutantOf('harness/flow/work.js', 'if (isAskTool(row.tool || "")) return /* @__PURE__ */ jsx(AskDetail, { row });',
    'if (isAskTool(row.tool || "")) return null;');
  assert.equal(rowHtml(w, item, bad).includes('fl-ask-q'), false, '对照自己失效了：不画时没有问答');
});

test('还在跑的工具行：行标成在跑、类别词扫光、行尾的状态词带耗时', async (t) => {
  watchErrors(t);
  const w = world(runningTurn(), RUNNING);
  const item = toolOf(w.units()[0], 'Edit');
  item.row = Object.assign({}, item.row, { status: 'running', endedAt: undefined, startedAt: Date.now() - 5000 });
  const html = rowHtml(w, item);
  assert.match(html, /^<div class="fl-tool run" data-row="r\d+">/, '行标成在跑');
  assert.ok(html.includes('<span class="fl-tname fl-flow">正在编辑</span>'), '类别词是进行中的说法、带扫光');
  assert.match(html, /<span class="fl-tstate">执行中 · \d+ 秒<\/span>/, '行尾状态词带耗时');
  assert.equal(html.includes('a.py'), true, '文件名在行上');
  // 做完的：不扫光，类别词是做完的说法，不带耗时
  const done = world(doneTurn([EDIT(3)]));
  const d = rowHtml(done, toolOf(done.units()[0], 'Edit'));
  assert.ok(d.includes('<span class="fl-tname">已编辑</span>'));
  assert.equal(d.includes('fl-flow'), false);
  assert.equal(d.includes('fl-tstate'), false);
  // 对照：在跑也不带耗时
  const bad = await mutantOf('harness/flow/work.js', 'const state = toolStatusText(row, item.sub) + (running ? " · " + durationText(rowElapsedMs(row, now)) : "");',
    'const state = toolStatusText(row, item.sub);');
  assert.ok(rowHtml(w, item, bad).includes('<span class="fl-tstate">执行中</span>'), '对照自己失效了：不带耗时时只剩状态词');
});

test('查阅统计组：一行汇总；在跑显示执行中；点开是去重后的各行（同一个文件读两遍算一条），各行自己还能点开', async (t) => {
  watchErrors(t);
  const w = world(doneTurn([READ(1, 'a.py'), READ(2, 'a.py'), READ(3, 'b.py'), tool(4, 'Grep', 'success', { pattern: 'x' })]));
  const u = w.units()[0];
  const g = groupOf(u);
  assert.ok(g, '前提：连续的查阅归成一组');
  const html = groupHtml(w, g);
  assert.ok(html.includes('<span class="fl-tname">查阅</span>'), '类别词');
  assert.ok(html.includes('<span class="fl-ttext">1 搜索 · 2 文件</span>'), '同一个文件读两遍算一条：两个文件、一次搜索');
  assert.equal((html.match(/ class="fl-trow"/g) || []).length, 1, '收着：只有组头一行');
  w.vm.mem.groups.add(g.key);
  const open = groupHtml(w, g);
  assert.equal((open.match(/ class="fl-tool" data-row="r\d+"/g) || []).length, 3, '点开：去重后的三行');
  assert.equal(open.includes('data-row="r2"'), false, '重复的那一行不在');
  assert.equal((open.match(/ class="fl-tbody/g) || []).length, 0, '各行的详情默认还是收着');
  w.vm.mem.tools.set(g.rows[0].row.rowId, true);
  assert.equal((groupHtml(w, g).match(/ class="fl-tbody/g) || []).length, 1, '点开其中一行：它的详情在');
  assert.match(groupHtml(w, g), new RegExp('data-row="r' + g.rows[0].row.rowId + '"><button[\\s\\S]*?</button><div class="fl-tbody">'),
    '详情体就在那一行下面');
  // 组里最后一条还在跑：组尾写执行中
  const run = world([R('t1', 'turn_header', T0, { state: 'running', origin: 'userInput', startedAt: T0 }),
    R('t1', 'user_input', T0, { text: '看看', files: [], images: 0 }), READ(1, 'a.py'), READ(2, 'b.py', 'running')], RUNNING);
  run.vm.mem.groups.add(groupOf(run.units()[0]).key);
  assert.ok(groupHtml(run, groupOf(run.units()[0])).includes('<span class="fl-tstate fl-flow">执行中</span>'), '组里还有在跑的：组尾写执行中');
  assert.equal(html.includes('fl-tstate'), false, '都读完了不写');
  // 对照：不去重
  const bad = await mutantOf('harness/flow/work.js', 'if (!seen.has(k)) {', 'if (true) {');
  assert.equal((groupHtml(w, g, bad).match(/ class="fl-tool" data-row="r\d+"/g) || []).length, 4, '对照自己失效了：不去重时四行');
});

test('输入在投影里被截过（后端只留开头一段、行上带原文行数）：行首的统计——写得准的照原文行数给，算不准的不给；点开先说明只留了开头一段', async (t) => {
  watchErrors(t);
  const CLIPPED = 'x'.repeat(4000) + '…';
  const w = world([R('t1', 'turn_header', T0, { state: 'running', origin: 'userInput', startedAt: T0 }),
    R('t1', 'user_input', T0, { text: '看看', files: [], images: 0 }),
    tool(2, 'Write', 'success', { file_path: '/p/big.js', content: CLIPPED }, { output: 'ok', trunc: { content: 300 } }),
    EDIT(3, 'success', { input: { file_path: '/p/a.py', old_string: 'short', new_string: CLIPPED }, trunc: { new_string: 300 } }),
    EDIT(4, 'success', { input: { file_path: '/p/b.py', old_string: 'short', new_string: 'long' } }),
  ], RUNNING);
  const u = w.units()[0];
  const edits = flatOf(u).filter((x) => x.type === 'tool' && x.row.tool === 'Edit');
  const [wr, er, plain] = [toolOf(u, 'Write'), edits[0], edits[1]];
  assert.equal(rowHtml(w, er).includes('d-cut'), false, '回合在跑、没点开：详情体不建，说明也谈不上');
  for (const it of [wr, er, plain]) w.vm.mem.tools.set(it.row.rowId, true);
  assert.ok(rowHtml(w, wr).includes('<span class="fl-stat"><i class="add">+300</i><i class="del">-0</i></span>'), '被截过的写文件：照原文行数');
  assert.equal(rowHtml(w, er).includes('fl-stat'), false, '被截过的编辑：增删行数算不准，不给');
  assert.ok(rowHtml(w, plain).includes('<span class="fl-stat"><i class="add">+1</i><i class="del">-1</i></span>'), '没截过的照常给');
  assert.ok(rowHtml(w, er).includes('<div class="fl-tbody diff"><div class="h-diff"><div class="d-cut">输入过长，这里只留了开头一段：新文本（原文 300 行）</div><div class="d-del">'),
    '说明在最前头');
  assert.ok(rowHtml(w, wr).includes('<div class="d-cut">输入过长，这里只留了开头一段：写入的内容（原文 300 行）</div>'), '写文件的说明');
  assert.equal(rowHtml(w, plain).includes('d-cut'), false, '没截过的没有说明');
  // 对照：算不准的也给一个数——偏小的统计上了界面
  const bad = await mutantOf('harness/flow/work.js', 'const b = toolBrief(row);',
    'const b = Object.assign({}, toolBrief(row), { stat: { add: 1, del: 1 } });');
  assert.ok(rowHtml(w, er, bad).includes('<span class="fl-stat"><i class="add">+1</i><i class="del">-1</i></span>'), '对照自己失效了：算不准的没给');
});
