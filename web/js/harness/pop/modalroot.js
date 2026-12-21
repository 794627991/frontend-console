// 模态的壳：遮罩节点由这里建、挂会话页；登记进收口表（modal.js 的 hgModalTrack——关面板时统一关，挂着的 Promise 也要落定，
// 不然闭包攥着整棵节点不放）；里面的内容是 React 画的组件，经 onClose 交回结果——Promise 随之落定、根卸掉、遮罩摘走。
// 点遮罩与 Esc 都是取消（null）。挂在 body 上的浮层用 mountInto：节点由调用方建，内容挂进去。
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { hgModalTrack } from '../modal.js';

/** 开一个模态，返回 Promise，落定值是组件经 onClose 交回来的。
 *  host     遮罩挂在哪里（会话页的根节点）
 *  Content  画内容的组件；除 props 之外再给它一个 onClose
 *  focus    遮罩挂上之后把焦点放进来的选择器（不给就不动焦点）。Esc 的监听挂在遮罩上，焦点在外面时按键到不了它 */
export function openModal(host, Content, props, focus) {
  return new Promise((resolve) => {
    const ov = document.createElement('div');
    ov.className = 'hg-modal-ov';
    let root = null;
    let close = (v) => {
      if (root) { root.unmount(); root = null; }
      ov.remove();
      resolve(v);
    };
    try {
      close = hgModalTrack(ov, close);
    } catch (_) {}
    root = createRoot(ov);
    flushSync(() => root.render(createElement(Content, Object.assign({}, props, { onClose: close }))));
    ov.addEventListener('click', (e) => { if (e.target === ov) close(null); });
    ov.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(null); });
    host.appendChild(ov);
    const el = focus ? ov.querySelector(focus) : null;
    if (el) el.focus();
  });
}

/** 把组件挂进一个现成的节点（挂在 body 上的浮层，比如容量卡），返回卸掉它的函数。 */
export function mountInto(el, Content, props) {
  const root = createRoot(el);
  flushSync(() => root.render(createElement(Content, props)));
  return () => root.unmount();
}
