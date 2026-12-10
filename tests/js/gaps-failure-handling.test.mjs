// 三处「失败被当成成功 / 用户的东西无声丢失」的缺口，从真实源码里切出那一段、配上可控的假请求
// 真跑。断言只用可观察的行为，带变异对照。只依赖 Node 内置模块，不落盘。
//
//   命令库（term/cmd-lib.js）：加载失败一次就把「空」缓存下来——之后往里加一条再保存，是把磁盘上的
//     整库盖掉。失败不缓存、没加载成功不许保存、没存上不清输入
//   文件服务改端口（net/tftp.js）：运行中改端口要先停再起，起的结果没回来就提示「已切换」
//   发送（harness/chatctl.js）：后端拒了建会话时输入框里的话和附件不放回去；行首 @ 等后端判定的
//     这会儿再按回车会把同一句再发一次
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const CMD = readWeb('term/cmd-lib.js');
const TFTP = readWeb('net/tftp.js');
const CHAT = readWeb('harness/chatctl.js');

/** 源码里有这个声明就带上（没有就当它不存在，照旧切出来跑）。 */
const decl = (src, re) => (src.match(re) || [''])[0];
/** 把一件事的 Promise 包成「做完了吗、结果是什么」——不等着它，省得该结束却没结束的把测试挂住。 */
const outcome = (p) => Promise.race([
  Promise.resolve(p).then((v) => ({ done: true, v }), (e) => ({ done: true, e: e && e.message })),
  tick().then(() => ({ done: false })),
]);

// ==================== 命令库 ====================

function cmdRig(src) {
  const fx = fakeFetch();
  const banners = [];
  const api = run(decl(src, /^let _cmdLibCache = .*$/m) + '\n' + decl(src, /^let _cmdLibLoading = .*$/m) + '\n' +
    cut(src, 'async function loadCmdLib() {', '\n}\n') + '\n' + cut(src, 'async function saveCmdLib(lib) {', '\n}\n') +
    (src.includes('async function addCmdToLib(name, cmd) {')
      ? '\n' + cut(src, 'async function addCmdToLib(name, cmd) {', '\n}\n') : ''), {
    fetch: fx.fetch, showBanner: (...a) => banners.push(a),
  }, 'return { loadCmdLib, saveCmdLib, add: typeof addCmdToLib === "function" ? addCmdToLib : null };');
  return { ...api, fx, banners,
    // 真响应带 ok：被测代码看它认「这一趟 HTTP 成没成功」，假响应也得有。给的是副本——
    // 被测代码会往加载到的那份里 push，把测试自己的常量原样交出去会被它改掉
    ok: (i, lib) => fx.raw(i, { ok: true, json: async () => ({ ok: true, lib: lib.map((c) => ({ ...c })) }) }),
    gets: () => fx.queue.filter((q) => q.url === '/api/cmd_lib' && !q.body),
    posts: () => fx.queue.filter((q) => q.url === '/api/cmd_lib' && q.body) };
}
const LIB = [{ name: '重启', cmd: 'reboot' }, { name: '看日志', cmd: 'log' }];

test('命令库：加载失败一次——界面先拿到空的那份，下一次来要重新拉', async () => {
  const r = cmdRig(CMD);
  const p = r.loadCmdLib();
  await r.fx.fail(0, new Error('网络没就绪'));
  assert.deepEqual(await p, [], '这一次给一份空的，界面画得出来');
  const again = r.loadCmdLib();
  assert.equal(r.gets().length, 2, '没有把「空」当成加载成功：重新拉');
  await r.ok(1, LIB);
  assert.deepEqual(await again, LIB, '拉到了就是真的那一份');
  assert.equal((await r.loadCmdLib()).length, 2);
  assert.equal(r.gets().length, 2, '成功之后走缓存');
});

