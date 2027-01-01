// 任务管理面板三栏的视图模型：纯函数，只认传进来的数。画它们的是 taskpane/pane.jsx；数从哪里来（子代理档案 _HG.agents
// 与回放档、会话列表里在飞的后台命令、/todo_list 的应答）归宿主（taskpanel.js）——这里不碰界面、不读全局、不 import
// 会话页的模块。
import { _hgFmtDur } from '../duration.js';

/** 一栏默认露几行，超出的先收着；「显示其余」那颗按钮至少要收走这么多行才值得占一行（用户定调「能收起 ≥2 条才折叠」）。 */
export const FOLD_N = 5;
export const FOLD_MIN_HIDE = 2;

/** 这一栏折不折、露几行：收起后藏着的行数不到 FOLD_MIN_HIDE 就全露。 */
export function foldView(n, expanded) {
  const total = Math.max(0, Array.isArray(n) ? n.length : (Number(n) || 0));
  const hide = Math.max(0, total - FOLD_N);
  const foldable = hide >= FOLD_MIN_HIDE;
  return { foldable, hide, shown: (!foldable || expanded) ? total : FOLD_N };
}

const oneLine = (s) => String(s || '').replace(/\s+/g, ' ').trim();
const secs = (ms) => Math.max(1, Math.round(ms / 1000));
// 时刻统一成毫秒：注册表条目的时刻有秒级的（不到 1e12 的就是）
const msOf = (v) => { const t = Number(v) || 0; return (t > 0 && t < 1e12) ? t * 1000 : t; };

/** 用量写成 12.3k；不到一千写整数；没有（0 或读不到）给空串——不拿 0 冒充「没用」。 */
export function tokText(n) {
  const v = Number(n) || 0;
  if (!(v > 0)) return '';
  return v >= 1000 ? (v / 1000).toFixed(1) + 'k' : String(Math.round(v));
}

/** 子智能体的行：live 档案一链一档去重（同 agentId / taskId 的多把键只留一份，已结束的让位运行中的同链；
 *  双运行中留先入），回放档让位（同名撞运行中 / 同 aid 档案在场 / 派出后没有代理号的 Task）。
 *  返回按「运行中在前」排好的一列：运行中按起跑先后，已结束按结束时刻新的在前。
 *  issueRid(a) 给回放条目补发 rid（就地写，幂等）——发号归宿主。 */
export function agentRows(agents, rpl, issueRid) {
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
    if (!a) continue;
    if (a.desc && runDescs.has(a.desc)) continue;
    if (a.agentId && seenIds.has(a.agentId)) continue;
    if ((a.type || '') === 'Task' && !a.agentId) continue;
    if (issueRid) issueRid(a);
    rows.push(Object.assign({ tid: a.rid, rpl: true }, a));
  }
  const byStart = (x, y) => (msOf(x.t0) || Infinity) - (msOf(y.t0) || Infinity);
  const byEnd = (x, y) => msOf(y.doneAt) - msOf(x.doneAt);
  return rows.filter((r) => !r.done).sort(byStart).concat(rows.filter((r) => r.done).sort(byEnd));
}

const ST_TEXT = { run: '运行中', ok: '已完成', err: '已失败', stop: '已停止' };
// 被叫停的优先于出错：中断收尾时档案同时带 err 与 interrupted，对用户来说它是「被停的」而不是「失败的」
function stateOf(a) {
  if (!a.done) return 'run';
  if (a.interrupted || a.stopped) return 'stop';
  if (a.err) return 'err';
  return 'ok';
}

/** 一行子智能体的样子（DSH 式）：状态、状态词、类型名、一行摘要（描述 · 用量 · 耗时）。labels 是类型的显示名表
 *  （类型 → 中文名）；now 是此刻（毫秒）——在跑的耗时从起跑到此刻，已结束的取起跑到结束那一段，哪一头不知道就不写。
 *  canStop：这一行停得了（只有本次运行派出的后台子代理才有停止的凭据，档案的 canStop 由注册表同步带来）。 */
export function agentRowView(r, now, labels) {
  const a = r || {};
  const st = stateOf(a);
  const t0 = msOf(a.t0), end = msOf(a.doneAt);
  let dur = '';
  if (st === 'run') { if (t0) dur = _hgFmtDur(secs(Math.max(0, (Number(now) || 0) - t0))); }
  else if (t0 && end > t0) dur = _hgFmtDur(secs(end - t0));
  const tok = tokText(a.tokens);
  const desc = oneLine(a.desc);
  const type = (labels && labels[a.type]) || a.type || '子代理';
  return {
    st, tid: a.tid, rpl: !!a.rpl, state: ST_TEXT[st],
    name: type,
    sub: [desc, tok ? tok + ' tok' : '', dur].filter(Boolean).join(' · '),
    title: [type, desc].filter(Boolean).join('：'),
    canStop: st === 'run' && !!a.canStop,
  };
}

