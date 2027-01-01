// 顶栏（harness/composer/topbar.jsx 的 TopHead / TaskPanelBtn / TopState）与它盯着的界面状态（harness/base.js 的 _UI、
// _HG 上受管的字段）：
//
//   · _HG 上受管的字段读写都落到界面状态仓库，值没变不算改（不换快照、不通知），变了订阅者收到新快照；
//     没受管的字段照旧是普通属性，写了不惊动仓库
//   · 顶栏左块（项目目录、标题）、右块的任务管理入口与状态词画出来是什么样，值从仓库取；data-hg-* 与类名是探针、样式、
//     单测找节点用的，逐个钉住
//
// 仓库里其余受管字段（权限、思考、模型、MCP、窄屏）是输入卡的底部一行在看，画法在 tests/js/composer.test.mjs；
// 任务管理的两格（taskTodos、taskUi）是右分屏的任务管理面板在看，画法在 tests/js/task-panel.test.mjs；
// 这里只钉它们也在同一张表里。
//
// 组件经 helpers/react-server.mjs 渲染成 HTML 串；base.js 按上面的加载器直接加载。每条带变异对照（改坏一处源码再加载，
// 对应断言必须红）。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { EVIL, asText, check, selfCheck } from './helpers/html-check.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const BASE = read('harness/base.js');
const TOP = read('harness/composer/topbar.js');
const { _HG, _UI } = await web('harness/base.js');
const { TopHead, TopState, TaskPanelBtn } = await web('harness/composer/topbar.js');
const { ICO16 } = await web('core/icons.js');
const TOP_JSX = read('harness/composer/topbar.jsx');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 改坏一处源码；没命中就说明对照自己失效了。 */
function spoil(src, from, to) {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return bad;
}
const badBase = (from, to) => loadSource(spoil(BASE, from, to), 'harness/base.js');
const badTop = (from, to) => loadSource(spoil(TOP, from, to), 'harness/composer/topbar.js');

/** 把状态摆成指定的样子（没提到的受管字段回初值）。 */
function at(state = {}) {
  _UI.set({ title: '新会话', hdrCwd: '', busy: false, alive: false, ctxRing: null, compactBase: 90,
    perm: 'auto', thinkLv: null, model: null, models: null, mcpOn: null, narrow: 0,
    cwd: null, atts: [], quote: null, sessions: [], queues: {}, sid: null, sideKw: '',
    askCards: [], askDrafts: {}, subOpen: false, subActive: null, subTabs: [], capsuleRev: 0,
    pop: null, popAnchor: null, skills: null, skillZh: {}, slash: null, mention: null, overlay: null,
    cwdHist: [], mcpInfo: null, mcpSheet: 'tools', vendor: '', tps: null, ctxBreakdown: null, reqStats: null,
    proxy: { txt: '检测中…', cls: '' }, welcome: false, sysCards: [], ctxMenu: null,
    taskTodos: null, taskUi: { subMore: false, todoMore: false, open: '' }, focusSub: null, steerMode: 'steer' });
  for (const k of Object.keys(state)) _HG[k] = state[k];
}
const head = (store = _UI) => render(createElement(TopHead, { store }));
const state = (store = _UI) => render(createElement(TopState, { store }));
const entry = (mod = TaskPanelBtn) => render(createElement(mod, { on: { teamPanel() {} } }));
const START = '<span class="hg-cwd lv-btn" data-hg-cwd="true" title="会话项目目录"></span>'
  + '<span class="hg-title" data-hg-title="true">新会话</span>';

// ---- 受管的字段 ----

