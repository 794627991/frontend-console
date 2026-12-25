// 十六进制查看器面板壳（工具条 / 跳转条 / 查找条 / 列头 + 画布容器 + 数据检视栏骨架）的渲染层登记表。
// hex-viewer.js 在构建每个 hex 标签时经 hexShellApi.mount 挂载；行/检视内容是命令式渲染，不进 React。
export const hexShellApi = {
  mount: null,                      // (host) => { root, unmount }
  flush: (fn) => fn(),
};
