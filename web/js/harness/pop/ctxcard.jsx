// 上下文容量卡（仿 ZCode，圆环悬浮时上浮的那一张）：数据全在界面状态里（ctxRing / compactBase / busy / tps），变了自己重画。
// 画在宿主给的节点里（host，body 上的 .hg-ctx-card——它要能盖住整页，所以不在面板的槽里；开与关在 fx.js）。位置贴着圆环
//（anchor 是圆环的节点）：右缘对齐圆环、卡底在圆环上方 10 像素、右缘最少离视口边 8；每次重画与窗口缩放时重贴。
import { Fragment, useLayoutEffect } from 'react';
import { ctxCardView } from '../composer/model.js';
import { useUi } from '../useui.js';

export function CtxCard({ store, anchor, host }) {
  const ring = useUi(store, 'ctxRing');
  const base = useUi(store, 'compactBase');
  const busy = useUi(store, 'busy');
  const tps = useUi(store, 'tps');
  const v = ctxCardView(ring, base, busy, tps);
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
