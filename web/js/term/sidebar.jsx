// 侧栏（React 渲染层）：已打开列表、最近打开列表、连接弹窗、mini 图标条。
// 两个列表由 React 画：sidebar.jsx 在连接集合/标题/active 变化时构建一份行快照放进仓库，
// key 不变时只轻量改行数文本（同旧实现的脏检查）；行类名、data-*、内层 HTML 与旧实现一致
// （回归用例、样式快照、行数定位都认它们）。title 属性走 React 属性：React 原样写入属性值，
// 再 esc 会把 & 变成 &amp; 显示出来。连接弹窗是 index.html 里的静态节点，mini 态切 #sidebar / body 的类，这两块仍是命令式。

import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { ICO16 } from '../core/icons.js';
import { $, _HK, activePortId, connections, esc, hkMatch, notifyPop, notifyTask, notifyTaskDone,
  portList, set_activePortId, showBanner, sortKeyFn, termArea } from '../core/util.js';
import { editorStatText, pathTail, removeConn, runTabDisposed, setDefaultTabGroupClose, switchTab,
  tabClose, tabKindSpec, takeTabBack } from '../core/tabs.js';
import { openRecent } from '../core/file-open.js';
import { fileIconHtml } from '../editor/file-icons.js';
import { buildTerminal, triggerReconnect, closeTermStreamIfIdle } from './terminal-core.js';
import { jumpToBottom } from './history.js';
import { buildCtxMenu } from '../core/ctx-menu.js';
import { createStore } from '../core/store.js';
import { timeout } from '../core/timers.js';

// fcSidebarShow 在下方 IIFE 闭包里赋值，先在模块顶层声明占位（undefined 起步）
let fcSidebarShow;
async function loadPorts() {
  try {
    const r = await fetch('/api/ports');
    const j = await r.json();
    const connPort = $('connPort');
    connPort.innerHTML = '';
    if (!j.ports.length) {
      connPort.innerHTML = '<option value="">（无可用串口）</option>';
      return;
    }
    j.ports.forEach(p => {
      const o = document.createElement('option');
      o.value = p.device;
      o.textContent = `${p.device} — ${p.description}`;
      connPort.appendChild(o);
    });
    const connBaud = $('connBaud');
    connBaud.innerHTML = '';
    (j.bauds || [115200]).forEach(b => {
      const o = document.createElement('option');
      o.value = b; o.textContent = b;
      if (b === 115200) o.selected = true;
      connBaud.appendChild(o);
    });
  } catch(e) {}
}

async function _recentAdd(item) {
  // 回归测试模式不写用户 config：headless 测试会打开 fixtures/终端，
  // 测试条目不能进锚点 config.json。
  if (window.__FC_REGRESSION) return;
  // 记录最近打开（失败静默——列表是辅助功能，不能阻塞连接流程）。
  // 后端响应带去重后的最新列表，直接同步进 _recentList 再渲染。
  try {
    const r = await fetch('/api/recent', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(item)});
    const j = await r.json();
    if (j.ok && Array.isArray(j.recent)) _recentList = _recentDropClaude(j.recent);
    renderRecentList();
  } catch(e) {}
}

// 一次建连最多等多久（秒）。嵌入式设备的 dropbear 可能 15~20 秒才发 SSH banner（实测某台要
// 20.2s），后端的握手超时也是 120s——两边对齐：到点前端就取消那次建连，后端把刚建好的关掉，
// 不给设备留一条没人用的会话
const CONNECT_TIMEOUT = 120;
// 建连请求发出到收到回话的上限（秒）。后端收到请求毫秒级就回；超过这个数说明请求还排在浏览器
// 里没发出去（同一来源的连接额度被占满），干等没有意义
const CONNECT_REQUEST_TIMEOUT = 30;

// 一条建连的流程，四种连接共用：请求立即回「连接中」→ 先把终端建出来、盖上遮罩 → 结果回来再收尾。
// 不等建连的请求（用户拍板「ssh等不能有上限，不能让我链接阻塞」）：浏览器对同一来源只给 6 条
// 连接，额度里已有 AI 流、harness 流与终端合并流，同步等建连时 3 个以上慢速 SSH 就把余量占满，
// 后面的建连请求根本发不出去，倒计时却照走。取消用**逐次令牌**——后端按 token 打标记，这次建连
// 结束即作废；别按 port_id 打裸标记：会「旧标记杀新连接」「误杀双开的另一条会话」。
// spec = {
//   body:   /api/connect 的请求体（令牌在这里加），
//   task:   { type, title, detail, okTitle, failTitle }  通知条与失败提示的文案，
//   meta:   (j) => buildTerminal 的 meta（端口 ID 与代次之外的部分），
//   recent: (j) => 最近打开的条目，建成才记，
//   quiet:  连接弹窗路径：不建通知条（进度与取消在终端的遮罩上），没建成把弹窗重新打开、原因写在
//           里面——表单里填的还在，改一下就能重试，
//   focus:  建成后把焦点落到终端上（本地终端：打开即可敲），
// }
// 返回接口的响应：{ ok, pending, port_id, gen }，或当场回绝的 { ok: false, err }。
async function _connectStart(spec) {
  const token = 'ct-' + Date.now().toString(36) + '-' +
                Math.random().toString(36).slice(2, 10);
  const ctl = new AbortController();
  const task = spec.task;
  // 这件事怎么停的：通知条上点了取消或它自己到点（通知条已经收口，这里不再改它）；请求超时
  const st = { conn: null, byNotice: false, reqTimeout: false };
  // 任务型通知：转圈常驻，结果出来变 ✓/✗（多连接并发时各自一条向上堆叠）
  const nid = spec.quiet ? null : notifyTask({
    type: task.type, title: task.title, detail: task.detail,
    countdown: CONNECT_TIMEOUT,
    onCancel: () => {
      st.byNotice = true;
      // 终端还没建出来（请求还没回话）：放弃这次请求；建出来了：取消后端那次建连、本地收场
      if (st.conn && st.conn.cancelConnect) { st.conn.cancelConnect({ok: false, err: '已取消', silent: true}); return; }
      try { ctl.abort(); } catch (_) {}
    },
  });
  const reqTimer = timeout(() => {
    st.reqTimeout = true;
    try { ctl.abort(); } catch (_) {}
  }, CONNECT_REQUEST_TIMEOUT * 1000);
  let j = null;
  try {
    const r = await fetch('/api/connect', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(Object.assign({}, spec.body, {conn_token: token})),
      signal: ctl.signal,
    });
    j = await r.json();
  } catch (e) {
    // 没拿到回话（点了取消、请求超时、网络出错）：后端可能已经收到并起了建连线程——补一次取消。
    // 不补的话它建成了没人认领：串口被占死，设备上留一条没人用的会话
    fetch('/api/connect/cancel', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({conn_token: token})}).catch(() => {});
    if (st.byNotice) return {ok: false, err: '已取消'};   // 用户点的就是通知条上的取消，或它到点了：通知条已收口
    const err = st.reqTimeout
      ? '连接请求 ' + CONNECT_REQUEST_TIMEOUT + ' 秒没有回话（浏览器的连接额度可能被占满），请重试'
      : String(e);
    if (nid) notifyTaskDone(nid, {ok: false, title: task.failTitle, detail: err, ms: 8000});
    return {ok: false, err: task.failTitle + '：' + err};
  } finally {
    clearTimeout(reqTimer);
  }
  if (!j.ok) {
    if (nid) notifyTaskDone(nid, {ok: false, title: task.failTitle, detail: j.err || '未知错误', ms: 8000});
    return j;
  }
  // 「连接中」：先把终端建出来。gen 是这一条连接的代次：端口 ID 关掉重开会复用，共用流靠它不把
  // 旧连接的迟到帧发给新终端。建终端抛出时它已撤掉共用流的登记，后端那次建连由这里取消——
  // 不取消的话它建成了没人管，占着设备的会话名额
  let conn;
  try {
    conn = buildTerminal(j.port_id, Object.assign(spec.meta(j), {
      gen: j.gen,
      connecting: {token, timeoutSec: CONNECT_TIMEOUT, detail: task.detail},
    }));
  } catch (e) {
    fetch('/api/connect/cancel', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({conn_token: token})}).catch(() => {});
    if (nid) notifyTaskDone(nid, {ok: false, title: task.failTitle, detail: '建终端失败：' + e, ms: 8000});
    return {ok: false, err: '建终端失败：' + e};
  }
  connections[j.port_id] = conn;
  st.conn = conn;
  conn.onConnectDone = (o) => _connectDone(spec, j, conn, nid, o);
  switchTab(j.port_id);
  refreshSidebar();
  refreshGlobalStatus();
  return j;
}

