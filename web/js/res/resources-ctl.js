// 离线资源状态与安装的控制器（纯 JS，不拼界面结构）：红条状态、安装面板数据、安装任务跟随、
// 首启自动准备的发起入口。纯逻辑在 res-pure.js，React 渲染层在 resources.jsx（产物 resources.js，
// 对外导出 ResPanel）。
//
// 分工：工具本体已自足（Electron/Chromium + 打包的 Python）；资源包只剩可选集成
// （Node/Git/claude/codegraph/OnlyOffice/pydeps）。缺任何一项都只影响相关功能，不锁死工具——
// 这里负责在界面顶部挂一条常驻红条 + 一个安装面板。「常驻」是刻意的：不用 showBanner
// （3 秒淡出），用户可以点「忽略」，忽略后写 config，不再打扰，但设置里仍可查看。
import { _notifyDismiss, notifyPop } from '../core/util.js';
import { dispatchUi, hasUiAction } from '../core/sense.js';
import { poller } from '../core/poll.js';
import { timeout } from '../core/timers.js';
import { createStore } from '../core/store.js';
import { _resMissing } from './res-pure.js';

// jsx 渲染层在模块顶层登记挂载回调（建 React 根）
export const resApi = { mountBar: null, mountModal: null };

var _resState = null;      // 最近一次 /api/resources/status
var _resPollStop = null;   // 当前那个跟随轮询器的「停下」函数
// 首启自动准备进行中：红条据此改口，不再把正在装的项说成「缺少」；任务结束时
// 据此通知。由 _resTaskEnded 复位——设置页重开会接管轮询，发起时的
// onDone 不会再触发（通知只挂在 onDone 上，被接管就没了）
var _resAutoBusy = false;
var _resAutoNames = null;   // 这一轮在装哪几项的名字（通知用）
var _barStore = createStore({ miss: [], busy: false });
var _barRoot = null, _barHost = null;

function _resFetch(url, opt) {
  // 接口被旧版后端（404/405 回 Werkzeug HTML）或代理 / 安全软件（200+HTML 错误页）劫走时，
  // 裸 r.json() 抛天书 SyntaxError——先验 content-type，换可定位的人话
  return fetch(url, opt).then(function (r) {
    var ct = (r.headers.get('content-type') || '');
    if (ct.indexOf('json') >= 0) return r.json();
    return r.text().then(function (t) {
      throw new Error('HTTP ' + r.status + (r.ok
        ? '，返回的是网页而非接口数据（代理 / 安全软件拦截？）'
        : '，接口不可用（exe 版本过旧？升级后再试）')
        + '：' + t.slice(0, 60));
    });
  });
}

// ---- 状态 ----

function resRefresh() {
  return _resFetch('/api/resources/status').then(function (j) {
    // 接口返回的 ok 是 not hard_missing——拿它当画条条件的话，「硬资源缺失」
    // 这个最该提示的场景反而不画条（旁路启动时用户看到空页面毫无线索）。
    // 只要 items 在就画，按 hard 区分文案。
    if (!j || !j.items) return j;
    _resState = j;
    resPaint();
    return j;
  }).catch(function () { return null; });
}

// ---- 常驻红条 ----

function resPaint() {
  var miss = _resMissing(_resState);
  if (!miss.length) {
    if (_barRoot) { try { _barRoot.unmount(); } catch (_) {} _barRoot = null; }
    if (_barHost) { _barHost.remove(); _barHost = null; }
    // 红条撤了要把让出的顶部空间还回去（36px 白缝）
    if (document.body) document.body.style.paddingTop = '';
    return;
  }
  _barStore.set({ miss: miss, busy: _resAutoBusy });
  if (!_barRoot && resApi.mountBar) {
    _barHost = document.createElement('div');
    _barHost.id = 'resBarHost';
    document.body.appendChild(_barHost);
    // 让出顶部空间（主容器下移，避免挡住标题栏）
    document.body.style.paddingTop = '36px';
    _barRoot = resApi.mountBar(_barHost, _barStore, {
      onInstall: function () {
        // 用户原话：「这个红条可以复用的，引导用户使用离线包或者在线安装，
        // 引导用户进入外部依赖安装界面~」：按钮打开设置页的外部依赖安装分区，
        // 那里离线包和在线安装都有；设置页打不开才退回弹窗。
        // 经指令总线发 open_settings（settings.js 登记处理者）——资源面板不直接依赖设置页。
        if (hasUiAction('open_settings')) {
          dispatchUi({ action: 'open_settings', section: 'resources' });
        } else {
          resOpenPanel();
        }
      },
      onIgnore: function () {
        // 自动准备进行时红条上剩下的只有装不了的项，照常忽略
        var kinds = miss.map(function (m) { return m.kind; });
        if (!kinds.length) return;
        _resFetch('/api/resources/ignore', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ kinds: kinds })
        }).then(function () {
          if (_resState) _resState.ignored = (_resState.ignored || []).concat(kinds);
          resPaint();
        });
      },
    });
  }
}

