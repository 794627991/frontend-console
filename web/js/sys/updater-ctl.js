// 在线升级的控制器与接口（纯 JS，不拼界面结构；React 组件在 updater-ui.jsx，产物 updater-ui.js）。
// 流程：检查 → 只提示有新版，不自动下载 → 用户点「下载更新」（进度、可取消）→ 用户点「重启以
// 更新」→ 后端做最终校验后请壳去装（壳先优雅收尾、再拉起安装器、然后退出；安装器可见、
// 装回原目录、保留用户数据、自动启动新版）。用户选时机重启：正在跑的 AI 会话和串口连接
// 不该被一次自动重启打断。设置页「关于与升级」与启动弹窗共用本模块导出的 FC_UPDATE（在 jsx 侧组装）。
import { shell } from '../core/shell.js';
import { notifyPop } from '../core/util.js';
import { _ddConfirm } from '../core/dialog.js';
import { poller } from '../core/poll.js';
import { timeout } from '../core/timers.js';
import { createStore } from '../core/store.js';

const POLL_MS = 700;              // 下载进度的轮询间隔
const AUTO_MS = 30 * 60 * 1000;   // 启动后每 30 分钟检查一次
const CLOSE_WAIT_MS = 40000;      // 壳受理没回执：40 秒没进展就回落到可重试界面
const mounts = [];                // 当前挂载的控件：壳报失败时广播给它们
let snoozed = false;              // 用户关过弹窗（= 稍后提醒）：本次运行不再自动弹
let listening = false;

const updApi = { mountPane: null, mountModal: null };

function listen() {
  if (listening || !shell.available || !shell.has('onUpdateFailed')) return;
  listening = true;
  // 壳校验不过安装包，或安装器没拉起来又把应用重启了：工具没退出，照常可用
  shell.onUpdateFailed((msg) => {
    notifyPop('在线升级没有装上：' + msg, 8000, true);
    mounts.slice().forEach((m) => m.fail(String(msg || '壳没有接受升级请求')));
  });
}
const getJson = (url, opts) => fetch(url, opts).then((r) => r.json());
const state = () => getJson('/api/update/state');
const check = () => getJson('/api/update/check', { method: 'POST' });

function initState(j) {
  const jj = j || {};
  return {
    j: jj,
    dl: jj.downloaded
      ? { kind: 'update-downloaded', version: jj.latest, size: jj.size, err: '' }
      : { kind: 'update-available', err: '' },
    cancelling: false,
    closing: false,
  };
}

