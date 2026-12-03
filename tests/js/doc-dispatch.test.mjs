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
