// 安装任务的「跟随」轮询器（resources.js 的 <res-follow> 段）与首启自动准备的发起入口
// （<res-auto> 段）
//
// 做法同 res-pick-rules.test.mjs：从**真实的**源码里按标记切出纯逻辑段，放进 vm
// 上下文真的执行；fetch、定时器、通知都换成受控的替身。只依赖 Node 内置模块。
//
// 为什么测这个（2026-11-30 用户报）：安装中关掉设置页再打开，进度和日志都没了。
// 任务在后端后台跑，没停；是页面重建后没有人把正在跑的任务接回来。现在设置页
// 每次重建都调 _resFollow 接回当前那一个任务——接得对不对，靠这组用例钉住。
//
// 2026-12-05 小白化（用户令：所有资源首启自动装）：前端原先自己发起两套自动安装
// （核心四项、文档五项，各自决定装什么、各自串行），现在只做一件事——请后端
// 「开始这一轮」并跟随它：装什么、顺序、失败几次不再试全在后端的计划里。用例跟着
// 改，钉住「有任务在跑就接上不抢」「本会话只发起一次」「设了标记后出岔子要撤回」
// 「任务结束后不重复发起」「无网那一轮不说成装好了」。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const ctlSrc = fs.readFileSync(path.join(ROOT, 'web/js/res/resources-ctl.js'), 'utf8');
const jsxSrc = fs.readFileSync(path.join(ROOT, 'web/js/res/resources.jsx'), 'utf8');
const src = ctlSrc + '\n' + jsxSrc;
const between = (from, to, name) => {
  const i = src.indexOf(from), j = src.indexOf(to, i + 1);
  assert.ok(i >= 0 && j > i, '源码里找不到标记段 ' + name);
  return src.slice(i, j);
};
// 三段真实代码：任务收尾与跟随轮询器、发起安装、首启自动准备的发起入口
const SEGMENT = between('// <res-follow>', '// </res-follow>', '<res-follow>');
const SEG_RUN = between('function _resRun(opts) {', '// ---- 启动钩子 ----', '_resRun');
const SEG_AUTO = between('// <res-auto>', '// </res-auto>', '<res-auto>');

const flush = () => new Promise((r) => setImmediate(r));
async function settle(n = 6) { for (let i = 0; i < n; i++) await flush(); }

