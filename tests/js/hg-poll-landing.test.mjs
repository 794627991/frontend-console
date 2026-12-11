// 会话页三个周期请求落地之前认「这一拍还作不作数」（hgpoll.js 交出来的 live()）：
//   会话列表  harness/sessions.js 的 refreshSessions——凭据还跟着标签页的销毁信号走；
//   上下文用量 harness/fx.js 的 _hgCtxPoll；
//   识图按钮  harness/managers.js 的 paintVisionBtn。
// 这三个模块顶层都碰界面，加载不了整份：把这三个函数原样切出来，配上可控的假请求真跑。
// 各处自己发起的同名调用不带 live()，照常落地。每条带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const SESS = readWeb('harness/sessions.js');
const FX = readWeb('harness/fx.js');
const MGR = readWeb('harness/managers.js');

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
const LIST = { ok: true, sessions: [{ sid: 's1' }], scheme: '甲' };

function sessRig(src, signal) {
  const fx = fakeFetch();
  const paints = [];
  const HG = { sid: 's1', sessions: [], scheme: '' };
  const api = run(block(src, headOf(src, 'let _sessReqHome = guard();', 'const _sessReq = guard();')), {
    guard, _HG: HG, fetch: fx.fetch, renderList: () => { paints.push(1); },
    _hgSessConn: () => 'conn', renderSideStatus() {},
  }, 'return { refresh: refreshSessions, bind: typeof _hgSessBind === "function" ? _hgSessBind : () => {} };');
  if (signal) api.bind(signal);
  return { ...api, fx, HG, paints };
}

test('会话列表：面板关了之后在途的那一拍才回来——不落列表、不重画', async () => {
  const ac = new AbortController();
  const r = sessRig(SESS, ac.signal);
  const p = r.refresh();
  ac.abort();                                        // 关标签页
  await r.fx.reply(0, LIST);
  await p; await tick();
  assert.deepEqual(r.HG.sessions, [], '关了之后回来的列表没有落进状态');
  assert.equal(r.paints.length, 0, '也没有重画');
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
  assert.equal(own.HG.scheme, '甲');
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
  await r.fx.reply(1, { ...LIST, scheme: '乙', sessions: [{ sid: 's2' }] });
  await b; await tick();
  assert.equal(r.HG.scheme, '乙');
  await r.fx.reply(0, LIST);
  await a; await tick();
  assert.equal(r.HG.scheme, '乙', '迟到的那一趟没把方案换回去');
});

test('会话列表：关了再打开——新面板绑新的信号，旧面板在途的那一拍不落进新面板', async () => {
  const ac = new AbortController();
  const r = sessRig(SESS, ac.signal);
  const old = r.refresh();
  ac.abort();
  r.bind(new AbortController().signal);              // 重新建页
  const cur = r.refresh();
  await r.fx.reply(1, { ...LIST, scheme: '乙' });
  await cur; await tick();
  await r.fx.reply(0, LIST);
  await old; await tick();
  assert.equal(r.HG.scheme, '乙', '旧面板那一趟迟到：没覆盖');
});

test('对照（变异）：会话列表的凭据不绑销毁信号——关了面板，在途的那一拍照样落列表、重画', async () => {
  const bad = SESS.replace('function _hgSessBind(signal) { _sessReqHome = guard(signal); }',
                           'function _hgSessBind(signal) { _sessReqHome = guard(); }');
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

// ==================== 识图按钮 ====================

const VISION = { ok: true, enabled: true, mode: 'mcp' };

function visionRig(src) {
  const fx = fakeFetch();
  const btn = el('button');
  const api = run(block(src, headOf(src, 'async function paintVisionBtn(live) {', 'async function paintVisionBtn() {')), {
    _HG: { sid: 's1' }, fetch: fx.fetch, visBtnEl: btn, _HG_EYE: '<svg></svg>',
  }, 'return { paint: paintVisionBtn };');
  return { ...api, fx, btn };
}

test('识图按钮：轮询叫来的那一拍过期了——按钮不动；作数的那一拍、各处自己发起的照常', async () => {
  const stale = visionRig(MGR);
  const a = stale.paint(() => false);
  await stale.fx.reply(0, VISION);
  await a; await tick();
  assert.equal(stale.btn.html.length, 0, '过期的那一拍没写按钮');

  const fresh = visionRig(MGR);
  const b = fresh.paint(() => true);
  await fresh.fx.reply(0, VISION);
  await b; await tick();
  assert.match(fresh.btn.innerHTML, /已启用（MCP）/, '作数的那一拍照常');
  const own = visionRig(MGR);
  const c = own.paint();                             // 保存或开关变化后由面板流程刷新：不带 live
  await own.fx.reply(0, { ...VISION, enabled: false });
  await c; await tick();
  assert.match(own.btn.innerHTML, /未启用/);
});

test('对照（变异）：识图按钮不认轮询给的 live——过期的那一拍照样改按钮', async () => {
  const bad = MGR.replace('    if (live && !live()) return;', '');
  assert.notEqual(bad, MGR, '变异没有命中');
  const r = visionRig(bad);
  const p = r.paint(() => false);
  await r.fx.reply(0, VISION);
  await p; await tick();
  assert.equal(r.btn.html.length, 1, '变异体：过期的那一拍改了按钮');
});
