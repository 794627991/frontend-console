// 会话页的派发管线（web/js/harness/reducer.js + store.js）：事件 → 归约 → 副作用 → 渲染调用。
//
// 这两个模块的依赖闭包在顶层直接碰 document，没法整模块加载：这里把源码里的 import 行去掉、
// 换成假的依赖再加载——归约与派发用真的，渲染函数换成记录器。钉的是现役那条链（消息流里的
// 每一行、识图回传）：每种事件归约出什么、渲染调到了谁、行游标怎么防重；没有登记的事件类型
// 什么都不做。断言只用可观察的行为。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot } from './helpers/load-web.mjs';
import { install } from './helpers/fake-dom.mjs';

const RED = fs.readFileSync(path.join(projectRoot, 'web/js/harness/reducer.js'), 'utf8');
const STORE = fs.readFileSync(path.join(projectRoot, 'web/js/harness/store.js'), 'utf8');
let seq = 0;

/** 把 import 行去掉、换成给定的假依赖，当模块加载；每次拿到的是独立的一份（模块级状态互不串）。 */
async function loadWith(src, deps) {
  const names = Object.keys(deps);
  const key = '__stripped_deps_' + (++seq);
  globalThis[key] = deps;
  const body = src
    .replace(/^import\s*\{[^}]*\}\s*from\s*['"][^'"]+['"];?[ \t]*$/gm, '')   // import { … } from '…';（可以跨行）
    .replace(/^import\s*['"][^'"]+['"];?[ \t]*$/gm, '');                    // 只为副作用的 import
  assert.ok(!/^import\s/m.test(body), '还有没去掉的 import 行');
  const mod = await loadSource('const { ' + names.join(', ') + ' } = globalThis.' + key + ';\n'
                               + body + '\n//' + key);                      // 尾注让每份的地址都不同
  delete globalThis[key];
  return mod;
}

/** 假的渲染函数：记下谁被调、带了什么。 */
function spies(names, calls) {
  return Object.fromEntries(names.map((n) => [n, (...args) => { calls.push([n, ...args]); return n; }]));
}
const RENDERERS = ['addRow', 'grpEnsure', 'grpFinalize', 'phResume', 'renderAsst', 'renderUser', '_hgVisionResult',
                   'renderAudit', 'renderExit', 'renderPeer', 'renderRaw', 'renderRenew',
                   'renderSysNote', 'appendThinking', 'endThinking', 'startThinking', 'setBusy',
                   'renderSideStatus', 'renderTeamDirect', 'renderTeamReply',
                   'renderMd', 'codeBlockEnhance'];   // 回显卡画 Markdown 正文的那两个

/** 一套独立的归约器 + 派发器：返回 { dispatch, resetCursor, calls, HG, proj, w }。 */
async function rig(t, o = {}) {
  const w = install();
  t.after(() => w.restore());
  const calls = [];
  const HG = Object.assign({ sid: 's1', model: 'm0' }, o.HG || {});
  const deps = Object.assign(spies(RENDERERS, calls), {
    esc: (s) => String(s), _hgFlow: o.flow || { querySelectorAll: () => [] },
    _hgScrollBottom() {}, _HG: HG, _hgQueueKey: () => 'k',
  });
  const red = await loadWith(o.red || RED, deps);
  const st = await loadWith(o.store || STORE, Object.assign({}, deps, {
    _hgProjInit: red._hgProjInit, _hgReduce: red._hgReduce,
  }));
  return {
    w, calls, HG, addRow: deps.addRow, md: deps.renderMd, enhance: deps.codeBlockEnhance,
    dispatch: st._hgDispatch,
    resetCursor: st._hgEntryCursorReset,
    proj: () => HG.proj,
  };
}
/** 清掉渲染记录，方便看「这一条事件」调了谁。 */
const took = (r) => { const c = r.calls.slice(); r.calls.length = 0; return c; };
const names = (c) => c.map((x) => x[0]);

// ---- 现役的十二种事件：归约出一条行，渲染调到对应的函数 ----

