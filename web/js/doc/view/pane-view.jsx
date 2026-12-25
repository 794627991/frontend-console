// 「打开文件」伪 tab 的 React 渲染层：选择文件大按钮、支持类型提示、拖放区、本次打开列表、说明条。
// 控制器在 harness-pane.js（拖放 / 选文件 / 打开 / 最近列表 / 说明条闪烁）；这里只按仓库快照画，
// 事件交回控制器。
// **拖放不能用 React 合成事件**：壳内的文件拖放按口径要在 dragover 上 preventDefault、drop 上
// preventDefault + stopPropagation（本面板接了，别再让全局分发处理一次）。全局拖放分发挂在
// window 的捕获阶段（先于 React 根容器上的合成监听跑），合成事件的 stopPropagation 发生在
// 目标阶段之后、拦不住它——一次投放会被处理两遍：这里打开文档，全局再把它当附件 / 日志。
// 所以这几个原生监听由控制器直接挂在面板容器（.hg-docopen-msgs，React 不接管它的子节点结构）上。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../../core/icons.js';
import { docOpenApi } from './pane-state.js';

docOpenApi.flush = (fn) => flushSync(fn);

// 图标对象按字符串缓存成模块常量：React 按引用比较 dangerouslySetInnerHTML，每次新建对象
// 会在重渲染时重写 innerHTML
const _icoObj = new Map();
function icoObj(h) {
  let o = _icoObj.get(h);
  if (!o) { o = { __html: h }; _icoObj.set(h, o); }
  return o;
}
function Ico({ h }) {
  return <span style={{ display: 'contents' }} dangerouslySetInnerHTML={icoObj(h)} />;
}

export function DocOpenPane({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return (
    <div className="hg-docopen-pane">
      <div className="dv-open-hero">
        <button className="dv-open-pick" data-dv-pick="" onClick={() => ctl.pick()}>
          <span className="dv-open-ico"><Ico h={ICO16.folderOpen} /></span>
          <span className="dv-open-pick-t">选择文件…</span>
        </button>
        <div className="dv-open-hint">支持 Word、PDF、Excel、PowerPoint、Markdown、文本（txt / json）与常见图片；也可以把文件直接拖到这里</div>
      </div>
      <div className={'dv-open-drop' + (st.hot ? ' hot' : '')} data-dv-drop="">
        <div className="dv-open-drop-ico"><Ico h={ICO16.file} /></div>
        <div className="dv-open-drop-t">拖放文件到此处</div>
      </div>
      <div className="dv-open-sec" data-dv-recent-sec="" hidden={!st.recents.length}>
        <div className="dv-open-sec-head">本次打开</div>
        <div className="dv-open-recent" data-dv-recent="">
          {(st.recents || []).map((r) => (
            <div className="dv-open-row" key={r.path} data-dv-path={encodeURIComponent(r.path)} title={r.path}
                 onClick={() => ctl.openRecent(r.path)}>
              <span className="dv-open-row-ico"><Ico h={ICO16.file} /></span>
              <span className="dv-open-row-n">{r.name}</span>
              <span className="dv-open-row-k">{r.kind}</span>
            </div>
          ))}
        </div>
      </div>
      <div className={'dv-open-note' + (st.noteWarn ? ' warn' : '')}>{st.note}</div>
    </div>
  );
}

export function mountDocOpenPane(host, store, ctl) {
  const root = createRoot(host);
  try {
    docOpenApi.flush(() => root.render(<DocOpenPane store={store} ctl={ctl} />));
  } catch (e) {
    // 渲染期同步抛错：卸掉刚建的根再往上抛，不留无主 fiber
    try { root.unmount(); } catch (_) {}
    throw e;
  }
  return { root, unmount() { try { docOpenApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } } };
}

docOpenApi.mount = mountDocOpenPane;
