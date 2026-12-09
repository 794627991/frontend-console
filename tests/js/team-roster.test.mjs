// 团队编队（web/js/harness/teamroster.js）的前端：岗位表编辑器的行视图、收集、保存前的检查。
//
// 做法同 team-panel.test.mjs：按标记从真实的 teamroster.js 里切出纯函数段放进 vm 直接测
// 行为，每条带变异对照（把源码改坏，断言必须红）；接线（读编队 → 编辑器 → 保存、取消不写、
// 打字不重画）读源码钉住。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const ROSTER = read('web/js/harness/teamroster.js');
const UTIL = read('web/js/core/util.js');
const CSS = read('web/style/harness.css');

function cutTag(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}
/** 变异对照：把 from 换成 to 必须真的换到（没命中就是测试自己失效了）。 */
const mutate = (src, from, to) => {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return bad;
};

const PURE = cutTag(ROSTER, 'team-roster');
const RENDER = cutTag(ROSTER, 'team-roster-render');
const NAMES = ['schemeOptions', 'modelsOf', 'rosterRow', 'newPost', 'rosterProblems',
  'rosterCollect', 'rosterLabel', 'TRIGGERS', 'TRIGGER_TIP', 'ROSTER_MAX'];
const load = (src) => {
  const ctx = {};
  vm.runInNewContext(src + '\nthis.M = {' + NAMES.join(', ') + '};', ctx);
  return ctx.M;
};
const M = load(PURE);
/** vm 那边造出来的对象原型跟这边不一样：化成本 realm 的普通值再比。 */
const plain = (v) => JSON.parse(JSON.stringify(v));

const ARCHS = [{ id: 'reviewer', title: '审核者' }, { id: 'worker', title: '实施者' },
  { id: 'designer', title: '设计者' }, { id: 'explorer', title: '探查者' }];
/** /api/harness/models 的 groups：方案名、是不是当前方案、模型（方案的默认模型带 default）。 */
const GROUPS = [{ name: '方案A', active: true, models: [{ id: 'm-a', default: true }, { id: 'm-a2' }] },
  { name: '方案B', active: false, models: [{ id: 'm-b' }] }];

