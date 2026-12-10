// 代次凭据（core/guard.js）的迁移——文档面板这一域：原先自己记号、各写各的地方换成公共件。
//
// 从真实源码里切出那一段（模块级的声明 + 那个函数 / 类方法），配上可控的假请求与假的界面元素真跑。
// 钉的是「乱序回来」：后发先到时界面是后发那趟的结果；先发那趟迟到不覆盖；宿主销毁之后回来的
// 不动界面；换内容、关闭之后在途的那一趟回来要把装好的实例销毁、不落到标签上。断言只用可观察的行为。
// 每处带变异对照（把过期判定拆掉，断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');

// ---- 文档查找（doc/view/core.js）：PDF 的文字层懒建，查找是异步的，关键字会连着改 ----

function docFindRig(src) {
  const method = cut(src, '  async find(quote, step, dir) {', '\n  }\n');
  const fx = fakeFetch();                          // 每一趟异步查找，由测试决定谁先回来
  const count = el('span');
  const frames = [];                               // 「等一帧再滚」排进去的那些帧
  const scrolls = [];                              // 每一帧滚动到的那一处
  const self = {
    _destroyed: false, _findReq: guard(),
    _findN: count, _findIdx: null, _findQ: '', _findAt: null,
    _renderer: { findAsync: (q) => new Promise((resolve, reject) => { fx.queue.push({ q, resolve, reject }); }) },
    bodyEl: { querySelectorAll: () => [] },
  };
  const find = run('', {
    clearHighlight() {}, paintRanges() {}, findTextRange: () => null,
    scrollRangeIntoView: (cur) => { scrolls.push(cur.id); },
    requestAnimationFrame: (fn) => { frames.push(fn); },
  }, 'return ({\n' + method + '\n}).find;');
  const settle = async (i, fn) => { fn(fx.queue[i]); await tick(); await tick(); };
  return {
    fx, self, count: () => count.textContent, frames: () => frames.length, scrolls,
    runFrame: (i) => { frames[i](); },
    find: (word) => find.call(self, word, false, 1),
    hits: (i, n) => settle(i, (q) => q.resolve(Array.from({ length: n }, (_, k) => ({ id: q.q + k, startContainer: null })))),
    fail: (i, e) => settle(i, (q) => q.reject(e)),
  };
}

const DOC_CORE = 'doc/view/core.js';

test('文档查找：连着改关键字，前一次的查找还没回来——计数是最后一次的，前一次回来不改', async () => {
  const r = docFindRig(readWeb(DOC_CORE));
  const slow = r.find('甲');
  const fast = r.find('乙');
  assert.deepEqual(r.fx.queue.map((x) => x.q), ['甲', '乙']);
  const newer = await r.hits(1, 3).then(() => fast);
  assert.deepEqual(newer, { found: true, count: 3 });
  assert.equal(r.count(), '1/3');
  const older = await r.hits(0, 5).then(() => slow);
  assert.deepEqual(older, { found: false, count: 0 }, '前一次回来：不算数');
  assert.equal(r.count(), '1/3', '前一次回来：计数没被改');
});

test('文档查找：实例销毁之后查找才回来，不动界面', async () => {
  const r = docFindRig(readWeb(DOC_CORE));
  const p = r.find('甲');
  r.self._destroyed = true;
  await r.hits(0, 4).then(() => p);
  assert.equal(r.count(), '', '销毁之后回来：没写计数');
  assert.equal(r.frames(), 0, '销毁之后回来：没有安排滚动');
});

test('文档查找：最新那次失败当作没找到；没匹配显示「无匹配」；一次回来后再查照常', async () => {
  const r = docFindRig(readWeb(DOC_CORE));
  const p = r.find('甲');
  await r.fail(0, new Error('文字层没建好')).then(() => p);
  assert.equal(r.count(), '无匹配');
  const next = r.find('乙');
  const res = await r.hits(1, 2).then(() => next);
  assert.deepEqual(res, { found: true, count: 2 });
  assert.equal(r.count(), '1/2');
});

