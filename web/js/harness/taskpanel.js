// harness taskpanel.js ——「任务管理」面板的数据与生命周期
//
// 面板是右分屏的一个伪 tab（__team__），只读的三栏：子智能体 / 待办任务 / 后台任务。画法在 taskpane/pane.jsx，
// 视图模型是 taskpane/model.js 的纯函数；这里只管四件事：
//   · 建伪 tab、展开、激活——顶栏的「任务管理」按钮与动态胶囊都走 taskOpen；
//   · 取数：待办任务问后端 /api/harness/todo_list，子智能体让注册表重查（/api/harness/agents 是子代理状态的权威，
//     _hgRegSync 把它重建成档案）。面板打开时拉一次、回合结束而面板在场时再拉一次——与容量卡的占比同一种做法，
//     不进忙时轮询（追着回合刷没有意义）；
//   · 面板上的动作：点一行子智能体打开它的主区详情（有代理号的；拿不到真号的仍走右分屏的解析漏斗）、
//     两栏的折叠、待办的点开、运行中的子智能体与后台命令的停止（停不了的不画键）；
//   · 生命周期：关页签、切会话清场即作废在途的取数、卸根、把面板的状态复位。
//
// 接进分屏的做法与 AI 浏览器一致（ai-browser.js）：伪 tab 的内容与生命周期在这里，subpane.js 只管档位键、tab 条画法、
// 切回会话时按登记重建（_subPseudoOnRebuild）。
//
// 本模块顶层只声明、不调用：harness 域内模块互相 import 成网，顶层取用别的模块还没初始化的导出会撞上模块求值顺序。
// 登记在 taskMount 里，由 main.js 的 buildClaudeHarnessTab 在面板 DOM 就位后调。
import { guard } from '../core/guard.js';
import { poller } from '../core/poll.js';
import { tabSignal } from '../core/tabs.js';
import { _hgConn } from './state.js';
import { nodes } from './domrefs.js';
import { _HG, _UI } from './base.js';
import { openAgentDefs } from './agentdefs.js';
import { mountInto } from './pop/modalroot.js';
import { _subDocOpenEnsure } from '../doc/view/index.js';
import { _hgBgShells } from './panel.js';
import { _hgRegSync } from './registry.js';
import { _AGENT_LABEL, stopWork } from './sessions.js';
import { _SUB_TEAM, _sub, _subActivate, _subAgentOpen, _subPseudoOnRebuild, _subShow, _subTabsPaint } from './subpane.js';
import { focusOpen } from './focusbus.js';
import { agentRowView, agentRows, jobsView, subMeta } from './taskpane/model.js';
import { TaskPane } from './taskpane/pane.js';

const _T = {
  sc: null,        // 面板这一代的容器（伪 tab 的 sc）；不在场是 null
  unmount: null,   // 卸掉这一代 React 根的函数
  req: guard(),    // 哪一趟待办还作数；面板挂上时换成跟着会话页销毁信号走的（taskMount）
  poll: null,      // 面板在场时的待办轮询器（core/poll.js；卸掉 / 关页即停）
};

// 组件经这一个对象找宿主：点了之后做什么、子智能体与后台任务此刻的样子。模块级常量——组件按引用认它，只在挂载时交一次。
// 档位号在取的时候读：它是 subpane.js 的导出，本模块求值时那边可能还没初始化
const PANE_ON = {
  get tid() { return _SUB_TEAM; },
  agentsView,
  // 点一行子智能体：有代理号的在主区开它的详情（用户拍板「子代理主区详情」），拿不到真号的
  // （幻影档案、没挖出代理号的回放档）仍走右分屏的解析漏斗——焦点视图也要真代理号才有投影
  agentClick: (tid, isRpl) => _agentFocusOpen(tid, isRpl),
  // 停一个后台子代理 / 一条后台命令：只有本次运行派出的才画了键（canStop），发出去就是它；停成什么样由基座的终态事件画
  stopAgent: (tid) => stopWork(_HG.sid, 'subagent', tid),
  stopBash: (tid) => stopWork(_HG.sid, 'bash', tid),
  addAgent: () => openAgentDefs('create'),
  agentSettings: () => openAgentDefs(),
  toggle: (which) => _toggle(which),
  openTodo: (content) => _openTodo(content),
};

/** 行点击 → 主区详情：从档案（或回放档条目）拿代理号开焦点视图；拿不到的、或焦点视图开不起来的
 *  （节点不在 / 没会话）走右分屏老路（_subAgentOpen 里的解析漏斗会从转写里挖）——「无条件能点开任意子代理」。 */
