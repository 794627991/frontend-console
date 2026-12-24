// harness subpane.js：右侧分屏窗格——子代理实况/回放 tab、目录/动态等伪 tab、
// 窗格时间线（ZCode 子智能体会话模式）、分屏拖宽与按会话的侧边记忆。
import { dragable } from '../core/drag.js';
import { raf } from '../core/raf.js';
import { tabSignal } from '../core/tabs.js';
import { ICO16 } from '../core/icons.js';
import { esc } from '../core/util.js';
import { DocView, _subDocOpenEnsure, _subDocSetActive } from '../doc/view/index.js';
import { _hgConn } from './state.js';
import { nodes } from './domrefs.js';
import { _HG, _UI, _hToolLabel } from './base.js';
import { agentLiveTo } from './agentslot.js';
import { mdBubble } from './ask-md.js';
import { mountInto } from './pop/modalroot.js';
import { DynPage } from './subpane/dyn.js';
import { DirPage } from './subpane/dir.js';
import { dirRowView, dirRows } from './subpane/model.js';
import { V4Main } from './v4main.js';
import { _AGENT_LABEL } from './sessions.js';
import { _hgAgentModelsFetch, _hgAgentsRunning, _hgDynOn, _subDrop,
  _subReopen, _subResolveOpen, renderSideStatus } from './panel.js';