test('文档查找：结果回来后排的那一帧还没到就换了词——旧的那一帧不再滚过去', async () => {
  const r = docFindRig(readWeb(DOC_CORE));
  const first = r.find('甲');
  await r.hits(0, 2).then(() => first);
  const second = r.find('乙');
  await r.hits(1, 1).then(() => second);
  assert.equal(r.frames(), 2, '两次查找各排了一帧');
  r.runFrame(0);                                   // 「甲」那一帧迟到了
  assert.deepEqual(r.scrolls, [], '换了词之后，旧的那一处不再滚过去');
  r.runFrame(1);
  assert.deepEqual(r.scrolls, ['乙0'], '现在的词照常滚到它那一处');
});

// ---- 分屏里的文档标签（doc/view/harness-pane.js）：装载在途时给同一个标签换了内容 ----

function docTabRig(src) {
  const fns = cut(src, 'function _docLoadReq(tb) {', '\n}\n') + '\n' +
              cut(src, 'export async function ensureTab(tid, path, opt) {', '\n}\n').replace(/^export /, '') + '\n' +
              cut(src, 'async function _loadInto(tid, opt) {', '\n}\n');
  const mounts = [];                               // 每一趟装载，由测试决定谁先回来
  const destroyed = [];
  const S = { tabs: {}, order: [] };
  const api = run(fns, {
    guard, sub: () => S, activate() {}, _paintTabs() {},
    _labelOf: (p) => String(p).split('/').pop(),
    _createTabShell: (tid, path) => {
      const sc = el('div');
      sc.contains = () => !!S.tabs[tid] && !!S.tabs[tid].inst;   // 实例的根还挂在这个标签里
      S.tabs[tid] = { path, sc, inst: null, _loaded: false }; S.order.push(tid);
    },
    kindOfPath: () => 'pdf', sid: () => 's1', __dvActiveTid: undefined,
    document: { createElement: () => el('div') },
    mount: (host, opts) => new Promise((resolve, reject) => { mounts.push({ path: opts.path, resolve, reject }); }),
    openInHarness() {},
  }, 'return { ensure: (tid, path, opt) => ensureTab(tid, path, opt) };');
  const settle = async (i, fn) => {
    fn(mounts[i]); await tick(); await tick();
  };
  const instOf = (m) => ({
    ready: Promise.resolve(), on() {}, locate() {}, setActive() {}, root: { isConnected: true },
    destroy: () => { destroyed.push(m.path); },
  });
  return {
    mounts, destroyed, tab: () => S.tabs['doc:a'], ensure: (path) => api.ensure('doc:a', path, {}),
    loaded: (i) => settle(i, (m) => m.resolve(instOf(m))),
    failed: (i, e) => settle(i, (m) => m.reject(e)),
    close: () => { delete S.tabs['doc:a']; },
  };
}

const DOC_PANE = 'doc/view/harness-pane.js';

test('文档标签：装载在途时换了内容，后一趟先装好——留在标签上的是后一趟；前一趟装好的实例被销毁', async () => {
  const r = docTabRig(readWeb(DOC_PANE));
  const slow = r.ensure('D:/甲.pdf');
  const fast = r.ensure('D:/乙.pdf');
  assert.deepEqual(r.mounts.map((m) => m.path), ['D:/甲.pdf', 'D:/乙.pdf']);
  const newer = await r.loaded(1).then(() => fast);
  assert.equal(newer.root !== undefined, true);
  assert.equal(r.tab().path, 'D:/乙.pdf');
  assert.equal(r.tab().inst, newer);
  const older = await r.loaded(0).then(() => slow);
  assert.equal(older, null, '前一趟回来：不落到标签上');
  assert.equal(r.tab().inst, newer, '前一趟回来：标签上的实例没被换');
  assert.deepEqual(r.destroyed, ['D:/甲.pdf'], '前一趟装好的实例被销毁了，没有泄漏');
});

