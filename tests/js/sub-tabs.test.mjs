// 右侧分屏的 tab 条：数据出口（subpane.js 的 _subTabsView / _subTabsSame / _subTabsPaint）、组件（subpane/tabs.jsx 的
// 转译产物）与会话页的两个入口（main.js 的 subTabPick / subTabClose）与接线。
//   · 数据出口从 subpane.js 源码切函数出来真跑（模块顶层碰界面，不能整模块加载）——画序、类名、图标、悬浮说明、幂等
//   · 组件经 helpers/react-server.mjs 渲染成 HTML 串；组件的点击行为把 jsx-runtime / useUi 换成桩、直接调组件手动触发
//   · 入口直接从 main.js 模块导入真跑（subTabPick / subTabClose 已搬到模块级并导出，替身记调用）
//   · 壳本体其余几条真跑：_sub.active 访问器（配真 base.js 的仓库）、_subShow 的早退与排帧信号、teampanel._paneShown 三条件
// 关键断言带变异对照。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadSource, web } from './helpers/load-web.mjs';
import { cut, mutant, readWeb } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const SUB = readWeb('harness/subpane.js').replace(/\r\n/g, '\n');
const MAIN = readWeb('harness/main.js').replace(/\r\n/g, '\n');
const FRAME = readWeb('harness/page/frame.jsx').replace(/\r\n/g, '\n');
const TAB_JSX = readWeb('harness/subpane/tabs.jsx');
const { SubTabs } = await web('harness/subpane/tabs.js');
const { ICO16 } = await web('core/icons.js');
const { createStore } = await web('core/store.js');
const BASE = await web('harness/base.js');
const TEAM = readWeb('harness/teampanel.js').replace(/\r\n/g, '\n');
const TABS_PROD = readWeb('harness/subpane/tabs.js').replace(/\r\n/g, '\n');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 从源码里切出一个两格缩进的函数（到行首「两格 + 右花括号」为止）。 */
const cutFn = (src, sig) => {
  const a = src.indexOf(sig);
  assert.ok(a >= 0, '源码里找不到 ' + sig);
  return src.slice(a, src.indexOf('\n  }\n', a) + 5);
};
/** 切模块级（顶格）的导出函数：到行首单独的右花括号为止，去掉 export。 */
const cutTop = (src, sig) => {
  const a = src.indexOf(sig);
  assert.ok(a >= 0, '源码里找不到 ' + sig);
  const b = src.indexOf('\n}\n', a);
  assert.ok(b > a, sig + ' 的结尾找不到');
  return src.slice(a, b + 3).replace('export function', 'function');
};

/** tab 条数据出口的场地：把 _subIsPseudo / _subTabsView / _subTabsSame / _subTabsPaint 从源码切出来放进 new Function 真跑。 */
function tabsRig(opt = {}) {
  const S = opt.src || SUB;
  const sub = opt.sub || { tabs: {}, order: [] };
  const HG = opt.HG || {};
  const code = [
    'let _subTabsLast = null;',
    cutFn(S, 'function _subIsPseudo(t) {'),
    cutFn(S, 'function _subTabsView() {'),
    cutFn(S, 'function _subTabsSame(a, b) {'),
    cutFn(S, 'function _subTabsPaint() {'),
    'return { view: _subTabsView, same: _subTabsSame, paint: _subTabsPaint };',
  ].join('\n');
  return new Function('_sub', '_HG', '_SUB_DIR', '_SUB_DYN', '_SUB_AIBR', '_SUB_DOCOPEN', '_SUB_TEAM', 'ICO16', code)(
    sub, HG, '__dir__', '__dyn__', '__aibr__', '__docopen__', '__team__', ICO16);
}

const FIXTURE = () => ({
  tabs: {
    __team__: { label: '任务管理', desc: '任务管理', model: '' },
    t1: { label: '读文件', desc: '读文件', run: true, model: 'm-1' },
    __dyn__: { label: '动态', desc: '会话动态', model: '' },
    __dir__: { label: '目录', desc: '子智能体目录', model: '' },
    __aibr__: { label: 'AI 浏览器', desc: 'AI 浏览器', model: '' },
    t2: { label: '审查', desc: '审查说明', replay: true, model: '' },
  },
  order: ['t2', '__team__', 't1', '__aibr__', '__dyn__', '__dir__'],
});
const AGENTS = { agents: { t1: { tokens: 1200, toolN: 3 }, t2: { tokens: 0 } } };

