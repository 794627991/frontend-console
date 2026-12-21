// 三处「失败被当成成功 / 用户的东西无声丢失」的缺口，从真实源码里切出那一段、配上可控的假请求
// 真跑。断言只用可观察的行为，带变异对照。只依赖 Node 内置模块，不落盘。
//
//   命令库（term/cmd-lib.js）：加载失败一次就把「空」缓存下来——之后往里加一条再保存，是把磁盘上的
//     整库盖掉。失败不缓存、没加载成功不许保存、没存上不清输入
//   文件服务改端口（net/tftp-ctl.js）：运行中改端口要先停再起，起的结果没回来就提示「已切换」；起不来
//     按原端口把服务起回来——状态刷新之后，界面上的端口不许是没起成的那个
//   发送（harness/chatctl.js）：后端拒了建会话时输入框里的话和附件不放回去；行首 @ 等后端判定的
//     这会儿再按回车会把同一句再发一次
import test from 'node:test';
import assert from 'node:assert/strict';
import { web } from './helpers/load-web.mjs';
import { cut, fakeFetch, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const CMD = readWeb('term/cmd-lib.js');
const TFTP = readWeb('net/tftp-ctl.js');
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

/** 「运行中改端口」那一段，连同它的在途标记、失败后按原端口把服务起回来的那个函数。 */
function hfsPiece(src) {
  const fnAt = src.indexOf('async function _hfsRestartOn(port, back) {');
  assert.ok(fnAt >= 0, '找不到「停了再按新端口起」的函数');
  const a = src.lastIndexOf('let _hfsRestartBusy = false;', fnAt);   // 在途标记紧跟在函数前面
  assert.ok(a >= 0 && a < fnAt, '找不到改端口的在途标记');
  const b = src.indexOf('// 端口内联编辑', fnAt);
  assert.ok(b > fnAt, '找不到改端口那一段的收尾');
  return src.slice(a, b);
}

function tftpStoreStub(span) {
  const st = { portEditing: false };
  return { st, store: { get: () => st, set: (patch) => {
    Object.assign(st, patch);
    if ('httpPort' in patch) span.textContent = ' : ' + patch.httpPort;
  } } };
}
function tftpRig(src) {
  const fx = fakeFetch();
  const banners = [], span = { textContent: ' : 8081', dataset: {} };
  const { st, store: tftpStore } = tftpStoreStub(span);
  let refreshed = 0;
  const api = run(decl(src, /^let _httpFilePort = .*$/m) + '\n' + hfsPiece(src), {
    fetch: fx.fetch, showBanner: (...a) => banners.push(a), span, tftpStore,
    refreshTftp: () => { refreshed++; },
  }, 'return { restart: typeof _hfsRestartOn === "function" ? _hfsRestartOn : null, port: () => _httpFilePort,\n' +
    '  setPort: (n) => { _httpFilePort = n; tftpStore.set({ httpPort: n }); } };');
  return { ...api, fx, banners, span, st, refreshed: () => refreshed };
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
  await tick();
  assert.equal(busy.fx.queue.length, 3, '起不来：停都停了，按原端口再起一次');
  assert.equal(JSON.parse(busy.fx.queue[2].body).port, 8081);
  assert.deepEqual(busy.banners, [], '重起的结果还没回：先不说');
  await busy.fx.reply(2, { ok: true });
  await p;
  assert.deepEqual(busy.banners, [['HFS 端口切换失败：端口被占用，已退回 8081', 5000, true]], '不许说成「已切换」');
  assert.equal(busy.port(), 8081, '端口退回原值');
  assert.equal(busy.span.textContent, ' : 8081', '界面上的端口也摆正');
  assert.equal(busy.refreshed(), 1);
  const dead = tftpRig(TFTP);
  dead.setPort(80);
  const q = dead.restart(80, 8081);
  await dead.fx.fail(0, new Error('网络断了'));
  await dead.fx.reply(1, { ok: true });             // 停的请求没到后端：原端口的服务本来就在
  await q;
  assert.deepEqual(dead.banners, [['HFS 端口切换失败：网络断了，已退回 8081', 5000, true]]);
  assert.equal(dead.port(), 8081);
  assert.equal(dead.span.textContent, ' : 8081');
});

