// 会话列表侧栏（React 化之后的第 3 块）：搜索框与列表由 composer/side.jsx 的组件画，值取自界面状态仓库
// （base.js 的 _UI：sessions、sid、sideKw）；分组、筛选、折叠记在 composer/side-model.js（纯函数）；重命名 / 删除两个
// 动作在 sidelist.js。
//
// 分三层测，每条带变异对照（把源码改坏一处，断言必须红）：
//   · side-model.js（零 import）：直接加载，分组、搜索、折叠的键
//   · 组件：对着样本渲染成 HTML 串（helpers/react-server.mjs），量组头、会话卡画出来是什么样；
//     后端来的值（会话标题、目录、模型、方案名——源头是用户输入与配置）一律当文本画
//   · 动作与接线：sidelist.js 的删除 / 重命名真跑（确认框、会话模块换成替身，记调用）；点击之后做什么读源码钉住
//     （工程里没有真 DOM，组件的点击在浏览器里验）
// 不写盘、不联网、不碰界面。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { loadSource, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';
import { EVIL, RAW, asText, check, selfCheck } from './helpers/html-check.mjs';

const read = (rel) => fs.readFileSync(new URL('../../web/js/' + rel, import.meta.url), 'utf8');
const SIDE_JSX = read('harness/composer/side.jsx');
const SIDE_JS = read('harness/composer/side.js');
const SIDE_MODEL = read('harness/composer/side-model.js');
const SIDELIST = read('harness/sidelist.js');
const SHELL = read('harness/shell.js');
const FRAME = read('harness/page/frame.jsx');
const MAIN = read('harness/main.js');
const CHAT = read('harness/chatctl.js');

// 会话模块顶层要一整条界面的链：换成只带「调用记录」的替身（侧栏用到它四个入口；方案徽章照样本字段回话）
const LOG = 'const log = (x) => (globalThis.__sideLog = globalThis.__sideLog || []).push(x);\n';
stubWeb('harness/sessions.js', LOG
  + 'export function schemeBadge(s) { return s && s.scheme ? { lbl: s.scheme, near: !!s.near, tip: "方案：" + s.scheme } : null; }\n'
  + 'export function switchTo(sid) { log(["switchTo", sid]); }\n'
  + 'export function dropSessionRecords(sid) { log(["dropSessionRecords", sid]); }\n'
  + 'export function refreshSessions() { log(["refreshSessions"]); }\n');
stubWeb('harness/modal.js', LOG
  + 'export function hgConfirm(...a) { log(["confirm", ...a.slice(0, 2)]); return Promise.resolve(globalThis.__sideConfirm);\n}\n'
  + 'export function hgPrompt(...a) { log(["prompt", ...a]); return Promise.resolve(globalThis.__sidePrompt);\n}\n');

stubWeb('core/util.js', LOG + 'export function showBanner(msg, ms, err) { log(["banner", msg, ms, !!err]); }\n');
const { createElement } = await import('react');
const render = await serverRenderer();
const { createStore } = await web('core/store.js');
const MODEL = await web('harness/composer/side-model.js');
const { sideGroups, closedGrps, setGrpClosed } = MODEL;
const PANE = await web('harness/composer/side.js');
const { sessionDelete, sessionRename } = await web('harness/sidelist.js');
const { _HG } = await web('harness/base.js');

/** 改坏一处源码；没命中就说明对照自己失效了。 */
function spoil(src, from, to) {
  const bad = src.replace(from, to);
  assert.notEqual(bad, src, '变异没有命中：' + String(from).slice(0, 60));
  return bad;
}
const badModel = (from, to) => loadSource(spoil(SIDE_MODEL, from, to) + '\n// ' + Math.random() + '\n', 'harness/composer/side-model.js');
const badSide = (from, to) => loadSource(spoil(SIDE_JS, from, to) + '\n// ' + Math.random() + '\n', 'harness/composer/side.js');
/** 从函数头切到同一个缩进的右花括号。 */
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}
const sids = (groups) => groups.flatMap(([, g]) => g.items.map((s) => s.sid));

/** 假的 localStorage，归这一条用例（结束前把全局还原）。 */
function fakeStorage(t) {
  const m = new Map();
  const saved = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  const ls = {
    get length() { return m.size; },
    key: (i) => [...m.keys()][i] ?? null,
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => { m.set(String(k), String(v)); },
    removeItem: (k) => { m.delete(k); },
    keys: () => [...m.keys()],
  };
  Object.defineProperty(globalThis, 'localStorage', { value: ls, configurable: true, writable: true });
  t.after(() => {
    if (saved) Object.defineProperty(globalThis, 'localStorage', saved);
    else delete globalThis.localStorage;
  });
  return ls;
}
/** 把全局的 fetch 换成只记调用的（结束前还原）。 */
function fakeFetch(t) {
  const calls = [];
  const real = globalThis.fetch;
  // 后端回 {ok:true}；用例要模拟失败就把 globalThis.__sideReply 设成 {ok:false, err:…} 或抛错的函数
  globalThis.fetch = async (url, init) => {
    calls.push([url, JSON.parse(init.body), init.method, init.headers['Content-Type']]);
    const rep = globalThis.__sideReply;
    if (typeof rep === 'function') return rep();
    return { json: async () => (rep === undefined ? { ok: true } : rep) };
  };
  t.after(() => { globalThis.fetch = real; globalThis.__sideReply = undefined; });
  return calls;
}

// ---- 分组与筛选（side-model.js） ----

