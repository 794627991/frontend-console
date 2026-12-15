// 视图记忆怎么进 React：开合与展开还是 flow/memory.js 那份按会话存的记忆（纯数据），这里加一层「变了通知」——
// 点开一个过程段，画面上只有依赖开合的那几个组件该重画，靠的就是这个通知。同一个会话的视图同一时刻只有一个
// 在页面上，所以通知按会话发。只存用户亲手点过的，不存默认值（同 memory.js）。不碰界面。
import { sessionMemory } from './memory.js';

const ver = new Map();          // 会话 → 这份记忆改过几回
const subs = new Map();         // 会话 → 订阅者

/** 过程段此刻摊开着没有：用户点过的听用户的，没点过的听默认值（回合还在跑时默认值跟着变）。 */
export function segOpen(mem, seg) {
  const v = mem.open.get(seg.key);
  return v === undefined ? !!seg.open : v;
}

/** 这个回合的「已工作」收得起来吗：做完、有结论，而且结论之前有东西。被停的回合没有结论也收（用户拍板
 *  「停止时，会话的全部执行过程都展开了，不要展开」）——收起之后还留着回合头上的「已停止」与回合尾中断的痕迹，
 *  点开头就看到过程段头上写着停在哪。在跑的回合这层不收（过程摊开给人看）；失败的回合与做完却没有结论的回合
 *  也不收——收起之后这个回合就什么都看不到了。子代理窗格里一律不收（sub 给了就是窗格）：那个窗格是专门
 *  点开来看它干了什么的，过程就是主体。 */
export function histFoldable(unit, sub) {
  return !sub && !unit.running && unit.state !== 'error' && unit.histCount > 0 && (!!unit.final || !!unit.stopped);
}

/** 回合的「已工作」此刻摊开着没有：收不起来的都是摊开的；收得起来的只看用户在它做完之后点没点开过——没点过就
 *  收着（照 ZCode：回合一结束自动收起，用户拍板「将中间所有执行过程全部收起，只保留已工作和最后的结论」）。
 *  里面各个过程段的开合各记各的，这一层再展开时它们还是点开过的样子。 */
export function histOpen(mem, unit, sub) {
  if (!histFoldable(unit, sub)) return true;
  return mem.hist.get(unit.key) === true;
}

/** 工具行的详情此刻该不该在：只有用户点开的才在——点过的听用户的，没点过的一律收着，进行中的回合里改动的详情也不
 *  自动摊开（用户拍板「编辑不要自动展开」）。提问的记录同理默认收着，想看过什么、答了什么点开看（照 ZCode）。 */
export function toolOpen(mem, rowId) {
  const v = mem.tools.get(rowId);
  return v === undefined ? false : v;
}

/** 这个会话的视图记忆：读照原来的那几样，写一律经这里（写完通知）。version 是给 useSyncExternalStore 用的
 *  数据源（改过几回），各组件订它。 */
export function viewMem(sid) {
  const key = String(sid || '');
  const mem = sessionMemory(key);
  const version = {
    get: () => ver.get(key) || 0,
    subscribe(fn) {
      const list = subs.get(key) || [];
      list.push(fn);
      subs.set(key, list);
      return () => {
        const i = list.indexOf(fn);
        if (i >= 0) list.splice(i, 1);
      };
    },
  };
  return {
    mem,
    sid: key,
    version,
    /** 用户点了一下：开 ↔ 合。过程段、「已工作」与工具详情的开合存在 Map 里（open / hist / tools），值就是开没开。 */
    toggle(map, id) {
      mem[map].set(id, !mem[map].get(id));
      touch(key);
    },
    /** 用户点了一下：点开 ↔ 收起。思考、查阅组、待办、超长消息的展开存在 Set 里（think / groups / todo / fold），
     *  在里面就是点开过。 */
    flip(set, id) {
      if (!mem[set].delete(id)) mem[set].add(id);
      touch(key);
    },
  };
}

function touch(sid) {
  ver.set(sid, (ver.get(sid) || 0) + 1);
  for (const fn of subs.get(sid) || []) {
    try { fn(); }
    catch (e) { console.error('[flow] 视图记忆的订阅者出错', e); }
  }
}
