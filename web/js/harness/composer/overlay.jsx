// 输入框的衬底：与输入框同字体同内边距的镜像层，文字透明，只给「@ 引用过的文件路径」衬一块底色；
// 输入框的文字叠在上面（真正的文字在输入框里）。要画的段由界面状态里的 overlay 给（input-fx.js 的 renderOverlay 算），
// 切成一段段归 composer/model.js 的 overlaySegs。
// 输入框滚动时宿主同步这里的滚动位置：节点经 on.overlayEl 交给宿主，卸掉时交回 null。
import { useEffect, useRef } from 'react';
import { overlaySegs } from './model.js';
import { useUi } from '../useui.js';

// 底色类名：.hg-mention-hl 给文件路径（样式表里原有的），.hg-mention-agent 给 @ 提及的子代理名
const SHADE = { file: 'hg-mention-hl', agent: 'hg-mention-agent' };

export function InputOverlay({ store, on }) {
  const ov = useUi(store, 'overlay');
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    on.overlayEl(el);
    return () => on.overlayEl(null);
  }, [on]);
  return (
    <div className="hg-input-overlay" aria-hidden="true" ref={ref}>
      {ov ? overlaySegs(ov.text, ov.files, ov.agents).map((s, i) => (s.k ? <span key={i} className={SHADE[s.k]}>{s.t}</span> : s.t)) : null}
    </div>
  );
}
