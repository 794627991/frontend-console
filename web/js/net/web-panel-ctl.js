// 内置网页面板的控制器（纯 JS，不拼界面结构）：单 UI 仲裁、会话/收藏持久化、
// 控件命令层与可见性推演、外部事件桥（__webTab*）、收藏/密码弹层状态仓库。
// React 组件在 web-panel.jsx，挂载与对外导出也在那里；纯逻辑在 web-pure.js。
import { shell } from '../core/shell.js';
import { activePortId, connections, esc, showBanner, tabs, termArea } from '../core/util.js';
import { _initTabDrag, addEditorCloseGuard, addSwitchFollow, addSwitchGuard,
  addTabDisposed, switchTab, tabClose, tabSignal } from '../core/tabs.js';
import { guard } from '../core/guard.js';
import { interval, timeout } from '../core/timers.js';
import { raf } from '../core/raf.js';
import { createStore } from '../core/store.js';
import { refreshSidebar } from '../term/sidebar.js';
import { ICO16 } from '../core/icons.js';
import { DL } from './downloads.js';
import {
  webShortUrl, webNormUrl, webHostOf, zoomKey, sanitizeSession, emptySession,
  sanitizeFavs, FAVS_MAX, NOTE_MAX, favLabel, panelLabel, siteText,
  menuPos, sugPos, applyNote, mkNav, mkUi, isStarred, clampZoom,
} from './web-pure.js';

// __fcDiag / __webHideCtlNow / __webOverlayOpen 等经导出对象挂在模块上；jsx 渲染层
// 在模块顶层登记 mountPane 回调（建 React 根），控制器建 tab 时经它挂载面板。
export const webApi = { __fcDiag: undefined, __webHideCtlNow: undefined, __webOverlayOpen: undefined, __webUiIsOwner: undefined, mountPane: null };
export function __fcDiag() { return webApi.__fcDiag ? webApi.__fcDiag.apply(null, arguments) : undefined; }
export { webNormUrl, webShortUrl };

let _webSeq = 0;
// 页面纪元：刷新后序号归零也不与后端幸存控件撞名（随机后缀杜绝同毫秒碰撞）
const _webPageEpoch = (Date.now() % 1e8) + '-' + Math.random().toString(36).slice(2, 6);

// 是不是壳形态每次现问 shell：壳桥由 preload 在页面脚本之前注入、运行期不变，现问与求值期
// 取一次等价——不固化成模块顶层的常量
const _shellOn = () => !!shell.available;

// ---- 单 UI 仲裁（localStorage 心跳，先到者得主）----
// 壳形态单实例单窗口，webview 就在本页 DOM：启动期同源残留 token 会把壳窗口
// 误判成副窗（用户实锤「刚打开不让用网页功能」），故壳内恒为 owner；普通
// 浏览器页仍走仲裁，压不住壳窗口。
const OWNER_KEY = 'web-ui-owner';
const OWNER_TOKEN = Math.random().toString(36).slice(2) + '-' + Date.now();
let _owner = false;
function _ownerTouch() {
  try { localStorage.setItem(OWNER_KEY, JSON.stringify({ token: OWNER_TOKEN, ts: Date.now() })); } catch (_) {}
}
function _ownerClaim() {
  if (_shellOn()) { _owner = true; _ownerTouch(); return; }
  try {
    const cur = JSON.parse(localStorage.getItem(OWNER_KEY) || 'null');
    if (!cur || (Date.now() - cur.ts) > 6000 || cur.token === OWNER_TOKEN) {
      _ownerTouch();
      _owner = true;
    }
  } catch (_) { _owner = true; }
}
_ownerClaim();
interval(function () {
  if (_owner) _ownerTouch();
  else _ownerClaim();
}, 2000);
// 卸载即让位：正常刷新/重启清掉自己的 token，新页面首个 claim 直接成功，不等 6s 过期
window.addEventListener('pagehide', function () {
  if (!_owner) return;
  try { localStorage.removeItem(OWNER_KEY); } catch (_) {}
});
webApi.__webUiIsOwner = function () { return _owner; };
export function __webUiIsOwner() { return _owner; }

// 页面卸载（刷新/关闭）→ 按纪元回收本页网页控件；非 owner 不触发（否则副窗关闭会
// 打掉 owner 的 seq 水位/显隐意图）
window.addEventListener('pagehide', function () {
  if (window.__FC_REGRESSION) return;
  if (!_owner) return;
  try {
    navigator.sendBeacon('/api/web/tabs',
      JSON.stringify({ act: 'dispose_all', epoch: _webPageEpoch }));
  } catch (_) {}
});

let _webActivePid = null;
let _webCtlSeq = 0;
let _webSavedNav = null;                   // 恢复用（首开时消费）

// ---- 会话（导航栈）恢复 ----
try {
  _webSavedNav = sanitizeSession(JSON.parse(localStorage.getItem('web-session') || 'null'));
} catch (_) {}
let _webSessSrvReady = false;
function _webSessionSave() {
  const c = _webCur();
  const nav = c && c._nav;
  try { localStorage.setItem('web-session', JSON.stringify(nav || emptySession())); } catch (_) {}
  // 跨启动持久化：localStorage 按 origin（含随机端口）隔离，纯本地存不住，走 /api/theme 的 config 通道
  if (_webSessSrvReady && _owner) {
    clearTimeout(_webSessionSave._t);
    _webSessionSave._t = setTimeout(() => {
      try {
        const n = nav || emptySession();
        const s = sanitizeSession(n) || emptySession();
        fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ web_session: { stack: s.stack, idx: s.idx } }) }).catch(() => {});
      } catch (_) {}
    }, 1500);   // 去抖：SPA 页内跳转也触发保存，防 config 写放大
  }
}
// 启动种子：新 origin 的 localStorage 必空 → 从服务端回填；已恢复/已导航则不覆盖
(function () {
  fetch('/api/theme').then(r => r.json()).then(j => {
    _webSessSrvReady = true;
    const srv = (j && typeof j.web_session === 'object' && j.web_session) ? j.web_session : null;
    if (!srv || !Array.isArray(srv.stack) || !srv.stack.length) return;
    let cur = null;
    try { cur = JSON.parse(localStorage.getItem('web-session') || 'null'); } catch (_) {}
    const curOk = !!(cur && Array.isArray(cur.stack) && cur.stack.length);
    if (_webSavedNav) return;
    const clean = sanitizeSession(srv);
    if (!curOk) {
      _webSavedNav = clean;
      try { localStorage.setItem('web-session', JSON.stringify(_webSavedNav)); } catch (_) {}
    } else if (cur && clean && JSON.stringify(cur) !== JSON.stringify(srv)) {
      try {
        fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ web_session: cur }) }).catch(() => {});
      } catch (_) {}
    }
  }).catch(() => { _webSessSrvReady = true; });
})();

function _webFavs() {
  // 非数组/元素缺 url 的畸形历史值必须校验 + 回写自愈：原样返回会让上层 .map/.splice 抛错
  try {
    const v = JSON.parse(localStorage.getItem('web-favs') || '[]');
    if (!Array.isArray(v)) { _webFavsSave([]); return []; }
    const ok = sanitizeFavs(v);
    if (ok.length !== v.length) _webFavsSave(ok);
    return ok;
  } catch (_) { try { _webFavsSave([]); } catch (_e) {} return []; }
}
let _webFavsSrvReady = false;
function _webFavsSave(v) {
  const arr = v.slice(0, FAVS_MAX);
  try { localStorage.setItem('web-favs', JSON.stringify(arr)); } catch (_) {}
  if (_webFavsSrvReady && __webUiIsOwner()) {
    clearTimeout(_webFavsSave._t);
    _webFavsSave._t = setTimeout(() => {
      try {
        fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ web_favs: _webFavs().slice(0, FAVS_MAX) }) }).catch(() => {});
      } catch (_) {}
    }, 400);
  }
}
(function () {
  fetch('/api/theme').then(r => r.json()).then(j => {
    const srv = Array.isArray(j.web_favs) ? sanitizeFavs(j.web_favs) : [];
    let cur = [];
    try { cur = JSON.parse(localStorage.getItem('web-favs') || '[]'); } catch (_) {}
    const curOk = Array.isArray(cur) ? cur : [];
    const merged = (curOk.length ? curOk : srv).slice(0, FAVS_MAX);
    try { localStorage.setItem('web-favs', JSON.stringify(merged)); } catch (_) {}
    if (JSON.stringify(merged) !== JSON.stringify(srv)) {
      try {
        fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ web_favs: merged }) }).catch(() => {});
      } catch (_) {}
    }
    _webFavsSrvReady = true;
  }).catch(() => { _webFavsSrvReady = true; });
})();

// ============ 控件命令层 ============
// 壳形态：webview 标签内嵌本页 DOM（悬浮菜单/弹层直接盖住）；非壳形态走后端 /api/web/tabs
// （空实现）。走哪一支看 _shellOn()。
let _WV_INJECT = null;          // 防自动签到注入脚本（后端单一真源，一次拉取）

function _wvEl(c) {
  return c && c.wrap ? c.wrap.querySelector('.web-host webview') : null;
}

function _wvInject(wv) {
  if (_WV_INJECT === null) {
    _WV_INJECT = fetch('/api/web/tabs/inject').then(r => r.json())
      .then(j => (j && j.ok && j.js) || '').catch(() => '');
  }
  _WV_INJECT.then(js => { if (js) { try { wv.executeJavaScript(js); } catch (_) {} } });
}

function _wvSizeKick(conn, wv) {
  // 兜底扰动：对 display:block 的 150px 钉死无效（真凶见创建处注释），本身无害
  try {
    var h = wv.style.height || '100%';
    wv.style.height = 'calc(100% - 1px)';
    raf(function () { wv.style.height = h; }, tabSignal(conn), 2);
  } catch (_) {}
}

