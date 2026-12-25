// 终端域的接线自测（web/js/term/sidebar.jsx 的关闭入口 / 行数回写 / 行快照 / 四条建连，
// web/js/term/terminal-core.js 的建终端收尾 / xterm 按键处理 / 建连结果未定的终端）：从源码切出
// 那一段，配上假的连接表、假的界面元素真跑。读的是 .jsx 源，不看转译产物。
//
// 钉的是：
//   · 关终端时共用流的登记一定撤销——连接表里没有这个连接（建终端那一步抛过异常）也一样；
//     建终端的收尾抛出时自己先把登记撤回再抛——都带对照；
//   · 侧栏换了新快照之后行数文本再写一遍：行数变了又恰好回到原值时 React 不碰那个节点；
//   · 侧栏 harness 行的工作目录名过转义；
//   · 四条建连不等建连：接口回「连接中」就把终端建出来，连接代次与取消令牌交给它，结果回来
//     才记最近打开 / 收掉没建成的终端——带对照；
//   · 等建连结果的终端（用户要求「ssh等不能有上限，不能让我链接阻塞」）：结果从状态帧或结果
//     查询来，只结算一次；旧连接的迟到结果按代次丢；到点 / 点取消 / 终端被关都告诉后端别建了
//     ——带对照；
//   · xterm 的按键处理：Ctrl+Break / Ctrl+Shift+Pause 吞掉并发 BREAK、排在按键扩展之前，
//     Ctrl+C 有选中才复制，遮罩可见时 R 触发重连，Ctrl+= / - / 0 调字号——带对照。
// 只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import { cut, mutant, readWeb, run, tick } from './helpers/async-rig.mjs';

const SIDEBAR = readWeb('term/sidebar.jsx');
const TCORE = readWeb('term/terminal-core.js');

/** 从函数头切到同一个缩进的右花括号。 */
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, '源码里找不到 ' + head);
  const indent = ' '.repeat(a - (src.lastIndexOf('\n', a) + 1));
  const end = '\n' + indent + '}\n';
  const b = src.indexOf(end, a);
  assert.ok(b > a, head + ' 的结尾找不到');
  return src.slice(a, b + end.length);
}

// ---- 关终端：共用流的登记一定撤销 ----

const CLOSE = cutFn(SIDEBAR, 'function closeConnection(portId)');

/** 跑一遍 closeConnection：withConn 为假时连接表里没有这个连接。返回调用记录。 */
function closeRun(src, withConn) {
  const pid = 'ssh:h1:22';
  const conns = {};
  if (withConn) conns[pid] = { portId: pid, tab: { remove() {} }, wrap: { remove() {} } };
  const calls = [];
  const close = run(src, {
    connections: conns,
    fetch: (url, opts) => { calls.push(['fetch', String(url), JSON.parse(opts.body).port_id]); return Promise.resolve({}); },
    runTabDisposed: (c) => calls.push(['disposed', c.portId]),
    removeConn: (c) => { calls.push(['removeConn', c.portId]); delete conns[c.portId]; },
    closeTermStreamIfIdle: (p) => calls.push(['termIdle', p]),
    sortKeyFn: () => [0, 'a'], takeTabBack: () => null, activePortId: '别的标签',
    switchTab() {}, set_activePortId() {}, termArea: {}, refreshSidebar() {}, refreshGlobalStatus() {},
    tabClose: (p) => calls.push(['tabClose', p]),
  }, 'return closeConnection;');
  close(pid);
  return calls;
}

test('关终端：先通知、拆 DOM、出册，再告诉共用流这个 portId 关了；后端也断开', () => {
  const calls = closeRun(CLOSE, true);
  assert.deepEqual(calls.map((c) => c[0]), ['fetch', 'disposed', 'removeConn', 'termIdle'], '次序：出册之后才关流');
  assert.deepEqual(calls[0], ['fetch', '/api/disconnect', 'ssh:h1:22']);
  assert.deepEqual(calls[3], ['termIdle', 'ssh:h1:22']);
});

test('关终端：连接表里没有这个连接时，共用流的登记照样撤销（建终端那一步抛过异常的残留）', () => {
  const calls = closeRun(CLOSE, false);
  assert.deepEqual(calls, [['fetch', '/api/disconnect', 'ssh:h1:22'], ['termIdle', 'ssh:h1:22']],
    '没有连接可拆，但后端要断、流登记要撤');
});

test('对照（变异）：关流的调用放回「有连接」那个分支里——连接表里没有它时登记撤不掉', () => {
  const inner = '    removeConn(conn);\n  }\n';
  const bad = mutant(mutant(CLOSE,
    '  closeTermStreamIfIdle(portId);\n', ''),
    inner, '    removeConn(conn);\n    closeTermStreamIfIdle(portId);\n  }\n');
  assert.deepEqual(closeRun(bad, true).filter((c) => c[0] === 'termIdle'), [['termIdle', 'ssh:h1:22']], '有连接时两种写法一样');
  assert.deepEqual(closeRun(bad, false).filter((c) => c[0] === 'termIdle'), [], '变异体：没连接时登记留下——上一条断言不是恒真');
});

// ---- 建终端的收尾：抛出时先把流登记撤回 ----

const AFTER = cutFn(TCORE, 'function _termAfterStream(conn, portId) {');

function afterRun(src, throwsAt, connOverride) {
  const calls = [];
  const step = (name) => () => { calls.push(name); if (throwsAt === name) throw new Error(name + ' 炸了'); };
  const cleared = [];
  const fn = run(src, {
    runTermInit: step('init'), loadBuffer: step('buffer'),
    closeTermStreamIfIdle: (p) => calls.push(['termIdle', p]),
    runTabDisposed: (c) => { if (connOverride !== undefined) calls.push(['disposed', c]); },
    clearInterval: (id) => { cleared.push(['interval', id]); },
    clearTimeout: (id) => { cleared.push(['timeout', id]); },
  }, 'return _termAfterStream;');
  let err = null;
  const conn = connOverride === undefined ? {} : connOverride;
  if (connOverride !== undefined) {
    conn._shellUnmount = () => calls.push('unmount');
    conn.tab = { remove: () => calls.push('tab.remove') };
    conn.wrap = { remove: () => calls.push('wrap.remove') };
    conn._sb = { timer: 42 };
    conn._resizeTimer = 77;
    conn._webgl = { dispose: () => calls.push('webgl.dispose') };
    conn.term = { dispose: () => calls.push('term.dispose') };
  }
  try { fn(conn, 'p1'); } catch (e) { err = e; }
  return { calls, err, cleared, conn };
}

test('建终端的收尾：扩展接线在前、加载历史在后；都不抛时不碰共用流', () => {
  const r = afterRun(AFTER, null);
  assert.equal(r.err, null);
  assert.deepEqual(r.calls, ['init', 'buffer']);
});

