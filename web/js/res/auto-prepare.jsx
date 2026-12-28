// 首启自动准备状态卡的 React 渲染层：标题（总开关）、说明、总状态行（进度条 / 按钮）、
// 逐项行、已就绪列表、底部提示。控制器与刷新在 auto-prepare-ctl.js，纯逻辑在 auto-prepare-pure.js。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { apApi, mountAutoPrepare } from './auto-prepare-ctl.js';
import { explainError, fmtSize, autoModel, TONE, BTN } from './auto-prepare-pure.js';

function Row({ r, onAct }) {
  return (
    <div className="ap-row">
      <span className="ap-name" title={r.effect || undefined}>{r.name}</span>
      <span className="ap-state" style={{ color: TONE[r.tone] }}>{r.state}</span>
      {r.why ? <span className="ap-why dd-sub">{r.why}</span> : null}
      {r.progress
        ? <span className="ap-why dd-sub ap-num">{fmtSize(r.progress.got) + ' / ' + fmtSize(r.progress.total)}</span>
        : (!r.why && r.size && r.state !== '已跳过')
          ? <span className="ap-why dd-sub">约 {fmtSize(r.size * 1048576)}</span>
          : null}
      <span className="ap-btns">
        {r.actions.map((a) => (
          <button key={a} className="btn ghost" type="button" title={BTN[a][1]}
                  data-act={a} data-kind={r.kind} onClick={() => onAct(a, r.kind)}>{BTN[a][0]}</button>
        ))}
      </span>
    </div>
  );
}

/** 状态卡主体：按仓库快照画；纯逻辑输出每次渲染现算（进度数字跟着每帧走）。 */
export function AutoPrepare({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const m = autoModel(st.snap, st.poll);
  const cur = m.rows.find((r) => r.progress);
  const pct = cur && cur.progress.total
    ? Math.min(100, Math.round(cur.progress.got * 100 / cur.progress.total)) : 0;
  const detail = cur && cur.progress.total
    ? (fmtSize(cur.progress.got) + ' / ' + fmtSize(cur.progress.total)) : '';
  const compact = !!(ctl && ctl.compact);
  // 首次读到状态之前不报「已就绪」（null 快照在 autoModel 里按全就绪处理）
  const headText = !st.loaded && !st.headErr ? '读取中…'
    : st.headErr || m.head.text;
  const headColor = st.headErr ? TONE.bad : (!st.loaded ? TONE.muted : (TONE[m.head.tone] || ''));
  return (
    <>
      <div className="dd-label" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <span>运行环境（打开工具时自动准备缺少的组件）</span>
        <label title="关掉后打开工具不再自动下载安装；勾选依赖后仍可手动安装"
               style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 400, fontSize: 11, cursor: 'pointer' }}>
          <input type="checkbox" checked={m.enabled} disabled={!!st.swDisabled}
                 onChange={(e) => ctl.toggle(e.target.checked)} />
          <span>打开工具时自动准备</span>
        </label>
      </div>
      <div className="dd-sub">缺什么装什么；没网就等下次打开再试，不影响工具使用。</div>
      <div className="ap-head" style={{ marginTop: 8, color: headColor }}><span>{headText}</span>{detail && !compact ? <span className="ap-num" style={{ color: 'var(--muted)', fontWeight: 400 }}> （{detail}）</span> : null}</div>
      <div className="ap-bar" style={{ display: !compact && cur && cur.progress.total ? undefined : 'none' }}>
        <i style={{ display: 'block', width: pct + '%' }}></i>
      </div>
      <div className="ap-btns" style={{ display: (compact ? m.buttons.filter((b) => b !== 'start') : m.buttons).length ? undefined : 'none', margin: '4px 0 0' }}>
        {(compact ? m.buttons.filter((b) => b !== 'start') : m.buttons).map((b) => (
          <button key={b} className="btn ghost" type="button" title={BTN[b][1]}
                  data-act={b} onClick={() => ctl.act(b)}>{BTN[b][0]}</button>
        ))}
      </div>
      {!compact ? (
      <div style={{ marginTop: 2 }}>
        {m.rows.map((r) => (
          <div key={r.kind} className="ap-row" style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '4px 0' }}>
            <span className="ap-name" style={{ fontWeight: 600, color: 'var(--fg-bright)' }} title={r.effect || undefined}>{r.name}</span>
            <span className="ap-state" style={{ color: TONE[r.tone], fontSize: 11 }}>{r.state}</span>
            {r.why ? <span className="ap-why dd-sub" style={{ flex: 1, minWidth: 0 }}>{r.why}</span> : <span style={{ flex: 1 }}></span>}
            {r.progress
              ? <span className="ap-why dd-sub ap-num">{fmtSize(r.progress.got) + ' / ' + fmtSize(r.progress.total)}</span>
              : (r.size && r.state !== '已跳过' ? <span className="ap-why dd-sub">约 {fmtSize(r.size * 1048576)}</span> : null)}
            <span className="ap-btns">
              {r.actions.map((a) => (
                <button key={a} className="btn ghost" type="button" title={BTN[a][1]}
                        data-act={a} data-kind={r.kind} onClick={() => onAct(a, r.kind)} style={{ padding: '2px 8px', fontSize: 11 }}>{BTN[a][0]}</button>
              ))}
            </span>
          </div>
        ))}
      </div>) : null}
      {!compact ? <div className="dd-sub" style={{ marginTop: 4 }}>{m.readyNames.length ? '✓ 已就绪：' + m.readyNames.join('、') : ''}</div> : null}
      <div className="dd-sub" style={{ display: st.say ? undefined : 'none', color: 'var(--neon-red)' }}>{st.say}</div>
    </>
  );
}

/** 往 host 里挂状态卡的 React 根。返回 React 根。 */
export function mountAutoPreparePanel(host, store, ctl) {
  host.innerHTML = '';
  const root = createRoot(host);
  flushSync(() => root.render(<AutoPrepare store={store} ctl={ctl} />));
  return root;
}
apApi.mountPane = mountAutoPreparePanel;

export { mountAutoPrepare, explainError, fmtSize, autoModel };