// ---- 安装面板 ----

function _resPickFile() {
  // 优先用工具的文件选择（原生对话框）；不可用则让用户手填路径
  if (window.pywebview && pywebview.api && pywebview.api.pick_any) {
    return pywebview.api.pick_any().then(function (r) {
      if (!r) return '';
      return (typeof r === 'string') ? r : (r.path || '');
    }).catch(function () { return ''; });
  }
  return Promise.resolve('');
}

// 安装面板的仓库：list 状态（null = 检测中）、日志行、进度、装中标记、错误、手动路径输入框
var _panelStore = null, _panelRoot = null, _panelHost = null;

function resOpenPanel() {
  if (_panelStore) _panelClose();   // 已开着：关掉重建（与旧实现 remove 后重建一致）
  _panelStore = createStore({
    list: _resState, installing: false, log: [], prog: null, err: '', manual: null,
  });
  if (!resApi.mountModal) return;
  _panelHost = document.createElement('div');
  document.body.appendChild(_panelHost);
  _panelRoot = resApi.mountModal(_panelHost, _panelStore, _panelCtl);
  resRefresh().then(function (st) { _panelRenderList(st); });
  _resResumeIfRunning();
}

function _panelClose() {
  if (_panelPoll) { _panelPoll.stop(); _panelPoll = null; }
  if (_panelRoot) { try { _panelRoot.unmount(); } catch (_) {} _panelRoot = null; }
  if (_panelHost) { _panelHost.remove(); _panelHost = null; }
  _panelStore = null;
}

var _panelPoll = null;

function _panelRenderList(st) {
  if (_panelStore) _panelStore.set({ list: st });
}

// 重开恢复式显示：后台任务还在跑时，从 poll 拉全量 log + 当前进度，
// 重建「装中」态并接续轮询（旧回调写的旧 DOM 已移除，此处新开一路）
function _resResumeIfRunning() {
  var my = _panelStore;
  _resFetch('/api/resources/poll').then(function (s) {
    if (!_panelStore || _panelStore !== my || !s || !s.running) return;
    var lg = (s.log || []).map(function (it) { return (typeof it === 'string') ? it : (it.msg || ''); });
    var seenSeq = 0;
    (s.log || []).forEach(function (it) { if (it && typeof it.seq === 'number') seenSeq = Math.max(seenSeq, it.seq); });
    _panelStore.set({ installing: true, log: lg, prog: _progOf(s), err: '' });
    if (_panelPoll) _panelPoll.stop();
    _panelPoll = poller(function () {
      if (!_panelStore || _panelStore !== my) return;
      return _resFetch('/api/resources/poll').then(function (st) {
        if (!_panelStore || _panelStore !== my) return;
        var add = [];
        (st.log || []).forEach(function (it) {
          var sq = (it && typeof it.seq === 'number') ? it.seq : 0;
          if (sq <= seenSeq) return;
          seenSeq = sq;
          add.push((typeof it === 'string') ? it : (it.msg || ''));
        });
        if (add.length) _panelStore.set({ log: _panelStore.get().log.concat(add), prog: _progOf(st) });
        else _panelStore.set({ prog: _progOf(st) });
        if (st.done || !st.running) {
          if (_panelPoll) { _panelPoll.stop(); _panelPoll = null; }
          _panelStore.set({ installing: false, prog: null });
          if (st.ok_done) {
            notifyPop(st.note ? ('资源包安装完成 · ' + st.note) : '资源包安装完成', 5000);
          } else if (st.err) {
            _panelStore.set({ err: st.err });
          }
          resRefresh().then(function (st2) { _panelRenderList(st2); });
        }
      }).catch(function () { if (_panelPoll) { _panelPoll.stop(); _panelPoll = null; } });
    }, { ms: 700, immediate: false });
    _panelPoll.poke();
  }).catch(function () {});
}

