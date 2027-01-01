// harness registry.js：子代理注册表统一消费层
  // ==================== 子代理注册表消费层（agentId 主键）====================
  // 设计定调：后端 /api/harness/agents（冷查询投影）是子代理状态/名称/续派
  // 链的**唯一权威**（三套 id 的归一在后端一处完成）。本层职责：
  //   ① _hgRegToLocal：投影条目 → 前端档案形态（消费方零改动）
  //   ② _hgRegSync：拉投影重建 _HG.agents（键=agentId）+ _HG.tidMap/_HG.aidKey；
  //      live 期 SSE 按 tid 建档（即时显示），Sync 时经 tidMap 归并
  //   ③ _hgRegSyncSoon：延后 2s 收敛一次 Sync。调用方两处：会话页回合收尾的 sweep
  //      （panel.js 的 _hgAgentsSweep 同步定格之后）；会话流里运行中子代理行的更新
  //      （v4main.js 的 agentRunning 钩子——「此刻停得了的后台子代理」清单只随 Sync 带来，
  //      起跑那一拍清单里还没有它）。同一会话接连调用只排一次（行持续更新时也排得出去），
  //      换了会话重排。SSE 子代理事件不驱动它：停止之后没有事件驱动的 Sync 兜底，靠的是
  //      那一次 sweep 与下一次 Sync
  // 单点解析纪律：键桥接只许走 _hgAg/_subTid/tidMap
  // 三件套——禁止在任何消费点新增 dual-lookup（链扫描/三向反查）。
  // （用户实锤「我已重开，刚开什么都没干，胶囊还有 52h38m」）：
  // 没有死证的 `interrupted`（旧链路的转写 mtime 启发式）只能落定、不能翻案——但
  // **长思考有物理上界**。超过 30min 无任何事件时「不落盘」不可能还是长
  // 思考，按失联落定。后端换了判定链之后判死一律带 deadEvi（当场落定），这道闸
  // 只给没有死证的旧链路兜底。
  // registry Sync 的几个写点共用本判据：哪个写点没过闸，就会把长思考直接落
  // done（违反「后台还在运行就无条件同步」）。
