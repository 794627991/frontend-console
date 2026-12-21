// 技能仓库 React 化之后的视图模型与组件渲染（harness/skills/ 的 model.js 与各 .jsx）。
//
// 数据加工（首字母色块、状态条、卡片角标、空态文案、详情装配、离线包预览）都在 model.js 的
// 纯函数里，直接加载真的它来测；组件只管画，经 helpers/react-server.mjs 渲染成 HTML 串，钉
// 每一块在每种状态下的样子与探针 / 样式 / 单测找节点用的 data-sk-* 与类名。带变异对照。
// 挂载之后才做的事里只有一件在这里真跑：回首页时的滚动位置恢复（SkHome 的布局效果，react 与 useUi 换成最小桩）。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const MODEL = read('harness/skills/model.js');
const { SK_TABS, SK_TOPICS, skIconView, statusView, rowCardView, instCardView, homeView, detailBody, detailView, packView }
  = await web('harness/skills/model.js');
const { createStore } = await web('core/store.js');
const { SkRepo } = await web('harness/skills/root.js');
const { SkHome } = await web('harness/skills/home.js');
const { SkDetail } = await web('harness/skills/detail.js');
const { SkTop } = await web('harness/skills/top.js');
const { SkPackModal } = await web('harness/skills/pack.js');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 改坏一处视图模型再加载；没命中就说明对照自己失效了。 */
async function spoil(from, to) {
  const bad = MODEL.replace(from, to);
  assert.notEqual(bad, MODEL, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad, 'harness/skills/model.js');
}

const noopOn = new Proxy({}, { get: () => () => {} });

/** 每个用例自己的一座仓库（真 createStore；SK_UI 是模块级单例，测试之间互不踩）。 */
const newStore = (init) => createStore(init);

test('视图模型：首字母色块——同名同色稳定、首字母大写、尺寸与字号', () => {
  const a = skIconView('Foo Bar'), b = skIconView('Foo Bar');
  assert.equal(a.hsl, b.hsl, '同名同色（hash 稳定不闪）');
  assert.notEqual(skIconView('Foo').hsl, skIconView('Bar').hsl, '不同名不同色');
  assert.equal(a.ch, 'F');
  assert.equal(skIconView(' x ').ch, 'X', '首字母去空白再大写');
  assert.equal(skIconView('').ch, '?', '空名按 ?');
  assert.equal(a.size, 34);
  assert.equal(a.fs, 17);
  assert.equal(skIconView('n', 40).size, 40);
  assert.equal(skIconView('n', 40).fs, 20);
});

test('视图模型：状态条——三源可达性定灯色，文案带汉化档', () => {
  assert.deepEqual(statusView(null), { dot: 'bad', text: '状态未知' });
  assert.deepEqual(statusView({ ok: false }), { dot: 'bad', text: '状态未知' });
  const all = statusView({ ok: true, skills_sh: true, official: 1, jsdelivr: 1, gh_api: 1, light_model: 'glm-4' });
  assert.equal(all.dot, 'ok');
  assert.equal(all.text, 'skills.sh:通 · 下载源:3/3 · 汉化:glm-4');
  assert.equal(statusView({ ok: true, skills_sh: true, official: 0, jsdelivr: 0, gh_api: 0 }).dot, 'mid', 'skills.sh 通但下载源全挂：黄');
  assert.equal(statusView({ ok: true, skills_sh: false, official: 1, jsdelivr: 1, gh_api: 1 }).dot, 'mid', 'skills.sh 挂、下载源在：黄（发现切官方精选）');
  assert.equal(statusView({ ok: true, skills_sh: false, official: 0, jsdelivr: 0, gh_api: 0 }).dot, 'bad');
  assert.match(statusView({ ok: true, skills_sh: true }).text, /汉化:未配置/, '没配汉化档如实写');
});

