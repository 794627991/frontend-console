// web/js/main.js —— 前端的唯一入口（全盘模块化阶段 3.3）
//
// index.html 只引这一个模块。下面显式列出全部业务模块，顺序 = 原 index.html 的
// <script> 标签序（文档序）。ESM 的求值序由依赖图决定：每个模块的静态依赖先于
// 它求值，环上按 import 顺序——所以这里的顺序仍是「同一时刻谁先求值」的依据。
// 显式全列而不是只列 init.js，是为了两点：
//   1. 没被任何模块 import 的「纯副作用模块」（a11y、各查看器的自登记）也会加载；
//   2. 加载清单有单一真源——想看「界面到底由哪些文件组成」只看这里。
//
// 唯一不在这里的是 workerbase.js（fetch 重写基座）：它必须早于一切同步执行，
// 保持 index.html head 里的同步 classic 脚本。
//
// 模块之间一律静态 import / export（业务方向 → core 方向）；共享可变状态的写入
// 走定义方导出的 set_xxx(v)。模块导出不再挂 window——仍在 window 上的只有三类：
// 页面级全局（index.html 内联脚本）、MonacoEnvironment（Monaco 库要求的全局钩子）、
// openSettingsPanel（壳托盘菜单经 executeJavaScript 调的入口）。
// 回归测试要的表面由 regress.js 受控地挂回 window（见文件尾）。

// ---- 底座 ----
// 壳桥的唯一入口：零依赖，排在一切业务模块之前
import './core/shell.js';
// a261：全站 SVG 图标库（原在 head 里同步加载，「先于一切 UI 脚本」）
import './core/icons.js';
import './editor/monaco-bridge.js';
import './core/tabs.js';
// 通用确认弹窗（_ddConfirm / _edConfirm 自 settings.js / editor.js 迁入），只依赖 util 的 $
import './core/dialog.js';
// 文件分发注册表（「这个文件谁能开」「最近项怎么重开」），各查看器自己登记；零业务依赖
import './core/file-open.js';
import './editor/file-icons.js';
import './core/theme.js';
import './core/skin.js';
import './term/terminal-core.js';
import './editor/highlight.js';
import './term/history.js';
import './term/sidebar.js';
import './term/sidebar-resize.js';
import './editor/logs-modal.js';
import './term/replay.js';
import './term/search.js';

// ---- 指令总线与感知流 ----
// sense.js 拆三块——指令总线（core/sense.js，零业务依赖，各域登记处理者）/
// 感知流渲染（term/sense-panel.js）/ MCP 弹层（harness/mcp-pop.js，见 harness 段）
import './core/sense.js';
import './term/sense-panel.js';
import './term/analyze.js';
import './term/cmd-lib.js';
import './editor/log-viewer.js';
import './editor/ts-outline.js';

// ---- 查看器与编辑器 ----
import './editor/hex-viewer.js';
import './editor/hex-diff.js';
import './editor/diff-viewer.js';
import './editor/editor.js';
import './editor/notes-nav.js';
import './sys/settings.js';
import './net/tftp.js';
import './core/ctx-menu.js';
import './editor/file-tree.js';
import './editor/tree-fileops.js';
import './editor/nav.js';
import './editor/tree-search.js';
import './tools/bit-calc.js';

// ---- 版本控制 / 网页 / 代理 ----
import './vcs/vcs-panel.js';
import './vcs/vcs-git-ops.js';
import './net/web-panel.js';
import './net/proxy-panel.js';
import './net/proxy-usage.js';
import './harness/snip.js';

// a11y、win-controls、backend-log 是模块化一期（js-modularization 分支）的首批
// type="module" 叶片：当时的口径是「只收零表面 / 纯运行时表面的文件」（a11y 零挂载；
// win-controls 仅 window._hgWinState，Python 推送、晚于加载；backend-log 仅
// window.__backendLogToggle，排障直调），经典脚本对它们的依赖为零
// （tools/js_dep_graph.py + 逐名 grep 核实）。——以上是当时的形态；全盘模块化
// 阶段 3 起 window 挂载一律改为模块导出（排障入口的取法见各文件头注释）。
import './core/a11y.js';
// 文档渲染引擎（用户令 D01/D02/D04）：pptx 用 @aiden0z/pptx-renderer、xlsx 用
// @extend-ai/react-xlsx wasm 引擎，由 office-viewer.js 分发过来
import './doc/office-engine.js';
// 文档预览引擎（Step 2）：DocView.mount / 分屏文档标签 / 路径可点。
// ask-md 的 renderMd 与 harness main 的点击委托都要用它
import './doc/view/index.js';
import './doc/office-viewer.js';

