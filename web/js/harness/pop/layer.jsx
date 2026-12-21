// 弹层的壳：开了哪一种（pop）、贴着哪个节点开（popAnchor）从界面状态里取；内容交给对应的内容组件，点选经 on 交回宿主。
//
// 位置在提交之后量（useLayoutEffect）：先量弹层自己的宽，再按锚点算 left / bottom 写回这一帧的样式——量与写都在浏览器
// 上色之前，不会先闪在左下角。内容后到改了宽、窗口缩放改了参照盒，都要重量（ResizeObserver，随弹层卸掉而断开）。
// 点弹层与会开弹层的按钮之外的地方关掉：哪些算「之外」由宿主判（on.popKeep），监听挂在 document 上、只在开着的那段时间在。
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useUi } from '../useui.js';
import { McpPop } from './mcp.js';
import { ModelPop } from './model.js';
import { PermPop } from './perm.js';
import { ProjPop } from './proj.js';
import { SkillPop } from './skill.js';
import { SlashPop } from './slash.js';
import { ThinkPop } from './think.js';
import { popPos } from './pos.js';

const CONTENT = { perm: PermPop, think: ThinkPop, model: ModelPop, skill: SkillPop, mcp: McpPop, proj: ProjPop, slash: SlashPop };

const samePos = (a, b) => !!a && !!b && a.left === b.left && a.bottom === b.bottom && a.width === b.width;

/** 量此刻的位置。参照盒是弹层的 offsetParent（.hg-card-wrap）；锚点还在页面上才量它的矩形。 */
function placePop(el, anchor, kind) {
  const box = el.offsetParent;
  if (!box) return null;
  const stack = kind === 'slash' && anchor ? anchor.parentElement : null;
  return popPos(kind, box.getBoundingClientRect(),
    anchor && anchor.isConnected ? anchor.getBoundingClientRect() : null,
    stack ? stack.getBoundingClientRect() : null, el.offsetWidth, { w: window.innerWidth });
}

export function PopLayer({ store, on }) {
  const pop = useUi(store, 'pop');
  const anchor = useUi(store, 'popAnchor');
  const ref = useRef(null);
  const [pos, setPos] = useState(null);
  const Content = pop ? CONTENT[pop] : null;
  const kind = Content ? pop : null;
  useLayoutEffect(() => {
    const el = ref.current;
    if (!kind || !el) return undefined;
    const place = () => setPos((prev) => {
      const next = placePop(el, anchor, kind);
      return samePos(prev, next) ? prev : next;
    });
    place();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(place);
    ro.observe(el);
    if (el.offsetParent) ro.observe(el.offsetParent);
    return () => ro.disconnect();
  }, [kind, anchor]);
  useEffect(() => {
    if (!kind) return undefined;
    const outside = (e) => { if (!on.popKeep(e.target)) on.popClose(); };
    document.addEventListener('click', outside);
    return () => document.removeEventListener('click', outside);
  }, [kind, on]);
  if (!Content) return null;
  const style = pos ? { left: pos.left + 'px', bottom: pos.bottom + 'px' } : undefined;
  return (
    <div className={'hg-pop ' + kind} ref={ref}
      style={pos && pos.width ? Object.assign({}, style, { width: pos.width + 'px' }) : style}>
      <Content store={store} on={on} />
    </div>
  );
}
