// 41-resources.js —— 离线资源状态与安装（v4.1，用户拍板）
//
// 分工（换壳 P4 起）：工具本体已自足（Electron/Chromium + 打包的 Python）；
// 资源包只剩可选集成（Node/Git/claude/codegraph/OnlyOffice/pydeps）。
// 缺任何一项都只影响相关功能，不锁死工具——这里负责在界面顶部挂一条
// 常驻红条 + 一个安装面板。
//
// 「常驻」是刻意的：不用 showBanner（3 秒淡出），用户可以点「忽略」，
// 忽略后写 config，不再打扰，但设置里仍可查看。

// 全盘模块化阶段 3：对外表面只有本模块的导出 ResPanel（设置页 sys/settings.js
// 经 import 取用；它接管轮询、发起安装）。
import { ICO16 } from '../core/icons.js';
import { _notifyDismiss, notifyPop } from '../core/util.js';
import { dispatchUi, hasUiAction } from '../core/sense.js';

  var _resState = null;      // 最近一次 /api/resources/status
  var _resPollTimer = null;
  // 当前那个轮询器的「停下」函数。接管时要先调它——光摘掉定时器不够，旧轮询里
  // 已经在路上的那次请求回来时并不知道被接管了，照样会把任务结算一遍
  var _resPollStop = null;
  var _resBarId = 'resBar';
  // 首启自动准备进行中：红条据此改口，不再把正在装的项说成「缺少」；任务结束时
  // 据此通知。与原来一样由 _resTaskEnded 复位——设置页重开会接管轮询，发起时的
  // onDone 不会再触发（2026-12-01 评审：通知只挂在 onDone 上，被接管就没了）
  var _resAutoBusy = false;
  var _resAutoNames = null;   // 这一轮在装哪几项的名字（通知用）

  function _resEsc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function _resFetch(url, opt) {
    // 同 settings.js 性能模式防线：接口被旧版后端（404/405 回 Werkzeug
    // HTML）或代理 / 安全软件（200+HTML 错误页）劫走时，裸 r.json() 抛
    // 天书 SyntaxError——先验 content-type，换可定位的人话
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
      // C7（全审）：接口返回的 ok 是 not hard_missing——早前 `if (!j.ok) return`
      // 会让「硬资源缺失」这个最该提示的场景反而不画条（旁路启动时用户看到
      // 空页面毫无线索）。只要 items 在就画，按 hard 区分文案。
      if (!j || !j.items) return j;
      _resState = j;
      resPaint();
      return j;
    }).catch(function () { return null; });
  }

  function _resMissing() {
    if (!_resState) return [];
    var ignored = _resState.ignored || [];
    return (_resState.items || []).filter(function (it) {
      // a455（第三轮审计 P2）：unknown=探测没跑出结论（超时/杀毒首扫），
      // 不是缺失。后端 res_install 已专门为 unknown 写了「不是失败」分支，
      // 这里若把它算进红条，会把「装了、只是慢」报成「缺少，请重装」。
      if (it.state === 'unknown') return false;
      return !it.ok && ignored.indexOf(it.kind) < 0;
    });
  }

  // <res-bar-rules>
  // 红条说什么、给不给「去安装」（纯函数；tests/js/res-pick-rules.test.mjs 按标记
  // 切出这一段直接测行为）。miss 是缺失项的列表（已排除 unknown 与被忽略的）。
  // 每项的 offline / online 是它的安装通道。两条通道都没有的（安装包形态下随
  // 安装包自带的文档运行时、qpdf）单独说，并且不给「去安装」——那个页面装不了
  // 它们，按钮把人引过去只会看到「未知资源」（2026-11-30 自审 D-1、F-17）。
  // busy：首启自动准备正在进行——能在线装的项都在这一轮里，不再说「缺少」。不在
  // 这一轮里的照旧说：随包自带却缺了的（还是「安装包不完整」）、不自动装的（OnlyOffice）
  function _resBarModel(miss, busy) {
    var all = miss || [];
    var names = function (xs) {
      return xs.map(function (m) { return m.name; }).join(' / ');
    };
    var fixable = function (m) { return !!m.offline || !!m.online; };
    if (busy) {
      // 正在装的不是「缺少」，是在路上。「去安装」不给正在装的那些——点过去只会看到
      // 一个已经在跑的任务，要暂停去设置页
      var bundledBusy = all.filter(function (m) { return !fixable(m); });
      var rest = all.filter(function (m) { return fixable(m) && !m.online; });
      var hardRest = rest.filter(function (m) { return m.hard; });
      var busyParts = ['正在自动准备运行环境…（设置 → 外部依赖安装可查看进度或暂停）'];
      if (rest.length) {
        busyParts.push('另外缺少 ' + names(rest) +
          (hardRest.length ? ' —— 工具无法正常运行' : ' —— 相关功能不可用'));
      }
      if (bundledBusy.length) {
        busyParts.push(names(bundledBusy) + ' 随安装包自带却缺失：安装包不完整，请重新安装前端控制台');
      }
      return { text: busyParts.join('　'), showInstall: rest.length > 0 };
    }
    var bundled = all.filter(function (m) { return !fixable(m); });
    var etc = all.filter(function (m) { return m.group !== 'doc' && fixable(m); });
    var doc = all.filter(function (m) { return m.group === 'doc' && fixable(m); });
    var hard = all.filter(function (m) { return m.hard; });
    var parts = [];
    if (etc.length) {
      parts.push('缺少 ' + names(etc) +
        (hard.length ? ' —— 工具无法正常运行' : ' —— 相关功能不可用'));
    }
    if (doc.length) {
      parts.push('缺少文档工具：' + names(doc) +
        ' —— 只影响 AI 的文档技能，其它功能照常');
    }
    if (bundled.length) {
      parts.push(names(bundled) + ' 随安装包自带却缺失：安装包不完整，请重新安装前端控制台');
    }
    return { text: parts.join('　'), showInstall: !!(etc.length || doc.length) };
  }
  // </res-bar-rules>

  // ---- 常驻红条 ----

  function resPaint() {
    var bar = document.getElementById(_resBarId);
    var miss = _resMissing();
    if (!miss.length) {
      if (bar) bar.remove();
      // 对抗审 P2：红条撤了要把让出的顶部空间还回去（36px 白缝）
      document.body.style.paddingTop = '';
      return;
    }
    // D09、D10：文档工具（group === 'doc'）单独成句——它们只服务 AI 的文档
    // 技能，是可以不装的（LibreOffice 装后 1.6GB），和别的缺失项分开说
    var model = _resBarModel(miss, _resAutoBusy);
    var text = model.text;
    if (!bar) {
      bar = document.createElement('div');
      bar.id = _resBarId;
      bar.style.cssText = 'position:fixed;left:0;right:0;top:0;z-index:9990;' +
        'display:flex;align-items:center;gap:12px;padding:7px 14px;' +
        'background:#8a1f1f;color:#fff;font-size:12.5px;' +
        'box-shadow:0 2px 8px rgba(0,0,0,.35);';
      document.body.appendChild(bar);
      // 让出顶部空间（主容器下移，避免挡住标题栏）
      document.body.style.paddingTop = '36px';
    }
    // 只剩「正在自动准备」时不带任何按钮：去安装只会看到一个已经在跑的任务，忽略也
    // 没意义
    var quiet = _resAutoBusy && !model.showInstall;
    bar.innerHTML =
      '<span style="flex:1">' + _resEsc(text) + '</span>' +
      (model.showInstall ?
        '<button class="btn sm" data-res-install style="background:#fff;' +
        'color:#8a1f1f;border:none;padding:3px 12px;border-radius:4px;' +
        'cursor:pointer;font-size:12px;">去安装</button>' : '') +
      (quiet ? '' :
        '<button class="btn sm" data-res-ignore style="background:transparent;' +
          'color:#fdd;border:1px solid #fdd;padding:3px 10px;border-radius:4px;' +
          'cursor:pointer;font-size:12px;">忽略</button>');
    // D10（用户原话：「这个红条可以复用的，引导用户使用离线包或者在线安装，
    // 引导用户进入外部依赖安装界面~」）：按钮打开设置页的外部依赖安装分区，
    // 那里离线包和在线安装都有。原来的弹窗里只有离线包安装。
    // 设置页打不开才退回弹窗。
    // 全盘模块化阶段 3（M3）：经指令总线发 open_settings（settings.js 登记
    // 处理者）——原来直接调 window.openSettingsPanel，资源面板因此依赖设置页，
    // 而设置页又调本文件的安装控制器。「有人登记才发」与原来的 typeof 守卫同义
    var goBtn = bar.querySelector('[data-res-install]');
    if (goBtn) {
      goBtn.onclick = function () {
        if (hasUiAction('open_settings')) {
          dispatchUi({ action: 'open_settings', section: 'resources' });
        } else {
          resOpenPanel();
        }
      };
    }
    var ignBtn = bar.querySelector('[data-res-ignore]');
    if (ignBtn) ignBtn.onclick = function () {
      // 自动准备进行时红条上剩下的只有装不了的项（见 _resBarModel），照常忽略
      var kinds = miss.map(function (m) { return m.kind; });
      if (!kinds.length) return;
      _resFetch('/api/resources/ignore', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kinds: kinds })
      }).then(function () {
        if (_resState) _resState.ignored = (_resState.ignored || []).concat(kinds);
        resPaint();
      });
    };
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

  function resOpenPanel() {
    var id = 'resPanel';
    var old = document.getElementById(id);
    if (old) old.remove();
    var m = document.createElement('div');
    m.id = id;
    m.className = 'modal show';
    m.innerHTML =
      '<div class="box" style="width:620px;">' +
      '<div class="head"><strong>运行环境资源</strong>' +
      '<div class="head-actions"><button class="btn ghost icon-btn" ' +
      'data-res-close>✕</button></div></div>' +
      '<div data-res-body style="padding:16px 20px;display:flex;flex-direction:column;gap:12px;">' +
      '<div data-res-list style="font-size:12px;line-height:1.9;">检测中…</div>' +
      '<div data-res-log class="cs-log" style="display:none;max-height:160px;' +
      'overflow:auto;font-size:11px;"></div>' +
      '<div data-res-err style="color:var(--neon-red);font-size:11px;' +
      'display:none;"></div>' +
      '</div>' +
      '<div class="actions" style="padding:0 20px 16px;display:flex;' +
      'justify-content:flex-end;gap:8px;flex-wrap:wrap;">' +
      '<button class="btn ghost" data-res-refresh>⟳ 重新检测</button>' +
      '<button class="btn ghost" data-res-path>手动输入路径…</button>' +
      '<button class="btn primary" data-res-go><span>' + ICO16.folderOpen + '</span> 选择资源包安装</button>' +
      '</div></div>';
    document.body.appendChild(m);
    var close = function () { m.remove(); };
    m.querySelector('[data-res-close]').onclick = close;
    // 用户实锤：安装中点空白（背景）弹窗消失，重开后进度/log 全丢。
    // ①装中禁背景关闭（✕ 仍可关——但重开有恢复式显示兜底）
    m.addEventListener('click', function (e) {
      if (e.target !== m) return;
      if (m.dataset.installing === '1') return;   // 装中背景不关
      close();
    });
    // ②重开恢复式显示：后台任务还在跑时，从 poll 拉全量 log + 当前进度，
    //   重建"装中"态并接续轮询（旧回调写的旧 DOM 已移除，此处新开一路）
    _resFetch('/api/resources/poll').then(function (s) {
      if (!document.getElementById(id) || !s || !s.running) return;
      var logEl = m.querySelector('[data-res-log]');
      var errEl = m.querySelector('[data-res-err]');
      var go = m.querySelector('[data-res-go]');
      var manual = m.querySelector('[data-res-path]');
      if (!logEl || !go) return;
      m.dataset.installing = '1';
      go.disabled = manual.disabled = true;
      logEl.style.display = '';
      logEl.innerHTML = '';
      (s.log || []).forEach(function (it) {
        var d = document.createElement('div');
        d.textContent = (typeof it === 'string') ? it : (it.msg || '');
        logEl.appendChild(d);
      });
      logEl.scrollTop = logEl.scrollHeight;
      if (errEl) { errEl.style.display = 'none'; }
      // 进度行（装中 banner 式提示，实时更新）
      var progEl = document.createElement('div');
      progEl.style.cssText = 'font-size:11px;color:var(--accent);padding:4px 0;';
      logEl.parentNode.insertBefore(progEl, logEl);
      var paint = function (st) {
        var tot = st.total || 0, cur = st.bytes || 0;
        var pct = tot ? Math.min(100, Math.round(cur * 100 / tot)) : 0;
        progEl.textContent = (st.phase || '正在安装') +
          (tot ? ' · ' + Math.round(cur / 1048576) + ' / ' + Math.round(tot / 1048576) + ' MB (' + pct + '%)' : '') +
          (st.cancelling ? ' · 正在取消…' : '');
      };
      paint(s);
      var seenSeq = 0;
      (s.log || []).forEach(function (it) {
        if (it && typeof it.seq === 'number') seenSeq = Math.max(seenSeq, it.seq);
      });
      var t2 = setInterval(function () {
        _resFetch('/api/resources/poll').then(function (st) {
          if (!document.getElementById(id)) { clearInterval(t2); return; }
          paint(st);
          (st.log || []).forEach(function (it) {
            var sq = (it && typeof it.seq === 'number') ? it.seq : 0;
            if (sq <= seenSeq) return;
            seenSeq = sq;
            var d = document.createElement('div');
            d.textContent = (typeof it === 'string') ? it : (it.msg || '');
            logEl.appendChild(d);
            logEl.scrollTop = logEl.scrollHeight;
          });
          if (st.done || !st.running) {
            clearInterval(t2);
            delete m.dataset.installing;
            if (progEl.parentNode) progEl.remove();
            go.disabled = manual.disabled = false;
            if (st.ok_done) {
              notifyPop(st.note ? ('资源包安装完成 · ' + st.note) : '资源包安装完成', 5000);
            } else if (st.err) {
              if (errEl) { errEl.style.display = ''; errEl.textContent = st.err; }
            }
            resRefresh().then(function (st2) { if (document.getElementById(id)) renderList(m, st2); });
          }
        }).catch(function () { clearInterval(t2); });
      }, 700);
    }).catch(function () {});
    m.querySelector('[data-res-refresh]').onclick = function () {
      renderList(m, null);
      resRefresh().then(function (st) { renderList(m, st); });
    };
    // 对抗审 P3：window.prompt 在 WebView2 下可能被禁用（file-tree.js:36 /
    // tftp.js:220 自家先例明说不能用）——改内联输入框兜底
    var manualPath = function (cb) {
      var prev = m.querySelector('.res-manual');
      if (prev) { prev.remove(); return; }
      var row = document.createElement('div');
      row.className = 'res-manual';
      row.style.cssText = 'display:flex;gap:8px;margin:8px 0;';
      row.innerHTML = '<input autocomplete="off" data-res-inp placeholder="资源包完整路径（*.fcpk）" ' +
        'style="flex:1;padding:6px 8px;border:1px solid #ccc;border-radius:4px">' +
        '<button class="btn sm" data-res-ok>安装</button>';
      m.querySelector('[data-res-body]').appendChild(row);
      var inp = row.querySelector('[data-res-inp]');
      inp.focus();
      row.querySelector('[data-res-ok]').onclick = function () {
        var v = (inp.value || '').trim();
        if (v) { row.remove(); cb(v); }
      };
      inp.onkeydown = function (e) {
        if (e.key === 'Enter') { e.preventDefault(); row.querySelector('[data-res-ok]').click(); }
      };
    };
    m.querySelector('[data-res-path]').onclick = function () {
      manualPath(function (p) { startInstall(m, p); });
    };
    m.querySelector('[data-res-go]').onclick = function () {
      _resPickFile().then(function (p) {
        if (p) { startInstall(m, p); return; }
        manualPath(function (v) { startInstall(m, v); });
      });
    };
    renderList(m, _resState);
    resRefresh().then(function (st) { renderList(m, st); });
  }

  // D09：文档工具（后端条目上的 group === 'doc'）归到一个小标题下，说清
  // 装不装的影响。「缺了影响什么」是后端并进 detail 的（res_boot.probe_all），
  // 每一行照旧显示 detail || fix，这里不用另外渲染
  function _resDocHead() {
    return '<div style="margin-top:8px;font-weight:600;">文档工具</div>' +
      '<div style="color:var(--muted);font-size:11px;">' +
      'AI 的文档技能使用，不装不影响其它功能</div>';
  }

  function renderList(root, st) {
    var el = root.querySelector('[data-res-list]');
    if (!st) { el.textContent = '检测中…'; return; }
    var row = function (it) {
      var icon = it.ok ? '<span style="color:var(--accent)">✓</span>'
        : '<span style="color:var(--neon-red)">✗</span>';
      var extra = it.ok
        ? (it.ver ? ' <span style="color:var(--muted)">' + _resEsc(it.ver) + '</span>' : '')
        : ' <span style="color:var(--muted);font-size:11px;">' +
          _resEsc(it.detail || it.fix || '') + '</span>';
      return '<div>' + icon + ' ' + _resEsc(it.name) +
        (it.hard ? ' <u style="font-style:normal;font-size:10px;' +
          'border:1px solid var(--muted);padding:0 3px;border-radius:3px;' +
          'color:var(--muted)">必需</u>' : '') + extra + '</div>';
    };
    var items = st.items || [];
    var doc = items.filter(function (it) { return it.group === 'doc'; });
    var rows = items.filter(function (it) { return it.group !== 'doc'; })
      .map(row).join('');
    if (doc.length) rows += _resDocHead() + doc.map(row).join('');
    el.innerHTML = rows ||
      '<span style="color:var(--muted)">（无资源清单）</span>';
  }

  // 全应用只该有一个安装任务（后端 _state 单例，第二个 POST 得 409）。
  // 红条面板与设置页共用同一轮询器——opts 里注入各自的 DOM 回调。
  // 回调一律包住：调用方（设置页）在安装中切分区会让它的 DOM 引用失效，
  // 抛出的 TypeError 会中断这一轮 .then，导致 done 结算与 onDone 永不执行、
  // 轮询定时器空转（全审 N2）。这里兜住，保证结算链不被 UI 异常打断。
  function _safe(fn, arg) {
    try { fn(arg); } catch (e) {
      if (window.console) console.warn('res callback:', e);
    }
  }

  // <res-follow>
  // 任务结束时的收尾，对「不是发起者」的地方也要做（2026-11-30）：红条的「正在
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
        // 后台跑，不能说成「没有全部成功」（对抗审 E9）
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
  // 设置页每次重建分区都调它（2026-11-30 用户报：安装中关掉设置页再打开，
  // 进度和日志都没了）：任务在后端后台跑，关页面不会停它；重开时把已有的日志
  // 从头接上，继续跟随到结束。tests/js/res-follow.test.mjs 按标记切出本段测行为。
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
    if (_resPollTimer) { clearInterval(_resPollTimer); _resPollTimer = null; }
    // 后端 log 是累积数组（超 400 条会裁剪头部）——不能用数组下标做游标，
    // 否则裁剪后下标恒失效、尾部日志永不投递（a325R 实锤：面板像卡死）。
    // 改用后端单调递增的 seq 增量投递。整轮判断用哪种游标——只要本轮有带
    // seq 的条目就走 seq；全部无 seq（旧后端/混合状态）才退回下标游标
    // （a332R）。模式一旦确定就锁死：每轮重算的话，后端形态一翻转，另一套
    // 游标还是 0，会把整段日志重放一次（a333R）。
    var seenSeq = 0, seenIdx = 0, resMode = null, stopped = false, myTimer = null;

    function stop() {
      stopped = true;
      clearInterval(myTimer);
      if (_resPollTimer === myTimer) _resPollTimer = null;   // 只清自己的
      if (_resPollStop === stop) _resPollStop = null;
    }
    function poll() {
      return _resFetch('/api/resources/poll').then(function (s) {
        if (stopped) return;            // 已被接管或已结束：这次迟到的回应作废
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
        // 取消用后端显式字段判定——早前 /取消/.test(s.err) 会把任何
        // 含「取消」二字的真实失败误报成「已取消安装」（全审 N3）
        try { _resTaskEnded(s, { ui: hasUi }); } catch (e) { if (window.console) console.warn('res task end:', e); }
        _safe(onDone, { ok: !!s.ok_done, err: s.err || '', result: s.result,
                        cancelled: !!s.cancelled, note: s.note || '',
                        no_net: !!s.no_net });   // 无网跳过的那一轮：后端报 ok 但什么都没装
        if (s.ok_done) resRefresh();
      }).catch(function (e) {
        if (stopped) return;
        // 轮询本身失败（后端重启等）也要收尾，否则定时器永不停
        stop();
        // 自动安装的任务收尾也要走：否则红条的「正在准备」再没人复位——这个轮询器
        // 已经停了，而任务未必真的结束（2026-12-01 评审复现：一次非 JSON 响应就触发）
        try { _resTaskEnded({ ok_done: false, err: '轮询失败', cancelled: false },
                            { ui: hasUi, lost: true }); }
        catch (e) { if (window.console) console.warn('res task end:', e); }
        // 订阅者（设置页的状态卡）只靠这一路拿进度：不告诉它，它的世界就停在最后一帧
        // 「正在下载」——后端装完了也不刷新（对抗评审 2026-12-06）。发一帧合成的
        // 「这一轮断了」：订阅者收到 done 会去重读状态，后端还在跑就重新接上
        var lost = { done: true, lost: true, running: false, auto: false, ok_done: false,
                     err: '轮询失败', cancelled: false, log: [] };
        for (var lf = 0; lf < _resPollFans.length; lf++) _safe(_resPollFans[lf], lost);
        // lost：让跟随的界面也知道「这是连接断了，不是任务失败」
        _safe(onDone, { ok: false, err: '轮询失败：' + e, lost: true });
      });
    }
    myTimer = setInterval(poll, 700);
    _resPollTimer = myTimer;
    _resPollStop = stop;
    return myTimer;
  }
  // </res-follow>

  // 发起安装并跟随它。清理放在启动成功之后（a333R，实测 UI 卡死）：原来无条件
  // 先清轮询器——A 跑到一半时再点一次，后端 409 直接 return，A 的轮询已被清，
  // A 的 onDone 永不执行，设置页的按钮永久灰。
  function _resRun(opts) {
    var o = opts || {};
    return _resFetch('/api/resources/install', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: o.path, kinds: o.kinds || null, force: !!o.force,
        mode: o.mode || 'offline'   // a322 批2：online 走在线安装（无需 path）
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

  function startInstall(root, path) {
    var logEl = root.querySelector('[data-res-log]');
    var errEl = root.querySelector('[data-res-err]');
    var go = root.querySelector('[data-res-go]');
    var manual = root.querySelector('[data-res-path]');
    if (root.id) root.dataset.installing = '1';   // 装中禁背景关闭（恢复式显示配套）
    logEl.style.display = '';
    logEl.innerHTML = '';
    errEl.style.display = 'none';
    go.disabled = manual.disabled = true;
    _resRun({
      path: path,
      onLog: function (msg) {
        var d = document.createElement('div');
        d.textContent = msg;
        logEl.appendChild(d);
        logEl.scrollTop = logEl.scrollHeight;
      },
      onDone: function (r) {
        go.disabled = manual.disabled = false;
        if (r.ok) {
          notifyPop(r.note ? ('资源包安装完成 · ' + r.note) : '资源包安装完成',
                      r.note ? 8000 : 3000);
          resRefresh().then(function (st) { renderList(root, st); });
        } else {
          errEl.style.display = '';
          errEl.textContent = r.err || '安装失败';
        }
      }
    });
  }

  // ---- 启动钩子 ----
  // 首屏后延迟 1.2s 再检测（不抢启动性能；探测会起 3 个子进程，已 60s 缓存）
  function boot() {
    setTimeout(function () {
      resRefresh().then(function (st) {
        if (!st) return;
        // 装完后可能恢复——每 3 分钟复查一次（用户装了系统级 Git 也能消红条）
        setInterval(resRefresh, 180000);
        // 打开工具时的自动准备：装什么由后端定，这里只请它开始并跟随（见 autoStart）
        return autoStart();
      });
    }, 1200);
  }

  // <res-auto>
  // 打开工具时的自动准备（用户令 2026-12-05：所有资源首启自动装，用户不用点任何东西）。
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
    if (!_resPollTimer) _resFollow({});
    return 'running';
  }

  function autoStart() {
    var armed = false, tip = null;   // armed：本次调用设下了「只发起一次」的标记
    // 设了标记之后这一步自己出异常：撤回标记、红条状态和已弹的通知（对抗审 E3——
    // 标记残留 = 本次打开不再装且没有任何通知）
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
          _resAutoBusy = true;
          _resAutoNames = (j.order || []).filter(function (x) { return x.action === 'do'; })
            .map(function (x) { return x.name; });
          resPaint();
          tip = notifyPop('正在自动准备运行环境：' + (_resAutoNames.join('/') || '缺少的组件') +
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

  // follow：只跟随当前那一个安装任务、不发起——设置页重建分区时用它接回进行中
  // 的安装（2026-11-30）
  const ResPanel = { open: resOpenPanel, refresh: resRefresh,
                      install: _resRun, cancel: resCancel, follow: _resFollow,
                      onPoll: _resOnPoll,
                      autoStart: autoStart, prepareAct: _resPrepareAct };

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { ResPanel };