test('对照（变异）：状态条的灯色不看下载源——全挂也亮绿灯', async () => {
  const bad = await spoil("const dot = r.skills_sh ? (dl ? 'ok' : 'mid') : (dl ? 'mid' : 'bad');",
    "const dot = r.skills_sh ? 'ok' : 'mid';");
  const { statusView: sv } = bad;
  assert.equal(sv({ ok: true, skills_sh: true, official: 0, jsdelivr: 0, gh_api: 0 }).dot, 'ok',
    '变异体：下载源全挂也是绿灯');
});

test('视图模型：发现页卡片——描述口径、缺省装量、安装中态（在途是一个集合）', () => {
  const v = rowCardView({ key: 'o/r/s', name: 'S', skill: 's', desc: 'english', zh_desc: '中文', source: 'skills.sh', installs: 12 }, []);
  assert.equal(v.title, 'english', '悬浮提示用英文原文（zh 补译只进描述行）');
  assert.equal(v.desc, '中文', '描述行中文补译优先');
  assert.equal(rowCardView({ key: 'o/r/s', name: 'S', source: 'x' }).installs, '-', '装量缺省写 -');
  assert.equal(v.installing, false);
  assert.equal(rowCardView({ key: 'o/r/s', name: 'S' }, ['o/r/s']).installing, true, '正在安装的那个 key：按钮禁用写「安装中…」');
  assert.equal(rowCardView({ key: 'o/r/s', name: 'S' }, ['o/r/t']).installing, false);
  // 在途是一个集合：装 A 在途时又点了装 B，A 的按钮照样禁用（各管各的）；A 装完只从集合里摘掉 A
  assert.equal(rowCardView({ key: 'o/r/a', name: 'A' }, ['o/r/a', 'o/r/b']).installing, true, 'A 还在途');
  assert.equal(rowCardView({ key: 'o/r/b', name: 'B' }, ['o/r/a', 'o/r/b']).installing, true, 'B 刚开始');
  assert.equal(rowCardView({ key: 'o/r/a', name: 'A' }, ['o/r/b']).installing, false, 'A 装完了');
});

test('对照（变异）：发现在途只认最后一个——装 A 在途时点装 B，A 的按钮复活、可以重复点', async () => {
  const bad = await spoil('installing: (instKeys || []).includes(r.key),', 'installing: !!instKeys && instKeys[instKeys.length - 1] === r.key,');
  assert.equal(bad.rowCardView({ key: 'o/r/a', name: 'A' }, ['o/r/a', 'o/r/b']).installing, false, '变异体：A 的按钮复活了');
});

test('视图模型：已安装卡片——角标、勾选、只读与操作钮', () => {
  const off = instCardView({ name: 'a', source: 'user', disabled: true }, [], {});
  assert.equal(off.off, true);
  assert.equal(off.local, true);
  assert.deepEqual(off.tags[0], { cls: 'sk-offtag', text: '已禁用' });
  assert.equal(off.ops[0].label, '启用', '禁用着的卡：按钮写「启用」');
  assert.equal(off.ops[0].off, '0');
  const on = instCardView({ name: 'a', source: 'user' }, [], {});
  assert.equal(on.ops[0].label, '禁用');
  assert.equal(on.ops[0].off, '1');
  assert.equal(on.ops[1].danger, true, '卸载钮是危险色');

  const upd = instCardView({ name: 'b', source: 'user' }, ['b'], { b: true });
  assert.equal(upd.checked, true, '勾选来自仓库的 sel 数组');
  assert.equal(upd.tags[0].cls, 'sk-updtag', '可更新角标');
  assert.equal(instCardView({ name: 'b', source: 'user' }, [], { b: false }).updDone, false, 'false 只代表查过');
  assert.equal(instCardView({ name: 'b', source: 'user', origin: 'x' }, [], { b: false }).updDone, true, '查过且没更新：「已是最新」');

  const single = instCardView({ name: 'c', source: 'market', integrity: 'single-source' }, [], {});
  assert.equal(single.ops, null, '非 user 源没有操作钮');
  assert.equal(single.ro, 'market 级只读');
  assert.equal(single.tags.find((t) => t.cls === 'sk-srctag' && t.text === '单源未验证').title,
    '只有一个下载源可达，源间一致性未经验证');
  assert.equal(instCardView({ name: 'c', source: 'market', integrity: 'user-override' }, [], {})
    .tags.some((t) => t.text === '强制覆盖'), true);
  assert.equal(single.tags.some((t) => t.text === 'market'), true, '非 user 来源角标照写');
});

