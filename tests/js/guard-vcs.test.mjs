// 代次凭据（core/guard.js）的迁移——版本面板（vcs/vcs-panel.js）里的四套号：提交历史弹窗取数、
// 提交详情、日志回补、改动扫描。
//
// 从真实源码里切出这些函数，配上可控的假请求真跑。钉的是「乱序回来」：关窗重开、同窗连发、
// 回补与翻页互斥、连点两个提交、写操作成功后在途的扫描链作废——过期的那一趟回来不许动数据。
// 断言只用可观察的行为，带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const VCS_FILE = 'vcs/vcs-panel.js';

// 模块级的号 / 凭据声明：新旧写法各取各的
const DECL = /^(?:let _vcsHist = null;|let _vcsLogBusy = false;|let _vcsLogSeq = 0;|let _vcsHistLseq = 0;|const _(?:vcsHistReq|vcsLogReq|vcsChgReq) = guard\(\);).*$/gm;
const fn = (src, sig) => cut(src, 'function ' + sig + ' {', '\n}\n');

function vcsRig(src) {
  const parts = [
    (src.match(DECL) || []).join('\n'),
    fn(src, '_vcsHistQfp()'), fn(src, '_vcsHistActive()'), fn(src, '_vcsHistBusy()'),
    fn(src, '_vcsHistFetch(reset, cb)'), fn(src, '_vcsHistClose()'), fn(src, '_vcsHistDetail(rev)'),
    fn(src, '_vcsReloadChanges()'), fn(src, '_vcsReloadLog()'), fn(src, '_vcsApi(path, body, label, done)'),
  ];
  assert.ok((src.match(DECL) || []).length >= 4, '模块级的声明要收齐');
  // 弹窗对象的形状取自真实源码：凭据是不是建在它上面，由源码说了算
  const histLit = cut(src, '_vcsHist = { ov, sel: null,', 'graph: false };');
  const fx = fakeFetch();                          // 每一趟请求，由测试决定谁先回来
  const paints = [];                               // 面板重绘的次数
  const listPaints = [];                           // 弹窗左列重绘的次数
  const banners = [];
  const dEl = el('div');                           // 弹窗右侧的详情区
  const ov = { isConnected: true, remove() {}, querySelector: () => dEl };
  const VCS = { root: 'D:/工程', data: { vcs: 'git', tool: true }, log: [], out: '', sel: new Set(),
                total: undefined, head_fp: '' };
  const api = run(parts.join('\n'), {
    guard, VCS, ov, dEl, fetch: fx.fetch, _vcsReload() {},
    _vcsPaint: () => { paints.push(1); },
    _vcsHistPaintList: () => { listPaints.push(1); },
    _vcsDecoBadge: () => '', _vcsFmtDt: (s) => String(s || ''),
    esc: (s) => String(s), _vcsFileDiffClick() {}, showBanner: (t) => { banners.push(t); },
    clearTimeout() {}, setTimeout() {}, document: { removeEventListener() {} },
  }, `
    function _mkH(ov, size, escFn) { ${histLit}\n return _vcsHist; }
    return {
      open: () => { _vcsHist = _mkH(ov, 20, null); return _vcsHist; },
      close: () => _vcsHistClose(),
      histFetch: (reset, cb) => _vcsHistFetch(reset, cb),
      detail: (rev) => _vcsHistDetail(rev),
      reloadLog: () => _vcsReloadLog(),
      reloadChanges: () => _vcsReloadChanges(),
      api: (path, body, label, done) => _vcsApi(path, body, label, done),
    };`);
  // 请求按「地址 + 请求体里的标记」认：提交列表与日志回补是同一个地址
  const idx = (head, mark, nth = 0) => {
    const hits = fx.queue.map((q, i) => (q.url.startsWith(head) && String(q.body || '').includes(mark) ? i : -1)).filter((i) => i >= 0);
    return hits[nth];
  };
  return {
    ...api, fx, VCS, dEl, paints, listPaints, banners,
    revs: () => (VCS.log || []).map((c) => c.rev),
    histAt: (nth = 0) => idx('/api/vcs/log', '"skip"', nth),      // 弹窗取数带 skip
    backAt: (nth = 0) => idx('/api/vcs/log', '"limit":100', nth), // 回补固定 limit 100
    filesAt: (nth = 0) => idx('/api/vcs/commit_files', '"rev"', nth),
    chgAt: (shallow, nth = 0) => idx('/api/vcs/changes', '"shallow":' + (shallow ? 1 : 0), nth),
    detailText: () => dEl.html[dEl.html.length - 1] || '',
  };
}