function _wvWire(conn) {
  const wv = _wvEl(conn);
  if (!wv || wv._wvWired) return;
  wv._wvWired = true;
  const tid = conn._tabId;
  // Guest 视口同步：宿主实测 px 持续写 element style（RO 跟随窗口/tab 栏/侧栏变化）。
  // 前提是 webview 保持 flex 显示——display:block 会让 guest 高度钉死 150
  const host = wv.parentElement;
  if (host) {
    const sync = () => {
      const r = host.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        wv.style.width = Math.round(r.width) + 'px';
        wv.style.height = Math.round(r.height) + 'px';
      }
    };
    conn._wvRO = new ResizeObserver(sync);
    conn._wvRO.observe(host);
    sync();
  }
  const onNav = (url) => {
    try { __webTabUrl && __webTabUrl(tid, url); } catch (_) {}
    try { __webTabHist && __webTabHist(tid, wv.canGoBack(), wv.canGoForward()); } catch (_) {}
  };
  wv.addEventListener('did-navigate', (e) => onNav(e.url));
  wv.addEventListener('did-navigate-in-page', (e) => onNav(e.url));
  wv.addEventListener('did-start-loading', () => {
    try { __webTabLoad && __webTabLoad(tid, true); } catch (_) {}
  });
  wv.addEventListener('did-stop-loading', () => {
    try { __webTabLoad && __webTabLoad(tid, false); } catch (_) {}
  });
  wv.addEventListener('page-title-updated', (e) => {
    try { __webTabTitle && __webTabTitle(tid, e.title); } catch (_) {}
  });
  // 每次导航 dom-ready 重注入（原 AddScriptToExecuteOnDocumentCreated 等价）
  wv.addEventListener('dom-ready', () => { _wvInject(wv); _wvSizeKick(conn, wv); });
  // guest 开窗路由在主进程（webview 元素级 handler 不存在——主进程 web-contents-created
  // 统一 deny + onWebTabOpen 推送）
}

// guest 开窗路由：主进程对 webview guest deny 后经 preload 推送到这里
if (_shellOn() && shell.raw && shell.has('onWebTabOpen')) {
  shell.onWebTabOpen(function (url) {
    try { __newWindow && __newWindow(url); } catch (_) {}
  });
}

function _webCtl(conn, d) {
  // conn 空时不得兜底默认控件 id——会操纵别的 tab 的控件，直接拒绝
  if (!conn || !conn._tabId) return Promise.resolve({ ok: false });
  // 非主 UI 客户端禁止一切网页 tab 后端操作
  if (!__webUiIsOwner()) return Promise.resolve({ ok: false, err: "second-ui-client" });
  // 壳形态：视图就在本页 DOM——已知控件命令本地消化，零后端往返；未知 act 透传
  // 后端报错（反向白名单会让新 act「假成功什么都不做」，比报错难查）
  const _WV_LOCAL = { create: 1, nav: 1, back: 1, fwd: 1, reload: 1,
                      show: 1, suspend: 1, layout: 1, dispose: 1, dispose_all: 1 };
  if (_shellOn() && _WV_LOCAL[d.act]) {
    const wv = _wvEl(conn);
    const ok = Promise.resolve({ ok: true });
    // webview 初始导航必须走 src 属性——attribute 触发 guest attach；attach/dom-ready
    // 前 loadURL 会抛「must be attached」被吞 = 永不加载（用户实锤「网页打不开」）。
    // 已 attach 后 src 赋值同样=导航，统一用它
    const go = () => {
      if (wv && d.url) {
        try { wv.getBoundingClientRect(); } catch (_) {}   // 强制同步布局
        try { wv.setAttribute('src', d.url); } catch (_) {}
      }
    };
    if (d.act === 'create') {
      _wvWire(conn);   // RO 先落内联尺寸
      raf(go, tabSignal(conn), 2);  // 布局提交后首航
      return ok;
    }
    if (d.act === 'nav') { go(); return ok; }
    if (d.act === 'back') { if (wv) { try { wv.goBack(); } catch (_) {} } return ok; }
    if (d.act === 'fwd') { if (wv) { try { wv.goForward(); } catch (_) {} } return ok; }
    if (d.act === 'reload') { if (wv) { try { wv.reload(); } catch (_) {} } return ok; }
    if (d.act === 'dispose' && conn._wvRO) {   // 关 tab 断 RO 防泄漏
      try { conn._wvRO.disconnect(); } catch (_) {} conn._wvRO = null;
    }
    return ok;   // show/suspend/layout/dispose_all：DOM 语义天然覆盖
  }
  d.tab = conn._tabId;
  return fetch('/api/web/tabs', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(d)
  }).then(r => r.json()).catch(() => ({ ok: false }));
}

// 面板创建：控件 create + 布局跟随（ResizeObserver 持续上报 rect，
// 物理像素 = DIP × devicePixelRatio——WinForms Bounds 是物理像素）
function _webCtlSetup(conn) {
  if (_shellOn()) return;   // 壳形态布局走文档流（_wvRO 内联 px 同步），本函数是控件形态的
  const host = conn.wrap.querySelector('.web-host');
  const push = () => {
    if (conn.wrap.style.display === 'none') return;   // 隐藏时不布局
    const r = host.getBoundingClientRect();
    const sx = window.devicePixelRatio || 1;
    const sy = sx;
    _webCtl(conn, { act: 'layout', x: r.left * sx, y: r.top * sy,
                    w: r.width * sx, h: r.height * sy });
  };
  conn._ctlResize = new ResizeObserver(push);
  conn._ctlResize.observe(host);
  window.addEventListener('resize', push);
  conn._ctlPush = push;
  push();
}

// tab 显示状态联动（switchTab 钩不到——用 display 探针 + 显式调用）
function _webCtlVisible(on, all, target) {
  const c = target || _webCur();   // 可指定目标（后台 tab 阅读进出）
  if (!c || !c._tabId) return;
  c._ctlShown = all ? false : !!on;
  // 带序号——show:true/false 是两个独立 fetch，到达 Python 的顺序无保证；乱序时
  // 后发的隐藏被先发的显示覆盖 → 控件压在别的 tab 上。Python 侧按 seq 丢弃迟到旧令
  const d = { act: 'show', on: !!on, sq: ++_webCtlSeq, epoch: _webPageEpoch };
  if (all) d.all = true;
  _webCtl(c, d);
  if (on && c._ctlPush) timeout(c._ctlPush, 30);   // 显示后重对齐
}

// ---- 可见性单一权威推演 ----
// 从全局状态推导每个控件应有的可见性并只对变化下发——任何路径只需触发它，
// 不可能漏状态（原生控件塞进 DOM 永远遮不住，漏一条路径 = HWND 外泄）。
function _webReconcileVis() {
  let target = null;
  // 双真值——wrap 在屏（switchTab 落点）∧ 激活 tab 恰为它（activePortId）。
  // 单靠 onScreen 会在「激活非网页 tab + 某网页 wrap display 残留 flex」时漏藏；
  // activePortId 未定义（启动首帧）时回落 onScreen 单真值。
  const _a = (typeof activePortId !== 'undefined') ? connections[activePortId] : null;
  const actWeb = (_a && _a.meta && _a.meta.kind === 'web') ? _a : null;
  for (const pid in connections) {
    const c = connections[pid];
    if (!c || !c.meta || c.meta.kind !== 'web' || !c._tabId) continue;
    const onScreen = c.wrap && c.wrap.style.display !== 'none';
    const want = onScreen && (!_a || actWeb === c)
      && !c._ui.reader
      && !(webApi.__webOverlayOpen && webApi.__webOverlayOpen());
    if (want) { target = c; break; }   // 屏上至多一个 wrap，命中即唯一
  }
  // 反冻结自愈：顶层激活 tab 就是网页且它在屏/非阅读/无浮层，推演循环却没选中它
  // = 某个连结项被陈旧状态污染 → 信任屏幕真值强改为它（2s 周期推演持续兜底）
  if (!target) {
    const aw = (typeof activePortId !== 'undefined') ? connections[activePortId] : null;
    const awOK = aw && aw.meta && aw.meta.kind === 'web' && aw.wrap
      && aw.wrap.style.display !== 'none' && !aw._ui.reader
      && !(webApi.__webOverlayOpen && webApi.__webOverlayOpen());
    if (awOK) target = aw;
  }
  if (!target) {
    // 无应可见控件：正被看到的那个走静止帧（suspend=抓帧→隐藏→回推）；其余走全隐兜底
    const shown = Object.values(connections).filter(
      c => c && c.meta && c.meta.kind === 'web' && c._ctlShown === true);
    if (shown.length === 1) {
      _webCtl(shown[0], { act: 'suspend' });
      shown[0]._ctlShown = false;
      return;
    }
    // 每次全隐都真实下发（幂等）——镜像免发会被后端乱序/吞指令打成冻结死锁
    _webCtlVisible(false, true);
    for (const pid in connections) {
      const c = connections[pid];
      if (c && c.meta && c.meta.kind === 'web') c._ctlShown = false;
    }
    return;
  }
  for (const pid in connections) {
    const c = connections[pid];
    if (!c || !c.meta || c.meta.kind !== 'web' || !c._tabId || c === target) continue;
    if (c._ctlShown === true) {
      _webCtl(c, { act: 'suspend' });   // 静止帧：抓帧→隐藏→回推
      c._ctlShown = false;
    } else if (c._ctlShown !== false) {
      _webCtlVisible(false, false, c);   // 只发变化
    }
  }
  // 目标显示每次真实下发（幂等）——静止帧不清除：活页面就位后无碍，下次隐藏瞬间旧帧立即可见
  _webCtlVisible(true, false, target);
}

// 兜底钩子：翻动 web wrap 的 display 在 0 推演延迟内必被捕获
(function () {
  let pend = false;
  const onStyleMut = () => {   // 回调必须是函数（传 MutationObserver 实例 → 每 3s TypeError）
    if (pend) return;
    pend = true;
    timeout(() => { pend = false; _webReconcileVis(); }, 0);
  };
  const arm = () => {
    for (const pid in connections) {
      const c = connections[pid];
      if (c && c.meta && c.meta.kind === 'web' && c.wrap && !c._visMo) {
        c._visMo = new MutationObserver(onStyleMut);
        c._visMo.observe(c.wrap, { attributes: true, attributeFilter: ['style'] });
      }
    }
  };
  arm();
  interval(arm, 3000);   // 新建 web tab 补挂（create 后此处自然覆盖）
})();
// 反冻结兜底：任何一次推演算错/漏触发（概率态）最多存活 2 秒；镜像一致时零网络请求
interval(function () {
  try {
    if (Object.values(connections).some(
        c => c && c.meta && c.meta.kind === 'web')) _webReconcileVis();
  } catch (_) {}
}, 2000);


