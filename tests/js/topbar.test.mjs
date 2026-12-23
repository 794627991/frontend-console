// 顶栏（harness/composer/topbar.jsx 的 TopHead / TopState）与它盯着的界面状态（harness/base.js 的 _UI、_HG 上受管的字段）：
//
//   · _HG 上受管的字段读写都落到界面状态仓库，值没变不算改（不换快照、不通知），变了订阅者收到新快照；
//     没受管的字段照旧是普通属性，写了不惊动仓库
//   · 顶栏左块（项目目录、标题）与右块（状态词）画出来是什么样，值从仓库取；data-hg-* 与类名是探针、样式、
//     单测找节点用的，逐个钉住
//
// 仓库里其余受管字段（权限、思考、模型、MCP、团队开关、窄屏）是输入卡的底部一行在看，画法在
// tests/js/composer.test.mjs；这里只钉它们也在同一张表里。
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
const { TopHead, TopState, TeamTabs } = await web('harness/composer/topbar.js');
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
  _UI.set({ title: '新会话', hdrCwd: '', busy: false, alive: false, teamMember: false, ctxRing: null, compactBase: 90,
    perm: 'auto', thinkLv: null, model: null, models: null, mcpOn: null, teamBtn: null, narrow: 0,
    cwd: null, atts: [], quote: null, memberTag: null, teamTabs: [], sessions: [], queues: {}, sid: null, sideKw: '',
    askCards: [], askDrafts: {}, subOpen: false, subActive: null, subTabs: [], capsuleRev: 0,
    pop: null, popAnchor: null, skills: null, skillZh: {}, slash: null, mention: null, overlay: null,
    cwdHist: [], mcpInfo: null, mcpSheet: 'tools', vendor: '', tps: null,
    proxy: { txt: '检测中…', cls: '' }, welcome: false, sysCards: [], ctxMenu: null, hold: false });
  for (const k of Object.keys(state)) _HG[k] = state[k];
}
const head = (store = _UI) => render(createElement(TopHead, { store }));
const state = (store = _UI) => render(createElement(TopState, { store }));
const START = '<span class="hg-cwd lv-btn" data-hg-cwd="true" title="会话项目目录"></span>'
  + '<span class="hg-title" data-hg-title="true">新会话</span>';

// ---- 受管的字段 ----

