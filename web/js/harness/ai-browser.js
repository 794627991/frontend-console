// AI 浏览器（用户需求：AI 用 CDP 操作网页时，页面显示在 AI 会话右侧
// 分屏，用户看着 AI 操作——而不是无头模式看不见、或 AI 直接操作工具界面）。
// 用户拍板四项：会话右侧分屏 / devtools_* 默认目标=AI 浏览器（显式 target=app
// 才操作工具界面）/ 光标+点击涟漪+状态条 / AI 操作时自动展开，收起后仍可后台
// 运行和截图。形态参考 ZCode Browser Use（内嵌 <webview> + 右侧分屏）。
//
// 形态：分屏里的「AI 浏览器」伪 tab 只是一块**占位框**；真正的 <webview> 常驻在
// 一个挂在主区域（.main）里的固定定位「舞台」上。展开时舞台对齐占位框；收起（窗格
// 关 / 切到别的分屏 tab / harness tab 不激活）时舞台转后台态——近乎透明、固定
// 1280×800、不吃鼠标。为什么不把 webview 直接放分屏里：
//   ① webview 节点在 DOM 里一搬家，guest 就销毁重建（页面状态全丢）；
//   ② 窗格 display:none / harness wrap 隐藏时 guest 不可见，实测这种状态下
//      Page.captureScreenshot 挂死不返回；近乎透明的后台态截图正常（ZCode 同款手法）。
// 为什么挂主区域而不是 body（用户实锤「点开的看图，被 AI 浏览器挡住了」）
// 见 _stageHost。
//
// 数据流（对端：后端 src/harness/ai_browser.py、壳 electron/main.js 的 AI 浏览器段）：
//   后端 ─ui_action: ai_browser_open→ open(sid)：切到 AI 会话页、展开分屏、建舞台；
//     帧上带发起会话的会话号——发起的不是当前会话（并行会话、团队成员的 AI 在用浏览器）
//     时只建后台态的舞台，不切页、不在别人的分屏里展开（用户实测「并行会话开起AI浏览器，
//     在本会话弹出来了」）；认不出是谁发起的（帧不带会话号）照旧；
//   切回这个会话 → subpane._subRestoreForSession 按登记调 restore()：重建面板（切会话
//   时被清场清掉的那块占位框），舞台还在就对齐回去；
//   webview dom-ready → fcShell.aiBrowserAttach(wcId) → 壳取 CDP targetId 报后端登记；
//   后端每步操作 ─ui_action: ai_browser_op→ op()：光标 / 涟漪 / 状态条。
// 用户可随时接管：舞台前台态就是普通网页视图，不加输入锁（与 ZCode 一致）。
//
// 实现要点（在相应位置有标注）：
//   · open() 不在这里记「切回来要不要恢复侧边」——那看切走那一刻窗格开没开
//     （subpane 的 side-memo），用户关闭意图仍然优先；
//   · op() 到达时舞台不在就先 open()（展开请求可能丢在 SSE 断线期间）；
//   · 拖分屏分隔条期间舞台不吃鼠标（guest 内的事件不冒泡到主窗口文档）；
//   · 转后台态时让网页视图失焦；网页渲染进程崩溃时自动重载并回到「未连接」；
//   · 后台态下长时间没有 AI 操作就拆掉舞台（释放网页渲染进程）。

import { shell } from '../core/shell.js';
import { ICO16 } from '../core/icons.js';
import { onUiAction } from '../core/sense.js';
import { _HG } from './base.js';
import { _sub, _subActivate, _subShow, _subTabsPaint, _subPseudoOnRebuild } from './subpane.js';
import { buildClaudeHarnessTab } from './main.js';
const AIBR_TID = '__aibr__';
// 与 electron/main.js（AIBR_PARTITION）、src/harness/ai_browser.py（PARTITION）三处对齐
const AIBR_PARTITION = 'persist:fc-ai-browser';
const AIBR_IDLE = '等待 AI 操作';
const AIBR_IDLE_MS = 5000;      // 这么久没有新操作：状态条回空闲、光标淡出
// 后台态下这么久没有 AI 操作就拆舞台：网页渲染进程常驻不便宜（页面里的视频、
// 音频、定时器都会继续跑），而用户既没在看、AI 也没在用。前台态（用户正看着）
// 不拆。数值在本模块导出的 AI_BR.reapMs 上，隔离验证时可调小
const AIBR_REAP_MS = 10 * 60 * 1000;
// 视口预设与显示缩放（用户需求：「zcode 的 AI 浏览器是自动缩放的，但是
// 我们的 AI 浏览器是整个铺开了」；用户定：默认 1280×720，缩放有「适应窗口 / 平铺 /
// 百分比」，地址栏下加「预设」「缩放」两个下拉，选择会记住）。
//
// 对齐的是 ZCode 的 Browser Viewport，它有两套口径：AI 打开的页面固定 1280×720 +
// 适应窗口（不可调）；用户手动打开的页面默认「桌面 1440×900」+ 适应窗口，工具栏可改
// 预设 / 宽高 / 缩放并记住。共同点是**视口固定、整体缩放**。两套的模式：
//   · 平铺（fill）  —— 网页视图 = 占位框，1:1；
//   · 适应窗口（fit）—— 视口固定为预设尺寸，缩到刚好放进占位框（四周留 AIBR_PAD，
//                       只缩不放），居中；
//   · 百分比        —— 视口固定为预设尺寸，按固定倍数显示（超出占位框时贴左上角，
//                       多出来的部分被舞台裁掉），放得下时居中。
//
// 缩放的做法是给 <webview> 加 CSS transform: translate(dx,dy) scale(k)。隔离的
// Electron 上实测三件事都成立：网页的视口 = webview 的布局尺寸
// （不随缩放变）；缩放后截图完整清晰（按缩放后的尺寸重绘，不是把位图缩小）；在缩小
// 后的视图上点击，网页收到的坐标是逆变换后的原坐标（点 (94,70) → 收到 (200,150)）。
// 后端的 CDP 操作用的是网页视口坐标，与显示缩放无关——不用改。
const AIBR_PRESETS = [
  { w: 1280, h: 720, name: '桌面' },
  { w: 390, h: 844, name: '手机' },
  { w: 834, h: 1112, name: '平板' },
  { w: 1440, h: 900, name: '大桌面' },
  { w: 1920, h: 1080, name: '宽屏' },
];
const AIBR_ZOOMS = [50, 75, 100, 125, 150, 200];     // 百分比档位
const AIBR_PAD = 16;        // 适应窗口时视口框四周的留白（ZCode 同款）
const AIBR_VIEW_MIN = 0.05; // 缩放系数下限：占位框极窄时也别缩成 0
// 偏好的合法范围（与后端 _aibr_view_ok、ZCode 的 BROWSER_VIEWPORT_LIMITS 一致）
const AIBR_VIEW_LIMITS = { min: 320, max: 3840, zoomMin: 50, zoomMax: 300 };
const AIBR_VIEW_DEFAULT = { mode: 'fit', w: 1280, h: 720 };

