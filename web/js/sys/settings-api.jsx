// 设置页「API 配置」分区的 React 渲染层：连接 AI 向导容器 +「高级设置」
// （配置方案卡列表容器、新建方案时的名称行、打开 settings.json / 恢复默认配置）。
// 交互与逻辑在 settings-api-ctl.js；方案卡（网关、密钥、模型表）由
// settings-profiles-ctl.js 与 profile-models.js 挂进 #profList。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { ICO16 } from '../core/icons.js';
import { bindApiPane, apiStore } from './settings-api-ctl.js';

/** API 分区：仓库 v 自增时整块重建（等价旧实现的整页 innerHTML 重建）。 */
export function ApiPane() {
  const st = useSyncExternalStore(apiStore.subscribe, apiStore.get, apiStore.get);
  return <ApiPaneBody key={st.v} NEW={st.newMode} />;
}

function ApiPaneBody({ NEW }) {
  const ref = useRef(null);
  useEffect(() => {
    const pane = ref.current;
    if (!pane) return;
    bindApiPane(pane, { newMode: NEW });
    return () => { if (pane.__cleanup) { pane.__cleanup(); pane.__cleanup = null; } };
  }, []);
  return (
    <div className="dd-body" ref={ref} id="apiPane">
      <div className="tk-card" id="aiWizard"></div>
      <details className="tk-card" id="apiAdvanced" open={NEW}>
        <summary style={{ cursor: 'pointer', fontSize: 11, fontWeight: 600, color: 'var(--fg-bright)', userSelect: 'none', marginBottom: 12 }}>高级设置（每家一套：网关、密钥与它自己的模型表）</summary>
        <div style={{ borderTop: '1px solid var(--border)', paddingTop: 10 }}>
          <div className="dd-label" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <span>配置方案</span>
            <button className="btn ghost" id="profNew" title="新建一套配置：填个名字，展开新卡片后填 BASE_URL、API Key 与模型表"
                    style={{ padding: '3px 10px', fontSize: 11, flexShrink: 0, display: NEW ? 'none' : undefined }}>＋ 新建配置</button>
          </div>
          <div id="profList" style={{ marginTop: 10, marginBottom: 4, display: 'flex', flexDirection: 'column', gap: 8 }}></div>
          <div className="dd-row" style={{ display: NEW ? 'flex' : 'none', gap: 8, marginTop: 14 }}>
            <input autoComplete="off" type="text" id="profName" className="dd-input" spellCheck={false}
                   placeholder="必填——新方案的名称（如：配置1 / 智谱 / 中转站）"
                   style={{ flex: 1, borderColor: 'var(--accent)' }} />
            <button className="btn primary" id="profSaveCur" title="新建一套空白配置方案，建好后在卡片里填网关、密钥与模型表"
                    style={{ flexShrink: 0, whiteSpace: 'nowrap' }}><span dangerouslySetInnerHTML={{ __html: ICO16.save }} /> 创建方案</button>
            <button className="btn ghost" id="apiNewCancel">取消新建</button>
          </div>
        </div>
        <div className="dd-actions" style={{ marginTop: 16 }}>
          <button className="btn ghost" id="apiOpenSettings" title="在工具内打开 settings.json（Monaco 编辑）"><span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /> 打开 settings.json</button>
          <button className="btn ghost" id="apiProvision" title="恢复 Claude 默认配置（settings 缺省项补全 + statusline 重铺 + 自带 MCP 注册/授权；已有配置不动，statusline 强制覆盖）">↺ 恢复 Claude 默认配置</button>
        </div>
        <div className="dd-note" id="apiNote"></div>
      </details>
    </div>
  );
}
