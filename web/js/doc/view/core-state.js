// 文档实例面板壳的共享状态与渲染层登记表。
// 渲染层（core-view.jsx）在模块顶层登记挂载函数与 flushSync 包装；core.js 经 mountShell 挂载。
export const docShellApi = {
  mountShell: null,                 // (host, store, ctl) => { root, el, unmount }
  flush: (fn) => fn(),
};
