// ============================================================
// vcs-panel.js（用户令「版本独立成自带入口，与 Claude 解耦」）：
// 主区独立 tab——顶栏「版本」入口。版本本身与 Claude 无关（看的是 git/svn 工作副本）。
// 保留全部既有能力：工程选择 / 改动列表 / 勾选提交 / pull·update / 提交历史弹窗
// （master-detail + 筛选 + 翻页）/ 点行进 diff。
// 渲染层是 React（vcs-view.jsx，转译产物 vcs-view.js）：本文件是控制器——面板壳、提交历史
// 弹窗、提交确认弹窗、SSH 远端加速弹窗的状态经 vcs-state.js 的仓库推给渲染层；提交历史
// 弹窗里的左列 / 详情 / 分页器仍由本文件按选择器写 DOM（与既有的代次凭据判定一一对应）。
// API /api/vcs/*（src/vcs.py，文件树登记根安全模型）；diff 复用
// buildDiffViewerTab；写操作除撤销暂存外均显式确认（丢弃改动另先自动快照）；不做冲突解决。
// 状态：VCS = {root, data, log, out, busy, sel:Set, ts}（在 vcs-state.js）
// ============================================================
import { ICO16 } from '../core/icons.js';
import { activePortId, connections, esc, showBanner, tabs, termArea } from '../core/util.js';
import { _initTabDrag, addTabDisposed, registerTabKind, switchTab, tabClose, tabSignal } from '../core/tabs.js';
import { refreshSidebar } from '../term/sidebar.js';
import { buildDiffViewerTab } from '../editor/diff-viewer.js';
import { _HG } from '../harness/base.js';
import { _hgModalReg, hgModal, hgModalTrack } from '../harness/modal.js';
import { guard } from '../core/guard.js';
import { poller } from '../core/poll.js';
import {
  VCS, VCS_OPS, _vcsOp, panelStore, histStore, commitStore, remoteStore, vcsApi,
} from './vcs-state.js';
import {
  vcsDecoBadge, vcsFmtDt, vcsMergeRoots, vcsPickRoot, vcsHistPagerInfoHtml,
  vcsHistCountText, vcsHistRowsHtml, histPagerModel, vcsCommitFilesHtml, vcsCommitListHtml, vcsCommitNewHtml,
} from './vcs-pure.js';
import './vcs-view.js';
const VP_PORTID = 'vcs:panel';    // 主区 tab 的单例 portId
let _vpEl = null;                 // 面板根（React 宿主容器），tab 关闭时置空
let _vpRoot = null;               // 面板 React 根（mountPanel 返回的 {root, unmount}）
let _vpAlive = false;             // tab 是否在场（60s 轻轮询的存活判据）
let _vcsLogBusy = false;          // log 拉取防连点
// 回补的代次凭据——_vcsReloadLog 与 _vcsHistFetch 共写最近提交那个数组，后到的整体替换
// 会覆盖翻页追加（新增消失/页码回跳）：回补取号；弹窗取数一开始，在途的回补只作废
const _vcsLogReq = guard();
// 改动扫描的代次凭据：每开始一条扫描链取号；写操作成功、切工程只作废在途的那条
const _vcsChgReq = guard();
// status 拉取的代次凭据：每开始一趟 _vcsReload（手动 / 轻轮询）取号，之前那趟从此过期——
// 手动刷新与在途轻拍乱序回来时不互相覆盖
const _vcsReloadReq = guard();
let _vcsBusyMine = null;          // 当前 VCS.busy 是哪一趟置的（只由那一趟收）
let _vcsTs = 0;                   // 上次 status 拉取时刻（30s 激活缓存）
let _vcsTick = null;              // 60s 轻轮询（core/poll.js 的 poller）
let _vcsTickAc = null;            // 轻轮询的销毁信号（停轮询时作废）
let _vcsTickLive = null;          // 上一拍的 live 闭包（判上一拍是否已被看门狗作废）
// 被折叠的提交在途 / 失败的改动清单 HTML（成功结果进 VCS.cfCache，不进这张表）
let _vcsCfHtml = new Map();
const _vcsDecoBadge = vcsDecoBadge;
const _vcsFmtDt = vcsFmtDt;

// 面板快照同步（vcsApi.flush 包一层：挂载后同步刷 DOM，查询立即可见）
function _pushPanel(patch) {
  const fn = () => panelStore.set(patch);
  try { vcsApi.flush(fn); } catch (_) { fn(); }
}

