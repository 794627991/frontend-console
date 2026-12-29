// 代次凭据（core/guard.js）的迁移——设置页外部依赖分区（sys/settings-res-ctl.js）的界面代际。
//
// 设置页每显示一次这个分区，界面就整体重建一次：属于某一代界面的回调（安装进度的界面回调、
// 接回进行中任务的那一段）只认自己这一代。重建之后旧代的回调一律静默——只探「#rsGo 在不在」
// 拦不住，重开设置页后新界面里也有 #rsGo。
// 这两段是模块级函数，依赖经一个上下文对象传入，所以直接从真实源码里切出来、配上可控的假
// 请求真跑。断言只用可观察的行为，带变异对照。只依赖 Node 内置模块，不落盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { web } from './helpers/load-web.mjs';
import { cut, el, fakeFetch, mutant, readWeb, run } from './helpers/async-rig.mjs';

const { guard } = await web('core/guard.js');
const FILE = 'sys/settings-res-ctl.js';
const STAMP = 'const mine = _rsReq.stamp();';
const ALIVE = "const alive = () => _rsReq.live(mine) && !!ctx.$q('#rsGo');";
const ATTACH_LIVE = '!_rsReq.live(mine) || ';

function observe() {
  const fx = fakeFetch();
  const banners = [];                              // 弹过的横幅：[文案, 时长, 是否报错]
  const loads = [];                                // loadStatus 的调用
  const syncs = [];                                // 按钮状态同步的次数
  const followed = [];                             // 交给轮询器的界面回调
  const wrapCls = new Set();                       // 进度条外层的类名
  const els = {};
  const put = (sel, extra) => { els[sel] = Object.assign(el('div'), { style: {}, dataset: {} }, extra || {}); return els[sel]; };
  put('#rsGo'); put('#rsCancel'); put('#rsProg'); put('#rsErr');
  put('#rsProgBar'); put('#rsProgTxt');
  put('#rsProgWrap', { classList: { add: (c) => { wrapCls.add(c); }, remove: (c) => { wrapCls.delete(c); } } });
  put('#rsLog', { scrollHeight: 10 });
  const $q = (sel) => els[sel] || null;            // 「现查 + 判空」：分区被整体替换后查不到
  return {
    fx, banners, loads, syncs, followed, wrapCls, els, $q,
    follow: (ui) => { followed.push(ui); },
    banner: (txt, ms, bad) => { banners.push([txt, ms, !!bad]); },
    ctx: {
      $q, syncGo: () => { syncs.push(1); }, loadStatus: (...a) => { loads.push(a); },
    },
    logLines: () => els['#rsLog'].children.length,
    tickText: () => els['#rsProgTxt'].textContent,
  };
}

function rsRig(src) {
  // 分区函数本身是界面搭建，切不出来单跑；它的两件事在这里照做：换一代（开头的 revoke）、
  // 把本分区的界面入口包成上下文交给两个模块级函数
  const reqDecl = src.match(/^const _rsReq = guard\(\);.*$/m);
  const followingDecl = src.match(/^let _rsFollowing = false;.*$/m);
  assert.ok(reqDecl && followingDecl, '找不到分区界面代际的凭据 / 跟随标记的声明');
  const uiFn = cut(src, 'function _rsInstallUi(online, ctx) {', '\n}\n');
  const atFn = cut(src, 'async function _rsAttachTask(ctx) {', '\n}\n');
  const o = observe();
  const api = run(reqDecl[0] + '\n' + followingDecl[0] + '\n' + uiFn + '\n' + atFn, {
    guard, _ddFmtSize: (n) => n + 'B', showBanner: o.banner, ResPanel: { follow: o.follow }, fetch: o.fx.fetch,
    document: { createElement: () => el('div') },
    $q: o.$q, syncGo: o.ctx.syncGo, loadStatus: o.ctx.loadStatus,
  }, `
    const CTX = { $q, syncGo, loadStatus, installUi: (online) => _rsInstallUi(online, CTX) };
    return {
      ui: (online) => _rsInstallUi(online, CTX),
      attach: () => _rsAttachTask(CTX),
      rebuild: () => _rsReq.revoke(),             // 分区重建
      following: () => _rsFollowing,
    };`);
  return { ...o, ...api };
}

// ---- 安装进度的界面回调 ----

test('安装回调：进度与日志写进界面；分区重建之后，旧代的回调一律静默', () => {
  const r = rsRig(readWeb(FILE));
  const ui = r.ui(false);
  assert.equal(r.following(), true, '这套回调交出去时就是在场的那一个');
  ui.onTick({ indeterminate: true, phase: '正在安装' });
  assert.equal(r.tickText(), '正在安装');
  assert.ok(r.wrapCls.has('indeterminate'));
  ui.onLog('第一行');
  assert.equal(r.logLines(), 1);
  r.rebuild();
  ui.onTick({ indeterminate: true, phase: '还在装' });
  ui.onLog('第二行');
  assert.equal(r.tickText(), '正在安装', '旧代的进度回调：没写界面');
  assert.equal(r.logLines(), 1, '旧代的日志回调：没写界面');
});