/** 假的文件服务后端：端口在 busy 里就起不来。poison 为真时模仿「绑定之前就记下了端口」的后端。 */
function hfsBackend(busy, poison) {
  const st = { port: 8081, running: true, calls: [] };
  const handle = (url, body) => {
    if (url === '/api/httpfile/stop') { st.running = false; return { ok: true }; }
    if (url === '/api/httpfile/start') {
      const port = JSON.parse(body).port;
      st.calls.push(port);
      if (busy.includes(port)) { if (poison) st.port = port; return { ok: false, msg: '端口 ' + port + ' 占用' }; }
      st.port = port; st.running = true;
      return { ok: true, msg: 'ok', running: true, port };
    }
    return { ok: true, port: st.port, running: st.running };     // status
  };
  // 请求一发出后端就处理了：不等被测代码读不读响应体（停服务那一行就不读）
  const fetch = (url, opts) => {
    const payload = handle(url, opts && opts.body);
    return Promise.resolve({ json: async () => payload });
  };
  return { st, fetch };
}

/** 连「状态刷新时盖写端口显示」那一行一起跑：改完之后界面上显示几，最终由它说了算。 */
function hfsShowRig(src, backend) {
  const line = cut(src, "      if (hj.ok && !tftpStore.get().portEditing && !_hfsRestartBusy)", "\n");
  const span = { textContent: ' : 8081', dataset: {} };
  const banners = [];
  const { st, store: tftpStore } = tftpStoreStub(span);
  let api;
  api = run(decl(src, /^let _httpFilePort = .*$/m) + '\n' + hfsPiece(src) + '\n' +
    "async function _refreshShow() {\n  const hr = await fetch('/api/httpfile/status');\n  const hj = await hr.json();\n" +
    line + '\n}\n', {
    fetch: backend.fetch, showBanner: (...a) => banners.push(a), tftpStore, refreshTftp: () => api.show(),
  }, 'return { restart: _hfsRestartOn, port: () => _httpFilePort, show: _refreshShow,\n' +
    '  setPort: (n) => { _httpFilePort = n; tftpStore.set({ httpPort: n }); } };');
  return { ...api, span, banners, st };
}

test('改端口起不来：按原端口把服务起回来——状态刷新之后，界面上的端口与变量对得上', async () => {
  const be = hfsBackend([9090], true);            // 起失败时把端口记坏了的后端：前端也得收得住
  const r = hfsShowRig(TFTP, be);
  r.setPort(9090);                                  // 调用方先把端口改好、界面摆好
  await r.restart(9090, 8081);
  await tick();                                   // 状态刷新是另起的一趟：等它走完再看界面
  assert.deepEqual(be.st.calls, [9090, 8081], '新端口起不来：按原端口又起了一次');
  assert.equal(be.st.running, true, '服务没有停在那儿');
  assert.equal(r.port(), 8081);
  assert.equal(r.span.textContent, ' : 8081', '状态刷新之后界面上还是原端口，不是没起成的那个');
  assert.deepEqual(r.banners, [['HFS 端口切换失败：端口 9090 占用，已退回 8081', 5000, true]]);
});

test('改端口起不来时那一格正在编辑——不动它：变量照退回，编辑结束后那一拍刷新再把数字摆正', async () => {
  // 提交之后、这条链收尾之前，用户又点开了那一格。重写它会把输入框连同没敲完的端口一起清掉，
  // 失焦又把半成品当成一次提交
  const be = hfsBackend([9090], true);
  const r = hfsShowRig(TFTP, be);
  r.setPort(9090);
  const p = r.restart(9090, 8081);
  r.st.portEditing = true;                         // 链刚发出请求就点开了：早于它任何一步收尾
  r.span.textContent = '';                         // 编辑中这一格里装的是输入框，不是数字
  await p;
  await tick();                                   // 状态刷新是另起的一趟：等它走完再看
  assert.equal(r.port(), 8081, '变量照退回');
  assert.deepEqual(be.st.calls, [9090, 8081], '服务照样按原端口起回来');
  assert.equal(r.span.textContent, '', '正在编辑：这一格没被重写');
  assert.equal(r.st.portEditing, true, '编辑态没被动过');
  r.st.portEditing = false;                        // 编辑结束
  await r.show(); await tick();
  assert.equal(r.span.textContent, ' : 8081', '之后的状态刷新把数字摆正');
});

