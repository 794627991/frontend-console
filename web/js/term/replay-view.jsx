// 日志回放面板（#replayPanel）的 React 内容层：头部（标题 / 信息行 / 播放 / 暂停 / 关闭）、
// 正文容器（#replayBody 的命令式逐行追加区）、底部（时间 / 进度条 / 总时长 / 倍速）。
// 宿主 <div class="replay-panel" id="replayPanel"> 由 index.html 提供，show 类由 mountReplayPanel
// 订阅 replayStore 写到宿主自身（React 只接管宿主内部，不能在自己的根上套一层同样 class 的壳，
// 否则 show 加在内层而外层恒 display:none）。按钮与输入框不传 React 事件/value（replay.js 挂载后按 id 绑定/直接写）。
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { replayStore, replayShellApi } from './replay-state.js';

replayShellApi.flush = (fn) => flushSync(fn);

const INFO_STYLE = { color: 'var(--muted)', fontSize: '11px' };
const TIME_STYLE = { color: 'var(--muted)', fontSize: '11px', fontFamily: 'var(--font-mono)' };
const SPEED_STYLE = { padding: '4px 24px 4px 8px' };

const PAUSE_SVG = (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"
       strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M6 3.5v9M10 3.5v9" />
  </svg>
);

export function ReplayPanel() {
  return (
    <>
      <div className="replay-head">
        <strong id="replayTitle">回放</strong>
        <span className="info" id="replayInfo" style={INFO_STYLE}></span>
        <span style={{ flex: 1 }}></span>
        <button className="btn ghost" id="btnReplayPlay">▶ 播放</button>
        <button className="btn ghost" id="btnReplayPause">{PAUSE_SVG}</button>
        <button className="btn ghost" id="btnReplayClose">✕ 关闭</button>
      </div>
      <div className="replay-body" id="replayBody"></div>
      <div className="replay-foot">
        <span className="info" id="replayTime" style={TIME_STYLE}>00:00</span>
        <input type="range" id="replaySeek" min="0" max="100" defaultValue="0" />
        <span className="info" id="replayTotal" style={TIME_STYLE}>00:00</span>
        <select id="replaySpeed" className="btn ghost" style={SPEED_STYLE} defaultValue="1">
          <option value="4">4x</option>
          <option value="2">2x</option>
          <option value="1">1x</option>
          <option value="0.5">0.5x</option>
        </select>
      </div>
    </>
  );
}

/** 面板显隐：show 类加在宿主 #replayPanel 自己身上（宿主自带 replay-panel 类，show 由它控显示）。 */
export function syncReplayHost(host, open) {
  if (host && host.classList) host.classList.toggle('show', !!open);
}

/** 宿主跟仓库：先把当前 open 落到宿主，再订阅后续变化；返回取消订阅。 */
export function bindReplayHost(host, store) {
  syncReplayHost(host, store.get().open);
  return store.subscribe((st) => syncReplayHost(host, st.open));
}

export function mountReplayPanel() {
  const host = document.getElementById('replayPanel');
  if (!host) return null;
  const prev = host.innerHTML;              // 旧静态骨架：挂载失败时原样放回
  host.innerHTML = '';                      // 旧静态骨架退场，由 React 重画内部三段
  let unsub = null, root = null;
  try {
    unsub = bindReplayHost(host, replayStore);
    root = createRoot(host);
    replayShellApi.flush(() => root.render(<ReplayPanel />));
  } catch (e) {
    // 挂载失败不留半截：退订、卸根、把静态骨架放回去，再往上抛
    try { if (unsub) unsub(); } catch (_) {}
    try { if (root) root.unmount(); } catch (_) {}
    try { host.innerHTML = prev; } catch (_) {}
    throw e;
  }
  return { root, unmount() { if (unsub) unsub(); try { replayShellApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } } };
}

// 页面期容器已存在：模块求值时挂根；无 document（node 单测）不挂
if (typeof document !== 'undefined') {
  try { mountReplayPanel(); } catch (e) { console.error('[term] 回放面板挂载失败', e); }
}
