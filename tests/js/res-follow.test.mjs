// 安装任务的「跟随」轮询器（resources.js 的 <res-follow> 段）与两个自动安装的串行
// （<res-auto> 段）
//
// 做法同 res-pick-rules.test.mjs：从**真实的**源码里按标记切出纯逻辑段，放进 vm
// 上下文真的执行；fetch、定时器、通知都换成受控的替身。只依赖 Node 内置模块。
//
// 为什么测这个（2026-11-30 用户报）：安装中关掉设置页再打开，进度和日志都没了。
// 任务在后端后台跑，没停；是页面重建后没有人把正在跑的任务接回来。现在设置页
// 每次重建都调 _resFollow 接回当前那一个任务——接得对不对，靠这组用例钉住。
//
// 2026-12-01 评审：两个自动安装各发各的、后到的被 409 拒绝，改成串行；同日对抗审
// 又补了端到端用例（真实的 autoInstall → _resRun → _resFollow → _resTaskEnded →
// 文档工具整条链跑一遍，不再只用替身测分派），以及「有界面跟随后不重复弹通知」
// 「轮询失败不说成任务失败」「设了标记后出岔子要撤回」。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = fs.readFileSync(path.join(ROOT, 'web/js/res/resources.js'), 'utf8');
const between = (from, to, name) => {
  const i = src.indexOf(from), j = src.indexOf(to, i + 1);
  assert.ok(i >= 0 && j > i, '源码里找不到标记段 ' + name);
  return src.slice(i, j);
};
// 三段真实代码：任务收尾与跟随轮询器、发起安装、两个自动安装（串行）
const SEGMENT = between('// <res-follow>', '// </res-follow>', '<res-follow>');
const SEG_RUN = between('  function _resRun(opts) {', '  // ---- 启动钩子 ----', '_resRun');
const SEG_AUTO = between('// <res-auto>', '// </res-auto>', '<res-auto>');

const flush = () => new Promise((r) => setImmediate(r));
async function settle(n = 6) { for (let i = 0; i < n; i++) await flush(); }

function mk() {
  const timers = new Map();
  let nextId = 1;
  const ctx = {
    _resPollTimer: null, _resPollStop: null, _resDocBusy: false, _resAutoCore: null,
    setInterval: (fn) => { const id = nextId++; timers.set(id, fn); return id; },
    clearInterval: (id) => timers.delete(id),
    console, window: { console },
    document: { getElementById: () => null },
    notes: [], dismissed: [], queue: [], errors: [], painted: 0, autoDoc: 0,
    sessionStorage: {
      getItem: (k) => (ctx.store[k] === undefined ? null : ctx.store[k]),
      setItem: (k, v) => { ctx.store[k] = v; },
      removeItem: (k) => { delete ctx.store[k]; },
    },
    store: {},
    resRefresh: () => Promise.resolve({ doc_auto: true, items: [], ignored: [] }),
    resPaint: () => { ctx.painted += 1; },
    // 与 util.js 的 notifyPop 同款：返回通知元素，可被 _notifyDismiss 关掉
    notifyPop: (msg) => { const el = { msg }; ctx.notes.push(msg); return el; },
    _notifyDismiss: (el) => { ctx.dismissed.push(el.msg); },
    _resFetch: () => new Promise((resolve, reject) => ctx.queue.push({ resolve, reject })),
    _safe: (fn, arg) => { try { fn(arg); } catch (e) { ctx.errors.push(e); } },
  };
  vm.runInNewContext(SEGMENT + SEG_RUN + SEG_AUTO
                     + '\nthis.follow = _resFollow; this.run = _resRun; this.chain = _resAutoChain;'
                     + '\nthis.realCore = autoInstall; this.realDoc = autoInstallDoc;', ctx);
  // 默认把两个自动安装换成替身：跟随轮询器的用例只关心「结束后接着看文档工具」
  ctx.autoInstall = () => Promise.resolve('none');
  ctx.autoInstallDoc = () => { ctx.autoDoc += 1; return Promise.resolve('none'); };
  ctx.tick = () => { for (const fn of [...timers.values()]) fn(); };
  ctx.live = () => timers.size;
  return ctx;
}

