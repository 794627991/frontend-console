// 回合中插话的前端：插话行在会话流里怎么归位、怎么画（三态、折叠、只读）；输入卡底栏那颗「回车：插话 / 排队」
// 与 ⋯ 菜单里的同一项；回合在跑时 send() 的回车分支（纯文本默认插话）；sessions.js 的 steerPush / stopWork / setSteerMode。
// 流的部分用 helpers/flow-rig.mjs（投影行 → 展示单元 → 渲染成 HTML 串）；底栏照 composer.test.mjs 的做法渲染组件、
// 照 react-rig 真点；send 与 sessions.js 的三个函数把源码切出来在假的上下文里跑（照 gaps-failure-handling 的 chatRig）。
// 每条带变异对照：改坏一处产物源码再加载，对应断言必须红。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { flowRig, mutantOf, watchErrors } from './helpers/flow-rig.mjs';
import { cut, fakeFetch, mutant, run, tick } from './helpers/async-rig.mjs';
import { reactRig } from './helpers/react-rig.mjs';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const rig = await flowRig();
const { world, draw, turnHtml, items } = rig;
const T0 = 1790000000000;
let rid = 0;
const R = (turnId, kind, at, f) => Object.assign({ rowId: ++rid, turnId, kind, at, atSeq: rid }, f);
const head = (state) => R('t', 'turn_header', T0, { state, origin: 'userInput', startedAt: Date.now(),
  endedAt: state === 'running' ? undefined : T0 + 9000 });
const ask = (txt) => R('t', 'user_input', T0 + 10, { text: txt, files: [], images: 0 });
const think = (id, txt) => R('t', 'reasoning', T0 + 1000 + id * 100, { text: txt, streaming: false });
const tool = (id, status) => R('t', 'tool_call', T0 + 1000 + id * 100, { tool: 'Bash', status, input: { command: 'npm test' },
  startedAt: T0 + 1000 + id * 100, endedAt: status === 'running' ? undefined : T0 + 1090 + id * 100, tid: 'call_' + id });
const steer = (id, state, txt) => R('t', 'steer_input', T0 + 500 + id * 100, { state, steerId: 'queue_c' + id, text: txt, mid: '' });
const RUNNING = { busy: true, curTurn: 't' };
/** 把 svg 与图标槽去掉：断言只看结构与文字。 */
const strip = (html) => html.replace(/<i><svg[\s\S]*?<\/svg><\/i>/g, '').replace(/<svg[\s\S]*?<\/svg>/g, '');
const types = (w) => w.units()[0].items.map((x) => x.type);

// ---- 会话流：插话行怎么归位 ----

test('插话行留在它发出的位置上单独成行：前后的过程各成一段，它不进过程段', async (t) => {
  watchErrors(t);
  const w = world([head('running'), ask('看看'), think(1, '先想想'), steer(2, 'queued', '别动那个文件'),
    think(3, '再想想'), tool(4, 'running')], RUNNING);
  const u = w.units()[0];
  const it = u.items.find((x) => x.type === 'steer');
  assert.ok(it, '有插话条目：' + types(w).join(','));
  assert.equal(it.solo, true);
  assert.equal(it.row.steerId, 'queue_c2');
  assert.equal(u.items.indexOf(it), 1, '排在第一条思考之后、后面的过程之前');
  assert.deepEqual(u.items[2].rows.map((r) => r.kind), ['reasoning', 'tool_call'], '插话之后的过程另成一段');
  assert.ok(!u.items.some((x) => x.type === 'work' && x.rows.some((r) => r.kind === 'steer_input')), '过程段里没有插话行');
  // 对照：去掉 solo，插话就被折进后面的过程段
  const bad = await mutantOf('harness/flow/model.js',
    "flow.push({ type: 'steer', key: 'r' + row.rowId, row, solo: true });", "flow.push({ type: 'steer', key: 'r' + row.rowId, row });");
  const rows = [head('running'), ask('看看'), think(1, '先想想'), steer(2, 'queued', '别动那个文件'),
    think(3, '再想想'), tool(4, 'running')];
  const NOW = T0 + 3600e3;
  const good = (await web('harness/flow/model.js')).buildUnits(rows, RUNNING, NOW);
  assert.ok(good[0].items.some((x) => x.type === 'steer'));
  // solo 是必需的：去掉它，折叠那一步把插话当成过程条目去数它的行，当场就炸
  assert.throws(() => bad.buildUnits(rows, RUNNING, NOW), /rows is not iterable/, '对照自己失效了');
});

