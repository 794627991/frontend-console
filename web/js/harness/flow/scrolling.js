// 会话流的滚动判定：纯函数，只算数不碰界面——什么时候该往前取页、前插之后滚动位置挪多少、哪一行量出了新高度
// 要把视口按住。量尺寸与写滚动位置由视图做（timeline.jsx、reading.js），这里只管「挪不挪、挪多少」。

/** 离顶不到这么多就往前取一页：提前两个视口补页，用户抵达窗口边界前就到了；视口再小不低于 64px。 */
const OLDER_MIN_PX = 64;
const OLDER_VIEWPORTS = 2;

export function olderTrigger(viewportHeight) {
  if (!(viewportHeight > 0)) return OLDER_MIN_PX;
  return Math.max(OLDER_MIN_PX, viewportHeight * OLDER_VIEWPORTS);
}

/** 这一拍滚到的位置要不要往前取页：前头还有页、没有在途的才取。 */
export function olderWanted(scrollTop, viewportHeight, hasOlder, loading) {
  return !!hasOlder && !loading && scrollTop <= olderTrigger(viewportHeight);
}

/** 前插之后滚动位置挪多少：上一次的头一个单元还在手里、前头却插进了更早的，挪的量就是它此刻排到了多高——
 *  只算插在它前头的那一段。不能拿列表总高的差当挪的量：同一拍里别的行从估高换成真高，差里混着那一截，会推过头
 *  （读在中间的会话一切回来就撞上）。它不在了（整份换掉、清空）、还在头上（没有前插）都不挪，交给贴底。
 *  atOf 给那个单元此刻在列表里排到多高；排不进列表的（常驻文档流的最后一轮）给 null。 */
export function prependShift(prevFirst, units, atOf) {
  if (!prevFirst || !units.length || units[0].key === prevFirst) return 0;
  return units.some((u) => u.key === prevFirst) ? Math.max(0, atOf(prevFirst) || 0) : 0;
}

/** 某一行量出了新的高度：要不要动滚动位置，把视口里的内容按住。只补视口上方（含刚探出头上一点）的行——
 *  视口里的行长高是内容真的长了，不该把它上面的推走；跟着底部走的时候不补，贴底自己去追。
 *  itemEnd 是那一行长高之前的底边、viewTop 是视口顶，两个都要是此刻量到的真实位置、同一个坐标系里的：拿虚拟器
 *  自己记的滚动位置来比的话，跳转刚改过位置的那一拍它还没跟上（要等滚动事件），会把视口拽回原处。 */
export function holdForResize(itemEnd, viewTop, following) {
  return !following && itemEnd <= viewTop;
}