test('受管的字段就是仓库初值里的那几个：每个字段读写都落在仓库这一份快照上', async () => {
  const keys = Object.keys(_UI.get());
  // 顶栏看前七个；输入卡的底部一行（composer/foot.jsx）看中间七个；输入卡的上部（composer/upper.jsx）看接着的四个；
  // 最后五个是第 3 块进来的：成员 tab 条（teamTabs）、会话列表（sessions、sid、sideKw）、排队（queues）；
  // memberTag 原先就有，第 3 块把它从空串改成结构（名字、原型、负责人）；
  // 最后五个是 harness 迁 React 的第一批进来的：提问卡的卡与草稿（askCards、askDrafts）、右侧分屏的开合与激活页
  // （subOpen、subActive）、胶囊的重画序号（capsuleRev）；
  // 最后十二个是弹层那一批进来的：开着的弹层与锚点（pop、popAnchor）、技能表与中文说明（skills、skillZh）、斜杠菜单
  // （slash）、@ 引用下拉（mention）、输入框衬底（overlay）、项目目录下拉的目录（cwdHist）、MCP 弹层的数据与页签
  // （mcpInfo、mcpSheet）、会话选的方案（vendor，模型菜单靠它认「当前在用」）、速度与缓存统计（tps，容量卡看着它）；
  // 末尾一个是 hold 旗（容量卡靠它分清「在等后台子代理」与「在想」）
  assert.deepEqual(keys, ['title', 'hdrCwd', 'busy', 'alive', 'teamMember', 'ctxRing', 'compactBase',
    'perm', 'thinkLv', 'model', 'models', 'mcpOn', 'teamBtn', 'narrow', 'cwd', 'atts', 'quote', 'memberTag',
    'teamTabs', 'sessions', 'queues', 'sid', 'sideKw', 'askCards', 'askDrafts', 'subOpen', 'subActive', 'subTabs', 'capsuleRev',
    'pop', 'popAnchor', 'skills', 'skillZh', 'slash', 'mention', 'overlay', 'cwdHist', 'mcpInfo', 'mcpSheet', 'vendor', 'tps',
    'proxy', 'welcome', 'sysCards', 'ctxMenu', 'hold']);
  assert.deepEqual([_HG.title, _HG.hdrCwd, _HG.busy, _HG.alive, _HG.teamMember, _HG.ctxRing, _HG.compactBase],
    ['新会话', '', false, false, false, null, 90], '初值');
  assert.deepEqual([_HG.perm, _HG.thinkLv, _HG.model, _HG.models, _HG.mcpOn, _HG.teamBtn, _HG.narrow],
    ['auto', null, null, null, null, null, 0], '初值');
  assert.deepEqual([_HG.cwd, _HG.atts, _HG.quote, _HG.memberTag], [null, [], null, null], '初值');
  assert.deepEqual([_HG.teamTabs, _HG.sessions, _HG.queues, _HG.sid, _HG.sideKw], [[], [], {}, null, ''], '初值');
  assert.deepEqual([_HG.askCards, _HG.askDrafts, _HG.subOpen, _HG.subActive, _HG.capsuleRev], [[], {}, false, null, 0], '初值');
  assert.deepEqual([_HG.pop, _HG.popAnchor, _HG.skills, _HG.skillZh, _HG.slash, _HG.mention], [null, null, null, {}, null, null], '初值');
  assert.deepEqual([_HG.overlay, _HG.cwdHist, _HG.mcpInfo, _HG.mcpSheet, _HG.vendor, _HG.tps, _HG.hold],
    [null, [], null, 'tools', '', null, false], '初值');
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

test('没受管的字段照旧是普通属性：写了不惊动仓库，也不在仓库里；_HG 上照样能随手加字段；受管的 hold 旗写了进仓库、通知订阅', () => {
  at();
  for (const k of ['compacting', 'actStart', 'attsBy', 'conn']) assert.equal(k in _UI.get(), false, k + ' 没受管');
  const seen = [];
  _UI.subscribe((s) => seen.push(s));
  _HG.conn = { id: 'c1' };
  _HG.compacting = true;
  _HG.attsBy = {};
  assert.equal(seen.length, 0, '普通属性写了不通知');
  assert.equal(_HG.conn.id, 'c1');
  assert.deepEqual([_HG.attsBy, 'attsBy' in _UI.get()], [{}, false]);
  assert.equal(_HG.compacting, true, '普通属性照样读写');
  // 对照：受管的 sid 写了要通知（它进了仓库，切会话的界面跟着换）
  _HG.sid = 's1';
  assert.equal(seen.length, 1, '受管的字段写了通知');
  assert.equal(_UI.get().sid, 's1');
  // hold 旗受管：后台子代理在飞时投影帧写 _HG.hold，订阅它的组件（容量卡）靠这次通知重画；同值重写不算改
  _HG.hold = true;
  assert.equal(seen.length, 2, 'hold 旗立起来：通知一回');
  assert.equal(_UI.get().hold, true, '进了仓库');
  _HG.hold = true;
  assert.equal(seen.length, 2, '同值重写：不通知');
  _HG.hold = false;
  assert.deepEqual([seen.length, _UI.get().hold], [3, false], '回合收尾摘旗：通知一回');
  const ks = Object.keys(_HG);
  for (const k of ['title', 'hdrCwd', 'busy', 'alive', 'cwd', 'sid', 'model', 'attsBy']) {
    assert.ok(ks.includes(k), '_HG 的键里有 ' + k);
  }
  assert.ok(JSON.parse(JSON.stringify(_HG)).title === '新会话', '序列化带着受管的字段');
  _HG.compacting = false;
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

// ---- 成员 tab 条（TeamTabs）：值是 teampanel.js 的 teamPaint 算好交进仓库的一列（sid、label、tip、dot、lead、on）----

const TABS = [{ sid: 'L', label: '负责人', tip: '开发', dot: '', lead: true, on: true },
  { sid: 'M2', label: 'worker#2', tip: '', dot: '', lead: false, on: false },
  { sid: 'M1', label: 'worker#1', tip: '', dot: 'run', lead: false, on: false }];
const tabButton = (x, cls, title, dot) => '<button class="' + cls + '" data-hg-mtab="' + x + '" title="' + title + '">'
  + '<span class="hg-mtab-dot' + dot + '"></span>';
const PANEL = '<button class="hg-mtab hg-mtab-panel" data-hg-team-panel="true"'
  + ' title="任务管理：成员、共享任务板、后台任务（任务板只读，成员可中断）">'
  + '<span class="hg-mtab-ico">' + ICO16.users + '</span><span class="hg-mtab-lbl">任务管理</span></button>';
const tabs = (mod = TeamTabs) => render(createElement(mod, { store: _UI, on: { teamPick() {}, teamPanel() {} } }));

test('成员 tab 条：一个成员都没有不画；有就一个 tab 一个钮（负责人带标记、当前的高亮、在干活的带点），末尾一颗开任务管理', async () => {
  for (const empty of [[], null, undefined]) {
    at({ teamTabs: empty });
    assert.equal(tabs(), '', '没有 tab：整条不画（槽的显隐归 teampanel.js）');
  }
  at({ teamTabs: TABS });
  const html = tabs();
  assert.equal(html, tabButton('L', 'hg-mtab lead on', '负责人的会话：开发', '')
    + '<span class="hg-mtab-lbl">负责人</span></button>'
    + tabButton('M2', 'hg-mtab', '团队成员的会话：worker#2', '') + '<span class="hg-mtab-lbl">worker#2</span></button>'
    + tabButton('M1', 'hg-mtab', '团队成员的会话：worker#1', ' run') + '<span class="hg-mtab-lbl">worker#1</span></button>'
    + PANEL, '负责人 tab 不重复会话标题（完整标题在悬浮提示里）；成员用在板上的名字；圆点只给在干活的');
  assert.equal(html.split('<button').length - 1, 4, '三个 tab 加一颗面板钮');
  assert.equal(html.split(' on"').length - 1, 1, '只有当前会话高亮');
  assert.match(TOP_JSX, /onClick=\{\(\) => \{ if \(!x\.on\) on\.teamPick\(x\.sid\); \}\}/, '点一个成员切过去；点的就是当前这个不动');
  assert.match(TOP_JSX, /title=\{x\.lead \? '负责人的会话：' \+ \(x\.tip \|\| ''\) : '团队成员的会话：' \+ x\.label\}/);
  // 点了之后做什么经 pageOn 交进去（main.js 的入口表；team-panel.test.mjs 钉了那一头）
  assert.match(read('harness/page/frame.jsx'), /data-hg-mtabs[^>]*><TeamTabs store=\{store\} on=\{on\} \/><\/div>/);
  // 对照（变异）：高亮不看「是不是当前」（点击切会话在浏览器里验，这里钉不住）
  const b2 = await badTop('(x.on ? " on" : "")', '" on"');
  assert.equal(tabs(b2.TeamTabs).split(' on"').length - 1, 3, '变异体：成员 tab 也高亮成当前');
});

test('成员 tab 条：后端来的值（成员名、会话标题）当文本画；现成的 HTML 串只放面板钮上那一枚图标', async () => {
  // 对照（变异）两处放进 HTML 串：成员名、圆点那一格——判别必须逐处报出来
  selfCheck(assert);
  const E = asText(EVIL);
  const dirty = [{ sid: 'M' + EVIL, label: EVIL, tip: EVIL, dot: '', lead: false, on: false },
    { sid: 'L', label: '负责人', tip: EVIL, dot: '', lead: true, on: true }];
  const TAGS = ['button', 'span', 'svg'], ATTRS = ['class', 'data-hg-mtab', 'data-hg-team-panel', 'title'];
  const strip = (h) => h.replace(/<svg[\s\S]*?<\/svg>/g, '<svg></svg>');
  at({ teamTabs: dirty });
  const html = strip(tabs());
  assert.deepEqual(check(html, TAGS, ATTRS), [], '只有自己拼的标签与属性');
  assert.ok(html.includes('<button class="hg-mtab" data-hg-mtab="M' + E + '" title="团队成员的会话：' + E + '">'), '会话号与悬浮提示');
  assert.ok(html.includes('<span class="hg-mtab-lbl">' + E + '</span>'), '成员名');
  assert.ok(html.includes('title="负责人的会话：' + E + '"'), '负责人的悬浮提示（完整标题）');
  assert.equal(html.split(E).length - 1, 4, '会话号、成员的悬浮提示、名字、负责人的悬浮提示——每处都在、都是转义后的');
  assert.deepEqual([...TOP_JSX.matchAll(/dangerouslySetInnerHTML=\{\{ __html: ([^}]+) \}\}/g)].map((m) => m[1]), ['ICO16.users']);
  // 对照（变异）两处放进 HTML 串：成员名、拼进图标槽
  for (const [what, from, to] of [
    ['成员名', '{ className: "hg-mtab-lbl", children: x.label }', '{ className: "hg-mtab-lbl", dangerouslySetInnerHTML: { __html: x.label } }'],
    ['圆点那一格', '{ className: "hg-mtab-dot" + (x.dot ? " " + x.dot : "") }',
      '{ className: "hg-mtab-dot" + (x.dot ? " " + x.dot : ""), dangerouslySetInnerHTML: { __html: x.label } }'],
  ]) {
    const bad = await badTop(from, to);
    const out = strip(tabs(bad.TeamTabs));
    assert.match(check(out, TAGS, ATTRS).join(), /标签 img/, what + '：判别没报');
  }
});
