// 「权限」弹层：两档各一项，当前档的名字染强调色。点了哪一档经 on.popPick 交回宿主（新会话参数，怎么生效归宿主）。
import { PERMS, PERM_SUB } from '../composer/model.js';
import { useUi } from '../useui.js';
import { PopItem, PopTitle } from './items.js';

export function PermPop({ store, on }) {
  const perm = useUi(store, 'perm');
  return (
    <>
      <PopTitle>权限（对新会话生效）</PopTitle>
      {Object.keys(PERMS).map((k) => (
        <PopItem key={k} attrs={{ 'data-perm': k }} on={k === perm} name={PERMS[k]} subs={PERM_SUB[k]}
          pick={() => on.popPick('perm', k)} />
      ))}
    </>
  );
}