import { _hgAg } from './registry.js';
  const _sub = { tabs: {}, order: [],
                 // 激活的标签号真值只有一个：界面状态仓库里的 subActive。各处照旧读写 _sub.active，经这两个访问器落到仓库
                 get active() { return _HG.subActive; },
                 set active(v) { _HG.subActive = v; },
                 manual: false,
                 resetting: false };   // _subReset 清场期间为真：伪 tab 的 onDestroy 据此分清
                                       // 「切会话清场」与「用户亲手关页签」（teampanel._stopPoll）
  // sid → 上次激活的子代理 tab。切会话会 _subReset 清空 tabs，用户
  // 要求「切回来保持上次打开的那个子代理」，重建时按它认领而非从头轮换。
  let _subActiveBySid = {};
  // （用户实锤「我明确都关掉了子代理页，切会话切回来 tab 还是会弹」）：
  // sid → 该会话的侧边窗格开关。
  //   记的是「切走那一刻窗格开着吗」：由 _subReset
  //   在清场时写入，切回来时开着才恢复、关着就不弹。「用户亲手打开过 /
  //   关掉了」这层意思不单独区分——任务管理面板的「用户关过就不再自动弹」
  //   另记一张表（teampanel._T.autoOff），别拿这张表去判「用户是不是亲手关的」。
  let _subUserOpenBySid = {};

  function _subUserOpenMark(sid, open) {
    if (!sid) return;
    try { (_subUserOpenBySid || (_subUserOpenBySid = {}))[sid] = !!open; } catch (_) {}
  }

  function _subUserOpenGet(sid) {
    if (!sid) return undefined;
    try { return (_subUserOpenBySid || {})[sid]; } catch (_) { return undefined; }
  }
  // 会话删除时回收该 sid 的 tab 记忆（只写不删的话随会话数单调增长）
  function _subActiveBySidForget(sid) {
    if (!sid || !_subActiveBySid) return;
    try { delete _subActiveBySid[sid]; } catch (_) {}
    try { delete (_subUserOpenBySid || {})[sid]; } catch (_) {}
    try { delete (_subMemoBySid || {})[sid]; } catch (_) {}
  }
  // <side-memo>
  // 侧边按会话记忆（用户令：「某 A 会话开着的侧边，比如打开的文件，或者
  // AI 浏览器，从 B 会话切回 A，打开的侧边不消失，除非是用户之前手动关闭的」）。
  // 纯函数，tests/js/side-memo.test.mjs 按标记切出这一段直接测行为。
  //
  // 切会话会把分屏整个清场（_subReset：面板 DOM、tab 档案全清），切回来是重建的。
  // 「要不要恢复」不能只认「用户亲手打开过」：AI 浏览器是 AI 自动
  // 展开的、文档面板里的文档标签，都不算「用户亲手打开」——切走再切
  // 回就没了。记的是**切走那一刻侧边的样子**，切回来原样恢复：
  //   · 切走时开着 → 切回就开着（不管当初是谁开的）；
  //   · 用户亲手收起 / 关到最后一个不剩（三处入口都记 false）→ 切走时本来就是关
  //     着的 → 切回不弹（用户关闭意图仍然成立）。
  function _subMemoTake(active, order, manual, paneVisible, isPseudo) {
    return { open: !!paneVisible, active: active || '', manual: !!manual,
             pseudo: (order || []).filter(isPseudo) };
  }
  function _subMemoWants(memo) {
    return !!(memo && memo.open);
  }
  // 切回会话那一刻（切走时在场的伪 tab 已按登记重建过）定下怎么恢复：
  //   show      窗格要不要展开
  //   activate  展开后激活哪个 tab（必须此刻在场）
  //   pending   切走时激活的是真实代理 tab、这一刻自愈链还没建出来：建出来后认领
  //             一次（_subRestoreActive 开头）。空串 = 没有
  // cur = 这一刻的激活 tab（文档标签的恢复可能已经激活了一个）、first = order[0]。
  function _subMemoPlan(memo, has, isPseudo, cur, first) {
    if (!_subMemoWants(memo)) return { show: false, activate: '', pending: '' };
    const last = memo.active || '';
    if (last && has(last)) return { show: true, activate: last, pending: '' };
    const pending = (last && !isPseudo(last)) ? last : '';
    const keep = (cur && has(cur)) ? cur : ((first && has(first)) ? first : '');
    if (!keep) return { show: false, activate: '', pending };
    return { show: true, activate: keep, pending };
  }
  // </side-memo>
  // sid → 切走那一刻的侧边（_subMemoTake 的结果），切回时 _subRestoreForSession 用
  let _subMemoBySid = {};
  // 切回会话时记下的激活 tab 是真实代理 tab、那会儿还没重建：自愈链建出来后认领一次
  let _subRestorePending = '';
  const _subTailBusy = {};   // 转写喂数防重入锁：声明块若随重写整块删除，通道会整体 ReferenceError
  // ==================== 子智能体目录（ZCode SubagentDirectorySidePane 移植）====================
  // 目录是一个常驻伪 tab（__dir__）：正在运行/已结束两组列表，行卡=状态图标+
  // 标题+状态词+摘要+相对时间；点行开该代理视图 tab（live 直开 / 已结束走回放）。
  // 数据源=live 档案 _HG.agents + 回放档案 dyn.agentsRpl（对照 useSessionSubagents
  // 的 running/ended 两段口径，我们无分页——量级远小于 ZCode 云端）
  const _SUB_DIR = '__dir__';
  // ==================== 会话动态页（分屏化，常驻伪 tab）====================
  // 内容是分屏伪 tab __dyn__（同 __dir__ 生命周期：_subReset 清、按需重建、6-tab 逐出豁免；渲染序恒在队首）。
  // 懒建：绑定发生在用户点胶囊时，分屏 DOM 必然在场。sc 里挂的是 subpane/dyn.jsx 的 DynPage。
  const _SUB_DYN = '__dyn__';
  // AI 浏览器伪 tab（内容与生命周期在 ai-browser.js；这里只管
  // 档位键 / tab 条画法 / 残留豁免——与其余伪 tab 同款接入点）
  const _SUB_AIBR = '__aibr__';
  // 文档标签：
  //   __doca__   AI 文档标签，一个会话一个，单例（open_document / show_in_viewer 只作用于它）
  //   __docu<N>__ 用户文档标签，每个路径一个（用户点聊天里的路径打开）
  // tid 都以 __ 开头——「__ 开头不记入 _subActiveBySid」正好通用。
  // 实际内容与实例生命周期在 docview/harness-pane.js；这里只登记常量与档位。
  const _SUB_DOCA = '__doca__';
  const _SUB_DOCU_PREFIX = '__docu';
  // （用户令）：胶囊展开后的「打开文件」伪 tab——与动态/目录同级。
  // 面板是文件选择器 + 最近打开列表；选中后用 openInHarness 开成用户文档标签。
  // 实现在 docview/harness-pane.js 的 _subDocOpenEnsure / _subDocOpenPaint。
  const _SUB_DOCOPEN = '__docopen__';
  // Agent Teams 的「任务管理」伪 tab：成员树 / 共享任务板 / 后台任务。
  // 内容与生命周期在 teampanel.js；这里只登记常量与档位（与 AI 浏览器同款接入点）
  const _SUB_TEAM = '__team__';
  // 伪 tab 怎么重建：切回会话时侧边恢复用（<side-memo>）。内置的几类在这里登记；
  // AI 浏览器那一类的内容在 ai-browser.js，由它自己经 _subPseudoOnRebuild 登记（那边
  // 静态依赖本模块，这里不能反向 import）。文档标签（__doca__ / __docu<N>__）不登记
  // ——它们的壳由 DocView.restoreForSession 按文档自己的记录重建、自己装载
  const _subPseudoRebuild = {};
  function _subPseudoOnRebuild(tid, fn) {
    if (fn === null || fn === undefined) { delete _subPseudoRebuild[tid]; return; }   // 传 null = 注销（伪 tab 被用户关掉）
    if (!tid || typeof fn !== 'function') return;
    _subPseudoRebuild[tid] = fn;
  }
  // 登记的函数：重建那个伪 tab，返回「现在在场吗」（分屏 DOM 不在等情况下建不出来）
  const _subRebuildBuiltin = (tid, build) => () => {
    try { build(); } catch (_) {}
    return !!(_sub.tabs && _sub.tabs[tid]);
  };
  _subPseudoOnRebuild(_SUB_DYN, _subRebuildBuiltin(_SUB_DYN, _subDynEnsure));
  _subPseudoOnRebuild(_SUB_DIR, _subRebuildBuiltin(_SUB_DIR, _subDirEnsure));
  _subPseudoOnRebuild(_SUB_DOCOPEN, _subRebuildBuiltin(_SUB_DOCOPEN, () => {
    if (_subDocOpenEnsure) _subDocOpenEnsure();
  }));
  function _subDynEnsure() {             // 动态页懒建（不夺焦点）
    if (!nodes.subPane || _sub.tabs[_SUB_DYN]) return;
    const sc = document.createElement('div');
    sc.className = 'hg-sub-msgs hg-dyn-pane'; sc.dataset.tid = _SUB_DYN;
    sc.setAttribute('data-hg-dyn', '');   // 回归探活（tests/regression/test_l2_harness.py）按它认动态页；产品代码不读它，别删
    const tb = _sub.tabs[_SUB_DYN] = { label: '动态', type: '__dyn__', desc: '会话动态', sc,
                                       run: false, err: false, replay: false, model: '' };
    _sub.order.push(_SUB_DYN);
    nodes.subBody.appendChild(sc);
    // 内容归组件（subpane/dyn.jsx）：卸根的句柄记在 tab 的 onDestroy 上——切会话清场、关 tab 都先调它再拆节点
    tb.onDestroy = mountInto(sc, DynPage, { store: _UI, on: _hgDynOn, tid: _SUB_DYN });
    // 不夺焦的 tab 必须显式隐藏（_subDirEnsure 口径）——漏设会
    // 与激活 tab 平分 body 高度（空白下半屏）
    if (_sub.active !== _SUB_DYN) sc.style.display = 'none';
    // 新建伪 tab 后必须重绘 tab 条（与 _subDirEnsure 同口径）
    try { if (typeof _subTabsPaint === 'function') _subTabsPaint(); } catch (_) {}
  }
  function _subDynOpen() {               // 动态页伪 tab（懒建；胶囊点击的展开面）
    if (!nodes.subPane) return;
    // （用户定调「点开胶囊后，状态、版本、目录显示，固定顺序排最前」）：
    // 胶囊展开即两伪 tab 全量在场（_subDirEnsure 头部链式带动态页，
    // 均不夺焦点）
    try { if (typeof _subDirEnsure === 'function') _subDirEnsure(); } catch (_) {}
    _subDynEnsure();
    // （用户令）：胶囊展开后还要有「打开文件」——与动态/目录同级
    try { if (typeof _subDocOpenEnsure === 'function') _subDocOpenEnsure(); } catch (_) {}
    _subShow(_SUB_DYN, true); _subTabsPaint(); _subActivate(_SUB_DYN);
    renderSideStatus();
    _hgAgentModelsFetch();   // 原 _hgPanelEnterHook 职责随开随拉（点击天然节流）
    _sub.manual = true;                // 用户主动展开——回合终结不自动收（同 _subDirOpen/_subReopen 口径）
  }
  let _dirExpanded = false;   // 已结束区折叠态（>20 条时默认收起）
  // 目录页（subpane/dir.jsx 的 DirPage）的视图模型：行算法在 subpane/model.js；回放档的 rid 补发留在这里（幂等）。
  // 宿主每拍按 now 现算：正在运行 / 已结束（折叠只显前 20，展开钮翻 _dirExpanded）
  function dirView(now) {
    try {
      const d = _HG.dyn || {};
      const { running, ended } = dirRows(_HG.agents || {}, d.agentsRpl || [], (a) => {
        if (!a.rid) a.rid = 'rpl' + ((_HG.rplSeq = (_HG.rplSeq || 0) + 1));
      });
      const MAX = 20;
      const folded = !_dirExpanded && ended.length > MAX;
      const shown = folded ? ended.slice(0, MAX) : ended;
      return {
        running: running.map(r => dirRowView(r, now, _AGENT_LABEL)),
        endedN: ended.length, max: MAX, folded,
        shown: shown.map(r => dirRowView(r, now, _AGENT_LABEL)),
        ticking: running.length > 0,
      };
    } catch (e) {
      // 视图模型抛错：交出异常占位让组件画出来（与动态页分区隔离同口径），一页数据坏了不把 React 根带倒
      console.error('[hg-sub-dir] 目录视图模型异常', e);
      return { err: String((e && e.message) || e), ticking: false };
    }
  }
  // 目录页组件交上来的事件：点一行（分诊归 _subDirRowClick）、展开 / 收起已结束区
  const _hgDirOn = {
    view: dirView,
    dirClick: (tid, isRpl) => _subDirRowClick(tid, isRpl),
    dirToggle: (open) => { _dirExpanded = !!open; renderSideStatus(); },
  };
  function _subDirEnsure() {
    // （用户需求）：胶囊/动态页打开时同步把目录 tab 懒建在场（不夺
    // 焦点）——点胶囊不再只看到单个视图，目录列表随手可切。已建时零操作
    if (!nodes.subPane || _sub.tabs[_SUB_DIR]) return;
    const sc = document.createElement('div');
    sc.className = 'hg-sub-msgs hg-sub-dir'; sc.dataset.tid = _SUB_DIR;
    sc.style.display = 'none';   // 不夺焦的 tab 必须显式隐藏——CSS 层
                                 // .hg-sub-msgs 默认 flex 可见，漏设会与激活
                                 // tab 平分 body 高度（空白下半屏）
    const tb = _sub.tabs[_SUB_DIR] = { label: '目录', type: '__dir__', desc: '子智能体目录', sc,
                                       run: false, err: false, replay: false, model: '' };
    _sub.order.push(_SUB_DIR);
    nodes.subBody.appendChild(sc);
    // 内容归组件（subpane/dir.jsx）：卸根的句柄记在 tab 的 onDestroy 上
    tb.onDestroy = mountInto(sc, DirPage, { store: _UI, on: _hgDirOn, tid: _SUB_DIR });
    _subTabsPaint();
  }
  function _subDirOpen() {
    if (!nodes.subPane) return;
    _subDirEnsure();
    _subShow(_SUB_DIR, true); _subTabsPaint(); _subActivate(_SUB_DIR);
    renderSideStatus();   // 静默的注册表同步不会记拍、目录又已是激活页时不会自己重画：这里补一拍（与 _subDynOpen 同口径）
    _sub.manual = true;   // 目录是用户主动打开的视图——回合结束不自动收（同 _subReplay 口径）
  }
  function _subDirRowClick(tid, isRpl) {
    // 后台任务分支已删——tasks 退出目录（用户拍板，无回放意义）
    if (isRpl) {
      // 回放档案条目（历史 Task 行派生）：rid 定位存档，agentId 开回放 tab
      const a = ((_HG.dyn && _HG.dyn.agentsRpl) || []).find(x => (x.rid || '') === tid);
      if (!a) return;
      // 无 agentId 本地不弹 toast：_subReplay('') 内部还会弹一条，双 banner
      // 2.6s 内相继覆盖。无条件可点开：无 agentId 交解析漏斗——回放档 rid
      // 不是真 id，挖不出就由漏斗兜底开目录
      if (!a.agentId) { _subResolveOpen(tid, a.type, a.desc); return; }
      _subReplay('rpl:' + tid, a.type, a.desc, a.agentId, true);
      return;
    }
    const a = (_HG.agents || {})[tid];
    // （用户硬性要求「无条件能点开任意子代理」）：档案缺失交给统一的解析
    // 漏斗，行上有 tid 就一定尝试解析到真实 agentId（静默 return = 点了毫无反应）
    if (!a) { _subReopen(tid); return; }
    // 幻影档案（unresolved=只有包装 tid、没有真身转写）不分 done/运行，一律
    // 走解析漏斗——终态帧就地建档却拿不到真身时标 unresolved，若在 done
    // 分支拿包装 tid 硬开回放，会落进「未找到」+ noreplay 锁。与 _subReopen 的
    // 幻影分支收口到同一函数，避免两处漏斗分叉
    if (a.unresolved && !a.agentId) { _subResolveOpen(tid, a.type, a.desc); return; }
    if (!a.done) {
      // 协作代理运行中——段卡已隐、过程唯一可看面=窗格，
      // 有真实 taskId 即开全量回放+轮询镜像续流（force 重拉）；无 id 回落跳
      // 主流段锚点（数据缺失的老形态）
      if (a.collab) {
        const aid = a.taskId || a.agentId || '';
        if (aid) { _subReplay(tid, a.type, a.desc, aid, true); return; }
        // （用户硬性要求「无条件能点开任意子代理」）：无真实 id 走解析漏斗
        // 尝试从转写里挖出 agentId
        _subResolveOpen(tid, a.type, a.desc);
        return;
      }
      // （用户实锤「切会话再切回来，数据没了」）：运行中一律走
      // _subReopen（全量铺底+续流+归一+解析漏斗）——走 _subOpen 只建空壳
      // 实况 tab，SSE 仅喂切回后新到事件，切走期间的完整过程永久缺失
      _subReopen(tid);
      return;
    }
    // 已结束 → 回放 tab（collab 分支内部自理）。必须带 force=true：tab 已在
    //（replayed 标记命中）时只切换不重拉——乱序残留 DOM（终稿后跟中途
    // 文本冒充结论）会继续可见；重开=全量重铺幂等
    _subReplay(tid, a.type, a.desc, a.taskId || a.agentId || '', true);
  }
  function _subReset() {
    // 清场前把这个会话的侧边记下来，切回来原样恢复（<side-memo>）。必须在清空之前
    // 读——_sub.tabs 一清、面板一隐藏就什么都读不到了
    const _sid = _HG.sid;
    const _memo = _sid ? _subMemoTake(_sub.active, _sub.order, _sub.manual,
                                      _HG.subOpen,
                                      _subIsPseudo)
                       : null;
    // 文档标签要自己记一份「本会话有哪些文档、哪个是激活的」。
    // 必须在清空之前调——_sub.tabs 一清就什么都读不到了。
    try {
      if (_HG.sid && DocView && DocView.beforeReset)
        DocView.beforeReset(_HG.sid);
    } catch (_) {}
    // （用户要求「切会话保持上次打开的子代理界面」）：先把本会话的 active tab
    // 记下来，重建后自愈补建时优先认领它，不要从头轮换。
    if (_sid) {
      // 伪 tab 也记（切走时看的是 AI 浏览器 / 某个文档，切回来还该是它）
      (_subActiveBySid || (_subActiveBySid = {}))[_sid] = _memo.active;
      (_subMemoBySid || (_subMemoBySid = {}))[_sid] = _memo;
    }
    // v4 子 store 全量随清场关闭（切会话/删会话路径）——EventSource 不
    // 关=同域连接永久泄漏（6 条上限），几次切换后全前端请求排队发不出去
    try {
      if (V4Main.subCloseAll)
        V4Main.subCloseAll();
    } catch (_) {}
    // 清场期间置位：伪 tab 的 onDestroy 据此分清「切会话清场」与「用户亲手关页签」
    // （任务管理面板只把后者记成「这个团队的面板用户不想让它自己弹」）
    _sub.resetting = true;
    try {
      for (const k in _sub.tabs) {
        const tb = _sub.tabs[k];
        // 伪标签（文档面板）必须走 onDestroy：只清档直接丢对象的话，每个
        // 开着的文档被自己的 4 秒轮询闭包钉住，ResizeObserver、pdf.js 文档、
        // xlsx 的 wasm 和 worker 全部存活，还会对已脱离 DOM 的面板自动重载。
        // 手动关单个标签与切会话两条路径都要走这里。
        if (tb && typeof tb.onDestroy === 'function') {
          try { tb.onDestroy(); } catch (_) {}
        }
      }
    } finally {
      _sub.resetting = false;
    }
    _sub.tabs = {}; _sub.order = []; _sub.active = null; _sub.manual = false;
    _HG.subOpen = false;   // 开合跟着清（激活随 _sub.active 写进仓库；胶囊等看这两个字段）
    if (nodes.subPane) { nodes.subPane.style.display = 'none'; nodes.subBody.innerHTML = ''; }
    _subTabsPaint();   // 清场把 tab 条清掉（仓库里的快照换成空数组，画它的是 subpane/tabs.jsx）
    // 「切回来要不要恢复」以清场前那一刻的窗格为准（<side-memo>）。写在清场之后：
    // 清场过程中谁都不许再改这个值。上一次切回留下的待认领 tab 一并作废
    if (_sid) _subUserOpenMark(_sid, _memo.open);
    _subRestorePending = '';
  }
  // ==================== 子代理窗格真分屏 ====================
  // 分屏窗格的宽度记忆是百分比 hg-subpane-pct
  // （25%~75%，默认 50%），分母=聊天区总宽（.hg 宽 − 左侧会话栏宽，即
  // .hg-main + .hg-subpane）——「左右各约 50%」对用户视角的聊天区成立。
  // 拖拽（bindSubResize mousedown）同口径计算。存量 hg-subpane-w（px，
  // 220~640 才折算）在 pct 缺失时按聊天区总宽（_hgSubRegion）折算迁移一次，
  // 之后只读写 pct 键。
  // 伪标签统一判据（按属性判断，以后不再补）：
  // 内置几类硬编码，其余看 tab 档案上的 pseudo 字段（文档标签会置 true）。
  // 别再加「每个调用点各补一个 !==」的写法——漏一处就是「文档标签排在队首
  // 时被当最旧的真实代理逐出」这种隐蔽 bug。
  function _subIsPseudo(t) {
    if (t === _SUB_DIR || t === _SUB_DYN || t === _SUB_AIBR || t === _SUB_DOCOPEN
        || t === _SUB_TEAM) return true;
    const tb = _sub.tabs[t];
    return !!(tb && tb.pseudo);
  }
  function _hgSubRegion() {   // 聊天区总宽（px）；wrap 隐藏/未布局时 ≤0
    const hg = nodes.wrap && nodes.wrap.querySelector('.hg');
    if (!hg) return 0;
    const side = hg.querySelector('.hg-side');
    return hg.clientWidth - ((side && side.offsetWidth) || 0);
  }
  // （用户定调「非子代理界面默认收窄，子代理输出才保持当前宽度」）：
  // 分屏宽度按激活 tab 分档——动态/目录（状态视图）=窄档（默认 30%，独立
  // 记忆拖拽）；子代理实况/回放=宽档（hg-subpane-pct，默认 50%，既有记忆）
  function _subPanePctKey(tid) {
    const a = tid || _sub.active;
    if (a === _SUB_AIBR) return 'hg-subpane-aibr-pct';   // AI 浏览器：网页要宽，独立记忆
    // 文档标签：文档要宽（宽度档位表）
    if (a === _SUB_DOCA || (a && String(a).indexOf(_SUB_DOCU_PREFIX) === 0)) return 'hg-subpane-doc-pct';
    // 「打开文件」面板是表单类工具面板，比动态/目录略宽一点（38% vs 30%）
    if (a === _SUB_DOCOPEN) return 'hg-subpane-docopen-pct';
    // 任务管理：成员卡片 + 任务板列表，比「打开文件」再宽一档（44%）
    if (a === _SUB_TEAM) return 'hg-subpane-team-pct';
    return (a === _SUB_DYN || a === _SUB_DIR) ? 'hg-subpane-narrow-pct' : 'hg-subpane-pct';
  }
  function _hgSubPctGet(kOpt) {
    const k = kOpt || _subPanePctKey();
    try {
      const p = parseFloat(localStorage.getItem(k));
      if (p >= 25 && p <= 75) return p;
      if (k === 'hg-subpane-pct') {
        const w = +(localStorage.getItem('hg-subpane-w') || 0);
        if (w >= 220 && w <= 640) {
          const region = _hgSubRegion();
          if (region > 0) {
            const pct = Math.min(75, Math.max(25, w / region * 100));
            try { localStorage.setItem('hg-subpane-pct', pct.toFixed(2)); } catch(_) {}
            return pct;
          }
        }
      }
    } catch(_) {}
    return k === 'hg-subpane-narrow-pct' ? 30 : (k === 'hg-subpane-docopen-pct' ? 38
      : (k === 'hg-subpane-team-pct' ? 44 : 50));
  }
  function _hgSubPctApply(pct, keyOpt) {
    if (!nodes.subPane) return;
    const region = _hgSubRegion();
    // wrap 隐藏（后台 tab 收到 Task 派发自动开窗格）时不写死 px——clientWidth
    // 恒 0 会把宽度焊成几十 px，切回 tab 窗格缩成一竖条；保持 CSS 默认 50%
    if (region <= 220) return;
    let px = Math.round(region * pct / 100);
    // （用户「适当缩窄」）：目录/动态窄档 cap 360px。
    // （用户实锤「历史子代理分页有点宽了 缩小一点」）：宽档（实况/
    // 回放）按百分比在宽屏上同样过宽——cap 620px（resizer 拖拽仍受 25~75%
    // 记忆，仅默认/超宽收敛）
    // AI 浏览器档不设上限（网页视图越宽越好用；25~75% 仍受拖拽约束）
    // 任务管理档 cap 760（成员卡片 250 + 列表；超宽屏上不必跟着百分比拉长）
    const _k = keyOpt || _subPanePctKey();
    px = Math.min(px, _k === 'hg-subpane-narrow-pct' ? 360
      : _k === 'hg-subpane-docopen-pct' ? 460
      : _k === 'hg-subpane-team-pct' ? 760
      : (_k === 'hg-subpane-aibr-pct' || _k === 'hg-subpane-doc-pct') ? 100000 : 620);
    nodes.subPane.style.width = px + 'px';
  }

