// harness teampanel.js —— Agent Teams：任务管理面板的数据与生命周期、标题行成员 tab 条的数据、输入卡上的团队开关
//
// 成员是独立的会话（共享任务板由负责人与成员的工具去改），所以前端只做四件事：
//   · 标题行的成员 tab 条（composer/topbar.jsx 的 TeamTabs 画）：负责人与它的成员各一个 tab，点谁切到谁的会话；
//   · 右分屏的「任务管理」伪 tab（只读）：成员树 / 共享任务板 / 后台任务 / 最近动态——画法在 teampane/pane.jsx，
//     这里只管建伪 tab、轮询数据、量尺寸（拖动平移、缩放、成员树的主干高度）；
//   · 输入卡：负责人会话上有团队开关；成员会话整卡置灰（成员由负责人派活，用户要
//     交代事情回负责人的会话说——后端 /send 与 /queue 对成员会话同样拒收，前端的
//     发送 / 重发 / 排队入口也各拦一次，见 chatctl.sendRefusedByTeam）；
//   · 左栏会话列表不列成员会话（composer/side-model.js 的 sideGroups）；
//   · 面板头上的「编队」按钮：打开岗位表的配置弹窗（teamroster.js——编队的读写请求都
//     在那边，面板自己对任务板仍然只读）。
//
// 数据只有两个来源：/api/harness/sessions（10 秒一轮）里的 team / team_locked / team_root /
// team_name，够画 tab 条、判断当前会话的身份、显示开关；/api/harness/team/overview?sid=（面板
// 在场时 2 秒一轮）给成员运行态、任务板、后台命令、编队里各岗位的就位情况。面板不在场时
// 不发这个请求。
//
// 接进分屏的做法与 AI 浏览器一致（ai-browser.js）：伪 tab 的内容与生命周期在这里，
// subpane.js 只管档位键、tab 条画法、切回会话时按登记重建（_subPseudoOnRebuild）。
//
// 本模块顶层只声明、不调用：harness 域内模块互相 import 成网，顶层调用别的模块会撞上
// 模块求值顺序（对方的 const 还没初始化）。登记与布线都在 teamMount 里，由 main.js 的
// buildClaudeHarnessTab 在面板 DOM 就位后调。
import { _ddConfirm } from '../core/dialog.js';
import { dragable } from '../core/drag.js';
import { poller } from '../core/poll.js';
import { raf } from '../core/raf.js';
import { timeout } from '../core/timers.js';
import { showBanner } from '../core/util.js';
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { _HG } from './base.js';
import { _hgInput, _hgWrap, _subBodyEl, _subPaneEl } from './state.js';
import { _SUB_TEAM, _sub, _subActivate, _subPseudoOnRebuild, _subShow, _subTabsPaint } from './subpane.js';
import { refreshSessions, switchTo } from './sessions.js';
import { openTeamRoster } from './teamroster.js';
import { mergeOverview, shouldAutoOpen, teamOf, teamTabs } from './teampane/model.js';
import { TeamPane } from './teampane/pane.js';
import { clockStore, teamStore, viewStore } from './teampane/store.js';

const POLL_MS = 2000;          // 面板在场时的轮询间隔
const POLL_TIMEOUT_MS = 8000;  // 一次面板请求最多等多久（后端请求看门狗 15 秒才打断）
const _MODE = '/api/harness/team/mode';
const TEAM_ON_TIP = '团队：开。这个会话可以派成员、用共享任务板。点一下关闭（有成员在干活会先问你）';
const TEAM_OFF_TIP = '团队：关。这个会话不派成员、任务板工具停用。点一下开启（任务板保留）';

const _T = {
  dom: null,                   // 标题行 tab 条的槽 / 标题行 / 输入卡
  root: '',                    // 当前会话所属团队的负责人 sid
  sc: null, react: null, ac: null, el: {},   // 面板这一代：伪 tab 的容器、React 根、销毁信号、视图与成员树的节点
  poll: null,                  // 面板的轮询器（在跑时才有）
  tx: 0, ty: 0, touched: false,   // 成员树的平移量；用户动过视图（拖、缩放）就不再自动适配
  auto: {},                    // 负责人 sid -> 已经因为它的新成员自动展开过面板
  autoOff: {},                 // 负责人 sid -> 用户亲手关过这个团队的面板：不再自动弹
  switching: false,            // 团队开关的上一次请求还没回
  bootAt: 0,                   // 这次页面加载的时刻：晚于它创建的成员才算「新派的」
  reopen: false,               // 面板刚因为切会话被清掉，而且清掉那一刻它正被看着（见 _stopPoll）
  visAc: null,                 // 挂在 document 上的「回到前台」监听的销毁信号：重建时先作废上一次的，不叠着挂
  sig: ''                      // 标题行成员 tab 条与成员说明上一次写进界面状态时的签名：没变不换
};

