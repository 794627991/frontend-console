// 会话流里用户点了一颗会改高度的按钮（思考、工具行、查阅组、待办、过程段的头、展开全文、展开过程）：布局变了之后
// 那颗按钮还停在原来的屏幕位置上，这一次变化也不把贴着底的视口拽回底部——用户点开的是这一块，不是底部（用户报
// 「点击任意一个执行或者思考展开后，画面显示就跳变了，不在我点开思考的位置」）。贴着底的仍然贴着：点开之后底部
// 还在视口里的才继续跟着。判挪不挪、跟不跟是纯函数（文件前半）；量尺寸与写滚动位置在 createPress 里，由会话页建视图时
// 交给流级能力（convhost.js），各处的点开按钮只管在改开合之前报一声（bits.jsx 的 usePress）。
//
// 按住的办法是量位移，不按「长了多少」推：长出来的内容在按钮上方，按钮被推走多少就挪回去多少；长在按钮自己身上
// 或它下方（点开思考行、点开过程段的头），按钮本来就没动，一格都不挪。时间线那一层按回合粗判的「按住视口」
// （scrolling.js 的 holdForResize）只认整轮都在视口上方的那一种，管不到这些。

export const KEEP_MS = 600;      // 一颗按下去之后至少按住这么久（盖过过程段 0.3 秒的高度过渡）

export function startPress(top, scrollTop, now) {
  // at：按下那一刻的滚动位置，之后每次问完换成当时的。位置不是它了，就是用户（或别的程序）动过，这一颗不再管。
  // 按下那一刻就记：提交之前位置已经变了的话，头一次问不能把它当成「按钮被推走了」按回去
  return { top, until: now + KEEP_MS, at: scrollTop };
}

/** 布局变了之后问它：按钮此刻离视口顶 topNow、滚动位置在 scrollTop、滚动位置最大能到多少（max；不给就是不设上限）。
 *  返回 { move, drop }——
 *  move：滚动位置该挪多少（按钮被上方长出来的内容推走了就挪回去；没被推是 0）；
 *  drop：这一颗按住的事到此为止。
 *  滚动位置不是按下那一刻 / 上一次问完留下的那个——有人动过——就不替他按：move 是 null、drop 为真。只有一种不算人动的：
 *  上方的内容收回去（收起一个比它下面的内容还高的展开体），总高先缩、滚动位置还停在原处，浏览器把它夹到了底——位置
 *  正落在最大值上、上一次留下的比最大值还大。按钮是被夹下来的，接着把它按回去（用户报「任意编辑点击收起，在点击展开，
 *  直接跳底」）。按钮还在偏着就续上期限，过了期限且已经不偏才撒手（不到一像素的偏不算，那是亚像素的抖动）。 */
export function pressStep(p, topNow, scrollTop, now, max = Infinity) {
  const moved = Math.abs(scrollTop - p.at) > 1;
  const clamped = moved && scrollTop >= max - 0.5 && p.at > max + 1;
  if (moved && !clamped) return { move: null, drop: true };
  const shift = topNow - p.top;
  if (Math.abs(shift) < 1) return { move: 0, drop: now > p.until };
  p.until = now + KEEP_MS;
  return { move: shift, drop: false };
}

/** 这一下之后还跟不跟着底部：底部还在视口里（离底不超过容差）才跟。 */
export function followAfterPress(gap, atBottomPx) {
  return gap <= atBottomPx;
}

/** 落到页面上。scrollEl 是消息区（滚动容器），setFollow 是跟随状态的写入口，atBottomPx 与 follow.js 的贴底门限是
 *  同一个数（两处得一致：这里说还跟着，滚动监听才不会把它判成离底）。 */
export function createPress(scrollEl, setFollow, atBottomPx) {
  let p = null;                   // 按下去的那一颗：startPress 的那一份，加上按钮自己（el）
  const topOf = (el) => el.getBoundingClientRect().top - scrollEl.getBoundingClientRect().top - scrollEl.clientTop;
  return {
    /** 用户点了一颗会改高度的按钮。 */
    press(el) {
      if (el) p = Object.assign(startPress(topOf(el), scrollEl.scrollTop, performance.now()), { el });
    },
    /** 布局变了之后按一回，返回还在按着没有。 */
    pressed() {
      if (!p) return false;
      if (!p.el.isConnected) { p = null; return false; }
      // 滚动位置最大能到多少：内容收缩把位置夹到底时要认得出来（见 pressStep）
      const max = scrollEl.scrollHeight - scrollEl.clientHeight;
      const d = pressStep(p, topOf(p.el), scrollEl.scrollTop, performance.now(), max);
      if (d.move == null) {
        // 滚动位置已经有人动过：这一颗不再管，但在不在底上要按现在的位置说——滚动事件要到下一帧才派发，这一刻提交里的
        // 别的收尾还照着旧的跟随状态贴底
        setFollow(followAfterPress(scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight, atBottomPx));
        p = null;
        return false;
      }
      if (d.move) scrollEl.scrollTop += d.move;
      p.at = scrollEl.scrollTop;
      setFollow(followAfterPress(scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight, atBottomPx));
      if (d.drop) p = null;
      return !d.drop;
    },
  };
}
