// 会话流的展示模型（web/js/harness/flow/ 下的 model / toolmeta / text）：投影行怎么归成回合、工作段默认
// 开不开、哪些工具压成统计组、各状态写什么文案。
//
// 纯函数按 ES 模块加载真的它们来测，每条带变异对照（改坏一处源码再加载，对应断言必须红）。真界面上的
// 表现另由浏览器验证。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';

const ROOT = projectRoot;
const read = (rel) => fs.readFileSync(path.join(ROOT, 'web/js/harness/flow', rel), 'utf8');
const SRC = { model: read('model.js'), toolmeta: read('toolmeta.js'), text: read('text.js') };
const model = await web('harness/flow/model.js');
const meta = await web('harness/flow/toolmeta.js');
const text = await web('harness/flow/text.js');

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(part, from, to) {
  const bad = SRC[part].replace(from, to);
  assert.notEqual(bad, SRC[part], '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad, 'harness/flow/' + part + '.js');
}

const NOW = 1_800_000_000_000;
const MIN = 60 * 1000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
let rid = 0;
const R = (turnId, kind, at, f) => Object.assign({ rowId: ++rid, turnId, kind, at, atSeq: rid }, f);
const head = (turnId, origin, state, at, f) =>
  R(turnId, 'turn_header', at, Object.assign({ origin, state, startedAt: at,
    endedAt: state === 'running' ? undefined : at + 60 * 1000,
    activeMs: state === 'running' ? undefined : 60 * 1000 }, f));
const user = (turnId, at, t) => R(turnId, 'user_input', at, { text: t, files: [], images: 0, cmd: '' });
const think = (turnId, at, t) => R(turnId, 'reasoning', at, { text: t });
const say = (turnId, at, t) => R(turnId, 'assistant_text', at, { text: t, model: 'm' });
const tool = (turnId, at, name, status, f) => Object.assign(
  R(turnId, 'tool_call', at, { tool: name, status, input: {}, startedAt: at, tid: 't' + rid }),
  f || {});

// 用户回合（头、用户、思考、正文、工具、正文、终态）；后面三个回合分别是
// 自动续接叫醒、后台任务叫醒、用户又问了一句
function script() {
  rid = 0;
  const a = NOW - DAY;
  return [
    head('t1', 'userInput', 'running', a),
    user('t1', a, '帮我看一下登录模块'),
    think('t1', a + 1000, '先找文件'),
    say('t1', a + 2000, '我先看登录入口'),
    tool('t1', a + 2500, 'Read', 'success', { input: { file_path: 'src/auth/login.py' }, endedAt: a + 3000 }),
    say('t1', a + 4000, '有两处要改'),
    head('t1', 'userInput', 'success', a, { endedAt: a + 150000, activeMs: 152000 }),
    head('t2', 'renew', 'running', NOW - 4 * MIN),
    think('t2', NOW - 4 * MIN + 1000, '压缩完了，接着说'),
    say('t2', NOW - 4 * MIN + 2000, '结论是可以通过'),
    head('t2', 'renew', 'success', NOW - 4 * MIN, { endedAt: NOW - 4 * MIN + 4000, activeMs: 4000 }),
    head('t3', 'backgroundResult', 'running', NOW - 2 * MIN),
    say('t3', NOW - 2 * MIN + 1000, '测试全部通过'),
    head('t3', 'backgroundResult', 'success', NOW - 2 * MIN, { endedAt: NOW - 2 * MIN + 3000, activeMs: 3000 }),
    head('t4', 'userInput', 'running', NOW - MIN),
    user('t4', NOW - MIN, '好的'),
    say('t4', NOW - MIN + 500, '有需要随时叫我'),
    head('t4', 'userInput', 'success', NOW - MIN, { endedAt: NOW - MIN + 1500, activeMs: 1500 }),
  ];
}

const kinds = (items) => items.map((it) => it.type);
/** 回放的旧数据：第一个回合的终态头后面还夹着团队机制留下的两张卡（指令卡、回显卡）与协作回传的通知行。 */
function scriptWithTeamRows() {
  const a = NOW - DAY;
  const rows = script();
  rows.splice(7, 0,
    R('', 'marker', a + 151000, { mkind: 'team_direct', text: '@审核员 审一下', to: ['审核员'], results: [] }),
    R('', 'marker', a + 152000, { mkind: 'team_reply', text: 'PASS', member: '审核员', msid: 'M1' }),
    R('', 'peer_notify', a + 152500, { name: '识图', text: '回传' }));
  return rows;
}
// 一个做完的回合：用户开口、想几次、按顺序用几个工具、说一句结论
function turnWith(tools, thinks) {
  const a = NOW - HOUR;
  const th = [];
  for (let i = 0; i < (thinks || 0); i++) th.push(think('t', a + 1 + i, '想一想'));
  const rows = [head('t', 'userInput', 'success', a), user('t', a, 'x')].concat(th,
    tools.map((t, i) => tool('t', a + 10 + i, t[0], 'success', { input: t[1], endedAt: a + 20 + i })),
    [say('t', a + 99, '好')]);
  return model.buildUnits(rows, {}, NOW)[0];
}

test('行按回合归组，顺序照行序；中间的说明各成一行，结论是最后一条正文', () => {
  const us = model.buildUnits(script(), {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t1', 't2', 't3', 't4']);
  assert.equal(us.some((u) => u.loose), false);
  assert.equal(us[0].user.text, '帮我看一下登录模块');
  assert.deepEqual(kinds(us[0].items), ['think', 'text', 'tool', 'text'],
    '中间的说明各成一行；它前后的过程各只有一条，不套汇总头、直接画');
  assert.equal(us[0].items[0].row.kind, 'reasoning', '中间的说明不在过程里：它是 AI 说给人听的话，不折叠');
  assert.equal(us[0].items[2].row.tool, 'Read');
  assert.equal(us[0].final.row.text, '有两处要改', '结论是最后一条正文');
});

// 回合跑到一半压缩续接是常态：前后的过程各成一段，分割线夹在中间
function renewed(a) {
  return [head('t', 'userInput', 'running', a), user('t', a, '接着做'),
    tool('t', a + 10, 'Bash', 'success', { input: { command: 'ls' }, endedAt: a + 20 }),
    tool('t', a + 12, 'Bash', 'success', { input: { command: 'pwd' }, endedAt: a + 22 }),
    R('', 'marker', a + 30, { mkind: 'renew', text: '上下文压缩' }),
    think('t', a + 40, '压缩完了接着想'), think('t', a + 50, '再想')];
}
const rising = (xs) => xs.every((x, i) => i === 0 || xs[i - 1] < x);

test('回合跑到一半压缩续接：分割线并进这个回合、按原位单独成行，把前后的过程切成两段；行序不乱，它就是最后一个单元', () => {
  const us = model.buildUnits(renewed(NOW - MIN), {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t']);
  assert.deepEqual(kinds(us[0].items), ['work', 'mark', 'work']);
  assert.equal(us[0].items[1].solo, true, '分割线自己成一行，不进过程段');
  assert.equal(us[0].items[1].row.mkind, 'renew');
  assert.ok(rising(us[0].rows.map((r) => r.rowId)), '单元里的行按行序');
  assert.equal(us[0].running, true);
});

test('对照：分割线不并进回合——同一个回合被隔成前后两段，行序就乱了', async () => {
  const bad = await mutant('model', '        if (last) {', "        if (last && row.mkind === 'interrupted') {");
  const us = bad.buildUnits(renewed(NOW - MIN), {}, NOW);
  assert.deepEqual(us.map((u) => u.loose), [false, true], '变异体：分割线自成一截，排在整个回合后面');
  assert.equal(us[1].rows[0].mkind, 'renew');
  assert.equal(us[0].rows.some((r) => r.mkind !== 'renew' && r.rowId > us[1].rows[0].rowId), true, '变异体：分割线之后的行并回了前面的回合');
  assert.equal(rising(us.flatMap((u) => u.rows.map((r) => r.rowId))), false, '展平之后行号跳回去');
});

test('团队机制的行退役：回放的旧数据里夹着团队的两张卡、协作回传的通知行，展示模型里一行都不留——不进任何单元、不把前后隔成两截', async () => {
  const us = model.buildUnits(scriptWithTeamRows(), {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t1', 't2', 't3', 't4'], '没有多出自成一截的单元');
  assert.deepEqual(kinds(us[0].items), ['think', 'text', 'tool', 'text'], '卡不进展示模型');
  assert.ok(us.every((u) => !u.rows.some((r) => ['team_direct', 'team_reply', 'peer_notify', 'sysnote'].includes(r.kind === 'marker' ? r.mkind : r.kind))),
    '单元收着的行里也没有');
  assert.ok(us.every((u) => u.items.every((it) => it.type !== 'card')), '没有卡这种条目');
  // 对照一：不滤「不是分割线的标记」——旧数据里的两张卡并进了前面的回合
  const bad = await mutant('model', '        if (!isDivider(row)) continue;\n', '');
  const b = bad.buildUnits(scriptWithTeamRows(), {}, NOW);
  assert.equal(b[0].rows.filter((r) => r.mkind === 'team_direct' || r.mkind === 'team_reply').length, 2, '变异体：卡进了回合的行');
  // 对照二：团队通知（成员的完成 / 汇报）又去挂下一个回合的标题——旧数据里还带着它，不该再显示出来
  const bad2 = await mutant('model', "row.mkind === 'sysnote' && row.skind === 'task-notification'", "row.mkind === 'sysnote'");
  const b2 = bad2.buildUnits([R('', 'marker', NOW - 100, { mkind: 'sysnote', skind: 'team-note', text: '[团队] worker#1 完成了任务 #3' }),
    head('t', 'renew', 'success', NOW - 50)], {}, NOW);
  assert.equal(b2[0].note, '[团队] worker#1 完成了任务 #3', '变异体：团队通知挂到了下一个回合的标题上');
});

// ---- 退役了的旧团队机制留下的回合（团队通知叫醒的那种，见 model.js 文件头）----
// 通知的正文照当年后端拼出来的原样：成员改任务（八种句式）、成员汇报、成员答复的回显、几条并成一条时的省略抬头
const NOTE_BODY = [
  'worker#1 完成了任务 task-1：登录模块改完了',
  '实施甲 新建了任务 T-2：补一份接口说明',
  '实施甲 认领了任务 T-2：补一份接口说明',
  '实施甲 重新打开了任务 T-2：还有一处没改',
  '实施甲 删除了任务 T-2：不做了',
  '实施甲 改了任务 T-2：标题改了',
  '实施甲 改了任务 T-2 的依赖：等 T-5',
  '实施甲 把任务 T-5 放回了待认领：依赖没就绪',
  '审核员 对 T-3/T-4 的审核结论：PASS',
  '实施甲 汇报 task-1：查完了，没有问题',
  '「识图」答复了用户：看过了（这是回显给你知情的，不是给你的任务：用户在直接跟它说，不要替它做、不要复述，等用户的下一条）',
  '「识图」答复了用户：（这一轮没有文字答复）（这是回显给你知情的，不是给你的任务：用户在直接跟它说，不要替它做、不要复述，等用户的下一条）',
  '（更早的团队动态已省略）\nworker#1 完成了任务 task-1：登录模块改完了\n审核员 对 T-3 的审核结论：FAIL',
];
const NOTE = (body) => '[团队] ' + body;
// 用户手打的、看着像但不是的：前缀后面不是那几句；前缀前面有空白；方括号里不是那两个字；正文中途才出现
const NOTE_LIKE = [
  '[团队] 大家注意：明早十点评审',
  '[团队] 我完成了任务，明天继续',
  '[团队] 张三 汇报了本周进展',
  '[团队精神] 任务做完了：方括号里不是那两个字',
  '我读到一行 [团队] 实施甲 完成了任务 T-2：补一份接口说明',
  '  [团队] 实施甲 完成了任务 T-2：补一份接口说明',
  '[团队]实施甲 完成了任务 T-2：补一份接口说明',
];
const aUserTurn = (tid, a) => [head(tid, 'userInput', 'success', a), user(tid, a, '帮我看看'), say(tid, a + 500, '看过了')];
const noteTurn = (tid, a, origin, body) => [head(tid, origin, 'success', a), user(tid, a, body == null ? '' : NOTE(body)),
  think(tid, a + 100, '看看成员交的'), say(tid, a + 200, '收到')];
const firstLine = (s) => s.split('\n')[0].slice(0, 30);

test('旧团队机制留下的回合整回合不出现——头带来源 team_notice 的那种：头不画、空回合骨架也不画条目；迟来的同回合行不收，记忆里也不留', async () => {
  const a = NOW - HOUR;
  const rows = aUserTurn('t1', a).concat(noteTurn('t2', a + 1000, 'team_notice'),
    [head('t3', 'team_notice', 'success', a + 2000)], aUserTurn('t4', a + 3000));
  assert.deepEqual(model.buildUnits(rows, {}, NOW).map((u) => u.key), ['t1', 't4'], '通知回合（含只有头的空回合）都不成单元');
  assert.deepEqual(model.buildUnits(rows, {}, NOW, model.newMemo()).map((u) => u.key), ['t1', 't4'], '视图每一帧走的那条路一样');
  assert.deepEqual(kinds(model.buildUnits(rows, {}, NOW)[1].items), ['text'], '后面的回合照常');
  const memo = model.newMemo();
  const late = rows.concat([tool('t2', a + 5000, 'Read', 'success', { input: { file_path: 'x' }, endedAt: a + 5010 })]);
  assert.deepEqual(model.buildUnits(late, {}, NOW, memo).map((u) => u.key), ['t1', 't4'], '迟来的同回合行也不收');
  assert.equal(memo.turns.has('t2') || memo.turns.has('t3'), false, '撤掉的回合不留在记忆里');
  // 对照：不按来源撤
  const bad = await mutant('model', "row.kind === 'turn_header' && row.origin === TEAM_NOTICE", 'false');
  assert.deepEqual(bad.buildUnits(rows, {}, NOW).map((u) => u.key), ['t1', 't2', 't3', 't4'], '变异体：通知回合画出来了');
});

test('快照从回合中间截断时看不到头：剩下的行先当一个普通回合；头随更早的一页到了，整回合撤——撤过之后它的行一行都不再收', async () => {
  const a = NOW - HOUR;
  const tail = noteTurn('t2', a + 1000, null).slice(1);
  const late = [head('t2', 'team_notice', 'success', a + 900)].concat(tail);
  assert.deepEqual(model.buildUnits(tail, {}, NOW).map((u) => [u.key, u.items.length]), [['t2', 2]], '没有头时它是一个普通回合');
  assert.deepEqual(model.buildUnits(late, {}, NOW), [], '头到了才知道是通知叫醒的：整回合不出现，一个单元都不剩');
  const memo = model.newMemo();
  model.buildUnits(tail, {}, NOW, memo);
  assert.deepEqual(model.buildUnits(late, {}, NOW, memo), []);
  assert.equal(memo.turns.has('t2'), false, '记忆里也不留');
  // 对照：撤过之后还收它的行——头后面的行另凑成一个没有头的回合
  const bad = await mutant('model', '    if (retired.has(tid)) continue;\n', '');
  assert.deepEqual(bad.buildUnits(late, {}, NOW).map((u) => [u.key, u.items.length]), [['t2', 2]], '变异体：通知回合的回答画出来了');
});

test('和真人消息同形状的团队通知（头写的是 real_user，认得出的只有正文）：前缀对、句式像当年后端拼的那几句——整回合撤', async () => {
  const a = NOW - HOUR;
  for (const body of NOTE_BODY) {
    const rows = aUserTurn('t1', a).concat(noteTurn('t2', a + 1000, 'real_user', body), aUserTurn('t3', a + 2000));
    const us = model.buildUnits(rows, {}, NOW);
    assert.deepEqual(us.map((u) => u.key), ['t1', 't3'], '撤：' + firstLine(body));
    assert.equal(us.some((u) => u.rows.some((r) => r.text === NOTE(body))), false, '那一行不进任何单元：' + firstLine(body));
    assert.deepEqual(model.buildUnits(rows, {}, NOW, model.newMemo()).map((u) => u.key), ['t1', 't3'], '带记忆的那条路一样：' + firstLine(body));
  }
  const one = aUserTurn('t1', a).concat(noteTurn('t2', a + 1000, 'real_user', NOTE_BODY[0]), aUserTurn('t3', a + 2000));
  // 对照一：不按正文认
  const bad = await mutant('model', "row.kind === 'user_input' && isTeamNote(row.text)", 'false');
  assert.deepEqual(bad.buildUnits(one, {}, NOW).map((u) => u.key), ['t1', 't2', 't3'], '变异体：通知当成了用户的话');
  // 对照二：成了组的不摘——头到的时候已经成组，正文到了只挡住后面的行
  const bad2 = await mutant('model', '    units.splice(units.indexOf(unit), 1);\n', '');
  assert.deepEqual(bad2.buildUnits(one, {}, NOW).map((u) => [u.key, u.header.state]), [['t1', 'success'], ['t2', 'success'], ['t3', 'success']],
    '变异体：成了组的那个回合还在（只剩头）');
});

test('用户手打的前缀照常显示：前缀对、后面不是那几句的，以及前缀前面有空白、方括号里不是那两个字、正文中途才出现的，都当用户的话', async () => {
  const a = NOW - HOUR;
  for (const t of NOTE_LIKE) {
    const us = model.buildUnits([head('t', 'real_user', 'success', a), user('t', a, t), say('t', a + 500, '好的')], {}, NOW);
    assert.deepEqual(us.map((u) => [u.key, u.user && u.user.text]), [['t', t]], '留：' + t.slice(0, 24));
    assert.equal(model.buildUnits([head('t', 'real_user', 'success', a), user('t', a, t)], {}, NOW, model.newMemo()).length, 1,
      '带记忆的那条路一样：' + t.slice(0, 24));
  }
  // 对照：只认前缀、不看句式——用户手打的也被撤了
  const bad = await mutant('model', 'TEAM_NOTE_SHAPE.some((re) => re.test(body))', 'true');
  for (const t of NOTE_LIKE.slice(0, 3)) {
    assert.deepEqual(bad.buildUnits([head('t', 'real_user', 'success', a), user('t', a, t), say('t', a + 500, '好的')], {}, NOW), [],
      '变异体：被撤了——' + t.slice(0, 24));
  }
  // 对照：省略抬头不认——并过的那一条漏了
  const bad2 = await mutant('model', "body.split('\\n')[0].trim() === TEAM_NOTE_OMITTED || ", '');
  assert.deepEqual(bad2.buildUnits([head('t', 'real_user', 'success', a), user('t', a, NOTE(NOTE_BODY[NOTE_BODY.length - 1]))], {}, NOW).length, 1,
    '变异体：并过的通知当成用户的话');
});

test('跑着的回合里夹进来一条团队通知：只不画这一条，回合留着——它是用户自己的话开的', async () => {
  const a = NOW - HOUR;
  const rows = [head('t', 'real_user', 'running', a), user('t', a, '接着做'),
    tool('t', a + 10, 'Bash', 'success', { input: { command: 'ls' }, endedAt: a + 20 }),
    user('t', a + 30, NOTE(NOTE_BODY[0])), say('t', a + 40, '好')];
  const us = model.buildUnits(rows, {}, NOW);
  assert.deepEqual(us.map((u) => [u.key, u.user.text]), [['t', '接着做']]);
  assert.deepEqual(kinds(us[0].items), ['tool', 'text'], '那条通知不画成第二个气泡，也不切段');
  // 对照：不分开口的还是夹进来的——用户自己的回合被整回合撤了
  const bad = await mutant('model', "!unit || !unit.rows.some((r) => r.kind === 'user_input')", 'true');
  assert.deepEqual(bad.buildUnits(rows, {}, NOW), [], '变异体：用户的回合被撤');
});

test('撤掉的回合不带走后台任务的通知：它退回去，挂到后面真正的新回合上', async () => {
  const a = NOW - HOUR;
  const bg = '<task-notification>跑完</task-notification>';
  const task = R('', 'marker', a + 500, { mkind: 'sysnote', text: bg, skind: 'task-notification' });
  const lead = [head('t1', 'userInput', 'success', a), user('t1', a, 'x'), task];
  const wake = [head('t3', 'backgroundResult', 'success', a + 800)];
  const byOrigin = model.buildUnits(lead.concat(noteTurn('t2', a + 600, 'team_notice'), wake), {}, NOW);
  const byText = model.buildUnits(lead.concat(noteTurn('t2', a + 600, 'real_user', NOTE_BODY[0]), wake), {}, NOW);
  assert.deepEqual(byOrigin.map((u) => [u.key, u.note]), [['t1', ''], ['t3', bg]], '按来源撤：头到的时候就没成组，通知没被它消费');
  assert.deepEqual(byText.map((u) => [u.key, u.note]), [['t1', ''], ['t3', bg]], '按正文撤：成组时挂上了，撤的时候退回去');
  assert.equal(model.srcText(byText[1]), '后台任务完成', '叫醒的那个回合的标题头写的是它');
  // 对照：撤的时候不退——通知跟着撤掉的回合一起没了，标题头只剩兜底文案
  const bad = await mutant('model', '    if (unit.note) note = unit.note;\n', '');
  const b = bad.buildUnits(lead.concat(noteTurn('t2', a + 600, 'real_user', NOTE_BODY[0]), wake), {}, NOW);
  assert.deepEqual(b.map((u) => [u.key, u.note]), [['t1', ''], ['t3', '']], '变异体：通知丢了');
});

test('撤掉的是行序上最近的回合时，后面没有回合号的分割线并进再前面那个回合：按来源撤、按正文撤两条路都一样，不自成一截、也不丢', async () => {
  const a = NOW - HOUR;
  const mark = R('', 'marker', a + 1200, { mkind: 'interrupted', text: '' });
  const build = (mod, turn) => mod.buildUnits(aUserTurn('t1', a).concat(turn, [mark]), {}, NOW);
  for (const turn of [noteTurn('t2', a + 1000, 'team_notice'), noteTurn('t2', a + 1000, 'real_user', NOTE_BODY[0])]) {
    const us = build(model, turn);
    assert.deepEqual(us.map((u) => u.key), ['t1']);
    assert.equal(us[0].rows.some((r) => r.mkind === 'interrupted'), true, '分割线并进了前面最近的回合');
    assert.equal(us[0].stopped, true, '回合尾上看得出停过');
  }
  // 对照：不重找「最近的回合」——它成了空，分割线自成一截
  const bad = await mutant('model', '    for (let j = units.length - 1; j >= 0 && !last; j--) if (!units[j].loose) last = units[j];\n', '');
  const b = build(bad, noteTurn('t2', a + 1000, 'real_user', NOTE_BODY[0]));
  assert.deepEqual(b.map((u) => [u.key.slice(0, 1), u.loose]), [['t', false], ['@', true]], '变异体：分割线自成一截');
  assert.equal(b[0].rows.some((r) => r.mkind === 'interrupted'), false, '变异体：没并进前面的回合');
});

const SUMMARY = 'This session is being continued from a previous conversation that ran out of context. ' + '摘要'.repeat(9000);

/** 回合跑到一半上下文压缩了：客户端注入一段总结（它自带回合号 m），之后那个回合接着输出。返回 [行, 那条总结]。 */
function renewedSummary() {
  const a = NOW - MIN;
  let line = null;
  const rows = [head('t', 'userInput', 'running', a), user('t', a, '接着做'),
    tool('t', a + 10, 'Bash', 'success', { input: { command: 'ls' }, endedAt: a + 20 }),
    head('m', 'userInput', 'running', a + 30), (line = user('m', a + 30, SUMMARY)),
    tool('t', a + 40, 'Bash', 'success', { input: { command: 'pwd' }, endedAt: a + 50 })];
  return [rows, line];
}

test('压缩续接的总结不是一个回合：只有头和这一条消息的回合号并进前面那个还没跑完的回合，画成一条分割线、原文不上画面', () => {
  const [rows, line] = renewedSummary();
  const us = model.buildUnits(rows, {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t']);
  assert.deepEqual(kinds(us[0].items), ['tool', 'mark', 'tool']);
  assert.deepEqual([us[0].items[1].solo, us[0].items[1].row.mkind, us[0].items[1].row.text, us[0].items[1].row.rowId],
    [true, 'renew', '', line.rowId], '分割线上不写那一大段原文');
  assert.equal(us[0].rows.filter((r) => r.turnId === 'm').length, 1, '它的头没并进来');
  assert.equal(us[0].header.turnId, 't');
  assert.ok(rising(us[0].rows.map((r) => r.rowId)), '行按行序');
  const a = NOW - HOUR;
  // 刚起跑、只有头的回合仍是回合；用户自己手打的、还没回的消息也是
  const started = model.buildUnits([head('t1', 'userInput', 'success', a), user('t1', a, '做完了'),
    head('t2', 'userInput', 'running', a + 100)], {}, NOW);
  assert.deepEqual(started.map((u) => u.key), ['t1', 't2']);
  assert.equal(started[1].running, true);
  // 那个回合号下面另有输出的不是「纯总结」：它自成一个回合，但那段总结照样不画成用户气泡
  const said = [head('x', 'userInput', 'success', a + 100), user('x', a + 200, SUMMARY), say('x', a + 300, '回了一句')];
  const fresh = model.buildUnits(said, {}, NOW);
  assert.deepEqual(fresh.map((u) => u.key), ['x']);
  assert.deepEqual([fresh[0].user, kinds(fresh[0].items)], [null, ['mark', 'text']]);
});

test('对照：总结照回合画——前面那个回合中间多出一个空回合，行序就乱了；或者成了那个回合里的一条气泡', async () => {
  const apart = await mutant('model', '    if (tid && cont.has(tid)) {', '    if (false) {');
  const [rows] = renewedSummary();
  const us = apart.buildUnits(rows, {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t', 'm'], '变异体：总结自成一个回合');
  assert.equal(rising(us.flatMap((u) => u.rows.map((r) => r.rowId))), false, '变异体：总结之后那个回合的行并回了前面');
  const bubbled = await mutant('model', '      if (isContinued(row)) {', '      if (false) {');
  const one = bubbled.buildUnits(rows, {}, NOW)[0];
  assert.deepEqual(kinds(one.items), ['tool', 'user', 'tool'], '变异体：总结成了那个回合里的一条气泡，一大段原文都在');
});

test('段里只有一条的不套汇总头（用户拍板「单独的思考不折叠，但是执行+思考+执行，思考是折叠进去的」）：单独的思考、工具、标记各成一行；两条才成段，夹在执行之间的思考折叠进去', () => {
  const a = NOW - HOUR;
  const unit = (extra, state) => model.buildUnits([head('t', 'userInput', state || 'success', a), user('t', a, 'x')]
    .concat(extra, [say('t', a + 9000, '好')]), {}, NOW)[0];
  const items = (extra, state) => unit(extra, state).items;
  assert.deepEqual(kinds(items([think('t', a + 1000, '想')])), ['think', 'text'], '单独的思考不折叠：自己一行');
  assert.deepEqual(kinds(items([tool('t', a + 1000, 'Bash', 'success', { input: { command: 'ls' } })])), ['tool', 'text'],
    '单独的一条工具也不必多点一下才看得见是哪条');
  assert.deepEqual(kinds(items([R('', 'marker', a + 1000, { mkind: 'model_switched', text: 'm' })])), ['mark', 'text']);
  // 两条思考才成段：折叠头只写「思考」
  const two = unit([think('t', a + 1000, '想'), think('t', a + 2000, '再想')]);
  assert.deepEqual(kinds(two.items), ['work', 'text']);
  assert.deepEqual(kinds(two.items[0].items), ['think', 'think']);
  assert.equal(meta.workSummary(two.items[0], two), '思考');
  // 执行 + 思考 + 执行：三样在同一段里，思考折叠进去，折叠头只统计工具
  const mixed = unit([tool('t', a + 1000, 'Bash', 'success', { input: { command: 'ls' } }), think('t', a + 2000, '想'),
    tool('t', a + 3000, 'Read', 'success', { input: { file_path: 'a' } })]);
  assert.deepEqual(kinds(mixed.items), ['work', 'text']);
  assert.deepEqual(kinds(mixed.items[0].items), ['tool', 'think', 'tool']);
  // 只读的 ls 也算查阅（用户令「执行、查阅同级别，有查阅就该在头内显示」，见 toolmeta.summaryCategory）
  assert.equal(meta.workSummary(mixed.items[0], mixed), '已查阅 2 项');
  // 进行中的回合也一样：单独流出的思考自己一行
  assert.deepEqual(kinds(items([Object.assign(think('t', a + 1000, '想'), { streaming: true })], 'running')), ['think', 'text']);
});

test('对照：一条也套上汇总头——单独的思考又被包进「思考」里，得多点一下才看得见', async () => {
  const bad = await mutant('model', "if (it.type !== 'work' || it.rows.length !== 1) return it;", 'if (true) return it;');
  const u = bad.buildUnits(script(), {}, NOW)[0];
  assert.deepEqual(kinds(u.items), ['work', 'text', 'work', 'text']);
  assert.deepEqual(kinds(u.items[0].items), ['think'], '单独的思考被套上了汇总头');
});

test('对照：正文并进过程段，AI 说的话随段折叠、还画成了别的样子', async () => {
  const bad = await mutant('model', "      seg = null;\n      out.push(it);\n      continue;\n    }\n    for (const row of it.rows) {",
    "      if (!seg) { seg = { type: 'work', key: 'w' + it.row.rowId, rows: [], items: [], running: false }; out.push(seg); }\n"
    + "      seg.rows.push(it.row);\n      continue;\n    }\n    for (const row of it.rows) {");
  const u = bad.buildUnits(script(), {}, NOW)[0];
  assert.deepEqual(kinds(u.items), ['work']);
  assert.deepEqual(kinds(u.items[0].items), ['think', 'mark', 'tool', 'mark'], '中间的说明与结论都被藏进了过程段，还画成了标记');
});

test('对照：中间的说明不切断前后的过程——做完的回合里它被夹在同一段的中间', async () => {
  const bad = await mutant('model', "      seg = null;\n      out.push(it);\n      continue;\n    }\n    for (const row of it.rows) {",
    "      out.push(it);\n      continue;\n    }\n    for (const row of it.rows) {");
  const u = bad.buildUnits(script(), {}, NOW)[0];
  assert.deepEqual(kinds(u.items), ['work', 'text', 'text']);
  assert.deepEqual(kinds(u.items[0].items), ['think', 'tool']);
});

// 思考加一条命令才成段（两条查阅类命令会压成一个统计组，只有一条就拍平了）
function tailWork(a) {
  return [user('t', a, '接着做'),
    think('t', a + 5, '想一想'), tool('t', a + 10, 'Bash', 'success', { input: { command: 'ls' }, endedAt: a + 20 }),
    say('t', a + 20, '说一句'),
    think('t', a + 25, '再想想'), tool('t', a + 30, 'Bash', 'success', { input: { command: 'pwd' }, endedAt: a + 40 }),
    tool('t', a + 50, 'TodoWrite', 'success', { input: { todos: [] }, endedAt: a + 60 }),
    think('t', a + 55, '又想想'), tool('t', a + 70, 'Bash', 'success', { input: { command: 'whoami' }, endedAt: a + 80 })];
}

test('结论之后还有过程的回合（回合头不在手里的截断回合、迟来的行）：那一段照同样规则切，待办仍单独成行、把前后的过程切开', () => {
  const u = model.buildUnits(tailWork(NOW - HOUR), {}, NOW)[0];
  assert.deepEqual(kinds(u.items), ['work', 'text', 'work', 'todo', 'work'], '结论前后的过程各按同样规则切');
});

test('对照：结论之后的过程整段放行——待办被折进了过程段，摊开也看不到独立的待办行', async () => {
  const bad = await mutant('model', "  for (const it of flow) {\n    if (it.type === 'user' || it.solo) {",
    "  let passed = false;\n  for (const it of flow) {\n    if (passed && it.type === 'work') { out.push(it); continue; }\n    if (it.type === 'text' && it === flow.filter((x) => x.type === 'text').pop()) passed = true;\n    if (it.type === 'user' || it.solo) {");
  const u = bad.buildUnits(tailWork(NOW - HOUR), {}, NOW)[0];
  assert.deepEqual(kinds(u.items), ['work', 'text', 'work'], '变异体：结论之后的过程没切，整段放行');
  assert.deepEqual(kinds(u.items[2].items), ['think', 'tool', 'todo', 'think', 'tool'], '变异体：待办成了过程段里的一条');
});

test('被叫醒的回合没有用户气泡，来源取头上的', () => {
  const us = model.buildUnits(script(), {}, NOW);
  assert.equal(us[1].woken, true);
  assert.equal(us[1].origin, 'renew');
  assert.equal(us[1].user, null);
  assert.equal(us[0].woken, false, '用户开口的回合不算被叫醒');
  assert.equal(us[2].origin, 'backgroundResult');
});

test('对照：来源不看头，被叫醒的回合也被当成用户回合', async () => {
  const bad = await mutant('model', "unit.origin = unit.header ? (unit.header.origin || 'userInput') : 'userInput';",
                     "unit.origin = 'userInput';");
  const us = bad.buildUnits(script(), {}, NOW);
  assert.equal(us[1].woken, false);
});

// 两条命令的回合（两条才成段）：段怎么开合、折叠头写什么，都拿它测
function segTurn(state, extra) {
  const a = NOW - HOUR;
  return [head('t', 'userInput', state, a, extra), user('t', a, '跑一下'),
    tool('t', a + 10, 'Bash', 'success', { input: { command: 'ls' }, endedAt: a + 20 }),
    tool('t', a + 12, 'Bash', 'success', { input: { command: 'git status' }, endedAt: a + 22 })];
}

test('回合的状态只认头：做完了收起，进行中也收起（照 ZCode：过程无论进行中还是做完了都是一行）', () => {
  const us = model.buildUnits(script(), {}, NOW);
  const works = (u) => u.items.filter((it) => it.type === 'work').map((it) => it.open);
  const done = model.buildUnits(segTurn('success', { endedAt: NOW - HOUR + 100 }).concat([say('t', NOW - HOUR + 50, '好了')]), {}, NOW)[0];
  assert.deepEqual(works(done), [false], '做完的回合过程收起');
  assert.deepEqual([us[0].running, us[1].running, us[3].running], [false, false, false]);
  const live = model.buildUnits(segTurn('running'), {}, NOW)[0];
  assert.equal(live.running, true);
  assert.deepEqual(works(live), [false], '进行中的回合过程也收成一行，头上写它此刻在干什么');
});

test('对照：进行中的回合过程摊开——正在跑的命令全露在外面，不是一行', async () => {
  const bad = await mutant('model', "it.open = unit.state === 'error' || (!unit.stopped && !unit.running && !unit.hasText);",
    'it.open = unit.abnormal || unit.running || (!unit.running && !unit.hasText);');
  assert.deepEqual(bad.buildUnits(segTurn('running'), {}, NOW)[0].items.filter((it) => it.type === 'work').map((it) => it.open), [true]);
});

test('收起之后什么都看不到的回合不收起：只有一段过程、没有正文', () => {
  assert.equal(model.buildUnits(segTurn('success'), {}, NOW)[0].items[0].open, true, '没有正文的过程不收起');
  const withText = segTurn('success').concat([say('t', NOW - HOUR + 30, '好了')]);
  assert.equal(model.buildUnits(withText, {}, NOW)[0].items[0].open, false, '有正文了就收起');
});

test('对照：去掉「没有正文就不收起」，只有工具的回合被收成一行头', async () => {
  const bad = await mutant('model', "it.open = unit.state === 'error' || (!unit.stopped && !unit.running && !unit.hasText);",
    "it.open = unit.state === 'error';");
  assert.equal(bad.buildUnits(segTurn('success'), {}, NOW)[0].items[0].open, false);
});

test('被停掉的回合过程也收起（用户拍板「停止时，会话的全部执行过程都展开了，不要展开」），出错的回合过程摊开；两种都没有结论，已有的正文各成一行留在过程区外面，折叠头写明「已停止」「执行出错」', () => {
  // 中断标记的回合号是空的（后端就这么给）：它并进前面那个回合
  const base = segTurn('cancelled').concat([R('', 'marker', NOW - HOUR + 30, { mkind: 'interrupted', text: '已中断回复' }),
    say('t', NOW - HOUR + 40, '做到一半')]);
  const us = model.buildUnits(base, {}, NOW);
  assert.equal(us.length, 1, '中断标记没有自成一段');
  const u = us[0];
  assert.equal(u.stopped, true);
  assert.equal(u.abnormal, true);
  assert.equal(u.items[0].open, false, '被停的回合：过程段收成一行，头上的状态词写明停在那儿');
  assert.equal(u.tail.length, 1, '中断痕迹留在回合尾');
  assert.deepEqual(kinds(u.items), ['work', 'text']);
  assert.deepEqual(kinds(u.items[0].items), ['group'], '两条只读命令并成一个查阅组');
  assert.equal(u.final, null);
  assert.equal(meta.workSummary(u.items[0], u), '已停止 · 已查阅 2 项', 'ls / git status 是只读的，算查阅');
  const err = model.buildUnits([head('t', 'userInput', 'error', NOW - HOUR), user('t', NOW - HOUR, 'x'),
    think('t', NOW - HOUR + 10, 'y'), think('t', NOW - HOUR + 12, 'y2'), say('t', NOW - HOUR + 20, 'z')], {}, NOW)[0];
  assert.equal(err.abnormal, true);
  assert.equal(err.items[0].open, true);
  assert.deepEqual(kinds(err.items), ['work', 'text']);
  assert.deepEqual(kinds(err.items[0].items), ['think', 'think']);
  assert.equal(err.final, null, '出错的回合同样没有结论：正文不带操作栏');
  assert.equal(meta.workSummary(err.items[0], err), '执行出错 · 思考');
});

test('对照：被停的回合过程也摊开——拿掉判据里「不是被停的」那一条', async () => {
  const bad = await mutant('model', "it.open = unit.state === 'error' || (!unit.stopped && !unit.running && !unit.hasText);",
    "it.open = unit.state === 'error' || (!unit.running && !unit.hasText);");
  const rows = segTurn('cancelled').concat([R('', 'marker', NOW - HOUR + 30, { mkind: 'interrupted', text: '已中断回复' })]);
  assert.equal(bad.buildUnits(rows, {}, NOW)[0].items[0].open, true, '对照自己失效了：被停的回合过程摊开了');
  assert.equal(bad.buildUnits(segTurn('success').concat([say('t', NOW - HOUR + 30, '好了')]), {}, NOW)[0].items[0].open, false,
    '做完有正文的回合照旧收起（对照只动被停的那一格）');
});

test('对照：中断不再算出事，折叠头也不再写「已停止」', async () => {
  const bad = await mutant('model', "unit.stopped = unit.state === 'cancelled' || rows.some((r) => r.kind === 'marker' && r.mkind === 'interrupted');",
                     "unit.stopped = unit.state === 'cancelled';");
  const rows = segTurn('success').concat([R('', 'marker', NOW - HOUR + 30, { mkind: 'interrupted', text: '' }),
    say('t', NOW - HOUR + 40, '做到一半')]);
  const u = bad.buildUnits(rows, {}, NOW)[0];
  assert.equal(u.stopped, false);
  assert.equal(u.abnormal, true, '中断痕迹本身仍算出事');
  assert.equal(meta.workSummary(u.items[0], u), '已查阅 2 项', '折叠头不再写「已停止」');
  const noTail = bad.buildUnits(rows.slice(0, 4), {}, NOW)[0];
  assert.equal(noTail.abnormal, false);
});

test('中断、模型切换、压缩续接并进前面最近的回合；进程退出与原始提示不画', () => {
  const a = NOW - HOUR;
  const us = model.buildUnits([head('t1', 'userInput', 'cancelled', a), user('t1', a, 'x'),
    R('', 'marker', a + 10, { mkind: 'model_switched', text: 'glm-5.3' }),
    R('', 'marker', a + 20, { mkind: 'interrupted', text: '' }),
    R('', 'marker', a + 25, { mkind: 'exit', text: '' }),
    R('', 'marker', a + 26, { mkind: 'raw', text: '已回滚' }),
    head('t2', 'userInput', 'success', a + 1000), user('t2', a + 1000, 'y'),
    say('t2', a + 2000, 'z'),
    R('', 'marker', a + 2100, { mkind: 'renew', text: '上下文压缩' })], {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t1', 't2'], '两种标记并进了 t1，压缩并进了 t2；退出与原始提示没有成段');
  assert.equal(us[0].tail.length, 1, '中断是 t1 尾上的痕迹');
  assert.equal(us[0].rows.some((r) => r.mkind === 'exit' || r.mkind === 'raw'), false, '也没并进回合');
  assert.deepEqual(kinds(us[0].items), ['mark'], '模型切换是 t1 里的一件事：只有这一条，自己成一行');
  assert.deepEqual([us[0].items[0].solo, us[0].items[0].hist], [true, false],
    '模型切换按原位单独成行（用户拍板「切模型必须要在外面的」）：不进过程段、也不随「已工作」收起');
  assert.equal(us[0].stopped, true);
  assert.deepEqual(kinds(us[1].items), ['text', 'mark'], '压缩续接排在 t2 的结论后面');
  assert.equal(us[1].items[1].row.mkind, 'renew');
  assert.equal(us[1].final.row.text, 'z', '结论还是最后一条正文');
});

test('模型切换夹在过程中间：把过程切成两段，自己常显在外层；压缩的分割线对照——照样收进「已工作」', () => {
  const a = NOW - HOUR;
  const note = 'lanzi-Lanz-Medium-V';
  const us = model.buildUnits([head('t', 'userInput', 'cancelled', a), think('t', a + 10, '先看看'),
    tool('t', a + 12, 'Read', 'success', { input: { file_path: 'x' }, endedAt: a + 20 }),
    R('', 'marker', a + 30, { mkind: 'model_switched', text: note }),
    think('t', a + 40, '接着想'), tool('t', a + 45, 'Edit', 'success', { input: { file_path: 'y' }, endedAt: a + 50 }),
    say('t', a + 60, '好了')], {}, NOW);
  assert.deepEqual(kinds(us[0].items), ['work', 'mark', 'work', 'text'], '前一段过程、切模型那一行、后一段过程、结论');
  assert.deepEqual([us[0].items[1].type, us[0].items[1].solo, us[0].items[1].row.text],
    ['mark', true, note], '单独成一行：不进过程段、不随过程折叠');
  assert.equal(us[0].items[1].hist, false, '「已工作」收起也常显：不归进折叠层');
  assert.equal(us[0].histCount, 2, '过程段里只数前后两段过程（各 1 个条目），切模型不算');
  assert.equal(us[0].final, null, '被停的回合没有结论，正文照原位各成一行');
  const comp = model.buildUnits([head('c', 'userInput', 'success', a), think('c', a + 10, '想'),
    R('', 'marker', a + 20, { mkind: 'renew', text: '上下文压缩' }), say('c', a + 30, '答')], {}, NOW)[0];
  assert.equal(comp.items[1].hist, true, '对照：压缩的分割线收进「已工作」（用户拍板「收拢，展开时才看得见」）');
});

test('对照：进程退出也当分割线，并进了前面的回合', async () => {
  const bad = await mutant('model', "  && (row.mkind === 'renew' || row.mkind === 'interrupted' || row.mkind === 'model_switched');",
    "  && (row.mkind === 'renew' || row.mkind === 'interrupted' || row.mkind === 'model_switched' || row.mkind === 'exit');");
  const a = NOW - HOUR;
  const us = bad.buildUnits([head('t1', 'userInput', 'success', a), user('t1', a, 'x'),
    R('', 'marker', a + 10, { mkind: 'exit', text: '' })], {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t1'], '变异体：名单之外的没成段，并进了 t1');
  assert.equal(us[0].rows.some((r) => r.mkind === 'exit'), true, '变异体：名单之外的标记进了回合的行');
  assert.deepEqual(kinds(us[0].items), [], '装配不认它：没有画出来');
});

test('先停止后切模型：中断痕迹留在原位，不挪到回合尾盖在切模型行下面', () => {
  const a = NOW - HOUR;
  const us = model.buildUnits([head('t', 'userInput', 'cancelled', a), user('t', a, 'x'),
    think('t', a + 10, '想'), tool('t', a + 12, 'Read', 'success', { input: { file_path: 'p' }, endedAt: a + 14 }),
    R('', 'marker', a + 20, { mkind: 'interrupted', text: '已中断回复' }),
    R('', 'marker', a + 26, { mkind: 'model_switched', text: 'lanzi-Lanz-Medium-V' })], {}, NOW)[0];
  assert.deepEqual(kinds(us.items), ['work', 'mark', 'mark'], '先停止、后切模型：中断在过程之后、切模型之前');
  assert.equal(us.items[1].row.mkind, 'interrupted');
  assert.equal(us.items[2].row.mkind, 'model_switched');
  assert.equal(us.items[1].hist, false, '中断是单独成行的，不随「已工作」收起');
  assert.equal(us.tail.length, 0, '中断不再留在回合尾（否则跑到切模型行下面）');
  const alone = model.buildUnits([head('t', 'userInput', 'cancelled', a), user('t', a, 'x'),
    think('t', a + 10, '想'), think('t', a + 12, '再想'), R('', 'marker', a + 20, { mkind: 'interrupted', text: '已中断回复' })], {}, NOW)[0];
  assert.deepEqual(kinds(alone.items), ['work'], '对照：后面没有原位行时，中断照旧留在回合尾');
  assert.equal(alone.tail.length, 1);
});

test('警示不画；后台任务完成的通知不画成行，它叫醒的那个回合标题就是它（用户拍板「另起一个标题头」）', () => {
  const a = NOW - HOUR;
  const note = '<task-notification><summary>后台编译跑完</summary><result>2 处警告</result></task-notification>';
  const us = model.buildUnits([head('t1', 'userInput', 'success', a), user('t1', a, 'x'), say('t1', a + 10, 'y'),
    R('', 'marker', a + 20, { mkind: 'audit', text: '本回合尝试执行 git push' }),
    R('', 'marker', a + 30, { mkind: 'sysnote', text: note, skind: 'task-notification' }),
    R('', 'marker', a + 35, { mkind: 'sysnote', text: '纯注入的提示', skind: '' }),
    head('t3', 'backgroundResult', 'success', a + 1000), say('t3', a + 1100, '编译通过了')], {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t1', 't3'], '警示、通知、纯注入都没有成段');
  assert.equal(us[1].note, note, '通知挂到了它叫醒的那个回合上');
  assert.equal(us[1].woken, true);
  assert.equal(us[0].note, '', '不是下一个回合的不挂');
  assert.equal(model.srcText(us[1]), '后台任务完成 · 后台编译跑完', '标题带状态词与通知里的任务名');
});

test('通知夹在还没跑完的回合中间：不喂给旧回合（喂了也显示不出标题头），等真正的新回合再挂', () => {
  const a = NOW - HOUR;
  const note = '<task-notification><status>completed</status><summary>Background command "后台解压" completed</summary></task-notification>';
  const us = model.buildUnits([head('t1', 'userInput', 'running', a), user('t1', a, 'x'), say('t1', a + 10, 'y'),
    R('', 'marker', a + 20, { mkind: 'sysnote', text: note, skind: 'task-notification' }),
    say('t1', a + 30, '还在干活'),
    head('t2', 'backgroundResult', 'success', a + 1000), say('t2', a + 1100, '完成了')], {}, NOW);
  assert.equal(us[0].note, '', 'busy 回合不消费通知（挂给它标题头显示不出来，note 白丢）');
  assert.equal(us[1].note, note, '唤醒回合拿到通知');
  assert.equal(model.srcText(us[1]), '后台任务完成 · 后台解压');
});

test('对照：通知喂给任何下一个回合（旧行为）——夹在 busy 回合中间时唤醒回合没了标题', async () => {
  const bad = await mutant('model', "if (note && fresh) { unit.note = note; note = ''; }",
    "if (note) { unit.note = note; note = ''; }");
  const a = NOW - HOUR;
  const us = bad.buildUnits([head('t1', 'userInput', 'running', a), say('t1', a + 10, 'y'),
    R('', 'marker', a + 20, { mkind: 'sysnote', text: '<summary>后台编译跑完</summary>', skind: 'task-notification' }),
    say('t1', a + 30, '还在干活'),
    head('t2', 'backgroundResult', 'success', a + 1000), say('t2', a + 1100, '完成了')], {}, NOW);
  assert.equal(us[0].note !== '' || us[1].note, true, '变异体：note 挂错地方，唤醒回合拿不到');
  assert.equal(us[1].note, '', '变异体：唤醒回合没有 note');
  assert.equal(bad.srcText(us[1]), '后台任务结束', 'note 丢了写中性词，不谎报完成');
});

test('标题头：通知里没带可写的写「后台任务结束」；自动续接写明来历', () => {
  const a = NOW - HOUR;
  const bare = model.buildUnits([head('t', 'backgroundResult', 'success', a + 10), say('t', a + 20, '编译通过')],
    {}, NOW)[0];
  assert.equal(model.srcText(bare), '后台任务结束', 'note 没挂上写中性词（不知道是完成还是被杀）');
  const us = model.buildUnits(script(), {}, NOW);
  assert.equal(model.srcText(us[1]), '上下文超窗，自动续接');
  assert.equal(model.srcText(us[2]), '后台任务结束', '后台任务叫醒、没带通知的：中性词');
  assert.equal(model.bgNoteTitle('<task-notification><result>只有结果</result></task-notification>'), '后台任务完成 · 只有结果');
  assert.equal(model.bgNoteTitle(''), '后台任务完成');
});

test('后台任务通知的标题按状态写（用户拍板「zcode的后台任务完成分割都是有任务名的」；被杀的不许谎报完成）', () => {
  const shell = (inner) => `<task-notification><task-id>b1</task-id><tool-use-id>c1</tool-use-id>${inner}</task-notification>`;
  // CLI 真实形态：命令壳的 summary，任务名取引号里的
  assert.equal(model.bgNoteTitle(shell('<output-file>x</output-file><status>completed</status>'
    + '<summary>Background command "后台解压两份 SSH 日志" completed (exit code 0)</summary>')),
  '后台任务完成 · 后台解压两份 SSH 日志');
  // 被杀两档：超时限 / 内存吃紧——原样谎报「完成」就是撒谎（用户实锤的错误分割）
  assert.equal(model.bgNoteTitle(shell('<status>killed</status>'
    + '<summary>Background command "启动接收服务器" was stopped after reaching its background time limit</summary>')),
  '后台任务被终止 · 启动接收服务器（达到后台时限）');
  assert.equal(model.bgNoteTitle(shell('<status>killed</status>'
    + '<summary>Background command "批处理" stopped because the system is running low on memory</summary>')),
  '后台任务被终止 · 批处理（系统内存吃紧）');
  // 失败与被停族
  assert.equal(model.bgNoteTitle(shell('<status>failed</status><summary>编译挂了</summary>')), '后台任务失败 · 编译挂了');
  assert.equal(model.bgNoteTitle(shell('<status>stopped</status><summary>"跑一半" 被停</summary>')), '后台任务被终止 · 跑一半');
  // 子代理通知：无引号壳，summary 全文当名字；HTML 实体还原（&amp; 最后还原防二次解转义）
  assert.equal(model.bgNoteTitle('<task-notification><status>completed</status><summary>编译 &amp; 打包都完了</summary></task-notification>'),
    '后台任务完成 · 编译 & 打包都完了');
  // 无 status 标签（旧格式 / 测试构造）：照完成写
  assert.equal(model.bgNoteTitle('<task-notification><summary>后台编译跑完</summary></task-notification>'),
    '后台任务完成 · 后台编译跑完');
  // 什么都没有：至少带状态词（srcText 对空 note 另有兜底，不走这里）
  assert.equal(model.bgNoteTitle(''), '后台任务完成');
  // 摘要超长被后端截到上限：闭合标签补回来了，任务名照样取得到；硬截切掉闭合标签的话就只剩状态词
  const longNote = '<task-notification><status>completed</status><summary>Background command "任务名" finished '
    + '长'.repeat(9000) + '</summary></task-notification>';
  assert.equal(model.bgNoteTitle(longNote.slice(0, 8000) + '</summary></task-notification>'), '后台任务完成 · 任务名');
  assert.equal(model.bgNoteTitle(longNote.slice(0, 8000)), '后台任务完成');
});

test('团队通知退役（成员的完成 / 汇报叫醒了这一回合的那一行）：回放的旧数据里夹着也不画、不挂回合的标题、不把前后的过程隔开；后台任务通知照旧挂到它叫醒的那个回合上', () => {
  const a = NOW - HOUR;
  const note = '[团队] worker#1 完成了任务 #3：登录模块改完了';
  const us = model.buildUnits([head('t', 'renew', 'success', a), think('t', a + 10, '先看看它交的'),
    tool('t', a + 12, 'Read', 'success', { input: { file_path: 'x' }, endedAt: a + 20 }),
    R('', 'marker', a + 30, { mkind: 'sysnote', text: note, skind: 'team-note' }),
    think('t', a + 40, '没问题'), tool('t', a + 45, 'Edit', 'success', { input: { file_path: 'y' }, endedAt: a + 50 }),
    say('t', a + 60, '收到，我接着合')], {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t'], '还是那一个回合，不成散段');
  assert.deepEqual(kinds(us[0].items), ['work', 'text'], '前后两段过程连成一段：中间没有通知那一行');
  assert.deepEqual(kinds(us[0].items[0].items), ['think', 'tool', 'think', 'tool'], '条目都在，行序不乱');
  assert.ok(rising(us[0].rows.map((r) => r.rowId)), '行序不乱');
  assert.equal(us[0].note, '', '团队通知不挂回合的标题');
  assert.equal(model.srcText(us[0]), '上下文超窗，自动续接', '标题头写的是头上带的来源');
  assert.equal(us[0].final.row.text, '收到，我接着合', '结论仍是最后一条正文');
  // 纯注入的提示照旧不画；后台任务通知不画成行、挂到它叫醒的那个回合的标题上
  const mixed = model.buildUnits([head('t', 'userInput', 'success', a), user('t', a, 'x'),
    R('', 'marker', a + 10, { mkind: 'sysnote', text: '纯注入的提示', skind: '' }),
    R('', 'marker', a + 12, { mkind: 'sysnote', text: note, skind: 'team-note' }),
    R('', 'marker', a + 14, { mkind: 'sysnote', text: '<task-notification>跑完</task-notification>', skind: 'task-notification' }),
    head('t3', 'backgroundResult', 'running', a + 1000)], {}, NOW);
  assert.deepEqual(mixed.map((u) => u.key), ['t', 't3'], '系统提示都不成段');
  assert.equal(mixed[0].rows.some((r) => r.mkind === 'sysnote'), false, '系统提示行一行都不进展示模型');
  assert.equal(mixed[1].note, '<task-notification>跑完</task-notification>', '任务通知挂在下一个回合上');
  assert.equal(mixed[0].note, '', '团队通知不去挂回合的标题');
});

test('团队通知那一行的文案（teamNoteLine）随团队机制退役：text.js 不再导出它，分割线上没有那一种；流里认得出它的只剩展示模型撤回合用的那一段', () => {
  assert.equal(text.teamNoteLine, undefined);
  for (const rel of ['text.js', 'bits.jsx', 'items.jsx', 'turn.jsx', 'work.jsx']) {
    const src = read(rel);
    assert.ok(!src.includes('teamNoteLine') && !src.includes('team-note') && !src.includes('团队通知') && !src.includes('[团队]'),
      rel + ' 里还留着团队通知');
  }
  // 判定只在展示模型这一处：它之外的流模块没有按前缀、按来源 team_notice 分支的地方
  for (const rel of ['text.js', 'bits.jsx', 'items.jsx', 'turn.jsx', 'work.jsx', 'conv.jsx', 'convmodel.js', 'ledger.js', 'toolmeta.js', 'timeline.js']) {
    const src = read(rel);
    assert.ok(!src.includes('[团队]') && !src.includes('team_notice'), rel + ' 里另有一处团队通知的判定');
  }
  const src = read('model.js');
  assert.equal(src.split("startsWith(TEAM_NOTE)").length - 1, 1, '前缀判定只有一处');
  assert.equal(src.split('TEAM_NOTE_SHAPE.some').length - 1, 1, '句式判定只有一处');
  assert.equal(src.split("row.origin === TEAM_NOTICE").length - 1, 1, '按来源撤回合只有一处');
});

test('对照：中断不并进回合，成了回合之间的一条散标记', async () => {
  const bad = await mutant('model', '        if (last) {', "        if (last && row.mkind !== 'interrupted') {");
  const a = NOW - HOUR;
  const us = bad.buildUnits([head('t1', 'userInput', 'success', a), user('t1', a, 'x'),
    R('', 'marker', a + 10, { mkind: 'interrupted', text: '' })], {}, NOW);
  assert.deepEqual(us.map((u) => u.key), ['t1', '@' + rid]);
  assert.equal(us[1].rows[0].mkind, 'interrupted');
  assert.equal(us[0].tail.length, 0);
});

test('协作回传的通知行不进任何单元（用户拍板：通知行是冗余通道，不画进主窗）', () => {
  const a = NOW - HOUR;
  const us = model.buildUnits([head('t', 'userInput', 'success', a), user('t', a, 'x'),
    R('', 'peer_notify', a + 10, { name: '识图', text: '回传' }), say('t', a + 20, 'y')], {}, NOW);
  assert.equal(us.length, 1);
  assert.equal(us[0].rows.some((r) => r.kind === 'peer_notify'), false);
});

test('对照：通知行进了散段，主窗里多出一条标记', async () => {
  const bad = await mutant('model', "    if (!DRAWN_KINDS.has(row.kind)) continue;\n", '');
  const a = NOW - HOUR;
  const us = bad.buildUnits([head('t', 'userInput', 'success', a), user('t', a, 'x'),
    R('', 'peer_notify', a + 10, { name: '识图', text: '回传' }), say('t', a + 20, 'y')], {}, NOW);
  assert.equal(us.length, 2);
  assert.equal(us[1].loose, true);
});

test('回合的「已工作」里装什么：最后一条正文之前的一切（过程、中间说的话都算），用户续的话不收；一条正文都还没有时是全部；结论之后的过程留在外面', async () => {
  const a = NOW - MIN;
  const marked = (u) => u.items.map((it) => it.type + (it.hist ? '*' : ''));
  const rows = [head('t', 'userInput', 'success', a), user('t', a, 'q'), think('t', a + 10, '想'), say('t', a + 20, '中间说明'),
    tool('t', a + 30, 'Bash', 'success', { input: { command: 'ls' }, endedAt: a + 40 }), user('t', a + 50, '继续'),
    tool('t', a + 70, 'Edit', 'success', { input: { file_path: '/p/a.py' }, endedAt: a + 80 }), say('t', a + 90, '结论')];
  const u = model.buildUnits(rows, {}, NOW)[0];
  assert.equal(u.final.row.text, '结论', '结论是最后一条正文');
  assert.deepEqual(marked(u), ['think*', 'text*', 'tool*', 'user', 'tool*', 'text'],
    '结论之前的过程与中间说明都收进去；续话的气泡留在原位；结论留在外面');
  assert.equal(u.histCount, 4);
  // 记号按位置打、不看回合在不在跑：这一层从回合一开始就在，收不收另由 viewmem.js 定
  const fresh = model.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'q'), think('t', a + 10, '想')], {}, NOW)[0];
  assert.deepEqual(marked(fresh), ['think*'], '一条正文都还没有：全部在里面');
  assert.equal(fresh.final, null, '在跑的回合没有结论');
  const later = model.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'q'), think('t', a + 10, '想'),
    say('t', a + 20, '在跑时说的话'), tool('t', a + 30, 'Bash', 'running', { input: { command: 'ls' } }),
    tool('t', a + 32, 'Bash', 'running', { input: { command: 'pwd' } })], {}, NOW)[0];
  assert.deepEqual(marked(later), ['think*', 'text', 'work'], '最后一条正文之后的过程留在外面');
  const stopped = model.buildUnits([head('t', 'userInput', 'cancelled', a), user('t', a, 'q'), think('t', a + 10, '想'),
    say('t', a + 20, 'x')], {}, NOW)[0];
  assert.equal(stopped.final, null, '被停的回合没有结论');
  assert.deepEqual(marked(stopped), ['think*', 'text']);
  // 对照一：中间说的话不收
  const noSay = await mutant('model', "    it.hist = (last < 0 || i < last) && it.type !== 'user' && !staysOut(it);\n",
    "    it.hist = (last < 0 || i < last) && it.type !== 'user' && !staysOut(it) && it.type !== 'text';\n");
  assert.deepEqual(marked(noSay.buildUnits(rows, {}, NOW)[0]), ['think*', 'text', 'tool*', 'user', 'tool*', 'text'],
    '对照自己失效了：中间说明没被收进去');
  // 对照二：不看位置，结论之后的过程也收
  const after = await mutant('model', "    it.hist = (last < 0 || i < last) && it.type !== 'user' && !staysOut(it);\n",
    "    it.hist = it.type !== 'user' && !staysOut(it);\n");
  assert.deepEqual(marked(after.buildUnits(rows, {}, NOW)[0]), ['think*', 'text*', 'tool*', 'user', 'tool*', 'text*'],
    '对照自己失效了：结论本身也被收进去了');
});

test('纯说话的回合不设过程区：进行中正文直接平铺，做完原地成为结论、不挪动', () => {
  const a = NOW - MIN;
  const live = model.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'q'),
    say('t', a + 100, '正在说')], {}, NOW)[0];
  assert.deepEqual(kinds(live.items), ['text']);
  assert.equal(live.histCount, 0, '结论之前什么都没有：「已工作」收不起来');
  const done = model.buildUnits([head('t', 'userInput', 'success', a), user('t', a, 'q'),
    say('t', a + 100, '说完了')], {}, NOW)[0];
  assert.deepEqual(kinds(done.items), ['text']);
});

test('没有头的回合（快照从中间截断）：只有「会话正忙且当前回合是它」才算在跑', () => {
  const rows = [say('x', NOW - MIN, '接着说'), tool('x', NOW - 500, 'Bash', 'running', { input: { command: 'ls' } })];
  assert.equal(model.buildUnits(rows, { busy: true, curTurn: 'x' }, NOW)[0].running, true);
  assert.equal(model.buildUnits(rows, { busy: true, curTurn: 'y' }, NOW)[0].running, false);
  assert.equal(model.buildUnits(rows, {}, NOW)[0].state, '');
  const u = model.buildUnits(rows, { busy: true, curTurn: 'x' }, NOW)[0];
  assert.equal(u.user, null);
  assert.deepEqual(kinds(u.items), ['text', 'tool'], '还在跑的回合没有结论：已有的正文照原位各成一行、不折叠；只有一条工具，不套汇总头');
  assert.equal(u.items[1].row.status, 'running');
});

test('连续的查阅类工具压成一个统计组；写命令、出错的行不进组', () => {
  const a = NOW - HOUR;
  const rows = [head('t', 'userInput', 'success', a), user('t', a, 'x'),
    tool('t', a + 1, 'Read', 'success', { input: { file_path: 'a.py' } }),
    tool('t', a + 2, 'Grep', 'success', { input: { pattern: 'foo' } }),
    tool('t', a + 3, 'Bash', 'success', { input: { command: 'rg -n foo src' } }),
    tool('t', a + 4, 'Bash', 'success', { input: { command: 'git commit -m x' } }),
    tool('t', a + 5, 'Read', 'error', { input: { file_path: 'b.py' } }),
    tool('t', a + 6, 'Glob', 'success', { input: { pattern: '*.md' } }),
    tool('t', a + 7, 'Read', 'success', { input: { file_path: 'c.py' } }),
    say('t', a + 9, '好')];
  const items = model.buildUnits(rows, {}, NOW)[0].items[0].items;
  assert.deepEqual(kinds(items), ['group', 'tool', 'tool', 'group']);
  assert.equal(items[0].rows.length, 3);
  assert.equal(items[3].rows.length, 2, '出错的行把组断开，之后的查阅另起一组');
  assert.equal(meta.quietSummary(items[0].rows), '2 搜索 · 1 文件');
});

test('段里只有一条查阅不成组：压成「查阅 1 命令」反而要多点一下才看得见是哪条', () => {
  const a = NOW - HOUR;
  // 想了一下、看了一眼状态：两条才成段，段里的这一条查阅不成组
  const one = [head('t', 'userInput', 'success', a), user('t', a, 'x'), think('t', a + 1, '先看看状态'),
    tool('t', a + 2, 'Bash', 'success', { input: { command: 'git status' } }), say('t', a + 9, '好')];
  const u = model.buildUnits(one, {}, NOW)[0];
  assert.deepEqual(kinds(u.items), ['work', 'text'], '结论照旧在过程段外面');
  assert.deepEqual(kinds(u.items[0].items), ['think', 'tool']);
  assert.equal(u.items[0].items[1].row.tool, 'Bash');
  // 两条查阅才成组
  const two = one.slice(0, 4).concat([tool('t', a + 3, 'Read', 'success', { input: { file_path: 'c.py' } })], one.slice(4));
  assert.deepEqual(kinds(model.buildUnits(two, {}, NOW)[0].items[0].items), ['think', 'group']);
});

test('对照：单条查阅也压成组，得多点一下才看得见是哪条', async () => {
  const bad = await mutant('model',
    "  seg.items = items.flatMap((it) => (it.type === 'group' && it.rows.length < 2 ? it.rows : it));",
    '  seg.items = items;');
  const a = NOW - HOUR;
  const rows = [head('t', 'userInput', 'success', a), user('t', a, 'x'), think('t', a + 1, '先看看状态'),
    tool('t', a + 2, 'Bash', 'success', { input: { command: 'git status' } }), say('t', a + 9, '好')];
  assert.deepEqual(kinds(bad.buildUnits(rows, {}, NOW)[0].items[0].items), ['think', 'group']);
});

test('对照：出错的查阅行也进了组，失败被藏进折叠里', async () => {
  const bad = await mutant('model', "if (isQuietTool(row.tool, row.input) && row.status !== 'error') {",
                     'if (isQuietTool(row.tool, row.input)) {');
  const a = NOW - HOUR;
  const rows = [head('t', 'userInput', 'success', a), user('t', a, 'x'),
    tool('t', a + 1, 'Read', 'success', { input: { file_path: 'a.py' } }),
    tool('t', a + 2, 'Read', 'error', { input: { file_path: 'b.py' } })];
  assert.equal(bad.buildUnits(rows, {}, NOW)[0].items[0].items[0].rows.length, 2);
});

test('子代理单独成行（用户令「zcode的子代理是单独出来的」）：行按调用号并进它自己的条目，对不上的也单独成行；前后的过程被切成两段', () => {
  const a = NOW - HOUR;
  const rows = [head('t', 'userInput', 'success', a), user('t', a, 'x'),
    think('t', a, '想一想'),
    tool('t', a + 4000, 'Task', 'success', { tid: 'call1', input: { description: '查一下' } }),
    R('t', 'subagent', a + 5000, { tid: 'call1', status: 'success', summary: '查完了', childTopic: 'sub:abc12345' }),
    R('t', 'subagent', a + 6000, { tid: 'call9', status: 'running', summary: '没对上', childTopic: '' }),
    R('', 'peer_notify', a + 7000, { name: '协作成员', text: '回传' }),
    tool('t', a + 8000, 'Read', 'success', { input: { file_path: 'a.c' }, endedAt: a + 8100 }),
    tool('t', a + 8500, 'Grep', 'success', { input: { pattern: 'x' }, endedAt: a + 8600 }),
    say('t', a + 20000, '好')];
  const u = model.buildUnits(rows, {}, NOW)[0];
  // 思考只有一条：不套汇总头；子代理两行各自单独；子代理之后的两条查阅成一段；结论在外面
  assert.deepEqual(kinds(u.items), ['think', 'agent', 'agent', 'work', 'text']);
  assert.equal(u.items[1].sub.summary, '查完了', '配对的子代理行并进了它那一行，不单独画');
  assert.equal(u.items[2].sub, null, '对不上工具行的子代理行：自己成一行');
  assert.equal(u.items[0].ms, 4000, '思考到回合里的下一行为止（子代理那一行）');
  assert.equal(u.items[0].streaming, false);
  assert.equal(meta.workSummary(u.items[3], u), '已查阅 2 项', '子代理不进折叠头的统计');
  assert.equal(u.rows.some((r) => r.kind === 'peer_notify'), false, '通知行没混进回合');
});

test('对照：子代理行不并入它那一行——条目不知道子代理已经做完', async () => {
  const bad = await mutant('model', "if (isAgentTool(row.tool)) return { type: 'agent', key, row, sub: subs.get(row.tid) || null };",
    "if (isAgentTool(row.tool)) return { type: 'agent', key, row, sub: null };");
  const a = NOW - HOUR;
  const rows = [head('t', 'userInput', 'success', a), user('t', a, 'x'),
    tool('t', a, 'Task', 'success', { tid: 'call1', input: {} }),
    R('t', 'subagent', a + 1, { tid: 'call1', status: 'success', summary: '查完了' })];
  const u = bad.buildUnits(rows, {}, NOW)[0];
  assert.deepEqual(kinds(u.items), ['agent']);
  assert.equal(u.items[0].sub, null);
});

test('对照：配对的子代理行也单独成行——同一个子代理画了两行', async () => {
  const bad = await mutant('model', "if (row.kind === 'subagent' && subs.merged.has(row)) continue;", '');
  const a = NOW - HOUR;
  const rows = [head('t', 'userInput', 'success', a), user('t', a, 'x'),
    tool('t', a, 'Task', 'success', { tid: 'call1', input: {} }),
    R('t', 'subagent', a + 1, { tid: 'call1', status: 'success', summary: '查完了' })];
  assert.deepEqual(kinds(bad.buildUnits(rows, {}, NOW)[0].items), ['agent', 'agent']);
});

test('思考是不是逐字流出中看行上的记号，不看它在不在进行中回合的末尾；估不出时长（隔太久）就不报', () => {
  const a = NOW - 5000;
  const live = model.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'x'),
    think('t', a + 1000, '…')], {}, NOW)[0];
  const it = live.items[0];
  assert.equal(it.streaming, false, '想完了、下一条还没到：不算流出中');
  assert.equal(it.ms, 4000);
  const far = model.buildUnits([head('t', 'userInput', 'success', NOW - HOUR), user('t', NOW - HOUR, 'x'),
    think('t', NOW - HOUR, '…'), say('t', NOW - HOUR + 11 * MIN, '好')], {}, NOW)[0];
  assert.equal(far.items[0].ms, 0);
});

test('回合里 AI 有没有任何输出（运行指示的占位文案只在一个字都还没有时轮换）：正文、思考、工具、过程段都算说了', () => {
  const a = NOW - 5000;
  const base = () => [head('t', 'userInput', 'running', a), user('t', a, 'x')];
  const said = (rows) => model.buildUnits(rows, {}, NOW)[0].said;
  assert.equal(said(base()), false, '只有用户开口、什么都没来：没说');
  assert.equal(said(base().concat([think('t', a + 1000, '想')])), true, '来了思考');
  assert.equal(said(base().concat([Object.assign(think('t', a + 1000, '想'), { streaming: true })])), true, '思考正流出');
  assert.equal(said(base().concat([tool('t', a + 1000, 'Read', 'running')])), true, '来了工具，还在跑');
  assert.equal(said(segTurn('running')), true, '两条命令成段');
  assert.equal(said(base().concat([say('t', a + 1000, '说')])) , true, '来了正文');
  // 做完了的回合同样算：说过话的回合与只有过程的回合
  assert.equal(model.buildUnits(segTurn('success'), {}, NOW)[0].said, true);
  assert.equal(model.buildUnits(base().map((r) => (r.kind === 'turn_header' ? head('t', 'userInput', 'success', a) : r)), {}, NOW)[0].said, false);
});

test('对照：只认正文算「说了」——只有思考或工具的回合被当成还没开口，底下轮换「AI 正在思考中…」', async () => {
  const bad = await mutant('model', "unit.said = unit.hasText || unit.items.some((it) => it.type !== 'user');", 'unit.said = unit.hasText;');
  const a = NOW - 5000;
  const u = bad.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'x'), think('t', a + 1000, '想')], {}, NOW)[0];
  assert.equal(u.said, false, '变异体：来了思考也不算说了');
  assert.equal(u.hasText, false);
});

test('进行中的段此刻在干什么（段头上「正在××」跟着它走）：最后一条是流出中的思考→思考；在跑的工具→工具（查阅组里看排在最后的那个在跑的）；都不在跑→没有', () => {
  const th = (id, streaming) => ({ type: 'think', streaming, row: { rowId: id, text: 'x' } });
  const tl = (id, status) => ({ type: 'tool', row: { rowId: id, status } });
  const gr = (sts) => ({ type: 'group', rows: sts.map((status, i) => tl(10 + i, status)) });
  const seg = (items) => ({ items });
  assert.deepEqual(meta.segLive(seg([th(1, true)])), { kind: 'think', item: th(1, true) });
  assert.equal(meta.segLive(seg([tl(9, 'success'), th(1, true)])).kind, 'think', '前面有做完的工具：看最后一条');
  assert.equal(meta.segLive(seg([th(1, false)])), null, '想完了、下一条还没到');
  // 行上没带流出中的记号：不算在流出
  assert.equal(meta.segLive(seg([th(1, undefined)])), null);
  assert.deepEqual(meta.segLive(seg([th(1, true), tl(2, 'running')])), { kind: 'tool', item: tl(2, 'running') }, '思考后面来了工具：跟工具');
  assert.equal(meta.segLive(seg([tl(2, 'streaming_input')])).kind, 'tool', '入参还在流出的也算在跑');
  assert.equal(meta.segLive(seg([tl(2, 'success')])), null, '做完了');
  assert.equal(meta.segLive(seg([tl(2, 'error')])), null, '出了错');
  assert.equal(meta.segLive(seg([tl(2, 'cancelled')])), null, '被停了');
  assert.equal(meta.segLive(seg([gr(['success', 'running'])])).item.row.rowId, 11, '查阅组：最后那条在跑');
  assert.equal(meta.segLive(seg([gr(['running', 'success'])])).item.row.rowId, 10, '最后那条做完了、前面还有在跑的：跟那个在跑的');
  assert.equal(meta.segLive(seg([gr(['success', 'error'])])), null, '都不在跑');
  assert.equal(meta.segLive(seg([{ type: 'mark', row: {} }])), null, '别的条目');
  assert.equal(meta.segLive(seg([])), null);
  assert.equal(meta.segLive({}), null, '残缺的段不抛');
});

test('对照：段头不看行上「流出中」的记号——想完了、下一条还没到的思考还写成「正在思考」', async () => {
  const bad = await mutant('toolmeta', "if (last.type === 'think') return last.streaming ? { kind: 'think', item: last } : null;",
    "if (last.type === 'think') return { kind: 'think', item: last };");
  const th = { type: 'think', streaming: false, row: { rowId: 1, text: 'x' } };
  assert.equal(bad.segLive({ items: [th] }).kind, 'think');
  assert.equal(meta.segLive({ items: [th] }), null, '正版：不写');
});

test('对照：查阅组只看最后一条——前面还有在读的文件，头上却写成了汇总', async () => {
  const bad = await mutant('toolmeta', "      if (statusRunning(last.rows[i].row.status)) return { kind: 'tool', item: last.rows[i] };",
    "      if (i === last.rows.length - 1 && statusRunning(last.rows[i].row.status)) return { kind: 'tool', item: last.rows[i] };");
  const gr = { type: 'group', rows: [{ type: 'tool', row: { rowId: 10, status: 'running' } }, { type: 'tool', row: { rowId: 11, status: 'success' } }] };
  assert.equal(bad.segLive({ items: [gr] }), null);
  assert.equal(meta.segLive({ items: [gr] }).item.row.rowId, 10);
});

test('过程区还在不在跑：最后一行是思考而回合在跑，就算在跑（后面跟着正在流出的正文也一样）；做完了的工具、被停的回合不算', () => {
  const a = NOW - 5000;
  const segOf = (rows) => model.buildUnits(rows, {}, NOW)[0].items[0];
  // 一条做完的工具打头、一条思考收尾：两条才成段，段在不在跑看最后那条思考
  const base = () => [head('t', 'userInput', 'running', a), user('t', a, 'x'),
    tool('t', a + 500, 'Read', 'success', { input: { file_path: 'a' }, endedAt: a + 600 }), think('t', a + 1000, '想')];
  assert.equal(segOf(base()).running, true);
  // 正文不进过程段，在它后面逐字流出：前面这一段照样算在跑
  assert.equal(segOf(base().concat([R('t', 'assistant_text', a + 2000, { text: '说', model: 'm', streaming: true })])).running, true,
    '正文逐字流出中：过程区还在跑');
  assert.equal(segOf(base().concat([R('t', 'assistant_text', a + 2000, { text: '说', model: 'm' })])).running, true);
  // 回合不在跑了就不算：被停掉的回合，后面是说到一半的正文，过程区照样收成带头的一行
  const stopped = [head('t', 'userInput', 'cancelled', a), user('t', a, 'x'),
    tool('t', a + 500, 'Read', 'success', { input: { file_path: 'a' }, endedAt: a + 600 }), think('t', a + 1000, '想'),
    R('t', 'assistant_text', a + 2000, { text: '说了一半', model: 'm' })];
  assert.equal(segOf(stopped).running, false);
  const tooled = [head('t', 'userInput', 'running', a), user('t', a, 'x'), think('t', a + 500, '想'),
    tool('t', a + 1000, 'Read', 'success', { input: { file_path: 'a' }, endedAt: a + 1500 })];
  assert.equal(segOf(tooled).running, false, '最后一行是做完了的工具：不在跑');
  // 单独一条思考不成段，谈不上段在不在跑：它自己一行，头上的字看行上的记号
  assert.deepEqual(kinds(model.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'x'),
    think('t', a + 1000, '想')], {}, NOW)[0].items), ['think']);
});

test('对照：过程区在不在跑不看最后一行——思考还在流出，进行中的过程区就长出了折叠头', async () => {
  const bad = await mutant('model', "if (row.kind === 'reasoning') return unit.running && isLast;",
    "if (row.kind === 'reasoning') return false;");
  const a = NOW - 5000;
  const rows = [head('t', 'userInput', 'running', a), user('t', a, 'x'),
    tool('t', a + 500, 'Read', 'success', { input: { file_path: 'a' }, endedAt: a + 600 }), think('t', a + 1000, '想'),
    R('t', 'assistant_text', a + 2000, { text: '说', model: 'm', streaming: true })];
  assert.equal(model.buildUnits(rows, {}, NOW)[0].items[0].running, true, '对照：正版的在跑');
  assert.equal(bad.buildUnits(rows, {}, NOW)[0].items[0].running, false);
});

test('折叠头的三类：查阅、执行命令、改文件；子代理、待办、提问和没归类的工具不算', () => {
  const cat = (name, input) => meta.summaryCategory(name, input);
  assert.deepEqual([cat('Read', { file_path: 'a' }), cat('Grep', { pattern: 'x' }), cat('WebFetch', { url: 'u' }), cat('TodoRead', {})],
    ['explore', 'explore', 'explore', 'explore']);
  // 只读的 shell 命令算查阅，不算执行（用户令「zcode 中执行、查阅是同级别的，有查阅也该在头内显示」）；
  // 段里的查阅统计组本来就按 isQuietTool 分，段头汇总现在与它同一口径
  assert.deepEqual([cat('Bash', { command: 'ls' }), cat('Bash', { command: 'make' }), cat('Edit', {}), cat('Write', {})],
    ['explore', 'run', 'change', 'change'], '只读命令算查阅，改盘 / 构建类才算执行');
  assert.deepEqual([cat('Bash', { command: 'grep -rn x src' }), cat('Bash', { command: 'sed -n 1,9p a.py' }),
    cat('Bash', { command: 'git log --oneline' }), cat('Bash', { command: 'rm -rf x' }),
    cat('Bash', { command: 'sed -i s/a/b/ x.py' })],
    ['explore', 'explore', 'explore', 'run', 'run'], '看一眼不留痕的是查阅；带写能力的是执行');
  assert.deepEqual([cat('Task', {}), cat('TodoWrite', { todos: [] }), cat('mcp__harness__ask_user', {}), cat('mcp__x__y', {})],
    [null, null, null, null]);
});

test('提问行的文案照 ZCode：类别词「正在询问 / 已询问」+ 几个问题，行里不写问题本身；忽略、没答的写明', () => {
  assert.deepEqual(['mcp__harness__ask_user', 'AskUserQuestion', 'Bash'].map(meta.isAskTool), [true, true, false]);
  const ask = (status, output, questions) => R('t', 'tool_call', ++rid, { tool: 'mcp__harness__ask_user', status,
    input: { questions: questions || [{ question: '改动确认无误，要提交吗？', options: [{ label: '提交' }, { label: '先等等' }] }] },
    output });
  const brief = (row) => { const b = meta.toolBrief(row); return [b.word, b.text, b.title]; };
  assert.deepEqual(brief(ask('running')), ['正在询问', '1 个问题', '']);
  // 行上的结果是后端整理过的：「回答：问题 → 答案；…」
  const two = [{ question: '用方案 A 还是 B？' }, { question: '范围多大？', header: '范围' }];
  assert.deepEqual(brief(ask('success', '回答：用方案 A 还是 B？ → 方案 A；范围多大？ → 全部, 补充：含测试', two)),
    ['已询问', '2 个问题', '']);
  assert.deepEqual(meta.askAnswers(ask('success', '回答：范围多大？ → 全部', two)).list.map((x) => x.q + '→' + x.a),
    ['用方案 A 还是 B？→', '范围多大？→全部'], '按问题文本对：对上的记答案，没对的留空');
  assert.deepEqual(brief(ask('success', '回答：改动确认无误，要提交吗？ → （用户已忽略此提问）')), ['已询问', '已忽略', '']);
  // 超时：后端给模型的是一段话，对不上题——行上写「未提供回答」，那段话留着点开看
  const late = ask('success', '回答：用户长时间未作答，请自行按最优方案继续。');
  assert.deepEqual(brief(late), ['已询问', '未提供回答', '用户长时间未作答，请自行按最优方案继续。']);
  // 出错的：结果不带「回答：」头，就是那段错话
  assert.deepEqual(brief(ask('error', '无法连接前端控制台后端，用户看不到这次提问。')),
    ['已询问', '未提供回答', '无法连接前端控制台后端，用户看不到这次提问。']);
  // 没经过后端整理的原样（{问题: 答案}）也认
  assert.deepEqual(brief(ask('success', '{"范围多大？":"全部"}', two)), ['已询问', '2 个问题', '']);
  assert.deepEqual([late, ask('success', ''), ask('success', '回答：'), ask('success', '回答：别的题 → 答案')].map((r) => meta.askAnswers(r).none),
    [true, true, true, true], '对不上题的答案不乱配');
  assert.deepEqual(brief(ask('success', '', [])), ['已询问', '', '']);
});

test('ZCode 原生 AskUserQuestion 的英文结果与 input.answers 都能读出答案', () => {
  const q1 = '你平时写代码时，背景音喜欢放点什么？';
  const zcode = (status, output, input) => R('t', 'tool_call', ++rid, {
    tool: 'AskUserQuestion', status, input: input || { questions: [{ question: q1 }] }, output });
  const brief = (row) => { const b = meta.toolBrief(row); return [b.word, b.text, b.title]; };
  const full = zcode('success',
    `User has answered your questions: "${q1}"="纯静音，音乐". You can now continue with the user's answers in mind.`);
  assert.deepEqual(brief(full), ['已询问', '1 个问题', '']);
  assert.deepEqual(meta.askAnswers(full).list.map((x) => x.a), ['纯静音，音乐']);
  assert.equal(meta.askAnswers(full).none, false);
  assert.equal(meta.askAnswers(full).raw, '', '读出答案后英文原文不再当 raw');
  // 两题：部分作答（第二题跳过）；按问题原文对，没答的留空
  const two = [{ question: '用方案 A 还是 B？' }, { question: '范围多大？' }];
  const partial = zcode('success',
    'The user answered some questions and skipped 1. Provided answers: "用方案 A 还是 B？"="方案 A". Continue with the provided answers and use your best judgment for the unanswered questions; do not invent user preferences.',
    { questions: two });
  assert.deepEqual(meta.askAnswers(partial).list.map((x) => x.q + '→' + x.a),
    ['用方案 A 还是 B？→方案 A', '范围多大？→']);
  assert.deepEqual(brief(partial), ['已询问', '2 个问题', '']);
  // 一题都没答：照旧「未提供回答」，英文那段话留在 raw
  const none = zcode('success', 'The user did not provide answers to these questions. Continue using your best judgment; do not treat this as a rejection or invent a user preference.');
  assert.deepEqual(brief(none), ['已询问', '未提供回答',
    'The user did not provide answers to these questions. Continue using your best judgment; do not treat this as a rejection or invent a user preference.']);
  // input.answers（ZCode 回答经 permission modify 合到最终输入时）优先
  const mapped = zcode('success', `User has answered your questions: "${q1}"="纯静音，音乐". You can now continue with the user's answers in mind.`,
    { questions: [{ question: q1 }], answers: { [q1]: '纯静音' } });
  assert.deepEqual(meta.askAnswers(mapped).list.map((x) => x.a), ['纯静音']);
  // 答案里夹英文双引号：按「, " / 句末」的引号收口，不被截早
  const quoted = zcode('success',
    `User has answered your questions: "${q1}"="他说"早上好", 再加点轻音乐". You can now continue with the user's answers in mind.`);
  assert.deepEqual(meta.askAnswers(quoted).list.map((x) => x.a), ['他说"早上好", 再加点轻音乐']);
  // 答案里就带 `", "`（引号 + 逗号 + 空格）：边界只认「下一个已知题的 key」，不被内层 `", "` 截掉
  const commaQuote = zcode('success',
    `User has answered your questions: "${q1}"="use "a", "b" here". You can now continue with the user's answers in mind.`);
  assert.deepEqual(meta.askAnswers(commaQuote).list.map((x) => x.a), ['use "a", "b" here']);
  assert.equal(meta.askAnswers(commaQuote).raw, '');
  // 答案后带基座注记（selected preview / user notes）：注记不并进答案，也不吞掉下一题的答案
  const q2 = '两项都要吗？';
  const annotated = zcode('success',
    `User has answered your questions: "${q1}"="方案 A" selected preview:\nline1 user notes: 想要轻量, "${q2}"="全部". You can now continue with the user's answers in mind.`,
    { questions: [{ question: q1 }, { question: q2 }] });
  assert.deepEqual(meta.askAnswers(annotated).list.map((x) => x.q + '→' + x.a),
    [q1 + '→方案 A', q2 + '→全部']);
  // 两题同文：按出现次序各配各的，第二题不能拿到第一题的答案
  const sameQ = zcode('success',
    'User has answered your questions: "确认？"="是", "确认？"="否". You can now continue with the user\'s answers in mind.',
    { questions: [{ question: '确认？' }, { question: '确认？' }] });
  assert.deepEqual(meta.askAnswers(sameQ).list.map((x) => x.a), ['是', '否']);
  // 第一题没答、第二题答了：第一题留空，第二题拿自己的答案
  const skipFirst = zcode('success',
    `The user answered some questions and skipped 1. Provided answers: "${q2}"="全部". Continue with the provided answers and use your best judgment for the unanswered questions; do not invent user preferences.`,
    { questions: [{ question: q1 }, { question: q2 }] });
  assert.deepEqual(meta.askAnswers(skipFirst).list.map((x) => x.a), ['', '全部']);
});

test('子代理条目的文案：名字（类型、收件方、「子代理」兜底）与任务；名字照 ZCode 的写法首字母大写；状态词只写等待、失败、停止', () => {
  const call = (input, status) => R('t', 'tool_call', ++rid, { tool: 'Task', input, status: status || 'success', tid: 'c1' });
  assert.deepEqual(meta.agentBrief({ row: call({ subagent_type: 'general-purpose', description: '查一下' }), sub: null }),
    { name: 'general-purpose', task: '查一下' });
  assert.deepEqual(meta.agentBrief({ row: call({ to: 'worker-1', message: '接着做' }), sub: null }), { name: 'worker-1', task: '接着做' });
  assert.deepEqual(meta.agentBrief({ row: call({ prompt: '去看看' }), sub: null }), { name: '子代理', task: '去看看' });
  const sub = R('t', 'subagent', ++rid, { tid: 'c1', status: 'success', summary: '查完了', agentType: 'reviewer' });
  assert.deepEqual(meta.agentBrief({ row: call({ subagent_type: 'x' }), sub }), { name: 'reviewer', task: '查完了' }, '子代理行上的类型优先');
  assert.deepEqual(['general-purpose', 'reviewer', 'worker-1'].map(meta.agentDisplayName), ['General Purpose', 'Reviewer', 'Worker 1']);
  assert.deepEqual(['waiting', 'running', 'done', 'failed', 'stopped'].map(meta.agentStateWord), ['等待中', '', '', '失败', '已停止']);
});

test('子代理的状态以子代理行为准（工具行派出去那一刻就成了「成功」）；在跑时先写实况，没实况写回传的摘要', () => {
  const a = NOW - 5000;
  const call = (status) => tool('t', a + 10, 'Task', status, { tid: 'c1', input: { description: '查' } });
  const sub = (status) => R('t', 'subagent', a + 20, { tid: 'c1', status, summary: '回传' });
  const agents = (extra) => model.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'x')].concat(extra), {}, NOW)[0]
    .items.filter((it) => it.type === 'agent');
  const states = (extra) => agents(extra).map(meta.agentStatus);
  assert.deepEqual(states([call('success')]), ['waiting'], '还没派出去');
  assert.deepEqual(states([call('success'), sub('running')]), ['running']);
  assert.deepEqual(states([call('success'), sub('success')]), ['done']);
  assert.deepEqual(states([call('success'), sub('failed')]), ['failed']);
  assert.deepEqual(states([call('success'), sub('cancelled')]), ['stopped']);
  assert.deepEqual(states([call('error')]), ['failed'], '调用本身就失败了');
  assert.deepEqual(states([R('t', 'subagent', a + 30, { tid: 'c9', status: 'running' })]), ['running'], '对不上工具行的子代理行');
  assert.equal(meta.agentText(agents([call('success'), sub('running')])[0], '正在读文件'), '正在读文件');
  assert.equal(meta.agentText(agents([call('success'), sub('running')])[0], ''), '回传');
  assert.equal(meta.agentText(agents([call('success'), sub('success')])[0], ''), '查', '做完写派它去做的事');
});

