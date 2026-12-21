// 斜杠菜单：输入框里是「/ 加命令前缀」时弹在内联输入区的上方，内建命令在前、技能在后（宿主按前缀筛好交进来：界面状态里
// 的 slash = { list, sel }）。上下键换选中项在宿主（它挂在输入框的键盘事件上），这里只按 sel 画并把选中项滚到看得见。
// 点了经 on.popPick 交回宿主：合并后那张表的下标。
import { useLayoutEffect, useRef } from 'react';
import { useUi } from '../useui.js';
import { PopItem } from './items.js';

export function SlashPop({ store, on }) {
  const slash = useUi(store, 'slash');
  // 技能的中文说明后到时列表要重画：盯着它，值本身在 on.skillDesc 里读
  useUi(store, 'skillZh');
  const list = (slash && slash.list) || [];
  const sel = slash ? slash.sel : -1;
  const listRef = useRef(null);
  useLayoutEffect(() => {
    const el = listRef.current;
    const cur = el ? el.children[sel] : null;
    if (cur) cur.scrollIntoView({ block: 'nearest' });
  }, [sel, list]);
  return (
    <>
      <div className="hg-pop-list" ref={listRef}>
        {list.map((x, i) => (
          <PopItem key={(x.slash || x.skill) + '#' + i} attrs={{ 'data-i': i }} on={i === sel}
            name={'/' + (x.slash || x.skill)} subs={x.slash ? x.desc : on.skillDesc({ name: x.skill, desc: x.desc }, 70)}
            pick={() => on.popPick('slash', i)} />
        ))}
      </div>
      <div className="hg-pop-foot">ⓘ 输入内容以搜索命令、技能</div>
    </>
  );
}
