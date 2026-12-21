// 右侧分屏两页（动态页、子智能体目录）的视图模型：纯函数，只认传进来的数。画它们的是 subpane/dyn.jsx 与
// subpane/dir.jsx；数从哪里来（_HG、localStorage、胶囊那套 runChains / bgShellsLive）归宿主（panel.js 的 dynView、subpane.js 的 dirView）——
// 这里不碰界面、不读全局、不 import 会话页的模块。
import { _harnessRelTime, _hgWinTag, _hgWarnPct } from '../base.js';
import { _hgFmtDur } from '../duration.js';

export const THINK_TXT = { low: '低', medium: '中', high: '高', max: '最高' };
export const TURN_ICO = { ok: '✓', error: '✗', interrupt: '⏹', exit: '⏻' };
export const FILE_TOOLS = ['Read', 'Edit', 'MultiEdit', 'Write', 'NotebookEdit'];

const sec = (ms) => Math.max(1, Math.round(ms / 1000));

/** A 会话状态：当前会话值（sessions 里那一项）优先，没有回退新会话参数；空转时写最近一个成功回合的耗时。 */
export function statView(inp, now) {
  const i = inp || {}, sid = i.sid, busy = !!i.busy, agRun = !!i.agRun, bgSh = i.bgSh || null;
  const s = (i.sessions || []).find(x => x.sid === sid);
  const run = busy || agRun || !!bgSh;
  let state;
  if (i.compacting && i.compactSid === sid) state = '正在压缩上下文';
  else if (busy && agRun) state = '子代理执行中';
  else if (busy) state = '回复中';
  else if (agRun) state = '子代理后台执行中';
  else if (bgSh) state = bgSh.n + ' 个后台命令';
  else if (!sid) state = '新会话';
  else if (i.alive) state = '就绪';
  else state = '待命';
  let t0 = 0, tt = '';
  if (busy && i.actStart) {
    t0 = i.actStart;
    tt = _hgFmtDur(sec(now - t0));
  } else if (agRun) {
    // 非 busy 但子代理在跑（后台 Task）：计最早起跑的代理时长
    t0 = Math.min(...Object.values(i.agents || {}).filter(a => !a.done).map(a => a.t0 || now));
    tt = _hgFmtDur(sec(now - t0));
  } else if (bgSh) {
    t0 = bgSh.t0;
    tt = _hgFmtDur(sec(now - t0));
  } else {
    const lt = (i.turns || []).filter(t => t.st === 'ok').pop();
    tt = lt ? '最近回合 ' + _hgFmtDur(lt.dur) : '';
  }
  const model = (s && s.model) || i.model || '';
  const think = (s && s.think) || i.thinkLv || null;
  const perm = (s && s.permission) || i.perm || 'auto';
  const cwd = (s && s.cwd) || i.cwd || '';
  let ctxText = '待统计', ctxWarn = false;
  if (sid) {
    const live = busy ? (i.ctxLive || null) : null;
    const v = i.ctxMem;
    const memOk = live || (i.ctxMemOk && v);
    const base = live ? live.used : (memOk ? (v && v.used) : 0);
    const mx0 = live ? live.max : (memOk ? (v && v.max) : 0);
    // 分母未知时不出百分比，口径同胶囊；显示 floor、判色 round，与胶囊/圆环同档
    if (base > 0 && mx0 > 0) {
      const mx = mx0;
      const _p2 = Math.min(100, base / mx * 100);
      ctxText = Math.floor(_p2) + '% · ' +
                (base / 1000).toFixed(1) + 'K/' + _hgWinTag(mx);
      ctxWarn = Math.round(_p2) >= _hgWarnPct(mx, i.compactBase);
    }
  }
  return {
    run, state, t0, tt,
    model: model || '—', modelTitle: model ? '当前会话模型（chip 改的是新会话）' : '',
    think: think ? (THINK_TXT[think] || think) : '默认',
    perm: perm === 'confirm' ? '每次确认' : '自动执行',
    cwd: cwd ? cwd.split(/[\\/]/).pop() : '~', cwdTitle: cwd || '',
    ctxText, ctxWarn,
  };
}