// <sub-resize>
/** 给分隔条装拖动：按住后左右拖，窗格宽度按聊天区总宽的 25%~75% 记（deps = { pane, region,
 *  apply, key }：窗格、聊天区总宽、写宽度、当前档位的记忆键）。拖动期间三件事：
 *  · 开始、结束各发一条 fc-split-drag（document 上）：窗格里开着 PPT 时这条最要紧——渲染库
 *    一见宿主宽度变了就把整份文档从头重建，拖动的每一帧都在重建，巨卡。文档视图收到
 *    「开始」把自己的宽度冻住，收到「结束」才按新宽度重建一次（office-engine.js）。
 *  · 给 body 加 fc-split-drag：样式据此关掉窗格宽度的过渡（不然每写一次宽度都从过渡中的
 *    值再起一段，宽度一直在追鼠标）、全局保持调宽光标、不选中文字。
 *  · 记忆只在松手时写一次。
 *  怎么拖（几个 move 合成一帧、松手补最后一帧、指针捕获在分隔条上、窗口失焦也算松手）
 *  在 core/drag.js 的 dragable；这里只管几何、样式类、信号与记忆。 */
function bindSubResize(el, deps) {
  let g = null;                 // 进行中的那一次：按下时窗格的右缘与聊天区总宽
  dragable(el, {
    event: 'fc-split-drag',
    start() {
      g = { right: deps.pane.getBoundingClientRect().right, region: deps.region() || 1, pct: 0 };
      document.body.classList.add('fc-split-drag');
    },
    move(e) {
      g.pct = Math.min(75, Math.max(25, (g.right - e.clientX) / g.region * 100));
      deps.apply(g.pct);
    },
    end(e, moved) {
      document.body.classList.remove('fc-split-drag');
      if (moved) { try { localStorage.setItem(deps.key(), g.pct.toFixed(2)); } catch (_) {} }
      g = null;
    },
  });
}
// </sub-resize>
  function _subBindResize(el) {
    // pane 用的时候现取：骨架挂载时 ref 回调子先于父——分隔条交回来时窗格的 ref 还没跑（nodes.subPane 还是 null），
    // 按值捕获会让拖动永远拿到空窗格
    bindSubResize(el, { get pane() { return nodes.subPane; }, region: _hgSubRegion, apply: _hgSubPctApply, key: _subPanePctKey });
  }
  function _subShow(pendingTid, userIntent) {
    if (!nodes.subPane || _HG.subOpen) return;
    // 只有用户动作才记「想让它开着」——自动派发（manual=false 的
    // Task 自动开）不记，否则一次自动派发就把该会话永久钉成「要弹」。
    // 这张表的含义是「切走那一刻窗格开着吗」，由 _subReset 在清场
    // 前按窗格的实际开合写入（<side-memo>）——那一次才是准的，这里只是进程内的
    // 实时值；AI 自动展开的不因「不是用户动作」就被判成关着
    if (userIntent) _subUserOpenMark(_HG.sid, true);
    // （复现实锤「还是从大变小」）两处时序漏洞——
    // ① 档位 key 必须用 pendingTid：展开链里 _subShow 先于 _subActivate 跑，
    //    active 还是 null→误判宽档，首帧写 50%；
    // ② 过渡恢复必须等下一帧：reflow 固化首帧布局后同 tick 恢复过渡，随后
    //    _subActivate 的窄档写入即播 50%→30% 收缩动画。
    //    rAF 下一帧恢复，本 tick 内后续写宽全在禁用期，同值写入无动画
    nodes.subPane.style.transition = 'none';
    _hgSubPctApply(_hgSubPctGet(_subPanePctKey(pendingTid)));
    nodes.subPane.style.display = 'flex';
    _HG.subOpen = true;
    void nodes.subPane.offsetWidth;
    raf(() => { if (nodes.subPane) nodes.subPane.style.transition = ''; }, _hgConn ? tabSignal(_hgConn) : undefined);
  }
  // 头像的底色按名字定：同一种类型永远是同一色
  function _hgAvaCls(name) {
    const c = (String(name || '?').charCodeAt(0) || 63) % 5;
    return 'h-ava-' + c;
  }
  // 窗格的身份行（头像、类型、模型）：只有拿不到子投影的窗格自己画——有投影的窗格由会话流带头
  function _subIdline(sc, type, model) {
    const mdl = String(model || '').split('[')[0].trim();
    const ty = _AGENT_LABEL[type] || type || '子代理';
    const idline = document.createElement('div');
    idline.className = 'hg-sub-grp hg-sub-headline';
    idline.innerHTML =
      `<div class="hg-sub-idline">` +
      `<span class="h-ava ${_hgAvaCls(ty)}">${esc(String(ty).charAt(0).toUpperCase())}</span>` +
      `<span class="hg-sub-idline-ty">${esc(ty)}</span>` +
      (mdl ? `<span class="h-mmodel">${esc(mdl)}</span>` : '') +
      `</div>`;
    sc.appendChild(idline);
  }
  // ==================== 子代理窗格 ====================
  // 对照 ZCode SubagentSessionSidePane = 完整 SessionPane（readOnly）的产品事实：子代理自己的会话用与主会话
  // 同款的结构呈现。窗格里的内容是会话流画的（flow/convhost.js，与主窗同一套），本文件只管 tab、容器和自愈
  function _subTabLabel(type, desc) {
    const d = String(desc || '').trim();
    if (d) return d.slice(0, 14) + (d.length > 14 ? '…' : '');
    return _AGENT_LABEL[type] || type || '子代理';
  }
  // ==================== 续派归一（SendMessage 必须接回原子代理 tab）====
  // CLI 把 SendMessage 续派包装成新 task id——事件流/档案/段全按包装 id 走，
  // 不归一则窗格为每个包装 id 开独立 tab（用户实锤「绝对禁止」）。零状态归一：
  // tabs 直命中 → agents 反查（原始 tid 的 taskId/agentId 关联任一命中）→ 原键。
  // agents 档案天然携带三向关联（X.taskId=A、包装 b.id.taskId=A），无需 alias 表。
  function _subTid(pid) {
    // 单点解析（tabs 直配 → aidKey → tidMap 得 aid →
    // tabs[aid] → tidMap 反扫）。aidKey 腿：p=agentId 形态（消息
    // 队列键=to/轮2 事件）在 live 窗口（tab 开于首见 tid、Sync 未到）
    // 靠它归回
    const p = String(pid || '');
    if (!p || _sub.tabs[p]) return p;
    const ak = (_HG.aidKey || {})[p];
    if (ak && _sub.tabs[ak]) return ak;
    const aid = (_HG.tidMap || {})[p];
    if (aid) {
      if (_sub.tabs[aid]) return aid;
      for (const t in _HG.tidMap) {
        if (_HG.tidMap[t] === aid && _sub.tabs[t]) return t;
      }
      return aid;   // 归回 agentId（_subOpen/_subReopen 按它定位转写，绝不单开包装 tab）
    }
    return p;
  }
  // 主窗说这个子代理停了（回合收尾时的统一清扫）：tab 记成终态。自愈循环只补没收尾的 tab；切回会话时
  // 「已完成且不是用户亲手打开」的 tab 也靠它清——没这一笔，档案一时不在的代理它的 tab 会被当成空壳反复重开
  function _subFinMark(tid) {
    const tb = _sub.tabs[_subTid(tid)];
    if (!tb) return;
    tb.fin = true;
  }
  function _subOpen(tid, type, desc, replay, silent) {
    if (!nodes.subPane) return;
    tid = _subTid(tid);   // 续派包装 id 归一——命中原 tab 直接激活，绝不另开
    if (!_sub.tabs[tid]) {
      const sc = document.createElement('div');
      sc.className = 'hg-sub-msgs'; sc.dataset.tid = tid;
      // tab 带模型角标（frontmatter 预显示；实跑 model 由
      // 子代理 assistant 事件到达时覆盖并重绘）
      // 运行态从档案派生——已完成代理被 tab 上限逐出后经
      // _subReopen 重建，不得回到「运行中」绿点（档案缺失的兜底才视为运行）
      // replay=true=历史回放 tab（无绿点、置灰、带「回放」徽章）
      // tab 标题优先用描述（ZCode 右侧 tab 用任务短题，类型进窗格头）
      const _ag = (_HG.agents || {})[tid] || {};
      const _lbType = _ag.type || type, _lbDesc = desc || _ag.desc || '';
      _sub.tabs[tid] = { label: _subTabLabel(_lbType, _lbDesc), type: _lbType, desc: _lbDesc, sc,
                         run: replay ? false : (!('done' in _ag) || !_ag.done),
                         err: !!_ag.err, replay: !!replay,
                         model: _ag.model || '',
                         // silent 建壳=后台自愈（可被自动清理）；
                         // 非 silent=用户主动打开（历史代理也要保留）
                         _userOpened: !silent };
      _sub.order.push(tid);
      // 上限 6 个 tab，最旧让位（伪 tab 常驻不让位；判据走 _subIsPseudo，
      // 文档标签也豁免）
      if (_sub.order.filter(x => !_subIsPseudo(x)).length > 6) {
        const old = _sub.order.find(x => !_subIsPseudo(x));
        if (old != null) {
          const otb = _sub.tabs[old];
          // 被逐出的正好是当前 active 时清空，否则 active
          // 悬空——silent 分支只隐藏新 sc，残留的旧 sc 无人隐藏，窗格在
          // 下一次 restore 前会堆叠多份内容。
          if (_sub.active === old) _sub.active = null;
          // 被逐出 tab 的子 store 同步关（el 随 sc.remove 脱离 DOM，
          // 此后无人能按 el 匹配到它——不关=EventSource 永久泄漏连接）
          try {
            if (otb && otb.sc)
              V4Main.subClose(otb.sc);
          } catch (_) {}
          _sub.order = _sub.order.filter(x => x !== old);
          if (otb && otb.sc.parentNode) otb.sc.remove();
          delete _sub.tabs[old];
        }
      }
      nodes.subBody.appendChild(sc);
      // 这里只建容器：内容与定稿都归会话流（调用方接着交给 V4Main.subOpen，见 flow/convhost.js 的子窗格那一侧）；
      // 没有子投影可订阅的（独立会话的协作代理拿不到真实 id）由 _subReplay 自己放头、占位说明与结论
    }
    // （用户实锤「切回 A 会话后子代理面板每秒自动从左往右轮换」）：
    // 后台自愈路径（_subEnsure/_subThinkPollTick 的补建）不能抢焦点——
    // 无条件 _subActivate 会让自愈循环里按 _sub.order 逐个补建 tab 时，
    // 界面被推着 1←2←3←4 地切。silent=true 只建不激活，补建完毕后由
    // _subRestoreActive 统一认领一次（用户要求「切会话保持上次打开的子代理」）。
    if (!silent) {
      _subShow(tid); _subTabsPaint(); _subActivate(tid);
    } else {
      // 后台补建不切 tab，但也不能只调 _subTabsPaint——那会漏掉
      // 「隐藏其它 sc / 按档位写宽度 / V4 store 焦点」三件事（实测漏掉时
      // 窗格内容多份堆叠、可见 tab 的 store 被 pause）。
      // 新 tab 先隐藏，界面状态交给 _subRestoreActive 统一同步（幂等；
      // active 悬空时它也会重新认领）。
      const scc = _sub.tabs[tid] && _sub.tabs[tid].sc;
      if (scc && _sub.active && _sub.active !== tid) scc.style.display = 'none';
      _subRestoreActive();
    }
  }

  /** 切回会话时恢复这个会话的侧边（<side-memo>）。switchTo 末尾调，排在
      DocView.restoreForSession 之后：文档标签的壳与装载归它，其余伪 tab 在这里按登记
      重建，再定下展开不展开、激活谁。真实代理 tab 这一刻多半还没建出来（自愈链稍后
      才建），记成 pending 交给 _subRestoreActive 认领。
      没有这一步的话：只有「用户亲手打开过」的会话会由自愈链 / 文档恢复两条路各自
      弹回来，AI 浏览器那种「会话里没有子代理、只有它一个 tab」的侧边切回来谁也不管
      （用户实锤「切回 A 会话，AI 浏览器没了，侧边框整个没有了」）。 */
  function _subRestoreForSession(sid) {
    const memo = sid ? (_subMemoBySid || {})[sid] : null;
    if (!memo || !nodes.subPane) return;
    if (!_subMemoWants(memo)) return;      // 用户关着的 / 切走时就没开：保持现状
    for (const t of memo.pseudo) {
      if (_sub.tabs[t]) continue;          // 文档标签的壳已被文档那边重建
      const fn = _subPseudoRebuild[t];
      if (!fn) continue;
      try { fn(); } catch (e) { if (typeof console !== 'undefined') console.warn('[subpane] 切回会话时重建标签失败：' + t, e); }
    }
    const plan = _subMemoPlan(memo, (t) => !!_sub.tabs[t], _subIsPseudo,
                              _sub.active, _sub.order[0] || '');
    _subRestorePending = plan.pending;
    if (!plan.show) return;                // 这一刻没有可显示的 tab：等自愈链把 pending 建出来
    // 「回合终结时自动来源收起窗格」照切走时那样：用户看着的（AI 浏览器、文档面板、
    // 亲手打开的）切回来不该在回合结束时自己收走；自动派发的照旧会收
    _sub.manual = memo.manual;
    _subShow(plan.activate, true);
    _subActivate(plan.activate);
  }

  /** 自愈补建完成后统一恢复界面状态。

      两个职责，缺一不可：
        ① active 无效（null / 指向已逐出的 tab）时重新认领——优先本会话
           上次打开的那个（用户要求「切会话保持上次打开的子代理」），
           否则 order 里第一个**真实代理** tab（不能认领伪 tab，否则窗格
           停在「会话动态」且宽度错档）。
        ② active 本来有效时**也要同步 chrome**：silent 补建期间 V4Main
           的 subOpen 会把焦点抢走、新 sc 也没被隐藏。这里
           补一次 _subSyncChrome，幂等。
  */
  function _subRestoreActive() {
    // （用户要求「已完成的子代理切会话回来应自动关掉对应 tab」）：
    // 先清掉「已完成且不是用户主动打开」的 tab。切会话回来时 tab 是
    // _subReset 清空后由自愈/镜像重建的，凡是档案已 done 的都属于历史
    // 残留——留着只是噪音。用户主动点开的历史代理（_userOpened）保留。
    try {
      const _dead = Object.keys(_sub.tabs).filter(t => {
        if (_subIsPseudo(t)) return false;
        const tb = _sub.tabs[t];
        if (!tb || tb._userOpened) return false;
        const ag = (_HG.agents || {})[t]
          || (_HG.agents || {})[(_HG.tidMap || {})[t] || ''] || null;
        // 档案明确 done，或主窗已说过它停了（tab 上的 fin）且不再运行
        return !!((ag && ag.done) || (tb.fin && !tb.run));
      });
      for (const t of _dead) _subDrop(t);
    } catch (_) {}
    // 切回会话时记下的激活 tab 是真实代理 tab、那会儿还没重建（<side-memo> 的
    // pending）：自愈链建出来后认领一次——放在清历史残留之后，建出来又被判成该清的
    // 不认领。只认领这一次，之后用户切到别的 tab 就是用户的选择
    if (_subRestorePending && _sub.tabs[_subRestorePending]) {
      const _p = _subRestorePending;
      _subRestorePending = '';
      _subShow(_p, true);
      _subActivate(_p);
      return;
    }
    if (!_sub.active || !_sub.tabs[_sub.active]) {
      let want = null;
      try { want = (_subActiveBySid || {})[_HG.sid] || null; } catch (_) {}
      const real = _sub.order.find(t => !_subIsPseudo(t) && _sub.tabs[t]);
      const target = (want && _sub.tabs[want]) ? want : (real || _sub.order[0] || null);
      if (!target) return;
      // （用户实锤「子代理页我明确都关掉了，切会话切回来 tab 还是弹，
      // 哪怕子代理早结束、主会话也结束了」）：**用户关闭意图优先**，
      // 不能被「有历史 active 就无条件恢复」覆盖——只要开过一次就每次切回
      // 都弹的话，用户的 ✕ 等于无效。
      // （用户令「开着的侧边切回不消失，除非用户手动关闭」）：这张表
      // 记的是「切走那一刻窗格开着吗」（_subReset 写，<side-memo>）——
      //   · true  = 切走时开着，不管当初是用户开的、AI 自动展开的还是文档面板
      //             → 切回来恢复
      //   · false = 用户亲手收起 / 关到最后一个不剩 → 保持关着
      // 本函数是自愈链的认领点（真实代理 tab 由它建出来），周期性被调用：用户在
      // 切回之后关掉窗格，三处关闭入口都记 false，所以不会被这里再弹出来
      const paneHidden = !_HG.subOpen;
      const userWants = _subUserOpenGet(_HG.sid) === true;
      if (!paneHidden) {
        // 窗格本来就开着（例如 _subReset 没关）：只需同步状态
        _subActivate(target);
        return;
      }
      if (userWants) {
        _subShow(target, true);
        _subActivate(target);
        return;
      }
      // 用户关着（或从未表达意图）：不弹窗，但仍要认领 active 并同步
      // chrome——否则后续派发/点胶囊打开时 tab 条是空的、宽度错档。
      _sub.active = target;
      _subSyncChrome(target);
      _subTabsPaint();
      return;
    }
    // active 有效：只同步界面状态，不动 active、不滚到底、不重绘目录
    _subSyncChrome(_sub.active);
    _subTabsPaint();
  }
  // ===== 窗格数据管道唯一入口（ZCode subscribe 对位）=====
  // 「开 tab→铺底→续流→定稿」一条管道全链通。别让触发点各管一段隐式接力
  //（开壳/建档/follow/目录/自愈各走各的）——没有入口拥有全链，任何一环
  // 改动下游就静默断。契约：tab 不在→建壳；从未铺底且 agentId 可得→force+alive
  // 铺底（_subReplay 内起 tick+follow 续流+按档案分诊定稿）；agentId 未
  // 得（task_started 未到）→挂起，task_started 再 ensure（幂等重入）；
  // 已铺底→零动作。**新增窗格触发点一律走本函数**（蓝图纪律）
  function _subEnsure(tid) {
    if (!tid) return null;
    const k = _subTid(tid);
    const a = _hgAg(tid) || (_HG.agents || {})[k] || (_HG.agents || {})[tid];
    let tb = _sub.tabs[k];
    if (!tb) {
      // （用户要求「已完成的子代理切会话回来应该自动关掉对应 tab，
      // 不切就不用管」）：**已结束的代理不由自愈链自动建 tab**——镜像
      // 事件对每个子代理都会调本函数，无条件建壳会让所有历史子代理
      // 全被重新建 tab。只有「仍在运行」的代理才自动建壳；已完成的等
      // 用户主动点开（_subReopen，走目录/行卡/胶囊），点开才建。
      if (a && a.done) return null;
      // silent：后台自愈补建不能抢焦点（用户实锤「切回会话后子代理面板
      // 每 2-5 秒从左往右自动轮换」，根因就是这里逐个 _subOpen 时切界面）
      _subOpen(k, (a && a.type) || 'Task', (a && a.desc) || '', undefined, true);
      tb = _sub.tabs[k];
      if (!tb) return null;
    }
    if (tb.conv) return tb;   // 会话流已挂着：健康的窗格不重建（重建=重新取全量投影、视图整个重来）
    const aid = (a && (a.taskId || a.agentId)) || ((_HG.tidMap || {})[tid]) || ((_HG.tidMap || {})[k]) || '';
    if (!aid) return tb;     // agentId 未得：挂起等 task_started 重入
    if (tb._ensAt && Date.now() - tb._ensAt < 3000) return tb;   // 铺底在途防重入
    tb._ensAt = Date.now();
    _subReplay(k, (a && a.type) || 'Task', (a && a.desc) || '', aid, true, true,
               true /* silent：自愈补建不抢焦点 */);
    return tb;
  }
  function _subReplay(tid, type, desc, agentId, force, alive, silent) {
    if (!nodes.subPane) return;
    const tid0 = tid;     // 归一前键留存——解析漏斗回填档案落在
                          // 包装键，归一键可能无档案，双查防活代理误判死
    tid = _subTid(tid);   // 包装 id/真实 agentId 均归一到原子代理 tab 键
    const a = (_HG.agents || {})[tid] || {};
    // （用户实锤「怎么变成 Task 了？还没有名？」）：desc 空时档案
    // 补名——否则 tab 落裸类型字（「Task」），活跃调研子代理看不出是谁。
    // 双键兜底：档案可能挂在包装键 tid0（归一键无档），与下方 _a2 生死判定
    // 同款双查；正向映射终级兜底（档案全 miss 时保实名）
    desc = desc || a.desc || ((_hgAg(tid0) || {}).desc) || '';
    // 协作档案有 taskId（=真实 agentId，转写可拉全量）——不走「过程不可回看」
    // 占位（那是过时判定，用户实锤途中关闭再开啥也没有）；
    // 无 taskId（连真实 id 都没反查到）才维持占位
    if (a.collab && !a.taskId && !agentId) {
      _subOpen(tid, type, desc, true, silent);
      const sc0 = _sub.tabs[tid] && _sub.tabs[tid].sc;
      if (sc0 && !sc0.dataset.collabNote) {
        sc0.dataset.collabNote = '1';
        // 没有子投影可订阅，窗格里没有会话流带头：身份行、占位说明、结论由这里自己放
        _subIdline(sc0, type, a.model || '');
        const n0 = document.createElement('div');
        n0.className = 'hg-sub-replay-note';
        n0.textContent = '独立会话协作代理——过程不可回看，仅结论可回看';
        sc0.appendChild(n0);
        if (a.result) {
          const concl = document.createElement('div');
          concl.className = 'hg-sub-concl';
          const c0 = document.createElement('div');
          c0.className = 'h-msg asst';
          c0.appendChild(mdBubble(a.result));
          concl.appendChild(c0);
          sc0.appendChild(concl);
        }
        _subFinMark(tid);
      }
      _sub.manual = true;
      return;
    }
    agentId = agentId || a.taskId || a.agentId || '';
    // （用户硬性要求「无条件能点开任意子代理」）：无 agentId 不弹 banner 了事
    // ——所有调用方（行卡/目录/胶囊）最后都汇到这里，是
    // 「点了必有反应」的最后一道关。交回解析漏斗按 tid 挖真实 agentId。
    if (!agentId) {
      _subResolveOpen(tid, type, desc); return;
    }
    // （用户实锤「SendMessage 明明活着却显示成了回放」）：tab 态按
    // 档案生死分——活代理=实况 tab（原名+绿点+秒表，镜像续流跟随当前环节），
    // 已结束=回放 tab（置灰徽章）。回放拉底机制不变（运行中也拉全量打底，
    // fetch 期挡增量/完成放行既有），仅 tab 态不误标。
    // 单点解析（一链一档）
    const _a2 = a.done === undefined ? (_hgAg(tid0) || {}) : a;
    const _alive = (alive === true)
      || (alive !== false && (_a2 && !_a2.done));
    _subOpen(tid, type, desc, !_alive, silent);
    const sc = _sub.tabs[tid] && _sub.tabs[tid].sc;
    if (!sc) return;
    if (sc.dataset.collabNote === '1') {
      // 占位窗格升级成实况 / 回放流：占位时手画的身份行、说明与旧结论不随会话流一起留着，
      // 不清掉就上下堆叠（说明还写着「过程不可回看」）
      for (const sel of ['.hg-sub-headline', '.hg-sub-replay-note', '.hg-sub-concl']) {
        const n = sc.querySelector(sel);
        if (n) n.remove();
      }
      delete sc.dataset.collabNote;
    }
    // 窗格里是会话流（与主窗同一套）：数据=子投影（快照铺底+增量续流），这里只把窗格容器交给它。空快照时它自己写
    // 「这个子代理还没有内容」并重对齐——打开必有内容
    V4Main.subOpen(sc, agentId, { tid: tid, type: type, desc: desc });
    // 给 tab 记上一笔，自愈检查（见 _subState）才知道它是健康的；认不出来的话每几秒当成空壳重开一次，每重开一次都是
    // 重新取一份全量投影、视图整个重建
    if (_sub.tabs[tid]) _sub.tabs[tid].conv = true;
    _sub.manual = true;
  }
  /** 把「激活一个 tab 时必须同步的界面状态」抽出来。

      silent 补建只「不调 _subActivate」是不够的——它顺带承担三件事，漏一件
      就是实测过的缺陷：
        ① 隐藏其它 sc（其余 .hg-sub-msgs 的 display 不设的话，
           CSS 的 display:flex 让它们全部可见 → 多份内容在窗格里堆叠）；
        ② 按激活 tab 的档位写宽度（伪 tab 窄档 / 实代理宽档）；
        ③ V4Main.subFocus（新 tab 的 store 起流，其余 pause——漏了会让
           可见 tab 的 store 被 subOpen 的副作用 pause 且永不恢复，
           窗格再也收不到新内容）。
      silent 补建后调用它一次即可，不需要切 tab、不需要滚动、不需要重绘目录。
  */
  function _subSyncChrome(tid) {
    if (!tid || !_sub.tabs[tid]) return;
    nodes.subBody.querySelectorAll('.hg-sub-msgs').forEach(x =>
      x.style.display = x.dataset.tid === tid ? '' : 'none');
    _hgSubPctApply(_hgSubPctGet());
    if (V4Main.subFocus) { try { V4Main.subFocus(tid); } catch (_) {} }
  }

  function _subActivate(tid) {
    if (!_sub.tabs[tid]) return;
    const prevKey = _sub.active ? _subPanePctKey(_sub.active) : '';
    _sub.active = tid;
    _subSyncChrome(tid);
    // 「打开文件」等伪 tab 与动态/目录不同档——切过去时要按新
    // 档位重写宽度。_subSyncChrome 里的 _hgSubPctApply 用的是**旧 active**
    // 算出的 key（顺序问题），所以要再补一次（幂等，同档时是同值写入）。
    const nowKey = _subPanePctKey(tid);
    if (nowKey !== prevKey) _hgSubPctApply(_hgSubPctGet(nowKey), nowKey);
    _subTabsPaint();
    // 目录不贴底滚动——_subScroll 为聊天流贴底设计，目录的主
    // 内容（正在运行）在顶部，贴底会直接落到已结束长列表尾
    // 动态页同豁免——状态总览主内容也在顶部（会话状态卡）
    if (!_subIsPseudo(tid)) _subScroll(tid);
    // 文档标签只在激活时做变更轮询（8 个标签 = 每 4 秒
    // 8 次 /api/doc/stat 是浪费）。docview 那边按这个钩子维护 _active。
    try { if (_subDocSetActive) _subDocSetActive(tid); } catch (_) {}
  }
  // tab 条的快照：画序、每一格的类名 / 图标 / 悬浮说明（纯读模块状态与 _HG.agents）
  function _subTabsView() {
    // 伪 tab 固定序「动态 → 目录 → 打开文件 → 任务管理」恒排最前，真实代理 tab 按出现序跟在后面；动态页渲染序
    // 恒在队首（order 数组保持插入序不动——_subDrop 的 `_sub.active = _sub.order[0]` 兜底行为不被扰动）
    const _paint = [_SUB_DYN, _SUB_DIR, _SUB_DOCOPEN, _SUB_TEAM].filter(t => _sub.tabs[t])
      .concat(_sub.order.filter(t => _sub.tabs[t]
        && t !== _SUB_DYN && t !== _SUB_DIR && t !== _SUB_DOCOPEN && t !== _SUB_TEAM));
    return _paint.map(t => {
      const tb = _sub.tabs[t];
      const _pseu = _subIsPseudo(t);   // 伪 tab：画图标不画圆点，悬浮只说视图
      // 模型进悬浮说明（用户令「模型名不要在 tab 上显示」——可见角标撤除；窗格头已有完整模型名）。tokens 也进悬浮
      const ag = (_HG.agents || {})[t] || {};
      const mdlFull = tb.model || '';
      const tip = _pseu ? (tb.desc || tb.label)
        : [tb.desc || tb.label,
           mdlFull ? '模型：' + mdlFull : '模型：主链模型（内置/无定义文件）',
           ag.tokens ? `用量：${ag.tokens} tokens · ${ag.toolN || 0} 次工具` : '']
          .filter(Boolean).join('\n');
      return {
        tid: t, pseudo: _pseu, label: tb.label, replay: !!tb.replay, tip,
        cls: 'hg-sub-tab' + (tb.run ? ' run' : tb.err ? ' err' : '') + (tb.replay ? ' replay' : '')
          + (t === _SUB_DIR ? ' dir' : t === _SUB_DYN ? ' dyn' : t === _SUB_AIBR ? ' aibr' : t === _SUB_TEAM ? ' team' : ''),
        ico: _pseu ? (t === _SUB_DYN ? '◉'
          : t === _SUB_AIBR ? (ICO16.globe || '◈')
          : t === _SUB_TEAM ? (ICO16.users || '◈')
          : t === _SUB_DOCOPEN ? (ICO16.folderOpen || '＋') : '☰') : '',
        xTip: tb.run ? '关闭视图（任务继续在后台跑）' : _pseu ? '关闭（点胶囊/入口随时重开）' : '关闭该 tab',
      };
    });
  }
  // 两份快照一样吗（逐格比，长度与顺序都算）：自愈 tick 每 2 秒来一次，没变不通知组件
  function _subTabsSame(a, b) {
    if (!a || !b || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      const x = a[i], y = b[i];
      if (x.tid !== y.tid || x.cls !== y.cls || x.ico !== y.ico || x.label !== y.label
          || x.replay !== y.replay || x.tip !== y.tip || x.xTip !== y.xTip || x.pseudo !== y.pseudo) return false;
    }
    return true;
  }
  let _subTabsLast = null;
  function _subTabsPaint() {             // 出快照、没变不写；画它的是 subpane/tabs.jsx（仓库里的 subTabs + subActive）
    const next = _subTabsView();
    if (_subTabsSame(_subTabsLast, next)) return;
    _subTabsLast = next;
    _HG.subTabs = next;
  }
  function _subScroll(tid) {
    const sc = _sub.tabs[tid] && _sub.tabs[tid].sc;
    if (sc) sc.scrollTop = sc.scrollHeight;
  }
  function _subTlGate(kind, text) {
    // 环境气泡过滤单点（问题d 根治）：黑名单对齐 transcript.py
    // _subagent_rows_from_jsonl 的协议噪音口径；SSE 摘要与 tail 喂入共用
    const t = String(text || '').trim();
    if (!t) return false;
    if (kind === 'text') {
      if (/^#(Environment|Notes|MCP Server Instructions)\b/.test(t)) return false;
      if (/^Caveat:/.test(t)) return false;
      if (/^<system-reminder>/.test(t)) return false;
    }
    return true;
  }
  async function _subTailFeed(aid) {
    // 转写增量→主窗里这个子代理那一行的实时摘要（agentId 键；offset 账本 subTail[agentId] 内存化，切会话清账后首拉全量）
    if (!aid) return;
    if (_subTailBusy[aid]) return;
    _subTailBusy[aid] = true;
    const sidAt = _HG.sid;
    try {
      const off = _HG.subTail[aid] || 0;
      const r = await fetch('/api/harness/subagent_tail?sid=' + encodeURIComponent(sidAt)
        + '&agent=' + encodeURIComponent(aid) + '&offset=' + off);
      const j = await r.json();
      if (_HG.sid !== sidAt || !j.ok || !j.found) return;
      if (typeof j.offset === 'number') _HG.subTail[aid] = j.offset;
      const txt = j.text || '';
      if (!txt) return;
      for (const ln of txt.split('\n')) {
        const s = ln.trim();
        if (!s) continue;
        let o; try { o = JSON.parse(s); } catch (_) { continue; }
        if (!o || o.isMeta) continue;   // isMeta 行整行丢（F3 白名单口径）
        const blocks = o.message && o.message.content;
        if (!Array.isArray(blocks)) continue;
        if (o.type === 'user') continue;   // user 行（tool_result/text）不进摘要
        const kept = [];
        for (const blk of blocks) {
          if (!blk) continue;
          if (blk.type === 'thinking' && String(blk.thinking || '').trim()) kept.push(blk);
          else if (blk.type === 'text' && _subTlGate('text', blk.text)) kept.push(blk);
          else if (blk.type === 'tool_use' && blk.name) kept.push(blk);
        }
        // tail 只供单行卡摘要（窗格行的唯一更新机制=follow 链「行数比对→
        // 全量重建」；tokens 计数归 SSE 单点——tail+SSE 双计且展示
        // 位以 tokens 为前提、完成时 usage 权威覆写）
        for (const blk of kept) {
          if (blk.type === 'thinking') agentLiveTo(aid, '思考中…');
          else if (blk.type === 'text') {
            agentLiveTo(aid, '正文 · ' + String(blk.text).replace(/\s+/g, ' ').trim().slice(0, 60));
          } else {
            const inp = blk.input || {};
            const hint = inp.command || inp.file_path || inp.path || inp.pattern ||
                         inp.query || inp.description || inp.subject || inp.prompt || '';
            agentLiveTo(aid, (_hToolLabel(blk.name) || '工具') + ' · ' + String(hint).slice(0, 64));
            // toolN 计数同归 SSE 单点
          }
        }
      }
    } catch (_) {}
    finally { _subTailBusy[aid] = false; }
  }

  // ===== 窗格三态（_subThinkPollTick 自愈判据）=====
  // final = 主窗说过它停了（回合收尾时的统一清扫），无需再动
  // live  = 会话流挂着（tab 上的 conv）：健康归它自己的订阅连接，没有可以停死的定时器
  // shell = 建了 tab、会话流还没挂上（代理号未到，或铺底在途）——只有这一种走自愈
  // none  = 没有 tab
  function _subState(tb) {
    if (!tb) return 'none';
    if (tb.fin) return 'final';
    if (tb.conv) return 'live';
    return 'shell';
  }
  function _subThinkPollTick() {
    if (!_HG.sid) return;
    // 这一刻只管自愈：空壳 tab（建了、会话流还没挂上）交回唯一入口补开——代理号到了就铺，没到等起跑帧重入（内置 3s 节流）。
    // 挂上会话流的 tab 归它自己的订阅连接管，这里不动；档案不在的保守不动
    for (const t in _sub.tabs) {
      if (String(t).indexOf('__') === 0) continue;   // 伪 tab（动态/目录/版本）
      if (_subState(_sub.tabs[t]) !== 'shell' || !_hgAg(t)) continue;
      try { _subEnsure(t); } catch (_) {}
    }
    // 自愈补建可能新建了 tab 但（silent）没有激活——补完统一认领一次，
    // 优先本会话上次打开的那个子代理。已有效 active 时直接返回，不打扰用户。
    _subRestoreActive();
    // 转写增量只在忙时、或有代理在跑时去取（协作后台代理跨回合续跑的常态时段也要取）
    if (!_HG.busy && !_hgAgentsRunning()) return;
    const ag = _HG.agents || {};
    for (const k in ag) {
      const a = ag[k];
      if (!a || a.done || (!a.taskId && !a.agentId)) continue;
      // 喂入键恒 agentId（与档案的键空间无关）
      _subTailFeed(a.taskId || a.agentId || k);
    }
  }
  function _subEnd() {                     // 回合终结：tab 不再是运行中；自动来源收起窗格
    let any = false;
    for (const t in _sub.tabs) {
      _sub.tabs[t].run = false; any = true;
    }
    if (any) _subTabsPaint();
    // 用户手动打开的窗格不自动收——用户正在围观，收走就是
    // 「弹了出来一会又收回去了」；只有 ✕ 手动关。切会话/关 tab 清空不变。
    if (nodes.subPane && !_sub.manual) { nodes.subPane.style.display = 'none'; _HG.subOpen = false; }
  }
export { _sub, _SUB_DIR, _SUB_DYN, _SUB_AIBR, _SUB_DOCA, _SUB_DOCU_PREFIX, _SUB_DOCOPEN, _SUB_TEAM, _subIsPseudo };
export { _hgSubPctApply, _hgSubRegion, _subActivate, _subActiveBySidForget, _subDirEnsure, _subDirOpen, _subDirRowClick };
export { _subDynEnsure, _subDynOpen, _subEnd, _subEnsure, _subFinMark, _subOpen, _subPanePctKey };
export { _subBindResize, _subReplay, _subReset, _subRestoreForSession, _subShow, _subTabsPaint, _subThinkPollTick, _subTid };
export { _subUserOpenMark, _subUserOpenGet, _subPseudoOnRebuild };
