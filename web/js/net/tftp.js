import { dragable } from '../core/drag.js';
import { ICO } from '../core/icons.js';
import { $, _fmtSize, esc, showBanner } from '../core/util.js';
import { __webUiIsOwner } from './web-panel.js';

// __tftpH 是诊断探针（下方 IIFE 内赋值），先在模块顶层声明占位
let __tftpH;
let _tftpRunning = false;
let _httpFilePort = 8081;    // HFS 端口（:8081 span 可点击内联修改）
let _tftpTransfersKey = '';  // 传输区脏检查 key（含进度，进行中每秒变）
let _tftpFilesKey = '';      // 文件区脏检查 key（只在文件集变化时变）
let _tftpActive = false;     // 有进行中传输（轮询频率切换，不查 DOM)
let _tftpPollBusy = false;   // 在飞守卫——上个请求没回来不发下一个（防挂起请求堆满连接池）
async function refreshTftp() {
  if (_tftpPollBusy) return;   // 实测：NFS 挂起时 2s 轮询可堆 49 个排队请求
  _tftpPollBusy = true;
  // 4s 超时自断——服务器/网络盘挂死时主动放弃，别占着连接池等
  const _ac = new AbortController();
  const _tm = setTimeout(() => _ac.abort(), 4000);
  try {
    const r = await fetch('/api/tftp/status', { signal: _ac.signal });
    const j = await r.json();
    if (!j.ok) return;
    _tftpRunning = j.running;
    const tg = $('tftpToggle');
    // 合并开关：TFTP 与 HFS 同启同停，状态以 TFTP 为准（后端保证一致）
    tg.classList.toggle('on', j.running);
    $('tftpToggleText').textContent = j.running ? '已运行' : '未运行';
    // HFS 端口显示（自定义端口后跟随）
    try {
      const hr = await fetch('/api/httpfile/status');
      const hj = await hr.json();
      if (hj.ok && !$('httpFilePort').dataset.editing) $('httpFilePort').textContent = ' : ' + hj.port;
    } catch(e) {}
    if (j.root_dir && !$('tftpDirPath').dataset.editing) $('tftpDirPath').textContent = j.root_dir;
    // 两个独立容器分别脏检查：传输区含进度（bytes 变化必须刷新进度条），
    // 文件区只在文件集变化时刷新。分区可折叠，折叠状态纳入脏检查 key。
    const transfersEl = $('tftpTransfers');
    const filesEl = $('tftpFiles');
    const secState0 = (n) => { try { return localStorage.getItem('tftpSec_' + n) !== '0'; } catch(e) { return true; } };
    // 传输区：最近传输在上（5 行滚动），进行中每秒刷新进度
    const transfers = j.transfers || [];
    // 记录有无进行中传输，供轮询频率切换（不查 DOM，避免冷启动漏掉前几秒进度）
    _tftpActive = transfers.some(t => t.status !== 'done' && t.status !== 'error');
    const tKey = JSON.stringify([secState0('transfers'),
      transfers.map(t => [t.status, t.bytes, t.total, t.filename, t.err, t.via])]);
    if (tKey !== _tftpTransfersKey) {
      _tftpTransfersKey = tKey;
      const tOpen = secState0('transfers');
      const secArrow = (open) => open ? '▾' : '▸';
      let thtml = `<div class="tftp-sec" data-sec="transfers" title="点击折叠/展开"><span>${secArrow(tOpen)} 最近传输</span><span>${transfers.length}</span></div>`;
      if (tOpen) {
        if (transfers.length) {
          thtml += transfers.map(t => {
            const active = t.status !== 'done' && t.status !== 'error';
            // get=设备下载(RRQ,有total)，put=设备上传(WRQ,total可能null)
            const icon = t.status === 'done' ? '✓' : t.status === 'error' ? '✗' : (t.kind === 'get' ? ICO.upload : ICO.download);
            const hasTotal = active && t.total;
            const pct = hasTotal ? Math.min(100, Math.round(t.bytes / t.total * 100)) : 0;
            const size = t.status === 'done'
              ? _fmtSize(t.bytes)
              : (hasTotal ? `${_fmtSize(t.bytes)}/${_fmtSize(t.total)} · ${pct}%` : _fmtSize(t.bytes));
            const tip = (t.kind === 'get' ? '设备下载' : '设备上传') + (t.via === 'hfs' ? ' · HFS' : ' · TFTP');
            // 来源标签：区分 TFTP/HFS 传输
            const viaTag = `<span class="tftp-via ${t.via === 'hfs' ? 'via-hfs' : 'via-tftp'}">${t.via === 'hfs' ? 'HFS' : 'TFTP'}</span>`;
            // 无 total（WRQ 未协商 tsize）时进度条用不确定条纹动画，至少表明在传输
            const barStyle = hasTotal ? `width:${pct}%` : '';
            const barClass = hasTotal ? '' : 'indeterminate';
            return `<div class="tftp-item ${active ? 'active' : t.status}" title="${tip} · ${t.peer}${t.err ? ' · ' + esc(t.err) : ''}">
              <span class="icon">${icon}</span>
              ${viaTag}
              <span class="name">${esc(t.filename)}</span>
              <span class="size">${size}</span>
              <div class="bar ${barClass}"><i style="${barStyle}"></i></div>
            </div>`;
          }).join('');
        } else {
          thtml += `<div class="tftp-empty"><div>暂无传输</div><div class="hint">设备端执行 tftp 命令即可上传/下载</div></div>`;
        }
      }
      transfersEl.innerHTML = thtml;
    }
    // 文件区：目录文件在下，占余下空间
    const files = j.files || [];
    const fKey = JSON.stringify([secState0('files'), files.map(f => [f.name, f.size])]);
    if (fKey !== _tftpFilesKey) {
      _tftpFilesKey = fKey;
      const fOpen = secState0('files');
      const secArrow = (open) => open ? '▾' : '▸';
      let fhtml = `<div class="tftp-sec" data-sec="files" title="点击折叠/展开"><span>${secArrow(fOpen)} 目录文件</span><span>${files.length}</span></div>`;
      if (fOpen) {
        if (files.length) {
          fhtml += files.map(f => `
            <div class="tftp-file" title="${esc(f.name)} · ${_fmtSize(f.size)}">
              <span class="icon">${ICO.file}</span>
              <span class="name">${esc(f.name)}</span>
              <span class="size">${_fmtSize(f.size)}</span>
            </div>`).join('');
        } else {
          fhtml += `<div class="tftp-empty"><div>目录为空或未选择</div></div>`;
        }
      }
      filesEl.innerHTML = fhtml;
    }
  } catch(e) {} finally {
    clearTimeout(_tm);
    _tftpPollBusy = false;
  }
}
// 分区标题点击折叠/展开（事件委托，绑定到两个容器；状态 localStorage 记忆）
[$('tftpTransfers'), $('tftpFiles')].forEach(el => {
  el.addEventListener('click', e => {
    const sec = e.target.closest('.tftp-sec');
    if (!sec || !sec.dataset.sec) return;
    const key = 'tftpSec_' + sec.dataset.sec;
    const open = (function(){ try { return localStorage.getItem(key) !== '0'; } catch(e){ return true; } })();
    try { localStorage.setItem(key, open ? '0' : '1'); } catch(e) {}
    refreshTftp();
  });
});
// <tftp-resize>
/** TFTP 面板拖分隔条调高度。拖动本身（按下、合帧、失焦与 Esc 收场）在 core/drag.js 的
 *  dragable；这里只管几何与判定，面板的状态都从 deps 来：
 *    bounds()         [下限, 上限]；父容器不可测时 null（这一帧跳过）
 *    isCollapsed()    现在是不是折叠态
 *    setCollapsed(on) 折叠 / 展开并落盘
 *    setDragging(on)  拖动开始 / 结束（面板的让位判断与把手样式靠它）
 *    save()           一次正常拖完之后保存高度
 *  三条规矩：
 *  · 向上拖增大；上下限与恢复同一口径（硬编码的常量在小窗口下会和恢复逻辑打架）
 *  · 拖到阈值以下 → 预览贴标题栏，松手折叠（VSCode 面板语义）
 *  · 纯点击（按下-抬起没挪够）不是拖拽：折叠态轻点分隔条 = 展开 */
