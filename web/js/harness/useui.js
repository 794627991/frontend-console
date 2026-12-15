// 界面状态仓库（base.js 的 _UI）在 React 组件里的订阅：只盯一个字段，值变了才重画。
// 要盯几个字段就调几次。
import { useSyncExternalStore } from 'react';

/** store 是 { get, set, subscribe }（core/store.js 建的），key 是快照上的字段名。 */
export function useUi(store, key) {
  const read = () => store.get()[key];
  return useSyncExternalStore(store.subscribe, read, read);
}

/** 只盯某个字段里的一块（data.members 这种）。轮询每拍换整份数据时，没变的块沿用上一拍的引用
 *  （teampane/model.js 的 mergeOverview）——盯块的组件就不重画；盯整个字段的话每一拍都会重画。 */
export function useUiPart(store, key, sub) {
  const read = () => { const v = store.get()[key]; return v ? v[sub] : undefined; };
  return useSyncExternalStore(store.subscribe, read, read);
}

/** 从快照里挑一个值来盯：值没变（Object.is）就不重画。pick 每次通知后都会被调，必须交回稳定的东西——
 *  快照上现成的引用或原始值；在里面现拼对象 / 数组的话次次都是新的，React 会一直重画下去。 */
export function useUiPick(store, pick) {
  const read = () => pick(store.get());
  return useSyncExternalStore(store.subscribe, read, read);
}