// 建连结果回来（终端核心结算后调）。成了：通知条变 ✓、记进最近打开。没建成：把占位的终端收掉，
// 再看是怎么没成的——通知条已经收口的不重复提示；超时给一条提示（这时用户多半已在别的标签上
// 干活，不把弹窗拽回来）；其余失败通知条变 ✗，连接弹窗路径把弹窗重新打开、原因写在里面。
// o.closed 为真是另一回事：等结果的终端被用户关掉了，终端已在收，这里只把转圈的通知条收口
function _connectDone(spec, j, conn, nid, o) {
  const task = spec.task;
  if (o.closed) {
    if (nid) notifyTaskDone(nid, {ok: false, title: '已取消：' + task.title, detail: '终端已关闭', ms: 2500});
    return;
  }
  if (o.ok) {
    if (nid) notifyTaskDone(nid, {ok: true, title: task.okTitle, detail: o.msg || task.detail});
    _recentAdd(spec.recent(j));
    if (spec.focus) timeout(() => { if (connections[j.port_id] === conn && conn.term) { try { conn.term.focus(); } catch (e) {} } }, 200);
    return;
  }
  const err = o.err || '未知错误';
  if (!o.silent) {
    if (nid) notifyTaskDone(nid, {ok: false, title: o.timeout ? '连接超时：' + task.title : task.failTitle,
                                  detail: err, ms: 8000});
    // 连接弹窗路径没有通知条：超时只给一条提示——这时用户多半已在别的标签上干活，不把弹窗拽回来
    else if (o.timeout) notifyPop(err, 6000, true, task.type);
  }
  closeConnection(j.port_id);
  if (spec.quiet && !o.silent && !o.timeout) {
    const errEl = $('connErr');
    errEl.textContent = '失败：' + err;
    errEl.classList.add('show');
    $('connModal').classList.add('show');
  }
}

async function connectPort(port, baud, quiet) {
  return _connectStart({
    quiet,
    body: {kind: 'serial', port, baud},
    task: {type: 'serial', title: `正在连接 ${port}`, detail: `串口 @${baud}`,
           okTitle: `已连接 ${port}`, failTitle: '串口连接失败'},
    meta: () => ({kind: 'serial', baud, label: port}),
    recent: () => ({type: 'serial', key: 'serial:' + port, label: `${port} @${baud}`, data: {port, baud}}),
  });
}

async function connectSSH(host, port, username, password, key_path, _quiet) {
  return _connectStart({
    quiet: _quiet,
    body: {kind: 'ssh', host, port, username, password, key_path},
    task: {type: 'ssh', title: `正在连接 ${username}@${host}:${port}`, detail: 'SSH 握手',
           okTitle: `已连接 ${username}@${host}:${port}`, failTitle: `SSH 连接失败 ${host}:${port}`},
    // 双开实例标签区分（后端序号 #2/#3… 只在多开时出现）
    meta: (j) => {
      const _dup = /#(\d+)$/.exec(j.port_id);
      return {kind: 'ssh', label: `${username}@${host}` + (_dup ? ` ·${_dup[1]}` : ''), host, user: username};
    },
    // 密码随记录保存（本机工具、用户明确要求保存账号密码），快捷重开免重输
    recent: () => ({type: 'ssh', key: `ssh:${host}:${port}:${username}`, label: `${username}@${host}:${port}`,
                    data: {host, port, username, password: password || '', key_path: key_path || ''}}),
  });
}

async function connectTelnet(host, port, quiet) {
  return _connectStart({
    quiet,
    body: {kind: 'telnet', host, port},
    task: {type: 'telnet', title: `正在连接 ${host}:${port}`, detail: 'Telnet',
           okTitle: `已连接 ${host}:${port}`, failTitle: `Telnet 连接失败 ${host}:${port}`},
    meta: () => ({kind: 'telnet', label: `${host}:${port}`, host}),
    recent: () => ({type: 'telnet', key: `telnet:${host}:${port}`, label: `${host}:${port}`, data: {host, port}}),
  });
}

