// 文档面板的请求分发 + 两个「打向不存在的后端路由」的治理
//
// 做法同 html2pdf-shell.test.mjs：从**真实的**源码里切出代码段，放进 vm 上下文
// 真的执行，注入假的 window / fetch。只依赖 Node 内置模块，不需要 node_modules。
// 不落盘。
//
// 钉住的行为（2026-11-30 工具内 AI 实测的三条）：
//   · doc_open / doc_show 只有带壳桥（fcShell）的主界面处理（处理者由
//     doc/view/index.js 登记，core/sense.js 指令总线分派——全盘模块化阶段 3 M2）。
//     这条 SSE 是广播，AI 浏览器、网页标签里的工具界面也收得到；原来每个页面
//     都各打开一遍、各回传一次——先到的配上后端的等待，后到的 404，先到的还
//     可能是副本里没解析完的那份（open 摘要「0 blocks」、read 却有全文）。
//     同病根在 html2pdf 上修过一次（自审 B-4），这次轮到文档面板。
//   · 指令总线的分派口径（2026-12-03 对抗审计 C）：带 kind 的帧才是指令，无 kind
//     的帧即使带 action 键也只进感知流；请求类指令（doc_open / doc_show /
//     html2pdf）另有一张表，判据是 req_id；前端自己发的请求自带 ui_action 信封。
//   · 分屏模块补齐前到达的文档请求排队，补齐后重放（原来是直接丢）。
//   · harness-pane.js onOpenRequest：缓存命中的打开（后端 push_ui，带
//     cached）没有等待方，只打开不回传。
//   · win-controls.js：既没有壳桥也没有 pywebview 桥的页面，不对
//     /api/window/bg、/api/window/state 发请求（后端早已没有这些路由）。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const JSON_OUT = JSON.stringify;

// ---------------------------------------------------------------------
// doc/view/index.js：文档面板请求的处理者（登记到指令总线 core/sense.js）
//
// 全盘模块化阶段 3（M2）：原来是 sense.js 里 if 链的一段；现在由 doc/view/index.js
// 用 onUiRequest 登记 doc_open / doc_show（请求类指令：带 req_id、要回传），
// 处理者里的判据原样搬过来。
// ---------------------------------------------------------------------

/** 从真实的 doc/view/index.js 里切出登记段（排队 + 重放 + 两个登记），配一个收集
 *  处理者的假总线。返回 { doc_open, doc_show, replay, pending }。 */
function docHandlers(win) {
  const src = read('web/js/doc/view/index.js');
  const a = src.indexOf('const _pendingReqs = [];');
  const b = src.indexOf('});', src.indexOf("onUiRequest('doc_show'")) + 3;
  assert.ok(a >= 0 && b > a, 'doc/view/index.js 里找不到文档面板请求的登记段');
  const handlers = {};
  const ctx = {
    // 壳桥桩与 core/shell.js 同义：`get raw()` 返回 window.fcShell || null
    // （html2pdf-shell.test.mjs 的三端契约用例钉着真实实现就是这个写法）
    window: win,
    shell: { get raw() { return win.fcShell || null; } },
    onUiRequest: (name, fn) => { handlers[name] = fn; },
    console: { warn() {} },
  };
  // 处理者里的 DocView 是模块顶层的常量对象（分屏方法是异步补进来的）；
  // 桩里无条件定义这个名字，否则引用它会 ReferenceError
  ctx.DocView = win.DocView;
  vm.createContext(ctx);
  vm.runInContext(src.slice(a, b) + '\nthis.__replay = _replayDocReqs; this.__pending = _pendingReqs;', ctx);
  assert.deepEqual(Object.keys(handlers).sort(), ['doc_open', 'doc_show']);
  return Object.assign(handlers, { replay: ctx.__replay, pending: ctx.__pending });
}

/** 壳桥、DocView 给不给——副本页面的特征是「有 DocView、没有 fcShell」。 */
function handlersWith(fcShell, DocView) {
  const win = {};
  if (fcShell) win.fcShell = fcShell;
  return docHandlers(Object.assign(win, { DocView }));
}

test('doc_open / doc_show：带壳的主界面才处理', () => {
  // 用真的方法名，经 DocView 转调，确认分发到的是对的那个入口
  const got = [];
  const h = docHandlers({
    fcShell: { winCtl() {} },
    DocView: {
      onOpenRequest: (item) => got.push(['open', item]),
      onShowRequest: (item) => got.push(['show', item]),
    },
  });
  const open = { req_id: 'r1', action: 'doc_open', path: 'D:/a.docx' };
  const show = { req_id: 'r2', action: 'doc_show', path: 'D:/a.docx', targets: [] };
  h.doc_open(open);
  h.doc_show(show);
  assert.equal(got.length, 2);
  assert.equal(got[0][0], 'open');
  assert.equal(got[0][1], open);          // 原样把整帧交给它（req_id 要带回后端）
  assert.equal(got[1][0], 'show');
  assert.equal(got[1][1], show);
  assert.equal(h.pending.length, 0, '方法齐全时不该有东西排队');
});

test('doc_open / doc_show：没有壳桥的页面不碰（AI 浏览器 / 网页标签里的副本）', () => {
  // 副本里 DocView 也在（它是完整的工具界面），只是没有 fcShell——以前就是它
  // 把同一条 doc_open 又处理了一遍
  const touched = [];
  const h = handlersWith(false, {
    onOpenRequest: (item) => touched.push(['open', item]),
    onShowRequest: (item) => touched.push(['show', item]),
  });
  h.doc_open({ req_id: 'r1', action: 'doc_open', path: 'D:/a.docx' });
  h.doc_show({ req_id: 'r2', action: 'doc_show', path: 'D:/a.docx', targets: [] });
  assert.equal(touched.length, 0, '没有 fcShell 的页面处理了文档面板的请求：' + JSON_OUT(touched));
  assert.equal(h.pending.length, 0, '没有 fcShell 的页面不该把请求排进队（分屏模块补齐后就会被它处理）');
});

test('doc_open / doc_show：没有 req_id 的帧不调、不排队', () => {
  const boom = { onOpenRequest: () => { throw new Error('不该被调'); },
                 onShowRequest: () => { throw new Error('不该被调'); } };
  const h = handlersWith({ winCtl() {} }, boom);
  assert.doesNotThrow(() => {
    h.doc_open({ action: 'doc_open', path: 'D:/a.docx' });
    h.doc_show({ action: 'doc_show', path: 'D:/a.docx' });
  });
  assert.equal(h.pending.length, 0);
});

