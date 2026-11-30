// 41-resources.js —— 离线资源状态与安装（v4.1，用户拍板）
//
// 分工（换壳 P4 起）：工具本体已自足（Electron/Chromium + 打包的 Python）；
// 资源包只剩可选集成（Node/Git/claude/codegraph/OnlyOffice/pydeps）。
// 缺任何一项都只影响相关功能，不锁死工具——这里负责在界面顶部挂一条
// 常驻红条 + 一个安装面板。
//
// 「常驻」是刻意的：不用 showBanner（3 秒淡出），用户可以点「忽略」，
// 忽略后写 config，不再打扰，但设置里仍可查看。

// 模块化一期（js-modularization 分支）：已转 ES module——IIFE 壳已剥。
// 对外表面仅 window.ResPanel（settings.js:1143/1236 运行时调用）。
'use strict';

  var _resState = null;      // 最近一次 /api/resources/status
  var _resPollTimer = null;
  var _resBarId = 'resBar';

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
  // 每项的 offline / online 是它的安装通道。两条通道都没有的（文档运行时、qpdf
  // 随安装包自带）单独说，并且不给「去安装」——那个页面装不了它们，按钮把人
  // 引过去只会看到「未知资源」（2026-11-30 自审 D-1、F-17）
  function _resBarModel(miss) {
    var all = miss || [];
    var fixable = function (m) { return !!m.offline || !!m.online; };
    var bundled = all.filter(function (m) { return !fixable(m); });
    var etc = all.filter(function (m) { return m.group !== 'doc' && fixable(m); });
    var doc = all.filter(function (m) { return m.group === 'doc' && fixable(m); });
    var hard = all.filter(function (m) { return m.hard; });
    var names = function (xs) {
      return xs.map(function (m) { return m.name; }).join(' / ');
    };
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
    var model = _resBarModel(miss);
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
    bar.innerHTML =
      '<span style="flex:1">' + _resEsc(text) + '</span>' +
      (model.showInstall ?
        '<button class="btn sm" data-res-install style="background:#fff;' +
        'color:#8a1f1f;border:none;padding:3px 12px;border-radius:4px;' +
        'cursor:pointer;font-size:12px;">去安装</button>' : '') +
      '<button class="btn sm" data-res-ignore style="background:transparent;' +
      'color:#fdd;border:1px solid #fdd;padding:3px 10px;border-radius:4px;' +
      'cursor:pointer;font-size:12px;">忽略</button>';
    // D10（用户原话：「这个红条可以复用的，引导用户使用离线包或者在线安装，
    // 引导用户进入外部依赖安装界面~」）：按钮打开设置页的外部依赖安装分区，
    // 那里离线包和在线安装都有。原来的弹窗里只有离线包安装。
    // 设置页打不开才退回弹窗。
    var goBtn = bar.querySelector('[data-res-install]');
    if (goBtn) {
      goBtn.onclick = function () {
        if (typeof window.openSettingsPanel === 'function') {
          window.openSettingsPanel('resources');
        } else {
          resOpenPanel();
        }
      };
    }
    bar.querySelector('[data-res-ignore]').onclick = function () {
      var kinds = miss.map(function (m) { return m.kind; });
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

  function _resRun(opts) {
    var o = opts || {};
    var onLog = o.onLog || function () {};
    var onTick = o.onTick || function () {};
    var onDone = o.onDone || function () {};
    return _resFetch('/api/resources/install', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: o.path, kinds: o.kinds || null, force: !!o.force,
        mode: o.mode || 'offline'   // a322 批2：online 走在线安装（无需 path）
      })
    }).then(function (j) {
      // a333R（第4轮 P1-2，实测 UI 卡死）：清理必须放在启动成功之后。
      // 原来无条件先 clear——`_resPollTimer` 是模块级单例，设置页与红条面板
      // 共用。A 任务跑到一半时点红条再装 → 后端 409 → 这里直接 return，
      // A 的 timer 已被清 → A 的 onDone 永不执行 → 设置页 #rsGo 的 busy 标记
      // 恒为 1，两个安装按钮永久灰。后端任务照跑，只是 UI 卡死。
      if (!j.ok) { _safe(onDone, { ok: false, err: j.err || '启动失败' }); return j; }
      if (_resPollTimer) { clearInterval(_resPollTimer); _resPollTimer = null; }
      // 后端 log 是累积数组（超 400 条会裁剪头部）——不能用数组下标做游标，
      // 否则裁剪后下标恒失效、尾部日志永不投递（a325R 实锤：面板像卡死）。
      // 改用后端单调递增的 seq 增量投递。
      // a332R（第3轮对抗审 P2-2）：整轮判断用哪种游标——只要本轮有带 seq 的
      // 条目就走 seq；全部无 seq（旧后端/混合状态）才退回下标游标。原实现
      // 对无 seq 条目既不跳过也不推进，同一行会每 700ms 重放一次。
      var seenSeq = 0, seenIdx = 0, resMode = null;   // a333R：模式锁定
      // a328（第5轮 P2-3，实测窄窗口）：所有清理只清**自己的** timer。
      // 原来回调内 clearInterval(_resPollTimer) 读的是全局当前值——A 的飞行中
      // poll 晚于 B 的启动返回时，会把 B 刚建的 timer 掐掉，B 的 onDone 永不
      // 执行，设置页 busy 永久卡住。
      var myTimer = setInterval(function () {
        _resFetch('/api/resources/poll').then(function (s) {
          _safe(onTick, s);
          var lg = s.log || [];
          // a333R（第4轮 P3-2）：模式一旦确定就锁死，不再每轮重算。原来每轮
          // 重新判断，若后端形态翻转（有 seq → 无 seq），另一套游标还是 0，
          // 会把整段日志重放一次。实测三轮 seq→无→无 投递 ["a","b","a","b","c"]。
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
          clearInterval(myTimer);
          if (_resPollTimer === myTimer) _resPollTimer = null;
          // 装中标记清除（背景关闭禁令解除——配套恢复式显示）
          var _panel = document.getElementById('resPanel');
          if (_panel && _panel.dataset.installing) delete _panel.dataset.installing;
          // 取消用后端显式字段判定——早前 /取消/.test(s.err) 会把任何
          // 含「取消」二字的真实失败误报成「已取消安装」（全审 N3）
          _safe(onDone, { ok: !!s.ok_done, err: s.err || '', result: s.result,
                          cancelled: !!s.cancelled, note: s.note || '' });
          if (s.ok_done) resRefresh();
        }).catch(function (e) {
          // 轮询本身失败（后端重启等）也要收尾，否则定时器永不停
          clearInterval(myTimer);
          if (_resPollTimer === myTimer) _resPollTimer = null;
          _safe(onDone, { ok: false, err: '轮询失败：' + e });
        });
      }, 700);
      _resPollTimer = myTimer;
      return j;
    }).catch(function (e) {
      _safe(onDone, { ok: false, err: String(e) });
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
        autoInstall(st);
      });
    }, 1200);
  }

  // a595（用户定调「打开即用」）：打开工具时缺什么、有网能装的，自动在线
  // 装上——不再只挂红条等用户手点。范围=核心四项（node/git/claude/pydeps，
  // 即「必备清单」里界面起来后还能缺的项）；codegraph（265MB 平台包）、
  // onlyoffice/bili（无稳定直链）仍走设置页手动或离线包，避免首次打开
  // 静默拉走几百 MB。用户点过「忽略」的不再自动装；本会话只发起一次。
  var AUTO_KINDS = ['node', 'git', 'claude', 'pydeps'];
  function autoInstall(st) {
    try {
      if (sessionStorage.getItem('fc_auto_res_install')) return;
      var ignored = st.ignored || [];
      var miss = (st.items || []).filter(function (it) {
        return !it.ok && it.state !== 'unknown' &&
          AUTO_KINDS.indexOf(it.kind) >= 0 && ignored.indexOf(it.kind) < 0;
      });
      if (!miss.length) return;
      // 已有任务在跑（用户手点的）不抢；net_check 探各官方源连通性
      _resFetch('/api/resources/poll').then(function (s) {
        if (s && s.running) return;
        return _resFetch('/api/resources/net_check').then(function (j) {
          if (!j || !j.ok) return;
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
          if (!kinds.length) return;
          sessionStorage.setItem('fc_auto_res_install', '1');
          if (typeof notifyPop === 'function')
            notifyPop('检测到缺少 ' + kinds.join('/') +
              '，已开始自动在线安装…（设置 → 外部依赖安装可查看进度）', 6000);
          _resRun({
            mode: 'online', kinds: kinds,
            onDone: function (r) {
              resRefresh();
              if (typeof notifyPop === 'function')
                notifyPop(r.ok
                  ? ('缺失组件自动安装完成：' + kinds.join('/'))
                  : ('自动安装未完全成功：' + String(r.err || '').slice(0, 100)),
                  r.ok ? 5000 : 8000);
            }
          });
        });
      }).catch(function () {});
    } catch (_) { /* 自动装是增强路径，任何异常都不能影响工具本身 */ }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.ResPanel = { open: resOpenPanel, refresh: resRefresh,
                      install: _resRun, cancel: resCancel };
