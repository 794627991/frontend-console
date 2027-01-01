// 上下文容量卡（仿 ZCode，圆环悬浮时上浮的那一张）：数据全在界面状态里（ctxRing / compactBase / busy / tps /
// ctxBreakdown / reqStats），变了自己重画。
// 画在宿主给的节点里（host，body 上的 .hg-ctx-card——它要能盖住整页，所以不在面板的槽里；开与关在 fx.js）。位置贴着圆环
//（anchor 是圆环的节点）：右缘对齐圆环、卡底在圆环上方 10 像素、右缘最少离视口边 8；每次重画与窗口缩放时重贴。
// 实时速率有 2 秒时效：卡开着、回合在跑时每 500 毫秒重画一次，停更过期「实时」那一行就收掉（走 core/timers.js；
// 卡卸掉时 effect 清理里停掉）——不拿别的词占位（用户令「不计算的时候不要有思考中」）。等用户回答交互提问的期间
// 回合还在跑、模型并没有在想：另给一句等待（在等什么由 composer/model.js 的 ctxWaitKind 从提问卡算）。
// 下半张三块：「估算占比」（用户拍板「按推荐」）是后端 /ctx_breakdown 整形过的基座组成，界面状态里还没有这一份时整块不出；
// 「速度」「用量」两组行由 ctxCardView 整形好（标签左、等宽数右），没有数据的行不出。
import { useEffect, useLayoutEffect, useState } from 'react';
import { interval } from '../../core/timers.js';
import { ctxCardView, ctxWaitKind } from '../composer/model.js';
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

/** 一组「标签左、值右」的行（速度 / 用量）。一行都没有时整组不出；实时那一行带一颗跳动的点。 */
function CtxRows({ title, rows }) {
  if (!rows.length) return null;
  return (
    <div className="hg-ctx-group">
      <div className="hg-ctx-cap"><b>{title}</b></div>
      {rows.map((r) => (
        <div className="hg-ctx-kv" key={r.k} data-ctx-k={r.k}>
          <span className="hg-ctx-k">{r.k === 'live' ? <i className="hg-ctx-live" aria-hidden="true" /> : null}{r.label}</span>
          <span className="hg-ctx-num">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

export function CtxCard({ store, anchor, host }) {
  const ring = useUi(store, 'ctxRing');
  const base = useUi(store, 'compactBase');
  const busy = useUi(store, 'busy');
  const tps = useUi(store, 'tps');
  const asks = useUi(store, 'askCards');
  const bd = useUi(store, 'ctxBreakdown');
  const rs = useUi(store, 'reqStats');
  const [, setTick] = useState(0);
  const live = !!(busy && tps && tps.live > 0 && tps.liveAt > 0);
  useEffect(() => {
    if (!live) return undefined;
    // abort 既停定时器也摘掉 signal 上的监听（signal 在 core/timers.js 里给 interval 挂了一个 abort 监听）
    const ac = new AbortController();
    interval(() => setTick((n) => n + 1), 500, ac.signal);
    return () => ac.abort();
  }, [live]);
  const v = ctxCardView(ring, base, busy, tps, undefined, ctxWaitKind(asks), bd, rs);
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
      {v.waiting ? <div className="hg-ctx-dim hg-ctx-note">{v.waiting}</div> : null}
      <CtxRows title="速度" rows={v.speed} />
      <CtxRows title="用量" rows={v.usage} />
      {v.est ? <div className="hg-ctx-dim hg-ctx-note">{v.est}</div> : null}
    </>
  );
}