test('安装回调：同一代里交出去的两套都有效——后交的不让先交的过期', () => {
  const r = rsRig(readWeb(FILE));
  const first = r.ui(false);
  const second = r.ui(true);
  second.onTick({ total: 4, bytes: 2, phase: '下载' });
  assert.match(r.tickText(), /下载 · 2 \/ 4 项 \(50%\)/, '在线模式按「项」显示');
  first.onTick({ phase: '拷贝' });
  assert.equal(r.tickText(), '拷贝', '同一代的另一套回调照常写界面');
  first.onTick({ total: 100, bytes: 25, phase: '拷贝' });
  assert.match(r.tickText(), /拷贝 · 25B \/ 100B \(25%\)/, '离线模式按字节显示');
  assert.equal(r.wrapCls.has('indeterminate'), false, '有进度了就去掉流动条纹');
  first.onTick({ phase: '收尾', cancelling: true });
  assert.match(r.tickText(), /收尾 · 正在取消…/);
});

test('安装回调：界面不在了（切到别的分区）——进度与日志静默', () => {
  const r = rsRig(readWeb(FILE));
  const ui = r.ui(false);
  const go = r.els['#rsGo'];
  delete r.els['#rsGo'];
  ui.onLog('一行');
  ui.onTick({ phase: '安装' });
  assert.equal(r.logLines(), 0);
  assert.equal(r.tickText(), '');
  r.els['#rsGo'] = go;
  ui.onLog('再来');
  assert.equal(r.logLines(), 1, '回到这个分区：照常');
});

test('安装收尾：先弹横幅，再管界面——界面不在时只弹横幅，四种结局各有文案', () => {
  const r = rsRig(readWeb(FILE));
  const ui = r.ui(false);
  delete r.els['#rsGo'];
  ui.onDone({ ok: true, note: '装了 2 项' });
  assert.deepEqual(r.banners[0], ['资源安装完成 · 装了 2 项', 9000, false]);
  const lost = r.ui(false);
  lost.onDone({ ok: false, lost: true });
  assert.equal(r.banners[1][0].startsWith('与安装任务的连接中断了'), true, '连接断了不说成安装失败');
  assert.deepEqual(r.banners[1].slice(1), [8000, true]);
  const cancel = r.ui(false);
  cancel.onDone({ ok: false, cancelled: true });
  assert.deepEqual(r.banners[2], ['已取消安装', 4000, false]);
  const fail = r.ui(false);
  fail.onDone({ ok: false, err: '空间不足' });
  assert.deepEqual(r.banners[3], ['安装失败：空间不足', 6000, true]);
  assert.equal(r.following(), false);
  assert.deepEqual(r.loads, [], '界面不在：不去更新它');
  assert.equal(r.syncs.length, 0);
});

test('安装收尾：分区重建过——旧代的收尾只弹横幅，不碰新界面', () => {
  const r = rsRig(readWeb(FILE));
  const ui = r.ui(false);
  r.rebuild();
  r.els['#rsGo'].dataset.busy = '1';
  ui.onDone({ ok: true });
  assert.deepEqual(r.banners, [['资源安装完成', 4500, false]], '横幅照弹：走到这里的都是没人接管的');
  assert.equal(r.els['#rsGo'].dataset.busy, '1', '新界面没被旧代的收尾碰');
  assert.equal(r.following(), false);
  assert.deepEqual(r.loads, []);
});

test('安装收尾：自己这一代——复位按钮、收起进度、更新界面；失败写原因；无网那一轮不说完成', () => {
  const r = rsRig(readWeb(FILE));
  const ok = r.ui(false);
  r.els['#rsGo'].dataset.busy = '1';
  r.els['#rsCancel'].style.display = '';
  r.els['#rsProg'].style.display = '';
  ok.onDone({ ok: true, no_net: true, note: '网络不通，跳过' });
  assert.deepEqual(r.banners, [['网络不通，跳过', 9000, false]]);
  assert.equal(r.els['#rsGo'].dataset.busy, '');
  assert.equal(r.els['#rsCancel'].style.display, 'none');
  assert.equal(r.els['#rsProg'].style.display, 'none');
  assert.deepEqual(r.loads, [[false]]);
  assert.equal(r.syncs.length, 1);
  const bad = r.ui(false);
  bad.onDone({ ok: false, err: '校验值不符' });
  assert.equal(r.els['#rsErr'].style.display, '');
  assert.equal(r.els['#rsErr'].textContent, '校验值不符');
  const lost = r.ui(false);
  lost.onDone({ ok: false, lost: true });
  assert.match(r.els['#rsErr'].textContent, /连接中断/);
});

