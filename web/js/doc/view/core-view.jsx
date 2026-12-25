// 文档面板壳的 React 渲染层（.dv-root）：顶栏（文件名点击复制路径 / 位置 / 查找条 / 在
// 主界面打开）、说明条、内容区容器与缩放百分比浮层。
// 内容区（.dv-body）由各渲染器命令式往里写自绘 DOM（markdown-it / docx-preview / pdf.js /
// pptx-renderer / xlsx-engine 等），这里只把容器交给控制器；控制器在 core.js。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { docShellApi } from './core-state.js';

docShellApi.flush = (fn) => flushSync(fn);

export function DocShell({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return (
    <div className="dv-root">
      <div className="dv-bar">
        <span className="dv-name" title={st.path} onClick={() => ctl.copyPath()}>
          {st.nameFlash || st.title}
        </span>
        <span className="dv-pos">{st.pos}</span>
        <span className="dv-spacer"></span>
        <span className="dv-find-wrap" hidden={!st.findOpen}>
          <input className="dv-find" type="search" placeholder="查找" spellCheck={false}
                 onInput={(e) => ctl.findInput(e.target.value)}
                 onKeyDown={(e) => {
                   if (e.key === 'Enter') { e.preventDefault(); ctl.findStep(e.target.value, e.shiftKey ? -1 : 1); }
                   else if (e.key === 'Escape') ctl.findEsc();
                 }} />
          <span className="dv-find-n">{st.findN}</span>
          <button className="btn ghost dv-find-prev" title="上一个（Shift+Enter）"
                  onClick={() => ctl.findPrev()}>上</button>
          <button className="btn ghost dv-find-next" title="下一个（Enter）"
                  onClick={() => ctl.findNext()}>下</button>
        </span>
        <button className="btn ghost dv-find-btn" title="面板内查找" onClick={() => ctl.toggleFind()}>查找</button>
        <button className="btn ghost dv-open-tab" title="在主界面标签页打开（唯一的编辑入口在那里）"
                onClick={() => ctl.openMain()}>在主界面打开</button>
      </div>
      <div className="dv-note" hidden={!st.note}>
        <span className="dv-note-t">{st.note ? st.note.text : ''}</span>
        <span className="dv-note-x" title="关闭说明" onClick={() => ctl.closeNote()}>✕</span>
      </div>
      <div className="dv-body"></div>
      <div className={'dv-zoom-toast' + (st.zoomOn ? ' on' : '')}>{st.zoomPct + '%'}</div>
    </div>
  );
}

/** 挂载面板壳：同步渲染完立刻可查 .dv-root 与 .dv-body。 */
export function mountDocShell(host, store, ctl) {
  const root = createRoot(host);
  docShellApi.flush(() => root.render(<DocShell store={store} ctl={ctl} />));
  return {
    root,
    el: host.querySelector('.dv-root'),
    unmount() { try { docShellApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } },
  };
}

docShellApi.mountShell = mountDocShell;
