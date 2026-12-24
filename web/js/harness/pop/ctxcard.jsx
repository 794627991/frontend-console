// 上下文容量卡（仿 ZCode，圆环悬浮时上浮的那一张）：数据全在界面状态里（ctxRing / compactBase / busy / tps /
// ctxBreakdown），变了自己重画。
// 画在宿主给的节点里（host，body 上的 .hg-ctx-card——它要能盖住整页，所以不在面板的槽里；开与关在 fx.js）。位置贴着圆环
//（anchor 是圆环的节点）：右缘对齐圆环、卡底在圆环上方 10 像素、右缘最少离视口边 8；每次重画与窗口缩放时重贴。
// 下半张是「估算占比」（用户拍板「按推荐」）：这次请求的上下文由哪些部分组成，数是后端 /ctx_breakdown 整形过的基座组成。
// 界面状态里还没有这一份时整块不出。
import { Fragment, useState, useLayoutEffect } from 'react';
import { ctxCardView } from '../composer/model.js';
import { useUi } from '../useui.js';

const legBody = (p) => (
  <>
    <i className="hg-ctx-dot" data-k={p.id} />
    <span className="hg-ctx-name">{p.label}</span>
    <span className="hg-ctx-num">{p.pct}</span>
  </>
);

/** 分段条 + 图例。图例里有明细的那一行点开看这一类由什么组成，再点收起；同一时刻只开一类。 */
function CtxParts({ v }) {
  const [open, setOpen] = useState(null);
  return (
    <div className="hg-ctx-parts">
      <div className="hg-ctx-cap"><b>估算占比</b>{v.note ? <span className="hg-ctx-dim"> · {v.note}</span> : null}</div>
      {v.parts ? (
        <>
          <div className="hg-ctx-seg">
            {v.parts.map((p) => <i key={p.id} data-k={p.id} style={{ width: p.pct }} />)}
          </div>
          <div className="hg-ctx-legend">
            {v.parts.map((p) => (
              <div className="hg-ctx-leg" key={p.id}>
                {p.items.length ? (
                  <button type="button" className="hg-ctx-row hg-ctx-toggle" data-ctx-part={p.id}
                          aria-expanded={open === p.id} onClick={() => setOpen(open === p.id ? null : p.id)}>
                    {legBody(p)}
                  </button>
                ) : (
                  <div className="hg-ctx-row" data-ctx-part={p.id}>{legBody(p)}</div>
                )}
                {open === p.id ? (
                  <ul className="hg-ctx-items">
                    {p.items.map((it, i) => (
                      <li key={it.name + '#' + i} title={it.name}>
                        <span className="hg-ctx-item">{it.name}</span><span className="hg-ctx-num">{it.tokens}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ))}
          </div>
        </>
      ) : null}
    </div>
  );
}

export function CtxCard({ store, anchor, host }) {
  const ring = useUi(store, 'ctxRing');
  const base = useUi(store, 'compactBase');
  const busy = useUi(store, 'busy');
  const tps = useUi(store, 'tps');
  const bd = useUi(store, 'ctxBreakdown');
  const v = ctxCardView(ring, base, busy, tps, bd);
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
      {v.parts ? <CtxParts v={v.parts} /> : null}
      <div className="hg-ctx-line">平均缓存命中率 {v.hit}</div>
      {v.bits ? <div className="hg-ctx-line">{v.bits}</div> : null}
      {v.est ? <div className="hg-ctx-dim">{v.est}</div> : null}
    </>
  );
}