test('三态：头行上的词与半句说明各不相同，类名跟状态走；整条没有操作栏、没有按钮（只读、不设撤回）', async (t) => {
  watchErrors(t);
  const cases = [
    ['queued', '插话', '等下一次调模型时带上'],
    ['drained', '已插入', ''],
    ['dropped', '没插入', '这一回合停了'],
  ];
  for (const [state, word, tail] of cases) {
    const row = steer(2, state, '别动那个文件');
    const w = world([head('running'), ask('看看'), think(1, '先想想'), row], RUNNING);
    const html = strip(turnHtml(w));
    const at = html.indexOf('<div class="fl-row fl-steer ');
    assert.ok(at >= 0, state + '：画出来了');
    const card = html.slice(at, html.indexOf('</div></div>', at) + '</div></div>'.length);
    assert.ok(card.startsWith('<div class="fl-row fl-steer ' + state + '" data-row="r' + row.rowId + '" data-fl-steer="' + state + '">'), card.slice(0, 120));
    assert.ok(card.includes('<span class="fl-steer-word">' + word + '</span>'), state + '：头行的词');
    assert.equal(card.includes('<span class="fl-steer-tail">' + tail + '</span>'), !!tail, state + '：半句说明');
    assert.ok(card.includes('<div class="fl-steer-body">别动那个文件</div>'), state + '：原文');
    assert.ok(!card.includes('fl-acts') && !card.includes('<button'), state + '：只读，没有操作栏、没有按钮');
    assert.ok(html.indexOf('fl-steer') > html.indexOf('先想想'), state + '：条目排在它前面的过程之后');
  }
  // 对照：把「已插入」改回「插话」，三态就分不出来
  const b = await mutantOf('harness/flow/items.js', 'const STEER_WORD = { queued: "插话", drained: "已插入", dropped: "没插入" };',
    'const STEER_WORD = { queued: "插话", drained: "插话", dropped: "没插入" };');
  const w = world([head('running'), ask('看看'), steer(2, 'drained', '别动那个文件')], RUNNING);
  assert.ok(!strip(draw(w.ctx, b.SteerRow, { row: steer(9, 'drained', '别动那个文件') })).includes('已插入'), '对照自己失效了');
});

test('超长插话先折叠，点「展开全文」才看全；短的不折叠', async (t) => {
  watchErrors(t);
  const long = '很长的一句'.repeat(70);
  const w = world([head('running'), ask('看看'), steer(2, 'queued', long)], RUNNING);
  const html = strip(turnHtml(w));
  assert.ok(html.includes('<div class="fl-row fl-steer queued longfold"'), '超长的带折叠类');
  assert.ok(html.includes('<button type="button" class="fl-fold" data-fl-fold="1">展开全文 ▾</button>'));
  const short = strip(turnHtml(world([head('running'), ask('看看'), steer(2, 'queued', '短的一句')], RUNNING)));
  assert.ok(!short.includes('longfold') && !short.includes('fl-fold'), '短的不折叠');
  // 真点：视图记忆里的折叠翻过来，重画就是「收起」与 open
  const rr = await reactRig();
  const { bits } = rig;
  try {
    bits.FlowCtx._currentValue = { ...w.ctx, hooks: { press() {} } };     // 台架的 useContext 读的就是这一格
    const row = w.units()[0].items.find((x) => x.type === 'steer').row;
    const page = rr.mount(items.SteerRow, { row });
    assert.ok(page.words().includes('展开全文 ▾'));
    await page.fire(() => page.click(page.one('data-fl-fold', '1')));
    assert.ok(page.words().includes('收起 ▴'), '点开之后按钮换成收起');
    assert.equal(w.vm.mem.fold.has(row.rowId), true, '展开记在视图记忆里');
  } finally { rr.dispose(); bits.FlowCtx._currentValue = null; }
});