test('受管的字段就是仓库初值里的那几个：每个字段读写都落在仓库这一份快照上', async () => {
  const keys = Object.keys(_UI.get());
  // 顶栏看前七个（title…compactBase）；输入卡的底部一行（composer/foot.jsx）看接着的七个；输入卡的上部（composer/upper.jsx）
  // 看接着的四个；再往后依次是：会话列表（sessions、后端就绪了没有 sessionsReady、queues、sid、sideKw）、提问卡的卡与草稿（askCards、askDrafts）、
  // 右侧分屏的开合与激活页（subOpen、subActive、subTabs）、胶囊的重画序号（capsuleRev）、弹层那一批（pop…mcpSheet）、
  // 会话选的方案（vendor）、速度与缓存统计（tps）、容量卡的估算占比（ctxBreakdown）与速度那几行（reqStats）、Proxy 状态、欢迎页、系统卡、右键菜单，
  // 接着是任务管理面板的：待办任务（taskTodos）与面板的开合（taskUi）；focusSub 是子代理主区详情的焦点状态；
  // 最后一个 steerMode 是回合在跑时按回车的含义（插话 / 排队）。
  // 团队机制的四格（teamMember、teamBtn、memberTag、teamTabs）随它退役；大回合保活的那一格（hold）随它拆除
  assert.deepEqual(keys, ['title', 'hdrCwd', 'busy', 'alive', 'ctxRing', 'compactBase',
    'perm', 'thinkLv', 'model', 'models', 'mcpOn', 'narrow', 'cwd', 'atts', 'quote',
    'sessions', 'sessionsReady', 'queues', 'sid', 'sideKw', 'askCards', 'askDrafts', 'subOpen', 'subActive', 'subTabs', 'capsuleRev',
    'pop', 'popAnchor', 'skills', 'skillZh', 'slash', 'mention', 'overlay', 'cwdHist', 'mcpInfo', 'mcpSheet', 'vendor', 'tps',
    'ctxBreakdown', 'reqStats', 'proxy', 'welcome', 'sysCards', 'ctxMenu', 'taskTodos', 'taskUi', 'focusSub', 'steerMode']);
  assert.deepEqual([_HG.title, _HG.hdrCwd, _HG.busy, _HG.alive, _HG.ctxRing, _HG.compactBase],
    ['新会话', '', false, false, null, 90], '初值');
  assert.deepEqual([_HG.perm, _HG.thinkLv, _HG.model, _HG.models, _HG.mcpOn, _HG.narrow],
    ['auto', null, null, null, null, 0], '初值');
  assert.deepEqual([_HG.cwd, _HG.atts, _HG.quote], [null, [], null], '初值');
  assert.deepEqual([_HG.sessions, _HG.queues, _HG.sid, _HG.sideKw], [[], {}, null, ''], '初值');
  assert.deepEqual([_HG.askCards, _HG.askDrafts, _HG.subOpen, _HG.subActive, _HG.capsuleRev], [[], {}, false, null, 0], '初值');
  assert.deepEqual([_HG.pop, _HG.popAnchor, _HG.skills, _HG.skillZh, _HG.slash, _HG.mention], [null, null, null, {}, null, null], '初值');
  assert.deepEqual([_HG.overlay, _HG.cwdHist, _HG.mcpInfo, _HG.mcpSheet, _HG.vendor, _HG.tps, _HG.ctxBreakdown, _HG.reqStats],
    [null, [], null, 'tools', '', null, null, null], '初值');
  assert.deepEqual([_HG.taskTodos, _HG.taskUi.subMore, _HG.taskUi.todoMore, _HG.taskUi.open],
    [null, false, false, ''], '初值：待办还没有这一份（读取中），面板两栏都收着、没有点开的待办');
  for (const gone of ['teamMember', 'teamBtn', 'memberTag', 'teamTabs']) {
    assert.equal(gone in _UI.get(), false, gone + ' 随团队机制退役，不再是受管字段');
  }
  at();
  for (const k of keys) {
    _HG[k] = '值-' + k;
    assert.equal(_UI.get()[k], '值-' + k, k + '：写进去的在仓库里');
    assert.equal(_HG[k], '值-' + k, k + '：读出来的是仓库里的');
  }
  // 对照：setter 不写仓库
  const b1 = await badBase('set(v) { _UI.set({ [k]: v }); }', 'set(v) {}');
  b1._HG.title = '写了';
  assert.equal(b1._UI.get().title, '新会话', '变异体：写进去的没进仓库');
  // 对照：getter 不读仓库
  const b2 = await badBase('return _UI.get()[k]; }, set(v)', 'return undefined; }, set(v)');
  b2._HG.title = '写了';
  assert.equal(b2._UI.get().title, '写了', '变异体：仓库里有');
  assert.equal(b2._HG.title, undefined, '变异体：读不出来');
  // 对照：任务管理的两格没登记成受管字段——写了不进仓库，面板盯着仓库永远看不到新清单
  const b3 = await badBase('  taskTodos: null,', '  _taskTodos: null,');
  assert.equal('taskTodos' in b3._UI.get(), false, '变异体：待办任务不在仓库里');
  assert.equal(_HG.taskTodos, '值-taskTodos', '自检：正常版里它在（上面那一圈写过）');
});

