// 「思考等级」弹层：默认一档加四个等级，当前档的名字染强调色。点了哪一档经 on.popPick 交回宿主（值是等级名，默认档是空串）。
import { THINKS, THINK_TOK } from '../composer/model.js';
import { useUi } from '../useui.js';
import { PopItem, PopTitle } from './items.js';

export function ThinkPop({ store, on }) {
  const thinkLv = useUi(store, 'thinkLv');
  return (
    <>
      <PopTitle>思考等级（对新会话生效）</PopTitle>
      <PopItem attrs={{ 'data-think': '' }} on={!thinkLv} name="默认" subs="CLI 自主决定"
        pick={() => on.popPick('think', '')} />
      {Object.keys(THINKS).map((k) => (
        <PopItem key={k} attrs={{ 'data-think': k }} on={k === thinkLv} name={THINKS[k]} subs={THINK_TOK[k] + ' tokens'}
          pick={() => on.popPick('think', k)} />
      ))}
    </>
  );
}
