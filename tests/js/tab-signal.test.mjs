// 标签页的销毁信号（web/js/core/tabs.js 的 tabSignal / runTabDisposed / removeConn）。
//
// 做法同 tab-registry.test.mjs：从真实的源码里切出那一段，放进 vm 上下文真的执行。
// 钉的是：各面板挂在标签连接上的监听随标签页一起消失——关标签页时先跑各域登记的清理钩子，
// 再作废信号；同一个连接只通知一次；出册只走 removeConn，出册之前一定通知过；
// 哪一个域的钩子抛错都不拦后面的钩子、也不拦作废信号。
// 四条关闭链（编辑器族、日志查看器、会话页、终端与面板的通用关闭）从各自的源码里切出来，
// 配上这里真的销毁段跑一遍：清理钩子跑的时候标签页还没拆、信号还活着，关完信号作废、连接
// 出册。定时器随信号停的那一半在 timers.test.mjs。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/core/tabs.js'), 'utf8');

/** 切出销毁这一段（钩子表 + 信号表 + 通知 + 出册），在干净的上下文里求值；连接表是 conns。
 *  控制台的报错记在返回的 errors 里。 */
function registry(src = SRC, conns = {}) {
  const a = src.indexOf('const _disposedHooks = [];');
  const k = src.indexOf('function removeConn(');
  const b = src.indexOf('\n}\n', k);
  assert.ok(a >= 0 && k > a && b > k, 'core/tabs.js 里找不到标签页销毁这一段');
  const errors = [];
  const ctx = { AbortController, connections: conns, console: { error: (...args) => errors.push(args) } };
  vm.createContext(ctx);
  vm.runInContext(src.slice(a, b + 3)
    + '\nthis.__t = { hook: addTabDisposed, signal: tabSignal, dispose: runTabDisposed, remove: removeConn };', ctx);
  return { ...ctx.__t, errors, ctx };
}
/** 模拟一个面板挂在标签连接上的监听：返回「被叫了几次」。 */
function watch(r, conn) {
  let n = 0;
  r.signal(conn).addEventListener('abort', () => { n++; });
  return () => n;
}

test('同一个标签连接拿到的是同一把信号，不同连接的不一样；没关的时候是活的', () => {
  const r = registry();
  const a = { portId: 'a' }, b = { portId: 'b' };
  assert.equal(r.signal(a), r.signal(a));
  assert.notEqual(r.signal(a), r.signal(b));
  assert.equal(r.signal(a).aborted, false);
});

test('关标签页：先跑各域登记的清理钩子（按登记顺序），再作废信号——挂在信号上的监听被叫醒', () => {
  const r = registry();
  const seen = [];
  const conn = { portId: 'p' };
  r.hook(() => seen.push('一'));
  r.hook((c) => seen.push(['二', c === conn, r.signal(c).aborted]));   // 钩子里看到的信号还没作废
  const woken = watch(r, conn);
  assert.equal(woken(), 0);
  const sig = r.signal(conn);
  r.dispose(conn);
  assert.deepEqual(seen, ['一', ['二', true, false]], '钩子按登记顺序跑，跑的时候信号还是活的');
  assert.equal(sig.aborted, true);
  assert.equal(woken(), 1, '挂在信号上的监听被叫醒一次');
  // 关闭之后再对着这个连接取信号：还是那把已作废的——往上面挂东西不生效
  assert.equal(r.signal(conn), sig, '不会发一把新的活信号给已经关掉的标签页');
  let late = 0;
  r.signal(conn).addEventListener('abort', () => { late++; });
  assert.equal(late, 0, '已作废的信号上挂监听不生效');
});

