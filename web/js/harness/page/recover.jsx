// 恢复会话模态（main.js 的 recoverOpen 用 openModal 打开）：磁盘上有记录、但不在当前列表里的会话；恢复只是找回入口，
// 不启动任何进程（发消息才续上原上下文）。行的文本由宿主算好交进来（rows: { i, title, meta, done }）；恢复动作经
// onRecover(i) 交回宿主，成功才把那一行标成「已恢复到列表」。
import { useState } from 'react';

export function RecoverModal({ rows, onRecover, onClose }) {
  const [done, setDone] = useState(() => new Set((rows || []).filter((r) => r.done).map((r) => r.i)));
  const [busy, setBusy] = useState(null);
  const go = async (i) => {
    if (busy !== null) return;
    setBusy(i);
    try {
      const r = await onRecover(i);
      if (r && r.ok) setDone((prev) => new Set(prev).add(i));
    } finally { setBusy(null); }
  };
  return (
    <div className="hg-modal hg-modal-recover">
      <div className="hg-modal-title">⟲ 恢复会话</div>
      <div className="hg-modal-body hg-recover-hint">以下是磁盘上有记录、但不在当前列表里的会话。恢复只是找回入口，不启动任何进程；点开会话发消息即自动续上原上下文。</div>
      <div className="hg-recover-list">
        {!(rows || []).length ? <div className="hg-list-empty">没有可恢复的会话——列表里的会话和磁盘记录是对得上的</div> : null}
        {(rows || []).map((r) => (done.has(r.i) ? (
          <div className="hg-r-item done" key={r.i}><span className="hg-r-title">✓ {r.title}</span><span className="hg-r-meta">已恢复到列表</span></div>
        ) : (
          <div className="hg-r-item" key={r.i}>
            <div className="hg-r-info">
              <div className="hg-r-title" title={r.title}>{r.title}</div>
              <div className="hg-r-meta">{r.meta}</div>
            </div>
            <button className="btn ghost hg-r-btn" data-i={r.i} disabled={busy !== null} onClick={() => go(r.i)}>
              {busy === r.i ? '恢复中…' : '恢复'}
            </button>
          </div>
        )))}
      </div>
      <div className="hg-modal-acts"><button className="btn ghost" data-hg-r-close onClick={() => onClose(null)}>关闭</button></div>
    </div>
  );
}
