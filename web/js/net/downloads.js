// 下载中心面板（用户令：普通网页标签页的下载也要有进度显示和完成提示）。
//
// 位置：挂在 body 上的浮层（与「日志流」同一类），贴着被点的那个「下载」按钮展开
// （用户令：入口在网页标签页工具栏，密码钥匙右边）；按钮此刻不可见时
// （用户停在别的标签页，比如正看着 AI 会话）退回样式表里的默认位置（右上）。
// 数据来源两条：
//   · 打开面板、或 SSE 可能漏帧时，全量拉 POST /api/downloads/list；
//   · 之后靠 SSE 增量更新——指令总线（core/sense.js）把 kind="download" 的帧
//     转给本模块登记的处理者（DL.onEvent）。
// 下载一开始就自动把面板弹出来（进度条实时走）；用户手动关掉后这一轮不再抢，
// 结束时改用应用内横幅报结果。面板开着时用户直接看得到，不重复弹横幅。
// 这里只做「看」和「打开 / 取消 / 移除记录」：删除下载文件本身只能在
// 设置→数据目录→可清理项里（且只对默认下载目录开放）。
// 渲染：面板节点由这里建出与定位（显隐、贴着按钮的位置是命令式的），里面三段的内容
// 由 React 根（downloads-panel.jsx）按仓库快照画。
import { shell } from '../core/shell.js';
import { showBanner } from '../core/util.js';
import { onStreamKind } from '../core/sense.js';
import { poller } from '../core/poll.js';
import { guard } from '../core/guard.js';
import { createStore } from '../core/store.js';
import { mountDownloadPanel } from './downloads-panel.js';
import { fmtBytes, orderedRows } from './downloads-pure.js';

// DL 在模块顶层声明占位，下方整体赋值（undefined 起步）
let DL;
// （用户令）入口在**网页标签页工具栏**（密码钥匙右边）。那个按钮是每个网页 tab 各自渲染的
// （web-panel.js），所以这里不找全局按钮，而是由点击方（_webAct 的 'dl' 分支）把
// 自己那个按钮传进来——面板就贴着被点的那个按钮展开。
let anchorBtn = null;                     // 面板当前的定位基准按钮
let panel = null;
let rows = new Map();                     // id → 记录
let dir = '', _shown = false;
let _autoOpened = false;                  // 本轮下载是否已自动弹过面板（用户关掉后不抢）

const dlStore = createStore({ dir: '', rows: [] });
const sync = () => dlStore.set({ dir, rows: orderedRows(rows) });
// 列表刷新（对账 / 打开面板 / 清空后的重拉）共用一张凭据：在途的旧响应回来时若
// 已有一趟更新或用户刚移除/清空，凭据过期就不许再整表覆盖
const _dlListReq = guard();

const post = async (p, b) => (await fetch(p, { method: 'POST',
  headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) })).json();
const busyCount = () => { let n = 0; rows.forEach((r) => { if (r.state === 'in_progress') n++; }); return n; };

async function _dlAct(id, a) {
  const r = rows.get(id) || {};
  if (a === 'cancel') {
    if (shell.available && shell.has('dlCancel')) {
      const ok = await shell.dlCancel(id);
      if (!ok) showBanner('没能取消：这个下载可能已经结束了', 3000, true);
    }
  } else if (a === 'open' || a === 'reveal') {
    const j = await post('/api/downloads/open', { path: r.path, reveal: a === 'reveal' });
    if (!j || !j.ok) showBanner('打不开：' + ((j && j.err) || ''), 3200, true);
  } else if (a === 'forget') {
    _dlListReq.revoke();          // 在途的对账若有这一行，回来也不许把它复活
    rows.delete(id);
    render();
    await post('/api/downloads/forget', { id });
  }
}

const ctl = {
  onClose: () => hide(),
  onClear: async () => {
    _dlListReq.revoke();
    await post('/api/downloads/forget', { all: true });
    await refresh();
  },
  onDirClick: () => { if (dir) post('/api/downloads/open', { path: dir }); },
  onAct: (id, a) => _dlAct(id, a),
  canCancel: () => !!(shell.available && shell.has('dlCancel')),
};

function ensurePanel() {
  if (panel) return panel;
  panel = document.createElement('div');
  panel.id = 'dlPanel';
  panel.className = 'dl-panel';
  document.body.appendChild(panel);
  mountDownloadPanel(panel, dlStore, ctl);
  // 点面板和按钮以外的地方就收起
  document.addEventListener('mousedown', (e) => {
    if (!_shown) return;
    if (panel.contains(e.target)) return;
    if (anchorBtn && anchorBtn.contains(e.target)) return;
    hide();
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && _shown) hide(); });
  // SSE 万一断了：面板开着且有进行中的下载时每 2 秒全量对一次账
  poller((live) => refresh(live), { ms: 2000, immediate: false, visible: () => _shown && busyCount() > 0 });
  return panel;
}

// 每个网页 tab 各有一个下载按钮：角标挂在**所有**按钮上（用户可能正看着
// 任意一个 tab，只有当前 tab 的徽标有意义——但都挂了也不碍事，数值一致）
function _allBtns() {
  return Array.from(document.querySelectorAll('[data-web="dl"]'));
}

function _paintBadges(n) {
  _allBtns().forEach((b) => {
    let bd = b.querySelector('.dl-badge');
    if (!bd) {
      bd = document.createElement('span');
      bd.className = 'dl-badge';
      b.appendChild(bd);
    }
    bd.textContent = String(n);
    bd.style.display = n ? '' : 'none';
  });
  _allBtns().forEach((b) => {
    b.title = n ? '下载（' + n + ' 个进行中）' : '下载（进度 / 打开 / 取消）';
  });
}

