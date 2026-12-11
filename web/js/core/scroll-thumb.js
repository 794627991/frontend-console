// core/scroll-thumb.js —— 自绘滚动条的拇指拖动
//
// 全站的渐隐滚动条（core/util.js）和终端的自绘滚动条（term/terminal-core.js）的拇指都走它：
// 按下时记下起点，拖动把指针的位移按「拇指能走多远 → 内容能滚多远」换算成滚动量。
// 拖动本身交给 core/drag.js 的 dragable——手写「按下挂 move、松手摘」的话，窗口失焦之后
// 等不到松手，Alt+Tab 切走再回来拇指会粘着指针走，要点一下才放开。
//
// 这个模块不在顶层碰 document / window，测试直接按 ES 模块加载。

import { dragable } from './drag.js';

//   host     滚动容器
//   thumb    拇指；track  轨道（量的是它能走多远，两者是不同元素）
//   horizontal  横向条
//   view      取此刻真正在滚的那个元素。终端的滚动区会被重建，所以绑的时候不认宿主、每次
//             按下时现取；取到之后这一次拖动里不再换（起点记在它身上，中途换了会对不上）。
//             不给就用 host；取不到的那次按下不发起拖动
//   onDrag / onEnd   拖动开始 / 结束时调。onEnd 收到结束的原因：'up'（松手）或 'cancel'
//             （窗口失焦、Esc、指针被取消）
//   signal    宿主的销毁信号（core/tabs.js 的 tabSignal(conn)）：作废即解绑
export function bindThumbDrag(host, thumb, track, opts) {
  const o = opts || {};
  const x = !!o.horizontal;
  const view = o.view || (() => host);
  const pos = x ? 'scrollLeft' : 'scrollTop';
  let drag = null;        // 进行中的那一次：从哪儿滚起、拇指能走多远
  return dragable(thumb, {
    axis: x ? 'x' : 'y',
    signal: o.signal,
    // 不留死区：按在拇指上就是拖，位移一像素就滚（拖动器默认抖两像素不算拖，那是给把手兼作
    // 点击面准备的）
    movedPx: 0,
    skip: () => !view(),
    start() {
      const v = view();
      drag = { v, from: v[pos], range: (x ? track.clientWidth : track.clientHeight) -
                                        (x ? thumb.offsetWidth : thumb.offsetHeight) };
      if (o.onDrag) o.onDrag();
    },
    move(e, dx, dy) {
      if (!drag || drag.range <= 0) return;       // 拇指已经顶满轨道：没得滚
      const v = drag.v;
      const full = x ? v.scrollWidth - v.clientWidth : v.scrollHeight - v.clientHeight;
      v[pos] = drag.from + (x ? dx : dy) / drag.range * full;
    },
    end(e, moved, reason) {
      drag = null;
      if (o.onEnd) o.onEnd(reason);
    },
  });
}
