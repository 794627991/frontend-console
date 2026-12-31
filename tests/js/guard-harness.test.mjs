// 代次凭据（core/guard.js）的迁移——会话页这一域：原先自己记号、各写各的地方换成公共件。
//
// 从真实源码里切出那一段（模块级的声明 + 那个函数），配上可控的假请求与假的界面元素真跑。
// 钉的是「乱序回来」：后发先到时界面是后发那趟的结果；先发那趟迟到不覆盖（成功、失败都要认）；
// 在途时切到别的会话，回来不动；最新那趟失败照常处理。断言只用可观察的行为。
// 每处带变异对照（把过期判定拆掉，断言必须红）。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');

// ---- 切模型（harness/chatctl.js）：快速连切 A、B，两次请求的响应可能乱序 ----

function applyModelRig(src) {
  const fns = cut(src, '  const _modelReq = guard();', '\n') + '\n' +
              cut(src, '  function applyModel(m, conn, retry) {', '\n  }\n');
  const fx = fakeFetch();                          // 每一趟 /api/harness/set_model
  const HG = { model: '旧模型', sid: 's1', vendor: '', connBySid: {}, ctxWinBy: {}, ctxBadMaxBy: {}, modelBySid: {} };
  const banners = [];
  const overs = [];                                  // 「放不下窗口 → 先压缩再切」弹了几次
  const apply = run(fns, {
    _HG: HG, guard, fetch: fx.fetch,
    showBanner: (t) => banners.push(String(t)),
    _hgOverWindow: (...a) => overs.push(a), _hgDrawCtxRing() {}, _hgCtxPoll() {}, refreshSessions() {},
    localStorage: { getItem: () => null, setItem() {} },
  }, 'return applyModel;');
  // 模型 chip 看着 _HG.model 画（composer/foot.jsx）：界面上显示的与会话用的是同一个值
  return { fx, HG, banners, overs, apply: (m) => apply(m, '', false), model: () => HG.model };
}
const switched = (model) => ({ ok: true, conn: 'c-' + model, model });

test('切模型：快速连切 A、B，A 的响应迟到——模型和归属停在 B 上', async () => {
  const r = applyModelRig(readWeb('harness/chatctl.js'));
  r.apply('A'); r.apply('B');
  await r.fx.reply(1, switched('B'));
  assert.equal(r.model(), 'B');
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
  assert.equal(r.model(), 'B', 'A 那趟失败迟到：没有回滚');
  assert.equal(r.banners.length, 0, 'A 那趟失败迟到：没有弹提示');
});

test('切模型：B 失败——照常回滚到 A 并提示；被拒且放不下时走压缩', async () => {
  const r = applyModelRig(readWeb('harness/chatctl.js'));
  r.apply('A');
  await r.fx.reply(0, switched('A'));
  assert.equal(r.model(), 'A');
  r.apply('B');
  await r.fx.reply(1, { ok: false, err: '放不下目标窗口' });
  assert.equal(r.model(), 'A');
  assert.equal(r.banners.some((t) => t.includes('放不下目标窗口')), true, '最新那次失败：照常提示');
  r.apply('C');
  await r.fx.reply(2, { ok: false, over: true, err: '上下文放不下' });
  assert.equal(r.model(), 'A', '要先压缩：同样回滚');
  assert.equal(r.banners.some((t) => t.includes('切换模型失败')), false);
});

/** 等结果的这会儿切到了别的会话：眼前的模型、方案都成了乙会话的。 */
function switchedAway(r) {
  r.HG.sid = 's2'; r.HG.model = '乙会话的模型'; r.HG.vendor = '乙家的';
}

test('切模型：等结果的这会儿切到了别的会话、这次失败了——眼前会话的模型与方案不动，只提示一声', async () => {
  const r = applyModelRig(readWeb('harness/chatctl.js'));
  r.apply('A');
  await tick();
  switchedAway(r);
  await r.fx.reply(0, { ok: false, err: '后端拒了' });
  assert.equal(r.model(), '乙会话的模型', '眼前会话的模型没被回滚成别的会话的');
  assert.equal(r.HG.vendor, '乙家的', '方案也没被改掉');
  assert.deepEqual(r.banners, ['后端拒了（那个会话仍用 旧模型）'], '结果照说，但说清是「那个会话」');
  assert.equal(r.overs.length, 0, '不弹「先压缩再切」——它会去压缩眼前这个会话');

  const net = applyModelRig(readWeb('harness/chatctl.js'));
  net.apply('A');
  await tick();
  switchedAway(net);
  await net.fx.fail(0, new Error('网络断了'));
  assert.equal(net.model(), '乙会话的模型', '网络异常那一路同样不动');
  assert.equal(net.HG.vendor, '乙家的');
  assert.deepEqual(net.banners, ['切换模型失败（那个会话仍用 旧模型）']);
});

