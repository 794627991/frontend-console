// 版本面板共享状态、仓库和渲染层登记表：
//   VCS       —— 版本面板的模块级状态（工程根 / 状态 / 提交日志 / 输出 / 忙标记 / 勾选与展开集合）
//   VCS_OPS   —— 操作层登记表（vcs-git-ops.js 往里面登记分支 / Stash / 标签 / 确认等入口，面板只查表）
//   panelStore / histStore / commitStore / remoteStore / dlgStore / cfmStore —— React 渲染层订阅的快照
//   vcsApi    —— React 渲染层（vcs-view.jsx）在模块顶层登记挂载回调与 flushSync 包装
import { createStore } from '../core/store.js';

export const VCS = { root: '', data: null, log: null, out: '', busy: false, sel: new Set(), ts: 0,
  total: undefined, head_fp: '', showUnv: false, chgBusy: false, chgRetry: 0,
  // 展开的最近提交 rev 集合 + 改动清单缓存 + 在途集合（面板关 / 换工程时换新 Map 即作废在途结果）
  exp: new Set(), cfCache: new Map(), cfPending: new Set() };

export const VCS_OPS = {};
export function _vcsOp(name) {
  const fn = VCS_OPS[name];
  if (typeof fn !== 'function') throw new Error('[vcs] 操作层未登记：' + name);
  return fn;
}

// 面板快照：控制器每次 _vcsPaint 把 VCS 的状态同步进来（data 拷一份新对象，就地改字段也能通知）
export const panelStore = createStore({
  roots: null, root: '', busy: false, data: null, log: null, total: undefined, out: '',
  selSet: new Set(), selSize: 0, expSet: new Set(), cfHtml: {}, showUnv: false, chgBusy: false,
});
// 提交历史弹窗的壳（打开时写一次；列表 / 详情 / 分页由控制器直接写 DOM）
export const histStore = createStore({
  open: false, vcs: '', branch: '', isSvn: false, searchPh: '', size: 20, graph: false, chipOn: '',
});
export const commitStore = createStore({ open: false, title: '', listHtml: '', newHtml: '' });
export const remoteStore = createStore({ open: false, loading: true, err: '', root: '', probe: null,
  fields: {}, auth: null, profileId: null, newConn: null, remoteRoot: null, msg: '', msgKind: 'info', busy: false });
export const dlgStore = createStore({ open: false, title: '', sub: '', bodyHtml: '', actsHtml: '' });
export const cfmStore = createStore({ open: false, title: '', bodyHtml: '', buttons: [] });

// React 渲染层加载后在模块顶层登记：挂载函数 + flush（渲染层加载后换成 flushSync 包装）
export const vcsApi = {
  mountPanel: null, mountHist: null, mountCommit: null, mountRemote: null, mountDialogs: null,
  flush: (fn) => fn(),
};
