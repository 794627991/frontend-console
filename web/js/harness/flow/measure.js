// 会话流的测高与「记下的各回合高度」：纯函数，尺寸从调用方给的节点与观察记录上读。没量过的回合怎么估高、
// 两个回合之间隔了多少行也在这儿（跳到窗口之外的回合要靠它们估出目标在哪儿）。
//
// 记高度认的是节点自己带的回合号（data-key），不按序号去数组里查是哪个回合：挂载时同步量的那一下发生在提交的中途，
// 前面可能刚插进更早的回合（向上取页）、序号全变了，那时手头的数组还是旧顺序——按序号查会把一个回合的高度记到
// 别的回合头上，虚拟列表按错的高度排位置，总高一拍塌回去再弹回来（首屏从一个大回合中间截断的会话必然撞上）。

export const HEIGHT_CACHE_MAX = 4000;   // 每个会话记多少个回合的高度

/** 记下这一轮量出来的高度：切走再切回来拿它当估高，屏外的回合排得跟切走时一样，记下的位置才回得去。
 *  超了上限挤掉最久没量的。 */
export function remember(heights, key, h) {
  heights.delete(key);
  heights.set(key, h);
  if (heights.size > HEIGHT_CACHE_MAX) heights.delete(heights.keys().next().value);
}

export const ROW_HEIGHT = 28;        // 一个量过的回合都没有时，一行先按这么高估

/** 一行估多高：量过的回合加起来多高、共多少行。一个量过的都没有（给 fallback）。只看 units 里的回合——
 *  记下的高度里有早就不在手里的。 */
export function rowHeight(heights, units, fallback) {
  let h = 0, n = 0;
  for (const u of units || []) {
    const x = u && heights.get(u.key);
    const rows = (u && u.rows && u.rows.length) || 0;
    if (x > 0 && rows) { h += x; n += rows; }
  }
  return n ? h / n : fallback;
}

/** 回合估多高（返回「给一个单元、回它估的高度」的函数）：量过的按量到的，没量过的按它的行数。一个单元是一整轮，
 *  按一屏估的话上千行的回合会估矮几十倍：跳到窗口之外的回合时，按估高算出来的位置差出十来万像素，目标根本
 *  挂不到页面上。最小值 minH 是连视口都还量不出来时的底。
 *  est 是视图记忆里「没量过的回合估过多高」那一份（按回合号；不给就每次现算）：给了，没量过的回合就估一次就定，量到
 *  真高才换，行数变了才重估。平均行高是随量过的回合变的——每量到一个新回合、每点开一颗按钮它都变；不记的话手里几百个
 *  没量过的回合跟着一起伸缩：点开一颗编辑行，上面能长出一千多像素，收起又缩回去，滚动位置被夹到底（用户报「任意编辑
 *  点击收起，在点击展开，直接跳底」）。 */
export function sizeEstimate(heights, units, minH, est) {
  const row = rowHeight(heights, units, ROW_HEIGHT);
  return (u) => {
    const h = u && heights.get(u.key);
    if (h > 0) return h;
    const rows = (u && u.rows && u.rows.length) || 0;
    const px = Math.max(minH, rows * row);
    if (!u || !est) return px;
    const old = est.get(u.key);
    if (old && old.rows === rows) return old.px;
    est.delete(u.key);
    est.set(u.key, { rows, px });
    if (est.size > HEIGHT_CACHE_MAX) est.delete(est.keys().next().value);
    return px;
  };
}

/** 两个回合的起点之间隔着多少行：b 在 a 后面是正的，在前面是负的。 */
function rowsBetween(hist, a, b) {
  let n = 0;
  const size = (i) => ((hist[i] && hist[i].rows && hist[i].rows.length) || 0);
  if (a < b) for (let i = a; i < b; i++) n += size(i);
  else for (let i = b; i < a; i++) n -= size(i);
  return n;
}

/** 跳到某个回合、它却没挂在页面上时，这一帧视口滚多少去逼近它：把目标估的位置对到视口顶。near 是挂着的离它最近的
 *  那个回合——它在列表里的序号、它的顶边离视口顶多少像素；一行按 rowHeight 估。目标在它下面滚下去是正的，在上面
 *  是负的。按估高一步到位不一定准：到了那儿目标附近的回合挂上了、量出真高，下一帧再估就准了。
 *  「从谁到谁」只在这儿排：调用方给两个序号，不自己排先后（排反了就是朝相反的方向滚）。 */