test('某个域的清理钩子抛错：后面的钩子照跑、信号照样作废、不往外抛；错报到控制台', () => {
  const r = registry();
  const seen = [];
  const conn = { portId: 'p' };
  const boom = new Error('这个域的清理坏了');
  r.hook(() => seen.push('一'));
  r.hook(() => { throw boom; });
  r.hook((c) => seen.push(['三', r.signal(c).aborted]));
  const woken = watch(r, conn);
  r.dispose(conn);                                 // 不抛：关闭链接着往下走
  assert.deepEqual(seen, ['一', ['三', false]], '抛错的那个不拦后面的钩子，后面的跑的时候信号还活着');
  assert.equal(r.signal(conn).aborted, true, '信号照样作废：挂在上面的监听与定时器不会留着');
  assert.equal(woken(), 1);
  assert.equal(r.errors.length, 1, '错报了一份到控制台');
  assert.equal(r.errors[0][1], boom);
});

test('对照（变异）：清理钩子抛错没人接——后面的钩子不跑、信号不作废，再通知一次也没人收拾', () => {
  const bad = SRC.replace(/    try \{ _disposedHooks\[i\]\(conn\); \}\n    catch \(e\) \{[^\n]*\}\n/,
                          '    _disposedHooks[i](conn);\n');
  assert.notEqual(bad, SRC, '变异没有命中');
  const r = registry(bad);
  const seen = [];
  const conn = { portId: 'p' };
  r.hook(() => { throw new Error('坏了'); });
  r.hook(() => seen.push('后面的钩子'));
  const woken = watch(r, conn);
  assert.throws(() => r.dispose(conn), '变异体：异常冒到关闭链');
  r.dispose(conn);                                 // 用户再点一次关闭
  assert.deepEqual(seen, [], '变异体：后面的钩子永远不跑');
  assert.equal(r.signal(conn).aborted, false, '变异体：信号没作废');
  assert.equal(woken(), 0);
});

test('同一个连接只通知一次：再通知不抛、不重复跑钩子；没取过信号的连接只跑钩子；别的标签页不受影响', () => {
  const r = registry();
  const conn = { portId: 'p' };                // 没取过信号：只有钩子可跑
  let n = 0;
  r.hook(() => { n++; });
  r.dispose(conn);
  assert.equal(n, 1);
  r.dispose(conn);
  assert.equal(n, 1, '通知过就不再通知');
  const other = { portId: 'q' };
  const otherWoken = watch(r, other);
  r.dispose(conn);
  assert.equal(r.signal(other).aborted, false, '别的标签页的信号不受影响');
  assert.equal(otherWoken(), 0);
});

test('出册只走 removeConn：先通知（钩子、作废信号）、后出册；钩子跑的时候连接还在表里', () => {
  const conns = { p: { portId: 'p' } };
  const r = registry(SRC, conns);
  const conn = conns.p;
  const seen = [];
  r.hook((c) => { if (c === conn) seen.push([c === conn, 'p' in conns]); });   // 各域的清理可能要按连接表查东西
  const woken = watch(r, conn);
  const sig = r.signal(conn);
  r.remove(conn);
  assert.deepEqual(seen, [[true, true]], '通知先于出册');
  assert.equal(sig.aborted, true);
  assert.equal(woken(), 1);
  assert.equal('p' in conns, false, '出册了');
  // 关闭链在拆 DOM 之前已经通知过的：出册时不重复通知
  conns.q = { portId: 'q' };
  r.dispose(conns.q);
  r.hook(() => seen.push('又'));
  r.remove(conns.q);
  assert.deepEqual(seen, [[true, true]], '通知过的连接出册时不重复通知');
  assert.equal('q' in conns, false);
});

test('出册按连接对象本身：漏写 portId、或者 portId 与登记的键对不上，照样出册、不留幽灵项', () => {
  const noPid = { meta: {} };                       // 连接对象漏写了 portId
  const conns = { p: noPid, q: { portId: 'q' } };
  const r = registry(SRC, conns);
  r.remove(noPid);
  assert.deepEqual(Object.keys(conns), ['q'], '按对象身份找到键，没有往 undefined 键上删');
  const wrong = { portId: '别的' };                 // portId 与登记的键对不上
  conns.w = wrong;
  r.remove(wrong);
  assert.deepEqual(Object.keys(conns), ['q'], '照样按对象身份出册，没有碰别的连接');
  assert.ok(!('undefined' in conns) && !('别的' in conns), '没有留下多余的键');
  r.remove({ portId: 'q' });                        // 一个从没登记过的对象
  assert.deepEqual(Object.keys(conns), ['q'], '不在表里的对象出册：不删别人');
  assert.equal(conns.q.portId, 'q');
});