test('十二种现役事件：各归约出一条行、调到各自的渲染函数；行号顺着排', async (t) => {
  const r = await rig(t);
  const CASES = [
    ['renew', { t: 'renew', text: '已续接' }, () => [['renderRenew', '已续接']]],
    ['audit', { t: 'audit', text: '审计' }, () => [['renderAudit', '审计']]],
    ['raw', { t: 'raw', text: '原文' }, () => [['renderRaw', '原文']]],
    ['turn_exit', { t: 'turn_exit', text: '退出原因', hist: true }, () => [['renderExit', '退出原因']]],
    ['team_direct', { t: 'team_direct', text: '@甲 看一下', to: ['甲'], results: [{ ok: true }], nImages: 2, files: ['a.txt'] },
      (e, r) => [['renderTeamDirect', e, r.addRow]]],
    // 回显卡带着会话流画 Markdown 正文的那两个（正文是成员写的 Markdown）；直达那一行是用户的话，不带
    ['team_reply', { t: 'team_reply', text: '答复', member: '甲', msid: 'ms9' },
      (e, r) => [['renderTeamReply', e, r.addRow, r.md, r.enhance]]],
    ['sysnote', { t: 'sysnote', kind: '', text: '提示' }, () => [['renderSysNote', '', '提示']]],
    ['assistant_text', { t: 'assistant_text', text: '回答', model: 'm1', live: true }, () => [['renderAsst', '回答', 'm1']]],
    ['assistant_text（没带模型）', { t: 'assistant_text', text: '' }, () => [['renderAsst', '', 'm0']]],
    ['user_message', { t: 'user_message', text: '问', images: ['i'], files: ['f'], ts: 1700000000000 },
      () => [['renderUser', '问', ['i'], ['f'], false, 1700000000000]]],
    ['peer_return', { t: 'peer_return', name: '乙', text: '回传', tid: 't1' }, () => [['renderPeer', '乙', '回传']]],
    ['turn_interrupted', { t: 'turn_interrupted', text: '已中断回复', hist: true },
      () => [['renderExit', '已中断回复'], ['grpEnsure', true],
             ['grpFinalize', true, { hist: true, interrupted: true, turnEnd: true }], ['renderSideStatus']]],
  ];
  for (const [label, ev, want] of CASES) {
    took(r);
    r.dispatch(ev);
    const es = r.proj().entries;
    const e = es[es.length - 1];
    assert.equal(e.t, ev.t, label);
    assert.equal(e.i, es.length - 1, label + '：行号');
    assert.deepEqual(r.calls, want(e, r), label);
  }
  assert.equal(r.proj().entries.length, CASES.length);
});

test('assistant_thinking 的两种形态：实时续接（空一行接上去）；回放走懒抽屉并记下待高亮', async (t) => {
  const r = await rig(t, { HG: { think: { seg: { isConnected: true, querySelector: () => ({ textContent: '前文' }) } } } });
  r.dispatch({ t: 'assistant_thinking', text: '续一句', live: true });
  assert.deepEqual(r.calls, [['appendThinking', '\n\n续一句']], '正文里已有字：空一行再接');

  const r2 = await rig(t, { HG: { think: { seg: { isConnected: true, querySelector: () => ({ textContent: '' }) } } } });
  r2.dispatch({ t: 'assistant_thinking', text: '第一句', live: true });
  assert.deepEqual(r2.calls, [['appendThinking', '第一句']], '开头不补空行');

  const seg = { dataset: {} };
  const r3 = await rig(t, { HG: { think: { seg } } });
  r3.dispatch({ t: 'assistant_thinking', text: '回放的思考', hi: 7, ts: 100, prevTs: 60 });
  assert.deepEqual(r3.calls, [['startThinking', true], ['endThinking', true]]);
  assert.deepEqual(seg.dataset, { hi: '7', hgLazy: '1' }, '记下行号，滚到视口才高亮');
  assert.deepEqual(r3.HG.thinkPend, { seg, t0: 60 }, '秒表起点取上一条的时间');

  const r4 = await rig(t, { HG: { think: { seg: { dataset: {} } } } });
  r4.dispatch({ t: 'assistant_thinking', text: '没有行号的回放' });
  assert.deepEqual(r4.calls, [['startThinking', true], ['appendThinking', '没有行号的回放'], ['endThinking', true]],
    '兜底：没有行号就直接写进去');
  assert.equal(r4.HG.thinkPend, undefined, '没有时间就不记秒表');
});

test('用户消息的实时行建立「工作中」的三件套；回放的行不建', async (t) => {
  const r = await rig(t);
  r.dispatch({ t: 'user_message', text: '实时', live: true });
  assert.deepEqual(r.calls, [['renderUser', '实时', [], [], true, 0], ['phResume', true], ['setBusy', true]]);
  took(r);
  r.dispatch({ t: 'user_message', text: '回放' });
  assert.deepEqual(r.calls, [['renderUser', '回放', [], [], false, 0]]);
});

