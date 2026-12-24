// AI 同屏终端（用户需求：AI 操作串口/SSH/Telnet/本地终端时，在 AI 会话右侧分屏里打开同一条连接，
// 用户看得见 AI 做了什么，也可直接接管输入）。对端：后端 src/harness/ai_term.py（/api/ai_term/*）与
// MCP 工具（connect_* / send_* / get_buffer / run_script 的 term.*）。
//
// 帧：ui_action: ai_term_open {port_id, tid, meta, sid?}（sid 是发起的会话号，认不出时不带）。
//   · 发起的是当前会话（或认不出）：切到 Claude 对话页（没有就建）、展开分屏、建「终端 · 端口」伪 tab；
//   · 别的会话发起的：只把左侧终端 tab 在后台建出来（不切走，与 AI 浏览器同款），不在当前会话的分屏里弹；
//   · 左侧终端 tab 若已存在（用户早先打开的）就复用——分屏里那块 xterm 与左侧看的是同一条后端连接
//     （同一份 /api/stream raw 帧、同一批输入 /api/send_raw）；不存在就后台 buildTerminal 出来，不切走。
//
// 分屏伪 tab 的形态同 AI 浏览器（placeholder 只是容器）：真正的 xterm 直接挂在伪 tab 的滚动面板里，
// 不进 connections（不占左侧 tab 名额）；raw 帧经 terminal-core 的 addTermWatcher 按 portId 收，
// 历史先读 /api/buffer 打底再灌实时帧。
import { onUiAction } from '../core/sense.js';
import { _HG } from './base.js';
import { _sub, _subActivate, _subShow, _subTabsPaint, _subPseudoOnRebuild } from './subpane.js';
import { buildClaudeHarnessTab } from './main.js';
import { buildTerminal, addTermWatcher, termSendRaw } from '../term/terminal-core.js';
import { refreshSidebar, refreshGlobalStatus } from '../term/sidebar.js';
import { connections, esc } from '../core/util.js';
import { _termThemeFor, termFontSize, onThemeApplied } from '../core/theme.js';
import { rafSlot } from '../core/raf.js';

const _recs = new Map();   // tid -> { port_id, meta, sid, term, watcher, el, status, pane, buf }

function _fromOther(sid) {
  return !!(sid && sid !== _HG.sid);   // 欢迎页（_HG.sid 空）时带会话号的都算别的会话
}

function _forget(portId) {
  try { fetch('/api/ai_term/forget', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ port_id: portId || '' }) }).catch(() => {}); } catch (_) {}
}

function _labelOf(portId, meta) {
  const m = meta || {};
  return '终端 · ' + (m.label || portId);
}

function _paintStatus(rec, text, warn) {
  if (!rec.status) return;
  rec.status.textContent = text;
  rec.status.parentElement && rec.status.parentElement.classList.toggle('warn', !!warn);
}

