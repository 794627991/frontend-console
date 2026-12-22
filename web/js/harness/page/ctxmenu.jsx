// 右键消息的迷你菜单（只做「引用此消息」一项）：行组件的事件把菜单数据写进界面状态（_UI.ctxMenu = { x, y, who, text }），
// 这个组件按状态画：fixed 贴鼠标位置、夹在视口里；点外面 / Esc / 窗口缩放关掉。点了「引用此消息」经 on.ctxQuote 写引用条并收起。
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useUi } from '../useui.js';
import { timeout } from '../../core/timers.js';

export function CtxMenu({ store, on }) {
  const m = useUi(store, 'ctxMenu');
  const ref = useRef(null);
  const [pos, setPos] = useState({ x: 0, y: 0 });
  useLayoutEffect(() => {
    if (!m) return;
    let x = m.x, y = m.y;
    const el = ref.current;
    if (el) {
      if (x + el.offsetWidth > window.innerWidth - 8) x = window.innerWidth - el.offsetWidth - 8;
      if (y + el.offsetHeight > window.innerHeight - 8) y = window.innerHeight - el.offsetHeight - 8;
    }
    setPos({ x: Math.max(4, x), y: Math.max(4, y) });
  }, [m]);
  useEffect(() => {
    if (!m) return undefined;
    const close = (ev) => {
      const tgt = ev && ev.target;
      // 目标必须是真节点才判「点在菜单里面」：window（resize 事件）不是 Node，对它调 contains 会抛 TypeError、菜单关不掉
      if (tgt && tgt.nodeType && ref.current && ref.current.contains(tgt)) return;
      on.ctxClose();
    };
    // 拦下这一下：不拦的话同一个 Esc 还会送到输入框，AI 正在回复时就地停生成（用户只是想关菜单）
    const onKey = (ev) => { if (ev.key === 'Escape') { ev.stopPropagation(); on.ctxClose(); } };
    // 0ms 后才挂：当前这一下右键 / mousedown 的传播先走完，免得刚开就被这一击关掉
    const t = timeout(() => {
      document.addEventListener('mousedown', close, true);
      window.addEventListener('resize', close, true);
      document.addEventListener('keydown', onKey, true);
    }, 0);
    return () => {
      clearTimeout(t);
      document.removeEventListener('mousedown', close, true);
      window.removeEventListener('resize', close, true);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [m, on]);
  if (!m) return null;
  return (
    <div className="hg-ctxmenu" ref={ref} style={{ position: 'fixed', left: pos.x + 'px', top: pos.y + 'px' }}>
      <button type="button" className="hg-ctx-item" data-hg-ctx-quote onClick={() => on.ctxQuote()}>❝ 引用此消息</button>
    </div>
  );
}