test('建终端的收尾：哪一步抛了都先把流登记撤回，再把异常原样抛出', () => {
  for (const at of ['init', 'buffer']) {
    const r = afterRun(AFTER, at);
    assert.equal(r.err && r.err.message, at + ' 炸了', '异常原样抛出：' + at);
    assert.deepEqual(r.calls[r.calls.length - 1], ['termIdle', 'p1'], '抛出之后撤回登记：' + at);
  }
});

test('对照（变异）：收尾抛了不撤登记——残留的登记没有任何入口能撤', () => {
  const bad = mutant(AFTER, '    closeTermStreamIfIdle(portId);\n', '');
  const r = afterRun(bad, 'init');
  assert.ok(r.err, '变异体照样抛');
  assert.deepEqual(r.calls, ['init'], '变异体：流登记留着');
});

test('建终端的收尾：抛错回滚把壳、DOM、定时器、xterm/WebGL 资源与销毁通知都收掉（不留空转与空壳）', () => {
  const r = afterRun(AFTER, 'init', {});
  assert.equal(r.err && r.err.message, 'init 炸了', '异常原样抛出');
  const seq = r.calls.map((c) => (Array.isArray(c) ? c[0] : c));
  assert.deepEqual(seq, ['init', 'termIdle', 'unmount', 'tab.remove', 'wrap.remove', 'webgl.dispose', 'term.dispose', 'disposed'],
    '回滚覆盖面：流登记撤回 → 卸壳 → 撤 DOM → 释放资源 → 通知销毁（作废信号）');
  assert.equal(r.calls[r.calls.length - 1][1], r.conn, 'runTabDisposed 收到的是这个 conn');
  assert.deepEqual(r.cleared, [['interval', 42], ['timeout', 77]], '自绘滚动条 400ms 定时器与 resize 定时器都清掉');
  // 对照（变异）：去掉资源收尾 → 定时器没清（证明上面的断言不是恒真）
  const bad = mutant(AFTER, '      try { if (conn._sb && conn._sb.timer) clearInterval(conn._sb.timer); } catch (_) {}\n', '');
  const r2 = afterRun(bad, 'init', {});
  assert.deepEqual(r2.cleared.filter((c) => c[0] === 'interval'), [], '变异体：400ms 定时器没清');
});

test('buildTerminal 登记完流只走一次收尾，两步不再散在它里面', () => {
  const tail = cut(TCORE, '  // SSE\n  connectSSE(portId, conn);', '\n  return conn;\n}\n');
  assert.equal(tail.match(/_termAfterStream\(conn, portId\);/g).length, 1, '只留一次调用');
  assert.ok(!/runTermInit\(conn, portId\)|loadBuffer\(portId, conn\)/.test(tail), '两步搬走了');
});

// ---- 侧栏：换了新快照之后行数文本再写一遍 ----

const ROW = cutFn(SIDEBAR, 'function _portRow(pid, conn, active) {');
const SYNC = cutFn(SIDEBAR, 'function _syncRowTexts(ids) {');
const REFRESH = cut(SIDEBAR, 'function refreshSidebar() {', '\n}\n');
// _sidebarKey 在源文件里是模块顶层的 let，这里收进同一个函数体当局部变量
const SIDEBAR_BODY = 'let _sidebarKey = "";\n' + ROW + '\n' + SYNC + '\n' + REFRESH;

/** 走一遍：快照 100 行 → 轻量改成 150 行 → 行数回到 100 且快照重建。返回节点与快照记录。 */
function rowTextRun(src) {
  const span = { textContent: '' };
  const sets = [];
  const conn = { meta: { kind: 'serial', label: 'COM1', baud: 115200 }, term: { buffer: { active: { length: 100 } } } };
  const refresh = run(src, {
    connections: { COM1: conn },
    $: () => ({ textContent: '' }),
    _portStore: { set: (v) => sets.push(v) },
    portList: { querySelector: (sel) => (sel.includes('COM1') ? span : null) },
    activePortId: null, sortKeyFn: () => [0, 'COM1'], editorStatText: () => 0,
    CSS: { escape: (s) => s }, fileIconHtml: () => '', ICO16: {}, pathTail: (s) => s,
    esc: (s) => String(s), SHELL_LABEL: {},
  }, 'return refreshSidebar;');
  refresh();                                    // 第一份快照：100 行
  conn.term.buffer.active.length = 150;
  refresh();                                    // 快照没换：只轻量改文本
  conn.term.buffer.active.length = 100;         // 行数回到原值
  conn.meta.label = 'COM1 改名';                 // 换个标题，快照重建
  refresh();
  return { span, sets };
}

test('侧栏：换了新快照之后行数文本再写一遍——行数变了又恰好回到原值时 React 不碰那个节点', () => {
  const r = rowTextRun(SIDEBAR_BODY);
  assert.equal(r.sets.length, 2, '快照重建了一次');
  assert.ok(r.sets[1].rows[0].descHtml.includes('100 行'), '新快照里的行数与第一份相同（React 不会重写这个节点）');
  assert.equal(r.span.textContent, '100 行', '节点上上一次轻量写进去的 150 行被纠正');
});

test('对照（变异）：重建快照之后不再写一遍——节点上留着上一次的 150 行，直到下一次轮询', () => {
  const bad = mutant(SIDEBAR_BODY, "    _portStore.set({ rows });\n    _syncRowTexts(ids);\n", "    _portStore.set({ rows });\n");
  const r = rowTextRun(bad);
  assert.equal(r.sets.length, 2);
  assert.equal(r.span.textContent, '150 行', '变异体：旧文本留在节点上');
});

// ---- 侧栏：harness 行的工作目录名过转义 ----

const CWD_TAIL = String.raw`esc((conn.meta.cwd || '').split(/[\\\\/]/).pop() || '')`;
const CWD_TAIL_RAW = String.raw`(conn.meta.cwd || '').split(/[\\\\/]/).pop() || ''`;

function harnessRow(src) {
  const through = [];
  const row = run(src, {
    fileIconHtml: () => '', ICO16: {}, pathTail: (s) => s, editorStatText: () => 0, SHELL_LABEL: {},
    esc: (s) => { through.push(String(s)); return '«' + String(s) + '»'; },
  }, 'return _portRow;');
  const r = row('h:1', { meta: { kind: 'harness', label: '会话', cwd: 'D:\\proj\\<img src=x onerror=1>' } }, false);
  return { r, through };
}

test('侧栏 harness 行：工作目录的末段目录名过转义，目录名里的尖括号不会当成标签', () => {
  const { r, through } = harnessRow(ROW);
  assert.ok(r.descHtml.includes('Claude 对话 · «<img src=x onerror=1>»'), '目录名包在转义里：' + r.descHtml);
  assert.ok(through.includes('<img src=x onerror=1>'), '目录名走了 esc');
});

test('对照（变异）：目录名不过转义——整段按内层 HTML 写进侧栏', () => {
  const bad = mutant(ROW, CWD_TAIL, CWD_TAIL_RAW);
  const { r, through } = harnessRow(bad);
  assert.ok(r.descHtml.includes('Claude 对话 · <img src=x onerror=1>'), '变异体：目录名裸着');
  assert.ok(!through.includes('<img src=x onerror=1>'), '变异体：目录名没走 esc');
});

