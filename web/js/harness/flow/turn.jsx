// 会话流的一个回合：标题头、用户气泡、过程段、单独成行的子代理 / 待办 / 没归类的工具 / 单独一条的思考 / 并进来的
// 分割线、结论、轮尾痕迹、运行指示——按顺序。一个回合是虚拟列表里的一个单元（最后一轮常驻文档流，
// 见 timeline.jsx）：它自己的行没变、也没在跑，这一行就不重画。
//
// 回合整体还套着一层「已工作」（History）：最后一条正文之前的一切都在它里面，做完后收成一行头、只留结论在外面
//（规则见 model.js 文件头）。这层容器从回合一开始就在：条目一出来就归进去，回合一结束只是收拢，条目不用挪窝。
//
// 结论下方的附件卡片由结论那一行自己画（items.jsx）；一条正文都没有的回合由回合在条目之后、轮尾痕迹之前画同一个
// 组件——卡片仍在回合的 section 里面，虚拟列表量的是整个回合的高度，它长出来跟结论行下出卡走的是同一条路。
import { memo, useContext, useRef } from 'react';
import { durationText, elapsedMs } from './text.js';
import { histFoldable, histOpen } from './viewmem.js';
import { FlowCtx, Icon, MarkRow, usePress, useSource } from './bits.js';
import { AgentRow, Loose, LiveRow, SourceHead, SteerRow, TextRow, TodoRow, UserBubble } from './items.js';
import { ThinkRow, ToolRow, WorkSeg } from './work.js';
import { PreviewCards } from './cards.js';

// 「已工作」里条目超过这么多就不做高度动画，理由同过程段
const HIST_HEAVY = 12;

// 没取回来的那一段历史（直达取页留下的缺口，见仓库的 loadPage）：一条。点它取靠右的一页接上——到头了或接上了
// 左侧，缺口合上，不然变窄还在原位。有页在途时画「正在加载」、不许再点
export const GapBar = memo(function GapBar({ unit }) {
  const { model } = useContext(FlowCtx);
  const snap = useSource(model.view);
  const loading = !!(snap && snap.loading);
  return (
    <div className="fl-gap" data-gap={unit.key}>
      <button type="button" className="fl-gap-btn" disabled={loading} onClick={() => model.fillGap(unit.before)}>
        {loading ? '正在加载更早的内容…' : '这里还有更早的内容没加载 · 加载'}
      </button>
    </div>
  );
});

export const Turn = memo(function Turn({ unit, afterLoose }) {
  const { sub } = useContext(FlowCtx);
  if (unit.gap) return <GapBar unit={unit} />;
  if (unit.loose) return <Loose unit={unit} />;
  return (
    <section className={afterLoose ? 'fl-turn after-loose' : 'fl-turn'} data-turn={unit.key}>
      {unit.woken ? <SourceHead unit={unit} /> : null}
      {unit.user ? <UserBubble row={unit.user} /> : null}
      {placeItems(unit, sub)}
      {/* 没有正文行的回合：卡片挂在回合自己的末尾（出不出、出什么由 PreviewCards 现算，没有卡时这里什么都不画） */}
      {unit.cards ? <PreviewCards unit={unit} /> : null}
      {/* 回合被中断的痕迹不随过程折叠——过程收着的时候也要看得出这一回合是停在那儿的 */}
      {unit.tail.map((row) => <MarkRow key={'tail' + row.rowId} row={row} />)}
      {unit.running ? <LiveRow unit={unit} /> : null}
    </section>
  );
});

/** 回合里的条目按顺序摆：打了记号的归进「已工作」，其余的（续话的气泡、最后一条正文与它之后的）
 *  照原位。「已工作」被气泡隔成几段时头只在第一段上，几段同开同合。 */
function placeItems(unit, sub) {
  const out = [];
  const foldable = histFoldable(unit, sub);
  let first = true;
  for (let i = 0; i < unit.items.length; i++) {
    const it = unit.items[i];
    if (!it.hist) {
      out.push(<TurnItem key={it.key} it={it} unit={unit} isLast={it === unit.final} />);
      continue;
    }
    let j = i;
    while (j < unit.items.length && unit.items[j].hist) j++;
    out.push(<History key={'hist' + it.key} unit={unit} items={unit.items.slice(i, j)} head={first} />);
    first = false;
    i = j - 1;
  }
  return out;
}

/** 回合的「已工作」。收得起来的时候才有头、才谈得上开合（见 viewmem.js）；收不起来的（在跑、出了事、没有结论）
 *  不带样式地摊着，里面的条目看起来与直接摊在回合里一样。装过一次之后收起也留着条目（收起的动画要有内容可收）；
 *  一画出来就是收着的（翻回来的历史回合）一个条目都不装。
 *  头照 ZCode：一行文字（已工作、用了多久）加一枚折叠箭头，没有图标；展开之后里面的条目与结论同一级——不缩进、
 *  不带导线（用户拍板「zcode的已工作，前面没有笔状svg图标」「是和最后结论是同缩进的(同级别)，没有前面的指引线」
 *  「都保持一致」；样子在 flow.css 的 .fl-hist 那一段）。 */
function History({ unit, items, head }) {
  const { vm, sub } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const foldable = histFoldable(unit, sub);
  const open = !foldable || histOpen(vm.mem, unit, sub);
  const ever = useRef(!foldable);
  if (open) ever.current = true;
  return (
    <div className={'fl-hist' + (foldable ? '' : ' bare') + (open ? '' : ' closed')
                    + (foldable && unit.histCount > HIST_HEAVY ? ' heavy' : '')} data-fl-hist={head ? unit.key : undefined}>
      {head && foldable ? (
        <button type="button" className="fl-seghead fl-histhead" data-fl-histhead={unit.key}
                onClick={(e) => { press(e); vm.toggle('hist', unit.key); }}>
          <span className="fl-segword">已工作</span>
          <span className="fl-segdetail">{durationText(elapsedMs(unit, 0))}</span>
          <Icon n="chevD" />
        </button>
      ) : null}
      <div className="fl-histbody">
        <div className="fl-histin">{ever.current ? items.map((it) => <TurnItem key={it.key} it={it} unit={unit} />) : null}</div>
      </div>
    </div>
  );
}

/** 回合里按顺序该有的每一条。条目的类型逐个点名，不设兜底的那一支。 */
export function TurnItem({ it, unit, isLast }) {
  if (it.type === 'work') return <WorkSeg seg={it} unit={unit} />;
  if (it.type === 'text') {
    // 流出中的正文也画、逐字在长（用户拍板「还是参考zcode逐字打出」：整块出来要干等）：按块稳定的做法见 items.jsx
    return <TextRow item={it} unit={unit} isLast={isLast} />;
  }
  if (it.type === 'user') return <UserBubble row={it.row} />;
  // 回合中的插话：留在发出的位置上单独一行
  if (it.type === 'steer') return <SteerRow row={it.row} />;
  if (it.type === 'agent') return <AgentRow item={it} />;
  if (it.type === 'todo') return <TodoRow item={it} />;
  // 没归到三类里的工具：单独成行，与过程段里的工具行同款
  if (it.type === 'tool') return <ToolRow item={it} unit={unit} />;
  // 段里只有一条思考时不套汇总头，它自己就是一行
  if (it.type === 'think') return <ThinkRow item={it} unit={unit} />;
  if (it.type === 'mark') return <MarkRow row={it.row} />;
  return null;
}