test('sideGroups：按项目目录的最后一段分组，组内按最近活跃、组按组里最近的那个排；不改传进来的列表', async () => {
  const list = [
    { sid: 'a', title: '甲', cwd: 'D:\\work\\alpha', last_active: 10 },
    { sid: 'b', title: '乙', cwd: 'D:\\work\\beta', last_active: 50 },
    { sid: 'c', title: '丙', cwd: '/home/u/alpha/', last_active: 30 },
    { sid: 'f', title: '己', cwd: 'D:\\', last_active: 1 },
    { sid: 'd', title: '丁', cwd: '', last_active: 5 },
    { sid: 'e', title: '戊', cwd: 'D:\\work\\beta', last_active: 20 },
  ];
  const before = JSON.stringify(list);
  const g = sideGroups(list, '');
  assert.deepEqual(g.map(([name]) => name), ['beta', 'alpha', '~', 'D:'],
    '目录分隔符两种都认、末尾的那个不算一段；没有目录的进 ~；盘符根目录自成一组');
  assert.deepEqual(g.map(([, x]) => x.items.map((s) => s.sid)), [['b', 'e'], ['c', 'a'], ['d'], ['f']], '组内最近的在上');
  assert.deepEqual(g.map(([, x]) => x.latest), [50, 30, 5, 1], '组的活跃时刻 = 组里最大的那个');
  assert.equal(g[0][1].cwd, 'D:\\work\\beta', '组头悬浮提示用组里第一个的完整目录');
  assert.equal(JSON.stringify(list), before, '不改传进来的列表与其中每一项');
  assert.deepEqual(sids(sideGroups([{ sid: 'x', cwd: 'p' }, { sid: 'y', cwd: 'p', last_active: 1 }, { sid: 'z', cwd: 'p' }], '')),
    ['y', 'x', 'z'], '没有活跃时刻的排在后面，彼此保持先来后到');
  // 对照（变异）：排序方向颠倒，组内、组间各一处
  const inGroup = (await badModel('g.items.sort((a, b) => (isCur(b) ? 1 : 0) - (isCur(a) ? 1 : 0) || keyOf(b) - keyOf(a));',
    'g.items.sort((a, b) => (isCur(b) ? 1 : 0) - (isCur(a) ? 1 : 0) || keyOf(a) - keyOf(b));')).sideGroups;
  assert.deepEqual(sids(inGroup(list, '')), ['e', 'b', 'a', 'c', 'd', 'f'], '变异体：组内最早的在上');
  const between = (await badModel('return [...groups.entries()].sort((a, b) => ((curGrp(b[1]) ? 1 : 0) - (curGrp(a[1]) ? 1 : 0)) ||\n    (keyOf(b[1].items[0]) - keyOf(a[1].items[0])))',
    'return [...groups.entries()].sort((a, b) => ((curGrp(b[1]) ? 1 : 0) - (curGrp(a[1]) ? 1 : 0)) ||\n    (keyOf(a[1].items[0]) - keyOf(b[1].items[0])))')).sideGroups;
  assert.deepEqual(between(list, '').map(([name]) => name), ['D:', '~', 'alpha', 'beta'], '变异体：组间最早的在前');
  // 对照（变异）：末尾的分隔符又算一段（存量写法）——盘符根目录掉进 ~
  const tail = (await badModel("String(s.cwd || '').replace(/[\\\\/]+$/, '').split(/[\\\\/]/).pop() || '~'",
    "String(s.cwd || '').split(/[\\\\/]/).pop() || '~'")).sideGroups;
  assert.deepEqual(tail(list, '').map(([name]) => name), ['beta', '~', 'alpha'], '变异体：盘符根目录、末尾带斜杠的都掉进「没有目录」');
  assert.deepEqual(sids(tail(list, '')), ['b', 'e', 'c', 'd', 'f', 'a'], '变异体：~ 组里混进了有目录的会话（丙、己）');
});

test('sideGroups：当前会话永远置顶（所在组排最前、组内排第一）；在跑的会话按本轮起跑时刻排——busy 时 last_active 每拍都变也不换位', async () => {
  // 用户要求「用户焦点的永远置顶，活跃会话保持排序，不要来回跳」：同一组里两个在跑的会话，last_active 随每行输出刷新，
  // 排序若不看 busy_since，两拍之间就会互换位置（截图里的「迭代 / react批次实现」）
  const list = [
    { sid: 'runA', title: '甲', cwd: 'D:\\w\\p', busy: true, busy_since: 100, last_active: 900 },
    { sid: 'runB', title: '乙', cwd: 'D:\\w\\p', busy: true, busy_since: 200, last_active: 500 },
    { sid: 'idle1', title: '丙', cwd: 'D:\\w\\p', last_active: 300 },
    { sid: 'foc', title: '丁', cwd: 'D:\\w\\q', last_active: 1 },
  ];
  assert.deepEqual(sideGroups(list, '', null, 'foc').map(([n]) => n), ['q', 'p'], '当前会话所在组置顶');
  assert.deepEqual(sids(sideGroups(list, '', null, 'foc')), ['foc', 'runB', 'runA', 'idle1'], '当前会话在组内也置顶；其余按排序键（在跑的看起跑时刻）');
  assert.deepEqual(sids(sideGroups(list, '', null, 'runA')), ['runA', 'runB', 'idle1', 'foc'], '换一个当前会话：它到组内第一，所在组排最前');
  // 下一拍：在跑的两个会话 last_active 都刷新了、交叉了——顺序不变
  const tick = list.map((s) => (s.busy ? { ...s, last_active: s.sid === 'runA' ? 600 : 2000 } : s));
  assert.deepEqual(sids(sideGroups(tick, '', null, null)), ['runB', 'runA', 'idle1', 'foc'], '在跑的按起跑时刻排，不随 last_active 跳动');
  // 跑完空闲之后按 last_active 排：runA 900 > runB 500
  const done = list.map((s) => ({ ...s, busy: false }));
  assert.deepEqual(sids(sideGroups(done, '', null, null)), ['runA', 'runB', 'idle1', 'foc'], '空闲的按 last_active 排');
  // 对照（变异）：排序键直接用 last_active → 在跑的两个会话随刷新换位
  const byActive = (await badModel("return (s.busy ? 1e15 : 0) + (s.busy ? (s.busy_since || s.last_active || 0) : (s.last_active || 0));",
    "return s.last_active || 0;")).sideGroups;
  assert.deepEqual(sids(byActive(list, '', null, null)), ['runA', 'runB', 'idle1', 'foc']);
  assert.notDeepEqual(sids(byActive(tick, '', null, null)), sids(byActive(list, '', null, null)), '变异体：在跑的会话随 last_active 刷新换位');
  // 对照（变异）：当前会话不置顶 → 在组内按排序键排
  const noPin = (await badModel('const isCur = (s) => !!cur && s.sid === cur;', 'const isCur = (s) => false;')).sideGroups;
  assert.deepEqual(sids(noPin(list, '', null, 'foc')), ['runB', 'runA', 'idle1', 'foc'], '变异体：当前会话不置顶');
  // 对照（变异）：组间不置顶 → 当前会话所在组排后面
  const noGrp = (await badModel('((curGrp(b[1]) ? 1 : 0) - (curGrp(a[1]) ? 1 : 0)) ||', '')).sideGroups;
  assert.deepEqual(noGrp(list, '', null, 'foc').map(([n]) => n), ['p', 'q'], '变异体：当前会话所在组不置顶');
});