test('待办条目的文案：当前做到哪一条（进行中的用 activeForm）、做完了几条、整张清单；认不出的一律当没做', () => {
  const brief = (todos) => meta.todoBrief(R('t', 'tool_call', ++rid, { tool: 'TodoWrite', input: { todos } }));
  const b = brief([{ content: '整理改动范围', status: 'completed' }, { content: '复核', status: 'in_progress', activeForm: '正在复核' },
    { content: '提交', status: 'pending', activeForm: '询问是否提交' }]);
  assert.deepEqual([b.done, b.total, b.current], [1, 3, '正在复核']);
  assert.deepEqual(b.plan.map((p) => p.status + ':' + p.text + ':' + p.active), ['completed:整理改动范围:', 'in_progress:复核:正在复核', 'pending:提交:']);
  assert.equal(brief([{ content: '甲', status: 'pending' }, { content: '乙', status: 'pending' }]).current, '甲', '没有进行中的：头一条没做完的');
  assert.equal(brief([{ content: '甲', status: 'completed' }]).current, '甲', '全做完了：最后一条');
  assert.deepEqual([brief([]).total, brief('坏数据').total, brief([{ content: '甲', status: '别的' }]).plan[0].status], [0, 0, 'pending']);
  // 清单内容的签名：行上的状态字段一个没动，清单变了签名就得变
  const row = R('t', 'tool_call', ++rid, { tool: 'TodoWrite', status: 'streaming_input', input: { todos: [{ content: '甲', status: 'pending' }] } });
  const before = meta.todoSig(row);
  row.input.todos.push({ content: '乙', status: 'pending' });
  assert.notEqual(meta.todoSig(row), before);
  row.input.todos[0].status = 'completed';
  assert.notEqual(meta.todoSig(row), before);
});

