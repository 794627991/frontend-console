// hgstate.js：跨模块显式状态 API——最小的 get/set/subscribe。
//
// 为什么不用全局可变态：读写点分散、同一状态存在多条通路时来源不可追踪。
// 纳入本模块的状态（如 agentModelsTried）走这里，读写点集中、可订阅。
//
// 纪律：
//   - 已迁移状态的**全部**读写必须经 HgState；不得再出现裸变量/直挂 window。
//   - 未迁移状态维持原存取器不动。
const _m = new Map();
const _subs = new Map();

const HgState = {
  get(key, dflt) {
    return _m.has(key) ? _m.get(key) : dflt;
  },
  set(key, val) {
    _m.set(key, val);
    const subs = _subs.get(key);
    if (subs) {
      subs.forEach(function (fn) {
        try { fn(val); } catch (_) {}
      });
    }
  },
  has(key) { return _m.has(key); },
  del(key) { _m.delete(key); },
  subscribe(key, fn) {
    if (typeof fn !== 'function') return function () {};
    let s = _subs.get(key);
    if (!s) _subs.set(key, s = new Set());
    s.add(fn);
    return function () { s.delete(fn); };
  },
  keys() { return Array.from(_m.keys()); }
};

export { HgState };
