// 任务管理面板的视图模型与「哪几块变了」的签名：纯函数，不 import 别的模块、不碰 DOM、不碰模块状态——
// tests/js/team-panel.test.mjs 直接加载它测。面板怎么画在 pane.jsx，轮询与量尺寸的活在 teampanel.js。
// 成员是独立的会话（共享任务板由负责人与成员的工具去改），所以前端只做只读的推导。

export function byCreated(a, b) { return (a.created || 0) - (b.created || 0); }

/** 当前会话在团队里的位置。list 是 /api/harness/sessions 的列表，sid 是当前会话。
 *  role   lead   当前会话是负责人，团队开着
 *         member 当前会话是某个团队的成员
 *         none   没开团队（有会话）或还没有会话（刚点的新建）
 *  root   负责人的 sid（没有会话时是当前 sid）
 *  off    有会话、但团队关着（输入卡上显示开关；已有的成员会话还在）
 *  leadItem / members  负责人那一项与这个团队的成员会话（按创建先后） */
export function teamOf(list, sid) {
  const all = Array.isArray(list) ? list : [];
  const cur = sid ? all.find(s => s && s.sid === sid) : null;
  if (!cur) return { role: 'none', root: sid || '', off: false, cur: null, leadItem: null, members: [] };
  if (cur.team_root) {
    const leadItem = all.find(s => s && s.sid === cur.team_root) || null;
    return { role: 'member', root: cur.team_root, off: false, cur, leadItem,
             members: all.filter(s => s && s.team_root === cur.team_root).sort(byCreated) };
  }
  const members = all.filter(s => s && s.team_root === cur.sid).sort(byCreated);
  // 开关不可改的会话（team_locked，如机器人会话：远程没人看着，成员的产出没人核对）：
  // 团队算关着，但不给开关——后端 /mode 同样拒绝
  if (cur.team_locked) return { role: 'none', root: cur.sid, off: false, cur, leadItem: null, members: [] };
  if (cur.team === false) return { role: 'none', root: cur.sid, off: true, cur, leadItem: cur, members };
  return { role: 'lead', root: cur.sid, off: false, cur, leadItem: cur, members };
}

/** 标题行的成员 tab 条要不要画、画哪些：负责人在先，成员按创建先后。团队关着但还有
 *  成员会话时也画（那些会话还在，要能点过去）；什么都没有、或还没有会话就不画。
 *  负责人 tab 只写「负责人」——完整会话标题就在它左边的标题位，重复一遍会把 tab 条挤爆
 *  （分屏打开时标题行只有六七百像素）；标题放进悬浮提示。 */
export function teamTabs(t) {
  if (!t || (t.role === 'none' && !(t.off && t.members.length))) return [];
  const dot = (s) => (!s ? '' : s.busy ? 'run' : '');
  const out = [];
  const lead = t.leadItem;
  if (lead) out.push({ sid: lead.sid, label: '负责人', tip: lead.title || '新会话', dot: dot(lead), lead: true });
  for (const m of t.members)
    out.push({ sid: m.sid, label: m.team_name || m.title || '成员', tip: '', dot: dot(m), lead: false });
  return out;
}

/** 页面这次加载之后新出现的成员（创建时间不早于 since）。任务管理面板只在「有了
 *  第一个新成员」时自动展开一次：本来就有成员的历史会话切过去不弹。没有创建时间的
 *  旧档案算老的。 */
export function hasNewMember(members, since) {
  const from = Number(since) || 0;
  return (members || []).some(m => {
    const at = Number(m && m.created) || 0;
    return at > 0 && at >= from;
  });
}

/** 有了第一个新成员（这次页面加载之后派的），要不要自动展开一次任务管理面板——AI 派活
 *  的那一刻用户该看得见。本来就有成员的历史会话不弹（hasNewMember）；每个团队只弹一次
 *  （auto）；用户亲手关过这个团队的面板就不再弹（autoOff，面板被销毁时 _stopPoll 当场
 *  记：只有不是切会话清场的那些来路才算）。只认这三样，不看「侧边此刻开没开」——用户
 *  切走过一次的会话侧边多半是关着的，照它判的话只有从没离开过负责人会话才弹得出来。 */
