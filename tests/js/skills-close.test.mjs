// 技能面板（harness/skills.js）关了之后翻译不再续跑。
//
// 榜单描述是后端慢慢补的，面板开着时翻译分批续跑（定时补跑 + 自续）。面板关了之后没人看，
// 接着翻只是白耗翻译额度：从真实的源码里切出开关与两条续跑链，配上可控的假请求、由测试
// 推进的假时钟真跑。每条带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { clock } from './helpers/fake-clock.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const { timeout } = await web('core/timers.js');
const SKILLS = readWeb('harness/skills.js');
const ROWS = Array.from({ length: 10 }, (_, i) =>
  ({ key: 'o/r/' + i, name: 'r' + i, desc: 'english ' + i, source: 'x' }));

/** 面板的根节点、当前视图与两条请求（已安装、榜单）都可控的世界。 */
function skillWorld(t, src = SKILLS) {
  const c = clock(t);
  const fx = fakeFetch();
  const root = el('div');
  root.isConnected = true;
  const SK = { root, q: '', rows: null, inst: [], updates: {} };
  // 仓库替身：切出的加载 / 翻译函数往里落界面字段（loading 等），按真值收下；「重画」仍认
  // 落库口 skRenderHome 替身的调用计数（paints）
  const ui = { view: 'home', tab: 'top', topic: '全部', loading: false };
  const SK_UI = { get: () => ui, set(patch) { Object.assign(ui, typeof patch === 'function' ? patch(ui) : patch); } };
  const paints = [];
  const api = run([
    cut(src, 'function _skFetch(url, opts) {', '\n}\n'),
    src.includes('let _skAc = null;') ? cut(src, 'let _skAc = null;', '\n') + '\n' + cut(src, 'function _skLive() {', '\n}\n') : '',
    cut(src, 'function skRepoOpen() {', '\n}\n'),
    cut(src, 'function skRepoClose() {', '\n}\n'),
    cut(src, 'const _skReq = guard();', '\n'),
    cut(src, 'function skLoadHome() {', '\n}\n'),
    cut(src, 'let _skZhRounds = 0;', '\n'),
    cut(src, 'function skZhPatch() {', '\n}\n'),
    cut(src, 'function skLoadInstalled() {', '\n}\n'),
    cut(src, 'let _skInstZhRun = false, _skInstZhRounds = 0;', '\n'),
    cut(src, 'function skInstZhPatch() {', '\n}\n'),
  ].join('\n'), {
    SK, SK_UI, guard, timeout, fetch: fx.fetch, AbortController, document: { createElement: () => root },
    nodes: { wrap: { appendChild() {} } }, showBanner() {}, ICO16: { package: '' }, _skMount() {},
    skLoadStatus() {}, skRenderHome: () => paints.push('home'),
  }, 'return { skRepoOpen, skRepoClose };');
  return { ...api, c, fx, SK, root, paints,
    translates: () => fx.queue.filter((q) => q.url === '/api/skills/translate').length };
}
/** 打开面板，已安装与榜单都回来：榜单一到先翻一批，还排着两次补跑。 */
async function opened(t, src) {
  const w = skillWorld(t, src);
  w.skRepoOpen();
  await w.fx.reply(0, { ok: true, skills: [] });
  await w.fx.reply(1, { ok: true, rows: ROWS, source: 'skills.sh' });
  return w;
}

test('技能面板：开着的时候照常续跑——4 秒后接着翻，6 秒、15 秒的补跑也在', async (t) => {
  const w = await opened(t);
  assert.equal(w.translates(), 1, '榜单一到先翻一批');
  assert.equal(w.c.pending(), 2, '排着 6 秒、15 秒两次补跑');
  await w.fx.reply(2, { ok: true, map: {} });                   // 这一批没翻出来
  await tick();
  assert.equal(w.c.pending(), 3, '还有没译的：4 秒后再翻一批');
  await w.c.advance(6000);
  assert.equal(w.translates(), 3, '开着：4 秒、6 秒两次补跑各发一批');
  assert.equal(w.c.pending(), 1, '15 秒的那次还排着');
});

