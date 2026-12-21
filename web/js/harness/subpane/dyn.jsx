// 动态页（分屏伪 tab __dyn__ 的内容）：六个分区——会话状态 / 进程 / 后台命令 / 最近工具 / 回合历史 / 当前文件。
// 视图模型在 subpane/model.js（纯函数），每拍向宿主（panel.js 的 _hgDynOn.view）要一份；仓库里的 capsuleRev 变
// （宿主各处调 renderSideStatus 记的那一拍）或者本页被切为激活时重算；有在跑的计时才起每秒一拍（core/timers.js 的
// interval，卸载即停；分屏收着或页面藏着时不走）。分区隔离：数据推导与画各一区一份 try/catch，一区抛异常只画那一区的
// 占位，不饿死后面的区。类名与 data-hg-* 不变。
import { Fragment, useEffect, useMemo, useState } from 'react';
import { interval } from '../../core/timers.js';
import { useUi } from '../useui.js';

function errSec(z, msg) {
  return (
    <section className="hg-dyn-sec" data-hg-sec={z}>
      <div className="hg-dyn-sec-head">[hg-dyn] 分区渲染异常 {z} {msg}</div>
    </section>
  );
}

// 六个分区组件与 ProcRow / ProcGrp 都是普通函数，由 guard 直接调用（不是 JSX 子组件）——throw 才接得住。
// 红线：被 guard 直接调的函数不许用 hook（要用就拆成放在 guard 够不到那一层的独立子组件）。
function ProcRow({ r, onJump, k }) {
  return (
    <button key={k} type="button" className={r.cls} data-hg-todo title={r.title} onClick={onJump}>
      <span className="hg-proc-ico">{r.ico}</span>
      <span className="hg-proc-tt">{r.text}</span>
    </button>
  );
}

function ProcGrp({ which, g, on, onJump, k }) {
  return (
    <Fragment key={k}>
      <button type="button" className="hg-proc-grp" data-hg-proc-tgl={which} onClick={() => on.procToggle(which)}>
        <span className={'h-chev' + (g.open ? ' open' : '')}>‹</span>
        <span className="hg-proc-grp-name">{which === 'done' ? '已完成' : '待处理'} {g.count} 项</span>
      </button>
      {g.open ? g.rows.map((r, i) => ProcRow({ r, onJump, k: which + i })) : null}
    </Fragment>
  );
}

function StatSec({ s }) {
  if (!s) return null;
  if (s.err) return errSec('stat', s.err);
  return (
    <section className={'hg-dyn-sec' + (s.run ? ' run' : '')} data-hg-sec="stat">
      <div className="hg-dyn-strow">
        <span className="hg-dyn-dot"></span>
        <span className="hg-dyn-stlabel" data-hg-d-st>{s.state}</span>
        <b className="hg-dyn-dur" data-hg-d-stt data-t0={s.t0 || undefined}>{s.tt}</b>
      </div>
      <div className="hg-dyn-kv"><span className="k">模型</span><span className="v" data-hg-d-model title={s.modelTitle}>{s.model}</span></div>
      <div className="hg-dyn-kv"><span className="k">思考</span><span className="v" data-hg-d-think>{s.think}</span></div>
      <div className="hg-dyn-kv"><span className="k">权限</span><span className="v" data-hg-d-perm>{s.perm}</span></div>
      <div className="hg-dyn-kv"><span className="k">目录</span><span className="v" data-hg-d-cwd title={s.cwdTitle}>{s.cwd}</span></div>
      <div className={'hg-dyn-kv ctx' + (s.ctxWarn ? ' warn' : '')}><span className="k">上下文</span><span className="v" data-hg-d-ctx>{s.ctxText}</span></div>
    </section>
  );
}

function TodosSec({ t, on }) {
  if (!t) return null;
  if (t.err) return errSec('todos', t.err);
  const onJump = () => { if (t.rowId) on.jumpRow(t.rowId); };
  return (
    <section className="hg-dyn-sec" data-hg-sec="todos" hidden={!t.n}>
      <div className="hg-dyn-sec-head">进程<span className="hg-dyn-pill" data-hg-d-tdone>{t.n ? t.done + '/' + t.n : ''}</span></div>
      <div className="hg-dyn-bar"><i data-hg-d-tbar style={{ width: (t.n ? t.pct : 0) + '%' }} /></div>
      <div className="hg-dyn-todos" data-hg-d-tlist>
        {t.prog.map((r, i) => ProcRow({ r, onJump, k: 'p' + i }))}
        {t.pend.count ? ProcGrp({ which: 'pend', g: t.pend, on, onJump, k: 'pend' }) : null}
        {t.doneGrp.count ? ProcGrp({ which: 'done', g: t.doneGrp, on, onJump, k: 'done' }) : null}
      </div>
    </section>
  );
}

