// 代次凭据（core/guard.js）的迁移——导航这一域：跳转历史入栈、目录选择弹层里的「推荐分析」。
//
// 从真实源码里切出那一段，配上可控的假请求、假轮询真跑。钉的是「乱序回来」：重新推荐在途时又点了
// 一次、「全部清除」、关闭弹层——过期的那一趟回来不许动界面；它要是真把任务起起来了，要把任务取消掉
// （推荐槽是全局的）。断言只用可观察的行为，每处带变异对照（把过期判定拆掉，断言必须红）。
// 只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const NAV = 'editor/nav.js';

// ---- 跳转历史入栈：连续跳转 A→甲、B→乙，打开文件的两趟可能乱序回来，只有最新那次写栈 ----

function jumpRig(src, open) {
  const decl = src.match(/^  (?:let _jumpSeq = 0;|const _jumpReq = guard\(\);)$/m);
  assert.ok(decl, '找不到跳转入栈的号 / 凭据声明');
  const fn = cut(src, 'function _jumpOpen(fromEditor, path, opts) {', '\n  }\n');
  const opens = [];                                // smartOpen 的每一趟，由测试决定谁先回来
  const hist = [];
  const jump = run(decl[0] + '\n' + fn, {
    guard,
    _navPos: (ed) => ({ path: ed + '.txt', line: 7, col: 1 }),
    smartOpen: open || ((path) => new Promise((resolve) => { opens.push({ path, resolve }); })),
    navPush: (pos) => { hist.push(pos); },
  }, 'return _jumpOpen;');
  const opened = async (i, ok) => { opens[i].resolve(ok); await tick(); await tick(); };
  return {
    opens, hist,
    jump: (from, path) => jump(from, path),
    opened,
    paths: () => hist.map((p) => p.path),
  };
}

test('跳转历史：连着跳两次，后一次先打开——栈里只有后一次；前一次迟到不写', async () => {
  const r = jumpRig(readWeb(NAV));
  const a = r.jump('A', 'D:/甲.js');
  const b = r.jump('B', 'D:/乙.js');
  await r.opened(1, true);
  await b;
  assert.deepEqual(r.paths(), ['B.txt', 'D:/乙.js'], '后一次：来源与目标都入栈');
  await r.opened(0, true);
  await a;
  assert.deepEqual(r.paths(), ['B.txt', 'D:/乙.js'], '前一次迟到：没写');
});

test('跳转历史：一次回来后再跳下一次照常；取消与失败都不入栈', async () => {
  const r = jumpRig(readWeb(NAV));
  const a = r.jump('A', 'D:/甲.js');
  await r.opened(0, true);
  await a;
  const b = r.jump('A', 'D:/乙.js');
  await r.opened(1, true);
  await b;
  assert.deepEqual(r.paths(), ['A.txt', 'D:/甲.js', 'A.txt', 'D:/乙.js']);
  const c = r.jump('A', 'D:/丙.js');
  await r.opened(2, 'cancelled');                  // 用户在「选择打开方式」里点了取消
  await c;
  const d = r.jump('A', 'D:/丁.js');
  await r.opened(3, false);
  await d;
  const e = r.jump('A', 'D:/戊.js');
  await r.opened(4, true);
  await e;
  assert.equal(r.paths().length, 6, '取消与失败各一次都没入栈，之后的一次照常');
});

test('跳转历史：打开当场就完成的（没登记打开器时 smartOpen 同步返回）——当场入栈，不等任何一趟', async () => {
  let asked = 0;
  const r = jumpRig(readWeb(NAV), () => { asked++; return undefined; });
  r.jump('A', 'D:/甲.js');
  assert.deepEqual(r.paths(), ['A.txt', 'D:/甲.js'], '同步打开：当场入栈');
  await tick();
  await tick();
  assert.deepEqual(r.paths(), ['A.txt', 'D:/甲.js'], '之后没有第二遍');
  assert.equal(asked, 1);
  assert.deepEqual(r.opens, [], '没有等任何一趟');
});

