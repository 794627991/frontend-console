// TFTP/HFS 面板的控制器：状态仓库、轮询抓取、HFS 端口串行链、目录选择、高度记忆与折叠判定。
// 不拼 DOM 结构；React 组件在 tftp-panel.jsx，挂载与 DOM 接线在 tftp.js。
import { dragable } from '../core/drag.js';
import { createStore } from '../core/store.js';
import { interval, timeout } from '../core/timers.js';
import { raf } from '../core/raf.js';
import { $, showBanner } from '../core/util.js';
import { __webUiIsOwner } from './web-panel.js';
import { filesKey, fileView, transfersKey, transferView } from './tftp-pure.js';

let _tftpRunning = false;
let _httpFilePort = 8081;    // HFS 端口（:8081 span 可点击内联修改）
let _tftpTransfersKey = '';  // 传输区脏检查 key（含进度，进行中每拍都变——0.5 秒一拍）
let _tftpFilesKey = '';      // 文件区脏检查 key（只在文件集变化时变）
let _tftpActive = false;     // 有进行中传输（轮询频率切换，不查 DOM)
let _tftpPollBusy = false;   // 在飞守卫——上个请求没回来不发下一个（防挂起请求堆满连接池）
let _tftpResizer = null;     // initTftpResizer 的状态（折叠态归它管）

const tftpStore = createStore({
  running: false, httpPort: 8081, dirPath: '选择目录…', dirEditing: false, dirEditOld: '',
  portEditing: false, portEditOld: '', httpPortPending: false, transfersOpen: true, filesOpen: true, transfers: [], files: [],
});

function _secOpen(n) { try { return localStorage.getItem('tftpSec_' + n) !== '0'; } catch (e) { return true; } }

async function refreshTftp(live) {
  if (_tftpPollBusy) return;   // 实测：NFS 挂起时 2s 轮询可堆 49 个排队请求
  _tftpPollBusy = true;
  // 这一拍的请求共用一个 4s 超时信号——服务器/网络盘挂死时主动放弃，别占着连接池等
  const _sig = AbortSignal.timeout(REQ_TIMEOUT_MS);
  try {
    const r = await fetch('/api/tftp/status', { signal: _sig });
    const j = await r.json();
    if (!j.ok) return;
    if (live && !live()) return;   // 这一拍已作废（后面又有新的一拍 / 轮询停了）：不动仓库
    _tftpRunning = j.running;
    tftpStore.set({ running: !!j.running });
    // HFS 端口显示（自定义端口后跟随）
    try {
      const hr = await fetch('/api/httpfile/status', { signal: _sig });
      const hj = await hr.json();
      if (live && !live()) return;   // 第二个 await 期间拍已作废：后面的写仓库都不做
      // 服务在听：它实际在听的端口才是准的（外部启停也会改它）。停着：本地改过、还没生效的
      // 端口留着——后端报的是上一次用的，拿它盖回来就和点启动真正用的端口对不上。
      // 改端口的链在途时也不盖：那会儿后端报的是链动手之前的端口，盖回来端口格会先跳回
      // 旧值、等链收尾才变回去；链自己摆的才是这一格该显示的
      if (hj.ok && !tftpStore.get().portEditing && !_hfsRestartBusy) { if (hj.running || !tftpStore.get().httpPortPending) tftpStore.set({ httpPort: hj.port }); }
    } catch (e) {}
    if (j.root_dir && !tftpStore.get().dirEditing) tftpStore.set({ dirPath: j.root_dir });
    // 两个独立容器分别脏检查：传输区含进度（bytes 变化必须刷新进度条），
    // 文件区只在文件集变化时刷新。分区可折叠，折叠状态纳入脏检查 key。
    const transfers = j.transfers || [];
    // 记录有无进行中传输，供轮询频率切换（不查 DOM，避免冷启动漏掉前几秒进度）
    _tftpActive = transfers.some((t) => t.status !== 'done' && t.status !== 'error');
    const tOpen = _secOpen('transfers');
    const tKey = transfersKey(tOpen, transfers);
    if (tKey !== _tftpTransfersKey) {
      _tftpTransfersKey = tKey;
      tftpStore.set({ transfersOpen: tOpen, transfers: transfers.map(transferView) });
    }
    const files = j.files || [];
    const fOpen = _secOpen('files');
    const fKey = filesKey(fOpen, files);
    if (fKey !== _tftpFilesKey) {
      _tftpFilesKey = fKey;
      tftpStore.set({ filesOpen: fOpen, files: files.map(fileView) });
    }
  } catch (e) {} finally {
    _tftpPollBusy = false;
  }
}