const LOG = (commits, total) => ({ ok: true, commits, total });

// ---- 提交历史弹窗：取数 ----

test('提交历史：窗口关了之后在途的取数才回来——不写数据', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.open();
  r.histFetch(true);
  r.close();
  await r.fx.reply(r.histAt(), LOG([{ rev: '旧' }], 1));
  assert.deepEqual(r.revs(), [], '关窗之后回来的响应没有落地');
  assert.equal(r.paints.length, 0, '也没重绘面板');
});

test('提交历史：窗口关了之后取数失败才回来——不往关了的窗口上写错误状态', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const h = r.open();
  r.histFetch(true);
  r.close();
  await r.fx.fail(r.histAt(), new Error('网络断了'));
  assert.equal(h.fetchErr, null, '关了的窗口没有被写错误状态');
  assert.equal(r.listPaints.length, 0, '也没有重绘');
});

test('提交历史：关窗立刻重开——旧窗口的在途取数回来丢弃，新窗口的照常', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.open();
  r.histFetch(true);
  r.close();
  r.open();
  r.histFetch(true);
  await r.fx.reply(r.histAt(0), LOG([{ rev: '旧' }], 1));
  assert.deepEqual(r.revs(), [], '旧窗口的响应没有落地');
  await r.fx.reply(r.histAt(1), LOG([{ rev: '新' }], 1));
  assert.deepEqual(r.revs(), ['新']);
  assert.equal(r.VCS.total, 1);
});

test('提交历史：同一个窗口连着取两次——后一次的落地，前一次迟到不覆盖', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.open();
  let aDone = false, bDone = false;
  r.histFetch(true, () => { aDone = true; });
  r.histFetch(true, () => { bDone = true; });
  await r.fx.reply(r.histAt(1), LOG([{ rev: '乙' }], 1));
  assert.equal(bDone, true, '落地的那一趟收尾');
  assert.deepEqual(r.revs(), ['乙']);
  await r.fx.reply(r.histAt(0), LOG([{ rev: '甲' }], 1));
  assert.deepEqual(r.revs(), ['乙'], '前一次迟到：没覆盖');
  assert.equal(aDone, false, '被取代的那一趟丢弃时不收尾');
});

test('提交历史：取数在途时筛选条件改了——这一趟回来丢弃（凭据之外叠的查询指纹）', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const h = r.open();
  r.histFetch(true);
  h.q.text = '关键字';
  await r.fx.reply(r.histAt(), LOG([{ rev: '甲' }], 1));
  assert.deepEqual(r.revs(), [], '筛选条件变了：结果对不上，丢弃');
});

test('提交历史：一路正常——追加翻页、漂移补齐再发一趟、失败与异常各有交代', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const h = r.open();
  r.VCS.log = [{ rev: 'a2' }, { rev: 'a1' }];
  r.histFetch(false);
  // 追加响应满一页、其中一条是已载的（后端 skip 语义下新提交顶入）→ 再发一趟补齐
  const full = Array.from({ length: 20 }, (_, i) => ({ rev: i ? 'n' + i : 'a2' }));
  await r.fx.reply(r.histAt(), LOG(full, 40));
  assert.equal(r.histAt(1) >= 0, true, '漂移补齐：又发了一趟');
  await r.fx.reply(r.histAt(1), LOG([{ rev: 'a4' }], 40));
  assert.deepEqual(r.revs(), ['a2', 'a1'].concat(full.slice(1).map((c) => c.rev), ['a4']));
  const bad = new Promise((res) => r.histFetch(true, res));
  await r.fx.reply(r.histAt(2), { ok: false, err: '仓库坏了' });
  await bad;
  assert.equal(h.fetchErr, '仓库坏了');
  const boom = new Promise((res) => r.histFetch(true, res));
  await r.fx.fail(r.histAt(3), new Error('网络断了'));
  await boom;
  assert.match(String(h.fetchErr), /网络断了/);
});

