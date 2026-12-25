// 「打开文件」伪 tab 面板的共享状态与渲染层登记表。
// 渲染层（pane-view.jsx）在模块顶层登记挂载函数与 flushSync 包装；harness-pane.js 经 docOpenApi.mount 挂载。
import { createStore } from '../../core/store.js';

export const OPEN_NOTE = '打开后文档会出现在右侧标签里，AI 也能直接读取它的内容。';

/** recents / note（说明条文字）/ noteWarn / hot（拖放区高亮） */
export const docOpenStore = createStore({
  recents: [], note: OPEN_NOTE, noteWarn: false, hot: false,
});

export const docOpenApi = {
  mount: null,                      // (host, store, ctl) => { root, unmount }
  flush: (fn) => fn(),
};
