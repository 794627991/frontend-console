// ============================================================
// harness 输入卡「MCP」弹层（后端地址 + 已注册工具 + 最近调用）
// ------------------------------------------------------------
// 全盘模块化阶段 3（M2）：自 sense.js 拆出。它是 harness 输入卡的功能
// （与技能 / 模型走同一套弹层，harness/input-fx.js 的 openPop），原来放在
// 指令总线里，于是 harness/main.js 反过来依赖总线。数据源不变：
// GET /api/ai/mcp_info。
// ============================================================
// ---- MCP 状态（harness 输入卡「MCP」弹层）：后端地址 + 已注册工具 + 最近调用 ----
// 2026-12-01 用户令：终端助手的 Claude 页签整个退役，原来的 MCP 子页挪到 harness
// 输入卡「技能」旁边，与技能 / 模型走同一套弹层（harness/input-fx.js 的 openPop）。
// 数据源不变：GET /api/ai/mcp_info。弹层开着时每 5 秒拉一次；输入卡上那颗钮的
// 运行状态由 mcpStateRefresh 低频刷新。
import { ICO16 } from '../core/icons.js';
import { esc } from '../core/util.js';
import { openPop } from './input-fx.js';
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

// harness/main.js 用 window.mcpPopOpen 开弹层、init.js 的轮询区裸调
// mcpStateRefresh。**漏挂过一次**（用户实测「MCP 根本点不开」，后端日志里两条
// 未捕获错误）：ES module 的顶层函数不会自动成为全局。

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { refreshMcpInfo, mcpPopOpen, mcpStateRefresh };