// ---- 四条建连：不等建连——接口回「连接中」就把终端建出来，结果回来再收尾 ----
// 用户要求「ssh等不能有上限，不能让我链接阻塞」：同步等建连的请求会把浏览器同一来源的连接额度占满。
// 读的是 .jsx 源里真跑：_connectStart / _connectDone 加上那条 connectXxx。

const FLOW = [
  cut(SIDEBAR, 'const CONNECT_TIMEOUT = ', ';\n'),
  cut(SIDEBAR, 'const CONNECT_REQUEST_TIMEOUT = ', ';\n'),
  cut(SIDEBAR, 'const SHELL_LABEL = ', ';\n'),
  cutFn(SIDEBAR, 'async function _connectStart(spec) {'),
  cutFn(SIDEBAR, 'function _connectDone(spec, j, conn, nid, o) {'),
].join(';\n') + ';\n';
const CX_LINE = '      connecting: {token, timeoutSec: CONNECT_TIMEOUT, detail: task.detail},\n';
assert.ok(FLOW.includes(CX_LINE), '建连上下文那一行没切到');

/** 跑一条 connectXxx：假的请求回 response，假的终端记下 meta。quiet 为真是连接弹窗路径。
 *  hold 里的 URL 请求迟迟不回话，直到被掐（请求的 signal 作废）才拒绝。 */
function connectRig(name, response, flow = FLOW, hold = null) {
  const built = [], calls = [], conns = {}, timers = [], els = {};
  const nid = { closed: false };
  const el = (id) => {
    const o = (els[id] ||= { adds: [], textContent: '' });
    o.classList = { add(c) { o.adds.push(c); }, remove() {} };   // 方法调用时 this 是 classList，取不到外层的 adds
    return o;
  };
  const fn = run(flow + '\n' + cutFn(SIDEBAR, 'async function ' + name + '('), {
    notifyTask: (o) => { calls.push(['task', o.type, o.title, o.detail, o.countdown, o.onCancel]); return nid; },
    notifyTaskDone: (n, o) => calls.push(['done', n === nid, o.ok, o.title, o.detail]),
    notifyPop: (...a) => calls.push(['pop', ...a]),
    fetch: async (url, o) => {
      calls.push(['fetch', String(url), o && o.body ? JSON.parse(o.body) : null]);
      if (hold && hold.has(String(url))) {
        await new Promise((_resolve, reject) => {
          o.signal.addEventListener('abort', () => reject(new Error('请求被掐')));
        });
      }
      return { json: async () => response };
    },
    AbortController,
    timeout: (f, ms) => { timers.push({ f, ms }); return timers.length; },
    clearTimeout: (id) => calls.push(['clearTimeout', id]),
    buildTerminal: (pid, meta) => {
      const conn = { portId: pid, meta, term: { focus() { calls.push(['focus', pid]); } } };
      built.push({ pid, meta, conn });
      return conn;
    },
    connections: conns, switchTab: (p) => calls.push(['switch', p]), refreshSidebar() {}, refreshGlobalStatus() {},
    _recentAdd: async (it) => { calls.push(['recent', it.type, it.key]); },
    closeConnection: (p) => calls.push(['close', p]),
    $: (id) => el(id),
  }, 'return ' + name + ';');
  return { fn, built, calls, conns, timers, els, nid };
}

const CONNECTS = [
  ['connectPort', ['COM3', 115200, true], { ok: true, pending: true, port_id: 'COM3', gen: 'G-serial' },
    { label: 'COM3', kind: 'serial', baud: 115200 }, ['serial', 'serial:COM3']],
  ['connectSSH', ['h', 22, 'u', 'p', '', true], { ok: true, pending: true, port_id: 'ssh:h:22', gen: 'G-ssh' },
    { label: 'u@h', kind: 'ssh', host: 'h', user: 'u' }, ['ssh', 'ssh:h:22:u']],
  ['connectTelnet', ['h', 23, true], { ok: true, pending: true, port_id: 'telnet:h:23', gen: 'G-telnet' },
    { label: 'h:23', kind: 'telnet', host: 'h' }, ['telnet', 'telnet:h:23']],
  ['connectShell', ['cmd', '', true], { ok: true, pending: true, port_id: 'shell:cmd:1', cwd: 'D:\\home', gen: 'G-shell' },
    { label: '命令提示符', kind: 'shell', shell: 'cmd', cwd: 'D:\\home' }, ['shell', 'shell:cmd:']],
];

for (const [name, args, response, metaWant, recent] of CONNECTS) {
  test(`${name}：接口回「连接中」就建终端，代次与取消令牌交给它；建成才记最近打开`, async () => {
    const r = connectRig(name, response);
    const j = await r.fn(...args);
    assert.equal(j.ok, true);
    assert.equal(r.built.length, 1, '不等建连：终端已经建出来了');
    const { pid, meta, conn } = r.built[0];
    assert.equal(pid, response.port_id);
    assert.equal(meta.gen, response.gen, 'meta.gen 是这一条连接的代次');
    for (const k of Object.keys(metaWant)) assert.deepEqual(meta[k], metaWant[k], k);
    const sent = r.calls.find((c) => c[0] === 'fetch' && c[1] === '/api/connect');
    assert.match(sent[2].conn_token, /^ct-/, '请求带逐次取消令牌');
    assert.equal(meta.connecting.token, sent[2].conn_token, '终端拿同一个令牌去取消');
    assert.equal(meta.connecting.timeoutSec, 120);
    assert.equal(r.conns[pid], conn, '登记进连接表');
    assert.ok(r.calls.some((c) => c[0] === 'switch' && c[1] === pid), '切到这个标签');
    assert.ok(!r.calls.some((c) => c[0] === 'recent'), '建连还没有结果：不记最近打开');
    assert.ok(!r.calls.some((c) => c[0] === 'task'), '连接弹窗路径：不建通知条（进度在终端遮罩上）');
    await conn.onConnectDone({ ok: true, msg: '已连接' });
    assert.deepEqual(r.calls.filter((c) => c[0] === 'recent'), [['recent', ...recent]]);
    assert.ok(!r.calls.some((c) => c[0] === 'close'), '建成了：终端留着');
    if (name === 'connectShell') {
      r.timers[1].f();                              // 建成后排的那一拍：焦点落到终端
      assert.deepEqual(r.calls.filter((c) => c[0] === 'focus'), [['focus', 'shell:cmd:1']], '本地终端打开即可敲');
    }
  });
}

test('对照（变异）：建终端时不把建连上下文交出去——上面四条的「令牌交给终端」必红', async () => {
  const bad = mutant(FLOW, CX_LINE, '');
  const r = connectRig('connectSSH', { ok: true, pending: true, port_id: 'ssh:h:22', gen: 'G-ssh' }, bad);
  await r.fn('h', 22, 'u', 'p', '', true);
  assert.equal(r.built[0].meta.connecting, undefined, '变异体：终端不知道自己在等建连结果');
});