test('_subTabsView：伪 tab 固定序在前、真实 tab 按出现序；类名、图标、悬浮说明、✕ 提示三选一', () => {
  const v = tabsRig({ sub: FIXTURE(), HG: AGENTS }).view();
  assert.deepEqual(v.map((x) => x.tid), ['__dyn__', '__dir__', '__team__', 't2', 't1', '__aibr__'],
    '固定序：动态 → 目录 → 打开文件 → 任务管理；其余按出现序');
  const by = Object.fromEntries(v.map((x) => [x.tid, x]));
  assert.deepEqual([by.__dyn__.cls, by.__dir__.cls, by.__team__.cls, by.t1.cls, by.t2.cls, by.__aibr__.cls],
    ['hg-sub-tab dyn', 'hg-sub-tab dir', 'hg-sub-tab team', 'hg-sub-tab run', 'hg-sub-tab replay', 'hg-sub-tab aibr']);
  assert.deepEqual(v.map((x) => x.pseudo), [true, true, true, false, false, true]);
  assert.equal(by.t1.tip, '读文件\n模型：m-1\n用量：1200 tokens · 3 次工具');
  assert.equal(by.t2.tip, '审查说明\n模型：主链模型（内置/无定义文件）', '没 tokens 不出用量行');
  assert.equal(by.__dyn__.tip, '会话动态', '伪 tab 悬浮只说视图');
  assert.deepEqual([by.t1.xTip, by.__dyn__.xTip, by.t2.xTip],
    ['关闭视图（任务继续在后台跑）', '关闭（点胶囊/入口随时重开）', '关闭该 tab']);
  assert.deepEqual([by.__dyn__.ico, by.__dir__.ico, by.__aibr__.ico, by.t1.ico],
    ['◉', '☰', ICO16.globe, ''], '伪 tab 的图标；真实 tab 没图标（圆点是组件画的）');
  assert.equal(by.t2.replay, true);
  assert.equal(by.t1.replay, false);
});

test('对照（变异）数据出口两处：固定序丢了、任务管理的类后缀丢了', () => {
  const sub = FIXTURE();
  const noFixed = tabsRig({
    sub, HG: AGENTS,
    src: mutant(SUB, 'const _paint = [_SUB_DYN, _SUB_DIR, _SUB_DOCOPEN, _SUB_TEAM].filter(t => _sub.tabs[t])',
      'const _paint = [].filter(t => _sub.tabs[t])'),
  }).view();
  assert.equal(noFixed[0].tid, 't2', '变异体：固定序没了，按出现序起头');
  const noTeam = tabsRig({ sub, HG: AGENTS, src: mutant(SUB, "t === _SUB_TEAM ? ' team' : ''", "t === _SUB_TEAM ? '' : ''") }).view();
  assert.equal(noTeam.find((x) => x.tid === '__team__').cls, 'hg-sub-tab', '变异体：任务管理的类后缀没了');
});

test('_subTabsPaint：内容没变不换引用（不通知组件）；变了才整份换一份写进仓库 subTabs；清场写空数组', () => {
  const sub = { tabs: { __dyn__: { label: '动态', desc: '会话动态' } }, order: ['__dyn__'] };
  const HG = {};
  const rig = tabsRig({ sub, HG });
  rig.paint();
  assert.equal(HG.subTabs.length, 1);
  assert.equal(HG.subTabs[0].cls, 'hg-sub-tab dyn');
  const one = HG.subTabs;
  rig.paint();
  assert.equal(HG.subTabs, one, '一样：不换引用（每 2 秒的自愈 tick 不重画组件）');
  sub.tabs.__dyn__.run = true;
  rig.paint();
  assert.notEqual(HG.subTabs, one, '变了：整份换新');
  assert.equal(HG.subTabs[0].cls, 'hg-sub-tab run dyn');
  // 标签数变了（多了一个真代理）
  sub.tabs.t9 = { label: '读文件', run: false };
  sub.order.push('t9');
  rig.paint();
  assert.deepEqual(HG.subTabs.map((x) => x.tid), ['__dyn__', 't9']);
  sub.tabs = {}; sub.order = [];
  rig.paint();
  assert.deepEqual(HG.subTabs, [], '清场：空数组');
  // 对照（变异）：没变也换引用
  const H2 = {};
  const bad = tabsRig({
    sub: { tabs: { __dyn__: { label: '动态' } }, order: ['__dyn__'] }, HG: H2,
    src: mutant(SUB, 'if (_subTabsSame(_subTabsLast, next)) return;', ''),
  });
  bad.paint();
  const a = H2.subTabs;
  bad.paint();
  assert.notEqual(H2.subTabs, a, '变异体：没变也换了一份');
});

test('SubTabs 组件：一格一个 .hg-sub-tab，激活的那个看 subActive；图标、回放徽章、✕ 是 button；空快照什么都不画', () => {
  const store = createStore({
    subTabs: [
      { tid: '__dyn__', pseudo: true, label: '动态', replay: false, tip: '会话动态', cls: 'hg-sub-tab dyn', ico: '◉', xTip: '关闭（点胶囊/入口随时重开）' },
      { tid: 't1', pseudo: false, label: '读文件', replay: true, tip: '读文件', cls: 'hg-sub-tab replay', ico: '', xTip: '关闭该 tab' },
    ],
    subActive: 't1',
  });
  const html = render(createElement(SubTabs, { store, on: { subTabPick() {}, subTabClose() {} } }));
  assert.match(html, /<div class="hg-sub-tab dyn" data-hg-subtab="__dyn__" title="会话动态" role="tab" aria-selected="false">/);
  assert.match(html, /<div class="hg-sub-tab replay active" data-hg-subtab="t1" title="读文件" role="tab" aria-selected="true">/);
  assert.match(html, /<span class="hg-sub-dir-tabico">◉<\/span>/);
  assert.match(html, /<span class="hg-sub-dot"><\/span>/);
  assert.match(html, /<span class="hg-sub-rp">回放<\/span>/);
  assert.match(html, /<button type="button" class="hg-sub-x2" data-hg-subclose="t1" title="关闭该 tab">✕<\/button>/);
  const empty = render(createElement(SubTabs, { store: createStore({ subTabs: [], subActive: null }), on: {} }));
  assert.equal(empty, '', '空快照什么都不画');
});

