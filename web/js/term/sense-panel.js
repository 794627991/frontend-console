// ============================================================
// 感知面板：右侧工具面板「感知」页签——所有连接输出的实时汇总流
// ------------------------------------------------------------
// 全盘模块化阶段 3（M2）：自 sense.js 拆出。帧的来源是 core/sense.js 的
// 指令总线（/api/ai/stream），那里只累积数据（senseLines）；本文件只负责
// 渲染。sense.js 原来是「总线 + 感知流渲染 + MCP 弹层」三件事混在一起。
// ============================================================
import { $, connections, esc } from '../core/util.js';
import { switchTab } from '../core/tabs.js';
import { onSenseLine, senseLines } from '../core/sense.js';
let _senseFilter = 'ALL';

function kwClassOf(text) {
  const t = text.toLowerCase();
  if (/\b(error|fail|panic|fatal|denied|refused|abort|crash|oom|killed)\b/.test(t)) return 'kw-error';
  if (/\b(warn|warning|deprecated|timeout|retry|overflow)\b/.test(t)) return 'kw-warning';
  if (/\b(info|notice|starting|started|stopped|detected|ready)\b/.test(t)) return 'kw-info';
  return '';
}
function renderSense() {
  const list = $('senseList');
  const filter = _senseFilter;
  // 端口筛选 chip
  const ports = ['ALL', ...new Set(senseLines().map(l => l.port))];
  const filterEl = $('senseFilter');
  filterEl.innerHTML = ports.map(p =>
    `<span class="chip ${p === filter ? 'active' : ''}" data-port="${esc(p)}">${esc(p === 'ALL' ? '全部' : p)}</span>`
  ).join('');
  filterEl.querySelectorAll('.chip').forEach(c => c.onclick = () => { _senseFilter = c.dataset.port; renderSense(); });
  // 行
  let shown = senseLines();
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

// 新行到达即重渲（原 sense.js 在 push 之后直接调 renderSense）
onSenseLine(renderSense);

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { renderSense, kwClassOf };
