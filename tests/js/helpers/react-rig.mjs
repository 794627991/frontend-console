// 在 node 里「真点」一个 React 组件里的按钮：不经 react-dom，手写一个最小的 hooks 分发器直接调组件函数。
//
// 为什么要有它：react-dom/server 的静态渲染只画初始态（react-server.mjs），回调里的错要点了才抛——
// 传参错位、undefined 上取属性这类，渲染那一下什么都不报，界面上的表现是「点了没反应」
// （子代理设置管理页的启停 / 删除失效那回就是这样漏过去的）。
//
// 做法：函数组件逐个展开成「宿主标签元素树」（只剩 div / span / button …），每个组件实例的 hook 槽位
// 按它在树里的路径记住；找节点、调它的 onClick / onChange，状态一变就重画一遍再找。
// 量的是「点这一下，谁被调了、带了什么」——不是布局，也不跑 effect。
//
// 两条与真 React 不一样的分叉，写用例时要避开：
// · hook 记忆按「树里的位置 + 组件名」认（expand 里的 path），不认 key：清单重排 / 删掉一项之后，后面
//   那些行的本地状态（确认删除、展开）会按位置串到别的行上。
// · 同一次 mount 里「表单 → 列表 → 再进表单」，表单那一段路径没变，槽位留着上一回的值（真 React 卸载
//   重挂会重置）。
// 所以每个被点的场景各自 rig.mount（各一份记忆）；一条用例里接着点的连续步骤本来就在同一条路径上，
// 不受影响。
//
// 只依赖 node 内置模块与 vendor 里的 React；用完调 dispose() 把分发器还回去。
import './load-web.mjs';       // 裸名 react 由它指到 vendor（同页面上的 importmap）

/** 建一个台架。同一段时间里只有一个在用（分发器是 React 模块上的一个位置）。 */
export async function reactRig() {
  const React = await import('react');
  const INT = React.__CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE;
  const savedH = INT.H;
  let cur = null;                      // 正在画的那个组件实例：{ slots, i }
  let dirty = false;
  const touch = () => { dirty = true; };
  const slot = (make) => {
    const i = cur.i++;
    if (!(i in cur.slots)) cur.slots[i] = make();
    return [cur.slots, i];
  };
  INT.H = {
    useState(init) {
      const [slots, i] = slot(() => (typeof init === 'function' ? init() : init));
      return [slots[i], (nv) => { slots[i] = typeof nv === 'function' ? nv(slots[i]) : nv; touch(); }];
    },
    useRef(init) { const [slots, i] = slot(() => ({ current: init })); return slots[i]; },
    useMemo(f) { return f(); },
    useCallback(f) { return f; },
    useEffect() {}, useLayoutEffect() {}, useInsertionEffect() {},
    useContext(ctx) { return ctx._currentValue; },
    // 外部数据源（界面状态仓库 useUi、视图记忆 useSource）：不订阅，每一遍重画都现取快照——点了之后仓库变了，
    // 下一遍画出来就是新值；要让它重画得有别的钩子动了状态（setState）或测试自己再 paint()
    useSyncExternalStore(_subscribe, getSnapshot) { return getSnapshot(); },
  };

  // 展开一层：函数组件直接调（hook 落在它自己路径的槽位里），宿主标签只展开 children
  const expand = (el, at, mem) => {
    if (Array.isArray(el)) return el.map((c, k) => expand(c, at + '.' + k, mem)).filter((x) => x != null);
    if (el === false || el === true || el == null) return null;
    if (typeof el !== 'object') return String(el);
    // memo 包着的函数组件（会话流的条目多是）：按里面那个函数展开，组件名也取它的
    if (el.type && typeof el.type.type === 'function') el = Object.assign({}, el, { type: el.type.type });
    if (typeof el.type === 'function') {
      const path = at + '<' + (el.type.name || '?') + '>';
      let slots = mem.get(path);
      if (!slots) { slots = []; mem.set(path, slots); }
      const outer = cur;
      cur = { slots, i: 0 };
      let out;
      try { out = el.type(el.props); } finally { cur = outer; }
      return expand(out, path, mem);
    }
    if (el.type === React.Fragment) return expand(el.props.children, at, mem);
    const props = el.props || {};
    return { node: String(el.type), props: Object.assign({}, props, { children: expand(props.children, at + '/', mem) }) };
  };

  return {
    /** 画一棵树：组件自身的 props 与它收到的 on 都是外面给的，每次重画原样再喂一遍。
     *  hook 的记忆跟着这一次挂载走——挂两次是两棵互不相干的树。 */
    mount(Component, props) {
      const mem = new Map();             // 组件实例的路径 → 它的 hook 槽位
      let root = null;
      const paint = () => {
        for (let guard = 0; guard < 50; guard++) {
          dirty = false;
          cur = null;
          root = expand(React.createElement(Component, props), '$', mem);
          if (!dirty) return;
        }
        throw new Error('状态一直在变，重画 50 遍也没停');
      };
      const all = (pred) => {
        const out = [];
        const go = (n) => {
          if (Array.isArray(n)) { n.forEach(go); return; }
          if (n && typeof n === 'object') { if (pred(n)) out.push(n); go(n.props.children); }
        };
        go(root);
        return out;
      };
      const text = (n) => {
        const go = (x) => (Array.isArray(x) ? x.map(go).join('')
          : (x && typeof x === 'object' ? go(x.props.children) : (x == null ? '' : String(x))));
        return go(n);
      };
      // 回调多是 async：先让它跑到第一个 await 之后，再重画；来回几轮把「await 完又改状态」也接住
      const settle = async () => {
        for (let k = 0; k < 3; k++) {
          await new Promise((r) => setTimeout(r, 0));
          paint();
        }
      };
      paint();
      return {
        paint, settle, all, text,
        /** 按属性找节点（要恰好一个）；value 给 undefined 表示布尔属性（JSX 里只写属性名） */
        one(attr, value) {
          const hit = all((n) => n.props[attr] === value);
          if (hit.length !== 1) throw new Error('树里「' + attr + '」找到 ' + hit.length + ' 个，要恰好 1 个');
          return hit[0];
        },
        /** 树里所有文字拼成的串（找文案用） */
        words: () => text(root),
        click: (n) => n.props.onClick({ target: n, currentTarget: n }),
        change: (n, value) => n.props.onChange({ target: { value, checked: !!value } }),
        /** 触发一件事并等它落定：fn 里点按钮 / 改下拉 */
        fire: async (fn) => { const r = fn && fn(); await settle(); return r; },
      };
    },
    dispose() { INT.H = savedH; },
  };
}
