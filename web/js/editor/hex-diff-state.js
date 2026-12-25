// 二进制对比（hex diff）面板壳（工具条 + A/B 双栏与画布容器骨架）的渲染层登记表与仓库。
// hex-diff.js 在构建每个 bindiff 标签时经 hxdShellApi.mount 挂载；按钮点击由控制器在 wrap 上委托
// （按 data-hxd-action 查表调 _hxdAction），壳里不挂 onClick。
import { createStore } from '../core/store.js';

/** 一份 bindiff 标签的仓库：只看差异按钮激活态 + 信息栏文字 / 是否完全一致。 */
export function newHxdStore() {
  return createStore({ onlyDiff: false, info: '对比中…', same: false });
}

export const hxdShellApi = {
  mount: null,                      // (host, store, ctl) => { root, unmount }
  flush: (fn) => fn(),
};