const _S = {
  pane: null, slot: null, stage: null, wv: null, fx: null, cursor: null,
  urlEl: null, badgeEl: null, statusEl: null, busyT: 0, reapT: 0,
  front: false, attached: false, attBusy: false, crashed: false,
  ro: null, roObs: null, queued: false, scale: 1,
  // 视口预设 + 缩放方式：{mode: 'fit' | 'fill' | 百分比数字, w, h}
  view: { ...AIBR_VIEW_DEFAULT }, viewLoaded: false, presetEl: null, zoomEl: null,
  // 下拉选项是静态的，只建一次：每次 AI 操作重建会打断用户正在操作的原生下拉；
  // 用户改过偏好后，迟到的 GET 响应不再覆盖（viewTouched）
  viewbarBuilt: false, viewTouched: false,
};

// 偏好的形状校验：后端回传的、要保存的都过这一道（坏值一律回默认，不写进 config）。
// 与后端 server._aibr_view_ok 同口径：百分比必须是整数——这里要是放宽了（比如收下
// 75.5），后端会拒收，用户以为记住了其实没有
function _validView(v) {
  if (!v || typeof v !== 'object') return false;
  const m = v.mode, w = v.w, h = v.h, L = AIBR_VIEW_LIMITS;
  const sizeOk = Number.isInteger(w) && Number.isInteger(h)
    && w >= L.min && w <= L.max && h >= L.min && h <= L.max;
  const modeOk = m === 'fit' || m === 'fill'
    || (Number.isInteger(m) && m >= L.zoomMin && m <= L.zoomMax);
  return sizeOk && modeOk;
}

function _ico(name) { return ICO16[name] || ''; }

// ---- 舞台：常驻的 <webview>（只建一次，不在 DOM 里搬家）----
// <aibr-stage-host>
// 舞台挂在主区域 .main 里，不挂 body（用户实锤「点开的看图，被 AI 浏览器
// 挡住了」，截图里看图层的遮罩把会话区压暗了、图片却被网页视图盖着看不见）。
// .main 是 position: relative + z-index: 1，自成层叠上下文：会话页里的一切弹层
// （看图层 .hg-lightbox 200、模态遮罩 .hg-modal-ov 40、各面板 30 起）的 z-index 都
// 只在它里面才算数。舞台挂 body 时层级 8 压着整个 .main，那些弹层写多高都翻不过来。
// 挂进 .main 之后再比：舞台 8 仍高于面板内容（harness 内不超过 6），低于一切弹层
// ——harness.css 里写的层级顺序这才真的成立。.main 没有 transform / filter，固定
// 定位仍以视口为基准，对齐占位框的算法不用改；.main 没有任何整体隐藏的路径（它
// 就是主区域），「guest 不可见时截图挂死」那条约束碰不到。找不到 .main（不正常的
// 结构）退回 body。tests/js/aibr-stage-host.test.mjs 切这一段直接测
function _stageHost() {
  return document.querySelector('.main') || document.body;
}
// </aibr-stage-host>
function _ensureStage() {
  if (_S.stage && _S.stage.isConnected) return;
  const stage = document.createElement('div');
  stage.className = 'hg-aibr-stage hg-aibr-bg';      // 生于后台态：对齐之后再转前台
  const wv = document.createElement('webview');
  wv.setAttribute('partition', AIBR_PARTITION);
  // allowpopups 必须存在（空值即可）：window.open 请求才能到主进程 handler——
  // 壳凭分区名把它改道回本视图（web-panel.js 同款注意点）
  wv.setAttribute('allowpopups', '');
  wv.setAttribute('src', 'about:blank');
  // display 不能写 block：Electron 45 实测 guest 视口高度会钉死 150（web-panel.js）
  wv.style.cssText = 'border:0;display:flex;background:var(--bg-deep,#14161c);';
  const fx = document.createElement('div');
  fx.className = 'hg-aibr-fx';
  const cursor = document.createElement('div');
  cursor.className = 'hg-aibr-cursor';
  fx.appendChild(cursor);
  stage.appendChild(wv);
  stage.appendChild(fx);
  _stageHost().appendChild(stage);
  _S.stage = stage; _S.wv = wv; _S.fx = fx; _S.cursor = cursor;
  _S.attached = false;
  _S.crashed = false;
  _wire(wv);
  // 舞台可能是回收后重建的，面板与占位框还在：把尺寸观察重新挂上，否则舞台
  // 不再跟随占位框（回收时断开了观察器，再打开时面板没重建的话，
  // 观察器也就没恢复）
  _observeSlot();
}

