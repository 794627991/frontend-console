// 输入卡上的弹层、斜杠菜单、@ 引用下拉、输入框衬底，以及两个模态与容量卡的视图模型：界面全是 React 组件按界面状态画的
//（web/js/harness/pop/ 下的组件与 composer/overlay.jsx），会话页只往状态里写、点了经入口表回来。
//
// 四层：
//   · 视图模型（composer/model.js）：模型菜单的分组与「当前在用」、子代理模型面板、容量卡、@ 下拉的排法、衬底的切片——
//     直接加载真的模块
//   · 组件：对着样本渲染成 HTML 串（helpers/react-server.mjs，挂载之后的事一件不跑）；类名与 data-* 不随画法变
//   · 弹层的开合（input-fx.js 的 openPop / closePop）：看界面状态——它们所在模块的依赖链顶层就摸界面，
//     所以和下面一样从源码切出来放进 vm 跑
//   · 会话页的接线：弹层里点了哪一项（main.js 的 popPick）、斜杠菜单的筛选与上下键（chatctl.js 的
//     slashMenuUpdate / handleSlashKey）从源码切出来放进 vm 真跑，请求、横幅、各动作全给替身
// 纯函数与切出来的真函数每条带变异对照（把源码改坏一处再跑，对应断言必须红）。挂载之后才成立的事：模态的壳、弹层的壳
// （提交之后定位、document 上的「点外面关掉」、尺寸观察）与容量卡的重贴——react 换成最小桩、手动跑效果，真跑；其余组件里
// 「事件交回宿主、不自己改状态」这类钉源码。弹层贴着锚点开的位置（pop/pos.js 的 popPos）与 MCP 弹层在 mcp-pop.test.mjs。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { loadSource, web } from './helpers/load-web.mjs';
import { mutant, readWeb, tick } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { Target } from './helpers/fake-dom.mjs';

