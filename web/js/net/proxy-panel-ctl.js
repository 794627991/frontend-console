// 代理面板的控制器与行为（纯 JS，不拼界面结构）：状态轮询（core/poll.js 的 poller）、
// 操作反馈保鲜期、请求历史增量推进、压缩/重试配置弹窗的状态与提交、用量档位。React 组件
// （proxy-panel.jsx）订阅每连接的 _pxStore 按快照画；纯逻辑在 proxy-pure.js。
//
// conn 上与旧实现同名的字段（tab / wrap / pollTimer / tickTimer / seenHist）保留：关 tab 时 editor.js
// 的通用清理仍按老字段清。tab / wrap 由 buildProxyTab 自己建；组件挂载后只往 conn 上挂 React 根
// （_pxRoot），两个弹窗由组件经 portal 挂在 body 上、不挂到 conn。
import { connections, tabs, termArea } from '../core/util.js';
import { _initTabDrag, switchTab, tabClose, tabSignal, addTabDisposed } from '../core/tabs.js';
import { poller } from '../core/poll.js';
import { createStore } from '../core/store.js';
import { refreshSidebar } from '../term/sidebar.js';
import {
  statusClass, statsCards, routesView, histAdvance, biliInstallView, hrStatsView,
  hrCfgButton, retryCfgFmt, RETRY_CFG_TITLE, HR_CARDS,
} from './proxy-pure.js';
import { pxUsageInit } from './proxy-usage.js';

// jsx 渲染层在模块顶层登记 mountPane 回调（建 React 根），控制器建 tab 时经它挂载面板。
export const pxApi = { mountPane: null };

// 操作反馈（点按钮后的结果）用 keep 写，带 6s 保鲜期——期间轮询的状态文案让位，避免用户
// 看不到自己刚点的结果。bili 常驻提示另记一个 biliKeep（清它时不能动 keep）。
const MSG_KEEP_MS = 6000;

function _msgHeld(s) {
  return s.msgKeep && Date.now() < s.msgKeepUntil;
}
function _setMsg(conn, text, bad, keep) {
  const patch = { msg: { text: text || '', bad: !!bad } };
  if (keep) {
    patch.msgKeep = true;
    patch.msgKeepUntil = Date.now() + MSG_KEEP_MS;
  }
  conn._pxStore.set(patch);
}
function _msg(conn, text, bad) { _setMsg(conn, text, bad, false); }
function _msgKeep(conn, text, bad) { _setMsg(conn, text, bad, true); }

// base_url 的显示：永远是上游，重试代理的入口不上界面（用户令）；只在正文「上游地址」一块。
async function _loadProfiles(conn) {
  try {
    const j = await (await fetch('/api/claude/profiles')).json();
    conn.profiles = (j && j.ok && Array.isArray(j.profiles))
      ? j.profiles.map(p => ({ name: p.name, base_url: p.base_url, active: p.name === j.active })) : null;
  } catch (e) {
    conn.profiles = null;   // 拿不到方案表：只显示状态接口给的那一个上游
  }
}

// 每拍由状态接口派生出的视图按内容缓存：接口每拍回来的都是新对象，而仓库按引用判变——内容
// 没变还换新引用，等于每拍都通知、整面板重画（历史表整表协调一次）。键是内容，值是上一拍写进
// 仓库的那份；内容变了才换新的
function _view(conn, name, val) {
  const key = JSON.stringify(val);
  const views = conn._views || (conn._views = {});
  const last = views[name];
  if (last && last.key === key) return last.val;
  views[name] = { key, val };
  return val;
}