test('sideGroups：搜索按标题与目录筛、不分大小写、脏输入不抛；回放旧数据带 team_root 的会话照列（成员会话隐藏随团队机制退役）', async () => {
  const list = [
    { sid: 'L', title: '开发', cwd: 'D:\\p' },
    { sid: 'M1', title: 'worker#1', cwd: 'D:\\p', team_root: 'L' },
    { sid: 'N', title: 'Notebook', cwd: 'D:\\docs\\Notes' },
    { sid: 'Z', title: '零', cwd: 'D:\\docs\\零碎' },
  ];
  assert.deepEqual(sids(sideGroups(list, '')), ['L', 'M1', 'N', 'Z'], '带 team_root 的会话也在列表里——没有 tab 条替它露面了');
  assert.deepEqual(sids(sideGroups(list, 'note')), ['N'], '标题不分大小写');
  assert.deepEqual(sids(sideGroups(list, 'NOTE')), ['N'], '大写去搜小写的标题');
  assert.deepEqual(sids(sideGroups(list, '  NOTES ')), ['N'], '目录也能搜；首尾的空白不算');
  assert.deepEqual(sids(sideGroups(list, 'docs')), ['N', 'Z'], '目录的一部分');
  assert.deepEqual(sids(sideGroups(list, '零碎')), ['Z'], '中文照常');
  assert.deepEqual(sideGroups(list, '没有的'), [], '没有匹配就是空');
  assert.deepEqual(sids(sideGroups(list, '   ')), ['L', 'M1', 'N', 'Z'], '只有空白 = 没搜');
  assert.deepEqual([sideGroups(null, ''), sideGroups(undefined, 'x'), sideGroups('abc', ''), sideGroups([], '')], [[], [], [], []]);
  assert.deepEqual(sids(sideGroups([null, undefined, false, 0, '', { sid: 'ok', title: null, cwd: null }, { sid: 'bad', title: {}, cwd: [] }], '')),
    ['ok', 'bad'], '假值的条目跳过；字段的脏值不抛');
  // 对照（变异）
  const hidden = (await badModel('!!s && (!k ||', '!!s && !s.team_root && (!k ||')).sideGroups;
  assert.deepEqual(sids(hidden(list, '')), ['L', 'N', 'Z'], '变异体：带 team_root 的会话又被藏起来');
  assert.deepEqual(sids(hidden(list, 'worker')), [], '变异体：搜它的名字也搜不到');
  assert.equal(read('harness/composer/side-model.js').includes('team_root'), false, '分组那头不再看 team_root');
  const cased = (await badModel("const k = String(kw || '').trim().toLowerCase();", "const k = String(kw || '').trim();")).sideGroups;
  assert.deepEqual(sids(cased(list, 'NOTE')), [], '变异体：搜索分了大小写');
  const keepSpace = (await badModel("const k = String(kw || '').trim().toLowerCase();", "const k = String(kw || '').toLowerCase();")).sideGroups;
  assert.deepEqual(sids(keepSpace(list, ' notes ')), [], '变异体：首尾空白被当成要搜的字');
  const titleOnly = (await badModel("String(s.title || '').toLowerCase().includes(k) || String(s.cwd || '').toLowerCase().includes(k)",
    "String(s.title || '').toLowerCase().includes(k)")).sideGroups;
  assert.deepEqual(sids(titleOnly(list, 'docs')), [], '变异体：目录搜不到');
});

test('折叠记在 localStorage：键带着项目名，只认自家的键且值为 1 的；取消折叠就删键；存不了读不了（隐私模式）都不抛', async (t) => {
  const ls = fakeStorage(t);
  setGrpClosed('alpha', true);
  setGrpClosed('b:eta', true);
  assert.deepEqual(ls.keys().sort(), ['hg-grp:alpha:closed', 'hg-grp:b:eta:closed'], '键的形状：项目名夹在中间（名字里带冒号也行）');
  assert.deepEqual([...closedGrps()].sort(), ['alpha', 'b:eta']);
  ls.setItem('hg-grp:gamma:closed', '0');        // 值不是 1
  ls.setItem('hg-grp:delta', '1');               // 没有后缀：不是这个用的
  ls.setItem('other:hg-grp:x:closed', '1');      // 不是自家的前缀
  ls.setItem('hg-grp:', '1');                    // 空名字
  assert.deepEqual([...closedGrps()].sort(), ['alpha', 'b:eta'], '别家的键、值不对的都不算');
  setGrpClosed('alpha', false);
  assert.deepEqual(ls.keys().sort(), ['hg-grp:', 'hg-grp:b:eta:closed', 'hg-grp:delta', 'hg-grp:gamma:closed', 'other:hg-grp:x:closed'],
    '取消折叠是把键删掉，不是写 0');
  assert.deepEqual([...closedGrps()], ['b:eta']);
  // 存不了、读不了：吞掉，列表照常（全展开）
  globalThis.localStorage = { get length() { throw new Error('denied'); }, setItem() { throw new Error('denied'); }, removeItem() { throw new Error('denied'); } };
  assert.deepEqual([...closedGrps()], []);
  assert.doesNotThrow(() => { setGrpClosed('x', true); setGrpClosed('x', false); });
  delete globalThis.localStorage;
  assert.deepEqual([...closedGrps()], [], '根本没有 localStorage：同样不抛');
  // 对照（变异）：值不看、照单全收
  const anyVal = (await badModel(" && localStorage.getItem(key) === '1'", '')).closedGrps;
  globalThis.localStorage = ls;
  assert.deepEqual([...anyVal()].sort(), ['b:eta', 'gamma'], '变异体：值为 0 的也算折叠着（alpha 已展开、x 不是自家的键）');
});

// ---- 组件画出来是什么样 ----

const NOW = 1790000000000;
const S = (sid, title, cwd, extra = {}) => ({ sid, title, cwd, last_active: 0, ...extra });
const LIST = [
  S('a', '甲', 'D:\\work\\alpha', { last_active: NOW - 5 * 60e3 }),
  S('b', '乙', 'D:\\work\\beta', { last_active: NOW - 30e3, busy: true }),
  S('c', '', 'D:\\work\\beta', { last_active: NOW - 3 * 3600e3 }),
  S('d', '丁', 'D:\\work\\beta', { last_active: NOW - 2 * 86400e3, model: 'glm-4', scheme: 'Big', near: true, ask_pending: true }),
  S('e', '戊', 'D:\\work\\beta', { last_active: NOW - 40 * 86400e3, scheme: 'Fast' }),
  S('m', 'worker#1', 'D:\\work\\beta', { team_root: 'a' }),
];
// ready：后端就绪了没有（界面状态里的 sessionsReady）——没就绪时空清单写「正在连接…」，默认当就绪
const drawList = (mod, sessions, sid, kw, ready = true) =>
  render(createElement(mod.SideList, { store: createStore({ sessions, sid, sideKw: kw || '', sessionsReady: ready }) }));
const drawSearch = (mod, kw) => render(createElement(mod.SideSearch, { store: createStore({ sideKw: kw }) }));
const heads = (html) => [...html.matchAll(/<div class="(hg-grp[^"]*)" data-grp="([^"]*)" title="([^"]*)">([\s\S]*?)<\/div>/g)]
  .map((m) => ({ cls: m[1], grp: m[2], cwd: m[3], body: m[4] }));
const cards = (html) => [...html.matchAll(/<div class="(hg-item[^"]*)" data-sid="([^"]*)" title="([^"]*)">([\s\S]*?)<\/div><\/div>/g)]
  .map((m) => ({ cls: m[1], sid: m[2], title: m[3], body: m[4] }));
const texts = (html, re) => [...html.matchAll(re)].map((m) => m[1]);
const spans = (body) => [...body.matchAll(/<span class="([^"]*)"(?: title="([^"]*)")?>([^<]*)<\/span>/g)].map((m) => [m[1], m[2] ?? '', m[3]]);
const freeze = (t) => { t.mock.timers.enable({ apis: ['Date'] }); t.mock.timers.setTime(NOW); };

