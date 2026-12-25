// 终端助手「分析」与「命令」面板的渲染层登记表与共用仓库（容器是 index.html 的静态节点，
// 由 analyze-view.jsx / cmd-lib-view.jsx 在模块顶层挂根接管容器内部）。
import { createStore } from '../core/store.js';

/** 分析面板：四类统计卡（error/warning/info/success）+ 下方条目列表。 */
export function newAnalyzeStore() {
  return createStore({
    cards: null,          // { error, warning, info, success }；null = 未渲染过
    items: [],            // [{ row, text }]
    listKw: '',           // 当前列表对应的类别（'' = 未选）
  });
}
export const analyzeStore = newAnalyzeStore();

/** 命令面板：命令库条目 + 最近命令条目。 */
export function newCmdStore() {
  return createStore({ lib: null, recent: false, dragFrom: -1, dropIdx: -1, dropAfter: false });
}
export const cmdStore = newCmdStore();