test('快捷打开（非弹窗路径）：转圈通知带倒计时与取消；建成变 ✓，通知条上点取消走终端的取消入口', async () => {
  const r = connectRig('connectSSH', { ok: true, pending: true, port_id: 'ssh:h:22', gen: 'G-ssh' });
  await r.fn('h', 22, 'u', 'p', '', false);
  const task = r.calls.find((c) => c[0] === 'task');
  assert.deepEqual(task.slice(1, 5), ['ssh', '正在连接 u@h:22', 'SSH 握手', 120]);
  const { conn } = r.built[0];
  const cancelled = [];
  conn.cancelConnect = (o) => cancelled.push(o);     // 终端核心挂在连接上的取消入口
  task[5]();                                          // 通知条上的「取消」（或它到点）
  assert.deepEqual(cancelled, [{ ok: false, err: '已取消', silent: true }], '通知条已收口：标成不必再改');
  await conn.onConnectDone({ ok: true, msg: '已连接 u@h:22' });
  assert.deepEqual(r.calls.filter((c) => c[0] === 'done'), [['done', true, true, '已连接 u@h:22', '已连接 u@h:22']]);
});

// 请求还没回话就放弃：掐掉请求之外，还要告诉后端别建了（后端收到请求毫秒级就把建连线程起起来了，
// 回话没回到前端不代表后端没收到；只掐不取消，它建成了没人认领——串口被占死、设备上留一条没人用的会话）
const CATCH_CANCEL = "    // 没拿到回话（点了取消、请求超时、网络出错）：后端可能已经收到并起了建连线程——补一次取消。\n" +
  "    // 不补的话它建成了没人认领：串口被占死，设备上留一条没人用的会话\n" +
  "    fetch('/api/connect/cancel', {method: 'POST', headers: {'Content-Type': 'application/json'},\n" +
  "      body: JSON.stringify({conn_token: token})}).catch(() => {});\n";

/** 请求挂着不放：giveUp 放弃这一次（点通知条上的取消 / 请求超时到点）。返回回话、发过的请求、建了几个终端。 */
async function giveUpWhileWaiting(flow, quiet, giveUp) {
  const r = connectRig('connectSSH', { ok: true, pending: true, port_id: 'ssh:h:22', gen: 'G-ssh' },
    flow, new Set(['/api/connect']));
  const p = r.fn('h', 22, 'u', 'p', '', quiet);
  await tick(); await tick(); await tick();               // 请求发出去、挂住了
  giveUp(r);
  const j = await p;
  const sent = r.calls.filter((c) => c[0] === 'fetch').map((c) => [c[1], c[2] && c[2].conn_token]);
  return { j, sent, built: r.built.length };
}
const byNotice = (r) => r.calls.find((c) => c[0] === 'task')[5]();
const byTimeout = (r) => r.timers[0].f();

test('请求还没回话就放弃（通知条上点取消 / 请求超时）：除了掐掉请求，还告诉后端别建了', async () => {
  const notice = await giveUpWhileWaiting(FLOW, false, byNotice);
  assert.deepEqual(notice.j, { ok: false, err: '已取消' });
  const timeout = await giveUpWhileWaiting(FLOW, true, byTimeout);
  assert.match(timeout.j.err, /30 秒没有回话/, '连接弹窗路径没有通知条：超时靠请求计时器');
  for (const got of [notice, timeout]) {
    const cancels = got.sent.filter(([u]) => u === '/api/connect/cancel');
    assert.equal(cancels.length, 1, '补发了一次取消');
    assert.equal(cancels[0][1], got.sent.find(([u]) => u === '/api/connect')[1], '取消的是自己那一次（同一个令牌）');
    assert.equal(got.built, 0, '没拿到「连接中」：没有建终端');
  }
  // 对照（变异）：去掉补发的取消——请求被掐了，后端那次建连却没人撤销
  const bad = await giveUpWhileWaiting(mutant(FLOW, CATCH_CANCEL, ''), false, byNotice);
  assert.equal(bad.sent.filter(([u]) => u === '/api/connect/cancel').length, 0, '变异体：没有补发取消');
});

test('建连没建成（快捷打开）：通知条变 ✗、占位的终端收掉、不记最近打开', async () => {
  const r = connectRig('connectTelnet', { ok: true, pending: true, port_id: 'telnet:h:23', gen: 'G-telnet' });
  await r.fn('h', 23, false);
  await r.built[0].conn.onConnectDone({ ok: false, err: 'h:23 拒绝连接（Telnet 服务未开启）' });
  assert.deepEqual(r.calls.filter((c) => c[0] === 'close'), [['close', 'telnet:h:23']], '占位的终端收掉');
  assert.deepEqual(r.calls.filter((c) => c[0] === 'done'),
    [['done', true, false, 'Telnet 连接失败 h:23', 'h:23 拒绝连接（Telnet 服务未开启）']]);
  assert.ok(!r.calls.some((c) => c[0] === 'recent'));
});

test('建连没建成（连接弹窗路径）：弹窗重新打开、原因写在里面，终端收掉', async () => {
  const r = connectRig('connectSSH', { ok: true, pending: true, port_id: 'ssh:h:22', gen: 'G-ssh' });
  await r.fn('h', 22, 'u', 'p', '', true);
  await r.built[0].conn.onConnectDone({ ok: false, err: '认证失败：用户名或密码/密钥错误' });
  assert.deepEqual(r.calls.filter((c) => c[0] === 'close'), [['close', 'ssh:h:22']]);
  assert.ok(r.els.connModal.adds.includes('show'), '弹窗重新打开');
  assert.equal(r.els.connErr.textContent, '失败：认证失败：用户名或密码/密钥错误');
  assert.ok(!r.calls.some((c) => c[0] === 'pop'), '原因在弹窗里，不再另弹');
});

test('等到头了自己放弃（连接弹窗路径）：只给一条提示，不把弹窗拽回来；终端收掉', async () => {
  const r = connectRig('connectSSH', { ok: true, pending: true, port_id: 'ssh:h:22', gen: 'G-ssh' });
  await r.fn('h', 22, 'u', 'p', '', true);
  await r.built[0].conn.onConnectDone({ ok: false, timeout: true, err: '连接超时：超过 120 秒还没有连上，已取消' });
  assert.deepEqual(r.calls.filter((c) => c[0] === 'pop'),
    [['pop', '连接超时：超过 120 秒还没有连上，已取消', 6000, true, 'ssh']]);
  assert.deepEqual(r.calls.filter((c) => c[0] === 'close'), [['close', 'ssh:h:22']]);
  assert.equal(r.els.connModal, undefined, '弹窗没有被动');
});

test('接口当场回绝（同目标正在连接 / 参数错）：通知条变 ✗，不建终端', async () => {
  const r = connectRig('connectPort', { ok: false, err: 'COM3 正在连接中，请稍候' });
  const j = await r.fn('COM3', 115200, false);
  assert.deepEqual(j, { ok: false, err: 'COM3 正在连接中，请稍候' });
  assert.equal(r.built.length, 0);
  assert.deepEqual(r.calls.filter((c) => c[0] === 'done'), [['done', true, false, '串口连接失败', 'COM3 正在连接中，请稍候']]);
});