function _createPane(rec, tid) {
  const sub = _sub;
  const body = document.querySelector('[data-hg-subbody]');
  if (!sub || !body) return null;
  const sc = document.createElement('div');
  sc.className = 'hg-sub-msgs hg-aiterm-pane';
  sc.dataset.tid = tid;
  sc.innerHTML =
    '<div class="hg-aiterm-bar">' +
      '<span class="hg-aiterm-dot"></span>' +
      '<span class="hg-aiterm-title" data-aiterm-title>' + esc(_labelOf(rec.port_id, rec.meta)) + '</span>' +
      '<span class="hg-aiterm-badge" title="同一条后端连接：AI 和你可以同时看到输出，也能直接在这里输入">AI 同屏 · 可接管</span>' +
    '</div>' +
    '<div class="hg-aiterm-term" data-aiterm-term></div>' +
    '<div class="hg-aiterm-status"><span class="hg-aiterm-sdot"></span><span data-aiterm-status>已连接 · 点下方终端可直接输入</span></div>';
  sub.tabs[tid] = { label: _labelOf(rec.port_id, rec.meta), type: '__aiterm__', desc: 'AI 正在操作的终端（' + rec.port_id + '）',
    sc, run: false, err: false, replay: false, model: '', pseudo: true, _userOpened: true,
    onDestroy: () => _destroy(tid) };
  if (sub.order.indexOf(tid) < 0) sub.order.push(tid);
  body.appendChild(sc);
  if (sub.active !== tid) sc.style.display = 'none';
  const host = sc.querySelector('[data-aiterm-term]');
  rec.sc = sc; rec.host = host; rec.status = sc.querySelector('[data-aiterm-status]');
  // xterm：与左侧终端同款配置；主题跟随当前主题
  const term = new window.Terminal({
    fontFamily: '"Cascadia Code", "JetBrains Mono", "Consolas", "Menlo", monospace',
    fontSize: typeof termFontSize === 'number' ? termFontSize : 13,
    lineHeight: 1.0, cursorBlink: true, cursorStyle: 'bar', scrollback: 100000, allowProposedApi: true,
    convertEol: false,
    theme: _termThemeFor(document.documentElement.getAttribute('data-theme') || 'deepblue'),
  });
  term.open(host);
  rec.term = term;
  // 容器尺寸变了就重新 fit（tab 被激活时 sc 由 display:none 变可见、拖分屏、窗口缩放都会触发）；
  // 连续事件经 rafSlot 合帧。隐藏中（宽高为 0）跳过，等可见那一次。
  try {
    const fitAddon = window.FitAddon && window.FitAddon.FitAddon ? new window.FitAddon.FitAddon() : null;
    if (fitAddon) term.loadAddon(fitAddon);
    const fit = () => {
      if (rec.term !== term) return;
      try {
        if (host.clientWidth >= 80 && host.clientHeight >= 40 && fitAddon) fitAddon.fit();
      } catch (_) {}
    };
    const slot = rafSlot(fit);
    rec.fitSlot = slot;
    if (typeof ResizeObserver !== 'undefined') {
      rec.ro = new ResizeObserver(() => slot.ask());
      rec.ro.observe(host);
    }
    slot.ask();
  } catch (_) {}
  term.onData((data) => {
    const bytes = [];
    for (let i = 0; i < data.length; i++) {
      const code = data.charCodeAt(i);
      if (code < 128) bytes.push(code);
      else { for (const b of new TextEncoder().encode(data[i])) bytes.push(b); }
    }
    if (bytes.length) termSendRaw(rec.port_id, bytes);
  });
  // 历史打底（/api/buffer），再灌实时 raw：打底期间到的实时帧先攒在 rec.buf，打完历史再灌，避免重复/插序
  rec.loading = true;
  fetch('/api/buffer?port_id=' + encodeURIComponent(rec.port_id) + '&n=500').then((r) => r.json()).then((j) => {
    if (!_recs.has(tid) || rec.term !== term) return;
    const lines = (j && j.lines) || [];
    if (lines.length) term.write(lines.map((l) => l.text || '').join('\r\n') + '\r\n');
    rec.loading = false;
    if (rec.buf) { const b = rec.buf; rec.buf = ''; term.write(b); }
  }).catch(() => {
    rec.loading = false;
    if (rec.buf) { const b = rec.buf; rec.buf = ''; try { term.write(b); } catch (_) {} }
  });
  rec.watcher = addTermWatcher(rec.port_id, {
    raw(text) {
      if (rec.term !== term) return;
      if (rec.loading) { rec.buf = (rec.buf || '') + text; return; }
      try { term.write(text); } catch (_) {}
    },
    state(item) {
      if (rec.meta && rec.meta.gen && item.gen && item.gen !== rec.meta.gen) return;   // 旧代次连接的迟到帧
      if (item.state === 'down') _paintStatus(rec, '连接已断开（AI 或左侧终端可重连）', true);
      else if (item.state === 'retrying') _paintStatus(rec, '连接已断开（自动重连中）', true);
      else if (item.state === 'up') _paintStatus(rec, '已连接 · 点下方终端可直接输入', false);
    },
  });
  _paintStatus(rec, '已连接 · 点下方终端可直接输入', false);
  return sc;
}

/** 左侧终端 tab 不存在（用户没打开过）就在后台建出来，不切 tab（用户拍板「后台建 tab，不切走」）。 */
function _ensureLeftTab(portId, meta) {
  if (connections[portId]) return;
  if (!meta || !meta.kind) return;
  try {
    const conn = buildTerminal(portId, meta);
    connections[portId] = conn;
    refreshSidebar();
    refreshGlobalStatus();
  } catch (e) {
    console.warn('[ai-term] 后台建终端 tab 失败：', e);
  }
}