test('识图回传：按编号配对识图卡；没有编号就配最早还没定格的那张；都配不上只定格转交线', async (t) => {
  const card = {};
  const r = await rig(t, { HG: { visionCalls: { t9: card } } });
  r.dispatch({ t: 'peer_return', name: '识图', text: '结论', tid: 't9' });
  assert.deepEqual(r.calls, [['_hgVisionResult', card, '结论', false]]);
  assert.equal(r.HG.visionCalls.t9, undefined, '配上了就销账');

  const open = [{}, {}];
  const r2 = await rig(t, { flow: { querySelectorAll: (sel) => {
    assert.equal(sel, '.h-tool.h-vision:not([data-vres])');
    return open;
  } } });
  r2.dispatch({ t: 'peer_return', name: '识图', text: '结论', tid: '' });
  assert.deepEqual(r2.calls, [['_hgVisionResult', open[0], '结论', false]], '先进先出：最早那张');

  const r3 = await rig(t);
  r3.dispatch({ t: 'peer_return', name: '识图', text: '结论', tid: '' });
  assert.deepEqual(r3.calls, [['renderPeer', '识图', '结论']], '卡已经不在场：只定格转交线');
});

// ---- 投影 ----

test('投影初值：只有会话号与条目列表——回合状态、工具计数那些字段，连着读它们的面板那一段一起删了', async (t) => {
  const r = await rig(t);
  r.dispatch({ t: 'raw', text: 'a' });
  const p = r.proj();
  assert.deepEqual(Object.keys(p).sort(), ['entries', 'sid']);
  assert.equal(p.sid, 's1');
});

// 没人派发的十一种类型：全工程只有两处派发（消息流逐行、识图回传的实时代播），都不派这些。
// 派到了也什么都不做——归约器里没有它们的处理（用户拍板「没用的可以处理」）
const NO_DISPATCH = ['turn_started', 'turn_complete', 'turn_error', 'model_switched', 'ask', 'ask_done',
                     'subagent_started', 'subagent_result', 'input_admitted', 'input_promoted',
                     'input_discarded'];

test('没人派发的十一种事件类型与工具计数事件：不归约、不画、不改投影', async (t) => {
  const r = await rig(t);
  r.dispatch({ t: 'raw', text: '先画一条' });
  took(r);
  const before = r.proj();
  const snap = JSON.stringify(before);
  for (const type of NO_DISPATCH) {
    r.dispatch({ t: type, text: 'x', id: 'q1', tid: 't1', req_id: 'r1', ok: true, name: 'Read' });
  }
  r.dispatch({ t: 'cli_stream', data: { type: 'assistant', message: { content: [{ type: 'tool_use', name: 'Read' }] } } });
  assert.deepEqual(r.calls, [], '没有调用任何渲染函数');
  assert.equal(r.proj(), before, '还是同一个投影对象');
  assert.equal(JSON.stringify(r.proj()), snap, '投影一个字没变');
  assert.equal(r.w.frames.size, 0, '没有排动画帧');
});

test('副作用当场执行完就结束：不排动画帧（没有订阅表——全工程没有任何订阅者）', async (t) => {
  const r = await rig(t);
  r.dispatch({ t: 'raw', text: 'a' });
  r.dispatch({ t: 'turn_interrupted', text: 'x', hist: true });
  assert.equal(r.w.frames.size, 0, '没有排任何动画帧');
  assert.deepEqual(names(r.calls), ['renderRaw', 'renderExit', 'grpEnsure', 'grpFinalize', 'renderSideStatus']);
});

// ---- 行游标：已渲染过的行不重画 ----

test('行游标：一条事件只画自己那一条；已画过的行不重画', async (t) => {
  const r = await rig(t);
  r.dispatch({ t: 'raw', text: 'a' });
  r.dispatch({ t: 'raw', text: 'b' });
  r.dispatch({ t: 'raw', text: 'c' });
  assert.deepEqual(r.calls, [['renderRaw', 'a'], ['renderRaw', 'b'], ['renderRaw', 'c']]);
  took(r);
  r.dispatch({ t: 'turn_interrupted', text: 'x' });        // 这一条的副作用里还有一次侧栏重画
  assert.deepEqual(r.calls, [['renderExit', 'x'], ['renderSideStatus']], '前面三条没有重画');
});

test('行游标复位（切会话往返）：下一条事件到来时把已有的行全部重画一遍', async (t) => {
  const r = await rig(t);
  r.dispatch({ t: 'raw', text: 'a' });
  r.dispatch({ t: 'raw', text: 'b' });
  took(r);
  r.resetCursor();
  r.dispatch({ t: 'raw', text: 'c' });
  assert.deepEqual(r.calls, [['renderRaw', 'a'], ['renderRaw', 'b'], ['renderRaw', 'c']]);
});

