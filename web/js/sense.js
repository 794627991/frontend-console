let senseState = { lines: [], filter: 'ALL' };
// 文件关联双击（壳 IPC 通道）：第二实例/首启 did-finish-load 后送达
if (window.fcShell && typeof window.fcShell.onOpenFile === 'function') {
  window.fcShell.onOpenFile((p) => {
    if (typeof openFileSmart === 'function') openFileSmart(p, 'auto');
  });
}
function connectAiSSE() {
  aiSse = new EventSource('/api/ai/stream');
  aiSse.onmessage = (e) => {
    try {
      const item = JSON.parse(e.data);
      // 建连握手帧（2026-11-27）：后端 `/api/ai/stream` 的 `hello` 原来写成
      // 命名事件，而这里只挂 onmessage，那条信号从来没被收到过。现在改成
      // 普通 data 消息 + `type` 字段，这里显式吃掉，别落进下面的业务分支。
      if (item && item.type === 'hello') return;
      if (item.kind) {
        // ui_action：MCP 后端/双击文件入口指令前端开界面
        if (item.kind === 'ui_action' && item.action === 'open_diff' && typeof buildDiffViewerTab === 'function') {
          buildDiffViewerTab(item.a, item.b);
        }
        // 双击关联文件（--open-file 已有实例转发）：智能分发（编辑器/阅读器/hex）
        if (item.kind === 'ui_action' && item.action === 'open_file' && typeof openFileSmart === 'function') {
          openFileSmart(item.path, 'auto');
        }
        // 截图触发（P4 Electron 覆层窗）：热键由后端广播，前端让壳开窗
        if (item.kind === 'ui_action' && item.action === 'snip_open'
            && window.fcShell && typeof window.fcShell.openSnip === 'function') {
          window.fcShell.openSnip();
        }
        // 截图完成（v2.3.12 独立窗形态）：主进程收图后广播，前端挂附件
        if (item.kind === 'ui_action' && item.action === 'snip_done'
            && typeof window.harnessAddFilesByPath === 'function') {
          window.harnessAddFilesByPath([item.path]);
        }
        // AI 浏览器（2026-11-24）：后端 src/harness/ai_browser.py 推来——展开分屏 / 操作指示
        // （光标、点击涟漪、状态条）。非壳形态没有 AI_BR，静默跳过
        if (item.kind === 'ui_action' && item.action === 'ai_browser_open'
            && window.AI_BR) {
          window.AI_BR.open();
        }
        if (item.kind === 'ui_action' && item.action === 'ai_browser_op'
            && window.AI_BR) {
          window.AI_BR.op(item);
        }
        // 下载中心（2026-11-24 用户令）：后端 src/downloads.py 推来的进度 / 完成，
        // 转给顶栏的下载面板。面板模块没加载出来时跳过（它自己会全量拉一次）
        if (item.kind === 'download' && window.DL) {
          window.DL.onEvent(item);
        }
        // 文档面板（2026-11-26 Step 3）：后端 doc_store.wait_for 推来，让前端
        // 打开 / 定位并把结果回传给 /api/doc/report_*。
        // req_id 由后端生成——回传时原样带回，后端据此唤醒等待方（6.4.3）。
        // **判据不带 kind 前缀**：信封的 kind 曾被子载荷里的文档类型覆盖成
        // "docx"（已修），但这里靠 req_id + action 双判更稳——这类请求的
        // 唯一来源就是文档服务，不会与别的 ui_action 混淆。
        if (item.req_id && item.action === 'html2pdf') { relayHtml2Pdf(item); return; }
        // **文档面板的请求也只有带壳的主界面处理**（2026-11-30 工具内 AI 实测）。
        // 和上面 html2pdf 是同一个病根：这条 SSE 是广播，AI 浏览器、网页标签里
        // 打开的工具界面也连着它，也会收到这一帧。原来它们也各打开一遍、各回传
        // 一次：先到的配上后端的等待、后到的被 404 拒收（日志里每次 open 都有
        // 一条 report_open 404）。更糟的是先到的可能是副本里那份没解析完的
        // 结果——open_document 的摘要写「0 blocks」，read_document 却读到全文。
        // 文档面板只属于主窗口（带 preload 桥的那一个），别的页面不碰。
        if (item.req_id && window.fcShell && window.DocView) {
          if (item.action === 'doc_open') { window.DocView.onOpenRequest(item); return; }
          if (item.action === 'doc_show') { window.DocView.onShowRequest(item); return; }
        }
        return; // 跳过 screen/screenctl/ui_action 帧（不进感知流）
      }
      senseState.lines.push(item);
      if (senseState.lines.length > 200) senseState.lines.shift();
      renderSense();
    } catch(err) {}
  };
  aiSse.onerror = () => {
    aiSse.close();
    setTimeout(connectAiSSE, 2000);
  };
}

