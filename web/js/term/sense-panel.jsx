// ============================================================
// 感知面板：右侧工具面板「感知」页签——所有连接输出的实时汇总流（React 渲染层）
// ------------------------------------------------------------
// 帧的来源是 core/sense.js 的指令总线（/api/ai/stream），那里只累积数据
// （senseLines，就地 push/shift，引用不变）；本文件把它抄成一份新数组放进仓库，
// 组件订阅仓库重画。两个容器 #senseFilter / #senseList 由 index.html 提供，
// 本文件只接管容器内部。
// ============================================================
import { useLayoutEffect, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { connections } from '../core/util.js';
import { switchTab } from '../core/tabs.js';
import { onSenseLine, senseLines } from '../core/sense.js';
import { createStore } from '../core/store.js';

const MAX_ROWS = 50;          // 一次最多画多少行（与原实现同）

const _senseStore = createStore({ lines: [], filter: 'ALL' });

function kwClassOf(text) {
  const t = text.toLowerCase();
  if (/\b(error|fail|panic|fatal|denied|refused|abort|crash|oom|killed)\b/.test(t)) return 'kw-error';
  if (/\b(warn|warning|deprecated|timeout|retry|overflow)\b/.test(t)) return 'kw-warning';
  if (/\b(info|notice|starting|started|stopped|detected|ready)\b/.test(t)) return 'kw-info';
  return '';
}

function Chips() {
  const { lines, filter } = useSyncExternalStore(_senseStore.subscribe, _senseStore.get, _senseStore.get);
  const ports = ['ALL', ...new Set(lines.map((l) => l.port))];
  return ports.map((p) => (
    <span key={p} className={'chip' + (p === filter ? ' active' : '')} data-port={p}
          onClick={() => _senseStore.set({ filter: p })}>
      {p === 'ALL' ? '全部' : p}
    </span>
  ));
}

function Lines() {
  const { lines, filter } = useSyncExternalStore(_senseStore.subscribe, _senseStore.get, _senseStore.get);
  const shown = filter === 'ALL' ? lines : lines.filter((l) => l.port === filter);
  const recent = shown.slice(-MAX_ROWS);
  // 每来新行都贴底（原实现每次重画都这么干，对 #senseList 设 scrollTop）。
  // 实际滚动容器是外层 .sense-pane（overflow-y:auto），这里沿用旧写法，行为不变。
  useLayoutEffect(() => {
    const el = document.getElementById('senseList');
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines, filter]);
  return recent.map((it, i) => (
    <div key={i} className={('sense-line ' + kwClassOf(it.text || '')).trim()} data-port={it.port}
         onClick={() => { if (connections[it.port]) switchTab(it.port); }}>
      <span className="port-tag">[{it.port}]</span>{(it.text || '').slice(0, 200)}
    </div>
  ));
}

/** 把感知流的最新一份快照写进仓库（新行到达、或外部要求重画时调）。 */
function renderSense() {
  _senseStore.set({ lines: senseLines().slice() });
}

function mount() {
  const f = document.getElementById('senseFilter');
  const l = document.getElementById('senseList');
  if (!f || !l) return;
  createRoot(f).render(<Chips />);
  createRoot(l).render(<Lines />);
}
mount();
renderSense();          // 初值也读一遍现值（旧实现每次渲染都读 senseLines()）

// 新行到达即重渲
onSenseLine(renderSense);

export { renderSense, kwClassOf };
