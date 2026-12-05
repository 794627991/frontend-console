// ============================================================
// doc/view/index —— 对外入口（全盘模块化阶段 3 起是本模块的导出 DocView，不再挂 window）
//
// 设计文档 6.1.1：
//   DocView.mount(container, {path, kind, host})
//   DocView.openInHarness(path, {at, by})
//   DocView.agentOpen(req_id, path, at)
//   DocView.agentShow(req_id, targets, note, seq)
//   DocView.restoreForSession(sid)
//
// 本文件先注册全部渲染器再暴露 mount——core 的 RENDERERS 表靠注册填充。
// 分屏那部分（harness-pane.js）在 Step 2 的第二段落接。
// ============================================================

import { shell } from '../../core/shell.js';
import { onUiRequest } from '../../core/sense.js';

// ---- 闭包内赋值的导出（全盘模块化阶段 3）：原来是函数体内 `window.X = …`，赋值前
// window 上是 undefined；这里提升为模块顶层的 let（同样是 undefined 起步），原赋值处改成 `X = …`
let _subDocOpenEnsure;
let _subDocOpenTids;
let _subDocSetActive;
import { registerRenderer, mount, mountDetached } from './core.js';
import { createDocxInstance } from './docx.js';
import { createPdfInstance } from './pdf.js';
import { createXlsxInstance } from './xlsx.js';
import { createPptxInstance } from './pptx.js';
import { createImageInstance } from './image.js';
import { createMarkdownInstance } from './markdown.js';
import { createPlaintextInstance } from './plaintext.js';
import { kindOfPath, parseAnchor, DOC_EXTS, isDocPath } from './anchor.js';
import { linkifyHtml, linkifyNode } from './linkify.js';

registerRenderer('docx', createDocxInstance);
registerRenderer('pdf', createPdfInstance);
registerRenderer('xlsx', createXlsxInstance);
registerRenderer('pptx', createPptxInstance);
registerRenderer('image', createImageInstance);
// 文本类（2026-12-04 用户令：AI 产出最多的 md 面板打不开「特别不应该」；范围 = md + txt + json）
registerRenderer('md', createMarkdownInstance);
registerRenderer('text', createPlaintextInstance);

const DocView = {
  mount,
  mountDetached,
  kindOfPath,
  parseAnchor,
  isDocPath,
  DOC_EXTS,
  linkifyHtml,
  linkifyNode,
};

// 分屏模块可用时补上那几个入口。**必须是非阻塞加载，不能写顶层 await**：
// 本模块被 harness 各模块静态 import，而 harness-pane.js 又静态依赖那些模块
// （subpane / panel / main）——顶层 await 会让「等本模块完成的模块」与「本模块
// 等它完成的模块」互相等待，整张图再没有模块体被执行，也没有任何异常
// （2026-12-03 全盘模块化阶段 3 的冷启动探针实锤：入口启动标志永不置位）。
// 非阻塞下时序与原来各模块独立加载时一致：分屏方法在页面启动后的极短时间内
// 补齐，调用方按需判存在（_subDocOpenEnsure 等本来就是先 undefined 后赋值）。
import('./harness-pane.js').then((pane) => {
  DocView.openInHarness = pane.openInHarness;
  DocView.agentOpen = pane.agentOpen;
  DocView.agentShow = pane.agentShow;
  DocView.restoreForSession = pane.restoreForSession;
  DocView.beforeReset = pane.beforeReset;
  // 后端推来的请求（Step 3，6.4.3）：sense.js 收到 ui_action 后调这两个
  DocView.onOpenRequest = pane.onOpenRequest;
  DocView.onShowRequest = pane.onShowRequest;
  // 「打开文件」伪 tab（2026-11-26 用户令：胶囊展开后与动态/目录同级）
  DocView.ensureDocOpenTab = pane.ensureDocOpenTab;
  DocView.openDocOpenTab = pane.openDocOpenTab;
  _subDocOpenEnsure = pane.ensureDocOpenTab;
  // main.js 的 tab 点击分支用它在懒建前判断「这是文档面板的伪 tab」
  _subDocOpenTids = [pane.DOCOPEN_TID];
  // subpane._subActivate 末尾回调：只让激活的文档标签做变更轮询（评审 B4）
  _subDocSetActive = pane.setActiveDoc;
  // 分屏模块补齐之前到达的文档请求：现在有人接了，按到达顺序重放（见下）
  _replayDocReqs();
}).catch((e) => {
  // 分屏模块没加载成功（或主界面形态下不需要）：其余接口照常可用。
  // 排着队的文档请求没人处理了，丢弃——与「分屏模块未加载」同一口径
  _pendingReqs.length = 0;
  if (window.console) console.warn('[docview] 分屏模块未加载', e && e.message);
});

export default DocView;

// 全盘模块化阶段 3（M2）：后端 doc_store.wait_for 推来的文档面板请求，登记到
// 指令总线（core/sense.js）的请求类指令。req_id 由后端生成——回传时原样带回，
// 后端据此唤醒等待方（6.4.3）。
// **文档面板的请求也只有带壳的主界面处理**（2026-11-30 工具内 AI 实测）。
// 这条 SSE 是广播，AI 浏览器、网页标签里打开的工具界面也连着它，也会收到
// 这一帧。原来它们也各打开一遍、各回传一次：先到的配上后端的等待、后到的
// 被 404 拒收。更糟的是先到的可能是副本里那份没解析完的结果。
// 文档面板只属于主窗口（带 preload 桥的那一个），别的页面不碰。
//
// 分屏方法是非阻塞补进来的（见上）。补齐之前到达的请求**排队**，等它补上再
// 重放（2026-12-03 对抗审计 C）：原来是按「没人在」直接丢——丢一次，后端的
// wait_for 就白等满 15 秒超时，前端不留任何痕迹。窗口是毫秒级的：页面刚连上
// SSE、harness-pane.js 还没求值完的那一瞬，比如技能正开着文档时用户按了 F5。
const _pendingReqs = [];        // [方法名, 整帧]
function _relayDocReq(method, item) {
  const fn = DocView[method];
  if (typeof fn === 'function') fn(item);
  else _pendingReqs.push([method, item]);
}
function _replayDocReqs() {
  // 逐条独立：一条处理时抛错不拖累后面的（直接到达时每帧各有自己的 try/catch）
  for (const [method, item] of _pendingReqs.splice(0)) {
    try { DocView[method](item); } catch (e) { console.warn('[docview] 补齐后重放文档请求失败', method, e); }
  }
}
onUiRequest('doc_open', (it) => {
  if (it.req_id && shell.raw) _relayDocReq('onOpenRequest', it);
});
onUiRequest('doc_show', (it) => {
  if (it.req_id && shell.raw) _relayDocReq('onShowRequest', it);
});

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { DocView, _subDocOpenTids, _subDocOpenEnsure, _subDocSetActive };
