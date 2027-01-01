// 回合导航轨（harness/flow/ 的 railmodel、rail 与展示模型给的刻度）：刻度怎么来（快照带的回合清单 + 之后新到的提问）、
// 此刻高亮哪一枚、高亮那枚什么时候滚进可见范围、点一枚去哪儿、窗口之外的那一枚怎么等历史（含取页在途时不被并掉）、
// 跳过去的落点怎么校准（慢机器上有进展就一直跟）；刻度画出来是什么样。
// 跳转本身要真实排版与虚拟器，在回归探针里拿超大会话两个数据源逐枚点着验（tests/regression/big_probe.py）。
// 每条带变异对照。只依赖 Node 内置模块与工程 vendor，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { install } from './helpers/fake-dom.mjs';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { reactRig } from './helpers/react-rig.mjs';
import { rowMaker } from './helpers/flow-fixture.mjs';

const ROOT = projectRoot;
install();
const render = await serverRenderer();
const { createElement } = await import('react');
const M = await web('harness/flow/railmodel.js');
const { convModel } = await web('harness/flow/convmodel.js');
const { RailTicks } = await web('harness/flow/rail.js');
const SRC = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/railmodel.js'), 'utf8');
const SRC_MODEL = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/convmodel.js'), 'utf8');

/** 改坏一处纯逻辑再加载；没命中就说明对照自己失效了。 */
async function mutant(from, to) {
  const bad = SRC.replace(from, to);
  assert.notEqual(bad, SRC, '变异没有命中：' + from.slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/railmodel.js');
}
/** 改坏展示模型里同步刻度的那一处再加载。 */
async function mutantModel(from, to) {
  const bad = SRC_MODEL.replace(from, to);
  assert.notEqual(bad, SRC_MODEL, '变异没有命中：' + from.slice(0, 60));
  return (await loadSource(bad + '\n// ' + Math.random() + '\n', 'harness/flow/convmodel.js')).convModel;
}

// ---- 纯逻辑 ----

// 服务端的清单：三个有提问的回合，第一行分别是 11、31、61 行，提问紧跟在头后面
const TURNS = [
  { t: 't1', f: 11, u: 12, x: '看看甲' },
  { t: 't2', f: 31, u: 32, x: '看看乙\n再来一行' },
  { t: 't3', f: 61, u: 62, x: '只有附件' },
];
const TICKS = M.railTicks(TURNS);

test('刻度：快照带的回合清单一项一枚，记回合号、第一行、提问行与预览；刻度大小统一、不按回合行数分档；预览压成一行、太长截到 160', () => {
  assert.deepEqual(TICKS, [
    { key: 't1', at: 11, rowId: 12, text: '看看甲' },
    { key: 't2', at: 31, rowId: 32, text: '看看乙 再来一行' },
    { key: 't3', at: 61, rowId: 62, text: '只有附件' },
  ]);
  assert.equal('grade' in TICKS[0] || 'rows' in TICKS[0], false, '刻度不带档位与行数（用户令「太丑了，还不如开始的一样的大小」）');
  assert.equal(M.tickOf.length, 4, 'tickOf 收四个参数（key, at, rowId, text）');
  assert.equal(M.railTicks([{ t: 't9', f: 1, u: 2, x: '字'.repeat(200), n: 999 }])[0].text, '字'.repeat(160) + '…', '太长的预览截到 160');
  assert.equal(M.railTicks([{ t: 't9', f: 1, u: 2, x: '' }])[0].text, '', '只有附件没有字的提问预览是空的');
  assert.deepEqual([M.railTicks(undefined), M.railTicks(null)], [[], []], '快照没带清单就没有刻度');
});

test('对照：刻度记的「第一行」写成了提问行', async () => {
  const bad = await mutant('tickOf(t.t, t.f, t.u, t.x)', 'tickOf(t.t, t.u, t.u, t.x)');
  assert.deepEqual(bad.railTicks(TURNS).map((t) => t.at), [12, 32, 62], '变异体：三个回合的第一行都成了提问行');
});

test('两份刻度一样不一样：逐项比；引用相同、内容相同都算一样', () => {
  const same = M.railTicks(TURNS);
  assert.equal(M.sameTicks(TICKS, TICKS), true);
  assert.equal(M.sameTicks(TICKS, same), true, '内容一样、不是同一个对象');
  assert.equal(M.sameTicks(TICKS, []), false, '枚数不同');
  assert.deepEqual([
    M.sameTicks(TICKS, [{ key: 't1', at: 12, rowId: 12, text: '看看甲' }].concat(TICKS.slice(1))),          // 第一行不同
    M.sameTicks(TICKS, TICKS.slice(0, 2).concat([{ key: 't3', at: 61, rowId: 63, text: '只有附件' }])),     // 提问行不同
    M.sameTicks(TICKS, TICKS.slice(0, 2).concat([{ key: 't3', at: 61, rowId: 62, text: '改了' }])),          // 预览不同
  ], [false, false, false]);
});

test('对照：只比枚数', async () => {
  const bad = await mutant('return a === b || (a.length === b.length && a.every((t, i) => {',
    'return a === b || a.length === b.length || (a.length === b.length && a.every((t, i) => {');
  assert.equal(bad.sameTicks(TICKS, TICKS.slice(0, 2).concat([{ key: 't3', at: 61, rowId: 62, text: '改了' }])), true, '变异体：预览改了也报一样');
});

test('这一帧里是不是一条新到的提问：追加上来的用户消息、有回合号、不是压缩续接的总结', () => {
  const CONT = 'This session is being continued from a previous conversation that ran out of context';
  const row = (patch) => Object.assign({ rowId: 5, turnId: 't3', kind: 'user_input', text: '接着做' }, patch);
  assert.equal(M.newAsk({ op: 'row.appended', row: row() }), true);
  assert.equal(M.newAsk({ op: 'row.appended', row: row({ text: '  ' + CONT }) }), false, '续接总结不是提问');
  assert.deepEqual([
    M.newAsk({ op: 'row.upserted', row: row() }),                 // 对账换上来的：不是新到的
    M.newAsk({ op: 'row.appended', row: row({ turnId: '' }) }),    // 没有回合号
    M.newAsk({ op: 'row.appended', row: row({ kind: 'tool_call' }) }),
    M.newAsk({ op: 'row.delta', rowId: 5, path: 'text', append: '字' }),
    M.newAsk(undefined),
  ], [false, false, false, false, false]);
});

test('对照：压缩续接的总结也当成新到的提问', async () => {
  const bad = await mutant("return !!(row && row.kind === 'user_input' && row.turnId && !isContinued(row));",
    "return !!(row && row.kind === 'user_input' && row.turnId);");
  const cont = 'This session is being continued from a previous conversation that ran out of context';
  assert.equal(bad.newAsk({ op: 'row.appended', row: { rowId: 5, turnId: 't3', kind: 'user_input', text: cont } }), true, '变异体');
});

test('此刻高亮哪一枚：贴底是最后一枚；读在没有提问的回合上是它前面最近的那枚，前面一枚都没有亮第一枚', () => {
  assert.equal(M.railActive(TICKS, 61, false), 2, '正好在第三问的起点上');
  assert.equal(M.railActive(TICKS, 45, false), 1, '读在第二回合中间');
  assert.equal(M.railActive(TICKS, 95, false), 2, '读在后面没有提问的大回合上：亮的还是第三枚');
  assert.equal(M.railActive(TICKS, 5, false), 0, '窗口开头截在第一问之前：前面一枚都没有');
  assert.equal(M.railActive(TICKS, 0, true), 2, '贴底');
  assert.equal(M.railActive([], 0, false), -1, '没有刻度');
});

test('对照：高亮只认正好落在刻度上的，读到它后面就不亮', async () => {
  const bad = await mutant('let k = 0;\n  for (let i = 0; i < ticks.length && ticks[i].at <= at; i++) k = i;\n  return k;\n',
    'let k = -1;\n  for (let i = 0; i < ticks.length && ticks[i].at <= at; i++) k = i;\n  return k;\n');
  assert.equal(bad.railActive(TICKS, 5, false), -1, '变异体：开头那一截什么都不亮');
  const edge = await mutant('ticks[i].at <= at; i++) k = i;', 'ticks[i].at < at; i++) k = i;');
  assert.equal(edge.railActive(TICKS, 61, false), 1, '变异体：正好在起点上的那一枚不亮');
});

test('点一枚去哪儿：开头在手里的回合现在跳，最后一轮的那一枚是贴底；窗口之外的那一枚先取历史、取到它的第一行为止', () => {
  // 手里有 t2（最后一轮）与它前面的 t9；t1、t3 都不在手里
  const units = [{ key: 't9', rows: [{ rowId: 50 }] }, { key: 't2', rows: [{ rowId: 31 }] }];
  assert.deepEqual(M.railTarget(TICKS, units, 0), { key: 't1', bottom: false, need: 11 }, '窗口之外：取到第 11 行');
  assert.deepEqual(M.railTarget(TICKS, units, 1), { key: 't2', bottom: true, need: 0 }, '最后一轮：贴底');
  assert.equal(M.railTarget(TICKS, units, 3), null, '没有这一枚');
  // 窗口正是从 t2 中间截断的：后半截在手里，那一问不在——照样先取到它的第一行
  assert.deepEqual(M.railTarget(TICKS, [{ key: 't2', rows: [{ rowId: 40 }] }, { key: 't9', rows: [{ rowId: 90 }] }], 1),
    { key: 't2', bottom: false, need: 31 }, '截断的那个回合：取到第 31 行');
  // 最后一轮自己被截断（首屏只有它的后半截）：先取，到了再贴底
  assert.deepEqual(M.railTarget(TICKS, [{ key: 't3', rows: [{ rowId: 70 }] }], 2), { key: 't3', bottom: true, need: 61 });
  // 开头几个没有回合号的散段不算任何回合的开头
  assert.deepEqual(M.railTarget(TICKS, [{ key: 't1', loose: true, rows: [{ rowId: 11 }] }], 0), { key: 't1', bottom: true, need: 11 });
  // 最后一轮没有提问时，末一枚不是贴底；手里有那个回合就不用取
  const hand = [{ key: 't1', rows: [{ rowId: 11 }] }, { key: 't3', rows: [{ rowId: 61 }] }, { key: 't9', rows: [{ rowId: 90 }] }];
  assert.deepEqual(M.railTarget(TICKS, hand, 0), { key: 't1', bottom: false, need: 0 });
  assert.deepEqual(M.railTarget(TICKS, hand, 1), { key: 't2', bottom: false, need: 31 });
  assert.deepEqual(M.railTarget(TICKS, hand, 2), { key: 't3', bottom: false, need: 0 });
});

test('对照：在手里也要取历史 / 最后一轮不贴底', async () => {
  const hand = [{ key: 't1', rows: [{ rowId: 11 }] }, { key: 't9', rows: [{ rowId: 90 }] }];
  const fetch = await mutant('need: whole ? 0 : t.at', 'need: t.at');
  assert.equal(fetch.railTarget(TICKS, hand, 0).need, 11, '变异体：回合开头在手里也报要取');
  const cut = await mutant('mine.rows[0].rowId <= t.at;', 'true;');
  assert.equal(cut.railTarget(TICKS, [{ key: 't1', rows: [{ rowId: 14 }] }], 0).need, 0,
    '变异体：从中间截断的回合也当成开头在手里，直接跳过去看不到那一问');
  const flat = await mutant('bottom: !!(last && last.key === t.key)', 'bottom: false');
  const last = [{ key: 't2', rows: [{ rowId: 31 }] }];
  assert.deepEqual(flat.railTarget(TICKS, last, 1), { key: 't2', bottom: false, need: 0 }, '变异体：最后一轮那一枚不贴底');
});

test('点了窗口之外的那一枚，每一步做什么：到了就跳；有页在途等着；没有就再发起一趟；到头了还没有、趟数用完了就放弃', () => {
  const step = (tries, o) => M.waitStep(tries, Object.assign({ has: false, older: true, loading: false }, o));
  assert.equal(step(1, { has: true, older: false, loading: true }), 'jump', '到了手里：别的都不看');
  assert.equal(step(1, { loading: true }), 'wait');
  assert.equal(step(1, {}), 'fetch');
  assert.equal(step(1, { older: false }), 'give', '已经取到头了还没有这个回合');
  assert.equal(step(1, { older: false, gaps: true }), 'fetch', '取到头了但中间有缺口：目标多半落在缺口里，照样取（仓库认缺口）');
  assert.equal(step(M.FETCH_TRIES, {}), 'give', '趟数用完了');
  assert.equal(step(M.FETCH_TRIES - 1, {}), 'fetch', '还差一趟');
});

test('对照：趟数没有上限——接口一直取不到行也会没完没了地请', async () => {
  const bad = await mutant("if ((!w.older && !w.gaps) || tries >= FETCH_TRIES) return 'give';", "if (!w.older && !w.gaps) return 'give';");
  const w = { older: true };
  assert.equal(bad.waitStep(99, w), 'fetch', '变异体：第九十九趟还要请');
  assert.equal(M.waitStep(99, w), 'give', '原样：放弃');
});

test('对照：有缺口也不取——落在缺口里的目标，取到头了就再也不去取', async () => {
  const bad = await mutant("if ((!w.older && !w.gaps) || tries >= FETCH_TRIES) return 'give';", "if (!w.older || tries >= FETCH_TRIES) return 'give';");
  const w = { older: false, gaps: true };
  assert.equal(bad.waitStep(1, w), 'give', '变异体：有缺口也放弃');
  assert.equal(M.waitStep(1, w), 'fetch', '原样：取');
});

test('落点的校准：没挂上等着；有偏差就摆、连着六帧不偏才算完；页在途的那几帧不算；太久放手', () => {
  const st = M.startJump('t2');
  const calmFrame = (i) => ({ mounted: true, rest: 0, loading: false, now: 100 + i });
  assert.equal(M.jumpStep(st, { mounted: false, rest: 0, loading: false, now: 100 }).done, false, '没挂上：等着');
  assert.equal(M.jumpStep(st, { mounted: true, rest: 37.5, loading: false, now: 110 }).act, 'place', '有偏差：摆过去');
  assert.equal(M.jumpStep(st, { mounted: true, rest: 0, loading: true, now: 120 }).done, false, '页在途：这一帧不计');
  let done = false;
  for (let i = 1; i <= M.JUMP_SETTLE_FRAMES - 1; i++) done = M.jumpStep(st, calmFrame(i)).done;
  assert.equal(done, false, '差一帧不偏不算完');
  assert.equal(M.jumpStep(st, calmFrame(M.JUMP_SETTLE_FRAMES)).done, true, '连着六帧不偏：落定');
  const late = M.startJump('t2');
  assert.deepEqual([M.jumpStep(late, { mounted: true, rest: 2, loading: false, now: 10 }).act,
                    M.jumpStep(late, { mounted: true, rest: 2, loading: false, now: 10 + M.JUMP_MAX_MS + 1 }).done],
    ['place', true], '一直摆不到：到点就放手');
  // 目标没挂在页面上（前面的回合全没量过，按估高滚过去没到它）：调用方给了逼近的方向，这一帧滚过去
  assert.deepEqual(M.jumpStep(M.startJump('t2'), { mounted: false, rest: 0, seek: 1100, loading: false, now: 100 }),
    { act: 'seek', done: false });
  assert.deepEqual(M.jumpStep(M.startJump('t2'), { mounted: false, rest: 0, seek: 0, loading: false, now: 100 }),
    { act: 'none', done: false }, '一个挂着的回合都没有、估不出来：等着');
});

test('对照：目标没挂上也不逼近——干等到放手，停不到目标上', async () => {
  const bad = await mutant("{ act: w.seek ? 'seek' : 'none', done: false }", "{ act: 'none', done: false }");
  assert.equal(bad.jumpStep(bad.startJump('t2'), { mounted: false, rest: 0, seek: 1100, loading: false, now: 100 }).act, 'none', '变异体');
  // 进度跨帧记着：没挂上的那几帧之后挂上了，连着六帧不偏才落定；每帧都从头数的话永远落不了定
  const st = M.startJump('t2');
  M.jumpStep(st, { mounted: false, rest: 0, seek: 1100, loading: false, now: 100 });
  let done = false;
  for (let i = 1; i <= M.JUMP_SETTLE_FRAMES; i++) done = M.jumpStep(st, { mounted: true, rest: 0, seek: 0, loading: false, now: 100 + i }).done;
  assert.equal(done, true);
});

test('慢机器上一直有进展就一直跟：逼近的偏差一步比一步小，跟到绝对上限之前不放手', async () => {
  const st = M.startJump('t2');
  let d, doneAt = 0;
  for (let k = 0; k * 200 <= M.JUMP_MAX_MS - 2000; k++) {
    d = M.jumpStep(st, { mounted: false, rest: 0, seek: 100000 - k * 10, loading: false, now: 100 + k * 200 });
    if (d.done) { doneAt = 100 + k * 200; break; }
    assert.equal(d.act, 'seek');
  }
  assert.equal(doneAt, 0, '每帧偏差都小一点：一直跟（原先 3 秒就放手，慢机器上它还在逼近的路上）');
  assert.equal(M.jumpStep(st, { mounted: false, rest: 0, seek: 500, loading: false, now: 100 + M.JUMP_MAX_MS + 1 }).done, true, '绝对上限照旧');
  // 对照：偏差变小不算进展
  const bad = await mutant('if (far < st.far || w.loading) { st.since = w.now; st.far = far; return false; }',
    'if (w.loading) { st.since = w.now; st.far = far; return false; }');
  const bs = bad.startJump('t2');
  let at = 0;
  for (let k = 0; k * 200 <= M.JUMP_MAX_MS - 2000; k++) {
    if (bad.jumpStep(bs, { mounted: false, rest: 0, seek: 100000 - k * 10, loading: false, now: 100 + k * 200 }).done) { at = 100 + k * 200; break; }
  }
  assert.ok(at > 0 && at < 3000, '对照：一直在逼近也只跟到「没进展」的时限（' + at + ' 毫秒）');
});

test('停着不动才放手：偏差不再变小、也没有页在途，过了时限就停在这儿', async () => {
  const st = M.startJump('t2');
  M.jumpStep(st, { mounted: true, rest: 30, loading: false, now: 100 });
  let d, at = 0;
  // 偏差一直是 30：最近一次有进展是第 100 毫秒那一帧，从那儿起过了时限才放手（中间还在摆：摆不动多半是被夹住了）
  for (let i = 1; i <= 16; i++) {
    d = M.jumpStep(st, { mounted: true, rest: 30, loading: false, now: 100 + i * 100 });
    if (d.done) { at = 100 + i * 100; break; }
    assert.equal(d.act, 'place');
  }
  assert.deepEqual([at, d.done], [1700, true], '停着不动：从最近一次有进展起过了时限（1500 毫秒）就放手');
  const wait = M.startJump('t2');
  for (let i = 0; i <= 30; i++) d = M.jumpStep(wait, { mounted: true, rest: 30, loading: true, now: 100 + i * 200 });
  assert.equal(d.done, false, '页一直在途（位置还会变）：一直等');
  // 对照：页在途不算进展
  const bad = await mutant('if (far < st.far || w.loading) { st.since = w.now; st.far = far; return false; }',
    'if (far < st.far) { st.since = w.now; st.far = far; return false; }');
  const bs = bad.startJump('t2');
  for (let i = 0; i <= 30; i++) d = bad.jumpStep(bs, { mounted: true, rest: 30, loading: true, now: 100 + i * 200 });
  assert.equal(d.done, true, '对照：页在途也放手');
});

test('对照：页在途的那几帧也计入「不偏」——更早的页接上来会把位置挪走，它却报落定了', async () => {
  const bad = await mutant('st.calm = w.loading ? 0 : st.calm + 1;', 'st.calm = st.calm + 1;');
  const st = bad.startJump('t2');
  let done = false;
  for (let i = 0; i < M.JUMP_SETTLE_FRAMES; i++) done = bad.jumpStep(st, { mounted: true, rest: 0, loading: true, now: 100 }).done;
  assert.equal(done, true, '变异体：页一直在途也报落定');
  const good = M.startJump('t2');
  let mine = false;
  for (let i = 0; i < M.JUMP_SETTLE_FRAMES * 3; i++) mine = M.jumpStep(good, { mounted: true, rest: 0, loading: true, now: 100 }).done;
  assert.equal(mine, false, '原样：页一直在途就一直不报');
});

test('时间线交给导轨的能力是个数据源：交出来通知订阅者，同一份不重复通知，收回去也通知', () => {
  const nav = M.createNav();
  const seen = [];
  const off = nav.subscribe(() => seen.push(nav.get()));
  const a = { jump: 1, where: 2 };
  nav.set(a);
  nav.set(a);
  nav.set(null);
  off();
  nav.set(a);
  assert.deepEqual(seen, [a, null]);
  assert.equal(nav.get(), a);
});

test('高亮的那一枚要不要滚进来：整枚连两头各留的一点都在可见范围里就不动；上面冒出来对到上沿，下面冒出来贴到下沿', async () => {
  const E = M.RAIL_EDGE_PX;
  assert.equal(M.railBring(100, 10, 0, 300), null, '在中间：不动');
  assert.equal(M.railBring(20, 10, 0, 300), null, '正好贴着上沿留的边：不动');
  assert.equal(M.railBring(20, 10, 21, 300), 0, '上面冒出来一点：对到上沿（不小于零）');
  assert.equal(M.railBring(400, 10, 100, 300), 410 + E - 300, '下面冒出来：贴到下沿');
  assert.equal(M.railBring(400, 10, 410 + E - 300, 300), null, '滚进来之后正好贴着下沿留的边：再问一次不动');
  assert.equal(M.railBring(1000, 10, 0, 300), 1010 + E - 300, '离得很远：直接滚到它');
  assert.equal(M.railBring(100, 10, 0, 300, 40), null, '留的边可以给');
  // 对照一：整枚可见也照样滚（每次都拽，轨等于翻不动）
  const pull = await mutant('if (top - edge >= scrollTop && top + h + edge <= scrollTop + viewH) return null;\n', '');
  assert.notEqual(pull.railBring(100, 10, 0, 300), null, '对照：在中间也被拽');
  // 对照二：上面冒出来也按下沿贴
  const down = await mutant('if (top - edge < scrollTop) return Math.max(0, top - edge);\n', '');
  assert.equal(down.railBring(20, 10, 21, 300), 30 + E - 300, '对照：上面冒出来却按下面贴，滚出一个负数');
});

// ---- 展示模型给的刻度 ----

/** 一张可以由测试来结的回执。 */
const defer = () => { let ok; const promise = new Promise((r) => { ok = r; }); return { promise, resolve: ok }; };
/** 把一串行的行号整体往后挪 n（手里首行不是第 1 行的会话）。 */
const shift = (rows, n) => rows.map((x) => Object.assign({}, x, { rowId: x.rowId + n, atSeq: x.atSeq + n }));
const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

/** 一场：假 store。建出来的仓库用完就销毁。 */
function world(t, rows, turns) {
  const listeners = [];
  const store = {
    snap: { rows, state: {}, seq: 0, epoch: 'e1', older: true, turns },
    subscribe(fn) { listeners.push(fn); return () => listeners.splice(listeners.indexOf(fn), 1); },
    push(ev) { for (const fn of listeners.slice()) fn(ev); },
    loadOlder() { return Promise.resolve(false); },
  };
  const models = [];
  t.after(() => { for (const m of models.splice(0)) m.dispose(); });
  return {
    store,
    mk(Ctor) {
      const m = (Ctor || convModel)(store, { quiet: true, now: () => 1000 });
      models.push(m);
      return m;
    },
    // 照数据层的契约追加一行：换新数组，再推一帧
    add(row) {
      store.snap = Object.assign({}, store.snap, { rows: store.snap.rows.concat([row]) });
      store.push({ kind: 'deltas', deltas: [{ op: 'row.appended', row }] });
    },
    snapshot(snap) { if (snap) store.snap = snap; store.push({ kind: 'snapshot', snap: store.snap }); },
  };
}
const T0 = 1730000000000;         // 一个固定的时刻（毫秒）
const CONT = 'This session is being continued from a previous conversation that ran out of context';
// 两问的会话：t1 占 1~3 行、t2 占 4~6 行；清单两枚
const twoTurns = (r) => [
  r('t1', 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9 }),
  r('t1', 'user_input', T0, { text: '问问一' }), r('t1', 'assistant_text', T0, { text: '答一' }),
  r('t2', 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9 }),
  r('t2', 'user_input', T0, { text: '问问二' }), r('t2', 'assistant_text', T0, { text: '答二' }),
];
const TWO = [{ t: 't1', f: 1, u: 2, x: '问问一' }, { t: 't2', f: 4, u: 5, x: '问问二' }];
const keys = (m) => m.ticks.get().map((x) => x.key);

