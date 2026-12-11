// harness teampanel.js —— Agent Teams：任务管理面板、标题行成员 tab 条、输入卡上的团队开关
//
// 成员是独立的会话（共享任务板由负责人与成员的工具去改），所以前端只做四件事：
//   · 标题行的成员 tab 条：负责人与它的成员各一个 tab，点谁切到谁的会话；
//   · 右分屏的「任务管理」伪 tab（只读）：成员树 / 共享任务板 / 后台任务 / 最近动态；
//   · 输入卡：负责人会话上有团队开关；成员会话整卡置灰（成员由负责人派活，用户要
//     交代事情回负责人的会话说——后端 /send 与 /queue 对成员会话同样拒收，前端的
//     发送 / 重发 / 排队入口也各拦一次，见 chatctl.sendRefusedByTeam）；
//   · 左栏会话列表不列成员会话（chatctl.renderList）；
//   · 面板头上的「编队」按钮：打开岗位表的配置弹窗（teamroster.js——编队的读写请求都
//     在那边，面板自己对任务板仍然只读）。
//
// 数据只有两个来源：/api/harness/sessions（10 秒一轮）里的 team / team_locked / team_root /
// team_name，够画 tab 条、判断当前会话的身份、显示开关；/api/harness/team/overview?sid=（面板
// 在场时 2 秒一轮）给成员运行态、任务板、后台命令、编队里各岗位的就位情况。面板不在场时
// 不发这个请求。
//
// 接进分屏的做法与 AI 浏览器一致（ai-browser.js）：伪 tab 的内容与生命周期在这里，
// subpane.js 只管档位键、tab 条画法、切回会话时按登记重建（_subPseudoOnRebuild）。
//
// 本模块顶层只声明、不调用：harness 域内模块互相 import 成网，顶层调用别的模块会撞上
// 模块求值顺序（对方的 const 还没初始化）。登记与布线都在 teamMount 里，由 main.js 的
// buildClaudeHarnessTab 在面板 DOM 就位后调。
import { _ddConfirm } from '../core/dialog.js';
import { dragable } from '../core/drag.js';
import { ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';
import { _HG, _hDrawerName } from './base.js';
import { _hgInput, _hgSendBtn, _hgWrap, _subBodyEl, _subPaneEl } from './state.js';
import { _SUB_TEAM, _sub, _subActivate, _subPseudoOnRebuild, _subShow, _subTabsPaint } from './subpane.js';
import { refreshSessions, switchTo } from './sessions.js';
import { openTeamRoster, rosterLabel } from './teamroster.js';
import { guard } from '../core/guard.js';

// <team-panel>
// 纯函数：tab 条与面板的视图模型。不碰 DOM、不碰模块状态——tests/js/team-panel.test.mjs
// 按标记切出这一段直接测。

function byCreated(a, b) { return (a.created || 0) - (b.created || 0); }

/** 当前会话在团队里的位置。list 是 /api/harness/sessions 的列表，sid 是当前会话。
 *  role   lead   当前会话是负责人，团队开着
 *         member 当前会话是某个团队的成员
 *         none   没开团队（有会话）或还没有会话（刚点的新建）
 *  root   负责人的 sid（没有会话时是当前 sid）
 *  off    有会话、但团队关着（输入卡上显示开关；已有的成员会话还在）
 *  leadItem / members  负责人那一项与这个团队的成员会话（按创建先后） */
function teamOf(list, sid) {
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
function teamTabs(t) {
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
function hasNewMember(members, since) {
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
function shouldAutoOpen(t, auto, autoOff, bootAt) {
  const fresh = hasNewMember((t && t.members) || [], bootAt);
  return !!(t && t.role === 'lead' && fresh && !auto[t.root] && !autoOff[t.root]);
}

/** 成员卡的状态（只读推导）。
 *  running  在干活
 *  idle     进程在、没在干、手上有进行中的任务（在等负责人的下一条指示，或卡住了）
 *  free     手上没有进行中的任务
 *  gone     进程不在（还没起，或闲置被回收了：续聊时自动拉起） */
function memberState(m, tasks) {
  if (m.busy) return 'running';
  const holding = (tasks || []).some(t => t && t.status === 'in_progress' && t.owner === m.name);
  if (holding) return 'idle';
  return m.alive ? 'free' : 'gone';
}

/** 上下文用量：百分比、预警档、文案。读不到（0）就不画——不制造无依据的标记。 */
function ctxPct(used, win) {
  used = Number(used) || 0; win = Number(win) || 0;
  return used > 0 && win > 0 ? Math.min(100, Math.round(used / win * 100)) : 0;
}
function ctxClass(pct) { return pct >= 80 ? 'danger' : pct >= 60 ? 'warn' : ''; }
function kt(n) {
  n = Number(n) || 0;
  if (n >= 1e6) return String(Math.round(n / 1e5) / 10) + 'M';
  return n >= 1000 ? Math.round(n / 1000) + 'K' : String(n);
}
function ctxText(used, win) {
  used = Number(used) || 0; win = Number(win) || 0;
  return used > 0 && win > 0 ? kt(used) + ' / ' + kt(win) : '';
}

/** 时钟写法 3:07 / 1:02:03（卡片右上角的「已经干了多久」）。 */
function fmtClock(sec) {
  sec = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
  const two = (x) => (x < 10 ? '0' : '') + x;
  return h ? h + ':' + two(m) + ':' + two(s) : m + ':' + two(s);
}

/** 负责人卡 / 成员卡上显示的东西。who.name 对负责人是 'lead'（板上负责人自己认领时
    的 owner 名）。label 把工具名转成给人看的写法。 */
function cardView(who, tasks, now, isLead, label) {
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

const TEAM_FILTERS = [['all', '全部'], ['pending', '待认领'], ['in_progress', '进行中'],
                      ['completed', '已完成'], ['unreviewed', '未审核']];

/** 已完成、却还没有审完的任务（审核任务自己不算）。 */
function isUnreviewed(t) {
  return !!t && t.status === 'completed' && t.archetype !== 'reviewer'
    && (t.review === 'none' || t.review === 'waiting');
}

const TASK_RANK = { in_progress: 0, pending: 1, completed: 2 };
function taskNo(t) { return parseInt(String((t && t.id) || '').replace(/\D/g, ''), 10) || 0; }

/** 任务板的列表：先按筛选，再按 进行中 → 待认领（就绪的在前）→ 已完成，同档按编号。 */
function filterTasks(tasks, flt) {
  const all = (Array.isArray(tasks) ? tasks : []).filter(t => t && t.status !== 'deleted');
  const keep = flt === 'unreviewed' ? isUnreviewed
    : (flt && flt !== 'all') ? (t) => t.status === flt : () => true;
  return all.filter(keep).sort((a, b) =>
    ((TASK_RANK[a.status] ?? 9) - (TASK_RANK[b.status] ?? 9))
    || ((b.ready ? 1 : 0) - (a.ready ? 1 : 0))
    || (taskNo(a) - taskNo(b)));
}

function taskDot(t) {
  if (t.status === 'in_progress') return 'run';
  if (t.status === 'completed') return 'done';
  if (t.status === 'pending') return t.ready ? '' : 'blocked';
  return '';
}

/** 任务行上的审核标记。审核任务（archetype 为 reviewer）标自己的结论，别的任务标被审
    的进度——与后端 graph.review_state 同口径。 */
function reviewMark(t) {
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

function ownerLabel(t) { return !t.owner ? '未指派' : t.owner === 'lead' ? '负责人' : t.owner; }

/** 展开的任务里列什么：说明 / 建议原型 / 写范围 / 依赖 / 结论 / 汇报。 */
function taskDetail(t, tasks) {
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

const EVENT_KIND = {
  create: '建了任务', claim: '认领了任务', release: '放回了任务', edit: '改了任务',
  set_dependencies: '改了任务的依赖', complete: '完成了任务', reopen: '重新打开了任务',
  reassign: '改了任务的负责人', delete: '删了任务', report: '汇报了进展',
  spawn: '拉起了成员', member_removed: '移除了成员', corrupt: '任务板文件损坏，已隔离并从空板重来',
  // 岗位就位 / 没就位成、岗位自动接了任务 / 没接成、用户 @ 成员、成员答复用户：后端给的
  // text 已经是完整的一句话（「审核」岗已就位），前面不再接动作
  muster: '', muster_blocked: '', dispatch: '', dispatch_blocked: '', direct: '', reply: '',
};

/** 流水的一行：谁 · 对哪个任务 · 做了什么。 */
function eventLine(e) {
  if (!e) return '';
  const who = e.actor === 'lead' ? '负责人' : e.actor === 'system' ? '系统'
    : e.actor === 'user' ? '用户' : (e.actor || '?');
  const what = e.task ? '任务 ' + String(e.task).replace(/^task-/, '#') + ' ' : '';
  const kind = e.kind in EVENT_KIND ? EVENT_KIND[e.kind] : (e.kind || '');
  const text = e.text || '';
  // 「谁」与后面那一段按空格拼；动作是空的（就位、自动接这类系统事件）时只剩「谁」加
  // 它说的那句话——带任务号的，句子紧跟在任务号后面
  const act = (what + (kind ? kind + (text ? '：' + text : '') : text)).trim();
  return [who, act].filter(Boolean).join(' ');
}

/** 面板头部的一句话：几个成员、几个在干活、上限多少。 */
function headText(members, limits) {
  const ms = members || [];
  const run = ms.filter(m => m && m.busy).length;
  const cap = limits && limits.active ? '，同时在干活的上限 ' + limits.active : '';
  return ms.length ? ms.length + ' 个成员，' + (run ? run + ' 个在干活' : '都没在干活') + cap : '还没有成员';
}
// </team-panel>

const POLL_MS = 2000;          // 面板在场时的轮询间隔
const POLL_TIMEOUT_MS = 8000;  // 一次面板请求最多等多久（后端请求看门狗 15 秒才打断）
const _MODE = '/api/harness/team/mode';
// 成员会话上拦下一次发送时说的话（chatctl.sendRefusedByTeam）
const TEAM_MEMBER_NO_SEND = '成员会话只听负责人的，不能在这里发消息；要交代事情请回负责人的会话';
const TEAM_ON_TIP = '团队：开。这个会话可以派成员、用共享任务板。点一下关闭（有成员在干活会先问你）';
const TEAM_OFF_TIP = '团队：关。这个会话不派成员、任务板工具停用。点一下开启（任务板保留）';

const _T = {
  dom: null,                   // 标题行 tab 条 / 开关按钮 / 成员标记条 / 输入卡 / 标题行
  root: '',                    // 当前会话所属团队的负责人 sid
  sc: null, el: {},            // 面板的根与各区
  data: null, errAt: 0, errText: '', inflight: false, pollReq: guard(),   // pollReq：哪一次拉取还作数
  poll: 0, tick: 0, ro: null,
  flt: 'all', open: {},
  layout: 'tree', scale: 1, tx: 0, ty: 0, drag: null, touched: false,
  auto: {},                    // 负责人 sid -> 已经因为它的新成员自动展开过面板
  autoOff: {},                 // 负责人 sid -> 用户亲手关过这个团队的面板：不再自动弹
  switching: false,            // 团队开关的上一次请求还没回
  bootAt: 0,                   // 这次页面加载的时刻：晚于它创建的成员才算「新派的」
  reopen: false,               // 面板刚因为切会话被清掉，而且清掉那一刻它正被看着（见 _stopPoll）
  vis: null                    // 挂在 document 上的「回到前台」监听：重建时先卸旧的，不叠着挂
};

// ---- 入口：布线、标题行 tab 条、输入卡 ----

/** main.js 的 buildClaudeHarnessTab 在面板 DOM 就位后调：记下容器、布线、登记伪 tab 的重建。 */
function teamMount() {
  _stopPoll();
  const w = _hgWrap;
  if (!w) { _T.dom = null; return; }
  const d = {
    mtabs: w.querySelector('[data-hg-mtabs]'),
    top: w.querySelector('.hg-top'),
    btn: w.querySelector('[data-hg-team]'),
    tag: w.querySelector('[data-hg-membertag]'),
    card: w.querySelector('.hg-input-card')
  };
  if (!d.mtabs || !d.btn || !d.tag || !d.top || !d.card) { _T.dom = null; return; }
  _T.dom = d;
  _T.bootAt = Date.now();
  _T.auto = {};
  _T.autoOff = {};
  d.mtabs.addEventListener('click', _onTabs);
  d.btn.addEventListener('click', teamToggle);
  d.tag.addEventListener('click', (e) => {
    if (e.target.closest('[data-hg-member-back]') && _T.root) switchTo(_T.root);
  });
  // 页面从后台回来（窗口最小化过、切到别的窗口过）：轮询在不可见时是停的，回来立刻拉一次。
  // 对话页关掉再开时本函数会再跑一遍：先卸上一次挂的，别在 document 上叠着挂
  if (_T.vis) document.removeEventListener('visibilitychange', _T.vis);
  _T.vis = () => { if (!document.hidden && _T.sc && _paneShown()) _poll(); };
  document.addEventListener('visibilitychange', _T.vis);
  _subPseudoOnRebuild(_SUB_TEAM, _restore);
  teamPaint(true);
}

/** 按会话列表（内存）刷标题行成员 tab 条与输入卡。switchTo 中途调（fromSwitch=true：
 *  这一刻不做「有了新成员就自动展开面板」——窗格正处在清场与重建之间；但看着面板
 *  切到同一个团队的另一个会话时，面板跟过去）。轮询回来也调。纯内存、不发请求。 */
function teamPaint(fromSwitch) {
  const d = _T.dom;
  if (!d) return;
  const t = teamOf(_HG.sessions, _HG.sid);
  // 看着任务管理面板时点标题行的成员 tab（切到同团队的另一个会话）：切会话会把分屏
  // 清场，而「侧边恢复」是按会话记忆的，新会话没有记忆——那就在这里把它带过去
  const follow = !!(fromSwitch && _T.reopen && t.root === _T.root);
  _T.reopen = false;
  // 任务号每块板各自从 task-1 起编：展开状态不带去别的团队
  if (_T.root !== t.root) _T.open = {};
  _T.root = t.root;
  const tabs = teamTabs(t);
  d.top.classList.toggle('has-team', tabs.length > 0);
  const html = tabs.length ? _tabsHtml(tabs) : '';
  if (d.mtabs._sig !== html) { d.mtabs._sig = html; d.mtabs.innerHTML = html; }
  d.mtabs.style.display = tabs.length ? '' : 'none';
  // 「当前是哪个」每次都要对（同一个会话列表里切换，签名字符串不含它）
  d.mtabs.querySelectorAll('[data-hg-mtab]').forEach(b =>
    b.classList.toggle('on', b.dataset.hgMtab === _HG.sid));

  const member = t.role === 'member';
  d.card.classList.toggle('hg-team-member', member);
  if (_hgInput) _hgInput.disabled = member;
  // 发送键：成员会话上它只在成员干活时有用（那时是「停止」，成员可中断）；不忙时是发送，
  // 样式置灰（harness.css）。键盘走得到它，也让辅助技术听到它不可用——真正拦在
  // chatctl.sendRefusedByTeam。离开成员会话时把提示还原成发送键自己的
  if (_hgSendBtn) {
    const noSend = member && !_HG.busy;
    _hgSendBtn.setAttribute('aria-disabled', noSend ? 'true' : 'false');
    if (noSend) _hgSendBtn.title = TEAM_MEMBER_NO_SEND;
    else if (_hgSendBtn.title === TEAM_MEMBER_NO_SEND) _hgSendBtn.title = '发送（Enter）';
  }
  const showBtn = t.role === 'lead' || t.off;
  d.btn.style.display = showBtn ? '' : 'none';
  d.btn.classList.toggle('off', t.off);
  d.btn.title = t.off ? TEAM_OFF_TIP : TEAM_ON_TIP;
  const tag = member ? _memberTagHtml(t.cur, t.leadItem) : '';
  if (d.tag._sig !== tag) { d.tag._sig = tag; d.tag.innerHTML = tag; }
  d.tag.style.display = tag ? '' : 'none';

  if (follow) { _T.auto[t.root] = true; teamOpen(); return; }

  // 有了新成员就自动展开一次任务管理（判据见 shouldAutoOpen）；不在切会话的那一步做
  if (!fromSwitch && shouldAutoOpen(t, _T.auto, _T.autoOff, _T.bootAt)) {
    _T.auto[t.root] = true;
    teamOpen();
  }
}

function _onTabs(e) {
  const b = e.target.closest('[data-hg-mtab]');
  if (b) { if (b.dataset.hgMtab !== _HG.sid) switchTo(b.dataset.hgMtab); return; }
  if (e.target.closest('[data-hg-team-panel]')) teamOpen();
}

// ---- 团队开关 ----

/** 输入卡 / 面板头上的团队开关。关的时候有成员在干活，后端回 409 要确认：确认后带
 *  force 再发一次。开关是启动参数，空闲的活进程由后端立刻换新、忙的下一条消息前换。 */
async function teamToggle() {
  const sid = _HG.sid;
  if (!sid) { showBanner('先发一条消息，有了会话再切换团队', 2500); return; }
  let t = teamOf(_HG.sessions, sid);
  if (!t.cur) { await refreshSessions(); t = teamOf(_HG.sessions, sid); }
  if (!t.cur || t.role === 'member') { showBanner('团队开关在负责人的会话上', 2500); return; }
  if (t.cur.team_locked) { showBanner('这个会话不能开团队', 2500); return; }
  if (_T.switching) return;                  // 上一次还没回：连点不重复发（开、关都算）
  _T.switching = true;
  try {
    if (t.off) return await _mode(sid, true);
    let j = null;
    try {
      const r = await fetch(_MODE, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                     body: JSON.stringify({ sid, on: false }) });
      j = await r.json();
    } catch (_) { j = null; }
    if (j && j.confirm) {
      const yes = await _ddConfirm('关闭团队', (j.err || '') +
        '\n\n关闭后：成员的进程被中断；任务板与成员登记都保留，重新打开后还在。', '关闭并中断');
      if (!yes) return;
      return await _mode(sid, false, true);
    }
    return await _afterMode(j, false);
  } finally {
    _T.switching = false;
  }
}

async function _mode(sid, on, force) {
  let j = null;
  try {
    const r = await fetch(_MODE, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                   body: JSON.stringify(force ? { sid, on, force: true } : { sid, on }) });
    j = await r.json();
  } catch (_) { j = null; }
  return _afterMode(j, on);
}

async function _afterMode(j, on) {
  if (!j || !j.ok) {
    showBanner((j && j.err) || '团队开关切换失败：网络或服务错误', 4000, true);
    return;
  }
  showBanner(on ? '团队已开启：这个会话可以派成员、用共享任务板了'
                : '团队已关闭：任务板保留，重新打开后还在', 3500);
  if (!on && j.stopped && j.stopped.length)
    showBanner('已中断：' + j.stopped.join('、'), 4000, true);
  await refreshSessions();
  teamPaint(true);
}

// ---- 任务管理面板（分屏伪 tab）----

/** 打开任务管理：建（或认回）伪 tab、展开窗格、激活、开始轮询。 */
function teamOpen() {
  if (!_ensurePane()) return;
  // 第二个参数（用户动作）不传：切回会话要不要恢复侧边，看的是切走那一刻窗格开没开
  // （subpane._subReset 记），这次展开也算开着
  _subShow(_SUB_TEAM, false);
  _sub.manual = true;          // 在看的面板回合终结不自动收（subpane._subEnd）
  _subActivate(_SUB_TEAM);
  _startPoll();
  if (!_T.data || _T.errAt) _poll();
  _render();
  // 刚展开：这一刻布局刚稳定，等下一帧再适配一次（上面的同步适配量到的是展开前的尺寸）
  requestAnimationFrame(() => _fit());
}

/** 切回会话时侧边恢复（subpane._subRestoreForSession 按登记调用）。返回面板现在在不在。 */
function _restore() {
  if (!_ensurePane()) return false;
  _startPoll();
  _poll();
  return true;
}

function _skeleton() {
  const ico = (name) => '<span class="hg-team-sec-ico">' + (ICO16[name] || '') + '</span>';
  return '<div class="hg-team-head">' +
      '<span class="hg-team-lead" data-team-lead></span>' +
      '<span class="hg-team-live" data-team-live></span>' +
      '<button class="hg-team-switch" data-team-roster title="编队：团队有哪些岗位、各用什么方案与模型"></button>' +
      '<button class="hg-team-switch" data-team-switch></button>' +
    '</div>' +
    '<div class="hg-team-sec">' +
      '<div class="hg-team-sec-head">' + ico('robot') + '成员' +
        '<span class="hg-team-cnt" data-team-mcount></span>' +
        '<span class="hg-team-hint" title="拖拽平移 · Ctrl+滚轮缩放">拖拽平移 · Ctrl+滚轮缩放</span>' +
        '<span class="hg-team-tools">' +
          '<button class="hg-team-tb" data-team="zoom-out" title="缩小">−</button>' +
          '<span class="hg-team-pct" data-team-pct>100%</span>' +
          '<button class="hg-team-tb" data-team="zoom-in" title="放大">+</button>' +
          '<button class="hg-team-tb" data-team="zoom-reset" title="复位">⟲</button>' +
          '<button class="hg-team-tool" data-team="layout" title="切换布局：树状图 / 平铺"><span data-team-layout>树状图</span></button>' +
        '</span>' +
      '</div>' +
      '<div class="hg-team-view" data-team-view><div class="hg-team-tree" data-team-tree></div></div>' +
    '</div>' +
    '<div class="hg-team-sec">' +
      '<div class="hg-team-sec-head">' + ico('clipboard') + '共享任务板' +
        '<span class="hg-team-cnt" data-team-tcount></span>' +
        '<span class="hg-team-unrev" data-team-unrev></span><span class="hg-team-sp"></span>' +
      '</div>' +
      '<div class="hg-team-filters" data-team-filters></div>' +
      '<div class="hg-team-tasks" data-team-tasks></div>' +
    '</div>' +
    '<div class="hg-team-sec">' +
      '<div class="hg-team-sec-head">' + ico('terminal') + '后台任务' +
        '<span class="hg-team-cnt" data-team-jcount></span><span class="hg-team-sp"></span></div>' +
      '<div class="hg-team-jobs" data-team-jobs></div>' +
    '</div>' +
    '<div class="hg-team-sec">' +
      '<div class="hg-team-sec-head">' + ico('clock') + '最近动态<span class="hg-team-sp"></span></div>' +
      '<div class="hg-team-log" data-team-log></div>' +
    '</div>';
}

function _ensurePane() {
  const sub = _sub, body = _subBodyEl;
  if (!sub || !body) return false;                 // AI 会话页不在
  const old = sub.tabs[_SUB_TEAM];
  if (old && old.sc && old.sc.isConnected) { _T.sc = old.sc; _refs(); return true; }
  const sc = document.createElement('div');
  sc.className = 'hg-sub-msgs hg-team-pane';
  sc.dataset.tid = _SUB_TEAM;
  sc.innerHTML = _skeleton();
  sub.tabs[_SUB_TEAM] = { label: '任务管理', type: _SUB_TEAM,
    desc: 'Agent Teams：成员、共享任务板、后台任务（任务板只读，成员可中断）', sc,
    run: false, err: false, replay: false, model: '', _userOpened: true, pseudo: true,
    onDestroy: _stopPoll };
  if (sub.order.indexOf(_SUB_TEAM) < 0) sub.order.push(_SUB_TEAM);
  body.appendChild(sc);
  // 不夺焦的 tab 必须显式隐藏（subpane._subDynEnsure 同款教训：漏设会与激活 tab 平分 body 高度）
  if (sub.active !== _SUB_TEAM) sc.style.display = 'none';
  _T.sc = sc;
  _refs();
  sc.addEventListener('click', _onPane);
  const view = _T.el.view;
  view.addEventListener('wheel', _onWheel, { passive: false });
  _T.unbindDrag = _teamDrag(view);
  // 面板从隐藏变可见（切 tab / 展开窗格）时成员树的连线要重算：隐藏时量不到尺寸；
  // 视图尺寸变了（拖分隔条 / 窗口大小变了）也重新适配一次
  _T.ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => { _fit(); _trunks(); }) : null;
  if (_T.ro) _T.ro.observe(view);
  _subTabsPaint();
  return true;
}

function _refs() {
  const q = (sel) => _T.sc.querySelector(sel);
  _T.el = {
    lead: q('[data-team-lead]'), live: q('[data-team-live]'), sw: q('[data-team-switch]'),
    roster: q('[data-team-roster]'),
    view: q('[data-team-view]'), tree: q('[data-team-tree]'), pct: q('[data-team-pct]'),
    layout: q('[data-team-layout]'), mcount: q('[data-team-mcount]'), tcount: q('[data-team-tcount]'),
    unrev: q('[data-team-unrev]'), filters: q('[data-team-filters]'), tasksBox: q('[data-team-tasks]'),
    jcount: q('[data-team-jcount]'), jobs: q('[data-team-jobs]'), log: q('[data-team-log]')
  };
}

/** 面板 tab 被关（subpane._subDrop）或切会话清场（_subReset）时调：停轮询、卸拖拽监听。 */
function _stopPoll() {
  // 清场那一刻面板正被看着：记下来。只有切会话那条路随后（同一个同步段里）会调
  // teamPaint(true) 来消费它；关 tab 那条路没人消费，下一个宏任务就作废
  _T.reopen = _paneShown() && _sub.active === _SUB_TEAM;
  if (_T.reopen) setTimeout(() => { _T.reopen = false; }, 0);
  // 是谁销毁了面板，在这里就分得清：切会话清场（subpane._subReset，它调 onDestroy 的
  // 期间 _sub.resetting 为真）不算用户关过；其余来路——用户亲手关页签、关掉整个对话页——
  // 记成「这个团队的面板用户不想让它自己弹了」。当场记，不等后面的 teamPaint 来结算：
  // 关了页签赶在下一次列表刷新之前切会话的话，那种结算会被切会话这一步冲掉
  if (!_sub.resetting && _T.root) _T.autoOff[_T.root] = true;
  _T.pollReq.revoke();         // 在途的那次请求作废：它回来时不许动新面板的状态
  if (_T.poll) { clearInterval(_T.poll); _T.poll = 0; }
  if (_T.tick) { clearInterval(_T.tick); _T.tick = 0; }
  if (_T.ro) { try { _T.ro.disconnect(); } catch (_) {} _T.ro = null; }
  _teamStopDrag();
  _T.sc = null; _T.el = {}; _T.data = null; _T.errAt = 0; _T.errText = ''; _T.inflight = false;
  _T.touched = false; _T.layout = 'tree'; _T.scale = 1; _T.tx = 0; _T.ty = 0;
}

function _paneShown() {
  const p = _subPaneEl, sc = _T.sc;
  return !!(p && sc && sc.isConnected && p.style.display !== 'none' && sc.style.display !== 'none');
}

function _startPoll() {
  // 页面不可见（窗口最小化、被切到后台）时不轮询：没人看着；回到前台时 teamMount 里
  // 的 visibilitychange 立刻拉一次
  const shown = () => _paneShown() && !document.hidden;
  if (!_T.poll) _T.poll = setInterval(() => { if (shown()) _poll(); }, POLL_MS);
  if (!_T.tick) _T.tick = setInterval(() => { if (shown()) _tick(); }, 1000);
}

/** 拉一次面板数据。面板只读；请求带当前会话的 sid，后端自己认它属于哪块板。 */
async function _poll() {
  if (_T.inflight || !_T.sc) return;
  const sid = _HG.sid;
  if (!sid) { _T.data = null; _T.errAt = 0; _render(); return; }
  const my = _T.pollReq.claim();
  _T.inflight = true;
  // 带上超时：请求挂住的话在途标记一直不清，面板停在旧数据上直到切会话（后端自己的
  // 看门狗要到 15 秒才打断）。老运行环境没有 AbortSignal.timeout 就不带超时
  const opt = (typeof AbortSignal !== 'undefined' && AbortSignal.timeout)
    ? { signal: AbortSignal.timeout(POLL_TIMEOUT_MS) } : undefined;
  let j = null, err = '';
  try {
    const r = await fetch('/api/harness/team/overview?sid=' + encodeURIComponent(sid), opt);
    j = await r.json();
    if (!j || !j.ok) { err = (j && j.err) || ''; j = null; }
  } catch (_) { j = null; }
  if (!_T.pollReq.live(my)) return;           // 期间面板被重建过：这一次的作废，不碰新面板的状态
  _T.inflight = false;
  if (_HG.sid !== sid || !_T.sc) return;     // 等待期间切走了：这份数据不是当前会话的
  if (j) _T.data = j;
  _T.errAt = j ? 0 : Date.now();
  _T.errText = j ? '' : err;
  _render();
  teamPaint(true);
}

// ---- 画 ----
// <team-render>
// 面板各区的 HTML 拼接。拼进来的后端值（成员名、任务标题、汇报、活动文本、命令行……源头
// 是模型输出）一律过 esc；不过 esc 的只有枚举与数字（v.state / v.pct / ctxCls，由纯函数段
// 收口）。tests/js/team-panel.test.mjs 按标记切出这一段喂恶意样本，并逐处拿掉 esc 验证
// 每一处都有测试盯着。

function _hms(ms) {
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
function _stamp(ms, now) {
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

function _tline(t) {
  const out = [];
  if (t.created_at) out.push('创建 ' + _hms(t.created_at));
  if (t.started_at) out.push('开始 ' + _hms(t.started_at));
  if (t.completed_at) out.push('完成 ' + _hms(t.completed_at));
  return out.join(' · ');
}

function _archTitle(arch, id) {
  const hit = (arch || []).find(a => a && a.id === id);
  return hit ? hit.title : (id || '通用');
}

/** 标题行的成员 tab 条：负责人与成员各一个 tab，末尾是任务管理面板的入口。
 *  每一项来自 teamTabs（sid / label / tip 的源头是会话列表）。 */
function _tabsHtml(tabs) {
  return tabs.map(x =>
    '<button class="hg-mtab' + (x.lead ? ' lead' : '') + '" data-hg-mtab="' + esc(x.sid) + '" title="' +
      esc(x.lead ? '负责人的会话：' + (x.tip || '') : '团队成员的会话：' + x.label) + '">' +
      '<span class="hg-mtab-dot' + (x.dot ? ' ' + x.dot : '') + '"></span>' +
      '<span class="hg-mtab-lbl">' + esc(x.label) + '</span></button>').join('') +
    '<button class="hg-mtab hg-mtab-panel" data-hg-team-panel title="任务管理：成员、共享任务板、后台任务（任务板只读，成员可中断）">' +
    ICO16.users + '<span class="hg-mtab-lbl">任务管理</span></button>';
}

/** 输入卡上的成员标记条：这是谁的成员、哪个原型、回负责人的入口。 */
function _memberTagHtml(cur, leadItem) {
  return ICO16.robot + '<span>团队成员会话 · ' + esc((cur && (cur.team_name || cur.title)) || '') +
    (cur && cur.team_archetype ? '（' + esc(cur.team_archetype) + '）' : '') +
    (leadItem && leadItem.title ? ' · 负责人「' + esc(leadItem.title) + '」' : '') +
    '</span><button class="hg-member-back" data-hg-member-back>回负责人</button>';
}

function _cardHtml(who, v, tag, isLead) {
  const sid = esc(who.sid || '');
  const ctxCls = ctxClass(v.pct);
  const name = isLead ? (who.title || '负责人') : who.name;
  // 占着编队里某个岗位的成员（席位成员，成员名就是岗位名）：卡片上标出来
  const seat = !isLead && who.post ? '<span class="hg-team-seat" title="编队里的岗位成员：成员名就是岗位名">岗位</span>' : '';
  return '<div class="hg-team-card ' + v.state + (isLead ? ' lead' : '') + '" data-sid="' + sid + '">' +
    '<div class="hg-team-role">' + ICO16.robot +
      '<span class="hg-team-tag">' + esc(tag) + '</span>' +
      '<span class="hg-team-name" title="' + esc(name) + '">' + esc(name) + '</span>' + seat +
      (who.model ? '<span class="hg-team-model" title="模型：' + esc(who.model) + '">' + esc(who.model) + '</span>' : '') +
      (v.state === 'running' && !isLead
        ? '<button class="hg-team-stop" data-team-stop="' + sid + '" data-team-name="' + esc(who.name) + '" title="中断这个成员">停止</button>' : '') +
    '</div>' +
    '<button class="hg-team-hit" data-team-open="' + sid + '" aria-label="切到这个会话" title="切到这个会话"></button>' +
    '<div class="hg-team-title">' + esc(v.title || (isLead ? '负责人会话' : '还没有分到任务')) + '</div>' +
    '<div class="hg-team-act' + (v.spin ? '' : ' dim') + '">' +
      (v.spin ? '<span class="hg-team-spin"></span>' : '') +
      '<span class="hg-team-acttxt">' + esc(v.act) + '</span>' +
      (v.since ? '<span class="hg-team-el" data-team-el data-since="' + esc(v.since) + '"></span>' : '') +
    '</div>' +
    (v.ctx ? '<div class="hg-team-ctx ' + ctxCls + '"><span class="hg-team-bar"><i style="width:' + v.pct + '%"></i></span>' +
      '<span class="hg-team-num">' + esc(v.ctx) + '</span>' +
      (ctxCls === 'danger' ? '<span class="hg-team-advice" title="上下文快满了：可以让负责人给它续一个新会话，或让它先压缩">快满</span>' : '') +
      '</div>' : '') +
  '</div>';
}

function _treeHtml(j, now) {
  const tasks = (j && j.board && j.board.tasks) || [];
  const lead = (j && j.lead) || {};
  const head = _cardHtml(Object.assign({}, lead, { name: 'lead' }),
                         cardView(Object.assign({}, lead, { name: 'lead' }), tasks, now, true, _hDrawerName),
                         '负责人', true);
  const kids = ((j && j.members) || []).map(m =>
    '<li>' + _cardHtml(m, cardView(m, tasks, now, false, _hDrawerName), _archTitle(j.archetypes, m.archetype), false) + '</li>').join('');
  return '<ul class="hg-team-node"><li>' + head +
    (kids ? '<ul class="hg-team-kids">' + kids + '</ul>' : '') + '</li></ul>';
}

function _tasksHtml(rows, all, open) {
  if (!all.length)
    return '<div class="hg-team-empty">还没有任务。让负责人在对话里拆任务、派成员；负责人与成员对任务板的每次改动都会出现在这里。</div>';
  if (!rows.length) return '<div class="hg-team-empty">这个筛选下没有任务</div>';
  return rows.map(t => {
    const mark = reviewMark(t);
    const rows2 = taskDetail(t, all).map(r =>
      '<div class="hg-team-kv' + (r.k === '结论' ? ' result' : '') + '"><span class="k">' + esc(r.k) +
        (r.by ? ' · ' + esc(r.by === 'lead' ? '负责人' : r.by) : '') + (r.at ? ' · ' + esc(_hms(r.at)) : '') +
        '</span><span class="v">' + esc(r.v) + '</span></div>').join('');
    return '<div class="hg-team-task' + (open[t.id] ? ' open' : '') + (t.archetype === 'reviewer' ? ' review' : '') +
        '" data-tid="' + esc(t.id) + '">' +
      '<button class="hg-team-trow" data-team-ttgl="' + esc(t.id) + '">' +
        '<span class="hg-team-tdot ' + taskDot(t) + '"></span>' +
        '<span class="hg-team-tid">' + esc(String(t.id).replace(/^task-/, '#')) + '</span>' +
        '<span class="hg-team-tsubj">' + esc(t.subject) + '</span>' +
        (mark.text ? '<span class="hg-team-mark ' + mark.cls + '">' + esc(mark.text) + '</span>' : '') +
        '<span class="hg-team-owner' + (t.owner ? '' : ' none') + '">' + esc(ownerLabel(t)) + '</span>' +
        '<span class="hg-team-chev">▾</span></button>' +
      '<div class="hg-team-tdetail">' + rows2 +
        '<div class="hg-team-kv"><span class="k">时间</span><span class="v">' + esc(_tline(t)) + '</span></div>' +
      '</div></div>';
  }).join('');
}

function _jobsHtml(j) {
  const list = (j && j.bg_shells) || [];
  if (!list.length) return '<div class="hg-team-empty">没有在跑的后台命令</div>';
  const now = Date.now();
  return list.map(x => {
    const d = String(x.desc || '').replace(/\s+/g, ' ').trim();
    const c = String(x.cmd || '').replace(/\s+/g, ' ').trim();
    const t0 = +(x.t0 || 0) || 0;
    return '<div class="hg-team-job" title="' + esc(c) + '">' +
      '<span class="hg-team-jobwho">' + esc(x.member || '负责人') + '</span>' +
      '<span class="hg-team-jobtxt">' + esc(d || c || '（无描述）') + '</span>' +
      (t0 ? '<span class="hg-team-el" data-team-el data-since="' + t0 + '">' + fmtClock((now - t0) / 1000) + '</span>' : '') +
      '<span class="hg-team-jobst">运行中</span></div>';
  }).join('');
}

function _logHtml(j, now) {
  const evs = ((j && j.board && j.board.events) || []).slice(-30).reverse();
  if (!evs.length) return '<div class="hg-team-empty">还没有动态</div>';
  const ref = now === undefined ? Date.now() : now;
  return evs.map(e => '<div class="hg-team-ev"><span class="hg-team-evat">' + esc(_stamp(e.at, ref)) + '</span>' +
    '<span class="hg-team-evtxt">' + esc(eventLine(e)) + '</span></div>').join('');
}

/** 最近动态这一块按什么签名重画：板上有新动态算一次，过了午夜也算一次——不带日子的话，工具
 *  开着跨过午夜、之后一直没新动态时，昨晚做的那几条会一直显示成时分，要等下一条动态进来才翻
 *  成「昨天」。日子按本地时间算，与 _stamp 认「今天」是同一个口径 */
function _logSig(seq, now) {
  const d = new Date(Number(now) || Date.now());
  return String(seq) + '|' + d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate();
}
// </team-render>

function _render() {
  const el = _T.el;
  if (!_T.sc || !el.tree) return;
  const j = _T.data;
  const board = (j && j.board) || {};
  // 头
  if (el.lead) el.lead.textContent = j && j.lead ? '负责人「' + (j.lead.title || '新会话') + '」' : '';
  if (el.live) {
    el.live.textContent = j ? headText(j.members, j.limits)
      : (_T.errAt ? '读不到任务板：' + (_T.errText || '后端没响应') : '读取中…');
    el.live.classList.toggle('err', !j && !!_T.errAt);
  }
  // 编队按钮对成员也显示（岗位表是全局的，看一眼无妨）；读不到数据时只写「编队」
  if (el.roster) {
    const label = rosterLabel(j && j.posts);
    if (el.roster._sig !== label) { el.roster._sig = label; el.roster.textContent = label; }
  }
  if (el.sw) {
    const cur = teamOf(_HG.sessions, _HG.sid);
    const show = cur.role === 'lead' || cur.off;
    el.sw.style.display = show ? '' : 'none';
    el.sw.textContent = '团队：' + (cur.off ? '关' : '开');
    el.sw.title = cur.off ? TEAM_OFF_TIP : TEAM_ON_TIP;
  }
  // 成员树：板没动、运行态没变就不重画（每两秒重画会打断悬浮与拖拽）
  const sig = JSON.stringify([board.rev, board.seq, j && j.lead, j && j.members]);
  if (el.tree._sig !== sig) {
    el.tree._sig = sig;
    el.tree.innerHTML = _treeHtml(j, Date.now());
    if (el.mcount) el.mcount.textContent = (j && j.members && j.members.length) ? String(j.members.length) : '';
    _apply();
    // 成员多到放不下就同步缩到放得下：这里直接读布局（每两秒最多一次、且只在树变了
    // 的时候），不等 rAF——窗口在后台时 rAF 不跑，适配会一直悬着
    _fit();
    if (!_T.touched) requestAnimationFrame(() => _fit());
  }
  // 任务板
  const tsig = JSON.stringify([board.rev, _T.flt, _T.open]);
  if (el.tasksBox._sig !== tsig) { el.tasksBox._sig = tsig; _tasks(); }
  // 后台命令（开始 / 结束不改板，所以单独比）
  const jsig = JSON.stringify(j && j.bg_shells);
  if (el.jobs._sig !== jsig) {
    el.jobs._sig = jsig;
    el.jobs.innerHTML = _jobsHtml(j);
    if (el.jcount) el.jcount.textContent = ((j && j.bg_shells) || []).length ? String(j.bg_shells.length) : '';
  }
  // 流水：签名里带日子（_logSig）——过了午夜、板没动也得重画；签名与画进去的时间用同一个时刻
  const lnow = Date.now();
  const lsig = _logSig(board.seq, lnow);
  if (el.log._sig !== lsig) { el.log._sig = lsig; el.log.innerHTML = _logHtml(j, lnow); }
  _tick();
}

function _tasks() {
  const el = _T.el, j = _T.data;
  const all = (j && j.board && j.board.tasks) || [];
  el.tasksBox.innerHTML = _tasksHtml(filterTasks(all, _T.flt), all, _T.open);
  el.filters.innerHTML = TEAM_FILTERS.map(([k, label]) => {
    const n = k === 'all' ? all.length : filterTasks(all, k).length;
    return '<button class="hg-team-chip' + (k === _T.flt ? ' on' : '') + '" data-team-flt="' + k + '">' +
      label + '<span class="hg-team-chipn">' + n + '</span></button>';
  }).join('');
  const sum = (j && j.board && j.board.summary) || {};
  if (el.tcount) el.tcount.textContent = all.length ? String(all.length) : '';
  if (el.unrev) {
    const n = sum.unreviewed || 0;
    el.unrev.textContent = n ? n + ' 个任务未审核' : '';
    el.unrev.title = n ? '这些任务已经完成，但还没有审核任务审过它们（或审核没做完）' : '';
    el.unrev.classList.toggle('has', n > 0);
  }
}

/** 时钟走字：卡片右上角「已经干了多久」与后台命令的时长，每秒一次，只改文字。 */
function _tick() {
  if (!_T.sc) return;
  const now = Date.now();
  _T.sc.querySelectorAll('[data-team-el]').forEach(x => {
    const since = +x.dataset.since || 0;
    x.textContent = since ? fmtClock((now - since) / 1000) : '';
  });
}

function _apply(withTrunks) {
  const el = _T.el;
  if (!el.tree) return;
  el.tree.style.transform = 'translate(' + _T.tx + 'px, ' + _T.ty + 'px) scale(' + _T.scale + ')';
  el.tree.classList.toggle('flat', _T.layout !== 'tree');
  if (el.pct) el.pct.textContent = Math.round(_T.scale * 100) + '%';
  if (el.layout) el.layout.textContent = _T.layout === 'tree' ? '树状图' : '平铺';
  if (withTrunks !== false) _trunks();
}

/** 成员树的主干高度：从负责人卡中心到下一个成员卡中心。量的是变换之后的坐标，所以
    要除回缩放。面板隐藏时量到的全是 0，那时不算。 */
function _trunks() {
  const el = _T.el;
  if (!el.view || !el.tree || !el.view.clientWidth) return;
  el.tree.querySelectorAll('.hg-team-kids').forEach(ul => {
    const cards = Array.prototype.map.call(ul.children, li => li.querySelector(':scope > .hg-team-card'))
      .filter(Boolean);
    if (!cards.length) return;
    const ur = ul.getBoundingClientRect();
    const nr = cards[cards.length - 1].getBoundingClientRect();
    const h = ((nr.top + nr.height / 2) - ur.top) / _T.scale;
    if (h > 0) ul.style.setProperty('--hg-team-trunk', (h + 2).toFixed(1) + 'px');
  });
}

/** 用户没动过视图（没拖、没缩放）时，成员多到放不下就整棵缩到放得下——高度和宽度
 *  都看（分屏很窄时卡片右边会被裁掉）；动过就尊重用户。 */
function _fit() {
  const el = _T.el;
  if (!el.view || !_paneShown() || _T.layout !== 'tree' || _T.touched) return;
  const availH = el.view.clientHeight - 24;
  const availW = el.view.clientWidth - 32;      // 树从左边 16px 起，右边也留 16px
  const h = el.tree.offsetHeight, w = el.tree.offsetWidth;
  if (availH <= 0 || availW <= 0 || !h || !w) return;
  const k = Math.min(1, availH / h, availW / w);
  if (k >= 1) return;
  _T.scale = Math.max(0.5, k);
  _T.tx = 8; _T.ty = 8;
  _apply();
}

// ---- 面板上的操作 ----

function _onPane(e) {
  const hit = (sel) => e.target.closest(sel);
  let x;
  if ((x = hit('[data-team-switch]'))) return teamToggle();
  if ((x = hit('[data-team-roster]'))) return openTeamRoster();
  if ((x = hit('[data-team-stop]'))) return _stopMember(x.dataset.teamStop, x.dataset.teamName || '');
  if ((x = hit('[data-team-open]'))) { if (x.dataset.teamOpen !== _HG.sid) switchTo(x.dataset.teamOpen); return; }
  if ((x = hit('[data-team-flt]'))) { _T.flt = x.dataset.teamFlt; _T.el.tasksBox._sig = ''; _render(); return; }
  if ((x = hit('[data-team-ttgl]'))) {
    if (_T.open[x.dataset.teamTtgl]) delete _T.open[x.dataset.teamTtgl]; else _T.open[x.dataset.teamTtgl] = true;
    _T.el.tasksBox._sig = ''; _render(); return;
  }
  if ((x = hit('[data-team]'))) {
    const a = x.dataset.team;
    if (a === 'zoom-in') _zoom(0.15);
    else if (a === 'zoom-out') _zoom(-0.15);
    else if (a === 'zoom-reset') { _T.scale = 1; _T.tx = 0; _T.ty = 0; _T.touched = true; _apply(); }
    else if (a === 'layout') {
      _T.layout = _T.layout === 'tree' ? 'flat' : 'tree';
      _T.scale = 1; _T.tx = 0; _T.ty = 0; _T.touched = false;
      _apply();
      requestAnimationFrame(() => _fit());
    }
  }
}

async function _stopMember(sid, name) {
  const yes = await _ddConfirm('中断成员', '「' + name + '」正在干活，确定中断？\n' +
    '它名下的任务还在它名下（进行中），之后可以让负责人用 team_send 让它接着做。', '中断');
  if (!yes) return;
  let j = null;
  try {
    const r = await fetch('/api/harness/interrupt', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                      body: JSON.stringify({ sid }) });
    j = await r.json();
  } catch (_) { j = null; }
  if (!j || !j.ok) showBanner((j && j.err) || '中断失败：网络或服务错误', 3000, true);
  _poll();
}

function _zoom(delta, cx, cy) {
  const view = _T.el.view;
  if (!view) return;
  const next = Math.min(2, Math.max(0.5, Math.round((_T.scale + delta) * 100) / 100));
  if (next === _T.scale) return;
  const r = view.getBoundingClientRect();
  const px = cx === undefined ? r.width / 2 : cx - r.left;
  const py = cy === undefined ? r.height / 2 : cy - r.top;
  _T.tx = px - (px - _T.tx) * (next / _T.scale);
  _T.ty = py - (py - _T.ty) * (next / _T.scale);
  _T.scale = next;
  _T.touched = true;
  _apply();
}

function _onWheel(e) {
  // 滚轮照常滚动面板（任务板、动态都在成员树下面，鼠标停在树上滚是很常见的）；
  // Ctrl/⌘ + 滚轮才缩放（触控板的捏合手势也带 ctrlKey）。不放行的话滚轮会把
  // 「想往下看任务板」拦成缩放
  if (!(e.ctrlKey || e.metaKey)) return;
  e.preventDefault();
  _zoom(e.deltaY > 0 ? -0.1 : 0.1, e.clientX, e.clientY);
}

/** 按住画布拖动 = 平移任务板；没挪过 5 像素就松开算点击（卡片上按下再松开 = 切会话）。 */
function _teamDrag(view) {
  let g = null;                 // 进行中的那一次：按下点与按下时的平移量
  return dragable(view, {
    movedPx: 5,
    // 卡片靠点击（滚动容器上委托、按 e.target 找）：捕获会把点击的目标改成画布，不能开
    capture: false,
    start(e) { g = { x0: e.clientX, y0: e.clientY, tx0: _T.tx, ty0: _T.ty }; },
    move(e) {
      view.classList.add('dragging');
      _T.tx = g.tx0 + (e.clientX - g.x0); _T.ty = g.ty0 + (e.clientY - g.y0);
      _T.touched = true;
      _apply(false);
    },
    end(e, moved) {
      view.classList.remove('dragging');
      // 拖过就把紧随其后的那一次 click 吞掉（鼠标在卡片上松开时浏览器还会补一次 click）
      if (moved) view.addEventListener('click', _swallow, { capture: true, once: true });
    },
  });
}
function _teamStopDrag() {
  if (_T.unbindDrag) { _T.unbindDrag(); _T.unbindDrag = null; }
}

function _swallow(e) { e.stopPropagation(); e.preventDefault(); }

// 表面：ES module 导出（导出不上 window）
export { teamMount, teamOf, teamOpen, teamPaint, teamToggle, TEAM_MEMBER_NO_SEND };
