// harness 共享可变状态 + 状态生命周期工具（v3.0 自 buildClaudeHarnessTab 闭包绑定
// 提升为脚本全局; DOM/查询类初始化赋值仍在 main.js 的 buildClaudeHarnessTab
// 内原位执行,时机不变）
// a151：原 sse.js 批G 退役后仅存的三件状态工具（清场/判史/排空）并入本文件
// ——sse.js 已删（其名源于 V3 旧 SSE 数据链，名不副实；历史实现见 git）

import { _HG } from './base.js';
import { _turnHeadStop, phStopTimer } from './groups.js';
import { _hgPeerLineStop } from './relay.js';
import { endThinking } from './hist.js';
import { closeRun } from './tools.js';
import { _subReset } from './subpane.js';
import { _hgDiag, _hgRailSync } from './main.js';
let _hgWrap;   // wrap → _hgWrap
let _hgConn;   // conn → _hgConn
let _hgQ;   // q → _hgQ
let _hgFlow;   // flow → _hgFlow
let _hgJumpBtm;   // jumpBtm → _hgJumpBtm（v3.2.8 一键跳底浮动钮）
let _hgRailEl;   // railEl → _hgRailEl（v3.2.10 回合导航轨）
let _railRaf = 0;   // rail active 刷新的 rAF 节流牌
let _hgInput;   // input → _hgInput
let _hgAskDockEl;   // askDock → _hgAskDockEl（v3.4.61 ask 面板 dock 容器）
let _hgStateEl;   // stateEl → _hgStateEl
let _hgCostEl;   // costEl → _hgCostEl
let _hgSendBtn;   // sendBtn → _hgSendBtn
let _hgTitleEl;   // titleEl → _hgTitleEl
let _hgCwdEl;   // cwdEl → _hgCwdEl
let _hgAttsEl;   // attsEl → _hgAttsEl
let _hgListEl;   // listEl → _hgListEl
let _hgSearchEl;   // searchEl → _hgSearchEl
let _hgFileEl;   // fileEl → _hgFileEl
let _hgOverlayEl;   // overlayEl → _hgOverlayEl
let _hgMentionEl;   // mentionEl → _hgMentionEl
let _hgActEl;   // actEl → _hgActEl
let _hgScrollBottom;   // scrollBottom → _hgScrollBottom
let _codeIO;
let _hgLeftNearBottom;
let _hgCtxInFlight;
let _hgCtxPollPending;   // 在途期间被请求的补跑（applyModel 立即拉取不被吞）
let _histBusy;
let queueEl;
let quoteEl;
let quoteBodyEl;
let qDrag;
let dynEl;              // v3.3：动态页伪 tab sc（_subDynOpen 懒建赋值；未建=null）
let _dynRaf;
let _subPaneEl;
let _subTabsEl;
let _subBodyEl;
let _subRes;
let _subX;
let visIndEl;
let visBtnEl;

  // a155R2（用户指路：走既有 ⓘ 诊断弹窗——顶栏小圆钮，点击显示版本+
  // 诊断日志流水）：子代理切会话同步观测写进 _hgDiag 环形日志，触发时
  // 静默记录，点 ⓘ 即看。_syncSeen 同状态去重（子引擎每帧状态推进都会
  // 重入点位，不去重会把 60 条诊断刷成同一句）。零行为变化：只记日志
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
    _HG.fetchedBusy = null;   // C组T5：随清场清（防陈旧值误用）
    // 清场：内存态与 DOM 全部作废（switchTo 的重置块同款，供 snapshot/reset 用）
    // v3.5.196：keepDom=true 时跳过 flow 清空（reload 重建用）——旧 DOM 保留
    // 到渲染器原子换入，消除「清场→新内容换入」之间的白屏空窗（用户实锤
    // 「连着两个 300ms 空闲帧=体感卡顿」：原清场先清 DOM 再等 fetch+渲染）
    // v3.5.123：hold 旗随清场（切走的会话若在 hold，回切由 replay 的 turn_hold 重建）
    _HG.hold = false;
    endThinking(); closeRun();
    // v3.4.55（轻审 P4）：清 agents 前运行档案入桶——reset/快照重建路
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
    _turnHeadStop();   // v3.2：回合秒表随清场全收（timer 不随 innerHTML 快照走，不收就漏）
    _HG.rowById = {}; _HG.uidN = 0; _HG.run = null; _HG.grp = null; _HG.histNav = null;
    _HG.subTail = {};   // 批4：subRows/subBlk/subTailSeg 随段退役删；subTail 账本保留
    _HG.histAll = null; _HG.histStart = 0; _HG.histLive = false; _HG.histCursor = 0;
    _HG.archivedTurns = 0;   // v3.5.61：归档轮数随清场归零（切会话由 hist 重算）
    _HG.todos = null; _HG.agents = null; _HG.dyn = null;
    // v3.4.54：识图 pending 线随清场收（switchTo 重置块同款——两处必须同步）
    Object.values(_HG.visionCalls || {}).forEach(_hgPeerLineStop);
    _HG.visionCalls = null;
    _HG.proj = null;   // v3.1：投影随清场作废（snapshot 重放将重建）
    _subReset();
    _HG.think = null; _HG.noScroll = false; _HG.openState = null;
    _HG.stickBtm = true;   // v3.4.67：粘底跟读态随清场复位（重建后默认贴底）
    _HG.histLineTs = 0; _HG.histActTs = 0; _HG.thinkPend = null;   // v3.2.2 ts 账 + v3.2.5 pend 随清场作废
    _HG.prevRowAt = 0; _HG.lastRowAt = 0;   // v3.3.1(F5)：事件时刻账随清场作废
    _HG.echoFast = null; _HG.seq = 0;
    if (!keepDom) _hgFlow.innerHTML = '';
    _hgRailSync();   // v3.2.10：本地清场后收轨（keepDom 时轨随渲染器换入后同步）
  }
  function _hgHasHistory(sid) {
    const s = _HG.sessions.find(x => x.sid === sid);
    return !!(s && s.has_history);
  }
  function saveCache() {
    // v3.5.51（designer B2）：只读模式防毒化——RO 渲染的是目标会话 DOM，
    // 此刻入库会把 B 的内容写进 A(_HG.sid) 的快照；RO 中关页/切换路径防御
    if (_HG.readonly) return;
    if (!_HG.sid) return;
    // v4 唯一管线：旧 innerHTML 快照零读点，只负责把存量（V3 时代遗留）
    // 排进 30s 保温销毁——不再写新快照（内存批定调，数十 MB ×10 份纯浪费）
    const warm = _HG.cacheWarm || (_HG.cacheWarm = {});
    for (const k of Object.keys(_HG.cache)) {
      if (warm[k]) continue;
      warm[k] = setTimeout(() => {
        delete warm[k];
        delete _HG.cache[k];
      }, 30000);
    }
  }