test('命令库：在途时又有人来要——共用同一趟；后端回的不是一份库也不算加载成功', async () => {
  const r = cmdRig(CMD);
  const a = r.loadCmdLib();
  const b = r.loadCmdLib();
  assert.equal(r.gets().length, 1, '只拉了一次');
  await r.ok(0, LIB);
  assert.equal(await a, await b, '来要的拿到同一份数组');
  const odd = cmdRig(CMD);
  const p1 = odd.loadCmdLib();
  await odd.fx.reply(0, { ok: false, err: '读不出来' });
  assert.deepEqual(await p1, []);
  const p2 = odd.loadCmdLib();
  assert.equal(odd.gets().length, 2, '回了个错误：不算成功，重新拉');
  await odd.ok(1, []);
  assert.deepEqual(await p2, [], '本来就是空的库：这是成功');
  await p2;
  assert.equal(odd.gets().length, 2);
});

test('命令库：没加载成功就要保存——拒绝，一个字都不发给后端', async () => {
  const r = cmdRig(CMD);
  const p = r.loadCmdLib();
  await r.fx.fail(0, new Error('网络没就绪'));
  await p;
  assert.equal(await r.saveCmdLib([{ name: '新加的', cmd: 'ls' }]), false, '没存');
  assert.equal(r.posts().length, 0, '没有发保存请求——发了就是把磁盘上的整库盖成这一条');
  assert.equal(r.banners.length, 1);
  assert.match(r.banners[0][0], /还没加载成功/);
  const later = r.loadCmdLib();
  await r.ok(1, LIB);
  await later;
  const saving = r.saveCmdLib(LIB.concat([{ name: '新加的', cmd: 'ls' }]));
  assert.equal(r.posts().length, 1, '加载成功之后：照常能存');
  await r.ok(2, LIB.concat([{ name: '新加的', cmd: 'ls' }]));
  assert.equal(await saving, true);
});

test('命令库：加一条——没存上返回没存上（调用方据此不清输入）；命令已经有了只改名', async () => {
  const r = cmdRig(CMD);
  assert.ok(r.add, '找不到「往库里加一条」的函数');
  const p = r.loadCmdLib();
  await r.fx.fail(0, new Error('网络没就绪'));
  await p;
  const adding = r.add('新加的', 'ls');
  assert.equal(r.gets().length, 2, '加载没成功过：来要就再拉一次');
  await r.fx.fail(1, new Error('网络没就绪'));
  assert.equal(await adding, false, '加载还是没成功：加不进去');
  assert.equal(r.posts().length, 0, '没有保存请求');
  const ok = cmdRig(CMD);
  const q = ok.loadCmdLib();
  await ok.ok(0, LIB);
  await q;
  const saving = ok.add('新加的', 'ls');
  await tick();
  assert.deepEqual(JSON.parse(ok.posts()[0].body).lib.map((c) => c.cmd), ['reboot', 'log', 'ls'], '接在原有两条后面');
  await ok.fx.reply(1, { ok: false, err: '写盘失败' });
  assert.equal(await saving, false, '后端拒了：如实说没存上');
  const other = cmdRig(CMD);
  const q2 = other.loadCmdLib();
  await other.ok(0, LIB);
  await q2;
  const dup = other.add('改个名', 'log');
  await tick();
  assert.deepEqual(JSON.parse(other.posts()[0].body).lib.map((c) => [c.name, c.cmd]),
    [['重启', 'reboot'], ['改个名', 'log']], '命令已经有了：只改名，不重复加');
  await other.ok(1, LIB);
  assert.equal(await dup, true);
});

test('命令库：保存被后端拒了——本地退回原来的那一份', async () => {
  const r = cmdRig(CMD);
  const p = r.loadCmdLib();
  await r.ok(0, LIB);
  await p;
  const saving = r.saveCmdLib([LIB[0]]);
  await r.fx.reply(1, { ok: false, err: '数量骤降保护' });
  assert.equal(await saving, false);
  assert.match(r.banners[0][0], /数量骤降/);
  const still = r.loadCmdLib();
  assert.equal(r.gets().length, 1, '没有重新拉：用的是退回去的那一份');
  assert.deepEqual(await still, LIB);
});