// ---- 入口：布线、标题行 tab 条的数据、输入卡 ----

/** main.js 的 buildClaudeHarnessTab 在面板 DOM 就位后调：记下容器、布线、登记伪 tab 的重建。 */
function teamMount() {
  _stopPoll();
  const w = _hgWrap;
  if (!w) { _T.dom = null; return; }
  const d = {
    mtabs: w.querySelector('[data-hg-mtabs]'),
    top: w.querySelector('.hg-top'),
    card: w.querySelector('.hg-input-card')
  };
  if (!d.mtabs || !d.top || !d.card) { _T.dom = null; return; }
  _T.dom = d;
  _T.bootAt = Date.now();
  _T.auto = {};
  _T.autoOff = {};
  // 页面从后台回来（窗口最小化过、切到别的窗口过）：轮询在不可见时是停的，回来立刻补一拍。
  // 对话页关掉再开时本函数会再跑一遍：先作废上一次挂的，别在 document 上叠着挂
  if (_T.visAc) _T.visAc.abort();
  _T.visAc = new AbortController();
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && _T.sc && _paneShown() && _T.poll) _T.poll.poke();
  }, { signal: _T.visAc.signal });
  _subPseudoOnRebuild(_SUB_TEAM, _restore);
  teamPaint(true);
}

/** 按会话列表（内存）算标题行成员 tab 条与输入卡成员说明的数据，交进界面状态。switchTo 中途调（fromSwitch=true：
 *  这一刻不做「有了新成员就自动展开面板」——窗格正处在清场与重建之间；但看着面板
 *  切到同一个团队的另一个会话时，面板跟过去）。轮询回来也调。纯内存、不发请求。 */
function teamPaint(fromSwitch) {
  const d = _T.dom;
  if (!d) return;
  const t = teamOf(_HG.sessions, _HG.sid);
  // 看着任务管理面板时点标题行的成员 tab（切到同团队的另一个会话）：切会话会把分屏
  // 清场，而「侧边恢复」是按会话记忆的，新会话没有记忆——那就在这里把它带过去
  const follow = !!(fromSwitch && _T.reopen && t.root === _T.root);
  _T.reopen = false;
  // 任务号每块板各自从 task-1 起编：展开状态不带去别的团队
  if (_T.root !== t.root) teamStore.set({ open: {} });
  _T.root = t.root;
  // 标题行的成员 tab 条与输入卡头的成员说明由组件按界面状态画（composer/topbar.jsx 的 TeamTabs、upper.jsx 的 Head），
  // 这里只算数据、交进仓库。tab 条每次都是现算的一列新对象：按签名比，没变不换（换了仓库就通知、组件就重画）
  const member = t.role === 'member';
  const tabs = teamTabs(t).map((x) => Object.assign({}, x, { on: x.sid === _HG.sid }));
  const tag = member ? { name: (t.cur && (t.cur.team_name || t.cur.title)) || '',
                        archetype: (t.cur && t.cur.team_archetype) || '',
                        lead: (t.leadItem && t.leadItem.title) || '' } : null;
  const sig = tabs.map((x) => [x.sid, x.label, x.tip, x.dot, x.lead ? 1 : 0, x.on ? 1 : 0].join('\u0001')).join('\u0002') +
              '\u0003' + (tag ? [tag.name, tag.archetype, tag.lead].join('\u0001') : '');
  if (_T.sig !== sig) {
    _T.sig = sig;
    _HG.teamTabs = tabs;
    _HG.memberTag = tag;
  }
  d.top.classList.toggle('has-team', tabs.length > 0);
  d.mtabs.style.display = tabs.length ? '' : 'none';

  d.card.classList.toggle('hg-team-member', member);
  if (_hgInput) _hgInput.disabled = member;
  // 发送键按「是不是成员会话、忙不忙」派生（composer/foot.jsx）：成员干活时它是「停止」，照常可用；
  // 不忙时它是发送、发不出去，置灰并让辅助技术听到。真正拦在 chatctl.sendRefusedByTeam
  _HG.teamMember = member;
  // 团队开关按钮怎么画看 _HG.teamBtn（composer/foot.jsx）：负责人会话上有；这个会话自己把团队关了的，切回去也留着。
  // 内容没变就不写：写一次仓库就通知一次，底部那一行与面板的头跟着白重画（轮询每两秒调一次这里）
  const btn = (t.role === 'lead' || t.off) ? { off: !!t.off, tip: t.off ? TEAM_OFF_TIP : TEAM_ON_TIP } : null;
  const was = _HG.teamBtn;
  if (!was !== !btn || (btn && was && (btn.off !== was.off || btn.tip !== was.tip))) _HG.teamBtn = btn;

  if (follow) { _T.auto[t.root] = true; teamOpen(); return; }

  // 有了新成员就自动展开一次任务管理（判据见 shouldAutoOpen）；不在切会话的那一步做
  if (!fromSwitch && shouldAutoOpen(t, _T.auto, _T.autoOff, _T.bootAt)) {
    _T.auto[t.root] = true;
    teamOpen();
  }
}

