// 「思考等级」弹层：默认一档加当前模型真有的档位（弱到强），当前档的名字染强调色。点了哪一档经 on.popPick
// 交回宿主（值是档位的原名，默认档是空串）。在已经建起来的会话上切是当场生效的（下一条消息就按新档位走）；
// 会话还没建时是建会话的参数。
// 各家模型的档位不一样（有的只有关 / 开，有的最高一档叫 xhigh），照后端模型表里给的画：弹层只画这个模型
// 真有的档位，用户点的是哪一档，发出去的就是哪一档（composer/model.js 的 thinkView）。
// 「默认」是方案的默认档位，方案没设就是这个模型的最高档。
import { thinkView } from '../composer/model.js';
import { useUi } from '../useui.js';
import { PopItem, PopTitle } from './items.js';

export function ThinkPop({ store, on }) {
  const thinkLv = useUi(store, 'thinkLv');
  const model = useUi(store, 'model');
  const models = useUi(store, 'models');
  return (
    <>
      <PopTitle>思考等级（当场生效）</PopTitle>
      <PopItem attrs={{ 'data-think': '' }} on={!thinkLv} name="默认" subs="方案的默认档位，没设就是这个模型的最高档"
        pick={() => on.popPick('think', '')} />
      {thinkView(model, models).map((o) => (
        <PopItem key={o.value} attrs={{ 'data-think': o.value }} on={o.value === thinkLv} name={o.label} subs={o.sub}
          pick={() => on.popPick('think', o.value)} />
      ))}
    </>
  );
}