test('任务管理的两格受管：待办清单换了整份、面板开合换了引用，仓库换快照并通知；就地改不算', async () => {
  at();
  const seen = [];
  _UI.subscribe((s) => seen.push(s));
  const before = _UI.get();
  _HG.taskTodos = { items: [{ content: '甲', status: 'pending', priority: 'high', position: 0 }] };
  assert.equal(seen.length, 1, '待办清单换了一份：通知');
  assert.equal(seen[0].taskTodos.items[0].content, '甲');
  const mid = _UI.get();
  _HG.taskUi = Object.assign({}, mid.taskUi, { subMore: true });
  assert.equal(seen.length, 2, '开合换了引用：通知');
  assert.equal(seen[1].taskUi.subMore, true);
  assert.equal(seen[1].taskTodos, mid.taskTodos, '没提到的键带过来（同一份引用）');
  assert.notEqual(seen[1], before, '变了：换了一份');
  // 对照：受管字段没登记时写它不惊动仓库
  const quiet = await loadSource(spoil(BASE, '  taskUi: { subMore: false, todoMore: false, open: \'\' },', '  _taskUi: 0,') + '\n// ' + Math.random() + '\n',
    'harness/base.js');
  const got = [];
  quiet._UI.subscribe((s) => got.push(s));
  quiet._HG.taskUi = { subMore: true, todoMore: false, open: '' };
  assert.equal(got.length, 0, '变异体：面板点了「显示其余」仓库没动静，界面不重画');
});

test('值没变不算改：快照还是原来那一份，订阅的不收；变了才换快照、通知一回', () => {
  at({ title: '甲', busy: true });
  const seen = [];
  const off = _UI.subscribe((s) => seen.push(s));
  const before = _UI.get();
  _HG.title = '甲';
  _HG.busy = true;
  _HG.alive = false;
  assert.equal(_UI.get(), before, '没变：还是那一份');
  assert.equal(seen.length, 0, '没变不通知');
  _HG.title = '乙';
  assert.equal(seen.length, 1);
  assert.notEqual(_UI.get(), before, '变了：换了一份');
  assert.equal(seen[0], _UI.get(), '给订阅的是新快照');
  assert.equal(before.title, '甲', '旧快照没被改');
  assert.equal(_UI.get().busy, true, '没提到的键带过来了');
  assert.equal(_UI.get().title, '乙');
  off();
  _HG.title = '丙';
  assert.equal(seen.length, 1, '摘了就不再收');
});

test('没受管的字段照旧是普通属性：写了不惊动仓库，也不在仓库里；_HG 上照样能随手加字段', () => {
  at();
  for (const k of ['actStart', 'attsBy', 'conn']) assert.equal(k in _UI.get(), false, k + ' 没受管');
  const seen = [];
  _UI.subscribe((s) => seen.push(s));
  _HG.conn = { id: 'c1' };
  _HG.attsBy = {};
  assert.equal(seen.length, 0, '普通属性写了不通知');
  assert.equal(_HG.conn.id, 'c1');
  assert.deepEqual([_HG.attsBy, 'attsBy' in _UI.get()], [{}, false]);
  // 对照：受管的 sid 写了要通知（它进了仓库，切会话的界面跟着换）
  _HG.sid = 's1';
  assert.equal(seen.length, 1, '受管的字段写了通知');
  assert.equal(_UI.get().sid, 's1');
  const ks = Object.keys(_HG);
  for (const k of ['title', 'hdrCwd', 'busy', 'alive', 'cwd', 'sid', 'model', 'attsBy']) {
    assert.ok(ks.includes(k), '_HG 的键里有 ' + k);
  }
  assert.ok(JSON.parse(JSON.stringify(_HG)).title === '新会话', '序列化带着受管的字段');
});