test('投影被清场重建（行变少了）：游标自己归零，不会漏画新投影的行', async (t) => {
  const r = await rig(t);
  r.dispatch({ t: 'raw', text: 'a' });
  r.dispatch({ t: 'raw', text: 'b' });
  r.dispatch({ t: 'raw', text: 'c' });
  took(r);
  r.HG.proj = null;                                        // 切会话 / 清场
  r.dispatch({ t: 'raw', text: '新投影的第一条' });
  assert.deepEqual(r.calls, [['renderRaw', '新投影的第一条']]);
  assert.equal(r.proj().entries.length, 1);
});

test('没有类型的条目跳过不画，但占一个行号', async (t) => {
  const r = await rig(t);
  r.HG.proj = { entries: [{ text: '没有类型' }] };
  r.resetCursor();
  r.dispatch({ t: 'raw', text: '有内容' });
  assert.deepEqual(r.calls, [['renderRaw', '有内容']]);
  assert.deepEqual(r.proj().entries.map((e) => e.i), [undefined, 1]);
});

test('坏事件（空的、没有类型）什么都不做——也不凭空建出一份投影；没有登记的类型也什么都不做', async (t) => {
  const r = await rig(t);
  for (const bad of [null, undefined, {}, { text: '没有类型' }, 0, '']) {
    r.dispatch(bad);
    assert.equal(r.proj(), undefined, '空事件不建投影：' + String(bad));
  }
  r.dispatch({ t: 'no_such_event', text: 'x' });      // 没登记的类型：有投影，但什么都不画
  assert.deepEqual(r.calls, []);
  assert.equal(r.proj().entries, undefined);
  r.dispatch({ t: 'raw', text: '真事件' });
  assert.deepEqual(r.calls, [['renderRaw', '真事件']], '真事件照常');
});

test('对照（变异）：派发不挡空事件——凭空建出一份空投影', async (t) => {
  const bad = STORE.replace('    if (!ev || !ev.t) return;\n', '');
  assert.notEqual(bad, STORE, '变异没有命中');
  const r = await rig(t, { store: bad });
  r.dispatch(null);
  assert.notEqual(r.proj(), undefined, '变异体：空事件也建了投影');
});

test('事件类型按「type、kind、t」的顺序认：事件自带的 kind 字段会被当成类型——带类别的系统备注因此不归约', async (t) => {
  const r = await rig(t);
  r.dispatch({ t: 'sysnote', kind: 'task-notification', text: '带类别' });
  r.dispatch({ type: 'raw', text: 'type 优先于 t', t: 'audit' });
  assert.deepEqual(r.calls, [['renderRaw', 'type 优先于 t']]);
  assert.equal(r.proj().entries.length, 1);
});

// ---- 对照（变异）：拆掉一处，对应断言必须红 ----

test('对照（变异）：归约器里加回一个「回合开始」处理——同样的派发就会改投影、重画侧栏', async (t) => {
  const bad = RED.replace('  const _HG_REDUCERS = {\n',
    '  const _HG_REDUCERS = {\n' +
    "    turn_started(p, it, fx) { p.status = 'running'; fx.push({ op: 'render_side' }); },\n");
  assert.notEqual(bad, RED, '变异没有命中');
  const r = await rig(t, { red: bad });
  r.dispatch({ t: 'raw', text: 'a' });
  took(r);
  r.dispatch({ t: 'turn_started', text: 'x' });
  assert.equal(r.proj().status, 'running', '变异体：投影被改了');
  assert.deepEqual(names(r.calls), ['renderSideStatus'], '变异体：侧栏被重画');
});

test('对照（变异）：派发尾部排一帧——「不排动画帧」的断言看得见', async (t) => {
  const anchor = '    for (let i = 0; i < fx.length; i++) _hgRunFx(fx[i]);\n  }';
  const bad = STORE.replace(anchor, '    for (let i = 0; i < fx.length; i++) _hgRunFx(fx[i]);\n' +
    '    requestAnimationFrame(function () {});\n  }');
  assert.notEqual(bad, STORE, '变异没有命中');
  const r = await rig(t, { store: bad });
  r.dispatch({ t: 'raw', text: 'a' });
  r.dispatch({ t: 'raw', text: 'b' });
  assert.equal(r.w.frames.size, 2, '变异体：每次派发排一帧');
});
