// 提问卡：模型问用户要选择时浮在输入卡上方的那张，React 画、状态进仓库。
// 分四层测，每条带变异对照（改坏的那一份用 loadSource 现加载，不落盘、不改真实文件，对照必须真的红）：
//   · ask/model.js 的纯函数：草稿怎么变（togglePick/turnPage/setExtra）、什么时候算答满（answeredCount/askReady/
//     hintText）、提交的作答怎么拼（buildAnswer）、定稿回显（doneView）——直接加载逐个钉
//   · ask/host.js 的状态流转：卡与草稿住在界面状态仓库（base.js 的 _UI 的 askCards/askDrafts）里，建卡/定稿/
//     收走/切会话/删会话/提交全是仓库读写——真模块配真仓库跑。core/util.js 顶层就碰 document，加载 host.js
//     之前先给它换替身（只留 showBanner 的调用记录）；贴底判定（state.js 的 isNearBottom）与回底（scrollbtm.js
//     的 toBottom）喂假的会话流；提交的 fetch 换成 async-rig 的 fakeFetch；收起的 240 毫秒定时器用 node:test
//     的 mock.timers 假定时器驱动（确定性，不等真 240 毫秒）
//   · 组件画法：ask/card.jsx 的 AskDock/AskCard/AskQuestion（测转译产物 card.js）对着样本渲染成 HTML 串
//     （helpers/react-server.mjs，量「把一份数据画成 HTML」这一件）；组合输入的回车从 .jsx 源里切出
//     onKeyDown 真跑；收起的两步是挂载后才跑的布局效果，渲染器够不着——钉源码并说明
//   · 接线：两拍进仓库（v4paint.js）、五处收场（v4main/chatctl/sessions）、旧画法退场（ask-md.js、main.js）——钉源码
// 只依赖 Node 内置模块，不写盘、不联网（fetch 是替身）、不碰界面。
import test, { mock } from 'node:test';
import assert from 'node:assert/strict';
import { loadSource, stubWeb, web } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

// core/util.js 顶层就碰 document（挂全局通知栈、监听 visibilitychange）：必须在加载 ask/host.js 之前换替身，
// 只留 host.js 用到的 showBanner（调用记进 globalThis.__banners）
stubWeb('core/util.js',
  'export function showBanner(msg, ms, isErr) { (globalThis.__banners = globalThis.__banners || []).push([msg, ms, !!isErr]); }\n');

const M = await web('harness/ask/model.js');
const H = await web('harness/ask/host.js');
const { _UI, _HG } = await web('harness/base.js');
const { set__hgFlow } = await web('harness/domrefs.js');
const { createElement } = await import('react');
const render = await serverRenderer();
const { createStore } = await web('core/store.js');
const CARD = await web('harness/ask/card.js');

const MODEL_SRC = readWeb('harness/ask/model.js').replace(/\r\n/g, '\n');
const HOST_SRC = readWeb('harness/ask/host.js').replace(/\r\n/g, '\n');
const CARD_JSX = readWeb('harness/ask/card.jsx').replace(/\r\n/g, '\n');
const CARD_JS = readWeb('harness/ask/card.js').replace(/\r\n/g, '\n');
const V4PAINT = readWeb('harness/v4paint.js').replace(/\r\n/g, '\n');
const V4MAIN = readWeb('harness/v4main.js').replace(/\r\n/g, '\n');
const CHATCTL = readWeb('harness/chatctl.js').replace(/\r\n/g, '\n');
const SESSIONS = readWeb('harness/sessions.js').replace(/\r\n/g, '\n');
const ASKMD = readWeb('harness/ask-md.js').replace(/\r\n/g, '\n');
const MAIN = readWeb('harness/main.js').replace(/\r\n/g, '\n');

