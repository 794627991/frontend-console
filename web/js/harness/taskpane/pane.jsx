// 任务管理面板（分屏伪 tab __team__ 的内容）：顶上一行两个入口（新增子代理 / 子代理设置），下面三栏——子智能体、
// 待办任务、后台任务（DSH 式的只读分栏；用户令「任务管理这个伪 tab 一定做成 DSH 的样子」）。
//
// 子智能体与后台任务两栏，运行中的行尾各有一颗「停止」（用户令「后台任务或者子代理都要有专门的停止，让用户能够按需
// 停下来」）：只有停得了的行才画（后端登记表里有停止凭据的那些），点了交给宿主去发停止命令；停成什么样由基座随后
// 推来的终态事件画，面板这边不动行。
//
// 子智能体与后台任务的样子每拍向宿主要（on.agentsView：面板把档案与在飞的后台命令凑齐、交给 taskpane/model.js 的
// 纯函数算）：仓库里的 capsuleRev 变了（宿主各处记的那一拍）、会话列表换了或者本页被切为激活时重算；有在跑的才起
// 每秒一拍（core/timers.js 的 interval，卸载即停；分屏收着或页面藏着时不走）。待办任务的数据与面板的开合在界面状态
// 仓库里（taskTodos / taskUi，taskpanel.js 写）。
//
// 后端来的文字（描述、待办内容、命令）一律当文本节点画；图标只用图标库的 SVG 串，原样放进 <i> 槽（同 flow/bits.jsx，
// 不把 SVG 拆成 JSX）。分区隔离：视图模型与画各包一层 try/catch，出错画占位，不把根带倒。类名与 data-hg-* 不随画法变。
import { useEffect, useMemo, useState } from 'react';
import { interval } from '../../core/timers.js';
import { ICO16 } from '../../core/icons.js';
import { useUi } from '../useui.js';
import { foldView, todoMeta, todoRows } from './model.js';

const Icon = ({ n }) => <i className="hg-task-ico" dangerouslySetInnerHTML={{ __html: ICO16[n] || '' }} />;
const UI_CLOSED = { subMore: false, todoMore: false, open: '' };

function errBox(msg) {
  return <div className="hg-task-err" data-hg-task-err>{'[hg-task] 面板渲染异常 ' + msg}</div>;
}

// 行组件都是普通函数，由 renderBody 直接调用（不是 JSX 子组件）——throw 才接得住；不许用 hook
function SubRow({ r, on, k }) {
  const dot = r.st === 'run' ? 'run' : (r.st === 'err' ? 'fail' : (r.st === 'stop' ? 'stop' : 'done'));
  return (
    <div key={k} className={'hg-task-srow ' + r.st} data-hg-task-sub={r.tid} data-hg-task-rpl={r.rpl ? '1' : undefined}>
      <button type="button" className="hg-task-hit" title={r.title}
        aria-label={'打开子代理 ' + r.name + (r.sub ? '：' + r.sub : '')}
        onClick={() => on.agentClick(r.tid, r.rpl)}>
        <span className={'hg-task-dot ' + dot} aria-hidden="true" />
        <span className="hg-task-smain">
          <span className="hg-task-l1">
            <span className="hg-task-name">{r.name}</span>
            <span className={'hg-task-state ' + r.st}>{r.state}</span>
          </span>
          {r.sub ? <span className="hg-task-sub">{r.sub}</span> : null}
        </span>
        <span className="hg-task-arrow" aria-hidden="true">›</span>
      </button>
      {r.canStop ? (
        <button type="button" className="hg-task-stop" data-hg-task-stop={r.tid}
          aria-label={'停止子代理 ' + r.name}
          onClick={(e) => { e.stopPropagation(); on.stopAgent(r.tid); }}>停止</button>
      ) : null}
    </div>
  );
}

function TodoRow({ t, open, on }) {
  return (
    <div key={t.key} className={'hg-task-todo ' + t.status + (open ? ' open' : '')} data-hg-task-todo={t.position}>
      <button type="button" className="hg-task-trow" aria-expanded={open ? 'true' : 'false'}
        onClick={() => on.openTodo(t.content)}>
        <span className={'hg-task-dot ' + t.dot} role="img" aria-label={t.label} />
        <span className={'hg-task-tsubj' + (t.done ? ' done' : '')}>{t.content}</span>
        {t.pri ? <span className={'hg-task-prio ' + t.priKey}>{t.pri}</span> : null}
        <span className="hg-task-chev" aria-hidden="true">›</span>
      </button>
      {open ? (
        <div className="hg-task-tdetail">
          {t.content ? <p className="hg-task-tfull">{t.content}</p> : null}
          <p>{'优先级：' + t.priText + ' · 状态：' + t.label}</p>
        </div>
      ) : null}
    </div>
  );
}

function JobRow({ j, k, on }) {
  return (
    <div key={k} className="hg-task-job" data-hg-task-job={k} title={j.title}>
      <span className="hg-task-dot run" aria-hidden="true" />
      <span className="hg-task-jobcmd">{j.text}</span>
      {j.dur ? <span className="hg-task-jobmeta">{'已运行 ' + j.dur}</span> : null}
      {j.canStop ? (
        <button type="button" className="hg-task-stop" data-hg-task-stop={j.tid}
          aria-label="停止后台命令"
          onClick={() => on.stopBash(j.tid)}>停止</button>
      ) : null}
    </div>
  );
}

