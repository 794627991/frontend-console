// ============================================================
// Tab 类型注册表——按 tab 类型分派的唯一出口（全盘模块化阶段 3，M1）
// ------------------------------------------------------------
// 背景：模块化一期里「按 tab 类型联动」靠两种全局手段——
//   ① 包装链：后加载的模块读走 window.switchTab / window.closeEditorTab，
//      再覆盖成自己的函数（harness/shell.js、web-panel.js 各包一层）；
//   ② typeof 探测：底层枢纽（util.js 的抽屉/右键菜单、sidebar.js 的最近
//      列表）用 `typeof closeXxx === 'function'` 逐个摸各类型的关闭函数。
// 两者都要求「函数是 window 上的可改写全局」。真 ES module 的 import 绑定
// 只读，覆盖不成立；底层枢纽反过来依赖业务模块，也让依赖图成环（实测
// 63 个文件同属一个强连通分量，向前边 134 条里 tab 相关的占七成）。
//
// 这里把「核心函数 + 各类型差异」收敛成查表：switchTab / closeEditorTab
// 各保留**单一实现**，只做通用的事；各域在模块求值时注册自己的钩子。
// 核心所在的模块只依赖本文件（方向：业务 → core），不再互相缠绕。
//
// 钩子约定（全部可选；异常不吞——与被替换的包装体保持同样的失败语义）：
//   addSwitchGuard(fn)     switchTab 核心**之前**调 fn(portId, auto, frame)。
//                          此时 activePortId 仍是旧值（等价原包装的前置段）。
//   addSwitchFollow(fn)    switchTab 核心**之后**调 fn(portId, auto, frame)。
//                          frame 是本次调用新建的对象：守卫写给跟随的中间值
//                          放这里，同步重入时各层各有各的（见 runSwitchGuards）。
//   addEditorCloseGuard(fn) closeEditorTab 入口处调 fn(portId)——在脏确认
//                          **之前**（原 web-panel 包装就是这个位置：先
//                          dispose 控件再走关闭流程）。
  //   registerTabKind(kind, { closeForGroup(pid, conn) })
  //                          抽屉分组「全部关闭」时的分派：缺省走注册表的
  //                          defaultGroupClose，再缺省点 tab 自己的 ✕。
  //   registerTabGroup(kind, { label, icon, order, single })
  //                          页签分组的元数据：抽屉 / ⋮ 列表里的标题与图标、组序、
  //                          是否单例。内置类型写在本文件的四张表里；可选功能模块
  //                          （发行版可裁剪的）在模块求值时自己登记——核心不认识
  //                          具体的可选类型。order 同时登记成 pid 前缀 `<kind>:` 的
  //                          排序桶（util.js sortKeyFn），标签栏与列表组序同源。
//   addTabMenuItems(fn)    tab 右键菜单的贡献项：fn(pid, conn) => items[]
//                          （原 util.js 直接调 diff-viewer 的对比选择函数）。
//   onPinChanged(fn)       pin 状态变化（原 util.js 直接调 tab-drag 的
//                          _tabManualOrder 让手动排序让位）。
//   setTabBack / takeTabBack  「来路 tab」：switchTab 记录、关闭方取走，
//                          原是四个文件共读写的 window._hgTabBack。
// ============================================================

import { ICO16 } from './icons.js';
  import { activePortId, connections, esc, portList, registerSortBucket, set_activePortId, showBanner, tabs,
    termArea } from './util.js';
import { buildCtxMenu } from './ctx-menu.js';

// ---- 闭包内赋值的导出（全盘模块化阶段 3）：原来是函数体内 `window.X = …`，赋值前
// window 上是 undefined；这里提升为模块顶层的 let（同样是 undefined 起步），原赋值处改成 `X = …`
let __tabDragSrc;
let _ovSyncGroupOrder;
let _tabDrawerUpdate;
let _tabGetMode;
let _tabSetMode;
let _tabTogglePin;
let _tabTouch;
const _kinds = new Map();          // kind → spec（同 kind 多次注册 = 合并）
const _pendingExt = new Map();     // kind → { key → api }：先于宿主登记的类型扩展
const _switchGuards = [];
const _switchFollows = [];
const _closeGuards = [];
const _menuContrib = [];
const _pinListeners = [];
let _defaultGroupClose = null;     // (pid) => void，由连接管理方注册
let _tabBack = null;               // 来路 tab 的 portId

function registerTabKind(kind, spec) {
  if (typeof kind !== 'string' || !kind) throw new Error('[tabs] registerTabKind: kind 非法');
  const merged = Object.assign(_kinds.get(kind) || {}, spec || {});
  // 先于宿主登记的扩展（extendTabKind）并入
  const pend = _pendingExt.get(kind);
  if (pend) {
    for (const k of Object.keys(pend)) merged[k] = Object.assign(merged[k] || {}, pend[k]);
    _pendingExt.delete(kind);
  }
  _kinds.set(kind, merged);
  return merged;
}

// 可选功能模块的页签分组元数据（模块顶层，导出的登记函数要用）：kind →
// { label, icon, order, single }。发行版可裁剪的模块在模块求值时自己登记——核心不认识
// 具体的可选类型，对外发行版不带那个模块时核心里就没有它的任何痕迹。查表处在下方
// 「配置」段（_groupLabel / _groupIcon / _groupOrder / _isFlat）。
const _groupMeta = new Map();
function registerTabGroup(kind, meta) {
  if (typeof kind !== 'string' || !kind) throw new Error('[tabs] registerTabGroup: kind 非法');
  const m = Object.assign({}, meta || {});
  _groupMeta.set(kind, m);
  // pid 前缀 `<kind>:` 的排序桶一并登记：⋮ 列表、抽屉、标签栏三处组序同源
  registerSortBucket(kind + ':', m.order);
  return m;
}

function tabKindSpec(kind) {
  return _kinds.get(kind) || null;
}

// ---- 类型扩展点（全盘模块化阶段 3，M3）----
// 「宿主类型」与「它的功能扩展」互相调用的场景：扩展模块依赖宿主（天经地义），
// 宿主也要用扩展提供的几个函数。原来宿主直接调扩展的函数，依赖图成环。
// 现在扩展模块把一组命名 API 挂到自己宿主类型的注册项上，宿主查表取用：
//     extendTabKind('diff', 'viewer', { build, pickDrop });    // diff-viewer.js
//     tabKindApi('diff', 'viewer').build(a, b);                // editor.js
// 宿主还没登记时先暂存，registerTabKind 时并入——扩展模块与宿主的求值先后
// 无关；tabKindSpec 对未登记的类型仍返回 null。取用时没登记返回 null，调用方
// 自己判空（原来各处都有 typeof 守卫，语义相同）
function extendTabKind(kind, key, api) {
  if (typeof kind !== 'string' || !kind || typeof key !== 'string' || !key)
    throw new Error('[tabs] extendTabKind: kind / key 非法');
  const spec = _kinds.get(kind);
  if (spec) { spec[key] = Object.assign(spec[key] || {}, api || {}); return; }
  const pend = _pendingExt.get(kind) || {};
  pend[key] = Object.assign(pend[key] || {}, api || {});
  _pendingExt.set(kind, pend);
}
function tabKindApi(kind, key) {
  const spec = kind && _kinds.get(kind);
  return (spec && spec[key]) || null;
}

function addSwitchGuard(fn) { _switchGuards.push(fn); }
function addSwitchFollow(fn) { _switchFollows.push(fn); }
function addEditorCloseGuard(fn) { _closeGuards.push(fn); }
function addTabMenuItems(fn) { _menuContrib.push(fn); }
function onPinChanged(fn) { _pinListeners.push(fn); }

// 每次调用的帧：守卫写给跟随的中间值放这里（frame.xxx），**别用模块级变量**——
// switchTab 同步重入时各层各有各的帧。原来的包装器用的是闭包局部变量，天然
// 重入安全；改成注册表钩子后这层保证得显式给回来（2026-12-03 抽查 switchTab
// 的包装链时发现网页面板的「切换前活动网页 tab」记在模块级变量上）
function runSwitchGuards(portId, auto, frame) {
  for (let i = 0; i < _switchGuards.length; i++) _switchGuards[i](portId, auto, frame);
}
function runSwitchFollows(portId, auto, frame) {
  for (let i = 0; i < _switchFollows.length; i++) _switchFollows[i](portId, auto, frame);
}
function runEditorCloseGuards(portId) {
  for (let i = 0; i < _closeGuards.length; i++) _closeGuards[i](portId);
}
function runPinListeners() {
  for (let i = 0; i < _pinListeners.length; i++) _pinListeners[i]();
}

// 分组全关的分派。fallback = 注册表也没有缺省时的兜底（调用方传「点 ✕」）
function groupClose(pid, conn, fallback) {
  const kind = conn && conn.meta && conn.meta.kind;
  const spec = kind && _kinds.get(kind);
  if (spec && typeof spec.closeForGroup === 'function') return spec.closeForGroup(pid, conn);
  if (_defaultGroupClose) return _defaultGroupClose(pid, conn);
  if (typeof fallback === 'function') return fallback(pid);
  return undefined;
}

