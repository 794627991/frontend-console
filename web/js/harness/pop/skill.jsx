// 「技能」弹层：一个技能一项，右边是它的说明（宿主给：on.skillDesc，中文说明可能后到，到了组件重画）。点了经 on.popPick
// 交回宿主技能名（宿主往输入框里插「/技能名 」）。
import { useUi } from '../useui.js';
import { PopEmpty, PopItem, PopTitle } from './items.js';

export function SkillPop({ store, on }) {
  const skills = useUi(store, 'skills');
  // 说明文字的中文翻译后到时列表要重画：盯着它，值本身在 on.skillDesc 里读
  useUi(store, 'skillZh');
  const list = skills || [];
  return (
    <>
      <PopTitle>技能</PopTitle>
      {list.length ? list.map((s) => (
        <PopItem key={s.name} attrs={{ 'data-skill': s.name }} name={'/' + s.name} subs={on.skillDesc(s, 60)}
          pick={() => on.popPick('skill', s.name)} />
      )) : <PopEmpty>未发现技能（~/.claude/skills 或项目 .claude/skills）</PopEmpty>}
    </>
  );
}
