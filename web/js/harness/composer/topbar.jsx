// 顶栏：左边的会话标题与项目目录（焦点在子代理详情时是「主会话 › 子代理 ▾」面包屑）、右边的「任务管理」
// 入口与状态词。值取自界面状态仓库（base.js 的 _UI），变了才重画。三块各是一个根。data-hg-* 与类名是
// 探针、样式、单测找节点用的，不随画法变。子代理的类型显示名由宿主算好放进 focusSub（这里保持轻依赖，
// 不 import 档案模块——那会拖垮纯 Node 环境的加载）；面包屑的切换入口经 focusbus.js 的转发调 v4main
//（直连 v4main 会进文件级环，见 focusbus.js）。
import { useState } from 'react';
import { ICO16 } from '../../core/icons.js';
import { useUi } from '../useui.js';
import { focusList, focusMain, focusOpen } from '../focusbus.js';

/** 左边：当前会话的项目目录与标题。焦点在子代理详情上时（用户拍板「面包屑「主会话 › 子代理 ▾」同级切换」）
 *  换成面包屑：点「主会话」回去、点 ▾ 列出这个会话的子代理同级切换（focusList 给候选）。 */
export function TopHead({ store }) {
  const title = useUi(store, 'title');
  const cwd = useUi(store, 'hdrCwd');
  const focus = useUi(store, 'focusSub');
  const [menu, setMenu] = useState(false);
  const labelOf = (a) => (a && (a.label || a.type)) || '子代理';
  if (!focus) {
    return (
      <>
        <span className="hg-cwd lv-btn" data-hg-cwd title="会话项目目录">{cwd}</span>
        <span className="hg-title" data-hg-title>{title}</span>
      </>
    );
  }
  const list = () => { try { return focusList() || []; } catch (_) { return []; } };
  const one = (label) => String(label || '').slice(0, 18);
  const items = menu ? list() : [];     // 只取一次（focusList 每次排一遍新数组）
  return (
    <>
      <button type="button" className="hg-crumb-main" data-hg-crumb-main title="回到主会话" onClick={() => { setMenu(false); focusMain(); }}>主会话</button>
      <span className="hg-crumb-sep" aria-hidden="true">›</span>
      <span className="hg-crumb-sub" data-hg-crumb-sub title={focus.desc || focus.key}>
        {labelOf(focus)}{focus.desc ? ' · ' + one(focus.desc) : ''}
      </span>
      <span className="hg-crumb-wrap" onMouseLeave={() => setMenu(false)}>
        <button type="button" className="hg-crumb-drop" data-hg-crumb-drop aria-expanded={menu ? 'true' : 'false'}
          title="切到这个会话的另一个子代理" onClick={() => setMenu(!menu)}>▾</button>
        {menu ? (
          <div className="hg-crumb-menu" data-hg-crumb-menu>
            {items.length
              ? items.map((a) => (
                <button type="button" key={a.key} className={'hg-crumb-item' + (a.key === focus.key ? ' cur' : '')}
                  data-hg-crumb-item={a.key}
                  onClick={() => { setMenu(false); focusOpen(a.key, { type: a.type, desc: a.desc, tid: a.tid }); }}>
                  <span className="hg-crumb-lbl">{labelOf(a)}{a.desc ? ' · ' + one(a.desc) : ''}</span>
                  <span className={'hg-crumb-st' + (a.done ? ' done' : ' run')}>{a.done ? '已结束' : '运行中'}</span>
                </button>
              ))
              : <div className="hg-crumb-empty">这个会话还没有可看的子代理</div>}
          </div>
        ) : null}
      </span>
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