const MODEL_SRC = readWeb('harness/composer/model.js').replace(/\r\n/g, '\n');
const FX_SRC = readWeb('harness/input-fx.js').replace(/\r\n/g, '\n');
const MAIN = readWeb('harness/main.js').replace(/\r\n/g, '\n');
const CHAT = readWeb('harness/chatctl.js').replace(/\r\n/g, '\n');
const MODEL = await web('harness/composer/model.js');
const { PopLayer } = await web('harness/pop/layer.js');
const { PopItem } = await web('harness/pop/items.js');
const { PermPop } = await web('harness/pop/perm.js');
const { ThinkPop } = await web('harness/pop/think.js');
const { ModelPop } = await web('harness/pop/model.js');
const { SkillPop } = await web('harness/pop/skill.js');
const { ProjPop } = await web('harness/pop/proj.js');
const { SlashPop } = await web('harness/pop/slash.js');
const { MentionDrop } = await web('harness/pop/mention.js');
const { InputOverlay } = await web('harness/composer/overlay.js');
const { SubagentCfg } = await web('harness/pop/subagent.js');
const { RosterEditor } = await web('harness/pop/roster.js');
const { CtxCard } = await web('harness/pop/ctxcard.js');
const { createStore } = await web('core/store.js');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 从源码里切出一个函数（到行首的右花括号为止；indent 是它的缩进）。 */
const cutFn = (src, sig, indent = '') => {
  const a = src.indexOf(sig);
  assert.ok(a >= 0, '源码里找不到 ' + sig);
  return src.slice(a, src.indexOf('\n' + indent + '}\n', a) + indent.length + 3);
};
const draw = (Comp, fields, on = {}) => render(createElement(Comp, { store: createStore(fields), on }));
/** vm 那边造出来的对象原型跟这边不一样：化成本 realm 的普通值再比。 */
const plain = (v) => JSON.parse(JSON.stringify(v));
const NOOP = { popPick() {}, skillDesc: () => '', mentionPick() {}, overlayEl() {}, mcpPoll() {}, mcpSheet() {} };
/** 视图模型改坏一处再加载（同样的源码落同一个 data: 地址会吃缓存，缀个尾注）。 */
const badModel = (from, to) =>
  loadSource(mutant(MODEL_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/composer/model.js');
/** 弹层开关的替身场地：切出来的两条函数放进 vm（它们只认 _HG）。patch 是 [原串, 改坏后的串]。 */
function popRig(patch) {
  const OPEN = cutFn(FX_SRC, 'function closePop() {', '  ') + '\n' + cutFn(FX_SRC, 'function openPop(kind, anchor) {', '  ');
  const ctx = { _HG: {} };
  vm.createContext(ctx);
  vm.runInContext((patch ? mutant(OPEN, patch[0], patch[1]) : OPEN) + '\nthis.api = { openPop, closePop };', ctx);
  return ctx;
}

// ---------------------------------------------------------------- 视图模型

test('modelMenuView：按方案分组，组头带不带「默认方案」、不止一个方案才画组头；每一行带它属于哪个方案', async () => {
  const models = { default: 'a1', groups: [
    { name: '智谱', active: true, models: [{ id: 'a1', ctx: 1000000, default: true }, { id: 'a2', ctx: 256000 }] },
    { name: 'Kimi', active: false, models: [{ id: 'k1', ctx: 1310720 }] },
    { name: '空的', active: false, models: [] },
  ] };
  const v = MODEL.modelMenuView(models, 'a2', '');
  assert.deepEqual([v.multi, v.groups.map((g) => g.name)], [true, ['智谱', 'Kimi']], '空方案不列');
  assert.deepEqual(v.groups[0], { name: '智谱', active: true, models: [
    { id: 'a1', conn: '智谱', on: false, win: '1M', def: true }, { id: 'a2', conn: '智谱', on: true, win: '256K', def: false }] });
  assert.deepEqual(v.groups[1].models, [{ id: 'k1', conn: 'Kimi', on: false, win: '1.25M', def: false }]);
  // 同名模型好几家都有：只有会话用的那一家的那一行算「当前在用」
  const same = { groups: [{ name: '甲', active: true, models: [{ id: 'x' }] }, { name: '乙', active: false, models: [{ id: 'x' }] }] };
  assert.deepEqual(MODEL.modelMenuView(same, 'x', '').groups.map((g) => g.models[0].on), [true, false], '没选过方案 = 默认方案');
  assert.deepEqual(MODEL.modelMenuView(same, 'x', '乙').groups.map((g) => g.models[0].on), [false, true]);
  // 后端没给分组：平铺成没有名字的一组；模型表没读到：空
  const flat = MODEL.modelMenuView({ models: ['m1', 'm2'], default: 'm2' }, 'm2', '');
  assert.deepEqual([flat.multi, flat.groups[0].models], [false, [
    { id: 'm1', conn: '', on: false, win: '', def: false }, { id: 'm2', conn: '', on: true, win: '', def: true }]]);
  assert.deepEqual([MODEL.modelMenuView(null, null, '').groups, MODEL.modelMenuView({ groups: [] }, null, '').groups], [[], []]);
  // 对照（变异）：「当前在用」只比模型名、不看属于哪个方案
  const bad = await badModel("_hgModelIsCurrent(groups, g.name, m.id, cur, vendor || '')", 'm.id === cur');
  assert.deepEqual(bad.modelMenuView(same, 'x', '乙').groups.map((g) => g.models[0].on), [true, true], '变异体：两家的同名模型都算当前');
});

test('subagentView：当前那一句如实说；方案下拉只在不止一个方案时给、第一项是默认方案；配置值不在表里也留作选项', () => {
  const init = { is_default: false, name: 'Kimi', models: ['k1'], chosen: '旧模型', fallback: 'k-fb', subagent: 'k1[1M]', default_model: 'k0' };
  const v = MODEL.subagentView(init, '', '智谱', ['智谱', 'Kimi', '豆包']);
  assert.deepEqual([v.scoped, v.scopeName, v.cur, v.viewing], [true, 'Kimi', '旧模型', 'Kimi']);
  assert.equal(v.curTxt, '指定 旧模型，实际按 k1[1M] 派发', '指定的不在这一家表里：说清实际按哪个派发');
  assert.deepEqual(v.options.map((o) => o.id), ['', 'k1', '旧模型']);
  assert.equal(v.options[0].text, '默认（k-fb）');
  assert.deepEqual(v.vendors, [{ id: '智谱', text: '默认方案 · 智谱' }, { id: 'Kimi', text: 'Kimi' }, { id: '豆包', text: '豆包' }]);
  assert.equal(v.defaultModel, 'k0');
  // 默认方案、没指定：跟着方案自带的档位；没有 fallback 就是跟随主会话
  const d = MODEL.subagentView({ is_default: true, models: [], fallback: 'fb' }, '智谱', '智谱', ['智谱']);
  assert.deepEqual([d.scoped, d.curTxt, d.vendors, d.viewing], [false, '没指定，用方案自带的 fb', [], '智谱']);
  assert.equal(MODEL.subagentView({}, '', '', []).curTxt, '没指定，跟随主会话模型');
  assert.equal(MODEL.subagentView({}, '', '', []).defaultModel, '未设置');
  assert.equal(MODEL.subagentView({ chosen: 'a', subagent: 'a[1M]' }, '', '', []).curTxt, '指定 a', '同一个模型只差窗口后缀：不用多说');
});

test('ctxCardView：百分比只按已进入上下文的算；分母未知不出百分比；估值只在旁注；判色与圆环同口径', async () => {
  const tps = { last: 42, all: 1200, sub: 800, hit: 63, liveToks: 3000 };
  const v = MODEL.ctxCardView({ used: 427300, max: 1000000 }, 90, true, tps);
  assert.deepEqual([v.head, v.pct, v.barCol, v.hit, v.bits, v.est],
    ['427.3K/1M（42%）', 42.73, 'var(--accent)', '63%', '思考中… · 最近 42 tok/s · 累计输出 1.2K · 子代理 800', '生成中 +3.0K（估值，不计入上方）']);
  // 显示用向下取整：99.5% 不能看起来像 100%；判色用四舍五入：95 起红、预警线起橙
  assert.equal(MODEL.ctxCardView({ used: 995000, max: 1000000 }, 90, false, {}).head, '995.0K/1M（99%）');
  assert.equal(MODEL.ctxCardView({ used: 995000, max: 1000000 }, 90, false, {}).barCol, 'var(--neon-red, #e06c75)');
  assert.equal(MODEL.ctxCardView({ used: 850000, max: 1000000 }, 90, false, {}).barCol, 'var(--neon-orange, #d29922)');
  assert.equal(MODEL.ctxCardView({ used: 720000, max: 1000000 }, 75, false, {}).barCol, 'var(--neon-orange, #d29922)', '方案把压缩线设在 75：预警线落到 70');
  assert.equal(MODEL.ctxCardView({ used: 720000, max: 1000000 }, 90, false, {}).barCol, 'var(--accent)', '同一个用量按默认的 90 还没到预警线');
  assert.equal(MODEL.ctxCardView({ used: 850000, max: 1000000 }, 90, false, {}).est, '', '不忙：没有估值');
  // 分母未知 / 真值还没到
  assert.deepEqual([MODEL.ctxCardView({ used: 0, max: 0 }, 90, false, null).head, MODEL.ctxCardView({ used: 0, max: 1000000 }, 90, false, null).head,
    MODEL.ctxCardView(null, 90, false, null).hit, MODEL.ctxCardView(null, 90, false, null).bits],
  ['等待窗口 · 分母将由后端补', '首轮回复后统计', '—', '']);
  assert.deepEqual([MODEL.ctxCardFmt(1500000), MODEL.ctxCardFmt(20480), MODEL.ctxCardFmt(512), MODEL.ctxCardFmt(0)], ['1.5M', '20.5K', '512', '0']);
  // 对照（变异）四处：显示四舍五入、预警线写死、不忙也给估值、估值混进百分比
  const at = "ctxCardFmt(used) + '/' + _hgWinTag(max) + '（' + Math.floor(pct) + '%）'";
  assert.equal((await badModel(at, at.replace('Math.floor(pct)', 'Math.round(pct)')))
    .ctxCardView({ used: 995000, max: 1000000 }, 90, false, {}).head, '995.0K/1M（100%）', '变异体：99.5% 显示成 100%');
  const line = "barCol: band >= 95 ? 'var(--neon-red, #e06c75)'\n      : band >= _hgWarnPct(max, base)";
  assert.equal((await badModel(line, line.replace('_hgWarnPct(max, base)', '90')))
    .ctxCardView({ used: 720000, max: 1000000 }, 75, false, {}).barCol, 'var(--accent)', '变异体：压缩线设低了预警线不跟着落');
  assert.equal((await badModel('(busy && t.liveToks) || 0', 't.liveToks || 0'))
    .ctxCardView({ used: 1000, max: 1000000 }, 90, false, { liveToks: 3000 }).est, '生成中 +3.0K（估值，不计入上方）', '变异体：不忙也说生成中');
  assert.equal((await badModel(at, at.replace("ctxCardFmt(used) + '/'", "ctxCardFmt(used + est) + '/'")))
    .ctxCardView({ used: 427300, max: 1000000 }, 90, true, { liveToks: 3000 }).head, '430.3K/1M（42%）', '变异体：用量把估值加进去了');
});

test('overlaySegs：长的路径先匹配、路径里的正则元字符按字面匹配；@ 记号里面不再找路径', async () => {
  const segs = MODEL.overlaySegs('D:/w/a.js D:/w/a.js.map', ['D:/w/a.js', 'D:/w/a.js.map'], []);
  assert.deepEqual(segs, [{ t: 'D:/w/a.js', k: 'file' }, { t: ' ', k: '' }, { t: 'D:/w/a.js.map', k: 'file' }]);
  const mark = [{ start: 0, end: 10 }];
  assert.deepEqual(MODEL.overlaySegs('@D:/w/a.js x', ['D:/w/a.js'], mark),
    [{ t: '@D:/w/a.js', k: 'post' }, { t: ' x', k: '' }], '记号罩住的那一段是一整块，不在里面找路径');
  assert.deepEqual(MODEL.overlaySegs('看 @审核 说', [], [{ start: 2, end: 5 }]),
    [{ t: '看 ', k: '' }, { t: '@审核', k: 'post' }, { t: ' 说', k: '' }]);
  assert.deepEqual(MODEL.overlaySegs('', null, null), []);
  // 对照（变异）两处：短的路径先匹配、记号里面也找路径
  const shortFirst = await badModel('b.length - a.length', 'a.length - b.length');
  assert.deepEqual(shortFirst.overlaySegs('D:/w/a.js D:/w/a.js.map', ['D:/w/a.js', 'D:/w/a.js.map'], []).map((s) => s.t),
    ['D:/w/a.js', ' ', 'D:/w/a.js', '.map'], '变异体：长的路径被短的切碎');
  const inMark = await badModel("out.push({ t: text.slice(m.start, m.end), k: 'post' });", "push(text.slice(m.start, m.end), 'post', out);");
  assert.ok(inMark.overlaySegs('@D:/w/a.js x', ['D:/w/a.js'], mark).some((s) => s.k === 'file'), '变异体：记号里面也衬了文件底色');
});

// ---------------------------------------------------------------- 组件

test('弹层的壳：没开不画；开了哪一种，外层的类名就是哪一种、里面是它的内容', () => {
  assert.equal(draw(PopLayer, { pop: null, popAnchor: null }, NOOP), '');
  assert.equal(draw(PopLayer, { pop: '没这一种', popAnchor: null }, NOOP), '');
  const perm = draw(PopLayer, { pop: 'perm', popAnchor: null, perm: 'confirm' }, NOOP);
  assert.match(perm, /^<div class="hg-pop perm">/);
  assert.ok(perm.includes('权限（对新会话生效）') && perm.includes('data-perm="confirm"'));
  assert.match(draw(PopLayer, { pop: 'slash', popAnchor: null }, NOOP), /^<div class="hg-pop slash">/);
  // 点外面关掉、点选交回宿主：都经入口表（组件不认识会话页）
  const src = readWeb('harness/pop/layer.jsx');
  assert.match(src, /if \(!on\.popKeep\(e\.target\)\) on\.popClose\(\);/);
  // 弹层的项是按钮，按下不抢焦点（斜杠菜单开着时上下键还要落在输入框上）
  const item = render(createElement(PopItem, { attrs: { 'data-x': '1' }, on: true, name: '名字', subs: ['甲', '', '乙'], pick() {} }));
  assert.equal(item, '<button type="button" class="hg-pop-item on" data-x="1"><b>名字</b><span>甲</span><span>乙</span></button>');
  assert.match(src + readWeb('harness/pop/items.jsx'), /onMouseDown=\{\(e\) => e\.preventDefault\(\)\}/);
});

test('权限、思考、项目目录、技能四个弹层：当前项染强调色，每一项带探针找节点用的 data-*', () => {
  const perm = draw(PermPop, { perm: 'confirm' }, NOOP);
  assert.ok(perm.includes('<button type="button" class="hg-pop-item" data-perm="auto"><b>自动执行</b><span>工具直接执行</span></button>'));
  assert.ok(perm.includes('<button type="button" class="hg-pop-item on" data-perm="confirm"><b>变更前确认</b><span>写文件/改状态前弹卡片确认</span></button>'));
  const think = draw(ThinkPop, { thinkLv: 'high' }, NOOP);
  assert.ok(think.includes('class="hg-pop-item" data-think=""><b>默认</b><span>CLI 自主决定</span>'));
  assert.ok(think.includes('class="hg-pop-item on" data-think="high"><b>高</b><span>20K tokens</span>'));
  assert.equal((think.match(/data-think=/g) || []).length, 5, '默认一档加四个等级');
  const proj = draw(ProjPop, { cwd: 'D:/b', cwdHist: ['D:/b', 'D:/a'] }, NOOP);
  assert.ok(proj.includes('<button type="button" class="hg-pop-item on" data-dir="D:/b"><b>b</b><span>D:/b</span></button>'));
  assert.ok(proj.includes('<button type="button" class="hg-pop-item" data-dir="D:/a"><b>a</b><span>D:/a</span></button>'));
  assert.ok(proj.includes('data-dir="__browse__"><b>浏览其他目录…</b>'), '末尾一项是浏览');
  assert.ok(draw(ProjPop, { cwd: null, cwdHist: [] }, NOOP).includes('还没有选择过项目目录'));
  const calls = [];
  const skill = draw(SkillPop, { skills: [{ name: 'review', desc: 'd' }, { name: '代码' }] },
    { ...NOOP, skillDesc: (s, n) => { calls.push([s.name, n]); return s.name + '的说明'; } });
  assert.ok(skill.includes('<button type="button" class="hg-pop-item" data-skill="review"><b>/review</b><span>review的说明</span></button>'));
  assert.deepEqual(calls, [['review', 60], ['代码', 60]], '说明问宿次要、截到 60');
  assert.ok(draw(SkillPop, { skills: null }, NOOP).includes('未发现技能'));
});

test('模型弹层：按方案分组、不止一个方案画组头、「当前在用」那一行带 on、条目带 data-model 与 data-conn', () => {
  const models = { default: 'a1', groups: [
    { name: '智谱', active: true, models: [{ id: 'a1', ctx: 1000000, default: true }, { id: 'a2', ctx: 256000 }] },
    { name: 'Kimi', active: false, models: [{ id: 'k1', ctx: 1310720 }] }] };
  const html = draw(ModelPop, { models, model: 'a2', vendor: '' }, NOOP);
  assert.ok(html.includes('<div class="hg-pop-group">智谱<span>默认方案</span></div>'), html);
  assert.ok(html.includes('<div class="hg-pop-group">Kimi</div>'), '不是默认方案：组头不带补充字');
  assert.ok(html.includes('<button type="button" class="hg-pop-item on" data-model="a2" data-conn="智谱"><b>a2</b><span>256K 窗口</span></button>'));
  assert.ok(html.includes('<button type="button" class="hg-pop-item" data-model="a1" data-conn="智谱"><b>a1</b><span>1M 窗口</span><span>默认</span></button>'));
  assert.ok(html.includes('data-model="k1" data-conn="Kimi"><b>k1</b><span>1.25M 窗口</span>'));
  assert.ok(!draw(ModelPop, { models: { models: ['m'], default: 'm' }, model: 'm', vendor: '' }, NOOP).includes('hg-pop-group'), '只有一个方案：不画组头');
  assert.ok(draw(ModelPop, { models: null, model: null, vendor: '' }, NOOP).includes('读取 settings.json 模型映射失败'));
});

test('斜杠菜单：内建命令在前技能在后、选中项带 on、技能项的说明问宿主；脚注在列表外', () => {
  const list = [{ slash: 'model', desc: '换模型' }, { skill: 'review', desc: 'Review code' }];
  const calls = [];
  const html = draw(SlashPop, { slash: { list, sel: 1 } }, { ...NOOP, skillDesc: (s, n) => { calls.push(n); return '审查'; } });
  assert.ok(html.startsWith('<div class="hg-pop-list">'));
  assert.ok(html.includes('<button type="button" class="hg-pop-item" data-i="0"><b>/model</b><span>换模型</span></button>'));
  assert.ok(html.includes('<button type="button" class="hg-pop-item on" data-i="1"><b>/review</b><span>审查</span></button>'));
  assert.ok(html.endsWith('<div class="hg-pop-foot">ⓘ 输入内容以搜索命令、技能</div>'), '脚注不在可滚动的列表里');
  assert.deepEqual(calls, [70]);
  assert.equal(draw(SlashPop, { slash: null }, NOOP), '<div class="hg-pop-list"></div><div class="hg-pop-foot">ⓘ 输入内容以搜索命令、技能</div>');
});

test('@ 引用下拉：等待中一行占位；两组都在时各带组名；选中项带 sel；每一项带它在合并表里的下标', () => {
  const on = { ...NOOP, mentionPick() {} };
  assert.equal(draw(MentionDrop, { mention: null }, on), '');
  assert.equal(draw(MentionDrop, { mention: { files: null, posts: null, sel: -1 } }, on),
    '<div class="hg-mention-drop"><div class="hg-pop-empty">搜索文件…</div></div>');
  assert.equal(draw(MentionDrop, { mention: { files: [], posts: [], sel: -1 } }, on), '', '两路都没结果：不画（宿主这时会把它关掉）');
  const m = { at: 1, query: '审', sel: 2, posts: [{ name: '审核', seated: true }], files: [{ name: 'a.js', path: 'D:/w/a.js' }, { name: 'b.js', path: 'D:/w/b.js' }] };
  const html = draw(MentionDrop, { mention: m }, on);
  assert.equal(html, '<div class="hg-mention-drop"><div class="hg-mention-group">团队角色</div>'
    + '<button type="button" class="hg-mention-item" data-mi="0"><b>@审核</b><span>已就位</span></button>'
    + '<div class="hg-mention-group">文件</div>'
    + '<button type="button" class="hg-mention-item" data-mi="1"><b>a.js</b><span>D:/w/a.js</span></button>'
    + '<button type="button" class="hg-mention-item sel" data-mi="2"><b>b.js</b><span>D:/w/b.js</span></button></div>');
  assert.ok(!draw(MentionDrop, { mention: { ...m, posts: [], sel: -1 } }, on).includes('hg-mention-group'), '只有一组时不带组名');
  // 按下就选、不等松开（抢在输入框失焦之前）；选中项交回的是下标
  const src = readWeb('harness/pop/mention.jsx');
  assert.match(src, /onMouseDown=\{\(e\) => \{ e\.preventDefault\(\); on\.mentionPick\(r\.mi\); \}\}/);
});

test('输入框衬底：文件路径与会被送达的 @ 记号各衬一种底色，正文原样；没有要衬的就不输出任何 span', () => {
  const on = { ...NOOP };
  const wrap = (inner) => '<div class="hg-input-overlay" aria-hidden="true">' + inner + '</div>';
  assert.equal(draw(InputOverlay, { overlay: null }, on), wrap(''));
  const html = draw(InputOverlay, { overlay: { text: '@审核 看 D:/w/a.js <b>', files: ['D:/w/a.js'], marks: [{ start: 0, end: 3 }] } }, on);
  assert.equal(html, wrap('<span class="hg-mention-post">@审核</span> 看 <span class="hg-mention-hl">D:/w/a.js</span> &lt;b&gt;'));
  // 长的路径先匹配：短的路径不会把长的切碎
  const two = draw(InputOverlay, { overlay: { text: 'D:/w/a.js D:/w/a.js.map', files: ['D:/w/a.js', 'D:/w/a.js.map'], marks: [] } }, on);
  assert.equal(two, wrap('<span class="hg-mention-hl">D:/w/a.js</span> <span class="hg-mention-hl">D:/w/a.js.map</span>'));
  assert.equal(draw(InputOverlay, { overlay: { text: 'D:/w/a(b).js', files: ['D:/w/a(b).js'], marks: [] } }, on),
    wrap('<span class="hg-mention-hl">D:/w/a(b).js</span>'), '路径里的正则元字符按字面匹配');
  // 节点交给宿主（输入框滚动时同步衬底的滚动位置），卸掉时交回 null
  assert.match(readWeb('harness/composer/overlay.jsx'), /on\.overlayEl\(el\);\s*return \(\) => on\.overlayEl\(null\);/);
});

test('子代理模型模态：定义文件里表外模型名的子代理列出来，「改成跟随当前模型」按钮交回 __fix', () => {
  const view = MODEL.subagentView({ is_default: true, name: '智谱', models: ['k1'], chosen: '', default_model: 'k0',
    invalid_defs: [{ type: 'old-agent', model: 'sonnet-3.5' }, { type: 'broken', model: 'glm-2-old' }] }, '', '智谱', ['智谱']);
  assert.deepEqual(view.invalidDefs.map((d) => [d.type, d.label]), [['old-agent', 'sonnet-3.5（不可用）'], ['broken', 'glm-2-old（不可用）']]);
  const html = render(createElement(SubagentCfg, { view, onClose() {} }));
  assert.ok(html.includes('data-hg-sa-invalid="true"'), '表外名单那一块画出来了');
  assert.ok(html.includes('<b>old-agent</b><span class="hg-sa-inv-model">sonnet-3.5（不可用）</span>'), '名字照显示，模型带「不可用」');
  assert.ok(html.includes('data-hg-sa-fix="old-agent"') && html.includes('>改成跟随当前模型</button>'), '每行一颗改成跟随当前模型的按钮');
  assert.ok(html.includes('写前备份'), '说明写清改了定义文件');
  // 空名单不给那一块
  const none = render(createElement(SubagentCfg, { view: MODEL.subagentView({ is_default: true, name: '智谱', models: ['k1'] }, '', '智谱', ['智谱']), onClose() {} }));
  assert.equal(none.includes('data-hg-sa-invalid'), false, '没有表外子代理时例外不画');
  // 按钮点了把 { __fix: 类型 } 交回（不是保存也不是换方案）
  const calls = [];
  const fake = (type, props, key) => ({ type, props: props || {}, key });
  const ctx = { jsx: fake, jsxs: fake, useState: (v) => [v, () => {}], ICO16: { robot: '' } };
  // 组件是 JSX 源（.jsx 编出来、.js 是转译产物）：把转译产物去掉导入与导出放进 vm 真跑
  const prod = readWeb('harness/pop/subagent.js').replace(/^import .*$/gm, '')
    .replace(/export \{[\s\S]*?\};?\s*$/, '');
  vm.runInNewContext(prod + '\nthis.C = SubagentCfg;' + '\n// ' + Math.random(), ctx);
  const tree = ctx.C({ view, onClose: (v) => calls.push(v) });
  const findBtn = (n, out = []) => {
    if (Array.isArray(n)) { for (const c of n) findBtn(c, out); return out; }
    if (!n || typeof n !== 'object') return out;
    if (n.type === 'button' && n.props && n.props['data-hg-sa-fix']) out.push(n);
    for (const c of [].concat(n.props && n.props.children || [])) findBtn(c, out);
    return out;
  };
  const btns = findBtn(tree);
  assert.deepEqual(btns.map((b) => b.props['data-hg-sa-fix']), ['old-agent', 'broken']);
  btns[1].props.onClick();
  assert.equal(JSON.stringify(calls), JSON.stringify([{ __fix: 'broken' }]), '点按钮交回 { __fix: 那个子代理的类型 }');
  // 接线：managers.js 的 openSubagentCfg 把 __fix 交给 _agentModelFix；后者 POST /agent_model_fix、成功后重拉名单并重开面板
  const MGR = readWeb('harness/managers.js');
  assert.match(MGR, /if \(saved && typeof saved\.__fix === 'string'\) return _agentModelFix\(saved\.__fix, vendor\);/);
  const fix = cutFn(MGR, 'async function _agentModelFix(type, vendor) {', '  ');
  assert.ok(fix.includes("fetch('/api/harness/agent_model_fix'"), 'POST 新接口');
  assert.match(fix, /_hgAgentModelsFetch\(true\)/, '改完强制重拉 /agent_models（去掉「不可用」标记）');
  assert.match(fix, /return openSubagentCfg\(vendor\);/, '改完重开面板刷新名单');
  assert.match(MGR, /import \{ _hgAgentModelsFetch \} from '\.\/panel\.js';/, '面板重拉的入口从 panel 引进来');
});

test('子代理模型模态与编队编辑器：画出来的是表单，按钮交回结果', () => {
  const view = MODEL.subagentView({ is_default: false, name: 'Kimi', models: ['k1'], chosen: 'k1', fallback: 'fb', default_model: 'k0' },
    '', '智谱', ['智谱', 'Kimi']);
  const html = render(createElement(SubagentCfg, { view, onClose() {} }));
  assert.ok(html.startsWith('<div class="hg-modal hg-modal-cfg hg-subagent">'));
  assert.ok(html.includes('这是方案「Kimi」自己的子代理模型'), '别的方案那一份：写明');
  assert.ok(html.includes('<select class="hg-subagent-vendor" data-hg-sa-vendor="true" title="每个方案有自己的子代理模型——换一个方案就换一份">'));
  assert.ok(html.includes('<option value="智谱">默认方案 · 智谱</option><option value="Kimi" selected="">Kimi</option>'),
    '下拉选中的是正在看的那一份');
  assert.ok(html.includes('<option value="">默认（fb）</option><option value="k1" selected="">k1</option>'));
  assert.ok(html.endsWith('<button type="button" class="btn">取消</button><button type="button" class="btn primary">保存</button></div></div>'));
  const roster = render(createElement(RosterEditor, {
    posts: [{ _k: 0, id: 'r1', name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '', resolved: null }],
    defaults: [], groups: [{ name: '甲', active: true, models: [{ id: 'm', default: true }] }], archetypes: [{ id: 'reviewer', title: '审核者' }],
    onSave: () => true, onLimit() {}, onClose() {} }));
  assert.ok(roster.includes('class="hg-roster-row" data-roster-row="true" data-id="r1"'));
  assert.ok(roster.includes('<input data-r="name" maxLength="40" placeholder="岗位名" spellcheck="false"'), '岗位名是受控输入');
  assert.ok(roster.includes(' value="审核"/>'));
  assert.ok(roster.includes('<span class="hg-roster-follow" title="没配方案：成员跟负责人用同一个方案与模型">跟负责人</span>'));
  assert.ok(roster.endsWith('<button type="button" class="btn">取消</button><button type="button" class="btn primary">保存</button></div></div>'));
});

test('容量卡：三段——用量、命中率、速度；估值只在旁注', () => {
  const html = render(createElement(CtxCard, {
    store: createStore({ ctxRing: { used: 427300, max: 1000000 }, compactBase: 90, busy: true,
      tps: { last: 42, hit: 63, liveToks: 3000 } }),
  }));
  assert.equal(html, '<div class="hg-ctx-head"><b>上下文容量</b><span>427.3K/1M（42%）</span></div>'
    + '<div class="hg-ctx-bar"><i style="width:42.73%;background:var(--accent)"></i></div>'
    + '<div class="hg-ctx-line">缓存命中率 63%<span class="hg-ctx-dim">（本会话累计）</span></div>'
    + '<div class="hg-ctx-line">思考中… · 最近 42 tok/s</div><div class="hg-ctx-dim">生成中 +3.0K（估值，不计入上方）</div>');
});

// ---------------------------------------------------------------- 弹层的开合

test('openPop / closePop 只写界面状态：开了哪一种、贴着谁；再开另一种直接盖掉', () => {
  const a = { id: 'chip' }, b = { id: 'more' };
  const r = popRig();
  r.api.closePop();
  assert.deepEqual([r._HG.pop, r._HG.popAnchor], [null, null]);
  r.api.openPop('model', a);
  assert.deepEqual([r._HG.pop, r._HG.popAnchor], ['model', a]);
  r.api.openPop('mcp', b);
  assert.deepEqual([r._HG.pop, r._HG.popAnchor], ['mcp', b], '盖掉上一种');
  r.api.closePop();
  assert.deepEqual([r._HG.pop, r._HG.popAnchor], [null, null]);
  r.api.openPop('perm', null);
  assert.deepEqual([r._HG.pop, r._HG.popAnchor], ['perm', null], '没给锚点也不抛');
  r.api.closePop();
  // 会话页与组件经模块导出拿它们（不在同一个模块里）
  assert.match(FX_SRC, /export \{[^}]*\bclosePop\b[^}]*\bopenPop\b[^}]*\};/);
  // 对照（变异）：关掉时只清种类、不清锚点——下一场会话会带着旧面板的游离节点
  const bad = popRig(['_HG.pop = null; _HG.popAnchor = null;', '_HG.pop = null;']);
  bad._HG.pop = 'model'; bad._HG.popAnchor = a;
  bad.api.closePop();
  assert.deepEqual([bad._HG.pop, bad._HG.popAnchor], [null, a], '变异体：锚点留着没清');
});

