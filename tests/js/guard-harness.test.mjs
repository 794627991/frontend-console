// 代次凭据（core/guard.js）的迁移——会话页这一域：原先自己记号、各写各的地方换成公共件。
//
// 从真实源码里切出那一段（模块级的声明 + 那个函数），配上可控的假请求与假的界面元素真跑。
// 钉的是「乱序回来」：后发先到时界面是后发那趟的结果；先发那趟迟到不覆盖（成功、失败都要认）；
// 在途时切到别的会话，回来不动；最新那趟失败照常处理。断言只用可观察的行为。
// 每处带变异对照（把过期判定拆掉，断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');

// ---- 切模型（harness/chatctl.js）：快速连切 A、B，两次请求的响应可能乱序 ----

function applyModelRig(src) {
  const fns = cut(src, '  const _modelReq = guard();', '\n') + '\n' +
              cut(src, '  function applyModel(m, conn, retry) {', '\n  }\n');
  const fx = fakeFetch();                          // 每一趟 /api/harness/set_model
  const chip = el('span');
  const HG = { model: '旧模型', sid: 's1', vendor: '', connBySid: {}, ctxWinBy: {}, ctxBadMaxBy: {}, modelBySid: {} };
  const banners = [];
  const overs = [];                                  // 「放不下窗口 → 先压缩再切」弹了几次
  const apply = run(fns, {
    _HG: HG, guard, fetch: fx.fetch, esc: (s) => String(s),
    showBanner: (t) => banners.push(String(t)),
    _hgQ: () => chip, _hgOverWindow: (...a) => overs.push(a), _hgDrawCtxRing() {}, _hgCtxPoll() {}, refreshSessions() {},
    localStorage: { getItem: () => null, setItem() {} },
  }, 'return applyModel;');
  return { fx, HG, banners, overs, apply: (m) => apply(m, '', false), chip: () => chip.innerHTML, model: () => HG.model,
    paint: (t) => { chip.innerHTML = t; } };         // 切会话时别处把芯片改成本会话的模型
}
const switched = (model) => ({ ok: true, conn: 'c-' + model, model });

test('切模型：快速连切 A、B，A 的响应迟到——芯片和归属停在 B 上', async () => {
  const r = applyModelRig(readWeb('harness/chatctl.js'));
  r.apply('A'); r.apply('B');
  await r.fx.reply(1, switched('B'));
  assert.equal(r.chip(), 'B ▾');
  assert.equal(r.HG.connBySid.s1, 'c-B');
  assert.equal(r.HG.modelBySid.s1, 'B');
  await r.fx.reply(0, switched('A'));
  assert.equal(r.HG.connBySid.s1, 'c-B', 'A 那趟迟到：归属没被改回去');
  assert.equal(r.HG.modelBySid.s1, 'B');
  assert.equal(r.model(), 'B');
});

test('切模型：A 失败迟到——不回滚、不弹「切换模型失败」', async () => {
  const r = applyModelRig(readWeb('harness/chatctl.js'));
  r.apply('A'); r.apply('B');
  await r.fx.reply(1, switched('B'));
  await r.fx.fail(0, new Error('网络断了'));
  assert.equal(r.chip(), 'B ▾', 'A 那趟失败迟到：没有回滚');
  assert.equal(r.banners.length, 0, 'A 那趟失败迟到：没有弹提示');
});

test('切模型：B 失败——照常回滚到 A 并提示；被拒且放不下时走压缩', async () => {
  const r = applyModelRig(readWeb('harness/chatctl.js'));
  r.apply('A');
  await r.fx.reply(0, switched('A'));
  assert.equal(r.chip(), 'A ▾');
  r.apply('B');
  await r.fx.reply(1, { ok: false, err: '放不下目标窗口' });
  assert.equal(r.chip(), 'A ▾', '最新那次失败：回滚到切换前的');
  assert.equal(r.model(), 'A');
  assert.equal(r.banners.some((t) => t.includes('放不下目标窗口')), true, '最新那次失败：照常提示');
  r.apply('C');
  await r.fx.reply(2, { ok: false, over: true, err: '上下文放不下' });
  assert.equal(r.chip(), 'A ▾', '要先压缩：同样回滚');
  assert.equal(r.banners.some((t) => t.includes('切换模型失败')), false);
});

