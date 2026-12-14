// 界面状态仓库（base.js 的 _UI）在 React 组件里的订阅：只盯一个字段，值变了才重画。
// 要盯几个字段就调几次。
import { useSyncExternalStore } from 'react';

/** store 是 { get, set, subscribe }（core/store.js 建的），key 是快照上的字段名。 */
export function useUi(store, key) {
  const read = () => store.get()[key];
  return useSyncExternalStore(store.subscribe, read, read);
}