test('插话行不是回合的开口、不进导轨：回合的开口还是那条用户消息', (t) => {
  watchErrors(t);
  const w = world([head('running'), ask('看看'), steer(2, 'queued', '别动那个文件')], RUNNING);
  const u = w.units()[0];
  assert.equal(u.user.kind, 'user_input');
  assert.equal(u.user.text, '看看');
  assert.equal(u.said, true, '插话算这一回合说了话');
});

test('带不上回合号的插话行也照画：没有回合可并的那一段不吞它', async (t) => {
  watchErrors(t);
  const stray = Object.assign(steer(9, 'dropped', '没人认的一条'), { turnId: '' });
  const w = world([stray], RUNNING);
  const u = w.units()[0];
  assert.equal(u.loose, true, '对照自己有效：没有回合可并，进了散行那一段');
  const html = strip(turnHtml(w));
  assert.ok(html.includes('data-fl-steer="dropped"') && html.includes('没人认的一条') && html.includes('没插入'), html);
  // 对照：这一段改回只画通用标记行，这一行就整个不见
  const bad = await mutantOf('harness/flow/items.js',
    'row.kind === "steer_input" ? /* @__PURE__ */ jsx(SteerRow, { row }, row.rowId) : ', '');
  assert.ok(!strip(draw(w.ctx, bad.Loose, { unit: u })).includes('data-fl-steer'), '对照自己失效了');
});

test('行种类表里登记了插话行（与后端 v4proto.py 同一份名单）', () => {
  // v4proto.js 是双环境模块（无 import/export，挂 window.V4P），与 flow-sub 的做法一样读源码
  const kinds = /var ROW_KINDS = \[([^\]]*)\]/.exec(read('harness/v4proto.js'));
  assert.ok(kinds, '找得到行种类表');
  assert.ok(kinds[1].includes("'steer_input'"));
});

// ---- 输入卡底栏：「回车：插话 / 排队」----

const { _HG, _UI } = await web('harness/base.js');
const { Foot, MoreMenu, SteerChip } = await web('harness/composer/foot.js');
const { createElement } = await import('react');
const render = await serverRenderer();
const HOME = { title: '新会话', hdrCwd: '', busy: false, alive: false, ctxRing: null, compactBase: 90,
  perm: 'auto', thinkLv: null, model: null, models: null, mcpOn: null, narrow: 0,
  cwd: null, atts: [], quote: null, sessions: [], queues: {}, sid: null, sideKw: '', focusSub: null, steerMode: 'steer' };
const ON = () => ({ send: () => {}, att: () => {}, snip: () => {}, pop: () => {}, ringEl: () => {}, beforeMore: () => {},
  moreItem: () => {}, projPop: () => {}, attRemove: () => {}, attPreview: () => {}, quoteClear: () => {}, steerToggle: () => {} });
const footHtml = (state) => {
  _UI.set(HOME);
  for (const k of Object.keys(state)) _HG[k] = state[k];
  return render(createElement(Foot, { store: _UI, on: ON() }));
};
const CHIP = /<button class="hg-chip" data-hg-steermode="(steer|queue)"[^>]*>([^<]*)<\/button>/;

