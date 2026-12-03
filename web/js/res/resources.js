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
  // 文档工具自动准备进行中（D29）：红条据此改口，不再把它们说成「缺少」
  var _resDocBusy = false;
  // 缺失组件（四项）自动安装进行中时，这次装的是哪几项：任务结束时据此通知。
  // 与 _resDocBusy 一样由 _resTaskEnded 复位——设置页重开会接管轮询，发起时的
  // onDone 不会再触发（2026-12-01 评审：原先四项的通知只挂在 onDone 上，被接管就没了）
  var _resAutoCore = null;

  function _resEsc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function _resFetch(url, opt) {
    // 同 settings.js 性能模式防线：接口被旧版后端（404/405 回 Werkzeug
    // HTML）或内网代理/安全软件（200+HTML 错误页）劫走时，裸 r.json() 抛
    // 天书 SyntaxError——先验 content-type，换可定位的人话
    return fetch(url, opt).then(function (r) {
      var ct = (r.headers.get('content-type') || '');
      if (ct.indexOf('json') >= 0) return r.json();
      return r.text().then(function (t) {
        throw new Error('HTTP ' + r.status + (r.ok
          ? '，返回的是网页而非接口数据（内网代理/安全软件拦截？）'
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
  // busy：文档工具的自动准备正在进行（2026-11-30 用户令 D29），见 autoInstallDoc
  function _resBarModel(miss, busy) {
    var all = miss || [];
    var names = function (xs) {
      return xs.map(function (m) { return m.name; }).join(' / ');
    };
    if (busy) {
      // 文档工具不是「缺少」，是正在装的路上。「去安装」不给——点过去只会看到
      // 一个已经在跑的任务，要取消去设置页。别的缺失项（如果有）照常说
      var rest = all.filter(function (m) { return m.group !== 'doc'; });
      var fix = rest.filter(function (m) { return !!m.offline || !!m.online; });
      var hardRest = rest.filter(function (m) { return m.hard; });
      var busyParts = ['正在自动准备文档工具…（只影响 AI 的文档技能；'
                       + '设置 → 外部依赖安装可查看进度或取消）'];
      if (rest.length) {
        busyParts.push('另外缺少 ' + names(rest) +
          (hardRest.length ? ' —— 工具无法正常运行' : ' —— 相关功能不可用'));
      }
      return { text: busyParts.join('　'), showInstall: fix.length > 0 };
    }
    var fixable = function (m) { return !!m.offline || !!m.online; };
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
    var model = _resBarModel(miss, _resDocBusy);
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
    // 只剩「正在自动准备的文档工具」时不带任何按钮：去安装只会看到一个已经在跑的
    // 任务，忽略也没意义（D29）
    var quiet = _resDocBusy && !model.showInstall;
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
      // 自动准备文档工具期间，「忽略」只忽略别的缺失项——正在装的那几个不记
      var kinds = miss.filter(function (m) {
        return !(_resDocBusy && m.group === 'doc');
      }).map(function (m) { return m.kind; });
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
              if (typeof notifyPop === 'function')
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
    var doc = _resDocBusy, core = _resAutoCore;
    _resDocBusy = false;
    _resAutoCore = null;
    if (!s.ok_done) resPaint();       // 没装成：红条照旧说「缺少」；装成了 resRefresh 会重画
    if (!o.ui && typeof notifyPop === 'function') {
      if (o.lost) {
        // 轮询失败 ≠ 任务失败（后端重启、一次非 JSON 响应都会走到这）：任务多半还在
        // 后台跑，不能说成「没有全部成功」（对抗审 E9）
        notifyPop((doc ? '与文档工具自动准备的连接中断了' : '与缺失组件自动安装的连接中断了') +
                  '，它可能仍在后台进行——到「设置 → 外部依赖安装」查看', 8000);
      } else if (doc) {
        notifyPop(s.ok_done ? '文档工具已自动准备好'
                : (s.cancelled ? '已取消自动准备文档工具（下次打开工具会再试）'
                               : ('文档工具自动准备没有全部成功：' + String(s.err || '').slice(0, 100))),
                  s.ok_done ? 5000 : 8000);
      } else if (core) {
        notifyPop(s.ok_done ? ('缺失组件自动安装完成：' + core.join('/'))
                : (s.cancelled ? '已取消缺失组件的自动安装'
                               : ('自动安装未完全成功：' + String(s.err || '').slice(0, 100))),
                  s.ok_done ? 5000 : 8000);
      }
    }
    // 任务结束后接着看还缺不缺：两个自动安装串行（见 _resAutoChain）。状态读不到
    // （接口失败）时红条补画一次——否则它停在「正在自动准备」，直到三分钟后的定时器
    var repaint = function () { try { resPaint(); } catch (e) { /* 画红条失败不影响收尾 */ } };
    resRefresh().then(function (st) { if (!st) repaint(); return _resAutoChain(st); })
                .catch(repaint);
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
                        cancelled: !!s.cancelled, note: s.note || '' });
        if (s.ok_done) resRefresh();
      }).catch(function (e) {
        if (stopped) return;
        // 轮询本身失败（后端重启等）也要收尾，否则定时器永不停
        stop();
        // 自动安装的任务收尾也要走：否则红条的「正在准备」再没人复位——这个轮询器
        // 已经停了，而任务未必真的结束（2026-12-01 评审复现：一次非 JSON 响应就触发）
        try { _resTaskEnded({ ok_done: false, err: '轮询失败', cancelled: false },
                            { ui: hasUi, lost: true }); }
        catch (e2) { if (window.console) console.warn('res task end:', e2); }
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
          if (typeof notifyPop === 'function')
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
        // 打开工具时的自动安装：两个串行（见 _resAutoChain）
        return _resAutoChain(st);
      });
    }, 1200);
  }

  // <res-auto>
  // 两个自动安装（缺失组件四项、文档工具五项）。返回值都是 promise：'started'（已
  // 发起）/'running'（已有任务在跑，或发起被拒）/'none'（没有要装的、或预检没过）。
  // 两者串行——后端只有一个任务槽；发起被拒时各自撤回标记与红条状态。按标记切出
  // 这一段、放进 vm 直接测行为的是 tests/js/res-follow.test.mjs。
  var _resNone = function () { return Promise.resolve('none'); };

  // 已有任务在跑（用户手点的，或别的入口发起的）：不抢，但这个页面要是没有别的跟随器
  // 就接上一个——否则刷新页面之后任务结束了没人收尾，红条和「接着装缺的」都断了
  // （既有缺口，2026-12-01 对抗审）。设置页随后接管时会把它停掉，不会出现两个轮询器
  function _resAdoptRunning() {
    if (!_resPollTimer) _resFollow({});
    return 'running';
  }

  // 串行：四项优先，四项没有可装的（或本次已经发起过）才轮到文档工具。后端只有
  // 一个任务槽，原先两者各查各的「有没有任务在跑」、各发各的，后到的那个必被
  // 409 拒绝——被拒的若是文档工具，红条一直停在「正在准备」且没人复位；被拒的
  // 若是四项，弹一条「自动安装未完全成功」的误导通知，四项要等下次打开才装
  // （2026-12-01 评审复现；四项和文档工具都缺的机器首次打开就是这样）。
  // 启动钩子与每次任务结束（_resTaskEnded）都走这一个函数。
  function _resAutoChain(st) {
    if (!st) return _resNone();
    return autoInstall(st).then(function (r) {
      if (r === 'none') return autoInstallDoc(st);
      return r;
    });
  }

  // a595（用户定调「打开即用」）：打开工具时缺什么、有网能装的，自动在线
  // 装上——不再只挂红条等用户手点。范围=核心四项（node/git/claude/pydeps，
  // 即「必备清单」里界面起来后还能缺的项）；codegraph（265MB 平台包）、
  // onlyoffice/bili（无稳定直链）仍走设置页手动或离线包，避免首次打开
  // 静默拉走几百 MB。用户点过「忽略」的不再自动装；本会话只发起一次。
  // 返回 'started'（已发起）/'running'（已有任务在跑，或发起被拒）/'none'
  // （没有要装的、或预检没过）——调用方据 'none' 决定要不要接着发起文档工具。
  var AUTO_KINDS = ['node', 'git', 'claude', 'pydeps'];
  function autoInstall(st) {
    var armed = false, tip = null;   // armed：本次调用设下了「只发起一次」的标记
    // 设了标记之后没发起成功（被拒，或这一步自己出异常）：撤回标记、状态和已弹的通知。
    // 原先只有被拒分支撤回，而外层 catch 把出异常也吞成 'none'——标记残留，本次打开
    // 四项不再装且没有任何通知；残留的 _resAutoCore 还会把之后手动任务的结束通知成
    // 「自动安装未完全成功」（对抗审 E3）
    var undo = function () {
      try { sessionStorage.removeItem('fc_auto_res_install'); } catch (e) { /* 存储不可用：没标记可撤 */ }
      _resAutoCore = null;
      armed = false;
      if (tip && typeof _notifyDismiss === 'function') {
        try { _notifyDismiss(tip); } catch (e2) { /* 已经关了 */ }
      }
      tip = null;
    };
    try {
      if (sessionStorage.getItem('fc_auto_res_install')) return _resNone();
      var ignored = st.ignored || [];
      var miss = (st.items || []).filter(function (it) {
        return !it.ok && it.state !== 'unknown' &&
          AUTO_KINDS.indexOf(it.kind) >= 0 && ignored.indexOf(it.kind) < 0;
      });
      if (!miss.length) return _resNone();
      // 已有任务在跑（用户手点的）不抢；net_check 探各官方源连通性
      return _resFetch('/api/resources/poll').then(function (s) {
        if (s && s.running) return _resAdoptRunning();
        return _resFetch('/api/resources/net_check').then(function (j) {
          if (!j || !j.ok) return 'none';
          var net = j.net || {};
          // a595 二批：net_check 已镜像感知，npm/pip 独立键（旧后端回退 node）
          function face(key) {
            var v = net[key] || net.node;
            return !!(v && v.ok);
          }
          var kinds = [];
          miss.forEach(function (it) {
            if (it.kind === 'node') { if (face('node')) kinds.push(it.kind); return; }
            if (it.kind === 'git') { if (face('git')) kinds.push(it.kind); return; }
            if (it.kind === 'pydeps') {
              // a595R（审计 #2）：pip 键存在但 false = pip 面真断，如实跳过；
              // 仅旧后端无 pip 键时才退回 node 面
              var pipOk = (net.pip !== undefined)
                ? !!(net.pip && net.pip.ok) : face('node');
              if (pipOk) kinds.push(it.kind);
              return;
            }
            // claude（npm 包，走 npm registry 面）
            if (face('npm')) kinds.push(it.kind);
          });
          if (!kinds.length) return 'none';
          sessionStorage.setItem('fc_auto_res_install', '1');
          armed = true;
          _resAutoCore = kinds;
          if (typeof notifyPop === 'function')
            tip = notifyPop('检测到缺少 ' + kinds.join('/') +
              '，已开始自动在线安装…（设置 → 外部依赖安装可查看进度）', 6000);
          // 结束时的通知在 _resTaskEnded（跟随任务的轮询结束时都会走）：这里不传
          // onDone——设置页重开会接管轮询，传了也不会触发
          return _resRun({ mode: 'online', kinds: kinds }).then(function (j) {
            if (j && j.ok) return 'started';
            // 发起被拒（多半是别的安装正占着任务槽）：撤回，这次不算数——已有任务
            // 结束时 _resTaskEnded 会再调一次。原先标记已设、没有轮询器，「只发起
            // 一次」的名额白白用掉，四项要等下次打开才装
            undo();
            return 'running';
          });
        });
      }).catch(function () { if (armed) undo(); return 'none'; });
    // 同步 catch 到这里时标记一定还没设（armed 只在异步回调里才置真），不需要撤回
    } catch (_) { return _resNone(); /* 自动装是增强路径，任何异常都不能影响工具本身 */ }
  }

  // ---- 文档工具的自动准备（2026-11-30 用户令 D29）----
  // 调试机是一切资源的源头：安装包里的文档运行时、离线资源包里的三项都从这台机器
  // 出，所以源码形态下打开工具就自动把文档工具五项备齐，不需要任何人跑脚本。
  // 安装包形态不触发（后端 status 的 doc_auto 为假）——那边的终端用户只该走设置页
  // 或离线包。首次量比较大（文档运行时约 100MB；三项下载约 0.4GB、解出来约 2GB），
  // 所以发起前先弹通知说清楚；准备期间红条改口，不再说「缺少」。
  var DOC_AUTO_KINDS = ['docenv', 'qpdf', 'pandoc', 'poppler', 'libreoffice'];
  // 返回值同 autoInstall：'started' / 'running' / 'none'
  function autoInstallDoc(st) {
    var armed = false, tip = null;   // 同 autoInstall：设了标记之后没发起成功就撤回
    var undo = function () {
      try { sessionStorage.removeItem('fc_auto_res_doc'); } catch (e) { /* 存储不可用 */ }
      _resDocBusy = false;
      armed = false;
      if (tip && typeof _notifyDismiss === 'function') {
        try { _notifyDismiss(tip); } catch (e2) { /* 已经关了 */ }
      }
      tip = null;
      try { resPaint(); } catch (e3) { /* 画红条失败不影响撤回 */ }
    };
    try {
      if (!st || !st.doc_auto) return _resNone();                 // 安装包形态
      if (sessionStorage.getItem('fc_auto_res_doc')) return _resNone();  // 本次打开只发起一次
      var ignored = st.ignored || [];
      var miss = (st.items || []).filter(function (it) {
        return !it.ok && it.state !== 'unknown' &&
          DOC_AUTO_KINDS.indexOf(it.kind) >= 0 && ignored.indexOf(it.kind) < 0;
      });
      if (!miss.length) return _resNone();
      return _resFetch('/api/resources/poll').then(function (s) {
        if (s && s.running) return _resAdoptRunning();              // 已有任务在跑：不抢
        return _resFetch('/api/resources/net_check').then(function (j) {
          // pending（首轮探测没跑完）就先不发起：下次打开再试，与四项同一处理
          if (!j || !j.ok || j.pending) return 'none';
          var net = j.net || {};
          var ok = function (key) { var v = net[key]; return !!(v && v.ok); };
          var kinds = [];
          miss.forEach(function (it) {
            var k = it.kind;
            if (k === 'docenv' || k === 'qpdf') {
              // 制作的硬依赖是 pip 与 npm 两个源（走镜像，稳定可达）；两个直连下载
              // 交给脚本自己换源重试。预检不通多半是境外直连时通时断，别因此不发起
              // （2026-11-30 实锤：门槛设成四个源全通，GitHub 一超时它就永远不发起）
              if (ok('pip') && ok('npm')) kinds.push(k);
              return;
            }
            // 三项：预检测的是「首选源 + 官方兜底」任一可达
            if (ok(k)) kinds.push(k);
          });
          if (!kinds.length) return 'none';
          // 发起前再查一次标记：两个调用方（启动钩子、上一个任务的收尾）前后脚
          // 走到这里时，进门那次检查都还没设标记——不复查会发两次，第二个 409
          if (sessionStorage.getItem('fc_auto_res_doc')) return 'none';
          sessionStorage.setItem('fc_auto_res_doc', '1');
          armed = true;
          _resDocBusy = true;
          resPaint();
          if (typeof notifyPop === 'function')
            tip = notifyPop('正在自动准备文档工具：' + kinds.join('/') +
              '（首次下载量较大，LibreOffice 占大头）…（设置 → 外部依赖安装可查看进度或取消）', 8000);
          // 结束时的收尾在 _resTaskEnded（跟随任务的轮询结束时都会走）：这里不传
          // onDone——设置页重开会接管轮询，传了也不会触发
          return _resRun({ mode: 'online', kinds: kinds }).then(function (j) {
            if (j && j.ok) return 'started';
            // 发起被拒（多半是别的安装正占着任务槽）：撤回。原先这里什么都不做——
            // 红条一直停在「正在自动准备」且没有轮询器会复位它，标记也已设下、
            // 本次打开不再重试（2026-12-01 评审复现）
            undo();
            return 'running';
          });
        });
      }).catch(function () { if (armed) undo(); return 'none'; });
    // 同上：同步 catch 到这里时标记一定还没设
    } catch (_) { return _resNone(); /* 同上：增强路径，任何异常都不能影响工具本身 */ }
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
                      install: _resRun, cancel: resCancel, follow: _resFollow };

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { ResPanel };