// 右键菜单贡献项：各贡献者的 items 依次拼接（贡献者自己决定要不要分隔线）
function tabMenuItems(pid, conn) {
  let out = [];
  for (let i = 0; i < _menuContrib.length; i++) {
    const items = _menuContrib[i](pid, conn);
    if (Array.isArray(items) && items.length) out = out.concat(items);
  }
  return out;
}

// 不经脏确认直接移除某类型的 tab：查看器加载失败时回收刚建的空 tab 用
// （原来 hex-viewer.js / diff-viewer.js 直接调 editor.js 的 _edCloseNow，
// 查看器因此依赖编辑器）。走的是与分组全关相同的分派：该类型登记的
// closeForGroup
function tabDispose(pid, conn) { return groupClose(pid, conn); }

function setDefaultGroupClose(fn) { _defaultGroupClose = fn; }

// ---- 通用关闭入口（全盘模块化阶段 3，M3）----
// 「关掉 pid 这个 tab」的规范入口。原来 11 个模块的 tab ✕ 都直接调 editor.js 的
// closeEditorTab（hex / diff / office / web / vcs / proxy / bitcalc 的
// tab 都复用编辑器 tab 框架），于是它们全部依赖编辑器，而编辑器又要在
// _edCloseNow 里反向调它们的收尾函数——域间回路大半从这里来。
// 查表顺序：该类型自己登记了 close 就用它（log / harness 各有专属关闭链）；
// 否则走 editor.js 登记的「编辑器族通用关闭」。
let _editorClose = null;         // (pid) => void，由 editor.js 登记
const _disposedHooks = [];       // (conn) => void：任何 tab 被移除前的清理通知

function setEditorClose(fn) { _editorClose = fn; }

function tabClose(pid) {
  const conn = connections[pid];
  const spec = conn && conn.meta && _kinds.get(conn.meta.kind);
  if (spec && typeof spec.close === 'function') return spec.close(pid, conn);
  if (_editorClose) return _editorClose(pid);
  return undefined;              // 类型未登记、编辑器也没加载：无事可做
}

function addTabDisposed(fn) { _disposedHooks.push(fn); }
function runTabDisposed(conn) {
  for (let i = 0; i < _disposedHooks.length; i++) _disposedHooks[i](conn);
}

function setTabBack(pid) { _tabBack = pid; }
function takeTabBack() {
  const v = _tabBack;
  _tabBack = null;
  return v;
}

// ---- 按类型的更多钩子（全盘模块化阶段 3，M3）----
// 同一张表的四个可选钩子，每条对应一处「枢纽写死认识某个业务模块」的旧代码：
//   onDropFiles(conn, paths)  文件拖到该类型的活动 tab 上；返回值原样透传
//                          （可以是 Promise），**同步返回 false 表示没接住**，
//                          调用方按「没拖到专属 tab」继续走通用打开。
//                          原 editor.js 的拖放分发里写死 `kind === 'harness'`
//                          调对话域的 harnessAddFilesByPath，并有「闭包不在
//                          就继续通用打开」的 typeof 守卫——编辑器因此依赖
//                          对话域。
//   docSearch(conn)         「文档内搜索」快捷键落到该类型的活动 tab 上。原
//                          sidebar.js 的 document keydown 里写死 `kind === 'log'`
//                          调日志查看器的 toggleLogSearchPane。
//   onResize(conn)          窗口尺寸变化时活动 tab 的重绘；没登记的类型走
//                          xterm 的 fit。原 terminal-core.js 的 resize 里写死
//                          `kind === 'log'` 调日志查看器的虚拟列表重渲染。
//   onRestore(conn)         最小化 / 失焦后恢复时的补绘：登记了就由它全权
//                          处理（不再走 xterm 的四枪 fit）。与 onResize 分开，
//                          因为原来两个分支的处理不完全相同（恢复时多复位
//                          两个渲染游标），搬家时逐字保留。

// ---- 编辑器族通用副行文本 ----
// 侧栏列表里编辑器族 tab 的字符数 / 行列。hex / diff / bindiff 的 tab 都复用
// 编辑器 tab 框架，sidebar.js 原来对这四个类型统一直接调 editor.js 的
// _edStatText——侧栏因此依赖编辑器。由 editor.js 登记，查不到给空串
let _editorStatText = null;        // (conn) => string，由 editor.js 登记
function setEditorStatText(fn) { _editorStatText = fn; }
function editorStatText(conn) { return _editorStatText ? _editorStatText(conn) : ''; }

// ---- 绝对路径 → 相对文件树根的尾巴 ----
// 侧栏副行「打开的文件显示具体路径」（a209 批 4）：路径在某棵文件树根下就只
// 显示相对部分。树根清单在 tree-fileops.js 手里，由它登记；没登记、或路径
// 不在任何树根下，原样返回
let _pathTailFn = null;            // (path) => string | ''，由 tree-fileops.js 登记
function setPathTail(fn) { _pathTailFn = fn; }
function pathTail(p) {
  const root = _pathTailFn ? _pathTailFn(p) : '';
  return root ? String(p).slice(root.length + 1) : String(p);
}

// ============================================================
// Tab 栏系统（溢出 / 分组抽屉 / Pin / 右键菜单 / MRU）+ 通用切换 switchTab
// ------------------------------------------------------------
// 全盘模块化阶段 3（M1）自 util.js 迁入：这段原是 util.js 里 760 行的 IIFE，
// 加上 terminal-core.js 里的 switchTab。两者是同一套东西——tab 栏的渲染与
// 切换——却分别挂在「底层工具」和「终端核心」上，于是底层工具反向依赖终端
// 核心与右键菜单，终端核心反向依赖各 tab 类型：63 个文件因此连成一个强连通
// 分量。归位后 util.js 是零业务依赖的叶子，本文件只依赖 util / icons。
// IIFE 原样搬移（内部闭包与缩进不动），运行期引用的 util 全局按原样解析。

