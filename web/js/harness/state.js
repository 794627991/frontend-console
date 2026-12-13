// harness 共享可变状态 + 状态生命周期工具（清场/判史/排空）。
// DOM/查询类初始化赋值仍在 main.js 的 buildClaudeHarnessTab 内原位执行，
// 本文件只提供声明、读导出与 set_ 写入口。

import { _HG } from './base.js';
let _hgWrap;
let _hgConn;
let _hgQ;
let _hgFlow;
let _hgJumpBtm;   // 一键跳底浮动钮
let _hgRailEl;   // 回合导航轨
let _hgInput;
let _hgAskDockEl;   // ask 面板 dock 容器
let _hgStateEl;
let _hgCostEl;
let _hgSendBtn;
let _hgTitleEl;
let _hgCwdEl;
let _hgAttsEl;
let _hgListEl;
let _hgSearchEl;
let _hgFileEl;
let _hgOverlayEl;
let _hgMentionEl;
let _hgActEl;
let _hgScrollBottom;
let _codeIO;
let _hgLeftNearBottom;
let _hgCtxInFlight;
let _hgCtxPollPending;   // 在途期间被请求的补跑（applyModel 立即拉取不被吞）
let queueEl;
let quoteEl;
let quoteBodyEl;
let qDrag;
let dynEl;              // 动态页伪 tab（_subDynOpen 懒建赋值；未建=null）
let _dynRaf;
let _subPaneEl;
let _subTabsEl;
let _subBodyEl;
let _subRes;
let _subX;

  // 离底不到这个距离就算「贴着底」：贴着底才自动跟到底部，各处的滚动联动都问它
  function isNearBottom() {
    return _hgFlow.scrollHeight - _hgFlow.scrollTop - _hgFlow.clientHeight < 120;
  }
  function _hgHasHistory(sid) {
    const s = _HG.sessions.find(x => x.sid === sid);
    return !!(s && s.has_history);
  }

// ---- 共享可变状态的写入口 ----
// ESM 的 import 绑定只读，别的文件写入必须经这些函数；读取走上面的
// export（live binding）。setter 名 = set_ + 变量名；返回 v——赋值表达式
// 出现在逗号表达式 / if 条件里时，表达式的值不受影响。
export function set__codeIO(v) { _codeIO = v; return v; }
export function set__dynRaf(v) { _dynRaf = v; return v; }
export function set__hgActEl(v) { _hgActEl = v; return v; }
export function set__hgAskDockEl(v) { _hgAskDockEl = v; return v; }
export function set__hgAttsEl(v) { _hgAttsEl = v; return v; }
export function set__hgConn(v) { _hgConn = v; return v; }
export function set__hgCostEl(v) { _hgCostEl = v; return v; }
export function set__hgCtxInFlight(v) { _hgCtxInFlight = v; return v; }
export function set__hgCtxPollPending(v) { _hgCtxPollPending = v; return v; }
export function set__hgCwdEl(v) { _hgCwdEl = v; return v; }
export function set__hgFileEl(v) { _hgFileEl = v; return v; }
export function set__hgFlow(v) { _hgFlow = v; return v; }
export function set__hgInput(v) { _hgInput = v; return v; }
export function set__hgJumpBtm(v) { _hgJumpBtm = v; return v; }
export function set__hgLeftNearBottom(v) { _hgLeftNearBottom = v; return v; }
export function set__hgListEl(v) { _hgListEl = v; return v; }
export function set__hgMentionEl(v) { _hgMentionEl = v; return v; }
export function set__hgOverlayEl(v) { _hgOverlayEl = v; return v; }
export function set__hgQ(v) { _hgQ = v; return v; }
export function set__hgRailEl(v) { _hgRailEl = v; return v; }
export function set__hgScrollBottom(v) { _hgScrollBottom = v; return v; }
export function set__hgSearchEl(v) { _hgSearchEl = v; return v; }
export function set__hgSendBtn(v) { _hgSendBtn = v; return v; }
export function set__hgStateEl(v) { _hgStateEl = v; return v; }
export function set__hgTitleEl(v) { _hgTitleEl = v; return v; }
export function set__hgWrap(v) { _hgWrap = v; return v; }
export function set__subBodyEl(v) { _subBodyEl = v; return v; }
export function set__subPaneEl(v) { _subPaneEl = v; return v; }
export function set__subRes(v) { _subRes = v; return v; }
export function set__subTabsEl(v) { _subTabsEl = v; return v; }
export function set__subX(v) { _subX = v; return v; }
export function set_dynEl(v) { dynEl = v; return v; }
export function set_qDrag(v) { qDrag = v; return v; }
export function set_queueEl(v) { queueEl = v; return v; }
export function set_quoteBodyEl(v) { quoteBodyEl = v; return v; }
export function set_quoteEl(v) { quoteEl = v; return v; }

export { _hgHasHistory, isNearBottom, _codeIO, _dynRaf, _hgActEl, _hgAskDockEl };
export { _hgAttsEl, _hgConn, _hgCostEl, _hgCtxInFlight, _hgCtxPollPending, _hgCwdEl, _hgFileEl, _hgFlow };
export { _hgInput, _hgJumpBtm, _hgLeftNearBottom, _hgListEl, _hgMentionEl, _hgOverlayEl, _hgQ, _hgRailEl };
export { _hgScrollBottom, _hgSearchEl, _hgSendBtn, _hgStateEl, _hgTitleEl, _hgWrap };
export { _subBodyEl, _subPaneEl, _subRes, _subTabsEl, _subX, dynEl, qDrag, queueEl };
export { quoteBodyEl, quoteEl };