test('列表：没有会话写「暂无会话」；有就按组画——组头带组名、数量（多于一个才写）、忙的点、别处等回答的问号、相对时间', async (t) => {
  freeze(t);
  assert.equal(drawList(PANE, [], null, ''), '<div class="hg-list-empty">暂无会话</div>');
  const h = heads(drawList(PANE, LIST, 'a', ''));
  assert.deepEqual(h.map((x) => [x.grp, x.cls]), [['alpha', 'hg-grp active-grp'], ['beta', 'hg-grp']],
    '当前会话所在的组（alpha）置顶并带 active-grp，其余组按最近活跃排');
  assert.deepEqual(h.map((x) => x.cwd), ['D:\\work\\alpha', 'D:\\work\\beta'], '组头的悬浮提示是完整目录');
  assert.deepEqual(spans(h[1].body), [
    ['hg-grp-chev', '', '▸'], ['hg-grp-name', '', 'beta'], ['hg-grp-count', '', '5'],
    ['hg-item-busy', '回复中', '●'], ['hg-ask-pend', '有会话在等你回答', '?'], ['hg-grp-time', '', '刚刚']],
    'beta：五个会话（旧数据里带 team_root 的会话照列）、有在回复的、有别的会话在等回答、组里最近的是刚刚');
  assert.deepEqual(spans(h[0].body), [['hg-grp-chev', '', '▸'], ['hg-grp-name', '', 'alpha'], ['hg-grp-count', '', ''], ['hg-grp-time', '', '5 分钟前']],
    '只有一个会话的组不写数量');
  // 没有当前会话时：组按最近活跃排
  assert.deepEqual(heads(drawList(PANE, LIST, null, '')).map((x) => x.grp), ['beta', 'alpha'], '没有当前会话：组按最近活跃排');
  // 当前会话自己在等回答：组头不挂问号（提问卡就在眼前，再挂徽章是噪音）；别的会话在等回答才挂
  const onlyC = LIST.map((s) => ({ ...s, ask_pending: s.sid === 'c' }));
  assert.doesNotMatch(heads(drawList(PANE, onlyC, 'c', ''))[0].body, /hg-ask-pend/, '当前会话的等回答不算');
  assert.match(heads(drawList(PANE, onlyC, 'a', ''))[1].body, /<span class="hg-ask-pend" title="有会话在等你回答">\?<\/span>/,
    '停在别的会话上：挂');
  assert.match(heads(drawList(PANE, LIST, 'c', ''))[0].cls, /active-grp/);
  // 相对时间的几档
  const times = (html) => texts(html, /<span class="hg-grp-time">([^<]*)<\/span>/g);
  assert.deepEqual(times(drawList(PANE, [LIST[3]], null, '')), ['2 天前']);
  const old = new Date(NOW - 40 * 86400e3);
  assert.deepEqual(times(drawList(PANE, [LIST[4]], null, '')), [(old.getMonth() + 1) + '月' + old.getDate() + '日'], '超过一周写月-日');
  assert.deepEqual(times(drawList(PANE, [S('x', 'x', 'p')], null, '')), [''], '没有活跃时刻：空着');
  // 对照（变异）两处：只有一个会话的组也写数量；当前会话自己的等回答也挂问号
  const counted = await badSide('g.items.length > 1 ? g.items.length : ""', 'g.items.length');
  assert.equal(spans(heads(drawList(counted, LIST, 'a', ''))[0].body).find((x) => x[0] === 'hg-grp-count')[2], '1',
    '变异体：只有一个会话的组也写数量');
  const selfAsk = await badSide('s.ask_pending && s.sid !== cur', 's.ask_pending');
  assert.match(heads(drawList(selfAsk, onlyC, 'c', ''))[0].body, /hg-ask-pend/, '变异体：当前会话自己的等回答也挂问号');
});

test('会话卡：当前的高亮、在回复的带转圈、空标题写「新会话」、别处的会话在等回答挂「待答」；模型与方案徽章；重命名 / 删除两颗钮', async (t) => {
  freeze(t);
  const c = cards(drawList(PANE, LIST, 'c', ''));
  assert.deepEqual(c.map((x) => [x.sid, x.cls]), [
    ['c', 'hg-item active grp-child'], ['b', 'hg-item running grp-child'], ['d', 'hg-item grp-child'], ['e', 'hg-item grp-child'],
    ['m', 'hg-item grp-child'], ['a', 'hg-item grp-child']],
    '当前会话置顶；其余按最近活跃排；当前会话带 active，在回复的带 running；旧数据里带 team_root 的会话照画（没有活跃时刻的排最后）');
  assert.deepEqual(c.map((x) => x.title), ['D:\\work\\beta · ', 'D:\\work\\beta · 乙', 'D:\\work\\beta · 丁', 'D:\\work\\beta · 戊',
    'D:\\work\\beta · worker#1', 'D:\\work\\alpha · 甲'],
    '卡片的悬浮提示：目录 · 标题');
  const titles = (body) => texts(body, /<span class="hg-item-title">([\s\S]*?)<\/span>/g);
  assert.ok(c[1].body.includes('<span class="hg-item-title"><span class="hg-item-run" title="回复中"></span>乙</span>'), '在回复的：标题前面一枚转圈');
  assert.equal(titles(c[0].body)[0], '新会话', '空标题写「新会话」');
  assert.deepEqual(texts(c[0].body, /<span class="hg-item-sub">([^<]*)/g), [''], '没有模型：副标题空着');
  assert.match(c[2].body, /<span class="hg-item-sub">glm-4<span class="hg-item-scheme diff" title="方案：Big"> ⇄Big<\/span><\/span>/,
    '模型 + 方案徽章；与当前方案只差一点事的带 ⇄');
  assert.match(c[3].body, /<span class="hg-item-sub"><span class="hg-item-scheme" title="方案：Fast"> Fast<\/span><\/span>/, '没有模型、别的方案');
  assert.match(c[2].body, /<span class="hg-ask-pend" title="该会话在等你回答，点击切换过去">待答<\/span>/, '等回答的会话（不是当前的）挂「待答」');
  assert.doesNotMatch(c[0].body, /待答/, '当前会话自己在等回答：不挂（提问卡就在眼前）');
  assert.doesNotMatch(c[1].body, /待答/, '不等回答的不挂');
  // 没有当前会话时：组内最近的在上
  assert.deepEqual(cards(drawList(PANE, LIST, null, '')).map((x) => x.sid), ['b', 'c', 'd', 'e', 'm', 'a'],
    '没有当前会话：组内最近的在上，旧数据里带 team_root 的会话也在');
  assert.match(drawList(PANE, LIST, 'c', ''), /data-sid="m"/, '带 team_root 的会话也有卡（点了能切回去）');
  // 重命名 / 删除：每张卡都有两颗，带着会话号（样式让它们悬停才露出）
  for (const x of c) {
    const acts = [...x.body.matchAll(/<button class="([^"]*)" data-act="([^"]*)" data-sid="([^"]*)" title="([^"]*)">([\s\S]*?)<\/button>/g)]
      .map((m) => [m[2], m[3], m[1], m[4], m[5]]);
    assert.deepEqual(acts.map((a) => a.slice(0, 4)), [['rename', x.sid, 'hg-item-act', '重命名'], ['del', x.sid, 'hg-item-act del', '删除会话']], x.sid);
    assert.match(acts[0][4], /^<svg[\s\S]*<\/svg>$/, '重命名是一枚图标');
    assert.equal(acts[1][4], '✕', '删除是一个纯文本的叉');
  }
  // 对照（变异）两处：空标题就空着；当前会话自己在等回答也挂「待答」
  const rawTitle = await badSide('s.title || "新会话"', 's.title');
  assert.equal(texts(cards(drawList(rawTitle, LIST, 'c', ''))[0].body, /<span class="hg-item-title">([\s\S]*?)<\/span>/g)[0], '',
    '变异体：空标题就空着');
  const meWaiting = LIST.map((x) => ({ ...x, ask_pending: x.sid === 'c' }));      // 当前会话 c 自己在等回答
  assert.doesNotMatch(cards(drawList(PANE, meWaiting, 'c', ''))[0].body, /待答/, '基准：当前会话自己的等回答不挂「待答」');
  const selfWait = await badSide('!!s.ask_pending && !active', '!!s.ask_pending');
  assert.match(cards(drawList(selfWait, meWaiting, 'c', ''))[0].body, /待答/, '变异体：当前会话自己在等回答也挂「待答」');
});