// 本地终端（用户需求）：起来直接就是可敲命令的 shell 窗口
// 名字映射必须在 connectShell 之前定义：const 有 TDZ，函数体虽在调用时才求值，
// 但把常量放前面能消除「先调后定义」的阅读歧义。
const SHELL_LABEL = { cmd: '命令提示符', powershell: 'PowerShell', pwsh: 'PowerShell 7', bash: 'Git Bash' };
async function connectShell(shell, cwd, quiet) {
  return _connectStart({
    quiet,
    focus: true,
    body: {kind: 'shell', shell, cwd},
    task: {type: 'shell', title: '正在打开终端', detail: SHELL_LABEL[shell] || shell,
           okTitle: '已打开 ' + (SHELL_LABEL[shell] || '终端'), failTitle: '打开终端失败'},
    meta: (j) => {
      const _dup = /:(\d+)$/.exec(j.port_id);
      const _name = (SHELL_LABEL[shell] || '终端');
      return {kind: 'shell', label: _name + (_dup && +_dup[1] > 1 ? ' ·' + _dup[1] : ''),
              shell, cwd: j.cwd || cwd || ''};   // j.cwd：留空时后端解析成的主目录
    },
    recent: (j) => ({type: 'shell', key: `shell:${shell}:${cwd || ''}`,
                     label: (SHELL_LABEL[shell] || '终端') + (cwd ? ' · ' + cwd : ''), data: {shell, cwd: cwd || ''}}),
  });
}

function closeConnection(portId) {  // 编辑器族/web 直调这里会绕过完整 dispose——见下
  // 编辑器族（edit/hex/diff/bindiff/web）必须走 tabClose 的完整关闭链
  // （editor.js 在 tab 注册表登记）：dispose REST + resize/layout 监听清理 +
  // _webActivePid 清理只有那条链做；落本函数通用清理 = 控件永不 Dispose +
  // 幽灵监听发 layout(0,0,0,0) 把全部存活网页控件缩成 50×50（侧栏 ✕ 与
  // 抽屉批量关闭两条路径可达），泄漏也是完整 dispose 的 5 倍
  //（3.1MB/次 vs 0.58MB）。关闭入口没登记时 tabClose 判空即返回，不落
  // 通用清理去发必 404 的 /api/disconnect。
  if (/^(edit|hex|diff|bindiff|web):/.test(portId)) {
    tabClose(portId); return;   // 产品路径统一走编辑器族的关闭链
  }
  fetch('/api/disconnect', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({port_id: portId})});
  const conn = connections[portId];
  if (conn) {
    // 各域登记的清理 + 作废这个标签页的销毁信号；要在拆 DOM 之前
    runTabDisposed(conn);
    if (conn._webgl) { try { conn._webgl.dispose(); } catch(e){} }  // 释放 GPU 资源
    if (conn.term) { try { conn.term.dispose(); } catch(e){} }
    // 微批发送的 pending 定时器清理（防关闭后误发）
    if (conn._sendTimer) { clearTimeout(conn._sendTimer); conn._sendTimer = null; }
    // 自绘滚动条清理（terminal-core _termSbInit 的周期兜底计时器；DOM 随 wrap.remove 走）
    if (conn._sb) { clearInterval(conn._sb.timer); conn._sb = null; }
    // 终端壳的 React 根（在拆 wrap 之前卸掉；失败回滚 / 正常关 tab 都走这里）
    if (typeof conn._shellUnmount === 'function') { try { conn._shellUnmount(); } catch(_){} }
    // 面板类 tab（proxy 等）从侧栏 ✕ 关闭也落本函数，轮询定时器必须清——
    // proxy 的 pollTimer（3s /api/proxy/status）+ tickTimer（1s）不清会
    // 空转到退出，脱离 DOM 的 display 残留让面板自停条件永不成立。
    // 清理面对齐 _edCloseNow
    if (conn.pollTimer) { clearInterval(conn.pollTimer); conn.pollTimer = null; }
    if (conn.tickTimer) { clearInterval(conn.tickTimer); conn.tickTimer = null; }
    if (conn.diskWatchTimer) { clearInterval(conn.diskWatchTimer); conn.diskWatchTimer = null; }
    // 一次性微批/高亮定时器补清（200-500ms 悬挂窗口内不该再触发；
    // _kwTimer 到期还会在已 dispose 的 term 上抛未捕获异常）
    if (conn._resizeTimer) { clearTimeout(conn._resizeTimer); conn._resizeTimer = null; }
    if (conn._writeFlushTimer) { clearTimeout(conn._writeFlushTimer); conn._writeFlushTimer = null; }
    if (conn._kwTimer) { clearTimeout(conn._kwTimer); conn._kwTimer = null; }
    conn.tab.remove();
    conn.wrap.remove();
    removeConn(conn);
  }
  // 共用流的登记按 portId 记，不看连接在不在表里：建终端那一步抛了异常时连接表里没有它，
  // 流登记却已经做了——放进上面那个 if 的话，这种登记没有任何入口能撤
  closeTermStreamIfIdle(portId);
  // 切换到第一个可用标签（复用全局 sortKeyFn）
  const remaining = Object.keys(connections).sort((a, b) => {
    const ka = sortKeyFn(a), kb = sortKeyFn(b);
    return ka[0] !== kb[0] ? ka[0] - kb[0] : (ka[1] < kb[1] ? -1 : ka[1] > kb[1] ? 1 : 0);
  });
  // 清理面对齐 _edCloseNow：关的不是活动 tab 不动激活态；
  // 关的是活动 tab 优先回「来时的 tab」（switchTab 记录），无来路才回排序首位
  // ——关后台 tab 也不把用户从当前视图拽走
  const back = takeTabBack();
  if (remaining.length) {
    if (activePortId === portId) {
      // 自动回切不计 MRU（与 harness 关 tab 同约定）
      switchTab(back && connections[back] ? back : remaining[0], true);
    }
  } else {
    set_activePortId(null);
    termArea.innerHTML = '<div class="empty-state"><div class="big-icon"><svg width="30" height="30" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 2.5v3M10.5 2.5v3"/><path d="M4 5.5h8v2a4 4 0 0 1-8 0z"/><path d="M8 11.5v2"/></svg></div><div class="title">暂无连接</div><div class="desc">点击顶部「新建连接」选择串口或 SSH，支持同时监控多个连接。每个连接独立标签页，互不干扰。</div></div>';
  }
  refreshSidebar();
  refreshGlobalStatus();
}

