// 回放核心：全量行不拉到前端（G 级日志会几百 MB 内存 + 每次拖拽全量重建
// DOM 百万节点，直接卡死）。打开只拉元信息；播放按需分页拉行；拖拽
// 用 /api/replay_seek 二分定位行号；replayBody DOM 节点数设上限，超出裁掉
// 头部旧行——回放只看"最新输出"，裁头不影响体验却保住内存。
import { $, fmtTs } from '../core/util.js';
import { guard } from '../core/guard.js';
import { renderAnalyze } from './analyze.js';
import { renderCmdPane } from './cmd-lib.js';
let replayData = null, replayTimer = null, replayIdx = 0, replayStartTs = 0, replayBaseReal = 0;
let replayName = null, replayLoading = false, replayEOF = false;
let replayPaused = false;         // 暂停态。播放头 = replayStartTs，不随真实时间走。
let replaySpeedVal = 1;           // 当前生效倍速。onchange 触发时下拉框已是新值，
                                  // 播放头必须用旧速冻结后才能读新速，故独立存一份。
// 最新那一趟打开 / 定位才作数：等请求的这会儿面板关了、或者又开了别的日志，旧的那趟回来什么都不动
const replayReq = guard();
const REPLAY_DOM_MAX = 2000;      // replayBody 最大保留节点数
const REPLAY_PAGE = 2000;         // 单次分页拉取行数
async function openReplay(name) {
  const panel = $('replayPanel');
  const mine = replayReq.claim();
  $('replayTitle').textContent = '回放：' + name;
  stopReplay();
  replayName = name; replayIdx = 0; replayEOF = false;
  replayStartTs = 0; replayBaseReal = 0; replayPaused = false;
  replaySpeedVal = parseFloat($('replaySpeed').value) || 1;  // 跟随当前下拉框
  $('replayBody').innerHTML = '';
  $('replayInfo').textContent = '加载中…';
  panel.classList.add('show');
  const r = await fetch('/api/replay/' + encodeURIComponent(name));
  const j = await r.json();
  if (!replayReq.live(mine)) return;   // 面板已经关了：关掉时链还没起、停不了，这里不能再起
  if (!j.ok) { $('replayInfo').textContent = j.err || '加载失败'; return; }
  replayData = { first_ts: j.first_ts, last_ts: j.last_ts, total: j.total };
  replayStartTs = j.first_ts || 0;   // 元信息到手即定播放起点
  replayBaseReal = Date.now();
  const dur = j.dur || 0;
  $('replayTotal').textContent = fmtDur(dur);
  $('replayInfo').textContent = `${j.total} 行 · 时长 ${fmtDur(dur)}`;
  $('replaySeek').max = Math.max(1, Math.floor(dur));
  if (!j.total) { $('replayInfo').textContent = '空'; return; }
  playReplay();
}
function fmtDur(s){ const m=Math.floor(s/60), ss=Math.floor(s%60); return String(m).padStart(2,'0')+':'+String(ss).padStart(2,'0'); }
function _trimReplayDom() {
  const body = $('replayBody');
  while (body.childNodes.length > REPLAY_DOM_MAX) body.removeChild(body.firstChild);
}
function renderReplayLine(item) {
  const body = $('replayBody');
  const div = document.createElement('div');
  div.className = 'line tag-' + (item.tag||'text');
  const ts = document.createElement('span'); ts.className='ts'; ts.textContent = item.ts?fmtTs(item.ts):'';
  div.appendChild(ts);
  div.appendChild(document.createTextNode(item.text||''));
  body.appendChild(div);
  _trimReplayDom();
  body.scrollTop = body.scrollHeight;
}
// 分页拉取 replayIdx 起的行，渲染所有 ts <= 播放头的行并推进 replayIdx。
// 未到播放头的行不渲染也不推进（下次再拉同一页）——否则行会整页跳失。
async function _fetchReplayLines() {
  if (replayLoading || !replayName) return;
  replayLoading = true;
  try {
    const r = await fetch(`/api/replay_page?name=${encodeURIComponent(replayName)}&offset=${replayIdx}&limit=${REPLAY_PAGE}`);
    const j = await r.json();
    if (!j.ok) return;
    const total = j.total || 0;
    const lines = (j.lines || []).filter(l => (l.ts||0) > 0);  // 过滤脏行（ts=0）
    if (replayIdx + (j.lines||[]).length >= total) replayEOF = true;  // 本页已到文件尾
    const cur = replayCurTs();
    let shown = 0;
    for (const l of lines) {
      if (l.ts > cur) break;   // 未到播放头：停本页，保留 replayIdx 供下次重拉
      renderReplayLine(l);
      shown++;
    }
    replayIdx += shown;
  } catch(e) {} finally { replayLoading = false; }
}
// 冻结播放头到当前真实位置：以当前生效倍速把 elapsed 折算进 replayStartTs，
// 然后重置基准。换速/暂停/再播放前必须先调，否则播放头会向后跳（表现为
// 卡住一段时间不翻滚——replayIdx 已在前面，行 ts 全大于倒退后的播放头）。
function freezeReplayHead() {
  if (!replayData || !replayBaseReal) return;
  const elapsed = Date.now() - replayBaseReal;
  if (elapsed > 0) replayStartTs += elapsed * replaySpeedVal;
  replayBaseReal = Date.now();
}
function replayCurTs() {
  if (!replayData) return -1;
  if (replayPaused) return replayStartTs;  // 暂停时头冻结在 startTs，不吃真实时间
  return replayStartTs + (Date.now() - replayBaseReal) * replaySpeedVal;
}
function playReplay() {
  if (!replayData || replayTimer) return;
  const tick = () => {
    const cur = replayCurTs();
    if (cur >= replayData.last_ts && replayEOF) { stopReplay(); return; }
    $('replaySeek').value = Math.floor((cur - replayData.first_ts)/1000);
    $('replayTime').textContent = fmtDur((cur - replayData.first_ts)/1000);
    _fetchReplayLines();  // 内部防重入（replayLoading），未到播放头的行留待下帧
    replayTimer = requestAnimationFrame(tick);
  };
  replayTimer = requestAnimationFrame(tick);
}
function stopReplay() {
  freezeReplayHead();  // 暂停：冻结播放头在当前位置，恢复时不再倒退
  replayPaused = true;
  if (replayTimer) { cancelAnimationFrame(replayTimer); replayTimer = null; }
}
$('btnReplayPlay').onclick = () => {
  if (!replayData) return;
  if (replayPaused) {
    replayPaused = false;
    replayBaseReal = Date.now();  // 头已冻结在 startTs，重置基准从这继续
  }
  playReplay();
};
$('btnReplayPause').onclick = stopReplay;
$('btnReplayClose').onclick = () => {
  stopReplay();
  replayReq.revoke();   // 在途的打开 / 定位回来后不许再起链：链还没起，停不了它
  $('replayPanel').classList.remove('show');
};
$('replaySpeed').onchange = () => {
  freezeReplayHead();            // 先用旧速把播放头冻结在当前真实位置
  replaySpeedVal = parseFloat($('replaySpeed').value) || 1;  // 再切新速
  playReplay();                   // 已停则启动；播放中 rAF 循环自然用新速
};
// 拖拽进度条：input 只更新时间标签（廉价），change（松手）才真正 seek——
// 别在 oninput 里全量重建 DOM：G 级日志拖几下就卡死。
$('replaySeek').oninput = function() {
  $('replayTime').textContent = fmtDur(parseInt(this.value));
};
$('replaySeek').onchange = async function() {
  if (!replayName || !replayData) return;
  const mine = replayReq.claim();
  stopReplay();
  const v = parseInt(this.value);
  const target = (replayData.first_ts||0) + v*1000;
  $('replayBody').innerHTML = '';
  replayIdx = 0; replayEOF = false;
  // 二分定位目标行号，前端零扫描
  try {
    const r = await fetch(`/api/replay_seek?name=${encodeURIComponent(replayName)}&ts=${target}`);
    const j = await r.json();
    if (j.ok) replayIdx = j.row;
  } catch(e) {}
  if (!replayReq.live(mine)) return;   // 面板已经关了：回来再起链，会在藏着面板里把整个日志拉完
  replayStartTs = target;
  replayBaseReal = Date.now();
  replayPaused = false;
  $('replayTime').textContent = fmtDur(v);
  playReplay();
};