test('提交历史：跳页的补拉在途时改了筛选——补拉那趟哪怕走的是网络异常，也不收尾补拉', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const h = r.open();
  r.VCS.log = [{ rev: 'a1' }];
  let done = 0;
  r.histFetch(false, () => { done++; });           // 跳页：补拉一趟
  r.histFetch(true);                               // 这会儿用户改了筛选：重置取数，取代了补拉
  await r.fx.fail(r.histAt(0), new Error('网络断了'));   // 补拉那趟走的是异常分支
  assert.equal(done, 0, '被取代的那趟不收尾：收尾里会再发一趟补拉，把用户刚发起的那趟顶掉');
  assert.equal(h.fetchErr, null, '异常也不往窗口上写：这一趟已经不作数');
  assert.equal(r.fx.queue.length, 2, '没有多出那一趟补拉');
  await r.fx.reply(r.histAt(1), LOG([{ rev: '新' }], 1));
  assert.deepEqual(r.revs(), ['新'], '改筛选那趟照常落地');
});

test('对照（变异）：补拉走异常分支时不看这一趟还作不作数——照样收尾，又发一趟补拉顶掉用户那趟', async () => {
  const HEAD = "        if (cb) cb();\n      }\n    });";
  const bad = mutant(readWeb(VCS_FILE), HEAD, "      }\n      if (cb) cb();\n    });");
  const r = vcsRig(bad);
  r.open();
  r.VCS.log = [{ rev: 'a1' }];
  let done = 0;
  r.histFetch(false, () => { done++; });
  r.histFetch(true);
  await r.fx.fail(r.histAt(0), new Error('网络断了'));
  assert.equal(done, 1, '变异体：被取代的那趟也收尾了');
});

// ---- 日志回补与弹窗取数写的是同一个数组：两边的在途互斥 ----

test('回补在途时弹窗翻页取数——回补迟到丢弃，不拼头', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.open();
  r.VCS.log = [{ rev: 'a1' }];
  r.reloadLog();
  r.histFetch(false);
  await r.fx.reply(r.backAt(), LOG([{ rev: 'n1' }], 9));
  assert.deepEqual(r.revs(), ['a1'], '回补被弹窗取数取代：没有拼头');
  await r.fx.reply(r.histAt(), LOG([{ rev: 'a2' }]));
  assert.deepEqual(r.revs(), ['a1', 'a2'], '弹窗取数照常追加');
});

test('弹窗翻页在途时触发回补——翻页迟到丢弃，回补照常拼头', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.open();
  r.VCS.log = [{ rev: 'a1' }];
  let pageDone = false;
  r.histFetch(false, () => { pageDone = true; });
  r.reloadLog();
  await r.fx.reply(r.backAt(), LOG([{ rev: 'n1' }], 9));
  assert.deepEqual(r.revs(), ['n1', 'a1'], '回补：新数据拼在头上');
  await r.fx.reply(r.histAt(), LOG([{ rev: 'a2' }]));
  assert.deepEqual(r.revs(), ['n1', 'a1'], '翻页被回补取代：迟到的没有追加');
  assert.equal(pageDone, false, '被取代的翻页丢弃时不收尾');
  r.reloadLog();                                    // 上一趟回补已收尾：能再发
  await r.fx.reply(r.backAt(1), { ok: false, err: '仓库坏了' });
  assert.equal(r.VCS.log, null, '回补失败：按原样清空');
});