function _progOf(st) {
  var tot = st.total || 0, cur = st.bytes || 0;
  var pct = tot ? Math.min(100, Math.round(cur * 100 / tot)) : 0;
  return {
    text: (st.phase || '正在安装') +
      (tot ? ' · ' + Math.round(cur / 1048576) + ' / ' + Math.round(tot / 1048576) + ' MB (' + pct + '%)' : '') +
      (st.cancelling ? ' · 正在取消…' : ''),
  };
}

var _panelCtl = {
  close: function () { _panelClose(); },
  refresh: function () {
    _panelRenderList(null);
    resRefresh().then(function (st) { _panelRenderList(st); });
  },
  pick: function () {
    _resPickFile().then(function (p) {
      if (p) { startInstall(p); return; }
      if (_panelStore) _panelStore.set({ manual: { v: '' } });
    });
  },
  manualToggle: function () {
    if (!_panelStore) return;
    _panelStore.set({ manual: _panelStore.get().manual ? null : { v: '' } });
  },
  manualInput: function (v) { if (_panelStore) _panelStore.set({ manual: { v: v } }); },
  manualCancel: function () { if (_panelStore) _panelStore.set({ manual: null }); },
  manualOk: function () {
    var m = _panelStore && _panelStore.get().manual;
    var v = m ? (m.v || '').trim() : '';
    if (!v) return;
    _panelStore.set({ manual: null });
    startInstall(v);
  },
  cancel: function () { resCancel(); },
};

function startInstall(path) {
  if (!_panelStore) return;
  var my = _panelStore;
  my.set({ installing: true, log: [], err: '', prog: null });
  _resRun({
    path: path,
    onLog: function (msg) {
      if (_panelStore !== my) return;
      _panelStore.set({ log: _panelStore.get().log.concat([msg]) });
    },
    onDone: function (r) {
      if (_panelStore !== my) return;
      _panelStore.set({ installing: false, prog: null });
      if (r.ok) {
        notifyPop(r.note ? ('资源包安装完成 · ' + r.note) : '资源包安装完成',
                    r.note ? 8000 : 3000);
        resRefresh().then(function (st) { if (_panelStore === my) _panelRenderList(st); });
      } else {
        _panelStore.set({ err: r.err || '安装失败' });
      }
    }
  });
}

// 全应用只该有一个安装任务（后端 _state 单例，第二个 POST 得 409）。
// 红条面板与设置页共用同一轮询器——opts 里注入各自的 DOM 回调。
// 回调一律包住：调用方（设置页）在安装中切分区会让它的 DOM 引用失效，
// 抛出的 TypeError 会中断这一轮 .then，导致 done 结算与 onDone 永不执行、
// 轮询定时器空转。这里兜住，保证结算链不被 UI 异常打断。
function _safe(fn, arg) {
  try { fn(arg); } catch (e) {
    if (window.console) console.warn('res callback:', e);
  }
}

// <res-follow>
// 任务结束时的收尾，对「不是发起者」的地方也要做：红条的「正在
// 自动准备」不能只靠发起时那个 onDone 来复位——设置页重开会接管轮询，发起时
// 的 onDone 就不会再触发。凡是跟随任务的轮询，结束时都先走这里。
// o.ui：有界面在跟随（设置页接管了轮询）——通知交给它的 onDone 弹，这里不弹，
//       否则同一个任务弹两条；o.lost：是轮询失败而不是任务结束。
function _resTaskEnded(s, o) {
  o = o || {};
  var auto = _resAutoBusy, names = _resAutoNames || [];
  _resAutoBusy = false;
  _resAutoNames = null;
  if (!s.ok_done) resPaint();       // 没装成：红条照旧说「缺少」；装成了 resRefresh 会重画
  if (!o.ui) {
    if (o.lost) {
      // 轮询失败 ≠ 任务失败（后端重启、一次非 JSON 响应都会走到这）：任务多半还在
      // 后台跑，不能说成「没有全部成功」
      notifyPop('与运行环境自动准备的连接中断了，它可能仍在后台进行——到「设置 → 外部依赖安装」查看',
                8000);
    } else if (auto) {
      var msg, ms;
      if (s.no_net) {
        // 后端这一轮因为没网什么都没下载（它报 ok，但不是「装好了」）——如实说
        msg = '网络不通，这次没有自动准备运行环境——联网后再打开工具会自动继续'; ms = 8000;
      } else if (s.ok_done) {
        msg = '运行环境已自动准备好' + (names.length ? '：' + names.join('/') : ''); ms = 5000;
      } else if (s.cancelled) {
        msg = '已暂停自动准备（设置 → 外部依赖安装 里可以继续）'; ms = 8000;
      } else if (s.phase === '没有开始' && s.note) {
        // 根本没开工（工具目录不可写）：后端给的就是「怎么办」，原样说
        msg = String(s.note); ms = 9000;
      } else {
        msg = '运行环境自动准备没有全部成功：' + String(s.err || '').slice(0, 100); ms = 8000;
      }
      notifyPop(msg, ms);
    }
  }
  // 任务结束后重读状态：红条按最新结果重画。不再在这里接着发起——一轮该装什么
  // 由后端的计划决定（见 autoStart），没装成的下次打开再试、次数有上限。
  // 状态读不到（接口失败）时红条补画一次——否则它停在「正在自动准备」，直到三分钟后的定时器
  var repaint = function () { try { resPaint(); } catch (e) { /* 画红条失败不影响收尾 */ } };
  resRefresh().then(function (st) { if (!st) repaint(); })
              .catch(repaint);
}