/** 等结果的这会儿切到了别的会话：眼前的芯片、模型、方案都成了乙会话的。 */
function switchedAway(r) {
  r.HG.sid = 's2'; r.HG.model = '乙会话的模型'; r.HG.vendor = '乙家的'; r.paint('乙会话的模型 ▾');
}

test('切模型：等结果的这会儿切到了别的会话、这次失败了——眼前会话的芯片与方案不动，只提示一声', async () => {
  const r = applyModelRig(readWeb('harness/chatctl.js'));
  r.apply('A');
  await tick();
  switchedAway(r);
  await r.fx.reply(0, { ok: false, err: '后端拒了' });
  assert.equal(r.chip(), '乙会话的模型 ▾', '眼前会话的芯片没被回滚成别的会话的模型');
  assert.equal(r.model(), '乙会话的模型');
  assert.equal(r.HG.vendor, '乙家的', '方案也没被改掉');
  assert.deepEqual(r.banners, ['后端拒了（那个会话仍用 旧模型）'], '结果照说，但说清是「那个会话」');
  assert.equal(r.overs.length, 0, '不弹「先压缩再切」——它会去压缩眼前这个会话');

  const net = applyModelRig(readWeb('harness/chatctl.js'));
  net.apply('A');
  await tick();
  switchedAway(net);
  await net.fx.fail(0, new Error('网络断了'));
  assert.equal(net.chip(), '乙会话的模型 ▾', '网络异常那一路同样不动');
  assert.equal(net.HG.vendor, '乙家的');
  assert.deepEqual(net.banners, ['切换模型失败（那个会话仍用 旧模型）']);
});

test('对照（变异）：切走了会话也回滚——眼前那个会话的芯片与方案被改成别的会话的', async () => {
  const src = readWeb('harness/chatctl.js');
  const THEN = "            if (_HG.sid !== msid) {\n" +
    "              showBanner((j.err || '切换模型失败') + '（那个会话仍用 ' + (prev || '默认') + '）', 3500, true);\n" +
    "              return;\n            }\n";
  const CATCH = "          if (_HG.sid !== msid) { showBanner('切换模型失败（那个会话仍用 ' + (prev || '默认') + '）', 3000, true); return; }\n";
  const r = applyModelRig(mutant(mutant(src, THEN, ''), CATCH, ''));
  r.apply('A');
  await tick();
  switchedAway(r);
  await r.fx.reply(0, { ok: false, err: '后端拒了' });
  assert.equal(r.chip(), '旧模型 ▾', '变异体：乙会话的芯片被改成了甲会话的旧模型');
  assert.equal(r.HG.vendor, '', '变异体：方案也被改掉了——乙会话下一条消息会按错的那家发');
  const o = applyModelRig(mutant(mutant(src, THEN, ''), CATCH, ''));
  o.apply('A');
  await tick();
  switchedAway(o);
  await o.fx.reply(0, { ok: false, over: true, err: '上下文放不下' });
  assert.equal(o.overs.length, 1, '变异体：弹了「先压缩再切」，确认下去压缩的是眼前这个会话');
});

// ---- 排队账本对账（harness/sessions.js）：回合终结时拉服务端真源校准渲染缓存 ----

function queueSyncRig(src) {
  const fns = cut(src, '  const _qSyncReq = guard();', '\n') + '\n' +
              cut(src, '  function _hgQueueSync() {', '\n  }\n');
  const fx = fakeFetch();
  let rendered = 0;
  const HG = { sid: 's1', queues: {} };
  const sync = run(fns, {
    _HG: HG, guard, fetch: fx.fetch, renderQueue: () => { rendered++; },
    _hgQueueKey: () => HG.sid,
  }, 'return _hgQueueSync;');
  return {
    fx, HG, rendered: () => rendered, sync,
    queue: () => (HG.queues[HG.sid] || []).map((x) => x.id).join(','),
  };
}