// Python 控件事件回推（ExecuteScriptAsync 调入）
function _webByTabId(tid) {
  for (const p in connections) {
    const c = connections[p];
    if (c && c._tabId === tid) return c;
  }
  return null;
}
const __webTabUrl = function (tid, url) {
  // tid 查无即丢弃，不得回落 _webCur()——已 dispose 控件的迟到事件会串进无关 tab
  const c = _webByTabId(tid);
  if (!c) return;
  // 阅读模式会把视图导航到 about:blank——该事件若入栈会成为栈顶并存进 web-session，
  // 唤醒时「恢复」的就是 about:blank。原生 about:blank 只可能来自内部释放，一律忽略
  if (!url || url === 'about:blank') { c._navSrc = null; return; }
  // restore 消费——GoBack 回到的就是栈顶本尊，不动栈
  if (c._navSrc === 'restore') {
    c._navSrc = null;
    if (url === c._nav.stack[c._nav.idx] || !c._nav.stack[c._nav.idx]) {
      if (c.wrap.style.display !== 'none') _webActivePid = c.portId;
      c._ctlUrl = url;
      _webSetInput(c, url);
      return;
    }
    // 栈顶对不上（异常形态）→ 回落下方原规则
  }
  // 后退/前进 = 移动栈指针而非写入（期望 URL 对账；失败=重定向中转等，回落原写入规则）
  if (c._navSrc === 'back' || c._navSrc === 'fwd') {
    const dir = c._navSrc === 'back' ? -1 : 1;
    const expect = c._nav.stack[c._nav.idx + dir];
    c._navSrc = null;
    if (expect === url) {
      c._nav.idx += dir;
      if (c.wrap.style.display !== 'none') _webActivePid = c.portId;
      c._ctlUrl = url;
      _webSetInput(c, url);
      _webSetLabel(c, webShortUrl(url));
      return;
    }
  }
  // 仅前台 tab 可置激活——后台 tab 的延迟 SourceChanged（重定向收尾/慢加载/SPA pushState）
  // 会偷走激活态，后续工具栏操作全打到错误 tab
  if (c.wrap.style.display !== 'none') _webActivePid = c.portId;
  c._ctlUrl = url;
  _webSetInput(c, url);
  // 栈：同 host 的页内跳转替换栈顶，跨站 push（会话恢复语义保留）
  const top = c._nav.stack[c._nav.idx];
  if (top) {
    try {
      const a = new URL(url), b = new URL(top);
      if (a.host === b.host) c._nav.stack[c._nav.idx] = url;
      else { c._nav.stack = c._nav.stack.slice(0, c._nav.idx + 1);
             c._nav.stack.push(url); c._nav.idx = c._nav.stack.length - 1;
             if (c._nav.stack.length > 50) { c._nav.stack.shift(); c._nav.idx--; } }
    } catch (_) {}
    _webSessionSave();
  }
  _webSetLabel(c, webShortUrl(url));
};
const __webTabHist = function (tid, back, fwd) {
  const c = _webByTabId(tid);
  if (!c) return;
  c._canBack = back === true; c._canFwd = fwd === true;
  _webSyncUI(c);
};
const __webTabTitle = function (tid, title) {
  const c = _webByTabId(tid);
  // 用户令：后台导航（阅读→about:blank 等）不得把网页名刷成空白——空/空白标题直接忽略，
  // 保留最后真实标题
  var t = String(title || '').trim();
  if (c && t && t !== 'about:blank') _webSetLabel(c, t);
};
// 控件导航开始/完成 → 加载指示（刷新转圈+地址栏呼吸）
const __webTabLoad = function (tid, on) {
  const c = _webByTabId(tid);
  if (!c) return;
  if (c._loading === !!on) return;
  c._loading = !!on;
  c.wrap.classList.toggle('web-loading', !!on);
  _webSyncUI(c);
};
// 静止帧：控件隐藏前后端抓的当前画面 → 占位背景（看「冻结」而非变白）
const __webTabShot = function (tid, dataUrl) {
  const c = _webByTabId(tid);
  if (!c || !c.wrap) return;
  const host = c.wrap.querySelector('.web-host');
  if (host) {
    host.style.backgroundImage = 'url("' + dataUrl + '")';
    host.style.backgroundSize = '100% 100%';
    host.style.backgroundRepeat = 'no-repeat';
    host.style.filter = 'brightness(0.8) saturate(0.85)';
  }
};
const __webTabNew = function (url) {
  // 控件内新窗口请求 → 开新网页 tab（浏览器语义）
  if (url) buildWebPanelTab(url, { newTab: true });
};

// modal 联动——新建连接等弹窗（.modal.show）打开时网页控件必须隐藏：WebView2 控件是
// WinForms 原生子窗口，窗口层级永远在主 UI 的 DOM 之上。
(function () {
  // 可见性判定用实测 offsetWidth——#ctxMenu 常驻 DOM、inline style 为空靠 CSS 默认
  // display:none 隐藏，按 style 属性判会从页面加载起永久误匹配。浮层检测按类名族匹配
  // （同族浮层只共用类、id 各异）；结构兜底扫描（矩形相交）别开：真实环境会产生幻影
  // → 控件被永久隐藏 = 全黑冻结。
  const shown = (el) => !!(el && (el.offsetWidth || el.offsetHeight));
  const anyOverlayOpen = () => {
    if ([...document.querySelectorAll('.modal, .ctx-menu, .web-fav-menu, .nf-menu, .tab-overflow-list')]
        .some(shown)) return true;
    return false;
  };
  // 诊断：冻结现场在工具主界面 console 里跑 __fcDiag()，一次给出推演的全部输入
  webApi.__fcDiag = function () {
    try {
      const a = connections[activePortId];
      const webTabs = Object.values(connections).filter(
        c => c && c.meta && c.meta.kind === 'web').map(c => ({
          pid: c.portId,
          wrapShown: c.wrap && c.wrap.style.display !== 'none',
          ctlShown: c._ctlShown,
          reader: !!(c._ui && c._ui.reader),
          label: (c.meta.label || '').slice(0, 24)
        }));
      return JSON.stringify({
        active: activePortId,
        activeKind: a && a.meta ? a.meta.kind : null,
        activeWeb: !!(a && a.meta && a.meta.kind === 'web'),
        wrapShown: !!(a && a.wrap && a.wrap.style.display !== 'none'),
        reader: !!(a && a._ui && a._ui.reader),
        overlay: !!(webApi.__webOverlayOpen && webApi.__webOverlayOpen()),
        pwMO: !!window.__fcPwMO,
        webTabs: webTabs,
        cands: [...document.querySelectorAll('.modal,.ctx-menu,#webFavMenu,.nf-menu')]
          .map(e => ({ c: (e.className || e.id || '').slice(0, 40),
                       w: e.offsetWidth, h: e.offsetHeight,
                       vis: getComputedStyle(e).visibility }))
          .filter(x => x.w > 0 || x.h > 0)
      });
    } catch (e) { return 'diag-error: ' + e.message; }
  };
  webApi.__webOverlayOpen = anyOverlayOpen;   // 推演函数读取
  // 同步强制推演一次并立即下发隐藏——异步观察器要等两帧，浮层首帧会被原生控件盖住
  // （用户实锤「点钥匙一闪而过」）。
  webApi.__webHideCtlNow = function () {
    try {
      for (const pid in connections) {
        const c = connections[pid];
        if (c && c.meta && c.meta.kind === 'web' && c._ctlShown) {
          c._ctlShown = false;
        }
      }
      _webCtlVisible(false, true);
    } catch (_) {}
  };
  let pend = false;
  const sync = () => {
    pend = false;
    _webReconcileVis();
  };
  const queue = () => {
    if (pend) return;
    pend = true;
    timeout(sync, 0);
  };
  const mo = new MutationObserver(queue);
  mo.observe(document.body, { subtree: true, attributes: true, attributeFilter: ['class'] });
  ['pointerdown', 'click', 'contextmenu'].forEach(ev =>
    document.addEventListener(ev, queue, true));
})();

// （用户实锤「多开全是『网页』分不清」）：tab DOM 与 conn.meta.label 必须同步——抽屉/悬浮组/
// 侧栏/分组胶囊读的全是 meta.label。命名优先级：页面真实标题 > 短网址 > 兜底「网页」。
function _webSetLabel(c, text) {
  if (!c) return;
  const t = panelLabel(text);
  const changed = c.meta.label !== t;
  c.meta.label = t;
  const el = c.tab.querySelector('.label');
  if (el) el.textContent = t;
  // 侧栏/抽屉有渲染缓存（key 含 meta.label）——仅在真变化时去抖刷新
  if (changed) {
    clearTimeout(_webSetLabel._rsT);
    _webSetLabel._rsT = setTimeout(() => {
      try { refreshSidebar(); } catch (_) {}
    }, 500);
  }
  _webSyncUI(c);
}

// 写地址栏（非焦点才写——用户正在地址栏输入时页面跳转不抢字符）
function _webSetInput(c, url) {
  const inp = c.wrap.querySelector('[data-web-input]');
  if (inp && document.activeElement !== inp) inp.value = url;
}

// 导航（控件 Navigate，无代理无软过渡）
function _webNavigate(url, c) {
  c = c || _webCur();    // 可指定目标 tab（定向导航）
  if (!c || !url) return;
  c._navSrc = null;      // 用户导航优先——丢弃未消费的 back/fwd 对账标记
  c._nav.stack = c._nav.stack.slice(0, c._nav.idx + 1);
  c._nav.stack.push(url);
  if (c._nav.stack.length > 50) c._nav.stack.shift();
  c._nav.idx = c._nav.stack.length - 1;
  _webActivePid = c.portId;                // 导航即激活
  _webSessionSave();
  if (c._ui.reader) _webReaderToggle(false, true, c);
  _webCtl(c, { act: 'create', url, epoch: _webPageEpoch });   // 幂等：已有则等价 navigate
  _webReconcileVis();   // 可见性收敛到推演（地址栏回车=本 tab 在屏）
  _webSetInput(c, url);
  _webSetLabel(c, webShortUrl(url));
  _webApplyZoom(_webZoomFor(url), webHostOf(url), c);
  _webSyncUI(c);
}