test('查询态在途时触发回补（写操作刚完成）——查询写的不是回补那个数组，在途的查询照常落地，不永远停在「搜索中…」', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const h = r.open();
  h.querying = true; h.q = { text: '修' };          // 用户正按关键字查
  r.VCS.log = [{ rev: 'a1' }];
  r.histFetch(true);
  assert.equal(h.qbusy, true, '这一趟在途');
  r.reloadLog();
  await r.fx.reply(r.backAt(), LOG([{ rev: 'n1' }], 9));
  await tick();
  assert.deepEqual(r.revs(), ['n1', 'a1'], '回补照常拼头');
  await r.fx.reply(r.histAt(), LOG([{ rev: '命中的' }], 1));
  await tick(); await tick();
  assert.deepEqual(h.qlog.map((c) => c.rev), ['命中的'], '在途的查询落地了');
  assert.equal(h.qtotal, 1);
  assert.equal(h.qbusy, false, '忙闲复位：翻页键不再被「搜索中…」挡着');
  assert.equal(r.listPaints.length, 1, '只有查询回来重绘了一次弹窗（回补不动查询态的列表）');
});

// ---- 提交详情 ----

const CF = (path) => ({ ok: true, files: [{ path, st: 'M', ins: 1, del: 2 }] });

test('提交详情：连点两个提交——后点的落地，先点的那趟迟到不写', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const h = r.open();
  r.VCS.log = [{ rev: 'r1', msg: '一' }, { rev: 'r2', msg: '二' }];
  h.sel = 'r1'; r.detail('r1');
  h.sel = 'r2'; r.detail('r2');
  assert.match(r.detailText(), /加载文件清单中/);
  await r.fx.reply(r.filesAt(1), CF('乙.js'));
  assert.match(r.detailText(), /乙\.js/);
  await r.fx.reply(r.filesAt(0), CF('甲.js'));
  assert.match(r.detailText(), /乙\.js/, '先点的那趟迟到：详情区没被换');
  assert.equal(h.files.has('r1'), false, '过期的结果连缓存都不进');
  assert.match(r.detailText(), /二/, '详情是后点的那个提交');
});

test('提交详情：切走又切回同一个提交——后发的那趟落地，先发的迟到不换', async () => {
  // 「选中的还是不是它」挡不住这个场景：两趟的选中项相同
  const r = vcsRig(readWeb(VCS_FILE));
  const h = r.open();
  r.VCS.log = [{ rev: 'r1', msg: '一' }, { rev: 'r2', msg: '二' }];
  h.sel = 'r1'; r.detail('r1');                      // 第一趟
  h.sel = 'r2'; r.detail('r2');                      // 切走
  h.sel = 'r1'; r.detail('r1');                      // 又切回：第三趟（第一趟还在途，缓存还没有）
  await r.fx.reply(r.filesAt(2), CF('新.js'));
  assert.match(r.detailText(), /新\.js/);
  await r.fx.reply(r.filesAt(0), CF('旧.js'));
  assert.match(r.detailText(), /新\.js/, '先发的那趟迟到：详情区没被换');
});

test('提交详情：窗口关了重开——旧窗口在途的详情回来，不写进新窗口', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const old = r.open();
  r.VCS.log = [{ rev: 'r1', msg: '一' }];
  old.sel = 'r1'; r.detail('r1');
  r.close();
  const fresh = r.open();
  fresh.sel = 'r1';
  await r.fx.reply(r.filesAt(), CF('甲.js'));
  assert.equal(fresh.files.has('r1'), false, '新窗口的缓存没被旧窗口的响应写进去');
  assert.equal(old.files.has('r1'), false, '过期的那趟连发起时那个窗口的缓存都不写');
  assert.doesNotMatch(r.detailText(), /甲\.js/);
});

