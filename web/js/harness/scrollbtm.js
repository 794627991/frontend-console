// 会话页「滚到底」的唯一入口。会话流跟着底部走的状态归它自己（flow/follow.js），贴底也只有它做；会话页别处——发完消息、
// 队列条与提问卡来了、「回到最新」钮——要滚到底都经这里，不再各写一套「scrollTop = scrollHeight」。
import { _HG } from './base.js';

/** 滚到底。force 为真无条件贴（用户点的、或者调用方已经判定过用户贴着底）；否则只在会话流还跟着底部走的时候贴——
 *  用户翻上去看历史时不抢滚动条（用户实测「看之前思考时 AI 一回复就被拉到最下面」）。
 *  跟不跟着只认会话流的那个状态（_HG.stickBtm，flow/convhost.js 写），不按「离底多远」另判一套。
 *  会话流还没建（欢迎页）或者已经拆了：没什么可滚的。 */
export function toBottom(force) {
  const cur = _HG.v4Cur;
  const go = cur && cur.render && cur.render.toBottom;
  if (go && (force || _HG.stickBtm)) go();
}