test('建终端那一步抛了：撤销后端那次建连（带同一个令牌），不把终端登记进连接表', async () => {
  const calls = [];
  const conns = {};
  const fn = run(FLOW + '\n' + cutFn(SIDEBAR, 'async function connectSSH('), {
    notifyTask: () => 1, notifyTaskDone: (n, o) => calls.push(['done', o.ok]),
    fetch: async (url, o) => { calls.push(['fetch', String(url), JSON.parse(o.body)]); return { json: async () => ({ ok: true, pending: true, port_id: 'ssh:h:22', gen: 'G' }) }; },
    AbortController, timeout: () => 1, clearTimeout() {},
    buildTerminal: () => { throw new Error('扩展接线炸了'); },
    connections: conns, switchTab() {}, refreshSidebar() {}, refreshGlobalStatus() {},
  }, 'return connectSSH;');
  const j = await fn('h', 22, 'u', 'p', '', false);
  assert.equal(j.ok, false);
  assert.ok(j.err.includes('扩展接线炸了'));
  const cancel = calls.find((c) => c[0] === 'fetch' && c[1] === '/api/connect/cancel');
  assert.ok(cancel, '后端那次建连被取消——不取消它建成了没人管');
  assert.equal(cancel[2].conn_token, calls[0][2].conn_token, '取消的是自己那一次');
  assert.deepEqual(calls.filter((c) => c[0] === 'done'), [['done', false]]);
  assert.deepEqual(conns, {}, '没建成终端：不登记');
});

// ---- 建连结果未定的终端：真跑 terminal-core.js 里的结算 ----
// 结果有两条来路（合并流上的状态帧、每三秒一次的结果查询），谁先到谁结算、只结算一次；
// 旧连接的迟到帧按代次丢；到点 / 点取消 / 终端被关都告诉后端别建了。

const STALE = cutFn(TCORE, 'function _frameStale(item, conn) {');
const DISPATCH = cutFn(TCORE, 'function dispatchStreamItem(item) {');
const STATE = cutFn(TCORE, 'function handleConnState(portId, conn, item) {');
const PENDING = cut(TCORE, '// ---- 建连结果未定的终端', '\n// 按 R / 点按钮触发立即重连');
const CONNECT_SRC = STALE + '\n' + DISPATCH + '\n' + STATE + '\n' + PENDING;

/** 断连遮罩的替身：标题 / 说明 / 按钮三个节点可读，类名记录同上。 */
function disc() {
  const o = overlay();
  o.nodes = { '.disc-title': { textContent: '' }, '[data-disc-detail]': { textContent: '' },
              '[data-disc-retry]': { textContent: '', disabled: false, onclick: null } };
  o.querySelector = (sel) => o.nodes[sel];
  return o;
}

/** 真跑结算那一段。reply 给了就按 URL 回查询结果；clock 给了就把 Date.now 换成它（到点与否由测试拨）。 */
function pendingRig(src = CONNECT_SRC, reply = null, clock = null) {
  if (typeof src === 'function') { reply = src; src = CONNECT_SRC; }   // 只给查询结果时的简写
  const conns = {}, calls = [], fetches = [], ticks = [], polls = [];
  const ctls = new Map();                      // 每个终端一把销毁信号，同真页面
  const ctl = (c) => { if (!ctls.has(c)) ctls.set(c, new AbortController()); return ctls.get(c); };
  const api = run(clock ? src.replace(/\bDate\.now\(\)/g, 'NOW()') : src, {
    ...(clock ? { NOW: () => clock.now } : {}),
    tabSignal: (c) => ctl(c).signal,
    interval: (fn, ms) => { ticks.push({ fn, ms }); return ticks.length; },
    clearInterval: (id) => calls.push(['clearInterval', id]),
    // 同真的 poller：随销毁信号停
    poller: (fn, o) => {
      polls.push({ fn, o });
      o.signal.addEventListener('abort', () => calls.push(['pollStop']), { once: true });
      return { stop: () => calls.push(['pollStop']) };
    },
    fetch: async (url, o) => {
      fetches.push({ url: String(url), body: o && o.body ? JSON.parse(o.body) : null });
      return { json: async () => (reply ? reply(String(url)) : {}) };
    },
    triggerReconnect: (pid) => calls.push(['reconnect', pid]),
    groupClose: (pid) => calls.push(['groupClose', pid]),
    notifyPop: (...a) => calls.push(['pop', ...a]),
    connections: conns, appendRaw() {}, exitScreen() {}, enterScreen() {},
  }, 'return { _termConnecting, _connectSettled, _connectRecheck, handleConnState, dispatchStreamItem };');
  return { api, conns, calls, fetches, ticks, polls, ctl };
}

/** 一个等建连结果的终端：登记进连接表、盖上遮罩。返回它、结算回执与遮罩上的三个节点。 */
function pendingTerm(r, pid = 'ssh:h1:22', gen = 'G2', extra = {}) {
  const conn = { portId: pid, meta: { kind: 'ssh', gen, ...extra.meta }, discOverlay: disc() };
  const got = [];
  conn.onConnectDone = (o) => got.push(o);
  r.conns[pid] = conn;
  r.api._termConnecting(conn, pid, { token: 'ct-' + pid, timeoutSec: 120, detail: 'SSH 握手', ...extra.cx });
  const n = conn.discOverlay.nodes;
  return { conn, got, shown: () => conn.discOverlay.shown,
           title: () => n['.disc-title'].textContent, detail: () => n['[data-disc-detail]'].textContent,
           btn: () => n['[data-disc-retry]'] };
}
const cancels = (r) => r.fetches.filter((f) => f.url === '/api/connect/cancel');
const upFrame = (pid, gen, detail = '已连接') => ({ kind: 'connstate', port: pid, state: 'up', detail, gen });

