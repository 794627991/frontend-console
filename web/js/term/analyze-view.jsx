// 终端助手「分析」面板（#statCards / #analyzeListTitle / #clusterList）的 React 渲染层。
// 容器是 index.html 的静态节点，这里只接管容器内部；数据由 analyze.js 写 analyzeStore。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { analyzeStore } from './term-assist-state.js';

const CARDS = [
  { kw: 'error', cls: 'err', label: 'ERROR', title: '点击查看最近 ERROR 条目' },
  { kw: 'warning', cls: 'warn', label: 'WARNING', title: '点击查看最近 WARNING 条目' },
  { kw: 'info', cls: 'info', label: 'INFO', title: '点击查看最近 INFO 条目' },
  { kw: 'success', cls: 'ok', label: 'SUCCESS', title: '点击查看最近 SUCCESS 条目' },
];

/** 控制器经它登记「点卡片 / 点条目」回调（analyze.js 在模块求值时登记）。 */
export const analyzeApi = {
  showList: null,      // (kw) => void
  jump: null,          // (item) => void
  flush: (fn) => flushSync(fn),
};

export function StatCards() {
  const st = useSyncExternalStore(analyzeStore.subscribe, analyzeStore.get, analyzeStore.get);
  if (!st.cards) {
    return <div className="cmd-empty">无活动连接</div>;
  }
  return CARDS.map((c) => (
    <div key={c.kw} className={'stat-card ' + c.cls} data-kw={c.kw} style={{ cursor: 'pointer' }} title={c.title}
         onClick={() => analyzeApi.showList && analyzeApi.showList(c.kw)}>
      <div className="label">{c.label}</div><div className="value">{st.cards[c.kw]}</div>
    </div>
  ));
}

export function AnalyzeList() {
  const st = useSyncExternalStore(analyzeStore.subscribe, analyzeStore.get, analyzeStore.get);
  if (!st.listKw) {
    return <div className="cmd-empty">点击 ERROR/WARNING/INFO/SUCCESS 卡片查看最近条目</div>;
  }
  if (!st.items.length) {
    const label = st.listKw.toUpperCase();
    return <div className="cmd-empty">无 {label} 条目</div>;
  }
  return st.items.map((it, i) => (
    <div key={i} className="cluster-item" data-idx={i} title={it.text}
         onClick={() => analyzeApi.jump && analyzeApi.jump(it)}>{it.text}</div>
  ));
}

export function mountAnalyze() {
  const cards = document.getElementById('statCards');
  const list = document.getElementById('clusterList');
  const title = document.getElementById('analyzeListTitle');
  if (!cards && !list) return null;
  const roots = [];
  if (cards) {
    const r = createRoot(cards);
    analyzeApi.flush(() => r.render(<StatCards />));
    roots.push(r);
  }
  if (list) {
    const r = createRoot(list);
    analyzeApi.flush(() => r.render(<AnalyzeList />));
    roots.push(r);
  }
  // 标题是静态节点的直接文本（无子元素），控制器写 textContent 即可
  void title;
  return { roots, unmount() { for (const r of roots) { try { analyzeApi.flush(() => r.unmount()); } catch (_) { try { r.unmount(); } catch (_) {} } } } };
}

// 容器在 index.html 里（页面期就有）：模块求值时挂根；没有 document（node 单测）不挂
if (typeof document !== 'undefined') {
  try { mountAnalyze(); } catch (e) { console.error('[term] 面板挂载失败', e); }
}
