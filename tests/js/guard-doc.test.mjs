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

function docFindRig(src, o = {}) {
  const method = cut(src, '  async find(quote, step, dir) {', '\n  }\n');
  const fx = fakeFetch();                          // 每一趟异步查找，由测试决定谁先回来
  const count = el('span');
  const frames = [];                               // 「等一帧再滚」排进去的那些帧
  const scrolls = [];                              // 每一帧滚动到的那一处
  const located = [];                              // 锚点式查找：逐个跳过去的锚点
  let painted = 0;
  const self = {
    _destroyed: false, _findReq: guard(),
    _findN: count, _findIdx: null, _findQ: '', _findAt: null,
    // o.anchors：渲染器给的是锚点（表格、演示文稿这类没有可信文字层的）
    _renderer: o.anchors ? { findAnchors: o.anchors }
      : { findAsync: (q) => new Promise((resolve, reject) => { fx.queue.push({ q, resolve, reject }); }) },
    bodyEl: { querySelectorAll: () => [] },
    locate: (at) => { located.push(at); },
  };
  const find = run('', {
    clearHighlight() {}, paintRanges() { painted++; }, findTextRange: () => null,
    scrollRangeIntoView: (cur) => { scrolls.push(cur.id); },
    requestAnimationFrame: (fn) => { frames.push(fn); },
  }, 'return ({\n' + method + '\n}).find;');
  const settle = async (i, fn) => { fn(fx.queue[i]); await tick(); await tick(); };
  return {
    fx, self, count: () => count.textContent, frames: () => frames.length, scrolls, located,
    painted: () => painted,
    runFrame: (i) => { frames[i](); },
    find: (word, step, dir) => find.call(self, word, step, dir === undefined ? 1 : dir),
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

test('文档查找：表格、演示文稿这类给的是锚点——逐个跳过去、计数照写，不涂高亮', async () => {
  const r = docFindRig(readWeb(DOC_CORE), { anchors: () => ['Sheet1!A1', 'Sheet1!C3', 'Sheet2!B2'] });
  assert.deepEqual(await r.find('销售额'), { found: true, count: 3 });
  assert.deepEqual(r.located, ['Sheet1!A1'], '跳到第一处');
  assert.equal(r.count(), '1/3');
  assert.equal(r.painted(), 0, '锚点式的查找不涂高亮（拿锚点字符串去涂会直接抛错）');
  await r.find('销售额', true, 1);
  await r.find('销售额', true, 1);
  assert.deepEqual(r.located, ['Sheet1!A1', 'Sheet1!C3', 'Sheet2!B2'], '下一处、下一处');
  assert.equal(r.count(), '3/3');
  await r.find('销售额', true, -1);
  assert.equal(r.located.at(-1), 'Sheet1!C3', '上一处');
  await r.find('销售额', true, 1);
  await r.find('销售额', true, 1);
  assert.equal(r.located.at(-1), 'Sheet1!A1', '到了尾再往下：绕回第一处');
  assert.equal(r.count(), '1/3');

  const none = docFindRig(readWeb(DOC_CORE), { anchors: () => [] });
  assert.deepEqual(await none.find('没有的'), { found: false, count: 0 });
  assert.equal(none.count(), '无匹配');
  assert.equal(none.located.length, 0, '没有命中：哪儿都不跳');
  const broke = docFindRig(readWeb(DOC_CORE), { anchors: () => { throw new Error('表坏了'); } });
  assert.deepEqual(await broke.find('x'), { found: false, count: 0 }, '渲染器的查找抛了：当作没找到，整个查找不崩');
});

test('对照（变异）：文档查找不认锚点式的渲染器——表格里搜什么都是「无匹配」', async () => {
  const r = docFindRig(mutant(readWeb(DOC_CORE), '    if (R0 && typeof R0.findAnchors === \'function\') {', '    if (false) {'),
                       { anchors: () => ['Sheet1!A1', 'Sheet1!C3'] });
  assert.deepEqual(await r.find('销售额'), { found: false, count: 0 }, '变异体：有命中也说没找到');
  assert.equal(r.count(), '无匹配');
});

// ---- 分屏里的文档标签（doc/view/harness-pane.js）：装载在途时给同一个标签换了内容 ----

function docTabRig(src) {
  const fns = cut(src, 'function _pathKey(p) {', '\n}\n') + '\n' +
              cut(src, 'function _docLoadReq(tb) {', '\n}\n') + '\n' +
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
  }, 'return { ensure: (tid, path, opt) => ensureTab(tid, path, opt), load: () => _loadInto("doc:a", {}) };');
  const settle = async (i, fn) => {
    fn(mounts[i]); await tick(); await tick();
  };
  const readies = [];                                // 每一趟装载的 ready，由测试决定成与败
  const instOf = (m) => {
    let ok, bad;
    const inst = {
      ready: new Promise((res, rej) => { ok = res; bad = rej; }), on() {}, locate() {}, setActive() {},
      root: { isConnected: true },
      destroy: () => { destroyed.push(m.path); },
    };
    readies.push({ inst, ok, bad });
    return inst;
  };
  return {
    mounts, destroyed, readies, tab: () => S.tabs['doc:a'], ensure: (path) => api.ensure('doc:a', path, {}),
    load: () => api.load(),                         // 标签被切到时的那一步：直接进 _loadInto
    loaded: (i) => settle(i, (m) => m.resolve(instOf(m))),
    failed: (i, e) => settle(i, (m) => m.reject(e)),
    readyOk: (i) => { readies[i].ok(); return tick().then(tick); },
    readyFail: (i, e) => { readies[i].bad(e); return tick().then(tick); },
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

test('文档标签：装好之后换了内容，旧文档的装载结果才迟到——新内容的标签不被标成失败，容器里不留「打开失败」', async () => {
  const r = docTabRig(readWeb(DOC_PANE));
  const a = r.ensure('D:/甲.pdf');
  await r.loaded(0);
  const b = r.ensure('D:/乙.pdf');                   // 甲的 ready 还没结算就换了内容
  await r.loaded(1);
  const instB = await b;
  assert.equal(r.tab()._ready, 'pending', '标签现在装的是乙：状态等乙的装载结果');
  await r.readyOk(0);                                // 旧文档迟到的「成功」
  assert.equal(r.tab()._ready, 'pending', '甲的成功不替乙报');
  const gone = docTabRig(readWeb(DOC_PANE));
  const c = gone.ensure('D:/甲.pdf');
  await gone.loaded(0);
  await c;
  const d = gone.ensure('D:/乙.pdf');
  await gone.loaded(1);
  const instD = await d;
  await gone.readyFail(0, new Error('甲的渲染炸了'));  // 旧文档迟到的「失败」
  assert.equal(gone.tab()._ready, 'pending', '甲的失败不记到乙头上');
  assert.equal(gone.tab()._loaded, true, '还当作装好了：下次打开同一份直接复用，不顶回第 1 页');
  assert.equal(gone.tab().inst, instD);
  assert.equal(gone.tab().sc.children.filter((x) => x.className === 'office-err').length, 0,
    '容器里没有多出一条「打开失败」');
  await gone.readyOk(1);
  assert.equal(gone.tab()._ready, 'ok', '乙自己的结果到了才算数');
});

test('文档标签：建实例那一步就失败、之前标签已被换了内容——新内容的标签不被标成失败，容器里不留「打开失败」', async () => {
  const r = docTabRig(readWeb(DOC_PANE));
  const a = r.ensure('D:/甲.pdf');
  const b = r.ensure('D:/乙.pdf');                   // 甲的实例还没建出来就换了内容
  await r.loaded(1);                                 // 乙先装好，ready 还没结算
  const instB = await b;
  await r.failed(0, new Error('甲的实例建不出来'));   // 旧文档迟到的「失败」
  assert.equal(await a, null);
  assert.equal(r.tab()._ready, 'pending', '甲的失败不记到乙头上：状态等乙的装载结果');
  assert.equal(r.tab()._loaded, true, '还当作装好了：下次打开同一份直接复用');
  assert.equal(r.tab().inst, instB);
  assert.equal(r.tab().sc.children.filter((x) => x.className === 'office-err').length, 0,
    '容器里没有多出一条「打开失败」');
});

test('对照（变异）：建实例失败那一支不认「换了内容」——新内容的标签被标成失败，容器里留下「打开失败」', async () => {
  const bad = mutant(readWeb(DOC_PANE),
    "      if (!_docLoadReq(tb).live(mine)) return null;\n      tb._loaded = false;\n      tb._ready = 'failed';",
    "      tb._loaded = false;\n      tb._ready = 'failed';");
  const r = docTabRig(bad);
  const a = r.ensure('D:/甲.pdf');
  const b = r.ensure('D:/乙.pdf');
  await r.loaded(1);
  await b;
  await r.failed(0, new Error('甲的实例建不出来'));
  await a;
  assert.equal(r.tab()._ready, 'failed', '变异体：乙被标成失败');
  assert.equal(r.tab()._loaded, false);
  assert.equal(r.tab().sc.children.filter((x) => x.className === 'office-err').length, 1,
    '变异体：乙的容器里多了一条「打开失败」');
});

test('文档标签：被换掉的那一趟迟到的收尾，不清掉新一趟的在途标记——再有人来跟的是新那一趟，不另起', async () => {
  const r = docTabRig(readWeb(DOC_PANE));
  const a = r.ensure('D:/甲.pdf');
  const b = r.ensure('D:/乙.pdf');
  assert.equal(await r.loaded(0).then(() => a), null, '甲迟到：实例销毁、交出 null（它的收尾这时候跑）');
  const c = r.load();                                // 乙还在途：用户切到了这个标签
  assert.equal(r.mounts.length, 2, '没有第三趟装载');
  await r.loaded(1);
  const instB = await b;
  assert.equal(r.tab().inst, instB, '乙那一趟照常落到标签上');
  assert.equal(await c, instB, '后进来的跟的是乙那一趟');
  assert.deepEqual(r.destroyed, ['D:/甲.pdf']);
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

test('对照（变异）：文档标签的装载结果不认「换了内容」——新内容的标签被标成失败，容器里留下「打开失败」', async () => {
  const src = readWeb(DOC_PANE);
  const OK = "        if (S.tabs[tid] !== tb || !_docLoadReq(tb).live(mine)) return;\n        tb._ready = 'ok';";
  const BAD = "        if (S.tabs[tid] !== tb || !_docLoadReq(tb).live(mine)) return;\n        tb._ready = 'failed';";
  const r = docTabRig(mutant(mutant(src, OK, "        if (S.tabs[tid] !== tb) tb._ready = 'ok';"),
                            BAD, "        if (S.tabs[tid] !== tb) return;\n        tb._ready = 'failed';"));
  const a = r.ensure('D:/甲.pdf');
  await r.loaded(0);
  await a;
  const b = r.ensure('D:/乙.pdf');
  await r.loaded(1);
  await b;
  await r.readyFail(0, new Error('甲的渲染炸了'));
  assert.equal(r.tab()._ready, 'failed', '变异体：乙的标签被甲的失败标成了失败');
  assert.equal(r.tab()._loaded, false, '变异体：装好的乙被当作没装好');
  assert.equal(r.tab().sc.children.filter((x) => x.className === 'office-err').length, 1,
    '变异体：乙的容器里多了一条「打开失败：甲的渲染炸了」');
});

test('对照（变异）：迟到的收尾无条件清在途标记——第三趟挤进来，把正在装的乙作废重装', async () => {
  const r = docTabRig(mutant(readWeb(DOC_PANE),
    '      if (tb._loadP === load) tb._loadP = null;', '      tb._loadP = null;'));
  const a = r.ensure('D:/甲.pdf');
  const b = r.ensure('D:/乙.pdf');
  assert.equal(await r.loaded(0).then(() => a), null);
  const c = r.load();
  assert.equal(r.mounts.length, 3, '变异体：又起了一趟装载');
  await r.loaded(2);
  const instC = await c;
  assert.notEqual(instC, undefined, '变异体：后进来的拿到了第三趟的实例');
  assert.equal(r.tab().inst, instC);
  assert.equal(await r.loaded(1).then(() => b), null, '变异体：乙那一趟被作废了，等它的调用方拿到 null');
  assert.deepEqual(r.destroyed, ['D:/甲.pdf', 'D:/乙.pdf'], '变异体：乙装好的实例被销毁，白装一遍');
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
