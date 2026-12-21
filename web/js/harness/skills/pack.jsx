// 离线包导入预览模态：复用 hg-modal 类体系。包内容（token、技能清单）由 skills.js 检查完落进
// 仓库；勾选哪些、覆不覆盖是模态自己的瞬时态，画完就丢，不进仓库。点遮罩或取消关掉
// （on.packCancel = 仓库清 pack）；「安装所选」经 on.packGo 交回，在途时按钮禁用、回来整模态关。
import { useState } from 'react';
import { useUi } from '../useui.js';
import { packView } from './model.js';

export function SkPackModal({ store, on }) {
  const pack = useUi(store, 'pack');
  const busy = useUi(store, 'packBusy');
  const v = packView(pack);
  // 默认全选；有同名冲突也不预选「覆盖已装」——覆盖要用户自己勾
  const [picked, setPicked] = useState(() => v.rows.map((r) => r.name));
  const [ow, setOw] = useState(false);
  const toggle = (name, onOff) => setPicked((p) => (onOff ? [...p, name] : p.filter((x) => x !== name)));
  return (
    <div className="hg-modal-ov" onClick={(e) => { if (e.target === e.currentTarget) on.packCancel(); }}>
      <div className="hg-modal sk-pack-box">
        <div className="hg-modal-title">离线包导入预览</div>
        <div className="sk-pack-list">
          {v.rows.map((r) => (
            <label key={r.name}>
              <input type="checkbox" value={r.name} checked={picked.includes(r.name)}
                onChange={(e) => toggle(r.name, e.target.checked)}></input>
              {' '}{r.name}
              {r.conflict ? <u className="sk-updtag">已装·将覆盖</u> : null}
            </label>
          ))}
        </div>
        {v.anyConflict ? <div className="sk-pack-tip">勾选「覆盖已装」才会替换同名技能，否则跳过</div> : null}
        <label className="sk-pack-ow">
          <input type="checkbox" data-sk-ow checked={ow} disabled={!v.anyConflict}
            onChange={(e) => setOw(e.target.checked)}></input>
          {' '}覆盖已装技能
        </label>
        <div className="hg-modal-acts">
          <button type="button" className="sk-btn" data-sk-pack-cancel
            onClick={() => on.packCancel()}>取消</button>
          <button type="button" className="sk-btn pri" data-sk-pack-go disabled={busy}
            onClick={() => on.packGo(v.rows.filter((r) => picked.includes(r.name)).map((r) => r.name), ow)}>
            安装所选</button>
        </div>
      </div>
    </div>
  );
}
