// 顶栏：左边的会话标题与项目目录、右边的「任务管理」入口与状态词。值取自界面状态仓库（base.js 的 _UI），变了才重画。
// 三块各是一个根。data-hg-* 与类名是探针、样式、单测找节点用的，不随画法变。
import { ICO16 } from '../../core/icons.js';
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

/** 任务管理的入口：打开右分屏的任务管理面板（子智能体、待办任务、后台任务；开着的时候切回它）。
 *  图标是图标库给的 SVG 串，放在一层里原样放进去（同 foot.jsx）。 */
export function TaskPanelBtn({ on }) {
  return (
    <button type="button" className="hg-taskentry" data-hg-team-panel
      title="任务管理：子智能体、待办任务、后台任务" onClick={on.teamPanel}>
      <span className="hg-taskentry-ico" dangerouslySetInnerHTML={{ __html: ICO16.users }} />
      <span className="hg-taskentry-lbl">任务管理</span>
    </button>
  );
}

/** 右边：会话进程活着、这会儿没有回合在跑——「就绪」；其余时候空着。 */
export function TopState({ store }) {
  const busy = useUi(store, 'busy');
  const alive = useUi(store, 'alive');
  return <span className="hg-top-state" data-hg-state>{!busy && alive ? '就绪' : ''}</span>;
}
