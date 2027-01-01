// 子代理设置（管理页）与 @ 子代理提及：
//
//   · 纯函数（composer/model.js）：@ 候选合并（子代理在前、停用的不提、按名字含 query 过滤）、衬底分段
//     （agent 与 file 两种底色、长的先匹配）、定义里思考档位下拉画哪几档（只画模型真有的档位）；
//   · 组件（pop/agentdefs.jsx）经 serverRenderer 渲染成 HTML 串：内置行的「内置」徽标与模型显示、自定义行
//     的作用域徽标 / 启停钮 / 删除确认、新增表单的字段、后端来的字当文本画；
//   · 组件里的按钮真点（helpers/react-rig.mjs 手写分发器）：启停 / 删除 / 修改发什么、档位下拉换模型后怎样；
//   · 宿主与接线读源码钉住：openModal 的入口、post 的动作名、内置保存写 agents-state 的动作、焦点视图的
//     关键接线（关右窗格 / 隐藏主流 / 输入框禁用 / 面包屑）、v4Close 清焦点、输入卡在子详情模式下拦发送。
//
// 每处带变异对照（改坏一处源码再断言，必须红）。只依赖 Node 内置模块与 vendor 里的 React，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { cut, fakeFetch, mutant, run, tick } from './helpers/async-rig.mjs';
import { projectRoot, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { reactRig } from './helpers/react-rig.mjs';
import { EVIL, asText, check, selfCheck } from './helpers/html-check.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web', rel), 'utf8');
const flat = (rel) => read(rel).replace(/\r\n/g, '\n');
const M = await web('harness/composer/model.js');
const { AgentDefs } = await web('harness/pop/agentdefs.js');
const render = await serverRenderer();
const { createElement } = await import('react');

const squish = (s) => String(s).replace(/\s+/g, ' ');
const AGENTDEFS_JSX = flat('js/harness/pop/agentdefs.jsx');
const HOST_SRC = flat('js/harness/agentdefs.js');
const V4MAIN = flat('js/harness/v4main.js');
const FRAME = flat('js/harness/page/frame.jsx');
const TOPBAR = flat('js/harness/composer/topbar.jsx');
const CHATCTL = flat('js/harness/chatctl.js');
const INPUTFX = flat('js/harness/input-fx.js');
const RAIL = flat('js/harness/flow/rail.jsx');

const DEFS = {
  builtin: [
    { name: 'general-purpose', model: '', provider: '', thought: '', follow: true },
    { name: 'Explore', model: 'glm-5.3', provider: 'fc-abc', thought: 'high', follow: false },   // 后端真实形状：裸模型名 + provider 分开
  ],
  custom: [
    { name: 'code-reviewer', file: 'code-reviewer.md', scope: 'user', desc: '审代码的', color: 'blue',
      model: 'fc-abc/glm-5.3', thought: 'max', memory: 'user', tools: ['Read'], inject: true,
      disabled: false, model_void: false, prompt_chars: 12 },
    { name: 'proj-x', file: 'proj-x.md', scope: 'project', desc: '', color: '',
      model: 'glm-5.3', thought: '', memory: 'project', tools: [], inject: false,
      disabled: false, model_void: true, prompt_chars: 0 },
    { name: '停用的', file: 'x.md', scope: 'user', desc: '停着', color: '',
      model: '', thought: '', memory: 'user', tools: [], inject: false,
      disabled: true, model_void: false, prompt_chars: 3 },
    { name: 'old-level', file: 'old-level.md', scope: 'user', desc: '存量档位', color: '',   // 档位是全集下拉那会儿选的
      model: 'fc-z/glm-5.4', thought: 'medium', memory: 'user', tools: [], inject: false,
      disabled: false, model_void: false, prompt_chars: 0 },
  ],
  model_options: [{ value: 'fc-abc/glm-5.3', text: '智谱 · glm-5.3' }, { value: 'fc-z/glm-5.4', text: '智谱 · glm-5.4' },
    { value: 'fc-k/k2', text: 'K · k2' }],
};

// 模型表（/api/harness/models 的形状）：定义里的档位下拉按它画——glm-5.3 的最高档叫 max，glm-5.4 的
// xhigh 上面还有一档，k2 只有关 / 开
const MODELS = { groups: [
  { name: '智谱', models: [{ id: 'glm-5.3', levels: ['low', 'high', 'max'] }, { id: 'glm-5.4', levels: ['low', 'high', 'xhigh', 'max'] }] },
  { name: 'K', models: [{ id: 'k2', levels: ['disabled', 'enabled'] }] },
] };

const VIEW = { defs: DEFS, sid: 's1', mode: 'list' };
const ON = (over) => ({
  post: over && over.post || (() => Promise.resolve({ ok: true })),
  refetch: over && over.refetch || (() => Promise.resolve({ ok: true, ...DEFS })),
  close: over && over.close || (() => {}),
});
const draw = (view, on) => squish(render(createElement(AgentDefs, { view, on: ON(on), onClose: () => {} })));