test('对照（变异）：切走了会话也回滚——眼前那个会话的模型与方案被改成别的会话的', async () => {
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
  assert.equal(r.model(), '旧模型', '变异体：乙会话的模型被改成了甲会话的旧模型');
  assert.equal(r.HG.vendor, '', '变异体：方案也被改掉了——乙会话下一条消息会按错的那家发');
  const o = applyModelRig(mutant(mutant(src, THEN, ''), CATCH, ''));
  o.apply('A');
  await tick();
  switchedAway(o);
  await o.fx.reply(0, { ok: false, over: true, err: '上下文放不下' });
  assert.equal(o.overs.length, 1, '变异体：弹了「先压缩再切」，确认下去压缩的是眼前这个会话');
});

test('切模型：没能当场生效（后端回 note）——照它提示；没有 note 就不多说', async () => {
  const r = applyModelRig(readWeb('harness/chatctl.js'));
  r.apply('B');
  await r.fx.reply(0, { ok: true, conn: 'c-B', model: 'B', note: '模型已记下，但会话进程没能按新配置拉起来' });
  assert.equal(r.model(), 'B', '后端已记下，芯片按记下的显示');
  assert.ok(r.banners.includes('模型已记下，但会话进程没能按新配置拉起来'), 'note 原样提示');
  const plain = applyModelRig(readWeb('harness/chatctl.js'));
  plain.apply('B');
  await plain.fx.reply(0, switched('B'));
  assert.equal(plain.banners.length, 0);
  const muted = applyModelRig(mutant(readWeb('harness/chatctl.js'),
    "            if (j.note) showBanner(j.note, 6000, true);\n", ''));
  muted.apply('B');
  await muted.fx.reply(0, { ok: true, conn: 'c-B', model: 'B', note: '没能拉起来' });
  assert.equal(muted.banners.length, 0, '变异体：没能生效的原因被吞了');
});

// ---- 排队账本对账（harness/sessions.js）：回合终结时拉服务端真源校准渲染缓存 ----

function queueSyncRig(src) {
  const fns = cut(src, '  const _qSyncReq = guard();', '\n') + '\n' +
              cut(src, '  function setQueue(key, list) {', '\n  }\n') + '\n' +   // 对账只经它换引用：画排队的组件靠引用认变化
              cut(src, '  function queueOf(key) {', '}\n') + '\n' +             // 对账读旧账本只经读口
              cut(src, '  function _hgQueueSync() {', '\n  }\n');
  const fx = fakeFetch();
  // 排队由组件按引用画（订阅界面状态仓库里的那一桶）：「重画」就是「写入口把桶换了一份」，数写入口写了几次
  let bucket = {}, writes = 0;
  const HG = { sid: 's1' };
  Object.defineProperty(HG, 'queues', { get: () => bucket, set(v) { writes++; bucket = v; } });
  const sync = run(fns, {
    _HG: HG, guard, fetch: fx.fetch,
    _hgQueueKey: () => HG.sid,
  }, 'return _hgQueueSync;');
  return {
    fx, HG, rendered: () => writes, sync,
    queue: () => (HG.queues[HG.sid] || []).map((x) => x.id).join(','),
  };
}

test('排队对账：连着两次，前一次迟到——队列是后一次对回来的，不换桶', async () => {
  const r = queueSyncRig(readWeb('harness/sessions.js'));
  r.HG.queues.s1 = [{ id: 'a', text: '甲' }];
  const before = r.HG.queues;
  r.sync(); r.sync();
  await r.fx.reply(1, { ok: true, queue: [{ id: 'b', text: '乙' }] });
  assert.equal(r.queue(), 'b');
  assert.equal(r.rendered(), 1);
  assert.notEqual(r.HG.queues, before, '对上了不一样的：排队的桶换了一份（引用变了，画它的组件才知道）');
  const after = r.HG.queues;
  await r.fx.reply(0, { ok: true, queue: [{ id: 'c', text: '丙' }] });
  assert.equal(r.queue(), 'b', '前一次迟到：队列没被改回去');
  assert.equal(r.rendered(), 1, '前一次迟到：没有再换桶');
  assert.equal(r.HG.queues, after, '前一次迟到：桶也没被换');
});

