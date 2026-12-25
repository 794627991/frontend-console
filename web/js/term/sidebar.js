// 转译产物：源是同目录的 sidebar.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ICO16 } from "../core/icons.js";
import {
  $,
  _HK,
  activePortId,
  connections,
  esc,
  hkMatch,
  notifyPop,
  notifyTask,
  notifyTaskDone,
  portList,
  set_activePortId,
  showBanner,
  sortKeyFn,
  termArea
} from "../core/util.js";
import {
  editorStatText,
  pathTail,
  removeConn,
  runTabDisposed,
  setDefaultTabGroupClose,
  switchTab,
  tabClose,
  tabKindSpec,
  takeTabBack
} from "../core/tabs.js";
import { openRecent } from "../core/file-open.js";
import { fileIconHtml } from "../editor/file-icons.js";
import { buildTerminal, triggerReconnect, closeTermStreamIfIdle } from "./terminal-core.js";
import { jumpToBottom } from "./history.js";
import { buildCtxMenu } from "../core/ctx-menu.js";
import { createStore } from "../core/store.js";
import { timeout } from "../core/timers.js";
let fcSidebarShow;
async function loadPorts() {
  try {
    const r = await fetch("/api/ports");
    const j = await r.json();
    const connPort = $("connPort");
    connPort.innerHTML = "";
    if (!j.ports.length) {
      connPort.innerHTML = '<option value="">（无可用串口）</option>';
      return;
    }
    j.ports.forEach((p) => {
      const o = document.createElement("option");
      o.value = p.device;
      o.textContent = `${p.device} — ${p.description}`;
      connPort.appendChild(o);
    });
    const connBaud = $("connBaud");
    connBaud.innerHTML = "";
    (j.bauds || [115200]).forEach((b) => {
      const o = document.createElement("option");
      o.value = b;
      o.textContent = b;
      if (b === 115200) o.selected = true;
      connBaud.appendChild(o);
    });
  } catch (e) {
  }
}
async function _recentAdd(item) {
  if (window.__FC_REGRESSION) return;
  try {
    const r = await fetch("/api/recent", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(item) });
    const j = await r.json();
    if (j.ok && Array.isArray(j.recent)) _recentList = _recentDropClaude(j.recent);
    renderRecentList();
  } catch (e) {
  }
}
const CONNECT_TIMEOUT = 120;
const CONNECT_REQUEST_TIMEOUT = 30;
async function _connectStart(spec) {
  const token = "ct-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
  const ctl = new AbortController();
  const task = spec.task;
  const st = { conn: null, byNotice: false, reqTimeout: false };
  const nid = spec.quiet ? null : notifyTask({
    type: task.type,
    title: task.title,
    detail: task.detail,
    countdown: CONNECT_TIMEOUT,
    onCancel: () => {
      st.byNotice = true;
      if (st.conn && st.conn.cancelConnect) {
        st.conn.cancelConnect({ ok: false, err: "已取消", silent: true });
        return;
      }
      try {
        ctl.abort();
      } catch (_) {
      }
    }
  });
  const reqTimer = timeout(() => {
    st.reqTimeout = true;
    try {
      ctl.abort();
    } catch (_) {
    }
  }, CONNECT_REQUEST_TIMEOUT * 1e3);
  let j = null;
  try {
    const r = await fetch("/api/connect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({}, spec.body, { conn_token: token })),
      signal: ctl.signal
    });
    j = await r.json();
  } catch (e) {
    fetch("/api/connect/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conn_token: token })
    }).catch(() => {
    });
    if (st.byNotice) return { ok: false, err: "已取消" };
    const err = st.reqTimeout ? "连接请求 " + CONNECT_REQUEST_TIMEOUT + " 秒没有回话（浏览器的连接额度可能被占满），请重试" : String(e);
    if (nid) notifyTaskDone(nid, { ok: false, title: task.failTitle, detail: err, ms: 8e3 });
    return { ok: false, err: task.failTitle + "：" + err };
  } finally {
    clearTimeout(reqTimer);
  }
  if (!j.ok) {
    if (nid) notifyTaskDone(nid, { ok: false, title: task.failTitle, detail: j.err || "未知错误", ms: 8e3 });
    return j;
  }
  let conn;
  try {
    conn = buildTerminal(j.port_id, Object.assign(spec.meta(j), {
      gen: j.gen,
      connecting: { token, timeoutSec: CONNECT_TIMEOUT, detail: task.detail }
    }));
  } catch (e) {
    fetch("/api/connect/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conn_token: token })
    }).catch(() => {
    });
    if (nid) notifyTaskDone(nid, { ok: false, title: task.failTitle, detail: "建终端失败：" + e, ms: 8e3 });
    return { ok: false, err: "建终端失败：" + e };
  }
  connections[j.port_id] = conn;
  st.conn = conn;
  conn.onConnectDone = (o) => _connectDone(spec, j, conn, nid, o);
  switchTab(j.port_id);
  refreshSidebar();
  refreshGlobalStatus();
  return j;
}
function _connectDone(spec, j, conn, nid, o) {
  const task = spec.task;
  if (o.closed) {
    if (nid) notifyTaskDone(nid, { ok: false, title: "已取消：" + task.title, detail: "终端已关闭", ms: 2500 });
    return;
  }
  if (o.ok) {
    if (nid) notifyTaskDone(nid, { ok: true, title: task.okTitle, detail: o.msg || task.detail });
    _recentAdd(spec.recent(j));
    if (spec.focus) timeout(() => {
      if (connections[j.port_id] === conn && conn.term) {
        try {
          conn.term.focus();
        } catch (e) {
        }
      }
    }, 200);
    return;
  }
  const err = o.err || "未知错误";
  if (!o.silent) {
    if (nid) notifyTaskDone(nid, {
      ok: false,
      title: o.timeout ? "连接超时：" + task.title : task.failTitle,
      detail: err,
      ms: 8e3
    });
    else if (o.timeout) notifyPop(err, 6e3, true, task.type);
  }
  closeConnection(j.port_id);
  if (spec.quiet && !o.silent && !o.timeout) {
    const errEl = $("connErr");
    errEl.textContent = "失败：" + err;
    errEl.classList.add("show");
    $("connModal").classList.add("show");
  }
}
async function connectPort(port, baud, quiet) {
  return _connectStart({
    quiet,
    body: { kind: "serial", port, baud },
    task: {
      type: "serial",
      title: `正在连接 ${port}`,
      detail: `串口 @${baud}`,
      okTitle: `已连接 ${port}`,
      failTitle: "串口连接失败"
    },
    meta: () => ({ kind: "serial", baud, label: port }),
    recent: () => ({ type: "serial", key: "serial:" + port, label: `${port} @${baud}`, data: { port, baud } })
  });
}
async function connectSSH(host, port, username, password, key_path, _quiet) {
  return _connectStart({
    quiet: _quiet,
    body: { kind: "ssh", host, port, username, password, key_path },
    task: {
      type: "ssh",
      title: `正在连接 ${username}@${host}:${port}`,
      detail: "SSH 握手",
      okTitle: `已连接 ${username}@${host}:${port}`,
      failTitle: `SSH 连接失败 ${host}:${port}`
    },
    // 双开实例标签区分（后端序号 #2/#3… 只在多开时出现）
    meta: (j) => {
      const _dup = /#(\d+)$/.exec(j.port_id);
      return { kind: "ssh", label: `${username}@${host}` + (_dup ? ` ·${_dup[1]}` : ""), host, user: username };
    },
    // 密码随记录保存（本机工具、用户明确要求保存账号密码），快捷重开免重输
    recent: () => ({
      type: "ssh",
      key: `ssh:${host}:${port}:${username}`,
      label: `${username}@${host}:${port}`,
      data: { host, port, username, password: password || "", key_path: key_path || "" }
    })
  });
}
async function connectTelnet(host, port, quiet) {
  return _connectStart({
    quiet,
    body: { kind: "telnet", host, port },
    task: {
      type: "telnet",
      title: `正在连接 ${host}:${port}`,
      detail: "Telnet",
      okTitle: `已连接 ${host}:${port}`,
      failTitle: `Telnet 连接失败 ${host}:${port}`
    },
    meta: () => ({ kind: "telnet", label: `${host}:${port}`, host }),
    recent: () => ({ type: "telnet", key: `telnet:${host}:${port}`, label: `${host}:${port}`, data: { host, port } })
  });
}
const SHELL_LABEL = { cmd: "命令提示符", powershell: "PowerShell", pwsh: "PowerShell 7", bash: "Git Bash" };
async function connectShell(shell, cwd, quiet) {
  return _connectStart({
    quiet,
    focus: true,
    body: { kind: "shell", shell, cwd },
    task: {
      type: "shell",
      title: "正在打开终端",
      detail: SHELL_LABEL[shell] || shell,
      okTitle: "已打开 " + (SHELL_LABEL[shell] || "终端"),
      failTitle: "打开终端失败"
    },
    meta: (j) => {
      const _dup = /:(\d+)$/.exec(j.port_id);
      const _name = SHELL_LABEL[shell] || "终端";
      return {
        kind: "shell",
        label: _name + (_dup && +_dup[1] > 1 ? " ·" + _dup[1] : ""),
        shell,
        cwd: j.cwd || cwd || ""
      };
    },
    recent: (j) => ({
      type: "shell",
      key: `shell:${shell}:${cwd || ""}`,
      label: (SHELL_LABEL[shell] || "终端") + (cwd ? " · " + cwd : ""),
      data: { shell, cwd: cwd || "" }
    })
  });
}
function closeConnection(portId) {
  if (/^(edit|hex|diff|bindiff|web):/.test(portId)) {
    tabClose(portId);
    return;
  }
  fetch("/api/disconnect", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ port_id: portId }) });
  const conn = connections[portId];
  if (conn) {
    runTabDisposed(conn);
    if (conn._webgl) {
      try {
        conn._webgl.dispose();
      } catch (e) {
      }
    }
    if (conn.term) {
      try {
        conn.term.dispose();
      } catch (e) {
      }
    }
    if (conn._sendTimer) {
      clearTimeout(conn._sendTimer);
      conn._sendTimer = null;
    }
    if (conn._sb) {
      clearInterval(conn._sb.timer);
      conn._sb = null;
    }
    if (typeof conn._shellUnmount === "function") {
      try {
        conn._shellUnmount();
      } catch (_) {
      }
    }
    if (conn.pollTimer) {
      clearInterval(conn.pollTimer);
      conn.pollTimer = null;
    }
    if (conn.tickTimer) {
      clearInterval(conn.tickTimer);
      conn.tickTimer = null;
    }
    if (conn.diskWatchTimer) {
      clearInterval(conn.diskWatchTimer);
      conn.diskWatchTimer = null;
    }
    if (conn._resizeTimer) {
      clearTimeout(conn._resizeTimer);
      conn._resizeTimer = null;
    }
    if (conn._writeFlushTimer) {
      clearTimeout(conn._writeFlushTimer);
      conn._writeFlushTimer = null;
    }
    if (conn._kwTimer) {
      clearTimeout(conn._kwTimer);
      conn._kwTimer = null;
    }
    conn.tab.remove();
    conn.wrap.remove();
    removeConn(conn);
  }
  closeTermStreamIfIdle(portId);
  const remaining = Object.keys(connections).sort((a, b) => {
    const ka = sortKeyFn(a), kb = sortKeyFn(b);
    return ka[0] !== kb[0] ? ka[0] - kb[0] : ka[1] < kb[1] ? -1 : ka[1] > kb[1] ? 1 : 0;
  });
  const back = takeTabBack();
  if (remaining.length) {
    if (activePortId === portId) {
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
  $("portCount").textContent = ids.length;
  if (!ids.length) {
    if (_sidebarKey !== "empty") {
      _sidebarKey = "empty";
      _portStore.set({ rows: [] });
    }
    return;
  }
  ids.sort((a, b) => {
    const ka = sortKeyFn(a), kb = sortKeyFn(b);
    return ka[0] !== kb[0] ? ka[0] - kb[0] : ka[1] < kb[1] ? -1 : ka[1] > kb[1] ? 1 : 0;
  });
  const key = ids.join("|") + "#" + activePortId + "#" + ids.map((pid) => connections[pid].meta && connections[pid].meta.label || "").join("|");
  if (key !== _sidebarKey) {
    _sidebarKey = key;
    const rows = [];
    ids.forEach((pid) => {
      const conn = connections[pid];
      if (!conn || !conn.meta) {
        console.warn("skip malformed conn", pid);
        return;
      }
      rows.push(_portRow(pid, conn, pid === activePortId));
    });
    _portStore.set({ rows });
    _syncRowTexts(ids);
  } else {
    _syncRowTexts(ids);
  }
}
let _sidebarKey = "";
function _syncRowTexts(ids) {
  ids.forEach((pid) => {
    const el = portList.querySelector(`.port-item[data-port-id="${CSS.escape(pid)}"] [data-rows]`);
    const conn = connections[pid];
    if (!el || !conn || !conn.meta) return;
    const isEdit = conn.meta.kind === "editor";
    const n = isEdit ? editorStatText(conn) : conn.term ? conn.term.buffer.active.length : conn.logState ? conn.logState.total : 0;
    const t = isEdit ? n : n + " 行";
    if (el.textContent !== t) el.textContent = t;
  });
}
function _portRow(pid, conn, active) {
  const isSSH = conn.meta.kind === "ssh";
  const isTelnet = conn.meta.kind === "telnet";
  const isLog = conn.meta.kind === "log";
  const isEdit = conn.meta.kind === "editor" || conn.meta.kind === "hex" || conn.meta.kind === "diff" || conn.meta.kind === "bindiff";
  const isShell = conn.meta.kind === "shell";
  const isHarness = conn.meta.kind === "harness";
  const isVcs = conn.meta.kind === "vcs";
  const isWeb = conn.meta.kind === "web";
  const webUrlDesc = isWeb ? (() => {
    const u = conn._ctlUrl || conn._nav && conn._nav.stack && conn._nav.stack[conn._nav.idx] || "";
    try {
      const x = new URL(u);
      return (x.host + (x.pathname && x.pathname !== "/" ? x.pathname : "")).slice(0, 40);
    } catch (_) {
      return String(u).slice(0, 40);
    }
  })() : "";
  const edIcon = isEdit && conn.meta.kind === "editor" ? fileIconHtml(conn.meta.label || "", 12) + " 笔记" : conn.meta.kind === "bindiff" ? "<span>" + ICO16.compare + "</span> bin 对比" : isEdit ? conn.meta.kind === "hex" ? "<span>" + ICO16.wrench + "</span> hex" : "<span>" + ICO16.compare + "</span> 对比" : isLog ? "<span>" + ICO16.log + "</span> 日志" : "";
  const cwdTail = esc((conn.meta.cwd || "").split(/[\\\\/]/).pop() || "");
  const descText = isSSH ? `SSH · ${conn.meta.host || ""}` : isTelnet ? `Telnet · ${conn.meta.host || ""}` : isShell ? `终端 · ${SHELL_LABEL[conn.meta.shell] || conn.meta.shell || ""}${conn.meta.cwd ? " · " + String(conn.meta.cwd).split(/[\\/]/).pop() : ""}` : isEdit || isLog ? conn.extPath ? esc(pathTail(conn.extPath)) : edIcon : isVcs ? "git / svn 工作副本" : isHarness ? `<span class="claude-ico"></span> Claude 对话 · ${cwdTail}` : isWeb ? webUrlDesc : `${conn.meta.baud || ""} baud`;
  const rowCount = conn.term ? conn.term.buffer.active.length : conn.logState ? conn.logState.total : isEdit ? editorStatText(conn) : 0;
  const isDirty = isEdit && conn.dirty;
  const rowsText = isEdit ? rowCount : rowCount + " 行";
  return {
    pid,
    active,
    dirty: isDirty,
    nameHtml: (isDirty ? "*" : "") + esc(conn.meta.label || pid),
    descHtml: (isEdit || isLog || isHarness || isVcs ? descText : esc(descText)) + (isWeb ? "" : ' · <span class="baud" data-rows>' + rowsText + "</span>"),
    title: conn.extPath || "",
    // React 属性原样写入文本，不能再 esc（否则 & 变 &amp; 显示出来）
    closeTitle: isLog ? "关闭" : "断开",
    // 关闭去向：log / harness 各自在 tab 注册表登记了关闭函数，编辑器族与版本
    // 面板走注册表的通用关闭（editor.js 登记）；其余类型仍走 closeConnection
    // 的通用清理
    viaTab: isLog || isEdit || isHarness || isVcs
  };
}
async function refreshGlobalStatus() {
  try {
    const r = await fetch("/api/status");
    const j = await r.json();
    const gs = $("globalStatus");
    if (gs) {
      const n = Object.keys(j.ports || {}).length;
      gs.textContent = n + " 个连接";
      $("globalDot").className = "dot" + (n ? " on" : "");
    }
  } catch (e) {
  }
}
document.addEventListener("keydown", (e) => {
  const _docHit = hkMatch(e, _HK && _HK.docSearch, true);
  if (_docHit && activePortId) {
    const conn2 = connections[activePortId];
    const spec = conn2 && conn2.meta && tabKindSpec(conn2.meta.kind);
    if (spec && typeof spec.docSearch === "function") {
      e.preventDefault();
      spec.docSearch(conn2);
      return;
    }
  }
  if (!activePortId) return;
  const conn = connections[activePortId];
  if (!conn) return;
  const pid = activePortId;
  if (!e.ctrlKey && !e.altKey && (e.key === "r" || e.key === "R") && conn.discOverlay && conn.discOverlay.classList.contains("show")) {
    e.preventDefault();
    triggerReconnect(pid, conn);
    return;
  }
  if (e.ctrlKey && e.key === "End") {
    e.preventDefault();
    jumpToBottom(pid);
    return;
  }
});
document.addEventListener("click", (e) => {
  if (!activePortId) return;
  if (e.target.closest(".term-search-pane") || e.target.closest(".term-search-splitter")) return;
  if (e.target.closest(".output-wrap")) {
    const conn = connections[activePortId];
    if (conn) try {
      conn.term.focus();
    } catch (err) {
    }
  }
});
$("btnNewConn").onclick = async () => {
  await loadPorts();
  const errEl = $("connErr");
  if (errEl) {
    errEl.classList.remove("show");
    errEl.textContent = "";
  }
  _connType = "serial";
  _sshAuth = "password";
  document.querySelectorAll(".conn-type-btn").forEach((b) => b.classList.toggle("active", b.dataset.type === "serial"));
  document.querySelectorAll(".conn-auth-btn").forEach((b) => b.classList.toggle("active", b.dataset.auth === "password"));
  $("connSerialFields").style.display = "flex";
  $("connSSHFields").style.display = "none";
  $("connTelnetFields").style.display = "none";
  $("connShellFields").style.display = "none";
  $("btnRefreshPorts").style.display = "";
  $("connAuthPassword").style.display = "";
  $("connAuthKey").style.display = "none";
  $("connModal").classList.add("show");
};
$("connClose").onclick = () => $("connModal").classList.remove("show");
$("connCancel").onclick = () => $("connModal").classList.remove("show");
const _connPassInput = $("connPass"), _connPassToggle = $("connPassToggle");
if (_connPassInput && _connPassToggle) {
  const EYE_OPEN_SVG = _connPassToggle.innerHTML;
  const EYE_OFF_SVG = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
    <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"></path>
    <line x1="1" y1="1" x2="23" y2="23"></line>
  </svg>`;
  const _passSyncEye = () => {
    const showing = _connPassInput.type === "text";
    _connPassToggle.innerHTML = showing ? EYE_OPEN_SVG : EYE_OFF_SVG;
    _connPassToggle.title = showing ? "密码可见中，点击隐藏" : "密码已隐藏，点击显示";
  };
  _connPassToggle.onclick = () => {
    _connPassInput.type = _connPassInput.type === "text" ? "password" : "text";
    _passSyncEye();
  };
  _passSyncEye();
}
let _connType = "serial";
document.querySelectorAll(".conn-type-btn").forEach((btn) => {
  btn.onclick = () => {
    _connType = btn.dataset.type;
    document.querySelectorAll(".conn-type-btn").forEach((b) => b.classList.toggle("active", b === btn));
    $("connSerialFields").style.display = _connType === "serial" ? "flex" : "none";
    $("connSSHFields").style.display = _connType === "ssh" ? "flex" : "none";
    $("connTelnetFields").style.display = _connType === "telnet" ? "flex" : "none";
    $("connShellFields").style.display = _connType === "shell" ? "flex" : "none";
    $("btnRefreshPorts").style.display = _connType === "serial" ? "" : "none";
  };
});
let _sshAuth = "password";
document.querySelectorAll(".conn-auth-btn").forEach((btn) => {
  btn.onclick = () => {
    _sshAuth = btn.dataset.auth;
    document.querySelectorAll(".conn-auth-btn").forEach((b) => b.classList.toggle("active", b === btn));
    $("connAuthPassword").style.display = _sshAuth === "password" ? "" : "none";
    $("connAuthKey").style.display = _sshAuth === "key" ? "" : "none";
  };
});
$("connConfirm").onclick = async () => {
  const errEl = $("connErr");
  errEl.classList.remove("show");
  errEl.textContent = "";
  let j = null;
  const btn = $("connConfirm"), oldText = btn.textContent;
  btn.disabled = true;
  try {
    if (_connType === "ssh") {
      const host = $("connHost").value.trim();
      const port = $("connSshPort").value.trim() || "22";
      const username = $("connUser").value.trim();
      if (!host || !username) {
        errEl.textContent = "请填主机和用户名";
        errEl.classList.add("show");
        return;
      }
      const password = _sshAuth === "password" ? $("connPass").value : "";
      const key_path = _sshAuth === "key" ? $("connKeyPath").value.trim() : "";
      if (_sshAuth === "key" && !key_path) {
        errEl.textContent = "请填写密钥路径";
        errEl.classList.add("show");
        return;
      }
      btn.textContent = "连接中…";
      j = await connectSSH(host, port, username, password, key_path, true);
    } else if (_connType === "telnet") {
      const host = $("connTelnetHost").value.trim();
      const port = $("connTelnetPort").value.trim() || "23";
      if (!host) {
        errEl.textContent = "请填主机地址";
        errEl.classList.add("show");
        return;
      }
      btn.textContent = "连接中…";
      j = await connectTelnet(host, port, true);
    } else if (_connType === "shell") {
      const shell = $("connShellKind").value || "cmd";
      const cwd = $("connShellCwd").value.trim();
      if (cwd && !/^[a-zA-Z]:[\\/]|^\\\\/.test(cwd)) {
        errEl.textContent = "工作目录请填绝对路径，如 D:\\AI\\前端控制台";
        errEl.classList.add("show");
        return;
      }
      btn.textContent = "打开中…";
      j = await connectShell(shell, cwd, true);
    } else {
      const port = $("connPort").value, baud = $("connBaud").value;
      if (!port) {
        errEl.textContent = "请选择串口";
        errEl.classList.add("show");
        return;
      }
      btn.textContent = "连接中…";
      j = await connectPort(port, baud, true);
    }
    if (j && j.ok) $("connModal").classList.remove("show");
    else {
      errEl.textContent = "失败：" + (j && j.err || "未知错误");
      errEl.classList.add("show");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
};
$("btnRefreshPorts").onclick = async () => {
  await loadPorts();
  showBanner("串口端口已刷新");
};
const _shPick = $("connShellCwdPick");
if (_shPick) _shPick.onclick = async () => {
  try {
    if (!(window.pywebview && window.pywebview.api && window.pywebview.api.pick_dir))
      throw new Error("no-bridge");
    let d = await window.pywebview.api.pick_dir();
    if (Array.isArray(d)) d = d[0] || "";
    if (d) $("connShellCwd").value = d;
  } catch (e) {
    showBanner("目录选择器暂不可用，可直接输入路径", 3e3, true);
  }
};
const RECENT_ICON = { ssh: "<span>" + ICO16.link + "</span>", serial: "<span>" + ICO16.plug + "</span>", telnet: "<span>" + ICO16.monitor + "</span>", shell: "<span>" + ICO16.terminal + "</span>" };
const RECENT_TYPE_NAME = { ssh: "SSH", serial: "串口", telnet: "Telnet", file: "文件", shell: "终端" };
let _recentList = [];
function _recentDropClaude(list) {
  return (Array.isArray(list) ? list : []).filter((it) => it && it.type !== "claude");
}
async function loadRecentList() {
  try {
    const r = await fetch("/api/recent");
    const j = await r.json();
    if (j.ok) {
      _recentList = _recentDropClaude(j.recent);
      renderRecentList();
    }
  } catch (e) {
  }
}
function renderRecentList() {
  const pinned = _recentList.map((it, i) => ({ it, i })).filter((x) => x.it.pin).map((x) => _recentRow(x.it, x.i, true));
  const groups = [
    { type: "serial", name: "串口" },
    { type: "file", name: "文件" },
    { type: "ssh", name: "SSH" },
    { type: "telnet", name: "Telnet" },
    { type: "shell", name: "终端" }
  ].map((g) => ({
    type: g.type,
    headHtml: `${RECENT_ICON[g.type] || "·"} ${g.name}`,
    items: _recentList.map((it, i) => ({ it, i })).filter((x) => x.it.type === g.type && !x.it.pin).map((x) => _recentRow(x.it, x.i, false))
  }));
  _recentStore.set({ items: _recentList, pinned, groups });
}
function _recentRow(it, i, pinned) {
  const ico = it.type === "file" ? fileIconHtml(it.label || it.data?.name || "", 14) : RECENT_ICON[it.type] || "·";
  const nameHtml = pinned ? `<span class="pin-type">${esc(RECENT_TYPE_NAME[it.type] || it.type)}</span> ${esc(it.label)}` : esc(it.label);
  return { it, i, iconHtml: ico, nameHtml, tip: `${RECENT_TYPE_NAME[it.type]} · ${it.label}（点击快速打开）` };
}
async function toggleRecentPin(it) {
  if (!it || !it.key) return;
  try {
    const r = await fetch("/api/recent", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin_toggle: it.key })
    });
    const j = await r.json();
    if (j.ok && Array.isArray(j.recent)) {
      _recentList = _recentDropClaude(j.recent);
      renderRecentList();
    } else if (j.err) showBanner("固定失败：" + j.err, 2500, true);
  } catch (e) {
    showBanner("固定失败: " + e, 2500, true);
  }
}
async function removeRecentItem(i) {
  const kept = _recentList.filter((_, idx) => idx !== i);
  try {
    await fetch("/api/recent", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ replace: kept })
    });
    _recentList = kept;
    renderRecentList();
  } catch (e) {
    showBanner("移除失败", 3e3, true);
  }
}
function openRecentItem(it) {
  if (it.type === "serial") {
    const d = it.data || {};
    connectPort(d.port, d.baud || 115200);
  } else if (it.type === "ssh") {
    const d = it.data || {};
    connectSSH(d.host, d.port || "22", d.username, d.password || "", d.key_path || "");
  } else if (it.type === "telnet") {
    const d = it.data || {};
    connectTelnet(d.host, d.port || "23");
  } else if (it.type === "shell") {
    const d = it.data || {};
    connectShell(d.shell || "cmd", d.cwd || "");
  } else if (it.type === "file") {
    openRecent(it);
  }
}
document.querySelectorAll(".sidebar-sheet-tab").forEach((tab) => {
  tab.onclick = () => {
    document.querySelectorAll(".sidebar-sheet-tab").forEach((t) => t.classList.toggle("active", t === tab));
    document.querySelectorAll(".sidebar-sheet-pane").forEach((p) => p.classList.toggle("active", p.dataset.sheet === tab.dataset.sheet));
  };
});
(function() {
  const sb = document.getElementById("sidebar");
  const exp = document.getElementById("sbExpand");
  if (!sb || !exp) return;
  const KEY = "sidebar_mini";
  let last = "open";
  function activeSheet() {
    const t = document.querySelector(".sidebar-sheet-tab.active");
    return t ? t.dataset.sheet : "open";
  }
  function syncRail() {
    const s = activeSheet();
    document.querySelectorAll(".sidebar-rail .rail-btn[data-sheet]").forEach((b) => b.classList.toggle("active", b.dataset.sheet === s));
  }
  function miniOn() {
    last = activeSheet();
    syncRail();
    sb.classList.add("mini");
    document.body.classList.add("sb-mini");
    try {
      localStorage.setItem(KEY, "1");
    } catch (_) {
    }
  }
  function miniOff(sheet) {
    sb.classList.remove("mini");
    document.body.classList.remove("sb-mini");
    try {
      localStorage.setItem(KEY, "0");
    } catch (_) {
    }
    if (sheet) {
      const t = document.querySelector('.sidebar-sheet-tab[data-sheet="' + sheet + '"]');
      if (t) t.click();
    }
  }
  document.addEventListener("fc:sidebar-toggle", () => {
    sb.classList.contains("mini") ? miniOff(last) : miniOn();
  });
  exp.addEventListener("click", () => miniOff(last));
  document.querySelectorAll(".sidebar-rail .rail-btn[data-sheet]").forEach((b) => {
    b.addEventListener("click", () => miniOff(b.dataset.sheet));
  });
  try {
    if (localStorage.getItem(KEY) !== "0") miniOn();
  } catch (_) {
    miniOn();
  }
  fcSidebarShow = function(sheet) {
    try {
      miniOff(sheet || last);
    } catch (_) {
    }
  };
})();
const _portStore = createStore({ rows: [] });
const _recentStore = createStore({ items: [], pinned: [], groups: [] });
function PortRow({ r, onClick }) {
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: "port-item connected" + (r.active ? " active" : "") + (r.dirty ? " dirty" : ""),
      "data-port-id": r.pid,
      onClick,
      children: [
        /* @__PURE__ */ jsx("span", { className: "led" }),
        /* @__PURE__ */ jsxs("div", { className: "info", children: [
          /* @__PURE__ */ jsx("div", { className: "name", dangerouslySetInnerHTML: { __html: r.nameHtml } }),
          /* @__PURE__ */ jsx("div", { className: "desc", title: r.title, dangerouslySetInnerHTML: { __html: r.descHtml } })
        ] }),
        /* @__PURE__ */ jsx("div", { className: "actions", children: /* @__PURE__ */ jsx("button", { "data-close": r.pid, title: r.closeTitle, children: "✕" }) })
      ]
    }
  );
}
function PortList() {
  const rows = useSyncExternalStore(_portStore.subscribe, _portStore.get, _portStore.get).rows;
  if (!rows.length) {
    return /* @__PURE__ */ jsx("div", { className: "empty-state", style: { padding: "30px 10px" }, children: /* @__PURE__ */ jsx("div", { className: "desc", children: "点击「新建连接」或「新建笔记」添加内容" }) });
  }
  return rows.map((r) => /* @__PURE__ */ jsx(PortRow, { r, onClick: (e) => {
    if (e.target.dataset.close) {
      e.stopPropagation();
      r.viaTab ? tabClose(r.pid) : closeConnection(r.pid);
      return;
    }
    switchTab(r.pid);
  } }, r.pid));
}
function RecentRow({ x, pinned, onRemove }) {
  const it = x.it;
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: "recent-item t-" + it.type + (pinned ? " pinned" : ""),
      title: x.tip,
      onClick: (e) => {
        if (e.target.dataset.del !== void 0) {
          e.stopPropagation();
          onRemove(x.i);
          return;
        }
        openRecentItem(it);
      },
      onContextMenu: (e) => {
        e.preventDefault();
        buildCtxMenu(e.clientX, e.clientY, [
          { label: it.pin ? "取消固定" : "固定到置顶", action: () => toggleRecentPin(it) },
          { sep: true },
          { label: "从列表移除", action: () => onRemove(x.i) }
        ]);
      },
      children: [
        /* @__PURE__ */ jsx("span", { className: "ric", dangerouslySetInnerHTML: { __html: x.iconHtml } }),
        /* @__PURE__ */ jsx("div", { className: "info", children: /* @__PURE__ */ jsx("div", { className: "name", dangerouslySetInnerHTML: { __html: x.nameHtml } }) }),
        /* @__PURE__ */ jsx("div", { className: "actions", children: /* @__PURE__ */ jsx("button", { "data-del": x.i, title: "从列表移除", children: "✕" }) })
      ]
    }
  );
}
function RecentList() {
  const v = useSyncExternalStore(_recentStore.subscribe, _recentStore.get, _recentStore.get);
  if (!v.items.length) {
    return /* @__PURE__ */ jsxs("div", { className: "recent-empty", children: [
      "暂无记录",
      /* @__PURE__ */ jsx("br", {}),
      "连接/打开文件后自动记录"
    ] });
  }
  const out = [];
  if (v.pinned.length) {
    out.push(/* @__PURE__ */ jsx(
      "div",
      {
        className: "recent-group-head t-pin",
        dangerouslySetInnerHTML: { __html: '◆ 置顶 <span class="g-line"></span>' }
      },
      "ph"
    ));
    for (const x of v.pinned) out.push(/* @__PURE__ */ jsx(RecentRow, { x, pinned: true, onRemove: removeRecentItem }, "p" + x.i));
  }
  for (const g of v.groups) {
    if (!g.items.length) continue;
    out.push(/* @__PURE__ */ jsx(
      "div",
      {
        className: "recent-group-head t-" + g.type,
        dangerouslySetInnerHTML: { __html: g.headHtml + ' <span class="g-line"></span>' }
      },
      "g" + g.type
    ));
    for (const x of g.items) out.push(/* @__PURE__ */ jsx(RecentRow, { x, pinned: false, onRemove: removeRecentItem }, g.type + x.i));
  }
  return out;
}
function mountLists() {
  const p = document.getElementById("portList");
  const r = document.getElementById("recentList");
  createRoot(p).render(/* @__PURE__ */ jsx(PortList, {}));
  createRoot(r).render(/* @__PURE__ */ jsx(RecentList, {}));
}
setDefaultTabGroupClose(function(pid) {
  closeConnection(pid);
});
mountLists();
export {
  _recentAdd,
  closeConnection,
  fcSidebarShow,
  loadPorts,
  loadRecentList,
  refreshGlobalStatus,
  refreshSidebar,
  renderRecentList
};