test('刻度是展示模型的一份数据源：建出来先按手里已有的那份出（冷连接的本地垫片），快照带了清单照它换', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  assert.deepEqual(keys(m), ['t1', 't2'], '还没收快照：垫片里带的清单先出刻度');
  const before = m.ticks.get();
  const r2 = rowMaker();
  w.snapshot({ rows: twoTurns(r2), state: {}, turns: TWO.slice(0, 1), older: false });
  assert.deepEqual(keys(m), ['t1'], '新快照带的清单只有一问');
  assert.notEqual(m.ticks.get(), before, '刻度变了才换对象');
  // 对照：展示模型不看快照带的清单
  return mutantModel('const next = railTicks(turns).concat(', 'const next = railTicks([]).concat(').then((Bad) => {
    const w2 = world(t, twoTurns(rowMaker()), TWO);
    assert.deepEqual(keys(w2.mk(Bad)), [], '变异体：清单带着也不出刻度');
  });
});

test('刻度没变不换对象：追加一行、改一行、取一页回来，导轨不跟着重画', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  const before = m.ticks.get();
  w.add(r('t2', 'tool_call', T0, { text: '跑一下', status: 'success' }));
  assert.equal(m.ticks.get(), before, '追加一行');
  const changed = w.store.snap.rows[2];
  w.store.snap = Object.assign({}, w.store.snap, { rows: w.store.snap.rows.map((x) => (x === changed ? Object.assign({}, x, { text: '改了' }) : x)) });
  w.store.push({ kind: 'deltas', deltas: [{ op: 'row.upserted', row: w.store.snap.rows[2] }] });
  assert.equal(m.ticks.get(), before, '改一行');
  w.store.push({ kind: 'older', snap: Object.assign({}, w.store.snap, { older: false }) });
  assert.equal(m.ticks.get(), before, '取一页回来：清单是全量的，不随它变');
});

