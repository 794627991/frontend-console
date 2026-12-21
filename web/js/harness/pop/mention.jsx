// @ 引用下拉：贴着输入区上缘，团队岗位在前、文件在后，两组都在时各带一行组名。画哪些由界面状态里的 mention 定
//（input-fx.js 的 updateMention 写）；每一项标着它在合并后那张表里的下标（data-mi），点了经 on.mentionPick 把下标交回宿主。
// 按下就选（不等松开）：选完宿主要把焦点与光标放回输入框。文件那一组还没回来时先写「搜索文件…」。
import { mentionItems } from '../composer/model.js';
import { useUi } from '../useui.js';
import { PopEmpty } from './items.js';

export function MentionDrop({ store, on }) {
  const m = useUi(store, 'mention');
  if (!m) return null;
  const rows = mentionItems(m);
  if (!rows.length) {
    return m.files === null ? (
      <div className="hg-mention-drop"><PopEmpty>搜索文件…</PopEmpty></div>
    ) : null;
  }
  return (
    <div className="hg-mention-drop">
      {rows.map((r, i) => (r.head ? (
        <div className="hg-mention-group" key={'g' + i}>{r.head}</div>
      ) : (
        <button type="button" className={'hg-mention-item' + (r.mi === m.sel ? ' sel' : '')} data-mi={r.mi} key={r.mi}
          onMouseDown={(e) => { e.preventDefault(); on.mentionPick(r.mi); }}>
          <b>{r.name}</b><span>{r.sub}</span>
        </button>
      )))}
    </div>
  );
}