test('排队对账：在途时切到别的会话，回来不动；前后一致桶不换', async () => {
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
  const same = r.HG.queues;
  await r.fx.reply(1, { ok: true, queue: [{ id: 'z', text: '子' }] });
  assert.equal(r.queue(), 'z');
  assert.equal(r.rendered(), 0, '前后一致：不换桶');
  assert.equal(r.HG.queues, same, '前后一致：桶不换');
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

test('注册表条目落成本地档案：后端「此刻停得了」的清单里有它的才带停止凭据（canStop）；没清单、已结束的、没有代理号的一律不带', () => {
  const src = readWeb('harness/registry.js');
  const body = cut(src, '  function _regInterruptedStale(e, sAt, lvRound) {', '\n  }\n') + '\n'
    + cut(src, '  function _hgRegToLocal(e, sid, sAt, lvRound, stops) {', '\n  }\n') + '\n'
    + cut(src, '  function _stopsHas(stops, kind, id) {', '\n  }\n');
  const deps = { _HG: { sid: 's1' }, _REG_STALE_MS: 60000, Date };
  const toLocal = run(body, deps, 'return _hgRegToLocal;');
  const e = { agentId: 'a1', status: 'running', desc: 'x' };
  const stops = { subagent: ['a1'], bash: ['t9'] };
  assert.equal(toLocal(e, 's1', 0, 0, stops).canStop, true, '清单里有它：带');
  assert.equal(toLocal(e, 's1', 0, 0, null).canStop, false, '没清单：不带');
  assert.equal(toLocal(Object.assign({}, e, { status: 'done' }), 's1', 0, 0, stops).canStop, false, '已结束的即使清单里有也不带');
  assert.equal(toLocal(Object.assign({}, e, { agentId: '' }), 's1', 0, 0, stops).canStop, false, '没有代理号的条目不带');
  // 对照：不看清单一律带——停不了的行也画了停止键
  const line = "canStop: !_done && _stopsHas(stops, 'subagent', e.agentId),";
  assert.ok(body.includes(line), '对照自己有效：这一行在');
  const bad = run(body.replace(line, 'canStop: !_done,'), deps, 'return _hgRegToLocal;');
  assert.equal(bad(e, 's1', 0, 0, null).canStop, true, '变异体：没清单也带了');
});

// ---- 对照（变异）：把过期判定拆掉，对应的断言必须红 ----

const MODEL_THEN = "          if (!_modelReq.live(mine)) return;     // 之后又切过：这次的结果作废\n          if (!j.ok) {";
const MODEL_CATCH = "        .catch(() => {\n          if (!_modelReq.live(mine)) return;";
const QUEUE_STALE = "        if (!j.ok || !_qSyncReq.live(mine) || _HG.sid !== sid) return;";
const REG_STALE = "      return (!j || !j.ok || _HG.sid !== sid || !_regSyncReq.live(mine)) ? null : j;";

test('对照（变异）：切模型不认过期——A 的响应迟到把模型和归属改回 A；A 失败迟到把 B 回滚', async () => {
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
  assert.equal(b.model(), '旧模型', '变异体：A 那趟失败迟到把会话在用的模型回滚到了 A 切换之前的值');
  assert.equal(b.banners.some((t) => t === '切换模型失败'), true, '变异体：还弹了失败提示');
});

test('对照（变异）：排队对账不认过期——前一次迟到把队列改回去、多换一次桶', async () => {
  const r = queueSyncRig(mutant(readWeb('harness/sessions.js'), QUEUE_STALE, '        if (!j.ok || _HG.sid !== sid) return;'));
  r.HG.queues.s1 = [{ id: 'a', text: '甲' }];
  r.sync(); r.sync();
  await r.fx.reply(1, { ok: true, queue: [{ id: 'b', text: '乙' }] });
  await r.fx.reply(0, { ok: true, queue: [{ id: 'c', text: '丙' }] });
  assert.equal(r.queue(), 'c', '变异体：前一次迟到把队列改回了它的结果');
  assert.equal(r.rendered(), 2, '变异体：多换了一次桶');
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
