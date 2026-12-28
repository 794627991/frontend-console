// 设置页方案卡里的模型表（React 渲染层）：BASE_URL / API Key（可显示/隐藏、获取模型）、
// 表头、逐行（模型名 / 窗口 / 视觉 / 默认 / 删行）、「＋ 添加模型」「保存模型表」与提示。
// 状态与行为在 profile-models.js（控制器 + 纯函数 <profile-models-rules> 标记段）；
// 这里只按仓库快照画，事件交回控制器。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';

/** 一行模型：模型名（可下拉选探测到的模型）/ 窗口 / 视觉 / 默认单选 / 删行按钮。 */
function PmRow({ r, i, seq, ctl }) {
  return (
    <div className="pm-row" data-pm-i={i} style={{ gridTemplateColumns: 'minmax(0,1.5fr) minmax(0,0.9fr) 52px 34px 26px' }}>
      <input autoComplete="off" type="text" className="dd-input pm-id" data-pm-id value={r.id || ''}
             list={'pm-models-' + seq}
             placeholder="模型名（供应商给的 ID）" spellCheck={false}
             onChange={(e) => ctl.edit(i, 'id', e.target.value)} />
      <input autoComplete="off" type="text" className="dd-input pm-ctx" data-pm-ctx data-orig={r.orig || ''} value={r.ctx}
             placeholder="未设置" spellCheck={false}
             title="上下文窗口大小：tokens 整数，或 1M / 500K / 256K 这种（1M = 1000000，最大就是 1M）。留空 = 未设置（按保守值算，宁可早压缩）"
             onChange={(e) => ctl.edit(i, 'ctx', e.target.value)} />
      <label className="pm-vis" title="这个模型支持识图"
             style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-start', gap: 3, fontSize: 11, color: 'var(--muted)', whiteSpace: 'nowrap', cursor: 'pointer', minWidth: 0 }}>
        <input type="checkbox" data-pm-vis checked={!!r.vision} style={{ margin: 0, flexShrink: 0 }}
               onChange={(e) => ctl.setVis(i, e.target.checked)} /><span>支持</span>
      </label>
      <label className="pm-dflt" title="这个方案新建会话、没选模型时用它">
        <input type="radio" name={'pm-dflt-' + seq} data-pm-dflt checked={!!r.dflt}
               onChange={() => ctl.setDflt(i)} /><span>默认</span>
      </label>
      <button className="btn ghost icon-btn" data-pm-del title="从模型表里移除这一行"
              style={{ flexShrink: 0, width: 26, height: 26, padding: 0, justifyContent: 'center' }}
              onClick={() => ctl.del(i)}>✕</button>
    </div>
  );
}

/** 方案卡展开区：网关与密钥在上，模型表在下。 */
export function ProfileModels({ ctl }) {
  const st = useSyncExternalStore(ctl.store.subscribe, ctl.store.get, ctl.store.get);
  const rowsRef = useRef(null);
  const f = st.focus;
  useEffect(() => {
    if (!f || !rowsRef.current) return;
    const row = rowsRef.current.querySelector('[data-pm-i="' + f.idx + '"]');
    const inp = row && (row.querySelector('[data-pm-id]') || row);
    if (inp && inp.focus) inp.focus();
  }, [f && f.n]);
  const rows = st.rows;
  const list = (st.probe && st.probe.list) || [];
  const eyeSvg = st.showKey ? ICO16.eye : ICO16.eyeOff;
  return (
    <div className="pm-table" data-pm-host>
      <div className="pm-field dd-row" style={{ alignItems: 'center', marginBottom: 8, flexWrap: 'nowrap' }}>
        <span className="pm-label" style={{ width: 66, flexShrink: 0, fontSize: 11, color: 'var(--muted)' }}>BASE_URL</span>
        <input autoComplete="off" type="text" className="dd-input" data-pm-base value={st.base}
               placeholder="http://…（网关地址）" spellCheck={false}
               style={{ minWidth: 0 }}
               onChange={(e) => ctl.setBase(e.target.value)} />
        <button type="button" className="btn ghost" data-pm-probe disabled={!!(st.probe && st.probe.busy)}
                title="按上面的 BASE_URL + API Key 向网关拉取可用模型列表"
                style={{ flexShrink: 0, whiteSpace: 'nowrap', padding: '6px 8px', fontSize: 11 }}
                onClick={() => ctl.probe()}><span dangerouslySetInnerHTML={{ __html: ICO16.search }} /> 获取模型</button>
      </div>
      <div className="pm-field dd-row" style={{ alignItems: 'center', marginBottom: 8, flexWrap: 'nowrap' }}>
        <span className="pm-label" style={{ width: 66, flexShrink: 0, fontSize: 11, color: 'var(--muted)' }}>API Key</span>
        <input autoComplete="off" type={st.showKey ? 'text' : 'password'} className="dd-input" data-pm-key value={st.key}
               placeholder="sk-…（API 密钥）" spellCheck={false}
               style={{ minWidth: 0 }}
               onChange={(e) => ctl.setKey(e.target.value)} />
        <button type="button" className="pass-eye" data-pm-eye
                title={st.showKey ? 'API Key 可见中，点击隐藏' : 'API Key 已隐藏，点击显示'}
                style={{ width: 32, height: 32, flexShrink: 0 }}
                onClick={() => ctl.toggleEye()} dangerouslySetInnerHTML={{ __html: eyeSvg }} />
      </div>
      <div className="pm-probe-out" data-pm-probe-out style={{ fontSize: 11, color: 'var(--muted)', marginBottom: 6, minHeight: 16 }}>{(st.probe && st.probe.msg) || ''}</div>
      <datalist id={'pm-models-' + st.seq}>
        {list.map((m) => <option key={m} value={m} />)}
      </datalist>
      <div className="pm-head" style={{ gridTemplateColumns: 'minmax(0,1.5fr) minmax(0,0.9fr) 52px 34px 26px' }}>
        <span>模型</span>
        <span title="上下文窗口大小（tokens），如 256K / 1M；留空按保守值算">窗口</span>
        <span style={{ textAlign: 'left' }}>视觉</span>
        <span style={{ textAlign: 'center' }}>默认</span>
        <span></span>
      </div>
      <div data-pm-rows ref={rowsRef}>
        {rows.map((r, i) => <PmRow key={i} r={r} i={i} seq={st.seq} ctl={ctl} />)}
      </div>
      <div className="pm-acts">
        <button className="btn ghost" data-pm-add onClick={() => ctl.add()}>＋ 添加模型</button>
        <button className="btn primary" data-pm-save disabled={!!st.saving} onClick={() => ctl.save()}>保存</button>
        <span className="pm-tip">窗口留空 = 未设置（按保守值，宁可早压缩）。保存后对新起的会话生效。</span>
      </div>
    </div>
  );
}

/** 把方案卡挂到 host 上。返回 React 根。 */
export function mountProfileModelsPanel(host, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(<ProfileModels ctl={ctl} />));
  return root;
}