function _agentFocusOpen(tid, isRpl) {
  const a = isRpl
    ? ((_HG.dyn && _HG.dyn.agentsRpl) || []).find((x) => (x.rid || '') === tid)
    : (_HG.agents || {})[tid];
  const aid = (a && (a.taskId || a.agentId)) || '';
  if (aid && !(a && a.unresolved)) {
    if (focusOpen(aid, { type: (a && a.type) || 'Task', desc: (a && a.desc) || '', tid: tid || '' })) return;
  }
  _subAgentOpen(tid, isRpl);
}

/** main.js 的 buildClaudeHarnessTab 在面板 DOM 就位后调：取数凭据绑上这一页的销毁信号，登记伪 tab 的重建。 */
function taskMount() {
  _T.req = guard(_hgConn ? tabSignal(_hgConn) : undefined);
  _subPseudoOnRebuild(_SUB_TEAM, _restore);
  _todoPollStart();
}

/** 打开任务管理：建（或认回）伪 tab、展开窗格、激活、取一次数。顶栏的「任务管理」按钮与动态胶囊都走这里。 */
function taskOpen() {
  if (!_ensurePane()) return;
  // 胶囊展开后「打开文件」也要在场（用户令）：与任务管理同级的伪 tab。先建任务管理再建它，tab 条上任务管理排在前面
  try { if (typeof _subDocOpenEnsure === 'function') _subDocOpenEnsure(); } catch (_) {}
  _sub.manual = true;             // 用户主动打开的窗格：回合终结不自动收（subpane._subEnd）
  _subShow(_SUB_TEAM, true);
  _subActivate(_SUB_TEAM);
  taskPull();
}

/** 切回会话时侧边恢复（subpane._subRestoreForSession 按登记调用）。返回面板现在在不在。 */
function _restore() {
  if (!_ensurePane()) return false;
  taskPull();                     // 这一刻是另一个会话了：待办与子智能体都要换成它的
  return true;
}

function _ensurePane() {
  const sub = _sub, body = nodes.subBody;
  if (!sub || !body) return false;                 // AI 会话页不在
  const old = sub.tabs[_SUB_TEAM];
  if (old && old.sc && old.sc.isConnected) return true;
  if (_T.unmount) { const un = _T.unmount; _T.unmount = null; try { un(); } catch (_) {} }
  const sc = document.createElement('div');
  sc.className = 'hg-sub-msgs hg-task-pane';
  sc.dataset.tid = _SUB_TEAM;
  sub.tabs[_SUB_TEAM] = { label: '任务管理', type: _SUB_TEAM, desc: '子智能体、待办任务、后台任务', sc,
    run: false, err: false, replay: false, model: '', pseudo: true, onDestroy: _destroy };
  if (sub.order.indexOf(_SUB_TEAM) < 0) sub.order.push(_SUB_TEAM);
  body.appendChild(sc);
  // 不夺焦的 tab 必须显式隐藏：CSS 层 .hg-sub-msgs 默认 flex 可见，漏设会与激活 tab 平分 body 高度（空白下半屏）
  if (sub.active !== _SUB_TEAM) sc.style.display = 'none';
  _T.sc = sc;
  _T.unmount = mountInto(sc, TaskPane, { store: _UI, on: PANE_ON });
  _subTabsPaint();
  _todoPollStart();
  return true;
}

/** 面板 tab 被关（subpane._subDrop）或切会话清场（_subReset）时调：在途的取数作废、卸根、面板状态复位。 */
function _destroy() {
  _T.req.revoke();                // 在途那一拍回来不许动界面：面板已经不在了
  if (_T.poll) { try { _T.poll.stop(); } catch (_) {} _T.poll = null; }
  if (_T.unmount) { const un = _T.unmount; _T.unmount = null; try { un(); } catch (_) {} }
  _T.sc = null;
  // 待办属于刚关掉的那个会话、开合属于上一块面板：都不带去下一块
  _HG.taskTodos = null;
  _HG.taskUi = { subMore: false, todoMore: false, open: '' };
}

/** 面板在场时的待办轮询（2 秒一拍）：agent 在回合里用 TodoWrite 改清单后，任务管理器的待办不必等到
 *  回合结束才刷新。只在面板挂上、是当前激活页、页面可见时才发；关面板 / 切走 / 关标签页即停
 *  （core/poll.js 的可见性判断与销毁信号）。 */
