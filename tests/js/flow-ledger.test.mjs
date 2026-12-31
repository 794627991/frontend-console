// 会话页的派生账（harness/flow/ledger.js）与子代理的续派（harness/flow/agentfile.js 的 resumeAgent）：帧里的行到了，
// 子智能体的回放档要跟着记的那一笔记成什么；哪个子代理算已经结束。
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

test('账本里只剩子智能体回放档的两笔：动态页的「最近工具 / 待办区 / 回合历史」三本账随页面退役，不再有谁去记', () => {
  assert.deepEqual(Object.keys(L).sort(), ['addReplay', 'settledOf'], '导出清单变了要有意识地改这里');
  const SRC = readWeb('harness/flow/ledger.js');
  for (const gone of ['actOf', 'actState', 'todosOf', 'todoRowAt', 'turnResult', 'TodoWrite']) {
    assert.ok(!SRC.includes(gone), '账本里还留着 ' + gone);
  }
  assert.ok(!/from '\.\/ledger\.js'/.test(readWeb('harness/subpane.js')), '分屏的宿主不再从账本取动态页的东西');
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

test('会话页给会话流的两个入口：此刻停得了的子代理按投影里的身份键列出来（代理号加它归链的调用号，清单随注册表同步带来）；停一个子代理交给 sessions.js 的停止入口', () => {
  const hooksSrc = cut(readWeb('harness/v4main.js'), '  var agentHooks = {', '\n  };');
  const stops = [];
  const HG = { sid: 's1', stopHandles: { subagent: ['agent0001'], bash: ['call_b'] }, tidMap: { call_a: 'agent0001', call_z: 'agent0009' } };
  const deps = { _HG: HG, stopWork: (sid, kind, id) => stops.push([sid, kind, id]) };
  const h = run(hooksSrc, deps, 'return agentHooks;');
  assert.deepEqual(h.agentStops(), ['agent0001', 'call_a'], '代理号，加它归链的调用号；别的代理的调用号不算');
  HG.stopHandles = null;
  assert.deepEqual(h.agentStops(), [], '注册表还没同步过：没有停得了的');
  HG.stopHandles = { subagent: 'bad' };
  assert.deepEqual(h.agentStops(), [], '形态不对按空算');
  h.stopAgent('agent0001');
  assert.deepEqual(stops, [['s1', 'subagent', 'agent0001']], '停一个：交给会话页的停止入口（成没成由它说）');
  // 对照：归链的调用号不并进去——投影里按调用号认的行等不到凭据，永远画不出停止键
  HG.stopHandles = { subagent: ['agent0001'] };
  const link = 'if (list.indexOf(tm[t]) >= 0 && out.indexOf(t) < 0) out.push(t);';
  assert.ok(hooksSrc.includes(link), '对照自己有效：这一行在');
  const bad = run(hooksSrc.replace(link, ''), deps, 'return agentHooks;');
  assert.deepEqual(bad.agentStops(), ['agent0001'], '变异体：调用号没并进去');
});