test('sideGroups：上一次分出来的组没变就原样交回去（同一个引用）——盯它的组件不重画；组里少了一个就换；上一次的结果是脏的也不抛', async () => {
  const list = [S('a', '甲', 'D:\\work\\alpha'), S('b', '乙', 'D:\\work\\beta', { last_active: 10 }), S('c', '丙', 'D:\\work\\beta')];
  const g0 = sideGroups(list, '');
  assert.deepEqual(g0.map(([name]) => name), ['beta', 'alpha'], 'beta 组里最近的会话更近：在前');
  const of = (groups, name) => groups.find(([n]) => n === name);
  const again = sideGroups(list, '', g0);
  assert.equal(of(again, 'beta'), of(g0, 'beta'), '同一份清单再分一次：那一条 [组名, 组] 就是上一次的');
  assert.equal(of(again, 'beta')[1], of(g0, 'beta')[1], '组对象也是上一次的');
  assert.equal(of(again, 'alpha'), of(g0, 'alpha'), '每个组都这样');
  // 搜索词把另一个组筛掉：留下的那个组里还是同一批会话，沿用
  const only = sideGroups(list, 'beta', g0);
  assert.deepEqual(only.map(([name]) => name), ['beta']);
  assert.equal(only[0], of(g0, 'beta'), '组里留得下的会话没变：沿用');
  // 组里少了一个会话：这一组是新的；没变的那个组不受牵连
  const fewer = sideGroups([list[0], list[1]], '', g0);
  assert.notEqual(of(fewer, 'beta'), of(g0, 'beta'), '组里的会话变了：换');
  assert.notEqual(of(fewer, 'beta')[1], of(g0, 'beta')[1], '组对象也是新的');
  assert.equal(of(fewer, 'alpha'), of(g0, 'alpha'), '没变的组沿用');
  // 搜索词筛掉组里一半：留得下的不是同一批，这一组是新的
  const half = sideGroups(list, '乙', g0);
  assert.deepEqual(half.map(([name, g]) => [name, g.items.map((x) => x.sid)]), [['beta', ['b']]]);
  assert.notEqual(of(half, 'beta'), of(g0, 'beta'), '组里只剩一个：不是原来那一条');
  // 组名没变，但组里的会话换了一个对象（比如换了目录）：也算变
  const moved = sideGroups(list.map((x) => (x.sid === 'b' ? { ...x, cwd: 'E:\\work\\beta' } : x)), '', g0);
  assert.notEqual(of(moved, 'beta'), of(g0, 'beta'));
  assert.equal(of(moved, 'alpha'), of(g0, 'alpha'), '别的组不受牵连');
  // 没有上一次的结果（第一次分组）、上一次的结果是脏的：不抛，照常分
  assert.deepEqual(sids(sideGroups(list, '')), ['b', 'c', 'a']);
  assert.deepEqual(sids(sideGroups(list, '', undefined)), ['b', 'c', 'a']);
  assert.deepEqual(sids(sideGroups(list, '', null)), ['b', 'c', 'a']);
  assert.deepEqual(sideGroups(list, '', [null, 'x', [], ['alpha']]).map(([name]) => name), ['beta', 'alpha']);
  assert.deepEqual(sideGroups(list, '', [['beta', null], ['alpha', 'x']]).map(([name]) => name), ['beta', 'alpha']);
  // 对照（变异）两处：不沿用、每次都新建；组里的会话变了还交回旧的
  const noKeep = (await badModel('return old && sameGrp(old[1], g) ? old : [proj, g];', 'return [proj, g];')).sideGroups;
  assert.notEqual(of(noKeep(list, '', g0), 'beta'), of(g0, 'beta'), '变异体：没变的组也换新对象');
  const noCheck = (await badModel('return !!ai && a.cwd === g.cwd && ai.length === g.items.length && ai.every((x, i) => x === g.items[i]);',
    'return !!ai;')).sideGroups;
  assert.equal(of(noCheck([list[0], list[1]], '', g0), 'beta'), of(g0, 'beta'), '变异体：组里的会话变了还交回旧的');
});

test('列表：后端还没就绪（刚启动那几秒）写「正在连接…」，不写「暂无会话」；拿到过一回之后空清单才是「暂无会话」', async (t) => {
  freeze(t);
  assert.equal(drawList(PANE, [], null, '', false), '<div class="hg-list-empty">正在连接…</div>', '还没拿到过列表');
  assert.equal(drawList(PANE, [], null, '', true), '<div class="hg-list-empty">暂无会话</div>', '拿到过了、确实是空的');
  assert.equal(cards(drawList(PANE, LIST, 'a', '', false)).length, 6, '有没有拿到过不影响有会话时的画法');
  // 对照（变异）：不认就绪与否——刚启动那几秒写的是「暂无会话」，用过的人以为会话全没了
  const Bad = await badSide('return ready ? /* @__PURE__ */ jsx("div", { className: "hg-list-empty", children: "暂无会话" }) : /* @__PURE__ */ jsx("div", { className: "hg-list-empty", children: "正在连接…" });',
    'return /* @__PURE__ */ jsx("div", { className: "hg-list-empty", children: "暂无会话" });');
  assert.equal(drawList(Bad, [], null, '', false), '<div class="hg-list-empty">暂无会话</div>', '变异体：没就绪也写暂无会话');
});

test('列表跟着界面状态走：搜索词变了列表跟着筛；折叠的组只留组头、不画会话卡', async (t) => {
  freeze(t);
  const ls = fakeStorage(t);
  assert.deepEqual(cards(drawList(PANE, LIST, 'a', '丁')).map((x) => x.sid), ['d'], '搜「丁」只剩一张卡');
  assert.deepEqual(heads(drawList(PANE, LIST, 'a', '丁')).map((x) => x.grp), ['beta'], '只有还有会话的组才画');
  assert.equal(drawList(PANE, LIST, 'a', '没有的'), '<div class="hg-list-empty">暂无会话</div>', '搜不到也写「暂无会话」');
  setGrpClosed('beta', true);
  const shut = drawList(PANE, LIST, 'a', '');
  assert.deepEqual(heads(shut).map((x) => x.grp), ['alpha', 'beta'], '折叠的组头还在');
  assert.match(heads(shut)[1].cls, / closed/, '带 closed（样式把箭头转下来）');
  assert.deepEqual(cards(shut).map((x) => x.sid), ['a'], '折叠的组不画会话卡');
  assert.match(heads(shut)[1].body, /<span class="hg-item-busy"/, '组里的会话在回复：折叠了也看得见');
  assert.match(heads(shut)[1].body, /<span class="hg-ask-pend"/, '有别的会话在等回答：折叠了也看得见');
  ls.removeItem('hg-grp:beta:closed');
  assert.deepEqual(cards(drawList(PANE, LIST, 'a', '')).map((x) => x.sid), ['a', 'b', 'c', 'd', 'e', 'm'], '键删了就又展开');
  // 对照（变异）两处：折叠照样画卡片；搜索词不参与分组
  const always = await badSide('closed ? null : g.items.map((s) =>', 'g.items.map((s) =>');
  setGrpClosed('beta', true);
  assert.equal(cards(drawList(always, LIST, 'a', '')).length, 6, '变异体：折叠了卡片还在');
  setGrpClosed('beta', false);
  const noKw = await badSide('sideGroups(sessions, kw, seen.current, cur)', 'sideGroups(sessions, undefined, seen.current, cur)');
  assert.deepEqual(cards(drawList(noKw, LIST, 'a', '丁')).map((x) => x.sid), ['a', 'b', 'c', 'd', 'e', 'm'], '变异体：搜「丁」还是全列');
});