// ==================== 文件服务改端口 ====================

function tftpRig(src) {
  const fx = fakeFetch();
  const banners = [], span = { textContent: ' : 8081' };
  let refreshed = 0;
  const api = run(decl(src, /^let _httpFilePort = .*$/m) + '\n' +
    (src.includes('async function _hfsRestartOn(port, back) {')
      ? cut(src, 'async function _hfsRestartOn(port, back) {', '\n}\n') : ''), {
    fetch: fx.fetch, showBanner: (...a) => banners.push(a), span,
    $: () => span, refreshTftp: () => { refreshed++; },
  }, 'return { restart: typeof _hfsRestartOn === "function" ? _hfsRestartOn : null, port: () => _httpFilePort,\n' +
    '  setPort: (n) => { _httpFilePort = n; span.textContent = " : " + n; } };');
  return { ...api, fx, banners, span, refreshed: () => refreshed };
}

test('改端口：先停再按新端口起——起得来才提示「已切换」，端口记下、界面跟着刷新', async () => {
  const r = tftpRig(TFTP);
  assert.ok(r.restart, '找不到「停了再按新端口起」的函数');
  r.setPort(9090);                                  // 调用方先把端口改好、界面摆好，再叫它重启
  const p = r.restart(9090, 8081);
  assert.deepEqual(r.fx.queue.map((q) => q.url), ['/api/httpfile/stop']);
  assert.equal(r.banners.length, 0, '还没起呢：什么都不说');
  await r.fx.reply(0, { ok: true });
  assert.equal(r.fx.queue.length, 2);
  assert.equal(JSON.parse(r.fx.queue[1].body).port, 9090);
  assert.equal(r.banners.length, 0, '起的请求发了、结果还没回：仍然不说');
  await r.fx.reply(1, { ok: true, msg: 'ok', running: true, port: 9090 });
  await p;
  assert.deepEqual(r.banners, [['HFS 端口已切换为 9090']], '起的结果回来了才提示');
  assert.equal(r.port(), 9090);
  assert.equal(r.refreshed(), 1);
});

test('改端口：新端口被占用、或者请求本身出错——说失败与原因，端口退回原值', async () => {
  const busy = tftpRig(TFTP);
  busy.setPort(80);
  const p = busy.restart(80, 8081);
  await busy.fx.reply(0, { ok: true });
  await busy.fx.reply(1, { ok: false, msg: '端口被占用' });
  await p;
  assert.deepEqual(busy.banners, [['HFS 端口切换失败：端口被占用', 5000, true]], '不许说成「已切换」');
  assert.equal(busy.port(), 8081, '端口退回原值');
  assert.equal(busy.span.textContent, ' : 8081', '界面上的端口也摆正');
  assert.equal(busy.refreshed(), 1);
  const dead = tftpRig(TFTP);
  dead.setPort(80);
  const q = dead.restart(80, 8081);
  await dead.fx.fail(0, new Error('网络断了'));
  await q;
  assert.match(dead.banners[0][0], /^HFS 端口切换失败：/);
  assert.equal(dead.port(), 8081);
  assert.equal(dead.span.textContent, ' : 8081');
});

test('改端口：点端口时输入框里只放数字——显示是「 : 8081」这个样子', () => {
  const m = TFTP.match(/const old = ([^\n]+)\n/);
  assert.ok(m, '找不到取旧端口的那一行');
  const old = run('const span = { textContent: " : 8081" }; const _httpFilePort = 8081;\n' + m[0], {}, 'return old;');
  assert.equal(old, '8081', '输入框里不该是「 : 8081」');
});

// ==================== 发送 ====================

