// core/drag.js —— 指针拖动的唯一写法
//
// 分隔条、浮动面板这类「按住 → 拖 → 松手」的交互一律走 dragable，不手写「按下置标志、
// document 上常驻 move / up」：那样每处各写各的，漏掉失焦兜底就是 Alt+Tab 后光标与文字
// 选择被锁死，漏掉合帧就是拖一下重排几十次。它管的事：
//   · 只认主键；监听只在拖动期间存在，结束即摘
//   · 松手、窗口失焦、Esc、指针被取消、指针捕获丢失都算结束，且只收尾一次
//   · 指针捕获在把手上：鼠标划进网页视图（它里面的鼠标事件不冒泡）或移出窗口后照样
//     收得到 move 与 up；捕获不了（旧环境 / 指针已经抬起）也照样能拖
//   · 几个 move 合成一帧只调一次 move；松手时最后一下还没轮到那一帧就补上
//   · 拖动期间 body 不选中文字；给了 cursor 就把 body 的光标换成它，结束还原
//   · 默认动作拦在 mousedown 上、不拦 pointerdown：那里 preventDefault 会把后面的
//     mousedown 一起吞掉，别的模块挂在 mousedown 上的拖动保护就收不到了（AI 浏览器
//     面板让网页舞台不吃鼠标，harness/ai-browser.js）
//
// 调用方约定：
//   dragable(handle, { axis, cursor, event, signal, skip, start, move, end }) → unbind
//     axis    'x' | 'y' | 'xy'（默认）：只有这个方向的位移算「拖动了」，别的方向的抖动不算
//     cursor  拖动期间 body 的光标（'row-resize' / 'col-resize' …）；不给就不改
//     event   开始、结束各在 document 上发一条这个名字的事件（detail.on）。开始的在
//             start 之后、结束的在 end 之后——收到「结束」时最终位置已经落下、收尾已经做完
//     signal  宿主的销毁信号：作废即解绑（标签页用 core/tabs.js 的 tabSignal(conn)）；
//             拖到一半作废也算一次取消
//     skip(e) 返回 true 的那次按下不发起拖动（按在把手里的按钮上）
//     capture false 时不做指针捕获（默认做）。把手里面还有可点的东西时必须关掉：捕获之后
//            pointerup 与 click 的目标都变成把手本身（隔离的 Electron 里实测），委托在
//            祖先上的点击按 e.target 就找不到里面被点的那一个了。代价是鼠标移出窗口后
//            收不到 move 与 up，靠失焦兜底收场
//     movedPx 位移超过多少像素算「拖动了」（默认 2）；把手兼作点击面、要挪够一段才算拖的调大
//     start(e)               按下时；这里抛错就当没按
//     move(e, dx, dy)        按帧合并后调；dx / dy 是相对按下点的位移
//     end(e, moved, reason)  松手 / 失焦 / Esc / 捕获丢失；moved = 位移超过死区，
//                            reason = 'up'（松手）或 'cancel'（其余）。e 是触发结束的
//                            那个事件，类型不定
//
// 这个模块只在函数里取全局的 document / window：测试可以用 data: 地址把它当真正的
// ES 模块加载、把假的宿主放在全局上直接调用，不用剪源码。

const MOVED_PX = 2;      // 死区：手按下去总会抖一两像素，不算拖