// a286: Tab 栏终极方案——双模式（Chrome 平铺 / Edge 分组抽屉）+ Pin
;(function _tabOverflowInit() {
  const tabsEl = document.getElementById('tabs');
  if (!tabsEl) return;
  const btn = document.getElementById('tabOverflowBtn');
  if (!btn) return;
  let list = null;

  // ===== 配置 =====
  let _tabMode = 'flat';          // 'flat' = Chrome 平铺 | 'drawer' = 分组抽屉
  let _pinned = new Set();         // 固定的 portId
  const _GROUP_LABEL = {
    serial: '串口', ssh: 'SSH', telnet: 'Telnet',
    // a452（第二轮审计）：claude 与 harness 原来都叫「Claude」，抽屉里同时
    // 出现两个同名同图标的胶囊，✕ 确认文案也一模一样，用户分不清关的是
    // 会话组还是对话面板组。harness 按它自己的 tab 标签「Claude 对话」命名。
    harness: 'Claude 对话',   // claude 键随 CLI 终端退役（2026-12-01 审计 P2）
    editor: '编辑器', hex: 'Hex', diff: '对比', bindiff: 'Bin对比',
    log: '日志', office: '文件', proxy: '代理', bitcalc: '计算器', vcs: '版本',
    web: '网页',   // a473：网页浏览 tab（iframe）
    shell: '终端',   // a581：本地 shell（cmd/PowerShell/Git Bash），可多开
  };
  const _GROUP_ICON = {
    serial: ICO16.plug, ssh: ICO16.terminal, telnet: ICO16.terminal,
    shell: ICO16.terminal,
    harness: ICO16.robot,
    editor: ICO16.file, hex: ICO16.hex, diff: ICO16.compare, bindiff: ICO16.compare,
    log: ICO16.log, office: ICO16.folderOpen, proxy: ICO16.gear, bitcalc: ICO16.calc,
    vcs: ICO16.branch, web: ICO16.link,
  };
  const _groupOf = c => (c.meta && c.meta.kind) || 'other';
  // 第7轮盲测P5：列表/抽屉组序对齐标签栏的 sortKey 类型序（串口→SSH→日志→
  // 编辑器类→Claude→…），原来跟 connections 插入序导致"Claude 在日志前"不一致
  const _GROUP_ORDER = { serial: 0, ssh: 1, telnet: 1, shell: 1, log: 2, diff: 3, editor: 3,
    hex: 3, bindiff: 3, office: 3, bitcalc: 3, vcs: 3, note: 3, harness: 5, proxy: 6,
    web: 7 };
  // 用户需求：同类只开一个时不收进抽屉（平铺直达，一点即达），开第二个才收。
  // _SINGLE_KINDS = 设计上不会多开的类型（兜底：即便数量判定放宽也不收）
  // a452（审计 P1）：claude **不在**此列——后端 server.py 允许 `claude:{n}`
  // 自增多开（连开多个会话是常态）。把它当单例兜底会让 _isFlat 短路，
  // 多个 claude tab 永不进抽屉，tab 栏被平铺占满压成图标态。
  // R1 审计 W9：a554 起网页 tab 支持多开（buildWebPanelTab newTab），
  // 'web' 留在此集合会让多开的网页 tab 永不进抽屉（claude 同款事故）。
  const _SINGLE_KINDS = new Set(['harness', 'bitcalc', 'proxy', 'vcs']);
  // 按当前打开的 tab 统计各 kind 数量（判定「是否独苗」）
  function _kindCount() {
    const cnt = {};
    for (const pid in connections) {
      const c = connections[pid];
      if (!c || !c.tab) continue;
      // a452（审计 P2）：pin 住的 tab 不进抽屉（建组/显隐循环都排除 pinned），
      // 计数口径必须同源——否则 pin 一个编辑器后再开第二个就直接进抽屉了。
      if (_pinned.has(pid)) continue;
      const g = _groupOf(c);
      cnt[g] = (cnt[g] || 0) + 1;
    }
    return cnt;
  }
  // 可选功能模块的页签分组元数据经 registerTabGroup 登记（定义在本文件顶部、随 _groupMeta
  // 一起）；下面四处查表都是「内置表优先，其次登记的元数据，最后兜底」
  const _groupOrder = k => _GROUP_ORDER[k] ?? ((_groupMeta.get(k) || {}).order ?? 9);
  // 平铺（不进抽屉）：独苗 kind 或单例类型（内置名单或模块自己登记 single）
  const _isFlat = (kind, cnt) => _SINGLE_KINDS.has(kind)
    || !!(_groupMeta.get(kind) || {}).single || (cnt[kind] || 0) < 2;
  // 用户拖过的胶囊组序（位置不变量：拖过的组永远按用户序渲染，新组按默认序附后）
  const _userGroupOrder = [];
  const _groupLabel = k => _GROUP_LABEL[k] || (_groupMeta.get(k) || {}).label || '其他';
  const _groupIcon = k => _GROUP_ICON[k] || (_groupMeta.get(k) || {}).icon || ICO16.file;

  // 用户需求：抽屉内同类 tab 排序 =「最近访问优先，其余保持打开序倒序」。
  // 打开 1..9（未访问）→ 987654321（最新打开的在前）；访问 5 → 598764321
  // （被访问者提到最前，其余原序不动）；再访问 8 → 859764321。即 move-to-front，
  // 新开的 tab 也插队首（与「打开序倒序」的初态一致）。抽屉下拉与 ⋮ 溢出
  // 列表共用本序。
  const _mruList = [];                       // pid 序（当前显示序）
  function _mruTouch(pid) {
    const i = _mruList.indexOf(pid);
    if (i === 0) return;
    if (i > 0) _mruList.splice(i, 1);
    _mruList.unshift(pid);                   // 新开 / 再次访问 → 提到最前
  }
  _tabTouch = _mruTouch;
  function _mruRank(pid) {
    if (pid === activePortId) return -1;     // 活跃恒在首（touch 缺席时兜底）
    const i = _mruList.indexOf(pid);
    return i < 0 ? _mruList.length : i;
  }
  function _mruOrder(pids) {
    return pids.slice().sort((a, b) => _mruRank(a) - _mruRank(b));
  }
  // 清理已关 pid + 补未被 touch 过的 tab（逐个插队首 → 打开序倒序）
  function _mruSync() {
    for (let i = _mruList.length - 1; i >= 0; i--) {
      // a452（审计 [存疑]）：判据与 _kindCount/建组统一用 c.tab——某模块
      // 「先摘 tab、后删 connections」的两步窗口里，只判 connections 会让
      // 该 pid 继续占用排名下标。
      { const _c = connections[_mruList[i]]; if (!_c || !_c.tab) _mruList.splice(i, 1); }
    }
    for (const p in connections) {
      const c = connections[p];
      if (c && c.tab && _mruList.indexOf(p) < 0) _mruList.unshift(p);
    }
  }
  // 通用应用风格确认弹窗（Promise<boolean>）——供「抽屉分组全关」使用；
  // 全站多个模块各有同款实现，但 util.js 是最早加载的脚本，不能反向依赖。
  // 画风与 _edConfirm / _hxConfirm 完全一致（modal + box + head + 取消/确定）
  let _uiConfirmPending = null;   // {resolve, cleanup}：当前挂起的一轮（覆盖前先结算）
  function _uiConfirm(title, msg, okLabel, danger) {
  return new Promise(resolve => {
    // a452（审计 P2）：单例 DOM 复用时旧 Promise 会永远挂着（yes.onclick 被
    // 覆盖）。这里先以「取消」结算上一个，再接管新内容。
    // a452（第二轮审计）：不能只 resolve——上一轮的 finish 因
    // `_uiConfirmPending !== resolve` 直接 return，document keydown 监听
    // 永远不会被 remove（双击胶囊 ✕ 每次泄漏一个常驻监听）。改为调它自己
    // 的 cleanup。
    if (_uiConfirmPending) {
      try { _uiConfirmPending.cleanup(); } catch (_) {}
      try { _uiConfirmPending.resolve(false); } catch (_) {}
      _uiConfirmPending = null;
    }
    let m = document.getElementById('uiConfirmModal');
    if (!m) {
      m = document.createElement('div');
      m.className = 'modal';
      m.id = 'uiConfirmModal';
      m.innerHTML = `
        <div class="box" style="max-width:380px;">
          <div class="head"><strong id="uiConfirmTitle">确认</strong>
            <div class="head-actions"><button class="btn ghost icon-btn" id="uiConfirmX">✕</button></div>
          </div>
          <div style="padding:18px 20px;">
            <div id="uiConfirmMsg" style="color:var(--muted);font-size:12px;line-height:1.6;margin-bottom:16px;word-break:break-all;"></div>
            <div style="display:flex;gap:10px;justify-content:flex-end;">
              <button class="btn ghost" id="uiConfirmNo">取消</button>
              <button class="btn" id="uiConfirmYes">确定</button>
            </div>
          </div>
        </div>`;
      document.body.appendChild(m);
    }
    m.querySelector('#uiConfirmTitle').textContent = title || '确认';
    m.querySelector('#uiConfirmMsg').textContent = msg || '';
    const yes = m.querySelector('#uiConfirmYes');
    yes.textContent = okLabel || '确定';
    yes.className = 'btn' + (danger ? ' danger' : ' primary');
    const finish = v => {
      // a452：只结算自己这一轮——单例 DOM 被下一次调用接管后，旧按钮的
      // 残留 handler 不能再 resolve 新 Promise（否则新弹窗被误判为取消）。
      if (!_uiConfirmPending || _uiConfirmPending.resolve !== resolve) return;
      _uiConfirmPending = null;
      m.classList.remove('show');
      document.removeEventListener('keydown', onKey);
      resolve(v);
    };
    const onKey = e => { if (e.key === 'Escape') { e.stopPropagation(); finish(false); } };
    _uiConfirmPending = {
      resolve,
      cleanup: () => {
        m.classList.remove('show');
        document.removeEventListener('keydown', onKey);
      },
    };
    yes.onclick = () => finish(true);
    m.querySelector('#uiConfirmNo').onclick = () => finish(false);
    m.querySelector('#uiConfirmX').onclick = () => finish(false);
    m.onclick = e => { if (e.target === m) finish(false); };
    document.addEventListener('keydown', onKey);
    m.classList.add('show');
    setTimeout(() => yes.focus(), 0);
  });
}

  // ===== 抽屉分组全关（用户需求：点某类胶囊上的 ✕ → 关掉该组全部标签） =====
  // 例：ssh*3 + 编辑器*99 时点编辑器胶囊的 ✕，只关这 99 个文件，其他组不动。
  // 一次总确认后逐个走清理链；编辑器族直达 _edCloseNow 跳过逐 tab 脏确认。
  let _closeAllBusy = false;
  async function _drawerCloseGroup(group) {
    if (_closeAllBusy) return;
    const pids = Object.keys(connections).filter(p => {
      const c = connections[p];
      return c && c.tab && !_pinned.has(p) && _groupOf(c) === group;
    });
    if (!pids.length) return;
    // a452（第二轮审计）：busy 必须覆盖**整个**确认过程。原来在 await 之后
    // 才置位，双击胶囊 ✕ 两次都能通过守卫，第二次的 _uiConfirm 会覆盖掉
    // 第一次的弹窗（用户只看到一份，但两个 Promise 链在跑）。
    _closeAllBusy = true;
    let toClose = [];
    // a452（第二轮审计）：确认框 .modal 是 z-index:100，而 ⋮/分组下拉是
    // z-index:9999——列表压在遮罩之上，点「全部关闭」按钮时若列表恰好盖住
    // 按钮区域，会先命中列表项（切 tab / 关单个 tab）。弹确认前先收列表。
    _groupCloseList();
    close();
    try {
      const dirtyN = pids.filter(p => connections[p].dirty).length;
      const label = _groupLabel(group);
      const ok = await _uiConfirm('关闭全部' + label + '标签页',
        '将关闭全部已打开的 ' + pids.length + ' 个' + label + '标签页' +
        (dirtyN ? '，其中 ' + dirtyN + ' 个有未保存修改——未保存的内容不会保存，关闭即丢失' :
          '；未保存的内容不会保存') +
        '。确定关闭？',
        '全部关闭', true);
      if (!ok) return;
      // a452（审计 P2）：确认框挂着时可能又开了同类 tab——确认后重算，
      // 否则「已关闭 N 个」按旧快照报数且新 tab 留在原地。
      // a452（第二轮审计）：重算为空时**不再回退** pids——那会去关一个已经
      // 不存在的 tab，且横幅报的是实际没关的数量。空就按 0 报。
      toClose = Object.keys(connections).filter(p => {
        const c = connections[p];
        return c && c.tab && !_pinned.has(p) && _groupOf(c) === group;
      });
      if (!toClose.length) return;
      // 逐个关：分派到各类型的清理链（tab 注册表，见 web/js/core/tabs.js）。
      // 全盘模块化阶段 3（M1）：原来这里用 typeof 逐个摸各模块的关闭函数——
      // log → closeLogViewer、harness → _harnessClose、web → closeEditorTab
      // （R3 审计 W22：必须带 dispose REST + 监听清理，不能落通用清理）、
      // 编辑器族直达 _edCloseNow（跳过 per-tab 脏确认——总确认已给过，不能
      // 串出 N 个弹窗）、其余 → closeConnection。现在各类型自己登记
      // closeForGroup，终端族登记为注册表缺省；都没有时点 tab 自己的 ✕
      toClose.forEach(pid => {
        const conn = connections[pid];
        if (!conn) return;
        groupClose(pid, conn, _tabClose);
      });
    } finally {
      _closeAllBusy = false;
      _groupCloseList();
      close();
      rebuild(true);
    }
    if (toClose.length) {
      showBanner('已关闭 ' + toClose.length + ' 个' + _groupLabel(group) + '标签页', 1800);
    }
  }

  // 统一关闭：直接点 tab 自己的 ✕——各模块（terminal=后端断连/editor=脏确认/
  // log/harness/office...）的关闭语义由各自 handler 负责，零重复实现零误判
  const _tabClose = pid => {
    const c = connections[pid];
    const closeEl = c && c.tab && c.tab.querySelector('.close');
    if (closeEl) closeEl.click();
  };
  // 关闭即清 pin（捕获阶段，先于各模块 handler、不 stopPropagation 不影响关闭）：
  // 覆盖 tab ✕ / 右键菜单 / 列表 ✕ 全部路径（都落 .close click）。不清的话串口
  // pid 稳定可重合——关 COM2 后重开同 pid 会被旧 pin 命中，出现"无圆点却不进
  // 抽屉组"的怪状态。取消脏确认时 tab 回来 pin 已摘，代价仅是重新固定一次
  tabsEl.addEventListener('click', e => {
    if (!e.target.classList || !e.target.classList.contains('close')) return;
    const tabEl = e.target.closest('.tab');
    if (!tabEl || !tabEl.dataset.portId) return;
    _pinned.delete(tabEl.dataset.portId);
    tabEl.classList.remove('pinned');
    // 第3轮盲测实锤：关闭后 ⋮ 计数/抽屉胶囊滞留旧值数秒——后台 rAF 节流时
    // MutationObserver 兜底不跑。同步关闭路径（终端类）在下一 tick 同步刷，
    // 计数/胶囊即刻正确；脏确认路径 tab 未删，刷新无害
    setTimeout(() => { checkOverflow(); rebuild(); }, 0);
  }, true);

  // 从 config 恢复模式
  (async () => {
    try {
      const j = await (await fetch('/api/theme')).json();
      if (j.ok && j.tab_mode) _tabMode = j.tab_mode;
    } catch (_) {}
    applyMode();
  })();
  _tabSetMode = (m) => {
    _tabMode = m;
    try { fetch('/api/theme', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({ tab_mode: m })}); } catch (_) {}
    applyMode();
  };
  _tabGetMode = () => _tabMode;

  // ===== 模式应用 =====
  function applyMode() {
    tabsEl.classList.toggle('drawer-mode', _tabMode === 'drawer');
    rebuild();
  }

  // ===== Pin =====
  _tabTogglePin = (pid) => {
    if (_pinned.has(pid)) _pinned.delete(pid); else _pinned.add(pid);
    const conn = connections[pid];
    if (conn && conn.tab) {
      conn.tab.classList.toggle('pinned', _pinned.has(pid));
      if (_pinned.has(pid)) {
        // 固定 tab 插入固定区末尾（第4轮盲测：Chrome 习惯是追加到固定组最后，
        // 而非最前——原 firstChild 插法导致"最新固定者排最左"与主流相反）。
        // 第5轮盲测实锤：classList.toggle 先把自身计入 .pinned——不排除自身的话
        // ref=自身.nextSibling，insertBefore(自身,自身.nextSibling)=原地不动
        // （平铺模式 pin 永不移位；抽屉模式"看似最左"只是前面的 tab 全隐藏）
        const pinnedEls = [...tabsEl.querySelectorAll('.tab.pinned')].filter(t => t !== conn.tab);
        const ref = pinnedEls.length
          ? pinnedEls[pinnedEls.length - 1].nextSibling
          : tabsEl.firstChild;
        tabsEl.insertBefore(conn.tab, ref);
      } else {
        // 第2轮盲测实锤：取消固定后停在原地（仍固定 tab 之前）——
        // 破坏"固定区在最左"的排序不变量。移回非固定区：最后一个固定 tab 之后
        const pinnedEls = [...tabsEl.querySelectorAll('.tab.pinned')];
        const ref = pinnedEls.length
          ? pinnedEls[pinnedEls.length - 1].nextSibling
          : tabsEl.firstChild;
        tabsEl.insertBefore(conn.tab, ref);
      }
    }
    // 盲测实锤（高）：pin 是用户的顺序意图，必须像手动拖拽一样让位——
    // 否则 init.js 每 30s 的 refreshSidebar 会按类型桶自动重排，
    // 把固定 tab 从最左排回 sortKey 序（无操作状态下自发重排）
    // （tab-drag.js 在 tab 注册表上登记了 pin 监听——全盘模块化阶段 3 M1）
    runPinListeners();
    rebuild(true);
    showBanner(_pinned.has(pid) ? '已固定标签页' : '已取消固定', 1500);
  };

  // Tab 右键统一菜单（固定 + 关闭 + 文件类 tab 的快捷对比项）。
  // a286 注：文件 tab 的对比菜单原由 diff-viewer.js 的 #tabs contextmenu 提供，
  // 两边都渲染进 #ctxMenu 会互相覆盖——本 handler 先注册先执行，统一拼菜单
  // 并打 _tabMenuHandled 标记，diff-viewer.js 侧见到标记即让位（功能不丢，只是并进来了）
  // 盲测实锤：抽屉模式下 tab 隐藏，对比入口不可达——列表项也挂同一菜单（_tabCtxMenu 公共化）
  function _tabCtxMenu(x, y, pid) {
    const conn = connections[pid];
    if (!conn) return;
    const lbl = conn && conn.meta ? conn.meta.label || pid : pid;
    const isPinned = _pinned.has(pid);
    // 各类型的贡献项（文件类 tab 的对比项由 diff-viewer.js 登记）。全盘模块化
    // 阶段 3（M1）：tab 注册表统一收集——原来这里 typeof 逐个摸 diff-viewer
    // 的四个函数，底层枢纽因此反向依赖业务模块
    const items = tabMenuItems(pid, conn);
    // 盲测实锤：长文件名 slice 硬截断易误导——超长加省略号
    const short = lbl.length > 20 ? lbl.slice(0, 18) + '…' : lbl;
    items.push(
      { icon: ICO16.pin,
        label: isPinned ? '取消固定' : '固定标签页',
        action: () => _tabTogglePin(pid) },
      { sep: true },
      { icon: ICO16.x, label: '关闭「' + short + '」',
        action: () => _tabClose(pid) },
    );
    buildCtxMenu(x, y, items);
  }
  tabsEl.addEventListener('contextmenu', e => {
    const tabEl = e.target.closest('.tab');
    if (!tabEl) return;
    const pid = tabEl.dataset.portId;
    // 未注册 connections 的 tab（如 hex-diff 二进制对比的"计算中"临时 tab）：
    // 关闭/固定对其均无效，弹菜单只会给用户"点了没反应"的假按钮——
    // 直接 return 保持原生右键行为（与 a285 时代一致）
    if (!pid || !connections[pid]) return;
    e.preventDefault();
    e._tabMenuHandled = true;
    _tabCtxMenu(e.clientX, e.clientY, pid);
  });
  // 注：不挂 dblclick 固定——tab 标题双击已被「快捷改名」占用（editor.js），不抢

  // ===== 平铺模式（Chrome）：自动收缩 + ⋮ 溢出 =====
  function checkOverflow() {
    const has = tabsEl.scrollWidth > tabsEl.clientWidth;
    // 第7轮盲测P3：flex 压缩能把 tab 全压到 28px 图标态而不触发 scrollWidth
    // 溢出——无标题无 ✕ 又无 ⋮ 兜底，用户完全无法辨识 tab。tab 压破 50px
    // （标题将不可读）即视为需要 ⋮
    const tight = [...tabsEl.querySelectorAll('.tab')].some(t => {
      const w = t.getBoundingClientRect().width;
      return w > 0 && w < 50;
    });
    const count = Object.keys(connections).filter(k => connections[k] && connections[k].tab).length;
    btn.style.display = has || tight || (_tabMode === 'drawer' && count > 0) ? '' : 'none';
    btn.textContent = '⋮ ' + count;
  }

  // ===== 分组下拉 =====
  function buildList() {
    // 第7轮盲测P7：已无任何 tab 时不再重建列表（防离屏幽灵列表），直接收起
    if (!Object.keys(connections).some(k => connections[k] && connections[k].tab)) {
      close(); checkOverflow(); return;
    }
    if (list) list.remove();
    list = document.createElement('div');
    list.className = 'tab-overflow-list';
    const groups = {};
    const order = [];
    for (const pid in connections) {
      const c = connections[pid];
      if (!c || !c.tab) continue;
      const g = _groupOf(c);
      if (!groups[g]) { groups[g] = []; order.push(g); }
      groups[g].push({ pid, c });
    }
    order.sort((a, b) => _groupOrder(a) - _groupOrder(b));
    let html = '';
    order.forEach(g => {
      html += `<div class="tab-overflow-group">${esc(_groupLabel(g))} · ${groups[g].length}</div>`;
      // 需求：组内按最近访问排序（活跃恒在首），与抽屉下拉同序
      groups[g].sort((a, b) => _mruRank(a.pid) - _mruRank(b.pid));
      // 第2轮盲测实锤：⋮ 列表与抽屉列表行为对齐——补 📌 固定钮（原来只显
      // 示固定图标不可点，抽屉列表可点，不一致）+ 右键菜单（原来没有）
      html += groups[g].map(({ pid, c }) => {
        const lbl = (c.meta && c.meta.label) || pid;
        const act = pid === activePortId ? ' active' : '';
        const pinCls = _pinned.has(pid) ? ' pinned' : '';
        return `<div class="tab-overflow-item${act}${pinCls}" data-pid="${esc(pid)}">` +
          `<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(lbl)}</span>` +
          `<span class="ov-pin" data-pin="${esc(pid)}" title="${_pinned.has(pid) ? '取消固定' : '固定到标签栏'}">${ICO16.pin}</span>` +
          `<span class="ov-close" data-close="${esc(pid)}" title="关闭">✕</span></div>`;
      }).join('');
    });
    list.innerHTML = html;
    document.body.appendChild(list);
    const br = btn.getBoundingClientRect();
    list.style.top = (br.bottom + 4) + 'px';
    list.style.right = Math.max(8, window.innerWidth - br.right) + 'px';
    list.classList.add('show');
    list.querySelectorAll('.tab-overflow-item').forEach(item => {
      // 第2轮盲测实锤：⋮ 列表项右键无反应（抽屉列表有）——挂同一统一菜单。
      // 第3轮盲测：右键时保持列表开着（连续对多项右键不必重开）；点菜单项
      // 后由 document click 兜底收起（操作完成）
      item.oncontextmenu = e => {
        e.preventDefault();
        e.stopPropagation();
        _tabCtxMenu(e.clientX, e.clientY, item.dataset.pid);
      };
      item.onclick = e => {
        const closeEl = e.target.closest('[data-close]');
        if (closeEl) {
          e.stopPropagation();
          _tabClose(closeEl.dataset.close);
          buildList();
          // 盲测实锤：列表里关掉最后一个 tab 后 ⋮ 残留旧计数（"⋮ 1"）——
          // rAF/interval 在后台节流时兜底不可靠，关闭路径同步刷一次
          if (!Object.keys(connections).some(k => connections[k] && connections[k].tab)) {
            close();
            checkOverflow();
          }
          return;
        }
        const pinEl = e.target.closest('[data-pin]');
        if (pinEl) {
          e.stopPropagation();
          _tabTogglePin(pinEl.dataset.pin);
          buildList();
          return;
        }
        switchTab(item.dataset.pid);
        close();
      };
    });
  }
  const close = () => { if (list) { list.remove(); list = null; } };
  btn.onclick = e => { e.stopPropagation(); if (list) close(); else buildList(); };
  // 第9轮缺陷2：冒泡监听被 ✕ handler 的 stopPropagation 拦截 → 改捕获+stop。
  // 第10轮缺陷1/2（高，上轮回归）：捕获监听把 _tabClose 的合成 click（点列表 ✕ →
  // 内部 closeEl.click()，target 在列表外）误判为外部点击——close+stop 拦死了
  // 关闭链（tab 关不掉、列表被关）；同理拦截右键菜单项动作（菜单残留）。
  // 放行两类：isTrusted=false 的程序化点击（内部逻辑链）；ctxMenu 弹开期间的
  // 菜单项点击（菜单交互优先，动作执行后自行收起）
  document.addEventListener('click', e => {
    if (!e.isTrusted) return;
    if (!list || list.contains(e.target) || e.target === btn) return;
    // a452（审计 P1）：胶囊 ✕ 在列表外，但它属于「关闭整组」这个危险动作的
    // 确认入口——被这里 close+stop 拦掉后要再点第二次才生效（第一次只收
    // 列表）。✕ 的事件交给它自己的 onclick 处理。
    if (e.target.closest && e.target.closest('.tab-drawer-x')) return;
    // a452（第二轮审计 P1）：同理放行**整个胶囊**。列表开着时点另一个胶囊，
    // 原来 close+stop 在捕获阶段吃掉事件，胶囊的 onclick 收不到 → 第一次
    // 点击只收起列表、不切 tab。这里只收列表，不 stopPropagation。
    if (e.target.closest && e.target.closest('.tab-drawer')) { close(); return; }
    close();
    const m = document.getElementById('ctxMenu');
    if (m && m.style.display === 'block' && m.contains(e.target)) return;
    e.stopPropagation();
  }, true);

  // 从抽屉栏 DOM 读当前胶囊序写回 _userGroupOrder（拖拽换序后调用；rebuild 按此渲染）
  _ovSyncGroupOrder = _syncGroupOrder;   // tab-drag v2 胶囊换序后同步组序
  function _syncGroupOrder() {
    _userGroupOrder.length = 0;
    document.querySelectorAll('.tab-drawer-bar .tab-drawer').forEach(d =>
      _userGroupOrder.push(d.dataset.group));
  }

  // ===== 抽屉模式渲染 =====
  let drawerBar = null;
  let _lastSig = '';   // 渲染签名：防 MutationObserver 自触发死循环
  function _sig() {
    const parts = [];
    for (const pid in connections) {
      const c = connections[pid];
      if (!c || !c.tab) continue;
      parts.push(pid + ':' + _groupOf(c) + ':' + (_pinned.has(pid) ? 1 : 0));
    }
    return _tabMode + '|' + activePortId + '|' + parts.join(',');
  }
  function rebuild(force) {
    // 先清死 pid：关闭的固定 tab 残留 _pinned（串口 pid 稳定可重合——重开
    // 同名串口会被旧 pin 命中，出现"无圆点却不进抽屉组"的怪状态）
    for (const p of _pinned) if (!connections[p]) _pinned.delete(p);
    _mruSync();   // 清掉已关 pid、补新 tab（追加末尾）
    const sig = _sig();
    if (!force && sig === _lastSig) return;
    _lastSig = sig;
    // 清旧抽屉。先救出住在栏内的 tab（用户拖进胶囊间的单例）——旧栏 remove
    // 会连带丢弃它们。记录每个 tab 的锚胶囊（其前面最近的组，null=在首个
    // 胶囊前），新栏建成后精确放回同组胶囊之后——用户拖的粒度（哪个胶囊
    // 前/后）跨 rebuild 保真
    let _barResidents = [];
    if (drawerBar) {
      _barResidents = [...drawerBar.querySelectorAll('.tab')].map(t => {
        let g = null, el = t;
        while ((el = el.previousElementSibling)) {
          if (el.classList.contains('tab-drawer')) { g = el.dataset.group; break; }
        }
        return { t, g };
      });
      _barResidents.forEach(({ t }) => tabsEl.insertBefore(t, drawerBar.nextSibling));
      drawerBar.remove(); drawerBar = null;
    }
    // 显示/隐藏原生 tab。只隐藏「已注册 connections」的——hex-diff 的
    // 二进制对比"计算中"临时 tab 不注册 connections（算完自移除），
    // 无条件隐藏会让它在抽屉模式下凭空消失（平铺模式可见，行为退化）
    const isDrawer = _tabMode === 'drawer';
    const _cnt = _kindCount();
    tabsEl.querySelectorAll('.tab').forEach(t => {
      const pid = t.dataset.portId;
      const known = pid && connections[pid];
      // 单例 kind / 同类独苗不隐藏——直接平铺，一点即达
      const single = known && _isFlat(_groupOf(connections[pid]), _cnt);
      t.style.display = (isDrawer && known && !single && !_pinned.has(pid)) ? 'none' : '';
    });
    if (!isDrawer) { checkOverflow(); return; }

    // 建抽屉栏
    drawerBar = document.createElement('div');
    drawerBar.className = 'tab-drawer-bar';
    const groups = {};
    const order = [];
    for (const pid in connections) {
      const c = connections[pid];
      if (!c || !c.tab || _pinned.has(pid)) continue;
      const g = _groupOf(c);
      if (_isFlat(g, _cnt)) continue;   // 单例 / 同类独苗不进抽屉（平铺直达）
      if (!groups[g]) { groups[g] = []; order.push(g); }
      groups[g].push(pid);
    }
    // 用户拖过的组按 _userGroupOrder 排（位置不变量），未拖过的新组按默认类型序附后
    order.sort((a, b) => {
      const ia = _userGroupOrder.indexOf(a), ib = _userGroupOrder.indexOf(b);
      if (ia !== -1 && ib !== -1) return ia - ib;
      if (ia !== -1) return -1;
      if (ib !== -1) return 1;
      return _groupOrder(a) - _groupOrder(b);
    });
    order.forEach(g => {
      const pids = groups[g];
      const active = pids.find(p => p === activePortId);
      const activeLbl = active && connections[active] && connections[active].meta ?
        connections[active].meta.label || '' : '';
      const btn = document.createElement('div');
      btn.className = 'tab-drawer' + (active ? ' active' : '');
      btn.dataset.group = g;
      // 第7轮盲测P2：title 只挂 active span 时，窄视口让位态 span 宽 0——悬停
      // 胶囊任何位置都无 tooltip。挂胶囊整体：有活跃名显名，无则显组名
      // 第9轮盲测缺陷5（低）：title 只有活跃名——窄形态只剩 title 时丢类型/数量
      // 信息。改为完整语义：类型名 · N 个 · 活跃：xxx
      btn.title = _groupLabel(g) + ' · ' + pids.length + ' 个' + (activeLbl ? ' · 活跃：' + activeLbl : '');
      btn.innerHTML =
        `<span class="tab-drawer-icon">${_groupIcon(g)}</span>` +
        `<span class="tab-drawer-label">${esc(_groupLabel(g))}</span>` +
        `<span class="tab-drawer-count">${pids.length}</span>` +
        // 第4轮盲测：活跃名不用 JS slice 硬砍（"root@10.0.0."即 12 字符截断产物，
        // 无省略号）——完整交给 CSS（max-width:130px + ellipsis），title 悬浮看全名
        (activeLbl ? `<span class="tab-drawer-active" title="${esc(activeLbl)}">${esc(activeLbl)}</span>` : '') +
        // 用户需求：胶囊自带 ✕ = 关掉该组全部标签（一次总确认，不再逐 tab 弹窗）
        `<span class="tab-drawer-x" title="关闭全部「${esc(_groupLabel(g))}」标签页">✕</span>`;
      // 点击 → 分组下拉
      btn.onclick = e => {
        e.stopPropagation();
        buildGroupList(g, pids, btn);
      };
      const xEl = btn.querySelector('.tab-drawer-x');
      // 阻止从 ✕ 发起胶囊拖拽：本体 draggable=true 时，从子元素按下也会起拖
      // （dragstart 的 target 会冒到胶囊）——按下期间临时摘掉 draggable，松手恢复
      xEl.onmousedown = e => {
        e.stopPropagation();
        btn.draggable = false;
        const restore = () => {
          btn.draggable = true;
          document.removeEventListener('mouseup', restore);
        };
        document.addEventListener('mouseup', restore);
      };
      xEl.onclick = e => {
        e.stopPropagation();
        e.preventDefault();
        _drawerCloseGroup(g);
      };
      // 拖拽已并入 tab-drag v2 容器级（吸附+指示线+胶囊换序+tab 落胶囊前后
      // +固定区挡板），此处仅预置 draggable（发起拖拽的前提）
      btn.draggable = true;
      drawerBar.appendChild(btn);
    });
    // 插到右缘 sticky 区（tab-bar-actions/⋮）之前——与所有 tab 的插入位一致
    const anchor = tabsEl.querySelector('.tab-bar-actions') || btn;
    // L1（a309R3 第2轮）：一个可分组都没有时不建空抽屉栏——空 bar 虽 0x0
    // 不可见，但 flex margin 仍占 4px 幽灵间隙，且选择器语义污染
    if (!order.length) { drawerBar = null; checkOverflow(); return; }
    tabsEl.insertBefore(drawerBar, anchor);
    // 栏内居民放回：锚组胶囊之后（组已消失的放栏后）——精确还原用户放置。
    // a299 关键：正序插同一锚点会反转相对顺序（[claude,计算器] 都 insertBefore
    // 到 serial 后 → 先插 claude 再插计算器顶到它前面 = 点击 tab 触发 rebuild 后
    // "计算器/claude"跳变的根因）。倒序插（后进先出）保持原相对顺序
    for (let i = _barResidents.length - 1; i >= 0; i--) {
      const { t, g } = _barResidents[i];
      if (!t.isConnected) continue;   // 居民已被关掉
      const cap = g !== null
        ? drawerBar.querySelector('.tab-drawer[data-group="' + CSS.escape(g) + '"]')
        : drawerBar.querySelector('.tab-drawer');   // 原"首个胶囊前"→新首个胶囊前
      if (cap) drawerBar.insertBefore(t, g !== null ? cap.nextSibling : cap);
      else tabsEl.insertBefore(t, drawerBar.nextSibling);
    }
    // 平铺 tab（单例 + 同类独苗）保证在抽屉栏之前（视觉序：固定区 → 平铺 → 抽屉）。
    // 用户实锤：原判断 nextSibling !== drawerBar 要求单例「紧贴」抽屉栏——
    // 每次切换 tab 的 rebuild 都把拖拽过的单例按打开序强制归位（claude 拖到
    // 第三位，切个 tab 就跳回第一）。改为只判断「是否在抽屉栏之前」：
    // 在前就不动（用户拖拽序保留），仅落在栏后的（新开的）才挪到栏前
    for (const pid in connections) {
      const c = connections[pid];
      if (!c || !c.tab || _pinned.has(pid) || !_isFlat(_groupOf(c), _cnt)) continue;
      if (c.tab.dataset.userPlaced) continue;   // 用户手动放过的（拖到胶囊前后）不动
      // 在位 = 在抽屉栏之前 或 在抽屉栏内部（用户拖进栏内的不许被 rebuild 拽出；
      // compareDocumentPosition 对祖先返回 PRECEDING|CONTAINS 而非 FOLLOWING，需先判 contains）
      const insideBar = drawerBar.contains(c.tab);
      const alreadyBefore = insideBar ||
        (c.tab.compareDocumentPosition(drawerBar) & Node.DOCUMENT_POSITION_FOLLOWING);
      if (!alreadyBefore) tabsEl.insertBefore(c.tab, drawerBar);
    }
    checkOverflow();
  }

  // 分组下拉（点抽屉弹出该组的 tab 列表）
  // 注：所有关闭路径统一走 _groupCloseList，保证 document 监听必摘除
  // （旧写法 null 判定后监听永不自摘，开 N 次漏 N 个）
  let groupList = null, _groupDocClose = null;
  function _groupCloseList() {
    if (groupList) { groupList.remove(); groupList = null; }
    if (_groupDocClose) { document.removeEventListener('click', _groupDocClose); _groupDocClose = null; }
  }
  function _groupRenderItems(group, anchorEl) {
    // 锚点防脱离：✕/📌 分支里 _tabClose→switchTab→rebuild 或 _tabTogglePin→rebuild(true)
    // 都会重建 drawerBar，旧抽屉按钮随即脱离 DOM——此时 getBoundingClientRect()
    // 返回全 0，列表会闪跳到屏幕左上角。脱离即关列表（与 MutationObserver 兜底一致）
    if (!anchorEl || !anchorEl.isConnected) { _groupCloseList(); return; }
    const pids = _mruOrder(Object.keys(connections).filter(p => {
      const c = connections[p];
      return c && c.tab && !_pinned.has(p) && _groupOf(c) === group;
    }));
    if (!pids.length) { _groupCloseList(); return; }
    groupList.dataset.group = group;
    groupList.innerHTML = `<div class="tab-overflow-group">${esc(_groupLabel(group))} · ${pids.length}</div>` +
      pids.map(pid => {
        const c = connections[pid];
        const lbl = (c && c.meta && c.meta.label) || pid;
        const act = pid === activePortId ? ' active' : '';
        const pin = _pinned.has(pid) ? ' pinned' : '';
        return `<div class="tab-overflow-item${act}${pin}" data-pid="${esc(pid)}">` +
          `<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(lbl)}</span>` +
          `<span class="ov-pin" data-pin="${esc(pid)}" title="${_pinned.has(pid) ? '取消固定' : '固定到标签栏'}">${ICO16.pin}</span>` +
          `<span class="ov-close" data-close="${esc(pid)}" title="关闭">✕</span></div>`;
      }).join('');
    const br = anchorEl.getBoundingClientRect();
    groupList.style.top = (br.bottom + 4) + 'px';
    groupList.style.left = Math.max(4, Math.min(br.left, window.innerWidth - 260)) + 'px';
    groupList.querySelectorAll('.tab-overflow-item').forEach(item => {
      // 盲测实锤：抽屉模式下 tab 全隐藏，文件类 tab 的对比入口不可达——
      // 列表项右键挂同一统一菜单（tab 上右键的完整等价物）。
      // 第3轮盲测：右键时保持列表开着（与 ⋮ 列表一致）；点菜单项后由
      // _groupDocClose 兜底收起
      item.oncontextmenu = e => {
        e.preventDefault();
        e.stopPropagation();
        _tabCtxMenu(e.clientX, e.clientY, item.dataset.pid);
      };
      item.onclick = e => {
        const closeEl = e.target.closest('[data-close]');
        if (closeEl) {
          e.stopPropagation();
          _tabClose(closeEl.dataset.close);
          // 异步关闭（脏确认）后 MutationObserver 兜底刷新；先同步刷一次
          const g = groupList ? groupList.dataset.group : null;
          const anc = anchorEl;
          if (g) _groupRenderItems(g, anc);
          rebuild();
          return;
        }
        const pinEl = e.target.closest('[data-pin]');
        if (pinEl) {
          e.stopPropagation();
          const g = groupList ? groupList.dataset.group : null;
          const anc = anchorEl;
          _tabTogglePin(pinEl.dataset.pin);
          // 固定后该 pid 移出本组：组空则关列表，否则重渲（锚点仍是原抽屉）
          if (groupList && g) _groupRenderItems(g, anc);
          return;
        }
        switchTab(item.dataset.pid);
        _groupCloseList();
      };
    });
  }
  function buildGroupList(group, pids, anchorEl) {
    if (groupList && groupList.dataset.group === group) { _groupCloseList(); return; }
    _groupCloseList();
    groupList = document.createElement('div');
    groupList.className = 'tab-overflow-list show';
    document.body.appendChild(groupList);
    _groupRenderItems(group, anchorEl);
    // 第9轮缺陷2 同锤 + 第10轮缺陷1/2 同修：合成点击与菜单交互放行（见上方 ⋮ 列表监听注释）
    _groupDocClose = e => {
      if (!e.isTrusted) return;
      if (!groupList || groupList.contains(e.target)) return;
      // a452（审计 P1）：点同一胶囊的 ✕ 时别先收下拉再吃掉事件
      if (e.target.closest && e.target.closest('.tab-drawer-x')) return;
      // a563（用户实锤「点击展开，再点击不能收起」）：胶囊本体点击放行
      // **且不预关**——原先这里先 _groupCloseList() 再放行，胶囊自己的
      // onclick → buildGroupList 看到列表已空立即重开，同组切换收起分支
      // （buildGroupList 开头的 toggle）永远轮不到执行，表现=关了又瞬间
      // 开（所有抽屉同病）。现在完全交给 buildGroupList：同组=切换收起，
      // 异组=关旧开新（一次点击直达，无需先收再点）。
      if (e.target.closest && e.target.closest('.tab-drawer')) return;
      _groupCloseList();
      const m = document.getElementById('ctxMenu');
      if (m && m.style.display === 'block' && m.contains(e.target)) return;
      e.stopPropagation();
    };
    setTimeout(() => document.addEventListener('click', _groupDocClose, true), 0);
  }

  // switchTab 时更新抽屉显示（由 terminal-core.js 调用）
  _tabDrawerUpdate = () => rebuild();

  // 连接增删时重渲染 + 刷新打开中的下拉（脏确认等异步关闭后列表不残留）
  new MutationObserver(() => requestAnimationFrame(() => {
    rebuild();
    if (list) buildList();
    if (groupList) {
      // 抽屉本体已重建，锚点失效——直接关（用户重开一次即可，避免悬浮错位）
      _groupCloseList();
    }
  })).observe(tabsEl, { childList: true });
  // 第9轮盲测缺陷1（高）：1280→400 直达时 resize 瞬间 checkOverflow 读到侧栏
  // transition（width .3s）中间态算错 has/tight → ⋮ 误隐藏；2s interval 虽会
  // 兜底但前台有 2s 空窗（盲测环境 interval 被宿主节流则"持续丢失"）。
  // resize 后 400ms（transition 完成）补一脚同步真值
  window.addEventListener('resize', () => { checkOverflow(); setTimeout(checkOverflow, 400); });
  // 第9轮盲测缺陷4（低）：Esc 能关右键菜单却关不掉 ⋮/抽屉列表——行为统一
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') { if (list) close(); if (groupList) _groupCloseList(); }
  });
  setInterval(checkOverflow, 2000);
  checkOverflow();
})();

