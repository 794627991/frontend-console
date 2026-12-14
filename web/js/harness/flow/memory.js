// 会话流的视图记忆，按会话存：点开过哪些过程段、哪些回合的「已工作」、哪些思考与工具的详情、待办与超长消息展没展开，读到哪儿了、
// 各回合上次多高、没量过的回合估过多高。视图切走就销毁，这些跟着会话走——切回来还是原样。只存用户亲手点过的，不存默认值：回合还在
// 跑的时候行在变，默认的开合跟着变，点过的才作数。纯数据，不碰界面。
const MAX_SESSIONS = 50;       // 记着几个会话：每个会话只有点过的那几条，超了挤掉最久没看的

const bySid = new Map();

/** 这个会话的记忆（没有就新建）。取过一次就排到最近用过。 */
export function sessionMemory(sid) {
  const key = String(sid || '');
  let mem = bySid.get(key);
  if (!mem) {
    mem = { open: new Map(), think: new Set(), tools: new Map(), groups: new Set(), todo: new Set(),
      fold: new Set(), hist: new Map(), read: null, heights: new Map(), est: new Map() };
    bySid.set(key, mem);
    if (bySid.size > MAX_SESSIONS) bySid.delete(bySid.keys().next().value);
  } else {
    bySid.delete(key);
    bySid.set(key, mem);
  }
  return mem;
}

/** 会话删了，记忆跟着删。 */
export function forgetSession(sid) { bySid.delete(String(sid || '')); }
