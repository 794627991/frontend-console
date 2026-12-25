// 日志回放面板（#replayPanel）的渲染层登记表与仓库：打开/关闭状态由 React 渲染。
// 标题 / 信息行 / 时间 / 进度条等高频文本仍由 replay.js 直接写 DOM（命令式区），
// 只有面板显隐走仓库（低频、需随状态切换 class）。
import { createStore } from '../core/store.js';

export function newReplayStore() {
  return createStore({ open: false });
}
export const replayStore = newReplayStore();

export const replayShellApi = {
  flush: (fn) => fn(),
};
