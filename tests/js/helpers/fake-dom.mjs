// 测试用的假 document / window / 元素：能挂监听、能触发、能数得了还挂着几个。
//
// 装到全局上给直接加载的真模块用——它们在函数里取全局的 document / window。
// 每个用例自己 install()，结束前 restore()。

/** 能挂监听、能触发的假目标（把手、document、window 共用）。 */
export class Target {
  constructor() { this.ls = new Map(); }
  addEventListener(type, fn) {
    if (!this.ls.has(type)) this.ls.set(type, new Set());
    this.ls.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    if (this.ls.has(type)) this.ls.get(type).delete(fn);
  }
  count(type) { return (this.ls.get(type) || new Set()).size; }
  fire(type, ev) { for (const fn of [...(this.ls.get(type) || [])]) fn(ev || {}); }
}

/** 事件对象：记下 preventDefault 有没有被调。 */
export function ev(fields) {
  let prevented = 0;
  return Object.assign({ prevented: () => prevented, preventDefault: () => { prevented++; } }, fields);
}

/** 装上一套假宿主：document、window、按帧回调。返回的东西：
 *   doc / win      假的 document、window
 *   frames         排着没跑的帧；flush() 全部跑掉
 *   cancelled      被取消的帧号
 *   restore()      卸掉全局上的假宿主 */
export function install() {
  const doc = new Target();
  doc.body = { style: { userSelect: '', cursor: '' } };
  doc.events = [];
  doc.dispatchEvent = (e) => { doc.events.push(e); };
  const win = new Target();
  const frames = new Map();
  const cancelled = [];
  let fid = 0;
  const g = globalThis;
  const saved = new Map();
  const put = (k, v) => { saved.set(k, g[k]); g[k] = v; };
  put('document', doc);
  put('window', win);
  put('requestAnimationFrame', (f) => { frames.set(++fid, f); return fid; });
  put('cancelAnimationFrame', (id) => { cancelled.push(id); frames.delete(id); });
  return {
    doc, win, frames, cancelled,
    flush: () => { const pending = [...frames.values()]; frames.clear(); pending.forEach((f) => f()); },
    restore: () => {
      for (const [k, v] of saved) {
        if (v === undefined) delete g[k];
        else g[k] = v;
      }
      saved.clear();
    },
  };
}

/** 还挂着的拖动相关监听数：document 上的 move / up / cancel / 键、window 的失焦、把手上的捕获丢失。 */
export function liveDragListeners(w, handle) {
  return ['pointermove', 'pointerup', 'pointercancel', 'keydown']
    .reduce((n, t) => n + w.doc.count(t), 0)
    + w.win.count('blur') + handle.count('lostpointercapture');
}