test('对照（变异）：改端口起不来时不看编辑态——正在输入的那一格被重写', async () => {
  const bad = mutant(TFTP, "    if (!tftpStore.get().portEditing) tftpStore.set({ httpPort: _httpFilePort });",
    "    tftpStore.set({ httpPort: _httpFilePort });");
  const be = hfsBackend([9090], true);
  const r = hfsShowRig(bad, be);
  r.setPort(9090);
  const p = r.restart(9090, 8081);
  r.st.portEditing = true;
  r.span.textContent = '';
  await p;
  await tick();
  assert.equal(r.span.textContent, ' : 8081', '变异体：编辑中的那一格被重写了');
});

/** 端口内联编辑的收尾函数，从真实源码里切出来真跑。shown 是进编辑时那一格显示的数字。 */
function portEditRig(src, value, port, shown) {
  const body = cut(src, 'function finishPortEdit(apply, raw) {', '\n}\n');
  const banners = [], calls = [];
  const span = { textContent: '', dataset: {} };
  const { st, store: tftpStore } = tftpStoreStub(span);
  st.portEditing = true; st.portEditOld = String(shown);
  const api = run('let _httpFilePort = ' + JSON.stringify(port) + '; const _tftpRunning = true;\n' + body, {
    span, tftpStore, showBanner: (...a) => banners.push(a),
    // 真的 _hfsRestartOn 是 async 函数：收尾处直接在它的返回值上接拒绝
    _hfsRestartOn: (n, back) => { calls.push([n, back]); return Promise.resolve(); },
  }, 'return { finish: (apply) => finishPortEdit(apply, ' + JSON.stringify(String(value)) + ') };');
  return { finish: api.finish, span, banners, calls, st };
}

test('端口编辑收尾：取消、无效、没改——显示回到变量里的现行端口；改了才切', () => {
  const esc = portEditRig(TFTP, '9090', 8081, '9090');
  esc.finish(false);
  assert.equal(esc.span.textContent, ' : 8081', '取消：显示的是现行端口，不是进编辑时看到的那个');
  assert.deepEqual(esc.calls, []);
  const badNo = portEditRig(TFTP, '70000', 8081, '8081');
  badNo.finish(true);
  assert.deepEqual(badNo.banners, [['端口号无效（1-65535）', 4000, true]]);
  assert.equal(badNo.span.textContent, ' : 8081');
  const same = portEditRig(TFTP, '8081', 8081, '8081');
  same.finish(true);
  assert.deepEqual(same.calls, [], '没改：不切');
  assert.equal(same.span.textContent, ' : 8081');
  const ok = portEditRig(TFTP, '9090', 8081, '8081');
  ok.finish(true);
  assert.deepEqual(ok.calls, [[9090, 8081]], '改了：按新端口切，退回端口是提交前的那个');
  assert.equal(ok.span.textContent, ' : 9090');
  ok.finish(true);
  assert.equal(ok.calls.length, 1, '再收尾一次不作数');
  assert.equal(ok.st.portEditing, false, '编辑态清掉');
});

test('端口编辑期间链失败退回了：原样回车是「再试一次」，不是「没改」', () => {
  const again = portEditRig(TFTP, '9090', 8081, '9090');     // 进编辑时看到 9090，这会儿变量已退回 8081
  again.finish(true);
  assert.deepEqual(again.calls, [[9090, 8081]], '输入框里的不等于现行端口：照样提交');
});

test('对照（变异）：比的是进编辑时显示的端口——链失败退回后原样回车被当成「没改」，再试一次试不了', () => {
  const bad = mutant(TFTP, '  if (apply && v && v !== String(_httpFilePort)) {',
    '  if (apply && v && v !== String(st.portEditOld)) {');
  const again = portEditRig(bad, '9090', 8081, '9090');
  again.finish(true);
  assert.deepEqual(again.calls, [], '变异体：没提交');
  assert.equal(again.span.textContent, ' : 8081', '变异体：显示退回现行端口，用户想切的端口就这样没了');
});

