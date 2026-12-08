// 模型名与方案名的配对（2026-12-08，用户实锤「已经指定了模型却不让用」）与子代理段头
// 带模型名（用户实锤「没显示子代理名」）。
//
// 做法同 subagent-panel.test.mjs：从真实的源码里切出函数放进 vm 上下文真的执行，每条带
// 变异对照（把源码改回另一种写法，断言必须红）；接线读源码钉住。只依赖 Node 内置模块，
// 不写盘。
//
// 钉的是：
//   · 新建会话时带哪个方案（chatctl._hgConnForModel）——与后端 routes._pick_model 同一条
//     规则：同名模型好几家都有时默认方案优先。前端定建会话时带不带方案名，后端定收不收；
//     两边不一致时用户会被后端的「请选具体是哪一家」挡住（后端一半在
//     tests/test_pick_model.py）
//   · 新建会话保留上次选的方案（sessions.js，与模型 chip 成对留、成对清）
//   · 子代理段头的模型名取哪一份（base._hgAgentModelFor / _agentTitle）——通用子代理
//     （没有定义文件的那一类）的模型经会话 env 下发，不在定义文件映射里，是单独一份；
//     后端一半在 tests/test_subagent_model_panel.py（/agent_models 的 generic）
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const CHAT = read('web/js/harness/chatctl.js');
const SESS = read('web/js/harness/sessions.js');
const BASE = read('web/js/harness/base.js');
const PANEL = read('web/js/harness/panel.js');
const TOOLS = read('web/js/harness/tools.js');

function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}

/** 把函数源码放进只带 _HG 的上下文里执行，返回这个函数。 */
function loadWith(src, name, hg) {
  const ctx = { _HG: hg };
  vm.runInNewContext(src + '\nthis.f = ' + name + ';', ctx);
  return ctx.f;
}

const CONN = cutFn(CHAT, 'function _hgConnForModel(m)');
const MODEL_FOR = cutFn(BASE, 'function _hgAgentModelFor(type)');
const TITLE = cutFn(BASE, 'function _agentTitle(i)');

// 三家都有 Same；默认方案是乙（active）
const GROUPS = [
  { name: '甲', active: false, models: [{ id: 'Same' }, { id: 'Only-A' }] },
  { name: '乙', active: true, models: [{ id: 'Same' }, { id: 'Only-B' }] },
  { name: '丙', active: false, models: [{ id: 'Same' }, { id: 'Only-C' }] },
];
const connFor = (m, vendor, models = { groups: GROUPS }) =>
  loadWith(CONN, '_hgConnForModel', { model: m, vendor, models })(m);

test('建会话带哪个方案：当前方案有它 > 默认方案 > 头一家有它的；表里没有这个名字就不带', () => {
  assert.equal(connFor('Same', '丙'), '丙', '当前方案有它');
  assert.equal(connFor('Only-B', '丙'), '乙', '当前方案没有、默认方案有：默认方案（与后端同一条规则）');
  assert.equal(connFor('Only-C', '甲'), '丙', '只有一家有它：那一家');
  assert.equal(connFor('No-Such-Model', '丙'), '', '表里没有这个名字：不带方案，后端按老路子走');
  assert.equal(connFor('', '丙'), '丙', '没选模型：带当前方案');
  assert.equal(connFor('Same', ''), '乙', '没选方案：默认方案');
  assert.equal(connFor('Same', '已经删掉的方案'), '乙', '记着的方案已不在表里：默认方案');
  assert.equal(connFor('Same', '丙', null), '丙', '模型表还没拉到：带当前方案');
});

test('建会话带哪个方案：对照（变异）——不落到默认方案 / 表里没有也带方案，对应断言必须红', () => {
  const a = CONN.replace(
    /const act = owners\.find\(g => g\.active\);\s*return \(act && act\.name\) \|\| owners\[0\]\.name;/,
    "return '';");
  assert.notEqual(a, CONN, '变异一没有命中');
  const ga = (m, v) => loadWith(a, '_hgConnForModel', { model: m, vendor: v, models: { groups: GROUPS } })(m);
  assert.equal(ga('Only-B', '丙'), '', '变异体：当前方案没有就放弃');
  assert.equal(ga('Only-C', '甲'), '', '变异体：唯一一家有它的也不带了');
  assert.equal(ga('Same', '丙'), connFor('Same', '丙'), '其余情况与原版一致');

  const b = CONN.replace("if (!owners.length) return '';", "if (!owners.length) return _HG.vendor || '';");
  assert.notEqual(b, CONN, '变异二没有命中');
  const gb = (m, v) => loadWith(b, '_hgConnForModel', { model: m, vendor: v, models: { groups: GROUPS } })(m);
  assert.equal(gb('No-Such-Model', '丙'), '丙', '变异体：表里没有也带方案');
  assert.equal(gb('Only-B', '丙'), connFor('Only-B', '丙'), '其余情况与原版一致');
});

