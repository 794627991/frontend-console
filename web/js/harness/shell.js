// harness 外壳：tab 关闭链、右侧面板联动、代理状态徽标与侧栏扩展槽位。

// ---- 关闭 tab ----
import { activePortId, connections, set_activePortId, showBanner, sortKeyFn, termArea } from '../core/util.js';
import { addSwitchGuard, registerTabKind, removeConn, runTabDisposed, switchTab } from '../core/tabs.js';
import { refreshSidebar } from '../term/sidebar.js';
import { _aiPanelSyncBtn } from '../term/replay.js';
import { buildProxyTab } from '../net/proxy-panel.js';
import { _HG } from './base.js';
import { V4Main } from './v4main.js';
import { _subReset } from './subpane.js';
import { _hgModalReg } from './modal.js';
import { composerClose } from './composer/host.js';
import { buildClaudeHarnessTab } from './main.js';
;(function _hgPanelModeInit() {
  // 切换守卫登记在 tab 注册表上，在 switchTab 核心之前调用——此刻
  // activePortId 仍是旧值；auto 参数由核心函数自己持有，不经包装器转手。
  addSwitchGuard(function (portId) {
    const isHg = portId === 'harness:gui';
    const wasHg = activePortId === 'harness:gui';
    // harness tab 激活时右侧「终端助手」面板整体隐藏——会话动态在 harness
    // 内部分屏，面板对 harness 零用处
    if (isHg !== wasHg) _hgPanelMode(isHg);
  });
})()

// ---- 右侧面板隐藏开关（顶层定义：switchTab 守卫与 _harnessClose
// 都在闭包外调用它；只依赖 index.html 静态节点 #aiPanel，无闭包状态）----
// harness tab 激活期间面板整体 display:none，切走/关 tab 即恢复原样
// （折叠态由 aiToggle 自持不受影响）。
function _hgPanelMode(on) {
  const p = document.getElementById('aiPanel');
  if (!p) return;
  p.classList.toggle('hg-hide', !!on);
  // 折叠态展开按钮（标签栏右上角）跟着一起藏/显
  _aiPanelSyncBtn();
}

function _harnessClose(portId) {
  const _hgConn = connections[portId];
  if (!_hgConn) return;
  // 各域登记的清理 + 作废这个标签页的销毁信号；要在拆 DOM、清会话状态之前
  runTabDisposed(_hgConn);
  // 主 v4 store 随 tab 销毁关闭（EventSource/silentTimer 会泄漏）
  if (V4Main.close) {
    try { V4Main.close(); } catch(_) {}
  }
  // 顶栏与输入卡里交给 React 的那几块：节点马上要摘掉，根先卸
  try { composerClose(); } catch (_) {}
  _HG.conn = null; _HG.sid = null;
  // 关 tab 必须关掉本 tab 的弹窗：恢复会话/技能仓库/子代理模型等弹窗是
  // 自建 hg-modal-ov、挂 body 的，不随 wrap 移除——会盖在全窗上，误点
  // 「恢复」还会对已销毁面板发真实写请求。按**所有者**收口：表是全局单例，
  // 无条件 closeAll 会把版本面板（挂 body）正在用的确认框一起关掉。所有者
  // 由 modal.js 在创建时按「当时的活动 tab」打标。
  try {
    if (_hgModalReg) _hgModalReg.closeAll('harness:gui');
  } catch (_) {}
  // 负载悬浮卡在可选模块的面板（挂在它自己的 tab 上），harness tab 关闭无需清理它
  _HG.tps = null;
  _HG.ctxRing = null;   // 上下文圆环同属会话口径，随 tab 一起清
  // 残留态复位必须齐：dirty/busy/活动计时沿用上一轮的值时——dirty 漏复位
  // 会与「点 chip 删会话」叠加，重开后第一次点模型 chip 就可能删掉一条会话。
  // tab 即将销毁，这里只需清状态，不用走 setBusy 更新界面。
  _HG.dirty = false; _HG.busy = false;
  _HG.actStart = 0; _HG.teamMember = false;   // 活动计时与成员置灰同理，不带去下一场
  _HG.teamBtn = null; _HG.mcpOn = null; _HG.narrow = 0;   // 团队开关按钮、MCP 状态、窄屏档同理
  _HG.quote = null; _HG.memberTag = null;   // 引用属于输入草稿、成员说明属于刚关掉的那个会话，都不带去下一场
  _HG.teamTabs = []; _HG.sideKw = '';   // 成员 tab 条等下一次列表刷新重算；搜索框随页面重建，上一次搜的字不筛下一次的列表
  _HG.agentModels = null;   // 模型缓存随 tab 销毁（重开 tab 重新拉）
  _HG.agentModelsInvalid = null;
  _HG.dyn = null; _HG.todos = null; _HG.agents = null;   // 面板派生态随 tab 销毁
  _HG.skills = null; _HG.models = null;   // 技能/模型映射下次进 tab 重新拉
  _HG.pop = null; _HG.popAnchor = null; _HG.slash = null;   // 开着的弹层与斜杠菜单随面板走：锚点是旧面板的节点，不带去下一场
  _HG.mention = null; _HG.overlay = null; _HG.cwdHist = []; _HG.mcpInfo = null; _HG.mcpSheet = 'tools';   // @ 下拉、输入框衬底、目录下拉、MCP 弹层的数据同理
  // 分屏窗格档随 tab 销毁全清（_subReset 全局函数）：关 tab 直接销毁时
  // _sub.tabs/dynEl 不清则残留游离 DOM，重开 tab 若无历史会话自动 switchTo
  // （全新用户/列表拉取失败）就没有自愈入口，胶囊点击会被 stale 档案短路
  // 开出空分屏（__dyn__/__dir__ 同款）
  try { _subReset(); } catch(_) {}
  _hgConn.tab.remove();
  _hgConn.wrap.remove();
  removeConn(_hgConn);
  _hgPanelMode(false);   // 关 harness tab 还原右侧工具面板（剩余 tab 的 switchTab 会再兜一次）
  const remaining = Object.keys(connections).sort((a, b) => {
    const ka = sortKeyFn(a), kb = sortKeyFn(b);
    return ka[0] !== kb[0] ? ka[0] - kb[0] : (ka[1] < kb[1] ? -1 : ka[1] > kb[1] ? 1 : 0);
  });
  // 只有关的是**当前活动** tab 才自动回切：在编辑器/日志 tab 上关闭一个
  // 非活动的 harness tab，上下文不应被强行切走（editor.js 有这道门）。
  if (remaining.length && activePortId === portId) {
    switchTab(remaining[0], true);   // 自动回切不计 MRU
  } else if (!remaining.length) {
    // 一个都不剩 → 空态。关的是非活动 tab 且仍有剩余时无需任何动作：
    // activePortId 仍指向一个存在的 tab（被上面的 gate 排除的正是这种情况）。
    set_activePortId(null);
    termArea.innerHTML = '<div class="empty-state"><div class="big-icon"><svg width="30" height="30" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="12.2" r="1.1"/><path d="M5 9.2a4.2 4.2 0 0 1 6 0"/><path d="M2.7 6.9a7.5 7.5 0 0 1 10.6 0"/></svg></div><div class="title">暂无连接</div><div class="desc">点击顶部「新建连接」选择串口或 SSH，支持同时监控多个连接。每个连接独立标签页，互不干扰。</div></div>';   // 信号 path 同库 signal 字形（30px 空态大图标）
  }
  refreshSidebar();
}