function _wire(wv) {
  // 取 webContentsId 必须等 dom-ready（did-attach 里取会抛错——实测）；
  // dom-ready 每次页面加载都会来，_attach 自带去重
  wv.addEventListener('dom-ready', () => {
    _S.crashed = false;        // 页面加载成功 = 上次崩溃已经救回来了：下次还能再自动重载一次
    _attach(false);
  });
  wv.addEventListener('did-navigate', (e) => _url(e.url));
  wv.addEventListener('did-navigate-in-page', (e) => _url(e.url));
  wv.addEventListener('page-title-updated', (e) => {
    if (_S.urlEl) _S.urlEl.title = e.title || '';
  });
  wv.addEventListener('did-start-loading', () => { if (_S.pane) _S.pane.classList.add('loading'); });
  wv.addEventListener('did-stop-loading', () => { if (_S.pane) _S.pane.classList.remove('loading'); });
  wv.addEventListener('did-fail-load', (e) => {
    // -3 = ABORTED（导航被打断，正常现象，不算失败）
    if (e.isMainFrame && e.errorCode !== -3) _status('加载失败：' + (e.errorDescription || ('错误 ' + e.errorCode)), false);
  });
  wv.addEventListener('render-process-gone', (e) => {
    // 网页渲染进程崩溃：壳与后端的登记指向的已是死页。回到「未连接」（下次
    // dom-ready 重新登记），自动重载一次——只一次，免得坏页面把崩溃循环下去
    _S.attached = false;
    _paintBadge();
    _status('网页视图已崩溃' + (e && e.reason ? '（' + e.reason + '）' : ''), false);
    if (_S.crashed) return;
    _S.crashed = true;
    setTimeout(() => { try { wv.reload(); } catch (_) {} }, 300);
  });
  if (shell.available && shell.has('onAiBrowserOpenUrl')) {
    shell.onAiBrowserOpenUrl((u) => { try { wv.loadURL(u); } catch (_) {} });
  }
}

async function _attach(force) {
  if (_S.attBusy || (_S.attached && !force)) return;
  if (!(shell.available && shell.has('aiBrowserAttach'))) return;
  _S.attBusy = true;
  try {
    const r = await shell.aiBrowserAttach(_S.wv.getWebContentsId());
    // 只认壳明确回的 ok：壳在后端没确认登记时也会回失败，这里不能再默认成功
    _S.attached = !!(r && r.ok === true);
    if (!_S.attached) console.warn('[ai-browser] 视图登记失败：', (r && r.err) || r);
  } catch (e) {
    _S.attached = false;
  } finally {
    _S.attBusy = false;
    _paintBadge();
  }
}

function _paintBadge() {
  if (!_S.badgeEl) return;
  _S.badgeEl.textContent = _S.attached ? 'AI 已连接' : 'AI 未连接';
  _S.badgeEl.classList.toggle('on', _S.attached);
}

function _wvUrl() {
  // getURL 与 getWebContentsId 一样：webview 必须已挂上并发出 dom-ready 才能调，
  // 舞台刚建那一刻调会抛错（端到端实锤：open() 因此中断，窗格没展开）
  try { return _S.wv ? _S.wv.getURL() : 'about:blank'; } catch (_) { return 'about:blank'; }
}

// 占位框尺寸一变（拖分隔条 / 窗格开合 / 切 tab / 窗口缩放）就重新对齐舞台。
// 面板还在、舞台却换过了（回收后重建）的情况也要能重新挂上——所以做成
// 「保证在盯着当前占位框」的幂等操作，而不是只在建面板时挂一次
function _observeSlot() {
  if (!(_S.slot && typeof ResizeObserver !== 'undefined')) return;
  if (_S.ro && _S.roObs === _S.slot) return;          // 已经在盯着它
  if (_S.ro) { try { _S.ro.disconnect(); } catch (_) {} }
  _S.ro = new ResizeObserver(_queueSync);
  _S.ro.observe(_S.slot);
  _S.roObs = _S.slot;
}