// ---------------------------------------------------------------- 会话页的接线

const PICK = cutFn(MAIN, 'function popPick(kind, v, conn) {', '  ') + '\n' + cutFn(MAIN, 'async function popPickProj(d) {', '  ');
function pickRig(patch) {
  const log = [];
  const input = { value: '帮我看', focus() { log.push(['focus']); } };
  const ctx = {
    _HG: { dirty: false, perm: 'auto', thinkLv: null, slash: null }, nodes: { input },
    _HG_PERMS: { auto: '自动执行', confirm: '变更前确认' }, _HG_THINKS: { low: '低', high: '高' },
    closePop: () => log.push(['closePop']), harnessPerm: (v) => { ctx._HG.perm = v; log.push(['perm', v]); },
    dropFreshSession: () => log.push(['drop']), showBanner: (t) => log.push(['banner', t]),
    applyModel: (...a) => log.push(['model', ...a]), slashPick: (x) => log.push(['slash', x]),
    setProj: (d) => log.push(['proj', d]), renderOverlay: (t, team) => log.push(['overlay', t]),
    teamOf: () => null, pywebview: { api: { pick_dir: async () => 'D:/picked' } },
  };
  ctx.window = { pywebview: ctx.pywebview };
  vm.createContext(ctx);
  vm.runInContext((patch ? mutant(PICK, patch[0], patch[1]) : PICK) + '\nthis.pick = popPick;', ctx);
  return { ctx, log, input };
}

test('弹层里点了哪一项：权限、思考、模型、技能、斜杠菜单、项目目录各走各的', async () => {
  const r = pickRig();
  r.ctx.pick('perm', 'confirm');
  assert.deepEqual(r.log, [['closePop'], ['perm', 'confirm'], ['drop'], ['banner', '权限「变更前确认」将用于当前新会话']],
    '新会话参数：会话还没建就丢掉刚建的那个空会话、当场说一声');
  r.log.length = 0;
  r.ctx._HG.dirty = true;
  r.ctx.pick('think', 'high');
  assert.deepEqual(r.log, [['closePop'], ['banner', '当前会话已有对话，思考等级将在新建会话生效']], '已有对话的：说明白要新建会话才生效');
  assert.equal(r.ctx._HG.thinkLv, 'high');
  r.ctx.pick('think', '');
  assert.equal(r.ctx._HG.thinkLv, null, '空串是默认档');
  r.log.length = 0;
  r.ctx.pick('model', 'a2', '智谱');
  assert.deepEqual(r.log, [['closePop'], ['model', 'a2', '智谱']], '会话内切换：模型名和它属于哪个方案');
  r.ctx.pick('model', 'a2');
  assert.deepEqual(r.log.slice(2), [['closePop'], ['model', 'a2', '']], '平铺的菜单没有方案');
  r.log.length = 0;
  r.ctx.pick('skill', 'review');
  assert.deepEqual([r.input.value, r.log], ['帮我看 /review ', [['closePop'], ['overlay', '帮我看 /review '], ['focus']]], '技能名插进输入框、补一个空格、焦点回去');
  r.input.value = '';
  r.log.length = 0;
  r.ctx.pick('skill', 'review');
  assert.equal(r.input.value, '/review ', '输入框空着：不留前导空格');
  r.log.length = 0;
  r.ctx._HG.slash = { list: [{ slash: 'help' }, { skill: 'x' }], sel: 1 };
  r.ctx.pick('slash', 1);
  assert.deepEqual(r.log, [['closePop'], ['slash', { skill: 'x' }]], '斜杠菜单交的是合并后那张表的下标');
  r.log.length = 0;
  r.ctx.pick('proj', 'D:/a');
  assert.deepEqual(r.log, [['closePop'], ['proj', 'D:/a']]);
  r.ctx.pick('proj', '__browse__');
  await tick(); await tick();
  assert.deepEqual(r.log.slice(2), [['closePop'], ['proj', 'D:/picked']], '浏览：拿到目录才切');
  r.log.length = 0;
  r.ctx.pick('proj', '');
  assert.deepEqual(r.log, [['closePop']], '空目录：什么都不做');
  // 对照（变异）两处：改新会话参数不丢空会话、技能名前面不补空格
  const noDrop = pickRig(['dropFreshSession();', '']);
  noDrop.ctx.pick('perm', 'confirm');
  assert.deepEqual(noDrop.log, [['closePop'], ['perm', 'confirm'], ['banner', '权限「变更前确认」将用于当前新会话']],
    '变异体：刚建的那个空会话还留着，参数却改了');
  const glued = pickRig(["nodes.input.value.replace(/\\s*$/, ' ')", 'nodes.input.value']);
  glued.ctx.pick('skill', 'review');
  assert.equal(glued.input.value, '帮我看/review ', '变异体：技能名粘在原来的字后面');
});

