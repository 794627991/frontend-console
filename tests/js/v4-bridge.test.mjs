// 会话投影落到界面的两个交接点（web/js/harness/v4bridge.js）。
//
// 做法同 subagent-panel.test.mjs：从真实源码里切出那段代码放进 vm 上下文真的执行，每条带
// 变异对照（把源码改成有问题的写法，断言必须红）。只依赖 Node 内置模块，不写盘。
//
// ① 子代理终态帧的就地建档：完成太快、中间帧没来得及建档的子代理，终态帧到了要补一份
//   档案。补的时候多半已经知道真身（childTopic）——这种档案点开直接回放；只有真身确实
//   拿不到的才标 unresolved，点开走解析漏斗。标错的后果是能直接打开的子代理变成先删档案
//   再联网解析，解析不到就打不开。
// ② 回合 hold 旗：后台子代理在飞时输入框显示「大回合执行中」。旗随增量帧和快照两条路
//   恢复——后者管的是 hold 期间刷新页面、切走再切回。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const VB = read('web/js/harness/v4bridge.js');
const SUB = read('web/js/harness/subpane.js');

function between(src, head, tail) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const b = src.indexOf(tail, a);
  assert.ok(b > a, head + ' 之后找不到 ' + tail);
  return src.slice(a, b);
}
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}

// ---- ① 终态帧就地建档 ----------------------------------------------------

// 锚点带换行：别处的同行写法（缩进更深、后面还跟着别的语句）含同样的子串
const FINAL = between(VB, "\n    if (row.kind === 'subagent') {", "\n    if (row.kind === 'vision') {");
const CLICK = cutFn(SUB, 'function _subDirRowClick(tid, isRpl) {');
const AID = 'agent_ab12cd';

function loadFinal(src, deps) {
  const ctx = Object.assign({}, deps);
  vm.runInNewContext('this.f = function (row) {\n' + src + '\n};', ctx);
  // 分支体读 this.opt.sub：主窗投影才收口档案，子窗格的不管
  return (row, sub) => ctx.f.call({ opt: sub ? { sub } : {} }, row);
}
function loadClick(_HG, open) {
  const ctx = {
    _HG,
    _subResolveOpen: () => open.push('resolve'),
    _subReopen: () => open.push('reopen'),
    _subReplay: (tid, type, desc, aid) => open.push('replay:' + aid),
  };
  vm.runInNewContext('this.f = ' + CLICK, ctx);
  return ctx.f;
}
function world() {
  const calls = [];
  const _HG = { agents: {}, tidMap: {}, aidKey: {}, rowById: {} };
  const rec = (name) => () => { calls.push(name); };
  const deps = {
    _HG,
    _hgAg: (k) => (_HG.agents || {})[k] || null,
    _hgAgentRowBindAid: rec('bindAid'),
    V4Main: null,
    _sub: { tabs: {} },
    _subTabsPaint: rec('tabsPaint'),
    _hgAgentRowState: rec('rowState'),
    renderSideStatus: rec('sideStatus'),
    _hgDynCapsulePaint: rec('capsule'),
  };
  return { calls, _HG, deps };
}
const finalRow = (over) => Object.assign({ kind: 'subagent', status: 'success', tid: 'call_1',
  childTopic: 'sub:' + AID, summary: '做完了' }, over);

test('就地建档：终态帧带着真身——档案记下真身、不标幻影，点开直接回放', () => {
  const w = world();
  loadFinal(FINAL, w.deps)(finalRow());
  const a = w._HG.agents.call_1;
  assert.equal(a.done, true);
  assert.equal(a.taskId, AID);
  assert.notEqual(a.unresolved, true, '有真身的档案不是幻影');
  assert.equal(w._HG.tidMap.call_1, AID);
  const open = [];
  loadClick(w._HG, open)('call_1');
  assert.deepEqual(open, ['replay:' + AID], '点开直接回放，不绕解析');
  assert.ok(w._HG.agents.call_1, '档案还在');
});

test('就地建档：拿不到真身——标幻影，点开走解析漏斗而不拿空编号硬开回放', () => {
  const w = world();
  loadFinal(FINAL, w.deps)(finalRow({ childTopic: 'sub:x' }));
  const a = w._HG.agents.call_1;
  assert.equal(a.done, true);
  assert.equal(a.unresolved, true);
  assert.ok(!a.taskId, '没有真身就没有可回放的编号');
  const open = [];
  loadClick(w._HG, open)('call_1');
  assert.deepEqual(open, ['resolve']);
});

test('就地建档：终态帧没有 childTopic 就不建档案', () => {
  const w = world();
  loadFinal(FINAL, w.deps)(finalRow({ childTopic: undefined }));
  assert.equal(w._HG.agents.call_1, undefined);
});

test('既有档案：终态帧拿不到真身也不把它标成幻影', () => {
  const w = world();
  w._HG.agents.call_1 = { done: false, type: 'Task', desc: '看一眼' };
  loadFinal(FINAL, w.deps)(finalRow({ childTopic: 'sub:x' }));
  assert.equal(w._HG.agents.call_1.done, true);
  assert.notEqual(w._HG.agents.call_1.unresolved, true);
});