test('对照（变异）：同步打开那一支不入栈——跳过去了，历史里却没有这一笔', async () => {
  const bad = mutant(readWeb(NAV),
                     '    } else {\n      commit();                          // 同步路径兜底\n    }\n', '    }\n');
  let asked = 0;
  const r = jumpRig(bad, () => { asked++; return undefined; });
  r.jump('A', 'D:/甲.js');
  await tick();
  assert.equal(asked, 1, '变异体照样打开了文件');
  assert.deepEqual(r.paths(), [], '变异体：历史里没有这一笔——回不去、也前进不到');
});

// ---- 推荐分析：请后端起任务、定时看进度、结果交给弹层 ----
// _scopeRecommend 是独立函数，直接调用；关闭弹层那一段从弹层函数里切出来真跑（它带着「取消不取消
// 任务」的参数）。脚手架给出这组动作：run 发起推荐、clear 是「全部清除」、close 是关闭弹层。

const START = '/api/nav/scope_recommend';
const CANCEL = '/api/nav/scope_recommend_cancel';
const POLL = '/api/nav/scope_recommend_poll';
// 请求一律按地址认：清除、关闭自己也会往队列里发取消请求，不能拿队尾当启动或轮询。
// 启动请求要整段地址相等——取消与轮询的地址都以它开头
const started = (fx) => fx.queue.map((q) => q.url === START).lastIndexOf(true);
const runIdOf = (q) => JSON.parse(q.body).run_id;
const pollAt = (fx) => fx.queue.map((q) => q.url.startsWith(POLL + '?')).lastIndexOf(true);

function observe() {
  const fx = fakeFetch();
  const ticks = [];                                // setInterval 登记的轮询回调
  const cleared = [];                              // clearInterval 收到的句柄
  const applied = [];
  const stLab = el('span'), bRec = el('button'), bOk = el('button');
  const setBusy = (busy, txt) => { bRec.disabled = busy; bOk.disabled = busy; stLab.textContent = txt || ''; };
  const timers = {
    setInterval: (fn) => { ticks.push(fn); return ticks.length; },
    clearInterval: (id) => { cleared.push(id); },
  };
  return {
    fx, ticks, cleared, applied, stLab, bRec, bOk, setBusy, timers,
    // 弹层交给推荐任务的两个写界面的入口（与弹层里的写法一致）
    ports: { setBusy, setProgress: (txt) => { stLab.textContent = txt; } },
    labels: () => stLab.text.slice(),
    label: () => stLab.text[stLab.text.length - 1],
    cancels: () => fx.queue.filter((q) => q.url === CANCEL).map(runIdOf),
    tick: () => ticks[ticks.length - 1](),       // 当前这一轮轮询的下一拍
  };
}

function recRig(src) {
  const fn = cut(src, 'function _scopeRecommend(deps) {', '\n  }\n');
  const closeFn = cut(src, 'const _closePick = (doCancel) => {', '\n    };\n');
  const o = observe();
  const make = run(fn, { guard, fetch: o.fx.fetch, encodeURIComponent, ...o.timers }, 'return _scopeRecommend;');
  const rec = make({
    root: 'D:/工程', deadRuns: new Set(), ...o.ports,
    apply: (res) => { o.applied.push(res); },
  });
  const api = run(closeFn, { _rec: rec, ov: { parentNode: null } },
                  // 关闭弹层；传 false：只收尾，不取消后端任务
                  'return { close: (cancel) => _closePick(cancel !== false) };');
  return { ...o, ...api, run: (force) => rec.run(force), clear: () => rec.abandon() };
}