test('两个标记段都是纯的：不 import、不碰 DOM、不碰模块状态、不发请求', () => {
  for (const [name, seg] of [['纯函数段', PURE], ['渲染段', RENDER]]) {
    assert.ok(!/^\s*import\s/m.test(seg) && !/\bexport\s/.test(seg), name + '里不该有 import / export');
    for (const bad of ['document', 'window', '_HG', '_sub', 'localStorage', 'fetch(']) {
      assert.ok(!new RegExp('(^|[^\\w.])' + bad.replace(/[.(]/g, '\\$&') + '\\b').test(seg), name + '里不该出现 ' + bad);
    }
  }
});

// ---------------------------------------------------------------- 纯函数段：行视图

test('方案与模型的选项：第一项「跟负责人」；模型是那一家的清单，默认模型带标注', () => {
  assert.deepEqual(plain(M.schemeOptions(GROUPS)),
    [['', '跟负责人'], ['方案A', '方案A（默认）'], ['方案B', '方案B']], '当前方案带标注，别的不带');
  assert.deepEqual(plain(M.schemeOptions(null)), [['', '跟负责人']], '方案表读不到：至少还能选跟负责人');
  assert.deepEqual(plain(M.modelsOf(GROUPS, '方案A')), [['m-a', 'm-a（默认）'], ['m-a2', 'm-a2']]);
  assert.deepEqual(plain(M.modelsOf(GROUPS, '方案B')), [['m-b', 'm-b']]);
  assert.deepEqual(plain(M.modelsOf(GROUPS, '')), [], '跟负责人没有模型清单');
  assert.deepEqual(plain(M.modelsOf(GROUPS, '没有这家')), []);
  assert.deepEqual(plain(M.modelsOf([{ name: 'C', models: [{ id: '' }, 'm-c', null] }], 'C')), [['m-c', 'm-c']],
    '没有 id 的项丢掉；光给名字的字符串也认');
  assert.deepEqual(plain(M.modelsOf(null, '方案A')), []);
  // 触发方式只有这两种、次序固定（下拉与后端的 TRIGGERS 一致）
  assert.deepEqual(plain(M.TRIGGERS), [['task', '自动接任务'], ['named', '点名才动']]);
  assert.match(M.TRIGGER_TIP, /^自动接任务：[^。]+。点名才动：/);
  // 对照（变异）：默认模型不带标注，上面那条必须红
  const bad = load(mutate(PURE, "m && m.default ? '（默认）'", "m && m.default ? ''"));
  assert.deepEqual(plain(bad.modelsOf(GROUPS, '方案A')), [['m-a', 'm-a'], ['m-a2', 'm-a2']]);
});

test('行视图：跟负责人的岗位没有模型清单；配了的带上那一家的；配的模型被移出表也如实留着', () => {
  const follow = M.rosterRow({ id: 'rev', name: '审核', archetype: 'reviewer', trigger: 'task' }, GROUPS, ARCHS);
  assert.deepEqual(plain(follow), {
    id: 'rev', name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '', why: '',
    modelOptions: [],
    schemeOpts: [['', '跟负责人'], ['方案A', '方案A（默认）'], ['方案B', '方案B']],
    archOptions: [['reviewer', '审核者'], ['worker', '实施者'], ['designer', '设计者'], ['explorer', '探查者']] });
  const on = M.rosterRow({ name: '审核', archetype: 'reviewer', scheme: '方案A', model: 'm-a2', brief: '看仔细' }, GROUPS, ARCHS);
  assert.deepEqual(plain(on.modelOptions), [['m-a', 'm-a（默认）'], ['m-a2', 'm-a2']], '配的模型在表里：不重复列');
  assert.equal(on.brief, '看仔细');
  // 配的模型已经不在这一家的表里（被移出）：留在选项最前面，界面显示的还是用户配的那个
  const gone = M.rosterRow({ scheme: '方案B', model: 'm-gone' }, GROUPS, ARCHS);
  assert.deepEqual(plain(gone.modelOptions), [['m-gone', 'm-gone'], ['m-b', 'm-b']]);
  assert.deepEqual(plain(M.rosterRow({ scheme: '没有这家', model: 'm-x' }, GROUPS, ARCHS).modelOptions),
    [['m-x', 'm-x']], '方案都没了：模型照样留着');
  // 对照（变异）：不再保留表外的模型，上面两条必须红
  const bad = load(mutate(PURE, '!models.some(x => x[0] === model)', 'false'));
  assert.deepEqual(plain(bad.rosterRow({ scheme: '方案B', model: 'm-gone' }, GROUPS, ARCHS).modelOptions),
    [['m-b', 'm-b']]);
  assert.deepEqual(plain(bad.rosterRow({ scheme: '没有这家', model: 'm-x' }, GROUPS, ARCHS).modelOptions), []);
});

test('行视图：后端说配的方案 / 模型用不了时带上原因；其余情况与脏输入都不带', () => {
  const why = M.rosterRow({ scheme: '方案A', model: 'm-a', resolved: { ok: false, why: '方案A 已经删了' } }, GROUPS, ARCHS);
  assert.equal(why.why, '方案A 已经删了');
  assert.equal(why.scheme, '方案A', '用不了也照实显示配的是什么，不悄悄换成别的');
  for (const resolved of [undefined, null, { ok: true }, { ok: true, why: '不该出现' }, {}, '坏']) {
    assert.equal(M.rosterRow({ resolved }, GROUPS, ARCHS).why, '', 'ok 不为 false 就没有原因：' + JSON.stringify(resolved));
  }
  assert.equal(M.rosterRow({ resolved: { ok: false } }, GROUPS, ARCHS).why, '', '后端没给原因就是空串');
  // 脏输入：一律成字符串，渲染那边的转义才有东西可转
  const dirty = M.rosterRow({ id: 7, name: {}, archetype: [], trigger: null, scheme: 0, model: false, brief: 1 }, GROUPS, ARCHS);
  assert.deepEqual(Object.keys(dirty).map(k => typeof dirty[k]), ['string', 'string', 'string', 'string', 'string',
    'string', 'string', 'string', 'object', 'object', 'object']);
  assert.equal(dirty.id, '7');
  assert.equal(M.rosterRow(null, GROUPS, ARCHS).name, '');
  // 对照（变异）：ok 不是 false 也带原因，「带原因」就不再是「这一行有问题」
  const bad = load(mutate(PURE, 'p.resolved.ok === false', 'p.resolved.ok !== true'));
  assert.equal(bad.rosterRow({ resolved: {} }, GROUPS, ARCHS).why, '');
  assert.equal(bad.rosterRow({ resolved: { ok: 'no', why: 'x' } }, GROUPS, ARCHS).why, 'x');
});

test('新岗位的初值：原型取清单第一个，触发方式按原型给（会改代码的不自动接）', () => {
  const triggerOf = (arch) => M.newPost([{ id: arch }]).trigger;
  assert.deepEqual(['reviewer', 'designer', 'explorer'].map(triggerOf), ['task', 'task', 'task']);
  assert.equal(triggerOf('worker'), 'named');
  assert.equal(triggerOf('没见过的原型'), 'named', '不认识的原型保守起见不自动接');
  assert.deepEqual(plain(M.newPost(ARCHS)),
    { id: '', name: '', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '' });
  assert.deepEqual(plain(M.newPost([])), { id: '', name: '', archetype: '', trigger: 'named', scheme: '', model: '', brief: '' });
  assert.deepEqual(plain(M.newPost(null)), plain(M.newPost([])), '原型清单读不到也不抛');
  // 对照（变异）：新岗位一律自动接，「实施者不自动接」那条必须红
  const bad = load(mutate(PURE, "TRIGGER_BY_ARCH[arch] || 'named'", "'task'"));
  assert.equal(bad.newPost([{ id: 'worker' }]).trigger, 'task');
});

test('新岗位的初值与后端归一时的缺省一致（四个原型逐个对）', () => {
  // 后端 tests/test_team_roster.py 钉的是同一张表：这里再对一遍前端这份，两边各改各的就会红
  assert.deepEqual(['reviewer', 'designer', 'explorer', 'worker'].map(a => M.newPost([{ id: a }]).trigger),
    ['task', 'task', 'task', 'named']);
});

// ---------------------------------------------------------------- 纯函数段：保存前的检查

const OK = { name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '' };
/** [情形, 岗位表, 问题里该有的那句话, 拆掉这条检查的变异 from → to]。 */
const CHECKS = [
  ['还没起名字', [{ ...OK, name: '   ' }], '还没起名字', "if (!n) out.push(where + '还没起名字');", "if (false) out.push(where + '还没起名字');"],
  ['名字带空格', [{ ...OK, name: '安全 审核' }], '不合法', 'else if (/[\\s#]/.test(n) || n.length > 40)', 'else if (false)'],
  ['名字带 #', [{ ...OK, name: '审核#1' }], '不合法', 'else if (/[\\s#]/.test(n) || n.length > 40)', 'else if (false)'],
  ['名字太长', [{ ...OK, name: '长'.repeat(41) }], '不合法', 'else if (/[\\s#]/.test(n) || n.length > 40)', 'else if (false)'],
  ['保留名 lead（不分大小写）', [{ ...OK, name: 'Lead' }], '是保留名', "else if (low === 'lead' || low === 'user')", 'else if (false)'],
  ['保留名 user', [{ ...OK, name: 'user' }], '是保留名', "else if (low === 'lead' || low === 'user')", 'else if (false)'],
  ['重名（不分大小写）', [{ ...OK, name: 'Rev' }, { ...OK, name: 'rev' }], '与别的岗位重名', 'else if (seen[low])', 'else if (false)'],
  ['没选原型', [{ ...OK, archetype: '' }], '没有选原型', "if (!(p && p.archetype)) out.push(where + '没有选原型');", ''],
  ['选了模型没选方案', [{ ...OK, model: 'm-a' }], '选了模型却没选方案', 'if (p && p.model && !p.scheme)', 'if (false)'],
];

test('保存前的检查：每一条问题都说清是第几个岗位、哪里不对；没问题给空清单', () => {
  for (const [what, posts, want] of CHECKS) {
    const out = M.rosterProblems(posts);
    assert.equal(out.length, 1, what);
    assert.match(out[0], /第 \d 个岗位/, what + '：要说是第几个');
    assert.ok(out[0].includes(want), what + '：' + out[0]);
  }
  assert.equal(M.rosterProblems([OK, { ...OK, name: '审核' }])[0], '第 2 个岗位的名字「审核」与别的岗位重名', '重名算在后面的那个头上');
  assert.deepEqual(plain(M.rosterProblems([OK, { ...OK, name: '执行', archetype: 'worker', trigger: 'named' }])), []);
  assert.deepEqual(plain(M.rosterProblems([OK, { ...OK, name: '执行', scheme: '方案A', model: 'm-a2' }])), [],
    '选了方案再选模型没问题');
  assert.deepEqual(plain(M.rosterProblems([])), []);
  assert.deepEqual(plain(M.rosterProblems(null)), []);
  assert.deepEqual(plain(M.rosterProblems([{ ...OK, name: '长'.repeat(40) }])), [], '40 个字符刚好可以');
  // 保留名只在整名相等时算：名字里带着 lead / user 的照过
  assert.deepEqual(plain(M.rosterProblems([{ ...OK, name: 'leader' }, { ...OK, name: 'user2' }])), []);
  // 对照（变异）：逐条把检查拆掉，盯着它的那条断言必须红
  for (const [what, posts, want, from, to] of CHECKS) {
    const bad = load(mutate(PURE, from, to));
    assert.ok(!bad.rosterProblems(posts).some(x => x.includes(want)), '拆掉「' + what + '」的检查后不该再报：' + from);
  }
});

test('保存前的检查：几处问题一起报，按行的先后；一个岗位只报名字上的一条、原型与模型另算', () => {
  const out = M.rosterProblems([{ ...OK, name: 'lead', archetype: '' }, { ...OK, name: '审核', model: 'm' },
    { ...OK, name: '审核' }]);
  assert.deepEqual(plain(out), [
    '第 1 个岗位的名字「lead」是保留名', '第 1 个岗位没有选原型',
    '第 2 个岗位选了模型却没选方案',
    '第 3 个岗位的名字「审核」与别的岗位重名']);
});

// ---------------------------------------------------------------- 纯函数段：收集与按钮文字

/** 假的行容器：行里每个 data-r 控件是一个 { value }。 */
const fakeRoot = (rows) => ({
  querySelectorAll: (sel) => {
    assert.equal(sel, '[data-roster-row]');
    return rows.map(r => ({
      getAttribute: (k) => (k === 'data-id' && r.id ? r.id : null),
      querySelector: (s) => {
        const m = /^\[data-r="([a-z]+)"\]$/.exec(s);
        assert.ok(m, '按 data-r 找控件：' + s);
        return m[1] in r ? { value: r[m[1]] } : null;
      } }));
  } });

test('收集：表格里的当前值收成岗位列表；空白去掉、没选方案就不带模型、行 id 照带、次序不变', () => {
  const rows = [
    { name: ' 审核 ', archetype: 'reviewer', trigger: 'task', scheme: '', model: 'm-a', brief: ' 看仔细 ' },
    { id: 'wk', name: '执行', archetype: 'worker', trigger: 'named', scheme: '方案A', model: 'm-a2', brief: '' }];
  assert.deepEqual(plain(M.rosterCollect(fakeRoot(rows))), [
    { name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '看仔细' },
    { name: '执行', archetype: 'worker', trigger: 'named', scheme: '方案A', model: 'm-a2', brief: '', id: 'wk' }]);
  assert.deepEqual(plain(M.rosterCollect(fakeRoot([]))), []);
  // 少了某个控件的行（界面被改坏）：那一格当空的，不抛
  assert.deepEqual(plain(M.rosterCollect(fakeRoot([{}]))),
    [{ name: '', archetype: '', trigger: '', scheme: '', model: '', brief: '' }]);
  // 对照（变异）：没选方案也把模型收上去，第一条必须红
  const bad = load(mutate(PURE, "model: scheme ? one('model') : ''", "model: one('model')"));
  assert.equal(bad.rosterCollect(fakeRoot(rows))[0].model, 'm-a');
  // 对照（变异）：id 不带回去，后端会把它当成新岗位
  const noId = load(mutate(PURE, 'if (id) p.id = id;', ''));
  assert.deepEqual(plain(noId.rosterCollect(fakeRoot(rows))[1]),
    { name: '执行', archetype: 'worker', trigger: 'named', scheme: '方案A', model: 'm-a2', brief: '' });
});

test('面板头上「编队」按钮的文字：几个岗位、几个已经就位；没有数据时只写「编队」', () => {
  const posts = [{ id: 'a' }, { id: 'b' }, { id: 'c', member: '审核' }, { id: 'd' }];
  assert.equal(M.rosterLabel(posts), '编队 1/4');
  assert.equal(M.rosterLabel([{ id: 'a' }, { id: 'b' }]), '编队 · 2 个岗位', '一个都没就位');
  assert.equal(M.rosterLabel([{ id: 'a', member: 'x' }]), '编队 1/1');
  assert.equal(M.rosterLabel([]), '编队', '编队是空的');
  assert.equal(M.rosterLabel(null), '编队');
  assert.equal(M.rosterLabel(undefined), '编队', '还没读到数据');
  assert.equal(M.rosterLabel('坏的'), '编队', '不是数组也不抛');
  assert.equal(M.rosterLabel([null, {}, { member: 0 }]), '编队 · 2 个岗位', '空项丢掉；member 是假值算没就位');
  // 对照（变异）：就位的不算进去，文字退回「N 个岗位」
  const bad = load(mutate(PURE, "return seated ? '编队 ' + seated + '/' + list.length : '编队 · ' + list.length + ' 个岗位';",
    "return '编队 · ' + list.length + ' 个岗位';"));
  assert.equal(bad.rosterLabel(posts), '编队 · 4 个岗位');
});

// ---------------------------------------------------------------- 渲染段：拼进 HTML 的值一律转义

const loadRender = (renderSrc) => {
  const escSrc = UTIL.slice(UTIL.indexOf('function esc(s){')).split('\n')[0];
  assert.match(escSrc, /^function esc\(s\)\{ return String\(s\)\.replace\(\/&\/g,'&amp;'\)/, 'util.js 里找不到 esc');
  const ctx = {};
  vm.runInNewContext(PURE + '\n' + escSrc + '\n' + renderSrc +
    '\nthis.R = { rosterRowHtml, rosterTableHtml, rosterRow };', ctx);
  return ctx.R;
};
const RAW = '<img src=x onerror=alert(1)>';
const QUOTE = '" onmouseover="alert(2)';
const EVIL = RAW + QUOTE + " & '); //</div><script>alert(3)</script>";
const OWN_TAGS = ['div', 'span', 'button', 'input', 'select', 'option', 'textarea'];
/** 渲染段自己拼的标签用到的属性名。 */
const OWN_ATTRS = ['class', 'title', 'data-roster-row', 'data-id', 'data-r', 'value', 'placeholder', 'maxlength',
  'selected', 'spellcheck', 'rows', 'hidden', 'data-roster-brief', 'data-roster-del'];

/** 按浏览器读 HTML 的方式过一遍，报出「不是自己拼的东西」（做法同 team-panel.test.mjs）。 */
function problems(html) {
  const out = [];
  let i = 0;
  while (i < html.length) {
    const lt = html.indexOf('<', i);
    if (lt < 0) break;
    if (!/[a-zA-Z/]/.test(html[lt + 1] || '')) { i = lt + 1; continue; }
    let j = lt + 1, quote = null;
    for (; j < html.length; j++) {
      const c = html[j];
      if (quote) { if (c === quote) quote = null; }
      else if (c === '"' || c === "'") quote = c;
      else if (c === '>') break;
    }
    if (j >= html.length) out.push('标签没收尾');
    const inner = html.slice(lt + 1, j);
    const name = (inner.match(/^\/?([a-zA-Z][a-zA-Z0-9]*)/) || [, ''])[1].toLowerCase();
    if (!OWN_TAGS.includes(name)) out.push('标签 ' + name);
    const rest = inner.replace(/^\/?[a-zA-Z][a-zA-Z0-9]*/, '');
    for (const m of rest.matchAll(/([a-zA-Z_:][-.a-zA-Z0-9_:.]*)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]*))?/g))
      if (!OWN_ATTRS.includes(m[1].toLowerCase())) out.push('属性 ' + m[1]);
    i = j + 1;
  }
  if (/&(?!(?:amp|lt|gt|quot|#39);)/.test(html)) out.push('没转义的 &');
  return out;
}
/** 每个走后端来的字段都是脏串的一行：岗位字段、方案名、模型名、原型名、后端给的原因。 */
const dirtyRow = (R) => R.rosterRow(
  { id: EVIL, name: EVIL, archetype: EVIL, trigger: EVIL, scheme: EVIL, model: EVIL, brief: EVIL,
    resolved: { ok: false, why: EVIL } },
  [{ name: EVIL, active: true, models: [{ id: EVIL, default: true }] }], [{ id: EVIL, title: EVIL }]);
const cleanRow = (R, over) => R.rosterRow(Object.assign({ name: '审核', archetype: 'reviewer', trigger: 'task' }, over),
  GROUPS, ARCHS);

test('渲染层：拼进 HTML 的后端值一律转义——恶意样本画出来只有自己拼的标签和属性', () => {
  const R = loadRender(RENDER);
  const html = R.rosterTableHtml([dirtyRow(R)]);
  assert.ok(html.length > 400, '样本要真的画出东西来');
  assert.deepEqual(problems(html), []);
  assert.ok(html.includes('&lt;img') && html.includes('&quot;') && html.includes('&amp;'),
    '转义后的原文要在——样本得真的走到这');
  assert.ok(!html.includes('&amp;amp;'), '没有哪处被转义两次');
  // 判别自检：三种少转义都要报，转好了的要放过
  assert.deepEqual(problems('<div class="a"><input value="&lt;img src=x&gt;" title="&quot; &amp;"><option value="x">文</option></div>'), []);
  assert.match(problems('<div>' + RAW + '</div>').join(), /标签 img/);
  assert.match(problems('<input value="" onmouseover="alert(2)">').join(), /属性 onmouseover/);
  assert.match(problems('<input value=a onmouseover=b>').join(), /属性 onmouseover/);
  assert.match(problems('<div>a & b</div>').join(), /没转义的 &/);
  assert.match(problems('<option>' + RAW + '</option>').join(), /标签 img/);
  assert.match(problems('<div></div><script>alert(3)</script>').join(), /标签 script/);
});

test('渲染层：每一处 esc 都有测试盯着——逐处拿掉，直接包后端值的那一处必须让原文裸露出来', () => {
  const hits = [...RENDER.matchAll(/\besc\(/g)];
  assert.equal(hits.length, 7, '渲染段的转义调用数：' + hits.length);
  // 包的是本模块自己的常量（触发方式的提示）：拿掉 esc 原文也不会裸露
  const SAFE_ARG = /^\besc\(TRIGGER_TIP\)/;
  const R = loadRender(RENDER);
  const seen = { safe: 0, raw: 0 };
  hits.forEach((m, k) => {
    let n = -1;
    const mutated = RENDER.replace(/\besc\(/g, (x) => { n += 1; return n === k ? 'String(' : x; });
    assert.notEqual(mutated, RENDER, '变异没有命中');
    const bad = problems(loadRender(mutated).rosterTableHtml([dirtyRow(R)]));
    const at = RENDER.slice(m.index, m.index + 24).replace(/\n/g, ' ');
    if (SAFE_ARG.test(RENDER.slice(m.index))) {
      assert.deepEqual(bad, [], at + '：这一处的实参应当是安全串');
      seen.safe += 1;
    } else {
      assert.ok(bad.length > 0, at + '：拿掉 esc 后没有原文裸露——这一处没有被测到');
      seen.raw += 1;
    }
  });
  assert.equal(seen.raw, 6);
  assert.equal(seen.safe, 1);
});

test('渲染层：一行的结构——跟负责人没有模型下拉、交代框默认收起、配不了的行标红并写原因', () => {
  const R = loadRender(RENDER);
  const follow = R.rosterRowHtml(cleanRow(R));
  assert.match(follow, /^<div class="hg-roster-row" data-roster-row data-id="">/);
  assert.match(follow, /<input data-r="name" value="审核" maxlength="40" placeholder="岗位名" title="[^"]+" spellcheck="false">/);
  assert.match(follow, /<select data-r="archetype" title="[^"]+"><option value="reviewer" selected>审核者<\/option><option value="worker">实施者<\/option>/,
    '原型下拉：当前的选中');
  assert.match(follow, /<select data-r="trigger" title="[^"]+"><option value="task" selected>自动接任务<\/option><option value="named">点名才动<\/option>/);
  assert.match(follow, /<select data-r="scheme"[^>]*><option value="" selected>跟负责人<\/option><option value="方案A">方案A（默认）<\/option>/);
  assert.match(follow, /<span class="hg-roster-follow" title="[^"]+">跟负责人<\/span>/);
  assert.ok(!follow.includes('<select data-r="model"'), '跟负责人：没有模型下拉');
  assert.match(follow, /<span class="hg-roster-ops"><button class="hg-roster-op" data-roster-brief title="[^"]+">交代<\/button>/);
  assert.match(follow, /<button class="hg-roster-op" data-roster-del title="[^"]+">删<\/button><\/span>/);
  assert.ok(!follow.includes('hg-roster-why'), '能用：没有原因那一行');
  assert.match(follow, /<textarea class="hg-roster-brief" data-r="brief" rows="2" hidden placeholder="[^"]+"><\/textarea>/,
    '没写交代：框收着、里面是空的');

  // 配了方案：模型下拉，默认模型带标注，没选模型 = 选「方案的默认模型」
  const on = R.rosterRowHtml(cleanRow(R, { id: 'rev', scheme: '方案A', brief: '看仔细' }));
  assert.match(on, /data-id="rev"/);
  assert.match(on, /<select data-r="model" title="[^"]+"><option value="" selected>方案的默认模型<\/option><option value="m-a">m-a（默认）<\/option><option value="m-a2">m-a2<\/option><\/select>/);
  assert.ok(!on.includes('hg-roster-follow'));
  assert.match(on, /^<div class="hg-roster-row has-brief"/);
  assert.match(on, /rows="2" placeholder="[^"]+">看仔细<\/textarea>/, '写了交代：框展开、内容在里面');
  assert.match(on, />交代 ✓<\/button>/, '按钮上标出这一行有交代');

  // 后端说用不了：整行标红，原因占一整行
  const bad = R.rosterRowHtml(cleanRow(R, { scheme: '方案A', model: 'm-a', resolved: { ok: false, why: '方案A 已经删了' } }));
  assert.match(bad, /^<div class="hg-roster-row bad"/);
  assert.match(bad, /<div class="hg-roster-why">方案A 已经删了——改成别的，或选回「跟负责人」<\/div>/);
  assert.match(bad, /<option value="方案A" selected>方案A（默认）<\/option>/, '用不了也照实选着用户配的那一家');

  // 对照（变异）：交代框不再默认收起
  const shown = loadRender(mutate(RENDER, "(r.brief ? '' : ' hidden')", "' hidden'"));
  assert.match(shown.rosterRowHtml(cleanRow(shown)), /rows="2" hidden placeholder=/, '变异体一律收起');
  assert.match(R.rosterRowHtml(cleanRow(R, { brief: '看仔细' })), /rows="2" placeholder="[^"]+">看仔细<\/textarea>/);
  // 对照（变异）：用不了的行不标红
  const flat = loadRender(mutate(RENDER, "(r.why ? ' bad' : '')", "''"));
  assert.match(flat.rosterRowHtml(cleanRow(flat, { resolved: { ok: false, why: 'x' } })), /^<div class="hg-roster-row"/);
});

test('渲染层：编队是空的给一句话；空着的行不画', () => {
  const R = loadRender(RENDER);
  assert.match(R.rosterTableHtml([]), /^<div class="hg-roster-empty">编队是空的：[^<]*点「添加岗位」或「恢复默认」。<\/div>$/);
  assert.equal(R.rosterTableHtml([cleanRow(R), cleanRow(R, { name: '执行' })]).match(/data-roster-row/g).length, 2);
});

// ---------------------------------------------------------------- 接线：读源码钉住

test('接线：只读编队与模型表、只写编队；先读后写；读不到编队不开编辑器；取消不写', () => {
  const urls = [...ROSTER.matchAll(/fetch\('([^']+)'/g)].map(m => m[1]);
  assert.deepEqual([...new Set(urls)].sort(), ['/api/harness/models', '/api/harness/team/roster']);
  assert.ok(!/team\/call|team\/poll|interrupt|\/send/.test(ROSTER), '编队弹窗不碰任务板的工具接口');
  const open = cutFn(ROSTER, 'async function openTeamRoster()');
  const at = (s) => { const i = open.indexOf(s); assert.ok(i >= 0, 'openTeamRoster 里找不到 ' + s); return i; };
  const order = ["fetch('/api/harness/team/roster')", "fetch('/api/harness/models')",
    'const saved = await rosterEditor(j, groups);', 'if (!saved) return;', "{ method: 'POST'"];
  for (let i = 1; i < order.length; i++)
    assert.ok(at(order[i - 1]) < at(order[i]), '次序不对：' + order[i - 1] + ' 要在 ' + order[i] + ' 之前');
  assert.match(open, /if \(!j \|\| !j\.ok\) \{ showBanner\(\(j && j\.err\) \|\| '读取编队失败', 3000, true\); return; \}/);
  assert.match(open, /const groups = \(models && models\.groups\) \|\| \[\];/, '模型表读不到也开编辑器（只是选不了方案）');
  assert.match(open, /fetch\('\/api\/harness\/team\/roster', \{ method: 'POST',\s*headers: \{ 'Content-Type': 'application\/json' \}, body: JSON\.stringify\(\{ posts: saved \}\) \}\);/,
    '写的只有编队这一个接口，整份岗位表发过去');
  assert.match(open, /if \(!jr\.ok\) \{ showBanner\(jr\.err \|\| '编队没有保存上', 6000, true\); return; \}/,
    '后端拒了（配的方案 / 模型用不了）要把后端说的原因原样给用户');
  assert.match(open, /showBanner\('编队已保存：[^']+', 4600\);/);
  assert.match(open, /\} catch \(e\) \{ showBanner\('保存失败：' \+ e, 3000, true\); \}/);
  assert.equal(M.ROSTER_MAX, 16);
  // 对照（变异）：取消也往下走（会拿着 null 去保存），「取消不写」必须红
  const guarded = (src) => src.indexOf('if (!saved) return;') > src.indexOf('const saved = await rosterEditor(j, groups);') &&
    src.indexOf('if (!saved) return;') < src.indexOf("{ method: 'POST'");
  assert.equal(guarded(open), true);
  assert.equal(guarded(mutate(open, 'if (!saved) return;', '')), false);
  // 对照（变异）：读不到编队也开编辑器（会拿 undefined 去画），「读不到不开」必须红
  const noReadGuard = (src) => {
    const g = src.indexOf("if (!j || !j.ok) {");
    return g >= 0 && g < src.indexOf('const saved = await rosterEditor(j, groups);');
  };
  assert.equal(noReadGuard(open), true);
  assert.equal(noReadGuard(mutate(open, "if (!j || !j.ok) {", 'if (false) {')), false);
  assert.equal(noReadGuard(mutate(open, "if (!j || !j.ok) { showBanner((j && j.err) || '读取编队失败', 3000, true); return; }", '')), false);
});

test('接线：保存前先在前端查一遍，有问题就说出第一处、不关编辑器', () => {
  const ed = cutFn(ROSTER, 'function rosterEditor(j, groups)');
  const save = ed.slice(ed.indexOf("mkBtn('保存', true"));
  const checked = (src) => {
    const collect = src.indexOf('const posts = rosterCollect(rowsEl);'), check = src.indexOf('const problems = rosterProblems(posts);');
    return collect >= 0 && check > collect && src.indexOf('close(posts);') > check &&
      /if \(problems\.length\) \{\s*showBanner\(problems\[0\] \+ \(problems\.length > 1 \? '（一共 ' \+ problems\.length \+ ' 处）' : ''\),\s*4200, true\);\s*return;/.test(src);
  };
  assert.equal(checked(save), true, '收集 → 检查 → 有问题就出声并留着编辑器 → 没问题才关');
  assert.match(ed, /mkBtn\('取消', false, \(\) => close\(null\)\);/, '取消 = 空结果');
  // 对照（变异）：不查直接保存，判据必须红
  assert.equal(checked(mutate(save, 'const problems = rosterProblems(posts);', 'const problems = [];')), false);
  // 对照（变异）：有问题也只是出声，不 return（照样关掉编辑器），判据必须红
  assert.equal(checked(mutate(save, /4200, true\);\s*return;/, '4200, true);')), false);
});

test('编辑器：换方案清掉模型；打字不重画；到上限不加；恢复默认只填表格；编辑器自己不发请求', () => {
  const ed = cutFn(ROSTER, 'function rosterEditor(j, groups)');
  assert.ok(!/fetch\(/.test(ed), '编辑器里没有任何请求：读写在 openTeamRoster');
  assert.match(ed, /rowsEl\.addEventListener\('change', \(e\) => \{\s*const t = e\.target;\s*if \(t\.getAttribute\('data-r'\) === 'scheme'\) \{[\s\S]*?if \(m\) m\.value = '';\s*\}\s*refresh\(\);/,
    '换了方案先把模型清空再重画：原先的模型属于别一家');
  const input = ed.slice(ed.indexOf("rowsEl.addEventListener('input'"), ed.indexOf("rowsEl.addEventListener('click'"));
  assert.ok(input.length > 0);
  assert.match(input, /if \(k !== 'name' \&\& k !== 'brief'\) return;/, '只有名字与交代是打字的格子');
  assert.match(input, /if \(rows\[i\]\) rows\[i\]\[k\] = t\.value;/, '值记进行数据，保存时随行收走');
  const paints = (src) => /paint\(\)|refresh\(\)/.test(src.slice(src.indexOf("rowsEl.addEventListener('input'"),
    src.indexOf("rowsEl.addEventListener('click'")));
  assert.equal(paints(ed), false, '打字的时候重画会打断输入、丢光标');
  assert.equal(paints(mutate(ed, 'if (rows[i]) rows[i][k] = t.value;', 'if (rows[i]) rows[i][k] = t.value; refresh();')), true);

  assert.match(ed, /if \(rows\.length >= ROSTER_MAX\) \{ showBanner\('岗位最多 ' \+ ROSTER_MAX \+ ' 个', 2500, true\); return; \}/);
  const reset = ed.slice(ed.indexOf("ov.querySelector('[data-roster-reset]')"));
  assert.match(reset, /^ov\.querySelector\('\[data-roster-reset\]'\)\.onclick = \(\) => \{\s*rows = defaults\.map\(p => rosterRow\(p, groups, archetypes\)\);\s*paint\(\);\s*\};/,
    '恢复默认只把内置岗位填回表格，保存才生效');
  assert.match(ed, /const defaults = j\.defaults \|\| \[\];/);
  assert.match(ed, /if \(del\) \{ rows\.splice\(rowOf\(del\)\.i, 1\); paint\(\); \}/, '删行也只动表格');
  assert.match(ed, /let rows = \(j\.posts \|\| \[\]\)\.map\(p => rosterRow\(p, groups, archetypes\)\);/);
});

test('编辑器：关掉的三条路（取消、点遮罩、Esc）都交回空结果，遮罩从页面上拿掉', () => {
  const ed = cutFn(ROSTER, 'function rosterEditor(j, groups)');
  assert.match(ed, /let close = \(v\) => \{ ov\.remove\(\); resolve\(v\); \};/);
  assert.match(ed, /close = hgModalTrack\(ov, close\);/, '登记进弹窗账：宿主销毁时统一收口，等着的那个 Promise 不会永久挂着');
  assert.match(ed, /ov\.addEventListener\('click', \(e\) => \{ if \(e\.target === ov\) close\(null\); \}\);/,
    '点遮罩：只有点到遮罩自己才算，点到弹窗里面的不算');
  assert.match(ed, /ov\.addEventListener\('keydown', \(e\) => \{ if \(e\.key === 'Escape'\) close\(null\); \}\);/);
  assert.match(ed, /_hgWrap\.appendChild\(ov\);\s*(\/\/[^\n]*\n\s*)*const first = rowsEl\.querySelector\('\[data-r="name"\]'\);\s*if \(first\) first\.focus\(\);/,
    '挂上去之后把焦点放进弹窗：Esc 的监听挂在遮罩上，焦点留在触发按钮上时按键到不了它');
  // 对照（变异）：不把焦点放进去，上面那条必须红
  assert.doesNotMatch(mutate(ed, 'if (first) first.focus();', ''), /first\.focus\(\);/);
});

test('样式：一行六个格子、交代与原因各占一整行；收起的交代框真的不显示', () => {
  const row = CSS.match(/\.hg-roster-head, \.hg-roster-row \{[^}]*\}/);
  assert.ok(row, '找不到行样式');
  assert.match(row[0], /grid-template-columns: 118px 92px 104px minmax\(0, 1fr\) minmax\(0, 1fr\) 78px;/);
  assert.match(CSS, /\.hg-roster-why \{ grid-column: 1 \/ -1;/);
  assert.match(CSS, /\.hg-roster-brief \{ grid-column: 1 \/ -1; display: block;/);
  // 类上写了 display，会盖过 hidden 属性自带的那条：不自己收掉，交代框就一直摊开着
  assert.match(CSS, /\.hg-roster-brief\[hidden\] \{ display: none; \}/);
  assert.match(CSS, /\.hg-roster-row\.bad \{ background:/, '配不了的行有底色');
  assert.match(CSS, /\.hg-modal\.hg-modal-vision\.hg-roster \{ width: 780px; \}/, '六个格子比通用弹窗宽');
  assert.match(CSS, /\.hg-team-seat \{ flex: none; font-size: 10px;/);
  // 一行第一排的格子数要等于列数：多一个少一个都会错位
  const R = loadRender(RENDER);
  const html = R.rosterRowHtml(cleanRow(R, { resolved: { ok: false, why: 'x' } }));
  const firstRow = html.slice(html.indexOf('>') + 1, html.indexOf('hg-roster-why'));
  const cells = (firstRow.match(/<(input|select|span class="hg-roster-(?:follow|ops)")/g) || []).length;
  assert.equal(cells, 6, '第一排：岗位名、原型、触发、方案、模型（或「跟负责人」）、操作');
  assert.equal((row[0].match(/118px|92px|104px|minmax|78px/g) || []).length, 6, '列数与格子数要对上，多一个少一个都会错位');
});