test('doc_open / doc_show：分屏方法还没补上时排队，补齐后按到达顺序重放', () => {
  // 壳在、分屏模块还在加载（DocView 对象在、方法还不是函数）。
  // 2026-12-03 对抗审计 C：原来是直接丢——丢一次，后端 wait_for 白等满 15 秒超时，
  // 前端不留痕迹。窗口是毫秒级的（页面刚连上 SSE、harness-pane.js 还没求值完）
  const got = [];
  const DocView = {};                      // 方法还没补上
  const h = handlersWith({ winCtl() {} }, DocView);
  const first = { req_id: 'r1', action: 'doc_open', path: 'D:/a.docx' };
  const second = { req_id: 'r2', action: 'doc_show', path: 'D:/a.docx', targets: [] };
  assert.doesNotThrow(() => { h.doc_open(first); h.doc_show(second); });
  assert.equal(got.length, 0, '方法没补上时不该调');
  assert.equal(h.pending.length, 2, '补齐前到达的请求被丢了（没排队）');
  // 分屏模块补齐（import('./harness-pane.js') 的 .then 里补方法后调 _replayDocReqs）
  DocView.onOpenRequest = (item) => got.push(['open', item]);
  DocView.onShowRequest = (item) => got.push(['show', item]);
  h.replay();
  assert.deepEqual(got.map((g) => [g[0], g[1].req_id]), [['open', 'r1'], ['show', 'r2']]);
  assert.equal(got[0][1], first);          // 原样把整帧交给它（req_id 要带回后端）
  assert.equal(h.pending.length, 0, '重放后队列要清空');
  h.replay();                              // 再重放一次什么都不做
  assert.equal(got.length, 2);
});

test('doc_open / doc_show：重放时一条抛错不拖累后面的', () => {
  const got = [];
  const DocView = {};
  const h = handlersWith({ winCtl() {} }, DocView);
  h.doc_open({ req_id: 'r1', action: 'doc_open' });
  h.doc_show({ req_id: 'r2', action: 'doc_show' });
  DocView.onOpenRequest = () => { throw new Error('面板没能打开'); };
  DocView.onShowRequest = (item) => got.push(item);
  assert.doesNotThrow(() => h.replay());
  assert.deepEqual(got.map((g) => g.req_id), ['r2']);
  assert.equal(h.pending.length, 0);
});

test('doc_open / doc_show：处理者的判据里确实有壳桥与 req_id，分屏模块加载失败时丢弃队列', () => {
  const src = read('web/js/doc/view/index.js');
  const seg = src.slice(src.indexOf("onUiRequest('doc_open'"));
  assert.ok(seg.includes("if (it.req_id && shell.raw) _relayDocReq('onOpenRequest', it);"),
            '判据里丢了壳桥 / req_id');
  assert.ok(seg.includes("if (it.req_id && shell.raw) _relayDocReq('onShowRequest', it);"),
            'doc_show 的判据里丢了壳桥 / req_id');
  // 壳桥的 raw 读的就是 preload 注入的 window.fcShell（副本页面没有它）
  assert.ok(read('web/js/core/shell.js').includes('const raw = () => window.fcShell || null;'));
  // 旧的写法不许回来（只看 DocView、不看壳——副本页面会重复处理）
  assert.equal(/if \((window\.)?DocView\) /.test(seg), false);
  // 排队的两头接线：分屏模块补齐后重放；加载失败则丢弃
  const thenAt = src.indexOf("import('./harness-pane.js').then((pane) => {");
  const catchAt = src.indexOf('}).catch((e) => {', thenAt);
  assert.ok(thenAt >= 0 && catchAt > thenAt, '找不到分屏模块的动态 import');
  const thenBody = src.slice(thenAt, catchAt), catchBody = src.slice(catchAt, src.indexOf('});', catchAt));
  assert.ok(thenBody.includes('_replayDocReqs();'), '分屏模块补齐后没有重放排队的请求');
  assert.match(thenBody, /_subDocSetActive = pane\.setActiveDoc;\s*(\/\/[^\n]*\n\s*)*_replayDocReqs\(\);/,
    '重放必须排在全部方法补齐之后');
  assert.ok(catchBody.includes('_pendingReqs.length = 0;'), '分屏模块加载失败时排队的请求没人处理了，要丢弃');
});

// ---------------------------------------------------------------------
// core/sense.js：指令总线的分派（与原 sense.js 的 if 链逐条等价）
//
//   · 带 kind 的帧才是指令；无 kind 的帧（哪怕带 action 键）是输出汇总，进感知流；
//   · kind === 'ui_action' 的帧按 action 查表；
//   · 再按 kind 查表（下载中心用 kind='download'）；
//   · 带 req_id 的帧按 action 查请求类指令（文档服务的信封 kind 曾被子载荷
//     覆盖成文档类型名）；
//   · 有 kind 但无人处理不进感知流。
//
// 2026-12-03 对抗审计 C：第一版是「带 action 先查表、不看 kind」，比原来宽，
// 下面的用例钉住原口径。
// ---------------------------------------------------------------------

function bus() {
  const src = read('web/js/core/sense.js');
  const a = src.indexOf('const _actions = new Map();');
  const d = src.indexOf('function dispatch(item) {');
  const e = src.indexOf('\n}\n', d);
  const u = src.indexOf('function dispatchUi(req) {');
  const uEnd = src.indexOf('\n}\n', u);
  assert.ok(a >= 0 && d > a && e > d && u > a && uEnd > u, 'core/sense.js 里找不到分派函数 / 登记表');
  const state = src.slice(a, src.indexOf('\n', src.indexOf('let senseState')) + 1);
  const r = src.indexOf('function onUiAction(action, fn)');          // 三个登记函数
  const rEnd = src.indexOf('\n', src.indexOf('function onSenseLine'));
  assert.ok(r >= 0 && rEnd > r, 'core/sense.js 里找不到登记函数');
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(state + src.slice(r, rEnd + 1) + src.slice(d, e + 3) + src.slice(u, uEnd + 3)
    + '\nthis.__d = dispatch; this.__u = dispatchUi; this.__a = onUiAction; this.__q = onUiRequest; this.__k = onStreamKind;'
    + '\nthis.__t = [_actions, _requests, _kinds, _senseSubs, senseState];', ctx);
  return { dispatch: ctx.__d, send: ctx.__u, reg: { action: ctx.__a, request: ctx.__q, kind: ctx.__k },
           actions: ctx.__t[0], requests: ctx.__t[1],
           kinds: ctx.__t[2], subs: ctx.__t[3], state: ctx.__t[4] };
}

test('总线：ui_action 帧按 action 查表，处理后不进感知流', () => {
  const b = bus();
  const got = [];
  b.actions.set('open_file', (it) => got.push(it));
  b.requests.set('open_file', () => { throw new Error('ui_action 帧不该走请求表'); });
  const frame = { kind: 'ui_action', action: 'open_file', path: 'a.py' };
  b.dispatch(frame);
  assert.deepEqual(got, [frame]);
  assert.equal(b.state.lines.length, 0, '被 action 表处理的帧不该进感知流');
});

