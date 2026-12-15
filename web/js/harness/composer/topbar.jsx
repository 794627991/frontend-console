// 顶栏：左边的会话标题与项目目录、中间的成员 tab 条、右边的状态词。值取自界面状态仓库（base.js 的 _UI），变了才重画。
// 三块各是一个根（成员 tab 条的数据由 teampanel.js 的 teamPaint 算好交进仓库；槽本身显不显示也归它）。
// data-hg-* 与类名是探针、样式、单测找节点用的，不随画法变。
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

/** 中间：团队里各会话的 tab（负责人在先），末尾是任务管理面板的入口。不是团队的会话整条不画。
 *  点哪个成员切到它的会话（当前这个点了不动）；图标是图标库给的 SVG 串，放在一层里原样放进去（同 foot.jsx）。 */
export function TeamTabs({ store, on }) {
  const tabs = useUi(store, 'teamTabs');
  if (!tabs || !tabs.length) return null;
  return (
    <>
      {tabs.map((x) => (
        <button key={x.sid} className={'hg-mtab' + (x.lead ? ' lead' : '') + (x.on ? ' on' : '')}
          data-hg-mtab={x.sid}
          title={x.lead ? '负责人的会话：' + (x.tip || '') : '团队成员的会话：' + x.label}
          onClick={() => { if (!x.on) on.teamPick(x.sid); }}>
          <span className={'hg-mtab-dot' + (x.dot ? ' ' + x.dot : '')} />
          <span className="hg-mtab-lbl">{x.label}</span>
        </button>
      ))}
      <button className="hg-mtab hg-mtab-panel" data-hg-team-panel
        title="任务管理：成员、共享任务板、后台任务（任务板只读，成员可中断）" onClick={on.teamPanel}>
        <span className="hg-mtab-ico" dangerouslySetInnerHTML={{ __html: ICO16.users }} />
        <span className="hg-mtab-lbl">任务管理</span>
      </button>
    </>
  );
}

/** 右边：会话进程活着、这一会儿没有回合在跑——「就绪」；其余时候空着。 */
export function TopState({ store }) {
  const busy = useUi(store, 'busy');
  const alive = useUi(store, 'alive');
  return <span className="hg-top-state" data-hg-state>{!busy && alive ? '就绪' : ''}</span>;
}
