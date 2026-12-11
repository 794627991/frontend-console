// 会话页的周期请求（web/js/harness/hgpoll.js）与它在建页模块里的接线。
//
// hgpoll.js 只依赖公共轮询器，销毁信号与要做的事都由调用方传进来——所以直接按 ES 模块加载
// 真的它、配上假时钟与假的依赖真跑。钉的是：五条请求各按各的间隔、页面藏着一拍都不发、关掉
// 标签页全停（关一次开一次不再多挂一份）、会话列表 / 上下文用量 / 忙闲自愈 / 识图按钮四拍把
// 「这一拍还作不作数」交给要做的事（过期的那一拍不动界面）。接线：建页函数里的起法读源码钉住
// （只起一次、在连接入册之后），接线那一段切出来配上假的依赖真跑。
// 每条关键行为带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { install } from './helpers/fake-dom.mjs';
import { clock } from './helpers/fake-clock.mjs';

const SRC = fs.readFileSync(path.join(projectRoot, 'web/js/harness/hgpoll.js'), 'utf8');
const MAIN = fs.readFileSync(path.join(projectRoot, 'web/js/harness/main.js'), 'utf8');
const { _hgPollStart, _hgBusyHeal } = await web('harness/hgpoll.js');

/** 改坏一处源码再加载；没命中就说明测试自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + String(from).slice(0, 60));
  return await loadSource(bad, 'harness/hgpoll.js');
}
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const end = '\n' + ' '.repeat(a - (src.lastIndexOf('\n', a) + 1)) + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}

/** 假的依赖 + 真跑 _hgPollStart：返回计数与可拨动的状态。 */
function world(t, mod = { _hgPollStart }) {
  const c = clock(t);
  const w = install();
  t.after(() => w.restore());
  const ac = new AbortController();
  const calls = { sessions: 0, ctx: 0, vision: 0, subTail: 0, fetch: 0 };
  const state = { wanted: true, backendBusy: false, localBusy: false };
  const set = [];
  const lives = [];                    // 每一拍交出去的 live()：[哪一条, live]
  const deps = {
    sessions: (live) => { calls.sessions++; lives.push(['sessions', live]); },
    ctx: (live) => { calls.ctx++; lives.push(['ctx', live]); },
    vision: (live) => { calls.vision++; lives.push(['vision', live]); },
    subTail: () => { calls.subTail++; },
    busyWanted: () => state.wanted,
    fetch: () => {
      calls.fetch++;
      return Promise.resolve({ ok: true, sessions: [{ sid: 's1', busy: state.backendBusy, busy_since: 7 }] });
    },
    sid: () => 's1',
    busy: () => state.localBusy,
    setBusy: (on, since) => { set.push([on, since]); state.localBusy = on; },
  };
  const polls = mod._hgPollStart(ac.signal, deps);
  return { ...w, c, ac, calls, state, set, deps, polls, lives };
}

test('五条周期请求：建出来先不发（建页时自己拉过）；之后各按各的间隔', async (t) => {
  const w = world(t);
  assert.equal(w.polls.length, 5);
  assert.deepEqual(w.calls, { sessions: 0, ctx: 0, vision: 0, subTail: 0, fetch: 0 });
  await w.c.advance(2000);
  assert.deepEqual(w.calls, { sessions: 0, ctx: 0, vision: 0, subTail: 1, fetch: 0 }, '2 秒：只有子代理转写尾部');
  await w.c.advance(3000);
  assert.deepEqual(w.calls, { sessions: 0, ctx: 1, vision: 0, subTail: 2, fetch: 1 }, '5 秒：上下文用量、忙闲自愈各一拍');
  await w.c.advance(5000);
  assert.equal(w.calls.sessions, 1, '10 秒：会话列表一拍');
  assert.equal(w.calls.subTail, 5);
  assert.deepEqual(w.set, [], '忙闲与后端一致：不动界面');
  await w.c.advance(20000);
  assert.deepEqual([w.calls.vision, w.calls.ctx, w.calls.fetch], [1, 6, 6], '30 秒：识图按钮一拍');
});