test('快照之后新到的提问补一枚刻度：记那个回合在手里从哪一行起；头还没到就记提问行', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  w.snapshot();
  const before = m.ticks.get();
  w.add(r('t3', 'turn_header', T0, { state: 'running', startedAt: T0 }));
  assert.equal(m.ticks.get(), before, '只到了回合头：还没有提问');
  w.add(r('t3', 'user_input', T0, { text: '问问三' }));
  assert.deepEqual(m.ticks.get(), [
    { key: 't1', at: 1, rowId: 2, text: '问问一' },
    { key: 't2', at: 4, rowId: 5, text: '问问二' },
    { key: 't3', at: 7, rowId: 8, text: '问问三' },            // 头是第 7 行、提问是第 8 行
  ]);
  const three = m.ticks.get();
  w.add(r('t3', 'user_input', T0 + 1, { text: '进行中续话' }));
  assert.equal(m.ticks.get(), three, '一个回合里的第二条提问不另列');
  // 只有总结的回合（上下文压缩后的续接）不是一个回合；没有回合号的提问没有刻度
  w.add(r('t4', 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9 }));
  w.add(r('t4', 'user_input', T0, { text: CONT }));
  w.add(r('', 'user_input', T0, { text: '散的' }));
  assert.equal(m.ticks.get(), three);
  // 提问先到、头还没到（窗口正好从它开头）：先记提问行
  w.add(r('t5', 'user_input', T0, { text: '问问五' }));
  assert.deepEqual(m.ticks.get().slice(-1), [{ key: 't5', at: 13, rowId: 13, text: '问问五' }]);
  assert.deepEqual(m.ticks.get().length, 4, '散的提问没有刻度');
});

