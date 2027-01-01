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
 * 画法只有一种：React 组件树（flow/convhost.js）（用户拍板「全落地，不留回退」）。
 */
import { refreshSidebar } from '../term/sidebar.js';
import { _hgConn } from './state.js';
import { nodes } from './domrefs.js';
import { _HG, _UI, _hgModelName } from './base.js';
import { harnessPerm, harnessTitle } from './uistate.js';
import { askClear, askSweep } from './ask/host.js';
import { setBusy } from './fx.js';
import { V4Store } from './v4store.js';
import { mountConversation } from './flow/convhost.js';
import { closeAgent, fileRunning, resumeAgent } from './flow/agentfile.js';
import { addReplay, settledOf } from './flow/ledger.js';
import { createNoteLog } from './flow/notelog.js';
import { _hgAg, _hgRegSync, _hgRegSyncSoon, notifyAgentFiles, setAgentFileSink } from './registry.js';
import { _hgAgentsSweep, _hgDyn, _subDropAgent, _subReopen, agentHost, renderSideStatus } from './panel.js';
import { setFocusBus } from './focusbus.js';
import { _peerDesc, showWelcome, stopWork } from './sessions.js';
import { _hgSaveCwd } from './chips.js';
import { DocView } from '../doc/view/index.js';
import { showBanner } from '../core/util.js';

  // 子代理的档案：会话流的宿主把帧里子代理的起跑与终态交过来，落到档案、重画胶囊与侧栏（数据怎么落在
  // flow/agentfile.js，动档案表与窗格的入口由面板那一侧给，见 panel.js 的 agentHost）。子窗格的宿主问档案也走这儿
  var _files = null;
  function agentFiles() { return _files || (_files = agentHost()); }
  // main.js 注册的会话流入口（V4Main.setFlowHooks）：消息上的复制 / 重发 / 编辑 / 回滚、正文链接与代码块复制、右键引用。
  // 主窗（flowHooks）与子窗格（v4SubOpen）的 hooks 都并上它
  var _flowExtra = null;
  function allHooks() { return Object.assign({}, agentHooks, _flowExtra || {}); }
  var agentHooks = {
    agentRunning: function (row) {
      try { if (fileRunning(row, agentFiles())) agentFiles().paint(); } catch (e) { console.error('[flow] 子代理起跑的档案出错', e); }
      // 有子代理在跑：稍后去问一次注册表（收敛着问）。「此刻停得了的后台子代理」清单只随注册表同步带来，
      // 起跑那一拍清单里还没有它，它那一行的停止键要等回合结束才出现（用户实锤「回合结束时后台任务出现
      // 停止标志」）。只对当前会话发：对着旧会话号发会把用户刚切过去的新会话在途的那一次同步作废掉
      try { if (_HG.sid) _hgRegSyncSoon(_HG.sid); } catch (e) { console.error('[flow] 子代理起跑的登记同步出错', e); }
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
        // 写的正是焦点视图里那个子代理：面包屑上的模型名跟着换。只在打开时取一次不够——
        // 子代理刚起跑时档案里还没有模型，第一条带模型的行到了才有（用户实锤「这里没显示模型名」）
        var fs = _UI.get().focusSub;
        if (fs && fs.key === agent && fs.model !== model) _UI.set({ focusSub: Object.assign({}, fs, { model: model }) });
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
    // 此刻停得了的子代理，按投影里的身份键列出来（代理号，加它归链的调用号）：后端登记表给的清单随注册表同步
    // 带来，会话流里运行中的行照它画停止键
    agentStops: function () {
      try {
        var h = _HG.stopHandles;
        var list = (h && Array.isArray(h.subagent)) ? h.subagent : [];
        var tm = _HG.tidMap || {}, out = list.slice();
        for (var t in tm) if (list.indexOf(tm[t]) >= 0 && out.indexOf(t) < 0) out.push(t);
        return out;
      } catch (e) { return []; }
    },
    // 停一个后台子代理（用户令「子代理都要有专门的停止」）：只有停得了的行才画键；停成什么样由基座的终态事件画
    stopAgent: function (aid) {
      try { stopWork(_HG.sid, 'subagent', aid); }
      catch (e) { console.error('[flow] 停止子代理出错', e); }
    },
    // 子投影里对应的那一行到了：主代理之前告知的那条来向消息销账（账见下）
    noteTaken: function (agent, text) { v4SubNoteTaken(agent, text); },
    // 结论下的附件卡片点开了：在右侧分屏开成用户文档标签（与聊天里的文档链接同一个入口）。
    // 打不开要在界面上说一声（同入口的聊天链接、面板手动打开都是这么做的）：只记日志的话点了没反应，
    // 分不清是没点上还是打不开
    openDoc: function (path) {
      var fail = function (e) {
        console.error('[flow] 打开附件出错', path, e);
        showBanner('打开失败：' + String((e && e.message) || e).slice(0, 100), 3600, true);
      };
      try {
        if (!DocView.openInHarness) {
          console.error('[flow] 文档预览模块未加载，打不开附件：' + path);
          showBanner('文档预览模块未加载，打不开附件', 3000, true);
          return;
        }
        Promise.resolve(DocView.openInHarness(path, { by: 'user' })).catch(fail);
      } catch (e) { fail(e); }
    }
  };

  // 会话流的宿主只认投影，不认识会话页的其它模块：它要用到的几个入口在这里接上
  function flowHooks() {
    return Object.assign({}, allHooks(), {
      regSync: function (sid) { try { _hgRegSync(sid); } catch (e) {} },
      openAgent: function (key) { try { _subReopen(key); } catch (e) {} },
      // 导轨的容器：宿主自己往里面画刻度
      railEl: nodes.rail || null,
      // 档案整份换过之后要重新对一遍「谁已经结束」：注册表的登记口只有会话流的宿主在用
      watchFiles: function (fn) { return setAgentFileSink(fn); },
      // 快照（或往前取到的一页）里带着的派生账：子智能体的回放档。added 给了就是并进来的那几行
      replay: function (rows, added) {
        try {
          var d = _hgDyn();
          if (!added) d.agentsRpl = [];
          for (var i = 0; i < rows.length; i++) addReplay(d.agentsRpl, rows[i], _peerDesc);
          renderSideStatus();
        } catch (e) { console.error('[flow] 回放档记账出错', e); }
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
        } catch (e) { console.error('[flow] 工具起跑的记账出错', e); }
      },
      // 会话结束或被打断（流里的痕迹行到了）：与点「停止」的本地收尾同一套（chatctl.js 的 stopGen）
      turnAbort: function (row) {
        try { askSweep(); } catch (e) {}   // 没答完的提问卡随会话收走
        try { _hgAgentsSweep(true); } catch (e) {}
        // 进程没了（exit 痕迹）：后台子代理同进程必死，本地收尾不落定它们（panel.js 的 _hgAgentsSweep）——
        // 这里去问一次权威态。前台一个都没在飞时 sweep 不触发同步，这一路就没人拉注册表，面板上
        // 后台子代理会一直画成运行中
        if (row && row.mkind === 'exit') { try { _hgRegSync(_HG.sid); } catch (e) {} }
        try { setBusy(false); } catch (e) {}
      }
    });
  }

  // ---- 主窗 store/render 单例 ----------------------------------------------

  var FIRST_SCREEN_ROWS = 60;     // 首屏只给尾部这么多行（照 ZCode），更早的往上翻时一页一页取，一路取到头
                                   // （用户定调「绝对不允许封顶」：任何会话都能翻到第一条）
  var _cur = null;      // {sid, store, render}

  function v4Switch(sid, keepInput, cwdHint) {
    v4Close();
    if (!sid) {
      // switchTo(null) 的新建路径在此早退，sessions.js 里清 flow/welcome/
      // 标题/聚焦的 UI 块会被跳过（用户实测「新建会话点不开了」）。新建
      // 场景 v4 无 store 可建，这里补齐该 UI 块
      if (nodes.flow) {
        try { askClear(); } catch (e) {}
        try { showWelcome(); } catch (e) {}       // 写状态：流容器里的欢迎页由 React 画（旧内容已被 v4Close 摘掉）
      }
      _HG.title = '新会话'; _HG.hdrCwd = '';
      // 导轨跟着会话走：没有会话就没有刻度
      if (nodes.rail) nodes.rail.classList.remove('show');
      if (nodes.input) nodes.input.focus();
      return;
    }
    var flow = nodes.flow || null;
    if (!flow) return;
    _UI.set({ welcome: false, sysCards: [] });   // 进了会话：欢迎页与本地结果卡让位给会话流
    // connect 前先把导轨收起：新视图的时间线挂上之前，容器里不该留着刻度
    if (nodes.rail) nodes.rail.classList.remove('show');
    var store = new V4Store(sid, 'main', { tail: FIRST_SCREEN_ROWS });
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
      if (_hgConn) _hgConn.meta.cwd = (meta && meta.cwd) || '';
      harnessTitle(title);
      var sm = (meta && meta.model) || (_HG.models && _HG.models.default) || null;
      if (sm && sm !== _HG.model) _HG.model = sm;
      // （用户实锤「会话首条，不切会话的话工程路径显示不出来」）：
      // 新会话刚建时 _HG.sessions 里还没有这一条（refreshSessions 的异步
      // 往返没回来），meta=null → cwd 被画成空串，必须切走再切回才恢复。
      // ensureSession 手里有后端回的 j.cwd，用 cwdHint 兜住首帧。
      var mcwd = (meta && meta.cwd) || cwdHint || '';
      _HG.hdrCwd = mcwd;
      // 项目 chip 跟随会话 cwd（切回历史会话恢复该会话目录；v4 分流短路了
      // 冷开路此段，不补这段 chip 会停在默认项目）——它看着界面状态里的 cwd 自己变
      if (mcwd) {
        _HG.cwd = mcwd;
        try { _hgSaveCwd(mcwd); } catch (e) {}
      }
      // 权限/思考档随会话恢复（不补这段会显示上一会话的档位值）
      if (meta) {
        if (meta.permission && meta.permission !== _HG.perm) harnessPerm(meta.permission);
        var _st = meta.think || null;
        if (_st !== _HG.thinkLv) _HG.thinkLv = _st;
      }
      refreshSidebar();
      if (!keepInput && nodes.input) nodes.input.focus();
    } catch (e) { /* 头部装饰失败不伤管线 */ }
  }

  function v4Close() {
    v4FocusReset();                 // 焦点视图先收（它的容器与状态跟着会话走，不带到下一场）
    if (_cur) {
      try { _cur.render.close(); } catch (e) {}
      try { _cur.store.close(); } catch (e) {}
    }
    _cur = null;
    _HG.v4Cur = null;
    // 切会话或关库时若还在压缩态，压缩提示行不跟着过去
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
    // 焦点视图正停在同一个代理上：先收焦点再开窗格（两边同 topic 双连接会吃预算）
    if (_cur && _cur.focus && _cur.focus.key === agentKey) v4FocusMain();
    var sid = _HG.sid;
    if (!sid) return false;
    // 窗格里是同一套会话流（flow/convhost.js）：只把窗格容器交给它；opt 带 tid/type/desc 供档案联动
    var store = new V4Store(sid, 'sub:' + agentKey);
    var type = opt.type || 'Task';
    var render = mountConversation(store, el, allHooks(), { sub: {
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
    // 焦点视图（主区详情）不在 _subs 里：终态直达也要能落到它
    if (_cur && _cur.focus && _cur.focus.key === agentKey && _cur.focus.render) {
      try { _cur.focus.render.notify(!!err, summary || '', !!stopped); } catch (err2) {}
      return;
    }
    var e = _subs[agentKey];
    if (!e || !e.render) return;
    // stopped 给它——被叫停的窗格头写「已停止」
    try { e.render.notify(!!err, summary || '', !!stopped); } catch (err2) {}
  }

  // ---- 子代理主区详情（焦点视图） ------------------------------------------
  //
  // 焦点在某个子代理的详情上时，消息区换成 .hg-flow-sub（同一套会话流画那个子代理自己的过程），
  // 主会话流就地隐藏、接线全保留（投影订阅、子代理档案、回放记账都还在跑——后台该记的账一笔不少），
  // 输入框禁用（骨架按界面状态里的 focusSub 画）。用户拍板「子代理主区详情（与主会话同结构、输入卡
  // 禁用、面包屑「主会话 › 子代理 ▾」同级切换）」。同一时刻只一个焦点视图；打开前先关掉这个子代理
  // 在右分屏的窗格——同一个代理两份连接会把浏览器同域连接预算吃穿（见 v4SubOpen 处的教训）。

  function v4FocusSub(agentKey, opt) {
    opt = opt || {};
    var flow = nodes.flow, fsub = nodes.flowSub;
    if (!flow || !fsub || !agentKey) return false;
    var sid = _HG.sid;
    if (!sid || !_cur) return false;     // 没建主会话视图：没有可隐藏、可挂焦点的宿主
    v4FocusMain();      // 已有焦点（切到另一个子代理）时先收掉旧的；本来没焦点时空转
    // 右分屏里它的窗格整个让位：tab 也摘掉（只关 store 会留下点开是空白的死 tab），并防同一代理双连接
    try { _subDropAgent(agentKey); } catch (e) {}
    try { v4SubClose(agentKey); } catch (e) {}
    var type = opt.type || 'Task';
    // 订阅 topic 与右分屏的窗格同一个（后端 v4 stream 只认 main 与 sub:<代理号>）：焦点视图只读，与窗格同一份投影
    var store = new V4Store(sid, 'sub:' + agentKey);
    // focus：这是主区详情（焦点视图）而不是右分屏的窗格——顶栏面包屑已经写了它是谁、这趟的短题，
    // 会话流自己那一行头不再画（flow/subflow.jsx）
    var render = mountConversation(store, fsub, allHooks(), { sub: {
      agent: agentKey, type: type, label: agentFiles().label(type), desc: opt.desc || '', focus: true
    } });
    store.connect();
    _cur.focus = {
      key: agentKey, store: store, render: render, tid: opt.tid || '',
    };
    flow.style.display = 'none';
    fsub.style.display = '';
    if (nodes.rail) nodes.rail.classList.remove('show');     // 导轨随界面状态里的 focusSub 自己收起（flow/rail.jsx）
    // 显示名在这里算好带出去（面包屑用它；topbar 保持轻依赖，不 import 档案模块）。模型名也从档案取：
    // 面包屑要写这个子代理实际在用的模型（用户拍板「在显示一下真实模型名」），档案里的记号在这里还原成模型名
    var fa = _hgAg(agentKey) || {};
    var fmodel = fa.model ? _hgModelName(fa.model) : '';
    _UI.set({ focusSub: { key: agentKey, type: type, label: agentFiles().label(type), desc: opt.desc || '', tid: opt.tid || '',
      model: fmodel } });
    // 派发时主代理给它的那段话也交给焦点视图（与右窗格同一笔账）
    _subNotesHand(agentKey, render, opt.tid || '');
    return true;
  }

  /** 关掉焦点视图、回到主会话流。焦点本来就不在时什么都不做。 */
  function v4FocusMain() {
    var cur = _cur;
    if (!cur || !cur.focus) return;
    var f = cur.focus;
    cur.focus = null;
    try { f.render.close(); } catch (e) {}
    try { f.store.close(); } catch (e) {}
    if (nodes.flow) nodes.flow.style.display = '';
    if (nodes.flowSub) nodes.flowSub.style.display = 'none';
    // 导轨显隐归 Rail 按 focusSub 自己算（不在焦点时按此刻的刻度数重画，焦点期间主会话添了回合也跟得上）
    _UI.set({ focusSub: null });
  }

  /** 切会话 / 关库时的焦点收口：关视图、容器复位、状态清掉。 */
  function v4FocusReset() {
    if (_cur && _cur.focus) v4FocusMain();
    else if (nodes.flowSub) nodes.flowSub.style.display = 'none';
  }

  /** 面包屑「子代理 ▾」下拉的候选：现在在跑的在前（按起跑先后），已结束的按结束新的在前——
   *  与任务面板同一份档案（_HG.agents）与回放档。只给有代理号的（没有号的点开是解析漏斗，
   *  走任务面板那一排更合适）。 */
  function v4FocusList() {
    var d = _hgDyn();
    var out = [];
    var ags = _HG.agents || {};
    for (var tid in ags) {
      var a = ags[tid];
      if (!a || a.replay) continue;
      var aid = a.taskId || a.agentId || '';
      if (!aid || a.unresolved) continue;
      out.push({ key: aid, tid: tid, type: a.type || 'Task', label: agentFiles().label(a.type || 'Task'), desc: a.desc || '', done: !!a.done, t0: a.t0 || 0, doneAt: a.doneAt || 0 });
    }
    var rpl = d.agentsRpl || [];
    for (var i = 0; i < rpl.length; i++) {
      var r = rpl[i];
      if (!r || !r.agentId) continue;
      out.push({ key: r.agentId, tid: r.rid || '', type: r.type || 'Task', label: agentFiles().label(r.type || 'Task'), desc: r.desc || '', done: true, t0: r.t0 || 0, doneAt: r.doneAt || 0 });
    }
    out.sort(function (x, y) {
      if (x.done !== y.done) return x.done ? 1 : -1;
      return (x.done ? (y.doneAt || 0) - (x.doneAt || 0) : (x.t0 || 0) - (y.t0 || 0));
    });
    return out;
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
    focusSub: v4FocusSub,
    focusMain: v4FocusMain,
    focusList: v4FocusList,
    // 删会话的回收用：那个会话排着的那一回写垫片收回来（垫片键刚被删掉，它到点会写回去）
    forgetPad: V4Store.forgetPad,
    // main.js 注册的会话流入口（见 _flowExtra）
    setFlowHooks: function (o) { _flowExtra = o || null; }
  };

// 焦点入口登记（顶层只做登记）：任务面板与面包屑经 focusbus.js 的转发调进来（直连 v4main 会把它们
// 拉进文件级环、拖重依赖链，见 focusbus.js）
setFocusBus({ open: v4FocusSub, main: v4FocusMain, list: v4FocusList });
export { V4Main };
