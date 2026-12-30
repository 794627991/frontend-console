// 会话页两个周期请求落地之前认「这一拍还作不作数」（hgpoll.js 交出来的 live()）：
//   会话列表  harness/sessions.js 的 refreshSessions——凭据还跟着标签页的销毁信号走；
//   上下文用量 harness/fx.js 的 _hgCtxPoll。
// 这两个模块顶层都碰界面，加载不了整份：把这两个函数原样切出来，配上可控的假请求真跑。
// 各处自己发起的同名调用不带 live()，照常落地。每条带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const SESS = readWeb('harness/sessions.js');
const FX = readWeb('harness/fx.js');

/** 从 head 那一行起，到按它的缩进收尾的 `}` 为止（模块级的函数或声明段）。 */
function block(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const end = '\n' + ' '.repeat(a - (src.lastIndexOf('\n', a) + 1)) + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}

// ==================== 会话列表 ====================

/** 同一个函数改过签名：新的在就取新的，不然取旧的——同一套测试要能在修复之前的源码上
 *  跑起来，红在行为上，不是红在找不到函数名。 */
function headOf(src, now, before) {
  if (src.includes(now)) return now;
  assert.ok(src.includes(before), '源码里既没有 ' + now + '，也没有 ' + before);
  return before;
}
const LIST = { ok: true, sessions: [{ sid: 's1' }] };

function sessRig(src, signal) {
  const fx = fakeFetch();
  const paints = [];
  const timers = [];              // 排下去的重试不真跑：记成 { fn, ms, sig }，测试决定什么时候放它跑
  const HG = { sid: 's1', sessions: [] };
  // 只取凭据那一行、绑信号的函数、没就绪时隔一秒再要的那一段、刷新函数四段（中间隔着排队条画完之后量高的那几个，不归这里）
  const seg = cut(src, '  ' + headOf(src, 'let _sessReqHome = guard();', 'const _sessReq = guard();'), '\n') + '\n' +
              cut(src, '  function _hgSessBind(signal) {', '\n') + '\n' +
              cut(src, '  const _SESS_RETRY_MS = 1000;', '\n  }\n') + '\n' +
              cut(src, '  async function refreshSessions(live) {', '\n  }\n');
  const doc = { hidden: false };   // 页面露着；「藏着不发」的用例自己翻它
  const api = run(seg, {
    // 列表怎么画在 composer/side.jsx（订阅界面状态仓库里的 sessions）；这里数的是落地之后跟着做的事：记一拍——
    // 列表里带了在飞的后台命令，胶囊与任务管理面板的「后台任务」分栏靠这一拍跟上
    guard, _HG: HG, fetch: fx.fetch, renderSideStatus: () => { paints.push(1); }, harnessTitle() {},
    _hgSessConn: () => 'conn',
    timeout: (fn, ms, sig) => { timers.push({ fn, ms, sig }); return timers.length; },
    document: doc,
  }, 'return { refresh: refreshSessions, bind: typeof _hgSessBind === "function" ? _hgSessBind : () => {} };');
  if (signal) api.bind(signal);
  return { ...api, fx, HG, paints, timers, doc };
}

test('会话列表：面板关了之后在途的那一拍才回来——不落列表、落地后的那一步也不做', async () => {
  const ac = new AbortController();
  const r = sessRig(SESS, ac.signal);
  const p = r.refresh();
  ac.abort();                                        // 关标签页
  await r.fx.reply(0, LIST);
  await p; await tick();
  assert.deepEqual(r.HG.sessions, [], '关了之后回来的列表没有落进状态');
  assert.equal(r.paints.length, 0, '落地后的那一步也没做');
});

test('会话列表：轮询叫来的那一拍过期了——不动界面；各处自己发起的（不带 live）照常落地', async () => {
  const stale = sessRig(SESS);
  const a = stale.refresh(() => false);              // 轮询给的：这一拍已经不作数
  await stale.fx.reply(0, LIST);
  await a; await tick();
  assert.deepEqual(stale.HG.sessions, [], '过期的那一拍没落地');
  assert.equal(stale.paints.length, 0);

  const own = sessRig(SESS);
  const b = own.refresh();                           // 事件触发的：不带 live
  await own.fx.reply(0, LIST);
  await b; await tick();
  assert.deepEqual(own.HG.sessions, [{ sid: 's1' }]);
  assert.equal(own.paints.length, 1);

  const fresh = sessRig(SESS);
  const c = fresh.refresh(() => true);
  await fresh.fx.reply(0, LIST);
  await c; await tick();
  assert.equal(fresh.paints.length, 1, '作数的那一拍照常');
});

