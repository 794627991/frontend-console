// 「模型」弹层：按方案分组（多方案并存），每组一个组头加这一家的模型；后端没给分组时平铺。当前在用的那一行染强调色——
// 同名模型好几家都有，只有会话用的那一家的那一行算（判法在 composer/model.js 的 modelMenuView）。点了经 on.popPick 交回
// 宿主：模型名和它属于哪个方案。
import { Fragment } from 'react';
import { modelMenuView } from '../composer/model.js';
import { useUi } from '../useui.js';
import { PopEmpty, PopGroup, PopItem, PopTitle } from './items.js';

export function ModelPop({ store, on }) {
  const models = useUi(store, 'models');
  const model = useUi(store, 'model');
  const vendor = useUi(store, 'vendor');
  const view = modelMenuView(models, model, vendor);
  return (
    <>
      <PopTitle>模型（会话内切换即时生效，上下文保留）</PopTitle>
      {view.groups.length ? view.groups.map((g, i) => (
        <Fragment key={i}>
          {view.multi ? <PopGroup name={g.name} tag={g.active ? '默认方案' : ''} /> : null}
          {g.models.map((m) => (
            <PopItem key={m.id} attrs={{ 'data-model': m.id, 'data-conn': g.name }} on={m.on} name={m.id}
              badge={m.vision ? '视觉' : ''}
              subs={[m.win ? m.win + ' 窗口' : '', m.def ? '默认' : '']}
              pick={() => on.popPick('model', m.id, g.name)} />
          ))}
        </Fragment>
      )) : <PopEmpty>读取 settings.json 模型映射失败</PopEmpty>}
    </>
  );
}