// ---- 面板：分屏里的伪 tab（占位框 + 工具栏 + 状态条）----
function _ensurePane() {
  const sub = _sub;
  const body = document.querySelector('[data-hg-subbody]');
  if (!sub || !body) return false;                  // AI 会话页不在
  const old = sub.tabs[AIBR_TID];
  if (old && old.sc && old.sc.isConnected) {
    _S.pane = old.sc;
    _S.slot = old.sc.querySelector('[data-aibr-slot]');
    _S.urlEl = old.sc.querySelector('[data-aibr-url]');
    _S.badgeEl = old.sc.querySelector('[data-aibr-badge]');
    _S.statusEl = old.sc.querySelector('[data-aibr-status]');
    _S.presetEl = old.sc.querySelector('[data-aibr-preset]');
    _S.zoomEl = old.sc.querySelector('[data-aibr-zoom]');
    _paintBadge();
    _paintViewbar();
    _loadView();
    _observeSlot();          // 面板没重建，但舞台可能被回收后换过了
    return true;
  }
  // 重建（AI 会话页重开 / 切会话清场后，面板 DOM 已被清掉；舞台不受影响）
  const sc = document.createElement('div');
  sc.className = 'hg-sub-msgs hg-aibr-pane';
  sc.dataset.tid = AIBR_TID;
  sc.innerHTML =
    '<div class="hg-aibr-bar">' +
      '<button class="hg-aibr-btn" data-aibr="back" title="后退">' + _ico('back') + '</button>' +
      '<button class="hg-aibr-btn" data-aibr="fwd" title="前进">' + _ico('forward') + '</button>' +
      '<button class="hg-aibr-btn" data-aibr="reload" title="重新加载">' + _ico('refresh') + '</button>' +
      '<span class="hg-aibr-url" data-aibr-url>about:blank</span>' +
      '<span class="hg-aibr-badge" data-aibr-badge title="前端控制台壳是否已把这个网页视图登记给后端">AI 未连接</span>' +
    '</div>' +
    // 视口预设 + 显示缩放（对齐 ZCode 的 Browser Viewport 工具栏；选项由
    // _paintViewbar 填）。单独一行：挤进地址栏会把地址压没
    '<div class="hg-aibr-viewbar">' +
      '<select class="hg-aibr-sel" data-aibr-preset title="视口尺寸：网页按这个宽高排版"></select>' +
      '<select class="hg-aibr-sel" data-aibr-zoom title="显示缩放：适应窗口（缩到刚好放进分屏）/ 平铺（跟随分屏、1:1）/ 固定百分比"></select>' +
    '</div>' +
    '<div class="hg-aibr-slot" data-aibr-slot></div>' +
    '<div class="hg-aibr-status"><span class="hg-aibr-dot"></span><span data-aibr-status>' + AIBR_IDLE + '</span></div>';
  sub.tabs[AIBR_TID] = { label: 'AI 浏览器', type: '__aibr__', desc: 'AI 正在操作的网页（可直接接管点击输入）',
    sc, run: false, err: false, replay: false, model: '', _userOpened: true };
  if (sub.order.indexOf(AIBR_TID) < 0) sub.order.push(AIBR_TID);
  body.appendChild(sc);
  // 不夺焦的 tab 必须显式隐藏（subpane._subDynEnsure 同款教训：漏设会与激活
  // tab 平分 body 高度）
  if (sub.active !== AIBR_TID) sc.style.display = 'none';
  _S.pane = sc;
  _S.slot = sc.querySelector('[data-aibr-slot]');
  _S.urlEl = sc.querySelector('[data-aibr-url]');
  _S.badgeEl = sc.querySelector('[data-aibr-badge]');
  _S.statusEl = sc.querySelector('[data-aibr-status]');
  _S.presetEl = sc.querySelector('[data-aibr-preset]');
  _S.zoomEl = sc.querySelector('[data-aibr-zoom]');
  sc.querySelector('[data-aibr="back"]').onclick = () => { try { _S.wv.goBack(); } catch (_) {} };
  sc.querySelector('[data-aibr="fwd"]').onclick = () => { try { _S.wv.goForward(); } catch (_) {} };
  sc.querySelector('[data-aibr="reload"]').onclick = () => { try { _S.wv.reload(); } catch (_) {} };
  _S.presetEl.onchange = () => {
    const m = /^(\d+)x(\d+)$/.exec(_S.presetEl.value);
    if (!m) return;
    _S.view = { ..._S.view, w: +m[1], h: +m[2] };
    _afterViewChange();
  };
  _S.zoomEl.onchange = () => {
    const z = _S.zoomEl.value;
    _S.view = { ..._S.view, mode: (z === 'fit' || z === 'fill') ? z : +z };
    _afterViewChange();
  };
  _paintBadge();
  _url(_wvUrl());
  _paintViewbar();
  _loadView();
  try { _subTabsPaint(); } catch (_) {}
  _observeSlot();
  // 面板可能被别人整个移除（用户点 tab 上的 ✕、切会话清场、被逐出）：占位框
  // 一脱离 DOM，ResizeObserver 就不再报告——舞台会以不透明、吃鼠标的前台态
  // 留在原地，盖住分屏里此刻显示的内容（端到端实锤）。所以再盯一层「分屏
  // body 的直接子节点增删」，任何变化都重新对齐一次
  if (!body._aibrMo && typeof MutationObserver !== 'undefined') {
    body._aibrMo = new MutationObserver(_queueSync);
    body._aibrMo.observe(body, { childList: true });
  }
  return true;
}

