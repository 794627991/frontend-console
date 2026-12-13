// harness groups.js：回合组（h-grp）的结构、认回与定稿，占位气泡与回合折叠头。
import { ICO, ICO16 } from '../core/icons.js';
import { esc } from '../core/util.js';
import { _hgAskDockEl, _hgFlow, _hgScrollBottom, _hgWrap } from './state.js';
import { _HG, _hDrawerName } from './base.js';
import { attChipsHtml, mdBubble, plainBubble } from './ask-md.js';
import { _hgFmtDur, _histLazyDrop, endThinking, isNearBottom } from './hist.js';
import { _tlExpFlush } from './tools.js';
import { _hgRailSync } from './main.js';
import { turnSourceIcon, turnSourceText } from './turnsource.js';
  function grpFromDom(root, thinkBox, execBox) {
    // ZCode 式回合结构——.h-grp-proc{ .h-turn-head(已工作 Ns › 折叠头) +
    // .h-turn-body{ .h-drawer.think + .h-tl(内联工具时间线) } }。execBox 仅
    // 旧快照（双抽屉结构）恢复用：g.tl=null 走 legacy 兼容渲染
    const tlBox = root.querySelector('.h-tl');
    const turnHead = root.querySelector('.h-turn-head');
    const turnBody = root.querySelector('.h-turn-body');
    const g = {
      root,
      proc: root.querySelector('.h-grp-proc'),
      think: { box: thinkBox, body: thinkBox.querySelector('.h-drawer-body'),
               title: thinkBox.querySelector('.h-drawer-title'),
               stats: thinkBox.querySelector('[data-hg-dslots]') },
      exec: execBox ? { box: execBox, body: execBox.querySelector('.h-drawer-body'),
              title: execBox.querySelector('.h-drawer-title'),
              stats: execBox.querySelector('[data-hg-dstats]'),
              slots: execBox.querySelector('[data-hg-dslots]') } : null,
      tl: tlBox || null,
      head: turnHead || null,
      headBody: turnBody || null,
      headLabel: turnHead ? turnHead.querySelector('.h-turn-label') : null,
      headSub: turnHead ? turnHead.querySelector('.h-turn-sub') : null,
      headTimer: null,
      exp: null,                  // 当前查阅聚组 {el, sum, rows}（renderToolUse 维护）
      t0: turnHead ? (+(turnHead.dataset.t0 || 0) || undefined) : undefined,   // 认回时从折叠头恢复回合起点
      ph: null, phTimer: null, phIdx: 0,
      counts: null,               // null = 未从 dataset 恢复
    };
    // 工具计数挂 .h-tl dataset（旧结构在 exec.stats dataset）
    const cntHost = g.tl || (g.exec && g.exec.stats) || null;
    if (cntHost) {
      try { g.counts = JSON.parse(cntHost.dataset.counts || 'null'); } catch(_) { g.counts = null; }
    }
    // 空壳胶囊不显：无内容的抽屉整体隐藏。新建组本来就 display:none
    // （见 grpEnsure），这里按 body 内容推导——快照恢复 inline style 会在、
    // 回扫接回走现场状态，但旧快照/边界路径没有标记，推导一劳永逸：
    // 空组什么都不显示（比「思考：无 / 执行：无」更干净）。
    const thKids = g.think.body ? g.think.body.children.length : 0;
    const exKids = (g.exec && g.exec.body) ? g.exec.body.children.length : 0;
    const exCnt = g.counts && Object.keys(g.counts).length ? 1 : 0;
    thinkBox.style.display = thKids ? '' : 'none';
    if (execBox) execBox.style.display = (exKids || exCnt) ? '' : 'none';
    // 空时间线不占位（组内只有思考/正文时 proc 区不留白条）
    if (g.tl) g.tl.style.display = (g.tl.children.length || exCnt) ? '' : 'none';
    return g;
  }
  function grpEnsure(live) {
    let g = _HG.grp;
    // histBuilding——原子渲染期组根在游离缓冲里 isConnected 恒
    // false，按 isConnected 判的话每行都重认回新 wrapper（g.exp 全丢、查阅
    // 组碎成单子行墙——用户实锤「没修复好」的根因）；缓冲期内缓冲内元素视为在场
    if (g && g.root && (g.root.isConnected || _HG.histBuilding)) return g;
    // 压缩完成后第一个工作事件回原组续跑（机器续跑同款 reopen，
    // 30min 护栏内）——压缩开始的 grpFinalize 切断的组在这里接回，不新开。
    // compactResume 存归属 sid——只被归属会话消费（其它会话的
    // 工作事件不消费不清除，防跨会话污染：B 误 reopen 自己的组）
    if (_HG.compactResume && _HG.compactResume === _HG.sid) {   // 真值前置防 null===null 假命中
      _HG.compactResume = null;
      const _rg = _hgTurnReopen(true);   // 压缩开始 grpFinalize 切断的组——合法复活场景
      if (_rg) return _rg;
    }
    // 快照恢复（切会话切回）后 _HG.grp 失联 → 扫 flow 最后一个组接回来。
    // 占位动画不重启：正文该到已到才走得到恢复路径。
    // 已定稿的组（dataset.finalized）不接回——正文切组刚定稿旧组，
    // 回扫必须放它过去，让下面新建组承接新回复。
    // 取「最后一个未定稿组」而非 last-of-type——busy 的
    // 流级 spinner（div.hg-spin-row，setBusy 追加在组后）会让活组失去
    // last-of-type=认回落空→幻影双组。容忍尾部非组行（spinner/提示条等）
    const root = [..._hgFlow.querySelectorAll('.h-grp:not([data-finalized])')].pop() || null;
    if (root) {
      const thinkBox = root.querySelector('.h-drawer.think');
      const execBox = root.querySelector('.h-drawer.exec');
      // 新结构无 exec 抽屉——有 .h-tl 即可认回（execBox 仅旧快照在场）
      if (thinkBox && (execBox || root.querySelector('.h-tl'))) { _HG.grp = grpFromDom(root, thinkBox, execBox); return _HG.grp; }
    }
    // 新建组
    const nr = document.createElement('div');
    nr.className = 'h-grp';
    const proc = document.createElement('div');
    proc.className = 'h-grp-proc';
    const thinkBox = document.createElement('div');
    thinkBox.className = 'h-drawer think';
    thinkBox.innerHTML =
      `<button class="h-drawer-head"><span class="h-chev">▸</span>` +
      `<span class="h-drawer-title"><span style="vertical-align:-2.5px">${ICO16.brain}</span> 思考</span>` +
      `<span class="h-tslots" data-hg-dslots></span></button>` +
      `<div class="h-drawer-body"></div>`;
    // ZCode 式回合闭合结构——turn-head 是折叠触发行（工作中 Ns/已工作 X ›），
    // turn-body 包思考抽屉+工具时间线；正文气泡在组根（折叠区外永远可见）
    const turnHead = document.createElement('button');
    turnHead.className = 'h-turn-head';
    turnHead.dataset.hgTurnTgl = '1';
    turnHead.style.display = 'none';
    turnHead.innerHTML =
      `<span class="h-chev">▸</span>` +
      `<span class="h-turn-label">工作中 0s</span>` +
      `<span class="h-turn-sub"></span>`;
    const turnBody = document.createElement('div');
    turnBody.className = 'h-turn-body';
    const tlBox = document.createElement('div');
    tlBox.className = 'h-tl';
    turnBody.appendChild(thinkBox);
    turnBody.appendChild(tlBox);
    proc.appendChild(turnHead);
    proc.appendChild(turnBody);
    // 新组抽屉先隐藏——纯文本回复的组（无思考无工具）
    // 不渲染空壳胶囊+「完成」徽章；有内容时由
    // startThinking / drawerCount 翻回显示。
    thinkBox.style.display = 'none';
    nr.appendChild(proc);
    addRow(nr);
    g = grpFromDom(nr, thinkBox, null);
    g.counts = {};                 // 新组才清；恢复组从 dataset 读
    // 回合起点——回放用 user 行 ts（pendingTurnT0）；live 取当下；
    // 回放无 ts（旧转写缺失）保持 undefined——定稿落无数字「已工作」，
    // 绝不用当前时钟编造（否则工时随刷新增长）。切分组（段内 think/tool
    // 触发 grpEnsure）没有 pendingTurnT0——回放期取当前行 ts（_HG.histLineTs
    // 由 renderHistLine 逐行维护）作段起点，段工时=首末行 ts 差；live 仍取当下时钟
    const _pt0 = _HG.pendingTurnT0;
    _HG.pendingTurnT0 = null;
    g.t0 = (_pt0 > 0) ? _pt0
         : (_HG.openState ? (_HG.histLineTs || undefined) : Date.now());
    // （用户实锤「A切B切A，工作时间异常」）：回放组把真实起点写进
    // DOM——切回重渲后 phResume 经 grpFromDom 只认 DOM dataset.t0，不写则
    // 秒表从「切回那一刻」起算（显示 35s 实际已工作更久）
    if (g.t0 && g.head) { try { g.head.dataset.t0 = String(g.t0); } catch (_) {} }
    if (g.think.stats) g.think.stats.dataset.segCount = '0';
    // 开合恢复不做位置键（跨代际同键碰撞误开+误标 userToggled，详见
    // _tlPlace 注）；思考抽屉重建默认收起，开合态随快照 dataset 忠实序列化
    _HG.grp = g;
    // 压缩开始会把进行中的组定稿（grpFinalize→phRemove 连占位气泡
    // 一起摘掉），压缩后模型继续推理 → startThinking/renderToolUse 在这里
    // 起新组——本轮不是新用户消息，renderUser 的 phStart 不会再触发 →
    // 「自动压缩完成」分割线到首条正文之间一片空白（用户截图红箭头：
    // 自动压缩完成后的提示/气泡又没了）。本轮仍在跑且尚无正文时补回占位，
    // 正文到达 renderAsst 会 phRemove 让位。
    if (_HG.busy && !_HG.asstText) phStart(g);
    return g;
  }
  function thinkSegCount(g) {
    return +((g.think.stats && g.think.stats.dataset.segCount) || 0) || 0;
  }
  // 回合头副位——「· N 思考 · M 工具」（无思考段只显工具）
  function _turnHeadSubPaint(g) {
    if (!g || !g.headSub) return;
    const segN = thinkSegCount(g);
    const toolN = (g.counts ? Object.entries(g.counts)
      // toolN 合计排除 askN——askN 单列「M 提问」（不排除会双计进工具数）
      .filter(([k]) => k !== 'askN')
      .reduce((a, [, b]) => a + b, 0) : 0);
    const parts = [];
    if (segN) parts.push(segN + ' 思考');
    if (toolN) parts.push(toolN + ' 工具');
    // （用户实锤「刷新又没了」）：改读组 counts.askN 持久计数
    // （live=askRender 建卡 +1；hist=renderHistTool 渲染转写 ask 行 +1，
    // 两路互斥），刷新/重渲后计数仍在；「待答」（dock 未答卡）与「N 提问」
    // 独立并行——问过就显示，未答另加待答态
    try {
      const _pend = (typeof _hgAskDockEl !== 'undefined' && _hgAskDockEl
        && _hgAskDockEl.querySelector('.h-ask:not(.done)')) ? 1 : 0;
      const _askN = ((g.counts && g.counts.askN) || 0);
      if (_askN) parts.push(_askN + ' 提问');
      if (_pend) parts.push('待答');
    } catch (_) {}
    g.headSub.textContent = parts.length ? '· ' + parts.join(' · ') : '';
  }
  function thinkSegCountSet(g, n) {
    if (g.think.stats) g.think.stats.dataset.segCount = String(n);
  }
  const _PH_WORDS = ['AI 正在思考中…', 'AI 正在翻阅资料…', 'AI 正在敲代码…',
    'AI 正在整理思路…', 'AI 正在细细品你的话…', 'AI 正在路上狂奔…',
    'AI 正在灵光乍现…', 'AI 马上就好了…'];
  function phStart(g) {
    // （双会话实锤「出现多个占位气泡」）：切会话/重渲竞态会留下多份
    // 占位（跨组游离+组内重复并存）——建/认领前全局清场：同屏只允许一份
    // 占位，且必须属于当前活动组
    try {
      _hgFlow.querySelectorAll('.h-msg.asst.ph').forEach(el => {
        if (!g.root || !g.root.contains(el)) el.remove();
      });
    } catch (_) {}
    const frozenAll = g.root ? g.root.querySelectorAll(':scope > .h-msg.asst.ph') : [];
    frozenAll.forEach((el, i) => { if (i > 0) el.remove(); });
    if (!g.ph) {
      // 先认领快照恢复留下的冻结占位（grpFromDom 丢了引用），
      // 认不到再新建——否则 phResume 后会叠出第二个占位气泡
      const frozen = frozenAll[0] || null;
      if (frozen) g.ph = frozen;
      else {
        const d = document.createElement('div');
        d.className = 'h-msg asst ph';
        d.innerHTML = `<div class="h-bubble"><span class="hg-ph-word" data-hg-phw>AI 正在思考中…</span><span class="hg-ph-dots"><i></i><i></i><i></i></span></div>`;
        g.root.appendChild(d);
        g.ph = d;
      }
    }
    phStopTimer(g);
    g.phIdx = 0;
    // （用户实锤「发完消息后首个占位气泡不贴底，直到弹出正文气泡才贴底」）：
    // 占位是**组内追加**（g.root.appendChild），不走 addRow，因此不带拽底——
    // 组根下凭空多出一行高度，视图停在原位，占位被推到可视区下方；等首条
    // 正文 renderAsst 走 addRow 才补上拽底，于是表现为「气泡一到就贴底」。
    // 非 force：用户真翻上去看历史（stickBtm=false 且 gap>150）时不打扰；
    // 历史重建期 noScroll=true 同样被 _hgScrollBottom 自身短路。
    _hgScrollBottom();
    g.phTimer = setInterval(() => {
      if (!g.ph || !g.ph.isConnected) { phStopTimer(g); return; }
      g.phIdx = (g.phIdx + 1) % _PH_WORDS.length;
      const w = g.ph.querySelector('[data-hg-phw]');
      if (w) w.textContent = _PH_WORDS[g.phIdx];
    }, 3500);
  }
  function phStopTimer(g) {
    if (g && g.phTimer) { clearInterval(g.phTimer); g.phTimer = null; }
  }
  function phRemove(g) {
    phStopTimer(g);
    if (g && g.ph) { g.ph.remove(); g.ph = null; return; }
    // 快照恢复的组 ph 引用是 null（grpFromDom 丢引用），但 DOM 里
    // 可能残留冻结占位——SSE 补放的 assistant 正文渲染时要把物理元素一并清掉，
    // 否则冻结的「AI 正在思考中…」和真实答案同时挂屏。
    if (g && g.root) {
      const frozen = g.root.querySelector(':scope > .h-msg.asst.ph');
      if (frozen) frozen.remove();
    }
  }
  function phResume(forceBusy) {
    // busy 真值由显式参数携带——调用方常在
    // setBusy 回填前调（switchTo 入口已置 false），读 _HG.busy 恒 false=三处
    // 门控全失效（头不亮/正文早退）。参数优先，_HG.busy 兜底
    const _busy = (forceBusy === true) || _HG.busy;
    // 已有活的组对象且占位在屏（从未切走）→ 不用救，重开 timer 反而双计时
    // 认回选择器与 grpEnsure 同款——last-of-type 会被 busy 的
    // 流级 spinner（div.hg-spin-row）打断，改取最后一个未定稿组
    const root = [..._hgFlow.querySelectorAll('.h-grp:not([data-finalized])')].pop() || null;
    if (_HG.grp && _HG.grp.root === root && _HG.grp.ph && _HG.grp.ph.isConnected) return;
    // 待答 ask 卡在场=可见占位（等用户选择），不复暖「正在
    // 思考」气泡——两者并存是状态谎言。ask 守卫只拦 phStart（占位气泡）
    // 不拦 _turnHeadShow——拦整个函数的话「工作中」回合头都不亮（ask 在场
    // 的 busy 切回头永久缺失）；头是回合状态载体，与 ask 并存不冲突
    //（CLI 同回合阻塞等选择，工时照走）
    const _askHold = !!(_hgWrap && _hgWrap.querySelector('.h-ask:not(.done)'));
    if (!root) {
      // 尾部没有活组 = transcript 重建的 busy 会话末行是 user（renderUser
      // (live=false) 不建组）——等价于「刚发完消息」：建组 + 占位。
      // 调用方必须已确认 busy，否则会凭空造出占位气泡。
      const g = grpEnsure(true);
      phStart(g);
      // （用户最后通牒「三件套一个不能少」）：busy 时新建组也必须亮
      // 「工作中」头+秒表——不亮头=「一点消息没有时切回只剩占位、头全无」
      if (_busy) _turnHeadShow(g);
      return;
    }
    const thinkBox = root.querySelector('.h-drawer.think');
    const execBox = root.querySelector('.h-drawer.exec');
    // think 抽屉缺失直接放弃（grpFromDom 对 thinkBox 无条件
    // 解引用会抛）——认回条件与 grpEnsure 对齐：think 在场 + （旧 exec 或新 tl）。
    // 放弃认回≠放弃头——无思考段的活组（工具直开回合）
    // 头也要亮（用户实锤形态），亮头只需要 root+head 不需要组对象
    if (!thinkBox || (!execBox && !root.querySelector('.h-tl'))) {
      if (_busy) {
        const _h2 = root.querySelector(':scope > .h-grp-proc > .h-turn-head');
        if (_h2 && _h2.style.display === 'none') {
          _h2.style.display = '';
          const _lbl2 = _h2.querySelector('.h-turn-label');
          const _t02 = +(_h2.dataset.t0 || 0);
          if (_lbl2 && _t02) _lbl2.textContent = '工作中 ' + _hgFmtDur((Date.now() - _t02) / 1000);
          if (!_h2._hdT && _t02) _h2._hdT = setInterval(() => {
            const _gp2 = _h2.closest('.h-grp');
            if (!_h2.isConnected || !_gp2 || _gp2.dataset.finalized) {
              clearInterval(_h2._hdT); _h2._hdT = null; return;   // 定稿自查停
            }
            _lbl2.textContent = '工作中 ' + _hgFmtDur((Date.now() - _t02) / 1000);
          }, 1000);
          if (_h2._hdT) (_HG.turnTicks || (_HG.turnTicks = [])).push(_h2._hdT);
        }
      }
      return;
    }
    // busy 是事实源——正文在场≠回合结束（中间 text 块/并行工具都
    // 会落正文），busy 时绝不早退，头必须亮。仅非 busy（冻结完成态）保留
    // 早退语义（正文=最终回复已出）
    if (!_busy && root.querySelector(':scope > .h-msg.asst:not(.ph)')) return;
    const g = grpFromDom(root, thinkBox, execBox);
    _HG.grp = g;
    // 认回的活组若正跑（折叠头在场）→ 重启「工作中」秒表（timer 不随
    // innerHTML 快照携带，切回不补就是死表）。不设 display!=='none' 外层
    // 条件——它挡住 _turnHeadShow 自身的显头逻辑（display==='none' 正是要
    // 它翻开的场景）
    if (_busy) _turnHeadShow(g);
    // （用户实锤「AI工作中的气泡没了」）：busy 时占位
    // 复暖不看过程行——思考/工具行不让位，占位保留到正文到达
    //（renderAsst phRemove）；非 busy（冻结回放）摘除占位（正文已接管）
    if (!_busy && g.tl && g.tl.children.length) { phRemove(g); return; }
    if (_askHold) return;   // ask 在场不复暖占位气泡（头不受影响）
    phStart(g);     // 冻结占位由 phStart 认领复用（不新建第二个）
  }
  // ZCode 式回合折叠头（AssistantHistoryStatus 同款）——首条工作行到位
  // 即亮「工作中 Ns」实时秒表；定稿改冻结文案「已工作 X」（工时优先取 CLI
  // result.duration_ms，缺省回退本地差值——历史工时绝不吃当前时钟，否则刷新
  // 后「已工作」会随时间继续增长）。
  // 回放路径（hist=true）不定稿前不亮头（重建瞬间成百上千组，秒表空转纯浪费）
  function _turnHeadShow(g, opts) {
    if (!g || !g.head) return;
    opts = opts || {};
    if (g.head.style.display === 'none') {
      g.head.style.display = '';
      if (g.t0) g.head.dataset.t0 = String(g.t0);
    }
    // 秒表只走 live（流式期 openState=null）；回放重建期 openState 在场——
    // 成百上千组各挂定时器纯空转。认回复跑（phResume）headTimer 已在则不叠
    if (!opts.hist && !g.headTimer) {
      // （用户实锤「切回瞬间工作时间归 0」）：t0 缺失时不编造 Date.now()
      // ——编造=秒表从当前时刻起算，切回/补尾窗口期 label 闪「工作中 0s」
      //（真实 t0 在 dataset/行 ts，随后接管又跳回真值=归 0 闪烁）。t0 缺失=
      // 工时事实不可考，保持静态 label 不启动秒表（绝不用当前时钟编造），
      // 真值到位的认回路径（grpFromDom dataset.t0）不受影响。
      if (!g.t0) return;
      // （用户实锤「重渲后头闪 工作中0s」）：首帧立即写正确值——interval
      // 首跳要等 1s，认回瞬间的初值「工作中 0s」（渲染器默认）会停留一秒
      // 才被真值覆盖。
      if (g.headLabel) g.headLabel.textContent = '工作中 ' + _hgFmtDur((Date.now() - g.t0) / 1000);
      g.headTimer = setInterval(() => {
        if (!g.headLabel || !g.head.isConnected) { clearInterval(g.headTimer); g.headTimer = null; return; }
        g.headLabel.textContent = '工作中 ' + _hgFmtDur((Date.now() - (g.t0 || Date.now())) / 1000);
      }, 1000);
      (_HG.turnTicks || (_HG.turnTicks = [])).push(g.headTimer);
    }
  }
  function _turnHeadStop() {
  // 清场同时清游离 interval 的元素属性标记（keepDom reset 后 DOM
  // 保留，属性残留会让早退分支误判「表已在跑」不再起新表）
  // 清场钩子：切会话/SSE reset 时收掉全部秒表
    ((_HG.turnTicks) || []).forEach(clearInterval);
    _HG.turnTicks = [];
  }
  function drawerCount(toolName) {
    const g = grpEnsure(true);                  // 计数进当前组
    if (!g.counts) g.counts = {};
    const n = _hDrawerName(toolName);
    g.counts[n] = (g.counts[n] || 0) + 1;
    if (g.tl) {
      // 计数进折叠头副位（「· N 工具」），时间线随首行翻显。
      // 回放重建期（openState 在场）不亮头：秒表会显示假「工作中 0s」，
      // 头只在 grpFinalize 定稿时以冻结工时亮出
      g.tl.style.display = '';
      g.tl.dataset.counts = JSON.stringify(g.counts);   // 快照恢复用
      if (!_HG.openState) _turnHeadShow(g);
      _turnHeadSubPaint(g);                     // 副位带思考计数（· N 思考 · M 工具）
    } else if (g.exec) {
      // 旧快照恢复的组：chips 进旧执行抽屉头（字节级兼容旧快照）
      g.exec.box.style.display = '';
      const entries = Object.entries(g.counts);
      const shown = entries.slice(0, 8).map(([k, v]) => `<span class="h-drawer-chip">${esc(k)}×${v}</span>`).join('');
      g.exec.stats.innerHTML = shown + (entries.length > 8 ? '<span class="h-drawer-chip">…</span>' : '');
      g.exec.stats.dataset.counts = JSON.stringify(g.counts);
    }
    _hgScrollBottom();
  }
  // 最近一次成功定稿的组根——中断回退的身份锚。grpFinalize 末尾会
  // 清 _HG.grp，marker/终态/本地收尾的后续调用必须靠它重新定格（空壳被摘
  // 的组不会写入此处 → 不会误定格上一回合）。
  let _hgLastFinalizedRoot = null;

  function grpFinalize(auto, opt) {
    opt = opt || {};
    let g = _HG.grp;
    // 中断收尾常发生在活组已随 result 终态定稿/置空之后
    // （停止→CLI result success 先到→组定稿、_HG.grp 清空→本地收尾/中断
    // marker 后到）。此处早退的话「已停止」永远写不上——最终头停在
    // 「已工作」。中断语义下回退定位最后一个组重新定格（幂等：只重写
    // 组头文案/亮头，不改 DOM 结构）。
    if (!g && opt.interrupted && typeof _hgFlow !== 'undefined' && _hgFlow) {
      try {
        // 必须用「本回合」身份（targetRoot=最近定稿组根）——无校验取 flow
        // 末组会把上一个已完成回合的组误改成「已停止」并重算时长。
        let _root = (opt.targetRoot
                     && opt.targetRoot.parentNode === _hgFlow)
          ? opt.targetRoot : null;
        if (!_root && _hgLastFinalizedRoot
            && _hgLastFinalizedRoot.parentNode === _hgFlow)
          _root = _hgLastFinalizedRoot;   // 终态/本地收尾不带 target 时兜底

        const _tb = _root && _root.querySelector('.h-drawer.think');
        const _eb = _root && _root.querySelector('.h-drawer.exec');
        if (_root && _tb && (_eb || _root.querySelector('.h-tl')))
          g = grpFromDom(_root, _tb, _eb);
      } catch (_) {}
    }
    if (!g) return;
    phRemove(g);
    // 回放态判据（opt.hist 或重建期 openState 在场）前置——_tlExpFlush 与
    // 工时分级共用；尾组定稿发生在 _histRender 的 finally 之后
    //（openState 已清空），必须靠 hist:true 显式传递才不丢回放语义
    const _hist = opt.hist === true || !!_HG.openState;
    _tlExpFlush(_hist);                   // 定稿先冲查阅聚组（头部定格汇总+自动收）
    if (g.headTimer) {
      clearInterval(g.headTimer);
      // 同步从 turnTicks 摘除——只清 interval 不摘 id，数组随回合数无界增长
      if (_HG.turnTicks) _HG.turnTicks = _HG.turnTicks.filter(t => t !== g.headTimer);
      g.headTimer = null;
    }
    // 定稿把组头「思考 N 次」重写为纯文本——流式中带的脉动动画在回复
    // 结束后不能再闪。无思考段的组（空壳抽屉）不动，别把初始标题改写成
    // 「思考 0 次」。
    const _segN = thinkSegCount(g);
    if (g.think.title && _segN > 0)
      g.think.title.innerHTML = '<span style="vertical-align:-2.5px">' + ICO16.brain + '</span> 思考 ' + _segN + ' 次';
    if (g.think.stats) g.think.stats.innerHTML = '<span class="h-tbadge b-done">完成</span>';
    if (g.exec && g.exec.slots) g.exec.slots.innerHTML = '<span class="h-tbadge b-done">完成</span>';
    // 回合折叠头定稿——文案三态（工作中→已工作/已停止），工时优先
    // 事件事实（CLI duration_ms / 回放 endTs 差值），无事实回退本地差值。
    // 纯正文组同样亮「已工作」（用户实锤「极简回复没有工作头，留一块
    // 空白占位」——空白占位不如给一行事实）。折叠仍按原 work 判据
    //（纯正文不折，回复保持直接可见——见下方折体块）
    const _hasText = !!(g.root.querySelector(':scope > .h-msg.asst:not(.ph)')
      || (g.tl && g.tl.querySelector(':scope > .h-msg.asst:not(.ph)')));
    const _hasWork = (_segN > 0) || _hasText ||
      !!(g.counts && Object.keys(g.counts).length);
    // 折叠判据维持原「真工作」（思考/工具）：纯正文组亮头但不折体，
    // 「好」这类最终回复留在折叠头外直接可见
    // （用户实锤「工作中 4s 头挂着、点开什么都没有」）：被打断的回合
    // 无条件定稿头——首 token 前打断的空回合（无思考/工具行，_hasWork=false）
    // 也必须从「工作中 Ns」定格「已停止」，否则秒表停了 label 冻结=永挂；
    // 工时无 durMs 事实时走本地差值（≈打断前真实时长）。
    if (g.head && (_hasWork || opt.interrupted || g.head.style.display !== 'none')) {
      // 追加「头已亮起」判据——live 乐观空组（秒表已在走）定稿时若跳过
      // 此分支，头 label 永久冻结「工作中 Ns」（用户实锤残壳组形态）。回放
      // 空组头 display=none 不命中，维持无头形态不变
      _turnHeadShow(g, { hist: true });         // 兜底：纯思考组不走 drawerCount
      // 工时事实分级——durMs（CLI 冻结）> endTs−t0（回放边界差）> live 时钟
      // 差；回放态绝不吃当前时钟——缺事实时显示无数字的「已工作」，否则旧
      // 会话刷新后「已工作」会随墙上时钟继续增长
      let _dur;
      // 重开组（_hgTurnReopen）的 t0 是回拨值（now−前段工时），
      // endTs/本地时钟两路的差值已含前段——不得再叠 _rd（双重累计发散）；
      // 且要把「定稿→重开」的空闲段剔除，工作窗从重开时刻
      //（reopenAt/dataset.rTs）起算。只有 durMs 事实源（CLI 只报本段）补累计链
      const _rd = g.reopDur || +((g.head && g.head.dataset.rd) || 0);
      const _rAt = g.reopenAt || +((g.head && g.head.dataset.rTs) || 0) || 0;
      if (typeof opt.durMs === 'number' && opt.durMs > 0) {
        _dur = _rd > 0 ? _rd + opt.durMs : opt.durMs;
      } else if (_rAt && _rd > 0) {
        if (typeof opt.endTs === 'number' && opt.endTs > 0)
          _dur = _rd + Math.max(0, opt.endTs - _rAt);
        else if (!_hist) _dur = _rd + Math.max(0, Date.now() - _rAt);
        // else：回放态无事实（回放组不走 reopen，理论不达）——落无数字「已工作」
      } else if (typeof opt.endTs === 'number' && opt.endTs > 0 && g.t0) {
        _dur = Math.max(0, opt.endTs - g.t0);
      } else if (!_hist && g.t0) {
        _dur = Math.max(0, Date.now() - g.t0);
      }
      g.head.dataset.dur = String(_dur || 0);
      if (g.headLabel) {
        const _txt = _dur != null ? (opt.interrupted ? ' · ' : ' ') + _hgTurnDurTxt(_dur) : '';
        g.headLabel.textContent = (opt.interrupted ? '已停止' : '已工作') + _txt;
      }
    }
    // 完成的回合默认收起——对照 ZCode 回合定稿即折叠（整段过程只剩
    // 「已工作 ›」一行）。不按 isNearBottom/hist/_hasWork 门控：那些判据在
    // 回滚重建与快照恢复路径全部漏收（用户实锤「回滚后完成的会话没有收
    // 起来」）；无工作组的空体同样收（保持「定稿=收起」不变式）。定稿收的
    // 是最新段（视口下方），不产生内容上抽的视觉突跳；用户点开的
    //（userToggled，随快照 dataset 序列化）永不强制收
    if (g.headBody && g.head.dataset.userToggled !== '1')
      g.headBody.classList.add('closed');
    // 实时入 tl 的正文——turnEnd 把最后一条提回根区（最终结论折叠态可见
    // + 回滚按钮授予），其余照留时间线保持与思考/工具的时序交错。须在
    // 下方折体块之前跑（提回者即 texts 末位=keep，天然不折）
    if (opt.turnEnd && g.tl) {
      const tlTexts = g.tl.querySelectorAll(':scope > .h-msg.asst');
      const lastT = tlTexts[tlTexts.length - 1];
      // （用户实锤「中间的回复回滚没意义，只有最后的结论才允许回滚」）：
      // 多轮/多次定稿提升的历史结论一律收回回滚资格，只有当前末条保留
      g.root.querySelectorAll(':scope > .h-msg.asst.can-rewind')
        .forEach(m => { if (m !== lastT) m.classList.remove('can-rewind'); });
      if (lastT) { lastT.classList.add('can-rewind'); g.root.appendChild(lastT); }
    }
    // 正文折进折叠区——用户定调「除了最终结论其他全部收起」「一个回合
    // 整合统一计时」「思考和工具调用要有顺序」：回合收尾定稿（turnEnd）
    // 只留组内**最后一条**正文（=回合最终结论）在折叠头外，更早的中间正文
    // 按到达锚点（renderAsst 记的 _tlAt）插回时间线，与思考段/工具行全程
    // 交替有序；中段边界定稿（压缩/协作——回合还在继续）全部折进。旧结构
    // 组（无 turn-body）保持原样不折（快照兼容降级）。纯正文组（无思考无
    // 工具→_hasWork=false→头永不亮）不折——折进「无头+收体+空时间线」的
    // 三重隐藏里内容彻底不可达；纯正文本就是该组的全部可见内容，照常留在根区
    if (g.headBody && (_segN > 0 || (g.counts && Object.keys(g.counts).length))) {
      const texts = g.root.querySelectorAll(':scope > .h-msg.asst:not(.ph)');
      const keep = opt.turnEnd ? texts[texts.length - 1] : null;
      const tl = g.tl;
      let _shift = 0;   // 先插回的正文把后续锚点整体后移
      texts.forEach(m => {
        if (m === keep) return;           // 最终结论留根区，不参与插回
        const at = +(m._tlAt);
        if (tl && Number.isFinite(at) && at >= 0 && at <= tl.children.length) {
          if (tl.style.display === 'none') tl.style.display = '';   // 防御：空 tl 的内联 none 遗留
          tl.insertBefore(m, tl.children[Math.min(at + _shift, tl.children.length)] || null);
          _shift++;
        } else {
          g.headBody.appendChild(m);      // 无锚点（快照恢复态）回落体尾
        }
      });
    }
    // 纯思考/工具组（整组没有正文气泡）定稿时补一行弱提示——模型常连跑
    // 几十轮工具（text 全是占位被过滤），组头下面悬空看着像回复丢了（用户
    // 实测困惑点）。组内有子代理段也不补——段内气泡就是可见回复，再挂
    // 「无文字回复」自相矛盾。正文判定放宽到任意深度（中段定稿已把正文折
    // 进体，:scope 直查会误判「无正文」）；提示行随正文折进体。防重同样按
    // 任意深度查——提示挂在 headBody 内，只查根区永远查不到，同组重复定稿
    // 会反复补（用户截图「怎么这么多」）。已有旧提示时先清多余（自愈），
    // 只留首条。
    const _oldTips = g.root.querySelectorAll('.h-grp-notext');
    for (let _ti = 1; _ti < _oldTips.length; _ti++) _oldTips[_ti].remove();
    if (!_oldTips.length && !g.root.querySelector('.h-msg.asst:not(.ph)') &&
        ((_segN > 0) || (g.counts && Object.keys(g.counts).length))) {
      const tip = document.createElement('div');
      tip.className = 'h-grp-notext';
      tip.textContent = '（本轮为思考/工具操作，无文字回复）';
      (g.headBody || g.root).appendChild(tip);
    }
    // 用户手动开过不强制收；自动收只在用户在底部跟读时（既有判据，按组生效）
    if (auto) {
      if (g.think.box.dataset.userToggled !== '1' && isNearBottom()) g.think.box.classList.remove('open');
      if (g.exec && g.exec.box.dataset.userToggled !== '1' && isNearBottom()) g.exec.box.classList.remove('open');
    }
    g.root.dataset.finalized = '1';   // 已定稿——grpEnsure 回扫不得接回
    _hgLastFinalizedRoot = g.root;    // 中断回退身份锚
    // 定稿墙钟——_hgTurnReopen 的 30min 护栏事实源（回放态不吃时钟原则同
    // 工时阶梯；老快照无 fTs 时 reopen 放行=宽口径，铁律优先）
    if (!_hist) g.root.dataset.fTs = String(Date.now());
    _HG.grp = null;      // 下轮 renderUser 开新组
  }
  // （用户实锤「被分割成两个工作区」）：发送失败回滚时，乐观渲染开的
  // 空组必须随气泡一起拆——只 grpFinalize 的话空组（_hasWork=false）定稿
  // 跳过头定格，头 label 永久冻结「工作中 Ns」，且组已落 finalized，补发的
  // 新气泡+新组 append 在它后面，流里留下
  // [空壳组·工作中1s][气泡][真组] 的分裂观感。此处只拆「零内容」的组：
  // 有思考/工具/正文/子段的组是真工作，照旧 grpFinalize 定格保留
  function _hgRollbackTurn(el) {
    try { el.remove(); } catch (_) {}
    const g = _HG.grp;
    if (!g || !g.root || !g.root.isConnected) return;
    const _empty = !(g.think.body && g.think.body.children.length)
      && !(g.tl && g.tl.children.length)
      && !g.root.querySelector('.h-msg.asst:not(.ph)');
    if (_empty) {
      if (g.headTimer) {
        clearInterval(g.headTimer);
        if (_HG.turnTicks) _HG.turnTicks = _HG.turnTicks.filter(t => t !== g.headTimer);   // 同 grpFinalize：摘 id 防数组无界涨
        g.headTimer = null;
      }
      g.root.remove();
      _HG.grp = null;
      return;
    }
    grpFinalize(false, { turnEnd: true });
  }
  // 终结类事件（result/interrupted/exit）的尾组认回——快照恢复后回合在切
  // 走期间结束，_HG.grp 为空会让 grpFinalize 早退、尾组永不定稿（冻结
  // 「工作中」秒表+开体+冻结占位）。判据与 phResume 同款（未定稿 + think
  // 抽屉 + 时间线在场；纯文本尾组无工作区本就无需定稿）。返回是否认回——
  // 认回方据此传 hist:true（工时缺事实落无数字「已工作」，不用当前时钟
  // 虚增「回合结束到切回」的空闲段）
  function _hgTailAdopt() {
    if (_HG.grp) return false;
    const root = [..._hgFlow.querySelectorAll('.h-grp')].pop();
    const tb = root && root.querySelector(':scope > .h-grp-proc > .h-turn-body > .h-drawer.think');
    if (root && !root.dataset.finalized && tb && root.querySelector('.h-tl')) {
      _HG.grp = grpFromDom(root, tb, null);
      return true;
    }
    return false;
  }
  // ==================== 机器续接的回合重开（ask 答后 / 协作回传·任务通知）====
  // 铁律：只有用户手打输入才是回合边界。ask 答后 / 协作回传 / 任务通知唤醒的
  // 继续工作回到原回合——最后一个已定稿组重开（un-finalize）：摘 finalized、
  // 秒表按定稿工时累计链续走（t0=now−前段工时，等待/空闲段不计入工时——区别
  // 于「原 t0 续走」的虚增口径）、折叠体展开。30min 护栏（fTs 定稿墙钟）：真实
  // 工作期断层后的机器唤醒开新头才诚实；老快照无 fTs 放行（宽口径，铁律优先）。
  // 历史重建期禁用（历史侧靠 sysnote/peer 行不定稿自然合并）。幂等：活组直接返。
  const _HG_REOPEN_MAX_GAP_MS = 30 * 60 * 1000;
  function _hgTurnReopen(allowFinalized) {
    if (_HG.openState) return null;
    if (_HG.grp && _HG.grp.root && _HG.grp.root.isConnected) return _HG.grp;
    // （用户实锤「上一回合已结束，没收起来」秒表续走）：默认不接已定稿组
    // ——init/cli_stream 的新轮把上一组删 finalized 复活=完结回合被拉回
    // 「工作中」。复活仅限两个合法续跑场景显式放行：peer 协作回传
    //（空闲期回传续跑落原组）/ compactResume（压缩开始切断的组接回）。
    const root = [..._hgFlow.querySelectorAll(allowFinalized
      ? '.h-grp' : '.h-grp:not([data-finalized])')].pop();
    if (!root) return null;
    const tb = root.querySelector(':scope > .h-grp-proc > .h-turn-body > .h-drawer.think');
    if (!tb || !root.querySelector('.h-tl')) return null;   // 旧结构/异常组不接（同 _hgTailAdopt 判据）
    if (!root.dataset.finalized) {          // 未定稿——grpEnsure 认回即可，这里只补头秒表
      _HG.grp = grpFromDom(root, tb, null);
      _turnHeadShow(_HG.grp);
      return _HG.grp;
    }
    const _fTs = +(root.dataset.fTs || 0);
    if (_fTs && Date.now() - _fTs > _HG_REOPEN_MAX_GAP_MS) return null;
    delete root.dataset.finalized;
    const g = grpFromDom(root, tb, null);
    const _acc = Math.max(0, +((g.head && g.head.dataset.dur) || 0));   // 前段定稿工时
    g.reopenAt = Date.now();                // 工作窗起点（finalize 剔空闲段用）
    g.t0 = Date.now() - _acc;               // 累计链：秒表从前段工时续走
    g.reopDur = _acc;
    if (g.head) {
      g.head.dataset.t0 = String(g.t0);     // 显式回写（_turnHeadShow 只在头曾隐藏时写 t0）
      g.head.dataset.rd = String(_acc);     // 随快照走——恢复后 result 仍能合计
      g.head.dataset.rTs = String(g.reopenAt);
      g.head.dataset.dur = String(_acc);
      if (g.headLabel) g.headLabel.textContent = '工作中 ' + _hgFmtDur(_acc);   // interval 首跳要 1s
    }
    if (g.headBody) g.headBody.classList.remove('closed');
    // 合并回合的末段 result 会重插查阅胶囊——旧段残留必删防双条
    g.root.querySelectorAll('.h-turnsum').forEach(x => x.remove());
    _HG.grp = g;
    _turnHeadShow(g);                       // 重启秒表（定稿已清 headTimer）
    return g;
  }

  // 回合工时文案（ZCode formatConversationWorkDuration 口径：N 秒/N 分 N 秒/N 时 N 分）
  function _hgTurnDurTxt(ms) {
    let s = Math.max(0, Math.round(ms / 1000));
    if (s < 60) return s + ' 秒';
    const m = Math.floor(s / 60); s %= 60;
    if (m < 60) return m + ' 分' + (s ? ' ' + s + ' 秒' : '');
    const h = Math.floor(m / 60);
    return h + ' 时 ' + (m % 60) + ' 分';
  }
  function drawerAppend(el, kind) {
    const g = grpEnsure(true);
    if (kind === 'think') g.think.body.appendChild(el);
    else if (g.tl) g.tl.appendChild(el);            // 工具行进内联时间线
    else if (g.exec) g.exec.body.appendChild(el);   // 旧快照组：回落旧执行抽屉
    _hgScrollBottom();
  }
  function hideWelcome() {
    const w = _hgFlow.querySelector('.hg-welcome');
    if (w) w.remove();
  }
  function addRow(el) {
    hideWelcome();
    _hgFlow.appendChild(el);
    _hgScrollBottom();
    return el;
  }
  function _timeFmt(ms) {
    const d = new Date(ms), n = new Date();
    const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    const sameDay = (a, b) => a.getFullYear() === b.getFullYear() &&
      a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
    if (sameDay(d, n)) return hm;
    const yst = new Date(n); yst.setDate(n.getDate() - 1);
    if (sameDay(d, yst)) return '昨天 ' + hm;
    const md = (d.getMonth() + 1) + '月' + d.getDate() + '日';
    return d.getFullYear() === n.getFullYear() ? md + ' ' + hm
      : d.getFullYear() + '年' + md + ' ' + hm;
  }
  function _maybeTimeBar(ms, host) {
    if (!ms) return;
    if (ms - (_HG.lastTs || 0) < 5 * 60 * 1000) return;
    _HG.lastTs = ms;
    const t = document.createElement('div');
    t.className = 'h-time';
    t.dataset.ms = String(ms);
    t.textContent = _timeFmt(ms);
    (host || _hgFlow).appendChild(t);
  }
  // （用户需求「单会话超 20 轮进只读」+ 实锤「用户消息没跟着删」）：主窗口
  // 只保留最近 20 轮。一轮 = user 消息 + AI 回复组，裁剪时整块移除（user
  // 消息与 .h-grp 是 flow 的兄弟节点不是嵌套关系——只删 .h-grp 会留下孤儿
  // user 消息）。裁剪后顶部插归档提示
  function _trimOldTurns() {
    if (_HG.readonly) return;   // （用户实锤「只读模式也只能看到最近20条」）只读视图=看全量历史，裁剪只属于主窗口
    const MAX = 20;
    const all = Array.from(_hgFlow.children);
    let grpCount = 0;
    let keepFrom = -1;
    // 从尾往前数 .h-grp，找到第 MAX 个的位置（含）→ 它之前的全删
    for (let i = all.length - 1; i >= 0; i--) {
      const cl = all[i].classList;
      if (cl && cl.contains('h-grp')) {
        grpCount++;
        if (grpCount === MAX) { keepFrom = i; break; }
      }
    }
    if (keepFrom <= 0) return;   // 不超限或无可删
    // （用户实锤「不可能只有3轮这么少」）：归档数不能按本次删的节点数
    //（time条+user消息+grp 混计）计——窗口化渲染下 flow 只有尾部一小段，
    // 数字远小于真实归档量。_HG.histAll 在场（hist 渲染/重建）按全量 user
    // 轮数精确重算；live 追加（histAll 滞后）按本次删除的整轮 grp 数累加
    let cutGrps = 0;
    for (let i = 0; i < keepFrom; i++) {
      if (all[i].classList && all[i].classList.contains('h-grp')) cutGrps++;
      all[i].remove();
    }
    if (_HG.histAll) {
      // 归档条计数真源优先（histcache 自插点同口径）——v4 尾窗计数会算出
      // 0，全量真源在服务端 turnsTotal（histArchiveTurns）；窗内计数只在
      // 无真源（V3 转写路）时兜底
      const _srcTotal = (typeof _HG.histArchiveTurns === 'number'
                         && _HG.histArchiveTurns > 0) ? _HG.histArchiveTurns : null;
      let total = 0;
      for (const l of _HG.histAll)
        if (l && l.role === 'user' && String(l.text || '').trim()) total++;
      _HG.archivedTurns = Math.max(cutGrps,
        (_srcTotal || total) - grpCount);
    } else {
      _HG.archivedTurns = (_HG.archivedTurns || 0) + cutGrps;
    }
    // 顶部插归档提示（点击经全局事件转给 main 闭包内的 HgRO.enter——
    // fc/fc2 跨脚本不可达）
    _hgFlow.querySelectorAll(':scope > .h-archive-hint').forEach(x => x.remove());
    const hint = document.createElement('div');
    hint.className = 'h-archive-hint';
    hint.innerHTML = '<span style="vertical-align:-2.5px">' + ICO16.upload + '</span> 前 ' + _HG.archivedTurns + ' 轮已归档——点击进入只读模式查看';
    hint.style.cursor = 'pointer';
    hint.onclick = () => document.dispatchEvent(new CustomEvent('hg-ro-enter'));
    _hgFlow.insertBefore(hint, _hgFlow.firstChild);
  }

  // 10.7GB 内存事故治理（用户令：子代理/SSE 无论怎么跑内存不能爆炸）：
  // 20 轮窗口内的 live 工具行/思考段全程展开——20 轮审查实测 5 万节点常驻
  //（SSE 结束、窗格全收后不回落：会话流是聊天历史，没有"收起即卸载"）。
  // 复用既有懒渲染语义（用户手动点折叠头=_histLazyDrop 丢体保壳、点开
  // _histLazyFill 从 histAll 账回填）——把"离屏且展开"的历史行自动收起：
  // 与用户自己收起完全同机制，数据零丢失。无 hi/raw 标记的流式行不碰
  // （丢了无法恢复，_histLazyDrop 自身语义）
  function _histCollapseOffscreen() {
    try {
      if (_HG.readonly || !_hgFlow) return 0;
      const vr = _hgFlow.getBoundingClientRect();
      const lim = vr.top - Math.max(600, vr.height * 2);   // 离屏 2 屏以上才收
      let n = 0;
      _hgFlow.querySelectorAll('.h-tool.open, .h-think-seg.open').forEach(el => {
        const r = el.getBoundingClientRect();
        if (r.bottom > lim) return;                        // 近屏区不收
        if (el.dataset.userToggled === '1') return;        // 用户手动展开的尊重
        el.classList.remove('open');
        _histLazyDrop(el);
        n++;
      });
      if (n > 30) { try { console.info('[harness] 离屏回收 ' + n + ' 块'); } catch (_) {} }
      return n;
    } catch (_) { return 0; }
  }

  // 回合边界——新的一个回合开始：此前展开的已完成组收起、上一组定稿、下一组的
  // 起点与时间条、裁掉超额的旧回合。用户回合（renderUser）与被叫醒的回合
  // （renderTurnSource）共用，区别只在谁给出这个边界的时刻
  function turnBoundary(tsMs, live) {
    // 撤销压缩续跑标志——新回合开始后不许误接回压缩前的旧组；只清归属本会话
    // 的标志（防误清别的会话的）
    if (_HG.compactResume && _HG.compactResume === _HG.sid) _HG.compactResume = null;   // 真值前置
    // （用户实锤「多轮来回后已完成的工作不会自动收起」）：真新
    // 回合=注意力已转移——此前展开的已完成组（含用户点开过的 userToggled，
    // 「永不强制收」在多轮回合推进场景过期）统一收起，屏幕只留
    // 当前回合与最终结论。仅 live 路收（回放渲染的收起由渲染器 finally 统一管）
    if (live !== false)
      _hgFlow.querySelectorAll('.h-grp[data-finalized="1"]').forEach(gp => {
        const tb = gp.querySelector(':scope > .h-grp-proc > .h-turn-body');
        if (tb) tb.classList.add('closed');
      });
    // 定稿带回合终点——回放用该回合最后一次活动的行 ts
    //（_HG.histActTs，renderHistLine 逐行维护；给出边界的那一行自身不算活动）——
    // 工时=回合真实工作窗，不含「回合结束到下一回合开始」的空闲
    //（endTs 取下一条边界的 ts 会虚增工时）；live 用当下时刻
    grpFinalize(false, {
      endTs: (live === false)
        ? ((_HG.histActTs > 0 ? _HG.histActTs : (tsMs > 0 ? tsMs : Date.now())))
        : Date.now(),
      hist: live === false,
      turnEnd: true,            // 回合边界——上回合最终正文留在折叠头外
    });
    _HG.pendingTurnT0 = (tsMs > 0 && live === false) ? tsMs : 0;   // live 记 0（grpEnsure 取当下）；回放缺 ts 保持 0→undefined
    _maybeTimeBar(tsMs || Date.now());        // 微信式时间条（回合前）
    endThinking();
    // （用户需求「单会话超 20 轮进只读」）：主窗口只保留最近 20 轮
    // ——超出的从 DOM 移除（转写仍完整，只读模式拉全量可看）。每次新回合
    // 边界时裁剪一次
    _trimOldTurns();
    _tlExpFlush(!!_HG.openState);   // 回合边界定稿上回合查阅组——思考不断组后，
                                    // 开放组的头部定格必须由边界行兜底
                                    //（头部定格为桶汇总 + 回放态自动收起）
    _HG.asstText = false;                     // 本轮 AI 尚未输出文本（占位/组头判据）
  }

  // 被叫醒的回合的边界与来源行（用户拍板「独立回合，带来源头」）：成员回报、
  // 后台任务完成开的回合没有用户气泡，上一组在这里定稿、之后的工作进新组，
  // 这一弱化的系统行说明它由谁叫醒
  function renderTurnSource(origin, tsMs, live) {
    turnBoundary(tsMs, live);
    const d = document.createElement('div');
    d.className = 'h-switch hg-turnsrc';
    d.innerHTML = '<span></span><i><span style="vertical-align:-2.5px">'
      + (ICO16[turnSourceIcon(origin)] || '') + '</span> '
      + esc(turnSourceText(origin)) + '</i><span></span>';
    addRow(d);
  }

  function renderUser(text, images, files, live, tsMs) {
    turnBoundary(tsMs, live);
    const d = document.createElement('div');
    d.className = 'h-msg user';
    if (images?.length || files?.length) {
      const at = document.createElement('div');
      at.className = 'h-bubble-atts';
      at.innerHTML = attChipsHtml(images, files);   // 点击 Lightbox 由 flow 委托
      d.appendChild(at);
    }
    // （用户最后定调）：只发图不带文字 → 气泡照出
    // 默认占位文案「（图片/附件，见上方）」——图片 chips 在气泡上方、可随
    // 时点开预览；历史里唯一不许出现的是 [Image: source: …] 链接行（转写侧
    // 丢弃 + 前端防线，与此处无关）。占位文案不用 md 星号（用户气泡
    // 已纯文本化，星号会原样露出）
    const body = (text && text.trim()) || ((images?.length || files?.length) ? '（图片/附件，见上方）' : '');
    // （用户拍板）：用户气泡纯文本渲染（plainBubble）——贴 diff/注释
    // 的行首 # 不再被 md 解析成大标题（用户实锤满屏大字「太难看」）
    d.appendChild(plainBubble(body));
    // （用户需求）：超长消息自动折叠——贴大段 diff/引用时整屏被一
    // 条气泡占满。默认收起（限高+渐隐+「展开 ▾」），点开全文/再收起；按钮
    // 走 flow 委托（快照 onclick 不序列化），折叠态 class 随快照恢复
    if (String(text || '').trim().length > 300) {
      d.classList.add('longfold');
      const fb = document.createElement('button');
      fb.className = 'h-fold-btn';
      fb.dataset.hgFold = '1';
      fb.innerHTML = '展开全文 ▾';
      d.appendChild(fb);
    }
    // 一键重发 + 编辑后重发——原始内容存 dataset（属性可随
    // innerHTML 快照恢复），钮 hover 显示，点击走 flow 委托
    d.dataset.rtext = text || '';
    d.dataset.ratts = JSON.stringify({ images: images || [], files: files || [] });
    const acts = document.createElement('div');
    acts.className = 'h-macts';
    // （用户定调）：与 AI 消息同构——hover 下方右对齐浮现；
    // 复制 + 重发 + 编辑后重发（原文/附件填回输入框）
    acts.innerHTML =
      '<button class="h-mico h-ucopy" title="复制这条消息">' + ICO.copy + '</button>' +
      '<button class="h-mact h-resend" title="重发这条消息">↻</button>' +
      '<button class="h-mact h-edit" title="编辑后重发（原文+附件填回输入框）">' + ICO.pencil + '</button>';
    d.appendChild(acts);
    if (live !== false) d.classList.add('hg-enter');   // live 新行淡入动画（hist 重建 live=false 不播）
    addRow(d);
    if (live !== false) {
      // （用户需求「整个会话所有 AI 结论都可回滚」）：新回合开跑不收回
      // 历史回合结论的回滚钮（后端本就按 rwa 锚定位任意回合截断）；「组内
      // 只认末条结论、中间输出无资格」的约束仍在 grpFinalize turnEnd 不变
      const g = grpEnsure(true);
      phStart(g);                              // AI 未输出前的活泼占位（每轮独立）
      _turnHeadShow(g);                        // （用户实锤）消息发出第一时间亮
                                               // 「工作中」秒表——静默等待期也是工时
      _hgRailSync();   // live 新回合入轨（历史路径在 _histRender 尾统一 sync）
      // 占位气泡（phStart 内部已拽一次）与「工作中」组头（display
      // none→可见，也在组内、不走 addRow）都在这之后才定高；这里再补一次
      // 非 force 拽底，让「发出消息 → 占位可见」这一屏本身贴底，而不是
      // 干等到首条正文 addRow。
      _hgScrollBottom();
    }
    return d;
  }
  function _hgAvaCls(name) {
    const c = (String(name || '?').charCodeAt(0) || 63) % 5;
    return 'h-ava-' + c;
  }
  function renderAsst(text, model) {
    // 空白/纯换行的 text 块不渲染。模型每轮都会吐一个占位块，
    // 判据 `if (!text)` 挡不住 → 每条渲染成一个空白气泡（历史重建后满屏空白
    // 圆角条）。重建与流式两条路径都走这里，一并对齐。
    // 子代理文本不走本函数——改入子代理段，归属标识上移到段头。
    if (!text || !String(text).trim()) return;
    _tlExpFlush(!!_HG.openState);        // 正文打断查阅聚组（回放态必收）
    // （用户实测定调）：**一回合一组，不再按正文切组**——按正文切组会把
    // 一条用户消息拆成 N 条「已工作」行分段计时（用户实锤 4 连头：「应该
    // 全部整合在一起，统一在一起计时」）。对照 ZCode 回合模型：user 消息→
    // result 之间所有思考/工具/中间正文都属同一回合，定稿只发生一次
    //（result/下一 user/回放尾组），一个头带总工时总工具数，根区只留最终
    // 结论（其余正文在定稿时折进体，见 grpFinalize turnEnd 逻辑）。中间
    // 正文在流式期照常堆在组根可见
    _HG.asstText = true;                       // AI 已输出文本
    // 正文进当前组（组不存在说明是组外场景——快照恢复等，兜底建组）
    const g = grpEnsure(true);
    phRemove(g);                               // 正文接管，占位动画退场
    const d = document.createElement('div');
    d.className = 'h-msg asst';
    d.appendChild(mdBubble(text));
    // 任何路径的 AI 气泡都至少有头像——实跑 model 可得（实时事件自带
    // message.model，缺省回退会话模型）必带徽章；历史旧数据无 model 只画
    // 头像不画徽章（不编造归属）。徽章/头像均为纯 class+dataset，随
    // innerHTML 快照序列化
    const bare = model ? String(model).split('[')[0] : '';
    const meta = document.createElement('div');
    meta.className = 'h-mmeta';
    meta.innerHTML = `<span class="h-ava ${_hgAvaCls(bare || 'AI')}">${esc((bare || 'AI').charAt(0).toUpperCase())}</span>` +
      (bare ? `<span class="h-mmodel" title="本条回复的实跑模型">${esc(bare)}</span>` : '');
    // 回滚按钮（回合边界授予）
    const bar = document.createElement('div');
    bar.className = 'hg-msg-acts';
    d.dataset.rtext = String(text);   // AI 消息源文本——复制/编辑后发送取用
    bar.innerHTML =
      '<button class="hg-mico h-acopy" title="复制这条回复">' + ICO.copy + '</button>' +
      // （用户需求）：全部收起——图标不落文字，点它把所有展开的回合
      // 折叠体（含当前活跃组）一口气收起；行为走 flow 委托（main）
      '<button class="hg-mico" data-hg-collapse title="收起全部工作区">' +
      '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">' +
      '<path d="M17 11l-5-5-5 5"/><path d="M17 18l-5-5-5 5"/></svg></button>' +
      '<button class="hg-mact" data-hg-rewind title="回滚到本条所在回合结束：之后的全部丢弃（自动全量备份）"><span style="vertical-align:-2.5px">' + ICO16.restore + '</span> 回滚到这里</button>';
    // （用户实锤「一起贴紧啊」）：署名行与动作条合并一行贴住气泡——
    // 署名左、钮右（两行纵排会让 hover 时动作条独立占行把消息撑高跳动）
    const mrow = document.createElement('div');
    mrow.className = 'h-msg-foot';
    mrow.appendChild(meta);
    mrow.appendChild(bar);
    d.appendChild(mrow);
    // 锚点 = 正文前缀（随 dataset 序列化，实时/回放两路同源；后端按它
    // 定位「这条消息所在回合的 result」做截断）
    try { d.dataset.rwa = String(text).trim().slice(0, 60); } catch(_) {}
    _HG.lastAsstEl = d;                  // result 到达时授予 can-rewind
    // 记时间线锚点（到达时的 tl 行数）——定稿折体时按锚点插回，思考段↔
    // 工具行↔中间正文全程时序一致（expando 不随快照走，恢复态回落体尾，
    // 重建必重算）
    d._tlAt = g.tl ? g.tl.children.length : 0;
    // （用户实锤「执行过程中看不到顺序」）：中间正文**实时入时间线**——
    // 到达即落在当前思考段/工具行之后，思考→工具→消息全程交错可见
    //（堆组根、定稿才折回的话，运行期永远「过程块在上+正文墙在下」两截
    // 不交错）。定稿(turnEnd)把最后一条提回根区作最终结论；旧结构组
    //（无 tl）照旧落根
    if (g.tl) {
      if (g.tl.style.display === 'none') g.tl.style.display = '';
      g.tl.appendChild(d);
    } else g.root.appendChild(d);
    if (!_HG.openState) d.classList.add('hg-enter');   // live 淡入动画（openState=hist 重建标志在场不播）
    _hgScrollBottom();
  }

export { _hgAvaCls, _hgRollbackTurn, _hgTailAdopt, _hgTurnDurTxt, _hgTurnReopen, _histCollapseOffscreen, _trimOldTurns, _turnHeadShow };
export { _turnHeadStop, _turnHeadSubPaint, addRow, drawerAppend, drawerCount, grpEnsure, grpFinalize, phResume };
export { phStopTimer, renderAsst, renderTurnSource, renderUser, thinkSegCount, thinkSegCountSet };
