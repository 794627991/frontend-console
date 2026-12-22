// 斜杠命令的本地结果卡（chatctl.js 的 renderSysCard 写界面状态 _UI.sysCards）。
// 排在消息区末尾、流容器里（与欢迎页同一处，由 page/frame.jsx 的 FlowExtras 画）；每张卡：{ title, rows: [[左, 右], …] }。
// 卡是状态画的、落 DOM 在写状态之后：写完靠这里的 layout effect（DOM 已提交、绘制之前）经 on.cardsLanded 回底，
// renderSysCard 自己那一拍滚不到卡
import { useLayoutEffect } from 'react';

export function SysCards({ list, on }) {
  useLayoutEffect(() => {
    if (list && list.length && on && on.cardsLanded) on.cardsLanded();
  }, [list]);
  if (!list || !list.length) return null;
  return (
    <>
      {list.map((c, i) => (
        <div className="h-syscard" key={i}>
          <div className="h-syscard-t">{c.title}</div>
          {(c.rows || []).map((r, k) => (
            <div className="h-syscard-r" key={k}><b>{r[0]}</b><span>{r[1]}</span></div>
          ))}
        </div>
      ))}
    </>
  );
}