test('推荐：启动在途时又点了一次「重新推荐」——前一趟迟到，任务取消掉、不接管、不动状态行', async () => {
  const r = recRig(readWeb(NAV));
  const slow = r.run(true);
  const fast = r.run(true);
  await r.fx.reply(started(r.fx), { ok: true, run_id: 'r2' });
  await fast;
  assert.equal(r.ticks.length, 1, '后一趟：开始轮询');
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await slow;
  assert.deepEqual(r.cancels(), ['r1'], '前一趟把任务起起来了：取消掉，别白占全局推荐槽');
  assert.equal(r.ticks.length, 1, '前一趟：没有另起一轮轮询');
  assert.equal(r.label(), '推荐分析中…（首次需扫描全树，约 20~60 秒）', '状态行没被前一趟改');
});

test('推荐：启动在途时点「全部清除」——启动回来作废，任务取消掉，状态行停在「已清除」', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(false);
  r.clear();
  r.setBusy(false, '已清除（在途推荐结果不再回填）');
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  assert.deepEqual(r.cancels(), ['r1']);
  assert.equal(r.ticks.length, 0, '没开始轮询');
  assert.equal(r.label(), '已清除（在途推荐结果不再回填）');
  assert.equal(r.bRec.disabled, false);
});

test('推荐：启动失败晚到（期间清除过）——不写「启动失败」，按钮保持可用', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(false);
  r.clear();
  r.setBusy(false, '已清除（在途推荐结果不再回填）');
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.equal(r.label(), '已清除（在途推荐结果不再回填）');
  assert.equal(r.bRec.disabled, false);
});

test('推荐：启动在途时关闭弹层——启动回来作废，任务取消掉，不拉起轮询', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(false);
  r.close();
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  assert.deepEqual(r.cancels(), ['r1']);
  assert.equal(r.ticks.length, 0);
  assert.equal(r.label(), '推荐分析中…（首次需扫描全树，约 20~60 秒）', '关闭之后回来：状态行没再动');
});

test('推荐：轮询在途时清除——这一拍回来丢弃，不回填结果，轮询停掉', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(false);
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  const beat = r.tick();
  assert.equal(r.fx.queue[pollAt(r.fx)].url, POLL + '?root=D%3A%2F%E5%B7%A5%E7%A8%8B');
  r.clear();
  r.setBusy(false, '已清除（在途推荐结果不再回填）');
  await r.fx.reply(pollAt(r.fx), { ok: true, ok_done: true, result: { nodes: [{ rel: 'a' }] } });
  await beat;
  assert.deepEqual(r.applied, [], '清除之后到达的推荐结果没有回填');
  assert.equal(r.label(), '已清除（在途推荐结果不再回填）');
  assert.deepEqual(r.cleared, [1], '轮询停了');
});

test('推荐：轮询期间点「全部清除」——放弃时不带参数，当前任务照样取消掉，不白占全局推荐槽', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(false);
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  const beat = r.tick();
  r.clear();                                      // 「全部清除」就是这样放弃的：不带参数
  assert.deepEqual(r.cancels(), ['r1'], '默认连当前任务一起取消');
  assert.deepEqual(r.cleared, [1], '轮询停了');
  await r.fx.reply(pollAt(r.fx), { ok: true, running: true, cur: '扫描' });
  await beat;
  assert.deepEqual(r.applied, [], '清除之后到达的这一拍不回填');
});

test('对照（变异）：放弃的默认值不带取消——全部清除之后任务没人取消，白占全局推荐槽', async () => {
  const src = readWeb(NAV);
  const bad = mutant(src, 'const abandon = (cancelTask = true) => {', 'const abandon = (cancelTask = false) => {');
  assert.notEqual(bad, src, '变异没有命中');
  const r = recRig(bad);
  const p = r.run(false);
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  r.clear();
  assert.deepEqual(r.cancels(), [], '变异体：没有发取消请求');
});