test('搜索框：值取自界面状态（sideKw），打字写回它', async () => {
  assert.equal(drawSearch(PANE, ''),
    '<input autocomplete="off" class="hg-search" data-hg-search="true" placeholder="搜索会话" spellCheck="false" name="hg_search" value=""/>');
  assert.match(drawSearch(PANE, 'a"b<c'), /value="a&quot;b&lt;c"\/>$/, '输入框里的字也当属性值转义');
  assert.match(SIDE_JSX, /<input autocomplete="off" className="hg-search" data-hg-search placeholder="搜索会话" spellCheck="false" name="hg_search"\n\s+ref=\{\(el\) => \{ searchEl = el; \}\} value=\{kw\}\n\s+onChange=\{\(e\) => \{ _HG\.sideKw = e\.currentTarget\.value; \}\} \/>/,
    '受控输入：值从仓库来，打字写回仓库（列表盯它）');
  assert.match(SIDE_JSX, /const kw = useUi\(store, 'sideKw'\);\n  const \[closed, setClosed\] = useState\(closedGrps\);/,
    '列表也盯搜索词；折叠状态在挂载那一刻读一次 localStorage');
  // 对照（变异）：输入框的值不是从仓库来的
  const hard = await badSide('value: kw,', 'value: kw + "x",');
  assert.notEqual(drawSearch(hard, ''), drawSearch(PANE, ''), '变异体：值是组件自己拼的');
});

test('渲染层：后端来的值（标题、目录、模型、方案名、会话号）一律当文本画；现成的 HTML 串只放铅笔图标', async () => {
  selfCheck(assert);
  const TAGS = ['div', 'span', 'button', 'svg'], ATTRS = ['class', 'data-grp', 'title', 'data-sid', 'data-act'];
  // 目录用不带斜杠的那一段脏串（组名取目录的最后一段）；标题、模型、方案名用整段
  const dirty = [S('s1', EVIL, 'D:\\proj-' + RAW, { model: EVIL, scheme: EVIL, near: true }), S(EVIL, EVIL, 'p', { last_active: 1 })];
  const strip = (html) => html.replace(/<svg[\s\S]*?<\/svg>/g, '<svg></svg>');
  const html = strip(drawList(PANE, dirty, 's1', ''));
  assert.ok(html.length > 300, '样本要真的画出东西来');
  assert.deepEqual(check(html, TAGS, ATTRS), [], '列表上出现了不是自己拼的东西');
  const E = asText(EVIL);
  const h = heads(html), c = cards(html);
  assert.deepEqual(h.map((x) => [x.grp, x.cwd]), [[asText('proj-' + RAW), asText('D:\\proj-' + RAW)], ['p', 'p']],
    '当前会话（s1）所在的组置顶；组名是目录的最后一段，悬浮提示是完整目录');
  assert.deepEqual(c.map((x) => [x.sid, x.title]), [['s1', asText('D:\\proj-' + RAW + ' · ' + EVIL)], [E, 'p · ' + E]], '会话号与卡片的悬浮提示');
  const card = c[0].body;                     // s1：标题、模型、方案名都是整段脏串
  assert.equal(texts(card, /<span class="hg-item-title">([^<]*)<\/span>/g)[0], E, '标题');
  assert.equal(texts(card, /<span class="hg-item-sub">([^<]*)/g)[0], E, '模型名');
  assert.ok(card.endsWith('<span class="hg-item-scheme diff" title="' + asText('方案：' + EVIL) + '"> ⇄' + E + '</span></span>'),
    '方案徽章：悬浮提示与文字都是那一段（文字前面是 ⇄）');
  assert.deepEqual(texts(c[1].body, /<button class="hg-item-act[^"]*" data-act="[^"]*" data-sid="([^"]*)"/g), [E, E], '两颗钮上的会话号');
  assert.ok(html.split(E).length - 1 >= 10, '转义后的原文出现的处数：' + (html.split(E).length - 1));
  assert.ok(!html.includes('&amp;amp;'), '没有哪处被转义两次');
  // 现成的 HTML 串只有一处：重命名那颗钮上的铅笔图标
  assert.deepEqual([...SIDE_JSX.matchAll(/dangerouslySetInnerHTML=\{\{ __html: ([^}]+) \}\}/g)].map((m) => m[1]), ['ICO.pencil']);
  for (const bad of ['innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(']) assert.ok(!SIDE_JSX.includes(bad), bad);
  // 对照（变异）三处放进 HTML 串：组名、方案徽章、拼进图标槽——判别必须逐处报出来
  for (const [what, from, to] of [
    ['组名', '{ className: "hg-grp-name", children: proj }', '{ className: "hg-grp-name", dangerouslySetInnerHTML: { __html: proj } }'],
    ['方案徽章', 'title: badge.tip, children: [\n            badge.near ? " ⇄" : " ",\n            badge.lbl\n          ]',
      'title: badge.tip, dangerouslySetInnerHTML: { __html: badge.lbl }'],
    ['拼进图标槽', '{ __html: ICO.pencil }', '{ __html: ICO.pencil + s.title }'],
  ]) {
    const bad = await badSide(from, to);
    const out = strip(drawList(bad, dirty, 's1', ''));
    assert.match(check(out, TAGS, ATTRS).join(), /标签 img/, what + '：判别没报——这一处没被测到');
  }
});

// ---- 点了之后做什么 ----

