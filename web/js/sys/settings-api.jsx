// 设置页「API 配置」分区的 React 渲染层：连接 AI 向导容器 +「高级设置」手动表单
// （配置方案卡列表容器、方案名、Token / BASE_URL / 模型映射 / 上下文窗口、保存与底部操作）。
// 交互与逻辑在 settings-api-ctl.js；动态列表（方案卡、模型下拉浮层）由控制器写入容器。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { ICO16 } from '../core/icons.js';
import { API_MODEL_SLOTS } from './settings-pure.js';
import { bindApiPane, apiStore, EYE_OPEN_SVG } from './settings-api-ctl.js';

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
    <div className="dd-body" ref={ref}>
      <div className="dd-cur" id="aiWizard"></div>
      <details className="dd-cur" id="apiAdvanced" open={NEW}>
        <summary style={{ cursor: 'pointer', fontSize: 11, fontWeight: 600, color: 'var(--fg-bright)', userSelect: 'none', marginBottom: 12 }}>高级设置（手动填网关地址与模型）</summary>
        <div className="dd-cur">
          <div className="dd-label" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <span>配置方案（每家一套：网关、密钥与它自己的模型表）</span>
            <button className="btn ghost" id="profNew" title="新建一套配置：下方表单清空，填好保存即成新方案"
                    style={{ padding: '3px 10px', fontSize: 11, flexShrink: 0, display: NEW ? 'none' : undefined }}>＋ 新建配置</button>
          </div>
          <div id="profList" style={{ marginTop: 10, marginBottom: 4, display: 'flex', flexDirection: 'column', gap: 8 }}></div>
          <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 14 }}>
            <input autoComplete="off" type="text" id="profName" className="dd-input" spellCheck={false}
                   placeholder={NEW ? '必填——新配置将保存为这个方案名' : '方案名，如：配置1 / 智谱 / 中转站'}
                   style={{ flex: 1, borderColor: NEW ? 'var(--accent)' : undefined }} />
            <button className="btn ghost" id="profSaveCur" title="把当前 settings.json 整份（含 Token、网关、模型映射等）存为方案"
                    style={{ display: NEW ? 'none' : undefined }}><span dangerouslySetInnerHTML={{ __html: ICO16.save }} /> 存当前为方案</button>
          </div>
          <div className="dd-sub" style={{ marginTop: 8 }}>每个方案是一家人工智能服务商（网关、密钥、它自己的模型表）。「设为默认」只影响终端里的 claude、机器人与没选过模型的新会话；已有会话用哪一家的哪个模型，在会话的模型菜单里选，互不影响。</div>
        </div>
        <div className="dd-cur" style={{ paddingTop: 14, borderTop: '1px solid var(--border)' }}>
          <div className="dd-label">Claude API 配置{NEW ? <span style={{ color: 'var(--accent)' }}>（新建中——下方已清空，填好后点「保存为新方案」）</span> : null}</div>
          <div className="dd-sub">写入 ~/.claude/settings.json 的 env——留空的项不改动。改动对新开的 Claude 会话生效。</div>
          <div className="dd-label" style={{ marginTop: 12 }}>API Token（ANTHROPIC_AUTH_TOKEN）</div>
          <div className="dd-row" style={{ display: 'flex', gap: 6, marginTop: 6 }}>
            <input type="text" id="apiTokenInput" className="dd-input" spellCheck={false} autoComplete="off"
                   placeholder={NEW ? 'sk-…（新方案的 Token）' : 'sk-…（留空保持不变）'} style={{ flex: 1 }} />
            <button className="pass-eye" id="apiTokenEye" type="button" title="显示/隐藏完整 Token"
                    style={{ width: 32, height: 32, flexShrink: 0 }}
                    dangerouslySetInnerHTML={{ __html: EYE_OPEN_SVG }} />
          </div>
          <div className="dd-label" style={{ marginTop: 12 }}>BASE_URL（网关地址，随方案切换）</div>
          <div className="dd-row" style={{ display: 'flex', gap: 8, marginTop: 6 }}>
            <input autoComplete="off" type="text" id="apiBaseUrl" className="dd-input" spellCheck={false}
                   placeholder="http://…（留空保持不变）" style={{ flex: 1 }} />
            <button className="btn ghost" id="apiProbe" title="按上面的 BASE_URL + Token 向网关拉取可用模型列表"
                    style={{ flexShrink: 0, whiteSpace: 'nowrap' }}><span dangerouslySetInnerHTML={{ __html: ICO16.search }} /> 获取模型</button>
          </div>
          <div className="dd-sub" id="apiProbeOut" style={{ marginTop: 6 }}>获取模型后，模型映射框可直接下拉选择</div>
          <div className="dd-label" style={{ marginTop: 12 }}>模型映射（MODEL 与 _NAME 成对写入，留空不改）</div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: 8, marginTop: 8 }}>
            {API_MODEL_SLOTS.map(([k, n, tip]) => (
              <label key={k} title={tip} style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, cursor: 'help' }}>
                <span style={{ flexShrink: 0, width: 50, fontSize: 11, color: 'var(--muted)' }}>{n}</span>
                <input autoComplete="off" type="text" name={'dd_mk_' + k} className="dd-input" data-mk={k} spellCheck={false}
                       placeholder="不改" style={{ flex: 1, minWidth: 0 }} />
                <button type="button" className="btn ghost" data-mk1m={k}
                        title={k === 'main' ? '声明支持 1M：给模型名加/去 [1M] 后缀' : '声明支持 1M：给模型名加/去 [1M] 后缀（网关按此后缀提供百万级上下文）'}
                        style={{ flexShrink: 0, padding: '2px 7px', fontSize: 10 }}>1M</button>
              </label>
            ))}
          </div>
          <div className="dd-sub" style={{ marginTop: 8 }}>档位是「模型别名」：名字不代表型号（网关没有 Opus，就把最强模型填进 Opus 档）。鼠标悬停每档看它什么时候被用到。<b>1M</b> 按钮 = 声明该档用百万级上下文版本（模型名加/去 <b>[1M]</b> 后缀）。</div>
          <div className="dd-label" style={{ marginTop: 14 }}>上下文窗口与自动压缩</div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: 8, marginTop: 8 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
              <span style={{ flexShrink: 0, width: 64, fontSize: 11, color: 'var(--muted)' }}>压缩窗口</span>
              <input autoComplete="off" type="text" id="apiCtxWindow" className="dd-input" spellCheck={false} placeholder="不改" style={{ flex: 1, minWidth: 0 }} />
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
              <span style={{ flexShrink: 0, width: 64, fontSize: 11, color: 'var(--muted)' }}>最大上下文</span>
              <input autoComplete="off" type="text" id="apiMaxCtx" className="dd-input" spellCheck={false} placeholder="不改" style={{ flex: 1, minWidth: 0 }} />
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
              <span style={{ flexShrink: 0, width: 64, fontSize: 11, color: 'var(--muted)' }}>压缩阈值%</span>
              <input autoComplete="off" type="text" id="apiCompactPct" className="dd-input" spellCheck={false} placeholder="不改" style={{ flex: 1, minWidth: 0 }} />
            </label>
          </div>
          <div className="dd-sub" style={{ marginTop: 6 }}>压缩窗口 / 最大上下文 = tokens（如 200000），一般不用填：工具里的会话按每个模型的模型表定窗口，这两项只对终端里直接运行的 claude 起作用。压缩阈值 = 用到窗口的百分之几时自动压缩（如 85），留空 = 90%；终端里的 claude 由它自己换算，会略早一点。</div>
        </div>
        <div className="dd-row" style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 14 }}>
          <button className="btn primary" id="apiSaveAll">{NEW
            ? <><span dangerouslySetInnerHTML={{ __html: ICO16.save }} /> 保存为新方案</>
            : <><span dangerouslySetInnerHTML={{ __html: ICO16.save }} /> 保存配置</>}</button>
          {NEW ? <button className="btn ghost" id="apiNewCancel">取消新建</button> : null}
          <span className="dd-sub" style={{ margin: 0 }}>保存后新开的 Claude 会话生效（运行中的会话不变）。</span>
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