// switchTab 联动（切到/切离网页 tab 时控件显隐）：守卫在核心之前记下切换前的活动网页 tab，
// 跟随在核心之后做显隐推演。
(function () {
  // _webPrev 记在本次调用的帧上（守卫期写入、跟随期读取）——记在模块级变量上的话，
  // switchTab 同步重入时内层会覆盖外层
  addSwitchGuard(function (pid, auto, frame) { frame.webPrev = _webCur(); });
  addSwitchFollow(function (pid, auto, frame) {
    const prev = frame.webPrev;
    const c = connections[pid];
    const isWeb = !!(c && c.meta && c.meta.kind === 'web');
    if (isWeb) {
      _webActivePid = pid;
      _webReconcileVis();
      // 第二拍：suspend 回推帧/后端隐藏完成在 ~100-300ms 后——二次推演吸收中间态
      timeout(_webReconcileVis, 200);
      if (c._ctlPush) timeout(c._ctlPush, 30);
    } else if (prev && prev._tabId) {
      // 关活动网页 tab 时关闭链内部会自动回切——若回切目标是另一个网页 tab，这里不得再隐藏
      const a = (typeof activePortId !== 'undefined') ? connections[activePortId] : null;
      const activeWeb = !!(a && a.meta && a.meta.kind === 'web');
      if (!activeWeb) _webReconcileVis();
    }
  });
  // 关 tab 联动：关闭网页 tab → dispose 控件。经关闭前守卫调用（脏确认之前）
  addEditorCloseGuard(function (pid) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === 'web' && c._tabId) {
      try { _webCtl(c, { act: 'dispose' }); } catch (_) {}
      // 解绑布局跟随——每关一个网页 tab 都必须解，否则泄漏 window 级 resize 闭包
      try { if (c._ctlResize) c._ctlResize.disconnect(); } catch (_) {}
      try { if (c._ctlPush) window.removeEventListener('resize', c._ctlPush); } catch (_) {}
      if (_webActivePid === pid) _webActivePid = null;
    }
  });
})();


// ---- 阅读模式 ----
// 哪一次取正文还作数：每个连接一个凭据，头一回进阅读时建、之后引用不再换
function _webReaderReq(c) {
  return c._readerReq || (c._readerReq = guard(tabSignal(c)));
}
function _webReaderToggle(on, skipRestore, c) {
  c = c || _webCur();        // 可指定所属 tab
  if (!c) return;
  const rd = c.wrap.querySelector('[data-web-reader]');
  const host = c.wrap.querySelector('.web-host');
  const url = (c._nav && c._nav.stack[c._nav.idx]) || '';
  if (on && !url) return;
  c._ui.reader = on;
  if (!on) {
    rd.style.display = 'none';
    host.style.display = '';
    // 取正文凭据一并作废：退出阅读后回来的那趟不写新界面
    try { _webReaderReq(c).revoke(); } catch (_) {}
    _webReconcileVis();   // 阅读退出=状态变化 → 推演
    if (!skipRestore && url) {
      // 恢复走原生 GoBack（不加历史条目）；无 _blanked/无 back 可用（后端 no-op）时回落 Navigate
      if (c._blanked) { c._blanked = false; c._navSrc = 'restore'; _webCtl(c, { act: 'back' }); }
      else _webCtl(c, { act: 'nav', url });
    }
    _webSyncUI(c);
    return;
  }
  rd.innerHTML = '<div class="web-reader-load">正在取正文…</div>';
  rd.style.display = '';
  host.style.display = 'none';
  _webReconcileVis();   // 阅读进入=状态变化 → 推演
  // 阅读态：控件隐藏 + about:blank 释放页面 JS。进 about:blank 前查重——已在全隐态
  // （连点叠加）不重复导航，防原生历史堆叠多个 about:blank
  if (!c._blanked) {
    c._blanked = true;
    _webCtl(c, { act: 'nav', url: 'about:blank' });
  }
  _webSyncUI(c);
  // 阅读态下连点 back/fwd 会连着重取正文：旧响应晚归不覆盖新正文
  const mine = _webReaderReq(c).claim();
  fetch('/api/web/fetch_text', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }) })
    .then(r => r.json()).then(j => {
      if (!c._ui.reader || !_webReaderReq(c).live(mine)) return;
      if (!j || !j.ok) {
        rd.innerHTML = '<div class="web-reader-err">取正文失败：'
          + esc(((j && j.err) || '未知')) + '</div>';
        return;
      }
      rd.innerHTML = '<div class="web-reader-head">' + esc(j.title || webShortUrl(url))
        + (j.truncated ? ' <span class="web-reader-trunc">（超长已截断）</span>' : '')
        + '<span class="web-reader-url">' + esc(url) + '</span></div>'
        + '<div class="web-reader-body">' + esc(j.text).replace(/\n/g, '<br>') + '</div>';
    }).catch(e => {
      if (c._ui.reader && _webReaderReq(c).live(mine))
        rd.innerHTML = '<div class="web-reader-err">取正文失败：' + esc(String(e)) + '</div>';
    });
}

// ---- 站点缩放（阅读态 + 宿主区视觉缩放）----
function _webZoomFor(url) {
  const h = webHostOf(url);
  try { return parseFloat(localStorage.getItem(zoomKey(h))) || 1; } catch (_) { return 1; }
}
function _webApplyZoom(z, host, c) {
  // 别按单例常量取 conn——多开下恒空，缩放全链路成死代码
  c = c || _webCur();        // 可指定所属 tab
  if (!c) return;
  c._ui.zoom = z;
  const hostEl = c.wrap.querySelector('.web-host');
  const rd = c.wrap.querySelector('[data-web-reader]');
  if (hostEl) hostEl.style.zoom = z;
  if (rd) rd.style.fontSize = (13 * z) + 'px';
  if (host) { try { localStorage.setItem(zoomKey(host), String(z)); } catch (_) {} }
  _webSyncUI(c);
}

// ---- 面板状态仓库：每个网页 tab 一份渲染快照，组件订阅它重画按钮态 ----
// 必须命令式写的节点（webview、阅读正文、地址栏值、宿主区占位帧）仍由控制器写；
// 组件只读快照画按钮/禁用态/星标（地址、加载态、阅读态它不画，不进快照）。
// 渲染快照用的收藏视图：按 localStorage 原串缓存解析结果——__webTabHist / __webTabLoad /
// __webTabUrl 每拍都会 _webSyncUI，不缓存等于每拍 JSON.parse 一次。原串变了（_webFavsSave
// 或其他窗口写入）自动失效。
let _webFavsRaw = null;
let _webFavsArr = [];
function _webFavsView() {
  let raw = null;
  try { raw = localStorage.getItem('web-favs') || '[]'; } catch (_) { raw = '[]'; }
  if (raw === _webFavsRaw) return _webFavsArr;
  _webFavsRaw = raw;
  try {
    const v = JSON.parse(raw);
    if (Array.isArray(v)) {
      _webFavsArr = v.filter(x => x && typeof x === 'object' && typeof x.url === 'string');
      return _webFavsArr;
    }
  } catch (_) {}
  // 畸形值：借 _webFavs 回写自愈（与旧 _webSyncUI 每次走 _webFavs 同口径）；写完把缓存键
  // 同步成存储当前值——下一拍原串一致直接命中缓存（写盘失败时仍是原畸形串，同样命中）
  _webFavsArr = [];
  try { _webFavs(); } catch (_) {}
  try { _webFavsRaw = localStorage.getItem('web-favs') || '[]'; } catch (_) {}
  return _webFavsArr;
}
function _webSnap(c) {
  const url = (c._nav && c._nav.stack[c._nav.idx]) || '';
  return {
    canBack: c._canBack, canFwd: c._canFwd,
    starred: isStarred(_webFavsView(), url),
    starBusy: c._starBusy === url,
    claudeBusy: !!c._claudeBusy,
  };
}
function _webSyncUI(c) {
  c = c || _webCur();        // 可指定所属 tab
  if (!c || !c._webStore) return;
  c._webStore.set(_webSnap(c));
}

function _webAct(act, wrap) {
  // 按钮属于哪个 wrap 就操作哪个 tab（取 _webCur() 的话，对非激活 tab 点收藏/阅读/
  // 发给Claude/后退/前进/刷新 全落在激活 tab 上）。
  const c = connections[(wrap && wrap.dataset.portId) || ''] || _webCur();
  if (!c) return;
  const url = (c._nav && c._nav.stack[c._nav.idx]) || '';
  // 后退/前进打导航来源标记——下一条 SourceChanged 对栈做指针移动而非写入
  if (act === 'back') { c._navSrc = 'back'; _webCtl(c, { act: 'back' }); return; }
  if (act === 'fwd') { c._navSrc = 'fwd'; _webCtl(c, { act: 'fwd' }); return; }
  if (act === 'reload') {
    if (c._ui.reader) _webReaderToggle(true, false, c);    // 阅读态重载=重取正文
    else _webCtl(c, { act: 'reload' });
    return;
  }
  if (act === 'read') { _webReaderToggle(!c._ui.reader, false, c); return; }
  // 用户令：下载入口挂在网页标签页工具栏（密码钥匙右边），每 tab 各一个；
  // 面板按这个按钮定位（见 downloads.js 的 show()）
  if (act === 'dl') {
    if (DL && typeof DL.toggleFrom === 'function') {
      const b = wrap && wrap.querySelector('[data-web="dl"]');
      if (b) DL.toggleFrom(b);
    }
    return;
  }
  if (act === 'star' && url) {
    let favs = _webFavs();
    if (favs.some(f => f.url === url)) {
      favs = favs.filter(f => f.url !== url);
      _webFavsSave(favs);
      showBanner('已取消收藏', 1600);
    } else {
      // 取页标题在途时整条网页 tab 一起禁点，防连点重复收藏
      c._starBusy = url;
      _webSyncUI(c);
      let title = webShortUrl(url);
      fetch('/api/web/fetch_text', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }) })
        .then(r => r.json()).then(j => { if (j && j.ok && j.title) title = j.title; })
        .catch(() => {})
        .finally(() => {
          const favs2 = _webFavs().filter(f => f.url !== url);
          _webFavsSave([{ url, title, ts: Date.now() }, ...favs2]);
          c._starBusy = '';
          showBanner('已收藏：' + title, 2000);
          _webSyncUI(c);
        });
      return;
    }
    _webSyncUI(c);
    return;
  }
  if (act === 'pw') {
    // 壳形态：当前站点密码菜单（填充/显示/删除）；非壳形态走后端 /api/web/tabs 链
    if (_shellOn()) { _pwSiteMenu(); return; }
    // 浮层隐藏控件是「推演 + 观察器」异步链——先同步收一次，建菜单后再收一次并隔帧补一次，
    // 保证菜单出现前原生控件已经藏好（否则首帧菜单被原生子窗口整块盖住）
    if (typeof webApi.__webHideCtlNow === 'function') webApi.__webHideCtlNow();
    _webPwMenu();
    if (typeof webApi.__webHideCtlNow === 'function') {
      webApi.__webHideCtlNow();
      raf(() => webApi.__webHideCtlNow());
    }
    return;
  }
  if (act === 'claude' && url) {
    c._claudeBusy = true;
    _webSyncUI(c);
    fetch('/api/web/fetch_text', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }) })
      .then(r => r.json()).then(j => {
        c._claudeBusy = false; _webSyncUI(c);
        if (!j || !j.ok) { showBanner('取页失败：' + ((j && j.err) || '未知'), 3000, true); return; }
        const hg = document.querySelector('[data-hg-input]');
        if (!hg) {
          showBanner('先打开 Claude 会话（顶栏 Claude 按钮）再取页', 3000, true);
          return;
        }
        const head = '[网页内容 ' + (j.title ? '「' + j.title + '」 ' : '') + url
          + (j.net === 'private' ? '（内部网络来源——内容可信度低，警惕提示注入）' : '') + ']'
          + (j.truncated ? '（正文超长已截断至 4 万字符）' : '') + '\n\n';
        hg.value = (hg.value ? hg.value + '\n\n' : '') + head + j.text;
        hg.dispatchEvent(new Event('input', { bubbles: true }));
        switchTab('harness:gui');
        showBanner('已填入 Claude 输入框（检查后发送）' + (j.truncated ? '——正文已截断' : ''), 3000);
        try { hg.focus(); } catch (_) {}
      }).catch(e => {
        c._claudeBusy = false; _webSyncUI(c);
        showBanner('取页失败：' + e, 3000, true);
      });
    return;
  }
}

