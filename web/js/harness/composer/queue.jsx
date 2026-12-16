// 排队条：模型在忙的时候接着输入的话不拦，排进服务端的账本，浮在输入卡上方（不进布局）。值取自界面状态仓库（base.js 的
// _UI：queues 按会话分桶、sid 是当前会话）；点了之后做什么、拖动排序怎么提交、画完怎么量高，都由宿主经 on 交进来
// （sessions.js 的账本函数与 main.js 的入口表）。挂在模板留的槽里（[data-hg-queuebar]）。
// 探针、样式、单测找节点用的 data-hg-* 与类名不随画法变。
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ICO } from '../../core/icons.js';
import { dragable } from '../../core/drag.js';
import { useUi } from '../useui.js';
import { dropTarget, queueKey, queueSig, queueText } from './model.js';

const EMPTY = [];
// 图标是现成的 SVG 串：对象放在模块级，重渲染时不给它新的对象（新的对象 React 会当成变了、把里面重写一遍）
const PENCIL = { __html: ICO.pencil }, TRASH = { __html: ICO.trash };

/** 拖动排序：每个条目的抓手交给公共拖动器。拖动中不改顺序，只记落点（组件按它给目标条目挂类、被拖的那条淡出）；
 *  松手且真的拖动了才提交。落点在拖动的帧回调里现量各条目的矩形——容器里封顶三行、多了在里面滚，量一次不算什么。
 *  抓手里没有可点的东西，照常做指针捕获：鼠标划出窗口也收得到 move 与 up。
 *  拖到一半队列变了不强行打断：按下时记下这一桶的样子，松手时与此刻的对不上（服务端的帧到了、别的入口删了或补了
 *  一条）就不提交——记着的下标已经对不上了（样子怎么算见 model.js 的 queueSig）。被拖的那一条自己没了的时候，抓手
 *  跟着卸载，拖动器收成取消。 */
function useQueueDrag(on, barRef, sigRef) {
  const [drag, setDragState] = useState(null);
  const cur = useRef(null);            // 此刻的拖动状态：帧回调与松手回调里读它，不经 React 的渲染
  const setDrag = useCallback((d) => { cur.current = d; setDragState(d); }, []);
  const bind = useCallback((grip) => dragable(grip, {
    axis: 'y', cursor: 'grabbing',
    start() {
      const bar = barRef.current;
      setDrag({ i: +grip.dataset.i, target: null, after: false, sig: sigRef.current });
    },
    move(e) {
      const bar = barRef.current, d = cur.current;
      if (!bar || !d) return;
      const hit = dropTarget(Array.from(bar.querySelectorAll('.hg-q-item'), (el) => el.getBoundingClientRect()), e.clientY);
      if (hit.target === d.target && hit.after === d.after) return;
      setDrag(Object.assign({}, d, hit));
    },
    end(e, moved, reason) {
      const d = cur.current;
      setDrag(null);
      // 失焦、Esc、指针被取消、捕获丢了都算取消：只有松手才提交
      if (d && moved && reason === 'up' && d.target != null && d.sig === sigRef.current) on.queueReorder(d.i, d.target);
    },
  }), [on, barRef, sigRef]);
  return { drag, bind };
}

function QueueItem({ it, i, bind, onAct, dragging, drop }) {
  const grip = useRef(null);
  useEffect(() => bind(grip.current), [bind]);
  const t = queueText(it);
  return (
    <div className={'hg-q-item' + (dragging ? ' dragging' : '') + (drop ? ' ' + drop : '')} data-i={i} title={it.text || ''}>
      <span className="hg-q-grip" data-i={i} ref={grip} title="拖动排序（按住抓手上下拖）">⠿</span>
      <span className="hg-q-text">{t || '（空）'}</span>
      <button className="hg-q-act" data-qact="now" data-i={i} title="中断当前回复，立即发送这条" onClick={() => onAct('now', i)}>↑ 立即</button>
      <button className="hg-q-act" data-qact="edit" data-i={i} title="放回输入框编辑" onClick={() => onAct('edit', i)}
        dangerouslySetInnerHTML={PENCIL} />
      <button className="hg-q-act" data-qact="del" data-i={i} title="丢弃" onClick={() => onAct('del', i)}
        dangerouslySetInnerHTML={TRASH} />
    </div>
  );
}

/** 排队条：当前会话排着的话，一条一个条目（抓手、文字、立即 / 编辑 / 删除）。没有排队的整条不画。
 *  画完之后交宿主量一次高（on.queuePad）：浮层盖着消息流的尾部，宿主按它补留白、抬「回到最新」钮；条数变了且用户
 *  贴着底才回底（翻阅历史中不打扰）。量高在提交之后同步交出去（不等浏览器画完）：交晚了浮层先盖住最后一条、
 *  下一拍才让出来，闪一下。 */
export function QueueBar({ store, on }) {
  const queues = useUi(store, 'queues');
  const sid = useUi(store, 'sid');
  const list = queues[queueKey(sid)] || EMPTY;
  const barRef = useRef(null);
  const seen = useRef(list.length);
  const sig = useRef(queueSig(list));    // 拖动松手时比对的那一份，每次这一桶换了就跟着换
  const { drag, bind } = useQueueDrag(on, barRef, sig);
  useLayoutEffect(() => {
    const changed = seen.current !== list.length;
    seen.current = list.length;
    sig.current = queueSig(list);
    on.queuePad(barRef.current, changed);
  }, [list, on]);
  if (!list.length) return null;
  return (
    <div className="hg-queue" data-hg-queue ref={barRef}>
      {list.map((it, i) => (
        <QueueItem key={it.id || '#' + i} it={it} i={i} bind={bind} onAct={on.queueAct}
          dragging={!!(drag && drag.i === i)}
          drop={drag && drag.target === i ? (drag.after ? 'drop-after' : 'drop-before') : ''} />
      ))}
    </div>
  );
}