export function shouldAutoOpen(t, auto, autoOff, bootAt) {
  const fresh = hasNewMember((t && t.members) || [], bootAt);
  return !!(t && t.role === 'lead' && fresh && !auto[t.root] && !autoOff[t.root]);
}

/** 成员卡的状态（只读推导）。
 *  running  在干活
 *  idle     进程在、没在干、手上有进行中的任务（在等负责人的下一条指示，或卡住了）
 *  free     手上没有进行中的任务
 *  gone     进程不在（还没起，或闲置被回收了：续聊时自动拉起） */
export function memberState(m, tasks) {
  if (m.busy) return 'running';
  const holding = (tasks || []).some(t => t && t.status === 'in_progress' && t.owner === m.name);
  if (holding) return 'idle';
  return m.alive ? 'free' : 'gone';
}

/** 上下文用量：百分比、预警档、文案。读不到（0）就不画——不制造无依据的标记。 */
export function ctxPct(used, win) {
  used = Number(used) || 0; win = Number(win) || 0;
  return used > 0 && win > 0 ? Math.min(100, Math.round(used / win * 100)) : 0;
}
export function ctxClass(pct) { return pct >= 80 ? 'danger' : pct >= 60 ? 'warn' : ''; }
export function kt(n) {
  n = Number(n) || 0;
  if (n >= 1e6) return String(Math.round(n / 1e5) / 10) + 'M';
  return n >= 1000 ? Math.round(n / 1000) + 'K' : String(n);
}
export function ctxText(used, win) {
  used = Number(used) || 0; win = Number(win) || 0;
  return used > 0 && win > 0 ? kt(used) + ' / ' + kt(win) : '';
}

/** 时钟写法 3:07 / 1:02:03（卡片右上角的「已经干了多久」）。 */
export function fmtClock(sec) {
  sec = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
  const two = (x) => (x < 10 ? '0' : '') + x;
  return h ? h + ':' + two(m) + ':' + two(s) : m + ':' + two(s);
}

/** 负责人卡 / 成员卡上显示的东西。who.name 对负责人是 'lead'（板上负责人自己认领时
    的 owner 名）。label 把工具名转成给人看的写法。 */
export function cardView(who, tasks, isLead, label) {
  const mine = (tasks || []).filter(t => t && t.owner === who.name);
  const doing = mine.filter(t => t.status === 'in_progress');
  const lastDone = mine.filter(t => t.status === 'completed').slice(-1)[0];
  // 用户 @ 成员下的指示不在任务板上：它正忙着处理那一句的时候，标题写那一句——不然名下没任务的
  // 它会被卡片写成「还没有分到任务」（用户：「审核者一直显示还没有分到任务——我明明@了」）
  const direct = !isLead && who.busy && !!who.direct;
  const title = direct
    ? '处理用户的直接指示' + (who.direct_text ? '：' + who.direct_text : '')
    : doing.length
      ? doing[0].subject + (doing.length > 1 ? '（另 ' + (doing.length - 1) + ' 个）' : '')
      : (lastDone ? lastDone.subject : '');
  const state = isLead ? (who.busy ? 'running' : 'free') : memberState(who, tasks);
  const pct = ctxPct(who.ctx_used, who.ctx_window);
  let act, spin = false;
  if (who.busy) {
    spin = true;
    const tool = who.tool;
    act = tool && tool.name
      ? '正在 ' + label(tool.name) + (tool.brief ? '：' + tool.brief : '') : '正在思考';
  } else if (state === 'idle') {
    act = '手上有任务没在干：在等负责人的下一条指示，或被卡住了';
  } else if (state === 'gone') {
    act = '进程不在（续聊时自动拉起）';
  } else {
    act = isLead ? '空闲' : '空闲，等任务';
  }
  return { state, title, act, spin, n: doing.length, pct,
           since: who.busy && who.busy_since ? who.busy_since : 0,
           ctx: ctxText(who.ctx_used, who.ctx_window) };
}

export const TEAM_FILTERS = [['all', '全部'], ['pending', '待认领'], ['in_progress', '进行中'],
                      ['completed', '已完成'], ['unreviewed', '未审核']];