// ---- Claude 接入界面 ----
// v3.0：claude-harness.js 拆分为 harness/ 21 文件——state/base 提供共享状态与基础表，
// main 最后组装 builder，shell 挂顶层外壳。这批文件之间是稠密环（ESM 合法），
// 正确性靠「模块求值期不取用环上成员」保证：只在函数体 / 事件回调里用。
import './harness/hgstate.js';
import './harness/state.js';
import './harness/base.js';
import './harness/ask-md.js';
import './harness/groups.js';
import './harness/subblk.js';
import './harness/relay.js';
import './harness/hist.js';
import './harness/tools.js';
import './harness/fx.js';
// v4proto 是浏览器 / Node 双环境模块（tests/test_v4proto.py 以 CJS 直接运行），
// 接口就是 window.V4P，不转 import / export；v4store 经副作用依赖它
import './harness/v4proto.js';
import './harness/v4store.js';
import './harness/v4bridge.js';
import './harness/v4main.js';
import './harness/histcache.js';
import './harness/sessions.js';
import './harness/panel.js';
import './harness/subpane.js';
import './harness/chatctl.js';
import './harness/input-fx.js';
import './harness/chips.js';
// MCP 弹层：排在 input-fx 之后、harness main 之前
import './harness/mcp-pop.js';
import './harness/managers.js';
import './harness/modal.js';
import './harness/main.js';
import './harness/shell.js';
import './harness/readonly.js';
import './harness/reducer.js';
import './harness/registry.js';
import './harness/store.js';
import './harness/skills.js';
import './res/resources.js';
import './core/win-controls.js';
import './core/backend-log.js';

// ---- 启动 ----
// 在线升级的前端界面（自 init.js 拆出；updater-ui.js 自身零导出）：早于 init.js 与 settings.js
// （两处挂载点都用 FC_UPDATE）
import './sys/updater-ui.js';
import './init.js';
// AI 浏览器：AI 用 CDP 操作网页时显示在 AI 会话右侧分屏（MCP 子页迁到 harness
// 输入卡「技能」旁）。挂在 body 的常驻舞台，不依赖别的模块的初始化
import './harness/ai-browser.js';
// 下载中心面板：sense.js 把下载帧转给它。放最后：只依赖顶栏按钮与 util 的
// showBanner / esc，不需要早于别的模块
import './net/downloads.js';

// 启动标志：整个模块图求值完成才走到这里——任一模块在求值期抛错，后面的模块与
// 这行都不会执行。index.html 的启动自检自愈脚本据此判断是否带 cache-bust 整页
// 重载一次（原判据是 window.ICO16 && window.$；模块导出不再上 window 后改用它）
window.__FC_BOOTED__ = true;

// 回归测试的受控入口：页面带 ?regression=1 时（index.html 内联脚本据此置
// window.__FC_REGRESSION）才加载，把 L1/L2/L3 经 CDP 取用的名字挂回 window。
// 正常使用的页面不加载它——这是模块导出回到 window 的唯一出口。
if (window.__FC_REGRESSION) {
  import('./regress.js').catch((e) => { console.error('[fc] regress.js 加载失败', e); });
}

// ---- 可选功能模块（发行版可裁剪）----
// 不静态 import：静态 import 一条，目录不在（发行版不带它）时整张
// 模块图都不求值、页面不可操作。这些模块的顶层只做登记（往核心的登记接口里登记
// 自己的按钮 / 页签元数据 / 文案），对加载时机没有同步要求；核心不认识具体的模块，
// 界面上属于某个可选模块的东西都由它自己登记进来，模块不在就没有。
// 目录在就加载、不在就跳过：源码形态与裁剪后的发行版用的是同一份入口。
// tests/test_trim_internal_features.py 钉着「静态 import 够不到这些目录」。
const OPTIONAL_MODULES = [
  { id: 'lanzi', load: () => import('./lanzi/panel.js') },
];
for (const m of OPTIONAL_MODULES) {
  m.load().catch((e) => {
    // 目录不在（发行版不带它）时浏览器只报「取不到模块」，是正常情形，记 info；
    // 模块在却加载 / 求值失败才是要查的，记 error
    const msg = (e && e.message) || String(e);
    if (/dynamically imported module/i.test(msg)) console.info('[main] 可选模块未带：' + m.id, msg);
    else console.error('[main] 可选模块加载失败：' + m.id, msg);
  });
}