// ---- 顶栏左块 ----

test('顶栏左块：项目目录与标题；起步时目录空着、标题是「新会话」', () => {
  at();
  assert.equal(head(), START);
});

test('顶栏左块：标题与目录从界面状态里取，写了 _HG 就跟着变；特殊字符照转义', async () => {
  at({ title: '看看 <b>这段</b> & 那段', hdrCwd: 'D:\\工程\\frontend-console' });
  assert.equal(head(),
    '<span class="hg-cwd lv-btn" data-hg-cwd="true" title="会话项目目录">D:\\工程\\frontend-console</span>'
    + '<span class="hg-title" data-hg-title="true">看看 &lt;b&gt;这段&lt;/b&gt; &amp; 那段</span>');
  at({ title: '新会话', hdrCwd: '' });
  assert.equal(head(), START, '换了状态换回去，画的跟着换回去');
  // 对照：标题不取自仓库
  const b1 = await badTop('useUi(store, "title")', '"固定"');
  at({ title: '仓库里的标题' });
  assert.equal(render(createElement(b1.TopHead, { store: _UI })), START.replace('新会话', '固定'), '变异体：标题钉死了');
  // 对照：目录不取自仓库
  const b2 = await badTop('useUi(store, "hdrCwd")', '""');
  at({ hdrCwd: 'D:/w' });
  assert.equal(render(createElement(b2.TopHead, { store: _UI })), START, '变异体：目录永远是空的');
  // 对照：盯错了字段
  const b3 = await badTop('useUi(store, "title")', 'useUi(store, "hdrCwd")');
  at({ title: '标题', hdrCwd: 'D:/w' });
  const h3 = render(createElement(b3.TopHead, { store: _UI }));
  assert.ok(h3.includes('>D:/w</span><span class="hg-title"'), '变异体：标题位置上是目录');
});

// ---- 顶栏右块 ----

test('顶栏右块：会话进程活着、这会儿没有回合在跑才写「就绪」，其余时候空着', async () => {
  at({ alive: true });
  assert.equal(state(), '<span class="hg-top-state" data-hg-state="true">就绪</span>');
  at({ alive: true, busy: true });
  assert.equal(state(), '<span class="hg-top-state" data-hg-state="true"></span>', '回合在跑：不写');
  at({ alive: false, busy: false });
  assert.equal(state(), '<span class="hg-top-state" data-hg-state="true"></span>', '进程没起来：不写');
  at({ alive: false, busy: true });
  assert.equal(state(), '<span class="hg-top-state" data-hg-state="true"></span>');
  // 对照：只看进程、不看回合
  const b1 = await badTop('!busy && alive ? "就绪" : ""', 'alive ? "就绪" : ""');
  at({ alive: true, busy: true });
  assert.equal(render(createElement(b1.TopState, { store: _UI })), '<span class="hg-top-state" data-hg-state="true">就绪</span>',
    '变异体：回合在跑也写就绪');
  // 对照：只看回合、不看进程
  const b2 = await badTop('!busy && alive ? "就绪" : ""', '!busy ? "就绪" : ""');
  at({ alive: false });
  assert.equal(render(createElement(b2.TopState, { store: _UI })), '<span class="hg-top-state" data-hg-state="true">就绪</span>',
    '变异体：进程没起来也写就绪');
});

// ---- 任务管理的入口钮（TaskPanelBtn）：成员 tab 条随团队机制退役，顶栏右边只留这一颗 ----