import { _HG } from './base.js';
import { renderSideStatus } from './panel.js';
import { guard } from '../core/guard.js';
  var _REG_STALE_MS = 30 * 60 * 1000;
  // sAt（可选）= 本轮续派发出的时刻。给了就带轮次栅栏：服务端时间早于它
  // = 看到的是**上一轮**的终态（续派新轮刚起、投影没追上），不得落定。
  // Sync 的两处写点（_hgRegToLocal 主路 / pending 分支）共用同一个实现，
  // 否则 pending 那一处会把刚复活的链落定。
  function _regInterruptedStale(e, sAt, lvRound) {
    if (!e || String(e.status || '') !== 'interrupted') return false;
    // 必须取**服务端**时间：本地 a.t0 常是补建时刻（_agentFile 的
    // `|| Date.now()` 兜底、SendMessage 档 t0:Date.now()），年龄恒≈0
    var t = Number(e.lastActive || e.t0 || e.doneAt) || 0;
    if (t > 0 && t < 1e12) t = t * 1000;
    var _sat = Number(sAt) || 0;
    // 轮次栅栏（首选）：投影报的轮次数还没追上本地续派过的轮次 → 这是上一轮的
    // 终态，不得落定。不能用时间比：续派后本轮被判死时 lastActive/doneAt 取的是
    // 「最后一次事件的时刻」（续派行 ts），必然早于前端收到帧时刻 sAt，按时间比
    // 会把本轮的死证永久挡住。
    var _pr = Number(e.rounds) || 0;
    var _lr = Number(lvRound) || 0;
    if (_lr && _pr) {
      if (_pr < _lr) return false;
    } else {
      // 没拿到轮次（旧调用形态 / 投影无 rounds）：退回时间栅栏
      if (_sat && !t) return false;
      if (t && _sat && t < _sat) return false;    // 上一轮的终态
    }
    // 确定性死证（后端 deadEvi=true：进程死 / 前代残影 / 回合越界 / CLI 自报）：当场落定，
    // 不等 30min 失联闸——那是给没有死证标记的旧链路兜底的（没有死证时 interrupted 只是
    // 转写 mtime 启发式，长思考会被误杀）。用户实锤「已停止的、明显执行失败的，也被计算了
    // 点击并且打开了」：刚 interrupt / 刚失败的代理在 30min 闸内一直 done=false
    if (e.deadEvi === true) return true;
    // 预留：后端判 interrupted 时眼下只给 deadEvi=true，从不显式给 false，生产路径走不到
    // 下面这一行。真有了「明说不是死」的后端，它让那条多久都不落定
    if (e.deadEvi === false) return false;
    if (!t) return false;
    return (Date.now() - t) > _REG_STALE_MS;
  }
  function _hgRegToLocal(e, sid, sAt, lvRound, stops) {
    // 注册表条目 → 前端档案形态。status 四态映射 done/err/interrupted；
    // taskId/agentId 统一=agentId（归一在后端已完成，前端不再反查）
    // interrupted 落定不看 `status !== 'running'`：走 _regInterruptedStale——无条件落 done
    // 会把长思考中的代理判成完成（违反用户铁律「后台还在运行无条件同步」），有 deadEvi 的
    // 才当场落定、没有的等 30min 闸。
    // sAt / lvRound 给了就一并带轮次栅栏（见 _regInterruptedStale 注释）。stops 是后端给的「此刻停得了」
    // 清单（{subagent: [代理号], bash: [调用号]}）：只有本次运行派出的后台子代理才有停止的凭据，canStop 照它给。
    var _intr = e.status === 'interrupted';
    // interrupted 落定看 _regInterruptedStale：有确定性死证（deadEvi）当场落定；没有死证的
    // 旧链路仍按 30min 失联闸（那是转写 mtime 启发式，长思考会被误杀）。
    var _intrStale = _intr && _regInterruptedStale(e, sAt, lvRound);
    var _done = (e.status === 'running') ? false
      : (_intr ? _intrStale : true);
    return {
      type: e.type || 'Task',
      desc: e.desc || '',
      t0: e.t0 || 0,
      done: _done,
      err: e.status === 'err',
      // 注册表条目必须能表达「用户主动停掉」这一**确定性事实**（后端
      // _status_from_notify 已单列 stopped）：整条替换的 Sync 不保留它，
      // 「已停止」会被抹成「完成」。
      stopped: e.status === 'stopped',
      interrupted: _intr,
      doneAt: _done ? (e.doneAt || 0) : 0,
      bg: !!e.bg, rounds: e.rounds || 1,
      taskId: e.agentId || '', agentId: e.agentId || '',
      tids: (e.tids && e.tids.slice) ? e.tids.slice() : [],
      tokens: e.tokens || 0, toolN: e.toolN || 0,
      result: e.brief || '', found: e.found !== false,
      canStop: !_done && _stopsHas(stops, 'subagent', e.agentId),
      sid: sid || _HG.sid, reg: true };
  }
  function _stopsHas(stops, kind, id) {
    var list = (stops && stops[kind]) || [];
    return !!id && list.indexOf(id) >= 0;
  }
  function _hgAg(key) {
    // 单点档案解析器——key（tid/agentId/档案键任一形态）→ 档案。
    // 顺序：直配 → aidKey 反查 → tidMap 归链。全库键桥接只许走本函数/
    // _subTid/tidMap 三件套
    const k = String(key || '');
    if (!k) return null;
    const ag = _HG.agents || {};
    if (ag[k]) return ag[k];
    const ak = (_HG.aidKey || {})[k];
    if (ak && ag[ak]) return ag[ak];
    const aid = (_HG.tidMap || {})[k];
    if (aid && ag[aid]) return ag[aid];
    return null;
  }
  // 哪一次注册表同步还作数：同步在途时又同步了一次、或者切到了别的会话
  const _regSyncReq = guard();
  // 轮次栅栏判定（纯函数，便于行为级回归）。
  // 返回 true = 投影的终态属于**上一轮**，不得落定、要翻回运行中。
  // 三道保险：
  //   ① 只认确定性终态（done/err/stopped）。interrupted 是转写 mtime
  //      启发式，拿它当栅栏会把「续派后静默死亡」的链每轮翻回。
  //   ② 本地已有终态事实时不翻回——否则「本地 stopped 不得被 Sync
  //      抹掉」被推翻，回合收尾 _hgAgentsSweep 落的 done 也会在下次 2s
  //      Sync 消失。判据含「时间证据缺失」：doneAt 为 0 的老档案（有损
  //      重建/histcache）没有任何时间凭证说明它是上一轮的，一律按「不得
  //      被翻回」处理（保守方向）。续派复活会显式写 done=false+sendAt，
  //      不会走到这道保险，因此不会卡住本该落定的链。
  //   ③ 必须有 sendAt（没续派过就无栅栏可言）。
  function _regFence(st, eAt, sAt, lv) {
    const s = String(st || '');
    if (!sAt) return false;
    if (!(s === 'done' || s === 'err' || s === 'stopped')) return false;
    if (!eAt || eAt >= sAt) return false;
    if (lv && lv.done) {
      const _d = Number(lv.doneAt) || 0;
      if (!_d || _d >= sAt) return false;
    }
    return true;
  }
  function _regCid(k, a) {
    let key = String(k || '');
    if (key.indexOf('pending:') === 0) key = key.slice(8);
    const tm = (_HG.tidMap || {})[key];
    return String((a && (a.taskId || a.agentId)) || tm || key || '');
  }
  // 按任意键形态（agentId / tid / pending:<tid> / 包装 tid）
  // 在 live 表里定位档案。live 期档案是 **tid 键**建的，而投影键是
  // agentId——只 `live[k]` 会在首个 Sync 之前恒 undefined，让
  // 「本地 stopped 不得被抹」与保险② 同时失效。解析顺序：
  //   直配 → tidMap 归链（tid→aid 得 aid 键，aid→?) → aidKey 反查（aid→首次 tid）
  // → 反向扫 cid（包装 tid / 无映射的稀疏档）。
  // 同链多档择一：aidKey 记的是**首次** tid（只写一次），反向扫取插入序
  // 最早——只取第一条命中会系统性偏向最旧残留档，反过来把本轮真在跑的
  // 链判成已结束。
  // 判据与本文件幽灵档清理 / capsule/model.js 的 runChains 统一：
  //   at = max(doneAt, t0, **sendAt**)，平局 done 优先。
  function _regPick(prev, cand) {
    if (!cand) return prev;
    const at = Math.max(cand.doneAt || 0, cand.t0 || 0, cand.sendAt || 0);
    if (!prev) return { a: cand, at: at };
    if (at > prev.at || (at === prev.at && cand.done && !prev.a.done)) {
      return { a: cand, at: at };
    }
    return prev;
  }
  function _regLiveOf(k, live) {
    if (!live) return null;
    let key = String(k || '');
    if (key.indexOf('pending:') === 0) key = key.slice(8);
    const tm = (_HG.tidMap || {});
    const aid = tm[key];
    const ak = (_HG.aidKey || {})[key];
    // **必须全量收集后择一**：只按 aidKey 命中就提前 return 会漏掉同链的
    // 新活档（aidKey 只记首次 tid）。
    let best = null;
    best = _regPick(best, live[key]);
    if (aid) best = _regPick(best, live[aid]);
    if (ak) best = _regPick(best, live[ak]);
    for (const lk in live) {
      const a = live[lk];
      if (a && _regCid(lk, a) === key) best = _regPick(best, a);
    }
    return best ? best.a : null;
  }
  // 取回这个会话的子代理注册表。期间切到别的会话、或者又发起了一次同步：这次的结果不要了，
  // 返回 null——后面的归并不许拿旧的注册表去覆盖
  async function _regFetchAgents(sid) {
    const mine = _regSyncReq.claim();
    try {
      const r = await fetch('/api/harness/agents?sid=' + encodeURIComponent(sid));
      const j = await r.json();
      return (!j || !j.ok || _HG.sid !== sid || !_regSyncReq.live(mine)) ? null : j;
    } catch (_) {
      return null;
    }
  }
  async function _hgRegSync(sid, opts) {
    if (!sid) return;
    const j = await _regFetchAgents(sid);
    if (!j) return;
    try {
      _HG.tidMap = j.tidMap || {};
      // 此刻停得了的后台工作（后端登记表给的）：任务面板「后台任务」栏与会话流的停止键按它画
      _HG.stopHandles = j.stop || null;
      const stops = _HG.stopHandles;
      // aidKey 反查索引随 Sync 重建——Sync 后档案键=
      // agentId（自指），live 期键=首见 tid（tidMap 在 live 期的写点在
      // flow/agentfile.js 建档的那几处，aidKey 只在此重建）
      const ak = {};
      for (const t in _HG.tidMap) {
        const aid2 = _HG.tidMap[t];
        if (aid2 && !ak[aid2]) ak[aid2] = t;
      }
      for (const k in (j.agents || {})) {
        if (k.indexOf('pending:') !== 0 && !ak[k]) ak[k] = k;
      }
      _HG.aidKey = ak;
      // 双轨归并：live 期 SSE 按 tid 建的档案经 tidMap 映射到 agentId 键；
      // 投影条目为权威（status/desc/rounds），live 档案的富字段（model——
      // 后端条目无此字段，live/agent_models 是唯一来源）保留。live 独有
      //（冷查询尚未收录的瞬时）原样保留——下一轮 Sync 收编。
      const live = _HG.agents || {};
      const modelBy = {};
      for (const k in live) {
        const a = live[k];
        if (!a || !a.model) continue;
        const aid = (_HG.tidMap[k] || a.taskId || a.agentId || k) || '';
        if (aid && !modelBy[aid]) modelBy[aid] = a.model;
      }
      // 按 agentId 回填续派的轮次栅栏时间戳。判据
      // （capsule/model.js 的 runChains / 下方清理块）用 max(doneAt,t0,sendAt)，
      // 而 _hgRegToLocal 从投影重建时不带 sendAt——一次 Sync 就会把刚
      // 复活的链的栅栏抹掉，随后立刻被上一轮的 done 判成已结束。
      const sendBy = {};
      for (const k in live) {
        const a = live[k];
        if (!a || !a.sendAt) continue;
        const aid = _regCid(k, a);
        if (aid && !(sendBy[aid] > a.sendAt)) sendBy[aid] = a.sendAt;
      }
      // 投影键 → sendAt 的同一套归一：pending:<tid> 剥前缀再经 tidMap，
      // 裸 tid 经 tidMap，agentId 自指。key 归一不一致 = 栅栏对那一类条目
      // 永不生效。
      // 注意：不能依赖 loc（它就是 _hgRegToLocal 的产物），直接用投影条目
      // 的 agentId/归一键算。
      // 稀疏 pending 条目无 agentId（后端未回填），`_regCid`
      // 退回裸 tid 而 sendBy 是按 live 档 agentId 存的 → 键对不上、栅栏静默
      // 失效。补反向查：用 live 档的 cid 反扫。
      const _sendAtFor = (k, e) => {
        const byAid = String((e && e.agentId) || '') || _regCid(k, null);
        if (sendBy[byAid]) return sendBy[byAid];
        const lv = _regLiveOf(k, live);          // live 表（Sync 前的本地档）
        const cid = lv ? _regCid('', lv) : '';
        return (cid && sendBy[cid]) || 0;
      };
      // 本地续派过的轮次（同一键归一）：投影条目的 rounds 达不到它 = 看到的
      // 还是上一轮的终态
      const _roundFor = (k) => {
        const lv = _regLiveOf(k, live);
        return Number(lv && lv.rounds) || 0;
      };
      const agents = {};
      const jAg = j.agents || {};
      for (const k in jAg) {
        if (k.indexOf('pending:') === 0) {
          // 后端未回填 agentId 的临时条目（CLI 异常形态）——保留 tid 键
          // 兼容 live 流，found=false 不回放。
          // tid 已被 tidMap 归链且 aid 条目在场时**跳过落键**——稀疏档
          // （无 taskId/tids/rounds）覆写 live 富档会丢字段+鬼影双计
          const _pk = k.slice(8);
          const _pAid = (_HG.tidMap || {})[_pk];
          if (_pAid && jAg[_pAid]) continue;
          // pending 条目同样要带 sendAt 与栅栏——此处按
          // `_pk` 落键，sendBy 也按归一后的 cid 存，键必须一致
          const _pSAt = _sendAtFor(k, jAg[k]);
          const _pMiss = _regFence(jAg[k].status,
                                   Number(jAg[k].doneAt || 0) || 0,
                                   _pSAt, _regLiveOf(k, live));
          // pending 分支与主路同一判据：无条件落 done 会绕过 interrupted
          // 的 30min 失联闸（_regFence 不认 interrupted，兜不回来），长思考
          // 会被误判完成。
          const _pIntr = jAg[k].status === 'interrupted';
          const _pDone0 = (jAg[k].status === 'running') ? false
            : (_pIntr ? _regInterruptedStale(jAg[k], _pSAt, _roundFor(k)) : true);
          agents[_pk] = Object.assign(
            { type: jAg[k].type, desc: jAg[k].desc, t0: jAg[k].t0,
              done: _pMiss ? false : _pDone0,
              err: _pMiss ? false : (jAg[k].status === 'err'),
              stopped: _pMiss ? false : (jAg[k].status === 'stopped'),
              interrupted: _pMiss ? false : _pIntr,
              sendAt: _pSAt || 0,
              doneAt: (_pMiss || !_pDone0) ? 0 : jAg[k].doneAt,
              bg: !!jAg[k].bg, rounds: Math.max(Number(jAg[k].rounds) || 1, _roundFor(k)),
              sid: sid, reg: true },
            { found: false });
          continue;
        }
        // sendAt 提前算好并传给 _hgRegToLocal——interrupted 的 30min
        // 失联闸必须带轮次栅栏，否则 Sync 侧会把刚续派的链落定（而冷同步
        // 侧因 `if (!a.done)` 跳过，栅栏永无机会纠正＝「谁后到谁赢」）。
        const _sAt0 = _sendAtFor(k, jAg[k]);
        const _lvRound = _roundFor(k);
        const loc = _hgRegToLocal(jAg[k], sid, _sAt0, _lvRound, stops);
        // 续派轮次回填：_hgRegToLocal 只取投影的 rounds，投影还没追上时会把
        // live 档续派过的轮次（如 2）写回 1，下一次 Sync 轮次栅栏就失效了
        loc.rounds = Math.max(Number(loc.rounds) || 1, _lvRound);
        if (modelBy[k]) loc.model = modelBy[k];
        // 本地已有的「已停止」事实不得被 Sync 抹掉——通知未 flush 时
        // 后端条目仍报 running，整条替换会把 stopped 清成 false，任务管理面板/行卡
        // 重回「运行中」或「完成」。单向：本地 true 恒保留；后端 stopped
        // 由 _hgRegToLocal 自己带。
        // **多键解析**：live 期档案以 tid 为键（flow/agentfile.js 建档），
        // 投影键是 agentId——只有「上一次 Sync 已重建成 agentId 键」后才
        // 对齐。首个 Sync 前只用 live[k] 恒 undefined，本地 stopped 与
        // 保险② 双双失效（实测：用户主动停止的档被翻回运行中）。
        const _lv = _regLiveOf(k, live);
        if (_lv && _lv.stopped && !loc.stopped) {
          loc.stopped = true;
          loc.done = true;
          loc.err = false;
        }
        // 轮次栅栏——投影报终态但时刻早于本轮续派发出
        // 时刻 = 拿到的是**上一轮**的终态（投影滞后一轮），不得落定。
        //
        // 三道保险（缺任一条都会制造回归）：
        // ① 只对**确定性**终态生效。interrupted 是转写 mtime 启发式，
        //    拿它作栅栏依据会把「续派后静默死亡」的链每轮翻回运行中。
        // ② 本地已有更晚的终态事实（done 且 doneAt >= sendAt）时不得翻回
        //    —— 否则「本地 stopped 不得被 Sync 抹掉」被整条推翻，
        //    且回合收尾 _hgAgentsSweep 落的 done 会在下一次 2s Sync 消失。
        // ③ sendAt 取值必须与 sendBy 写入用**同一套键归一**：投影键可能是
        //    agentId / pending:<tid> / 裸 tid，只查 sendBy[k] 会让 pending
        //    条目永不命中（实测），等于栅栏对它们不存在。
        const _sAt = _sAt0;
        if (_sAt) {
          loc.sendAt = _sAt;
          const _fence = _regFence(jAg[k].status,
                                   Number(jAg[k].doneAt || 0) || 0,
                                   _sAt, _lv);
          if (_fence) {
            loc.done = false;
            loc.doneAt = 0;
            loc.err = false;
            loc.stopped = false;
            loc.interrupted = false;
          }
        }
        agents[k] = loc;
      }
      // live 独有条目（注册表快照未含——瞬时在途）：保留原键原样
      for (const k in live) {
        if (agents[k]) continue;
        const a = live[k];
        const aid = (_HG.tidMap[k] || (a && (a.taskId || a.agentId)) || '');
        if (a && aid && agents[aid]) continue;   // 已归并进 agentId 键
        agents[k] = a;
      }
      // （用户实锤「子代理明明结束了，胶囊还显示」）：同链幽灵档清理。
      // 实体：live 期残留档（键=tool_use_id、done:false、doneAt:0）与权威档
      // （键=agentId、done:true）共链，两者都在 agents 里 → 胶囊/任务管理面板把已结束
      // 的链当运行中。判据与 runChains 同源：一链内「最近事件时刻」
      // max(doneAt, t0, **sendAt**) 最大的那条是真实状态；它已 done 就删掉
      // 同链其余未完成档。sendAt 必须计入——续派就地复活原档不改 t0，只写
      // sendAt；漏了它会把刚复活的链当上一轮残留删掉。平局 done 优先。
      (function () {
        const bestBy = {};
        for (const k in agents) {
          const a = agents[k];
          if (!a) continue;
          const cid = a.taskId || a.agentId || k;
          const at = Math.max(a.doneAt || 0, a.t0 || 0, a.sendAt || 0);
          const cur = bestBy[cid];
          if (!cur || at > cur.at
              || (at === cur.at && !!a.done && !cur.done)) {
            bestBy[cid] = { k: k, at: at, done: !!a.done };
          }
        }
        for (const k in agents) {
          const a = agents[k];
          if (!a || a.done) continue;
          const b = bestBy[a.taskId || a.agentId || k];
          if (b && b.done && b.k !== k) delete agents[k];
        }
      })();
      _HG.agents = agents;
      _regRplBackfill(_HG.tidMap, j.agents || {});
      notifyAgentFiles();
      if (!(opts && opts.quiet)) renderSideStatus();
    } catch (_) {}
  }
  // 任务管理面板「子智能体」分栏的回放档按「类型 + 描述」列历史子代理，有的带不上代理号（派发那一刻还不知道），点开窗格却要它。
  // 按注册表的调用号对照补上：类型相同、描述的前 40 个字相同就算同一条路；已经有代理号的不动
  function _regRplBackfill(tm, ags) {
    const rpl = (_HG.dyn && _HG.dyn.agentsRpl) || [];
    if (!rpl.length) return;
    for (const tid in tm || {}) {
      const aid = tm[tid];
      const ent = ags[aid];
      if (!ent) continue;
      for (const r of rpl) {
        if (!r.agentId && r.type === (ent.type || 'Task')
            && String(r.desc || '').slice(0, 40) === String(ent.desc || '').slice(0, 40)) {
          r.agentId = aid;
          if (!r.taskId) r.taskId = aid;
        }
      }
    }
  }
  // 档案整份换过之后要告诉会话流的视图：它按档案认哪些子代理已经结束，投影里还说是运行中的行不再显示在跑。
  // 登记口只有一个，视图建的时候登记、拆的时候摘；没人登记就什么都不做
  var _fileSink = null;
  // 返回摘除自己的那一个：摘的时候只摘自己登记的这一份（视图换了之后，别的视图登记的不动）
  function setAgentFileSink(fn) {
    const mine = (typeof fn === 'function') ? fn : null;
    _fileSink = mine;
    return () => { if (_fileSink === mine) _fileSink = null; };
  }
  function notifyAgentFiles() {
    if (!_fileSink) return;
    try { _fileSink(); }
    catch (e) { console.error('[registry] 档案的订阅者出错', e); }
  }
  let _regSyncTimer = null;
  let _regSyncSid = null;
  function _hgRegSyncSoon(sid) {
    // 延后 2s 收敛一次 Sync。同一会话已排着就不重设：调用方里有一个按事件持续调（运行中子代理
    // 行的每次更新），每次重设的话同步一直排不出去；换了会话重排，新会话那一次不许被旧排程吞掉。
    // 回合收尾的 sweep 也走这里：按事件同步定格之后，让冷查询的权威态跟上来——live 档案
    // （tid 键）即时可用保流畅，注册表（agentId 键）随 Sync 收编保一致
    if (_HG.sid !== sid) return;
    if (_regSyncTimer && _regSyncSid === sid) return;
    if (_regSyncTimer) clearTimeout(_regSyncTimer);
    _regSyncSid = sid;
    _regSyncTimer = setTimeout(() => {
      _regSyncTimer = null;
      if (_HG.sid === sid) _hgRegSync(sid);
    }, 2000);
  }

export { _hgAg, _regInterruptedStale, _hgRegSync, _hgRegSyncSoon, notifyAgentFiles, setAgentFileSink };