function refreshSidebar() {
  const ids = Object.keys(connections);
  $('portCount').textContent = ids.length;
  if (!ids.length) {
    if (_sidebarKey !== 'empty') {
      _sidebarKey = 'empty';
      _portStore.set({ rows: [] });
    }
    return;
  }
  // 排序：串口[0] < SSH[1] < 日志[2]（sortKeyFn 全局定义，closeConnection/closeLogViewer 复用）
  ids.sort((a, b) => {
    const ka = sortKeyFn(a), kb = sortKeyFn(b);
    return ka[0] !== kb[0] ? ka[0] - kb[0] : (ka[1] < kb[1] ? -1 : ka[1] > kb[1] ? 1 : 0);
  });
  // 脏检查：连接集合 + active tab + 各 tab 标题 变化才重建整份行快照；
  // 行数（每次刷新必变）只更新对应 span 文本，避免 5s/30s 轮询一次全量重渲叠加重排
  const key = ids.join('|') + '#' + activePortId + '#' + ids.map(pid => (connections[pid].meta && connections[pid].meta.label) || '').join('|');
  if (key !== _sidebarKey) {
    _sidebarKey = key;
    const rows = [];
    ids.forEach(pid => {
      const conn = connections[pid];
      // 畸形 conn（meta 缺失）跳过本行而非抛 TypeError：forEach 中段抛出会
      // 留下「计数已写、列表空白」的撕裂态（5s 轮询每轮重抛，侧栏永久空白）
      if (!conn || !conn.meta) { console.warn('skip malformed conn', pid); return; }
      rows.push(_portRow(pid, conn, pid === activePortId));
    });
    _portStore.set({ rows });
    _syncRowTexts(ids);
  } else {
    // 只更新行数（轻量：改 textContent，不重建 React 行）
    _syncRowTexts(ids);
  }
}
let _sidebarKey = '';

/** 把行数文本直接写进 DOM，不重建 React 行：编辑器 tab 显示字符数，其余显示行数。
 *  快照换新之后也要再写一遍——新快照里的行数与上一份相同（变了又恰好回到原值）时 React 不碰
 *  那个节点，上一次轻量写进去的旧文本会一直留到下一次轮询。还没画出来的行查不到节点，跳过。 */
function _syncRowTexts(ids) {
  ids.forEach(pid => {
    const el = portList.querySelector(`.port-item[data-port-id="${CSS.escape(pid)}"] [data-rows]`);
    const conn = connections[pid];
    if (!el || !conn || !conn.meta) return;
    const isEdit = conn.meta.kind === 'editor';
    const n = isEdit ? editorStatText(conn)
      : conn.term ? conn.term.buffer.active.length
      : (conn.logState ? conn.logState.total : 0);
    const t = isEdit ? n : n + ' 行';
    if (el.textContent !== t) el.textContent = t;
  });
}

/** 一行的快照：类名、标题、name/desc 的内层 HTML 与点击去向都在这里定，React 只按快照画。
 *  内层 HTML 沿用既有模板串（含内联 SVG 图标），整段写进 .name / .desc，不多包一层元素。 */
function _portRow(pid, conn, active) {
  const isSSH = conn.meta.kind === 'ssh';
  const isTelnet = conn.meta.kind === 'telnet';
  const isLog = conn.meta.kind === 'log';
  const isEdit = conn.meta.kind === 'editor' || conn.meta.kind === 'hex' || conn.meta.kind === 'diff' || conn.meta.kind === 'bindiff';
  const isShell = conn.meta.kind === 'shell';
  const isHarness = conn.meta.kind === 'harness';
  // 版本面板（独立主区 tab）无连接语义，关闭走 closeEditorTab
  // （触发 _edCloseNow 的清理链）；误走 closeConnection 会发必然 404 的
  // /api/disconnect
  const isVcs = conn.meta.kind === 'vcs';
  // R-命名统一：网页 tab 副行显示当前站点（host+路径），不落串口兜底
  const isWeb = conn.meta.kind === 'web';
  const webUrlDesc = isWeb ? (() => {
    const u = conn._ctlUrl || (conn._nav && conn._nav.stack && conn._nav.stack[conn._nav.idx]) || '';
    try {
      const x = new URL(u);
      return (x.host + (x.pathname && x.pathname !== '/' ? x.pathname : '')).slice(0, 40);
    } catch (_) { return String(u).slice(0, 40); }
  })() : '';
  // 编辑类 tab desc 前缀用后缀专属 SVG 图标（file-icons.js）；hex/对比/日志
  // 用 icons.js 线性图标（内联位加 vertical-align 对齐）
  const edIcon = (isEdit && conn.meta.kind === 'editor') ? fileIconHtml(conn.meta.label || '', 12) + ' 笔记'
                : conn.meta.kind === 'bindiff' ? '<span>' + ICO16.compare + '</span> bin 对比'
                : isEdit ? (conn.meta.kind === 'hex' ? '<span>' + ICO16.wrench + '</span> hex'
                          : '<span>' + ICO16.compare + '</span> 对比')
                : isLog ? '<span>' + ICO16.log + '</span> 日志' : '';
  // 编辑器/hex/对比外部文件副行显示【相对根路径】（用户点名
  //「打开的文件显示具体路径」）——VSCode OPEN EDITORS 同款信息密度。
  // 相对化由 tree-fileops.js 在 tab 注册表登记（setPathTail），侧栏不
  // 直接依赖文件树
  // descHtml 那边 harness 行不整体转义（带内联图标），目录名只能在这里自己转
  const cwdTail = esc((conn.meta.cwd || '').split(/[\\\\/]/).pop() || '');
  const descText = isSSH ? `SSH · ${conn.meta.host || ''}` : isTelnet ? `Telnet · ${conn.meta.host || ''}` : isShell ? `终端 · ${SHELL_LABEL[conn.meta.shell] || conn.meta.shell || ''}${conn.meta.cwd ? ' · ' + String(conn.meta.cwd).split(/[\\/]/).pop() : ''}` : (isEdit || isLog) ? (conn.extPath ? esc(pathTail(conn.extPath)) : edIcon) : isVcs ? 'git / svn 工作副本' : isHarness ? `<span class="claude-ico"></span> Claude 对话 · ${cwdTail}` : isWeb ? webUrlDesc : `${conn.meta.baud || ''} baud`;
  // 字符数 / 行列文本：编辑器族通用，editor.js 在 tab 注册表登记
  const rowCount = conn.term ? conn.term.buffer.active.length : (conn.logState ? conn.logState.total : (isEdit ? editorStatText(conn) : 0));
  // 编辑器类 tab：未保存时名字带 * + dirty 类（led 橙色，与 _edMarkTab 同步）
  const isDirty = isEdit && conn.dirty;
  const rowsText = isEdit ? rowCount : rowCount + ' 行';
  return {
    pid,
    active,
    dirty: isDirty,
    nameHtml: (isDirty ? '*' : '') + esc(conn.meta.label || pid),
    descHtml: ((isEdit || isLog || isHarness || isVcs) ? descText : esc(descText)) +
              (isWeb ? '' : ' · <span class="baud" data-rows>' + rowsText + '</span>'),
    title: conn.extPath || '',   // React 属性原样写入文本，不能再 esc（否则 & 变 &amp; 显示出来）
    closeTitle: isLog ? '关闭' : '断开',
    // 关闭去向：log / harness 各自在 tab 注册表登记了关闭函数，编辑器族与版本
    // 面板走注册表的通用关闭（editor.js 登记）；其余类型仍走 closeConnection
    // 的通用清理
    viaTab: isLog || isEdit || isHarness || isVcs,
  };
}


