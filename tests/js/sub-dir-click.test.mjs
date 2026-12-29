// 任务管理面板「子智能体」分栏里点一行（web/js/harness/subpane.js 的 _subAgentOpen，面板经 taskpanel.js 的入口表交上来）。
// 做法同 side-memo.test.mjs：从真实源码里切出这个函数放进 vm 上下文真的执行，它要开的窗格（回放、重开、解析）换成
// 记录调用的假实现；每条带变异对照。
//
// 为什么要钉（用户硬性要求「无条件能点开任意子代理」）：档案有真身的点开直接回放，不绕解析——绕了的后果是能直接
// 打开的子代理变成先删档案再联网解析，解析不到就打不开；只有包装号、没有真身转写的幻影档案才走解析漏斗，拿包装号
// 硬开回放会落进「未找到」。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SUB = fs.readFileSync(path.join(ROOT, 'web/js/harness/subpane.js'), 'utf8').replace(/\r\n/g, '\n');

/** subpane.js 的函数体整体缩进两格：从函数头到第一个「换行 + 两格右花括号」。 */
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, 'subpane.js 里找不到 ' + head);
  const b = src.indexOf('\n  }\n', a);
  assert.ok(b > a, 'subpane.js 里 ' + head + ' 的结尾找不到');
  return src.slice(a, b + '\n  }\n'.length);
}
const CLICK = cutFn(SUB, 'function _subAgentOpen(tid, isRpl) {');
const AID = 'agent_ab12cd';

/** 一个现场：档案在 agents（按调用号或代理号）、回放档在 rpl；点开走的路记在 opened 里。src 给了就是变异体。 */
function world(agents, rpl, src) {
  const opened = [];
  const ctx = {
    _HG: { agents: agents || {}, dyn: { agentsRpl: rpl || [] } },
    _subResolveOpen: (tid) => { opened.push(['resolve', tid]); },
    _subReopen: (tid) => { opened.push(['reopen', tid]); },
    _subReplay: (tid, type, desc, aid, force) => { opened.push(['replay', tid, aid, force]); },
  };
  vm.runInNewContext('this.f = ' + (src || CLICK), ctx);
  return { opened, click: ctx.f };
}
/** 做完的一份档案：有真身。 */
const FILE = (over) => Object.assign({ type: 'Task', desc: '看一眼', done: true, taskId: AID }, over);
/** 改坏一处再跑一遍；没命中就说明对照自己失效了。 */
function mutant(from, to, agents, rpl, tid, isRpl) {
  const bad = CLICK.replace(from, to);
  assert.notEqual(bad, CLICK, '变异没有命中：' + String(from).slice(0, 60));
  const w = world(agents, rpl, bad);
  w.click(tid, isRpl);
  return w.opened;
}

test('档案有真身的点开直接回放（带真身编号、强制重拉），不绕解析', () => {
  const w = world({ call_1: FILE() });
  w.click('call_1');
  assert.deepEqual(w.opened, [['replay', 'call_1', AID, true]]);
  // 档案键已经是代理号、编号记在 agentId 上（注册表同步之后）的照旧直接回放
  const keyed = world({ [AID]: FILE({ taskId: undefined, agentId: AID }) });
  keyed.click(AID);
  assert.deepEqual(keyed.opened, [['replay', AID, AID, true]]);
  // 对照一：不管有没有真身、一律走解析——能直接打开的变成先解析
  assert.deepEqual(mutant("    if (a.unresolved && !a.agentId) { _subResolveOpen(tid, a.type, a.desc); return; }",
    "    if (a) { _subResolveOpen(tid, a.type, a.desc); return; }", { call_1: FILE() }, null, 'call_1'),
  [['resolve', 'call_1']], '对照自己失效了：还是直接回放');
  // 对照二：回放不带强制——窗格已经在时只切换不重拉，乱序残留的内容继续可见
  assert.deepEqual(mutant("_subReplay(tid, a.type, a.desc, a.taskId || a.agentId || '', true);",
    "_subReplay(tid, a.type, a.desc, a.taskId || a.agentId || '', false);", { call_1: FILE() }, null, 'call_1'),
  [['replay', 'call_1', AID, false]], '对照自己失效了：还是强制重拉');
});

test('幻影档案（只有包装号、没有真身转写）走解析漏斗，不拿包装号硬开回放；档案上其实有真身编号的照旧直接回放', () => {
  const ghost = FILE({ taskId: undefined, unresolved: true });
  const w = world({ call_1: ghost });
  w.click('call_1');
  assert.deepEqual(w.opened, [['resolve', 'call_1']]);
  const real = world({ call_2: FILE({ unresolved: true, agentId: AID }) });
  real.click('call_2');
  assert.deepEqual(real.opened, [['replay', 'call_2', AID, true]], '标了幻影但档案上有真身编号：以编号为准');
  // 对照一：拿掉幻影那一支——落进已结束的分支，拿空编号硬开回放
  assert.deepEqual(mutant("    if (a.unresolved && !a.agentId) { _subResolveOpen(tid, a.type, a.desc); return; }\n", '',
    { call_1: ghost }, null, 'call_1'), [['replay', 'call_1', '', true]], '对照自己失效了：还是走解析');
  // 对照二：只看幻影标记、不看档案上有没有编号——有编号的也被送去解析
  assert.deepEqual(mutant('    if (a.unresolved && !a.agentId) {', '    if (a.unresolved) {',
    { call_2: FILE({ unresolved: true, agentId: AID }) }, null, 'call_2'), [['resolve', 'call_2']], '对照自己失效了：还是直接回放');
});

