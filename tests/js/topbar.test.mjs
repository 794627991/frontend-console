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

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const BASE = read('harness/base.js');
const TOP = read('harness/composer/topbar.js');
const { _HG, _UI } = await web('harness/base.js');
const { TopHead, TopState } = await web('harness/composer/topbar.js');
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
    cwd: null, atts: [], quote: null, memberTag: '' });
  for (const k of Object.keys(state)) _HG[k] = state[k];
}
const head = (store = _UI) => render(createElement(TopHead, { store }));
const state = (store = _UI) => render(createElement(TopState, { store }));
const START = '<span class="hg-cwd lv-btn" data-hg-cwd="true" title="会话项目目录"></span>'
  + '<span class="hg-title" data-hg-title="true">新会话</span>';

// ---- 受管的字段 ----

test('受管的字段就是仓库初值里的那几个：每个字段读写都落在仓库这一份快照上', async () => {
  const keys = Object.keys(_UI.get());
  // 顶栏看前七个；输入卡的底部一行（composer/foot.jsx）看中间七个；输入卡的上部（composer/upper.jsx）看最后四个
  assert.deepEqual(keys, ['title', 'hdrCwd', 'busy', 'alive', 'teamMember', 'ctxRing', 'compactBase',
    'perm', 'thinkLv', 'model', 'models', 'mcpOn', 'teamBtn', 'narrow', 'cwd', 'atts', 'quote', 'memberTag']);
  assert.deepEqual([_HG.title, _HG.hdrCwd, _HG.busy, _HG.alive, _HG.teamMember, _HG.ctxRing, _HG.compactBase],
    ['新会话', '', false, false, false, null, 90], '初值');
  assert.deepEqual([_HG.perm, _HG.thinkLv, _HG.model, _HG.models, _HG.mcpOn, _HG.teamBtn, _HG.narrow],
    ['auto', null, null, null, null, null, 0], '初值');
  assert.deepEqual([_HG.cwd, _HG.atts, _HG.quote, _HG.memberTag], [null, [], null, ''], '初值');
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

test('没受管的字段照旧是普通属性：写了不惊动仓库，也不在仓库里；_HG 上照样能随手加字段', () => {
  at();
  for (const k of ['sid', 'actStart', 'attsBy', 'pop']) assert.equal(k in _UI.get(), false, k + ' 没受管');
  const seen = [];
  _UI.subscribe((s) => seen.push(s));
  _HG.pop = 'skill';
  _HG.sid = 's1';
  _HG.attsBy = {};
  assert.equal(seen.length, 0, '普通属性写了不通知');
  assert.equal(_HG.pop, 'skill');
  assert.deepEqual([_HG.attsBy, 'attsBy' in _UI.get()], [{}, false]);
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
