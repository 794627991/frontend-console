// 在 node 里把 React 组件渲染成 HTML 串（react-dom/server 的 renderToStaticMarkup）：组件的挂载之后才做的事
// （effects、布局效果、订阅）在这里一件都不跑，量的是「把一份数据画成 HTML」这一件。
//
// React 的服务端渲染器一加载就在事件循环上挂一个消息端口（它内部的调度用），进程因此退不出去——node --test
// 的那个子进程会一直挂到超时。这里记下它建的端口，加载完再标成「不拦着退出」：必须在它给端口挂上监听之后做，
// 挂监听会把端口重新标回去。标完之后进程随时可以退，所以渲染的那一下自己留一个定时器把事件循环撑住，
// 免得渲染器还要靠消息推进的那一半没跑完进程就没了。
// 只依赖 Node 内置模块与工程 vendor 里的 React。
import './load-web.mjs';       // 裸名 react-dom/server 由它指到 vendor（同页面上的 importmap）

let loading = null;

/** 取渲染函数：render(node) → HTML 串。同一个进程里 React 只加载这一回。 */
export function serverRenderer() {
  if (!loading) {
    loading = (async () => {
      const Real = globalThis.MessageChannel;
      const made = [];
      globalThis.MessageChannel = class {
        constructor() { const c = new Real(); made.push(c); return c; }
      };
      let render;
      try {
        render = (await import('react-dom/server')).renderToStaticMarkup;
      } finally {
        globalThis.MessageChannel = Real;
      }
      for (const c of made) { c.port1.unref(); c.port2.unref(); }
      return (node) => {
        const keep = setTimeout(() => {}, 60_000);
        try { return render(node); } finally { clearTimeout(keep); }
      };
    })();
  }
  return loading;
}