// 只读订阅：别的界面（设置页的「自动准备」状态卡）想跟着任务进度刷新，自己不起
// 轮询器——全应用仍然只有跟随任务的那一个在发请求。返回取消订阅的函数。
var _resPollFans = [];
function _resOnPoll(fn) {
  if (typeof fn !== 'function') return function () {};
  _resPollFans.push(fn);
  return function () {
    var i = _resPollFans.indexOf(fn);
    if (i >= 0) _resPollFans.splice(i, 1);
  };
}

// 跟随「当前那一个」安装任务：只轮询，不发起。全应用只有一个任务（后端
// _state 单例），也只该有一个轮询器——新的跟随者接管时把上一个停掉，上一个的
// 回调从此不再触发（它们属于已经不在页面上的旧界面）。
// 设置页每次重建分区都调它：任务在后端后台跑，关页面不会停它；重开时把
// 已有的日志从头接上，继续跟随到结束。tests/js/res-follow.test.mjs 按标记切出本段测行为。
function _resFollow(o) {
  o = o || {};
  var hasUi = !!o.onDone;          // 有界面在跟随：收尾的通知交给它的 onDone 弹
  var onLog = o.onLog || function () {};
  var onTick = o.onTick || function () {};
  var onDone = o.onDone || function () {};
  // 先让上一个轮询器知道自己被接管了（它迟到的回应从此作废），再建自己的
  if (_resPollStop) {
    try { _resPollStop(); } catch (e) { if (window.console) console.warn(e); }
  }
  // 后端 log 是累积数组（超 400 条会裁剪头部）——不能用数组下标做游标，
  // 否则裁剪后下标恒失效、尾部日志永不投递（面板像卡死）。
  // 用后端单调递增的 seq 增量投递。整轮判断用哪种游标——只要本轮有带
  // seq 的条目就走 seq；全部无 seq（旧后端/混合状态）才退回下标游标。
  // 模式一旦确定就锁死：每轮重算的话，后端形态一翻转，另一套
  // 游标还是 0，会把整段日志重放一次。
  var seenSeq = 0, seenIdx = 0, resMode = null, stopped = false, myPoll = null;

  function stop() {
    stopped = true;
    if (myPoll) { try { myPoll.stop(); } catch (_) {} myPoll = null; }
    if (_resPollStop === stop) _resPollStop = null;
  }
  function poll(live) {
    return _resFetch('/api/resources/poll').then(function (s) {
      if (stopped || (live && !live())) return;            // 已被接管 / 已结束 / 这一拍已过期：迟到的回应作废
      _safe(onTick, s);
      for (var fi = 0; fi < _resPollFans.length; fi++) _safe(_resPollFans[fi], s);
      var lg = s.log || [];
      if (resMode === null && lg.length) {
        resMode = 'idx';
        for (var k = 0; k < lg.length; k++)
          if (lg[k] && typeof lg[k].seq === 'number') { resMode = 'seq'; break; }
      }
      var useSeq = (resMode !== 'idx');
      for (var i = 0; i < lg.length; i++) {
        var it = lg[i];
        if (useSeq) {
          var sq = (it && typeof it.seq === 'number') ? it.seq : 0;
          if (sq <= seenSeq) continue;      // 无 seq 的条目在 seq 模式下跳过
          seenSeq = sq;
        } else {
          if (i < seenIdx) continue;
          seenIdx = i + 1;
        }
        _safe(onLog, it && it.msg);
      }
      if (!s.done) return;
      stop();
      // 装中标记清除（背景关闭禁令解除——配套恢复式显示）
      var _panel = document.getElementById('resPanel');
      if (_panel && _panel.dataset.installing) delete _panel.dataset.installing;
      // 取消用后端显式字段判定——按 /取消/.test(s.err) 判会把任何
      // 含「取消」二字的真实失败误报成「已取消安装」
      try { _resTaskEnded(s, { ui: hasUi }); } catch (e) { if (window.console) console.warn('res task end:', e); }
      _safe(onDone, { ok: !!s.ok_done, err: s.err || '', result: s.result,
                      cancelled: !!s.cancelled, note: s.note || '',
                      no_net: !!s.no_net });   // 无网跳过的那一轮：后端报 ok 但什么都没装
      if (s.ok_done) resRefresh();
    }).catch(function (e) {
      if (stopped || (live && !live())) return;
      // 轮询本身失败（后端重启等）也要收尾，否则定时器永不停
      stop();
      // 自动安装的任务收尾也要走：否则红条的「正在准备」再没人复位——这个轮询器
      // 已经停了，而任务未必真的结束（一次非 JSON 响应就会触发）
      try { _resTaskEnded({ ok_done: false, err: '轮询失败', cancelled: false },
                          { ui: hasUi, lost: true }); }
      catch (e2) { if (window.console) console.warn('res task end:', e2); }
      // 订阅者（设置页的状态卡）只靠这一路拿进度：不告诉它，它的世界就停在最后一帧
      // 「正在下载」——后端装完了也不刷新。发一帧合成的
      // 「这一轮断了」：订阅者收到 done 会去重读状态，后端还在跑就重新接上
      var lost = { done: true, lost: true, running: false, auto: false, ok_done: false,
                   err: '轮询失败', cancelled: false, log: [] };
      for (var lf = 0; lf < _resPollFans.length; lf++) _safe(_resPollFans[lf], lost);
      // lost：让跟随的界面也知道「这是连接断了，不是任务失败」
      _safe(onDone, { ok: false, err: '轮询失败：' + e, lost: true });
    });
  }
  myPoll = poller(poll, { ms: 700, immediate: false });
  _resPollStop = stop;
  return myPoll;   // 句柄：_resPollStop 调 stop 时连带停掉
}
// </res-follow>