// 分区标题点击折叠/展开（状态 localStorage 记忆）
function toggleSec(sec) {
  const key = 'tftpSec_' + sec;
  const open = _secOpen(sec);
  try { localStorage.setItem(key, open ? '0' : '1'); } catch (e) {}
  refreshTftp();
}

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

// 运行中改端口：停了再按新端口起。等起的结果回来再提示——新端口被占用时起不来，不等的话
// 界面说「已切换」、后端其实停着。起不来就按「服务最后一次确认在听的端口」把服务起回来
let _hfsRestartBusy = false;   // 有一条「停了再起」的链在跑
let _hfsRestartWant = null;    // 在途时又改的那一次：{ port }
let _hfsRestartSafe = null;    // 这条链还在跑的期间：服务最后一次确认在听的端口（起失败按它起回来）
let _hfsStopping = false;      // 停止开关的停止在途：这期间起头的链一出生就作废
let _hfsChainStop = false;     // 在途的链被停止开关作废：从下一步起不再起 HFS，收尾时把它停掉
// 控制器里一次性请求的超时（毫秒）：给 fetch 自己的超时信号，到点请求自己断，不用谁去清。
// 没有它，后端挂死时这条链永远停在「在途」——之后改端口只排队不执行，界面说切了、服务还在原端口
const REQ_TIMEOUT_MS = 4000;
async function _hfsRestartOn(port, back) {
  // 任何时刻只跑一条链：两趟的停与起会交错，后端对「已在运行」一律回成功——后到的那趟会被告知
  // 「切换成功」，实际监听的是另一个端口。在途时又改的这一次排着，这条收尾了接着做。
  // 排队的那一次不带「退回端口」：调用方给的 back 是它提交那一刻的变量值，链在途时那已经是
  // 上一次的目标端口——它可能从没起来过，按它起回来会把服务卡在坏端口上
  if (_hfsRestartBusy) { _hfsRestartWant = { port }; return; }
  _hfsRestartBusy = true;
  _hfsRestartSafe = back;
  _hfsChainStop = _hfsStopping;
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
    await fetch('/api/httpfile/stop', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS)});
    if (_hfsChainStop) return;   // 等停的这会儿开关要停服务：不起。收尾在 finally
    const r = await fetch('/api/httpfile/start', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS),
      headers:{'Content-Type':'application/json'}, body: JSON.stringify({port})});
    const j = await r.json();
    if (!j || j.ok === false) throw new Error((j && j.msg) || '启动失败');
    if (!_hfsChainStop) showBanner('HFS 端口已切换为 ' + port);
    _hfsRestartSafe = port;   // 起来了：之后再起失败，按它起回来
  } catch (e) {
    // 排着的那一次才是用户现在要的端口：变量与界面不退回改之前的。服务先按最后一次确认在听的
    // 端口起回来，随后那一条链接着往用户要的端口切
    const stay = _hfsRestartWant;
    _httpFilePort = stay ? stay.port : _hfsRestartSafe;
    // 正在编辑就不动这一格（与状态刷新同一道判定）：重写会把输入框连同没敲完的端口一起清掉，
    // 失焦又把它当成一次提交。编辑自己收尾时显示的是变量里的现行值
    if (!tftpStore.get().portEditing) tftpStore.set({ httpPort: _httpFilePort });   // 轮询在途时刷新会被跳过，这里先摆正
    await _hfsBackOn(_hfsRestartSafe, e, stay ? stay.port : 0);
  } finally {
    // 被停止开关作废的链自己收尾。开关的停与本链的起会交错——停接口要等服务循环退出，平均
    // 0.25 秒才回，本链的起完全可能排在它之后；不在最后补一个停，HFS 就被起回来而界面报「已停止」
    if (_hfsChainStop) {
      // 服务要停：本地这一格又成了「下次启动才生效」的端口——显示与后端脱钩，摆回本地值
      if (tftpStore.get().portEditing) tftpStore.set({ httpPortPending: true });
      else tftpStore.set({ httpPort: _httpFilePort, httpPortPending: true });
      // 这一个停发不出去也没什么可做的（开关自己的停多半也没发出去、由它报失败）；别让异常
      // 从这里冒成没人接的 Promise 拒绝
      await fetch('/api/httpfile/stop', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS)}).catch(() => {});
    }
    refreshTftp();
  }
}
// 按 back 把服务起回来。它在改之前就是在用的，起得回来就只剩一条「已退回」的提示（排着下一次
// 的时候说清楚还要接着切）；起不回来要说清楚服务已经停了
async function _hfsBackOn(back, why, next) {
  // 停止开关要停服务：不按原端口起回来、也不提示「已退回」——服务由链的收尾停掉，开关自己报「已停止」
  if (_hfsChainStop) return;
  // 请求超时断掉的错误没有中文缘由，说清楚是后端没响应
  const reason = !why ? '' : (why.name === 'TimeoutError' || why.name === 'AbortError')
    ? '后端没有响应' : (why.message ? why.message : why);
  let lost = '';
  try {
    const r = await fetch('/api/httpfile/start', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS),
      headers:{'Content-Type':'application/json'}, body: JSON.stringify({port: back})});
    const j = await r.json();
    if (!j || j.ok === false) throw new Error((j && j.msg) || '启动失败');
  } catch (e2) {
    lost = '，按端口 ' + back + ' 重起也没起来（' + (e2 && e2.message ? e2.message : e2) + '）：文件服务已停，请重新启动';
  }
  // 等起回来的这会儿开关要停服务：同上，不说「已退回」
  if (_hfsChainStop) return;
  showBanner('HFS 端口切换失败：' + reason +
    (lost || (next ? '，先退回 ' + back + '，接着改往 ' + next : '，已退回 ' + back)), 5000, true);
}
// 端口内联编辑（仿 _tftpInlineDirInput）：回车提交 / Esc 取消 / 失焦时按回车算（点到别处就算提交）
function startPortEdit(e) {
  if (e && e.stopPropagation) e.stopPropagation();
  const span = $('httpFilePort');
  if (!span || tftpStore.get().portEditing) return;
  const old = String(span.textContent).replace(/\D+/g, '') || String(_httpFilePort);   // 显示是「 : 8081」，只取数字
  tftpStore.set({ portEditing: true, portEditOld: old });
}
function finishPortEdit(apply, raw) {
  const st = tftpStore.get();
  if (!st.portEditing) return;
  tftpStore.set({ portEditing: false });
  const v = String(raw == null ? '' : raw).trim();
  // 比的是变量里的现行端口，不是进编辑时显示的那个：编辑期间改端口的链可能已经失败退回，
  // 这时原样回车就是「再试一次」
  if (apply && v && v !== String(_httpFilePort)) {
    // 只认 1 到 5 位数字。parseInt 太宽：「80.9」「1e3」「90.9.9」会被它静默截成别的合法端口
    const n = /^\d{1,5}$/.test(v) ? parseInt(v, 10) : NaN;
    if (n >= 1 && n <= 65535) {
      const prev = _httpFilePort;
      _httpFilePort = n;
      // 停着时改的端口要等下次启动才生效：记一笔，状态刷新才不拿后端上一次用的端口盖回来
      tftpStore.set({ httpPort: n, httpPortPending: !_tftpRunning });
      // 链里的失败（退回、提示）都是它自己收的；这里只兜住「不冒成没人接的拒绝」
      if (_tftpRunning) _hfsRestartOn(n, prev).catch(() => {});  // 运行中改端口：只重启 HFS（TFTP 不受影响）
      else showBanner('HFS 端口已设为 ' + n + '，启动后生效');
      return;
    }
    showBanner('端口号无效（1-65535）', 4000, true);
  }
  // 显示回到变量里的现行端口，不是进编辑时看到的那个：编辑期间改端口的链可能已经失败退回了
  tftpStore.set({ httpPort: _httpFilePort });
}

