// 输入卡交给 React 画的那些。底部一行（harness/composer/foot.jsx）整行由 React 画：左边一排工具钮（⋯、附件、截图、权限、
// 技能、MCP、团队），中间上下文圆环 / 思考深度 / 模型，右边发送 / 停止；窄屏下多一个 ⋯ 菜单。上部（harness/composer/
// upper.jsx）三块：头（项目目录 chip、成员说明）、附件条、引用条。值怎么变成看到的样子在 harness/composer/model.js
// （纯函数）。
//
// 组件经 helpers/react-server.mjs 渲染成 HTML 串；值从界面状态仓库（base.js 的 _UI，经 _HG 上受管的字段写进去）取。
// 钉的是每一块在每种状态下画出来的样子、探针 / 样式 / 单测找节点用的 data-hg-* 与类名、圆环什么时候只有底轨与
// 百分比怎么取整。点了之后做什么由宿主经 on 交进来（main.js 的 pageOn），这里钉接线；真实页面上的点击在
// 超大会话探针——实时趟点停止，底部一行那一趟开关 ⋯ 菜单。⋯ 菜单开着时的样子直接渲染菜单组件（MoreMenu）。
// 每条带变异对照。只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { loadSource, projectRoot, web } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant, run, tick } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const FOOT = read('harness/composer/foot.js');
const UPPER = read('harness/composer/upper.js');
const MODEL = read('harness/composer/model.js');
const { _HG, _UI, TEAM_MEMBER_NO_SEND, _hgWarnPct } = await web('harness/base.js');
const { ICO, ICO16 } = await web('core/icons.js');
const { CtxRing, Foot, MoreMenu, SendKey } = await web('harness/composer/foot.js');
const { AttBar, Head, QuoteBar } = await web('harness/composer/upper.js');
const { PERMS, THINKS, THINK_TOK, attUrl, escText, modelText, permText, projText, quoteView, ringView, thinkText } =
  await web('harness/composer/model.js');
const { nodes } = await web('harness/domrefs.js');
const { harnessPerm } = await web('harness/uistate.js');
const { createElement } = await import('react');
const render = await serverRenderer();

/** 改坏一处产物源码再加载；没命中就说明对照自己失效了。 */
async function spoil(src, from, to, rel) {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad, rel);
}
const badFoot = (from, to) => spoil(FOOT, from, to, 'harness/composer/foot.js');
const badUpper = (from, to) => spoil(UPPER, from, to, 'harness/composer/upper.js');
const badModel = async (from, to) => spoil(MODEL, from, to, 'harness/composer/model.js');

/** 受管字段的初值（与 base.js 里 _UI 的初值逐个对得上——tests/js/topbar.test.mjs 钉着那张表）。 */
const HOME = { title: '新会话', hdrCwd: '', busy: false, alive: false, teamMember: false, ctxRing: null, compactBase: 90,
  perm: 'auto', thinkLv: null, model: null, models: null, mcpOn: null, teamBtn: null, narrow: 0,
  cwd: null, atts: [], quote: null, memberTag: null, teamTabs: [], sessions: [], queues: {}, sid: null, sideKw: '' };
const ON = { send: () => {}, att: () => {}, snip: () => {}, team: () => {}, pop: () => {}, ringEl: () => {}, beforeMore: () => {},
  moreItem: () => {}, projPop: () => {}, memberBack: () => {}, attRemove: () => {}, attPreview: () => {}, quoteClear: () => {} };
/** 把状态摆成指定的样子（没提到的受管字段回初值），画出来。 */
const draw = (state = {}, Comp = SendKey, extra = {}) => {
  _UI.set(HOME);
  for (const k of Object.keys(state)) _HG[k] = state[k];
  return render(createElement(Comp, Object.assign({ store: _UI, onSend: ON.send }, extra)));
};
const foot = (state) => draw(state, Foot, { on: ON });
const head = (html) => html.slice(0, html.indexOf('>') + 1);
const ICONS = '<svg class="hg-ic-send" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19.4 21 12 4 4.6v5.5l10.6 1.9L4 13.9z"></path></svg>'
  + '<svg class="hg-ic-stop" viewBox="0 0 24 24" aria-hidden="true"><rect x="4.5" y="4.5" width="15" height="15" rx="3"></rect></svg>';

test('空闲的普通会话：发送键——纸飞机图标，提示「发送（Enter）」，可以用', () => {
  const html = draw();
  assert.equal(head(html), '<button class="hg-send" data-hg-send="true" title="发送（Enter）" aria-label="发送" aria-disabled="false">');
  assert.ok(html.endsWith(ICONS + '</button>'), '两个图标都在页面上（哪个看得见由样式按 stop 类切）');
});

test('回合在跑：停止键——方块图标、染红（stop 类），提示「停止生成」；成员会话也一样，不置灰', async () => {
  const run = draw({ busy: true });
  assert.equal(head(run), '<button class="hg-send stop" data-hg-send="true" title="停止生成" aria-label="停止生成" aria-disabled="false">');
  assert.ok(run.endsWith(ICONS + '</button>'));
  assert.equal(draw({ busy: true, teamMember: true }), run, '成员干活时它是停止，照常可用');
  // 对照：忙闲不取自仓库
  const b1 = (await badFoot('useUi(store, "busy")', 'false')).SendKey;
  assert.equal(head(draw({ busy: true }, b1)), head(draw()), '变异体：回合在跑也画成发送');
  // 对照：stop 类不跟忙闲走
  const b2 = (await badFoot('"hg-send" + (busy ? " stop" : "")', '"hg-send"')).SendKey;
  assert.equal(head(draw({ busy: true }, b2)),
    '<button class="hg-send" data-hg-send="true" title="停止生成" aria-label="停止生成" aria-disabled="false">',
    '变异体：没有 stop 类，图标与颜色都不切');
  // 对照：成员会话不看忙闲一律置灰
  const b3 = (await badFoot('const noSend = member && !busy;', 'const noSend = member;')).SendKey;
  assert.equal(head(draw({ busy: true, teamMember: true }, b3)),
    '<button class="hg-send stop" data-hg-send="true" title="停止生成" aria-label="停止生成" aria-disabled="true">',
    '变异体：成员干活时的停止键也被标成不可用');
});

test('成员会话、没有回合在跑：发送键标成不可用，提示换成那一句「只听负责人的」', async () => {
  const html = draw({ teamMember: true });
  assert.equal(head(html),
    '<button class="hg-send" data-hg-send="true" title="' + TEAM_MEMBER_NO_SEND + '" aria-label="发送" aria-disabled="true">');
  assert.match(TEAM_MEMBER_NO_SEND, /负责人/, '提示里要说清去哪儿发');
  // 对照：是不是成员会话不取自仓库
  const b1 = (await badFoot('useUi(store, "teamMember")', 'false')).SendKey;
  assert.equal(head(draw({ teamMember: true }, b1)), head(draw()), '变异体：成员会话上也画成可以发');
  // 对照：提示不换
  const b2 = (await badFoot("noSend ? TEAM_MEMBER_NO_SEND : ", '')).SendKey;
  assert.equal(head(draw({ teamMember: true }, b2)),
    '<button class="hg-send" data-hg-send="true" title="发送（Enter）" aria-label="发送" aria-disabled="true">',
    '变异体：提示还是「发送」');
  // 对照：不给辅助技术那一句
  const b3 = (await badFoot('"aria-disabled": noSend ? "true" : "false",', '')).SendKey;
  assert.equal(head(draw({ teamMember: true }, b3)),
    '<button class="hg-send" data-hg-send="true" title="' + TEAM_MEMBER_NO_SEND + '" aria-label="发送">',
    '变异体：没有 aria-disabled');
});

// ---- 底部一行 ----

const TRACK = '<svg class="hg-ctx-ring" viewBox="0 0 24 24">'
  + '<circle cx="12" cy="12" r="10" fill="none" stroke="var(--border)" stroke-width="3"></circle>';
/** 把 HTML 串里的 SVG 换成图标库里的键名（@plus、@shield …），断言读起来是「哪一枚图标」而不是一长串路径。 */
const squish = (html) => html.replace(/<svg[\s\S]*?<\/svg>/g, (m) => {
  if (m === TRACK + '</svg>') return '@ring';
  if (m === ICONS.slice(0, ICONS.indexOf('</svg>') + 6)) return '@send';
  if (m === ICONS.slice(ICONS.indexOf('</svg>') + 6)) return '@stop';
  for (const icons of [ICO, ICO16]) for (const k of Object.keys(icons)) if (icons[k] === m) return '@' + k;
  return m;
});
const at = (html, marker) => { const i = html.indexOf(marker); assert.ok(i >= 0, '画出来的里面找不到：' + marker); return i; };
const WIDE = '<div class="hg-card-foot">'
  + '<button class="hg-chip hg-chip-ico hg-more" data-hg-more="true" title="更多选项">⋯</button>'
  + '<button class="hg-chip hg-chip-ico" data-hg-att="true" title="添加附件（文档会以路径给模型读取）">@plus</button>'
  + '<button class="hg-chip hg-chip-ico" data-hg-snip="true"'
  + ' title="截图并标注（Snipaste 式框选/箭头/马赛克/文字；确认后自动挂为附件并复制剪贴板）">@camera</button>'
  + '<button class="hg-chip" data-hg-perm="true" title="工具执行权限：自动执行（点击切换每次确认）">@shield</button>'
  + '<button class="hg-chip hg-chip-ico" data-hg-skill="true" title="加载技能（插入 /技能名）">@zap</button>'
  + '<button class="hg-chip hg-chip-ico off" data-hg-mcp="true" title="MCP：状态未知（没取到后端状态）。点开看详情">@plugOff</button>'
  + '<span class="hg-flex1"></span><span class="hg-cost" data-hg-cost="true">@ring</span>'
  + '<button class="hg-chip" data-hg-think="true" title="思考深度（当场生效；只有这个模型真有的档位）">默认 ▾</button>'
  + '<button class="hg-chip" data-hg-model="true" title="选择模型（当场生效；换到别的方案会重开会话进程）">模型 ▾</button>'
  + '<button class="hg-send" data-hg-send="true" title="发送（Enter）" aria-label="发送" aria-disabled="false">@send@stop</button></div>';

