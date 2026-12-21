// 技能仓库面板的根：顶栏 + 面板体（首页 / 详情按视图二选一）+ 离线包模态。
// skills.js 在 skRepoOpen 里把 .sk-repo 外壳挂上页面后 createRoot 到这个组件；仓库一变各块自己重画。
// 离线包模态按包的 token 当 key：每导入一个包各是一轮，换一个包时重挂，默认勾选按新包的清单算。
import { useUi } from '../useui.js';
import { SkTop } from './top.js';
import { SkHome } from './home.js';
import { SkDetail } from './detail.js';
import { SkPackModal } from './pack.js';

export function SkRepo({ store, on }) {
  const view = useUi(store, 'view');
  const pack = useUi(store, 'pack');
  return (
    <>
      <SkTop store={store} on={on}></SkTop>
      <div className="sk-body" id="skBody">
        {view === 'detail' ? <SkDetail store={store} on={on}></SkDetail> : <SkHome store={store} on={on}></SkHome>}
      </div>
      {pack ? <SkPackModal key={pack.token} store={store} on={on}></SkPackModal> : null}
    </>
  );
}