// ---- 通用切换（自 terminal-core.js 迁入）----

function switchTab(portId, auto) {
  // 全盘模块化阶段 3（M1）：各 tab 类型的切换联动改走注册表钩子（见
  // web/js/core/tabs.js）。原来是包装链——harness/shell.js 与 web-panel.js 各自
  // 读走 window.switchTab 再覆盖，靠加载顺序叠成三层；import 绑定只读后
  // 覆盖不成立。守卫在核心**之前**（此刻 activePortId 仍是旧值，等价原包装
  // 的前置段），跟随在核心**之后**（原 web-panel 包装的后置段）。
  // 每次调用一帧：守卫 ↔ 跟随之间要传的中间值写在这里（见 runSwitchGuards）
  const frame = {};
  runSwitchGuards(portId, auto, frame);
  // 来路记录（v4.1：关闭当前 tab 应回「来时的 tab」而非排序首位——claude
  // 会话 + 已开文件的组合下，关 diff 后回排序首位会顶到文件 tab，用户实锤
  // 回不到 claude 界面）。只在真实切换且旧 tab 仍存活时记录（关 tab 回切时
  // 旧 active 已出册，天然不污染）
  if (typeof activePortId !== 'undefined' && activePortId !== portId &&
      connections[activePortId]) {
    setTabBack(activePortId);
  }
  set_activePortId(portId);
  // 抽屉/⋮ 列表按最近访问排序：用户切到该 tab 就刷新时间戳（MRU）。
  // a452（审计 P2）：自动回切（如关后台 tab 后切到 remaining[0]）不算
  // 「用户访问过」——否则关一个后台 tab 会把无关的编辑器 tab 顶到最前。
  if (!auto && _tabTouch) _tabTouch(portId);
  // 标签
  tabs.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.portId === portId));
  // 终端区
  termArea.querySelectorAll('.term-area').forEach(w => w.style.display = w.dataset.portId === portId ? 'flex' : 'none');
  // 侧边栏
  portList.querySelectorAll('.port-item').forEach(p => p.classList.toggle('active', p.dataset.portId === portId));

  // a286: 抽屉模式下更新各分组头的显示（活跃 tab 名显示在抽屉上）
  if (_tabDrawerUpdate) _tabDrawerUpdate(portId);

  // 切换后重新 fit 并聚焦 xterm（等 display:flex 生效后再 fit，否则算出 0 尺寸）
  const conn = connections[portId];
  if (conn) {
    // 全盘模块化阶段 3（M1）：按类型的激活联动由各类型在注册表上登记
    // （log 重渲虚拟列表 / editor 聚焦 + 磁盘改动检测 / vcs 按需刷新）——
    // 原来 switchTab 里逐个 kind 写死调用，终端核心因此反向依赖三个
    // 后加载的业务模块。未登记 onActivate 的类型走通用终端 fit + focus。
    const spec = tabKindSpec(conn.meta.kind);
    if (spec && typeof spec.onActivate === 'function') {
      spec.onActivate(conn);
    } else {
      requestAnimationFrame(() => requestAnimationFrame(() => {
        try { conn._safeFit ? conn._safeFit() : conn.fit.fit(); } catch(e){}
        try { conn.term.focus(); } catch(e){}
      }));
    }
    // harness tab：无 xterm（纯 DOM 聊天流），切回时聚焦输入框（claude-harness.js 注入 onResumePoll）
    if (conn.meta.kind === 'harness' && typeof conn.onResumePoll === 'function')
      conn.onResumePoll();
    // 带轮询的面板（proxy / 可选模块的面板）：切回时恢复轮询（切走时面板自己停；
    // onResumePoll 由各自面板注入）。不按类型点名——登记了 onResumePoll 的就调：
    // a672 实锤过漏登记一种类型会让它切走再切回后状态永久冻结。harness 上面
    // 已经调过，不重复。
    if (conn.meta.kind !== 'harness' && typeof conn.onResumePoll === 'function')
      conn.onResumePoll();
  }
  runSwitchFollows(portId, auto, frame);
}