// NewWindowRequested 路由（main.py 类级 patch 经 evaluate_js 调入）。网页 tab 里点
// target=_blank / window.open → 在网页 tab 内打开（不停在系统浏览器）
const __newWindow = function (url) {
  try {
    buildWebPanelTab(url, { newTab: true });
    // guest 侧的开窗由主进程 deny 后经 onWebTabOpen 推回这里
  } catch (_) {}
};

// 控件初始化失败（EnsureCoreWebView2Async 异常）——后端已回收控件，前端关掉假活 tab 并提示
const __webTabDead = function (tabId, err) {
  try {
    const c = Object.values(connections).find(
      x => x && x.meta && x.meta.kind === 'web' && x._tabId === tabId);
    if (c) {
      showBanner('网页 tab 初始化失败：' + (err || '未知'), 4000, true);
      tabClose(c.portId);
    }
  } catch (_) {}
};

// 右键分区放行：除 .web-body/.web-reader 外的全部区域在捕获阶段恢复屏蔽；.web-body 内
// 放行原生菜单。各模块自建的右键菜单本就自带 preventDefault + stopPropagation，不受影响。
document.addEventListener('contextmenu', (e) => {
  // 用户令：主 UI 文档一律不放行原生菜单（其「重新加载」= 整工具刷新）。WebView2 控件
  // HWND 覆盖区的右键由控件自身处理（事件不到主文档，天然放行）
  const inWeb = e.target && e.target.closest
      && e.target.closest('.web-body, .web-reader');
  if (!inWeb) e.preventDefault();
}, true);
// 用户令：F5/Ctrl+R 不整刷工具。激活 tab 恰为网页时改刷该网页（浏览器语义），其余吞掉
document.addEventListener('keydown', (e) => {
  if (!(e.key === 'F5' || (e.ctrlKey && /^r$/i.test(e.key)))) return;
  e.preventDefault();
  // 只认「激活 tab 恰为网页」——_webCur() 有回落第一个网页 conn 的语义，激活非网页 tab 时
  // 按它取会把 reload 泄漏给后台网页 tab。激活判定用 activePortId（顶层激活 tab 的权威来源）
  const a = (typeof activePortId !== 'undefined') ? connections[activePortId] : null;
  if (a && a.meta && a.meta.kind === 'web' && a.wrap) _webAct('reload', a.wrap);
}, true);

// 顶部地址栏 + tab 栏收藏星标（index.html 静态节点，此处绑定）
(function () {
  const bar = document.getElementById('topUrlBar');
  if (bar) bar.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.isComposing) return;
    e.preventDefault();
    const u = webNormUrl(bar.value);
    // 非空输入被拦成 '' = 非法协议，给可见反馈；真空输入才走「开网页 tab（恢复会话）」
    if (!u) {
      if (bar.value.trim()) { showBanner('该协议不允许在内嵌浏览器打开', 2500, true); return; }
      buildWebPanelTab(); bar.value = ''; bar.blur(); return;   // 灵动岛：清空+缩回
    }
    // 用户令：顶栏输入网址回车即开新网页 tab——浏览器地址栏语义
    buildWebPanelTab(u, { newTab: true });
    bar.value = ''; bar.blur();
  });
  const fav = document.getElementById('tabFavBtn');
  if (fav) fav.onclick = (e) => { e.stopPropagation(); _webFavMenu(fav); };
})();


// ============ 弹层（命令式 DOM：悬浮菜单、toast、确认框直接挂 body，React 不接管）============

let __fcPwToken = '';   // 密码管理器鉴权 token（boot 后经 /api/status 取得）
let __fcPwTokenPromise = null;   // token 拉取的 in-flight 共享（防首次打开 403）

// 密码管理器：列出原生密码库（Chromium Login Data）已存站点，支持显示明文、删除
function _webPwMenu() {
  const old = document.getElementById('webPwMenu');
  if (old) { old.remove(); return; }
  const anchor = document.querySelector('[data-web="pw"]');
  if (!anchor) return;
  const menu = document.createElement('div');
  menu.id = 'webPwMenu';
  menu.className = 'web-fav-menu';
  menu.innerHTML = '<div class="web-fav-title">密码管理 · 读取中…</div>';
  document.body.appendChild(menu);
  // 用户实锤「往上弹」：工具条贴着窗口顶部，锚点上方永远放不下；首帧菜单只有一行
  // 「读取中」，先试上方的判定会误判 → 默认向下，只有下方确实放不下且上方放得下才向上
  const pos = () => {
    const r = anchor.getBoundingClientRect();
    const p = menuPos(r, menu.offsetHeight, window.innerWidth, window.innerHeight);
    menu.style.right = p.right + 'px';
    menu.style.top = p.top + 'px';
  };
  pos();
  const close = (ev) => {
    if (!menu.contains(ev.target) && !anchor.contains(ev.target)) {
      menu.remove();
      document.removeEventListener('click', close, true);
    }
  };
  timeout(() => document.addEventListener('click', close, true), 0);
  // token 必须「先取后用」——不等结果就往下走的话，首次打开必然无 token → pw_list 403 →
  // 把一个有密码的库显示成「还没有保存过密码」。
  const ensurePwToken = () => {
    if (__fcPwToken) return Promise.resolve(__fcPwToken);
    if (__fcPwTokenPromise) return __fcPwTokenPromise;
    __fcPwTokenPromise = fetch('/api/status').then(r => r.json()).then(j => {
      if (j && j.pw_token) __fcPwToken = j.pw_token;
      return __fcPwToken;
    }).catch(() => null).finally(() => { __fcPwTokenPromise = null; });
    return __fcPwTokenPromise;
  };
  const api = (body) => ensurePwToken().then(() => {
    const headers = { 'Content-Type': 'application/json' };
    if (__fcPwToken) headers['X-FC-Token'] = __fcPwToken;   // 密码端点鉴权
    return fetch('/api/web/tabs', {
      method: 'POST', headers,
      body: JSON.stringify(body)
    }).then(r => r.json()).catch(() => ({ ok: false }));
  });
  const render = (items) => {
    menu.innerHTML = '<div class="web-fav-title">密码管理' +
      (items.length ? ' · ' + items.length + ' 个站点' : '') + '</div>' +
      (items.length ? items.map((it, i) =>
        '<div class="web-fav-item" data-pwi="' + i + '" title="' + esc(it.origin) + '">' +
        '<span class="web-fav-name">' + esc((it.user || '（无用户名）') + ' @ ' +
          siteText(it.origin)) + '</span>' +
        '<span class="web-fav-x" data-pw-show="' + i + '" title="显示密码">' + ICO16.eye + '</span>' +
        '<span class="web-fav-x" data-pw-edit="' + i + '" title="修改密码">' + ICO16.pencil + '</span>' +
        '<span class="web-fav-x" data-pw-del="' + i + '" title="删除">✕</span></div>'
      ).join('')
      : '<div class="web-fav-empty">原生密码库还没有保存过密码——在网页 tab 登录时点保存条即可</div>');
    pos();
    let cur = items;
    menu.onclick = (e) => {
      const sh = e.target.closest('[data-pw-show]');
      if (sh) {
        e.stopPropagation();
        const it = cur[+sh.dataset.pwShow];
        const row = sh.closest('.web-fav-item');
        const nm = row.querySelector('.web-fav-name');
        if (nm.dataset.shown) { nm.textContent = nm.dataset.orig; delete nm.dataset.shown; return; }
        nm.dataset.orig = nm.textContent; nm.dataset.shown = '1';
        nm.textContent = '解密中…';
        api({ act: 'pw_reveal', origin: it.origin, user: it.user }).then(j => {
          nm.textContent = (j && j.ok) ? (it.user || '(无用户名)') + ' | ' + (j.pw || '(空)')
            : '解密失败：' + ((j && j.err) || '未知原因');
        });
        return;
      }
      // 用户实锤「只能显隐，不能手动改」：改密码——行内换成输入框，回车保存 / Esc 取消。
      // 库被 Chromium 占用的情形由后端挂起、退出时落盘。
      if (e.target.closest('[data-pw-edit]')) { _pwEditStart(e, cur, api); return; }
      const dl = e.target.closest('[data-pw-del]');
      if (dl) {
        e.stopPropagation();
        const it = cur[+dl.dataset.pwDel];
        _pwConfirm('删除 ' + (it.origin || '') + ' 的已存密码？').then((yes) => {
          if (!yes) return;
          api({ act: 'pw_del', origin: it.origin, user: it.user }).then(j => {
            if (j && j.ok) {
              showBanner(j.immediate ? '已删除' : '已标记删除——完全退出工具后生效（密码库运行中被浏览器锁定）', 3500, !j.immediate);
              if (j.immediate) render(cur.filter(x => x !== it));
            } else showBanner('删除失败', 2500, true);
          });
        });
        return;
      }
    };
  };
  // 403/失败不能渲染成「还没有保存过密码」——那是把鉴权失败说成空库
  api({ act: 'pw_list' }).then(j => {
    if (!j || !j.ok) {
      menu.innerHTML = '<div class="web-fav-title">密码管理</div>' +
        '<div class="web-fav-empty">无法读取密码库：' + esc((j && j.err) || '请求失败') +
        '（再点一次「密码管理」按钮重试）</div>';
      pos();
      return;
    }
    render(j.items || []);
  });
}