test('提交详情：窗口关了重开、新窗口也点了同一个提交——旧窗口的响应不动新窗口，新窗口自己的照常', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const old = r.open();
  r.VCS.log = [{ rev: 'r1', msg: '一' }];
  old.sel = 'r1'; r.detail('r1');
  r.close();
  const fresh = r.open();
  fresh.sel = 'r1'; r.detail('r1');
  await r.fx.reply(r.filesAt(0), CF('旧.js'));
  assert.equal(fresh.files.has('r1'), false, '旧窗口的响应没有写进新窗口的缓存');
  assert.doesNotMatch(r.detailText(), /旧\.js/, '旧窗口的响应没画详情');
  await r.fx.reply(r.filesAt(1), CF('新.js'));
  assert.match(r.detailText(), /新\.js/);
});

test('提交详情：失败缓存成错误并显示可重试；缓存命中同步画出；不在当前视图的提交有提示', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  const h = r.open();
  r.VCS.log = [{ rev: 'r1', msg: '一' }];
  h.sel = 'r1'; r.detail('r1');
  await r.fx.reply(r.filesAt(), { ok: false, err: '拿不到' });
  assert.match(r.detailText(), /拿不到（点 ⟳ 刷新重试）/);
  assert.ok(h.files.get('r1') instanceof Error);
  r.detail('r1');                                   // 缓存命中：同步重画同一条提示
  assert.match(r.detailText(), /拿不到（点 ⟳ 刷新重试）/);
  h.sel = 'r2'; r.detail('r2');
  assert.match(r.detailText(), /提交不在当前视图/);
});

// ---- 改动扫描：两段式，写操作成功后作废在途的那条链 ----

test('改动扫描：一路正常——先出顶层次，全树补扫完成后覆盖', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.VCS.data.changes_pending = true;
  r.reloadChanges();
  assert.equal(r.VCS.chgBusy, true);
  await r.fx.reply(r.chgAt(true), { ok: true, files: [{ path: '顶/' }], shallow_skipped: 0 });
  assert.deepEqual(r.VCS.data.files, [{ path: '顶/' }]);
  assert.equal(r.VCS.data.changes_shallow, true);
  assert.equal(r.fx.queue.filter((q) => q.url === '/api/vcs/changes').length, 2, '接着发全树补扫');
  await r.fx.reply(r.chgAt(false), { ok: true, files: [{ path: 'a.c' }] });
  assert.deepEqual(r.VCS.data.files, [{ path: 'a.c' }]);
  assert.equal(r.VCS.data.changes_shallow, false);
  assert.equal(r.VCS.data.changes_pending, false);
  assert.equal(r.VCS.chgBusy, false);
});

test('改动扫描：在途时写操作成功（提交、还原等）——旧链的结果丢弃', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.VCS.data.changes_pending = true;
  r.reloadChanges();
  const upd = r.fx.queue.length;                    // 写操作自己的请求
  r.api('/api/vcs/update', {}, '更新');              // 写操作：成功后作废在途的扫描链
  assert.equal(r.fx.queue[upd].url, '/api/vcs/update');
  await r.fx.reply(upd, { ok: true });
  await r.fx.reply(r.chgAt(true), { ok: true, files: [{ path: '旧/' }], shallow_skipped: 0 });
  assert.equal(r.VCS.data.files, undefined, '旧链的顶层次没有落地');
  const fullAsks = () => r.fx.queue.filter((q) => q.body && String(q.body).includes('"shallow":0')).length;
  assert.equal(fullAsks(), 0, '旧链不为提交前的快照白跑全树');
  // 旧链收尾、发现改动列表仍待扫 → 重臂一条新链
  assert.equal(r.fx.queue.filter((q) => q.url === '/api/vcs/changes').length, 2, '重臂了一条新链');
  assert.equal(r.VCS.chgBusy, true, '新链在途');
  await r.fx.reply(r.chgAt(true, 1), { ok: true, files: [{ path: '新/' }], shallow_skipped: 1 });
  assert.deepEqual(r.VCS.data.files, [{ path: '新/' }], '重臂的新链照常落地');
  assert.equal(r.VCS.chgBusy, false);
});

