// harness main():buildClaudeHarnessTab——会话页的装配入口（建 wrap、挂骨架、登记入口表）。
import { ICO16 } from '../core/icons.js';
import { apiPost, connections, showBanner, tabs, termArea } from '../core/util.js';
import { _initTabDrag, registerTabKind, switchTab, tabSignal } from '../core/tabs.js';
import { onUiAction } from '../core/sense.js';
import { harnessSnipStart } from './snip.js';
import { DocView, _subDocOpenTids } from '../doc/view/index.js';
import { HgState } from './hgstate.js';
import { _hgPollStart } from './hgpoll.js';
import { _hgConn, set__hgConn, set__hgCtxInFlight } from './state.js';
import { nodes, bindNode } from './domrefs.js';
import { _HARNESS_IMG_EXT, _HG, _UI, _harnessRelTime } from './base.js';
import { V4Main } from './v4main.js';
import { copyText, openLightbox, resetCodeIO } from './ask-md.js';
import { askExtra, askPage, askPick, askSubmit } from './ask/host.js';
import { _hgCtxPoll, _hgDrawCtxRing, ctxRingHost, setBusy } from './fx.js';
import { _hgQueueKey, _hgSessBind, dropFreshSession, queueOf, queuePadAfter, queuePush,
  queueReorder, refreshSessions, setQuote, setQueue, showWelcome, switchTo } from './sessions.js';
import { _subDrop, _subReopen, capsuleDirty, capsuleView, renderSideStatus } from './panel.js';
import { timeout } from '../core/timers.js';
import { _SUB_DYN, _sub,
  _subActivate, _subBindResize, _subDirEnsure,
  _subDynEnsure, _subDynOpen, _subIsPseudo,
  _subThinkPollTick, _subUserOpenMark } from './subpane.js';
import { _skillDesc, _skillZhSync, applyModel, dispatch, handleHistoryKey,
  handleSlashKey, newChat, send, sendRefusedByTeam, slashMenuUpdate, slashPick, stopGen } from './chatctl.js';
import { closePop, handleMentionKey, openPop, renderOverlay,
  selectMention, updateMention, uploadFiles } from './input-fx.js';
import { _HG_PERMS, _HG_THINKS, _hgCwdHist, fetchModels,
  setProj } from './chips.js';
import { mcpPoll, mcpPopOpen, mcpStateRefresh } from './mcp-pop.js';
import { openSubagentCfg } from './managers.js';
import { openModal } from './pop/modalroot.js';
import { RecoverModal } from './page/recover.js';
import { _harnessClose, hgProxyRefreshState, mountSideExtras } from './shell.js';
import { skRepoOpen } from './skills.js';
import { teamBack, teamMount, teamOf, teamOpen, teamToggle } from './teampanel.js';
import { pageMount } from './page/host.js';
import { harnessPerm } from './uistate.js';
import { buildProxyTab } from '../net/proxy-panel.js';
import { toBottom } from './scrollbtm.js';
import { mentionList } from './teamdirect.js';

// ---- 闭包内赋值的导出：ESM 的 import 绑定只读，跨文件写入经这里提升为
// 模块顶层的 let（赋值处直接 `X = …`；读走下方 export 的 live binding）
let _APP_VER;
let _hgDiag;
let _hgOpenModelPop;
let harnessAddFilesByPath;

// 消息的宿主与正文容器（右键引用 _hgQuoteOf 按它认行）：旧画法（.h-msg / .h-bubble）和新画法（.fl-*）的类名都列上，
// 新旧两套画法同屏只会有一套的 DOM，另一套的选择器落空。
// 新画法的回复宿主上还挂着操作栏（复制、回滚、模型名、时刻），正文只能取正文那一块。
const _MSG_USER = '.h-msg.user, .fl-user';
const _MSG_ASST = '.h-msg.asst, .fl-text';
const _asstBody = (m) => (m && m.querySelector('.h-bubble, .fl-md')) || m;
// 会话页的周期请求：要做的事散在各模块里，这里把真身交给 hgpoll.js 去排；
// 全部挂在标签页的销毁信号上，关标签页即全停
function _hgPollBoot() {
  const signal = tabSignal(_hgConn);
  _hgSessBind(signal);   // 会话列表的刷新（轮询与各处事件触发的都走它）认同一把销毁信号
  _hgPollStart(signal, {
    sessions: (live) => refreshSessions(live),
    ctx: (live) => _hgCtxPoll(live),
    subTail: () => _subThinkPollTick(),
    busyWanted: () => !!_HG.sid && !!_HG.v4Cur,
    fetch: () => fetch('/api/harness/sessions').then((r) => r.json()),
    sid: () => _HG.sid,
    busy: () => _HG.busy,
    setBusy: (on, since) => setBusy(on, since),
  });
}

// 右侧分屏的 tab 条（subpane/tabs.jsx 的 SubTabs）：点一格切过去、点格上的 ✕ 关掉它
export function subTabClose(tid) {
  const wasRun = !!(_sub.tabs[tid] && _sub.tabs[tid].run);   // 运行态要在 drop 之前取（drop 后档案即散）
  _subDrop(tid);
  if (wasRun) showBanner('已关闭视图——任务继续后台运行，可在面板子代理区重新打开', 3200);
}
export function subTabPick(tid) {
  if (_subIsPseudo(tid)) _sub.manual = true;   // 用户点伪 tab 来看：回合终结不该把分屏收走
  // 文档面板的伪 tab 由 docview 懒建——_subActivate 对未注册的 tid 静默早退
  if (_subDocOpenTids && _subDocOpenTids.indexOf(tid) >= 0 && !_sub.tabs[tid]) {
    try { if (typeof DocView.openDocOpenTab === 'function') DocView.openDocOpenTab(); } catch (_) {}
    return;
  }
  _subActivate(tid);
}