test('运行中的镜像帧不动档案', () => {
  const w = world();
  loadFinal(FINAL, w.deps)(finalRow({ status: 'running' }));
  assert.equal(w._HG.agents.call_1, undefined);
  assert.deepEqual(w.calls, []);
});

test('子窗格的投影收到同一个终态帧：不碰主窗的档案', () => {
  const w = world();
  loadFinal(FINAL, w.deps)(finalRow(), {});
  assert.equal(w._HG.agents.call_1, undefined);
  assert.ok(!w.calls.includes('bindAid'), '没有建档就没有真身回绑');
});

test('对照（变异）：就地建档改回「一律标幻影」——有真身的那条变成先解析再回放', () => {
  const bad = FINAL.replace('a = _HG.agents[row.tid] = {};',
    'a = _HG.agents[row.tid] = { unresolved: true };');
  assert.notEqual(bad, FINAL, '变异没有命中');
  const w = world();
  loadFinal(bad, w.deps)(finalRow());
  assert.equal(w._HG.agents.call_1.unresolved, true, '变异体把有真身的也标成了幻影');
  const open = [];
  loadClick(w._HG, open)('call_1');
  assert.deepEqual(open, ['resolve'], '变异体点开走了解析，不是直接回放');
});

test('对照（变异）：拿掉「拿不到真身才标」那一段——拿不到真身的档案不再被标', () => {
  const bad = FINAL.replace(/ \} else if \(_born\) \{[\s\S]*?\n          \}/, ' }');
  assert.notEqual(bad, FINAL, '变异没有命中');
  const w = world();
  loadFinal(bad, w.deps)(finalRow({ childTopic: 'sub:x' }));
  assert.notEqual(w._HG.agents.call_1.unresolved, true, '变异体漏标了');
});

// ---- ② 回合 hold 旗 -------------------------------------------------------

const PAINT = between(VB, '  V4Bridge.prototype._paintState = function (patch, isSnapshot) {',
  '\n  V4Bridge.prototype._subTab = function () {');

function bridge(extra) {
  const x = extra || {};
  const calls = [];
  const _HG = Object.assign({ hold: false }, x._HG);
  const ctx = {
    _HG,
    setBusy: (b) => { calls.push('busy:' + b); },
    _hgInputState: () => { calls.push('input'); },
  };
  vm.runInNewContext('function V4Bridge() {}\n' + (x.src || PAINT) + '\nthis.V4Bridge = V4Bridge;', ctx);
  const b = new ctx.V4Bridge();
  b.opt = x.opt || {};
  b.store = { snap: { state: {} } };
  b._conclNode = () => null;
  return { b, calls, _HG };
}

test('hold 旗：增量帧置位——占位文案重算一次，同值重发不重复算', () => {
  const { b, calls, _HG } = bridge();
  b._paintState({ held: true }, false);
  assert.equal(_HG.hold, true);
  b._paintState({ held: true }, false);
  assert.deepEqual(calls, ['input']);
});

test('hold 旗：收尾帧里运行态与 hold 同帧到达——运行态先落地，再摘旗', () => {
  const { b, calls, _HG } = bridge({ _HG: { hold: true } });
  b._lastBusy = true;
  b._paintState({ busy: false, held: false }, false);
  assert.equal(_HG.hold, false);
  assert.deepEqual(calls, ['busy:false', 'input']);
});

test('hold 旗：快照——hold 期间刷新或切回，旗跟着回来（快照帧带的是整份状态）；没有这个键就当没有', () => {
  const a = bridge();
  a.b.store.snap.state = { busy: true, held: true };
  a.b._paintState(a.b.store.snap.state, true);
  assert.equal(a._HG.hold, true, '快照里是 hold，旗要立起来');
  const c = bridge({ _HG: { hold: true } });
  c.b.store.snap.state = { busy: false };
  c.b._paintState(c.b.store.snap.state, true);
  assert.equal(c._HG.hold, false, '快照里没有 hold：摘掉上一条连接留下的旗');
});

test('hold 旗：不带这个键的增量帧不动旗；子窗格的投影不碰主窗的旗', () => {
  const a = bridge({ _HG: { hold: true } });
  a.b._paintState({}, false);
  assert.equal(a._HG.hold, true);
  assert.deepEqual(a.calls, []);
  const s = bridge({ opt: { sub: {} } });
  s.b._paintState({ held: true }, false);
  assert.equal(s._HG.hold, false);
});

test('对照（变异）：整段不落旗——增量帧来了旗也立不起来', () => {
  const bad = PAINT.replace('if (_HG.hold !== _held) {', 'if (false) {');
  assert.notEqual(bad, PAINT, '变异没有命中');
  const a = bridge({ src: bad });
  a.b._paintState({ held: true }, false);
  assert.equal(a._HG.hold, false, '变异体不立旗');
});

test('对照（变异）：去掉「快照是全量真相」那半个条件——快照里没有 hold 时旧旗摘不掉', () => {
  const bad = PAINT.replace("if (typeof patch.held === 'boolean' || isSnapshot) {",
    "if (typeof patch.held === 'boolean') {");
  assert.notEqual(bad, PAINT, '变异没有命中');
  const c = bridge({ src: bad, _HG: { hold: true } });
  c.b.store.snap.state = { busy: false };
  c.b._paintState(c.b.store.snap.state, true);
  assert.equal(c._HG.hold, true, '变异体留着上一条连接的旧旗');
});