test('对照（变异）：出册只认 portId——漏写的那个连接出不了册，连接表留下幽灵项', () => {
  const LOOKUP = [
    '  const keys = Object.keys(connections);',
    '  for (let i = 0; i < keys.length; i++) {',
    '    if (connections[keys[i]] === conn) return keys[i];',
    '  }',
    '  return null;',
  ].join('\n');
  const bad = SRC.replace(LOOKUP, '  return conn.portId;');
  assert.notEqual(bad, SRC, '变异没有命中');
  const noPid = { meta: {} };
  const conns = { p: noPid };
  registry(bad, conns).remove(noPid);
  assert.deepEqual(Object.keys(conns), ['p'], '变异体：漏写 portId 的那个连接出不了册，留在表里成了幽灵项');
  const wrong = { portId: '别的' };
  conns.w = wrong;
  registry(bad, conns).remove(wrong);
  assert.deepEqual(Object.keys(conns), ['p', 'w'], '变异体：portId 写错的也出不了册');
});

test('对照（变异）：通知里不作废信号——挂在信号上的监听没人叫', () => {
  const bad = SRC.replace("if (ac) { try { ac.abort(); } catch (_) {} }", '');
  assert.notEqual(bad, SRC, '变异没有命中');
  const r = registry(bad);
  const conn = { portId: 'p' };
  const woken = watch(r, conn);
  r.dispose(conn);
  assert.equal(woken(), 0, '变异体不作废信号，监听永远等着');
});

test('对照（变异）：通知不设防——同一个连接被通知两次', () => {
  const bad = SRC.replace('  if (_notified.has(conn)) return;         // 只通知一次\n', '');
  assert.notEqual(bad, SRC, '变异没有命中');
  const r = registry(bad);
  let n = 0;
  r.hook(() => { n++; });
  const conn = { portId: 'p' };
  r.dispose(conn);
  r.dispose(conn);
  assert.equal(n, 2, '变异体每通知一次钩子就跑一遍');
});

test('对照（变异）：出册时不通知——钩子没跑、信号没作废，连接就这么没了', () => {
  const bad = SRC.replace('function removeConn(conn) {\n  runTabDisposed(conn);\n', 'function removeConn(conn) {\n');
  assert.notEqual(bad, SRC, '变异没有命中');
  const conns = { p: { portId: 'p' } };
  const r = registry(bad, conns);
  let hooks = 0;
  r.hook(() => { hooks++; });
  const woken = watch(r, conns.p);
  r.remove(conns.p);
  assert.equal('p' in conns, false, '变异体照样出册');
  assert.equal(hooks, 0, '变异体：钩子没跑');
  assert.equal(woken(), 0, '变异体：信号没作废');
});

test('对照（变异）：先作废、后跑钩子——钩子跑的时候信号已经死了', () => {
  // 把「跑钩子」那一段从作废之前挪到之后
  const HEAD = ('  for (let i = 0; i < _disposedHooks.length; i++) {\n'
    + "    try { _disposedHooks[i](conn); }\n"
    + "    catch (e) { if (typeof console !== 'undefined' && console.error) console.error('[tabs] 清理钩子抛错', e); }\n"
    + '  }\n');
  const TAIL = '  if (ac) { try { ac.abort(); } catch (_) {} }\n}';
  const bad = SRC.replace(HEAD, '').replace(TAIL, TAIL.replace('\n}', '\n' + HEAD + '}'));
  assert.notEqual(bad, SRC, '变异没有命中');
  const run = (src) => {
    const r = registry(src);
    const conn = { portId: 'p' };
    r.signal(conn);                        // 面板建立时就取好信号（常见的用法）
    let aliveInHook = null;
    r.hook((c) => { aliveInHook = !r.signal(c).aborted; });
    r.dispose(conn);
    return { aliveInHook, abortedAfter: r.signal(conn).aborted };
  };
  assert.deepEqual(run(bad), { aliveInHook: false, abortedAfter: true },
    '变异体：钩子跑的时候信号已经作废——想在钩子里靠这把信号做的收尾来不及');
  assert.deepEqual(run(SRC), { aliveInHook: true, abortedAfter: true }, '原版：钩子跑完才作废');
});

