// 会话流组件共用的小件：各组件共读的那几样（上下文）、图标、现成的 HTML 串怎么进 React 树、
// 跟着时间走的现在时刻、时间线的标记行。
//
// 图标库里的一枚是一段 SVG 串。这里照原样放进 dangerouslySetInnerHTML 的 <i> 槽，不把 SVG 拆成 JSX：
// 拆了每一枚都要另写一份属性表，图标库换了这里不跟。
import { createContext, memo, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import { ICO16 } from '../../core/icons.js';
import { interval } from '../../core/timers.js';
import { _hgModelArrow } from '../base.js';
import { clipChars, oneLine, teamNoteLine } from './text.js';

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

// 时间线的标记：上下文压缩、用户叫停、模型切换、团队通知——两侧细线夹图标与文字。名单之外的标记（警示、原始
// 提示、进程退出）模型那头已经滤掉，走到这儿也不画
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
  // 两头都还原成模型名本身（规则在 base.js），悬浮里的全文同样还原——历史行的原文还带着供应方标识
  else if (k === 'model_switched') { icon = 'next'; const t = _hgModelArrow(raw); text = '已切换模型' + (t ? ' · ' + oneLine(t, 80) : ''); }
  // 团队通知：叫醒这一回合的是哪个成员的完成 / 汇报。悬浮里是全文，最多 8000 字（与后端事件的截断一致；
  // 几条合并后最长 3000 字）。截断按字符不按码元（clipChars）：按码元会把跨在边界上的字符切成半个
  else if (k === 'sysnote' && row.skind === 'team-note') { icon = 'users'; text = teamNoteLine(raw); }
  if (!icon) return null;
  return (
    <div className={'fl-mark' + cls} data-row={'r' + row.rowId} title={clipChars(k === 'model_switched' ? _hgModelArrow(raw) : raw, 8000)}>
      <Icon n={icon} />
      <span>{text}</span>
    </div>
  );
});