// 把升级控件渲染进 container。j 是 /api/update/check 的结果（至少要有 has_update、latest）。
// 返回的句柄带 fail(msg)；container 脱离页面后自动停轮询、卸载根、摘出广播列表。
function mount(container, j) {
  listen();
  // 同一容器反复挂（设置页「检查更新」每点一次都挂一次）：先卸掉上一次的根与轮询
  if (container.__updHandle) { try { container.__updHandle.unmount(); } catch (_) {} container.__updHandle = null; }
  const store = createStore(initState(j));
  const sig = new AbortController();
  let poll = null, dead = false, closeT = null;
  const stopPoll = () => { if (poll) { poll.stop(); poll = null; } };
  const stopClose = () => { if (closeT) { clearTimeout(closeT); closeT = null; } };
  const cleanup = () => {
    if (dead) return;
    dead = true;
    stopPoll();
    stopClose();
    sig.abort();
    const i = mounts.indexOf(m);
    if (i >= 0) mounts.splice(i, 1);
    try { if (root && root.unmount) root.unmount(); } catch (_) {}
    if (mo) { try { mo.disconnect(); } catch (_) {} }
  };
  const m = {
    fail(msg) {
      if (dead) return;
      stopPoll();
      stopClose();
      store.set({ dl: { kind: 'update-available', err: String(msg) }, cancelling: false, closing: false });
    },
    unmount() { cleanup(); },
  };
  mounts.push(m);
  container.__updHandle = m;

  // 下载进度轮询（启动弹窗与设置页共用；mount 时若发现「正在下载」也走它）
  // 单例：已经在跑就不重建（mount 时的对齐与 download 可能先后各调一次）
  function startPoll() {
    if (poll) { poll.poke(); return; }
    poll = poller(async (live) => {
      let st;
      try { st = await state(); } catch (_) { return; }
      if (dead || !live()) return;
      if (!st.ok || !st.dl) return;
      if (st.dl.kind !== 'download-progress') {       // 下完了，或者失败/取消了
        stopPoll();
        store.set({
          dl: st.dl.kind === 'update-downloaded' ? st.dl : { kind: 'update-available', err: st.dl.err || '' },
          cancelling: false,
        });
        return;
      }
      store.set({ dl: st.dl, cancelling: false });
    }, { ms: POLL_MS, signal: sig.signal, immediate: false });
    poll.poke();
  }

  async function startDownload() {
    // 先画成「下载中 0%」：后端响应之前按钮就没了，不会重复点
    const jj = store.get().j;
    store.set({ dl: { kind: 'download-progress', got: 0, total: jj.size || 0 }, cancelling: false });
    try {
      const r = await getJson('/api/update/apply', { method: 'POST' });
      if (dead) return;
      if (!r.ok) { m.fail(r.err || '下载没能开始'); return; }
    } catch (e) { if (!dead) m.fail(String(e)); return; }
    if (!dead) startPoll();
  }

  async function install() {
    // 确认框的文字按纯文本渲染（_ddConfirm 用 textContent），版本号直接拼
    const jj = store.get().j;
    const ok = await _ddConfirm('重启以更新',
      '即将关闭工具并打开安装向导（v' + jj.latest + '）：正在运行的 AI 会话和串口连接会被中断。\n' +
      '向导里点「安装」→「完成」即可——装回原目录、用户数据保留，完成后新版自动启动。\n继续？');
    if (!ok || dead) return;
    store.set({ closing: true });
    try {
      const r = await getJson('/api/update/run', { method: 'POST' });
      if (dead) return;
      if (!r.ok) { store.set({ closing: false }); m.fail(r.err || '升级没能开始'); return; }
      // 成功：壳开始收尾，本界面随进程退出。但壳受理后没有 ack——第二实例被杀、
      // 单实例 IPC 异常或被安全软件拦截时，界面会永久停在「正在关闭工具」。
      // 40 秒没有进展就回落到可重试的界面（保留「重启以更新」按钮）。
      stopClose();
      closeT = timeout(() => {
        closeT = null;
        if (dead) return;
        const s = store.get();
        store.set({
          closing: false,
          dl: { kind: 'update-downloaded', version: s.j.latest, size: s.j.size,
                err: '升级没有响应（可能被安全软件拦截或进程被杀）——可以再试一次' },
        });
      }, CLOSE_WAIT_MS, sig.signal);
    } catch (e) { if (!dead) { store.set({ closing: false }); m.fail(String(e)); } }
  }

  const ctl = {
    download: () => startDownload(),
    cancel: () => {
      store.set({ cancelling: true });
      // **不停轮询**：后端在连接/重试等待/哈希阶段不能立刻响应取消，点完就停轮询会让进度条
      // 永久冻结在最后一帧、看不到「已取消」。按钮先改成「正在取消…」，轮询继续，由后端状态落定后切界面。
      getJson('/api/update/cancel', { method: 'POST' }).catch(() => {});
    },
    install: () => install(),
  };

  let root = null;
  if (updApi.mountPane) root = updApi.mountPane(container, store, ctl);
  let mo = null;
  if (typeof MutationObserver === 'function' && container.isConnected === true) {
    mo = new MutationObserver(() => { if (!container.isConnected || container.hidden) cleanup(); });
    mo.observe(document.body, { childList: true, subtree: true });
    mo.observe(container, { attributes: true, attributeFilter: ['hidden'] });
  }

  // 挂载时先对齐后端的进行中状态：用户在启动弹窗开始下载后关掉它，
  // 再打开设置页——只认 j.downloaded 的话看不到任何进度/取消入口。
  (async () => {
    try {
      const st = await state();
      if (dead || sig.signal.aborted) return;
      if (st.ok && st.dl && st.dl.kind === 'download-progress') {
        store.set({ dl: { ...st.dl } });
      } else if (j && j.downloading && !store.get().dl) {
        store.set({ dl: { kind: 'download-progress', got: 0, total: store.get().j.size || 0 } });
      }
    } catch (_) {}
    if (dead) return;
    if (store.get().dl.kind === 'download-progress') startPoll();
  })();
  return m;
}

// 启动弹窗：由 jsx 侧挂 React 模态（#fcUpdateModal），关掉 = 稍后提醒
function _fcUpdateModal(j) {
  if (document.getElementById('fcUpdateModal')) return;   // 已在
  snoozed = false;
  if (updApi.mountModal) updApi.mountModal(j, { onClose: () => { snoozed = true; } });
}

// 启动后检查一次，之后每 30 分钟一次（发布机不开机是常态，失败零打扰）。只有正式
// 安装包形态才检查；用户关过弹窗就不再自动弹
async function autoCheck() {
  try {
    const st = await state();
    if (!st.ok || !st.url || st.mode !== 'setup') return;
    const j = await check();
    if (j.has_update && !snoozed && !document.getElementById('fcUpdateModal')) _fcUpdateModal(j);
  } catch (_) {}
}

function bootAuto() {
  setTimeout(autoCheck, 6000);
  poller(() => { if (!snoozed) autoCheck(); }, { ms: AUTO_MS, immediate: false });
}

export { updApi, state, check, mount, _fcUpdateModal, autoCheck, bootAuto };