/** 在飞的后台命令：每条一行（描述或命令截 70 字、悬浮给完整命令、已运行多久）。 */
export function shellsView(list, now) {
  return (list || []).map(x => {
    const d = String(x.desc || '').replace(/\s+/g, ' ').trim();
    const c = String(x.cmd || '').replace(/\s+/g, ' ').trim();
    const title = d ? ('命令：' + c) : c;
    const t0 = +(x.t0 || 0) || 0;
    return { text: (d || c || '（无描述）').slice(0, 70), title: title || '', t0, dur: t0 ? _hgFmtDur(sec(now - t0)) : '' };
  });
}

/** 进程（待办）清单：进行中 → / 待处理 ○（可折叠）/ 已完成 ✓（可折叠）；fold = { done, pend }。 */
export function todosView(todos, fold) {
  const list = todos || [];
  const f = fold || {};
  const done = list.filter(t => t.status === 'completed');
  const prog = list.filter(t => t.status === 'in_progress');
  const pend = list.filter(t => t.status !== 'completed' && t.status !== 'in_progress');
  const row = (t, st) => ({
    cls: 'hg-proc-row ' + st,
    ico: st === 'completed' ? '✓' : st === 'in_progress' ? '→' : '○',
    text: (st === 'in_progress' && t.activeForm) ? t.activeForm : (t.content || ''),
    title: t.content || '',
  });
  return {
    n: list.length, done: done.length,
    pct: list.length ? (done.length / list.length * 100) : 0,
    prog: prog.map(t => row(t, 'in_progress')),
    pend: { count: pend.length, open: f.pend !== false, rows: pend.map(t => row(t, 'pending')) },
    doneGrp: { count: done.length, open: !!f.done, rows: done.map(t => row(t, 'completed')) },
  };
}

/** 最近工具（新的在上）：每条的状态类、耗时文案、Bash 才给复制钮。 */
export function actsView(acts, now) {
  return (acts || []).slice().reverse().map(a => {
    const cls = a.done ? (a.err ? 'fail' : 'done') : 'run';
    const t0 = +(a.t0 || 0) || 0;
    const dur = !a.done
      ? (t0 ? _hgFmtDur(sec(now - t0)) : '0s')
      : (a.err ? '失败' : _hgFmtDur(sec((a.doneAt || 0) - t0)));
    return {
      tid: a.tid,
      rowId: (a.rowId != null && a.rowId !== '') ? a.rowId : null,   // 没有行号就不给（不拿调用号冒充）
      cls,
      name: a.label || a.name || '',
      desc: String(a.preview || '').slice(0, 60),
      title: a.preview || a.label || '',
      dur, t0: (!a.done && t0) ? t0 : 0,
      cp: a.kind === 'bash' && !!a.preview,
    };
  });
}

/** 回合历史（新的在上）与累计耗时。 */
export function turnsView(turns) {
  const list = turns || [];
  const sum = list.reduce((s2, t) => s2 + t.dur, 0);
  return {
    sum: '累计 ' + _hgFmtDur(sum),
    rows: list.slice().reverse().map(t => ({
      cls: 'hg-dyn-turn ' + t.st,
      ico: TURN_ICO[t.st] || '·',
      n: '#' + t.n,
      dur: _hgFmtDur(t.dur),
    })),
  };
}

/** 当前文件：最近工具里最后动过的 3 个文件路径（去重）；显示文件名、悬浮给全路径。 */
export function filesView(acts) {
  const list = acts || [];
  const files = [];
  for (let i = list.length - 1; i >= 0 && files.length < 3; i--) {
    const a = list[i];
    if (FILE_TOOLS.includes(a.name) && a.preview && !files.includes(a.preview)) files.push(a.preview);
  }
  return files.map(f => ({ name: f.split(/[\\/]/).pop(), title: f }));
}

// ---- 子智能体目录 ----