test('对照（变异）：已安装卡不看验证级别——单源也当正常卡画', async () => {
  const bad = await spoil("if (s.integrity === 'single-source')\n    tags.push", 'if (false)\n    tags.push');
  const { instCardView: iv } = bad;
  assert.equal(iv({ name: 'c', source: 'market', integrity: 'single-source' }, [], {})
    .tags.some((t) => t.text === '单源未验证'), false, '变异体：单源标记没画出来');
});

test('视图模型：首页装配——话题过滤与四种网格空态', () => {
  const rows = [
    { key: 'o/r/1', name: 'A', topic: '开发工具' },
    { key: 'o/r/2', name: 'B', topic: '其他' },
    { key: 'o/r/3', name: 'C' },
  ];
  assert.equal(homeView({ rows, topic: '全部' }).grid.cards.length, 3, '「全部」不过滤');
  assert.equal(homeView({ rows, topic: '开发工具' }).grid.cards.length, 1, '按 topic 过滤');
  assert.equal(homeView({ rows, topic: '其他' }).grid.cards.length, 2, '没标 topic 的落「其他」桶：标了的加没标的两张');
  assert.equal(homeView({ rows, topic: '数据分析' }).grid.kind, 'empty', '对不上话题的一个都不列：网格给空态');
  assert.equal(homeView({ rows: [], topic: '全部', loading: true }).grid.text, '加载中…');
  assert.equal(homeView({ rows: null, topic: '全部' }).grid.text, '暂时拉不到技能列表（检查外网连通）');
  assert.equal(homeView({ rows: [], topic: '全部' }).grid.text, '没有匹配的技能');
  assert.equal(homeView({ rows, topic: '全部', sel: ['x'] }).exportN, 1);
  assert.equal(SK_TABS.length, 3);
  assert.equal(SK_TOPICS[0], '全部');
});

test('对照（变异）：首页不过滤话题——别的分类的卡也混进来', async () => {
  const bad = await spoil("const rows = (st.rows || []).filter(r => st.topic === '全部' || (r.topic || '其他') === st.topic);",
    'const rows = (st.rows || []);');
  const { homeView: hv } = bad;
  assert.equal(hv({ rows: [{ key: 'o/r/1', topic: '开发工具' }], topic: '数据分析' }).grid.cards.length, 1,
    '变异体：没按话题过滤');
});