test('改动扫描：在途时切了工程——旧链的一段回来就短路，重臂的新链扫的是新工程', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.VCS.data.changes_pending = true;
  r.reloadChanges();
  r.VCS.root = 'D:/别的工程';
  await r.fx.reply(r.chgAt(true), { ok: true, files: [{ path: '旧/' }], shallow_skipped: 0 });
  assert.equal(r.VCS.data.files, undefined);
  assert.equal(r.fx.queue.filter((q) => q.body && String(q.body).includes('"shallow":0')).length, 0,
    '旧链不为旧工程白跑全树');
  const rearmed = r.fx.queue[r.chgAt(true, 1)];
  assert.equal(JSON.parse(rearmed.body).root, 'D:/别的工程', '重臂的新链带的是新工程');
});

test('改动扫描：一段成功二段失败——保留顶层次并标超时；两段都失败不落「干净」', async () => {
  const r = vcsRig(readWeb(VCS_FILE));
  r.VCS.data.changes_pending = true;
  r.reloadChanges();
  await r.fx.reply(r.chgAt(true), { ok: true, files: [{ path: '顶/' }], shallow_skipped: 0 });
  await r.fx.reply(r.chgAt(false), { ok: false, err: '超时' });
  assert.deepEqual(r.VCS.data.files, [{ path: '顶/' }]);
  assert.equal(r.VCS.data.changes_timeout, true);
  assert.equal(r.VCS.data.changes_shallow, true);
  r.VCS.data = { vcs: 'git', changes_pending: true };
  r.reloadChanges();
  await r.fx.reply(r.chgAt(true, 1), { ok: false });
  await r.fx.reply(r.chgAt(false, 1), { ok: false });
  assert.equal(r.VCS.data.changes_timeout, true);
  assert.equal(r.VCS.data.changes_pending, false);
  assert.equal(r.VCS.data.files, undefined);
});

// ---- 对照（变异）：把过期判定、或某一处「只作废」拆掉，对应的断言必须红 ----

const HIST_LIVE = "if (!H || !_vcsHistReq.live(mine) || _vcsHistQfp() !== fp) return;";
const HIST_CLOSE = /^ {2}_vcsHistReq\.revoke\(\);.*\n/m;
const HIST_IN_LOG = /^ {2}(?:if \(!\(_vcsHist && _vcsHist\.querying\)\) )?_vcsHistReq\.revoke\(\);.*\n/m;   // 认「不分查询态」的旧写法
const LOG_LIVE = "if (!_vcsLogReq.live(mine)) return;";
const LOG_IN_HIST = /^ {2}_vcsLogReq\.revoke\(\);.*\n/m;
const DETAIL_LIVE = "if (_vcsHist !== H || H.sel !== rev || !H.detailReq.live(mine)) return;";
const DETAIL_KILL = /^ {2}_vcsHist\.detailReq\.kill\(\);.*\n/m;
const HIST_CATCH = "if (H && _vcsHistReq.live(mine)) {";
const CHG_STALE = "const _stale = () => !_vcsChgReq.live(mine) || VCS.root !== _root0;";
const CHG_IN_API = "if (ok) _vcsChgReq.revoke();";

// 只在某个函数的切片里拆：同一行「只作废」在几个函数里都有，不能全删
const dropIn = (src, sig, re) => {
  const part = fn(src, sig);
  assert.equal((part.match(re) || []).length, 1, '对照的锚要对上新写法：' + sig);
  return src.replace(part, part.replace(re, ''));
};

