// TFTP/HFS 面板（React 渲染层）：标题栏（折叠指示、HFS 端口、启停开关）、目录行、
// 最近传输列表、目录文件列表。状态与行为在 tftp-ctl.js（仓库 + 控制器 + 高度记忆）、tftp.js（挂载与接线），
// 视图数据在 tftp-pure.js；这里只按快照画出来、把事件交回控制器。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { ICO } from '../core/icons.js';
import { portText, secArrow } from './tftp-pure.js';

const PORT_INPUT_STYLE = {
  width: '52px', fontFamily: 'var(--font-mono)', fontSize: '10px',
  background: 'var(--bg-input,#111)', border: '1px solid var(--accent)', borderRadius: '5px',
  padding: '2px 4px', color: 'var(--fg)', outline: 'none',
};
const DIR_INPUT_STYLE = {
  width: '100%', fontFamily: 'var(--font-mono)', fontSize: '10px',
  background: 'var(--bg-input,#111)', border: '1px solid var(--accent)', borderRadius: '5px',
  padding: '4px 6px', color: 'var(--fg)', outline: 'none',
};
const PICK_ICON = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M1.8 12.5l1.4-4.4h9.9l1.1 4.4z"/><path d="M2.5 12.5V4.5a1 1 0 0 1 1-1h2.6l1.4 1.8h4a1 1 0 0 1 1 1v1.8"/></svg>';
const TYPE_ICON = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="1.8" y="4.5" width="12.4" height="7.5" rx="1.2"/><path d="M4 6.8h.01M6.2 6.8h.01M8.4 6.8h.01M10.6 6.8h.01M12.1 6.8h.01M5 9.2h.01M7.2 9.2h.01M9.4 9.2h.01M11.6 9.2h.01M5.6 10.9h4.8"/></svg>';

/** 一条传输：图标、来源标签、文件名、大小、进度条。 */
function TransferItem({ t }) {
  return (
    <div className={'tftp-item ' + t.statusCls} title={t.title}>
      <span className="icon" dangerouslySetInnerHTML={{ __html: t.iconText ? t.iconText : t.iconHtml }} />
      <span className={'tftp-via ' + t.viaCls}>{t.viaLabel}</span>
      <span className="name">{t.name}</span>
      <span className="size">{t.size}</span>
      <div className={'bar' + (t.hasTotal ? '' : ' indeterminate')}>
        <i style={t.hasTotal ? { width: t.pct + '%' } : undefined}></i>
      </div>
    </div>
  );
}

/** 一个目录文件。 */
function FileItem({ f }) {
  return (
    <div className="tftp-file" title={f.title}>
      <span className="icon" dangerouslySetInnerHTML={{ __html: ICO.file }} />
      <span className="name">{f.name}</span>
      <span className="size">{f.size}</span>
    </div>
  );
}