function hide() {
  _shown = false;
  if (panel) panel.style.display = 'none';
  _allBtns().forEach((b) => b.classList.remove('on'));
}

function _isVisible(b) {
  const r = b.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}

// show() 返回「面板真的弹出来了」：一个下载按钮都没有（没开过网页标签页）时
// 无处可弹，调用方不要把这一轮记成「已自动弹过」
function show() {
  // 基准按钮随它所在的标签页一起没了（标签页被关）：重新挑一个，优先此刻看得见的
  if (!anchorBtn || !anchorBtn.isConnected) {
    anchorBtn = _allBtns().find(_isVisible) || _allBtns()[0] || null;
  }
  ensurePanel();
  if (!anchorBtn) return false;
  _shown = true;
  panel.style.display = 'flex';
  // 面板贴着**被点的那个按钮**：左缘对齐按钮左缘、按钮下方 6px 展开
  // （用户令：入口在网页工具栏密码钥匙右边，面板就跟它走）。
  // 按钮此刻不可见（用户停在别的标签页——AI 在会话里触发了下载，而用户正看着
  // 会话）：它的位置读出来是 0，照着摆会把面板盖在工具左上角。这时清掉行内
  // 定位，退回样式表里的默认位置（右上）
  const r = anchorBtn.getBoundingClientRect();
  if (_isVisible(anchorBtn)) {
    const w = Math.min(440, window.innerWidth - 40);
    const left = Math.max(8, Math.min(Math.round(r.left), window.innerWidth - w - 8));
    const top = Math.round(r.bottom + 6);
    panel.style.left = left + 'px';
    panel.style.right = 'auto';
    panel.style.top = top + 'px';
    panel.style.maxHeight = Math.max(160, window.innerHeight - top - 12) + 'px';
  } else {
    panel.style.left = panel.style.top = panel.style.right = panel.style.maxHeight = '';
  }
  anchorBtn.classList.add('on');
  refresh();
  return true;
}

// 工具栏点击入口（web-panel.js 的 _webAct 'dl' 分支调这里）
function toggleFrom(b) {
  if (_shown && anchorBtn === b) { hide(); return; }
  anchorBtn = b || anchorBtn;
  show();
  if (panel) render();
}

// live：可选，poller 交进来的「这一拍还作数吗」——它只保证发出去的这一拍过期即弃（在途期间
// 轮询停了、又轮到新的一拍）；面板收起时它根本不发，走不到这里。回来时不作数就不动界面。
// 用户刚移除 / 清空的行不复活靠的是另一道：那两处先 _dlListReq.revoke() 作废在途的对账，
// 响应回来时凭据已过期
async function refresh(live) {
  const mine = _dlListReq.claim();
  try {
    const j = await post('/api/downloads/list', {});
    if (!j || !j.ok) return;
    if (!_dlListReq.live(mine)) return;
    if (live && !live()) return;
    dir = j.dir || '';
    rows = new Map((j.downloads || []).map((r) => [r.id, r]));
    render();
  } catch (_) { /* 后端不通：面板保持原样 */ }
}

function render() {
  if (!panel) return;
  const n = busyCount();
  _paintBadges(n);              // 每个网页 tab 的下载按钮都挂角标
  sync();
}

function onEvent(item) {
  if (!item || item.kind !== 'download') return;
  ensurePanel();                        // 用户可能从没点过按钮：角标得先有地方显示
  const r = { id: item.id, filename: item.filename, state: item.state, received: item.received,
              total: item.total, path: item.path, error: item.error, ts: item.ts, source: item.source };
  rows.set(r.id, r);
  // （用户实锤「下载时没有弹出下载进度」）：下载过程中也得有可见反馈
  // （对照 WebView2/浏览器：一开始下载就出进度条）。
  // 每笔下载 first 见到（started）就自动把面板弹出来，进度条实时走；
  // 用户手动关掉面板后不再抢——用 _autoOpened 记「这一轮已经自动开过」，
  // 避免第二个下载又把用户刚关掉的面板顶出来。
  if (item.event === 'started') {
    if (!_shown && !_autoOpened) {
      // 只有真弹出来了才记「这一轮已自动开过」：一个下载按钮都没有时 show() 弹不出来，
      // 记了的话这一轮里用户打开网页标签页后它也不会再自动弹
      _autoOpened = show();
    }
  } else if (item.event === 'done') {
    if (!busyCount()) _autoOpened = false;   // 这一波都结束了：下一个下载可以再自动开
    if (!_shown) {
      // 面板没开着：用横幅告诉用户结果（开着的时候他直接看得到）。
      // 入口在网页标签页工具栏（密码钥匙右边），不在右上角
      const where = '，网页标签页工具栏的「下载」可打开';
      if (r.state === 'completed') showBanner('下载完成：' + r.filename + '（' + fmtBytes(r.received) + '）' + where, 4200);
      else if (r.state === 'interrupted') showBanner('下载失败：' + r.filename + '（' + (r.error || '原因未知') + '）', 6000, true);
      else showBanner('已取消下载：' + r.filename, 3000);
    }
  }
  if (panel) render();
}

DL = { onEvent, refresh, toggleFrom };
refresh();                              // 页面重载后把后端已有的记录拉回来

// 后端推来的下载进度 / 完成帧（kind="download"，不是
// action）登记到指令总线（core/sense.js）。面板模块没加载出来时跳过
// （它自己会全量拉一次）
onStreamKind('download', (it) => { if (DL) DL.onEvent(it); });

export { DL };