/** 已完成、却还没有审完的任务（审核任务自己不算）。 */
export function isUnreviewed(t) {
  return !!t && t.status === 'completed' && t.archetype !== 'reviewer'
    && (t.review === 'none' || t.review === 'waiting');
}

export const TASK_RANK = { in_progress: 0, pending: 1, completed: 2 };
export function taskNo(t) { return parseInt(String((t && t.id) || '').replace(/\D/g, ''), 10) || 0; }

/** 任务板的列表：先按筛选，再按 进行中 → 待认领（就绪的在前）→ 已完成，同档按编号。 */
export function filterTasks(tasks, flt) {
  const all = (Array.isArray(tasks) ? tasks : []).filter(t => t && t.status !== 'deleted');
  const keep = flt === 'unreviewed' ? isUnreviewed
    : (flt && flt !== 'all') ? (t) => t.status === flt : () => true;
  return all.filter(keep).sort((a, b) =>
    ((TASK_RANK[a.status] ?? 9) - (TASK_RANK[b.status] ?? 9))
    || ((b.ready ? 1 : 0) - (a.ready ? 1 : 0))
    || (taskNo(a) - taskNo(b)));
}

export function taskDot(t) {
  if (t.status === 'in_progress') return 'run';
  if (t.status === 'completed') return 'done';
  if (t.status === 'pending') return t.ready ? '' : 'blocked';
  return '';
}

/** 任务行上的审核标记。审核任务（archetype 为 reviewer）标自己的结论，别的任务标被审
    的进度——与后端 graph.review_state 同口径。 */
export function reviewMark(t) {
  if (t.archetype === 'reviewer') {
    if (t.status !== 'completed') return { cls: '', text: '审核任务' };
    // cls 会拼进 class 属性：只认这两个值，后端给了别的（或给了脏串）一律不带
    const verdict = t.verdict === 'pass' ? 'pass' : t.verdict === 'fail' ? 'fail' : '';
    return { cls: verdict, text: verdict === 'pass' ? '审核通过'
      : verdict === 'fail' ? '审核不通过' : '已审（结论首行没写 PASS / FAIL）' };
  }
  switch (t.review) {
    case 'pass': return { cls: 'pass', text: '已通过审核' };
    case 'fail': return { cls: 'fail', text: '审核未通过' };
    case 'waiting': return { cls: 'wait', text: '审核中' };
    case 'done': return { cls: 'done', text: '已审' };
    default: return t.status === 'completed' ? { cls: 'none', text: '未审核' } : { cls: '', text: '' };
  }
}

export function ownerLabel(t) { return !t.owner ? '未指派' : t.owner === 'lead' ? '负责人' : t.owner; }

/** 展开的任务里列什么：说明 / 建议原型 / 写范围 / 依赖 / 结论 / 汇报。 */
export function taskDetail(t, tasks) {
  const byId = {};
  (tasks || []).forEach(x => { if (x && x.id) byId[x.id] = x; });
  const rows = [];
  if (t.description) rows.push({ k: '说明', v: t.description });
  if (t.archetype) rows.push({ k: '建议原型', v: t.archetype });
  if (t.write_scopes && t.write_scopes.length) rows.push({ k: '写范围', v: t.write_scopes.join('、') });
  if (t.blocked_by && t.blocked_by.length)
    rows.push({ k: '依赖', v: t.blocked_by.map(id => id + (byId[id] ? ' ' + byId[id].subject : '')).join('；') });
  if (t.result) rows.push({ k: '结论', v: t.result });
  (t.reports || []).forEach(r => rows.push({ k: '汇报', v: (r && r.text) || '', at: (r && r.at) || 0, by: (r && r.by) || '' }));
  return rows;
}