// ---- 四条关闭链真跑：都是先通知、后拆 DOM、再出册 ----

/** 从函数头切到同一个缩进的右花括号。 */
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}
const CHAIN_FILES = {
  '编辑器族': ['web/js/editor/editor.js', 'function _edCloseNow(conn)', '_edCloseNow', true],
  '日志查看器': ['web/js/editor/log-viewer-ctl.js', 'function closeLogViewer(portId)', 'closeLogViewer'],
  '会话页': ['web/js/harness/shell.js', 'function _harnessClose(portId)', '_harnessClose'],
  '终端与面板': ['web/js/term/sidebar.jsx', 'function closeConnection(portId)', 'closeConnection'],
};

/** 一条关闭链的真跑环境：销毁段是真的（上面切出的那一段），连接表里放着 conn，它的标签头与
 *  面板一拆就记进 calls；关闭链后面用到的全局都是替身。mutate 为 true 时把「拆 DOM 之前先通知」
 *  那一句拿掉（出册时 removeConn 还是会通知，只是晚了）；是函数时就用它改这一段源码。 */
function closeChain(what, portId, mutate) {
  const [file, head, name, byConn] = CHAIN_FILES[what];
  let fn = cutFn(fs.readFileSync(path.join(ROOT, file), 'utf8'), head);
  if (mutate === true) {
    const bad = fn.replace(/^ +runTabDisposed\((?:conn|_hgConn)\);\n/m, '');
    assert.notEqual(bad, fn, '变异没有命中：' + what);
    fn = bad;
  } else if (typeof mutate === 'function') {
    const bad = mutate(fn);
    assert.notEqual(bad, fn, '变异没有命中：' + what);
    fn = bad;
  }
  const calls = [];
  const order = [];                                        // 先后次序（卸掉 React 根、拆 DOM）
  const conns = { [portId]: { portId } };
  const conn = conns[portId];
  conn.tab = { remove: () => { calls.push('tab.remove'); order.push('tab.remove'); } };
  conn.wrap = { remove: () => { calls.push('wrap.remove'); order.push('wrap.remove'); }, querySelectorAll: () => [] };
  const cleared = [];                                    // 清掉的定时器
  const r = registry(SRC, conns);
  const noop = () => {};
  const passed = { tabClose: [], fetched: 0 };
  Object.assign(r.ctx, {
    clearInterval: (id) => { cleared.push(id); }, clearTimeout: noop,
    fetch: () => { passed.fetched++; return Promise.resolve({}); },
    document: { removeEventListener: noop }, window: {}, URL: { revokeObjectURL: noop },
    sortKeyFn: () => [0, 'a'], takeTabBack: () => null, activePortId: '别的标签',
    switchTab: noop, set_activePortId: noop, termArea: {},
    refreshSidebar: noop, refreshGlobalStatus: noop, syncOpenLogs: noop,
    tabClose: (pid) => { passed.tabClose.push(pid); }, treeDecoRefresh: noop,
    _HG: {}, _UI: { set: (p) => { passed.uiSets = (passed.uiSets || []).concat([p]); } }, V4Main: {}, _hgModalReg: undefined,
    _subReset: noop, _hgPanelMode: noop, pageClose: () => { order.push('pageClose'); },
    closeTermStreamIfIdle: (pid) => { passed.termIdle = (passed.termIdle || []).concat(pid); },
  });
  vm.runInContext(fn, r.ctx);
  return { r, conn, conns, calls, order, cleared, passed, close: () => r.ctx[name](byConn ? conn : portId) };
}

