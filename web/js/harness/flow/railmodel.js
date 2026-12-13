// 回合导航轨的刻度与跳转：纯逻辑，不碰界面。量尺寸、写滚动位置、取页由视图做（rail.jsx、timeline.jsx）。
//
// 用户对导轨只有一个要求（用户拍板「我只有一个要求，跳转准确就行，怎么做你看着办」）：点一枚刻度，那个回合的顶边
// 落在视口顶上；最后一轮是贴底（用户要求「点导轨点到底部就到底部，点到中间就到中间」）。
// 刻度的形态照旧（用户定调「回退最开始的均匀轨最美观；装不下加上下指示翻页」）：一枚挨一枚均匀排，不按像素比例。
//
// 刻度不从页面上找、也不要求全部历史都在手里。页面上只挂着视口附近的回合，照页面找的话屏外的回合没有刻度；
// 把全部历史都拿进展示模型也不行——会话进行中每来一条增量都要过一遍全部的行，超长会话一次二十多毫秒。
// 刻度来自快照带来的回合清单（服务端从全量投影里归出来的，见后端的 turn_index），几十项；快照之后新到的提问由
// 展示模型补上（见 newAsk）。点窗口之外的那一枚时才把历史取到那个回合在手里为止，再跳。
import { isContinued } from './model.js';
import { oneLine } from './text.js';

export const RAIL_ACTIVE_PX = 80;      // 视口顶往下这么多算「视口所在的回合」：刚露出一点头的下一轮还不算到了
export const RAIL_MIN_TICKS = 2;       // 至少这么多枚才出导轨：一枚没什么可跳的
export const JUMP_SETTLE_FRAMES = 6;   // 跳过去之后连着这么多帧顶边不偏才算落定（挂上、量出真高都要晚一两拍）
export const JUMP_MAX_MS = 3000;       // 最多校准这么久
export const FETCH_TRIES = 3;          // 点了窗口之外的那一枚：为它往前取页最多发起这么多次

/** 一枚刻度：key 回合号、at 这一回合第一行的行号、rowId 开口那条提问、text 悬停预览。 */
export function tickOf(key, at, rowId, text) {
  return { key, at, rowId, text: oneLine(String(text || ''), 160) };
}

/** 快照带来的回合清单（每项 t 回合号、f 第一行、u 提问行、x 预览）→ 刻度，按行序。 */
export function railTicks(turns) {
  return (turns || []).map((t) => tickOf(t.t, t.f, t.u, t.x));
}

/** 两份刻度是不是一样的（逐项比）：订阅接口按引用比，没变就把原来那份还回去。 */
export function sameTicks(a, b) {
  return a === b || (a.length === b.length && a.every((t, i) => {
    const o = b[i];
    return o.key === t.key && o.at === t.at && o.rowId === t.rowId && o.text === t.text;
  }));
}

/** 这一帧里的这一项是不是一条新到的提问：追加上来的用户消息、有回合号、不是压缩续接的总结。
 *  服务端的清单只在快照里给，之后的提问要前端自己补刻度。 */
export function newAsk(d) {
  const row = d && d.op === 'row.appended' && d.row;
  return !!(row && row.kind === 'user_input' && row.turnId && !isContinued(row));
}

/** 此刻高亮第几枚：贴底是最后一枚；否则视口所在的回合（at 是它第一行的行号）之前最近的有刻度的那个——刻度记的是
 *  回合的起点，读到一个没有提问的回合上时亮的还是它前面最近的那一问。它前面一枚都没有亮第一枚。没有刻度返回 -1。 */
export function railActive(ticks, at, atBottom) {
  if (!ticks.length) return -1;
  if (atBottom) return ticks.length - 1;
  let k = 0;
  for (let i = 0; i < ticks.length && ticks[i].at <= at; i++) k = i;
  return k;
}

/** 点第 k 枚去哪儿：没有这一枚返回 null。bottom 为真是贴底（那一枚属于最后一轮：常驻文档流，不进虚拟列表）；
 *  need 大于零是那个回合的开头还不在手里——先把历史取到这一行为止，取到了再跳；need 是零就现在跳。
 *  「在手里」要算到头：窗口常常正是从一个回合中间截断的，那个回合的后半截在手里、那一问却不在——只看回合号的话
 *  会直接跳到被截断的地方。 */
export function railTarget(ticks, units, k) {
  const t = ticks[k];
  if (!t) return null;
  const mine = units.find((u) => u.key === t.key);
  const whole = !!mine && !mine.loose && !!mine.rows.length && mine.rows[0].rowId <= t.at;
  const last = units.length ? units[units.length - 1] : null;
  return { key: t.key, bottom: !!(last && last.key === t.key), need: whole ? 0 : t.at };
}

/** 等历史取回来：这一步做什么。tries 是已经为它发起过几趟，w 是此刻的情况：
 *   has     那个回合到手里了没有
 *   older   前头还有没有页
 *   loading 有没有页在途
 *  返回 'jump'（到了，跳）/ 'fetch'（再发起一趟）/ 'give'（取不到了：到头了还没有，或者趟数用完了）/ 'wait'。
 *  趟数设上限：接口一直取不到行的话，不能没完没了地请。 */
export function waitStep(tries, w) {
  if (w.has) return 'jump';
  if (!w.older || tries >= FETCH_TRIES) return 'give';
  return w.loading ? 'wait' : 'fetch';
}

/** 时间线交给导轨的两样能力：jump（跳到 railTarget 给的那儿）与 where（视口现在在哪个回合）：时间线挂上才有、
 *  拆了就收回。做成数据源，导轨订它。做在这儿而不是宿主里：时间线与导轨都要认它，两边都不该 import 对方。 */
export function createNav() {
  let cur = null;
  const subs = new Set();
  return {
    get: () => cur,
    subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
    set(v) {
      if (cur === v) return;
      cur = v;
      for (const fn of subs) fn();
    },
  };
}

/** 开始一次跳转的校准。 */
export function startJump(key) {
  return { key, calm: 0, t0: 0 };
}

/** 跳到某个回合、它却没挂在页面上时这一帧滚多少去逼近，见 measure 的 seekTo。 */

/** 校准的这一步做什么。st 是进度（startJump 给的，跨帧记着，这一步会改它），w 是此刻的情况：
 *   mounted  那个回合挂在不在页面上（没挂上量不了）
 *   rest     这一帧量到的偏差：它的顶边离视口顶多远（像素）
 *   seek     没挂上时这一帧滚多少去逼近它（调用方照挂着的回合估，估不出来给 null）
 *   loading  有没有页在途（在途时位置还会变，不计入「不偏」）
 *   now      现在的时刻（毫秒）
 *  返回 { act, done }：act 是这一步做什么——'none' 等着、'place' 摆过去（偏差不为零）、'seek' 往目标的方向逼近；
 *  done 是校准完了。太久就放手：停在这儿，不再拽用户。 */
export function jumpStep(st, w) {
  if (st.t0 === 0) st.t0 = w.now;
  if (w.now - st.t0 > JUMP_MAX_MS) return { act: 'none', done: true };
  if (!w.mounted) { st.calm = 0; return { act: w.seek ? 'seek' : 'none', done: false }; }
  if (Math.abs(w.rest) >= 0.5) { st.calm = 0; return { act: 'place', done: false }; }
  st.calm = w.loading ? 0 : st.calm + 1;
  return { act: 'none', done: st.calm >= JUMP_SETTLE_FRAMES };
}
