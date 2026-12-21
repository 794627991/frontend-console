// 「项目目录」弹层：最近用过的目录（当前的排第一），末尾一项「浏览其他目录…」。点了经 on.popPick 交回宿主（目录路径，
// 浏览那一项是 __browse__）。
import { useUi } from '../useui.js';
import { PopEmpty, PopItem, PopTitle } from './items.js';

export const BROWSE = '__browse__';

export function ProjPop({ store, on }) {
  const cwd = useUi(store, 'cwd');
  const dirs = useUi(store, 'cwdHist') || [];
  return (
    <>
      <PopTitle>项目目录（新会话打开在此）</PopTitle>
      {dirs.length ? dirs.map((d) => (
        <PopItem key={d} attrs={{ 'data-dir': d }} on={d === cwd} name={String(d).split(/[\\/]/).pop() || d} subs={d}
          pick={() => on.popPick('proj', d)} />
      )) : <PopEmpty>还没有选择过项目目录</PopEmpty>}
      <PopItem attrs={{ 'data-dir': BROWSE }} name="浏览其他目录…" pick={() => on.popPick('proj', BROWSE)} />
    </>
  );
}