/** 标题行里子智能体的计数：「2 运行中 · 5 已完成」，哪一类是零就不写；一个都没有给空串。 */
export function subMeta(rows) {
  const n = { run: 0, ok: 0, err: 0, stop: 0 };
  for (const r of rows || []) if (r && n[r.st] != null) n[r.st]++;
  return [['run', '运行中'], ['ok', '已完成'], ['err', '已失败'], ['stop', '已停止']]
    .filter(([k]) => n[k]).map(([k, w]) => n[k] + ' ' + w).join(' · ');
}

// ---- 待办任务（基座的原生待办清单，面板只读）----

export const TODO_STATUS = { in_progress: '进行中', pending: '待处理', completed: '已完成' };
export const PRI_TEXT = { high: '高', medium: '中', low: '低' };
const TODO_ORDER = ['in_progress', 'pending', 'completed'];

/** 待办任务排好序的一列（用户拍板「进行中→待处理→已完成倒序」）：进行中与待处理各按 position 升序，已完成的
 *  新完成的在前（position 大的在前）；认不出的状态归待处理。每行的 key 由 position 与内容拼成：同一份清单里
 *  行各异，点开的是哪一条按内容认（清单重排后点开的那条不换人）。 */
export function todoRows(items) {
  const list = Array.isArray(items) ? items : [];
  const out = list.map((it, i) => {
    const t = (it && typeof it === 'object') ? it : {};
    const position = Number(t.position);
    const content = String(t.content == null ? '' : t.content);
    const rawPri = t.priority == null ? '' : String(t.priority);
    const status = TODO_ORDER.indexOf(t.status) >= 0 ? t.status : 'pending';
    const pos = Number.isFinite(position) ? position : i;
    return {
      key: pos + '\u0001' + content,
      content, status, position: pos,
      label: TODO_STATUS[status],
      priKey: PRI_TEXT[rawPri] ? rawPri : '',
      pri: PRI_TEXT[rawPri] || rawPri,
      priText: PRI_TEXT[rawPri] || rawPri || '未设置',
      dot: status === 'in_progress' ? 'run spin' : (status === 'completed' ? 'done' : 'idle'),
      done: status === 'completed',
    };
  });
  const grp = (r) => TODO_ORDER.indexOf(r.status);
  return out.sort((x, y) => (grp(x) - grp(y))
    || ((grp(x) === TODO_ORDER.length - 1) ? (y.position - x.position) : (x.position - y.position)));
}

/** 标题行里待办的进度计数：「2 已完成 · 1 进行中 · 3 待处理」，零的不写；一条都没有给空串。 */
export function todoMeta(rows) {
  const n = { completed: 0, in_progress: 0, pending: 0 };
  for (const r of rows || []) if (r && n[r.status] != null) n[r.status]++;
  return [['completed', '已完成'], ['in_progress', '进行中'], ['pending', '待处理']]
    .filter(([k]) => n[k]).map(([k, w]) => n[k] + ' ' + w).join(' · ');
}

// ---- 后台任务（在飞的后台命令，随会话列表下发）----

/** 每条一行：描述或命令截 70 字、悬浮给完整命令、已运行多久。tid 是调用号（停它时拿这个来认）；stops 是后端给的
 *  「此刻停得了」清单（{bash: [调用号]}），canStop 照它给——基座没给号的后台命令停不了。条目自带 canStop 时以它为准：
 *  清单只随注册表同步带来，后台命令起跑那一拍清单里还没有它，条目随会话列表轮询自带、每拍现算。 */
export function jobsView(list, now, stops) {
  const can = (stops && stops.bash) || [];
  return (list || []).map((x, i) => {
    const d = oneLine(x && x.desc);
    const c = oneLine(x && x.cmd);
    const t0 = Number(x && x.t0) || 0;
    const tid = String((x && x.tid) || '');
    return {
      key: tid || (t0 + '#' + i),
      tid,
      text: (d || c || '（无描述）').slice(0, 70),
      title: d && c ? ('命令：' + c) : c,
      t0, dur: t0 ? _hgFmtDur(secs((Number(now) || 0) - t0)) : '',
      canStop: !!tid && (x.canStop === true || (x.canStop === undefined && can.indexOf(tid) >= 0)),
    };
  });
}