export const EVENT_KIND = {
  create: '建了任务', claim: '认领了任务', release: '放回了任务', edit: '改了任务',
  set_dependencies: '改了任务的依赖', complete: '完成了任务', reopen: '重新打开了任务',
  reassign: '改了任务的负责人', delete: '删了任务', report: '汇报了进展',
  spawn: '拉起了成员', member_removed: '移除了成员', corrupt: '任务板文件损坏，已隔离并从空板重来',
  // 岗位就位 / 没就位成、岗位自动接了任务 / 没接成、用户 @ 成员、成员答复用户：后端给的
  // text 已经是完整的一句话（「审核」岗已就位），前面不再接动作
  muster: '', muster_blocked: '', dispatch: '', dispatch_blocked: '', direct: '', reply: '',
};

/** 流水的一行：谁 · 对哪个任务 · 做了什么。 */
export function eventLine(e) {
  if (!e) return '';
  const who = e.actor === 'lead' ? '负责人' : e.actor === 'system' ? '系统'
    : e.actor === 'user' ? '用户' : (e.actor || '?');
  const what = e.task ? '任务 ' + String(e.task).replace(/^task-/, '#') + ' ' : '';
  // 自有键才算认得：`in` 连原型链上的也认（kind 是 toString 这类名字时会把函数画出来）
  const kind = Object.prototype.hasOwnProperty.call(EVENT_KIND, e.kind) ? EVENT_KIND[e.kind] : (e.kind || '');
  const text = e.text || '';
  // 「谁」与后面那一段按空格拼；动作是空的（就位、自动接这类系统事件）时只剩「谁」加
  // 它说的那句话——带任务号的，句子紧跟在任务号后面
  const act = (what + (kind ? kind + (text ? '：' + text : '') : text)).trim();
  return [who, act].filter(Boolean).join(' ');
}

/** 面板头部的一句话：几个成员、几个在干活、上限多少。 */
export function headText(members, limits) {
  const ms = members || [];
  const run = ms.filter(m => m && m.busy).length;
  const cap = limits && limits.active ? '，同时在干活的上限 ' + limits.active : '';
  return ms.length ? ms.length + ' 个成员，' + (run ? run + ' 个在干活' : '都没在干活') + cap : '还没有成员';
}

export function _hms(ms) {
  // 先判再建：Number(x) || 0 会把脏值变成 0，脏时间戳就显示成 1970 年的本地零点了
  const n = Number(ms);
  const d = new Date(n);
  if (!n || isNaN(d.getTime())) return '';
  const two = (x) => (x < 10 ? '0' : '') + x;
  return two(d.getHours()) + ':' + two(d.getMinutes());
}

/** 最近动态行首的时间怎么写：今天的只写时分，不是今天的带上是哪天——跨了天以后只看时分，
 *  分不出哪些是今天做的、哪些是昨天的（用户：「时间没有日期」）。昨天写「昨天」，今年别的
 *  日子写「月-日」，不是今年的再带年份。now 是「现在几点」，由调用方给、与 _logSig 用的
 *  是同一个时刻；过了午夜同一条就从时分翻成「昨天」 */
export function _stamp(ms, now) {
  const n = Number(ms);
  const d = new Date(n);
  if (!n || isNaN(d.getTime())) return '';
  const two = (x) => (x < 10 ? '0' : '') + x;
  const hm = two(d.getHours()) + ':' + two(d.getMinutes());
  const ref = new Date(Number(now) || Date.now());
  const midnight = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((midnight(ref) - midnight(d)) / 86400000);
  if (days === 0) return hm;
  if (days === 1) return '昨天 ' + hm;
  const md = two(d.getMonth() + 1) + '-' + two(d.getDate());
  return (d.getFullYear() === ref.getFullYear() ? md : two(d.getFullYear() % 100) + '-' + md) + ' ' + hm;
}

export function _tline(t) {
  // 读不出时刻的那一项不写：光写一个「创建」而没有时分，是个半截词
  const out = [];
  const at = (word, ms) => { const hm = _hms(ms); if (hm) out.push(word + ' ' + hm); };
  at('创建', t.created_at);
  at('开始', t.started_at);
  at('完成', t.completed_at);
  return out.join(' · ');
}

export function _archTitle(arch, id) {
  const hit = (arch || []).find(a => a && a.id === id);
  return hit ? hit.title : (id || '通用');
}

