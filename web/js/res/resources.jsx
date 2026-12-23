// 离线资源状态与安装的 React 渲染层：顶部常驻红条、安装面板（资源清单 / 日志 / 进度 /
// 手动输入路径）。控制器与安装任务跟随在 resources-ctl.js，纯逻辑在 res-pure.js。
// 对外导出：ResPanel 是业务方（设置页 sys/settings.js、自动准备控制器）经 import 取用的方法表，
// 它接管轮询、发起安装；ResBar / ResPanelModal 两个组件与 mountResBar / mountResModal 两个挂载
// 函数另行导出——挂载函数在本文件登记给控制器，组件与挂载函数供单测直接用。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import {
  resApi, resRefresh, resOpenPanel, _resRun, resCancel, _resFollow, _resOnPoll,
  autoStart, _resPrepareAct,
} from './resources-ctl.js';
import { _resBarModel, resGroupItems } from './res-pure.js';

/** 顶部常驻红条：文字 + 「去安装」/「忽略」。状态在控制器，模型由 _resBarModel 现算。 */
function ResBar({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const model = _resBarModel(st.miss, st.busy);
  const quiet = st.busy && !model.showInstall;
  return (
    <div id="resBar" style={{
      position: 'fixed', left: 0, right: 0, top: 0, zIndex: 9990, display: 'flex', alignItems: 'center',
      gap: 12, padding: '7px 14px', background: '#8a1f1f', color: '#fff', fontSize: 12.5,
      boxShadow: '0 2px 8px rgba(0,0,0,.35)',
    }}>
      <span style={{ flex: 1 }}>{model.text}</span>
      {model.showInstall ? (
        <button className="btn sm" data-res-install style={{
          background: '#fff', color: '#8a1f1f', border: 'none', padding: '3px 12px',
          borderRadius: 4, cursor: 'pointer', fontSize: 12,
        }} onClick={() => ctl.onInstall()}>去安装</button>
      ) : null}
      {quiet ? null : (
        <button className="btn sm" data-res-ignore style={{
          background: 'transparent', color: '#fdd', border: '1px solid #fdd', padding: '3px 10px',
          borderRadius: 4, cursor: 'pointer', fontSize: 12,
        }} onClick={() => ctl.onIgnore()}>忽略</button>
      )}
    </div>
  );
}

/** 清单一行：已就绪的项只写「✓ 已就绪」和版本；缺了才说原因 / 必需要求。 */
function ResItem({ it }) {
  const icon = it.ok
    ? <span style={{ color: 'var(--accent)' }}>✓</span>
    : <span style={{ color: 'var(--neon-red)' }}>✗</span>;
  return (
    <div>
      {icon} {it.name}
      {it.hard ? <u style={{
        fontStyle: 'normal', fontSize: 10, border: '1px solid var(--muted)', padding: '0 3px',
        borderRadius: 3, color: 'var(--muted)',
      }}>必需</u> : null}
      {it.ok
        ? (it.ver ? <span style={{ color: 'var(--muted)' }}> {it.ver}</span> : null)
        : <span style={{ color: 'var(--muted)', fontSize: 11 }}> {it.detail || it.fix || ''}</span>}
    </div>
  );
}

/** 安装面板：资源清单、日志、进度行、错误、手动路径输入、底部操作按钮。 */
function ResPanelModal({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const logRef = useRef(null);
  const inpRef = useRef(null);
  // 日志与聚焦都在提交之后做：渲染期间读 scrollHeight 拿到的是上一帧的高度
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [st.log.length, st.installing]);
  useEffect(() => {
    if (st.manual && inpRef.current) inpRef.current.focus();
  }, [!!st.manual]);
  const groups = st.list ? resGroupItems(st.list.items) : null;
  return (
    <div id="resPanel" className="modal show" onClick={(e) => {
      // 安装中点空白（背景）弹窗消失，重开后进度/log 全丢——装中禁背景关闭（✕ 仍可关）
      if (e.target !== e.currentTarget) return;
      if (st.installing) return;
      ctl.close();
    }}>
      <div className="box" style={{ width: 620 }}>
        <div className="head"><strong>运行环境资源</strong>
          <div className="head-actions"><button className="btn ghost icon-btn" data-res-close onClick={() => ctl.close()}>✕</button></div></div>
        <div data-res-body style={{ padding: '16px 20px', display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div data-res-list style={{ fontSize: 12, lineHeight: 1.9 }}>
            {!st.list
              ? '检测中…'
              : (groups.main.length || groups.doc.length) ? (
                <>
                  {groups.main.map((it) => <ResItem key={it.kind} it={it} />)}
                  {groups.doc.length ? (
                    <>
                      <div style={{ marginTop: 8, fontWeight: 600 }}>文档工具</div>
                      <div style={{ color: 'var(--muted)', fontSize: 11 }}>AI 的文档技能使用，不装不影响其它功能</div>
                      {groups.doc.map((it) => <ResItem key={it.kind} it={it} />)}
                    </>
                  ) : null}
                </>
              ) : <span style={{ color: 'var(--muted)' }}>（无资源清单）</span>}
          </div>
          {st.manual ? (
            <div className="res-manual" style={{ display: 'flex', gap: 8, margin: '8px 0' }}>
              <input ref={inpRef} autoComplete="off" data-res-inp placeholder="资源包完整路径（*.fcpk）"
                     value={st.manual.v || ''}
                     onChange={(e) => ctl.manualInput(e.target.value)}
                     onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); ctl.manualOk(); } }}
                     style={{ flex: 1, padding: '6px 8px', border: '1px solid #ccc', borderRadius: 4 }} />
              <button className="btn sm" data-res-ok onClick={() => ctl.manualOk()}>安装</button>
            </div>
          ) : null}
          {st.prog ? <div style={{ fontSize: 11, color: 'var(--accent)', padding: '4px 0' }}>{st.prog.text}</div> : null}
          <div data-res-log className="cs-log" style={{
            display: st.log.length || st.installing ? '' : 'none', maxHeight: 160, overflow: 'auto',
            fontSize: 11,
          }} ref={logRef}>
            {st.log.map((m, i) => <div key={i}>{m}</div>)}
          </div>
          <div data-res-err style={{ color: 'var(--neon-red)', fontSize: 11, display: st.err ? '' : 'none' }}>{st.err}</div>
        </div>
        <div className="actions" style={{
          padding: '0 20px 16px', display: 'flex', justifyContent: 'flex-end', gap: 8, flexWrap: 'wrap',
        }}>
          <button className="btn ghost" data-res-refresh onClick={() => ctl.refresh()}>⟳ 重新检测</button>
          <button className="btn ghost" data-res-path disabled={!!st.installing}
                  onClick={() => ctl.manualToggle()}>
            手动输入路径…
          </button>
          <button className="btn primary" data-res-go disabled={!!st.installing} onClick={() => ctl.pick()}>
            <span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /> 选择资源包安装
          </button>
        </div>
      </div>
    </div>
  );
}

/** 把红条挂到 host 上（同步提交）。返回 React 根。 */
function mountResBar(host, store, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(<ResBar store={store} ctl={ctl} />));
  return root;
}
resApi.mountBar = mountResBar;

/** 把安装面板挂到 host 上（同步提交）。返回 React 根。 */
function mountResModal(host, store, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(<ResPanelModal store={store} ctl={ctl} />));
  return root;
}
resApi.mountModal = mountResModal;

// 业务方只拿这一张方法表（形状不变；analyze 按对象字面量检查成员名）
const ResPanel = {
  open: resOpenPanel, refresh: resRefresh,
  install: _resRun, cancel: resCancel, follow: _resFollow,
  onPoll: _resOnPoll,
  autoStart: autoStart, prepareAct: _resPrepareAct,
};

export { ResPanel, ResBar, ResPanelModal, mountResBar, mountResModal };