test('推荐：轮询期间关闭弹层——当前任务取消掉；只收尾不取消任务时，在途的照样作废', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(false);
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  r.close();
  assert.deepEqual(r.cancels(), ['r1']);
  assert.deepEqual(r.cleared, [1]);
  const soft = recRig(readWeb(NAV));
  const q = soft.run(false);
  await soft.fx.reply(0, { ok: true, run_id: 'r1' });
  await q;
  const beat = soft.tick();
  soft.close(false);
  assert.deepEqual(soft.cancels(), [], '没要求取消：不发取消请求');
  await soft.fx.reply(pollAt(soft.fx), { ok: true, ok_done: true, result: { nodes: [1] } });
  await beat;
  assert.deepEqual(soft.applied, [], '收尾之后到达的结果不回填');
  assert.deepEqual(soft.cleared, [1]);
});

test('推荐：一路正常——进度写到状态行，完成后结果交给弹层去应用、轮询停', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(false);
  assert.equal(r.bRec.disabled, true, '推荐期间不许再点');
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  const b1 = r.tick();
  await r.fx.reply(pollAt(r.fx), { ok: true, running: true, cur: '扫描', percent: 4, total: 50 });
  await b1;
  assert.equal(r.label(), '推荐分析中：扫描 (2/50)');
  const b2 = r.tick();
  await r.fx.reply(pollAt(r.fx), { ok: true, ok_done: true, result: { nodes: [1], dirs: { a: 1 }, scan_seconds: 3 } });
  await b2;
  assert.deepEqual(r.applied, [{ nodes: [1], dirs: { a: 1 }, scan_seconds: 3 }], '结果交给弹层去应用');
  assert.deepEqual(r.cleared, [1], '完成后轮询停');
  assert.deepEqual(r.cancels(), [], '一路正常：没有取消过任何任务');
  // 「推荐完成」的提示与按钮恢复是弹层应用结果时写的，不归这一段
  assert.equal(r.labels().some((t) => t.indexOf('推荐完成') >= 0), false);
});

test('推荐：后端说「进行中」——照常接管轮询；是已经放弃掉的任务就不接管', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(true);
  await r.fx.reply(0, { ok: false, err: '进行中', run_id: 'r9' });
  await p;
  assert.equal(r.ticks.length, 1, '进行中的任务：接管轮询');
  const p2 = r.run(true);
  await r.fx.reply(started(r.fx), { ok: false, err: '进行中', run_id: 'r8' });
  await p2;
  assert.equal(r.ticks.length, 2, '又接管一次：换上新的一轮轮询');
  // 关闭弹层会把当前任务取消掉并登记为「已放弃」；这种任务再被后端报「进行中」也不接管
  const rig2 = recRig(readWeb(NAV));
  const q = rig2.run(true);
  await rig2.fx.reply(0, { ok: true, run_id: 'r7' });
  await q;
  rig2.close();
  assert.deepEqual(rig2.cancels(), ['r7']);
  const q2 = rig2.run(true);
  await rig2.fx.reply(started(rig2.fx), { ok: false, err: '进行中', run_id: 'r7' });
  await q2;
  assert.equal(rig2.ticks.length, 1, '已放弃的任务不接管');
  assert.equal(rig2.label(), '上一个推荐任务正在退出——请再点一次「重新推荐」');
  assert.equal(rig2.bRec.disabled, false);
});

test('推荐：轮询连续失败到上限就停并提示；任务属于别的工程也停', async () => {
  const r = recRig(readWeb(NAV));
  const p = r.run(false);
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  for (let i = 0; i < 20; i++) {
    const b = r.tick();
    await r.fx.reply(pollAt(r.fx), { ok: false });
    await b;
  }
  assert.equal(r.label(), '推荐轮询失败（后端返回错误）——请点「重新推荐」重试');
  assert.equal(r.bRec.disabled, false);
  const other = recRig(readWeb(NAV));
  const q = other.run(false);
  await other.fx.reply(0, { ok: true, run_id: 'r1' });
  await q;
  const b = other.tick();
  await other.fx.reply(pollAt(other.fx), { ok: true, mine: false, root: 'D:/别的' });
  await b;
  assert.equal(other.label(), '推荐任务属于其他工程（D:/别的），请稍后重试');
  assert.equal(other.bRec.disabled, false);
});