test('档案缺了的交给重开那一条（它自带解析漏斗）——行上有调用号就一定试着打开，不静默返回', () => {
  const w = world({});
  w.click('call_x');
  assert.deepEqual(w.opened, [['reopen', 'call_x']]);
  // 对照：静默返回（点了毫无反应）
  assert.deepEqual(mutant('    if (!a) { _subReopen(tid); return; }', '    if (!a) return;', {}, null, 'call_x'), [],
    '对照自己失效了：还是去重开了');
});

test('还在跑的：协作代理有真身编号的开回放并续流，没有的走解析；其余在跑的一律走重开（全量铺底、续流）', () => {
  const w = world({ c_coll: FILE({ done: false, collab: true, taskId: 'agent_coll01' }),
    c_bare: FILE({ done: false, collab: true, taskId: undefined }), c_run: FILE({ done: false }) });
  w.click('c_coll');
  w.click('c_bare');
  w.click('c_run');
  assert.deepEqual(w.opened, [['replay', 'c_coll', 'agent_coll01', true], ['resolve', 'c_bare'], ['reopen', 'c_run']]);
  // 对照一：在跑的一律走重开——协作代理也被送去重开，它自己的回放与续流开不出来
  assert.deepEqual(mutant("        if (aid) { _subReplay(tid, a.type, a.desc, aid, true); return; }\n", '',
    { c_coll: FILE({ done: false, collab: true, taskId: 'agent_coll01' }) }, null, 'c_coll'), [['resolve', 'c_coll']],
    '对照自己失效了：还是开了回放');
  // 对照二：其余在跑的只走解析——切会话再切回来的那一段过程补不齐
  assert.deepEqual(mutant('      _subReopen(tid);\n      return;\n    }\n', '      _subResolveOpen(tid, a.type, a.desc);\n      return;\n    }\n',
    { c_run: FILE({ done: false }) }, null, 'c_run'), [['resolve', 'c_run']], '对照自己失效了：还是去重开了');
});

test('回放档的条目（历史里派生出来的）：按档上记的真身开；没记真身的走解析漏斗；档里没有这一条就什么都不做', () => {
  const w = world({}, [{ rid: 'rpl_7', agentId: AID, type: 'Explore', desc: '去看看' }, { rid: 'rpl_8', type: 'Explore', desc: '再看看' }]);
  w.click('rpl_7', true);
  w.click('rpl_8', true);
  w.click('rpl_9', true);
  assert.deepEqual(w.opened, [['replay', 'rpl:rpl_7', AID, true], ['resolve', 'rpl_8']], '回放档的键带上「回放档」的前缀，不与调用号撞');
  // 对照：没记真身的也硬开回放——落进「未找到」
  assert.deepEqual(mutant("      if (!a.agentId) { _subResolveOpen(tid, a.type, a.desc); return; }\n", '',
    {}, [{ rid: 'rpl_8', type: 'Explore', desc: '再看看' }], 'rpl_8', true), [['replay', 'rpl:rpl_8', undefined, true]],
    '对照自己失效了：还是走解析');
});

test('接线：面板入口表的 agentClick 走主区详情优先（_agentFocusOpen：有代理号的开主区，没号的走 _subAgentOpen 老路）；带不带「回放档」标记原样交过去；入口表交出去的是函数本身、不在模块顶层取用', () => {
  const TP = fs.readFileSync(path.join(ROOT, 'web/js/harness/taskpanel.js'), 'utf8');
  assert.ok(TP.includes("agentClick: (tid, isRpl) => _agentFocusOpen(tid, isRpl),"), '入口表把行点击交给 _agentFocusOpen');
  assert.ok(TP.includes('function _agentFocusOpen(tid, isRpl) {') && TP.includes('focusOpen(aid,'), '有代理号的开主区详情（经 focusbus 的转发入口）');
  assert.ok(TP.includes('_subAgentOpen(tid, isRpl);'), '拿不到真号的仍走 _subAgentOpen（解析漏斗）');
  assert.ok(TP.includes("import { focusOpen } from './focusbus.js';"), '焦点入口经 focusbus 转发（直连 v4main 会进文件级环）');
  // 面板的行把档案键与回放标记交上来（pane.jsx 的 SubRow）
  const PANE = fs.readFileSync(path.join(ROOT, 'web/js/harness/taskpane/pane.jsx'), 'utf8');
  assert.ok(PANE.includes('onClick={() => on.agentClick(r.tid, r.rpl)}'), '行点击：tid 与「是不是回放档」原样交上去');
  // 对照（变异）：行点击丢了回放标记——回放档的条目被当成档案键去找，找不到就静默返回
  const W = world({}, [{ rid: 'rpl_7', agentId: AID, type: 'Explore', desc: '去看看' }]);
  W.click('rpl_7', false);
  assert.deepEqual(W.opened, [['reopen', 'rpl_7']], '对照自己失效了：不带标记时走的是另一条路（重开）');
});