test('会话列表：连着两次，后一次先回——后一次的落地，前一次迟到不覆盖', async () => {
  const r = sessRig(SESS);
  const a = r.refresh();
  const b = r.refresh();
  await r.fx.reply(1, { ...LIST, sessions: [{ sid: 's2' }] });
  await b; await tick();
  assert.equal(r.HG.sessions[0].sid, 's2');
  await r.fx.reply(0, LIST);
  await a; await tick();
  assert.equal(r.HG.sessions[0].sid, 's2', '迟到的那一趟没把列表换回去');
});

test('会话列表：关了再打开——新面板绑新的信号，旧面板在途的那一拍不落进新面板', async () => {
  const ac = new AbortController();
  const r = sessRig(SESS, ac.signal);
  const old = r.refresh();
  ac.abort();
  r.bind(new AbortController().signal);              // 重新建页
  const cur = r.refresh();
  await r.fx.reply(1, { ...LIST, sessions: [{ sid: 's2' }] });
  await cur; await tick();
  await r.fx.reply(0, LIST);
  await old; await tick();
  assert.equal(r.HG.sessions[0].sid, 's2', '旧面板那一趟迟到：没覆盖');
});

test('对照（变异）：会话列表的凭据不绑销毁信号——关了面板，在途的那一拍照样落列表、重画', async () => {
  const bad = SESS.replace('function _hgSessBind(signal) { _sessReqHome = guard(signal); _sessSignal = signal || null; _sessRetry = 0; }',
                           'function _hgSessBind(signal) { _sessReqHome = guard(); _sessSignal = signal || null; _sessRetry = 0; }');
  assert.notEqual(bad, SESS, '变异没有命中');
  const ac = new AbortController();
  const r = sessRig(bad, ac.signal);
  const p = r.refresh();
  ac.abort();
  await r.fx.reply(0, LIST);
  await p; await tick();
  assert.equal(r.paints.length, 1, '变异体：面板关了，列表还是落了、重画了');
});

test('对照（变异）：会话列表不认轮询给的 live——过期的那一拍照样落地', async () => {
  const bad = SESS.replace('if (!req.live(my) || (live && !live())) return;', 'if (!req.live(my)) return;');
  assert.notEqual(bad, SESS, '变异没有命中');
  const r = sessRig(bad);
  const p = r.refresh(() => false);
  await r.fx.reply(0, LIST);
  await p; await tick();
  assert.equal(r.paints.length, 1, '变异体：过期的那一拍落地了');
});

test('会话列表：后端还没就绪（刚启动那几秒，接口回的不是 ok）——隔一秒再要一次、要到为止；就绪之后再失败不排重试', async () => {
  const ac = new AbortController();
  const r = sessRig(SESS, ac.signal);
  const p = r.refresh();                                // 建页后的头一拍
  await r.fx.reply(0, { ok: false, err: '还没就绪' });
  await p; await tick();
  assert.deepEqual(r.HG.sessions, [], '没拿到：列表不动');
  assert.equal(r.HG.sessionsReady, undefined, '也还不算就绪');
  assert.deepEqual(r.timers.map((x) => x.ms), [1000], '排了一次一秒后的重试');
  assert.equal(r.timers[0].sig, ac.signal, '重试跟着会话页的销毁信号走：页面关了它就不跑了');
  r.timers[0].fn();                                     // 一秒到
  assert.equal(r.fx.queue.length, 2, '再要了一回');
  await r.fx.reply(1, LIST);
  await tick(); await tick();
  assert.deepEqual(r.HG.sessions, [{ sid: 's1' }], '接上了：落进状态');
  assert.equal(r.HG.sessionsReady, true, '从这一拍起算就绪');
  assert.equal(r.timers.length, 1, '就绪了：不再排');
  // 就绪之后再失败：列表留在上一份，照旧等轮询
  const q = r.refresh();
  await r.fx.fail(2, new Error('网络断了'));
  await q; await tick();
  assert.deepEqual(r.HG.sessions, [{ sid: 's1' }], '列表留在上一份');
  assert.equal(r.timers.length, 1, '就绪之后失败不排重试');
});