for (const [what, portId] of [['编辑器族', 'edit:a'], ['日志查看器', 'log:a'],
                              ['会话页', 'harness:gui'], ['终端与面板', 'serial:a']]) {
  test(`${what}的关闭链：清理钩子跑的时候标签页还没拆、信号还活着；关完信号作废、连接出册`, () => {
    const w = closeChain(what, portId);
    const sig = w.r.signal(w.conn);                    // 面板建立时就取好信号（常见的用法）
    const seen = [];
    w.r.hook((c) => seen.push([c === w.conn, w.calls.slice(), w.r.signal(c).aborted]));
    w.close();
    assert.deepEqual(seen, [[true, [], false]], '钩子收到的是这个连接，跑的时候 DOM 还在、信号还活着');
    assert.equal(w.r.signal(w.conn).aborted, true, '关完：信号已作废');
    assert.deepEqual(w.calls, ['tab.remove', 'wrap.remove'], '标签头与面板各拆一次');
    assert.equal(portId in w.conns, false, '出册了');
    if (what === '终端与面板') assert.deepEqual(w.passed.termIdle, [portId], '关了终端连接告诉共用流（最后一条才关流）');
    if (what === '会话页') assert.deepEqual(JSON.parse(JSON.stringify(w.passed.uiSets)),
      [{ ctxMenu: null, welcome: false, sysCards: [], proxy: { txt: '检测中…', cls: '' } }],
      '关闭链里把界面状态里的右键菜单 / 欢迎页 / 系统卡 / Proxy 状态一起复位（重开面板是新的）');
    assert.equal(w.r.errors.length, 0);
  });

  test(`对照（变异）：${what}的关闭链不在拆 DOM 之前通知——清理钩子看到的是已经拆掉的标签页`, () => {
    const w = closeChain(what, portId, true);
    const seen = [];
    w.r.hook((c) => seen.push(w.calls.slice()));
    w.close();
    assert.deepEqual(seen, [['tab.remove', 'wrap.remove']], '变异体：通知拖到了拆 DOM 之后');
    assert.equal(portId in w.conns, false, '变异体照样出册、信号照样作废——出入只在时机');
  });
}

// ---- 清理到一半有一步抛错：那一步自己兜住，后面的通知、拆 DOM、出册照常 ----
// 关闭链里的清理多是 try { … } catch {}：替身都是空函数的话，这些保护有没有都一样绿。
// 这里让受保护的那几步真的抛，钉住「抛了也不挡后面的」。每项是 [让哪些步骤抛, 拆掉其中一步的保护]。
const FAULTS = {
  '编辑器族': [
    (w) => {
      w.conn.officeHandle = { dispose() { throw new Error('引擎已经销毁过'); } };
      w.conn.editor = { destroy() { throw new Error('实例已被别的代码销毁'); } };
      w.conn.monaco = { dispose() { throw new Error('控件已经释放'); } };
    },
    (fn) => fn.replace('if (conn.editor) { try { conn.editor.destroy(); } catch(e){} }',
                       'if (conn.editor) { conn.editor.destroy(); }'),
  ],
  '会话页': [
    (w) => {
      w.r.ctx.V4Main = { close() { throw new Error('流早就断了'); } };
      w.r.ctx._hgModalReg = { closeAll() { throw new Error('弹窗表已清'); } };
      w.r.ctx._subReset = () => { throw new Error('分屏窗格已销毁'); };
    },
    (fn) => fn.replace('try { _subReset(); } catch(_) {}', '_subReset();'),
  ],
  '终端与面板': [
    (w) => {
      w.conn._webgl = { dispose() { throw new Error('上下文已丢失'); } };
      w.conn.term = { dispose() { throw new Error('终端已经销毁'); } };
    },
    (fn) => fn.replace('if (conn.term) { try { conn.term.dispose(); } catch(e){} }',
                       'if (conn.term) { conn.term.dispose(); }'),
  ],
};
const FAULT_PID = { '编辑器族': 'edit:a', '会话页': 'harness:gui', '终端与面板': 'serial:a' };
for (const [what, [fault, unguard]] of Object.entries(FAULTS)) {
  const portId = FAULT_PID[what];

  test(`${what}的关闭链：清理到一半有一步抛错——通知、拆 DOM、出册照常`, () => {
    const w = closeChain(what, portId);
    const seen = [];
    w.r.hook(() => seen.push(w.calls.slice()));
    fault(w);
    w.close();
    assert.deepEqual(seen, [[]], '钩子照常跑了一次，跑的时候 DOM 还在');
    assert.deepEqual(w.calls, ['tab.remove', 'wrap.remove'], '清理抛错没挡住拆 DOM');
    assert.equal(portId in w.conns, false, '出册了');
  });

  test(`对照（变异）：${what}的关闭链不兜住那一步——清理到一半就断了，标签页拆不掉、连接出不了册`, () => {
    const w = closeChain(what, portId, unguard);
    fault(w);
    assert.throws(() => w.close(), '变异体：异常冒了出来');
    assert.deepEqual(w.calls, [], '变异体：DOM 没拆');
    assert.equal(portId in w.conns, true, '变异体：没出册——连接成了僵尸');
  });
}