test('视图模型：详情装配——头、趋势、术语、操作钮', async () => {
  const d = {
    key: 'o/r/s', name: 'S', desc: 'english', md: '# body', owner: 'o', repo: 'r', installs: 7,
    weekly: [3, 9, 1], glossary: { a: '甲', b: '乙' },
  };
  const v = detailView(d, false, false, []);
  assert.equal(v.foot, 'o/r');
  assert.equal(v.installs, 7);
  assert.deepEqual(v.trend.bars.map((b) => b.h), [13, 40, 8], '峰值 40px、其余按比例、下限 8px');
  assert.match(v.trend.num, /近周 1 · 峰值 9/);
  assert.equal(v.glossRows.length, 2);
  assert.equal(v.review, true, '有术语就有校阅块');
  assert.equal(v.ops[0].label, '翻译正文', '没有译文：第一颗钮是「翻译正文」');
  assert.equal(v.ops[1].label, '安装', '没装过：主钮是「安装」');
  assert.equal(detailView(d, false, false, [], true).ops[1].label, '重装', '装过同名技能：主钮是「重装」');
  assert.ok(v.ops[1].attrs['data-sk-do-install'] === '', '主钮带找节点属性');
  // 对照（变异）：装没装过都不说「重装」
  const noRe = await spoil("label: installed ? '重装' : '安装',", "label: '安装',");
  assert.equal(noRe.detailView(d, false, false, [], true).ops[1].label, '安装', '变异体：装过的也说「安装」');

  const local = detailView({ key: 'local:x', name: 'X', dir: 'D:\\skills\\x', local: true, md: '# x' }, false, false, []);
  assert.equal(local.foot, '本地 · x', '本地目录取末段');
  assert.equal(local.installs, null);
  assert.equal(local.trend, null, '本地没有周趋势');
  assert.equal(local.ops[1].label, '卸载');

  const zh = detailView({ ...d, body_zh: '译文' }, true, false, []);
  assert.equal(zh.ops[0].label, '看英文', '译文态：钮是「看英文」');
  assert.equal(zh.reviewTitle, '安装前校阅（中文译文）');
  assert.equal(detailView({ ...d, body_zh: '译文' }, false, false, []).ops[0].label, '看中文');
  assert.equal(detailView(d, false, true, []).ops[0].label, '翻译中…');
  assert.equal(detailView(d, false, true, []).ops[0].busy, true);
  assert.equal(detailView({ ...d, desc: '有描述' }, false, false, []).ops[1].label, '安装', '有描述不等于装过：主钮仍是「安装」');
  assert.equal(detailView(d, false, false, ['o/r/s']).ops[1].busy, true, '重装在途：主钮禁用写「安装中…」');
  assert.equal(detailBody(d, false), '# body');
  assert.equal(detailBody({ ...d, body_zh: '译文' }, true), '译文');
  assert.equal(detailBody({ key: 'k' }, true), '', '没有 md 时空串');
  // 在途是一个集合：详情页的主钮只看自己在不在里面
  assert.equal(detailView({ ...d, key: 'o/r/b' }, false, false, ['o/r/a', 'o/r/b']).ops[1].busy, true, 'B 刚开始');
  assert.equal(detailView({ ...d, key: 'o/r/b' }, false, false, ['o/r/a']).ops[1].busy, false, '在途的只有 A：B 的主钮不禁用');
  // 对照（变异）：详情的在途只认集合里的第一个
  const bad = await spoil('busy: (instKeys || []).includes(d.key),', 'busy: !!instKeys && instKeys[0] === d.key,');
  assert.equal(bad.detailView({ ...d, key: 'o/r/b' }, false, false, ['o/r/a', 'o/r/b']).ops[1].busy, false,
    '变异体：B 在途，主钮却可以点');
});

test('视图模型：离线包预览——冲突标记与总开关', () => {
  const v = packView({ token: 't', skills: [{ name: 'a' }, { name: 'b', conflict: true }] });
  assert.deepEqual(v.rows, [{ name: 'a', conflict: false }, { name: 'b', conflict: true }]);
  assert.equal(v.anyConflict, true);
  assert.equal(packView({ skills: [] }).anyConflict, false);
  assert.deepEqual(packView(null).rows, []);
});

// ---- 组件渲染 ----

test('渲染：安装在途是一个集合——装 A 在途时，B 的安装钮不禁用，A 的照常禁用', () => {
  const on = { ...noopOn, md: (s) => s };
  const store = newStore({
    view: 'detail', detErr: null, detWait: null, detZh: false, zhBusy: false, instKeys: ['o/r/a'],
    det: { key: 'o/r/b', name: 'B', md: '# b' },
  });
  assert.doesNotMatch(render(createElement(SkDetail, { store, on })), /data-sk-do-install[^>]*disabled/, 'B 没在途：主钮可以点');
  store.set({ det: { key: 'o/r/a', name: 'A', md: '# a' } });
  const html = render(createElement(SkDetail, { store, on }));
  assert.match(html, /data-sk-do-install[^>]*disabled/, 'A 在途：主钮禁用');
  assert.match(html, /安装中…/);
  // 首页的发现卡同理
  const home = newStore({
    view: 'home', tab: 'top', topic: '全部', loading: false, inst: [], sel: [], updates: {}, instKeys: ['o/r/a'],
    rows: [{ key: 'o/r/a', name: 'A' }, { key: 'o/r/b', name: 'B' }],
  });
  const cards = render(createElement(SkHome, { store: home, on: noopOn }));
  const card = (k) => {
    const a = cards.indexOf('data-sk-install="' + k + '"');
    return cards.slice(cards.lastIndexOf('<button', a), cards.indexOf('</button>', a));
  };
  assert.match(card('o/r/a'), /disabled/, 'A 在途：禁用');
  assert.doesNotMatch(card('o/r/b'), /disabled/, 'B 没在途：可以点');
});