export function dragable(handle, opts) {
  const o = opts || {};
  const axis = o.axis || 'xy';
  const movedPx = o.movedPx == null ? MOVED_PX : o.movedPx;
  let cur = null;        // 进行中的那一次拖动；同一把把手同时只有一次

  function flush(st) {
    if (o.move) o.move(st.last, st.dx, st.dy);
  }

  function onMove(e) {
    const st = cur;
    if (!st) return;
    st.last = e;
    st.dx = e.clientX - st.x;
    st.dy = e.clientY - st.y;
    if (!st.moved) {
      const off = axis === 'y' ? Math.abs(st.dy)
        : axis === 'x' ? Math.abs(st.dx)
        : Math.max(Math.abs(st.dx), Math.abs(st.dy));
      // 写成「不大于死区就不算」：位移不是数值（拿不到坐标）时也不算拖，宁可不拖
      if (!(off > movedPx)) return;
      st.moved = true;
    }
    if (!st.frame) st.frame = requestAnimationFrame(() => { st.frame = 0; flush(st); });
  }

  function finish(e, reason) {
    const st = cur;
    if (!st) return;                     // 只收尾一次：松手之后浏览器自己放开捕获，还会再来一次
    cur = null;
    // 最后一下还没轮到那一帧：补上。那一帧已经跑过了就不再调——move 一帧只该调一次
    //（排着才补；无条件补的话同一下会连着调两回，数次数的调用方就多出一拍）
    if (st.frame) {
      cancelAnimationFrame(st.frame);
      st.frame = 0;
      if (st.moved) { try { flush(st); } catch (_) {} }
    }
    document.removeEventListener('pointermove', onMove);
    document.removeEventListener('pointerup', onUp);
    document.removeEventListener('pointercancel', onCancel);
    document.removeEventListener('keydown', onKey);
    handle.removeEventListener('lostpointercapture', onCancel);   // 没挂过时是空操作
    window.removeEventListener('blur', onCancel);
    const body = document.body.style;
    body.userSelect = st.prevSel;
    if (st.prevCursor !== null) body.cursor = st.prevCursor;
    if (o.end) o.end(e, st.moved, reason);
    if (o.event) document.dispatchEvent(new CustomEvent(o.event, { detail: { on: false } }));
  }

  function onUp(e) { finish(e, 'up'); }
  function onCancel(e) { finish(e, 'cancel'); }
  function onKey(e) { if (e.key === 'Escape') finish(e, 'cancel'); }

  function onMousedown(e) {
    if (e.button === 0 && !(o.skip && o.skip(e))) e.preventDefault();
  }

  function onPointerdown(e) {
    if (e.button !== 0 || cur || (o.skip && o.skip(e))) return;
    if (o.start) o.start(e);             // 抛了就当没按：不留进行中的状态
    const st = { x: e.clientX, y: e.clientY, dx: 0, dy: 0, moved: false, frame: 0,
                 last: e, prevSel: null, prevCursor: null };
    cur = st;
    const body = document.body.style;
    st.prevSel = body.userSelect;
    body.userSelect = 'none';
    if (o.cursor) { st.prevCursor = body.cursor; body.cursor = o.cursor; }
    if (o.capture !== false) {
      // 捕获丢了要收场，所以这两个绑在一起挂；捕获不了（旧环境 / 指针已经抬起）就都不挂
      try { handle.setPointerCapture(e.pointerId); handle.addEventListener('lostpointercapture', onCancel); } catch (_) {}
    }
    document.addEventListener('pointermove', onMove);
    document.addEventListener('pointerup', onUp);
    document.addEventListener('pointercancel', onCancel);
    document.addEventListener('keydown', onKey);
    window.addEventListener('blur', onCancel);
    if (o.event) document.dispatchEvent(new CustomEvent(o.event, { detail: { on: true } }));
  }

  function unbind() {
    if (cur) finish({}, 'cancel');       // 拖到一半宿主没了：先收干净
    handle.removeEventListener('mousedown', onMousedown);
    handle.removeEventListener('pointerdown', onPointerdown);
    if (o.signal) o.signal.removeEventListener('abort', unbind);
  }

  if (o.signal) {
    if (o.signal.aborted) return () => {};   // 宿主已经没了：什么都不挂
    o.signal.addEventListener('abort', unbind, { once: true });
  }
  handle.addEventListener('mousedown', onMousedown);
  handle.addEventListener('pointerdown', onPointerdown);
  return unbind;
}
