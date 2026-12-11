// core/poll.js —— 周期性向后端要数据的唯一写法
//
// 「每隔几秒拉一次状态」一律走 poller，不手写「setInterval + 在途布尔 + 自增序号」：那样每处
// 各管各的，四项保护漏哪项哪项出事——
//   · 不可见也发：后台标签、藏起来的面板照样打后端；
//   · 上一次没回来又发下一次：后端一慢，请求就堆起来；
//   · 面板销毁后在途的那一次回来照旧动界面：写进新面板，或者一片已经不在页面上的元素；
//   · 定时器没人清：面板关一次开一次，后台多挂一份。
//
// poller(fn, opts) → { stop, poke }
//   fn(live)        每一拍调一次，可以返回 Promise。live() 留到异步回来之后再调：false 表示
//                   这一拍已经不作数（轮询停了，或者后面已经又发过一拍），别再动界面
//   opts.ms         间隔（毫秒）。一拍回来之后才排下一拍，两拍不会叠在一起
//   opts.immediate  true 时第一拍立刻发（默认）；false 时先等一个间隔——建面板时自己已经
//                   拉过一次的用它，免得重复
//   opts.visible()  返回 false 的那一拍跳过不发（面板藏着、标签在后台）；不给就每拍都发
//   opts.maxWait    一拍最多等多久（默认间隔的四倍，不少于 8000 毫秒）：请求挂死也不卡住
//                   后面的拍。放开的那一刻挂死的那一拍就不作数了——它过一会儿才回来也不动界面
//   opts.signal     宿主的销毁信号：作废即停（标签页用 core/tabs.js 的 tabSignal(conn)）
//   stop()          停。之后不再发，在途那一拍的 live() 变成 false
//   poke()          立刻补一拍（面板从藏着变成看得见、标签回到前台时调）；在途中或已停就不发。
//                   工程里现在还没有调用它的地方：各处的轮询按间隔自己走，回到前台最多等
//                   一个间隔
//
// 一拍抛错、请求失败，都不影响后面的拍。哪一拍还作数走 core/guard.js 的代次凭据。这个模块
// 只在函数里取全局的定时器，测试可以把它们换成假的直接调用。
import { guard } from './guard.js';

const MIN_WAIT = 8000;

export function poller(fn, opts) {
  const o = opts || {};
  const ms = o.ms;
  // 间隔必须给、且是正数：不给的话排下一拍按 0 毫秒算，成了忙轮询
  if (!(typeof ms === 'number' && ms > 0)) {
    throw new TypeError('poller：opts.ms（间隔，毫秒）必须给、且是正数');
  }
  const visible = o.visible;
  const maxWait = o.maxWait || Math.max(ms * 4, MIN_WAIT);
  let timer = 0;            // 排着还没发的下一拍
  let watchdog = 0;         // 在途那一拍的看门狗
  let running = false;      // 有一拍在途
  let stopped = false;
  const ticket = guard(o.signal);   // 期号：哪一拍还作数；宿主销毁即全不作数

  function schedule(delay) {
    timer = setTimeout(tick, delay == null ? ms : delay);
  }
  function settle() {
    clearTimeout(watchdog);
    watchdog = 0;
    running = false;
    if (!stopped) schedule();
  }
  function tick() {
    timer = 0;
    if (stopped) return;
    if (hidden()) { schedule(); return; }
    running = true;
    const my = ticket.claim();       // 新的一拍：在途的旧一拍从此过期
    let settled = false;
    const done = () => { if (settled) return; settled = true; settle(); };
    watchdog = setTimeout(() => {
      // 等不到了：这一拍从此不作数——它过一会儿才回来，不许再动界面。排着的下一拍自己取新号
      ticket.revoke();
      done();
    }, maxWait);
    // 同步就发：建出来立刻销毁的那一瞬间不发请求，排到微任务里就拦不住了
    let r;
    try { r = fn(() => ticket.live(my)); } catch (_) { done(); return; }
    Promise.resolve(r).then(done, done);
  }
  function hidden() {
    if (!visible) return false;
    try { return !visible(); } catch (_) { return true; }    // 判不了可见性就当看不见：宁可不发
  }
  function stop() {
    stopped = true;
    ticket.kill();
    clearTimeout(timer);
    clearTimeout(watchdog);
    timer = 0;
    watchdog = 0;
  }
  function poke() {
    if (stopped || running) return;
    clearTimeout(timer);
    tick();
  }

  if (o.signal) {
    if (o.signal.aborted) return { stop() {}, poke() {} };   // 宿主已经没了：什么都不排
    o.signal.addEventListener('abort', stop, { once: true });
  }
  if (o.immediate === false) schedule(); else tick();
  return { stop, poke };
}