// ---- 团队开关 ----

/** 输入卡 / 面板头上的团队开关。关的时候有成员在干活，后端回 409 要确认：确认后带
 *  force 再发一次。开关是启动参数，空闲的活进程由后端立刻换新、忙的下一条消息前换。 */
/** 成员说明上「回负责人」的入口：输入卡头里那颗按钮，点击经 composerMount 交进来。 */
function teamBack() {
  if (_T.root) switchTo(_T.root);
}

async function teamToggle() {
  const sid = _HG.sid;
  if (!sid) { showBanner('先发一条消息，有了会话再切换团队', 2500); return; }
  let t = teamOf(_HG.sessions, sid);
  if (!t.cur) { await refreshSessions(); t = teamOf(_HG.sessions, sid); }
  if (!t.cur || t.role === 'member') { showBanner('团队开关在负责人的会话上', 2500); return; }
  if (t.cur.team_locked) { showBanner('这个会话不能开团队', 2500); return; }
  if (_T.switching) return;                  // 上一次还没回：连点不重复发（开、关都算）
  _T.switching = true;
  try {
    if (t.off) return await _mode(sid, true);
    let j = null;
    try {
      const r = await fetch(_MODE, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                     body: JSON.stringify({ sid, on: false }) });
      j = await r.json();
    } catch (_) { j = null; }
    if (j && j.confirm) {
      const yes = await _ddConfirm('关闭团队', (j.err || '') +
        '\n\n关闭后：成员的进程被中断；任务板与成员登记都保留，重新打开后还在。', '关闭并中断');
      if (!yes) return;
      return await _mode(sid, false, true);
    }
    return await _afterMode(j, false);
  } finally {
    _T.switching = false;
  }
}

async function _mode(sid, on, force) {
  let j = null;
  try {
    const r = await fetch(_MODE, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                   body: JSON.stringify(force ? { sid, on, force: true } : { sid, on }) });
    j = await r.json();
  } catch (_) { j = null; }
  return _afterMode(j, on);
}

async function _afterMode(j, on) {
  if (!j || !j.ok) {
    showBanner((j && j.err) || '团队开关切换失败：网络或服务错误', 4000, true);
    return;
  }
  showBanner(on ? '团队已开启：这个会话可以派成员、用共享任务板了'
                : '团队已关闭：任务板保留，重新打开后还在', 3500);
  if (!on && j.stopped && j.stopped.length)
    showBanner('已停止：' + j.stopped.join('、'), 4000, true);
  await refreshSessions();
  teamPaint(true);
}

// ---- 任务管理面板（分屏伪 tab）----

// 面板组件经这一个对象找宿主：点了之后做什么、视图的节点交过来。模块级常量——组件按引用认它，只在挂载时交一次
const PANE_ON = {
  switch: () => teamToggle(),
  roster: () => openTeamRoster(),
  stop: (sid, name) => _stopMember(sid, name),
  open: (sid) => { if (sid !== _HG.sid) switchTo(sid); },
  mount: (view, tree) => _viewMounted(view, tree),
  unmount: () => _viewUnmounted(),
  treeChanged: () => _treeChanged(),
  zoom: (delta, cx, cy) => _zoom(delta, cx, cy),
  zoomReset: () => _zoomReset(),
  layout: () => _layoutToggle(),
};

