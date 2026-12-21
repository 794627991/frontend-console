// 会话页的派生账（harness/flow/ledger.js）与子代理的续派（harness/flow/agentfile.js 的 resumeAgent）：帧里的行到了，
// 动态页的「最近工具」与回合历史、待办区、子智能体目录的回放档要跟着记的那几笔各记成什么；哪个子代理算已经结束。
// 外加一条接线：会话页交出来的档案入口（harness/panel.js 的 agentHost，从源码里切出来真跑）必须齐档案层要的
// 每一个——少一个，真实页面一帧就抛，而单测里的替身是自己写的、照样全绿。
//
// 纯函数按 ES 模块加载真的它们来测，每条带变异对照（改坏一处源码再加载，对应断言必须红）。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { cut, readWeb, run } from './helpers/async-rig.mjs';
import { loadSource, web } from './helpers/load-web.mjs';

const { AGENT_ENV, closeAgent, fileRunning, resumeAgent } = await web('harness/flow/agentfile.js');
const L = await web('harness/flow/ledger.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(part, from, to) {
  const good = readWeb('harness/flow/' + part + '.js');
  const bad = good.replace(from, to);
  assert.notEqual(bad, good, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/' + part + '.js');
}

const T0 = 1790000000000;

// ---- 最近工具 ----

const call = (tool, input, over) => Object.assign({ kind: 'tool_call', tid: 'c1', rowId: 7, tool, status: 'running', input }, over);

test('最近工具：一行刚起跑的工具调用记成一条——命令记全文、读文件记路径、改文件记文件名、MCP 工具记「服务 · 工具」；没有调用号的不记', async () => {
  const one = (tool, input, over) => L.actOf(call(tool, input, over), T0);
  assert.deepEqual(one('Bash', { command: 'npm test 2>&1' }),
    { tid: 'c1', rowId: 7, name: 'Bash', label: 'Bash', preview: 'npm test 2>&1', kind: 'bash', t0: T0 }, '带着行号（右侧面板点了要跳回这一行）');
  assert.deepEqual([one('PowerShell', { command: 'dir' }).preview, one('PowerShell', { cmd: 'dir' }).preview],
    ['dir', 'dir'], '命令行：command 或 cmd');
  assert.deepEqual([one('Read', { file_path: 'src/a.js' }).preview, one('Read', { file_path: 'src/a.js' }).kind],
    ['src/a.js', 'file']);
  const edit = one('Edit', { file_path: 'src/a.js', old_string: 'a', new_string: 'b' });
  assert.deepEqual([edit.preview, edit.kind], ['a.js', 'diff'], '改动类：记文件名');
  assert.deepEqual([one('Grep', { pattern: 'foo', path: 'src' }).preview, one('mcp__harness__ask_user', {}).label],
    ['foo', '提问'], '搜索记关键字；工程自己的提问工具在界面上叫「提问」');
  const mcp = one('mcp__demo__query', { q: 'x' });
  assert.deepEqual([mcp.label, mcp.preview, mcp.kind], ['query (demo)', 'demo · query', 'default'],
    '没登记过的 MCP 工具：名字写成「工具 (服务)」，预览写「服务 · 工具」，不拿入参的 JSON 充数');
  assert.deepEqual([one('SomeTool', { command: 'x' }).preview, one('SomeTool', {}).preview, one('TodoWrite', { todos: [] }).kind],
    ['x', '', 'todo'], '没登记过的普通工具：按键的优先级抽一个值；空入参留空');
  assert.equal(L.actOf(call('Bash', { command: 'ls' }, { tid: '' }), T0), null, '没有调用号：收尾时对不上号，不记');
  assert.equal(L.actOf(null, T0), null);
  // 对照：单行类的不取它自己的字段，退回记工具名
  const bad = await mutant('ledger', "  const preview = (cfg.mode === 'one-line' && cfg.get ? String(cfg.get(inp) || '')\n",
    "  const preview = (cfg.mode === 'one-line' && cfg.get ? label\n");
  assert.deepEqual([bad.actOf(call('Bash', { command: 'npm test' }), T0).preview, bad.actOf(call('Read', { file_path: 'a.js' }), T0).preview],
    ['Bash', 'Read'], '变异体：命令与文件路径都记成了工具名');
});

test('最近工具的收尾：出错的记 error，被取消的记 stopped，其余记 completed', async () => {
  const at = (status) => L.actState({ status });
  assert.deepEqual([at('error'), at('cancelled'), at('success'), at(undefined)], ['error', 'stopped', 'completed', 'completed']);
  const bad = await mutant('ledger', "  return st === 'error' ? 'error' : (st === 'cancelled' ? 'stopped' : 'completed');", "  return st === 'error' ? 'error' : 'completed';");
  assert.equal(bad.actState({ status: 'cancelled' }), 'completed', '变异体：被取消的记成了做完');
});

// ---- 子智能体目录的回放档 ----

const task = (over) => Object.assign({ rowId: 1, kind: 'tool_call', tool: 'Task', status: 'success', at: T0,
  input: { description: '看看 a.py', subagent_type: 'Explore', prompt: '去' }, output: "已派出\nagentId: agentaaaa1111" }, over);
const send = (over) => Object.assign({ rowId: 2, kind: 'tool_call', tool: 'SendMessage', status: 'success', at: T0 + 1000,
  input: { to: 'agentaaaa1111', message: '  再看一眼\n第二行  ' }, output: 'resumedAgentId: agentaaaa1111' }, over);
const BASE = { t0: 0, done: true, replay: true };
const names = [];

test('回放档：派出子代理的行与续派的行进档，代理号从输出里取；同类型同描述的只留最新的一条，续派的按代理号只收一次', async () => {
  const list = [];
  const peer = (to, msg) => { names.push([to, msg]); return '续派 · ' + msg; };
  assert.equal(L.addReplay(list, task(), peer), true);
  assert.deepEqual(list, [Object.assign({}, BASE, { doneAt: T0, type: 'Explore', desc: '看看 a.py', agentId: 'agentaaaa1111' })]);
  assert.deepEqual(names, [], '派出子代理的条目不用另起名字');
  // 同一条路又派了一回（新的代理号）：旧的出去，新的进来，排在最后
  const again = task({ rowId: 3, at: T0 + 5000, output: 'agentId: agentcccc3333' });
  assert.equal(L.addReplay(list, again, peer), true);
  assert.deepEqual([list.length, list[0].agentId, list[0].doneAt], [1, 'agentcccc3333', T0 + 5000]);
  // 描述同、类型不同：是两条
  L.addReplay(list, task({ rowId: 4, at: T0 + 6000, input: { description: '看看 a.py', subagent_type: 'general-purpose' }, output: '' }), peer);
  assert.deepEqual(list.map((x) => [x.type, x.agentId]), [['Explore', 'agentcccc3333'], ['general-purpose', '']], '输出里没有代理号的也进，只是点不开');
  // 续派：按代理号只收一次，名字由会话页按收件方与消息的首 40 字起
  assert.equal(L.addReplay(list, send(), peer), true);
  assert.deepEqual([list[2], names], [Object.assign({}, BASE, { doneAt: T0 + 1000, type: 'SendMessage', agentId: 'agentaaaa1111', desc: '续派 · 再看一眼\n第二行' }),
    [['agentaaaa1111', '再看一眼\n第二行']]]);
  assert.equal(L.addReplay(list, send({ rowId: 9, at: T0 + 9000 }), peer), false, '同一个代理号又续派：不重复收');
  assert.equal(list.length, 3);
  assert.equal(L.addReplay(list, send({ output: '已送达' }), peer), false, '输出里认不出续派给谁的：不进');
  // 别的工具不进
  for (const r of [task({ tool: 'Read', input: { file_path: 'a' } }), task({ kind: 'subagent' }), task({ input: { prompt: '去' } }), null]) {
    assert.equal(L.addReplay(list, r, peer), false);
  }
  assert.equal(list.length, 3);
  // 留最近 50 条
  const many = [];
  for (let i = 0; i < 51; i++) L.addReplay(many, task({ rowId: 100 + i, input: { description: '任务 ' + i } }), peer);
  assert.deepEqual([many.length, many[0].desc, many[49].desc], [50, '任务 1', '任务 50'], '最早的那条出去');
  // 对照：同类型同描述的不去重
  const bad = await mutant('ledger', "      if (list[i].type === item.type && list[i].desc === item.desc) list.splice(i, 1);\n", '');
  const two = [];
  bad.addReplay(two, task(), peer);
  bad.addReplay(two, again, peer);
  assert.deepEqual(two.map((x) => x.agentId), ['agentaaaa1111', 'agentcccc3333'], '变异体：同一条路堆了两条');
  const bad2 = await mutant('ledger', "    if (list.some((x) => x.agentId === item.agentId)) return false;\n", '');
  const dup = [];
  bad2.addReplay(dup, send(), peer);
  bad2.addReplay(dup, send({ rowId: 9 }), peer);
  assert.equal(dup.length, 2, '变异体：同一次续派收了两条');
});

// ---- 待办清单 ----

const todo = (todos, over) => Object.assign({ kind: 'tool_call', tool: 'TodoWrite', input: { todos } }, over);

test('待办区读的是最后一次任务清单：最后一条 TodoWrite 带的那一份；一条都没有就是没有', async () => {
  const a = [{ content: '甲', status: 'completed' }, { content: '乙', status: 'in_progress' }];
  const b = [{ content: '甲', status: 'completed' }, { content: '乙', status: 'completed' }];
  assert.equal(L.todosOf([todo(a), todo(b)]), b, '最后一条的那一份，行上的数组原样给它');
  assert.deepEqual([L.todosOf([todo(a, { tool: 'TodoRead' })]), L.todosOf([]), L.todosOf(null), L.todosOf([todo(undefined)])],
    [null, null, null, null]);
  const bad = await mutant('ledger',
    "    if (r && r.kind === 'tool_call' && r.tool === 'TodoWrite' && r.input && Array.isArray(r.input.todos)) {\n      out = r.input.todos;",
    "    if (r && r.kind === 'tool_call' && r.tool === 'TodoRead' && r.input && Array.isArray(r.input.todos)) {\n      out = r.input.todos;");
  assert.equal(bad.todosOf([todo(a)]), null, '变异体：清单没记上');
});

test('待办行号：最后一条带清单的 TodoWrite 行的 rowId；一条都没有就是 null', async () => {
  assert.equal(L.todoRowAt([todo([{ content: 'a' }], { rowId: 3 }), todo([{ content: 'b' }], { rowId: 8 })]), 8, '最后一次的那一行');
  assert.deepEqual([L.todoRowAt([todo([{ content: 'a' }], { tool: 'TodoRead', rowId: 3 })]), L.todoRowAt([]),
    L.todoRowAt(null), L.todoRowAt([todo(undefined, { rowId: 5 })])], [null, null, null, null]);
  // 对照：行号没取出来——点了待办永远跳不回那一行
  const bad = await mutant('ledger', "      out = r.rowId;\n", '');
  assert.equal(bad.todoRowAt([todo([{ content: 'a' }], { rowId: 3 })]), null, '变异体：行号恒空');
});

// ---- 回合历史 ----

let rid = 0;
const R = (turnId, kind, at, f) => Object.assign({ rowId: ++rid, turnId, kind, at, atSeq: rid }, f);
const head = (turnId, state, at, f) => R(turnId, 'turn_header', at, Object.assign({ state, startedAt: at, endedAt: at + 4000, activeMs: 4000 }, f));
const user = (turnId, at, t) => R(turnId, 'user_input', at, { text: t, files: [], images: 0 });
const say = (turnId, at, t) => R(turnId, 'assistant_text', at, { text: t, model: 'm' });
const mark = (mkind, at, t) => R('', 'marker', at, { mkind, text: t });
const brief = (r) => [r.st, r.stopped, r.durMs, r.empty, r.skip];

test('回合收尾记成哪一种：正常的 ok、出错的 error；被停的 interrupt——头自己就是「被取消」，或者头已经报了成功、后面才跟来中断的痕迹', async () => {
  const ok = head('t1', 'success', T0), u1 = user('t1', T0, '问'), s1 = say('t1', T0 + 1000, '答');
  assert.deepEqual(brief(L.turnResult(ok, [ok, u1, s1])), ['ok', false, 4000, false, false]);
  const err = head('t2', 'error', T0 + 9000, { activeMs: undefined });
  assert.deepEqual(brief(L.turnResult(err, [ok, u1, s1, err])), ['error', false, 0, true, false], '出错、没有时长；一行工作都没有的空回合');
  const cancelled = head('t3', 'cancelled', T0 + 20000);
  assert.deepEqual(brief(L.turnResult(cancelled, [ok, u1, s1, cancelled, user('t3', T0 + 20000, '再问')])),
    ['interrupt', true, 4000, true, false], '被取消的空回合也是「被停的」');
  // 用户点停止：命令行照常报成功，头定成了 success，中断的痕迹（没有回合号）排在它后面
  const stoppedLate = head('t4', 'success', T0 + 30000);
  const trace = mark('interrupted', T0 + 34000, '已中断回复');
  assert.deepEqual(brief(L.turnResult(stoppedLate, [ok, u1, s1, stoppedLate, user('t4', T0 + 30000, '问'), say('t4', T0 + 31000, '答了一半'), trace])),
    ['interrupt', true, 4000, false, false]);
  // 痕迹排在下一个回合头之后：是下一个回合的
  const next = head('t5', 'running', T0 + 40000);
  assert.equal(L.turnResult(stoppedLate, [stoppedLate, user('t4', T0 + 30000, '问'), next, trace]).st, 'ok', '隔了一个回合头就不算它的');
  assert.equal(L.turnResult(stoppedLate, [mark('model_switched', T0 + 30001, 'x'), stoppedLate, say('t4', T0 + 31000, '答'), trace]).st, 'interrupt',
    '别的痕迹行（切模型）不挡：还是它后面那一串里找中断');
  // 头不在手里的（首屏只带尾部一窗、长回合的头在窗外）：只认得出「被取消」这一路，说不准是不是空回合
  assert.deepEqual(brief(L.turnResult(head('t9', 'success', T0), [say('t9', T0 + 1000, '答'), mark('interrupted', T0 + 2000, '')])),
    ['ok', false, 4000, false, false]);
  assert.equal(L.turnResult(head('t9', 'cancelled', T0), []).stopped, true);
  // 对照：不认后面跟来的中断痕迹
  const bad = await mutant('ledger', "  const stopped = row.state === 'cancelled' || marks.hit;\n", "  const stopped = row.state === 'cancelled';\n");
  assert.equal(bad.turnResult(stoppedLate, [stoppedLate, user('t4', T0 + 30000, '问'), trace]).st, 'ok', '变异体：被停的回合记成了正常做完');
  const bad2 = await mutant('ledger', "    empty: work.found && !work.hit,\n", "    empty: false,\n");
  assert.equal(bad2.turnResult(err, [err]).empty, false, '变异体：空回合认不出来了');
});

test('点过「停止」的回合，后端的终态紧跟着到：不再记第二遍（本地收尾那一刻已经记过）；隔得远的、停止之后才开的、不是被停的照记', async () => {
  const t = head('t1', 'cancelled', T0);
  const at = (local, over) => L.turnResult(Object.assign({}, t, over), [t], local).skip;
  assert.equal(at(T0 + 4100), true, '停止的时刻与终态对得上');
  assert.equal(at(T0 - 11001), false, '隔了 15 秒以上：是另一次停止');
  assert.equal(at(0), false, '没点过停止');
  assert.equal(at(T0 + 4100, { endedAt: undefined }), false, '终态没带时刻：说不准，照记');
  assert.equal(L.turnResult(head('t1', 'success', T0), [head('t1', 'success', T0)], T0 + 4100).skip, false, '不是被停的回合');
  // 停止之后立刻续发的下一个回合，在时间窗里收尾：不是那一次停止的重复，照记
  const next = (startedAt) => at(T0 + 4100, { startedAt, endedAt: T0 + 9000 });
  assert.deepEqual([next(T0 + 4100 + 501), next(T0 + 4100 + 500), next(undefined)],
    [false, true, true], '开始得不晚于停止后半秒的才是被停的那一个；头没带开始时刻的只看时间窗');
  // 对照：只看时间窗——停止后立刻续发的那个回合收尾时被当成重复吞掉
  const bad = await mutant('ledger', "      && (!(toMs(row.startedAt) || 0) || toMs(row.startedAt) <= local + STOP_START_MS),\n", "");
  const thin = Object.assign({}, t, { startedAt: T0 + 4100 + 501, endedAt: T0 + 9000 });
  assert.equal(bad.turnResult(thin, [t], T0 + 4100).skip, true, '变异体：下一个回合的中断没进回合历史');
});

// ---- 谁已经结束 ----

test('档案里已经结束的子代理列成一张表：停掉的 stopped、出错的 failed、其余 done；还在跑的不在表里', async () => {
  const files = {
    a: { done: true, err: true, taskId: 'agent0001' },
    b: { done: true, stopped: true, agentId: 'agent0002' },
    c: { done: true, taskId: 'agent0003' },
    d: { done: false, taskId: 'agent0004' },
    e: {},
    'toolu_x': { done: true },                      // 没有代理号的：按调用号
  };
  assert.deepEqual(L.settledOf(files, (a, k) => a.taskId || a.agentId || k),
    { agent0001: 'failed', agent0002: 'stopped', agent0003: 'done', toolu_x: 'done' });
  assert.deepEqual(L.settledOf(null, (a, k) => k), {});
  const bad = await mutant('ledger', "    if (!a || !a.done) continue;\n", "    if (!a) continue;\n");
  assert.equal(bad.settledOf(files, (a, k) => a.taskId || a.agentId || k).agent0004, 'done', '变异体：还在跑的也算结束了');
});

// ---- 续派 ----

/** 自己写的档案入口（真实的那一份在下面另测）。 */
function fakeEnv(over) {
  const files = over && over.files || {};
  const calls = { queue: [], bridge: [] };
  let clock = T0;
  return {
    files, calls, setClock: (t) => { clock = t; },
    env: {
      file: (tid) => files[tid] || (files[tid] = {}),
      resolve: (k) => files[k] || null,
      byAid: (aid) => Object.values(files).find((a) => a.taskId === aid) || null,
      bridge: (tid, aid) => { calls.bridge.push([tid, aid]); },
      open() {}, tabDone() {},
      chain: (aid, tid) => Object.values(files).find((a) => a && (a.taskId === aid || a.agentId === aid || (a.tids || []).indexOf(tid) >= 0)) || null,
      userQueue: (aid, text) => { calls.queue.push([aid, text]); },
      now: () => clock,
    },
  };
}
const msg = (over) => Object.assign({ kind: 'tool_call', tid: 'toolu_9', tool: 'SendMessage', status: 'running',
  input: { to: 'agentabcd1234', message: '  再看一眼\n细节再说  ' } }, over);

test('续派：有原档的复活原档、并入这一轮（一链一档、不改名），没有的建一份协作档；包装的调用号记进键桥，消息进它的窗格', async () => {
  const f = fakeEnv({ files: { toolu_1: { type: 'Explore', desc: '去看看', t0: 1, done: true, doneAt: 5, err: true, interrupted: true, stopped: true, lost: true, taskId: 'agentabcd1234', tids: ['toolu_1'] } } });
  f.setClock(7000);
  assert.equal(resumeAgent(msg(), f.env), true);
  // lost 在前端没有读点（后端投影写的 lost: true 是对外形态）：续派不动它，原样留着
  assert.deepEqual(f.files.toolu_1, { type: 'Explore', desc: '去看看', t0: 1, done: false, doneAt: 0, err: false, interrupted: false,
    stopped: false, lost: true, taskId: 'agentabcd1234', tids: ['toolu_1', 'toolu_9'], rounds: 2, sendAt: 7000 }, '名字还是原来的任务名');
  assert.deepEqual([f.calls.bridge, f.calls.queue], [[['toolu_9', 'agentabcd1234']], [['agentabcd1234', '  再看一眼\n细节再说  ']]]);
  // 再续派一轮：轮次再加一，调用号都记着
  resumeAgent(msg({ tid: 'toolu_10' }), f.env);
  assert.deepEqual([f.files.toolu_1.rounds, f.files.toolu_1.tids], [3, ['toolu_1', 'toolu_9', 'toolu_10']]);
  // 原档只记得调用号清单里的某一个（注册表同步之后键换成了代理号）：按清单认回来
  const g = fakeEnv({ files: { agentabcd1234: { type: 'Explore', desc: '', done: true, taskId: 'agentabcd1234', tids: ['toolu_1'] } } });
  resumeAgent(msg(), g.env);
  assert.deepEqual([Object.keys(g.files), g.files.agentabcd1234.done, g.files.agentabcd1234.desc, g.files.agentabcd1234.rounds],
    [['agentabcd1234'], false, '再看一眼', 2], '原档没有名字的，才拿消息的首行兜底');
  // 没有原档：建一份协作档
  const h = fakeEnv();
  resumeAgent(msg(), h.env);
  assert.deepEqual(h.files.toolu_9, { type: 'SendMessage', desc: '再看一眼', t0: T0, done: false, doneAt: 0, collab: true, bg: true, taskId: 'agentabcd1234' });
  // 收件方不是代理号的：不算续派
  const none = fakeEnv();
  assert.deepEqual([resumeAgent(msg({ input: { to: 'ab', message: 'x' } }), none.env), resumeAgent(msg({ tid: '' }), none.env),
    resumeAgent(msg({ input: { message: 'x' } }), none.env), Object.keys(none.files).length, none.calls.queue.length],
    [false, false, false, 0, 0]);
  // 对照：不复活原档
  const bad = await mutant('agentfile', "    a.done = false; a.doneAt = 0; a.err = false;\n", '');
  const b = fakeEnv({ files: { toolu_1: { type: 'Explore', desc: '去看看', done: true, doneAt: 5, err: true, taskId: 'agentabcd1234', tids: ['toolu_1'] } } });
  bad.resumeAgent(msg(), b.env);
  assert.deepEqual([b.files.toolu_1.done, b.files.toolu_1.sendAt], [true, T0], '变异体：续派之后原档还是「已结束」，随后的注册表同步会把它当上一轮的残留');
  const bad2 = await mutant('agentfile', "  env.userQueue(to, message);\n", '');
  const c = fakeEnv();
  bad2.resumeAgent(msg(), c.env);
  assert.deepEqual(c.calls.queue, [], '变异体：消息没进窗格');
  const bad3 = await mutant('agentfile', "    a.stopped = false;\n", '');
  const d = fakeEnv({ files: { toolu_1: { type: 'Explore', done: true, stopped: true, taskId: 'agentabcd1234', tids: ['toolu_1'] } } });
  bad3.resumeAgent(msg(), d.env);
  assert.equal(d.files.toolu_1.stopped, true, '变异体：上一轮的「已停止」带进了新一轮');
});

// ---- 接线：会话页交出来的档案入口是齐的 ----

/** 真实的那一份：从 panel.js 切出 agentHost、从 registry.js 切出它用的解析函数，配上会话页的几个入口（只记调用）。 */
function realHost(deps, panelSrc) {
  const src = cut(panelSrc || readWeb('harness/panel.js'), '  function agentHost() {', '\n  }\n') + '\n'
    + cut(readWeb('harness/registry.js'), '  function _hgAg(key) {', '\n  }\n');
  const HG = { agents: {}, tidMap: {}, aidKey: {} };
  const calls = { ensure: [], note: [], status: 0, capsule: 0 };
  const host = run(src, Object.assign({
    _HG: HG, _sub: { tabs: {} },
    _hgAgentRowBindAid() {}, renderSideStatus() { calls.status++; }, capsuleDirty() { calls.capsule++; }, _subTabsPaint() {},
    _subEnsure(tid) { calls.ensure.push(tid); },
    // 会话页收下主代理发给子代理的消息（记帐、开着就交给窗格）
    V4Main: { subNote(aid, text) { calls.note.push([aid, text]); } },
    _AGENT_LABEL: { Explore: '探查' },
  }, deps || {}), 'return agentHost();');
  return { host, HG, calls };
}
const cutOut = (from, keep) => {
  const good = readWeb('harness/panel.js');
  const bad = good.replace(from, keep);
  assert.notEqual(bad, good, '变异没有命中');
  return bad;
};

test('会话页交出来的档案入口是齐的：panel.js 的 agentHost 逐个键对得上档案层要的', () => {
  const { host, calls } = realHost();
  assert.deepEqual(AGENT_ENV.slice().sort(),
    ['bridge', 'byAid', 'chain', 'file', 'now', 'open', 'resolve', 'tabDone', 'userQueue'], '清单本身变了要有意识地改这里');
  for (const k of AGENT_ENV) assert.equal(typeof host[k], 'function', '缺入口：' + k + '——真实页面一帧就抛');
  assert.equal(host.label('Explore'), '探查');
  // 档案变了之后会话页跟着刷一遍：经 renderSideStatus 记一拍（它里面调 capsuleDirty；替身里这两个是分开记的）
  host.paint();
  assert.deepEqual([calls.capsule, calls.status], [0, 1], 'paint：调 renderSideStatus 记一拍');
  // 对照：paint 里连 renderSideStatus 都不调——子代理起跑、续派、收尾之后什么都不会刷
  const mute = realHost(null, cutOut('      paint() { try { renderSideStatus(); } catch (e) {} },', '      paint() {},'));
  mute.host.paint();
  assert.deepEqual([mute.calls.capsule, mute.calls.status], [0, 0], '变异体：一拍没记');
  // 对照：少了「此刻」的入口
  const src = cutOut("      now() { return Date.now(); },\n", '');
  const noNow = run(cut(src, '  function agentHost() {', '\n  }\n') + '\n' + cut(readWeb('harness/registry.js'), '  function _hgAg(key) {', '\n  }\n'), { _HG: { agents: {} }, _sub: {} }, 'return agentHost();');
  assert.equal(typeof noNow.now, 'undefined', '变异体：没有「此刻」');
  assert.throws(() => closeAgent({ tid: 'c1', aid: 'agent00000001', summary: '' }, noNow), TypeError, '变异体：子代理一到终态就抛——档案停在「已结束」却没有出错与否、没有结论');
});

test('主代理发给子代理的消息只有一个去处：原样交给会话页（V4Main.subNote），由它记上账、窗格开着就立刻显示；会话页出了事不拖垮档案', () => {
  const { host, calls } = realHost();
  assert.equal(resumeAgent(msg(), host), true);
  assert.deepEqual(calls.note, [['agentabcd1234', '  再看一眼\n细节再说  ']], '原样交给会话页（首尾的空白、长短由它处理）');
  // 会话页抛了：这一条丢了就是丢了，档案照落
  const boom = realHost({ V4Main: { subNote() { throw new Error('窗格出了事'); } } });
  assert.equal(resumeAgent(msg({ tid: 'toolu_10' }), boom.host), true);
  assert.deepEqual([boom.HG.agents.toolu_10.collab, boom.HG.agents.toolu_10.taskId], [true, 'agentabcd1234'], '协作档照建');
  // 对照一：不交给会话页——消息哪儿都没去
  const lost = [];
  const mute = run(cut(cutOut("userQueue(aid, text) { try { V4Main.subNote(aid, text); } catch (e) {} },", "userQueue(aid, text) {},"),
    '  function agentHost() {', '\n  }\n') + '\n' + cut(readWeb('harness/registry.js'), '  function _hgAg(key) {', '\n  }\n'),
  { _HG: { agents: {} }, _sub: {}, V4Main: { subNote(aid, text) { lost.push([aid, text]); } } }, 'return agentHost();');
  resumeAgent(msg(), mute);
  assert.deepEqual(lost, [], '对照自己失效了：还是交给了会话页');
  // 对照二：会话页抛了不接——续派这一步整个失败
  const bare = run(cut(cutOut("userQueue(aid, text) { try { V4Main.subNote(aid, text); } catch (e) {} },",
    "userQueue(aid, text) { V4Main.subNote(aid, text); },"), '  function agentHost() {', '\n  }\n') + '\n'
    + cut(readWeb('harness/registry.js'), '  function _hgAg(key) {', '\n  }\n'),
  { _HG: { agents: {} }, _sub: {}, V4Main: { subNote() { throw new TypeError('窗格出了事'); } } }, 'return agentHost();');
  assert.throws(() => resumeAgent(msg(), bare), TypeError, '变异体：会话页的错冒上来');
});

test('拿真实的那一份跑完起跑、续派、终态：档案落得全，窗格该开的开了，消息进了窗格，tab 停转', () => {
  const { host, HG, calls } = realHost();
  const before = Date.now();
  assert.equal(fileRunning({ kind: 'subagent', tid: 'toolu_01', childTopic: 'sub:agentabcd1234', agentType: 'Explore', summary: '去看看', status: 'running' }, host), true);
  assert.deepEqual([HG.agents.toolu_01.taskId, HG.agents.toolu_01.type, HG.agents.toolu_01.desc, HG.tidMap.toolu_01, HG.aidKey.agentabcd1234, calls.ensure],
    ['agentabcd1234', 'Explore', '去看看', 'agentabcd1234', 'toolu_01', ['toolu_01']]);
  // 行上没带时刻的：起跑时刻只能是此刻
  fileRunning({ kind: 'subagent', tid: 'toolu_02', childTopic: 'sub:agentbbbb5678', status: 'running' }, host);
  assert.ok(HG.agents.toolu_02.t0 >= before && HG.agents.toolu_02.t0 <= Date.now());
  // 续派给刚才那个：原档经键桥认回来
  assert.equal(resumeAgent(msg(), host), true);
  assert.deepEqual([HG.agents.toolu_01.rounds, HG.agents.toolu_01.done, HG.agents.toolu_01.desc, HG.agents.toolu_01.tids, HG.tidMap.toolu_9, HG.aidKey.agentabcd1234, calls.note],
    [2, false, '去看看', ['toolu_9'], 'agentabcd1234', 'toolu_01', [['agentabcd1234', '  再看一眼\n细节再说  ']]]);
  // 终态：出错的落成「出错」，结论留着，tab 不再是运行中
  const tab = { run: true };
  let painted = 0;
  const h2 = realHost({ _sub: { tabs: { toolu_9: tab } }, _subTabsPaint() { painted++; } });
  h2.HG.agents.toolu_9 = { type: 'SendMessage', desc: '再看一眼', done: false, taskId: 'agentabcd1234' };
  assert.equal(closeAgent({ tid: 'toolu_9', aid: 'agentabcd1234', err: true, stopped: false, summary: ' 炸了 ' }, h2.host), true);
  assert.deepEqual([h2.HG.agents.toolu_9.done, h2.HG.agents.toolu_9.err, h2.HG.agents.toolu_9.stopped, h2.HG.agents.toolu_9.result, painted, tab],
    [true, true, false, '炸了', 1, { run: false, err: true }]);
});
