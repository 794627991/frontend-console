// 子代理实况的落点：子窗格把「这个子代理此刻在干什么」写回主窗里它的那一行。
//
// 行卡是谁画的这里不管：在主窗画消息流的渲染层登记一个写入口，子窗格只管把文字交过来。没人登记时
// 返回 false，调用方自己处理。
let sink = null;

/** 登记写入口；给 null 或不是函数的值就取消。fn(代理号或调用号, 文字) 返回 true 表示已经写下了。 */
export function setAgentLiveSink(fn) {
  sink = typeof fn === 'function' ? fn : null;
}

/** 交一段实况。返回 false = 没人接，或者接的一方没认领。写入口自己出的错不往子窗格冒。 */
export function agentLiveTo(pid, txt) {
  if (!sink) return false;
  try { return sink(pid, txt) === true; } catch (e) { return false; }
}