const say = (seq, msg) => ({ seq, msg });
async function reply(ctx, body) { ctx.queue.shift().resolve(body); await flush(); }
async function fail(ctx, e) { ctx.queue.shift().reject(e); await flush(); }
async function replyAll(ctx, bodies) { for (const b of bodies) await reply(ctx, b); await settle(); }
const run = (log, extra) => Object.assign({ running: true, done: false, log: log || [] }, extra);
const end = (log, extra) => Object.assign(
  { running: false, done: true, ok_done: false, err: '', cancelled: false, log: log || [] }, extra);
const NET_OK = { ok: true, net: { pip: { ok: true }, npm: { ok: true }, node: { ok: true } } };
const ST = (items) => ({ doc_auto: true, ignored: [], items });

// ---- 跟随轮询器 ----

test('接上进行中的任务：已有的日志从头投递，跟随到结束，结束收尾走一次', async () => {
  const c = mk(), logs = [], ticks = [], dones = [];
  c._resDocBusy = true;                                   // 自动准备进行中，红条正显示「正在准备」
  c.follow({ onLog: (m) => logs.push(m), onTick: (s) => ticks.push(s.phase),
             onDone: (r) => dones.push(r) });
  assert.equal(c.live(), 1);
  c.tick();
  await reply(c, run([say(1, '下载 a'), say(2, '校验 b')], { phase: '安装 Pandoc' }));
  assert.deepEqual(logs, ['下载 a', '校验 b']);          // 关页面期间攒下的日志，一次接上
  assert.deepEqual(ticks, ['安装 Pandoc']);
  assert.equal(c.live(), 1, '任务没结束，继续跟随');
  c.tick();
  await reply(c, run([say(1, '下载 a'), say(2, '校验 b'), say(3, '落位 c')]));
  assert.deepEqual(logs, ['下载 a', '校验 b', '落位 c']); // 旧的不重放，只追加新的
  assert.deepEqual(dones, []);
  c.tick();
  await reply(c, end(null, { ok_done: true }));
  assert.equal(dones.length, 1, '结束回调只走一次');
  assert.equal(dones[0].ok, true);
  assert.equal(dones[0].lost, undefined, '正常结束不是「连接中断」');
  assert.equal(c.live(), 0, '结束后轮询器停掉');
  assert.equal(c._resDocBusy, false, '红条的「正在准备」复位了');
  assert.deepEqual(c.notes, [], '有界面在跟随：通知由它的 onDone 弹，这里不再弹一条');
  assert.equal(c.autoDoc, 1, '结束后接着看文档工具还缺不缺');
  assert.deepEqual(c.errors, []);
});

test('接管：旧轮询被停掉，它迟到的回应不再触发任何回调', async () => {
  // 设置页重开 = 新的跟随者接管。旧界面那个轮询里「已经在路上」的那次请求晚到了，
  // 不能让它去结束任务（横幅弹两次、旧界面被写）——a328 那个窄窗口的同类问题
  const c = mk();
  const aDone = [], bLogs = [], bDone = [];
  c.follow({ onDone: (r) => aDone.push(r) });
  c.tick();                                               // A 的请求在路上
  assert.equal(c.queue.length, 1);
  c.follow({ onLog: (m) => bLogs.push(m), onDone: (r) => bDone.push(r) });   // B 接管
  assert.equal(c.live(), 1, '同时只有一个轮询器');
  c.tick();
  assert.equal(c.queue.length, 2);
  await reply(c, end(null, { ok_done: true }));           // 先到的是 A 那次迟到的回应
  assert.deepEqual(aDone, [], 'A 已被接管：它的回调不再触发');
  assert.equal(bDone.length, 0, 'B 没被牵连，任务在 B 这儿还没结束');
  assert.equal(c.live(), 1);
  await reply(c, run([say(1, 'x')], { phase: '安装 Poppler' }));
  assert.deepEqual(bLogs, ['x']);
  c.tick();
  await reply(c, end([say(1, 'x')], { ok_done: true }));
  assert.equal(bDone.length, 1);
  assert.equal(c.live(), 0);
});