test('对照（变异）：取数不认过期——关窗重开后，旧窗口的响应迟到把新窗口的数据换回去', async () => {
  const r = vcsRig(mutant(readWeb(VCS_FILE), HIST_LIVE, 'if (!H || _vcsHistQfp() !== fp) return;'));
  r.open();
  r.histFetch(true);
  r.close();
  r.open();
  r.histFetch(true);
  await r.fx.reply(r.histAt(1), LOG([{ rev: '新' }], 1));
  assert.deepEqual(r.revs(), ['新']);
  await r.fx.reply(r.histAt(0), LOG([{ rev: '旧' }], 1));
  assert.deepEqual(r.revs(), ['旧'], '变异体：旧窗口的响应把数据换成了它的');
});

test('对照（变异）：关窗不「只作废」——重开窗口还没取数时，旧窗口的响应回来照样落地', async () => {
  const r = vcsRig(dropIn(readWeb(VCS_FILE), '_vcsHistClose()', HIST_CLOSE));
  r.open();
  r.histFetch(true);
  r.close();
  r.open();                                          // 新窗口还没取数
  await r.fx.reply(r.histAt(), LOG([{ rev: '旧' }], 1));
  assert.deepEqual(r.revs(), ['旧'], '变异体：关窗没有作废在途的取数');
});

test('对照（变异）：取数失败的分支不认过期——关了的窗口被写上错误状态', async () => {
  const r = vcsRig(mutant(readWeb(VCS_FILE), HIST_CATCH, 'if (H) {'));
  const h = r.open();
  r.histFetch(true);
  r.close();
  await r.fx.fail(r.histAt(), new Error('网络断了'));
  assert.match(String(h.fetchErr), /网络断了/, '变异体：关了的窗口被写上了错误状态');
});

test('对照（变异）：回补不「只作废」翻页——翻页迟到照样追加', async () => {
  const r = vcsRig(dropIn(readWeb(VCS_FILE), '_vcsReloadLog()', HIST_IN_LOG));
  r.open();
  r.VCS.log = [{ rev: 'a1' }];
  r.histFetch(false);
  r.reloadLog();
  await r.fx.reply(r.backAt(), LOG([{ rev: 'n1' }], 9));
  await r.fx.reply(r.histAt(), LOG([{ rev: 'a2' }]));
  assert.deepEqual(r.revs(), ['n1', 'a1', 'a2'], '变异体：被回补取代的翻页照样追加');
});

test('对照（变异）：回补不认过期——被弹窗取数取代的回补迟到照样拼头', async () => {
  for (const bad of [mutant(readWeb(VCS_FILE), LOG_LIVE, 'if (false) return;'),
                     dropIn(readWeb(VCS_FILE), '_vcsHistFetch(reset, cb)', LOG_IN_HIST)]) {
    const r = vcsRig(bad);
    r.open();
    r.VCS.log = [{ rev: 'a1' }];
    r.reloadLog();
    r.histFetch(false);
    await r.fx.reply(r.backAt(), LOG([{ rev: 'n1' }], 9));
    assert.deepEqual(r.revs(), ['n1', 'a1'], '变异体：迟到的回补拼了头');
  }
});

test('对照（变异）：回补不分查询态，把在途的查询也作废——查询回来被丢，查询态永远「搜索中…」', async () => {
  const r = vcsRig(mutant(readWeb(VCS_FILE),
    '  if (!(_vcsHist && _vcsHist.querying)) _vcsHistReq.revoke();', '  _vcsHistReq.revoke();'));
  const h = r.open();
  h.querying = true; h.q = { text: '修' };
  r.VCS.log = [{ rev: 'a1' }];
  r.histFetch(true);
  r.reloadLog();
  await r.fx.reply(r.backAt(), LOG([{ rev: 'n1' }], 9));
  await tick();
  await r.fx.reply(r.histAt(), LOG([{ rev: '命中的' }], 1));
  await tick(); await tick();
  assert.deepEqual(h.qlog, [], '变异体：查询结果被丢了');
  assert.equal(h.qbusy, true, '变异体：没有人收尾，一直「搜索中…」');
});