test('同一份行与状态永远给出同一份结果', () => {
  const rows = script();
  assert.deepEqual(model.buildUnits(rows, {}, NOW), model.buildUnits(rows, {}, NOW));
});

// ---- 文案 ----

test('时长只写不是零的段、最多两段，不足一秒按一秒算', () => {
  const cases = [[0, '0 秒'], [-5, '0 秒'], [400, '1 秒'], [999, '1 秒'], [1000, '1 秒'],
    [152000, '2 分 32 秒'], [3720000, '1 时 2 分'], [90061000, '1 天 1 时'], [3600000, '1 时']];
  for (const [ms, want] of cases) assert.equal(text.durationText(ms), want, String(ms));
  assert.equal(text.durationText(NaN), '0 秒');
});

test('折叠头的汇总照 ZCode：「已查阅 N 项，已执行 N 命令，已修改 N 文件」，只列不为零的', () => {
  const full = turnWith([['Bash', { command: 'make' }], ['Bash', { command: 'make test' }],
    ['Read', { file_path: 'a.c' }], ['Grep', { pattern: 'x' }], ['Glob', { pattern: '*.h' }],
    ['Edit', { file_path: 'p/q.js', old_string: 'a', new_string: 'b' }], ['Write', { file_path: 'n.md', content: 'x' }],
    ['TodoWrite', { todos: [] }]], 1);
  const headOf = (u) => meta.workSummary(u.items[0], u);
  assert.equal(headOf(full), '已查阅 3 项，已执行 2 命令，已修改 2 文件', '思考与清单不计入');
  assert.equal(meta.summaryIcon(full.items[0]), 'pencil', '图标按主要在干什么选：改文件最优先');
  // 同一个文件改两遍算一个
  const twice = turnWith([['Edit', { file_path: 'p/q.js', old_string: 'a', new_string: 'b' }],
    ['Edit', { file_path: 'p/q.js', old_string: 'b', new_string: 'c' }]]);
  assert.equal(headOf(twice), '已修改 1 文件');
  // 只读命令算查阅（用户令「执行、查阅同级别」）：git status 与 Read 一起数进「已查阅」
  const mixed = turnWith([['Read', { file_path: 'a.c' }], ['Bash', { command: 'git status' }]]);
  assert.equal(headOf(mixed), '已查阅 2 项');
  assert.equal(meta.summaryIcon(mixed.items[0]), 'search');
  // 真正要执行（改盘 / 构建）的仍在「已执行」
  const ran = turnWith([['Read', { file_path: 'a.c' }], ['Bash', { command: 'make' }]]);
  assert.equal(headOf(ran), '已查阅 1 项，已执行 1 命令');
  assert.equal(meta.summaryIcon(ran.items[0]), 'terminal');
  const look = turnWith([['Read', { file_path: 'a.c' }], ['Grep', { pattern: 'x' }]]);
  assert.equal(headOf(look), '已查阅 2 项');
  assert.equal(meta.summaryIcon(look.items[0]), 'search');
  // 两条思考才成段，折叠头只写「思考」
  assert.equal(headOf(turnWith([], 2)), '思考');
  assert.equal(meta.summaryIcon(turnWith([], 2).items[0]), 'brain');
  // 子代理、待办不进折叠头：单独成行，并把前后的过程切成两段（用户令「zcode的代办是独立的一个」）
  assert.deepEqual(kinds(turnWith([['TodoWrite', { todos: [] }]]).items), ['todo', 'text']);
  assert.deepEqual(kinds(turnWith([['Task', { prompt: '去看看' }]]).items), ['agent', 'text']);
  const split = turnWith([['Read', { file_path: 'a.c' }], ['Grep', { pattern: 'x' }], ['TodoWrite', { todos: [] }],
    ['Bash', { command: 'make' }], ['Bash', { command: 'make test' }]]);
  assert.deepEqual(kinds(split.items), ['work', 'todo', 'work', 'text']);
  assert.equal(meta.workSummary(split.items[0], split), '已查阅 2 项');
  assert.equal(meta.workSummary(split.items[2], split), '已执行 2 命令');
});