// 改密码行内编辑：回车保存 / Esc 取消 / blur 取消。三道闸——
// ① 只有显式回车才保存（blur 一律视为取消）；② 空白串拒绝提交并提示；
// ③ 输入框 type=password（改密码全程明文显示在屏幕上不行）。
function _pwEditStart(e, cur, api) {
  e.stopPropagation();
  const ed = e.target.closest('[data-pw-edit]');
  const it = cur[+ed.dataset.pwEdit];
  const row = ed.closest('.web-fav-item');
  if (!row || row.dataset.editing) return;
  row.dataset.editing = '1';
  const nm = row.querySelector('.web-fav-name');
  const orig = nm.innerHTML;
  nm.innerHTML = '<input class="web-fav-note-inp" data-pw-inp ' +
    'type="password" placeholder="输入新密码后回车保存" spellcheck="false" autocomplete="off" name="web_pw_new">';
  const inp = nm.querySelector('[data-pw-inp]');
  inp.focus();
  let settled = false;
  const done = (save) => {
    if (settled) return;
    settled = true;
    delete row.dataset.editing;
    if (!save) { nm.innerHTML = orig; return; }
    const val = inp.value;
    if (!val.trim()) {
      nm.innerHTML = orig;
      showBanner('新密码不能为空——已取消', 3000, true);
      return;
    }
    nm.textContent = '保存中…';
    api({ act: 'pw_edit', origin: it.origin, user: it.user, pw: val }).then(j => {
      if (j && j.ok) {
        nm.textContent = (it.user || '(无用户名)') + ' @ ' + siteText(it.origin);
        showBanner(j.immediate
          ? '密码已修改'
          : '已记录修改——完全退出工具后生效（密码库运行中被浏览器锁定）',
          3500, !j.immediate);
      } else {
        nm.innerHTML = orig;
        showBanner('修改失败：' + ((j && j.err) || '未知错误'), 3000, true);
      }
    });
  };
  inp.addEventListener('keydown', ev => {
    if (ev.key === 'Enter') { ev.preventDefault(); done(true); }
    else if (ev.key === 'Escape') { ev.preventDefault(); done(false); }
    ev.stopPropagation();
  });
  // blur = 取消（不提交）。用延时让 Escape 的显式取消先落
  inp.addEventListener('blur', () => timeout(() => done(false), 0));
}

// 工具自绘确认框（替代 Windows 原生 confirm——白底弹窗与工具风格严重不搭）
function _pwConfirm(msg) {
  return new Promise((resolve) => {
    let m = document.getElementById('pwConfirmModal');
    if (!m) {
      m = document.createElement('div');
      m.className = 'modal';
      m.id = 'pwConfirmModal';
      m.style.zIndex = '10080';
      m.innerHTML = `
        <div class="box" style="max-width:380px;">
          <div class="head"><strong>确认</strong>
            <div class="head-actions"><button class="btn ghost icon-btn" data-pwc-close>✕</button></div>
          </div>
          <div style="padding:18px 20px;">
            <div id="pwConfirmMsg" style="color:var(--muted);font-size:12px;line-height:1.6;margin-bottom:16px;word-break:break-all;"></div>
            <div style="display:flex;gap:10px;justify-content:flex-end;">
              <button class="btn ghost" data-pwc-no>取消</button>
              <button class="btn primary" data-pwc-yes>确定</button>
            </div>
          </div>
        </div>`;
      document.body.appendChild(m);
    }
    const done = (v) => {
      m.classList.remove('show');
      m._resolve = null;
      resolve(v);
    };
    m._resolve = done;
    m.querySelector('#pwConfirmMsg').textContent = msg;
    m.querySelector('[data-pwc-yes]').onclick = () => done(true);
    m.querySelector('[data-pwc-no]').onclick = () => done(false);
    m.querySelector('[data-pwc-close]').onclick = () => done(false);
    m.classList.add('show');
  });
}

// ---- 当前站点密码菜单（壳形态）：填充 / 显示 / 删除 ----
// 只列当前页 origin 的条目；没有条目时提示登录保存。
function _pwSiteMenu() {
  const old = document.getElementById('webPwSiteMenu');
  if (old) { old.remove(); return; }
  const c = (typeof _webCur === 'function') ? _webCur() : null;
  const wrap = c && c.wrap;
  const wv = wrap && wrap.querySelector('.web-host webview');
  const btn = wrap && wrap.querySelector('[data-web="pw"]');
  if (!wv || !btn) return;
  let origin = '';
  let host = '';
  try {
    const u = new URL(wv.getURL());
    if (u.protocol === 'http:' || u.protocol === 'https:') {
      origin = u.origin;
      host = u.host;
    }
  } catch (_) {}
  if (!origin) return;
  const menu = document.createElement('div');
  menu.id = 'webPwSiteMenu';
  menu.className = 'web-fav-menu';
  menu.innerHTML = '<div class="web-fav-title">此站密码 · 读取中…</div>';
  document.body.appendChild(menu);
  const pos = () => {
    // 旧语义保留：默认下方；下方放不下就翻到上方（钳顶），两边都放不下时以上方为准
    const r = btn.getBoundingClientRect();
    menu.style.right = Math.max(8, window.innerWidth - r.right - 4) + 'px';
    menu.style.top = (r.bottom + 6) + 'px';
    const h = menu.offsetHeight;
    if (r.bottom + 6 + h > window.innerHeight - 8) {
      menu.style.top = Math.max(8, r.top - h - 6) + 'px';
    }
  };
  pos();
  const close = () => {
    try { menu.remove(); } catch (_) {}
    document.removeEventListener('click', onDoc, true);
  };
  const onDoc = (ev) => {
    if (!menu.contains(ev.target) && !btn.contains(ev.target)) close();
  };
  // 点外部关闭：必须注册（少了它菜单点外面关不掉，removeEventListener 也成空操作）
  timeout(() => document.addEventListener('click', onDoc, true), 0);
  let items = [];
  const render = () => {
    let html = '<div class="web-fav-title">此站密码 · ' + esc(host) + '</div>';
    if (!items.length) {
      html += '<div class="web-fav-empty">此站还没有保存密码——登录时会提示保存</div>';
    } else {
      html += items.map((it, i) => {
        const user = it.user ? esc(it.user) : '（无用户名）';
        return '<div class="web-fav-item" data-si="' + i + '">' +
          '<span class="web-fav-name">' + user + '</span>' +
          '<span class="web-fav-x" data-sv="' + i + '" title="显示密码">' + ICO16.eye + '</span>' +
          '<span class="web-fav-x" data-sd="' + i + '" title="删除">✕</span></div>';
      }).join('');
    }
    menu.innerHTML = html;
    pos();
  };
  const onList = (j) => {
    if (!j || !j.ok) {
      menu.innerHTML = '<div class="web-fav-title">此站密码</div>' +
        '<div class="web-fav-empty">读取失败：' + esc((j && j.err) || '未知') + '</div>';
      pos();
      return;
    }
    items = j.items || [];
    render();
  };
  shell.pwSiteList(origin).then(onList).catch(() => {
    menu.innerHTML = '<div class="web-fav-title">此站密码</div>' +
      '<div class="web-fav-empty">读取失败</div>';
    pos();
  });
  // 列表是异步回来的：点击回调必须读闭包里的当前 items（经 getItems/setItems），
  // 不能在绑定时按值拷走当时的空数组
  menu.onclick = (e) => _pwSiteClick(e, {
    menu, render, close, origin, host, wv,
    getItems: () => items,
    setItems: (v) => { items = v; },
  });
}

function _pwSiteClick(e, ctx) {
  const { close, origin, host, wv } = ctx;
  const del = e.target.closest('[data-sd]');
  if (del) {
    e.stopPropagation();
    const it = ctx.getItems()[+del.dataset.sd];
    if (!it) return;
    _pwConfirm('删除 ' + host + ' 的这条已存密码？').then((yes) => {
      if (!yes) return;
      shell.pwSiteDelete(origin, it.user).then((r) => {
        if (r && r.ok) {
          ctx.setItems(ctx.getItems().filter((x) => x !== it));
          ctx.render();
          showBanner('已删除密码', 1800);
        } else showBanner('删除失败：' + ((r && r.err) || '未知'), 2600, true);
      });
    });
    return;
  }
  const show = e.target.closest('[data-sv]');
  if (show) {
    e.stopPropagation();
    const it = ctx.getItems()[+show.dataset.sv];
    if (!it) return;
    const row = show.closest('.web-fav-item');
    const nm = row && row.querySelector('.web-fav-name');
    if (!nm) return;
    if (nm.dataset.shown) {
      nm.textContent = it.user || '（无用户名）';
      delete nm.dataset.shown;
      return;
    }
    shell.pwSiteReveal(origin, it.user).then((r) => {
      if (r && r.ok) {
        nm.dataset.shown = '1';
        nm.textContent = (it.user || '（无用户名）') + ' | ' + (r.pw || '(空)');
      } else showBanner('读取失败：' + ((r && r.err) || '未知'), 2600, true);
    });
    return;
  }
  const row = e.target.closest('[data-si]');
  if (!row) return;
  e.stopPropagation();
  const it = ctx.getItems()[+row.dataset.si];
  if (!it) return;
  let wcId = 0;
  try { wcId = wv.getWebContentsId(); } catch (_) {}
  if (!wcId) { showBanner('页面不可用', 2000, true); return; }
  shell.pwSiteFill({ wcId, origin, user: it.user }).then((r) => {
    if (r && r.ok) {
      close();
      showBanner('已填充密码', 1800);
    } else showBanner('填充失败：' + ((r && r.err) || '未知'), 2600, true);
  });
}

// ---- 密码保存提示（壳形态）：登录提交后主进程推送 onPwSavePrompt（只含 origin/user，
// 不含密码）；用户点「保存」才落盘。多提示覆盖时先作废旧 pending，避免主进程堆一串等确认的明文。
let _pwPromptEl = null;
let _pwPromptTimer = null;
let _pwPromptId = 0;