// 合并开关：TFTP + HFS 同启同停（目录共享；HFS 端口默认 8081，点 :8081 内联修改）
async function toggleTftp() {
  try {
    if (_tftpRunning) {
      // 停：两个服务都停。改端口的链是「停 → 起」——它的起要是落在下面的停之后，HFS 会被它
      // 起回来、这里却报「已停止」。先作废在途的链（它收尾时自己把 HFS 停掉）、丢下排着的
      // 那一次；停的在途期间起头的链一出生就作废
      _hfsStopping = true;
      _hfsChainStop = true;
      _hfsRestartWant = null;
      try {
        await fetch('/api/httpfile/stop', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS)});
        await fetch('/api/tftp/stop', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS)});
        showBanner('TFTP/HFS 已停止');
        // 停着时这一格显示的是下次启动要用的端口：运行中被后端报的实际端口盖过的，摆回本地值
        if (!tftpStore.get().portEditing && tftpStore.get().httpPortPending) tftpStore.set({ httpPort: _httpFilePort });
      } finally { _hfsStopping = false; }
    } else {
      // 起：先 TFTP（定目录），再 HFS（随目录 + 自定义端口）。HFS 用哪个端口在发请求前就定下：
      // 请求在途的这一会儿用户还能改端口，提示照着后来的值说就对不上真正起来的那个
      const port = _httpFilePort;
      const r1 = await fetch('/api/tftp/start', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS)});
      const j1 = await r1.json();
      if (!j1.ok) { showBanner(j1.msg || j1.err || 'TFTP 启动失败', 4000, true); refreshTftp(); return; }
      const r2 = await fetch('/api/httpfile/start', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS),
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({port})});
      const j2 = await r2.json();
      // 本地改过的端口这下真用上了：之后的显示照常跟后端走。没起来就不清——下次启动还会试它；
      // 起的在途时又改了端口也不清——真用上的是刚才那个，后来改的还得等下次启动
      if (j2.ok && _httpFilePort === port) tftpStore.set({ httpPortPending: false });
      showBanner(j2.ok ? `TFTP/HFS 已启动（HFS 端口 ${port}）` : (j2.msg || 'HFS 启动失败（TFTP 正常）'), j2.ok ? 3000 : 4000, !j2.ok);
    }
    refreshTftp();
  } catch(e) { showBanner('TFTP/HFS 操作失败', 4000, true); }
}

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
  // 内联路径输入：把路径 span 换成 input（组件按 dirEditing 渲染），回车提交 / Esc 取消 / 失焦按回车算（点到别处就算提交）
  const st = tftpStore.get();
  if (st.dirEditing) return;
  const old = st.dirPath === '选择目录…' ? '' : st.dirPath;
  tftpStore.set({ dirEditing: true, dirEditOld: old });
}
function finishDirEdit(apply, raw) {
  const st = tftpStore.get();
  if (!st.dirEditing) return;
  const old = st.dirEditOld;
  tftpStore.set({ dirEditing: false });
  const v = String(raw == null ? '' : raw).trim().replace(/^["']|["']$/g, '');  // 容忍手输时带引号
  tftpStore.set({ dirPath: apply && v ? v : (old || '选择目录…') });
  if (apply && v) setTftpDir(v);
  else refreshTftp();  // 恢复原显示
}
async function setTftpDir(dir) {
  try {
    const r = await fetch('/api/tftp/set_dir', {method:'POST', signal: AbortSignal.timeout(REQ_TIMEOUT_MS),
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({root_dir: dir})});
    const j = await r.json();
    if (j.ok) { showBanner('TFTP 目录已切换: ' + dir); refreshTftp(); }
    else showBanner(j.err || '目录无效', 4000, true);
  } catch(e) { showBanner('设置目录失败', 4000, true); }
}

// ---- 面板高度记忆 / 折叠 / 自愈（状态挂在 rs 上） ----
function _tftpPaneBounds(pane) {
  const parent = pane.parentElement;
  const avail = parent ? parent.clientHeight : window.innerHeight;
  // （用户实锤：修了多次仍未真正修复）父容器不可测（隐藏/尚未
  // 布局，clientHeight<=0）时返回 null——硬算会得出 [0,0] 把恢复
  // clamp 成 0px 钉死面板，且窗口不再 resize 就无人再救。恢复/重套用
  // 见到 null 一律跳过，等可测时再套
  if (avail <= 0) return null;
  const hi = Math.max(0, Math.min(window.innerHeight - 200, avail - 60));
  const lo = Math.max(0, Math.min(60, hi));
  return [lo, hi];
}
function _rsReadSaved(rs) {
  // 每次重套用前重读 localStorage——只读一次的话，首读撞上启动竞态
  //（存储暂空/读取异常被 catch 成 0）则整页 _savedH=0，所有兜底在
  // <60 早退永不再读，面板恒回 CSS 50%
  try { rs.savedH = parseInt(localStorage.getItem('tftpPaneH') || '', 10) || 0; }
  catch (e) {}
}
function _rsDefaultExpandH(rs) {
  if (rs.savedH >= 60) return rs.savedH;
  const b = _tftpPaneBounds(rs.pane);
  if (!b) return 300;
  return Math.max(b[0], Math.min(Math.round((rs.pane.parentElement.clientHeight) * 0.35), b[1]));
}
function _rsClampPaneH(rs, h) {
  const b = _tftpPaneBounds(rs.pane);
  return b ? Math.max(b[0], Math.min(h, b[1])) : null;
}
function _rsUploadSaved(rs, force) {
  // force=折叠态变更——必须落盘：从不拖高度的用户展开后面板跨启动不能
  // 自己又折叠回去；非 force 的纯高度路径维持 <60 守卫。
  if (!force && rs.savedH < 60 && !rs.collapsed) return;
  // owner 门（与 web_favs 上传口径一致——第二 UI 不写 config）
  if (__webUiIsOwner && !__webUiIsOwner()) return;
  clearTimeout(rs.uploadTimer);
  rs.uploadTimer = timeout(() => {
    try {
      const body = { tftp_pane_collapsed: rs.collapsed };
      if (rs.savedH >= 60) body.tftp_pane_h = rs.savedH;
      fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        signal: AbortSignal.timeout(REQ_TIMEOUT_MS),
        body: JSON.stringify(body) }).catch(() => {});
    } catch (e) {}
  }, 500);
}
function _rsApplySaved(rs) {
  if (rs.dragging) return;             // 拖拽进行中不干预（sweep/RO 让位）
  if (rs.collapsed) return;            // 折叠态高度交还 CSS，不套用
  _rsReadSaved(rs);
  const target = rs.savedH >= 60 ? rs.savedH : _rsDefaultExpandH(rs);
  const h = _rsClampPaneH(rs, target);
  if (h == null) return;               // 父容器不可测：等下一轮兜底
  if (rs.pane.style.height === h + 'px') return;   // 已套用幂等
  rs.pane.style.height = h + 'px';
  if (!rs.appliedLog) {
    rs.appliedLog = true;
    try { console.debug('[tftp-pane] 恢复高度', target, '->', h); } catch (e) {}
  }
}
function _rsSetCollapsed(rs, on, save) {
  rs.collapsed = !!on;
  if (rs.collapsed) {
    rs.pane.classList.add('collapsed');
    rs.pane.style.height = '';            // 高度交还 CSS（auto=标题栏）
  } else {
    rs.pane.classList.remove('collapsed');
    _rsApplySaved(rs);
  }
  if (save !== false) {
    try { localStorage.setItem('tftpPaneCollapsed', rs.collapsed ? '1' : '0'); } catch (e) {}
    _rsUploadSaved(rs, true);   // 折叠态变更强制落盘
  }
}
function _rsSaveDraggedH(rs) {
  if (rs.collapsed) {
    rs.collapsed = false;
    rs.pane.classList.remove('collapsed');
    try { localStorage.setItem('tftpPaneCollapsed', '0'); } catch (e) {}
  }
  try {
    // 保存侧加值域守卫——父容器异常压缩态下 offsetHeight 可能
    // 落到离谱小值，别把坏值写进记忆（<60 一律不存，保留旧值）
    const h = rs.pane.offsetHeight;
    if (h >= 60) {
      localStorage.setItem('tftpPaneH', h);
      rs.savedH = h;   // 同步内存值，resize 才有正确意图高度
      _rsUploadSaved(rs);   // 服务端持久化（跨启动端口变化不丢）
      try { console.debug('[tftp-pane] 记忆高度', h); } catch (e) {}
    }
  } catch (e) {}
}
function _rsSeedFromServer(rs) {
  // 主应用每次启动端口随机 → localStorage 按 origin（含端口）隔离 → 跨启动必空，
  // 拖好的高度重启必丢。持久化走服务端 config.json 通道：启动种子（服务端 → 本地），
  // 拖拽保存（本地 + 去抖上传）。两个请求都带超时：后端挂死时到点自断，不占着连接
  fetch('/api/theme', { signal: AbortSignal.timeout(REQ_TIMEOUT_MS) }).then((r) => r.json()).then((j) => {
    const srvH = parseInt(j && j.tftp_pane_h, 10) || 0;
    let curLocal = 0;
    try { curLocal = parseInt(localStorage.getItem('tftpPaneH') || '', 10) || 0; }
    catch (e) {}
    if (curLocal >= 60) {
      if (srvH !== curLocal) { rs.savedH = curLocal; _rsUploadSaved(rs); }
    } else if (srvH >= 60) {
      rs.savedH = srvH;
      try { localStorage.setItem('tftpPaneH', String(srvH)); } catch (e) {}
      _rsApplySaved(rs);
    }
    const srvC = !!(j && j.tftp_pane_collapsed);
    let curC = null;
    try { curC = localStorage.getItem('tftpPaneCollapsed'); } catch (e) {}
    if (curC === null) {
      try { localStorage.setItem('tftpPaneCollapsed', srvC ? '1' : '0'); } catch (e) {}
      if (srvC !== rs.collapsed) _rsSetCollapsed(rs, srvC, false);
    } else if ((curC === '1') !== srvC) {
      _rsUploadSaved(rs, true);   // 本地为准，回传对齐
    }
  }).catch(() => {});
}

