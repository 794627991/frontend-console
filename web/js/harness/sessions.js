// harness sessions.js：会话切换（switchTo）、会话列表刷新（refreshSessions）、
// 排队队列的账本同步与渲染。
  // v4 下渲染覆盖度由 store snapshot 整建构造性保证，无需重渲自愈链。
import { ICO, ICO16 } from '../core/icons.js';
import { apiPost, esc, showBanner } from '../core/util.js';
import { DocView } from '../doc/view/index.js';
import { _hgFlow, _hgHasHistory, _hgInput, _hgScrollBottom, isNearBottom,
  qDrag, queueEl, set_qDrag } from './state.js';
import { _HG, _hgBadgeNear, _hgWinTag } from './base.js';
import { _hgAskDockRestore } from './ask-md.js';
import { _hgCtxPoll, _hgCtxRestore, setBusy } from './fx.js';
import { V4Main } from './v4main.js';
import { renderSideStatus } from './panel.js';
import { _subActiveBySidForget, _subReset, _subRestoreForSession } from './subpane.js';
import { teamPaint } from './teampanel.js';
import { harnessTitle } from './uistate.js';
import { _hgMentionReset, closeMention, closePop } from './input-fx.js';
import { _hgRegSync } from './registry.js';
import { guard } from '../core/guard.js';
import { rafSlot } from '../core/raf.js';
import { forgetSession } from './flow/memory.js';
  // 删会话之后，前端各处按会话号存着的记录一并回收：不回收会随会话总数单调增长，同一个会话号重建时还会
  // 认领到已删的旧记录。会话流的视图记忆（点开过的、读到的位置）也按会话存，一并清。删会话的四个入口都走这里
  function dropSessionRecords(sid) {
    delete _HG.attsBy[sid];   // 暂存附件随会话清
    dropQueue(sid);          // 排队草稿随会话清
    // 上下文窗口与坏数据阈值的映射、子代理 tab 的记忆、会话流的视图记忆：同上，一并回收
    if (_HG.ctxWinBy) delete _HG.ctxWinBy[sid];
    if (_HG.ctxBadMaxBy) delete _HG.ctxBadMaxBy[sid];
    if (_HG.modelBySid) delete _HG.modelBySid[sid];
    try { _subActiveBySidForget(sid); } catch (_) {}
    // 权威快照的本地垫片（数十~数百 KB / 会话）不删，同源配额满了之后冷启动的垫片就静默失效。排着还没写的那一回
    // 也收回来：只删键的话它到点又写回去，留下一份没人认的
    try { localStorage.removeItem('hg_v4snap:' + sid + ':main'); } catch (_) {}
    V4Main.forgetPad(sid);
    try { localStorage.removeItem('hg-open:' + sid); localStorage.removeItem('hg-ctx:' + sid); } catch (_) {}   // 连开合 / 用量记录一起清
    try { forgetSession(sid); } catch (_) {}
  }

  // 没开口的新会话直接丢掉（在它上面改权限 / 思考档 / 项目目录等于换一个新会话）：后端删掉、本地记录回收、
  // 回到欢迎页
  function dropFreshSession() {
    if (!_HG.sid) return;
    fetch('/api/harness/delete', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({sid: _HG.sid})}).catch(() => {});
    dropSessionRecords(_HG.sid);
    switchTo(null);
  }

  async function switchTo(sid, keepInput) {
    // （用户实测「主窗口乱套」根因）：v4 的同会话再入判据不能用 DOM——
    // 快照是网络往返，flow 空窗期（rebuild 前）判据失效→再入走进清场块把
    // 账本清空，而下方 v4Switch 同 sid 又早返回不重建=账本与 DOM 永久脱节
    // →任何按账本的裁窗/重排把画面打乱。v4 下 store 归属即权威：同 sid 且
    // store 已连=纯早返回
    if (sid === _HG.sid && _HG.v4Cur && _HG.v4Cur.sid === sid) return;
    const prevSid = _HG.sid;            // 旧会话 id（未发送附件暂存归属）
    closePop(); closeMention();
    setQuote(null);                     // 引用属于当前输入草稿，切会话不跨带
    _hgMentionReset();          // @ 引用高亮不跨会话残留
    _HG.histNav = null;   // 输入历史导航不跨会话
    // tps 里的 liveToks/toks/all/last/hit 都是**本会话**口径，
    // 切换必须清——否则新会话忙碌期旁注取到上一会话的「生成中 +X」，卡内
    // 「本会话累计」也还是别人的数。只在收到 tps patch 时才整体替换是不够的
    // （新会话首帧之前有一段空窗）。
    _HG.tps = null;
    // 上下文圆环同属「本会话」口径，必须一起清。
    // 只清 tps 会让圆环/胶囊继续显示上一会话的占用，直到下一帧 /ctx 返回
    // （5s）——两者一新一旧反而是明显的矛盾。
    _HG.ctxRing = null;
    _HG.subTail = {};   // tail 轮询 offset 随会话切换重置（防串会话读错文件位）
    _HG.todos = null; _HG.agents = null;     // 会话动态随会话切换重置（todos 由会话流的快照重建）
    _HG.dyn = null;                          // 面板派生态不跨会话（活动流/回合史/打标全重建）
    _subReset();                             // 子代理实时窗格不跨会话
    _HG.stickBtm = true;   // 粘底跟读态随会话切换复位（新会话默认贴底）
    _HG.sid = sid; _HG.alive = false;
    // 「先压缩再切」只属于切走的那个会话，不带过来（下面那次 setBusy(false) 不许消费它）
    _HG.onIdle = null;
    // 多方案并存（用户令）：当前面板会话选的方案跟着切——切到某个
    // 历史会话用它自己的；新建（sid 空）时**保留上次选的方案**，与模型 chip 成对。
    // （用户实锤「已经指定了模型却不让用」）方案清空而模型名留着的话
    // （chip 还显示那个模型名），发消息变成 model=有、conn=空，两家都有
    // 这个模型就被后端判歧义拒收。模型名归哪家由 _HG.vendor 记着，两者一起留、
    // 一起清才一致；想回默认方案，在模型菜单里选默认那家的模型即可（applyModel
    // 会把 vendor 写回去）。
    _HG.vendor = sid ? _hgSessConn(sid) : (_HG.vendor || '');
    // 变橙的预警线同属「本会话」口径：压缩基准先取会话列表里那一项的（/ctx 回来会再校准），
    // 不让上一个会话那个方案的阈值留在圆环 / 胶囊上
    { const me = sid && (_HG.sessions || []).find(x => x.sid === sid);
      _HG.compactBase = Number(me && me.compactPct) || 90; }
    // Agent Teams：换了会话，标题行的成员 tab 条与输入卡（成员会话置灰、
    // 负责人会话上的团队开关）立刻对上，不等下一次列表刷新。与上面的「切会话即刷」
    // 放一起：排在后面的重建步骤万一抛错，这一步已经做过
    try { teamPaint(true); } catch (_) {}
    // dirty 按「目标会话是否已落盘」判定：服务端标记 has_history 的会话不是可丢弃的新会话——
    // 按「发送过才 dirty」判的话，冷启动自动进的历史会话 dirty 仍是 false，点一下模型/项目 chip
    // 就会走 `if (!_HG.dirty)` 分支把这条历史会话 DELETE 掉并杀掉其进程。会话流的视图在数据
    // 到达时（快照有行）再补置 true，比切换时刻判定更准（首条消息已发、jsonl 尚未 flush 的窄窗内
    // has_history 仍 false，但快照必有行）
    _HG.dirty = !!(sid && _hgHasHistory(sid));
    // busy 不能跨会话沿用：靠 events 请求的 .then(setBusy) 纠偏、而 catch
    // 吞掉失败的话，请求失败/非 ok 时 busy 停在 true——发送键恒为 ■、
    // 胶囊的秒表恒在计时、send() 被拦下。先无条件清掉，真实值由 events 回填。
    setBusy(false);
    // 未发送的附件随会话暂存/恢复——切走时把当前 atts 归档到旧会话
    // 名下，切回时取回该会话的暂存（无条件清空的话用户贴的图切一圈回来
    // 就没了）。发送成功的清空在 send 尾部（清 attsBy），互不干扰。
    if (prevSid) _HG.attsBy[prevSid] = _HG.atts;
    _HG.atts = (sid && _HG.attsBy[sid]) || [];   // 附件条看着界面状态里的这一份自己换
    _hgCtxRestore(sid);                // 切回旧会话：恢复该会话上次的上下文用量（result 不重放）
    // 恢复的是切走那一刻的记忆，这期间后台压缩过的话它已经过期（用户实测「切到会话a，上下文一直显示86%」）：
    // 不等下一拍轮询，立刻向后端要一次真值。上面 setBusy(false) 带出的那一次在恢复之前就发出去了，
    // 面板还没建起来时它还会被挡下
    try { _hgCtxPoll(); } catch (_) {}
    _hgQueueSeed(sid);                 // durable 队列从服务端账本初始化
    // v4 归一管线：清场与状态账完成后全权接管——store connect 收 snapshot
    // 整建 + delta 增量（新建会话 UI 由 v4Switch(null) 自带）
    // ask dock 是全局单件——切会话必须清空，否则 A 的
    // 待答卡悬浮在 B 上、提交还带错 sid；切回 A 由 feed state.ask 重建
    _hgAskDockRestore('');
    V4Main.switch(sid, keepInput);
    // 切回会话时恢复文档标签记录：beforeReset 存下的「这个会话开过
    // 哪些文档」由这里消费，不消费则切一圈回来文档标签全没了。放在 V4 重建
    // 之后：它只重建 shell 记录（wants 为假时不渲染），不会和主流程抢 DOM。
    try {
      if (sid && DocView && DocView.restoreForSession)
        DocView.restoreForSession(sid);
    } catch (_) {}
    // （用户令「开着的侧边切回不消失，除非用户手动关闭」）：这个会话切走
    // 时侧边开着就原样恢复。文档标签归上一步；AI 浏览器、动态、目录这些伪 tab 在
    // 这一步按登记重建并展开窗格；真实代理 tab 由自愈链建出来后认领
    try { _subRestoreForSession(sid); } catch (_) {}
  }
  // 切会话：拉服务端账本初始化本地队列（durable 队列的真源在后端，本地数组只是渲染缓存——事件驱动保持同步）
  async function _hgQueueSeed(sid) {
    if (!sid) { renderQueue(); return; }
    try {
      const j = await (await fetch('/api/harness/queue?sid=' + encodeURIComponent(sid))).json();
      if (!j || !j.ok || _HG.sid !== sid) return;
      const key = _hgQueueKey();
      setQueue(key, (j.queue || []).map(e =>
        ({ id: e.id, text: e.text || '', images: e.images || [], files: e.files || [] })));
      renderQueue();
    } catch(_) {}
  }
  function showWelcome() {
    _hgFlow.innerHTML = `
      <div class="hg-welcome">
        <div class="hg-welcome-ico"><span class="claude-ico big"></span></div>
        <div class="hg-welcome-title">你好，我是 Claude</div>
        <div class="hg-welcome-desc">直接输入开始新对话，或从左侧选择历史会话继续。<br>支持 <span style="vertical-align:-2.5px">${ICO16.clip}</span> 附件、@ 文件引用、<span style="vertical-align:-2.5px">${ICO16.zap}</span> 技能、<span style="vertical-align:-2.5px">${ICO16.brain}</span> 模型切换。</div>
      </div>`;
  }
  // 会话卡上的窗口徽章：显示**上下文窗口容量**，不显示 API 方案名
  //（用户定调：方案名对使用者无意义，还容易误读成「这个会话属于某个 API」）
  // ——窗口容量才是唯一对用户有决策价值的量：知道本会话按多大窗口在跑，
  // 切方案时能判断要不要担心超窗。
  function _hgSessConn(sid) {
    // 这个会话选的方案名（'' = 默认方案）：会话列表给的是权威值，切换成功到列表
    // 刷新之间有窄窗，以 applyModel 记下的为准
    const by = _HG.connBySid || (_HG.connBySid = {});
    const s = (_HG.sessions || []).find(x => x.sid === sid);
    if (s && s.conn && !by[sid]) by[sid] = s.conn;
    return by[sid] || '';
  }
  /** 会话卡上的窗口徽章 { lbl, near, tip }：这一项所用模型的上下文窗口（后端随列表下发实际生效的那个；各家各用各的，
   *  没有全局的「当前方案」可比）；near = 已用量到了预警线（按这一项自己的压缩基准算，读不到已用量不预警）。
   *  不知道窗口返回 null——不制造无依据的标记。 */
  function schemeBadge(s) {
    if (!s) return null;
    const sw = Number(s.ctxWindow) || Number(s.schemeWindow) || 0;
    const used = Number(s.ctxUsed) || 0;
    const lbl = _hgWinTag(sw);
    if (!lbl) return null;
    const near = _hgBadgeNear(used, sw, s.compactPct);
    const tip = near
      ? `本会话的上下文窗口 ${lbl}，已用约 ${_hgWinTag(used)}——快满了：可 /compact 压缩、`
        + "/rescue 裁剪中部大回合，或切一个大窗口的模型"
      : `本会话的上下文窗口 ${lbl}（随当前模型）`;
    return { lbl, near, tip };
  }
  // 会话流内容的自然高（到最后一行为止，不含滚动容器自己的留白）：从内容列的盒子底量到容器的内容顶。
  // 不量 scrollHeight——滚动容器的 scrollHeight 至少是 clientHeight：内容不满一屏时量到的就是视口高本身，
  // 判成「放不下」补了留白；补完再量、减掉留白又判成「放得下」清零——每量一次翻一次。
  // 盒子的视口坐标随滚动平移，要加回滚动偏移才是到内容顶的距离：内容超一屏又贴底时，不加的话量到的是
  // 「还看得见多少」，判据跟着自己刚补的留白翻转（补了就判放得下、清掉又判放不下）。留白加在盒子之后，
  // 不影响盒子底的位置
  function _hgFlowContentHeight() {
    const col = _hgFlow.querySelector('.fl-root > .fl-col');
    if (!col) return 0;
    return col.getBoundingClientRect().bottom - _hgFlow.getBoundingClientRect().top
      - _hgFlow.clientTop - (parseFloat(getComputedStyle(_hgFlow).paddingTop) || 0)
      + (_hgFlow.scrollTop || 0);
  }
  // 乱序守卫——10s 轮询/SSE/重命名多触发源并发时，
  // 迟到响应用旧数据覆盖新数据（busy/标题短暂回退）：哪一次还作数走 core/guard.js
  // 的代次凭据，响应到达时已过期即丢弃。凭据跟着会话页的销毁信号走：建页时
  // _hgSessBind 绑一次，关了面板之后在途的那一拍回来不动界面
  let _sessReqHome = guard();
  // 排队条量高与回底合成一帧：浮层不进布局，量完 offsetHeight 再补留白 / 回底。
  // 不给销毁信号——这是常驻的会话页，renderQueue 只在页面活着时被叫
  // 留白同时写成父容器的 --hg-qpad：贴底居中的「回到最新」钮按它抬高（浮层盖着它）
  const _qsRoll = rafSlot((roll) => {
    if (!_hgFlow) return;
    const qh = (queueEl && queueEl.style.display !== 'none') ? queueEl.offsetHeight : 0;
    // 留白只为「让最后一条消息能滚出浮层」，且内容本来就放得下时不留——否则那段留白
    // 直接露在可视区中段，就是一大片空白（用户截图标红）
    const pad = qh && _hgFlowContentHeight() > _hgFlow.clientHeight - qh ? qh + 8 : 0;
    if (_hgFlow.style.paddingBottom !== pad + 'px') _hgFlow.style.paddingBottom = pad + 'px';
    const wrap = _hgFlow.parentElement;
    if (wrap && wrap.style.getPropertyValue('--hg-qpad') !== qh + 'px')
      wrap.style.setProperty('--hg-qpad', qh + 'px');
    if (roll) _hgScrollBottom();
  });
  function _hgSessBind(signal) { _sessReqHome = guard(signal); }
  async function refreshSessions(live) {
    const req = _sessReqHome;
    const my = req.claim();
    try {
      const j = await (await fetch('/api/harness/sessions')).json();
      // 已有更新请求在途/完成——本次作废；轮询叫来的那一拍过期了同样不动界面
      if (!req.live(my) || (live && !live())) return;
      if (j.ok) { _HG.sessions = j.sessions || [];
                  // 多方案并存：每个会话选的方案随列表下发——记下（模型菜单打「当前」用）
                  if (_HG.connBySid) j.sessions.forEach(s => { if (s.conn) _HG.connBySid[s.sid] = s.conn; });
                  if (_HG.sid) _HG.vendor = _hgSessConn(_HG.sid);
                  // 当前面板会话的压缩基准跟着列表更新（切了模型 / 方案之后 /ctx 之前先对上）
                  if (_HG.sid) {
                    const me = j.sessions.find(x => x.sid === _HG.sid);
                    if (me && Number(me.compactPct)) _HG.compactBase = Number(me.compactPct);
                  }
                  // 列表里当前会话的标题回写顶栏：新会话的首条消息之后后端才派生标题，顶栏此刻可能还停在占位上
                  { const cur0 = (j.sessions || []).find((x) => x.sid === _HG.sid);
                    if (cur0 && cur0.title) harnessTitle(cur0.title); }
                  // 成员 tab 条跟着列表对一次（成员的忙闲、有没有成员）
                  try { teamPaint(); } catch (_) {}
                  // 会话条目里带了在本飞的后台命令（bg_shells），
                  // 轮询刷新后让胶囊/A 区一并跟上（后台命令开始/结束都靠它落到 UI）
                  try { renderSideStatus(); } catch (_) {} }
    } catch(_) {}
  }
  // 引用条由组件按界面状态画（composer/upper.jsx 的 QuoteBar）；这里只写状态
  function setQuote(q) {
    _HG.quote = q || null;
    if (_HG.quote && _hgInput) _hgInput.focus();
  }
  function _hgQueueKey() { return _HG.sid || '_new'; }
  // 排队的数据在界面状态仓库里（base.js 的 _UI）：改内容一律换引用，仓库才知道变了、画它的才重画。
  // 账本只经下面三个函数碰：queueOf 读、setQueue / dropQueue 写——别处连那个写法都不许出现
  //（画排队的靠引用认变化，就地改一条它看不见；守卫在 session-records.test.mjs）
  /** 某个会话桶里排着的条目（只读）。 */
  function queueOf(key) { return _HG.queues[key] || []; }
  function setQueue(key, list) {
    _HG.queues = Object.assign({}, _HG.queues, { [key]: list });
  }
  function dropQueue(key) {
    if (!(key in _HG.queues)) return;
    const next = Object.assign({}, _HG.queues);
    delete next[key];
    _HG.queues = next;
  }
  // （用户实锤「前台看不到堆积消息」）：队列前后端对账——
  // input_promoted 事件先摘 UI 条目，泵发送失败回插靠 input_admitted 事件
  // 加回；该事件若因 SSE 丢帧/竞速没到 → 后端队列有条目、前台显示无
  // =「消息消失」（后端仍在按泵节奏重试，最终发出——用户视角「莫名到达」）。
  // 回合终结（setBusy(false)）时拉服务端真源校准渲染缓存，id 序不同才重渲
  const _qSyncReq = guard();    // 哪一次对账还作数：回合接连终结、或者中途切了会话
  function _hgQueueSync() {
    const sid = _HG.sid, mine = _qSyncReq.claim();
    if (!sid) return;
    fetch('/api/harness/queue?sid=' + encodeURIComponent(sid))
      .then(r => r.json())
      .then(j => {
        if (!j.ok || !_qSyncReq.live(mine) || _HG.sid !== sid) return;
        const key = _hgQueueKey();
        const cur = queueOf(key).map(x => x.id).join(',');
        const srv = (j.queue || []).map(e => e.id).join(',');
        if (cur !== srv) {
          // 以服务端为准重建（text/att 完整带回；本地草稿字段如乐观 images
          // 保留——同 id 条目服务端字段优先）
          const prev = {};
          queueOf(key).forEach(x => { prev[x.id] = x; });
          setQueue(key, (j.queue || []).map(e => Object.assign(
            {}, prev[e.id] || {}, e.text !== undefined ? {
              id: e.id, text: e.text || '',
              images: e.images || [], files: e.files || [] } : {})));
          renderQueue();
        }
      }).catch(() => {});
  }
  function renderQueue() {
    if (qDrag) return;            // 拖拽中不重建，松手后统一重渲
    const list = queueOf(_hgQueueKey());
    const lenChanged = queueEl._lastLen !== list.length;
    queueEl.style.display = list.length ? 'flex' : 'none';
    queueEl._lastLen = list.length;
    queueEl.innerHTML = list.map((it, i) => {
      let t = String(it.text || '').replace(/\s+/g, ' ').trim();
      // 事件路径入列的条目只有 att 附件计数（POST 乐观条目有完整数组）
      const nAt = ((it.images || []).length + (it.files || []).length) || (it.att || 0);
      if (nAt) t = (t ? t + ' ' : '') + '附件×' + nAt;
      if (t.length > 60) t = t.slice(0, 59) + '…';
      return `<div class="hg-q-item" data-i="${i}" title="${esc(it.text || '')}">` +
        `<span class="hg-q-grip" data-i="${i}" title="拖动排序（按住抓手上下拖）">⠿</span>` +
        `<span class="hg-q-text">${esc(t || '（空）')}</span>` +
        `<button class="hg-q-act" data-qact="now" data-i="${i}" title="中断当前回复，立即发送这条">↑ 立即</button>` +
        `<button class="hg-q-act" data-qact="edit" data-i="${i}" title="放回输入框编辑">${ICO.pencil}</button>` +
        `<button class="hg-q-act" data-qact="del" data-i="${i}" title="丢弃">${ICO.trash}</button>` +
        `</div>`;
    }).join('');
    // 排队条浮在输入卡上方、不进布局：消息流不随队列增减变高（用户令「不要占用 AI 输出窗口大小」）。
    // 代价是盖住流尾部一条，所以给消息流补等高的底部留白，最后一条消息滚得出来。
    // 高度得等这一轮排版提交后才量得到；队列增减后还要在底部跟读时回底（翻阅历史中不打扰）
    _qsRoll.ask(lenChanged && isNearBottom());
  }
  function queuePush(it) {
    // 排队输入是服务端 durable 账本——POST /queue 入队
    //（跨设备/跨重启可见，回合终结由后端自动泵真发）。id 客户端预生成并
    // 随 POST 提交（服务端直接采用）——SSE input_admitted 事件常先于 POST
    // 响应到达，同 id 去重是防双画的锚点；本地数组只是渲染缓存。
    // 走 apiPost 统一写包装（失败 banner 由包装层发，本函数只做回滚——
    // 乐观变更必须定义失败路径）
    if (!it.id) it.id = 'q' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    const key = _hgQueueKey();
    setQueue(key, queueOf(key).concat([it]));
    renderQueue();
    showBanner('已排队：当前回复结束后自动发送', 2200);
    apiPost('/api/harness/queue', { sid: _HG.sid, id: it.id, text: it.text || '',
                                    images: it.images || [], files: it.files || [] },
            { label: '排队失败' }).then(res => {
      if (res.ok) {
        renderQueue();
      } else {
        // 入队失败（会话不在等）：回滚本地条目（banner 已由 apiPost 发）
        const cur = queueOf(key);
        if (cur.indexOf(it) >= 0) setQueue(key, cur.filter((x) => x !== it));
        renderQueue();
      }
    });
  }
  function queuePump() {
    // 泵在服务端（回合终结 _queue_pump 真发 + input_promoted
    // 事件通知）——前端只负责把队列条目按服务端事件同步渲染。此函数只剩
    // setBusy(false) 的调用点，职责是纯重渲
    renderQueue();
  }
  function qEndDrag(commit) {
    if (!qDrag) return;
    const d = qDrag;
    set_qDrag(null);
    d.item.classList.remove('dragging');
    queueEl.querySelectorAll('.drop-before,.drop-after')
      .forEach(x => x.classList.remove('drop-before', 'drop-after'));
    const key = _hgQueueKey();
    const list = queueOf(key).slice();
    if (commit && d.target != null && list.length > 1 && d.i < list.length) {
      const it = list.splice(d.i, 1)[0];
      let to = d.target - (d.target > d.i ? 1 : 0);   // 移除后目标下标左移
      to = Math.max(0, Math.min(list.length, to));
      list.splice(to, 0, it);
      setQueue(key, list);
      // 新顺序上报服务端账本（后端泵按账本顺序出队；无 id
      // 的乐观条目——POST 未返回——由后续事件对齐，这里只发已有 id 的）
      const ids = list.map(x => x.id).filter(Boolean);
      if (ids.length)
        // 响应带落账后的权威 id 序——按它重建本地
        // 缓存，「写响应即对账」，收窄排序后被回合终结对账弹回旧序的窗口；
        // 失败 banner 由 apiPost 统一发
        apiPost('/api/harness/queue_act', { sid: _HG.sid, act: 'order', ids },
                { label: '排序上报失败——发送将按原顺序' }).then(res => {
          if (res.ok && Array.isArray(res.j.queue)) {
            const byId = {};
            list.forEach(x => { byId[x.id] = x; });
            setQueue(key, res.j.queue.map(id => byId[id]).filter(Boolean));
            renderQueue();
          }
        });
    }
    renderQueue();
  }
  // （用户定调「只轻主力+设计+审核」）：显示名回归朴素，工坊系花名
  // 不进本表。标识符（dev.md/subagent_type/agents 文件名）不动，
  // 本表只服务旧会话回放/旧安装文件的显示层
  // （用户最终确认令「决不能出现 task 或 sendmessage」）：Task/
  // SendMessage 是 CLI 协议裸类型字，非真名——映射成中文兜底词，全前端
  // `_AGENT_LABEL[type] || type` 消费点经此收口（真名仍优先：
  // desc 在前，本表只兜 desc 也空的极端态）
  const _AGENT_LABEL = { executor: '执行', coder: '编程', designer: '设计', dev: '开发', reviewer: '审核', 'general-purpose': '通用子代理', Task: '子代理', SendMessage: '协作代理' };
  // （用户实锤「SendMessage 往来的代理显示成 Task，要求显示原名」）：
  // to 形态三收——角色名（reviewer/designer）出中文短名；已知 agentId/taskId
  // 反查本会话档案原名；其余原样（超长 id 截短）。供 SendMessage 续派建档
  // 补 desc（tab 名/状态胶囊/agentline 全链显示走档案 desc，此处修好全好）
  function _peerLabel(to) {
    const t = String(to || '').trim();
    if (!t) return '';
    if (_AGENT_LABEL[t]) return _AGENT_LABEL[t];
    const hit = Object.values(_HG.agents || {})
      .find(a => a && (a.agentId === t || a.taskId === t));
    if (hit) return hit.desc || _AGENT_LABEL[hit.type] || t;
    return t.length > 24 ? t.slice(0, 8) + '…' : t;
  }
  // （用户定调「名字不是必须审核+xxx设计+xxx，而是 AI 派出去的
  // 真实的任务名」）：真实任务内容就是名字本身（不加角色前缀不拼接）——
  // msg 用 SendMessage tool_use 的入参原文，压缩空白后截前 60 字
  // （_peerDesc）；内容缺失才退角色短名（_peerLabel），再无才是终极兜底词
  function _peerDesc(to, msg) {
    const m = String(msg || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    if (m) return m;
    return _peerLabel(to);
  }

export { _AGENT_LABEL, _hgQueueKey, _hgQueueSync, dropQueue, queueOf, setQueue };
export { _hgSessBind, _peerDesc, qEndDrag, queuePump, queuePush, refreshSessions, renderQueue, schemeBadge, setQuote };
export { dropFreshSession, dropSessionRecords, showWelcome, switchTo };