// ---- 视口预设 / 显示缩放：面板上两个下拉的绘制，与偏好的读、存 ----
function _ensureOption(sel, value, label) {
  // 后端允许的合法值（手改配置/未来档位）UI 里没有对应 option 时补一个——
  // 否则 select 的 value 置空、显示与真实缩放不一致
  try {
    if (!sel || sel.querySelector('option[value="' + String(value).replace(/"/g, '') + '"]')) return;
    const o = document.createElement('option');
    o.value = String(value);
    o.textContent = label;
    sel.insertBefore(o, sel.firstChild || null);
  } catch (_) {}
}
function _paintViewbar() {
  const v = _S.view, pe = _S.presetEl, ze = _S.zoomEl;
  // **选项内容只建一次**：AI 操作每次都会走 _ensurePane → 这里，
  // 每次重写 innerHTML 会把用户正展开的原生下拉关掉
  if (!_S.viewbarBuilt) {
    if (pe) {
      pe.innerHTML = AIBR_PRESETS.map((p) =>
        '<option value="' + p.w + 'x' + p.h + '">' + p.name + ' ' + p.w + '×' + p.h + '</option>').join('');
    }
    if (ze) {
      ze.innerHTML = '<option value="fit">适应窗口</option><option value="fill">平铺</option>' +
        AIBR_ZOOMS.map((z) => '<option value="' + z + '">' + z + '%</option>').join('');
    }
    _S.viewbarBuilt = true;
  }
  if (pe) {
    _ensureOption(pe, v.w + 'x' + v.h, v.w + '×' + v.h);
    pe.value = v.w + 'x' + v.h;
    pe.disabled = v.mode === 'fill';     // 平铺时视口跟随分屏，预设不起作用
  }
  if (ze) {
    if (typeof v.mode === 'number') _ensureOption(ze, v.mode, v.mode + '%');
    ze.value = String(v.mode);
  }
}

function _afterViewChange() {
  _S.viewTouched = true;   // 用户改过：迟到的 _loadView 响应不许覆盖
  _paintViewbar();
  _queueSync();
  _saveView();
}

// 偏好记在 config 里（/api/theme 兼职通道），跨启动跟着走。后端还没重启到带这个键的
// 版本时读不到，就用默认——不影响使用，只是这次的选择不被记住
function _loadView() {
  if (_S.viewLoaded) return;
  _S.viewLoaded = true;
  fetch('/api/theme').then((r) => r.json()).then((j) => {
    if (_S.viewTouched) return;   // 响应回来前用户已经改过：以用户为准
    const v = j && j.aibr_view;
    if (!_validView(v)) return;
    // 宽高只能是预设之一（没有手填）；不是就回到默认预设，缩放方式保留
    const known = AIBR_PRESETS.some((p) => p.w === v.w && p.h === v.h);
    _S.view = known ? { mode: v.mode, w: v.w, h: v.h } : { ...AIBR_VIEW_DEFAULT, mode: v.mode };
    _paintViewbar();
    _queueSync();
  }).catch(() => {});
}

function _saveView() {
  const v = { ..._S.view };
  if (!_validView(v)) return;
  fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ aibr_view: v }) }).catch(() => {});
}

// 这次操作是不是当前会话的 AI 发起的。帧不带会话号（后端认不出）算「是」——照旧处理。当前没有会话
// （停在欢迎页）时带会话号的都是别的会话的：欢迎页上没有「用户正在对话的 AI」，只建后台舞台、不切页
function _fromOther(sid) {
  return !!(sid && sid !== _HG.sid);
}

function open(sid) {
  if (!(shell.available && shell.has('aiBrowserAttach'))) return;   // 非壳形态
  // 上次网页视图崩溃后自动重载没能救回来（crashed 没被 dom-ready 复位）：节点还在
  // 但已是死的，_ensureStage 见节点在就不重建——先拆掉，给 AI 一个新视图
  if (_S.stage && _S.crashed) _teardownStage();
  _ensureStage();
  // 别的会话的 AI 在用浏览器：舞台建在后台态（近乎透明、不吃鼠标，操作与截图照常），不切页、
  // 不在用户正看着的那个会话的分屏里展开（用户实测「并行会话开起AI浏览器，在本会话弹出来了」）
  if (_fromOther(sid)) {
    _attach(true);                    // 后端重启过登记表时会再要一次：重新登记是幂等的
    _queueSync();
    _touchReap();
    return;
  }
  // 用户拍板：AI 一开始操作就自动展开。没停在 AI 会话页就切过去（没有就建）
  try { buildClaudeHarnessTab({}); } catch (_) {}
  // 逐步兜底：面板创建失败不能连累后面的展开与同步（调用方 sense.js 的 SSE
  // 回调有总兜底的 try/catch，这里抛出去只会被静默吞掉，什么都看不见）
  let hasPane = false;
  try { hasPane = _ensurePane(); } catch (e) { console.warn('[ai-browser] 面板创建失败', e); }
  if (!hasPane && !(_sub && _sub.tabs)) return;
  try {
    // 第二个参数（用户动作）不传：切回会话要不要恢复侧边，看的是切走那一刻窗格开
    // 没开（subpane._subReset 记，用户关闭意图仍然优先）——AI 这次展开也算
    // 开着，不必在这里记。切回来由 subpane._subRestoreForSession 按登记调 restore()
    _subShow(AIBR_TID, false);
    _sub.manual = true;      // AI 在用：回合终结不自动收起（subpane._subEnd）
    _subActivate(AIBR_TID);
  } catch (e) { console.warn('[ai-browser] 展开分屏失败', e); }
  _attach(true);                    // 后端重启过登记表时会再要一次：重新登记是幂等的
  _queueSync();
}