// 一个回合里写了两次待办的剧本：查阅两条、头一次待办、执行一条、第二次待办、再执行一条（最后是结论）
const TODO_TWICE = [['Read', { file_path: 'a.c' }], ['Grep', { pattern: 'x' }],
  ['TodoWrite', { todos: [{ content: '甲', status: 'in_progress' }, { content: '乙', status: 'pending' }] }],
  ['Bash', { command: 'make' }],
  ['TodoWrite', { todos: [{ content: '甲', status: 'completed' }, { content: '乙', status: 'in_progress' }, { content: '丙', status: 'pending' }] }],
  ['Bash', { command: 'make test' }]];
const toolsOf = (u) => u.rows.filter((r) => r.kind === 'tool_call');

test('每次写待办各成一行、各在它被写下的位置、显示那一次的清单：一个回合写几次就有几行', () => {
  const u = turnWith(TODO_TWICE, 1);
  assert.deepEqual(kinds(u.items), ['work', 'todo', 'tool', 'todo', 'tool', 'text']);
  const tools = toolsOf(u);
  assert.deepEqual([u.items[1].key, u.items[1].row, u.items[3].key, u.items[3].row],
    ['r' + tools[2].rowId, tools[2], 'r' + tools[4].rowId, tools[4]], '两张各是各的那一行');
  assert.deepEqual([meta.todoBrief(u.items[1].row).total, meta.todoBrief(u.items[3].row).total], [2, 3],
    '头一张显示的是它那一次写的清单，不跟着后面的改');
  // 两张待办把前后的过程切开：前面查阅两条一段，中间的执行一条，后面的执行一条
  assert.deepEqual(u.items[0].rows.map((r) => r.tool || r.kind), ['reasoning', 'Read', 'Grep']);
  assert.deepEqual([u.items[2].row, u.items[4].row], [tools[3], tools[5]]);
});

