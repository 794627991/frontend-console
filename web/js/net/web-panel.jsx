// 内置网页面板（React 渲染层）：工具栏（后退 / 前进 / 重载 / 地址栏 / 收藏 / 密码 / 下载 /
// 阅读 / 发给 Claude）与 .web-body 骨架（webview 宿主区、阅读正文区、错误提示层）。
// 控制器与状态在 web-panel-ctl.js，纯逻辑在 web-pure.js。webview 元素、阅读正文、地址栏的值
// 由控制器命令式写入——它们不能被 React 重渲染接管（webview 的 display/src 有 Electron 实测约束，
// 地址栏非焦点时控制器才写值，阅读正文是已转义 HTML）。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import {
  webApi, _webAct, __webUiIsOwner, __fcDiag,
  __webTabUrl, __webTabHist, __webTabTitle, __webTabLoad, __webTabShot, __webTabNew, __newWindow,
  __webTabDead,
} from './web-panel-ctl.js';

const DL_ICON = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 2.5v7.5"/><path d="M4.8 7l3.2 3.2L11.2 7"/><path d="M2.5 11v1.5a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1V11"/></svg>';
const ERR_ICON = '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 2.5l6 10.5H2z"/><path d="M8 6.5v3.2M8 11.4v.1"/></svg>';

/** 网页 tab 的面板主体：只按商店快照画按钮状态，事件交回控制器。 */
export function WebPane({ conn }) {
  const store = conn._webStore;
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const act = (a) => _webAct(a, conn.wrap);
  const starStyle = st.starred ? { color: 'var(--accent)' } : undefined;
  return (
    <div className="web-pane">
      <div className="web-bar">
        <button className="btn ghost icon-btn" data-web="back" title="后退（基于本面板导航记录）"
                disabled={st.canBack === false} onClick={() => act('back')}>◀</button>
        <button className="btn ghost icon-btn" data-web="fwd" title="前进"
                disabled={st.canFwd === false} onClick={() => act('fwd')}>▶</button>
        <button className="btn ghost icon-btn" data-web="reload" title="重载"
                onClick={() => act('reload')}>⟳</button>
        <input className="web-url" data-web-input spellCheck={false} autoComplete="off"
               placeholder="输入网址，回车打开" />
        <button className="btn ghost icon-btn" data-web="star"
                title={st.starred ? '取消收藏当前页' : '收藏当前页'}
                disabled={!!st.starBusy} style={starStyle} onClick={() => act('star')}
                dangerouslySetInnerHTML={{ __html: ICO16.star }} />
        <button className="btn ghost icon-btn" data-web="pw"
                title="密码管理：查看 / 显示 / 删除已保存的站点密码"
                onClick={() => act('pw')}
                dangerouslySetInnerHTML={{ __html: ICO16.key }} />
        <button className="btn ghost icon-btn" data-web="dl" title="下载（进度 / 打开 / 取消）"
                aria-label="下载" style={{ position: 'relative' }} onClick={() => act('dl')}>
          <span dangerouslySetInnerHTML={{ __html: DL_ICON }} />
          <span className="dl-badge" style={{ display: 'none' }}></span>
        </button>
        <button className="btn ghost" data-web="read"
                title="阅读模式：文本视图（零脚本执行、可选可搜；拒嵌站点也能读）"
                onClick={() => act('read')}
                dangerouslySetInnerHTML={{ __html: ICO16.book + ' 阅读' }} />
        <button className="btn ghost" data-web="claude" title="取本页正文填入 Claude 输入框"
                disabled={!!st.claudeBusy} onClick={() => act('claude')}>
          {st.claudeBusy ? '取页中…' : '发给 Claude'}
        </button>
      </div>
      <div className="web-body" data-web-body>
        <div className="web-frame web-host"></div>
        <div className="web-reader" data-web-reader style={{ display: 'none' }}></div>
        <div className="web-err" data-web-err style={{ display: 'none' }}>
          <div className="web-err-title"><span dangerouslySetInnerHTML={{ __html: ERR_ICON }} /> 页面加载异常</div>
          <div className="web-err-msg">可能是网络不可达（受限网络？）或页面加载失败。</div>
          <div className="web-err-acts">
            <button className="btn" data-web-err="read"
                    dangerouslySetInnerHTML={{ __html: ICO16.book + ' 用阅读模式打开' }} />
            <button className="btn ghost" data-web-err="dismiss">继续等待</button>
          </div>
        </div>
      </div>
    </div>
  );
}

/** 把面板挂到 wrap 上（同步提交：建 tab 后立刻要查 DOM、绑事件）。返回 React 根。 */
export function mountWebPane(conn) {
  const root = createRoot(conn.wrap);
  flushSync(() => root.render(<WebPane conn={conn} />));
  return root;
}
webApi.mountPane = mountWebPane;

export {
  __webTabUrl, __webTabHist, __webTabTitle, __webTabLoad, __webTabShot, __webTabNew,
  __newWindow, __webTabDead, __webUiIsOwner, __fcDiag,
};