function tftpDrag(resizer, pane, deps) {
  const COLLAPSE_TH = 90;      // 拖到 90px 以下 → 松手折叠
  let y = 0, h = 0, collapse = false;   // 按下点的纵坐标、按下时的高度、本次是否将折叠
  dragable(resizer, {
    start(e) { y = e.clientY; h = pane.offsetHeight; collapse = false; deps.setDragging(true); },
    move(e) {
      const b = deps.bounds();
      if (!b) return;
      const raw = h + (y - e.clientY);
      if (raw < COLLAPSE_TH) {
        collapse = true;
        const headEl = pane.querySelector('.tftp-head');
        pane.style.height = (headEl ? headEl.offsetHeight : 34) + 'px';
        return;
      }
      collapse = false;
      pane.style.height = Math.max(b[0], Math.min(raw, b[1])) + 'px';
    },
    end(e, moved, reason) {
      deps.setDragging(false);
      if (reason !== 'up') return;       // 失焦 / Esc：这次拖动不作数（不折叠、不保存）
      if (!moved) {
        if (deps.isCollapsed()) deps.setCollapsed(false);
        return;
      }
      if (collapse) { deps.setCollapsed(true); return; }
      deps.save();
    },
  });
}
// </tftp-resize>
// TFTP 面板高度拖拽调节 + localStorage 记忆
(function initTftpResizer() {
  const resizer = $('tftpResizer');
  const pane = $('tftpPane');
  if (!resizer || !pane) return;
  // 恢复记忆高度。（用户实锤：拖好高度下次启动又回去了）：记忆值越界时
  // clamp 到合法区间、不丢弃——越界说明窗口尺寸变了，不是记忆失效；
  // 存的值本身保留，窗口再变大仍能恢复原高度（整个丢弃的话，最大化里
  // 拖到 900px、下次小窗口启动就等于没存）。
  let _savedH = 0;
  let dragging = false;        // 声明上移（_applySaved 让位判断需要，避免 TDZ）
  let _collapsed = false;      // 折叠态（只剩标题栏，VSCode 面板语义）
  try { _savedH = parseInt(localStorage.getItem('tftpPaneH') || '', 10) || 0; } catch(e) {}
  try { _collapsed = localStorage.getItem('tftpPaneCollapsed') === '1'; } catch(e) {}

  // 折叠/展开。折叠=只剩标题栏（高度 auto，dir/list 藏）；展开=
  // 上次展开高度（无记忆则父容器 35% 兜底）。save=落盘（本地+服务端）
  function _setCollapsed(on, save) {
    _collapsed = !!on;
    if (_collapsed) {
      pane.classList.add('collapsed');
      pane.style.height = '';            // 高度交还 CSS（auto=标题栏）
    } else {
      pane.classList.remove('collapsed');
      _applySaved();
    }
    if (save !== false) {
      try { localStorage.setItem('tftpPaneCollapsed', _collapsed ? '1' : '0'); } catch (e) {}
      _uploadSaved(true);   // 折叠态变更强制落盘
    }
  }
  // 默认展开高度——有记忆用记忆，否则父容器 35%（VSCode 面板默认观感）
  function _defaultExpandH() {
    if (_savedH >= 60) return _savedH;
    const b = _paneBounds();
    if (!b) return 300;
    return Math.max(b[0], Math.min(Math.round((pane.parentElement.clientHeight) * 0.35), b[1]));
  }
  // 标题栏点击=切换折叠（启动/停止按钮与端口编辑等交互区除外）
  const _head = pane.querySelector('.tftp-head');
  if (_head) {
    _head.style.cursor = 'pointer';
    _head.title = '点击折叠 / 展开（拖到最小也可折叠）';
    const _ind = document.createElement('span');
    _ind.className = 'tftp-collapse-ind';
    _head.prepend(_ind);
    _head.addEventListener('click', e => {
      if (e.target.closest && e.target.closest('#tftpToggle, #httpFilePort'))
        return;
      _setCollapsed(!_collapsed);
    });
  }
  // 上下限不能都用视口算——小窗口下
  // `max(180, innerHeight-200)` 退化成 180，min/max 互相抵消，面板被钉死；
  // 而 .tftp-pane 是 flex-shrink:0 + 父容器 overflow:hidden，容器
  // 不足时底部文件列表被整块裁掉且用户无法再缩小。下限跟**父容器
  // 实际可用高度**比较，并保证下限不高于可用高度。
  function _paneBounds() {
    const parent = pane.parentElement;
    const avail = parent ? parent.clientHeight : window.innerHeight;
    // （用户实锤：修了多次仍未真正修复）父容器不可测（隐藏/尚未
    // 布局，clientHeight<=0）时返回 null——硬算会得出 [0,0] 把恢复
    // clamp 成 0px 钉死面板，且窗口不再 resize 就无人再救。恢复/重套用
    // 见到 null 一律跳过，等可测时再套
    if (avail <= 0) return null;
    // hi 可小于 60（窗口高<260 或父容器高<120）：lo 若被 Math.max(60, ...)
    // 强抬到 60 会下限反超上限，clamp 退化成常量、把高度钉死 60px（还
    // 超出可用高度，父容器 overflow:hidden 继续裁）。
    // 上限低于 60 时下限跟着降，保证 lo <= hi 恒成立。
    const hi = Math.max(0, Math.min(window.innerHeight - 200, avail - 60));
    const lo = Math.max(0, Math.min(60, hi));
    return [lo, hi];
  }
  // 一次拖拽正常松手之后：从折叠态拖开的先摘折叠类（不走 _setCollapsed 的
  // _applySaved，保住本次拖出来的高度），再按常规保存。
  // 摘类必须同步本地折叠键（残留 '1' 会导致同端口重启闪跳/三态错乱）
  function _saveDraggedH() {
    if (_collapsed) {
      _collapsed = false;
      pane.classList.remove('collapsed');
      try { localStorage.setItem('tftpPaneCollapsed', '0'); } catch (e) {}
    }
    try {
      // 保存侧加值域守卫——父容器异常压缩态下 offsetHeight 可能
      // 落到离谱小值，别把坏值写进记忆（<60 一律不存，保留旧值）
      const h = pane.offsetHeight;
      if (h >= 60) {
        localStorage.setItem('tftpPaneH', h);
        _savedH = h;   // 同步内存值，resize 才有正确意图高度
        _uploadSaved();   // 服务端持久化（跨启动端口变化不丢）
        try { console.debug('[tftp-pane] 记忆高度', h); } catch (e) {}
      }
    } catch(e) {}
  }
  function _clampPaneH(h) {
    const b = _paneBounds();
    return b ? Math.max(b[0], Math.min(h, b[1])) : null;
  }
  // 恢复=「意图高度的重套用」，可安全重复调用——启动瞬间父容器/窗口可能
  // 未就绪（pywebview 先显窗后最大化、侧栏首帧前 clientHeight=0 等），
  // 只套一次必废。
  // 四重兜底（rAF×2 / load / 300ms / 1200ms）+ ResizeObserver 盯父容器
  // （侧栏开合、布局沉淀、窗口最大化全覆盖），任何时序下终会套上。
  let _appliedLog = false;
  function _readSaved() {
    // 每次重套用前重读 localStorage——只读一次的话，首读撞上启动竞态
    //（存储暂空/读取异常被 catch 成 0）则整页 _savedH=0，所有兜底在
    // <60 早退永不再读，面板恒回 CSS 50%
    try { _savedH = parseInt(localStorage.getItem('tftpPaneH') || '', 10) || 0; }
    catch (e) {}
  }
  // 主应用每次启动端口随机 → localStorage 按 origin
  //（含端口）隔离 → 跨启动必空，拖好的高度重启必丢。持久化走服务端
  // config.json 通道（与 sidebar_w/calc_history 同款）：启动种子
  //（服务端 → 本地），拖拽保存（本地 + 去抖上传）
  (function () {
    fetch('/api/theme').then(r => r.json()).then(j => {
      const srvH = parseInt(j && j.tftp_pane_h, 10) || 0;
      let curLocal = 0;
      try { curLocal = parseInt(localStorage.getItem('tftpPaneH') || '', 10) || 0; }
      catch (e) {}
      if (curLocal >= 60) {
        // 本地已有（同 origin 重开/本启动已拖过）：本地为准；与服务端不一致
        // 则回传对齐（迟到种子绝不覆盖用户刚拖的新高度）
        if (srvH !== curLocal) { _savedH = curLocal; _uploadSaved(); }
      } else if (srvH >= 60) {
        // 新 origin（端口变了）localStorage 必空 → 服务端种子
        _savedH = srvH;
        try { localStorage.setItem('tftpPaneH', String(srvH)); } catch (e) {}
        _applySaved();
      }
      // 折叠态对齐——本地键已有（含本启动用户刚
      // 操作过）则本地为准、差异回传（与高度同款防护）；无条件以服务
      // 端为准的话，迟到种子会把用户刚做的折叠当场弹回并连抹三层
      const srvC = !!(j && j.tftp_pane_collapsed);
      let curC = null;
      try { curC = localStorage.getItem('tftpPaneCollapsed'); } catch (e) {}
      if (curC === null) {
        // 新 origin（本地无键）→ 服务端种子
        try { localStorage.setItem('tftpPaneCollapsed', srvC ? '1' : '0'); } catch (e) {}
        if (srvC !== _collapsed) _setCollapsed(srvC, false);
      } else if ((curC === '1') !== srvC) {
        _uploadSaved(true);   // 本地为准，回传对齐
      }
    }).catch(() => {});
  })();
  function _uploadSaved(force) {
    // force=折叠态变更——必须落盘：从不拖高度的用户展开后面板跨启动不能
    // 自己又折叠回去；非 force 的纯高度路径维持 <60 守卫。
    if (!force && _savedH < 60 && !_collapsed) return;
    // owner 门（与 web_favs 上传口径一致——第二 UI 不写 config）
    if (__webUiIsOwner && !__webUiIsOwner()) return;
    clearTimeout(_uploadSaved._t);
    _uploadSaved._t = setTimeout(() => {
      try {
        const body = { tftp_pane_collapsed: _collapsed };
        if (_savedH >= 60) body.tftp_pane_h = _savedH;
        fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body) }).catch(() => {});
      } catch (e) {}
    }, 500);
  }
  function _applySaved() {
    if (dragging) return;             // 拖拽进行中不干预（sweep/RO 让位）
    if (_collapsed) return;           // 折叠态高度交还 CSS，不套用
    _readSaved();
    // 无记忆时用默认展开高度=父容器 35%（VSCode
    // 面板观感），仅套用不写入记忆
    const target = _savedH >= 60 ? _savedH : _defaultExpandH();
    const h = _clampPaneH(target);
    if (h == null) return;            // 父容器不可测：等下一轮兜底
    if (pane.style.height === h + 'px') return;   // 已套用幂等
    pane.style.height = h + 'px';
    if (!_appliedLog) {
      _appliedLog = true;
      try { console.debug('[tftp-pane] 恢复高度', target, '->', h); } catch (e) {}
    }
  }
  // 诊断探针（复发时控制台一键定位断在哪环）
  __tftpH = function () {
    return { saved: _savedH, style: pane.style.height, h: pane.offsetHeight,
             collapsed: _collapsed, bounds: _paneBounds(), innerH: window.innerHeight };
  };
  _setCollapsed(_collapsed, false);   // 启动即套折叠态（如有）
  _applySaved();
  requestAnimationFrame(() => requestAnimationFrame(_applySaved));
  window.addEventListener('load', _applySaved);
  setTimeout(_applySaved, 300);
  setTimeout(_applySaved, 1200);
  // 慢扫尾——前 15s 每秒一次（覆盖所有晚就绪：存储/布局/最大化/
  // 侧栏沉淀），幂等无副作用。之后完全交 ResizeObserver 常驻
  let _sweepN = 0;
  const _sweep = setInterval(() => {
    _applySaved();
    if (++_sweepN >= 15) clearInterval(_sweep);
  }, 1000);
  // ResizeObserver + window resize 都挂——父容器高度变化
  // 的所有路径（侧栏拖宽/开合、启动布局沉淀、窗口最大化）都触发重套用。
  // rAF + setTimeout 双发：窗口被遮挡时 rAF 挂起，定时器兜底照跑
  let _rszPending = false;
  const _coalesced = () => {
    if (_rszPending) return;
    _rszPending = true;
    const _run = () => { _rszPending = false; _applySaved(); };
    requestAnimationFrame(_run);
    setTimeout(_run, 120);
  };
  window.addEventListener('resize', _coalesced);
  try {
    new ResizeObserver(_coalesced).observe(pane.parentElement || pane);
  } catch (e) {}
  tftpDrag(resizer, pane, {
    bounds: _paneBounds,
    isCollapsed: () => _collapsed,
    setCollapsed: _setCollapsed,
    setDragging: (on) => { dragging = on; if (on) resizer.classList.add('dragging'); else resizer.classList.remove('dragging'); },
    save: _saveDraggedH,
  });
})();

