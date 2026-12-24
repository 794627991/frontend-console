// 设置页「外部依赖安装」分区控制器：资源包预检、依赖清单、在线源连通性、镜像源、
// 安装/取消、安装任务跟随（<res-follow> 代际凭据段，单测切出真跑）、首启自动准备状态卡挂载。
// 渲染层在 settings-res.jsx（静态骨架）；动态清单 / 日志 / 进度写入对应容器。
import { guard } from '../core/guard.js';
import { showBanner, esc } from '../core/util.js';
import { _ddConfirm } from '../core/dialog.js';
import { ResPanel } from '../res/resources.js';
import { mountAutoPrepare } from '../res/auto-prepare.js';
import { timeout } from '../core/timers.js';
import { _ddFmtSize, RES_PICK_RULES, pkgInfoText, netOk as _netOkOf } from './settings-pure.js';

// 外部依赖分区的界面代际凭据：设置页每显示一次这个分区，界面就整体重建一次——重建只作废，
// 属于某一代界面的回调用 stamp() 取这一代的凭据，同一代里交出去的几套都有效
const _rsReq = guard();
// 一个安装任务的界面回调。doInstall 发起时用，_rsAttachTask 接回进行中的任务时也用
// ——同一套，所以重开后看到的进度、日志、结束提示与不关页面时一模一样。
// ctx 是这一套界面的入口：$q 现查、syncGo 同步按钮、loadStatus 重新检测
function _rsInstallUi(online, ctx) {
  // 我属于这一代界面：分区每重建一次就换一代，旧代的回调从此静默
  const mine = _rsReq.stamp();
  const alive = () => _rsReq.live(mine) && !!ctx.$q('#rsGo');
  _rsFollowing = true;          // 这套回调只会交给一次跟随：交出去时它就是在场的那一个
  // DOM 更新一律「现查 + 判空」：安装中切到别的设置分区时 #stPane 被整体替换
  return {
    onLog: function (msg) {
      if (!alive()) return;
      const logEl = ctx.$q('#rsLog');
      if (!logEl) return;
      const d = document.createElement('div');
      d.textContent = msg;
      logEl.appendChild(d);
      logEl.scrollTop = logEl.scrollHeight;
    },
    onTick: function (s) {
      if (!alive()) return;
      const bar = ctx.$q('#rsProgBar'), txt = ctx.$q('#rsProgTxt'), wrap = ctx.$q('#rsProgWrap');
      // 不确定进度（跑外部安装器/复制上万小文件）——百分比无意义，用流动条纹 + 文案
      if (s.indeterminate) {
        if (wrap) wrap.classList.add('indeterminate');
        if (bar) bar.style.width = '100%';
        if (txt) txt.textContent = (s.phase || '正在安装') +
          (s.cancelling ? ' · 正在取消…' : '');
        return;
      }
      if (wrap) wrap.classList.remove('indeterminate');
      const tot = s.total || 0, cur = s.bytes || 0;
      const pct = tot ? Math.min(100, Math.round(cur * 100 / tot)) : 0;
      if (bar) bar.style.width = pct + '%';
      // 在线模式 done/total 是 kind 计数——按「x / n 项」展示，离线模式才是字节数
      const sizeTxt = online
        ? (cur + ' / ' + tot + ' 项')
        : (_ddFmtSize(cur) + ' / ' + _ddFmtSize(tot));
      if (txt) txt.textContent = (s.phase || '') +
        (tot ? ' · ' + sizeTxt + ' (' + pct + '%)' : '') +
        (s.cancelling ? ' · 正在取消…' : '');
    },
    onDone: function (r) {
      // 先弹横幅，再管界面。这个回调只在「没人接管」时才会触发——轮询器一被接管就 stop。
      // lost：与任务的连接断了（后端重启、一次非 JSON 响应），不是任务失败
      _rsFollowing = false;
      const lost = !!r.lost;
      const lostMsg = '与安装任务的连接中断了，任务可能仍在后台进行（稍后重开设置页可接回进度）';
      // 无网跳过的那一轮（自动准备）：后端报 ok 但什么都没装——不说「完成」，只说原因
      const doneMsg = () => (r.no_net ? (r.note || '网络不通，这次没有下载')
                                      : (r.note ? ('资源安装完成 · ' + r.note) : '资源安装完成'));
      if (!alive()) {
        if (r.ok)
          showBanner(doneMsg(), r.note ? 9000 : 4500);
        else if (lost)
          showBanner(lostMsg, 8000, true);
        else
          showBanner(r.cancelled ? '已取消安装' : ('安装失败：' + (r.err || '')),
                     r.cancelled ? 4000 : 6000, !r.cancelled);
        return;
      }
      ctx.$q('#rsGo').dataset.busy = '';
      const cancelBtn = ctx.$q('#rsCancel');
      if (cancelBtn) cancelBtn.style.display = 'none';
      ctx.syncGo();
      const prog = ctx.$q('#rsProg'), errEl = ctx.$q('#rsErr');
      if (prog) prog.style.display = 'none';
      if (!r.ok && errEl) {
        errEl.style.display = '';
        errEl.textContent = lost ? lostMsg : (r.err || '安装失败');
      }
      if (r.ok) {
        // 软项缺失不判失败，但必须如实告知
        showBanner(doneMsg(), r.note ? 9000 : 4500);
      } else if (lost) {
        showBanner(lostMsg, 8000, true);
      } else if (r.cancelled) {
        showBanner('已取消安装', 4000);
      }
      ctx.loadStatus(false);
    }
  };
}