test('等建连结果的终端：盖上「正在连接」、按钮是取消、起了结果查询；收到 up：撤遮罩、按钮改回重连、告诉侧栏一次', () => {
  const r = pendingRig();
  const t = pendingTerm(r);
  assert.deepEqual(t.shown(), ['show']);
  assert.equal(t.title(), '正在连接…');
  assert.match(t.detail(), /^SSH 握手 · 最多等 \d+s$/);
  assert.equal(t.btn().textContent, '取消');
  assert.equal(r.polls.length, 1, '结果查询在跑');
  assert.equal(r.polls[0].o.ms, 3000);
  // 每一拍把请求交回给轮询器：后端挂住时上一拍不回来，轮询器就不发下一拍（不交回的话它照样每 3 秒
  // 发一个，挂死的请求越堆越多，直到占满浏览器对同一来源的连接）
  const inFlight = r.polls[0].fn(() => true);
  assert.ok(inFlight && typeof inFlight.then === 'function', '这一拍是没完的请求，要交回给轮询器');
  assert.equal(r.fetches.filter((f) => f.url.includes('/api/connect/result')).length, 1);
  assert.equal(r.ticks.length, 1, '倒计时每秒一拍');
  assert.equal(r.ticks[0].ms, 1000);
  r.api.dispatchStreamItem(upFrame('ssh:h1:22', 'G2'));
  assert.deepEqual(t.shown(), [], '遮罩撤了');
  assert.equal(t.btn().textContent, '↻ 重连 (R)');
  t.btn().onclick();
  assert.deepEqual(r.calls.filter((c) => c[0] === 'reconnect'), [['reconnect', 'ssh:h1:22']], '按钮又是重连');
  assert.equal(t.conn.connecting, false);
  assert.deepEqual(t.got, [{ ok: true, msg: '已连接' }]);
  assert.ok(r.calls.some((c) => c[0] === 'pollStop') && r.calls.some((c) => c[0] === 'clearInterval'), '查询与倒计时都停了');
  assert.equal(cancels(r).length, 0, '建成了：不取消');
});

test('对照（变异）：状态帧不看「在等建连结果」——up 撤了遮罩却没人结算，侧栏永远不知道', () => {
  const bad = mutant(CONNECT_SRC, '  if (conn.connecting) {\n', '  if (false) {\n');
  const r = pendingRig(bad);
  const t = pendingTerm(r);
  r.api.dispatchStreamItem(upFrame('ssh:h1:22', 'G2'));
  assert.deepEqual(t.got, [], '变异体：侧栏没收到结果');
  assert.equal(t.conn.connecting, true, '变异体：终端还以为自己在等');
  assert.equal(t.btn().textContent, '取消', '变异体：按钮还是取消');
});

test('收到 failed：遮罩写明原因、按钮变关闭，侧栏收到失败（它来收终端）', () => {
  const r = pendingRig();
  const t = pendingTerm(r);
  r.api.dispatchStreamItem({ kind: 'connstate', port: 'ssh:h1:22', state: 'failed', detail: '认证失败：用户名或密码/密钥错误', gen: 'G2' });
  assert.deepEqual(t.shown(), ['show'], '遮罩留着');
  assert.equal(t.title(), '连接失败');
  assert.equal(t.detail(), '认证失败：用户名或密码/密钥错误');
  assert.equal(t.btn().textContent, '关闭');
  t.btn().onclick();
  assert.deepEqual(r.calls.filter((c) => c[0] === 'groupClose'), [['groupClose', 'ssh:h1:22']], '万一没人来收：按钮能关');
  assert.deepEqual(t.got, [{ ok: false, err: '认证失败：用户名或密码/密钥错误' }]);
});

test('结果没回来之前的 down / retrying 不算数：遮罩还是「正在连接」', () => {
  const r = pendingRig();
  const t = pendingTerm(r);
  r.api.dispatchStreamItem({ kind: 'connstate', port: 'ssh:h1:22', state: 'down', detail: 'SSH channel EOF', gen: 'G2' });
  r.api.dispatchStreamItem({ kind: 'connstate', port: 'ssh:h1:22', state: 'retrying', detail: '重连失败', gen: 'G2' });
  assert.equal(t.title(), '正在连接…');
  assert.deepEqual(t.got, []);
  assert.equal(t.conn.connecting, true);
});

test('旧连接的迟到结果（代次对不上）被丢：不撤遮罩、不结算', () => {
  const r = pendingRig();
  const t = pendingTerm(r);
  r.api.dispatchStreamItem(upFrame('ssh:h1:22', 'G1', '旧连接重连成功'));
  r.api.dispatchStreamItem({ kind: 'connstate', port: 'ssh:h1:22', state: 'failed', detail: '旧连接的失败', gen: 'G1' });
  assert.deepEqual(t.shown(), ['show']);
  assert.deepEqual(t.got, []);
  // 对照：去掉代次判断，旧连接的 up 就把新终端结算成了「已连接」
  const bad = CONNECT_SRC.replace(DISPATCH, mutant(DISPATCH, '  if (_frameStale(item, conn)) return;\n', ''));
  assert.notEqual(bad, CONNECT_SRC, '变异没有命中');
  const r2 = pendingRig(bad);
  const t2 = pendingTerm(r2);
  r2.api.dispatchStreamItem(upFrame('ssh:h1:22', 'G1', '旧连接重连成功'));
  assert.deepEqual(t2.got, [{ ok: true, msg: '旧连接重连成功' }], '变异体（不比代次）：旧连接的结果结算了新终端');
});

test('状态帧没赶上（流断线 / 终端还没登记）：结果查询补回来，照样撤遮罩', async () => {
  const r = pendingRig((url) => (url.includes('/api/connect/result')
    ? { ok: true, port_id: 'ssh:h1:22', gen: 'G2', state: 'up', result: { ok: true, msg: '已连接 u@h' } } : {}));
  const t = pendingTerm(r);
  let live = true;
  r.polls[0].fn(() => live);
  await tick(); await tick();
  const q = r.fetches.find((f) => f.url.includes('/api/connect/result'));
  assert.ok(q.url.includes('port_id=ssh%3Ah1%3A22') && q.url.includes('gen=G2'), '按端口 ID + 代次查');
  assert.deepEqual(t.shown(), []);
  assert.deepEqual(t.got, [{ ok: true, msg: '已连接 u@h' }]);
});

test('查询说还在建：接着等；说没建成：按失败结算；说记录没了：也按失败结算', async () => {
  const answers = [
    { ok: true, state: 'pending' },
    { ok: true, port_id: 'ssh:h1:22', gen: 'G2', state: 'failed', result: { ok: false, err: '设备拒绝连接' } },
  ];
  const r = pendingRig(() => answers.shift());
  const t = pendingTerm(r);
  r.polls[0].fn(() => true);
  await tick(); await tick();
  assert.deepEqual(t.shown(), ['show'], '还在建：遮罩不动');
  r.polls[0].fn(() => true);
  await tick(); await tick();
  assert.equal(t.title(), '连接失败');
  assert.deepEqual(t.got, [{ ok: false, err: '设备拒绝连接' }]);
  const r2 = pendingRig(() => ({ ok: false, err: '没有这次建连的记录（后端可能已重启过）' }));
  const t2 = pendingTerm(r2);
  r2.polls[0].fn(() => true);
  await tick(); await tick();
  assert.deepEqual(t2.got, [{ ok: false, err: '没有这次建连的记录（后端可能已重启过）' }]);
});

test('帧与查询先后都到：只结算一次', async () => {
  const r = pendingRig(() => ({ ok: true, state: 'up', result: { ok: true, msg: '已连接' } }));
  const t = pendingTerm(r);
  r.api.dispatchStreamItem(upFrame('ssh:h1:22', 'G2'));
  r.polls[0].fn(() => true);
  await tick(); await tick();
  assert.deepEqual(t.got, [{ ok: true, msg: '已连接' }]);
  r.api.dispatchStreamItem({ kind: 'connstate', port: 'ssh:h1:22', state: 'failed', detail: '迟到的失败', gen: 'G2' });
  assert.deepEqual(t.got, [{ ok: true, msg: '已连接' }], '结算过之后来什么都不算');
});

