// 任务管理面板：头（负责人、成员概况、编队与团队开关）、成员树、共享任务板、后台任务、最近动态。数据在 teampane/store.js
// （teamStore：面板数据、筛选、展开；clockStore：每秒走一格的时钟；viewStore：缩放与布局），teampanel.js 的轮询往里写。
// 后端来的值（成员名、任务标题、汇报、活动文本、命令行……源头是模型输出）在这里都按文本节点画，不拼 HTML。
// 拖动平移、缩放、成员树的主干高度是量 DOM 的活，归 teampanel.js：组件把视图与成员树的节点交过去（on.mount），
// 树的内容变了说一声（on.treeChanged）。图标是图标库给的 SVG 串，放在一层里原样放进去（同 composer/foot.jsx）。
// data-* 与类名是样式、单测找节点用的，不随画法变。
import { memo, useCallback, useLayoutEffect, useMemo, useRef } from 'react';
import { interval } from '../../core/timers.js';
import { ICO16 } from '../../core/icons.js';
import { _hDrawerName, _UI } from '../base.js';
import { rosterLabel } from '../teamroster.js';
import { useUi, useUiPart, useUiPick } from '../useui.js';
import { _archTitle, _hms, _logSig, _stamp, _tline, cardView, ctxClass, dayStart, eventLine, filterTasks, fmtClock,
  headText, ownerLabel, reviewMark, taskDetail, taskDot, TEAM_FILTERS } from './model.js';

const SecIco = ({ name }) => <span className="hg-team-sec-ico" dangerouslySetInnerHTML={{ __html: ICO16[name] || '' }} />;

// 还没有数据、或那一块是空的时候各组件拿到的空值：模块级同一个引用，memo 才认得「没变」
const NONE = [], NO_WHO = {}, NO_BOARD = {};

/** 面板挂着时钟就走：挂上时对一次时刻、之后每秒写一次；卸了就停。定时器在提交之后才起（渲染期不碰任何东西）。 */
function usePaneClock(clock) {
  useLayoutEffect(() => {
    const ac = new AbortController();
    clock.set({ now: Date.now() });
    interval(() => clock.set({ now: Date.now() }), 1000, ac.signal);
    return () => ac.abort();
  }, [clock]);
}

/** 「已经干了多久」：盯时钟，每秒改一次文字。 */
function Elapsed({ clock, since }) {
  const now = useUi(clock, 'now');
  return <span className="hg-team-el" data-team-el data-since={since}>{since && now ? fmtClock((now - since) / 1000) : ''}</span>;
}

