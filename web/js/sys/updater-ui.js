// ============================================================
// 在线升级的前端界面（全盘模块化阶段 3，M3：自入口 init.js 拆出）
// ------------------------------------------------------------
// 「检查 → 提示 → 下载 → 重启以更新」的整套界面原是入口 init.js 里的一个
// IIFE，导出 window.FC_UPDATE 给设置页的「关于与升级」用。入口应当零导出
// （只消费、不提供）：它一提供东西，被提供方就经入口连回了所有域——实测
// 四条跨域回路都走 settings.js → init.js → vcs-panel.js 这一段。
// 代码原样搬移，行为不变；下面每行注释里的历史照旧有效。
// 现在 FC_UPDATE 是本模块的导出，设置页经 import 取用（不再挂 window）。
// ============================================================
// ---- 在线升级（v2.3.4 启动提示；2026-12-01 改成安装包形态的两段式，参照 ZCode）----
// 发布与在线升级全部走 electron-builder 的安装包（升级 zip 已退役）。流程：检查 →
// 只提示有新版，不自动下载 → 用户点「下载更新」（进度、可取消）→ 用户点「重启以
// 更新」→ 后端做最终校验后请壳去装（壳先优雅收尾、再拉起安装器、然后退出；安装器
// 静默装回原目录、保留用户数据、自动启动新版）。用户选时机重启：正在跑的 AI 会话和
// 串口连接不该被一次自动重启打断。设置页「关于与升级」与这里的启动弹窗共用
// 本模块导出的 FC_UPDATE。
import { shell } from '../core/shell.js';
import { ICO16 } from '../core/icons.js';
import { esc, notifyPop } from '../core/util.js';
import { _ddConfirm } from '../core/dialog.js';