function _todoPollStart() {
  if (_T.poll) return;
  _T.poll = poller((live) => _todoTick(live), {
    ms: 2000, immediate: false,
    signal: _hgConn ? tabSignal(_hgConn) : undefined,
    visible: () => !(typeof document !== 'undefined' && document.hidden)
      && !!(_T.sc && _T.sc.isConnected) && _sub.active === _SUB_TEAM,
  });
}

/** 轮询的一拍：问一次待办清单，回来认凭据与会话号再写（与 taskPull 同一套落法，不动自增凭据）。 */
function _todoTick(live) {
  const sid = _HG.sid;
  if (!sid) return undefined;
  return fetch('/api/harness/todo_list?sid=' + encodeURIComponent(sid))
    .then((r) => r.json())
    .then((j) => { if (live() && _HG.sid === sid) _applyTodos(j); })
    .catch(() => { if (live() && _HG.sid === sid) _HG.taskTodos = _todoFail(''); });
}

/** 一份待办应答落地：ok 且 items 是数组就整份换；否则留上一份、标上出错。 */
function _applyTodos(j) {
  _HG.taskTodos = (j && j.ok) ? { items: Array.isArray(j.items) ? j.items : [] }
    : _todoFail((j && j.err) || '');
}

/** 取一次数：待办任务问后端，子智能体让注册表重查（它自己认会话、自己挑乱序）。在途不叠——连着拉两次，先发的后到
 *  不许盖掉后发的；等待期间切走了会话、面板已经不在，这一份都不写。凭据跟着会话页的销毁信号：面板没了之后才回来的
 *  请求不动界面。 */
function taskPull() {
  const sid = _HG.sid;
  // 还没有会话：没有待办可言，也不用等。上一场留下的出错标记一并清掉——新会话不该顶着「读取失败」
  if (!sid) { if (!_HG.taskTodos || _HG.taskTodos.err) _HG.taskTodos = { items: [] }; return; }
  const g = _T.req;
  const mine = g.claim();
  _hgRegSync(sid);
  fetch('/api/harness/todo_list?sid=' + encodeURIComponent(sid))
    .then((r) => r.json())
    .then((j) => {
      if (!g.live(mine) || _HG.sid !== sid) return;
      _applyTodos(j);
    })
    .catch(() => { if (g.live(mine) && _HG.sid === sid) _HG.taskTodos = _todoFail(''); });
}

/** 这一趟没取到：手里已有上一份清单就留着它、标上出错（界面上写明是旧的）；一份都没有就只记出错。 */
function _todoFail(msg) {
  const prev = _HG.taskTodos;
  const err = String(msg || '读取失败');
  return (prev && Array.isArray(prev.items)) ? { items: prev.items, err } : { err };
}

/** 回合结束：面板在场就再取一次（待办多半是这一回合里改的）。不在场不取——没人看着，下次打开面板时会拉。 */
function taskTurnEnd() {
  if (_T.sc && _T.sc.isConnected) taskPull();
}

/** 子智能体与后台任务此刻的样子（组件每拍按 now 来要）：档案一链一行、运行中在前；回放档的 rid 在这里发号（幂等）。
 *  停得了的清单随注册表同步带来（_HG.stopHandles）。 */
function agentsView(now) {
  const d = _HG.dyn || {};
  const rows = agentRows(_HG.agents || {}, d.agentsRpl || [], (a) => {
    if (!a.rid) a.rid = 'rpl' + ((_HG.rplSeq = (_HG.rplSeq || 0) + 1));
  }).map((r) => agentRowView(r, now, _AGENT_LABEL));
  const jobs = jobsView(_hgBgShells(_HG.sid), now, _HG.stopHandles);
  return { rows, meta: subMeta(rows), jobs, ticking: rows.some((r) => r.st === 'run') || jobs.some((j) => j.t0 > 0) };
}

function _toggle(which) {
  const ui = _HG.taskUi;
  // 整个换一份：界面状态里的对象就地改了，仓库判它没变，组件不重画
  _HG.taskUi = Object.assign({}, ui, which === 'sub' ? { subMore: !ui.subMore } : { todoMore: !ui.todoMore });
}

function _openTodo(content) {
  const ui = _HG.taskUi;
  _HG.taskUi = Object.assign({}, ui, { open: ui.open === content ? '' : content });
}

export { taskMount, taskOpen, taskPull, taskTurnEnd };