test('会话列表：请求抛错同样排重试；排着的还没到点不重复排；页面关了、或那一拍过期了才失败的不排', async () => {
  const ac = new AbortController();
  const r = sessRig(SESS, ac.signal);
  const a = r.refresh();
  await r.fx.fail(0, new Error('网络断了'));
  await a; await tick();
  assert.equal(r.timers.length, 1, '抛错也排');
  const b = r.refresh();                                // 排着的还没到点，别处又叫了一拍（事件触发的）
  await r.fx.fail(1, new Error('网络断了'));
  await b; await tick();
  assert.equal(r.timers.length, 1, '排着的还没到点：不重复排');
  // 页面关了之后在途的那一拍才失败：不排
  const ac2 = new AbortController();
  const r2 = sessRig(SESS, ac2.signal);
  const c = r2.refresh();
  ac2.abort();
  await r2.fx.fail(0, new Error('网络断了'));
  await c; await tick();
  assert.equal(r2.timers.length, 0, '关了之后回来的那一拍失败：不排');
  // 轮询叫来的那一拍过期了才失败：同样不排
  const ac3 = new AbortController();
  const r3 = sessRig(SESS, ac3.signal);
  const d = r3.refresh(() => false);
  await r3.fx.fail(0, new Error('网络断了'));
  await d; await tick();
  assert.equal(r3.timers.length, 0, '过期的那一拍失败：不排');
  // 对照（变异）：排着的还没到点也再排一个——同一秒里的几拍失败叠出好几个重试
  const ac4 = new AbortController();
  const dup = sessRig(mutant(SESS, 'if (_sessRetry || !_sessSignal || document.hidden) return;', 'if (!_sessSignal) return;'), ac4.signal);
  const e1 = dup.refresh();
  await dup.fx.fail(0, new Error('网络断了'));
  await e1; await tick();
  const e2 = dup.refresh();
  await dup.fx.fail(1, new Error('网络断了'));
  await e2; await tick();
  assert.equal(dup.timers.length, 2, '变异体：排了两个');
});

test('会话列表：排着的重试跟着页面一起取消了，新页面里失败照样排（名额要还回来）', async () => {
  const ac = new AbortController();
  const r = sessRig(SESS, ac.signal);
  const a = r.refresh();
  await r.fx.fail(0, new Error('网络断了'));
  await a; await tick();
  assert.equal(r.timers.length, 1, '排了一个');
  ac.abort();                                          // 关页：排着的那个随信号取消（回调不跑）
  r.bind(new AbortController().signal);                // 重开：新页绑新信号
  const b = r.refresh();
  await r.fx.fail(1, new Error('网络断了'));
  await b; await tick();
  assert.equal(r.timers.length, 2, '新页面里照样排了一个');
  // 对照（变异）：建页不还名额——旧的重试被取消了却还占着，新页面里再也不排，只能干等 10 秒一拍的轮询
  const bad = sessRig(mutant(SESS, '_sessSignal = signal || null; _sessRetry = 0; }', '_sessSignal = signal || null; }'),
    new AbortController().signal);
  const c = bad.refresh();
  await bad.fx.fail(0, new Error('网络断了'));
  await c; await tick();
  assert.equal(bad.timers.length, 1);
  bad.bind(new AbortController().signal);
  const d = bad.refresh();
  await bad.fx.fail(1, new Error('网络断了'));
  await d; await tick();
  assert.equal(bad.timers.length, 1, '变异体：新页面里没排');
});

test('会话列表：页面藏着的时候不排重试（与轮询器同一个门）；露面后那一拍失败照常排', async () => {
  const ac = new AbortController();
  const r = sessRig(SESS, ac.signal);
  r.doc.hidden = true;
  const a = r.refresh();
  await r.fx.fail(0, new Error('网络断了'));
  await a; await tick();
  assert.equal(r.timers.length, 0, '藏着：不排');
  r.doc.hidden = false;
  const b = r.refresh();
  await r.fx.fail(1, new Error('网络断了'));
  await b; await tick();
  assert.equal(r.timers.length, 1, '露面后：照常排');
});

test('对照（变异）：没就绪时不再要——列表停在「正在连接…」，干等十秒一拍的轮询', async () => {
  const notOk = sessRig(mutant(SESS, '      else if (!_HG.sessionsReady) sessRetrySoon();', ''), new AbortController().signal);
  const a = notOk.refresh();
  await notOk.fx.reply(0, { ok: false, err: '还没就绪' });
  await a; await tick();
  assert.equal(notOk.timers.length, 0, '变异体：回的不是 ok，没排重试');
  const threw = sessRig(mutant(SESS,
    '} catch(_) { if (!_HG.sessionsReady && req.live(my) && !(live && !live())) sessRetrySoon(); }', '} catch(_) {}'),
    new AbortController().signal);
  const b = threw.refresh();
  await threw.fx.fail(0, new Error('网络断了'));
  await b; await tick();
  assert.equal(threw.timers.length, 0, '变异体：抛错没排重试');
});

