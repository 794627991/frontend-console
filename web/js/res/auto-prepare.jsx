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
  // 首次读到状态之前不报「已就绪」（null 快照在 autoModel 里按全就绪处理）
  const headText = !st.loaded && !st.headErr ? '读取中…'
    : st.headErr || m.head.text;
  const headColor = st.headErr ? TONE.bad : (!st.loaded ? TONE.muted : (TONE[m.head.tone] || ''));
  return (
    <>
      <div className="dd-label" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{ display: 'flex' }} dangerouslySetInnerHTML={{ __html: ICO16.package }} />
          <span>运行环境自动准备</span>
        </span>
        <label title="关掉后打开工具不再自动下载安装；下面的「现在开始」仍可以手动装"
               style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 400, fontSize: 11, cursor: 'pointer' }}>
          <input type="checkbox" checked={m.enabled} disabled={!!st.swDisabled}
                 onChange={(e) => ctl.toggle(e.target.checked)} />
          <span>打开工具时自动准备</span>
        </label>
      </div>
      <div className="dd-sub">第一次打开工具时，自动把缺少的组件下载并装进工具目录（卸载时会保留）。需要网络；没有网络就等下次打开再试，不影响工具本身的使用。</div>
      <div className="ap-head" style={{ marginTop: 10, color: headColor }}><span>{headText}</span>{detail ? <span className="ap-num" style={{ color: 'var(--muted)', fontWeight: 400 }}> （{detail}）</span> : null}</div>
      <div className="ap-bar" style={{ display: cur && cur.progress.total ? undefined : 'none' }}>
        <i style={{ display: 'block', width: pct + '%' }}></i>
      </div>
      <div className="ap-btns" style={{ margin: '6px 0 0' }}>
        {m.buttons.map((b) => (
          <button key={b} className="btn ghost" type="button" title={BTN[b][1]}
                  data-act={b} onClick={() => ctl.act(b)}>{BTN[b][0]}</button>
        ))}
      </div>
      <div style={{ marginTop: 4 }}>
        {m.rows.map((r) => <Row key={r.kind} r={r} onAct={ctl.act} />)}
      </div>
      <div className="dd-sub">{m.readyNames.length ? '✓ 已就绪：' + m.readyNames.join('、') : ''}</div>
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