test('回合不在跑时底栏没有这颗；在跑时有，写在发送键之前，文字跟着当前的选择走', () => {
  assert.ok(!CHIP.test(footHtml({})), '闲时不画');
  const on = footHtml({ busy: true });
  const m = CHIP.exec(on);
  assert.ok(m, '忙时有');
  assert.equal(m[1], 'steer');
  assert.equal(m[2], '回车：插话');
  assert.ok(on.indexOf('data-hg-steermode') < on.indexOf('data-hg-send'), '排在发送键之前');
  assert.ok(on.includes('title="现在按回车是插话：交给这一回合，它下一次调模型时带上。点了改成排队"'));
  const q = CHIP.exec(footHtml({ busy: true, steerMode: 'queue' }));
  assert.equal(q[1], 'queue');
  assert.equal(q[2], '回车：排队');
  assert.ok(footHtml({ busy: true, steerMode: 'queue' }).includes('title="现在按回车是排队：这一回合结束后再发。点了改成插话"'));
  assert.ok(/data-hg-steermode="steer" disabled=""/.test(footHtml({ busy: true, focusSub: { key: 'a' } })), '焦点在子代理详情（只读）时禁用');
  // 对照：忙时也不画
  const FOOT = read('harness/composer/foot.js');
  const bad = FOOT.replace('if (!busy) return null;', 'if (busy) return null;');
  assert.notEqual(bad, FOOT);
  return loadSource(bad, 'harness/composer/foot.js').then((m2) => {
    _UI.set(HOME); _HG.busy = true;
    assert.ok(!render(createElement(m2.SteerChip, { store: _UI, onToggle: () => {} })).includes('data-hg-steermode'), '对照自己失效了');
  });
});

test('⋯ 菜单：回合在跑时多一项「回车：插话 / 排队」，带着当前的选法；不在跑时、输入卡只读时没有', () => {
  const menu = (state) => render(createElement(MoreMenu, Object.assign({ onPick: () => {} }, state)));
  const base = { perm: 'auto', thinkLv: null, model: null, models: null };
  assert.ok(!menu(base).includes('data-hg-more-item="steer"'), '不在跑时没有');
  assert.ok(menu({ ...base, busy: true, steer: true }).includes('<span data-hg-more-steerval>插话</span>'));
  assert.ok(menu({ ...base, busy: true, steer: false }).includes('<span data-hg-more-steerval>排队</span>'));
  // 只读（焦点在子代理详情）：发不了，这一项不画
  assert.ok(!menu({ ...base, busy: true, steer: true, off: true }).includes('data-hg-more-item="steer"'), '只读时没有');
});

test('真点：底栏那颗点了调宿主的 steerToggle；只读时不调', async () => {
  const rr = await reactRig();
  try {
    const calls = [];
    const on = { steerToggle: () => calls.push('toggle') };
    _UI.set(HOME); _HG.busy = true;
    const page = rr.mount(SteerChip, { store: _UI, onToggle: on.steerToggle });
    assert.equal(page.one('data-hg-steermode', 'steer').props.onClick, on.steerToggle, '点了就是宿主那一个');
    await page.fire(() => page.click(page.one('data-hg-steermode', 'steer')));
    assert.deepEqual(calls, ['toggle']);
    _UI.set({ steerMode: 'queue' });
    page.paint();
    assert.equal(page.one('data-hg-steermode', 'queue').props.children, '回车：排队', '选法变了文字跟着变');
    _UI.set({ focusSub: { key: 'a' } });
    page.paint();
    const off = page.one('data-hg-steermode', 'queue');
    assert.equal(off.props.disabled, true);
    assert.equal(off.props.onClick, undefined, '只读时没有点击');
  } finally { rr.dispose(); _UI.set(HOME); }
});