// ---- 接回「当前那一个」安装任务 ----

test('接回任务：还在跑——接上进度、把这一代的界面回调交给轮询器', async () => {
  const r = rsRig(readWeb(FILE));
  const p = r.attach();
  await r.fx.reply(0, { ts: 1, running: true, mode: 'online' });
  await p;
  assert.equal(r.followed.length, 1);
  assert.equal(r.following(), true);
  assert.equal(r.els['#rsProg'].style.display, '');
  assert.match(r.tickText(), /已接上进度/);
  assert.equal(r.els['#rsGo'].dataset.busy, '1');
  assert.equal(r.els['#rsCancel'].style.display, '');
  assert.equal(r.logLines(), 0, '日志从头投递，先把旧清掉');
  r.followed[0].onLog('接上之后的一行');
  assert.equal(r.logLines(), 1, '接上之后的回调是这一代的：照常写');
  r.rebuild();
  r.followed[0].onLog('重建之后的一行');
  assert.equal(r.logLines(), 1, '分区重建后：旧代的回调静默');
});

test('接回任务：刚跑完的那一次——把结果和日志摆出来；太久之前的、没跑过的、读取失败的不翻旧账', async () => {
  const r = rsRig(readWeb(FILE));
  const now = Date.now() / 1000;
  const p = r.attach();
  await r.fx.reply(0, { ts: 1, running: false, ended_at: now - 60, ok_done: false, err: '端口被占', log: [{ msg: '一' }, { msg: '二' }] });
  await p;
  assert.equal(r.followed.length, 0);
  assert.equal(r.els['#rsProg'].style.display, 'none');
  assert.equal(r.logLines(), 3, '一行抬头 + 两行日志');
  assert.match(r.els['#rsErr'].textContent, /端口被占/);
  const old = rsRig(readWeb(FILE));
  const q = old.attach();
  await old.fx.reply(0, { ts: 1, running: false, ended_at: now - 4000, ok_done: true, log: [{ msg: '早' }] });
  await q;
  assert.equal(old.logLines(), 0, '结束超过半小时：不翻旧账');
  const none = rsRig(readWeb(FILE));
  const s = none.attach();
  await none.fx.reply(0, { ok: true });
  await s;
  assert.equal(none.followed.length, 0);
  const boom = rsRig(readWeb(FILE));
  const t = boom.attach();
  await boom.fx.fail(0, new Error('网络断了'));
  await t;
  assert.equal(boom.followed.length, 0);
});

test('接回任务：等接口的这会儿分区重建了——回来丢弃，不碰新界面、不交给轮询器', async () => {
  const r = rsRig(readWeb(FILE));
  const p = r.attach();
  r.rebuild();
  await r.fx.reply(0, { ts: 1, running: true, mode: 'offline' });
  await p;
  assert.equal(r.followed.length, 0, '没把旧代的回调交给轮询器');
  assert.equal(r.following(), false);
  assert.equal(r.els['#rsProg'].style.display, undefined, '新界面没被碰');
  assert.equal(r.logLines(), 0);
  const next = r.attach();                         // 新一代自己会再接
  await r.fx.reply(1, { ts: 1, running: true, mode: 'offline' });
  await next;
  assert.equal(r.followed.length, 1);
});

test('接回任务：等接口的这会儿界面不在了——回来不动', async () => {
  const r = rsRig(readWeb(FILE));
  const p = r.attach();
  const log = r.els['#rsLog'];
  delete r.els['#rsLog'];
  await r.fx.reply(0, { ts: 1, running: true, mode: 'offline' });
  await p;
  assert.equal(r.followed.length, 0);
  r.els['#rsLog'] = log;
});

// ---- 对照（变异）：把某一道保护拆掉，对应的断言必须红 ----

test('对照（变异）：界面回调只探「#rsGo 在不在」——分区重建之后，旧代的回调照常写新界面', () => {
  const r = rsRig(mutant(readWeb(FILE), ALIVE, "const alive = () => !!ctx.$q('#rsGo');"));
  const ui = r.ui(false);
  r.rebuild();
  ui.onTick({ indeterminate: true, phase: '还在装' });
  ui.onLog('旧代的一行');
  assert.equal(r.tickText(), '还在装', '变异体：旧代的进度写进了新界面');
  assert.equal(r.logLines(), 1, '变异体：旧代的日志写进了新界面');
});

test('对照（变异）：界面回调只探「#rsGo 在不在」——旧代的收尾把新界面的按钮复位了', () => {
  const r = rsRig(mutant(readWeb(FILE), ALIVE, "const alive = () => !!ctx.$q('#rsGo');"));
  const ui = r.ui(false);
  r.rebuild();
  r.els['#rsGo'].dataset.busy = '1';
  ui.onDone({ ok: true });
  assert.equal(r.els['#rsGo'].dataset.busy, '', '变异体：新界面被旧代的收尾碰了');
});

