// 任务管理面板（右分屏的伪 tab __team__，三栏：子智能体 / 待办任务 / 后台任务）：
//
//   · 视图模型（harness/taskpane/model.js 的纯函数）按 ES 模块加载真的来测：折不折、子智能体一链一档与排序、一行子智能体
//     的样子、待办的排序与徽章、后台任务的一行；
//   · 组件（harness/taskpane/pane.jsx 的 TaskPane）经 helpers/react-server.mjs 渲染成 HTML 串：三栏的结构、每一行画出来的
//     样子、三种空态、折叠与展开、没激活不画、出错画占位、后端来的字当文本画；
//   · 宿主（harness/taskpanel.js）从源码里切出来真跑：取数的时序（面板打开拉一次、回合结束再拉一次；在途不叠、等结果的
//     这会儿切了会话 / 关了面板都不写）、失败时留着上一份、两格状态换了引用、两个入口开子代理设置（管理页）、行点击
//     优先开主区详情（有代理号的；没号的走右分屏解析漏斗）；
//   · 接线读源码钉住：取数凭据绑会话页的销毁信号、计时走 core/timers.js、模块导出不上 window、旧团队机制 / 动态页 /
//     目录页退役后的删除面。
//
// 每条带变异对照（改坏一处源码再加载，对应断言必须红）。只依赖 Node 内置模块、工程 vendor 里的 React 与产品用的转译器，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { cut, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { EVIL, asText, check, selfCheck } from './helpers/html-check.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web', rel), 'utf8');
const flat = (rel) => read(rel).replace(/\r\n/g, '\n');
const MODEL_SRC = flat('js/harness/taskpane/model.js');
const PANE_JSX = flat('js/harness/taskpane/pane.jsx');
const PANE_JS = flat('js/harness/taskpane/pane.js');
const HOST = flat('js/harness/taskpanel.js');
const M = await web('harness/taskpane/model.js');
const { TaskPane } = await web('harness/taskpane/pane.js');
const { createStore } = await web('core/store.js');
const { guard } = await web('core/guard.js');
const { poller } = await web('core/poll.js');
const { ICO16 } = await web('core/icons.js');
const esbuild = await (await import(pathToFileURL(path.join(projectRoot, 'tools', 'web-build', 'esbuild.mjs')).href)).loadEsbuild(projectRoot);
const { createElement } = await import('react');
const render = await serverRenderer();

const T0 = 1790000000000;
const NOW = T0 + 125000;                 // 此刻：起跑之后 125 秒

