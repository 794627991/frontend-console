// 子代理窗格里的会话流：头上一行写它是谁、此刻什么状态，下面是它自己的时间线——与会话流是同一个组件，行来自展示模型
// （子代理的投影经 subshape 翻成会话流的行形态）。DOM 是投影的纯函数：状态、耗时、模型都从展示模型来。
import { memo, useContext } from 'react';
import { _hgModelName } from '../base.js';
import { FlowCtx, useSource } from './bits.js';
import { faceColor } from './face.js';
import { subStateWord } from './subshape.js';
import { Loading } from './loading.js';
import { Timeline } from './timeline.js';

export function SubFlow() {
  const { model, sub } = useContext(FlowCtx);
  const snap = useSource(model.view);
  const state = snap.state || {};
  if (!snap.hasSnap) return <Loading />;
  return (
    <div className="fl-sub">
      {/* 主区详情（焦点视图，sub.focus）不画头：顶栏面包屑已经写了它是谁、这趟的短题，这里再写一遍是重复
          （用户拍板「这两去掉吧，多余了」）；右分屏的窗格没有面包屑，头是它唯一的身份标识，照画 */}
      {sub && sub.focus ? null : <SubHead state={state} units={snap.units} />}
      {/* 过程一行都没有的时候，宿主按档案给了一句说明 */}
      {state.note ? <div className="fl-subnote">{state.note}</div> : null}
      {snap.units.length ? <Timeline /> : null}
    </div>
  );
}

/** 窗格头：头像、类型、这趟任务的短题；行尾是此刻的状态与实跑的模型。头上不写耗时（用户令「取消头部的时间」）：
 *  干了多久在下面运行指示那一行有自己的计时，头上再写一个只是重复。合成出来的错误行把模型名报成 <synthetic>，
 *  那不是模型，不画。 */
const SubHead = memo(function SubHead({ state, units }) {
  const { sub } = useContext(FlowCtx);
  const last = units[units.length - 1];
  const running = !!(last && last.running);
  const word = subStateWord(state, running);
  const label = sub.label || sub.type || '子代理';
  // 模型名只写模型名本身：读会话库补回来的行上还带着供应方标识（规则在 base.js）
  const raw = _hgModelName(state.model).split('[')[0].trim();
  const model = raw === '<synthetic>' ? '' : raw;
  return (
    <div className={'fl-subhead' + (running ? ' run' : '') + (state.err ? ' fail' : '')}>
      <span className="fl-subava" style={{ background: faceColor(label) }}>{[...label][0].toUpperCase()}</span>
      <span className="fl-subty">{label}</span>
      {sub.desc ? <span className="fl-subdesc" title={sub.desc}>{sub.desc}</span> : null}
      <span className={running ? 'fl-subst fl-flow' : 'fl-subst'}>{word}</span>
      {model ? <span className="fl-submodel">{model}</span> : null}
    </div>
  );
});