test('文档标签：装载在途时换了内容，前一趟先回来——同样销毁，标签上最后是后一趟的', async () => {
  const r = docTabRig(readWeb(DOC_PANE));
  const slow = r.ensure('D:/甲.pdf');
  const fast = r.ensure('D:/乙.pdf');
  assert.equal(await r.loaded(0).then(() => slow), null);
  assert.equal(r.tab().inst, null, '被换掉的那一趟先回来：标签上还是没有实例');
  const newer = await r.loaded(1).then(() => fast);
  assert.equal(r.tab().inst, newer);
  assert.deepEqual(r.destroyed, ['D:/甲.pdf']);
});

test('文档标签：装载在途时标签被关闭——装好的实例被销毁，不往别处写', async () => {
  const r = docTabRig(readWeb(DOC_PANE));
  const p = r.ensure('D:/甲.pdf');
  r.close();
  assert.equal(await r.loaded(0).then(() => p), null);
  assert.deepEqual(r.destroyed, ['D:/甲.pdf']);
});

test('文档标签：一路装完照常；装载失败标成失败、再开重试', async () => {
  const r = docTabRig(readWeb(DOC_PANE));
  const p = r.ensure('D:/甲.pdf');
  await r.loaded(0);
  const inst = await p;
  assert.equal(r.tab().inst, inst);
  assert.equal(r.tab()._loaded, true);
  assert.equal(await r.ensure('D:/甲.pdf'), inst, '同一路径已装好：直接复用');
  const again = r.ensure('D:/乙.pdf');
  await r.failed(1, new Error('读不了'));
  assert.equal(await again, null);
  assert.equal(r.tab()._ready, 'failed');
  assert.equal(r.tab()._loaded, false);
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须红 ----

const DOC_FIND = "      if (this._destroyed || !this._findReq.live(mine)) return { found: false, count: 0 };";
const DOC_TAB = "      if (S.tabs[tid] !== tb || !_docLoadReq(tb).live(mine)) {";

test('对照（变异）：文档查找不认过期——前一次的结果把计数改回去', async () => {
  const gone = '      if (this._destroyed) return { found: false, count: 0 };';
  const r = docFindRig(mutant(mutant(readWeb(DOC_CORE), DOC_FIND, gone), DOC_FIND, gone));
  const slow = r.find('甲');
  const fast = r.find('乙');
  await r.hits(1, 3).then(() => fast);
  assert.equal(r.count(), '1/3');
  const older = await r.hits(0, 5).then(() => slow);
  assert.deepEqual(older, { found: true, count: 5 }, '变异体：前一次的结果算数了');
  assert.equal(r.count(), '1/5', '变异体：计数被前一次改了回去');
});

test('对照（变异）：文档标签不认「换了内容」——被换掉的那一趟把实例落到标签上，盖掉后一趟的', async () => {
  const r = docTabRig(mutant(readWeb(DOC_PANE), DOC_TAB, '      if (S.tabs[tid] !== tb) {'));
  const slow = r.ensure('D:/甲.pdf');
  const fast = r.ensure('D:/乙.pdf');
  const newer = await r.loaded(1).then(() => fast);
  assert.equal(r.tab().inst, newer);
  const older = await r.loaded(0).then(() => slow);
  assert.notEqual(older, null, '变异体：被换掉的那一趟也交出了实例');
  assert.notEqual(r.tab().inst, newer, '变异体：标签上的实例被换成被换掉的那一趟的');
  assert.deepEqual(r.destroyed, [], '变异体：后一趟先装好的实例没人销毁——泄漏了');
});

test('对照（变异）：文档查找等的那一帧不认过期——换了词之后，旧的那一处照样滚过去', async () => {
  const src = mutant(readWeb(DOC_CORE),
    '      if (this._destroyed || !this._findReq.live(mine)) return;\n      scrollRangeIntoView(cur, this.bodyEl);',
    '      scrollRangeIntoView(cur, this.bodyEl);');
  const r = docFindRig(src);
  const first = r.find('甲');
  await r.hits(0, 2).then(() => first);
  const second = r.find('乙');
  await r.hits(1, 1).then(() => second);
  r.runFrame(0);
  assert.deepEqual(r.scrolls, ['甲0'], '变异体：换了词之后，旧的那一处还是滚过去了');
});