test('接线：槽在骨架（page/frame.jsx）里画 SubTabs、main.js 的委托删了换两个入口；subpane.js 不再碰 tab 条节点', () => {
  assert.ok(FRAME.includes("import { SubTabs } from '../subpane/tabs.js';"));
  assert.ok(FRAME.includes('<div className="hg-sub-tabs" data-hg-subtabs ref={rf.tabs}><SubTabs store={store} on={on} /></div>'),
    '骨架里留着容器并画 SubTabs');
  assert.ok(!MAIN.includes('_subTabsEl.onclick'), 'tab 条的点击委托退役');
  assert.ok(!MAIN.includes('data-hg-subclose'), '委托里的分支跟着没了');
  assert.ok(MAIN.includes('subTabPick, subTabClose,'));
  assert.ok(!SUB.includes('_subTabsEl.innerHTML'), '不再往 React 管的节点里写 innerHTML');
  assert.ok(!SUB.includes('requestAnimationFrame('), 'subpane.js 里没有原生排帧');
  assert.ok(!/_subTabsEl\b/.test(SUB.replace(/set__subTabsEl/g, '')), 'subpane.js 不再碰 tab 条节点');
  assert.ok(!/from '\.\.\/(subpane|state|panel|fx|sessions)\.js'/.test(TAB_JSX), '组件不 import 会话页的模块');
});

/** main.js 的 subTabPick / subTabClose 切出来真跑。deps 的每个键是它们闭包里能直接用的名字。 */
function pickRig(src, over = {}) {
  const calls = [];
  const sub = Object.assign({ tabs: {}, order: [], manual: false }, over.sub || {});
  const code = cutTop(src, 'export function subTabClose(tid) {') + '\n' + cutTop(src, 'export function subTabPick(tid) {')
    + '\nreturn { subTabClose, subTabPick };';
  const api = new Function('_sub', '_subDrop', 'showBanner', '_subIsPseudo', '_subDocOpenTids', 'DocView', '_subActivate', code)(
    sub,
    (tid) => { calls.push(['drop', tid]); delete sub.tabs[tid]; },
    (msg, ms) => calls.push(['banner', msg, ms]),
    (t) => !!(t && (t.startsWith('__') || (sub.tabs[t] && sub.tabs[t].pseudo))),
    over.docTids || [],
    { openDocOpenTab: () => calls.push(['openDocOpenTab']) },
    (tid) => calls.push(['activate', tid]));
  return { calls, sub, ...api };
}

test('subTabPick：伪 tab 置 manual（回合终结不自动收）；文档伪 tab 由 docview 懒建；其余走 _subActivate', () => {
  const r = pickRig(MAIN);
  r.subTabPick('t1');
  r.subTabPick('__dyn__');
  assert.deepEqual(r.calls, [['activate', 't1'], ['activate', '__dyn__']]);
  assert.equal(r.sub.manual, true, '点伪 tab：手动意图');
  const r2 = pickRig(MAIN);
  r2.subTabPick('t1');
  assert.equal(r2.sub.manual, false, '点真实代理 tab 不动 manual');
  const r3 = pickRig(MAIN, { docTids: ['__docopen__'] });
  r3.subTabPick('__docopen__');
  assert.deepEqual(r3.calls, [['openDocOpenTab']], '文档伪 tab 没注册时先让 docview 建（不等同激活一个不存在的 tab）');
  // 对照（变异）：伪 tab 不置 manual——用户点开看，回合终结分屏却被收走
  const bad = pickRig(mutant(MAIN, 'if (_subIsPseudo(tid)) _sub.manual = true;', ''));
  bad.subTabPick('__dyn__');
  assert.equal(bad.sub.manual, false, '变异体：manual 没置上');
});