// 切回会话时侧边恢复（subpane._subRestoreForSession 按登记调用，用户令
// 「开着的侧边切回不消失」）。切会话的清场把分屏 DOM 整个清掉了——占位框、工具栏、
// 状态条都没了，原来的结果是切回来「AI 浏览器没了」，要等 AI 下一步操作才重建、
// 而且那一步也只建标签不展开。舞台不受清场影响（它挂在主区域上）：还在就重建面板
// 后对齐回去，网页里的状态原样；已被空闲回收（后台态下长时间没有操作）就只重建
// 面板，状态条说明等 AI 下一步操作再开。
// 返回面板现在在不在——恢复那一步据此决定能不能把窗格展开到这个标签上
function restore() {
  if (!(shell.available && shell.has('aiBrowserAttach'))) return false;   // 非壳形态
  let ok = false;
  try { ok = _ensurePane(); } catch (e) { console.warn('[ai-browser] 面板恢复失败', e); return false; }
  if (!ok) return false;
  if (_S.stage) { _attach(true); _queueSync(); }
  else _status('网页视图已被回收，AI 下次操作时重新打开', false);
  return true;
}
_subPseudoOnRebuild(AIBR_TID, restore);

// ---- 舞台对齐：前台 = 跟随占位框；后台 = 近乎透明、固定尺寸、不吃鼠标 ----
function _queueSync() {
  if (_S.queued) return;
  _S.queued = true;
  requestAnimationFrame(_sync);
}

function _sync() {
  _S.queued = false;
  const stage = _S.stage;
  if (!stage) return;
  const slot = _S.slot;
  const r = (slot && slot.isConnected) ? slot.getBoundingClientRect() : null;
  const front = !!(r && r.width > 20 && r.height > 20);
  if (front) {
    if (!_S.front) {
      stage.className = 'hg-aibr-stage hg-aibr-front';
      _S.front = true;
      _touchReap();                  // 回到前台：用户正看着，停掉回收计时
    }
    const w = Math.round(r.width), h = Math.round(r.height);
    stage.style.left = Math.round(r.left) + 'px';
    stage.style.top = Math.round(r.top) + 'px';
    stage.style.width = w + 'px';
    stage.style.height = h + 'px';
    _fit(w, h);
  } else if (_S.front) {
    stage.className = 'hg-aibr-stage hg-aibr-bg';
    stage.style.left = stage.style.top = stage.style.width = stage.style.height = '';
    if (_S.wv) {
      // **后台态视口仍必须是预设尺寸**：清回样式表的固定 1280×800 的话，
      // 「视口固定为预设」只在面板前台成立——用户选了
      // 「手机 390×844」后收起分屏，AI 的 click / screenshot 照常工作，却跑在
      // 用户从未见过的桌面布局上，再展开又变回去。后台不显示给用户、不需要缩放，
      // 只把网页视图的布局尺寸钉在预设上（fill 模式的预设同样退回 v.w/v.h）。
      const v = _S.view, ws = _S.wv.style, fs = _S.fx.style;
      ws.width = fs.width = (v.w || 1280) + 'px';
      ws.height = fs.height = (v.h || 720) + 'px';
      ws.transform = fs.transform = '';
      fs.right = fs.bottom = 'auto';
      fs.setProperty('--aibr-ik', '1');
    }
    _S.scale = 1;
    _S.front = false;
    // 网页里的输入框可能还握着键盘焦点：收起后按键不该继续打进网页
    try { _S.wv.blur(); } catch (_) {}
    // 「后台态下多久没有 AI 操作」从转后台的这一刻起算。只在状态转换时起计时、
    // 不在每次 _sync 里续命：_sync 的触发源包括全应用任意一次界面过渡，那样
    // 等于应用在用就永远不回收（实测实锤）
    _touchReap();
  }
}
// 前台态的尺寸：舞台 = 占位框（上面已对齐），网页视图 = 视口预设的尺寸 + 缩放
// （三种缩放方式的含义见 AIBR_PRESETS 上面的说明）
function _fit(w, h) {
  if (!_S.wv || !_S.fx) return;
  const v = _S.view;
  const ws = _S.wv.style, fs = _S.fx.style;
  fs.right = fs.bottom = 'auto';       // 样式表里 fx 是四边贴死；这里改成按宽高定位
  if (v.mode === 'fill') {
    // 平铺：网页视图 = 占位框，1:1
    ws.width = fs.width = w + 'px';
    ws.height = fs.height = h + 'px';
    ws.transform = fs.transform = '';
    fs.setProperty('--aibr-ik', '1');
    _S.scale = 1;
    return;
  }
  const vw = v.w, vh = v.h;
  // 适应窗口：缩到刚好放进占位框（四周留白、只缩不放）；百分比：固定倍数
  let k = v.mode === 'fit'
    ? Math.min(1, (w - AIBR_PAD * 2) / vw, (h - AIBR_PAD * 2) / vh)
    : v.mode / 100;
  if (!isFinite(k)) k = 1;
  k = Math.max(AIBR_VIEW_MIN, k);
  // 居中。显示尺寸超过占位框时（放大）改为贴左上角：放大是为了看细节，左上角是
  // 内容的起点，居中裁切会把它挤出可视区（隔离 Electron 实测：150% 下
  // 左边被裁掉 660px，页面左上角的按钮点不到）
  const dx = Math.max(0, (w - vw * k) / 2), dy = Math.max(0, (h - vh * k) / 2);
  ws.width = fs.width = vw + 'px';
  ws.height = fs.height = vh + 'px';
  const tf = 'translate(' + dx + 'px,' + dy + 'px) scale(' + k + ')';
  ws.transform = fs.transform = tf;
  // 光标 / 涟漪跟着网页层一起缩放，自身大小用倒数补回来（否则 6px 的箭头缩成 3px）
  fs.setProperty('--aibr-ik', String(1 / k));
  _S.scale = k;
}
window.addEventListener('resize', _queueSync);
// 窗口从最小化 / 被遮挡恢复可见时重新对齐：不可见期间 requestAnimationFrame
// 不执行，期间排队的对齐要靠这一下补上（可见性恢复后 rAF 也会补跑，双保险）
document.addEventListener('visibilitychange', _queueSync);
// 占位框「位置变、尺寸不变」的平移（布局过渡结束时）不算尺寸变化，
// ResizeObserver 不会报——过渡结束补一次对齐
document.addEventListener('transitionend', _queueSync, true);