/** 改坏一处视图模型源码再加载；没命中就说明对照自己失效了。 */
const badModel = async (from, to) =>
  loadSource(mutant(MODEL_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/taskpane/model.js');
/** 同上，改的是 JSX 源：改坏之后走产品用的那个转译器。 */
async function badPane(from, to) {
  const { code } = await esbuild.transform(mutant(PANE_JSX, from, to),
    { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8', sourcefile: 'pane.jsx' });
  return loadSource(code + '\n// ' + Math.random() + '\n', 'harness/taskpane/pane.js');
}

// ====================================================================== 视图模型

test('折不折：一栏默认露 5 行；藏着的不到 2 行就全露（用户定调「能收起 ≥2 条才折叠」）；展开了全露', async () => {
  const v = (n, ex) => M.foldView(n, ex);
  for (const n of [0, 1, 4, 5]) assert.deepEqual(v(n), { foldable: false, hide: 0, shown: n }, n + ' 行：不折');
  assert.deepEqual(v(6), { foldable: false, hide: 1, shown: 6 }, '6 行：只藏得下 1 行，不值得多一颗钮——全露');
  assert.deepEqual(v(7), { foldable: true, hide: 2, shown: 5 }, '7 行：折，露 5 行、藏 2 行');
  assert.deepEqual(v(12), { foldable: true, hide: 7, shown: 5 });
  assert.deepEqual(v(12, true), { foldable: true, hide: 7, shown: 12 }, '展开了：全露（钮还在，写着「收起」）');
  assert.deepEqual(v(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']), { foldable: true, hide: 3, shown: 5 }, '给数组也行');
  for (const bad of [null, undefined, 'abc', -3, {}]) assert.deepEqual(M.foldView(bad), { foldable: false, hide: 0, shown: 0 }, '脏输入不抛：' + String(bad));
  // 对照：藏 1 行也折
  const early = await badModel('export const FOLD_MIN_HIDE = 2;', 'export const FOLD_MIN_HIDE = 1;');
  assert.deepEqual(early.foldView(6), { foldable: true, hide: 1, shown: 5 }, '变异体：6 行就折了');
  const tight = await badModel('export const FOLD_N = 5;', 'export const FOLD_N = 4;');
  assert.deepEqual(tight.foldView(7), { foldable: true, hide: 3, shown: 4 }, '变异体：默认只露 4 行');
});

test('用量写成 12.3k：不到一千写整数；没有（0 或读不到）给空串，不拿 0 冒充「没用」', async () => {
  const t = M.tokText;
  assert.deepEqual([t(0), t(null), t(undefined), t('abc'), t(-5)], ['', '', '', '', '']);
  assert.deepEqual([t(1), t(500), t(999), t('640')], ['1', '500', '999', '640'], '字符串形式的数也认');
  assert.deepEqual([t(1000), t(1234), t(12345), t(999999)], ['1.0k', '1.2k', '12.3k', '1000.0k']);
  const bad = await badModel("return v >= 1000 ? (v / 1000).toFixed(1) + 'k' : String(Math.round(v));",
    "return v >= 1000 ? (v / 1000).toFixed(0) + 'k' : String(Math.round(v));");
  assert.equal(bad.tokText(12345), '12k', '变异体：只写到整千');
  const zero = await badModel('if (!(v > 0)) return \'\';', '');
  assert.equal(zero.tokText(0), '0', '变异体：没有用量也写了个 0');
});

const AG = (over) => Object.assign({ type: 'Explore', desc: '看看', t0: 1000, done: false }, over);

test('子智能体的行：一链一档——同一条链的多把键只留一份、已结束的让位运行中的；回放档让位（同名撞运行中、同代理号的档案在场、派出后没有代理号的 Task 不进）', () => {
  const agents = {
    a1: AG({ taskId: 'ag1', desc: '甲' }),
    a2: AG({ taskId: 'ag1', desc: '甲', t0: 2000 }),                   // 同一条链的续派：另一把键
    a3: AG({ taskId: 'ag2', agentId: 'ag2', desc: '乙', done: true, doneAt: 5000 }),
    a4: AG({ agentId: 'ag2', desc: '乙', done: true, doneAt: 9000 }),  // 同一条链：已结束，按代理号再出现一回
    a5: AG({ type: 'Task', desc: '没有代理号的派出', done: true }),    // 派出后没有代理号：档案里不留
    a6: AG({ taskId: 'ag3', desc: '丙', done: true, doneAt: 8000 }),
    a7: AG({ replay: true, type: 'Explore', desc: '回放档不走这一路' }),
  };
  const rpl = [
    { type: 'Explore', desc: '甲', done: true, doneAt: 1 },                  // 与运行中的同名：让位
    { type: 'Explore', desc: '乙', agentId: 'ag2', done: true, doneAt: 2 },  // 同代理号的档案在场：让位
    { type: 'Task', desc: '没有代理号的', done: true },                      // 没有代理号：不进
    { type: 'general-purpose', desc: '丁', agentId: 'ag9', done: true, doneAt: 3 },
    null,
  ];
  const issued = [];
  const rows = M.agentRows(agents, rpl, (a) => { issued.push(a); if (!a.rid) a.rid = 'r1'; });
  assert.deepEqual(rows.map((r) => [r.tid, r.desc, !!r.done]), [['a1', '甲', false], ['a6', '丙', true], ['a3', '乙', true], ['r1', '丁', true]],
    '运行中的在前（按起跑先后），已结束的按结束时刻新的在前；a2 / a4 / a5 与前三条回放档都没进来');
  assert.equal(issued.length, 1, '只给进了的回放条目发号');
  assert.deepEqual(M.agentRows(agents, rpl, (a) => { issued.push(a); if (!a.rid) a.rid = 'r1'; }).slice(-1).map((r) => r.tid), ['r1'],
    '再算一遍：回放条目已经有过号了，不换（点开的那一条不换人）');
  assert.deepEqual(M.agentRows(null, null), []);
  assert.deepEqual(M.agentRows({ x: null, y: AG({ collab: true }) }, [{ type: 'SendMessage', agentId: 'ag8', desc: '续派' }],
    (a) => { if (!a.rid) a.rid = 'rpl-' + a.agentId; }).map((r) => r.tid), ['rpl-ag8'],
  '没有代理号的协作档不进；续派的回放条目进了、号由宿主发');
});

test('子智能体的行：排序与去重的对照——每一处拆掉，同一份输入必须给出别的结果', async () => {
  const agents = { a1: AG({ taskId: 'ag1', desc: '甲', t0: 3000 }), a2: AG({ taskId: 'ag2', desc: '乙', t0: 1000 }),
    a3: AG({ taskId: 'ag1', desc: '甲', t0: 9000 }), a4: AG({ taskId: 'ag3', desc: '丙', done: true, doneAt: 4000 }),
    a5: AG({ taskId: 'ag4', desc: '丁', done: true, doneAt: 7000 }) };
  const ids = (mod) => mod.agentRows(agents, []).map((r) => r.tid);
  assert.deepEqual(ids(M), ['a2', 'a1', 'a5', 'a4']);
  // 对照：运行中的不按起跑先后
  const unsorted = await badModel("rows.filter((r) => !r.done).sort(byStart)", "rows.filter((r) => !r.done)");
  assert.deepEqual(ids(unsorted), ['a1', 'a2', 'a5', 'a4'], '变异体：运行中的按键序');
  // 对照：已结束的不按新的在前
  const oldFirst = await badModel('.sort(byEnd));', ');');
  assert.deepEqual(ids(oldFirst), ['a2', 'a1', 'a4', 'a5'], '变异体：已结束的先做完的在前');
  // 对照：同一条链不去重
  const twice = await badModel('      if (seenIds.has(cid)) continue;\n', '');
  assert.deepEqual(ids(twice), ['a2', 'a1', 'a3', 'a5', 'a4'], '变异体：同一条链列了两行');
  // 对照：已结束的不给运行中的让位（同一条链一结束一在跑）
  const keep = await badModel('      if (chainLive.has(cid) && a.done) continue;\n', '');
  const mixed = { a: AG({ taskId: 'ag1', desc: '甲', done: true, doneAt: 5000 }), b: AG({ taskId: 'ag1', desc: '甲', t0: 1000 }) };
  assert.deepEqual(keep.agentRows(mixed, []).map((r) => r.done), [true], '变异体：链上只剩结束了的那一份，在跑的反而被去重去掉了');
});

test('一行子智能体的样子：状态四态与状态词、名字取类型的中文名、摘要「描述 · 用量 · 耗时」、耗时的两种算法、秒级时刻换算', async () => {
  const v = (r, now) => M.agentRowView(r, now, { Explore: '探查' });
  const run = v({ tid: 'a', type: 'Explore', desc: '  看看\n a.py  ', t0: T0 - 65000, tokens: 12345 }, NOW);
  assert.deepEqual(run, { st: 'run', tid: 'a', rpl: false, state: '运行中', name: '探查', sub: '看看 a.py · 12.3k tok · 3m10s', title: '探查：看看 a.py', canStop: false },
    '在跑：耗时从起跑到此刻（190 秒）；描述压成一行；用量 · 耗时；没带停止凭据的不画停止键');
  // 停不了的不画键：只有本次运行派出的后台子代理才有停止的凭据（档案的 canStop 由注册表同步带来），已结束的即使带着也不画
  assert.deepEqual([v({ tid: 'a', type: 'Explore', canStop: true }, NOW).canStop,
    v({ tid: 'a', type: 'Explore', done: true, doneAt: 1, canStop: true }, NOW).canStop,
    v({ tid: 'a', type: 'Explore' }, NOW).canStop], [true, false, false]);
  const lateStop = await badModel("canStop: st === 'run' && !!a.canStop,", 'canStop: true,');
  assert.equal(lateStop.agentRowView({ tid: 'a', done: true }, NOW).canStop, true, '变异体：已结束的也画了停止键');
  const done = v({ tid: 'b', type: 'general-purpose', desc: '丁', t0: T0, doneAt: T0 + 3723000, done: true }, NOW);
  assert.deepEqual([done.st, done.state, done.name, done.sub], ['ok', '已完成', 'general-purpose', '丁 · 1h2m3s'], '已结束：耗时取起跑到结束那一段');
  assert.deepEqual([v({ tid: 'c', type: 'X', desc: '', done: true, err: true, t0: 5, doneAt: 9 }).st, v({ tid: 'c', type: 'X', desc: '', done: true, err: true }).state],
    ['err', '已失败']);
  const stopped = v({ tid: 'd', type: 'X', done: true, err: true, interrupted: true, t0: 5, doneAt: 7 }, NOW);
  assert.deepEqual([stopped.st, stopped.state, stopped.sub], ['stop', '已停止', '2s'], '被叫停的优先于出错：档案同时带 err 与 interrupted');
  assert.deepEqual([v({ tid: 'e', type: 'X', done: true, stopped: true }).st, v({ tid: 'e', type: 'X', done: true, stopped: true }).state], ['stop', '已停止']);
  // 秒级时刻（注册表条目）换算成毫秒；哪一头不知道就不写耗时；没有用量不写
  assert.deepEqual([v({ tid: 'f', type: 'X', desc: 'x', t0: 1000, done: true, doneAt: 1012 }, NOW).sub,
    v({ tid: 'g', type: 'X', desc: 'x', done: true, doneAt: 1012 }, NOW).sub,
    v({ tid: 'h', type: 'X', desc: 'x', t0: 1000, done: true }, NOW).sub,
    v({ tid: 'i', type: 'X', desc: 'x' }, NOW).sub],
  ['x · 12s', 'x', 'x', 'x'], '结束比起跑还早的、缺一头的：不写');
  assert.deepEqual([v({ type: 'Explore', desc: 'x' }, NOW).name, v({ type: '什么都不是', desc: 'x' }, NOW).name, v({ desc: 'x' }, NOW).name, v(null, NOW).name],
    ['探查', '什么都不是', '子代理', '子代理'], '类型的中文名优先；没给中文名的用类型名，类型也没有写「子代理」；脏输入不抛');
  assert.deepEqual([v({ tid: 'j', rpl: true, desc: 'x' }, NOW).rpl, v({ tid: 'k', desc: 'x' }, NOW).rpl], [true, false]);
  // 对照：叫停的不优先
  const late = await badModel('  if (a.interrupted || a.stopped) return \'stop\';\n', '');
  assert.equal(late.agentRowView({ done: true, err: true, interrupted: true }).st, 'err', '变异体：被叫停的写成了失败');
  // 对照：在跑的耗时从 0 算
  const zero = await badModel('if (t0) dur = _hgFmtDur(secs(Math.max(0, (Number(now) || 0) - t0)));', 'dur = _hgFmtDur(secs(Number(now) || 0));');
  assert.equal(zero.agentRowView({ t0: T0 - 65000, desc: 'x' }, NOW).sub, 'x · 497222h15m25s', '变异体：耗时成了「此刻」本身');
});

test('两栏标题里的计数：哪一类是零就不写；一个都没有给空串；脏行跳过', () => {
  const rows = [{ st: 'run' }, { st: 'run' }, { st: 'ok' }, { st: 'err' }, { st: 'stop' }, { st: 'ok' }, null, {}];
  assert.equal(M.subMeta(rows), '2 运行中 · 2 已完成 · 1 已失败 · 1 已停止');
  assert.deepEqual([M.subMeta([{ st: 'ok' }]), M.subMeta([]), M.subMeta(null), M.subMeta([{}, null])], ['1 已完成', '', '', '']);
  assert.equal(M.todoMeta([{ status: 'in_progress' }, { status: 'pending' }, { status: 'pending' }, { status: 'pending' }, { status: 'completed' }, { status: 'completed' }]),
    '2 已完成 · 1 进行中 · 3 待处理');
  assert.deepEqual([M.todoMeta([{ status: 'pending' }]), M.todoMeta([]), M.todoMeta(null)], ['1 待处理', '', '']);
});

test('待办任务排序（用户拍板「进行中→待处理→已完成倒序」）：进行中与待处理各按 position 升序，已完成的新完成的在前；认不出的状态归待处理', async () => {
  const it = (content, status, priority, position) => ({ content, status, priority, position });
  const items = [
    it('丙', 'completed', 'low', 1), it('甲', 'pending', 'high', 4), it('乙', 'in_progress', 'medium', 2),
    it('丁', 'completed', 'high', 7), it('戊', 'pending', 'low', 0), it('己', '别的状态', 'medium', 9), it('庚', 'pending', null, 3),
  ];
  const r = M.todoRows(items);
  assert.deepEqual(r.map((x) => [x.content, x.status, x.position]),
    [['乙', 'in_progress', 2], ['戊', 'pending', 0], ['庚', 'pending', 3], ['甲', 'pending', 4], ['己', 'pending', 9], ['丁', 'completed', 7], ['丙', 'completed', 1]],
    '进行中 → 待处理（含认不出的）→ 已完成的倒序');
  assert.deepEqual(r.map((x) => [x.label, x.pri, x.priKey, x.priText, x.dot]).slice(0, 5), [
    ['进行中', '中', 'medium', '中', 'run spin'], ['待处理', '低', 'low', '低', 'idle'], ['待处理', '', '', '未设置', 'idle'],
    ['待处理', '高', 'high', '高', 'idle'], ['待处理', '中', 'medium', '中', 'idle']], '优先级徽章写 高 / 中 / 低，没设置的不出徽章');
  assert.deepEqual(r.slice(5).map((x) => x.dot), ['done', 'done']);
  assert.equal(new Set(r.map((x) => x.key)).size, r.length, '每行的 key 各不相同');
  assert.deepEqual(M.todoRows([it('同文', 'pending', null, 0), it('同文', 'pending', null, 0)]).map((x) => x.key), ['0\u0001同文', '0\u0001同文'],
    'key 由 position 与内容拼成（同一条被重写时 key 不变）');
  // 脏输入：不是数组的、条目不是对象的、position 缺的、content 是 null 的
  assert.deepEqual(M.todoRows([null, 'x', 7, { status: 'completed' }, { content: null, status: 'pending' }]).map((x) => [x.content, x.status, x.position]),
    [['', 'pending', 0], ['', 'pending', 1], ['', 'pending', 2], ['', 'pending', 4], ['', 'completed', 3]]);
  assert.deepEqual(M.todoRows(null), []);
  assert.deepEqual(M.todoRows('abc'), []);
  assert.equal(M.todoRows([{ content: 'x', priority: 'urgent' }])[0].pri, 'urgent', '认不出的优先级原样写');
  // 对照：已完成的不倒序
  const asc = await badModel('|| ((grp(x) === TODO_ORDER.length - 1) ? (y.position - x.position) : (x.position - y.position)));',
    '|| (x.position - y.position));');
  assert.deepEqual(asc.todoRows(items).slice(-2).map((x) => x.content), ['丙', '丁'], '变异体：已完成的先做完的在前');
  // 对照：不分组（只按 position）
  const flatSort = await badModel('return out.sort((x, y) => (grp(x) - grp(y))', 'return out.sort((x, y) => 0');
  assert.equal(flatSort.todoRows(items)[0].content, '戊', '变异体：待处理排到了最前');
});

test('后台任务的一行：描述或命令截 70 字、悬浮给完整命令、已运行多久；没有起跑时刻的不写', () => {
  const long = 'cmd ' + 'x'.repeat(100);
  const j = M.jobsView([{ desc: '  编译  整个\n工程 ', cmd: 'npm run build', t0: NOW - 65000 }, { cmd: long, t0: NOW - 3600e3 }, { desc: 'd' }, null], NOW);
  assert.deepEqual(j.map((x) => [x.text, x.title, x.dur]), [
    ['编译 整个 工程', '命令：npm run build', '1m5s'], ['cmd ' + 'x'.repeat(66), long, '1h0m'], ['d', '', ''], ['（无描述）', '', '']],
    '有描述写描述、悬浮给完整命令；只有命令的写命令（截 70 字）；没有起跑时刻的不写「已运行」');
  assert.deepEqual(M.jobsView(null, NOW), []);
  assert.deepEqual(j.map((x) => x.key), [(NOW - 65000) + '#0', (NOW - 3600e3) + '#1', '0#2', '0#3']);
  // 调用号是停它时的凭据：键优先用它；停得了的照后端的清单画停止键，没号的不画
  const k = M.jobsView([{ tid: 'call_b', cmd: 'x', t0: 1 }, { tid: 'call_c', cmd: 'y', t0: 2 }, { cmd: 'z', t0: 3 }], NOW,
    { bash: ['call_b'] });
  assert.deepEqual(k.map((x) => [x.key, x.tid, x.canStop]), [['call_b', 'call_b', true], ['call_c', 'call_c', false], ['3#2', '', false]]);
  assert.equal(M.jobsView([{ tid: 'call_b', cmd: 'x', t0: 1 }], NOW)[0].canStop, false, '没有清单：都不画');
});

test('停止键何时出现：后台命令行随条目自带的 canStop（起跑后下一拍就有，不等注册表同步）；后台子代理起跑时宿主去问一次注册表', () => {
  // 后台命令：条目说能停就画，清单里还没有它也画——清单只在注册表同步时刷新，后台命令起跑那一拍没人同步，
  // 停止键要等回合结束才出现（用户实锤「回合结束时后台任务出现停止标志」）
  const jobs = M.jobsView([{ tid: 'call_b', cmd: 'x', t0: 1, canStop: true }, { tid: 'call_c', cmd: 'y', t0: 2, canStop: false },
    { tid: 'call_d', cmd: 'z', t0: 3 }], NOW, { bash: [] });
  assert.deepEqual(jobs.map((x) => [x.tid, x.canStop]), [['call_b', true], ['call_c', false], ['call_d', false]],
    '条目说能停就画；说了不能停就不画；没带这个字的回看清单（这里是空）');
  // 条目自己说了就以它为准：清单里还留着一条已经停不了的（旧清单），条目每拍现算、比清单准
  assert.equal(M.jobsView([{ tid: 'call_c', cmd: 'y', t0: 2, canStop: false }], NOW, { bash: ['call_c'] })[0].canStop, false,
    '旧清单里有它、条目说停不了：不画');
  // 没带这个字的条目才回看清单
  assert.equal(M.jobsView([{ tid: 'call_b', cmd: 'x', t0: 1 }], NOW, { bash: ['call_b'] })[0].canStop, true);
  // 后台子代理：主窗流里子代理起跑的那一帧交给宿主（agentRunning），宿主稍后去问一次注册表——「此刻停得了的
  // 后台子代理」清单只随注册表同步带来。只对当前会话发：对着旧会话号发会把用户刚切过去的新会话在途的同步作废掉
  const V4 = flat('js/harness/v4main.js');
  const body = /    agentRunning: function \(row\) \{([\s\S]*?)\n    \},/.exec(V4)[1];
  const asked = [];
  const hook = (sid, soon, fileRunning = () => false) => new Function('row', 'fileRunning', 'agentFiles', '_HG',
    '_hgRegSyncSoon', 'console', body).bind(null, { tid: 'c1' }, fileRunning, () => ({ paint() {} }), { sid }, soon,
    { error() {} });
  hook('sid-7', (s) => asked.push(s))();
  assert.deepEqual(asked, ['sid-7'], '子代理起跑的那一帧让宿主去问注册表');
  asked.length = 0;
  hook('', (s) => asked.push(s))();
  assert.deepEqual(asked, [], '没有当前会话就不问');
  hook('sid-7', (s) => asked.push(s), () => { throw new Error('档案坏了'); })();
  assert.deepEqual(asked, ['sid-7'], '建档出错不拦着问注册表（两件事各兜各的）');
  // 对照（变异）：宿主不去问——上面「让宿主去问注册表」要红
  const quiet = body.replace(/try \{ if \(_HG\.sid\) _hgRegSyncSoon\(_HG\.sid\); \} catch \(e\) \{[^\n]*\}/, '');
  assert.notEqual(quiet, body, '变异没有命中');
  asked.length = 0;
  new Function('row', 'fileRunning', 'agentFiles', '_HG', '_hgRegSyncSoon', 'console', quiet)
    .bind(null, { tid: 'c1' }, () => false, () => ({ paint() {} }), { sid: 'sid-7' }, (s) => asked.push(s), { error() {} })();
  assert.deepEqual(asked, [], '变异体：子代理起跑不问注册表');
});

// ====================================================================== 组件

const ON = (over) => Object.assign({
  tid: '__team__', agentsView: () => ({ rows: [], meta: '', jobs: [], ticking: false }),
  agentClick() {}, stopAgent() {}, stopBash() {}, addAgent() {}, agentSettings() {}, toggle() {}, openTodo() {},
}, over || {});
const storeOf = (fields) => createStore(Object.assign({ capsuleRev: 0, subActive: '__team__', subOpen: true, sessions: [],
  taskTodos: null, taskUi: { subMore: false, todoMore: false, open: '' } }, fields));
const draw = (fields, on) => render(createElement(TaskPane, { store: storeOf(fields), on }));
/** 把图标库的 SVG 收成一个空壳，断言读起来是「哪一枚图标」而不是一长串路径。 */
const squish = (html) => html.replace(/<svg[\s\S]*?<\/svg>/g, (m) => {
  for (const k of Object.keys(ICO16)) if (ICO16[k] === m) return '@' + k;
  return m;
});
const subRow = (st, tid, over) => Object.assign({ st, tid, rpl: false, state: { run: '运行中', ok: '已完成', err: '已失败', stop: '已停止' }[st],
  name: '探查', sub: '看看 a.py · 12.3k tok · 3m5s', title: '探查：看看 a.py' }, over || {});
const todo = (content, status, priority, position) => ({ content, status, priority, position });

test('三栏的结构：顶上两个入口、三个分区各带标题与计数；都是空的写明空态', async () => {
  const html = squish(draw({}, ON()));
  assert.match(html, /^<div class="hg-task" data-hg-taskpane="true"><div class="hg-task-head">/);
  assert.ok(html.includes('<button type="button" class="hg-task-add" data-hg-task-add="true"><i class="hg-task-ico">@plus</i>新增子代理</button>'), '左上：新增子代理');
  assert.ok(html.includes('<button type="button" class="hg-task-set" data-hg-task-set="true"><i class="hg-task-ico">@gear</i>子代理设置</button>'), '右上：子代理设置');
  const secs = [...html.matchAll(/<section class="hg-task-sec" aria-label="([^"]+)" data-hg-task-sec="([^"]+)">/g)].map((m) => [m[1], m[2]]);
  assert.deepEqual(secs, [['子智能体', 'subs'], ['待办任务', 'todos'], ['后台任务', 'jobs']], '三个分区，顺序照效果图');
  for (const t of ['子智能体', '待办任务', '后台任务']) assert.ok(html.includes('<span class="hg-task-title">' + t + '</span>'), t + ' 的标题');
  assert.ok(html.includes('<div class="hg-task-empty">还没有子智能体</div>'), '子智能体空态');
  assert.ok(html.includes('<div class="hg-task-empty" data-hg-task-todoload="true">读取中…</div>'), '待办还没取到：读取中');
  assert.ok(html.includes('<div class="hg-task-empty">没有在跑的后台任务</div>'), '后台任务空态');
  assert.equal(/data-hg-task-(submore|todomore)/.test(html), false, '空的没有折叠钮');
  // 对照：少一栏的标题
  const bad = await badPane('<section className="hg-task-sec" aria-label="后台任务" data-hg-task-sec="jobs">', '<section data-hg-task-sec="jobs">');
  assert.equal(squish(render(createElement(bad.TaskPane, { store: storeOf({}), on: ON() }))).includes('aria-label="后台任务"'), false, '变异体：后台任务那栏没了无障碍名');
});

test('子智能体分栏：每行是 button（状态点、名字、状态词、一行摘要、箭头）；停得了的运行中行带「停止」钮、回放档行带记号；标题行写计数', async () => {
  const rows = [subRow('run', 'a', { sub: '甲 · 1.2k tok · 12s', name: '探查', title: '探查：甲', canStop: true }), subRow('run', 'e', { name: 'Task' }),
    subRow('ok', 'r1', { rpl: true, sub: '', name: 'general-purpose' }),
    subRow('err', 'b'), subRow('stop', 'c')];
  const html = squish(draw({}, ON({ agentsView: () => ({ rows, meta: '2 运行中 · 1 已完成 · 1 已失败 · 1 已停止', jobs: [], ticking: true }) })));
  assert.match(html, /<span class="hg-task-meta" data-hg-task-submeta="true">2 运行中 · 1 已完成 · 1 已失败 · 1 已停止<\/span>/);
  const tr = (tid) => { const i = html.indexOf('data-hg-task-sub="' + tid + '"'); assert.ok(i >= 0, '找不到行 ' + tid); return html.slice(html.lastIndexOf('<div', i), html.indexOf('</div>', i) + 6); };
  const a = tr('a');
  assert.match(a, /^<div class="hg-task-srow run" data-hg-task-sub="a">/, '行的类名跟着状态');
  assert.ok(a.includes('<button type="button" class="hg-task-hit" title="探查：甲" aria-label="打开子代理 探查：甲 · 1.2k tok · 12s">'), '行是一个 button（可点的文字动作不用 a）');
  assert.ok(a.includes('<span class="hg-task-dot run" aria-hidden="true"></span>'), '运行中的点');
  assert.ok(a.includes('<span class="hg-task-name">探查</span><span class="hg-task-state run">运行中</span>'), '名字与状态词');
  assert.ok(a.includes('<span class="hg-task-sub">甲 · 1.2k tok · 12s</span>'), '一行摘要');
  assert.equal(a.includes('hg-task-arrow'), false, '行尾不出箭头（用户拍板「箭头都去掉」）');
  assert.equal(a.includes('›'), false, '行尾不再有箭头字符');
  assert.ok(a.includes('<button type="button" class="hg-task-stop" data-hg-task-stop="a" aria-label="停止子代理 探查">停止</button>'), '停得了的运行中行带「停止」');
  assert.match(tr('e'), /^<div class="hg-task-srow run" data-hg-task-sub="e">/, '对照：没带停止凭据的运行中行');
  assert.equal(tr('e').includes('hg-task-stop'), false, '停不了的运行中行不画「停止」（点了也停不了，不骗人）');
  const r1 = tr('r1');
  assert.match(r1, /^<div class="hg-task-srow ok" data-hg-task-sub="r1" data-hg-task-rpl="1">/, '回放档行带记号');
  assert.ok(r1.includes('<span class="hg-task-dot done"'), '已完成的点是空心的那一档（类名 done）');
  assert.equal(r1.includes('hg-task-stop'), false, '已结束的没有「停止」');
  assert.equal(/class="hg-task-sub"/.test(r1), false, '没有摘要就不画那一格');
  assert.match(tr('b'), /^<div class="hg-task-srow err" data-hg-task-sub="b">/);
  assert.ok(tr('b').includes('<span class="hg-task-dot fail"'), '失败的点');
  assert.ok(tr('c').includes('<span class="hg-task-dot stop"'), '被停的点');
  // 对照：停不了的也画
  const noStop = await badPane('{r.canStop ? (\n        <button type="button" className="hg-task-stop"', '{true ? (\n        <button type="button" className="hg-task-stop"');
  const out = squish(render(createElement(noStop.TaskPane, { store: storeOf({}), on: ON({ agentsView: () => ({ rows: [rows[1]], meta: '', jobs: [], ticking: true }) }) })));
  assert.equal(out.includes('data-hg-task-stop'), true, '变异体：停不了的行也画了「停止」');
  // 对照：点类不跟状态走
  const sameDot = await badPane("const dot = r.st === 'run' ? 'run' : (r.st === 'err' ? 'fail' : (r.st === 'stop' ? 'stop' : 'done'));", "const dot = 'run';");
  const d = squish(render(createElement(sameDot.TaskPane, { store: storeOf({}), on: ON({ agentsView: () => ({ rows: [rows[2]], meta: '', jobs: [], ticking: false }) }) })));
  assert.ok(d.includes('hg-task-dot run'), '变异体：失败的行也是运行中的点');
});

test('待办分栏：点跟状态走（进行中转圈 / 已完成空心 / 待处理灰）、内容、优先级徽章 高 / 中 / 低；标题行写进度计数', async () => {
  const items = [todo('甲', 'in_progress', 'high', 0), todo('乙', 'pending', 'medium', 1), todo('丙', 'completed', 'low', 2), todo('丁', 'pending', null, 3)];
  const html = squish(draw({ taskTodos: { items } }, ON()));
  assert.match(html, /<span class="hg-task-meta" data-hg-task-todometa="true">1 已完成 · 1 进行中 · 2 待处理<\/span>/);
  const row = (pos) => { const i = html.indexOf('data-hg-task-todo="' + pos + '"'); assert.ok(i >= 0); return html.slice(html.lastIndexOf('<div', i), html.indexOf('</div>', i) + 6); };
  const a = row(0);
  assert.match(a, /^<div class="hg-task-todo in_progress" data-hg-task-todo="0"><button type="button" class="hg-task-trow" aria-expanded="false">/);
  assert.ok(a.includes('<span class="hg-task-dot run spin" role="img" aria-label="进行中"></span><span class="hg-task-tsubj">甲</span><span class="hg-task-prio high">高</span>'), '进行中的行：转圈的点、内容、徽章「高」；没点开');
  assert.equal(a.includes('hg-task-chev'), false, '行尾不出箭头（用户拍板「箭头都去掉」）');
  assert.equal(a.includes('›'), false, '行尾不再有箭头字符');
  assert.ok(row(2).includes('<span class="hg-task-dot done" role="img" aria-label="已完成">'), '已完成的点（绿色空心）');
  assert.ok(row(2).includes('<span class="hg-task-tsubj done">丙</span>'), '已完成的待办正文带 done 类（压灰 + 删除线）');
  assert.ok(!row(0).includes('hg-task-tsubj done') && !row(3).includes('hg-task-tsubj done'), '进行中 / 待处理的正文不带 done');
  assert.ok(row(3).includes('<span class="hg-task-dot idle" role="img" aria-label="待处理">'), '待处理的点');
  assert.equal(row(3).includes('hg-task-prio'), false, '没设置优先级的不出徽章');
  assert.ok(row(1).includes('<span class="hg-task-prio medium">中</span>'), '中');
  assert.ok(row(2).includes('<span class="hg-task-prio low">低</span>'), '低');
  // 对照：优先级徽章谁都画
  const always = await badPane('{t.pri ? <span className={\'hg-task-prio \' + t.priKey}>{t.pri}</span> : null}', '<span className={\'hg-task-prio \' + t.priKey}>{t.priText}</span>');
  const out = squish(render(createElement(always.TaskPane, { store: storeOf({ taskTodos: { items } }), on: ON() })));
  assert.ok(out.includes('<span class="hg-task-prio ">未设置</span>'), '变异体：没设置优先级的也出了徽章');
});

test('待办点开（点哪一条按内容认）：正文全文 +「优先级：X · 状态：Y」；再点收起；同一内容的另一条也跟着展开', () => {
  const items = [todo('写接口\n分两层', 'pending', 'high', 0), todo('乙', 'completed', 'low', 1), todo('同文', 'pending', 'medium', 2), todo('同文', 'in_progress', null, 3)];
  const open = (who) => squish(draw({ taskTodos: { items }, taskUi: { subMore: false, todoMore: false, open: who } }, ON()));
  const a = open('写接口\n分两层');
  assert.ok(a.includes('<div class="hg-task-todo pending open" data-hg-task-todo="0"><button type="button" class="hg-task-trow" aria-expanded="true">'), '展开的那一行带 open、aria-expanded 为真');
  assert.ok(a.includes('<div class="hg-task-tdetail"><p class="hg-task-tfull">写接口\n分两层</p><p>优先级：高 · 状态：待处理</p></div>'), '全文与「优先级 · 状态」');
  const other = a.slice(a.indexOf('data-hg-task-todo="1"'));
  assert.ok(other.includes('aria-expanded="false"') && !other.includes('hg-task-tdetail'), '别的行没展开');
  assert.equal(open('乙').includes('<p>优先级：低 · 状态：已完成</p>'), true);
  assert.equal(open('同文').match(/aria-expanded="true"/g).length, 2, '同内容的两条一起展开（按内容认）');
  assert.equal(open('同文').match(/<p>优先级：未设置 · 状态：进行中<\/p>/g).length, 1, '没设置优先级的写「未设置」');
  assert.equal(open('').includes('hg-task-tdetail'), false, '没点开的：一条都不展开');
  assert.equal(open('写接口\n分两层').includes('aria-expanded="true"'), true);
});

test('待办的三种没有清单：还没取到写「读取中…」；这一趟没取到而手里一份都没有写「读取失败」；真的没有写「暂无待办」；手里有上一份时照画并注明是旧的', () => {
  assert.ok(draw({ taskTodos: null }, ON()).includes('<div class="hg-task-empty" data-hg-task-todoload="true">读取中…</div>'));
  const fail = draw({ taskTodos: { err: '后端挂了' } }, ON());
  assert.ok(fail.includes('<div class="hg-task-empty" data-hg-task-todoerr="true" title="后端挂了">待办读取失败</div>'), '读取失败：悬停给原因');
  assert.equal(fail.includes('data-hg-task-todoload'), false);
  const empty = draw({ taskTodos: { items: [] } }, ON());
  assert.ok(empty.includes('<div class="hg-task-empty">暂无待办</div>'), '取到了、是空的');
  assert.equal(empty.includes('data-hg-task-todoload'), false);
  const stale = squish(draw({ taskTodos: { items: [todo('甲', 'pending', 'high', 0)], err: '网络断了' } }, ON()));
  assert.ok(stale.includes('<div class="hg-task-todo pending" data-hg-task-todo="0">'), '手里有上一份：照画');
  assert.ok(stale.includes('<div class="hg-task-errnote" title="网络断了">刷新失败，显示的是上一次取到的</div>'), '并注明是旧的');
});

test('后台任务分栏：每条一行（运行中的点、命令、已运行多久），悬浮给完整命令；标题行写在跑几个；停得了的行尾带「停止」', () => {
  const jobs = [{ key: 'k1', text: '编译 整个 工程', title: '命令：npm run build', t0: 1, dur: '1m5s' }, { key: 'k2', text: '（无描述）', title: '', t0: 0, dur: '' },
    { key: 'call_b', tid: 'call_b', text: 'sleep 100', title: '', t0: 1, dur: '1s', canStop: true }];
  const html = squish(draw({}, ON({ agentsView: () => ({ rows: [], meta: '', jobs, ticking: true }) })));
  assert.ok(html.includes('<span class="hg-task-meta" data-hg-task-jobmeta="true">3 个在跑</span>'));
  assert.ok(html.includes('<div class="hg-task-job" data-hg-task-job="k1" title="命令：npm run build"><span class="hg-task-dot run" aria-hidden="true"></span>'
    + '<span class="hg-task-jobcmd">编译 整个 工程</span><span class="hg-task-jobmeta">已运行 1m5s</span></div>'), '停不了的没有「停止」');
  const two = html.slice(html.indexOf('data-hg-task-job="k2"'));
  assert.ok(two.includes('<span class="hg-task-jobcmd">（无描述）</span></div>'), '没有起跑时刻的不写「已运行」');
  const three = html.slice(html.indexOf('data-hg-task-job="call_b"'));
  assert.ok(three.includes('<span class="hg-task-jobcmd">sleep 100</span><span class="hg-task-jobmeta">已运行 1s</span>'
    + '<button type="button" class="hg-task-stop" data-hg-task-stop="call_b" aria-label="停止后台命令">停止</button>'), '停得了的后台命令带「停止」');
});

test('折叠与展开：一栏 6 行不折；7 行露 5 行、钮上写「显示其余 2 个」；展开了全露、钮上写「收起」（两栏各算各的）', async () => {
  const mk = (n) => Array.from({ length: n }, (_, i) => subRow(i % 2 ? 'ok' : 'run', 'a' + i, { sub: 'x' }));
  const count = (html, re) => (html.match(re) || []).length;
  const six = draw({}, ON({ agentsView: () => ({ rows: mk(6), meta: '', jobs: [], ticking: false }) }));
  assert.deepEqual([count(six, /data-hg-task-sub=/g), six.includes('data-hg-task-submore')], [6, false], '6 行：全露、没有钮');
  const seven = draw({}, ON({ agentsView: () => ({ rows: mk(7), meta: '', jobs: [], ticking: false }) }));
  assert.deepEqual([count(seven, /data-hg-task-sub=/g), seven.includes('data-hg-task-sub="a6"')], [5, false], '7 行：露 5 行');
  assert.ok(seven.includes('<button type="button" class="hg-task-more" data-hg-task-submore="true">显示其余 2 个</button>'));
  const more = draw({ taskUi: { subMore: true, todoMore: false, open: '' } }, ON({ agentsView: () => ({ rows: mk(7), meta: '', jobs: [], ticking: false }) }));
  assert.deepEqual([count(more, /data-hg-task-sub=/g), more.includes('data-hg-task-sub="a6"')], [7, true], '展开了：全露');
  assert.ok(more.includes('data-hg-task-submore="true">收起</button>'), '钮上写「收起」');
  const items = Array.from({ length: 8 }, (_, i) => todo('待办 ' + i, 'pending', 'low', i));
  const both = draw({ taskTodos: { items }, taskUi: { subMore: false, todoMore: true, open: '' } },
    ON({ agentsView: () => ({ rows: mk(7), meta: '', jobs: [], ticking: false }) }));
  assert.deepEqual([count(both, /data-hg-task-sub=/g), count(both, /data-hg-task-todo=/g), both.includes('data-hg-task-submore="true">显示其余 2 个'),
    both.includes('data-hg-task-todomore="true">收起')], [5, 8, true, true], '待办展开着、子智能体收着：各管各的');
  // 对照：折了也不出钮——藏着的两行再也点不出来
  const noBtn = await badPane('{sub.foldable ? (\n          <button type="button" className="hg-task-more" data-hg-task-submore', '{false ? (\n          <button type="button" className="hg-task-more" data-hg-task-submore');
  const out = render(createElement(noBtn.TaskPane, { store: storeOf({}), on: ON({ agentsView: () => ({ rows: mk(7), meta: '', jobs: [], ticking: false }) }) }));
  assert.deepEqual([count(out, /data-hg-task-sub=/g), out.includes('data-hg-task-submore')], [5, false], '变异体：藏了 2 行却没有钮');
});

test('没激活不画（也不去向宿主要数据）；分屏收着照画（根由宿主藏着，只是不记时）；视图模型抛了画整页占位；仓库里没有开合那一项也画得出来', async () => {
  let asked = 0;
  const on = ON({ agentsView: () => { asked++; return { rows: [], meta: '', jobs: [], ticking: false }; } });
  assert.equal(draw({ subActive: '__docopen__' }, on), '', '分屏开着但在别的 tab：整个面板不画');
  assert.equal(asked, 0, '没激活：不向宿主要数据');
  assert.ok(draw({}, on).includes('data-hg-taskpane'), '激活：画');
  assert.equal(asked, 1, '激活的那一次去向宿主要了数据');
  assert.ok(draw({ subOpen: false }, on).includes('data-hg-taskpane'), '分屏收着：面板照画，只是不记时');
  assert.equal(asked, 2);
  const boom = draw({}, ON({ agentsView: () => { throw new Error('档案坏了'); } }));
  assert.match(boom, /^<div class="hg-task-err" data-hg-task-err="true">\[hg-task\] 面板渲染异常 档案坏了<\/div>$/);
  const bare = draw({ taskUi: undefined }, ON());
  assert.ok(bare.includes('data-hg-taskpane'), '仓库里没有 taskUi：按全收着画，不抛');
  // 对照：没激活也往下画——view 是 null，组件自己抛出来（没有「不画」这一步）
  const always = await badPane('if (!view) return null;', '');
  assert.throws(() => render(createElement(always.TaskPane, { store: storeOf({ subActive: '__docopen__' }), on: ON() })), TypeError,
    '变异体：没激活时没有「不画」这一步');
  // 对照：视图模型抛了不兜
  const bareBoom = await badPane("try { return on.agentsView(now); } catch (e) {", "try { return on.agentsView(now); } catch (e) { throw e;");
  assert.throws(() => render(createElement(bareBoom.TaskPane, { store: storeOf({}), on: ON({ agentsView: () => { throw new Error('档案坏了'); } }) })),
    /档案坏了/, '变异体：视图模型的错冒上来，整页带倒');
});

test('渲染层：后端来的字（描述、待办内容、命令、出错原因）一律当文本画；现成的 HTML 串只放图标库那几枚', async () => {
  selfCheck(assert);
  const E = asText(EVIL);
  const rows = [subRow('run', 'a', { name: '探查', sub: EVIL, title: EVIL })];
  const items = [todo(EVIL, 'pending', 'high', 0)];
  const html = squish(draw({ taskTodos: { items, err: EVIL }, taskUi: { subMore: false, todoMore: false, open: EVIL } },
    ON({ agentsView: () => ({ rows, meta: '', jobs: [{ key: 'k', text: EVIL, title: EVIL, t0: 1, dur: '1s' }], ticking: true }) })));
  const TAGS = ['div', 'button', 'span', 'section', 'i', 'svg', 'p'];
  const ATTRS = ['class', 'type', 'title', 'aria-label', 'aria-hidden', 'aria-expanded', 'role', 'data-hg-taskpane', 'data-hg-task-add',
    'data-hg-task-set', 'data-hg-task-sec', 'data-hg-task-sub', 'data-hg-task-rpl', 'data-hg-task-stop', 'data-hg-task-todo', 'data-hg-task-job',
    'data-hg-task-submeta', 'data-hg-task-todometa', 'data-hg-task-jobmeta', 'data-hg-task-err', 'data-hg-task-todoerr', 'data-hg-task-todoload',
    'data-hg-task-submore', 'data-hg-task-todomore', 'data-hg-task-subs', 'data-hg-task-todos', 'data-hg-task-jobs'];
  assert.deepEqual(check(html, TAGS, ATTRS), [], '只有自己拼的标签与属性');
  assert.ok(html.includes('<span class="hg-task-sub">' + E + '</span>'), '子智能体的摘要：转义后的');
  assert.ok(html.includes('<span class="hg-task-tsubj">' + E + '</span>'), '待办内容');
  assert.ok(html.includes('<span class="hg-task-jobcmd">' + E + '</span>'), '命令');
  assert.ok(html.includes('<div class="hg-task-errnote" title="' + E + '">'), '出错原因只放在属性里（转义过）');
  assert.deepEqual([...PANE_JSX.matchAll(/dangerouslySetInnerHTML=\{\{ __html: ([^}]+) \}\}/g)].map((m) => m[1]), ['ICO16[n] || \'\''],
    '现成的 HTML 串只有图标那一格');
  // 对照（变异）：摘要拼进 HTML 串——判别必须报
  const leak = await badPane('{r.sub ? <span className="hg-task-sub">{r.sub}</span> : null}',
    '{r.sub ? <span className="hg-task-sub" dangerouslySetInnerHTML={{ __html: r.sub }} /> : null}');
  const out = squish(render(createElement(leak.TaskPane, { store: storeOf({}), on: ON({ agentsView: () => ({ rows, meta: '', jobs: [], ticking: true }) }) })));
  assert.match(check(out, TAGS, ATTRS).join(), /标签 img/, '判别没报');
});

test('界面文字里没有彩色 emoji：图标只用图标库的 SVG；箭头、叉是单色文本字形', () => {
  const rows = [subRow('run', 'a'), subRow('ok', 'b')];
  const html = squish(draw({ taskTodos: { items: [todo('甲', 'in_progress', 'high', 0)] } },
    ON({ agentsView: () => ({ rows, meta: 'x', jobs: [{ key: 'k', text: 'c', title: '', t0: 1, dur: '1s' }], ticking: true }) })));
  const text = html.replace(/@[a-zA-Z]+/g, '').replace(/<[^>]+>/g, '');
  assert.equal(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{1F000}-\u{1F2FF}]/u.test(text), false, '文字里没有彩色 emoji：' + text);
  assert.deepEqual([...html.matchAll(/@([a-zA-Z]+)/g)].map((m) => m[1]), ['plus', 'gear'], '图标只有新增与设置那两枚');
  for (const n of ['plus', 'gear']) assert.ok(/^<svg[\s\S]*<\/svg>$/.test(ICO16[n]) && !/<img|emoji/i.test(ICO16[n]), n + ' 是单色 SVG');
});

// ====================================================================== 宿主（harness/taskpanel.js 切出来真跑）

const HOST_FNS = ['taskMount', 'taskOpen', '_restore', '_ensurePane', '_destroy', '_todoPollStart', '_todoTick', '_applyTodos', 'taskPull', '_todoFail', 'taskTurnEnd', 'agentsView', '_toggle', '_openTodo', '_agentFocusOpen'];
const HOST_BODY = cut(HOST, 'const _T = {', '\n};') + '\n' + cut(HOST, 'const PANE_ON = {', '\n};') + '\n'
  + HOST_FNS.map((n) => cut(HOST, 'function ' + n + '(', '\n}\n')).join('\n');

/** 宿主的场地：真的凭据守卫、真的视图模型；请求可控，会话页的入口只记调用。 */
function hostRig(opt = {}) {
  const fx = fakeFetch();
  const calls = { reg: [], show: [], tab: [], banner: [], mount: [], stop: [] };
  const HG = { sid: opt.sid === undefined ? 's1' : opt.sid, agents: {}, dyn: null, taskTodos: opt.todos === undefined ? null : opt.todos,
    taskUi: { subMore: false, todoMore: false, open: '' }, rplSeq: 0 };
  const sub = { tabs: {}, order: [], active: null, manual: false };
  const sig = opt.signal === undefined ? null : opt.signal;
  const mkPane = () => { const sc = { className: '', dataset: {}, style: {}, isConnected: true, appended: 0,
    appendChild() { this.appended++; } }; return sc; };
  let unmounted = 0;
  const api = run(opt.src || HOST_BODY, {
    guard, _hgConn: opt.conn === undefined ? { id: 'c1' } : opt.conn, tabSignal: () => sig, showBanner: (m, ms) => calls.banner.push([m, ms]),
    _HG: HG, nodes: { subBody: opt.noBody ? null : { appendChild() {} } }, _UI: { id: 'ui' }, mountInto: (sc, Comp, props) => { calls.mount.push([Comp.name, props.store === undefined ? 'x' : 'ui']); return () => { unmounted++; }; },
    _subDocOpenEnsure: () => calls.show.push('docOpen'), _hgBgShells: (sid) => (opt.jobs ? opt.jobs(sid) : []),
    _hgRegSync: (sid) => { calls.reg.push(sid); }, _AGENT_LABEL: { Explore: '探查' },
    stopWork: (sid, kind, id) => { calls.stop.push([sid, kind, id]); return Promise.resolve({ ok: true, j: {} }); },
    _SUB_TEAM: '__team__', _sub: sub, _subActivate: (tid) => calls.tab.push(['activate', tid]), _subAgentOpen: (tid, isRpl) => calls.tab.push(['open', tid, isRpl]),
    _subPseudoOnRebuild: (tid, fn) => calls.tab.push(['register', tid, fn]), _subShow: (tid, user) => calls.tab.push(['show', tid, user]),
    _subTabsPaint: () => calls.tab.push(['paint']),
    focusOpen: (key, o) => { calls.tab.push(['focus', key, o && o.type]); return opt.focusOk !== false; },
    poller: opt.poller || (() => ({ stop() {}, poke() {} })),
    openAgentDefs: (mode) => calls.tab.push(['defs', mode || 'list']),
    agentRowView: M.agentRowView, agentRows: M.agentRows, jobsView: M.jobsView, subMeta: M.subMeta, TaskPane: TaskPane,
    document: { createElement: () => mkPane() },
    fetch: fx.fetch,
  }, 'return { PANE_ON, taskMount, taskOpen, taskPull, taskTurnEnd, agentsView, _destroy, _restore, _T };');
  return { api, fx, calls, HG, sub, unmounted: () => unmounted };
}
const TODO_URL = '/api/harness/todo_list?sid=s1';
const list = (n) => Array.from({ length: n }, (_, i) => todo('事 ' + i, 'pending', 'low', i));

test('取数时序：面板打开拉一次——待办问后端、子智能体让注册表重查；回来写进受管字段（整份换）', async () => {
  const r = hostRig({ todos: { items: list(2) } });
  const before = r.HG.taskTodos;
  r.api.taskPull();
  assert.deepEqual([r.fx.queue.map((q) => q.url), r.calls.reg], [[TODO_URL], ['s1']], '拉一次：一个请求、一次注册表重查');
  await r.fx.reply(0, { ok: true, sid: 's1', items: list(3) });
  assert.deepEqual([r.HG.taskTodos.items.length, r.HG.taskTodos === before], [3, false], '回来：整份换了一份新的');
  // 会话号里的特殊字符按查询串转义
  const esc = hostRig({ sid: 'a b&c' });
  esc.api.taskPull();
  assert.equal(esc.fx.queue[0].url, '/api/harness/todo_list?sid=a%20b%26c');
  // 对照：不重查注册表——面板里的子智能体是上一场的
  const bad = hostRig({ src: mutant(HOST_BODY, '  _hgRegSync(sid);\n', '') });
  bad.api.taskPull();
  assert.deepEqual(bad.calls.reg, [], '变异体：注册表没重查');
});

test('取数时序：连着拉两次，先发的后到不许盖掉后发的（在途不叠）', async () => {
  const r = hostRig();
  r.api.taskPull();
  r.api.taskPull();
  assert.equal(r.fx.queue.length, 2, '两趟都发出去了（没有「在途就不发」的丢拍）');
  await r.fx.reply(1, { ok: true, items: list(9) });
  assert.equal(r.HG.taskTodos.items.length, 9, '后发的先到：落地');
  await r.fx.reply(0, { ok: true, items: list(1) });
  assert.equal(r.HG.taskTodos.items.length, 9, '先发的后到：不盖');
  // 对照：不认凭据
  const bad = hostRig({ src: mutant(HOST_BODY, 'if (!g.live(mine) || _HG.sid !== sid) return;', 'if (_HG.sid !== sid) return;') });
  bad.api.taskPull(); bad.api.taskPull();
  await bad.fx.reply(1, { ok: true, items: list(9) });
  await bad.fx.reply(0, { ok: true, items: list(1) });
  assert.equal(bad.HG.taskTodos.items.length, 1, '变异体：旧的那趟把新的盖了');
});

test('取数时序：等结果的这会儿切走了会话——不写（甲会话的待办不落到乙会话的界面上）', async () => {
  const r = hostRig();
  r.api.taskPull();
  r.HG.sid = 's2';
  await r.fx.reply(0, { ok: true, items: list(4) });
  assert.equal(r.HG.taskTodos, null, '切走了：这一份没写');
  // 对照：只认凭据、不比会话
  const bad = hostRig({ src: mutant(HOST_BODY, 'if (!g.live(mine) || _HG.sid !== sid) return;', 'if (!g.live(mine)) return;') });
  bad.api.taskPull();
  bad.HG.sid = 's2';
  await bad.fx.reply(0, { ok: true, items: list(4) });
  assert.equal(bad.HG.taskTodos.items.length, 4, '变异体：甲会话的待办落到了乙会话');
});

test('取数时序：面板关了（销毁信号作废）之后在途的那一拍才回来——不写；凭据绑的是会话页的销毁信号', async () => {
  // taskMount 把凭据换绑到会话页的销毁信号上
  const ac = new AbortController();
  const r = hostRig({ signal: ac.signal });
  assert.equal(typeof r.api.taskMount, 'function');
  r.api.taskMount();
  assert.deepEqual(r.calls.tab.filter((c) => c[0] === 'register').map((c) => [c[1], typeof c[2]]), [['__team__', 'function']], '同时登记伪 tab 的重建入口');
  r.api.taskPull();
  assert.equal(r.fx.queue.length, 1, '面板在：照常发');
  ac.abort();                                   // 关标签页：各域收尾、销毁信号作废
  await r.fx.reply(0, { ok: true, items: list(4) });
  assert.equal(r.HG.taskTodos, null, '销毁之后回来的：不写');
  r.api.taskPull();
  assert.equal(r.fx.queue.length, 2, '销毁之后还调它（比如回合结束的那一拍）：请求照样发出去，但回来一律不作数');
  await r.fx.reply(1, { ok: true, items: list(4) });
  assert.equal(r.HG.taskTodos, null, '销毁之后取的凭据也不作数');
  // 对照：凭据不绑信号
  const ac2 = new AbortController();
  const bad = hostRig({ signal: ac2.signal, src: mutant(HOST_BODY, '_T.req = guard(_hgConn ? tabSignal(_hgConn) : undefined);', '_T.req = guard();') });
  bad.api.taskMount();
  bad.api.taskPull();
  ac2.abort();
  await bad.fx.reply(0, { ok: true, items: list(4) });
  assert.equal(bad.HG.taskTodos.items.length, 4, '变异体：面板都没了，回来的待办照样落进状态');
});

test('取数失败：手里已有上一份就留着它、标上出错；一份都没有只记出错；应答不合规（不是 ok、items 不是数组）按失败或空清单办', async () => {
  const r = hostRig({ todos: { items: list(2) } });
  r.api.taskPull();
  await r.fx.fail(0, new Error('网络断了'));
  assert.deepEqual([r.HG.taskTodos.items.length, r.HG.taskTodos.err], [2, '读取失败'], '失败：留上一份、标「读取失败」');
  r.api.taskPull();
  await r.fx.reply(1, { ok: false, err: '后端挂了' });
  assert.deepEqual([r.HG.taskTodos.items.length, r.HG.taskTodos.err], [2, '后端挂了'], '后端说了原因就用它的');
  const none = hostRig();
  none.api.taskPull();
  await none.fx.fail(0, new Error('x'));
  assert.deepEqual(none.HG.taskTodos, { err: '读取失败' }, '一份都没有：只有出错');
  none.api.taskPull();
  await none.fx.reply(1, { ok: true, items: '不是数组' });
  assert.deepEqual(none.HG.taskTodos, { items: [] }, '应答里的清单不是数组：当空清单');
  none.api.taskPull();
  await none.fx.reply(2, null);
  assert.deepEqual(none.HG.taskTodos, { items: [], err: '读取失败' }, '应答是空的：按失败办，上一份（空清单）留着');
  // 对照：失败时把上一份丢了
  const bad = hostRig({ todos: { items: list(2) }, src: mutant(HOST_BODY, 'return (prev && Array.isArray(prev.items)) ? { items: prev.items, err } : { err };', 'return { err };') });
  bad.api.taskPull();
  await bad.fx.fail(0, new Error('x'));
  assert.deepEqual(bad.HG.taskTodos, { err: '读取失败' }, '变异体：一次失败把手里的清单清没了');
  // 对照：失败不标出错——界面把旧的清单当成新的
  const mute = hostRig({ todos: { items: list(2) }, src: mutant(HOST_BODY, "? { items: Array.isArray(j.items) ? j.items : [] }\n    : _todoFail((j && j.err) || '');", "? { items: Array.isArray(j.items) ? j.items : [] }\n    : { items: _HG.taskTodos ? _HG.taskTodos.items : [] };") });
  mute.api.taskPull();
  await mute.fx.reply(0, { ok: false });
  assert.deepEqual(mute.HG.taskTodos, { items: list(2) }, '变异体：没取到却没有任何标记');
});

test('还没有会话：不取、不等；上一场留下的出错标记清掉——新会话不该顶着「读取失败」', () => {
  const r = hostRig({ sid: null, todos: { err: '读取失败' } });
  r.api.taskPull();
  assert.deepEqual([r.fx.queue.length, r.HG.taskTodos, r.calls.reg], [0, { items: [] }, []]);
  const keep = hostRig({ sid: null, todos: { items: list(2) } });
  keep.api.taskPull();
  assert.equal(keep.HG.taskTodos.items.length, 2, '手里有清单的：原样留着（同一个引用）');
  const fresh = hostRig({ sid: null, todos: null });
  fresh.api.taskPull();
  assert.deepEqual(fresh.HG.taskTodos, { items: [] }, '还没有这一份：给一份空的（界面不一直写「读取中」）');
  const bad = hostRig({ sid: null, todos: { err: '读取失败' }, src: mutant(HOST_BODY, "if (!sid) { if (!_HG.taskTodos || _HG.taskTodos.err) _HG.taskTodos = { items: [] }; return; }", 'if (!sid) return;') });
  bad.api.taskPull();
  assert.equal(bad.HG.taskTodos.err, '读取失败', '变异体：新会话顶着上一场的「读取失败」');
});

test('回合结束再拉一次：面板在场才拉；不在场不拉（没人看着，下次打开面板时会拉）', async () => {
  const r = hostRig();
  r.api.taskPull();
  r.api._T.sc = { isConnected: true };
  r.api.taskTurnEnd();
  assert.equal(r.fx.queue.length, 2, '面板在场：回合结束拉一次');
  r.api._T.sc = { isConnected: false };         // DOM 被摘了（切会话清场）
  r.api.taskTurnEnd();
  assert.equal(r.fx.queue.length, 2, '面板不在场：不拉');
  r.api._T.sc = null;
  r.api.taskTurnEnd();
  assert.equal(r.fx.queue.length, 2);
  // 对照：不在场也拉
  const bad = hostRig({ src: mutant(HOST_BODY, 'if (_T.sc && _T.sc.isConnected) taskPull();', 'taskPull();') });
  bad.api.taskTurnEnd();
  assert.equal(bad.fx.queue.length, 1, '变异体：面板都不在，每回回合结束都白发一趟');
});

test('打开任务管理（taskOpen）：建伪 tab 并挂上面板、补建「打开文件」、置手动、展开、激活、取数——一步不少、先后不乱；tab 已在场就认回', () => {
  const r = hostRig();
  r.api.taskOpen();
  assert.deepEqual(r.calls.tab, [['paint'], ['show', '__team__', true], ['activate', '__team__']], '先建 tab（画一次 tab 条），再展开、激活');
  assert.deepEqual(r.calls.show, ['docOpen'], '建完 tab 紧接着补建「打开文件」（tab 条上任务管理排在它前面）');
  assert.deepEqual([r.sub.manual, r.calls.tab.filter((c) => c[0] === 'activate').map((c) => c[1]), r.sub.order, !!r.sub.tabs.__team__, r.fx.queue.map((q) => q.url)],
    [true, ['__team__'], ['__team__'], true, [TODO_URL]], '手动的（回合终结不自动收）；最后取数');
  assert.equal(r.sub.tabs.__team__.sc.style.display, 'none', '刚建出来还没激活：先藏着（不与激活 tab 平分高度）');
  assert.deepEqual(r.sub.tabs.__team__.pseudo, true);
  assert.equal(typeof r.sub.tabs.__team__.onDestroy, 'function', 'tab 被关 / 清场时的收尾挂在 tab 上');
  // 已在场：认回，不重挂
  r.api.taskOpen();
  assert.deepEqual([r.calls.mount.length, r.calls.tab.filter((c) => c[0] === 'activate').length], [1, 2], '面板只挂了一回；激活照做（切回任务管理）');
  // 对照：打开时不取数——用户看着的是上一场的数据
  const bad = hostRig({ src: mutant(HOST_BODY, '  _subActivate(_SUB_TEAM);\n  taskPull();\n}', '  _subActivate(_SUB_TEAM);\n}') });
  bad.api.taskOpen();
  assert.equal(bad.fx.queue.length, 0, '变异体：打开了面板却不取数');
  // 对照：先建「打开文件」再建任务管理——tab 条上顺序反了（用户令「任务管理排前并激活」）
  const swapped = hostRig({ src: mutant(HOST_BODY,
    '  if (!_ensurePane()) return;\n  // 胶囊展开后「打开文件」也要在场（用户令）：与任务管理同级的伪 tab。先建任务管理再建它，tab 条上任务管理排在前面\n  try { if (typeof _subDocOpenEnsure === \'function\') _subDocOpenEnsure(); } catch (_) {}\n',
    '  if (!_ensurePane()) return;\n') });
  swapped.api.taskOpen();
  assert.equal(swapped.calls.show.length, 0, '自检：变异体里不再补建');
  // 分屏的正文节点不在（AI 会话页不在）：什么都不做
  const gone = hostRig({ noBody: true });
  gone.api.taskMount();
  gone.api.taskOpen();
  assert.deepEqual([gone.calls.tab.filter((c) => c[0] !== 'register').length, gone.fx.queue.length, gone.sub.tabs.__team__], [0, 0, undefined]);
});

test('面板的收尾（tab 被关 / 切会话清场）：在途的取数作废、卸根、两格状态复位；切回会话时按登记的入口重建并取数', async () => {
  const r = hostRig({ todos: { items: list(3) } });
  r.api.taskOpen();
  r.HG.taskUi = { subMore: true, todoMore: true, open: '事 0' };
  r.api.taskPull();
  const sc = r.api._T.sc;
  const onDestroy = r.sub.tabs.__team__.onDestroy;
  onDestroy();
  assert.deepEqual([r.unmounted(), r.api._T.sc, r.HG.taskTodos, r.HG.taskUi], [1, null, null, { subMore: false, todoMore: false, open: '' }], '卸根、清场');
  await r.fx.reply(1, { ok: true, items: list(9) });
  assert.equal(r.HG.taskTodos, null, '收尾之后在途的那一拍回来：不写');
  void sc;
  // 切回会话：登记的入口把面板重建回来并取数（这一刻是另一个会话了）
  const back = hostRig();
  back.api.taskMount();
  const entry = back.calls.tab.find((c) => c[0] === 'register')[2];
  assert.equal(entry(), true, '返回「面板现在在不在」');
  assert.deepEqual([!!back.sub.tabs.__team__, back.fx.queue.map((q) => q.url)], [true, [TODO_URL]]);
  const noBody = hostRig({ noBody: true });
  noBody.api.taskMount();
  const e2 = noBody.calls.tab.find((c) => c[0] === 'register')[2];
  assert.equal(e2(), false, '分屏 DOM 不在：建不出来，如实返回不在');
});

test('面板上的动作：点一行子智能体优先开主区详情（有代理号的），拿不到真号的走右分屏老路（解析漏斗）；「新增子代理」「子代理设置」开管理页；折叠与点开整个换一份状态', () => {
  const r = hostRig();
  const P = r.api.PANE_ON;
  assert.equal(P.tid, '__team__');
  // 档案里有代理号：主区详情（V4Main.focusSub，带类型与 tid）
  r.HG.agents.a1 = { type: 'Explore', desc: '甲', taskId: 'ag-1' };
  P.agentClick('a1', false);
  // 幻影档案（unresolved、没有真身）：焦点视图要真代理号才有投影，走 _subAgentOpen 的解析漏斗
  r.HG.agents.a2 = { type: 'Task', desc: '乙', unresolved: true };
  P.agentClick('a2', false);
  // 回放档的条目：有代理号的也开主区详情
  r.HG.dyn = { agentsRpl: [{ rid: 'r1', type: 'Task', desc: '回放', agentId: 'ag-2' }] };
  P.agentClick('r1', true);
  // 回放档没有代理号的：老路（漏斗）
  r.HG.dyn.agentsRpl.push({ rid: 'r2', type: 'Task', desc: '没号' });
  P.agentClick('r2', true);
  assert.deepEqual(r.calls.tab.filter((c) => c[0] === 'focus' || c[0] === 'open'),
    [['focus', 'ag-1', 'Explore'], ['open', 'a2', false], ['focus', 'ag-2', 'Task'], ['open', 'r2', true]],
    '有号的开主区详情；没号的走解析漏斗');
  // 焦点视图开不起来（节点不在 / 没会话）：panel 侧回落右分屏老路，绝不是点了没反应
  const fb = hostRig({ focusOk: false });
  fb.HG.agents.a1 = { type: 'Explore', desc: '甲', taskId: 'ag-1' };
  fb.api.PANE_ON.agentClick('a1', false);
  assert.deepEqual(fb.calls.tab.filter((c) => c[0] === 'focus' || c[0] === 'open'),
    [['focus', 'ag-1', 'Explore'], ['open', 'a1', false]], '焦点视图打不开：回落右分屏');
  // 停止：子代理给代理号（调用号也认，后端自己找）、后台命令给调用号，都交给会话页那一个入口发停止命令
  r.HG.sid = 's1';
  P.stopAgent('a1');
  P.stopBash('call_b');
  assert.deepEqual(r.calls.stop, [['s1', 'subagent', 'a1'], ['s1', 'bash', 'call_b']], '两个停止键走同一个后端入口');
  assert.deepEqual(r.calls.banner, [], '停止由基座的终态事件画，这里不弹提示');
  P.addAgent(); P.agentSettings();
  assert.deepEqual(r.calls.tab.filter((c) => c[0] === 'defs'), [['defs', 'create'], ['defs', 'list']],
    '两个入口开子代理设置（管理页）：新增的直接落到表单那一档');
  const ui0 = r.HG.taskUi;
  P.toggle('sub');
  assert.deepEqual([r.HG.taskUi.subMore, r.HG.taskUi !== ui0], [true, true], '折叠：换了引用（仓库才认得它变了）');
  P.toggle('sub');
  P.toggle('todo');
  assert.deepEqual(r.HG.taskUi, { subMore: false, todoMore: true, open: '' });
  P.openTodo('甲');
  const ui1 = r.HG.taskUi;
  assert.deepEqual([ui1.open, ui1.todoMore, ui1 !== ui0], ['甲', true, true], '点开待办：其余的开合原样带过来');
  P.openTodo('甲');
  assert.equal(r.HG.taskUi.open, '', '再点同一条：收起');
  // 对照：就地改——仓库判它没变，面板不重画
  const bad = hostRig({ src: mutant(HOST_BODY, "_HG.taskUi = Object.assign({}, ui, which === 'sub' ? { subMore: !ui.subMore } : { todoMore: !ui.todoMore });",
    "ui[which === 'sub' ? 'subMore' : 'todoMore'] = !(which === 'sub' ? ui.subMore : ui.todoMore);") });
  const same = bad.HG.taskUi;
  bad.api.PANE_ON.toggle('sub');
  assert.equal(bad.HG.taskUi, same, '变异体：还是原来那个对象');
});

test('宿主交给组件的子智能体与后台任务此刻的样子：一链一行、运行中在前、计数、在跑才记时；停得了的清单随注册表同步带来', () => {
  const jobs = hostRig({ jobs: () => [{ cmd: 'npm run build', t0: 1000 }, { tid: 'call_b', cmd: 'sleep 100', t0: 1000 }] });
  jobs.HG.agents = { a1: { type: 'Explore', desc: '甲', t0: T0, done: false, canStop: true }, a2: { type: 'Explore', desc: '乙', t0: T0, done: true, doneAt: T0 + 5 } };
  const v = jobs.api.agentsView(NOW);
  assert.deepEqual(v.rows.map((r) => [r.tid, r.st, r.state, r.canStop]), [['a1', 'run', '运行中', true], ['a2', 'ok', '已完成', false]]);
  assert.equal(v.meta, '1 运行中 · 1 已完成');
  assert.deepEqual([v.jobs.length, v.ticking], [2, true]);
  assert.deepEqual(v.jobs.map((j) => [j.tid, j.canStop]), [['', false], ['call_b', false]], '没有清单：后台命令都不画停止键');
  jobs.HG.stopHandles = { subagent: ['ag-1'], bash: ['call_b'] };
  assert.deepEqual(jobs.api.agentsView(NOW).jobs.map((j) => j.canStop), [false, true], '清单里有它的才停得了');
  // 对照：宿主不把清单交给视图模型——停得了的也画不出停止键
  const noList = hostRig({ jobs: () => [{ tid: 'call_b', cmd: 'x', t0: 1 }], src: mutant(HOST_BODY,
    'jobsView(_hgBgShells(_HG.sid), now, _HG.stopHandles)', 'jobsView(_hgBgShells(_HG.sid), now)') });
  noList.HG.stopHandles = { bash: ['call_b'] };
  assert.equal(noList.api.agentsView(NOW).jobs[0].canStop, false, '变异体：清单没交进去');
  const idle = hostRig();
  idle.api.agentsView(NOW);
  const v2 = idle.api.agentsView(NOW);
  assert.deepEqual([v2.rows, v2.jobs, v2.ticking], [[], [], false], '什么都没有：不起钟');
  idle.HG.dyn = { agentsRpl: [{ type: 'Explore', desc: '回放的', done: true, doneAt: 3 }] };
  const v3 = idle.api.agentsView(NOW);
  assert.deepEqual([v3.rows.map((r) => [r.tid, r.rpl, r.st]), v3.ticking], [[['rpl1', true, 'ok']], false], '回放档的条目：宿主在这里给它发号（幂等）');
  idle.api.agentsView(NOW);
  assert.equal(idle.HG.dyn.agentsRpl[0].rid, 'rpl1');
  assert.deepEqual([idle.HG.agents, idle.HG.rplSeq], [{}, 1]);
  // 对照：没有在跑的也记时——每秒白重算一遍
  const bad = hostRig({ src: mutant(HOST_BODY, "ticking: rows.some((r) => r.st === 'run') || jobs.some((j) => j.t0 > 0)", 'ticking: true') });
  assert.equal(bad.api.agentsView(NOW).ticking, true, '变异体：空面板也每秒一拍');
});

// ====================================================================== 接线（读源码钉住）

test('接线：宿主在会话页建好后绑销毁信号并登记重建；切到任务管理 tab 先取一次数；顶栏入口与胶囊都走 taskOpen；回合结束那一拍从 fx.js 的 setBusy 落地处来', () => {
  const MAIN = flat('js/harness/main.js');
  assert.match(MAIN, /import \{ taskMount, taskOpen, taskPull \} from '\.\/taskpanel\.js';/);
  assert.match(MAIN, /taskMount\(\);/, '会话页建好之后挂上');
  assert.match(MAIN, /if \(tid === _SUB_TEAM\) taskPull\(\);\n  _subActivate\(tid\);/, '切到任务管理：先取数再激活');
  assert.ok(MAIN.includes('teamPanel: () => taskOpen(),'), '顶栏「任务管理」钮的入口');
  assert.ok(MAIN.includes('} else taskOpen();'), '胶囊：没开或在别的 tab 时走 taskOpen');
  assert.match(MAIN, /if \(_HG\.subOpen && _sub\.active === _SUB_TEAM\) \{/, '胶囊：任务管理激活中再点才收');
  const SESS = flat('js/harness/fx.js');
  assert.ok(SESS.includes('taskTurnEnd();'), '回合结束（忙闲落定）那一拍拉一次待办');
  const HOST_TOP = HOST.split('\n').slice(0, HOST.indexOf('const _T = {')).join('\n');
  assert.doesNotMatch(HOST_TOP + HOST_BODY, /\bwindow\.\w+\s*=|window\[['"]/, '宿主不往 window 上挂导出');
});

test('生命周期：面板的秒表走 core/timers.js 的 interval、卸载即停，分屏收着 / 页面藏着时不走；三个模块里没有原生定时器与一帧回调、不往 window 上挂东西', () => {
  for (const [rel, src] of [['pane.jsx', PANE_JSX], ['pane.js', PANE_JS], ['model.js', MODEL_SRC], ['taskpanel.js', HOST]]) {
    assert.equal((src.match(/\bsetInterval\s*\(/g) || []).length, 0, rel + '：原生 setInterval 零');
    assert.equal((src.match(/\brequestAnimationFrame\s*\(/g) || []).length, 0, rel + '：原生 requestAnimationFrame 零');
    assert.doesNotMatch(src, /\bwindow\.\w+\s*=|window\[['"]|_g\(['"]/, rel + '：模块导出不上 window');
    assert.doesNotMatch(src, /^\s*await\b/m, rel + '：顶层不 await');
  }
  assert.match(PANE_JSX, /import \{ interval \} from '\.\.\/\.\.\/core\/timers\.js';/);
  const eff = cut(PANE_JSX, 'useEffect(() => {\n    if (!active || !ticking || !subOpen) return undefined;', '}, [active, ticking, subOpen]);');
  assert.ok(eff.includes('const id = interval(() => { if (typeof document === \'undefined\' || !document.hidden) setNow(Date.now()); }, 1000);'), '有在跑的才每秒一拍；页面藏着不走');
  assert.ok(eff.includes('return () => clearInterval(id);'), '卸载 / 条件不再成立时停');
  assert.ok(PANE_JSX.includes('useEffect(() => { if (active && subOpen) setNow(Date.now()); }, [active, subOpen]);'), '重新展开补一拍');
  assert.match(HOST, /_T\.req = guard\(_hgConn \? tabSignal\(_hgConn\) : undefined\);/, '取数凭据绑会话页的销毁信号');
  assert.match(HOST, /import \{ guard \} from '\.\.\/core\/guard\.js';\nimport \{ poller \} from '\.\.\/core\/poll\.js';\nimport \{ tabSignal \} from '\.\.\/core\/tabs\.js';/);
});

test('删除面：旧团队机制、动态页、目录页退役后前端零残留（有意沿用的几个名字除外）', () => {
  const root = path.join(projectRoot, 'web');
  const files = [];
  (function walk(dir) {
    for (const n of fs.readdirSync(dir).sort()) {
      const p = path.join(dir, n);
      if (fs.statSync(p).isDirectory()) { if (!['vendor', 'node_modules'].includes(n)) walk(p); continue; }
      if (/\.(jsx?|css|html)$/.test(n)) files.push(p);
    }
  })(root);
  assert.ok(files.length > 150, '扫到的前端文件不对：' + files.length);
  const srcs = files.map((p) => [path.relative(root, p).replace(/\\/g, '/'), fs.readFileSync(p, 'utf8')]);
  const GONE = ['teamcard', 'teamdirect', 'teamroster', 'roster-model', 'teampane', 'teampanel.js', 'TeamCard', 'RosterEditor', 'teamPaint',
    'teamMount', 'teamOpen', 'teamToggle', 'teamBack', 'teamOf(', 'teamGo', 'mayDirect', 'sendDirect', '_hgDirectAsking', 'sendRefusedByTeam',
    'TEAM_MEMBER_NO_SEND', 'HG_TEAM', 'teamBtn', 'teamMember', 'memberTag', 'teamTabs', 'teamPick', 'hg-mtab', 'hg-member-', 'hg-mention-post',
    'hg-mention-group', 'teamNoteLine', 'team-note', 'peer_notify', 'team_direct', 'team_reply', 'fl-tcard', 'fl-tcgo',
    '_SUB_DYN', '_SUB_DIR', '__dyn__', '__dir__', '_subDynOpen', '_subDirOpen', '_subDynEnsure', '_subDirEnsure', '_hgDynOn', '_hgDirOn',
    '_paneShown', 'hgDynJump', 'hg-proc-pulse', '[data-fl-flash]', 'subpane/model', 'subpane/dyn', 'subpane/dir', '_hgJumpRow',
    'todoRowAt', 'todosOf', 'turnResult(', 'actOf', 'actState', 'statView', 'dirRows', 'dirRowView', 'shellsView', 'todosView', 'actsView',
    'turnsView', 'filesView', '_stopLocalAt', '_stopLocalSid', '_hgTurnEnd', '负责人', '团队成员'];
  const hits = [];
  for (const [rel, text] of srcs) for (const g of GONE) if (text.includes(g)) hits.push(rel + ' × ' + g);
  assert.deepEqual(hits, [], '删除面的残留');
  for (const f of ['js/harness/flow/teamcard.js', 'js/harness/teamdirect.js', 'js/harness/teamroster.js', 'js/harness/roster-model.js',
    'js/harness/teampanel.js', 'js/harness/pop/roster.js', 'js/harness/subpane/model.js', 'js/harness/subpane/dyn.js', 'js/harness/subpane/dir.js',
    'js/harness/teampane/pane.js']) {
    assert.equal(fs.existsSync(path.join(root, f)), false, f + ' 还在');
    assert.equal(fs.existsSync(path.join(root, f.replace(/\.js$/, '.jsx'))), false, f + ' 的源还在');
  }
  // 有意沿用的：伪 tab 的档位键、顶栏入口钮的探针名、宿主入口名、胶囊的类名
  assert.equal(srcs.find(([rel]) => rel === 'js/harness/subpane.js')[1].split("const _SUB_TEAM = '__team__';").length - 1, 1);
  assert.ok(srcs.find(([rel]) => rel === 'js/harness/composer/topbar.jsx')[1].includes('data-hg-team-panel'));
  // 对照：把一个退役的名字塞回任意一个前端文件——这条断言必须报
  const dirty = srcs.concat([['js/harness/x.js', 'const teamGo = 1;']]);
  const probe = (list) => list.some(([, text]) => text.includes('teamGo'));
  assert.deepEqual([probe(srcs), probe(dirty)], [false, true], '查法认得出残留');
});

test('待办轮询：面板挂上就起 core/poll.js 的 poller（2 秒一拍、不在激活页或页面藏着不拍）；关闭 / 销毁即停', () => {
  let started = null, stopped = 0;
  const fakePoller = (fn, opts) => { started = { fn, opts }; return { stop() { stopped++; }, poke() {} }; };
  const r = hostRig({ poller: fakePoller });
  r.api.taskMount();
  assert.ok(started, 'taskMount 起了 poller');
  assert.equal(started.opts.ms, 2000, '2 秒一拍');
  assert.equal(started.opts.immediate, false, '面板自己已经拉过一次，第一拍等一个间隔');
  assert.ok(typeof started.opts.visible === 'function', '可见性判断给到');
  started.fn(() => true);
  assert.deepEqual(r.fx.queue.map((q) => q.url), [TODO_URL], '每拍调 _todoTick：发 todo_list 请求');
  // 可见性：面板不在或没激活都不拍
  r.api._T.sc = null;
  assert.equal(started.opts.visible(), false, '面板没挂上：不拍');
  r.api._T.sc = { isConnected: true };
  r.sub.active = null;
  assert.equal(started.opts.visible(), false, '没激活任务管理：不拍');
  r.sub.active = '__team__';
  assert.equal(started.opts.visible(), true, '面板在场且激活：拍');
  // 收尾即停
  r.api._destroy();
  assert.equal(stopped, 1, '销毁时 poller 停掉');
  assert.equal(r.api._T.poll, null);
});