// ---- 共享可变状态的写入口（全盘模块化阶段 3）----
// 原 存取器 被别的文件直接赋值；ESM 的 import 绑定只读，写入必须经
// 这些函数。读取走上面的 export（live binding）。setter 名 = set_ + 变量名；返回 v——
// 赋值表达式出现在逗号表达式 / if 条件里时，表达式的值与原来相同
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
export function set__histBusy(v) { _histBusy = v; return v; }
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

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { _hgHasHistory, _hgSseResetLocal, _hgSyncAudit, saveCache, _codeIO, _dynRaf, _hgActEl, _hgAskDockEl };
export { _hgAttsEl, _hgConn, _hgCostEl, _hgCtxInFlight, _hgCtxPollPending, _hgCwdEl, _hgFileEl, _hgFlow };
export { _hgInput, _hgJumpBtm, _hgLeftNearBottom, _hgListEl, _hgMentionEl, _hgOverlayEl, _hgQ, _hgRailEl };
export { _hgScrollBottom, _hgSearchEl, _hgSendBtn, _hgStateEl, _hgTitleEl, _hgWrap, _histBusy, _railRaf };
export { _subBodyEl, _subPaneEl, _subRes, _subTabsEl, _subX, dynEl, qDrag, queueEl };
export { quoteBodyEl, quoteEl, visBtnEl, visIndEl };
