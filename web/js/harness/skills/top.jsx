// 面板顶栏：返回钮、标题、状态条、源下拉、搜索框、导入离线包钮（带隐藏的文件输入）。
// 状态条与下拉的数由 skills.js 落进仓库；搜索回车、换源、选文件经 on 交回 skills.js。
// 文件输入的清值再 click 在这里做（纯 DOM 交互）；选中的文件经 on.packFile 交回。
import { useRef } from 'react';
import { ICO16 } from '../../core/icons.js';
import { useUi } from '../useui.js';


export function SkTop({ store, on }) {
  const status = useUi(store, 'status');
  const srcOpts = useUi(store, 'srcOpts');
  const srcMode = useUi(store, 'srcMode');
  const fileRef = useRef(null);
  return (
    <div className="sk-top">
      <button type="button" className="sk-back" data-sk-back title="返回会话"
        onClick={() => on.back()}>←</button>
      <div className="sk-title"><b>技能仓库</b><span id="skSub">发现 · 安装 · 管理 Claude 技能</span></div>
      <span className="sk-status" id="skStatus">
        {status ? <><i className={'dot ' + status.dot}></i>{status.text}</> : null}
      </span>
      <select autoComplete="off" id="skSource"
        title="技能下载源：失败自动换下一源；源间内容不一致默认拒装"
        style={{
          background: 'var(--bg-input)', border: '1px solid var(--border)', color: 'var(--fg)',
          borderRadius: '6px', padding: '6px 8px', fontSize: '12px', maxWidth: '150px',
        }}
        value={srcMode} onChange={(e) => on.sourceChange(e.target.value)}>
        {srcOpts.length
          ? srcOpts.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)
          : <option value="">源…</option>}
      </select>
      <input autoComplete="off" className="sk-search" id="skSearch"
        placeholder="搜索技能（支持中文，自动英译）…"
        onKeyDown={(e) => { if (e.key === 'Enter') on.search(e.target.value.trim()); }}></input>
      <button type="button" className="sk-btn" data-sk-import title="导入离线包（离线安装）"
        onClick={() => { const f = fileRef.current; f.value = ''; f.click(); }}>
        <span style={{ verticalAlign: '-2.5px' }} dangerouslySetInnerHTML={{ __html: ICO16.package }}></span> 导入离线包
      </button>
      <input type="file" id="skFile" accept=".zip" style={{ display: 'none' }} ref={fileRef}
        onChange={(e) => { const f = e.target.files[0]; if (f) on.packFile(f); }}></input>
    </div>
  );
}
