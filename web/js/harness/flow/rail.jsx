// 回合导航轨：会话页左缘的竖向刻度轨，一回合一枚；悬停预览提问、点击跳到那个回合、视口所在的回合高亮。
// 指针或键盘焦点靠近时那一枚是峰、两侧各两枚按距离递减变长成一座山峰（railPeak）；会话页不够宽时整条不出
//（容器查询，样式在 harness.css），左留白让给正文。
// 外壳是会话页自己的那个容器（在 React 树外面，位置与尺寸归会话页的样式），这里只往里面画刻度；外壳上的几个类名
// 也由这里管：show（有刻度才出）、more-up / more-dn（那一头还有刻度没露出来，样式据此渐隐）。
//
// 刻度是展示模型给的清单（railmodel 文件头）：不要求全部历史都在手里。点窗口之外的那一枚，先把历史取到那个回合在
// 手里为止，到了再跳；取的过程中那一枚亮着等。跳转与「视口现在在哪个回合」都由时间线提供（上下文里的 nav，时间线
// 挂上才有）：它拿着虚拟器，知道每个回合排在多高、哪个挂在页面上。
// 刻度用这里自己的类名，不带旧导轨委托认的那几个——容器上那条旧的点击委托认不出它们，不会动。
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { raf, rafSlot } from '../../core/raf.js';
import { useFlow, useSource } from './bits.js';
import { _UI } from '../base.js';
import { useUi } from '../useui.js';
import { RAIL_MIN_TICKS, railActive, railBring, railPeak, railTarget, waitStep } from './railmodel.js';