// ============================================================
// （以下自 tab-drag.js 并入——全盘模块化阶段 3 M1：tab 拖拽排序属于 tab
//  系统，原来单独成文件且只依赖 util / 本文件；7 个建 tab 的模块都直接
//  调它的 _initTabDrag，是依赖图里的一条条向前边）
// ------------------------------------------------------------
// ============================================================
// tab 拖拽排序 v2（用户实锤：v1 手感极差——事件绑在每个 tab 上，必须贴着
// 目标才能拖，间隙/胶囊区无反馈，指示线也没有）。
// v2 = 浏览器级手感：
//   - 容器级委托（#tabs 一次绑定）：拖动经过整个 tab 栏任何位置都有反馈；
//   - 最近间隙吸附：按鼠标 x 找最近的"可落点元素边缘"（tab + 抽屉胶囊都算），
//     不需要精确贴着某个元素——拖到两个 tab 之间的空隙照样吸附落点；
//   - 指示线常显 + 发光脉冲动画（所见即所得的落点）；
//   - 固定区挡板保留（未固定源拖进固定簇 → 自动挡到固定组后，指示线也
//     显示真实落点，不骗用户）；
//   - 胶囊作为一等落点（tab 可拖到任意胶囊前/后，与 a286R20 行为一致）。
// ============================================================
const _tabDrag = { el: null, marker: null };   // marker = 当前指示线挂在哪个元素+哪侧