test('接线：建会话先按模型表定方案再发请求；新建会话保留上次选的方案', () => {
  const ensure = cutFn(CHAT, 'async function ensureSession()');
  assert.match(ensure, /const _conn = _hgConnForModel\(_HG\.model \|\| ''\);/);
  assert.ok(ensure.indexOf('const _conn = _hgConnForModel(') < ensure.indexOf('conn: _conn,'), '先定方案再发请求');
  assert.ok(!/conn: _HG\.vendor \|\| ''/.test(ensure), '老的「照搬当前方案」不在了');
  assert.match(ensure, /if \(!_HG\.models\) \{[\s\S]*?await fetchModels\(\)/, '冷启动没拉到模型表时先补拉一次');
  // 新建会话（sid 空）：方案跟着留，与模型 chip 成对
  assert.match(SESS, /_HG\.vendor = sid \? _hgSessConn\(sid\) : \(_HG\.vendor \|\| ''\);/);
  assert.ok(!/_HG\.vendor = sid \? _hgSessConn\(sid\) : ''/.test(SESS),
    '对照：旧的「新建会话把方案清空」回潮了——模型名留着而方案没了，发消息就被判歧义');
});

test('子代理段头的模型：定义文件代理查映射，通用子代理用单独那一份，都没有就是空', () => {
  const mk = (hg) => loadWith(MODEL_FOR, '_hgAgentModelFor', hg);
  const f = mk({
    agentModels: { 'code-reviewer': 'kimi-k2.6', 'general-purpose': '映射里有就按映射' },
    agentModelsGeneric: 'glm-5.3',
  });
  assert.equal(f('code-reviewer'), 'kimi-k2.6');
  assert.equal(f('general-purpose'), '映射里有就按映射');
  assert.equal(f('Task'), 'glm-5.3', '通用子代理：会话 env 下发的那一个');
  assert.equal(f('  task '), 'glm-5.3', '不分大小写、忽略首尾空白');
  assert.equal(f('Explore'), '', '别的定义文件代理没映射：空，不拿通用子代理的模型冒充');
  assert.equal(f(''), '');
  assert.equal(f(null), '');
  const none = mk({});                           // 面板的数据还没回来
  assert.equal(none('general-purpose'), '');
  assert.equal(none('code-reviewer'), '');

  // 对照（变异）：去掉通用子代理那一支
  const bad = MODEL_FOR.replace("(/general-purpose|^Task$/i.test(ty) ? _HG.agentModelsGeneric : '')", "''");
  assert.notEqual(bad, MODEL_FOR, '变异没有命中');
  const g = loadWith(bad, '_hgAgentModelFor', { agentModelsGeneric: 'glm-5.3' });
  assert.equal(g('Task'), '', '变异体：通用子代理显示不出模型');
  assert.equal(g('general-purpose'), '');
});

test('子代理行的标题：「类型 · 模型 · 描述」，没有的不占位；什么都没有叫「子代理」', () => {
  const both = (src) => loadWith(MODEL_FOR + '\n' + src, '_agentTitle',
                                 { agentModelsGeneric: 'glm-5.3', agentModels: { 'code-reviewer': 'kimi-k2.6' } });
  const f = both(TITLE);
  assert.equal(f({ subagent_type: 'general-purpose', description: '去查登录接口' }),
               'general-purpose · glm-5.3 · 去查登录接口');
  assert.equal(f({ subagent_type: 'general-purpose' }), 'general-purpose · glm-5.3');
  assert.equal(f({ subagent_type: 'code-reviewer' }), 'code-reviewer · kimi-k2.6');
  assert.equal(f({ subagent_type: 'Explore' }), 'Explore', '没有模型也没有描述：只有类型');
  assert.equal(f({ agent_type: 'Explore' }), 'Explore', '类型键也可以是 agent_type');
  assert.equal(f({ description: '只有描述' }), 'Agent · 只有描述');

  // 对照（变异）：标题里不带模型
  const bad = TITLE.replace('[ty, mdl, i.description]', '[ty, i.description]');
  assert.notEqual(bad, TITLE, '变异没有命中');
  const g = both(bad);
  assert.equal(g({ subagent_type: 'general-purpose' }), 'general-purpose', '变异体：看不出子代理用的哪个模型');
  assert.equal(g({ subagent_type: 'Explore', description: 'x' }), f({ subagent_type: 'Explore', description: 'x' }),
               '没有模型时与原版一致');
});

test('接线：通用子代理的模型由面板数据存进来；段头、预显示、工具行都经同一个出口', () => {
  assert.match(PANEL, /_HG\.agentModelsGeneric = String\(j\.generic \|\| ''\)\.trim\(\);/);
  const pre = cutFn(PANEL, 'function _hgAgentModelPre(type)');
  assert.match(pre, /return _hgAgentModelFor\(type\);/);
  assert.match(TOOLS, /if \(!dsc\) \{\s*const mdl = _hgAgentModelFor\(ty\);\s*if \(mdl\) label \+= ' · ' \+ mdl;\s*\}/,
    '有任务描述时不挤模型名');
  assert.match(TOOLS, /row\.title = label \+ \(dsc \? ' · ' \+ dsc : ''\);/);
  assert.match(TOOLS, /\$\{esc\(dsc \|\| label\)\}/, '模型名与描述都过转义');
  // 同一个属性不留两次赋值（加新拼法时旧的那行曾留在上面，被覆盖的死赋值）
  const at = TOOLS.indexOf('let label = _AGENT_LABEL[ty] || ty;');
  assert.ok(at > 0, 'tools.js 里找不到段头拼标签的地方');
  assert.ok(!/row\.title = \(_AGENT_LABEL\[ty\] \|\| ty\)/.test(TOOLS.slice(Math.max(0, at - 500), at)),
    '旧的那行赋值回潮了');
  assert.match(BASE, /Agent:\s+\{[^\n]*title: _agentTitle,/);
  assert.match(BASE, /Task:\s+\{[^\n]*title: _agentTitle,/);
});
