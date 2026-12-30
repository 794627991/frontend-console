// 会话流的根：订阅读影的展示模型，按状态画「正在加载」「这个会话还没有消息」或时间线。视图切走就卸载。
// 子代理窗格是同一棵树换一个头（见 subflow.jsx）：上下文里带了 sub 就画它。
// 视图一建出来容器里就是「加载中」——上一个会话的内容不留在这里冒充这一个（用户：「切走的那一刻清空消息区，
// 显示『加载中』」）。开合变了之后贴底：点开的过程段把底推远了，粘着底的话要跟上去。
import { useContext, useEffect, useRef } from 'react';
import { FlowCtx, useSource } from './bits.js';
import { Timeline } from './timeline.js';
import { Rail } from './rail.js';
import { SubFlow } from './subflow.js';
import { Loading } from './loading.js';

/** 会话页建视图时给的上下文（FlowCtx 的值）包上 Provider，下面挂整棵会话流。宿主只 render 这一个组件。 */
export function FlowApp({ ctx }) {
  return (
    <FlowCtx.Provider value={ctx}>
      {ctx.sub ? <SubFlow /> : <Conversation />}
      {ctx.hooks.railEl ? <Rail el={ctx.hooks.railEl} /> : null}
    </FlowCtx.Provider>
  );
}

export function Conversation() {
  const { model, vm, hooks } = useContext(FlowCtx);
  const snap = useSource(model.view);
  const opened = useSource(vm.version);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }     // 头一份快照停在哪儿由时间线定
    if (hooks.following()) hooks.scrollBottom(false);
  }, [opened]);
  if (!snap.hasSnap) return <Loading />;
  // 前头还有、手里却一个单元都没有时仓库在往前补页（见 convmodel 的 fillLeading）：这一会儿画「正在加载」。
  // 「这个会话还没有消息」是终态的话，补页还没回来就说它，是在吓人
  if (!snap.units.length) return snap.loading ? <Loading /> : <div className="fl-empty">这个会话还没有消息</div>;
  return <Timeline />;
}