// ---- 空闲回收：后台态下长时间没有 AI 操作就拆舞台 ----
// 计时只在三处重置：op()（AI 的每一步操作）、open()、以及「前台态转后台态」的
// 那一刻。别的地方不要续命（见 _sync 里的说明）
function _touchReap() {
  if (_S.reapT) { clearTimeout(_S.reapT); _S.reapT = 0; }
  if (!_S.stage || _S.front) return;         // 前台态：用户正看着，不回收
  const ms = (AI_BR && AI_BR.reapMs) || AIBR_REAP_MS;
  _S.reapT = setTimeout(_reapStage, ms);
}

function _reapStage() {
  _S.reapT = 0;
  if (!_S.stage || _S.front) return;         // 到期时用户正看着：不拆
  _teardownStage('网页视图已回收（长时间没有操作），下次操作时重新打开');
}

function _teardownStage(statusText) {
  if (_S.reapT) { clearTimeout(_S.reapT); _S.reapT = 0; }
  if (_S.ro) { try { _S.ro.disconnect(); } catch (_) {} }
  _S.ro = null;
  _S.roObs = null;
  const st = _S.stage;
  _S.stage = _S.wv = _S.fx = _S.cursor = null;
  _S.attached = false;
  _S.front = false;
  _S.scale = 1;          // 回收/崩溃重建后 state() 不再报旧缩放
  _S.viewbarBuilt = false;   // 新面板的下拉要重建选项
  if (st && st.parentNode) st.parentNode.removeChild(st);
  // guest 销毁 → 壳通知后端清登记；下次 AI 操作 open() 重建（网页回到空白页）
  _paintBadge();
  _status(statusText, false);
}

// ---- 拖分屏分隔条期间舞台不吃鼠标 ----
// guest 内的鼠标事件不冒泡到主窗口文档：鼠标一旦划进网页区域，分隔条就收不到
// mousemove / mouseup——拖拽卡在那一刻，松手也收不到。分隔条自身只有 5px 宽，
// 窗格宽度还有 .25s 过渡，从宽往窄拖时鼠标很容易跑到它前面去
document.addEventListener('mousedown', (e) => {
  if (!_S.stage || !e.target || !e.target.closest) return;
  if (e.target.closest('[data-hg-subres]')) _S.stage.classList.add('hg-aibr-drag');
}, true);
function _dragShieldOff() {
  if (_S.stage) _S.stage.classList.remove('hg-aibr-drag');
}
window.addEventListener('mouseup', _dragShieldOff, true);
window.addEventListener('blur', _dragShieldOff);

