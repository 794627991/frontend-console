/* v4store —— 前端投影 store（ZCode 归一管线）。
 *
 * 对照 ZCode conversationProjectionStore.ts 的四条铁律（原生 JS 版）：
 *   1. snapshot → 整体替换，绝不 merge；
 *   2. deltas 帧仅在区间衔接时 apply，断档不猜、不缓存补偿——重订阅（不带
 *      水位），由服务端裁决 resume/snapshot；
 *   3. 连接与状态同生共死——断档时状态未被污染，重订阅即可恢复；
 *   4. 除 overlay（pending 命令对账登记，不渲染任何气泡）外，本 store
 *      不产生任何会话事实。DOM 永远是投影的纯函数。
 *
 * 第 1、2 条的判定（这一帧落不落、落下之后游标走到哪、游标可不可信）在
 * core/seqstate.js；这里只管连接、垫片、对账与通知。
 * 依赖：v4proto.js（V4P，applyDeltas 唯一状态推进器；v4proto 无 export，
 * 走运行时 root.V4P，import 副作用保证它先挂载）。
 * 导出：V4Store（构造器）。渲染层 subscribe 监听这些通知：
 *   {kind:'status'} / {kind:'snapshot'} / {kind:'deltas', deltas, snap} / {kind:'older', snap}
 *
 * 首屏：带 tail 的（主窗）只先拿尾部一窗，更早的行由 loadOlder 一页一页往前取（照 ZCode：没有回合窗口，
 * 也没有只读）。订阅时报它已有的第一行，服务端照这个范围出快照、只补它缺的那一段——带着垫片来、要求
 * 重对齐时，已经往上翻到的页不用重取。不带 tail 的（子窗）照旧一次拿整个回合窗口。
 */