test('后端裁掉了日志头部（最多留 400 条）：只投递新增的，不重放', async () => {
  const c = mk(), logs = [];
  c.follow({ onLog: (m) => logs.push(m) });
  c.tick();
  await reply(c, run([say(1, 'a'), say(2, 'b'), say(3, 'c')]));
  c.tick();
  await reply(c, run([say(3, 'c'), say(4, 'd'), say(5, 'e')]));   // 1、2 已被裁掉
  assert.deepEqual(logs, ['a', 'b', 'c', 'd', 'e']);
});

test('任务没成功：红条复位；没人接管时通知如实说没成功，有界面跟随时交给它', async () => {
  // 没有界面跟随（自动准备自己发起的那个轮询器）
  const a = mk();
  a._resDocBusy = true;
  a.follow();
  a.tick();
  await reply(a, end([], { ok_done: false, err: 'Pandoc: 拒绝访问' }));
  assert.equal(a._resDocBusy, false);
  assert.ok(a.painted >= 1, '红条重画，照旧说「缺少」');
  assert.equal(a.notes.length, 1);
  assert.ok(a.notes[0].startsWith('文档工具自动准备没有全部成功'));
  assert.ok(a.notes[0].includes('Pandoc: 拒绝访问'), a.notes[0]);
  // 有界面在跟随（设置页接管了）：收尾照做，但通知归界面的 onDone——否则弹两条
  const c = mk(), dones = [];
  c._resDocBusy = true;
  c.follow({ onDone: (r) => dones.push(r) });
  c.tick();
  await reply(c, end([], { ok_done: false, err: 'Pandoc: 拒绝访问' }));
  assert.equal(c._resDocBusy, false);
  assert.ok(c.painted >= 1);
  assert.deepEqual(c.notes, [], '界面自己会弹，这里不重复');
  assert.equal(dones.length, 1);
  assert.equal(dones[0].ok, false);
  assert.equal(dones[0].err, 'Pandoc: 拒绝访问');
  assert.equal(dones[0].lost, undefined);
});

test('轮询本身失败（后端重启等）：也收尾，定时器不空转，但不说成任务失败', async () => {
  // 有界面跟随：界面拿到 lost 标记，自己决定怎么说
  const c = mk(), dones = [];
  c._resDocBusy = true;                       // 自动准备进行中
  c.follow({ onDone: (r) => dones.push(r) });
  c.tick();
  await fail(c, new Error('boom'));
  assert.equal(dones.length, 1);
  assert.equal(dones[0].ok, false);
  assert.equal(dones[0].lost, true, '是连接断了，不是任务失败');
  assert.ok(String(dones[0].err).includes('轮询失败'));
  assert.equal(c.live(), 0);
  // 任务收尾也走了：红条的「正在准备」复位并重画，不然再没人复位它
  // （2026-12-01 评审复现：一次非 JSON 响应就触发，红条卡到刷新页面为止）
  assert.equal(c._resDocBusy, false);
  assert.ok(c.painted >= 1);
  assert.deepEqual(c.notes, [], '通知归界面');
  await settle();
  assert.equal(c.autoDoc, 1, '结束后照旧接着看还缺不缺');
  // 没人接管：要弹通知（红条复位之外用户得知道），但不能说「没有全部成功」——
  // 任务多半还在后台跑（对抗审 E9）
  const d = mk();
  d._resAutoCore = ['node'];
  d.follow();
  d.tick();
  await fail(d, new Error('boom'));
  assert.equal(d._resAutoCore, null);
  assert.equal(d.live(), 0);
  assert.equal(d.notes.length, 1);
  assert.ok(d.notes[0].startsWith('与缺失组件自动安装的连接中断了'), d.notes[0]);
  assert.ok(!/没有全部成功|未完全成功/.test(d.notes[0]), d.notes[0]);
});

