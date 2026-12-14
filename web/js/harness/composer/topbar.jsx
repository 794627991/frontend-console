// 顶栏：左边的会话标题与项目目录、右边的状态词。值取自界面状态仓库（base.js 的 _UI），变了才重画。
// 中间的成员 tab 条不归这里（teampanel.js 画在原生的槽里），所以左边、右边各是一个根。
// data-hg-* 与类名是探针、样式、单测找节点用的，不随画法变。
import { useUi } from '../useui.js';

/** 左边：当前会话的项目目录与标题。store 是界面状态仓库。 */
export function TopHead({ store }) {
  const title = useUi(store, 'title');
  const cwd = useUi(store, 'hdrCwd');
  return (
    <>
      <span className="hg-cwd lv-btn" data-hg-cwd title="会话项目目录">{cwd}</span>
      <span className="hg-title" data-hg-title>{title}</span>
    </>
  );
}

/** 右边：会话进程活着、这一会儿没有回合在跑——「就绪」；其余时候空着。 */
export function TopState({ store }) {
  const busy = useUi(store, 'busy');
  const alive = useUi(store, 'alive');
  return <span className="hg-top-state" data-hg-state>{!busy && alive ? '就绪' : ''}</span>;
}