async function refreshGlobalStatus() {
  try {
    const r = await fetch('/api/status');
    const j = await r.json();
    // 此函数仍被 init.js/连接流程调用——保留 /api/status 探活语义，
    // 元素不在就静默。
    const gs = $('globalStatus');
    if (gs) {
      const n = Object.keys(j.ports || {}).length;
      gs.textContent = n + ' 个连接';
      $('globalDot').className = 'dot' + (n ? ' on' : '');
    }
  } catch(e) {}
}

// ============================================================
// 键盘输入（xterm 自带输入，cmdInput 隐藏框不承载焦点；
// 这里仅保留全局快捷键：Ctrl+End 跳底、Ctrl+L 清屏等）
// ============================================================
document.addEventListener('keydown', (e) => {
  // 文档内搜索（可配置，默认 Ctrl+F；loose=宽松，不排 Shift）：
  // 日志 tab → 激活底部查找分栏
  const _docHit = hkMatch(e, _HK && _HK.docSearch, true);
  if (_docHit && activePortId) {
    const conn = connections[activePortId];
    // 按类型的处理由各类型在 tab 注册表登记（docSearch），侧栏不写死
    // 按 kind 调日志查看器
    const spec = conn && conn.meta && tabKindSpec(conn.meta.kind);
    if (spec && typeof spec.docSearch === 'function') {
      e.preventDefault();
      spec.docSearch(conn);
      return;
    }
  }
  if (!activePortId) return;
  const conn = connections[activePortId];
  if (!conn) return;
  const pid = activePortId;
  // 断连 overlay 可见时按 R 立即重连（类 MobaXterm；焦点不在终端时走这里，
  // 终端内由 xterm attachCustomKeyEventHandler 同款处理——xterm 吞按键，document 收不到）
  if (!e.ctrlKey && !e.altKey && (e.key === 'r' || e.key === 'R') &&
      conn.discOverlay && conn.discOverlay.classList.contains('show')) {
    e.preventDefault();
    triggerReconnect(pid, conn);
    return;
  }
  // 只在 xterm 未获焦点时拦截这些全局快捷键，避免与 xterm 输入冲突
  if (e.ctrlKey && e.key === 'End') { e.preventDefault(); jumpToBottom(pid); return; }
});

// 点击终端区聚焦 xterm（但点击搜索分栏/输入框时不抢焦点，让用户能正常输入）
document.addEventListener('click', (e) => {
  if (!activePortId) return;
  // 点击落在搜索分栏内（输入框/结果列表/分隔条）→ 不抢焦点
  if (e.target.closest('.term-search-pane') || e.target.closest('.term-search-splitter')) return;
  if (e.target.closest('.output-wrap')) {
    const conn = connections[activePortId];
    if (conn) try { conn.term.focus(); } catch(err){}
  }
});