test('快照之后新开的回合一直在长：刻度不换对象（不分档）', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  w.snapshot();
  w.add(r('t3', 'turn_header', T0, { state: 'running', startedAt: T0 }));
  w.add(r('t3', 'user_input', T0, { text: '问问三' }));
  const small = m.ticks.get();
  for (let i = 0; i < 42; i++) w.add(r('t3', 'assistant_text', T0, { text: '长' }));
  assert.equal(m.ticks.get(), small, '回合一直长：刻度的大小统一，不换对象');
  // 对照：tickOf 只收四个参数（改坏成多传一个，字段数会多出来）
  return mutantModel('a.rowId, a.text);', 'a.rowId, a.text, 1);').then((Bad) => {
    const w2 = world(t, twoTurns(rowMaker()), TWO);
    const m2 = w2.mk(Bad);
    w2.snapshot();
    w2.add(rowMaker()('t3', 'user_input', T0, { text: '问问三' }));
    assert.equal(m2.ticks.get()[2].text, '问问三', '变异体：刻度还是照常造出来（行数档位已不在刻度上）');
  });
});

test('往前取页在途时又点了一枚导轨：不并掉——在途的收尾后为它直达取；那一行已经在手里就不再取', async (t) => {
  const calls = [];
  const wait = {};
  const w = world(t, shift(twoTurns(rowMaker()), 99), TWO.map((x) => ({ t: x.t, f: x.f + 99, u: x.u + 99, x: x.x })));
  w.store.loadOlder = (until, page) => { calls.push([until, page]); return until ? Promise.resolve(true) : (wait.p = defer()).promise; };
  w.store.loadPage = (at) => { calls.push(['直达', at]); return Promise.resolve(true); };
  const m = w.mk();
  const p1 = m.loadOlder();                      // 开头补页那样的一趟：不带目标
  assert.equal(m.jumpTo(50), p1, '带目标的那一趟拿到的是在途那张回执');
  m.jumpTo(70);                                  // 又点了一枚更晚的：排队单只留更早的那一行（连点的排队在导轨自己那层）
  assert.deepEqual(calls, [[undefined, undefined]], '在途时不另发起');
  wait.p.resolve(false);
  await p1;
  await settled();
  assert.deepEqual(calls.slice(1), [['直达', 50]], '在途的收尾后为它直达取那一页，不再一页页翻过去');
  await settled();
  // 在途那趟回来时那一行已经在手里（它取回的页已经越过了）：不为它再取一趟
  w.store.loadOlder = (until, page) => { calls.push([until, page]); return (wait.p = defer()).promise; };
  const n0 = calls.length;
  const p2 = m.loadOlder();
  m.jumpTo(50);
  w.store.snap = Object.assign({}, w.store.snap, { rows: twoTurns(rowMaker()) });
  wait.p.resolve(true);
  await p2;
  await settled();
  assert.equal(calls.length, n0 + 1, '那一行已经在手里：不取');
  // 对照：在途时把它并掉
  const Bad = await mutantModel("if (until) want.add(until);\n      return loading;", 'return loading;');
  const w2 = world(t, shift(twoTurns(rowMaker()), 99), TWO);
  const seen = [];
  let hold = null;
  w2.store.loadOlder = (until, page) => { seen.push(until); return until ? Promise.resolve(true) : (hold = defer()).promise; };
  const m2 = w2.mk(Bad);
  const q = m2.loadOlder();
  m2.loadOlder(50);
  hold.resolve(false);
  await q;
  await settled();
  assert.deepEqual(seen, [undefined], '对照：那一行没人管了——恰好赶上开头补页在途，点下去停在别处');
});

