// 文档面板的请求分发 + 两个「打向不存在的后端路由」的治理
//
// 做法同 html2pdf-shell.test.mjs：从**真实的**源码里切出代码段，放进 vm 上下文
// 真的执行，注入假的 window / fetch。只依赖 Node 内置模块，不需要 node_modules。
// 不落盘。
//
// 钉住的行为（2026-11-30 工具内 AI 实测的三条）：
//   · sense.js：doc_open / doc_show 只有带壳桥（fcShell）的主界面处理。
//     这条 SSE 是广播，AI 浏览器、网页标签里的工具界面也收得到；原来每个页面
//     都各打开一遍、各回传一次——先到的配上后端的等待，后到的 404，先到的还
//     可能是副本里没解析完的那份（open 摘要「0 blocks」、read 却有全文）。
//     同病根在 html2pdf 上修过一次（自审 B-4），这次轮到文档面板。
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
// sense.js：文档面板的分发段
// ---------------------------------------------------------------------

/** 从 connectAiSse 的 onmessage 里切出文档面板那一段，包成 (item) => {...}。 */
function dispatchWindow(win) {
  const src = read('web/js/sense.js');
  const a = src.indexOf('if (item.req_id && window.fcShell && window.DocView) {');
  assert.ok(a >= 0, 'sense.js 里找不到文档面板的分发段（判据可能被改了）');
  const close = src.indexOf('\n        }\n', a);
  assert.ok(close > a, '分发段没有按预期收尾');
  const body = 'function __dispatch(item) {\n'
    + src.slice(a, close + '\n        }'.length + 1) + '\n}';
  const calls = [];
  const mk = (name) => (item) => { calls.push([name, item]); };
  const ctx = {
    window: win, item: undefined,
    relayHtml2Pdf: mk('html2pdf'),
  };
  vm.createContext(ctx);
  vm.runInContext(body, ctx);
  return {
    calls,
    fire: (item) => { ctx.item = item; vm.runInContext('__dispatch(item)', ctx); },
  };
}

/** 壳桥、DocView 要不要给——副本页面的特征是「有 DocView、没有 fcShell」。 */
function dispatcherWith(fcShell, DocView) {
  const win = {};
  if (fcShell) win.fcShell = fcShell;
  if (DocView) win.DocView = DocView;
  return dispatchWindow(win);
}

test('sense.js：带壳的主界面处理 doc_open / doc_show', () => {
  // 用真的方法名，经 window.DocView 转调，确认分发到的是对的那个入口
  const got = [];
  const d = dispatchWindow({
    fcShell: { winCtl() {} },
    DocView: {
      onOpenRequest: (item) => got.push(['open', item]),
      onShowRequest: (item) => got.push(['show', item]),
    },
  });
  const open = { req_id: 'r1', action: 'doc_open', path: 'D:/a.docx' };
  const show = { req_id: 'r2', action: 'doc_show', path: 'D:/a.docx', targets: [] };
  d.fire(open);
  d.fire(show);
  assert.equal(got.length, 2);
  assert.equal(got[0][0], 'open');
  assert.equal(got[0][1], open);          // 原样把整帧交给它（req_id 要带回后端）
  assert.equal(got[1][0], 'show');
  assert.equal(got[1][1], show);
});

test('sense.js：没有壳桥的页面不碰文档面板的请求（AI 浏览器 / 网页标签里的副本）', () => {
  // 副本里 DocView 也在（它是完整的工具界面），只是没有 fcShell——以前就是它
  // 把同一条 doc_open 又处理了一遍
  const touched = [];
  const d = dispatcherWith(false, {
    onOpenRequest: (item) => touched.push(['open', item]),
    onShowRequest: (item) => touched.push(['show', item]),
  });
  d.fire({ req_id: 'r1', action: 'doc_open', path: 'D:/a.docx' });
  d.fire({ req_id: 'r2', action: 'doc_show', path: 'D:/a.docx', targets: [] });
  assert.equal(touched.length, 0, '没有 fcShell 的页面处理了文档面板的请求：' + JSON_OUT(touched));
});

test('sense.js：没有 req_id 的帧、或者没有 DocView 时，都不调', () => {
  const d = dispatcherWith({ winCtl() {} }, {
    onOpenRequest: () => { throw new Error('不该被调'); },
    onShowRequest: () => { throw new Error('不该被调'); },
  });
  assert.doesNotThrow(() => {
    d.fire({ action: 'doc_open', path: 'D:/a.docx' });            // 没有 req_id
    d.fire({ req_id: 'r1', action: 'open_file', path: 'D:/a.docx' });  // 别的动作
  });
  const e = dispatchWindow({ fcShell: { winCtl() {} } });          // 壳在、DocView 没加载
  assert.doesNotThrow(() => e.fire({ req_id: 'r1', action: 'doc_open', path: 'D:/a.docx' }));
});

test('sense.js：分发段的判据里确实有壳桥（切片没切到别处去）', () => {
  const src = read('web/js/sense.js');
  const a = src.indexOf("if (item.req_id && item.action === 'html2pdf')");
  const b = src.indexOf('if (item.req_id && window.fcShell && window.DocView) {');
  assert.ok(a >= 0 && b > a, '文档面板的分发应紧跟在 html2pdf 之后');
  // 旧的写法不许回来
  assert.equal(src.includes('if (item.req_id && window.DocView) {'), false);
});

// ---------------------------------------------------------------------
// harness-pane.js：onOpenRequest 对缓存命中的打开
// ---------------------------------------------------------------------

/** 切出 onOpenRequest，依赖（agentOpen / _report / _documentOf …）换成记录桩。 */
function onOpen() {
  const src = read('web/js/docview/harness-pane.js');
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
  const src = read('web/js/win-controls.js');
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
  const src = read('web/js/win-controls.js');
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