// 分区每次重建都来接一次「当前那一个」安装任务（关一次页面不能查不到「刚才为什么失败」）。
// 还在跑就把进度条和已有的日志从头接上，继续跟随到结束；刚跑完的那一次把结果和日志摆出来。
async function _rsAttachTask(ctx) {
  if (!ResPanel.follow) return;
  const mine = _rsReq.stamp();
  let s;
  try { s = await (await fetch('/api/resources/poll')).json(); } catch (_) { return; }
  // 没跑过任务；或者等接口的这会儿分区又重建了——那一代自己会再接
  if (!s || !s.ts || !_rsReq.live(mine) || !ctx.$q('#rsLog')) return;
  const logEl = ctx.$q('#rsLog'), errEl = ctx.$q('#rsErr'), prog = ctx.$q('#rsProg');
  logEl.style.display = ''; logEl.innerHTML = '';
  errEl.style.display = 'none';
  const mode = s.mode === 'online' ? 'online' : 'offline';
  if (s.running) {
    prog.style.display = '';
    ctx.$q('#rsProgWrap').classList.add('indeterminate');
    ctx.$q('#rsProgBar').style.width = '100%';
    ctx.$q('#rsProgTxt').textContent = '安装进行中，已接上进度…';
    ctx.$q('#rsGo').dataset.busy = '1'; ctx.syncGo();
    const cancelBtn = ctx.$q('#rsCancel');
    if (cancelBtn) cancelBtn.style.display = '';
    ResPanel.follow(ctx.installUi(mode));
    return;
  }
  prog.style.display = 'none';
  // 结束超过半小时的不再翻旧账：日志最多 400 条，早先的那次多半已被后来的覆盖
  const age = Date.now() / 1000 - (s.ended_at || 0);
  if (!s.ended_at || age > 1800) { logEl.style.display = 'none'; return; }
  const head = document.createElement('div');
  head.style.color = s.ok_done ? 'var(--accent)' : 'var(--neon-red)';
  head.textContent = '上一次安装（' + new Date(s.ended_at * 1000).toLocaleTimeString() + '）'
    + (s.cancelled ? '已取消' : s.ok_done ? '完成' : '没有成功');
  logEl.appendChild(head);
  for (const l of (s.log || [])) {
    if (!l) continue;
    const d = document.createElement('div');
    d.textContent = l.msg || '';
    logEl.appendChild(d);
  }
  logEl.scrollTop = logEl.scrollHeight;
  if (!s.ok_done && s.err) {
    errEl.style.display = '';
    errEl.textContent = s.err;
  }
}
// 这个分区此刻是不是「当前那一个安装任务」的跟随者（进度条与日志在跟着它刷新）。
// 自动准备的状态卡发现任务开始后要接上进度；已在跟随时再调 follow，日志会从头重放一遍
let _rsFollowing = false;

