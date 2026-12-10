// core/guard.js —— 代次凭据：异步回来时认「这一趟是不是已经过期」
//
// 发起一趟异步操作（请求、延时、读文件）之前取一张凭据，回来之后凭据还有效，这一趟才作数。
// 期间又发起过一趟，旧的那趟就过期了——它的结果不许再动界面，否则会把新的盖成旧的。各处
// 原来是自己维护一个序号：发时记下号，回时号对不上就丢；漏了这一步的地方，就是「切得快
// 一点显示的还是上一会话的内容」这类问题的来源。
//
//   const g = guard(tabSignal(conn));   // 一个面板、一类操作一个；信号可以不给
//   const mine = g.claim();             // 取凭据：这一趟开始，之前开始的那些从此过期
//   const j = await fetch(...);
//   if (!g.live(mine)) return;           // 过期：丢弃，不动界面
//   render(j);
//   g.revoke();                         // 只作废、不取号：输入清空要复位、宿主要收尾时用，
//                                       // 在途的那些回来后什么都不动
//
// 凭据是一个整数。给了销毁信号（core/tabs.js 的 tabSignal(conn)），宿主销毁即永久作废——
// 之前取的和之后取的都不作数：面板没了之后才回来的请求动不了界面。
// 「这一趟属于哪个会话、哪个选中项」不归这里管：那是这趟请求的身份，调用方在 live() 之外
// 自己比。

export function guard(signal) {
  let cur = 0;              // 最新一张凭据的号
  let revoked = false;      // 最新那张也已作废：下一次取号之前什么都不作数
  let dead = false;         // 永久作废：宿主已销毁，或者调用方明确停了
  if (signal) {
    if (signal.aborted) dead = true;
    else signal.addEventListener('abort', () => { dead = true; }, { once: true });
  }
  return {
    /** 取一张凭据（从 1 起）；之前取过的从此过期。已经永久作废的，取到的也不作数。 */
    claim() { cur++; revoked = false; return cur; },
    /** 这张凭据还作不作数。没取过的时候什么都不作数——0 不是凭据。 */
    live(ticket) { return !dead && !revoked && cur > 0 && ticket === cur; },
    /** 只作废、不取号：现有的凭据全部过期，之后取的照常。这时没有「新的一趟」，
     *  只是在途的那些回来后不许再动界面——所以不发号，免得凭空多出一张没人取过的有效凭据。 */
    revoke() { revoked = true; },
    /** 永久作废：现有的凭据全部失效，之后取的也不作数。 */
    kill() { dead = true; },
  };
}
