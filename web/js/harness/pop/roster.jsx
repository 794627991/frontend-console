// 编队编辑器（模态的内容）：一张岗位表加「添加岗位 / 恢复默认」与「取消 / 保存」。岗位列表是组件自己的状态——每一行受控，
// 改一格、删一行、加一行都在这里；保存时收成岗位列表先交宿主检查（onSave 交回 false = 有问题，宿主已经当场提示，弹窗不关），
// 通过了才经 onClose 落定；取消经 onClose(null)。
// posts / defaults 是编辑中的岗位（roster-model.js 的 rosterInit 出来的），groups 是方案表，archetypes 是原型清单。
import { useRef, useState } from 'react';
import { ICO16 } from '../../core/icons.js';
import { newPost, rosterCollect, rosterRow, rosterSet, ROSTER_MAX, TRIGGER_TIP } from '../roster-model.js';
import { RosterRow } from './roster-row.js';

export function RosterEditor({ posts, defaults, groups, archetypes, onSave, onLimit, onClose }) {
  const [list, setList] = useState(posts);
  const [focusKey, setFocusKey] = useState(null);
  const nextKey = useRef(posts.length);
  const set = (i) => (k, v) => setList((old) => rosterSet(old, i, k, v));
  const remove = (i) => setList((old) => old.filter((_, at) => at !== i));
  // 恢复默认：每一行换一个新的本地键，整表重挂——交代框的展开态跟着新岗位重算，不沿用同一个位置上上一个岗位的
  const reset = () => setList(defaults.map((p) => Object.assign({}, p, { _k: nextKey.current++ })));
  const add = () => {
    if (list.length >= ROSTER_MAX) { onLimit(); return; }
    const row = newPost(archetypes);
    row._k = nextKey.current++;
    setList((old) => old.concat([row]));
    setFocusKey(row._k);
  };
  return (
    <div className="hg-modal hg-modal-cfg hg-roster">
      <div className="hg-modal-title">
        <span className="hg-roster-tico" dangerouslySetInnerHTML={{ __html: ICO16.users }} />编队 · 团队岗位
      </div>
      <div className="hg-modal-body">
        <div className="hg-cfg-hint">岗位是团队的常设角色。团队一开工，这里的岗位全部就位；岗位配了方案 / 模型的，成员用那一家，没配的跟负责人。<b>保存后，下一次拉起成员按新编队来</b>；已经在跑的成员不变。</div>
        <div className="hg-roster-table">
          <div className="hg-roster-head"><span>岗位</span><span>原型</span><span>触发</span><span>方案</span><span>模型</span><span /></div>
          <div className="hg-roster-rows" data-roster-rows>
            {list.length ? list.map((p, i) => (
              <RosterRow key={p._k} p={p} row={rosterRow(p, groups, archetypes)} set={set(i)} onRemove={() => remove(i)}
                focusName={focusKey === p._k} onFocused={() => setFocusKey(null)} />
            )) : (
              <div className="hg-roster-empty">编队是空的：团队里没有常设岗位，成员都要负责人现拉。点「添加岗位」或「恢复默认」。</div>
            )}
          </div>
        </div>
        <div className="hg-roster-note">{TRIGGER_TIP}。岗位成员各自用配的方案，所以把它们指派出去的代码会交给那一家。</div>
      </div>
      <div className="hg-roster-foot">
        <button type="button" className="btn" onClick={add}>添加岗位</button>
        <button type="button" className="btn" title="把内置的四个岗位填回表格（点保存才生效）" onClick={reset}>恢复默认</button>
      </div>
      <div className="hg-modal-acts">
        <button type="button" className="btn" onClick={() => onClose(null)}>取消</button>
        <button type="button" className="btn primary"
          onClick={() => { const posts = rosterCollect(list); if (onSave(posts)) onClose(posts); }}>保存</button>
      </div>
    </div>
  );
}
