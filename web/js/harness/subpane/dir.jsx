// 子智能体目录（分屏伪 tab __dir__ 的内容）：正在运行 / 已结束两组列表，行是按钮（点了开该代理视图）。
// 视图模型在 subpane/model.js（dirRows / dirRowView），宿主（subpane.js 的 _hgDirOn.view）每拍按 now 算好一份；
// 仓库里的 capsuleRev 变或者本页激活时重算；有在运行的行才起每秒一拍（秒表走字，core/timers.js 的 interval，卸载即停；
// 分屏收着或页面藏着时不走）。整页画法包一层 try/catch：出错画占位，不把根带倒。类名与 data-hg-* 不变
//（探针、样式与既有用例按它们找节点）。
import { useEffect, useMemo, useState } from 'react';
import { interval } from '../../core/timers.js';
import { useUi } from '../useui.js';

function errSec(msg) {
  return (
    <section className="hg-dyn-sec" data-hg-sec="dir">
      <div className="hg-dyn-sec-head">[hg-dyn] 分区渲染异常 目录 {msg}</div>
    </section>
  );
}

// DirRow 是普通函数，由 renderBody 直接调用（不是 JSX 子组件）——throw 才接得住；不许用 hook
function DirRow({ r, on, k }) {
  return (
    <button key={k} type="button" className={'hg-sub-dir-row ' + r.st} data-hg-dir={r.tid} data-hg-dir-rpl={r.rpl} title={r.title}
      onClick={() => on.dirClick(r.tid, r.rpl === '1')}>
      <span className="hg-sub-dir-ico">{r.ico}</span>
      <span className="hg-sub-dir-main">
        <span className="hg-sub-dir-t1">
          <span className="hg-sub-dir-title">{r.title}</span>
          <span className="hg-sub-dir-st">{r.state}</span>
        </span>
        {r.sum ? <span className="hg-sub-dir-sum">{r.sum}</span> : null}
      </span>
      {r.time ? <span className="hg-sub-dir-time">{r.time}</span> : null}
    </button>
  );
}

function renderBody(view, on) {
  return (
    <>
      <div className="hg-sub-dir-head">子智能体目录</div>
      <div className="hg-sub-dir-sec">正在运行 · {view.running.length}</div>
      {view.running.length ? view.running.map((r) => DirRow({ r, on, k: r.tid }))
        : <div className="hg-sub-dir-empty">没有正在运行的子智能体</div>}
      <div className="hg-sub-dir-sec">已结束 · {view.endedN}{view.folded ? `（显示前 ${view.max}）` : ''}</div>
      {view.shown.length ? view.shown.map((r) => DirRow({ r, on, k: r.tid }))
        : <div className="hg-sub-dir-empty">还没有已结束的子智能体</div>}
      {view.endedN > view.max ? (
        <button type="button" className="hg-sub-dir-more" data-hg-dir-toggle={view.folded ? 'open' : 'close'}
          onClick={() => on.dirToggle(!view.folded)}>
          {view.folded ? `▼ 展开全部（还有 ${view.endedN - view.max} 个）` : '▲ 收起'}
        </button>
      ) : null}
    </>
  );
}

export function DirPage({ store, on, tid }) {
  const rev = useUi(store, 'capsuleRev');
  const active = useUi(store, 'subActive') === tid;
  const subOpen = useUi(store, 'subOpen');
  const [now, setNow] = useState(() => Date.now());
  const view = useMemo(() => {
    if (!active) return null;
    try { return on.view(now); } catch (e) {
      console.error('[hg-sub-dir] 目录视图模型异常', e);
      return { err: String((e && e.message) || e), ticking: false };
    }
  }, [on, active, now, rev]);
  useEffect(() => { if (active && subOpen) setNow(Date.now()); }, [active, subOpen]);
  const ticking = !!(view && view.ticking);
  useEffect(() => {
    if (!active || !ticking || !subOpen) return undefined;
    const id = interval(() => { if (typeof document === 'undefined' || !document.hidden) setNow(Date.now()); }, 1000);
    return () => clearInterval(id);
  }, [active, ticking, subOpen]);
  if (!view) return null;
  if (view.err) return errSec(view.err);
  try {
    return renderBody(view, on);
  } catch (e) {
    console.error('[hg-sub-dir] 分区渲染异常 目录', e);
    return errSec(String((e && e.message) || e));
  }
}