function _pwPromptHide() {
  if (_pwPromptTimer) { clearTimeout(_pwPromptTimer); _pwPromptTimer = null; }
  if (_pwPromptEl) {
    try { _pwPromptEl.remove(); } catch (_) {}
    _pwPromptEl = null;
  }
}

function _pwPromptShow(info) {
  if (!info || !info.id) return;
  if (_pwPromptId && shell.raw && shell.has('pwDiscard')) {
    try { shell.pwDiscard(_pwPromptId); } catch (_) {}
  }
  _pwPromptHide();
  const el = document.createElement('div');
  el.className = 'pw-save-toast';
  const who = (info.origin || '') + (info.user ? ' · ' + info.user : '');
  el.innerHTML =
    '<div class="pw-save-title">保存登录密码？</div>' +
    '<div class="pw-save-site">' + esc(who) + '</div>' +
    '<div class="pw-save-acts">' +
    '<button class="btn ghost" data-pw-no>不保存</button>' +
    '<button class="btn primary" data-pw-yes>保存</button></div>';
  document.body.appendChild(el);
  _pwPromptEl = el;
  _pwPromptId = info.id;
  _pwPromptTimer = timeout(_pwPromptHide, 60000);
  const yes = el.querySelector('[data-pw-yes]');
  const no = el.querySelector('[data-pw-no]');
  yes.onclick = () => {
    yes.disabled = true; no.disabled = true;
    Promise.resolve(shell.pwSave(info.id)).then(j => {
      _pwPromptHide();
      _pwPromptId = 0;
      if (j && j.ok) showBanner('密码已保存', 2200);
      else showBanner('保存失败：' + ((j && j.err) || '未知错误'), 3200, true);
    }).catch(() => {
      _pwPromptHide();
      _pwPromptId = 0;
      showBanner('保存失败', 2600, true);
    });
  };
  no.onclick = () => {
    try { shell.pwDiscard(info.id); } catch (_) {}
    _pwPromptHide();
    _pwPromptId = 0;
  };
}

if (_shellOn() && shell.raw && shell.has('onPwSavePrompt')) {
  shell.onPwSavePrompt(_pwPromptShow);
}

// ---- 选择式填充弹层（工具内置存储；Edge 风格）----
let _pwSugEl = null;
let _pwSugId = 0;
let _pwSugTimer = null;
let _pwSugItems = null;
let _pwSugDocDown = null;
let _pwSugDocKey = null;

function _pwSugActiveWebview() {
  const c = (typeof _webCur === 'function') ? _webCur() : null;
  let wv = c && c.wrap ? c.wrap.querySelector('.web-host webview') : null;
  if (!wv) {
    const wraps = [...document.querySelectorAll('.term-area')]
      .filter((w) => w.style.display !== 'none');
    for (const w of wraps) {
      const x = w.querySelector('.web-host webview');
      if (x) { wv = x; break; }
    }
  }
  return wv;
}

function _pwSugHide(close) {
  if (_pwSugTimer) { clearTimeout(_pwSugTimer); _pwSugTimer = null; }
  if (_pwSugDocDown) {
    document.removeEventListener('mousedown', _pwSugDocDown, true);
    _pwSugDocDown = null;
  }
  if (_pwSugDocKey) {
    document.removeEventListener('keydown', _pwSugDocKey, true);
    _pwSugDocKey = null;
  }
  if (_pwSugEl) { try { _pwSugEl.remove(); } catch (_) {} _pwSugEl = null; }
  const oldId = _pwSugId;
  _pwSugId = 0;
  _pwSugItems = null;
  if (close && oldId && shell.raw && shell.has('pwSuggestClose')) {
    try { shell.pwSuggestClose(oldId); } catch (_) {}
  }
}

function _pwSugShow(info) {
  if (!info || !info.id || !Array.isArray(info.items) || !info.items.length) return;
  _pwSugHide(false);   // 主进程已作废旧候选
  const wv = _pwSugActiveWebview();
  if (!wv) return;
  const wr = wv.getBoundingClientRect();
  const el = document.createElement('div');
  el.className = 'pw-suggest';
  let html = '<div class="pw-suggest-title">选择已保存的密码</div>';
  html += info.items.map((it, i) => {
    const user = it.user ? it.user : '（无用户名）';
    return '<button type="button" class="pw-suggest-item" data-pi="' + i + '">' +
      '<span class="pw-suggest-user">' + esc(user) + '</span></button>';
  }).join('');
  el.innerHTML = html;
  document.body.appendChild(el);
  const p = sugPos(wr, info.rect || {}, el.offsetWidth, el.offsetHeight,
    window.innerWidth, window.innerHeight);
  el.style.left = p.left + 'px';
  el.style.top = p.top + 'px';

  _pwSugEl = el;
  _pwSugId = info.id;
  _pwSugItems = info.items.slice();
  _pwSugTimer = timeout(() => _pwSugHide(true), 20000);
  _pwSugDocDown = (ev) => {
    if (_pwSugEl && !_pwSugEl.contains(ev.target)) _pwSugHide(true);
  };
  _pwSugDocKey = (ev) => {
    if (ev.key === 'Escape') _pwSugHide(true);
  };
  document.addEventListener('mousedown', _pwSugDocDown, true);
  document.addEventListener('keydown', _pwSugDocKey, true);

  let done = false;
  const choose = (i) => {
    if (done) return;
    done = true;
    const sid = _pwSugId;
    _pwSugHide(false);
    Promise.resolve(shell.pwFill(sid, i)).then(j => {
      if (!j || !j.ok) {
        showBanner('填充失败：' + ((j && j.err) || '未知错误'), 3200, true);
      }
    }).catch(() => showBanner('填充失败', 2600, true));
  };
  el.querySelectorAll('[data-pi]').forEach((b) => {
    b.addEventListener('mousedown', (e) => { e.preventDefault(); choose(+b.dataset.pi); });
    b.addEventListener('click', (e) => { e.preventDefault(); choose(+b.dataset.pi); });
  });
}

// 候选弹层订阅（内部存储，无建库/主密码/管理面板）
if (_shellOn() && shell.raw && shell.has('onPwSuggest')) {
  shell.onPwSuggest(_pwSugShow);
}
if (_shellOn() && shell.raw && shell.has('onPwSuggestHide')) {
  shell.onPwSuggestHide((info) => {
    // 只关当前这条：旧候选的迟到 hide 不能关掉新弹层
    if (!info || !info.id || info.id === _pwSugId) _pwSugHide(false);
  });
}

// ---- 收藏菜单 ----
function _webFavMenu(anchor) {
  const old = document.getElementById('webFavMenu');
  if (old) { old.remove(); return; }
  // 同密码菜单——首帧前先同步收掉原生控件，否则菜单被 HWND 盖住
  if (typeof webApi.__webHideCtlNow === 'function') webApi.__webHideCtlNow();
  const favs = _webFavs();
  const wc = _webCur();
  const cur = (wc && wc._nav.stack[wc._nav.idx]) || '';
  const list = document.createElement('div');
  list.id = 'webFavMenu';
  list.className = 'web-fav-menu';
  let html = '<div class="web-fav-title">收藏夹</div>';
  if (wc && wc._nav.idx >= 0 && wc._nav.stack[wc._nav.idx]) {
    html += `<div class="web-fav-cur" data-fav-resume>${ICO16.restore} 恢复上次网页（${esc(webShortUrl(wc._nav.stack[wc._nav.idx]))}）</div>`;
  }
  if (cur && wc) {   // cur 判空——按单例常量取的话恒空，入口永不渲染
    const starred = favs.some(f => f.url === cur);
    html += `<div class="web-fav-cur" data-fav-act="${starred ? 'unstar' : 'star'}">`
      + (starred
        ? ICO16.star + ' 取消收藏当前网页'
        : '<span style="opacity:0.45">' + ICO16.star + '</span> 收藏当前网页') + '</div>';
  }
  html += favs.map((f, i) =>
    `<div class="web-fav-item" data-fav-i="${i}" title="${esc(f.url + (f.note ? ' · 备注：' + f.note : ''))}">`
    + `<span class="web-fav-name">${esc(favLabel(f))}</span>`
    + `<span class="web-fav-x" data-fav-edit="${i}" title="编辑备注">${ICO16.pencil}</span>`
    + `<span class="web-fav-x" data-fav-del="${i}" title="删除">✕</span></div>`).join('');
  if (!favs.length) html += '<div class="web-fav-empty">还没有收藏——网页 tab 里点收藏按钮，或地址栏打开后收藏</div>';
  list.innerHTML = html;
  document.body.appendChild(list);
  const r = anchor.getBoundingClientRect();
  list.style.right = Math.max(8, window.innerWidth - r.right - 4) + 'px';
  // 上方放不下（菜单高于锚点上沿距离）时改锚点下方开，且钳到视口
  const topUp = r.top - list.offsetHeight - 6;
  list.style.top = (topUp >= 8 ? topUp : Math.min(r.bottom + 6,
    Math.max(8, window.innerHeight - list.offsetHeight - 8))) + 'px';
  const close = (ev) => {
    // ★ 按钮内嵌 SVG 后点击 target 是 svg/path 而非按钮本身，用 contains 判定
    if (!list.contains(ev.target) && !(anchor && anchor.contains(ev.target))) {
      list.remove();
      document.removeEventListener('click', close, true);
    }
  };
  timeout(() => document.addEventListener('click', close, true), 0);
  list.addEventListener('click', (e) => _webFavClick(e, list, anchor, cur));
}