test('对照：后面的待办并进头一张', async () => {
  const rows = turnWith(TODO_TWICE, 1).rows;
  const bad = await mutant('model', "      if (standsAlone(row)) {\n        seg = null;\n",
    "      if (isTodoTool(row.tool) && row !== unit.rows.filter((x) => isTodoTool(x.tool))[0]) continue;\n" +
    "      if (standsAlone(row)) {\n        seg = null;\n");
  assert.deepEqual(kinds(bad.buildUnits(rows, {}, NOW)[0].items), ['work', 'todo', 'work', 'text']);
});

test('对照：折叠头不统计查阅，「已查阅 N 项」没了', async () => {
  const bad = await mutant('toolmeta', "  if (c.look) parts.push('已查阅 ' + c.look + ' 项');", '');
  const u = turnWith([['Read', { file_path: 'a.c' }], ['Grep', { pattern: 'x' }], ['Bash', { command: 'make' }]]);
  assert.equal(bad.workSummary(u.items[0], u), '已执行 1 命令');
});

test('对照：时长不做两段截断，一整天写出四段', async () => {
  const bad = await mutant('text', 'parts.slice(0, 2).join(\' \')', "parts.join(' ')");
  assert.equal(bad.durationText(90061000), '1 天 1 时 1 分 1 秒');
});

