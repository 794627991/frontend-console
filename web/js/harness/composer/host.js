// 交给 React 画的那几块（侧栏的搜索框与列表、顶栏三块、消息流的「回到最新」钮、右侧分屏的 tab 条、输入卡的提问卡 / 排队条 / 头 / 附件条 /
// 引用条 / 底部一行 / 输入框衬底、@ 引用下拉、弹层）与会话动态胶囊的根：面板 DOM 就位后挂
// （main.js 的 buildClaudeHarnessTab），关面板时卸（shell.js 的 _harnessClose——节点是直接摘掉的，不卸的话根一直
// 拿着它们）。槽是模板里留的空容器，组件画在槽里面，值都取自界面状态仓库（base.js 的 _UI）。
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { _UI } from '../base.js';
import { _hgFlow } from '../state.js';
import { Foot } from './foot.js';
import { Capsule } from '../capsule/capsule.js';
import { JumpBtm } from './jumpbtm.js';
import { QueueBar } from './queue.js';
import { AttBar, Head, QuoteBar } from './upper.js';
import { InputOverlay } from './overlay.js';
import { MentionDrop } from '../pop/mention.js';
import { PopLayer } from '../pop/layer.js';
import { AskDock } from '../ask/card.js';
import { SideSearch, SideList } from './side.js';
import { TeamTabs, TopHead, TopState } from './topbar.js';
import { SubTabs } from '../subpane/tabs.js';

// 槽的选择器 → 画在里面的组件、给它的属性（on 是宿主交进来的入口：点了之后做什么归会话页）。
// 消息流的「回到最新」钮与输入卡的提问卡、排队条、头、附件条、引用条、底部一行都拿同一张 on（各取各要的入口，缺了就是改漏了）
const SLOTS = [
  ['[data-hg-searchwrap]', SideSearch, () => ({ store: _UI })],
  ['[data-hg-sessions]', SideList, () => ({ store: _UI })],
  ['[data-hg-tophead]', TopHead, () => ({ store: _UI })],
  ['[data-hg-topstate]', TopState, () => ({ store: _UI })],
  ['[data-hg-mtabs]', TeamTabs, (on) => ({ store: _UI, on })],
  ['[data-hg-foot]', Foot, (on) => ({ store: _UI, on })],
  ['[data-hg-queuebar]', QueueBar, (on) => ({ store: _UI, on })],
  ['[data-hg-askslot]', AskDock, (on) => ({ store: _UI, on })],
  // 这一块不读界面状态：要盯的只有滚动容器的位置，容器交给它自己去听
  ['[data-hg-jumpslot]', JumpBtm, (on) => ({ flow: _hgFlow, on })],
  ['[data-hg-capslot]', Capsule, (on) => ({ store: _UI, on })],
  ['[data-hg-head]', Head, (on) => ({ store: _UI, on })],
  ['[data-hg-attbar]', AttBar, (on) => ({ store: _UI, on })],
  ['[data-hg-quotebar]', QuoteBar, (on) => ({ store: _UI, on })],
  // 弹层、@ 引用下拉、输入框衬底：开没开、开了哪一种贴着谁都在界面状态里（pop / popAnchor / mention / overlay）
  ['[data-hg-popslot]', PopLayer, (on) => ({ store: _UI, on })],
  ['[data-hg-mention]', MentionDrop, (on) => ({ store: _UI, on })],
  ['[data-hg-overlay]', InputOverlay, (on) => ({ store: _UI, on })],
  // 右侧分屏的 tab 条：有哪些 tab、各自的类名与悬浮说明在界面状态里（subTabs），激活的那个看 subActive
  ['[data-hg-subtabs]', SubTabs, (on) => ({ store: _UI, on })],
];

let _roots = [];

export function composerMount(wrap, on = {}) {
  composerClose();
  for (const [sel, Comp, props] of SLOTS) {
    const host = wrap.querySelector(sel);
    // 槽是模板与这里配套写的：缺了就是改漏了，当场报出来，不悄悄少画一块
    if (!host) throw new Error('面板模板里没有这个槽：' + sel);
    const root = createRoot(host);
    // 初次挂载同步做（flushSync）。交给调度器的话，这几个根和会话流的初次挂载同优先级、又排在它前面：首屏
    // 那一拍要是撞上别的长任务，长任务结束后它们一个个渲染、每个之间让出一次，会话流的订阅（提交之后才建立）
    // 就被推到开头那一页补页的回包之后——时间线一出来已经是「首屏 + 一页」。同步挂载让面板的骨架随面板一起出来、
    // 会话流的内容随后；之后按界面状态重画不经这里（useSyncExternalStore 走的是同步优先级）
    flushSync(() => root.render(createElement(Comp, props(on))));
    _roots.push(root);
  }
}

/** 卸完全部根。哪一个卸的时候抛了，异常照旧往上抛，名单一定清空——面板关了之后名单里还留着卸过的根，
 *  下次挂载开头会把它们再卸一遍。 */
function unmountAll(roots) {
  try { for (const r of roots) r.unmount(); }
  finally { roots.length = 0; }
}

export function composerClose() {
  unmountAll(_roots);
}
