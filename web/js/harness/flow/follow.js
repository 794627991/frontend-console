// 会话流「跟着底部走」的状态：什么时候算用户翻上去了、什么时候算回到底部。
//
// 只认两样：用户的输入（滚轮往上、翻页键往上、往上滑）和「滚动位置真的挪到这一层最近一次贴底写下的位置之上」。
// 内容自己变高不算——按「离底多远」判的话，虚拟列表新挂上的回合在量出真高之前有一拍内容溢出、离底突然变大，
// 会被当成用户翻上去了，跟随就此丢掉；跟着的时候这一层会立刻重新贴底，那一拍的离底本来就一闪而过。
// 状态同时写回会话页公共的粘底标志（回底按钮等看它）；别处把位置滚回底部，这里读到了就重新算跟着。
import { raf } from '../../core/raf.js';

export const AT_BOTTOM_PX = 4;       // 「视口在哪个回合」也按它判贴底：两处得是同一个门限

/** 建一个。write：跟随状态变了的时候往外面报（通常是写公共的粘底标志）；win 给了就用在上面挂监听（测试用）。
 *  返回 { is, set, toBottom, toBottomSoon }：读、改、贴底（贴底之后算跟着）。监听随销毁信号摘。 */
export function createFollow(scrollEl, write, signal, win) {
  const w = win || window;
  let stick = true;             // 刚打开时跟着底部
  let self = -1;                // 这一层最近一次贴底写下的滚动位置
  let lastY = null;             // 上一次触摸点的纵坐标

  const set = (on) => {
    if (stick === on) return;
    stick = on;
    write(on);
  };
  const toBottom = () => {
    // 面板藏着（切到别的标签页）：滚不动，锚点也不写——此刻量出来是零，写下去露面之后就判不出「往上挪了」
    // （拖着滚动条往上翻，下一拍又被拽回底部）。跟着的状态照常置：露面那一拍时间线自己会贴底
    if (scrollEl.clientHeight > 0) {
      // 先记后写：写下去触发的滚动事件要读得到这个值，才知道是这一层自己挪的。记的是位置能到的最大值
      // （内容高减视口高）——写 scrollHeight 会被浏览器夹到这里
      self = scrollEl.scrollHeight - scrollEl.clientHeight;
      scrollEl.scrollTop = scrollEl.scrollHeight;
    }
    set(true);
  };
  const onScroll = () => {
    const top = scrollEl.scrollTop;
    if (scrollEl.scrollHeight - top - scrollEl.clientHeight <= AT_BOTTOM_PX) {
      // 在底上就把锚点跟上：不跟着的这段时间里内容长高过的话，上次贴底记下的位置已经过期——
      // 用户自己滚回底部这一刻是唯一的补锚点，不补的话之后再往上挪一点判不出「离开了底部」
      self = top;
      set(true);
    } else if (top < self - 1) set(false);
  };
  // 滚轮与按键在滚动真的发生之前就到：等到滚动事件再判的话，新内容正好到达时会被这一层抢先贴底，用户翻不上去
  const onWheel = (e) => { if (e.deltaY < 0) set(false); };
  const onKey = (e) => {
    // 面板藏着（切到别的标签页）：别处的按键不是对这个会话流说的——照收的话，在版本控制里按上箭头翻列表，
    // 藏着的会话流就把跟随关了，切回来停在旧位置
    if (!(scrollEl.clientHeight > 0)) return;
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    const t = e.target;
    const tag = t && t.tagName;
    if ((tag && /^(INPUT|TEXTAREA|SELECT)$/.test(tag)) || (t && t.isContentEditable)) return;
    if (e.key === 'PageUp' || e.key === 'ArrowUp' || e.key === 'Home') set(false);
  };
  const onTouchStart = (e) => { const t = e.touches[0]; lastY = t ? t.clientY : null; };
  const onTouchMove = (e) => {
    const t = e.touches[0];
    if (!t) return;
    if (lastY != null && t.clientY > lastY) set(false);
    lastY = t.clientY;
  };

  const on = (type, fn, opt) => scrollEl.addEventListener(type, fn, Object.assign({ signal }, opt));
  on('scroll', onScroll, { passive: true });
  on('wheel', onWheel, { passive: true });
  on('touchstart', onTouchStart, { passive: true });
  on('touchmove', onTouchMove, { passive: true });
  w.addEventListener('keydown', onKey, { signal });
  return {
    is: () => stick,
    set,
    toBottom,
    /** 等下一帧再贴（调用处刚改完内容，这一拍还没排版）。 */
    toBottomSoon: () => raf(() => toBottom(), signal),
  };
}