test('会话页的关闭链：交给 React 的那几块先卸掉再拆 DOM；活动计时与任务管理的状态复位——回合进行中关标签页，不带去下一场', () => {
  const w = closeChain('会话页', 'harness:gui');
  Object.assign(w.r.ctx._HG, { actStart: 1790000000000, taskTodos: { items: [{ content: 'x' }] },
    taskUi: { subMore: true, todoMore: true, open: 'x' } });
  w.close();
  assert.deepEqual(w.order, ['pageClose', 'tab.remove', 'wrap.remove'], '根先卸（节点还要在），再拆 DOM');
  assert.deepEqual(w.cleared, [], '活动计时不靠定时器：没有要清的');
  const hg = w.r.ctx._HG;
  assert.deepEqual([hg.actStart, hg.taskTodos, hg.taskUi.subMore, hg.taskUi.todoMore, hg.taskUi.open],
    [0, null, false, false, ''], '状态复位：活动计时、上一场会话的待办清单、面板的开合都不带去下一场');
  // 对照：不卸 React 根
  const late = closeChain('会话页', 'harness:gui', (fn) => fn.replace('try { pageClose(); } catch (_) {}\n', ''));
  late.close();
  assert.deepEqual(late.order, ['tab.remove', 'wrap.remove'], '变异体：根没卸，一直拿着已经摘掉的节点');
  // 对照：活动计时不复位
  const kept = closeChain('会话页', 'harness:gui',
    (fn) => fn.replace('  _HG.actStart = 0;   // 活动计时同理，不带去下一场\n', ''));
  Object.assign(kept.r.ctx._HG, { actStart: 1790000000000 });
  kept.close();
  assert.equal(kept.r.ctx._HG.actStart, 1790000000000, '变异体：状态留到了下一场');
  // 对照：任务管理的状态不复位——新一场顶着上一场的待办、面板还摊开着
  const kept2 = closeChain('会话页', 'harness:gui',
    (fn) => fn.replace("  _HG.taskTodos = null; _HG.taskUi = { subMore: false, todoMore: false, open: '' };", ''));
  Object.assign(kept2.r.ctx._HG, { taskTodos: { items: [] }, taskUi: { subMore: true, todoMore: false, open: 'x' } });
  kept2.close();
  assert.deepEqual([kept2.r.ctx._HG.taskTodos, kept2.r.ctx._HG.taskUi.subMore, kept2.r.ctx._HG.taskUi.open],
    [{ items: [] }, true, 'x'], '变异体：上一场的待办与开合留到了下一场');
});

test('侧栏的通用关闭入口：编辑器族的标签页不落通用清理，转给完整的关闭链', () => {
  const w = closeChain('终端与面板', 'edit:转出去的');
  let hooks = 0;
  w.r.hook(() => { hooks++; });
  w.close();
  assert.deepEqual(w.passed.tabClose, ['edit:转出去的'], '转给 tabClose');
  assert.equal(w.passed.fetched, 0, '不发必 404 的断开请求');
  assert.equal(hooks, 0, '这里不通知：通知是那条完整关闭链的事');
  assert.equal(w.calls.length, 0, '不拆它的 DOM');
});
