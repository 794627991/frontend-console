// 设置页「外部依赖安装」分区的 React 渲染层：静态骨架（资源包、依赖清单容器、镜像、
// 安装区、日志 / 进度 / 错误容器、自动准备容器）。交互与动态内容在 settings-res-ctl.js。
import { useEffect, useRef } from 'react';
import { ICO16 } from '../core/icons.js';
import { bindResourcesPane } from './settings-res-ctl.js';

function ResIcon({ h }) { return <span dangerouslySetInnerHTML={{ __html: h }} />; }

export function ResourcesPane() {
  const ref = useRef(null);
  useEffect(() => {
    const pane = ref.current;
    if (!pane) return;
    bindResourcesPane(pane);
    return () => { if (pane.__cleanup) { pane.__cleanup(); pane.__cleanup = null; } };
  }, []);
  return (
    <div className="dd-body" ref={ref}>
      <div className="dd-label">外部依赖安装</div>
      <div className="dd-sub">正常情况下不用管：打开工具时会自动把缺少的组件装好，进度在下面的「运行环境自动准备」里。再往下是手动安装 / 重装与下载源的设置；已有的 AI 配置不受影响。</div>
      <div className="dd-cur" id="rsAuto" style={{ marginTop: 12 }}></div>

      <div className="dd-cur" style={{ marginTop: 12 }}>
        <div className="dd-label">资源包</div>
        <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6, alignItems: 'center' }}>
          <input autoComplete="off" type="text" id="rsPkgPath" className="dd-input" spellCheck={false}
                 placeholder="选择或粘贴 .fcpk 资源包路径" style={{ flex: 1 }} />
          <button className="btn ghost" id="rsPkgPick"><ResIcon h={ICO16.folderOpen} /> 选择…</button>
          <button className="btn ghost icon-btn" id="rsRefresh" title="重新检测">⟳</button>
        </div>
        <div className="dd-sub" id="rsPkgInfo" style={{ marginTop: 6 }}>未选择资源包</div>
      </div>

      <div className="dd-cur" style={{ marginTop: 14 }}>
        <div className="dd-label" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span>依赖清单（勾选 = 本次要安装/重装）</span>
          <span style={{ display: 'flex', gap: 6 }}>
            <button className="btn ghost" id="rsPickMiss" style={{ padding: '2px 9px', fontSize: 11 }}>全选缺项</button>
            <button className="btn ghost" id="rsPickNone" style={{ padding: '2px 9px', fontSize: 11 }}>全不选</button>
          </span>
        </div>
        <div id="rsList" style={{ marginTop: 8, fontSize: '12.5px', lineHeight: 2.0 }}>检测中…</div>
      </div>

      <div className="dd-cur" style={{ marginTop: 14 }}>
        <div className="dd-label">镜像加速（在线安装下载源）</div>
        <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6, alignItems: 'center' }}>
          <select id="rsMirror" className="dd-input" style={{ flex: 1 }} autoComplete="off"></select>
        </div>
        <div className="dd-sub" id="rsMirrorHint" style={{ marginTop: 6 }}>读取镜像配置…</div>
      </div>

      <div className="dd-cur" style={{ marginTop: 14 }}>
        <div className="dd-label">安装</div>
        <label style={{ display: 'flex', gap: 8, alignItems: 'flex-start', marginTop: 8, fontSize: 12, cursor: 'pointer' }}>
          <input type="checkbox" id="rsForce" style={{ marginTop: 3 }} />
          <span>强制重装（覆盖现有安装）
            <span className="dd-sub" style={{ display: 'block', marginTop: 2 }}>Node/Git 重装可能弹管理员提示。</span></span>
        </label>
        <div className="dd-actions" style={{ marginTop: 10, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button className="btn primary" id="rsGo" disabled><ResIcon h={ICO16.wrench} /> 离线包安装所选</button>
          <button className="btn ghost" id="rsOnlineGo" disabled title="">在线安装所选</button>
          <button className="btn ghost" id="rsCancel" style={{ display: 'none' }}>■ 取消</button>
        </div>
        <div className="dd-sub" id="rsNetInfo" style={{ display: 'none', marginTop: 6 }}>—</div>
        <div id="rsProg" style={{ display: 'none', marginTop: 10 }}>
          <div id="rsProgWrap" style={{ height: 6, background: 'var(--border)', borderRadius: 3, overflow: 'hidden', position: 'relative' }}>
            <div id="rsProgBar" style={{ height: '100%', width: 0, background: 'var(--accent)', transition: 'width .3s' }}></div>
          </div>
          <div className="dd-sub" id="rsProgTxt" style={{ marginTop: 4 }}>—</div>
        </div>
        <div className="dd-sub" id="rsErr" style={{ display: 'none', marginTop: 6, color: 'var(--neon-red)' }}></div>
        <div className="cs-log" id="rsLog" style={{ display: 'none', maxHeight: 170, overflow: 'auto', fontSize: 11, marginTop: 8 }}></div>
      </div>

      <div className="dd-note" id="rsNote"></div>
    </div>
  );
}