// ---- 顶栏 Claude 按钮：开 harness 界面化对话 ----
// （用户令：内嵌终端这种**打开方式**去掉，设置里的「Claude 打开方式」选项
// 一并去掉；**只去掉这一种打开方式**，不能影响现有 harness 功能）固定走
// harness。harness 底层仍要拉起 claude 可执行文件，用 claude_conn 的共享
// 能力做查找与环境准备。
function claudeButtonAction() {
  buildClaudeHarnessTab({});
}

// ---- harness 侧栏的扩展槽位 ----
// 侧栏底部那几个入口按钮里，属于可选功能模块的（发行版可裁剪的）由模块自己经这里
// 登记后注入：fn(slot, wrap) 往 slot 里放自己的东西；wrap 是整个 harness 面板根节点
// （要找卡片上别的元素时用）。
// harness 不认识具体的模块，也不靠「接口 404 就把按钮藏起来」那类探测——模块
// 不在 = 没有登记 = 侧栏里没有它。每建一个 harness 面板调一次 mountSideExtras
// （对话面板可以关了再开；模块晚于面板加载的，自己往已有的槽位里补）。
const _sideExtras = [];
function addSideExtras(fn) {
  if (typeof fn !== 'function') throw new Error('[harness] addSideExtras: 要一个函数');
  _sideExtras.push(fn);
}
function mountSideExtras(wrap) {
  const slot = wrap && wrap.querySelector('[data-hg-side-extras]');
  if (!slot) return;
  for (const fn of _sideExtras) {
    try { fn(slot, wrap); } catch (e) { if (window.console) console.warn('[harness] 侧栏扩展注入失败', e); }
  }
}

// ---- Proxy 状态按钮：只显示代理运行态 + 点开代理面板 ----
// 模型负载悬浮卡在可选模块的面板（挂在它自己的 tab 上）——负载是
// 模型网关的数据，不是代理转发的数据。