// ---- 外部依赖安装：运行时依赖检测 + 离线资源包一键装 ----
// 数据源只有 /api/resources/status（manifest 由后端注入，前端不硬编码项名）。
// 勾选语义 = 「这一项本次要处理」，不是「跳过」：默认勾选的只有没装好的。
// doInstall(mode) 与 claude 在线升级提示拆出来的独立函数：依赖经 ctx 显式传入
async function _resDoInstall(mode, ctx) {
  const $q = ctx.$q;
  const pathBox = ctx.pathBox, _picked = ctx._picked, inPkg = ctx.inPkg, netOk = ctx.netOk;
  const getSt = ctx.getSt, syncGo = ctx.syncGo, _installUi = ctx._installUi;
    const online = mode === 'online';
    const path = pathBox.value.trim();
    if (!online && !path) { showBanner('请先选择 .fcpk 资源包', 4000, true); return; }
    // 按模式剔掉这条通道装不了的
    const picked = Array.from(_picked);
    if (!picked.length) return;
    const sel = RES_PICK_RULES.kindsFor(picked, (getSt() && getSt().items) || [], mode, inPkg);
    const kinds = sel.kinds;
    if (!kinds.length) {
      showBanner(online ? '勾选的项都没有在线安装通道'
                        : '勾选的项包内都不含：换一个资源包，或点「在线安装所选」', 5000, true);
      return;
    }
    if (sel.dropped.length) {
      showBanner('已跳过包内不含的：' + sel.dropped.join('、') +
                 '（它们可以点「在线安装所选」）', 6000, true);
    }
    if (online) {
      const off = kinds.filter(function (k) { return !netOk(k); });
      const un = kinds.filter(function (k) { return k === 'bili' || k === 'onlyoffice'; });
      if (un.length) { showBanner(un.join('、') + ' 无官方稳定直链——请用离线包安装', 5000, true); return; }
      if (off.length) {
        const ok = await _ddConfirm('部分源不可达',
          '以下资源的在线源当前不可达，大概率会失败：' + off.join('、') + '\n\n仍要尝试？（无网/被代理拦建议改用离线包）');
        if (!ok) return;
      }
    }
    const force = $q('#rsForce').checked;
    // 强制重装 + 勾了已就绪项 → 二次确认（这是要覆盖人家能用的安装）
    if (force) {
      const ready = kinds.filter(function (k) {
        const it = (getSt().items || []).filter(function (x) { return x.kind === k; })[0];
        return it && it.ok;
      });
      if (ready.length) {
        const ok = await _ddConfirm('强制重装',
          '将覆盖以下已就绪的项：' + ready.join('、') +
          '\n\n.Node/Git 可能弹管理员提示；Claude 会先备份再替换（失败自动回滚）。继续？');
        if (!ok) return;
      }
    }
    const logEl = $q('#rsLog'), errEl = $q('#rsErr'), prog = $q('#rsProg');
    logEl.style.display = ''; logEl.innerHTML = '';
    errEl.style.display = 'none';
    prog.style.display = '';
    $q('#rsProgBar').style.width = '0';
    $q('#rsProgTxt').textContent = online ? '在线安装准备…' : '准备…';
    $q('#rsGo').dataset.busy = '1'; syncGo();
    $q('#rsCancel').style.display = '';
    if (!ResPanel.install) {
      errEl.style.display = ''; errEl.textContent = '前端未加载 resources.js';
      // 这条路径不走 onDone，busy 必须在这里清——否则 #rsGo/#rsOnlineGo 永久灰
      $q('#rsGo').dataset.busy = ''; syncGo();
      $q('#rsCancel').style.display = 'none';
      prog.style.display = 'none';
      return;
    }
    // 回调只认自己这一代界面（分区每重建一次就换一代）
    ResPanel.install(Object.assign(
      { path: online ? '' : path, kinds: kinds, force: force,
        mode: online ? 'online' : 'offline' },
      _installUi(online)));
}

