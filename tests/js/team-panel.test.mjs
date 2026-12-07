// Agent Teams 的前端：标题行成员 tab 条与任务管理面板的视图模型（2026-12-07 用户令
// 「三角色不要，完全升级成 Agent Teams」）。
//
// 做法同 side-memo.test.mjs：按标记从真实的 teampanel.js 里切出纯函数段放进 vm 直接测
// 行为，每条带变异对照（把源码改回「修好之前的写法」，断言必须红）。接线（分屏伪 tab
// 的四个接缝、左栏不列成员、切会话即刷、输入卡开关）读源码钉住——这几处只有几行，
// 真界面上的表现另由浏览器验证。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const TEAM = read('web/js/harness/teampanel.js');
const SUB = read('web/js/harness/subpane.js');
const CHAT = read('web/js/harness/chatctl.js');
const SESS = read('web/js/harness/sessions.js');
const MAIN = read('web/js/harness/main.js');

function cutTag(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}
const PURE = cutTag(TEAM, 'team-panel');

const NAMES = ['teamOf', 'teamTabs', 'hasNewMember', 'memberState', 'ctxPct', 'ctxClass', 'kt', 'ctxText',
  'fmtClock', 'cardView', 'isUnreviewed', 'filterTasks', 'taskDot', 'reviewMark', 'ownerLabel', 'taskDetail',
  'eventLine', 'headText', 'TEAM_FILTERS', 'EVENT_KIND'];
