// 设置页「外部依赖安装」分区的 React 渲染层：静态骨架（运行环境主卡：自动准备标题行、
// 安装进度 / 错误、统一清单（缺项行 + 已就绪胶囊）、安装操作行；安装来源卡：方式切换 +
// 资源包 / 镜像；安装日志折叠卡）。交互与动态内容在 settings-res-ctl.js。
import { useEffect, useRef } from 'react';
import { ICO16 } from '../core/icons.js';
import { bindResourcesPane } from './settings-res-ctl.js';

function ResIcon({ h }) { return <span dangerouslySetInnerHTML={{ __html: h }} />; }

const MODE_BTN = { border: 0, padding: '5px 14px', fontSize: 12, cursor: 'pointer', background: 'transparent' };
// 三张卡片的样式（对齐草图：细边框 + 圆角 + 浅一档底色）
const CARD = { border: '1px solid var(--border)', borderRadius: 10, background: 'var(--bg)', padding: '12px 14px' };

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
      <div id="rsMain" style={CARD}>
        <div id="rsAuto"></div>
        <div id="rsProg" style={{ display: 'none', marginTop: 8 }}>
          <div id="rsProgWrap" style={{ height: 6, background: 'var(--border)', borderRadius: 3, overflow: 'hidden', position: 'relative' }}>
            <div id="rsProgBar" style={{ height: '100%', width: 0, background: 'var(--accent)', transition: 'width .3s' }}></div>
          </div>
          <div className="dd-sub" id="rsProgTxt" style={{ marginTop: 4 }}>—</div>
        </div>
        <div className="dd-sub" id="rsErr" style={{ display: 'none', marginTop: 6, color: 'var(--neon-red)' }}></div>
        <div id="rsList" style={{ marginTop: 10, fontSize: '12.5px', lineHeight: 1.7 }}>检测中…</div>
        <div id="rsReadyRow" style={{ display: 'none', marginTop: 8 }}></div>
        <div id="rsReadyMore" style={{ display: 'none', marginTop: 2, padding: '2px 10px', border: '1px solid var(--border)', borderRadius: 8, overflow: 'hidden' }}></div>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'nowrap', marginTop: 12 }}>
          <label title="Node/Git 可能弹管理员提示" style={{ display: 'flex', gap: 5, alignItems: 'center', fontSize: 12, cursor: 'pointer', flexShrink: 0 }}>
            <input type="checkbox" id="rsForce" /><span>强制重装</span>
          </label>
          <span style={{ flex: 1 }}></span>
          <button className="btn primary" id="rsGo" disabled style={{ flexShrink: 0 }}><ResIcon h={ICO16.wrench} /> 安装所选</button>
          <button className="btn ghost" id="rsCancel" style={{ display: 'none' }}>■ 取消</button>
          <button className="btn ghost" id="rsPickMiss" title="把缺的项全勾上" style={{ padding: '2px 8px', fontSize: 11, flexShrink: 0 }}>全选缺项</button>
          <button className="btn ghost" id="rsRefresh" title="刷新检测（跳过探测缓存）" style={{ padding: '2px 8px', fontSize: 11, flexShrink: 0 }}>刷新检测</button>
        </div>
      </div>

      <div id="rsSrc" style={CARD}>
        <div className="dd-label">安装来源</div>
        <div style={{ display: 'flex', gap: 10, marginTop: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <div style={{ display: 'inline-flex', border: '1px solid var(--border)', borderRadius: 6, overflow: 'hidden', flexShrink: 0 }}>
            <button type="button" id="rsModeOff" style={{ ...MODE_BTN, borderRight: '1px solid var(--border)' }}>离线包</button>
            <button type="button" id="rsModeOn" style={MODE_BTN}>镜像下载</button>
          </div>
          <div id="rsPkgRow" style={{ display: 'flex', gap: 8, flex: 1, minWidth: 0 }}>
            <input autoComplete="off" type="text" id="rsPkgPath" className="dd-input" spellCheck={false}
                   placeholder="选择或粘贴 .fcpk 资源包路径" style={{ flex: 1, minWidth: 0 }} />
            <button className="btn ghost" id="rsPkgPick" style={{ flexShrink: 0 }}><ResIcon h={ICO16.folderOpen} /> 选择…</button>
          </div>
          <select id="rsMirror" className="dd-input" style={{ flex: 1, display: 'none' }} autoComplete="off"></select>
        </div>
        <div className="dd-sub" id="rsMirrorHint" style={{ marginTop: 6, display: 'none' }}></div>
        <div className="dd-sub" id="rsPkgInfo" style={{ marginTop: 6, display: 'none' }}></div>
        <div className="dd-sub" id="rsNetInfo" style={{ display: 'none', marginTop: 6 }}>—</div>
      </div>

      <details id="rsLogBox" style={{ ...CARD, padding: '10px 14px' }}>
        <summary style={{ cursor: 'pointer', fontSize: 11, fontWeight: 600, color: 'var(--fg-bright)', userSelect: 'none' }}>安装日志</summary>
        <div className="cs-log" id="rsLog" style={{ maxHeight: 170, overflow: 'auto', fontSize: 11, marginTop: 8 }}></div>
      </details>

      <div className="dd-note" id="rsNote"></div>
    </div>
  );
}