// claude 在线升级提示：已装 vs npm registry 最新
async function loadClaudeLatest(ctx) {
  const $q = ctx.$q, _picked = ctx._picked, paintList = ctx.paintList;
  const doInstall = (m) => _resDoInstall(m, ctx);
    try {
      const r = await fetch('/api/resources/latest?kind=claude');
      const j = await r.json();
      const host = $q('#rsClaudeUp');
      if (host) host.remove();
      if (!j.ok || !j.latest) return;
      const box = $q('#rsList');
      if (!box) return;
      const el = document.createElement('div');
      el.id = 'rsClaudeUp';
      el.style.cssText = 'margin-top:6px;padding:6px 10px;border:1px dashed var(--border);border-radius:6px;font-size:12px;display:flex;gap:10px;align-items:center;flex-wrap:wrap;';
      const cur = j.current || '未装';
      el.innerHTML = '<span>Claude CLI 版本：已装 <b>' + esc(cur) + '</b> · npm 最新 <b>' +
        esc(j.latest) + '</b></span>';
      if (j.upgradable) {
        const b = document.createElement('button');
        b.className = 'btn ghost';
        b.style.cssText = 'padding:2px 10px;font-size:11px;';
        b.textContent = '⬆ 在线升级到 ' + j.latest;
        b.onclick = async () => {
          const ok = await _ddConfirm('在线升级 Claude CLI',
            'npm install -g @anthropic-ai/claude-code（免提权，覆盖安装 ' + esc(cur) + ' → ' + esc(j.latest) + '）？\n\n需联网；升级中 Claude 会话请先保存。');
          if (!ok) return;
          _picked.clear(); _picked.add('claude'); paintList();
          doInstall('online');
        };
        el.appendChild(b);
      } else {
        const s = document.createElement('span');
        s.className = 'dd-sub';
        s.textContent = '（已是最新）';
        el.appendChild(s);
      }
      box.appendChild(el);
    } catch (_) { /* 无网静默 */ }
}

async function _resLoadNet(ctx) {
  const $q = ctx.$q, syncGo = ctx.syncGo;
  const loadNet = () => _resLoadNet(ctx);
  try {
    const j = await (await fetch('/api/resources/net_check')).json();
    if (!j.ok) return;
    // 后端改后台探测，pending = 首轮还没跑完——提示并稍后自动重探一次
    if (j.pending) {
      const el0 = $q('#rsNetInfo');
      if (el0) { el0.style.display = ''; el0.textContent = '在线源探测中…（后台进行，稍后自动刷新）'; }
      timeout(function () { if ($q('#rsNetInfo')) loadNet(); }, 8000, ctx.signal());
      return;
    }
    ctx.setNet(j.net || {});
    const el = $q('#rsNetInfo');
    if (!el) return;
    const net = ctx.getNet();
    const parts = Object.keys(net).map(function (k) {
      const v = net[k];
      return (v.ok ? '✓' : '✗') + ' ' + k;
    });
    el.style.display = '';
    el.textContent = '在线源连通性：' + parts.join('　') +
      '（✗ = 无网/被代理拦，请用离线包）';
    syncGo();
  } catch (_) { /* 静默——离线机器不该被报错刷屏 */ }
}

// ---- 镜像加速（多源可选，默认镜像优先，保存即时生效）----
async function _resLoadMirror(ctx) {
  const $q = ctx.$q;
  const loadNet = () => _resLoadNet(ctx);
  const sel = $q('#rsMirror'), hint = $q('#rsMirrorHint');
  if (!sel || !hint) return;
  try {
    const j = await (await fetch('/api/resources/mirror')).json();
    if (!j.ok) { hint.textContent = '镜像配置读取失败'; return; }
    sel.innerHTML = (j.options || []).map(function (o) {
      return '<option value="' + esc(o.id) + '"' +
        (o.id === j.mode ? ' selected' : '') + '>' + esc(o.name) + '</option>';
    }).join('');
    hint.textContent = j.desc +
      '。下载失败自动逐源重试（官方恒在候选列表内兜底）；改选即保存、即时生效，无需重启。';
    sel.onchange = async function () {
      if (ctx.isMirrorBusy()) return;
      ctx.setMirrorBusy(true);
      sel.disabled = true;    // 在途期间禁选，防「显示已改、后端未存」的假档位
      try {
        const r = await (await fetch('/api/resources/mirror', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode: sel.value })
        })).json();
        if (r.ok) {
          hint.textContent = r.desc + '。已保存并即时生效。';
          loadNet();    // 服务端已清 net_check 缓存——重探刷新连通性行
        } else {
          hint.textContent = '保存失败：' + (r.err || '');
        }
      } catch (e) { hint.textContent = '保存失败：' + e; }
      sel.disabled = false;
      ctx.setMirrorBusy(false);
    };
  } catch (e) { hint.textContent = '镜像配置读取失败：' + e; }
}