test('对照（变异）：界面回调改成「每交一套就换一代」——同一代里先交的那套被作废', () => {
  const r = rsRig(mutant(readWeb(FILE), STAMP + '\n  ' + ALIVE, 'const mine = _rsReq.claim();\n  ' + ALIVE));
  const first = r.ui(false);
  const second = r.ui(true);
  second.onTick({ total: 4, bytes: 2, phase: '下载' });
  first.onTick({ phase: '拷贝' });
  assert.match(r.tickText(), /下载 · 2 \/ 4 项 \(50%\)/, '变异体：同一代的另一套回调静默了，界面没更新');
});

test('对照（变异）：界面回调不探「界面在不在」——界面没了照样去摸，收尾直接抛错', () => {
  const r = rsRig(mutant(readWeb(FILE), ALIVE, 'const alive = () => _rsReq.live(mine);'));
  const ui = r.ui(false);
  delete r.els['#rsGo'];
  assert.throws(() => ui.onDone({ ok: true }), TypeError);
});

test('对照（变异）：接回任务不认代——等接口的这会儿分区重建了，旧代回来照样把回调交给轮询器', async () => {
  const r = rsRig(mutant(readWeb(FILE), ATTACH_LIVE, ''));
  const p = r.attach();
  r.rebuild();
  await r.fx.reply(0, { ts: 1, running: true, mode: 'offline' });
  await p;
  assert.equal(r.followed.length, 1, '变异体：旧代的回调交给了轮询器');
});

test('迁移结果横幅：后端给了 note 就照 note 说，没有才按 deleted 说旧目录删没删', () => {
  const src = readWeb('sys/settings-data-ctl.js');
  const m = src.match(/const oldNote = (j\.note \|\| \(j\.deleted \? '旧目录已删除' : '旧目录未删除'\));/);
  assert.ok(m, 'settings-data-ctl.js 里找不到迁移结果横幅的 oldNote 表达式');
  const pick = (j) => vm.runInNewContext(`(function (j) { return ${m[1]}; })`, {})(j);
  assert.equal(pick({ note: '有 2 个条目没拷成，旧目录保留', deleted: false }), '有 2 个条目没拷成，旧目录保留',
    '后端 note 说的是实际结果，不能被 deleted 顶掉');
  assert.equal(pick({ note: '', deleted: true }), '旧目录已删除');
  assert.equal(pick({ deleted: false }), '旧目录未删除');
  assert.equal(pick({}), '旧目录未删除');
  // 对照（变异）：不认 note、一律按 deleted 说
  const bad = mutant(m[0], "j.note || ", '');
  assert.equal(mutant(src, m[0], bad).includes("const oldNote = (j.deleted ? '旧目录已删除' : '旧目录未删除');"), true);
});

test('分区重建时换一代、上下文与调用点都在源码里；自己记的号不再有', () => {
  const src = readWeb(FILE);
  const pane = cut(src, 'export function bindResourcesPane(pane) {', '\n}\n');
  assert.equal(pane.split('_rsReq.revoke();').length - 1, 1, '分区每重建一次换一代：恰好一处');
  assert.match(pane.slice(0, 160), /_rsReq\.revoke\(\);/, '先换代，再搭界面');
  assert.ok(pane.includes('bindResEvents($q, RSD);'));
  assert.equal(src.split(STAMP).length - 1, 2, '两个模块级函数各取一次这一代的凭据');
  assert.equal(src.split(ALIVE).length - 1, 1);
  assert.equal(src.split(ATTACH_LIVE).length - 1, 1);
  assert.ok(src.includes('const rsCtx = () => ({ $q, syncGo, loadStatus, installUi: (online) => _rsInstallUi(online, rsCtx()) });'));
  assert.equal(src.split('_rsAttachTask(rsCtx());').length - 1, 1, '分区每次重建都来接一次');
  // 手动安装发起时交出去的界面回调（_resDoInstall 里经 ctx._installUi）
  assert.equal(src.split('_installUi(online)));').length - 1, 1);
  // 状态卡发现任务开始后接上它（mountResAutoStatus）
  assert.equal(src.split('ResPanel.follow(ctx._installUi(true))').length - 1, 1);
  // 首启自动准备状态卡经 mountResAutoStatus 挂到 #rsAuto
  assert.ok(src.includes('mountResAutoStatus($q, RSD);') && src.includes('mountAutoPrepare(autoHost, autoOpts);'));
  for (const gone of ['_rsGen', 'myGen']) assert.equal(src.includes(gone), false, gone + ' 不许回来');
});
