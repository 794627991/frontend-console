// 下载中心浮层的内容（React 渲染层）：标题栏、目录、清空/关闭、记录列表、空态、页脚。
// 面板节点 #dlPanel 由 downloads.js 控制器建出与定位（显隐/位置是命令式的）；这里只画它的子内容，
// 按仓库快照（目录、记录列表）渲染，把点击交回控制器。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { ACT_LABEL, barClass, rowActs, rowPct, stateText } from './downloads-pure.js';

/** 一条下载记录：文件名、进度条、状态文案与动作按钮。 */
function DownloadRow({ r, canCancel, onAct }) {
  const pct = rowPct(r);
  const sv = stateText(r);
  const acts = rowActs(r, canCancel);
  return (
    <div className="dl-row" data-id={r.id}>
      <div className="dl-r1">
        <span className="dl-name" title={r.path || r.filename}>{r.filename}</span>
        {r.state === 'in_progress' && r.total ? <span className="dl-size">{pct}%</span> : null}
      </div>
      <div className={barClass(r)}><i style={{ width: pct + '%' }}></i></div>
      <div className="dl-r2">
        <span className={'dl-state' + (r.state === 'interrupted' ? ' bad' : '')} title={sv}>{sv}</span>
        {acts.map((a) => (
          <button className={'dl-btn' + (a === 'cancel' ? ' warn' : '')} data-act={a} key={a}
                  onClick={() => onAct(r.id, a)}>{ACT_LABEL[a]}</button>
        ))}
      </div>
    </div>
  );
}

/** 面板内的三段（.dl-head / .dl-body / .dl-foot）。 */
export function DownloadPanel({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const dirTitle = '下载目录：' + st.dir + '（点击打开）。可在 设置 → 数据目录 里修改';
  return (
    <>
      <div className="dl-head">
        <span className="dl-title">下载</span>
        <span className="dl-dir" data-dl="dir" title={dirTitle} onClick={() => ctl.onDirClick()}>{st.dir}</span>
        <button className="dl-btn" data-dl="clear" title="清掉已结束的记录（不删文件）"
                onClick={() => ctl.onClear()}>清空记录</button>
        <button className="dl-btn" data-dl="close" title="关闭（Esc）" onClick={() => ctl.onClose()}>✕</button>
      </div>
      <div className="dl-body">
        {st.rows.length
          ? st.rows.map((r) => <DownloadRow r={r} canCancel={ctl.canCancel()} onAct={ctl.onAct} key={r.id} />)
          : <div className="dl-empty">还没有下载记录</div>}
      </div>
      <div className="dl-foot">下载不弹保存窗口，文件直接存进下载目录。删除下载文件请到 设置 → 数据目录。</div>
    </>
  );
}

/** 把面板内容挂到 #dlPanel 上。返回 React 根。 */
export function mountDownloadPanel(panel, store, ctl) {
  const root = createRoot(panel);
  root.render(<DownloadPanel store={store} ctl={ctl} />);
  return root;
}