test('页面藏着：五条一拍都不发；回到前台，下一拍照常', async (t) => {
  const w = world(t);
  w.doc.hidden = true;
  await w.c.advance(60000);
  assert.deepEqual(w.calls, { sessions: 0, ctx: 0, vision: 0, subTail: 0, fetch: 0 }, '藏着的时候一拍都不发');
  w.doc.hidden = false;
  await w.c.advance(2000);
  assert.equal(w.calls.subTail, 1, '回到前台：子代理窗格的巡检 2 秒内就恢复');
  await w.c.advance(8000);
  assert.equal(w.calls.sessions, 1, '会话列表也照常');
  assert.equal(w.calls.vision, 0, '识图按钮 30 秒才一拍：还没到');
});

test('会话列表、上下文用量、识图按钮三拍：把「这一拍还作不作数」交给要做的事', async (t) => {
  const w = world(t);
  await w.c.advance(30000);
  const given = (name) => w.lives.filter((x) => x[0] === name);
  for (const name of ['sessions', 'ctx', 'vision']) {
    assert.ok(given(name).length >= 1, name + ' 发过');
    assert.equal(typeof given(name).at(-1)[1], 'function', name + ' 那一拍拿到了 live()');
  }
  assert.equal(given('vision')[0][1](), true, '识图按钮 30 秒才发了一拍：它还作数');
  await w.c.advance(30000);
  assert.equal(given('vision')[0][1](), false, '后面又发过一拍：最早那一拍不作数了');
  assert.equal(given('sessions')[0][1](), false);
  assert.equal(given('ctx')[0][1](), false);
  const latest = given('ctx').at(-1)[1];
  assert.equal(latest(), true, '最新那一拍作数');
  w.ac.abort();                                      // 关标签页
  assert.equal(latest(), false, '宿主没了：连最新那一拍也不作数');
});

test('对照（变异）：轮询不把 live 交给要做的事——过期的那一拍它们认不出来', async (t) => {
  const bad = await mutant('poller((live) => deps.sessions(live),', 'poller(() => deps.sessions(),');
  const w = world(t, bad);
  await w.c.advance(20000);
  const got = w.lives.filter((x) => x[0] === 'sessions').map((x) => x[1]);
  assert.deepEqual(got, [undefined, undefined], '变异体：会话列表那一拍什么都没拿到');
});

test('对照（变异）：识图按钮不看页面藏没藏——藏着的时候照样发', async (t) => {
  const bad = await mutant("poller((live) => deps.vision(live), Object.assign({}, base, { ms: 30000, visible: pageShown })),",
                           'poller((live) => deps.vision(live), Object.assign({}, base, { ms: 30000 })),');
  const w = world(t, bad);
  w.doc.hidden = true;
  await w.c.advance(30000);
  assert.equal(w.calls.vision, 1, '变异体：页面藏着，识图按钮那一拍照样发了');
});

test('忙闲自愈只在该跑的时候发：只读期、没有会话、投影还没到', async (t) => {
  const w = world(t);
  w.state.wanted = false;
  await w.c.advance(15000);
  assert.equal(w.calls.fetch, 0, '不该跑的时候忙闲自愈一拍都不发');
  assert.equal(w.calls.ctx, 3, '上下文用量不受影响');
});

test('忙闲自愈的一拍：后端与本地的忙闲不一致才改；过了期的、后端没给、找不到当前会话的都不动', async () => {
  const run = async (live, reply, local) => {
    const set = [];
    await _hgBusyHeal(live, { fetch: () => Promise.resolve(reply), sid: () => 's1', busy: () => local,
      setBusy: (on, since) => set.push([on, since]) });
    return set;
  };
  const yes = () => true, no = () => false;
  const list = (busy) => ({ ok: true, sessions: [{ sid: 'other', busy: true }, { sid: 's1', busy, busy_since: 7 }] });
  assert.deepEqual(await run(yes, list(true), false), [[true, 7]], '后端忙、本地不忙：改成忙');
  assert.deepEqual(await run(yes, list(false), true), [[false, 7]], '后端不忙、本地还忙：改回来');
  assert.deepEqual(await run(yes, list(true), true), [], '一致：不动');
  assert.deepEqual(await run(no, list(true), false), [], '这一拍已经过期：不动界面');
  assert.deepEqual(await run(yes, { ok: false }, false), [], '后端没给成：不动');
  assert.deepEqual(await run(yes, { ok: true, sessions: [{ sid: 'other', busy: true }] }, false), [], '找不到当前会话：不动');

  const bad = await mutant('      if (!live() || !j || !j.ok) return;', '      if (!j || !j.ok) return;');
  let called = 0;
  await bad._hgBusyHeal(no, { fetch: () => Promise.resolve(list(true)), sid: () => 's1', busy: () => false,
    setBusy: () => { called++; } });
  assert.equal(called, 1, '变异体：过了期的那一拍照样改了界面的忙闲');
});