test('宿主：steerToggle 互换选法并记进界面状态，只读时不切；⋯ 菜单先问直接做的那三项、其余带着锚点交弹层表，附件 / 截图两项照旧直接做', () => {
  const MAIN = read('harness/main.js');
  assert.ok(MAIN.includes('    steerToggle,'), '底栏那颗的入口就是它');
  assert.ok(MAIN.includes('setSteerMode, showWelcome } from \'./sessions.js\';'), '从 sessions.js 引进来');
  // 两个模块级小函数切出来真跑：点了谁、带了什么
  const fns = cut(MAIN, 'function steerToggle() {', '\n}\n') + '\n' + cut(MAIN, 'function directMoreItem(kind) {', '\n}\n');
  const calls = [];
  let focusSub = null, mode = 'steer', snip = 0;
  const api = run(fns, {
    _UI: { get: () => ({ focusSub, steerMode: mode }) },
    setSteerMode: (v) => calls.push(['setSteerMode', v]),
    nodes: { file: { click: () => calls.push(['att']) } },
    harnessSnipStart: () => { snip++; calls.push(['snip']); },
  }, 'return { steerToggle, directMoreItem };');
  assert.equal(api.directMoreItem('steer'), true);
  assert.deepEqual(calls, [['setSteerMode', 'queue']], '插话 ↔ 排队互换：现在是插话，切过去是排队');
  mode = 'queue';
  api.steerToggle();
  assert.deepEqual(calls[1], ['setSteerMode', 'steer'], '再切回来');
  assert.equal(api.directMoreItem('att'), true);
  assert.equal(api.directMoreItem('snip'), true);
  assert.deepEqual(calls.slice(2), [['att'], ['snip']]);
  assert.equal(api.directMoreItem('think'), false, '别的项交弹层表');
  assert.equal(api.directMoreItem('perm'), false);
  focusSub = { key: 'a' };                              // 焦点在子代理详情（只读）：三项都不动主会话
  const before = calls.length;
  assert.equal(api.directMoreItem('steer'), true);
  assert.equal(api.directMoreItem('att'), true);
  assert.equal(api.directMoreItem('snip'), true);
  assert.equal(calls.length, before);
  assert.equal(snip, 1);
  // ⋯ 菜单的分派真跑：页面上交给输入卡的那一项（pageOn.moreItem）连着上面两个函数，弹层表是一张桩
  const m = MAIN.match(/moreItem: (\(kind, anchor\) => \{[^\n]*\}),\r?\n/);
  assert.ok(m, 'pageOn 上的 moreItem 找得到');
  const popOpens = { think: (a) => calls.push(['pop', 'think', a]), perm: (a) => calls.push(['pop', 'perm', a]) };
  const moreItem = run('const moreItem = ' + m[1] + ';', { directMoreItem: api.directMoreItem, popOpens }, 'return moreItem;');
  focusSub = null; mode = 'steer';
  const n = calls.length;
  moreItem('steer', '锚');
  assert.deepEqual(calls.slice(n), [['setSteerMode', 'queue']], '「回车」那一项走 steerToggle，不碰弹层表');
  moreItem('att', '锚');
  moreItem('snip', '锚');
  assert.deepEqual(calls.slice(n + 1), [['att'], ['snip']], '附件 / 截图直接做');
  moreItem('think', '锚');
  moreItem('perm', '锚');
  assert.deepEqual(calls.slice(n + 3), [['pop', 'think', '锚'], ['pop', 'perm', '锚']], '别的项带着锚点交弹层表');
  moreItem('model', '锚');                              // 弹层表里没有的：什么都不做、不抛
});

// ---- 回合在跑时 send() 的回车分支 ----

const CHAT = read('harness/chatctl.js');
function busyRig(text, o) {
  o = o || {};
  const input = { value: text, style: {}, scrollHeight: 60 };
  const hg = { sid: 's1', busy: true, attsBy: {}, quote: null, atts: (o.atts || []).slice(), steerMode: o.steerMode };
  const queued = [], steered = [];
  const fns = cut(CHAT, '  async function send() {', '\n  }\n');
  run(fns, {
    _HG: hg, _UI: { get: () => ({}) }, nodes: { input },
    attsUploading: () => false, attsUploaded: () => Promise.resolve(),
    renderOverlay() {}, quoteHead: () => '', setQuote() {},
    HG_SLASH: [], HG_SLASH_DEAD: [], execSlash() {},
    clearAtts: () => { hg.atts = []; },
    steerPush: (sid, t) => { steered.push([sid, t]); }, queuePush: (item) => { queued.push(item); },
  }, 'return send;')();
  return { input, hg, queued, steered };
}

