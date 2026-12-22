// 设置页方案卡里的模型表（React 渲染层）：表头、逐行（模型名 / 窗口 / 默认 / 删行）、
// 「＋ 添加模型」「保存模型表」与提示。状态与行为在 profile-models.js（控制器 + 纯函数
// <profile-models-rules> 标记段）；这里只按仓库快照画，事件交回控制器。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';

/** 一行模型：模型名 / 窗口 / 默认单选 / 删行按钮。 */
function PmRow({ r, i, seq, ctl }) {
  return (
    <div className="pm-row" data-pm-i={i}>
      <input autoComplete="off" type="text" className="dd-input pm-id" data-pm-id value={r.id || ''}
             placeholder="模型名（供应商给的 ID）" spellCheck={false}
             onChange={(e) => ctl.edit(i, 'id', e.target.value)} />
      <input autoComplete="off" type="text" className="dd-input pm-ctx" data-pm-ctx data-orig={r.orig || ''} value={r.ctx}
             placeholder="未设置" spellCheck={false}
             title="上下文窗口大小：tokens 整数，或 1M / 500K / 256K 这种（1M = 1000000，最大就是 1M）。留空 = 未设置（按保守值算，宁可早压缩）"
             onChange={(e) => ctl.edit(i, 'ctx', e.target.value)} />
      <label className="pm-dflt" title="这个方案新建会话、没选模型时用它">
        <input type="radio" name={'pm-dflt-' + seq} data-pm-dflt checked={!!r.dflt}
               onChange={() => ctl.setDflt(i)} /><span>默认</span>
      </label>
      <button className="btn ghost icon-btn" data-pm-del title="从模型表里移除这一行" style={{ flexShrink: 0 }}
              onClick={() => ctl.del(i)}>✕</button>
    </div>
  );
}

/** 模型表主体：按仓库快照画行与按钮；聚焦请求（新增行 / 出错行）在提交后聚焦对应输入框。 */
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
  return (
    <div className="pm-table" data-pm-host>
      <div className="pm-head"><span>模型</span><span>窗口（tokens）</span><span>默认</span><span></span></div>
      <div data-pm-rows ref={rowsRef}>
        {rows.map((r, i) => <PmRow key={i} r={r} i={i} seq={st.seq} ctl={ctl} />)}
      </div>
      <div className="pm-acts">
        <button className="btn ghost" data-pm-add onClick={() => ctl.add()}>＋ 添加模型</button>
        <button className="btn primary" data-pm-save disabled={!!st.saving} onClick={() => ctl.save()}>保存模型表</button>
        <span className="pm-tip">窗口留空 = 未设置（按保守值，宁可早压缩）。保存后对新起的会话生效。</span>
      </div>
    </div>
  );
}

/** 把模型表挂到 host 上。返回 React 根。 */
export function mountProfileModelsPanel(host, ctl) {
  const root = createRoot(host);
  flushSync(() => root.render(<ProfileModels ctl={ctl} />));
  return root;
}