function initTftpResizer(pane, resizer) {
  const rs = { pane, resizer, savedH: 0, dragging: false, collapsed: false, appliedLog: false, uploadTimer: 0 };
  try { rs.savedH = parseInt(localStorage.getItem('tftpPaneH') || '', 10) || 0; } catch (e) {}
  try { rs.collapsed = localStorage.getItem('tftpPaneCollapsed') === '1'; } catch (e) {}
  _tftpResizer = rs;
  _rsSetCollapsed(rs, rs.collapsed, false);   // 启动即套折叠态（如有）
  _rsApplySaved(rs);
  raf(() => _rsApplySaved(rs), undefined, 2);
  window.addEventListener('load', () => _rsApplySaved(rs));
  timeout(() => _rsApplySaved(rs), 300);
  timeout(() => _rsApplySaved(rs), 1200);
  // 慢扫尾——前 15s 每秒一次（覆盖所有晚就绪：存储/布局/最大化/侧栏沉淀），幂等无副作用。
  let sweepN = 0;
  const sweep = interval(() => {
    _rsApplySaved(rs);
    if (++sweepN >= 15) clearInterval(sweep);
  }, 1000);
  // ResizeObserver + window resize 都挂——父容器高度变化的所有路径
  //（侧栏拖宽/开合、启动布局沉淀、窗口最大化）都触发重套用。
  // 帧 + 定时器双发：窗口被遮挡时帧挂起，定时器兜底照跑
  let pending = false;
  const coalesced = () => {
    if (pending) return;
    pending = true;
    const run = () => { pending = false; _rsApplySaved(rs); };
    raf(run);
    timeout(run, 120);
  };
  window.addEventListener('resize', coalesced);
  try { new ResizeObserver(coalesced).observe(pane.parentElement || pane); } catch (e) {}
  _rsSeedFromServer(rs);
  tftpDrag(resizer, pane, {
    bounds: () => _tftpPaneBounds(pane),
    isCollapsed: () => rs.collapsed,
    setCollapsed: (on) => _rsSetCollapsed(rs, on),
    setDragging: (on) => { rs.dragging = on; if (on) resizer.classList.add('dragging'); else resizer.classList.remove('dragging'); },
    save: () => _rsSaveDraggedH(rs),
  });
  return rs;
}
function onHeadClick(e) {
  if (e && e.target && e.target.closest && e.target.closest('#tftpToggle, #httpFilePort')) return;
  if (_tftpResizer) _rsSetCollapsed(_tftpResizer, !_tftpResizer.collapsed);
}
const tftpRunning = () => _tftpRunning;
const tftpActive = () => _tftpActive;

export {
  tftpStore, refreshTftp, toggleSec, tftpDrag, _hfsRestartOn, _hfsRestartChain, _hfsBackOn,
  startPortEdit, finishPortEdit, toggleTftp, pickTftpDir, _tftpInlineDirInput, finishDirEdit, setTftpDir,
  _tftpPaneBounds, _rsApplySaved, _rsSetCollapsed, _rsSaveDraggedH, _rsSeedFromServer, _rsUploadSaved,
  _rsReadSaved, _rsDefaultExpandH, _rsClampPaneH, initTftpResizer, onHeadClick, tftpRunning, tftpActive,
};