test('任务管理的入口钮：图标库的 users 图标 + 文字「任务管理」，悬浮说明列三栏；点了经 on.teamPanel 交给宿主', async () => {
  selfCheck(assert);
  const html = entry();
  assert.equal(html, '<button type="button" class="hg-taskentry" data-hg-team-panel="true" title="任务管理：子智能体、待办任务、后台任务">'
    + '<span class="hg-taskentry-ico">' + ICO16.users + '</span><span class="hg-taskentry-lbl">任务管理</span></button>',
    '整颗钮的样子（data-hg-team-panel 沿用：探针与样式认的就是它）');
  assert.ok(html.startsWith('<button'), '可点的文字动作是 button，不是 a');
  assert.ok(!/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(html.replace(/<svg[\s\S]*?<\/svg>/, '')), '文字里没有彩色 emoji');
  assert.match(TOP_JSX, /onClick=\{on\.teamPanel\}/, '点击交回宿主');
  assert.match(TOP, /onClick: on.teamPanel,/, '产物：点击交回宿主');
  // 接线：挂在骨架自己的槽里；宿主那一头是 main.js 的 pageOn.teamPanel → taskOpen
  const FRAME = read('harness/page/frame.jsx');
  assert.match(FRAME, /<div data-hg-toppanel><TaskPanelBtn on=\{on\} \/><\/div>/, '骨架里的槽');
  assert.match(FRAME, /data-hg-tophead><TopHead[^\n]*\n[^\n]*\n[^\n]*data-hg-toppanel><TaskPanelBtn[^\n]*\n[^\n]*data-hg-topstate>/,
    '位置：标题与状态词之间（中间只隔撑开的空档）');
  const MAIN = read('harness/main.js');
  assert.ok(MAIN.includes('teamPanel: () => taskOpen(),'), 'main.js 的 pageOn 里找不到 teamPanel');
  assert.match(MAIN, /import \{ taskMount, taskOpen, taskPull \} from '\.\/taskpanel\.js';/);
  // 团队机制退役：顶栏不再有成员 tab 条
  for (const [rel, gone] of [['harness/composer/topbar.jsx', 'TeamTabs'], ['harness/composer/topbar.jsx', 'hg-mtab'],
    ['harness/page/frame.jsx', 'data-hg-mtabs'], ['harness/main.js', 'teamPick'], ['harness/main.js', 'teamMount']]) {
    assert.equal(read(rel).includes(gone), false, rel + ' 里还留着 ' + gone);
  }
  // 画出来的 HTML 里只有自己拼的标签与属性：现成的 HTML 串只放图标那一格（图标库的 SVG），文字走文本节点
  const strip = (h) => h.replace(/<svg[\s\S]*?<\/svg>/g, '<svg></svg>');
  assert.deepEqual(check(strip(html), ['button', 'span', 'svg'], ['type', 'class', 'data-hg-team-panel', 'title']), [],
    '只有自己拼的标签与属性');
  // 三格都是图标库常量（面包屑分隔箭头 / 下拉小箭头 / 任务管理入口），不是后端文本
  assert.deepEqual([...TOP_JSX.matchAll(/dangerouslySetInnerHTML=\{\{ __html: ([^}]+) \}\}/g)].map((m) => m[1]),
    ['ICO16.arrowRight', 'ICO16.chevD', 'ICO16.users'],
    '现成的 HTML 串只有图标库的那几格');
  // 对照（变异）：点击不交回宿主——服务端渲染不出事件，钉源码与产物；这两条查法认得出被改坏的样子
  const deadJs = spoil(TOP, 'onClick: on.teamPanel,', 'onClick: () => {},');
  assert.equal(deadJs.includes('onClick: on.teamPanel,'), false, '自检：产物的查法认得出');
  const deadJsx = spoil(TOP_JSX, 'onClick={on.teamPanel}', 'onClick={() => {}}');
  assert.equal(/onClick=\{on\.teamPanel\}/.test(deadJsx), false, '自检：源码的查法认得出');
  // 对照（变异）：图标换成别的键——整颗钮的样子变了，上面那条整串断言报
  const other = await badTop('dangerouslySetInnerHTML: { __html: ICO16.users } })', 'dangerouslySetInnerHTML: { __html: ICO16.folder } })');
  assert.notEqual(entry(other.TaskPanelBtn), html, '对照：图标换了键，整串断言认得出');
  // 对照（变异）：悬浮说明少了——整串断言认得出
  const brief = await badTop('title: "任务管理：子智能体、待办任务、后台任务",', 'title: "任务管理",');
  assert.notEqual(entry(brief.TaskPanelBtn), html, '对照：悬浮说明被改短');
});