function hgProxyRefreshState() {
  const fetchIt = async () => {
    try {
      const _ac = new AbortController();
      const _to = setTimeout(() => { try { _ac.abort(); } catch(_) {} }, 8000);
      let j;
      try {
        const r = await fetch('/api/proxy/status', { signal: _ac.signal });
        j = await r.json();
        // worker 还没起来时回的是 503：不拦的话下面的判定会把它当成「没运行」
        if (!r.ok) {
          const bad = new Error((j && j.err) || ('HTTP ' + r.status));
          bad.status = r.status;
          throw bad;
        }
      } finally { clearTimeout(_to); }
      let txt = '· 未运行', cls = ' off';
      if (j.already_running || j.running) {
        const retrying = (j.status === 'RETRY');
        txt = retrying ? '· 37349 重试中' : '· 37349 运行中';
        cls = ' on';
      } else if (j.port_busy) {
        txt = '· 端口被占'; cls = ' err';
      }
      document.querySelectorAll('[data-hg-proxy-state]').forEach(el => {
        el.textContent = txt;
        el.className = 'hg-proxy-state' + cls;
      });
    } catch (e) {
      // **失败不能静默**（用户实测：代理一直在跑，徽标却长期显示
      // 「未运行」）：请求超时/后端忙时若保持上一次的值，上一次恰好是
      // 「未运行」就会一直挂着。徽标标成「状态未知」而不是假装确定，
      // 并退避重试。worker 比页面晚就绪（启动时最长几十秒）的那一阵不算
      // 未知——它正在起，标成「启动中」。
      const starting = !!(e && e.status === 503);
      document.querySelectorAll('[data-hg-proxy-state]').forEach(el => {
        el.textContent = starting ? '· 启动中' : '· 状态未知';
        el.className = 'hg-proxy-state off';
      });
      if (window.console) console.warn('[proxy] 状态拉取失败，2s 后重试', e);
      clearTimeout(hgProxyRefreshState._retry);
      hgProxyRefreshState._retry = setTimeout(hgProxyRefreshState, 2000);
    }
  };
  fetchIt();
}
document.addEventListener('click', ev => {
  const btn = ev.target.closest('[data-hg-proxy-btn]');
  if (btn) buildProxyTab();
});
// 事件通知 + 兜底轮询：后端在代理状态变化点广播 SSE 信号，前端收到即拉一次
// status 同步显示。
//
// **两条保底**（用户实测：代理一直在跑、徽标长期显示「未运行」）：
//   ① 建连握手帧。它走默认事件（`data: {"type":"hello"}`，见 src/net/proxy.py
//      与 src/server.py），所以 `onmessage` 就能收到——监听器里用 `sense.js`
//      同一口径按 `type` 过滤。别改成监听命名事件：后端不发命名事件，挂了
//      也收不到。
//   ② 兜底轮询：SSE 只在「代理被本工具启停」时推，外部因素（别处拉起、
//      网络抖动吞掉一条）不覆盖。每 30s 拉一次，代价极小（一个 JSON）。
try {
  var _proxyES = null;
  var _proxyESRestart = function () {
    try {
      _proxyES = new EventSource('/api/proxy/events');
      // 握手帧（type=hello）与状态变化帧都走默认事件，一律刷一次状态；
      // 非 JSON 的噪音帧由 try 兜住。重连也走同一个入口（见下面的 onerror）。
      _proxyES.onmessage = () => hgProxyRefreshState();
      _proxyES.onerror = () => {
        if (_proxyES.readyState === EventSource.CLOSED) {
          try { _proxyES.close(); } catch (_) {}
          setTimeout(_proxyESRestart, 3000);
        }
      };
    } catch (_) {}
  };
  _proxyESRestart();
} catch (_) {}
hgProxyRefreshState();
// 兜底轮询（②）：30s 一次。页面隐藏时跳过，回来立刻补一次。
setInterval(function () {
  if (document.visibilityState === 'visible') hgProxyRefreshState();
}, 30000);
document.addEventListener('visibilitychange', function () {
  if (document.visibilityState === 'visible') hgProxyRefreshState();
});

// （开发期缓存穿透坑提醒）：页面 JS 的 ?v= 由后端长驻进程注入，
// 后端不重启则 URL 不变→浏览器命中旧缓存（用户刷新/重启页面均无效）。
// 加载时实时对比：页面注入版本 vs 后端当前版本，不一致提示重启工具。
(function () {
  try {
    var pageVer = (window._HG_VER || '').replace('v', '');
    if (!pageVer) return;
    fetch('/api/harness/version').then(r => r.json()).then(j => {
      var live = (j && j.harness) || '';
      if (live && pageVer !== live) {
        showBanner('工具内核已更新（页面 ' + pageVer + ' → 后端 ' + live
          + '）——请完全重启工具生效', 8000, true);
      }
    }).catch(() => {});
  } catch (_) {}
})();

// harness 类型在 tab 注册表上登记自己的两条关闭链：分组「全部关闭」与侧栏
// ✕（经通用入口 tabClose）都走 _harnessClose。harness 的 SSE 清理 + 后端
// /api/harness/disconnect 都在 _harnessClose 里，落 closeConnection 的通用
// 清理是另一套，不等价
registerTabKind('harness', {
  closeForGroup(pid) { _harnessClose(pid); },
  close(pid) { _harnessClose(pid); },
});

export { _harnessClose, addSideExtras, mountSideExtras, claudeButtonAction, hgProxyRefreshState };