/** 把一份改过的组件源码（变异体）转译成模块：同一套转译器与加载器，与页面加载的那份只差源码。 */
let esbuild = null;
async function jsxModule(src) {
  esbuild = esbuild || await (await import(pathToFileURL(path.join(projectRoot, 'tools', 'web-build', 'esbuild.mjs')).href)).loadEsbuild(projectRoot);
  const { code } = await esbuild.transform(src, { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8', sourcefile: 'agentdefs.jsx' });
  const { loadSource } = await import('./helpers/load-web.mjs');
  return loadSource(code + '\n// ' + Math.random() + '\n', 'harness/pop/agentdefs.js');
}

// ====================================================================== 纯函数：@ 提及

test('@ 候选合并：子代理在前、停用的不提、按名字含 query 过滤（大小写不敏感）；文件在后原样透传', () => {
  const defs = [
    { name: 'Code-Reviewer', desc: '审代码', disabled: false },
    { name: '停用的', desc: '', disabled: true },
    { name: 'explorer', desc: '探查', disabled: false },
  ];
  const files = [{ name: 'main.py', path: 'src/main.py' }, { name: 'README.md', path: 'README.md' }];
  // 无 query：全部子代理在前、文件在后
  assert.deepEqual(M.mentionCandidates(defs, files, '').map((x) => x.name),
    ['Code-Reviewer', 'explorer', 'main.py', 'README.md']);
  // 子代理按名字过滤（大小写不敏感）；文件后端已搜过，原样跟在后面（名字里没有 query 的也是合法结果）
  assert.deepEqual(M.mentionCandidates(defs, files, 'code').filter((x) => x.agent).map((x) => [x.name, x.agent, x.desc]),
    [['Code-Reviewer', true, '审代码']], '大小写不敏感；agent 项带 kind 与描述');
  assert.deepEqual(M.mentionCandidates(defs, files, 'code').filter((x) => !x.agent).map((x) => x.name),
    ['main.py', 'README.md'], '文件不按名字再滤（会错杀后端的合法结果）');
  // 全部命中不了：空（下拉会按「没有结果」关掉）
  assert.deepEqual(M.mentionCandidates(defs, [], 'zzz'), []);
  // 对照：不过滤停用的——停用的子代理派不出活，不该出现在候选里
  const bad = M.mentionCandidates([{ name: 'a', disabled: false }], [], '');
  assert.ok(!M.mentionCandidates([{ name: '停用的', disabled: true }], [], '').length, '停用的不提');
  assert.equal(bad.length, 1, '启用的照常');
});

test('衬底分段：agent 与 file 两种底色；同一句话里两个表都认；长的先匹配', () => {
  const segs = M.overlaySegs('看看 @code 的 src/main.py', ['src/main.py'], ['code']);
  assert.deepEqual(segs, [
    { t: '看看 @', k: '' },
    { t: 'code', k: 'agent' },
    { t: ' 的 ', k: '' },
    { t: 'src/main.py', k: 'file' },
  ]);
  // 没有 @ 项：整句一段
  assert.deepEqual(M.overlaySegs('纯文本', [], []), [{ t: '纯文本', k: '' }]);
  // 长的先匹配：a/b 与 a 两个子代理名，输入 @a/b 时不能被 @a 切碎
  const long = M.overlaySegs('@a/b 好用', [], ['a', 'a/b']);
  assert.deepEqual(long.filter((s) => s.k === 'agent').map((s) => s.t), ['a/b']);
});

test('定义里的档位下拉：只画这个模型真有的档位——没有两个「最高」（用户实锤「怎么两个最高」）；已存的档位这个模型没有时补一项标明；模型表没取到退回全集带原值', () => {
  const top = (rows) => rows.filter(([, t]) => t === '最高').length;
  // 对照：全集表里「最高」有两个（xhigh 与 max 都叫最高）——全集铺开的下拉就是这样出的事
  assert.equal(top(Object.keys(M.THINKS).map((k) => [k, M.THINKS[k]])), 2);
  // glm-5.3：最高档叫 max
  assert.deepEqual(M.agentThinkOptions('fc-abc/glm-5.3', MODELS, ''),
    [['', '默认'], ['low', '低'], ['high', '高'], ['max', '最高']]);
  // glm-5.4：xhigh 上面还有一档，叫「极高」（与思考弹层同一张表）；带窗口后缀的模型名也认
  assert.deepEqual(M.agentThinkOptions('glm-5.4[1M]', MODELS, ''),
    [['', '默认'], ['low', '低'], ['high', '高'], ['xhigh', '极高'], ['max', '最高']]);
  // 已存的档位这个模型没有（全集下拉那会儿选的）：补一项原样列出并标明，选中项不掉回第一项
  assert.deepEqual(M.agentThinkOptions('fc-z/glm-5.4', MODELS, 'medium'),
    [['', '默认'], ['low', '低'], ['high', '高'], ['xhigh', '极高'], ['max', '最高'], ['medium', '中（此模型没有这一档）']]);
  // 模型表没取到：退回全集并带原值区分，不至于选不了，也没有重名的选项
  const all = M.agentThinkOptions('fc-abc/glm-5.3', null, '');
  assert.equal(all.length, 1 + Object.keys(M.THINKS).length);
  assert.ok(all.some(([v, t]) => v === 'xhigh' && t === '最高（xhigh）') && all.some(([v, t]) => v === 'max' && t === '最高（max）'));
  assert.equal(new Set(all.map((x) => x[1])).size, all.length);
  // 没指定模型：档位跟会话走，只有一项
  assert.deepEqual(M.agentThinkOptions('', MODELS, 'high'), [['', '跟随会话']]);
});

test('换模型后档位留不留：新的这家有这一档才留；模型表没取到不替用户清；没选模型就没有档位可言', () => {
  assert.equal(M.modelHasLevel('fc-abc/glm-5.3', MODELS, 'high'), true);
  assert.equal(M.modelHasLevel('fc-k/k2', MODELS, 'high'), false);
  assert.equal(M.modelHasLevel('fc-k/k2', MODELS, ''), true, '没选档位无事可做');
  assert.equal(M.modelHasLevel('', MODELS, 'high'), false);
  assert.equal(M.modelHasLevel('fc-k/k2', null, 'high'), true, '模型表没取到：没法判断，不清');
});

// ====================================================================== 管理页组件（渲染成 HTML 串）

const TAGS = ['div', 'span', 'button', 'label', 'select', 'option', 'input', 'textarea', 'b', 'svg', 'circle', 'path'];
const ATTRS = ['class', 'type', 'title', 'aria-hidden', 'value', 'checked', 'disabled', 'placeholder', 'maxlength', 'rows', 'style',
  'width', 'height', 'viewbox', 'fill', 'stroke', 'stroke-width', 'stroke-linecap', 'stroke-linejoin', 'cx', 'cy', 'r', 'd',
  'data-hg-adf', 'data-hg-adf-list', 'data-hg-adf-form', 'data-hg-adf-add', 'data-hg-adf-warn',
  'data-hg-adf-builtin', 'data-hg-adf-bmodel', 'data-hg-adf-bedit', 'data-hg-adf-bmodel-sel', 'data-hg-adf-bthink-sel', 'data-hg-adf-beditbox',
  'data-hg-adf-custom', 'data-hg-adf-del', 'data-hg-adf-toggle', 'data-hg-adf-submit', 'data-hg-adf-edit',
  'data-hg-adf-scope', 'data-hg-adf-name', 'data-hg-adf-color', 'data-hg-adf-model', 'data-hg-adf-think', 'data-hg-adf-desc', 'data-hg-adf-tools', 'data-hg-adf-inject', 'data-hg-adf-prompt'];

test('管理页的样子：内置两行带「内置」徽标与模型显示（跟随会话 / 手设带档位）；自定义行带作用域、启停钮与删除；后端来的字当文本画', async () => {
  const html = draw(VIEW);
  const c = check(html, TAGS, ATTRS);
  assert.deepEqual(c, [], '只有自己拼的标签与属性：' + c.join());
  assert.ok(html.includes('<span class="hg-adf-badge" title="基座自带的子代理，不能删">内置</span>'), '内置徽标');
  assert.ok(html.includes('general-purpose'), '内置名照后端原文');
  assert.ok(html.includes('跟随会话'), '没手设的内置显示「跟随会话」');
  assert.ok(html.includes('glm-5.3（高）'), '手设的显示模型与档位（内部 providerId 不露）');
  assert.ok(!html.includes('fc-abc/'), '模型显示剥掉内部供应方标识 fc-<方案标签>/');
  assert.ok(html.includes('全局'), '作用域徽标（全局）');
  assert.ok(html.includes('项目'), '作用域徽标（项目）');
  assert.ok(html.includes('已启用') && html.includes('已停用'), '启停钮按状态画');
  assert.ok(html.includes('确认删除？') === false, '删除钮没有先确认态');
  assert.ok(html.includes('新增子代理'), '新增入口');
  assert.ok(html.includes('审代码的'), '描述当文本画');
  assert.ok(html.includes('模型写法基座不认'), '基座不认的模型写法给警示');
  // 后端来的字带 HTML 也当文本：不进 HTML 串
  const evil = draw({ ...VIEW, defs: { ...DEFS, custom: [{ ...DEFS.custom[0], desc: EVIL }] } });
  assert.ok(!evil.includes('<img'), '描述里的 HTML 不生效');
  assert.ok(asText(evil).includes('审代码的') || evil.includes('&lt;img'), '转义了');
  // 页面上只有内置与自定义两类：没有「通用子代理模型」这一栏（用户拍板「没有所谓的通用子代理，只有内置和自定义」）
  assert.ok(html.includes('内置子代理') && html.includes('自定义子代理'), '两类的节头都在');
  assert.ok(!html.includes('通用子代理') && !html.includes('data-hg-adf-general'), '没有通用子代理模型这一栏');
  // 存量档位这个模型没有：行上照实显示存的什么（中），不藏
  assert.ok(html.includes('glm-5.4（中）'), '存量档位原样显示');
  // 对照（变异）：把那一栏插回去——上面「没有通用子代理模型这一栏」必须红
  const back = await jsxModule(mutant(AGENTDEFS_JSX, '<div className="hg-adf-list" data-hg-adf-list>',
    '<div className="hg-adf-list" data-hg-adf-list><div className="hg-adf-sec hg-adf-general" data-hg-adf-general>通用子代理模型</div>'));
  const backHtml = squish(render(createElement(back.AgentDefs, { view: VIEW, on: ON(), onClose: () => {} })));
  assert.ok(backHtml.includes('通用子代理') && backHtml.includes('data-hg-adf-general'), '插回去后判别要报');
  // 宿主里也不许再有它的接线；模型表改从 /models 取（档位下拉按它画）
  assert.ok(!HOST_SRC.includes('subagent_model') && !HOST_SRC.includes('subagentView'), '宿主不再问 /subagent_model');
  assert.ok(HOST_SRC.includes("fetch('/api/harness/models')"), '模型表从 /models 取');
  // 对照（变异）：描述拼进 HTML——判别必须报
  const leakSrc = mutant(AGENTDEFS_JSX, '<div className="hg-adf-desc" title={d.desc}>{d.desc}</div>',
    '<div className="hg-adf-desc" dangerouslySetInnerHTML={{ __html: d.desc }} />');
  const leakMod = await jsxModule(leakSrc);
  const leakHtml = squish(render(createElement(leakMod.AgentDefs, { view: { ...VIEW, defs: { ...DEFS, custom: [{ ...DEFS.custom[0], desc: EVIL }] } }, on: ON() })));
  assert.match(check(leakHtml, TAGS, ATTRS).join(), /标签 img/, '判别没报');
});

test('新增表单：九个字段都在（作用域/名称/颜色/模型/档位/描述/工具/注入勾选/系统提示词），确认与取消两颗钮；没会话时项目作用域不可选', () => {
  const html = draw({ ...VIEW, mode: 'create' });
  assert.ok(html.includes('作用域') && html.includes('名称') && html.includes('颜色'), '基本字段');
  assert.ok(html.includes('模型') && html.includes('思考档位') && html.includes('描述'), '模型与档位、描述');
  assert.ok(html.includes('可用工具') && html.includes('注入 AGENTS.md') && html.includes('系统提示词'), '工具、注入、提示词');
  assert.ok(html.includes('确认新增') && html.includes('取消'), '两颗钮');
  assert.ok(html.includes('智谱 · glm-5.3'), '模型下拉的选项来自后端（前端不拼 providerId）');
  const noSid = draw({ defs: DEFS, sid: '', mode: 'create' });
  assert.ok(noSid.includes('disabled'), '没会话：项目作用域置灰');
});

// ====================================================================== 接线（读源码钉住）

test('宿主接线：入口经 openModal 挂会话页；动作 POST /agent_defs 带动作名；刷新走同一接口；会话号带给后端', () => {
  assert.ok(HOST_SRC.includes("openModal(nodes.wrap, AgentDefs"), '模态挂在会话页');
  assert.ok(HOST_SRC.includes("fetch('/api/harness/agent_defs' + q)"), '清单走 GET');
  assert.ok(HOST_SRC.includes("method: 'POST'") && HOST_SRC.includes("action"), '动作走 POST 带动作名');
  assert.ok(HOST_SRC.includes("sid ? ('?sid=' + encodeURIComponent(sid))"), '会话号转义后带给后端');
  assert.ok(HOST_SRC.includes("mode: mode || 'list'"), '新增入口直接落到表单那一档');
  // 组件按 { view, on } 收：宿主必须把动作装进 on 对象（散装 props 时 on undefined——渲染直接抛）
  assert.ok(HOST_SRC.includes("on: {"), '宿主把动作装进 on 对象交给组件');
  assert.ok(HOST_SRC.includes("post: (action, body) => _postDef({ ...body, action, sid }),"), '动作在 on.post 里（并统一带上会话号，项目级删除才找得到目录）');
  assert.ok(AGENTDEFS_JSX.includes("export function AgentDefs({ view, on, onClose })"), '组件签名：view + on + onClose（openModal 给的）');
  assert.ok(AGENTDEFS_JSX.includes("if (typeof onClose === 'function') onClose(null)"), '关闭按钮走 onClose');
  assert.ok(AGENTDEFS_JSX.includes("created: () => { setMode('list'); setEditing(null); reload(); }"), '新增/编辑成功刷新清单走本地 reload()');
  assert.ok(!AGENTDEFS_JSX.includes("created: () => { setMode('list'); on.reload(); }"),
    'AgentDefs 的 on 上没有 reload（只有 BuiltinRow/CustomRow 的 on 有）——created 必须走本地 reload()');
  // 对照（变异）：post 不带动作名——后端按未知动作拒绝
  const bad = mutant(HOST_SRC, "post: (action, body) => _postDef({ ...body, action, sid }),", "post: (action, body) => _postDef(body),");
  assert.ok(!bad.includes("{ ...body, action, sid }"), '变异体生效');
});

test('宿主真实传参形态：{view, on:{post,refetch}, onClose} 两种模式都画得出来；散装 props（旧错位形态）必崩——行为对照', () => {
  const real = (mode) => ({ view: { ...VIEW, mode },
    on: { post: () => Promise.resolve({ ok: true }), refetch: () => Promise.resolve({ ok: true, ...DEFS }) },
    onClose: () => {} });
  for (const mode of ['list', 'create']) {
    const html = String(render(createElement(AgentDefs, real(mode))));
    assert.ok(html.includes('data-hg-adf="true"'), mode + ' 模式画出来了');
  }
  // 对照：宿主若按散装 props 传（{view, post, refetch}，没有 on）→ 组件读 on.post 抛 TypeError
  assert.throws(() => render(createElement(AgentDefs, { view: { ...VIEW, mode: 'list' },
    post: () => {}, refetch: () => {} })), /post/, '错位形态要崩（这条行为对照钉住传参契约）');
});

test('宿主真跑闭环：openAgentDefs 真的组装 props → 喂给组件渲染 → 模型表经 view.models 交下去、on.post / on.refetch 真能打到后端', async () => {
  const fns = ['_fetchDefs', '_fetchModels', '_postDef', 'openAgentDefs']
    .map((n) => cut(HOST_SRC, 'async function ' + n + '(', '\n}\n')).join('\n');
  const fx = fakeFetch();
  let captured = null;
  const api = run(fns, {
    showBanner: () => {},
    nodes: { wrap: { id: 'wrap' } },
    _HG: { sid: 's1' },
    AgentDefs,
    openModal: (host, Content, props) => { captured = { host, Content, props }; return Promise.resolve('done'); },
    fetch: fx.fetch,
  }, 'return { openAgentDefs };');
  const p = api.openAgentDefs();
  await tick();
  assert.equal(fx.queue[0].url, '/api/harness/agent_defs?sid=s1', '先取清单（带会话号）');
  assert.equal(fx.queue[1].url, '/api/harness/models', '模型表与清单一起取（档位下拉按它画），不等清单回来');
  await fx.reply(0, { ok: true, builtin: [], custom: [], model_options: [] });
  await fx.reply(1, { ok: true, groups: [{ name: '智谱', models: [{ id: 'glm-5.3', levels: ['low', 'high', 'max'] }] }] });
  await p;
  assert.equal(fx.queue.length, 2, '不再取通用子代理模型（那一栏删了）');
  assert.ok(captured && captured.Content === AgentDefs, '模态里画的正是管理页组件');
  assert.equal(captured.props.view.models.groups[0].models[0].id, 'glm-5.3', '模型表经 view.models 交给组件');
  assert.ok(!captured.props.on.subModel && !captured.props.on.saveSubModel && !captured.props.on.notice,
    '通用子代理模型的动作包没有了');
  // 宿主组装的 props 直接喂给组件：渲染得出来（宿主/组件接口闭合——传参错位的话这一译就会抛）
  const html = String(render(createElement(captured.Content, Object.assign({ onClose: () => {} }, captured.props))));
  assert.ok(html.includes('data-hg-adf="true"'), '宿主 props 喂组件渲染得出来');
  // on.post 真能打到后端（带动作名）
  const rp = captured.props.on.post('set_state', { name: 'x', enabled: false });
  await tick();
  const q = fx.queue[fx.queue.length - 1];
  assert.equal(q.url, '/api/harness/agent_defs', 'POST 同址');
  assert.equal(JSON.parse(q.body).action, 'set_state', '动作名进 payload');
  await fx.reply(fx.queue.length - 1, { ok: true });
  assert.deepEqual(await rp, { ok: true });
  // on.refetch 只再拉清单：模型表打开时取一次就够
  const rf = captured.props.on.refetch();
  await tick();
  assert.equal(fx.queue[fx.queue.length - 1].url, '/api/harness/agent_defs?sid=s1', 'refetch 再取清单');
  assert.equal(fx.queue.length, 4, 'refetch 不再取模型表');
  const i0 = fx.queue.length - 1;
  await fx.reply(i0, { ok: true, builtin: [], custom: [], model_options: [] });
  await rf;
});

test('模型表取不到（接口失败 / 网络断）：给 null，清单照常打开——档位下拉退回全集，不影响管理页', async () => {
  const fns = ['_fetchModels', '_fetchDefs', '_postDef', 'openAgentDefs']
    .map((n) => cut(HOST_SRC, 'async function ' + n + '(', '\n}\n')).join('\n');
  for (const how of ['not-ok', 'throws']) {
    const fx = fakeFetch();
    let captured = null;
    const banners = [];
    const api = run(fns, {
      showBanner: (t) => banners.push(t), nodes: { wrap: { id: 'wrap' } }, _HG: { sid: '' },
      AgentDefs, openModal: (h, C, props) => { captured = props; return Promise.resolve('done'); }, fetch: fx.fetch,
    }, 'return { openAgentDefs };');
    const p = api.openAgentDefs();
    await tick();
    const mi = fx.queue.findIndex((x) => x.url === '/api/harness/models');
    const di = fx.queue.findIndex((x) => x.url === '/api/harness/agent_defs');
    if (how === 'not-ok') await fx.reply(mi, { ok: false, err: '没有方案' }); else await fx.fail(mi, new Error('断网'));
    await fx.reply(di, { ok: true, builtin: [], custom: [], model_options: [] });
    await p;
    assert.equal(captured.view.models, null, how + '：模型表给 null');
    assert.deepEqual(banners, [], how + '：不弹错（清单读到了就照常打开）');
  }
});

test('内置覆盖写进 agents-state：set_builtin 带模型与档位；停用写 disabledAgentIds（基座口径的 ID）；删除先确认；内置拒删在后端钉', () => {
  assert.ok(AGENTDEFS_JSX.includes("'set_builtin'"), '内置保存的动作名');
  assert.ok(AGENTDEFS_JSX.includes("{ name: b.name, model,") && AGENTDEFS_JSX.includes(
    "thought: model && modelHasLevel(model, models, thought) ? (thought || '') : '' }"),
    '保存带模型与档位（模型清空、或档位是这个模型没有的，都不带旧值）');
  assert.ok(AGENTDEFS_JSX.includes("'set_state'") && AGENTDEFS_JSX.includes("enabled: !!d.disabled"),
    '启停的动作与开关：发的是点了之后的状态（已停用的行点一下发启用）');
  assert.ok(AGENTDEFS_JSX.includes("if (!confirming) { setConfirming(true); return; }"), '删除两段确认');
  assert.ok(AGENTDEFS_JSX.includes("{ name: d.name, file: d.file, scope: d.scope }"), '删除按文件名认（真名与文件名不同也能删）');
  assert.ok(AGENTDEFS_JSX.includes("data-hg-adf-bthink-sel={b.name} disabled={!model}\n                onChange={(e) => setThought(e.target.value)}"),
    '思考档位下拉挂了 onChange（受控组件没它档位改不了，选了又弹回）');
  assert.ok(AGENTDEFS_JSX.includes("b.model ? (b.provider ? b.provider + '/' + b.model : b.model) : ''"),
    '内置行回填拼成「供应方标识/模型名」完整写法（裸模型名匹配不上下拉、原样保存会被后端拒）');
  assert.ok(AGENTDEFS_JSX.includes("d.scope === 'user' ?"), '启停钮只在用户级定义上（项目级基座不停用）');
});

// ====================================================================== 组件里的按钮真点（手写分发器）
//
// 静态渲染只画初始态：回调里的错（传参错位、undefined 上取属性）要到点了才抛——子代理设置管理页的
// 启停 / 「确认删除」失效那回（用户实锤「点击确认删除无效」「点击改变状态无法改变」，日志里是
// TypeError: Cannot read properties of undefined (reading 'post')），渲染这一译什么都不报。

const mountPage = (rig, over, view, Component) => rig.mount(Component || AgentDefs, {
  view: Object.assign({ defs: DEFS, sid: 's1', mode: 'list', models: MODELS }, view || {}),
  on: ON(over), onClose: () => {} });
const options = (sel, page) => sel.props.children.map((o) => [o.props.value, page.text(o)]);
const buttonOf = (page, label) => page.all((n) => n.node === 'button' && page.text(n) === label)[0];

test('自定义行的按钮真点：启停发 set_state、删除两段确认后按文件名发 delete、失败把错落在告警条上、修改进编辑态', async (t) => {
  const rig = await reactRig(); t.after(() => rig.dispose());
  const calls = [];
  let fail = false, refetches = 0;
  const page = mountPage(rig, {
    post: (action, body) => { calls.push([action, body]); return Promise.resolve(fail ? { ok: false, err: '后端拒绝了' } : { ok: true }); },
    refetch: () => { refetches++; return Promise.resolve({ ok: true, ...DEFS }); },
  });
  // 启停：发的是点了之后的状态——已启用的行点一下是停用；成功后重拉清单。项目级定义没有启停钮
  assert.equal(page.all((n) => n.props['data-hg-adf-toggle'] === 'proj-x').length, 0, '项目级定义不画启停钮');
  await page.fire(() => page.click(page.one('data-hg-adf-toggle', 'code-reviewer')));
  assert.deepEqual(calls, [['set_state', { name: 'code-reviewer', enabled: false }]], '已启用的行：发停用');
  assert.equal(refetches, 1, '成功后重拉清单');
  // 删除：第一下只换确认态，不发请求；第二下才按文件名删
  await page.fire(() => page.click(page.one('data-hg-adf-del', 'code-reviewer')));
  assert.equal(calls.length, 1, '第一下不发请求');
  assert.equal(page.text(page.one('data-hg-adf-del', 'code-reviewer')), '确认删除？');
  await page.fire(() => page.click(page.one('data-hg-adf-del', 'code-reviewer')));
  assert.deepEqual(calls[1], ['delete', { name: 'code-reviewer', file: 'code-reviewer.md', scope: 'user' }], '按文件名删');
  assert.equal(refetches, 2);
  // 失败：不重拉，错落在告警条上
  fail = true;
  await page.fire(() => page.click(page.one('data-hg-adf-toggle', '停用的')));
  assert.deepEqual(calls[2], ['set_state', { name: '停用的', enabled: true }], '已停用的那行：发启用（发反了两头都点不动）');
  assert.equal(refetches, 2, '失败不重拉');
  assert.ok(page.all((n) => n.props['data-hg-adf-warn'] === true).some((w) => page.text(w) === '后端拒绝了'), '错落在告警条上');
  fail = false;
  // 修改：进编辑态，名字带进标题与表单
  await page.fire(() => page.click(page.one('data-hg-adf-edit', 'proj-x')));
  assert.equal(page.all((n) => n.props['data-hg-adf-form'] === true).length, 1, '表单画出来了');
  assert.ok(page.words().includes('修改子代理 · proj-x'), '标题是修改');
  assert.equal(page.one('data-hg-adf-name', true).props.value, 'proj-x', '名字带进表单');
  // 对照（变异）：动作包再从 onEdit 身上取一层——点了就抛在回调里，请求一个都没发（出事那回的形态）
  const Bad = await jsxModule(mutant(AGENTDEFS_JSX, 'const { post, fail, reload } = onEdit;', 'const { post, fail, reload } = onEdit.on || {};'));
  const bad = mountPage(rig, { post: (a, b) => { calls.push([a, b]); return Promise.resolve({ ok: true }); } }, {}, Bad.AgentDefs);
  const before = calls.length;
  await assert.rejects(bad.one('data-hg-adf-toggle', 'code-reviewer').props.onClick(), /post is not a function|reading 'post'/, '入参错位：点了就抛');
  assert.equal(calls.length, before, '请求没发出去');
  // 对照（变异）：开关写反（发的是当前状态）——已启用的行点了发的还是启用，两头都点不动
  const Flip = await jsxModule(mutant(AGENTDEFS_JSX, 'enabled: !!d.disabled', 'enabled: !d.disabled'));
  const flip = mountPage(rig, { post: (a, b) => { calls.push([a, b]); return Promise.resolve({ ok: true }); } }, {}, Flip.AgentDefs);
  await flip.fire(() => flip.click(flip.one('data-hg-adf-toggle', 'code-reviewer')));
  assert.deepEqual(calls[calls.length - 1], ['set_state', { name: 'code-reviewer', enabled: true }], '写反时已启用的行发的还是启用');
});

test('内置行的档位下拉只画这个模型真有的档位：没有两个「最高」；换到没有这一档的模型档位清空；选回「跟随会话」档位也清；保存带模型与档位', async (t) => {
  const rig = await reactRig(); t.after(() => rig.dispose());
  const calls = [];
  let reloads = 0;
  const page = mountPage(rig, {
    post: (action, body) => { calls.push([action, body]); return Promise.resolve({ ok: true }); },
    refetch: () => { reloads++; return Promise.resolve({ ok: true, ...DEFS }); },
  });
  // Explore 存的是 glm-5.3 + high：点「设置」展开
  assert.equal(page.all((n) => n.props['data-hg-adf-beditbox'] === 'Explore').length, 0, '没点之前是收着的');
  await page.fire(() => page.click(page.one('data-hg-adf-bedit', 'Explore')));
  assert.equal(page.one('data-hg-adf-bmodel-sel', 'Explore').props.value, 'fc-abc/glm-5.3',
    '回填的是完整写法（清单里裸模型名与 provider 分开带）：下拉匹配得上，原样保存不会被后端拒');
  const sel = () => page.one('data-hg-adf-bthink-sel', 'Explore');
  assert.deepEqual(options(sel(), page), [['', '默认'], ['low', '低'], ['high', '高'], ['max', '最高']], '只画 glm-5.3 真有的档位');
  assert.equal(sel().props.value, 'high', '已存的档位是选中的');
  // 换到 k2（只有关 / 开）：high 它没有，档位清空
  await page.fire(() => page.change(page.one('data-hg-adf-bmodel-sel', 'Explore'), 'fc-k/k2'));
  assert.equal(sel().props.value, '', '换到没有这一档的模型：档位清空');
  assert.deepEqual(options(sel(), page), [['', '默认'], ['disabled', '关'], ['enabled', '开']]);
  // 选「开」，再选回「跟随会话」：档位跟着清，下拉禁用，只剩一项
  await page.fire(() => page.change(sel(), 'enabled'));
  await page.fire(() => page.change(page.one('data-hg-adf-bmodel-sel', 'Explore'), ''));
  assert.equal(sel().props.value, '');
  assert.equal(sel().props.disabled, true);
  assert.deepEqual(options(sel(), page), [['', '跟随会话']]);
  // 重新选 glm-5.3、点「最高」、保存：发的是它真有的那一档的原值（max），成功后收起并重拉
  await page.fire(() => page.change(page.one('data-hg-adf-bmodel-sel', 'Explore'), 'fc-abc/glm-5.3'));
  await page.fire(() => page.change(sel(), 'max'));
  await page.fire(() => page.click(buttonOf(page, '保存')));
  assert.deepEqual(calls, [['set_builtin', { name: 'Explore', model: 'fc-abc/glm-5.3', thought: 'max' }]]);
  assert.equal(reloads, 1, '成功后重拉清单');
  assert.equal(page.all((n) => n.props['data-hg-adf-beditbox'] === 'Explore').length, 0, '保存成功后收起');
  // 对照（变异）：下拉退回全集铺开——两个「最高」又回来了
  const Bad = await jsxModule(mutant(AGENTDEFS_JSX, '{agentThinkOptions(model, models, thought).map',
    '{Object.keys(THINKS).map((k) => [k, THINKS[k]]).map'));
  const bad = mountPage(rig, {}, {}, Bad.AgentDefs);
  await bad.fire(() => bad.click(bad.one('data-hg-adf-bedit', 'Explore')));
  assert.equal(options(bad.one('data-hg-adf-bthink-sel', 'Explore'), bad).filter(([, l]) => l === '最高').length, 2,
    '全集铺开：两个「最高」');
});

test('新增 / 编辑表单：选了模型档位才可选、只画它真有的档位；换模型清掉它没有的档位；编辑存量档位不在列表的项，那一项在且选中', async (t) => {
  const rig = await reactRig(); t.after(() => rig.dispose());
  const page = mountPage(rig, {}, { mode: 'create' });
  const thinkOf = (p) => p.one('data-hg-adf-think', true);
  assert.equal(thinkOf(page).props.disabled, true, '没选模型：档位不可选');
  assert.deepEqual(options(thinkOf(page), page), [['', '跟随会话']]);
  await page.fire(() => page.change(page.one('data-hg-adf-model', true), 'fc-abc/glm-5.3'));
  assert.deepEqual(options(thinkOf(page), page), [['', '默认'], ['low', '低'], ['high', '高'], ['max', '最高']]);
  await page.fire(() => page.change(thinkOf(page), 'max'));
  assert.equal(thinkOf(page).props.value, 'max');
  await page.fire(() => page.change(page.one('data-hg-adf-model', true), 'fc-k/k2'));
  assert.equal(thinkOf(page).props.value, '', '换到没有 max 的模型：档位清空');
  await page.fire(() => page.change(page.one('data-hg-adf-model', true), ''));
  assert.equal(thinkOf(page).props.disabled, true, '选回「不指定」：档位不可选');
  // 编辑 old-level（glm-5.4 + medium，全集下拉那会儿选的）：那一项在、且是选中的
  const edit = mountPage(rig, {}, { mode: 'create', edit: DEFS.custom[3] });
  assert.equal(thinkOf(edit).props.value, 'medium', '存的是什么就选什么，不掉回第一项');
  assert.ok(options(thinkOf(edit), edit).some(([v, l]) => v === 'medium' && l === '中（此模型没有这一档）'), '标明这个模型没有这一档');
});

test('存量脏档位（这个模型没有的）不动它直接保存：不带旧值存下去——内置行与表单同理；表外写法的定义进编辑按「不指定」回填并说清保存后变成什么', async (t) => {
  const rig = await reactRig(); t.after(() => rig.dispose());
  const calls = [];
  const post = (action, body) => { calls.push([action, body]); return Promise.resolve({ ok: true }); };
  // 内置行：Explore 存的是 glm-5.4 + medium（全集下拉那会儿选的；这个模型没有 medium）
  const dirty = { ...DEFS, builtin: [DEFS.builtin[0],
    { name: 'Explore', model: 'glm-5.4', provider: 'fc-z', thought: 'medium', follow: false }] };
  const page = mountPage(rig, { post }, { defs: dirty });
  await page.fire(() => page.click(page.one('data-hg-adf-bedit', 'Explore')));
  const sel = () => page.one('data-hg-adf-bthink-sel', 'Explore');
  assert.equal(sel().props.value, 'medium', '存的是什么就选什么');
  assert.ok(options(sel(), page).some(([v, l]) => v === 'medium' && l === '中（此模型没有这一档）'), '下拉里标了');
  await page.fire(() => page.click(buttonOf(page, '保存')));
  assert.deepEqual(calls, [['set_builtin', { name: 'Explore', model: 'fc-z/glm-5.4', thought: '' }]],
    '不改档位直接保存：脏档位不带下去，存成模型的默认档');
  // 表单：old-level（glm-5.4 + medium）直接点保存修改
  const edit = mountPage(rig, { post }, { mode: 'create', edit: DEFS.custom[3] });
  await edit.fire(() => edit.click(edit.one('data-hg-adf-submit', true)));
  assert.equal(calls.length, 2, '保存修改只发一次 update（成功后是重拉清单，不是再发一次）');
  assert.equal(calls[1][0], 'update');
  assert.deepEqual([calls[1][1].file, calls[1][1].model, calls[1][1].thought], ['old-level.md', 'fc-z/glm-5.4', ''], '表单同理');
  // 对照（变异）：保存时去掉「这个模型有没有这一档」的判断——脏值原样再写一遍
  const Bad = await jsxModule(mutant(AGENTDEFS_JSX,
    "thought: model && modelHasLevel(model, models, thought) ? (thought || '') : '' }", "thought: model ? (thought || '') : '' }"));
  const bad = mountPage(rig, { post }, { defs: dirty }, Bad.AgentDefs);
  await bad.fire(() => bad.click(bad.one('data-hg-adf-bedit', 'Explore')));
  await bad.fire(() => bad.click(buttonOf(bad, '保存')));
  assert.equal(calls[calls.length - 1][1].thought, 'medium', '没有这道判断：脏档位原样再写一遍');
  // 表外写法（proj-x：模型是裸名、基座不认）：进编辑按「不指定」回填、档位空且不可选，表单顶上说清保存后变成什么
  const form = mountPage(rig, {}, { mode: 'create', edit: DEFS.custom[1] });
  assert.equal(form.one('data-hg-adf-model', true).props.value, '', '表外写法不回填进受控下拉（回了也匹配不上）');
  assert.equal(form.one('data-hg-adf-think', true).props.value, '');
  assert.equal(form.one('data-hg-adf-think', true).props.disabled, true, '没选模型：档位不可选');
  const note = form.all((n) => n.props['data-hg-adf-voidnote'] === true);
  assert.equal(note.length, 1, '表单里有提示');
  assert.ok(form.text(note[0]).includes('glm-5.3') && form.text(note[0]).includes('跟随会话'), '说清现在是什么、保存后变成什么');
});

test('主区详情（焦点视图）接线：打开前先关右窗格的同一个代理（连接预算）；主会话流隐藏不关接线；导轨刻度记下再还原；v4Close 清焦点', () => {
  assert.ok(V4MAIN.includes("try { _subDropAgent(agentKey); } catch (e) {}"), '右分屏里它的 tab 整个摘掉（只关 store 会留下点开是空白的死 tab）');
  assert.ok(V4MAIN.includes("try { v4SubClose(agentKey); } catch (e) {}"), '同一代理两份连接会把同域连接预算吃穿');
  assert.ok(V4MAIN.includes("flow.style.display = 'none';") && V4MAIN.includes("fsub.style.display = '';"), '消息区换成焦点容器');
  assert.ok(!V4MAIN.includes('railShow'), '导轨显隐归 Rail 按 focusSub 自己算（不再手管 class）');
  assert.ok(RAIL.includes("const focusSub = useUi(_UI, 'focusSub');") && RAIL.includes("el.classList.toggle('show', !focusSub && count >= RAIL_MIN_TICKS);"),
    'Rail 自己看焦点状态：焦点下不画主会话刻度，切回来按当刻刻度数算');
  assert.ok(V4MAIN.includes('_UI.set({ focusSub:'), '焦点状态进界面状态仓库（骨架与输入卡按它画）');
  assert.ok(V4MAIN.includes('_subNotesHand(agentKey, render'), '派发时主代理给它的话也交给焦点视图');
  assert.ok(V4MAIN.includes('v4FocusReset();                 // 焦点视图先收'), 'v4Close 清焦点');
  assert.ok(V4MAIN.includes('setFocusBus({ open: v4FocusSub, main: v4FocusMain, list: v4FocusList });'), '焦点入口经 focusbus 转发登记（消费方直连 v4main 会进文件级环、拖重依赖链）');
  assert.ok(V4MAIN.includes("new V4Store(sid, 'sub:' + agentKey)"), '焦点视图订阅子代理投影（与右窗格同一个 topic，后端只认 main / sub:）');
  assert.ok(V4MAIN.includes("store.connect();\n    _cur.focus = {"), '焦点视图建完就连接（不 connect 会停在 idle）');
});

test('骨架与输入卡：焦点模式主会话流就地隐藏、flow-sub 顶替；输入框禁用；发送入口再拦一道；面包屑「主会话 › 子代理 ▾」', () => {
  assert.ok(FRAME.includes("style={focusSub ? { display: 'none' } : undefined}"), '主会话流隐藏');
  assert.ok(FRAME.includes("style={focusSub ? undefined : { display: 'none' }}"), 'flow-sub 顶替');
  assert.ok(FRAME.includes('disabled={!!focusSub}'), '输入框禁用');
  assert.ok(FRAME.includes('on.node(\'flowSub\', el)'), 'flow-sub 的节点交给宿主');
  assert.ok(CHATCTL.includes('if (_UI.get().focusSub) return;'), '发送入口拦（键盘队列等入口仍可能摸到）');
  assert.ok(TOPBAR.includes('onClick={() => { setMenu(false); focusMain(); }}'), '点「主会话」回去（经 focusbus 转发）');
  assert.ok(TOPBAR.includes('focusOpen(a.key, { type: a.type, desc: a.desc, tid: a.tid })'), '下拉点一项切到另一个子代理（经 focusbus 转发）');
  assert.ok(TOPBAR.includes('主会话'), '面包屑文字');
});

test('面包屑下拉的关法：点到包裹层外面 / Esc / 选一项——**不靠鼠标移出关**（菜单比小箭头宽得多、向右溢出包裹层，顺着菜单往右走就算「移出」，菜单闪一下就没；用户实锤「鼠标离开这个范围弹窗就没有了」）', () => {
  const css = flat('style/harness.css');
  // 菜单顶贴包裹层的底、画在包裹层里面（点外面的判定按包裹层算，菜单在里面才不会被当成「外面」）
  const menu = cut(css, '.hg-crumb-menu {', 'z-index: 40;');
  assert.match(menu, /top: 100%;/, '菜单顶贴这一层的底');
  const open = cut(TOPBAR, '<span className="hg-crumb-wrap"', '</span>\n    </>');
  assert.ok(open.includes('<div className="hg-crumb-menu" data-hg-crumb-menu>'), '菜单画在包着的层里面');
  // 关法：文档级按下、落点不在包裹层里才关；Esc 关；两个监听随菜单关闭摘掉；焦点切走时把菜单关掉（状态留到
  // 下次进详情会自己弹出来）。查法抽成函数：原文必须没有问题，变异体必须各报出自己那一条（源码钉，行为另测）
  const problems = (src) => [
    src.includes('onMouseLeave') ? '靠鼠标移出关' : '',
    src.includes("document.addEventListener('mousedown', onDown)") ? '' : '没有点外面关',
    src.includes('if (wrapRef.current && !wrapRef.current.contains(e.target)) setMenu(false);') ? '' : '点外面不判落点',
    src.includes("document.addEventListener('keydown', onKey)") ? '' : '没有 Esc 关',
    src.includes("document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey);") ? '' : '监听不摘',
    src.includes('useEffect(() => { if (!focus) setMenu(false); }, [focus]);') ? '' : '焦点没了菜单不关',
  ].filter(Boolean);
  assert.deepEqual(problems(TOPBAR), [], '原文的关法齐全、不靠鼠标移出');
  // 对照（变异）：回到鼠标移出关的写法 / 外面按下不判落点 / 监听不摘——查法各报出那一条
  assert.deepEqual(problems(mutant(TOPBAR, '<span className="hg-crumb-wrap" ref={wrapRef}>',
    '<span className="hg-crumb-wrap" ref={wrapRef} onMouseLeave={() => setMenu(false)}>')), ['靠鼠标移出关']);
  assert.deepEqual(problems(mutant(TOPBAR, 'if (wrapRef.current && !wrapRef.current.contains(e.target)) setMenu(false);',
    'setMenu(false);')), ['点外面不判落点'], '变异体：点哪里都关');
  assert.deepEqual(problems(mutant(TOPBAR,
    "document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey);", '')),
  ['监听不摘'], '变异体：监听留着');
});

test('@ 提及接线：候选来自管理页名单的缓存；选中的子代理插名字本身（发出去是纯文本）；高亮各归各的表', () => {
  assert.ok(INPUTFX.includes("fetch('/api/harness/agent_defs' + q)"), '名单走管理页接口（带 sid，项目级定义也提得到）');
  assert.ok(INPUTFX.includes('_MENTION_AGENT_TTL'), '一分钟一取（管理页改完下一分钟内跟着变）');
  assert.ok(INPUTFX.includes('const token = f.agent ? f.name : f.path;'), '子代理插名字本身');
  assert.ok(INPUTFX.includes('_HG_MENTION_AGENTS.includes(f.name)'), '高亮表只认子代理名');
  assert.ok(INPUTFX.includes('files: _HG_MENTION_FILES.slice(), agents: _HG_MENTION_AGENTS.slice()'), '两个表都交给衬底');
});

test('焦点视图的滚动容器与主会话流共用同一份规则：内容列的左右留白两边一致（用户实锤「子代理界面明显左右留白不一样」）', () => {
  // 布局由渲染引擎算，这里量不了；钉的是「两边共用同一份规则」——主会话流改这份，焦点视图自动跟上。
  // 各写各的会对不齐：焦点槽自己带内边距、交叉轴靠左时，里面的内容列贴着左边放、右边空出一大片
  const flow = flat('style/flow.css');
  const HEAD = 'html:root .hg-flow,\nhtml:root .hg-flow-sub {';
  const block = cut(flow, HEAD, '\n}\n');
  assert.match(block, /align-items: stretch/, '交叉轴拉伸：内容列靠它撑满再居中');
  assert.match(block, /padding: 0/, '内边距归内容列自己管');
  assert.match(block, /gap: 0/, '容器不另加间距');
  assert.match(block, /scrollbar-gutter: stable/, '竖条常驻占位：列宽不随内容长短跳');
  assert.match(block, /overflow-x: clip/, '横轴裁剪：宽内容不许把容器横向滚出去');
  // harness.css 那份只许留这份没写的几项——容器级的内边距 / 对齐 / 间距写在那里会被这份盖掉，看着像其实不生效
  const own = cut(flat('style/harness.css'), '.hg-flow-sub { overflow-y: auto;', 'max-width: 100%; }');
  for (const dead of [/padding/, /align-items/, /gap/, /overflow-x/]) {
    assert.ok(!dead.test(own), 'harness.css 的 .hg-flow-sub 不该写 ' + dead + '（归 flow.css 那份管）');
  }
  // 对照（变异）：把焦点槽从并列的选择器里拿掉——这块就不再管它，上面那条钉要红
  const gone = mutant(flow, HEAD, 'html:root .hg-flow {');
  assert.throws(() => cut(gone, HEAD, '\n}\n'), '拿掉焦点槽后这条钉要红');
});