test('装成了但状态读不回来：红条也要补画，不能停在「正在自动准备」', async () => {
  // ok_done 时红条靠随后的 resRefresh 重画；接口恰好失败时它返回 null（真实的
  // resRefresh 不 reject），就只能等三分钟后的定时器
  const c = mk();
  c.resRefresh = () => Promise.resolve(null);
  c._resDocBusy = true;
  c.follow();
  c.tick();
  await reply(c, end([], { ok_done: true }));
  await settle();
  assert.equal(c._resDocBusy, false);
  assert.equal(c.painted, 1, '状态读不到：收尾补画了一次，且只画一次');
  // 对照：状态读得回来就不多画（resRefresh 自己会画）
  const d = mk();
  d._resDocBusy = true;
  d.follow();
  d.tick();
  await reply(d, end([], { ok_done: true }));
  await settle();
  assert.equal(d.painted, 0);
});

// ---- 两个自动安装串行（2026-12-01 评审：原先各发各的，后到的被 409 拒绝）----

test('串行：四项已发起或已有任务在跑时，不再发起文档工具', async () => {
  for (const r of ['started', 'running']) {
    const c = mk(), docCalls = [];
    c.autoInstall = () => Promise.resolve(r);
    c.autoInstallDoc = () => { docCalls.push(1); return Promise.resolve('started'); };
    assert.equal(await c.chain(ST([])), r);
    assert.deepEqual(docCalls, []);
  }
});

test('串行：四项没有可装的（或本次已发起过），才轮到文档工具', async () => {
  const c = mk(), docCalls = [];
  c.autoInstall = () => Promise.resolve('none');
  c.autoInstallDoc = () => { docCalls.push(1); return Promise.resolve('started'); };
  assert.equal(await c.chain(ST([])), 'started');
  assert.deepEqual(docCalls, [1]);
  assert.equal(await c.chain(null), 'none');       // 没有状态就不发起任何东西
});

test('文档工具发起被拒（409）：标记撤回、红条复位、已弹的通知关掉，名额不被白用', async () => {
  const c = mk();
  c.autoInstall = () => Promise.resolve('none');
  const p = c.realDoc(ST([{ kind: 'docenv', ok: false, state: 'missing' }]));
  await replyAll(c, [{ running: false }, NET_OK, { ok: false, err: '已有安装任务在进行' }]);
  assert.equal(await p, 'running');
  assert.equal(c.painted, 2, '发起时画一次（「正在准备」），被拒后复位再画一次（「缺少」）');
  assert.equal(c.store.fc_auto_res_doc, undefined, '标记撤回：任务结束时可以再发起');
  assert.equal(c.live(), 0);
  // 「已开始自动安装」的通知已经弹出去了，实际没开始——要收回来，别和红条打架
  assert.equal(c.notes.length, 1);
  assert.ok(c.notes[0].startsWith('正在自动准备文档工具'));
  assert.deepEqual(c.dismissed, c.notes, '被拒时把刚弹的那条关掉');
});

test('缺失组件自动安装发起被拒（409）：不冒充「未完全成功」，标记撤回', async () => {
  const c = mk();
  const p = c.realCore({ items: [{ kind: 'node', ok: false, state: 'missing' }], ignored: [] });
  await replyAll(c, [{ running: false }, NET_OK, { ok: false, err: '已有安装任务在进行' }]);
  assert.equal(await p, 'running');
  assert.equal(c.store.fc_auto_res_install, undefined);
  assert.equal(c._resAutoCore, null);
  assert.equal(c.notes.length, 1);
  assert.ok(c.notes[0].startsWith('检测到缺少 node'));
  assert.deepEqual(c.dismissed, c.notes, '被拒时把刚弹的那条关掉');
  assert.equal(c.live(), 0);
});