export function seekTo(hist, heights, nearIndex, targetIndex, nearTop) {
  return nearTop + rowsBetween(hist, nearIndex, targetIndex) * rowHeight(heights, hist, ROW_HEIGHT);
}

/** 量一个占位行多高：只取布局高度。占位行是靠位移排到位的，boundingClientRect 量的是位移之后的盒子——浏览器按 32 位
 *  浮点算，位移到几千像素外时差出千分之一像素上下，一行恰好半像素高（1311.5）就会量成 1311 或 1312，位移的小数部分一变
 *  就换一个数。时间线把它当成「高度变了」：重排、再量又变了，量与重画一层层嵌下去，直到 React 放弃整棵树（用户报
 *  「鼠标滚轮快速翻滚，整个会话全部消失」）。offsetHeight 与位移无关。观察记录带的尺寸也不取：同一个数只许有一种量法，
 *  两条路各量各的会在两个值之间来回。 */
function heightOf(el) {
  return el.offsetHeight;
}

/** 虚拟器挂载占位行时量的那一下：量到有效高度就记到它自己的回合上，返回高度。 */
export function measureItem(el, heights) {
  const h = heightOf(el);
  const key = el.dataset ? el.dataset.key : '';
  if (key && h > 0) remember(heights, key, h);
  return h;
}

/** 回答虚拟器「这一轮多高」：量到有效高度就是它。量出来是零不是真高度——面板藏起来（切到别的标签页）的那一拍、离屏
 *  排成收起的时候都会这样——交回虚拟器此刻给这一轮排的高度，这一拍等于没量。照实交零虚拟器会照记：总高当场塌掉这一轮
 *  那么高，切走再切回，滚动位置没挪、视口里却换成了别的回合。measurements 是虚拟器此刻的排位表（按下标取）。 */
export function sizeFor(el, h, measurements) {
  if (h > 0) return h;
  const i = el && el.dataset ? Number(el.dataset.index) : NaN;
  const m = measurements && Number.isInteger(i) ? measurements[i] : null;
  return m ? m.size : 0;
}

/** 一批占位行逐个重量（给节点，或给 target 是节点的观察记录）：新高度交给虚拟器，notify 给的是它的 resizeItem，
 *  序号与回合号都从节点身上读。返回高度与上次记下的不同的有几行——一行都没变就不必重画。离屏时排成收起、
 *  量出来是零的行跳过。 */
export function applySizes(items, heights, notify) {
  let changed = 0;
  for (const it of items) {
    const el = it.target || it;
    const h = heightOf(el);
    const key = el.dataset ? el.dataset.key : '';
    const i = Number(el.dataset ? el.dataset.index : NaN);
    if (!key || !(h > 0) || !Number.isInteger(i)) continue;
    if (heights.get(key) !== h) changed++;
    remember(heights, key, h);
    notify(i, h);
  }
  return changed;
}

/** 头一帧就停在要去的地方附近，不在顶部先画一下再跳：读在中间就按记下的高度估出那个回合的位置，
 *  否则（没读过、读的那个回合已经不在了）从底部起。sizeOf 是没量过的回合按多高估：一个数，或者给一个单元
 *  回高度的函数（与虚拟器同一个估法，头一帧的位置才和它排出来的一致）。read.off 与 reading.js 是同一个
 *  约定：回合顶减视口顶（回合顶在视口顶上面是负数）；要把回合顶摆到离视口顶那么多像素的地方，滚动位置是减。 */
export function startOffset(units, heights, read, sizeOf) {
  if (!read) return Number.MAX_SAFE_INTEGER;
  const est = typeof sizeOf === 'function' ? sizeOf : () => sizeOf;
  let top = 0;
  for (const u of units) {
    if (u.key === read.key) return Math.max(0, top - read.off);
    top += heights.get(u.key) || est(u);
  }
  return Number.MAX_SAFE_INTEGER;
}
