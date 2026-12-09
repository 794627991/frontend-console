// harness 共享可变状态 + 状态生命周期工具（清场/判史/排空）。
// DOM/查询类初始化赋值仍在 main.js 的 buildClaudeHarnessTab 内原位执行，
// 本文件只提供声明、读导出与 set_ 写入口。

import { _HG } from './base.js';
import { _turnHeadStop, phStopTimer } from './groups.js';
import { _hgPeerLineStop } from './relay.js';
import { endThinking } from './hist.js';
import { _subReset } from './subpane.js';
import { _hgDiag, _hgRailSync } from './main.js';
let _hgWrap;
let _hgConn;
let _hgQ;
let _hgFlow;
let _hgJumpBtm;   // 一键跳底浮动钮
let _hgRailEl;   // 回合导航轨
let _railRaf = 0;   // rail active 刷新的 rAF 节流牌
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
let visIndEl;
let visBtnEl;

  // （用户指路：走既有 ⓘ 诊断弹窗——顶栏小圆钮，点击显示版本+
  // 诊断日志流水）：子代理切会话同步观测写进 _hgDiag 环形日志，触发时
  // 静默记录，点 ⓘ 即看。_syncSeen 同状态去重（子引擎每帧状态推进都会
  // 重入点位，不去重会把 60 条诊断刷成同一句）。
  function _hgSyncAudit(kind, tid, msg) {
    try {
      var fp = kind + '|' + msg;
      _HG._syncSeen = _HG._syncSeen || {};
      if (_HG._syncSeen[tid] === fp) return;
      _HG._syncSeen[tid] = fp;
      _hgDiag('子代理同步·' + kind, msg + '（tid=' + tid + '）');
    } catch (_) {}
  }

  function _hgSseResetLocal(keepDom) {
    _HG.fetchedBusy = null;   // 随清场清（防陈旧值误用）
    // 清场：内存态与 DOM 全部作废（switchTo 的重置块同款，供 snapshot/reset 用）
    // keepDom=true 时跳过 flow 清空（reload 重建用）——旧 DOM 保留到渲染器
    // 原子换入，消除「清场→新内容换入」之间的白屏空窗（用户实锤
    // 「连着两个 300ms 空闲帧=体感卡顿」）
    // hold 旗随清场（切走的会话若在 hold，回切由 replay 的 turn_hold 重建）
    _HG.hold = false;
    endThinking();
    // 清 agents 前运行档案入桶——reset/快照重建路
    // 同样暂存（switchTo 同款判据），重建完成后 _hgLiveAgentsRestore 回填
    if (_HG.agents && _HG.sid) {
      _HG.liveAgentsBy = _HG.liveAgentsBy || {};
      const _tgt = (_HG.liveAgentsBy[_HG.sid] = _HG.liveAgentsBy[_HG.sid] || {});
      for (const t in _HG.agents) {
        const a = _HG.agents[t];
        if (a && !a.done && (!a.sid || a.sid === _HG.sid)) _tgt[t] = a;
      }
    }
    if (_HG.grp) phStopTimer(_HG.grp);
    _turnHeadStop();   // 回合秒表随清场全收（timer 不随 innerHTML 快照走，不收就漏）
    _HG.rowById = {}; _HG.uidN = 0; _HG.grp = null; _HG.histNav = null;
    _HG.subTail = {};   // subTail 账本保留
    _HG.histAll = null; _HG.histStart = 0; _HG.histCursor = 0;
    _HG.archivedTurns = 0;   // 归档轮数随清场归零（切会话由 hist 重算）
    _HG.todos = null; _HG.agents = null; _HG.dyn = null;
    // 识图 pending 线随清场收（switchTo 重置块同款——两处必须同步）
    Object.values(_HG.visionCalls || {}).forEach(_hgPeerLineStop);
    _HG.visionCalls = null;
    _HG.proj = null;   // 投影随清场作废（snapshot 重放将重建）
    _subReset();
    _HG.think = null; _HG.noScroll = false; _HG.openState = null;
    _HG.stickBtm = true;   // 粘底跟读态随清场复位（重建后默认贴底）
    _HG.histLineTs = 0; _HG.histActTs = 0; _HG.thinkPend = null;   // ts 账与 pend 随清场作废
    _HG.seq = 0;
    if (!keepDom) _hgFlow.innerHTML = '';
    _hgRailSync();   // 本地清场后收轨（keepDom 时轨随渲染器换入后同步）
  }
  function _hgHasHistory(sid) {
    const s = _HG.sessions.find(x => x.sid === sid);
    return !!(s && s.has_history);
  }
  function saveCache() {
    // 只读模式防毒化——RO 渲染的是目标会话 DOM，
    // 此刻入库会把 B 的内容写进 A(_HG.sid) 的快照；RO 中关页/切换路径防御
    if (_HG.readonly) return;
    if (!_HG.sid) return;
    // 旧 innerHTML 快照零读点：不再写新快照，这里只把存量排进 30s 保温销毁
    // （数十 MB ×10 份纯浪费）
    const warm = _HG.cacheWarm || (_HG.cacheWarm = {});
    for (const k of Object.keys(_HG.cache)) {
      if (warm[k]) continue;
      warm[k] = setTimeout(() => {
        delete warm[k];
        delete _HG.cache[k];
      }, 30000);
    }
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
export function set__railRaf(v) { _railRaf = v; return v; }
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
export function set_visBtnEl(v) { visBtnEl = v; return v; }
export function set_visIndEl(v) { visIndEl = v; return v; }

export { _hgHasHistory, _hgSseResetLocal, _hgSyncAudit, saveCache, _codeIO, _dynRaf, _hgActEl, _hgAskDockEl };
export { _hgAttsEl, _hgConn, _hgCostEl, _hgCtxInFlight, _hgCtxPollPending, _hgCwdEl, _hgFileEl, _hgFlow };
export { _hgInput, _hgJumpBtm, _hgLeftNearBottom, _hgListEl, _hgMentionEl, _hgOverlayEl, _hgQ, _hgRailEl };
export { _hgScrollBottom, _hgSearchEl, _hgSendBtn, _hgStateEl, _hgTitleEl, _hgWrap, _railRaf };
export { _subBodyEl, _subPaneEl, _subRes, _subTabsEl, _subX, dynEl, qDrag, queueEl };
export { quoteBodyEl, quoteEl, visBtnEl, visIndEl };
