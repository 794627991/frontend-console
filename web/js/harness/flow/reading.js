// 读到哪儿了：切走时量下视口停在哪个回合上，切回来照它滚回去。贴着底的不记——切回来照常贴底。
// 认的是内容列里回合（或散段）自己的顶边，不记像素位置：切回来各回合的高度和切走时未必一样
// （屏外的先按估高排，点开的详情要晚一拍才恢复），「哪个回合的顶边离视口顶多远」才是稳的。
// 回合在内容列里各自包在一层壳中（虚拟列表的占位、常驻的最后一轮），所以按 data-turn 找，不认直接子节点。
const NEAR_BOTTOM = 150;       // 离底不超过这么多就算贴着底（与贴底函数不抢滚动条的门限是同一个数）

/** 现在读在哪儿。贴着底、或者内容列里还没有回合：null。 */
export function where(flow, col) {
  if (!col) return null;
  const gap = flow.scrollHeight - flow.scrollTop - flow.clientHeight;
  if (!(gap > NEAR_BOTTOM)) return null;
  const top = flow.getBoundingClientRect().top + flow.clientTop;
  for (const node of col.querySelectorAll('[data-turn]')) {
    const box = node.getBoundingClientRect();
    // 头一个底边过了视口顶的：视口顶落在它里面（偏移为零或负），或者正卡在它上面那一小段空隙里
    if (box.bottom > top) return { key: node.dataset.turn, off: box.top - top };
  }
  return null;
}

/** 滚回读到的那一处，返回这一帧量到的偏差（写之前量的：要回的地方离现在的位置多远，零就是已经在那儿）。
 *  那个回合已经不在窗口里了（被更早的回合挤出去）：null，由调用方贴底。
 *  偏差以每帧开头量到的为准：滚到位之后，渲染阶段里刚进视口的回合才从估高换成真高，位置接着会挪，
 *  写完立刻再量是量不出来的。 */
export function back(flow, col, pos) {
  const node = turnNode(col, pos.key);
  if (!node) return null;
  const top = flow.getBoundingClientRect().top + flow.clientTop;
  const rest = node.getBoundingClientRect().top - top - pos.off;
  if (Math.abs(rest) > 0.5) flow.scrollTop += rest;
  return rest;
}

/** 内容列里回合（或散段）的节点：按它自己的 key 找。没挂在页面上（虚拟列表里滚出视口的）是 null。 */
export function turnNode(col, key) {
  if (!col || !key) return null;
  for (const n of col.querySelectorAll('[data-turn]')) if (n.dataset.turn === key) return n;
  return null;
}
