// 文件对比面板（.editor 内工具条 + .diff-holder）的渲染层登记表与共用仓库。
// diff-viewer.js 在构建每个 diff 标签时各建一份仓库并经 diffShellApi.mount 挂载。
import { createStore } from '../core/store.js';

/** 一份 diff 标签的仓库：工具按钮激活态（内联 / 折行 / 折叠未变，各按钮自己的开关不在壳内联动）+ 信息栏。 */
export function newDiffStore() {
  return createStore({ inline: false, wrap: false, collapse: false, info: '对比中…', same: false, dirty: false });
}

export const diffShellApi = {
  mount: null,                      // (host, store, ctl) => { root, unmount }
  flush: (fn) => fn(),
};

/** 对比方式选择弹窗（#diffModeModal）的入口：在模块求值时由 diff-viewer-view.jsx 覆写（open 显示并记下 resolve，finish 收尾）。 */
export const diffModeApi = {
  open: null,
  finish: null,
};

/** 对比文件选择弹窗（#diffPickModal）仓库：两栏文件名 / 悬停高亮栏位。 */
export function newDiffPickStore() {
  return createStore({ a: '', b: '', hover: '' });
}
export const diffPickStore = newDiffPickStore();
diffShellApi.mountPick = null;