function chatRig(text, atts, opts) {
  const o = opts || {};
  const fx = fakeFetch();                            // /api/harness/send
  const banners = [], queued = [], hist = [];
  const directs = [];                                // 每一次「行首的 @ 是不是直达」都挂起
  const input = { value: text, style: {} };
  const hg = { sid: o.sid === undefined ? 's1' : o.sid, busy: false, atts: (atts || []).slice(), attsBy: {}, quote: null };
  const renders = [];
  const src = o.src || CHAT;
  const heads = ['  function _hgRestoreInput(text, atts) {', '  function sendRefusedByTeam(sid) {', '  async function send() {'];
  const fns = decl(src, /^  let _hgDirectAsking = .*$/m) + '\n' +
    heads.filter((h) => src.includes(h)).map((h) => cut(src, h, '\n  }\n')).join('\n') + '\n' +
    cut(src, src.includes('restoreInput, atts) {') ? '  async function dispatch(text, images, files, restoreInput, atts) {'
      : '  async function dispatch(text, images, files, restoreInput) {', '\n  }\n');
  const api = run(fns, {
    _HG: hg, _hgInput: input, fetch: fx.fetch, showBanner: (...a) => banners.push(a),
    ensureSession: () => o.session(),
    _hgHistAppend: (sid, t) => { hist.push(t); },
    setBusy: (v) => { hg.busy = v; },
    V4Main: { newCmd: () => 'c1', markPending() {} }, endThinking() {}, _hgRollbackTurn() {},
    queuePush: (item) => { queued.push(item); }, refreshSessions() {},
    attsUploading: () => false, attsUploaded: () => Promise.resolve(),
    clearAtts: () => { hg.atts = []; }, renderAtts: () => { renders.push(hg.atts.map((a) => a.name).join(',')); },
    renderOverlay() {}, teamOf: () => ({ role: o.lead ? 'lead' : 'none' }), TEAM_MEMBER_NO_SEND: 'x',
    mayDirect: () => !!o.direct, quoteHead: () => '', setQuote() {},
    HG_SLASH: [], HG_SLASH_DEAD: [], execSlash() {},
    sendDirect: () => new Promise((resolve) => { directs.push(resolve); }),
  }, 'return { send, dispatch };');
  return { ...api, fx, banners, queued, hist, directs, input, hg, renders,
    sends: () => fx.queue.filter((q) => q.url === '/api/harness/send') };
}
const IMG = { name: 'a.png', path: 'D:/up/a.png', size: 1, isImg: true };
const refused = { session: () => Promise.resolve(null) };
/** 两条消息赶在同一个没建完的会话上：建会话的结果由测试放出来。 */
function onePendingSession() {
  let settle = null;
  const pending = new Promise((res) => { settle = res; });
  return { opts: { session: () => pending }, refuse: () => settle(null) };
}

test('发送：后端拒了建会话——输入框里的话和附件条放回去，不让人重打一遍', async () => {
  const r = chatRig('你好', [IMG], refused);
  r.send();
  await tick(); await tick();
  assert.equal(r.sends().length, 0, '没有会话：消息没地方发');
  assert.equal(r.input.value, '你好', '话放回输入框');
  assert.deepEqual(r.renders, ['a.png'], '附件条放回去并重画');
  assert.deepEqual(r.hg.atts, [IMG]);
});

test('发送：网络断了（建会话 / 发消息）——话和附件放回去', async () => {
  const noSession = chatRig('第一句', [IMG], { session: () => Promise.reject(new Error('网络断了')) });
  noSession.send();
  await tick();
  assert.equal(noSession.input.value, '第一句');
  assert.deepEqual(noSession.hg.atts, [IMG]);
  assert.equal(noSession.banners.length, 1);
  const noSend = chatRig('第二句', [IMG], { session: () => Promise.resolve('s1') });
  noSend.send();
  await tick();
  assert.equal(noSend.sends().length, 1, '建会话没失败：消息发出去了');
  await noSend.fx.fail(0, new Error('网络断了'));
  assert.equal(noSend.input.value, '第二句');
  assert.deepEqual(noSend.hg.atts, [IMG]);
  assert.equal(noSend.hg.busy, false, '空闲态照常清掉');
});

