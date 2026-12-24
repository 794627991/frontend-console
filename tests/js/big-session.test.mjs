// 超大会话进前端测试面：投影仓库、展示模型仓库、会话流的 React 组件，拿一份「连续工作一整天」形态的会话跑一遍。
//
// 同一组用例按三个数据源各跑一遍，数据都由 tests/helpers/big_session.py 出（同一个归约器、同一套出线帧）：
//   合成    「一整天」剧本：形态照那种会话逐段定的（两千八百多行、二十来个用户回合、最大的一个回合上千行、思考
//           上万字、工具输出顶到上限），固定种子；
//   回合多  「回合多」剧本：一百五十个回合、近万行、规模照真实的长会话量的分档抽——做完的回合过程收进「已工作」
//           之后全篇还有几十屏；它的回合窗只有最后二十二个用户回合，生成器自报的形态是对着整份投影量的。入库的数据源
//           是这两个；
//   本会话  真实的回合清单换掉合成的剧本——只留工程内 .temp，不入库；不在的时候就只有合成的两份。
// 用例里不写合成数据的精确数目：期望由这里按规则自己分一遍（expected），或者从帧里推出来。生成器经子进程跑，落盘
// 由它自己的测试身份隔到工程内 .temp；它自报形态有问题就非零退出，这里整份起不来。
//
// 四个面：
//   · 出线帧的形态，与前端自己切页的对照——后面各面用假路由回答补页，先用后端给的真页把它校准；
//   · 展示模型仓库：整份落成多快、每一行都有着落、开头被截断的回合怎么补齐、逐字帧与迟来的整行各重算多少；
//   · 投影仓库：首屏、一路取到头、带着垫片来、垫片写盘；
//   · React 组件：逐回合渲染成 HTML 串（react-dom/server），每一行都有节点、顺序对、结论上的时刻怎么写、多快。
//
// 旧渲染链上顶层就要界面的三个模块换成替身（Markdown 用 vendor 里真的渲染器与真的围栏归一化）。耗时数字是 Node 里
// 量的上界，不是浏览器里的帧耗时（那要真机验收）。每条带变异对照。只依赖 Node 内置模块、工程 vendor 与 python。
import test, { after, before, describe } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { install } from './helpers/fake-dom.mjs';
import { MD_BLOCK_STARTS } from './helpers/ask-md-stub.mjs';
import { clock, microtasks } from './helpers/fake-clock.mjs';
import { loadSource, projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const ROOT = projectRoot;
const OUT = path.join(ROOT, '.temp', 'big-session', 'synth.json');
const REAL_TURNS = path.join(ROOT, '.temp', 'unify', 'verify', 'real_turns.json');
const MANY_OUT = path.join(ROOT, '.temp', 'big-session', 'many.json');
const REAL_OUT = path.join(ROOT, '.temp', 'big-session', 'real.json');
const MANY = '合成·回合多';       // 「回合多」那个源的名字（下面几处按它分支：窗口的规模、形态对着谁量）
const SID = 'big-session';
const TAIL = 60;                // 首屏行数：与会话页的首屏行数、生成器的首屏行数是同一个数
const PAGE = 200;               // 补页的上限（服务端的）：补齐全部、补齐开头被截断的回合时一页要这么多
const PAD = 'hg_v4snap:' + SID + ':main';

class NoPython extends Error {}

/** 跑生成器，拿它写出的帧。生成器自报形态有问题时自己就退不出去（非零），这里只管转述。 */
function make(file, real, script) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const args = ['tests/helpers/big_session.py', '--out', file];
  if (real) args.push('--real', real);
  if (script) args.push('--script', script);
  const r = spawnSync(process.env.PYTHON || 'python', args, {
    cwd: ROOT, encoding: 'utf8', maxBuffer: 32 << 20,
    env: Object.assign({}, process.env, { PYTHONDONTWRITEBYTECODE: '1', PYTHONIOENCODING: 'utf-8' }),
  });
  if (r.error && r.error.code === 'ENOENT') throw new NoPython();
  assert.ok(file.startsWith(ROOT + path.sep), '帧文件只能落在工程内');
  assert.equal(r.status, 0, '生成器没跑完：\n' + (r.stderr || r.stdout).slice(-1500));
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

let data = null;                 // 当前这一个数据源的那一份帧：按源先后装进来，换源之前放掉
let why = false;
let probed = null;               // 合成的那一份：探测 python 在不在时装出来的，留给合成源用
try { probed = make(OUT); } catch (e) { if (!(e instanceof NoPython)) throw e; why = '本机没有 python（可以用 PYTHON 指给它）：出不了超大会话'; }
const CASES = [];
/** 登记一条用例：每个数据源各跑一遍（注册在文件末尾）。 */
const T = (name, fn) => CASES.push([name, fn]);

// ---- 帧里各份快照（惰性取：整份跳过的时候不碰） ----
const full = () => data.full.data.snapshot;                       // 整个回合窗
const head = () => data.head.data.snapshot;                       // 首屏：尾部一窗
const whole = () => data.lead.concat(full().rows);                // 全量投影
const ids = (rows) => rows.map((r) => r.rowId);
const NOW = () => whole().at(-1).at + 3600e3;                     // 「现在」：最后一行之后一小时

const rising = (xs) => xs.every((x, i) => i === 0 || xs[i - 1] < x);
const kinds = (evs) => evs.map((e) => e.kind || 'status');
const query = (url) => Object.fromEntries(new URL(url, 'http://x').searchParams);
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#x27;');
/** 跑一件、量它用了多少毫秒：返回 [结果, 毫秒]。 */
const timed = (fn) => { const t0 = performance.now(); const v = fn(); return [v, performance.now() - t0]; };

/** 照补页接口切一页：行号小于 before 的行里，从末尾往前取 limit 行（不给取服务端的默认页，超出的夹到上限）。 */
function cut(rows, before, limit) {
  let hi = 0;
  while (hi < rows.length && rows[hi].rowId < before) hi++;
  const n = Math.max(1, Math.min(limit || 60, PAGE));
  const lo = hi > n ? hi - n : 0;
  return { ok: true, before, more: lo > 0, rows: rows.slice(lo, hi) };
}
const bare = (pg) => ({ before: pg.before, more: pg.more, rows: pg.rows });

// ---- 加载被测的模块 ----
const host = install();                       // 仓库在模块顶层取 window，先装宿主
stubWeb('core/util.js', 'export const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;")\n'
  + '  .replace(/>/g, "&gt;").replace(/"/g, "&quot;");\nexport const showBanner = () => {};\n');
// Markdown：取实例与围栏归一化走真的（base.js），省掉的只有出 HTML 之后那几步改 DOM 的（文档路径可点、链接拦截、
// 图片占位）——它们要真界面，与「画一行多快」无关
stubWeb('harness/ask-md.js',
  "import MarkdownIt from '../../../vendor/markdown-it/dist/markdown-it.min.js';\n"
  + "import { _harnessMdInstance, _hgNormalizeFences } from './base.js';\n"
  + 'window.markdownit = MarkdownIt;\n'
  + MD_BLOCK_STARTS
  + 'export function renderMd(text) {\n'
  + '  const md = _harnessMdInstance();\n'
  + "  return md ? md.render(_hgNormalizeFences(text || '')) : '<p>' + esc(text) + '</p>';\n"
  + '}\n'
  + 'export const _codeLazyEnhance = () => {};\nexport const codeBlockEnhance = () => {};\n'
  + "export function attChipsHtml() { return ''; }\nexport function copyText() { return Promise.resolve(true); }\n");

// 裸名 react 要等加载器装好才解析得了（静态 import 解析得比它早），所以在这儿动态取
const { createElement } = await import('react');
const render = await serverRenderer();
const { V4Store } = await web('harness/v4store.js');
const V4P = host.win.V4P;
const { convModel } = await web('harness/flow/convmodel.js');
const { FlowCtx } = await web('harness/flow/bits.js');
const { Turn } = await web('harness/flow/turn.js');
const { TextRow } = await web('harness/flow/items.js');
const { viewMem, segOpen, histOpen } = await web('harness/flow/viewmem.js');
const { agentLive } = await web('harness/flow/agtlive.js');
const { buildUnits, newMemo } = await web('harness/flow/model.js');
const { toMs } = await web('harness/flow/text.js');
const { railActive, railTarget } = await web('harness/flow/railmodel.js');
const { createSubShape } = await web('harness/flow/subshape.js');
const { renderMd } = await web('harness/ask-md.js');

const SRC = {
  'harness/flow/convmodel.js': fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/convmodel.js'), 'utf8'),
  'harness/flow/subshape.js': fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/subshape.js'), 'utf8'),
  'harness/flow/items.js': fs.readFileSync(path.join(ROOT, 'web/js/harness/flow/items.js'), 'utf8'),
  'harness/v4store.js': fs.readFileSync(path.join(ROOT, 'web/js/harness/v4store.js'), 'utf8'),
};

/** 改坏一处源码再加载；没命中就说明对照自己失效了。 */
async function mutant(rel, from, to) {
  const bad = SRC[rel].replace(from, to);
  assert.notEqual(bad, SRC[rel], '变异没有命中：' + from.slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', rel);
}

// ---- 展示模型仓库的世界：假的投影仓库 + 记下取页 ----
/** 给了 router 就照真仓库的时序：这一页取回来、接在最前面、通知，然后这一趟才返回。now 给了由它报「现在」。 */
function world(t, snap, router, now) {
  const listeners = [], models = [], calls = [];
  let serving = true;             // 用例结束后不再应答：在途的那一趟落地时，数据已经收起来了
  const store = {
    snap,
    subscribe(fn) { listeners.push(fn); return () => listeners.splice(listeners.indexOf(fn), 1); },
    push(ev) { for (const fn of listeners.slice()) fn(ev); },
    loadOlder(until, want) {
      calls.push([until || 0, want || 0]);
      // 照真仓库：给了行号就一页一页取到那一行在手里为止（一页 200 行），没给只取一页；取完只通知一回
      return new Promise((ok) => setImmediate(() => {
        let more = false, before = store.snap.rows[0].rowId;
        const pages = [];
        for (;;) {
          const page = serving && router ? router(before, until > 0 ? PAGE : want) : null;
          const got = (page && page.rows) || [];
          if (!got.length) { more = false; break; }
          pages.push(got);
          before = got[0].rowId;
          more = !!page.more;
          if (!(until > 0) || !more || got[0].rowId <= until) break;
        }
        if (!pages.length) { ok(false); return; }
        const add = [].concat(...pages.reverse()).filter((r) => r.rowId < store.snap.rows[0].rowId);
        store.snap = Object.assign({}, store.snap, {
          rows: add.concat(store.snap.rows), older: more, firstRowId: add[0].rowId });
        store.push({ kind: 'older', snap: store.snap });
        ok(true);
      }));
    },
  };
  const mk = (Ctor) => {
    const m = (Ctor || convModel)(store, { quiet: true, now: now || NOW });
    models.push(m);
    return m;
  };
  t.after(() => { serving = false; for (const m of models.splice(0)) m.dispose(); });
  return { store, calls, mk };
}
const route = (before, want) => cut(whole(), before, want);
const CONTINUED = /^This session is being continued from a previous conversation/i;

/** 这一份快照的行按规则该分成哪些展示单元——这里自己分一遍，不调被测的模型：同一个回合号的行算一个回合（位置按
 *  它头一回出现的地方，中间隔着别的回合也是）；没有回合号的行并进行序上前面最近的那个回合；压缩续接的总结（一个
 *  回合号底下只有回合头和那一条消息）不是回合——头不画、那条消息并进前面的回合。返回 [{ turnId, header, rows }]。 */
function expected(rows) {
  const msgs = new Map();
  for (const r of rows) if (r.turnId && r.kind !== 'turn_header') msgs.set(r.turnId, (msgs.get(r.turnId) || []).concat([r]));
  const cont = new Set([...msgs].filter(([, ms]) => ms.length === 1 && ms[0].kind === 'user_input'
    && CONTINUED.test(String(ms[0].text || '').trim())).map(([tid]) => tid));
  const out = [], by = new Map();
  let cur = null;
  for (const r of rows) {
    const tid = r.turnId || '';
    if (tid && cont.has(tid)) {
      if (r.kind !== 'turn_header' && cur) cur.rows.push(r);
    } else if (!tid) {
      if (cur) cur.rows.push(r);
      else out.push({ turnId: '', header: false, rows: [r] });
    } else {
      cur = by.get(tid);
      if (!cur) { cur = { turnId: tid, rows: [] }; by.set(tid, cur); out.push(cur); }
      cur.rows.push(r);
    }
  }
  for (const u of out) u.header = u.rows.some((r) => r.kind === 'turn_header');
  return out;
}
const exp = () => expected(full().rows);
const expBig = () => Math.max(...exp().map((u) => u.rows.length));
/** 窗口第一行所属的回合，它的头在全量投影的哪一行。 */
const headOf = (turnId) => whole().find((r) => r.kind === 'turn_header' && r.turnId === turnId).rowId;

/** 等自动补齐走完：在途的那一趟落地、下一趟发起，直到没有在途的、取页的趟数不再变。 */
async function settle(w, m) {
  let n = -1;
  for (let i = 0; i < 60 && (n !== w.calls.length || m.get().loading); i++) {
    n = w.calls.length;
    await microtasks();
    await microtasks();
  }
  assert.equal(m.get().loading, false, '补齐停不下来');
}

// ---- 投影仓库的世界：假的事件流、假的存储、假的取页请求、假时钟 ----
class Feed {
  constructor(url) {
    this.url = url;
    this.l = {};
    Feed.all.push(this);
  }
  addEventListener(type, fn) { (this.l[type] = this.l[type] || []).push(fn); }
  close() { this.closed = true; }
  ack(a) { this.emit('ack', a); }
  emit(type, x) { for (const fn of this.l[type] || []) fn({ data: JSON.stringify(x) }); }
}
Feed.all = [];

function served(t, o = {}) {
  const c = clock(t);
  const events = [], calls = [], puts = [], applied = [];
  const items = new Map(Object.entries(o.storage || {}));
  const g = globalThis;
  const saved = new Map();
  const put = (k, v) => { saved.set(k, g[k]); g[k] = v; };
  Feed.all = [];
  put('EventSource', Feed);
  put('localStorage', {
    getItem: (k) => (items.has(k) ? items.get(k) : null),
    setItem: (k, v) => { items.set(k, v); puts.push([k, JSON.parse(v)]); },
  });
  put('setInterval', () => 0);                 // 静默判死不是这里测的：不让它真跑
  put('clearInterval', () => {});
  put('fetch', (url) => {
    const q = query(url);
    calls.push(q);
    return Promise.resolve({ json: async () => (o.pages ? o.pages(q) : { ok: false, err: '没有这一页' }) });
  });
  const realApply = V4P.applyDeltas;
  V4P.applyDeltas = (snap, deltas) => { applied.push(deltas); };
  const store = new (o.Ctor || V4Store)(SID, 'main', { tail: TAIL });
  store.subscribe((ev) => events.push(ev));
  t.after(() => {
    store.close();
    V4P.applyDeltas = realApply;
    for (const [k, v] of saved) { if (v === undefined) delete g[k]; else g[k] = v; }
  });
  return { c, events, calls, puts, applied, store };
}

/** 连上、握手、发一帧快照。返回这条事件流。 */
function connect(w, frame) {
  w.store.connect();
  const f = Feed.all[Feed.all.length - 1];
  f.ack({ epoch: data.epoch, inc: data.inc, mode: 'snapshot' });
  f.emit('frame', frame.data);
  return f;
}

// ---- 渲染 ----
let sidN = 0;
/** 一个会话视图的上下文（会话页建视图时给的那几样）。 */
function view(m) {
  const vm = viewMem(SID + '-' + (++sidN));
  return { vm, ctx: { model: m, vm, agents: agentLive(), hooks: {}, signal: new AbortController().signal, still: true } };
}
const draw = (ctx, unit, Ctor = Turn, props = {}) => render(createElement(FlowCtx.Provider, { value: ctx },
  createElement(Ctor, Object.assign({ unit }, props))));
const rowsIn = (html) => [...html.matchAll(/ data-row="([^"]*)"/g)].map((x) => x[1]);

/** 渲染期间 React 报的错与警告（key 重复、属性类型不对都是 console.error）：用例结束前必须一条都没有。 */
function watchErrors(t) {
  const errs = [];
  const said = console.error;
  console.error = (...a) => { errs.push(a.map((x) => (x && x.stack) || String(x)).join(' ')); };
  t.after(() => { console.error = said; assert.deepEqual(errs, [], '渲染期间报了错'); });
}

const DIVIDERS = ['renew', 'interrupted', 'model_switched'];
/** 这一个单元在画面上该有哪些行、什么顺序：照展示模型逐个点名（过程段的条目只在摊开时出；查阅组自己是一行；打了记号
 *  的条目收在回合的「已工作」里，它收着的时候也不出）。 */
function laid(unit, open, hist = true) {
  const out = [];
  const one = (it) => {
    if (it.hist && !hist) return;
    if (it.type === 'work') {
      if (open(it)) for (const x of it.items) out.push(x.key);
    } else if (!(it.type === 'text' && it.streaming)) out.push(it.key);
  };
  if (unit.loose) {
    for (const r of unit.rows) if (DIVIDERS.includes(r.mkind)) out.push('r' + r.rowId);
    return out;
  }
  if (unit.woken) out.push('src');
  if (unit.user) out.push('r' + unit.user.rowId);
  for (const it of unit.items) one(it);
  for (const r of unit.tail) out.push('r' + r.rowId);
  return out;
}

// ====================================================================== 出线帧的形态

T('帧自检：生成器报的形态问题为空，各份快照的行数、首行、补的页都对得上；前端自己切的页与后端给的真页一致', () => {
  const m = data.meta;
  assert.deepEqual(m.problems, []);
  // 生成器自报的形态：「回合多」对着整份投影量（它的窗口只有全量的一个零头），其余两个源对着回合窗
  assert.equal(m.shape.rows, (SRC_NAME === MANY ? whole() : full().rows).length, '生成器自报的行数就是帧里那一份的行数');
  assert.ok(m.shape.maxTurnRows >= 1000 && m.shape.userTurns >= 22 && m.shape.bytes >= 7 * 1024 * 1024, '最大的回合、用户回合与体量到了');
  assert.deepEqual([head().rows.length, whole().length - full().rows.length], [TAIL, data.lead.length]);
  assert.equal(data.meta.source === 'real', SRC_NAME === '本会话', '来的是这个源的那一份');
  assert.equal(data.meta.script === 'many', SRC_NAME === MANY, '来的是这个剧本的那一份');
  assert.equal(head().firstRowId, ids(full().rows).at(-TAIL));
  assert.equal(head().older, true, '首屏之前还有');
  assert.equal(full().older, true, '回合窗之外投影里还有更早的');
  assert.ok(rising(ids(whole())) && ids(whole())[0] === 1, '全量投影的行号从 1 严格递增');
  assert.deepEqual([ids(data.since.data.snapshot.rows), ids(data.sinceFar.data.snapshot.rows).slice(0, 1)],
    [ids(full().rows), [ids(full().rows)[0] - 150]]);
  // 首屏加各页正好铺满全量投影；页与页首尾相接
  let tiled = ids(head().rows), before = head().firstRowId, n = 0;
  for (const pg of data.pages) {
    assert.equal(pg.ok, true);
    assert.ok(ids(pg.rows).every((x) => x < tiled[0]), '页里的行都排在已有的第一行之前');
    assert.deepEqual(bare(cut(whole(), before, PAGE)), bare(pg), '第 ' + (n + 1) + ' 页');
    tiled = ids(pg.rows).concat(tiled);
    before = pg.rows[0].rowId;
    n++;
  }
  assert.deepEqual([tiled.length, tiled[0], data.pages.at(-1).more], [whole().length, 1, false]);
  assert.equal(n, Math.ceil((head().firstRowId - 1) / PAGE), '首屏之前每个整页一页，补到投影的第一行');
  assert.deepEqual(bare(cut(whole(), head().firstRowId, 0)), bare(data.older), '默认的一页');
  assert.equal(data.older.rows.length, 60);
  // 对照：默认的一页与要满的一页不是同一页，比较器分得出来
  assert.notDeepEqual(bare(cut(whole(), head().firstRowId, PAGE)), bare(data.older));
});

// ====================================================================== 展示模型仓库

T('整份快照一次落成视图模型：分出来的单元与按规则该分的一样（最大的一个一千多行），第一行所属的回合没有头；整窗之前还有行就自动去补', async (t) => {
  const w = world(t, full());
  const [m, ms] = timed(() => w.mk());                // 装配发生在建仓库的那一刻：量的是它
  const s = m.get();
  // 分割线与续接的总结不另成单元：进行序并进前面最近的那个回合
  assert.equal(s.units.some((u) => u.loose), false);
  assert.deepEqual(s.units.map((u) => ids(u.rows)), exp().map((u) => ids(u.rows)), '每个单元分到哪些行');
  assert.deepEqual(s.units.map((u) => !!u.header), exp().map((u) => u.header), '哪些单元有头');
  assert.equal(s.units.at(-1).turnId, s.snap.state.curTurn, '当前回合就是最后一个单元：在跑的时候它常驻文档流');
  const biggest = Math.max(...s.units.map((u) => u.rows.length));
  assert.equal(biggest, expBig());
  assert.ok(s.units.reduce((n, u) => n + u.rows.length, 0) < full().rows.length, '续接的总结各自的回合头不进单元');
  assert.ok(rising(s.units.flatMap((u) => ids(u.rows))), '行号严格递增：回合没被隔开又并回去');
  assert.deepEqual([s.units[0].turnId, s.units[0].header, s.firstRowId], [full().rows[0].turnId, null, full().firstRowId]);
  t.diagnostic(`${SRC_NAME}：整份快照（${full().rows.length} 行）落成视图模型 ${ms.toFixed(1)} 毫秒`);
  assert.ok(ms < 400, `落成视图模型用了 ${ms.toFixed(0)} 毫秒`);
  await settle(w, m);
  assert.ok(w.calls.length >= 1 && w.calls.every((c) => c[0] === 0 && c[1] === PAGE), '开头被截断、前头还有：一页 200 行去补');
  // 对照：最大的那个回合不在了，「最大的回合」这个数就变了
  assert.notEqual(Math.max(...s.units.filter((u) => u.rows.length !== expBig()).map((u) => u.rows.length)), biggest);
});

const SHOWN = new Set(['user_input', 'assistant_text', 'reasoning', 'tool_call', 'subagent']);

/** 这一个单元点到了哪些行。 */
function named(unit) {
  const out = new Set();
  const take = (it) => {
    if (it.type === 'group') { for (const x of it.rows) out.add(x.row.rowId); return; }
    out.add(it.row.rowId);
  };
  if (unit.loose) {
    for (const r of unit.rows) if (DIVIDERS.includes(r.mkind)) out.add(r.rowId);
    return out;
  }
  if (unit.user) out.add(unit.user.rowId);
  for (const it of unit.items) {
    if (it.type === 'work') { for (const x of it.items) take(x); } else take(it);
  }
  for (const r of unit.tail) out.add(r.rowId);
  return out;
}

/** 展示单元没点名的内容行（shown 之外的行不算：回合头是头，不是画面上的一行）。 */
function unnamed(units) {
  const miss = [];
  for (const u of units) {
    const got = named(u);
    for (const r of u.rows) if (SHOWN.has(r.kind) && !got.has(r.rowId)) miss.push(r.rowId);
  }
  return miss;
}

T('每一行都有着落：两千八百多行里的用户消息、正文、思考、工具调用，在展示单元里都点得到名，谁也没丢', (t) => {
  const units = world(t, full()).mk().get().units;
  const rows = units.flatMap((u) => u.rows);
  const shown = rows.filter((r) => SHOWN.has(r.kind));
  const got = units.flatMap((u) => [...named(u)]).filter((id) => shown.some((r) => r.rowId === id));
  assert.deepEqual(unnamed(units), []);
  assert.deepEqual(ids(shown), ids(exp().flatMap((u) => u.rows).filter((r) => SHOWN.has(r.kind))), '每一行内容行都在某一个单元里');
  assert.equal(new Set(got).size, shown.length, '每一行都点到了名');
  assert.equal(got.length, shown.length, '一行只归一个单元');
  const lines = units.flatMap((u) => u.items).filter((it) => it.type === 'mark' && it.solo);
  const alone = whole().filter((r) => r.rowId >= full().firstRowId && !r.turnId && DIVIDERS.includes(r.mkind)).length
    + full().rows.length - exp().reduce((n, u) => n + u.rows.length, 0);
  assert.deepEqual([lines.length, new Set(lines.map((it) => it.row.rowId)).size], [alone, alone],
    '没有回合号的分割线与续接的总结各在它的回合里，原位单独成行、都是一条分割线');
  assert.equal(rows.filter((r) => r.kind === 'turn_header').length, exp().filter((u) => u.header).length,
    '有头的单元数就是窗口里的回合头数');
  // 对照：把一类内容从「该有名字的行」里拿掉，同一个检查函数就报缺
  const less = units.map((u) => ({ ...u, items: u.items.filter((it) => it.type !== 'work') }));
  assert.ok(unnamed(less).length > 0, '过程段不在了，段里的行就没人点名');
});

T('开头被截断的回合自动补齐：每页 200 行，取到它的头就收工，不再往前', async (t) => {
  const w = world(t, full(), route);
  const m = w.mk();
  assert.equal(m.get().units[0].header, null);
  const first = full().rows[0].rowId, at = headOf(full().rows[0].turnId);
  const trips = (page) => Math.ceil((first - at) / page);
  const after = first - trips(PAGE) * PAGE;              // 最后那一页也取满：投影从这里起
  await settle(w, m);
  assert.deepEqual(w.calls, Array.from({ length: trips(PAGE) }, () => [0, PAGE]));
  const s = m.get();
  assert.ok(s.units.find((u) => u.turnId === full().rows[0].turnId).header, '它的头补到了');
  assert.deepEqual([ids(s.snap.rows)[0], s.snap.rows.length, s.snap.older, s.loading],
    [Math.max(1, after), whole().length - Math.max(0, after - 1), after > 1, false]);
  await settle(w, m);
  assert.equal(w.calls.length, trips(PAGE), '收工之后不再取');
  // 对照：补齐改用默认的小页，同一个开头要多取几趟
  const Bad = await mutant('harness/flow/convmodel.js', 'export const FILL_PAGE_ROWS = 200;', 'export const FILL_PAGE_ROWS = 60;');
  const w2 = world(t, full(), route);
  await settle(w2, w2.mk(Bad.convModel));
  assert.equal(w2.calls.length, trips(60));
});

T('从首屏起：开头那个回合在手里没有头，取页补到它的头为止', async (t) => {
  const w = world(t, head(), route);
  const m = w.mk();
  assert.deepEqual([m.get().units[0].header, m.get().snap.rows.length], [null, TAIL]);
  await settle(w, m);
  const first = head().rows[0];
  const at = whole().find((r) => r.kind === 'turn_header' && r.turnId === first.turnId).rowId;
  const pages = Math.ceil((first.rowId - at) / PAGE);
  assert.ok(pages >= 1, '这个回合的头在首屏之前');
  assert.equal(w.calls.length, pages);
  assert.deepEqual(w.calls[0], [0, PAGE]);
  const cut = m.get().units.find((u) => u.turnId === first.turnId);
  assert.ok(cut.header, '它的头补到了');
  assert.equal(m.get().snap.rows.length, TAIL + pages * PAGE, '整页取，最后那一页也取满');
  assert.equal(m.get().snap.older, true, '更早的还在，滚到顶再取');
  // 页顺带带回更早那个回合的尾巴（也没有头）：补齐不追它，开头留着一个没有头的定格回合
  assert.deepEqual([m.get().units[0].turnId !== first.turnId, m.get().units[0].header], [true, null]);
});

T('首屏一页一页往前补到回合窗的第一行：行号序列与一次给全的那份一致，每个回合分到的行也一样', async (t) => {
  const w = world(t, head(), route);
  const m = w.mk();
  for (let i = 0; i < 100 && ids(m.get().snap.rows)[0] > full().firstRowId; i++) await m.loadOlder(0, PAGE);
  await settle(w, m);
  const s = m.get();
  const first = full().firstRowId;
  const inside = (units) => units.flatMap((u) => ids(u.rows)).filter((x) => x >= first);
  assert.deepEqual(ids(s.snap.rows).filter((x) => x >= first), ids(full().rows), '窗口里的行都在、顺序一样');
  const once = world(t, full()).mk().get();
  assert.deepEqual(inside(s.units), inside(once.units), '每个回合在窗口里分到的行一样');
  assert.deepEqual(s.units.filter((u) => ids(u.rows).at(-1) >= first).map((u) => u.turnId), once.units.map((u) => u.turnId));
  // 对照：只补了一部分的时候，首行还不是回合窗的第一行
  const part = world(t, head(), route);
  const pm = part.mk();
  await settle(part, pm);
  assert.notEqual(ids(pm.get().snap.rows)[0], full().firstRowId);
});

T('正在流出的思考一拍一拍来：展示单元不重算，只把逐字的拍数加一', (t) => {
  const w = world(t, full());
  const m = w.mk();
  const units = m.get().units;
  const tail = units[units.length - 1];
  const row = tail.rows.find((r) => r.kind === 'reasoning');
  assert.ok(row && !tail.loose, '最后一轮里有思考行');
  const view0 = m.view.get();
  let worst = 0;
  for (let i = 1; i <= 200; i++) {
    row.text += '字';
    const [, x] = timed(() => w.store.push({ kind: 'deltas',
      deltas: [{ op: 'row.delta', rowId: row.rowId, path: 'text', append: '字' }] }));
    worst = Math.max(worst, x);
  }
  assert.equal(m.live.get(), 200);
  assert.equal(m.view.get(), view0, '结构那一份没换：时间线一次都不重画');
  assert.equal(m.get().units, units, '单元原样');
  t.diagnostic(`逐字一拍最慢 ${worst.toFixed(3)} 毫秒（会话 ${units.length} 个回合、${full().rows.length} 行）`);
  assert.ok(worst < 5, `逐字一拍用了 ${worst.toFixed(1)} 毫秒`);
  // 对照：动到的是前面回合里的行，不是最后一轮的逐字追加——那就得重算
  const early = units[0].rows.find((r) => r.kind === 'reasoning');
  const before = m.view.get();
  w.store.push({ kind: 'deltas', deltas: [{ op: 'row.delta', rowId: early.rowId, path: 'text', append: '字' }] });
  assert.notEqual(m.view.get(), before);
});

T('定格的回合来了行：新追加的一行只重装那一个回合；已有的一行就地改了，点名的那个回合必须重装', async (t) => {
  const w = world(t, full());
  const m = w.mk();
  const Bad = await mutant('harness/flow/convmodel.js',
    'recompute(touchedTurns(deltas, rowUnit) || undefined);', 'recompute();');
  const bad = w.mk(Bad.convModel);
  const kept = (a, b, i) => a.every((u, k) => k === i || u === b[k]);
  const i = m.get().units.findIndex((u) => u.rows.length === expBig());
  // 迟来的一整行：行号最大、回合号是前面那个做完的回合
  const b0 = m.get().units;
  const src = b0[i].rows.find((r) => r.kind === 'tool_call' && r.status === 'success');
  const row = Object.assign({}, src, { rowId: whole().at(-1).rowId + 1, at: src.at + 1000, tid: 'toolu_late', output: '迟来的输出' });
  w.store.snap = Object.assign({}, w.store.snap, { rows: w.store.snap.rows.concat([row]) });
  const [, x] = timed(() => w.store.push({ kind: 'deltas', deltas: [{ op: 'row.appended', row }] }));
  const b1 = m.get().units;
  assert.deepEqual([b1.length, b1[i].rows.length], [b0.length, b0[i].rows.length + 1]);
  assert.notEqual(b1[i], b0[i]);
  assert.ok(kept(b1, b0, i), '其余回合原样复用');
  assert.equal(bad.get().units[i].rows.length, b0[i].rows.length + 1);
  // 已有的一行就地改了（工具跑着跑着出了错）：对象还是那一个，内容变了
  const c0 = bad.get().units;
  const hit = b1[i].rows.find((r) => r.kind === 'tool_call' && r.status === 'success');
  hit.status = 'error';
  hit.output = '跑到一半出错了';
  const [, y] = timed(() => w.store.push({ kind: 'deltas', deltas: [{ op: 'row.upserted', row: hit }] }));
  const b2 = m.get().units;
  assert.notEqual(b2[i], b1[i], '点名的那个回合重装了');
  assert.ok(kept(b2, b1, i));
  assert.equal(bad.get().units[i], c0[i], '对照：不点名的变异体把改过的行还当原样');
  t.diagnostic(`落在 ${b0[i].rows.length} 行的回合里：追加一行 ${x.toFixed(1)} 毫秒，改一行 ${y.toFixed(1)} 毫秒`);
  assert.ok(x < 400 && y < 400, `重算太慢：追加 ${x.toFixed(0)} 毫秒、改 ${y.toFixed(0)} 毫秒`);
});

// ====================================================================== 投影仓库

T('冷连接只要尾部一窗：订阅带首屏行数，帧到了手里 60 行、前头还有；这一拍不写垫片', async (t) => {
  const w = served(t);
  const f = connect(w, data.head);
  assert.deepEqual(query(f.url), { sid: SID, topic: 'main', tail: String(TAIL) });
  assert.equal(w.store.status, 'live');
  assert.deepEqual(w.store.snap.rows, head().rows);
  assert.deepEqual([w.store.snap.older, w.store.snap.firstRowId, w.store.seq], [true, head().firstRowId, head().seq]);
  assert.deepEqual(kinds(w.events), ['status', 'snapshot']);
  assert.deepEqual(w.applied, [], '快照不经过增量推进器');
  assert.deepEqual(w.puts, [], '快照到达这一拍不写');
  // 对照：手里这一份不是整窗
  assert.notEqual(w.store.snap.rows.length, full().rows.length);
});

T('一路取到某一行在手里为止（要投影的第 1 行）：每趟要满一页、页页首尾相接、只通知一次，手里的与全量投影逐行一致', async (t) => {
  const w = served(t, { pages: (q) => cut(whole(), +q.before, +q.limit || 0) });
  connect(w, data.head);
  w.events.length = 0;
  const t0 = performance.now();
  assert.equal(await w.store.loadOlder(1), true);
  const ms = performance.now() - t0;
  const trips = Math.ceil((head().firstRowId - 1) / PAGE);
  assert.equal(w.calls.length, trips);
  let before = head().firstRowId;
  for (const q of w.calls) {
    assert.deepEqual(q, { sid: SID, before: String(before), limit: String(PAGE) });
    before = cut(whole(), before, PAGE).rows[0].rowId;
  }
  assert.deepEqual(kinds(w.events), ['older']);
  assert.deepEqual([w.store.snap.rows.length, w.store.snap.older, w.store.snap.firstRowId], [whole().length, false, 1]);
  assert.deepEqual(w.store.snap.rows, whole());
  t.diagnostic(`一路取到第 1 行 ${trips} 趟 ${w.calls.length} 次请求，应答即刻到位时仓库把页接起来共 ${ms.toFixed(1)} 毫秒`);
  // 对照：大页改成小页，请求里要的行数就不是一页 200 了
  const Bad = await mutant('harness/v4store.js', 'var OLDER_BIG_PAGE = 200;', 'var OLDER_BIG_PAGE = 60;');
  const b = served(t, { pages: (q) => cut(whole(), +q.before, +q.limit || 0), Ctor: Bad.V4Store });
  connect(b, data.head);
  b.calls.length = 0;
  await b.store.loadOlder(1);
  assert.equal(b.calls[0].limit, '60');
});

T('翻一页是一页：不带参数取服务端的默认页，接在手里的最前面，与后端给的那一页一致', async (t) => {
  const w = served(t, { pages: (q) => cut(whole(), +q.before, +q.limit || 0) });
  connect(w, data.head);
  w.events.length = 0;
  assert.equal(await w.store.loadOlder(), true);
  assert.deepEqual(w.calls, [{ sid: SID, before: String(head().firstRowId) }]);
  assert.deepEqual(w.store.snap.rows, data.older.rows.concat(head().rows));
  assert.deepEqual([w.store.snap.older, w.store.snap.firstRowId], [true, data.older.rows[0].rowId]);
  assert.deepEqual(kinds(w.events), ['older']);
  // 对照：要满一页的那一趟，请求里带着上限
  await w.store.loadOlder(0, PAGE);
  assert.deepEqual(w.calls[1], { sid: SID, before: String(data.older.rows[0].rowId), limit: String(PAGE) });
});

T('带着垫片来（上次翻到了回合窗里面更前面的地方）：订阅报它已有的第一行，一帧补齐，已经取到的页不用重取', (t) => {
  const far = data.sinceFar.data.snapshot;
  const w = served(t, { storage: { [PAD]: JSON.stringify({ snapshot: far, toSeq: 5, inc: data.inc }) } });
  w.store.connect();
  assert.deepEqual(kinds(w.events), ['snapshot', 'status'], '垫片同步先到，再报连接中');
  assert.equal(w.store.snap.rows.length, far.rows.length);
  const f = Feed.all[0];
  assert.deepEqual(query(f.url), { sid: SID, topic: 'main', from: String(far.firstRowId) });
  f.ack({ epoch: data.epoch, inc: data.inc, mode: 'snapshot' });
  f.emit('frame', data.sinceFar.data);
  assert.deepEqual(ids(w.store.snap.rows), ids(far.rows));
  assert.ok(rising(ids(w.store.snap.rows)) && ids(w.store.snap.rows)[0] === far.firstRowId);
  assert.equal(w.store.snap.rows.length, full().rows.length + 150, '比整个回合窗还往前 150 行');
  assert.equal(w.store.seq, far.seq);
  assert.equal(w.calls.length, 0, '已经取到的页不用重取');
  // 对照：没有垫片的冷连接是另一种订阅——报首屏行数，不报已有的第一行
  const cold = served(t);
  connect(cold, data.head);
  assert.deepEqual(query(Feed.all[0].url), { sid: SID, topic: 'main', tail: String(TAIL) });
});

T('垫片写盘：取到头之后隔一会儿写一回，写的是那一刻的全量投影与游标', async (t) => {
  const w = served(t, { pages: (q) => cut(whole(), +q.before, +q.limit || 0) });
  connect(w, data.head);
  const p = w.store.loadOlder(1);
  await p;
  assert.deepEqual(w.puts, [], '这一拍不写');
  const t0 = performance.now();
  await w.c.advance(300);
  const ms = performance.now() - t0;
  assert.equal(w.puts.length, 1);
  const [key, pad] = w.puts[0];
  assert.deepEqual([key, pad.snapshot.rows.length, pad.toSeq, pad.inc], [PAD, whole().length, head().seq, data.inc]);
  assert.deepEqual(ids(pad.snapshot.rows), ids(whole()));
  const cap = Math.ceil(whole().length);                // 每行一毫秒的余量（三千行实测三十几毫秒）
  t.diagnostic(`${SRC_NAME}：写一回垫片（${whole().length} 行）${ms.toFixed(1)} 毫秒`);
  assert.ok(ms < cap, `写垫片用了 ${ms.toFixed(0)} 毫秒`);
});

// ====================================================================== 导轨

/** 有开口提问的回合：头一条不以续接总结那句话开头的用户消息就是它。 */
const asksOf = (u) => u.rows.some((r) => r.kind === 'user_input' && !CONTINUED.test(String(r.text || '').trim()));
const oneLine = (x) => String(x || '').split(/\s+/).filter(Boolean).join(' ');

T('导轨的刻度：快照带的回合清单一项一枚、按行序，窗口之外的回合也在——不为画刻度取一页；每一枚记的第一行、提问行与全量投影对得上', async (t) => {
  const w = world(t, head(), route);          // 手里只有尾部一窗
  const m = w.mk();
  const ticks = m.ticks.get();
  const rows = whole();
  // 这里自己数：全量投影里有开口提问的回合各一枚
  const want = expected(rows).filter((u) => u.turnId && asksOf(u));
  assert.deepEqual(ticks.map((x) => x.key), want.map((u) => u.turnId), '有开口提问的回合各一枚、按行序');
  assert.equal(ticks.length, data.head.data.snapshot.turns.length, '与快照帧里带的清单一样多');
  assert.ok(ticks.length >= 2, '够出导轨');
  for (const x of ticks) {
    const u = want.find((y) => y.turnId === x.key);
    const ask = u.rows.find((r) => r.kind === 'user_input' && !CONTINUED.test(String(r.text || '').trim()));
    assert.deepEqual([x.at, x.rowId], [u.rows[0].rowId, ask.rowId], '第一行、开口那条提问的行号');
    assert.deepEqual([rows[x.at - 1].turnId, rows[x.rowId - 1].kind], [x.key, 'user_input'], '行号指的就是投影里的那一行');
    const plain = oneLine(ask.text);
    assert.ok(x.text === plain || (plain.length > 160 && x.text === plain.slice(0, 160) + '…'), '预览是提问压成一行（太长截到 160 加省略号）');
    assert.deepEqual(Object.keys(x).sort(), ['at', 'key', 'rowId', 'text'], '刻度只有四个字段：大小统一，不按回合行数分档');
  }
  const lens = ticks.map((x) => rows.filter((r) => r.turnId === x.key).length);
  assert.ok(Math.max(...lens) >= 40 && Math.min(...lens) < 40, '这份会话里大回合与小回合都有：刻度照样一样大（用户令「还不如开始的一样的大小」）');
  const units = m.get().units;
  // 一个回合的开头在不在手里：窗口常常正是从一个回合中间截断的，那个回合的后半截在手里、那一问不在
  const held = (x) => units.some((u) => u.turnId === x.key && u.rows.length && u.rows[0].rowId <= x.at);
  assert.ok(ticks.filter((x) => !held(x)).length >= ticks.length - 2, '绝大多数刻度的回合开头在窗口之外：刻度不靠手里有多少行');
  // 点一枚去哪儿：开头在手里的现在跳，最后一轮的那一枚贴底，开头不在手里的先取到它的第一行
  const last = units[units.length - 1].turnId;
  ticks.forEach((x, k) => assert.deepEqual(railTarget(ticks, units, k),
    { key: x.key, bottom: last === x.key, need: held(x) ? 0 : x.at }, x.key));
  assert.ok(units.some((u) => u.turnId && !u.header && ticks.some((x) => x.key === u.turnId && !held(x))),
    '开头那个回合被截断、它在清单里：这一枚要走先取再跳');
  // 读在每个回合上：亮的是它之前（含）最近的有提问的那一枚
  units.forEach((u) => {
    const k = railActive(ticks, u.rows[0].rowId, false);
    assert.ok(ticks[k] && ticks[k].at <= u.rows[0].rowId && (k === ticks.length - 1 || ticks[k + 1].at > u.rows[0].rowId), u.turnId);
  });
  assert.equal(railActive(ticks, 0, true), ticks.length - 1, '贴底亮最后一枚');
  assert.ok(ticks.every((x) => !x.text.startsWith('This session is being continued')), '续接总结不成刻度');
  await settle(w, m);
  assert.ok(w.calls.length >= 1 && w.calls.every((c) => c[0] === 0), '取页只有自动补齐那一种，没有为画刻度取的');
  assert.equal(m.ticks.get(), ticks, '补齐落地之后刻度原样');
});

T('点了窗口之外的一枚：把历史取到那个回合在手里为止——取到它的第一行所在的页就停、不取到头；到了手里那一枚就能直接跳', async (t) => {
  // 每一枚各用一个新世界：连着点的话后两枚已经被前一次取页带进手里，那就是「在手里直接跳」了
  const probe = world(t, head(), route);
  const pm = probe.mk();
  const ticks = pm.ticks.get();
  await settle(probe, pm);
  const out = ticks.filter((x) => !pm.get().units.some((u) => u.turnId === x.key && u.rows.length && u.rows[0].rowId <= x.at));
  assert.ok(out.length >= 3, '有开头不在手里的刻度');
  for (const x of [out[0], out[Math.floor(out.length / 2)], out[out.length - 1]]) {
    let asked = 0;
    const w = world(t, head(), (before, want) => { asked++; return route(before, want); });
    const m = w.mk();
    await settle(w, m);
    assert.deepEqual(m.ticks.get(), ticks, '同一份刻度');
    const k = ticks.indexOf(x);
    const first = w.store.snap.rows[0].rowId;
    assert.deepEqual(railTarget(ticks, m.get().units, k), { key: x.key, bottom: false, need: x.at }, '开头还不在手里：先取');
    const trips = asked;
    assert.equal(await m.loadOlder(x.at), true, '导轨发起的那一趟');
    const pages = Math.ceil((first - x.at) / PAGE);
    assert.equal(asked - trips, pages, `取到第 ${x.at} 行：${pages} 页，没有多取`);
    assert.ok(w.store.snap.rows[0].rowId <= x.at, '那个回合的第一行在手里了');
    // 这一趟自己取没取到投影的第一行，照页数算：离开头不到一页的那几枚，点它就连带取到头
    const reached = first - pages * PAGE <= whole()[0].rowId;
    assert.equal(w.store.snap.older, !reached, reached ? '连带取到头了' : '没取到头：更早的还在');
    await settle(w, m);
    assert.ok(m.get().units.some((u) => u.turnId === x.key), '那个回合到了手里');
    assert.deepEqual(railTarget(m.ticks.get(), m.get().units, k), { key: x.key, bottom: false, need: 0 }, '在手里了：现在跳');
    assert.deepEqual(m.ticks.get(), ticks, '取页不换刻度：清单是全量的');
  }
  // 对照：要的是投影的第 1 行才取到头
  const all = world(t, head(), route);
  const am = all.mk();
  await settle(all, am);
  assert.equal(await am.loadOlder(1), true);
  await settle(all, am);
  assert.deepEqual([all.store.snap.rows[0].rowId, all.store.snap.older], [whole()[0].rowId, false]);
});

T('会话接着往下走，新的一问补一枚刻度：记那个回合的第一行与提问；只到了回合头不补', (t) => {
  const w = world(t, full());
  const m = w.mk();
  const before = m.ticks.get();
  const src = m.get().units.find((u) => u.user);
  const base = whole().at(-1).rowId;
  // 头从全量投影里取：窗口里第一个回合的头多半在窗外，单元自己的行里没有它。投影里别的种类的行不进展示模型，
  // 所以补的这一行得真的是一条回合头（带上 kind）
  const headRow = Object.assign({}, whole().find((r) => r.kind === 'turn_header' && r.turnId === src.key),
    { rowId: base + 1, turnId: 't-new', state: 'running' });
  assert.equal(headRow.kind, 'turn_header', '补的那一行是回合头');
  const ask = Object.assign({}, src.user, { rowId: base + 2, turnId: 't-new', text: '接着做\n第二行' });
  const add = (row) => {
    w.store.snap = Object.assign({}, w.store.snap, { rows: w.store.snap.rows.concat([row]) });
    w.store.push({ kind: 'deltas', deltas: [{ op: 'row.appended', row }] });
  };
  add(headRow);
  assert.equal(m.ticks.get(), before, '只到了回合头');
  add(ask);
  assert.deepEqual(m.ticks.get(), before.concat([{ key: 't-new', at: base + 1, rowId: base + 2, text: '接着做 第二行' }]),
    '头与提问两行，补上的刻度与清单里的一样四个字段');
  add(Object.assign({}, ask, { rowId: base + 3, text: '进行中续话' }));
  assert.equal(m.ticks.get().length, before.length + 1, '一个回合里的第二条提问不另列');
});

// ====================================================================== React 组件

T('逐回合渲染：每一行都有节点、顺序与展示模型一致（默认、全摊开、过程段全收起、「已工作」也收起），没有一行画两遍', (t) => {
  watchErrors(t);
  const m = world(t, full()).mk();
  const { ctx, vm } = view(m);
  const units = m.get().units;
  // 两样开合各动一样：过程段与回合整体的「已工作」；null 是这一态不动它，沿用上一态留下的
  const states = [['默认', null, null], ['全摊开', true, true], ['过程段全收起', false, null], ['已工作也收起', null, false]];
  for (const [label, seg, hist] of states) {
    for (const u of units) {
      if (seg !== null) for (const it of u.items || []) if (it.type === 'work') vm.mem.open.set(it.key, seg);
      if (hist !== null) vm.mem.hist.set(u.key, hist);
    }
    const all = [];
    for (const u of units) {
      const got = rowsIn(draw(ctx, u));
      assert.deepEqual(got, laid(u, (x) => segOpen(vm.mem, x), histOpen(vm.mem, u)), u.key + '（' + label + '）');
      if (seg === true && hist === true) all.push(...got);
    }
    if (seg === true && hist === true) {
      assert.equal(new Set(all).size, all.length, '没有一行画两遍');
      // 「回合多」的回合窗只有最后二十二个用户回合，行数天然少；下界按源给，别放水
      assert.ok(all.length > (SRC_NAME === MANY ? 400 : 2500), `摊开来画的行数到了（${all.length}）`);
    }
    if (seg === false) {
      // 对照：镜像里过程段的条目照出，收着的段就对不上
      const u = units.find((x) => x.items.some((it) => it.type === 'work'));
      assert.notDeepEqual(rowsIn(draw(ctx, u)), laid(u, () => true, histOpen(vm.mem, u)));
    }
    if (hist === false) {
      // 对照：镜像里打了记号的条目照出，「已工作」收着就对不上
      const u = units.find((x) => x.histCount > 0);
      assert.ok(u, '前提：有收得起来的回合');
      assert.notDeepEqual(rowsIn(draw(ctx, u)), laid(u, (x) => segOpen(vm.mem, x), true));
    }
  }
});

T('最大的那个回合摊开来画：工具行、思考行、正文、用户气泡、并进来的分割线都在；没点开的详情不建，点开了才建', (t) => {
  watchErrors(t);
  const m = world(t, full()).mk();
  const { ctx, vm } = view(m);
  const unit = m.get().units.find((u) => u.rows.length === expBig());
  vm.mem.hist.set(unit.key, true);
  for (const it of unit.items) if (it.type === 'work') vm.mem.open.set(it.key, true);
  const flat = unit.items.flatMap((it) => (it.type === 'work' ? it.items : [it]));
  const nOf = (type) => flat.filter((it) => it.type === type).length;
  assert.deepEqual(['tool', 'think', 'text', 'user', 'mark'].map((x) => nOf(x) > 0), [true, true, true, true, true],
    '对照的前提：这个回合里五样都有');
  const html = draw(ctx, unit);
  const count = (re) => (html.match(re) || []).length;
  assert.equal(count(/ class="fl-tool(?: run)?(?: fail)?"/g), nOf('tool'));
  assert.equal(count(/ class="fl-think(?: open)?"/g), nOf('think'));
  assert.equal(count(/ class="fl-row fl-text(?: can-rewind)?"/g), nOf('text'));
  assert.equal(count(/ class="fl-row fl-user(?: longfold)?"/g), nOf('user') + 1, '开口那一条，加上进行中续话的');
  assert.equal(count(/ class="fl-mark"/g), nOf('mark'), '并进来的分割线：过程摊开着，它夹在前后的段之间');
  assert.ok(html.includes(esc(unit.user.text)), '用户气泡的文字在');
  assert.ok(unit.items.filter((it) => it.type === 'text').every((it) => html.includes(renderMd(it.row.text))), '正文按 Markdown 渲染的结果在');
  // 出错的工具行把输出开头写进行上的提示（title），不算详情
  // 详情体是这个回合里唯一会成块出工具输出的地方：按它数，不按文字找——合成内容的词是同一批随机拼的，
  // 一条输出的开头会与别处的正文、出错行的提示撞上
  const outs = tools(flat).slice(0, 8);
  assert.ok(outs.length >= 4);
  assert.equal(count(/ class="fl-tbody/g), 0, '没点开的详情不建');
  for (const it of outs) vm.mem.tools.set(it.row.rowId, true);
  const open = draw(ctx, unit);
  assert.equal((open.match(/ class="fl-tbody/g) || []).length, outs.length, '点开了才建，点开几条建几块');
  const ran = outs.find((it) => it.row.tool === 'Bash');
  assert.ok(open.includes('<pre class="fl-tout">' + esc(ran.row.output) + '</pre>'), '命令行点开，详情体里就是它的输出');
  assert.ok(open.length > html.length);
});

/** 有输出、没出错的几条工具行（出错的会把输出开头写进行上的提示，不算详情）。 */
function tools(flat) {
  return flat.filter((it) => it.type === 'tool' && it.row.output && it.row.status !== 'error');
}

T('结论上的完成时刻：当天的只写时刻，过了午夜改写成「昨天」', async (t) => {
  watchErrors(t);
  const unit = world(t, full()).mk().get().units.find((u) => !u.loose && !u.running && u.final);
  assert.ok(unit, '有一个做完的、有结论的回合');
  const item = unit.final;
  const done = new Date(toMs(item.row.at));
  const hm = (d) => String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  const day = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const when = (c, Ctor = TextRow) => draw(c, unit, Ctor, { unit, item, isLast: true }).match(/<time>([^<]*)<\/time>/)[1];
  let at = day(done) + 23 * 3600e3 + 59 * 60e3;        // 「现在」：这条结论落定的那一天，快到午夜
  const m = world(t, full(), null, () => at).mk();
  const ctx = view(m).ctx;
  assert.equal(m.get().dayAt, day(done));
  assert.equal(when(ctx), hm(done));
  // 对照：过了午夜仓库不通知，结论上的时刻就不翻
  const Deaf = await mutant('harness/flow/convmodel.js', 'tick() {', 'tick() { return;');
  const deaf = view(world(t, full(), null, () => at).mk(Deaf.convModel)).ctx;
  at = day(done) + 86400e3 + 3600e3;
  m.tick();
  assert.equal(when(ctx), '昨天 ' + hm(done));
  assert.equal(when(deaf), hm(done));
  // 对照：时刻不跟「今天哪天」走的写法，写成带年份的全格式
  const Bad = await mutant('harness/flow/items.js', 'const dayAt = useSource(model.dayAt);', 'const dayAt = undefined;');
  assert.equal(when(ctx, Bad.TextRow), done.getFullYear() + '/' + (done.getMonth() + 1) + '/' + done.getDate() + ' ' + hm(done));
});

T('耗时的上界（Node 里渲染成 HTML 串）：默认、过程全摊开、工具详情全点开', (t) => {
  watchErrors(t);
  const m = world(t, full()).mk();
  const { ctx, vm } = view(m);
  const units = m.get().units;
  const run = (label, cap) => {
    let total = 0, worst = 0, bytes = 0;
    for (const u of units) {
      const [h, x] = timed(() => draw(ctx, u));
      total += x;
      worst = Math.max(worst, x);
      bytes += h.length;
    }
    t.diagnostic(`${label}：${units.length} 个回合合计 ${total.toFixed(0)} 毫秒，最慢的一个 ${worst.toFixed(0)} 毫秒，HTML ${(bytes / 1024).toFixed(0)} KB`);
    assert.ok(total < cap, `${label}：合计 ${total.toFixed(0)} 毫秒，超过 ${cap}`);
  };
  run('默认（「已工作」收着）', 1500);
  for (const u of units) {
    vm.mem.hist.set(u.key, true);
    for (const it of u.items || []) if (it.type === 'work') vm.mem.open.set(it.key, true);
  }
  run('全摊开', 2000);
  let n = 0;
  for (const u of units) {
    for (const it of u.items.flatMap((x) => (x.type === 'work' ? x.items : [x]))) {
      if (it.type === 'tool') { vm.mem.tools.set(it.row.rowId, true); n++; }
    }
  }
  run(n + ' 条工具行的详情全点开', 5000);
});

// ====================================================================== 子代理窗格：同一份会话按子代理投影的形态再走一遍
// 子窗格里是同一套会话流，行来自翻译层（harness/flow/subshape.js）：服务端给子代理的那一份投影没有回合头、行上没有
// 回合号、结论也不进行流。这里把全量投影照那个口径翻成子代理的形态，再走翻译层、展示模型与组件。

let subCache = { live: null, settled: null };    // 当前这一个数据源的两种子代理形态：每条用例开头清一回（换源不带过去）
const opens_ = (r) => r.kind === 'user_input' && !CONTINUED.test(String(r.text || '').trim());
/** 全量投影翻成子代理那一份投影的形态，照服务端给子代理的口径：没有回合头、标记行与子代理镜像行，行上没有回合号；
 *  派发消息压掉首尾空白截到一千二百字（以「<」开头的、投递指令那一条不进行流），正文截到两千字；最终的结论不进行流，
 *  只在状态里（最后一条正文的全文，最多八千字）。
 *  最后一轮一个字都还没说的（只有派发消息：问了还没答，或者刚起跑），那一份是「在跑」、没有结论。settled 给了就把
 *  这一轮去掉，看定稿的样子：做完了，结论是最后一个有输出的那一轮的最后一条正文；不给就原样。
 *  一条派发消息就是一轮：同一轮里的第二条用户消息、压缩续接的总结之后又说的，在子代理那一份里都是新一轮。 */
function subForm(settled) {
  const key = settled ? 'settled' : 'live';
  if (subCache[key]) return subCache[key];
  const rows = [];
  for (const r of whole()) {
    if (r.kind === 'turn_header' || r.kind === 'marker' || r.kind === 'peer_notify' || r.kind === 'subagent') continue;
    const row = Object.assign({}, r, { turnId: 's' });
    delete row.streaming;
    if (row.kind === 'user_input') {
      const text = String(row.text || '').trim();
      if (text[0] === '<' || text.startsWith('[handback-send-enforce]')) continue;
      row.text = text.slice(0, 1200);
    }
    if (row.kind === 'assistant_text') row.text = String(row.text || '').slice(0, 2000);
    rows.push(row);
  }
  const lastAsk = (rs) => { let k = rs.length - 1; while (k > 0 && !opens_(rs[k])) k--; return k; };
  let cut = rows;
  let at = lastAsk(rows);
  if (settled && !rows.slice(at + 1).some((r) => r.kind === 'assistant_text')) { cut = rows.slice(0, at); at = lastAsk(cut); }
  const texts = cut.slice(at + 1).filter((r) => r.kind === 'assistant_text');
  const done = texts.length > 0;
  const wholeText = done ? String(whole().find((r) => r.rowId === texts.at(-1).rowId).text || '') : '';
  subCache[key] = {
    rows: cut,
    state: { done, err: false, final: done ? wholeText.slice(0, 8000) : '', _doneAt: done ? toMs(cut.at(-1).at) : 0 },
  };
  return subCache[key];
}
/** 子代理形态的那批行按规则该分成哪些回合——这里自己分一遍，不调被测的翻译层：一条派发消息开一个（压缩续接的总结
 *  也是用户消息，但不开）；派发消息之前就有的行自成一个没有开口的回合。返回 [{ opens, rows: [行号…] }]。 */
function expectedSub(rows) {
  const out = [];
  let cur = null;
  for (const r of rows) {
    if (!cur || opens_(r)) { cur = { opens: opens_(r), rows: [] }; out.push(cur); }
    cur.rows.push(r.rowId);
  }
  return out;
}
const normWs = (s) => String(s || '').replace(/\s+/g, ' ').trim();
/** 带翻译层的展示模型仓库（world 的 mk 只换构造器，这里包一层）。 */
const shaped = (shape) => (store, opt) => convModel(store, Object.assign({ shape: shape || createSubShape() }, opt));
const subState = (sub) => (sub.state.done ? (sub.state.err ? 'error' : 'success') : 'running');
/** 翻译层交出来的行按回合切开：每一轮是头之后的那些行。 */
function roundsOf(snap) {
  const got = [];
  for (const x of snap.rows) {
    if (x.kind === 'turn_header' || !got.length) got.push([]);
    if (x.kind !== 'turn_header') got[got.length - 1].push(x);
  }
  return got;
}

T('子代理窗格的翻译层：整份会话翻回来，回合数与每个回合的行都与按规则分出来的一样，一行不丢；做完了结论落在最后', async (t) => {
  subCache = { live: null, settled: null };
  const sub = subForm(true);
  assert.equal(sub.state.done, true, '定稿的形态');
  const exp = expectedSub(sub.rows);
  const [snap, ms] = timed(() => createSubShape().snapshot(sub));
  const heads = snap.rows.filter((x) => x.kind === 'turn_header');
  assert.ok(exp.length >= 20 && sub.rows.length >= 2000, `${SRC_NAME}：子代理形态 ${sub.rows.length} 行、${exp.length} 轮`);
  assert.equal(heads.length, exp.length, '一条派发消息一个回合');
  const got = roundsOf(snap);
  const real = (x) => Math.floor(x.rowId) === x.rowId;      // 翻译层合成的行用小数行号排在真实行之间
  const final = normWs(sub.state.final);
  const rowOf = new Map(sub.rows.map((r) => [r.rowId, r]));
  for (let k = 0; k < exp.length; k++) {
    const lines = got[k].filter(real).map((x) => x.rowId);
    const made = got[k].filter((x) => !real(x));
    const isLast = k === exp.length - 1;
    // 最后一轮的结论：正文就是它的不另补；正文顶到两千字、又是结论的开头的，那一截不画（只画结论）；否则补在最后
    const texts = isLast ? exp[k].rows.map((id) => rowOf.get(id)).filter((r) => r.kind === 'assistant_text') : [];
    const same = isLast && texts.length && normWs(texts.at(-1).text) === final;
    const cut = isLast && texts.length && texts.at(-1).text.length >= 2000 && final.startsWith(normWs(texts.at(-1).text));
    assert.deepEqual(lines, cut ? exp[k].rows.slice(0, -1) : exp[k].rows, `第 ${k + 1} 轮的行`);
    assert.deepEqual(made.map((x) => x.kind), isLast && !same ? ['assistant_text'] : [], `第 ${k + 1} 轮合成的行`);
    if (made.length) {
      assert.equal(normWs(made[0].text), final, '补的就是结论');
      assert.equal(got[k].at(-1), made[0], '结论是这一轮的最后一行');
    }
    // 头：从这一轮第一行的时刻起，到最后一行为止（只有一条派发消息的回合工时就是零）；最后一轮看状态
    const ats = exp[k].rows.map((id) => toMs(rowOf.get(id).at)).filter(Boolean);
    const state = isLast ? subState(sub) : 'success';
    assert.equal(heads[k].startedAt, Math.min(...ats), `第 ${k + 1} 轮从什么时候起`);
    assert.equal(heads[k].state, state, `第 ${k + 1} 轮的状态`);
    if (state === 'running') assert.deepEqual([heads[k].endedAt, heads[k].activeMs], [0, 0]);
    else {
      assert.equal(heads[k].endedAt, isLast ? Math.max(sub.state._doneAt, Math.max(...ats)) : Math.max(...ats), `第 ${k + 1} 轮到什么时候`);
      assert.equal(heads[k].activeMs, heads[k].endedAt - heads[k].startedAt);
    }
  }
  assert.deepEqual([snap.state.busy, snap.state.model !== ''], [false, true], '做完了：不忙；实跑的模型从行上带到状态里');
  t.diagnostic(`${SRC_NAME}：子代理投影的形态（${sub.rows.length} 行、${exp.length} 轮）翻成会话流的行 ${ms.toFixed(1)} 毫秒`);
  assert.ok(ms < 200, `翻成会话流的行用了 ${ms.toFixed(0)} 毫秒`);
  // 对照：压缩续接的总结也当成新的一轮
  const summaries = sub.rows.filter((r) => r.kind === 'user_input' && !opens_(r)).length;
  assert.ok(summaries > 0, '这份会话里有压缩续接的总结');
  const bad = await mutant('harness/flow/subshape.js', "return row.kind === 'user_input' && !isContinued(row);", "return row.kind === 'user_input';");
  assert.equal(bad.createSubShape().snapshot(sub).rows.filter((x) => x.kind === 'turn_header').length, exp.length + summaries,
    '变异体：每一段总结多出一轮');
});

T('子代理窗格里的展示模型与组件：整份会话算成视图模型多快；每个回合都有头、画出来行都有节点、顺序与展示模型一致，谁也没丢', async (t) => {
  watchErrors(t);
  subCache = { live: null, settled: null };
  const sub = subForm(true);
  const exp = expectedSub(sub.rows);
  const w = world(t, { rows: sub.rows, state: sub.state, seq: 0, epoch: 'e1', older: true });
  const [, ms] = timed(() => w.mk(shaped()).get());          // 量的是建仓库那一趟（翻行 + 算展示单元）
  const m = w.mk(shaped());
  const s = m.get();
  assert.equal(s.units.length, exp.length);
  assert.ok(s.units.every((u) => u.header && !u.loose), '每个回合都有头：窗格不用为开头取页');
  assert.equal(s.older, false, '子代理的投影一次全给：前头没有页');
  assert.deepEqual(unnamed(s.units), []);
  assert.deepEqual(ids(s.units.flatMap((u) => u.rows).filter((r) => SHOWN.has(r.kind))), exp.flatMap((e) => e.rows),
    '每一行都在某一个回合里、顺序不变');
  const { ctx, vm } = view(m);
  ctx.sub = { agent: 'agent', type: 'Task', label: '任务', desc: '' };
  const [, drawMs] = timed(() => {
    for (const u of s.units) assert.deepEqual(rowsIn(draw(ctx, u)), laid(u, (seg) => segOpen(vm.mem, seg)), u.key);
  });
  // 做完了、没出事的最后一轮：最后一条正文是结论，带操作栏——窗格里能复制，不能回滚主会话
  const lastUnit = s.units.at(-1);
  assert.deepEqual([lastUnit.running, !!lastUnit.final], [false, true], '最后一轮有结论');
  const last = draw(ctx, lastUnit);
  assert.ok(last.includes('class="h-acopy"') && !last.includes('data-hg-rewind') && !last.includes('h-resend'), '窗格里的结论能复制、不能回滚主会话，派给它的任务没有重发');
  t.diagnostic(`${SRC_NAME}：子代理形态 ${sub.rows.length} 行、${exp.length} 轮算成视图模型 ${ms.toFixed(1)} 毫秒，逐回合画成 HTML ${drawMs.toFixed(1)} 毫秒`);
  assert.ok(ms < 600, `算成视图模型用了 ${ms.toFixed(0)} 毫秒`);
  // 对照：回合开头不补头
  const bad = await mutant('harness/flow/subshape.js', 'rows.push(headRow(o.heads, rd, isLast, o.done, o.st));', '');
  const m2 = world(t, { rows: sub.rows, state: sub.state, seq: 0, epoch: 'e1' }).mk(shaped(bad.createSubShape()));
  assert.equal(m2.get().units.every((u) => u.header), false, '变异体：回合没有头（窗格会去为开头取页）');
  assert.equal(await m2.loadOlder(), false, '不管有没有头，子窗格都不往前取');
});

T('子代理还在跑、整份过程都在手里：每来一条增量重算一遍视图模型多贵；新行都落在最后一轮里，新的一条派发消息另起一轮', async (t) => {
  subCache = { live: null, settled: null };
  const sub = subForm(false);
  const exp = expectedSub(sub.rows);
  // 在跑：末轮还没定稿（两个数据源的末轮都已经答了，这里把它拨回在跑的样子）
  const running = Object.assign({}, sub.state, { done: false, final: '' });
  const w = world(t, { rows: sub.rows, state: running, seq: 0, epoch: 'e1' });
  const m = w.mk(shaped());
  w.store.push({ kind: 'snapshot', snap: w.store.snap });
  assert.equal(m.get().units.at(-1).running, true);
  const last = sub.rows.at(-1);
  const costs = [];
  let n = last.rowId + 1;
  const add = (row) => {
    w.store.snap = Object.assign({}, w.store.snap, { rows: w.store.snap.rows.concat([row]) });
    costs.push(timed(() => w.store.push({ kind: 'deltas', deltas: [{ op: 'row.appended', row }] }))[1]);
  };
  for (let k = 0; k < 120; k++) {
    add(k % 3 === 0
      ? { rowId: n++, turnId: 's', kind: 'reasoning', at: last.at + k + 1, text: '又想了一段', model: 'm' }
      : { rowId: n++, turnId: 's', kind: 'tool_call', at: last.at + k + 1, tool: 'Read', input: { file_path: 'x' + k + '.js' },
          status: k % 3 === 2 ? 'error' : 'success', endedAt: last.at + k + 2 });
  }
  const s = m.get();
  assert.equal(s.units.length, exp.length, '都落在最后一轮里');
  assert.deepEqual(unnamed(s.units), []);
  assert.deepEqual(ids(s.units.at(-1).rows).slice(-120), Array.from({ length: 120 }, (_, k) => last.rowId + 1 + k));
  costs.sort((a, b) => a - b);
  const avg = costs.reduce((a, b) => a + b, 0) / costs.length;
  const p95 = costs[Math.floor(costs.length * 0.95)];
  // 这一遍重算贵在哪：翻行、算展示单元（带着记忆，只有最后一轮重新装配）、给行号建索引
  const shape = createSubShape();
  const [, t1] = timed(() => shape.snapshot(w.store.snap));
  const memo = newMemo();
  buildUnits(shape.snapshot(w.store.snap).rows, sub.state, NOW(), memo);
  const sh = shape.snapshot(w.store.snap);
  const [, t2] = timed(() => buildUnits(sh.rows, sh.state, NOW(), memo));
  const index = new Map();
  const [, t3] = timed(() => { for (const u of s.units) for (const r of u.rows || []) index.set(r.rowId, u.key); });
  t.diagnostic(`${SRC_NAME}：最后一轮在跑、${sub.rows.length} 行全在手里，每来一条增量重算视图模型平均 ${avg.toFixed(2)} 毫秒、九五成 ${p95.toFixed(2)} 毫秒、最大 ${costs.at(-1).toFixed(2)} 毫秒`
    + `（翻行 ${t1.toFixed(2)}、算展示单元 ${t2.toFixed(2)}、建索引 ${t3.toFixed(2)}）`);
  assert.ok(avg < 20 && p95 < 45, `每条增量重算视图模型平均 ${avg.toFixed(1)} 毫秒、九五成 ${p95.toFixed(1)} 毫秒`);
  add({ rowId: n++, turnId: 's', kind: 'user_input', at: last.at + 1000, text: '再跑一趟' });
  assert.deepEqual([m.get().units.length, m.get().units.at(-1).running, m.get().units.at(-2).running], [exp.length + 1, true, false],
    '新的一条派发消息另起一轮，上一轮跟着定格');
  // 对照：最后一轮不认为它在跑
  const bad = await mutant('harness/flow/subshape.js', 'const running = isLast && !done;', 'const running = false;');
  const w2 = world(t, { rows: sub.rows, state: sub.state, seq: 0, epoch: 'e1' });
  const m2 = w2.mk(shaped(bad.createSubShape()));
  w2.store.push({ kind: 'snapshot', snap: w2.store.snap });
  assert.equal(m2.get().units.at(-1).running, false, '变异体：子代理还在跑，窗格里却没有运行指示');
});

// ====================================================================== 按数据源注册：同一组用例各跑一遍
// 先合成的两份、后本会话真实的那份，换源之前把上一份放掉（几份帧都大，不同时拿在手里）。
let SRC_NAME = '';
const SOURCES = [{ name: '合成', file: OUT, load: () => probed },
  { name: MANY, file: MANY_OUT, load: () => make(MANY_OUT, null, 'many') }];
if (fs.existsSync(REAL_TURNS)) SOURCES.push({ name: '本会话', file: REAL_OUT, load: () => make(REAL_OUT, REAL_TURNS) });
for (const src of SOURCES) {
  describe(src.name + '的超大会话', () => {
    before(() => { if (!why) { SRC_NAME = src.name; data = src.load(); assert.equal(data.meta.source === 'real', src.name === '本会话', '来的是这个源的那一份'); } });
    after(() => { data = null; fs.rmSync(src.file, { force: true }); });
    for (const [name, fn] of CASES) test(name, why ? { skip: why } : {}, fn);
  });
}