function mk() {
  const timers = new Map();
  let nextId = 1;
  const ctx = {
    _resPollTimer: null, _resPollStop: null, _resAutoBusy: false, _resAutoNames: null,
    setInterval: (fn) => { const id = nextId++; timers.set(id, fn); return id; },
    clearInterval: (id) => timers.delete(id),
    console, window: { console },
    document: { getElementById: () => null },
    notes: [], dismissed: [], queue: [], sent: [], errors: [], painted: 0,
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
    // 每个请求挂起等用例回答；sent 记下发出去的地址与请求体
    _resFetch: (url, opt) => new Promise((resolve, reject) => {
      ctx.sent.push({ url, body: opt && opt.body ? JSON.parse(opt.body) : null });
      ctx.queue.push({ resolve, reject });
    }),
    _safe: (fn, arg) => { try { fn(arg); } catch (e) { ctx.errors.push(e); } },
    // 假 poller：immediate:false 先等一拍；tick 调一次巡检，同一时刻最多一拍在途（同真 poller 的在途保护）
    poller: (fn, opts) => {
      const p = { busy: false, stopped: false, live: true };
      const tickP = () => { if (p.stopped || p.busy) return; p.busy = true;
        let cap = null; Promise.resolve(fn((l) => (typeof l === 'function' && (cap = l), p.live))).then(() => { p.busy = false; }); };
      p.id = nextId++; timers.set(p.id, tickP);
      ctx.__poller = p;
      return { stop() { p.live = false; p.stopped = true; timers.delete(p.id); }, poke() { tickP(); } };
    },
  };
  vm.runInNewContext(SEGMENT + SEG_RUN + SEG_AUTO
                     + '\nthis.follow = _resFollow; this.run = _resRun; this.start = autoStart;'
                     + '\nthis.act = _resPrepareAct; this.onPoll = _resOnPoll;', ctx);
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
const IDLE = { running: false, done: false, log: [], ts: 0 };
// 后端「开始这一轮」的回答：order 里每一项的动作（与 res_prepare.snapshot 同形）
const plan = (...names) => ({ ok: true, started: true,
  order: names.map((name, i) => ({ kind: 'k' + i, name, action: 'do' })) });
const allReady = () => ({ ok: true, started: false, msg: '都已就绪，没有要装的', order: [] });
const busyErr = () => ({ ok: false, err: '已有安装任务在运行，等它结束再试' });

// ---- 跟随轮询器 ----

test('接上进行中的任务：已有的日志从头投递，跟随到结束，结束收尾走一次', async () => {
  const c = mk(), logs = [], ticks = [], dones = [];
  c._resAutoBusy = true;                                   // 自动准备进行中，红条正显示「正在准备」
  c._resAutoNames = ['Pandoc'];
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
  assert.equal(dones[0].no_net, false);
  assert.equal(c.live(), 0, '结束后轮询器停掉');
  assert.equal(c._resAutoBusy, false, '红条的「正在准备」复位了');
  assert.deepEqual(c.notes, [], '有界面在跟随：通知由它的 onDone 弹，这里不再弹一条');
  const sentBefore = c.sent.length;                        // 此前发出去的全是轮询
  await settle(20);
  assert.equal(c.sent.length, sentBefore, '结束后不再发任何请求（下一轮归后端：下次打开工具）');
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

test('在途那一拍回来时 live 已为假（未 stop，如看门狗 / 新拍取代旧拍）：不投递日志、不推进游标', async () => {
  const c = mk(), logs = [], ticks = [];
  const done = c.follow({ onLog: (m) => logs.push(m), onTick: (s) => ticks.push(s.phase) });
  assert.ok(done, '返回句柄');
  c.tick();
  c.__poller.live = false;                    // 这一拍已过期，但轮询器没停
  await reply(c, run([say(1, 'x')], { phase: '安装 Pandoc' }));
  assert.equal(ticks.length, 0, '过期的一拍不投递');
  assert.deepEqual(logs, []);
  c.__poller.live = true;                     // 下一拍恢复有效
  c.tick();
  await reply(c, run([say(1, 'x'), say(2, 'y')]));
  assert.deepEqual(logs, ['x', 'y'], '过期那拍没推进游标：恢复后整段投递');
});

test('stop 之后在途的那一拍回来（live 为假）：不再投递日志，也不再收尾', async () => {
  const c = mk(), logs = [], dones = [], ticks = [];
  c.follow({ onLog: (m) => logs.push(m), onTick: (s) => ticks.push(s.phase), onDone: (r) => dones.push(r) });
  c.tick();
  const handle = c._resPollStop;                       // 这一路的 stop
  assert.equal(typeof handle, 'function');
  handle();                                            // 被停（模拟接管 / 收尾）
  await reply(c, run([say(1, 'x')], { phase: '安装 Pandoc' }));
  assert.equal(ticks.length, 0, '过期的一拍不投递');
  assert.deepEqual(logs, []);
  const sentN = c.sent.length;
  c.tick();
  await settle();
  assert.equal(c.sent.length, sentN, '停掉之后不再发新拍');
  assert.deepEqual(dones, [], '已停的轮询不会再把结束回调送出去');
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
  a._resAutoBusy = true;
  a.follow();
  a.tick();
  await reply(a, end([], { ok_done: false, err: 'Pandoc: 拒绝访问' }));
  assert.equal(a._resAutoBusy, false);
  assert.ok(a.painted >= 1, '红条重画，照旧说「缺少」');
  assert.equal(a.notes.length, 1);
  assert.ok(a.notes[0].startsWith('运行环境自动准备没有全部成功'));
  assert.ok(a.notes[0].includes('Pandoc: 拒绝访问'), a.notes[0]);
  // 有界面在跟随（设置页接管了）：收尾照做，但通知归界面的 onDone——否则弹两条
  const c = mk(), dones = [];
  c._resAutoBusy = true;
  c.follow({ onDone: (r) => dones.push(r) });
  c.tick();
  await reply(c, end([], { ok_done: false, err: 'Pandoc: 拒绝访问' }));
  assert.equal(c._resAutoBusy, false);
  assert.ok(c.painted >= 1);
  assert.deepEqual(c.notes, [], '界面自己会弹，这里不重复');
  assert.equal(dones.length, 1);
  assert.equal(dones[0].ok, false);
  assert.equal(dones[0].err, 'Pandoc: 拒绝访问');
  assert.equal(dones[0].lost, undefined);
});

test('暂停：任务被取消——如实说已暂停，不说成失败', async () => {
  const c = mk();
  c._resAutoBusy = true;
  c.follow();
  c.tick();
  await reply(c, end([], { ok_done: false, cancelled: true }));
  assert.equal(c._resAutoBusy, false);
  assert.equal(c.notes.length, 1);
  assert.ok(c.notes[0].startsWith('已暂停自动准备'), c.notes[0]);
});

test('无网跳过的那一轮：后端报 ok 但什么都没装——不能说成「已准备好」', async () => {
  const c = mk(), dones = [];
  c._resAutoBusy = true;
  c._resAutoNames = ['Pandoc'];
  c.follow({ onDone: (r) => dones.push(r) });
  c.tick();
  await reply(c, end([], { ok_done: true, no_net: true, phase: '等待网络' }));
  assert.equal(dones.length, 1);
  assert.equal(dones[0].ok, true);
  assert.equal(dones[0].no_net, true, '界面拿到标记，自己也不会说「安装完成」');
  assert.equal(c._resAutoBusy, false);
  assert.deepEqual(c.notes, [], '通知归界面');
  // 没人接管：说清是没网、下次打开会自动继续
  const d = mk();
  d._resAutoBusy = true;
  d._resAutoNames = ['Pandoc'];
  d.follow();
  d.tick();
  await reply(d, end([], { ok_done: true, no_net: true, phase: '等待网络' }));
  assert.equal(d.notes.length, 1);
  assert.ok(d.notes[0].startsWith('网络不通，这次没有自动准备运行环境'), d.notes[0]);
  assert.ok(!/已自动准备好/.test(d.notes[0]), d.notes[0]);
});

test('轮询本身失败（后端重启等）：也收尾，定时器不空转，但不说成任务失败', async () => {
  // 有界面跟随：界面拿到 lost 标记，自己决定怎么说
  const c = mk(), dones = [];
  c._resAutoBusy = true;                       // 自动准备进行中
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
  assert.equal(c._resAutoBusy, false);
  assert.ok(c.painted >= 1);
  assert.deepEqual(c.notes, [], '通知归界面');
  await settle(20);
  assert.equal(c.sent.length, 1, '连接断了也不自己再发起一轮');
  // 没人接管：要弹通知（红条复位之外用户得知道），但不能说「没有全部成功」——
  // 任务多半还在后台跑（对抗审 E9）
  const d = mk();
  d._resAutoBusy = true;
  d._resAutoNames = ['node'];
  d.follow();
  d.tick();
  await fail(d, new Error('boom'));
  assert.equal(d._resAutoBusy, false);
  assert.equal(d._resAutoNames, null);
  assert.equal(d.live(), 0);
  assert.equal(d.notes.length, 1);
  assert.ok(d.notes[0].startsWith('与运行环境自动准备的连接中断了'), d.notes[0]);
  assert.ok(!/没有全部成功|未完全成功/.test(d.notes[0]), d.notes[0]);
});

test('轮询失败时也要告诉订阅者：状态卡不能停在最后一帧「正在下载」', async () => {
  // 回归（对抗评审 2026-12-06）：订阅者（设置页的状态卡）只靠这一路拿进度。轮询器断了
  // 却不给它发帧，它的世界就停在最后一帧——任务在后端装完了也不刷新，唯一恢复办法是
  // 切走再切回分区
  const c = mk(), got = [];
  c.onPoll((s) => got.push(s));
  c.follow();
  c.tick();
  await reply(c, run([], { auto: true, cur_kind: 'LibreOffice', cur_bytes: 10, cur_total: 100 }));
  assert.equal(got.length, 1);
  c.tick();
  await fail(c, new Error('一次非 JSON 响应'));
  assert.equal(got.length, 2, '断了也要发一帧给订阅者');
  assert.equal(got[1].done, true);              // 订阅者收到 done 会去重读状态：后端还在跑就重新接上
  assert.equal(got[1].lost, true);
  assert.equal(got[1].running, false);
  assert.equal(c.live(), 0);
  // 订阅者在这一帧上出错：不影响跟随器自己的收尾
  const d = mk(), dones = [];
  d.onPoll(() => { throw new Error('状态卡炸了'); });
  d.follow({ onDone: (r) => dones.push(r) });
  d.tick();
  await fail(d, new Error('boom'));
  assert.equal(dones.length, 1) && assert.equal(dones[0].lost, true);
  assert.equal(d.errors.length, 1);
});

test('装成了但状态读不回来：红条也要补画，不能停在「正在自动准备」', async () => {
  // ok_done 时红条靠随后的 resRefresh 重画；接口恰好失败时它返回 null（真实的
  // resRefresh 不 reject），就只能等三分钟后的定时器
  const c = mk();
  c.resRefresh = () => Promise.resolve(null);
  c._resAutoBusy = true;
  c.follow();
  c.tick();
  await reply(c, end([], { ok_done: true }));
  await settle();
  assert.equal(c._resAutoBusy, false);
  assert.equal(c.painted, 1, '状态读不到：收尾补画了一次，且只画一次');
  // 对照：状态读得回来就不多画（resRefresh 自己会画）
  const d = mk();
  d._resAutoBusy = true;
  d.follow();
  d.tick();
  await reply(d, end([], { ok_done: true }));
  await settle();
  assert.equal(d.painted, 0);
});

test('只读订阅：状态卡跟着每一次轮询刷新，自己不起轮询器；退订后不再收到', async () => {
  const c = mk(), got = [], gone = [];
  const off = c.onPoll((s) => got.push(s.phase));
  c.onPoll((s) => gone.push(s.phase));
  assert.equal(c.live(), 0, '订阅本身不起轮询器');
  c.follow();
  c.tick();
  await reply(c, run([], { phase: '安装 Pandoc' }));
  assert.deepEqual(got, ['安装 Pandoc']);
  assert.deepEqual(gone, ['安装 Pandoc']);
  off();
  assert.equal(typeof c.onPoll('not a function'), 'function');   // 传错东西不崩，返回一个空退订函数
  c.tick();
  await reply(c, end([], { ok_done: true }));
  assert.deepEqual(got, ['安装 Pandoc'], '退订后不再收到');
  assert.equal(gone.length, 2, '没退订的那个照常收到（含结束那一帧）');
  // 订阅方自己抛异常：不影响这一轮投递与结束判定
  const d = mk(), dones = [];
  d.onPoll(() => { throw new Error('状态卡炸了'); });
  d.follow({ onDone: (r) => dones.push(r) });
  d.tick();
  await reply(d, end([], { ok_done: true }));
  assert.equal(dones.length, 1, '订阅方出错不打断收尾');
  assert.equal(d.errors.length, 1);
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

// ---- 首启自动准备的发起入口（只请后端开始这一轮，装什么由后端定）----

test('发起：没有任务在跑 → 请后端开始这一轮，设标记、红条改口、弹通知、起跟随', async () => {
  const c = mk();
  const p = c.start();
  assert.deepEqual(c.sent, [{ url: '/api/resources/poll', body: null }]);   // 先看有没有任务在跑
  await reply(c, IDLE);
  // auto：告诉后端「这是打开工具时自动发起的，不是用户点的按钮」——门在后端，靠它识别
  assert.deepEqual(c.sent[1], { url: '/api/resources/prepare', body: { action: 'start', auto: true } });
  assert.equal(c.live(), 0, '后端还没回答：不起轮询器');
  await reply(c, plan('Node.js / npm', 'CodeGraph'));
  assert.equal(await p, 'started');
  assert.equal(c.store.fc_auto_res_prepare, '1', '本会话只发起一次的标记');
  assert.equal(c._resAutoBusy, true);
  assert.deepEqual(c._resAutoNames, ['Node.js / npm', 'CodeGraph']);
  assert.equal(c.live(), 1, '有人在跟随这一轮');
  assert.equal(c.notes.length, 1);
  assert.ok(c.notes[0].startsWith('正在自动准备运行环境：Node.js / npm/CodeGraph'), c.notes[0]);
  assert.ok(c.painted >= 1, '红条改口成「正在准备」');
  // 只发起一次：之后再调不再请开始（只看一眼有没有任务在跑——刷新后接回用）。先数请求
  // 再等结果——判断丢了的话，第二次调用会多发出一个没人回答的请求，干等结果会把测试挂住
  const again = c.start();
  await settle(6);
  assert.equal(c.sent.length, 3, '之后再调：只多一个「看一眼」的请求');
  assert.deepEqual(c.sent[2], { url: '/api/resources/poll', body: null });
  assert.ok(!c.sent.slice(2).some((r) => r.url === '/api/resources/prepare'),
    '本会话发起过了：不再请后端开始');
  await reply(c, IDLE);
  assert.equal(await again, 'none');
});

test('本会话发起过、刷新后任务还在跑：接上它（不接的话它结束了没人收尾）', async () => {
  // 回归（对抗评审 2026-12-06）：有「只发起一次」的标记时原来直接返回，连看都不看——
  // 任务还在后台跑的话没有跟随者：结束不弹通知，红条要等三分钟后的定时器才消
  const c = mk();
  c.store.fc_auto_res_prepare = '1';                         // 刷新页面后 sessionStorage 的标记还在
  const p = c.start();
  assert.deepEqual(c.sent, [{ url: '/api/resources/poll', body: null }]);
  await reply(c, run([say(1, '下载中')], { auto: true }));
  assert.equal(await p, 'running');
  assert.equal(c.sent.length, 1, '不重复请开始');
  assert.equal(c.live(), 1, '这个页面没有别的跟随者：接上正在跑的任务');
  assert.equal(c._resAutoBusy, true, '红条改口「正在准备」');
  assert.equal(c.notes.length, 0, '接上不弹「已开始」（那条在刷新前弹过了）');
  // 标记在、任务已经结束了：什么都不做
  const d = mk();
  d.store.fc_auto_res_prepare = '1';
  const q = d.start();
  await reply(d, end([], { ok_done: true }));
  assert.equal(await q, 'none');
  assert.equal(d.sent.length, 1) && assert.equal(d.live(), 0);
});

test('都已就绪（后端说没有要装的）：不设标记、不弹通知、不起轮询器', async () => {
  const c = mk();
  const p = c.start();
  await replyAll(c, [IDLE, allReady()]);
  assert.equal(await p, 'none');
  assert.equal(c.store.fc_auto_res_prepare, undefined);
  assert.equal(c._resAutoBusy, false);
  assert.equal(c.live(), 0);
  assert.deepEqual(c.notes, []);
});

test('已有任务在跑（刷新前、或别的页面发起的自动准备）：不抢，接上它，红条改口', async () => {
  const c = mk();
  const p = c.start();
  await reply(c, run([say(1, '下载中')], { auto: true }));
  assert.equal(await p, 'running');
  assert.equal(c.sent.length, 1, '没有再请后端开始：一个请求都不多发');
  assert.equal(c.live(), 1, '这个页面没有别的跟随器：接上正在跑的任务');
  assert.equal(c._resAutoBusy, true, '自动准备的任务：红条改口「正在准备」');
  assert.ok(c.painted >= 1);
  assert.equal(c.store.fc_auto_res_prepare, undefined, '不是本次发起的：不设「只发起一次」的标记');
  assert.deepEqual(c.notes, [], '不是本次发起的：不弹「已开始」');
  // 接上之后任务结束：收尾照走
  c.tick();
  await reply(c, end([], { ok_done: true }));
  assert.equal(c.live(), 0);
  assert.equal(c._resAutoBusy, false);
});

test('已有任务在跑但不是自动准备的（用户手点的安装）：只接上，红条不说「正在准备」', async () => {
  const c = mk();
  const p = c.start();
  await reply(c, run([say(1, '用户手点的')], { auto: false }));
  assert.equal(await p, 'running');
  assert.equal(c.live(), 1);
  assert.equal(c._resAutoBusy, false);
  assert.equal(c.painted, 0);
  // 它结束了：不弹任何自动准备的通知
  c.tick();
  await reply(c, end([], { ok_done: true }));
  assert.deepEqual(c.notes, []);
  assert.equal(c.live(), 0);
});

test('真被拒（查 poll 时还没任务，请开始时已经有了）：接上它，不冒充失败、不设标记', async () => {
  const c = mk();
  const p = c.start();
  await replyAll(c, [IDLE, busyErr()]);
  assert.equal(await p, 'running');
  assert.equal(c.store.fc_auto_res_prepare, undefined, '标记不设：名额不被白用');
  assert.equal(c._resAutoBusy, false, '不知道那是不是自动准备的：红条不改口');
  assert.equal(c.live(), 1, '接上那个任务');
  assert.deepEqual(c.notes, []);
});

test('别的失败（不认识这个接口的旧后端等）或请求本身出错：算 none，什么都不留', async () => {
  for (const bad of [{ ok: false, err: '不认识的操作：start' }, null]) {
    const c = mk();
    const p = c.start();
    await replyAll(c, [IDLE, bad]);
    assert.equal(await p, 'none');
    assert.equal(c.store.fc_auto_res_prepare, undefined);
    assert.equal(c._resAutoBusy, false);
    assert.equal(c.live(), 0);
    assert.deepEqual(c.notes, []);
  }
  const c = mk();
  const p = c.start();
  await fail(c, new Error('网络错误'));
  assert.equal(await p, 'none');
  assert.equal(c.store.fc_auto_res_prepare, undefined);
  assert.equal(c.live(), 0);
  assert.deepEqual(c.errors, []);
});

test('设了标记之后这一步自己出异常：标记、状态、已弹的通知都要撤回', async () => {
  // 触发条件极端（存储、画红条、通知同步抛），但兜底方向必须对：标记残留 = 本次打开
  // 不再装且没有任何通知（对抗审 E3 同类）
  for (const boom of ['resPaint', 'notifyPop']) {
    const c = mk();
    if (boom === 'resPaint') c.resPaint = () => { throw new Error('画红条炸了'); };
    if (boom === 'notifyPop') c.notifyPop = () => { throw new Error('通知炸了'); };
    const p = c.start();
    await replyAll(c, [IDLE, plan('Pandoc')]);
    assert.equal(await p, 'none', boom);
    assert.equal(c.store.fc_auto_res_prepare, undefined, boom + '：标记撤回');
    assert.equal(c._resAutoBusy, false, boom + '：红条状态复位');
    assert.equal(c._resAutoNames, null, boom);
    assert.equal(c.live(), 0, boom + '：没有留下轮询器');
  }
  // 通知已经弹出之后才出岔子（跟随起不来）：那条「已开始」要收回来，别和红条打架
  const c = mk();
  vm.runInNewContext('_resFollow = function () { throw new Error("跟随炸了"); };', c);
  const p = c.start();
  await replyAll(c, [IDLE, plan('Pandoc')]);
  assert.equal(await p, 'none');
  assert.equal(c.store.fc_auto_res_prepare, undefined);
  assert.equal(c._resAutoBusy, false);
  assert.equal(c.notes.length, 1);
  assert.deepEqual(c.dismissed, c.notes, '把刚弹的那条关掉');
});

// ---- 端到端：真实的发起入口 + 真实的跟随轮询器，整条链跑一遍 ----

// 一个只会按路由回答的假后端：同一时刻只有一个安装任务（与真实后端一样）。
// gate：模拟后端的门（用户按过暂停 / 关了开关）——自动发起的那一下（带 auto）被挡下
function backend(c, st0) {
  const b = { st: st0, task: null, starts: 0, gate: false, status: () => b.st };
  const routes = {
    '/api/resources/poll': () => b.task || IDLE,
    '/api/resources/status': () => b.status(),
    '/api/resources/prepare': (body) => {
      if (body.action !== 'start') return { ok: false, err: '不认识的操作：' + body.action };
      if (body.auto && b.gate) return { ok: true, started: false, paused: true, order: [] };
      if (b.task && b.task.running) return busyErr();
      b.starts += 1;
      b.task = run([], { auto: true });
      return plan('Node.js / npm', 'CodeGraph');
    },
  };
  c._resFetch = (url, opts) => Promise.resolve()
    .then(() => routes[url](opts && opts.body ? JSON.parse(opts.body) : {}));
  c.resRefresh = () => Promise.resolve(b.status());
  b.finish = (extra) => { b.task = end([], Object.assign({ ok_done: true }, extra)); };
  return b;
}

const STARTED_TIP = '正在自动准备运行环境：Node.js / npm/CodeGraph'
  + '…（设置 → 外部依赖安装可查看进度或暂停）';

test('端到端：打开工具——请后端开始这一轮，跟随到结束，弹完成通知；之后不再发起', async () => {
  const c = mk();
  const b = backend(c, { items: [], ignored: [] });
  assert.equal(await c.start(), 'started', '本次发起');
  assert.equal(b.starts, 1);
  assert.equal(c.live(), 1, '有人在跟随');
  assert.equal(c._resAutoBusy, true);
  c.tick();
  await settle(20);
  assert.equal(b.starts, 1, '任务没结束：不重复请开始');
  b.finish();                                               // 这一轮装完
  c.tick();                                                 // 轮询器这才知道
  await settle(20);
  assert.equal(b.starts, 1, '任务结束后也不再发起：下一轮归后端（下次打开工具）');
  assert.equal(c.live(), 0);
  assert.equal(c._resAutoBusy, false);
  assert.equal(c._resAutoNames, null);
  assert.deepEqual(c.notes, [STARTED_TIP, '运行环境已自动准备好：Node.js / npm/CodeGraph'],
    '两条通知按先后各弹一次，没有重复');
  assert.equal(c.store.fc_auto_res_prepare, '1', '「只发起一次」的标记还在');
  assert.deepEqual(c.errors, []);
});

test('端到端：刷新前就发起过了（标记还在、任务还在跑）——接上它，它结束后收尾、不重复发起', async () => {
  // 既有缺口的回归（对抗审）：原来只返回 'running'，刷新页面之后这个任务结束就没人收尾——
  // 红条停在原地。现在接上它跟着走到结束
  const c = mk();
  const b = backend(c, { items: [], ignored: [] });
  c.store.fc_auto_res_prepare = '1';
  b.task = run([say(1, '下载 Node.js')], { auto: true });    // 刷新前发起的那一轮还在跑
  assert.equal(await c.start(), 'running');
  assert.equal(b.starts, 0, '不重复请开始');
  assert.equal(c.live(), 1, '这个页面没有别的跟随者：接上正在跑的任务');
  assert.equal(c._resAutoBusy, true, '红条改口「正在准备」');
  c.tick();
  await settle(5);
  assert.equal(b.starts, 0, '任务没结束，不抢');
  b.finish({ ok_done: false, cancelled: true });              // 用户在别处点了暂停
  c.tick();
  await settle(20);
  assert.equal(b.starts, 0, '暂停之后不自己再发起');
  assert.equal(c.live(), 0);
  assert.equal(c._resAutoBusy, false);
  assert.deepEqual(c.notes, ['已暂停自动准备（设置 → 外部依赖安装 里可以继续）']);
});

test('端到端：用户按过暂停（后端的门挡下自动发起）——不设标记、不弹通知、不起轮询器', async () => {
  // 回归（对抗评审 2026-12-06，P1）：「暂停了 / 关了开关就不再自动开始」原先没有守在
  // 这条真正发起的路上——用户按了暂停，下次打开工具照样开始下载几百 MB
  const c = mk();
  const b = backend(c, { items: [], ignored: [] });
  b.gate = true;
  assert.equal(await c.start(), 'none');
  assert.equal(b.starts, 0);
  assert.equal(c.store.fc_auto_res_prepare, undefined, '没发起成：不留「只发起一次」的标记');
  assert.equal(c._resAutoBusy, false);
  assert.equal(c.live(), 0);
  assert.deepEqual(c.notes, []);
  assert.deepEqual(c.errors, []);
  // 门开着（用户点了继续）：下次照常发起
  b.gate = false;
  assert.equal(await c.start(), 'started');
  assert.equal(b.starts, 1);
});

test('端到端：设置页接管了这一轮——收尾归它，通知不弹两条', async () => {
  const c = mk();
  const b = backend(c, { items: [], ignored: [] });
  assert.equal(await c.start(), 'started');
  const dones = [];
  c.follow({ onDone: (r) => dones.push(r) });                 // 用户重开设置页：接管
  assert.equal(c.live(), 1, '接管后仍只有一个轮询器');
  b.finish();
  c.tick();
  await settle(20);
  assert.equal(dones.length, 1, '结束回调归设置页，横幅由它弹');
  assert.equal(dones[0].ok, true);
  assert.deepEqual(c.notes, [STARTED_TIP], '只有发起时那一条，收尾的通知不弹第二条');
  assert.equal(c.live(), 0);
  assert.equal(c._resAutoBusy, false);
});

test('控制接口：动作与资源名原样带给后端', async () => {
  const c = mk();
  const p = c.act('retry', 'pandoc');
  assert.deepEqual(c.sent[0], { url: '/api/resources/prepare', body: { action: 'retry', kind: 'pandoc' } });
  await reply(c, { ok: true, started: true });
  assert.equal((await p).started, true);
  const p2 = c.act('pause');
  assert.deepEqual(c.sent[1], { url: '/api/resources/prepare', body: { action: 'pause', kind: '' } });
  await reply(c, { ok: true });
  assert.equal((await p2).ok, true);
});

test('resources.js 确实把这些导出给设置页、自动准备走后端的计划', () => {
  assert.ok(src.includes('follow: _resFollow'));
  assert.ok(src.includes('    _resFollow(o);'));          // _resRun 启动成功后跟随
  assert.ok(src.includes('autoStart: autoStart, prepareAct: _resPrepareAct'));
  assert.ok(src.includes('onPoll: _resOnPoll'));
  assert.ok(src.includes("body: JSON.stringify({ action: 'start', auto: true })"),
    '自动发起带 auto 标记：后端靠它识别「这不是用户点的按钮」，门只认这个');
  assert.ok(!/register_boot_hook|启动钩子先一步/.test(src), '后端不再有自动准备的启动钩子');
  assert.ok(src.includes('return autoStart();'));
  // 前端不再自己决定装什么：旧的两组名单、串行函数、各自的标记不许回来
  for (const gone of ['AUTO_KINDS', 'autoInstallDoc', 'fc_auto_res_doc', 'fc_auto_res_install',
                      '_resDocBusy', '_resAutoChain']) {
    assert.ok(!src.includes(gone), gone + ' 不许回来');
  }
  const s = fs.readFileSync(path.join(ROOT, 'web/js/sys/settings-res-ctl.js'), 'utf8');
  // ResPanel 是 resources.js 的导出，设置页外部依赖分区控制器经 import 取用
  assert.ok(s.includes("import { ResPanel } from '../res/resources.js';"));
  assert.ok(s.includes('ResPanel.follow(ctx.installUi(mode));'));   // 分区重建时接回
  assert.ok(!s.includes('window.ResPanel'));
  assert.ok(s.includes('_rsAttachTask(rsCtx());'));
  assert.ok(s.includes("const alive = () => _rsReq.live(mine) && !!ctx.$q('#rsGo');"));   // 旧代的回调静默
  // 「代变了就直接 return」那个写法不许回来：轮询器一被接管旧回调就不触发，能走到
  // onDone 的都是没人接管的，恰恰需要横幅（对抗审 E7）
  assert.ok(!s.includes('if (myGen !== _rsGen) return;'));
  // 连接断了不说成安装失败；无网那一轮不说「安装完成」
  assert.ok(s.includes('r.lost') && s.includes('lostMsg'));
  assert.ok(s.includes('r.no_net'));
});