test('技能面板：补跑有上限——每批都没翻出来，发满五批就停，不会一直翻下去', async (t) => {
  const w = await opened(t);
  const done = new Set();                            // 已经回过的翻译请求
  for (let i = 0; i < 12; i++) {                     // 每一轮：在途的都回「没翻出来」，再让排着的补跑发出去
    w.fx.queue.forEach((q, at) => {
      if (q.url === '/api/skills/translate' && !done.has(q)) { done.add(q); w.fx.reply(at, { ok: true, map: {} }); }
    });
    await tick(); await tick();
    await w.c.advance(5000);
  }
  // 首批 1、定时补跑 2（6 秒、15 秒）、自续 2（第 1 批、第 3 批回来时轮数还没到顶，各排一次）；
  // 第 4 批回来时轮数已到顶，不再自续
  assert.equal(w.translates(), 5, '到顶之后不再发');
  assert.equal(w.c.pending(), 0, '也不再有排着的补跑');
});

test('对照（变异）：自续不看轮数——每批都没翻出来就一直翻下去，白耗翻译额度', async (t) => {
  const src = mutant(SKILLS, '_skZhRounds < 4', '_skZhRounds < 400');
  const w = await opened(t, src);
  const done = new Set();
  for (let i = 0; i < 12; i++) {
    w.fx.queue.forEach((q, at) => {
      if (q.url === '/api/skills/translate' && !done.has(q)) { done.add(q); w.fx.reply(at, { ok: true, map: {} }); }
    });
    await tick(); await tick();
    await w.c.advance(5000);
  }
  assert.ok(w.translates() > 5, '变异体：超过了上限还在发（发了 ' + w.translates() + ' 批）');
});

// ---- 已安装那一路的补译（skInstZhPatch）：在途时关了马上重开 ----

const INST = Array.from({ length: 10 }, (_, i) => ({ name: 'i' + i, desc: 'installed english ' + i }));
/** 已安装那一路的翻译请求（条目的 key 以 local: 开头）。 */
const instReqs = (w) => w.fx.queue.filter((q) => q.url === '/api/skills/translate' &&
  JSON.parse(q.body).items[0].key.startsWith('local:'));
/** 打开面板（已安装 10 张没译的卡、榜单为空），已安装那批的翻译发出去了、还没回来。 */
async function openedInst(t, src) {
  const w = skillWorld(t, src);
  w.skRepoOpen();
  await w.fx.reply(0, { ok: true, skills: INST });
  await w.fx.reply(1, { ok: true, rows: [], source: 'skills.sh' });
  return w;
}

test('技能面板：已安装卡的补译在途时关了马上重开——链不断，新面板里接着翻', async (t) => {
  const w = await openedInst(t);
  assert.equal(instReqs(w).length, 1, '已安装那批先翻一批');
  const old = w.fx.queue.indexOf(instReqs(w)[0]);
  w.skRepoClose();
  const base = w.fx.queue.length;
  w.skRepoOpen();                                   // 上面那一批还在途
  await w.fx.reply(base, { ok: true, skills: INST });
  await w.fx.reply(base + 1, { ok: true, rows: [], source: 'skills.sh' });
  assert.equal(instReqs(w).length, 1, '上一批还在途：重开不叠着发');
  await w.fx.reply(old, { ok: true, map: {} });    // 旧的那批回来：没翻出来
  await tick(); await tick();
  await w.c.advance(4000);
  assert.equal(instReqs(w).length, 2, '续跑接上了：新面板里接着翻');
});

test('对照（变异）：已安装卡的续跑认这一批发出去时那一把信号——关了马上重开，链断在这里', async (t) => {
  const src = mutant(mutant(SKILLS, '  _skInstZhRun = true;', '  const ac = _skAc;\n  _skInstZhRun = true;'),
    'timeout(skInstZhPatch, 4000, _skAc && _skAc.signal);', 'timeout(skInstZhPatch, 4000, ac && ac.signal);');
  const w = await openedInst(t, src);
  const old = w.fx.queue.indexOf(instReqs(w)[0]);
  w.skRepoClose();
  const base = w.fx.queue.length;
  w.skRepoOpen();
  await w.fx.reply(base, { ok: true, skills: INST });
  await w.fx.reply(base + 1, { ok: true, rows: [], source: 'skills.sh' });
  await w.fx.reply(old, { ok: true, map: {} });
  await tick(); await tick();
  await w.c.advance(60000);
  assert.equal(instReqs(w).length, 1, '变异体：续跑没有排上，新面板里已安装的卡一直是原文');
});

