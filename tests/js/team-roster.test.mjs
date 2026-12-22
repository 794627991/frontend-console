// 团队编队的前端自测。编队规则抽成了纯函数模块（web/js/harness/roster-model.js），渲染层换成了 React 组件
//（pop/roster.jsx 的 RosterEditor、pop/roster-row.jsx 的 RosterRow），模态的外壳在 pop/modalroot.js；
// teamroster.js 只剩接线（openTeamRoster：读编队与方案表 → openModal → 保存）。
//
// 分四层测，每条带变异对照（把源码改坏，断言必须红）：
//   · 纯函数：直接 import 真的 roster-model.js，钉行视图、保存前检查、收集、按钮文字、rosterInit / rosterSet
//   · 组件画法：真 React 渲染成 HTML 串（helpers/react-server.mjs）——后端值一律转义后的文本、一行的结构、
//     空态；组件的变异照 queue-bar 的做法改坏 .jsx 走产品用的转译器再加载，不落盘
//   · 组件事件：jsx-runtime 与 hooks 换成最小桩（batch3-react / bit-calc-react 的手法，hooks 槽持久、
//     setState 可用），手动展开元素树后直接调 handler——到上限不加行、恢复默认只填表格、删行、保存先查、取消
//   · 接线：读源码钉住 teamroster.js 现在的形状（接口集合、编辑器不发请求）+ 真跑 openTeamRoster
//    （fetch / openModal / showBanner / rosterForget 全打桩）——先读后写、读不到不开、取消不写、保存成功才 POST
// 关掉的三条路（点遮罩 / Esc / 取消按钮）归模态壳，在 pop-layer.test.mjs，这里只钉组件交 onClose(null)。
// 只依赖 Node 内置模块与工程 vendor 里的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { web, stubWeb, loadSource, projectRoot } from './helpers/load-web.mjs';
import { mutant, readWeb, tick } from './helpers/async-rig.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const ROOT = projectRoot;
const readRoot = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const MODEL_SRC = readWeb('harness/roster-model.js');
const TEAM_SRC = readWeb('harness/teamroster.js');
const EDITOR_JSX = readWeb('harness/pop/roster.jsx');
const ROW_JSX = readWeb('harness/pop/roster-row.jsx');
const EDITOR_PROD = readWeb('harness/pop/roster.js');
const ROW_PROD = readWeb('harness/pop/roster-row.js');
const CSS = readRoot('web/style/harness.css');

// ---- 接线的桩：teamroster.js 的四个依赖换成只记调用的替身（要在第一次加载 teamroster.js 之前登记）----
const LOG = 'globalThis.__rsLog = globalThis.__rsLog || { banners: [], modal: [], forgets: [] };\n';
stubWeb('core/util.js', LOG + `export function showBanner(msg, ms, bad) { globalThis.__rsLog.banners.push([String(msg), ms, !!bad]); }`);
stubWeb('harness/domrefs.js', LOG + `export const nodes = { wrap: { __hgWrapStub: true } };`);
stubWeb('harness/teamdirect.js', LOG + `export function rosterForget() { globalThis.__rsLog.forgets.push(1); }`);
stubWeb('harness/pop/modalroot.js', LOG + `
export function openModal(host, Content, props, focus) {
  const log = globalThis.__rsLog;
  let settle;
  const p = new Promise((res) => { settle = (v) => { p.settled = true; res(v); }; });
  p.settled = false;
  p.settle = settle;
  log.modal.push({ host, Content, props, focus, promise: p });
  return p;
}`);

// ---- 真模块：纯函数、接线入口、画 HTML 的组件 ----
const MODEL = await web('harness/roster-model.js');
const TEAM = await web('harness/teamroster.js');
const POP = await web('harness/pop/roster.js');
const render = await serverRenderer();
const { createElement } = await import('react');

const ARCHS = [{ id: 'reviewer', title: '审核者' }, { id: 'worker', title: '实施者' },
  { id: 'designer', title: '设计者' }, { id: 'explorer', title: '探查者' }];
/** /api/harness/models 的 groups：方案名、是不是当前方案、模型（方案的默认模型带 default）。 */
const GROUPS = [{ name: '方案A', active: true, models: [{ id: 'm-a', default: true }, { id: 'm-a2' }] },
  { name: '方案B', active: false, models: [{ id: 'm-b' }] }];