const SLASH = cutFn(CHAT, 'function slashMenuUpdate() {', '  ') + '\n' + cutFn(CHAT, 'function handleSlashKey(e) {', '  ');
function slashRig(value, skills, patch) {
  const log = [];
  const ctx = {
    _HG: { pop: null, skills, slash: null }, nodes: { input: { value, style: {} } },
    HG_SLASH: [['/model', '换模型'], ['/mcp', 'MCP 状态'], ['/help', '内建命令']],
    HG_SLASH_DEAD: [], openPop: (k) => { log.push(['open', k]); ctx._HG.pop = k; },
    closePop: () => { log.push(['close']); ctx._HG.pop = null; },
    _skillZhSync() {}, fetch: () => { log.push(['fetch']); return new Promise(() => {}); }, slashPick: (x) => log.push(['pick', x]),
  };
  vm.createContext(ctx);
  vm.runInContext((patch ? mutant(SLASH, patch[0], patch[1]) : SLASH) + '\nthis.api = { slashMenuUpdate, handleSlashKey };', ctx);
  const key = (k, extra = {}) => { let pd = 0; const r = ctx.api.handleSlashKey({ key: k, shiftKey: false, nativeEvent: { isComposing: false }, preventDefault() { pd++; }, ...extra }); return [r, pd]; };
  return { ctx, log, key };
}
const SK = [{ name: 'review', desc: 'Review' }, { name: 'mcp-tools', desc: 'MCP' }];

test('斜杠菜单：输入框里是「/ 加前缀」才弹，内建命令在前技能在后；换了字重算、选中项回到第一项', async () => {
  const r = slashRig('/', null);
  r.ctx.api.slashMenuUpdate();
  assert.deepEqual([r.log, r.ctx._HG.pop, plain(r.ctx._HG.skills)], [[['open', 'slash'], ['fetch']], 'slash', []],
    '第一次敲 /：内建命令先弹出来，技能表后台去拉（到了重弹把技能补进菜单）');
  const s = slashRig('/m', SK);
  s.ctx.api.slashMenuUpdate();
  assert.deepEqual([s.ctx._HG.pop, plain(s.ctx._HG.slash)], ['slash', { list: [{ slash: 'model', desc: '换模型' }, { slash: 'mcp', desc: 'MCP 状态' },
    { skill: 'mcp-tools', desc: 'MCP' }], sel: 0 }]);
  assert.deepEqual(s.log, [['open', 'slash']], '技能表已有：不去拉；锚点由宿主给（输入框）');
  s.ctx._HG.slash = { ...s.ctx._HG.slash, sel: 2 };
  s.ctx.api.slashMenuUpdate();
  assert.equal(s.ctx._HG.slash.sel, 0, '每次重算回到第一项');
  assert.deepEqual(s.log, [['open', 'slash'], ['open', 'slash']], '开着时换字：再写一次同一种，弹层照旧、不关了重开');
  for (const v of ['帮我看 /m', '/m 参数', '/nothing', '']) {
    const q = slashRig(v, SK);
    q.ctx._HG.pop = 'slash';
    q.ctx.api.slashMenuUpdate();
    assert.deepEqual([q.ctx._HG.pop, q.ctx._HG.slash], [null, null], JSON.stringify(v) + '：收起');
    assert.deepEqual(q.log, [['close']]);
  }
  // 对照（变异）两处：换字后选中项不回第一项、第一次不去拉技能表
  const kept = slashRig('/m', SK, ['_HG.slash = { list, sel: 0 };', '_HG.slash = { list, sel: (_HG.slash && _HG.slash.sel) || 0 };']);
  kept.ctx._HG.slash = { list: [], sel: 2 };
  kept.ctx.api.slashMenuUpdate();
  assert.equal(kept.ctx._HG.slash.sel, 2, '变异体：选中项越过列表尾巴');
  const lazy = slashRig('/', null, ['if (!_HG.skills) {', 'if (false) {']);
  lazy.ctx.api.slashMenuUpdate();
  assert.equal(lazy.log.some((x) => x[0] === 'fetch'), false, '变异体：技能表永远拉不来');
});

test('斜杠菜单的键盘：上下键换选中项（整个换一份）、回车与 Tab 选中、Esc 关；菜单没开时不拦', () => {
  const r = slashRig('/', SK);
  r.ctx._HG.pop = 'slash';
  r.ctx._HG.slash = { list: [{ slash: 'model' }, { skill: 'review' }], sel: 0 };
  const first = r.ctx._HG.slash;
  assert.deepEqual(r.key('ArrowDown'), [true, 1]);
  assert.deepEqual([r.ctx._HG.slash.sel, r.ctx._HG.slash.list, r.ctx._HG.slash === first], [1, first.list, false], '选中项是状态：换个值也是整个换一份');
  assert.deepEqual(r.key('ArrowDown'), [true, 1]);
  assert.equal(r.ctx._HG.slash.sel, 0, '到底回头');
  assert.deepEqual(r.key('ArrowUp'), [true, 1]);
  assert.equal(r.ctx._HG.slash.sel, 1);
  assert.deepEqual(r.key('Enter'), [true, 1]);
  assert.deepEqual(r.log, [['pick', { skill: 'review' }]]);
  assert.deepEqual(r.key('Tab'), [true, 1]);
  assert.deepEqual(r.key('Enter', { shiftKey: true }), [false, 0], 'Shift+回车不拦');
  assert.deepEqual(r.key('Enter', { nativeEvent: { isComposing: true } }), [false, 0], '输入法合成中不拦（isComposing 只在原生事件上）');
  assert.deepEqual(r.key('Escape'), [true, 1]);
  assert.deepEqual(r.log.slice(-1), [['close']]);
  assert.deepEqual(r.key('x'), [false, 0]);
  r.ctx._HG.pop = null;
  assert.deepEqual(r.key('ArrowDown'), [false, 0], '菜单没开：按键照常落到输入框');
  // 对照（变异）三处：就地改选中项（仓库判它没变、弹层不重画）、到底不回头、输入法合成中的回车也拦
  const onSpot = slashRig('/', SK, ['_HG.slash = { ...s, sel };', 's.sel = sel;']);
  onSpot.ctx._HG.pop = 'slash';
  onSpot.ctx._HG.slash = { list: [{ slash: 'model' }, { skill: 'review' }], sel: 0 };
  const orig = onSpot.ctx._HG.slash;
  onSpot.key('ArrowDown');
  assert.deepEqual([onSpot.ctx._HG.slash, orig.sel], [orig, 1], '变异体：改的是同一个对象，引用没换');
  const over = slashRig('/', SK, ['(s.sel + 1) % n', 's.sel + 1']);
  over.ctx._HG.pop = 'slash';
  over.ctx._HG.slash = { list: [{ slash: 'model' }, { skill: 'review' }], sel: 1 };
  over.key('ArrowDown');
  assert.equal(over.ctx._HG.slash.sel, 2, '变异体：越过列表尾巴');
  const ime = slashRig('/', SK, ['!e.shiftKey && !(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing))', '!e.shiftKey']);
  ime.ctx._HG.pop = 'slash';
  ime.ctx._HG.slash = { list: [{ slash: 'model' }], sel: 0 };
  assert.deepEqual(ime.key('Enter', { nativeEvent: { isComposing: true } }), [true, 1], '变异体：选字的那一下回车把命令选走了');
});

// ---------------------------------------------------------------- 模态的壳

// openModal 要三样东西：DOM（建遮罩、挂进会话页、找焦点）、React 根（挂内容）、收口表（关面板时统一关）。
// 这里都没有真的：react-dom/client 与 react-dom 的裸名换成只记调用的桩（照 batch3-react.test.mjs 的做法，源码里
// 的说明符换成 data: 地址再加载），收口表换成记录桩，document 换成能建假元素的；内容是测试手写的函数组件——
// 根的 render 一调就把它展开。
const ROOT_MOD = 'data:text/javascript,' + encodeURIComponent(`
export const roots = [];
export function createRoot(el) {
  const r = { el, view: null, unmounts: 0,
    render(node) { r.view = node.type(node.props); },
    unmount() { r.unmounts++; } };
  roots.push(r);
  return r;
}`);
const FLUSH_MOD = 'data:text/javascript,' + encodeURIComponent('export function flushSync(fn) { fn(); }');
const TRACK_MOD = 'data:text/javascript,' + encodeURIComponent(`
export const track = { entries: [], fails: false };
export function hgModalTrack(ov, close) {
  if (track.fails) throw new Error('登记不上');
  const wrapped = (v) => { track.got = v; close(v); };
  track.entries.push({ ov, wrapped });
  return wrapped;
}`);
const { roots } = await import(ROOT_MOD);
const { track } = await import(TRACK_MOD);
const MODAL_SRC = readWeb('harness/pop/modalroot.js').replace(/\r\n/g, '\n');
/** 载入一份模态壳；patch 是 [原串, 改坏后的串]（改坏一处，没命中就说明对照自己失效了）。 */
const modalRoot = async (patch) => {
  let src = patch ? mutant(MODAL_SRC, patch[0], patch[1]) : MODAL_SRC;
  src = src.replace("'react-dom/client'", JSON.stringify(ROOT_MOD)).replace("'react-dom'", JSON.stringify(FLUSH_MOD))
    .replace("'../modal.js'", JSON.stringify(TRACK_MOD));
  return { mod: await loadSource(src + '\n// ' + Math.random() + '\n', 'harness/pop/modalroot.js') };
};
/** 手写的内容组件：props 里有壳注入的 onClose；返回的 view 上有两条交回结果的路。 */
const Form = ({ onClose, title }) => ({ title, cancel: () => onClose(null), save: () => onClose({ ok: title }) });
const PENDING = Symbol('还没落定');
/** 假 DOM：createElement 建出来的元素能挂监听（Target）、能摘走、能按选择器找到测试放进去的节点。 */
function modalDom() {
  const made = [];
  const focus = { focuses: 0, focus() { this.focuses++; } };
  const doc = { createElement(tag) {
    const el = Object.assign(new Target(), { tag, className: '', removed: 0, q: { '[data-r="name"]': focus },
      remove() { this.removed++; }, querySelector(sel) { return this.q[sel] || null; } });
    made.push(el);
    return el;
  } };
  const host = { kids: [], appendChild(n) { this.kids.push(n); } };
  const prev = globalThis.document;
  globalThis.document = doc;
  return { doc, host, made, focus, restore() { globalThis.document = prev; } };
}
/** 开一个模态、做一件事、等微任务排空；交回读 Promise 值的函数 val()（没落定是 PENDING）与根、遮罩（计数现读）。 */
async function opened(mod, dom, act, withFocus) {
  const host = dom.host, made0 = dom.made.length, root0 = roots.length;
  let got = PENDING;
  const p = mod.openModal(host, Form, { title: '甲' }, withFocus ? '[data-r="name"]' : undefined);
  p.then((v) => { got = v; });
  const ov = dom.made[made0], root = roots[root0];
  act(ov, root);
  await tick(); await tick();
  return { val: () => got, ov, root, host };
}

test('模态的壳：开一个模态——建遮罩挂进会话页、内容挂上 React 根并拿到 onClose、焦点落进指定的那一个、登记进收口表', async () => {
  const dom = modalDom();
  try {
    const { mod } = await modalRoot();
    const n0 = track.entries.length;
    const r = await opened(mod, dom, () => {}, true);
    assert.deepEqual([r.ov.tag, r.ov.className, r.host.kids, r.root.el], ['div', 'hg-modal-ov', [r.ov], r.ov], '遮罩挂进会话页，根就建在遮罩上');
    assert.deepEqual([r.root.view.title, typeof r.root.view.cancel, typeof r.root.view.save], ['甲', 'function', 'function'], '内容拿到了 onClose');
    assert.equal(dom.focus.focuses, 1, '焦点落进指定的那一个');
    assert.deepEqual([track.entries.length, track.entries[n0].ov, r.val()], [n0 + 1, r.ov, PENDING], '登记进收口表；还没人关：Promise 挂着');
    assert.deepEqual([r.root.unmounts, r.ov.removed], [0, 0]);
    // 保存：组件交回什么，Promise 就落定什么
    r.root.view.save();
    await tick();
    assert.deepEqual([r.val(), r.root.unmounts, r.ov.removed], [{ ok: '甲' }, 1, 1], '交回结果、根卸掉、遮罩摘走');
    // 不给选择器就不动焦点
    const again = await opened(mod, dom, (ov, root) => root.view.cancel(), false);
    assert.deepEqual([dom.focus.focuses, again.val()], [1, null]);
  } finally { dom.restore(); }
});

