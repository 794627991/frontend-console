// 会话列表侧栏交给 React 画的两块：搜索框、列表（按项目分组，组可折叠）。值取自界面状态仓库（base.js 的 _UI）：
// sessions、当前会话 sid、搜索词 sideKw。点了之后做什么：点会话卡切过去（sessions.js 的 switchTo），重命名 / 删除走
// sidelist.js 的两个动作（确认框、改名框在里面）。折叠记在 localStorage，是列表自己的状态。
// 搜索框的节点由 focusSideSearch 交给外面（/resume 命令要把焦点放进去）。
// data-hg-* 与类名是样式、单测找节点用的，不随画法变。
import { memo, useCallback, useMemo, useRef, useState } from 'react';
import { ICO } from '../../core/icons.js';
import { _harnessRelTime, _HG } from '../base.js';
import { schemeBadge, switchTo } from '../sessions.js';
import { sessionDelete, sessionRename } from '../sidelist.js';
import { useUi } from '../useui.js';
import { closedGrps, setGrpClosed, sideGroups } from './side-model.js';

let searchEl = null;

// 还没有会话时分组函数拿到的空清单：模块级同一个引用
const NONE = [];

/** 把焦点放进侧栏的搜索框（面板没挂着就没有这个节点，什么都不做）。 */
export function focusSideSearch() {
  if (searchEl) searchEl.focus();
}

/** 搜索框：值在界面状态里（sideKw），列表按它筛。 */
export function SideSearch({ store }) {
  const kw = useUi(store, 'sideKw');
  return (
    <input autocomplete="off" className="hg-search" data-hg-search placeholder="搜索会话" spellCheck="false" name="hg_search"
      ref={(el) => { searchEl = el; }} value={kw}
      onChange={(e) => { _HG.sideKw = e.currentTarget.value; }} />
  );
}

/** 列表：按项目分组。搜索逐键只重画可见性变了的那几项——会话列表没换时每一项的属性不变，逐项跳过。 */
export function SideList({ store }) {
  const sessions = useUi(store, 'sessions');
  const ready = useUi(store, 'sessionsReady');
  const cur = useUi(store, 'sid');
  const kw = useUi(store, 'sideKw');
  const [closed, setClosed] = useState(closedGrps);
  // 分组结果与折叠回调的引用都要稳住：每次渲染现算一个新数组、新建一个函数的话，没变的那几组也跟着重画。
  // 清单刷新时每个会话都是新对象，分组结果的复用只在「搜索词改了、清单没换」时生效
  // （刷新按内容沿用会话对象不在侧栏这一层做）
  const seen = useRef(NONE);
  const groups = useMemo(() => sideGroups(sessions, kw, seen.current, cur), [sessions, kw, cur]);
  seen.current = groups;
  const shut = useRef(closed);
  const toggle = useCallback((proj) => {
    const next = new Set(shut.current);
    const close = !next.has(proj);
    if (close) next.add(proj); else next.delete(proj);
    shut.current = next;
    setGrpClosed(proj, close);
    setClosed(next);
  }, []);
  // 后端还没就绪（刚启动那几秒）时列表是空的，这时候不是「没有会话」
  if (!groups.length) return ready
    ? <div className="hg-list-empty">暂无会话</div>
    : <div className="hg-list-empty">正在连接…</div>;
  return (
    <>
      {groups.map(([proj, g]) => (
        <Group key={proj} proj={proj} g={g} closed={closed.has(proj)} cur={cur} onToggle={toggle} />
      ))}
    </>
  );
}

/** 一个项目的组头与其下的会话卡。 */
const Group = memo(function Group({ proj, g, closed, cur, onToggle }) {
  const anyBusy = g.items.some((s) => s.busy);
  // 组里别的会话在等回答：组折叠时也要看得见。当前会话不算——提问卡就在眼前，再挂徽章是噪音
  const anyAsk = g.items.some((s) => s.ask_pending && s.sid !== cur);
  const active = g.items.some((s) => s.sid === cur);
  return (
    <>
      <div className={'hg-grp' + (closed ? ' closed' : '') + (active ? ' active-grp' : '')} data-grp={proj} title={g.cwd}
        onClick={(e) => { e.stopPropagation(); onToggle(proj); }}>
        <span className="hg-grp-chev">▸</span>
        <span className="hg-grp-name">{proj}</span>
        <span className="hg-grp-count">{g.items.length > 1 ? g.items.length : ''}</span>
        {anyBusy ? <span className="hg-item-busy" title="回复中">●</span> : null}
        {anyAsk ? <span className="hg-ask-pend" title="有会话在等你回答">?</span> : null}
        <span className="hg-grp-time">{_harnessRelTime(g.latest)}</span>
      </div>
      {closed ? null : g.items.map((s) => <Item key={s.sid} s={s} active={s.sid === cur} />)}
    </>
  );
});

/** 一个会话卡：点它切过去；悬停（或当前）才露出重命名与删除。 */
const Item = memo(function Item({ s, active }) {
  const badge = schemeBadge(s);
  const pend = !!s.ask_pending && !active;
  const stop = (fn) => (e) => { e.stopPropagation(); fn(); };
  return (
    <div className={'hg-item' + (active ? ' active' : '') + (s.busy ? ' running' : '') + ' grp-child'} data-sid={s.sid}
      title={(s.cwd || '') + ' · ' + (s.title || '')} onClick={() => switchTo(s.sid)}>
      <div className="hg-item-row">
        <span className="hg-item-title">{s.busy ? <span className="hg-item-run" title="回复中" /> : null}{s.title || '新会话'}</span>
        {pend ? <span className="hg-ask-pend" title="该会话在等你回答，点击切换过去">待答</span> : null}
        <span className="hg-item-acts">
          <button className="hg-item-act" data-act="rename" data-sid={s.sid} title="重命名"
            onClick={stop(() => sessionRename(s.sid))} dangerouslySetInnerHTML={{ __html: ICO.pencil }} />
          <button className="hg-item-act del" data-act="del" data-sid={s.sid} title="删除会话"
            onClick={stop(() => sessionDelete(s.sid))}>✕</button>
        </span>
      </div>
      <div className="hg-item-row">
        <span className="hg-item-sub">{s.model || ''}
          {badge ? (
            <span className={'hg-item-scheme' + (badge.near ? ' diff' : '')} title={badge.tip}>
              {badge.near ? ' ⇄' : ' '}{badge.lbl}
            </span>
          ) : null}
        </span>
      </div>
    </div>
  );
});
