// 安装任务的「跟随」轮询器（resources.js 的 <res-follow> 段）
//
// 做法同 res-pick-rules.test.mjs：从**真实的**源码里按标记切出纯逻辑段，放进 vm
// 上下文真的执行；fetch、定时器、通知都换成受控的替身。只依赖 Node 内置模块。
//
// 为什么测这个（2026-11-30 用户报）：安装中关掉设置页再打开，进度和日志都没了。
// 任务在后端后台跑，没停；是页面重建后没有人把正在跑的任务接回来。现在设置页
// 每次重建都调 _resFollow 接回当前那一个任务——接得对不对，靠这组用例钉住。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = fs.readFileSync(path.join(ROOT, 'web/js/resources.js'), 'utf8');
const a = src.indexOf('// <res-follow>');
const b = src.indexOf('// </res-follow>');
assert.ok(a >= 0 && b > a, '源码里找不到标记段 <res-follow>');
const SEGMENT = src.slice(a, b);

const flush = () => new Promise((r) => setImmediate(r));

function mk() {
  const timers = new Map();
  let nextId = 1;
  const ctx = {
    _resPollTimer: null, _resPollStop: null, _resDocBusy: false,
    setInterval: (fn) => { const id = nextId++; timers.set(id, fn); return id; },
    clearInterval: (id) => timers.delete(id),
    console, window: { console },
    document: { getElementById: () => null },
    notes: [], queue: [], errors: [], painted: 0, autoDoc: 0,
    resRefresh: () => Promise.resolve({ items: [] }),
    resPaint: () => { ctx.painted += 1; },
    autoInstallDoc: () => { ctx.autoDoc += 1; },
    notifyPop: (msg) => ctx.notes.push(msg),
    _resFetch: () => new Promise((resolve, reject) => ctx.queue.push({ resolve, reject })),
    _safe: (fn, arg) => { try { fn(arg); } catch (e) { ctx.errors.push(e); } },
  };
  vm.runInNewContext(SEGMENT + '\nthis.follow = _resFollow;', ctx);
  ctx.tick = () => { for (const fn of [...timers.values()]) fn(); };
  ctx.live = () => timers.size;
  return ctx;
}

const say = (seq, msg) => ({ seq, msg });
async function reply(ctx, body) { ctx.queue.shift().resolve(body); await flush(); }
async function fail(ctx, e) { ctx.queue.shift().reject(e); await flush(); }
const run = (log, extra) => Object.assign({ running: true, done: false, log: log || [] }, extra);
const end = (log, extra) => Object.assign(
  { running: false, done: true, ok_done: false, err: '', cancelled: false, log: log || [] }, extra);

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
  assert.equal(c.live(), 0, '结束后轮询器停掉');
  assert.equal(c._resDocBusy, false, '红条的「正在准备」复位了');
  assert.deepEqual(c.notes, ['文档工具已自动准备好']);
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

test('任务没成功：红条复位，通知如实说没成功', async () => {
  const c = mk(), dones = [];
  c._resDocBusy = true;
  c.follow({ onDone: (r) => dones.push(r) });
  c.tick();
  await reply(c, end([], { ok_done: false, err: 'Pandoc: 拒绝访问' }));
  assert.equal(c._resDocBusy, false);
  assert.ok(c.painted >= 1, '红条重画，照旧说「缺少」');
  assert.equal(c.notes.length, 1);
  assert.ok(c.notes[0].startsWith('文档工具自动准备没有全部成功'));
  assert.equal(dones.length, 1);
  assert.equal(dones[0].ok, false);
  assert.equal(dones[0].err, 'Pandoc: 拒绝访问');
});

test('轮询本身失败（后端重启等）：也收尾，定时器不空转', async () => {
  const c = mk(), dones = [];
  c.follow({ onDone: (r) => dones.push(r) });
  c.tick();
  await fail(c, new Error('boom'));
  assert.equal(dones.length, 1);
  assert.ok(String(dones[0].err).includes('轮询失败'));
  assert.equal(c.live(), 0);
});

test('没有传回调也不崩（自动准备发起的安装不带界面回调）', async () => {
  const c = mk();
  c.follow();
  c.tick();
  await reply(c, run([]));
  c.tick();
  await reply(c, end([], { ok_done: true }));
  assert.equal(c.live(), 0);
  assert.deepEqual(c.errors, []);
});

test('resources.js 确实把这个轮询器导出给设置页、发起安装走它', () => {
  assert.ok(src.includes('follow: _resFollow'));
  assert.ok(src.includes('      _resFollow(o);'));          // _resRun 启动成功后跟随
  const s = fs.readFileSync(path.join(ROOT, 'web/js/settings.js'), 'utf8');
  assert.ok(s.includes('window.ResPanel.follow(_installUi(mode));'));   // 分区重建时接回
  assert.ok(s.includes('_rsAttach();'));
  assert.ok(s.includes('const alive = () => myGen === _rsGen'));        // 旧代的回调静默
});
