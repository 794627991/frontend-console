// Agent Teams 的前端：标题行成员 tab 条与任务管理面板的视图模型（2026-12-07 用户令
// 「三角色不要，完全升级成 Agent Teams」）。
//
// 分三层测，每条带变异对照（把源码改坏一处，断言必须红）：
//   · 视图模型（teampane/model.js，不 import 别的模块）：整模块放进 vm 直接测行为
//   · 渲染层（teampane/pane.jsx 的组件）：对着恶意样本渲染成 HTML 串，守「后端来的值一律当文本画」，
//     外加各块的文字与依赖
//   · 接线（分屏伪 tab 的四个接缝、轮询、拖动、左栏不列成员、切会话即刷、输入卡开关）：读源码钉住，
//     能真跑的（轮询、销毁、拖动）真跑——这几处只有几行，真界面上的表现另由浏览器验证
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { loadSource, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { EVIL, asText, check, selfCheck } from './helpers/html-check.mjs';
import { ev, install, liveDragListeners, Target } from './helpers/fake-dom.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const TEAM = read('web/js/harness/teampanel.js');
const SUB = read('web/js/harness/subpane.js');
const CHAT = read('web/js/harness/chatctl.js');
const SESS = read('web/js/harness/sessions.js');
const MAIN = read('web/js/harness/main.js');
const FOOT = read('web/js/harness/composer/foot.jsx');
const UPPER = read('web/js/harness/composer/upper.jsx');
const { dragable } = await web('core/drag.js');
const { guard } = await web('core/guard.js');

/** 变异对照：把 from 换成 to 必须真的换到（没命中就是测试自己失效了）。 */
const mutateSrc = (src, from, to) => {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return bad;
};
const PURE = read('web/js/harness/teampane/model.js');

const NAMES = ['teamOf', 'teamTabs', 'hasNewMember', 'shouldAutoOpen', 'memberState', 'ctxPct', 'ctxClass',
  'kt', 'ctxText',
  'fmtClock', 'cardView', 'isUnreviewed', 'filterTasks', 'taskDot', 'reviewMark', 'ownerLabel', 'taskDetail',
  'eventLine', 'headText', 'TEAM_FILTERS', 'EVENT_KIND',
  '_hms', '_stamp', '_tline', '_archTitle', '_logSig', 'dayStart', 'cardSig', 'memberSig', 'shellSig', 'mergeOverview'];
const load = (src) => {
  const ctx = {};
  // 模块的 export 前缀去掉就是一段纯声明（上面钉着它不 import 别的模块）；变异后的源码同样处理
  vm.runInNewContext(src.replace(/^export /gm, '') + '\nthis.M = {' + NAMES.join(', ') + '};', ctx);
  return ctx.M;
};
const M = load(PURE);
/** vm 那边造出来的对象原型跟这边不一样：化成本 realm 的普通值再比。 */
const plain = (v) => JSON.parse(JSON.stringify(v));
const id = (n) => (t) => t.id === 'task-' + n;

// ---- 样板：/api/harness/sessions 的三条（负责人、两个成员、一个关了团队的）----
const LEAD = { sid: 'L', title: '开发', team: true, team_root: '', created: 1 };
const W1 = { sid: 'M1', title: 'worker#1', team: true, team_root: 'L', team_name: 'worker#1', created: 3 };
const W2 = { sid: 'M2', title: 'worker#2', team: true, team_root: 'L', team_name: 'worker#2', created: 2 };
const OFF = { sid: 'O', title: '关了团队', team: false, team_root: '', created: 4 };
const OW = { sid: 'OW', title: 'x', team: true, team_root: 'O', team_name: 'x', created: 5 };
const LIST = [LEAD, W1, W2, OFF, OW];

test('视图模型是纯函数：不 import、不碰 DOM、不碰模块状态', () => {
  assert.ok(!/^\s*import\s/m.test(PURE), '视图模型不 import 别的模块（读它的人不用拖家带口）');
  for (const name of ['document', 'window', '_HG', '_sub', 'localStorage', 'fetch(']) {
    assert.ok(!new RegExp('(^|[^\\w.])' + name.replace(/[.(]/g, '\\$&') + '\\b').test(PURE), '标记段里不该出现 ' + name);
  }
});

test('teamOf：当前会话是负责人、成员、关了团队的负责人、还没会话', () => {
  const lead = M.teamOf(LIST, 'L');
  assert.equal(lead.role, 'lead');
  assert.equal(lead.root, 'L');
  assert.equal(lead.leadItem, LEAD);
  assert.deepEqual(lead.members.map(m => m.sid), ['M2', 'M1'], '成员按创建先后，不是列表顺序');

  const mem = M.teamOf(LIST, 'M1');
  assert.equal(mem.role, 'member');
  assert.equal(mem.root, 'L', '成员所属团队的负责人');
  assert.equal(mem.leadItem, LEAD);
  assert.deepEqual(mem.members.map(m => m.sid), ['M2', 'M1'], '同团队的其它成员也带出来');

  const off = M.teamOf(LIST, 'O');
  assert.equal(off.role, 'none');
  assert.equal(off.off, true, '有会话、团队关着');
  assert.deepEqual(off.members.map(m => m.sid), ['OW'], '关了团队，已有的成员会话还在');

  const none = M.teamOf(LIST, null);
  assert.equal(none.role, 'none');
  assert.equal(none.off, false, '还没会话：不显示开关');
  assert.deepEqual(plain(none.members), []);

  // 列表还没到 / 条目是 null：不抛
  assert.equal(M.teamOf(undefined, 'L').role, 'none');
  assert.equal(M.teamOf([null, LEAD], 'L').role, 'lead');

  // 开关不可改的会话（team_locked，如机器人会话）：同「关着团队」，但不给开关、不画 tab 条
  const BOT = { sid: 'B', title: '小助手', team: false, team_locked: true, team_root: '', created: 6 };
  const bot = M.teamOf([BOT, LEAD], 'B');
  assert.equal(bot.role, 'none');
  assert.equal(bot.off, false, '开关不可改：输入卡上不显示开关');
  assert.deepEqual(plain(bot.members), []);
  assert.deepEqual(plain(M.teamTabs(bot)), [], 'tab 条也不画');
  // 对照（变异）：不看 team_locked → 与「关了团队的普通会话」无区别，开关又出现了
  const badLock = load(PURE.replace('if (cur.team_locked)', 'if (false)'));
  assert.equal(badLock.teamOf([BOT], 'B').off, true);

  // 对照（变异）：团队开关不看 → 关了的会话被判成开着，输入卡上不再有开关
  const bad = load(PURE.replace('if (cur.team === false)', 'if (false)'));
  assert.equal(bad.teamOf(LIST, 'O').role, 'lead');
});

test('teamTabs：负责人在先、成员在后；团队关着但还有成员时也画；什么都没有不画', () => {
  const tabs = plain(M.teamTabs(M.teamOf(LIST, 'L')));
  assert.deepEqual(tabs.map(t => [t.sid, t.lead]), [['L', true], ['M2', false], ['M1', false]]);
  assert.equal(tabs[0].label, '负责人', '负责人 tab 不重复会话标题（标题位就在左边；分屏打开时标题行很窄）');
  assert.equal(tabs[0].tip, '开发', '完整标题放进悬浮提示');
  assert.equal(tabs[1].label, 'worker#2', '成员用它在板上的名字');
  assert.deepEqual(plain(M.teamTabs(M.teamOf(LIST, 'M1'))).map(t => t.sid), ['L', 'M2', 'M1'], '站在成员会话里同样看得到整队');
  assert.deepEqual(plain(M.teamTabs(M.teamOf(LIST, 'O'))).map(t => t.sid), ['O', 'OW']);
  assert.deepEqual(plain(M.teamTabs(M.teamOf(LIST, null))), [], '还没会话不画');
  const lonely = { sid: 'P', title: '普通会话', team: false, team_root: '', created: 9 };
  assert.deepEqual(plain(M.teamTabs(M.teamOf([lonely], 'P'))), [], '关了团队又没有成员：不画');
  assert.deepEqual(plain(M.teamTabs(null)), []);
  // 忙闲点：只给在干活的
  assert.deepEqual(plain(M.teamTabs(M.teamOf([{ ...LEAD }, { ...W1, busy: true }], 'L'))).map(t => t.dot), ['', 'run']);
});

test('hasNewMember：只认这次页面加载之后派的成员——历史会话本来就有成员，切过去不弹面板', () => {
  const boot = 1700000000000;
  assert.equal(M.hasNewMember([{ created: boot + 5000 }], boot), true);
  assert.equal(M.hasNewMember([{ created: boot - 1 }], boot), false, '加载之前就在的成员不算');
  assert.equal(M.hasNewMember([{ created: boot - 1 }, { created: boot + 1 }], boot), true, '新加的一个就算');
  assert.equal(M.hasNewMember([{ created: 0 }], boot), false, '旧档案没有创建时间：算老的');
  assert.equal(M.hasNewMember([null, {}], boot), false);
  assert.equal(M.hasNewMember([], boot), false);
  assert.equal(M.hasNewMember(undefined, boot), false);
  // 对照（变异）：不看创建时间 → 历史会话一进来就弹
  const bad = load(PURE.replace('return at > 0 && at >= from;', 'return true;'));
  assert.equal(bad.hasNewMember([{ created: boot - 1 }], boot), true);
});

test('shouldAutoOpen：有了新成员、没弹过、用户没亲手关过才自动展开一次', () => {
  const boot = 1700000000000;
  const team = (members, role = 'lead') => M.teamOf([{ sid: 'L', title: '开发', team: true, team_root: '', created: 1 },
    ...members], 'L');
  const fresh = team([{ sid: 'M1', title: 'w', team: true, team_root: 'L', team_name: 'w', created: boot + 1 }]);
  const old = team([{ sid: 'M1', title: 'w', team: true, team_root: 'L', team_name: 'w', created: boot - 1 }]);
  assert.equal(M.shouldAutoOpen(fresh, {}, {}, boot), true, '这次页面加载之后派的第一个成员');
  assert.equal(M.shouldAutoOpen(old, {}, {}, boot), false, '本来就有成员的历史会话不弹');
  assert.equal(M.shouldAutoOpen(fresh, { L: true }, {}, boot), false, '每个团队只弹一次');
  assert.equal(M.shouldAutoOpen(fresh, {}, { L: true }, boot), false, '用户亲手关过这个团队的面板');
  assert.equal(M.shouldAutoOpen(fresh, { OTHER: true }, { OTHER: true }, boot), true, '别的团队弹过、关过不算');
  const asMember = M.teamOf([{ sid: 'L', title: '开发', team: true, team_root: '', created: 1 },
    { sid: 'M1', title: 'w', team: true, team_root: 'L', team_name: 'w', created: boot + 1 }], 'M1');
  assert.equal(M.shouldAutoOpen(asMember, {}, {}, boot), false, '站在成员会话里不弹');
  assert.equal(M.shouldAutoOpen(M.teamOf(LIST, null), {}, {}, boot), false);
  assert.equal(M.shouldAutoOpen(null, {}, {}, boot), false);
  // 判据里只有「新成员 / 弹过 / 用户关过」三样：切会话、侧边开没开都不参与
  assert.equal(Object.keys(fresh).sort().join(), 'cur,leadItem,members,off,role,root');
  // 对照（变异）——每一条先把那一个条件从源码里拿掉再跑；拿掉了却行为不变，断言就红
  const mutate = (from, to) => { const src = PURE.replace(from, to); assert.notEqual(src, PURE, '变异没有命中：' + from); return load(src); };
  assert.equal(mutate(" && !autoOff[t.root]", "").shouldAutoOpen(fresh, {}, { L: true }, boot), true,
    '不看「用户关过」→ 关掉之后再来新成员又弹');
  assert.equal(mutate(" && !auto[t.root]", "").shouldAutoOpen(fresh, { L: true }, {}, boot), true,
    '不看「弹过」→ 每次列表刷新都弹');
  assert.equal(mutate("fresh && !auto[t.root]", "!auto[t.root]").shouldAutoOpen(old, {}, {}, boot), true,
    '不看「是不是新成员」→ 历史会话一进来就弹');
  assert.equal(mutate("t.role === 'lead' && fresh", "fresh").shouldAutoOpen(asMember, {}, {}, boot), true,
    '不看身份 → 站在成员会话里也弹');
});

test('memberState：在干活 / 手上有活没在干 / 空闲 / 进程不在', () => {
  const tasks = [{ status: 'in_progress', owner: 'worker#1' }, { status: 'pending', owner: 'worker#1' }];
  assert.equal(M.memberState({ name: 'worker#1', busy: true, alive: true }, tasks), 'running');
  assert.equal(M.memberState({ name: 'worker#1', busy: false, alive: true }, tasks), 'idle');
  assert.equal(M.memberState({ name: 'worker#1', busy: false, alive: true }, []), 'free');
  assert.equal(M.memberState({ name: 'worker#1', busy: false, alive: false }, tasks), 'idle', '进程不在也先说它手上有活没干完');
  assert.equal(M.memberState({ name: 'worker#1', busy: false, alive: false }, []), 'gone');
  assert.equal(M.memberState({ name: 'worker#2', busy: false, alive: false }, tasks), 'gone', '别人的任务不算');
  // 对照（变异）：不看在手任务 → 卡着活的成员显示成空闲
  const bad = load(PURE.replace('if (holding) return \'idle\';', ''));
  assert.equal(bad.memberState({ name: 'worker#1', busy: false, alive: true }, tasks), 'free');
});

test('上下文用量：读不到不画；六成转橙、八成转红；K / M 缩写', () => {
  assert.equal(M.ctxPct(0, 500000), 0, '读不到已用就不画');
  assert.equal(M.ctxPct(82000, 0), 0, '读不到窗口就不画');
  assert.equal(M.ctxPct(82000, 500000), 16);
  assert.equal(M.ctxPct(999999999, 500000), 100, '封顶 100');
  assert.equal(M.ctxClass(59), '');
  assert.equal(M.ctxClass(60), 'warn');
  assert.equal(M.ctxClass(80), 'danger');
  assert.equal(M.ctxText(0, 500000), '');
  assert.equal(M.ctxText(82000, 500000), '82K / 500K');
  assert.equal(M.ctxText(1234567, 1000000), '1.2M / 1M');
  assert.equal(M.kt(999), '999');
});

test('fmtClock：分秒 / 时分秒，负数与脏输入不炸', () => {
  assert.equal(M.fmtClock(187), '3:07');
  assert.equal(M.fmtClock(3723), '1:02:03');
  assert.equal(M.fmtClock(9.6), '0:09');
  assert.equal(M.fmtClock(-5), '0:00');
  assert.equal(M.fmtClock(undefined), '0:00');
  assert.equal(M.fmtClock('abc'), '0:00');
});

test('cardView：成员正在处理用户 @ 它下的指示——标题写那一句，不说「还没有分到任务」', () => {
  const label = (n) => n;
  // 用户 @ 成员下的指示不在任务板上（用户：「审核者一直显示还没有分到任务——我明明@了」）
  const v = M.cardView({ name: '审核', busy: true, direct: true, direct_text: '审计一下登录页有没有越权', tool: null },
                       [], false, label);
  assert.equal(v.state, 'running');
  assert.equal(v.title, '处理用户的直接指示：审计一下登录页有没有越权');
  // 这一句排进了它的收件箱、还没轮到：不算在处理
  assert.equal(M.cardView({ name: '审核', busy: false, direct: false, direct_text: '排着的那句' }, [], false, label).title, '');
  // 名下同时有任务：此刻在干的是用户直接下的那一件
  assert.equal(M.cardView({ name: '审核', busy: true, direct: true, direct_text: '看一眼' },
    [{ id: 'task-1', subject: '名下的任务', status: 'in_progress', owner: '审核' }], false, label).title,
    '处理用户的直接指示：看一眼');
  // 摘要没带过来：只有前半句
  assert.equal(M.cardView({ name: '审核', busy: true, direct: true, direct_text: '' }, [], false, label).title,
    '处理用户的直接指示');
  // 负责人卡不吃这一套
  assert.equal(M.cardView({ name: 'lead', busy: true, direct: true, direct_text: 'x' }, [], true, label).title, '');
});

test('对照（变异）：成员卡只认任务板——用户 @ 它下的指示，再忙也显示成「还没有分到任务」', () => {
  const bad = load(mutateSrc(PURE,
    "  const direct = !isLead && who.busy && !!who.direct;\n", '  const direct = false;\n'));
  const label = (n) => n;
  assert.equal(bad.cardView({ name: '审核', busy: true, direct: true, direct_text: '审计一下' }, [], false, label).title, '',
    '变异体：标题是空的，卡片上回落成「还没有分到任务」');
});

test('cardView：卡片上的标题、动作、时长、用量', () => {
  const label = (n) => n;
  const now = 1000000;
  const tasks = [
    { id: 'task-1', subject: '提取寄存器', status: 'in_progress', owner: 'worker#1' },
    { id: 'task-2', subject: '再核对一遍', status: 'in_progress', owner: 'worker#1' },
    { id: 'task-3', subject: '上次的活', status: 'completed', owner: 'worker#1' },
  ];
  const busy = M.cardView({ name: 'worker#1', busy: true, busy_since: now - 187000, tool: { name: 'Read', brief: 'a.py' },
                            ctx_used: 82000, ctx_window: 500000 }, tasks, false, label);
  assert.equal(busy.state, 'running');
  assert.equal(busy.title, '提取寄存器（另 1 个）', '第一个在手的任务，其余计数');
  assert.equal(busy.act, '正在 Read：a.py');
  assert.equal(busy.spin, true);
  assert.equal(busy.since, now - 187000);
  assert.equal(busy.pct, 16);
  assert.equal(busy.ctx, '82K / 500K');

  const idle = M.cardView({ name: 'worker#1', busy: false, alive: true, ctx_used: 0, ctx_window: 500000 },
                          tasks, false, label);
  assert.equal(idle.state, 'idle');
  assert.equal(idle.spin, false);
  assert.equal(idle.since, 0, '没在干活就没有时长');
  assert.equal(idle.ctx, '', '读不到用量就不画');
  assert.match(idle.act, /没在干/);

  const done = M.cardView({ name: 'worker#1', busy: false, alive: true },
                          [tasks[2]], false, label);
  assert.equal(done.state, 'free');
  assert.equal(done.title, '上次的活', '手上有过完成的任务：显示最近那件');
  assert.equal(M.cardView({ name: 'worker#1', busy: false, alive: true }, [], false, label).title, '');

  // 工具名经 label 转写；没工具名 = 正在思考
  assert.equal(M.cardView({ name: 'w', busy: true, tool: { name: 'mcp__harness__team_task_update' } },
                          [], false, (n) => '团队工具').act, '正在 团队工具');
  assert.equal(M.cardView({ name: 'w', busy: true, tool: null }, [], false, label).act, '正在思考');

  // 负责人卡：owner 名是 'lead'，没在干活就是空闲
  const lead = M.cardView({ name: 'lead', busy: false }, [{ status: 'in_progress', owner: 'lead', subject: '自己干' }],
                          true, label);
  assert.equal(lead.state, 'free');
  assert.equal(lead.title, '自己干');
  assert.equal(lead.act, '空闲');
});

test('filterTasks：筛选与排序——进行中 → 待认领（就绪的在前）→ 已完成', () => {
  // 待认领里就绪的编号大：排序要看就绪，不能碰巧按编号对上
  const T = [
    { id: 'task-5', status: 'completed' },
    { id: 'task-4', status: 'pending', ready: true },
    { id: 'task-3', status: 'pending', ready: false },
    { id: 'task-2', status: 'in_progress' },
    { id: 'task-1', status: 'pending', ready: true },
    { id: 'task-9', status: 'deleted' },
    null,
  ];
  const ids = (rows) => plain(rows).map(t => t.id);
  assert.deepEqual(ids(M.filterTasks(T, 'all')), ['task-2', 'task-1', 'task-4', 'task-3', 'task-5']);
  assert.deepEqual(ids(M.filterTasks(T, 'pending')), ['task-1', 'task-4', 'task-3']);
  assert.deepEqual(ids(M.filterTasks(T, 'in_progress')), ['task-2']);
  assert.deepEqual(ids(M.filterTasks(T, 'completed')), ['task-5']);
  assert.deepEqual(ids(M.filterTasks(null, 'all')), []);
  // 对照（变异）：待认领里不看就绪 → 被挡住的 task-3 排到能干的 task-4 前面
  const bad = load(PURE.replace('    || ((b.ready ? 1 : 0) - (a.ready ? 1 : 0))\n', ''));
  assert.deepEqual(plain(bad.filterTasks(T, 'pending')).map(t => t.id), ['task-1', 'task-3', 'task-4']);
});

test('未审核：已完成、没有审核任务或审核没做完；审核任务自己不算', () => {
  const un = [
    { id: 'task-1', status: 'completed', review: 'none' },
    { id: 'task-2', status: 'completed', review: 'waiting' },
    { id: 'task-3', status: 'completed', review: 'pass' },
    { id: 'task-4', status: 'completed', review: 'fail' },
    { id: 'task-5', status: 'completed', review: 'done' },
    { id: 'task-6', status: 'completed', archetype: 'reviewer', review: 'none' },
    { id: 'task-7', status: 'in_progress', review: 'none' },
  ];
  assert.deepEqual(plain(M.filterTasks(un, 'unreviewed')).map(t => t.id), ['task-1', 'task-2']);
  assert.equal(M.isUnreviewed(null), false);
});

test('任务行的点、审核标记、负责人写法', () => {
  assert.equal(M.taskDot({ status: 'in_progress' }), 'run');
  assert.equal(M.taskDot({ status: 'completed' }), 'done');
  assert.equal(M.taskDot({ status: 'pending', ready: true }), '');
  assert.equal(M.taskDot({ status: 'pending', ready: false }), 'blocked');

  assert.deepEqual(plain(M.reviewMark({ archetype: 'reviewer', status: 'in_progress' })), { cls: '', text: '审核任务' });
  assert.deepEqual(plain(M.reviewMark({ archetype: 'reviewer', status: 'completed', verdict: 'pass' })),
                   { cls: 'pass', text: '审核通过' });
  assert.deepEqual(plain(M.reviewMark({ archetype: 'reviewer', status: 'completed', verdict: 'fail' })),
                   { cls: 'fail', text: '审核不通过' });
  assert.match(M.reviewMark({ archetype: 'reviewer', status: 'completed', verdict: '' }).text, /PASS \/ FAIL/);
  // cls 会拼进 class 属性：后端给了枚举以外的值（或脏串）一律不带
  for (const v of ['pass"x onmouseover="alert(1)', 'PASS', 'partial', ' fail', 1, null, undefined]) {
    assert.equal(M.reviewMark({ archetype: 'reviewer', status: 'completed', verdict: v }).cls, '', String(v));
  }
  assert.deepEqual(plain(M.reviewMark({ status: 'completed', review: 'none' })), { cls: 'none', text: '未审核' });
  assert.equal(M.reviewMark({ status: 'completed', review: 'waiting' }).cls, 'wait');
  assert.equal(M.reviewMark({ status: 'completed', review: 'pass' }).cls, 'pass');
  assert.equal(M.reviewMark({ status: 'completed', review: 'fail' }).cls, 'fail');
  assert.equal(M.reviewMark({ status: 'completed', review: 'done' }).cls, 'done');
  assert.deepEqual(plain(M.reviewMark({ status: 'in_progress' })), { cls: '', text: ''}, '还没完成的任务没有审核标记');

  assert.equal(M.ownerLabel({ owner: null }), '未指派');
  assert.equal(M.ownerLabel({ owner: 'lead' }), '负责人');
  assert.equal(M.ownerLabel({ owner: 'worker#1' }), 'worker#1');
});

test('展开的任务里列什么：说明 / 原型 / 写范围 / 依赖（带任务名）/ 结论 / 汇报', () => {
  const all = [
    { id: 'task-1', subject: '先做的事' },
    { id: 'task-2', subject: '提取寄存器', description: '从文档提取', archetype: 'worker', write_scopes: ['src/a', 'src/b'],
      blocked_by: ['task-1', 'task-404'], result: '做完了', reports: [{ at: 5, by: 'worker#1', text: '进行到一半' }] },
    { id: 'task-3', subject: '空的' },
  ];
  const rows = plain(M.taskDetail(all[1], all));
  assert.deepEqual(rows.map(r => r.k), ['说明', '建议原型', '写范围', '依赖', '结论', '汇报']);
  assert.equal(rows[3].v, 'task-1 先做的事；task-404', '依赖带上任务名；找不到的只写编号');
  assert.equal(rows[5].by, 'worker#1');
  assert.equal(rows[5].at, 5);
  assert.deepEqual(plain(M.taskDetail(all[2], all)), []);
  assert.deepEqual(plain(M.taskDetail(all[2], null)), []);
});

test('流水的一行与面板头部的一句话', () => {
  assert.equal(M.eventLine({ seq: 1, at: 1, kind: 'create', actor: 'lead', task: 'task-1', text: '提取寄存器' }),
               '负责人 任务 #1 建了任务：提取寄存器');
  assert.equal(M.eventLine({ kind: 'spawn', actor: 'lead', text: 'worker#1（实施）' }), '负责人 拉起了成员：worker#1（实施）');
  assert.equal(M.eventLine({ kind: 'member_removed', actor: 'system', text: 'worker#1' }), '系统 移除了成员：worker#1');
  assert.equal(M.eventLine({ kind: 'complete', actor: 'worker#1', task: 'task-3', text: '做完了' }),
               'worker#1 任务 #3 完成了任务：做完了');
  assert.equal(M.eventLine({ kind: 'whatever', actor: 'x' }), 'x whatever', '不认识的种类原样给');
  // 种类名恰好是对象原型上的键（toString 这类）：只有表里自己登记过的才算认得
  for (const k of ['toString', 'constructor', 'valueOf', 'hasOwnProperty', '__proto__']) {
    assert.equal(M.eventLine({ kind: k, actor: 'x' }), 'x ' + k, '原型链上的键不算认得：' + k);
    assert.equal(M.eventLine({ kind: k, actor: 'system', text: '坏了' }), '系统 ' + k + '：坏了', '照不认识的种类办：' + k);
  }
  // 对照（变异）：换回 `in`，原型链上的东西被当成动作名画出来
  const onChain = mutateSrc(PURE, 'Object.prototype.hasOwnProperty.call(EVENT_KIND, e.kind)', 'e.kind in EVENT_KIND');
  for (const k of ['toString', 'constructor', 'valueOf', 'hasOwnProperty', '__proto__']) {
    assert.notEqual(load(onChain).eventLine({ kind: k, actor: 'x' }), 'x ' + k, '拿掉自有键判定，' + k + ' 就被认成动作了');
  }
  assert.ok(String(load(onChain).eventLine({ kind: 'toString', actor: 'x' })).includes('function toString'));
  assert.equal(M.eventLine(null), '');
  // 岗位就位 / 没就位成：后端给的 text 已经是完整的一句话（「审核」岗已就位），前面不再接动作
  assert.equal(M.eventLine({ kind: 'muster', actor: 'system', text: '「审核」岗已就位' }), '系统 「审核」岗已就位');
  assert.equal(M.eventLine({ kind: 'muster_blocked', actor: 'system', text: '编队没能全就位（在干活的成员到了上限）' }),
    '系统 编队没能全就位（在干活的成员到了上限）');
  assert.equal(M.eventLine({ kind: 'muster', actor: 'system' }), '系统', '没有 text 就只剩是谁');
  // 岗位自动接 / 没接成、用户 @ 成员、成员答复用户：后端给的 text 同样是完整的一句话；
  // 直达的 actor 是 user（后端 types.USER），面板上写「用户」
  assert.equal(M.eventLine({ kind: 'dispatch', actor: 'system', task: 'task-1', member: '审核',
    text: '「审核」岗自动接了这个任务' }), '系统 任务 #1 「审核」岗自动接了这个任务');
  assert.equal(M.eventLine({ kind: 'dispatch_blocked', actor: 'system', task: 'task-2', member: '审核',
    text: '「审核」岗没能接下这个任务：任务 task-2 已被别人改过' }),
    '系统 任务 #2 「审核」岗没能接下这个任务：任务 task-2 已被别人改过');
  assert.equal(M.eventLine({ kind: 'direct', actor: 'user', text: '→ 「审核」：看一下登录页' }),
    '用户 → 「审核」：看一下登录页');
  assert.equal(M.eventLine({ kind: 'reply', actor: '审核', member: '审核', text: '答复了用户：没有越权' }),
    '审核 答复了用户：没有越权');
  // 对照（变异）：这四种没登记进 EVENT_KIND，种类名会原样插在句子前面
  const unlisted2 = mutateSrc(PURE, "dispatch: '', dispatch_blocked: '', direct: '', reply: '',", '');
  assert.equal(load(unlisted2).eventLine({ kind: 'dispatch', actor: 'system', task: 'task-1',
    text: '「审核」岗自动接了这个任务' }), '系统 任务 #1 dispatch：「审核」岗自动接了这个任务');
  // 对照（变异）：actor 是 user 的那一支拿掉，会原样显示成英文
  const noUser = mutateSrc(PURE, "    : e.actor === 'user' ? '用户' : (e.actor || '?');", "    : (e.actor || '?');");
  assert.equal(load(noUser).eventLine({ kind: 'direct', actor: 'user', text: '→ 「审核」：看一下' }),
    'user → 「审核」：看一下');
  // 对照（变异）：这两种没登记进 EVENT_KIND，种类名会原样插在句子前面
  const unlisted = mutateSrc(PURE, "muster: '', muster_blocked: '',", '');
  assert.equal(load(unlisted).eventLine({ kind: 'muster', actor: 'system', text: '「审核」岗已就位' }), '系统 muster：「审核」岗已就位');
  assert.equal(load(unlisted).eventLine({ kind: 'muster', actor: 'system' }), '系统 muster');

  assert.equal(M.headText([], {}), '还没有成员');
  assert.equal(M.headText([{ busy: false }], {}), '1 个成员，都没在干活');
  assert.equal(M.headText([{ busy: true }, { busy: false }, { busy: true }], { active: 6 }),
               '3 个成员，2 个在干活，同时在干活的上限 6');
  assert.equal(M.headText(null, null), '还没有成员');
  // 对照（变异）：头部不数在干活的 → 用户看不出有几个人在跑
  const bad = load(PURE.replace('ms.filter(m => m && m.busy).length', '0'));
  assert.equal(bad.headText([{ busy: true }], {}), '1 个成员，都没在干活');
});

// ---------------------------------------------------------------- 接线

test('分屏伪 tab 的四个接缝：常量、伪 tab 判据、宽度档位、tab 条画法', () => {
  assert.match(SUB, /const _SUB_TEAM = '__team__';/);
  assert.match(SUB, /function _subIsPseudo\(t\) \{[\s\S]{0,260}_SUB_TEAM\) return true;/, '任务管理算伪 tab');
  assert.match(SUB, /if \(a === _SUB_TEAM\) return 'hg-subpane-team-pct';/);
  assert.match(SUB, /k === 'hg-subpane-team-pct' \? 44 : 50\)/, '默认 44%');
  assert.match(SUB, /_k === 'hg-subpane-team-pct' \? 760/, '超宽屏 cap 760');
  assert.match(SUB, /\[_SUB_DYN, _SUB_DIR, _SUB_DOCOPEN, _SUB_TEAM\]\.filter/, '固定序：动态 → 目录 → 打开文件 → 任务管理');
  assert.match(SUB, /t !== _SUB_DOCOPEN && t !== _SUB_TEAM\)\);/, '其余 tab 不重复出现');
  assert.match(SUB, /t === _SUB_TEAM \? ' team'/);
  assert.match(SUB, /t === _SUB_TEAM \? \(ICO16\.users/, '图标用 ICO16');
  assert.match(SUB, /export \{ _sub, _SUB_DIR, _SUB_DYN, _SUB_AIBR, _SUB_DOCA, _SUB_DOCU_PREFIX, _SUB_DOCOPEN, _SUB_TEAM, _subIsPseudo \};/,
               '常量导出给 teampanel.js');
  // 对照（变异）：档位不认任务管理 → 落到子代理实况的宽档（50% / cap 620）
  const key = cutFn(SUB, 'function _subPanePctKey(tid)');
  assert.ok(!/[^_]__team__/.test(key), '判据用常量，不手抄 tid');
});