import './v4proto.js';
import { seqState } from '../core/seqstate.js';
import { timeout } from '../core/timers.js';
import { guard } from '../core/guard.js';
const root = window;

  var ACK_MS = 15000;         // 连接建立后未收到首帧的判死窗
  var SILENT_MS = 20000;      // 无帧判死（心跳 5s 兜底）
  var WATCHDOG_MS = 2000;     // 命令 ACK 后投影静默的自愈窗
  var OVERLAY_TTL = 20000;    // overlay 对账放弃窗
  var RETRY_MS = 1000;        // 断线重连退避
  var PAD_DELAY_MS = 300;     // 权威快照落定后隔这么一会儿再写本地垫片
  var _padWait = {};          // 排着写垫片的仓库，按会话号收成一组：删会话的时候要把它们排着的那一回收回来

  function V4Store(sid, topic, opt) {
    this.sid = sid;
    this.topic = topic || 'main';
    this.tail = (opt && opt.tail) || 0;   // 首屏至少这么多行；0 = 不分首屏，一次拿整个回合窗口
    this.status = 'idle';     // idle|connecting|live|reconnecting|closed
    this.epoch = '';
    // feed 实例身份——游标只在同一实例内有效。
    // 服务端换实例（重建/TTL/重启）即回 ``，游标一律作废走快照。
    this.inc = '';
    this.snap = root.V4P.newSnapshot('');
    this.overlay = [];        // [{cmdId, at}] 只喂 watchdog，不渲染
    this._cur = seqState();   // 游标：落到第几号、可不可信（重订阅带不带水位看它）
    this._es = null;
    this._listeners = [];
    this._lastFrameAt = 0;
    this._ackTimer = null;
    this._silentTimer = null;
    this._retryTimer = null;
    this._padTimer = null;    // 排着的那一回「写本地垫片」
    this._closed = false;
    this._paused = false;      // 后台 tab 断流标记（subFocus 语义）
    this._older = null;        // 在途的那一趟取页（单飞：谁要都是同一张回执）
    this._olderGuard = guard();   // 取页的代次凭据：快照到达、重对齐、切走之后，在途的那一趟不作数
  }

  // 本地游标，只读：改它只经 _cur 的那几个动作
  Object.defineProperty(V4Store.prototype, 'seq', { get: function () { return this._cur.seq; } });

  V4Store.prototype.subscribe = function (fn) {
    var self = this;
    this._listeners.push(fn);
    return function () {
      var i = self._listeners.indexOf(fn);
      if (i >= 0) self._listeners.splice(i, 1);
    };
  };

  V4Store.prototype._notify = function (ev) {
    for (var i = 0; i < this._listeners.length; i++) {
      try { this._listeners[i](ev || { kind: 'status' }); }
      catch (e) { /* 渲染层异常不伤数据层 */ }
    }
  };

  // ---- 连接管理 ----------------------------------------------------------

  V4Store.prototype.connect = function () {
    if (this._closed || this._paused) return;
    var self = this;
    this._teardown();
    this.status = this._cur.resumable()
      ? 'reconnecting' : 'connecting';
    // （用户实测 reload 后主窗只剩 live 行，数秒空窗）：冷连接先垫显
    // 本地持久快照（上一会话期的权威快照，可能过期）——服务端 hydration
    // 需数秒构建 21 回合窗，空窗期用户看到「只剩当前回合」；垫片立现旧内
    // 容，权威 snapshot 到达按规则 1 整体覆盖（垫片永不与增量混写）
    if (!this._cur.seq && this.topic === 'main') {
      try {
        var _c = JSON.parse(localStorage.getItem(
          'hg_v4snap:' + this.sid + ':main') || 'null');
        if (_c && _c.snapshot && (_c.snapshot.rows || []).length) {
          this.snap = _c.snapshot;
          this._cur.adopt(_c.toSeq || 0);
          this.inc = _c.inc || '';
          this._notify({ kind: 'snapshot', snap: this.snap });
        }
      } catch (e) { /* 垫片损坏按无处理 */ }
    }
    this._notify();
    var qs = 'sid=' + encodeURIComponent(this.sid) +
      '&topic=' + encodeURIComponent(this.topic);
    // 尾部快建阶段的快照（tailOnly）的行号是另一套空间：不拿它的首行当 from，仍按
    // 首屏尾窗要——服务端等全量换上来才按 from 出指定范围
    if (this.tail && this.snap.rows.length && !this.snap.tailOnly) {
      qs += '&from=' + this.snap.rows[0].rowId;
    } else if (this.tail) {
      qs += '&tail=' + this.tail;
    }
    if (this.epoch && this._cur.resumable()) {
      qs += '&epoch=' + encodeURIComponent(this.epoch) + '&seq=' + this._cur.seq +
        '&inc=' + encodeURIComponent(this.inc || '');
    }
    var es = this._es = new EventSource('/api/harness/v4/stream?' + qs);
    this._lastFrameAt = Date.now();
    es.addEventListener('ack', function (e) {
      self._lastFrameAt = Date.now();
      try {
        var a = JSON.parse(e.data);
        if (a.epoch) self.epoch = a.epoch;
        if (a.inc) self.inc = a.inc;
        if (a.mode === 'snapshot') {
          // 撕裂态：ack 与 snapshot frame 之间若断线，状态会成
          // 「inc=新实例、seq=旧游标」——下次重连身份判据放行，旧投影吃
          // 新实例增量 = 花屏且永不回退快照。故 ack 一到就**作废本地游标**：
          // 归零 + 转为不可信，直到 snapshot frame 落账（_onFrame 里恢复
          // 游标并重新取信）为止。
          self._cur.reset();
        }
        // resume 零帧（安静 feed 续传）也算连上——否则 status 停在
        // connecting，15s ACK 判死窗反复重连（服务端对安静 feed 只 ack
        // 不发帧）
        if (a.mode === 'resume' && self.status !== 'live') {
          self.status = 'live';
          // 服务端判定可续传 → 以它为准，清掉本地「强制快照」意图
          // （否则安静 feed 只 ack 不发帧时该标志会一直挂着）
          self._cur.trust();
          self._notify();
        }
      } catch (err) { /* ack 损坏：等 frame 或判死 */ }
    });
    es.addEventListener('frame', function (e) {
      var f = null;
      try { f = JSON.parse(e.data); } catch (err) { return; }
      self._onFrame(f);
    });
    es.addEventListener('ka', function () { self._lastFrameAt = Date.now(); });
    es.onerror = function () { self._scheduleReconnect(); };
    // 判死双保险：连上却无首帧 / 长期静默（心跳丢失）
    this._ackTimer = setTimeout(function () {
      if (self.status !== 'live') self._scheduleReconnect();
    }, ACK_MS);
    this._silentTimer = setInterval(function () {
      if (Date.now() - self._lastFrameAt > SILENT_MS) self._scheduleReconnect();
    }, 5000);
  };

  V4Store.prototype._scheduleReconnect = function () {
    var self = this;
    if (this._closed || this._paused || this._retryTimer) return;
    this._teardown();
    this.status = 'reconnecting';
    this._notify();
    this._retryTimer = setTimeout(function () {
      self._retryTimer = null;
      self.connect();
    }, RETRY_MS);
  };

  V4Store.prototype._teardown = function () {
    if (this._es) { try { this._es.close(); } catch (e) {} this._es = null; }
    if (this._ackTimer) { clearTimeout(this._ackTimer); this._ackTimer = null; }
    if (this._silentTimer) { clearInterval(this._silentTimer); this._silentTimer = null; }
  };

  V4Store.prototype.close = function () {
    this._closed = true;
    this._olderGuard.kill();
    this._teardown();
    if (this._retryTimer) { clearTimeout(this._retryTimer); this._retryTimer = null; }
    this.status = 'closed';
    this._notify();
  }

  // （连接预算，见 v4main.subFocus）：后台 tab pause——断流清定时器，
  // 快照/游标/桥接 DOM 全保留；激活 resume 携水位续传（越窗自动整窗快照）。
  // pause 期间 connect/_scheduleReconnect 全部早退（桥接看门狗的强制重订阅
  // 也被拦下），不会偷偷把流重新拉起。
  V4Store.prototype.pause = function () {
    if (this._closed || this._paused) return;
    this._paused = true;
    this._olderGuard.revoke();
    this._teardown();
    if (this._retryTimer) { clearTimeout(this._retryTimer); this._retryTimer = null; }
    this.status = 'paused';
    this._notify();
  };

  V4Store.prototype.resume = function () {
    if (this._closed) return;
    if (!this._paused) {
      if (this._es) return;          // 已在前台跑着
      this.connect();                // 从未连过（开在后台）：补连
      return;
    }
    this._paused = false;
    this.connect();
  };;

  // ---- 帧处理（唯一状态推进路径） ----------------------------------------

  V4Store.prototype._onFrame = function (f) {
    this._lastFrameAt = Date.now();
    if (f.kind === 'snapshot') {
      // 规则 1：整体替换，绝不 merge。在途的取页取的是换掉之前的那一份，它回来时一页都不许叠上来
      this._olderGuard.revoke();
      this.snap = f.snapshot;
      this.epoch = f.snapshot.epoch || this.epoch;
      this._cur.land(f.toSeq);
      this.status = 'live';
      this._reconcile();
      this._notify({ kind: 'snapshot', snap: this.snap });
      this._savePad();
      return;
    }
    if (f.kind === 'deltas') {
      if (this.status !== 'live' && this.status !== 'reconnecting') {
        // resume 首帧：ack(mode=resume) 已到但 status 仍非 live——
        // 本地 snap 即权威延续，直接进入应用
        if (this.status !== 'connecting') return;
        this.status = 'live';
        this._cur.trust();
      }
      var applied = this._cur.advance(f.fromSeq, f.toSeq, () => {
        root.V4P.applyDeltas(this.snap, f.deltas);
      });
      // 规则 2：断档不猜——重订阅让服务端裁决（游标已转为不可信，重订阅不带水位）。
      // 重复到的、落在后面的帧也算断档：宁可贵一次重连，不出现错误内容
      if (applied === 'gap') this._scheduleReconnect();
      // 头对上了但区间不前进的（空的、倒退的）直接丢，什么都不做；两种都没落，等下一帧
      if (applied !== 'applied') return;
      this._reconcile();
      this._notify({ kind: 'deltas', deltas: f.deltas, snap: this.snap });
    }
  };

  // ---- overlay 对账（发送链路红线：绝不伪造消息行） -----------------------

  // 垫片存不下整份（超 localStorage 配额）时退而只存尾部一窗：切回来首屏照样立刻能垫显，
  // 前面还有的行（older=true）由服务端快照和往上翻页补齐。整份能存就整份存；尾部一窗
  // 还存不下（单行很大）就逐级缩窗，全存不下就留着旧垫片不动（过期也按规则 1 整窗覆盖）。
  var PAD_TAIL_STEPS = [60, 20, 10];

  function _padValue(self) {
    var key = 'hg_v4snap:' + self.sid + ':main';
    try {
      var text = JSON.stringify({ snapshot: self.snap, toSeq: self.seq, inc: self.inc });
      localStorage.setItem(key, text);
      return;
    } catch (e) { /* 配额满了/存不下：下面退而存尾部一窗 */ }
    var rows = (self.snap && self.snap.rows) || [];
    for (var i = 0; i < PAD_TAIL_STEPS.length; i++) {
      var n = Math.min(PAD_TAIL_STEPS[i], rows.length);
      if (n >= rows.length) continue;          // 整份已经试过，更小的窗才有意义
      var tail = rows.slice(rows.length - n);
      var snap = {};
      for (var k in self.snap) snap[k] = self.snap[k];
      snap.rows = tail;
      snap.firstRowId = tail[0].rowId;
      snap.older = true;          // 前面还有行没存进来
      // 导轨刻度只留尾窗里还在的回合：全量的 turns 指的是已截掉的旧行，点不到
      if (Array.isArray(snap.turns)) {
        snap.turns = snap.turns.filter(function (t) { return t.f >= tail[0].rowId; });
      }
      try {
        localStorage.setItem(key,
          JSON.stringify({ snapshot: snap, toSeq: self.seq, inc: self.inc }));
        return;
      } catch (e) { /* 更小的窗再试 */ }
    }
  }

  // 本地垫片晚点写（下一轮冷连接靠它垫显；只写主会话的，子窗不写防超限）。整份快照的序列化与写盘是同步的，
  // 长会话上有几十毫秒，跟同一拍里视图的重建挤在一起就是切过来时的一顿。
  // 写的是到点那一刻的投影与游标——这期间落下的增量也算在内，两者对得上，下次垫着它续传才不会把落过的
  // 增量再落一遍。游标到点时不可信（断档了、在等重订阅给的快照）就不写：宁可这次没有垫片，不留一份内容与
  // 游标对不上的。连接关闭不取消它：切走之前刚到的那份快照照样留下，切回来才有得垫；会话删掉了才收回（forgetPad）
  V4Store.prototype._savePad = function () {
    if (this.topic !== 'main') return;
    var self = this;
    if (this._padTimer) clearTimeout(this._padTimer);
    var group = _padWait[this.sid];
    if (!group) group = _padWait[this.sid] = [];
    if (group.indexOf(this) < 0) group.push(this);
    this._padTimer = timeout(function () {
      self._padTimer = 0;
      var list = _padWait[self.sid];
      if (list) {
        var i = list.indexOf(self);
        if (i >= 0) { if (list.length === 1) delete _padWait[self.sid]; else list.splice(i, 1); }
      }
      if (!self._cur.resumable()) return;
      // 尾部快建阶段的快照（行号是另一套空间）：不拿去当垫片——下次冷连接拿它的
      // 首行号当 from 会对不上全量投影的行号。等全量快照落下来再写。
      if (self.snap && self.snap.tailOnly) return;
      _padValue(self);
    }, PAD_DELAY_MS);
  };

  // 会话删掉了：它排着的那一回写垫片收回来。删会话的回收刚把垫片键删掉，不收的话它到点又写回去，
  // 留下一份没人认的——每删一个会话攒一个。同一个会话切走又切回，新旧两个仓库可能都排着，按会话号一起收
  V4Store.forgetPad = function (sid) {
    var group = _padWait[sid];
    if (!group) return;
    delete _padWait[sid];
    for (var i = 0; i < group.length; i++) {
      if (group[i]._padTimer) clearTimeout(group[i]._padTimer);
      group[i]._padTimer = 0;
    }
  };

  // 强制重对齐：不再信任本地游标——重订阅不带水位，由服务端给一份权威快照。回滚换代、
  // 投影长时间不动、命令发出后投影迟迟不更新，都走这里；连接已关、已暂停、已在重连
  // 途中时不重连（与 _scheduleReconnect 同一道门）
  V4Store.prototype.realign = function () {
    this._cur.distrust();
    this._scheduleReconnect();
  };

  V4Store.prototype.markPending = function (cmdId) {
    var self = this;
    this.overlay.push({ cmdId: cmdId, at: Date.now() });
    setTimeout(function () {
      var still = self.overlay.some(function (o) { return o.cmdId === cmdId; });
      if (!still) return;
      // ACK 后投影静默超窗：不重放不伪造，重订阅恢复权威投影。
      // connecting 态卡死同样要重连——realign 自带 closed/paused/防重入门；
      // 只放行 live 的话极端竞速下首帧要等满 ACK_MS
      self.realign();
    }, WATCHDOG_MS);
  };

  V4Store.prototype._reconcile = function () {
    if (!this.overlay.length) return;
    var rows = this.snap.rows;
    var now = Date.now();
    this.overlay = this.overlay.filter(function (o) {
      if (now - o.at > OVERLAY_TTL) return false;      // 放弃对账
      for (var i = 0; i < rows.length; i++) {
        var r = rows[i];
        if (r.kind === 'user_input' && r.cmd === o.cmdId) return false;
      }
      return true;
    });
  };

  // ---- 往上翻：某一行之前更早的一页（/v4/older，只读、无状态）----

  var OLDER_BIG_PAGE = 200;    // 要一路往前取、补齐开头被截断的回合时一页要多少行：服务端的上限，要多了也被夹到这儿

  // 往前取页接在投影最前面，返回它有没有接上。不给 until 只取一页（滚到顶时往前翻）：一页多少行用服务端的默认页。
  // until 给了行号：一路取到那一行在手里为止（导轨点了窗口之外的一个回合）——一页 200 行、取完只通知一次，
  // 取的过程中界面不动。want 是这一趟每页要多少行，不给按上面两种各自的开头。
  // 同一时刻只有一趟在途，谁要都是同一张回执。快照到达、重对齐、切走、转后台都作废在途的那一趟，在途期间
  // 投影的开头换了也一样：它取的是那时的投影，回来时对不上手里这一份。取不到就照旧停在这一页，不进错误态——
  // 下次滚到顶再取。只收排在它已有的第一行之前的：服务端重复给的、已经不在的不叠上去
  V4Store.prototype.loadOlder = function (until, want) {
    if (this._older) return this._older;
    if (this._closed || this._paused || !this.snap.older || !this.snap.rows.length) return Promise.resolve(false);
    // 尾部快建阶段的快照（tailOnly）：行号是另一套空间，能翻但要带上 tailOnly=1
    // 让服务端按尾部投影取页、对不上（全量已换上来）就回空页丢弃；换全量的整窗
    // 快照会顶掉这一份（行号回到全量投影的空间），在途的旧页靠下方 fresh 校验作废
    var tailOnly = !!this.snap.tailOnly;
    var first = this.snap.rows[0].rowId;
    var far = until > 0;        // 要一直取到那一行在手里
    if (far && until >= first) return Promise.resolve(true);      // 要的那一行已经在手里：不用取
    var self = this;
    var ticket = this._olderGuard.claim();
    var limit = want > 0 ? want : (far ? OLDER_BIG_PAGE : 0);
    var fresh = function () {
      return self._olderGuard.live(ticket) && self.snap.rows[0].rowId === first
        && !!self.snap.tailOnly === tailOnly;
    };
    var page = function (before) {
      return fetch('/api/harness/v4/older?sid=' + encodeURIComponent(self.sid) + '&before=' + before
        + (limit ? '&limit=' + limit : '') + (tailOnly ? '&tailOnly=1' : ''))
        .then(function (r) { return r.json(); });
    };
    this._older = (async function () {
      try {
        var pages = [];
        var before = first;
        var more = true;
        for (;;) {
          var j = await page(before);
          if (!fresh() || !j || !j.ok) return false;
          // 服务端说行号空间已对不上（尾部投影已换全量）：这一页作废，等新快照
          if (j.stale) return false;
          var rows = j.rows || [];
          // 服务端说前面还有、给出来的却是空的：不空转
          if (!rows.length) { more = false; break; }
          pages.push(rows);
          before = rows[0].rowId;
          more = !!j.more;
          if (!far || !more) break;                      // 只要一页，或者已经到头
          if (rows[0].rowId <= until) break;             // 要的那一行已经取回来了
        }
        if (!fresh()) return false;
        var add = [];
        for (var i = pages.length - 1; i >= 0; i--) add = add.concat(pages[i]);
        add = add.filter(function (r) { return r.rowId < first; });
        self.snap.rows = add.concat(self.snap.rows);
        if (add.length) self.snap.firstRowId = add[0].rowId;
        self.snap.older = more;          // 前头还有没有页：视图照它决定还要不要取
        self._notify({ kind: 'older', snap: self.snap });
        self._savePad();
        return add.length > 0;
      } catch (e) {
        return false;
      } finally {
        self._older = null;
      }
    })();
    return this._older;
  };

export { V4Store };