test('排队对账：连着两次，前一次迟到——队列是后一次对回来的，不重渲', async () => {
  const r = queueSyncRig(readWeb('harness/sessions.js'));
  r.HG.queues.s1 = [{ id: 'a', text: '甲' }];
  r.sync(); r.sync();
  await r.fx.reply(1, { ok: true, queue: [{ id: 'b', text: '乙' }] });
  assert.equal(r.queue(), 'b');
  assert.equal(r.rendered(), 1);
  await r.fx.reply(0, { ok: true, queue: [{ id: 'c', text: '丙' }] });
  assert.equal(r.queue(), 'b', '前一次迟到：队列没被改回去');
  assert.equal(r.rendered(), 1, '前一次迟到：没有再重渲');
});

test('排队对账：在途时切到别的会话，回来不动；前后一致不重渲', async () => {
  const r = queueSyncRig(readWeb('harness/sessions.js'));
  r.HG.queues.s1 = [{ id: 'a', text: '甲' }];
  r.sync();
  r.HG.sid = 's2';
  r.HG.queues.s2 = [];
  await r.fx.reply(0, { ok: true, queue: [{ id: 'b', text: '乙' }] });
  assert.equal(r.queue(), '', '切走之后回来：新会话的队列没被动');
  assert.equal(r.rendered(), 0);
  r.sync();
  r.HG.queues.s2 = [{ id: 'z', text: '子' }];
  await r.fx.reply(1, { ok: true, queue: [{ id: 'z', text: '子' }] });
  assert.equal(r.queue(), 'z');
  assert.equal(r.rendered(), 0, '前后一致：不重渲');
});

// ---- 子代理注册表取回（harness/registry.js）：同步在途时切会话、或者又同步了一次 ----

function regFetchRig(src) {
  const fns = cut(src, '  const _regSyncReq = guard();', '\n') + '\n' +
              cut(src, '  async function _regFetchAgents(sid) {', '\n  }\n');
  const fx = fakeFetch();
  const HG = { sid: 's1', tidMap: { t1: 'a1' } };
  const fetchAgents = run(fns, {
    _HG: HG, guard, fetch: fx.fetch, renderSideStatus() {},
  }, 'return _regFetchAgents;');
  return { fx, HG, fetch: (sid) => fetchAgents(sid || HG.sid) };
}

test('注册表取回：连着两次，前一次迟到——前一次的不要了，后一次的照常给', async () => {
  const r = regFetchRig(readWeb('harness/registry.js'));
  const slow = r.fetch();
  const fast = r.fetch();
  const payload = (tag) => ({ ok: true, tidMap: { [tag]: tag }, agents: {} });
  const newer = await r.fx.reply(1, payload('新')).then(() => fast);
  assert.equal(newer.tidMap.新, '新');
  const older = await r.fx.reply(0, payload('旧')).then(() => slow);
  assert.equal(older, null, '前一次迟到：不给旧注册表');
});