// 可落点元素：可见的 tab + 抽屉胶囊（pinned tab 位置由挡板接管，仍可作为
// 视觉锚点——真实落点会被挡板修正并同步指示线）
function _dragDroppables() {
  return [...tabs.querySelectorAll('.tab, .tab-drawer')].filter(el => {
    if (el === _tabDrag.el) return false;
    const r = el.getBoundingClientRect();
    return el.style.display !== 'none' && r.width > 0;
  });
}

// 吸附判定：鼠标 x → 最近的元素边缘（返回 {el, before}）
function _dragSnap(clientX) {
  const els = _dragDroppables();
  if (!els.length) return null;
  let best = null, bestDist = Infinity;
  for (const el of els) {
    const r = el.getBoundingClientRect();
    // 每个元素两个候选边缘：左（before）/右（after），取全栏最近
    for (const [x, before] of [[r.left, true], [r.right, false]]) {
      const d = Math.abs(clientX - x);
      if (d < bestDist) { bestDist = d; best = { el, before }; }
    }
  }
  return best;
}

// 挡板修正：未固定源要落进固定簇 → 真实落点 = 最后一个固定 tab 之后
function _dragGuard(src, snap) {
  if (!snap) return snap;
  // L2（a309R3 第2轮审查）：胶囊源只认抽屉栏内锚点——拖到主栏 tab 前后时
  // 指示线宣称可落，drop 实际却归位到栏首（误导）。锚不在栏内 → 无落点，
  // 指示线隐藏 + drop 无操作
  if (src.classList.contains('tab-drawer') && !(snap.el.closest && snap.el.closest('.tab-drawer-bar'))) return null;
  if (src.classList.contains('pinned') || !snap.el.classList.contains('tab')) return snap;
  // 目标是固定 tab（无论前/后半）→ 挡到最后固定后。
  // 注意：src 自己可能带 pinned 类（拖动中 unpin 竞态）——只挡真 pinned 目标
  if (snap.el.classList.contains('pinned') && snap.el !== src) {
    const pinned = [...tabs.querySelectorAll('.tab.pinned')].filter(p => p !== src);
    const last = pinned[pinned.length - 1];
    if (last) return { el: last, before: false, guarded: true };
  }
  return snap;
}