test('底部一行（宽屏、起步时）：从左到右 ⋯、附件、截图、权限、技能、MCP、撑开的空档、圆环、思考、模型、发送；菜单与团队开关不画', async () => {
  const html = foot({});
  assert.equal(squish(html), WIDE);
  assert.ok(!html.includes('data-hg-moremenu') && !html.includes('data-hg-more-item'), '⋯ 菜单要点了才出来');
  assert.ok(!html.includes('data-hg-team'), '不是负责人会话、也没关过团队：没有这颗钮');
  // chip 都是这一行的直接子元素：窄屏那条样式按「>」认它们（.hg-card-foot > .hg-chip）
  const css = fs.readFileSync(path.join(projectRoot, 'web/style/harness.css'), 'utf8');
  assert.match(css, /\.hg-input-card\.hg-narrow \.hg-card-foot > \.hg-chip:not\(\.hg-more\) \{ display: none; \}/);
  // 对照：找节点用的名字改了（探针、样式、点击委托都靠它）
  const b1 = (await badFoot('"data-hg-think": true,', '"data-hg-think-x": true,')).Foot;
  assert.ok(!draw({}, b1, { on: ON }).includes('data-hg-think='), '变异体：思考 chip 不再带 data-hg-think');
  // 对照：思考、模型现在都是当场生效（模型换到别的方案会重开会话进程）——悬浮说明写回「对新会话生效」要被抓到
  for (const [now, old] of [['思考深度（当场生效；只有这个模型真有的档位）', '思考深度（对新会话生效；等级越高思考越充分）'],
                            ['选择模型（当场生效；换到别的方案会重开会话进程）', '选择模型（对新会话生效）']]) {
    const b2 = (await badFoot('title: "' + now + '"', 'title: "' + old + '"')).Foot;
    const html = squish(draw({}, b2, { on: ON }));
    assert.ok(html.includes(old) && html !== WIDE, '变异体：悬浮说明又写成对新会话生效——' + now.slice(0, 4));
  }
});