// 首启自动准备的状态卡（最上面那块）：挂到 #rsAuto，任务开始后由它提醒本分区去跟随
function mountResAutoStatus($q, ctx) {
  const followTask = () => {
    if (_rsFollowing) return;
    const prog = $q('#rsProg'), logEl = $q('#rsLog');
    if (!prog || !logEl) return;
    prog.style.display = '';
    $q('#rsProgWrap').classList.add('indeterminate');
    $q('#rsProgBar').style.width = '100%';
    $q('#rsProgTxt').textContent = '安装进行中…';
    logEl.style.display = ''; logEl.innerHTML = '';
    $q('#rsErr').style.display = 'none';
    $q('#rsGo').dataset.busy = '1'; ctx.syncGo();
    const cancelBtn = $q('#rsCancel');
    if (cancelBtn) cancelBtn.style.display = '';
    ResPanel.follow(ctx._installUi(true));
  };
  const autoHost = $q('#rsAuto');
  if (autoHost && ResPanel && ResPanel.follow) mountAutoPrepare(autoHost, { follow: followTask });
}

// 资源分区事件绑定（资源包选择 / 重新检测 / 全选缺项 / 全不选 / 安装 / 取消）
function bindResEvents($q, ctx) {
  const pathBox = ctx.pathBox, _picked = ctx._picked, inPkg = ctx.inPkg;
  const loadPkg = ctx.loadPkg, loadStatus = ctx.loadStatus, paintList = ctx.paintList;
  const doInstall = (m) => _resDoInstall(m, ctx);
  const getSt = ctx.getSt;
  $q('#rsPkgPick').onclick = async function () {
    let p = '';
    try {
      if (window.pywebview && pywebview.api && pywebview.api.pick_any) {
        const r = await pywebview.api.pick_any();
        p = (typeof r === 'string') ? r : ((r && r.path) || '');
      }
    } catch (_) {}
    if (!p) p = window.prompt('资源包完整路径（*.fcpk）：', pathBox.value || '') || '';
    if (!p) return;
    pathBox.value = p.trim();
    loadPkg();
  };
  pathBox.onchange = loadPkg;
  $q('#rsRefresh').onclick = async function () {
    await loadStatus(false, true);          // 重新检测：跳过后端的探测缓存
    if (pathBox.value.trim()) loadPkg();
  };
  $q('#rsPickMiss').onclick = function () {
    _picked.clear();
    // 已忽略的软资源不参与「全选缺项」；有通道能装的才勾
    RES_PICK_RULES.defaultPicks((getSt() && getSt().items) || [], (getSt() && getSt().ignored) || [], inPkg)
      .forEach(function (k) { _picked.add(k); });
    paintList();
  };
  $q('#rsPickNone').onclick = function () { _picked.clear(); paintList(); };
  $q('#rsGo').onclick = () => doInstall('offline');
  $q('#rsOnlineGo').onclick = () => doInstall('online');
  $q('#rsCancel').onclick = function () {
    if (ResPanel && ResPanel.cancel) ResPanel.cancel();
    $q('#rsProgTxt').textContent = '正在取消…';
  };

}

