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
import { spawnSync } from 'node:child_process';
import { loadSource, web } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant, readWeb, tick } from './helpers/async-rig.mjs';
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
    { name: '智谱', active: true, models: [{ id: 'a1', ctx: 1000000, default: true, vision: true }, { id: 'a2', ctx: 256000 }] },
    { name: 'Kimi', active: false, models: [{ id: 'k1', ctx: 1310720 }] },
    { name: '空的', active: false, models: [] },
  ] };
  const v = MODEL.modelMenuView(models, 'a2', '');
  assert.deepEqual([v.multi, v.groups.map((g) => g.name)], [true, ['智谱', 'Kimi']], '空方案不列');
  assert.deepEqual(v.groups[0], { name: '智谱', active: true, models: [
    { id: 'a1', conn: '智谱', on: false, win: '1M', def: true, vision: true }, { id: 'a2', conn: '智谱', on: true, win: '256K', def: false, vision: false }] });
  assert.deepEqual(v.groups[1].models, [{ id: 'k1', conn: 'Kimi', on: false, win: '1.25M', def: false, vision: false }]);
  // 同名模型好几家都有：只有会话用的那一家的那一行算「当前在用」
  const same = { groups: [{ name: '甲', active: true, models: [{ id: 'x' }] }, { name: '乙', active: false, models: [{ id: 'x' }] }] };
  assert.deepEqual(MODEL.modelMenuView(same, 'x', '').groups.map((g) => g.models[0].on), [true, false], '没选过方案 = 默认方案');
  assert.deepEqual(MODEL.modelMenuView(same, 'x', '乙').groups.map((g) => g.models[0].on), [false, true]);
  // 会话当前模型带着供应方标识的写法（fc-<方案的标签>/模型名）：照样认得出是哪一行；选了方案看选的，
  // 没选过方案按标识里的标签认是哪家
  const tagged = { groups: [{ name: '甲', tag: 'aaaa1111', active: true, models: [{ id: 'x' }] },
    { name: '乙', tag: 'bbbb2222', active: false, models: [{ id: 'x' }] }] };
  assert.deepEqual(MODEL.modelMenuView(tagged, 'fc-bbbb2222/x', '').groups.map((g) => g.models[0].on), [false, true]);
  assert.deepEqual(MODEL.modelMenuView(tagged, 'fc-bbbb2222/x', '甲').groups.map((g) => g.models[0].on), [true, false]);
  // 后端没给分组：平铺成没有名字的一组；模型表没读到：空
  const flat = MODEL.modelMenuView({ models: ['m1', 'm2'], default: 'm2' }, 'm2', '');
  assert.deepEqual([flat.multi, flat.groups[0].models], [false, [
    { id: 'm1', conn: '', on: false, win: '', def: false, vision: false }, { id: 'm2', conn: '', on: true, win: '', def: true, vision: false }]]);
  assert.deepEqual([MODEL.modelMenuView(null, null, '').groups, MODEL.modelMenuView({ groups: [] }, null, '').groups], [[], []]);
  assert.deepEqual(MODEL.modelMenuView({ models: ['m1', 'm2'], default: 'm2' }, 'fc-bbbb2222/m2', '').groups[0].models.map((m) => m.on),
    [false, true], '带着供应方标识的写法：平铺的也认得出是哪一行');
  // 对照（变异）：平铺的那一路不还原
  const badFlat = await badModel('on: m === now,', 'on: m === cur,');
  assert.deepEqual(badFlat.modelMenuView({ models: ['m1', 'm2'] }, 'fc-bbbb2222/m2', '').groups[0].models.map((m) => m.on),
    [false, false], '变异体：带着供应方标识的当前模型哪一行都对不上');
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

