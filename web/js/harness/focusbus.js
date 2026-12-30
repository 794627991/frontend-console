// harness focusbus.js —— 子代理主区详情（焦点视图）入口的零依赖中转。
//
// 入口本体在 v4main（焦点视图与主会话流互斥切换的账都在那边），消费方有两类：任务面板点一行子代理
//（用户拍板「子代理主区详情」）、顶栏面包屑「主会话 › 子代理 ▾」（用户拍板「同级切换」）。消费方直连
// v4main 会把它们拉进 harness 的文件级环（panel→taskpanel→v4main→chips→fx→panel），而面包屑那一侧连
// subpane 都拖不动（它的下游会摸到 document，纯 Node 的测试环境加载就炸）——入口经这个零依赖模块
// 转发：v4main 在这里挂，消费方从这里调。谁都不 import 它的下游，环不成、加载不重。
// 中转层吞错（入口本体的异常不许炸掉点按钮的那一侧），但要留痕——静默吞掉时用户「点了没反应」查不到出处。

let bus = null;
export function setFocusBus(o) { bus = (o && typeof o === 'object') ? o : null; }
export function focusOpen(key, opt) {
  try { return (bus && bus.open) ? bus.open(key, opt) : false; } catch (e) { console.error('[focusbus] open', e); return false; }
}
export function focusMain() {
  try { if (bus && bus.main) bus.main(); } catch (e) { console.error('[focusbus] main', e); }
}
export function focusList() {
  try { return (bus && bus.list) ? bus.list() : []; } catch (e) { console.error('[focusbus] list', e); return []; }
}