test('这一拍查询过期了（后面又发过 / 轮询停了）才回来：不动界面', async () => {
  const r = pendingRig(() => ({ ok: true, state: 'failed', result: { ok: false, err: '过期的一拍' } }));
  const t = pendingTerm(r);
  r.polls[0].fn(() => false);
  await tick(); await tick();
  assert.deepEqual(t.got, []);
  assert.equal(t.conn.connecting, true);
});

test('查询那一路请求失败：这一拍不算数，接着等', async () => {
  const r = pendingRig(() => { throw new Error('网络抖动'); });
  const t = pendingTerm(r);
  r.polls[0].fn(() => true);
  await tick(); await tick();
  assert.deepEqual(t.got, []);
  assert.equal(t.conn.connecting, true);
});

test('等到头了：告诉后端别建了，按超时结算', () => {
  const clock = { now: 1700000000000 };
  const r = pendingRig(CONNECT_SRC, null, clock);
  const t = pendingTerm(r);
  r.ticks[0].fn();                                  // 没到点：只重画倒计时
  assert.equal(cancels(r).length, 0);
  assert.equal(t.detail(), 'SSH 握手 · 最多等 120s');
  clock.now += 121000;
  r.ticks[0].fn();                                  // 到点
  assert.deepEqual(cancels(r).map((f) => f.body), [{ conn_token: 'ct-ssh:h1:22' }], '后端那次建连被取消');
  assert.deepEqual(t.got.map((g) => [g.ok, g.timeout]), [[false, true]]);
  assert.match(t.got[0].err, /^连接超时：超过 120 秒/);
  assert.equal(t.title(), '连接失败');
});

test('对照（变异）：到点了不取消——后端那次建连建成了没人管，上面那条必红', () => {
  const bad = mutant(PENDING, '    if (Date.now() >= deadline) {\n', '    if (false) {\n');
  const clock = { now: 1700000000000 };
  const r = pendingRig(STALE + '\n' + DISPATCH + '\n' + STATE + '\n' + bad, null, clock);
  pendingTerm(r);
  clock.now += 121000;
  r.ticks[0].fn();
  assert.equal(cancels(r).length, 0, '变异体：到点也不取消');
});

test('点遮罩上的「取消」：告诉后端别建了，按已取消结算（不是超时）', () => {
  const r = pendingRig();
  const t = pendingTerm(r);
  t.btn().onclick();
  assert.deepEqual(cancels(r).map((f) => f.body), [{ conn_token: 'ct-ssh:h1:22' }]);
  assert.deepEqual(t.got, [{ ok: false, err: '已取消' }]);
  assert.equal(t.conn.connecting, false);
});

test('终端在等结果时被关掉：告诉后端别建了，侧栏收到「已关闭」（它只收通知条）；建成之后再关不再发取消', () => {
  const r = pendingRig();
  const t = pendingTerm(r);
  r.ctl(t.conn).abort();
  assert.deepEqual(cancels(r).map((f) => f.body), [{ conn_token: 'ct-ssh:h1:22' }], '终端关了：后端那次建连取消');
  assert.deepEqual(t.got, [{ ok: false, err: '已取消', closed: true }]);
  assert.equal(t.conn.connecting, false);
  assert.ok(r.calls.some((c) => c[0] === 'pollStop'), '查询停了');
  // 对照：把「关掉时告诉侧栏」拿掉，侧栏那条转圈的通知要转到 120 秒到点才收口
  const bad = mutant(PENDING, '    if (conn.connecting) _connectClosed(conn);\n', '');
  const r3 = pendingRig(STALE + '\n' + DISPATCH + '\n' + STATE + '\n' + bad);
  const t3 = pendingTerm(r3);
  r3.ctl(t3.conn).abort();
  assert.deepEqual(t3.got, [], '变异体：关掉终端后侧栏不知道');
  const r2 = pendingRig();
  const t2 = pendingTerm(r2);
  r2.api.dispatchStreamItem(upFrame('ssh:h1:22', 'G2'));
  r2.ctl(t2.conn).abort();
  assert.equal(cancels(r2).length, 0, '建成了再关终端：走的是断开，不是取消');
  assert.deepEqual(t2.got, [{ ok: true, msg: '已连接' }], '建成那次的结果不被「已关闭」覆盖');
});

test('等结果的终端被用户关掉（侧栏）：只把通知条收口成已取消，不再收终端、不动弹窗', async () => {
  const r = connectRig('connectSSH', { ok: true, pending: true, port_id: 'ssh:h:22', gen: 'G-ssh' });
  await r.fn('h', 22, 'u', 'p', '', false);
  await r.built[0].conn.onConnectDone({ ok: false, err: '已取消', closed: true });
  assert.deepEqual(r.calls.filter((c) => c[0] === 'done'),
    [['done', true, false, '已取消：正在连接 u@h:22', '终端已关闭']]);
  assert.ok(!r.calls.some((c) => c[0] === 'close' || c[0] === 'recent'), '终端已在收：不重入关闭链');
  assert.equal(r.els.connModal, undefined);
});

test('等结果的时候按 R 不重连、敲键不发——后端那头还没有这条连接', () => {
  const r = pendingRig();
  const t = pendingTerm(r);
  const later = [];                                  // 微批发送的定时器：到点由测试拨
  const api = run(cutFn(TCORE, 'function triggerReconnect(portId, conn) {') + '\n' + cutFn(TCORE, 'function termSendRaw(portId, bytes) {'), {
    connections: r.conns,
    fetch: async (url, o) => { r.fetches.push({ url: String(url), body: o && o.body }); return { json: async () => ({}) }; },
    notifyPop() {}, setTimeout: (fn) => { later.push(fn); return 0; },
  }, 'return { triggerReconnect, termSendRaw };');
  api.triggerReconnect('ssh:h1:22', t.conn);
  api.termSendRaw('ssh:h1:22', [13]);
  later.forEach((f) => f());
  assert.deepEqual(r.fetches, [], '没发重连、没发按键');
  t.conn.connecting = false;
  api.termSendRaw('ssh:h1:22', [13]);
  later.forEach((f) => f());
  assert.equal(r.fetches.filter((f) => f.url === '/api/send_raw').length, 1, '建成之后照常发');
});

test('没有连接代次就无从对号查询：只听帧', () => {
  const r = pendingRig();
  const t = pendingTerm(r, 'ssh:old:22', null);
  assert.equal(r.polls.length, 0);
  assert.equal(t.conn.connecting, true, '遮罩照盖，等帧来结算');
});

// ---- xterm 的按键处理：真跑 buildTerminal 里登记的那一段 ----
// 返回 false = 吞掉（xterm 不再处理），true = 放行。

const KEYS = cut(TCORE, 'conn.term.attachCustomKeyEventHandler(e => {', '\n  });\n');