test('回合已经用了多久：进行中吃到此刻，已结束取头上的权威工时', () => {
  const done = { state: 'success', stopped: false, running: false, activeMs: 152000, startedAt: 0, endedAt: 0 };
  const live = { state: 'running', stopped: false, running: true, activeMs: 5000, startedAt: NOW - 8000, endedAt: 0 };
  assert.equal(text.elapsedMs(live, NOW), 8000, '进行中：权威工时与「到现在」取大者');
  assert.equal(text.elapsedMs({ ...live, activeMs: 20000 }, NOW), 20000);
  assert.equal(text.elapsedMs({ ...done, activeMs: 0, startedAt: 1000, endedAt: 4000 }, NOW), 3000);
});

test('工具行状态词：子代理行在的时候以它为准', () => {
  const row = { status: 'success' };
  assert.equal(text.toolStatusText(row, null), '', '做完了不写状态词（用户拍板「已执行也去掉」）');
  assert.equal(text.toolStatusText(row, { status: 'success' }), '', '子代理做完了也不写');
  assert.equal(text.toolStatusText(row, { status: 'running' }), '执行中', '派出去的回执早让工具行成了成功');
  assert.equal(text.toolStatusText(row, { status: 'failed' }), '执行失败');
  assert.equal(text.toolStatusText(row, { status: 'cancelled' }), '已停止');
  for (const [s, want] of [['running', '执行中'], ['streaming_input', '执行中'], ['error', '执行失败'],
                           ['cancelled', '已停止']]) {
    assert.equal(text.toolStatusText({ status: s }, null), want, s);
  }
});