function renderBody(view, todos, ui, on) {
  const sub = foldView(view.rows.length, ui.subMore);
  // 待办的三种没有清单：还没取到（读取中）、这一趟没取到而手里一份都没有（读取失败）、真的没有（暂无）
  const list = (todos && Array.isArray(todos.items)) ? todos.items : null;
  const todoList = list ? todoRows(list) : [];
  const todo = foldView(todoList.length, ui.todoMore);
  return (
    <div className="hg-task" data-hg-taskpane>
      <div className="hg-task-head">
        <button type="button" className="hg-task-add" data-hg-task-add onClick={on.addAgent}>
          <Icon n="plus" />新增子代理
        </button>
        <button type="button" className="hg-task-set" data-hg-task-set onClick={on.agentSettings}>
          <Icon n="gear" />子代理设置
        </button>
      </div>
      <section className="hg-task-sec" aria-label="子智能体" data-hg-task-sec="subs">
        <div className="hg-task-sec-head">
          <span className="hg-task-title">子智能体</span>
          <span className="hg-task-meta" data-hg-task-submeta>{view.meta}</span>
        </div>
        <div data-hg-task-subs>
          {view.rows.length
            ? view.rows.slice(0, sub.shown).map((r) => SubRow({ r, on, k: r.tid }))
            : <div className="hg-task-empty">还没有子智能体</div>}
        </div>
        {sub.foldable ? (
          <button type="button" className="hg-task-more" data-hg-task-submore onClick={() => on.toggle('sub')}>
            {ui.subMore ? '收起' : '显示其余 ' + sub.hide + ' 个'}
          </button>
        ) : null}
      </section>
      <section className="hg-task-sec" aria-label="待办任务" data-hg-task-sec="todos">
        <div className="hg-task-sec-head">
          <span className="hg-task-title">待办任务</span>
          <span className="hg-task-meta" data-hg-task-todometa>{todoMeta(todoList)}</span>
        </div>
        <div data-hg-task-todos>
          {list === null ? (
            todos && todos.err
              ? <div className="hg-task-empty" data-hg-task-todoerr title={todos.err}>待办读取失败</div>
              : <div className="hg-task-empty" data-hg-task-todoload>读取中…</div>
          ) : todoList.length
            ? todoList.slice(0, todo.shown).map((t) => TodoRow({ t, open: ui.open === t.content, on }))
            : <div className="hg-task-empty">暂无待办</div>}
        </div>
        {list && todos.err ? <div className="hg-task-errnote" title={todos.err}>刷新失败，显示的是上一次取到的</div> : null}
        {todo.foldable ? (
          <button type="button" className="hg-task-more" data-hg-task-todomore onClick={() => on.toggle('todo')}>
            {ui.todoMore ? '收起' : '显示其余 ' + todo.hide + ' 个'}
          </button>
        ) : null}
      </section>
      <section className="hg-task-sec" aria-label="后台任务" data-hg-task-sec="jobs">
        <div className="hg-task-sec-head">
          <span className="hg-task-title">后台任务</span>
          {view.jobs.length ? <span className="hg-task-meta" data-hg-task-jobmeta>{view.jobs.length + ' 个在跑'}</span> : null}
        </div>
        <div data-hg-task-jobs>
          {view.jobs.length
            ? view.jobs.map((j) => JobRow({ j, k: j.key, on }))
            : <div className="hg-task-empty">没有在跑的后台任务</div>}
        </div>
      </section>
    </div>
  );
}

export function TaskPane({ store, on }) {
  const rev = useUi(store, 'capsuleRev');
  const active = useUi(store, 'subActive') === on.tid;
  const subOpen = useUi(store, 'subOpen');
  const sessions = useUi(store, 'sessions');
  const todos = useUi(store, 'taskTodos');
  // 仓库里没有这一项时（只带了别的字段的仓库）按全收着算：面板画得出来，不至于因为读 undefined 抛错
  const ui = useUi(store, 'taskUi') || UI_CLOSED;
  const [now, setNow] = useState(() => Date.now());
  const view = useMemo(() => {
    if (!active) return null;
    try { return on.agentsView(now); } catch (e) {
      console.error('[hg-task] 视图模型异常', e);
      return { err: String((e && e.message) || e), rows: [], meta: '', jobs: [], ticking: false };
    }
  }, [on, active, now, rev, sessions]);
  useEffect(() => { if (active && subOpen) setNow(Date.now()); }, [active, subOpen]);
  const ticking = !!(view && view.ticking);
  useEffect(() => {
    if (!active || !ticking || !subOpen) return undefined;
    const id = interval(() => { if (typeof document === 'undefined' || !document.hidden) setNow(Date.now()); }, 1000);
    return () => clearInterval(id);
  }, [active, ticking, subOpen]);
  if (!view) return null;
  if (view.err) return errBox(view.err);
  try {
    return renderBody(view, todos, ui, on);
  } catch (e) {
    console.error('[hg-task] 面板渲染异常', e);
    return errBox(String((e && e.message) || e));
  }
}
