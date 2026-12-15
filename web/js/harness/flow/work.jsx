// 会话流里的过程：工作段（折叠头一行，摊开才装里面的条目）、思考行、工具行与查阅统计组。DOM 是投影的纯函数：
// 开合从视图记忆读（每个组件自己订阅，开合一变只有它们重画），点击写回视图记忆；详情体点开才建。
// 摊开过的段收起后里面的内容留着（到这一行滚出视口卸载为止）：收起的动画要有内容可收。
// 正在流出的思考一秒几十拍：只有「自己正在流出」的那几行订逐字的拍数、每拍重画，段里其余的条目不动。
import { memo, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { raf } from '../../core/raf.js';
import { timeout } from '../../core/timers.js';
import { _hCfg, _hToolIcon } from '../base.js';
import { diffHtmlFor } from './diff.js';
import { HEAVY_CHARS, icoSvg } from './kit.js';
import { askAnswers, isAskTool, quietKey, quietSummary, segLive, summaryIcon, toolBrief, workSummary } from './toolmeta.js';
import { durationText, rowElapsedMs, sameLineGrew, thinkDuration, thinkLine, thinkWord, toolStatusText } from './text.js';
import { FlowCtx, Icon, MarkRow, STILL, useNow, usePress, useSource } from './bits.js';
import { segOpen, toolOpen } from './viewmem.js';

const ROLL_MS = 300;          // 摘要换行的滚动时长
const STICK_PX = 24;          // 展开的正文离底部不到这么多像素，算「停在底部」
const OUT_MAX = 8000;         // 工具输出在详情体里最多显示这么多字符
const clip = (s, n) => {
  const t = String(s || '');
  return t.length > n ? t.slice(0, n) + '…' : t;
};
const txt = (v) => String(v || '');
const runningRow = (row) => row.status === 'running' || row.status === 'streaming_input';

/** 摘要视口此刻显示什么：给出中的思考的最后一个非空行。 */
export function ThinkSummary({ line, signal, still }) {
  const ref = useRef(null);
  // 换行的滚动：旧的一行向上出去、新的一行从下面进来。上一行刚滚完不到一个动画的工夫又换行、系统设了「减少动画」、
  // 或者只是同一行接着长（见 text.js 的 sameLineGrew），就直接换——连着滚等于一直在动画里，哪个字都看不清
  const [roll, setRoll] = useState(null);
  const last = useRef({ line: '', at: -Infinity });
  useEffect(() => {
    if (line === last.current.line) return undefined;
    const prev = last.current;
    const at = performance.now();
    last.current = { line, at };
    const animated = prev.line !== '' && !still && at - prev.at >= ROLL_MS && !sameLineGrew(prev.line, line);
    setRoll(animated ? { old: prev.line, enter: false } : null);
    if (!animated) return undefined;
    const id = timeout(() => setRoll(null), ROLL_MS + 50, signal);
    return () => clearTimeout(id);
  }, [line]);
  useLayoutEffect(() => {
    if (!roll) return;
    raf(() => setRoll((r) => (r ? { old: r.old, enter: true } : r)), signal);
  }, [roll && roll.old]);
  // 量尺寸要等这一拍的文字排进去：每一拍都推到末尾，比视口长了两端渐隐
  useLayoutEffect(() => {
    const view = ref.current;
    if (!view) return;
    raf(() => {
      if (!view.isConnected) return;
      view.scrollLeft = view.scrollWidth;
      view.classList.toggle('over', view.scrollWidth > view.clientWidth + 1);
    }, signal);
  }, [line, roll]);
  if (!line) return null;
  return (
    <>
      {roll ? <span className="fl-thsum out">{roll.old}</span> : null}
      <span className={roll ? (roll.enter ? 'fl-thsum in' : 'fl-thsum in0') : 'fl-thsum'}>{line}</span>
    </>
  );
}

/** 思考行：默认收起；头里写「正在思考」或「思考 + 持续了多久」。
 *  摘要那一行只在**收起且正在流出**时有：展开之后正文就在下面，头里再挂一截截断的半句，
 *  看着像「已经展开了却没显示全」（用户实测「已经展开了，不应该显示了吧？zcode 是不显示的」）。
 *  想完了也不显示——定稿只留类别词与时长。 */
export const ThinkRow = memo(function ThinkRow({ item, unit }) {
  const { vm, model, signal, still } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const open = vm.mem.think.has(item.row.rowId);
  // 被停的回合里流到一半的思考不再写「正在思考」：回合都停了，这一行不会再有定稿帧，行上的流出记号却还在
  const on = item.streaming === true && !!(unit && unit.running);
  // 正在流出才跟着逐字的拍数走；想完了就不订了
  useSource(on ? model.live : STILL);
  const line = on && !open ? thinkLine(item.row.text) : '';
  return (
    <div className={open ? 'fl-think open' : 'fl-think'} data-row={item.key}>
      <button type="button" className="fl-thead" data-fl-think={item.key}
              onClick={(e) => { press(e); vm.flip('think', item.row.rowId); }}>
        <Icon n="brain" />
        <span className={on ? 'fl-thword fl-flow' : 'fl-thword'}>{thinkWord(on)}</span>
        <span className="fl-thdur" hidden={on}>{on ? '' : thinkDuration(item.ms)}</span>
        {line ? (
          <span className="fl-thview">
            <ThinkSummary line={line} signal={signal} still={still} />
          </span>
        ) : null}
        <Icon n="chevD" />
      </button>
      <ThinkBody open={open} text={txt(item.row.text)} />
    </div>
  );
});

/** 展开的正文跟着流出走：原本停在底部的继续贴底，往上翻着看的不拽回底部。正文始终是一个文本节点。
 *  先按上一拍记下的「贴没贴底」校正，再记下这一拍校正后的——写完立刻量，新到的字会被当成离了底。 */
function ThinkBody({ open, text }) {
  const ref = useRef(null);
  const stick = useRef(true);
  const atBottom = () => {
    const el = ref.current;
    return el.scrollHeight - el.scrollTop - el.clientHeight < STICK_PX;
  };
  useLayoutEffect(() => {
    const el = ref.current;
    if (el.hidden) return;
    if (stick.current) el.scrollTop = el.scrollHeight;
    stick.current = atBottom();
  });
  return (
    <div className="fl-thbody" ref={ref} hidden={!open}
         onScroll={() => { stick.current = atBottom(); }}>{open ? text : null}</div>
  );
}

// 段头此刻写什么（照 ZCode：进行中与做完了都是一行，用户拍板「无论是正在进行态，还是定格态，都是一样」）：
// 进行中跟最新的一条走——正在思考 + 此刻想到的那一行、正在执行 + 命令（模型写过描述的写描述）；做完了是这一段的汇总
function headState(seg, unit) {
  const live = unit.running ? segLive(seg) : null;
  if (live && live.kind === 'think') {
    return { kind: 'think', icon: icoSvg('brain'), word: thinkWord(true), flow: true, line: thinkLine(live.item.row.text) };
  }
  if (live) {
    const b = toolBrief(live.item.row);
    return { kind: 'tool', icon: _hToolIcon(live.item.row.tool), word: b.word, flow: false, text: b.text || '', title: b.title || '',
      plain: !!b.plain };
  }
  return { kind: 'sum', icon: icoSvg(summaryIcon(seg)), word: workSummary(seg, unit), flow: false };
}

function segChars(seg) {
  let n = 0;
  for (const r of seg.rows) n += (r.text || '').length + (r.output || '').length + (r.summary || '').length;
  return n;
}

/** 工作段：折叠头 + 摊开的条目。段收着、里面又有正在流出的思考时，头上的摘要跟着每一拍走。 */
export const WorkSeg = memo(function WorkSeg({ seg, unit }) {
  const { vm, model, signal, still } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const open = segOpen(vm.mem, seg);
  // 摊开的时候头不带摘要（段里思考行自己的头上有），不用跟着逐字重画
  useSource(!open && seg.items.some((it) => it.type === 'think' && it.streaming) ? model.live : STILL);
  const h = headState(seg, unit);
  return (
    <div className={'fl-seg' + (open ? '' : ' closed') + (segChars(seg) > HEAVY_CHARS ? ' heavy' : '')} data-seg={seg.key}>
      <button type="button" className="fl-seghead" data-fl-seg={seg.key} onClick={(e) => { press(e); vm.toggle('open', seg.key); }}>
        <i dangerouslySetInnerHTML={{ __html: h.icon }} />
        <span className={h.flow ? 'fl-segword fl-flow' : 'fl-segword'}>{h.word}</span>
        {h.kind === 'think' ? (
          <span className="fl-segdetail fl-thview" hidden={!h.line}>
            {h.line ? <ThinkSummary line={h.line} signal={signal} still={still} /> : null}
          </span>
        ) : h.kind === 'tool' ? (
          // 写的是命令、路径用等宽小字；模型给这条命令写过描述时写的是描述——普通文字的样式（同工具行）
          <span className={'fl-segdetail ' + (h.plain ? 'fl-ttitle' : 'fl-ttext')} hidden={!h.text} title={h.title || undefined}>{h.text}</span>
        ) : (
          <span className="fl-segdetail" hidden />
        )}
        <Icon n="chevD" />
      </button>
      <SegBody open={open} seg={seg} unit={unit} />
    </div>
  );
});

// 摊开才装里面的条目；摊开过之后收起也留着（收起的动画要有内容可收），滚出视口整行卸载才没了
function SegBody({ open, seg, unit }) {
  const ever = useRef(open);
  if (open) ever.current = true;
  return (
    <div className="fl-segbody">
      <div className="fl-segin">
        {ever.current ? seg.items.map((it) => <WorkItem key={it.key} it={it} unit={unit} />) : null}
      </div>
    </div>
  );
}

/** 段里的一条：思考、工具行、查阅统计组、标记。类型逐个点名。 */
export function WorkItem({ it, unit }) {
  if (it.type === 'think') return <ThinkRow item={it} unit={unit} />;
  if (it.type === 'group') return <GroupRow item={it} unit={unit} />;
  if (it.type === 'tool') return <ToolRow item={it} unit={unit} />;
  if (it.type === 'mark') return <MarkRow row={it.row} />;
  return null;
}

/** 查阅统计组：一行汇总，展开是去重后的各行（同一个目标读了两遍只算一条）。 */
export const GroupRow = memo(function GroupRow({ item, unit }) {
  const { vm } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const open = vm.mem.groups.has(item.key);
  const running = item.rows.some((x) => runningRow(x.row));
  const uniq = [];
  const seen = new Set();
  for (const x of item.rows) {
    const k = quietKey(x.row.tool, x.row.input);
    if (!seen.has(k)) { seen.add(k); uniq.push(x); }
  }
  return (
    <div className="fl-qgroup" data-row={item.key}>
      <button type="button" className="fl-trow" data-fl-group={item.key} onClick={(e) => { press(e); vm.flip('groups', item.key); }}>
        <Icon n="search" />
        <span className="fl-tname">查阅</span>
        <span className="fl-ttext">{quietSummary(item.rows)}</span>
        {running ? <span className="fl-tstate fl-flow">执行中</span> : null}
        <Icon n="chevD" />
      </button>
      {open ? <div className="fl-qbody">{uniq.map((x) => <ToolRow key={x.key} item={x} unit={unit} />)}</div> : null}
    </div>
  );
});

/** 工具行：一行摘要，点开是详情体。在跑的那一行行尾的状态词带耗时（每秒跟一走），入参还在逐字到达时
 *  行上的命令也跟着写全。 */
export const ToolRow = memo(function ToolRow({ item, unit }) {
  const { vm, model, signal } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const row = item.row;
  const name = row.tool || '';
  const cfg = _hCfg(name);
  const running = runningRow(row);
  const fail = row.status === 'error';
  const now = useNow(running, signal);
  useSource(running ? model.live : STILL);
  const open = toolOpen(vm.mem, row.rowId);
  const b = toolBrief(row);
  const state = toolStatusText(row, item.sub) + (running ? ' · ' + durationText(rowElapsedMs(row, now)) : '');
  // 运行中由类别词的扫光表达，图标保持静态（照 ZCode：流式期间工具行多，一直转的图标长期占渲染资源）
  return (
    <div className={'fl-tool' + (running ? ' run' : '') + (fail ? ' fail' : '')} data-row={item.key}>
      <button type="button" className="fl-trow" data-fl-tool={item.key} onClick={(e) => { press(e); vm.toggle('tools', row.rowId); }}>
        <i dangerouslySetInnerHTML={{ __html: _hToolIcon(name) }} />
        <span className={running ? 'fl-tname fl-flow' : 'fl-tname'}>{b.word}</span>
        {b.source ? <span className="fl-tsrc">{b.source}</span> : null}
        {b.text ? (
          // 路径、命令用等宽小字；提问的「N 个问题」与 MCP 工具的标题是普通文字，与类别词同字号同字体
          // （照 ZCode），标题太长省略
          <span className={b.plain ? (b.clip ? 'fl-ttitle' : 'fl-tsub') : 'fl-ttext'} title={b.title || undefined}>{b.text}</span>
        ) : null}
        {b.stat && (b.stat.add || b.stat.del) ? (
          <span className="fl-stat"><i className="add">+{b.stat.add}</i><i className="del">-{b.stat.del}</i></span>
        ) : null}
        {state ? (
          // 行尾的状态词贴着前面的内容（不甩到最右），只写还在跑的和出了事的
          <span className="fl-tstate" title={fail ? clip(row.output, 400) : undefined}>{state}</span>
        ) : null}
      </button>
      {open ? <div className={cfg.kind === 'diff' ? 'fl-tbody diff' : 'fl-tbody'}><ToolDetail row={row} cfg={cfg} /></div> : null}
    </div>
  );
});

/** 工具行的详情体：按工具类别出命令、改动、清单、题目与回答，或入参与输出。外壳（上一层的 fl-tbody）不随内容
 *  换，阅读位置留得住。 */
function ToolDetail({ row, cfg }) {
  const inp = row.input || {};
  const out = txt(row.output);
  const outCls = 'fl-tout' + (row.status === 'error' ? ' err' : '');
  if (isAskTool(row.tool || '')) return <AskDetail row={row} />;
  if (cfg.kind === 'bash') {
    return (
      <>
        <pre className="fl-tout">{txt(cfg.get(inp))}</pre>
        {out ? <pre className={outCls}>{clip(out, OUT_MAX)}</pre> : null}
      </>
    );
  }
  if (cfg.kind === 'diff') return <div className="h-diff" dangerouslySetInnerHTML={{ __html: diffHtmlFor(row) }} />;
  const v = cfg.get ? cfg.get(inp) : '';
  return (
    <>
      {v && typeof v === 'object' ? <pre className="fl-tin">{JSON.stringify(v, null, 2)}</pre> : null}
      {v && typeof v !== 'object' ? <pre className="fl-tin">{String(v)}</pre> : null}
      {out ? <pre className={outCls}>{clip(out, OUT_MAX)}</pre> : null}
    </>
  );
}

/** 提问的展开体（照 ZCode）：每个问题一段——问题是正文色，答案是次要色。当时给过的选项不列：提问卡片在
 *  输入区上方，这里只是记录。 */
function AskDetail({ row }) {
  const a = askAnswers(row);
  return (
    <>
      {a.list.map((x, i) => (
        <div className="fl-ask-q" key={i}>
          <p className="fl-ask-qtext">{txt(x.q)}</p>
          <p className="fl-ask-ans">{x.a ? txt(x.a) : '未提供回答'}</p>
        </div>
      ))}
      {/* 超时、出错时后端给模型的那段话：看得出来当时为什么没有答案 */}
      {a.raw ? <pre className="fl-tout">{clip(a.raw, OUT_MAX)}</pre> : null}
    </>
  );
}
