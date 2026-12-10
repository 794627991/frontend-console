// core/splitter.js —— 面板分隔条
//
// 查找分栏的分隔条（编辑器、日志查看器、终端）是同一种东西：纵向拖，改旁边面板的高度，
// 往上拖面板变高，钳在 60px 到「宿主高 − 100px」之间。这里只管这一种几何；别的分隔条
// （横向的、带折叠预判的、按百分比记的）直接用 core/drag.js 的 dragable 写自己的几何。
import { dragable } from './drag.js';

const MIN_H = 60;          // 再矮连输入框都放不下
const BOTTOM_GAP = 100;    // 给下面的正文留的

/** 拖 handle 改 pane 的高度，宿主是 host。
 *  opts.onMove  每次写下高度之后调（有的面板还要顺手改别的元素）
 *  opts.onEnd   拖过之后的收尾调（按住没动就松手的不算）：重排、量尺寸之类
 *  opts.signal  宿主的销毁信号（core/tabs.js 的 tabSignal）
 *  返回解绑函数。 */
export function vSplitter(handle, pane, host, opts) {
  const o = opts || {};
  let startH = 0;
  return dragable(handle, {
    axis: 'y',
    cursor: 'row-resize',
    signal: o.signal,
    start: () => { startH = pane.offsetHeight; },
    move: (e, dx, dy) => {
      pane.style.height = Math.max(MIN_H, Math.min(startH - dy, host.clientHeight - BOTTOM_GAP)) + 'px';
      if (o.onMove) o.onMove();
    },
    end: (e, moved) => { if (moved && o.onEnd) o.onEnd(); },
  });
}