test('发送：后端拒了这条消息——放回去；回的是「正在回复」——排队，不放回', async () => {
  const r = chatRig('带图的话', [IMG], { session: () => Promise.resolve('s1') });
  r.send();
  await tick();
  await r.fx.reply(0, { ok: false, err: '会话已经关了' });
  assert.equal(r.input.value, '带图的话');
  assert.deepEqual(r.hg.atts, [IMG]);
  assert.equal(r.queued.length, 0);
  const q = chatRig('排队的话', [IMG], { session: () => Promise.resolve('s1') });
  q.send();
  await tick();
  await q.fx.reply(0, { ok: false, err: '正在回复' });
  assert.equal(q.input.value, '', '排队的不放回输入框');
  assert.deepEqual(q.queued, [{ text: '排队的话', images: ['D:/up/a.png'], files: [] }], '带着附件进了队列');
  assert.equal(q.hg.atts.length, 0);
  assert.equal(q.hg.busy, true, '后端真忙：同步置忙');
});

test('发送：两条消息赶在同一个没建完的会话上、一起没成——两条都放回去，接在后面，谁也不盖谁', async () => {
  const one = onePendingSession();
  const r = chatRig('第一句', [], one.opts);
  r.send();
  await tick();                                     // 第一条在等建会话，输入框已经取走
  r.input.value = '第二句';
  r.send();
  await tick();
  one.refuse();
  await tick(); await tick();
  assert.equal(r.input.value, '第一句\n第二句');
});

test('发送：泵与重发入口说「不用放回」——什么都不动', async () => {
  const r = chatRig('输入框里现成的字', [], refused);
  const p = r.dispatch('排队泵发的', [], [], false, [IMG]);
  await tick(); await tick();
  assert.equal(await p, false);
  assert.equal(r.input.value, '输入框里现成的字');
  assert.deepEqual(r.hg.atts, []);
  assert.equal(r.renders.length, 0);
});

test('发送：行首的 @ 等后端判定的这会儿又按了回车——不重复判、不重复发', async () => {
  const r = chatRig('@审核 看一下', [], { lead: true, direct: true, session: () => Promise.resolve('s1') });
  const first = r.send();
  const second = r.send();
  await tick();
  assert.equal(r.directs.length, 1, '同一句只判一次');
  r.directs[0](true);
  await Promise.all([first, second]);
  const after = chatRig('@审核 再看', [], { lead: true, direct: true, session: () => Promise.resolve('s1') });
  const a = after.send();
  await tick();
  after.directs[0](false);
  await a;
  assert.equal(after.sends().length, 1, '后端说不算直达：照常往下发，一次');
});

// ==================== 对照（变异）：把某一道保护拆掉，坏结果必须发生 ====================

const CMD_CATCH = '      } catch (e) { _cmdLibCache = null; }';
const CMD_GATE = '  if (!_cmdLibCache) {\n    showBanner(\'命令库还没加载成功';

test('对照（变异）：加载失败也缓存——之后再也不重拉，命令库一直是空的', async () => {
  const r = cmdRig(mutant(CMD, CMD_CATCH, '      } catch (e) { _cmdLibCache = []; }'));
  const p = r.loadCmdLib();
  await r.fx.fail(0, new Error('网络没就绪'));
  await p;
  await r.loadCmdLib();
  assert.equal(r.gets().length, 1, '变异体：失败被记成了「加载成功、库是空的」');
});

test('对照（变异）：没加载成功也让保存——一条新命令把磁盘上的整库盖掉', async () => {
  const r = cmdRig(mutant(CMD, CMD_GATE, '  if (false) {\n    showBanner(\'命令库还没加载成功'));
  const p = r.loadCmdLib();
  await r.fx.fail(0, new Error('网络没就绪'));
  await p;
  const saving = r.saveCmdLib([{ name: '新加的', cmd: 'ls' }]);
  assert.equal(r.posts().length, 1, '变异体：保存请求发出去了');
  await r.ok(1, [{ name: '新加的', cmd: 'ls' }]);
  assert.equal(await saving, true, '变异体：后端收到的整库只有这一条');
});