test('接线：点会话卡切过去；点组头折叠（不往外冒）；点重命名 / 删除不带着切会话；两个槽与搜索聚焦', () => {
  assert.match(SIDE_JSX, /title=\{\(s\.cwd \|\| ''\) \+ ' · ' \+ \(s\.title \|\| ''\)\} onClick=\{\(\) => switchTo\(s\.sid\)\}>/);
  assert.match(SIDE_JSX, /onClick=\{\(e\) => \{ e\.stopPropagation\(\); onToggle\(proj\); \}\}>/, '组头：折一下，不往外冒');
  assert.match(SIDE_JSX, /const stop = \(fn\) => \(e\) => \{ e\.stopPropagation\(\); fn\(\); \};/,
    '两颗钮各包一层：先拦住冒泡（卡片自己是「点了切过去」），再做事');
  assert.match(SIDE_JSX, /onClick=\{stop\(\(\) => sessionRename\(s\.sid\)\)\} dangerouslySetInnerHTML=\{\{ __html: ICO\.pencil \}\} \/>/);
  assert.match(SIDE_JSX, /onClick=\{stop\(\(\) => sessionDelete\(s\.sid\)\)\}>✕<\/button>/);
  assert.match(SIDE_JSX, /import \{ sessionDelete, sessionRename \} from '\.\.\/sidelist\.js';/);
  assert.match(SIDE_JSX, /import \{ schemeBadge, switchTo \} from '\.\.\/sessions\.js';/);
  // 槽在模板里，组件挂在槽里（值都取自界面状态仓库）
  assert.match(FRAME, /<div className="hg-search-wrap" data-hg-searchwrap><SideSearch store=\{store\} \/><\/div>\n\s+<div className="hg-sessions" data-hg-sessions><SideList store=\{store\} \/><\/div>/);
  // /resume：把焦点放进搜索框。节点是组件挂上时交出来的；面板没挂着就没有这个节点，什么都不做
  assert.match(CHAT, /focusSideSearch\(\);\n\s+showBanner\('点击左侧会话即可切换', 2200\);/);
  // 搜索聚焦只做一件事：有节点就把焦点放进去（有节点时真的调了 focus，在浏览器里验；这里钉的是「只认 searchEl、只调 focus」）
  const focus = cutFn(SIDE_JSX, 'export function focusSideSearch()');
  assert.match(focus, /if \(searchEl\) searchEl\.focus\(\);/, '有节点才聚焦');
  assert.equal((focus.match(/searchEl\.[a-zA-Z]+/g) || []).every((x) => x === 'searchEl.focus'), true, '除了聚焦不碰节点上别的');
  assert.doesNotThrow(() => PANE.focusSideSearch(), '面板没挂着：不抛');
  // 搜索框不再是模板里写死的那个节点（旧写法：输入框的值就是搜索词）
  assert.ok(!/_hgSearchEl/.test(MAIN) && !/_hgSearchEl/.test(CHAT) && !MAIN.includes('class="hg-search" data-hg-search placeholder'),
    '旧的搜索框节点引用不再有人拿');
  // 对照（变异）：把钉住的那处写法改坏，钉必须报
  for (const [what, re, from, to] of [
    ['点会话卡不再切过去', /onClick=\{\(\) => switchTo\(s\.sid\)\}>/, 'onClick={() => switchTo(s.sid)}>', 'onClick={() => {}}>'],
    ['组头点击往外冒', /onClick=\{\(e\) => \{ e\.stopPropagation\(\); onToggle\(proj\); \}\}>/, 'e.stopPropagation(); onToggle(proj);', 'onToggle(proj);'],
    ['搜索聚焦不做事', /if \(searchEl\) searchEl\.focus\(\);/, 'if (searchEl) searchEl.focus();', ''],
    ['聚焦去碰了节点上别的', /searchEl\.focus/, 'if (searchEl) searchEl.focus();', 'if (searchEl) searchEl.blur();'],
  ]) {
    assert.doesNotMatch(spoil(SIDE_JSX, from, to), re, what + '：钉没报');
  }
});

test('删除会话：确认了才发请求，再回收本地记录；删的是当前会话回到新建，删别的只刷新列表', async (t) => {
  const calls = fakeFetch(t);
  const seen = () => { globalThis.__sideLog = []; return () => globalThis.__sideLog; };
  const log = seen();
  globalThis.__sideConfirm = false;
  await sessionDelete('s9');
  assert.deepEqual([calls, log()], [[], [['confirm', '删除会话', '删除后该会话从列表移除，它的会话数据（基座会话库与本地文件）一并删除、不可恢复；换基座前建的旧会话，旧版转写仍只读保留（可用「恢复会话」找回）。确定删除？']]],
    '点了取消：不发请求、不动本地');
  globalThis.__sideConfirm = true;
  _HG.sid = 'other';
  await sessionDelete('s9');
  assert.deepEqual(calls, [['/api/harness/delete', { sid: 's9' }, 'POST', 'application/json']]);
  assert.deepEqual(log().slice(-2), [['dropSessionRecords', 's9'], ['refreshSessions']], '删别的会话：回收它的记录、刷新列表');
  _HG.sid = 'me';
  await sessionDelete('me');
  assert.deepEqual(log().slice(-2), [['dropSessionRecords', 'me'], ['switchTo', null]], '删的是当前会话：回到新建');
  // 对照（变异）：删当前会话也不回新建
  const m = await loadSource(spoil(SIDELIST, 'if (_HG.sid === sid) switchTo(null); else refreshSessions();', 'refreshSessions();')
    + '\n// ' + Math.random() + '\n', 'harness/sidelist.js');
  _HG.sid = 'me';
  await m.sessionDelete('me');
  assert.deepEqual(log().slice(-2), [['dropSessionRecords', 'me'], ['refreshSessions']], '变异体：当前会话被删了还停在那一个上');
  // 对照（变异）：没确认也发请求
  const eager = await loadSource(spoil(SIDELIST, "  if (!ok) return;\n  const j = await _postJson('/api/harness/delete'",
    "  const j = await _postJson('/api/harness/delete'")
    + '\n// ' + Math.random() + '\n', 'harness/sidelist.js');
  globalThis.__sideConfirm = false;
  calls.length = 0;
  await eager.sessionDelete('s9');
  assert.equal(calls.length, 1, '变异体：点了取消照样删');
  // 失败：后端回 ok:false 时弹横幅、本地不回收、不刷新；网络抛错同理
  globalThis.__sideConfirm = true;
  globalThis.__sideReply = { ok: false, err: '文件占用' };
  globalThis.__sideLog = [];
  _HG.sid = 'other';
  await sessionDelete('s9');
  assert.deepEqual(log(), [['confirm', '删除会话', '删除后该会话从列表移除，它的会话数据（基座会话库与本地文件）一并删除、不可恢复；换基座前建的旧会话，旧版转写仍只读保留（可用「恢复会话」找回）。确定删除？'], ['banner', '删除会话失败：文件占用', 3600, true]],
    '失败：弹横幅、本地什么都不动');
  globalThis.__sideReply = () => { throw new Error('断网'); };
  await sessionDelete('s9');
  assert.deepEqual(log().at(-1), ['banner', '删除会话失败：Error: 断网', 3600, true], '请求没发成：同样弹横幅、本地不动');
  globalThis.__sideReply = undefined;
  // 删成功了但 zcode_left 非空：后端说本地数据没删干净 → 弹横幅（下次启动自动重试），本地照常回收
  globalThis.__sideReply = { ok: true, zcode_left: ['x'] };
  globalThis.__sideLog = [];
  _HG.sid = 'other';
  await sessionDelete('s9');
  assert.deepEqual(log(), [
    ['confirm', '删除会话', '删除后该会话从列表移除，它的会话数据（基座会话库与本地文件）一并删除、不可恢复；换基座前建的旧会话，旧版转写仍只读保留（可用「恢复会话」找回）。确定删除？'],
    ['banner', '会话已删除，但它的本地数据没删干净，下次启动会自动重试', 8000, true],
    ['dropSessionRecords', 's9'], ['refreshSessions']], 'zcode_left 非空：弹横幅并照常回收');
  // 对照：没有 zcode_left（空）时不弹
  globalThis.__sideReply = { ok: true, zcode_left: [] };
  globalThis.__sideLog = [];
  await sessionDelete('s9');
  assert.equal(log().some((x) => x[0] === 'banner'), false, 'zcode_left 为空：不弹横幅');
  globalThis.__sideReply = undefined;
});