/** 打开任务管理：建（或认回）伪 tab、展开窗格、激活、开始轮询。 */
function teamOpen() {
  if (!_ensurePane()) return;
  // 第二个参数（用户动作）不传：切回会话要不要恢复侧边，看的是切走那一刻窗格开没开
  // （subpane._subReset 记），这次展开也算开着
  _subShow(_SUB_TEAM, false);
  _sub.manual = true;          // 在看的面板回合终结不自动收（subpane._subEnd）
  _subActivate(_SUB_TEAM);
  _startPoll();
  // 刚展开：这一刻布局刚稳定，等下一帧再适配一次（同步适配量到的是展开前的尺寸）
  if (_T.ac) raf(() => _fit(), _T.ac.signal);
}

/** 切回会话时侧边恢复（subpane._subRestoreForSession 按登记调用）。返回面板现在在不在。 */
function _restore() {
  if (!_ensurePane()) return false;
  _startPoll();
  return true;
}

function _ensurePane() {
  const sub = _sub, body = _subBodyEl;
  if (!sub || !body) return false;                 // AI 会话页不在
  const old = sub.tabs[_SUB_TEAM];
  if (old && old.sc && old.sc.isConnected) return true;
  const sc = document.createElement('div');
  sc.className = 'hg-sub-msgs hg-team-pane';
  sc.dataset.tid = _SUB_TEAM;
  sub.tabs[_SUB_TEAM] = { label: '任务管理', type: _SUB_TEAM,
    desc: 'Agent Teams：成员、共享任务板、后台任务（任务板只读，成员可中断）', sc,
    run: false, err: false, replay: false, model: '', _userOpened: true, pseudo: true,
    onDestroy: _stopPoll };
  if (sub.order.indexOf(_SUB_TEAM) < 0) sub.order.push(_SUB_TEAM);
  body.appendChild(sc);
  // 不夺焦的 tab 必须显式隐藏（subpane._subDynEnsure 同款教训：漏设会与激活 tab 平分 body 高度）
  if (sub.active !== _SUB_TEAM) sc.style.display = 'none';
  // 面板这一代的销毁信号：关页签、切会话清场即作废——轮询、时钟、拖动、滚轮、尺寸观察全挂在它上面
  _T.sc = sc;
  _T.ac = new AbortController();
  const root = createRoot(sc);
  // 初次挂载同步做（同 composer/host.js）：交给调度器的话，成员树的尺寸要等它渲染完才量得到，适配会晚一拍
  flushSync(() => root.render(createElement(TeamPane,
    { store: teamStore, clock: clockStore, view: viewStore, on: PANE_ON })));
  _T.react = root;
  _subTabsPaint();
  return true;
}

/** 面板 tab 被关（subpane._subDrop）或切会话清场（_subReset）时调：停轮询、卸根、作废这一代的信号。 */
function _stopPoll() {
  // 清场那一刻面板正被看着：记下来。只有切会话那条路随后（同一个同步段里）会调
  // teamPaint(true) 来消费它；关 tab 那条路没人消费，下一个宏任务就作废
  _T.reopen = _paneShown() && _sub.active === _SUB_TEAM;
  if (_T.reopen) timeout(() => { _T.reopen = false; }, 0);
  // 是谁销毁了面板，在这里就分得清：切会话清场（subpane._subReset，它调 onDestroy 的
  // 期间 _sub.resetting 为真）不算用户关过；其余来路——用户亲手关页签、关掉整个对话页——
  // 记成「这个团队的面板用户不想让它自己弹了」。当场记，不等后面的 teamPaint 来结算：
  // 关了页签赶在下一次列表刷新之前切会话的话，那种结算会被切会话这一步冲掉
  if (!_sub.resetting && _T.root) _T.autoOff[_T.root] = true;
  if (_T.poll) { _T.poll.stop(); _T.poll = null; }   // 在途那一拍从此作废：它回来时不许动新面板的状态
  if (_T.ac) { _T.ac.abort(); _T.ac = null; }        // 时钟、拖动、滚轮、尺寸观察随它全停
  if (_T.react) { const r = _T.react; _T.react = null; try { r.unmount(); } catch (_) {} }
  _T.sc = null; _T.el = {};
  teamStore.set({ data: null, errAt: 0, errText: '' });
  viewStore.set({ scale: 1, layout: 'tree' });
  _T.tx = 0; _T.ty = 0; _T.touched = false;
}

function _paneShown() {
  const p = _subPaneEl, sc = _T.sc;
  return !!(p && sc && sc.isConnected && p.style.display !== 'none' && sc.style.display !== 'none');
}

