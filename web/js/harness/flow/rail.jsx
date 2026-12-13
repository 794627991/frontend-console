// 回合导航轨：会话页左缘的竖向刻度轨，一回合一枚；悬停预览提问、点击跳到那个回合、视口所在的回合高亮并摆到正中。
// 外壳是会话页自己的那个容器（在 React 树外面，位置与尺寸归会话页的样式），这里只往里面画刻度。
//
// 刻度是展示模型给的清单（railmodel 文件头）：不要求全部历史都在手里。点窗口之外的那一枚，先把历史取到那个回合在
// 手里为止，到了再跳；取的过程中那一枚亮着等。跳转与「视口现在在哪个回合」都由时间线提供（上下文里的 nav，时间线
// 挂上才有）：它拿着虚拟器，知道每个回合排在多高、哪个挂在页面上。
// 刻度用这里自己的类名，不带旧导轨委托认的那几个——容器上那条旧的点击委托认不出它们，不会动。
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { raf, rafSlot } from '../../core/raf.js';
import { useFlow, useSource } from './bits.js';
import { RAIL_MIN_TICKS, railActive, railTarget, waitStep } from './railmodel.js';

const PAGE = 0.8;            // 翻页钮一次滚多少个刻度区的高
const EDGE = 8;              // 刻度区离两头不到这么多就算到头

export function Rail({ el }) {
  const { model, nav, scrollEl, signal } = useFlow();
  const api = useSource(nav);
  const snap = useSource(model.view);
  const ticks = useSource(model.ticks);
  const count = ticks.length;
  const [at, setAt] = useState({ at: 0, bottom: true });
  const [flip, setFlip] = useState({ up: false, dn: false });
  const [wait, setWait] = useState(null);       // 正在为哪一枚取历史：{ key 回合号, tries 发起过几趟 }
  const scRef = useRef(null);
  const active = railActive(ticks, at.at, at.bottom);

  /** 视口此刻在哪个回合：导航能力还没交出来（时间线没挂上）就不动。 */
  const look = () => { if (api) setAt(api.where()); };
  /** 翻页钮按刻度区此刻溢出多少显隐。每次提交之后都会量：值没变就把原来的那份还回去，不再排一次提交。 */
  const pager = () => {
    const sc = scRef.current;
    if (!sc) return;
    const over = sc.scrollHeight - sc.clientHeight > EDGE;
    setFlip((old) => {
      const next = { up: over && sc.scrollTop > EDGE, dn: over && sc.scrollTop + sc.clientHeight < sc.scrollHeight - EDGE };
      return old.up === next.up && old.dn === next.dn ? old : next;
    });
  };
  // 贴底的那一跳也经时间线发起：它会作废还在跑的上一跳校准（连点两枚时，后一跳不被前一跳拽回去）
  const pick = (k) => {
    const t = railTarget(ticks, snap.units, k);
    if (!t || !api) return;
    if (t.need) { api.stay(); setWait({ key: t.key, tries: 0 }); return; }
    setWait(null);
    api.jump(t);
  };

  // 点了窗口之外的那一枚：把历史取到那个回合的开头在手里为止，到了再跳。每一趟取页回来都再看一眼——
  // 「到了没有」与点下去那一下是同一条规则（railTarget）：窗口常常正是从一个回合中间截断的，只看回合号的话
  // 它的后半截本来就在手里，会不取页就跳到被截断的地方
  useEffect(() => {
    if (!wait || !api) return undefined;
    const k = ticks.findIndex((t) => t.key === wait.key);
    if (k < 0) { setWait(null); return undefined; }
    const t = railTarget(ticks, snap.units, k);
    const act = waitStep(wait.tries, { has: !t.need, older: snap.older, loading: snap.loading });
    if (act === 'jump') { setWait(null); api.jump(t); }
    else if (act === 'fetch') { setWait({ key: wait.key, tries: wait.tries + 1 }); model.loadOlder(ticks[k].at); }
    else if (act === 'give') setWait(null);
    return undefined;
  }, [wait, snap, ticks, api, model]);

  // 显隐归外壳：没有刻度就不出导轨；拆的时候收起来
  useLayoutEffect(() => { el.classList.toggle('show', count >= RAIL_MIN_TICKS); }, [el, count]);
  useEffect(() => () => el.classList.remove('show'), [el]);

  // 视口在哪个回合：滚动时看（一帧合一次）；导航能力交出来了、刻度数变了也看一次
  useEffect(() => {
    if (!api || count < RAIL_MIN_TICKS) return undefined;
    const slot = rafSlot(look, signal);
    scrollEl.addEventListener('scroll', () => slot.ask(), { signal, passive: true });
    look();
    return () => slot.cancel();
  }, [api, scrollEl, signal, count]);

  // 每次提交之后：高亮的那一枚摆到刻度区正中，翻页钮重量一次（挂上去那一拍还没排好版，下一帧再量一次）
  useLayoutEffect(() => {
    const sc = scRef.current;
    if (!sc) return undefined;
    pager();
    const t = active >= 0 ? sc.children[active] : null;
    if (t) {
      const want = t.offsetTop - sc.clientHeight / 2;
      if (Math.abs(want - sc.scrollTop) > 40) sc.scrollTop = want;
    }
    raf(pager, signal);
    return undefined;
  });

  if (!el) return null;
  return createPortal(
    <RailTicks ticks={ticks} active={active} wait={wait ? wait.key : ''} flip={flip} onPick={pick} onScroll={pager} scrollRef={scRef} />,
    el,
  );
}

/** 刻度本身：翻页钮在两头、刻度在中间的滚动区里（装不下时滚动）。只管画，不管它挂在哪儿、数据从哪儿来。
 *  wait 是正在等历史的那一枚的回合号：它亮着，告诉用户点上了。 */
export function RailTicks({ ticks, active, wait, flip, onPick, onScroll, scrollRef }) {
  const page = (dir) => {
    const sc = scrollRef.current;
    if (sc) sc.scrollTop += dir * sc.clientHeight * PAGE;
  };
  const cls = (t, k) => {
    if (k === active) return 'fl-rail-t act';
    return t.key === wait ? 'fl-rail-t wait' : 'fl-rail-t';
  };
  return (
    <>
      <button type="button" className="fl-rail-pg up" title="更早" hidden={!flip.up} onClick={() => page(-1)}>▲</button>
      <div className="fl-rail-scroll" ref={scrollRef} onScroll={onScroll}>
        {ticks.map((t, k) => (
          <button type="button" key={t.key} className={cls(t, k)}
                  data-turn={t.key} title={t.text || '跳转'} aria-label={'跳转到第 ' + (k + 1) + ' 条提问'}
                  onClick={() => onPick(k)}>
            <i />
          </button>
        ))}
      </div>
      <button type="button" className="fl-rail-pg dn" title="更近" hidden={!flip.dn} onClick={() => page(1)}>▼</button>
    </>
  );
}
