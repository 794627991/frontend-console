// 会话页当前那一场的原生节点表（DOM 引用）：页面骨架 page/frame.jsx 的 ref 回调经 on.node → bindNode 交进来；
// 除 wrap（main.js 建、关闭链不清）外，关面板卸根时 ref 回调都交回 null，重开面板随骨架重挂覆盖。
// state.js 只留非 DOM 的共享状态，节点一律从这儿取：nodes.flow、nodes.input …
// set__hgFlow / set__hgInput 是回归页与测试的写入口（回归脚本经 window._hgFlow 取的是它）。
export const nodes = {
  wrap: null,        // 会话页根节点（.term-area，main.js 建、骨架画在里面）
  flow: null,        // 消息区滚动容器（.hg-flow）
  flowSub: null,     // 子代理主区详情的滚动容器（.hg-flow-sub；焦点在子代理详情时顶替 .hg-flow）
  input: null,       // 输入框（textarea[data-hg-input]）
  rail: null,        // 回合导航轨（[data-hg-rail]）
  file: null,        // 隐藏的文件选择框（[data-hg-file]）
  inputCard: null,   // 输入卡外框（.hg-input-card，_hgNarrowSync 量它）
  subPane: null,     // 右侧分屏窗格（[data-hg-subpane]）
  subBody: null,     // 分屏页体（[data-hg-subbody]）
  subTabs: null,     // 分屏 tab 条容器（[data-hg-subtabs]，滚轮横向滚动挂它）
};

/** 骨架的 ref 回调把节点交进来（key 必须是上表里的；el 可以是 null——卸掉时交回）。 */
export function bindNode(key, el) {
  if (Object.prototype.hasOwnProperty.call(nodes, key)) nodes[key] = el;
}

export function set__hgFlow(v) { nodes.flow = v; return v; }
export function set__hgInput(v) { nodes.input = v; return v; }