test('改端口起不来、原端口也起不回来——说清楚文件服务已经停了', async () => {
  const be = hfsBackend([9090, 8081], false);
  const r = hfsShowRig(TFTP, be);
  r.setPort(9090);
  await r.restart(9090, 8081);
  await tick();                                   // 状态刷新是另起的一趟：等它走完再看界面
  assert.deepEqual(be.st.calls, [9090, 8081]);
  assert.equal(be.st.running, false);
  assert.deepEqual(r.banners, [['HFS 端口切换失败：端口 9090 占用，按端口 8081 重起也没起来（端口 8081 占用）：文件服务已停，请重新启动', 5000, true]]);
  assert.equal(r.span.textContent, ' : 8081');
});

test('改端口在途时又改了一次——两次的停与起不交错：前一条链收尾后，按最后改的那个再切一次', async () => {
  const r = tftpRig(TFTP);
  r.setPort(9090);
  const first = r.restart(9090, 8081);
  r.setPort(7070);                                  // 第一条链还在途，又改了一次
  const second = r.restart(7070, 9090);
  await second;
  assert.deepEqual(r.fx.queue.map((q) => q.url), ['/api/httpfile/stop'], '在途：第二条链不并发发请求');
  await r.fx.reply(0, { ok: true });
  assert.equal(JSON.parse(r.fx.queue[1].body).port, 9090, '前一条链照自己的目标走完');
  await r.fx.reply(1, { ok: true });
  await tick(); await tick();
  assert.deepEqual(r.fx.queue.slice(2).map((q) => q.url), ['/api/httpfile/stop'],
    '前一条收尾了，排着的那一次接着做（先停）');
  await r.fx.reply(2, { ok: true });
  assert.equal(r.fx.queue.length, 4, '停了才起');
  assert.equal(JSON.parse(r.fx.queue[3].body).port, 7070);
  await r.fx.reply(3, { ok: true });
  await first;
  assert.deepEqual(r.banners.map((b) => b[0]), ['HFS 端口已切换为 9090', 'HFS 端口已切换为 7070'], '两次各说各的，说的都是真的');
  assert.equal(r.port(), 7070);
});

test('改端口在途时又改了一次、前一次没起成——服务先按原端口起回来，端口与界面停在用户最后改的那个，随后再切', async () => {
  const r = tftpRig(TFTP);
  r.setPort(9090);
  const first = r.restart(9090, 8081);
  r.setPort(7070);
  r.restart(7070, 9090);
  await r.fx.reply(0, { ok: true });
  await r.fx.reply(1, { ok: false, msg: '端口 9090 占用' });
  await tick();
  assert.equal(JSON.parse(r.fx.queue[2].body).port, 8081, '起不来：按原端口把服务起回来');
  assert.equal(r.port(), 7070, '排着的那一次才是用户现在要的：变量不退回改之前的');
  assert.equal(r.span.textContent, ' : 7070');
  await r.fx.reply(2, { ok: true });
  await tick(); await tick();
  assert.deepEqual(r.banners.map((b) => b[0]), ['HFS 端口切换失败：端口 9090 占用，先退回 8081，接着改往 7070'],
    '这一条说清两件事：此刻服务在原端口、还要接着往 7070 切——界面上显示的是 7070');
  assert.deepEqual(r.fx.queue.slice(3).map((q) => q.url), ['/api/httpfile/stop'], '接着做排着的那一次（先停）');
  await r.fx.reply(3, { ok: true });
  assert.equal(JSON.parse(r.fx.queue[4].body).port, 7070);
  await r.fx.reply(4, { ok: true });
  await first;
  assert.equal(r.banners[1][0], 'HFS 端口已切换为 7070');
  assert.equal(r.port(), 7070);
});

test('改端口在途时又改、两次都没起成——每次都按服务最后一次在听的端口起回来，不是没起来过的中间那个', async () => {
  const be = hfsBackend([9090, 7070], false);
  const r = hfsShowRig(TFTP, be);
  r.setPort(9090);
  const first = r.restart(9090, 8081);
  r.setPort(7070);
  r.restart(7070, 9090);                             // 调用方给的「退回端口」是 9090：它从没起来过
  await first;
  await tick();                                   // 状态刷新是另起的一趟：等它走完再看界面
  assert.deepEqual(be.st.calls, [9090, 8081, 7070, 8081], '两次都没起成：两次都按原端口起回来');
  assert.equal(be.st.running, true, '服务没有停在坏端口上');
  assert.equal(r.port(), 8081);
  assert.deepEqual(r.banners.map((b) => b[0]), [
    'HFS 端口切换失败：端口 9090 占用，先退回 8081，接着改往 7070',
    'HFS 端口切换失败：端口 7070 占用，已退回 8081']);
  assert.equal(r.span.textContent, ' : 8081');
});

