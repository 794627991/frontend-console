// 性能计时：页面加载各阶段上报后端（诊断启动慢）
const _perf = { domStart: performance.now(), initStart: 0, initDone: 0 };
document.addEventListener('DOMContentLoaded', () => { _perf.domReady = performance.now(); });
function _reportPerf() {
  _perf.initDone = performance.now();
  try {
    fetch('/api/ai/perf', {method:'POST',headers:{'Content-Type':'application/json'},body: JSON.stringify({
      dom_start: Math.round(_perf.domStart),
      dom_ready: Math.round(_perf.domReady || 0),
      init_done: Math.round(_perf.initDone),
      load: Math.round(_perf.initDone - _perf.domStart),
    })});
  } catch(e) {}
}
loadPorts();
refreshGlobalStatus();
connectAiSSE();
loadRecentList();  // 最近打开列表（SSH/串口/文件 快捷重开）
// 渐隐滚动条已全站自动托管（util.js MutationObserver,含工具面板全部容器）
if (typeof monacoWarmup === 'function') monacoWarmup();  // v2.2.2：空闲预热编辑器引擎，首开文件不再数秒白屏

// 自依赖提醒（每启动一次，直到用户用离线包补装）：缺哪个库 → 哪些功能不可用。
// 后端标记写过后 /api/deps_status 直接 ok——正常机器零打扰。
(async function depsStartupNotice() {
  try {
    const j = await (await fetch('/api/deps_status')).json();
    if (j.ok) return;
    const missing = [...(j.missing_req || []), ...(j.missing_opt || [])];
    if (!missing.length) return;
    const lines = missing.map(m => `  ✕ ${m[0]} —— ${m[1]}不可用`).join('\n');
    const ok = await _ddConfirm('部分功能不可用',
      `检测到缺少运行库：\n${lines}\n\n` +
      `需${(j.missing_req||[]).length ? '必需' : ''}库缺失会导致对应功能无法使用。\n` +
      `点「确定」去「设置 → 外部依赖安装」用 .fcpk 资源包一键补装；\n` +
      `点「取消」本次跳过（下次启动仍会提醒）。`);
    if (ok) openSettingsPanel('resources');
  } catch(_) {}
})();