function _startPoll() {
  if (_T.poll) { _T.poll.poke(); return; }           // 已在跑：立刻补一拍
  const s = teamStore.get();
  // 页面不可见（窗口最小化、被切到后台）、面板藏着时不轮询：没人看着；回到前台、面板露出来时补一拍。
  // 手里没数据、或者上一拍没读到时第一拍立刻发；有数据的先等一个间隔
  _T.poll = poller((live) => _poll(live), {
    ms: POLL_MS,
    immediate: !s.data || !!s.errAt,
    visible: () => _paneShown() && !document.hidden,
    maxWait: POLL_TIMEOUT_MS,
    signal: _T.ac.signal,
  });
}

/** 拉一次面板数据。面板只读；请求带当前会话的 sid，后端自己认它属于哪块板。
 *  在途不叠、等超时的那一拍作废归轮询器；这一拍回来还作不作数看 live()。 */
async function _poll(live) {
  const sid = _HG.sid;
  if (!sid) { teamStore.set({ data: null, errAt: 0, errText: '' }); return; }
  let j = null, err = '';
  try {
    const r = await fetch('/api/harness/team/overview?sid=' + encodeURIComponent(sid));
    j = await r.json();
    if (!j || !j.ok) { err = (j && j.err) || ''; j = null; }
  } catch (_) { j = null; }
  if (!live() || _HG.sid !== sid) return;     // 这一拍已作废（面板重建过、等超时了），或等待期间切走了
  const prev = teamStore.get().data;
  teamStore.set({ data: j ? mergeOverview(prev, j) : null, errAt: j ? 0 : Date.now(), errText: j ? '' : err });
  teamPaint(true);
}

// ---- 量尺寸：平移、缩放、主干、适配 ----

/** 组件把视图与成员树的节点交过来（提交之后、绘制之前）：挂拖动、滚轮缩放、尺寸观察。 */
function _viewMounted(view, tree) {
  _T.el.view = view; _T.el.tree = tree;
  const signal = _T.ac.signal;
  // 面板从隐藏变可见（切 tab / 展开窗格）时成员树的连线要重算：隐藏时量不到尺寸；
  // 视图尺寸变了（拖分隔条 / 窗口大小变了）也重新适配一次
  if (typeof ResizeObserver !== 'undefined') {
    const ro = new ResizeObserver(() => { _fit(); _trunks(); });
    ro.observe(view);
    signal.addEventListener('abort', () => ro.disconnect(), { once: true });
  }
  view.addEventListener('wheel', _onWheel, { passive: false, signal });
  // 拖动器返回的是解绑函数：挂成销毁信号的监听，信号作废时连拖动器的监听一起摘
  signal.addEventListener('abort', dragable(view, _treeDrag(view, signal)), { once: true });
  _apply();
}

/** 成员树画布的拖动（平移）。单独成一个函数是为了能直接配真的拖动器测（tests/js/team-panel.test.mjs）。 */
function _treeDrag(view, signal) {
  let drag = null;           // 进行中的那一次拖动：按下点与按下时的平移量
  return {
    movedPx: 5,
    // 卡片靠点击（组件自己的 onClick）：指针捕获会把点击的目标改成画布本身，卡片就点不到了，必须关
    capture: false,
    start(e) { drag = { x0: e.clientX, y0: e.clientY, tx0: _T.tx, ty0: _T.ty }; },
    move(e) {
      view.classList.add('dragging');
      _T.tx = drag.tx0 + (e.clientX - drag.x0); _T.ty = drag.ty0 + (e.clientY - drag.y0);
      _T.touched = true;
      _apply(false);
    },
    end(e, moved) {
      view.classList.remove('dragging');
      // 拖过就把紧随其后的那一次 click 吞掉（鼠标在卡片上松开时浏览器还会补一次 click）
      if (moved) view.addEventListener('click', _swallow, { capture: true, once: true, signal });
    },
    signal,
  };
}

function _viewUnmounted() {
  _T.el.view = null; _T.el.tree = null;
}

/** 树里有哪些卡变了（组件提交之后说一声）：重算主干；成员多到放不下就同步缩到放得下——这里直接读布局
 *  （树变了才有一次），不等帧，窗口在后台时帧不来、适配会一直悬着。没动过视图的下一帧再适配一次。 */
function _treeChanged() {
  _trunks();
  _fit();
  if (!_T.touched && _T.ac) raf(() => _fit(), _T.ac.signal);
}

function _apply(withTrunks) {
  const el = _T.el;
  if (!el.tree) return;
  el.tree.style.transform = 'translate(' + _T.tx + 'px, ' + _T.ty + 'px) scale(' + viewStore.get().scale + ')';
  if (withTrunks !== false) _trunks();
}

