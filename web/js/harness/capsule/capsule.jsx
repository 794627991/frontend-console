// 会话动态胶囊：消息流右上角的那颗——状态词、子代理或后台命令的摘要、上下文百分比；右侧分屏的唯一开关。
// 样子每次向宿主要（on.capsuleView：面板把数凑齐、交回视图模型，见 capsule/model.js），这里只管画、只管什么时候重要：
//   · 仓库里盯着的几个字段变了（忙闲、会话、圆环上的数、分屏开合与激活页）；
//   · 仓库里的 capsuleRev 变了——宿主各处原先直接重画胶囊的地方，现在改成记一拍（子代理档案变了、压缩开始与结束都走它）；
//   · 子代理或后台命令在跑的时候每秒一拍（摘要轮换、溢出滚动、后台命令的已运行时长；时钟只在那时候起，走 core/timers.js）。
// 胶囊不画耗时（用户令「这个时间已经不准了，不行去掉吧……胶囊只显示基础状态即可，计时不要了」）。
// 点击经 on.capsuleClick 交回宿主。挂在模板留的槽里（[data-hg-capslot]）；类名与 data-hg-* 不随画法变。
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { interval } from '../../core/timers.js';
import { useUi } from '../useui.js';

const CAPS_TITLE = '会话动态：点开分屏（动态/目录/打开文件）/ 动态页激活时再点收起（子代理运行中点按直达实况）';

export function Capsule({ store, on }) {
  const busy = useUi(store, 'busy'), alive = useUi(store, 'alive'), sid = useUi(store, 'sid'), sessions = useUi(store, 'sessions');
  const ctxRing = useUi(store, 'ctxRing'), compactBase = useUi(store, 'compactBase');
  const subOpen = useUi(store, 'subOpen'), subActive = useUi(store, 'subActive');
  const rev = useUi(store, 'capsuleRev');
  const [now, setNow] = useState(() => Date.now());
  const view = useMemo(() => on.capsuleView(now), [on, now, rev, busy, alive, sid, sessions, ctxRing, compactBase, subOpen, subActive]);
  useEffect(() => {
    if (!view.ticking) return undefined;
    const id = interval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [view.ticking]);
  // 摘要比胶囊宽时往返滚动：每一拍按时刻算一个位置写进去，并挂上滚动态的类（去省略号）。量与写都在提交之后、画到屏幕之前
  const agEl = useRef(null);
  const [scrolling, setScrolling] = useState(false);
  useLayoutEffect(() => {
    const el = agEl.current;
    if (!el) return;
    const max = el.scrollWidth - el.clientWidth;
    if (max > 2) {
      const ph = Math.floor((now / 40) % (max * 2));
      el.scrollLeft = ph <= max ? ph : max * 2 - ph;
    } else el.scrollLeft = 0;
    setScrolling(max > 2);
  }, [view.ag.text, now]);
  const cls = 'hg-dyn-capsule' + (view.run ? ' run' : '') + (view.open ? ' open' : '') + (view.attn ? ' attn' : '');
  return (
    <button type="button" className={cls} data-hg-dyncaps title={CAPS_TITLE} onClick={() => on.capsuleClick()}>
      <span className="hg-caps-dot"></span>
      <span className="hg-caps-st" data-hg-caps-st>{view.state}</span>
      <span className={'hg-caps-ag' + (scrolling ? ' scroll' : '')} data-hg-caps-ag title={view.ag.title} ref={agEl}>{view.ag.text}</span>
      <span className={'hg-caps-ctx' + (view.ctx.warn ? ' warn' : '')} data-hg-caps-ctx>{view.ctx.text}</span>
    </button>
  );
}