test('权限 chip：自动执行时只有盾牌图标；变更前确认时后面显字、整颗变橙', async () => {
  const yes = '<button class="hg-chip perm-confirm" data-hg-perm="true" title="工具执行权限：自动执行（点击切换每次确认）">'
    + '@shield 变更前确认 ▾</button>';
  assert.ok(squish(foot({ perm: 'confirm' })).includes(yes));
  assert.ok(squish(foot({ perm: 'auto' })).includes('@shield</button>'), '自动执行：不显字');
  // 对照：不看权限
  const b1 = (await badFoot('useUi(store, "perm")', '"auto"')).Foot;
  assert.ok(!squish(draw({ perm: 'confirm' }, b1, { on: ON })).includes('变更前确认'), '变异体：确认态也不显字');
  // 对照：显字了但不带变橙的类
  const b2 = (await badFoot('"hg-chip" + (confirmPerm ? " perm-confirm" : "")', '"hg-chip"')).Foot;
  assert.ok(!squish(draw({ perm: 'confirm' }, b2, { on: ON })).includes('perm-confirm'), '变异体：确认态的 chip 不变橙');
  // 对照：类跟着切、字不显
  const b3 = (await badFoot('confirmPerm ? " 变更前确认 ▾" : ""', '""')).Foot;
  assert.ok(squish(draw({ perm: 'confirm' }, b3, { on: ON })).includes('perm-confirm" data-hg-perm="true" title="工具执行权限：自动执行'
    + '（点击切换每次确认）">@shield</button>'), '变异体：只变橙，看不出是「变更前确认」');
  // 样式：宽屏的警示靠这个类
  assert.match(fs.readFileSync(path.join(projectRoot, 'web/style/harness.css'), 'utf8'),
    /\.hg-chip\[data-hg-perm\]\.perm-confirm \{ color: var\(--h-warn, #d97706\); \}/);
});

test('思考 chip：没设写「默认」，设了写档位的名字', async () => {
  const chip = (state) => { const h = squish(foot(state)); const i = at(h, 'data-hg-think='); return h.slice(h.indexOf('>', i) + 1, h.indexOf('</button>', i)); };
  assert.equal(chip({}), '默认 ▾');
  assert.equal(chip({ thinkLv: 'high' }), '高 ▾');
  assert.equal(chip({ thinkLv: 'max' }), '最高 ▾');
  assert.equal(chip({ thinkLv: '没见过的档' }), '没见过的档 ▾', '认不出的档位原样写，不写成 undefined');
  // 对照：不看思考等级
  const b1 = (await badFoot('useUi(store, "thinkLv")', 'null')).Foot;
  _UI.set(HOME); _HG.thinkLv = 'high';
  assert.ok(render(createElement(b1, { store: _UI, on: ON })).includes('>默认 ▾</button>'), '变异体：设了也写默认');
});

test('模型 chip：会话选了的写它的名字；没选写模型表里的默认；表还没到写「模型」；名字当文本画，特殊字符转义', async () => {
  const chip = (Comp, state) => {
    const h = draw(state, Comp || Foot, { on: ON });
    const i = at(h, 'data-hg-model=');
    return h.slice(h.indexOf('>', i) + 1, h.indexOf('</button>', i));
  };
  assert.equal(chip(null, {}), '模型 ▾');
  assert.equal(chip(null, { models: { default: 'glm-5.4' } }), 'glm-5.4 ▾', '没选模型 = 跑的是表里的默认那个，写它的名字');
  assert.equal(chip(null, { model: 'glm-5.3', models: { default: 'glm-5.4' } }), 'glm-5.3 ▾');
  assert.equal(chip(null, { model: '<img src=x onerror="a()">' }), '&lt;img src=x onerror=&quot;a()&quot;&gt; ▾', '模型名是文本，不是标签');
  // 模型名只写模型名本身：带着供应方标识的写法（fc-<方案的标签>/模型名）不上芯片，表里的默认名同理
  assert.equal(chip(null, { model: 'fc-90fd8f044d/glm-5.3-flash', models: { default: 'glm-5.4' } }), 'glm-5.3-flash ▾');
  assert.equal(chip(null, { model: null, models: { default: 'fc-90fd8f044d/glm-5.3-flash' } }), 'glm-5.3-flash ▾');
  // 对照：不还原
  const b4 = await badModel('_hgModelName(model) || _hgModelName(models && models.default)',
    'model || (models && models.default)');
  assert.equal(b4.modelText('fc-90fd8f044d/glm-5.3-flash', null), 'fc-90fd8f044d/glm-5.3-flash',
    '变异体：供应方标识写上了芯片');
  // 对照：不看模型
  const b1 = (await badFoot('useUi(store, "model")', 'null')).Foot;
  assert.equal(chip(b1, { model: 'glm-5.3' }), '模型 ▾', '变异体：选了模型 chip 也不写');
  // 对照：不看模型表
  const b2 = (await badFoot('useUi(store, "models")', 'null')).Foot;
  assert.equal(chip(b2, { models: { default: 'glm-5.4' } }), '模型 ▾', '变异体：默认模型的名字写不出来');
  // 对照：没选模型时连表里的默认名也不写
  const b3 = (await badFoot('modelText(model, models) + " ▾"', 'model + " ▾"')).Foot;
  assert.equal(chip(b3, { models: { default: 'glm-5.4' } }), 'null ▾', '变异体：表里的默认名写不出来，chip 上成了 null');
});

test('MCP 钮：后端在是插头；不在是断开的插头并弱化；还不知道时同样弱化，提示写「状态未知」——不冒充「未运行」', async () => {
  const btn = (state, Comp) => {
    const h = squish(Comp ? draw(state, Comp, { on: ON }) : foot(state));
    const i = at(h, 'data-hg-mcp=');
    return h.slice(h.lastIndexOf('<button', i), h.indexOf('</button>', i));
  };
  const UP = '<button class="hg-chip hg-chip-ico" data-hg-mcp="true" title="MCP：后端运行中。点开看后端地址 / 已注册工具 / 最近调用">@plug';
  const OFF = '<button class="hg-chip hg-chip-ico off" data-hg-mcp="true" title="MCP：后端未运行。点开看详情">@plugOff';
  const UNKNOWN = '<button class="hg-chip hg-chip-ico off" data-hg-mcp="true" title="MCP：状态未知（没取到后端状态）。点开看详情">@plugOff';
  assert.equal(btn({ mcpOn: true }), UP);
  assert.equal(btn({ mcpOn: false }), OFF);
  assert.equal(btn({}), UNKNOWN, '还不知道：弱化、写「状态未知」');
  // 对照：不看状态
  const b1 = (await badFoot('useUi(store, "mcpOn")', 'null')).Foot;
  assert.equal(btn({ mcpOn: true }, b1), UNKNOWN, '变异体：后端在跑也说不知道');
  // 对照：图标不切
  const b2 = (await badFoot('mcpUp ? ICO16.plug : ICO16.plugOff', 'ICO16.plug')).Foot;
  assert.equal(btn({ mcpOn: false }, b2), OFF.replace('@plugOff', '@plug'), '变异体：后端没在跑也画插头');
  // 对照：不弱化
  const b3 = (await badFoot('"hg-chip hg-chip-ico" + (mcpUp ? "" : " off")', '"hg-chip hg-chip-ico"')).Foot;
  assert.equal(btn({ mcpOn: false }, b3), OFF.replace('hg-chip-ico off"', 'hg-chip-ico"'), '变异体：后端没在跑也不弱化');
  // 对照：提示永远是「运行中」
  const b4 = (await badFoot('const mcpTip = mcpUp ? MCP_TIP.on : mcpOn === false ? MCP_TIP.off : MCP_TIP.unknown;', 'const mcpTip = MCP_TIP.on;')).Foot;
  assert.equal(btn({ mcpOn: false }, b4), OFF.replace('后端未运行。点开看详情', '后端运行中。点开看后端地址 / 已注册工具 / 最近调用'),
    '变异体：后端没在跑，提示还说运行中');
});

test('团队开关：不是负责人会话、也没关过团队时没有这颗钮；有就按「开 / 关」画，关着的弱化；提示是宿主给的那一句', async () => {
  assert.ok(!squish(foot({})).includes('data-hg-team'));
  const on = squish(foot({ teamBtn: { off: false, tip: '团队：开' } }));
  assert.ok(on.includes('<button class="hg-chip hg-chip-ico" data-hg-team="true" title="团队：开">@users</button>'));
  const off = squish(foot({ teamBtn: { off: true, tip: '团队：关' } }));
  assert.ok(off.includes('<button class="hg-chip hg-chip-ico off" data-hg-team="true" title="团队：关">@users</button>'));
  assert.ok(at(off, 'data-hg-mcp=') < at(off, 'data-hg-team='), '团队开关在 MCP 钮后面');
  // 对照：永远不画
  const b1 = (await badFoot('useUi(store, "teamBtn")', 'null')).Foot;
  assert.ok(!squish(draw({ teamBtn: { off: false, tip: 'x' } }, b1, { on: ON })).includes('data-hg-team'), '变异体：负责人会话上也没有');
  // 对照：永远画
  const b2 = (await badFoot('useUi(store, "teamBtn")', '{ off: false, tip: "x" }')).Foot;
  assert.ok(squish(draw({}, b2, { on: ON })).includes('data-hg-team'), '变异体：谁都画');
});

test('⋯ 菜单：七项按宽屏那一行的顺序；权限、思考、模型三项带着当前的值；模型名过转义', async () => {
  const menu = (Comp, state = {}) => render(createElement(Comp || MoreMenu, Object.assign({ onPick: () => {} }, state)));
  const DULL = '<div class="hg-more-menu" data-hg-moremenu="true">'
    + '<button class="hg-more-item" data-hg-more-item="att">@plus 添加附件</button>'
    + '<button class="hg-more-item" data-hg-more-item="snip">@camera 截图标注</button>'
    + '<button class="hg-more-item" data-hg-more-item="perm">@shield 权限：<span data-hg-more-permval>自动执行</span></button>'
    + '<button class="hg-more-item" data-hg-more-item="skill">@zap 加载技能</button>'
    + '<button class="hg-more-item" data-hg-more-item="mcp">@plug MCP</button>'
    + '<button class="hg-more-item" data-hg-more-item="think">@zap 思考深度：<span data-hg-more-thinkval>默认</span></button>'
    + '<button class="hg-more-item" data-hg-more-item="model">模型：<span data-hg-more-modelval>模型</span></button></div>';
  assert.equal(squish(menu()), DULL);
  const full = squish(menu(null, { perm: 'confirm', thinkLv: 'max', model: '<img src=x onerror="a()">' }));
  assert.ok(full.includes('<span data-hg-more-permval>变更前确认</span>'));
  assert.ok(full.includes('<span data-hg-more-thinkval>最高</span>'));
  assert.ok(full.includes('<span data-hg-more-modelval>&lt;img src=x onerror=&quot;a()&quot;&gt;</span>'), '菜单是拼 HTML 的：模型名必须先转义');
  assert.ok(!full.includes('<img'), '原文没有裸露成标签');
  assert.ok(squish(menu(null, { models: { default: 'glm-5.4' } })).includes('<span data-hg-more-modelval>glm-5.4</span>'));
  // 对照：模型名不转义
  const b1 = (await badFoot('escText(modelText(model, models))', 'modelText(model, models)')).MoreMenu;
  assert.ok(squish(menu(b1, { model: '<img src=x>' })).includes('<span data-hg-more-modelval><img src=x></span>'), '变异体：模型名裸露');
  // 对照：权限的值钉死
  const b2 = (await badFoot("permText(perm)", '"自动执行"')).MoreMenu;
  assert.ok(squish(menu(b2, { perm: 'confirm' })).includes('<span data-hg-more-permval>自动执行</span>'), '变异体：确认态也写自动执行');
  // 对照：菜单项少一项（窄屏下那一项就点不到了）
  const b3 = (await badFoot('item("mcp", ICO.plug + " MCP"),', '')).MoreMenu;
  assert.ok(!squish(menu(b3)).includes('data-hg-more-item="mcp"'), '变异体：菜单里没有 MCP');
});

// ---- 输入卡上部：头（项目目录 chip、成员说明）、附件条、引用条（upper.jsx）----

const upper = (state, Comp) => draw(state, Comp, { on: ON });
const HEAD = (name) => '<div class="hg-card-head"><button class="hg-proj" data-hg-proj="true" title="选择项目目录（新会话直接在该目录下打开）">'
  + ICO16.folder + ' <span data-hg-projname>' + name + '</span> ▾</button><span class="hg-flex1"></span>';

test('头：项目目录 chip——没选写「选择项目」，选了写目录的最后一段（特殊字符转义）；不是成员会话不画成员说明', async () => {
  assert.equal(upper({}, Head), HEAD('选择项目') + '</div>');
  assert.equal(upper({ cwd: 'D:\\工程<x>&y' }, Head), HEAD('工程&lt;x&gt;&amp;y') + '</div>', '目录名是文本：小于号不变成标签');
  // 对照：不看目录
  const b1 = (await badUpper('useUi(store, "cwd")', 'null')).Head;
  _UI.set(HOME); _HG.cwd = 'D:/工程';
  assert.ok(render(createElement(b1, { store: _UI, on: ON })).includes('<span data-hg-projname>选择项目</span>'), '变异体：选了目录也写「选择项目」');
  // 对照：目录名不转义（同一份状态下正常版转义、变异体裸露）
  const b2 = (await badUpper('escText(projText(cwd))', 'projText(cwd)')).Head;
  _UI.set(HOME); _HG.cwd = 'D:/工程<b>目录&x';
  assert.ok(render(createElement(b2, { store: _UI, on: ON })).includes('<span data-hg-projname>工程<b>目录&x</span>'), '变异体：目录名裸露成标签');
  assert.ok(render(createElement(Head, { store: _UI, on: ON })).includes('<span data-hg-projname>工程&lt;b&gt;目录&amp;x</span>'), '正常版：目录名当文本');
  // 对照：成员说明谁都画 / 成员会话也不画
  const b3 = (await badUpper('useUi(store, "memberTag")', '{ name: "x" }')).Head;
  assert.ok(squish(render(createElement(b3, { store: _UI, on: ON }))).includes('data-hg-membertag'), '变异体：普通会话上也画成员说明');
  const b4 = (await badUpper('useUi(store, "memberTag")', '""')).Head;
  _UI.set(HOME); _HG.memberTag = { name: '成员' };
  assert.ok(!render(createElement(b4, { store: _UI, on: ON })).includes('data-hg-membertag'), '变异体：成员会话上不画');
});

test('成员说明：仓库里给的是结构（名字、原型、负责人），组件自己画——图标、文字、「回负责人」的按钮；名字当文本', async () => {
  const html = upper({ memberTag: { name: '甲<b>', archetype: 'worker', lead: '乙&丙' } }, Head);
  assert.equal(html, HEAD('选择项目') + '<span class="hg-member-tag" data-hg-membertag="true">'
    + '<span class="hg-member-ico">' + ICO16.robot + '</span>'
    + '<span>团队成员会话 · 甲&lt;b&gt;（worker） · 负责人「乙&amp;丙」</span>'
    + '<button class="hg-member-back" data-hg-member-back="true">回负责人</button></span></div>');
  assert.ok(!html.includes('<b>'), '会话名里的尖括号没有成为标签');
  assert.equal(upper({ memberTag: { name: '甲' } }, Head), HEAD('选择项目')
    + '<span class="hg-member-tag" data-hg-membertag="true"><span class="hg-member-ico">' + ICO16.robot + '</span>'
    + '<span>团队成员会话 · 甲</span><button class="hg-member-back" data-hg-member-back="true">回负责人</button></span></div>',
    '没有原型、不是负责人的会话：只写名字');
  // 对照：文字拼进 HTML 串（会话名里的尖括号成了标签）。变异的是转译产物 upper.js
  const b1 = (await badUpper('jsx("span", { children: "团队成员会话 · " + tag.name + (tag.archetype ? "（" + tag.archetype + "）" : "")'
    + ' + (tag.lead ? " · 负责人「" + tag.lead + "」" : "") })',
    'jsx("span", { dangerouslySetInnerHTML: { __html: "团队成员会话 · " + tag.name } })')).Head;
  assert.ok(upper({ memberTag: { name: '甲<b>' } }, b1).includes('<span>团队成员会话 · 甲<b></span>'), '变异体：尖括号裸露');
  // 对照：图标没带
  const b2 = (await badUpper('jsx("span", { className: "hg-member-ico", dangerouslySetInnerHTML: { __html: ICO16.robot } })',
    'jsx("span", { className: "hg-member-ico" })')).Head;
  assert.ok(!upper({ memberTag: { name: '甲' } }, b2).includes('<span class="hg-member-ico">' + ICO16.robot), '变异体：图标槽是空的');
});

test('附件条：没有附件不画；图片带缩略图（地址走只读路由、按整条路径回源），别的带文件图标；✕ 带序号；名字当文本画', async () => {
  assert.equal(upper({ atts: [] }, AttBar), '');
  const html = upper({ atts: [{ name: 'a<x>.png', path: 'D:\\up\\a.png', isImg: true }, { name: 'b&c.pdf', path: 'up/b&c.pdf', isImg: false }] }, AttBar);
  assert.equal(html.slice(html.indexOf('<div')),
    '<div class="hg-atts" data-hg-atts="true"><span class="hg-att-chip"><img class="hg-att-thumb" src="/api/harness/file?path=D%3A%5Cup%5Ca.png"'
    + ' alt="" title="a&lt;x&gt;.png"/><span class="hg-att-name" title="a&lt;x&gt;.png">a&lt;x&gt;.png</span>'
    + '<button class="hg-att-x" data-i="0" title="移除">✕</button></span>'
    + '<span class="hg-att-chip"><span class="hg-att-ico">' + ICO16.file + '</span><span class="hg-att-name" title="b&amp;c.pdf">b&amp;c.pdf</span>'
    + '<button class="hg-att-x" data-i="1" title="移除">✕</button></span></div>');
  // 对照：没有附件也画出一条空的
  const b1 = (await badUpper('if (!atts || !atts.length) return null;', 'if (!atts) return null;')).AttBar;
  assert.equal(upper({ atts: [] }, b1), '<div class="hg-atts" data-hg-atts="true"></div>', '变异体：空附件条占着位');
  // 对照：缩略图的地址不对
  const b2 = (await badUpper('src: attUrl(a),', 'src: "x",')).AttBar;
  assert.ok(upper({ atts: [{ name: 'a.png', path: 'D:/a.png', isImg: true }] }, b2).includes('src="x"'), '变异体：缩略图随便指向一个地址');
  // 对照：不看附件
  const b3 = (await badUpper('useUi(store, "atts")', '[]')).AttBar;
  assert.equal(upper({ atts: [{ name: 'a.png', path: 'D:/a.png', isImg: true }] }, b3), '', '变异体：有附件也不画');
});

test('引用条：没有引用不画；有就写「谁：正文」——空白压成空格、超过 60 个字截断，悬浮提示给全文', async () => {
  assert.equal(upper({ quote: null }, QuoteBar), '');
  assert.equal(upper({ quote: { who: '我', text: '  第一行\n\n第二行  很长' } }, QuoteBar),
    '<div class="hg-quote" data-hg-quote="true"><span class="hg-quote-tag">引用</span>'
    + '<span class="hg-quote-body" data-hg-quote-body="true" title="  第一行\n\n第二行  很长">我：第一行 第二行 很长</span>'
    + '<button class="hg-quote-x" data-hg-quote-x="true" title="取消引用">✕</button></div>');
  assert.ok(upper({ quote: { who: '我', text: '很'.repeat(70) } }, QuoteBar)
    .includes('>我：' + '很'.repeat(59) + '…</span>'), '截到 60 个字');
  // 对照：不看引用
  const b1 = (await badUpper('quoteView(useUi(store, "quote"))', 'null')).QuoteBar;
  assert.equal(upper({ quote: { who: '我', text: 'x' } }, b1), '', '变异体：有引用也不画');
  // 对照：不截断
  const b2 = await badModel("brief.length > 60 ? brief.slice(0, 59) + '…' : brief", 'brief');
  _UI.set(HOME); _HG.quote = { who: '我', text: '很'.repeat(70) };
  assert.ok(render(createElement(QuoteBar, { store: _UI, on: ON })).includes('很'.repeat(70)), '变异体：整段都写在条上');
});

test('文案与地址（model.js）：项目目录 chip 写目录的最后一段；引用条的字压空白、截到 60 个字；附件缩略图按整条路径走只读路由', async () => {
  assert.deepEqual([projText(null), projText('D:/a/b'), projText('D:/a/b/'), projText('C:\\工程\\x'), projText('')],
    ['选择项目', 'b', 'D:/a/b/', 'x', '选择项目']);
  assert.deepEqual([attUrl({ path: 'D:\\up\\a b.png' }), attUrl({ path: 'a b.png' }), attUrl({}), attUrl(null)],
    ['/api/harness/file?path=D%3A%5Cup%5Ca%20b.png', '/api/harness/file?name=a%20b.png', '/api/harness/file?name=', '/api/harness/file?name=']);
  assert.deepEqual([quoteView(null), quoteView({ who: '我', text: '  a \n b ' }), quoteView({ who: '我', text: '' })],
    [null, { who: '我', text: '  a \n b ', label: '我：a b' }, { who: '我', text: '', label: '我：' }]);
  const long = quoteView({ who: '我', text: '很'.repeat(70) });
  assert.deepEqual([long.label.length, long.label.endsWith('…'), long.text.length], [62, true, 70], '条上截断，原文留着');
  // 对照：不压空白
  const b1 = await badModel("const brief = text.replace(/\\s+/g, ' ').trim();", 'const brief = text;');
  assert.equal(b1.quoteView({ who: '我', text: '  a \n b ' }).label, '我：  a \n b ', '变异体：换行原样写在条上');
  // 对照：地址不编码
  const b2 = await badModel("'path=' + encodeURIComponent(p)", "'path=' + p");
  assert.equal(b2.attUrl({ path: 'D:\\a b.png' }), '/api/harness/file?path=D:\\a b.png', '变异体：带空格的路径把查询串拆坏');
  // 对照：按文件名回源（拖进来的图是绝对路径，按文件名查上传目录会 404）
  const b3 = await badModel("/[\\\\/]/.test(p)", "false");
  assert.equal(b3.attUrl({ path: 'D:\\a.png' }), '/api/harness/file?name=D%3A%5Ca.png', '变异体：绝对路径也按文件名查');
});

test('接线：输入卡上部的三块各挂在一个槽里；点击经 pageOn 交进去（弹层的 8 个入口也接齐）；引用 / 清附件 / 回负责人真跑；等渲染帧走公共件', () => {
  const MAIN = read('harness/main.js');
  for (const wire of ['projPop: (el) => projPopOpen(el),', 'memberBack: () => teamBack(),',
    'attRemove: (i) => { _HG.atts = _HG.atts.filter((_, k) => k !== i); },', 'attPreview: (url) => openLightbox(url),',
    'quoteClear: () => setQuote(null),',
    // 弹层（pop/layer.jsx 与各内容组件交上来的入口）：点了哪一项、怎么关、点到哪里不关、技能项的说明、
    // MCP 弹层的数据与页签、@ 下拉、输入框的衬底——少接一个，组件交上来的点击就没人接
    'popPick, popClose: closePop,', "popKeep: (t) => !!(t && t.closest && (t.closest('.hg-pop')",
    'skillDesc: (s, n) => _skillDesc(s).slice(0, n),', 'mcpPoll, mcpSheet: (k) => { _HG.mcpSheet = k; },',
    'mentionPick: (i) => { if (_HG.mention) selectMention(mentionList(_HG.mention)[i]); },', "overlayEl: (el) => { overlayEl = el; },"]) {
    assert.ok(MAIN.includes(wire), 'main.js 的 pageOn 里找不到：' + wire);
  }
  assert.match(MAIN, /import \{ teamBack, teamMount, teamOf, teamOpen, teamToggle \} from '\.\/teampanel\.js';/);
  const FRAME_SLOTS = read('harness/page/frame.jsx');
  for (const wire of ['<div data-hg-head><Head store={store} on={on} /></div>',
    '<div data-hg-attbar><AttBar store={store} on={on} /></div>',
    '<div data-hg-quotebar><QuoteBar store={store} on={on} /></div>']) {
    assert.ok(FRAME_SLOTS.includes(wire), '骨架（page/frame.jsx）里找不到槽：' + wire);
  }
  // 组件不认识会话页的任何模块
  assert.ok(!/from '\.\.\/(input-fx|util|chips|mcp-pop|teampanel|ask-md)\.js'/.test(read('harness/composer/upper.jsx')));
  // setQuote：只写状态；有引用才把焦点放回输入框；输入框还没建出来时也不抛
  const SE = read('harness/sessions.js');
  const a = SE.indexOf('  function setQuote(q) {');
  assert.ok(a > 0, 'setQuote 不在了');
  const fn = SE.slice(a, SE.indexOf('\n  }\n', a) + 5);
  const focus = [];
  const hg = { quote: null };
  const setQuote = new Function('_HG', 'nodes', fn + '\nreturn setQuote;')(hg, { input: { focus: () => focus.push(1) } });
  const q = { who: '我', text: 'x' };
  setQuote(q);
  assert.deepEqual([hg.quote, focus.length], [q, 1]);
  setQuote(null);
  assert.deepEqual([hg.quote, focus.length], [null, 1], '取消引用不抢焦点');
  const bare = new Function('_HG', 'nodes', fn + '\nreturn setQuote;')({ quote: null }, {});
  assert.doesNotThrow(() => bare(q), '输入框还没建出来时设引用');
  // clearAtts：整个换一份
  const IF = read('harness/input-fx.js');
  assert.match(IF, /function clearAtts\(\) \{ _HG\.atts = \[\]; \}/);
  // teamBack：有负责人的会话才切回去
  const TEAM = read('harness/teampanel.js');
  const back = TEAM.slice(TEAM.indexOf('function teamBack() {'), TEAM.indexOf('\n}\n', TEAM.indexOf('function teamBack() {')) + 3);
  assert.ok(back.includes('switchTo(_T.root)'), 'teamBack 不在了');
  const went = [];
  const mine = { root: 'lead-1' };
  const teamBack = new Function('_T', 'switchTo', back + '\nreturn teamBack;')(mine, (sid) => went.push(sid));
  teamBack();
  mine.root = null;
  teamBack();
  assert.deepEqual(went, ['lead-1']);
  // 等渲染帧：input-fx.js 里原生的一帧回调清零，@ 选完把光标放回去的两处都走公共件、挂在标签页的销毁信号上
  assert.ok(!IF.includes('requestAnimationFrame('), 'input-fx.js 里还有原生的一帧回调');
  assert.equal(IF.split('nextFrame(() => nodes.input.setSelectionRange(').length - 1, 2);
  assert.match(IF, /const nextFrame = \(fn\) => raf\(fn, _hgConn \? tabSignal\(_hgConn\) : undefined\);/);
  assert.match(IF, /import \{ raf \} from '\.\.\/core\/raf\.js';\nimport \{ tabSignal \} from '\.\.\/core\/tabs\.js';/);
});

test('关面板卸根：卸的时候抛了，根照样不残留（异常照旧往上抛）', () => {
  const HOST = read('harness/page/host.js');
  const fn = cut(HOST, 'export function pageClose() {', '\n}\n').replace(/^export /, '');
  assert.ok(fn.includes('const r = _root;\n  _root = null;\n  r.unmount();'), 'pageClose 的写法变了（先置空再卸）');
  const boot = (src) => new Function('let _root = null;\n' + src +
    '\nreturn { set: (r) => { _root = r; }, close: pageClose, get: () => _root };')();
  const boom = () => { throw new Error('卸过一次的根'); };
  const a = boot(fn);
  a.set({ unmount: boom });
  assert.throws(() => a.close(), /卸过一次的根/);
  assert.equal(a.get(), null, '抛了之后根不残留（下次挂载不会被旧根挡住）');
  // 对照：先卸再置空的写法——抛了旧根就留在 _root 上
  const OLD = fn.replace('const r = _root;\n  _root = null;\n  r.unmount();', '_root.unmount();\n  _root = null;');
  assert.notEqual(OLD, fn, '对照没有命中：pageClose 的写法变了');
  const b = boot(OLD);
  const root = { unmount: boom };
  b.set(root);
  assert.throws(() => b.close(), /卸过一次的根/);
  assert.equal(b.get(), root, '变异体：抛了之后旧根还留着');
});

// ---- 文案表与转义（model.js） ----

test('文案表与 chip 的字：权限两档、思考各档的中文名；认不出的权限按默认写，没设思考写「默认」', async () => {
  assert.deepEqual([PERMS, THINKS, THINK_TOK],
    [{ auto: '自动执行', confirm: '变更前确认' },
      { low: '低', medium: '中', high: '高', xhigh: '最高', max: '最高', disabled: '关', enabled: '开' },
      { low: '4K', medium: '10K', high: '20K', max: '32K' }]);
  assert.deepEqual([permText('auto'), permText('confirm'), permText('没这一档'), permText(undefined)],
    ['自动执行', '变更前确认', '自动执行', '自动执行']);
  assert.deepEqual([thinkText(null), thinkText('low'), thinkText('max'), thinkText('xhigh'), thinkText('disabled'), thinkText('enabled')],
    ['默认', '低', '最高', '最高', '关', '开'], 'xhigh 在它就是最高档的模型上照「最高」写；开关档写关 / 开');
  assert.deepEqual([modelText('a', { default: 'b' }), modelText(null, { default: 'b' }), modelText(null, null), modelText('', {})],
    ['a', 'b', '模型', '模型']);
  // 权限、思考弹层（pop/perm.jsx、pop/think.jsx）用的就是这几张表；会话页的横幅文案经 chips.js 以原来的名字取它们
  const CH = read('harness/chips.js');
  assert.match(CH, /import \{ PERMS, THINKS, THINK_TOK \} from '\.\/composer\/model\.js';\n/);
  assert.match(CH, /const _HG_PERMS = PERMS, _HG_THINKS = THINKS, _HG_THINK_TOK = THINK_TOK;/);
  // 对照：认不出的权限写成 undefined
  const b1 = await badModel('export const permText = (perm) => PERMS[perm] || PERMS.auto;', 'export const permText = (perm) => PERMS[perm];');
  assert.equal(b1.permText('没这一档'), undefined, '变异体：界面出现「权限：undefined」');
  // 对照：没设思考档不写「默认」
  const b2 = await badModel("export const thinkText = (lv) => (lv ? THINKS[lv] || lv : '默认');", 'export const thinkText = (lv) => (lv ? THINKS[lv] || lv : "");');
  assert.equal(b2.thinkText(null), '', '变异体：思考 chip 上只剩一个箭头');
  // 对照：xhigh 没有中文名（芯片与回执里露出英文原名）
  const b3 = await badModel("xhigh: '最高', max: '最高', disabled: '关', enabled: '开' };", "max: '最高', enabled: '开' };");
  assert.deepEqual([b3.thinkText('xhigh'), b3.thinkText('disabled')],
    ['xhigh', 'disabled'], '变异体：xhigh 与关都露出英文原名');
});

test('拼进 HTML 串的文字转义：五个字符都换掉，与 core/util.js 的 esc 同一套', async () => {
  assert.equal(escText('<a href="x" title=\'y\'>&</a>'), '&lt;a href=&quot;x&quot; title=&#39;y&#39;&gt;&amp;&lt;/a&gt;');
  assert.equal(escText(0), '0');
  assert.equal(escText(null), 'null');
  assert.equal(escText("it's"), 'it&#39;s');
  // 对照：单引号不换——拼进单引号属性里就能逃出去
  const b1 = await badModel(`.replace(/'/g, '&#39;');`, ';');
  assert.equal(b1.escText("it's"), "it's", '变异体：单引号原样进 HTML');
  // 对照：小于号不换
  const b2 = await badModel(`.replace(/</g, '&lt;')`, '');
  assert.notEqual(b2.escText('<img>'), escText('<img>'), '变异没有命中');
  assert.equal(b2.escText('<img>'), '<img&gt;', '变异体：小于号原样进 HTML——能开出一个标签');
});

// ---- 接线 ----

const harnessFiles = (dir) => fs.readdirSync(path.join(projectRoot, 'web/js', dir), { withFileTypes: true }).flatMap((e) => {
  const rel = dir + '/' + e.name;
  return e.isDirectory() ? harnessFiles(rel) : (/\.(js|jsx)$/.test(e.name) ? [rel] : []);
});
/** 整页骨架的源码（page/frame.jsx）：整页由 React 组件画（main.js 里不再有 innerHTML 模板）。 */
const TEMPLATE = read('harness/page/frame.jsx');

test('接线：底部一行整行是骨架里的一个槽，槽里画整行；骨架里不再有行内的任何节点', () => {
  assert.ok(!read('harness/main.js').includes('_hgWrap.innerHTML'), 'main.js 里还留着整页模板');
  for (const [slot, comp] of [['head', 'Head'], ['attbar', 'AttBar'], ['quotebar', 'QuoteBar']]) {
    assert.equal(TEMPLATE.split('<div data-hg-' + slot + '><' + comp + ' store={store} on={on} /></div>').length - 1, 1, '骨架里的槽：' + slot);
  }
  for (const gone of ['data-hg-send', 'data-hg-cost', 'data-hg-more', 'data-hg-perm', 'data-hg-think', 'data-hg-model',
    'data-hg-mcp', 'data-hg-skill', 'data-hg-att', 'data-hg-snip', 'data-hg-team ', 'data-hg-activity', 'hg-card-foot',
    'data-hg-proj', 'data-hg-attbar ', 'data-hg-quotebar ', 'data-hg-head ',
    // 上部的节点：按边界比，别把槽名 data-hg-quotebar 当成节点 data-hg-quote
    'data-hg-projname', 'data-hg-atts', 'data-hg-quote', 'data-hg-membertag']) {
    assert.ok(!new RegExp(gone + '(?=[\\s">])').test(TEMPLATE), '模板里还留着 ' + gone);
  }
  for (const gone of ['hg-card-head', 'class="hg-atts"', 'class="hg-quote"']) {
    assert.ok(!TEMPLATE.includes(gone), '模板里还留着 ' + gone);
  }
  assert.match(TEMPLATE, /<div data-hg-foot><Foot store=\{store\} on=\{on\} \/><\/div>/, '槽里画整行，宿主的入口原样交给它');
  assert.match(TEMPLATE, /import \{ Foot \} from '\.\.\/composer\/foot\.js';/);
  // 整棵骨架的初次挂载同步做（page/host.js）：不能在调度器里排在会话流的初次挂载前面——不然 pageMount 返回时
  // 节点表还没就位、后面的装配拿不到节点（行为上的对照见隔离套件：拿掉 flushSync 探针报「页面里那一段抛了」）
  const HOST = read('harness/page/host.js');
  assert.match(HOST, /import \{ flushSync \} from 'react-dom';/);
  const renders = HOST.split('_root.render(').length - 1, wrapped = HOST.split('flushSync(() => _root.render(').length - 1;
  assert.ok(renders >= 1 && renders === wrapped, 'page/host.js 里有裸的 root.render：' + renders + ' 个 render、' + wrapped + ' 个包在里面');
  // 槽自己不占盒子；行内的东西照旧是所在那一行的直接项目
  const css = fs.readFileSync(path.join(projectRoot, 'web/style/harness.css'), 'utf8');
  const slotRule = css.match(/\[data-hg-tophead\][^{}]*\{ display: contents; \}/);
  assert.ok(slotRule, '样式里找不到「槽自己不占盒子」那条规则');
  for (const slot of ['tophead', 'topstate', 'head', 'attbar', 'quotebar', 'foot', 'queuebar', 'askslot', 'jumpslot', 'capslot',
    'popslot', 'mention', 'overlay']) {
    assert.ok(slotRule[0].includes('[data-hg-' + slot + ']'), '槽不在那条规则里：' + slot);
  }
  assert.match(css, /\.hg-card-foot \{ display: flex; align-items: center; gap: 8px; padding-top: 6px;/);
  for (const rule of ['.hg-more-menu', '.hg-more-item', '.hg-input-card.hg-narrow .hg-card-foot { flex-wrap: nowrap; position: relative; }',
    '.hg-input-card.hg-narrow .hg-more', '.hg-input-card.hg-narrow.hg-perm-confirm .hg-more',
    '.hg-input-card.hg-perm-confirm .hg-more-item [data-hg-more-permval]', '.hg-input-card.hg-narrow-300',
    '.hg-chip.hg-chip-ico.off', '.hg-chip[data-hg-team].off']) {
    assert.ok(css.includes(rule), '样式里找不到：' + rule);
  }
  // 底部一行里没有活动条：它的样式随元素一起删了
  for (const gone of ['.hg-activity', '.hg-act-dot', '.hg-act-word', '.hg-act-t', 'hg-pulse']) {
    assert.ok(!css.includes(gone), '样式里还留着 ' + gone);
  }
  assert.ok(!fs.readFileSync(path.join(projectRoot, 'web/style/base.css'), 'utf8').includes('@keyframes hg-pulse'));
});

test('接线：点了之后做什么全经 pageOn 交进去——发送、选文件、截图、团队开关、五种弹层、⋯ 菜单', () => {
  const MAIN = read('harness/main.js');
  for (const wire of [
    'send: () => { _HG.busy ? stopGen() : send(); },',
    'ringEl: ctxRingHost,',
    'att: () => nodes.file.click(),',
    'snip: () => harnessSnipStart && harnessSnipStart(false),',
    'team: () => teamToggle(),',
    'beforeMore: closePop,',
    'perm: (el) => permPopOpen(el), think: (el) => thinkPopOpen(el), model: (el) => modelPopOpen(el),',
    'skill: (el) => skillPopOpen(el), mcp: (el) => mcpPopOpen(el),',
    'pop: (kind, el) => { if (_HG.pop === kind) { closePop(); return; } popOpens[kind](el); },',
    'if (popOpens[kind]) popOpens[kind](anchor);',
  ]) assert.ok(MAIN.includes(wire), 'main.js 的 pageOn 里找不到：' + wire);
  assert.match(MAIN, /import \{ teamBack, teamMount, teamOf, teamOpen, teamToggle \} from '\.\/teampanel\.js';/);
  assert.match(MAIN, /import \{ harnessPerm \} from '\.\/uistate\.js';/, 'main.js 只要权限的写入入口');
  // 标题的换法跟着会话清单走：刷新清单时对上当前会话就换（sessions.js），列表里改名后也换（sidelist.js）
  for (const rel of ['harness/sessions.js', 'harness/sidelist.js']) {
    assert.match(read(rel), /import \{ harnessTitle \} from '\.\/uistate\.js';/, rel + ' 从界面状态模块取标题的写法');
  }
  // 组件只认 on 上交进来的入口：foot.jsx 不 import 会话页的任何模块（弹层、工具函数都不认识）
  assert.ok(!/from '\.\.\/(input-fx|util|chips|mcp-pop|teampanel)\.js'/.test(read('harness/composer/foot.jsx')));
});

test('接线：行内的节点归组件画，全前端没有别处再直接改它们；权限 / 思考 / 模型只写 _HG', () => {
  const files = harnessFiles('harness');
  assert.ok(files.length > 60 && files.includes('harness/main.js'), '扫到的前端文件不对：' + files.length);
  for (const rel of files) {
    const src = read(rel);
    for (const gone of ['permChipLabel', 'thinkChipLabel', 'setChip', '_hgMoreBtn', '_hgMoreMenu', '_hgMoreOpen',
      'projChipLabel', 'renderAtts', '_hgAttsEl', 'quoteBodyEl', 'quoteEl', 'set_quoteEl', 'd.tag']) {
      assert.ok(!src.includes(gone), rel + ' 里还留着 ' + gone);
    }
    // 附件数组是受管的界面状态：就地改内容仓库判它没变，附件条不重画
    assert.ok(!/_HG\.atts\.(?:push|splice|sort|reverse|pop|shift|unshift)\(/.test(src) && !/_HG\.atts\.length\s*=[^=]/.test(src),
      rel + ' 就地改附件数组');
    // 查到行内某个节点就直接改它的写法：值归状态、画归组件，这样的写法写不到组件画出来的节点上
    const direct = src.match(/\[data-hg-(?:att|snip|perm|skill|mcp|team|more|moremenu|think|model|send|cost|proj|projname|atts|quote|quotebody|membertag)\]\s*['"]?\)?[^\n]{0,60}?\.(?:innerHTML|onclick|textContent|title|classList|style)\s*[=.]/);
    assert.equal(direct, null, rel + ' 直接改行内的节点：' + (direct && direct[0].slice(0, 90)));
  }
  const V4 = read('harness/v4main.js');
  assert.match(V4, /if \(meta\.permission && meta\.permission !== _HG\.perm\) harnessPerm\(meta\.permission\);\n\s+var _st = meta\.think \|\| null;\n\s+if \(_st !== _HG\.thinkLv\) _HG\.thinkLv = _st;/,
    '切回历史会话：权限、思考档跟着会话走（chip 看着状态自己变）');
  assert.match(read('harness/shell.js'), /_HG\.teamBtn = null; _HG\.mcpOn = null; _HG\.narrow = 0;/, '关面板时这三个不带去下一场');
  assert.match(read('harness/chatctl.js'), /_HG\.model = prev;   \/\/ 回滚：模型 chip 如实反映会话模型（它看这个状态）/);
});

test('权限的写入口（harnessPerm）：写状态，并把输入卡标成「变更前确认」——窄屏下 chip 被收进菜单，橙色警示靠卡片上这个类', async () => {
  const U = read('harness/uistate.js');
  const card = { cls: new Set() };
  card.classList = { toggle: (k, f) => (f ? card.cls.add(k) : card.cls.delete(k)) };
  nodes.wrap = { querySelector: (sel) => (sel === '.hg-input-card' ? card : null) };
  harnessPerm('confirm');
  assert.deepEqual([_HG.perm, _UI.get().perm, card.cls.has('hg-perm-confirm')], ['confirm', 'confirm', true]);
  harnessPerm('auto');
  assert.deepEqual([_HG.perm, card.cls.has('hg-perm-confirm')], ['auto', false], '换回自动执行：警示撤掉');
  assert.equal(_UI.get().perm, 'auto', '仓库里的也换了');
  // 对照：只写状态、不切卡片的类
  const bad = U.replace("  if (card) card.classList.toggle('hg-perm-confirm', mode === 'confirm');\n", '');
  assert.notEqual(bad, U, '变异没有命中');
  const { harnessPerm: noCard } = await loadSource(bad, 'harness/uistate.js');
  noCard('confirm');
  assert.deepEqual([_HG.perm, card.cls.has('hg-perm-confirm')], ['confirm', false], '变异体：窄屏下看不出是「变更前确认」');
  nodes.wrap = null;
  assert.doesNotThrow(() => noCard('auto'), '面板不在时也不抛');
});

test('窄屏（main.js 的 _hgNarrowSync）：按输入卡的实际宽度记下「有多窄」，并给卡片切类；没排版出来（宽度 0）不算窄', () => {
  const MAIN = read('harness/main.js');
  const a = MAIN.indexOf('  function _hgNarrowSync() {');
  assert.ok(a > 0, '_hgNarrowSync 不在了');
  const fn = MAIN.slice(a, MAIN.indexOf('\n  }\n', a) + 5);
  const mk = () => {
    const card = { clientWidth: 0, cls: new Set() };
    card.classList = { toggle: (k, f) => (f ? card.cls.add(k) : card.cls.delete(k)) };
    const run = new Function('nodes', '_HG_NARROW_W', '_HG_NARROW_W2', '_HG', 'closePop', fn + '\nreturn _hgNarrowSync;')({ inputCard: card }, 600, 300, _HG, () => {});
    return { card, run };
  };
  const r = mk();
  for (const [w, narrow, cls] of [[820, 0, []], [600, 1, ['hg-narrow']], [520, 1, ['hg-narrow']], [300, 2, ['hg-narrow', 'hg-narrow-300']],
    [180, 2, ['hg-narrow', 'hg-narrow-300']], [0, 0, []], [700, 0, []]]) {
    r.card.clientWidth = w;
    r.run();
    assert.deepEqual([_HG.narrow, [...r.card.cls]], [narrow, cls], '宽 ' + w);
  }
  assert.match(MAIN, /if \(window\.ResizeObserver && nodes\.inputCard\) \{\n\s+try \{ new ResizeObserver\(_hgNarrowSync\)\.observe\(nodes\.inputCard\); \} catch\(_\) \{\}\n\s+\}/,
    '宽度观察只挂在卡片自己身上（随旧 DOM 一起消失，不在 document 上累积）');
  assert.ok(!/window\.addEventListener\('resize',\s*_hgNarrowSync/.test(MAIN), '窄屏同步不挂 window.resize（那是 document 级监听，tab 反复重建会累积）');
});

test('窄屏（main.js 的 _hgNarrowSync）：档位一变就关掉开着的弹层——贴着的那颗钮被收进「⋯」菜单或刚放出来；斜杠菜单不关；档位没变不关', () => {
  const MAIN = read('harness/main.js');
  const a = MAIN.indexOf('  function _hgNarrowSync() {');
  assert.ok(a > 0, '_hgNarrowSync 不在了');
  const fn = MAIN.slice(a, MAIN.indexOf('\n  }\n', a) + 5);
  const stmt = cut(fn, 'if (was !== _HG.narrow', 'closePop();');
  const build = (src) => {
    const card = { clientWidth: 820, cls: new Set() };
    card.classList = { toggle: (k, f) => (f ? card.cls.add(k) : card.cls.delete(k)) };
    const closed = [];
    // 替身照 closePop 的做法：关掉时把 pop 清成 null
    const run = new Function('nodes', '_HG_NARROW_W', '_HG_NARROW_W2', '_HG', 'closePop', src + '\nreturn _hgNarrowSync;')(
      { inputCard: card }, 600, 300, _HG, () => { closed.push(_HG.pop); _HG.pop = null; });
    const step = (w, pop) => { card.clientWidth = w; _HG.pop = pop; const n = closed.length; run(); return closed.slice(n); };
    step(820, null);   // 从最宽一档起步（不依赖上一个用例留下的档位）
    return step;
  };
  const step = build(fn);
  // 变窄、变到最窄档、从最窄档回来、变宽：档位一变就关
  assert.deepEqual([step(520, 'perm'), step(300, 'mcp'), step(520, 'skill'), step(820, 'model')],
    [['perm'], ['mcp'], ['skill'], ['model']]);
  step(520, null);
  // 卡片没排版出来（宽度 0）也算换了档位：它藏着，弹层跟着关；没开着弹层就不去关
  assert.deepEqual([step(400, 'perm'), step(820, null), step(520, null)], [[], [], []]);
  assert.deepEqual(step(0, 'mcp'), ['mcp']);
  step(520, null);
  // 档位没变（同一档里拖宽窄）不关：开着弹层打字、调分屏都不受影响
  assert.deepEqual([_HG.narrow, step(520, 'perm'), step(400, 'perm'), step(400, 'mcp'), step(520, 'model')],
    [1, [], [], [], []]);
  assert.deepEqual([step(300, 'slash'), step(520, 'slash'), step(820, 'slash')], [[], [], []],
    '斜杠菜单贴的是输入框，不跟着档位关');
  // 对照（变异）三处：档位变了不关；斜杠菜单也关；档位没变也关——三样里坏了一样就要被认出来
  for (const [from, to, what] of [[stmt, '', '档位变了不关弹层'],
                                  [" && _HG.pop !== 'slash'", '', '斜杠菜单也跟着关'],
                                  ['was !== _HG.narrow && ', '', '档位没变也关']]) {
    const bad = build(mutant(fn, from, to));
    const shrink = bad(520, 'perm');
    bad(300, 'slash');
    const slashGone = _HG.pop === null;
    bad(820, null);
    const same = bad(820, 'perm');
    assert.ok(!(shrink.length === 1 && !slashGone && same.length === 0), '变异体没被认出来：' + what);
  }
});

// ---- 上下文圆环 ----

const ACCENT = 'var(--accent)', ORANGE = 'var(--neon-orange, #d29922)', RED = 'var(--neon-red, #e06c75)';
const C = 2 * Math.PI * 10;
const arc = (col, pct) => '<circle cx="12" cy="12" r="10" fill="none" stroke="' + col + '" stroke-width="3" stroke-dasharray="' + C
  + '" stroke-dashoffset="' + (C * (1 - pct / 100)) + '" stroke-linecap="round" transform="rotate(-90 12 12)"></circle>';
const ringHtml = (ring, base) => draw({ ctxRing: ring, compactBase: base || 90 }, CtxRing);
const atv = (used, max, base) => ringView({ used, max }, base || 90);

test('圆环的数据：没有分母、或者还没有用量——只画底轨，不写百分比', async () => {
  const bare = { used: 0, max: 0, full: false, pct: 0, text: '', col: '', warn: false };
  assert.deepEqual(ringView(null, 90), bare);
  assert.deepEqual(ringView({ used: 0, max: 0 }, 90), bare);
  assert.deepEqual(ringView({ used: 300000, max: 0 }, 90), bare, '分母未知时用量也不留：没有分母的百分比是猜的');
  assert.deepEqual(atv(0, 1000000), { used: 0, max: 1000000, full: false, pct: 0, text: '0%', col: ACCENT, warn: false },
    '分母有了、用量还没有');
  const only = '<span class="hg-cost" data-hg-cost="true">' + TRACK + '</svg></span>';
  assert.equal(ringHtml(null), only, '还没有这个会话的数');
  assert.equal(ringHtml({ used: 0, max: 0 }), only, '分母未知');
  assert.equal(ringHtml({ used: 0, max: 1000000 }), only, '有分母没用量：一样只有底轨——「0%」会被读成「上下文被清空」');
  // 对照：没用量也当成有用量
  const b1 = await badModel('const full = used > 0;', 'const full = true;');
  assert.equal(atv(0, 1000000).full, false);
  assert.equal(b1.ringView({ used: 0, max: 1000000 }, 90).full, true, '变异体：没用量也去画弧和百分比');
  // 对照：组件不看圆环的数据
  const b2 = (await badFoot('useUi(store, "ctxRing")', 'null')).CtxRing;
  _UI.set(HOME);
  _HG.ctxRing = { used: 250000, max: 1000000 };
  assert.equal(render(createElement(b2, { store: _UI })), only, '变异体：有用量也只有底轨');
});

test('圆环的数据：百分比显示向下取整（99.5% 不能看着像满格）；判色用四舍五入，与胶囊同一档', async () => {
  assert.deepEqual(atv(250000, 1000000), { used: 250000, max: 1000000, full: true, pct: 25, text: '25%', col: ACCENT, warn: false });
  const near = atv(995000, 1000000);
  assert.equal(near.text, '99%', '显示 99%，不是 100%');
  assert.equal(near.col, RED, '判色看的是四舍五入后的 100%：红');
  assert.equal(near.warn, true);
  const over = atv(1500000, 1000000);
  assert.deepEqual([over.pct, over.text, over.col], [100, '100%', RED], '超了窗口：封在 100%，真满格才写 100');
  // 对照：显示也四舍五入
  const b1 = await badModel("text: Math.floor(pct) + '%',", "text: Math.round(pct) + '%',");
  assert.equal(b1.ringView({ used: 995000, max: 1000000 }, 90).text, '100%', '变异体：99.5% 显示成 100%');
  // 对照：判色也向下取整
  const b2 = await badModel('const band = Math.round(pct);', 'const band = Math.floor(pct);');
  assert.equal(b2.ringView({ used: 796000, max: 1000000 }, 90).warn, false, '变异体：79.6% 在胶囊上已经橙了，这里还不橙');
});

test('圆环的数据：到预警线变橙——预警线跟着窗口档位与这个会话方案的压缩线走', async () => {
  assert.equal(_hgWarnPct(1000000, 90), 80);
  const on = atv(796000, 1000000);
  assert.deepEqual([on.text, on.col, on.warn], ['79%', ORANGE, true]);
  const off = atv(794000, 1000000);
  assert.deepEqual([off.col, off.warn], [ACCENT, false]);
  // 小窗口档位的压缩线被 CLI 封顶在「窗口 − 33000」，预警线跟着下移
  assert.equal(_hgWarnPct(128000, 90), 69);
  assert.equal(atv(88500, 128000).warn, true, '69.1%：到了');
  assert.equal(atv(87500, 128000).warn, false, '68.4%：没到');
  // 方案自己设了压缩线 75%：预警线落到 70%
  assert.equal(_hgWarnPct(1000000, 75), 70);
  assert.equal(atv(700000, 1000000, 75).warn, true);
  assert.equal(atv(690000, 1000000, 75).warn, false);
  assert.equal(atv(700000, 1000000, 90).warn, false, '同一条用量，按默认的 90% 还没到预警线');
  // 对照：不看会话自己的压缩线
  const b1 = await badModel('const warnAt = _hgWarnPct(max, base);', 'const warnAt = _hgWarnPct(max, 90);');
  assert.equal(b1.ringView({ used: 700000, max: 1000000 }, 75).warn, false, '变异体：方案把压缩线设在 75%，用到 70% 也不预警');
  // 对照：组件不把会话的压缩线交给它
  const b2 = (await badFoot("ringView(ring, base)", "ringView(ring, 90)")).CtxRing;
  _UI.set(HOME);
  _HG.compactBase = 75; _HG.ctxRing = { used: 700000, max: 1000000 };
  assert.ok(render(createElement(b2, { store: _UI })).startsWith('<span class="hg-cost" data-hg-cost="true">'), '变异体：方案把压缩线设在 75%，圆环不预警');
});

test('圆环：有用量才画弧与百分比；到预警线整块带 warn 类（样式据此变橙）', async () => {
  const quarter = '<span class="hg-cost" data-hg-cost="true">' + TRACK + arc(ACCENT, 25) + '</svg><span class="hg-ctx-pct">25%</span></span>';
  assert.equal(ringHtml({ used: 250000, max: 1000000 }), quarter);
  const hot = '<span class="hg-cost warn" data-hg-cost="true">' + TRACK + arc(ORANGE, 796000 / 1000000 * 100)
    + '</svg><span class="hg-ctx-pct">79%</span></span>';
  assert.equal(ringHtml({ used: 796000, max: 1000000 }), hot);
  _UI.set(HOME);
  _HG.compactBase = 75; _HG.ctxRing = { used: 700000, max: 1000000 };
  const html = render(createElement(CtxRing, { store: _UI }));
  assert.ok(html.startsWith('<span class="hg-cost warn" data-hg-cost="true">'), '压缩线改了，同一个用量就到了预警线');
  assert.ok(html.endsWith('<span class="hg-ctx-pct">70%</span></span>'));
  // 对照：不画弧
  const b1 = (await badFoot('v.full ? /* @__PURE__ */ jsx(\n        "circle",', 'false ? /* @__PURE__ */ jsx(\n        "circle",')).CtxRing;
  _UI.set(HOME);
  _HG.ctxRing = { used: 250000, max: 1000000 };
  const flat = render(createElement(b1, { store: _UI }));
  assert.equal(flat, '<span class="hg-cost" data-hg-cost="true">' + TRACK + '</svg><span class="hg-ctx-pct">25%</span></span>',
    '变异体：只剩底轨和文字');
  // 对照：不带 warn 类
  const b2 = (await badFoot('"hg-cost" + (v.warn ? " warn" : "")', '"hg-cost"')).CtxRing;
  _HG.ctxRing = { used: 796000, max: 1000000 };
  assert.ok(render(createElement(b2, { store: _UI })).startsWith('<span class="hg-cost" data-hg-cost="true">'), '变异体：到预警线也不带 warn');
});

test('接线：圆环的数据只经 _hgDrawCtxRing 整个换；节点由组件画，别处不直接改它；圆环的节点交给容量卡', () => {
  const FX = read('harness/fx.js');
  // 第三个参数：这个数是不是实时链给的（忙时轮询只升不降，为的是不去动实时链画上去的数）
  assert.match(FX, /function _hgDrawCtxRing\(used, ctxMax, fromLive\) \{\n    _HG\.ctxRing = ctxMax > 0 \? \{ used: used, max: ctxMax, live: !!fromLive \}\n\s+: \{ used: 0, max: 0, live: !!fromLive \};\n    _hgDynDirty\(\);/);
  assert.ok(!/_HG\.ctxRing\.(used|max) *=[^=]/.test(FX), '就地改 used / max：仓库判它没变，界面不重画');
  assert.match(FX, /^let _hgCostEl = null;.*容量卡的锚点节点/m, '锚点节点是本模块的局部变量（只本模块用，不走 state.js）');
  assert.ok(!FX.includes('set__hgCostEl'), '容量卡的锚点不再走 state.js 的 set__hgCostEl');
  // 真跑：节点交进来 → 记下节点、给容量卡绑悬浮；交回 null → 清节点、把开着的容量卡收掉
  const rig = (src) => {
    const a = src.indexOf('function ctxRingHost(el) {');
    assert.ok(a > 0, 'ctxRingHost 不在了');
    const fn = src.slice(a, src.indexOf('\n  }\n', a) + 5);
    const log = [];
    const api = new Function('_hgCtxCardBind', '_hgCtxCardClose', 'let _hgCostEl = null;\n' + fn +
      '\nreturn { host: ctxRingHost, el: () => _hgCostEl };')(
      () => { log.push(['bind']); }, () => { log.push(['close']); });
    return { log, host: api.host, el: api.el };
  };
  const node = {};
  const good = rig(FX);
  good.host(node);
  assert.deepEqual([good.el(), good.log], [node, [['bind']]]);
  good.host(null);
  assert.deepEqual([good.el(), good.log], [null, [['bind'], ['close']]]);
  const lost = rig(FX.replace('    _hgCostEl = el;\n', ''));
  lost.host(node);
  assert.deepEqual([lost.el(), lost.log], [null, [['bind']]], '变异体：节点没记下，容量卡找不到圆环在哪');
  const stuck = rig(FX.replace('    if (!el) { _hgCtxCardClose(); return; }\n', ''));
  stuck.host(null);
  assert.deepEqual([stuck.el(), stuck.log], [null, [['bind']]], '变异体：面板卸了，挂在 body 上的容量卡没收');
  assert.ok(!read('harness/v4paint.js').includes('_HG.ctxRing.used = '), '实时链那一头也不就地改');
  assert.ok(!read('harness/sessions.js').includes("classList.remove('warn')"), '切会话时圆环自己按状态重画，不用手动清预警类');
});

// ---- 圆环数据的来源标记 ----

test('圆环来源标记：_hgDrawCtxRing 的第三个参数落进 ctxRing.live（忙时轮询靠它分清环上的数是谁给的）', () => {
  const DRAW = cut(read('harness/fx.js'), '  function _hgDrawCtxRing(used, ctxMax, fromLive) {', '\n  }\n');
  const rig = (src) => {
    const HG = {};
    const dirt = [];
    const f = run(src + '\nreturn _hgDrawCtxRing;', { _HG: HG, _hgDynDirty: () => { dirt.push(1); } });
    return { HG, dirt, f };
  };
  const r = rig(DRAW);
  r.f(500, 200000, 'x');
  assert.deepEqual(r.HG.ctxRing, { used: 500, max: 200000, live: true }, '实时链给的数带着标记（真值不拘）');
  r.f(300, 200000);
  assert.deepEqual(r.HG.ctxRing, { used: 300, max: 200000, live: false }, '不带标记的：恢复的记忆、5s 轮询画的真值都是这一类');
  r.f(0, 0, true);
  assert.deepEqual(r.HG.ctxRing, { used: 0, max: 0, live: true }, '分母未知归 0 时标记照带');
  assert.equal(r.dirt.length, 3, '每画一次都通知面板跟着重画');
  // 变异对照：标记恒假——忙时轮询就分不清环上的数是不是实时链的了
  const bad = DRAW.replace(/!!fromLive/g, 'false');
  assert.notEqual(bad, DRAW, '变异没有命中');
  const b = rig(bad);
  b.f(500, 200000, 'x');
  assert.equal(b.HG.ctxRing.live, false, '变异体：标记丢了');
});

test('忙时轮询只对实时链给的数只升不降；不带标记的（恢复的记忆）被后端这一拍的真值直接顶上', async () => {
  const POLL = () => cut(read('harness/fx.js'), '  function _hgCtxPoll(live) {', '\n  }\n');
  // 真函数写 _HG.ctxRing：下一拍的 cur 从这里读，替身照做
  const rig = (src) => {
    const fx = fakeFetch();
    const drawn = [];
    const HG = { sid: 's1', busy: true, ctxRing: null };
    const poll = run('let _hgCtxInFlight = false, _hgCtxPollPending = false;\n' +
      'const set__hgCtxInFlight = (v) => { _hgCtxInFlight = v; };\n' +
      'const set__hgCtxPollPending = (v) => { _hgCtxPollPending = v; };\n' + src, {
      _HG: HG, fetch: fx.fetch,
      _hgCtxWinGet: () => 0, _HG_CTX_FALLBACK: 256000,
      _hgDrawCtxRing(used, max, live) { drawn.push([used, max, !!live]); HG.ctxRing = { used, max, live: !!live }; },
      _hgCtxSave() {}, _hgCtxKey: (s) => 'hg-ctx:' + s, localStorage: { getItem: () => 'null' },
      renderCtxRing: () => {},
    }, 'return _hgCtxPoll;');
    return { poll, fx, HG, drawn };
  };
  const CTX = { ok: true, sid: 's1', used: 100, window: 200000, badMax: 300000 };
  // 环上的数是实时链给的：真值比它小（后台压缩过、或真值还没涨上去）不许把环拉下来，标记跟着留下
  const up = rig(POLL());
  up.HG.ctxRing = { used: 500, max: 200000, live: true };
  up.poll();
  await up.fx.reply(0, CTX);
  await tick();
  assert.deepEqual(up.drawn[0], [500, 200000, true], '真值更小：不换数，标记留下（下一拍才认得出还是实时链的）');
  // 同一会话下一拍真值涨上去了：换；换上的已是后端的数，标记摘掉
  up.poll();
  await up.fx.reply(1, { ...CTX, used: 700 });
  await tick();
  assert.deepEqual(up.drawn[1], [700, 200000, false]);
  // 环上的数不是实时链给的（切回来时恢复的记忆）：后端真值直接顶上——哪怕更小，
  // 否则后台压缩过的会话被钉在压缩前的读数上，直到会话停下
  const mem = rig(POLL());
  mem.HG.ctxRing = { used: 500, max: 200000, live: false };
  mem.poll();
  await mem.fx.reply(0, CTX);
  await tick();
  assert.deepEqual(mem.drawn[0], [100, 200000, false]);
  // 对照（变异）：不认来源标记——恢复的记忆也被「只升不降」钉住
  const noLive = POLL().replace('const fromLive = !!cur.live;', 'const fromLive = true;');
  assert.notEqual(noLive, POLL(), '变异一没有命中');
  const a = rig(noLive);
  a.HG.ctxRing = { used: 500, max: 200000, live: false };
  a.poll();
  await a.fx.reply(0, CTX);
  await tick();
  assert.deepEqual(a.drawn[0], [500, 200000, true], '变异体：记忆也被钉在压缩前');
  // 对照（变异）：只升不降的守卫没了——实时链给的数被更小的真值拉下来
  const noGuard = POLL().replace('const take = j.used <= bad && (!fromLive || j.used > (cur.used || 0));', 'const take = j.used <= bad;');
  assert.notEqual(noGuard, POLL(), '变异二没有命中');
  const g = rig(noGuard);
  g.HG.ctxRing = { used: 500, max: 200000, live: true };
  g.poll();
  await g.fx.reply(0, CTX);
  await tick();
  assert.deepEqual(g.drawn[0], [100, 200000, false], '变异体：环被真值拉下来（上下文途中跳变）');
});

test('接线：v4paint 用实时读数画环时置上来源标记；切回会话在恢复记忆之后立刻向后端要一次真值', () => {
  const VP = read('harness/v4paint.js');
  const SESS = read('harness/sessions.js');
  // 实时链画环的标记只跟「用的数是不是实时读数」走：live=0 时画的是上一帧环值，不是实时链给的
  const marked = /try \{ _rr\(_tru, _HG\.ctxRing\.max, live > 0\); \} catch \(e\) \{\}/;
  assert.match(VP, marked);
  // 变异对照：标记丢了，同一判据必须不成立
  const badVp = VP.replace('_rr(_tru, _HG.ctxRing.max, live > 0);', '_rr(_tru, _HG.ctxRing.max);');
  assert.notEqual(badVp, VP, '变异没有命中');
  assert.doesNotMatch(badVp, marked, '变异体：实时链画环不置标记');
  // 切回会话：恢复的是切走那一刻的记忆，期间后台压缩过的话它已过期——不等下一拍轮询，
  // 恢复之后立刻要一次真值（setBusy(false) 带出的那一次发在恢复之前，面板没建起来时还会被挡下）
  const order = (src) => {
    const a = src.indexOf('_hgCtxRestore(sid);');
    const b = src.indexOf('try { _hgCtxPoll(); } catch (_) {}');
    return a >= 0 && b > a;
  };
  assert.ok(order(SESS), '恢复记忆之后立刻向后端要一次真值');
  const badSess = SESS.replace('    try { _hgCtxPoll(); } catch (_) {}\n', '');
  assert.notEqual(badSess, SESS, '变异没有命中');
  assert.ok(!order(badSess), '变异体：切回时不再要真值，环停在过期记忆上');
});
