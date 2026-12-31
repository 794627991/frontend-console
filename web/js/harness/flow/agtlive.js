// 子代理实况：子窗格里「最近在做什么」的那一段，登记口按代理号交过来，主窗里这个子代理的行直接写。
// 这儿还记着哪些子代理已经结束了：投影里它的那一行还说是运行中（会话被打断、完成的通知丢了），档案却已经落定——
// 行以档案为准停下来，不许接着转（用户铁律「子代理后台还在运行，无条件要能够同步」，反过来已停的不许显示在跑）。
// 纯数据：谁订了哪个代理号的哪一样就通知谁。一个会话视图一份，视图切走就没了——实况不跨会话留，隔一会儿它就过期了。
import { oneLine } from './text.js';

const tell = (list) => {
  for (const fn of list || []) {
    try { fn(); }
    catch (e) { console.error('[flow] 实况的订阅者出错', e); }
  }
};

export function agentLive() {
  const text = new Map();      // 代理号 → 最近一段
  const ends = new Map();      // 代理号 → 档案说的结束状态（failed / stopped / done），没结束的不在表里
  const stops = new Set();     // 此刻停得了的代理号（注册表同步带来的），其余的行不画停止键
  const made = new Map();      // 代理号 → 它的三个数据源（同一个代理号永远给同一个）

  /** 这个代理号的三个数据源（给 useSyncExternalStore 用）：实况的值是最近一段，结束状态的值是结束状态，
   *  「停得了吗」的值是布尔，没有都是空串 / 假。各有各的订阅者：实况一拍一拍地变，不该把只关心
   *  「结束了没有」「能不能停」的行也叫起来重画。 */
  function of(pid) {
    let s = made.get(pid);
    if (!s) {
      const live = [], end = [], stop = [];
      const source = (get, list) => ({
        get,
        subscribe(fn) {
          list.push(fn);
          return () => {
            const i = list.indexOf(fn);
            if (i >= 0) list.splice(i, 1);
          };
        },
      });
      s = {
        live: source(() => text.get(pid) || '', live),
        end: source(() => ends.get(pid) || '', end),
        stop: source(() => stops.has(pid), stop),
        liveSubs: live, endSubs: end, stopSubs: stop,
      };
      made.set(pid, s);
    }
    return s;
  }

  return {
    /** 实况的数据源。 */
    of: (pid) => of(pid).live,
    /** 「结束了没有」的数据源。 */
    state: (pid) => of(pid).end,
    /** 「停得了吗」的数据源。 */
    canStop: (pid) => of(pid).stop,
    settled: (pid) => ends.get(pid) || '',
    /** 档案里已经结束的全部子代理，整份换掉（{ 代理号: failed | stopped | done }）：续派复活的、这一会话里
     *  已经没有的，都要从表里出去。变了才通知。 */
    settleAll(table) {
      const next = table || {};
      const touched = new Set([...ends.keys(), ...Object.keys(next)]);
      for (const pid of touched) {
        if (ends.get(pid) === (next[pid] || '')) continue;
        if (next[pid]) ends.set(pid, next[pid]); else ends.delete(pid);
        tell(of(pid).endSubs);
      }
    },
    /** 此刻停得了的代理号，整份换掉（数组）：派出时进、停下或摘登记时出。变了才通知。 */
    stopAll(list) {
      const next = new Set(Array.isArray(list) ? list : []);
      const touched = new Set([...stops, ...next]);
      let changed = false;
      for (const pid of touched) {
        const had = stops.has(pid), want = next.has(pid);
        if (had === want) continue;
        if (want) stops.add(pid); else stops.delete(pid);
        changed = true;
        tell(of(pid).stopSubs);
      }
      return changed;
    },
    /** 交一段实况。返回有没有行认领（滚出视口、切走了就没有）；没认领也记着，行重画时照它写。 */
    put(pid, txt) {
      const line = oneLine(txt, 90);
      const subs = of(pid).liveSubs;
      if (text.get(pid) === line) return subs.length > 0;
      text.set(pid, line);
      tell(subs);
      return subs.length > 0;
    },
  };
}
