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
//   · 定义文件里写了方案模型表之外模型名的子代理（用户实测「审计子代理模型不对、无法使用」）：
//     /agent_models 把这类名字单列进 invalid，前端照显示、后面标「（不可用）」；面板拉取时
//     存下 invalid 并回填已开的标签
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
  const ensure = cutFn(CHAT, 'async function _hgSessionNew()');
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

test('接线：通用子代理的模型由面板数据存进来；预显示经同一个出口', () => {
  assert.match(PANEL, /_HG\.agentModelsGeneric = String\(j\.generic \|\| ''\)\.trim\(\);/);
  const pre = cutFn(PANEL, 'function _hgAgentModelPre(type)');
  assert.match(pre, /return _hgAgentModelFor\(type\);/);
  assert.match(BASE, /Agent:\s+\{[^\n]*title: _agentTitle,/);
  assert.match(BASE, /Task:\s+\{[^\n]*title: _agentTitle,/);
});

test('定义文件里写了方案模型表之外模型名的子代理：名字照显示、后面标「（不可用）」', () => {
  const f = loadWith(MODEL_FOR, '_hgAgentModelFor', {
    agentModels: { 'code-reviewer': 'kimi-k2.6', 'old-agent': 'sonnet-3.5' },
    agentModelsInvalid: { 'old-agent': 1 },
    agentModelsGeneric: 'glm-5.3',
  });
  assert.equal(f('code-reviewer'), 'kimi-k2.6', '方案表内的不带标记');
  assert.equal(f('old-agent'), 'sonnet-3.5（不可用）',
    '表外的照显示——看得出定义里写的是什么——后面标上「不可用」：CLI 拿它直接去派、不经方案表，派出去多半失败');
  assert.equal(f('Task'), 'glm-5.3', '通用子代理的模型经会话 env 下发，不在定义文件那套里：不标');
  assert.equal(f('Explore'), '', '没模型的照旧是空：空名字没处标');
  const none = loadWith(MODEL_FOR, '_hgAgentModelFor', { agentModels: { a: 'm' } });
  assert.equal(none('a'), 'm', 'invalid 还没下发（undefined）时谁都不标');
  // 变异对照：后缀拿掉——表外的名字看不出派不出去
  const bad = MODEL_FOR.replace("? '（不可用）' : ''", "? '' : ''");
  assert.notEqual(bad, MODEL_FOR, '变异没有命中');
  const g = loadWith(bad, '_hgAgentModelFor',
    { agentModels: { 'old-agent': 'sonnet-3.5' }, agentModelsInvalid: { 'old-agent': 1 } });
  assert.equal(g('old-agent'), 'sonnet-3.5', '变异体：表外的名字不带标记');
});

test('接线：面板拉 /agent_models 时存下 invalid；缓存晚到时已开的标签经 _hgAgentModelFor 回填（带标记）', async () => {
  const FETCH = cutFn(PANEL, 'function _hgAgentModelsFetch(force) {');
  const mk = (hg, tabs, reply, fetchSrc = FETCH) => {
    const painted = [];
    const ctx = { _HG: hg, HgState: { get: () => false, set: () => {} },
      fetch: () => Promise.resolve({ json: async () => reply }),
      _sub: { tabs }, renderSideStatus: () => painted.push('side'), _subTabsPaint: () => painted.push('tabs') };
    vm.runInNewContext(MODEL_FOR + '\n' + fetchSrc + '\nthis.f = _hgAgentModelsFetch;', ctx);
    return { painted, go: () => ctx.f() };
  };
  const REPLY = { ok: true,
    agents: { 'code-reviewer': 'kimi-k2.6', 'old-agent': 'sonnet-3.5' },
    invalid: { 'old-agent': 1 }, generic: 'glm-5.3' };
  const hg = { sid: 's1', agentModels: null, agentModelsInvalid: null, agentModelsGeneric: null };
  const tabs = { t1: { type: 'old-agent', model: '' }, t2: { type: 'code-reviewer', model: '实跑的模型' } };
  const r = mk(hg, tabs, REPLY);
  r.go();
  await new Promise((res) => setImmediate(res));
  assert.deepEqual([hg.agentModels, hg.agentModelsInvalid, hg.agentModelsGeneric],
    [{ 'code-reviewer': 'kimi-k2.6', 'old-agent': 'sonnet-3.5' }, { 'old-agent': 1 }, 'glm-5.3'],
    '三份都存下：invalid 单列（该会话方案模型表之外的名字）');
  assert.equal(tabs.t1.model, 'sonnet-3.5（不可用）', '缓存晚到：空着的标签回填，表外的带着标记');
  assert.equal(tabs.t2.model, '实跑的模型', '实跑 model 到达的条目不动，仍以实跑为准');
  assert.deepEqual(r.painted, ['side', 'tabs'], '面板与已开标签跟着重画');
  // 变异对照一：invalid 不存——表外的名字看起来可用
  const noSave = FETCH.replace('_HG.agentModelsInvalid = j.invalid || {};', '_HG.agentModelsInvalid = {};');
  assert.notEqual(noSave, FETCH, '变异一没有命中');
  const hg2 = { sid: 's1', agentModels: null, agentModelsInvalid: null, agentModelsGeneric: null };
  const tabs2 = { t1: { type: 'old-agent', model: '' } };
  mk(hg2, tabs2, REPLY, noSave).go();
  await new Promise((res) => setImmediate(res));
  // 那个空 {} 在 vm 上下文里求值，原型与测试这边不同：按内容比
  assert.equal(JSON.stringify(hg2.agentModelsInvalid), '{}', '变异体：invalid 丢了');
  assert.equal(tabs2.t1.model, 'sonnet-3.5', '变异体：回填的名字不带标记');
  // 变异对照二：回填不走 _hgAgentModelFor——后缀在回填这一步丢了
  const noFor = FETCH.replace('tb.model = _hgAgentModelFor(ty);', 'tb.model = _HG.agentModels[ty];');
  assert.notEqual(noFor, FETCH, '变异二没有命中');
  const hg3 = { sid: 's1', agentModels: null, agentModelsInvalid: null, agentModelsGeneric: null };
  const tabs3 = { t1: { type: 'old-agent', model: '' } };
  mk(hg3, tabs3, REPLY, noFor).go();
  await new Promise((res) => setImmediate(res));
  assert.equal(tabs3.t1.model, 'sonnet-3.5', '变异体：回填的模型名丢了标记');
});