// 网页转 PDF（D14；设计 6.7.6）：后端 /api/doc/page/call 推来一条调用，主界面
// 只把 method 与 args 转给壳执行，结果回传给 /api/doc/page/report，唤醒等着的
// 技能脚本。壳报错如实回传——脚本那边才不会白等到超时。后端已超时清理的话，
// 回传会得到 404，那是预期内的。
//
// **只有带壳的主界面才执行**（2026-11-30 自审 B-4）：AI 浏览器、网页标签里打开的
// 工具界面连的是同一条 SSE，也会收到这帧，但它们没有 fcShell。原来它们也回传
// 一句「不支持」，比壳快（壳的 init 至少 500 毫秒），先到先得，open 必败、call
// 随机失败。纯浏览器形态本来就不支持这个功能，脚本等后端超时即可。
function relayHtml2Pdf(item) {
  const sh = window.fcShell;
  if (!sh || typeof sh.htmlToPdfCall !== 'function') return;
  const body = { req_id: item.req_id };
  const done = (r) => {
    if (r && r.ok) {
      body.ok = true; body.value = r.value;
      if (Array.isArray(r.ignored)) body.ignored = r.ignored;   // 壳没映射的导出选项
    } else { body.ok = false; body.err = (r && r.err) || '壳没有返回结果'; }
    fetch('/api/doc/page/report', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).catch((e) => {
      // 留一条痕迹：排查时脚本那边只有「主界面没有响应」，看不出是回传没送到
      console.warn('[html2pdf] 结果没能回传给后端：', e);
    });
  };
  try {
    Promise.resolve(sh.htmlToPdfCall({ method: item.method, args: item.args }))
      .then(done, (e) => done({ ok: false, err: String((e && e.message) || e) }));
  } catch (e) { done({ ok: false, err: String((e && e.message) || e) }); }
}

// ---- MCP 状态（harness 输入卡「MCP」弹层）：后端地址 + 已注册工具 + 最近调用 ----
// 2026-12-01 用户令：终端助手的 Claude 页签整个退役，原来的 MCP 子页挪到 harness
// 输入卡「技能」旁边，与技能 / 模型走同一套弹层（harness/input-fx.js 的 openPop）。
// 数据源不变：GET /api/ai/mcp_info。弹层开着时每 5 秒拉一次；输入卡上那颗钮的
// 运行状态由 mcpStateRefresh 低频刷新。
let _mcpToolsKey = '', _mcpCallsKey = '';
let _mcpPopTimer = 0;

function mcpPopHtml() {
  return `<div class="hg-pop-title">MCP</div>
    <div class="mcp-body">
      <div class="mcp-head"><span class="dot" data-mcp-dot></span><span data-mcp-text>检测中…</span></div>
      <div class="mcp-section"><div class="title">后端地址</div><div class="mcp-mono" data-mcp-url>—</div></div>
      <div class="mcp-sheets">
        <div class="mcp-sheet-tab active" data-mcp-sheet="tools">工具 <span class="count" data-mcp-tools-n></span></div>
        <div class="mcp-sheet-tab" data-mcp-sheet="calls">最近调用 <span class="count" data-mcp-calls-n>0</span></div>
      </div>
      <div class="mcp-sheet-pane active" data-mcp-pane="tools"><div class="mcp-tools" data-mcp-tools>—</div></div>
      <div class="mcp-sheet-pane" data-mcp-pane="calls"><div class="mcp-calls" data-mcp-calls>—</div></div>
    </div>`;
}

