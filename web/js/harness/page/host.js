// 会话页骨架（page/frame.jsx 的 PageFrame）的挂载与卸下：一个根画整棵 .hg。main.js 建好 wrap 之后调 pageMount；
// 关面板时 shell.js 的 _harnessClose 调 pageClose 卸根。
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { _UI } from '../base.js';
import { PageFrame } from './frame.js';

let _root = null;

/** 把整页骨架挂进 wrap。初次挂载同步做（flushSync）：交给调度器的话，骨架与会话流的初次挂载同优先级、又排在它前面，
 *  首屏那一拍撞上长任务时骨架要一个个让出才画出来，会话流的订阅（提交之后才建立）就被推到补页回包之后——
 *  页面先空着、时间线一出来已经是「首屏 + 一页」。 */
export function pageMount(wrap, on) {
  pageClose();
  _root = createRoot(wrap);
  flushSync(() => _root.render(createElement(PageFrame, { store: _UI, on })));
}

/** 卸根（整棵树一次卸完）。 */
export function pageClose() {
  if (!_root) return;
  const r = _root;
  _root = null;
  r.unmount();
}