test('关掉标签页再打开：旧的那份一个拍都不再发，后台不会越积越多', async (t) => {
  const w = world(t);
  await w.c.advance(10000);                           // 第一份跑 10 秒
  const first = { ...w.calls };
  w.ac.abort();                                       // 关标签页：销毁信号作废
  assert.equal(w.c.pending(), 0, '五个轮询器全停，一个排着的拍都不剩');
  const again = new AbortController();
  _hgPollStart(again.signal, w.deps);                 // 再打开：又起一份
  await w.c.advance(10000);
  assert.deepEqual(w.calls, {
    sessions: first.sessions * 2, ctx: first.ctx * 2, vision: first.vision * 2,
    subTail: first.subTail * 2, fetch: first.fetch * 2,
  }, '第二个 10 秒里的拍数与第一个一样——没有翻倍');
  assert.equal(w.c.pending(), 5, '只有新的一份排着下一拍');
});

test('对照（变异）：不挂销毁信号——关一次开一次，后台多挂一份', async (t) => {
  const bad = await mutant('  const base = { signal, immediate: false };', '  const base = { immediate: false };');
  const w = world(t, bad);
  await w.c.advance(10000);
  const first = { ...w.calls };
  assert.equal(first.subTail, 5, '先确认计数会动：第一个 10 秒里发了 5 拍');
  w.ac.abort();
  assert.equal(w.c.pending(), 5, '变异体：标签页关了，五个轮询器还各排着一拍');
  bad._hgPollStart(new AbortController().signal, w.deps);
  await w.c.advance(10000);
  assert.equal(w.calls.subTail, first.subTail * 3, '变异体：旧的一份没停，第二个 10 秒里两份各跑各的（请求速率翻倍）');
  assert.equal(w.c.pending(), 10);
});