/** 打开 MCP 弹层。anchor 是输入卡上的「MCP」钮，窄屏下是「⋯」钮。 */
function mcpPopOpen(anchor) {
  if (!anchor || typeof openPop !== 'function') return;
  const p = openPop('mcp', anchor, mcpPopHtml());
  p.querySelectorAll('[data-mcp-sheet]').forEach(t => {
    t.onclick = () => {
      p.querySelectorAll('[data-mcp-sheet]').forEach(x => x.classList.toggle('active', x === t));
      p.querySelectorAll('[data-mcp-pane]').forEach(x => x.classList.toggle('active', x.dataset.mcpPane === t.dataset.mcpSheet));
    };
  });
  // **新弹层是空壳，脏检查的 key 必须清掉**（2026-12-01 真机实测）：弹层每次打开
  // 都是 openPop 新建的 DOM，列表从占位符开始；key 却是模块级的，关掉再打开时
  // 数据没变、key 对得上，refreshMcpInfo 就跳过重建——第二次打开工具列表永远是
  // 空的。第一次打开正常只是因为 key 从 '' 变成了有内容。
  _mcpToolsKey = '';
  _mcpCallsKey = '';
  // **位置修正**（2026-12-01 真机实测，窄窗口）：openPop 按 .hg-card-wrap 的矩形算
  // left，窄模式下 card-wrap 只有一百多像素宽，这个弹层比它宽，就被推到右边、溢出
  // 视口（左缘 285、宽 504，视口 520）。这里以视口为界再夹一次：优先让右缘贴住按钮
  // 右缘，左缘不小于 6。只修这一个弹层，不动通用的 openPop。
  try {
    const wr = p.offsetParent || p.parentElement;
    const wrLeft = wr.getBoundingClientRect().left;
    const x = Math.max(6, Math.min(anchor.getBoundingClientRect().left, innerWidth - 6 - p.offsetWidth));
    p.style.left = (x - wrLeft) + 'px';
  } catch (_) {}
  refreshMcpInfo();
  clearInterval(_mcpPopTimer);
  _mcpPopTimer = setInterval(refreshMcpInfo, 5000);
}

function _mcpText(p, sel, text) {
  const el = p.querySelector(sel);
  if (el && el.textContent !== String(text)) el.textContent = text;
}

async function refreshMcpInfo() {
  // 弹层关掉后 DOM 就没了：这一拍发现没有宿主就停表，不用去挂钩 closePop
  const p = document.querySelector('.hg-pop.mcp');
  if (!p) { clearInterval(_mcpPopTimer); _mcpPopTimer = 0; return; }
  try {
    const r = await fetch('/api/ai/mcp_info');
    const j = await r.json();
    if (!j.ok || !p.isConnected) return;
    // 状态点：有 backend_url 即后端在跑（MCP server 能否连上由最近调用推断）
    const dot = p.querySelector('[data-mcp-dot]'), txt = p.querySelector('[data-mcp-text]');
    if (j.backend_url) { dot.className = 'dot on'; txt.textContent = 'MCP 后端运行中'; }
    else { dot.className = 'dot'; txt.textContent = 'MCP 后端未运行'; }
    _mcpText(p, '[data-mcp-url]', j.backend_url || '—（endpoint.json 未找到）');
    // 脏检查：内容没变就跳过 innerHTML 重建（5s 一次全量重建会叠加重排）
    const tools = j.tools || [];
    _mcpText(p, '[data-mcp-tools-n]', tools.length);
    const toolsKey = tools.map(t => t.name).join(',');
    if (toolsKey !== _mcpToolsKey) {
      _mcpToolsKey = toolsKey;
      p.querySelector('[data-mcp-tools]').innerHTML = tools.length ? tools.map(t =>
        `<div class="mcp-tool"><span class="tname">${esc(t.name)}</span><span class="tdesc">${esc(t.desc)}</span></div>`).join('') : '<div class="mcp-empty">—</div>';
    }
    // 最近调用
    const calls = j.recent_calls || [];
    _mcpText(p, '[data-mcp-calls-n]', calls.length);
    // key 用最后一条的 ts+tool+args+总数：秒精度 ts 同秒两次调用 + 封顶 20 条后 len 不变都会撞 key
    const last = calls[calls.length - 1];
    const callsKey = last ? `${last.ts}|${last.tool}|${last.args}|${calls.length}` : '0';
    if (callsKey === _mcpCallsKey) return;  // 无新调用，跳过重建
    _mcpCallsKey = callsKey;
    const callsEl = p.querySelector('[data-mcp-calls]');
    if (!calls.length) { callsEl.innerHTML = '<div class="mcp-empty">暂无调用记录（Claude Code 调用 MCP 工具后会显示）</div>'; return; }
    callsEl.innerHTML = calls.slice(-20).reverse().map(c => {
      const d = new Date(c.ts * 1000);
      const ts = d.toTimeString().slice(0, 8);
      return `<div class="mcp-call ${c.ok ? 'ok' : 'fail'}"><span class="ctime">${ts}</span><span class="ctool">${esc(c.tool)}</span> <span class="cargs">${esc(c.args || '')}</span></div>`;
    }).join('');
  } catch(e) {}
}