const load = (src) => {
  const ctx = {};
  vm.runInNewContext(src + '\nthis.M = {' + NAMES.join(', ') + '};', ctx);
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

test('纯函数段是纯的：不 import、不碰 DOM、不碰模块状态', () => {
  assert.ok(!/^\s*import\s/m.test(PURE) && !/\bexport\s/.test(PURE), '标记段里不该有 import / export');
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

test('cardView：卡片上的标题、动作、时长、用量', () => {
  const label = (n) => n;
  const now = 1000000;
  const tasks = [
    { id: 'task-1', subject: '提取寄存器', status: 'in_progress', owner: 'worker#1' },
    { id: 'task-2', subject: '再核对一遍', status: 'in_progress', owner: 'worker#1' },
    { id: 'task-3', subject: '上次的活', status: 'completed', owner: 'worker#1' },
  ];
  const busy = M.cardView({ name: 'worker#1', busy: true, busy_since: now - 187000, tool: { name: 'Read', brief: 'a.py' },
                            ctx_used: 82000, ctx_window: 500000 }, tasks, now, false, label);
  assert.equal(busy.state, 'running');
  assert.equal(busy.title, '提取寄存器（另 1 个）', '第一个在手的任务，其余计数');
  assert.equal(busy.act, '正在 Read：a.py');
  assert.equal(busy.spin, true);
  assert.equal(busy.since, now - 187000);
  assert.equal(busy.pct, 16);
  assert.equal(busy.ctx, '82K / 500K');

  const idle = M.cardView({ name: 'worker#1', busy: false, alive: true, ctx_used: 0, ctx_window: 500000 },
                          tasks, now, false, label);
  assert.equal(idle.state, 'idle');
  assert.equal(idle.spin, false);
  assert.equal(idle.since, 0, '没在干活就没有时长');
  assert.equal(idle.ctx, '', '读不到用量就不画');
  assert.match(idle.act, /没在干/);

  const done = M.cardView({ name: 'worker#1', busy: false, alive: true },
                          [tasks[2]], now, false, label);
  assert.equal(done.state, 'free');
  assert.equal(done.title, '上次的活', '手上有过完成的任务：显示最近那件');
  assert.equal(M.cardView({ name: 'worker#1', busy: false, alive: true }, [], now, false, label).title, '');

  // 工具名经 label 转写；没工具名 = 正在思考
  assert.equal(M.cardView({ name: 'w', busy: true, tool: { name: 'mcp__harness__team_task_update' } },
                          [], now, false, (n) => '团队工具').act, '正在 团队工具');
  assert.equal(M.cardView({ name: 'w', busy: true, tool: null }, [], now, false, label).act, '正在思考');

  // 负责人卡：owner 名是 'lead'，没在干活就是空闲
  const lead = M.cardView({ name: 'lead', busy: false }, [{ status: 'in_progress', owner: 'lead', subject: '自己干' }],
                          now, true, label);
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
  assert.equal(M.eventLine(null), '');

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

test('输入卡与标题行的容器、布线都在 main.js；teampanel.js 顶层只声明', () => {
  for (const frag of ['<div class="hg-mtabs" data-hg-mtabs style="display:none"></div>',
                      'data-hg-team title="团队：开" style="display:none"',
                      '<span class="hg-member-tag" data-hg-membertag style="display:none"></span>']) {
    assert.ok(MAIN.includes(frag), 'main.js 的模板里找不到：' + frag);
  }
  assert.match(MAIN, /import \{ teamMount \} from '\.\/teampanel\.js';/);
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
  // 自动展开只认「这次页面加载之后新派的成员」，且不在切会话的那一步做
  const paint = cutFn(TEAM, 'function teamPaint(fromSwitch)');
  assert.match(paint, /if \(!fromSwitch && t\.role === 'lead' && !_T\.auto\[t\.root\] && hasNewMember\(t\.members, _T\.bootAt\)/);
  assert.match(paint, /_subUserOpenGet\(_HG\.sid\) !== false/, '用户亲手关着的会话不弹');
  assert.match(cutFn(TEAM, 'function teamMount()'), /_T\.bootAt = Date\.now\(\);\n  _T\.auto = \{\};/,
               '加载时刻与「弹过没有」在布线时记');
  // 看着面板切到同团队的另一个会话：面板跟过去（切到别的团队不跟）
  assert.match(paint, /const follow = !!\(fromSwitch && _T\.reopen && t\.root === _T\.root\);\n  _T\.reopen = false;\n  _T\.root = t\.root;/,
               '先比后更缓存的 root，标记只消费一次');
  assert.match(paint, /if \(follow\) \{ _T\.auto\[t\.root\] = true; teamOpen\(\); return; \}/);
  const stop = cutFn(TEAM, 'function _stopPoll()');
  assert.match(stop, /_T\.reopen = _paneShown\(\) && _sub\.active === _SUB_TEAM;\n  if \(_T\.reopen\) setTimeout\(\(\) => \{ _T\.reopen = false; \}, 0\);/,
               '清场那一刻正被看着才记；关 tab 那条路没人消费，下一个宏任务作废');
  // 接口：只导出四个
  assert.match(TEAM, /export \{ teamMount, teamOpen, teamPaint, teamToggle \};\s*$/);
});

test('左栏不列成员会话；列表每次重画、切会话之后都刷一次成员 tab 条', () => {
  assert.match(CHAT, /const items = _HG\.sessions\.filter\(s => !s\.team_root && \(!kw/);
  const list = cutFn(CHAT, 'function renderList()');
  assert.match(list, /try \{ teamPaint\(\); \} catch \(_\) \{\}\n  \}/, 'renderList 末尾要刷（成员的忙闲、有没有成员）');
  assert.match(CHAT, /import \{ teamPaint \} from '\.\/teampanel\.js';/);
  const sw = cutFn(SESS, 'async function switchTo(sid, keepInput)');
  // 与「切会话即刷」的那处（识图徽章）放一起，排在后面的重建步骤之前（它们万一抛错，这一步已经做过）
  assert.match(sw, /\n    paintVisionBtn\(\);\n    \/\/ Agent Teams[^\n]*\n[\s\S]{0,320}try \{ teamPaint\(true\); \} catch \(_\) \{\}\n/,
               '切会话后成员 tab 条与输入卡立刻对上');
  const at = sw.indexOf('teamPaint(true)');
  assert.ok(at > 0 && at < sw.indexOf('V4Main.switch(sid, keepInput);'), '排在会话内容重建之前');
  assert.match(SESS, /import \{ teamPaint \} from '\.\/teampanel\.js';/);
  // 对照（变异）：左栏不再过滤成员 → 成员会话在左栏和 tab 条各出现一次
  assert.notEqual(CHAT.replace("!s.team_root && (!kw", "(!kw"), CHAT);
});

test('团队开关：关的时候有成员在干活要先确认，再带 force 重发', () => {
  const fn = cutFn(TEAM, 'async function teamToggle()');
  assert.match(fn, /if \(j && j\.confirm\) \{[\s\S]*_ddConfirm\('关闭团队'[\s\S]*return _mode\(sid, false, true\);/);
  assert.match(fn, /if \(t\.off\) return _mode\(sid, true\);/, '关着的 → 开');
  assert.match(fn, /t\.role === 'member'\) \{ showBanner\('团队开关在负责人的会话上'/, '成员会话上没有开关');
  const mode = cutFn(TEAM, 'async function _mode(sid, on, force)');
  assert.match(mode, /force \? \{ sid, on, force: true \} : \{ sid, on \}/);
  const after = cutFn(TEAM, 'async function _afterMode(j, on)');
  assert.match(after, /await refreshSessions\(\);\n  teamPaint\(true\);/, '切换成功后重拉列表再对界面');
  assert.match(after, /showBanner\(\(j && j\.err\) \|\|/, '失败要出声');
});

test('面板：只在看得见的时候轮询；切走会话后迟到的数据丢弃；树没变不重画', () => {
  const poll = cutFn(TEAM, 'async function _poll()');
  assert.match(poll, /if \(_HG\.sid !== sid \|\| !_T\.sc\) return;/, '等待期间切走了：这份数据不是当前会话的');
  assert.match(poll, /\/api\/harness\/team\/overview\?sid=' \+ encodeURIComponent\(sid\)/);
  assert.match(poll, /if \(!j \|\| !j\.ok\) j = null;/);
  const start = cutFn(TEAM, 'function _startPoll()');
  assert.match(start, /if \(_paneShown\(\)\) _poll\(\)/, '窗格关着 / 面板不在场就不发请求');
  assert.match(TEAM, /const POLL_MS = 2000;/);
  const render = cutFn(TEAM, 'function _render()');
  assert.match(render, /if \(el\.tree\._sig !== sig\) \{/, '板与运行态没变不重画成员树');
  assert.match(render, /if \(el\.tasksBox\._sig !== tsig\)/);
  const stop = cutFn(TEAM, 'function _stopPoll()');
  assert.match(stop, /clearInterval\(_T\.poll\)/);
  assert.match(stop, /clearInterval\(_T\.tick\)/);
  assert.match(stop, /_T\.data = null;/, '切会话后不留上一个团队的板');
  // 面板只读：用户在面板上只做切会话 / 中断 / 开关 / 视图四类操作，没有任何写任务板的请求
  const writes = [...TEAM.matchAll(/fetch\('([^']+)'/g)].map(m => m[1]);
  assert.deepEqual([...new Set(writes)].sort(), ['/api/harness/interrupt', '/api/harness/team/overview?sid=']);
  assert.match(TEAM, /const _MODE = '\/api\/harness\/team\/mode';/);
  assert.ok(!/team\/call|team\/poll/.test(TEAM), '面板不经工具接口改板');
});

test('拖拽与点击不打架：没动够 5px 还是点击，拖过就吞掉紧随的那一次 click', () => {
  const move = cutFn(TEAM, 'function _onMove(e)');
  assert.match(move, /if \(dx \* dx \+ dy \* dy < 25\) return;/);
  assert.match(move, /g\.moved = true;/);
  const up = cutFn(TEAM, 'function _onUp()');
  assert.match(up, /if \(g && g\.moved\) _T\.el\.view\.addEventListener\('click', _swallow, \{ capture: true, once: true \}\);/);
  assert.match(up, /window\.removeEventListener\('mousemove', _onMove\);/, '松手后卸掉 window 上的监听');
});

test('滚轮照常滚动面板，Ctrl / ⌘ + 滚轮才缩放；成员放不下时同步适配，不等 rAF', () => {
  const wheel = cutFn(TEAM, 'function _onWheel(e)');
  const gate = wheel.indexOf('if (!(e.ctrlKey || e.metaKey)) return;');
  assert.ok(gate > 0, '滚轮要先放行');
  assert.ok(gate < wheel.indexOf('e.preventDefault();'), '放行在拦截之前——否则滚轮还是被吞');
  assert.match(wheel, /_zoom\(e\.deltaY > 0 \? -0\.1 : 0\.1, e\.clientX, e\.clientY\)/);
  assert.match(TEAM, /拖拽平移 · Ctrl\+滚轮缩放/);
  // 对照（变异）：拦在放行之前 → 鼠标停在树上想往下滚面板被变成缩放
  const bad = wheel.replace(/if \(!\(e\.ctrlKey \|\| e\.metaKey\)\) return;\n  e\.preventDefault\(\);/,
                            'e.preventDefault();\n  if (!(e.ctrlKey || e.metaKey)) return;');
  assert.notEqual(bad, wheel);
  const render = cutFn(TEAM, 'function _render()');
  assert.match(render, /_apply\(\);\n    \/\/[^\n]*\n(?:    \/\/[^\n]*\n)*    _fit\(\);\n    if \(!_T\.touched\) requestAnimationFrame\(\(\) => _fit\(\)\);/,
               '树重绘后先同步适配一次，rAF 那次只是补充');
  const fit = cutFn(TEAM, 'function _fit()');
  assert.match(fit, /_T\.touched\) return;/, '用户动过视图就尊重用户');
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