test('回合在跑时按回车：纯文本默认插话（不动队列）；选了排队、带了附件、是斜杠命令的照旧排队', async () => {
  const a = busyRig('别动那个文件');
  await tick();
  assert.deepEqual(a.steered, [['s1', '别动那个文件']]);
  assert.deepEqual(a.queued, []);
  assert.equal(a.input.value, '', '输入框清掉');
  const b = busyRig('别动那个文件', { steerMode: 'queue' });
  await tick();
  assert.deepEqual(b.steered, []);
  assert.deepEqual(b.queued.map((x) => x.text), ['别动那个文件']);
  const img = { name: 'a.png', path: 'D:/up/a.png', size: 1, isImg: true };
  const c = busyRig('看图', { atts: [img] });
  await tick();
  assert.deepEqual(c.steered, [], '带附件不能插话');
  assert.deepEqual(c.queued.map((x) => [x.text, x.images]), [['看图', ['D:/up/a.png']]]);
  const d = busyRig('/compact');
  await tick();
  assert.deepEqual(d.steered, [], '斜杠命令不走插话');
  assert.deepEqual(d.queued.map((x) => x.text), ['/compact']);
  // 对照：忙时分支里插话的判定拿掉，纯文本也去排队
  const bad = CHAT.replace("const steer = _HG.steerMode !== 'queue' && !images.length && !files.length && !text.startsWith('/');",
    'const steer = false;');
  assert.notEqual(bad, CHAT);
  const src2 = cut(bad, '  async function send() {', '\n  }\n');
  const steered = [];
  run(src2, { _HG: { sid: 's1', busy: true, attsBy: {}, quote: null, atts: [] }, _UI: { get: () => ({}) },
    nodes: { input: { value: 'x', style: {} } }, attsUploading: () => false, attsUploaded: () => Promise.resolve(),
    renderOverlay() {}, quoteHead: () => '', setQuote() {}, HG_SLASH: [], HG_SLASH_DEAD: [], execSlash() {},
    clearAtts() {}, steerPush: (s, tx) => steered.push(tx), queuePush() {} }, 'return send;')();
  await tick();
  assert.deepEqual(steered, [], '对照自己失效了：插话判定拿掉后不发插话');
});

// ---- sessions.js：steerPush / setSteerMode ----

const SESS = read('harness/sessions.js');

function sessRig(reply) {
  const banners = [], posts = [], writes = [];
  const input = { value: '', dispatchEvent() {} };
  const hg = { sid: 's1' };
  const apiPost = async (url, body, opt) => { posts.push([url, body, opt]); return reply(); };
  const fns = cut(SESS, '  function steerPush(sid, text) {', '\n  }\n') + '\n'
    + cut(SESS, '  function setSteerMode(mode) {', '\n  }\n');
  const api = run(fns, {
    _UI: { set: (p) => writes.push(p) }, _HG: hg, nodes: { input }, apiPost, showBanner: (...a) => banners.push(a),
  }, 'return { steerPush, setSteerMode };');
  return { ...api, banners, posts, writes, input, hg };
}

test('steerPush：发给 /api/harness/steer；基座收下不说什么，回落排队把原因用横幅说一声，没发出去把原文放回输入框', async () => {
  const ok = sessRig(() => ({ ok: true, j: { ok: true, err: null, how: 'steer' } }));
  ok.steerPush('s1', '别动那个文件');
  await tick();
  assert.deepEqual(ok.posts, [['/api/harness/steer', { sid: 's1', text: '别动那个文件' }, { label: '插话失败' }]]);
  assert.deepEqual(ok.banners, []);
  assert.equal(ok.input.value, '', '收下了：输入框不动');
  const fell = sessRig(() => ({ ok: true, j: { ok: true, err: '这一回合不可插话，已改为排队', how: 'queue' } }));
  fell.steerPush('s1', '插一句');
  await tick();
  assert.deepEqual(fell.banners, [['这一回合不可插话，已改为排队', 3600]]);
  const dead = sessRig(() => ({ ok: false, j: null }));
  dead.steerPush('s1', '插一句');
  await tick();
  assert.equal(dead.input.value, '插一句', '没发出去：原文放回');
  const busyHands = sessRig(() => ({ ok: false, j: null }));
  busyHands.input.value = '正在打的下一句';
  busyHands.steerPush('s1', '插一句');
  await tick();
  assert.equal(busyHands.input.value, '正在打的下一句', '输入框里有字就不盖');
  const switched = sessRig(() => ({ ok: false, j: null }));
  switched.steerPush('s1', '插一句');
  switched.hg.sid = 's2';
  await tick();
  assert.equal(switched.input.value, '', '这会儿已经切到别的会话：不放回');
});