test('弹层里点「全部清除」就是放弃在途推荐：自己不再记号、不再各写一遍取消', () => {
  const src = readWeb(NAV);
  const clr = cut(src, 'bClr.onclick = () => {', '\n    };\n');
  assert.match(clr, /_rec\.abandon\(\);\s*_setBusy\(false, '已清除/);
  const closeFn = cut(src, 'const _closePick = (doCancel) => {', '\n    };\n');
  assert.match(closeFn, /_rec\.abandon\(doCancel\);/);
  assert.match(src, /bRec\.onclick = \(\) => _rec\.run\(true\);/);
  assert.match(src, /_rec\.run\(false\);\s*\}/);
  for (const old of ['_jumpSeq', '_recEpoch', '_myEpoch', '_runRecommend', '_stopPoll', '_pollErr']) {
    assert.equal(src.includes(old), false, '自己记的号、各写一遍的收尾还留着：' + old);
  }
  // 取消请求只有一处发：推荐任务里的 cancel
  assert.equal(src.split("fetch('/api/nav/scope_recommend_cancel'").length - 1, 1);
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须红 ----

const JUMP_LIVE = 'if (!_jumpReq.live(mine)) return;';
// 启动回来那一处要连下一行一起认：轮询回调里的判定以同一串开头，而且排在前面
const REC_RUN = 'if (!req.live(mine)) {\n          // 期间被「全部清除」';
const REC_CATCH = 'if (!req.live(mine)) return;';
const REC_POLL = 'if (!req.live(mine)) { stopPoll(); return; }';

test('对照（变异）：跳转历史不认过期——前一次迟到也写了栈', async () => {
  const r = jumpRig(mutant(readWeb(NAV), JUMP_LIVE, 'if (false) return;'));
  const a = r.jump('A', 'D:/甲.js');
  const b = r.jump('B', 'D:/乙.js');
  await r.opened(1, true);
  await b;
  await r.opened(0, true);
  await a;
  assert.deepEqual(r.paths(), ['B.txt', 'D:/乙.js', 'A.txt', 'D:/甲.js'], '变异体：前一次也写了');
});

test('对照（变异）：推荐启动不认过期——前一趟迟到后另起一轮轮询', async () => {
  const src = readWeb(NAV);
  const r = recRig(mutant(src, REC_RUN, 'if (false) {\n          // 期间被「全部清除」'));
  const slow = r.run(true);
  const fast = r.run(true);
  await r.fx.reply(1, { ok: true, run_id: 'r2' });
  await fast;
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await slow;
  assert.equal(r.ticks.length, 2, '变异体：过期的这一趟也拉起了轮询');
});

test('对照（变异）：轮询不认过期——清除之后到达的结果回填了', async () => {
  const src = readWeb(NAV);
  assert.equal(src.split(REC_POLL).length - 1, 2, '轮询回调里 await 前后各认一次');
  const r = recRig(src.split(REC_POLL).join('if (false) { stopPoll(); return; }'));
  const p = r.run(false);
  await r.fx.reply(0, { ok: true, run_id: 'r1' });
  await p;
  const beat = r.tick();
  r.clear();
  await r.fx.reply(pollAt(r.fx), { ok: true, ok_done: true, result: { nodes: [1] } });
  await beat;
  assert.deepEqual(r.applied, [{ nodes: [1] }], '变异体：清除之后结果照样回填');
});

test('对照（变异）：启动失败不认过期——清除之后晚到的失败把状态行改成「启动失败」', async () => {
  // 只拆 catch 里那一处：它只管「失败晚到」
  const src = readWeb(NAV);
  const r = recRig(mutant(src, REC_CATCH, 'if (false) return;'));
  const p = r.run(false);
  r.clear();
  r.setBusy(false, '已清除（在途推荐结果不再回填）');
  await r.fx.fail(0, new Error('网络断了'));
  await p;
  assert.match(r.label(), /^推荐启动失败/, '变异体：过期的失败写了状态行');
});
