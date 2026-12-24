// 终端主面板壳（.term-area：工具栏 + 输出区骨架 + 搜索分栏）的渲染层登记表与共用仓库。
// terminal-core.js 在构建每个终端标签时经 termShellApi.mount 挂载；xterm 容器内部由 xterm 自己管，
// 搜索命中列表与搜索分栏开合由本仓库驱动（search.js 写仓库）。
import { createStore } from '../core/store.js';

/** 新建一份终端壳的仓库：暂停/时间戳按钮激活态 + 搜索分栏开合与命中列表。 */
export function newTermStore() {
  return createStore({
    paused: false, ts: false,
    searchOpen: false, searchHits: [], searchActive: -1, searchCount: '', searchDone: false,
  });
}

export const termShellApi = {
  mount: null,                      // (host, store, ctl, opts) => { root, unmount }
  flush: (fn) => fn(),
};