test('subTabClose：运行中的 tab 关掉给去向提示；不在跑的不给', () => {
  const r = pickRig(MAIN, { sub: { tabs: { t1: { run: true }, t2: { run: false } } } });
  r.subTabClose('t1');
  assert.deepEqual(r.calls[0], ['drop', 't1']);
  assert.match(r.calls[1][1], /任务继续后台运行/);
  const r2 = pickRig(MAIN, { sub: { tabs: { t2: { run: false } } } });
  r2.subTabClose('t2');
  assert.deepEqual(r2.calls, [['drop', 't2']], '不在跑：只关，不提示');
  // 对照（变异）：先 drop 再取运行态——档案已散，提示永远不出
  const bad = pickRig(mutant(MAIN,
    "  const wasRun = !!(_sub.tabs[tid] && _sub.tabs[tid].run);   // 运行态要在 drop 之前取（drop 后档案即散）\n  _subDrop(tid);\n",
    '  _subDrop(tid);\n  const wasRun = !!(_sub.tabs[tid] && _sub.tabs[tid].run);\n'));
  bad.subTabClose('t1');
  assert.equal(bad.calls.some((c) => c[0] === 'banner'), false, '变异体：提示没出');
});
test('_subTabsSame：八个字段逐个变了都算不一样；长度、顺序变了也算；同内容才算一样', () => {
  const rig = tabsRig({ sub: FIXTURE(), HG: AGENTS });
  const base = rig.view();
  const clone = () => JSON.parse(JSON.stringify(base));
  assert.equal(rig.same(base, clone()), true, '同内容：一样');
  for (const [field, val] of [['tid', 'x'], ['cls', 'hg-sub-tab x'], ['ico', 'x'], ['label', 'x'],
    ['replay', true], ['tip', 'x'], ['xTip', 'x'], ['pseudo', false]]) {
    const v = clone();
    v[0][field] = val;
    assert.equal(rig.same(base, v), false, field + ' 变了：必须算不一样（漏比就换引用失败、组件不重画）');
  }
  const swapped = clone();
  [swapped[0], swapped[1]] = [swapped[1], swapped[0]];
  assert.equal(rig.same(base, swapped), false, '长度相同、顺序换了：不一样');
  assert.equal(rig.same(base, base.slice(0, -1)), false, '长度不同：不一样');
  assert.equal(rig.same([], []), true, '都空：一样');
  assert.equal(rig.same(null, []), false);
});

// ---- 组件的事件行为：jsx-runtime / useUi 换成桩，直接调组件，手动触发回调 ----