test('对照：估不出时长的思考行又不带时长了', async () => {
  const bad = await mutant('text', " + ' 秒' : '持续了几秒';", " + ' 秒' : '';");
  assert.equal(bad.thinkDuration(0), '');
  assert.equal(bad.thinkDuration(1200), '持续了 2 秒', '知道秒数的照旧要写');
});

test('思考与耗时的小文案', () => {
  assert.equal(text.thinkWord(true), '正在思考');
  assert.equal(text.thinkWord(false), '思考');
  assert.equal(text.thinkDuration(1200), '持续了 2 秒');
  assert.equal(text.thinkDuration(0), '持续了几秒', '估不出来也带时长（用户拍板「zcode有的」）');
  assert.equal(text.rowElapsedMs({ startedAt: 1000, endedAt: 4500 }, 99999), 3500);
  assert.equal(text.rowElapsedMs({ startedAt: 1000 }, 3000), 2000);
  assert.equal(text.rowElapsedMs({}, 3000), 0);
  assert.equal(text.baseName('D:\\a\\b\\x.py'), 'x.py');
  assert.equal(text.baseName('a/b/c'), 'c');
  assert.equal(text.oneLine('  a\n  b   c  ', 100), 'a b c');
  assert.equal(text.oneLine('abcdef', 3), 'abc…');
});

// ---- 工具元数据 ----

test('查阅类的判据：读找搜算，改盘的不算，判不出来的不算', () => {
  const q = (name, input) => meta.isQuietTool(name, input);
  for (const n of ['Read', 'Glob', 'Grep', 'WebSearch', 'WebFetch', 'TodoRead', 'LS']) assert.equal(q(n, {}), true, n);
  assert.equal(q('mcp__codegraph__codegraph_explore', {}), true);
  assert.equal(q('Bash', { command: 'rg -n UART0_TX driver/' }), true);
  assert.equal(q('Bash', { command: 'cd x && git status' }), true);
  assert.equal(q('PowerShell', { command: 'Get-ChildItem src' }), true);
  for (const cmd of ['find . -delete', 'ls > out.txt', 'python -c "print(1)"', 'git commit -m x', 'sed -i s/a/b/ f',
                     'cat a.txt | tee b.txt', 'rm -rf build']) {
    assert.equal(q('Bash', { command: cmd }), false, cmd);
  }
  assert.equal(q('Bash', { command: '' }), false, '没有命令不算');
  for (const n of ['Edit', 'Write', 'Task', 'mcp__harness__ask_user', 'mcp__browser__navigate']) assert.equal(q(n, {}), false, n);
});

test('对照：去掉写能力排除，`find -delete` 被当成查阅藏进折叠', async () => {
  const bad = await mutant('toolmeta', 'if (SHELL_WRITE_RE.test(cmd)) return false;', '');
  assert.equal(bad.isQuietTool('Bash', { command: 'find . -delete' }), true);
});

test('查阅判定只有一份：全前端没有第二个模块自带一份（子代理窗格那一份随旧画法退役）', () => {
  // 两份各写各的年头里，哪一边改了另一边没跟、分组就对不上。现在只有 flow/toolmeta.js 的 isQuietTool 一份；这里按那两条
  // 正则（读命令表、写能力表）各取一小截字面，拦的是照着再抄一份
  const READ_LIT = /sed\\s\+-n\|dir\|type\|select-string/;
  const WRITE_LIT = /sed\\s+-i\|tee\|mv\|cp\|rm\|mkdir/;
  const offenders = [];
  const walk = (dir) => {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, ent.name);
      if (ent.isDirectory()) { walk(p); continue; }
      if (!/\.(js|jsx)$/.test(ent.name)) continue;
      const src = fs.readFileSync(p, 'utf8');
      if (READ_LIT.test(src) || WRITE_LIT.test(src)) offenders.push(path.relative(ROOT, p).replace(/\\/g, '/'));
    }
  };
  walk(path.join(ROOT, 'web/js'));
  assert.deepEqual(offenders, ['web/js/harness/flow/toolmeta.js']);
  // 对照：判据自己会报——照着抄的那一行放进别的文本，就认出来；不相干的正则不认
  assert.ok(READ_LIT.test('const r = /sed\\s+-n|dir|type|select-string/;'), '对照自己失效了：抄进来的正则没被认出来');
  assert.ok(!READ_LIT.test('const r = /isQuiet|readonly/;'), '对照自己失效了：不相干的正则也被认成抄的');
});

test('统计组头按桶汇总，同一个目标读两遍只算一条', () => {
  const items = [
    { row: { tool: 'Read', input: { file_path: 'a.py' } } },
    { row: { tool: 'Read', input: { file_path: 'a.py' } } },
    { row: { tool: 'Grep', input: { pattern: 'x' } } },
    { row: { tool: 'Glob', input: { pattern: '*.md' } } },
    { row: { tool: 'Bash', input: { command: 'ls src' } } },
  ];
  assert.equal(meta.quietSummary(items), '1 搜索 · 2 列表 · 1 文件');
  assert.equal(meta.quietSummary([]), '0 项');
  // 只读命令：搜、列各归各桶，其余（看状态、看差异）算命令，不混进「文件」
  assert.equal(meta.quietSummary([{ row: { tool: 'Bash', input: { command: 'git diff --stat' } } }]), '1 命令');
  assert.equal(meta.quietSummary([{ row: { tool: 'Bash', input: { command: 'git status' } } },
    { row: { tool: 'Bash', input: { command: 'wc -l a.c' } } }]), '2 命令');
});

test('对照：做完了又在行尾写「已执行」', async () => {
  const bad = await mutant('text', "  if (s === 'cancelled') return '已停止';\n  return '';", "  return '已执行';");
  assert.equal(bad.toolStatusText({ status: 'success' }, null), '已执行');
  assert.equal(bad.toolStatusText({ status: 'error' }, null), '执行失败', '出了事的照旧要写');
});

test('工具行的一行摘要：类别词 + 正文 + 悬停全文，改动类带增删', () => {
  const b = meta.toolBrief({ tool: 'Read', input: { file_path: 'D:\\p\\src\\a.py' } });
  assert.deepEqual([b.word, b.text, b.title], ['已读取', 'a.py', 'D:\\p\\src\\a.py']);
  const sh = meta.toolBrief({ tool: 'Bash', input: { command: 'git status\n--short' } });
  assert.deepEqual([sh.word, sh.text, sh.title], ['已执行', 'git status --short', 'git status\n--short']);
  // 类别词照 ZCode 用动词：做完「已执行」，还在跑「正在执行」；写入与编辑分开说；清单、提问不在这几类里
  assert.equal(meta.toolBrief({ tool: 'Bash', status: 'running', input: { command: 'make' } }).word, '正在执行');
  assert.equal(meta.toolBrief({ tool: 'Read', status: 'running', input: { file_path: 'a.c' } }).word, '正在读取');
  assert.equal(meta.toolBrief({ tool: 'Write', input: { file_path: 'n.md', content: 'a' } }).word, '已写入');
  assert.equal(meta.toolBrief({ tool: 'Grep', input: { pattern: 'x' } }).word, '已搜索');
  assert.equal(meta.toolBrief({ tool: 'TodoWrite', input: { todos: [] } }).word, '清单');
  const ed = meta.toolBrief({ tool: 'Edit', input: { file_path: 'p/q.js', old_string: 'a\nb\nc', new_string: 'a\nB\nc' } });
  assert.deepEqual([ed.word, ed.text, ed.stat], ['已编辑', 'q.js', { add: 1, del: 1 }]);
  // 增删数是前后缀等值裁剪出来的：中间整段换了就算整段都是新的（够给行头看，逐行的真 diff 在展开体里）
  const mid = meta.toolBrief({ tool: 'Edit', input: { file_path: 'p/q.js', old_string: 'a\nb\nc', new_string: 'a\nB\nc\nd' } });
  assert.deepEqual(mid.stat, { add: 3, del: 2 });
  const many = meta.toolBrief({ tool: 'MultiEdit', input: { file_path: 'p/q.js', edits: [
    { old_string: 'a', new_string: 'A' }, { old_string: 'b', new_string: 'b\nb2' }] } });
  assert.deepEqual(many.stat, { add: 2, del: 1 });
  assert.equal(meta.toolBrief({ tool: 'Grep', input: { pattern: 'foo', path: 'src' } }).title, 'foo in src');
  assert.deepEqual((({ word, source, text }) => [word, source, text])(meta.toolBrief({ tool: 'mcp__serial__send_burst', input: {} })),
    ['MCP', 'Serial', 'Send burst']);
  assert.equal(meta.toolBrief({ tool: 'Write', input: { file_path: 'n.md', content: 'a\nb' } }).stat.add, 2);
});

test('MCP 工具行照 ZCode：类别词 MCP、来源是服务器名、正文是调用时写的标题', () => {
  const brief = (name, input) => { const b = meta.toolBrief({ tool: name, input }); return [b.word, b.source, b.text, b.title, b.plain, b.clip]; };
  assert.deepEqual(brief('mcp__node_repl__js', { title: '看页面滚动位置', code: '1' }), ['MCP', 'Node repl', '看页面滚动位置', 'js', true, true]);
  assert.deepEqual(brief('mcp__node_repl__js', { title: '  ' }), ['MCP', 'Node repl', 'Js', '', true, true]);          // 标题是空白：当没写
  assert.deepEqual(brief('mcp__node_repl__js', {}), ['MCP', 'Node repl', 'Js', '', true, true]);                      // 入参还没到
  assert.deepEqual(brief('mcp__plugin:docs:pdf__read_document', {}), ['MCP', 'Pdf', 'Read document', '', true, true]);
  assert.deepEqual(brief('mcp__web_reader__webReader', {}), ['MCP', 'Web reader', 'WebReader', '', true, true]);
  // 提问那一台照旧是自己的类别词；不是 MCP 的名字拆不出来
  assert.equal(meta.toolBrief({ tool: 'mcp__harness__ask_user', input: { questions: [] }, status: 'success' }).word, '已询问');
  assert.equal(meta.mcpParts('Read'), null);
  assert.equal(meta.mcpParts('mcp__'), null);
  // 段头上正在执行的那一条也跟着写类别词
  assert.equal(meta.kindWord('mcp__node_repl__js', 'running'), 'MCP');
});

test('对照：MCP 工具行退回旧写法', async () => {
  const noWord = await mutant('toolmeta', "  if (mcpParts(name)) return 'MCP';\n", '');
  assert.equal(noWord.kindWord('mcp__node_repl__js', 'running'), 'js');
  const noBranch = await mutant('toolmeta', "  if (mcpParts(name)) return mcpBrief(name, row.input);\n", '');
  assert.deepEqual((({ text, source }) => [text, source])(noBranch.toolBrief({ tool: 'mcp__node_repl__js', input: { title: '看' } })),
    ['node_repl · js', undefined]);
  const lie = await mutant('toolmeta', "  const said = String((input || {}).title || '').trim();", "  const said = '';");
  assert.equal(lie.mcpBrief('mcp__node_repl__js', { title: '看页面滚动位置' }).text, 'Js');
});

test('命令行有描述就写描述，不露整条命令（用户令「执行有一个名？而不是直接暴露的命令」）', () => {
  const brief = (input, status) => {
    const b = meta.toolBrief({ tool: 'Bash', input, status });
    return [b.word, b.text, b.title, b.plain, b.clip];
  };
  // 写了描述：行上是描述（普通文字、太长省略，与 MCP 工具的标题同款），命令全文留给悬停与点开的详情体
  assert.deepEqual(brief({ command: 'git log --oneline -3', description: '看最近三次提交' }),
    ['已执行', '看最近三次提交', 'git log --oneline -3', true, true]);
  assert.deepEqual(brief({ command: 'make', description: '编译' }, 'running'), ['正在执行', '编译', 'make', true, true]);
  // 描述里的换行与连续空白压成一行；太长截到 140 字加省略号
  assert.equal(brief({ command: 'x', description: '第一行\n第二行   继续' })[1], '第一行 第二行 继续');
  const long = brief({ command: 'x', description: '很'.repeat(200) })[1];
  assert.deepEqual([long.length, long.slice(0, 140), long.slice(-1)], [141, '很'.repeat(140), '…']);
  // 没写、只有空白：照旧写命令，悬停也是命令
  assert.deepEqual(brief({ command: 'ls -la' }), ['已执行', 'ls -la', 'ls -la', undefined, undefined]);
  assert.deepEqual(brief({ command: 'ls -la', description: '  \n ' }), ['已执行', 'ls -la', 'ls -la', undefined, undefined]);
});

test('对照：命令行不认描述，退回只写命令', async () => {
  const bad = await mutant('toolmeta', "    if (said) return { word, text: said, title: get, plain: true, clip: true };\n", '');
  const b = bad.toolBrief({ tool: 'Bash', input: { command: 'git log --oneline -3', description: '看最近三次提交' } });
  assert.deepEqual([b.text, b.title, b.plain], ['git log --oneline -3', 'git log --oneline -3', undefined], '对照自己失效了：描述没被写上行');
});

test('对照：类别词退回工具名，行首又是「Read」「Bash」', async () => {
  const bad = await mutant('toolmeta', '  const pair = KIND_WORDS[kind];\n  return pair ? pair[running ? 1 : 0] : _hDrawerName(name);',
    '  return _hDrawerName(name);');
  assert.equal(bad.toolBrief({ tool: 'Read', input: { file_path: 'a.c' } }).word, 'Read');
  assert.equal(bad.toolBrief({ tool: 'Bash', input: { command: 'make' } }).word, 'Bash');
});

test('子代理类工具：Agent / Task / SendMessage', () => {
  for (const n of ['Agent', 'Task', 'SendMessage']) assert.equal(meta.isAgentTool(n), true, n);
  for (const n of ['Bash', 'Read', '']) assert.equal(meta.isAgentTool(n), false, String(n));
});

// ---------------------------------------------------------------- 逐字流式

test('思考流出中，头部跟着显示最后一个非空行：空行、行尾空白都不算，两种换行都认', () => {
  assert.equal(text.thinkLine('第一行\n\n第二行还在写\n   '), '第二行还在写');
  assert.equal(text.thinkLine('甲\r\n乙'), '乙');
  assert.equal(text.thinkLine('只有一行'), '只有一行');
  assert.equal(text.thinkLine('刚起头\n  \n'), '刚起头');
  assert.equal(text.thinkLine('  \n\n'), '', '一个字都没有');
  assert.equal(text.thinkLine('') + '|' + text.thinkLine(undefined), '|');
  assert.equal(text.thinkLine('长'.repeat(20000) + '\n尾巴'), '尾巴', '只看末尾');
});