test('对照（变异）：详情不认过期——切走又切回同一个提交，先发的那趟迟到把详情换回去', async () => {
  // 「选中的还是不是它」这一层挡不住这个场景：两趟的选中项相同，只有凭据分得出先后
  const src = readWeb(VCS_FILE);
  assert.equal(src.split(DETAIL_LIVE).length - 1, 2, '成功与失败两处都认');
  const r = vcsRig(src.split(DETAIL_LIVE).join('if (_vcsHist !== H || H.sel !== rev) return;'));
  const h = r.open();
  r.VCS.log = [{ rev: 'r1', msg: '一' }, { rev: 'r2', msg: '二' }];
  h.sel = 'r1'; r.detail('r1');                      // 第一趟
  h.sel = 'r2'; r.detail('r2');                      // 切走
  h.sel = 'r1'; r.detail('r1');                      // 又切回：第三趟（第一趟还在途，缓存还没有）
  await r.fx.reply(r.filesAt(2), CF('新.js'));
  assert.match(r.detailText(), /新\.js/);
  await r.fx.reply(r.filesAt(0), CF('旧.js'));
  assert.match(r.detailText(), /旧\.js/, '变异体：先发的那趟迟到把详情换回去了');
});

test('对照（变异）：详情不认「窗口还是不是这个」——关了的窗口，它那一趟回来照样写缓存、画详情', async () => {
  const src = readWeb(VCS_FILE);
  const gone = src.split(DETAIL_LIVE).join('if (H.sel !== rev || !H.detailReq.live(mine)) return;');
  const r = vcsRig(dropIn(gone, '_vcsHistClose()', DETAIL_KILL));
  const old = r.open();
  r.VCS.log = [{ rev: 'r1', msg: '一' }];
  old.sel = 'r1'; r.detail('r1');
  r.close();
  r.open();                                          // 重开，还没点详情
  await r.fx.reply(r.filesAt(), CF('旧.js'));
  assert.equal(old.files.has('r1'), true, '变异体：关了的那个窗口，它那一趟回来照样写了缓存');
  assert.match(r.detailText(), /旧\.js/, '变异体：照样画了详情');
});

test('对照（变异）：扫描链不认过期、或写操作成功不「只作废」——提交前扫出的快照回盖', async () => {
  const src = readWeb(VCS_FILE);
  for (const bad of [mutant(src, CHG_STALE, 'const _stale = () => VCS.root !== _root0;'),
                     mutant(src, CHG_IN_API, '')]) {
    const r = vcsRig(bad);
    r.VCS.data.changes_pending = true;
    r.reloadChanges();
    const upd = r.fx.queue.length;
    r.api('/api/vcs/update', {}, '更新');
    await r.fx.reply(upd, { ok: true });
    await r.fx.reply(r.chgAt(true), { ok: true, files: [{ path: '旧/' }], shallow_skipped: 0 });
    assert.deepEqual(r.VCS.data.files, [{ path: '旧/' }], '变异体：提交前扫出的旧快照落地了');
  }
});

test('切工程那一处「只作废」在源码里（事件回调里没法单独跑，按形态认）；自己记的号不再有', () => {
  const src = readWeb(VCS_FILE);
  const at = src.indexOf('_vcsChgReq.revoke();   // 作废在途扫描链');
  assert.ok(at > 0, '锚要对上新写法');
  // 切工程的入口是面板 React 渲染层的 onchange 回调（vcs-panel.js 的 switchRoot）
  assert.match(src.slice(Math.max(0, at - 80), at + 160),
    /switchRoot\(v\) \{\s*_vcsChgReq\.revoke\(\);.*\n\s*VCS\.root = v;/,
    '切工程先作废在途扫描链，再换工程');
  for (const old of ['chgGen', '_vcsHistLseq', '_vcsLogSeq', 'myseq', 'let guard = 0']) {
    assert.equal(src.includes(old), false, '自己记的号、会遮蔽导入的局部变量还留着：' + old);
  }
});
