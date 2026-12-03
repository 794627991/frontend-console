// ============================================================
// 指令总线（全盘模块化阶段 3，M2）——后端 SSE 指令分派的唯一出口
// ------------------------------------------------------------
// 后端经 `/api/ai/stream` 广播两类帧：
//   · ui_action：{kind:'ui_action', action, ...}——MCP / 文件关联 / 截图 /
//     AI 浏览器让前端「开界面」的指令。action 是**开放集合**
//     （doc_store.push_ui 可发任意 action 名），不能假设已静态枚举；
//   · 无 kind 的 {ts,text,port,tag}——各连接输出的实时汇总，落感知流。
//
// 原来 sense.js 里是一条 if 链，直接调用 editor / diff-viewer / harness /
// downloads / ai-browser 的函数：底层总线反向依赖所有业务域，依赖图里
// 6 条跨域回路从这一个文件经过。现在各域在模块求值时登记自己的处理者：
//     onUiAction('open_file', (it) => openFileSmart(it.path, 'auto'));
//     onStreamKind('download', (it) => DL.onEvent(it));
// 本文件零业务依赖。
//
// 分派语义（与原 if 链逐条等价——判据别放宽，见下）：
//   1. `type === 'hello'` 握手帧吃掉；
//   2. **带 kind 的帧才是指令**；无 kind 的帧（哪怕带 action 键）是输出汇总，
//      进感知流并通知订阅者；
//   3. `kind === 'ui_action'` 的帧按 action 查表（onUiAction）；
//   4. 再按 kind 查表（onStreamKind，下载中心用 kind='download'）；
//   5. 带 req_id 的帧按 action 查**请求类**指令（onUiRequest）：文档服务的
//      信封 kind 曾被子载荷覆盖成文档类型名，这类指令的判据只靠 req_id + action；
//   6. 有 kind 但无人处理（screen / screenctl 等）不进感知流。
// 条件性功能（壳存在才有 / 面板在才处理）由登记方在自己的处理者里判断，
// 不满足时空转——不「不登记」，否则后端推指令时无人接。
//
// 2026-12-03 对抗审计 C：第一版写成「带 action 的帧先查 action 表、不看 kind」，
// 比原 if 链宽——{action:'open_diff'}（无 kind）会被派发去读文件，
// {kind:'download', action:'open_diff'} 不走下载处理者。后端现状不发这种帧，
// 但这是语义偏差，已改回与原来逐条等价；tests/js/doc-dispatch.test.mjs 钉着。
// ============================================================

import { shell } from './shell.js';
import { aiSse, set_aiSse } from './util.js';
const _actions = new Map();     // ui_action 信封的 action → (item) => void
const _requests = new Map();    // 请求类指令（判据 req_id）的 action → (item) => void
const _kinds = new Map();       // kind → (item) => void
const _senseSubs = [];          // 感知流新行的订阅者：() => void
let senseState = { lines: [], filter: 'ALL' };

function onUiAction(action, fn) { _actions.set(action, fn); }
function onUiRequest(action, fn) { _requests.set(action, fn); }
function onStreamKind(kind, fn) { _kinds.set(kind, fn); }
function onSenseLine(fn) { _senseSubs.push(fn); }
function senseLines() { return senseState.lines; }

// 前端自己也可以往这张表里发（全盘模块化阶段 3，M3）：「打开设置页」这类
// 「让界面去做一件事」的请求，原来是资源面板 / 对话域直接调 settings.js 的
// openSettingsPanel——它们因此依赖设置页，而设置页又调它们的安装控制器。
// 调用方先问 hasUiAction 再发：没人登记时要自己兜底（与原来的 typeof 守卫
// 同语义）。发出去的是一条 ui_action 信封，走与后端指令同一个 dispatch
function hasUiAction(action) { return !!_actions.get(action); }
function dispatchUi(req) { dispatch(Object.assign({ kind: 'ui_action' }, req)); }

function dispatch(item) {
  // 建连握手帧（2026-11-27）：后端 `/api/ai/stream` 的 `hello` 原来写成命名
  // 事件，而这里只挂 onmessage，那条信号从来没被收到过。现在改成普通 data
  // 消息 + `type` 字段，这里显式吃掉，别落进下面的业务分支。
  if (item && item.type === 'hello') return;
  if (!item.kind) {
    senseState.lines.push(item);
    if (senseState.lines.length > 200) senseState.lines.shift();
    for (let i = 0; i < _senseSubs.length; i++) _senseSubs[i](item);
    return;
  }
  if (item.kind === 'ui_action') {
    const h = item.action && _actions.get(item.action);
    if (h) h(item);
  }
  const k = _kinds.get(item.kind);
  if (k) k(item);
  if (item.req_id) {
    const r = item.action && _requests.get(item.action);
    if (r) r(item);
  }
  // 有 kind 但没人处理：不进感知流
}

function connectAiSSE() {
  set_aiSse(new EventSource('/api/ai/stream'));
  aiSse.onmessage = (e) => {
    try {
      dispatch(JSON.parse(e.data));
    } catch(err) {}
  };
  aiSse.onerror = () => {
    aiSse.close();
    setTimeout(connectAiSSE, 2000);
  };
}

// 网页转 PDF（D14；设计 6.7.6）：后端 /api/doc/page/call 推来一条调用，主界面
// 只把 method 与 args 转给壳执行，结果回传给 /api/doc/page/report，唤醒等着的
// 技能脚本。壳报错如实回传——脚本那边才不会白等到超时。后端已超时清理的话，
// 回传会得到 404，那是预期内的。
//
// **只有带壳的主界面才执行**（2026-11-30 自审 B-4）：AI 浏览器、网页标签里打开的
// 工具界面连的是同一条 SSE，也会收到这帧，但它们没有 fcShell。原来它们也回传
// 一句「不支持」，比壳快（壳的 init 至少 500 毫秒），先到先得，open 必败、call
// 随机失败。纯浏览器形态本来就不支持这个功能，脚本等后端超时即可。
function relayHtml2Pdf(item) {
  const sh = shell.raw;
  if (!sh || typeof sh.htmlToPdfCall !== 'function') return;
  const body = { req_id: item.req_id };
  const done = (r) => {
    if (r && r.ok) {
      body.ok = true; body.value = r.value;
      if (Array.isArray(r.ignored)) body.ignored = r.ignored;   // 壳没映射的导出选项
    } else { body.ok = false; body.err = (r && r.err) || '壳没有返回结果'; }
    fetch('/api/doc/page/report', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).catch((e) => {
      // 留一条痕迹：排查时脚本那边只有「主界面没有响应」，看不出是回传没送到
      console.warn('[html2pdf] 结果没能回传给后端：', e);
    });
  };
  try {
    Promise.resolve(sh.htmlToPdfCall({ method: item.method, args: item.args }))
      .then(done, (e) => done({ ok: false, err: String((e && e.message) || e) }));
  } catch (e) { done({ ok: false, err: String((e && e.message) || e) }); }
}
// 这条中继只依赖壳桥、不碰任何业务模块，就地登记（原来在 if 链里）。
// 它是文档服务的请求类指令（带 req_id、要回传），登记到 onUiRequest
onUiRequest('html2pdf', relayHtml2Pdf);

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { onUiAction, onUiRequest, onStreamKind, onSenseLine, senseLines, connectAiSSE, relayHtml2Pdf, dispatchUi, hasUiAction };