const JSX_STUB = 'data:text/javascript,' + encodeURIComponent(
  'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
  + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
const UI_STUB = 'data:text/javascript,' + encodeURIComponent(
  'export function useUi(store, key) { return store.get()[key]; }');

async function tabsComp(src = TABS_PROD) {
  const code = src.replace('"react/jsx-runtime"', JSON.stringify(JSX_STUB)).replace('"../useui.js"', JSON.stringify(UI_STUB));
  return (await loadSource(code + '\n// ' + Math.random() + '\n')).SubTabs;
}

test('SubTabs 组件的事件：点一格交 subTabPick；点 ✕ 先 stopPropagation 再交 subTabClose，不冒泡到格子', async () => {
  const Comp = await tabsComp();
  const calls = [];
  const on = { subTabPick: (tid) => calls.push(['pick', tid]), subTabClose: (tid) => calls.push(['close', tid]) };
  const store = createStore({
    subTabs: [{ tid: 't1', pseudo: false, label: '读文件', replay: false, tip: '', cls: 'hg-sub-tab', ico: '', xTip: '关' }],
    subActive: 't1',
  });
  const cell = () => Comp({ store, on }).props.children[0];
  assert.deepEqual([cell().type, cell().props['data-hg-subtab'], cell().props.className], ['div', 't1', 'hg-sub-tab active']);
  cell().props.onClick();
  assert.deepEqual(calls.pop(), ['pick', 't1'], '点格子：交给 subTabPick');
  // 点 ✕：事件对象记 stopPropagation；没拦掉就模拟冒泡再把格子的 onClick 走一遍
  const clickX = (C) => {
    let stopped = false;
    const c = C({ store, on }).props.children[0];
    const bx = c.props.children.find((n) => n && n.type === 'button');
    assert.equal(bx.props['data-hg-subclose'], 't1');
    bx.props.onClick({ stopPropagation: () => { stopped = true; } });
    if (!stopped) c.props.onClick();
  };
  clickX(Comp);
  assert.deepEqual(calls, [['close', 't1']], '点 ✕：只交 subTabClose');
  calls.length = 0;
  clickX(await tabsComp(mutant(TABS_PROD, 'e.stopPropagation();\n', '')));
  assert.deepEqual(calls, [['close', 't1'], ['pick', 't1']], '变异体：没拦冒泡——点 ✕ 连格子也触发了（伪 tab 的 manual 会多置一次）');
  calls.length = 0;
  const dead = await tabsComp(mutant(TABS_PROD, 'onClick: () => on.subTabPick(x.tid),', 'onClick: () => {},'));
  dead({ store, on }).props.children[0].props.onClick();
  assert.deepEqual(calls, [], '变异体：点格子没交回去');
});

test('_sub.active 访问器：真值只有仓库的 subActive 一处（写落仓库、读写同源）', () => {
  const m = SUB.match(/const _sub = \{[\s\S]*?resetting: false \};/);
  assert.ok(m, 'subpane.js 里找不到 _sub 声明');
  const make = (src) => new Function('_HG', src + '\nreturn _sub;')(BASE._HG);
  BASE._HG.subActive = null;
  const sub = make(m[0]);
  sub.active = 't1';
  assert.equal(BASE._HG.subActive, 't1', '写：落进仓库');
  assert.equal(sub.active, 't1', '读：同一个值');
  BASE._HG.subActive = 't2';
  assert.equal(sub.active, 't2', '仓库变了：读到的跟着变');
  sub.active = null;
  assert.equal(BASE._HG.subActive, null);
  // 对照：setter 不写仓库——读到的永远不是写进去的
  const bad = make(m[0].replace('set active(v) { _HG.subActive = v; }', 'set active(v) {}'));
  bad.active = 't1';
  assert.equal(BASE._HG.subActive, null, '变异体：没写进仓库');
});

/** _subShow 切出来真跑：返回 { fn, calls, HG, pane }。 */
function showRig(opt = {}, src = SUB) {
  const calls = [];
  const HG = { sid: 's', subOpen: !!opt.subOpen };
  const pane = { style: { display: opt.display || 'none' }, offsetWidth: 100 };
  const code = cutFn(src, 'function _subShow(pendingTid, userIntent) {') + '\nreturn _subShow;';
  const fn = new Function('nodes', '_HG', '_subUserOpenMark', '_hgSubPctApply', '_hgSubPctGet',
    '_subPanePctKey', 'raf', '_hgConn', 'tabSignal', code)(
    { subPane: pane }, HG, (sid, on) => calls.push(['mark', sid, on]), (pct) => calls.push(['apply', pct]), () => 50,
    (tid) => 'K:' + tid, (cb, sig) => calls.push(['raf', sig]), opt.conn || null, (c) => 'SIG:' + c.id);
  return { calls, HG, pane, fn };
}

test('_subShow：早退看仓库里的 subOpen（不读节点 display）；开了成对写、排帧带标签页的销毁信号', () => {
  // 字段说开着、节点还写着 none：早退（读的是字段，不读节点）
  const a = showRig({ subOpen: true, display: 'none' });
  a.fn('t1', false);
  assert.deepEqual(a.calls, [], 'subOpen 真：早退');
  // 字段说关着（节点真的还写着 none）：照样走（读的是字段），并把节点成对写成 flex
  const b = showRig({ subOpen: false });
  assert.equal(b.pane.style.display, 'none', '前提：节点一开始收着');
  b.fn('t1', true);
  assert.equal(b.pane.style.display, 'flex', '节点与字段成对写');
  assert.equal(b.HG.subOpen, true, '写字段');
  assert.deepEqual(b.calls.filter((c) => c[0] === 'mark'), [['mark', 's', true]], '用户动作才记意图');
  assert.deepEqual(b.calls.find((c) => c[0] === 'apply'), ['apply', 50]);
  assert.deepEqual(b.calls.find((c) => c[0] === 'raf'), ['raf', undefined], '没有连接：不带信号');
  const c = showRig({ subOpen: false, conn: { id: 'c1' } });
  c.fn('t1', false);
  assert.deepEqual(c.calls.find((x) => x[0] === 'raf'), ['raf', 'SIG:c1'], '挂在标签页的销毁信号上');
  // 对照（变异）：排帧不带信号
  const badSrc = mutant(SUB, '_hgConn ? tabSignal(_hgConn) : undefined', 'undefined');
  const bad = showRig({ subOpen: false, conn: { id: 'c1' } }, badSrc);
  bad.fn('t1', false);
  assert.deepEqual(bad.calls.find((x) => x[0] === 'raf'), ['raf', undefined], '变异体：没带信号');
  // 对照（变异）：展开时不写节点 display——字段说开了、节点还收着
  const badDisp = showRig({ subOpen: false }, mutant(SUB, "    nodes.subPane.style.display = 'flex';\n", ''));
  assert.equal(badDisp.pane.style.display, 'none', '前提：节点收着（拆掉了写 display 的那一行）');
  badDisp.fn('t1', true);
  assert.deepEqual([badDisp.pane.style.display, badDisp.HG.subOpen], ['none', true], '变异体：字段开了、节点没开');
});

test('teampanel._paneShown：分屏开着、任务面板的节点还在页面上、激活的是任务管理——三条缺一条就是没开着', () => {
  const piece = (src) => {
    const a = src.indexOf('function _paneShown() {');
    assert.ok(a >= 0, 'teampanel.js 里找不到 _paneShown');
    return src.slice(a, src.indexOf('\n}\n', a) + 3) + '\nreturn _paneShown;';
  };
  const shown = (src = TEAM) => new Function('_HG', '_T', '_sub', '_SUB_TEAM', piece(src));
  const f = shown();
  const okHG = { subOpen: true }, okT = { sc: { isConnected: true } }, okSub = { active: '__team__' };
  assert.equal(f(okHG, okT, okSub, '__team__')(), true);
  assert.equal(f({ subOpen: false }, okT, okSub, '__team__')(), false, '分屏收着');
  assert.equal(f(okHG, { sc: null }, okSub, '__team__')(), false, '面板没建');
  assert.equal(f(okHG, { sc: { isConnected: false } }, okSub, '__team__')(), false, '节点不在页面上');
  assert.equal(f(okHG, okT, { active: '__dir__' }, '__team__')(), false, '激活的是别的页');
  for (const [what, from, to, hg, tt, sb] of [
    ['分屏收着', '_HG.subOpen && ', '', { subOpen: false }, okT, okSub],
    ['节点不在页面上', 'sc && sc.isConnected && ', 'sc && ', okHG, { sc: { isConnected: false } }, okSub],
    ['激活的是别的页', ' && _sub.active === _SUB_TEAM', '', okHG, okT, { active: '__dir__' }],
  ]) {
    const b = shown(mutant(TEAM, from, to));
    assert.equal(b(hg, tt, sb, '__team__')(), true, '变异体：' + what + '也判成开着——三条缺一条都不算');
  }
});
// ---- 宿主入口与壳本体：切出来真跑（B 路第二轮指出的零行为覆盖）----

const PANEL = readWeb('harness/panel.js').replace(/\r\n/g, '\n');

/** panel.js 的 _hgDynOn 切出来真跑：依赖换成记调用的替身。 */
function dynOnRig(src = PANEL) {
  const calls = { jump: [], copy: [], status: 0 };
  const d = { acts: [{ tid: 't1', preview: 'npm test' }, { tid: 't2', preview: 'x' }], procDoneOpen: undefined, procPendOpen: undefined };
  const view = () => ({});
  const body = cut(src, '  const _hgDynOn = {', '\n  };');
  const on = new Function('dynView', '_hgDyn', '_HG', '_hgJumpRow', '_hgCopyText', 'renderSideStatus',
    body + '\nreturn _hgDynOn;')(view, () => d, { dyn: d }, (id) => calls.jump.push(id), (s) => calls.copy.push(s),
    () => { calls.status++; });
  return { on, calls, d, view };
}

test('_hgDynOn：view 就是 dynView；copy 交那条的预览；jumpRow 交给 _hgJumpRow；procToggle 翻折叠态并记一拍', () => {
  const r = dynOnRig();
  assert.equal(r.on.view, r.view, 'view 是 dynView');
  r.on.copy('t1');
  r.on.copy('nope');
  assert.deepEqual(r.calls.copy, ['npm test'], 'copy：交出那条的预览（不在表里的不动）');
  r.on.jumpRow(9);
  assert.deepEqual(r.calls.jump, [9], 'jumpRow 交给 _hgJumpRow');
  r.on.procToggle('done');
  assert.deepEqual([r.d.procDoneOpen, r.calls.status], [true, 1], 'done 组翻成开、记一拍');
  r.on.procToggle('pend');
  assert.deepEqual([r.d.procPendOpen, r.calls.status], [true, 2], 'pend 组翻成开、记一拍');
  r.on.procToggle('done');
  assert.deepEqual([r.d.procDoneOpen, r.calls.status], [false, 3]);
  // 对照（变异）：copy 不交预览、jumpRow 空转、procToggle 不记拍
  const badCopy = dynOnRig(mutant(PANEL, "      if (a) _hgCopyText(a.preview || '');", "      if (a) _hgCopyText('');"));
  badCopy.on.copy('t1');
  assert.equal(badCopy.calls.copy[0], '', '变异体：copy 没交预览');
  const badJump = dynOnRig(mutant(PANEL, '    jumpRow(rowId) { _hgJumpRow(rowId); },', '    jumpRow() {},'));
  badJump.on.jumpRow(9);
  assert.deepEqual(badJump.calls.jump, [], '变异体：jumpRow 空转（点活动行 / 待办行没反应）');
  const badTgl = dynOnRig(mutant(PANEL, '      d[k] = !d[k];\n      renderSideStatus();', '      d[k] = !d[k];'));
  badTgl.on.procToggle('done');
  assert.deepEqual([badTgl.d.procDoneOpen, badTgl.calls.status], [true, 0], '变异体：procToggle 不记拍（界面不动）');
});

/** subpane.js 的 _hgDirOn 切出来真跑：_dirExpanded 建在本函数作用域里，经 exp() 读回。 */
function dirOnRig(src = SUB, expanded = false) {
  const calls = { click: [], status: 0 };
  const view = () => ({});
  const body = cut(src, '  const _hgDirOn = {', '\n  };');
  const r = new Function('dirView', '_subDirRowClick', 'renderSideStatus',
    'let _dirExpanded = ' + (expanded ? 'true' : 'false') + ';\n' + body + '\nreturn { on: _hgDirOn, exp: () => _dirExpanded };')(
    view, (tid, isRpl) => calls.click.push([tid, isRpl]), () => { calls.status++; });
  return { on: r.on, exp: r.exp, calls, view };
}

test('_hgDirOn：view 就是 dirView；dirClick 原样交 _subDirRowClick（带 isRpl）；dirToggle 翻折叠态并记一拍', () => {
  const r = dirOnRig();
  assert.equal(r.on.view, r.view, 'view 是 dirView');
  r.on.dirClick('a', false);
  r.on.dirClick('rpl3', true);
  assert.deepEqual(r.calls.click, [['a', false], ['rpl3', true]], 'dirClick：原样交给 _subDirRowClick');
  r.on.dirToggle(true);
  assert.deepEqual([r.exp(), r.calls.status], [true, 1], '展开：折叠态记 true、记一拍');
  r.on.dirToggle(false);
  assert.deepEqual([r.exp(), r.calls.status], [false, 2], '收起：折叠态记 false、记一拍');
  // 对照（变异）：dirClick 空转、dirToggle 不记拍
  const badClick = dirOnRig(mutant(SUB, '    dirClick: (tid, isRpl) => _subDirRowClick(tid, isRpl),', '    dirClick() {},'));
  badClick.on.dirClick('a', false);
  assert.deepEqual(badClick.calls.click, [], '变异体：dirClick 空转（目录行点不开）');
  const badTgl = dirOnRig(mutant(SUB, '    dirToggle: (open) => { _dirExpanded = !!open; renderSideStatus(); },', '    dirToggle: (open) => { _dirExpanded = !!open; },'));
  badTgl.on.dirToggle(true);
  assert.deepEqual([badTgl.exp(), badTgl.calls.status], [true, 0], '变异体：dirToggle 不记拍（点折叠钮界面不动）');
});

test('_subDirOpen：路径照旧，末尾补记一拍（目录已是激活页也要重画）；窗格节点没了什么都不做', () => {
  const mk = (src = SUB, pane = { style: {} }) => {
    const logs = [];
    const code = cutFn(src, 'function _subDirOpen() {') + '\nreturn _subDirOpen;';
    const fn = new Function('nodes', '_sub', '_SUB_DIR', '_subDirEnsure', '_subShow', '_subTabsPaint', '_subActivate',
      'renderSideStatus', code)({ subPane: pane }, { active: '__dir__', manual: false }, '__dir__',
      () => logs.push(['ensure']), (t, u) => logs.push(['show', t, u]), () => logs.push(['tabs']), (t) => logs.push(['act', t]),
      () => logs.push(['status']));
    return { fn, logs };
  };
  const a = mk();
  a.fn();
  assert.deepEqual(a.logs, [['ensure'], ['show', '__dir__', true], ['tabs'], ['act', '__dir__'], ['status']],
    '路径照旧，末尾补记一拍（目录已激活时静默同步不会自己重画）');
  const b = mk(SUB, null);
  b.fn();
  assert.deepEqual(b.logs, [], '窗格节点没了：早退');
  // 对照（变异）：末尾不补记拍
  const bad = mk(mutant(SUB, '    renderSideStatus();   // 静默的注册表同步不会记拍、目录又已是激活页时不会自己重画：这里补一拍（与 _subDynOpen 同口径）\n', ''));
  bad.fn();
  assert.deepEqual(bad.logs.map((x) => x[0]), ['ensure', 'show', 'tabs', 'act'], '变异体：没补记拍（目录停在旧数据）');
});

test('_subDynOpen：路径照旧、末尾记一拍；窗格节点没了早退', () => {
  const mk = (src = SUB, pane = { style: {} }) => {
    const logs = [];
    const code = cutFn(src, 'function _subDynOpen() {') + '\nreturn _subDynOpen;';
    const fn = new Function('nodes', '_sub', '_SUB_DYN', '_subDirEnsure', '_subDynEnsure', '_subDocOpenEnsure', '_subShow',
      '_subTabsPaint', '_subActivate', 'renderSideStatus', '_hgAgentModelsFetch', code)(
      { subPane: pane }, { active: null, manual: false }, '__dyn__',
      () => logs.push(['dirEnsure']), () => logs.push(['dynEnsure']), () => logs.push(['docEnsure']),
      (t, u) => logs.push(['show', t, u]), () => logs.push(['tabs']), (t) => logs.push(['act', t]),
      () => logs.push(['status']), () => logs.push(['models']));
    return { fn, logs };
  };
  const a = mk();
  a.fn();
  assert.deepEqual(a.logs, [['dirEnsure'], ['dynEnsure'], ['docEnsure'], ['show', '__dyn__', true], ['tabs'], ['act', '__dyn__'], ['status'], ['models']],
    '路径照旧、末尾记一拍');
  const b = mk(SUB, null);
  b.fn();
  assert.deepEqual(b.logs, [], '窗格节点没了：早退');
  // 对照（变异）：末尾不记拍
  const bad = mk(mutant(SUB, '    renderSideStatus();\n    _hgAgentModelsFetch();   // 原 _hgPanelEnterHook 职责随开随拉（点击天然节流）', '    _hgAgentModelsFetch();   // 原 _hgPanelEnterHook 职责随开随拉（点击天然节流）'));
  bad.fn();
  assert.deepEqual(bad.logs.map((x) => x[0]), ['dirEnsure', 'dynEnsure', 'docEnsure', 'show', 'tabs', 'act', 'models'], '变异体：没记拍');
});

test('_subDirEnsure：懒建目录伪 tab（不夺焦：显式隐藏、挂组件）并重绘 tab 条；已建时零操作', () => {
  const rig = (src = SUB) => {
    const logs = [], els = [];
    const sub = { tabs: {}, order: [] };
    const code = cutFn(src, 'function _subDirEnsure() {') + '\nreturn _subDirEnsure;';
    const fn = new Function('document', 'nodes', '_sub', '_SUB_DIR', 'mountInto', 'DirPage', '_UI', '_hgDirOn',
      '_subTabsPaint', code)(
      { createElement: () => { const e = { dataset: {}, style: {} }; els.push(e); return e; } },
      { subPane: { style: {} }, subBody: { appendChild: (n) => logs.push(['append', n.dataset.tid]) } }, sub, '__dir__',
      (sc) => { logs.push(['mount', sc.className]); return () => {}; }, function DirPage() {}, {}, {}, () => logs.push(['tabs']));
    return { fn, logs, sub, els };
  };
  const a = rig();
  a.fn();
  assert.deepEqual([a.sub.tabs.__dir__.label, a.sub.order, a.els[0].style.display], ['目录', ['__dir__'], 'none'],
    '懒建：排进序表；不夺焦的显式隐藏');
  assert.deepEqual(a.logs, [['append', '__dir__'], ['mount', 'hg-sub-msgs hg-sub-dir'], ['tabs']], '挂组件 + 重绘 tab 条');
  a.fn();
  assert.deepEqual(a.logs.length, 3, '已建：零操作');
  // 对照（变异）：新建后不重绘 tab 条
  const bad = rig(mutant(SUB, '    tb.onDestroy = mountInto(sc, DirPage, { store: _UI, on: _hgDirOn, tid: _SUB_DIR });\n    _subTabsPaint();\n',
    '    tb.onDestroy = mountInto(sc, DirPage, { store: _UI, on: _hgDirOn, tid: _SUB_DIR });\n'));
  bad.fn();
  assert.deepEqual(bad.logs.map((x) => x[0]), ['append', 'mount'], '变异体：tab 条没重绘（新 tab 不出现）');
});

/** subpane.js 的 _subRestoreActive 切出来真跑（模块级两个 let 建在函数外）。 */
function restoreRig(opt = {}) {
  const calls = [];
  const sub = { tabs: { t1: { label: '代理', sc: {}, run: false } }, order: ['t1'], active: opt.active === undefined ? null : opt.active };
  const HG = { sid: 's1', agents: opt.agents || {}, subOpen: !!opt.subOpen };
  const src = opt.mut ? mutant(SUB, opt.mut[0], opt.mut[1]) : SUB;
  const code = 'let _subRestorePending = "";\nlet _subActiveBySid = {};\n'
    + cutFn(src, 'function _subRestoreActive() {') + '\nreturn _subRestoreActive;';
  const fn = new Function('_sub', '_HG', '_subIsPseudo', '_subDrop', '_subShow', '_subActivate', '_subUserOpenGet',
    '_subSyncChrome', '_subTabsPaint', code)(
    sub, HG, (t) => t.startsWith('__'), (t) => calls.push(['drop', t]), (t, u) => calls.push(['show', t, u]),
    (t) => calls.push(['act', t]), () => !!opt.userWants, (t) => calls.push(['chrome', t]), () => calls.push(['tabs']));
  fn();
  return { calls, sub };
}

test('_subRestoreActive：paneHidden 看仓库的 subOpen——窗格开着只激活；关着且用户想要才 _subShow；关着且用户不想要只认领', () => {
  const a = restoreRig({ subOpen: true, userWants: true });
  assert.deepEqual(a.calls, [['act', 't1']], '窗格本来就开着：只激活（不重复开）');
  const b = restoreRig({ subOpen: false, userWants: true });
  assert.deepEqual(b.calls, [['show', 't1', true], ['act', 't1']], '窗格关着、用户想要：开窗格并激活');
  const c = restoreRig({ subOpen: false, userWants: false });
  assert.deepEqual(c.calls, [['chrome', 't1'], ['tabs']], '窗格关着、用户不想要：只认领 active 并同步 chrome（不弹窗）');
  assert.equal(c.sub.active, 't1');
  // 对照（变异）：paneHidden 恒真——窗格开着也被当成关着，落到「只认领」不激活
  const badT = restoreRig({ subOpen: true, userWants: false, mut: ['    const paneHidden = !_HG.subOpen;', '    const paneHidden = true;'] });
  assert.deepEqual(badT.calls, [['chrome', 't1'], ['tabs']], '变异体：恒真——窗格开着也不激活');
  // 对照（变异）：paneHidden 恒假——窗格关着、用户想要也被当成开着，不调 _subShow
  const badF = restoreRig({ subOpen: false, userWants: true, mut: ['    const paneHidden = !_HG.subOpen;', '    const paneHidden = false;'] });
  assert.deepEqual(badF.calls, [['act', 't1']], '变异体：恒假——窗格关着也没开');
});