// ============================================================
// 右侧工具面板（搜索 / 感知 / 分析 / 命令）
// ============================================================
// 折叠态 =「面板 0 宽 + 标签栏右上角图标按钮」——完全让出横向空间。
// 展开入口 = #aiPanelBtn（折叠时显示）；折叠入口 = 面板头部的 › 按钮。
function _aiPanelSyncBtn() {
  const p = $('aiPanel'), b = $('aiPanelBtn');
  if (!p || !b) return;
  const col = p.classList.contains('collapsed');
  // 折叠且面板真在显示（harness tab 激活时 .hg-hide 整体隐藏，按钮也该藏）
  b.style.display = (col && !p.classList.contains('hg-hide')) ? '' : 'none';
}
// 面板宽度是 flex 项实宽变化，不会触发 window resize——xterm/日志/搜索分栏
// 都只监听 window resize，必须手动补一脚，否则折叠后终端仍按旧列宽换行。
function _aiPanelRefit() {
  const fire = () => { try { window.dispatchEvent(new Event('resize')); } catch (_) {} };
  requestAnimationFrame(fire);        // 过渡起点先适配一次
  setTimeout(fire, 340);              // 过渡（width .3s）结束后按最终宽度再适配
}
// （用户令「默认状态下终端助手收起」）：启动默认折叠；用户展开则记忆
// （localStorage ai_panel_open），下次启动跟随上次选择；无记录恒收起。
// 写点收口在 _aiPanelRemember（三处点击全走它）。
const _AI_PANEL_KEY = 'ai_panel_open';
function _aiPanelRemember(open) {
  try { localStorage.setItem(_AI_PANEL_KEY, open ? '1' : '0'); } catch (_) {}
}
$('aiToggle').onclick = () => {
  const p = $('aiPanel');
  p.classList.toggle('collapsed');
  $('aiToggle').textContent = p.classList.contains('collapsed') ? '‹' : '›';
  _aiPanelRemember(!p.classList.contains('collapsed'));
  _aiPanelSyncBtn();
  _aiPanelRefit();
};
// 标签栏图标：点击展开面板
$('aiPanelBtn').onclick = e => {
  e.stopPropagation();
  const p = $('aiPanel');
  p.classList.remove('collapsed');
  $('aiToggle').textContent = '›';
  _aiPanelRemember(true);
  _aiPanelSyncBtn();
  _aiPanelRefit();
};
// 折叠后点击图标重新展开
$('aiPanel').querySelector('.ai-icon').addEventListener('click', () => {
  const p = $('aiPanel');
  if (p.classList.contains('collapsed')) {
    p.classList.remove('collapsed');
    $('aiToggle').textContent = '›';
    _aiPanelRemember(true);
    _aiPanelSyncBtn();
    _aiPanelRefit();
  }
});
// 默认态：无「用户上次展开」记录 → 折叠起步（复用折叠链保按钮/-refit 同步）
(function () {
  let open = false;
  try { open = localStorage.getItem(_AI_PANEL_KEY) === '1'; } catch (_) {}
  if (!open) {
    $('aiPanel').classList.add('collapsed');
    $('aiToggle').textContent = '‹';
  }
  _aiPanelRemember(open);
  _aiPanelSyncBtn();
})();

// ---- 标签页切换 ----
document.querySelectorAll('.panel-tab').forEach(tab => {
  tab.onclick = () => {
    const pane = tab.dataset.pane;
    document.querySelectorAll('.panel-tab').forEach(t => t.classList.toggle('active', t === tab));
    document.querySelectorAll('.panel-tab-pane').forEach(p => p.classList.toggle('active', p.dataset.pane === pane));
    if (pane === 'analyze') renderAnalyze();
    if (pane === 'cmd') renderCmdPane();
  };
});

// ---- 搜索（xterm SearchAddon + decoration 高亮） ----
export { _aiPanelSyncBtn, openReplay };