export function bindResourcesPane(pane) {
  // 换一代界面：安装的界面回调只认自己这一代（见 _rsInstallUi）
  _rsReq.revoke();
  const $q = (sel) => pane.querySelector(sel);
  let _st = null;                 // 最近一次 status
  let _pkg = null;                // 最近一次包预检
  const _picked = new Set();      // 用户勾选的 kind（跨重渲染保留）

  // ---- 资源包选择 ----
  const pathBox = $q('#rsPkgPath');
  try {
    const saved = localStorage.getItem('fc_res_pkg');
    if (saved) pathBox.value = saved;
  } catch (_) {}

  async function loadPkg() {
    const p = pathBox.value.trim();
    const info = $q('#rsPkgInfo');
    if (!p) { _pkg = null; info.textContent = '未选择资源包'; paintList(); return; }
    info.textContent = '读取包信息…';
    try {
      const j = await (await fetch('/api/resources/package?path=' +
        encodeURIComponent(p))).json();
      if (!j.ok) { _pkg = null; info.textContent = '包不可用：' + (j.err || ''); paintList(); return; }
      _pkg = j;
      info.textContent = pkgInfoText(j);
      try { localStorage.setItem('fc_res_pkg', p); } catch (_) {}
      paintList();
    } catch (e) {
      _pkg = null; info.textContent = '读取失败：' + e; paintList();
    }
  }

  // ---- 依赖清单 ----
  function inPkg(kind) {
    if (!_pkg) return true;                 // 没选包时不置灰（点安装会提示）
    return !!(_pkg.kinds && _pkg.kinds[kind]);
  }
  // 这一项能不能勾：规则在 RES_PICK_RULES，这里把「包里有没有」接上
  function pickable(it) { return RES_PICK_RULES.pickable(it, inPkg); }
  function itemOf(kind) {
    return ((_st && _st.items) || []).filter(function (x) { return x.kind === kind; })[0];
  }

  function paintList() {
    const el = $q('#rsList');
    if (!_st) { el.textContent = '检测中…'; return; }
    const items = _st.items || [];
    const row = function (it) {
      const ok = inPkg(it.kind);
      const chk = _picked.has(it.kind) ? ' checked' : '';
      const may = pickable(it);
      // unknown=探测没跑出结论，不等于缺失——慢盘/杀毒首扫时 --version 会超时
      const unk = !it.ok && it.state === 'unknown';
      const badge = it.ok
        ? '<span style="color:var(--accent)">✓ 已就绪</span>' +
          (it.ver ? ' <span style="color:var(--muted)">' + esc(it.ver) + '</span>' : '')
        : unk
        ? '<span style="color:var(--muted)">? 探测没有结论（稍后点「重新检测」）</span>'
        : '<span style="color:var(--neon-red)">✗ ' +
          esc(it.state === 'outdated' ? '版本过低' : '缺失') + '</span>';
      // unknown 的 detail 对文档工具照常显示（起不来、超时——要看得见）
      const detail = (it.ok || (unk && it.group !== 'doc')) ? '' :
        ' <span style="color:var(--muted);font-size:11px;">' + esc(it.detail || it.fix || '') + '</span>';
      const hard = it.hard
        ? ' <span style="font-size:10px;border:1px solid var(--muted);padding:0 3px;' +
          'border-radius:3px;color:var(--muted);">必需</span>' : '';
      // 已就绪的项不标「包内不含 / 随安装包自带」——那两句只对缺了的项有意义
      const nosrc = (ok || it.ok) ? '' :
        ' <span style="color:var(--warn,#c90);font-size:11px;">' +
        (it.online ? '包内不含（可在线安装）' : '包内不含') + '</span>';
      const bundled = (it.offline || it.online || it.ok) ? '' :
        ' <span style="color:var(--muted);font-size:11px;">随安装包自带，不在这里安装</span>';
      return '<label style="display:flex;gap:8px;align-items:flex-start;' +
        (may ? 'cursor:pointer;' : 'opacity:.5;cursor:not-allowed;') + '">' +
        '<input type="checkbox" data-kind="' + esc(it.kind) + '"' + chk +
        (may ? '' : ' disabled') + ' style="margin-top:6px;flex-shrink:0;">' +
        '<span>' + esc(it.name) + hard + ' — ' + badge + detail + nosrc + bundled +
        '</span></label>';
    };
    // 文档工具（后端条目上的 group === 'doc'）归到一个小标题下，说清装不装的影响
    const doc = items.filter(function (it) { return it.group === 'doc'; });
    let html = items.filter(function (it) { return it.group !== 'doc'; })
      .map(row).join('');
    if (doc.length) {
      html += '<div style="margin-top:10px;font-weight:600;">文档工具</div>' +
        '<div style="color:var(--muted);font-size:11px;margin-bottom:4px;">' +
        'AI 的文档技能使用，不装不影响其它功能</div>';
      // 内置技能的同步状态：冲突、被本地修改、被禁用各占一行
      const ds = _st.doc_skills || {};
      // 状态里是源名（docx）；给用户看落点名（fc-docx）
      const nm = ds.names || {};
      const shown = arr => (arr || []).map(x => nm[x] || x);
      const note = function (label, arr, color) {
        if (!arr || !arr.length) return '';
        return '<div style="font-size:11px;color:' + (color || 'var(--warn,#c90)') + ';">' +
          esc(label + arr.join('、')) + '</div>';
      };
      html += note('技能被本地修改，未更新：', shown(ds.local_modified)) +
        note('与自己安装的同名技能冲突，未覆盖：', shown(ds.conflicts)) +
        note('技能已禁用，未更新：', shown(ds.disabled)) +
        // 升级迁移：改名之前装在无前缀名字下的那份，被用户改过所以没动
        note('旧版的内置技能还在、被改过所以没动（新版是带 fc- 前缀的那个）：', ds.orphans) +
        note('旧版的内置技能已迁到带 fc- 前缀的落点：', shown(ds.adopted), 'var(--muted)');
      html += doc.map(row).join('');
    }
    el.innerHTML = html;
    el.querySelectorAll('input[data-kind]').forEach(function (cb) {
      cb.onchange = function () {
        if (cb.checked) _picked.add(cb.dataset.kind);
        else _picked.delete(cb.dataset.kind);
        syncGo();
      };
    });
    syncGo();
  }

  function syncGo() {
    const busy = $q('#rsGo').dataset.busy === '1';
    $q('#rsGo').disabled = busy || _picked.size === 0;
    const og = $q('#rsOnlineGo');
    if (og) og.disabled = busy || _picked.size === 0;
  }

  // ---- 检测 ----
  async function loadStatus(pickDefaults, fresh) {
    // fresh=true：让后端跳过缓存重探一遍（「重新检测」按钮）
    try {
      const j = await (await fetch('/api/resources/status' + (fresh ? '?fresh=1' : ''))).json();
      _st = j;
      if (pickDefaults) {
        // 用户点过「忽略」的软资源不该被默认勾上——只勾有通道能装的
        _picked.clear();
        RES_PICK_RULES.defaultPicks(j.items, j.ignored, inPkg).forEach(function (k) {
          _picked.add(k);
        });
      } else {
        // 保留已有勾选，但剔除已经没法装的（换包后包内没有、也没有在线通道的）
        Array.from(_picked).forEach(function (k) {
          const it = itemOf(k);
          if (!it || !pickable(it)) _picked.delete(k);
        });
      }
      paintList();
    } catch (e) {
      $q('#rsList').textContent = '检测失败：' + e;
    }
  }

  // ---- 在线可用性 / 镜像加速（模块级函数，依赖经 ctx 传）----
  let _net = null, _mirrorBusy = false;
  const _unSig = new AbortController();
  const rnc = { $q, syncGo, getNet: () => _net, setNet: (v) => { _net = v; },
    isMirrorBusy: () => _mirrorBusy, setMirrorBusy: (v) => { _mirrorBusy = v; },
    signal: () => _unSig.signal };
  function netOk(k) { return _netOkOf(_net, k); }
  const loadNet = () => _resLoadNet(rnc);
  const loadMirror = () => _resLoadMirror(rnc);


  // 安装的界面回调与「接回进行中任务」是模块级的 _rsInstallUi / _rsAttachTask，靠这个上下文摸到本分区的界面
  const rsCtx = () => ({ $q, syncGo, loadStatus, installUi: (online) => _rsInstallUi(online, rsCtx()) });
  const _installUi = (online) => _rsInstallUi(online, rsCtx());
  const RSD = { $q, pathBox, _picked, inPkg, pickable, itemOf, paintList, syncGo, loadStatus, loadNet, loadPkg,
    netOk: (k) => netOk(k), getSt: () => _st, getPkg: () => _pkg, _installUi, showBanner };

  bindResEvents($q, RSD);

  // 首次：检测 + 按默认规则勾选；有已保存的包路径则顺带预检 + 在线源连通性
  loadStatus(true).then(function () { if (pathBox.value.trim()) loadPkg(); });
  loadNet();
  loadMirror();
  // 接回「当前那一个」安装任务：还在跑就续上进度与日志，刚跑完的把结果摆出来
  _rsAttachTask(rsCtx());
  // 分区卸载时停掉重探定时器（loadNet 的 8 秒重探走 timeout(…, _unSig.signal)）
  pane.__cleanup = function () { _unSig.abort(); };
  mountResAutoStatus($q, RSD);
  loadClaudeLatest(RSD);
}