// 合并开关：TFTP + HFS 同启同停（目录共享；HFS 端口默认 8081，点 :8081 内联修改）
$('tftpToggle').onclick = async () => {
  try {
    if (_tftpRunning) {
      // 停：两个服务都停
      await fetch('/api/httpfile/stop', {method:'POST'});
      await fetch('/api/tftp/stop', {method:'POST'});
      showBanner('TFTP/HFS 已停止');
    } else {
      // 起：先 TFTP（定目录），再 HFS（随目录 + 自定义端口）
      const r1 = await fetch('/api/tftp/start', {method:'POST'});
      const j1 = await r1.json();
      if (!j1.ok) { showBanner(j1.msg || j1.err || 'TFTP 启动失败', 4000, true); refreshTftp(); return; }
      const r2 = await fetch('/api/httpfile/start', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({port: _httpFilePort})});
      const j2 = await r2.json();
      showBanner(j2.ok ? `TFTP/HFS 已启动（HFS 端口 ${_httpFilePort}）` : (j2.msg || 'HFS 启动失败（TFTP 正常）'), j2.ok ? 3000 : 4000, !j2.ok);
    }
    refreshTftp();
  } catch(e) { showBanner('TFTP/HFS 操作失败', 4000, true); }
};
// 运行中改端口：停了再按新端口起。等起的结果回来再提示——新端口被占用时起不来，不等的话
// 界面说「已切换」、后端其实停着。起不来就按「服务最后一次确认在听的端口」把服务起回来
let _hfsRestartBusy = false;   // 有一条「停了再起」的链在跑
let _hfsRestartWant = null;    // 在途时又改的那一次：{ port }
let _hfsRestartSafe = null;    // 这条链还在跑的期间：服务最后一次确认在听的端口（起失败按它起回来）
async function _hfsRestartOn(port, back) {
  // 任何时刻只跑一条链：两趟的停与起会交错，后端对「已在运行」一律回成功——后到的那趟会被告知
  // 「切换成功」，实际监听的是另一个端口。在途时又改的这一次排着，这条收尾了接着做。
  // 排队的那一次不带「退回端口」：调用方给的 back 是它提交那一刻的变量值，链在途时那已经是
  // 上一次的目标端口——它可能从没起来过，按它起回来会把服务卡在坏端口上
  if (_hfsRestartBusy) { _hfsRestartWant = { port }; return; }
  _hfsRestartBusy = true;
  _hfsRestartSafe = back;
  try {
    await _hfsRestartChain(port);
    while (_hfsRestartWant) {
      const want = _hfsRestartWant;
      _hfsRestartWant = null;
      await _hfsRestartChain(want.port);
    }
  } finally { _hfsRestartBusy = false; _hfsRestartSafe = null; }
}
async function _hfsRestartChain(port) {
  try {
    await fetch('/api/httpfile/stop', {method:'POST'});
    const r = await fetch('/api/httpfile/start', {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify({port})});
    const j = await r.json();
    if (!j || j.ok === false) throw new Error((j && j.msg) || '启动失败');
    showBanner('HFS 端口已切换为 ' + port);
    _hfsRestartSafe = port;   // 起来了：之后再起失败，按它起回来
  } catch (e) {
    // 排着的那一次才是用户现在要的端口：变量与界面不退回改之前的。服务先按最后一次确认在听的
    // 端口起回来，随后那一条链接着往用户要的端口切
    const stay = _hfsRestartWant;
    _httpFilePort = stay ? stay.port : _hfsRestartSafe;
    // 正在编辑就不动这一格（与状态刷新同一道判定）：重写会把输入框连同没敲完的端口一起清掉，
    // 失焦又把它当成一次提交。编辑自己收尾时显示的是变量里的现行值
    const cell = $('httpFilePort');
    if (!cell.dataset.editing) cell.textContent = ' : ' + _httpFilePort;   // 轮询在途时刷新会被跳过，这里先摆正
    await _hfsBackOn(_hfsRestartSafe, e, stay ? stay.port : 0);
  }
  refreshTftp();
}
// 按 back 把服务起回来。它在改之前就是在用的，起得回来就只剩一条「已退回」的提示（排着下一次
// 的时候说清楚还要接着切）；起不回来要说清楚服务已经停了
async function _hfsBackOn(back, why, next) {
  const reason = why && why.message ? why.message : why;
  let lost = '';
  try {
    const r = await fetch('/api/httpfile/start', {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify({port: back})});
    const j = await r.json();
    if (!j || j.ok === false) throw new Error((j && j.msg) || '启动失败');
  } catch (e2) {
    lost = '，按端口 ' + back + ' 重起也没起来（' + (e2 && e2.message ? e2.message : e2) + '）：文件服务已停，请重新启动';
  }
  showBanner('HFS 端口切换失败：' + reason +
    (lost || (next ? '，先退回 ' + back + '，接着改往 ' + next : '，已退回 ' + back)), 5000, true);
}
// 端口内联编辑（仿 _tftpInlineDirInput）：回车提交 / Esc 取消 / 失焦时按回车算（点到别处就算提交）
$('httpFilePort').addEventListener('click', e => {
  e.stopPropagation();
  const span = $('httpFilePort');
  if (span.dataset.editing) return;
  const old = String(span.textContent).replace(/\D+/g, '') || String(_httpFilePort);   // 显示是「 : 8081」，只取数字
  span.dataset.editing = '1';
  const input = document.createElement('input');
  input.type = 'text'; input.value = old;
  input.style.cssText = 'width:52px;font-family:var(--font-mono);font-size:10px;background:var(--bg-input,#111);border:1px solid var(--accent);border-radius:5px;padding:2px 4px;color:var(--fg);outline:none';
  span.textContent = '';
  span.appendChild(input);
  input.focus(); input.select();
  let done = false;
  const finish = (apply) => {
    if (done) return; done = true;
    delete span.dataset.editing;
    const v = input.value.trim();
    // 比的是变量里的现行端口，不是进编辑时显示的那个：编辑期间改端口的链可能已经失败退回，
    // 这时原样回车就是「再试一次」
    if (apply && v && v !== String(_httpFilePort)) {
      const n = parseInt(v, 10);
      if (n >= 1 && n <= 65535) {
        const prev = _httpFilePort;
        _httpFilePort = n;
        span.textContent = ' : ' + n;
        if (_tftpRunning) _hfsRestartOn(n, prev);  // 运行中改端口：只重启 HFS（TFTP 不受影响）
        else showBanner('HFS 端口已设为 ' + n + '，启动后生效');
        return;
      }
      showBanner('端口号无效（1-65535）', 4000, true);
    }
    // 显示回到变量里的现行端口，不是进编辑时看到的那个：编辑期间改端口的链可能已经失败退回了
    span.textContent = ' : ' + _httpFilePort;
  };
  input.addEventListener('keydown', ev => {
    ev.stopPropagation();
    if (ev.key === 'Enter') finish(true);
    else if (ev.key === 'Escape') finish(false);
  });
  input.addEventListener('blur', () => finish(true));
});
async function pickTftpDir() {
  // 原生目录对话框（pywebview js_api）。取消（空串）直接中止——不弹输入框
  try {
    if (window.pywebview && pywebview.api && pywebview.api.pick_dir) {
      let dir = await pywebview.api.pick_dir();
      // 防御：js bridge 序列化异常时可能拿到数组形态，归一化为字符串
      if (Array.isArray(dir)) dir = dir[0] || '';
      if (dir) return setTftpDir(dir);
      return;  // 用户取消对话框，什么都不做
    }
  } catch(e) {}
  // js bridge 不可用兜底：内联输入（WebView2 可能禁用 window.prompt，不能用）
  _tftpInlineDirInput();
}
function _tftpInlineDirInput() {
  // 内联路径输入：把路径 span 换成 input，回车提交 / Esc 取消 / 失焦中止
  const span = $('tftpDirPath');
  if (span.dataset.editing) return;
  const old = span.textContent === '选择目录…' ? '' : span.textContent;
  span.dataset.editing = '1';
  const input = document.createElement('input');
  input.type = 'text';
  input.value = old;
  input.style.cssText = 'width:100%;font-family:var(--font-mono);font-size:10px;background:var(--bg-input,#111);border:1px solid var(--accent);border-radius:5px;padding:4px 6px;color:var(--fg);outline:none';
  span.textContent = '';
  span.appendChild(input);
  input.focus(); input.select();
  let done = false;
  const finish = (apply) => {
    if (done) return; done = true;
    delete span.dataset.editing;
    const v = input.value.trim().replace(/^["']|["']$/g, '');  // 容忍手输时带引号
    span.textContent = apply && v ? v : (old || '选择目录…');
    if (apply && v) setTftpDir(v);
    else refreshTftp();  // 恢复原显示
  };
  input.addEventListener('keydown', e => {
    e.stopPropagation();
    if (e.key === 'Enter') finish(true);
    else if (e.key === 'Escape') finish(false);
  });
  input.addEventListener('blur', () => finish(true));
}
async function setTftpDir(dir) {
  try {
    const r = await fetch('/api/tftp/set_dir', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({root_dir: dir})});
    const j = await r.json();
    if (j.ok) { showBanner('TFTP 目录已切换: ' + dir); refreshTftp(); }
    else showBanner(j.err || '目录无效', 4000, true);
  } catch(e) { showBanner('设置目录失败', 4000, true); }
}
$('tftpPickDir').onclick = pickTftpDir;
$('tftpDirPath').onclick = pickTftpDir;
$('tftpTypeDir').onclick = _tftpInlineDirInput;  // 手动输入（支持 UNC/网络盘/任意路径）
refreshTftp();
// 传输进度刷新：空闲 2s 兜底，进行中 0.5s 抓进度。
// 关键：active 状态用 JS 变量从 status 响应记录，不查 DOM——传输刚启动时 DOM 还没
// 渲染出 active 项，查 DOM 会漏掉前 10s 进度（设备升完才显示结果的根因）。
// （用户实锤串口敲键 1s+）：空闲轮询加可见性门控——页面后台/面板收起
// 时停轮。TFTP 根在网络盘时每次 status 都是 30+ 次网络 stat，
// 慢轮询会占满浏览器同源 6 连接池，把串口按键 POST 挤成秒级排队。
// 进行中（_tftpActive）不受门控：进度必须跟。
// （用户实锤「TFTP/HFS 关了轮询还在跑」）：停机不 2s 轮询——启停/
// 切目录都有显式 refreshTftp，高频轮询只在运行中有意义。停机留 10s 慢速
// 哨兵（捕获 MCP/外部启停），三档频率：传输中 0.5s > 运行中 2s > 停机 10s。
setInterval(() => {
  if (!_tftpRunning || _tftpActive) return;      // 仅运行中且无传输
  if (document.hidden) return;
  const pane = $('tftpPane');
  if (pane && (pane.offsetHeight === 0 || pane.classList.contains('collapsed'))) return;   // 面板收起/折叠
  refreshTftp();
}, 2000);       // 运行中空闲
setInterval(() => {
  if (_tftpRunning || _tftpActive) return;       // 仅停机态
  if (document.hidden) return;
  refreshTftp();
}, 10000);      // 停机哨兵：外部/MCP 启停兜底
setInterval(() => { if (_tftpActive) refreshTftp(); }, 500);          // 进行中抓进度