function buildClaudeHarnessTab(opts = {}) {
  for (const pid in connections) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === 'harness') { switchTab(pid); return; }
  }
  const portId = 'harness:gui';
  const tab = document.createElement('div');
  tab.className = 'tab';
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico claude-ico"></span><span class="label">Claude 对话</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => { if (e.target.classList.contains('close')) { e.stopPropagation(); _harnessClose(portId); return; } switchTab(portId); };

  const wrap = document.createElement('div');
  wrap.className = 'term-area';
  wrap.dataset.portId = portId;
  wrap.style.display = 'none';
  bindNode('wrap', wrap);
  // 整棵骨架由 React 根画（page/frame.jsx）：pageMount 在入口表备齐之后调（见下）
  const es = termArea.querySelector('.empty-state');
  if (es) es.remove();
  tabs.insertBefore(tab, tabs.querySelector('.tab-bar-actions'));
  _initTabDrag(tab);
  termArea.appendChild(wrap);
  // 开启 Claude 联动：确保重试代理在跑（无则后台拉起无 headroom 的轻量
  // 代理，30s 未就绪自动回退直连）。fire-and-forget，不阻塞 tab 打开。
  fetch('/api/proxy/ensure', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{"for_claude":true}' }).catch(() => {});
  setTimeout(hgProxyRefreshState, 300);
  // 可选功能模块登记的侧栏入口在面板 DOM 就位后注入（模块晚于面板加载的，它自己
  // 往已有的槽位里补——见 shell.js 的 addSideExtras）

  set__hgConn({
    portId,
    meta: { kind: 'harness', label: 'Claude 对话', cwd: '' },
    tab, wrap: wrap,
    sse: null, onResumePoll: null,
  });
  connections[portId] = _hgConn;
  _HG.conn = _hgConn;
  _HG.atts = [];
  _HG.attsBy = {};   // 未发送附件按会话暂存（切走存/切回恢复，用户实锤丢图）
  _HG.sid = null;
  _HG.title = '新会话'; _HG.hdrCwd = '';
  _HG.histNav = null; _HG.mention = null;
  switchTab(portId);

  // 粘底标志是会话页公共的（用户实锤「如果我已经在底，所有输出都必须渲染到底」）：建面板时先当作贴着底，之后只由会话流
  // 跟着底部走的那个状态写（flow/follow.js，经 flow/convhost.js），切会话时复位。别处不许按「离底多远」另判一套——两个
  // 写入者口径不一，公共标志就跟真实的跟随状态对不上（用户点开一行、跟随撒了手，公共标志却还写着贴着底）
  _HG.stickBtm = true;
  // （用户实锤「F12 没反应」）：WebView2 无 DevTools——页面内诊断
  // 系统。全局环形日志（最近 60 条，时间+标签+消息），顶栏 ⓘ 钮点击弹出。
  // 重建/重渲/审计/自愈全路径埋点，替代控制台排查切回丢失问题
  _HG.diag = [];
  _hgDiag = function(tag, msg) {
    try {
      var t = new Date();
      var ts = ('0' + t.getHours()).slice(-2) + ':' + ('0' + t.getMinutes()).slice(-2) + ':' + ('0' + t.getSeconds()).slice(-2);
      (_HG.diag = _HG.diag || []).push('[' + ts + '] ' + tag + ' · ' + msg);
      if (_HG.diag.length > 60) _HG.diag.shift();
    } catch (_) {}
  };
  _hgDiag('boot', (window._HG_VER || 'v?') + ' 会话页构建完成');
  // +（用户拍板「harness 版本与工具版本分离」）：静态 _HG_VER 仅首屏
  // 兜底，启动即拉单一源覆盖（bump 只改 src/harness/__init__.py 一处）；
  // 工具发版版本（APP_VERSION）一并取回供 ⓘ 双行显示
  fetch('/api/harness/version').then(r => r.json()).then(j => {
    if (!j || !j.ok || !j.harness) return;
    window._HG_VER = 'v' + j.harness;
    _APP_VER = j.app || '';
  }).catch(() => {});
  // （用户令「harness 的这个完全由 log 系统取代，ⓘ 标记可以删了」）：
  // 顶栏 ⓘ 诊断按钮删除——职能由后端 log 系统取代（启动行打 harness+工具
  // 双版本，流水经 console hook/worker 回传进 backend_log）。_hgDiag 环形
  // 缓冲与版本 fetch 保留（其余埋点/_HG_VER 消费者仍依赖）。
  // ==================== markdown / 代码块 ====================
  // 懒高亮：代码块进视口才增强+高亮（IntersectionObserver 单例，滚到
  // 哪亮到哪；懒抽屉点开时其内容也经此通道——挂在视口内的即刻触发）
  resetCodeIO();

  // ==================== 附件 chip / 图片预览 ====================

  // ==================== 上下文用量环（问题4：替代金额显示）====================
  // 口径：别把 result 事件 usage 的 input+cache_read+cache_creation
  // +output 相加当「上下文用量」——那算的是**本轮消耗量**；cache_read 是缓存
  // 命中的读取量，一轮十几万属正常且便宜，多轮对话里它必然累积撞满窗口，于是
  // 环恒为满环、橙色警示恒亮（用户实测标题「上下文 5941.0K / 200.0K tokens（100%）」,
  // 5941K ≈ 本会话 30 轮的 Σ）。一个恒满的指标等于没有指标。
  // 真正该表达的是「离上限还有多远」= 最近一轮喂进模型的输入总量
  // （input + cache_read + cache_creation；output 是产出，不占输入窗口）。
  // 窗口取 modelUsage.<model>.contextWindow（CLI 权威值），缺失回退 256K。
  // 切回旧会话/重开 tab 时 result 事件不重放，故按 sid 持久化恢复。

  // 上下文用量的在途标志归零；每 5 秒的拉取与忙闲自愈在 _hgPollBoot
  set__hgCtxInFlight(false);

  fetch('/api/harness/models').then(r => r.json())
    .then(j => {
      if (!j || !j.ok) return;
      _HG.models = j;
      // 预取回来时当前会话若已切入且 model=None（跑的是默认模型），
      // 补显示默认名——switchTo 时 _HG.models 可能还没到，chip 空过一次
      const s = _HG.sessions.find(x => x.sid === _HG.sid);
      const sm = (s && s.model) || j.default;
      if (sm && !_HG.model) _HG.model = sm;
    })
    .catch(() => {});

  // ==================== 会话列表 ====================

  // ==================== 消息排队（，参考 ZCode 交互）====================
  // 当前回复执行中继续输入 → 不再被「正在回复中」拦下，而是排进队列：
  // 输入卡上方出现排队条（⠿ 草稿缩略 + ↑立即 / ✎编辑 / 🗑删除），当前
  // 回复结束（result/interrupted → setBusy(false)）自动依序发送。
  // 队列按 sid 隔离，切会话各看各的。条由组件按界面状态画（composer/queue.jsx 的 QueueBar），
  // 条目上的动作在下面的 queueAct，经 pageOn 交进去
  // ==================== 引用消息（，微信同款）====================
  // 右键消息气泡 → 「引用」→ 输入卡上方出引用条（只读，✕ 取消）→ 发送时
  // 拼成「[引用 xx 的消息]…[我的问题]…」——引用内容随消息落转写，AI 能
  // 同时看到被引原文和用户新表达，历史回看也完整。条由组件按界面状态画
  // （composer/upper.jsx 的 QuoteBar），取消经 pageOn 交进去。
  // 右键的那一行要不要给引用、引用的是谁、引什么：只认右键命中的正文行本身（用户实锤「离老远都能出现」）——
  // 思考段、工具行、空白不回落到别的回复上。用户气泡取发送原文；AI 正文剔除按钮再取文本，不混进「复制」等字样
  function _hgQuoteOf(node) {
    const m = node && node.closest ? node.closest(_MSG_USER + ', ' + _MSG_ASST) : null;
    if (!m) return null;
    const own = ((m.dataset && m.dataset.rtext) || '').trim();
    if (own) return { who: m.closest(_MSG_USER) === m ? '我' : 'AI', text: own, el: m };
    const b = _asstBody(m);
    if (!b) return null;
    const c = b.cloneNode(true);
    c.querySelectorAll('button').forEach((x) => x.remove());
    const body = (c.innerText || c.textContent || '').trim();
    return body ? { who: 'AI', text: body, el: m } : null;
  }
  // 排队条目上的三个动作（排队条是组件画的，按钮点了经 on.queueAct 交进来；i 是条目在当前这一桶里的下标）
  function queueAct(act, i) {
    const key = _hgQueueKey(), arr = queueOf(key);
    if (i >= arr.length) return;
    // 队列条目操作全部走服务端账本（本地删只是乐观 UI）：对账靠投影状态帧里的
    // 全量队列（v4paint.js 经 setQueue 整份换这一桶）——POST 没成功时账本里条目还在，
    // 之后哪个状态帧带全量队列，它就跟着回到列表里。条目对象显式传参，不按下标
    // 回读：splice 之后再读 arr[i]，读到的是下一条或 undefined（单条队列的删除
    // 空转不发，多条队列误发下一条的 id）（用户实锤「编辑掉的测试1 复活在待发送区
    // 又被发出」）；edit 在后端是消去这一条（URL 没有 edit 动作），上报时按 del 发
    const it = arr[i];
    if (it.id) {
      apiPost('/api/harness/queue_act',
              Object.assign({ sid: _HG.sid, id: it.id, act: act === 'edit' ? 'del' : act }),
              { label: '队列操作失败' });
    }
    if (act === 'del') {
      setQueue(key, arr.filter((_, k) => k !== i));
    } else if (act === 'edit') {
      setQueue(key, arr.filter((_, k) => k !== i));
      nodes.input.value = it.text || '';
      renderOverlay(nodes.input.value, teamOf(_HG.sessions, _HG.sid));
      if ((it.images || []).length || (it.files || []).length)
        showBanner('附件不随草稿返回，请重新添加', 3000, true);
      nodes.input.focus();
    } else if (act === 'now') {
      // 立即发送=提到队首+中断当前回合（后端回合终结泵自然先发它）
      setQueue(key, [it].concat(arr.filter((_, k) => k !== i)));
      stopGen();               // interrupted → 后端 _turn_end → 800ms 泵发队首
    }
  }
  // ---- 子代理模型名（起跑预显示；实跑模型由子代理 assistant 事件覆盖）----
  HgState.set('agentModelsTried', false);   // 只拉一次（失败允许重试）
  // 手动重开子代理实时窗格（面板运行中条目 / 消息流子代理行点击入口）
  // 已完成且带 agentId 的代理 → 回放窗格（数据源转写，历史也能看）；
  // 切会话后档案丢失 → 提示语更新为回放口径
  // 摘除一个窗格 tab（协作包装误开/超限让位共用）——内容、
  // 序表、激活态一并清；最后一个 tab 顺带收起窗格

  // ==================== 子代理实时窗格 ====================
  // 主会话派 Agent(dev/reviewer/executor…) 时，聊天区右侧自动弹出可调宽窗格，
  // 按 parent_tool_use_id 精确分流显示各子代理的实时文本/工具调用（并行多开
  // 分 tab）。定位：临时实时镜像视图——主 flow 的灰色 sub 行照旧保留（历史
  // 完整性不动），回合终结窗格收起（主 flow 是唯一持久记录处）。
  // 子窗格 tab 条的滚轮横向滚动（滚动容器是父级 .hg-sub-head；无溢出或已到边时不吞滚轮）——由 pageOn.node('subTabs') 挂
  function subTabsWheel(e) {
    const sc = nodes.subTabs && nodes.subTabs.parentElement;
    if (!sc) return;
    const max = sc.scrollWidth - sc.clientWidth;
    if (max <= 0) return;
    const d = (Math.abs(e.deltaY) >= Math.abs(e.deltaX)) ? e.deltaY : e.deltaX;
    if ((sc.scrollLeft <= 0 && d < 0) || (sc.scrollLeft >= max - 1 && d > 0)) return;
    sc.scrollLeft += d;
    e.preventDefault();
  }
  _HG.subTail = {};        // agentId → 已消费字节 offset（subpane.js 的 _subTailFeed 追转写尾部时记账）
  // 占位窗格里的代码块复制钮（会话流画的窗格与目录页的目录行自带点击处理）——由 pageOn.node('subBody') 挂；
  // 动作与宿主入口共用 flowAct.copyCode（一份实现）
  function subBodyClick(e) {
    const cp = e.target.closest('.hg-code-copy');
    if (!cp) return;
    const codeBox = cp.closest('.hg-code');
    const code = codeBox && codeBox.querySelector('pre > code');
    if (code) flowAct.copyCode(cp, code.textContent.replace(/\n$/, ''));
  }
  // 收窗格的 ✕（骨架上的按钮经 pageOn.subClose 交进来）
  function subClose() {
    if (nodes.subPane) nodes.subPane.style.display = 'none';
    _HG.subOpen = false;
    _sub.manual = false;   // 手动关即退出「回合终结不自动收起」模式
    // 用户亲手收起 = 本会话明确要关着（切回来不得自动弹）
    try { _subUserOpenMark(_HG.sid, false); } catch (_) {}
  }
  // 胶囊点了（capsule/capsule.jsx 经 on.capsuleClick 交进来）——分屏唯一开关，四分支状态机：
  // ① 有运行中子代理 → 直达最新派发代理的实况 tab（联动保留，_subReopen 内
  //    自带 _subShow+manual=true）；
  // ② 分屏未开 → 开分屏激活「动态」伪 tab（_subDynOpen 懒建）；
  // ③ 动态页激活中再点 → 收分屏（manual 复位，同 ✕ 语义）；
  // ④ 分屏开着但在他 tab（纯自动实况等，动态页未建）→ 切回/补建动态页。
  // try/catch 兜底：分屏 DOM 缺失等异常不阻断后面的装配
  function capsuleClick() {
    try {
      const agents = _HG.agents || {};
      const runTids = Object.keys(agents)
        .filter(k => !((agents[k] || {}).done))
        .sort((a, b) => ((agents[a].t0 || 0) - (agents[b].t0 || 0)));
      // （用户批注「多个子代理时，点一下 全部打开(所有子代理)」）：
      // 运行中的全部逐个 _subReopen（每个全量铺底+续流），最终激活最新
      // 派发的（循环内逐次 activate，最后一个胜出）；tab 上限 6 逐出旧照旧
      // 状态（动态页）也要在场——只建目录/版本会漏状态
      if (runTids.length) { for (const t of runTids) _subReopen(t); _subDirEnsure(); _subDynEnsure(); return; }
      if (!_HG.subOpen) { _subDynOpen(); _subDirEnsure(); return; }
      if (_sub.active === _SUB_DYN) {
        if (nodes.subPane) nodes.subPane.style.display = 'none';
        _HG.subOpen = false;
        _sub.manual = false;
        // 胶囊二次点击 = 用户收起，记关闭意图
        try { _subUserOpenMark(_HG.sid, false); } catch (_) {}
        return;
      }
      // _subActivate 对未注册 tab 静默早退——动态页未建时必须走 _subDynOpen
      if (!_sub.tabs[_SUB_DYN]) { _subDynOpen(); _subDirEnsure(); return; }
      _sub.manual = true;
      _subActivate(_SUB_DYN);
      _subDirEnsure();
    } catch (_) {}
    capsuleDirty();                     // 兜底路径也收敛视觉态（展开态 / 提醒脉冲）
  }
  try { localStorage.removeItem('hg-dyn-caps'); } catch (_) {}   // 清旧面板偏好残留（不再读取，留着无害）

  // 胶囊展开后的「打开文件」是一个**伪 tab**（用户令）
  // （__docopen__，与动态/目录同级），面板内容在 web/js/doc/view/harness-pane.js
  // 的 _subDocOpenEnsure。胶囊的展开链由 subpane.js 的 _subDynOpen 负责补建它。


  // 发送核心在 chatctl.js 的 dispatch（手动发送、编辑重发、内建命令走同一条路）：restoreInput=true 时失败把文本放回输入框；
  // 内建命令传 false（文本是固定命令，不用放回）。
  // ==================== 内建斜杠命令====================
  // harness 跑的是 claude -p headless：CLI 的交互式命令（/resume /clear…）
  // 到不了进程。输入 / 开头且命中下表 → 前端本地执行（不排队、不发后端，
  // busy 时也即时生效）；其余 /xxx 照常发送，技能/项目自定义命令不受影响。
  // CLI 纯交互命令——harness 跑的是 claude -p（headless 无 TTY），
  // 这些命令进去没有渲染面，直接发送只会被模型当普通文本白白消费一轮
  // 回复。本地拦下说明去向，不进对话。
  // 从模型菜单点击分支抽出——/model 名 复用同一条切换路径
  // 输入 / 前缀即弹 CLI 式命令菜单：内建命令 + 技能一起过滤，↑↓ 选择、
  // Enter/Tab 执行、Esc 关闭；继续打字收窄，出现空格/其他内容即关
  // ==================== 技能中文描述（「技能需要翻译」）====================
  // 菜单文案读后端 /skills 的 desc 字段——接错字段名（description）时
  // 描述整体落空，菜单只剩命令名。这里顺带给常见
  // 英文技能配中文一句话说明（命中优先显示；未命中的显示原 desc，
  // 用户自装的中文技能天然中文）。
  // 「技能需要翻译」长期方案：静态映射兜底常见技能；新装技能的英文
  // desc 由后端调 settings.json 配的模型翻译，落数据目录的
  // skill_zh_cache.json 持久缓存——零人工维护，缓存命中后零延迟。

  // 顶栏与输入卡里交给 React 的那几块：槽在骨架（page/frame.jsx）里，画法在 composer/；点了之后做什么从这里交进去
  // 弹层开着时再点同一个 chip 是关上
  const popOpens = {
    perm: (el) => permPopOpen(el), think: (el) => thinkPopOpen(el), model: (el) => modelPopOpen(el),
    skill: (el) => skillPopOpen(el), mcp: (el) => mcpPopOpen(el),
  };
  let overlayEl = null;   // 输入框衬底的节点（InputOverlay 挂上经 overlayEl 入口交进来、卸掉交回 null）：只本文件用
  // 交给骨架（page/frame.jsx）的入口表：各槽组件的点击 + 骨架自己的按钮 / 输入框 / 节点回调
  const pageOn = {
    send: () => { _HG.busy ? stopGen() : send(); },
    ringEl: ctxRingHost,
    att: () => nodes.file.click(),
    snip: () => harnessSnipStart && harnessSnipStart(false),
    team: () => teamToggle(),
    pop: (kind, el) => { if (_HG.pop === kind) { closePop(); return; } popOpens[kind](el); },
    beforeMore: closePop,
    // 菜单项：附件、截图直接做；其余走弹层，锚点是「⋯」按钮（窄屏下原 chip 被藏起来、矩形全是 0）
    moreItem: (kind, anchor) => {
      if (kind === 'att') { nodes.file.click(); return; }
      if (kind === 'snip') { harnessSnipStart && harnessSnipStart(false); return; }
      if (popOpens[kind]) popOpens[kind](anchor);
    },
    // 输入卡的头、附件条、引用条
    projPop: (el) => projPopOpen(el),
    memberBack: () => teamBack(),
    // 标题行的成员 tab 条（composer/topbar.jsx 的 TeamTabs）：点一个成员切过去，末尾那颗开任务管理面板
    teamPick: (sid) => switchTo(sid),
    teamPanel: () => teamOpen(),
    // 右侧分屏的 tab 条（subpane/tabs.jsx 的 SubTabs）：点一格切过去、点格上的 ✕ 关掉它
    subTabPick, subTabClose,
    attRemove: (i) => { _HG.atts = _HG.atts.filter((_, k) => k !== i); },
    attPreview: (url) => openLightbox(url),
    quoteClear: () => setQuote(null),
    // 排队条（composer/queue.jsx 的 QueueBar）：条目上的动作、拖动排序松手、画完之后量高补留白
    queueAct,
    queueReorder,
    queuePad: queuePadAfter,
    // 提问卡（ask/card.jsx 的 AskDock）：选项、翻页、自由输入落成草稿，提交 / 忽略
    askPick, askPage, askExtra, askSubmit,
    // 「回到最新」钮（composer/jumpbtm.jsx 的 JumpBtm）：点了滚到底
    toBottom,
    // 斜杠命令的结果卡落进 DOM 之后回底（page/syscards.jsx 的 layout effect 调；贴底才滚，见 scrollbtm.js）
    cardsLanded: () => toBottom(),
    // 会话动态胶囊（capsule/capsule.jsx 的 Capsule）：要样子、点了
    capsuleView, capsuleClick,
    // 弹层（pop/layer.jsx 与各内容组件）：点了哪一项、点到哪里不关、技能项右边的说明
    popPick, popClose: closePop,
    popKeep: (t) => !!(t && t.closest && (t.closest('.hg-pop') || t.closest('.hg-chip') || t.closest('.hg-proj'))),
    skillDesc: (s, n) => _skillDesc(s).slice(0, n),
    // MCP 弹层（pop/mcp.jsx）：数据挂着时自己拉；开着哪个页签记进界面状态
    mcpPoll, mcpSheet: (k) => { _HG.mcpSheet = k; },
    // @ 引用下拉（pop/mention.jsx）：点了合并后那张表的第几项
    mentionPick: (i) => { if (_HG.mention) selectMention(mentionList(_HG.mention)[i]); },
    // 输入框的衬底（composer/overlay.jsx）：节点交进来、卸掉时交回 null
    overlayEl: (el) => { overlayEl = el; },
    // 骨架上的按钮与输入框（page/frame.jsx）
    newChat,
    recoverOpen,
    subagentCfg: () => openSubagentCfg(),
    skillsRepo: () => skRepoOpen(),
    proxyOpen: () => buildProxyTab(),
    subClose,
    inputKey,
    inputChanged,
    inputScroll,
    inputPaste,
    fileChange,
    // 右键引用菜单（page/ctxmenu.jsx）：点了「引用此消息」写引用条并收起；点外面 / Esc / 缩放关
    ctxClose: () => _UI.set({ ctxMenu: null }),
    ctxQuote: () => {
      const m = _UI.get().ctxMenu;
      _UI.set({ ctxMenu: null });
      if (m) setQuote({ who: m.who, text: m.text });
    },
    // 原生节点交回：分屏的几个节点挂拖动 / 滚轮 / 复制钮
    node(key, el) {
      if (key === 'flow') bindNode('flow', el);
      else if (key === 'input') bindNode('input', el);
      else if (key === 'rail') bindNode('rail', el);
      else if (key === 'file') bindNode('file', el);
      else if (key === 'subPane') bindNode('subPane', el);
      else if (key === 'subBody') { bindNode('subBody', el); if (el) el.onclick = subBodyClick; }
      else if (key === 'subRes') { if (el) _subBindResize(el); }
      else if (key === 'subTabs') { bindNode('subTabs', el); if (el) el.addEventListener('wheel', subTabsWheel, { passive: false }); }
      else if (key === 'inputCard') bindNode('inputCard', el);
    },
  };
  pageMount(wrap, pageOn);
  // 会话流里的按钮与正文链接的动作（全换组件事件）：经 V4Main 注册到 conversation 的 hooks 上（主窗与子窗格都并上）
  const flowAct = {
    msgCopy(btn, text) {
      const t = String(text || '').trim();
      if (!t) return;
      Promise.resolve(copyText(t)).then((ok) => {
        if (!ok) return;   // 复制失败不亮 ✓
        btn.textContent = '✓';
        timeout(() => { btn.innerHTML = ICO16.clipboard; }, 900);
      });
    },
    msgResend(row) {
      // Agent Teams：成员会话只听负责人的——重发是 send 与 dispatch 之外的第三个入口（忙时直接进排队账本）
      if (sendRefusedByTeam()) return;
      const text = String((row && row.text) || '');
      const images = (row && row.images) || [];
      const files = (row && row.files) || [];
      if (_HG.busy) queuePush({ text, images, files });
      else dispatch(text, images, files, true);
    },
    msgEdit(row) {
      const images = (row && row.images) || [];
      const files = (row && row.files) || [];
      nodes.input.value = String((row && row.text) || '');
      nodes.input.style.height = 'auto';
      nodes.input.style.height = Math.min(nodes.input.scrollHeight, 200) + 'px';
      renderOverlay(nodes.input.value, teamOf(_HG.sessions, _HG.sid));
      const named = (p, isImg) => ({ name: String(p).split(/[\\/]/).pop(), path: p, size: 0, isImg });
      _HG.atts = images.map((p) => named(p, true)).concat(files.map((p) => named(p, false)));
      nodes.input.focus();
      toBottom();
    },
    async msgRewind(btn, anchor, anchorTs) {
      if (_HG.busy) { showBanner('AI 正在回复，结束后再回滚', 2400, true); return; }
      if (!_HG.sid) { showBanner('当前没有活动会话', 2000, true); return; }
      if (!anchor) { showBanner('这条消息没有回滚锚点', 2400, true); return; }
      btn.disabled = true;
      // 被点回复的时刻（流式首字 + 生成时长 = 定稿时刻，与转写 timestamp 同口径）：同前缀的重复回复就近匹配
      const ats = Number(anchorTs) || 0;
      const body = ats ? { sid: _HG.sid, anchor, anchor_ts: ats } : { sid: _HG.sid, anchor };
      try {
        const r = await fetch('/api/harness/rewind', { method: 'POST',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        const j = await r.json();
        if (!j.ok) { showBanner('回滚失败：' + (j.err || '未知'), 3600, true); return; }
        showBanner(j.msg, 3600);
        // v4-only：回滚换代走 epoch——强制重对齐（重订阅不带水位）让服务端用快照接管
        const _c = _HG.v4Cur;
        if (_c && _c.sid === _HG.sid && !_c.store._closed) _c.store.realign();
      } catch (err) { showBanner('回滚失败：' + err, 3000, true); }
      finally { btn.disabled = false; }
    },
    copyCode(btn, text) {
      Promise.resolve(copyText(text)).then((ok) => {
        if (!ok) return;
        const orig = btn.textContent;
        btn.textContent = '✓';
        timeout(() => { btn.textContent = orig; }, 1500);
      });
    },
    openDocLink(el) { _hgDocLinkOpen(el); },
    openImg(url) { if (url) openLightbox(url); },
    quoteMenu(e) {
      const q = _hgQuoteOf(e.target);
      if (!q) return;
      e.preventDefault();
      _UI.set({ ctxMenu: { x: e.clientX, y: e.clientY, who: q.who, text: q.text } });
    },
    teamGo(msid) { if (msid) switchTo(msid); },
  };
  V4Main.setFlowHooks(flowAct);
  mountSideExtras(wrap);
  // Agent Teams：标题行成员 tab 条、输入卡的团队开关与成员置灰——容器由骨架画，布线与登记在 teampanel.js
  teamMount();
  renderSideStatus();                    // 骨架已挂上（nodes.input 就位）：刷一遍派生态（如重开 tab 恢复现场）

  // ---- 键盘链（源 useChatComposerState：命令菜单 → mention → 历史 → Enter）----（输入框的 JSX 事件经 pageOn 调这里）
  function inputKey(e) {
    if (handleMentionKey(e)) return;                    // @ 下拉优先
    if (handleSlashKey(e)) return;                      // / 命令菜单次之
    // isComposing：React 合成事件只在 nativeEvent 上带这个标志，原生事件在顶层（两种形态都认）
    if (e.key === 'Enter' && !e.shiftKey && !(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing))) {
      e.preventDefault(); send(); return;
    }
    if (handleHistoryKey(e)) return;                     // ↑↓ 历史
    if (e.key === 'Escape' && _HG.busy) { e.preventDefault(); stopGen(); }
  }
  function inputChanged() {
    nodes.input.style.height = 'auto';
    nodes.input.style.height = Math.min(nodes.input.scrollHeight, 200) + 'px';
    const team = teamOf(_HG.sessions, _HG.sid);
    updateMention(team);
    renderOverlay(nodes.input.value, team);   // 高亮层按当前会话的团队位置标「会被送达的 @ 记号」
    slashMenuUpdate();          // / 前缀弹内建命令+技能菜单
  }

  // ---- 输入历史（源 useInputHistory：空框 ↑ 回溯、到底恢复 draft）----

  // ---- @ 文件引用：触发 / 下拉 / 键盘 / 插入 / 高亮都在 input-fx.js，下拉与衬底是 React 画的 ----
  // 已引用的路径表跨会话要清空。它是 input-fx.js 的闭包常量，switchTo/newChat/_harnessClose 都够不到，
  // 不清空的话：在会话 A 用 @ 引用过文件后切到 cwd 完全不同的会话 B，衬底的
  // 路径高亮仍按 A 的路径匹配（串味）。所有切会话/新建入口统一调 _hgMentionReset。
  // 衬底是输入框的镜像层：同字体同内边距、文字透明，只给 @ 引用过的路径与会被送达的 @岗位名衬底色；输入框的文字
  // 叠在上面。它的节点经入口表交给这里——输入框滚动时同步衬底的滚动位置
  function inputScroll() { if (overlayEl && nodes.input) { overlayEl.scrollTop = nodes.input.scrollTop; overlayEl.scrollLeft = nodes.input.scrollLeft; } }

  // ==================== 附件 ====================
  // 附件条由组件按界面状态画（composer/upper.jsx 的 AttBar）；移除、看大图经 pageOn 交进去。
  // 内置截图：公共入口是工具级模块 web/js/harness/snip.js 导出的
  // harnessSnipStart（用户定调：截图不局限 Claude——确认后复制剪贴板必有，
  // Claude 对话在场才顺带挂附件）。📷 按钮走等比适配路径（不切窗口）。
  function fileChange() { uploadFiles([...nodes.file.files]); nodes.file.value = ''; }
  function inputPaste(e) {
    const fs = [...(e.clipboardData?.files || [])].filter(f => f && f.size);
    if (fs.length) { e.preventDefault(); uploadFiles(fs); }
  }
  // 按磁盘路径直接加附件（拖拽进对话 tab 的文件走这——文件已在盘上，
  // 无需上传复制，Claude 直接 Read 原路径）。图片限 20MB（防撑爆上下文），
  // 其他类型不限（大日志让 Claude 自己 Read 更合理）。
  harnessAddFilesByPath = async (paths) => {
    const add = [];
    for (const p of (paths || [])) {
      const name = String(p).split(/[\\/]/).pop() || 'file';
      const isImg = _HARNESS_IMG_EXT.test(name);
      if (isImg) {
        try {
          const j = await (await fetch('/api/file_info', {method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({path: p})})).json();
          if (j.ok && j.size > 20 * 1024 * 1024) {
            showBanner(`「${name}」超过 20MB，跳过`, 3000, true); continue;
          }
        } catch(_) {}
      }
      add.push({name, path: p, size: 0, isImg});
    }
    if (add.length) {
      _HG.atts = _HG.atts.concat(add);
      showBanner(add.length === 1 ? '已加为对话附件（发送时随消息带上）' : `已加 ${add.length} 个附件`, 2500);
      if (nodes.input) nodes.input.focus();
    }
  };

  // ==================== popover（技能/模型）====================
  // 弹层开着的主体抽成函数：窄屏「⋯」菜单里点同名项时要复用同一套弹层，
  // 但定位锚点得换成「⋯」按钮（原 chip 在窄屏被隐藏，矩形为 0，
  // 直接借它的 onclick 会把弹层定位到左上角）
  async function skillPopOpen(anchor) {
    if (!_HG.skills) {
      try {
        const j = await (await fetch('/api/harness/skills')).json();
        _HG.skills = (j.ok && j.skills) || [];
        _HG.skillZh = (j.ok && j.zh) || {};
      } catch(_) { _HG.skills = []; }
    }
    _skillZhSync();
    openPop('skill', anchor);
  }

  // MCP（用户令）：MCP 弹层（后端地址 / 已注册工具 / 最近调用）放输入卡
  // 「技能」旁边，与技能、模型
  // 走同一套弹层。开在 mcp-pop.js（mcpPopOpen），数据弹层挂着时自己拉；按钮上的
  // 运行状态低频刷新，建 tab 时先刷一次
  try { mcpStateRefresh(); } catch(_) {}
  // 每次打开都重拉——配置方案切换会改 settings.json 的模型映射，
  // 只在 tab 存续期拉一次的话，切方案后模型下拉仍显示旧网关的模型
  // （后端已按 settings.json mtime 失效缓存，这里配合即时拉新）。
  async function modelPopOpen(anchor) {
    await fetchModels();
    openPop('model', anchor);
  }
  // 程序化打开（/model 命令、斜杠菜单）——窄屏下 [data-hg-model] 被收进
  // 「⋯」菜单、display:none，`.click()` 弹层会定位到 (0,0)。统一从可用的
  // 锚点里挑：chip 可见就用它，否则用「⋯」按钮。
  _hgOpenModelPop = () => {
    const chip = nodes.wrap.querySelector('[data-hg-model]');
    const more = nodes.wrap.querySelector('[data-hg-more]');
    const anchor = (chip && chip.offsetParent) ? chip : (more || chip);
    if (_HG.pop === 'model') { closePop(); return; }
    modelPopOpen(anchor);
  };
  // 弹层里点了哪一项（pop/ 下的内容组件经入口表交回来）。权限、思考是新会话参数：会话还没建就丢掉刚建的那个空会话并
  // 当场说一声，已有对话的说明白要新建会话才生效；模型是会话内切换；技能名往输入框里插「/技能名 」；斜杠菜单交的是
  // 合并后那张表的下标；项目目录交路径（浏览那一项是约定的记号）
  function popPick(kind, v, conn) {
    closePop();
    if (kind === 'perm') {
      harnessPerm(v || 'auto');
      if (!_HG.dirty) {
        dropFreshSession();
        showBanner('权限「' + _HG_PERMS[_HG.perm] + '」将用于当前新会话', 2400);
      } else showBanner('当前会话已有对话，权限将在新建会话生效', 2800);
    } else if (kind === 'think') {
      _HG.thinkLv = v || null;
      if (!_HG.dirty) {
        dropFreshSession();
        showBanner('思考等级「' + (_HG.thinkLv ? _HG_THINKS[_HG.thinkLv] : '默认') + '」将用于当前新会话', 2400);
      } else showBanner('当前会话已有对话，思考等级将在新建会话生效', 2800);
    } else if (kind === 'model') applyModel(v, conn || '');
    else if (kind === 'skill') {
      nodes.input.value = (nodes.input.value ? nodes.input.value.replace(/\s*$/, ' ') : '') + '/' + v + ' ';
      renderOverlay(nodes.input.value, teamOf(_HG.sessions, _HG.sid));
      nodes.input.focus();
    } else if (kind === 'slash') slashPick((_HG.slash && _HG.slash.list[v]));
    else if (kind === 'proj') popPickProj(v);
  }
  async function popPickProj(d) {
    if (d === '__browse__') {
      let dir = '';
      if (window.pywebview && pywebview.api && pywebview.api.pick_dir)
        dir = await pywebview.api.pick_dir() || '';
      if (dir) setProj(dir);
    } else if (d) setProj(d);
  }

  // ==================== 项目目录 ====================
  // 参考 ZCode 布局：选择器在输入卡顶部（📁 目录名 ▾），下拉给最近
  // 目录 + 浏览。持久化 + 最近目录列表（localStorage）；切回历史会话时
  // cwd 同步过来——同项目连续开会话不必每轮重选。
  try { _HG.cwd = localStorage.getItem('hg-last-cwd') || null; } catch(_) {}
  // 弹层开着时再点一下 chip 是关上；锚点是 chip 自己（组件的事件交进来的）
  function projPopOpen(anchor) {
    if (_HG.pop === 'proj') { closePop(); return; }
    const cur = _HG.cwd;
    // 整个换一份：下拉列表（pop/proj.jsx）盯着界面状态里的 cwdHist 画
    _HG.cwdHist = (cur ? [cur] : []).concat(_hgCwdHist().filter(d => d !== cur));
    openPop('proj', anchor);
  }

  // ==================== 权限 / 思考等级（，参考 ZCode）====
  // 权限：auto=工具直接执行（现状）；confirm=写操作前用 ask_user 卡片确认。
  // 思考等级：→ 后端 MAX_THINKING_TOKENS。都是新会话参数（同模型 chip 语义）。
  function permPopOpen(anchor) {
    openPop('perm', anchor);
  }
  function thinkPopOpen(anchor) {
    openPop('think', anchor);
  }

  // ==================== 窄屏「⋯」收纳菜单（用户需求）====
  // 用户原话：「缩到很小时，有换行，很丑…左边的 UI 全部收起到一个列表中，
  // 右边只保留停止，和上下文环，其他也收到左侧同一个列表中」。
  // 用户补充令：「默认状态下，布局不应该改变，只有缩小时候按照我说的布局」。
  // 所以**不用 CSS 容器查询**——`container-type` 会让 `.hg-input-card` 成为
  // 绝对定位后代的包含块，把 `.hg-mention-drop` / `.hg-pop` 的锚点从
  // `.hg-card-wrap` 变成卡片，那是默认状态下的真实布局改动。
  // 改由 ResizeObserver 按卡片实际宽度记下「有多窄」（_HG.narrow）并给卡片加 `.hg-narrow` 类：
  // 宽屏时类不存在，底栏结构与样式与原来逐像素一致（`.hg-more` 是 display:none 不占位）。
  // 哪些钮藏着、⋯ 与菜单怎么画归 composer/foot.jsx（按 _HG.narrow）；卡片自己的内边距与
  // 「⋯」上的橙色警示仍由样式按卡片上的类切——卡片是骨架画的节点。
  // 阀值 600 是算出来的：左侧五个 28 宽的钮（附件、截图、权限、技能、MCP；
  // 「⋯」默认不占位）+ 思考 60 + 模型上限 200 + 6 个 gap 48 ≈ 448，右侧 flex1
  // + 圆环/百分比 + 发送 32 ≈ 130，合计 ~578，在 600 以内。（底栏
  // 多了「MCP」一钮：28 + 8，算下来仍有余量，阀值不动。）
  const _HG_NARROW_W = 600, _HG_NARROW_W2 = 300;
  function _hgNarrowSync() {
    if (!nodes.inputCard) return;
    const w = nodes.inputCard.clientWidth;
    const narrow = w > 0 && w <= _HG_NARROW_W;
    const was = _HG.narrow;
    _HG.narrow = narrow ? (w <= _HG_NARROW_W2 ? 2 : 1) : 0;
    // 开着的弹层贴着的那颗钮，要么被收进「⋯」菜单、要么刚从菜单里放出来：档位一变就关掉它（与 ⋯ 菜单「变宽就收」
    // 同一个做法）；斜杠菜单贴的是输入框，不受影响
    if (was !== _HG.narrow && _HG.pop && _HG.pop !== 'slash') closePop();
    nodes.inputCard.classList.toggle('hg-narrow', narrow);
    nodes.inputCard.classList.toggle('hg-narrow-300', _HG.narrow === 2);
  }
  // 宽度观察只挂在卡片自己身上：卡片宽度跟随父容器（max-width 820），
  // 窗口/分屏变化都会让它变宽变窄，RO 必然触发；不用 window.resize——
  // 那是 document 级监听，tab 反复重建会累积，而观察自身元素会随旧
  // DOM 一起消失。
  _hgNarrowSync();
  if (window.ResizeObserver && nodes.inputCard) {
    try { new ResizeObserver(_hgNarrowSync).observe(nodes.inputCard); } catch(_) {}
  }

  _hgPollBoot();   // 周期请求：会话列表、上下文用量、忙闲自愈、子代理转写尾部

  // ==================== 子代理模型配置（三角色面板退役后只剩这一项）====================
  // 通用子代理（会话用 Task 派出去、定义里没写 model 的那一类）用哪个模型——每个
  // API 方案一份，左栏底部是唯一入口。模型随会话进程下发：活着的会话到下一条
  // 消息（换进程）才按新值派发。
  // 打开主体是 managers.js 的 openSubagentCfg。入口要包一层箭头函数（pageOn.subagentCfg）：直接把
  // openSubagentCfg 交给 onClick 的话，点击事件对象会被当成第一个参数（方案名），请求里就成了 ?name=[object PointerEvent]

  // ==================== 自定义提示词（：多条目 + 全局/项目作用域）====
  // 每个会话进程启动时后端 --append-system-prompt 注入（新会话/复活同路径）：
  // 启用的全局条目对全部会话生效；项目条目只对 cwd 目录名匹配的会话生效。
  // 入口在左栏最底部（用户指定位置）；管理界面 = 条目列表 + 每条
  // 恢复会话——列表唯一来源是注册表 claude_harness.json，它一旦被
  // 清（写入撕裂/多开覆盖）会话就"看不见"了，但转写还在磁盘上。这里扫出
  // 注册表里没有的 jsonl 让用户手动找回（异常丢失/误删都能自救）。
  async function recoverOpen() {
    showBanner('正在扫描磁盘上的会话记录…', 2000);
    let items = [];
    try {
      const j = await (await fetch('/api/harness/recoverable')).json();
      if (!j.ok) { showBanner(j.err || '扫描失败', 3000, true); return; }
      items = j.items || [];
    } catch (e) { showBanner('扫描失败：' + e, 3000, true); return; }
    const fmtSize = (n) => n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
    const shortCwd = (c) => String(c || '').replace(/\//g, '\\').split('\\').filter(Boolean).slice(-1)[0] || '未知项目';
    const rows = items.map((it, i) => ({
      i, title: it.title, done: false,
      meta: _harnessRelTime(it.last_active) + ' · 你的消息×' + (it.human || 0) + (it.human_more ? '+' : '')
        + ' · ' + fmtSize(it.size) + ' · ' + shortCwd(it.cwd),
    }));
    openModal(wrap, RecoverModal, {
      rows,
      onRecover: async (i) => {
        const it = items[i];
        try {
          const j = await (await fetch('/api/harness/recover', { method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: it.session_id, title: it.title }) })).json();
          if (!j.ok) { showBanner(j.err || '恢复失败', 3000, true); return { ok: false }; }
          refreshSessions();
          showBanner('已找回：' + it.title, 2400);
          return { ok: true };
        } catch (e) { showBanner('恢复失败：' + e, 3000, true); return { ok: false }; }
      },
    }, '[data-hg-r-close]');
  }
  // 备注/作用域/开关/编辑/删除，整表保存。
  // 提示词管理界面：条目卡片列表（备注入卡片头，正文 textarea 编辑）。
  // 返回新数组=保存；null=取消。卡片上的状态即时反映到返回值。

  // ==================== 轻量模态（铁律2）====================

  // switchTab 切回走的是 conn.onResumePoll——切回时把输入焦点要回来
  _hgConn.onResumePoll = () => {
    if (_HG.conn === _hgConn) nodes.input.focus();
  };

  // ==================== 初始 ====================
  showWelcome();
  _hgDrawCtxRing(0, 0);   // 启动占位：分母未知（0=等 /ctx），放 256K 会被实时链当分母画假百分比
  // 启动停在欢迎界面、不自动选中会话（用户拍板「不在自动选中一个会话，默认显示claude的欢迎界面」）：
  // 点哪个会话，哪个走首屏那条路——先出尾部一窗，更早的随后补
  refreshSessions().catch(() => {}).finally(() => { if (nodes.input) nodes.input.focus(); });
  return _hgConn;
}

  // 打开聊天流里点到的文档路径。单独放在外面：buildClaudeHarnessTab 已经超线，不再往里加。
  //   · 相对路径按当前会话的项目目录解析（_HG.cwd）
  //   · 先 /api/file_info 确认存在，不存在就提示、不开标签。提示里写明实际去找的是哪个完整路径（用户在另一台
  //     电脑遇到过「AI出的文档路径是相对路径，我还反倒点不开」：光说「文件不存在」看不出是目录不对还是路径被吃坏）
  //   · 带备选的（路径前面紧贴的汉字被当成目录名剥掉之前的那一个，见 doc/view/linkify.js 的 hanLead）主路径
  //     找不到再试它
  async function _hgDocLinkOpen(el) {
    const attr = (n) => { try { return decodeURIComponent(el.getAttribute(n) || ''); } catch (_) { return null; } };
    const path = attr('data-doc-open');
    if (!path) return;
    const at = attr('data-doc-at') || '';
    const alt = attr('data-doc-open-alt') || '';
    // 相对路径 → 绝对（Windows 盘符、UNC、根路径开头的视为已经是绝对路径）；分隔符统一成反斜杠
    const toAbs = (p) => (/^[A-Za-z]:[\\/]/.test(p) || /^\\\\/.test(p) || /^\//.test(p)) ? p
      : ((_HG && _HG.cwd) ? _HG.cwd.replace(/[\\/]+$/, '').replace(/\//g, '\\') + '\\' + p.replace(/^[\\/]+/, '').replace(/\//g, '\\') : p);
    const tries = [toAbs(path)];
    if (alt) tries.push(toAbs(alt));
    const DV = DocView;
    if (!DV || !DV.openInHarness) { showBanner('文档预览模块未加载', 3000); return; }
    try {
      let found = '';
      for (const p of tries) {
        const r = await fetch('/api/file_info', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: p }),
        });
        const j = await r.json();
        if (j && j.ok) { found = p; break; }
      }
      if (!found) { showBanner('文件不存在：' + tries.join('；也没有：'), 4200); return; }
      await DV.openInHarness(found, { at, by: 'user' });
    } catch (err) {
      showBanner('打开失败：' + String((err && err.message) || err).slice(0, 120), 4000);
    }
  }

// 后端广播的「截图完成」指令登记到指令总线
// （core/sense.js）——挂为当前会话附件。harnessAddFilesByPath 是 buildClaudeHarnessTab
// 里生成的闭包（捕获该会话的 portId），harness tab 没开过时还不存在：保持原来的
// typeof 守卫，不在就空转
onUiAction('snip_done', (it) => {
  if (typeof harnessAddFilesByPath === 'function') harnessAddFilesByPath([it.path]);
});

// 文件拖到 Claude 对话 tab 上 → 作为对话附件（Claude 直接 Read 原路径）。
// 登记到 tab 注册表（onDropFiles）：编辑器不直接依赖对话域。闭包不在
//（对话 tab 没开过）时同步返回 false：调用方继续走通用打开，不是把文件吞掉
registerTabKind('harness', {
  onDropFiles(conn, paths) {
    if (typeof harnessAddFilesByPath !== 'function') return false;
    return harnessAddFilesByPath(paths);
  },
});

export { buildClaudeHarnessTab, _hgOpenModelPop, _hgDiag };
