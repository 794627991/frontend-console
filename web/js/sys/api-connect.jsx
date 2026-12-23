// 「连接 AI」向导卡（React 渲染层）：选服务商、粘贴密钥，其余全自动配好。
// 用户令：「AI 的 api，一定要尽可能少让用户配置，最好是只配置一个方案，比如 deepseek，然后填入
// apikey，剩下的模型配置都给用户配置好……开箱即用！」
// 状态与交互在 api-connect-ctl.js（fetchProviders / nudgeIfNotConnected / mountConnectWizard 也由
// 渲染层重导出，对外接口不变）。整张卡挂到 host 上（createRoot），host 自身绝不被隐藏——免密钥模板
// 只隐藏密钥 label / 输入行 / 去获取链接与跳过验证。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import {
  aiwApi, fetchProviders, nudgeIfNotConnected, mountConnectWizard,
  optionText, nowText, noteText,
} from './api-connect-ctl.js';

// 密钥框的眼睛（与设置页 Token 框同义：显示中 = 开眼）
const eyeSvg = (showing) => (showing ? ICO16.eye : ICO16.eyeOff);

/** 向导卡主体：按仓库快照画表单，事件交回控制器。 */
export function ConnectWizard({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const keyRef = useRef(null);
  useEffect(() => {
    if (ctl.registerFocus) ctl.registerFocus(() => { if (keyRef.current) keyRef.current.focus(); });
  }, [ctl]);
  const p = st.list.find(x => x.id === st.pickId) || st.list[0];
  if (!p) return null;
  const useKey = !p.no_key;
  const showKeyRow = useKey && !!p.key_url;
  return (
    <>
      <style>{`
      .aiw-link { color: var(--accent); text-decoration: none; }
      .aiw-link:hover { text-decoration: underline; }
      .aiw-btnlink { background: none; border: none; padding: 0; margin: 0; font: inherit; cursor: pointer; }
    `}</style>
      <div className="dd-label" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <span dangerouslySetInnerHTML={{ __html: ICO16.key }} /><span>连接 AI</span>
        <span id="aiwNow" className="dd-sub" style={{ margin: '0 0 0 auto' }}>{nowText(st.configured, st.list)}</span>
      </div>
      <div className="dd-sub">选一家服务商、粘贴密钥——接口地址、各档位用哪个模型、上下文窗口全部自动配好，不用再填别的。</div>
      <div className="dd-label" style={{ marginTop: 12 }}>服务商</div>
      <select id="aiwProvider" className="dd-input" autoComplete="off" style={{ marginTop: 6, cursor: 'pointer' }}
              value={st.pickId} onChange={(e) => ctl.pick(e.target.value)}>
        {st.list.map(x => <option key={x.id} value={x.id}>{optionText(x)}</option>)}
      </select>
      <div className="dd-sub" id="aiwNote">{noteText(p)}</div>
      <div className="dd-label" id="aiwKeyLbl" style={{ marginTop: 12, display: useKey ? '' : 'none' }}>API 密钥</div>
      <div className="dd-row" id="aiwKeyWrap" style={{ marginTop: 6, display: useKey ? '' : 'none' }}>
        <input ref={keyRef} type={st.showKey ? 'text' : 'password'} id="aiwKey" className="dd-input" autoComplete="off" spellCheck={false}
               placeholder="粘贴密钥" style={{ minWidth: 0, display: useKey ? '' : 'none' }}
               value={st.key} onChange={(e) => ctl.setKey(e.target.value)}
               onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); ctl.connect(true); } }} />
        <button type="button" className="pass-eye" id="aiwEye" title="显示/隐藏密钥"
                style={{ width: 32, height: 32, flexShrink: 0, display: useKey ? '' : 'none' }}
                onClick={() => ctl.toggleEye()} dangerouslySetInnerHTML={{ __html: eyeSvg(st.showKey) }} />
      </div>
      <div className="dd-sub" id="aiwKeyRow" style={{ display: showKeyRow ? '' : 'none' }}>
        还没有密钥？
        <a id="aiwKeyLink" className="aiw-link" href={useKey ? (p.key_url || '#') : '#'} target="_blank" rel="noopener noreferrer"
           style={{ display: useKey ? '' : 'none' }}>去获取</a>
      </div>
      {/* 这一行刻意不用 .dd-row：base.css 的 .dd-cur .dd-row 会把 margin-top 按成 0
          （本卡挂在 .dd-cur 里），按钮会贴住密钥框（用户实拍）。用普通 div 自己撑间距。 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 16 }}>
        <button className="btn primary" id="aiwGo" disabled={!!st.busy} onClick={() => ctl.connect(true)}>
          <span dangerouslySetInnerHTML={{ __html: ICO16.link }} /> 连接并自动配置
        </button>
        <span className="dd-sub" id="aiwState"
              style={{ margin: 0, minWidth: 0, color: st.state.bad ? 'var(--neon-red)' : 'var(--neon-green)' }}>{st.state.msg}</span>
      </div>
      <div className="dd-sub" id="aiwSkip" style={{ display: st.skipShown ? '' : 'none' }}>
        确认密钥没错、只是网络一时不通？
        <button type="button" id="aiwSkipLink" className="aiw-link aiw-btnlink"
                onClick={(e) => { e.preventDefault(); ctl.connect(false); }}>跳过验证，直接保存</button>
      </div>
    </>
  );
}

/** 把向导卡挂到 host 上（同步提交）。返回 React 根。 */
export function mountWizardRoot(host, store, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(<ConnectWizard store={store} ctl={ctl} />));
  return root;
}
aiwApi.mount = mountWizardRoot;

export { fetchProviders, nudgeIfNotConnected, mountConnectWizard };