/** 成员树的主干高度：从负责人卡中心到下一个成员卡中心。量的是变换之后的坐标，所以
    要除回缩放。面板隐藏时量到的全是 0，那时不算。 */
function _trunks() {
  const el = _T.el;
  if (!el.view || !el.tree || !el.view.clientWidth) return;
  el.tree.querySelectorAll('.hg-team-kids').forEach(ul => {
    const cards = Array.prototype.map.call(ul.children, li => li.querySelector(':scope > .hg-team-card'))
      .filter(Boolean);
    if (!cards.length) return;
    const ur = ul.getBoundingClientRect();
    const nr = cards[cards.length - 1].getBoundingClientRect();
    const h = ((nr.top + nr.height / 2) - ur.top) / viewStore.get().scale;
    if (h > 0) ul.style.setProperty('--hg-team-trunk', (h + 2).toFixed(1) + 'px');
  });
}

/** 用户没动过视图（没拖、没缩放）时，成员多到放不下就整棵缩到放得下——高度和宽度
 *  都看（分屏很窄时卡片右边会被裁掉）；动过就尊重用户。 */
function _fit() {
  const el = _T.el;
  if (!el.view || !_paneShown() || viewStore.get().layout !== 'tree' || _T.touched) return;
  const availH = el.view.clientHeight - 24;
  const availW = el.view.clientWidth - 32;      // 树从左边 16px 起，右边也留 16px
  const h = el.tree.offsetHeight, w = el.tree.offsetWidth;
  if (availH <= 0 || availW <= 0 || !h || !w) return;
  const k = Math.min(1, availH / h, availW / w);
  if (k >= 1) return;
  viewStore.set({ scale: Math.max(0.5, k) });
  _T.tx = 8; _T.ty = 8;
  _apply();
}

// ---- 面板上的操作 ----

async function _stopMember(sid, name) {
  const yes = await _ddConfirm('中断成员', '「' + name + '」正在干活，确定中断？\n' +
    '它名下的任务还在它名下（进行中），之后可以让负责人用 team_send 让它接着做。', '中断');
  if (!yes) return;
  let j = null;
  try {
    const r = await fetch('/api/harness/interrupt', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                      body: JSON.stringify({ sid }) });
    j = await r.json();
  } catch (_) { j = null; }
  if (!j || !j.ok) showBanner((j && j.err) || '中断失败：网络或服务错误', 3000, true);
  if (_T.poll) _T.poll.poke();      // 中断之后立刻补一拍：成员的状态要马上跟上，不等下一个两秒
}

function _zoom(delta, cx, cy) {
  const view = _T.el.view;
  if (!view) return;
  const scale = viewStore.get().scale;
  const next = Math.min(2, Math.max(0.5, Math.round((scale + delta) * 100) / 100));
  if (next === scale) return;
  const r = view.getBoundingClientRect();
  const px = cx === undefined ? r.width / 2 : cx - r.left;
  const py = cy === undefined ? r.height / 2 : cy - r.top;
  _T.tx = px - (px - _T.tx) * (next / scale);
  _T.ty = py - (py - _T.ty) * (next / scale);
  _T.touched = true;
  viewStore.set({ scale: next });
  _apply();
}

function _zoomReset() {
  _T.tx = 0; _T.ty = 0; _T.touched = true;
  viewStore.set({ scale: 1 });
  _apply();
}

function _layoutToggle() {
  _T.tx = 0; _T.ty = 0; _T.touched = false;
  viewStore.set({ layout: viewStore.get().layout === 'tree' ? 'flat' : 'tree', scale: 1 });
  // 布局类名要等组件提交：下一帧再适配
  if (_T.ac) raf(() => _fit(), _T.ac.signal);
}

function _onWheel(e) {
  // 滚轮照常滚动面板（任务板、动态都在成员树下面，鼠标停在树上滚是很常见的）；
  // Ctrl/⌘ + 滚轮才缩放（触控板的捏合手势也带 ctrlKey）。不放行的话滚轮会把
  // 「想往下看任务板」拦成缩放
  if (!(e.ctrlKey || e.metaKey)) return;
  e.preventDefault();
  _zoom(e.deltaY > 0 ? -0.1 : 0.1, e.clientX, e.clientY);
}

function _swallow(e) { e.stopPropagation(); e.preventDefault(); }

export { teamBack, teamMount, teamOf, teamOpen, teamPaint, teamToggle };