function ShellsSec({ list }) {
  if (!list) return null;
  if (list.err) return errSec('shells', list.err);
  return (
    <section className="hg-dyn-sec" data-hg-sec="shells" hidden={!list.length}>
      <div className="hg-dyn-sec-head">后台命令<span className="hg-dyn-pill" data-hg-d-shn>{list.length}</span></div>
      <div className="hg-dyn-shells" data-hg-d-shlist>
        {list.map((x, i) => (
          <div key={i} className="hg-dyn-sh" title={x.title}>
            <span className="hg-dyn-adot"></span>
            <span className="hg-dyn-shd">{x.text}</span>
            <b className="hg-dyn-el" data-t0={x.t0 || undefined}>{x.dur}</b>
          </div>
        ))}
      </div>
    </section>
  );
}

function ActsSec({ list, on }) {
  if (!list) return null;
  if (list.err) return errSec('acts', list.err);
  return (
    <section className="hg-dyn-sec" data-hg-sec="acts" hidden={!list.length}>
      <div className="hg-dyn-sec-head">最近工具</div>
      <div className="hg-dyn-acts" data-hg-d-acts>
        {list.map((a) => (
          <div key={a.tid} className={'hg-dyn-act ' + a.cls} data-hg-act={a.rowId || undefined} title={a.title}>
            <button type="button" className="hg-dyn-actb" onClick={() => { if (a.rowId) on.jumpRow(a.rowId); }}>
              <span className="hg-dyn-adot"></span>
              <span className="hg-dyn-at">{a.name}</span>
              <span className="hg-dyn-desc">{a.desc}</span>
            </button>
            {a.cp ? (
              <button type="button" className="hg-dyn-actcp" data-hg-actcp={a.tid} title="复制命令" onClick={() => on.copy(a.tid)}>⧉</button>
            ) : null}
            <b className="hg-dyn-el" data-t0={a.t0 || undefined}>{a.dur}</b>
          </div>
        ))}
      </div>
    </section>
  );
}

function TurnsSec({ t }) {
  if (!t) return null;
  if (t.err) return errSec('turns', t.err);
  return (
    <section className="hg-dyn-sec" data-hg-sec="turns" hidden={!t.rows.length}>
      <div className="hg-dyn-sec-head">回合历史<span className="hg-dyn-sub" data-hg-d-tsum>{t.sum}</span></div>
      <div className="hg-dyn-turns" data-hg-d-tlist>
        {t.rows.map((r) => (
          <div key={r.n} className={r.cls}>
            <span className="hg-dyn-tk">{r.ico}</span>
            <span className="hg-dyn-tn">{r.n}</span>
            <span className="hg-dyn-td">{r.dur}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

function FilesSec({ list }) {
  if (!list) return null;
  if (list.err) return errSec('files', list.err);
  return (
    <section className="hg-dyn-sec" data-hg-sec="files" hidden={!list.length}>
      <div className="hg-dyn-sec-head">当前文件</div>
      <div className="hg-dyn-files" data-hg-d-flist>
        {list.map((f) => <div key={f.title} className="hg-dyn-file" title={f.title}>{f.name}</div>)}
      </div>
    </section>
  );
}

/** 一区的渲染出错只画这一区的占位（错误文本直接上屏：WebView2 用户开不了 console）。 */
function guard(z, fn) {
  try { return fn(); } catch (e) {
    console.error('[hg-dyn] 分区渲染异常', z, e);
    return errSec(z, String((e && e.message) || e));
  }
}

export function DynPage({ store, on, tid }) {
  const rev = useUi(store, 'capsuleRev');
  const active = useUi(store, 'subActive') === tid;
  const subOpen = useUi(store, 'subOpen');
  const [now, setNow] = useState(() => Date.now());
  const view = useMemo(() => {
    if (!active) return null;
    try { return on.view(now); } catch (e) {
      console.error('[hg-dyn] 视图模型异常', e);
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
  if (view.err) return <><div className="hg-sub-dir-head">会话动态</div><section className="hg-dyn-sec" data-hg-sec="stat"><div className="hg-dyn-sec-head">[hg-dyn] 分区渲染异常 动态页 {view.err}</div></section></>;
  return (
    <>
      <div className="hg-sub-dir-head">会话动态</div>
      {guard('stat', () => StatSec({ s: view.stat }))}
      {guard('todos', () => TodosSec({ t: view.todos, on }))}
      {guard('shells', () => ShellsSec({ list: view.shells }))}
      {guard('acts', () => ActsSec({ list: view.acts, on }))}
      {guard('turns', () => TurnsSec({ t: view.turns }))}
      {guard('files', () => FilesSec({ list: view.files }))}
    </>
  );
}
