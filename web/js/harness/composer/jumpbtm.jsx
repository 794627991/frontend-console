// 「回到最新」钮：用户翻上去之后浮在消息流的下沿，点了回到底部。离底超过 350 像素才浮现，贴回底部自己隐去。
// 滚动容器由宿主经属性交进来（flow），点击经 on.toBottom 交回去。挂在模板留的槽里（[data-hg-jumpslot]）。
// 显隐只在滚动事件里量（几个事件合成一帧量一次）：内容长高、用户不动的时候不量——跟着底部走的时候内容长高会贴底，
// 贴底本身会带来一次滚动事件；不跟着的时候离底距离变大、按钮晚到下一次滚动才浮现，与原先一致。
// 样式里按钮的位置带着排队浮层补的那段留白（--hg-qpad），那条耦合见 queuepad.js。
import { useEffect, useState } from 'react';
import { rafSlot } from '../../core/raf.js';

export function JumpBtm({ flow, on }) {
  const [show, setShow] = useState(false);
  useEffect(() => {
    if (!flow) return undefined;
    const slot = rafSlot(() => setShow(flow.scrollHeight - flow.scrollTop - flow.clientHeight > 350));
    const onScroll = () => slot.ask();
    flow.addEventListener('scroll', onScroll, { passive: true });
    return () => { flow.removeEventListener('scroll', onScroll); slot.cancel(); };
  }, [flow]);
  return (
    <button type="button" className={'hg-jumpbtm' + (show ? ' show' : '')} data-hg-jumpbtm
      title="跳到最新消息" aria-label="跳到最新消息" onClick={() => on.toBottom(true)}>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6"
        strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 4v14" /><path d="M5 12l7 7 7-7" />
      </svg>
    </button>
  );
}