/** 改坏 model.js 一处再加载（变异对照用）；没命中就说明对照自己失效了。 */
const badModel = async (from, to) =>
  loadSource(mutant(MODEL_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/ask/model.js');
/** 改坏 host.js 一处再加载：相对 import 照原位解析，替身与真模块共享同一个 _UI 仓库。 */
const badHost = async (from, to) =>
  loadSource(mutant(HOST_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/ask/host.js');
/** 改坏转译产物 card.js 一处再加载（组件画法的对照）。 */
const badCard = async (from, to) =>
  loadSource(mutant(CARD_JS, from, to) + '\n// ' + Math.random() + '\n', 'harness/ask/card.js');

// ---- 样本 ----
const Q1 = { header: '选一个', question: '怎么处理?', multiSelect: false, options: ['方案A', { label: '方案B', description: '保守做法' }] };
const Q2 = { question: '要不要补充?', multiSelect: true, options: ['要', '不要'] };
const ASK = { req_id: 'r1', questions: [Q1, Q2] };
const cardOf = (reqId, over) => Object.assign(
  { reqId, seq: 1, questions: [Q1], done: false, submitting: false, leaving: false, answer: null, sent: null }, over);

// ---- host.js 的脚手架：复位仓库、假的会话流（贴底判定与回底都记下来） ----
const BTM = { calls: [] };     // 会话流替身与回底记录：_HG.v4Cur 指到它
function rig() {
  _UI.set({ sid: 'sA', askCards: [], askDrafts: {} });
  BTM.calls = [];
  _HG.stickBtm = true;
  _HG.v4Cur = { render: { toBottom: () => BTM.calls.push('toBottom') } };
  set__hgFlow({ scrollHeight: 1000, scrollTop: 900, clientHeight: 200 });   // 贴着底（离底 -100 < 120）
  return BTM;
}
const leftBottom = () => set__hgFlow({ scrollHeight: 1000, scrollTop: 0, clientHeight: 200 });   // 翻上去看历史
const cards = () => _UI.get().askCards;
const drafts = () => _UI.get().askDrafts;
/** 把全局 fetch 换成可控的假请求（结束前还原）。 */
function withFetch(t) {
  const rigF = fakeFetch();
  const real = globalThis.fetch;
  globalThis.fetch = rigF.fetch;
  t.after(() => { globalThis.fetch = real; });
  return rigF;
}

// ---- ask/model.js：草稿怎么变 ----

test('togglePick：单选换成这一条、多选切换那一条；一律换新的，原草稿与别的题不动', async () => {
  const d0 = { sel: { 0: ['方案A'], 1: ['要'] }, page: 1, extra: { 1: '手写' } };
  const d1 = M.togglePick(d0, 0, '方案B', false);
  assert.deepEqual(d1, { sel: { 0: ['方案B'], 1: ['要'] }, page: 1, extra: { 1: '手写' } }, '单选：整条换掉');
  assert.deepEqual(M.togglePick(d1, 1, '不要', true).sel[1], ['要', '不要'], '多选：追加');
  assert.deepEqual(M.togglePick(d1, 1, '不要', true).sel[1] !== undefined && M.togglePick(M.togglePick(d1, 1, '不要', true), 1, '不要', true).sel[1], ['要'], '多选：再点一次摘掉');
  assert.deepEqual(M.togglePick(null, 0, '方案A', true), { sel: { 0: ['方案A'] }, page: 0, extra: {} }, '没草稿：从空白起');
  const before = JSON.stringify(d0);
  M.togglePick(d0, 0, '方案B', false);
  assert.equal(JSON.stringify(d0), before, '原草稿没被就地改');
  // 对照：单选也走多选的切换——已选的不会被换掉
  const bad = await badModel('if (!multi) {', 'if (false) {');
  assert.deepEqual(bad.togglePick(d0, 0, '方案B', false).sel[0], ['方案A', '方案B'], '变异体：单选变成追加');
});

test('turnPage：翻页夹在第一题到最后一题之间', async () => {
  assert.deepEqual([M.turnPage({ page: 1 }, 1, 3).page, M.turnPage({ page: 1 }, -1, 3).page, M.turnPage({ page: 1 }, 0, 3).page], [2, 0, 1]);
  assert.equal(M.turnPage({ page: 2 }, 1, 3).page, 2, '最后一题再往后：不动');
  assert.equal(M.turnPage({ page: 0 }, -5, 3).page, 0, '第一题再往前：不动');
  assert.equal(M.turnPage(null, 1, 4).page, 1, '没草稿：从第一题往后翻');
  // 对照：下界没夹住
  const bad = await badModel(
    '{ page: Math.max(0, Math.min(pages - 1, p0 + (delta || 0))) }',
    '{ page: Math.min(pages - 1, p0 + (delta || 0)) }');
  assert.equal(bad.turnPage({ page: 0 }, -5, 3).page, -5, '变异体：翻过头成了负数');
});

test('answeredCount / askReady：选了选项或自由输入有内容都算答了；没答满不许提交（用户定调「选项不够时要能自己打字」）', async () => {
  const qs = [Q1, Q2];
  assert.deepEqual([M.answeredCount(qs, M.EMPTY_DRAFT), M.askReady(qs, M.EMPTY_DRAFT)], [0, false]);
  const half = M.setExtra(M.EMPTY_DRAFT, 0, '就按默认来');
  assert.deepEqual([M.answeredCount(qs, half), M.askReady(qs, half)], [1, false], '只打字也算答了第一题');
  const full = M.togglePick(half, 1, '要', true);
  assert.deepEqual([M.answeredCount(qs, full), M.askReady(qs, full)], [2, true]);
  // 对照：只认选项、不认自由输入
  const bad = await badModel(
    'if ((((draft && draft.sel) || {})[qi] || []).length || trimmed(draft, qi)) ok++;',
    'if ((((draft && draft.sel) || {})[qi] || []).length) ok++;');
  assert.equal(bad.answeredCount(qs, half), 0, '变异体：只打字的题不算');
});

test('hintText：多题没答满报进度（别的题在后面翻页里）；答满或者只有一题回到引导语', async () => {
  const qs = [Q1, Q2];
  assert.equal(M.hintText(qs, M.EMPTY_DRAFT), '已答 0/2 题');
  assert.equal(M.hintText(qs, M.setExtra(M.EMPTY_DRAFT, 0, 'x')), '已答 1/2 题');
  assert.equal(M.hintText(qs, M.togglePick(M.setExtra(M.EMPTY_DRAFT, 0, 'x'), 1, '要', true)), '点击选择，可自由输入');
  assert.equal(M.hintText([Q1], M.EMPTY_DRAFT), '点击选择，可自由输入', '只有一题：不报进度');
  // 对照：单题没答也报进度
  const bad = await badModel('return need > 1 && ok < need ?', 'return ok < need ?');
  assert.equal(bad.hintText([Q1], M.EMPTY_DRAFT), '已答 0/1 题', '变异体：单题也报进度');
});

test('buildAnswer：题面是键、选项用「, 」连、自由输入接成「补充：…」、没答的题不出现', async () => {
  const qs = [Q1, Q2, { question: '第三题?' }];
  const d = M.togglePick(M.setExtra(M.togglePick(M.EMPTY_DRAFT, 0, '方案A', false), 1, '手动输入'), 1, '要', true);
  const built = M.buildAnswer(qs, d, false);
  assert.deepEqual(built.answer, { '怎么处理?': '方案A', '要不要补充?': '要, 补充：手动输入' });
  assert.deepEqual(built.extras, { 1: '手动输入' }, '自由输入的存档单独记（定稿回显用）');
  assert.equal(built.ign, false);
  assert.ok(!('第三题?' in built.answer), '没答的题不出现');
  const multi = M.togglePick(M.togglePick(M.EMPTY_DRAFT, 0, '方案A', true), 0, '方案B', true);
  assert.deepEqual(M.buildAnswer([{ question: '多选', options: ['方案A', '方案B'] }], multi, false).answer,
    { '多选': '方案A, 方案B' }, '多选的两条用「, 」连');
  // 对照：分隔符丢了
  const bad = await badModel("join(', ');", "join(',');");
  assert.equal(bad.buildAnswer([{ question: '多选', options: ['方案A', '方案B'] }], multi, false).answer['多选'],
    '方案A,方案B', '变异体：分隔符成了半角逗号');
});

test('buildAnswer：忽略时每题都写「（用户已忽略此提问）」，草稿里答了什么都不看（用户令，对齐 ZCode）', async () => {
  const qs = [Q1, Q2];
  const d = M.togglePick(M.EMPTY_DRAFT, 0, '方案A', false);
  const built = M.buildAnswer(qs, d, true);
  assert.deepEqual(built.answer, { '怎么处理?': '（用户已忽略此提问）', '要不要补充?': '（用户已忽略此提问）' });
  assert.deepEqual(built.extras, {});
  assert.equal(built.ign, true);
  // 对照：忽略文案变了
  const bad = await badModel("if (ignore) { answer[key] = '（用户已忽略此提问）'; return; }",
    "if (ignore) { answer[key] = ''; return; }");
  assert.equal(bad.buildAnswer(qs, d, true).answer['怎么处理?'], '', '变异体：忽略的题成了空串');
});

// ---- ask/model.js：定稿回显 ----

test('doneView：作答以答完那一帧带的为准（可能是别的窗口答的），帧里没有退回本窗提交那份', async () => {
  const qs = [Q1];
  const withFrame = cardOf('r1', { done: true, answer: { '怎么处理?': '方案B' }, sent: { answer: { '怎么处理?': '方案A' }, extras: {} } });
  assert.deepEqual(M.doneView(qs, withFrame), [{ chosen: ['方案B'], extra: '' }]);
  const fromSent = cardOf('r1', { done: true, answer: null, sent: { answer: { '怎么处理?': '方案A' }, extras: {} } });
  assert.deepEqual(M.doneView(qs, fromSent), [{ chosen: ['方案A'], extra: '' }]);
  // 对照：不认帧、只认提交那份
  const bad = await badModel('const ans = Object.keys(frame).length ? frame : sent;', 'const ans = sent;');
  assert.deepEqual(bad.doneView(qs, withFrame), [{ chosen: ['方案A'], extra: '' }], '变异体：别的窗口答的没显示');
});

test('doneView：选项按「, 」拆开认、剩下的解析成「补充：…」；提交存档的 extras 优先；忽略的什么都不亮', async () => {
  const qs = [Q2];
  const card = cardOf('r1', { done: true, answer: { '要不要补充?': '要, 不要, 补充：顺手补一下' } });
  assert.deepEqual(M.doneView(qs, card), [{ chosen: ['要', '不要'], extra: '顺手补一下' }]);
  const withExtras = Object.assign({}, card, { sent: { answer: card.answer, extras: { 0: '存档里的补充' } } });
  assert.equal(M.doneView(qs, withExtras)[0].extra, '存档里的补充', '有存档不再从串里解析');
  const ignored = cardOf('r1', { done: true, answer: { '要不要补充?': '（用户已忽略此提问）' } });
  assert.deepEqual(M.doneView(qs, ignored), [{ chosen: [], extra: '' }], '忽略的作答对不上选项、也解析不出补充');
  // 对照：补充说明不再从作答串里解析
  const bad = await badModel('      const m = raw.match(/(?:^|, )补充：(.*)$/);\n      if (m) extra = m[1];', '');
  assert.deepEqual(bad.doneView(qs, card), [{ chosen: ['要', '不要'], extra: '' }], '变异体：补充说明丢了');
});

test('optionTexts：字符串与 {label, description} 两种选项都认', async () => {
  assert.deepEqual(M.optionTexts('直接跑'), { label: '直接跑', desc: '' });
  assert.deepEqual(M.optionTexts({ label: '先审', description: '看完再动' }), { label: '先审', desc: '看完再动' });
  // 对照：说明丢了
  const bad = await badModel('return { label: optLabel(o), desc: optDesc(o) }; }',
    'return { label: optLabel(o), desc: \'\' }; }');
  assert.equal(bad.optionTexts({ label: '先审', description: '看完再动' }).desc, '', '变异体：说明没了');
});

// ---- ask/host.js：状态流转（仓库复位后真模块跑） ----

test('askLand：提问帧来了建卡并回一次底；同一帧重放不动在场的卡；答完的那张删掉重建；题面空不建', async () => {
  const b = rig();
  assert.equal(H.askLand(ASK), true);
  assert.deepEqual(cards().map((c) => c.reqId), ['r1']);
  const seq1 = cards()[0].seq;
  assert.deepEqual([cards()[0].done, cards()[0].submitting, cards()[0].leaving, cards()[0].answer, cards()[0].sent],
    [false, false, false, null, null], '新卡的形状');
  assert.deepEqual(cards()[0].questions, ASK.questions);
  assert.deepEqual(b.calls, ['toBottom'], '建完回一次底（会话流还跟着底部走才滚）');
  assert.equal(H.askLand(ASK), false, '同一帧重放（重订阅会再送一遍）：不动');
  assert.equal(cards().length, 1);
  assert.equal(cards()[0].seq, seq1, '卡的序号没变：组件实例沿用，半选不丢');
  H.askFinish({ req_id: 'r1', answer: {} });
  assert.equal(H.askLand(ASK), true, '答完了的那张（正在收起）：删掉重建');
  assert.deepEqual(cards().map((c) => [c.reqId, c.done]), [['r1', false]]);
  assert.equal(cards()[0].seq, seq1 + 1, '新卡新序号：上一张正在收起的状态不带过来');
  assert.equal(H.askLand({ req_id: 'r9', questions: [] }), false, '题面空：不建');
  assert.equal(H.askLand({ req_id: 'r9' }), false, 'questions 缺：不建');
  assert.deepEqual(cards().map((c) => c.reqId), ['r1'], '顺手把答完的旧卡清了，别的卡不受牵连');
  assert.equal(H.askLand({ questions: [Q1] }), false, '连 req_id 都没有：不建');
  // 对照：重放守卫没了——重放把在场的卡换掉重建
  const bad = await badHost('if (cur.some((c) => c.reqId === it.req_id && !c.done)) return false;', 'if (false) return false;');
  _UI.set({ askCards: [] });
  bad.askLand(ASK);
  const firstSeq = _UI.get().askCards[0].seq;
  bad.askLand(ASK);
  assert.equal(_UI.get().askCards[0].seq, firstSeq + 1, '变异体：重放把在场的卡换掉重建');
});

test('askFinish：定稿并排 240 毫秒的收起；已经定稿的不动；到点摘卡、丢草稿，贴底的用户跟到底', async (t) => {
  // 收起的 240 毫秒用 node:test 的假定时器驱动：确定性，不真等
  mock.timers.enable({ apis: ['setTimeout'] });
  t.after(() => mock.reset());
  const b = rig();
  H.askLand(ASK);
  H.askPick('r1', 0, '方案A');
  assert.deepEqual(drafts(), { sA: { r1: { sel: { 0: ['方案A'] }, page: 0, extra: {} } } });
  assert.equal(H.askFinish({ req_id: 'r1', answer: { '怎么处理?': '方案A' } }), true);
  assert.deepEqual([cards()[0].done, cards()[0].submitting, cards()[0].answer],
    [true, false, { '怎么处理?': '方案A' }], '定稿：答完那一帧带的作答落卡');
  assert.equal(H.askFinish({ req_id: 'r1', answer: { 'x': 'y' } }), false, '同一帧重放：已经定稿的不动');
  assert.deepEqual(cards()[0].answer, { '怎么处理?': '方案A' });
  leftBottom();                                // 用户翻上去了
  mock.timers.tick(240);
  assert.deepEqual(cards(), [], '到点：卡摘掉');
  assert.deepEqual(drafts(), {}, '草稿一并丢');
  // 回底记录里是字符串：直接比整份（建卡那一次）——别拿 x[1] 之类的取法去过滤，那样恒得空数组、断言恒真
  assert.deepEqual(b.calls, ['toBottom'], '没贴底：收起不抢滚动条（回底只有建卡那一次）');
  rig();
  H.askLand(ASK);
  H.askPick('r1', 1, '要');
  H.askFinish({ req_id: 'r1', answer: {} });
  mock.timers.tick(240);
  assert.equal(b.calls.length, 2, '贴底的用户：到点再跟一次底');
  // 对照：收起时长被改大——到点没摘
  const slow = await badHost('const LEAVE_MS = 240;', 'const LEAVE_MS = 240000;');
  rig();
  slow.askLand(ASK);
  slow.askFinish({ req_id: 'r1', answer: {} });
  mock.timers.tick(240);
  assert.equal(_UI.get().askCards.length, 1, '变异体：卡还在');
  // 对照：收起时不看贴不贴底——翻着历史的用户也被拽到底
  const yank = await badHost('if (isNearBottom()) toBottom(true);', 'toBottom(true);');
  rig();
  yank.askLand(ASK);
  yank.askFinish({ req_id: 'r1', answer: {} });
  leftBottom();
  mock.timers.tick(240);
  assert.deepEqual(b.calls, ['toBottom', 'toBottom'], '变异体：没贴底也回了一次底');
});

test('askSweep：没答完的标成收走、被收走的不再收新草稿，到点摘掉；答完的不重复收走', async (t) => {
  mock.timers.enable({ apis: ['setTimeout'] });
  t.after(() => mock.reset());
  rig();
  H.askLand({ req_id: 'r1', questions: [Q1] });
  H.askLand({ req_id: 'r2', questions: [Q2] });
  H.askPick('r2', 0, '要');
  H.askSweep();
  const by = Object.fromEntries(cards().map((c) => [c.reqId, c]));
  assert.deepEqual([by.r1.leaving, by.r2.leaving], [true, true], '没答完的两张都标成收走');
  H.askPick('r2', 1, '不要');
  assert.deepEqual(drafts().sA.r2, { sel: { 0: ['要'] }, page: 0, extra: {} }, '被收走的卡不收新草稿，答过的还留着');
  mock.timers.tick(240);
  assert.deepEqual(cards(), [], '到点摘掉');
  assert.deepEqual(drafts(), {}, '草稿一并丢');
  // 对照：答完的那张也会被标走（它有自己那条收起链，重复标会把「✓ 已提交」闪没）
  const bad = await badHost('_cards().filter((c) => !c.done && !c.leaving)', '_cards().filter((c) => !c.leaving)');
  rig();
  bad.askLand({ req_id: 'r1', questions: [Q1] });
  bad.askFinish({ req_id: 'r1', answer: {} });
  bad.askSweep();
  assert.equal(_UI.get().askCards[0].leaving, true, '变异体：答完的也被标成收走');
});

test('切会话清卡不清草稿；切回来按会话与请求号接上；删会话整桶回收', async () => {
  rig();
  H.askLand(ASK);
  H.askPick('r1', 0, '方案A');
  H.askPage('r1', 1);
  assert.equal(drafts().sA.r1.page, 1);
  H.askClear();
  assert.deepEqual(cards(), [], '切会话：当前会话的卡整个收走（dock 是单件，别的会话的卡不许悬在这里）');
  assert.deepEqual(drafts().sA.r1, { sel: { 0: ['方案A'] }, page: 1, extra: {} }, '草稿留着');
  _UI.set({ sid: 'sB' });
  H.askLand({ req_id: 'r2', questions: [Q2] });
  H.askPick('r2', 0, '要');
  assert.deepEqual(Object.keys(drafts()), ['sA', 'sB'], '两个会话各一桶，互不相干');
  _UI.set({ sid: 'sA' });
  assert.equal(H.askLand(ASK), true, '切回来：投影帧重建同一次提问的卡（请求号不变）');
  assert.deepEqual([H.askDraftOf('sA', 'r1').page, H.askDraftOf('sA', 'r1').sel],
    [1, { 0: ['方案A'] }], '翻页与半选接上');
  H.askDropSession('sB');
  assert.deepEqual(Object.keys(drafts()), ['sA'], '删会话：整桶回收');
  H.askDropSession('不存在的');
  assert.deepEqual(Object.keys(drafts()), ['sA'], '删不存在的会话：不抛、不动别人');
  // 对照：切会话连草稿一起清（要钉的行为：草稿跨切会话保留）
  const bad = await badHost('if (_cards().length) _UI.set({ askCards: [] });',
    'if (_cards().length) _UI.set({ askCards: [], askDrafts: {} });');
  rig();
  bad.askLand(ASK);
  bad.askPick('r1', 0, '方案A');
  bad.askClear();
  assert.deepEqual(_UI.get().askDrafts, {}, '变异体：切会话把草稿也丢了');
});

test('askPick / askPage / askExtra：只对当前会话、在场的卡生效', async () => {
  rig();
  H.askLand(ASK);
  H.askPick('r1', 0, '方案A');
  H.askPage('r1', 1);
  H.askExtra('r1', 1, '手写');
  assert.deepEqual(drafts().sA.r1, { sel: { 0: ['方案A'] }, page: 1, extra: { 1: '手写' } });
  H.askPick('r9', 0, 'x');
  assert.equal(drafts().sA.r9, undefined, '不在场的请求号：不写');
  H.askFinish({ req_id: 'r1', answer: {} });
  H.askExtra('r1', 0, '晚了');
  assert.deepEqual(drafts().sA.r1.extra, { 1: '手写' }, '定稿的卡：不收新的自由输入（只有先前那份）');
  _UI.set({ sid: 'sB', askCards: [], askDrafts: _UI.get().askDrafts });
  H.askPick('r1', 1, '要');
  assert.deepEqual(drafts().sA.r1.extra, { 1: '手写' }, '切到别的会话（卡已清空）：对旧请求号的操作谁都不写');
  // 对照：守卫只认「卡不在场」——定稿的卡也能写
  const bad = await badHost('if (!card || card.done || card.leaving) return;', 'if (!card) return;');
  rig();
  bad.askLand(ASK);
  bad.askFinish({ req_id: 'r1', answer: {} });
  bad.askPick('r1', 0, '方案A');
  assert.deepEqual(_UI.get().askDrafts.sA.r1.sel, { 0: ['方案A'] }, '变异体：定稿的卡也收草稿');
});

test('askSubmit：作答按草稿拼、在途锁住、成功等定稿；没答不发；忽略把每题写成忽略', async (t) => {
  rig();
  const rigF = withFetch(t);
  H.askLand(ASK);
  H.askPick('r1', 0, '方案A');
  H.askPick('r1', 1, '要');
  H.askSubmit('r1', false);
  assert.equal(rigF.queue.length, 1);
  assert.equal(rigF.queue[0].url, '/api/harness/ask/answer');
  assert.deepEqual(JSON.parse(rigF.queue[0].body),
    { sid: 'sA', req_id: 'r1', answer: { '怎么处理?': '方案A', '要不要补充?': '要' } });
  assert.deepEqual([cards()[0].submitting, cards()[0].sent.answer],
    [true, { '怎么处理?': '方案A', '要不要补充?': '要' }], '在途锁住，提交那份记进卡');
  H.askSubmit('r1', false);
  assert.equal(rigF.queue.length, 1, '在途时再点：锁住，不发第二趟');
  rigF.reply(0, { ok: true });
  assert.equal(cards()[0].submitting, true, '成功也不定稿——定稿等答完那一帧（askFinish）');
  rig();
  H.askLand({ req_id: 'r3', questions: [Q1, Q2] });
  H.askSubmit('r3', true);
  H.askSubmit('r3', true);
  assert.deepEqual(JSON.parse(rigF.queue[1].body).answer,
    { '怎么处理?': '（用户已忽略此提问）', '要不要补充?': '（用户已忽略此提问）' }, '忽略也是提交，同样在途');
  assert.equal(rigF.queue.length, 2, '忽略的第二趟也被锁住');
  rigF.reply(1, { ok: true });
  rig();
  H.askLand({ req_id: 'r4', questions: [Q1, Q2] });
  H.askSubmit('r4', false);
  assert.equal(rigF.queue.length, 2, '没答任何题：连请求都不发');
  // 对照：在途锁没了——第二趟照发
  const bad = await badHost('if (!card || card.done || card.leaving || card.submitting) return;',
    'if (!card || card.done || card.leaving) return;');
  rig();
  bad.askLand(ASK);
  bad.askPick('r1', 0, '方案A');
  bad.askPick('r1', 1, '要');
  bad.askSubmit('r1', false);
  bad.askSubmit('r1', false);
  assert.equal(rigF.queue.length, 4, '变异体：在途时又发了一趟');
});

test('askSubmit：后端说不 ok 时放开按钮并发提示；网络失败静默放开', async (t) => {
  rig();
  const rigF = withFetch(t);
  H.askLand({ req_id: 'r1', questions: [Q1] });
  H.askPick('r1', 0, '方案A');
  H.askSubmit('r1', false);
  await rigF.reply(0, { ok: false, err: '会话不在了' });
  assert.deepEqual([cards()[0].submitting, cards()[0].sent], [false, null], '放开，提交那份也清掉');
  assert.deepEqual((globalThis.__banners || []).pop(), ['提交失败：会话不在了', 3000, true], '提示由这里发');
  H.askSubmit('r1', false);
  await rigF.fail(1, new Error('boom'));
  assert.deepEqual([cards()[0].submitting, cards()[0].sent], [false, null], '网络失败：静默放开');
  assert.deepEqual(globalThis.__banners || [], [], '网络失败不发提示（catch 只放开）');
  // 对照：失败不放开——按钮永远转圈
  const bad = await badHost('.catch(giveUp);', '.catch(() => {});');
  rig();
  bad.askLand({ req_id: 'r1', questions: [Q1] });
  bad.askPick('r1', 0, '方案A');
  bad.askSubmit('r1', false);
  await rigF.fail(2, new Error('boom'));
  assert.equal(_UI.get().askCards[0].submitting, true, '变异体：失败后按钮还锁着');
});

test('收起途中同一帧又来一次：done 卡删掉重建，新卡与草稿都留着', async (t) => {
  mock.timers.enable({ apis: ['setTimeout'] });
  t.after(() => mock.reset());
  rig();
  H.askLand(ASK);
  H.askPick('r1', 0, '方案A');
  H.askFinish({ req_id: 'r1', answer: {} });   // 定稿，240 毫秒后摘
  assert.equal(H.askLand(ASK), true, '收起途中同一帧又来：旧卡删掉、新卡建');
  assert.deepEqual(cards().map((c) => [c.reqId, c.done]), [['r1', false]]);
  mock.timers.tick(240);
  assert.deepEqual(cards().map((c) => c.reqId), ['r1'], '新卡留着');
  assert.deepEqual(drafts().sA.r1.sel, { 0: ['方案A'] }, '草稿留着（新卡正要用）');
  // 对照一：摘卡不挑状态——新卡一起摘
  const bad = await badHost('const gone = (c) => c.reqId === reqId && (c.done || c.leaving);',
    'const gone = (c) => c.reqId === reqId;');
  rig();
  bad.askLand(ASK);
  bad.askFinish({ req_id: 'r1', answer: {} });
  bad.askLand(ASK);
  mock.timers.tick(240);
  assert.deepEqual(_UI.get().askCards, [], '变异体：新卡也被摘');
  // 对照二：草稿不认「还有活卡」——一并丢
  const bad2 = await badHost('if (!cur.some((c) => c.reqId === reqId && !c.done && !c.leaving)) _dropDraft(sid, reqId);',
    'if (true) _dropDraft(sid, reqId);');
  rig();
  bad2.askLand(ASK);
  bad2.askPick('r1', 0, '方案A');
  bad2.askFinish({ req_id: 'r1', answer: {} });
  bad2.askLand(ASK);
  mock.timers.tick(240);
  assert.deepEqual(_UI.get().askDrafts, {}, '变异体：新卡的草稿也被丢');
});

// ---- 组件（ask/card.jsx 的转译产物 card.js，对着样本渲染成 HTML 串） ----

const onStub = { askPick() {}, askPage() {}, askExtra() {}, askSubmit() {} };
const drawDockOn = (mod, cardsList, sid, ds) =>
  render(createElement(mod.AskDock, { store: createStore({ askCards: cardsList, sid, askDrafts: ds }), on: onStub }));
const drawDock = (cardsList, sid, ds) => drawDockOn(CARD, cardsList, sid, ds);

test('AskDock：类名与数据位都在；多题只有当前页带 cur；翻页器、页码、选项、自由输入都在；没卡什么都不画', async () => {
  const ds = { sA: { r1: { sel: { 0: ['方案A'] }, page: 1, extra: { 1: '手写' } } } };
  const html = drawDock([cardOf('r1', { questions: [Q1, Q2] })], 'sA', ds);
  assert.ok(html.startsWith('<div class="hg-ask-dock" data-hg-askdock="true">'), '停靠处外壳');
  assert.match(html, /<div class="h-ask h-ask-dock" data-hg-ask="r1" data-hg-page="1">/, '卡与当前页号');
  assert.equal((html.match(/class="h-ask-q h-ask-page/g) || []).length, 2, '多题：每道题都是一页');
  assert.equal((html.match(/h-ask-page cur/g) || []).length, 1, '只有当前页带 cur');
  assert.match(html, /<button type="button" class="h-ask-pgv" data-hg-pg="-1" title="上一题">/, '第 2 页：上一题可用');
  assert.match(html, /<button type="button" class="h-ask-pgv" data-hg-pg="1" title="下一题" disabled="">/, '下一题禁用');
  assert.match(html, /<span class="h-ask-pgn">2\/2<\/span>/);
  assert.match(html, /data-hg-ask-opt="0" data-hg-ask-label="方案A" data-hg-ask-multi="">/, '单选的题不带 multi 标记');
  assert.match(html, /data-hg-ask-opt="1" data-hg-ask-label="要" data-hg-ask-multi="1"/, '多选的题带 multi');
  assert.match(html, /<button type="button" class="h-ask-opt on" data-hg-ask-opt="0"/, '草稿里选中的亮着');
  assert.match(html, /<input class="h-ask-x" type="search" data-hg-askx="1"[^>]*value="手写"/, '自由输入接上草稿');
  const one = drawDock([cardOf('r2')], 'sA', {});
  assert.ok(!one.includes('h-ask-pgr') && !one.includes('h-ask-page'), '单题不画翻页器、不分页');
  assert.equal(drawDock([], 'sA', {}), '', '没卡：什么都不画');
  // 对照：cur 落错了页
  const bad = await badCard('(paged && qi === page ? " cur" : "")', '(paged && qi !== page ? " cur" : "")');
  assert.ok(!drawDockOn(bad, [cardOf('r1', { questions: [Q1, Q2] })], 'sA', ds).includes('h-ask-page cur" data-hg-askx="1"'),
    '变异体：cur 落在别的页');
});

test('没答满时提交钮禁用、忽略钮可点、脚上报进度；答满解锁', async () => {
  const none = drawDock([cardOf('r1', { questions: [Q1, Q2] })], 'sA', {});
  assert.match(none, /<span class="h-ask-hint">已答 0\/2 题<\/span>/);
  assert.match(none, /<button type="button" class="h-ask-ignore" data-hg-ask-send="r1">忽略<\/button>/, '忽略一直可点');
  assert.match(none, /<button type="button" class="h-ask-submit" data-hg-ask-send="r1" disabled="">提交<\/button>/);
  const full = drawDock([cardOf('r1', { questions: [Q1, Q2] })], 'sA',
    { sA: { r1: { sel: { 0: ['方案A'], 1: ['要'] }, page: 0, extra: {} } } });
  assert.match(full, /<button type="button" class="h-ask-submit" data-hg-ask-send="r1">提交<\/button>/, '答满：提交可点');
  assert.match(full, /<span class="h-ask-hint">点击选择，可自由输入<\/span>/);
  // 对照：齐备判定松了——没答满也能点
  const bad = await badCard('disabled: !ready || card.submitting', 'disabled: card.submitting');
  const badHtml = drawDockOn(bad, [cardOf('r1', { questions: [Q1, Q2] })], 'sA', {});
  assert.ok(!badHtml.includes('class="h-ask-submit" data-hg-ask-send="r1" disabled="">'), '变异体：没答满也解锁');
});

test('定稿卡：脚部「✓ 已提交」、自由输入不画、选中的亮、补充说明画成 xopt 卡；忽略的什么都不亮', async () => {
  const done = cardOf('r1', { questions: [Q1, Q2], done: true,
    answer: { '怎么处理?': '方案B', '要不要补充?': '要, 补充：顺手补一下' } });
  const html = drawDock([done], 'sA', {});
  assert.match(html, /<div class="h-ask-foot"><span class="h-ask-done">✓ 已提交<\/span><\/div>/);
  assert.ok(!html.includes('h-ask-extra'), '定稿后自由输入整块不画');
  assert.ok(!html.includes('h-ask-ignore'), '忽略钮也不画');
  assert.match(html, /<button type="button" class="h-ask-opt on" data-hg-ask-opt="0" data-hg-ask-label="方案B" data-hg-ask-multi="" disabled="">/, '选中的亮、不可点');
  assert.match(html, /class="h-ask-opt hg-ask-xopt on" title="用户的补充说明（已随作答提交）">/, '补充说明画成 xopt 卡');
  assert.match(html, /<span class="hg-ask-xbadge">补充说明<\/span>顺手补一下/);
  const ignored = cardOf('r1', { questions: [Q2], done: true,
    answer: { '要不要补充?': '（用户已忽略此提问）' } });
  const ig = drawDock([ignored], 'sA', {});
  assert.ok(!ig.includes('h-ask-opt on') && !ig.includes('hg-ask-xopt'), '忽略的：没有亮着的、也没有补充说明卡');
  // 对照：xopt 的条件松了——没有补充说明也画
  const bad = await badCard('finished && extraShown ?', 'finished ?');
  const badHtml = drawDockOn(bad, [cardOf('r2', { questions: [Q2], done: true, answer: { '要不要补充?': '要' } })], 'sA', {});
  assert.ok(badHtml.includes('hg-ask-xopt'), '变异体：没补充说明也画 xopt');
});

test('组合输入（中文选字）里的回车不提交；确认候选词之后的回车才提交', () => {
  // 按键处理从 .jsx 源里切出来真跑：act 是组件交回去的那组动作，e 是合成事件
  const fire = (ev, act, src) => {
    const arrow = cut(src, 'onKeyDown={(e) => {', '}}').slice('onKeyDown={'.length, -1);
    return run('return (' + arrow + ')(ev);', { ev, act }, '');
  };
  let sub = [];
  const pd = { n: 0 };
  const ev = (composing, key) => ({ key: key || 'Enter', nativeEvent: { isComposing: composing }, preventDefault: () => { pd.n++; } });
  const act = { ready: true, askSubmit: (ig) => sub.push(ig) };
  pd.n = 0; sub = [];
  fire(ev(true), act, CARD_JSX);
  assert.deepEqual([sub.length, pd.n], [0, 0], '组合中：不提交、也不吞键（候选词确认）');
  fire(ev(false), act, CARD_JSX);
  assert.deepEqual([sub, pd.n], [[false], 1], '组合结束的回车：提交并拦住默认行为');
  sub = [];
  fire(ev(false), Object.assign({}, act, { ready: false }), CARD_JSX);
  assert.deepEqual(sub, [], '没答满：回车不提交');
  fire(ev(false, 'a'), act, CARD_JSX);
  assert.deepEqual(sub, [], '别的键：不动');
  // 对照：isComposing 判断没了——选字回车直接提交
  const badSrc = mutant(CARD_JSX, '|| e.nativeEvent.isComposing', '');
  pd.n = 0; sub = [];
  fire(ev(true), act, badSrc);
  assert.deepEqual([sub.length, pd.n], [1, 1], '变异体：组合中的回车也提交');
  assert.ok(CARD_JS.includes('e.nativeEvent.isComposing'), '转译产物里这条判断还在');
});

test('收起两步：先量现在的高写进 max-height，再挂收起的类——两步在同一拍里做完', () => {
  // 工程里驱动 useLayoutEffect 的先例没有（组件渲染先例都是 react-dom/server，不跑布局效果；全仓库测试没有
  // react-dom/client），这两步的顺序钉在源码上：样式表里的封顶值到 0 不播动画，先量高才有过渡的起点
  const pin = (src) => {
    const le = cut(src, 'useLayoutEffect(() => {', '}, [going, closing]);');
    assert.match(le, /el\.style\.maxHeight = el\.offsetHeight \+ 'px'; void el\.offsetWidth;/, '先量高写 max-height');
    assert.ok(le.indexOf('maxHeight') < le.indexOf('setClosing(true)'), '量高在挂类之前');
    assert.ok(src.includes("closing ? ' done hg-out' : ''"), '收起的类是 done + hg-out');
  };
  pin(CARD_JSX);
  assert.ok(CARD_JS.includes('" done hg-out"'), '转译产物里也是这个类');
  // 对照：量高那步没了（直接挂类）
  let threw = false;
  try { pin(mutant(CARD_JSX, "if (el) { el.style.maxHeight = el.offsetHeight + 'px'; void el.offsetWidth; }\n    setClosing(true);",
    'setClosing(true);')); } catch (e) { threw = true; }
  assert.ok(threw, '对照：量高没了，钉子必须红');
});

// ---- 接线（源码钉） ----

test('接线：两拍进仓库（建了卡才刷列表）、五处收场走 host、旧画法退场', () => {
  // v4paint.js：ask 帧 → askLand，建了卡才刷一次会话列表（「待答」徽章立刻出现）；ask_done 帧 → askFinish 之后照刷
  const pinPaint = (src) => {
    assert.match(src, /var landed = false;\n\s*try \{ landed = askLand\(patch\.ask\); \} catch \(e\) \{\}\n\s*if \(landed\) \{ try \{ refreshSessions\(\); \} catch \(e\) \{\} \}/);
    assert.match(src, /try \{ askFinish\(patch\.ask_done\); \} catch \(e\) \{\}\n\s*try \{ refreshSessions\(\); \} catch \(e\) \{\}/);
  };
  pinPaint(V4PAINT);
  // 对照：无条件刷的变异——钉子必须红
  let threw = false;
  try { pinPaint(mutant(V4PAINT, 'if (landed) { try { refreshSessions(); } catch (e) {} }', '')); } catch (e) { threw = true; }
  assert.ok(threw, '对照：建了卡才刷的判据没了，钉子必须红');
  // 五处收场
  assert.match(V4MAIN, /turnAbort: function \(row\) \{\n\s*try \{ askSweep\(\); \} catch \(e\) \{\}/, '回合被打断：收走没答完的卡');
  assert.match(V4MAIN, /try \{ askClear\(\); \} catch \(e\) \{\}\n\s*try \{ showWelcome\(\);/, '新建会话：清卡');
  assert.match(SESSIONS, /提问卡的停靠处是单件[\s\S]*?\n\s*askClear\(\);\n\s*V4Main\.switch\(sid, keepInput\);/, 'switchTo：清卡在重建之前');
  let threw2 = false;
  try { assert.match(mutant(CHATCTL, 'try { askSweep(); } catch (_) {}   // 对齐 interrupted 分支（没答完的提问卡不空挂）', ''), /try \{ askSweep\(\); \} catch \(_\) \{\}   \/\/ 对齐 interrupted 分支/); } catch (e) { threw2 = true; }
  assert.ok(threw2, '对照：点停止的收场被拿掉时钉子必须红');
  assert.match(CHATCTL, /try \{ askSweep\(\); \} catch \(_\) \{\}   \/\/ 对齐 interrupted 分支/, '点停止的本地收尾：收走');
  assert.match(SESSIONS, /askDropSession\(sid\);     \/\/ 提问卡的草稿同上/, '删会话：草稿整桶回收');
  // 旧画法退场：ask-md.js 只剩 markdown 那一面
  for (const gone of ['askRender', 'askPage', 'askQs', 'askSel', 'askSelSet', 'askExtraText', 'askCheckDone',
    'askPick', 'askSubmit', 'askDone', '_hgAskDismiss', '_hgAskDockRestore']) {
    assert.ok(!ASKMD.includes(gone), 'ask-md.js 不再有 ' + gone);
  }
  for (const kept of ['mdBlockStarts', 'renderMd', 'mdBubble']) {
    assert.ok(ASKMD.includes(kept), 'ask-md.js 还留 ' + kept);
  }
  // 大图层的关法（用户实锤「在图片上点击没用，只有在图片旁边点击才生效」）：点层里任何地方都关、Esc 同走一个
  // close 且键盘监听随层摘；加载失败的提醒层点了不关——「文件不存在或已删除：<路径>」里的路径要能选中复制。
  // 源码钉：点层的命中范围要真浏览器量，这里没有自动化
  assert.match(ASKMD, /const escFn = \(e\) => \{ if \(e\.key === 'Escape'\) close\(\); \};\n\s*const close = \(\) => \{ ov\.remove\(\); document\.removeEventListener\('keydown', escFn\); \};\n\s*ov\.addEventListener\('click', close\);/,
    '点层里任何地方都关、Esc 同走 close');
  assert.match(ASKMD, /tip\.addEventListener\('click', \(e\) => e\.stopPropagation\(\)\);/, '加载失败的提醒层点了不关');
  // 对照：往副本里塞回一个旧函数名，「零出现」的判据必须能报出来（自检判据本身敏感）
  assert.ok(mutant(ASKMD, 'export { mdBlockStarts, renderMd };', 'export { mdBlockStarts, renderMd, askRender };').includes('askRender'),
    '对照（自检）：判据对旧名字敏感');
  // main.js：停靠处的三件套委托退场（旧委托按类名抓节点）；入口表只留组件 on 的四个动作
  assert.ok(!MAIN.includes('h-ask'), 'main.js 不再有提问卡的委托（旧类名零出现）');
  assert.match(MAIN, /askPick, askPage, askExtra, askSubmit,/, '入口表：组件 on 的四个动作');
});
