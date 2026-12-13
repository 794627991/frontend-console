// 会话流的一个回合：标题头、用户气泡、过程段、单独成行的子代理 / 待办 / 没归类的工具 / 单独一条的思考 / 并进来的
// 分割线与团队的两张卡、结论、轮尾痕迹、运行指示——按顺序。一个回合是虚拟列表里的一个单元（最后一轮常驻文档流，
// 见 timeline.jsx）：它自己的行没变、也没在跑，这一行就不重画。
import { memo } from 'react';
import { lastTextItem } from './model.js';
import { MarkRow } from './bits.js';
import { AgentRow, CardRow, Loose, LiveRow, SourceHead, TextRow, TodoRow, UserBubble } from './items.js';
import { ThinkRow, ToolRow, WorkSeg } from './work.js';

export const Turn = memo(function Turn({ unit, afterLoose }) {
  if (unit.loose) return <Loose unit={unit} />;
  const last = lastTextItem(unit);
  return (
    <section className={afterLoose ? 'fl-turn after-loose' : 'fl-turn'} data-turn={unit.key}>
      {unit.woken ? <SourceHead unit={unit} /> : null}
      {unit.user ? <UserBubble row={unit.user} /> : null}
      {unit.items.map((it) => <TurnItem key={it.key} it={it} unit={unit} isLast={it === last} />)}
      {/* 回合被中断的痕迹不随过程折叠——过程收着的时候也要看得出这一回合是停在那儿的 */}
      {unit.tail.map((row) => <MarkRow key={'tail' + row.rowId} row={row} />)}
      {unit.running ? <LiveRow unit={unit} /> : null}
    </section>
  );
});

/** 回合里按顺序该有的每一条。条目的类型逐个点名，不设兜底的那一支。 */
export function TurnItem({ it, unit, isLast }) {
  if (it.type === 'work') return <WorkSeg seg={it} unit={unit} />;
  if (it.type === 'text') {
    // 逐字流出中的正文不画，等定稿帧一次渲染（用户拍板「正文逐字 可以不做，直接md整块出吧」）
    return it.streaming ? null : <TextRow item={it} unit={unit} isLast={isLast} />;
  }
  if (it.type === 'user') return <UserBubble row={it.row} />;
  if (it.type === 'agent') return <AgentRow item={it} />;
  if (it.type === 'todo') return <TodoRow item={it} />;
  // 没归到三类里的工具：单独成行，与过程段里的工具行同款
  if (it.type === 'tool') return <ToolRow item={it} unit={unit} />;
  // 段里只有一条思考时不套汇总头，它自己就是一行
  if (it.type === 'think') return <ThinkRow item={it} unit={unit} />;
  if (it.type === 'mark') return <MarkRow row={it.row} />;
  // 团队的两张卡并进了回合：按原位单独成行
  if (it.type === 'card') return <CardRow row={it.row} />;
  return null;
}