test('overlaySegs：长的路径先匹配、路径里的正则元字符按字面匹配；没引用过路径时整句一段、不衬底', async () => {
  const segs = MODEL.overlaySegs('D:/w/a.js D:/w/a.js.map', ['D:/w/a.js', 'D:/w/a.js.map']);
  assert.deepEqual(segs, [{ t: 'D:/w/a.js', k: 'file' }, { t: ' ', k: '' }, { t: 'D:/w/a.js.map', k: 'file' }]);
  assert.deepEqual(MODEL.overlaySegs('看 @审核 说', []), [{ t: '看 @审核 说', k: '' }], '没有引用过的路径：整句一段');
  assert.deepEqual(MODEL.overlaySegs('', null), []);
  assert.deepEqual(MODEL.overlaySegs('a(b).js', ['a(b).js']), [{ t: 'a(b).js', k: 'file' }], '括号不当成正则分组');
  assert.deepEqual(MODEL.overlaySegs('a(b).js abXjs', ['a(b).js']), [{ t: 'a(b).js', k: 'file' }, { t: ' abXjs', k: '' }],
    '路径里的点只认点本身：长得像的不算');
  // 对照（变异）两处：短的路径先匹配、路径不做字面转义
  const shortFirst = await badModel('b[0].length - a[0].length', 'a[0].length - b[0].length');
  assert.deepEqual(shortFirst.overlaySegs('D:/w/a.js D:/w/a.js.map', ['D:/w/a.js', 'D:/w/a.js.map']).map((s) => s.t),
    ['D:/w/a.js', ' ', 'D:/w/a.js', '.map'], '变异体：长的路径被短的切碎');
  const raw = await badModel("marks.map(([p]) => quote(p)).join('|')", "marks.map(([p]) => p).join('|')");
  assert.equal(raw.overlaySegs('a(b).js abXjs', ['a(b).js']).some((s) => s.k === 'file'), false,
    '变异体：括号当成分组、点当成任意字符——真路径被切碎，反而不衬底');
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
  const think = draw(ThinkPop, { thinkLv: 'high', model: 'glm-5.3-flash', models: { default: 'glm-5.3-flash', groups: [
    { name: '智谱', active: true, models: [{ id: 'glm-5.3-flash', levels: ['low', 'high', 'max'] }] }] } }, NOOP);
  assert.ok(think.includes('思考等级（当场生效）'), '标题照实说：当场生效，不再写「对新会话生效」');
  assert.ok(think.includes('class="hg-pop-item" data-think=""><b>默认</b><span>方案的默认档位，没设就是这个模型的最高档</span>'));
  assert.ok(think.includes('class="hg-pop-item on" data-think="high"><b>高</b><span>想得多</span>'));
  assert.equal((think.match(/data-think=/g) || []).length, 4, '默认一档，加这个模型真有的三档');
  assert.equal(think.includes('tokens'), false, '按 token 算的思考预算是原基座的东西，不再出现在说明里');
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

test('思考弹层：只画当前模型真有的档位——三档的画低 / 高 / 最高，只有开关的画关 / 开，最高一档叫 xhigh 的照「最高」写', () => {
  const models = { default: 'glm-5.3-flash', groups: [{ name: '智谱', active: true, models: [
    { id: 'glm-5.3-flash', levels: ['low', 'high', 'max'], level_default: 'max' },
    { id: 'kimi-k2.6', levels: ['disabled', 'enabled'] },
    { id: 'qwen3.8-max', levels: ['low', 'medium', 'xhigh'] }] }] };
  const rows = (html) => [...html.matchAll(/data-think="([^"]*)"><b>([^<]*)<\/b><span>([^<]*)<\/span>/g)]
    .map((m) => [m[1], m[2], m[3]]);
  const three = draw(ThinkPop, { thinkLv: 'high', model: 'glm-5.3-flash', models }, NOOP);
  assert.deepEqual(rows(three), [['', '默认', '方案的默认档位，没设就是这个模型的最高档'],
    ['low', '低', '想得少、回得快'], ['high', '高', '想得多'], ['max', '最高', '想得最充分']]);
  assert.ok(three.includes('class="hg-pop-item on" data-think="high"'), '当前档染强调色');
  assert.deepEqual(rows(draw(ThinkPop, { thinkLv: 'disabled', model: 'fc-7c79da726/kimi-k2.6', models }, NOOP)).map((r) => r.slice(0, 2)),
    [['', '默认'], ['disabled', '关'], ['enabled', '开']], '只有开关的模型：关 / 开；带着供应方标识的模型名也认得出是哪一行');
  assert.deepEqual(rows(draw(ThinkPop, { thinkLv: 'xhigh', model: 'qwen3.8-max', models }, NOOP)).map((r) => r.slice(0, 2)),
    [['', '默认'], ['low', '低'], ['medium', '中'], ['xhigh', '最高']], 'xhigh 是这个模型的最高档：照「最高」写，值还是 xhigh');
  // 表里没有这个模型、或者当前模型还没给：退到模型表默认模型那一行的档位（这份表的默认是 glm-5.3-flash，三档）
  const byDefault = ['', 'low', 'high', 'max'];
  assert.deepEqual(rows(draw(ThinkPop, { thinkLv: null, model: 'no-such-model', models }, NOOP)).map((r) => r[0]), byDefault,
    '表里没有这一项：画默认模型行的档位');
  assert.deepEqual(rows(draw(ThinkPop, { thinkLv: null, model: null, models }, NOOP)).map((r) => r[0]), byDefault,
    '当前模型还没给（欢迎页刚打开的那一瞬）：同上');
  // 模型表没到：没有哪一行可退，只剩「默认」一项——不退回写死的四档（那四档当前模型未必有）
  assert.deepEqual(rows(draw(ThinkPop, { thinkLv: null, model: 'glm-5.3-flash', models: null }, NOOP)),
    [['', '默认', '方案的默认档位，没设就是这个模型的最高档']]);
  // 点了哪一档，档位的原名原样交回宿主（组件不认识会话页；挂载之后的事不在这里跑）
  assert.match(readWeb('harness/pop/think.jsx'), /on\.popPick\('think', o\.value\)/);
});

test('modelLevels / thinkView：按当前模型在模型表里的档位出选项；表里没有这一项、或这一行没带档位，退到默认模型那一行；'
  + '两边都没有只剩「默认」；xhigh 之上还有档时写「极高」', async () => {
  const groups = [{ name: '甲', active: true, models: [{ id: 'm1', levels: ['low', 'high', 'max'] }, { id: 'm2' }] },
    { name: '乙', models: [{ id: 'm1', levels: ['disabled', 'enabled'] }] }];
  const models = { default: 'm1', groups };       // 写了默认模型的表
  const plain = { groups };                       // 没写默认模型的表
  const three = ['low', 'high', 'max'];
  assert.deepEqual(MODEL.modelLevels('fc-abc/m1', models), three,
    '同名模型好几家都有：取头一家带的（档位只由模型名决定）；带着供应方标识的写法也认');
  // 表里没有这一项、这一行没带档位、或者当前模型还没给：退到模型表默认模型那一行（新会话用的就是它）
  assert.deepEqual(MODEL.modelLevels('m2', models), three, '这一行没带档位：退到默认模型行');
  assert.deepEqual(MODEL.modelLevels('nope', models), three, '表里没有这一项：退到默认模型行');
  assert.deepEqual(MODEL.modelLevels(null, models), three, '当前模型还没给：退到默认模型行');
  // 两边都没有才给 null：表没写默认模型、表里没有这一项，或者表还没到
  assert.equal(MODEL.modelLevels('nope', plain), null, '没写默认模型的表：没得退');
  assert.equal(MODEL.modelLevels('m1', null), null, '表还没到');
  assert.equal(MODEL.modelLevels(null, null), null);
  assert.deepEqual(MODEL.thinkView('m2', models).map((o) => o.value), three, '行不带档位：画默认模型行的档位');
  assert.deepEqual(MODEL.thinkView('m1', models), [
    { value: 'low', label: '低', sub: '想得少、回得快' }, { value: 'high', label: '高', sub: '想得多' },
    { value: 'max', label: '最高', sub: '想得最充分' }]);
  // 都取不到：只剩「默认」一项，不退回写死的四档——那四档当前模型未必有
  assert.deepEqual(MODEL.thinkView('nope', plain), []);
  assert.deepEqual(MODEL.thinkView('m1', null), []);
  const hi = { groups: [{ name: '丙', models: [{ id: 'm3', levels: ['high', 'xhigh', 'max'] }] }] };
  assert.deepEqual(MODEL.thinkView('m3', hi).map((o) => o.label), ['高', '极高', '最高'], 'xhigh 之上还有更高的：写「极高」，不冒充最高');
  // 对照（变异）四处：不看模型表、取不到时不退到默认模型行、xhigh 不看位置恒写最高、带供应方标识的模型名认不出
  const noTable = await badModel('return row(model) || row(models && models.default);', 'return null;');
  assert.deepEqual(noTable.thinkView('m1', models), [], '变异体：三档的模型也一项都画不出');
  const noFallback = await badModel('return row(model) || row(models && models.default);', 'return row(model);');
  assert.equal(noFallback.modelLevels('m2', models), null, '变异体：行不带档位就没得退');
  const rawName = await badModel('const name = bare(_hgModelName(ref));', 'const name = bare(ref);');
  assert.equal(rawName.modelLevels('fc-abc/m1', plain), null, '变异体：带着供应方标识的当前模型找不到那一行');
  const topX = await badModel("v === 'xhigh' && i < levels.length - 1 ? '极高'", "false ? '极高'");
  assert.deepEqual(topX.thinkView('m3', hi).map((o) => o.label), ['高', '最高', '最高'], '变异体：不是最高的 xhigh 也写成最高');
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
  assert.ok(!html.includes('hg-pop-badge'), '不是多模态的模型不打视觉标签');
  // 多模态（支持图片）的模型在名字后打「视觉」标签；标签排在窗口/默认说明之前
  const vision = draw(ModelPop, { models: { default: 'v', groups: [
    { name: '智谱', active: true, models: [{ id: 'v', ctx: 1000000, default: true, vision: true }] }] },
    model: 'v', vendor: '' }, NOOP);
  assert.ok(vision.includes('<b>v</b><span class="hg-pop-badge">视觉</span><span>1M 窗口</span><span>默认</span>'), vision);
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

test('@ 引用下拉：等待中一行占位；每一项带它在表里的下标、选中项带 sel；没有结果不画', () => {
  const on = { ...NOOP, mentionPick() {} };
  assert.equal(draw(MentionDrop, { mention: null }, on), '');
  assert.equal(draw(MentionDrop, { mention: { files: null, sel: -1 } }, on),
    '<div class="hg-mention-drop"><div class="hg-pop-empty">搜索文件…</div></div>');
  assert.equal(draw(MentionDrop, { mention: { files: [], sel: -1 } }, on), '', '没有结果：不画（宿主这时会把它关掉）');
  const m = { at: 1, query: 'b', sel: 1, files: [{ name: 'a.js', path: 'D:/w/a.js' }, { name: 'b.js', path: 'D:/w/b.js' }] };
  const html = draw(MentionDrop, { mention: m }, on);
  assert.equal(html, '<div class="hg-mention-drop">'
    + '<button type="button" class="hg-mention-item" data-mi="0"><b>a.js</b><span>D:/w/a.js</span></button>'
    + '<button type="button" class="hg-mention-item sel" data-mi="1"><b>b.js</b><span>D:/w/b.js</span></button></div>');
  // 按下就选、不等松开（抢在输入框失焦之前）；选中项交回的是下标
  const src = readWeb('harness/pop/mention.jsx');
  assert.match(src, /onMouseDown=\{\(e\) => \{ e\.preventDefault\(\); on\.mentionPick\(r\.mi\); \}\}/);
});

test('输入框衬底：引用过的文件路径衬底色，正文原样（@ 后面不是路径的文字不衬）；没有要衬的就不输出任何 span', () => {
  const on = { ...NOOP };
  const wrap = (inner) => '<div class="hg-input-overlay" aria-hidden="true">' + inner + '</div>';
  assert.equal(draw(InputOverlay, { overlay: null }, on), wrap(''));
  const html = draw(InputOverlay, { overlay: { text: '@审核 看 D:/w/a.js <b>', files: ['D:/w/a.js'] } }, on);
  assert.equal(html, wrap('@审核 看 <span class="hg-mention-hl">D:/w/a.js</span> &lt;b&gt;'));
  // 长的路径先匹配：短的路径不会把长的切碎
  const two = draw(InputOverlay, { overlay: { text: 'D:/w/a.js D:/w/a.js.map', files: ['D:/w/a.js', 'D:/w/a.js.map'] } }, on);
  assert.equal(two, wrap('<span class="hg-mention-hl">D:/w/a.js</span> <span class="hg-mention-hl">D:/w/a.js.map</span>'));
  assert.equal(draw(InputOverlay, { overlay: { text: 'D:/w/a(b).js', files: ['D:/w/a(b).js'] } }, on),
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

test('子代理模型模态：定义里写了模型、基座却不认的子代理列出来说一声——只说，没有可改的', () => {
  // 接线：managers.js 把后端单列的 following_defs 交给视图；后端没给就是空名单
  const fn = cutFn(readWeb('harness/managers.js'), 'function hgSubagentManager(init, picked, dfltName, vendors) {', '  ');
  const rig = (src, init) => {
    const got = {};
    const ctx = {
      subagentView: () => ({ cur: '' }), SubagentCfg: 'SubagentCfg', nodes: { wrap: 'wrap' },
      openModal: (wrap, comp, props, sel) => { got.props = props; got.sel = sel; return 'promise'; },
    };
    vm.runInNewContext(src + '\nthis.r = hgSubagentManager;', ctx);
    got.back = ctx.r(init, '', '智谱', ['智谱']);
    return got;
  };
  const list = { following_defs: [{ type: 'scout', model: 'glm-5.3' }] };
  const good = rig(fn, list);
  assert.equal(good.back, 'promise', '照旧把打开模态的那一口交回去');
  assert.equal(good.sel, '[data-hg-sa-model]', '落点还在模型下拉上');
  assert.deepEqual(plain(good.props.view.followingDefs), [{ type: 'scout', model: 'glm-5.3' }], '后端单列的名单交给了视图');
  assert.deepEqual(plain(rig(fn, {}).props.view.followingDefs), [], '后端没给：空名单');
  // 对照：接线那一行拿掉，名单就到不了视图
  const bad = mutant(fn, 'view.followingDefs = (init.following_defs || []).map((d) => ({ type: d.type, model: d.model }));', '');
  assert.equal(rig(bad, list).props.view.followingDefs, undefined, '变异体：名单没交给视图');
  // 画面：那一块列出来，标题如实说「实际跟随主会话」；名字照显示；外部文本过转义；没有「改成跟随当前模型」的按钮
  const base = MODEL.subagentView({ is_default: true, name: '智谱', models: ['k1'] }, '', '智谱', ['智谱']);
  const html = render(createElement(SubagentCfg, { view: { ...base,
    followingDefs: [{ type: 'scout', model: 'glm-5.3' }, { type: 'a<b', model: 'sonnet' }] }, onClose() {} }));
  assert.ok(html.includes('data-hg-sa-following="true"'), '那一块画出来了');
  assert.ok(html.includes('定义文件里写了模型、基座却不认这个写法的子代理（实际跟随主会话）'), '标题如实：实际是跟随主会话');
  assert.ok(html.includes('data-hg-sa-fol="scout"') && html.includes('定义里写的是 glm-5.3'), '看得出定义里写的是什么');
  assert.ok(html.includes('data-hg-sa-fol="a&lt;b"') && html.includes('<b>a&lt;b</b>'), '定义里的名字是外部文本：过转义');
  assert.equal(html.includes('data-hg-sa-fix'), false, '只说一声：它已经是跟随主会话了，没有可改的');
  // 对照：名单是空的、或后端没给这一项，不给那一块
  for (const view of [base, { ...base, followingDefs: [] }]) {
    assert.equal(render(createElement(SubagentCfg, { view, onClose() {} })).includes('data-hg-sa-following'), false);
  }
});

test('legacyView / legacyText：迁移账的每一条一句说清——原来写的什么、现在钉在哪、迁不了与没导入的原因', async () => {
  const row = (status, extra) => Object.assign({ file: 'designer.md', name: 'designer', source_model: 'glm-5.3',
    model_id: 'glm-5.3', profile: '智谱', status, kind: 'model' }, extra || {});
  const init = { legacy_dir: 'D:/z/storage/agents', legacy_ok: true, legacy_defs: [
    row('projected'), row('kept', { model_id: 'glm-x', profile: null, why: '哪个方案的模型表里都没有「glm-x」' }),
    row('failed', { why: 'OSError: 拒绝访问', source: 'C:/u/.claude/agents/old.md', name: 'old', file: 'old.md', profile: null }),
    row('skipped_exists', { profile: null }), row('absent'), row('user_edited'),
    row('imported', { kind: 'inherit', source_model: null, profile: null }),
    row('imported', { kind: 'fixed', source_model: 'custom:a:b', profile: null })] };
  const v = MODEL.legacyView(init);
  assert.deepEqual([v.ok, v.dir, v.rows.length, v.rows[2].type], [true, 'D:/z/storage/agents', 8, 'old']);
  assert.deepEqual(v.rows.map((r) => r.bad), [false, true, true, false, true, false, false, false], '迁不了、导入没成、这家方案没有它的要提醒');
  assert.deepEqual(v.rows.map((r) => r.text), [
    '原来写的是 glm-5.3；钉在方案「智谱」的 glm-5.3，每条会话启动时校正成它自己方案的同一个模型',
    '原来写的是 glm-5.3；迁不了：哪个方案的模型表里都没有「glm-x」。已原样导入，按跟随主会话的模型走；要指定模型，改它的 model 行',
    '原来写的是 glm-5.3；导入没成：OSError: 拒绝访问。可以手动把 C:/u/.claude/agents/old.md 放到 D:/z/storage/agents',
    '原来写的是 glm-5.3；这边已经有同名的定义，旧的那份没导入（现有的那一份不动）',
    '原来写的是 glm-5.3；钉在方案「智谱」的 glm-5.3。没有这个模型的方案里派它起不来，可以改成跟随当前模型',
    '原来写的是 glm-5.3；model 行你改过，不再跟着会话的方案走',
    '原来没写模型，跟随主会话的模型；已原样导入',
    '原来写的是 custom:a:b；是基座认的具体写法，原样导入']);
  assert.deepEqual(MODEL.legacyView({}).rows, [], '没迁过：空名单');
  assert.equal(MODEL.legacyView({ legacy_ok: false }).ok, false, '账读不出来要说一声');
  // 后端没给原因的迁不了 / 没导入：也有话可说，不出 undefined
  assert.ok(MODEL.legacyText({ status: 'kept' }, '').includes('解析不出模型'));
  assert.ok(MODEL.legacyText({ status: 'failed' }, '').includes('原因不明'));
  // 导入时补的档位也写在说法里：指定了具体模型的定义必须带着档位，用户要知道它按哪一档派
  assert.ok(MODEL.legacyText(row('projected', { level: 'max' }), '').includes('方案「智谱」的 glm-5.3，最高档，'));
  assert.ok(MODEL.legacyText(row('projected', { level: 'weird' }), '').includes('glm-5.3，weird档'), '认不出的档位照原名写');
  // 对照（变异）两处：迁不了的说成迁成了、要提醒的没标出来
  const wrong = await badModel("case 'kept': return wrote + '；迁不了：'", "case 'keptX': return wrote + '；迁不了：'");
  const keptText = wrong.legacyText(row('kept', { why: '找不到' }), '');
  assert.ok(keptText.includes('钉在') && !keptText.includes('迁不了'), '变异体：迁不了的说成「钉在方案上」');
  const noBad = await badModel("bad: ['kept', 'failed', 'absent'].includes(d.status)", 'bad: false');
  assert.deepEqual(noBad.legacyView(init).rows.map((r) => r.bad), init.legacy_defs.map(() => false), '变异体：迁不了的没有标出来');
  // 画面：那一块列出来；名字过转义；没迁过不画；账读不出来时单独一句
  const base = MODEL.subagentView({ is_default: true, name: '智谱', models: ['k1'] }, '', '智谱', ['智谱']);
  assert.equal(render(createElement(SubagentCfg, { view: base, onClose() {} })).includes('data-hg-sa-legacy'), false, '没迁过不画');
  const withLegacy = MODEL.subagentView({ is_default: true, name: '智谱', models: ['k1'], legacy_ok: true,
    legacy_dir: 'D:/z/storage/agents', legacy_defs: [row('projected'), row('kept', { name: 'a<b', file: 'a<b.md', why: '找不到' })] },
  '', '智谱', ['智谱']);
  const html = render(createElement(SubagentCfg, { view: withLegacy, onClose() {} }));
  assert.ok(html.includes('data-hg-sa-legacy="true"') && html.includes('从 Claude 时代迁过来的子代理定义'));
  assert.ok(html.includes('data-hg-sa-leg="designer.md"') && html.includes('每条会话启动时校正成它自己方案的同一个模型'));
  assert.ok(html.includes('data-hg-sa-leg="a&lt;b.md"') && html.includes('<b>a&lt;b</b>'), '名字是外部文本：过转义');
  assert.ok(html.includes('迁不了：找不到'), '迁不了的原因照后端给的写');
  assert.equal(html.includes('data-hg-sa-legacy-bad'), false, '账读得出来：没有那句提醒');
  const broken = render(createElement(SubagentCfg, { view: MODEL.subagentView({ legacy_ok: false }, '', '智谱', ['智谱']), onClose() {} }));
  assert.ok(broken.includes('data-hg-sa-legacy-bad="true"') && broken.includes('迁移记录读不出来'));
});

test('子代理模型模态：画出来的是表单，按钮交回结果', () => {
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
});

test('容量卡：用量、命中率、速度；估值只在旁注；界面状态里没有占比时下半张不出', () => {
  const html = render(createElement(CtxCard, {
    store: createStore({ ctxRing: { used: 427300, max: 1000000 }, compactBase: 90, busy: true,
      tps: { last: 42, hit: 63, liveToks: 3000 } }),
  }));
  assert.equal(html, '<div class="hg-ctx-head"><b>上下文容量</b><span>427.3K/1M（42%）</span></div>'
    + '<div class="hg-ctx-bar"><i style="width:42.73%;background:var(--accent)"></i></div>'
    + '<div class="hg-ctx-line">平均缓存命中率 63%</div>'
    + '<div class="hg-ctx-line">思考中… · 最近 42 tok/s</div><div class="hg-ctx-dim">生成中 +3.0K（估值，不计入上方）</div>');
});

// ---------------------------------------------------------------- 容量卡的估算占比（画出来是什么样）

const BD = { ok: true, sid: 's', state: 'ok', phase: 'request', parts: [
  { id: 'system_tool_schemas', label: '系统工具', tokens: 27802, pct: 78.6,
    items: [{ name: 'CronCreate', tokens: 3073 }, { name: 'Bash', tokens: 2923 }] },
  { id: 'messages', label: '消息', tokens: 459, pct: 21.4, items: [] },
] };
const BLOCK = '<div class="hg-ctx-parts"><div class="hg-ctx-cap"><b>估算占比</b></div>'
  + '<div class="hg-ctx-seg"><i data-k="system_tool_schemas" style="width:78.6%"></i>'
  + '<i data-k="messages" style="width:21.4%"></i></div>'
  + '<div class="hg-ctx-legend">'
  + '<div class="hg-ctx-leg"><button type="button" class="hg-ctx-row hg-ctx-toggle" data-ctx-part="system_tool_schemas" '
  + 'aria-expanded="false"><i class="hg-ctx-dot" data-k="system_tool_schemas"></i>'
  + '<span class="hg-ctx-name">系统工具</span><span class="hg-ctx-num">78.6%</span></button></div>'
  + '<div class="hg-ctx-leg"><div class="hg-ctx-row" data-ctx-part="messages"><i class="hg-ctx-dot" data-k="messages"></i>'
  + '<span class="hg-ctx-name">消息</span><span class="hg-ctx-num">21.4%</span></div></div>'
  + '</div></div>';
const onlyParts = (ctxBreakdown) => draw(CtxCard, { ctxRing: null, compactBase: null, busy: false, tps: null, ctxBreakdown });
const caption = (note) => '<div class="hg-ctx-parts"><div class="hg-ctx-cap"><b>估算占比</b>'
  + '<span class="hg-ctx-dim"> · ' + note + '</span></div></div>';
/** 容量产物的源码：画法对照要改坏它再加载（文件后面另有一份给桩链用，那里有它的位置）。 */
const CARD_RAW = readWeb('harness/pop/ctxcard.js').replace(/\r\n/g, '\n');

test('容量卡的估算占比：拿到数据——总量条之后、命中率之前出这一块；分段条每段的宽度就是占比，图例是类别名与百分比；'
  + '明细默认不展开；请求相不带说明', () => {
  const html = onlyParts(BD);
  const at = html.indexOf(BLOCK);
  assert.ok(at > 0, '整块在');
  assert.ok(html.slice(0, at).endsWith('background:var(--accent)"></i></div>'), '紧跟在总量条之后');
  assert.ok(html.slice(at + BLOCK.length).startsWith('<div class="hg-ctx-line">平均缓存命中率 —</div>'), '命中率紧随其后');
  assert.ok(!html.includes('hg-ctx-items'), '明细默认不展开');
  assert.ok(html.includes('<div class="hg-ctx-cap"><b>估算占比</b></div>'), '请求相的小标题后面不带说明');
  // 视图函数只整形不改数：占比拼成带百分号的串，明细照后端给的次序与引用
  const v = MODEL.ctxPartsView(BD);
  assert.deepEqual(plain(v.parts.map((p) => [p.id, p.label, p.pct])), [['system_tool_schemas', '系统工具', '78.6%'], ['messages', '消息', '21.4%']]);
  assert.equal(v.parts[0].items, BD.parts[0].items);
  assert.equal(v.note, '');
});

test('容量卡的估算占比·空态与预演：没在跑、基座不支持、读不到各一句；预演相带「预估下一次请求」；界面状态里没这一份时整块不出', () => {
  const notes = [['not_running', '发送一条消息后可看'], ['unsupported', '当前基座版本不支持占比'], ['failed', '占比暂时读不到']];
  for (const [why, note] of notes) {
    const html = onlyParts({ ok: true, state: 'empty', why });
    assert.ok(html.includes(caption(note)), why);
    assert.ok(!html.includes('hg-ctx-seg'), '空态没有分段条');
  }
  assert.ok(onlyParts({ ok: true, state: 'empty', why: 'from_a_newer_backend' }).includes(caption('占比暂时读不到')),
    '认不得的原因也有一句，不留空');
  for (const odd of [{}, { ok: false, err: '会话不存在' }]) {
    assert.ok(onlyParts(odd).includes(caption('占比暂时读不到')), '有一份读不懂的应答：说读不到，不留空 ' + JSON.stringify(odd));
  }
  const one = [{ id: 'skills', label: '技能', pct: 100, items: [] }];
  assert.ok(onlyParts({ ok: true, state: 'ok', phase: 'draft-preview', parts: one })
    .includes('<b>估算占比</b><span class="hg-ctx-dim"> · 预估下一次请求</span>'));
  for (const none of [undefined, null, 'x']) {
    assert.ok(!onlyParts(none).includes('hg-ctx-parts'), '没给：整块不出 ' + String(none));
    assert.equal(MODEL.ctxPartsView(none), null);
  }
  // 卡片认的是视图函数出口上的那一项：给了占比，出去的 parts 与单独调一样；总量那一路不受占比影响
  const whole = MODEL.ctxCardView({ used: 427300, max: 1000000 }, 90, true, { last: 42, hit: 63 }, void 0, void 0, BD);
  assert.deepEqual([whole.head, whole.pct, whole.hit, whole.bits], ['427.3K/1M（42%）', 42.73, '63%', '思考中… · 最近 42 tok/s'],
    '有了占比，总量条的数一个不变');
  assert.deepEqual(plain(whole.parts), plain(MODEL.ctxPartsView(BD)));
  assert.equal(MODEL.ctxCardView(null, null, false, null, void 0, void 0, null).parts, null, '不给占比那一路：这一项是空的，下半张不出');
});

/** 空态的那三句与认不得的原因时落的那一句（后端的 why）。 */
const NOTE_OF = { not_running: '发送一条消息后可看', unsupported: '当前基座版本不支持占比', failed: '占比暂时读不到' };

test('容量卡的估算占比·视图函数的数据：照后端给的次序与名字，占比带百分号、明细原样；七类都在时报全；'
  + '预演相带说明、请求相不带；三种空态各一句、认不得的原因落在「读不到」', () => {
  const seven = [
    { id: 'system_tool_schemas', label: '系统工具', tokens: 27802, pct: 78.6, items: [{ name: 'Bash', tokens: 2923 }] },
    { id: 'meta_user_context', label: '其他', tokens: 2900, pct: 8.2, items: [{ name: 'AGENTS.md', tokens: 1200 }] },
    { id: 'mcp_tool_schemas', label: 'MCP 工具', tokens: 3100, pct: 8.9, items: [] },
    { id: 'skills', label: '技能', tokens: 630, pct: 6.3, items: [] },
    { id: 'system_prompt', label: '系统提示词', tokens: 560, pct: 5.6, items: [] },
    { id: 'tool_prompt', label: '工具说明', tokens: 300, pct: 0.8, items: [] },
    { id: 'messages', label: '消息', tokens: 459, pct: 1.3, items: [] },
  ];
  const db = (phase, parts) => ({ ok: true, sid: 's', state: 'ok', phase, parts });
  const v = MODEL.ctxPartsView(db('request', seven));
  assert.deepEqual(plain(v.parts.map((p) => [p.id, p.label, p.pct])), seven.map((p) => [p.id, p.label, p.pct + '%']));
  assert.deepEqual(plain(v.parts.map((p) => p.items.length)), [1, 1, 0, 0, 0, 0, 0]);
  assert.equal(v.parts[0].items, seven[0].items, '明细照后端给的引用，不另拷一份');
  assert.equal(v.note, '', '请求相不带说明');
  assert.equal(MODEL.ctxPartsView(db('draft-preview', seven)).note, '预估下一次请求');
  // 缺明细的类别当没有明细；占比不是数的也不替它算
  const thin = MODEL.ctxPartsView(db('request', [{ id: 'messages', label: '消息', pct: 12 }]));
  assert.deepEqual(plain(thin.parts), [{ id: 'messages', label: '消息', pct: '12%', items: [] }]);
  assert.equal(MODEL.ctxPartsView(db('request', [])).parts.length, 0);
  for (const [why, note] of Object.entries(NOTE_OF)) {
    assert.deepEqual(plain(MODEL.ctxPartsView({ ok: true, sid: 's', state: 'empty', why })), { note, parts: null }, why);
  }
  assert.deepEqual(plain(MODEL.ctxPartsView({ ok: true, sid: 's', state: 'empty', why: 'from_a_newer_backend' })),
    { note: NOTE_OF.failed, parts: null }, '认不得的原因也有一句，不留空');
  assert.deepEqual(plain(MODEL.ctxPartsView({})), { note: NOTE_OF.failed, parts: null }, '有一份读不懂的应答：说读不到');
});

test('对照（变异）容量卡的估算占比·视图函数五处（空态的那一句、预演相的说明、占比没拼成带百分号的串、没给也有一块、'
  + '不认占比那一路）与组件一处（没把界面状态里的占比交给视图函数）', async () => {
  const NOTE = "not_running: '发送一条消息后可看',";
  const DRAFT = "note: bd.phase === 'draft-preview' ? '预估下一次请求' : '',";
  const PCT = "pct: p.pct + '%',";
  const GIVEN = "if (!bd || typeof bd !== 'object') return null;";
  const HANDED = 'parts: ctxPartsView(bd),';
  const HAND_IT = 'ctxCardView(ring, base, busy, tps, void 0, ctxWaitKind(hold, asks), bd)';
  assert.ok([NOTE, DRAFT, PCT, GIVEN, HANDED].every((s) => MODEL_SRC.includes(s)), '视图模型的基准串过时了');
  assert.ok(CARD_RAW.includes(HAND_IT), '组件产物的基准串过时了');
  const mustThrow = (fn, what) => assert.throws(fn, assert.AssertionError, what);
  const NONE = [null, null, false, null];
  const EMPTY = { ok: true, state: 'empty', why: 'not_running' };
  const DRAFTING = { ok: true, state: 'ok', phase: 'draft-preview', parts: [{ id: 'skills', label: '技能', pct: 100, items: [] }] };
  const FIELDS = { ctxRing: null, compactBase: null, busy: false, tps: null };
  // 空态的那一句换了
  const quiet = await badModel(NOTE, "not_running: '稍后再试',");
  assert.equal(quiet.ctxCardView(...NONE, void 0, void 0, EMPTY).parts.note, '稍后再试', '变异体');
  mustThrow(() => assert.equal(quiet.ctxCardView(...NONE, void 0, void 0, EMPTY).parts.note, '发送一条消息后可看'),
    '空态的那一句换了：原断言必须翻红');
  // 预演相不带说明
  const draftless = await badModel(DRAFT, "note: '',");
  assert.equal(draftless.ctxCardView(...NONE, void 0, void 0, DRAFTING).parts.note, '', '变异体');
  mustThrow(() => assert.ok(draftless.ctxCardView(...NONE, void 0, void 0, DRAFTING).parts.note.includes('预估下一次请求')),
    '预演相不带说明：原断言必须翻红');
  // 丢了百分号就成了裸数字，React 当成像素：78.6px 宽的一小条
  const bare = await badModel(PCT, 'pct: p.pct,');
  assert.equal(bare.ctxCardView(...NONE, void 0, void 0, BD).parts.parts[0].pct, 78.6, '变异体：占比丢了单位');
  // 界面状态里没这一份时也有一块
  const eager = await badModel(GIVEN, "if (!bd || typeof bd !== 'object') return { note: '', parts: null };");
  assert.equal(eager.ctxCardView(...NONE, void 0, void 0, undefined).parts.note, '', '变异体');
  mustThrow(() => assert.equal(eager.ctxPartsView(undefined), null), '没给也有一块：原断言必须翻红');
  // 视图函数不认占比那一路：给了数据也没有
  const deaf = await badModel(HANDED, 'parts: null,');
  assert.equal(deaf.ctxCardView(...NONE, void 0, void 0, BD).parts, null, '变异体');
  // 组件没把界面状态里的占比交给视图函数：拿得到数据也画不出这一块
  const blind = (await loadSource(mutant(CARD_RAW, HAND_IT, 'ctxCardView(ring, base, busy, tps)') + '\n// ' + Math.random() + '\n',
    'harness/pop/ctxcard.js')).CtxCard;
  assert.ok(!draw(blind, { ...FIELDS, ctxBreakdown: BD }).includes('hg-ctx-parts'), '变异体：状态里有占比也不出这一块');
  mustThrow(() => assert.ok(draw(blind, { ...FIELDS, ctxBreakdown: BD }).includes(BLOCK)), '组件没把占比交给视图函数：原断言必须翻红');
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
    applyThink: (...a) => log.push(['think', ...a]),
    setProj: (d) => log.push(['proj', d]), renderOverlay: (t) => log.push(['overlay', t]),
    pywebview: { api: { pick_dir: async () => 'D:/picked' } },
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
  assert.deepEqual(r.log, [['closePop'], ['think', 'high']],
    '思考档整段交给 applyThink（会话没建时它是建会话的参数、已建的会话上当场切），popPick 不分情况、不丢会话');
  assert.equal(r.ctx._HG.thinkLv, null, '档位由 applyThink 改，这里不先改');
  r.ctx._HG.sid = 's9';
  r.log.length = 0;
  r.ctx.pick('think', 'max');
  assert.deepEqual(r.log, [['closePop'], ['think', 'max']], '有会话号：同一个入口');
  assert.equal(r.ctx._HG.thinkLv, null, '档位由 applyThink 按后端的结果改，这里不先改');
  r.ctx.pick('think', '');
  assert.deepEqual(r.log.slice(2), [['closePop'], ['think', '']], '空串原样交下去（后端认成方案默认）');
  r.ctx._HG.sid = null;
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
  // 对照：已建的会话上切档位不许只改本地状态——那样基座还在用旧档位
  const localOnly = pickRig(["} else if (kind === 'think') applyThink(v || '');",
                             "} else if (kind === 'think') _HG.thinkLv = v || null;"]);
  localOnly.ctx._HG.sid = 's9';
  localOnly.ctx.pick('think', 'max');
  assert.deepEqual(localOnly.log, [['closePop']], '变异体：有会话号却没让基座换档位');
  assert.equal(localOnly.ctx._HG.thinkLv, 'max');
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

// ---------------------------------------------------------------- 容量卡的明细（挂载之后才有的开合）

/** 挂上容量卡，交回「图例的行」与「点第几行」：占比块是卡片里的一个子组件，桩不往下展开，这里手动挂它。
 *  每读一次行都重画一遍——开合是组件自己的状态，重画才看得到。 */
async function partsRig(patch, parts) {
  const store = createStore({ ctxRing: null, compactBase: null, busy: false, tps: null,
    ctxBreakdown: { ok: true, state: 'ok', phase: 'request', parts } });
  const m = mount(await loadCard(patch));
  const card = m.render({ store, anchor: null, host: null });
  const block = card.props.children.find((c) => c && typeof c.type === 'function');
  assert.equal(block.type.name, 'CtxParts', '占比块紧跟在总量条之后');
  const inner = mount(block.type);
  const rows = () => inner.render(block.props).props.children[1].props.children[1].props.children;
  return { m, inner, rows, click: (i) => rows()[i].props.children[0].props.onClick() };
}
const isOpen = (rows) => rows.map((leg) => leg.props.children[1] !== null);
const DETAIL = [
  { id: 'system_tool_schemas', label: '系统工具', pct: '78.6%', items: [{ name: 'CronCreate', tokens: 3073 }] },
  { id: 'skills', label: '技能', pct: '16.3%', items: [{ name: 'zcode-guide', tokens: 255 }, { name: 'fc-docx', tokens: 252 }] },
  { id: 'messages', label: '消息', pct: '5.1%', items: [] },
];
/** 点开的次序：默认都收着 → 点第一行开它 → 点第二行换成它 → 再点第二行收起。 */
function toggling(r) {
  assert.deepEqual(isOpen(r.rows()), [false, false, false], '默认不展开');
  r.click(0);
  assert.deepEqual(isOpen(r.rows()), [true, false, false], '点开第一类');
  r.click(1);
  assert.deepEqual(isOpen(r.rows()), [false, true, false], '同一时刻只开一类');
  r.click(1);
  assert.deepEqual(isOpen(r.rows()), [false, false, false], '再点收起');
}

test('容量卡的明细·挂载之后：默认不展开；点有明细的那一行展开这一类、再点收起；同一时刻只开一类；'
  + '没有明细的行不是按钮；明细照后端给的次序，名字全文在悬浮提示里', async () => {
  const dom = pageDom();
  try {
    const r = await partsRig(null, DETAIL);
    const row = (leg) => leg.props.children[0];
    const rows = r.rows();
    assert.deepEqual(rows.map((leg) => [row(leg).type, row(leg).props['data-ctx-part'], row(leg).props['aria-expanded']]),
      [['button', 'system_tool_schemas', false], ['button', 'skills', false], ['div', 'messages', undefined]],
      '有明细的行是按钮并报开合，没有明细的行是普通文字');
    toggling(r);
    r.click(0);
    const items = r.rows()[0].props.children[1];
    assert.equal(items.type, 'ul');
    assert.deepEqual(items.props.children.map((li) => [li.props.title,
      li.props.children[0].props.children, li.props.children[1].props.children]), [['CronCreate', 'CronCreate', 3073]]);
    assert.equal(row(r.rows()[0]).props['aria-expanded'], true);
    r.click(1);
    assert.deepEqual(r.rows()[1].props.children[1].props.children.map((li) => li.props.children[0].props.children),
      ['zcode-guide', 'fc-docx'], '明细照后端给的次序');
    r.m.unmount();
    // 指令文件的本机路径照显示，不截不藏
    const path = await partsRig(null, [{ id: 'meta_user_context', label: '其他', pct: '100%',
      items: [{ name: 'D:\\work\\AGENTS.md', tokens: 1812 }] }]);
    path.click(0);
    const li = path.rows()[0].props.children[1].props.children[0];
    assert.deepEqual([li.props.title, li.props.children[0].props.children], ['D:\\work\\AGENTS.md', 'D:\\work\\AGENTS.md']);
    path.m.unmount();
  } finally { dom.restore(); }
});

test('对照（变异）容量卡的明细·开合两处：再点不收起、一上来就展开', async () => {
  const TOGGLE = 'onClick: () => setOpen(open === p.id ? null : p.id),';
  const INITIAL = 'const [open, setOpen] = useState(null);';
  assert.ok([TOGGLE, INITIAL].every((s) => CARD_SRC.includes(s)), '对照的基准串过时了');
  for (const [patch, what] of [
    [[TOGGLE, 'onClick: () => setOpen(p.id),'], '再点不收起：同一组断言必须翻红'],
    [[INITIAL, 'const [open, setOpen] = useState("system_tool_schemas");'], '一上来就展开：同一组断言必须翻红'],
  ]) {
    const dom = pageDom();
    try {
      const r = await partsRig(patch, DETAIL);
      assert.throws(() => toggling(r), assert.AssertionError, what);
      r.m.unmount();
    } finally { dom.restore(); }
  }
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

test('容量卡的悬浮链（fx.js 的 _hgCtxCardBind）：进 180 毫秒开、出 260 毫秒关，两下延迟都挂在标签页的销毁信号上；'
  + '节点交进来几次都只绑一次；占比那一趟的凭据也是这时换成跟着销毁信号走的', () => {
  const BIND = cutFn(readWeb('harness/fx.js').replace(/\r\n/g, '\n'), 'function _hgCtxCardBind() {', '  ');
  /** 切出来的函数放进 vm：圆环节点、定时器、信号、凭据件全是替身，调用都记下来。 */
  const rig = (src, conn) => {
    const ring = new Target(), calls = [], cleared = [], opened = [], closed = [], guards = [];
    const ctx = {
      _hgCostEl: ring, _hgCtxHoverT: 0, _hgConn: conn, _hgCtxBdReq: 'before',
      tabSignal: (c) => 'SIG:' + c.id,
      timeout: (fn, ms, sig) => { calls.push([fn, ms, sig]); return calls.length; },
      clearTimeout: (id) => { cleared.push(id); },
      guard: (sig) => { guards.push(sig); return { sig }; },
      _hgCtxCardOpen: () => { opened.push(1); }, _hgCtxCardClose: () => { closed.push(1); },
    };
    vm.createContext(ctx);
    vm.runInContext(src + '\nthis.bind = _hgCtxCardBind;', ctx);
    return { ring, calls, cleared, opened, closed, guards, req: () => ctx._hgCtxBdReq, bind: ctx.bind };
  };
  const r = rig(BIND, { id: 'c1' });
  r.bind(); r.bind(); r.bind();
  assert.deepEqual([r.ring.count('mouseenter'), r.ring.count('mouseleave')], [1, 1], '只绑一次');
  assert.deepEqual(r.guards, ['SIG:c1'], '占比那一趟的凭据只换一次，跟着这页的销毁信号走');
  assert.equal(r.req().sig, 'SIG:c1');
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
  assert.deepEqual(n.guards, [undefined], '还没有连接：凭据也不挂信号');
  // 对照（变异）三处：进的那一下不带信号；出的那一下不带信号；凭据不挂销毁信号
  const cases = [
    ['进的那一下不带信号', ['_hgCtxCardOpen, 180, _hgConn ? tabSignal(_hgConn) : undefined', '_hgCtxCardOpen, 180, undefined'], 0],
    ['出的那一下不带信号', ['_hgCtxCardClose, 260, _hgConn ? tabSignal(_hgConn) : undefined', '_hgCtxCardClose, 260, undefined'], 1],
  ];
  for (const [what, patch, at] of cases) {
    const b = rig(mutant(BIND, patch[0], patch[1]), { id: 'c1' });
    b.bind();
    b.ring.fire('mouseenter'); b.ring.fire('mouseleave');
    assert.equal(b.calls[at][2], undefined, what + '：变异体');
    assert.equal(b.calls[1 - at][2], 'SIG:c1', what + '：另一处没动（判据分得清两处）');
    assert.equal(b.guards[0], 'SIG:c1', what + '：凭据那一处没动');
  }
  const g = rig(mutant(BIND, '_hgCtxBdReq = guard(_hgConn ? tabSignal(_hgConn) : undefined);', '_hgCtxBdReq = guard();'), { id: 'c1' });
  g.bind();
  g.ring.fire('mouseenter'); g.ring.fire('mouseleave');
  assert.equal(g.guards[0], undefined, '凭据不挂销毁信号：变异体');
  assert.deepEqual(g.calls.map((c) => c[2]), ['SIG:c1', 'SIG:c1'], '开与关那两下没动');
});

test('容量卡的关闭（fx.js 的 _hgCtxCardClose）：mountInto 返回的是卸载函数——调掉它、摘掉节点；卸载抛错也不挡摘节点；'
  + '在途的那一趟占比顺手作废', () => {
  const CLOSE_RAW = readWeb('harness/fx.js');
  const eol = CLOSE_RAW.includes('\r\n') ? '\r\n' : '\n';
  const CLOSE = cutFn(CLOSE_RAW.replace(/\r\n/g, '\n'), 'function _hgCtxCardClose() {', '  ');
  /** 切出来的函数放进 vm：卸载器、节点、销毁信号、凭据全是替身，调用都记下来。 */
  const rig = (src, root) => {
    const removed = [], aborted = [], cleared = [], revoked = [];
    const el = { remove: () => removed.push(1) };
    const ac = { abort: () => aborted.push(1) };
    const ctx = {
      _hgCtxHoverT: 1, clearTimeout: (id) => cleared.push(id),
      _hgCtxCardAc: ac, _hgCtxCardRoot: root, _hgCtxCardEl: el,
      _hgCtxBdReq: { revoke: () => revoked.push(1) },
    };
    vm.createContext(ctx);
    vm.runInContext(src + '\nthis.close = _hgCtxCardClose;', ctx);
    return { ctx, removed, aborted, cleared, revoked, close: ctx.close };
  };
  // 正常形态：mountInto 返回卸载函数
  let un = 0;
  const a = rig(CLOSE, () => { un++; });
  a.close();
  assert.deepEqual([un, a.removed.length, a.aborted.length, a.cleared, a.revoked.length], [1, 1, 1, [1], 1],
    '卸载函数调掉、节点摘掉、信号摘掉、延迟清掉、在途的占比那一趟作废');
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
  // 对照（变异）关卡不作废在途的那一趟占比
  const unrevoked = rig(mutant(CLOSE, '    _hgCtxBdReq.revoke();\n', ''), () => {});
  unrevoked.close();
  assert.equal(unrevoked.revoked.length, 0, '变异体：关卡不作废');
});

// ---------------------------------------------------------------- 容量卡的占比取数（会话页的接线：fx.js）

const HG_FX = readWeb('harness/fx.js').replace(/\r\n/g, '\n');

test('容量卡的占比取数（fx.js 的 _hgCtxBreakdownPull）：问的是当前会话；回来时这一趟还作数、应答正常、还是当前会话，'
  + '三条都成立才写进界面状态；中途又拉过一次、面板没了、会话切了、应答不对都不写；请求失败吞掉、不漏成未处理的拒绝；'
  + '没有会话不发', async () => {
  const { guard } = await web('core/guard.js');
  const PULL = cutFn(HG_FX, 'function _hgCtxBreakdownPull() {', '  ');
  /** 切出来的函数放进 vm：请求可控、凭据用真的凭据件；withSignal 给了就跟着那个信号作废。 */
  const rig = (src, sid = 's1', withSignal = false) => {
    const req = fakeFetch(), ac = new AbortController();
    const ctx = { _HG: { sid }, _hgCtxBdReq: guard(withSignal ? ac.signal : undefined), fetch: req.fetch };
    vm.createContext(ctx);
    vm.runInContext(src + '\nthis.pull = _hgCtxBreakdownPull;', ctx);
    return { req, ac, pull: ctx.pull, state: () => ctx._HG.ctxBreakdown, go: (s) => { ctx._HG.sid = s; } };
  };
  const OK = { ok: true, sid: 's 1', state: 'ok', phase: 'request', parts: [] };
  const FIRST = { ok: true, sid: 's1', state: 'empty', why: 'not_running' };
  const SECOND = { ok: true, sid: 's1', state: 'ok', phase: 'draft-preview', parts: [] };
  const none = rig(PULL, null);
  none.pull();
  assert.equal(none.req.queue.length, 0, '没有会话不发');
  const a = rig(PULL, 's 1');
  a.pull();
  assert.equal(a.req.queue[0].url, '/api/harness/ctx_breakdown?sid=s%201', '地址带编过码的会话号');
  assert.equal(a.state(), undefined, '没回来之前不写');
  await a.req.reply(0, OK);
  assert.equal(a.state(), OK, '回来了、还作数、还是这个会话：应答原样写进去');
  // 连着拉两次：只有后发的那一趟作数，先发的先回后回都不写
  const b = rig(PULL);
  b.pull(); b.pull();
  await b.req.reply(1, SECOND);
  assert.equal(b.state(), SECOND, '后发的那一趟先回：写');
  await b.req.reply(0, FIRST);
  assert.equal(b.state(), SECOND, '先发的那一趟后回：已过期，不把新的盖成旧的');
  const c = rig(PULL);
  c.pull(); c.pull();
  await c.req.reply(0, FIRST);
  assert.equal(c.state(), undefined, '先发的那一趟先回：取号的时候就已经过期');
  await c.req.reply(1, SECOND);
  assert.equal(c.state(), SECOND);
  // 面板没了：在途的不写，之后取的也不作数
  const d = rig(PULL, 's1', true);
  d.pull();
  d.ac.abort();
  await d.req.reply(0, OK);
  assert.equal(d.state(), undefined, '面板没了：在途的那一趟回来不写');
  d.pull();
  await d.req.reply(1, OK);
  assert.equal(d.state(), undefined, '销毁之后取的也不作数');
  // 凭据管不了「这趟是不是当前会话的」：切了会话，旧会话的那一份不落到新会话头上
  const e = rig(PULL);
  e.pull();
  e.go('s2');
  await e.req.reply(0, FIRST);
  assert.equal(e.state(), undefined, '回来时已经切到别的会话：不写');
  for (const bad of [{ ok: false, err: '会话不存在' }, null, 'x', { ok: true, sid: 's2' }]) {
    const f = rig(PULL);
    f.pull();
    await f.req.reply(0, bad);
    assert.equal(f.state(), undefined, '应答不正常不写 ' + JSON.stringify(bad));
  }
  // 请求失败 / 应答不是 JSON：吞掉，状态不动。漏成未处理的拒绝的话这条测试自己就红了——测试运行器会抓住它
  //（所以这一条不是空转；要看见「抓住」本身，得去没有运行器的子进程里，见下一条）
  const g = rig(PULL);
  g.pull();
  await g.req.fail(0, new Error('断网'));
  assert.equal(g.state(), undefined, '请求失败：状态不动');
  const h = rig(PULL);
  h.pull();
  await h.req.raw(0, { json: async () => { throw new SyntaxError('不是 JSON'); } });
  assert.equal(h.state(), undefined, '应答不是 JSON：状态不动');
  // 对照（变异）五处
  const BEHIND = 'if (!g.live(mine) || !j || !j.ok || j.sid !== _HG.sid) return;';
  assert.ok(PULL.includes(BEHIND) && PULL.includes('if (!sid) return;') && PULL.includes('      .catch(() => {});'),
    '对照的基准串过时了');
  const blind = (patch, sid) => rig(mutant(PULL, patch[0], patch[1]), sid);
  const late = blind([BEHIND, 'if (!j || !j.ok || j.sid !== _HG.sid) return;']);
  late.pull(); late.pull();
  await late.req.reply(0, FIRST);
  assert.equal(late.state(), FIRST, '变异体：先发的那一趟回来也写');
  const dead = rig(mutant(PULL, BEHIND, 'if (!j || !j.ok || j.sid !== _HG.sid) return;'), 's1', true);
  dead.pull();
  dead.ac.abort();
  await dead.req.reply(0, SECOND);
  assert.equal(dead.state(), SECOND, '变异体：面板没了也写');
  const switched = blind([BEHIND, 'if (!g.live(mine) || !j || !j.ok) return;']);
  switched.pull();
  switched.go('s2');
  await switched.req.reply(0, FIRST);
  assert.equal(switched.state(), FIRST, '变异体：切了会话，旧会话的那一份落到新会话头上');
  const failed = blind([BEHIND, 'if (!g.live(mine) || !j || j.sid !== _HG.sid) return;']);
  failed.pull();
  await failed.req.reply(0, { ok: false, sid: 's1', err: '会话不存在' });
  assert.equal(failed.state().ok, false, '变异体：404 的应答也写了进去');
  const headless = blind(['if (!sid) return;', ''], null);
  headless.pull();
  assert.equal(headless.req.queue.length, 1, '变异体：没有会话也发');
});

test('对照「容量卡的占比取数·请求失败不漏成未处理的拒绝」不是空转：测试进程里运行器自己会抓住未处理的拒绝，'
  + '看不见它；换到没有运行器的子进程里看——带 .catch 的那一份不漏，去掉 .catch 的那一份漏一个', () => {
  const PULL = cutFn(HG_FX, 'function _hgCtxBreakdownPull() {', '  ');
  const NO_CATCH = mutant(PULL, '      })\n      .catch(() => {});', '      });');
  // 子进程不读盘、不写盘：两份源码从标准输入喂进去，结果从标准输出回来
  const script = [
    "import fs from 'node:fs';",
    "import vm from 'node:vm';",
    'const [good, bad] = JSON.parse(fs.readFileSync(0, "utf8"));',
    'const leaksOf = (src) => new Promise((done) => {',
    "  const ctx = { _HG: { sid: 's1' }, _hgCtxBdReq: { claim: () => 1, live: () => true },",
    "    fetch: () => Promise.reject(new Error('boom')) };",
    '  vm.createContext(ctx);',
    "  vm.runInContext(src + '\\nthis.pull = _hgCtxBreakdownPull;', ctx);",
    '  let leaks = 0;',
    "  process.once('unhandledRejection', () => { leaks++; });",
    '  ctx.pull();',
    '  setTimeout(() => done(leaks), 100);',
    '});',
    'console.log(JSON.stringify([await leaksOf(good), await leaksOf(bad)]));',
  ].join('\n');
  const child = spawnSync(process.execPath, ['--input-type=module', '-e', script], { input: JSON.stringify([PULL, NO_CATCH]) });
  assert.deepEqual([child.status, child.stderr.toString().trim()], [0, ''], '子进程自己跑完了');
  assert.equal(child.stdout.toString().trim(), '[0,1]', '带 .catch 的不漏；去掉 .catch 的漏一个');
});

test('容量卡的开卡（fx.js 的 _hgCtxCardOpen）：先把留着的那一份占比清掉、再挂载、挂载后拉一次；已经开着就什么都不做', () => {
  const OPEN = cutFn(HG_FX, 'function _hgCtxCardOpen() {', '  ');
  const STALE = { ok: true, sid: 'old', state: 'ok', parts: [] };
  /** 切出来的函数放进 vm：节点、document、销毁控制器、挂载与取数全是替身；挂载那一刻看到什么状态记下来。 */
  const rig = (src, stale, open = false) => {
    const log = [];
    const el = Object.assign(new Target(), { remove() {}, contains: () => false });
    const anchor = new Target();
    const ctx = {
      _hgCtxCardEl: open ? el : null, _hgCostEl: anchor, _hgCtxHoverT: 0, _hgCtxCardRoot: null, _hgCtxCardAc: null,
      _HG: { ctxBreakdown: stale }, _UI: 'STORE', AbortController, clearTimeout() {}, timeout: () => 0,
      document: Object.assign(new Target(), { body: { appendChild() {} }, createElement: () => el }),
      CtxCard: 'CtxCard',
      mountInto: (host, Comp, props) => { log.push(['mount', ctx._HG.ctxBreakdown, props]); return () => {}; },
      _hgCtxBreakdownPull: () => log.push(['pull']),
    };
    vm.createContext(ctx);
    vm.runInContext(src + '\nthis.open = _hgCtxCardOpen;', ctx);
    return { r: ctx, log, el, anchor };
  };
  const a = rig(OPEN, STALE);
  a.r.open();
  assert.deepEqual(a.log.map((x) => x[0]), ['mount', 'pull'], '先挂载、后拉');
  assert.equal(a.log[0][1], null, '挂载那一刻界面状态里的占比已经清掉：留着的那份可能是别的会话的，不先清会先闪一下别人的');
  assert.deepEqual([a.log[0][2].store, a.log[0][2].anchor, a.log[0][2].host], ['STORE', a.anchor, a.el], '挂载交进去的三样');
  assert.ok(a.r._hgCtxCardEl === a.el && typeof a.r._hgCtxCardRoot === 'function' && a.r._hgCtxCardAc,
    '卡体、卸载函数、销毁控制器都记下');
  assert.equal(a.el.count('mouseleave') + a.el.count('mouseenter'), 2, '卡体的进出两下挂着');
  a.r._HG.ctxBreakdown = 'FRESH';
  a.r.open();
  assert.equal(a.log.length, 2, '已经开着：不再清、不再挂、不再拉');
  assert.equal(a.r._HG.ctxBreakdown, 'FRESH', '开着的卡里已经拉回来的占比不会被清掉');
  // 对照（变异）三处：不清；清在挂载之后；挂载后不拉
  const LINE = '    _hgCtxCardRoot = mountInto(el, CtxCard, { store: _UI, anchor: _hgCostEl, host: el });';
  const b = rig(mutant(OPEN, '    _HG.ctxBreakdown = null;\n', ''), STALE);
  b.r.open();
  assert.equal(b.log[0][1], STALE, '变异体：留着的那一份没清');
  const c = rig(mutant(OPEN, '    _HG.ctxBreakdown = null;\n' + LINE, LINE + '\n    _HG.ctxBreakdown = null;'), STALE);
  c.r.open();
  assert.equal(c.log[0][1], STALE, '变异体：清在挂载之后——卡先画着别人的占比');
  const d = rig(mutant(OPEN, '    _hgCtxBreakdownPull();\n', ''), null);
  d.r.open();
  assert.deepEqual(d.log.map((x) => x[0]), ['mount'], '变异体：开卡不拉');
});

test('容量卡的占比在回合结束时换（fx.js 的 setBusy）：卡开着才再拉一次，关着的卡下次开卡时拉；回合开始不拉；'
  + '面板没建起来时照旧早退。任务管理面板同一拍经 taskTurnEnd 自己决定取不取', () => {
  const BUSY = cutFn(HG_FX, 'function setBusy(b, sinceMs) {', '  ');
  const rig = (cardOpen, src = BUSY) => {
    const log = [];
    const tab = { querySelector: () => ({ classList: { toggle() {} } }) };
    const ctx = {
      _HG: { busy: true, onIdle: null }, _hgConn: { tab }, setTimeout,
      _hgInputState() {}, actStart: () => log.push('start'), actStop: () => log.push('stop'),
      _hgCtxPoll: () => log.push('ctx'), _hgQueueSync: () => log.push('queue'), _hgDynDirty: () => log.push('dyn'),
      _hgCtxCardEl: cardOpen ? {} : null, _hgCtxBreakdownPull: () => log.push('pull'),
      taskTurnEnd: () => log.push('task'),
    };
    vm.createContext(ctx);
    vm.runInContext(src + '\nthis.busy = setBusy;', ctx);
    return { r: ctx, log, pulls: () => log.filter((x) => x === 'pull').length };
  };
  const on = rig(true);
  on.r.busy(false);
  assert.deepEqual(on.log, ['stop', 'ctx', 'pull', 'task', 'queue', 'dyn'], '回合结束：照旧停表、拉用量，再拉占比、叫任务管理面板取数');
  assert.equal(on.r._HG.busy, false);
  const off = rig(false);
  off.r.busy(false);
  assert.equal(off.pulls(), 0, '卡没开着：不为没人看的数发请求');
  assert.deepEqual(off.log, ['stop', 'ctx', 'task', 'queue', 'dyn'], '卡没开着也照样叫任务管理面板（取不取由它按在不在场定）');
  const busy = rig(true);
  busy.r.busy(true, 5);
  assert.equal(busy.pulls(), 0, '回合开始不拉');
  assert.equal(busy.log.includes('task'), false, '回合开始不叫任务管理面板');
  assert.equal(busy.r._HG.busy, true);
  const early = rig(true);
  early.r._hgConn = null;
  early.r.busy(false);
  assert.equal(early.log.length, 0, '面板没建：只记账面状态');
  assert.equal(early.r._HG.busy, false);
  // 对照（变异）两处：卡没开着也拉；回合结束不叫任务管理面板
  const m = rig(false, mutant(BUSY, 'if (_hgCtxCardEl) _hgCtxBreakdownPull();', '_hgCtxBreakdownPull();'));
  m.r.busy(false);
  assert.equal(m.pulls(), 1, '变异体：卡没开着也拉');
  const n = rig(true, mutant(BUSY, 'taskTurnEnd();\n', ''));
  n.r.busy(false);
  assert.equal(n.log.includes('task'), false, '变异体：回合结束了任务管理面板不知道');
});

test('切会话的清场（sessions.js 的 switchTo）：速度与缓存统计、上下文圆环、容量卡的估算占比、任务管理的待办都是「本会话」口径，'
  + '一起清掉——上一个会话的占比与待办不带到下一个会话', () => {
  const SESS = readWeb('harness/sessions.js').replace(/\r\n/g, '\n');
  // 清场那一段赋值原样切出来真跑：它只认界面状态、分屏的重置和目标会话号
  const CLEAR = cut(SESS, '    _HG.tps = null;', '    _HG.onIdle = null;');
  const run = (src) => {
    const hg = { sid: 'old', alive: true, tps: { hit: 63 }, ctxRing: { used: 10, max: 100 },
      ctxBreakdown: { ok: true, sid: 'old', state: 'ok' }, subTail: { a: 1 }, agents: { x: {} }, dyn: { b: 1 },
      taskTodos: { items: [{ content: '上一个会话的待办' }] }, taskUi: { subMore: true, todoMore: true, open: '上一场点开的' },
      stickBtm: false, onIdle: () => {} };
    let resets = 0;
    const ctx = { _HG: hg, sid: 'new', _subReset: () => { resets++; } };
    vm.runInNewContext(src, ctx);
    return { hg, resets };
  };
  const a = run(CLEAR);
  assert.deepEqual([a.hg.tps, a.hg.ctxRing, a.hg.ctxBreakdown, a.hg.taskTodos], [null, null, null, null], '四样都清');
  assert.deepEqual([a.resets, a.hg.sid, a.hg.alive, Object.keys(a.hg.subTail), a.hg.agents, a.hg.dyn,
    a.hg.stickBtm, a.hg.onIdle], [1, 'new', false, [], null, null, true, null], '同块的其余几样照旧');
  assert.deepEqual(plain(a.hg.taskUi), { subMore: false, todoMore: false, open: '' }, '面板的开合复位');
  // 对照（变异）三处：占比不清、待办不清、开合不复位——上面那几条断言必须翻红
  const b = run(mutant(CLEAR, '_HG.ctxBreakdown = null;', 'void 0;'));
  assert.deepEqual([b.hg.tps, b.hg.ctxRing, b.hg.ctxBreakdown], [null, null, { ok: true, sid: 'old', state: 'ok' }],
    '变异体：只清了另两样，上一个会话的占比留着');
  const c = run(mutant(CLEAR, '_HG.taskTodos = null;', 'void 0;'));
  assert.equal(c.hg.taskTodos.items[0].content, '上一个会话的待办', '变异体：上一个会话的待办带到了下一个会话');
  const d = run(mutant(CLEAR, "    _HG.taskUi = { subMore: false, todoMore: false, open: '' };\n", ''));
  assert.equal(d.hg.taskUi.open, '上一场点开的', '变异体：上一场点开的那一条还开着');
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
    const bits = (tree) => tree.props.children[4].props.children;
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
  const pass = 'void 0, ctxWaitKind(hold, asks), bd)';
  assert.ok(CARD_SRC.includes(pass), '对照的基准串过时了');
  const dom = pageDom({ w: 1000, h: 800 });
  try {
    const store = createStore({ ctxRing: { used: 1000, max: 1000000 }, compactBase: 90, busy: true,
      tps: { live: 0, liveAt: 0, last: 42 }, hold: true, askCards: [card] });
    const m = mount(await loadCard([pass, 'void 0)']));
    const bits = (tree) => tree.props.children[4].props.children;
    assert.equal(bits(m.render({ store, anchor: null, host: { style: {} } })), '思考中… · 最近 42 tok/s', '变异体：没有把在等什么传进去');
    m.unmount();
    // 对照（变异）：组件不看 hold 旗——只剩提问卡那一路
    const noFlag = mount(await loadCard([pass, 'void 0, ctxWaitKind(false, asks))']));
    store.set({ askCards: [] });
    assert.equal(bits(noFlag.render({ store, anchor: null, host: { style: {} } })), '思考中… · 最近 42 tok/s', '变异体：hold 旗立着也写思考中');
    noFlag.unmount();
  } finally { dom.restore(); }
});