// 输入卡「MCP」钮上的运行状态：图标在「插头 / 断开」之间切。harness tab 不在就
// 不发请求；周期由 init.js 的轮询区驱动（30 秒一次，与左栏机器人指示灯同频），
// harness 建 tab 时也调一次。没取到状态时标成弱化态并在悬浮提示里写「状态未知」
// ——不冒充「未运行」。
async function mcpStateRefresh() {
  const chips = document.querySelectorAll('[data-hg-mcp]');
  if (!chips.length) return;
  let j = null;
  try { j = await (await fetch('/api/ai/mcp_info')).json(); } catch(_) {}
  const known = !!(j && j.ok);
  const on = known && !!j.backend_url;
  chips.forEach(el => {
    el.innerHTML = on ? ICO16.plug : ICO16.plugOff;
    el.classList.toggle('off', !on);
    el.title = on ? 'MCP：后端运行中。点开看后端地址 / 已注册工具 / 最近调用'
      : known ? 'MCP：后端未运行。点开看详情'
      : 'MCP：状态未知（没取到后端状态）。点开看详情';
  });
}

function kwClassOf(text) {
  const t = text.toLowerCase();
  if (/\b(error|fail|panic|fatal|denied|refused|abort|crash|oom|killed)\b/.test(t)) return 'kw-error';
  if (/\b(warn|warning|deprecated|timeout|retry|overflow)\b/.test(t)) return 'kw-warning';
  if (/\b(info|notice|starting|started|stopped|detected|ready)\b/.test(t)) return 'kw-info';
  return '';
}
function renderSense() {
  const list = $('senseList');
  const filter = senseState.filter;
  // 端口筛选 chip
  const ports = ['ALL', ...new Set(senseState.lines.map(l => l.port))];
  const filterEl = $('senseFilter');
  filterEl.innerHTML = ports.map(p =>
    `<span class="chip ${p === filter ? 'active' : ''}" data-port="${esc(p)}">${esc(p === 'ALL' ? '全部' : p)}</span>`
  ).join('');
  filterEl.querySelectorAll('.chip').forEach(c => c.onclick = () => { senseState.filter = c.dataset.port; renderSense(); });
  // 行
  let shown = senseState.lines;
  if (filter !== 'ALL') shown = shown.filter(l => l.port === filter);
  const recent = shown.slice(-50);
  list.innerHTML = recent.map(it => {
    const kc = kwClassOf(it.text || '');
    return `<div class="sense-line ${kc}" data-port="${esc(it.port)}"><span class="port-tag">[${esc(it.port)}]</span>${esc((it.text || '').slice(0, 200))}</div>`;
  }).join('');
  list.scrollTop = list.scrollHeight;
  // 点击行跳转到该串口标签
  list.querySelectorAll('.sense-line').forEach(el => el.onclick = () => {
    const pid = el.dataset.port;
    if (connections[pid]) switchTab(pid);
  });
}

// ---- 分析标签 ----
// 4 类关键字正则

// 模块化一期：转 ES module——跨文件裸引用消费名挂 window（eslint 神谕）。
window.connectAiSSE = connectAiSSE;
window.refreshMcpInfo = refreshMcpInfo;
// MCP 弹层（2026-12-01）：harness/main.js 用 window.mcpPopOpen 开弹层、
// init.js 的轮询区裸调 mcpStateRefresh——这两个也要挂出来。
// **漏挂过一次**（用户实测「MCP 根本点不开」，后端日志里两条未捕获错误）：
// 本文件是 ES module，顶层函数不会自动成为全局；而 L0 的 M01 只查
// window[expr] 这种动态取用，静态守卫 tests/test_module_exports.py 管这一类。
window.mcpPopOpen = mcpPopOpen;
window.mcpStateRefresh = mcpStateRefresh;