export function Rail({ el }) {
  const { model, nav, scrollEl, signal } = useFlow();
  // 主区详情的焦点状态（界面状态仓库 base.js 的 focusSub）：焦点在子代理详情时不画主会话的刻度（只读视图），
  // 也不用手管 class——不在焦点时按此刻的刻度数自己算（焦点期间主会话又添了回合，切回来也是当刻的显示）
  const focusSub = useUi(_UI, 'focusSub');
  const api = useSource(nav);
  const snap = useSource(model.view);
  const ticks = useSource(model.ticks);
  const count = ticks.length;
  const [at, setAt] = useState({ at: 0, bottom: true });
  const [wait, setWait] = useState(null);       // 正在为哪一枚取历史：{ key 回合号, tries 发起过几趟 }
  const scRef = useRef(null);
  const active = railActive(ticks, at.at, at.bottom);

  /** 视口此刻在哪个回合：导航能力还没交出来（时间线没挂上）就不动。 */
  const look = () => { if (api) setAt(api.where()); };
  /** 轨的两头还有没有刻度没露出来：写在外壳的类名上。 */
  const more = () => {
    const sc = scRef.current;
    if (!sc) return;
    el.classList.toggle('more-up', sc.scrollTop > 1);
    el.classList.toggle('more-dn', sc.scrollTop + sc.clientHeight < sc.scrollHeight - 1);
  };
  // 贴底的那一跳也经时间线发起：它会作废还在跑的上一跳校准（连点两枚时，后一跳不被前一跳拽回去）
  const pick = (k) => {
    const t = railTarget(ticks, snap.units, k);
    if (!t || !api) return;
    if (t.need) { api.stay(); setWait({ key: t.key, tries: 0 }); return; }
    setWait(null);
    api.jump(t);
  };

  // 点了窗口之外的那一枚：把包含那个回合开头的那一页直达取回来，到了再跳（任何距离一次往返，见仓库的 loadPage）。
  // 取页回来都再看一眼——「到了没有」与点下去那一下是同一条规则（railTarget）：窗口常常正是从一个回合中间截断的，
  // 只看回合号的话它的后半截本来就在手里，会不取页就跳到被截断的地方
  useEffect(() => {
    if (!wait || !api) return undefined;
    const k = ticks.findIndex((t) => t.key === wait.key);
    if (k < 0) { setWait(null); return undefined; }
    const t = railTarget(ticks, snap.units, k);
    const act = waitStep(wait.tries, { has: !t.need, older: snap.older, gaps: snap.gaps, loading: snap.loading });
    if (act === 'jump') { setWait(null); api.jump(t); }
    // 取的那一页由仓库认缺口：目标落在上一次直达留下的缺口里就插进那道缺口，不然接在最前面
    else if (act === 'fetch') { setWait({ key: wait.key, tries: wait.tries + 1 }); model.jumpTo(ticks[k].at); }
    else if (act === 'give') setWait(null);
    return undefined;
  }, [wait, snap, ticks, api, model]);

  // 显隐归外壳：没有刻度就不出导轨；拆的时候收起来
  useLayoutEffect(() => {
    el.classList.toggle('show', !focusSub && count >= RAIL_MIN_TICKS);
  }, [el, count, focusSub]);
  useEffect(() => () => el.classList.remove('show', 'more-up', 'more-dn'), [el]);

  // 高亮换了一枚：它冒出刻度区的可见范围才滚进来。只在换了一枚的时候问——用户正在轨上翻的时候高亮没换，
  // 翻到哪儿就停在哪儿（每次提交都拽的话轨等于翻不动）
  useLayoutEffect(() => {
    const sc = scRef.current;
    const t = active >= 0 ? sc && sc.children[active] : null;
    if (!t) return;
    const to = railBring(t.offsetTop, t.offsetHeight, sc.scrollTop, sc.clientHeight);
    if (to !== null) sc.scrollTop = to;
  }, [active, count]);

  // 视口在哪个回合：滚动时看（一帧合一次）；导航能力交出来了、刻度数变了也看一次
  useEffect(() => {
    if (!api || count < RAIL_MIN_TICKS) return undefined;
    const slot = rafSlot(look, signal);
    scrollEl.addEventListener('scroll', () => slot.ask(), { signal, passive: true });
    look();
    return () => slot.cancel();
  }, [api, scrollEl, signal, count]);

  // 两头还有没有刻度：每次提交之后量（挂上去那一拍还没排好版，下一帧再量一次）；轨上滚动时也量（一帧合一次）
  useLayoutEffect(() => {
    more();
    raf(more, signal);
    return undefined;
  });
  useEffect(() => {
    const sc = scRef.current;
    if (!sc) return undefined;
    const slot = rafSlot(more, signal);
    sc.addEventListener('scroll', () => slot.ask(), { signal, passive: true });
    return () => slot.cancel();
  }, [signal]);

  if (!el) return null;
  return createPortal(<RailTicks ticks={ticks} active={active} wait={wait ? wait.key : ''} onPick={pick} scrollRef={scRef} />, el);
}

/** 刻度本身：装在轨内的滚动区里（装不下时滚动，滚动条不露）。只管画，不管它挂在哪儿、数据从哪儿来。
 *  wait 是正在等历史的那一枚的回合号：它亮着，告诉用户点上了。
 *  指针或键盘焦点落在哪一枚上，哪一枚就是峰、两侧各两枚按距离递减变长（railPeak，尺寸在 flow.css）；
 *  移开就消失，静止时刻度大小统一。 */
export function RailTicks({ ticks, active, wait, onPick, scrollRef }) {
  const [near, setNear] = useState(-1);
  const cls = (t, k) => {
    const p = railPeak(near, k);
    return 'fl-rail-t' + (p ? ' ' + p : '') + (k === active ? ' act' : t.key === wait ? ' wait' : '');
  };
  return (
    <div className="fl-rail-scroll" ref={scrollRef} onPointerLeave={() => setNear(-1)}>
      {ticks.map((t, k) => (
        <button type="button" key={t.key} className={cls(t, k)}
                data-turn={t.key} title={t.text || '跳转'} aria-label={'跳转到第 ' + (k + 1) + ' 条提问'}
                onPointerEnter={() => setNear(k)} onPointerLeave={() => setNear(-1)}
                onFocus={() => setNear(k)} onBlur={() => setNear(-1)}
                onClick={() => onPick(k)}>
          <i />
        </button>
      ))}
    </div>
  );
}
