// 文件对比查看器的 React 渲染层：工具条（互换 / 内联 / 上一处 / 下一处 / 折行 / 折叠未变 / 二进制对比 / A→B 同步 / 保存 B / 信息栏）
// 与 .diff-holder（Monaco DiffEditor 命令式挂载容器）。差异统计与 F7 导航仍在 diff-viewer.js。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { diffShellApi, diffModeApi } from './diff-viewer-state.js';
import { createDiffModeHost } from './diff-mode-host.js';

diffShellApi.flush = (fn) => flushSync(fn);
const _icoObj = new Map();
function icoObj(h) { let o = _icoObj.get(h); if (!o) { o = { __html: h }; _icoObj.set(h, o); } return o; }

export function DiffShell({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return (
    <div className="editor">
      <div className="log-viewer-toolbar">
        <button className="lv-btn" data-diff-action="swap" title="交换 A/B（左右互换重新对比）" onClick={() => ctl.action('swap')}>⇄ 互换</button>
        <button className={'lv-btn' + (st.inline ? ' active' : '')} data-diff-action="inline" title="并排/内联视图切换（内联 = 行内 +/- 标记）" onClick={() => ctl.action('inline')}>▤ 内联</button>
        <button className="lv-btn" data-diff-action="nav-prev" title="上一处差异" onClick={() => ctl.action('nav-prev')}>▲ 上一处</button>
        <button className="lv-btn" data-diff-action="nav-next" title="下一处差异" onClick={() => ctl.action('nav-next')}>▼ 下一处</button>
        <span className="lv-sep"></span>
        <button className={'lv-btn' + (st.wrap ? ' active' : '')} data-diff-action="wrap" title="切换超长行折行" onClick={() => ctl.action('wrap')}>↩ 折行</button>
        <button className={'lv-btn' + (st.collapse ? ' active' : '')} data-diff-action="collapse" title="折叠未变化区域（只看差异段）" onClick={() => ctl.action('collapse')}>⇕ 折叠未变</button>
        <button className="lv-btn" data-diff-action="tohex" title="切换为二进制对比（逐字节高亮，当前两文件不变）" onClick={() => ctl.action('tohex')}><span dangerouslySetInnerHTML={icoObj(ICO16.hex)} /> 二进制对比</button>
        <span className="lv-sep"></span>
        <button className="lv-btn" data-diff-action="sync" title="把 A（左侧基准）的改动同步到 B（右侧）——同步后 B 标为未保存，需再点「保存 B」写回磁盘" onClick={() => ctl.action('sync')}><span dangerouslySetInnerHTML={icoObj(ICO16.arrowRight)} /> A→B 同步</button>
        <button className={'lv-btn' + (st.dirty ? ' active' : '')} data-diff-action="save" title="把 B 侧内容保存回 B 的原文件（Ctrl+S）；改过的 B 标 * 提示未保存" onClick={() => ctl.action('save')}><span dangerouslySetInnerHTML={icoObj(ICO16.save)} /> 保存 B</button>
        <span className={'lv-info' + (st.same ? ' diff-same' : '')} data-diff-info="">{st.info}</span>
      </div>
      <div className="ed-main">
        <div className="diff-holder"></div>
      </div>
    </div>
  );
}

export function mountDiffShell(host, store, ctl) {
  const root = createRoot(host);
  try {
    diffShellApi.flush(() => root.render(<DiffShell store={store} ctl={ctl} />));
  } catch (e) {
    // 渲染期抛错：卸掉刚建的根再往上抛，不留无主 fiber
    try { root.unmount(); } catch (_) {}
    throw e;
  }
  return { root, unmount() { try { diffShellApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } } };
}

diffShellApi.mount = mountDiffShell;

// ---- 对比方式选择弹窗（#diffModeModal）：检测到二进制时文本 / 十六进制 / 取消三选 ----
// 显隐 / Esc / 焦点由 diff-mode-host.js 管（外层 .modal 挂 show 类）；这里只画 .box 内容。
let _modeRoot = null;
const _modeHost = createDiffModeHost((host, names) => {
  if (!_modeRoot) _modeRoot = createRoot(host);
  diffShellApi.flush(() => _modeRoot.render(<DiffModeBox names={names} onFinish={(v) => _modeHost.finish(v)} />));
});
diffModeApi.open = (names, resolve) => _modeHost.open(names, resolve);
diffModeApi.finish = (v) => _modeHost.finish(v);
function DiffModeBox({ names, onFinish }) {
  const fin = onFinish || (() => {});
  return (
    <div className="box" style={{ maxWidth: '400px' }}>
      <div className="head"><strong>选择对比方式</strong>
        <div className="head-actions"><button className="btn ghost icon-btn" id="diffModeClose" onClick={() => fin('cancel')}>✕</button></div>
      </div>
      <div style={{ padding: '16px 20px' }}>
        <div id="diffModeNames" style={{ fontFamily: 'var(--font-mono)', fontSize: '12px', color: 'var(--fg-bright)', wordBreak: 'break-all', marginBottom: '10px' }}>{names || ''}</div>
        <div style={{ fontSize: '11px', color: 'var(--muted)', marginBottom: '14px' }}>检测到二进制内容（含 NUL 字节）。文本对比可能显示乱码，字节级对比逐字节高亮。</div>
        <div style={{ display: 'flex', gap: '10px', justifyContent: 'flex-end' }}>
          <button className="btn ghost" id="diffModeCancel" onClick={() => fin('cancel')}>取消</button>
          <button className="btn ghost" id="diffModeText" onClick={() => fin('text')}>强制文本对比</button>
          <button className="btn primary" id="diffModeHex" onClick={() => fin('hex')}>二进制对比（推荐）</button>
        </div>
      </div>
    </div>
  );
}

// ---- 对比文件选择弹窗（#diffPickModal）：A/B 两栏 ----
export function DiffPickModal({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const side = (k, tag) => (
    <div className={'diff-pick-side' + (st[k] ? ' filled' : '') + (st.hover === k ? ' dragover' : '')} id={k === 'a' ? 'diffPickA' : 'diffPickB'} data-side={k}
         onClick={(e) => {
           if (e.target.classList && e.target.classList.contains('rm')) { e.stopPropagation(); ctl.rm(k); return; }
           ctl.pick(k);
         }}
         onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); ctl.hover(k); }}
         onDragLeave={() => ctl.leave(k)}>
      <div className="diff-pick-tag">{tag}</div>
      <div className="diff-pick-zone">
        <div className="diff-pick-empty" style={{ display: st[k] ? 'none' : '' }}>点击选择文件<br />或把文件拖到这里</div>
        <div className="diff-pick-file" style={{ display: st[k] ? 'flex' : 'none' }}>
          <span className="ico"><span dangerouslySetInnerHTML={icoObj(ICO16.file)} /></span><span className="fname">{st[k] || ''}</span><span className="rm" title="移除">✕</span>
        </div>
      </div>
    </div>
  );
  return (
    <div className="box" style={{ maxWidth: '720px' }}>
      <div className="head">
        <strong><span dangerouslySetInnerHTML={icoObj(ICO16.compare)} /> 文件对比</strong>
        <div className="head-actions">
          <button className="btn ghost" id="diffPickClear" title="清空两栏重新选" onClick={() => ctl.clear()}>清空</button>
          <button className="btn ghost icon-btn" id="diffPickClose" onClick={() => ctl.close()}>✕</button>
        </div>
      </div>
      <div style={{ padding: '16px 20px' }}>
        <div className="diff-pick-grid">
          {side('a', 'A · 基准')}
          <div className="diff-pick-vs">VS</div>
          {side('b', 'B · 对比')}
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: '16px', gap: '10px' }}>
          <button className="btn ghost" id="diffPickCancel" onClick={() => ctl.close()}>取消</button>
          <button className="btn primary" id="diffPickGo" disabled={!(st.a && st.b)} onClick={() => ctl.go()}>开始对比</button>
        </div>
      </div>
    </div>
  );
}

export function mountDiffPickModal(host, store, ctl) {
  const root = createRoot(host);
  diffShellApi.flush(() => root.render(<DiffPickModal store={store} ctl={ctl} />));
  return { root, unmount() { try { diffShellApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } } };
}

diffShellApi.mountPick = mountDiffPickModal;
