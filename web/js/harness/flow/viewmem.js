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

/** 这个回合的过程现在摊开着没有（结论下面那颗按钮写「展开过程」还是「收起过程」）。 */
export function workOpen(mem, unit) {
  for (const it of unit.items || []) if (it.type === 'work' && segOpen(mem, it)) return true;
  return false;
}

/** 工具行的详情此刻该不该在：用户点过的听用户的；没点过的，跑着的不出详情，回合做完就收起，只有进行中的
 *  回合里改动的详情默认摊开。提问的记录同理默认收着，想看过什么、答了什么点开看（照 ZCode）。 */
export function toolOpen(mem, rowId, row, unit, cfg) {
  const v = mem.tools.get(rowId);
  if (v !== undefined) return v;
  if (!row.endedAt) return false;
  return unit.running && cfg.kind === 'diff';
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
    /** 用户点了一下：开 ↔ 合。过程段与工具详情的开合存在 Map 里（open / tools），值就是开没开。 */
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
    /** 一个回合的过程全展开或全收起（结论下面那颗按钮）。 */
    setAll(segs, open) {
      for (const seg of segs) mem.open.set(seg.key, open);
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
