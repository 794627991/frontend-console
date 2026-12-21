// 右侧分屏的 tab 条：有哪些 tab、每一格的类名 / 图标 / 悬浮说明从界面状态里的 subTabs 取，激活的那个看 subActive；
// 点一格、点格上的 ✕ 经 on 交回会话页。挂在模板留的槽里（[data-hg-subtabs]）；类名与 data-hg-* 不随画法变——
// 冷启动探针点 .hg-sub-tab[data-hg-subtab] 激活窗格，外层这一格必须自己接住点击。
import { useUi } from '../useui.js';

export function SubTabs({ store, on }) {
  const tabs = useUi(store, 'subTabs');
  const active = useUi(store, 'subActive');
  return (
    <>
      {tabs.map((x) => (
        <div key={x.tid} className={x.cls + (x.tid === active ? ' active' : '')}
          data-hg-subtab={x.tid} title={x.tip} role="tab" aria-selected={x.tid === active}
          onClick={() => on.subTabPick(x.tid)}>
          {x.pseudo
            ? <span className="hg-sub-dir-tabico" dangerouslySetInnerHTML={{ __html: x.ico }} />
            : <span className="hg-sub-dot" />}
          {x.label}
          {x.replay ? <span className="hg-sub-rp">回放</span> : null}
          <button type="button" className="hg-sub-x2" data-hg-subclose={x.tid} title={x.xTip}
            onClick={(e) => { e.stopPropagation(); on.subTabClose(x.tid); }}>✕</button>
        </div>
      ))}
    </>
  );
}
