// 编辑器主面板壳（.editor 内除命令式区外的静态结构 + 搜索分栏结果）的渲染层登记表与共用仓库。
// 渲染层（editor-view.jsx）在模块顶层登记挂载函数与 flushSync 包装；editor.js 经 editorShellApi.mount 挂载。
import { createStore } from '../core/store.js';

/** 新建一份编辑器壳的仓库：搜索分栏开合 + 搜索结果 + 当前命中。 */
export function newEditorStore() {
  return createStore({ searchOpen: false, searchHits: [], searchActive: -1, searchCount: '', searchDone: false });
}

export const editorShellApi = {
  mount: null,                      // (host, store, ctl) => { root, unmount }
  flush: (fn) => fn(),
};
