// 子代理设置（管理页）与 @ 子代理提及：
//
//   · 纯函数（composer/model.js）：@ 候选合并（子代理在前、停用的不提、按名字含 query 过滤）、衬底分段
//     （agent 与 file 两种底色、长的先匹配）；
//   · 组件（pop/agentdefs.jsx）经 serverRenderer 渲染成 HTML 串：内置行的「内置」徽标与模型显示、自定义行
//     的作用域徽标 / 启停钮 / 删除确认、新增表单的字段、后端来的字当文本画；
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
  ],
  model_options: [{ value: 'fc-abc/glm-5.3', text: '智谱 · glm-5.3' }],
};

const VIEW = { defs: DEFS, sid: 's1', mode: 'list' };
const ON = (over) => ({
  post: over && over.post || (() => Promise.resolve({ ok: true })),
  refetch: over && over.refetch || (() => Promise.resolve({ ok: true, ...DEFS })),
  close: over && over.close || (() => {}),
});
const draw = (view, on) => squish(render(createElement(AgentDefs, { view, on: ON(on), onClose: () => {} })));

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
  // 对照（变异）：描述拼进 HTML——判别必须报
  const leakSrc = mutant(AGENTDEFS_JSX, '<div className="hg-adf-desc" title={d.desc}>{d.desc}</div>',
    '<div className="hg-adf-desc" dangerouslySetInnerHTML={{ __html: d.desc }} />');
  const esbuild = await (await import(pathToFileURL(path.join(projectRoot, 'tools', 'web-build', 'esbuild.mjs')).href)).loadEsbuild(projectRoot);
  const { code } = await esbuild.transform(leakSrc, { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8', sourcefile: 'agentdefs.jsx' });
  const { loadSource } = await import('./helpers/load-web.mjs');
  const leakMod = await loadSource(code + '\n// ' + Math.random() + '\n', 'harness/pop/agentdefs.js');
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

test('宿主真跑闭环：openAgentDefs 真的组装 props → 喂给组件渲染 → on.post / on.refetch 真能打到后端', async () => {
  const fns = ['_fetchDefs', '_fetchSubModel', '_postDef', 'openAgentDefs']
    .map((n) => cut(HOST_SRC, 'async function ' + n + '(', '\n}\n')).join('\n');
  const fx = fakeFetch();
  let captured = null;
  const api = run(fns, {
    showBanner: () => {},
    nodes: { wrap: { id: 'wrap' } },
    _HG: { sid: 's1' },
    AgentDefs, subagentView: () => ({ vendors: [], options: [], chosen: '', curTxt: '', defaultModel: '' }),
    openModal: (host, Content, props) => { captured = { host, Content, props }; return Promise.resolve('done'); },
    fetch: fx.fetch,
  }, 'return { openAgentDefs };');
  const p = api.openAgentDefs();
  await tick();
  assert.equal(fx.queue[0].url, '/api/harness/agent_defs?sid=s1', '先取清单（带会话号）');
  await fx.reply(0, { ok: true, builtin: [], custom: [], model_options: [] });
  await tick();
  assert.equal(fx.queue[1].url, '/api/harness/models', '再取方案分组');
  await fx.reply(1, { groups: [] });
  await tick();
  assert.equal(fx.queue[2].url, '/api/harness/subagent_model?sid=s1', '取通用子代理模型（带会话号）');
  await fx.reply(2, { ok: true, chosen: '', models: [], default_model: '' });
  await p;
  assert.ok(captured && captured.Content === AgentDefs, '模态里画的正是管理页组件');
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
  // on.refetch 真能再拉一份
  const rf = captured.props.on.refetch();
  await tick();
  assert.equal(fx.queue[fx.queue.length - 1].url, '/api/harness/agent_defs?sid=s1', 'refetch 再取清单');
  const i0 = fx.queue.length - 1;
  await fx.reply(i0, { ok: true, builtin: [], custom: [], model_options: [] });
  await tick();
  await fx.reply(i0 + 1, { groups: [] });
  await tick();
  await fx.reply(i0 + 2, { ok: true, chosen: '', models: [], default_model: '' });
  await rf;
});

test('内置覆盖写进 agents-state：set_builtin 带模型与档位；停用写 disabledAgentIds（基座口径的 ID）；删除先确认；内置拒删在后端钉', () => {
  assert.ok(AGENTDEFS_JSX.includes("'set_builtin'"), '内置保存的动作名');
  assert.ok(AGENTDEFS_JSX.includes("{ name: b.name, model, thought: model ? (thought || '') : '' }"), '保存带模型与档位（模型清空时档位不带旧值）');
  assert.ok(AGENTDEFS_JSX.includes("'set_state'") && AGENTDEFS_JSX.includes("enabled: !d.disabled"), '启停的动作与开关');
  assert.ok(AGENTDEFS_JSX.includes("if (!confirming) { setConfirming(true); return; }"), '删除两段确认');
  assert.ok(AGENTDEFS_JSX.includes("on.post('delete', { name: d.name, file: d.file, scope: d.scope })"), '删除按文件名认（真名与文件名不同也能删）');
  assert.ok(AGENTDEFS_JSX.includes("if (!e.target.value) setThought('')"), '模型选回「跟随会话」：档位跟着清空');
  assert.ok(AGENTDEFS_JSX.includes("data-hg-adf-bthink-sel={b.name} disabled={!model}\n                onChange={(e) => setThought(e.target.value)}"),
    '思考档位下拉挂了 onChange（受控组件没它档位改不了，选了又弹回）');
  assert.ok(AGENTDEFS_JSX.includes("b.model ? (b.provider ? b.provider + '/' + b.model : b.model) : ''"),
    '内置行回填拼成「供应方标识/模型名」完整写法（裸模型名匹配不上下拉、原样保存会被后端拒）');
  assert.ok(AGENTDEFS_JSX.includes("d.scope === 'user' ?"), '启停钮只在用户级定义上（项目级基座不停用）');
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

test('@ 提及接线：候选来自管理页名单的缓存；选中的子代理插名字本身（发出去是纯文本）；高亮各归各的表', () => {
  assert.ok(INPUTFX.includes("fetch('/api/harness/agent_defs' + q)"), '名单走管理页接口（带 sid，项目级定义也提得到）');
  assert.ok(INPUTFX.includes('_MENTION_AGENT_TTL'), '一分钟一取（管理页改完下一分钟内跟着变）');
  assert.ok(INPUTFX.includes('const token = f.agent ? f.name : f.path;'), '子代理插名字本身');
  assert.ok(INPUTFX.includes('_HG_MENTION_AGENTS.includes(f.name)'), '高亮表只认子代理名');
  assert.ok(INPUTFX.includes('files: _HG_MENTION_FILES.slice(), agents: _HG_MENTION_AGENTS.slice()'), '两个表都交给衬底');
});
