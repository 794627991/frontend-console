// ============================================================
// 文件分发注册表——「这个文件谁能开」「最近项怎么重开」（全盘模块化阶段 3，M3）
// ------------------------------------------------------------
// 两处枢纽原来直接认识各查看器：
//   ① editor.js 的 openFileSmart 里写死调 office-viewer.js 的
//      _officeKindOf / openOfficeFile——编辑器因此依赖文档域，而侧栏 /
//      导航又都经 openFileSmart 回到编辑器；
//   ② sidebar.js 的「最近」列表 openRecentItem 里写死调 diff / hex / log /
//      office 各查看器的 buildXxxTab——侧栏因此依赖编辑器域与文档域。
// 改成登记制：各查看器自己声明「我认哪些文件」；最近项的 file 分支整体由
// 编辑器（文件分发中心）承接。本文件零业务依赖。
//
// 另有「智能打开」入口（文件分发中心 openFileSmart）：文件树 / 树搜索 / 导航
// 都经它打开文件，登记处见文件下半部分。
// ============================================================

const _openers = [];        // { match(path), run(path) }，按登记顺序问
const _recent = new Map();  // 最近项 type → (it) => void

// op.match(path)：同步判定，返回真值表示这个文件归它开
// op.run(path)：打开；返回值原样透传给调用方（openFileSmart 要靠它区分
//               Promise / 真值 / 'cancelled'）
function registerFileOpener(op) {
  if (!op || typeof op.match !== 'function' || typeof op.run !== 'function')
    throw new Error('[file-open] registerFileOpener: 需要 { match, run }');
  _openers.push(op);
}
function fileOpenerFor(path) {
  for (let i = 0; i < _openers.length; i++) if (_openers[i].match(path)) return _openers[i];
  return null;
}

// 最近项重开：按最近项的 type 分派。连接类（serial / ssh / telnet / shell）
// 仍由 sidebar.js 自己处理；文件类由 editor.js 登记。没人认领就什么都不做
function onRecentOpen(type, fn) { _recent.set(type, fn); }
function openRecent(it) {
  const h = it && _recent.get(it.type);
  return h ? h(it) : undefined;
}

// ---- 智能打开：文件分发中心（全盘模块化阶段 3，M3）----
// openFileSmart 在 editor.js：按路径去重并定位行列，hex / 阅读器 / Office /
// 编辑器自动分流。文件树 / 树搜索 / 导航 / 代码跳转都要用它，而编辑器又要
// 调它们的树函数与跳转函数——原来是直接调 openFileSmart，于是成环。现在
// 编辑器在这里登记，调用方一律经 smartOpen；返回值原样透传（调用方要靠它
// 区分 true / false / 'cancelled' 与 Promise）。没登记返回 undefined——与
// 调用方原来的 `typeof openFileSmart === 'function'` 守卫同义
let _smartOpen = null;
function registerSmartOpener(fn) { _smartOpen = fn; }
function smartOpen(path, mode, opts) { return _smartOpen ? _smartOpen(path, mode, opts) : undefined; }

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { registerFileOpener, fileOpenerFor, onRecentOpen, openRecent, registerSmartOpener, smartOpen };