function _ensurePane(rec, tid) {
  const sub = _sub;
  const body = document.querySelector('[data-hg-subbody]');
  if (!sub || !body) return false;
  const old = sub.tabs[tid];
  if (old && old.sc && old.sc.isConnected && rec.term) return true;
  if (old) {
    // 残留的旧壳（term 已被回收）：只拆壳不删登记——登记还要给本次重建用
    try { if (old.onDestroy) old.onDestroy = null; } catch (_) {}
    try { if (old.sc && old.sc.parentNode) old.sc.remove(); } catch (_) {}
    delete sub.tabs[tid];
    sub.order = sub.order.filter((x) => x !== tid);
    try { if (rec.watcher) { rec.watcher(); rec.watcher = null; } } catch (_) {}
    try { if (rec.ro) { rec.ro.disconnect(); rec.ro = null; } } catch (_) {}
    try { if (rec.fitSlot) { rec.fitSlot.cancel(); rec.fitSlot = null; } } catch (_) {}
    try { if (rec.term) { rec.term.dispose(); rec.term = null; } } catch (_) {}
    rec.sc = null; rec.host = null; rec.status = null; rec.buf = ''; rec.loading = false;
  }
  const sc = _createPane(rec, tid);
  return !!sc;
}

function _destroy(tid) {
  const rec = _recs.get(tid);
  if (!rec) return;
  const keep = !!(_sub && _sub.resetting);   // 切会话清场：留着登记，切回来按登记重建（与 AI 浏览器同款）
  try { if (rec.watcher) { rec.watcher(); rec.watcher = null; } } catch (_) {}
  try { if (rec.ro) { rec.ro.disconnect(); rec.ro = null; } } catch (_) {}
  try { if (rec.fitSlot) { rec.fitSlot.cancel(); rec.fitSlot = null; } } catch (_) {}
  try { if (rec.term) { rec.term.dispose(); rec.term = null; } } catch (_) {}
  rec.sc = null; rec.host = null; rec.status = null; rec.buf = ''; rec.loading = false;
  if (keep) return;
  _recs.delete(tid);
  try { _subPseudoOnRebuild(tid, null); } catch (_) {}
  _forget(rec.port_id);
}
// 「用户亲手关掉伪 tab」与「切会话清场」由 _sub.resetting 分清：前者删登记并清后端的去重条目，
// 后者留着登记、切回来时由 subpane 按 _subPseudoOnRebuild 登记的重建函数重建。
function open(d) {
  if (!d || !d.port_id) return;
  const portId = d.port_id;
  const meta = d.meta || {};
  const tid = d.tid || ('__aiterm__' + portId + '__' + (d.sid || '').slice(0, 8));
  const other = _fromOther(d.sid);
  // 用户没打开的连接：左侧终端 tab 后台建出来（不切走）；已有的话这步什么都不做
  _ensureLeftTab(portId, meta);
  if (other) return;   // 别的会话的 AI 在操作：不在当前会话的分屏里弹
  let rec = _recs.get(tid);
  if (!rec) {
    rec = { port_id: portId, meta, sid: d.sid || '', buf: '' };
    _recs.set(tid, rec);
    _subPseudoOnRebuild(tid, () => {
      const r = _recs.get(tid);
      if (!r) return false;
      let ok = false;
      try { ok = _ensurePane(r, tid); } catch (_) { ok = false; }
      return !!ok && !!(_sub.tabs && _sub.tabs[tid]);
    });
  } else {
    rec.meta = meta; rec.sid = d.sid || rec.sid;
  }
  try { buildClaudeHarnessTab({}); } catch (_) {}
  let ok = false;
  try { ok = _ensurePane(rec, tid); } catch (e) { console.warn('[ai-term] 面板创建失败', e); }
  if (!ok && !(_sub && _sub.tabs)) return;
  try {
    _subShow(tid, false);
    _sub.manual = true;      // AI 在操作：回合终结不自动收起（同 AI 浏览器）
    _subActivate(tid);
  } catch (e) { console.warn('[ai-term] 展开分屏失败', e); }
  try { _subTabsPaint(); } catch (_) {}
}

// 主题热调：分屏里的 xterm 不在 connections 里，单独跟一遍
onThemeApplied(() => {
  for (const rec of _recs.values()) {
    if (rec.term) { try { rec.term.options.theme = _termThemeFor(document.documentElement.getAttribute('data-theme') || 'deepblue'); } catch (_) {} }
  }
});

const AI_TERM = { open };
onUiAction('ai_term_open', (it) => { AI_TERM.open(it); });

export { AI_TERM };
