// 编队编辑器的一行：岗位名、原型、触发方式、方案、模型（跟负责人时只写一句「跟负责人」）、两个小按钮（交代 / 删），
// 以及用不了的原因与常设交代。每一格的值由组件受控——改一格经 set 交回编辑器（它管整个岗位列表）；下拉的选项、用不了的
// 原因在行视图模型里（roster-model.js 的 rosterRow）。data-r / data-roster-* 与类名不随画法变。
import { useEffect, useRef, useState } from 'react';
import { TRIGGERS, TRIGGER_TIP } from '../roster-model.js';

const selectCell = (list, attrs, cur, set) => (
  <select {...attrs} value={cur} onChange={(e) => set(e.target.value)}>
    {list.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
  </select>
);

/** p 是编辑中的岗位，row 是它的视图模型，set(k, 值) 改这一行的一格，onRemove() 删这一行。
 *  focusName：这一行刚加进来——挂上之后把焦点放进岗位名那一格。 */
export function RosterRow({ p, row, set, onRemove, focusName, onFocused }) {
  const nameRef = useRef(null);
  const briefRef = useRef(null);
  const [briefOpen, setBriefOpen] = useState(!!p.brief);
  useEffect(() => {
    if (focusName && nameRef.current) { nameRef.current.focus(); onFocused(); }
  }, []);
  // 「交代」：展开 / 收起常设交代，展开时焦点放进去
  const toggleBrief = () => {
    const open = !briefOpen;
    setBriefOpen(open);
    if (open && briefRef.current) briefRef.current.focus();
  };
  return (
    <div className={'hg-roster-row' + (row.why ? ' bad' : '') + (p.brief ? ' has-brief' : '')} data-roster-row data-id={row.id}>
      <input data-r="name" value={p.name} maxLength={40} placeholder="岗位名" spellcheck="false" ref={nameRef}
        title="岗位名也是成员名：@ 它、把任务指派给它都用这个名字" onChange={(e) => set('name', e.target.value)} />
      {selectCell(row.archOptions, { 'data-r': 'archetype', title: '原型：成员的身份说明与工具限制' }, p.archetype, (v) => set('archetype', v))}
      {selectCell(TRIGGERS, { 'data-r': 'trigger', title: TRIGGER_TIP }, p.trigger, (v) => set('trigger', v))}
      {selectCell(row.schemeOpts, { 'data-r': 'scheme', title: '成员用的方案。跟负责人 = 用负责人当前那一家' }, p.scheme, (v) => set('scheme', v))}
      {p.scheme ? (
        <select data-r="model" value={p.model} title="岗位成员用的模型；留「默认」= 这个方案的默认模型"
          onChange={(e) => set('model', e.target.value)}>
          <option value="">方案的默认模型</option>
          {row.modelOptions.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
        </select>
      ) : (
        <span className="hg-roster-follow" title="没配方案：成员跟负责人用同一个方案与模型">跟负责人</span>
      )}
      <span className="hg-roster-ops">
        <button type="button" className="hg-roster-op" data-roster-brief
          title="常设交代：写给这个岗位的固定要求，每次就位都带上" onClick={toggleBrief}>{p.brief ? '交代 ✓' : '交代'}</button>
        <button type="button" className="hg-roster-op" data-roster-del title="删掉这个岗位（点保存才生效）" onClick={onRemove}>删</button>
      </span>
      {row.why ? <div className="hg-roster-why">{row.why}——改成别的，或选回「跟负责人」</div> : null}
      <textarea className="hg-roster-brief" data-r="brief" rows={2} hidden={!briefOpen} ref={briefRef}
        placeholder="常设交代（可选）：写给这个岗位的固定要求，每次就位都带上" value={p.brief}
        onChange={(e) => set('brief', e.target.value)} />
    </div>
  );
}