/** TFTP/HFS 面板主体。 */
export function TftpPanel({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const portRef = useRef(null);
  const dirRef = useRef(null);

  useEffect(() => {
    const el = portRef.current;
    if (st.portEditing && el) { el.focus(); el.select(); }
  }, [st.portEditing]);
  useEffect(() => {
    const el = dirRef.current;
    if (st.dirEditing && el) { el.focus(); el.select(); }
  }, [st.dirEditing]);

  const composing = (ev) => !!(ev && ev.nativeEvent && ev.nativeEvent.isComposing);
  // 失焦算提交，前提是焦点真的去了页面里别的地方。窗口整个失去焦点（切到别的程序）时输入框
  // 也收到 blur——那不是提交，半截的端口 / 目录不能就这样写进后端；窗口回来时输入框还在，接着写
  const blurTo = (commit) => (ev) => { if (!document.hasFocus()) return; commit(ev.target.value); };
  const onPortBlur = blurTo((v) => ctl.finishPortEdit(true, v));
  const onDirBlur = blurTo((v) => ctl.finishDirEdit(true, v));
  const onPortKey = (ev) => {
    ev.stopPropagation();
    if (composing(ev)) return;
    if (ev.key === 'Enter') ctl.finishPortEdit(true, ev.target.value);
    else if (ev.key === 'Escape') ctl.finishPortEdit(false, ev.target.value);
  };
  const onDirKey = (ev) => {
    ev.stopPropagation();
    if (composing(ev)) return;
    if (ev.key === 'Enter') ctl.finishDirEdit(true, ev.target.value);
    else if (ev.key === 'Escape') ctl.finishDirEdit(false, ev.target.value);
  };
  const onSecClick = (ev) => {
    const sec = ev.target.closest && ev.target.closest('.tftp-sec');
    if (sec && sec.dataset && sec.dataset.sec) ctl.toggleSec(sec.dataset.sec);
  };

  return (
    <>
      <div className="tftp-head" style={{ cursor: 'pointer' }} title="点击折叠 / 展开（拖到最小也可折叠）" onClick={ctl.onHeadClick}>
        <span className="tftp-collapse-ind"></span>
        <span className="tftp-title">TFTP/HFS<span id="httpFilePort" title="点击修改端口"
          style={{ cursor: 'text', textDecoration: 'underline dotted', fontWeight: 400 }}
          onClick={(e) => ctl.startPortEdit(e)}>
          {st.portEditing
            ? <input ref={portRef} type="text" defaultValue={st.portEditOld} style={PORT_INPUT_STYLE}
                     onKeyDown={onPortKey} onBlur={onPortBlur} />
            : portText(st.httpPort)}
        </span></span>
        <span className={'tftp-toggle' + (st.running ? ' on' : '')} id="tftpToggle"
              title="启动/停止 TFTP + HFS 服务（目录共享）" onClick={ctl.toggleTftp}>
          <span className="led"></span><span id="tftpToggleText">{st.running ? '已运行' : '未运行'}</span>
        </span>
      </div>
      <div className="tftp-dir">
        <span className="path" id="tftpDirPath" title="点击选择 TFTP 目录"
              onClick={() => { if (!st.dirEditing) ctl.pickDir(); }}>
          {st.dirEditing
            ? <input ref={dirRef} type="text" defaultValue={st.dirEditOld} style={DIR_INPUT_STYLE}
                     onKeyDown={onDirKey} onBlur={onDirBlur} />
            : st.dirPath}
        </span>
        <button className="btn ghost" id="tftpPickDir" title="选择 TFTP 目录（原生对话框）" onClick={ctl.pickDir}
                dangerouslySetInnerHTML={{ __html: PICK_ICON }} />
        <button className="btn ghost" id="tftpTypeDir" title="手动输入目录路径" onClick={ctl.startDirEdit}
                dangerouslySetInnerHTML={{ __html: TYPE_ICON }} />
      </div>
      <div className="tftp-list tftp-transfers" id="tftpTransfers" onClick={onSecClick}>
        <div className="tftp-sec" data-sec="transfers" title="点击折叠/展开">
          <span>{secArrow(st.transfersOpen)} 最近传输</span><span>{st.transfers.length}</span>
        </div>
        {st.transfersOpen && (st.transfers.length
          ? st.transfers.map((t, i) => <TransferItem t={t} key={i} />)
          : <div className="tftp-empty"><div>暂无传输</div><div className="hint">设备端执行 tftp 命令即可上传/下载</div></div>)}
      </div>
      <div className="tftp-list tftp-files" id="tftpFiles" onClick={onSecClick}>
        <div className="tftp-sec" data-sec="files" title="点击折叠/展开">
          <span>{secArrow(st.filesOpen)} 目录文件</span><span>{st.files.length}</span>
        </div>
        {st.filesOpen && (st.files.length
          ? st.files.map((f, i) => <FileItem f={f} key={i} />)
          : <div className="tftp-empty"><div>目录为空或未选择</div></div>)}
      </div>
    </>
  );
}

/** 把面板挂到 #tftpPane 上（Replace 静态子节点）。返回 React 根。 */
export function mountTftpPanel(pane, store, ctl) {
  const root = createRoot(pane);
  root.render(<TftpPanel store={store} ctl={ctl} />);
  return root;
}