// 指示线渲染（清除旧的，挂新的；容器级重画代替 v1 的 per-tab 切换）
function _dragMarker(snap) {
  document.querySelectorAll('.drop-before, .drop-after').forEach(t =>
    t.classList.remove('drop-before', 'drop-after'));
  _tabDrag.marker = null;
  if (!snap) return;
  snap.el.classList.add(snap.before ? 'drop-before' : 'drop-after');
  _tabDrag.marker = snap;
}

// 执行落位。用户实锤三炸点：
//   ① snap.el 是抽屉胶囊（drawerBar 的子节点，不是 tabs 直接子级）——
//     tabs.insertBefore(src, 胶囊) 直接 NotFoundError → 拖进抽屉中间永远失败；
//   ② snap.el.nextSibling 为 null（末尾胶囊后半）→ insertBefore(src, null)
//     = appendChild，tab 被追加到 tabs 末尾——排到 ⋮ 按钮后面去了；
//   ③ 锚点是【已在抽屉栏内部的 tab】（如 claude 拖进栏后，计算器再拖到它前后）
//     —— a293 只判了胶囊，栏内 tab 走 tabs 分支被 ref 归一弹回 actions 前，
//     表现为"拖到串口后面不行"。
// 修：锚在 drawerBar 内（无论胶囊还是 tab）→ 一律落进栏内 + userPlaced 标
function _dragCommit(src, snap) {
  if (!snap) return false;
  const anchorEl = snap.el;
  const anchorBar = anchorEl.closest ? anchorEl.closest('.tab-drawer-bar') : null;
  if (anchorBar) {
    // 胶囊或栏内 tab 锚点：在锚所在容器内落位（顺序与指示线所见一致）
    anchorBar.insertBefore(src, snap.before ? anchorEl : anchorEl.nextSibling);
    src.dataset.userPlaced = '1';   // rebuild 的单例归位循环绕行（位置只认用户的手）
    _tabManualOrder();
    return true;
  }
  // tabs 直接子级锚点：ref 归一（null/异层级 → tab-bar-actions 之前，绝不 appendChild）
  let ref = snap.before ? anchorEl : anchorEl.nextSibling;
  if (!ref || ref.parentNode !== tabs) ref = tabs.querySelector('.tab-bar-actions');
  if (!ref) return false;   // 连 actions 都没有（异常布局）——放弃落位不炸
  tabs.insertBefore(src, ref);
  _tabManualOrder();
  return true;
}

