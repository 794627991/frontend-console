// harness/hgpoll.js —— 会话页的周期请求
//
// 周期请求都挂在标签页的销毁信号上，关标签页即全停。它们原来是建页函数里的匿名定时器：
// 关掉标签页之后连接出册，再打开会把建页函数重新跑一遍，匿名定时器没人清得掉——关一次开
// 一次，后台多挂一份。
//
// 这个模块只依赖公共轮询器，不 import 会话域的别的模块（它们多半绕回建页模块，会成环）：
// 销毁信号与要做的事都由调用方传进来，所以它能脱离整个会话页被直接测。
import { poller } from '../core/poll.js';

const pageShown = () => !document.hidden;

/** 忙闲自愈的一拍：事件丢失或竞态让本地的忙闲标志与后端脱节时，拿会话列表纠正。
 *  live() 为 false 表示这一拍已经不作数（轮询停了、后面又发过一拍），不动界面。
 *  deps = { fetch, sid, busy, setBusy }
 *    fetch()   返回 Promise，解析成 { ok, sessions: [{ sid, busy, busy_since }] }
 *    sid()     现在是哪个会话；busy() 本地的忙闲标志
 *    setBusy(on, since) */
export function _hgBusyHeal(live, deps) {
  return Promise.resolve()
    .then(() => deps.fetch())
    .then((j) => {
      if (!live() || !j || !j.ok) return;
      const s = (j.sessions || []).find((x) => x.sid === deps.sid());
      if (s && !!s.busy !== deps.busy()) deps.setBusy(!!s.busy, s.busy_since);
    });
}

/** 起会话页的周期请求；界面都建好之后调一次。
 *  signal   标签页的销毁信号（core/tabs.js 的 tabSignal(conn)）
 *  deps = { sessions, ctx, vision, subTail, busyWanted, fetch, sid, busy, setBusy }
 *    要做的事收一个 live()：回来落地之前先认它，false 表示这一拍已经不作数（轮询停了、
 *    后面又发过一拍），不动界面。各处自己发起的同名调用不传，照常落地
 *    sessions(live) 拉会话列表（用户实锤「两个会话都在活跃，但看不出来该会话活跃」）：会话行的
 *                 忙闲点只在特定时机随刷新重画，别的会话的忙闲变化不触发列表刷新，所以每
 *                 10 秒对账一次；待答徽章最多滞后 10 秒，只在本会话收到提问事件时立刻刷一次
 *    ctx(live)     拉当前会话的上下文用量（用户要求实时刷新）：每轮结束另有一次，这里每 5 秒
 *                 一次，生成中也能看到用量在涨
 *    vision(live)  识图按钮的开关态：保存或开关变化后由面板流程刷新，这里每 30 秒兜底刷一次
 *    subTail()     子代理窗格的巡检：冻住的窗格自愈、给在跑的子代理追转写的尾部，每 2 秒一次。
 *                 它当场做完、不留异步，不用认 live
 *    busyWanted() 为 false 时忙闲自愈不发：只读期、没有会话、投影还没到
 *    其余四个给 _hgBusyHeal
 *  页面藏着的时候一拍都不发（回到前台，下一拍照常）。返回五个轮询器（{ stop, poke }），
 *  一般不用管它们，关标签页自动停。 */
export function _hgPollStart(signal, deps) {
  const base = { signal, immediate: false };
  return [
    poller((live) => deps.sessions(live), Object.assign({}, base, { ms: 10000, visible: pageShown })),
    poller((live) => deps.ctx(live), Object.assign({}, base, { ms: 5000, visible: pageShown })),
    poller((live) => _hgBusyHeal(live, deps),
           Object.assign({}, base, { ms: 5000, visible: () => pageShown() && deps.busyWanted() })),
    poller((live) => deps.vision(live), Object.assign({}, base, { ms: 30000, visible: pageShown })),
    poller(() => deps.subTail(), Object.assign({}, base, { ms: 2000, visible: pageShown })),
  ];
}
