// ============================================================
// 指令总线——后端 SSE 指令分派的唯一出口
// ------------------------------------------------------------
// 后端经 `/api/ai/stream` 广播两类帧：
//   · ui_action：{kind:'ui_action', action, ...}——MCP / 文件关联 / 截图 /
//     AI 浏览器让前端「开界面」的指令。action 是**开放集合**
//     （doc_store.push_ui 可发任意 action 名），不能假设已静态枚举；
//   · 无 kind 的 {ts,text,port,tag}——各连接输出的实时汇总，落感知流。
//
// 本文件零业务依赖：各域在模块求值时登记自己的处理者，总线不反向
// 依赖任何业务域（否则依赖图里多条跨域回路都从这一个文件经过）：
//     onUiAction('open_file', (it) => openFileSmart(it.path, 'auto'));
//     onStreamKind('download', (it) => DL.onEvent(it));
//
// 分派语义（判据别放宽，tests/js/doc-dispatch.test.mjs 钉着）：
//   1. `type === 'hello'` 握手帧吃掉；
//   2. **带 kind 的帧才是指令**；无 kind 的帧（哪怕带 action 键）是输出汇总，
//      进感知流并通知订阅者——别改成「带 action 就查 action 表」：
//      {action:'open_diff'}（无 kind）会被派去读文件，
//      {kind:'download', action:'open_diff'} 不走下载处理者；
//   3. `kind === 'ui_action'` 的帧按 action 查表（onUiAction）；
//   4. 再按 kind 查表（onStreamKind，下载中心用 kind='download'）；
//   5. 带 req_id 的帧按 action 查**请求类**指令（onUiRequest）：文档服务的
//      信封 kind 不可靠（会被子载荷覆盖成文档类型名），这类指令的判据
//      只靠 req_id + action；
//   6. 有 kind 但无人处理（screen / screenctl 等）不进感知流。
// 条件性功能（壳存在才有 / 面板在才处理）由登记方在自己的处理者里判断，
// 不满足时空转——不「不登记」，否则后端推指令时无人接。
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

// 前端自己也可以往这张表里发：「打开设置页」这类「让界面去做一件事」的
// 请求经 dispatchUi 发 ui_action 信封，走与后端指令同一个 dispatch——别让
// 调用方直接 import 目标模块（资源面板、对话域、设置页互相依赖，会成环）。
// 调用方先问 hasUiAction 再发：没人登记时要自己兜底（与 typeof 守卫同语义）
function hasUiAction(action) { return !!_actions.get(action); }
function dispatchUi(req) { dispatch(Object.assign({ kind: 'ui_action' }, req)); }

function dispatch(item) {
  // 建连握手帧：后端 `/api/ai/stream` 的 `hello` 走普通 data 消息 + `type`
  // 字段（EventSource 只挂 onmessage，命名事件收不到），这里显式吃掉，
  // 别落进下面的业务分支。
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

// 网页转 PDF：后端 /api/doc/page/call 推来一条调用，主界面
// 只把 method 与 args 转给壳执行，结果回传给 /api/doc/page/report，唤醒等着的
// 技能脚本。壳报错如实回传——脚本那边才不会白等到超时。后端已超时清理的话，
// 回传会得到 404，那是预期内的。
//
// **只有带壳的主界面才执行**：AI 浏览器、网页标签里打开的
// 工具界面连的是同一条 SSE，也会收到这帧，但它们没有 fcShell——没有壳就
// 直接 return 不回传，让壳去答：非壳界面回传「不支持」会比壳快（壳的 init
// 至少 500 毫秒），先到先得，open 必败、call 随机失败。纯浏览器形态本来就
// 不支持这个功能，脚本等后端超时即可。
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
// 这条中继只依赖壳桥、不碰任何业务模块，就地登记。
// 它是文档服务的请求类指令（带 req_id、要回传），登记到 onUiRequest
onUiRequest('html2pdf', relayHtml2Pdf);

// 对外表面只有 ES module 导出
export { onUiAction, onUiRequest, onStreamKind, onSenseLine, senseLines, connectAiSSE, relayHtml2Pdf, dispatchUi, hasUiAction };