test('渲染：首页——已安装区、导出钮的计数与禁用、chips 的 on 态、找节点的 data-*', () => {
  const store = newStore({
    view: 'home', tab: 'trending', topic: '全部', loading: false,
    rows: [{ key: 'o/r/s', name: 'S', desc: 'english', source: 'skills.sh', installs: 12 }],
    inst: [{ name: 'installed-a', source: 'user', disabled: false },
           { name: 'market-b', source: 'market' }],
    sel: [], updates: {}, instKeys: [],
  });
  const html = render(createElement(SkHome, { store, on: noopOn }));
  assert.match(html, /已安装 2/);
  assert.match(html, /data-sk-export[^>]*disabled/, '没勾选：导出钮禁用');
  assert.match(html, /导出离线包\(0\)/);
  assert.match(html, /data-sk-updates/);
  assert.match(html, /installed-a/, '已安装卡照名字画');
  assert.match(html, /data-sk-local="installed-a"/, 'user 源的卡可点开本地详情');
  assert.match(html, /market 级只读/);
  assert.match(html, /data-sk-tab="trending"/);
  assert.match(html, /class="sk-chip on" data-sk-tab="trending"/, '当前榜单标签有 on');
  assert.match(html, /data-sk-key="o\/r\/s"/);
  assert.match(html, /data-sk-install="o\/r\/s"/);
  assert.match(html, /english/);
});

test('渲染：导出计数跟着勾选走、安装中按钮禁用', () => {
  const store = newStore({
    view: 'home', tab: 'top', topic: '全部', loading: false,
    inst: [{ name: 'a', source: 'user' }], sel: ['a'],
    rows: [{ key: 'o/r/s', name: 'S' }], instKeys: ['o/r/s'], updates: {},
  });
  const html = render(createElement(SkHome, { store, on: noopOn }));
  assert.match(html, /导出离线包\(1\)/);
  assert.doesNotMatch(html, /data-sk-export[^>]*disabled/, '勾选了：导出钮可用');
  assert.match(html, /data-sk-sel="a"[^>]*checked/, '勾选态来自仓库');
  assert.match(html, /安装中…/);
  assert.match(html, /data-sk-install="o\/r\/s"[^>]*disabled/);
});

test('渲染：详情——正文经 on.md 上屏、操作钮的 data-*、空态与失败占位', () => {
  const store = newStore({
    view: 'detail', det: null, detWait: '加载详情…', detErr: null, detZh: false, zhBusy: false, instKeys: [],
  });
  const mdCalls = [];
  const on = { ...noopOn, md: (src) => { mdCalls.push(src); return '<p>渲染好的正文</p>'; } };
  assert.match(render(createElement(SkDetail, { store, on })), /加载详情…/, '在途占位');
  store.set({ detWait: null, detErr: '详情拉取失败' });
  assert.match(render(createElement(SkDetail, { store, on })), /详情拉取失败/, '失败占位');
  store.set({
    detErr: null,
    det: { key: 'o/r/s', name: 'S', desc: 'english', md: '# 正文', owner: 'o', repo: 'r', installs: 7, weekly: [3] },
  });
  const html = render(createElement(SkDetail, { store, on }));
  assert.match(html, /data-sk-zh/, '中英切换钮');
  assert.match(html, /data-sk-do-install/, '重装钮');
  assert.match(html, /<p>渲染好的正文<\/p>/, 'markdown 渲染出口上屏');
  assert.deepEqual(mdCalls, ['# 正文'], '正文源传给渲染出口');
  assert.match(html, /周安装趋势/);
});