// 每轮状态快照落仓库：徽章、统计、上游地址、请求历史、bili 统计/安装行、两个配置按钮、提示文案。
function _landStatus(conn, j) {
  const s = conn._pxStore.get();
  conn._last = j;
  const held = _msgHeld(s);
  let msgNow = null;
  if (!held) {
    if (j.already_running) msgNow = { text: '检测到已有 Claude 代理实例在 37349 端口（原独立工具在跑）——面板仅展示，复用不杀', bad: false };
    else if (j.port_busy) msgNow = { text: '端口 37349 被其他程序占用，无法启动', bad: true };
    else msgNow = { text: '', bad: false };
  }
  // bili 常驻提示：压缩引擎没装 / 上次切换失败的原因；操作反馈保鲜期内让位。
  // 清的是 biliKeep 自己的标志，不动操作反馈的保鲜期。
  let biliKeep = s.biliKeep;
  if (!j.bili_ready && j.bili_mode === 'on') {
    biliKeep = true;
    if (!held) msgNow = { text: '压缩引擎未安装——下方「联网下载安装」一键装（需 Node ≥22 + 网络）；重试代理不受影响', bad: true };
  } else if (j.bili_last_err) {
    biliKeep = true;
    if (!held) msgNow = { text: j.bili_last_err, bad: true };
  } else if (biliKeep && !held) {
    biliKeep = false;
    msgNow = { text: '', bad: false };
  }
  const snap = j.snapshot;
  const hist = histAdvance(s.hist, s.seenHist, snap);
  const seenHist = hist ? hist.seen : 0;
  conn.seenHist = seenHist;
  // 有新行时 hist.rows 是新数组、照常写；没新行时它就是仓库里那一份，未运行时的空表也沿用同一份
  const patch = {
    status: String(j.status || 'STOPPED'),
    badgeCls: statusClass(j.status),
    running: !!j.running,
    stats: _view(conn, 'stats', statsCards(snap)),
    hist: hist ? hist.rows : _view(conn, 'hist', []),
    histSnap: snap ? 1 : -1,
    seenHist,
    bili: _view(conn, 'bili', biliInstallView(j)),
    hrStats: _view(conn, 'hrStats', hrStatsView(j)),
    hrCfg: _view(conn, 'hrCfg', hrCfgButton(j)),
    retryCfg: _view(conn, 'retryCfg', { text: retryCfgFmt(j.retry_cfg), title: RETRY_CFG_TITLE }),
    hrState: _view(conn, 'hrState', j),
    biliKeep,
  };
  if (msgNow) patch.msg = _view(conn, 'msg', msgNow);
  conn._pxStore.set(patch);
  // 各方案的真实上游在方案表里，不跟状态接口走：首次、默认上游变了、每 20 轮重拉一次；
  // 重拉回来按最新一轮的状态（conn._last）重算路由
  const reload = !conn._pfLoaded || j.direct_url !== conn._pfDirect || (conn._pfTicks || 0) >= 20;
  if (reload) {
    conn._pfLoaded = true; conn._pfDirect = j.direct_url; conn._pfTicks = 0;
    _loadProfiles(conn).then(() => { _landRoutes(conn, conn._last || j); });
  } else {
    _landRoutes(conn, j);
  }
  conn._pfTicks = (conn._pfTicks || 0) + 1;
}

// 上游地址一块 → 仓库（视图数据 + 缓存键：内容没变不通知，也不重写，免得冲掉选到一半的文字）
function _landRoutes(conn, j) {
  const rv = routesView(j, conn.profiles);
  const key = JSON.stringify([rv.state, rv.secHidden, rv.title, rv.rows]);
  if (key === conn._routesKey) return;
  conn._routesKey = key;
  conn._pxStore.set({ routes: rv });
}

async function _poll(conn, live) {
  try {
    const r = await fetch('/api/proxy/status');
    const j = await r.json();
    if (live && !live()) return;   // 这一拍已作废（超时 / 已停）：回来也不许动状态
    if (!j.ok) {
      // 后端降级返回（status_err）——面板冻结假 STOPPED 比报错更误导
      if (!conn._pollErrShown) { conn._pollErrShown = true; _msg(conn, '状态获取失败: ' + (j.status_err || '未知'), true); }
      return;
    }
    conn._pollErrShown = false;
    _landStatus(conn, j);
  } catch (e) {
    if (live && !live()) return;
    // 网络/解析失败同样不静默——连不上的原因要上屏
    if (!conn._pollErrShown) { conn._pollErrShown = true; _msg(conn, '状态轮询失败: ' + e, true); }
  }
}

// tab 激活/切走控制轮询（流畅守则：看不见不轮询）。poller 负责「隐藏不发、在途不叠、过期不作数、
// 随销毁信号停」；面板重新显示时由 onResumePoll 调 _startPoll 补一拍并重拉方案表。
function _startPoll(conn) {
  conn._pfLoaded = false;   // 面板重新显示：方案表重拉一次（用户可能刚在设置页改过方案）
  if (conn._poller) { conn._poller.poke(); return; }
  conn._poller = poller((live) => _poll(conn, live), {
    ms: 3000, signal: tabSignal(conn), immediate: false,
    visible: () => !!conn.wrap && conn.wrap.style.display !== 'none',
  });
  conn.pollTimer = conn._poller;   // 字段留着：关 tab 时 editor.js 的通用清理仍会照老名字清
  conn._poller.poke();             // 刚建出来（切回 / 面板首次显示）立即补一拍
}

async function _toggle(conn) {
  const s = conn._pxStore.get();
  if (s.busy) return;
  conn._pxStore.set({ busy: true });
  try {
    const running = s.status !== 'STOPPED';
    const r = await fetch('/api/proxy/' + (running ? 'stop' : 'start'), { method: 'POST' });
    const j = await r.json();
    _msgKeep(conn, j.msg || (j.ok ? '完成' : '操作失败'), !j.ok);
    if (running) { conn.seenHist = 0; conn._pxStore.set({ seenHist: 0, hist: [] }); }
    await _poll(conn);
  } catch (e) { _msg(conn, '请求失败: ' + e, true); }
  conn._pxStore.set({ busy: false });
}