// ---- 闭包内赋值的导出（全盘模块化阶段 3）：原来是函数体内 `window.X = …`，赋值前
// window 上是 undefined；这里提升为模块顶层的 let（同样是 undefined 起步），原赋值处改成 `X = …`
let FC_UPDATE;
(function () {
  const POLL_MS = 700;              // 下载进度的轮询间隔
  const mounts = [];                // 当前挂载的控件：壳报失败时广播给它们
  let snoozed = false;              // 用户关过弹窗（= 稍后提醒）：本次运行不再自动弹
  let listening = false;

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
  const check = () => getJson('/api/update/check', {method: 'POST'});
  const pct = (d) => (d && d.total ? Math.min(100, Math.round(d.got * 100 / d.total)) : 0);
  const mb = (n) => (n ? (n / 1048576).toFixed(1) + ' MB' : '');
  // 清单里的字段（版本、日期、说明）来自发布机，一律转义后再进 innerHTML
  const T = (s) => esc(String(s == null ? '' : s));

  // 把升级控件渲染进 container。j 是 /api/update/check 的结果（至少要有 has_update、
  // latest）；opts.onClose 在用户点「稍后」时调用。返回的句柄带 fail(msg)。
  function mount(container, j, opts) {
    listen();
    const m = { j: j || {}, dl: (j && j.downloaded)
        ? {kind: 'update-downloaded', version: j.latest, size: j.size, err: ''}
        : {kind: 'update-available', err: ''},
      timer: null, dead: false };
    mounts.push(m);
    const stopPoll = () => { if (m.timer) { clearInterval(m.timer); m.timer = null; } };
    m.fail = (msg) => { if (m.dead) return; stopPoll(); m.dl = {kind: 'update-available', err: msg}; draw(); };

    function draw() {
      if (m.dead || !container.isConnected) {   // 容器已经不在页面上：停轮询、摘出广播列表
        m.dead = true; stopPoll();
        const i = mounts.indexOf(m); if (i >= 0) mounts.splice(i, 1);
        return;
      }
      const d = m.dl, has = m.j.has_update;
      const head = (has ? `<div style="margin-bottom:6px;">发现新版本 <b>v${T(m.j.latest)}</b>`
          + (m.j.size ? ' · ' + mb(m.j.size) : '') + (m.j.date ? ' · ' + T(m.j.date) : '') + '</div>'
          + (m.j.notes ? `<div class="dd-sub" style="max-height:120px;overflow:auto;white-space:pre-wrap;">${T(m.j.notes)}</div>` : '')
        : '');
      if (d.kind === 'download-progress') {
        const p = pct(d);
        container.innerHTML = head +
          `<div style="margin-top:10px;display:flex;align-items:center;gap:10px;">
             <div style="flex:1;height:6px;border-radius:3px;background:var(--dd-bg,rgba(128,128,128,.15));overflow:hidden;">
               <div style="height:100%;width:${p}%;background:var(--accent,#5b9cff);transition:width .2s;"></div></div>
             <span style="font-variant-numeric:tabular-nums;font-size:12px;color:var(--muted);min-width:120px;">${mb(d.got)}${d.total ? ' / ' + mb(d.total) : ''}</span>
             <button class="btn ghost" data-fc-cancel>取消</button></div>`;
        container.querySelector('[data-fc-cancel]').onclick = (e) => {
          // **不 stopPoll**（审计 P2）：后端在连接/重试等待/哈希阶段不能立刻响应
          // 取消，点完就停轮询会让进度条永久冻结在最后一帧、看不到「已取消」。
          // 按钮先改成「正在取消…」，轮询继续，由后端状态落定后切界面。
          const b = e.currentTarget;
          b.disabled = true;
          b.textContent = '正在取消…';
          getJson('/api/update/cancel', {method: 'POST'}).catch(() => {});
        };
        return;
      }
      if (d.kind === 'update-downloaded') {
        container.innerHTML = `<div style="margin-bottom:6px;">安装包已就绪 <b>v${T(d.version || m.j.latest)}</b>${d.size ? ' · ' + mb(d.size) : ''}</div>`
          + (d.err ? `<div style="color:var(--neon-orange);margin-bottom:6px;">${T(d.err)}</div>` : '')
          + `<div class="dd-sub" style="margin-bottom:8px;">重启后打开安装向导：正在运行的 AI 会话和串口连接会被中断；
             向导里点「安装」→「完成」（进度可见），装回原目录，完成后新版自动启动，用户数据保留。</div>
             <button class="btn primary" data-fc-install><span>${ICO16.upload}</span> 重启以更新</button>`;
        container.querySelector('[data-fc-install]').onclick = install;
        return;
      }
      // update-available（或上次失败回到这里）
      container.innerHTML = head +
        (d.err ? `<div style="color:var(--neon-orange);margin:6px 0;">${T(d.err)}</div>` : '') +
        (has ? `<button class="btn primary" data-fc-dl style="margin-top:8px;"><span>${ICO16.upload}</span> 下载更新</button>` : '');
      const b = container.querySelector('[data-fc-dl]');
      if (b) b.onclick = startDownload;
    }

    async function startDownload() {
      // 先画成「下载中 0%」：后端响应之前按钮就没了，不会重复点
      m.dl = {kind: 'download-progress', got: 0, total: m.j.size || 0};
      draw();
      try {
        const r = await getJson('/api/update/apply', {method: 'POST'});
        if (!r.ok) { m.fail(r.err || '下载没能开始'); return; }
      } catch (e) { m.fail(String(e)); return; }
      draw();
      startPoll();
    }

    // 下载进度轮询（启动弹窗与设置页共用；mount 时若发现「正在下载」也走它）
    function startPoll() {
      stopPoll();
      m.timer = setInterval(async () => {
        try {
          const st = await state();
          if (!st.ok || !st.dl) return;
          if (st.dl.kind !== 'download-progress') {       // 下完了，或者失败/取消了
            stopPoll();
            m.dl = st.dl.kind === 'update-downloaded'
              ? st.dl : {kind: 'update-available', err: st.dl.err || ''};
            draw();
            return;
          }
          m.dl = st.dl; draw();
        } catch (_) { /* 轮询失败：下一轮再看 */ }
      }, POLL_MS);
    }

    async function install() {
      // 确认框的文字按纯文本渲染（_ddConfirm 用 textContent），版本号直接拼
      const ok = await _ddConfirm('重启以更新',
        '即将关闭工具并打开安装向导（v' + m.j.latest + '）：正在运行的 AI 会话和串口连接会被中断。\n' +
        '向导里点「安装」→「完成」即可——装回原目录、用户数据保留，完成后新版自动启动。\n继续？');
      if (!ok) return;
      container.innerHTML = '<div class="dd-sub">正在关闭工具，安装向导马上打开…</div>';
      try {
        const r = await getJson('/api/update/run', {method: 'POST'});
        if (!r.ok) { m.fail(r.err || '升级没能开始'); return; }
        // 成功：壳开始收尾，本界面随进程退出
        // 但壳受理后没有 ack——第二实例被杀、单实例 IPC 异常或被安全软件拦截时，
        // 界面会永久停在「正在关闭工具」。40 秒没有进展就回落到可重试的界面
        // （保留「重启以更新」按钮，审计 P2）。
        if (m._closeT) clearTimeout(m._closeT);
        m._closeT = setTimeout(() => {
          if (m.dead) return;
          m.dl = {kind: 'update-downloaded', version: m.j.latest, size: m.j.size,
                  err: '升级没有响应（可能被安全软件拦截或进程被杀）——可以再试一次'};
          draw();
        }, 40000);
      } catch (e) { m.fail(String(e)); }
    }

    // 挂载时先对齐后端的进行中状态（审计 P2）：用户在启动弹窗开始下载后关掉它，
    // 再打开设置页——原来只认 j.downloaded，看不到任何进度/取消入口。
    (async () => {
      try {
        const st = await state();
        if (st.ok && st.dl && st.dl.kind === 'download-progress') {
          m.dl = { ...st.dl };
        } else if (j && j.downloading && !m.dl) {
          m.dl = {kind: 'download-progress', got: 0, total: m.j.size || 0};
        }
      } catch (_) {}
      draw();
      if (m.dl.kind === 'download-progress') startPoll();
    })();
    return m;
  }

  function _fcUpdateModal(j) {
    if (document.getElementById('fcUpdateModal')) return;   // 已在
    const m = document.createElement('div');
    m.className = 'modal';
    m.id = 'fcUpdateModal';
    m.innerHTML = `
    <div class="box" style="max-width:460px;">
      <div class="head"><strong><span>${ICO16.star}</span> 发现新版本</strong>
        <div class="head-actions"><button class="btn ghost icon-btn" data-fc-x>✕</button></div></div>
      <div data-fc-upd style="padding:14px 18px 16px;font-size:12.5px;line-height:1.7;color:var(--fg);"></div>
      <div class="dd-sub" style="padding:0 18px 12px;">关掉这个窗口 = 稍后提醒；设置 → 关于与升级 里随时可以再找到它</div>
    </div>`;
    document.body.appendChild(m);
    requestAnimationFrame(() => m.classList.add('show'));
    const close = () => { snoozed = true; m.classList.remove('show'); setTimeout(() => m.remove(), 250); };
    m.querySelector('[data-fc-x]').onclick = close;
    mount(m.querySelector('[data-fc-upd]'), j);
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
  setTimeout(autoCheck, 6000);
  setInterval(() => { if (!snoozed) autoCheck(); }, 30 * 60 * 1000);
  FC_UPDATE = {state, check, mount, _fcUpdateModal};
})();

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { FC_UPDATE };