test('改端口在途时又改、中间那一次起成了、最后那次没起成——按起成的那个起回来，端口也停在它上面', async () => {
  const be = hfsBackend([7070], false);
  const r = hfsShowRig(TFTP, be);
  r.setPort(9090);
  const first = r.restart(9090, 8081);
  r.setPort(7070);
  r.restart(7070, 9090);
  await first;
  await tick();                                   // 状态刷新是另起的一趟：等它走完再看界面
  assert.deepEqual(be.st.calls, [9090, 7070, 9090], '9090 起成了：它就是服务最后一次在听的端口，按它起回来');
  assert.equal(be.st.running, true);
  assert.equal(r.port(), 9090);
  assert.deepEqual(r.banners.map((b) => b[0]), ['HFS 端口已切换为 9090', 'HFS 端口切换失败：端口 7070 占用，已退回 9090']);
});

test('对照（变异）：排着的那一次带着调用方给的「退回端口」——两次都没起成时按没起来过的中间端口起回来，服务停在坏端口上', async () => {
  // 变异体 = 退回端口跟着调用方走：链在途时调用方给的 back 是上一次的目标端口
  let bad = TFTP;
  for (const [from, to] of [
    ['if (_hfsRestartBusy) { _hfsRestartWant = { port }; return; }', 'if (_hfsRestartBusy) { _hfsRestartWant = { port, back }; return; }'],
    ['await _hfsRestartChain(port);', 'await _hfsRestartChain(port, back);'],
    ['await _hfsRestartChain(want.port);', 'await _hfsRestartChain(want.port, want.back);'],
    ['async function _hfsRestartChain(port) {', 'async function _hfsRestartChain(port, back) {'],
    ['_httpFilePort = stay ? stay.port : _hfsRestartSafe;', '_httpFilePort = stay ? stay.port : back;'],
    ['await _hfsBackOn(_hfsRestartSafe, e, stay ? stay.port : 0);', 'await _hfsBackOn(back, e, stay ? stay.port : 0);'],
  ]) bad = mutant(bad, from, to);
  const be = hfsBackend([9090, 7070], false);
  const r = hfsShowRig(bad, be);
  r.setPort(9090);
  const first = r.restart(9090, 8081);
  r.setPort(7070);
  r.restart(7070, 9090);
  await first;
  await tick();
  assert.deepEqual(be.st.calls, [9090, 8081, 7070, 9090], '变异体：第二次按 9090 起回来——它从没起来过');
  assert.equal(be.st.running, false, '变异体：服务停了');
  assert.equal(r.port(), 9090, '变异体：端口停在坏的那个上，下次启动还是起不来');
  assert.equal(r.banners[r.banners.length - 1][0], 'HFS 端口切换失败：端口 7070 占用，按端口 9090 重起也没起来（端口 9090 占用）：文件服务已停，请重新启动',
    '变异体：说「已退回 9090」是假的——它也起不来');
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
  const input = { value: text, style: {}, scrollHeight: 60 };
  const overlays = [];                                // 高亮层每次重画时的全文
  const hg = { sid: o.sid === undefined ? 's1' : o.sid, busy: false, attsBy: {}, quote: null };
  // 附件条看着界面状态里的 atts 画（composer/upper.jsx）：每换一份记下换成了什么——相当于「附件条重画了什么」
  const renders = [];
  let attsNow = (atts || []).slice();
  Object.defineProperty(hg, 'atts', { enumerable: true, get: () => attsNow,
    set: (v) => { attsNow = v; renders.push(v.map((a) => a.name).join(',')); } });
  const src = o.src || CHAT;
  const heads = [src.includes('  function _hgRestoreInput(text, atts, sid) {')
    ? '  function _hgRestoreInput(text, atts, sid) {' : '  function _hgRestoreInput(text, atts) {',
    '  function sendRefusedByTeam(sid) {', '  async function send() {'];
  const fns = decl(src, /^  let _hgDirectAsking = .*$/m) + '\n' +
    heads.filter((h) => src.includes(h)).map((h) => cut(src, h, '\n  }\n')).join('\n') + '\n' +
    cut(src, src.includes('restoreInput, atts) {') ? '  async function dispatch(text, images, files, restoreInput, atts) {'
      : '  async function dispatch(text, images, files, restoreInput) {', '\n  }\n');
  const api = run(fns, {
    _HG: hg, _hgInput: input, fetch: fx.fetch, showBanner: (...a) => banners.push(a),
    ensureSession: () => o.session(),
    _hgHistAppend: (sid, t) => { hist.push(t); },
    setBusy: (v) => { hg.busy = v; },
    V4Main: { newCmd: () => 'c1', markPending() {} }, _hgRollbackTurn() {},
    queuePush: (item) => { queued.push(item); }, refreshSessions() {},
    attsUploading: () => false, attsUploaded: () => Promise.resolve(),
    clearAtts: () => { hg.atts = []; },
    renderOverlay: (t) => overlays.push(t), teamOf: () => ({ role: o.lead ? 'lead' : 'none' }), TEAM_MEMBER_NO_SEND: 'x',
    mayDirect: () => !!o.direct, quoteHead: () => '', setQuote() {},
    HG_SLASH: [], HG_SLASH_DEAD: [], execSlash() {},
    sendDirect: () => {                             // directThrows：只有下一趟判定抛，之后的照常挂起
      const e = o.directThrows; o.directThrows = null;
      return e ? Promise.reject(e) : new Promise((resolve) => { directs.push(resolve); });
    },
  }, 'return { send, dispatch };');
  return { ...api, fx, banners, queued, hist, directs, input, hg, renders, overlays,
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
  assert.deepEqual(r.renders.filter(Boolean), ['a.png'], '附件的数据换成含这张图的一份（附件条看着它画）');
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

test('发送：话放回输入框时高亮层与高度一起回来——发送那一刻清掉的都还原', async () => {
  const r = chatRig('看一下 D:/src/a.js', [], refused);
  r.send();
  await tick(); await tick();
  assert.equal(r.input.value, '看一下 D:/src/a.js');
  assert.deepEqual(r.overlays, ['', '看一下 D:/src/a.js'], '发送时清空高亮层，放回时按放回后的全文重画');
  assert.equal(r.input.style.height, '60px', '高度按放回后的文字重量');
});

test('发送：话放回输入框时会话页正藏着（量不到文字的高度）——不把输入框压成 0', async () => {
  const r = chatRig('藏着的页面', [], refused);
  r.input.scrollHeight = 0;                          // 标签页藏着：容器量出来是 0
  r.send();
  await tick(); await tick();
  assert.equal(r.input.value, '藏着的页面', '文字照旧放回');
  assert.equal(r.input.style.height, 'auto', '高度没被钉成 0：发送那一刻设的留着，一打字它自己重算');
});

test('对照（变异）：放回时不管量不量得到文字的高度——藏着的页面里输入框被压成 0', async () => {
  const src = mutant(CHAT, '      const h = _hgInput.scrollHeight;\n      if (h > 0) {', '      const h = _hgInput.scrollHeight;\n      if (true) {');
  const r = chatRig('藏着的页面', [], Object.assign({ src }, refused));
  r.input.scrollHeight = 0;
  r.send();
  await tick(); await tick();
  assert.equal(r.input.style.height, '0px', '变异体：切回去输入框是一条线');
});

test('发送：等结果的这会儿切走了会话——附件回到原来那个会话的暂存，不落进眼前这个会话', async () => {
  const r = chatRig('带图的话', [IMG], { session: () => Promise.resolve('s1') });
  r.send();
  await tick();
  r.hg.sid = 's2'; r.hg.atts = [];                    // 切到别的会话：眼前是这个会话自己的（空）附件条
  await r.fx.reply(0, { ok: false, err: '会话已经关了' });
  assert.deepEqual(r.hg.atts, [], '眼前这个会话的附件条不多出一张图');
  assert.deepEqual(r.hg.attsBy.s1, [IMG], '回到发起时的那个会话名下：切回去还在');
  assert.deepEqual(r.renders.filter(Boolean), [], '没有把图换到眼前这个会话的附件上');
  assert.equal(r.input.value, '带图的话', '文字照旧放回输入框（输入框的文字本来就跟着输入框走）');
});

test('发送：泵与重发入口说「不用放回」——什么都不动', async () => {
  const r = chatRig('输入框里现成的字', [], refused);
  const p = r.dispatch('排队泵发的', [], [], false, [IMG]);
  await tick(); await tick();
  assert.equal(await p, false);
  assert.equal(r.input.value, '输入框里现成的字');
  assert.deepEqual(r.hg.atts, []);
  assert.equal(r.renders.filter(Boolean).length, 0);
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

test('发送：判定 @ 直达的那一趟抛了异常——在途标记照样复位（下一次回车不会被永久挡住），异常交给调用方', async () => {
  const boom = new Error('判定的请求拼不出来');
  const r = chatRig('@审核 看一下', [], { lead: true, direct: true, session: () => Promise.resolve('s1'), directThrows: boom });
  const blew = assert.rejects(r.send(), (e) => e === boom);   // 先挂上：它注定要抛
  await blew;
  r.send();                                                    // 再按一次回车
  await tick();
  assert.equal(r.directs.length, 1, '在途标记已经复位：这一下照常去判定');
  r.directs[0](false);
  await tick();
  assert.equal(r.sends().length, 1, '照常往下发');
});

test('对照（变异）：判定抛了异常就不复位在途标记——之后按回车永远没反应', async () => {
  const boom = new Error('判定的请求拼不出来');
  const src = mutant(CHAT, '      try { direct = await sendDirect(text); } finally { _hgDirectAsking = false; }',
                     '      direct = await sendDirect(text); _hgDirectAsking = false;');
  const r = chatRig('@审核 看一下', [], { src, lead: true, direct: true, session: () => Promise.resolve('s1'), directThrows: boom });
  const blew = assert.rejects(r.send());
  await blew;
  r.send();
  r.send();
  await tick();
  assert.equal(r.directs.length, 0, '变异体：标记卡在「在途」，回车再也不去判定');
  assert.equal(r.sends().length, 0, '变异体：也不往下发');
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
  const r = tftpRig(mutant(TFTP, '    _httpFilePort = stay ? stay.port : _hfsRestartSafe;\n', ''));
  r.setPort(80);
  const p = r.restart(80, 8081);
  await r.fx.reply(0, { ok: true });
  await r.fx.reply(1, { ok: false, msg: '端口被占用' });
  await r.fx.reply(2, { ok: true });
  await p;
  assert.equal(r.port(), 80, '变异体：下次启动还是用这个起不来的端口');
});

test('对照（变异）：改端口起不来不把服务起回来——状态刷新之后，界面显示成没起成的那个端口', async () => {
  const be = hfsBackend([9090], true);
  const r = hfsShowRig(mutant(TFTP, '    await _hfsBackOn(_hfsRestartSafe, e, stay ? stay.port : 0);\n', ''), be);
  r.setPort(9090);
  await r.restart(9090, 8081);
  await tick();                                   // 状态刷新是另起的一趟：等它走完再看界面
  assert.deepEqual(be.st.calls, [9090], '变异体：没有按原端口重起，服务停着');
  assert.equal(be.st.running, false);
  assert.equal(r.port(), 8081);
  assert.equal(r.span.textContent, ' : 9090', '变异体：变量是原端口，界面显示的是没起成的那个');
});

test('对照（变异）：两条「停了再起」的链并发——后端对「已在运行」回成功，横幅说的端口和实际监听的对不上', async () => {
  const QUEUE = '  if (_hfsRestartBusy) { _hfsRestartWant = { port }; return; }\n';
  const r = tftpRig(mutant(TFTP, QUEUE, ''));
  r.setPort(9090);
  const p1 = r.restart(9090, 8081);
  r.setPort(7070);
  const p2 = r.restart(7070, 9090);
  assert.deepEqual(r.fx.queue.map((q) => q.url), ['/api/httpfile/stop', '/api/httpfile/stop'], '变异体：两条链各停各的');
  // 两趟的停都先到，起乱序：7070 那趟先到（服务起在 7070）、9090 那趟后到（后端：已在运行，照回成功）
  await r.fx.reply(0, { ok: true });
  await r.fx.reply(1, { ok: true });
  assert.deepEqual(r.fx.queue.slice(2).map((q) => JSON.parse(q.body).port), [9090, 7070]);
  await r.fx.reply(3, { ok: true, msg: 'ok', port: 7070 });
  await r.fx.reply(2, { ok: true, msg: 'HTTP 下载已在运行，端口 7070' });
  await Promise.all([p1, p2]);
  assert.ok(r.banners.some((b) => b[0] === 'HFS 端口已切换为 9090'),
    '变异体：说「已切换为 9090」，实际监听的是 7070');
});

test('对照（变异）：前一次没起成时不看排着的那一次——端口与界面被退回改之前的，最后切成的那个对不上', async () => {
  const r = tftpRig(mutant(TFTP, '    _httpFilePort = stay ? stay.port : _hfsRestartSafe;\n', '    _httpFilePort = _hfsRestartSafe;\n'));
  r.setPort(9090);
  const first = r.restart(9090, 8081);
  r.setPort(7070);
  r.restart(7070, 9090);
  await r.fx.reply(0, { ok: true });
  await r.fx.reply(1, { ok: false, msg: '端口 9090 占用' });
  await r.fx.reply(2, { ok: true });
  await tick(); await tick();
  await r.fx.reply(3, { ok: true });
  await r.fx.reply(4, { ok: true });
  await first;
  assert.equal(r.banners[r.banners.length - 1][0], 'HFS 端口已切换为 7070', '服务最后切到了 7070');
  assert.equal(r.port(), 8081, '变异体：变量停在改之前的 8081——下次启停用错端口');
  assert.equal(r.span.textContent, ' : 8081', '变异体：界面也退回了改之前的');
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
  const src = mutant(CHAT, "      _hgInput.value = _hgInput.value ? (_hgInput.value + '\\n' + text) : text;",
    '      _hgInput.value = text;');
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

test('对照（变异）：放回的话不重画高亮层——@ 引用的底色从此消失，直到下一次击键', async () => {
  const src = mutant(CHAT,
    "      renderOverlay(_hgInput.value, teamOf(_HG.sessions, _HG.sid));\n    }\n    if (atts && atts.length) {",
    "    }\n    if (atts && atts.length) {");
  const r = chatRig('看一下 D:/src/a.js', [], { src, session: () => Promise.resolve(null) });
  r.send();
  await tick(); await tick();
  assert.equal(r.input.value, '看一下 D:/src/a.js', '变异体：文字倒是放回来了');
  assert.deepEqual(r.overlays, [''], '变异体：高亮层停在发送时清空的那个样子');
});

test('对照（变异）：切走了会话也把附件放回眼前——被这个会话的下一条消息带走', async () => {
  const src = mutant(CHAT,
    '      if (sid && sid !== _HG.sid) _HG.attsBy[sid] = atts.concat(_HG.attsBy[sid] || []);\n      else _HG.atts = atts.concat(_HG.atts);',
    '      _HG.atts = atts.concat(_HG.atts);');
  const r = chatRig('带图的话', [IMG], { src, session: () => Promise.resolve('s1') });
  r.send();
  await tick();
  r.hg.sid = 's2'; r.hg.atts = [];
  await r.fx.reply(0, { ok: false, err: '会话已经关了' });
  assert.deepEqual(r.hg.atts, [IMG], '变异体：图落进了另一个会话的附件条');
  assert.equal(r.hg.attsBy.s1, undefined);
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
  assert.ok(TFTP.includes('if (_tftpRunning) _hfsRestartOn(n, prev).catch(() => {});'), '运行中改端口走「停了再起」，链冒出的异常有人接');
  assert.equal(CHAT.split('_hgInput.value = text;').length - 1, 0, '放回输入框只走 _hgRestoreInput 一处');
  assert.equal(CHAT.split('_hgRestoreInput(text, atts, sid)').length - 1, 2, '一处定义、一处调用');
  assert.ok(CHAT.includes('    dispatch(text, images, files, true, atts);'), '发送入口把清掉之前的附件交给派发');
});