async function _setMode(conn, mode) {
  try {
    const r = await fetch('/api/proxy/mode', { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }) });
    const j = await r.json();
    if (!j.ok) { _msg(conn, '切换失败: ' + (j.changed || []).join('; '), true); return; }
    _msg(conn, j.changed.length ? '已切换，重启 Claude Code / 开新会话后生效' : '已是目标模式，无需切换');
  } catch (e) { _msg(conn, '请求失败: ' + e, true); }
}

// 联网下载安装压缩引擎（billion-context 唯一安装入口）
async function _installBili(conn) {
  conn._pxStore.set({ biliBusy: true });
  try {
    const r = await fetch('/api/proxy/bili_install', { method: 'POST' });
    const d2 = await r.json();
    if (!d2.ok) _msg(conn, '启动失败：' + (d2.msg || ''), true);
  } catch (e) { _msg(conn, '启动失败: ' + e, true); }
  conn._pxStore.set({ biliBusy: false });
}

// ---- 两个配置弹窗：状态在仓库（modal / hrForm / retryForm），挂到 body 的节点由组件画 ----

// 重试弹窗的空表单：状态接口还没给过重试配置时先用它，弹窗一打开就能输入（字段与组件的兜底一致）
const RETRY_EMPTY_FORM = { attempts: '', seconds: '', backoff: false, cap: '' };

function _openRetryModal(conn) {
  const c = (conn._pxStore.get().hrState && conn._pxStore.get().hrState.retry_cfg) || null;
  conn._pxStore.set({ modal: 'retry', retryForm: _retryFormOf(c) });
  if (!c) {
    const base = conn._pxStore.get().retryForm;
    fetch('/api/proxy/retry').then(r => r.json())
      .then(j => {
        if (!j || !j.ok || !j.cfg || conn._pxStore.get().modal !== 'retry') return;
        conn._pxStore.set({ retryForm: _retryFormMerge(base, conn._pxStore.get().retryForm, _retryFormOf(j.cfg)) });
      })
      .catch(() => {});
  }
}
function _retryFormOf(cfg) {
  if (!cfg) return Object.assign({}, RETRY_EMPTY_FORM);
  return {
    attempts: cfg.max_attempts, seconds: cfg.max_retry_seconds,
    backoff: cfg.backoff_enabled !== false, cap: cfg.max_backoff_seconds,
  };
}
// 配置回来时只补用户没动过的字段：动过的（与打开时的初值不同）留着，不把正在输的冲掉
function _retryFormMerge(base, cur, fresh) {
  const out = Object.assign({}, fresh);
  for (const k of Object.keys(fresh)) if (cur[k] !== base[k]) out[k] = cur[k];
  return out;
}
// 关弹窗只清 modal：保存进行中关掉再重开，busy 仍由在途请求自己的完成路径复位，不叠第二个 POST
function _closeModal(conn) { conn._pxStore.set({ modal: '' }); }

async function _saveRetry(conn, form) {
  if (conn._pxStore.get().retryBusy) return;
  conn._pxStore.set({ retryBusy: true });
  try {
    const r = await fetch('/api/proxy/retry', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        max_attempts: parseInt(form.attempts, 10) || 0,
        max_retry_seconds: parseFloat(form.seconds) || 0,
        backoff_enabled: !!form.backoff,
        max_backoff_seconds: parseFloat(form.cap) || 10,
      }) });
    const j = await r.json();
    if (!j.ok) { _msg(conn, j.msg || '保存失败', true); conn._pxStore.set({ retryBusy: false }); return; }
    const s = conn._pxStore.get();
    const hrState = s.hrState ? Object.assign({}, s.hrState, { retry_cfg: j.cfg }) : s.hrState;
    conn._pxStore.set({ hrState, retryCfg: { text: retryCfgFmt(j.cfg), title: RETRY_CFG_TITLE }, retryBusy: false });
    _msg(conn, '重试策略已保存并热生效', false);
    _closeModal(conn);
  } catch (e) { _msg(conn, '请求失败: ' + e, true); conn._pxStore.set({ retryBusy: false }); }
}

function _openHrModal(conn) {
  const j = conn._pxStore.get().hrState || {};
  const hasHr = !!j.bili_ready;
  // 初始态：预选当前模式；on 需已装 billion-context 且代理在跑（与后端 apply_bili_mode 拒绝口径一致）；off 永远可选
  const canFull = hasHr && !!j.running;
  const cards = HR_CARDS.map(([k]) => ({ k, dis: !canFull && k !== 'off' }));
  conn._pxStore.set({
    modal: 'hr',
    hrForm: { mode: j.bili_mode || 'off', hasHr, cards },
  });
}

