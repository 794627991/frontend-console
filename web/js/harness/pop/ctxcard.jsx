// 上下文容量卡（仿 ZCode，圆环悬浮时上浮的那一张）：数据全在界面状态里（ctxRing / compactBase / busy / tps），变了自己重画。
// 画在宿主给的节点里（host，body 上的 .hg-ctx-card——它要能盖住整页，所以不在面板的槽里；开与关在 fx.js）。位置贴着圆环
//（anchor 是圆环的节点）：右缘对齐圆环、卡底在圆环上方 10 像素、右缘最少离视口边 8；每次重画与窗口缩放时重贴。
// 实时速率有 2 秒时效：卡开着、回合在跑时每 500 毫秒重画一次，停更过期就翻回「思考中…」（走 core/timers.js；
// 卡卸掉时 effect 清理里停掉）。旧盘面下后台子代理在飞（hold）与等用户回答交互提问的期间回合还在跑、模型并没有在想：
// 第一行写等待，不写「思考中…」——在等什么由 composer/model.js 的 ctxWaitKind 从 hold 旗与提问卡算。
import { Fragment, useEffect, useLayoutEffect, useState } from 'react';
import { interval } from '../../core/timers.js';
import { ctxCardView, ctxWaitKind } from '../composer/model.js';
import { useUi } from '../useui.js';

export function CtxCard({ store, anchor, host }) {
  const ring = useUi(store, 'ctxRing');
  const base = useUi(store, 'compactBase');
  const busy = useUi(store, 'busy');
  const tps = useUi(store, 'tps');
  const hold = useUi(store, 'hold');
  const asks = useUi(store, 'askCards');
  const [, setTick] = useState(0);
  const live = !!(busy && tps && tps.live > 0 && tps.liveAt > 0);
  useEffect(() => {
    if (!live) return undefined;
    // abort 既停定时器也摘掉 signal 上的监听（signal 在 core/timers.js 里给 interval 挂了一个 abort 监听）
    const ac = new AbortController();
    interval(() => setTick((n) => n + 1), 500, ac.signal);
    return () => ac.abort();
  }, [live]);
  const v = ctxCardView(ring, base, busy, tps, undefined, ctxWaitKind(hold, asks));
  const place = () => {
    if (!host || !anchor) return;
    const rc = anchor.getBoundingClientRect();
    host.style.right = Math.max(8, Math.round(window.innerWidth - rc.right)) + 'px';
    host.style.bottom = Math.round(window.innerHeight - rc.top + 10) + 'px';
  };
  // 每次重画都重贴（数据变了圆环上的字可能变宽，圆环跟着挪）
  useLayoutEffect(place);
  useLayoutEffect(() => {
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, [anchor, host]);
  return (
    <>
      <div className="hg-ctx-head"><b>上下文容量</b><span>{v.head}</span></div>
      <div className="hg-ctx-bar"><i style={{ width: v.pct + '%', background: v.barCol }} /></div>
      <div className="hg-ctx-line">缓存命中率 {v.hit}<span className="hg-ctx-dim">（本会话累计）</span></div>
      {v.bits ? <div className="hg-ctx-line">{v.bits}</div> : null}
      {v.est ? <div className="hg-ctx-dim">{v.est}</div> : null}
    </>
  );
}