test('重命名：预填现在的名字；取消了不动；清空就发空名、当前会话的标题回「会话」；非当前会话不动标题', async (t) => {
  const calls = fakeFetch(t);
  globalThis.__sideLog = [];
  const seen = () => globalThis.__sideLog;
  const prompts = () => seen().filter((x) => x[0] === 'prompt');
  _HG.sessions = [{ sid: 'me', title: '旧名' }, { sid: 's2', title: '' }, { sid: 's3' }];
  _HG.sid = 'me';
  _HG.title = '旧名';
  globalThis.__sidePrompt = null;
  await sessionRename('me');
  assert.deepEqual([calls, seen()], [[], [['prompt', '重命名会话', '会话名称', '旧名']]], '预填现在的名字；取消了什么都不做');
  assert.equal(_HG.title, '旧名');
  globalThis.__sidePrompt = '';
  await sessionRename('me');
  assert.deepEqual([calls.pop(), seen().slice(-1), _HG.title],
    [['/api/harness/rename', { sid: 'me', title: '' }, 'POST', 'application/json'], [['refreshSessions']], '会话'],
    '清空了也照发（服务端按空名处理）；顶栏写「会话」');
  globalThis.__sidePrompt = '新名';
  await sessionRename('me');
  assert.deepEqual([calls.pop(), _HG.title],
    [['/api/harness/rename', { sid: 'me', title: '新名' }, 'POST', 'application/json'], '新名'], '当前会话：顶栏跟着换');
  globalThis.__sidePrompt = 's2新名';
  await sessionRename('s2');
  assert.deepEqual([seen().slice(-1), _HG.title], [[['refreshSessions']], '新名'], '别的会话：只刷新列表，顶栏不动');
  globalThis.__sidePrompt = 'x';
  await sessionRename('不在列表里');
  assert.equal(seen().slice(-1)[0][0], 'refreshSessions', '会话不在列表里：不抛');
  assert.deepEqual(prompts().map((x) => x[3]), ['旧名', '旧名', '旧名', '', ''], '预填：列表里的标题；空的、不在列表里的预填空');
  // 对照（变异）两处：预填不取列表里的标题；当前会话的标题不换
  const badList = (from, to) => loadSource(spoil(SIDELIST, from, to) + '\n// ' + Math.random() + '\n', 'harness/sidelist.js');
  const noFill = await badList("const t = await hgPrompt('重命名会话', '会话名称', (s && s.title) || '');",
    "const t = await hgPrompt('重命名会话', '会话名称', '');");
  globalThis.__sidePrompt = null;
  await noFill.sessionRename('me');
  assert.equal(prompts().pop()[3], '', '变异体：预填是空的');
  const keep = await badList("if (_HG.sid === sid) harnessTitle(t || '会话');", '');
  globalThis.__sidePrompt = '再改';
  await keep.sessionRename('me');
  assert.equal(_HG.title, '新名', '变异体：改了当前会话的名字，顶栏还是旧的');
  // 失败：后端回 ok:false 时弹横幅、顶栏不动、不刷新；网络抛错同理
  _HG.title = '题目';
  globalThis.__sidePrompt = '改不成';
  globalThis.__sideReply = { ok: false, err: '写不进去' };
  globalThis.__sideLog = [];
  await sessionRename('me');
  assert.deepEqual(seen().filter((x) => x[0] !== 'prompt'), [['banner', '重命名失败：写不进去', 3600, true]], '失败：只弹横幅');
  assert.equal(_HG.title, '题目', '失败：顶栏不换');
  globalThis.__sideReply = () => { throw new Error('断网'); };
  await sessionRename('me');
  assert.deepEqual(seen().at(-1), ['banner', '重命名失败：Error: 断网', 3600, true], '请求没发成：同样弹横幅');
  assert.equal(_HG.title, '题目');
  globalThis.__sideReply = undefined;
});

test('对话页关掉时侧栏的状态复位：搜索词清掉；任务管理的待办与面板开合一并清掉，不带去下一场', () => {
  const close = cutFn(SHELL, 'function _harnessClose(portId)');
  const a = close.indexOf('  _HG.dirty = false; _HG.busy = false;\n'), b = close.indexOf('  // 分屏窗格档随 tab 销毁全清');
  assert.ok(a > 0 && b > a, '复位段找不到（写法变了要同步这个用例）');
  const seg = close.slice(a, b);
  assert.ok(!/try \{|_subReset\(|if \(/.test(seg), '这一段只该有赋值：这里要把它切出来真跑');
  // 真跑那几行：把状态摆成「带着上一个会话的东西」，跑完必须都回初值
  const dirtyState = () => ({ dirty: true, busy: true, actStart: 5, mcpOn: {}, narrow: 2, quote: {},
    sideKw: '旧词', agentModels: {}, agentModelsInvalid: {}, dyn: {}, agents: {}, skills: {}, models: {},
    pop: 'skill', popAnchor: {}, slash: {}, mention: {}, overlay: {}, cwdHist: ['D:/x'], mcpInfo: {}, mcpSheet: 'calls',
    taskTodos: { items: [{ content: '上一场的' }] }, taskUi: { subMore: true, todoMore: true, open: '上一场的' } });
  const clean = { dirty: false, busy: false, actStart: 0, mcpOn: null, narrow: 0, quote: null,
    sideKw: '', agentModels: null, agentModelsInvalid: null, dyn: null, agents: null, skills: null, models: null,
    pop: null, popAnchor: null, slash: null, mention: null, overlay: null, cwdHist: [], mcpInfo: null, mcpSheet: 'tools',
    taskTodos: null, taskUi: { subMore: false, todoMore: false, open: '' } };
  const HG = dirtyState();
  new Function('_HG', seg)(HG);
  assert.deepEqual(HG, clean, '全部回初值');
  // 对照（变异）：漏掉一个，同一个判据必须报
  for (const [what, from, to] of [
    ['搜索词没清', "  _HG.sideKw = '';   // 搜索框随页面重建，上一次搜的字不筛下一次的列表\n", ''],
    ['上一场会话的待办没清', "  _HG.taskTodos = null; _HG.taskUi = { subMore: false, todoMore: false, open: '' };", "  _HG.taskTodos = null;"],
    ['待办清了、面板的开合没复位', "  _HG.taskTodos = null; _HG.taskUi = { subMore: false, todoMore: false, open: '' };", "  _HG.taskUi = { subMore: false, todoMore: false, open: '' };"],
    ['表外模型的名单没清', "  _HG.agentModelsInvalid = null;\n", ''],
    ['开着的弹层没清', '  _HG.pop = null; _HG.popAnchor = null; _HG.slash = null;', '  _HG.popAnchor = null; _HG.slash = null;'],
    ['弹层的锚点没清', '  _HG.pop = null; _HG.popAnchor = null; _HG.slash = null;', '  _HG.pop = null; _HG.slash = null;'],
    ['目录下拉的数据没清', '_HG.cwdHist = [];', ''],
    ['@ 下拉没清', '  _HG.mention = null; _HG.overlay = null;', '  _HG.overlay = null;'],
    ['MCP 弹层的页签没回「工具」', "_HG.mcpSheet = 'tools';", ''],
  ]) {
    const g = dirtyState();
    new Function('_HG', spoil(seg, from, to))(g);
    assert.notDeepEqual(g, clean, what + '：判据没报');
  }
});
