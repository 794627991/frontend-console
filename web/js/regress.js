// web/js/regress.js —— 回归测试的受控入口（全盘模块化阶段 3）
//
// **生成物**：node tools/js-tooling/run.mjs regress（名单 = tests/regression/*.py 里
// 对界面函数的取用——`window.X` 字面与裸名——∩ 模块导出名）。不要手改；改了回归
// 脚本的取用或源码的导出名，重新生成。tests/test_js_tooling.py 用 --check 钉着它与
// 名单一致。
//
// 全盘模块化后模块导出不再上 window，这里把回归取用的名字显式挂回去。
// 只在回归页加载：页面带 ?regression=1 时 index.html 内联脚本置
// window.__FC_REGRESSION，main.js 据此动态 import 本文件。正常使用的页面
// 不加载——这是模块导出回到 window 的唯一出口。
//
// 取值一律走 getter：import 进来的是 live binding，{ X } 这种对象字面量会在
// 本文件求值时把值凝固住（_hgFlow 这类随后会被 set_xxx 改写的状态就取不到
// 当前值）。原来是存取器 / 全局 let 的名字再配 setter，写入经定义方的 set_xxx。
import { switchTab } from './core/tabs.js';
import { connections } from './core/util.js';
import { buildDiffViewerTab } from './editor/diff-viewer.js';
import { closeEditorTab, openFileSmart } from './editor/editor.js';
import { buildHexViewerTab } from './editor/hex-viewer.js';
import { NavJump } from './editor/nav.js';
import { nnBindWikiClick, nnExportMd } from './editor/notes-nav.js';
import { tsSearchIn } from './editor/tree-search.js';
import { _HG } from './harness/base.js';
import { newChat, send, stopGen } from './harness/chatctl.js';
import { buildClaudeHarnessTab } from './harness/main.js';
import { toBottom } from './harness/scrollbtm.js';
import { switchTo } from './harness/sessions.js';
import { _hgFlow, _hgInput } from './harness/state.js';
import { set__hgFlow, set__hgInput } from './harness/state.js';
import { buildProxyTab } from './net/proxy-panel-ctl.js';
import { openSettingsPanel } from './sys/settings.js';
import { closeConnection } from './term/sidebar.js';
import { _vcsBranchDialog, _vcsStashDialog, _vcsTagsDialog } from './vcs/vcs-git-ops.js';
import { VCS, _vcsActivate, _vcsHistClose, _vcsHistOpen, _vcsReload } from './vcs/vcs-panel.js';

const LIVE = [
  'NavJump',
  'VCS',
  '_HG',
  '_hgFlow',
  '_hgInput',
  '_vcsActivate',
  '_vcsBranchDialog',
  '_vcsHistClose',
  '_vcsHistOpen',
  '_vcsReload',
  '_vcsStashDialog',
  '_vcsTagsDialog',
  'buildClaudeHarnessTab',
  'buildDiffViewerTab',
  'buildHexViewerTab',
  'buildProxyTab',
  'closeConnection',
  'closeEditorTab',
  'connections',
  'newChat',
  'nnBindWikiClick',
  'nnExportMd',
  'openFileSmart',
  'openSettingsPanel',
  'send',
  'stopGen',
  'switchTab',
  'switchTo',
  'toBottom',
  'tsSearchIn',
];
// 原来可写（存取器 / 全局 let）的名字：setter 转给定义方的写入口。这些名字是
// **惰性状态**（面板构建后才有值）——冷启动探针对它们只核属性存在，不核取值
const WRITABLE = {
  _hgFlow: set__hgFlow,
  _hgInput: set__hgInput,
};

// REG 对象：必须能按名字取到各 import 绑定的当前值——用 getter 映射
const REG = {
  NavJump: () => NavJump,
  VCS: () => VCS,
  _HG: () => _HG,
  _hgFlow: () => _hgFlow,
  _hgInput: () => _hgInput,
  _vcsActivate: () => _vcsActivate,
  _vcsBranchDialog: () => _vcsBranchDialog,
  _vcsHistClose: () => _vcsHistClose,
  _vcsHistOpen: () => _vcsHistOpen,
  _vcsReload: () => _vcsReload,
  _vcsStashDialog: () => _vcsStashDialog,
  _vcsTagsDialog: () => _vcsTagsDialog,
  buildClaudeHarnessTab: () => buildClaudeHarnessTab,
  buildDiffViewerTab: () => buildDiffViewerTab,
  buildHexViewerTab: () => buildHexViewerTab,
  buildProxyTab: () => buildProxyTab,
  closeConnection: () => closeConnection,
  closeEditorTab: () => closeEditorTab,
  connections: () => connections,
  newChat: () => newChat,
  nnBindWikiClick: () => nnBindWikiClick,
  nnExportMd: () => nnExportMd,
  openFileSmart: () => openFileSmart,
  openSettingsPanel: () => openSettingsPanel,
  send: () => send,
  stopGen: () => stopGen,
  switchTab: () => switchTab,
  switchTo: () => switchTo,
  toBottom: () => toBottom,
  tsSearchIn: () => tsSearchIn,
};

for (const name of LIVE) {
  const w = WRITABLE[name];
  Object.defineProperty(window, name, {
    configurable: true,
    get: () => REG[name](),
    set: w ? (v) => w(v) : undefined,
  });
}
// 就绪标志：探针与回归脚本等它，不再靠轮询某个 window.X 是否出现
window.__FC_REGRESS_READY__ = true;