test('stopWork：发给 /api/harness/work_stop，带会话号、种类与键；停成了拉一次注册表，过两秒、六秒各补拉一次（基座把「停下了」记进目录可能比应答晚；面板那一行的收场与停止键的消失都跟着这些拉取），只对当初点停止的那个会话发；基座说「已经停了」的后端按成功回并在 note 里带一句，这里说给用户；失败由 apiPost 统一弹、不拉', async () => {
  const banners = [], posts = [], syncs = [], timers = [];
  const SIG = { aborted: false };
  const hg = { sid: 's1' };
  let reply = { ok: true, j: { ok: true, err: null } };
  const stopWork = (src = SESS) => run(cut(src, '  function stopWork(sid, kind, id) {', '\n  }\n'), {
    apiPost: async (url, body, opt) => { posts.push([url, body, opt]); return reply; },
    showBanner: (...a) => banners.push(a),
    _hgRegSync: (sid) => { syncs.push(sid); },
    timeout: (fn, ms, signal) => { timers.push({ fn, ms, signal }); },
    STOP_RESYNC_MS: [2000, 6000], _sessSignal: SIG, _HG: hg,
  }, 'return stopWork;');
  const res = await stopWork()('s1', 'subagent', 'a1');
  assert.equal(res, reply, '应答原样交给调用方');
  assert.deepEqual(posts, [['/api/harness/work_stop', { sid: 's1', kind: 'subagent', id: 'a1' }, { label: '停止失败' }]]);
  assert.deepEqual(banners, [], '停成了不说什么（行由基座的目录与终态事件画）');
  assert.deepEqual(syncs, ['s1'], '停成了：先拉一次注册表');
  assert.deepEqual(timers.map((t) => t.ms), [2000, 6000], '再挂两拍补拉');
  assert.ok(timers.every((t) => t.signal === SIG), '补拉挂在会话页的销毁信号上：页面关了就取消');
  for (const t of timers) t.fn();
  assert.deepEqual(syncs, ['s1', 's1', 's1'], '到点的两拍各拉一次（拉取自己认当前会话）');
  reply = { ok: true, j: { ok: true, err: null, note: '它已经停了' } };
  timers.length = 0;
  await stopWork()('s1', 'bash', '');
  assert.deepEqual(posts[1][1], { sid: 's1', kind: 'bash', id: '' }, '没有键给空串');
  assert.deepEqual(banners, [['它已经停了', 2600]], '已经停了：说一声');
  assert.deepEqual(syncs, ['s1', 's1', 's1', 's1'], '已经停了也拉：那一行等目录收场');
  assert.equal(timers.length, 2, '已经停了也补拉');
  reply = { ok: false, j: { ok: false, err: '基座没应答（timeout）' } };
  timers.length = 0;
  await stopWork()('s1', 'bash', 'call_b');
  assert.deepEqual(banners, [['它已经停了', 2600]], '失败不在这里再弹（apiPost 弹过了）');
  assert.deepEqual(syncs.slice(-1), ['s1'], '失败不拉');
  assert.equal(timers.length, 0, '失败不挂补拉');
  // 切走了不发：注册表同步是「后取号的作废先取号的」，对着旧会话号发一次会把用户刚切过去的新会话
  // 在途的那一次作废掉、且没有重试（新会话的后台子代理就没有停止键）
  reply = { ok: true, j: { ok: true, err: null } };
  timers.length = 0;
  let n = syncs.length;
  hg.sid = 's2';
  await stopWork()('s1', 'subagent', 'a9');
  for (const t of timers) t.fn();
  assert.equal(syncs.length, n, '应答回来时已经切走：紧跟的那一次与两拍补拉都不发');
  hg.sid = 's1';
  timers.length = 0;
  await stopWork()('s1', 'subagent', 'a10');
  assert.equal(syncs.length, n + 1, '没切走：紧跟的那一次照发');
  hg.sid = 's2';
  for (const t of timers) t.fn();
  assert.equal(syncs.length, n + 1, '两拍到点时已经切走：不发');
  // 对照：不补拉——紧跟的那一次拉到「在跑」就没人再纠
  reply = { ok: true, j: { ok: true, err: null } };
  hg.sid = 's1';
  timers.length = 0;
  const noResync = await stopWork(mutant(SESS, '      for (const ms of STOP_RESYNC_MS) timeout(sync, ms, _sessSignal);\n', ''))('s1', 'subagent', 'a2');
  assert.deepEqual([noResync.ok, timers.length], [true, 0], '变异体没改坏：不补拉时一拍都没挂');
  // 对照：不看会话就发
  timers.length = 0;
  n = syncs.length;
  const noGuard = await stopWork(mutant(SESS, 'const sync = () => { if (_HG.sid === sid) _hgRegSync(sid); };', 'const sync = () => { _hgRegSync(sid); };'))('s1', 'subagent', 'a11');
  hg.sid = 's2';
  for (const t of timers) t.fn();
  assert.deepEqual([noGuard.ok, syncs.length > n], [true, true], '变异体没改坏：切走了照发');
  assert.match(SESS, /const STOP_RESYNC_MS = \[2000, 6000\];/, '两拍的间隔写死在源码里（用例的夹具值与它一致）');
});