// ============================================================
// 顶栏按钮
// ============================================================
$('btnNewConn').onclick = async () => {
  await loadPorts();
  // 清掉上次连接的内联错误
  const errEl = $('connErr'); if (errEl) { errEl.classList.remove('show'); errEl.textContent = ''; }
  // 每次打开重置为默认（串口 + 密码认证），避免残留上次的 SSH/密钥选择
  _connType = 'serial'; _sshAuth = 'password';
  document.querySelectorAll('.conn-type-btn').forEach(b => b.classList.toggle('active', b.dataset.type === 'serial'));
  document.querySelectorAll('.conn-auth-btn').forEach(b => b.classList.toggle('active', b.dataset.auth === 'password'));
  // 注意：显示时必须设 'flex'（而非 ''）——两个字段块是 flex 列布局（gap 撑内部间距），
  // 设 '' 会回退成默认 block，内部 gap 失效、间距又挤回老样子
  $('connSerialFields').style.display = 'flex'; $('connSSHFields').style.display = 'none';
  // telnet/shell 字段块也要复位——上次停在 telnet 时重开弹窗字段还亮着不行
  $('connTelnetFields').style.display = 'none';
  $('connShellFields').style.display = 'none';
  $('btnRefreshPorts').style.display = '';   // 刷新按钮只跟串口（SSH 不需要枚举端口）
  $('connAuthPassword').style.display = ''; $('connAuthKey').style.display = 'none';
  $('connModal').classList.add('show');
};
$('connClose').onclick = () => $('connModal').classList.remove('show');
$('connCancel').onclick = () => $('connModal').classList.remove('show');
// 密码显隐：白色描边眼睛按钮（框外右侧）。点一下显示密码（眼睛划线），
// 再点恢复掩码。pywebview/WebView2 不会给 type=password 渲染原生眼睛，
// 按钮必须自加。
const _connPassInput = $('connPass'), _connPassToggle = $('connPassToggle');
if (_connPassInput && _connPassToggle) {
  // 眼睛图标语义（用户实锤反直觉）：图标表示【当前状态】——
  // 明文可见 = 开眼，掩码隐藏 = 闭眼/划线眼。
  const EYE_OPEN_SVG = _connPassToggle.innerHTML;
  const EYE_OFF_SVG = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
    <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"></path>
    <line x1="1" y1="1" x2="23" y2="23"></line>
  </svg>`;
  const _passSyncEye = () => {
    const showing = _connPassInput.type === 'text';
    _connPassToggle.innerHTML = showing ? EYE_OPEN_SVG : EYE_OFF_SVG;
    _connPassToggle.title = showing ? '密码可见中，点击隐藏' : '密码已隐藏，点击显示';
  };
  _connPassToggle.onclick = () => {
    _connPassInput.type = _connPassInput.type === 'text' ? 'password' : 'text';
    _passSyncEye();
  };
  _passSyncEye();   // 初始态同步
}

// 连接类型切换（串口/SSH）
let _connType = 'serial';
document.querySelectorAll('.conn-type-btn').forEach(btn => {
  btn.onclick = () => {
    _connType = btn.dataset.type;
    document.querySelectorAll('.conn-type-btn').forEach(b => b.classList.toggle('active', b === btn));
    $('connSerialFields').style.display = _connType === 'serial' ? 'flex' : 'none';
    $('connSSHFields').style.display = _connType === 'ssh' ? 'flex' : 'none';
    $('connTelnetFields').style.display = _connType === 'telnet' ? 'flex' : 'none';
    $('connShellFields').style.display = _connType === 'shell' ? 'flex' : 'none';
    $('btnRefreshPorts').style.display = _connType === 'serial' ? '' : 'none';
  };
});
// SSH 认证方式切换（密码/密钥）
let _sshAuth = 'password';
document.querySelectorAll('.conn-auth-btn').forEach(btn => {
  btn.onclick = () => {
    _sshAuth = btn.dataset.auth;
    document.querySelectorAll('.conn-auth-btn').forEach(b => b.classList.toggle('active', b === btn));
    $('connAuthPassword').style.display = _sshAuth === 'password' ? '' : 'none';
    $('connAuthKey').style.display = _sshAuth === 'key' ? '' : 'none';
  };
});

// 连接流程：确认 → 按钮短暂「连接中…」→ 接口立即回「连接中」，这时就关弹窗，进度、倒计时与取消都在
// 终端的遮罩上（见 _connectStart）。当场回绝的（没填主机、同目标正在连接）红字留在弹窗里；建连
// 后来没建成的，_connectDone 把弹窗重新打开、原因写在里面
$('connConfirm').onclick = async () => {
  const errEl = $('connErr');
  errEl.classList.remove('show'); errEl.textContent = '';
  let j = null;
  const btn = $('connConfirm'), oldText = btn.textContent;
  btn.disabled = true;
  try {
    if (_connType === 'ssh') {
      const host = $('connHost').value.trim();
      const port = $('connSshPort').value.trim() || '22';
      const username = $('connUser').value.trim();
      if (!host || !username) { errEl.textContent = '请填主机和用户名'; errEl.classList.add('show'); return; }
      const password = _sshAuth === 'password' ? $('connPass').value : '';
      const key_path = _sshAuth === 'key' ? $('connKeyPath').value.trim() : '';
      if (_sshAuth === 'key' && !key_path) { errEl.textContent = '请填写密钥路径'; errEl.classList.add('show'); return; }
      // 密码可为空（部分设备空密码可进），后端自动处理
      btn.textContent = '连接中…';
      j = await connectSSH(host, port, username, password, key_path, true);
    } else if (_connType === 'telnet') {
      const host = $('connTelnetHost').value.trim();
      const port = $('connTelnetPort').value.trim() || '23';
      if (!host) { errEl.textContent = '请填主机地址'; errEl.classList.add('show'); return; }
      btn.textContent = '连接中…';
      j = await connectTelnet(host, port, true);
    } else if (_connType === 'shell') {
      const shell = $('connShellKind').value || 'cmd';
      const cwd = $('connShellCwd').value.trim();
      // 非空时必须是绝对路径（Windows 盘符或 UNC），否则后端子进程 cwd 会
      // 相对工具进程解析，用户看到「目录不存在」却不知为何
      if (cwd && !/^[a-zA-Z]:[\\/]|^\\\\/.test(cwd)) {
        errEl.textContent = '工作目录请填绝对路径，如 D:\\AI\\前端控制台';
        errEl.classList.add('show'); return;
      }
      btn.textContent = '打开中…';
      j = await connectShell(shell, cwd, true);
    } else {
      const port = $('connPort').value, baud = $('connBaud').value;
      if (!port) { errEl.textContent = '请选择串口'; errEl.classList.add('show'); return; }
      btn.textContent = '连接中…';
      j = await connectPort(port, baud, true);
    }
    if (j && j.ok) $('connModal').classList.remove('show');
    else { errEl.textContent = '失败：' + ((j && j.err) || '未知错误'); errEl.classList.add('show'); }
  } finally {
    btn.disabled = false; btn.textContent = oldText;
  }
};
$('btnRefreshPorts').onclick = async () => { await loadPorts(); showBanner('串口端口已刷新'); };
// 终端工作目录选择器（复用 pywebview 原生目录对话框，同 tftp 的写法）
const _shPick = $('connShellCwdPick');
if (_shPick) _shPick.onclick = async () => {
  try {
    if (!(window.pywebview && window.pywebview.api && window.pywebview.api.pick_dir))
      throw new Error('no-bridge');
    let d = await window.pywebview.api.pick_dir();
    if (Array.isArray(d)) d = d[0] || '';
    if (d) $('connShellCwd').value = d;
  } catch (e) {
    showBanner('目录选择器暂不可用，可直接输入路径', 3000, true);
  }
};

// 终端功能按钮（暂停/清屏/^C/^D/时间戳等）在各连接区顶部工具栏
// （terminal-core.js buildTerminal 内，仿日志 tab 的 log-viewer-toolbar），
// tab 栏保持整洁——按钮只作用于所属连接，不作用于全局活动 tab。
// 「关于」按钮在 js/theme.js（换肤）。
// 顶栏「打开日志目录」入口在日志库弹窗内（btnLogDirOpen）

// ============================================================
// 最近打开（SSH/串口/文件 快捷重开，后端 config.json 持久化 + 自动去重）
// ============================================================
const RECENT_ICON = { ssh: '<span>' + ICO16.link + '</span>', serial: '<span>' + ICO16.plug + '</span>', telnet: '<span>' + ICO16.monitor + '</span>', shell: '<span>' + ICO16.terminal + '</span>' };  // 类型区分图标（file 按后缀动态生成 fileIconHtml）
const RECENT_TYPE_NAME = { ssh: 'SSH', serial: '串口', telnet: 'Telnet', file: '文件', shell: '终端' };
let _recentList = [];
// 「最近」里没有 claude 条目（用户令：CLI 终端那种方式整个退役）。
// 用户 config 的 recent 存量里可能还留着旧条目，读到就丢——三处给 _recentList
// 赋值的地方都过这一道，界面上不出现、也没有点击分支。
function _recentDropClaude(list) {
  return (Array.isArray(list) ? list : []).filter(it => it && it.type !== 'claude');
}

async function loadRecentList() {
  try {
    const r = await fetch('/api/recent');
    const j = await r.json();
    if (j.ok) { _recentList = _recentDropClaude(j.recent); renderRecentList(); }
  } catch(e) {}
}
function renderRecentList() {
  // 快照交给 React：置顶区单独一组，其余按类型分组，组内保持原新→旧顺序
  const pinned = _recentList.map((it, i) => ({ it, i })).filter(x => x.it.pin).map(x => _recentRow(x.it, x.i, true));
  const groups = [
    { type: 'serial', name: '串口' },
    { type: 'file',   name: '文件' },
    { type: 'ssh',    name: 'SSH' },
    { type: 'telnet', name: 'Telnet' },
    { type: 'shell',  name: '终端' },
  ].map(g => ({
    type: g.type,
    headHtml: `${RECENT_ICON[g.type] || '·'} ${g.name}`,
    items: _recentList.map((it, i) => ({ it, i })).filter(x => x.it.type === g.type && !x.it.pin)
      .map(x => _recentRow(x.it, x.i, false)),
  }));
  _recentStore.set({ items: _recentList, pinned, groups });
}

/** 一条最近记录的快照：图标、名字内层 HTML、悬停提示。 */
function _recentRow(it, i, pinned) {
  // file 类型按后缀出专属 SVG 图标（file-icons.js），其余用类型图标
  const ico = it.type === 'file' ? fileIconHtml(it.label || it.data?.name || '', 14)
                                 : (RECENT_ICON[it.type] || '·');
  // 固定项显示形态=「类型前缀 label」（如 串口 COM1 @115200），
  // 不依赖分组头
  const nameHtml = pinned
    ? `<span class="pin-type">${esc(RECENT_TYPE_NAME[it.type] || it.type)}</span> ${esc(it.label)}`
    : esc(it.label);
  return { it, i, iconHtml: ico, nameHtml, tip: `${RECENT_TYPE_NAME[it.type]} · ${it.label}（点击快速打开）` };
}

async function toggleRecentPin(it) {
  if (!it || !it.key) return;
  try {
    const r = await fetch('/api/recent', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pin_toggle: it.key }) });
    const j = await r.json();
    if (j.ok && Array.isArray(j.recent)) {
      _recentList = _recentDropClaude(j.recent);
      renderRecentList();
    } else if (j.err) showBanner('固定失败：' + j.err, 2500, true);
  } catch (e) { showBanner('固定失败: ' + e, 2500, true); }
}

async function removeRecentItem(i) {
  const kept = _recentList.filter((_, idx) => idx !== i);
  try {
    await fetch('/api/recent', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({replace: kept})});
    _recentList = kept;
    renderRecentList();
  } catch(e) { showBanner('移除失败', 3000, true); }
}

function openRecentItem(it) {
  if (it.type === 'serial') {
    const d = it.data || {};
    connectPort(d.port, d.baud || 115200);
  } else if (it.type === 'ssh') {
    const d = it.data || {};
    connectSSH(d.host, d.port || '22', d.username, d.password || '', d.key_path || '');
  } else if (it.type === 'telnet') {
    const d = it.data || {};
    connectTelnet(d.host, d.port || '23');
  } else if (it.type === 'shell') {
    const d = it.data || {};
    connectShell(d.shell || 'cmd', d.cwd || '');
  } else if (it.type === 'file') {
    // 文件类最近项的重开整体交给文件分发注册表（core/file-open.js）：各查看
    // 器的 buildXxxTab 与编辑器的打开函数都归编辑器域 / 文档域，侧栏不直接
    // 依赖它们。
    openRecent(it);
  }
}

// 侧栏双 sheet 切换（打开 / 最近）
document.querySelectorAll('.sidebar-sheet-tab').forEach(tab => {
  tab.onclick = () => {
    document.querySelectorAll('.sidebar-sheet-tab').forEach(t => t.classList.toggle('active', t === tab));
    document.querySelectorAll('.sidebar-sheet-pane').forEach(p =>
      p.classList.toggle('active', p.dataset.sheet === tab.dataset.sheet));
  };
});

// ============================================================
// 侧栏最小化（VSCode Activity Bar 语义，用户定调）：
// « 收起为竖排图标条；图标条里点图标=展开到对应面板；底部 » =恢复上次
// 面板（"点击一个按键之后恢复成现在状态"）；状态存 localStorage 跨启动。
// ============================================================
(function () {
  const sb = document.getElementById('sidebar');
  const exp = document.getElementById('sbExpand');
  if (!sb || !exp) return;
  const KEY = 'sidebar_mini';
  let last = 'open';   // 收起时刻的活动面板（» 恢复目标）

  function activeSheet() {
    const t = document.querySelector('.sidebar-sheet-tab.active');
    return t ? t.dataset.sheet : 'open';
  }
  function syncRail() {
    const s = activeSheet();
    document.querySelectorAll('.sidebar-rail .rail-btn[data-sheet]').forEach(b =>
      b.classList.toggle('active', b.dataset.sheet === s));
  }
  function miniOn() {
    last = activeSheet();
    syncRail();
    sb.classList.add('mini');
    document.body.classList.add('sb-mini');   // 边缘手柄箭头翻转
    try { localStorage.setItem(KEY, '1'); } catch (_) {}
  }
  function miniOff(sheet) {
    sb.classList.remove('mini');
    document.body.classList.remove('sb-mini');
    try { localStorage.setItem(KEY, '0'); } catch (_) {}
    if (sheet) {
      const t = document.querySelector('.sidebar-sheet-tab[data-sheet="' + sheet + '"]');
      if (t) t.click();   // 复用现有 sheet 切换（面板/徽标联动全保）
    }
  }
  // 收放手柄（sidebar-resize.js 建，贴侧栏右缘垂直居中）→ CustomEvent 解耦；
  // 双态：展开态点 = 收起，mini 态点 = 恢复上次面板
  document.addEventListener('fc:sidebar-toggle', () => {
    sb.classList.contains('mini') ? miniOff(last) : miniOn();
  });
  exp.addEventListener('click', () => miniOff(last));
  document.querySelectorAll('.sidebar-rail .rail-btn[data-sheet]').forEach(b => {
    b.addEventListener('click', () => miniOff(b.dataset.sheet));
  });
  // 启动恢复形态（用户令「默认左边栏收起」）：无记录或上次收起 →
  // mini 图标条起步；仅当用户上次明确展开过（'0'）才展开起步
  try { if (localStorage.getItem(KEY) !== '0') miniOn(); } catch (_) { miniOn(); }

  // 供外部（editor.js 的全局 drop 分发）驱动：「把侧栏展开到某个 sheet」。
  // （用户令）拖文件到侧栏上就直接用工具打开，并让用户看见结果——
  // 侧栏收起成 44px 图标条时也要能拖（#sidebar 节点仍在，只是面板隐藏），
  // 拖完自动展开回「打开」页。
  fcSidebarShow = function (sheet) {
    try { miniOff(sheet || last); } catch (_) {}
  };
})();

// ============================================================
// 两个列表的 React 组件与挂载
// ============================================================
const _portStore = createStore({ rows: [] });
const _recentStore = createStore({ items: [], pinned: [], groups: [] });

function PortRow({ r, onClick }) {
  return (
    <div className={'port-item connected' + (r.active ? ' active' : '') + (r.dirty ? ' dirty' : '')}
         data-port-id={r.pid} onClick={onClick}>
      <span className="led"></span>
      <div className="info">
        <div className="name" dangerouslySetInnerHTML={{ __html: r.nameHtml }} />
        <div className="desc" title={r.title} dangerouslySetInnerHTML={{ __html: r.descHtml }} />
      </div>
      <div className="actions">
        <button data-close={r.pid} title={r.closeTitle}>{'✕'}</button>
      </div>
    </div>
  );
}

function PortList() {
  const rows = useSyncExternalStore(_portStore.subscribe, _portStore.get, _portStore.get).rows;
  if (!rows.length) {
    return <div className="empty-state" style={{ padding: '30px 10px' }}>
      <div className="desc">点击「新建连接」或「新建笔记」添加内容</div>
    </div>;
  }
  return rows.map(r => (
    <PortRow key={r.pid} r={r} onClick={(e) => {
      // hex 走 closeEditorTab（有脏确认）：落 closeConnection 会绕过
      // dirty 检查直接丢修改，还发一个必 404 的 /api/disconnect
      if (e.target.dataset.close) { e.stopPropagation(); r.viaTab ? tabClose(r.pid) : closeConnection(r.pid); return; }
      switchTab(r.pid);
    }} />
  ));
}

function RecentRow({ x, pinned, onRemove }) {
  const it = x.it;
  return (
    <div className={'recent-item t-' + it.type + (pinned ? ' pinned' : '')} title={x.tip}
         onClick={(e) => {
           if (e.target.dataset.del !== undefined) { e.stopPropagation(); onRemove(x.i); return; }
           openRecentItem(it);
         }}
         onContextMenu={(e) => {
           // （用户令）：右键菜单——固定/取消固定（无条件保存+置顶）
           e.preventDefault();
           buildCtxMenu(e.clientX, e.clientY, [
             { label: it.pin ? '取消固定' : '固定到置顶', action: () => toggleRecentPin(it) },
             { sep: true },
             { label: '从列表移除', action: () => onRemove(x.i) },
           ]);
         }}>
      <span className="ric" dangerouslySetInnerHTML={{ __html: x.iconHtml }} />
      <div className="info">
        <div className="name" dangerouslySetInnerHTML={{ __html: x.nameHtml }} />
      </div>
      <div className="actions"><button data-del={x.i} title="从列表移除">{'✕'}</button></div>
    </div>
  );
}

function RecentList() {
  const v = useSyncExternalStore(_recentStore.subscribe, _recentStore.get, _recentStore.get);
  if (!v.items.length) {
    return <div className="recent-empty">暂无记录<br />连接/打开文件后自动记录</div>;
  }
  const out = [];
  if (v.pinned.length) {
    // （用户令）：固定项置顶区——不按 SSH/串口分类，一行 = 类型前缀 + label
    out.push(<div key="ph" className="recent-group-head t-pin"
      dangerouslySetInnerHTML={{ __html: '◆ 置顶 <span class="g-line"></span>' }} />);
    for (const x of v.pinned) out.push(<RecentRow key={'p' + x.i} x={x} pinned onRemove={removeRecentItem} />);
  }
  for (const g of v.groups) {
    if (!g.items.length) continue;
    out.push(<div key={'g' + g.type} className={'recent-group-head t-' + g.type}
      dangerouslySetInnerHTML={{ __html: g.headHtml + ' <span class="g-line"></span>' }} />);
    for (const x of g.items) out.push(<RecentRow key={g.type + x.i} x={x} pinned={false} onRemove={removeRecentItem} />);
  }
  return out;
}

function mountLists() {
  const p = document.getElementById('portList');
  const r = document.getElementById('recentList');
  createRoot(p).render(<PortList />);
  createRoot(r).render(<RecentList />);
}


// ============================================================
// 日志库
// ============================================================

// 抽屉分组「全部关闭」的缺省分派 = 断开连接：串口/SSH/Telnet/
// shell 四种终端 tab 都走这里。由连接管理方（本文件）登记，底层枢纽不
// 反向引用本文件。
setDefaultTabGroupClose(function (pid) { closeConnection(pid); });

mountLists();

export { _recentAdd, closeConnection, loadPorts, loadRecentList, refreshGlobalStatus, refreshSidebar, renderRecentList, fcSidebarShow };