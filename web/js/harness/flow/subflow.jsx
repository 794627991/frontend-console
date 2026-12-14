// 子代理窗格里的会话流：头上一行写它是谁、此刻什么状态，下面是它自己的时间线——与会话流是同一个组件，行来自展示模型
// （子代理的投影经 subshape 翻成会话流的行形态）。DOM 是投影的纯函数：状态、耗时、模型都从展示模型来。
import { memo, useContext } from 'react';
import { FlowCtx, useNow, useSource } from './bits.js';
import { faceColor } from './face.js';
import { durationText } from './text.js';
import { subSpanMs, subStateWord } from './subshape.js';
import { Loading } from './loading.js';
import { Timeline } from './timeline.js';

export function SubFlow() {
  const { model } = useContext(FlowCtx);
  const snap = useSource(model.view);
  const state = snap.state || {};
  if (!snap.hasSnap) return <Loading />;
  return (
    <div className="fl-sub">
      <SubHead state={state} units={snap.units} />
      {/* 过程一行都没有的时候，宿主按档案给了一句说明 */}
      {state.note ? <div className="fl-subnote">{state.note}</div> : null}
      {snap.units.length ? <Timeline /> : null}
    </div>
  );
}

/** 窗格头：头像、类型、这趟任务的短题；行尾是此刻的状态与从起跑到现在的耗时、实跑的模型。 */
const SubHead = memo(function SubHead({ state, units }) {
  const { sub, signal } = useContext(FlowCtx);
  const last = units[units.length - 1];
  const running = !!(last && last.running);
  // 还在跑才跟着时间走：做完了的耗时是定死的，不因为时间重画
  const now = useNow(running, signal);
  const ms = subSpanMs(units, running, now);
  const word = subStateWord(state, running);
  const label = sub.label || sub.type || '子代理';
  const model = String(state.model || '').split('[')[0].trim();
  return (
    <div className={'fl-subhead' + (running ? ' run' : '') + (state.err ? ' fail' : '')}>
      <span className="fl-subava" style={{ background: faceColor(label) }}>{[...label][0].toUpperCase()}</span>
      <span className="fl-subty">{label}</span>
      {sub.desc ? <span className="fl-subdesc" title={sub.desc}>{sub.desc}</span> : null}
      <span className={running ? 'fl-subst fl-flow' : 'fl-subst'}>
        {word}{word && ms ? ' · ' + durationText(ms) : ''}
      </span>
      {model ? <span className="fl-submodel">{model}</span> : null}
    </div>
  );
});