/** 断连遮罩的替身：`show` 在不在、加过哪些类名。 */
function overlay() {
  const o = { added: [], shown: [] };
  o.classList = {
    add: (c) => { o.added.push(c); if (!o.shown.includes(c)) o.shown.push(c); },
    remove: (c) => { o.shown = o.shown.filter((x) => x !== c); },
    contains: (c) => o.shown.includes(c),
  };
  return o;
}

function keyRig(hookHandles = false) {
  const calls = [];
  const state = { sel: '', overlay: overlay(), copied: [] };
  state.overlay.classList.add('show');
  const term = { handlers: [], attachCustomKeyEventHandler(fn) { this.handlers.push(fn); }, getSelection: () => state.sel };
  const conn = { term, discOverlay: state.overlay };
  run(KEYS, {
    conn, portId: 'p1',
    applyFontSettings: (...a) => calls.push(['font', ...a]), termFontSize: 13, uiZoom: 100,
    navigator: { clipboard: { writeText: (t) => { state.copied.push(t); } } },
    termSendBreak: (pid) => calls.push(['break', pid]),
    runTermKeyHooks: (e) => { calls.push(['hooks', e.key]); return hookHandles; },
    triggerReconnect: (pid) => calls.push(['reconnect', pid]),
  });
  return { key: term.handlers[0], calls, state, conn };
}

const keyEvent = (over = {}) => ({ type: 'keydown', key: 'a', ctrlKey: false, altKey: false, shiftKey: false, ...over });

test('xterm 按键：Ctrl+Break / Ctrl+Shift+Pause 吞掉并发 BREAK；不带 Ctrl 的 Pause 放行', () => {
  const r = keyRig();
  for (const over of [{ key: 'Break' }, { key: 'Pause' }, { shiftKey: true, key: 'Pause' }, { key: 'Any', code: 'Pause' }]) {
    r.calls.length = 0;
    assert.equal(r.key(keyEvent({ ctrlKey: true, ...over })), false, '吞掉：' + JSON.stringify(over));
    assert.deepEqual(r.calls, [['break', 'p1']], '发了 BREAK：' + JSON.stringify(over));
  }
  r.calls.length = 0;
  assert.equal(r.key(keyEvent({ key: 'Pause' })), true, '没按 Ctrl：xterm 自己处理');
  assert.ok(!r.calls.some((c) => c[0] === 'break'), '没发 BREAK');
});

test('xterm 按键：BREAK 排在按键扩展之前——扩展说「我来处理」也拦不住 BREAK', () => {
  const r = keyRig(true);
  assert.equal(r.key(keyEvent({ ctrlKey: true, key: 'Pause' })), false);
  assert.deepEqual(r.calls, [['break', 'p1']], '扩展没被问到');
  r.calls.length = 0;
  assert.equal(r.key(keyEvent({ key: 'f', ctrlKey: true })), false);
  assert.deepEqual(r.calls, [['hooks', 'f']], '别的键照常先问扩展');
});

test('对照（变异）：去掉 BREAK 分支——按键扩展会把 Ctrl+Pause 截走，BREAK 发不出去', () => {
  const cond = "    if (e.ctrlKey && (e.key === 'Break' || e.key === 'Pause' || e.code === 'Pause')) {\n      termSendBreak(portId);\n      return false;\n    }\n";
  const bad = mutant(KEYS, cond, '');
  const calls = [];
  const conn = { term: { handlers: [], attachCustomKeyEventHandler(fn) { this.handlers.push(fn); }, getSelection: () => '' } };
  run(bad, {
    conn, portId: 'p1', applyFontSettings() {}, termFontSize: 13, uiZoom: 100, navigator: {},
    termSendBreak: (pid) => calls.push(['break', pid]),
    runTermKeyHooks: (e) => { calls.push(['hooks', e.key]); return true; }, triggerReconnect() {},
  });
  assert.equal(conn.term.handlers[0](keyEvent({ ctrlKey: true, key: 'Pause' })), false);
  assert.deepEqual(calls, [['hooks', 'Pause']], '变异体：被扩展截走，BREAK 没发');
});

test('xterm 按键：Ctrl+C 有选中才复制并吞掉；没选中放行（xterm 照常发 ^C）', () => {
  const r = keyRig();
  r.state.sel = '选中内容';
  assert.equal(r.key(keyEvent({ key: 'c', ctrlKey: true })), false);
  assert.deepEqual(r.state.copied, ['选中内容']);
  assert.deepEqual(r.calls, [], '不发 BREAK、不问扩展');
  r.state.sel = '';
  assert.equal(r.key(keyEvent({ key: 'c', ctrlKey: true })), true);
  assert.deepEqual(r.state.copied, ['选中内容'], '没选中不复制');
});

test('xterm 按键：断连遮罩可见时 R 触发重连并吞掉；遮罩不在时 R 是普通字符', () => {
  const r = keyRig();
  const reconnects = () => r.calls.filter((c) => c[0] === 'reconnect');
  assert.equal(r.key(keyEvent({ key: 'r' })), false);
  assert.equal(r.key(keyEvent({ key: 'R' })), false);
  assert.deepEqual(reconnects(), [['reconnect', 'p1'], ['reconnect', 'p1']]);
  assert.equal(r.key(keyEvent({ key: 'r', ctrlKey: true })), true, '带修饰键的不算');
  assert.equal(r.key(keyEvent({ key: 'r', altKey: true })), true);
  assert.equal(r.key(keyEvent({ key: 'r', shiftKey: true })), true);
  assert.deepEqual(reconnects(), [['reconnect', 'p1'], ['reconnect', 'p1']], '带修饰键的没触发重连');
  r.state.overlay.classList.remove('show');
  assert.equal(r.key(keyEvent({ key: 'r' })), true, '遮罩不在：放行，终端里照常输入 r');
  assert.deepEqual(reconnects(), [['reconnect', 'p1'], ['reconnect', 'p1']], '遮罩不在时不触发重连');
});

test('xterm 按键：Ctrl+= / Ctrl+- / Ctrl+0 调字号并吞掉；非 keydown 事件一律放行', () => {
  const r = keyRig();
  assert.equal(r.key(keyEvent({ key: '=', ctrlKey: true })), false);
  assert.equal(r.key(keyEvent({ key: '+', ctrlKey: true })), false);
  assert.equal(r.key(keyEvent({ key: '-', ctrlKey: true })), false);
  assert.equal(r.key(keyEvent({ key: '_', ctrlKey: true })), false);
  assert.equal(r.key(keyEvent({ key: '0', ctrlKey: true })), false);
  assert.deepEqual(r.calls.map((c) => c.slice(1)), [[14, 100, true], [14, 100, true], [12, 100, true], [12, 100, true], [13, 100, true]]);
  assert.equal(r.key(keyEvent({ type: 'keyup', key: 'Pause', ctrlKey: true })), true, '不是 keydown：放行');
  assert.equal(r.key(keyEvent({ type: 'keypress', key: 'c', ctrlKey: true })), true);
});