test('模态的壳：取消按钮、点遮罩、Esc 三条路都交回 null——根卸掉、遮罩摘走；点在模态里面与按别的键不关；关面板时收口表统一关', async () => {
  const dom = modalDom();
  try {
    const { mod } = await modalRoot();
    const ways = [
      ['取消按钮', (ov, root) => root.view.cancel()],
      ['点遮罩', (ov) => ov.fire('click', { target: ov })],
      ['Esc', (ov) => ov.fire('keydown', { key: 'Escape' })],
    ];
    for (const [what, act] of ways) {
      const r = await opened(mod, dom, act);
      assert.deepEqual([r.val(), r.root.unmounts, r.ov.removed], [null, 1, 1], what + '：交回 null、根卸掉、遮罩摘走');
    }
    const keep = await opened(mod, dom, (ov) => {
      ov.fire('click', { target: { tag: 'button' } });   // 点在模态里面的东西上
      ov.fire('keydown', { key: 'Enter' });
    });
    assert.deepEqual([keep.val(), keep.root.unmounts, keep.ov.removed], [PENDING, 0, 0], '点在模态里面、按别的键：不关');
    // 关面板：收口表拿着包装过的 close，调它 Promise 也要落定（不然闭包攥着整棵节点不放）
    track.entries.at(-1).wrapped(undefined);
    await tick();
    assert.deepEqual([keep.val(), keep.root.unmounts, keep.ov.removed], [undefined, 1, 1], '关面板时统一关');
    // 再关一次不抛：根只卸一次
    keep.root.view.cancel();
    assert.deepEqual([keep.root.unmounts, keep.val()], [1, undefined]);
  } finally { dom.restore(); }
});

test('收口表登记不上也照常开、照常关——登记失败不该把模态一起带倒', async () => {
  const dom = modalDom();
  track.fails = true;
  try {
    const { mod } = await modalRoot();
    const n0 = track.entries.length;
    const r = await opened(mod, dom, (ov, root) => root.view.cancel());
    assert.deepEqual([track.entries.length, r.host.kids, r.val(), r.ov.removed], [n0, [r.ov], null, 1], '没登记进去，但开与关都照常');
  } finally { track.fails = false; dom.restore(); }
});

test('mountInto：把组件挂进现成的节点、返回卸掉它的函数；节点不归它管', async () => {
  const dom = modalDom();
  try {
    const { mod } = await modalRoot();
    const el = dom.doc.createElement('div');
    const un = mod.mountInto(el, Form, { title: '容量卡' });
    const root = roots.at(-1);
    assert.deepEqual([root.el, root.view.title, dom.made.length], [el, '容量卡', 1], '挂进给的那个节点，不建新节点');
    un();
    assert.equal(root.unmounts, 1, '卸掉它');
  } finally { dom.restore(); }
});

test('对照（变异）模态的壳五处：遮罩不摘、根不卸、Esc 没挂、点模态里面也关、焦点不放', async () => {
  const dom = modalDom();
  try {
    const cases = [
      ['遮罩不摘', ['    ov.remove();\n', ''], (ov, root) => root.view.cancel(), (r) => r.ov.removed, 0],
      ['根不卸', ['      if (root) { root.unmount(); root = null; }\n', ''], (ov, root) => root.view.cancel(), (r) => r.root.unmounts, 0],
      ['Esc 没挂', ["    ov.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(null); });\n", ''],
        (ov) => ov.fire('keydown', { key: 'Escape' }), (r) => r.val(), PENDING],
      ['点模态里面也关', ['if (e.target === ov) close(null);', 'close(null);'],
        (ov) => ov.fire('click', { target: { tag: 'button' } }), (r) => r.val(), null],
    ];
    for (const [what, patch, act, read, bad] of cases) {
      const { mod } = await modalRoot(patch);
      const r = await opened(mod, dom, act);
      assert.equal(read(r), bad, what + '：变异体');
    }
    // 焦点不放
    const { mod } = await modalRoot(['    if (el) el.focus();\n', '']);
    const before = dom.focus.focuses;
    await opened(mod, dom, () => {}, true);
    assert.equal(dom.focus.focuses, before, '焦点不放：变异体');
  } finally { dom.restore(); }
});

// ---------------------------------------------------------------- 弹层的壳·挂载之后

