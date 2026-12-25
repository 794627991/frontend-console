// 终端助手「命令」面板（#cmdLibrary / #cmdRecent）的 React 渲染层。
// 容器是 index.html 的静态节点，这里只接管容器内部；数据由 cmd-lib.js 写 cmdStore。
// 条目点击/拖拽经容器上的事件委托与 ctl 回调分派到控制器。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO } from '../core/icons.js';
import { cmdStore } from './term-assist-state.js';

// 图标对象按字符串缓存成模块常量：React 按引用比较 dangerouslySetInnerHTML
const _icoObjMap = new Map();
function _icoObj(h) { let o = _icoObjMap.get(h); if (!o) { o = { __html: h }; _icoObjMap.set(h, o); } return o; }

export const cmdLibApi = {
  run: null,        // (i) => void
  remove: null,     // (i) => void
  edit: null,       // (i) => void
  resend: null,     // (cmd) => void
  dragStart: null,  // (i) => void
  dragEnd: null,    // () => void
  drop: null,       // (dragFrom, toIdx, before) => void
  flush: (fn) => flushSync(fn),
};

export function CmdLibrary() {
  const st = useSyncExternalStore(cmdStore.subscribe, cmdStore.get, cmdStore.get);
  const lib = st.lib;
  if (!lib || !lib.length) {
    return <div className="cmd-empty">点击上方添加常用命令（支持备注名）</div>;
  }
  return lib.map((c, i) => {
    const showName = c.name && c.name.trim();
    const title = (showName ? `【${c.name}】\n` : '') + c.cmd;
    const dropCls = i === st.dropIdx ? (st.dropAfter ? ' drop-after' : ' drop-before') : '';
    return (
      <div key={i} className={'cmd-item' + (i === st.dragFrom ? ' dragging' : '') + dropCls} title={title} draggable data-i={i}>
        <span className="text cmd-edit-trigger" data-i={i} title="点击编辑" style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.3, minWidth: 0, flex: 1, cursor: 'pointer' }}
              onClick={() => cmdLibApi.edit && cmdLibApi.edit(i)}>
          {showName ? <><span className="name">{c.name}</span><span className="cmd-sub">{c.cmd}</span></>
            : <><span className="cmd-no-name">＋ 备注</span><span className="cmd-sub">{c.cmd}</span></>}
        </span>
        <button className="run" data-i={i} onClick={() => cmdLibApi.run && cmdLibApi.run(i)}>发送</button>
        <button className="edit" data-i={i} title="编辑" onClick={() => cmdLibApi.edit && cmdLibApi.edit(i)}
                dangerouslySetInnerHTML={_icoObj(ICO.pencil)} />
        <button className="del" data-i={i} title="删除" onClick={() => cmdLibApi.remove && cmdLibApi.remove(i)}>✕</button>
      </div>
    );
  });
}

export function CmdRecent() {
  const st = useSyncExternalStore(cmdStore.subscribe, cmdStore.get, cmdStore.get);
  if (st.recent === false) {
    return <div className="cmd-empty">无活动连接</div>;
  }
  if (st.recent === null) return null;
  if (!st.recent.length) return <div className="cmd-empty">暂无历史</div>;
  return st.recent.map((c, i) => (
    <div key={i} className="cmd-item">
      <span className="text" title={c}>{c}</span>
      <button className="run" data-cmd={c} onClick={() => cmdLibApi.resend && cmdLibApi.resend(c)}>重发</button>
    </div>
  ));
}

export function mountCmdLib() {
  const libEl = document.getElementById('cmdLibrary');
  const recEl = document.getElementById('cmdRecent');
  if (!libEl && !recEl) return null;
  const roots = [];
  if (libEl) {
    const r = createRoot(libEl);
    cmdLibApi.flush(() => r.render(<CmdLibrary />));
    roots.push(r);
  }
  if (recEl) {
    const r = createRoot(recEl);
    cmdLibApi.flush(() => r.render(<CmdRecent />));
    roots.push(r);
  }
  return { roots, unmount() { for (const r of roots) { try { cmdLibApi.flush(() => r.unmount()); } catch (_) { try { r.unmount(); } catch (_) {} } } } };
}

// 容器在 index.html 里（页面期就有）：模块求值时挂根；没有 document（node 单测）不挂
if (typeof document !== 'undefined') {
  try { mountCmdLib(); } catch (e) { console.error('[term] 面板挂载失败', e); }
}
