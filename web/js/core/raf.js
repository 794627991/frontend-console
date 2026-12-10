// core/raf.js —— 等渲染帧的唯一写法
//
// 「下一帧再做」一律走这里，不直接调 requestAnimationFrame：浏览器的一帧回调不认销毁信号
// （同 core/timers.js 的定时器），排下去就一定会在某个渲染帧里执行——标签页已经关了也
// 照跑。窗口在后台、被遮挡时帧不发，排着的能一直挂到窗口回到前台才执行，那时宿主早就
// 没了：重量一遍已经不在页面上的元素、往已关闭的连接上发请求、把焦点放错地方，全靠
// 各处自己记得判「我还在不在」，漏了就是这些。
//
//   raf(fn, signal, frames)     排到下一帧调 fn 一次；frames 给 2 就是隔一帧（布局刚提交、
//                               下一帧量到的还是旧尺寸的场合）。不设撤销：要能撤销的用槽
//   rafSlot(fn, signal) → 槽    这一帧里排多少次都只跑一次——连续的滚动、尺寸事件合帧
//     槽.ask(...args)           排一次；帧到时 fn(...最后一次 ask 带的参数)
//     槽.cancel()               撤销排着的那一次
//   signal                      宿主的销毁信号（标签页用 core/tabs.js 的 tabSignal(conn)）：
//                               作废即撤销排着的那一帧，之后一次都不排、也不调。常驻的
//                               面板不给
//
// 帧里抛的错照常冒到全局（同原生）：要吞的在 fn 里自己写。
// 拖动器（core/drag.js）的合帧不经过这里——它松手时要当场撤销并补上最后一下，且那个模块
// 不能有 import（测试用 data: 地址把它整个当模块加载）。
//
// 这个模块只在函数里取全局的 requestAnimationFrame / cancelAnimationFrame：测试可以把它们
// 换成假的直接调用。

export function raf(fn, signal, frames) {
  let left = frames > 1 ? frames : 1;
  let id = 0;
  const stop = () => { cancelAnimationFrame(id); id = 0; };
  const step = () => {
    id = 0;
    // 作废的那一下可能正落在本帧的队列上（同一帧里排在前面的回调作废了它）：撤销已经晚了
    if (signal && signal.aborted) return;
    if (--left > 0) { id = requestAnimationFrame(step); return; }
    if (signal) signal.removeEventListener('abort', stop);   // 跑完了：别在信号上留一个没用的监听
    fn();
  };
  if (signal) {
    if (signal.aborted) return;
    signal.addEventListener('abort', stop, { once: true });
  }
  id = requestAnimationFrame(step);
}

export function rafSlot(fn, signal) {
  let id = 0;
  let args = null;
  let dead = false;
  const run = () => {
    id = 0;
    const a = args;
    args = null;
    // 取消（宿主销毁也走它）的那一下可能正落在本帧的队列上，撤销已经晚了：参数已经作废，
    // 这一帧就不调
    if (a) fn(...a);
  };
  const cancel = () => {
    if (id) cancelAnimationFrame(id);
    id = 0;
    args = null;                         // 排着的那一次作废：帧已经出队撤销不掉，跑到时看这里
  };
  if (signal) {
    dead = signal.aborted;
    if (!dead) signal.addEventListener('abort', () => { dead = true; cancel(); }, { once: true });
  }
  return {
    ask(...a) {
      if (dead) return;
      args = a;
      if (!id) id = requestAnimationFrame(run);
    },
    cancel,
  };
}