/** 一张卡：负责人或一个成员——状态、正在做什么、干了多久、上下文用量。点卡片切到它的会话；在干活的成员可以中断。 */
const Card = memo(function Card({ clock, who, v, tag, isLead, on }) {
  const ctxCls = ctxClass(v.pct);
  const name = isLead ? (who.title || '负责人') : who.name;
  const sid = who.sid || '';
  return (
    <div className={'hg-team-card ' + v.state + (isLead ? ' lead' : '')} data-sid={sid}>
      <div className="hg-team-role">
        <span className="hg-team-ico" dangerouslySetInnerHTML={{ __html: ICO16.robot }} />
        <span className="hg-team-tag">{tag}</span>
        <span className="hg-team-name" title={name}>{name}</span>
        {/* 占着编队里某个岗位的成员（席位成员，成员名就是岗位名）：卡片上标出来 */}
        {!isLead && who.post ? <span className="hg-team-seat" title="编队里的岗位成员：成员名就是岗位名">岗位</span> : null}
        {who.model ? <span className="hg-team-model" title={'模型：' + who.model}>{who.model}</span> : null}
        {v.state === 'running' && !isLead ? (
          <button className="hg-team-stop" data-team-stop={sid} data-team-name={who.name || ''} title="中断这个成员"
            onClick={() => on.stop(sid, who.name || '')}>停止</button>
        ) : null}
      </div>
      <button className="hg-team-hit" data-team-open={sid} aria-label="切到这个会话" title="切到这个会话"
        onClick={() => on.open(sid)} />
      <div className="hg-team-title">{v.title || (isLead ? '负责人会话' : '还没有分到任务')}</div>
      <div className={'hg-team-act' + (v.spin ? '' : ' dim')}>
        {v.spin ? <span className="hg-team-spin" /> : null}
        <span className="hg-team-acttxt">{v.act}</span>
        {v.since ? <Elapsed clock={clock} since={v.since} /> : null}
      </div>
      {v.ctx ? (
        <div className={'hg-team-ctx ' + ctxCls}>
          <span className="hg-team-bar"><i style={{ width: v.pct + '%' }} /></span>
          <span className="hg-team-num">{v.ctx}</span>
          {ctxCls === 'danger' ? (
            <span className="hg-team-advice" title="上下文快满了：可以让负责人给它续一个新会话，或让它先压缩">快满</span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
});

/** 成员树：负责人在上，成员按创建先后挂在下面。只盯画树要用的那几块（轮询每拍换整份数据，流水、后台任务变了
 *  这棵树不动）；树的内容没变不重画（每两秒重画会打断悬浮与拖拽）。 */
const Tree = memo(function Tree({ store, clock, view, on }) {
  const scale = useUi(view, 'scale');
  const layout = useUi(view, 'layout');
  const viewRef = useRef(null), treeRef = useRef(null);
  // 节点交过去的时机在提交之后、绘制之前：宿主拿到就挂拖动、量尺寸。on 是宿主给的同一个对象，只在挂载时交一次
  useLayoutEffect(() => { on.mount(viewRef.current, treeRef.current); return () => on.unmount(); }, [on]);
  const lead = useUiPart(store, 'data', 'lead') || NO_WHO;
  const members = useUiPart(store, 'data', 'members') || NONE;
  const board = useUiPart(store, 'data', 'board');
  const tasks = (board && board.tasks) || NONE;
  const arches = useUiPart(store, 'data', 'archetypes') || NONE;
  // 树里有哪些卡变了：宿主据此重算主干、成员多到放不下时缩到放得下
  useLayoutEffect(() => { on.treeChanged(); }, [lead, members]);
  // 卡上显示的东西按「负责人 / 成员名单 / 任务」记：别的块变了不现算，算出来也是新对象，每张卡又得重画
  const leadWho = useMemo(() => Object.assign({}, lead, { name: 'lead' }), [lead]);
  const leadView = useMemo(() => cardView(leadWho, tasks, true, _hDrawerName), [leadWho, tasks]);
  const views = useMemo(() => members.map((m) => cardView(m, tasks, false, _hDrawerName)), [members, tasks]);
  return (
    <div className="hg-team-sec">
      <div className="hg-team-sec-head">
        <SecIco name="robot" />成员
        <span className="hg-team-cnt" data-team-mcount>{members.length ? String(members.length) : ''}</span>
        <span className="hg-team-hint" title="拖拽平移 · Ctrl+滚轮缩放">拖拽平移 · Ctrl+滚轮缩放</span>
        <span className="hg-team-tools">
          <button className="hg-team-tb" data-team="zoom-out" title="缩小" onClick={() => on.zoom(-0.15)}>−</button>
          <span className="hg-team-pct" data-team-pct>{Math.round(scale * 100) + '%'}</span>
          <button className="hg-team-tb" data-team="zoom-in" title="放大" onClick={() => on.zoom(0.15)}>+</button>
          <button className="hg-team-tb" data-team="zoom-reset" title="复位" onClick={on.zoomReset}>⟲</button>
          <button className="hg-team-tool" data-team="layout" title="切换布局：树状图 / 平铺" onClick={on.layout}>
            <span data-team-layout>{layout === 'tree' ? '树状图' : '平铺'}</span>
          </button>
        </span>
      </div>
      <div className="hg-team-view" data-team-view ref={viewRef}>
        <div className={'hg-team-tree' + (layout !== 'tree' ? ' flat' : '')} data-team-tree ref={treeRef}>
          <ul className="hg-team-node">
            <li>
              <Card clock={clock} who={leadWho} v={leadView} tag="负责人" isLead on={on} />
              {members.length ? (
                <ul className="hg-team-kids">
                  {members.map((m, i) => (
                    <li key={m.sid || m.name}>
                      <Card clock={clock} who={m} v={views[i]} tag={_archTitle(arches, m.archetype)} on={on} />
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          </ul>
        </div>
      </div>
    </div>
  );
});

/** 任务板上的一行：点行开合详情。 */
const TaskRow = memo(function TaskRow({ t, all, open, onToggle }) {
  const mark = reviewMark(t);
  const rows = taskDetail(t, all).map((r, i) => (
    <div className={'hg-team-kv' + (r.k === '结论' ? ' result' : '')} key={i}>
      <span className="k">{r.k}{r.by ? ' · ' + (r.by === 'lead' ? '负责人' : r.by) : ''}{r.at ? ' · ' + _hms(r.at) : ''}</span>
      <span className="v">{r.v}</span>
    </div>
  ));
  return (
    <div className={'hg-team-task' + (open ? ' open' : '') + (t.archetype === 'reviewer' ? ' review' : '')} data-tid={t.id}>
      <button className="hg-team-trow" data-team-ttgl={t.id} onClick={() => onToggle(t.id)}>
        <span className={'hg-team-tdot ' + taskDot(t)} />
        <span className="hg-team-tid">{String(t.id).replace(/^task-/, '#')}</span>
        <span className="hg-team-tsubj">{t.subject}</span>
        {mark.text ? <span className={'hg-team-mark ' + mark.cls}>{mark.text}</span> : null}
        <span className={'hg-team-owner' + (t.owner ? '' : ' none')}>{ownerLabel(t)}</span>
        <span className="hg-team-chev">▾</span>
      </button>
      <div className="hg-team-tdetail">{rows}
        <div className="hg-team-kv"><span className="k">时间</span><span className="v">{_tline(t)}</span></div>
      </div>
    </div>
  );
});

/** 共享任务板（只读）：筛选、任务行；头上有「几个任务未审核」。 */
const Board = memo(function Board({ store }) {
  const board = useUiPart(store, 'data', 'board') || NO_BOARD;
  const flt = useUi(store, 'flt');
  const open = useUi(store, 'open');
  const all = board.tasks || NONE;
  const rows = useMemo(() => filterTasks(all, flt), [all, flt]);
  const unrev = (board.summary && board.summary.unreviewed) || 0;
  const counts = useMemo(() => TEAM_FILTERS.map(([k]) => (k === 'all' ? all.length : filterTasks(all, k).length)), [all]);
  // 开合这一下不换引用：每次渲染新建一个函数的话，每一行任务都跟着重画
  const toggle = useCallback((id) => store.set((s) => {
    const next = Object.assign({}, s.open);
    if (next[id]) delete next[id]; else next[id] = true;
    return { open: next };
  }), [store]);
  return (
    <div className="hg-team-sec">
      <div className="hg-team-sec-head">
        <SecIco name="clipboard" />共享任务板
        <span className="hg-team-cnt" data-team-tcount>{all.length ? String(all.length) : ''}</span>
        <span className={'hg-team-unrev' + (unrev > 0 ? ' has' : '')} data-team-unrev
          title={unrev ? '这些任务已经完成，但还没有审核任务审过它们（或审核没做完）' : ''}>
          {unrev ? unrev + ' 个任务未审核' : ''}</span>
        <span className="hg-team-sp" />
      </div>
      <div className="hg-team-filters" data-team-filters>
        {TEAM_FILTERS.map(([k, label], i) => {
          const n = counts[i];
          return (
            <button key={k} className={'hg-team-chip' + (k === flt ? ' on' : '')} data-team-flt={k}
              onClick={() => store.set({ flt: k })}>{label}<span className="hg-team-chipn">{n}</span></button>
          );
        })}
      </div>
      <div className="hg-team-tasks" data-team-tasks>
        {!all.length ? (
          <div className="hg-team-empty">还没有任务。让负责人在对话里拆任务、派成员；负责人与成员对任务板的每次改动都会出现在这里。</div>
        ) : !rows.length ? (
          <div className="hg-team-empty">这个筛选下没有任务</div>
        ) : rows.map((t) => <TaskRow key={t.id} t={t} all={all} open={!!open[t.id]} onToggle={toggle} />)}
      </div>
    </div>
  );
});

/** 后台任务：负责人与成员名下在跑的后台命令，带已经跑了多久。 */
const Jobs = memo(function Jobs({ store, clock }) {
  const list = useUiPart(store, 'data', 'bg_shells') || NONE;
  return (
    <div className="hg-team-sec">
      <div className="hg-team-sec-head">
        <SecIco name="terminal" />后台任务
        <span className="hg-team-cnt" data-team-jcount>{list.length ? String(list.length) : ''}</span>
        <span className="hg-team-sp" />
      </div>
      <div className="hg-team-jobs" data-team-jobs>
        {!list.length ? <div className="hg-team-empty">没有在跑的后台命令</div> : list.map((x, i) => {
          const d = String(x.desc || '').replace(/\s+/g, ' ').trim();
          const c = String(x.cmd || '').replace(/\s+/g, ' ').trim();
          const t0 = +(x.t0 || 0) || 0;
          return (
            <div className="hg-team-job" key={(x.member || '') + '#' + i} title={c}>
              <span className="hg-team-jobwho">{x.member || '负责人'}</span>
              <span className="hg-team-jobtxt">{d || c || '（无描述）'}</span>
              {t0 ? <Elapsed clock={clock} since={t0} /> : null}
              <span className="hg-team-jobst">运行中</span>
            </div>
          );
        })}
      </div>
    </div>
  );
});

/** 最近动态（不叫 Log：太通用，回归脚本里 CDP 协议的方法名字符串会跟它撞名）：最新的一条在上。行首的时间带着日子——过了午夜、板没动也要重算一遍（日子进了下面那一行的依赖）。 */
const Activity = memo(function Activity({ store, clock }) {
  const board = useUiPart(store, 'data', 'board') || NO_BOARD;
  // 时钟只盯「今天零点」这一个数：同一天里它不变，秒针走动不让这一块跟着每秒重画
  const today = useUiPick(clock, (s) => dayStart(s.now));
  const evs = board.events || NONE;
  const lines = useMemo(() => evs.slice(-30).reverse().map((e) => ({ at: _stamp(e.at, today), text: eventLine(e) })),
    [evs, _logSig(board.seq, today)]);
  return (
    <div className="hg-team-sec">
      <div className="hg-team-sec-head"><SecIco name="clock" />最近动态<span className="hg-team-sp" /></div>
      <div className="hg-team-log" data-team-log>
        {!evs.length ? <div className="hg-team-empty">还没有动态</div>
          : lines.map((x, i) => (
            <div className="hg-team-ev" key={String(evs.length - i) + ':' + x.at}>
              <span className="hg-team-evat">{x.at}</span>
              <span className="hg-team-evtxt">{x.text}</span>
            </div>
          ))}
      </div>
    </div>
  );
});

/** 整块面板。store / clock / view 是 teampane/store.js 的三个仓库；on 是宿主（teampanel.js）交进来的入口。
 *  头只盯它要画的那几块（负责人、成员、上限、岗位表）；下面的成员树、任务板、后台任务、最近动态各订各的。 */
export function TeamPane({ store, clock, view, on }) {
  const lead = useUiPart(store, 'data', 'lead');
  const members = useUiPart(store, 'data', 'members') || NONE;
  const limits = useUiPart(store, 'data', 'limits');
  const posts = useUiPart(store, 'data', 'posts');
  const has = useUiPick(store, (s) => !!s.data);
  const errAt = useUi(store, 'errAt');
  const errText = useUi(store, 'errText');
  const btn = useUi(_UI, 'teamBtn');
  usePaneClock(clock);
  return (
    <>
      <div className="hg-team-head">
        <span className="hg-team-lead" data-team-lead>{lead ? '负责人「' + (lead.title || '新会话') + '」' : ''}</span>
        <span className={'hg-team-live' + (!has && errAt ? ' err' : '')} data-team-live>
          {has ? headText(members, limits) : (errAt ? '读不到任务板：' + (errText || '后端没响应') : '读取中…')}
        </span>
        {/* 编队按钮对成员也显示（岗位表是全局的，看一眼无妨）；读不到数据时只写「编队」 */}
        <button className="hg-team-switch" data-team-roster
          title="编队：团队有哪些岗位、各用什么方案与模型" onClick={on.roster}>{rosterLabel(has ? posts : null)}</button>
        {btn ? (
          <button className="hg-team-switch" data-team-switch title={btn.tip} onClick={on.switch}>{'团队：' + (btn.off ? '关' : '开')}</button>
        ) : null}
      </div>
      <Tree store={store} clock={clock} view={view} on={on} />
      <Board store={store} />
      <Jobs store={store} clock={clock} />
      <Activity store={store} clock={clock} />
    </>
  );
}