test('对照：压缩续接的总结也补了一枚', async (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const Bad = await mutantModel("import { newAsk, railTicks, sameTicks, tickOf } from './railmodel.js';",
    "import { railTicks, sameTicks, tickOf } from './railmodel.js';\nconst newAsk = (d) => !!(d && d.op === 'row.appended' && d.row && d.row.kind === 'user_input' && d.row.turnId);");
  const m = w.mk(Bad);
  w.snapshot();
  w.add(r('t4', 'turn_header', T0, { state: 'success', startedAt: T0, endedAt: T0 + 9 }));
  w.add(r('t4', 'user_input', T0, { text: CONT }));
  assert.deepEqual(keys(m), ['t1', 't2', 't4'], '变异体：总结那一回合也有刻度');
});

test('换了一份快照：清单以快照带的为准，之前补的不留', (t) => {
  const r = rowMaker();
  const w = world(t, twoTurns(r), TWO);
  const m = w.mk();
  w.snapshot();
  w.add(r('t3', 'user_input', T0, { text: '问问三' }));
  assert.deepEqual(keys(m), ['t1', 't2', 't3']);
  const r2 = rowMaker();
  w.snapshot({ rows: twoTurns(r2), state: {}, turns: TWO, older: false });
  assert.deepEqual(keys(m), ['t1', 't2']);
});