// ==================== 生命周期（主区 tab）====================
// 入口：顶栏「版本」按钮 → init.js 绑 buildVcsPanelTab。单例，已开即切过去。
// 关闭：editor.js 的 _edCloseNow 检测 meta.kind==='vcs' 后调 vcsPanelTeardown。
// 与本功能无关的 harness 状态（_sub/_hgWrap）已全部解耦，Claude 页面不开也能用。
function vcsPanelTeardown() {
  _vcsHistClose();                 // 弹窗防御性关闭
  // 分支/Stash/标签弹窗是自建浮层（不进收口表），面板关了必须显式收掉
  try { _vcsOp('dlgClose')(); } catch (_) {}
  // 挂 body 的确认弹窗没有宿主可跟随销毁——面板已关但弹窗还盖在全窗上，
  // 误点「执行」会对已销毁面板发真实 git add / pull。closeAll 必须限定
  // owner：无参调用会关掉**所有**弹窗（含 Claude 面板的），别人的确认框
  // 被无辜收掉。
  try { if (_hgModalReg) _hgModalReg.closeAll('vcs:panel'); } catch (_) {}
  // SSH 配置弹窗自管宿主（挂 body、不进 _hgModalReg 收口
  // 表）——teardown 必须显式收掉，否则面板销毁后弹窗仍悬浮，保存/测试/
  // 断开继续对真实后端配置生效。
  _vcsRemoteClose();
  _vpAlive = false;
  _vcsReloadReq.revoke();   // 在途状态拍过期：回来不改 VCS.data
  _vcsTickStop();
  try { if (_vpRoot) _vpRoot.unmount(); } catch (_) {}
  _vpRoot = null;
  _vpEl = null;
  // root 保留：下次打开还是同一个工程
  VCS.data = null; VCS.log = null; VCS.out = ''; VCS.busy = false;
  VCS.sel = new Set();
  VCS.exp = new Set(); VCS.cfCache = new Map(); VCS.cfPending = new Set();   // 展开态与清单缓存随面板关闭清（换新 Map 即作废在途结果）
  _vcsCfHtml = new Map();
  panelStore.set({ roots: null, root: VCS.root, busy: false, data: null, log: null, total: undefined, out: '',
    selSet: new Set(), selSize: 0, expSet: new Set(), cfHtml: {}, showUnv: false, chgBusy: false });
}
function buildVcsPanelTab() {
  for (const pid in connections) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === 'vcs') { switchTab(pid); return; }
  }
  const portId = VP_PORTID;
  const tab = document.createElement('div');
  tab.className = 'tab';
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico">${ICO16.branch}</span>` +
    `<span class="label">版本控制</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => {
    if (e.target.classList.contains('close')) { e.stopPropagation(); tabClose(portId); return; }
    switchTab(portId);
  };
  const es = termArea.querySelector('.empty-state');
  if (es) es.remove();
  tabs.insertBefore(tab, tabs.querySelector('.tab-bar-actions'));
  _initTabDrag(tab);

  const wrap = document.createElement('div');
  wrap.className = 'term-area';
  wrap.dataset.portId = portId;
  wrap.style.display = 'none';
  const host = document.createElement('div');
  host.className = 'hg-vcs-host';
  wrap.appendChild(host);
  termArea.appendChild(wrap);

  const conn = { portId, meta: { kind: 'vcs', label: '版本控制' }, tab, wrap };
  connections[portId] = conn;

  _vpEl = host;
  _vpAlive = true;
  _vcsCfHtml = new Map();
  panelStore.set({ roots: null, root: '', busy: false, data: null, log: null, total: undefined, out: '',
    selSet: new Set(), selSize: 0, expSet: new Set(), cfHtml: {}, showUnv: false, chgBusy: false });
  if (vcsApi.mountPanel) _vpRoot = vcsApi.mountPanel(host, panelStore, VP_CTL);
  host.addEventListener('click', (e) => {
    const fr = e.target && e.target.closest && e.target.closest('.hg-vcs-cfrow[data-rev]');
    if (fr && host.contains(fr)) _vcsFileDiffClick(fr.dataset.rev, fr.dataset.path, fr.dataset.st, fr);
  }, { signal: tabSignal(conn) });

  switchTab(portId);
  refreshSidebar();
  _vcsActivate(true);
  return conn;
}
// 在场期 60s 轻轮询（git 改动/外部命令后自动跟上；不改动列表重扫）。
// 走 poller（建后常驻）：可见才发、在途不叠、过期那一拍不作数、随销毁信号停由公共件负责；
// 面板不在前台时 visible() 为假跳过那一拍
function _vcsTickStop() {
  if (_vcsTick) { try { _vcsTick.stop(); } catch (_) {} _vcsTick = null; }
  if (_vcsTickAc) { try { _vcsTickAc.abort(); } catch (_) {} _vcsTickAc = null; }
  _vcsTickLive = null;
}
function _vcsTickStart() {
  if (_vcsTick) return;
  const ac = new AbortController();
  _vcsTickAc = ac;
  _vcsTick = poller((live) => {
    if (!_vpAlive || !_vpEl) { _vcsTickStop(); return; }
    const prev = _vcsTickLive;
    _vcsTickLive = live;
    if (VCS.busy) {
      // 上一拍已被看门狗作废（请求挂死超时）而它自己还没回来：忙态归零、这一拍接手发新请求
      if (typeof prev === 'function' && !prev()) { _vcsBusyMine = null; VCS.busy = false; _vcsPaint(); }
      else return;
    }
    return _vcsReload(true, live);
  }, { ms: 60000, immediate: false, visible: () => activePortId === VP_PORTID && !!_vpEl && _vpAlive,
       signal: ac.signal });
}
// 激活按需刷新（30s 缓存；写操作后由调用方传 force）
function _vcsActivate(force) {
  if (!_vpEl) return;
  _vcsTickStart();
  const now = Date.now();
  if (!force && (VCS.data || VCS.busy) && now - _vcsTs < 30000) { _vcsPaint(); return; }
  if (!VCS.busy) _vcsReload();
  else _vcsPaint();
}
// 网络盘首次进入自动弹一次 SSH 引导（每个工程只弹一次，本地记忆）。
// 纯本地盘不会弹——_vcsRemoteAutoAsk 只在 remote_used==='smb' 且未配置时生效。
function _vcsRemoteAutoAsk() {
  if (!VCS.root) return;
  const D = VCS.data || {};
  if (D.remote_used !== 'smb') return;
  const root0 = VCS.root;               // 回调复检基准
  const key = 'hg-vcs-ssh-asked:' + root0;
  try { if (localStorage.getItem(key)) return; } catch (_) { return; }
  fetch('/api/vcs/remote/probe', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ root: root0 }) })
    .then(r => r.json()).then(j => {
      // 已配置过（或非网络盘）就不再打扰。
      // 600ms 窗口里面板可能已关/工程已切——不复检会出现
      // 「依据 A 工程的探测结论给 B 工程弹引导」或面板销毁后弹窗照弹。
      if (!_vpAlive || VCS.root !== root0) return;
      if (!j || !j.ok || j.configured || !j.is_network) return;
      try { localStorage.setItem(key, '1'); } catch (_) {}
      if (!document.getElementById('hgVcsRemoteDlg')) _vcsRemoteDialog();
    }).catch(() => {});
}
// 弹窗宿主：面板可能在任何 tab 之上打开，统一挂 body 层（不受 tab 显隐影响）
function _vpModalHost() { return document.body; }

// ==================== 提交历史弹窗 ====================
// 左列表(≤100)右详情 master-detail；数据吃 VCS.log 共享源（秒开），
// 打开时后台补刷新；点文件 → commit_diff → buildDiffViewerTab 主区 diff tab
//（harness tab 隐藏不销毁，回切弹窗原样）；Esc/遮罩/按钮/reset 四路关闭
// 全走 _vcsHistClose 唯一收口。
let _vcsHist = null;               // {ov, root, sel, detailReq, files:Map, escFn, q, qlog, ...}
// 弹窗取数的代次凭据：模块级一个——关窗只作废（revoke），重开窗口取新号，重开窗口那一瞬
// 旧响应回来也拦得住
const _vcsHistReq = guard();

// 公共 diff 点击：面板展开行与弹窗详情共用一份实现
function _vcsFileDiffClick(rev, path, st, rowEl) {
  (async () => {
    if (rowEl) rowEl.style.opacity = '.5';
    try {
      const j = await (await fetch('/api/vcs/commit_diff', { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: VCS.root, rev, path, st }) })).json();
      if (j.ok) buildDiffViewerTab(j.a, j.b).catch((e) => showBanner('diff 打开失败：' + e, 4000, true));
      else showBanner('提交 diff 获取失败：' + (j.err || ''), 4000, true);
    } catch (e) { showBanner('提交 diff 获取失败：' + e, 4000, true); }
    if (rowEl) rowEl.style.opacity = '';
  })();
}

// ==================== 历史弹窗交互 ====================
// 累积式分页 + 查询态分离 + 筛选工具栏 + pager + deco/复制/键盘
function _vcsHistQfp() {
  const q = _vcsHist.q;
  return JSON.stringify([q.text, q.author, q.since, q.until]);
}
function _vcsHistActive() {          // 活动数据（浏览累积 / 查询累积）
  // 图形视图数据独立存 H.graphLog——直接写回 VCS.log 的话，关闭图形后
  // 主缓存残留 --graph --all 顺序且 deco 全空（「排序不对 / 装饰消失」）。
  return _vcsHist.querying ? _vcsHist.qlog
    : (_vcsHist.graph ? (_vcsHist.graphLog || []) : VCS.log);
}
function _vcsHistBusy() {
  return _vcsHist.querying ? _vcsHist.qbusy : _vcsLogBusy;
}
function _vcsHistTotal() {
  // 图形视图带 --all，后端 total 仍是 rev-list --count HEAD 的口径
  //（不含其它分支），拿它判终点会提前截断——图形模式下当「未知」处理。
  if (_vcsHist && _vcsHist.graph) return undefined;
  return _vcsHist.querying ? _vcsHist.qtotal : VCS.total;
}

// 列表数据入口（浏览/查询路由 + 代次凭据/查询指纹双竞态校验）
// cb 参数——跳页（_vcsHistGoto）串行补拉用：落地与失败的那一趟都会收尾；被取代或作废
// 而丢弃的那一趟不收尾（跳页的补拉就此停住，等下一次取数再推进）
function _vcsHistFetch(reset, cb) {
  const H = _vcsHist;
  if (!H) { if (cb) cb(); return; }
  const mine = _vcsHistReq.claim();
  _vcsLogReq.revoke();   // 作废在途回补响应（同数组双写者互斥）
  const fp = _vcsHistQfp();
  if (H.querying) H.qbusy = true;
  const arr = H.querying ? H.qlog
    : (H.graph ? (H.graphLog = H.graphLog || []) : (VCS.log = VCS.log || []));
  const skip = reset ? 0 : arr.length;
  const oldest = arr.length ? arr[arr.length - 1].rev : '';
  const isSvn = ((VCS.data || {}).vcs === 'svn');
  // limit 取用户选定每页条数——硬编码 100 的话「每页 20」选了也只按 100 拉
  const _lim = H.size || 100;
  const body = { root: VCS.root, limit: _lim, skip: isSvn ? 0 : skip };
  if (H.graph && !isSvn) { body.graph = 1; body.all = 1; }
  if (isSvn && !reset && oldest) body.before_rev = String(parseInt(oldest, 10) - 1 || 0);
  Object.assign(body, H.q);
  fetch('/api/vcs/log', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body) })
    .then(r => r.json()).then(j => {
      // 竞态：旧响应丢弃——凭据认「关窗、被更新的取数取代」，指纹认「筛选条件变了」
      if (!H || !_vcsHistReq.live(mine) || _vcsHistQfp() !== fp) return;
      if (H.querying) H.qbusy = false;
      if (!j.ok) {
        H.fetchErr = j.err || '获取失败';
        if (!H.querying && !H.graph) { VCS.log = null; VCS.total = undefined; }
        _vcsHistPaintList(true);
        if (cb) cb();
        return;
      }
      H.fetchErr = null;
      if (reset) H.exhausted = false;
      const tgt = H.querying ? H.qlog
        : (H.graph ? (H.graphLog = H.graphLog || []) : VCS.log);
      // （用户实锤「任意切一下 git 排序就不对」）：HEAD 指纹变化 =
      // 上下文已切换（换分支/rebase/重置）——已载数组是旧上下文的，追加
      // 只会产出「旧块在前新块在后」的两段拼接。整表作废重建。
      const jHead = j.head || '';
      const ctxChanged = !isSvn && jHead && VCS.head_fp && jHead !== VCS.head_fp;
      if (jHead) VCS.head_fp = jHead;
      if (ctxChanged) {
        tgt.length = 0;
        tgt.push(...(j.commits || []));
        H.exhausted = false;
        if (!H.querying && !H.graph) VCS.total = j.total;
        else if (H.querying) H.qtotal = j.total;
        else H.graphTotal = j.total;
        H.page = 1;
        H.rounds = 0;
        _vcsHistPaintList(true);
        if (!H.querying) _vcsPaint();
        if (cb) cb();
        return;
      }
      const known = new Set(tgt.map(c => c.rev));
      const add = (j.commits || []).filter(c => c.rev && !known.has(c.rev));
      if (reset) { tgt.length = 0; tgt.push(...(j.commits || [])); }
      else tgt.push(...add);
      // 后端仅 skip==0 附 total——追加响应无 total 时保住已有精确值
      //（undefined 覆盖会让翻一页「共523条」降级「已载200条」）
      if (j.total !== undefined) {
        if (H.querying) H.qtotal = j.total;
        else if (H.graph) H.graphTotal = j.total;
        else VCS.total = j.total;
      }
      // svn 无 total 的终点信号——追加响应去重后零新增=已到最早
      if (!reset && add.length === 0) H.exhausted = true;
      // 记录本页返回量——svn 无 total 时终点判据用「本页不足 limit」
      //（整百启发式在恰整百时恒判未到底）
      H.lastBatch = (j.commits || []).length;
      H.lastLimit = _lim;
      // 漂移补齐：skip 语义下新提交顶入取不满一页 → 追拉（≤3 轮）
      if (!reset && !isSvn && add.length < (j.commits || []).length
          && (j.commits || []).length >= _lim && H.rounds < 3) {
        H.rounds++;
        _vcsHistFetch(false, cb);
        return;
      }
      H.rounds = 0;
      if (reset && H.sel && !tgt.some(c => c.rev === H.sel)) {
        H.sel = null;
        const d = H.ov.querySelector('[data-vcs-hdetail]');
        if (d) d.innerHTML = '<div class="hg-vcs-empty">← 在左侧选择一个提交查看详情</div>';
      }
      _vcsHistPaintList(true);
      if (!H.querying) _vcsPaint();   // 面板共享源同步
      if (cb) cb();
    }).catch(e => {
      if (H && _vcsHistReq.live(mine)) {
        if (H.querying) H.qbusy = false;
        H.fetchErr = String(e);
        _vcsHistPaintList(true);
        // 收尾也只认作数的那一趟：被取代的补拉那趟在这里收尾，会再发一趟补拉，把用户刚发起的
        // 那趟（改筛选、点重置）顶掉
        if (cb) cb();
      }
    });
}

function _vcsHistOpen() {
  // 守卫为真但 DOM 无弹窗=历史异常泄漏态——复位放行，别永久「点了没反应」
  if (_vcsHist && !_vcsHist.ov || (_vcsHist && !_vcsHist.ov.isConnected)) { _vcsHist = null; }
  if (_vcsHist) { return; }        // 双开守卫
  const D = VCS.data;
  if (!D || !D.tool) { showBanner('当前工程不可用版本控制操作', 3000, true); return; }
  const isSvn = D.vcs === 'svn';
  const size = parseInt(localStorage.getItem('hg-vcs-histsize') || '20', 10) || 20;
  const ov = document.createElement('div');
  ov.className = 'hg-modal-ov';
  const escFn = (e) => {
    if (e.key === 'Escape') { _vcsHistClose(); return; }
    // ↑↓ 键盘导航（焦点不在输入控件时）
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && _vcsHist) {
      const t = e.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA')) return;
      const rows = Array.from(_vcsHist.ov.querySelectorAll('[data-hrev]'));
      if (!rows.length) return;
      e.preventDefault();
      let idx = rows.findIndex(r => r.dataset.hrev === _vcsHist.sel);
      idx = e.key === 'ArrowDown' ? Math.min(rows.length - 1, idx + 1)
                                  : Math.max(0, idx <= 0 ? 0 : idx - 1);
      rows[idx].click();
      rows[idx].scrollIntoView({ block: 'nearest' });
    }
  };
  document.addEventListener('keydown', escFn);
  _vcsHist = { ov, sel: null, files: new Map(), escFn, detailReq: guard(),
               q: { text: '', author: '', since: '', until: '' },
               qlog: [], qbusy: false, qtotal: undefined, querying: false, exhausted: false,
               page: 1, size, rounds: 0, fetchErr: null, debT: null,
               graph: false };   // 图形视图（--graph --all，合并分叉可见）
  // 壳由 React 渲染（工具条 / 列表与详情容器 / 分页器 / 动作条）：页大小 / 图形 / 快捷档走 ctl 回调；
  // 清除筛选按钮只有显隐受控（clearShow），点击仍由控制器绑原生监听；文本与日期输入也由控制器
  // 直接绑监听（防抖输入不经过 React 值）
  const _applyQ = () => {
    const H = _vcsHist; if (!H) return;
    const has = !!(H.q.text || H.q.author || H.q.since || H.q.until);
    H.querying = has;
    H.page = 1;
    H.qlog.length = 0;
    histStore.set({ clearShow: has });
    const dl = H.ov.querySelector('#hg-vcs-authors');
    if (dl) {
      const seen = new Set();
      dl.innerHTML = Array.from(VCS.log || []).map(c => c.author)
        .filter(a => a && !seen.has(a) && seen.add(a)).slice(0, 30)
        .map(a => `<option value="${esc(a)}">`).join('');
    }
    _vcsHistFetch(true);   // 两态统一走 fetch（浏览态 reset=⟳ 同义）
  };
  const _debounced = () => {
    clearTimeout(_vcsHist.debT);
    _vcsHist.debT = setTimeout(_applyQ, 400);
  };
  const ctl = {
    close() { _vcsHistClose(); },
    refresh() {
      // ⟳ 统一回补语义——查询态走 fetch(reset)，浏览态走 _vcsReloadLog
      //（回补到已载量 ≤500，不缩回 100）。
      // 图形模式也必须走 fetch(reset)：_vcsReloadLog 只写
      // VCS.log，graphLog 无写入口，走它点 ⟳ 刷不动图形列表。
      if (_vcsHist && (_vcsHist.querying || _vcsHist.graph)) _vcsHistFetch(true);
      else _vcsReloadLog();
    },
    prev() {
      if (_vcsHist && _vcsHist.page > 1) { _vcsHist.page--; _vcsHistPaintList(true); }
    },
    next() {
      const H = _vcsHist; if (!H) return;
      const arr = _vcsHistActive();
      const pages = Math.max(1, Math.ceil(arr.length / H.size));
      if (H.page < pages) { H.page++; _vcsHistPaintList(true); return; }
      // 当前末页且可能还有更早——拉下一块（svn 无 total：exhausted 信号
      // 或本页不足 limit 判据；before_rev 已到 r1 边界不再发）。
      // svn 无 total 终点=本页不足 limit（整百启发式在恰载满一页时恒真，
      // 会造成「还能加载」逐百新增）。
      const atEnd = histPagerModel(H, arr, _vcsHistTotal()).atEnd;
      const oldest = arr.length ? arr[arr.length - 1].rev : '';
      const svnEnd = ((VCS.data || {}).vcs === 'svn')
        && oldest && parseInt(oldest, 10) <= 1;
      if (!atEnd && !svnEnd && !_vcsHistBusy()) { H.page++; _vcsHistFetch(false); }
    },
    size(v) {
      const H = _vcsHist; if (!H) return;
      H.size = +v || 20;
      histStore.set({ size: H.size });
      try { localStorage.setItem('hg-vcs-histsize', String(H.size)); } catch (_) {}
      const arr = _vcsHistActive();
      H.page = Math.min(H.page, Math.max(1, Math.ceil(arr.length / H.size)));
      _vcsHistPaintList(true);
    },
    // 图形视图开关——只影响新拉取的查询，就地切换不串数据
    graph() {
      const H = _vcsHist; if (!H) return;
      H.graph = !H.graph;
      histStore.set({ graph: H.graph });
      _vcsHistFetch(true);
    },
    chip(kind) {
      const H = _vcsHist; if (!H) return;
      const fmt = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
      const back = n => { const d = new Date(); d.setDate(d.getDate() - n); return fmt(d); };
      const today = fmt(new Date());
      if (kind === 'today') { H.q.since = today; H.q.until = today; }
      else if (kind === '7d') { H.q.since = back(6); H.q.until = today; }
      else { H.q.since = back(29); H.q.until = today; }
      const si = ov.querySelector('[data-vcs-hq="since"]'); if (si) si.value = H.q.since;
      const ui = ov.querySelector('[data-vcs-hq="until"]'); if (ui) ui.value = H.q.until;
      histStore.set({ chipOn: kind });
      _applyQ();
    },
  };
  // 壳由 React 渲染（工具条 / 列表与详情容器 / 分页器 / 动作条），这里只给初值与挂根
  histStore.set({ open: true, vcs: D.vcs || '', branch: D.branch || '', isSvn, size, graph: false,
    searchPh: isSvn ? '关键字（svn 整串匹配，含作者/日期）' : '关键字（多词 AND，含正文）',
    clearShow: false, chipOn: '' });
  const hm = vcsApi.mountHist ? vcsApi.mountHist(ov, histStore, ctl) : null;
  _vcsHist.root = hm || null;   // {root, unmount}：关窗时先卸 React 根再摘遮罩
  ov.addEventListener('click', (e) => { if (e.target === ov) _vcsHistClose(); });
  // 筛选输入绑定（S3）：输入防抖 400ms / 日期即变；chips 与清除在 ctl 里
  ov.querySelectorAll('[data-vcs-hq]').forEach(inp => {
    const k = inp.dataset.vcsHq;
    if (k === 'text' || k === 'author') inp.addEventListener('input', () => { _vcsHist.q[k] = inp.value.trim(); _debounced(); });
    else inp.addEventListener('change', () => { _vcsHist.q[k] = inp.value; _applyQ(); });
  });
  ov.querySelector('[data-vcs-hclear]').onclick = () => {
    const H = _vcsHist; if (!H) return;
    H.q = { text: '', author: '', since: '', until: '' };
    ov.querySelectorAll('[data-vcs-hq]').forEach(i => i.value = '');
    histStore.set({ chipOn: '' });
    _applyQ();
  };
  _vpModalHost().appendChild(ov);
  // 详情区 React 渲染时是空容器（内容由本文件写 innerHTML），这里先落初始占位
  {
    const d0 = ov.querySelector('[data-vcs-hdetail]');
    if (d0) d0.innerHTML = '<div class="hg-vcs-empty">← 在左侧选择一个提交查看详情</div>';
  }
  // 打开必补拉；先显已载再补
  if (!_vcsLogBusy) _vcsReloadLog();
  _vcsHistPaintList(false);
}

function _vcsHistClose() {
  if (!_vcsHist) return;
  _vcsHistReq.revoke();   // 关窗即作废在途的取数——重开瞬间的 RTT 窗口也拦
  _vcsHist.detailReq.kill();   // 在途的详情请求：这个窗口不会再开了
  clearTimeout(_vcsHist.debT);
  try { document.removeEventListener('keydown', _vcsHist.escFn); } catch (_) {}
  const _ovC = _vcsHist.ov;
  const _rootC = _vcsHist.root;
  try { histStore.set({ open: false }); } catch (_) {}
  _vcsHist = null;   // 置空前置于 remove——remove 抛错也不留死守卫
  if (_rootC && _rootC.unmount) { try { _rootC.unmount(); } catch (_) {} }
  try { _ovC.remove(); } catch (_) {}
}

function _vcsHistPaintList(keepSel) {
  if (!_vcsHist) return;
  const H = _vcsHist;
  const listEl = H.ov.querySelector('[data-vcs-hlist]');
  if (!listEl) return;
  const arr = _vcsHistActive();
  if (H.fetchErr) {
    listEl.innerHTML = '<div class="hg-vcs-empty">' + esc(H.fetchErr) + '——点 ⟳ 刷新重试</div>';
    _vcsHistPager();
    return;
  }
  if (!arr) {
    listEl.innerHTML = '<div class="hg-vcs-empty">' + (H.querying
      ? (_vcsHistBusy() ? '搜索中…' : '无匹配——调整关键字/时间范围')
      : (_vcsLogBusy ? '加载中…' : '暂无数据——点 ⟳ 刷新')) + '</div>';
    _vcsHistPager();
    return;
  }
  if (!arr.length) {
    listEl.innerHTML = '<div class="hg-vcs-empty">' + (
      _vcsHistBusy() ? (H.querying ? '搜索中…' : '加载中…')
      : H.querying ? '无匹配提交——调整关键字/时间范围，或 ✕ 清除筛选'
      : '还没有提交记录') + '</div>';
    _vcsHistPager();
    return;
  }
  if (keepSel && H.sel && !arr.some(c => c.rev === H.sel)) {
    H.sel = null;
    const d = H.ov.querySelector('[data-vcs-hdetail]');
    if (d) d.innerHTML = '<div class="hg-vcs-empty">← 在左侧选择一个提交查看详情</div>';
  }
  const pages = Math.max(1, Math.ceil(arr.length / H.size));
  H.page = Math.min(H.page, pages);
  const pg = arr.slice((H.page - 1) * H.size, H.page * H.size);
  listEl.innerHTML = vcsHistRowsHtml(pg, H.sel);
  listEl.querySelectorAll('[data-hrev]').forEach(row => {
    row.onclick = (e) => {
      if (e.target.closest('[data-copy]')) return;
      _vcsHistSelect(row.dataset.hrev);
    };
  });
  listEl.querySelectorAll('[data-copy]').forEach(b => b.onclick = (e) => {
    e.stopPropagation();
    try {
      navigator.clipboard.writeText(b.dataset.copy)
        .then(() => showBanner('已复制 ' + b.dataset.copy.slice(0, 12) + '…', 1800))
        .catch(() => showBanner('复制失败', 2000, true));
    } catch (_) { showBanner('复制失败', 2000, true); }
  });
  _vcsHistPager();
}

function _vcsHistPager() {
  const H = _vcsHist; if (!H) return;
  const arr = _vcsHistActive();
  const info = H.ov.querySelector('[data-vcs-hpginfo]');
  const cnt = H.ov.querySelector('[data-vcs-hcount]');
  const prev = H.ov.querySelector('[data-vcs-hprev]');
  const next = H.ov.querySelector('[data-vcs-hnext]');
  const n = (arr || []).length;
  const total = _vcsHistTotal();
  const pm = histPagerModel(H, arr, total);
  const atEnd = pm.atEnd;
  // （用户批注「初始页数不对，803 条应按总数显示页数」）：总数已知
  //（git rev-list/查询 qtotal）显示真实总页数；svn 无 total 保持已载页数诚实
  const vpages = pm.vpages;
  if (info) {
    // 页码可编辑跳转（Enter/失焦触发 _vcsHistGoto——已载内直跳、
    // 不足自动补拉）；重绘重建 input，值随 H.page
    info.innerHTML = vcsHistPagerInfoHtml(n, H.page, vpages);
    const inp = info.querySelector('.hg-vcs-hpgin');
    if (inp) inp.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      e.preventDefault(); e.stopPropagation();
      const v = parseInt(inp.value, 10);
      if (v >= 1) _vcsHistGoto(v);
    });
  }
  if (prev) prev.disabled = H.page <= 1;
  // next 可点性按已载页判定（› 到已载末页再点=拉下一块，累积式语义不变）
  if (next) next.disabled = !n || (H.page >= pm.loadedPages && atEnd && !_vcsHistBusy());
  if (cnt) cnt.textContent = vcsHistCountText(n, total, atEnd);
}

// （用户批注「没有页跳转」）：跳到第 p 页——已载内直跳；不足自动
// 串行补拉（每轮 100 条，12 轮封顶防巨仓长拉；svn 无 total 按
// exhausted/非整百启发式判到底）；deepseek 首次跳远页会有 1~2s 补拉延迟
function _vcsHistGoto(p) {
  const H = _vcsHist; if (!H) return;
  const arr = _vcsHistActive();
  if (!arr || !arr.length) return;
  const total = _vcsHistTotal();
  const vpages = total != null ? Math.max(1, Math.ceil(total / H.size))
    : Math.max(1, Math.ceil(arr.length / H.size));
  p = Math.min(p, vpages);
  const need = p * H.size;
  if (arr.length >= need || (total != null && arr.length >= total)) {
    H.page = p; _vcsHistPaintList(true); return;
  }
  if (_vcsHistBusy()) return;
  let rounds = 0;
  const _step = () => {
    const a2 = _vcsHistActive();
    const t2 = _vcsHistTotal();
    const endKnown = t2 != null ? a2.length >= t2
      : (H.exhausted || !(a2.length && a2.length % 100 === 0));
    if (a2.length >= need || endKnown || ++rounds > 12 || !H.ov.isConnected) {
      H.page = Math.min(p, Math.max(1, Math.ceil(a2.length / H.size)));
      _vcsHistPaintList(true);
      return;
    }
    _vcsHistFetch(false, _step);
  };
  _step();
}

function _vcsHistSelect(rev) {
  if (!_vcsHist || !rev) return;
  _vcsHist.sel = rev;
  _vcsHist.ov.querySelectorAll('[data-hrev]').forEach(r =>
    r.classList.toggle('on', r.dataset.hrev === rev));
  _vcsHistDetail(rev);
}

function _vcsHistDetail(rev) {
  if (!_vcsHist) return;
  const dEl = _vcsHist.ov.querySelector('[data-vcs-hdetail]');
  if (!dEl) return;
  const c = _vcsHistActive().find(x => x.rev === rev);
  if (!c) { dEl.innerHTML = '<div class="hg-vcs-empty">提交不在当前视图（可能被筛选/翻页移出）</div>'; return; }
  // 详情的凭据建在弹窗对象上：认「这个窗口里点过的最新一个提交」，之外还要叠「选中的还是它」
  const H = _vcsHist, mine = H.detailReq.claim();
  const cached = H.files.get(rev);
  const _meta = () =>
    `<div class="hg-vcs-hmeta"><b title="${esc(c.rev)}">${esc(c.short || c.rev)}</b>` +
    _vcsDecoBadge(c.deco) +
    `<span>${esc(c.author || '')}</span><span>${esc(_vcsFmtDt(c.date))}</span></div>` +
    `<div class="hg-vcs-hmsg">${esc(c.msg || '')}</div>` +
    `<div class="hg-vcs-sec">改动文件</div>`;
  // 用户需求「只能看到总的，看不到每个具体文件改了多少」：
  // 每个文件行右端补 +增 -删（后端 commit_files 已带回 ins/del；二进制或
  // 取不到时为 null，此时不画，绝不画成 0/0 骗人）
  const _cfRow = (f) =>
    `<div class="hg-vcs-cfrow" data-hpath="${esc(f.path)}" data-hst="${esc(f.st)}">` +
    `<span class="hg-vcs-cfpath">${esc(f.st)} ${esc(f.path)}</span>` +
    (f.ins == null && f.del == null ? '' :
      `<span class="hg-vcs-cfstat"><b class="up">+${esc(f.ins || 0)}</b> ` +
      `<b class="del">-${esc(f.del || 0)}</b></span>`) +
    `</div>`;
  if (cached) {
    dEl.innerHTML = _meta() + (cached instanceof Error
      ? `<div class="hg-vcs-empty">${esc(cached.message || '加载失败')}（点 ⟳ 刷新重试）</div>`
      : (cached.length
        ? cached.map(_cfRow).join('')
        : '<div class="hg-vcs-empty">该提交无文件级改动记录</div>'));
    dEl.querySelectorAll('.hg-vcs-cfrow').forEach(fr =>
      fr.onclick = () => _vcsFileDiffClick(rev, fr.dataset.hpath, fr.dataset.hst, fr));
    return;
  }
  dEl.innerHTML = _meta() + '<div class="hg-vcs-empty">加载文件清单中…</div>';
  fetch('/api/vcs/commit_files', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ root: VCS.root, rev }) })
    .then(r => r.json()).then(j => {
      if (_vcsHist !== H || H.sel !== rev || !H.detailReq.live(mine)) return;
      if (!j.ok) {
        H.files.set(rev, new Error(j.err || '获取失败'));
      } else {
        const fl = j.files || [];
        H.files.set(rev, fl);
        dEl.innerHTML = _meta() + (fl.length
          ? fl.map(_cfRow).join('')
            + (fl.length >= 200 ? '<div class="hg-vcs-hlfoot">至多显示前 200 个文件</div>' : '')
          : '<div class="hg-vcs-empty">该提交无文件级改动记录</div>');
        dEl.querySelectorAll('.hg-vcs-cfrow').forEach(fr =>
          fr.onclick = () => _vcsFileDiffClick(rev, fr.dataset.hpath, fr.dataset.hst, fr));
        return;
      }
      _vcsHistDetail(rev);
    }).catch(e => {
      if (_vcsHist !== H || H.sel !== rev || !H.detailReq.live(mine)) return;
      H.files.set(rev, new Error(String(e)));
      _vcsHistDetail(rev);
    });
}


// ---- 数据 ----
// lite=true（60s tick 用）只拉 status 本身；svn 的 changes 补拉
// 跳过——改动列表只在激活/手动⟳/写操作后全量扫
// live：可选，轮询那一拍的作废判据（poller 的 live()）。发起与回来都不作数时不碰界面
function _vcsReload(lite, live) {
  const mine = _vcsReloadReq.claim();
  const alive = () => _vcsReloadReq.live(mine) && (typeof live !== 'function' || live());
  // 忙态只由置它的那一趟收：过期趟早退时别把新一趟的忙态清掉；
  // 看门狗把票作废且没有新一趟接手时，这一趟仍是忙态的主人，照常收
  const endBusy = () => { if (_vcsBusyMine === mine) { _vcsBusyMine = null; VCS.busy = false; } };
  if (!lite) VCS.showUnv = false;   // 全量刷新重置未版本控制折叠态（默认干净视图=svn st -q）
  _vcsBusyMine = mine; VCS.busy = true; _vcsTs = Date.now(); _vcsPaint();
  let root0 = null;
  return fetch('/api/tree/roots').then(r => r.json()).then(jr => {
    if (!alive()) { endBusy(); return; }
    const roots = vcsMergeRoots((jr && jr.ok) ? (jr.roots || []) : [], _HG.cwd || null, _HG.sessions || []);
    // （用户定调）：当前 Claude 会话工程目录与所有会话的工程目录都并入候选（去重）
    if (!VCS.root) VCS.root = vcsPickRoot(roots, _HG.cwd || null, localStorage.getItem('hg-vcs-root'));
    else if (!roots.includes(VCS.root) && roots.length) VCS.root = roots[0];
    _pushPanel({ roots });
    if (!VCS.root) {
      endBusy();
      _vcsPaint();
      return;
    }
    try { localStorage.setItem('hg-vcs-root', VCS.root); } catch (_) {}
    root0 = VCS.root;
    return fetch('/api/vcs/status', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: root0 }) }).then(r => r.json()).then(js => {
      // 这一拍已过期（后续又发了一拍）或工程已切走：不写进新工程的面板
      if (!alive() || VCS.root !== root0) { endBusy(); return; }
      endBusy();
      // lite tick 不抹已载改动列表——svn 轻响应恒
      // files:[]+changes_pending，整体替换会把已扫出的改动清成假「干净」；
      // lite 只更新版本头，files/changes_* 沿用现值
      if (js.ok && lite && js.changes_pending && VCS.data && !VCS.data.err) {
        // svn 轻响应：只更新版本头，files/changes_* 沿用现值
        VCS.data.rev = js.rev || VCS.data.rev;
        VCS.data.branch = js.branch || VCS.data.branch;
        VCS.data.ahead = js.ahead; VCS.data.behind = js.behind;
      } else {
        // git/非 lite 整体换新——git tick 自带完整新鲜 files，改动/外部命令
        // 后自动跟上的用途不失效
        VCS.data = js.ok ? js : { err: js.err || '状态获取失败', vcs: null, code: js.code };
      }
      _vcsPaint();
      // svn status 已轻量化（只有 info）——改动列表由
      // changes 端点惰性补拉（独立 chgBusy，不置灰 logbtn）
      if (js.ok && !lite) setTimeout(_vcsRemoteAutoAsk, 600);
      if (js.ok && js.changes_pending && !VCS.chgBusy && !lite) _vcsReloadChanges();
      // （用户需求「点到版本，最近提交就后台刷出来，不等点提交
      // 历史」）：激活即后台补拉最近提交（_vcsLogBusy 防连点；lite tick
      // 不拉——60s 轻轮询保持 info 级）
      if (!lite && !_vcsLogBusy) _vcsReloadLog();
    });
  }).catch(e => {
    // 迟到的失败拍（已过期或工程已切走）不许把当前面板盖成错误块
    if (!alive() || (root0 && VCS.root !== root0)) { endBusy(); return; }
    endBusy(); VCS.data = { err: String(e) }; _vcsPaint();
  });
}
// 改动列表独立拉取（svn 全树 status 长耗时，后端 90s 超时）。
// 两段式——顶层 --depth empty 秒回（实测 0.45s vs 全树 39~54s）立即出
// 列表，全树后台补扫完成后覆盖
function _vcsReloadChanges() {
  if (VCS.chgBusy || !VCS.root) return;
  VCS.chgBusy = true; _vcsPaint();
  // 这一条扫描链取号。写操作成功、切工程只作废在途的链（旧链收尾只清 busy，
  // 不写已 stale 的数据），并按 pending 重臂新扫描（不重臂的话旧链占死
  // 新工程的补拉门）。之外叠「工程根还是不是发起时那个」
  const mine = _vcsChgReq.claim();
  const _root0 = VCS.root;
  const _stale = () => !_vcsChgReq.live(mine) || VCS.root !== _root0;
  const _rearm = () => {   // 旧链收尾后新态仍待扫且无人扫→重臂（限2次防死循环）
    if (VCS.chgBusy || !VCS.data || !VCS.data.changes_pending) return;
    // 重试耗尽置失败叙事——封顶直 return 会留
    // pending 无在途无终态=渲染落「0 个改动/工作区干净」假净
    if ((VCS.chgRetry || 0) >= 2) {
      if (VCS.data && !VCS.data.err && VCS.data.changes_pending) {
        VCS.data.changes_timeout = true;
        VCS.data.changes_pending = false;
        _vcsPaint();   // 调用方 paint 在 rearm 之前——
                       // 封顶变异后无重绘=终帧假净滞留至下次 tick（≤60s 有界窗）
      }
      return;
    }
    VCS.chgRetry = (VCS.chgRetry || 0) + 1;
    _vcsReloadChanges();
  };
  const _chg = (shallow) => fetch('/api/vcs/changes', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ root: _root0, shallow: shallow ? 1 : 0 }) })
    .then(r => r.json());
  let _j1ok = false;
  _chg(true).then(j1 => {
    // 已作废短路二段（别为旧 root 白跑 39~90s 全树），直接落收尾——null
    // 经 stale 分支早退+rearm 即时接管新工程
    if (_stale()) return null;
    if (j1 && j1.ok && VCS.data && !VCS.data.err) {
      _j1ok = true;
      VCS.data.files = j1.files || [];
      VCS.data.truncated = j1.truncated || 0;
      VCS.data.truncated_unv = j1.truncated_unv || 0;   // 被截断的未版本控制数
      VCS.data.symlink_hidden = j1.symlink_hidden || 0;   // 网络盘符号链接误报过滤计数
      VCS.data.changes_timeout = false;
      VCS.data.changes_shallow = !j1.shallow_skipped;   // 远端已给全量
      _vcsPaint();
      // 远端模式下第一段就是全量，跳过第二段（省一次往返）
      if (j1.shallow_skipped) {
        VCS.data.changes_pending = false;
        VCS.chgRetry = 0;
        return null;
      }
    }
    return _chg(false);   // 二段：全树补扫
  }).then(j2 => {
    VCS.chgBusy = false;
    if (_stale()) { _vcsPaint(); _rearm(); return; }   // 已作废：结果弃+重臂
    // 一段已含全量（远端模式）时不去请求二段，j2 为 null——
    // 这不是失败，保持一段结果即可，绝不能落到下面的「二段失败」叙事。
    // 此处的 paint 补终态重绘：早退路径若不 paint，chgBusy/pending 已变
    // 但画面停在「全树扫描中…」，干净远程仓库会整屏卡扫描态最长 60s。
    if (j2 === null && _j1ok) { _vcsPaint(); return; }
    if (VCS.data && !VCS.data.err) {
      if (j2 && j2.ok) {
        if (j2.changes_timeout) {
          // 全树超时保留 shallow 已示列表，仅置超时叙事（不空屏）。
          // shallow 标记保留——正文列表尾据此标注「仅顶层」
          VCS.data.changes_timeout = true;
        } else {
          VCS.data.files = j2.files || [];
          VCS.data.truncated = j2.truncated || 0;
          VCS.data.truncated_unv = j2.truncated_unv || 0;   // 被截断的未版本控制数
          VCS.data.symlink_hidden = j2.symlink_hidden || 0;   // 网络盘符号链接误报过滤计数
          VCS.data.changes_timeout = false;
          VCS.data.changes_shallow = false;
        }
        VCS.data.changes_pending = false;
        VCS.chgRetry = 0;
      } else if (_j1ok) {
        // 一段成功二段失败——shallow 列表在场+失败叙事；shallow 标记保留
        //（footnote 同挂）
        VCS.data.changes_timeout = true;
        VCS.data.changes_pending = false;
      } else {
        // 两段皆败——绝不允许落「干净」假象，置失败叙事
        VCS.data.changes_timeout = true;
        VCS.data.changes_shallow = false;
        VCS.data.changes_pending = false;
      }
    }
    _vcsPaint();
  }).catch(() => {
    VCS.chgBusy = false;
    // 异常收尾不得假净
    if (!_stale() && VCS.data && !VCS.data.err) {
      VCS.data.changes_timeout = true;
      VCS.data.changes_shallow = false;
      VCS.data.changes_pending = false;
    }
    _vcsPaint(); _rearm();
  });
}
function _vcsReloadLog() {
  // 浏览态回补（reset 语义，弹窗/面板双视图同步）
  if (_vcsLogBusy) return;           // 防连点重复 fetch
  _vcsLogBusy = true;
  const mine = _vcsLogReq.claim();
  // 同时作废翻页在途响应（同数组双写者互斥）。查询态在途的那一趟写的是另一个数组，不冲突，
  // 不作废——作废了没有人再收尾，查询态就永远停在「搜索中…」
  if (!(_vcsHist && _vcsHist.querying)) _vcsHistReq.revoke();
  fetch('/api/vcs/log', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    // 回补语义=头部增量——固定拉最新 100 去重后拼到已载数组头，不动尾部
    // 更早条目（按 hadLen 整量重拉会被后端 _LOG_CAP 截断而确定性缩水）；
    // 翻页已载条目天然不丢
    body: JSON.stringify({ root: VCS.root, limit: 100 }) })
    .then(r => r.json()).then(j => {
      _vcsLogBusy = false;
      // 弹窗取数一开始，在途的回补就作废了——迟到的回补不许覆盖 _vcsHistFetch
      // 已 push 的更早条目
      if (!_vcsLogReq.live(mine)) return;
      if (!j.ok) { VCS.log = null; VCS.total = undefined; }
      else if (j.head && VCS.head_fp && j.head !== VCS.head_fp) {
        // 上下文已切换（换分支等）——旧数组是另一条线的，拼头会把
        // 新旧两段拼在一起（用户实锤排序错乱）。整表替换。
        VCS.log = (j.commits || []).slice();
        VCS.total = j.total;
        VCS.head_fp = j.head;
      }
      else {
        if (j.head) VCS.head_fp = j.head;
        const _oldL = VCS.log || [];
        // 新数据优先拼接：按新响应顺序重建头部，旧数组中不在新集合的条目
        // 保留在尾（翻页已载的更早提交）——只拼「新增 rev」的话，旧数组
        // 顺序被污染（图形模式 --all 交错）且 rev 集合相同时错序永久残留
        //（HEAD 装饰消失/排序不对）。
        const _newL = (j.commits || []).filter(c => c.rev);
        const _newSet = new Set(_newL.map(c => c.rev));
        const _oldRest = _oldL.filter(c => c.rev && !_newSet.has(c.rev));
        const _addH = _newL;
        VCS.log = _newL.concat(_oldRest);
        // svn 拼头后 rev 相邻性校验——两轮回补间隔新增 >100 时新头与旧头
        // 间有中段空洞，r 差>1 整体重建（git 是 sha 无序不可判，维持拼头
        // ——空洞自愈出口在查询态 reset）
        if (_addH.length && _oldL.length
            && ((VCS.data || {}).vcs === 'svn')) {
          const _nh = parseInt(_addH[_addH.length - 1].rev, 10) || 0;
          const _oh = parseInt(_oldL[0].rev, 10) || 0;
          if (_nh && _oh && _nh + 1 < _oh) VCS.log = (j.commits || []).slice();
        }
        if (j.total !== undefined) VCS.total = j.total;   // 无 total 不覆盖已有精确值
      }
      _vcsPaint();
      if (_vcsHist && !_vcsHist.querying) {
        // Error 缓存条目随刷新失效（「点⟳重试」才兑现）+当前选中重拉详情
        let _errCleared = false;
        for (const k of Array.from(_vcsHist.files.keys())) {
          if (_vcsHist.files.get(k) instanceof Error) { _vcsHist.files.delete(k); _errCleared = true; }
        }
        _vcsHistPaintList(true);   // 弹窗开着：保选中重绘左列
        if (_errCleared && _vcsHist.sel) _vcsHistDetail(_vcsHist.sel);
      }
    }).catch(() => { _vcsLogBusy = false; });
}
function _vcsApi(path, body, label, done) {
  VCS.busy = true; _vcsPaint();
  fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(Object.assign({ root: VCS.root }, body || {})) })
    .then(r => r.json().then(j => ({ st: r.status, j })).catch(() => ({ st: r.status, j: null })))
    .then(({ st, j }) => {
      VCS.busy = false;
      const ok = !!(j && j.ok);
      if (!ok) {
        const why = (j && j.err) ? j.err : ('HTTP ' + st);
        showBanner(label + '失败：' + why, 6000, true);
        if (j && j.out) { VCS.out = j.out; }
      }
      // 写操作成功就作废在途的扫描链——update/commit 走 done 回调的也要作废，
      // 漏了的话提交前扫出的快照照样回盖
      if (ok) _vcsChgReq.revoke();
      if (done) done(ok, j || {});
      else if (ok) _vcsReload();
      else _vcsPaint();
    })
    .catch(e => { VCS.busy = false; showBanner(label + '失败：' + e, 5000, true); _vcsPaint(); });
}

// ---- 渲染（面板状态推给 React：每次 _vcsPaint 同步一份快照） ----
function _vcsPaint() {
  if (!_vpEl) return;
  // 展开态只在当前列表（前 20）里保留——切工程/刷新掉出前 20 的不再白拉
  if (VCS.log) {
    const alive = new Set((VCS.log || []).slice(0, 20).map(c => c.rev || ''));
    [...VCS.exp].forEach(r => { if (!alive.has(r)) VCS.exp.delete(r); });
  }
  _pushPanel({
    root: VCS.root,
    busy: !!VCS.busy,
    data: VCS.data ? Object.assign({}, VCS.data) : null,
    log: VCS.log,
    total: VCS.total,
    out: VCS.out || '',
    selSet: new Set(VCS.sel),
    selSize: VCS.sel.size,
    expSet: new Set(VCS.exp),
    cfHtml: Object.fromEntries(_vcsCfHtml),
    showUnv: !!VCS.showUnv,
    chgBusy: !!VCS.chgBusy,
  });
}
// 展开行的改动清单加载（点击与重绘共用一份；缓存按 rev 存，不重复打接口）。
// 判据用**快照 cfCache 引用**，别按请求递增代际（会把并发请求互相作废）：
// teardown / 换工程会把 cfCache 换成新 Map，引用不等即说明「面板已关/已换工程」。
function _vcsLoadCommitFiles(rev) {
  const cached = VCS.cfCache.get(rev);
  if (cached) { _setCfHtml(rev, vcsCommitFilesHtml(cached, rev)); _vcsPaint(); return; }
  if (VCS.cfPending.has(rev)) {
    if (!_vcsCfHtml.has(rev)) { _setCfHtml(rev, '<div class="hg-vcs-empty">加载中…</div>'); _vcsPaint(); }
    return;
  }
  VCS.cfPending.add(rev);
  const myCache = VCS.cfCache;
  _setCfHtml(rev, '<div class="hg-vcs-empty">加载中…</div>');
  _vcsPaint();
  fetch('/api/vcs/commit_files', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ root: VCS.root, rev }) })
    .then(r => r.json())
    .then(j => {
      VCS.cfPending.delete(rev);
      if (myCache !== VCS.cfCache) return;   // 面板已关/已换工程，结果作废
      // 缓存先写，再做存活检查——请求途中 _vcsPaint 重绘会让旧结果失效，
      // 结果永不进缓存的话新展开要再拉一次
      if (j.ok) { VCS.cfCache.set(rev, j.files || []); _setCfHtml(rev, vcsCommitFilesHtml(j.files || [], rev)); }
      else _setCfHtml(rev, '<div class="hg-vcs-empty">' + esc(j.err || '获取失败') + '</div>');
      if (_vpAlive && _vpEl) _vcsPaint();
    })
    .catch(e => {
      VCS.cfPending.delete(rev);
      if (myCache !== VCS.cfCache) return;
      _setCfHtml(rev, '<div class="hg-vcs-empty">获取失败：' + esc(String(e)) + '</div>');
      if (_vpAlive && _vpEl) _vcsPaint();
    });
}
function _setCfHtml(rev, html) {
  const m = new Map(_vcsCfHtml);
  m.set(rev, html);
  _vcsCfHtml = m;
}

// ---- 面板交互（React 渲染层的回调） ----
function _vcsToggleExp(rev) {
  if (VCS.exp.has(rev)) {
    VCS.exp.delete(rev);
    _vcsPaint();
    return;
  }
  VCS.exp.add(rev);
  if (VCS.cfCache.has(rev)) {
    _setCfHtml(rev, vcsCommitFilesHtml(VCS.cfCache.get(rev), rev));
    _vcsPaint();
    return;
  }
  _vcsPaint();
  _vcsLoadCommitFiles(rev);
}
function _vcsFileClick(f) {
  if (!f) return;
  VCS.busy = true; _vcsPaint();
  fetch('/api/vcs/diff', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ root: VCS.root, path: f.rel, st: f.st }) })
    .then(r => r.json()).then(j => {
      VCS.busy = false; _vcsPaint();
      if (j.ok) buildDiffViewerTab(j.a, j.b).catch((e) => showBanner('diff 打开失败：' + e, 4000, true));
      else showBanner('diff 获取失败：' + (j.err || ''), 4000, true);
    }).catch(e => { VCS.busy = false; _vcsPaint(); showBanner('diff 获取失败：' + e, 4000, true); });
}
const VP_CTL = {
  refresh() { VCS.sel = new Set(); _vcsReload(); },
  // 切工程：先作废在途扫描链再换工程（展开态 / 清单缓存在途都属于旧工程，换新 Map 即作废）
  switchRoot(v) {
    _vcsChgReq.revoke();   // 作废在途扫描链
    VCS.root = v; try { localStorage.setItem('hg-vcs-root', v); } catch (_) {}
    VCS.data = null; VCS.log = null; VCS.sel = new Set();
    VCS.exp = new Set(); VCS.cfCache = new Map(); VCS.cfPending = new Set();
    _vcsCfHtml = new Map();
    _vcsPaint();
    _vcsReload(); _vcsReloadLog();
  },
  commit() { _vcsCommitModal(); },
  update() {
    const v = (VCS.data || {}).vcs;
    const cmd = v === 'git' ? 'git pull --ff-only' : 'svn update（冲突 postpone 保现场）';
    hgModal(v === 'git' ? 'Pull 拉取更新' : 'Update 更新',
      `<div class="hg-modal-body hg-pre">将在 ${esc(VCS.root)}\n执行 ${esc(cmd)}</div>`,
      [{ label: '取消', value: false }, { label: '执行', primary: true, value: true }])
      .then(ok => {
        if (!ok) return;
        _vcsApi('/api/vcs/update', {}, '更新', (ok2, j) => {
          if (j && j.out) VCS.out = j.out;
          if (ok2 && j.conflicts && j.conflicts.length)
            showBanner('更新引入冲突 ' + j.conflicts.length + ' 个——请用 svn/git 命令行处理', 8000, true);
          _vcsReload();
        });
      });
  },
  push() {
    const D = VCS.data || {};
    const br = D.branch || '';
    _vcsOp('confirm')('Push 推送到远端',
      `将把本地${br ? '分支 ' + esc(br) + ' ' : ''}推送到 origin\n` +
      `（git push origin ${esc(br || '(当前分支)')}）\n\n` +
      `远端若已有本地没有的提交会被拒绝——先 Fetch/Pull 看清。`, '推送')
      .then(ok => {
        if (!ok) return;
        _vcsApi('/api/vcs/push', {}, 'Push', (ok2, j) => {
          if (j && j.out) VCS.out = j.out;
          if (ok2) showBanner('已推送', 2500);
          _vcsReload();
        });
      });
  },
  unstage() {
    const files = ((VCS.data || {}).files) || [];
    const sel = files.filter(f => VCS.sel.has(f.rel));
    if (!sel.length) return;
    _vcsApi('/api/vcs/unstage', { paths: sel.map(f => f.rel) }, '撤销暂存', () => _vcsReload());
  },
  discard() { _vcsOp('discardSelected')(); },
  stash() { _vcsOp('stashDialog')(); },
  tags() { _vcsOp('tagsDialog')(); },
  branch() {
    if ((VCS.data || {}).vcs === 'git') _vcsOp('branchDialog')();
    else showBanner('svn 没有分支概念（可查看历史 / 修订号）', 3000, true);
  },
  fetch() {
    hgModal('Fetch 只取不合并',
      `<div class="hg-modal-body hg-pre">在 ${esc(VCS.root)}\n执行 git fetch --prune\n\n` +
      `只更新远端引用，不动工作区和当前分支；看完 ahead/behind 再决定 Pull。</div>`,
      [{ label: '取消', value: false }, { label: '执行', primary: true, value: true }])
      .then(ok => {
        if (!ok) return;
        _vcsApi('/api/vcs/fetch', {}, 'Fetch', (ok2, j) => {
          if (j && j.out) VCS.out = j.out;
          if (ok2) showBanner('已更新远端引用', 2500);
          _vcsReload();
        });
      });
  },
  histOpen() { _vcsHistOpen(); },
  remote() { _vcsRemoteDialog(); },
  fileClick(f) { _vcsFileClick(f); },
  toggleFile(rel, on) {
    if (on) VCS.sel.add(rel); else VCS.sel.delete(rel);
    // 提交/撤销暂存/丢弃改动共用勾选态：勾选只换启用与否，不重拉状态
    _vcsPaint();
  },
  toggleUnv() { VCS.showUnv = !VCS.showUnv; _vcsPaint(); },
  addOne(rel) {
    const v = (VCS.data || {}).vcs;
    hgModal('纳入版本控制',
      `<div class="hg-modal-body">将执行 ${esc(v === 'svn' ? 'svn add' : 'git add')}：\n${esc(rel)}</div>`,
      [{ label: '取消', value: false }, { label: '执行', primary: true, value: true }])
      .then(ok => {
        if (!ok) return;
        _vcsApi('/api/vcs/add', { paths: [rel] }, 'add');
      });
  },
  toggleExp(rev) { _vcsToggleExp(rev); },
};

// ==================== 提交确认弹窗 ====================
function _vcsCommitModal() {
  const D = VCS.data || {};
  const all = D.files || [];
  const selPaths = all.filter(f => VCS.sel.has(f.rel));
  if (!selPaths.length) { showBanner('先勾选要提交的文件', 3000, true); return; }
  const nNew = selPaths.filter(f => f.st === '?').length;
  const ov = document.createElement('div');
  ov.className = 'hg-modal-ov';
  _vpModalHost().appendChild(ov);
  let msg = '';
  let closed = false;
  let root = null;
  // 这个自建弹窗必须登记收口表（hgModalTrack）——面板关掉后若弹窗还挂在 body 上，
  // 用户点「提交」会用 teardown 特意保留的 VCS.root 照发真实 /api/vcs/commit（真实写请求）。
  // 收口表中登记的是包过退册的 closeW；按钮回调经 closeW() 走，手动关也退册。
  const close = () => {
    if (closed) return;
    closed = true;
    try { commitStore.set({ open: false }); } catch (_) {}
    try { if (root && root.unmount) root.unmount(); } catch (_) {}
    try { ov.remove(); } catch (_) {}
  };
  let closeW = close;
  const doCommit = () => {
    const text = String(msg || '').trim();
    if (!text) {
      showBanner('提交说明必填', 3000, true);
      const ta = ov.querySelector('textarea[name="hg_vcs_msg"]');
      if (ta) ta.focus();
      return;
    }
    closeW();
    _vcsApi('/api/vcs/commit', { paths: selPaths.map(f => f.rel), message: text },
            '提交', (ok2, j) => {
      if (j && j.out) VCS.out = j.out;
      if (ok2) { VCS.sel = new Set(); showBanner('已提交' + (j.rev ? ' ' + j.rev : ''), 3500); }
      _vcsReload(); _vcsReloadLog();
    });
  };
  const ctl = {
    setMsg(v) { msg = v; },
    cancel() { closeW(); },
    doCommit() { doCommit(); },
  };
  commitStore.set({
    open: true,
    title: `提交 ${selPaths.length} 个文件（${D.vcs || ''}）`,
    listHtml: vcsCommitListHtml(selPaths),
    newHtml: vcsCommitNewHtml(nNew, D.vcs, ICO16.warn),
  });
  root = vcsApi.mountCommit ? vcsApi.mountCommit(ov, commitStore, ctl) : null;
  try { closeW = hgModalTrack(ov, close); } catch (_) {}
  ov.addEventListener('click', (e) => { if (e.target === ov) closeW(); });
  const ta = ov.querySelector('textarea[name="hg_vcs_msg"]');
  if (ta) ta.focus();
}

// ==================== SSH 远端加速（版本面板内，不进设置页）====================
// 两层模型（用户实锤：换个 svn 就要重填密码，太怪）：
//   连接档案（主机/账号/口令/密钥）—— 全局共用一份，配一次到处复用
//   工程映射（本地目录 → 远端目录）—— 每个工程一条，通常自动推导
// UI：
//   · 网络盘工程 → 头部橙色芯片；纯本地盘 → 不显示芯片、不打扰
//   · 弹窗顶部「连接」下拉：已有档案直接选，新工程只需确认远端路径
//   · 无任何档案时显示完整表单；有档案时可「新建连接」「管理连接」
let _vcsRemote = null;            // 当前 SSH 弹窗 {frame}：旧弹窗的在途结果按它认过期
function _vcsRemoteClose() {
  const cur = _vcsRemote;
  _vcsRemote = null;
  if (!cur) {
    try { const old = document.getElementById('hgVcsRemoteDlg'); if (old) old.remove(); } catch (_) {}
    try { remoteStore.set({ open: false, busy: false, fields: {} }); } catch (_) {}
    return;
  }
  const m = cur.frame.mounted;
  // fields 一并清空：明文密码只在弹窗开着时留在仓库里，关窗即丢
  try { remoteStore.set({ open: false, busy: false, fields: {} }); } catch (_) {}
  if (m && m.unmount) { try { m.unmount(); } catch (_) {} }
  try { const old = document.getElementById('hgVcsRemoteDlg'); if (old) old.remove(); } catch (_) {}
}
function _vcsRemoteDialog() {
  const old = document.getElementById('hgVcsRemoteDlg');
  if (old) old.remove();
  if (_vcsRemote) _vcsRemoteClose();
  const root = VCS.root || '';
  remoteStore.set({ open: true, loading: true, err: '', root, probe: null, fields: {},
    profileId: null, newConn: null, remoteRoot: null, msg: '', msgKind: 'info', busy: false });
  const frame = { root, mounted: null };
  _vcsRemote = { frame };
  const live = () => !!(_vcsRemote && _vcsRemote.frame === frame);
  const set = (patch) => { if (live()) remoteStore.set(patch); };
  const close = () => { if (live()) _vcsRemoteClose(); };
  const msg = (txt, kind) => set({ msg: txt || '', msgKind: kind || 'info' });
  const fields = () => remoteStore.get().fields || {};
  const setField = (k, v) => set({ fields: Object.assign({}, fields(), { [k]: v }) });
  const val = (k) => {
    const f = fields();
    return f[k] != null ? String(f[k]).trim() : '';
  };
  const bodyReq = () => {
    const pid = remoteStore.get().profileId != null ? String(remoteStore.get().profileId) : '';
    const isNew = !pid || pid === '__new';
    // 不传 remote_root——后端会自己到构建机上定位这个工程
    const b = { root, enabled: true };
    if (isNew) {
      Object.assign(b, {
        host: val('host'), user: val('user'), port: val('port') || 22,
        auth: val('auth') || 'password',
        password: val('password') || undefined,
        key_path: val('key_path'),
        name: val('name'),
      });
    } else {
      b.profile_id = parseInt(pid, 10);
    }
    return b;
  };
  const post = (path, b) => fetch(path, { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }).then(r => r.json());
  const act = (a) => {
    if (a === 'cancel') { close(); return; }
    if (a === 'del') {
      post('/api/vcs/remote/delete', { root }).then(() => {
        close();
        // 断开是明确的「不要」——落 asked 键。否则 600ms
        // 后 auto-ask 以引导形态把刚关掉的弹窗原地复活（键未落过的工程）。
        try { localStorage.setItem('hg-vcs-ssh-asked:' + root, '1'); } catch (_) {}
        _vcsReload();
      }).catch(() => msg('断开失败', 'err'));
      return;
    }
    set({ busy: true });
    const re = () => set({ busy: false });
    if (a === 'save' || a === 'test') {
      post('/api/vcs/remote/save', bodyReq()).then(s => {
        if (!live()) return null;
        if (!s.ok) { re(); msg('保存失败：' + (s.err || ''), 'err'); return null; }
        if (a === 'save') {
          re(); close(); _vcsReload();
          showBanner('已接入 SSH 加速', 2500);
          return null;
        }
        msg('正在测试连接…', 'info');
        return post('/api/vcs/remote/test', { root }).then(t => {
          if (!live()) return;
          re();
          if (t.ok) {
            msg('连接成功（' + (t.latency_ms || 0) + ' ms）'
                + (t.svn_version ? '\n远端 svn ' + t.svn_version : '')
                + (t.git_version ? '\n远端 ' + t.git_version : ''), 'ok');
          } else {
            msg('连接失败：' + (t.err || '未知原因')
                + '\n可改用「一键部署公钥」走免密登录，或核对主机/端口/用户名/密码。', 'err');
          }
        });
      }).catch(e => { if (!live()) return; re(); msg('请求失败：' + String(e), 'err'); });
      return;
    }
    if (a === 'deploy') {
      msg('正在用已保存的密码登录并部署公钥…', 'info');
      post('/api/vcs/remote/deploy_key', { root }).then(d => {
        if (!live()) return;
        re();
        if (d.ok) {
          msg('公钥已部署，已切换为免密登录。\n公钥：' + (d.pub || ''), 'ok');
          setTimeout(() => { if (!live()) return; close(); _vcsReload(); }, 1200);
        } else {
          msg((d.err || '部署失败')
              + (d.pub ? '\n可手动追加到远端 ~/.ssh/authorized_keys：\n' + d.pub : ''), 'err');
        }
      }).catch(e => { if (!live()) return; re(); msg('部署失败：' + String(e), 'err'); });
    }
  };
  const pickProfile = (pid) => {
    const isNew = pid === '__new';
    const patch = { profileId: pid, newConn: isNew };
    if (!isNew) patch.remoteRoot = '';   // 换连接后旧路径不再适用，保存时重新探测
    set(patch);
  };
  const ctl = { setField, act, pickProfile, setAuth: (v) => setField('auth', v) };
  if (vcsApi.mountRemote) frame.mounted = vcsApi.mountRemote(document.body, remoteStore, ctl);
  fetch('/api/vcs/remote/probe', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ root }) })
    .then(r => r.json())
    .then(j => _vcsRemoteRender(frame, j || {}))
    .catch(e => { if (live()) set({ loading: false, err: String(e) }); });
}

function _vcsRemoteRender(frame, p) {
  if (!_vcsRemote || _vcsRemote.frame !== frame) return;
  const entry = p.entry || {};
  const profiles = p.profiles || [];
  const hasProf = profiles.length > 0;
  // 选中哪个档案：当前工程已配 → 用它；否则用第一个（复用现有连接）
  const selPid = entry.profile_id || (hasProf ? profiles[0].id : '');
  const curProf = profiles.find(x => x.id === selPid) || {};
  const auth = curProf.auth || 'password';
  remoteStore.set({
    loading: false,
    probe: p,
    profileId: hasProf ? String(selPid) : null,
    newConn: !hasProf,
    remoteRoot: entry.remote_root || '',
    fields: { name: '', host: curProf.host || '', port: String(curProf.port || 22), user: curProf.user || '',
      auth, password: '', key_path: curProf.key_path || '' },
    msg: p.hint ? ('回退原因：' + p.hint) : '',
    msgKind: p.hint ? 'err' : 'info',
  });
}


// 切回版本面板时按需刷新（30s 缓存）经 tab 注册表登记（onActivate）——
// 缺了它切回只看得到开 tab 时的首扫。注册表（core/tabs.js）经静态 import
// 引入：本模块求值时它一定已求值完，求值期即可登记。
// 操作层对话框（vcs-git-ops.js）要用面板的重载函数：经 VCS_OPS 表回给它们，两文件不互相 import
Object.assign(VCS_OPS, { reload: _vcsReload, reloadLog: _vcsReloadLog });

registerTabKind('vcs', { onActivate() { _vcsActivate(); } });

// 版本面板（meta.kind='vcs'）的模块级状态收尾经 tab 注册表登记关闭通知
addTabDisposed((conn) => {
  if (conn.meta && conn.meta.kind === 'vcs') { try { vcsPanelTeardown(); } catch(e){} }
});

// 后三个（_vcsActivate / _vcsHistOpen / _vcsHistClose）模块内没人跨文件用，导出只为
// 回归：tests/regression/test_l2_vcs.py 是裸名调它们的，受控入口
// web/js/regress.js 按名单挂回 window（不导出的话用例空转却报 PASS，
// gen-regress.mjs 会把这种漏报出来）
export { VCS, buildVcsPanelTab, _vcsReload, _vcsReloadChanges, _vcsReloadLog, VCS_OPS, _vcsActivate, _vcsHistOpen, _vcsHistClose };