test('对照（变异）：改端口不等起的结果、也不看它成没成——起不来也说「已切换」', async () => {
  const src = mutant(TFTP,
    "    const j = await r.json();\n    if (!j || j.ok === false) throw new Error((j && j.msg) || '启动失败');\n", '');
  const r = tftpRig(src);
  r.setPort(80);
  const p = r.restart(80, 8081);
  await r.fx.reply(0, { ok: true });
  await r.fx.raw(1, { json: async () => ({ ok: false, msg: '端口被占用' }) });
  await outcome(p);
  assert.deepEqual(r.banners, [['HFS 端口已切换为 80']], '变异体：起不来也说切换成功');
});

test('对照（变异）：改端口起不来不退回端口——界面留着起不来的那个', async () => {
  const r = tftpRig(mutant(TFTP, '    _httpFilePort = back;\n', ''));
  r.setPort(80);
  const p = r.restart(80, 8081);
  await r.fx.reply(0, { ok: true });
  await r.fx.reply(1, { ok: false, msg: '端口被占用' });
  await p;
  assert.equal(r.port(), 80, '变异体：下次启动还是用这个起不来的端口');
});

test('对照（变异）：后端拒了建会话不放回——话和附件就这样没了', async () => {
  const src = mutant(CHAT, '    if (!sid) { undo(); return false; }', '    if (!sid) return false;');
  const r = chatRig('你好', [IMG], { src, session: () => Promise.resolve(null) });
  r.send();
  await tick(); await tick();
  assert.equal(r.input.value, '', '变异体：输入框空着');
  assert.deepEqual(r.hg.atts, [], '变异体：附件条也空了');
});

test('对照（变异）：放回的话直接盖进输入框——并发失败的后一条把前一条盖掉', async () => {
  const src = mutant(CHAT, "    if (text) _hgInput.value = _hgInput.value ? (_hgInput.value + '\\n' + text) : text;",
    '    if (text) _hgInput.value = text;');
  const one = onePendingSession();
  const r = chatRig('第一句', [], Object.assign({ src }, one.opts));
  r.send();
  await tick();
  r.input.value = '第二句';
  r.send();
  await tick();
  one.refuse();
  await tick(); await tick();
  assert.equal(r.input.value, '第二句', '变异体：第一句没了');
});

test('对照（变异）：直达判定期间不设防——同一句判了两次', async () => {
  const src = mutant(CHAT, '      if (_hgDirectAsking) return;\n', '');
  const r = chatRig('@审核 看一下', [], { src, lead: true, direct: true, session: () => Promise.resolve('s1') });
  const a = r.send();
  const b = r.send();
  await tick();
  assert.equal(r.directs.length, 2, '变异体：同一句送出去判了两次');
  r.directs[0](true); r.directs[1](true);
  await Promise.all([a, b]);
});

test('接线：三处的调用点与声明都在', () => {
  assert.ok(CMD.includes("if (!(await addCmdToLib(name, cmd))) return;   // 没存上：输入留着，不用重打"), '新增命令：没存上不清输入');
  assert.ok(CMD.includes('if (!(await saveCmdLib(lib))) return;   // 没存上：编辑框留着，改过的还在里面'), '编辑命令：没存上不关编辑框');
  assert.ok(TFTP.includes('        if (_tftpRunning) _hfsRestartOn(n, prev);'), '运行中改端口走「停了再起」');
  assert.equal(CHAT.split('_hgInput.value = text;').length - 1, 0, '放回输入框只走 _hgRestoreInput 一处');
  assert.equal(CHAT.split('_hgRestoreInput(text, atts)').length - 1, 2, '一处定义、一处调用');
  assert.ok(CHAT.includes('    dispatch(text, images, files, true, atts);'), '发送入口把清掉之前的附件交给派发');
});
