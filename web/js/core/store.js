// 状态仓库：一份快照，谁在看它。
//
// 后端推来的帧、轮询的结果怎么落成前端状态，各处经它落，不各写一套。这里只管「一份快照、谁在看它」，
// 不管帧从哪来、状态长什么样、怎么渲染：带区间的推进归 seqState，这一趟还作不作数归 guard，
// 推进完了落到哪一份状态归这里。三条规矩：
//   · 改状态只有 set 一个口：浅合并，哪个键的值没变（Object.is）就不算改——快照还是原来那一份、不通知；
//   · 快照换了就换一份新的，旧快照原样留着（拿着旧快照的订阅者不会被改在脚下）；
//   · 订阅认销毁信号：给了 signal 就在它作废时自动摘掉，宿主销毁即全摘，不靠各处自己记得清。
//
// 变没变按 Object.is 比。放进仓库的对象、数组改内容必须换一个再放：就地改了引用不变，仓库判它没变、
// 订阅者收不到。

/** 建仓库。init 是初始快照（原样持有，调用方别再改它）。返回的形状与 React 的 useSyncExternalStore 要的一致：
 *  get()                 当前快照
 *  set(patch)            浅合并进去；patch 也可以是 (state) => 补丁。返回合并后的快照（哪个键都没变时就是原来那一份）
 *  subscribe(fn, signal) 快照换了就调 fn(快照)；signal 是销毁信号（可以不给）。返回手动摘除的函数 */
export function createStore(init) {
  let state = init || {};
  const subs = new Set();
  return {
    get() { return state; },
    set(patch) {
      const delta = typeof patch === 'function' ? patch(state) : patch;
      let next = null;
      for (const k of Object.keys(delta)) {
        if (Object.is(delta[k], state[k])) continue;
        if (!next) next = Object.assign({}, state);
        next[k] = delta[k];
      }
      if (!next) return state;
      state = next;
      // 通知前先抄一份名单：订阅者在回调里摘掉自己、再挂新的，都不改这一趟通知到谁
      for (const fn of Array.from(subs)) {
        // 一个订阅者抛错不能让同批其余的收不到这一拍：状态已经换了，漏一拍就是界面错到下一拍
        try { fn(state); } catch (e) { console.error('[store] 订阅者抛错', e); }
      }
      return state;
    },
    subscribe(fn, signal) {
      // 信号已经作废还挂上去就永远摘不掉：作废的事件不会再发
      if (signal && signal.aborted) return () => {};
      subs.add(fn);
      if (signal) signal.addEventListener('abort', () => { subs.delete(fn); }, { once: true });
      return () => { subs.delete(fn); };
    },
  };
}
