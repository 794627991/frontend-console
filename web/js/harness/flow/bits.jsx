// 会话流组件共用的小件：各组件共读的那几样（上下文）、图标、现成的 HTML 串与现成的节点怎么进 React 树、
// 跟着时间走的现在时刻、时间线的标记行。
//
// 图标库里的一枚是一段 SVG 串。公共的点击委托、样式、导轨都认包着它的 <i> 槽——这里照原样放进
// dangerouslySetInnerHTML，不把 SVG 拆成 JSX：拆了每一枚都要另写一份属性表，图标库换了这里不跟。
import { createContext, memo, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import { ICO16 } from '../../core/icons.js';
import { interval } from '../../core/timers.js';
import { oneLine } from './text.js';

/** 会话页建视图时给的那几样，整棵树共用：model（展示模型仓库）、vm（这个会话的视图记忆）、hooks（会话页的
 *  入口：开子代理窗格、贴底、导轨容器）、signal（视图的销毁信号）、still（系统设了「减少动画」）、nav（时间线交给
 *  导轨的「跳到某个回合 / 视口在哪个回合」，见 railmodel 的 createNav）、sub（这是子代理窗格：{ agent, type, label,
 *  desc }；会话流没有这一项）。 */
export const FlowCtx = createContext(null);
export const useFlow = () => useContext(FlowCtx);

/** 用户点了一颗会改高度的按钮：先调它（把那颗按钮交给流级能力按住在原位，见 press.js），再改开合。 */
export function usePress() {
  const { hooks } = useContext(FlowCtx);
  return useCallback((e) => hooks.press(e.currentTarget), [hooks]);
}

/** 图标库里的一枚，包进固定 16px 的槽（库里没有的名字给空槽，不出 undefined）。 */
export const Icon = memo(function Icon({ n }) {
  return <i dangerouslySetInnerHTML={{ __html: ICO16[n] || '' }} />;
});

/** 一段现成的 HTML 串（公共的 markdown 渲染、附件片、diff、图标都是出 HTML 串的）。as 是外层标签。 */
export const Html = memo(function Html({ as: Tag = 'span', html, ...rest }) {
  return <Tag {...rest} dangerouslySetInnerHTML={{ __html: html || '' }} />;
});

/** 把 make 出来的节点挂进 host。先清空再挂：同一个壳再挂一回，多半是快照整体替换、行对象换新，而渲染函数
 *  每回都新建节点——只追加的话旧的那份会留下，两张团队卡就成了四张。 */
export function mountForeign(host, make) {
  host.replaceChildren();
  make((n) => host.appendChild(n));
}

/** 一个现成的节点怎么进树：团队的两张卡是「把节点交给挂载回调」的函数，出的是自己建好的节点。
 *  make 是那个函数，内容签名（sig）变了才重建。卸载时由 React 摘掉节点，挂在节点上的监听随节点丢弃。
 *  as / className 是壳自己的（卡片的那一层就是壳，不另包一层）；rowId 给了壳上带行的记号（找行、对账都认它）。 */
export function Foreign({ as: Tag = 'div', className, make, sig, rowId }) {
  const host = useRef(null);
  const last = useRef(make);
  useLayoutEffect(() => { last.current = make; });
  useEffect(() => {
    mountForeign(host.current, last.current);
  }, [sig]);
  return <Tag ref={host} className={className} data-row={rowId ? 'r' + rowId : undefined} />;
}

/** 现在的时刻。active 为真时每秒跟一走（运行指示的计时、跑着的工具行的耗时）；不用跟时间的组件拿到的是
 *  一个不动的数，不因为时间重画。定时器随销毁信号停。 */
export function useNow(active, signal) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return undefined;
    setNow(Date.now());
    const id = interval(() => setNow(Date.now()), 1000, signal);
    return () => clearInterval(id);
  }, [active, signal]);
  return now;
}

/** 订阅一个外部数据源：src 是 { subscribe, get }，get 回的值变了才重画。 */
export function useSource(src) {
  return useSyncExternalStore(src.subscribe, src.get, src.get);
}

/** 永远不变的数据源：跟着条件切订阅的时候用它占「不订」的那一头（见跟逐字走的那几行）。 */
export const STILL = Object.freeze({ get: () => 0, subscribe: () => () => {} });

// 时间线的标记：上下文压缩、用户叫停、模型切换——两侧细线夹图标与文字。名单之外的标记（警示、原始提示、
// 进程退出）模型那头已经滤掉，走到这儿也不画
export const MarkRow = memo(function MarkRow({ row }) {
  const k = row.mkind;
  const raw = String(row.text || '');
  let icon = '';
  let cls = '';
  let text = '';
  if (k === 'renew') { icon = 'refresh'; text = oneLine(raw, 160) || '上下文压缩'; }
  // 叫停只写状态词，不拼行上的原文：那是账本里认中断痕迹用的标识，不是给人看的话（用户拍板「点击停止后，
  // 状态头显示已停止，和zcode保持一致」）
  else if (k === 'interrupted') { icon = 'stop'; cls = ' stop'; text = '已停止'; }
  else if (k === 'model_switched') { icon = 'next'; text = '已切换模型' + (raw ? ' · ' + oneLine(raw, 80) : ''); }
  if (!icon) return null;
  return (
    <div className={'fl-mark' + cls} data-row={'r' + row.rowId} title={raw.slice(0, 2000)}>
      <Icon n={icon} />
      <span>{text}</span>
    </div>
  );
});