test('总线：请求类帧要带 req_id；kind 被子载荷覆盖成文档类型名也处理', () => {
  const b = bus();
  const got = [];
  b.requests.set('doc_open', (it) => got.push(it));
  const covered = { req_id: 'r1', kind: 'docx', action: 'doc_open', path: 'a' };   // kind 被覆盖
  const normal = { req_id: 'r2', kind: 'ui_action', action: 'doc_open', path: 'b' };
  b.dispatch(covered);
  b.dispatch(normal);
  assert.deepEqual(got, [covered, normal]);
  assert.equal(b.state.lines.length, 0);
  b.dispatch({ kind: 'ui_action', action: 'doc_open', path: 'c' });                // 没有 req_id
  assert.equal(got.length, 2, '没有 req_id 的帧不是请求');
});

test('总线：没有 action 处理者时按 kind 查（下载中心）', () => {
  const b = bus();
  const got = [];
  b.kinds.set('download', (it) => got.push(it));
  const frame = { kind: 'download', state: 'progressing' };
  b.dispatch(frame);
  assert.deepEqual(got, [frame]);
  assert.equal(b.state.lines.length, 0);
});

test('下载帧端到端：net/downloads.js 的登记行 + 真总线 → 下载中心的 onEvent 被调', () => {
  // 2026-12-03 对抗审计 D（M19）：把那一行 onStreamKind('download', …) 删掉或改成
  // 空处理者，原来只有一条字符串断言会红。登记行从**真实源码**里切出来、配**真实**
  // 总线的登记函数执行——删了 / 改名了 / 登记成了别的 kind，这里当场红
  const src = read('web/js/net/downloads.js');
  const m = src.match(/^onStreamKind\('download',[^\n]*\n/m);
  assert.ok(m, "net/downloads.js 里找不到 onStreamKind('download', …) 的登记——后端推的下载帧没人接");
  const frame = { kind: 'download', event: 'progress', id: 'd1', received: 10, total: 100 };
  const got = [];
  const b = bus();
  const ctx = { onStreamKind: b.reg.kind, DL: { onEvent: (it) => got.push(it) } };
  vm.createContext(ctx);
  vm.runInContext(m[0], ctx);
  assert.deepEqual([...b.kinds.keys()], ['download']);
  b.dispatch(frame);
  assert.deepEqual(got, [frame], '下载帧没有到达下载中心的 onEvent');
  assert.equal(b.state.lines.length, 0, '下载帧是指令，不进感知流');
  // 面板模块没加载出来（DL 为空）时跳过，不抛
  const b2 = bus();
  const ctx2 = { onStreamKind: b2.reg.kind, DL: null };
  vm.createContext(ctx2);
  vm.runInContext(m[0], ctx2);
  assert.deepEqual([...b2.kinds.keys()], ['download']);
  assert.doesNotThrow(() => b2.dispatch(frame));
});

test('总线：无 kind 的帧即使带 action 键也是输出汇总——进感知流、不派发', () => {
  // 2026-12-03 对抗审计 C 实测：第一版把 {action:'open_diff'} 派发去读了文件。
  // 原 if 链是 `if (item.kind) { …指令分支… return; }`，无 kind 的帧直接落感知流
  const b = bus();
  const called = [];
  b.actions.set('open_diff', () => called.push('open_diff'));
  b.actions.set('open_file', () => called.push('open_file'));
  b.requests.set('doc_open', () => called.push('doc_open'));
  b.requests.set('html2pdf', () => called.push('html2pdf'));
  const seen = [];
  b.subs.push((it) => seen.push(it));
  b.dispatch({ action: 'open_diff', a: 'x', b: 'y' });
  b.dispatch({ req_id: 'r1', action: 'doc_open', path: 'a' });
  b.dispatch({ req_id: 'r2', action: 'html2pdf', method: 'init' });
  assert.deepEqual(called, [], '无 kind 的帧被派发了：' + JSON_OUT(called));
  assert.equal(seen.length, 3);
  assert.equal(b.state.lines.length, 3);
});

test('总线：kind 不是 ui_action 的帧不按 action 派发（下载帧带着同名 action 键走下载处理者）', () => {
  const b = bus();
  const called = [];
  b.actions.set('open_diff', () => called.push('open_diff'));
  b.kinds.set('download', (it) => called.push(['download', it]));
  const frame = { kind: 'download', action: 'open_diff', a: 'x', b: 'y' };
  b.dispatch(frame);
  assert.deepEqual(called, [['download', frame]]);
  // 对照：同样的帧换成 ui_action 信封就走 action 表
  b.dispatch({ kind: 'ui_action', action: 'open_diff', a: 'x', b: 'y' });
  assert.equal(called.length, 2);
  assert.equal(called[1], 'open_diff');
});

test('总线：有 kind 但无人处理的帧不进感知流；无 kind 的帧进感知流并通知订阅者', () => {
  const b = bus();
  const seen = [];
  b.subs.push((it) => seen.push(it));
  b.dispatch({ kind: 'screen', text: 'x' });                 // screen / screenctl 帧
  b.dispatch({ kind: 'ui_action', action: 'nobody_registered' });
  assert.equal(b.state.lines.length, 0);
  assert.equal(seen.length, 0);
  const line = { ts: 1, text: 'hello', port: 'COM3' };
  b.dispatch(line);
  b.dispatch({ type: 'hello' });                              // 握手帧吃掉
  // senseState 是 vm 上下文里创建的（数组原型不同 realm），展开后再比
  assert.deepEqual([...b.state.lines], [line]);
  assert.deepEqual(seen, [line]);
});

test('总线：感知流只留最近 200 行', () => {
  const b = bus();
  for (let i = 0; i < 205; i++) b.dispatch({ text: String(i) });
  assert.equal(b.state.lines.length, 200);
  assert.equal(b.state.lines[0].text, '5');
});

test('总线：前端自己发的请求补上 ui_action 信封，走与后端指令同一个 dispatch', () => {
  // 资源面板 / 对话域的 dispatchUi({ action: 'open_settings', section })：不带 kind。
  // 总线要求「带 kind 才是指令」之后，内部请求得自己带上信封，否则永远到不了设置页
  const b = bus();
  const got = [];
  b.actions.set('open_settings', (it) => got.push(it));
  const req = { action: 'open_settings', section: 'resources' };
  b.send(req);
  // 收到的对象是 vm 上下文里 Object.assign 出来的（原型不同 realm），逐字段比
  assert.equal(got.length, 1);
  assert.equal(JSON.stringify(got[0]), JSON.stringify({ kind: 'ui_action', action: 'open_settings', section: 'resources' }));
  assert.equal(req.kind, undefined, '不许改写调用方的对象');
  assert.equal(b.state.lines.length, 0);
});

// ---------------------------------------------------------------------
// harness-pane.js：onOpenRequest 对缓存命中的打开
// ---------------------------------------------------------------------

/** 切出 onOpenRequest，依赖（agentOpen / _report / _documentOf …）换成记录桩。 */
function onOpen() {
  const src = read('web/js/doc/view/harness-pane.js');
  const a = src.indexOf('export async function onOpenRequest(req) {');
  assert.ok(a >= 0, 'harness-pane.js 里找不到 onOpenRequest');
  const body = src.slice(a, src.indexOf('\n}\n', a) + 3).replace('export ', '');
  const calls = { open: [], report: [], warn: [] };
  const state = { fail: false };
  const inst = () => ({
    ready: Promise.resolve(),
    path: 'D:/a.docx', kind: 'docx',
    info: { units: [{ at: 'p:1', text: '正文' }] },
    container: null,
  });
  const ctx = {
    console: { warn: (...xs) => calls.warn.push(xs.map(String).join(' ')) },
    // 与 onOpenFull 同款：判据 `req.sid && req.sid !== sid()` 的两半都有桩——不带 sid 的
    // 请求靠短路才不调 sid()，把判据改写一下就会 ReferenceError
    sid: () => 'S-now',
    _bySid: {},
    agentOpen: async (reqId, p, at) => {
      calls.open.push([reqId, p, at]);
      if (state.fail) throw new Error('面板没能打开');
      return inst();
    },
    _silentEnsure: async () => { throw new Error('不该走静默路径'); },
    _report: async (route, body) => { calls.report.push([route, body]); },
    _documentOf: (i) => ({ path: i.path, kind: i.kind, units: i.info.units }),
  };
  vm.createContext(ctx);
  vm.runInContext(body, ctx);
  return {
    calls, state,
    run: (req) => { ctx.__req = req; return vm.runInContext('onOpenRequest(__req)', ctx); },
  };
}

test('onOpenRequest：缓存命中的打开只打开、不回传', async () => {
  const h = onOpen();
  await h.run({ req_id: 'push-1', path: 'D:/a.docx', at: 'p:3', cached: true });
  assert.equal(h.calls.open.length, 1);
  assert.equal(h.calls.open[0][0], 'push-1');       // req_id 照旧带给 agentOpen（会话恢复要记）
  assert.equal(h.calls.open[0][1], 'D:/a.docx');
  assert.equal(h.calls.open[0][2], 'p:3');          // 定位照旧
  assert.equal(h.calls.report.length, 0, '缓存命中的打开回传了：' + JSON_OUT(h.calls.report));
  assert.equal(h.calls.warn.length, 0);
});

test('onOpenRequest：缓存命中的打开失败了也不回传，留一条 warn', async () => {
  const h = onOpen();
  h.state.fail = true;
  await h.run({ req_id: 'push-1', path: 'D:/a.docx', cached: true });
  assert.equal(h.calls.report.length, 0);
  assert.equal(h.calls.warn.length, 1);
  assert.match(h.calls.warn[0], /没能打开/);
});

test('onOpenRequest：有人等的打开照常回传（对照）', async () => {
  const h = onOpen();
  await h.run({ req_id: 'wait-1', path: 'D:/a.docx', at: 'p:1' });
  assert.equal(h.calls.open.length, 1);
  assert.equal(h.calls.report.length, 1, '有人等的打开必须回传');
  const [route, body] = h.calls.report[0];
  assert.equal(route, 'report_open');
  assert.equal(body.req_id, 'wait-1');
  assert.equal(body.ok, true);
  assert.equal(body.document.units.length, 1);
});

test('onOpenRequest：有人等的打开失败了，回传失败（既有行为不回归）', async () => {
  const h = onOpen();
  h.state.fail = true;
  await h.run({ req_id: 'wait-1', path: 'D:/a.docx' });
  assert.equal(h.calls.report.length, 1);
  assert.equal(h.calls.report[0][1].ok, false);
  assert.equal(h.calls.report[0][1].code, 'open_failed');
  assert.equal(h.calls.report[0][1].req_id, 'wait-1');
});

// ---------------------------------------------------------------------
// win-controls.js：没有窗控桥的页面不发旧窗控路由的请求
// ---------------------------------------------------------------------

/** 从 init() 里切出一个嵌套函数（按名字），单独执行。 */
function cutNested(name) {
  const src = read('web/js/core/win-controls.js');
  const a = src.indexOf('function ' + name + '(');
  assert.ok(a >= 0, 'win-controls.js 里找不到 ' + name);
  // 嵌套函数的右花括号缩进 4 格
  const close = src.indexOf('\n    }\n', a);
  assert.ok(close > a, name + ' 没有按预期收尾');
  return src.slice(a, close + '\n    }'.length + 1);
}

function winCtlFn(name, legacyWinCtl) {
  const body = cutNested(name);
  const calls = [];
  const ctx = {
    _legacyWinCtl: legacyWinCtl, _lastBg: '',
    _apply: () => calls.push(['apply']),
    document: { querySelector: () => ({}) },
    getComputedStyle: () => ({ backgroundColor: 'rgb(10, 20, 30)' }),
    fetch: async (url) => { calls.push(['fetch', url]); return { ok: true, json: async () => ({ ok: true }) }; },
  };
  vm.createContext(ctx);
  vm.runInContext(body + '\n__fn = ' + name + ';', ctx);
  // fetch 的回调（.then 链）要等微任务跑完才看得到：调用后让出一拍再断言
  const run = async () => {
    vm.runInContext('__fn()', ctx);
    await new Promise((r) => setImmediate(r));
  };
  return { run, calls };
}

test('win-controls：没有窗控桥的页面，背景上报与窗态拉取都不发请求', async () => {
  const bg = winCtlFn('_syncBg', false);
  await bg.run();
  const st = winCtlFn('_pullState', false);
  await st.run();
  assert.equal(bg.calls.length, 0, JSON_OUT(bg.calls));
  assert.equal(st.calls.length, 0, JSON_OUT(st.calls));
});

test('win-controls：旧 pywebview 形态下照发（对照，证明上一条测得到）', async () => {
  const bg = winCtlFn('_syncBg', true);
  await bg.run();
  assert.deepEqual(bg.calls, [['fetch', '/api/window/bg']]);
  const st = winCtlFn('_pullState', true);
  await st.run();
  assert.deepEqual(st.calls, [['fetch', '/api/window/state'], ['apply']]);
});

test('win-controls：三个发送点都归 _legacyWinCtl 管，判据是「没有壳桥、但有 pywebview 桥」', () => {
  const src = read('web/js/core/win-controls.js');
  assert.ok(src.includes('var _legacyWinCtl = !fcShell && !!window.pywebview;'));
  assert.match(cutNested('_syncBg'), /^\s*function _syncBg\(\) \{\n\s*if \(!_legacyWinCtl\) return;/);
  assert.match(cutNested('_pullState'), /^\s*function _pullState\(\) \{\n\s*if \(!_legacyWinCtl\) return;/);
  // 初态兜底：壳走 IPC，旧形态才拉 /api/window/state，别的什么都不做
  assert.ok(src.includes('} else if (_legacyWinCtl) {'), '初态兜底的 else 分支没有受 _legacyWinCtl 保护');
  assert.equal(src.includes('} else {\n      try {\n        fetch(\'/api/window/state\')'), false);
  // 壳形态下早退靠的是 fcShell，这一点没变
  assert.ok(src.includes('var _HG_HEADLESS = !!fcShell;'));
  assert.equal((src.match(/fetch\('\/api\/window\/state'\)/g) || []).length, 2);
  assert.equal((src.match(/fetch\('\/api\/window\/bg'/g) || []).length, 1);
});

// ---------------------------------------------------------------------
// 文档面板 × 文档监视（「边做边看」）：改了版要重载；别的会话的自动打开不动面板
//
// harness-pane.js 的 ensureTab 对同一路径**只复用**已装好的实例。文档监视在 AI 每次
// 落盘后都推一次 doc_open，后端在请求里带上它认定的版本号（revision = `大小:修改时间
// 毫秒`）与发起它的会话号（sid）。不带 revision 的是 AI 主动 open_document，行为不变。
// 两处实现都从真实源码里切出来执行。
// ---------------------------------------------------------------------

/** 切出 core.js 实例上的 _matchesRevision / syncTo，做成一个对象（类方法简写可以直接
 *  放进对象字面量）。_autoReload 换成记录桩：重载后实例的版本就是传给它的那一版。 */
function syncToInst(over) {
  const src = read('web/js/doc/view/core.js');
  const cut = (sig) => {
    const a = src.indexOf('  ' + sig);
    assert.ok(a >= 0, 'core.js 里找不到 ' + sig);
    const b = src.indexOf('\n  }\n', a);
    assert.ok(b > a, sig + ' 没有按预期收尾');
    return src.slice(a, b + '\n  }'.length + 1);
  };
  const calls = { reload: [] };
  const ctx = { setTimeout: (fn, ms) => setTimeout(fn, ms) };
  vm.createContext(ctx);
  vm.runInContext('this.__i = ({\n' + cut('_matchesRevision(rev) {') + ',\n'
    + cut('async syncTo(rev) {') + '\n});', ctx);
  Object.assign(ctx.__i, {
    _destroyed: false, _reloadingNow: false,
    info: { revision: '10:1000', bytes: 10, units: [] },
    _autoReload: async (rev) => {                         // this 就是这个对象
      calls.reload.push(rev);
      Object.assign(ctx.__i.info, { revision: rev, bytes: Number(rev.split(':')[0]) });
    },
  }, over || {});
  return { i: ctx.__i, calls, ctx };
}

test('syncTo：面板里已是这一版 → 不重载；版本不同 → 重载一次', async () => {
  const s = syncToInst();
  assert.equal(await s.i.syncTo('10:1000'), false);
  assert.deepEqual(s.calls.reload, []);
  assert.equal(await s.i.syncTo('12:2000'), true);        // 文件改过了（大小与时间都变了）
  assert.deepEqual(s.calls.reload, ['12:2000']);
  assert.equal(s.i.info.revision, '12:2000');             // 实例已带到那一版
  assert.equal(await s.i.syncTo('12:2000'), false);       // 再来同一版：不动
  assert.equal(s.calls.reload.length, 1);
});

test('syncTo：版本号对得上、但取到的字节数对不上 → 照样重载', async () => {
  // 装载途中文件又被改过：_load 先取字节、后取版本号，记下的是改完之后的版本号、
  // 内容是改完之前的——只比版本号看不出来
  const s = syncToInst({ info: { revision: '20:3000', bytes: 18, units: [] } });
  assert.equal(s.i._matchesRevision('20:3000'), false);
  assert.equal(await s.i.syncTo('20:3000'), true);
  assert.deepEqual(s.calls.reload, ['20:3000']);
});

test('syncTo：空文件（0 字节）——同一版不重载', async () => {
  // 版本号是 `大小:修改时间`，空文件的那一版以「0:」开头，实例取到的字节数是 0。原先
  // `bytes || ''` 把 0 当成「没取到」，两边永远对不上：空文件每次被推都白重载一遍
  const s = syncToInst({ info: { revision: '0:1000', bytes: 0, units: [] } });
  assert.equal(s.i._matchesRevision('0:1000'), true);
  assert.equal(await s.i.syncTo('0:1000'), false);
  assert.deepEqual(s.calls.reload, []);
  // 对照：取到的不是 0 个字节、或者根本没取到字节数——「0:」这一版仍判不是
  assert.equal(syncToInst({ info: { revision: '0:1000', bytes: 3, units: [] } }).i._matchesRevision('0:1000'), false);
  assert.equal(syncToInst({ info: { revision: '0:1000', units: [] } }).i._matchesRevision('0:1000'), false);
});

test('syncTo：轮询触发的重载正在路上 → 等它落地再判断，不两路同时重载', async () => {
  const s = syncToInst({ _reloadingNow: true });
  const realTimer = setTimeout;
  let ticks = 0;
  s.ctx.setTimeout = (fn, ms) => realTimer(() => {        // 第二拍时那一轮重载落地，实例已是这一版
    ticks += 1;
    if (ticks === 2) { s.i._reloadingNow = false; Object.assign(s.i.info, { revision: '12:2000', bytes: 12 }); }
    fn();
  }, 0);
  assert.equal(await s.i.syncTo('12:2000'), false);
  assert.equal(ticks, 2);
  assert.deepEqual(s.calls.reload, []);                   // 那一轮已经把它带到了这一版
});

test('syncTo：实例已销毁、或后端没给版本号 → 什么都不做', async () => {
  const gone = syncToInst({ _destroyed: true });
  assert.equal(await gone.i.syncTo('12:2000'), false);
  assert.deepEqual(gone.calls.reload, []);
  const s = syncToInst();
  assert.equal(await s.i.syncTo(''), false);              // 旧后端 / 不带的请求：不碰面板
  assert.equal(await s.i.syncTo(undefined), false);
  assert.deepEqual(s.calls.reload, []);
});

/** 切出 onOpenRequest；当前会话号、按会话的记录表、打开 / 静默解析 / 回传都是记录桩。 */
function onOpenFull(opts) {
  opts = opts || {};
  const src = read('web/js/doc/view/harness-pane.js');
  const a = src.indexOf('export async function onOpenRequest(req) {');
  assert.ok(a >= 0, 'harness-pane.js 里找不到 onOpenRequest');
  const body = src.slice(a, src.indexOf('\n}\n', a) + 3).replace('export ', '');
  const calls = { open: [], report: [], sync: [], silent: [], destroyed: 0 };
  const makeInst = (rev, bytes) => {
    const inst = {
      ready: Promise.resolve(), path: 'D:/a.docx', kind: 'docx', container: null,
      info: { revision: rev, bytes, units: [{ at: 'p:1', text: rev }] },
      syncTo: async (r) => { calls.sync.push(r); inst.info = { revision: r, bytes: Number(r.split(':')[0]), units: [{ at: 'p:1', text: r }] }; return true; },
      destroy: () => { calls.destroyed += 1; },
    };
    return inst;
  };
  const shown = makeInst('10:1000', 10);                  // 面板里当前装着的那一份（旧版）
  const ctx = {
    console: { warn() {} },
    sid: () => (opts.current || 'S-now'),
    _bySid: {},
    agentOpen: async (reqId, p, at) => { calls.open.push([reqId, p, at]); return shown; },
    _silentEnsure: async (p) => {
      calls.silent.push(p);
      if (opts.silentFails) throw new Error('解析失败');
      const d = makeInst('12:2000', 12);                  // 新装的后台实例：就是磁盘上那一版
      d.container = { getAttribute: () => '1' };          // data-dv-detached
      return d;
    },
    _report: async (route, body) => { calls.report.push([route, body]); },
    _documentOf: (i) => ({ path: i.path, kind: i.kind, revision: i.info.revision, units: i.info.units }),
  };
  vm.createContext(ctx);
  vm.runInContext(body, ctx);
  return {
    calls, ctx, shown,
    run: (req) => { ctx.__req = req; return vm.runInContext('onOpenRequest(__req)', ctx); },
  };
}

test('onOpenRequest：文件改过了 → 先把面板里那份重载到后端认定的版本，再回传', async () => {
  const h = onOpenFull();
  await h.run({ req_id: 'w1', path: 'D:/a.docx', revision: '12:2000' });
  assert.equal(h.calls.open.length, 1);                   // ensureTab 的复用分支：拿回的是已装好的旧实例
  assert.deepEqual(h.calls.sync, ['12:2000']);            // 没有这一步，面板停在旧版、回传的也是旧内容
  const [route, body] = h.calls.report[0];
  assert.equal(route, 'report_open');
  assert.equal(body.document.revision, '12:2000');        // 回传的是重载之后的：后端拿它建索引
  assert.equal(body.silent, false);
  assert.equal(body.sid, 'S-now');                        // 这一份记在当前会话名下：视图状态跟着写
});

test('onOpenRequest：装载期间用户切了会话——回传带的还是发起时的那个会话号', async () => {
  // 回传会覆写视图状态（路径与会话号一起写）。装载要等一会儿，其间切了会话的话，回传
  // 那一刻才读就会读到新会话：这份文档被记到新会话名下，而新会话的面板里并没有它——
  // 新会话自己再打开同一份就被判成「面板里已经是这一份」而不推（2026-12-07 审计）
  const opts = {};
  const h = onOpenFull(opts);
  const pending = h.run({ req_id: 'w1', path: 'D:/a.docx', revision: '12:2000' });
  opts.current = 'S-other';                 // 装载途中切走了
  await pending;
  assert.equal(h.calls.report.length, 1);
  assert.equal(h.calls.report[0][1].sid, 'S-now', '记到了切换之后的会话名下');
  assert.equal(h.calls.open.length, 1);     // 判「是不是别的会话的」也用发起时那一个：照常走当前面板
  assert.deepEqual(h.ctx._bySid, {});       // 没被当成别的会话的请求记档
});

test('onOpenRequest：不带版本号的请求不碰实例（AI 主动 open_document，行为不变）', async () => {
  const h = onOpenFull();
  await h.run({ req_id: 'w1', path: 'D:/a.docx' });
  assert.equal(h.calls.open.length, 1);
  assert.deepEqual(h.calls.sync, []);
  assert.equal(h.calls.report[0][1].document.revision, '10:1000');
});

test('onOpenRequest：静默取内容的不动面板，回传带 silent', async () => {
  const h = onOpenFull();
  await h.run({ req_id: 'w1', path: 'D:/a.docx', silent: true, revision: '12:2000' });
  assert.deepEqual(h.calls.open, []);                     // 没走当前会话的 AI 标签
  assert.deepEqual(h.calls.silent, ['D:/a.docx']);
  assert.equal(h.calls.report[0][1].silent, true);
  assert.equal(h.calls.report[0][1].document.revision, '12:2000');
  assert.equal(h.calls.destroyed, 1);                     // 后台实例用完销毁
});

test('onOpenRequest：别的会话的自动打开——当前面板不动，只记到那个会话名下', async () => {
  // doc_open 是广播。后台会话、机器人会话落了文件，原来一律装进**当前会话**的 AI 文档
  // 标签：用户正看着的这一页被顶掉，切到那个会话时反倒什么都没留下
  const h = onOpenFull();
  await h.run({ req_id: 'w9', path: 'D:/b.pptx', sid: 'S-bg', at: 'slide-2', revision: '40:4000' });
  assert.deepEqual(h.calls.open, []);                     // 当前会话的面板没动
  assert.deepEqual(h.calls.silent, ['D:/b.pptx']);        // 内容用后台实例解析
  assert.deepEqual(JSON.parse(JSON.stringify(h.ctx._bySid)), {
    'S-bg': { agent: { path: 'D:/b.pptx', at: 'slide-2', reqId: 'w9' }, user: [], activeTid: '' },
  });
  const [route, body] = h.calls.report[0];                // 后端在等它建索引：照常回传
  assert.equal(route, 'report_open');
  assert.equal(body.ok, true);
  assert.equal(body.silent, true, '别的会话的打开不该改当前会话的视图状态');
  assert.equal(h.calls.destroyed, 1);
  assert.equal(h.shown.info.revision, '10:1000');         // 当前面板里那份没被碰
});

test('onOpenRequest：别的会话的缓存命中——只记档，不回传、不动面板', async () => {
  const h = onOpenFull();
  await h.run({ req_id: 'push', path: 'D:/b.pptx', sid: 'S-bg', cached: true, revision: '40:4000' });
  assert.deepEqual(h.calls.open, []);
  assert.deepEqual(h.calls.silent, []);                   // 索引里已有，不必解析
  assert.equal(h.calls.report.length, 0);                 // 没人等
  assert.equal(h.ctx._bySid['S-bg'].agent.path, 'D:/b.pptx');
});

test('onOpenRequest：别的会话的后台解析失败——回传失败（带 silent），当前面板照旧', async () => {
  const h = onOpenFull({ silentFails: true });
  await h.run({ req_id: 'w9', path: 'D:/broken.pptx', sid: 'S-bg' });
  assert.deepEqual(h.calls.open, []);
  assert.equal(h.calls.report.length, 1);
  assert.equal(h.calls.report[0][1].ok, false);
  assert.equal(h.calls.report[0][1].silent, true);
  assert.equal(h.ctx._bySid['S-bg'].agent.path, 'D:/broken.pptx');
});

test('onOpenRequest：sid 就是当前会话——与不带 sid 时一样走当前面板', async () => {
  const h = onOpenFull({ current: 'S-now' });
  await h.run({ req_id: 'w1', path: 'D:/a.docx', sid: 'S-now' });
  assert.equal(h.calls.open.length, 1);
  assert.deepEqual(h.calls.silent, []);
  assert.equal(h.calls.report[0][1].silent, false);
});

test('onOpenRequest：缓存命中的打开也按版本号重载', async () => {
  // 缓存命中只说明索引是这一版；别处静默解析过一次，面板里的实例就落后了
  const h = onOpenFull();
  await h.run({ req_id: 'push-1', path: 'D:/a.docx', cached: true, revision: '12:2000' });
  assert.equal(h.calls.open.length, 1);
  assert.deepEqual(h.calls.sync, ['12:2000']);
  assert.equal(h.calls.report.length, 0);                 // 仍然只打开、不回传
});

// ---- 装配：上面切出来执行的那两个方法，在真实模块里必须挂在面板装载的那个类上 ----
//
// onOpenRequest 里写的是 `typeof inst.syncTo === 'function'`——名字不在实例上时它是
// **静默跳过**：面板不重载、回传的还是旧内容，而上面那几条照常绿（它们验的是切出来
// 的函数本身，不是「函数挂没挂对地方」）。所以单独钉住装配：方法是 DocInstance 类体的
// 直接成员；面板标签（harness-pane 的 mount）、后台解析（DocView.mountDetached）两条
// 装载路径装出来的都是 DocInstance。

function docInstanceClass(src) {
  const a = src.indexOf('class DocInstance {');
  assert.ok(a >= 0, 'core.js 里找不到 class DocInstance');
  const next = /^(?:class |export |function |async function |const |let )/m.exec(src.slice(a + 1));
  return next ? src.slice(a, a + 1 + next.index) : src.slice(a);
}

test('装配：syncTo / _matchesRevision 是 DocInstance 类体的直接成员', () => {
  const body = docInstanceClass(read('web/js/doc/view/core.js'));
  assert.ok(/^  _matchesRevision\(rev\) \{/m.test(body), 'DocInstance 的类体里没有方法 _matchesRevision(rev)——onOpenRequest 会静默跳过它');
  assert.ok(/^  async syncTo\(rev\) \{/m.test(body), 'DocInstance 的类体里没有方法 async syncTo(rev)——onOpenRequest 会静默跳过它');
});

test('装配：两条装载路径装出来的都是 DocInstance', () => {
  const core = read('web/js/doc/view/core.js');
  const a = core.indexOf('export async function mount(');
  const b = core.indexOf('/**\n * **后台解析一份文档**', a);
  assert.ok(a >= 0 && b > a, 'core.js 里找不到 mount / mountDetached 的分界');
  assert.match(core.slice(a, b), /return new DocInstance\(/);        // mount 是唯一 new 它的地方
  const d = core.indexOf('export function mountDetached(');
  assert.ok(d >= 0, 'core.js 里找不到 mountDetached');
  assert.match(core.slice(d, core.indexOf('class DocInstance {')), /return mount\(/);
  // 面板标签：harness-pane.js 静态导入的就是 core.js 的 mount，装进标签的实例是它的返回值
  const pane = read('web/js/doc/view/harness-pane.js');
  assert.match(pane, /import \{ mount \} from '\.\/core\.js';/);
  assert.match(pane, /const inst = await mount\(host, \{[^\n]*host: 'harness', session: sid \}\);/);
  // 对照（变异）：把类体里的名字改掉，上面第一条必须红
  const broken = docInstanceClass(core).replace(/^  async syncTo\(rev\) \{/m, '  async syncToX(rev) {');
  assert.notEqual(broken, docInstanceClass(core));
  assert.doesNotMatch(broken, /^  async syncTo\(rev\) \{/m);
});

test('装配：会话号真的交到了实例上、也真的跟着回传走', () => {
  // `_reportView` 里调的是 `this._sessionId()`——它不在实例上就是 TypeError，被外面的 try
  // 吞掉：视图状态从此不上报，后端那句「面板里已经是这一份」永远不成立，而切出来执行的
  // 那几条照常绿。harness-pane 交进去的 `session` 若换了名字，实例拿不到、上报的 sid 恒为
  // 空串：后台会话的打开又会被「不动」挡掉。所以钉住这一条线
  const core = read('web/js/doc/view/core.js');
  const body = docInstanceClass(core);
  assert.ok(/^  _sessionId\(\) \{/m.test(body), 'DocInstance 的类体里没有方法 _sessionId()');
  assert.match(body, /this\._session = typeof opts\.session === 'function' \? opts\.session : null;/);
  assert.match(core.slice(core.indexOf('export async function mount('), core.indexOf('class DocInstance {')),
    /return new DocInstance\(container, \{ \.\.\.opts, path, kind \}\)/);     // opts 原样交给构造函数
  const pane = read('web/js/doc/view/harness-pane.js');
  assert.match(pane, /const inst = await mount\(host, \{[^\n]*host: 'harness', session: sid \}\);/);
  // 成功回传打开结果（后端据此写视图状态）带的是**发起时**的会话：装载期间用户可能已经
  // 切走了（行为见下面「装载期间切了会话」那条）。三处要一起对：发起时读一次、判「别的
  // 会话」用它、回传也用它
  assert.match(pane, /const now = sid\(\);\n  const other = !!\(req\.sid && req\.sid !== now\);/);
  const i = pane.indexOf("await _report('report_open', {\n    req_id: reqId, ok: true, silent: quiet, document: docInfo,");
  assert.ok(i >= 0, 'harness-pane.js 里找不到成功回传 report_open 的那一段');
  assert.match(pane.slice(i, pane.indexOf('});', i)), /sid: now,/);
  // 手动打开（胶囊那一条）的回传也会覆写视图状态：同样带上会话号。不带的话它被清空，
  // 下一次防抖上报补回之前（约 800ms），后台会话打开同一份同一版会被判成「面板里已经
  // 是这一份」而不推（2026-12-07 审计）
  const m = pane.indexOf("req_id: '',   // 手动打开：没有等待方，只登记索引");
  assert.ok(m >= 0, 'harness-pane.js 里找不到手动打开的 report_open');
  assert.match(pane.slice(m, pane.indexOf('}).catch', m)), /sid: sid\(\),/);
  // 对照（变异）：把交进去的那个名字改掉，上面必须红
  const broken = pane.replace("host: 'harness', session: sid });", "host: 'harness', session: sidx });");
  assert.notEqual(broken, pane);
  assert.doesNotMatch(broken, /const inst = await mount\(host, \{[^\n]*host: 'harness', session: sid \}\);/);
  // 对照（变异）：回传改回「那一刻现读」、手动打开不带会话号，上面各自必须红
  const lateRead = pane.replace('\n    sid: now,', '\n    sid: sid(),');
  assert.notEqual(lateRead, pane);
  assert.doesNotMatch(lateRead.slice(i, lateRead.indexOf('});', i)), /\n    sid: now,/);
  const noSid = pane.replace(/\n          sid: sid\(\),\n          document: \{/, '\n          document: {');
  assert.notEqual(noSid, pane);
  assert.doesNotMatch(noSid.slice(m, noSid.indexOf('}).catch', m)), /sid: sid\(\),/);
});

// ---- 视图状态的上报：后端那份「面板正显示哪份、哪一版」全靠这两处攒出来 ----
//
// 文档监视的自动打开在主进程判「面板里已经是这一份且没变就不推」（doc_api 的 bridge
// op=open），依据就是它。两处曾让它过期（2026-12-04 对抗审计）：用户把 AI 文档标签关掉
// 后没有任何上报；后台解析用的离屏实例装载时也上报，把它标成一份面板里没打开的文档。
// 上报还带「面板当前属于哪个会话」：那句判定只对发起打开的那个会话成立——面板里这一份
// 是别的会话的，不算「它的面板里已经有了」。

/** 切出 core.js 实例上的一个方法，挂到对象字面量上；定时器与网络换成记录桩。 */
function coreMethod(sig) {
  const src = read('web/js/doc/view/core.js');
  const a = src.indexOf('  ' + sig);
  assert.ok(a >= 0, 'core.js 里找不到 ' + sig);
  assert.equal(src.indexOf('  ' + sig, a + 1), -1, sig + ' 在 core.js 里不止一处——切到哪个说不准');
  const b = src.indexOf('\n  }\n', a);
  assert.ok(b > a, sig + ' 没有按预期收尾');
  const calls = { fetch: [] };
  const ctx = {
    setTimeout: (fn) => { fn(); return 1; },       // 防抖立即到期
    clearTimeout() {},
    clearHighlight() {},
    fetch: (url, opts) => { calls.fetch.push([url, opts]); return Promise.resolve({}); },
  };
  vm.createContext(ctx);
  const text = src.slice(a, b + '\n  }'.length);
  vm.runInContext('this.__i = ({\n' + text + '\n});', ctx);
  return { i: ctx.__i, calls, ctx, text };
}

const CLOSED_BODY = { path: '', kind: '', at: '', selection: { text: '' } };

function reportViewInst(over) {
  const h = coreMethod('_reportView() {');
  // 定时器回调里调的 _sessionId 用真实的那一个，放进**同一个上下文**（做法与理由见 destroyInst）。
  // 源码里没有它时退成空实现：「照常上报」「离屏不上报」两条守的是别的事，不该被这里拖累；
  // 它的缺席由「带着会话号」那条与装配用例报
  let sidOf = () => '';
  try {
    const sid = coreMethod('_sessionId() {');
    vm.runInContext('this.__sid = ({\n' + sid.text + '\n})._sessionId;', h.ctx);
    sidOf = h.ctx.__sid;
  } catch (e) {
    if (!(e instanceof assert.AssertionError)) throw e;
  }
  Object.assign(h.i, {
    host: 'harness', _destroyed: false, _active: true, _viewTimer: 0,
    _sessionId: sidOf,
    viewState: () => ({ path: 'D:/a.docx', kind: 'docx', at: 'p:2', selection: { text: '' } }),
  }, over);
  return h;
}

const reportedSids = (h) => h.calls.fetch.map(([, opts]) => JSON.parse(opts.body).sid);

test('_reportView：分屏面板里的激活实例照常上报', () => {
  const h = reportViewInst();
  h.i._reportView();
  assert.equal(h.calls.fetch.length, 1);
  const [url, opts] = h.calls.fetch[0];
  assert.equal(url, '/api/doc/report_view');
  assert.equal(JSON.parse(opts.body).path, 'D:/a.docx');
});

test('_reportView：带着会话号——面板当前属于哪个会话，每次上报现读', () => {
  let now = 'S-1';
  const h = reportViewInst({ _session: () => now });
  h.i._reportView();
  now = 'S-2';                                            // 切了会话：之后报的是新的那个
  h.i._reportView();
  assert.deepEqual(reportedSids(h), ['S-1', 'S-2']);
  // 对照：没交读取函数（主界面文档标签）、读了抛错、读出来是空 → 空串；上报照发不误
  for (const over of [{}, { _session: null }, { _session: () => { throw new Error('没有会话页'); } },
    { _session: () => '' }]) {
    const g = reportViewInst(over);
    g.i._reportView();
    assert.equal(g.calls.fetch.length, 1, JSON.stringify(Object.keys(over)));
    assert.deepEqual(reportedSids(g), [''], JSON.stringify(Object.keys(over)));
  }
});

test('_reportView：离屏实例（后台解析）不上报', () => {
  // 对照在上一条；这里只把 host 换成 detached，其余全一样
  const h = reportViewInst({ host: 'detached' });
  h.i._reportView();
  assert.equal(h.calls.fetch.length, 0);
});

function destroyInst(over) {
  const h = coreMethod('destroy() {');
  // destroy 里调的 _reportViewClosed 用真实的那一个，并且要放进**同一个上下文**：方法里的
  // 自由变量（fetch）按它定义所在的上下文解析，放错上下文就记不到这里的记录桩上
  const closed = coreMethod('_reportViewClosed() {');
  vm.runInContext('this.__closed = ({\n' + closed.text + '\n})._reportViewClosed;', h.ctx);
  Object.assign(h.i, {
    host: 'harness', _active: true, _destroyed: false,
    _viewTimer: 0, _lateTimer: 0, _zoomRepaintT: 0, _ro: null,
    _stopPoll() {}, bodyEl: { removeEventListener() {} }, _renderer: null, root: null,
    _reportViewClosed: h.ctx.__closed,
  }, over);
  return h;
}

test('destroy：分屏面板里激活的那一份被销毁 → 上报一次空视图（面板里不再显示它）', () => {
  const h = destroyInst();
  h.i.destroy();
  assert.equal(h.calls.fetch.length, 1);
  const [url, opts] = h.calls.fetch[0];
  assert.equal(url, '/api/doc/report_view');
  assert.deepEqual(JSON.parse(opts.body), CLOSED_BODY);
  h.i.destroy();                                             // 幂等：第二次不再报
  assert.equal(h.calls.fetch.length, 1);
});

test('destroy：非激活标签、离屏实例、主界面标签被销毁 → 不上报（面板里显示的不是它们）', () => {
  for (const over of [{ _active: false }, { host: 'detached' }, { host: 'main' }]) {
    const h = destroyInst(over);
    h.i.destroy();
    assert.equal(h.calls.fetch.length, 0, JSON.stringify(over));
  }
});

test('装配：destroy 调的 _reportViewClosed 是 DocInstance 类体的直接成员', () => {
  const body = docInstanceClass(read('web/js/doc/view/core.js'));
  assert.match(body, /^  _reportViewClosed\(\) \{/m);
  const d = body.slice(body.indexOf('  destroy() {'), body.indexOf('  _reportViewClosed() {'));
  assert.match(d, /if \(wasShown\) this\._reportViewClosed\(\);/);
  assert.match(d, /const wasShown = this\.host === 'harness' && this\._active !== false;/);
});
