/* v4main —— v4 归一管线主接线器。
 *
 * 接线点：
 *   sessions.js switchTo  → 清场块后 v4Switch(sid) 全权接管（snapshot 整建
 *                           + delta 增量；不再 openSSE/histFetch/_histRender）。
 *                           新画法的主窗先只拿尾部一窗当首屏（照 ZCode 的 60 行），
 *                           更早的由视图往上翻时一页一页取（v4store 的 loadOlder）
 *   chatctl.js dispatch   → body 带 cmd（uuid）+ store.markPending（2s 投影
 *                           静默自动重订阅恢复——绝不重放/伪造消息行）
 *   subpane 子窗格        → v4SubOpen(el, agentKey)：子会话独立 store（同管线
 *                           delta 直推，不再轮询全量重建）。窗格里是同一套会话流
 *
 * 没有开关（用户拍板「V4 唯一基准，不允许存在开关」）：?v4=0 / localStorage hg_v4 /
 * 服务端 __HG_V4__ 注入等回退通道不存在。
 *
 * 画法只有一种：React 组件树（flow/convhost.js）（用户拍板「全落地，不留回退」）。根元素上的 data-flow 是
 * 会话流样式的作用域，跟着会话走。
 */
import { esc } from '../core/util.js';
import { refreshSidebar } from '../term/sidebar.js';
import { _hgAskDockEl, _hgConn, _hgCwdEl, _hgFlow, _hgInput, _hgQ, _hgRailEl, _hgScrollBottom, _hgTitleEl } from './state.js';
import { _HG } from './base.js';
import { _hgAskDismiss, _hgAskDockRestore } from './ask-md.js';
import { setBusy } from './fx.js';
import { V4Store } from './v4store.js';
import { mountConversation } from './flow/convhost.js';
import { closeAgent, fileRunning, resumeAgent } from './flow/agentfile.js';
import { actOf, actState, addReplay, settledOf, todosOf, turnResult } from './flow/ledger.js';
import { createNoteLog } from './flow/notelog.js';
import { _hgAg, _hgRegSync, notifyAgentFiles, setAgentFileSink } from './registry.js';
import { _hgActDone, _hgActPush, _hgAgentsSweep, _hgDyn, _hgTurnEnd, _subReopen, agentHost, renderSideStatus } from './panel.js';
import { _peerDesc, renderQueue, showWelcome } from './sessions.js';
import { renderList } from './chatctl.js';
import { _hgSaveCwd, permChipLabel, projChipLabel, thinkChipLabel } from './chips.js';

  // 子代理的档案：会话流的宿主把帧里子代理的起跑与终态交过来，落到档案、重画胶囊与侧栏（数据怎么落在
  // flow/agentfile.js，动档案表与窗格的入口由面板那一侧给，见 panel.js 的 agentHost）。子窗格的宿主问档案也走这儿
  var _files = null;
  function agentFiles() { return _files || (_files = agentHost()); }
  var agentHooks = {
    agentRunning: function (row) {
      try { if (fileRunning(row, agentFiles())) agentFiles().paint(); } catch (e) { console.error('[flow] 子代理起跑的档案出错', e); }
    },
    agentFinal: function (f) {
      try {
        if (!closeAgent(f, agentFiles())) return;
        agentFiles().paint();
        notifyAgentFiles();
        // 子投影的尾段丢了的话它的窗格永远显示在跑：把主窗的终态直接告诉它
        v4SubNotify(f.aid, f.err, f.summary, f.stopped);
      } catch (e) { console.error('[flow] 子代理终态的档案出错', e); }
    },
    agentModel: function (agent, model) {
      // 只写给已有档案的：建档案不归这一处
      try {
        var a = _hgAg(agent);
        if (a && a.model !== model) a.model = model;
      } catch (e) {}
    },
    agentInfo: function (agent) {
      try {
        var a = _hgAg(agent);
        return a ? { running: !a.done, result: a.result || '' } : null;
      } catch (e) { return null; }
    },
    // 档案里已经结束的子代理，按它们在投影里的身份键列出来：有代理号的用代理号，没有的退回调用号
    agentSettled: function () {
      try { return settledOf(_HG.agents, function (a, k) { return a.taskId || a.agentId || k; }); }
      catch (e) { return null; }
    },
    // 子投影里对应的那一行到了：主代理之前告知的那条来向消息销账（账见下）
    noteTaken: function (agent, text) { v4SubNoteTaken(agent, text); }
  };

  // 会话流的宿主只认投影，不认识会话页的其它模块：它要用到的几个入口在这里接上
  function flowHooks() {
    return Object.assign({}, agentHooks, {
      regSync: function (sid) { try { _hgRegSync(sid); } catch (e) {} },
      openAgent: function (key) { try { _subReopen(key); } catch (e) {} },
      // 贴底与粘底标志是会话页公共的（main.js 装的 _hgScrollBottom、scroll 监听维护的 stickBtm）；宿主在里头换成
      // 自己跟着底部走的那一个（flow/follow.js）
      scrollBottom: _hgScrollBottom,
      // 导轨的容器：宿主自己往里面画刻度
      railEl: (typeof _hgRailEl !== 'undefined') ? _hgRailEl : null,
      follow: function (on) { _HG.stickBtm = !!on; },
      following: function () { return _HG.stickBtm !== false; },
      // 档案整份换过之后要重新对一遍「谁已经结束」：注册表的登记口只有会话流的宿主在用
      watchFiles: function (fn) { return setAgentFileSink(fn); },
      // 快照（或往前取到的一页）里带着的派生账：子智能体目录的回放档、待办清单。added 给了就是并进来的那几行
      replay: function (rows, added) {
        try {
          var d = _hgDyn();
          if (!added) d.agentsRpl = [];
          for (var i = 0; i < rows.length; i++) addReplay(d.agentsRpl, rows[i], _peerDesc);
          // 更早的页里也有清单，可它是更早的那一份：以最后一条为准
          if (!_HG.todos) _HG.todos = todosOf(rows);
          renderSideStatus();
        } catch (e) { console.error('[flow] 回放档记账出错', e); }
      },
      // AI 刚更新了待办清单：待办区照这一份重画
      todoList: function (list) {
        try { _HG.todos = list; renderSideStatus(); } catch (e) { console.error('[flow] 待办清单记账出错', e); }
      },
      toolOpened: function (row) {
        try {
          var files = agentFiles();
          if (row.tool === 'SendMessage') {
            if (resumeAgent(row, files)) { notifyAgentFiles(); files.paint(); }
          } else if (row.tool === 'Task' || row.tool === 'Agent') {
            // 派出去的那段话进它的窗格：窗格开着就立刻显示，没开的等它开了再冲
            files.userQueue(row.tid, String((row.input && (row.input.prompt || row.input.description)) || ''));
          }
          var it = actOf(row, Date.now());
          if (it) _hgActPush(it);
        } catch (e) { console.error('[flow] 工具起跑的记账出错', e); }
      },
      toolClosed: function (row) {
        try { if (row.tid) _hgActDone(row.tid, actState(row)); } catch (e) {}
      },
      turnEnd: function (row, rows) {
        try {
          // 本地停止标记只在同一个会话里作数
          var r = turnResult(row, rows, _HG._stopLocalSid === _HG.sid ? _HG._stopLocalAt : 0);
          // 点「停止」的那一刻本地已经记过一笔；一行工作都没有的空回合也不进回合历史——被停的空回合例外，
          // 那是用户看得见的一次停止
          if (r.skip || (r.empty && !r.stopped)) return;
          _hgTurnEnd(r.st, r.durMs);
        } catch (e) {}
      },
      // 会话结束或被打断（流里的痕迹行到了）：与点「停止」的本地收尾同一套（chatctl.js 的 stopGen）
      turnAbort: function (row) {
        try {
          var open = _hgAskDockEl && _hgAskDockEl.querySelector('.h-ask:not(.done)');
          if (open) _hgAskDismiss(open, row.mkind === 'interrupted' ? '已随会话中断失效' : '已随会话结束失效');
        } catch (e) {}
        try { _hgAgentsSweep(true); } catch (e) {}
        try { setBusy(false); } catch (e) {}
      }
    });
  }

  // ---- 主窗 store/render 单例 ----------------------------------------------

  var FIRST_SCREEN_ROWS = 60;     // 首屏只给尾部这么多行（照 ZCode），更早的往上翻时再取
  var _cur = null;      // {sid, store, render}

  function v4Switch(sid, keepInput, cwdHint) {
    v4Close();
    if (!sid) {
      // switchTo(null) 的新建路径在此早退，sessions.js 里清 flow/welcome/
      // 标题/聚焦的 UI 块会被跳过（用户实测「新建会话点不开了」）。新建
      // 场景 v4 无 store 可建，这里补齐该 UI 块（函数为跨 script 顶层声明，
      // typeof 守卫沿全局链可达）
      if (typeof _hgFlow !== 'undefined' && _hgFlow) {
        try { _hgFlow.innerHTML = ''; } catch (e) {}
        try { _hgAskDockRestore(''); } catch (e) {}
        try { showWelcome(); } catch (e) {}
      }
      if (typeof _hgTitleEl !== 'undefined' && _hgTitleEl) _hgTitleEl.textContent = '新会话';
      if (typeof _hgCwdEl !== 'undefined' && _hgCwdEl) _hgCwdEl.textContent = '';
      try { renderList(); } catch (e) {}
      try { renderQueue(); } catch (e) {}
      // 导轨跟着会话走：没有会话就没有刻度（宿主已卸，容器里留着的是上一场会话的）
      _HG.railItems = null;
      if (typeof _hgRailEl !== 'undefined' && _hgRailEl) {
        _hgRailEl.classList.remove('show');
        _hgRailEl.innerHTML = '';
      }
      if (typeof _hgInput !== 'undefined' && _hgInput) _hgInput.focus();
      return;
    }
    var flow = (typeof _hgFlow !== 'undefined') ? _hgFlow : null;
    if (!flow) return;
    // connect 前先失效旧导轨——旧刻度+旧 railItems 在
    // 重建完成前是「可见但点了必失联」的窗口期，先撤下避免误导点击
    _HG.railItems = null;
    if (typeof _hgRailEl !== 'undefined' && _hgRailEl) {
      _hgRailEl.classList.remove('show');
      _hgRailEl.innerHTML = '';
    }
    var store = new V4Store(sid, 'main', { tail: FIRST_SCREEN_ROWS });
    // 会话流样式的作用域要赶在首帧快照之前：冷连接的本地垫片在 connect() 里同步到达
    document.documentElement.setAttribute('data-flow', 'on');
    var render = mountConversation(store, flow, flowHooks());
    _cur = { sid: sid, store: store, render: render };
    _HG.v4Cur = _cur;
    store.connect();
    // 兼容旧链路的状态账（部分基元读这些字段）
    _HG.sid = sid;
    // switchTo 公共尾巴（标头/模型/cwd/列表）被 v4 分流短路——此处补齐
    v4PaintHeader(sid, keepInput, cwdHint);
  }

  function v4PaintHeader(sid, keepInput, cwdHint) {
    var meta = null;
    for (var i = 0; i < (_HG.sessions || []).length; i++)
      if (_HG.sessions[i] && _HG.sessions[i].sid === sid) { meta = _HG.sessions[i]; break; }
    var title = (meta && meta.title) || '会话';
    try {
      if (typeof _hgTitleEl !== 'undefined' && _hgTitleEl) _hgTitleEl.textContent = title;
      if (typeof _hgConn !== 'undefined' && _hgConn) {
        _hgConn.meta.label = title;
        _hgConn.meta.cwd = (meta && meta.cwd) || '';
        var lb = _hgConn.tab && _hgConn.tab.querySelector('.label');
        if (lb) lb.textContent = title;
      }
      var sm = (meta && meta.model) || (_HG.models && _HG.models.default) || null;
      if (sm && sm !== _HG.model) {
        _HG.model = sm;
        if (typeof _hgQ !== 'undefined' && _hgQ) {
          var mEl = _hgQ('[data-hg-model]');
          if (mEl) mEl.innerHTML = esc(sm) + ' ▾';
        }
      }
      // （用户实锤「会话首条，不切会话的话工程路径显示不出来」）：
      // 新会话刚建时 _HG.sessions 里还没有这一条（refreshSessions 的异步
      // 往返没回来），meta=null → cwd 被画成空串，必须切走再切回才恢复。
      // ensureSession 手里有后端回的 j.cwd，用 cwdHint 兜住首帧。
      var mcwd = (meta && meta.cwd) || cwdHint || '';
      if (typeof _hgCwdEl !== 'undefined' && _hgCwdEl)
        _hgCwdEl.textContent = mcwd;
      // 项目 chip 跟随会话 cwd（切回历史会话恢复该会话目录；v4 分流短路了
      // 冷开路此段，不补这段 chip 会停在默认项目）
      if (mcwd) {
        _HG.cwd = mcwd;
        try { _hgSaveCwd(mcwd); } catch (e) {}
        try { projChipLabel(); } catch (e) {}
      }
      // 权限/思考档芯片随会话恢复（不补这段 chip 会显示上一会话的档位值）
      if (meta) {
        if (meta.permission && meta.permission !== _HG.perm) {
          _HG.perm = meta.permission;
          try { permChipLabel(); } catch (e) {}
        }
        var _st = meta.think || null;
        if (_st !== _HG.thinkLv) {
          _HG.thinkLv = _st;
          try { thinkChipLabel(); } catch (e) {}
        }
      }
      renderList();
      renderQueue();
      refreshSidebar();
      if (!keepInput && typeof _hgInput !== 'undefined' && _hgInput) _hgInput.focus();
    } catch (e) { /* 头部装饰失败不伤管线 */ }
  }

  function v4Close() {
    if (_cur) {
      try { _cur.render.close(); } catch (e) {}
      try { _cur.store.close(); } catch (e) {}
    }
    _cur = null;
    _HG.v4Cur = null;
    // v4 不连旧流 → store.js 的 _hgCompactionEnd 兜底
    // （压缩结束事件丢失时收口）在此路不可达。切会话/关库时若仍在压缩态，
    // 1s 秒表会跨会话常驻自转，且回原会话恒显「正在压缩上下文 · 已 Nm」。
    // 这里直接复位三字段+清表——**不调** _hgCompactionEnd：它会置
    // compactResume（「压缩完回该会话要 reopen 回合组」的标记），而此刻
    // 压缩并未结束，置了会让回原会话时误 reopen。
    if (_HG.compactTimer) {
      try { clearInterval(_HG.compactTimer); } catch (e) {}
      _HG.compactTimer = null;
    }
    _HG.compacting = false;
    _HG.compactSid = null;
  }

  // ---- 发送对账（overlay：不含文本、不渲染，只喂 watchdog） -----------------

  var _cmdN = 0;
  function v4NewCmd() {
    _cmdN++;
    return 'c' + Date.now().toString(36) + '-' + _cmdN;
  }

  function v4MarkPending(cmdId) {
    if (_cur && _cur.sid === _HG.sid) _cur.store.markPending(cmdId);
  }

  // ---- 子代理窗格（同管线：独立 store 订阅 sub topic） -----------------------

  var _subs = {};       // container → {store, render}

  // （用户实锤「窗格一直开着，续派后新内容不显示」根因：连接饿死）
  // WebView2/Chromium 同源 HTTP/1.1 连接上限 6 条——proxy 状态流+主窗 v4 流
  // 已占 2，每个打开的子代理 tab 再各占 1 条 EventSource，「同时 ≤3 个
  // 子代理」正好满额；续派时代理的（重）连接在浏览器排队队尾静默
  // 等 slot——无数据无报错，窗格冻结在旧内容。所以**只有激活 tab 保持流**，
  // 后台 tab pause 断流（DOM/游标保留，激活即携水位续传）。
  // 最坏连接数 = proxy+main+1 子 = 3。
  // key 是代理号，也可以是 tab 的任务号（subpane 激活 tab 时传的是 tid）。登记的键是代理号：只按键认的话任务号永远
  // 对不上，每次激活 tab 都把这个 tab 自己的流也暂停掉——窗格停在「正在加载…」、运行中的不再更新
  function v4SubFocus(key) {
    if (!key) return;
    for (var k in _subs) {
      var e = _subs[k];
      if (!e || !e.store) continue;
      if (k === key || e.tid === key) { try { e.store.resume(); } catch (err) {} }
      else { try { e.store.pause(); } catch (err) {} }
    }
  }

  // 主代理发给某个子代理的消息、子投影里对应的那一行还没到的，记在账上（flow/notelog.js）：子代理的转写里那一条要等它
  // 真的收到才写得出来，窗格不能等。账是消息的权威位置——窗格重开一次视图就重建一次，什么都记不得；子投影里那一行到了
  // 才销账（v4SubNoteTaken）。切会话全关时一次清
  var _subNotes = createNoteLog();

  // 主窗告知：主代理给这个子代理发了一条消息（派发时那一段话、续派）。窗格是同一套会话流画的：记上账，开着就交给它
  // （立刻显示、开新的一轮），没开的等它开了再交
  function v4SubNote(key, text) {
    var t = String(text || '').trim();
    if (!key || !t) return false;
    _subNotes.put(key, t);
    var e = _subs[key] || _subs[(_HG.tidMap || {})[key]];
    if (e && e.render && typeof e.render.note === 'function') {
      try { e.render.note(t); } catch (err) {}
    }
    return true;
  }

  // 子投影里对应的那一行到了：这条来向消息销账
  function v4SubNoteTaken(agentKey, text) {
    _subNotes.taken(agentKey, text, _HG.tidMap || {});
  }

  // 窗格开了：账上属于它的、还没销账的来向消息交给它（代理号、调用号、桥到它的调用号，三种键都算它的）。不销账——
  // 销账只认子投影里那一行到了
  function _subNotesHand(agentKey, render, tid) {
    if (typeof render.note !== 'function') return;
    var due = _subNotes.due(agentKey, tid || '', _HG.tidMap || {});
    for (var i = 0; i < due.length; i++) render.note(due[i]);
  }

  function v4SubOpen(el, agentKey, opt) {
    opt = opt || {};
    if (!el || !agentKey) return false;
    v4SubClose(el);
    // （用户实锤「子代理页开关几次后消息发不出去、后端像挂了」）：再按
    // agentKey 清一次旧条目——tab 重建后 sc 是新元素，v4SubClose(el) 按 el
    // 永远匹配不到旧条目，_subs[agentKey] 被直接覆盖=旧 store 的 EventSource
    // 无人关闭永久存活。开关几个来回吃满浏览器同域 6 连接上限：发消息 POST、
    // 主窗/子页 SSE 全部排队发不出去（后端无辜，/api/status 短请求还能挤过
    // ——「只刷 status」的假象来源）
    v4SubClose(agentKey);
    var sid = _HG.sid;
    if (!sid) return false;
    // 窗格里是同一套会话流（flow/convhost.js）：只把窗格容器交给它；opt 带 tid/type/desc 供档案联动
    var store = new V4Store(sid, 'sub:' + agentKey);
    var type = opt.type || 'Task';
    var render = mountConversation(store, el, agentHooks, { sub: {
      agent: agentKey, type: type, label: agentFiles().label(type), desc: opt.desc || ''
    } });
    _subs[agentKey] = { store: store, render: render, el: el, tid: opt.tid || '' };
    _subNotesHand(agentKey, render, opt.tid || '');
    // 开 tab 即聚焦——本 tab 起流、其余后台 tab pause（连接预算见上）
    v4SubFocus(agentKey);
    return true;
  }

  // 只摘窗格，不动来向消息的账：这个子代理的窗格关了再开，账上属于它、还没销账的那几条要重新交给它（见 _subNotesHand）；
  // 清了的话，重开的窗格里看不到主代理派给它的那一段话。账只会在子投影里对应的行到了才销（有界）
  function v4SubClose(el) {
    for (var k in _subs) {
      var e = _subs[k];
      if (e && (e.el === el || k === el)) {
        try { e.render.close(); } catch (err) {}
        try { e.store.close(); } catch (err) {}
        delete _subs[k];
      }
    }
  }

  function v4SubCloseAll() {
    for (var k in _subs) {
      try { _subs[k].render.close(); } catch (e) {}
      try { _subs[k].store.close(); } catch (e) {}
      delete _subs[k];
    }
    _subNotes.clear();
  }

  // 主窗终态直达子 pane（feed 冻结/转写无 result 行时 store 永静默
  // ——秒表永跑「永远不结束」的兜底收口通道；宿主内幂等）
  function v4SubNotify(agentKey, err, summary, stopped) {
    var e = _subs[agentKey];
    if (!e || !e.render) return;
    // stopped 给它——被叫停的窗格头写「已停止」
    try { e.render.notify(!!err, summary || '', !!stopped); } catch (err2) {}
  }

  const V4Main = {
    switch: v4Switch,
    close: v4Close,
    newCmd: v4NewCmd,
    markPending: v4MarkPending,
    subOpen: v4SubOpen,
    subClose: v4SubClose,
    subCloseAll: v4SubCloseAll,
    subNotify: v4SubNotify,
    subNote: v4SubNote,
    subNoteTaken: v4SubNoteTaken,
    subFocus: v4SubFocus,
    // 删会话的回收用：那个会话排着的那一回写垫片收回来（垫片键刚被删掉，它到点会写回去）
    forgetPad: V4Store.forgetPad
  };

export { V4Main };