test('设了标记之后这一步自己出异常：标记、状态都要撤回（外层 catch 只会返回 none）', async () => {
  // 触发条件极端（通知、存储、画红条同步抛），但兜底方向必须对：标记残留 = 本次打开
  // 不再装且没有任何通知；残留的 _resAutoCore 还会把之后手动任务的结束通知成
  // 「自动安装未完全成功」（对抗审 E3）
  const node = { kind: 'node', ok: false, state: 'missing' };
  const doc = { kind: 'docenv', ok: false, state: 'missing' };
  for (const boom of ['notifyPop', 'sessionStorage.setItem', '_resRun']) {
    const c = mk();
    if (boom === 'notifyPop') c.notifyPop = () => { throw new Error('通知炸了'); };
    if (boom === 'sessionStorage.setItem') c.sessionStorage.setItem = () => { throw new Error('存储炸了'); };
    // _resRun 是 SEG_RUN 里的函数声明：换掉上下文里的那个名字，autoInstall 才会用到
    if (boom === '_resRun') vm.runInNewContext('_resRun = function () { throw new Error("发起炸了"); };', c);
    const p = c.realCore({ items: [node], ignored: [] });
    await replyAll(c, [{ running: false }, NET_OK]);
    assert.equal(await p, 'none', boom);
    assert.equal(c.store.fc_auto_res_install, undefined, boom + '：标记撤回');
    assert.equal(c._resAutoCore, null, boom);
  }
  for (const boom of ['notifyPop', 'resPaint', '_resRun']) {
    const c = mk();
    if (boom === 'notifyPop') c.notifyPop = () => { throw new Error('通知炸了'); };
    if (boom === 'resPaint') c.resPaint = () => { throw new Error('画红条炸了'); };
    if (boom === '_resRun') vm.runInNewContext('_resRun = function () { throw new Error("发起炸了"); };', c);
    const p = c.realDoc(ST([doc]));
    await replyAll(c, [{ running: false }, NET_OK]);
    assert.equal(await p, 'none', boom);
    assert.equal(c.store.fc_auto_res_doc, undefined, boom + '：标记撤回');
    assert.equal(c._resDocBusy, false, boom + '：红条状态复位');
  }
});

// ---- 端到端：真实的两个自动安装 + 真实的发起与跟随轮询器，整条链跑一遍 ----

// 一个只会按路由回答的假后端：同一时刻只有一个安装任务（与真实后端一样）
function backend(c, st0) {
  const b = { st: st0, task: null, installs: [], status: () => b.st };
  const routes = {
    '/api/resources/poll': () => b.task || { running: false, done: false, log: [], ts: 0 },
    '/api/resources/status': () => b.status(),
    '/api/resources/net_check': () => NET_OK,
    '/api/resources/install': (body) => {
      if (b.task && b.task.running) return { ok: false, err: '已有安装任务在进行' };
      b.installs.push(body.kinds);
      b.task = { running: true, done: false, log: [], ts: 1 };
      return { ok: true };
    },
  };
  c._resFetch = (url, opts) => Promise.resolve()
    .then(() => routes[url](opts && opts.body ? JSON.parse(opts.body) : {}));
  c.resRefresh = () => Promise.resolve(b.status());
  // 两个自动安装换回真实的
  c.autoInstall = c.realCore;
  c.autoInstallDoc = c.realDoc;
  // 任务结束：后端把这一批标成装好，任务转 done
  b.finish = (extra) => {
    for (const k of b.installs[b.installs.length - 1] || []) {
      const it = b.st.items.find((x) => x.kind === k);
      if (it) { it.ok = true; it.state = 'ok'; }
    }
    b.task = end([], Object.assign({ ok_done: true }, extra));
  };
  return b;
}

// 每次新建：backend 的 finish 会把这一批的条目改成「已装好」，共用对象会串到后面的用例
const nodeMissing = () => ({ kind: 'node', ok: false, state: 'missing' });
const docenvMissing = () => ({ kind: 'docenv', ok: false, state: 'missing' });