test('对照：摘要不再从末尾往回找——整段都当成了「最后一行」', async () => {
  const bad = await mutant('text',
    "t.lastIndexOf('\\n', end - 1), t.lastIndexOf('\\r', end - 1)", '-1, -1');
  assert.equal(bad.thinkLine('一\n二'), '一\n二');
});

test('摘要这一拍算不算换了行：新的一行是接着上一行写的（同一行长了一点）就不算', () => {
  assert.equal(text.sameLineGrew('先看这里', '先看这里，再看那里'), true, '同一行接着写');
  assert.equal(text.sameLineGrew('先看这里', '先看那里'), false, '内容换了：算换行');
  assert.equal(text.sameLineGrew('先看这里', '先看'), false, '变短了：不是接着写');
  assert.equal(text.sameLineGrew('先看这里', '先看这里'), false, '一模一样');
  assert.equal(text.sameLineGrew('', '刚起头'), false, '上一拍还没有字');
  assert.equal(text.sameLineGrew('先看这里', ''), false, '这一拍没有字');
});

test('摘要的换行滚动认「同一行接着长」：换行的那个条件必须带上它（不带的话不换行的长思考每一拍都在上下滚）', () => {
  const work = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/work.js'), 'utf8');
  assert.match(work, /const animated = [^\n]*!sameLineGrew\(prev\.line, line\);/);
  // 转译产物里的字符串是双引号（源文件才是单引号）
  assert.match(work, /import \{[^}]*\bsameLineGrew\b[^}]*\} from ["']\.\/text\.js["'];/, '从 text.js 进来');
});

test('思考持续了多久：行上记着的（实时看到的起止）优先，没记或者估不出来的再按后面的行估', () => {
  const a = NOW - HOUR;
  const ms = (f) => model.buildUnits([head('t', 'userInput', 'success', a), user('t', a, 'x'),
    R('t', 'reasoning', a + 1000, Object.assign({ text: '想' }, f)), say('t', a + 9000, '好')], {}, NOW)[0]
    .items[0].ms;
  assert.equal(ms({}), 8000, '没有记：到下一条行为止');
  assert.equal(ms({ durMs: 2300 }), 2300);
  assert.equal(ms({ durMs: 0 }), 8000, '记着估不出来：也回落到估');
});

test('对照：时长不认行上记着的——刷新之后又只能估', async () => {
  const bad = await mutant('model', '(Number(row.durMs) || 0) || thinkMs(', 'thinkMs(');
  const a = NOW - HOUR;
  const it = bad.buildUnits([head('t', 'userInput', 'success', a), user('t', a, 'x'),
    R('t', 'reasoning', a + 1000, { text: '想', durMs: 2300 }), say('t', a + 9000, '好')], {}, NOW)[0]
    .items[0];
  assert.equal(it.ms, 8000);
});

test('对照：思考在不在流出中不再看行上的记号——想完了、下一条还没到的那一拍又变回「正在思考」', async () => {
  const bad = await mutant('model', 'streaming: row.streaming === true,\n    // 持续了多久',
    'streaming: unit.running,\n    // 持续了多久');
  const a = NOW - 5000;
  const it = bad.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'x'),
    think('t', a + 1000, '…')], {}, NOW)[0].items[0];
  assert.equal(it.streaming, true);
});

test('逐字流出中的正文也带记号；记号只认真值', () => {
  const a = NOW - 5000;
  const u = model.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'x'),
    R('t', 'assistant_text', a + 1000, { text: '结', model: 'm', streaming: true }),
    R('t', 'reasoning', a + 2000, { text: '想', streaming: 'yes' })], {}, NOW)[0];
  // 正文在前、思考在后：各自成一行（只有一条的思考不套汇总头）
  assert.deepEqual(u.items.map((x) => x.type + ':' + x.streaming), ['text:true', 'think:false']);
  // 结论位置上的（纯说话的回合里正文直接平铺）同样带
  const plain = (text, f) => model.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'x'),
    R('t', 'assistant_text', a + 1000, Object.assign({ text, model: 'm' }, f))], {}, NOW)[0];
  assert.deepEqual(plain('你', { streaming: true }).items.map((x) => x.type + ':' + x.streaming), ['text:true']);
  assert.deepEqual(plain('你好').items.map((x) => x.type + ':' + x.streaming), ['text:false']);
});

test('对照：结论位置上的正文不带记号——逐字流出中也被当成定稿的正文', async () => {
  const bad = await mutant('model',
    "flow.push({ type: 'text', key: 'r' + row.rowId, row, streaming: row.streaming === true });",
    "flow.push({ type: 'text', key: 'r' + row.rowId, row });");
  const a = NOW - 5000;
  const u = bad.buildUnits([head('t', 'userInput', 'running', a), user('t', a, 'x'),
    R('t', 'assistant_text', a + 1000, { text: '你', model: 'm', streaming: true })], {}, NOW)[0];
  assert.equal(u.items[0].streaming, undefined);
});

// ---- 展示模型的记忆 ----

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const at = (units, turnId) => units.find((u) => u.key === turnId);

test('记忆：没点名的定格回合复用上一遍装配好的；带不带记忆，算出来的展示模型一字不差', () => {
  const rows = script();
  const plain = model.buildUnits(rows, {}, NOW);
  const plain2 = model.buildUnits(rows, {}, NOW);
  assert.equal(plain2[0] === plain[0], false, '不带记忆：每遍都是新装配的（原样）');
  const memo = model.newMemo();
  const first = model.buildUnits(rows, {}, NOW, memo);
  assert.equal(same(first, plain), true, '头一遍：与不带记忆一样');
  const again = model.buildUnits(rows, {}, NOW, memo);
  assert.equal(same(again, plain), true, '复用之后：还是一字不差');
  assert.deepEqual(['t1', 't2', 't3', 't4'].map((t) => at(again, t) === at(first, t)), [true, true, true, true], '四个定格回合都是上一遍那几个');
  // 手里没有回合可并的那一截（快照从分割线开头）不记：每遍新建；后面的回合照常复用
  const bare = [R('', 'marker', NOW, { mkind: 'renew', text: '上下文压缩' })].concat(rows);
  const one = model.buildUnits(bare, {}, NOW, memo);
  const two = model.buildUnits(bare, {}, NOW, memo);
  assert.equal(one[0].loose, true);
  assert.equal(two[0] === one[0], false, '散段不记：每遍新建');
  assert.deepEqual(['t1', 't2', 't3', 't4'].map((t) => at(two, t) === at(one, t)), [true, true, true, true], '后面的回合照常复用');
  assert.equal(memo.turns.size, 4, '记着四个回合');
  // 条目里记的就是行本身：行上的文本就地改了，复用出来的模型读到的也是新的
  const said = rows.find((r) => r.kind === 'assistant_text');
  said.text = '改了说法';
  const third = model.buildUnits(rows, {}, NOW, memo);
  assert.equal(at(third, 't1') === first[0], true, '还是复用');
  assert.equal(at(third, 't1').items.find((it) => it.row === said).row.text, '改了说法');
  // 各用各的
  const other = model.buildUnits(rows, {}, NOW, model.newMemo());
  assert.equal(at(other, 't1') === first[0], false, '另一份记忆互不相认');
});

test('记忆：在跑的回合、出过事的回合每一遍都重新装配；跑完之后的那一遍也重新装配，再往后才复用', async () => {
  const rows = script().concat([head('t5', 'userInput', 'running', NOW), user('t5', NOW, '再来'), think('t5', NOW + 1, '还在想')]);
  const memo = model.newMemo();
  const a = model.buildUnits(rows, {}, NOW, memo);
  const b = model.buildUnits(rows, {}, NOW, memo);
  assert.equal(at(b, 't5') === at(a, 't5'), false, '在跑：每遍都是新的');
  assert.equal(at(b, 't1') === a[0], true, '别的照常复用');
  // t5 跑完了：头一行换成做完了的（另一个对象）
  const done = rows.map((r) => (r.turnId === 't5' && r.kind === 'turn_header'
    ? head('t5', 'userInput', 'success', NOW, { rowId: r.rowId }) : r));
  const c = model.buildUnits(done, {}, NOW, memo);
  assert.equal(at(c, 't5') === at(a, 't5'), false);
  assert.equal(at(c, 't1') === a[0], true);
  const d = model.buildUnits(done, {}, NOW, memo);
  assert.equal(at(d, 't5') === at(c, 't5'), true, '定格之后的第二遍：复用');
  // 出过事的回合：每一遍都重新装配
  const bad = [head('e1', 'userInput', 'error', NOW), user('e1', NOW, '看看'),
    tool('e1', NOW + 1, 'Bash', 'error', { input: { command: 'npm test' }, endedAt: NOW + 2 })];
  const m2 = model.newMemo();
  const e1 = model.buildUnits(bad, {}, NOW, m2);
  const e2 = model.buildUnits(bad, {}, NOW, m2);
  assert.equal(e2[0] === e1[0], false, '出过事：重新装配');
  // 对照：在跑的、出过事的也复用
  const broke = await mutant('model', '!prev.unit.running && !prev.unit.abnormal', 'true');
  const m3 = broke.newMemo();
  const f1 = broke.buildUnits(rows, {}, NOW, m3);
  const f2 = broke.buildUnits(rows, {}, NOW, m3);
  assert.equal(at(f2, 't5') === at(f1, 't5'), true, '变异体：在跑的回合也复用了，思考的计时停在上一遍');
  assert.equal(at(broke.buildUnits(bad, {}, NOW, broke.newMemo()), 'e1') === undefined, false, '对照没跑偏');
});

test('记忆：这一帧点名的回合重新装配——它的行可能就地改过', async () => {
  const rows = script();
  const memo = model.newMemo();
  const a = model.buildUnits(rows, {}, NOW, memo);
  // 把 t2 的正文就地改了（行还是那个对象），这一帧点名到它
  rows.find((r) => r.turnId === 't2' && r.kind === 'assistant_text').text = '换个说法';
  const b = model.buildUnits(rows, {}, NOW, memo, new Set(['t2']));
  assert.equal(at(b, 't2') === at(a, 't2'), false, '点名的：重新装配');
  assert.equal(at(b, 't2').items.some((it) => it.row && it.row.text === '换个说法'), true, '对照没跑偏：读到了新的');
  assert.equal(at(b, 't1') === a[0], true, '没点名的照常复用');
  // 对照：不看点名——头就地改成了出错，还是旧的模型
  const broke = await mutant('model', ' && !(stale && stale.has(unit.turnId))', '');
  const m2 = broke.newMemo();
  const c = broke.buildUnits(rows, {}, NOW, m2);
  rows.find((r) => r.turnId === 't2' && r.kind === 'turn_header').state = 'error';
  const d = broke.buildUnits(rows, {}, NOW, m2, new Set(['t2']));
  assert.equal(at(d, 't2') === at(c, 't2'), true, '变异体：点名的也复用');
  assert.equal(at(d, 't2').state, 'success', '变异体：读出来还是「成功」');
});

test('记忆：行换了一批对象、多了一行、被挤出窗口、并进来的标记变了——相关回合重新装配，别的不受牵连', async () => {
  const base = script();
  const turn = (rows, memo) => model.buildUnits(rows, {}, NOW, memo);
  const memo = model.newMemo();
  const a = turn(base, memo);
  // 权威快照覆盖垫片：行是网络上来的另一批对象——全部重新装配
  const copy = JSON.parse(JSON.stringify(base));
  const b = turn(copy, memo);
  assert.equal(b.every((u, i) => u !== a[i]), true, '另一批对象：全都重算');
  assert.equal(same(b, a), true, '内容一样');
  // t4 多了一行
  const more = copy.concat([say('t4', NOW - MIN + 900, '又补了一句')]);
  const c = turn(more, memo);
  assert.deepEqual(['t4', 't1', 't3'].map((t) => at(c, t) === at(b, t)), [false, true, true]);
  assert.equal(at(c, 't4').items.filter((it) => it.type === 'text').length, at(b, 't4').items.filter((it) => it.type === 'text').length + 1);
  // 撤掉窗口最前面的几行：前面的回合没了，后面的还是那几个
  const cut = more.filter((r) => r.rowId > 10);
  const d = turn(cut, memo);
  assert.equal(at(d, 't1'), undefined, 't1 挤出去了');
  assert.equal(at(d, 't4') === at(c, 't4'), true);
  assert.equal(memo.turns.has('t1'), false, '挤出去的不再记着');
  // 中断标记并进了行序上最近的那个回合：多了这一行，它重新装配
  const lastTurn = cut.filter((r) => r.kind === 'turn_header').pop().turnId;
  const mark = R('', 'marker', NOW - MIN + 10, { mkind: 'interrupted' });
  const withMark = cut.concat([mark]);
  const e = turn(withMark, memo);
  assert.equal(at(e, lastTurn) === at(d, lastTurn), false, '并进来的标记变了');
  assert.equal(at(e, lastTurn).abnormal, true, '对照没跑偏：这一回合现在算出过事');
  // 对照：不比行——多了一行、多了标记都看不出来
  const broke = await mutant('model', '        && sameRows(prev.rows, unit.rows)) {', '        ) {');
  const m2 = broke.newMemo();
  const f = broke.buildUnits(cut, {}, NOW, m2);
  const g = broke.buildUnits(more, {}, NOW, m2);
  assert.equal(at(g, 't4') === at(f, 't4'), true, '变异体：多出来的那一行没看见');
  const h = broke.buildUnits(withMark, {}, NOW, m2);
  assert.equal(at(h, lastTurn).abnormal, false, '变异体：并进来的中断标记没看见，还当它没出过事');
  // 对照：不清——挤出去的回合还记着，越滚越多
  const kept = await mutant('model',
    '  memo.turns.forEach((entry, key) => { if (!seen.has(key)) memo.turns.delete(key); });\n', '');
  const m3 = kept.newMemo();
  kept.buildUnits(more, {}, NOW, m3);
  kept.buildUnits(cut, {}, NOW, m3);
  assert.equal(m3.turns.has('t1'), true, '变异体：挤出去的还记着');
});

test('记忆：叫醒回合的通知换了标题——那个回合重新装配；没有头的回合在不在跑看忙闲', () => {
  // 后台任务完成的通知行，插在它叫醒的那个回合（t2）的前面
  const note = (text) => R('', 'marker', NOW - 5 * MIN, { mkind: 'sysnote', skind: 'task-notification', text });
  const withNote = (text) => {
    const rows = script();
    rows.splice(rows.findIndex((r) => r.turnId === 't2'), 0, note(text));
    return rows;
  };
  const base = withNote('<summary>跑完了</summary>');
  const memo = model.newMemo();
  const a = model.buildUnits(base, {}, NOW, memo);
  assert.equal(at(a, 't2').note, '<summary>跑完了</summary>');
  // 只换那一条通知行，别的行还是原来的对象
  const other = base.map((r) => (r.mkind === 'sysnote' ? note('<summary>换了</summary>') : r));
  const b = model.buildUnits(other, {}, NOW, memo);
  assert.equal(at(b, 't2') === at(a, 't2'), false, '通知换了：叫醒的那个回合重新装配');
  assert.equal(at(b, 't2').note, '<summary>换了</summary>');
  assert.equal(at(b, 't3') === at(a, 't3'), true, '后面的照常复用');
  // 没有头的回合：会话正忙且当前回合就是它才算在跑
  rid = 0;
  const loose = [user('t9', NOW, '接着'), say('t9', NOW + 1, '好')];
  const m2 = model.newMemo();
  const idle = model.buildUnits(loose, {}, NOW, m2);
  const busy = model.buildUnits(loose, { busy: true, curTurn: 't9' }, NOW, m2);
  assert.deepEqual([idle[0].running, busy[0].running, busy[0] === idle[0]], [false, true, false]);
  const busy2 = model.buildUnits(loose, { busy: true, curTurn: 't9' }, NOW, m2);
  assert.equal(busy2[0].running, true);
  assert.equal(busy2[0] === busy[0], false, '在跑的每一遍都重新装配');
  const idle2 = model.buildUnits(loose, {}, NOW, m2);
  assert.equal(idle2[0].running, false, '忙闲落下：不算在跑了');
  const idle3 = model.buildUnits(loose, {}, NOW, m2);
  assert.equal(idle3[0] === idle2[0], true, '定格之后复用');
});