test('注册表取回：在途时切到别的会话、后端回失败、请求异常——都返回空', async () => {
  const r = regFetchRig(readWeb('harness/registry.js'));
  const p = r.fetch();
  r.HG.sid = 's2';
  assert.equal(await r.fx.reply(0, { ok: true, tidMap: {}, agents: {} }).then(() => p), null, '切走了：不要了');
  const q = r.fetch('s2');
  assert.equal(await r.fx.reply(1, { ok: false }).then(() => q), null, '后端回失败');
  const w = r.fetch('s2');
  assert.equal(await r.fx.fail(2, new Error('网络断了')).then(() => w), null, '请求异常');
  const ok = r.fetch('s2');
  assert.equal(await r.fx.reply(3, { ok: true, tidMap: { t: 'a' }, agents: {} }).then(() => ok) !== null, true);
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须红 ----

const MODEL_THEN = "          if (!_modelReq.live(mine)) return;     // 之后又切过：这次的结果作废\n          if (!j.ok) {";
const MODEL_CATCH = "        .catch(() => {\n          if (!_modelReq.live(mine)) return;";
const QUEUE_STALE = "        if (!j.ok || !_qSyncReq.live(mine) || _HG.sid !== sid) return;";
const REG_STALE = "      return (!j || !j.ok || _HG.sid !== sid || !_regSyncReq.live(mine)) ? null : j;";

test('对照（变异）：切模型不认过期——A 的响应迟到把芯片和归属改回 A；A 失败迟到把 B 回滚', async () => {
  const src = readWeb('harness/chatctl.js');
  const a = applyModelRig(mutant(mutant(src, MODEL_THEN, '          if (!j.ok) {'), MODEL_CATCH, '        .catch(() => {'));
  a.apply('A'); a.apply('B');
  await a.fx.reply(1, switched('B'));
  await a.fx.reply(0, switched('A'));
  assert.equal(a.HG.connBySid.s1, 'c-A', '变异体：A 那趟迟到把归属改回了 A');
  assert.equal(a.HG.modelBySid.s1, 'A', '变异体：记忆里的归属也被改回了 A');

  const b = applyModelRig(mutant(mutant(src, MODEL_THEN, '          if (!j.ok) {'), MODEL_CATCH, '        .catch(() => {'));
  b.apply('A'); b.apply('B');
  await b.fx.reply(1, switched('B'));
  await b.fx.fail(0, new Error('网络断了'));
  assert.equal(b.chip(), '旧模型 ▾', '变异体：A 那趟失败迟到把芯片回滚到了 A 切换之前的值');
  assert.equal(b.model(), '旧模型', '变异体：界面显示的模型和会话实际在用的对不上了');
  assert.equal(b.banners.some((t) => t === '切换模型失败'), true, '变异体：还弹了失败提示');
});

test('对照（变异）：排队对账不认过期——前一次迟到把队列改回去、多重渲一次', async () => {
  const r = queueSyncRig(mutant(readWeb('harness/sessions.js'), QUEUE_STALE, '        if (!j.ok || _HG.sid !== sid) return;'));
  r.HG.queues.s1 = [{ id: 'a', text: '甲' }];
  r.sync(); r.sync();
  await r.fx.reply(1, { ok: true, queue: [{ id: 'b', text: '乙' }] });
  await r.fx.reply(0, { ok: true, queue: [{ id: 'c', text: '丙' }] });
  assert.equal(r.queue(), 'c', '变异体：前一次迟到把队列改回了它的结果');
  assert.equal(r.rendered(), 2, '变异体：多重渲了一次');
});

test('对照（变异）：注册表取回不认过期——前一次迟到把旧注册表交了出去', async () => {
  const r = regFetchRig(mutant(readWeb('harness/registry.js'), REG_STALE,
    '      return (!j || !j.ok || _HG.sid !== sid) ? null : j;'));
  const slow = r.fetch();
  const fast = r.fetch();
  const payload = (tag) => ({ ok: true, tidMap: { [tag]: tag }, agents: {} });
  await r.fx.reply(1, payload('新')).then(() => fast);
  const older = await r.fx.reply(0, payload('旧')).then(() => slow);
  assert.equal(older && older.tidMap.旧, '旧', '变异体：被取代的那一次把旧注册表交了出去');
});

// ---- 团队面板轮询（harness/teampanel.js）：拉取在途时面板被清掉又重建、或者切了会话 ----

function teamPollRig(src) {
  const fns = cut(src, 'function _stopPoll() {', '\n}\n') + '\n' + cut(src, 'async function _poll() {', '\n}\n');
  const fx = fakeFetch();                          // 每一次拉取，由测试决定谁先回来
  const T = { root: 'r1', sc: {}, data: null, errAt: 0, errText: '', inflight: false, autoOff: {} };
  T.pollReq = guard();
  const HG = { sid: 's1' };
  let rendered = 0, painted = 0;
  const api = run(fns, {
    _T: T, _HG: HG, fetch: fx.fetch, POLL_TIMEOUT_MS: 5000, AbortSignal, _SUB_TEAM: 'team',
    _render: () => { rendered++; }, teamPaint: () => { painted++; },
    _paneShown: () => false, _sub: { active: '', resetting: false }, _subPaneEl: null,
    _teamStopDrag() {}, clearInterval() {}, setTimeout: (fn) => { fn(); return 0; },
  }, 'return { poll: () => _poll(), stop: () => _stopPoll() };');
  return { fx, T, HG, rendered: () => rendered, painted: () => painted, poll: () => api.poll(), stop: () => api.stop() };
}

test('团队面板：拉取在途时面板被清掉又重建——旧面板那一次回来不碰新面板的状态', async () => {
  const r = teamPollRig(readWeb('harness/teampanel.js'));
  r.poll();                                        // 旧面板的一次拉取（在途）
  r.stop();                                        // 面板被清掉
  r.T.sc = {};                                     // 新面板
  r.poll();                                        // 新面板的一次拉取（在途）
  assert.equal(r.fx.queue.length, 2);
  await r.fx.reply(0, { ok: true, tag: '旧面板的数据' });
  assert.equal(r.T.inflight, true, '旧面板那一次回来：没有把新面板的「在途」标记清掉');
  assert.equal(r.T.data, null, '旧面板那一次回来：没有往新面板落旧数据');
  assert.equal(r.rendered(), 0);
  r.poll();                                        // 新面板那一次还在途：不叠发
  assert.equal(r.fx.queue.length, 2, '「在途」标记没被清：不叠发');
  await r.fx.reply(1, { ok: true, tag: '新面板的数据' });
  assert.equal(r.T.data.tag, '新面板的数据');
  assert.equal(r.T.inflight, false);
  assert.equal(r.rendered(), 1);
});

test('团队面板：清场后面板重建了、新面板还没来得及拉——旧面板那一次先回来也不落', async () => {
  const r = teamPollRig(readWeb('harness/teampanel.js'));
  r.poll();                                        // 旧面板的一次拉取（在途）
  r.stop();                                        // 清场
  r.T.sc = {};                                     // 面板重建了，新面板还没来得及拉
  await r.fx.reply(0, { ok: true, tag: '旧面板的数据' });
  assert.equal(r.T.data, null, '清场时已作废：旧面板的数据不落到新面板上');
  assert.equal(r.rendered(), 0);
});

test('团队面板：等待期间切到别的会话——这份数据不落；没切走时照常落并重画', async () => {
  const r = teamPollRig(readWeb('harness/teampanel.js'));
  r.poll();
  r.HG.sid = 's2';
  await r.fx.reply(0, { ok: true, tag: '上一个会话的' });
  assert.equal(r.T.data, null, '切走了：不落');
  assert.equal(r.rendered(), 0);
  assert.equal(r.T.inflight, false);
  r.poll();
  await r.fx.fail(1, new Error('网络断了'));
  assert.equal(r.T.data, null);
  assert.notEqual(r.T.errAt, 0, '失败：记下出错时刻');
  assert.equal(r.rendered(), 1, '失败：照常重画（画的是错误态）');
  r.poll();
  await r.fx.reply(2, { ok: true, tag: '新的' });
  assert.equal(r.T.data.tag, '新的');
  assert.equal(r.T.errAt, 0);
});

const TEAM_STALE = '  if (!_T.pollReq.live(my)) return;';
const TEAM_REVOKE = '  _T.pollReq.revoke();';

test('对照（变异）：团队面板不认「面板被重建过」——旧面板那一次回来清掉新面板的在途标记、落下旧数据', async () => {
  const r = teamPollRig(mutant(readWeb('harness/teampanel.js'), TEAM_STALE, ''));
  r.poll();
  r.stop();
  r.T.sc = {};
  r.poll();
  await r.fx.reply(0, { ok: true, tag: '旧面板的数据' });
  assert.equal(r.T.inflight, false, '变异体：新面板那一次还在途，标记却被清了');
  assert.equal(r.T.data && r.T.data.tag, '旧面板的数据', '变异体：旧数据落到了新面板上');
  r.poll();
  assert.equal(r.fx.queue.length, 3, '变异体：标记被清，又叠发了一次');
  await r.fx.fail(2, new Error('收尾'));
  await r.fx.fail(1, new Error('收尾'));
});

test('对照（变异）：清场时不去作废在途的那一次——新面板还没来得及拉，旧面板那一次先回来就把旧数据落上去', async () => {
  const r = teamPollRig(mutant(readWeb('harness/teampanel.js'), TEAM_REVOKE, ''));
  r.poll();                                        // 旧面板的一次拉取（在途）
  r.stop();                                        // 清场
  r.T.sc = {};                                     // 面板重建了，新面板还没来得及拉
  await r.fx.reply(0, { ok: true, tag: '旧面板的数据' });
  assert.equal(r.T.data && r.T.data.tag, '旧面板的数据', '变异体：清场没作废，旧数据落到了新面板上');
});

// ---- 只读视图（harness/readonly.js）：抽屉里连着点会话、退出只读再进来 ----

function readonlyRig(src) {
  const fns = 'let _ro = null;\n' +
              cut(src, 'function RO_view(sid) {', '\n}\n') + '\n' +
              cut(src, 'function RO_drawerRender() {', '\n}\n') + '\n' +
              cut(src, 'function RO_exit(force) {', '\n}\n');
  const fx = fakeFetch();                          // 每一趟转写 / 会话列表，由测试决定谁先回来
  const HG = { readonly: null, sid: 's0' };
  let rendered = 0;
  const flow = el('div'), drawerList = el('div');
  const api = run(fns, {
    _HG: HG, guard, fetch: fx.fetch, esc: (s) => String(s), ICO16: { book: '' }, _flow: flow, _drawerList: drawerList,
    set__hgFlow() {}, _hgSseResetLocal() {}, phResume() {}, grpFinalize() {}, _hgRailSync() {}, _subDirOpen() {},
    _histRender: () => { rendered++; },
    document: { querySelector: () => null, createElement: () => el('span'), createTextNode: (t) => ({ t }) },
  }, 'return { view: RO_view, drawer: RO_drawerRender, exit: () => RO_exit(true),\n' +
     '  enter: (sid) => { _ro = { sid, anchorSid: sid, viewReq: guard(), drawerReq: guard(),\n' +
     '    flow: _flow, drawerList: _drawerList, root: { querySelector: () => null, remove() {} }, rail: null };\n' +
     '    _HG.readonly = sid; }, ro: () => _ro };');
  return {
    fx, HG, api, rendered: () => rendered, flow, drawerList,
    enter: (sid) => api.enter(sid),
  };
}

const READONLY = 'harness/readonly.js';
const transcript = (tag, n) => ({ ok: true, lines: Array.from({ length: n }, (_, i) => ({ tag, i })) });

test('只读视图：抽屉里连着点两个会话，前一个的转写迟到——停在后者上', async () => {
  const r = readonlyRig(readWeb(READONLY));
  r.enter('s1');
  r.api.view('s2'); r.HG.readonly = 's2'; r.api.ro().sid = 's2';
  r.api.view('s3'); r.HG.readonly = 's3'; r.api.ro().sid = 's3';
  await r.fx.reply(1, transcript('第三个会话', 3));
  assert.equal(r.rendered(), 1);
  await r.fx.reply(0, transcript('第二个会话', 2));
  assert.equal(r.rendered(), 1, '前一个迟到：没有重渲');
});

test('只读视图：同一个会话连着取两次，前一次迟到不重渲', async () => {
  const r = readonlyRig(readWeb(READONLY));
  r.enter('s2');
  r.api.view('s2');
  r.api.view('s2');
  await r.fx.reply(1, transcript('后一次', 3));
  assert.equal(r.rendered(), 1);
  await r.fx.reply(0, transcript('前一次', 9));
  assert.equal(r.rendered(), 1, '前一次迟到：没有重渲');
});

test('只读视图：抽屉列表在途时又切了查看的会话——抽屉照样渲染出来（两件事各用各的凭据）', async () => {
  const r = readonlyRig(readWeb(READONLY));
  r.enter('s1');
  r.api.drawer();
  r.api.view('s2'); r.HG.readonly = 's2'; r.api.ro().sid = 's2';
  await r.fx.reply(0, { ok: true, sessions: [{ sid: 's2', title: '第二个' }] });
  assert.ok(r.drawerList.innerHTML.includes('第二个'), '抽屉没有被查看那一路顶掉');
});

test('只读视图：退出只读再进来——退出前在途的那几趟回来，不渲染进新的视图和抽屉', async () => {
  const r = readonlyRig(readWeb(READONLY));
  r.enter('s1');
  r.api.view('s2');
  r.api.drawer();
  r.api.exit();
  r.enter('s9');
  r.api.view('s9');
  await r.fx.reply(0, transcript('上一轮只读的', 5));
  await r.fx.reply(1, { ok: true, sessions: [{ sid: 'x', title: '上一轮的抽屉' }] });
  assert.equal(r.rendered(), 0, '上一轮只读的在途转写：没有渲染进新视图');
  assert.equal(r.drawerList.innerHTML, '', '上一轮只读的在途抽屉：没有渲染进新抽屉');
  await r.fx.reply(2, transcript('这一轮的', 1));
  assert.equal(r.rendered(), 1);
});

test('只读视图：退出只读、没有再进去——在途的那趟回来不渲染', async () => {
  const r = readonlyRig(readWeb(READONLY));
  r.enter('s1');
  r.api.view('s2');
  r.api.exit();
  await r.fx.reply(0, transcript('退出了才回来', 5));
  assert.equal(r.rendered(), 0);
});

const RO_VIEW = "      if (!j || !j.ok || _HG.readonly !== sid || !_ro || _ro.sid !== sid || !req.live(mine)) return;";
const RO_EXIT = '  _ro.viewReq.kill();\n  _ro.drawerReq.kill();\n';

test('对照（变异）：只读视图不认过期——同一个会话前一次取的迟到也重渲；退出只读时不去作废，上一轮的在途抽屉渲染进新抽屉', async () => {
  const src = readWeb(READONLY);
  const a = readonlyRig(mutant(src, RO_VIEW,
    '      if (!j || !j.ok || _HG.readonly !== sid || !_ro || _ro.sid !== sid) return;'));
  a.enter('s2');
  a.api.view('s2');
  a.api.view('s2');
  await a.fx.reply(1, transcript('后一次', 3));
  assert.equal(a.rendered(), 1);
  await a.fx.reply(0, transcript('前一次', 9));
  assert.equal(a.rendered(), 2, '变异体：前一次迟到又重渲了一遍');

  const b = readonlyRig(mutant(src, RO_EXIT, ''));
  b.enter('s1');
  b.api.view('s2');
  b.api.drawer();
  b.api.exit();
  b.enter('s9');
  await b.fx.reply(1, { ok: true, sessions: [{ sid: 'x', title: '上一轮的抽屉' }] });
  assert.ok(b.drawerList.innerHTML.includes('上一轮的抽屉'), '变异体：上一轮只读的在途抽屉渲染进了新抽屉');
  await b.fx.fail(0, new Error('收尾'));
});