// ---- 刻度画出来 ----

const none = () => {};

test('刻度画出来：几枚就是几个按钮，大小统一（不带档位类名）、高亮的 act、等历史的 wait，预览与回合号挂在按钮上；全在轨内那一个滚动区里，没有翻页钮', () => {
  const html = render(createElement(RailTicks, { ticks: TICKS, active: 1, wait: 't1', onPick: none, scrollRef: { current: null } }));
  assert.equal((html.match(/ class="fl-rail-t(?: act| wait)?"/g) || []).length, 3);
  assert.equal(/\bd[0-2]\b/.test(html), false, '刻度不带档位类名（大小统一）');
  assert.ok(html.includes('class="fl-rail-t wait" data-turn="t1" title="看看甲"'), '正在等历史的那一枚');
  assert.ok(html.includes('class="fl-rail-t act" data-turn="t2" title="看看乙 再来一行"'), '高亮的那一枚');
  assert.ok(html.includes('class="fl-rail-t" data-turn="t3" title="只有附件"'), '其余的');
  assert.equal((html.match(/ class="fl-rail-scroll"/g) || []).length, 1, '刻度都在轨内的那一个滚动区里');
  assert.equal(html.includes('fl-rail-pg'), false, '没有翻页钮');
  const at = html.indexOf('data-turn="t1"');
  assert.ok(at < html.indexOf('data-turn="t2"') && html.indexOf('data-turn="t2"') < html.indexOf('data-turn="t3"'), '按行序');
  const empty = render(createElement(RailTicks, { ticks: [], active: -1, wait: '', onPick: none, scrollRef: { current: null } }));
  assert.equal((empty.match(/ class="fl-rail-t/g) || []).length, 0);
});

// ---- 山峰（用户令「靠近时，选中的导轨变高，两边渐变，有点山峰的感觉」）与窄屏让位 ----

const SEVEN = [1, 2, 3, 4, 5, 6, 7].map((i) => ({ key: 't' + i, at: i * 10, rowId: i, text: '问' + i }));
const FLAT = ['fl-rail-t', 'fl-rail-t act', 'fl-rail-t', 'fl-rail-t', 'fl-rail-t', 'fl-rail-t', 'fl-rail-t wait'];
const peaked = (cs) => cs.some((c) => / (peak|near|mid)\b/.test(c));

test('山峰：指针落在哪一枚上，那一枚是峰、两侧第一枚近、第二枚中，再外不动；高亮与等历史的标记照旧带着；移开就没了；键盘焦点同一套', async (t) => {
  const rig = await reactRig();
  t.after(() => rig.dispose());
  const r = rig.mount(RailTicks, { ticks: SEVEN, active: 1, wait: 't7', onPick: none, scrollRef: { current: null } });
  const cls = () => r.all((n) => n.node === 'button').map((n) => n.props.className);
  assert.deepEqual(cls(), FLAT, '没有落在任何一枚上：都不带山峰，大小统一');
  r.one('data-turn', 't4').props.onPointerEnter();
  r.paint();
  assert.deepEqual(cls(), ['fl-rail-t', 'fl-rail-t mid act', 'fl-rail-t near', 'fl-rail-t peak', 'fl-rail-t near', 'fl-rail-t mid', 'fl-rail-t wait'],
    '峰在 t4：两侧 t3 / t5 近、t2 / t6 中，t1 / t7 不动；高亮（t2）与等历史（t7）的标记照旧带着');
  r.one('data-turn', 't5').props.onPointerEnter();            // 指针挪到隔壁：峰跟着走
  r.paint();
  assert.deepEqual(cls(), ['fl-rail-t', 'fl-rail-t act', 'fl-rail-t mid', 'fl-rail-t near', 'fl-rail-t peak', 'fl-rail-t near', 'fl-rail-t mid wait']);
  r.one('data-turn', 't5').props.onPointerLeave();
  r.paint();
  assert.deepEqual(cls(), FLAT, '移开就没了');
  r.one('data-turn', 't1').props.onFocus();                    // 键盘焦点落在头一枚：只往一侧铺
  r.paint();
  assert.deepEqual(cls(), ['fl-rail-t peak', 'fl-rail-t near act', 'fl-rail-t mid', 'fl-rail-t', 'fl-rail-t', 'fl-rail-t', 'fl-rail-t wait']);
  r.one('data-turn', 't1').props.onBlur();
  r.paint();
  assert.equal(peaked(cls()), false, '失焦就没了');
  r.one('data-turn', 't3').props.onPointerEnter();
  r.paint();
  assert.equal(peaked(cls()), true);
  r.one('className', 'fl-rail-scroll').props.onPointerLeave();   // 指针离开整块刻度区
  r.paint();
  assert.equal(peaked(cls()), false, '离开刻度区就没了');
  // 点击照旧：峰不挡着点
  const picks = [];
  const r2 = rig.mount(RailTicks, { ticks: SEVEN, active: -1, wait: '', onPick: (k) => picks.push(k), scrollRef: { current: null } });
  r2.one('data-turn', 't6').props.onPointerEnter();
  r2.paint();
  r2.click(r2.one('data-turn', 't6'));
  assert.deepEqual(picks, [5], '点第六枚：交出去的是它的序号（从 0 起）');
});

test('对照：山峰只到相邻一级', async () => {
  const bad = await mutant("return d === 0 ? 'peak' : d === 1 ? 'near' : d === 2 ? 'mid' : '';", "return d === 0 ? 'peak' : d === 1 ? 'near' : '';");
  assert.deepEqual([bad.railPeak(3, 1), bad.railPeak(3, 2), bad.railPeak(3, 5)], ['', 'near', ''], '变异体：第二枚不动了');
  assert.deepEqual([M.railPeak(3, 1), M.railPeak(3, 2), M.railPeak(3, 5), M.railPeak(3, 3), M.railPeak(3, 6), M.railPeak(-1, 3), M.railPeak(undefined, 3)],
    ['mid', 'near', 'mid', 'peak', '', '', ''], '真的：峰、两侧各两级，再外不动；没落在任何一枚上全是空');
});

test('邻居只变长、不变色：峰与悬停同一条声明，近 15、中 12；高亮的那一枚做邻居时保持自己的宽（14）；系统要减少动效时不过渡', () => {
  const css = fs.readFileSync(path.join(ROOT, 'web/style/flow.css'), 'utf8');
  assert.ok(css.includes('html:root .fl-rail-t.peak i { width: 22px; height: 3px; background: #ffb02e; }'), '峰：与悬停同一条声明');
  for (const rule of ['html:root .fl-rail-t.near:not(.act):not(:hover) i { width: 15px; }', 'html:root .fl-rail-t.mid:not(.act):not(:hover) i { width: 12px; }'])
    assert.ok(css.includes(rule), rule);
  assert.equal(/\.fl-rail-t\.(near|mid)[^{]*\{[^}]*background/.test(css), false, '邻居的规则里没有颜色');
  assert.ok(/@media \(prefers-reduced-motion: reduce\) \{\s*html:root \.fl-rail-t i \{ transition: none; \}/.test(css), '减少动效时不过渡');
  // 布局量不到，钉源码：刻度是按钮这个 flex 容器的子项，内容区只有 14 像素宽，可收缩的话峰与邻居一样宽（真机实锤）
  assert.ok(/\.fl-rail-t i \{[^}]*\bflex: none;/.test(css), '刻度不许收缩：否则更长的宽度被压回 14');
});

test('窄屏让位：会话页不够 800 像素时导轨不出、给导轨留的内容列左留白从 24 收到 8，全交给容器查询；够宽是默认；JavaScript 不量宽度', () => {
  const base = fs.readFileSync(path.join(ROOT, 'web/style/base.css'), 'utf8');
  assert.ok(/\.hg-flowwrap \{[^}]*\bcontainer: conversation \/ inline-size;/.test(base), '会话页的定位容器是具名容器 conversation');
  // 取出那条窄屏容器查询的整块（按花括号配对到块的闭合处）
  const narrow = (text) => {
    const at = text.indexOf('@container conversation (max-width: 799.98px)');
    if (at < 0) return '';
    let depth = 0;
    for (let i = at; i < text.length; i++) {
      if (text[i] === '{') depth++;
      else if (text[i] === '}' && --depth === 0) return text.slice(at, i + 1);
    }
    return '';
  };
  const harn = fs.readFileSync(path.join(ROOT, 'web/style/harness.css'), 'utf8');
  const block = narrow(harn);
  assert.ok(block.includes('.hg-rail.show { display: none; }') && !block.includes('padding'), '窄了藏导轨；留白不在这条里（滚动容器自己没有内边距）');
  assert.ok(harn.indexOf('.hg-rail.show { display: flex; }') < harn.indexOf('@container conversation'), '够宽是默认：不认容器查询的环境里导轨照旧出');
  const css = fs.readFileSync(path.join(ROOT, 'web/style/flow.css'), 'utf8');
  assert.ok(narrow(css).includes('html:root .fl-col { padding-left: 8px; }'), '给导轨留的左留白（.fl-col 的 24）收回到 8');
  assert.ok(css.includes('html:root .fl-col { padding: 0 24px 24px; }'), '对照：够宽时它本来就是 24');
  const src = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/rail.jsx'), 'utf8');
  assert.equal(/clientWidth|getBoundingClientRect|ResizeObserver|innerWidth/.test(src), false, '显隐不靠 JavaScript 量宽度');
});

test('导轨点了窗口之外的那一枚：等历史的那一步取页走的是直达（钉在源码上——这一条 effect 链只在真页面上跑，隔离套件的导轨直达用例守它）', () => {
  const src = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/rail.jsx'), 'utf8');
  assert.ok(/act === 'fetch'\) \{ setWait\(\{ key: wait\.key, tries: wait\.tries \+ 1 \}\); model\.jumpTo\(ticks\[k\]\.at\); \}/.test(src),
    'fetch 那一步调 model.jumpTo（取包含目标行的那一页），不是 loadOlder');
  assert.ok(/const act = waitStep\(wait\.tries, \{ has: !t\.need, older: snap\.older, gaps: snap\.gaps, loading: snap\.loading \}\);/.test(src),
    '导轨把「中间有缺口」也交给 waitStep：取到头了、目标落在缺口里的刻度照取');
  assert.equal(/model\.loadOlder\(/.test(src), false, '导轨自己不再一页页往前翻');
});

test('导轨的样子与行为钉在源码上：写轨的滚动位置只在高亮换了一枚时、只往可见范围里滚；两头渐隐归外壳的类名；刻度大小统一、没有翻页钮、刻度区不挂渐隐滚动条', () => {
  const src = fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/rail.jsx'), 'utf8');
  assert.equal(src.includes('t.grade'), false, '刻度不带档位（用户令「太丑了，还不如开始的一样的大小」）');
  assert.equal(src.includes('dense'), false, '刻度多也不排密（大小统一）');
  assert.equal(src.includes('fl-rail-pg'), false, '翻页钮退役');
  assert.equal((src.match(/sc\.scrollTop = /g) || []).length, 1, '写轨的滚动位置只有这一处');
  assert.ok(/const to = railBring\(t\.offsetTop, t\.offsetHeight, sc\.scrollTop, sc\.clientHeight\);\s*if \(to !== null\) sc\.scrollTop = to;\s*\}, \[active, count\]\);/.test(src),
    '只在「高亮换了一枚 / 刻度数变了」时问：用户在轨上翻的时候不拽');
  for (const c of ['show', 'more-up', 'more-dn']) assert.ok(src.includes("classList.toggle('" + c + "',"), '外壳的类名 ' + c);
  const css = fs.readFileSync(path.join(ROOT, 'web/style/flow.css'), 'utf8');
  assert.equal(css.includes('.fl-rail-pg'), false, '翻页钮的样式退役');
  for (const gone of ['.fl-rail-t.d1', '.fl-rail-t.d2', '.hg-rail.dense']) assert.equal(css.includes(gone), false, '分档与排密的样式退役：' + gone);
  for (const rule of ['.hg-rail.more-up .fl-rail-scroll', '.hg-rail.more-dn .fl-rail-scroll', '.hg-rail.more-up.more-dn .fl-rail-scroll',
    '.fl-rail-t.wait i', 'overscroll-behavior: contain'])
    assert.ok(css.includes(rule), rule);
  assert.ok(/\.fl-rail-t i \{\s*display: block; width: 9px; height: 2px;/.test(css) && css.includes('.fl-rail-t:hover i { width: 22px; height: 3px;'), '刻度大小回到统一档：静止 9/2、悬停（峰）22/3');
  assert.ok(css.includes('.fl-rail-t.act i { width: 14px;'), '高亮的那一枚保持原来的 14 像素：用户要求导轨静止态的样式不变');
  const util = fs.readFileSync(path.join(ROOT, 'web/js/core/util.js'), 'utf8');
  assert.ok(/const EXCLUDE = '[^']*\.fl-rail-scroll'/.test(util), '全局渐隐滚动条不挂导轨刻度区（轨上不许冒滚动条）');
  assert.ok(/\.hg-rail\.more-up \.fl-rail-scroll \{\s*-webkit-mask-image: [^;]+;\s*mask-image:/.test(css), '渐隐用蒙版');
  const base = fs.readFileSync(path.join(ROOT, 'web/style/base.css'), 'utf8');
  const shell = base.slice(base.indexOf('.hg-rail {'), base.indexOf('.hg-rail {') + 300);
  assert.ok(/overflow: hidden;\s*\}/.test(shell) && !shell.includes('overflow-y: auto'), '外壳自己不滚：滚的是轨内的刻度区');
});