test('setSteerMode：只认 steer / queue 两个值，写界面状态并记进 localStorage；输入框的占位跟着重算，且重算在写状态之后', () => {
  const writes = [];
  const ls = new Map();
  /** 重算占位那一刻读到的选法（受管字段：界面状态写进去它才变）。 */
  let cur = 'steer';
  const seen = [];
  const FN = cut(SESS, '  function setSteerMode(mode) {', '\n  }\n');
  const rig = (src) => run(src, { _UI: { set: (p) => { writes.push(p); if (p.steerMode) cur = p.steerMode; } },
    localStorage: { setItem: (k, v) => ls.set(k, v) }, _hgInputState: () => { seen.push(cur); } }, 'return { setSteerMode };');
  const api = rig(FN);
  const setSteerMode = api.setSteerMode;
  assert.equal(typeof setSteerMode, 'function', '切出来的函数要能调：' + JSON.stringify(FN.slice(0, 80)));
  setSteerMode('queue');
  assert.deepEqual(writes, [{ steerMode: 'queue' }]);
  assert.equal(ls.get('hg-steer-mode'), 'queue');
  assert.equal(seen[0], 'queue', '重算时读到的是新选法');
  setSteerMode('anything');
  assert.deepEqual(writes[1], { steerMode: 'steer' }, '别的值一律当插话');
  assert.equal(ls.get('hg-steer-mode'), 'steer');
  assert.equal(seen[1], 'steer', '每切一次重算一回，读到的都是刚写进去的');
  // 对照：重算挪到写状态之前——读到的还是旧选法，占位停在上一档
  const ORDER = "    _UI.set({ steerMode: v });\n    try { localStorage.setItem('hg-steer-mode', v); } catch (_) {}\n    _hgInputState();";
  cur = 'steer'; seen.length = 0;
  rig(mutant(FN, ORDER,
    "    _hgInputState();\n    _UI.set({ steerMode: v });\n    try { localStorage.setItem('hg-steer-mode', v); } catch (_) {}")).setSteerMode('queue');
  assert.equal(seen[0], 'steer', '变异体没改坏：先重算后写状态，读到的是旧的');
});
