// 测试用的假时钟：定时器排进表里，时间由测试推进。
//
// 装到全局上给直接加载的真模块用——它们在函数里取全局的 setTimeout / clearTimeout。
// 一条用例只装一次（同一条里再要还是同一个时钟）；用例结束还原全局。

const realImmediate = setImmediate;
const clocks = new WeakMap();

/** clock(t) → { pending(), advance(ms) }
 *   pending()   还排着几个定时器（含在途请求的看门狗）
 *   advance(ms) 先让「上一拍回来、排出下一拍」走完，再按到期顺序触发这 ms 内到期的定时器；
 *               每触发一个就排空微任务 */
export function clock(t) {
  if (clocks.has(t)) return clocks.get(t);
  let now = 0, seq = 0;
  const timers = new Map();
  const g = globalThis;
  const saved = new Map();
  const put = (k, v) => { saved.set(k, g[k]); g[k] = v; };
  put('setTimeout', (fn, ms) => { timers.set(++seq, { fn, at: now + ms }); return seq; });
  put('clearTimeout', (id) => { timers.delete(id); });
  const drain = () => new Promise((ok) => realImmediate(ok));
  // 一次推进最多触发这么多到期定时器。到了还没排完就是被测代码在自己排自己（忙轮询）：
  // 必须抛出来——悄悄停下的话，后面那一串定时器没跑，用例却照常通过
  const LIMIT = 1000;
  const c = {
    pending: () => timers.size,
    async advance(ms) {
      await drain();                        // 先让「上一拍回来、排出下一拍」走完
      const end = now + ms;
      for (let fired = 0; ; fired++) {
        const due = [...timers].filter(([, x]) => x.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) break;
        if (fired >= LIMIT) throw new Error(
          `advance(${ms}) 触发了 ${LIMIT} 个到期定时器还没排完：被测代码在自己排自己（忙轮询）`);
        now = due[1].at;
        timers.delete(due[0]);
        due[1].fn();
        await drain();
      }
      now = end;
      await drain();
    },
  };
  t.after(() => {
    for (const [k, v] of saved) { if (v === undefined) delete g[k]; else g[k] = v; }
  });
  clocks.set(t, c);
  return c;
}

/** 可以手动放行的一次请求：被测函数返回它，测试决定什么时候回来。 */
export function deferred() {
  const d = {};
  d.promise = new Promise((ok) => { d.ok = ok; });
  return d;
}

/** 让已经排队的微任务跑完。 */
export const microtasks = () => new Promise((ok) => realImmediate(ok));
