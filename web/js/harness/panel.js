// harness panel.js：右侧状态面板（A 区活动流/回合史/用量）、子代理胶囊与
// 目录联动、agentModels 缓存。
import { showBanner } from '../core/util.js';
import { HgState } from './hgstate.js';
import { nodes } from './domrefs.js';
import { _HG, _UI, _hgAgentModelFor } from './base.js';
import { _hgCtxDenomOk } from './fx.js';
import { V4Main } from './v4main.js';
import { _AGENT_LABEL, _peerDesc } from './sessions.js';
import { _SUB_DYN, _sub, _subActivate, _subDirOpen,
  _subEnsure, _subFinMark, _subReplay, _subShow, _subTabsPaint, _subTid,
  _subUserOpenMark } from './subpane.js';
import { actsView, filesView, shellsView, statView, todosView, turnsView } from './subpane/model.js';
import { _hgAg, _hgRegSync, _hgRegSyncSoon, notifyAgentFiles } from './registry.js';
import { bgShellsLive, capsuleView as capsuleModel, runChains } from './capsule/model.js';
  function _hgDyn() {
    return _HG.dyn || (_HG.dyn = { acts: [], turns: [], turnN: 0, todoRowId: null, agentsRpl: [] });
  }
  function renderSideStatus() {          // 事件驱动刷新入口（旧名保留：事件流调用点零改动）
    try { capsuleDirty(); } catch(_) {}  // 胶囊与视图同源刷新：胶囊、动态页、目录页都盯这一拍
    try { _hgInputState(); } catch(_) {}
  }
  function _hgDynDirty() { renderSideStatus(); }   // 别名（setBusy/_hgDrawCtxRing 调；function 声明无 TDZ）
  // ==================== 会话动态胶囊（分屏化）====================
  // 胶囊=分屏唯一开关（常驻 harness wrap 内，跨 tab 天然隐藏）：运行态色点 +
  // 状态词 + 运行中子代理数/最新动作摘要 + 上下文%（不画计时——用户令「这个时间已经不准了，
  // 不行去掉吧……胶囊只显示基础状态即可，计时不要了」）。画它的是组件
  // （capsule/capsule.jsx），算样子的是纯函数（capsule/model.js）；这里只把数
  // 凑齐交出去（capsuleView），在状态可能变了的时候记一拍（capsuleDirty）。
  // 点击行为四分支在 main.js 的 capsuleClick：子代理运行中直达其实况 tab /
  // 空闲开分屏激活「动态」伪 tab（__dyn__，subpane.js _subDynOpen 懒建）/
  // 动态页激活时再点收分屏 / 分屏开着在他 tab 时点切回动态页
  // 子代理运行中且分屏未开时胶囊加 .attn 高亮脉冲（绝不静默后台兜底之一）；
  // .open（accent 染边）按「分屏开且动态页激活」派生——看仓库里的 subOpen /
  // subActive，不读节点上的 display。
  // 胶囊此刻的样子：数从界面状态仓库、公共状态与 localStorage 里这个会话的上下文记忆凑齐，交给纯函数算
  function capsuleView(now) {
    let mem = null;
    try { if (_HG.sid) mem = JSON.parse(localStorage.getItem('hg-ctx:' + _HG.sid) || 'null'); } catch (_) {}
    return capsuleModel({
      busy: _HG.busy, alive: _HG.alive, sid: _HG.sid, agents: _HG.agents,
      sessions: _HG.sessions, compacting: _HG.compacting, compactSid: _HG.compactSid, compactBase: _HG.compactBase,
      ctxLive: _HG.ctxRing,
      ctxMemOk: !!mem && _hgCtxDenomOk(mem, _HG.sid), ctxMemUsed: mem ? mem.used : 0, ctxMemMax: mem ? mem.max : 0,
      paneOpen: _HG.subOpen, dynActive: _HG.subActive === _SUB_DYN,
      labels: _AGENT_LABEL,
    }, now);
  }
  // 胶囊该重画了：原先各处直接调画胶囊的函数，现在改成给仓库里的计数加一，组件盯着它重新要样子
  function capsuleDirty() {
    _UI.set({ capsuleRev: (_UI.get().capsuleRev + 1) >>> 0 });
  }
  const _hgAgentsRunning = () => runChains(_HG.agents).length > 0;   // 运行中子代理（起了、未收到完成信号）
  // （用户需求「有后台在执行，但是前端看不到。至少得知道有几个
  // 后台在执行、运行多久了」）：在飞的后台 Bash（run_in_background）。
  // 真源=后端 _bg_shells，随 /api/harness/sessions 轮询下发到
  // _HG.sessions[i].bg_shells（多会话可见）。
  // 刷新节拍：只有 main.js 的 10s refreshSessions 这一条路（每秒走字归动态页组件
  // 自己的钟，见 subpane/dyn.jsx）。启动/结束最坏迟 10s 才落到 UI。
  // 不走 v4 事件投影：那要给 feed 加一种新行类型，而这里只是「胶囊上几个
  // 数字」，内存真源自带 F5/切会话恢复，代价小得多。
  // （注：后端仍会 emit bg_shell_started/done，但当前没有消费者——留着给
  //  将来需要实时推送时用，别误以为前端靠它刷新。）
  function _hgBgShells(sid) {
    const S = _HG.sessions || [];
    const s = S.find(x => x.sid === (sid || _HG.sid));
    return (s && Array.isArray(s.bg_shells)) ? s.bg_shells : [];
  }
  // 当前会话在飞后台命令：最早那条的起点、条数、整份清单（胶囊与动态页共用，算法在 capsule/model.js）
  const _hgBgShellsLive = () => bgShellsLive(_HG.sessions, _HG.sid, Date.now());
  function _hgInputState() {             // 输入框占位文案：运行态/子代理联动
    if (!nodes.input) return;              // 面板关了节点表清空（在途的 setBusy 等回调走到这里）：没处写
    let ph;
    if (_HG.busy && _HG.hold)
      ph = '大回合执行中（后台子代理在跑）——输入将排队，全部完成后自动发送';
    else if (_HG.busy && _hgAgentsRunning())
      ph = '子代理执行中——回复进行中，继续输入将排队，结束后自动发送';
    else if (_HG.busy)
      ph = '回复执行中——继续输入将排队，结束后自动发送';
    else if (_hgAgentsRunning())
      ph = '子代理后台执行中——现在输入将开启新回合（不影响子代理）';
    else
      ph = '给 Claude 发消息，@ 引用文件，/ 选择技能 · 可直接粘贴图片';
    if (nodes.input.placeholder !== ph) nodes.input.placeholder = ph;
  }
  function _hgAgentModelsFetch(force) {
    // 多方案并存：用了别的方案的会话，角色定义随进程注入、不在全局角色目录里——
    // 带 sid 按那个会话实际注入的答。换会话后重拉一次（缓存只认拉取时的那个会话）
    // force：定义文件改过之后重拉（不看缓存标记）
    if (!force && HgState.get('agentModelsTried') && HgState.get('agentModelsSid') === _HG.sid) return;
    HgState.set('agentModelsTried', true);
    HgState.set('agentModelsSid', _HG.sid || '');
    const q = _HG.sid ? ('?sid=' + encodeURIComponent(_HG.sid)) : '';
    fetch('/api/harness/agent_models' + q).then(r => r.json())
      .then(j => {
        if (!j || !j.ok) return;
        _HG.agentModels = j.agents || {};
        _HG.agentModelsInvalid = j.invalid || {};
        // 通用子代理（general-purpose / 无定义文件的 Task）的模型经会话 env 下发，
        // 不在 agents 映射里——单独存，段头「角色 · 模型」用它（用户实锤
        // 段头只有角色名，看不出子代理用的哪个模型）
        _HG.agentModelsGeneric = String(j.generic || '').trim();
        // 缓存晚到时回填已开 tab——_subOpen 时缓存未就绪的
        // 条目 model 是空串，不回填则 frontmatter 预显示在 tab 永不出现
        // （实跑 model 到达的条目不动，仍以实跑为准）；带「（不可用）」的预显示随名单刷新
        for (const t in _sub.tabs) {
          const tb = _sub.tabs[t];
          if (!tb.model || /（不可用）$/.test(tb.model)) {
            const ty = tb.type || ((_HG.agents || {})[t] || {}).type || '';
            if (ty && _HG.agentModels[ty]) tb.model = _hgAgentModelFor(ty);
          }
        }
        renderSideStatus();              // 面板 C 区/详情卡的模型预显示跟随
        _subTabsPaint();                 // 已开 tab 的模型角标补显
      }).catch(() => { HgState.set('agentModelsTried', false); });
  }
  function _hgAgentModelPre(type) {
    _hgAgentModelsFetch();
    return _hgAgentModelFor(type);
  }
  // （用户硬性要求「无条件能点开任意子代理」）：按 tid 解析出真实
  // agentId 再开窗。权威链「强制 regSync 重查（tid + tidMap[tid] 两键）→
  // 后端 subagent_resolve（扫转写，持久兜底）→ 目录兜底」，命中路径零延迟。
  // 三个调用方共用：①档案缺失 ②档案在场但 taskId/agentId 全空 ③幻影档案。
  function _subResolveOpen(tid, _type, _desc) {
    if (!tid) return;
    const _fallbackDir = (msg) => { _subDirOpen(); showBanner(msg, 4000); };
    if ((_HG.subResInflight || {})[tid]) return;
    (_HG.subResInflight = _HG.subResInflight || {})[tid] = true;
    // 定位途中**不**切到目录 tab——成功即直接开窗格，切了会先
    // 闪一下目录再跳回（用户看到「点了跳到目录又弹走」）。失败才开目录。
    showBanner('正在定位该子代理…', 2500);
    Promise.resolve(_hgRegSync(_HG.sid, { quiet: true }))
      .then(() => {
        const a2 = _hgAg(tid);
        if (a2 && (a2.agentId || a2.taskId)) {
          _subReplay(tid, a2.type || _type || 'Task', a2.desc || _desc || '子代理',
                     a2.agentId || a2.taskId, true, !a2.done);
          return null;
        }
        return fetch('/api/harness/subagent_resolve?sid=' +
              encodeURIComponent(_HG.sid) + '&tid=' + encodeURIComponent(tid))
          .then(r => r.json());
      })
      .then(j => {
        if (j === null) return;
        if (!j || j.ok !== true) { _fallbackDir('子代理定位失败——已打开子智能体目录'); return; }
        if (j.kind === 'agent' && j.agentId) {
          _HG.agents = _HG.agents || {};
          _HG.agents[tid] = _HG.agents[tid] || {
            type: j.type || _type || 'Task', desc: j.desc || _desc || '',
            t0: Date.now(), done: false, doneAt: 0,
            agentId: j.agentId, taskId: j.agentId };
          _subReplay(tid, j.type || _type || 'Task', j.desc || _desc || '',
                     j.agentId, true, true);
        } else if (j.kind === 'task') {
          _fallbackDir('这是后台命令任务（Bash 后台执行），没有子代理转写——已打开子智能体目录');
        } else {
          _fallbackDir('找不到该子代理的转写记录（可能已被清理）——已打开子智能体目录');
        }
      })
      .catch(() => _fallbackDir('子代理定位请求失败——已打开子智能体目录'))
      .finally(() => { delete (_HG.subResInflight || {})[tid]; });
  }
  function _subReopen(tid) {
    if (!tid) return;
    tid = _subTid(tid);   // 续派包装 id 归一——永远接回原子代理的 tab
    if (!_sub.tabs[tid]) {
      const a = (_HG.agents || {})[tid];
      // 幻影档案（兜底建档拿不到真实 agentId、只剩包装 tid）：拿降级 id
      // 硬开回放会陷入「转写尚未生成」的重试循环，走解析漏斗去转写里找真身
      if (a && a.unresolved && !a.agentId) {
        const _uType = a.type || 'Task', _uDesc = a.desc || '';
        delete (_HG.agents || {})[tid];
        _subResolveOpen(tid, _uType, _uDesc);
        return;
      }
      // （bug5②）：档案丢失（切会话往返）不再只弹 banner——打开子
      // 智能体目录 tab，任何点击必有可见响应（目录列回放档可进入）
      if (!a) { _subResolveOpen(tid); return; }
      const aid = a.taskId || a.agentId || '';
      // （用户硬性要求「无条件能点开任意子代理」）：档案在场但
      // taskId/agentId 全空时不能开窗格——开出来是**无数据的空窗格**（用户
      // 看到白板）。空 id 说明只是「知道有这次
      // 派发」，真实 id 仍在转写里——和「档案缺失」是同一类问题，必须
      // 走同一条解析漏斗，不能开空壳。
      if (!aid) { _subResolveOpen(tid, a.type, a.desc); return; }
      // SendMessage 档案 label 溯源（tab 不叫「SendMessage」）——taskId 反查
      // 会话档案的 desc / 类型中文名，都查不到才落 id 尾缀
      let _desc = a.desc || '';
      if ((a.type || '') === 'SendMessage' && !_desc) {
        _desc = _peerDesc(aid, '') || String(aid).slice(-6);
      }
      // 实测修复（用户实锤「结论不对板」）：done 路径也 force 重铺——tab 已在
      // 时旧码只切换不重建，窗格留的是旧版双通道喂数的乱序残留 DOM（铺底行
      // 与中途增量交错，最后一条 asst=中途文本冒充结论）；重开=全量重铺幂等
      if (a.done && aid) { _subReplay(tid, a.type, _desc, aid, true); return; }
      // （用户实锤「运行过程中不能点开看」）：运行中的也是全量重铺——tab 不在时现建，
      // 窗格自己按子投影补齐此前的事件；与跑完的那条路只差 alive
      if (!a.done && aid) { _subReplay(tid, a.type, _desc, aid, true); return; }
    }
    _sub.manual = true;                  // 手动来源——回合终结不自动收起，✕ 才收
    _subShow(undefined, true);
    _subActivate(tid);
  }
  function _subDrop(tid) {
    const tb = _sub.tabs[tid];
    if (!tb) return;
    // （用户实锤「子代理页开关几次后全前端发不出请求」）：✕ 关 tab 必须
    // 同步关 v4 子 store——EventSource 不关就永久占一条同域连接（6 条上限），
    // 开关几个来回 POST/SSE 全排队。el 即将脱离 DOM，靠它匹配的唯一机会在此
    try {
      if (tb.sc)
        V4Main.subClose(tb.sc);
    } catch (_) {}
    // （6.2.3）：文档标签的实例必须在这里销毁——sc 一 remove 就没人能
    // 再按它找到实例，渲染器的 ResizeObserver / 变更轮询会永久泄漏。
    if (tb.onDestroy) { try { tb.onDestroy(); } catch (_) {} }
    if (tb.sc && tb.sc.parentNode) tb.sc.remove();
    delete _sub.tabs[tid];
    _sub.order = _sub.order.filter(t => t !== tid);
    if (_sub.active === tid) {
      _sub.active = _sub.order[0] || null;
      // （用户实锤「子代理 tab 关了窗格不缩回」）：手动切 active 原先
      // 只翻 sc 显示，宽度停在子代理宽档——改走 _subActivate 统一处理
      // （sc 可见性 + tab 重绘 + 宽度按新激活 tab 重新分档：退回动态/目录窄档）
      if (_sub.active) _subActivate(_sub.active);
    }
    _subTabsPaint();
    if (!_sub.order.length && nodes.subPane) {
      nodes.subPane.style.display = 'none';
      _HG.subOpen = false;
      // （用户实锤「子代理页我明确都关掉了，切会话还会弹」）：✕ 关到
      // 一个不剩 = 用户明确要它关着。记进按 sid 的意图表，切回来时
      // _subRestoreActive 只认这条，不再凭「历史 active」无条件弹窗。
      _subUserOpenMark(_HG.sid, false);
    }
  }
  function _hgAgentsSweep(markErr, forceBg) {     // 回合终结：在跑的子代理统一收尾（防假"运行中"）
    if (!_HG.agents) {
      // DOM 段扫兜底已退役（段不存在）——窗格 tab 键即 id，
      // 按 tabs 把窗格记成终态（防被当成空壳反复重开）
      for (const t in _sub.tabs) {
        try { _subFinMark(t); } catch (_) {}
      }
      return;
    }
    let swept = false;
    for (const id in _HG.agents) {
      const a = _HG.agents[id];
      // 后台代理（bg）在主回合 result 时不收——它还在跑，收尾信号是
      // task_notification；中断/退出（markErr）照收：进程没了，一切皆停
      // forceBg——turn_complete（大回合真收尾，后端 bg 集已空/已
      // 硬顶释放）时强收 bg 残留为「已工作」非 err：notification 丢失或 30min
      // 硬顶后卡片不死跑（result 正常路径不传——hold 机制保证 bg 在飞时
      // 到不了那）
      if (!a.done && !(a.bg && !markErr && !forceBg)) {
        a.done = true; a.doneAt = Date.now();
        if (markErr) { a.err = true; a.interrupted = true; }
        // 窗格的 tab 同路记成终态（单行任务卡的单行态靠档案）；tab 键归一（Sync 后 agents 键=agentId 而 tab 键=首见 tid）
        if (_sub.tabs[_subTid(id)]) _subFinMark(id);
        swept = true;
      }
    }
    if (swept) renderSideStatus();
    if (swept) notifyAgentFiles();   // 会话流的视图按档案停掉还在转的子代理行
    // sweep 是同步视觉收口（interrupted/exit/result/turn_complete
    // 四路即刻定格），冷查询是异步权威——fire-and-forget 一次 Sync 让权威态
    // 2s 内纠偏（bg 真跑被误收的场景由此翻正；幂等拉取无副作用）
    if (swept) _hgRegSyncSoon(_HG.sid);
  }
  function _hgTurnEnd(st, durMs) {       // 回合记账 ring（≤10）；dur 优先事件值（网关常缺失→本地差值）
    const d = _hgDyn();
    const dur = (durMs > 0) ? durMs : Date.now() - (_HG.actStart || Date.now());
    d.turns.push({ n: ++d.turnN, dur: Math.max(0, Math.round(dur / 1000)), st });
    if (d.turns.length > 10) d.turns.shift();
    renderSideStatus();
  }
  function _hgActPush(it) {              // 活动流 ring（≤20）；回放路径在调用方排除
    const d = _hgDyn();
    d.acts.push(it);
    if (d.acts.length > 20) d.acts.shift();
    renderSideStatus();
  }
  function _hgActDone(tid, st) {
    const a = ((_HG.dyn && _HG.dyn.acts) || []).find(x => x.tid === tid && !x.done);
    if (!a) return;
    a.done = true; a.doneAt = Date.now();
    a.err = (st === 'error' || st === 'denied');
    renderSideStatus();
  }
  function _hgCopyText(t) {
    if (!t) return;
    const p = navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject();
    p.then(() => showBanner('已复制', 1600)).catch(() => showBanner('复制失败', 2000, true));
  }
  function _hgJumpRow(rowId) {           // 跳到会话流里的那一行：摊开折叠、落到、闪一下都在会话流里（flow/convhost.js 的 reveal）
    const cur = _HG.v4Cur;
    if (!rowId || !cur || !cur.render || typeof cur.render.reveal !== 'function') return;
    if (!cur.render.reveal(rowId)) showBanner('那一行还没取回来，往上翻一翻再看', 2400);
  }
  // 动态页（subpane/dyn.jsx 的 DynPage）的视图模型与入口：视图模型是纯函数（subpane/model.js），数都从 _HG 与
  // 胶囊那套账里凑；组件盯仓库里的 capsuleRev（renderSideStatus 每调一次记一拍），每拍带 now 向这里要整份视图
  function _hgDynStatInput() {
    let mem = null;
    try { if (_HG.sid) mem = JSON.parse(localStorage.getItem('hg-ctx:' + _HG.sid) || 'null'); } catch (_) {}
    return {
      busy: !!_HG.busy, alive: !!_HG.alive, sid: _HG.sid, sessions: _HG.sessions,
      compacting: !!_HG.compacting, compactSid: _HG.compactSid, compactBase: _HG.compactBase,
      actStart: _HG.actStart || 0, ctxLive: _HG.ctxRing,
      model: _HG.model, thinkLv: _HG.thinkLv, perm: _HG.perm, cwd: _HG.cwd,
      agents: _HG.agents, turns: (_HG.dyn && _HG.dyn.turns) || [],
      agRun: _hgAgentsRunning(), bgSh: _hgBgShellsLive(),
      ctxMem: mem, ctxMemOk: !!mem && _hgCtxDenomOk(mem, _HG.sid),
    };
  }
  // 一区的视图模型抛错只交出这一区的异常占位（{ err }），其余区照出——与组件里一区一份 try 的隔离接成一道
  function _dynSec(fn) {
    try { return fn(); } catch (e) {
      console.error('[hg-dyn] 分区视图模型异常', e);
      return { err: String((e && e.message) || e) };
    }
  }
  function dynView(now) {
    const d = _HG.dyn || {};
    const todos = _HG.todos || [];
    const v = {
      stat: _dynSec(() => statView(_hgDynStatInput(), now)),
      shells: _dynSec(() => shellsView(_hgBgShells(_HG.sid), now)),
      todos: _dynSec(() => {
        if (todos.length) {
          // 折叠态第一次出清单时定下来（「已完成」有未完项时收、「待处理」开），之后点的听点击的
          if (d.procDoneOpen === undefined) d.procDoneOpen = !todos.some(t => t.status !== 'completed');
          if (d.procPendOpen === undefined) d.procPendOpen = true;
        }
        return Object.assign({}, todosView(todos, { done: !!d.procDoneOpen, pend: d.procPendOpen !== false }), { rowId: d.todoRowId });
      }),
      acts: _dynSec(() => actsView(d.acts || [], now)),
      turns: _dynSec(() => turnsView(d.turns || [])),
      files: _dynSec(() => filesView(d.acts || [])),
    };
    v.ticking = !!(v.stat.t0 || (Array.isArray(v.shells) && v.shells.some(x => x.t0))
      || (Array.isArray(v.acts) && v.acts.some(a => a.t0)));
    return v;
  }
  // 动态页组件交上来的事件：复制命令、跳行、进程分组折叠
  const _hgDynOn = {
    view: dynView,
    copy(tid) {
      const a = ((_HG.dyn || {}).acts || []).find(x => x.tid === tid);
      if (a) _hgCopyText(a.preview || '');
    },
    jumpRow(rowId) { _hgJumpRow(rowId); },
    procToggle(which) {
      const d = _hgDyn();
      const k = which === 'done' ? 'procDoneOpen' : 'procPendOpen';
      d[k] = !d[k];
      renderSideStatus();
    },
  };

  // 子代理档案的几个入口：会话流的宿主收到帧，经主接线器交到这里（数据怎么落在 flow/agentfile.js，读档案表、
  // 记键桥、开窗格、停 tab 是这一侧的事）。返回的每一样都自己兜错——帧的处理不许因为档案出事断掉。
  // 这一份必须齐 flow/agentfile.js 的 AGENT_ENV：那儿少一个入口，真实页面一帧就抛
  function agentHost() {
    return {
      file(tid) { _HG.agents = _HG.agents || {}; return _HG.agents[tid] || (_HG.agents[tid] = {}); },
      resolve(key) { return _hgAg(key); },
      byAid(aid) { return (_HG.agents || {})[aid] || null; },
      bridge(tid, aid) {
        _HG.tidMap = _HG.tidMap || {}; _HG.tidMap[tid] = aid;
        _HG.aidKey = _HG.aidKey || {};
        if (!_HG.aidKey[aid]) _HG.aidKey[aid] = tid;
      },
      // 这个子代理的窗格该开就开（幂等）
      open(tid) { try { _subEnsure(tid); } catch (e) {} },
      // 它的 tab 不再是运行中：还在转的那一回才重画 tab 条
      tabDone(f, err) {
        const tabs = _sub.tabs || {};
        const tb = tabs[f.tid] || tabs[(_HG.tidMap || {})[f.tid]] || null;
        if (!tb || !tb.run) return;
        tb.run = false;
        tb.err = !!err;
        try { _subTabsPaint(); } catch (e) {}
      },
      // 这条链的档案：按代理号找，找不到再按档案里记着的（代理号、调用号清单里有这一轮的包装号）
      chain(aid, tid) {
        const all = _HG.agents || {};
        let a = _hgAg(aid) || all[aid] || null;
        if (a) return a;
        for (const k in all) {
          const x = all[k];
          if (x && (x.agentId === aid || x.taskId === aid || (x.tids || []).indexOf(tid) >= 0)) return x;
        }
        return null;
      },
      // 主代理发给它的消息进它的窗格：交给会话页记上账（窗格开着就立刻显示，没开的等它开了再交）
      userQueue(aid, text) { try { V4Main.subNote(aid, text); } catch (e) {} },
      now() { return Date.now(); },
      // 状态可能变了：记一拍（胶囊、动态页、目录页都盯这一拍）
      paint() { try { renderSideStatus(); } catch (e) {} },
      label(type) { return _AGENT_LABEL[type] || type || '子代理'; },
    };
  }

export { _hgActDone, _hgActPush, _hgAgentModelPre, _hgAgentModelsFetch, _hgAgentsRunning, _hgBgShellsLive, _hgAgentsSweep, _hgDyn };
export { _hgDynDirty, _hgDynOn, _hgInputState, _hgTurnEnd, capsuleDirty, capsuleView };
export { _subDrop, _subReopen, _subResolveOpen, agentHost, renderSideStatus };