// 发起安装并跟随它。清理放在启动成功之后（实测无条件先清会 UI 卡死）：
// 无条件先清轮询器的话——A 跑到一半时再点一次，后端 409 直接 return，
// A 的轮询已被清，A 的 onDone 永不执行，设置页的按钮永久灰。
function _resRun(opts) {
  var o = opts || {};
  return _resFetch('/api/resources/install', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      path: o.path, kinds: o.kinds || null, force: !!o.force,
      mode: o.mode || 'offline'   // online 走在线安装（无需 path）
    })
  }).then(function (j) {
    if (!j.ok) {
      _safe(o.onDone || function () {}, { ok: false, err: j.err || '启动失败' });
      return j;
    }
    _resFollow(o);
    return j;
  }).catch(function (e) {
    _safe(o.onDone || function () {}, { ok: false, err: String(e) });
    return { ok: false, err: String(e) };
  });
}

function resCancel() {
  return _resFetch('/api/resources/cancel', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }
  });
}

// ---- 启动钩子 ----
// 首屏后延迟 1.2s 再检测（不抢启动性能；探测会起 3 个子进程，已 60s 缓存）
function boot() {
  timeout(function () {
    resRefresh().then(function (st) {
      if (!st) return;
      // 装完后可能恢复——每 3 分钟复查一次（用户装了系统级 Git 也能消红条）
      poller(function () { return resRefresh(); }, { ms: 180000, immediate: false });
      // 打开工具时的自动准备：装什么由后端定，这里只请它开始并跟随（见 autoStart）
      return autoStart();
    });
  }, 1200);
}

// <res-auto>
// 打开工具时的自动准备（用户令：所有资源首启自动装，用户不用点任何东西）。
// 装什么、什么顺序、失败几次不再试——全在后端（res_prepare 的计划）；这里只做一件事：
// 请后端「开始这一轮」，然后跟随它。**自动准备只有这一个发起方**：后端不给它登记
// 启动钩子（默认的双进程形态下那种钩子永远不执行，见 res_prepare 的模块说明）。
// 「用户关了开关 / 按过暂停就不再自动开始」的门在后端的 start 分支，请求带 auto 标记。
// 后端只有一个任务槽：已经有任务在跑（用户手点的、刷新前发起的）就不抢，接上它跟着走
// ——否则刷新页面之后那个任务结束了没人收尾，红条停在「正在准备」。
// 返回值是 promise：'started'（本次发起）/ 'running'（已有任务在跑，已接上）/
// 'none'（没有要装的、被门挡下的、或不认识这个接口的旧后端）。本会话只发起一次。
// 按标记切出这一段、放进 vm 直接测行为的是 tests/js/res-follow.test.mjs。
var _resNone = function () { return Promise.resolve('none'); };