test('端到端：四项与文档工具都缺的机器首次打开——四项先装，装完才轮到文档工具', async () => {
  const c = mk();
  const b = backend(c, ST([nodeMissing(), docenvMissing()]));
  assert.equal(await c.chain(b.st), 'started', '四项已发起');
  assert.deepEqual(b.installs, [['node']]);
  assert.equal(c.live(), 1, '有人在跟随四项的任务');
  c.tick();
  await settle(20);
  assert.deepEqual(b.installs, [['node']], '四项没结束，文档工具不抢槽');
  b.finish();                                             // 四项装完
  c.tick();                                               // 轮询器这才知道
  await settle(20);
  // 收尾 → 接着看还缺不缺 → 文档工具发起
  assert.deepEqual(b.installs, [['node'], ['docenv']]);
  assert.equal(c.live(), 1, '有人在跟随文档工具的任务');
  assert.equal(c._resDocBusy, true);
  assert.ok(c.notes.includes('缺失组件自动安装完成：node'), c.notes);
  assert.ok(c.notes.some((n) => n.startsWith('正在自动准备文档工具')), c.notes);
  c.tick();
  await settle(5);
  b.finish();                                             // 文档工具装完
  c.tick();
  await settle(30);
  assert.deepEqual(b.installs, [['node'], ['docenv']], '都装齐了，不再发起');
  assert.equal(c.live(), 0);
  assert.equal(c._resDocBusy, false);
  assert.equal(c._resAutoCore, null);
  assert.deepEqual(c.notes, [
    '检测到缺少 node，已开始自动在线安装…（设置 → 外部依赖安装可查看进度）',
    '缺失组件自动安装完成：node',
    '正在自动准备文档工具：docenv（首次下载量较大，LibreOffice 占大头）'
      + '…（设置 → 外部依赖安装可查看进度或取消）',
    '文档工具已自动准备好'], '四条通知按先后各弹一次，没有重复、没有「未完全成功」');
  // 「只发起一次」的两个标记都在：之后每个任务结束都会再问一遍，靠它们挡住
  assert.equal(c.store.fc_auto_res_install, '1');
  assert.equal(c.store.fc_auto_res_doc, '1');
  assert.deepEqual(c.errors, []);
});

test('端到端：设置页接管了四项的任务——收尾归它，通知不弹两条', async () => {
  const c = mk();
  const b = backend(c, ST([nodeMissing()]));
  const dones = [];
  assert.equal(await c.chain(b.st), 'started');
  c.follow({ onDone: (r) => dones.push(r) });             // 用户重开设置页：接管
  assert.equal(c.live(), 1);
  b.finish();
  c.tick();
  await settle(20);
  assert.equal(dones.length, 1, '界面拿到结束回调，横幅由它弹');
  assert.equal(dones[0].ok, true);
  assert.ok(!c.notes.some((n) => n.startsWith('缺失组件自动安装完成')), c.notes);
  assert.equal(c.live(), 0);
  assert.equal(c._resAutoCore, null);
  assert.deepEqual(b.installs, [['node']], '文档工具不缺，不发起');
});

test('端到端：四项遇到任务槽被占——不抢；真被拒时撤回，等那个任务结束时再装', async () => {
  // 查 poll 时已经有任务在跑（用户手点的）：不抢，等它的收尾再发起
  const c = mk();
  const b = backend(c, ST([nodeMissing(), docenvMissing()]));
  b.task = run([say(1, '正在装别的')]);
  assert.equal(await c.chain(b.st), 'running');
  assert.deepEqual(b.installs, []);
  assert.equal(c.store.fc_auto_res_install, undefined);
  assert.equal(c._resAutoCore, null);
  // 真被拒的窄窗口：查 poll 时还没任务，发起的那一刻已经有了
  const d = mk();
  const b2 = backend(d, ST([nodeMissing()]));
  let checks = 0;
  d._resFetch = (url, opts) => Promise.resolve().then(() => {
    if (url === '/api/resources/poll') { checks += 1; return { running: false, done: false, log: [], ts: 0 }; }
    if (url === '/api/resources/install') return { ok: false, err: '已有安装任务在进行' };
    return NET_OK;
  });
  assert.equal(await d.realCore(b2.st), 'running');
  assert.equal(d.store.fc_auto_res_install, undefined, '标记撤回：名额不被白用');
  assert.equal(d._resAutoCore, null);
  assert.equal(d.live(), 0, '被拒就没有轮询器');
  assert.equal(d.notes.length, 1);
  assert.ok(d.notes[0].startsWith('检测到缺少 node'));
  assert.deepEqual(d.dismissed, d.notes, '那条「已开始自动安装」收回来');
  assert.equal(checks, 1);
});