const fileUrl = (rel) => pathToFileURL(path.join(ROOT, 'web', 'js', rel)).href;
/** 纯函数的变异对照：roster-model.js 改坏一处再加载（同样的源码落同一个 data: 地址会吃缓存，缀个尾注）。 */
const badModel = async (from, to) =>
  loadSource(mutant(MODEL_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/roster-model.js');
/** 接线的变异对照：teamroster.js 改坏一处再加载（打桩的依赖由 load-web 的钩子照常替换）。 */
const badTeam = async (from, to) =>
  loadSource(mutant(TEAM_SRC, from, to) + '\n// ' + Math.random() + '\n', 'harness/teamroster.js');

/** 组件的变异对照：.jsx 改坏一处，走产品用的转译器（与 build.mjs 同一个取法）转成产物源码。 */
const esbuild = await (await import(pathToFileURL(path.join(ROOT, 'tools', 'web-build', 'esbuild.mjs')).href))
  .loadEsbuild(ROOT);
const TRANSFORM = { loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8' };
const jsxProd = async (src) => (await esbuild.transform(src, TRANSFORM)).code;

/** 真 React 链的编辑器：editor 与 row 都可换成指定产物源码（默认真产物），画 HTML 用的变异版从这里出。
 *  data: URL 里相对 import 没有基准可解析：row 的依赖先手动改成绝对 file URL；editor 的交给 loadSource 按
 *  harness/pop/roster.js 的位置解析，"./roster-row.js" 换成当次的 row data: URL。尾注防同源吃缓存。 */
async function realEditor(editorProdSrc = EDITOR_PROD, rowProdSrc = ROW_PROD) {
  const rowUrl = 'data:text/javascript,' + encodeURIComponent(
    rowProdSrc.replace('"../roster-model.js"', JSON.stringify(fileUrl('harness/roster-model.js')))
    + '\n// ' + Math.random());
  const src = editorProdSrc.replace('"./roster-row.js"', JSON.stringify(rowUrl));
  return loadSource(src + '\n// ' + Math.random() + '\n', 'harness/pop/roster.js');
}

// ---- 组件事件的桩链（batch3-react 的手法）：jsx-runtime 换成元素描述桩、hooks 换成持久槽的可用桩 ----
const JSX_STUB = 'data:text/javascript,' + encodeURIComponent(
  'export function jsx(type, props, key) { return { type, props: props || {}, key }; }\n'
  + 'export const jsxs = jsx;\nexport const Fragment = Symbol("Fragment");');
const REACT_STUB = 'data:text/javascript,' + encodeURIComponent(
  'export function useRef(v) { const h = globalThis.__rsH; if (!h) return { current: v };'
  + ' const i = globalThis.__rsC++; if (!(i in h)) h[i] = { current: v }; return h[i]; }\n'
  + 'export function useState(v) { const h = globalThis.__rsH; if (!h) return [v, () => {}];'
  + ' const i = globalThis.__rsC++; if (!(i in h)) h[i] = typeof v === "function" ? v() : v;'
  + ' return [h[i], (n) => { h[i] = typeof n === "function" ? n(h[i]) : n; }]; }\n'
  + 'export function useEffect(fn, deps) { if (globalThis.__rsFx) globalThis.__rsFx.push([fn, deps]); }');
/** 桩链：editor 与 row 都换成当次的 data: URL（hooks 是桩），其余依赖（icons、roster-model）走真文件。 */
async function loadRig(opt = {}) {
  const editorSrc = opt.mutateEditor ? await jsxProd(mutant(EDITOR_JSX, opt.mutateEditor[0], opt.mutateEditor[1])) : EDITOR_PROD;
  const rowSrc = opt.mutateRow ? await jsxProd(mutant(ROW_JSX, opt.mutateRow[0], opt.mutateRow[1])) : ROW_PROD;
  const link = (s) => s
    .replace('"react/jsx-runtime"', JSON.stringify(JSX_STUB))
    .replace('"react"', JSON.stringify(REACT_STUB))
    .replace('"../roster-model.js"', JSON.stringify(fileUrl('harness/roster-model.js')));
  const rowUrl = 'data:text/javascript,' + encodeURIComponent(link(rowSrc) + '\n// ' + Math.random());
  const src = link(editorSrc)
    .replace('"./roster-row.js"', JSON.stringify(rowUrl))
    .replace('"../../core/icons.js"', JSON.stringify(fileUrl('core/icons.js')));
  return (await loadSource(src + '\n// ' + Math.random() + '\n')).RosterEditor;
}

/** 展开函数组件（jsx 桩只产出元素描述，不跑 React 调度），得到最终宿主元素树。
 *  inst 是组件实例表（位置 + 类型 + key → { hooks }）：hook 槽跨多次展开持久，setState 改的就是槽。 */
function expand(node, at = '', inst = new Map()) {
  if (!node || typeof node !== 'object') return node;
  if (Array.isArray(node)) return node.map((n, i) => expand(n, at + '/' + i, inst));
  if (typeof node.type === 'function') {
    const here = at + '<' + (node.type.name || '') + '#' + (node.key === undefined ? '' : 'k' + node.key) + '>';
    const slot = inst.get(here) || { hooks: [] };
    inst.set(here, slot);
    globalThis.__rsH = slot.hooks;
    globalThis.__rsC = 0;
    let out;
    try { out = expand(node.type(node.props), here, inst); }
    finally { globalThis.__rsH = undefined; globalThis.__rsC = 0; }
    if (node.key !== undefined && out && typeof out === 'object') out.key = node.key;
    return out;
  }
  if (node.props && node.props.children !== undefined) {
    return { ...node, props: { ...node.props, children: expand(node.props.children, at, inst) } };
  }
  return node;
}
/** 深度遍历元素树，收集满足条件的元素（{type, props}）。 */
function walk(node, pred, out = []) {
  if (!node || typeof node !== 'object') return out;
  if (Array.isArray(node)) { node.forEach((n) => walk(n, pred, out)); return out; }
  if (node.type && node.props) {
    if (pred(node)) out.push(node);
    walk(node.props.children, pred, out);
  }
  return out;
}
const rowsOf = (tree) => walk(tree, (n) => n.props['data-roster-row'] === true);
const btnOf = (tree, text) => walk(tree, (n) => n.type === 'button' && n.props.children === text)[0];
const cellOf = (row, r) => walk(row, (n) => n.props['data-r'] === r)[0];
const nameOf = (tree, i) => cellOf(rowsOf(tree)[i], 'name').props.value;
/** 桩链组件的驱动器：draw() 每次按当前 hook 槽重画一棵树。 */
const drawer = (Comp, props) => {
  const inst = new Map();
  return () => {
    let out;
    try { out = expand({ type: Comp, props }, '', inst); }
    finally { globalThis.__rsH = undefined; globalThis.__rsC = 0; }
    return out;
  };
};
/** props 与调用记录：onSave 默认放行（onSave 收集结果、onClose 落定值都记在 st 上）。 */
const rigProps = (over = {}) => {
  const st = { saves: [], closed: [], limit: 0 };
  const props = Object.assign({
    posts: MODEL.rosterInit([{ name: '审核', archetype: 'reviewer', trigger: 'task' }], ARCHS),
    defaults: [],
    groups: GROUPS,
    archetypes: ARCHS,
    onSave: (posts) => { st.saves.push(posts); return true; },
    onLimit: () => { st.limit += 1; },
    onClose: (v) => { st.closed.push(v); },
  }, over);
  return { props, st };
};

// ---------------------------------------------------------------- 画 HTML（真 React SSR）
const draw = (posts, groups = GROUPS, archetypes = ARCHS) => drawWith(POP.RosterEditor, posts, groups, archetypes);
const drawWith = (Comp, posts, groups = GROUPS, archetypes = ARCHS) => render(createElement(Comp, {
  posts, defaults: [], groups, archetypes, onSave: () => true, onLimit: () => {}, onClose: () => {},
}));

// ============================================================
// 一、roster-model.js：纯函数
// ============================================================

test('roster-model.js 的模块边界：零 import、不碰界面、不发请求、不碰模块状态', () => {
  const guard = (src) => {
    const hits = [];
    if (/^\s*import\s/m.test(src) || /\bimport\s*\(/.test(src)) hits.push('import');
    if (/fetch\s*\(/.test(src)) hits.push('fetch(');
    for (const bad of ['document', 'window', 'localStorage', '_HG', '_sub']) {
      if (new RegExp('(^|[^\\w.])' + bad + '\\b').test(src)) hits.push(bad);
    }
    return hits;
  };
  assert.deepEqual(guard(MODEL_SRC), [],
    'roster-model.js 是纯函数模块：不该 import 任何模块、不该碰 window / document / localStorage / fetch / 模块状态');
  // 自检（变异）：守卫真的报得出——往干净源码里栽一段，必须红
  assert.deepEqual(guard(MODEL_SRC + '\nconst _probe = document.title;'), ['document'], '守卫自检：碰界面要报');
  assert.deepEqual(guard(MODEL_SRC + "\nimport { _hgWrap } from './state.js';"), ['import'], '守卫自检：import 要报');
  assert.deepEqual(guard(MODEL_SRC + "\nfetch('/api/x');"), ['fetch('], '守卫自检：发请求要报');
});

test('方案与模型的选项：第一项「跟负责人」；模型是那一家的清单，默认模型带标注', async () => {
  assert.deepEqual(MODEL.schemeOptions(GROUPS),
    [['', '跟负责人'], ['方案A', '方案A（默认）'], ['方案B', '方案B']], '当前方案带标注，别的不带');
  assert.deepEqual(MODEL.schemeOptions(null), [['', '跟负责人']], '方案表读不到：至少还能选跟负责人');
  assert.deepEqual(MODEL.modelsOf(GROUPS, '方案A'), [['m-a', 'm-a（默认）'], ['m-a2', 'm-a2']]);
  assert.deepEqual(MODEL.modelsOf(GROUPS, '方案B'), [['m-b', 'm-b']]);
  assert.deepEqual(MODEL.modelsOf(GROUPS, ''), [], '跟负责人没有模型清单');
  assert.deepEqual(MODEL.modelsOf(GROUPS, '没有这家'), []);
  assert.deepEqual(MODEL.modelsOf([{ name: 'C', models: [{ id: '' }, 'm-c', null] }], 'C'), [['m-c', 'm-c']],
    '没有 id 的项丢掉；光给名字的字符串也认');
  assert.deepEqual(MODEL.modelsOf(null, '方案A'), []);
  // 触发方式只有这两种、次序固定（下拉与后端的 TRIGGERS 一致）
  assert.deepEqual(MODEL.TRIGGERS, [['task', '自动接任务'], ['named', '点名才动']]);
  assert.match(MODEL.TRIGGER_TIP, /^自动接任务：[^。]+。点名才动：/);
  // 对照（变异）：默认模型不带标注，上面那条必须红
  const bad = (await badModel("m && m.default ? '（默认）'", "m && m.default ? ''")).modelsOf;
  assert.deepEqual(bad(GROUPS, '方案A'), [['m-a', 'm-a'], ['m-a2', 'm-a2']], '变异体：默认模型不带标注');
});

test('行视图：跟负责人的岗位没有模型清单；配了的带上那一家的；配的模型被移出表也如实留着', async () => {
  const follow = MODEL.rosterRow({ id: 'rev', name: '审核', archetype: 'reviewer', trigger: 'task' }, GROUPS, ARCHS);
  assert.deepEqual(follow, {
    id: 'rev', name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '', why: '',
    modelOptions: [],
    schemeOpts: [['', '跟负责人'], ['方案A', '方案A（默认）'], ['方案B', '方案B']],
    archOptions: [['reviewer', '审核者'], ['worker', '实施者'], ['designer', '设计者'], ['explorer', '探查者']] });
  const on = MODEL.rosterRow({ name: '审核', archetype: 'reviewer', scheme: '方案A', model: 'm-a2', brief: '看仔细' }, GROUPS, ARCHS);
  assert.deepEqual(on.modelOptions, [['m-a', 'm-a（默认）'], ['m-a2', 'm-a2']], '配的模型在表里：不重复列');
  assert.equal(on.brief, '看仔细');
  // 配的模型已经不在这一家的表里（被移出）：留在选项最前面，界面显示的还是用户配的那个
  const gone = MODEL.rosterRow({ scheme: '方案B', model: 'm-gone' }, GROUPS, ARCHS);
  assert.deepEqual(gone.modelOptions, [['m-gone', 'm-gone'], ['m-b', 'm-b']]);
  assert.deepEqual(MODEL.rosterRow({ scheme: '没有这家', model: 'm-x' }, GROUPS, ARCHS).modelOptions,
    [['m-x', 'm-x']], '方案都没了：模型照样留着');
  // 对照（变异）：不再保留表外的模型，上面两条必须红
  const bad = (await badModel('!models.some(x => x[0] === model)', 'false')).rosterRow;
  assert.deepEqual(bad({ scheme: '方案B', model: 'm-gone' }, GROUPS, ARCHS).modelOptions,
    [['m-b', 'm-b']], '变异体：表外的模型丢了');
  assert.deepEqual(bad({ scheme: '没有这家', model: 'm-x' }, GROUPS, ARCHS).modelOptions, [], '变异体：方案没了模型也没了');
});

test('行视图：后端说配的方案 / 模型用不了时带上原因；其余情况与脏输入都不带', async () => {
  const why = MODEL.rosterRow({ scheme: '方案A', model: 'm-a', resolved: { ok: false, why: '方案A 已经删了' } }, GROUPS, ARCHS);
  assert.equal(why.why, '方案A 已经删了');
  assert.equal(why.scheme, '方案A', '用不了也照实显示配的是什么，不悄悄换成别的');
  for (const resolved of [undefined, null, { ok: true }, { ok: true, why: '不该出现' }, {}, '坏']) {
    assert.equal(MODEL.rosterRow({ resolved }, GROUPS, ARCHS).why, '', 'ok 不为 false 就没有原因：' + JSON.stringify(resolved));
  }
  assert.equal(MODEL.rosterRow({ resolved: { ok: false } }, GROUPS, ARCHS).why, '', '后端没给原因就是空串');
  // 脏输入：一律成字符串，组件那边（React 的转义）才有东西可转
  const dirty = MODEL.rosterRow({ id: 7, name: {}, archetype: [], trigger: null, scheme: 0, model: false, brief: 1 }, GROUPS, ARCHS);
  assert.deepEqual(['id', 'name', 'archetype', 'trigger', 'scheme', 'model', 'brief'].map((k) => typeof dirty[k]),
    ['string', 'string', 'string', 'string', 'string', 'string', 'string'], '岗位字段一律成字符串');
  assert.equal(dirty.id, '7');
  assert.equal(MODEL.rosterRow(null, GROUPS, ARCHS).name, '');
  // 对照（变异）：ok 不是 false 也带原因，「带原因」就不再是「这一行有问题」
  const bad = (await badModel('p.resolved.ok === false', 'p.resolved.ok !== true')).rosterRow;
  assert.equal(bad({ resolved: {} }, GROUPS, ARCHS).why, '', '变异体：ok 为空对象也该没原因');
  assert.equal(bad({ resolved: { ok: 'no', why: 'x' } }, GROUPS, ARCHS).why, 'x', '变异体：ok 不是 false 也带原因');
});

test('新岗位的初值：原型取清单第一个，触发方式按原型给（会改代码的不自动接）', async () => {
  const triggerOf = (arch) => MODEL.newPost([{ id: arch }]).trigger;
  assert.deepEqual(['reviewer', 'designer', 'explorer'].map(triggerOf), ['task', 'task', 'task']);
  assert.equal(triggerOf('worker'), 'named');
  assert.equal(triggerOf('没见过的原型'), 'named', '不认识的原型保守起见不自动接');
  assert.deepEqual(MODEL.newPost(ARCHS),
    { id: '', name: '', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '' });
  assert.deepEqual(MODEL.newPost([]), { id: '', name: '', archetype: '', trigger: 'named', scheme: '', model: '', brief: '' });
  assert.deepEqual(MODEL.newPost(null), MODEL.newPost([]), '原型清单读不到也不抛');
  // 对照（变异）：新岗位一律自动接，「实施者不自动接」那条必须红
  const bad = (await badModel("TRIGGER_BY_ARCH[arch] || 'named'", "'task'")).newPost;
  assert.equal(bad([{ id: 'worker' }]).trigger, 'task', '变异体：实施者也自动接了');
});

test('新岗位的初值与后端归一时的缺省一致（四个原型逐个对）', () => {
  // 后端 tests/test_team_roster.py 钉的是同一张表：这里再对一遍前端这份，两边各改各的就会红
  assert.deepEqual(['reviewer', 'designer', 'explorer', 'worker'].map((a) => MODEL.newPost([{ id: a }]).trigger),
    ['task', 'task', 'task', 'named']);
});

// ---- 保存前的检查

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

test('保存前的检查：每一条问题都说清是第几个岗位、哪里不对；没问题给空清单', async () => {
  for (const [what, posts, want] of CHECKS) {
    const out = MODEL.rosterProblems(posts);
    assert.equal(out.length, 1, what);
    assert.match(out[0], /第 \d 个岗位/, what + '：要说是第几个');
    assert.ok(out[0].includes(want), what + '：' + out[0]);
  }
  assert.equal(MODEL.rosterProblems([OK, { ...OK, name: '审核' }])[0], '第 2 个岗位的名字「审核」与别的岗位重名', '重名算在后面的那个头上');
  assert.deepEqual(MODEL.rosterProblems([OK, { ...OK, name: '执行', archetype: 'worker', trigger: 'named' }]), []);
  assert.deepEqual(MODEL.rosterProblems([OK, { ...OK, name: '执行', scheme: '方案A', model: 'm-a2' }]), [],
    '选了方案再选模型没问题');
  assert.deepEqual(MODEL.rosterProblems([]), []);
  assert.deepEqual(MODEL.rosterProblems(null), []);
  assert.deepEqual(MODEL.rosterProblems([{ ...OK, name: '长'.repeat(40) }]), [], '40 个字符刚好可以');
  // 保留名只在整名相等时算：名字里带着 lead / user 的照过
  assert.deepEqual(MODEL.rosterProblems([{ ...OK, name: 'leader' }, { ...OK, name: 'user2' }]), []);
  // 对照（变异）：逐条把检查拆掉，盯着它的那条断言必须红
  for (const [what, posts, want, from, to] of CHECKS) {
    const bad = (await badModel(from, to)).rosterProblems;
    assert.ok(!bad(posts).some((x) => x.includes(want)), '变异体：拆掉「' + what + '」的检查后不该再报：' + from);
  }
});

test('保存前的检查：几处问题一起报，按行的先后；一个岗位只报名字上的一条、原型与模型另算', () => {
  const out = MODEL.rosterProblems([{ ...OK, name: 'lead', archetype: '' }, { ...OK, name: '审核', model: 'm' },
    { ...OK, name: '审核' }]);
  assert.deepEqual(out, [
    '第 1 个岗位的名字「lead」是保留名', '第 1 个岗位没有选原型',
    '第 2 个岗位选了模型却没选方案',
    '第 3 个岗位的名字「审核」与别的岗位重名']);
});

// ---- 收集、rosterInit / rosterSet、按钮文字

test('收集：编辑中的岗位列表收成发给后端的形状——空白去掉、没选方案不带模型、行 id 照带、次序不变', async () => {
  const posts = [
    { name: ' 审核 ', archetype: 'reviewer', trigger: 'task', scheme: '', model: 'm-a', brief: ' 看仔细 ' },
    { id: 'wk', name: '执行', archetype: 'worker', trigger: 'named', scheme: '方案A', model: 'm-a2', brief: '' }];
  assert.deepEqual(MODEL.rosterCollect(posts), [
    { name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '看仔细' },
    { name: '执行', archetype: 'worker', trigger: 'named', scheme: '方案A', model: 'm-a2', brief: '', id: 'wk' }]);
  assert.deepEqual(MODEL.rosterCollect([]), []);
  assert.deepEqual(MODEL.rosterCollect(null), [], '列表还没建也不抛');
  assert.deepEqual(MODEL.rosterCollect([{}]), [{ name: '', archetype: '', trigger: '', scheme: '', model: '', brief: '' }],
    '缺字段的行当空的，不抛');
  // 对照（变异）两处：没选方案也把模型收上去，第一条必须红；id 不带回去，后端会把它当成新岗位
  const noModel = (await badModel("model: scheme ? one('model') : ''", "model: one('model')")).rosterCollect;
  assert.equal(noModel(posts)[0].model, 'm-a', '变异体：没选方案也把模型收上去');
  const noId = (await badModel('if (id) out.id = id;', '')).rosterCollect;
  assert.equal('id' in noId(posts)[1], false, '变异体：id 不带回去');
});

test('rosterInit：后端编队 → 编辑中的岗位——带本地键、缺的原型与触发补缺省、resolved 原样带；不改传入的数组', async () => {
  const back = [{ id: 'rev', name: '审核', scheme: '方案A', model: 'm-a', resolved: { ok: false, why: '方案A 已经删了' } },
    { archetype: 'worker' }, null];
  assert.deepEqual(MODEL.rosterInit(back, ARCHS), [
    { id: 'rev', name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '方案A', model: 'm-a', brief: '',
      resolved: { ok: false, why: '方案A 已经删了' }, _k: 0 },
    { id: '', name: '', archetype: 'worker', trigger: 'named', scheme: '', model: '', brief: '', resolved: null, _k: 1 },
    { id: '', name: '', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '', resolved: null, _k: 2 }]);
  assert.deepEqual(MODEL.rosterInit([], ARCHS), [], '后端编队为空给空表');
  assert.deepEqual(MODEL.rosterInit(null, ARCHS), [], '还没读到编队也不抛');
  assert.deepEqual(back, [{ id: 'rev', name: '审核', scheme: '方案A', model: 'm-a', resolved: { ok: false, why: '方案A 已经删了' } },
    { archetype: 'worker' }, null], '传入的数组不动');
  // 对照（变异）两处：缺的原型不补清单第一个；缺的触发不按原型补
  const noArch = (await badModel('String(q.archetype || first)', "String(q.archetype || '')")).rosterInit;
  assert.equal(noArch(back, ARCHS)[2].archetype, '', '变异体：缺的原型不补清单第一个');
  const noTrg = (await badModel("q.trigger || TRIGGER_BY_ARCH[archetype] || 'named'", "'named'")).rosterInit;
  assert.equal(noTrg(back, ARCHS)[2].trigger, 'named', '变异体：审核者缺触发不再补「自动接任务」');
});

test('rosterSet：改一格返回新列表、不改原数组、没改的行引用不变；换方案清模型与 resolved；改模型清 resolved', async () => {
  const posts = MODEL.rosterInit([
    { name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '方案A', model: 'm-a', brief: '看仔细',
      resolved: { ok: false, why: 'x' } },
    { name: '执行', archetype: 'worker', trigger: 'named' }], ARCHS);
  // 换方案：之前选的模型属于别家，清掉；后端那句「配的用不了」不再作数
  const swapped = MODEL.rosterSet(posts, 0, 'scheme', '方案B');
  assert.deepEqual(swapped[0], { id: '', name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '方案B',
    model: '', brief: '看仔细', resolved: null, _k: 0 });
  assert.equal(swapped[1], posts[1], '没改的行引用不变');
  assert.notEqual(swapped, posts, '返回新列表');
  assert.equal(posts[0].scheme, '方案A', '原数组不动');
  assert.equal(posts[0].model, 'm-a');
  // 改模型：resolved 作废（保存后由后端重新判）、其余字段照旧
  const remodeled = MODEL.rosterSet(posts, 0, 'model', 'm-a2');
  assert.equal(remodeled[0].model, 'm-a2');
  assert.equal(remodeled[0].resolved, null);
  assert.equal(remodeled[0].scheme, '方案A');
  assert.equal(remodeled[0].brief, '看仔细');
  // 改别的格：resolved 原样带、其余字段不动
  const renamed = MODEL.rosterSet(posts, 0, 'name', '新名');
  assert.equal(renamed[0].name, '新名');
  assert.deepEqual(renamed[0].resolved, { ok: false, why: 'x' });
  assert.equal(renamed[0].model, 'm-a');
  // 对照（变异）三处
  const keepsModel = (await badModel("{ scheme: v, model: '', resolved: null }", '{ scheme: v }')).rosterSet;
  const km = keepsModel(posts, 0, 'scheme', '方案B');
  assert.equal(km[0].model, 'm-a', '变异体：换方案不清模型');
  assert.deepEqual(km[0].resolved, { ok: false, why: 'x' }, '变异体：换方案不清 resolved');
  const keepsWhy = (await badModel('{ model: v, resolved: null }', '{ model: v }')).rosterSet;
  assert.deepEqual(keepsWhy(posts, 0, 'model', 'm-b')[0].resolved, { ok: false, why: 'x' }, '变异体：改模型不清 resolved');
  const inPlace = (await badModel('if (at !== i) return p;', 'return p;')).rosterSet;
  assert.equal(inPlace(posts, 0, 'scheme', '方案B')[0].scheme, '方案A', '变异体：改不动（整表原样返回）');
});

test('面板头上「编队」按钮的文字：几个岗位、几个已经就位；没有数据时只写「编队」', async () => {
  const posts = [{ id: 'a' }, { id: 'b' }, { id: 'c', member: '审核' }, { id: 'd' }];
  assert.equal(MODEL.rosterLabel(posts), '编队 1/4');
  assert.equal(MODEL.rosterLabel([{ id: 'a' }, { id: 'b' }]), '编队 · 2 个岗位', '一个都没就位');
  assert.equal(MODEL.rosterLabel([{ id: 'a', member: 'x' }]), '编队 1/1');
  assert.equal(MODEL.rosterLabel([]), '编队', '编队是空的');
  assert.equal(MODEL.rosterLabel(null), '编队');
  assert.equal(MODEL.rosterLabel(undefined), '编队', '还没读到数据');
  assert.equal(MODEL.rosterLabel('坏的'), '编队', '不是数组也不抛');
  assert.equal(MODEL.rosterLabel([null, {}, { member: 0 }]), '编队 · 2 个岗位', '空项丢掉；member 是假值算没就位');
  // 对照（变异）：就位的不算进去，文字退回「N 个岗位」
  const bad = (await badModel("return seated ? '编队 ' + seated + '/' + list.length : '编队 · ' + list.length + ' 个岗位';",
    "return '编队 · ' + list.length + ' 个岗位';")).rosterLabel;
  assert.equal(bad(posts), '编队 · 4 个岗位', '变异体：就位的不算进去');
});

// ============================================================
// 二、渲染层（真 React SSR）：后端值一律转义后的文本
// ============================================================

const RAW = '<img src=x onerror=alert(1)>';
const QUOTE = '" onmouseover="alert(2)';
const EVIL = RAW + QUOTE + " & '); //</div><script>alert(3)</script>";
/** 恶意样本画进 React 后的转义形式（React 的 escapeHtml：' 是 &#x27;）。 */
const escLike = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#x27;');
const E = escLike(EVIL);
/** 组件自己拼出来的标签与属性（含 ICO16 图标的 SVG）。 */
const OWN_TAGS = ['div', 'span', 'button', 'input', 'select', 'option', 'textarea', 'b', 'svg', 'circle', 'path'];
const OWN_ATTRS = ['class', 'data-r', 'value', 'maxlength', 'placeholder', 'spellcheck', 'title', 'type', 'hidden',
  'rows', 'selected', 'data-roster-row', 'data-id', 'data-roster-rows', 'data-roster-brief', 'data-roster-del',
  'width', 'height', 'viewbox', 'fill', 'stroke', 'stroke-width', 'stroke-linecap', 'stroke-linejoin', 'aria-hidden',
  'cx', 'cy', 'r', 'd'];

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
  if (/&(?!(?:amp|lt|gt|quot|#39|#x27);)/.test(html)) out.push('没转义的 &');
  return out;
}
/** 每个走后端来的字段都是脏串的一行（每个位置一个唯一样本，断言能指到具体那一格）。 */
const evilPosts = (archetypes, groups) => MODEL.rosterInit([
  { id: EVIL + '-id', name: EVIL + '-name', archetype: archetypes[0].id, trigger: 'task',
    scheme: groups[0].name, model: EVIL + '-mod', brief: EVIL + '-brief', resolved: { ok: false, why: EVIL + '-why' } },
], archetypes);
const evilGroups = [{ name: EVIL + '-grp', active: true, models: [{ id: EVIL + '-gm', default: true }] }];
const evilArchs = [{ id: EVIL + '-aid', title: EVIL + '-atitle' }];

test('渲染层：后端值一律转义后的文本——恶意样本画出来只有自己拼的标签和属性', async () => {
  const html = draw(evilPosts(evilArchs, evilGroups), evilGroups, evilArchs);
  assert.ok(html.length > 3000, '样本要真的画出东西来');
  assert.deepEqual(problems(html), [], '只有组件自己拼的标签和属性：没有哪个后端值裸露成标签 / 属性');
  // 恶意样本出现的每个位置都要有转义后的文本（以 roster.jsx / roster-row.jsx 里实际出现的位置为准）
  const spots = [
    ['行 id（data-id 属性）', `data-id="${E}-id"`],
    ['岗位名输入框的 value', `value="${E}-name"`],
    ['原型的下拉值（当前选中）', `<option value="${E}-aid" selected="">`],
    ['原型的显示名', `>${E}-atitle</option>`],
    ['方案的下拉值（当前选中）', `<option value="${E}-grp" selected="">`],
    ['方案的显示名', `>${E}-grp（默认）</option>`],
    ['配的模型被移出表：留作选项', `<option value="${E}-mod" selected="">`],
    ['方案表里的模型（默认标注）', `>${E}-gm（默认）</option>`],
    ['原因那一行', `>${E}-why——改成别的，或选回「跟负责人」</div>`],
    ['交代框的 value', `>${E}-brief</textarea>`],
  ];
  for (const [where, piece] of spots) assert.ok(html.includes(piece), where + '：转义后的样本要在——样本得真的走到这');
  // 原文不出现：没有哪一处把后端值裸成标签或属性
  assert.ok(!html.includes(RAW), '没有未转义的 <img 标签');
  assert.ok(!html.includes('onmouseover="alert(2)'), '没有属性注入');
  assert.ok(!html.includes('<script>alert(3)'), '没有 <script> 裸露');
  assert.ok(!html.includes('&amp;amp;'), '没有哪处被转义两次');
  // 判别自检：三种少转义都要报，转好了的要放过
  assert.deepEqual(problems('<div class="a"><input value="&lt;img src=x&gt;" title="&quot; &amp;"><option value="x">文</option></div>'), []);
  assert.match(problems('<div>' + RAW + '</div>').join(), /标签 img/);
  assert.match(problems('<input value="" onmouseover="alert(2)">').join(), /属性 onmouseover/);
  assert.match(problems('<input value=a onmouseover=b>').join(), /属性 onmouseover/);
  assert.match(problems('<div>a & b</div>').join(), /没转义的 &/);
  assert.match(problems('<option>' + RAW + '</option>').join(), /标签 img/);
  assert.match(problems('<div></div><script>alert(3)</script>').join(), /标签 script/);
  // 对照（变异）：原因那一行不再当文本画（换成 dangerouslySetInnerHTML），原文裸成标签，检查必须报
  const BadRow = (await realEditor(EDITOR_PROD, await jsxProd(mutant(ROW_JSX,
    '{row.why ? <div className="hg-roster-why">{row.why}——改成别的，或选回「跟负责人」</div> : null}',
    '{row.why ? <div className="hg-roster-why" dangerouslySetInnerHTML={{ __html: String(row.why) }} /> : null}')))).RosterEditor;
  const badHtml = drawWith(BadRow, evilPosts(evilArchs, evilGroups), evilGroups, evilArchs);
  assert.ok(problems(badHtml).some((x) => x.includes('标签 img')), '变异体：原因行的原文裸露成标签，检查要报');
});

test('渲染层：一行的结构——跟负责人没有模型下拉、交代框默认收起、配了的带模型下拉、配不了的标红并写原因', async () => {
  // 跟负责人：只写一句「跟负责人」，没有模型下拉；交代框收着、里面是空的
  const follow = draw(MODEL.rosterInit([{ name: '审核', archetype: 'reviewer', trigger: 'task' }], ARCHS));
  const rowHtml = follow.slice(follow.indexOf('<div class="hg-roster-row"'), follow.indexOf('hg-roster-foot'));
  assert.match(rowHtml, /<span class="hg-roster-follow" title="没配方案：成员跟负责人用同一个方案与模型">跟负责人<\/span>/);
  assert.ok(!rowHtml.includes('data-r="model"'), '跟负责人：没有模型下拉');
  assert.match(rowHtml, /<textarea class="hg-roster-brief" data-r="brief" rows="2" hidden="" placeholder="[^"]+"><\/textarea>/,
    '没写交代：框收着、里面是空的');
  assert.ok(rowHtml.includes('>交代</button>'), '没写交代：按钮不带勾');
  assert.ok(!rowHtml.includes('hg-roster-why'), '能用：没有原因那一行');

  // 配了方案：模型下拉，默认模型带标注，没选模型 = 选「方案的默认模型」；写了交代：框展开、按钮带勾
  const on = draw(MODEL.rosterInit([{ id: 'rev', name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '方案A', brief: '看仔细' }], ARCHS));
  assert.match(on, /<select data-r="model" title="岗位成员用的模型；留「默认」= 这个方案的默认模型"><option value="" selected="">方案的默认模型<\/option><option value="m-a">m-a（默认）<\/option><option value="m-a2">m-a2<\/option><\/select>/);
  assert.ok(!on.includes('hg-roster-follow'), '配了方案：没有「跟负责人」');
  assert.match(on, /<div class="hg-roster-row has-brief"/);
  assert.match(on, /rows="2" placeholder="[^"]+">看仔细<\/textarea>/, '写了交代：框展开、内容在里面');
  assert.ok(on.includes('交代 ✓'), '按钮上标出这一行有交代');

  // 后端说用不了：整行标红，原因占一整行，方案照实选着用户配的那一家
  const bad = draw(MODEL.rosterInit([{ scheme: '方案A', model: 'm-a', resolved: { ok: false, why: '方案A 已经删了' } }], ARCHS));
  assert.match(bad, /<div class="hg-roster-row bad" data-roster-row="true"/);
  assert.match(bad, /<div class="hg-roster-why">方案A 已经删了——改成别的，或选回「跟负责人」<\/div>/);
  assert.match(bad, /<option value="方案A" selected="">方案A（默认）<\/option>/, '用不了也照实选着用户配的那一家');

  // 对照（变异）两处：交代框不再默认收起；用不了的行不标红
  const Shown = (await realEditor(EDITOR_PROD, await jsxProd(mutant(ROW_JSX, 'hidden={!briefOpen}', 'hidden={false}')))).RosterEditor;
  const shown = drawWith(Shown, MODEL.rosterInit([{ name: '审核', archetype: 'reviewer', trigger: 'task' }], ARCHS));
  assert.doesNotMatch(shown, /<textarea[^>]*hidden/, '变异体：交代框一律摊开');
  const Flat = (await realEditor(EDITOR_PROD, await jsxProd(mutant(ROW_JSX, "(row.why ? ' bad' : '')", "''")))).RosterEditor;
  const flat = drawWith(Flat, MODEL.rosterInit([{ scheme: '方案A', model: 'm-a', resolved: { ok: false, why: 'x' } }], ARCHS));
  assert.match(flat, /<div class="hg-roster-row" data-roster-row="true"/, '变异体：用不了的行不标红');
});

test('渲染层：编队是空的给一句话；几个岗位画几行', async () => {
  const empty = draw(MODEL.rosterInit([], ARCHS));
  assert.match(empty, /<div class="hg-roster-empty">编队是空的：[^<]*点「添加岗位」或「恢复默认」。<\/div>/);
  const two = draw(MODEL.rosterInit([{ name: '审核', archetype: 'reviewer', trigger: 'task' },
    { name: '执行', archetype: 'worker', trigger: 'named' }], ARCHS));
  assert.equal((two.match(/data-roster-row="true"/g) || []).length, 2, '空着的行不画：几个岗位画几行');
  // 对照（变异）：空态的话丢了
  const Blank = (await realEditor(await jsxProd(mutant(EDITOR_JSX,
    '编队是空的：团队里没有常设岗位，成员都要负责人现拉。点「添加岗位」或「恢复默认」。', '编队是空的')))).RosterEditor;
  const blank = drawWith(Blank, MODEL.rosterInit([], ARCHS));
  assert.ok(!blank.includes('点「添加岗位」或「恢复默认」'), '变异体：空态的话没了');
});

test('编辑器组件里没有任何请求：读写在 openTeamRoster', () => {
  assert.doesNotMatch(EDITOR_JSX, /\bfetch\s*\(/, '编辑器组件不发请求');
  assert.doesNotMatch(ROW_JSX, /\bfetch\s*\(/, '行组件也不发请求');
  // 自检（变异）：守卫报得出
  assert.match(EDITOR_JSX + '\nconst _probe = fetch("/x");', /\bfetch\s*\(/, '守卫自检：栽一个 fetch 要报');
});

// ============================================================
// 三、组件事件（桩链）：到上限不加行、恢复默认只填表格、删行、保存先查、取消
// ============================================================

test('编辑器：岗位到上限不加行、提示一次（上限是 roster-model 的 ROSTER_MAX）', async () => {
  const Comp = await loadRig();
  const sixteen = MODEL.rosterInit(
    Array.from({ length: MODEL.ROSTER_MAX }, (_, i) => ({ name: '岗' + i, archetype: 'reviewer', trigger: 'task' })), ARCHS);
  const { props, st } = rigProps({ posts: sixteen });
  const drawTree = drawer(Comp, props);
  assert.equal(rowsOf(drawTree()).length, MODEL.ROSTER_MAX);
  btnOf(drawTree(), '添加岗位').props.onClick();
  assert.equal(rowsOf(drawTree()).length, MODEL.ROSTER_MAX, '到上限：不加行');
  assert.equal(st.limit, 1, '提示一次');
  // 对照（变异）：上限门卫拆掉——过线照样加、也不提示
  const Bad = await loadRig({ mutateEditor: ['if (list.length >= ROSTER_MAX) {', 'if (false) {'] });
  const { props: bp, st: bst } = rigProps({ posts: sixteen });
  const bdraw = drawer(Bad, bp);
  btnOf(bdraw(), '添加岗位').props.onClick();
  assert.equal(rowsOf(bdraw()).length, MODEL.ROSTER_MAX + 1, '变异体：过线照样加');
  assert.equal(bst.limit, 0, '变异体：不提示');
});

test('编辑器：恢复默认把内置岗位填回表格（不落定、不保存），每一行换新键整表重挂；保存收走的正是填回的这份', async () => {
  const Comp = await loadRig();
  const { props, st } = rigProps({
    posts: MODEL.rosterInit([{ name: '被我改过的', archetype: 'reviewer', trigger: 'task' }], ARCHS),
    defaults: MODEL.rosterInit([{ name: '审核' }, { name: '执行', archetype: 'worker', trigger: 'named' }], ARCHS),
  });
  const drawTree = drawer(Comp, props);
  nameOf(drawTree(), 0);
  cellOf(rowsOf(drawTree())[0], 'name').props.onChange({ target: { value: '临时名' } });
  assert.equal(nameOf(drawTree(), 0), '临时名', '改了一格：表格里是改后的值');
  const keysBefore = rowsOf(drawTree()).map((r) => r.key);
  btnOf(drawTree(), '恢复默认').props.onClick();
  const t = drawTree();
  assert.deepEqual(rowsOf(t).map((_, i) => nameOf(t, i)), ['审核', '执行'], '恢复默认：内置岗位填回表格');
  // 整表重挂：每一行换一个新的本地键。键没换的话，同一个位置上的行组件被复用，交代框的展开态沿用上一个岗位的
  const keys = rowsOf(t).map((r) => r.key);
  assert.equal(keys.length, 2);
  assert.ok(keys.every((k) => !keysBefore.includes(k)), '恢复默认：每一行的本地键都是新的');
  assert.equal(new Set(keys).size, 2, '新键各不相同');
  btnOf(drawTree(), '恢复默认').props.onClick();
  const again = rowsOf(drawTree()).map((r) => r.key);
  assert.ok(again.every((k) => !keys.includes(k) && !keysBefore.includes(k)), '再点一次：又全部换新键');
  assert.equal(st.closed.length + st.saves.length, 0, '只填表格：不落定也不保存');
  btnOf(drawTree(), '保存').props.onClick();
  assert.deepEqual(st.saves.at(-1), [
    { name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '' },
    { name: '执行', archetype: 'worker', trigger: 'named', scheme: '', model: '', brief: '' },
  ], '保存收走的正是填回的这份');
  assert.equal(st.closed.at(-1), st.saves.at(-1), '没问题就落定');
  // 对照（变异）：恢复默认清空表格
  const Bad = await loadRig({ mutateEditor: ['defaults.map((p) => Object.assign({}, p, { _k: nextKey.current++ }))', '[]'] });
  const { props: bp } = rigProps({ posts: props.posts, defaults: props.defaults });
  const bdraw = drawer(Bad, bp);
  btnOf(bdraw(), '恢复默认').props.onClick();
  const bt = bdraw();
  assert.deepEqual(rowsOf(bt).map((_, i) => nameOf(bt, i)), [], '变异体：恢复默认清空了表格');
  // 对照（变异）：恢复默认不换本地键——填回的第一行还是键 0，行组件被复用
  const Stale = await loadRig({ mutateEditor: ['defaults.map((p) => Object.assign({}, p, { _k: nextKey.current++ }))', 'defaults'] });
  const { props: sp } = rigProps({ posts: props.posts, defaults: props.defaults });
  const sdraw = drawer(Stale, sp);
  btnOf(sdraw(), '恢复默认').props.onClick();
  assert.deepEqual(rowsOf(sdraw()).map((r) => r.key).slice(0, 1), keysBefore.slice(0, 1), '变异体：恢复默认后还是旧的本地键');
});

test('编辑器：保存先交宿主查——有问题不落定；没问题落定收集结果；取消交回空结果', async () => {
  const Comp = await loadRig();
  const { props, st } = rigProps({
    // 宿主的 onSave 照产品接线：rosterProblems 有问题就 false
    onSave: (posts) => { st.saves.push(posts); return MODEL.rosterProblems(posts).length === 0; },
  });
  const drawTree = drawer(Comp, props);
  cellOf(rowsOf(drawTree())[0], 'name').props.onChange({ target: { value: '   ' } });
  btnOf(drawTree(), '保存').props.onClick();
  assert.equal(st.saves.length, 1, '保存先交宿主查一遍');
  assert.equal(st.closed.length, 0, '有问题：不落定（弹窗不关）');
  cellOf(rowsOf(drawTree())[0], 'name').props.onChange({ target: { value: '审核' } });
  btnOf(drawTree(), '保存').props.onClick();
  assert.deepEqual(st.closed.at(-1),
    [{ name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '' }],
    '没问题：落定收集结果（空白去掉后的岗位列表）');
  btnOf(drawTree(), '取消').props.onClick();
  assert.deepEqual(st.closed.at(-1), null, '取消 = 交回空结果');
  // 对照（变异）两处：不查也落定（有问题照样关）；取消不交回
  const NoCheck = await loadRig({ mutateEditor: ['if (onSave(posts)) onClose(posts);', 'onClose(posts);'] });
  const { props: np, st: nst } = rigProps({
    onSave: (posts) => { nst.saves.push(posts); return MODEL.rosterProblems(posts).length === 0; },
  });
  const ndraw = drawer(NoCheck, np);
  cellOf(rowsOf(ndraw())[0], 'name').props.onChange({ target: { value: '   ' } });
  btnOf(ndraw(), '保存').props.onClick();
  assert.equal(nst.closed.length, 1, '变异体：有问题也落定（弹窗关了）');
  const Mute = await loadRig({ mutateEditor: ['() => onClose(null)', '() => {}'] });
  const { props: mp, st: mst } = rigProps({});
  const mdraw = drawer(Mute, mp);
  btnOf(mdraw(), '取消').props.onClick();
  assert.deepEqual(mst.closed, [], '变异体：取消不交回空结果');
});

test('编辑器：删行只动表格——少一行、不落定', async () => {
  const Comp = await loadRig();
  const { props, st } = rigProps({
    posts: MODEL.rosterInit([{ name: '审核', archetype: 'reviewer', trigger: 'task' },
      { name: '执行', archetype: 'worker', trigger: 'named' }], ARCHS),
  });
  const drawTree = drawer(Comp, props);
  walk(rowsOf(drawTree())[1], (n) => n.props['data-roster-del'] === true)[0].props.onClick();
  const t = drawTree();
  assert.deepEqual(rowsOf(t).map((_, i) => nameOf(t, i)), ['审核'], '删行只动表格');
  assert.equal(st.closed.length + st.saves.length, 0, '不落定也不保存');
  // 对照（变异）：删行删成了清空
  const Bad = await loadRig({ mutateEditor: ['(_, at) => at !== i', '(_, at) => false'] });
  const { props: bp } = rigProps({ posts: props.posts });
  const bdraw = drawer(Bad, bp);
  walk(rowsOf(bdraw())[1], (n) => n.props['data-roster-del'] === true)[0].props.onClick();
  assert.equal(rowsOf(bdraw()).length, 0, '变异体：删一行删成了清空');
});

// ============================================================
// 四、接线：源码钉 + 真跑 openTeamRoster
// ============================================================

test('接线：只读编队与模型表、只写编队这两个接口；不碰任务板的工具接口；rosterLabel 从 roster-model 转出', () => {
  const urls = [...TEAM_SRC.matchAll(/fetch\('([^']+)'/g)].map((m) => m[1]);
  assert.deepEqual([...new Set(urls)].sort(), ['/api/harness/models', '/api/harness/team/roster']);
  assert.ok(!/team\/call|team\/poll|interrupt|\/send/.test(TEAM_SRC), '编队弹窗不碰任务板的工具接口');
  assert.equal(TEAM.rosterLabel, MODEL.rosterLabel, 'rosterLabel 就是 roster-model.js 的那份');
  // 对照（变异）：模型表不读了——接口集合少一家
  const burls = [...mutant(TEAM_SRC, "try { models = await (await fetch('/api/harness/models')).json(); } catch (_) {}", '')
    .matchAll(/fetch\('([^']+)'/g)].map((m) => m[1]);
  assert.notDeepEqual([...new Set(burls)].sort(), ['/api/harness/models', '/api/harness/team/roster'],
    '变异体：模型表不读了，钉要报');
});

/** 真跑 openTeamRoster：fetch 打桩（记下每次调用），openModal 的桩在 log.modal 里，可以驱动它的 promise。 */
async function openRoster(rig, mod = TEAM) {
  const log = globalThis.__rsLog;
  log.banners.length = 0; log.modal.length = 0; log.forgets.length = 0;
  const oldFetch = globalThis.fetch;
  const calls = [];
  globalThis.fetch = (url, opts) => {
    calls.push({ url: String(url), method: (opts && opts.method) || 'GET', body: opts && opts.body });
    const u = String(url);
    if (u.includes('/api/harness/team/roster')) return Promise.resolve({ json: async () => rig.roster });
    if (u.includes('/api/harness/models')) return Promise.resolve({ json: async () => rig.models });
    return Promise.resolve({ json: async () => ({ ok: false, err: '意外的接口 ' + u }) });
  };
  const p = mod.openTeamRoster();
  await tick();
  await tick();
  return {
    log, calls, p,
    post: () => calls.find((c) => c.method === 'POST'),
    restore: () => { globalThis.fetch = oldFetch; },
  };
}
const NORMAL = () => ({
  roster: { ok: true, posts: [{ id: 'a', name: '审核', archetype: 'reviewer', trigger: 'task' }],
    defaults: [{ name: '审核', archetype: 'reviewer', trigger: 'task' }], archetypes: ARCHS },
  models: { groups: GROUPS },
});
const GOOD_POSTS = [{ name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '' }];

test('接线真跑：先读后写、只碰两个接口、编辑器拿到的 props 是编辑中的岗位；onSave false 不关；保存成功才 POST', async (t) => {
  const r = await openRoster(NORMAL());
  t.after(() => r.restore());
  assert.deepEqual(r.calls.map((c) => [c.method, c.url]),
    [['GET', '/api/harness/team/roster'], ['GET', '/api/harness/models']], '先读编队再读模型表，全程没有写');
  assert.deepEqual([...new Set(r.calls.map((c) => c.url))].sort(),
    ['/api/harness/models', '/api/harness/team/roster'], '只碰这两个接口');
  const m = r.log.modal[0];
  assert.ok(m, '开了编辑器');
  assert.equal(m.Content, POP.RosterEditor, '内容就是 RosterEditor');
  assert.ok(m.host.__hgWrapStub, '遮罩挂会话页根（nodes.wrap）');
  assert.equal(m.focus, '[data-r="name"]', '焦点放进岗位名那一格');
  assert.deepEqual(m.props.groups, GROUPS);
  assert.deepEqual(m.props.archetypes, ARCHS);
  // posts / defaults 是 rosterInit 出来的：带本地键、缺的补了缺省
  assert.deepEqual(m.props.posts, [
    { id: 'a', name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '', resolved: null, _k: 0 }]);
  assert.deepEqual(m.props.defaults, [
    { id: '', name: '审核', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '', resolved: null, _k: 0 }]);
  // onSave false：宿主当场提示第一处，编辑器不落定（不关）、还不写
  assert.equal(m.props.onSave([{ name: '   ', archetype: 'reviewer', trigger: 'task', scheme: '', model: '', brief: '' }]), false);
  assert.ok(r.log.banners.at(-1)[0].includes('还没起名字'), '有问题说出第一处');
  assert.equal(m.promise.settled, false, 'onSave false：编辑器不落定（不关）');
  assert.equal(r.post(), undefined, '还没写');
  // onSave true → 落定 → POST 编队、清 @ 候选缓存、报成功
  assert.equal(m.props.onSave(GOOD_POSTS), true);
  m.promise.settle(GOOD_POSTS);
  await r.p;
  assert.deepEqual([r.post().url, r.post().body],
    ['/api/harness/team/roster', JSON.stringify({ posts: GOOD_POSTS })], '保存成功才 POST，整份岗位表发过去');
  assert.equal(r.log.forgets.length, 1, '@ 候选缓存清掉（里面还是旧岗位表）');
  assert.ok(r.log.banners.at(-1)[0].startsWith('编队已保存'), '成功有话');
});

test('接线真跑：读不到编队不开编辑器；取消不写', async (t) => {
  // 读不到：banner 说原因、不开编辑器、不写
  const r = await openRoster({ roster: { ok: false, err: '后端炸了' }, models: { groups: [] } });
  t.after(() => r.restore());
  assert.equal(r.log.modal.length, 0, '读不到编队不开编辑器');
  assert.deepEqual(r.log.banners.at(-1), ['后端炸了', 3000, true]);
  assert.equal(r.post(), undefined, '不写');
  // 取消：交回空结果，不写
  const c = await openRoster(NORMAL());
  t.after(() => c.restore());
  c.log.modal[0].promise.settle(null);
  await c.p;
  assert.equal(c.post(), undefined, '取消不写');
  assert.equal(c.log.forgets.length, 0, '取消不清缓存');
  // 对照（变异）两处：读不到也开（ok:false 的编队照样画）；取消也往下写
  const OpenAnyway = await badTeam('if (!j || !j.ok) {', 'if (!j) {');
  const o = await openRoster({
    roster: { ok: false, err: '后端炸了', posts: [{ name: '审核', archetype: 'reviewer', trigger: 'task' }], archetypes: ARCHS },
    models: { groups: [] },
  }, OpenAnyway);
  t.after(() => o.restore());
  assert.equal(o.log.modal.length, 1, '变异体：ok:false 的编队也开了编辑器');
  const WriteAnyway = await badTeam('if (!saved) return;', '');
  const w = await openRoster(NORMAL(), WriteAnyway);
  t.after(() => w.restore());
  w.log.modal[0].promise.settle(null);
  await w.p;
  assert.equal(w.post().method, 'POST', '变异体：取消也往下写');
});

// ============================================================
// 五、样式（样式没改：断言照旧；「一行的结构」从渲染组件后的 HTML 里数）
// ============================================================

test('样式：一行六个格子、交代与原因各占一整行；收起的交代框真的不显示', () => {
  const row = CSS.match(/\.hg-roster-head, \.hg-roster-row \{[^}]*\}/);
  assert.ok(row, '找不到行样式');
  assert.match(row[0], /grid-template-columns: 118px 92px 104px minmax\(0, 1fr\) minmax\(0, 1fr\) 78px;/);
  assert.match(CSS, /\.hg-roster-why \{ grid-column: 1 \/ -1;/);
  assert.match(CSS, /\.hg-roster-brief \{ grid-column: 1 \/ -1; display: block;/);
  // 类上写了 display，会盖过 hidden 属性自带的那条：不自己收掉，交代框就一直摊开着
  assert.match(CSS, /\.hg-roster-brief\[hidden\] \{ display: none; \}/);
  assert.match(CSS, /\.hg-roster-row\.bad \{ background:/, '配不了的行有底色');
  assert.match(CSS, /\.hg-modal\.hg-modal-cfg\.hg-roster \{ width: 780px; \}/, '六个格子比通用弹窗宽');
  assert.match(CSS, /\.hg-team-seat \{ flex: none; font-size: 10px;/);
  // 一行第一排的格子数要等于列数：多一个少一个都会错位（渲染出来的 bad 行里数）
  const html = draw(MODEL.rosterInit([{ scheme: '方案A', model: 'm-a', resolved: { ok: false, why: 'x' } }], ARCHS));
  const firstRow = html.slice(html.indexOf('hg-roster-row bad'), html.indexOf('hg-roster-why'));
  const cells = (firstRow.match(/<(input|select|span class="hg-roster-(?:follow|ops)")/g) || []).length;
  assert.equal(cells, 6, '第一排：岗位名、原型、触发、方案、模型（或「跟负责人」）、操作');
  assert.equal((row[0].match(/118px|92px|104px|minmax|78px/g) || []).length, 6, '列数与格子数要对上，多一个少一个都会错位');
});