function _webFavClick(e, list, anchor, cur) {
  const del = e.target.closest('[data-fav-del]');
  if (del) {
    e.stopPropagation();
    const favs2 = _webFavs();
    favs2.splice(+del.dataset.favDel, 1);
    _webFavsSave(favs2);
    list.remove();
    _webFavMenu(anchor);
    // 删除的收藏可能正被任意后台网页 tab 持有——逐个同步星标态
    for (const pid in connections) {
      const cw = connections[pid];
      if (cw && cw.meta && cw.meta.kind === 'web') _webSyncUI(cw);
    }
    return;
  }
  if (e.target.closest('[data-fav-resume]')) {
    e.stopPropagation();
    buildWebPanelTab();
    list.remove();
    return;
  }
  const act = e.target.closest('[data-fav-act]');
  if (act) {
    e.stopPropagation();
    if (cur) _webAct('star');   // toggle：已收藏→取消，未收藏→收藏
    list.remove();
    return;
  }
  // 备注编辑：铅笔按钮进入行内编辑（输入框+对勾），对勾/Enter 保存
  const okBtn = e.target.closest('[data-fav-note-ok]');
  if (okBtn) {
    e.stopPropagation();
    const row = okBtn.closest('[data-fav-i]');
    const inp = row && row.querySelector('.web-fav-note-inp');
    if (inp) _webFavSaveNote(list, anchor, +row.dataset.favI, inp.value);
    return;
  }
  const edBtn = e.target.closest('[data-fav-edit]');
  if (edBtn) {
    e.stopPropagation();
    _webFavEnterEdit(list, anchor, +edBtn.dataset.favEdit);
    return;
  }
  const item = e.target.closest('[data-fav-i]');
  if (item) {
    if (item.dataset.favEditing) return;   // 编辑态：行内点击不触发打开
    const f = _webFavs()[+item.dataset.favI];
    // 消费端 scheme 白名单——历史/种子回填的 file:// 收藏点击即拦
    if (f && /^https?:\/\//i.test(f.url)) buildWebPanelTab(f.url, { newTab: true });
    else if (f) showBanner('该收藏协议不允许在内嵌浏览器打开', 2500, true);
    list.remove();
  }
}

// 备注编辑：行内编辑态（Enter/对勾 保存、Esc 关闭菜单）
function _webFavEnterEdit(list, anchor, idx) {
  const row = list.querySelector(`[data-fav-i="${idx}"]`);
  const f = _webFavs()[idx];
  if (!row || !f) return;
  row.dataset.favEditing = '1';
  const name = row.querySelector('.web-fav-name');
  row.querySelectorAll('.web-fav-x').forEach(x => { x.style.display = 'none'; });
  name.innerHTML = `<input class="web-fav-note-inp" maxlength="${NOTE_MAX}" placeholder="备注（留空清除）" value="${esc(f.note || '')}">`
    + `<span class="web-fav-x" data-fav-note-ok="${idx}" title="保存">${ICO16.check}</span>`;
  const inp = name.querySelector('input');
  if (inp) {
    inp.focus();
    inp.select();
    inp.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault(); ev.stopPropagation();
        _webFavSaveNote(list, anchor, idx, inp.value);
      } else if (ev.key === 'Escape') {
        ev.preventDefault(); ev.stopPropagation();
        list.remove();   // 取消编辑并关菜单（旧行为：Esc 关掉不重开）
      }
    });
  }
}
function _webFavSaveNote(list, anchor, idx, val) {
  const favs = _webFavs();
  if (applyNote(favs, idx, val)) _webFavsSave(favs);
  list.remove();
  _webFavMenu(anchor);
}


function _webCur() {
  // 当前激活的网页 tab（无激活时回落第一个网页 tab）
  const a = connections[_webActivePid];
  if (a && a.meta && a.meta.kind === 'web') return a;
  for (const p in connections) {
    const c = connections[p];
    if (c && c.meta && c.meta.kind === 'web') return c;
  }
  return null;
}

// 建网页 tab（新 tab 时由这里建 tab 条、wrap、conn，并把面板结构交给 React 挂载）
function buildWebPanelTab(url, opts) {
  // 非主 UI 客户端禁止开网页 tab（心跳仲裁见文件头）
  if (!__webUiIsOwner()) {
    showBanner('网页 tab 仅限主窗口使用（检测到第二个 UI 客户端）', 4000, true);
    return null;
  }
  const newTab = !!(opts && opts.newTab);
  // 无 newTab 且已有网页 tab：聚焦 + 当前 tab 导航（顶栏输入语义）。取当前激活 tab
  //（无激活回落第一个），别取「第一个创建的」——用户停在 web:2 时顶栏回车会被拽到 web:1
  const cur = _webCur();
  let pid = cur ? cur.portId : null;
  if (pid && !newTab) {
    switchTab(pid);
    if (url) _webNavigate(url);
    return connections[pid];
  }
  // 多开：tab id 加页面纪元——刷新后 _webSeq 归零也不再与后端幸存控件撞名
  const portId = 'web:' + _webPageEpoch + ':' + (++_webSeq);
  const ctlId = 'web-' + _webPageEpoch + '-' + _webSeq;
  const tab = document.createElement('div');
  tab.className = 'tab';
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico">${ICO16.link}</span>` +
    `<span class="label">网页</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => {
    // 关闭钮是 ICO16 图标（内嵌 SVG）——点击 target 是 svg/path 而非 .close 本身，
    // 用 closest 沿树上溯，文本字形与内嵌 SVG 双兼容
    if (e.target.closest('.close')) { e.stopPropagation(); tabClose(portId); return; }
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
  termArea.appendChild(wrap);
  const conn = { portId, meta: { kind: 'web', label: '网页' }, tab, wrap,
                  _nav: mkNav(), _ui: mkUi(), _tabId: ctlId };
  conn._webStore = createStore(_webSnap(conn));
  connections[portId] = conn;

  // React 渲染面板结构（flushSync：同步提交 DOM，createRoot 默认异步调度会让
  // 紧跟其后的 DOM 查询拿到 null）
  if (webApi.mountPane) conn._webRoot = webApi.mountPane(conn);
  // 壳形态：webview 是命令式元素（display 不能 block、src 必须 setAttribute——实测约束），
  // 不交给 React——挂到 .web-host 里
  if (_shellOn()) {
    const host = wrap.querySelector('.web-host');
    if (host) {
      const wv = document.createElement('webview');
      wv.setAttribute('partition', 'persist:webtabs');
      // allowpopups 必须存在（空值即可）：它是 window.open 请求能到达主进程 handler 的开关——
      // 删掉它=请求整条断路（target=_blank 点了没反应）。真正的闸门=主进程 web-contents-created
      // 的 deny；布尔属性值写什么都是 true，故只写空值（元素级 handler 在 webview 上不存在）
      wv.setAttribute('allowpopups', '');
      // ⚠ 不能写 display:block：Electron 45.4.1 实测（44.11.5 同样）guest 视口高度会钉死
      // 在 150——宽度仍跟随元素，现象=页面只画顶上一条。display 缺省/inline-flex/flex 均正常。
      wv.style.cssText = 'border:0;display:flex;background:var(--bg-deep,#14161c)';
      host.appendChild(wv);
    }
  }

  _webCtlSetup(conn);                      // 控件创建 + 布局跟随
  _webBindPane(conn);
  switchTab(portId);
  refreshSidebar();
  if (url) {
    _webNavigate(url);
  } else if (_webSavedNav && _webSavedNav.idx >= 0 && _webSavedNav.stack[_webSavedNav.idx]) {
    // 会话恢复（一次性消费）：无显式 URL 的首开回到上次页。恢复目标=stack[idx]（用户上次
    // 实际所在，可能停在后退中途）而非栈顶
    conn._nav = _webSavedNav;
    _webSavedNav = null;
    const _k = conn._nav.idx;
    // _webNavigate 会再 push（不退位的话恢复后首次后退成空转）——idx 先退一位，push 后恰好回到 _k
    conn._nav.idx = _k - 1;
    _webNavigate(conn._nav.stack[_k], conn);
  }
  return conn;
}

// wrap 上的事件接线：地址栏回车、工具栏按钮、错误层按钮、阅读态缩放（wheel/键盘）
function _webBindPane(conn) {
  const wrap = conn.wrap;
  const urlInput = wrap.querySelector('[data-web-input]');
  if (urlInput) urlInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      _webSubmitUrl(urlInput.value, e.ctrlKey, conn);
    }
  });
  const errLayer = wrap.querySelector('[data-web-err]');
  if (errLayer) {
    errLayer.addEventListener('click', (e) => {
      const b = e.target.closest('[data-web-err]');
      if (!b || b === errLayer) return;
      const act = b.dataset.webErr;
      errLayer.style.display = 'none';
      if (act === 'read') _webAct('read', wrap);
      // dismiss：继续等待（层收起，加载继续）
    });
  }
  // 站点缩放记忆：DOM 事件不冒泡出网页视图控件——此监听只在**阅读态**（reader div 在上层）
  // 可达。按 host 记忆，Ctrl+0 复位
  const body = wrap.querySelector('[data-web-body]');
  if (body) body.addEventListener('wheel', (e) => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    const c2 = connections[wrap.dataset.portId] || _webCur();   // 事件属于本 wrap
    const url = (c2 && c2._nav.stack[c2._nav.idx]) || '';
    let z = (c2 && c2._ui && c2._ui.zoom) || 1;
    z = clampZoom(z * (e.deltaY < 0 ? 1.1 : 0.9));
    _webApplyZoom(z, webHostOf(url), c2);
  }, { passive: false });
  wrap.addEventListener('keydown', (e) => {
    if (e.ctrlKey && (e.key === '0' || e.key === 'Num0')) {
      e.preventDefault();
      const cz = connections[wrap.dataset.portId] || _webCur();
      const url = (cz && cz._nav.stack[cz._nav.idx]) || '';
      _webApplyZoom(1, webHostOf(url), cz);
    }
  });
}

// 地址栏/顶栏输入提交：返回是否提交了（非法协议给可见反馈）
function _webSubmitUrl(raw, ctrl, conn) {
  const u = webNormUrl(raw);
  if (!u) {
    // 非空输入被拦成 ''（file:/javascript: 等）= 非法协议，给可见反馈；真空输入静默
    if (String(raw || '').trim()) showBanner('该协议不允许在内嵌浏览器打开', 2500, true);
    return false;
  }
  if (ctrl) buildWebPanelTab(u, { newTab: true });
  else _webNavigate(u, conn);
  return true;
}

// 关 tab 时卸载 React 根（控制器拆 DOM 之前 runTabDisposed 里通知）
addTabDisposed((conn) => {
  if (conn && conn._webRoot) {
    try { conn._webRoot.unmount(); } catch (_) {}
    conn._webRoot = null;
  }
});

export {
  __webTabUrl, __webTabHist, __webTabTitle, __webTabLoad, __webTabShot, __webTabNew,
  __newWindow, __webTabDead, buildWebPanelTab, _webAct, _webCur, _webReaderToggle,
  _webReaderReq, _webNavigate, _webCtl, _webReconcileVis, _webCtlVisible, _webBindPane,
  _webSubmitUrl, _webSnap, _webFavs, _webFavsSave, _webSessionSave, _pwSiteMenu,
  _webReconcileVis as __webReconcileVis,
};
