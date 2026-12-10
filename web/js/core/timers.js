// core/timers.js —— 随宿主消失的定时器
//
// 监听可以带销毁信号（el.addEventListener(type, fn, { signal })，浏览器原生）；定时器不行：
// 这个运行环境里 setTimeout / setInterval 不认 signal 选项——写成第二个参数的对象、还是
// 第三个参数，信号作废之后定时器都照跑（在隔离的 Electron 里实测）。所以挂在标签页上的
// 定时器走这里：
//   interval(fn, ms, signal)   信号作废即停
//   timeout(fn, ms, signal)    信号作废即取消
// 信号已经作废的一次都不排、也不调。返回定时器号，调用方想提前停照常 clear。
//
// 这个模块只在函数里取全局的 setInterval / setTimeout：测试直接加载（tests/js/helpers/load-web.mjs）。

export function interval(fn, ms, signal) {
  if (signal && signal.aborted) return 0;
  const id = setInterval(fn, ms);
  if (signal) signal.addEventListener('abort', () => clearInterval(id), { once: true });
  return id;
}

export function timeout(fn, ms, signal) {
  if (signal && signal.aborted) return 0;
  const stop = () => clearTimeout(id);
  const id = setTimeout(() => {
    if (signal) signal.removeEventListener('abort', stop);   // 到点跑完了：别在信号上留一个没用的监听
    fn();
  }, ms);
  if (signal) signal.addEventListener('abort', stop, { once: true });
  return id;
}