test('接线：建页函数里只起一次、在连接入册之后；五条匿名定时器与那个靠人去清的句柄都不在了', () => {
  assert.match(SRC, /^import \{ poller \} from '\.\.\/core\/poll\.js';$/m);
  assert.ok(!/^import (?!.*core\/)/m.test(SRC.replace(/^import \{ poller \} from '\.\.\/core\/poll\.js';$/m, '')),
    '这个模块只依赖 core：会话域的模块多半绕回建页模块，import 它们会成环');
  assert.match(MAIN, /import \{ _hgPollStart \} from '\.\/hgpoll\.js';/);
  const boot = cutFn(MAIN, 'function _hgPollBoot()');
  assert.ok(boot.includes('const signal = tabSignal(_hgConn);'), '取标签页连接的销毁信号');
  assert.ok(boot.includes('_hgPollStart(signal, {'), '五条周期请求挂在它上面');
  assert.ok(boot.includes('_hgSessBind(signal);'), '会话列表的刷新（各处事件触发的也算）认同一把信号');
  for (const name of ['sessions:', 'ctx:', 'vision:', 'subTail:', 'busyWanted:', 'fetch:', 'sid:', 'busy:', 'setBusy:']) {
    assert.ok(boot.includes('\n    ' + name), '要做的事没传全：' + name);
  }
  const build = cutFn(MAIN, 'function buildClaudeHarnessTab(');
  assert.equal(build.split('_hgPollBoot();').length - 1, 1, '建页函数里只起一次');
  assert.ok(build.indexOf('connections[portId] = _hgConn;') < build.indexOf('_hgPollBoot();'), '连接入册之后才起');
  assert.ok(!/_hgSubTailTick/.test(MAIN), '不再靠一个模块级句柄去清上一份');
  const left = build.match(/[^\n]*setInterval\([^\n]*/g) || [];
  assert.equal(left.length, 1, '建页函数里只剩一条 setInterval');
  assert.ok(/_hgDynTick = setInterval\(/.test(left[0]), '剩下的那条是界面计时（只改文字、不发请求）');
  const before = build.slice(0, build.indexOf('_hgDynTick = setInterval('));
  assert.ok(/if \(!_hgDynTick\) \{\s*$/.test(before.slice(-80)), '并且带单例守卫：关一次开一次不叠加');
});

test('接线段真跑：_hgPollBoot 把标签页的销毁信号与要做的事原样交给 _hgPollStart', async () => {
  const boot = cutFn(MAIN, 'function _hgPollBoot()');
  const calls = [];
  const spy = (name) => (...args) => { calls.push([name, ...args]); return name; };
  const _hgConn = {};
  const signal = {};
  const _HG = { readonly: false, sid: 's1', v4Cur: {}, busy: false };
  let got = null;
  const run = new Function(
    '_hgPollStart', 'tabSignal', '_hgConn', '_HG', 'fetch', '_hgSessBind',
    'refreshSessions', '_hgCtxPoll', 'paintVisionBtn', '_subThinkPollTick', 'setBusy',
    boot + '\nreturn _hgPollBoot;')(
      (s, deps) => { got = { s, deps }; return []; },
      (c) => { calls.push(['tabSignal', c === _hgConn]); return signal; },
      _hgConn, _HG,
      (url) => { calls.push(['fetch', url]); return { then: (fn) => fn({ json: () => 'json:' + url }) }; },
      (s) => { calls.push(['_hgSessBind', s === signal]); },
      spy('refreshSessions'), spy('_hgCtxPoll'), spy('paintVisionBtn'), spy('_subThinkPollTick'), spy('setBusy'));
  run();
  assert.deepEqual(calls, [['tabSignal', true], ['_hgSessBind', true]],
    '取标签页连接的销毁信号：交给会话列表的刷新一份，其余的交给 _hgPollStart');
  assert.equal(got.s, signal);

  assert.deepEqual(Object.keys(got.deps),
    ['sessions', 'ctx', 'vision', 'subTail', 'busyWanted', 'fetch', 'sid', 'busy', 'setBusy']);
  const live = () => true;
  assert.deepEqual([got.deps.sessions(live), got.deps.ctx(live), got.deps.vision(live), got.deps.subTail()],
    ['refreshSessions', '_hgCtxPoll', 'paintVisionBtn', '_subThinkPollTick'], '前四件各转到各的函数');
  assert.equal(got.deps.fetch(), 'json:/api/harness/sessions', '识图回传拉的是会话列表接口，取的是 json');
  assert.deepEqual(calls.slice(2), [
    ['refreshSessions', live], ['_hgCtxPoll', live], ['paintVisionBtn', live], ['_subThinkPollTick'],
    ['fetch', '/api/harness/sessions'],
  ], '前三件原样拿到轮询给的 live()；识图回传的接口地址没变');
  got.deps.setBusy(true, 7);
  assert.deepEqual(calls.at(-1), ['setBusy', true, 7], '忙闲自愈改的是会话页那个 setBusy');

  assert.equal(got.deps.sid(), 's1');
  assert.equal(got.deps.busy(), false);
  const wanted = () => got.deps.busyWanted();
  assert.equal(wanted(), true, '正常对话中：要跑忙闲自愈');
  _HG.readonly = true;
  assert.equal(wanted(), false, '只读期不跑');
  _HG.readonly = false; _HG.sid = '';
  assert.equal(wanted(), false, '没有会话不跑');
  _HG.sid = 's1'; _HG.v4Cur = null;
  assert.equal(wanted(), false, '投影还没到不跑');
  _HG.v4Cur = {};
  assert.equal(wanted(), true);
});

test('对照（变异）：接线段里有一件没转到真身——上面那条必须红', () => {
  const boot = cutFn(MAIN, 'function _hgPollBoot()');
  const broken = boot.replace('    subTail: () => _subThinkPollTick(),', '    subTail: () => refreshSessions(),');
  assert.notEqual(broken, boot, '变异没有命中');
  let got = null;
  const run = new Function('_hgPollStart', 'tabSignal', '_hgConn', '_HG', 'fetch', '_hgSessBind',
                           'refreshSessions', '_hgCtxPoll', 'paintVisionBtn', '_subThinkPollTick', 'setBusy',
                           broken + '\nreturn _hgPollBoot;')(
    (s, deps) => { got = deps; }, () => ({}), {}, { readonly: false, sid: 's1', v4Cur: {}, busy: false },
    () => ({ then: (fn) => fn({ json: () => 'json' }) }), () => {},
    () => 'refreshSessions', () => '_hgCtxPoll', () => 'paintVisionBtn', () => '_subThinkPollTick', () => {});
  run();
  assert.equal(got.subTail(), 'refreshSessions', '变异体：子代理转写尾部那一拍拉成了会话列表');
  assert.notEqual(got.subTail(), '_subThinkPollTick', '真跑的那条断言（四件各转到各的函数）会在这里红');
});
