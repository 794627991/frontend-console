// 二进制对比（hex diff）的 React 壳：工具条（上一处 / 下一处 / 只看差异 / 文本对比 / 信息栏）与
// A/B 双栏骨架（侧签 + 滚动区 + 画布容器，命令式行渲染由 hex-diff.js 往画布里写）。
// 按钮点击由控制器在 .term-area 上按 data-hxd-action 委托（壳不挂 onClick）。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { hxdShellApi } from './hex-diff-state.js';

hxdShellApi.flush = (fn) => flushSync(fn);
const _icoObj = new Map();
function icoObj(h) { let o = _icoObj.get(h); if (!o) { o = { __html: h }; _icoObj.set(h, o); } return o; }

export function HxdShell({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return (
    <div className="editor">
      <div className="log-viewer-toolbar">
        <button className="lv-btn" data-hxd-action="nav-prev" title="上一处差异">▲ 上一处</button>
        <button className="lv-btn" data-hxd-action="nav-next" title="下一处差异">▼ 下一处</button>
        <button className={'lv-btn' + (st.onlyDiff ? ' active' : '')} data-hxd-action="only-diff" title="只看差异行（其余行隐藏，行号保留真实偏移）">≡ 只看差异</button>
        <button className="lv-btn" data-hxd-action="totext" title="切换为文本对比（Monaco 双栏 diff，当前两文件不变）"><span dangerouslySetInnerHTML={icoObj(ICO16.compare)} /> 文本对比</button>
        <span className={'lv-info' + (st.same ? ' diff-same' : '')} data-hxd-info="">{st.info}</span>
      </div>
      <div className="hxd-main">
        <div className="hxd-side" data-hxd-side="a">
          <div className="hxd-side-tag">A · {ctl.aName} · {ctl.aSize} B</div>
          <div className="hx-scroll hxd-scroll" data-hxd-scroll-a="" tabIndex={0}>
            <div className="hx-scroll-inner"><div className="hx-canvas" data-hxd-canvas-a=""></div></div>
          </div>
        </div>
        <div className="hxd-gap"></div>
        <div className="hxd-side" data-hxd-side="b">
          <div className="hxd-side-tag">B · {ctl.bName} · {ctl.bSize} B</div>
          <div className="hx-scroll hxd-scroll" data-hxd-scroll-b="" tabIndex={0}>
            <div className="hx-scroll-inner"><div className="hx-canvas" data-hxd-canvas-b=""></div></div>
          </div>
        </div>
      </div>
    </div>
  );
}

export function mountHxdShell(host, store, ctl) {
  const root = createRoot(host);
  try {
    hxdShellApi.flush(() => root.render(<HxdShell store={store} ctl={ctl} />));
  } catch (e) {
    try { root.unmount(); } catch (_) {}
    throw e;
  }
  return { root, unmount() { try { hxdShellApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } } };
}

hxdShellApi.mount = mountHxdShell;
