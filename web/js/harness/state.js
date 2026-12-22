// harness 共享可变状态 + 状态生命周期工具（清场/判史/排空）。
// DOM 节点引用不在这里：它们在 domrefs.js（页面骨架的 ref 回调交进来），各处按 nodes.xxx 取。本文件只留非 DOM 的
// 共享状态与读写入口。
import { nodes } from './domrefs.js';
import { _HG } from './base.js';
let _hgConn;
let _hgCtxInFlight;
let _hgCtxPollPending;   // 在途期间被请求的补跑（applyModel 立即拉取不被吞）

  // 离底不到这个距离就算「贴着底」：贴着底才自动跟到底部，各处的滚动联动都问它
  function isNearBottom() {
    const f = nodes.flow;   // 面板关了节点表清空：没有会话流就谈不上贴着底（返回 false，不抛）
    return !!f && f.scrollHeight - f.scrollTop - f.clientHeight < 120;
  }
  function _hgHasHistory(sid) {
    const s = _HG.sessions.find(x => x.sid === sid);
    return !!(s && s.has_history);
  }

// ---- 共享可变状态的写入口 ----
export function set__hgConn(v) { _hgConn = v; return v; }
export function set__hgCtxInFlight(v) { _hgCtxInFlight = v; return v; }
export function set__hgCtxPollPending(v) { _hgCtxPollPending = v; return v; }

export { _hgHasHistory, isNearBottom };
export { _hgConn, _hgCtxInFlight, _hgCtxPollPending };