test('渲染：详情的中英切换与翻译在途', () => {
  const store = newStore({
    view: 'detail', detErr: null, detWait: null, detZh: true, zhBusy: false, instKeys: [],
    det: { key: 'local:x', name: 'X', local: true, md: '# x', body_zh: '译文' },
  });
  const html = render(createElement(SkDetail, { store, on: { ...noopOn, md: (s) => '<p>' + s + '</p>' } }));
  assert.match(html, /看英文/);
  assert.match(html, /data-sk-uninstall="X"/, '本地详情给卸载钮');
  assert.doesNotMatch(html, /data-sk-do-install/);
  assert.match(html, /安装前校阅（中文译文）/, '译文态有校阅块标题');
  store.set({ detZh: false, zhBusy: true, det: { key: 'local:x', name: 'X', local: true, md: '# x' } });
  const busy = render(createElement(SkDetail, { store, on: { ...noopOn, md: (s) => s } }));
  assert.match(busy, /翻译中…/);
  assert.match(busy, /data-sk-zh=""/, 'zh 钮上的找节点属性还在');
});

// 回首页的滚动恢复要等列表挂出来之后才有效（#skBody 是第一个区块的父节点，视图切换中不换）：服务端渲染不跑挂载之后的事，
// 这里把 react 与 useUi 换成最小桩，直接调组件、手动跑它登记的布局效果。
const STUB_HOOKS = 'const fx = [];\nexport const useLayoutEffect = (fn) => { fx.push(fn); };\nexport const useRef = (v) => ({ current: v });\nexport const effects = () => fx.splice(0);\n';
const STUB_UI = 'export const useUi = (store, key) => store.get()[key];\n';
const dataUrl = (code) => 'data:text/javascript;base64,' + Buffer.from(code).toString('base64');
const HOME_SRC = read('harness/skills/home.js');
const SCROLL_LINE = 'if (body) body.scrollTop = homeAt ? homeAt.top : 0;';
const stubbed = (src, tail) => src.replace('from "react";', 'from ' + JSON.stringify(dataUrl(STUB_HOOKS)) + ';')
  .replace('from "../useui.js";', 'from ' + JSON.stringify(dataUrl(STUB_UI)) + ';') + '\n// ' + tail + '\n';

test('回首页：列表挂出来之后把滚动位置恢复到 homeAt.top；没有记录（头一回进首页）就从顶上开始', async () => {
  assert.ok(HOME_SRC.includes('from "react";') && HOME_SRC.includes('from "../useui.js";'), '对照的基准串过时了');
  assert.ok(HOME_SRC.includes(SCROLL_LINE), '对照的基准串过时了');
  const hooks = await import(dataUrl(STUB_HOOKS));
  const mount = async (src, tail) => (await loadSource(stubbed(src, tail), 'harness/skills/home.js')).SkHome;
  const run = (Comp, homeAt) => {
    const store = newStore({
      view: 'home', tab: 'top', topic: '全部', loading: false, inst: [], sel: [], updates: {}, instKeys: [], homeAt,
    });
    const tree = Comp({ store, on: noopOn });
    // 带引用的是第一个区块：引用对象就是布局效果里取父节点的入口
    const sec = tree.props.children.find((n) => n && n.props.ref);
    const body = { scrollTop: 999 };
    sec.props.ref.current = { parentElement: body };
    hooks.effects().forEach((fn) => fn());
    return body.scrollTop;
  };
  const SkHomeStub = await mount(HOME_SRC, 'home-scroll');
  assert.equal(run(SkHomeStub, { top: 120 }), 120, '恢复到点进详情前的位置');
  assert.equal(run(SkHomeStub, { top: 0 }), 0, '点进前就在顶上：回到顶上');
  assert.equal(run(SkHomeStub, null), 0, '没有记录：从顶上开始');
  // 对照（变异）：布局效果里不碰滚动位置
  const bad = await mount(HOME_SRC.replace(SCROLL_LINE, 'void 0;'), 'home-scroll-bad');
  assert.equal(run(bad, { top: 120 }), 999, '变异体：滚动位置没恢复');
  // 宿主这一头：每次回首页都换一个新的 homeAt（位置相同也重做一次），列表挂出来之前不自己去碰滚动位置
  const HOST = read('harness/skills.js');
  assert.ok(HOST.includes('homeAt: { top: SK.homeScroll || 0 }'), 'skShowHome 每次回首页换一个新的 homeAt');
  assert.doesNotMatch(HOST, /import \{ raf \} from/, '回首页不再排下一帧');
});

