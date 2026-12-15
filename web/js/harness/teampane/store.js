// 任务管理面板的界面状态。面板的各块按字段盯它（harness/useui.js 的 useUi），teampanel.js 的轮询往里写。
import { createStore } from '../../core/store.js';

export const teamStore = createStore({
  data: null,        // 面板数据（/api/harness/team/overview 的应答）；null = 还没读到
  errAt: 0,          // 最近一次读取失败的时刻（0 = 没失败）；读到了就清
  errText: '',       // 读不到时的原因
  flt: 'all',        // 任务板的筛选
  open: {},          // 展开着详情的任务：{ 任务 id: true }
});

// 时钟：面板挂着时每秒走一格。只有「已经干了多久」那几处和最近动态盯它——卡片、任务行不盯，不会被每秒重画
export const clockStore = createStore({ now: 0 });

// 成员树的缩放与布局。平移量不在这里：拖动里逐帧变的量直接写到成员树的容器上（teampanel.js 的 _apply）
export const viewStore = createStore({ scale: 1, layout: 'tree' });