async function _applyHr(conn, mode) {
  const s = conn._pxStore.get();
  if (!mode || s.hrBusy) return;
  conn._pxStore.set({ hrBusy: true });
  try {
    const r = await fetch('/api/proxy/compression', { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }) });
    const jj = await r.json();
    const j = (s.hrState) || {};
    _msg(conn, jj.ok ? (mode === 'off' ? '已关闭压缩'
      : (j.running ? '切换中（bili 启动中，就绪自动切压缩链路）'
        : '已记住，启动代理后生效（下次启动自动拉起）'))
      : (jj.msg || '切换失败'), !jj.ok);
    conn._pxStore.set({ hrBusy: false });
    if (jj.ok) { _closeModal(conn); _poll(conn); }
  } catch (e) { _msg(conn, '请求失败: ' + e, true); conn._pxStore.set({ hrBusy: false }); }
}

// 建代理 tab（单例：已开就激活）
function buildProxyTab() {
  for (const pid in connections) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === 'proxy') { switchTab(pid); return; }
  }
  const portId = 'proxy:' + Date.now();
  const tab = document.createElement('div');
  tab.className = 'tab';
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico"><img src="/ico/proxy.png" style="width:14px;height:14px;vertical-align:-2px;" alt=""></span><span class="label">Claude Proxy</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => { if (e.target.classList.contains('close')) { e.stopPropagation(); tabClose(portId); return; } switchTab(portId); };

  const wrap = document.createElement('div');
  wrap.className = 'term-area';
  wrap.dataset.portId = portId;
  wrap.style.display = 'none';
  const es = termArea.querySelector('.empty-state');
  if (es) es.remove();
  tabs.insertBefore(tab, tabs.querySelector('.tab-bar-actions'));
  _initTabDrag(tab);
  termArea.appendChild(wrap);

  const conn = {
    portId,
    meta: { kind: 'proxy', label: 'Claude Proxy' },
    tab, wrap,
    pollTimer: null,
    tickTimer: null,   // 无倒计时（字段保留供通用清理）
    seenHist: 0,       // 历史表增量游标（后端 req_history_total）
    _poller: null,
  };
  conn._pxStore = createStore({
    status: 'STOPPED', badgeCls: statusClass('STOPPED'), running: false, busy: false,
    msg: { text: '', bad: false }, msgKeep: false, msgKeepUntil: 0,
    stats: null, routes: null,
    hist: [], histSnap: 0, seenHist: 0,
    bili: null, biliBusy: false, hrStats: { text: '', color: 'var(--muted)' }, hrCfg: hrCfgButton({}),
    retryCfg: { text: retryCfgFmt(null), title: '' },
    hrState: null, biliKeep: false,
    modal: '', retryForm: null, retryBusy: false, hrForm: null, hrBusy: false,
  });
  connections[portId] = conn;
  const ctl = {
    toggle: () => _toggle(conn),
    setMode: (m) => _setMode(conn, m),
    installBili: () => _installBili(conn),
    openRetry: () => _openRetryModal(conn),
    closeModal: () => _closeModal(conn),
    saveRetry: (form) => _saveRetry(conn, form),
    openHr: () => _openHrModal(conn),
    applyHr: (mode) => _applyHr(conn, mode),
    setRetryField: (k, v) => {
      const f = conn._pxStore.get().retryForm;
      if (f) conn._pxStore.set({ retryForm: Object.assign({}, f, { [k]: v }) });
    },
    pickHr: (mode) => {
      const f = conn._pxStore.get().hrForm;
      if (f) conn._pxStore.set({ hrForm: Object.assign({}, f, { mode }) });
    },
  };
  conn._pxCtl = ctl;
  if (pxApi.mountPane) conn._pxRoot = pxApi.mountPane(conn);
  pxUsageInit();
  conn.onResumePoll = () => _startPoll(conn);
  // 先切到本 tab（显示 wrap），switchTab 会回调 onResumePoll 建 poller 并补首拍
  switchTab(portId);
  if (!conn._poller) _startPoll(conn);
  refreshSidebar();
  return conn;
}

// 关 tab：停轮询、卸载 React 根
addTabDisposed((conn) => {
  if (!conn || !conn._poller && !conn._pxRoot) return;
  if (conn._poller) { conn._poller.stop(); conn._poller = null; conn.pollTimer = null; }
  if (conn._pxRoot) {
    try { conn._pxRoot.unmount(); } catch (_) {}
    conn._pxRoot = null;
  }
});

// 单测直接驱动控制器的钩子（不经 DOM / 轮询器）
export const __pxTest = { _poll, _msg, _msgKeep, _landStatus, _landRoutes, _openRetry: _openRetryModal, _saveRetry, _openHr: _openHrModal, _applyHr,
  _toggle, _setMode, _installBili, _startPoll };

export { buildProxyTab };