test('渲染：顶栏——状态条、源下拉、搜索框与文件输入', () => {
  const store = newStore({
    status: { dot: 'ok', text: 'skills.sh:通 · 下载源:3/3 · 汉化:glm-4' },
    srcOpts: [{ id: 'smart', name: '智能' }], srcMode: 'smart',
  });
  const top = render(createElement(SkTop, { store, on: noopOn }));
  assert.match(top, /dot ok/);
  assert.match(top, /skills\.sh:通 · 下载源:3\/3 · 汉化:glm-4/);
  assert.match(top, /data-sk-back/);
  assert.match(top, /data-sk-import/);
  assert.match(top, /id="skFile"/);
  assert.match(top, /id="skSearch"/);
  assert.match(top, /<option[^>]*value="smart"/, '源下拉的选项');
  assert.doesNotMatch(top, /源…/, '拉到选项后占位项换掉');

  store.set({ status: null, srcOpts: [], srcMode: '' });
  const empty = render(createElement(SkTop, { store, on: noopOn }));
  assert.ok(empty.includes('<option value="" selected="">源…</option>'), '还没拉到选项：下拉写「源…」');
  assert.doesNotMatch(empty, /dot /, '状态没到：不画灯');
});

test('渲染：离线包模态——冲突提示、覆盖开关的禁用与取消钮', () => {
  const store = newStore({ pack: { token: 't', skills: [{ name: 'a' }, { name: 'b', conflict: true }] }, packBusy: false });
  const pack = render(createElement(SkPackModal, { store, on: noopOn }));
  assert.match(pack, /离线包导入预览/);
  assert.match(pack, /已装·将覆盖/);
  assert.match(pack, /勾选「覆盖已装」才会替换同名技能，否则跳过/, '有冲突才画提示');
  assert.doesNotMatch(pack, /data-sk-ow[^>]*disabled/, '有冲突：覆盖开关可用');
  assert.match(pack, /data-sk-pack-go/);
  assert.match(pack, /data-sk-pack-cancel/);

  store.set({ pack: { token: 't', skills: [{ name: 'a' }] } });
  const pack2 = render(createElement(SkPackModal, { store, on: noopOn }));
  assert.doesNotMatch(pack2, /勾选「覆盖已装」/, '没冲突不画提示');
  assert.match(pack2, /data-sk-ow[^>]*disabled/, '没冲突：覆盖开关禁用');

  store.set({ packBusy: true });
  const busy = render(createElement(SkPackModal, { store, on: noopOn }));
  assert.match(busy, /data-sk-pack-go[^>]*disabled/, '安装所选在途：按钮禁用');
});

test('渲染：面板根——视图切换与模态挂载', () => {
  const store = newStore({
    view: 'home', pack: null, rows: null, loading: false, inst: [], sel: [], updates: {},
    status: null, srcOpts: [], srcMode: '',
  });
  const home = render(createElement(SkRepo, { store, on: noopOn }));
  assert.match(home, /SkillHub 发现/);
  assert.match(home, /id="skBody"/, '面板体容器由根装配');
  assert.doesNotMatch(home, /离线包导入预览/, '模态关着不画');
  store.set({ view: 'detail', detErr: null, detWait: '读取本地技能…', det: null });
  const detail = render(createElement(SkRepo, { store, on: noopOn }));
  assert.match(detail, /读取本地技能…/);
  assert.doesNotMatch(detail, /SkillHub 发现/, '详情视图不画首页');
});