test('端到端：刷新页面遇到任务在跑时接上它，它结束后自动安装接着发起', async () => {
  // 既有缺口（对抗审）：原来只返回 'running'，刷新页面之后这个任务结束就没人收尾——
  // 红条停在原地、「接着装缺的」也断了
  const c = mk();
  const b = backend(c, ST([nodeMissing(), docenvMissing()]));
  b.task = run([say(1, '用户手点的安装')]);
  assert.equal(await c.chain(b.st), 'running');
  assert.equal(c.live(), 1, '这个页面没有别的跟随器：接上正在跑的任务');
  c.tick();
  await settle(5);
  assert.deepEqual(b.installs, [], '任务没结束，不抢');
  b.task = end([], { ok_done: true });                 // 用户手点的任务结束了
  c.tick();
  await settle(20);
  assert.deepEqual(b.installs, [['node']], '收尾之后四项接着发起');
  c.tick(); await settle(5);
  b.finish();                                         // 四项装完
  c.tick();
  await settle(20);
  assert.deepEqual(b.installs, [['node'], ['docenv']], '文档工具跟着发起');
  c.tick(); await settle(5);
  b.finish();                                         // 文档工具也装完
  c.tick();
  await settle(30);
  assert.deepEqual(b.installs, [['node'], ['docenv']], '都装齐，不再发起');
  assert.equal(c.live(), 0);
  assert.ok(!c.notes.some((n) => /未完全成功|没有全部成功/.test(n)), c.notes);   // 别人的任务结束不弹「自动安装」的通知
  assert.deepEqual(c.notes.filter((n) => n.includes('自动安装完成')), ['缺失组件自动安装完成：node']);
});

test('端到端：接上的任务被设置页接管——始终只有一个轮询器，横幅归设置页弹', async () => {
  const c = mk();
  const b = backend(c, ST([nodeMissing()]));
  b.task = run([say(1, '用户手点的安装')]);
  assert.equal(await c.realCore(b.st), 'running');
  assert.equal(c.live(), 1);
  const dones = [];
  c.follow({ onDone: (r) => dones.push(r) });           // 用户重开设置页：接管
  assert.equal(c.live(), 1, '接管后仍只有一个轮询器');
  b.finish();
  c.tick();
  await settle(20);
  assert.equal(dones.length, 1, '结束回调归设置页，横幅由它弹');
  assert.equal(dones[0].ok, true);
  // 被接管那个任务的收尾通知不弹（归设置页）；随后自动安装发起时的提示照弹
  assert.ok(!c.notes.some((n) => /自动安装完成|未完全成功|已自动准备好/.test(n)), c.notes);
  assert.deepEqual(b.installs, [['node']], '任务结束后自动安装接着发起');
  assert.equal(c.live(), 1, '现在跟的是自动安装自己的任务');
});

test('没有自动任务在跑时结束：不弹任何通知，也不崩', async () => {
  const c = mk();
  c.follow();
  c.tick();
  await reply(c, run([]));
  c.tick();
  await reply(c, end([], { ok_done: true }));
  assert.equal(c.live(), 0);
  await settle();
  assert.deepEqual(c.notes, []);
  assert.deepEqual(c.errors, []);
});

test('resources.js 确实把这个轮询器导出给设置页、发起安装走它', () => {
  assert.ok(src.includes('follow: _resFollow'));
  assert.ok(src.includes('      _resFollow(o);'));          // _resRun 启动成功后跟随
  const s = fs.readFileSync(path.join(ROOT, 'web/js/sys/settings.js'), 'utf8');
  // 全盘模块化阶段 3：ResPanel 是 resources.js 的导出，设置页经 import 取用
  assert.ok(s.includes("import { ResPanel } from '../res/resources.js';"));
  assert.ok(s.includes('ResPanel.follow(_installUi(mode));'));   // 分区重建时接回
  assert.ok(!s.includes('window.ResPanel'));
  assert.ok(s.includes('_rsAttach();'));
  assert.ok(s.includes('const alive = () => myGen === _rsGen'));        // 旧代的回调静默
  // 「代变了就直接 return」那个写法不许回来：轮询器一被接管旧回调就不触发，能走到
  // onDone 的都是没人接管的，恰恰需要横幅（对抗审 E7）
  assert.ok(!s.includes('if (myGen !== _rsGen) return;'));
  // 连接断了不说成安装失败
  assert.ok(s.includes('r.lost') && s.includes('lostMsg'));
});