let _dragInited = false;
function _initTabDrag(tab) {
  // 各模块创建 tab 时调用（传参）——draggable 必须预置才能发起拖拽
  if (tab) tab.draggable = true;
  if (_dragInited) return;
  _dragInited = true;
  const cont = document.getElementById('tabs');
  if (!cont) return;

  cont.addEventListener('dragstart', e => {
    const el = e.target.closest('.tab, .tab-drawer');
    if (!el) return;
    _tabDrag.el = el;
    __tabDragSrc = el.classList.contains('tab') ? el : null;   // 仅 tab（util 兼容）
    el.classList.add('dragging');
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = 'move';
      try { e.dataTransfer.setData('text/plain', el.dataset.portId || el.dataset.group || ''); } catch(_) {}
    }
  });

  cont.addEventListener('dragend', e => {
    __tabDragSrc = null;
    // a296 真凶修复：drop 处理器已把 _tabDrag.el 置 null——若只依赖它清 dragging，
    // 类永远残留（opacity:0.4 半透明压住 active 高亮 = 用户实锤"claude 高亮有问题"）。
    // 双保险：_tabDrag.el + 事件目标链 + 全栏兜底扫拖拽类
    const t = (e.target && e.target.closest ? e.target.closest('.tab, .tab-drawer') : null);
    if (_tabDrag.el) _tabDrag.el.classList.remove('dragging');
    if (t) t.classList.remove('dragging');
    document.querySelectorAll('.dragging').forEach(x => x.classList.remove('dragging'));
    _dragMarker(null);
    _tabDrag.el = null;
  });

  // 容器级 dragover：任何位置都可放——吸附 + 指示线实时跟随
  cont.addEventListener('dragover', e => {
    // a237 P3：拖拽中源被关（dragend 不触发）——脱离文档即清态
    if (_tabDrag.el && !_tabDrag.el.isConnected) {
      _tabDrag.el = null; _dragMarker(null);
    }
    if (!_tabDrag.el) return;
    e.preventDefault();               // 持续 preventDefault → drop 可触发
    // 合成 DragEvent 无 dataTransfer（自动化测试）——真实拖拽必有，防御即可
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
    const snap = _dragGuard(_tabDrag.el, _dragSnap(e.clientX));
    // 只在落点变化时重画（避免每帧 DOM 抖动）
    if (!_tabDrag.marker ||
        _tabDrag.marker.el !== (snap && snap.el) ||
        _tabDrag.marker.before !== (snap && snap.before)) {
      _dragMarker(snap);
    }
  });

  cont.addEventListener('drop', e => {
    e.preventDefault();
    if (!_tabDrag.el) return;
    const src = _tabDrag.el;
    const snap = _dragGuard(src, _dragSnap(e.clientX));
    let ok = false;
    if (src.classList.contains('tab-drawer')) {
      // 胶囊换序：限制在抽屉栏内（防 rebuild 冲掉），落位后同步用户组序
      const bar = document.querySelector('.tab-drawer-bar');
      if (snap && bar && snap.el !== src) {
        bar.insertBefore(src, bar.contains(snap.el) ? (snap.before ? snap.el : snap.el.nextSibling) : bar.firstChild);
        if (typeof _ovSyncGroupOrder === 'function') _ovSyncGroupOrder();
        ok = true;
      }
    } else {
      ok = _dragCommit(src, snap);
      // tab 落进抽屉栏内（胶囊间）→ 打用户放置标（a286R20 语义：rebuild 归位绕行）
      if (ok && snap && snap.el.classList.contains('tab-drawer')) src.dataset.userPlaced = '1';
    }
    _dragMarker(null);
    if (_tabDrag.el) _tabDrag.el.classList.remove('dragging');   // dragend 可能不来（drop 到自定义目标），此处先清
    _tabDrag.el = null;
    __tabDragSrc = null;
  });
}

let _tabOrderManual = false;   // 用户拖过一次后 true（refreshSidebar 已退役但保留语义）
function _tabManualOrder() { _tabOrderManual = true; }
function _maybeResetTabOrder() {
  if (!document.querySelector('#tabs .tab')) _tabOrderManual = false;
}


// pin 是用户的顺序意图，固定/取消固定后要让手动排序生效（监听在 _tabTogglePin 里触发）
onPinChanged(_tabManualOrder);

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
  export { registerTabKind, registerTabGroup, switchTab, _initTabDrag, _tabManualOrder, tabKindSpec, addSwitchGuard, addSwitchFollow, addEditorCloseGuard };
export { addTabMenuItems, onPinChanged as onTabPinChanged, runSwitchGuards, runSwitchFollows, runEditorCloseGuards, runPinListeners as runTabPinListeners, groupClose as tabGroupClose, tabMenuItems };
export { setDefaultGroupClose as setDefaultTabGroupClose, setEditorClose, tabClose, addTabDisposed, runTabDisposed, setTabBack, takeTabBack, setEditorStatText };
export { editorStatText, setPathTail, pathTail, extendTabKind, tabKindApi, tabDispose, _tabSetMode, _tabGetMode };
export { groupClose };