test('输入卡、标题行成员 tab 条的容器、布线都在 main.js；teampanel.js 顶层只声明', () => {
  assert.ok(read('web/js/harness/page/frame.jsx').includes('<div className="hg-mtabs" data-hg-mtabs style={{ display: \'none\' }}><TeamTabs store={store} on={on} /></div>'),
    '骨架（page/frame.jsx）里找不到成员 tab 条的槽');
  // 成员说明在输入卡的头里（React 画的）：有没有、写什么看 _HG.memberTag；「回负责人」的点击经 pageOn 交进去
  assert.match(UPPER, /\{tag \? \(\n\s+<span className="hg-member-tag" data-hg-membertag onClick=\{on\.memberBack\}/);
  assert.match(MAIN, /\n\s+memberBack: \(\) => teamBack\(\),\n/);
  assert.match(MAIN, /import \{ teamBack, teamMount, teamOf, teamOpen, teamToggle \} from '\.\/teampanel\.js';/);
  // 成员 tab 条也是 React 画的（composer/topbar.jsx 的 TeamTabs，订阅界面状态仓库里的 teamTabs）：点 tab 切会话、
  // 点「任务管理」开面板，都经 pageOn 交进去
  const TOPBAR = read('web/js/harness/composer/topbar.jsx');
  assert.match(TOPBAR, /export function TeamTabs\(\{ store, on \}\) \{\n  const tabs = useUi\(store, 'teamTabs'\);/);
  assert.match(TOPBAR, /onClick=\{\(\) => \{ if \(!x\.on\) on\.teamPick\(x\.sid\); \}\}/, '点 tab：不是当前这个才切');
  assert.match(TOPBAR, /<button className="hg-mtab hg-mtab-panel" data-hg-team-panel\n\s+title="[^"\n]*" onClick=\{on\.teamPanel\}>/);
  assert.match(MAIN, /\n\s+teamPick: \(sid\) => switchTo\(sid\),\n\s+teamPanel: \(\) => teamOpen\(\),\n/);
  // 团队开关按钮在底部一行里（React 画的）：有没有、开还是关看 _HG.teamBtn
  assert.match(FOOT, /\{teamBtn \? \(\n\s+<button className=\{'hg-chip hg-chip-ico' \+ \(teamBtn\.off \? ' off' : ''\)\} data-hg-team title=\{teamBtn\.tip\}/);
  // teamOf 也从这里走：@ 候选下拉要知道当前会话在团队里的位置（见 team-direct.test.mjs）；
  // 团队开关的点击经 pageOn 交给那颗钮
  assert.match(MAIN, /\n\s+team: \(\) => teamToggle\(\),\n/);
  assert.match(MAIN, /\n  teamMount\(\);\n/, '面板 DOM 就位后布线');
  // 顶层只声明：登记伪 tab 重建、布线都在函数里（缩进两格），不在模块顶层。
  // 允许的顶层行：import（含续行）、注释（// 与 /* * */）、const / let / function、
  // 它们的右花括号、export
  const body = TEAM.replace(/^import[^\n]*\n/gm, '').replace(/^\/\/[^\n]*\n/gm, '');
  for (const line of body.split('\n')) {
    if (/^\S/.test(line) && !/^(const |let |async |function |export |\/|\*|\})/.test(line)) {
      assert.fail('teampanel.js 顶层出现了语句：' + line.slice(0, 80));
    }
  }
  assert.match(TEAM, /\n  _subPseudoOnRebuild\(_SUB_TEAM, _restore\);\n/, '登记在 teamMount 里');
  assert.match(TEAM, /onDestroy: _stopPoll/, '切会话清场 / 关 tab 时停轮询');
  assert.match(TEAM, /\n  _sub\.manual = true;/, '在看的面板回合终结不自动收');
  // 自动展开的判据在视图模型里（shouldAutoOpen，上面有行为与变异对照）；这里只钉接线：
  // 不在切会话的那一步做，且不再借 subpane 那张「切走那一刻窗格开没开」的表
  const paint = cutFn(TEAM, 'function teamPaint(fromSwitch)');
  assert.match(paint, /if \(!fromSwitch && shouldAutoOpen\(t, _T\.auto, _T\.autoOff, _T\.bootAt\)\) \{\n    _T\.auto\[t\.root\] = true;\n    teamOpen\(\);\n  \}/);
  assert.ok(!/_subUserOpenGet|_subUserOpenBySid/.test(TEAM), '用户切走过一次的会话也要弹得出来：不读侧边那张表');
  // 「用户关过面板」在面板被销毁那一刻当场记（_stopPoll；来路怎么分、行为见渲染层那一条）。
  // 不再用「先记待定、等 teamPaint 结算」：关了页签赶在下一次列表刷新之前切会话的话，
  // 待定标记会被切会话这一步冲掉，用户关过这件事就丢了
  assert.ok(!/_T\.killed/.test(TEAM), '待定标记不在了');
  assert.match(cutFn(TEAM, 'function _stopPoll()'), /if \(!_sub\.resetting && _T\.root\) _T\.autoOff\[_T\.root\] = true;/,
               '面板被销毁时当场记：不是切会话清场的来路才算用户关过');
  assert.match(cutFn(TEAM, 'function teamMount()'), /_T\.bootAt = Date\.now\(\);\n  _T\.auto = \{\};\n  _T\.autoOff = \{\};/,
               '加载时刻、两个「弹过没有」在布线时记');
  // 对话页关掉再开时 teamMount 会再跑：回到前台的监听带销毁信号，重建时先作废上一次的，不在 document 上叠着挂
  assert.match(cutFn(TEAM, 'function teamMount()'), new RegExp(
    'if \\(_T\\.visAc\\) _T\\.visAc\\.abort\\(\\);\\n' +
    '  _T\\.visAc = new AbortController\\(\\);\\n' +
    '  document\\.addEventListener\\(\'visibilitychange\', \\(\\) => \\{\\n' +
    '    if \\(!document\\.hidden && _T\\.sc && _paneShown\\(\\) && _T\\.poll\\) _T\\.poll\\.poke\\(\\);\\n' +
    '  \\}, \\{ signal: _T\\.visAc\\.signal \\}\\);'),
    '页面回到前台立刻补一拍，不等下一个两秒；重建时先作废上一次的监听');
  // 发送键怎么画（成员会话不忙时置灰，提示与辅助技术那一层）看 _HG.teamMember：组件按它和忙闲派生（composer/foot.jsx）
  assert.match(paint, /const member = t\.role === 'member';\n/);
  assert.match(paint, /d\.card\.classList\.toggle\('hg-team-member', member\);\n  if \(nodes\.input\) nodes\.input\.disabled = member;\n/,
    '输入卡置灰、输入框禁用');
  assert.match(paint, /_HG\.teamMember = member;\n/, '成员会话的标记交进界面状态仓库');
  assert.ok(!/_hgSendBtn/.test(TEAM), '发送键不再由这里直接改：旧引用会写到已经不在页面上的节点');
  // 看着面板切到同团队的另一个会话：面板跟过去（切到别的团队不跟）
  assert.match(paint, /const follow = !!\(fromSwitch && _T\.reopen && t\.root === _T\.root\);\n  _T\.reopen = false;\n/,
               '先比后更缓存的 root，标记只消费一次');
  assert.match(paint, /if \(_T\.root !== t\.root\) teamStore\.set\(\{ open: \{\} \}\);\n  _T\.root = t\.root;/,
               '任务号每块板各自从 task-1 起编：展开状态不带去别的团队');
  assert.match(paint, /if \(follow\) \{ _T\.auto\[t\.root\] = true; teamOpen\(\); return; \}/);
  const stop = cutFn(TEAM, 'function _stopPoll()');
  assert.match(stop, /_T\.reopen = _paneShown\(\);\n  if \(_T\.reopen\) timeout\(\(\) => \{ _T\.reopen = false; \}, 0\);/,
               '清场那一刻正被看着才记（_paneShown 自己看激活页）；关 tab 那条路没人消费，下一个宏任务作废');
  assert.match(TEAM, /export \{ teamBack, teamMount, teamOf, teamOpen, teamPaint, teamToggle \};\s*$/);
});

test('左栏不列成员会话；列表每次刷新、切会话之后都刷一次成员 tab 条', () => {
  // 过滤只有一处：composer/side-model.js 的 sideGroups（纯函数，行为见 tests/js/side-list.test.mjs）。
  // 成员会话只出现在标题行的 tab 条上
  const SIDE = read('web/js/harness/composer/side-model.js');
  assert.match(SIDE, /const items = \(Array\.isArray\(list\) \? list : \[\]\)\.filter\(\(s\) => !!s && !s\.team_root && \(!k \|\|/,
    '左栏的过滤条件不在了：成员会话会在左栏和 tab 条各出现一次');
  assert.ok(!/team_root/.test(CHAT), 'chatctl.js 不再自己过滤列表');
  const refresh = cutFn(SESS, 'async function refreshSessions(live)');
  assert.match(refresh, /try \{ teamPaint\(\); \} catch \(_\) \{\}\n/, '列表落地之后要对一次（成员的忙闲、有没有成员）');
  const sw = cutFn(SESS, 'async function switchTo(sid, keepInput)');
  // 排在后面的重建步骤之前（它们万一抛错，这一步已经做过）
  assert.match(sw, /\n    \/\/ Agent Teams[^\n]*\n[\s\S]{0,320}try \{ teamPaint\(true\); \} catch \(_\) \{\}\n/,
               '切会话后成员 tab 条与输入卡立刻对上');
  const at = sw.indexOf('teamPaint(true)');
  assert.ok(at > 0 && at < sw.indexOf('V4Main.switch(sid, keepInput);'), '排在会话内容重建之前');
  assert.match(SESS, /import \{ teamPaint \} from '\.\/teampanel\.js';/);
});

test('成员会话上拦下一次发送：按要发的那个会话判，附件清掉、当场说明原因', () => {
  const FN = cutFn(CHAT, 'function sendRefusedByTeam(sid)');
  const run = (src, sid, atts, arg) => {
    const log = [];
    const hg = { sessions: LIST, sid, atts, attsBy: { [sid]: atts } };
    const ctx = { _HG: hg, teamOf: M.teamOf, TEAM_MEMBER_NO_SEND: '成员会话只听负责人的',
      clearAtts: () => { log.push('clear'); hg.atts = []; },
      showBanner: (m, ms, err) => log.push([m, ms, err]) };
    vm.runInNewContext(src + '\nthis.f = sendRefusedByTeam;', ctx);
    return { r: ctx.f(arg), log, atts: hg.atts, kept: Object.keys(hg.attsBy) };
  };
  const two = [{ path: 'a.png' }, { path: 'b.txt' }];
  const m = run(FN, 'M1', two);
  assert.deepEqual(m, { r: true, log: ['clear', ['成员会话只听负责人的', 3000, true]], atts: [], kept: [] },
    '成员：拦下、附件清掉（连按会话暂存的那份）、提示');
  assert.deepEqual(run(FN, 'M1', []).log, [['成员会话只听负责人的', 3000, true]], '没有附件就不动附件');
  for (const sid of ['L', 'O', 'OW2', null]) {          // 负责人、关了团队的普通会话、没有这个会话、还没会话
    const x = run(FN, sid, two);
    assert.deepEqual(x, { r: false, log: [], atts: two, kept: [String(sid)] }, '不是成员：' + sid);
  }
  // dispatch 传的是要发的那个会话：当前停在负责人上，要发的却是成员——照样拦
  assert.equal(run(FN, 'L', [], 'M1').r, true);
  assert.equal(run(FN, 'M1', [], 'L').r, false, '当前是成员、要发的是别的会话：不拦');
  assert.equal(run(FN, 'M1', [], undefined).r, true, 'sid 不传就是当前会话');
  // 对照（变异）：不认成员了，同一条断言必须红
  const bad = FN.replace(".role !== 'member'", ".role !== 'nobody'");
  assert.notEqual(bad, FN, '变异没有命中');
  assert.equal(run(bad, 'M1', two).r, false);
});

test('拦在每一条上行路径上：send 入口、重发入口、dispatch 汇合点，都排在排队与分发之前', () => {
  const sendFn = cutFn(CHAT, 'async function send()');
  const refuseFirst = (src) => {
    const i = src.indexOf('if (sendRefusedByTeam()) return;');
    const q = src.indexOf('queuePush('), d = src.indexOf('dispatch(');
    return i > 0 && i < q && i < d;
  };
  assert.equal(refuseFirst(sendFn), true, 'send：拦在「忙时改成排队」与分发之前');
  assert.match(sendFn, /if \(_HG\.busy\) \{\n\s+queuePush\(/, '忙时的分支还是排队（别的会话不受影响）');
  // 对照（变异）：把拦截挪到排队之后（只剩 dispatch 兜底），同一个判据必须报
  const moved = sendFn.replace('if (sendRefusedByTeam()) return;', '')
    .replace('dispatch(text, images, files, true, atts);', 'if (sendRefusedByTeam()) return;\n    dispatch(text, images, files, true, atts);');
  assert.ok(moved.includes('if (sendRefusedByTeam()) return;'), '变异没有命中：拦截要真的挪过去，不是删掉了事');
  assert.equal(refuseFirst(moved), false);
  assert.equal(refuseFirst(sendFn.replace('if (sendRefusedByTeam()) return;', '')), false, '删掉拦截也要报');

  const resend = MAIN.slice(MAIN.indexOf('    msgResend(row) {'), MAIN.indexOf('    msgEdit(row) {'));
  assert.equal(refuseFirst(resend), true, '气泡上的重发：不经 send，忙时直接进排队账本，自己要拦');
  assert.equal(refuseFirst(resend.replace('if (sendRefusedByTeam()) return;', '')), false);
  assert.match(MAIN, /import \{[^}]*\bsendRefusedByTeam\b[^}]*\} from '\.\/chatctl\.js';/);

  const dispatchFn = cutFn(CHAT, 'async function dispatch(text, images, files, restoreInput, atts)');
  const at = dispatchFn.indexOf('if (sendRefusedByTeam(sid)) return false;');
  assert.ok(at > dispatchFn.indexOf('if (!sid) { undo(); return false; }') && at < dispatchFn.indexOf("fetch('/api/harness/send'"),
    'dispatch：会话号定下来之后、发请求之前（拿要发的那个会话判）');
  assert.equal(dispatchFn.split('if (sendRefusedByTeam(sid)) return false;').length, 2, '只拦一次');
  assert.match(CHAT, /export \{ send, sendRefusedByTeam, slashMenuUpdate, slashPick, stopGen \};/);
  assert.match(TEAM, /import \{ _HG \} from '\.\/base\.js';\n/, 'teampanel.js（宿主）只从界面状态模块取 _HG');
  assert.match(read('web/js/harness/base.js'), /const TEAM_MEMBER_NO_SEND = '[^']*负责人[^']*';/);

  // 鼠标这一侧：底栏整排置灰（⋯ 菜单里的「添加附件」「截图标注」也在内），发送键只在不忙时置灰
  const CSS = read('web/style/harness.css');
  const grey = CSS.match(/\.hg-input-card\.hg-team-member \.hg-chip\[data-hg-att\][^{]*\{ opacity: \.45; pointer-events: none; \}/);
  assert.ok(grey, '置灰清单不在了');
  for (const sel of ['data-hg-att', 'data-hg-snip', 'data-hg-skill', 'data-hg-mcp', 'data-hg-think', 'data-hg-model',
    'data-hg-more', 'data-hg-perm'])
    assert.ok(grey[0].includes('.hg-input-card.hg-team-member .hg-chip[' + sel + ']'), '置灰清单缺 ' + sel);
  assert.match(CSS, /\.hg-input-card\.hg-team-member \.hg-send:not\(\.stop\) \{ opacity: \.45; pointer-events: none; \}/);
  assert.ok(!/\.hg-input-card\.hg-team-member \.hg-send \{/.test(CSS), '成员干活时的发送键是「停止」，不能置灰');
  assert.match(MAIN, /const pageOn = \{\n\s+send: \(\) => \{ _HG\.busy \? stopGen\(\) : send\(\); \},\n/);
});

test('团队开关按钮怎么画归 _HG.teamBtn：负责人会话上有；自己把团队关了的，切回去也留着；teamMount 不去找那颗钮', () => {
  const paint = cutFn(TEAM, 'function teamPaint(fromSwitch)');
  const lines = /(const btn = [^\n]+\n\s+const was = _HG\.teamBtn;\n\s+if \([^\n]+_HG\.teamBtn = btn;)/.exec(paint);
  assert.ok(lines, 'teamPaint 里找不到算团队开关按钮、写 _HG.teamBtn 的那三行');
  const ON = '开着的提示', OFF = '关着的提示';
  const make = (src) => new Function('t', 'TEAM_OFF_TIP', 'TEAM_ON_TIP', '_HG', src + '\nreturn _HG.teamBtn;');
  const derive = make(lines[1]);
  const o = {};
  const first = derive({ role: 'lead', off: false }, OFF, ON, o);
  assert.deepEqual(first, { off: false, tip: ON }, '负责人会话：有钮，开着');
  assert.equal(derive({ role: 'lead', off: false }, OFF, ON, o), first,
    '内容没变：还是原来那个对象（每两秒换一个新对象的话，仓库每拍通知一次，底部那一行与面板的头跟着白重画）');
  assert.deepEqual(derive({ role: 'lead', off: true }, OFF, ON, o), { off: true, tip: OFF }, '自己关了团队：有钮，弱化');
  assert.notEqual(o.teamBtn, first, '内容变了：换新的');
  assert.deepEqual(derive({ role: 'member', off: true }, OFF, ON, o), { off: true, tip: OFF }, '关着团队的成员会话：也留着');
  assert.equal(derive({ role: 'member', off: false }, OFF, ON, o), null, '其余会话：没有这颗钮');
  assert.equal(derive({ role: 'member', off: false }, OFF, ON, o), null, '还是没有：不抛');
  assert.equal(derive({ role: 'lead', off: false }, OFF, ON, o).off, false, '从没有到有');
  // 对照（变异）：谁都画
  const cond = "t.role === 'lead' || t.off";
  assert.ok(lines[1].includes(cond), '对照的基准串过时了');
  const all = make(lines[1].replace(cond, 'true'));
  assert.notEqual(all({ role: 'member', off: false }, OFF, ON, o), null, '变异体：成员会话上也有开关');
  // 对照（变异）：内容没变也每次写（每拍都是新对象）
  const always = make(mutateSrc(lines[1], /if \([^\n]+_HG\.teamBtn = btn;/, '_HG.teamBtn = btn;'));
  const o2 = {};
  const a1 = always({ role: 'lead', off: false }, OFF, ON, o2), a2 = always({ role: 'lead', off: false }, OFF, ON, o2);
  assert.notEqual(a1, a2, '变异体：内容没变也换了引用');
  // teamMount 不再去找那颗钮与成员说明：它们是 React 挂载之后才有的，建面板那一刻还不在（查不到会让整个布线被跳过）
  const mount = cutFn(TEAM, 'function teamMount()').replace(/\/\/[^\n]*/g, '');
  assert.ok(!mount.includes("querySelector('[data-hg-team]')") && !/\bd\.btn\b/.test(mount), '还在找团队开关按钮');
  assert.ok(!/\bd\.tag\b/.test(TEAM), 'teampanel.js 不再直接改成员说明那个节点');
  assert.match(paint, /const tag = member \? \{ name: [^\n]+\n\s+archetype: [^\n]+\n\s+lead: [^\n]+\} : null;/,
    '成员标记是结构（名字、原型、负责人），怎么画归组件（composer/upper.jsx 的 Head）');
  assert.match(mount, /if \(!d\.mtabs \|\| !d\.top \|\| !d\.card\) \{ _T\.dom = null; return; \}/);
});

test('teamPaint：成员 tab 条与成员说明交进界面状态仓库——没变不换引用，变了才换', () => {
  const paint = cutFn(TEAM, 'function teamPaint(fromSwitch)');
  const args = (fn, HG, T) => new Function('_HG', '_T', 'nodes', 'teamOf', 'teamTabs', 'shouldAutoOpen', 'teamOpen', 'teamStore',
    'TEAM_ON_TIP', 'TEAM_OFF_TIP', fn + '\nreturn teamPaint;')(HG, T, { input: null }, M.teamOf, M.teamTabs, () => false, () => {}, { set() {} }, '开', '关');
  const world = () => {
    const HG = { sid: 'L', sessions: LIST, teamTabs: [], memberTag: null };
    const T = { dom: { mtabs: { style: {} }, top: { classList: { toggle() {} } }, card: { classList: { toggle() {} } } },
      root: '', sig: '', auto: {}, autoOff: {}, bootAt: 1e12, reopen: false };
    return { HG, T, run: args(paint, HG, T) };
  };
  const w = world();
  w.run();
  const tabs0 = w.HG.teamTabs, tag0 = w.HG.memberTag;
  assert.deepEqual(plain(tabs0).map((x) => x.sid), ['L', 'M2', 'M1'], '负责人在先、成员按创建先后');
  assert.deepEqual([tabs0[0].on, tabs0[1].on, tabs0[0].lead], [true, false, true], '当前会话高亮、负责人带标记');
  assert.equal(tag0, null, '负责人会话上没有「团队成员会话 · …」那条说明');
  assert.equal(w.HG.teamMember, false);
  w.run(); w.run();
  assert.equal(w.HG.teamTabs, tabs0, '没变：不换引用（换了仓库就通知、tab 条就重画）');
  assert.equal(w.HG.memberTag, tag0);
  w.HG.sessions = LIST.map((s) => (s.sid === 'M1' ? { ...s, busy: true } : s));
  w.run();
  assert.notEqual(w.HG.teamTabs, tabs0, '成员忙闲变了：换');
  assert.deepEqual(plain(w.HG.teamTabs).map((x) => x.dot), ['', '', 'run']);
  assert.equal(w.HG.memberTag, null, '还是负责人会话：说明照旧没有');
  // 切到成员会话：说明换成「是谁的成员」，当前 tab 跟着换，输入卡的成员标记置真
  w.HG.sid = 'M1';
  w.run();
  const tag1 = w.HG.memberTag;
  assert.deepEqual(tag1, { name: 'worker#1', archetype: '', lead: '开发' }, '成员会话上的说明：是哪个成员、归谁负责');
  w.run();
  assert.equal(w.HG.memberTag, tag1, '成员说明没变：不换引用');
  assert.deepEqual(plain(w.HG.teamTabs).map((x) => x.on), [false, false, true]);
  assert.equal(w.HG.teamMember, true);
  assert.deepEqual(w.HG.teamBtn, null, '成员会话（团队开着）：输入卡上没有团队开关');
  // 对照（变异）：不按签名、每次都换
  const b = world();
  const bad = args(mutateSrc(paint, 'if (_T.sig !== sig) {', 'if (true) {'), b.HG, b.T);
  bad();
  const b1 = b.HG.teamTabs;
  bad();
  assert.notEqual(b.HG.teamTabs, b1, '变异体：没变也换引用');
});

test('团队开关：关的时候有成员在干活要先确认，再带 force 重发', () => {
  const fn = cutFn(TEAM, 'async function teamToggle()');
  assert.match(fn, /if \(j && j\.confirm\) \{[\s\S]*_ddConfirm\('关闭团队'[\s\S]*return await _mode\(sid, false, true\);/,
    'return 的是 await 过的结果：finally 里的在途标记要等这次切换真的做完才清');
  assert.match(fn, /if \(t\.off\) return await _mode\(sid, true\);/, '关着的 → 开');
  assert.match(fn, /t\.role === 'member'\) \{ showBanner\('团队开关在负责人的会话上'/, '成员会话上没有开关');
  assert.match(fn, /if \(t\.cur\.team_locked\) \{ showBanner\('这个会话不能开团队'/, '开关不可改的会话：不发请求');
  // 连点不重复发：在途标记从发请求之前一直留到这一轮结束（开、关、确认框与带 force 的重发都算在里头）
  const guarded = (src) => {
    const p = (re) => src.search(re);
    return p(/if \(_T\.switching\) return;/) < p(/_T\.switching = true;/) &&
      p(/_T\.switching = true;/) < p(/if \(t\.off\) return await _mode\(sid, true\);/) &&
      p(/_T\.switching = true;/) < p(/await fetch\(_MODE/) &&
      p(/await fetch\(_MODE/) < p(/finally \{\n    _T\.switching = false;/);
  };
  assert.equal(guarded(fn), true, '在途标记：查 → 置位 → 发请求（开、关两条路都在后面）→ finally 里清，顺序不许乱');
  // 对照（变异）：开团队那条挪回置位之前（原来只守了关团队那一条），同一个判据必须报
  const unguarded = fn.replace('  if (t.off) return await _mode(sid, true);\n', '')
    .replace('  _T.switching = true;\n', '  if (t.off) return await _mode(sid, true);\n  _T.switching = true;\n');
  assert.notEqual(unguarded, fn, '变异没有命中');
  assert.equal(guarded(unguarded), false);
  const mode = cutFn(TEAM, 'async function _mode(sid, on, force)');
  assert.match(mode, /force \? \{ sid, on, force: true \} : \{ sid, on \}/);
  const after = cutFn(TEAM, 'async function _afterMode(j, on)');
  assert.match(after, /await refreshSessions\(\);\n  teamPaint\(true\);/, '切换成功后重拉列表再对界面');
  assert.match(after, /showBanner\(\(j && j\.err\) \|\|/, '失败要出声');
});

test('面板：面板可见才轮询、在途不叠、一拍最多等 8 秒、随销毁信号停；面板只读（没有任何写任务板的请求）', () => {
  assert.match(TEAM, /const POLL_MS = 2000;/);
  assert.match(TEAM, /const POLL_TIMEOUT_MS = 8000;/);
  assert.match(TEAM, /import \{ poller \} from '\.\.\/core\/poll\.js';/, '轮询只走公共件');
  assert.ok(!/_T\.pollReq|_T\.inflight|setInterval\(|clearInterval\(/.test(TEAM), '没有自带的在途标记与定时器');
  const start = cutFn(TEAM, 'function _startPoll()');
  assert.match(start, /_T\.poll = poller\(\(live\) => _poll\(live\), \{\n    ms: POLL_MS,\n    immediate: !s\.data \|\| !!s\.errAt,\n    visible: \(\) => _paneShown\(\) && !document\.hidden,\n    maxWait: POLL_TIMEOUT_MS,\n    signal: _T\.ac\.signal,\n  \}\);/,
    '窗格关着 / 面板不在场 / 页面不可见（窗口最小化、切到后台）都不发请求；手里没数据或上一拍没读到时第一拍立刻发');
  assert.match(start, /if \(_T\.poll\) \{ _T\.poll\.poke\(\); return; \}/, '已在跑：立刻补一拍（不叠发归轮询器）');
  const poll = cutFn(TEAM, 'async function _poll(live)');
  assert.match(poll, /\/api\/harness\/team\/overview\?sid=' \+ encodeURIComponent\(sid\)/);
  assert.match(poll, /if \(!j \|\| !j\.ok\) \{ err = \(j && j\.err\) \|\| ''; j = null; \}/,
    '后端给了原因就留着（会话不存在 / 读不出来），面板头上照它说，不一律说「后端没响应」');
  assert.match(poll, /teamStore\.set\(\{ data: j \? mergeOverview\(prev, j\) : null, errAt: j \? 0 : Date\.now\(\), errText: j \? '' : err \}\);/,
    '读到的、读失败的都落进面板的仓库（怎么画归组件；没变的块沿用上一拍的引用）');
  assert.match(cutFn(TEAM, 'function _stopPoll()'), /teamStore\.set\(\{ data: null, errAt: 0, errText: '' \}\);/, '清场后不留上一个团队的板');
  // 「这一拍作废了 / 等待期间切走了就不落」「停了之后旧轮询器不再发」「清场时作废销毁信号」的行为与对照在 tests/js/guard-harness.test.mjs
  // 面板只读：用户在面板上只做切会话 / 中断 / 开关 / 视图四类操作，没有任何写任务板的请求
  // （编队的读写请求在 teamroster.js，面板只把按钮画出来、把点击交出去——见下面「编队入口」一条）
  const writes = [...TEAM.matchAll(/fetch\('([^']+)'/g)].map(m => m[1]);
  assert.deepEqual([...new Set(writes)].sort(), ['/api/harness/interrupt', '/api/harness/team/overview?sid=']);
  assert.match(TEAM, /const _MODE = '\/api\/harness\/team\/mode';/);
  assert.ok(!/team\/call|team\/poll/.test(TEAM), '面板不经工具接口改板');
  // 中断成员之后刷新走轮询器补一拍（_poll 现在要收轮询器给的 live，不许无参调用）
  assert.match(cutFn(TEAM, 'async function _stopMember(sid, name)'), /if \(_T\.poll\) _T\.poll\.poke\(\);[^\n]*\n\}/, '中断之后立刻补一拍');
  assert.ok(!/_poll\(\);/.test(TEAM), '没有无参调用 _poll 的地方（回来之后会在 live() 上抛）');
});

test('编队入口：面板头上的按钮 → 编队弹窗；读写编队的请求都在 teamroster.js', () => {
  assert.match(TEAM, /import \{ openTeamRoster \} from '\.\/teamroster\.js';/);
  assert.match(TEAM, /roster: \(\) => openTeamRoster\(\),/, '点按钮就是打开编队弹窗，面板自己不发请求');
  const PANE = read('web/js/harness/teampane/pane.jsx');
  // 按钮对成员也显示（岗位表是全局的，看一眼无妨）；文字每轮渲染都按 overview 的 posts 算（React 只画文字，没有「变了才写 DOM」这一步）。
  // 读不到任务板（还没有数据）时也照编队算——行为与对照在渲染层那一条
  assert.match(PANE, /<button className="hg-team-switch" data-team-roster\n\s+title="编队：团队有哪些岗位、各用什么方案与模型" onClick=\{on\.roster\}>\{rosterLabel\(has \? posts : null\)\}<\/button>/);
  // 编队弹窗那一头：只读编队与模型表、只写编队
  const ROSTER = read('web/js/harness/teamroster.js');
  const urls = [...new Set([...ROSTER.matchAll(/fetch\('([^']+)'/g)].map(m => m[1]))].sort();
  assert.deepEqual(urls, ['/api/harness/models', '/api/harness/team/roster']);
  assert.ok(!/team\/call|team\/poll|interrupt/.test(ROSTER), '编队弹窗不碰任务板的工具接口');
  // 子代理模型弹窗的指引：团队成员的模型在编队里配
  assert.match(read('web/js/harness/pop/subagent.jsx'),
    /团队里派出的成员会话不在这里配——按「任务管理 → 编队」里岗位配的方案与模型走，没配的跟负责人。/);
});

test('拖拽与点击不打架：没挪过 5px 还是点击（不吞），拖过就吞掉紧随的那一次 click；卡片靠点击，所以不做指针捕获', async (t) => {
  const FN = cutFn(TEAM, 'function _treeDrag(view, signal)');
  const apply = [];
  let prev = null;
  /** 假宿主全局只有一份：换下一份之前先把上一份还原掉。真跑 _treeDrag 配上的拖动器，用的是真的拖动器。 */
  const world = (src = FN, mod = dragable) => {
    if (prev) prev.restore();
    const w = install();
    prev = w;
    t.after(() => w.restore());
    const view = new Target();
    view.classList = { add: () => {}, remove: () => {} };
    view.captured = [];
    view.setPointerCapture = (id) => { view.captured.push(id); };
    const T = { tx: 10, ty: 20, touched: false };
    const signal = { aborted: false, addEventListener() {} };
    new Function('dragable', '_T', '_apply', '_swallow', 'view', 'signal', src + '\ndragable(view, _treeDrag(view, signal));')(
      mod, T, (withTrunks) => apply.push(withTrunks), () => {}, view, signal);
    return { ...w, view, T, apply, signal };
  };
  const down = (w, x = 100, y = 100) => w.view.fire('pointerdown', ev({ clientX: x, clientY: y, button: 0, pointerId: 3 }));
  const up = (w) => w.doc.fire('pointerup', ev({}));
  const w = world();
  assert.deepEqual(w.view.captured, [], '不捕获指针：卡片靠点击（滚动容器上委托），捕获会把点击的目标改成画布');
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 104, clientY: 103 }));
  w.flush();
  up(w);
  assert.deepEqual(w.apply, [], '没挪过 5 像素：画布不动');
  assert.equal(w.view.count('click'), 0, '算点击：不吞');
  down(w);
  w.doc.fire('pointermove', ev({ clientX: 150, clientY: 90 }));
  w.flush();
  assert.deepEqual(w.T, { tx: 60, ty: 10, touched: true }, '挪过 5 像素：画布跟着平移');
  assert.deepEqual(w.apply, [false], '拖动中只重画，不重排连线');
  assert.equal(liveDragListeners(w, w.view), 5, '拖动期间：document 上四个、window 失焦一个；没捕获就没有「捕获丢失」那一路');
  up(w);
  assert.equal(w.view.count('click'), 1, '拖过：吞掉紧随其后的那一次 click（鼠标在卡片上松开时浏览器还会补一次 click）');
  // 对照（变异）三处，上面的断言各红一条
  const grabs = world(mutateSrc(FN, '    capture: false,\n', ''));
  down(grabs);
  assert.deepEqual(grabs.view.captured, [3], '变异体捕获了指针——卡片就点不到了');
  const eager = world(mutateSrc(FN, 'if (moved) view.addEventListener', 'view.addEventListener'));
  down(eager);
  up(eager);
  assert.equal(eager.view.count('click'), 1, '变异体没挪过也吞点击——卡片切不了会话');
  const drew = apply.length;
  const touchy = world(mutateSrc(FN, 'movedPx: 5,', 'movedPx: 2,'));
  down(touchy);
  touchy.doc.fire('pointermove', ev({ clientX: 104, clientY: 100 }));
  touchy.flush();
  assert.equal(apply.length, drew + 1, '变异体挪 4 像素就算拖动');
  // 面板建好时挂上：拖动器的解绑函数挂成这一代销毁信号的监听，信号作废即摘
  assert.match(TEAM, /signal\.addEventListener\('abort', dragable\(view, _treeDrag\(view, signal\)\), \{ once: true \}\);/);
  assert.match(cutFn(TEAM, 'function _viewMounted(view, tree)'), /view\.addEventListener\('wheel', _onWheel, \{ passive: false, signal \}\);/,
    '滚轮监听也带销毁信号');
  const stop = cutFn(TEAM, 'function _stopPoll()');
  assert.match(stop, /if \(_T\.ac\) \{ _T\.ac\.abort\(\); _T\.ac = null; \}/, '面板销毁时作废这一代的销毁信号——拖动、滚轮、尺寸观察的监听随之全停');
});


// ---------------------------------------------------------------- 渲染层：后端来的值在面板上一律当文本画
//
// 面板是 React 组件（teampane/pane.jsx）：成员名、任务标题、汇报、动态文本、命令行……源头是模型输出，
// 都走文本节点与属性值（React 自己转义）。能绕开转义的口子只有 dangerouslySetInnerHTML——这里守两件事：
// 那个口子只放图标库给的 SVG；整块面板对着恶意样本画出来，只有自己拼的标签和属性。
// 组件经 helpers/react-server.mjs 渲染成 HTML 串（挂载之后才做的事一件都不跑，量的是「把一份数据画成 HTML」）。
// 编队弹窗那一个模块（teamroster.js）顶层要界面，这里换成只带「编队按钮的字」这一个函数的替身
// （函数体从定义它的 roster-model.js 里原样切出来）。变异对照改的是转译产物 pane.js——.jsx 是源、.js 是产物，
// 两者是否一致由 tools/web-build 的 --check 守（tests/test_web_build.py）。
const PANE_JS = read('web/js/harness/teampane/pane.js');
const PANE_JSX = read('web/js/harness/teampane/pane.jsx');
stubWeb('harness/teamroster.js', cutFn(read('web/js/harness/roster-model.js'), 'export function rosterLabel(posts)'));
const { createElement } = await import('react');
const render = await serverRenderer();
const { createStore } = await web('core/store.js');
const { ICO16 } = await web('core/icons.js');
const PANE = await web('harness/teampane/pane.js');
/** 改坏一处转译产物再加载；没命中就说明对照自己失效了。 */
const spoiled = (from, to) => loadSource(mutateSrc(PANE_JS, from, to) + '\n// ' + Math.random() + '\n', 'harness/teampane/pane.js');

/** 摆一块面板画出来。data 是 overview 的应答（null = 还没读到）。 */
async function draw(mod, data, o = {}) {
  const store = createStore({ data, errAt: o.errAt || 0, errText: o.errText || '', flt: o.flt || 'all', open: o.open || {} });
  const clock = createStore({ now: o.now || 0 });
  const view = createStore({ scale: o.scale || 1, layout: o.layout || 'tree' });
  const on = {};
  for (const k of ['switch', 'roster', 'stop', 'open', 'mount', 'unmount', 'treeChanged', 'zoom', 'zoomReset', 'layout']) on[k] = () => {};
  return render(createElement(mod.TeamPane, { store, clock, view, on }));
}
/** 面板自己用到的标签与属性（data-* 是样式、单测找节点用的）。 */
const OWN_TAGS = ['div', 'span', 'button', 'i', 'ul', 'li', 'svg'];
const OWN_ATTRS = ['class', 'title', 'style', 'aria-label', 'data-sid', 'data-team-name', 'data-team-stop', 'data-team-open',
  'data-team-el', 'data-since', 'data-tid', 'data-team-ttgl', 'data-team-view', 'data-team-tree', 'data-team-mcount',
  'data-team-pct', 'data-team', 'data-team-layout', 'data-team-cnt', 'data-team-tcount', 'data-team-unrev', 'data-team-filters',
  'data-team-flt', 'data-team-tasks', 'data-team-jcount', 'data-team-jobs', 'data-team-log', 'data-team-lead', 'data-team-live',
  'data-team-roster', 'data-team-switch'];
const problems = (html) => check(html, OWN_TAGS, OWN_ATTRS);
/** 样本里每个走后端来的字符串都是同一段脏串：标签、拆属性的引号、&、闭合标签都有。 */
const sample = () => ({
  lead: { sid: 'L' + EVIL, name: 'lead', title: EVIL, busy: true, busy_since: EVIL, model: EVIL,
    tool: { name: 'Bash', brief: EVIL }, ctx_used: 91000, ctx_window: 100000 },
  members: [{ sid: 'M1' + EVIL, name: EVIL, archetype: 'worker', post: EVIL, busy: true, busy_since: EVIL, model: EVIL,
    tool: { name: 'Edit', brief: EVIL }, ctx_used: 20000, ctx_window: 100000 }],
  archetypes: [{ id: 'worker', title: EVIL, brief: EVIL }],
  board: {
    rev: 1, seq: 1, summary: { unreviewed: 1 },
    tasks: [{ id: 'task-1' + EVIL, subject: EVIL, description: EVIL, status: 'completed', owner: EVIL,
      archetype: 'reviewer', verdict: EVIL, result: EVIL, created_at: 1, started_at: 2, completed_at: 3,
      reports: [{ text: EVIL, by: EVIL, at: 4 }], blocked_by: [], write_scopes: [EVIL] }],
    events: [{ seq: 1, kind: EVIL, actor: EVIL, task: EVIL, text: EVIL, at: 5 }] },
  bg_shells: [{ desc: EVIL, cmd: EVIL, member: EVIL, t0: 1700000000000 }] });
/** 画出来、量掉图标（图标库给的 SVG 另有专条），再取出某一类节点里的文字。 */
async function painted(mod, o) {
  const html = (await draw(mod, sample(), o)).replace(/<svg[\s\S]*?<\/svg>/g, '<svg></svg>');
  return { html, texts: (re) => [...html.matchAll(re)].map((m) => m[1]) };
}

test('渲染层：后端来的值在面板上一律当文本画——恶意样本画出来只有自己拼的标签和属性、没有裸的原文', async () => {
  selfCheck(assert);
  const { html, texts } = await painted(PANE);
  assert.ok(html.length > 2000, '样本要真的画出东西来');
  assert.deepEqual(problems(html), [], '面板上出现了不是自己拼的东西');
  // 样本真的走到了这些位置：名字、模型名（文字与 title）、任务标题、动态、后台命令（title）、会话号与任务号（data 属性）
  const E = asText(EVIL);
  assert.deepEqual(texts(/<span class="hg-team-name" title="[^"]*">([^<]*)<\/span>/g), [E, E], '负责人卡与成员卡上的名字');
  assert.deepEqual([...html.matchAll(/<span class="hg-team-model" title="([^"]*)">([^<]*)<\/span>/g)].map((m) => [m[1], m[2]]),
    [[asText('模型：' + EVIL), E], [asText('模型：' + EVIL), E]], '模型名完整画出（文字与悬浮提示里各一份）');
  assert.deepEqual(texts(/<span class="hg-team-tsubj">([^<]*)<\/span>/g), [E], '任务标题');
  assert.equal(texts(/<span class="hg-team-evtxt">([^<]*)<\/span>/g)[0], asText([EVIL, '任务 ' + EVIL + ' ' + EVIL + '：' + EVIL].join(' ')),
    '动态的一行：谁、哪个任务、做了什么、说了什么');
  assert.deepEqual(texts(/<div class="hg-team-job" title="([^"]*)">/g), [E], '后台命令在悬浮提示里');
  assert.deepEqual(texts(/<div class="hg-team-card [^"]*" data-sid="([^"]*)">/g), [asText('L' + EVIL), asText('M1' + EVIL)]);
  assert.deepEqual(texts(/<div class="hg-team-task[^"]*" data-tid="([^"]*)">/g), [asText('task-1' + EVIL)]);
  assert.ok(html.split(E).length - 1 >= 24, '转义后的原文出现的处数：' + (html.split(E).length - 1));
  assert.ok(!html.includes('&amp;amp;'), '没有哪处被转义两次');
  assert.ok(html.includes(E + '</span>') && html.includes('>' + E + '<'), '原文是完整的文字，不是被截掉的');
});

test('渲染层：能绕开转义的只有图标槽——对照（变异）把后端值放进 HTML 串的四处，上面那个判别必须逐处报出来', async () => {
  const where = [
    ['成员名', '{ className: "hg-team-name", title: name, children: name }',
      '{ className: "hg-team-name", title: name, dangerouslySetInnerHTML: { __html: name } }'],
    ['任务标题', '{ className: "hg-team-tsubj", children: t.subject }',
      '{ className: "hg-team-tsubj", dangerouslySetInnerHTML: { __html: t.subject } }'],
    ['动态的一行', '{ className: "hg-team-evtxt", children: x.text }',
      '{ className: "hg-team-evtxt", dangerouslySetInnerHTML: { __html: x.text } }'],
    ['拼进图标槽', '{ __html: ICO16.robot }', '{ __html: ICO16.robot + who.model }'],
  ];
  for (const [what, from, to] of where) {
    const bad = await spoiled(from, to);
    const { html } = await painted(bad);
    assert.match(problems(html).join(), /标签 img/, what + '：判别没报——这一处没被测到');
    assert.ok(html.length > 2000, what + '：变异体要还能画出面板（红在判别上，不红在「没画出来」）');
  }
});

test('现成的 HTML 串只放图标：面板里 dangerouslySetInnerHTML 恰好两处、实参都是图标库给的；没有别的拼 HTML 的写法', async () => {
  const slots = [...PANE_JSX.matchAll(/dangerouslySetInnerHTML=\{\{ __html: ([^}]+) \}\}/g)].map((m) => m[1]);
  assert.deepEqual(slots, ["ICO16[name] || ''", 'ICO16.robot'], '图标槽：分区的图标、卡片上的机器人');
  for (const bad of ['innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function(']) {
    assert.ok(!PANE_JSX.includes(bad), '面板里出现了 ' + bad);
  }
  assert.equal(PANE_JSX.split('dangerouslySetInnerHTML').length - 1, 2, '多出一处就是一条绕开转义的路');
  // 图标库给的 SVG 串原样放进去：画出来的四个分区图标与库里逐字相同
  const html = await draw(PANE, sample());
  for (const name of ['robot', 'clipboard', 'terminal', 'clock']) {
    assert.ok(html.includes('<span class="hg-team-sec-ico">' + ICO16[name] + '</span>'), name + '：与图标库里的不一样');
  }
  assert.ok(html.includes('<span class="hg-team-ico">' + ICO16.robot + '</span>'), '卡片上的图标');
});

test('面板头：没读到数据时说清楚是哪一种，编队按钮照样在；编队按钮的字照岗位与就位情况算', async () => {
  const live = (html) => (/<span class="(hg-team-live[^"]*)" data-team-live="true">([^<]*)<\/span>/.exec(html) || []).slice(1, 3);
  const roster = (html) => (/data-team-roster="true"[^>]*>([^<]*)<\/button>/.exec(html) || [])[1];
  const a = await draw(PANE, null);
  assert.deepEqual(live(a), ['hg-team-live', '读取中…'], '还没读到：读取中');
  assert.equal(roster(a), '编队', '没读到数据：按钮照样能点，只写「编队」');
  assert.match(a, /<span class="hg-team-lead" data-team-lead="true"><\/span>/, '负责人那一句空着');
  assert.match(a, /<div class="hg-team-empty">还没有任务。/, '任务板：空状态');
  assert.match(a, /<div class="hg-team-empty">还没有动态<\/div>/, '动态：空状态');
  assert.deepEqual(live(await draw(PANE, null, { errAt: 5, errText: '会话不存在' })), ['hg-team-live err', '读不到任务板：会话不存在'],
    '读失败：后端给的原因照它说');
  assert.deepEqual(live(await draw(PANE, null, { errAt: 5, errText: '' })), ['hg-team-live err', '读不到任务板：后端没响应'],
    '读失败、没给原因');
  const j = sample();
  const b = await draw(PANE, j);
  assert.equal(roster(b), '编队', '数据里没有岗位：还是只写「编队」');
  assert.equal(roster(await draw(PANE, { ...j, posts: [{ id: 'p1' }, { id: 'p2' }] })), '编队 · 2 个岗位');
  assert.equal(roster(await draw(PANE, { ...j, posts: [{ id: 'p1', member: '审核' }, { id: 'p2' }, null] })), '编队 1/2', '脏项不算岗位');
  // 对照（变异）：头部那一句不看有没有数据——没读到时不说「读取中」，直接说成员概况（「还没有成员」）
  const blind = await spoiled(/has \? headText\(members, limits\) : [^}]+/, 'headText(members, limits)');
  assert.notDeepEqual(live(await draw(blind, null)), ['hg-team-live', '读取中…'], '变异体：没读到数据时头部说的是成员概况');
});

test('成员卡与负责人卡上的模型名完整画出，不截成「前半截 + 省略号」；「停止」钉在卡片右上角', async () => {
  // 用户标注「显示不全」：模型名原先被限到 72px，十几个字符的型号只剩前半截。文字是否完整上面渲染层那条量过了；
  // 样式怎么落地的量不了，这里守四条规则（沙箱里对着真实样式表量过：放得下的卡片高度不变，放不下的多一行）
  const CSS = read('web/style/harness.css');
  const ok = (css) => {
    const body = (sel) => {
      const m = css.match(new RegExp('(?:^|\\n)' + sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ' \\{([^}]*)\\}'));
      return m ? m[1] : '';
    };
    const role = body('.hg-team-role'), model = body('.hg-team-model'), stop = body('.hg-team-stop');
    const room = body('.hg-team-card:has(.hg-team-stop) .hg-team-role');
    return /flex-wrap: wrap;/.test(role) && /max-width: 100%;/.test(model) && !/max-width: 72px/.test(model) &&
      /position: absolute; right: 9px; top: 7px; z-index: 2;/.test(stop) && !/margin-left: auto/.test(stop) &&
      /padding-right: 44px; min-height: 19px;/.test(room);
  };
  assert.equal(ok(CSS), true, '现状：四条规则缺一不可');
  // 对照（变异）：逐条改回旧写法或拿掉，同一个判据必须报
  const backs = [
    ['角色行不许换行', '.hg-team-role { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px;',
      '.hg-team-role { display: flex; align-items: center; gap: 6px;'],
    ['模型名又限回 72px', '.hg-team-model { flex: none; max-width: 100%;', '.hg-team-model { flex: none; max-width: 72px;'],
    ['「停止」回到角色行里（模型名挪行时它跟着跑）', '.hg-team-stop { position: absolute; right: 9px; top: 7px; z-index: 2;',
      '.hg-team-stop { position: relative; z-index: 2; margin-left: auto; flex: none;'],
    ['角色行不给「停止」让位（它压在模型名上）',
      '.hg-team-card:has(.hg-team-stop) .hg-team-role { padding-right: 44px; min-height: 19px; }', ''],
  ];
  for (const [what, from, to] of backs) {
    assert.equal(CSS.split(from).length, 2, what + '：要改的那一处没找到或不唯一（样式写法变了要同步这个用例）');
    assert.equal(ok(CSS.replace(from, to)), false, what + '：判据没报');
  }
});

test('成员树放大后字不虚：卡片树平时不提升为合成层，只在拖动平移的那一小会儿才提', () => {
  // 用户：「放大后虚了」。常驻的 will-change: transform 会让浏览器在放大之后不重画内容，只把原来
  // 那张位图拉大；缩放是改一下就停的，用不着这层。这里量不了清晰度（要看真机），守的是三处写法
  const CSS = read('web/style/harness.css');
  const treeRule = (css) => { const m = css.match(/(?:^|\n)\.hg-team-tree \{([^}]*)\}/); return m ? m[1] : ''; };
  const ok = (css, src) => {
    const drag = cutFn(src, 'function _treeDrag(view, signal)');
    return !/will-change/.test(treeRule(css)) &&
      /(?:^|\n)\.hg-team-view\.dragging \.hg-team-tree \{ will-change: transform; \}/.test(css) &&
      /move\(e\) \{\n      view\.classList\.add\('dragging'\);/.test(drag) &&
      /end\(e, moved\) \{\n      view\.classList\.remove\('dragging'\);/.test(drag);
  };
  assert.equal(ok(CSS, TEAM), true, '现状：三处缺一不可');
  // 对照（变异）：逐处改回去，同一个判据必须报
  const backs = [
    ['卡片树又常驻提层（放大后还是虚）', '.hg-team-tree { position: absolute; left: 16px; top: 14px; transform-origin: 0 0; }',
      '.hg-team-tree { position: absolute; left: 16px; top: 14px; transform-origin: 0 0; will-change: transform; }'],
    ['拖动中也不提层', '.hg-team-view.dragging .hg-team-tree { will-change: transform; }', ''],
    ['拖完了不放手（之后缩放又是位图拉大）', "    end(e, moved) {\n      view.classList.remove('dragging');\n", "    end(e, moved) {\n"],
    ['拖动中不挂「拖动中」的类', "      view.classList.add('dragging');\n", ''],
  ];
  for (const [what, from, to] of backs) {
    const inCss = CSS.split(from).length === 2, inJs = TEAM.split(from).length === 2;
    assert.equal(inCss || inJs, true, what + '：要改的那一处没找到或不唯一（写法变了要同步这个用例）');
    assert.equal(ok(inCss ? CSS.replace(from, to) : CSS, inJs ? TEAM.replace(from, to) : TEAM), false, what + '：判据没报');
  }
});

test('原型标题、任务的时间行、时分、后台任务的签名：各按什么算，脏输入不抛', () => {
  const arches = [{ id: 'worker', title: '实施' }, { id: 'reviewer', title: '审核' }, null];
  assert.equal(M._archTitle(arches, 'worker'), '实施', '表里有这个原型：写它的标题');
  assert.equal(M._archTitle(arches, 'designer'), 'designer', '表里没有：标签就写原型名');
  assert.equal(M._archTitle(arches, ''), '通用', '没有原型：通用');
  assert.equal(M._archTitle(null, 'worker'), 'worker', '没有原型表也不抛');
  assert.equal(M._archTitle(undefined, ''), '通用');
  assert.equal(M._archTitle([EVIL, { id: 'worker', title: '实施' }], 'worker'), '实施', '表里的脏项跳过');
  assert.equal(M._archTitle([EVIL], EVIL), EVIL, '脏项对上脏名也不抛');
  const T0 = new Date(2026, 11, 12, 9, 5).getTime();
  assert.equal(M._tline({ created_at: T0, started_at: T0 + 60000, completed_at: T0 + 120000 }),
    '创建 09:05 · 开始 09:06 · 完成 09:07', '三个时刻各写时分');
  assert.equal(M._tline({ started_at: T0 }), '开始 09:05', '只有开始');
  assert.equal(M._tline({}), '', '一个都没有就是空');
  assert.equal(M._tline({ created_at: EVIL, completed_at: T0 }), '完成 09:05', '读不出时刻的那一项不写');
  assert.equal(M._hms(new Date(2026, 0, 2, 3, 4).getTime()), '03:04', '补零');
  for (const x of [EVIL, 0, undefined, NaN, Infinity, {}, [EVIL]]) assert.equal(M._hms(x), '', '读不出时刻不显示：' + String(x));
  // 后台任务的签名按「谁的、什么描述、什么命令、什么时候起的」算：四样任一样了就换
  const sig = M.shellSig;
  const shells = [{ member: 'w', desc: '跑测试', cmd: 'pytest', t0: 1 }, { member: 'lead', desc: 'x', cmd: 'y', t0: 2 }];
  assert.equal(sig(shells), sig(JSON.parse(JSON.stringify(shells))), '同一份内容：签名相同');
  for (const k of ['member', 'desc', 'cmd', 't0']) {
    const changed = JSON.parse(JSON.stringify(shells));
    changed[1][k] = '改了';
    assert.notEqual(sig(shells), sig(changed), k + ' 变了：签名变');
  }
  assert.notEqual(sig(shells), sig(shells.slice(0, 1)), '少了一个：签名变');
  assert.equal(sig(null), sig([]), '没有就是空');
  assert.equal(typeof sig([null, EVIL]), 'string', '脏项不抛');
  // 对照（变异）四处，同一个判据必须逐条报
  const bad = (from, to) => load(mutateSrc(PURE, from, to));
  assert.equal(bad("hit ? hit.title : (id || '通用');", "hit ? hit.title : '通用';")._archTitle(arches, 'designer'), '通用',
    '变异体：表里没有的原型不写原型名');
  assert.equal(bad("  at('完成', t.completed_at);\n", '')._tline({ completed_at: T0 }), '',
    '变异体：不写完成时刻');
  assert.equal(bad('  if (!n || isNaN(d.getTime())) return \'\';\n  const two = (x) => (x < 10 ? \'0\' : \'\') + x;\n  return two(d.getHours())',
    '  if (isNaN(d.getTime())) return \'\';\n  const two = (x) => (x < 10 ? \'0\' : \'\') + x;\n  return two(d.getHours())')._hms(0), '08:00',
    '变异体：0 时刻显示成 1970 年那一天的零点');
  const noCmd = bad('x && x.desc, x && x.cmd, x && x.t0', 'x && x.desc, x && x.t0').shellSig;
  const cmdMoved = JSON.parse(JSON.stringify(shells));
  cmdMoved[1].cmd = '改了';
  assert.equal(noCmd(shells), noCmd(cmdMoved), '变异体：命令变了签名不变');
});

test('最近动态的时间带日期：今天的只写时分，昨天的写「昨天」，更早的写月-日——跨了天也分得清；过了午夜、板没动也重算', async () => {
  // 用户：「时间没有日期」——原来一律只写时分，今天的和昨晚的挤在一起看不出来
  const CSS = read('web/style/harness.css');
  const at = (d, h, m) => new Date(d.getFullYear(), d.getMonth(), d.getDate(), h, m).getTime();
  const today = new Date(2026, 11, 11);                      // 按本地时间构造：与跑测试的机器在哪个时区无关
  const yesterday = new Date(2026, 11, 10);
  const NOW = at(today, 16, 30);
  const j = { board: { seq: 2, events: [
    { seq: 1, kind: 'spawn', actor: 'lead', text: '审核 拉起了成员', at: at(yesterday, 19, 56) },
    { seq: 2, kind: 'direct', actor: 'user', text: '→ 「审核」：审计一下', at: at(today, 16, 20) },
  ] } };
  // 画到面板上（时钟由调用方摆）：混着今天与昨天的几条，各写各的；最新的一条在上
  const stamps = async (data, now) => [...(await draw(PANE, data, { now })).matchAll(/<span class="hg-team-evat">([^<]*)<\/span>/g)]
    .map((m) => m[1]);
  assert.deepEqual(await stamps(j, NOW), ['16:20', '昨天 19:56'], '今天的只写时分；昨天的带上「昨天」');
  assert.deepEqual(await stamps(j, at(new Date(2026, 11, 12), 9, 0)), ['昨天 16:20', '12-10 19:56'], '第二天再看：前天那条写月-日');
  assert.deepEqual(await stamps(j, at(new Date(2026, 11, 13), 9, 0)), ['12-11 16:20', '12-10 19:56'], '隔了两天：都不写「昨天」');
  assert.deepEqual(await stamps({ board: { seq: 2, events: j.board.events.slice(0, 1) } }, NOW), ['昨天 19:56'], '只有一条');
  const stamp = (ms, now) => M._stamp(ms, now);
  assert.equal(stamp(at(today, 0, 5), NOW), '00:05', '今天凌晨也算今天');
  assert.equal(stamp(at(yesterday, 23, 50), NOW), '昨天 23:50');
  assert.equal(stamp(new Date(2026, 11, 9, 10, 56).getTime(), NOW), '12-09 10:56', '今年更早的：月-日');
  assert.equal(stamp(new Date(2025, 11, 31, 23, 50).getTime(), NOW), '25-12-31 23:50', '不是今年的：带年份');
  // 跨年：1 月 1 日看去年 12 月 31 日是「昨天」，不是「去年」
  const ny = new Date(2026, 0, 1);
  assert.equal(stamp(new Date(2025, 11, 31, 23, 50).getTime(), at(ny, 0, 10)), '昨天 23:50');
  assert.equal(stamp(new Date(2025, 11, 30, 9, 0).getTime(), at(ny, 0, 10)), '25-12-30 09:00');
  // 过了午夜：同一条从时分翻成「昨天」
  assert.equal(stamp(at(today, 23, 59), at(today, 23, 59)), '23:59');
  assert.equal(stamp(at(today, 23, 59), at(new Date(2026, 11, 12), 0, 1)), '昨天 23:59');
  for (const x of [EVIL, 0, '', null, undefined, {}, [EVIL], 'Infinity', '12:30']) {
    assert.equal(M._stamp(x, NOW), '', '脏时间戳不显示：' + String(x));
  }
  assert.equal(typeof M._stamp(5, EVIL), 'string', '「现在」是脏的也不抛（按真实时刻算）');
  // 签名本身：同一天不变、板动了变、过了午夜变；时刻是脏的也不抛
  const sig = (seq, now) => M._logSig(seq, now);
  assert.equal(sig(7, NOW), sig(7, at(today, 9, 0)), '同一天里签名不变');
  assert.notEqual(sig(7, NOW), sig(8, NOW), '板上有新动态：签名变');
  assert.notEqual(sig(7, at(today, 23, 59)), sig(7, at(new Date(2026, 11, 12), 0, 0)), '过了午夜：签名变');
  assert.equal(typeof sig(7, undefined), 'string', '时刻是脏的也不抛');
  // 那几行什么时候重算：组件的依赖是「流水本身」加「板 + 日子」的签名。不这样的话，工具开着跨过午夜、
  // 之后没新动态，昨晚那条一直是「16:20」。签名里不能带时刻——得是「今天零点」这一个数（同一天里不变）：
  // 带上秒针的话依赖数组每次都不一样，那就每秒重算一遍
  assert.match(PANE_JSX, /useMemo\(\(\) => evs\.slice\(-30\)\.reverse\(\)\.map\(\(e\) => \(\{ at: _stamp\(e\.at, today\), text: eventLine\(e\) \}\)\),\n\s+\[evs, _logSig\(board\.seq, today\)\]\);/);
  // 「今天零点」：就是本地时间的今天零点；同一天里是同一个数，跨过午夜才换；读不出时刻给 0、不抛
  assert.equal(M.dayStart(NOW), at(today, 0, 0), '就是本地时间的今天零点');
  assert.equal(M.dayStart(NOW), M.dayStart(at(today, 9, 0)), '同一天里不变');
  assert.notEqual(M.dayStart(at(today, 23, 59)), M.dayStart(at(new Date(2026, 11, 12), 0, 1)), '跨过午夜就换');
  for (const x of [EVIL, 0, '', null, undefined, {}, [EVIL], 'Infinity']) {
    assert.equal(M.dayStart(x), 0, '读不出时刻给 0：' + String(x));
  }
  // 对照（变异）：拿时刻本身当键——同一天里每一秒都不一样
  const bySec = load(mutateSrc(PURE, '  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();\n', '  return n;\n'));
  assert.notEqual(bySec.dayStart(NOW), bySec.dayStart(at(today, 9, 0)), '变异体：同一天里也每秒一个键');
  // 对照（变异）：读不出时刻不拦——脏值显示成 1970 年那一天的零点
  const noGuard = load(mutateSrc(PURE, '  if (!n || isNaN(d.getTime())) return 0;\n', ''));
  assert.notEqual(noGuard.dayStart(EVIL), 0, '变异体：脏时刻不交回 0');
  // 对照（变异）：签名只看板、不带日子
  const noDay = load(mutateSrc(PURE, " + '|' + d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate()", ''));
  assert.equal(noDay._logSig(7, NOW), noDay._logSig(7, at(new Date(2026, 11, 12), 0, 0)), '变异体：过了午夜签名不变');
  // 对照（变异）：一律只写时分（原来的写法）
  const hmOnly = load(mutateSrc(PURE, "  if (days === 1) return '昨天 ' + hm;\n", ''));
  assert.equal(hmOnly._stamp(at(yesterday, 23, 50), NOW), '12-10 23:50', '变异体：不认「昨天」');
  const hmOnly2 = load(mutateSrc(PURE, "  if (days === 0) return hm;\n  if (days === 1) return '昨天 ' + hm;\n", "  return hm;\n"));
  assert.equal(hmOnly2._stamp(at(yesterday, 23, 50), NOW), '23:50', '变异体：昨天的也只写时分');
  // 对照（变异）：组件的依赖去掉签名
  const noSig = mutateSrc(PANE_JSX, '[evs, _logSig(board.seq, today)]', '[evs]');
  assert.doesNotMatch(noSig, /_logSig\(board\.seq, today\)/, '变异体：依赖里没有签名');
  // 样式：两列、时间列按最宽的一条对齐、时间靠右；空状态独占一行
  const body = (css, sel) => {
    const m = css.match(new RegExp('(?:^|\\n)' + sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ' \\{([^}]*)\\}'));
    return m ? m[1] : '';
  };
  const laid = (css) => /display: grid; grid-template-columns: max-content minmax\(0, 1fr\);/.test(body(css, '.hg-team-log')) &&
    /display: contents;/.test(body(css, '.hg-team-ev')) && /text-align: right;/.test(body(css, '.hg-team-evat')) &&
    /grid-column: 1 \/ -1;/.test(body(css, '.hg-team-log > .hg-team-empty'));
  assert.equal(laid(CSS), true, '现状：四条规则缺一不可');
  const backs = [
    ['动态区不是两列（各行的时分与正文各排各的）', '.hg-team-log { display: grid; grid-template-columns: max-content minmax(0, 1fr); column-gap: 8px; row-gap: 4px; }', ''],
    ['行自己占了格子（时间与正文挤在一格）', '.hg-team-ev { display: contents;', '.hg-team-ev { display: block;'],
    ['时间靠左（离正文远，长短不一的右边参差）', '.hg-team-evat { text-align: right;', '.hg-team-evat { text-align: left;'],
    ['空状态只占时间那一格', '.hg-team-log > .hg-team-empty { grid-column: 1 / -1; }', ''],
  ];
  for (const [what, from, to] of backs) {
    assert.equal(CSS.split(from).length, 2, what + '：要改的那一处没找到或不唯一（样式写法变了要同步这个用例）');
    assert.equal(laid(CSS.replace(from, to)), false, what + '：判据没报');
  }
});

test('mergeOverview：轮询每拍回来的都是新对象，没变的块沿用上一拍的引用——成员树不因两秒一拍而重排', () => {
  const f = M.mergeOverview;
  const a = { lead: { sid: 'L', busy: true, ctx_used: 10, extra: 1 }, members: [{ sid: 'M1', name: 'w', busy: false }],
    bg_shells: [{ desc: 'x', cmd: 'y', member: 'w', t0: 1 }], limits: { active: 6 },
    board: { rev: 3, seq: 7, tasks: [{ id: 'task-1' }], events: [{ seq: 7 }] } };
  const same = JSON.parse(JSON.stringify(a));
  assert.equal(f(null, same), same, '没有上一拍：整份用新的');
  assert.equal(f(a, null), null, '这一拍没读到：不给数据');
  // 整份都没变：把上一拍原样交回去（仓库按 Object.is 比，换了才通知——盯整份数据的订阅者也不重画）
  assert.equal(f(a, same), a, '整份都没变：就是上一拍那一份');
  // 有一块变了：结果是新对象，没变的块沿用上一拍的引用
  const copy = JSON.parse(JSON.stringify(a));      // 和 a 内容相同、没被动过的那一份
  const moved = JSON.parse(JSON.stringify(a));
  moved.limits.active = 7;
  const m = f(a, moved);
  assert.notEqual(m, moved, '结果是新对象');
  assert.notEqual(m, a, '有一块变了：不是上一拍那一份');
  assert.equal(m.lead, a.lead, '负责人没变：沿用上一拍的引用');
  assert.equal(m.members, a.members, '成员没变：沿用（树的内容没变，不重算主干、不重新适配）');
  assert.equal(m.bg_shells, a.bg_shells);
  assert.equal(m.board, a.board, '任务板没动（修订号、流水序号、头上的汇总都没变）：整块沿用');
  assert.equal(m.limits, moved.limits, '上限变了：用新的那一份');
  const wider = { ...a, posts: [] };                // 上一拍多一块
  assert.equal(f(wider, JSON.parse(JSON.stringify(wider))), wider, '多一块也一样：整份没变就原样交回');
  assert.equal('posts' in f(wider, copy), false, '上一拍多一块、这一拍没了：不许当成没变（那一块不能跟着上一拍留下来）');
  // 画得出来的变了才换；画不出来的变了不换
  same.members[0].busy = true;
  const m2 = f(a, same);
  assert.equal(m2.members, same.members, '成员忙闲变了：换');
  assert.equal(m2.lead, a.lead, '别的块不受牵连');
  const m3 = f(a, { ...same, lead: { ...a.lead, extra: 2 } });
  assert.equal(m3.lead, a.lead, '负责人多了一个画不出来的字段：不换');
  const m4 = f(a, { ...same, lead: { ...a.lead, ctx_used: 11 } });
  assert.equal(m4.lead.ctx_used, 11, '用量变了：换');
  const next5 = { ...same, board: { ...a.board, rev: 4, tasks: [{ id: 'task-9' }] } };
  const m5 = f(a, next5);
  assert.equal(m5.board.tasks, next5.board.tasks, '修订号动了：任务用新的那一份');
  assert.notEqual(m5.board.tasks, a.board.tasks, '修订号动了：任务换');
  assert.equal(m5.board.events, a.board.events, '流水序号没动：动态仍沿用（两块各算各的）');
  // 任务板头上的汇总变了、修订号与流水序号都没动：也算任务板动了（盯任务板的那一块要重画「几个任务未审核」）
  const next6 = { ...same, board: { ...same.board, summary: { unreviewed: 2 } } };    // 这一拍回来的都是新对象
  assert.notEqual(f(a, next6).board, a.board, '头上的汇总变了：任务板整块用新的');
  assert.equal(f(a, next6).board.tasks, a.board.tasks, '任务板动了、但修订号没动：任务仍沿用上一拍的');
  assert.equal(f(a, next6).board.events, a.board.events, '流水序号没动：流水仍沿用上一拍的');
  assert.equal(f(a, next6).board.summary, next6.board.summary, '汇总变了：用新的');
  // 对照（变异）：不比签名、每块都用新的
  const any = (from, to) => load(mutateSrc(PURE, from, to)).mergeOverview;
  assert.notEqual(any("k === 'lead' ? cardSig(prev.lead) === cardSig(next.lead)", "k === 'lead' ? false")(a, copy).lead, a.lead,
    '变异体：负责人没变也换引用');
  assert.notEqual(any("k === 'members' ? memberSig(prev.members) === memberSig(next.members)", "k === 'members' ? false")(a, copy).members,
    a.members, '变异体：成员没变也换引用');
  assert.notEqual(any("k === 'bg_shells' ? shellSig(prev.bg_shells) === shellSig(next.bg_shells)", "k === 'bg_shells' ? false")(a, copy).bg_shells,
    a.bg_shells, '变异体：后台任务没变也换引用');
  assert.notEqual(any('tasks: b0.rev === b1.rev ? b0.tasks : b1.tasks,', 'tasks: b1.tasks,')(a, next6).board.tasks, a.board.tasks,
    '变异体：修订号没动（只是汇总动了）也把任务换了引用');
  assert.notEqual(any('  if (same) return prev;\n', '')(a, copy), a, '变异体：整份都没变也不把上一拍交回去');
  assert.notEqual(any(': sameSmall(prev[k], next[k]);', ': false;')(a, copy).limits, a.limits, '变异体：上限没变也换引用');
  assert.equal('posts' in any('let same = Object.keys(prev).length === Object.keys(next).length;', 'let same = true;')(wider, copy), true,
    '变异体：上一拍多一块也算「整份没变」，结果里把那一块带了回来');
  assert.equal(any("k === 'tasks' || k === 'events' || sameSmall(b0[k], b1[k])", "k === 'tasks' || k === 'events' || true")(a, next6).board, a.board,
    '变异体：任务板只看修订号与流水序号，头上的汇总变了也当没动');
  // 对照（变异）：任务板只看修订号、不看内容——反过来，签名把画不出来的也算进去
  const picky = load(mutateSrc(PURE, "          w.direct ? 1 : 0, w.direct_text, w.model, w.post, w.archetype,",
    "          w.direct ? 1 : 0, w.direct_text, w.model, w.post, w.archetype, w.extra,"));
  assert.notEqual(picky.mergeOverview(a, { ...same, lead: { ...a.lead, extra: 2 } }).lead, a.lead, '变异体：画不出来的字段也触发重画');
  // 签名要盖住读取面：成员卡实际读到的每个字段（cardView / memberState 与 Card 组件里的 who.xxx、m.xxx），cardSig 都要收。
  // 名字从各自的源码里抽，测试里不另抄一份清单——读取面添了字段忘加进签名、或者签名里删掉一个，这里都红
  const names = (src, re) => [...new Set([...src.matchAll(re)].map((x) => x[1]))].sort();
  const pane = read('web/js/harness/teampane/pane.jsx'), cardAt = pane.indexOf('const Card = memo(function Card(');
  assert.ok(cardAt >= 0, 'pane.jsx 里找不到 Card 组件');
  const cardSrc = pane.slice(cardAt, pane.indexOf('\n});\n', cardAt));
  const sigRe = /\bw\.([A-Za-z_$][\w$]*)/g;
  const reads = names(cutFn(PURE, 'export function cardView(') + cutFn(PURE, 'export function memberState(') + cardSrc,
    /\b(?:who|m)\.([A-Za-z_$][\w$]*)/g);
  const sig = names(cutFn(PURE, 'export function cardSig('), sigRe);
  assert.ok(reads.length >= 10 && sig.length >= 12, '抽字段的名字没抽到东西：' + JSON.stringify({ reads, sig }));
  for (const field of reads) assert.equal(sig.includes(field), true, '成员卡读了 who.' + field + '，cardSig 没收它：这个字段变了卡片不更新');
  // 行为：只改读取面里的一个字段，members 就要换引用（盯它的组件才重画）；正在用的工具只换名字、只换说明各算一次
  const who = { sid: 'M1', name: 'w', title: 't', busy: false, alive: true, busy_since: 0, ctx_used: 10, ctx_window: 100,
    direct: false, direct_text: '', model: 'm', post: null, archetype: 'worker', tool: { name: 'Read', brief: 'b' } };
  const bumped = (v) => (v == null ? {} : typeof v === 'boolean' ? !v : typeof v === 'number' ? v + 1
    : typeof v === 'object' ? { name: v.name + 'x', brief: v.brief + 'x' } : String(v) + 'x');
  const ov = { lead: { sid: 'L' }, members: [who], bg_shells: [], limits: {}, board: { rev: 1, seq: 1, tasks: [], events: [] } };
  for (const k of [...reads, 'name', 'brief']) {
    const one = k === 'name' || k === 'brief' ? { ...who, tool: { ...who.tool, [k]: who.tool[k] + 'x' } } : { ...who, [k]: bumped(who[k]) };
    const next = { ...ov, members: [one] };
    assert.equal(f(ov, next).members, next.members, '只改 ' + k + '：members 换引用');
  }
  // 对照：从签名里删掉岗位那一项——两道判据都要红
  const cutPost = mutateSrc(PURE, 'w.model, w.post, w.archetype,', 'w.model, w.archetype,');
  assert.equal(names(cutFn(cutPost, 'export function cardSig('), sigRe).includes('post'), false, '变异体：签名里还有岗位');
  assert.equal(load(cutPost).mergeOverview(ov, { ...ov, members: [{ ...who, post: {} }] }).members, ov.members,
    '对照自己失效了：签名删了岗位，岗位变了却还换引用');
});

test('useUiPart / useUiPick：只盯一个字段里的一块（交回的就是那一块本身）、或从快照里挑出来的一个值；那一块还没有、快照是空的都不抛', async () => {
  const { useUiPart, useUiPick } = await web('harness/useui.js');
  const render = await serverRenderer();
  const data = { members: ['甲'], board: { tasks: [] }, lead: { title: '开发' } };
  const full = createStore({ data, errAt: 0 }), none = createStore({ data: null }), empty = createStore({});
  const Part = ({ store, sub, same }) => {
    const v = useUiPart(store, 'data', sub);
    return createElement('i', null, v === undefined ? '无' : v === same ? '同一份' : '别的');
  };
  const Pick = ({ store, pick }) => createElement('b', null, String(useUiPick(store, pick)));
  assert.equal(render(createElement(Part, { store: full, sub: 'members', same: data.members })), '<i>同一份</i>', '交回的就是那一块本身');
  assert.equal(render(createElement(Part, { store: full, sub: 'members', same: data.lead })), '<i>别的</i>', '不是别的块');
  for (const store of [none, empty]) {
    assert.equal(render(createElement(Part, { store, sub: 'members', same: data.members })), '<i>无</i>', '还没有数据：undefined');
  }
  assert.equal(render(createElement(Part, { store: full, sub: 'nope', same: data.members })), '<i>无</i>', '没有那一块：undefined');
  const has = (s) => !!s.data, first = (s) => (s.data && s.data.members && s.data.members[0]) || '';
  assert.equal(render(createElement(Pick, { store: full, pick: has })), '<b>true</b>');
  assert.equal(render(createElement(Pick, { store: none, pick: has })), '<b>false</b>');
  assert.equal(render(createElement(Pick, { store: empty, pick: has })), '<b>false</b>');
  assert.equal(render(createElement(Pick, { store: full, pick: first })), '<b>甲</b>');
  assert.equal(render(createElement(Pick, { store: none, pick: first })), '<b></b>');
});

test('面板各块各订各的：轮询每拍换整份数据，没变的块不重画；卡上的视图对象与任务板的开合回调引用稳住', () => {
  // 面板里不许再有「盯整份数据」的订阅（data 每拍都是新对象，盯它的组件每拍重画）
  const whole = (src) => src.includes("useUi(store, 'data')");
  assert.equal(whole(PANE_JSX), false, '还有组件盯整份数据');
  const each = [
    ['头', 'export function TeamPane(', '\n}\n', ["useUiPart(store, 'data', 'lead')", "useUiPart(store, 'data', 'members')",
      "useUiPart(store, 'data', 'limits')", "useUiPart(store, 'data', 'posts')", "useUiPick(store, (s) => !!s.data)"]],
    ['成员树', 'const Tree = memo(', 'const TaskRow = memo(', ["useUiPart(store, 'data', 'lead')", "useUiPart(store, 'data', 'members')",
      "useUiPart(store, 'data', 'board')", "useUiPart(store, 'data', 'archetypes')",
      'const leadView = useMemo(() => cardView(leadWho, tasks, true, _hDrawerName), [leadWho, tasks]);',
      'const views = useMemo(() => members.map((m) => cardView(m, tasks, false, _hDrawerName)), [members, tasks]);']],
    ['任务板', 'const Board = memo(', 'const Jobs = memo(', ["useUiPart(store, 'data', 'board')",
      'const rows = useMemo(() => filterTasks(all, flt), [all, flt]);', '  }), [store]);']],
    ['后台任务', 'const Jobs = memo(', 'const Activity = memo(', ["useUiPart(store, 'data', 'bg_shells')"]],
    ['最近动态', 'const Activity = memo(', 'export function TeamPane(', ["useUiPart(store, 'data', 'board')"]],
  ];
  const FROM_DATA = /const (lead|members|tasks|arches|list|board|limits|posts) = \(data && /;
  const MEMOIZED = ['const Tree = memo(', 'const Board = memo(', 'const Jobs = memo(', 'const Activity = memo('];
  /** 切出某一块的源码；锚点找不到交回 null（变异体可能把锚点本身改掉了）。 */
  const seg = (src, from, to) => {
    const a = src.indexOf(from);
    if (a < 0) return null;
    const b = src.indexOf(to, a);
    return b > a ? src.slice(a, b) : null;
  };
  const part = (src, [name, from, to]) => {
    const s = seg(src, from, to);
    assert.ok(s, name + '：源码里找不到 ' + from);
    return s;
  };
  // 判据：不盯整份数据；每一块该有的订阅、该稳住的引用都在，没有从整份数据里现取一块的写法；四块各自包着 memo
  const ok = (src) => !whole(src) &&
    each.every(([, from, to, wants]) => { const s = seg(src, from, to); return !!s && wants.every((w) => s.includes(w)) && !FROM_DATA.test(s); }) &&
    MEMOIZED.every((x) => src.includes(x));
  for (const spec of each) {
    const src = part(PANE_JSX, spec);
    for (const want of spec[3]) assert.equal(src.includes(want), true, spec[0] + '：缺 ' + want.slice(0, 60));
    assert.equal(FROM_DATA.test(src), false, spec[0] + '：还有从整份数据里现取一块的写法');
  }
  // 下面四块各自包着 memo：面板的头重画（比如切了会话）不带着它们重画
  for (const head of MEMOIZED) assert.equal(PANE_JSX.includes(head), true, head + ' 没找到');
  // 对照（变异）逐条改回去，判据必须报
  const backs = [
    ['成员树又盯整份数据', "const lead = useUiPart(store, 'data', 'lead') || NO_WHO;",
      "const data = useUi(store, 'data'); const lead = (data && data.lead) || {};"],
    ['卡上的视图对象每次渲染现算', 'const views = useMemo(() => members.map((m) => cardView(m, tasks, false, _hDrawerName)), [members, tasks]);',
      'const views = members.map((m) => cardView(m, tasks, false, _hDrawerName));'],
    ['任务板的开合回调每次渲染新建', '  }), [store]);', '  });'],
    ['最近动态盯整份数据', "const board = useUiPart(store, 'data', 'board') || NO_BOARD;\n  // 时钟只盯",
      "const data = useUi(store, 'data'); const board = (data && data.board) || NO_BOARD;\n  // 时钟只盯"],
    ['后台任务不包 memo', 'const Jobs = memo(function Jobs(', 'function Jobs('],
  ];
  assert.equal(ok(PANE_JSX), true, '现状：缺一不可');
  for (const [what, from, to] of backs) {
    assert.equal(ok(mutateSrc(PANE_JSX, from, to)), false, what + '：判据没报');
  }
});

test('面板被销毁时是谁销毁的，当场分清：用户关页签算「关过」，切会话清场不算', async () => {
  const { teamStore, viewStore } = await web('harness/teampane/store.js');
  const SRC = cutFn(TEAM, 'function _stopPoll()');
  const run = (src, resetting, root, active = '__team__') => {
    const T = { root, autoOff: {}, reopen: false, sc: {}, el: {}, tx: 5, ty: 6, touched: true, unmounted: 0, stopped: 0,
      poll: { stop() { T.stopped++; } }, ac: new AbortController(), react: { unmount() { T.unmounted++; } } };
    const ctx = { _T: T, _sub: { resetting, active }, _SUB_TEAM: '__team__', _paneShown: () => active === '__team__',
      timeout: (fn) => { T.timers = (T.timers || 0) + 1; return 0; }, teamStore, viewStore };
    vm.runInNewContext(src + '\nthis.f = _stopPoll;', ctx);
    teamStore.set({ data: { lead: { sid: 'x' } }, errAt: 9, errText: '旧原因', flt: 'run', open: { 'task-1': true } });
    viewStore.set({ scale: 1.5, layout: 'flat' });
    ctx.f();
    return T;
  };
  assert.deepEqual(run(SRC, false, 'L').autoOff, { L: true }, '用户亲手关页签：这个团队的面板不再自动弹');
  assert.deepEqual(run(SRC, true, 'L').autoOff, {}, '切会话清场：不算用户关过');
  assert.deepEqual(run(SRC, false, '').autoOff, {}, '还没有会话：没什么可记的');
  const t = run(SRC, true, 'L');
  assert.deepEqual([t.stopped, t.poll, t.ac, t.unmounted, t.sc, t.tx, t.ty, t.touched, t.reopen, t.timers],
    [1, null, null, 1, null, 0, 0, false, true, 1],
    '停轮询、卸组件、作废这一代的销毁信号、清滚动容器与平移量；清场那一刻正被看着——记下、下一个宏任务作废');
  assert.equal(Object.keys(t.el).length, 0, '节点引用全清');
  assert.deepEqual(teamStore.get(), { data: null, errAt: 0, errText: '', flt: 'run', open: { 'task-1': true } },
    '上一个团队的板与失败原因清掉；筛选与展开是用户摆的，留着');
  assert.deepEqual(viewStore.get(), { scale: 1, layout: 'tree' }, '缩放与布局回初值');
  // 面板没开着（看着的是别的伪 tab）：清场不记 reopen、不定时器
  const u = run(SRC, false, 'L', '__doc__');
  assert.deepEqual([u.reopen, u.timers, u.autoOff], [false, undefined, { L: true }], '关掉整个对话页：也算用户关过');
  const v = run(SRC, true, 'L', '__doc__');
  assert.deepEqual([v.reopen, v.timers, v.autoOff], [false, undefined, {}], '切会话清场、面板本来没开着');
  // 对照（变异）：来路不分、一律记成用户关过，上面「切会话清场」那条必须红
  const bad = mutateSrc(SRC, 'if (!_sub.resetting && _T.root)', 'if (_T.root)');
  assert.deepEqual(run(bad, true, 'L').autoOff, { L: true });
  // 对照（变异）：不看清场那一刻面板是不是正被看着，一律记成 true
  const bad2 = mutateSrc(SRC, '_T.reopen = _paneShown();', '_T.reopen = true;');
  assert.equal(run(bad2, true, 'L', '__doc__').reopen, true, '变异体：不看是不是正被看着也记成「面板正被看着」');
  // 来路是谁：subpane._subReset 在调各伪 tab 的 onDestroy 期间把 _sub.resetting 置真，之后复位
  assert.match(SUB, /manual: false,\s*\n\s*resetting: false \}/);
  const reset = cutFn(SUB, 'function _subReset()');
  const on = reset.indexOf('_sub.resetting = true;'), call = reset.indexOf('tb.onDestroy();');
  assert.ok(on > 0 && on < call, '置位在调 onDestroy 之前');
  assert.match(reset, /\} finally \{\n\s*_sub\.resetting = false;\n\s*\}/, '复位放在 finally：onDestroy 抛错也不留着');
});

test('滚轮照常滚动面板，Ctrl / ⌘ + 滚轮才缩放；成员放不下时同步适配，不等帧', () => {
  const wheel = cutFn(TEAM, 'function _onWheel(e)');
  const gate = wheel.indexOf('if (!(e.ctrlKey || e.metaKey)) return;');
  assert.ok(gate > 0, '滚轮要先放行');
  assert.ok(gate < wheel.indexOf('e.preventDefault();'), '放行在拦截之前——否则滚轮还是被吞');
  assert.match(wheel, /_zoom\(e\.deltaY > 0 \? -0\.1 : 0\.1, e\.clientX, e\.clientY\)/);
  assert.match(PANE_JSX, /拖拽平移 · Ctrl\+滚轮缩放/, '提示语在成员区的头上');
  // 对照（变异）：把「先放行后拦截」改成「先拦截后放行」，同一组顺序断言必须抓住它
  const orderOk = (src) => {
    const g = src.indexOf('if (!(e.ctrlKey || e.metaKey)) return;');
    return g > 0 && g < src.indexOf('e.preventDefault();');
  };
  assert.ok(orderOk(wheel), '现状：放行在拦截之前');
  const bad = mutateSrc(wheel, /if \(!\(e\.ctrlKey \|\| e\.metaKey\)\) return;\n  e\.preventDefault\(\);/,
    'e.preventDefault();\n  if (!(e.ctrlKey || e.metaKey)) return;');
  assert.equal(orderOk(bad), false, '顺序颠倒后上面的断言会红——鼠标停在树上想往下滚面板被变成缩放');
  // 树的内容变了（成员多一个、卡上的字变了）：组件在提交之后、绘制之前说一声，宿主当场同步适配一次；
  // 下一帧那次只是补充（字体换行之类的晚期布局）。不等帧是为了不在两帧之间露出放不下的样子
  assert.match(PANE_JSX, /useLayoutEffect\(\(\) => \{ on\.treeChanged\(\); \}, \[lead, members\]\);/,
    '成员树的两大块换了才说（每两秒一拍、内容没变的时候不说）');
  assert.match(PANE_JSX, /useLayoutEffect\(\(\) => \{ on\.mount\(viewRef\.current, treeRef\.current\); return \(\) => on\.unmount\(\); \}, \[on\]\);/,
    '节点在提交之后交过去（宿主拿到就挂拖动、量尺寸），卸载时说一声');
  const changed = cutFn(TEAM, 'function _treeChanged()');
  assert.match(changed, /_trunks\(\);\n  _fit\(\);\n  if \(!_T\.touched && _T\.ac\) raf\(\(\) => _fit\(\), _T\.ac\.signal\);/,
    '树变了后先同步适配一次，帧回调那次带销毁信号');
  const fit = cutFn(TEAM, 'function _fit()');
  assert.match(fit, /_T\.touched\) return;/, '用户动过视图就尊重用户');
  assert.match(fit, /viewStore\.get\(\)\.layout !== 'tree' \|\| /, '平铺布局不缩放');
  const order = [PANE_JSX.indexOf('on.mount(viewRef.current'), PANE_JSX.indexOf('on.treeChanged(); }, [lead, members])')];
  assert.ok(order.every((x) => x >= 0), '两处都要找得到');
  assert.deepEqual(order, order.slice().sort(), '先交节点、再说内容变了（后者要量前者交过去的节点）');
});

test('面板挂着时钟就走、卸了就停：定时器在提交之后才起——渲染期不碰任何东西；盯秒针的只有「干了多久」，最近动态只盯「今天零点」', () => {
  assert.match(PANE_JSX, /function usePaneClock\(clock\) \{\n  useLayoutEffect\(\(\) => \{\n    const ac = new AbortController\(\);\n    clock\.set\(\{ now: Date\.now\(\) \}\);\n    interval\(\(\) => clock\.set\(\{ now: Date\.now\(\) \}\), 1000, ac\.signal\);\n    return \(\) => ac\.abort\(\);\n  \}, \[clock\]\);\n\}/,
    '挂上时对一次时刻、之后每秒写一次；卸了（或 clock 换了）就作废——定时器随销毁信号停');
  assert.ok(!/useState\(/.test(PANE_JSX), '面板里没有「渲染期执行一次」的初始化函数：副作用只在提交之后的回调里');
  assert.ok(!/setInterval\(|setTimeout\(|requestAnimationFrame\(/.test(PANE_JSX), '没有自带的定时器与帧回调');
  assert.match(PANE_JSX, /import \{ interval \} from '\.\.\/\.\.\/core\/timers\.js';/);
  // 盯秒针的只有「干了多久」一处；最近动态只盯时钟上的「今天零点」这一个数（同一天里不变，不跟着每秒重画）；
  // 卡片、任务行、面板的头两个都不盯，不会被每秒重画
  const cut = (src, from, to) => {
    const a = src.indexOf(from), b = src.indexOf(to, a);
    assert.ok(a >= 0 && b > a, '源码里找不到 ' + from);
    return src.slice(a, b);
  };
  const SEC = "useUi(clock, 'now')", DAY = 'useUiPick(clock, (s) => dayStart(s.now))';
  const part = (from, to) => cut(PANE_JSX, from, to);
  const clockWise = (src) => src.includes(SEC) || /useUi[A-Za-z]*\(\s*clock\b/.test(src);
  assert.equal(clockWise(part('function Elapsed(', 'const Card = memo(')), true, '「干了多久」盯时钟：每一秒改一次文字');
  assert.equal(part('function Elapsed(', 'const Card = memo(').includes(SEC), true, '而且盯的就是秒针');
  const quiet = (src) => {
    const act = cut(src, 'function Activity(', 'export function TeamPane(');
    return act.includes(DAY) && !act.includes(SEC);
  };
  assert.equal(quiet(PANE_JSX), true, '最近动态盯的是「今天零点」，不是秒针');
  for (const [from, to] of [['const Card = memo(', 'const Tree = memo('], ['const Tree = memo(', 'const TaskRow = memo('],
    ['const TaskRow = memo(', 'function Board('], ['function Board(', 'function Jobs('], ['function Jobs(', 'function Activity('],
    ['export function TeamPane(', '\n}\n']]) {
    assert.equal(clockWise(part(from, to)), false, from + ' 不盯时钟');
  }
  // 对照（变异）：最近动态又盯回秒针；或者盯的根本不是时钟（日子永远不换）
  assert.equal(quiet(mutateSrc(PANE_JSX, DAY, SEC)), false, '变异体：最近动态盯秒针——判据没报');
  assert.equal(quiet(mutateSrc(PANE_JSX, 'useUiPick(clock, (s) => dayStart(s.now))', 'useUiPick(store, (s) => dayStart(s.now))')), false,
    '变异体：盯的不是时钟——判据没报');
  // 时钟那一格变化时，「干了多久」的文字跟着变
  assert.match(PANE_JSX, /\{since && now \? fmtClock\(\(now - since\) \/ 1000\) : ''\}/);
});

/** 从函数头切到同一个缩进的右花括号（harness 域里既有文件函数体缩进两格，
 *  teampanel.js / ai-browser.js 这类新文件顶格——按函数头自己的缩进找）。 */
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}