// ---- 操作指示：光标 / 点击涟漪 / 状态条 ----
function _shortUrl(u) {
  const s = String(u || '');
  const bare = s.replace(/^https?:\/\//i, '').replace(/^www\./i, '');
  return bare.length > 80 ? bare.slice(0, 80) + '…' : bare;
}

function _status(text, busy) {
  if (_S.statusEl) {
    _S.statusEl.textContent = text;
    // 新一步操作开始就把上一步的警告标记清掉，免得旧警告挂在状态条上误导用户。
    // 后端紧跟着的 _warn 会重新加上（op 里先 _status 再 _warn）。
    _S.statusEl.classList.remove('warn');
  }
  if (_S.pane) _S.pane.classList.toggle('busy', !!busy);
  if (_S.busyT) clearTimeout(_S.busyT);
  _S.busyT = 0;
  if (busy) {
    _S.busyT = setTimeout(() => {
      _S.busyT = 0;
      if (_S.statusEl) _S.statusEl.textContent = AIBR_IDLE;
      if (_S.pane) _S.pane.classList.remove('busy');
      if (_S.cursor) _S.cursor.classList.remove('on');
    }, AIBR_IDLE_MS);
  }
}

// 离屏检测的判定结果推到状态条（用户令「透明比拦截更贴近精神」）。
// 后端在 eval 成功时把警告放进 note（d.note），失败时在 errors[0] 里。
// 用户必须能在界面上看到「AI 造的东西用户看不见」，否则那道保障只是一句口号。
function _warn(text) {
  if (!_S.statusEl || !text) return;
  _S.statusEl.textContent = '离屏检测：' + text;
  _S.statusEl.classList.add('warn');
  if (_S.busyT) { clearTimeout(_S.busyT); _S.busyT = 0; }
  // 警告不自己消失：等下一步操作覆盖（_status 会清掉 warn 标记）
}

function _url(u) {
  if (_S.urlEl) {
    _S.urlEl.textContent = _shortUrl(u) || 'about:blank';
    _S.urlEl.title = u || '';
  }
}

function _ripple(x, y) {
  if (!_S.fx) return;
  const el = document.createElement('div');
  el.className = 'hg-aibr-ripple';
  el.style.left = x + 'px';
  el.style.top = y + 'px';
  _S.fx.appendChild(el);
  setTimeout(() => { if (el.parentNode) el.parentNode.removeChild(el); }, 700);
}

function op(d) {
  if (!d) return;
  // 展开请求可能丢在 SSE 断线期间：指示帧来了、舞台却不在，就自己展开
  if (!_S.stage) open(d.sid);
  if (!_S.stage) return;
  // 面板（分屏里的占位框、状态条）只建在发起的那个会话上：别的会话发起的操作，不往用户
  // 正看着的分屏里添一个「AI 浏览器」标签
  if (!_fromOther(d.sid)) {
    try { _ensurePane(); } catch (e) { console.warn('[ai-browser] 面板创建失败', e); }   // 面板可能被清场（切会话）
  }
  const x = Number(d.x), y = Number(d.y);
  if (d.x != null && d.y != null && isFinite(x) && isFinite(y)) {
    // 光标移到落点；输入事件紧跟着这条帧就发（两者之间没有固定的间隔）
    // 坐标是网页视口坐标（与 fx 层同一坐标系，缩放由 fx 的 transform 统一处理）；
    // scale(--aibr-ik) 把被 fx 缩小掉的箭头大小补回来
    _S.cursor.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(var(--aibr-ik, 1))';
    _S.cursor.classList.add('on');
    if (d.op === 'click') _ripple(x, y);
  }
  const label = d.label || '', text = d.text || '';
  let msg = '';
  if (d.op === 'navigate') {
      msg = /^(重新加载|后退|前进)$/.test(text) ? '正在' + text + '…'
        : '正在打开 ' + _shortUrl(text) + '…';
  } else if (d.op === 'click') msg = '点击 ' + label;
  else if (d.op === 'type') msg = '向 ' + label + ' 输入：' + text;
  else if (d.op === 'press') msg = '按键 ' + text;
  else if (d.op === 'eval') msg = '执行脚本：' + text;
  else if (d.op === 'screenshot') msg = '截图' + text;
  else if (d.op === 'wait') msg = '等待 ' + text;
  else if (d.op === 'console') msg = '读取控制台';
  else if (d.op === 'network') msg = '查看网络请求' + (text ? '：' + text : '');
  else if (d.op === 'snapshot') msg = '读取页面结构';
  else if (d.op === 'hover') msg = '悬停 ' + label;
  else if (d.op === 'scroll') msg = label ? '滚动到 ' + label : '滚动页面';
  else if (d.op === 'select') msg = '选择 ' + text;
  else if (d.op === 'drag') msg = '拖动元素';   // 拖动的帧只带坐标：后端没取起点的名字
  else if (d.op === 'download') msg = text;   // 下载：后端给的是整句（开始 / 完成 / 取消 / 失败）
  else if (d.op === 'script') msg = '执行脚本…';   // 脚本开头的一帧（不带内容：脚本里可能有口令）；之后每步各推各的帧
  _status(msg || '操作中…', true);
  // 后端把离屏检测的警告放在 d.note（eval 成功但元素不可见）或 d.offscreen
  // （失败时的简短判定）。这里不管成功失败都要让用户看到。
  if (d.offscreen) _warn(String(d.offscreen));
  _queueSync();          // 面板可能是刚重建的：立刻对齐一次，不等观察器报
  _touchReap();
}

// 调试 / 验证用快照（不暴露内部对象）
function state() {
  const r = _S.slot && _S.slot.isConnected ? _S.slot.getBoundingClientRect() : null;
  return {
    stage: !!(_S.stage && _S.stage.isConnected),
    front: _S.front, attached: _S.attached, crashed: _S.crashed,
    ro: !!(_S.ro && _S.roObs === _S.slot),     // 尺寸观察器在盯着占位框（舞台跟随的前提）
    pane: !!(_S.pane && _S.pane.isConnected),
    active: (_sub && _sub.active) || null,
    slot: r ? [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)] : null,
    // 前台态的显示缩放与网页视图的布局尺寸（_fit 的结果；后台态 1 / 样式表的 1280×800）
    scale: _S.scale,
    view: _S.wv ? [_S.wv.offsetWidth, _S.wv.offsetHeight] : null,
    // 视口预设与缩放方式（调试 / 验证用）
    mode: _S.view.mode, preset: _S.view.w + 'x' + _S.view.h,
    url: _wvUrl(),
  };
}

const AI_BR = { open, op, restore, state, reapMs: AIBR_REAP_MS };

// 后端 src/harness/ai_browser.py 推来的两条指令——
// 展开分屏 / 操作指示（光标、点击涟漪、状态条）——登记到指令总线
// （core/sense.js）
onUiAction('ai_browser_open', (it) => { if (AI_BR) AI_BR.open(it && it.sid); });
onUiAction('ai_browser_op', (it) => { if (AI_BR) AI_BR.op(it); });

export { AI_BR };