/** 最近动态这一块按什么签名重画：板上有新动态算一次，过了午夜也算一次——不带日子的话，工具
 *  开着跨过午夜、之后一直没新动态时，昨晚做的那几条会一直显示成时分，要等下一条动态进来才翻
 *  成「昨天」。日子按本地时间算，与 _stamp 认「今天」是同一个口径 */
export function _logSig(seq, now) {
  const d = new Date(Number(now) || Date.now());
  return String(seq) + '|' + d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate();
}


/** 面板数据「哪几块变了」的签名：轮询每拍回来的都是新对象，按签名比，没变的块沿用上一拍的引用——
 *  盯它的组件就不重画（成员树每两秒重画会打断悬浮与拖拽）。只收画得出来的字段。 */
export function cardSig(who) {
  const w = who || {};
  return [w.sid, w.name, w.title, w.busy ? 1 : 0, w.alive ? 1 : 0, w.busy_since, w.ctx_used, w.ctx_window,
          w.direct ? 1 : 0, w.direct_text, w.model, w.post, w.archetype,
          w.tool && w.tool.name, w.tool && w.tool.brief].join('\u0001');
}

export function memberSig(list) { return (list || []).map((m) => cardSig(m)).join('\u0002'); }

export function shellSig(list) {
  return (list || []).map((x) => [x && x.member, x && x.desc, x && x.cmd, x && x.t0].join('\u0001')).join('\u0002');
}

/** 「现在」归到本地时间的今天零点。最近动态只在跨过午夜那一天才要重算行首的日子：盯这一个数就够了，
 *  同一天里它不变（盯每秒走一格的时钟的话，这一块每秒都重画）。读不出时刻给 0。 */
export function dayStart(ms) {
  const n = Number(ms);
  const d = new Date(n);
  if (!n || isNaN(d.getTime())) return 0;
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

/** 两个小对象是不是同一份内容：limits、posts、archetypes、任务板头上的汇总这类几项的字段。
 *  任务与流水是两个大数组，不走这里——它们各有修订号 / 序号（后端每次改动各加一）。 */
function sameSmall(a, b) { return JSON.stringify(a ?? null) === JSON.stringify(b ?? null); }

/** 任务板这一块整块没动：修订号与流水序号都没变，头上的汇总（未审核数）等其余几项也一样。 */
function sameBoard(a, b) {
  const b0 = a || {}, b1 = b || {};
  return b0.rev === b1.rev && b0.seq === b1.seq &&
    Object.keys(Object.assign({}, b0, b1)).every((k) => k === 'tasks' || k === 'events' || sameSmall(b0[k], b1[k]));
}

/** 任务板动了，但里面的任务或流水可以不动：这两个各按修订号 / 序号沿用上一拍的。 */
function keepBoard(a, b) {
  const b0 = a || {}, b1 = b || {};
  return Object.assign({}, b1, {
    tasks: b0.rev === b1.rev ? b0.tasks : b1.tasks,
    events: b0.seq === b1.seq ? b0.events : b1.events,
  });
}

/** 这一拍的面板数据：各块没变的沿用上一拍的引用（签名见上），整份都没变就把上一拍原样交回去——
 *  盯整份数据的订阅者也不重画。prev 是上一拍的；没有就整份用新的。 */
export function mergeOverview(prev, next) {
  if (!prev || !next) return next;
  const out = Object.assign({}, next);
  let same = Object.keys(prev).length === Object.keys(next).length;
  for (const k of Object.keys(next)) {
    const keep = k === 'lead' ? cardSig(prev.lead) === cardSig(next.lead)
      : k === 'members' ? memberSig(prev.members) === memberSig(next.members)
      : k === 'bg_shells' ? shellSig(prev.bg_shells) === shellSig(next.bg_shells)
      : k === 'board' ? sameBoard(prev.board, next.board)
      : sameSmall(prev[k], next[k]);
    if (keep) out[k] = prev[k]; else same = false;
  }
  if (same) return prev;
  // 任务板自己没动（上面已经沿用上一拍的）就别再碰：重拼一个内容相同的新对象，盯任务板的组件照样重画
  if (out.board && out.board !== prev.board) out.board = keepBoard(prev.board, next.board);
  return out;
}