// 已有任务在跑：不抢。这个页面要是没有别的跟随器就接上一个；设置页随后接管时会
// 把它停掉，不会出现两个轮询器。任务是自动准备的（后端 poll 带 auto）时红条改口
function _resAdoptRunning(s) {
  if (s && s.auto && !_resAutoBusy) {
    _resAutoBusy = true;
    _resAutoNames = null;
    try { resPaint(); } catch (e) { /* 画红条失败不影响跟随 */ }
  }
  if (!_resPollStop) _resFollow({});
  return 'running';
}

function autoStart() {
  var armed = false, tip = null;   // armed：本次调用设下了「只发起一次」的标记
  // 设了标记之后这一步自己出异常：撤回标记、红条状态和已弹的通知
  // （标记残留 = 本次打开不再装且没有任何通知）
  var undo = function () {
    try { sessionStorage.removeItem('fc_auto_res_prepare'); } catch (e) { /* 存储不可用：没标记可撤 */ }
    _resAutoBusy = false;
    _resAutoNames = null;
    armed = false;
    if (tip) {
      try { _notifyDismiss(tip); } catch (e2) { /* 已经关了 */ }
    }
    tip = null;
    try { resPaint(); } catch (e3) { /* 画红条失败不影响撤回 */ }
  };
  try {
    // 本页面会话发起过了（标记还在：比如刷新了页面）：任务可能还在后台跑，先看一眼、
    // 在跑就接上——不接的话任务结束了没人收尾：不弹通知，红条要等 3 分钟后的定时器才消
    var marked = false;
    try { marked = !!sessionStorage.getItem('fc_auto_res_prepare'); } catch (e0) { /* 存储不可用：没标记 */ }
    return _resFetch('/api/resources/poll').then(function (s) {
      if (s && s.running) return _resAdoptRunning(s);
      if (marked) return 'none';
      return _resFetch('/api/resources/prepare', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        // auto：告诉后端「这是打开工具时自动发起的，不是用户点的按钮」——它据此过
        // 「开关关了 / 按过暂停 / 临时实例」三道门。门只在后端（发起方可能不止一个）
        body: JSON.stringify({ action: 'start', auto: true })
      }).then(function (j) {
        if (!j || !j.ok) {
          // 被拒（查 poll 时还没任务，发起的那一刻已经有了）：不叫失败，接上它
          return /已有安装任务/.test(String((j && j.err) || '')) ? _resAdoptRunning() : 'none';
        }
        if (!j.started) return 'none';          // 都已就绪，这一轮没有要装的
        try {
          sessionStorage.setItem('fc_auto_res_prepare', '1');
          armed = true;
        } catch (e) { /* 存储不可用：没有标记，任务结束时后端也不会重复发起 */ }
        var names = (j.order || []).filter(function (x) { return x.action === 'do'; })
          .map(function (x) { return x.name; });
        _resAutoBusy = true;
        _resAutoNames = names;
        resPaint();
        tip = notifyPop('正在自动准备运行环境：' + (names.join('/') || '缺少的组件') +
                        '…（设置 → 外部依赖安装可查看进度或暂停）', 8000);
        // 结束时的收尾在 _resTaskEnded（跟随任务的轮询结束时都会走）：这里不传
        // onDone——设置页重开会接管轮询，传了也不会触发
        _resFollow({});
        return 'started';
      });
    }).catch(function () { if (armed) undo(); return 'none'; });
  // 同步 catch 到这里时标记一定还没设（armed 只在异步回调里才置真），不需要撤回
  } catch (_) { return _resNone(); /* 自动准备是增强路径，任何异常都不能影响工具本身 */ }
}

// 首启自动准备的控制接口（设置页的状态中心用）：action = pause | resume | retry | skip | unskip
function _resPrepareAct(action, kind) {
  return _resFetch('/api/resources/prepare', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: action, kind: kind || '' })
  });
}
// </res-auto>

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot);
} else {
  boot();
}

export {
  resRefresh, resOpenPanel, _resRun, resCancel, _resFollow, _resOnPoll,
  autoStart, _resPrepareAct, _resPickFile,
};