// 位置在提交之后量、监听挂在 document 上、尺寸观察随弹层断开——都是挂载之后才发生的事。这里把 react、useUi 与
// jsx-runtime 换成最小桩（hooks 槽持久、效果先登记），照真 React 的规矩手动跑一轮：渲染 → 依赖变了的才清旧的、跑新的；
// 卸载时倒着清。document / window / ResizeObserver 是假的，量出来就能数。
const LAYER_SRC = readWeb('harness/pop/layer.js').replace(/\r\n/g, '\n');
const CARD_SRC = readWeb('harness/pop/ctxcard.js').replace(/\r\n/g, '\n');
const STUB_HOOKS = 'data:text/javascript,' + encodeURIComponent(`
function useState(v) {
  const h = globalThis.__plH, i = globalThis.__plC++;
  if (!(i in h)) h[i] = typeof v === 'function' ? v() : v;
  return [h[i], (n) => { h[i] = typeof n === 'function' ? n(h[i]) : n; }];
}
function useRef(v) {
  const h = globalThis.__plH, i = globalThis.__plC++;
  if (!(i in h)) h[i] = { current: v };
  return h[i];
}
const useLayoutEffect = (fn, deps) => { globalThis.__plFx.push({ fn, deps }); };
const useEffect = (fn, deps) => { globalThis.__plFx.push({ fn, deps }); };
const Fragment = Symbol('Fragment');
export { useState, useRef, useLayoutEffect, useEffect, Fragment };`);
const STUB_UI = 'data:text/javascript,' + encodeURIComponent('export function useUi(store, key) { return store.get()[key]; }');
const STUB_JSX = 'data:text/javascript,' + encodeURIComponent(
  'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
  + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
/** 把一份产物里的 react、useUi、jsx-runtime 换成桩。 */
const stubLinks = (src) => src.replace('"react/jsx-runtime"', JSON.stringify(STUB_JSX))
  .replace('"react"', JSON.stringify(STUB_HOOKS)).replace('"../useui.js"', JSON.stringify(STUB_UI));
/** 载入一份换了桩的产物；patch 是 [原串, 改坏后的串]（改坏一处，没命中就说明对照自己失效了）。 */
const loadStubbed = (src, rel, patch) => loadSource(stubLinks(patch ? mutant(src, patch[0], patch[1]) : src)
  + '\n// ' + Math.random() + '\n', rel);
const loadLayer = (patch) => loadStubbed(LAYER_SRC, 'harness/pop/layer.js', patch).then((m) => m.PopLayer);
const loadCard = (patch) => loadStubbed(CARD_SRC, 'harness/pop/ctxcard.js', patch).then((m) => m.CtxCard);

/** 挂一个桩链组件。render(props, beforeFx) 调一次组件、照真 React 的规矩跑效果（beforeFx 在跑效果之前调——真 React
 *  在这之前已经把节点交给 ref）；unmount() 倒着清；slot.hooks 是 hooks 槽。 */
function mount(Comp) {
  const slot = { hooks: [], fx: [] };
  const render = (props, beforeFx) => {
    globalThis.__plH = slot.hooks; globalThis.__plC = 0; globalThis.__plFx = [];
    let tree;
    try { tree = Comp(props); } finally { globalThis.__plH = undefined; globalThis.__plC = 0; }
    const got = globalThis.__plFx;
    globalThis.__plFx = undefined;
    if (beforeFx) beforeFx(tree);
    got.forEach((e, i) => {
      const old = slot.fx[i];
      const same = !!old && !!old.deps && !!e.deps && old.deps.length === e.deps.length
        && e.deps.every((d, k) => d === old.deps[k]);
      if (same) return;
      if (old && old.clean) old.clean();
      const out = e.fn();
      slot.fx[i] = { deps: e.deps, clean: typeof out === 'function' ? out : null };
    });
    return tree;
  };
  const unmount = () => {
    for (let i = slot.fx.length - 1; i >= 0; i--) {
      if (slot.fx[i] && slot.fx[i].clean) slot.fx[i].clean();
      slot.fx[i] = null;
    }
  };
  return { render, unmount, slot };
}

/** 假的页面：document、window、尺寸观察器换成假的并装到全局上；参照盒（弹层的 offsetParent）、锚点、弹层自己的节点
 *  由测试交给组件。restore() 卸掉全局上的假宿主。 */
function pageDom({ w = 1280, h = 800, ro = true } = {}) {
  const MISSING = Symbol('原本没有'), g = globalThis, saved = new Map();
  const put = (k, v) => { saved.set(k, k in g ? g[k] : MISSING); g[k] = v; };
  const rect = (o) => Object.assign(o, { getBoundingClientRect() { return this.rect; } });
  const doc = new Target();
  const win = Object.assign(new Target(), { innerWidth: w, innerHeight: h });
  const box = rect({ rect: { left: 279, width: 700, bottom: 700 } });
  const anchor = rect({ isConnected: true, rect: { left: 900, top: 669, width: 28, height: 28 } });
  const el = { offsetParent: box, offsetWidth: 240, style: {} };
  const made = [];
  if (ro) {
    put('ResizeObserver', class {
      constructor(fn) { this.fn = fn; this.seen = []; this.off = false; made.push(this); }
      observe(t) { this.seen.push(t); }
      disconnect() { this.off = true; }
    });
  } else if ('ResizeObserver' in g) put('ResizeObserver', undefined);
  put('document', doc);
  put('window', win);
  return { doc, win, box, anchor, el, made,
    restore: () => { for (const [k, v] of saved) { if (v === MISSING) delete g[k]; else g[k] = v; } } };
}

/** main.js 的 pageOn 里 popKeep 那一行取出来当函数用（点到哪里不算「点外面」的判据归宿主）。 */
const KEEP_LINE = MAIN.split('\n').find((l) => l.includes('popKeep: (t) =>'));
assert.ok(KEEP_LINE, 'main.js 的 pageOn 里找不到 popKeep');
const keepOf = (line) => new Function('return (' + line.trim().replace(/^popKeep: /, '').replace(/,$/, '') + ');')();
/** 假的点击目标：closest 只认 sel（sel 是 null = 什么都不沾）。 */
const hit = (sel) => ({ closest: (s) => (s === sel ? {} : null) });

test('弹层的壳·挂载之后：开着的那段时间 document 上挂着一个 click——点到外面关掉；点在弹层、会开弹层的按钮、项目目录卡里不关；关掉就摘', async () => {
  const dom = pageDom();
  try {
    const closed = [];
    const store = createStore({ pop: null, popAnchor: null });
    const props = { store, on: { ...NOOP, popKeep: keepOf(KEEP_LINE), popClose: () => closed.push(1) } };
    const m = mount(await loadLayer());
    assert.equal(m.render(props), null, '没开不画');
    assert.equal(dom.doc.count('click'), 0, '没开：document 上没有监听');
    store.set({ pop: 'perm', popAnchor: dom.anchor });
    const tree = m.render(props, (t) => { t.props.ref.current = dom.el; });
    assert.equal(tree.props.className, 'hg-pop perm');
    assert.equal(dom.doc.count('click'), 1, '开了：挂上一个');
    for (const inside of ['.hg-pop', '.hg-chip', '.hg-proj']) dom.doc.fire('click', { target: hit(inside) });
    assert.equal(closed.length, 0, '点在里面不关');
    for (const target of [hit('.hg-other'), null, {}, { closest: () => null }]) dom.doc.fire('click', { target });
    assert.equal(closed.length, 4, '点到外面：每一次都交回去关');
    // 换一种弹层：监听还是那一个（种类变了重挂，不多不少）
    store.set({ pop: 'think' });
    m.render(props);
    assert.equal(dom.doc.count('click'), 1);
    // 关掉：监听摘掉，再点不关
    store.set({ pop: null });
    assert.equal(m.render(props), null, '关掉不画');
    assert.equal(dom.doc.count('click'), 0, '关掉：监听摘掉');
    dom.doc.fire('click', { target: hit('.hg-other') });
    assert.equal(closed.length, 4, '摘掉之后点外面不再关');
  } finally { dom.restore(); }
});

test('对照（变异）弹层的壳·监听四处：不挂、关掉不摘、点到外面不关、豁免表里少了会开弹层的按钮', async () => {
  const ADD = '    document.addEventListener("click", outside);\n';
  const DROP = '    return () => document.removeEventListener("click", outside);\n';
  const CLOSE = 'if (!on.popKeep(e.target)) on.popClose();';
  const CHIP = "t.closest('.hg-chip') || ";
  assert.ok([ADD, DROP, CLOSE].every((s) => LAYER_SRC.includes(s)) && KEEP_LINE.includes(CHIP), '对照的基准串过时了');
  /** 开一个弹层的场地：挂了几个监听现读，点一下按 keepLine 判。 */
  const opened = async (patch, keepLine = KEEP_LINE) => {
    const dom = pageDom();
    const closed = [];
    const store = createStore({ pop: 'perm', popAnchor: dom.anchor });
    const props = { store, on: { ...NOOP, popKeep: keepOf(keepLine), popClose: () => closed.push(1) } };
    const m = mount(await loadLayer(patch));
    m.render(props, (t) => { t.props.ref.current = dom.el; });
    return { dom, closed, store, props, m };
  };
  // 不挂
  const none = await opened([ADD, '']);
  try {
    assert.equal(none.dom.doc.count('click'), 0, '不挂：变异体');
    none.dom.doc.fire('click', { target: hit('.hg-other') });
    assert.equal(none.closed.length, 0, '不挂：变异体，点到外面也不关');
  } finally { none.dom.restore(); }
  // 关掉不摘
  const stuck = await opened([DROP, '    return undefined;\n']);
  try {
    stuck.store.set({ pop: null });
    stuck.m.render(stuck.props);
    assert.equal(stuck.dom.doc.count('click'), 1, '关掉之后监听还留着：变异体');
  } finally { stuck.dom.restore(); }
  // 点到外面不关
  const deaf = await opened([CLOSE, 'void 0;']);
  try {
    deaf.dom.doc.fire('click', { target: hit('.hg-other') });
    assert.equal(deaf.closed.length, 0, '点到外面不关：变异体');
  } finally { deaf.dom.restore(); }
  // 豁免表里少了会开弹层的按钮：点在按钮上也算点外面
  const strict = await opened(undefined, mutant(KEEP_LINE, CHIP, ''));
  try {
    strict.dom.doc.fire('click', { target: hit('.hg-chip') });
    assert.equal(strict.closed.length, 1, '点在按钮上也关：变异体');
  } finally { strict.dom.restore(); }
});

test('弹层的壳·挂载之后：位置在提交之后量——先量弹层自己的宽、按锚点算 left / bottom 写回样式；内容后到改了宽、参照盒变了、换了锚点都重量；关掉时观察断开', async () => {
  const dom = pageDom();
  try {
    const store = createStore({ pop: null, popAnchor: null });
    const props = { store, on: NOOP };
    const m = mount(await loadLayer());
    m.render(props);
    assert.equal(dom.made.length, 0, '没开：不建观察器');
    store.set({ pop: 'perm', popAnchor: dom.anchor });
    // 这一帧还没量：画出来的节点上没有位置（量在提交之后，浏览器上色之前——不会先闪在左下角）
    const first = m.render(props, (t) => { t.props.ref.current = dom.el; });
    assert.equal(first.props.style, undefined);
    assert.equal(dom.made.length, 1);
    assert.deepEqual(dom.made[0].seen, [dom.el, dom.box], '观察器看着弹层自己与参照盒');
    // 再画一帧带着位置：参照盒左 279 宽 700、锚点左 900 顶 669、弹层宽 240 → 左缘对齐锚点、右边留 6；底边在锚点上方 6
    assert.deepEqual(m.render(props).props.style, { left: '454px', bottom: '37px' });
    // 内容后到改了宽：观察器那一下重量
    dom.el.offsetWidth = 600;
    dom.made[0].fn();
    assert.deepEqual(m.render(props).props.style, { left: '94px', bottom: '37px' }, '宽了：700 - 600 - 6 = 94');
    const pos = m.slot.hooks[1];
    dom.made[0].fn(); dom.made[0].fn();
    assert.equal(m.slot.hooks[1], pos, '量出来一样：状态不换引用（组件不重画）');
    // 换了锚点：旧观察器断开、按新锚点重量
    const other = { isConnected: true, rect: { left: 300, top: 600, width: 28, height: 28 },
      getBoundingClientRect() { return this.rect; } };
    store.set({ popAnchor: other });
    m.render(props);
    assert.deepEqual([dom.made.length, dom.made[0].off, dom.made[1].seen], [2, true, [dom.el, dom.box]],
      '旧观察器断开，新观察器接着看弹层与参照盒');
    dom.el.offsetWidth = 240;
    dom.made[1].fn();
    assert.deepEqual(m.render(props).props.style, { left: '21px', bottom: '106px' }, '按新锚点：左 300 - 279；底 700 - 600 + 6');
    // 锚点被摘出页面：当作不在页面上，按参照盒左下角贴边开；参照盒也没了：量不到就不定位
    other.isConnected = false;
    dom.made[1].fn();
    assert.deepEqual(m.render(props).props.style, { left: '6px', bottom: '6px' });
    dom.el.offsetParent = null;
    dom.made[1].fn();
    assert.equal(m.render(props).props.style, undefined, '参照盒没了：量不到就不定位');
    // 斜杠菜单：贴着输入区、与输入区同宽（带上 width）
    dom.el.offsetParent = dom.box;
    dom.anchor.parentElement = { rect: { left: 300, width: 400, top: 620 }, getBoundingClientRect() { return this.rect; } };
    store.set({ pop: 'slash', popAnchor: dom.anchor });
    m.render(props);   // 种类与锚点都换了：效果重跑，这一帧就量好
    assert.deepEqual(m.render(props).props.style, { left: '21px', bottom: '86px', width: '400px' });
    // 关掉：观察器断开
    store.set({ pop: null });
    assert.equal(m.render(props), null);
    assert.equal(dom.made.at(-1).off, true);
  } finally { dom.restore(); }
});

test('弹层的壳·挂载之后：没有尺寸观察器（老内核）也不抛——位置照样写、「点外面关掉」照样挂', async () => {
  const dom = pageDom({ ro: false });
  try {
    const store = createStore({ pop: 'perm', popAnchor: dom.anchor });
    const props = { store, on: NOOP };
    const m = mount(await loadLayer());
    m.render(props, (t) => { t.props.ref.current = dom.el; });
    assert.deepEqual(m.render(props).props.style, { left: '454px', bottom: '37px' });
    assert.equal(dom.doc.count('click'), 1);
  } finally { dom.restore(); }
});

test('对照（变异）弹层的壳·定位五处：提交之后不量、观察器不看弹层自己、不看参照盒、关掉不断开、锚点被摘出页面还照它贴', async () => {
  const PLACE = '    place();\n';
  const SELF = '    ro.observe(el);\n';
  const BOX = '    if (el.offsetParent) ro.observe(el.offsetParent);\n';
  const OFF = '    return () => ro.disconnect();\n';
  const LIVE = 'anchor && anchor.isConnected ? anchor.getBoundingClientRect() : null';
  assert.ok([PLACE, SELF, BOX, OFF, LIVE].every((s) => LAYER_SRC.includes(s)), '对照的基准串过时了');
  /** 开一个弹层并画一帧：style() 现读这一帧的位置，die() 关掉它。 */
  const run = async (patch) => {
    const dom = pageDom();
    const store = createStore({ pop: 'perm', popAnchor: dom.anchor });
    const props = { store, on: NOOP };
    const m = mount(await loadLayer(patch));
    m.render(props, (t) => { t.props.ref.current = dom.el; });
    m.render(props);
    return { dom, store, props, m, style: () => m.render(props).props.style };
  };
  // 提交之后不量
  const blind = await run([PLACE, '']);
  try {
    assert.equal(blind.style(), undefined, '提交之后不量：变异体，位置一直是空的');
  } finally { blind.dom.restore(); }
  // 观察器不看弹层自己
  const noSelf = await run([SELF, '']);
  try {
    assert.deepEqual(noSelf.dom.made[0].seen, [noSelf.dom.box], '不看弹层自己：变异体');
  } finally { noSelf.dom.restore(); }
  // 观察器不看参照盒
  const noBox = await run([BOX, '']);
  try {
    assert.deepEqual(noBox.dom.made[0].seen, [noBox.dom.el], '不看参照盒：变异体');
  } finally { noBox.dom.restore(); }
  // 关掉不断开
  const live = await run([OFF, '    return undefined;\n']);
  try {
    live.store.set({ pop: null });
    live.m.render(live.props);
    assert.equal(live.dom.made[0].off, false, '关掉不断开：变异体');
  } finally { live.dom.restore(); }
  // 锚点被摘出页面还照它贴
  const gone = await run([LIVE, 'anchor ? anchor.getBoundingClientRect() : null']);
  try {
    gone.dom.anchor.isConnected = false;
    gone.dom.made[0].fn();
    assert.deepEqual(gone.style(), { left: '454px', bottom: '37px' }, '照着不在页面上的锚点贴：变异体');
  } finally { gone.dom.restore(); }
});

// ---------------------------------------------------------------- 容量卡的悬浮链

test('容量卡·挂载之后：右缘对齐圆环、卡底在圆环上方 10、右缘最少离视口边 8；每次重画与窗口缩放都重贴；卸掉时缩放监听摘掉', async () => {
  const dom = pageDom({ w: 1000, h: 800 });
  try {
    const ring = { rect: { right: 980, top: 500 }, getBoundingClientRect() { return this.rect; } };
    const host = { style: {} };
    const store = createStore({ ctxRing: { used: 427300, max: 1000000 }, compactBase: null, busy: false, tps: null });
    const m = mount(await loadCard());
    const props = { store, anchor: ring, host };
    assert.ok(m.render(props), '画出来');
    assert.deepEqual(host.style, { right: '20px', bottom: '310px' }, '右缘 1000 - 980 = 20；卡底 800 - 500 + 10 = 310');
    // 圆环上的字变宽、圆环跟着挪：重画就重贴
    ring.rect = { right: 998, top: 470 };
    store.set({ ctxRing: { used: 627300, max: 1000000 } });
    m.render(props);
    assert.deepEqual(host.style, { right: '8px', bottom: '340px' }, '重画重贴；右缘最少离视口边 8');
    // 窗口缩放：重贴
    assert.equal(dom.win.count('resize'), 1, '缩放监听挂在 window 上');
    ring.rect = { right: 900, top: 400 };
    dom.win.fire('resize');
    assert.deepEqual(host.style, { right: '100px', bottom: '410px' });
    // 换了圆环节点：旧监听摘、新监听挂，不累积
    const ring2 = { rect: { right: 950, top: 450 }, getBoundingClientRect() { return this.rect; } };
    m.render({ store, anchor: ring2, host });
    assert.equal(dom.win.count('resize'), 1, '监听不累积');
    dom.win.fire('resize');
    assert.deepEqual(host.style, { right: '50px', bottom: '360px' }, '按新圆环贴');
    m.unmount();
    assert.equal(dom.win.count('resize'), 0, '卸掉：监听摘掉');
    // 圆环节点或宿主还没有：不贴、不抛
    host.style = {};
    const bare = mount(await loadCard());
    bare.render({ store, anchor: null, host });
    bare.render({ store, anchor: ring, host: null });
    bare.unmount();
    assert.deepEqual(host.style, {});
  } finally { dom.restore(); }
});

test('对照（变异）容量卡·重贴三处：重画不贴、不挂缩放监听、卸掉不摘', async () => {
  const PLACE = '  useLayoutEffect(place);\n';
  const ADD = '    window.addEventListener("resize", place);\n';
  const DROP = '    return () => window.removeEventListener("resize", place);\n';
  assert.ok([PLACE, ADD, DROP].every((s) => CARD_SRC.includes(s)), '对照的基准串过时了');
  const run = async (patch) => {
    const dom = pageDom({ w: 1000, h: 800 });
    const ring = { rect: { right: 980, top: 500 }, getBoundingClientRect() { return this.rect; } };
    const host = { style: {} };
    const store = createStore({ ctxRing: null, compactBase: null, busy: false, tps: null });
    const m = mount(await loadCard(patch));
    const props = { store, anchor: ring, host };
    m.render(props);
    return { dom, ring, host, props, m };
  };
  const noPlace = await run([PLACE, '']);
  try {
    assert.deepEqual(noPlace.host.style, {}, '重画不贴：变异体');
  } finally { noPlace.dom.restore(); }
  const noListen = await run([ADD, '']);
  try {
    assert.deepEqual([noListen.host.style, noListen.dom.win.count('resize')], [{ right: '20px', bottom: '310px' }, 0],
      '不挂缩放监听：变异体');
    noListen.ring.rect = { right: 900, top: 400 };
    noListen.dom.win.fire('resize');
    assert.deepEqual(noListen.host.style, { right: '20px', bottom: '310px' }, '窗口缩放后还贴在老位置：变异体');
  } finally { noListen.dom.restore(); }
  const stuck = await run([DROP, '    return undefined;\n']);
  try {
    stuck.m.unmount();
    assert.equal(stuck.dom.win.count('resize'), 1, '卸掉不摘：变异体');
  } finally { stuck.dom.restore(); }
});

test('容量卡的悬浮链（fx.js 的 _hgCtxCardBind）：进 180 毫秒开、出 260 毫秒关，两下延迟都挂在标签页的销毁信号上；节点交进来几次都只绑一次', () => {
  const BIND = cutFn(readWeb('harness/fx.js').replace(/\r\n/g, '\n'), 'function _hgCtxCardBind() {', '  ');
  /** 切出来的函数放进 vm：圆环节点、定时器、信号全是替身，调用都记下来。 */
  const rig = (src, conn) => {
    const ring = new Target(), calls = [], cleared = [], opened = [], closed = [];
    const ctx = {
      _hgCostEl: ring, _hgCtxHoverT: 0, _hgConn: conn,
      tabSignal: (c) => 'SIG:' + c.id,
      timeout: (fn, ms, sig) => { calls.push([fn, ms, sig]); return calls.length; },
      clearTimeout: (id) => { cleared.push(id); },
      _hgCtxCardOpen: () => { opened.push(1); }, _hgCtxCardClose: () => { closed.push(1); },
    };
    vm.createContext(ctx);
    vm.runInContext(src + '\nthis.bind = _hgCtxCardBind;', ctx);
    return { ring, calls, cleared, opened, closed, bind: ctx.bind };
  };
  const r = rig(BIND, { id: 'c1' });
  r.bind(); r.bind(); r.bind();
  assert.deepEqual([r.ring.count('mouseenter'), r.ring.count('mouseleave')], [1, 1], '只绑一次');
  r.ring.fire('mouseenter');
  assert.deepEqual([r.calls.length, r.calls[0][1], r.calls[0][2]], [1, 180, 'SIG:c1'], '进：180 毫秒后开，挂在标签页的销毁信号上');
  r.calls[0][0]();
  assert.equal(r.opened.length, 1, '到点开卡');
  const n0 = r.cleared.length;
  r.ring.fire('mouseleave');
  assert.deepEqual([r.calls[1][1], r.calls[1][2], r.cleared.slice(n0)], [260, 'SIG:c1', [1]],
    '出：先取消挂着的那一下，260 毫秒后关，同样挂在销毁信号上');
  r.calls[1][0]();
  assert.equal(r.closed.length, 1, '到点关卡');
  // 还没有连接（面板刚建）：没有信号可挂，也不抛
  const n = rig(BIND, null);
  n.bind();
  n.ring.fire('mouseenter'); n.ring.fire('mouseleave');
  assert.deepEqual(n.calls.map((c) => [c[1], c[2]]), [[180, undefined], [260, undefined]]);
  // 对照（变异）两处：进的那一下不带信号；出的那一下不带信号
  const cases = [
    ['进的那一下不带信号', ['tabSignal(_hgConn)', 'undefined'], 0],
    ['出的那一下不带信号', ['_hgCtxCardClose, 260, _hgConn ? tabSignal(_hgConn) : undefined', '_hgCtxCardClose, 260, undefined'], 1],
  ];
  for (const [what, patch, at] of cases) {
    const b = rig(mutant(BIND, patch[0], patch[1]), { id: 'c1' });
    b.bind();
    b.ring.fire('mouseenter'); b.ring.fire('mouseleave');
    assert.equal(b.calls[at][2], undefined, what + '：变异体');
    assert.equal(b.calls[1 - at][2], 'SIG:c1', what + '：另一处没动（判据分得清两处）');
  }
});

test('容量卡的关闭（fx.js 的 _hgCtxCardClose）：mountInto 返回的是卸载函数——调掉它、摘掉节点；卸载抛错也不挡摘节点', () => {
  const CLOSE_RAW = readWeb('harness/fx.js');
  const eol = CLOSE_RAW.includes('\r\n') ? '\r\n' : '\n';
  const CLOSE = cutFn(CLOSE_RAW.replace(/\r\n/g, '\n'), 'function _hgCtxCardClose() {', '  ');
  /** 切出来的函数放进 vm：卸载器、节点、销毁信号全是替身，调用都记下来。 */
  const rig = (src, root) => {
    const removed = [], aborted = [], cleared = [];
    const el = { remove: () => removed.push(1) };
    const ac = { abort: () => aborted.push(1) };
    const ctx = {
      _hgCtxHoverT: 1, clearTimeout: (id) => cleared.push(id),
      _hgCtxCardAc: ac, _hgCtxCardRoot: root, _hgCtxCardEl: el,
    };
    vm.createContext(ctx);
    vm.runInContext(src + '\nthis.close = _hgCtxCardClose;', ctx);
    return { ctx, removed, aborted, cleared, close: ctx.close };
  };
  // 正常形态：mountInto 返回卸载函数
  let un = 0;
  const a = rig(CLOSE, () => { un++; });
  a.close();
  assert.deepEqual([un, a.removed.length, a.aborted.length, a.cleared], [1, 1, 1, [1]], '卸载函数调掉、节点摘掉、信号摘掉、延迟清掉');
  assert.deepEqual([a.ctx._hgCtxCardRoot, a.ctx._hgCtxCardEl, a.ctx._hgCtxCardAc], [null, null, null], '三个引用都清空');
  // 对象形态（带 unmount 方法的根）也照调
  let um = 0;
  const b = rig(CLOSE, { unmount: () => { um++; } });
  b.close();
  assert.deepEqual([um, b.removed.length], [1, 1], '对象形态照调 unmount');
  // 卸载抛错：绝不能挡住 el.remove()，否则卡一直挂在 body 上
  const c = rig(CLOSE, () => { throw new Error('boom'); });
  c.close();
  assert.deepEqual([c.removed.length, c.ctx._hgCtxCardEl], [1, null], '卸载抛错也照摘节点');
  // 对照（变异）把写回原始写法 _hgCtxCardRoot.unmount()：调的不是函数必抛，节点摘不掉（线上卡关不掉的样子）
  const nl = '\n';
  const OLD = [
    '    if (_hgCtxCardRoot) {',
    '      const un = _hgCtxCardRoot;',
    '      _hgCtxCardRoot = null;',
    "      try { if (typeof un === 'function') un(); else if (typeof un.unmount === 'function') un.unmount(); } catch (_) {}",
    '    }',
  ].join(nl);
  const MUT = '    if (_hgCtxCardRoot) { _hgCtxCardRoot.unmount(); _hgCtxCardRoot = null; }';
  const m = rig(mutant(CLOSE, OLD, MUT), {});
  assert.throws(() => m.close(), /unmount is not a function/, '变异体：调 .unmount() 必抛（跨 realm 不按 TypeError 构造器比）');
  assert.equal(m.removed.length, 0, '变异体：节点摘不掉（这就是线上卡关不掉的样子）');
});

test('ctxCardView：均速与首字上 bits；没有就不显', () => {
  const v = MODEL.ctxCardView({ used: 1000, max: 1000000 }, 90, false,
    { last: 112, avg: 80.5, ttft: 4433, all: 1200 });
  assert.equal(v.bits, '最近 112 tok/s · 均速 80.5 tok/s · 首字 4.4s · 累计输出 1.2K');
  assert.equal(MODEL.ctxCardView({ used: 1000, max: 1000000 }, 90, false, { last: 40 }).bits, '最近 40 tok/s',
    '没有 avg / ttft 不显');
});

test('ctxCardView：流式实时速率——busy 且 2 秒内推过就写「生成中（实时估算）N tok/s」，停更过期或没推过写「思考中…」；不忙不写', async () => {
  const ring = { used: 1000, max: 1000000 };
  const tps = { live: 55.5, liveAt: 10000, last: 42 };
  assert.equal(MODEL.ctxCardView(ring, 90, true, tps, 11000).bits, '生成中（实时估算）55.5 tok/s · 最近 42 tok/s', '1 秒前推的：还在 2 秒时效内');
  assert.equal(MODEL.ctxCardView(ring, 90, true, tps, 12000).bits, '生成中（实时估算）55.5 tok/s · 最近 42 tok/s', '恰好 2 秒：边界含');
  assert.equal(MODEL.ctxCardView(ring, 90, true, tps, 12001).bits, '思考中… · 最近 42 tok/s', '停更超 2 秒：过期，回「思考中…」');
  assert.equal(MODEL.ctxCardView(ring, 90, true, { live: 0, liveAt: 0, last: 42 }, 11000).bits, '思考中… · 最近 42 tok/s', '没推过速率（首字前 / 跨度不足）：思考中');
  assert.equal(MODEL.ctxCardView(ring, 90, true, { live: 55.5, liveAt: 0, last: 42 }, 11000).bits, '思考中… · 最近 42 tok/s', 'liveAt 为 0：没有时刻不算数');
  assert.equal(MODEL.ctxCardView(ring, 90, false, tps, 11000).bits, '最近 42 tok/s', '不忙：不写生成中');
  assert.equal(MODEL.ctxCardView(ring, 90, false, null, 11000).bits, '', '不忙且无历史数：空');
  // 对照（变异）：不看时效、不看重画时刻直接取 Date.now()（now 参数被忽略）
  const fresh = 'const fresh = t.live > 0 && t.liveAt > 0 && at - t.liveAt <= LIVE_FRESH_MS;';
  assert.equal((await badModel(fresh, 'const fresh = t.live > 0;'))
    .ctxCardView(ring, 90, true, tps, 12001).bits, '生成中（实时估算）55.5 tok/s · 最近 42 tok/s', '变异体：过期还说生成中');
  assert.equal((await badModel(fresh, 'const fresh = t.live > 0 && at - t.liveAt <= LIVE_FRESH_MS;'))
    .ctxCardView(ring, 90, true, { live: 55.5, liveAt: 0, last: 42 }, 1000).bits, '生成中（实时估算）55.5 tok/s · 最近 42 tok/s', '变异体：liveAt 为 0 也算数（旧值会一直挂着）');
  assert.equal((await badModel('  if (busy) {\n', '  if (true) {\n'))
    .ctxCardView(ring, 90, false, tps, 11000).bits, '生成中（实时估算）55.5 tok/s · 最近 42 tok/s', '变异体：不忙也写生成中');
  const realNow = Date.now();
  assert.equal((await badModel('const at = now === undefined ? Date.now() : now;', 'const at = Date.now();'))
    .ctxCardView(ring, 90, true, { live: 55.5, liveAt: realNow, last: 42 }, realNow + 100000).bits, '生成中（实时估算）55.5 tok/s · 最近 42 tok/s', '变异体：不认注入的 now（时效判断跟着真实钟走）');
});

test('容量卡·时效重画：回合在跑且推送过实时速率时每 500 毫秒重画一次（走 core/timers.js 的 interval，带销毁信号），不忙不排、卸掉即停', async () => {
  const BASE = 'interval(() => setTick((n) => n + 1), 500, ac.signal);';
  assert.ok(CARD_SRC.includes(BASE), '对照的基准串过时了');
  // core/timers.js 换成桩：interval 只记下回调、间隔与信号，不真起定时器
  const T = 'data:text/javascript,' + encodeURIComponent(
    'export function interval(fn, ms, signal) { globalThis.__ccIv.push({ fn, ms, signal }); return 1; }\n'
    + 'export function timeout() { return 0; }');
  const source = stubLinks(CARD_SRC).replace('"../../core/timers.js"', JSON.stringify(T));
  const loadCard = (patch) => {
    globalThis.__ccIv = [];
    return loadSource(patch ? mutant(source, patch[0], patch[1]) : source,
      'harness/pop/ctxcard.js').then((m) => m.CtxCard);
  };
  const dom = pageDom({ w: 1000, h: 800 });
  const live = { live: 55.5, liveAt: Date.now(), last: 42 };
  try {
    const store = createStore({ ctxRing: { used: 1000, max: 1000000 }, compactBase: null, busy: true, tps: live });
    const host = { style: {} };
    const m = mount(await loadCard());
    const bits = (tree) => tree.props.children[3].props.children;
    assert.equal(bits(m.render({ store, anchor: null, host })), '生成中（实时估算）55.5 tok/s · 最近 42 tok/s');
    assert.equal(globalThis.__ccIv.length, 1, '在跑且有实时速率：排一个 interval');
    assert.equal(globalThis.__ccIv[0].ms, 500, '500 毫秒一拍');
    assert.ok(globalThis.__ccIv[0].signal && !globalThis.__ccIv[0].signal.aborted, '挂着卡体自己的销毁信号');
    // 到点调回调：触发重画（这里只验 setTick 不抛；真 React 会重画一次）
    globalThis.__ccIv[0].fn();
    globalThis.__ccIv[0].fn();
    // 不忙：旧 interval 在清理里 abort 掉，也不再排新的
    store.set({ busy: false });
    const iv0 = globalThis.__ccIv[0];
    m.render({ store, anchor: null, host });
    assert.equal(iv0.signal.aborted, true, '不忙了：旧 interval 的销毁信号作废（core/timers.js 据此 clearInterval）');
    assert.equal(globalThis.__ccIv.length, 1, '不忙：不排新的 interval');
    // 没推过实时速率（首字前）：不排
    store.set({ busy: true, tps: { live: 0, liveAt: 0 } });
    m.render({ store, anchor: null, host });
    assert.equal(globalThis.__ccIv.length, 1, '没推过速率：不排');
    // 卸掉：在排的那一个被 abort
    const m2 = mount(await loadCard());
    store.set({ busy: true, tps: { live: 55.5, liveAt: Date.now(), last: 42 } });
    globalThis.__ccIv = [];
    m2.render({ store, anchor: null, host });
    assert.equal(globalThis.__ccIv.length, 1);
    m2.unmount();
    assert.equal(globalThis.__ccIv[0].signal.aborted, true, '卸掉：销毁信号作废，定时器停');
    m.unmount();
    // 对照（变异）不写清理：卸载后销毁信号不作废，定时器留着
    const bad = mount(await loadCard(['    return () => ac.abort();\n', '    return undefined;\n']));
    globalThis.__ccIv = [];
    bad.render({ store, anchor: null, host });
    assert.equal(globalThis.__ccIv.length, 1);
    bad.unmount();
    assert.equal(globalThis.__ccIv[0].signal.aborted, false, '变异体：卸载不 abort，定时器不停');
    // 对照（变异）间隔写成 5000：一拍拖太久
    globalThis.__ccIv = [];
    const slow = mount(await loadCard([', 500, ac.signal)', ', 5000, ac.signal)']));
    slow.render({ store, anchor: null, host });
    assert.equal(globalThis.__ccIv[0].ms, 5000, '变异体：间隔不对');
    slow.unmount();
  } finally { dom.restore(); }
});

test('ctxCardView：在等的时候第一行写等待——等后台子代理（hold）写「等待后台任务」、等用户回答（ask）写「等待你的回答」；实时速率还新鲜也不说在想 / 在生成；没给 waiting 与从前一样', async () => {
  const ring = { used: 1000, max: 1000000 };
  const idle = { live: 0, liveAt: 0, last: 42, all: 1200 };
  const base = MODEL.ctxCardView(ring, 90, true, idle, 11000);
  assert.equal(base.bits, '思考中… · 最近 42 tok/s · 累计输出 1.2K', '没给 waiting：主链停更，写思考中');
  const hold = MODEL.ctxCardView(ring, 90, true, idle, 11000, 'hold');
  const ask = MODEL.ctxCardView(ring, 90, true, idle, 11000, 'ask');
  assert.equal(hold.bits, '等待后台任务 · 最近 42 tok/s · 累计输出 1.2K', '后台子代理在飞');
  assert.equal(ask.bits, '等待你的回答 · 最近 42 tok/s · 累计输出 1.2K', '等用户回答交互提问');
  // 换的只有第一行：用量、进度条、命中率、估值旁注与不给 waiting 时一模一样
  const rest = (v) => { const o = Object.assign({}, v); delete o.bits; return o; };
  assert.deepEqual(rest(hold), rest(base));
  assert.deepEqual(rest(ask), rest(base));
  // 主链已经停了：就算实时速率还落在时效里（后台子代理的流式帧、或 result 刚清零的那一拍）也不写在生成
  const fresh = { live: 55.5, liveAt: 10000, last: 42 };
  assert.equal(MODEL.ctxCardView(ring, 90, true, fresh, 11000).bits, '生成中（实时估算）55.5 tok/s · 最近 42 tok/s', '对照：不给 waiting 时新鲜的算生成中');
  assert.equal(MODEL.ctxCardView(ring, 90, true, fresh, 11000, 'hold').bits, '等待后台任务 · 最近 42 tok/s');
  assert.equal(MODEL.ctxCardView(ring, 90, true, fresh, 11000, 'ask').bits, '等待你的回答 · 最近 42 tok/s');
  // 回合不在跑就没有「在等」这一说：waiting 给了也不写
  assert.equal(MODEL.ctxCardView(ring, 90, false, idle, 11000, 'hold').bits, '最近 42 tok/s · 累计输出 1.2K', '不忙：没有等待这一行');
  assert.equal(MODEL.ctxCardView(ring, 90, false, idle, 11000, 'ask').bits, '最近 42 tok/s · 累计输出 1.2K');
  // 认不出的、空的 waiting 当没在等
  for (const w of ['', 'later', null, undefined, 0, true]) {
    assert.equal(MODEL.ctxCardView(ring, 90, true, idle, 11000, w).bits, base.bits, 'waiting = ' + String(w));
  }
  // 在等而什么统计数都没有：只有这一行
  assert.equal(MODEL.ctxCardView(ring, 90, true, null, 11000, 'ask').bits, '等待你的回答');
  // 对照（变异）：等待的那一支拿掉——hold 期又写回「思考中…」、速率新鲜时又写「生成中」
  const line = "    const waitLine = waiting === 'hold' ? '等待后台任务' : waiting === 'ask' ? '等待你的回答' : '';\n";
  assert.ok(MODEL_SRC.includes(line), '对照的基准串过时了');
  const nowait = await badModel(line, "    const waitLine = '';\n");
  assert.equal(nowait.ctxCardView(ring, 90, true, idle, 11000, 'hold').bits, '思考中… · 最近 42 tok/s · 累计输出 1.2K', '变异体：hold 期写思考中');
  assert.equal(nowait.ctxCardView(ring, 90, true, fresh, 11000, 'hold').bits, '生成中（实时估算）55.5 tok/s · 最近 42 tok/s', '变异体：hold 期写生成中');
  assert.equal(nowait.ctxCardView(ring, 90, true, idle, 11000, 'ask').bits, '思考中… · 最近 42 tok/s · 累计输出 1.2K', '变异体：等回答期写思考中');
  // 对照（变异）：不看在不在跑——回合已经结束、hold 旗还没摘干净的那一拍也写等待
  const always = await badModel('  if (busy) {\n    const waitLine', '  if (busy || waiting) {\n    const waitLine');
  assert.equal(always.ctxCardView(ring, 90, false, idle, 11000, 'hold').bits, '等待后台任务 · 最近 42 tok/s · 累计输出 1.2K', '变异体：不忙也写等待');
});

test('ctxWaitKind：后台子代理在飞是等后台任务；有一张没答完、没被收走的提问卡是等回答；两样同时在时等回答在前；答完的、在收起的不算', async () => {
  const open = { reqId: 'q1', done: false, submitting: false, leaving: false };
  assert.equal(MODEL.ctxWaitKind(true, undefined), 'hold');
  assert.equal(MODEL.ctxWaitKind(true, []), 'hold');
  assert.equal(MODEL.ctxWaitKind(true, null), 'hold');
  assert.equal(MODEL.ctxWaitKind(false, undefined), '');
  assert.equal(MODEL.ctxWaitKind(false, []), '');
  assert.equal(MODEL.ctxWaitKind(false, [open]), 'ask', '提问卡在场');
  assert.equal(MODEL.ctxWaitKind(true, [open]), 'ask', '两样同时在：等回答在前——那是用户此刻做得了的事');
  // 提交在途（后端还没确认）仍算在等；答完的、被收走的、名单里的空项不算
  assert.equal(MODEL.ctxWaitKind(false, [Object.assign({}, open, { submitting: true })]), 'ask');
  assert.equal(MODEL.ctxWaitKind(false, [Object.assign({}, open, { done: true })]), '', '答完了');
  assert.equal(MODEL.ctxWaitKind(false, [Object.assign({}, open, { leaving: true })]), '', '被收走');
  assert.equal(MODEL.ctxWaitKind(false, [null, undefined]), '');
  assert.equal(MODEL.ctxWaitKind(false, [Object.assign({}, open, { done: true, leaving: true }), open]), 'ask', '前一张还在收起，后一张才算');
  // 对照（变异）：先看 hold——两样同时在时写成了等后台任务，用户看不出该自己去答
  const pick = "  if ((asks || []).some((c) => c && !c.done && !c.leaving)) return 'ask';\n  return hold ? 'hold' : '';";
  assert.ok(MODEL_SRC.includes(pick), '对照的基准串过时了');
  const swap = await badModel(pick, "  if (hold) return 'hold';\n  return (asks || []).some((c) => c && !c.done && !c.leaving) ? 'ask' : '';");
  assert.equal(swap.ctxWaitKind(true, [open]), 'hold', '变异体：等回答被等后台任务盖掉');
  // 对照（变异）：答完的、被收走的也算在等——提交之后的那几百毫秒、收卡过渡里都还写着等回答
  const shut = await badModel("(c) => c && !c.done && !c.leaving)) return 'ask';", "(c) => c)) return 'ask';");
  assert.equal(shut.ctxWaitKind(false, [Object.assign({}, open, { done: true })]), 'ask', '变异体：答完的还说在等');
  assert.equal(shut.ctxWaitKind(false, [Object.assign({}, open, { leaving: true })]), 'ask', '变异体：收走的还说在等');
  // 对照（变异）：不看 hold 旗——只剩等回答
  const noHold = await badModel("  return hold ? 'hold' : '';", "  return '';");
  assert.equal(noHold.ctxWaitKind(true, []), '', '变异体：后台子代理在飞却说什么都没等');
});

test('容量卡：hold 期写「等待后台任务」、等回答期写「等待你的回答」——hold 旗是界面状态仓库里的受管字段，提问卡从 askCards 认；两个都没有时与从前一样', async () => {
  const { _HG, _UI } = await web('harness/base.js');
  const card = { reqId: 'q1', seq: 1, questions: [{}], done: false, submitting: false, leaving: false, answer: null, sent: null };
  const set = (fields) => _UI.set(Object.assign({ ctxRing: { used: 1000, max: 1000000 }, compactBase: 90, busy: true,
    tps: { live: 0, liveAt: 0, last: 42 }, askCards: [] }, fields));
  const line = (text) => '<div class="hg-ctx-line">' + text + '</div>';
  const draw = () => render(createElement(CtxCard, { store: _UI }));
  try {
    set({ hold: false });
    assert.ok(draw().includes(line('思考中… · 最近 42 tok/s')), '既不在 hold、也没有提问卡：照旧写思考中');
    // 后台子代理在飞：投影帧把 hold 旗立起来（v4paint 写 _HG.hold，落进仓库）——卡跟着换
    _HG.hold = true;
    const held = draw();
    assert.ok(held.includes(line('等待后台任务 · 最近 42 tok/s')), held);
    assert.equal(held.includes('思考中'), false, '不再写思考中');
    // 两样同时在：等回答在前
    set({ askCards: [card] });
    assert.ok(draw().includes(line('等待你的回答 · 最近 42 tok/s')), '等回答优先');
    _HG.hold = false;
    assert.ok(draw().includes(line('等待你的回答 · 最近 42 tok/s')), '只有提问卡在场');
    // 答完的那一帧：卡定稿收起，回思考中
    set({ askCards: [Object.assign({}, card, { done: true, leaving: true })] });
    assert.ok(draw().includes(line('思考中… · 最近 42 tok/s')), '答完了：不再等回答');
    // 回合结束：等待这一行随忙闲一起没
    set({ busy: false, askCards: [] });
    assert.ok(draw().includes(line('最近 42 tok/s')), '不忙：没有第一行');
  } finally { set({ busy: false, hold: false, askCards: [] }); }
  // 对照（变异）：组件不把「在等什么」交给视图模型——hold 旗立着、提问卡在场都还写思考中
  const pass = 'void 0, ctxWaitKind(hold, asks))';
  assert.ok(CARD_SRC.includes(pass), '对照的基准串过时了');
  const dom = pageDom({ w: 1000, h: 800 });
  try {
    const store = createStore({ ctxRing: { used: 1000, max: 1000000 }, compactBase: 90, busy: true,
      tps: { live: 0, liveAt: 0, last: 42 }, hold: true, askCards: [card] });
    const m = mount(await loadCard([pass, 'void 0)']));
    const bits = (tree) => tree.props.children[3].props.children;
    assert.equal(bits(m.render({ store, anchor: null, host: { style: {} } })), '思考中… · 最近 42 tok/s', '变异体：没有把在等什么传进去');
    m.unmount();
    // 对照（变异）：组件不看 hold 旗——只剩提问卡那一路
    const noFlag = mount(await loadCard([pass, 'void 0, ctxWaitKind(false, asks))']));
    store.set({ askCards: [] });
    assert.equal(bits(noFlag.render({ store, anchor: null, host: { style: {} } })), '思考中… · 最近 42 tok/s', '变异体：hold 旗立着也写思考中');
    noFlag.unmount();
  } finally { dom.restore(); }
});
