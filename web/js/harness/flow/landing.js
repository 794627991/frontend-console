// 读到的位置怎么回去：纯逻辑，不碰界面。上次从这个会话切走时读在中间，切回来要回到那儿——回合已经在页面上的摆过去；
// 在手里、还没挂在页面上的滚到它那儿让它挂上；不在手里的（首屏只有尾部一窗、权威快照把本地垫片换掉了）往前取页，
// 取到了再回去。量尺寸、写滚动位置、取页由视图做（timeline.jsx），这里只管每一步做什么。
//
// 回去这件事要跨「换了一份快照」：头一份快照里那个回合在，不代表后面一直在。所以读到的位置回到那儿之前一直留着，
// 每次结构变了重新对一遍；不是「给了几帧、对不上就算了」——几帧里正好碰上往前补页，位置一直在变。

export const SETTLE_FRAMES = 3;      // 摆上之后连着这么多帧不偏、也没有页在途，才算回去完了
export const SEEK_MISSES = 3;        // 为它往前取页，连着这么多次没带回更早的行就不再等
export const LANDING_MAX_MS = 5000;  // 最多回这么久（页一直在途、一直对不准的时候也得有个头）

/** 开始回去：记下读到的位置。 */
export function startLanding(pos) {
  return { pos, placed: false, calm: 0, misses: 0, lastFirst: 0, t0: 0 };
}

/** 这一步做什么。st 是回去的进度（startLanding 给的，这一步会改它），w 是此刻的情况：
 *   has        读到的那个回合在不在手里
 *   older      前头还有没有页
 *   loading    有没有页在途
 *   mounted    那个回合挂在不在页面上
 *   rest       刚才量的偏差（挂上了才有：视口顶离该在的地方差多少；调用方量完已经摆过去了）
 *   firstRowId 此刻的首行号
 *   now        现在的时刻（毫秒）
 *  返回 { act, paint, done }：act 是这一步做什么——'none' 等着、'bottom' 不回了贴底、'older' 往前取一页、
 *  'scroll' 滚到它那儿、'hold' 刚摆过去还要再对；paint 是列表能不能画（摆上去过一次才画）；done 是回去完了。 */
export function landingStep(st, w) {
  const out = (act, done) => ({ act, paint: st.placed, done });
  if (st.t0 === 0) st.t0 = w.now;
  if (w.now - st.t0 > LANDING_MAX_MS) return end(st, st.placed ? 'none' : 'bottom');
  if (!w.has) {
    if (!w.older) return end(st, 'bottom');          // 前头没有页了它还不在：那个回合已经没了
    if (w.loading) return out('none', false);
    // 取回来之后首行号没变小：那一页没取到（断网、读出来的坏了）
    if (st.lastFirst && w.firstRowId >= st.lastFirst) st.misses += 1;
    else st.misses = 0;
    st.lastFirst = w.firstRowId;
    if (st.misses >= SEEK_MISSES) return end(st, 'bottom');
    return out('older', false);
  }
  if (!w.mounted) {
    st.calm = 0;
    return out('scroll', false);
  }
  st.placed = true;
  st.lastFirst = 0;
  // 页在途的时候位置还会变（更早的页接上来）：先摆着，等它接上了再重新对
  if (Math.abs(w.rest) >= 0.5 || w.loading) { st.calm = 0; return out('hold', false); }
  st.calm += 1;
  return out('none', st.calm >= SETTLE_FRAMES);
}

/** 不回了或者回完了：列表都照画（停在现在这儿）。 */
function end(st, act) {
  st.placed = true;
  return { act, paint: true, done: true };
}