/** 结论与短题是不是同一句（互为前缀）：是的话目录行的摘要不再另写一遍。 */
export function briefDupDesc(desc, brief) {
  const ds = String(desc || '').replace(/\s+/g, ' ').trim();
  const bs = String(brief || '').replace(/\s+/g, ' ').trim();
  if (!bs || !ds) return false;
  return bs === ds || ds.indexOf(bs) === 0 || bs.indexOf(ds) === 0;
}

/** 目录的两种行（正在运行 / 已结束）：live 档案一链一档去重（同 agentId / taskId 的多把键只留一份，已结束的让位
 *  运行中的同链；双运行中留先入），回放档让位（同名撞运行中 / 同 aid 档案在场 / Task 无 agentId），各自排序。
 *  issueRid(a) 给回放条目补发 rid（就地写，幂等）——发号归宿主。 */
export function dirRows(agents, rpl, issueRid) {
  const rows = [];
  const runDescs = new Set();
  const chainLive = new Set();
  for (const tid in (agents || {})) {
    const a = agents[tid];
    if (!a || a.done) continue;
    const cid = a.taskId || a.agentId || '';
    if (cid) chainLive.add(cid);
  }
  const seenIds = new Set();
  for (const tid in (agents || {})) {
    const a = agents[tid];
    if (!a || a.replay) continue;
    if ((a.collab || (a.type || '') === 'Task') && !a.taskId && !a.agentId) continue;
    const cid = a.taskId || a.agentId || '';
    if (cid) {
      if (chainLive.has(cid) && a.done) continue;
      if (seenIds.has(cid)) continue;
      seenIds.add(cid);
    }
    if (!a.done && a.desc) runDescs.add(a.desc);
    rows.push(Object.assign({ tid }, a));
  }
  for (const a of (rpl || [])) {
    if (a.desc && runDescs.has(a.desc)) continue;
    if (a.agentId && seenIds.has(a.agentId)) continue;
    if ((a.type || '') === 'Task' && !a.agentId) continue;
    if (issueRid) issueRid(a);
    rows.push(Object.assign({ tid: a.rid, rpl: true }, a));
  }
  return {
    running: rows.filter(r => !r.done).sort((x, y) => (x.t0 || 0) - (y.t0 || 0)),
    ended: rows.filter(r => r.done).sort((x, y) => (y.doneAt || y.t0 || 0) - (x.doneAt || x.t0 || 0)),
  };
}

/** 目录一行的样子：状态三态（运行中 / 已完成 / 已失败 / 已停止）、标题、摘要（与标题同文时让位）、
 *  时间位（在跑是秒表——由组件按 now 重算；已结束是相对时间）。labels 是原型的中文名表（宿主交进来）。 */
export function dirRowView(r, now, labels) {
  const run = !r.done;
  const st = run ? 'run' : (r.interrupted ? 'stop' : (r.err ? 'err' : 'ok'));
  const ico = { run: '◐', ok: '✓', err: '✗', stop: '⏹' }[st];
  const stTxt = { run: '运行中', ok: '已完成', err: '已失败', stop: '已停止' }[st];
  const title = ((labels[r.type] || r.type || '子代理') + (r.desc ? ' · ' + r.desc : '')).slice(0, 80);
  const sumAll = String(r.result || '').trim();
  const sum = sumAll.replace(/\s+/g, ' ').slice(0, 120);
  const dup = !!sum && !!r.desc && briefDupDesc(r.desc, sum);
  const t = run ? (r.t0 || 0) : (r.doneAt || 0);
  const time = run ? (t ? _hgFmtDur(Math.max(0, (now - t) / 1000)) : '') : _harnessRelTime(t);
  return {
    st, tid: r.tid, rpl: r.rpl ? '1' : '', title, ico,
    state: stTxt + (r.bg ? ' · 后台' : '') + (r.collab ? ' · 协作' : '') + (r.rounds > 1 ? ' · 第' + r.rounds + '轮' : ''),
    sum: (sum && !dup) ? (sum + (sumAll.length > 120 ? '…' : '')) : '',
    time,
  };
}