test('对照（变异）：已安装卡的补译不看在途——关了马上重开，叠着发第二批', async (t) => {
  const src = mutant(SKILLS, '  _skInstZhRun = true;   // 这一批在途：它回来之前再进来的不叠着发，等它回来接着排\n', '');
  const w = await openedInst(t, src);
  w.skRepoClose();
  const base = w.fx.queue.length;
  w.skRepoOpen();
  await w.fx.reply(base, { ok: true, skills: INST });
  await w.fx.reply(base + 1, { ok: true, rows: [], source: 'skills.sh' });
  assert.equal(instReqs(w).length, 2, '变异体：上一批还在途，又发了一批');
});

test('技能面板：关了之后翻译不再续跑——排着的补跑取消，在途的那批回来也不接着翻', async (t) => {
  const w = await opened(t);
  const painted = w.paints.length;
  w.skRepoClose();
  assert.equal(w.c.pending(), 0, '关了：排着的补跑取消');
  await w.fx.reply(2, { ok: true, map: {} });
  await tick();
  assert.equal(w.c.pending(), 0, '在途的那批回来：不续跑');
  assert.equal(w.paints.length, painted, '也不重画');
  await w.c.advance(60000);
  assert.equal(w.translates(), 1, '关了之后一发翻译都没再发');
});

test('技能面板：关了再开重新起链；会话页的标签页关了（面板根节点离开页面）同样算关了', async (t) => {
  const w = await opened(t);
  assert.equal(w.fx.queue.length, 3, '打开时发了已安装、榜单、第一批翻译');
  w.skRepoClose();
  w.skRepoOpen();
  assert.equal(w.fx.queue.length, 5, '再开：重新拉已安装与榜单');
  await w.fx.reply(3, { ok: true, skills: [] });
  await w.fx.reply(4, { ok: true, rows: ROWS, source: 'skills.sh' });
  assert.equal(w.translates(), 2, '再开之后接着翻');
  assert.equal(w.c.pending(), 2, '新一轮的两次补跑排上了');
  const gone = await opened(t);
  gone.root.isConnected = false;                                // 会话页的标签页关了
  await gone.c.advance(60000);
  assert.equal(gone.translates(), 1, '面板已经不在页面上：不再发翻译');
});

test('技能面板：关了之后在途的「已安装」那趟才回来——不给已安装的卡补译', async (t) => {
  const w = skillWorld(t);
  w.skRepoOpen();
  w.skRepoClose();                                              // 已安装列表还没回来就关了
  await w.fx.reply(0, { ok: true, skills: [{ name: '本地技能', desc: 'local desc' }] });
  await tick(); await tick();
  assert.equal(w.translates(), 0, '面板已经关了：不发翻译');
  assert.equal(w.c.pending(), 0);
});

test('对照（变异）：关面板不作废信号——关了之后补跑照发、白耗翻译额度', async (t) => {
  const w = await opened(t, mutant(SKILLS,
    "  if (_skAc) _skAc.abort();\n  if (SK.root) SK.root.classList.remove('show');",
    "  if (SK.root) SK.root.classList.remove('show');"));
  w.skRepoClose();
  await w.fx.reply(2, { ok: true, map: {} });
  await w.c.advance(16000);
  assert.ok(w.translates() >= 3, '变异体：关了之后又发了 ' + (w.translates() - 1) + ' 次翻译');
});

test('对照（变异）：补译入口不看面板还开不开——关了之后在途的那趟回来还接着翻', async (t) => {
  const src = mutant(SKILLS, "  if (_skInstZhRun || SK_UI.get().view !== 'home' || !_skLive()) return;",
                     "  if (_skInstZhRun || SK_UI.get().view !== 'home') return;");
  const w = skillWorld(t, src);
  w.skRepoOpen();
  w.skRepoClose();
  await w.fx.reply(0, { ok: true, skills: [{ name: '本地技能', desc: 'local desc' }] });
  await tick(); await tick();
  assert.equal(w.translates(), 1, '变异体：面板关了还是发了一趟翻译');
});
