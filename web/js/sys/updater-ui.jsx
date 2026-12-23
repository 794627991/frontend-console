// 在线升级的 React 渲染层：升级控件（发现新版本 / 下载进度 / 安装包已就绪）与启动弹窗。
// 控制器、轮询与接口在 updater-ctl.js；这里只按仓库快照画，事件交回控制器。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { raf } from '../core/raf.js';
import {
  updApi, state, check, mount, _fcUpdateModal, bootAuto,
} from './updater-ctl.js';

// 清单里的字段（版本、日期、说明、错误）来自发布机，React 按文本渲染即转义，不经 innerHTML
const mb = (n) => (n ? (n / 1048576).toFixed(1) + ' MB' : '');
const pct = (d) => (d && d.total ? Math.min(100, Math.round(d.got * 100 / d.total)) : 0);

/** 升级控件：按仓库快照画三段界面（新版本 / 下载中 / 已就绪）。 */
function UpdateWidget({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const j = st.j, d = st.dl, has = !!j.has_update;
  const head = has ? (
    <>
      <div style={{ marginBottom: 6 }}>发现新版本 <b>v{j.latest}</b>
        {j.size ? ' · ' + mb(j.size) : ''}{j.date ? ' · ' + j.date : ''}</div>
      {j.notes
        ? <div className="dd-sub" style={{ maxHeight: 120, overflow: 'auto', whiteSpace: 'pre-wrap' }}>{j.notes}</div>
        : null}
    </>
  ) : null;
  if (d.kind === 'download-progress') {
    const p = pct(d);
    return (
      <>
        {head}
        <div style={{ marginTop: 10, display: 'flex', alignItems: 'center', gap: 10 }}>
          <div style={{ flex: 1, height: 6, borderRadius: 3, background: 'var(--dd-bg,rgba(128,128,128,.15))', overflow: 'hidden' }}>
            <div style={{ height: '100%', width: p + '%', background: 'var(--accent,#5b9cff)', transition: 'width .2s' }}></div>
          </div>
          <span style={{ fontVariantNumeric: 'tabular-nums', fontSize: 12, color: 'var(--muted)', minWidth: 120 }}>
            {mb(d.got)}{d.total ? ' / ' + mb(d.total) : ''}
          </span>
          <button className="btn ghost" data-fc-cancel disabled={!!st.cancelling} onClick={() => ctl.cancel()}>
            {st.cancelling ? '正在取消…' : '取消'}
          </button>
        </div>
      </>
    );
  }
  if (d.kind === 'update-downloaded') {
    return (
      <>
        <div style={{ marginBottom: 6 }}>安装包已就绪 <b>v{d.version || j.latest}</b>{d.size ? ' · ' + mb(d.size) : ''}</div>
        {d.err ? <div style={{ color: 'var(--neon-orange)', marginBottom: 6 }}>{d.err}</div> : null}
        <div className="dd-sub" style={{ marginBottom: 8 }}>重启后打开安装向导：正在运行的 AI 会话和串口连接会被中断；
          向导里点「安装」→「完成」（进度可见），装回原目录，完成后新版自动启动，用户数据保留。</div>
        <button className="btn primary" data-fc-install disabled={!!st.closing} onClick={() => ctl.install()}>
          <span dangerouslySetInnerHTML={{ __html: ICO16.upload }} /> {st.closing ? '正在关闭工具，安装向导马上打开…' : '重启以更新'}
        </button>
      </>
    );
  }
  // update-available（或上次失败回到这里）
  return (
    <>
      {head}
      {d.err ? <div style={{ color: 'var(--neon-orange)', margin: '6px 0' }}>{d.err}</div> : null}
      {has
        ? <button className="btn primary" data-fc-dl style={{ marginTop: 8 }} onClick={() => ctl.download()}>
            <span dangerouslySetInnerHTML={{ __html: ICO16.upload }} /> 下载更新
          </button>
        : null}
    </>
  );
}

/** 启动弹窗：发现新版本时自动弹出；关掉 = 稍后提醒。内部控件区由 widgetFor 挂一个 React 根。 */
function UpdateModal({ j, onClose }) {
  const boxRef = useRef(null);
  const updRef = useRef(null);
  const closed = useRef(false);
  const handleRef = useRef(null);
  useEffect(() => {
    const el = updRef.current;
    if (el) handleRef.current = mount(el, j);
    if (boxRef.current) raf(() => { if (boxRef.current) boxRef.current.classList.add('show'); });
    return () => { try { if (handleRef.current) handleRef.current.unmount(); } catch (_) {} };
  }, []);
  const close = () => {
    if (closed.current) return;
    closed.current = true;
    const m = boxRef.current;
    if (m) {
      m.classList.remove('show');
      setTimeout(() => m.remove(), 250);
    }
    if (onClose) onClose();
  };
  return (
    <div className="modal" id="fcUpdateModal" ref={boxRef}>
      <div className="box" style={{ maxWidth: 460 }}>
        <div className="head"><strong><span dangerouslySetInnerHTML={{ __html: ICO16.star }} /> 发现新版本</strong>
          <div className="head-actions"><button className="btn ghost icon-btn" data-fc-x onClick={close}>✕</button></div></div>
        <div data-fc-upd ref={updRef} style={{ padding: '14px 18px 16px', fontSize: 12.5, lineHeight: 1.7, color: 'var(--fg)' }}></div>
        <div className="dd-sub" style={{ padding: '0 18px 12px' }}>关掉这个窗口 = 稍后提醒；设置 → 关于与升级 里随时可以再找到它</div>
      </div>
    </div>
  );
}

/** 把升级控件挂到 container 上（同步提交）。返回 React 根。 */
export function mountUpdateWidget(container, store, ctl) {
  const root = createRoot(container);
  flushSync(() => root.render(<UpdateWidget store={store} ctl={ctl} />));
  return root;
}
updApi.mountPane = mountUpdateWidget;

/** 把启动弹窗挂到 body 上。返回 React 根。 */
export function mountUpdateModal(j, opts) {
  const host = document.createElement('div');
  host.className = 'fc-update-modal-host';
  document.body.appendChild(host);
  const root = createRoot(host);
  const onClose = () => {
    if (opts && opts.onClose) opts.onClose();
    setTimeout(() => { try { root.unmount(); } catch (_) {} host.remove(); }, 300);
  };
  flushSync(() => root.render(<UpdateModal j={j} onClose={onClose} />));
  return root;
}
updApi.mountModal = mountUpdateModal;

bootAuto();
const FC_UPDATE = { state, check, mount, _fcUpdateModal };
export { FC_UPDATE };