test('对照（变异）：重试不跟会话页的销毁信号——页面关了，排着的那一秒到点照样去要', async () => {
  const bad = sessRig(mutant(SESS, '_SESS_RETRY_MS, _sessSignal);', '_SESS_RETRY_MS);'), new AbortController().signal);
  const p = bad.refresh();
  await bad.fx.reply(0, { ok: false, err: '还没就绪' });
  await p; await tick();
  assert.equal(bad.timers.length, 1);
  assert.equal(bad.timers[0].sig, undefined, '变异体：排下去的重试没带销毁信号');
  // 对照自己没失效：正经的重试带着它
  const ac = new AbortController();
  const good = sessRig(SESS, ac.signal);
  const q = good.refresh();
  await good.fx.reply(0, { ok: false, err: '还没就绪' });
  await q; await tick();
  assert.equal(good.timers[0].sig, ac.signal);
});

test('对照（变异）：接到列表不记「就绪」——之后每次失败都再排重试；没就绪的空清单也画成「暂无会话」', async () => {
  const ac = new AbortController();
  const r = sessRig(mutant(SESS, '_HG.sessionsReady = true;\n', ''), ac.signal);
  const p = r.refresh();
  await r.fx.reply(0, LIST);
  await p; await tick();
  assert.deepEqual(r.HG.sessions, [{ sid: 's1' }]);
  assert.equal(r.HG.sessionsReady, undefined, '变异体：接到列表也没记就绪');
  const q = r.refresh();
  await r.fx.fail(1, new Error('网络断了'));
  await q; await tick();
  assert.equal(r.timers.length, 1, '变异体：就绪之后失败又排了重试');
  // 对照自己没失效：正经的接到列表就记下，之后失败不排
  const ac2 = new AbortController();
  const good = sessRig(SESS, ac2.signal);
  const g = good.refresh();
  await good.fx.reply(0, LIST);
  await g; await tick();
  assert.equal(good.HG.sessionsReady, true);
});

// ==================== 上下文用量 ====================

const CTX = { ok: true, sid: 's1', used: 100, window: 200000 };

function ctxRig(src) {
  const fx = fakeFetch();
  const rings = [];
  const HG = { sid: 's1', busy: false };
  const api = run('let _hgCtxInFlight = false, _hgCtxPollPending = false;\n' +
    'const set__hgCtxInFlight = (v) => { _hgCtxInFlight = v; };\n' +
    'const set__hgCtxPollPending = (v) => { _hgCtxPollPending = v; };\n' +
    block(src, headOf(src, 'function _hgCtxPoll(live) {', 'function _hgCtxPoll() {')), {
    _HG: HG, fetch: fx.fetch,
    _hgCtxWinGet: () => 0, _HG_CTX_FALLBACK: 256000, _hgDrawCtxRing() {}, _hgCtxSave() {},
    localStorage: { getItem: () => 'null' }, renderCtxRing: (o) => { rings.push(o); },
  }, 'return { poll: _hgCtxPoll, state: () => ({ inFlight: _hgCtxInFlight, pending: _hgCtxPollPending }) };');
  return { ...api, fx, HG, rings };
}

test('上下文用量：轮询叫来的那一拍过期了——不重画；在途与待补的标志照常收', async () => {
  const r = ctxRig(FX);
  r.poll(() => false);
  await r.fx.reply(0, CTX);
  await tick(); await tick(); await tick();
  assert.equal(r.rings.length, 0, '过期的那一拍没重画');
  assert.deepEqual(r.state(), { inFlight: false, pending: false }, '标志收干净了，后面的拍不被挡');
});

test('上下文用量：作数的那一拍、各处自己发起的——照常重画', async () => {
  const a = ctxRig(FX);
  a.poll(() => true);
  await a.fx.reply(0, CTX);
  await tick(); await tick(); await tick();
  assert.equal(a.rings.length, 1);
  const b = ctxRig(FX);
  b.poll();                                          // 每轮结束另有一次：不带 live
  await b.fx.reply(0, CTX);
  await tick(); await tick(); await tick();
  assert.equal(b.rings.length, 1);
});

test('对照（变异）：上下文用量不认轮询给的 live——过期的那一拍照样重画', async () => {
  const bad = FX.replace('        if (live && !live()) return;\n', '');
  assert.notEqual(bad, FX, '变异没有命中');
  const r = ctxRig(bad);
  r.poll(() => false);
  await r.fx.reply(0, CTX);
  await tick(); await tick(); await tick();
  assert.equal(r.rings.length, 1, '变异体：过期的那一拍重画了');
});