// （这里原有启动时拉一次 Claude 面板数据的两行——为了给「最近」里的 claude 条目
//   换显示名。2026-12-01 面板与 claude 条目一起退役。）
renderCmdPane();  // 命令 tab 是默认激活面板，启动即渲染（否则空面板要切走再切回才刷新）
// v2.2.0（v3.5.9R 用户纠偏回退）：页头版本徽标/页面标题动态取自工具版本
// 单一源（src/version.py）——harness 迭代号只归 ⓘ 双行显示，前端控制台
// 品牌位只认工具版本
fetch('/api/update/state').then(r => r.json()).then(j => {
  if (!j || !j.ok || !j.current) return;
  document.title = '前端控制台 v' + j.current;
  document.querySelectorAll('[data-ver-badge]').forEach(el => {
    el.textContent = 'v' + j.current;
  });
}).catch(() => {});
// ---- v2.27.22 全局链接导航拦截（最后防线，捕获阶段）----
// WebView 就地导航一旦发生，整个工具被错误页替换且无返回入口（用户实锤：
// 消息流里 linkify 出的 http://proxy.py 一点就 ERR_NAME_NOT_RESOLVED 占满
// 窗口）。无论链接来自哪个模块的渲染，document 捕获阶段一律拦截：
// http(s) → 后端 /api/open_url 调系统默认浏览器；其余 → 只吞点击。
document.addEventListener('click', (e) => {
  const a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
  if (!a) return;
  const href = a.getAttribute('href') || '';
  e.preventDefault();
  e.stopPropagation();
  if (/^https?:/i.test(href)) {
    // P1 口径（2026-11-20 拍板）：壳形态统一开网页 tab（工具内浏览）；
    // 旧 pywebview 形态维持系统浏览器（/api/open_url）
    if (window.fcShell && window.__newWindow) { window.__newWindow(href); return; }
    fetch('/api/open_url', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({url: href})}).catch(() => {});
  }
}, true);
$('btnNewFile').onclick = (e) => newFileMenuShow(e.currentTarget);  // v2.27「新建文件」下拉：笔记/.txt/.md/自定义后缀（原一键新建笔记）
// ---- 在线升级（v2.3.4 启动提示；2026-12-01 改成安装包形态的两段式，参照 ZCode）----
// 发布与在线升级全部走 electron-builder 的安装包（升级 zip 已退役）。流程：检查 →
// 只提示有新版，不自动下载 → 用户点「下载更新」（进度、可取消）→ 用户点「重启以
// 更新」→ 后端做最终校验后请壳去装（壳先优雅收尾、再拉起安装器、然后退出；安装器
// 静默装回原目录、保留用户数据、自动启动新版）。用户选时机重启：正在跑的 AI 会话和
// 串口连接不该被一次自动重启打断。设置页「关于与升级」与这里的启动弹窗共用
// window.FC_UPDATE。
(function () {
  const POLL_MS = 700;              // 下载进度的轮询间隔
  const mounts = [];                // 当前挂载的控件：壳报失败时广播给它们
  let snoozed = false;              // 用户关过弹窗（= 稍后提醒）：本次运行不再自动弹
  let listening = false;

  function listen() {
    if (listening || !window.fcShell || !window.fcShell.onUpdateFailed) return;
    listening = true;
    // 壳校验不过安装包，或安装器没拉起来又把应用重启了：工具没退出，照常可用
    window.fcShell.onUpdateFailed((msg) => {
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
  window.FC_UPDATE = {state, check, mount, _fcUpdateModal};
})();
$('btnDiff').onclick = openDiffPicker;  // 文件对比（原生选两份 → DiffEditor tab）
$('btnBitCalc').onclick = buildBitCalcTab;  // 程序员计算器（寄存器位编辑+位运算+表达式）
$('btnVcs').onclick = buildVcsPanelTab;    // 版本控制（git/svn 工作副本，a434 独立于 Claude）
$('btnFiles').onclick = showFilesModal;  // 文件列表弹窗（打开已有文件）
$('btnClaude').onclick = claudeButtonAction;  // Claude 入口：开界面化 harness tab（claude-harness.js）；内嵌终端那种打开方式已退役（2026-12-01）
// v2.27：Claude 按钮 hover 显示实时 CLI 版本（用户要求）——后端真跑
// claude --version（60s 缓存），拿到就替换 index.html 里的静态描述
fetch('/api/claude/version').then(r => r.json()).then(j => {
  // claude --version 原文是「2.1.267 (Claude Code)」——只取版本号，
  // 避免和按钮文案拼成「Claude Code 2.1.267 (Claude Code)」的重复。
  // v2.27.1：用户定调只留版本，去掉「（真实 CLI，xterm 保真）」尾巴
  if (j && j.ok && j.version) {
    const v = (j.version.match(/\d+\.\d+\.\d+(?:\.\d+)?/) || [j.version.trim()])[0];
    $('btnClaude').title = `Claude Code v${v}`;
  }
}).catch(() => {});
// Claude 代理面板（原 D:\AI\proxy 独立工具合入：重试代理+headroom 压缩+额度监控）
// 帮助已挪设置面板最底部分区（settings.js _stRenderHelpPane）
// Proxy 顶部按钮已移入 Claude 对话页输入卡上方（hg-proxy-btn，带运行状态）；
// buildProxyTab 由 claude-harness.js 的事件委托触发，此处不再绑定。
// ---- 关闭到托盘首次提示：后端隐藏窗口前调 window._trayNotice() ----
// 暗色模态框（铁律②不用原生弹窗），带「下次不再显示」勾选（写 config tray_prompt_shown）。
// 注意：窗口即将 hide，弹窗在隐藏前一瞬展示——唤出时仍在（非阻塞展示，用户回来看得见）。
window._trayNotice = async () => {
  let m = $('trayNoticeModal');
  if (!m) {
    m = document.createElement('div');
    m.className = 'modal';
    m.id = 'trayNoticeModal';
    m.innerHTML = `
      <div class="box" style="max-width:400px;">
        <div class="head"><strong>最小化到托盘</strong>
          <div class="head-actions"><button class="btn ghost icon-btn" id="tnClose">✕</button></div></div>
        <div style="padding:16px 20px;font-size:12px;line-height:1.7;color:var(--fg);">
          点「知道了」后程序将最小化到系统托盘（不会退出——终端连接 / TFTP / Claude 会话都保持）。
          <br>单击托盘区的 <img src="/ico/app.png" alt="logo" style="width:14px;height:14px;vertical-align:-2px;"> <b>图标</b> 可重新打开窗口，右键托盘图标可彻底退出。
        </div>
        <label style="display:flex;align-items:center;gap:8px;padding:0 20px 4px;cursor:pointer;font-size:12px;color:var(--muted);">
          <input type="checkbox" id="tnDontShow"> 下次不再显示此提示（直接最小化）
        </label>
        <div style="display:flex;gap:10px;justify-content:flex-end;padding:10px 20px 16px;">
          <button class="btn primary" id="tnOk">知道了，最小化</button>
        </div>
      </div>`;
    document.body.appendChild(m);
    // ✕ 也走确认链（只关弹窗不隐藏会让用户以为取消了最小化，窗口关不掉）
    m.querySelector('#tnClose').onclick = () => m.querySelector('#tnOk').onclick();
    m.querySelector('#tnOk').onclick = async () => {
      m.classList.remove('show');
      if (m.querySelector('#tnDontShow').checked) {
        try { await fetch('/api/theme', {method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({tray_prompt_shown: true})}); } catch(_) {}
      }
      try { await pywebview.api.tray_confirm_hide(); } catch(_) {}
    };
  }
  m.classList.add('show');
};

_reportPerf();  // 初始化完成，上报计时
// a669 启动壳退场信号：本文件是最后一个 module 脚本（index.html 里 init.js
// 之后只剩内联的启动自检），执行到这里说明事件绑定、首屏数据拉取都已发起，
// 界面可以操作了。body 尾的退场脚本收到这个事件才撤遮罩。
// dispatch 包 try：启动壳是体验优化，任何情况下都不该影响真实初始化。
try { window.dispatchEvent(new Event('fc-ui-ready')); } catch (_) {}
// 轮询降载：连接增删时 refreshSidebar/refreshGlobalStatus 已被事件调用处触发，
// 周期轮询只作兜底，全部放宽（3s→15s / 5s→30s），减少常态 HTTP + 重排叠加（输入卡顿 Contributor）
setInterval(refreshGlobalStatus, 15000);
// harness 输入卡「MCP」钮的运行状态（弹层打开期间由 mcpPopOpen 自己每 5 秒拉）
setInterval(mcpStateRefresh, 30000);
setInterval(() => { if (activePortId) refreshSidebar(); }, 30000);
setInterval(() => {
  // 感知面板可见时刷新分析（用户停在分析标签）
  const activePane = document.querySelector('.panel-tab.active');
  if (activePane && activePane.dataset.pane === 'analyze') renderAnalyze();
}, 5000);
