// 排队浮层底下的留白。排队条浮在输入卡上方、不进布局（用户令「不要占用 AI 输出窗口大小」），代价是盖住消息流的尾部，
// 所以给消息流补一段等高的底部留白，最后一条消息滚得出来。留白同时写成父容器的 --hg-qpad：贴底居中的「回到最新」钮
// 按它抬高（浮层盖着它）。
// 这里的函数只管算和写，不认识页面：容器由调用方给（会话页给会话流、测试给照浏览器规矩报数的假容器）。量法的对错在
// tests/js/queue-pad.test.mjs。
//
// 改动这块时留意：量法、判据、--hg-qpad 三样与「回到最新」钮的位置（flow.css 的 .hg-jumpbtm）是连着的，动会话流内容列的
// 类名（.fl-root > .fl-col）这里就量不到东西了。

/** 会话流内容的自然高（到最后一行为止，不含滚动容器自己的留白）：从内容列的盒子底量到容器的内容顶。
 *  不量 scrollHeight——滚动容器的 scrollHeight 至少是 clientHeight：内容不满一屏时量到的就是视口高本身，
 *  判成「放不下」补了留白；补完再量、减掉留白又判成「放得下」清零——每量一次翻一次。
 *  盒子的视口坐标随滚动平移，要加回滚动偏移才是到内容顶的距离：内容超一屏又贴底时，不加的话量到的是
 *  「还看得见多少」，判据跟着自己刚补的留白翻转（补了就判放得下、清掉又判放不下）。留白加在盒子之后，
 *  不影响盒子底的位置 */
export function contentHeight(flow) {
  const col = flow.querySelector('.fl-root > .fl-col');
  if (!col) return 0;
  return col.getBoundingClientRect().bottom - flow.getBoundingClientRect().top
    - flow.clientTop - (parseFloat(getComputedStyle(flow).paddingTop) || 0)
    + (flow.scrollTop || 0);
}

/** 该补多高的留白：只为「让最后一条消息能滚出浮层」，内容本来就放得下时不留——否则那段留白
 *  直接露在可视区中段，就是一大片空白（用户截图标红）。qh 是浮层量出来的高（0 = 没有排队的话） */
export function queuePad(flow, qh) {
  return qh && contentHeight(flow) > flow.clientHeight - qh ? qh + 8 : 0;
}

/** 把留白写进消息流、把浮层的高写进父容器的 --hg-qpad。值没变就不写（每拍都来一遍的话，写给滚动容器的
 *  padding 会把贴底的用户拽离底）。 */
export function applyQueuePad(flow, qh) {
  const pad = queuePad(flow, qh) + 'px';
  if (flow.style.paddingBottom !== pad) flow.style.paddingBottom = pad;
  const wrap = flow.parentElement;
  const q = qh + 'px';
  if (wrap && wrap.style.getPropertyValue('--hg-qpad') !== q) wrap.style.setProperty('--hg-qpad', q);
}
