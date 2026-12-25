import { $, activePortId, connections, showBanner } from '../core/util.js';
import { cmdStore } from './term-assist-state.js';
import { cmdLibApi } from './cmd-lib-view.js';
let _cmdLibCache = null;     // 成功加载过的那一份；没加载成功过就是 null
let _cmdLibLoading = null;   // 在途的加载：来要的共用同一趟
let _cmdDragFrom = -1;   // 拖拽源索引（模块级：重渲染后旧闭包里的残留索引会错序保存）
async function loadCmdLib() {
  if (_cmdLibCache) return _cmdLibCache;
  // 失败不缓存：缓存了「空」，之后往里加一条再保存，就把磁盘上的整库盖掉了（用户实锤过）。
  // 这一次先给一份空的让界面画得出来，下一次来要重新拉
  if (!_cmdLibLoading) {
    _cmdLibLoading = (async () => {
      try {
        const r = await fetch('/api/cmd_lib');
        const j = await r.json();
        if (!r.ok || !j || j.ok === false || !Array.isArray(j.lib)) throw new Error('bad');
        _cmdLibCache = j.lib;
      } catch (e) { _cmdLibCache = null; }
      return _cmdLibCache || [];
    })();
    const done = () => { _cmdLibLoading = null; };
    _cmdLibLoading.then(done, done);
  }
  return _cmdLibLoading;
}
async function saveCmdLib(lib) {
  // 保存是拿加载到的那一份改了再整库覆盖。没成功加载过就保存，依据是失败时给的那份空的——
  // 存下去就是把磁盘上的整库盖掉
  if (!_cmdLibCache) {
    showBanner('命令库还没加载成功，这一次没有保存——请稍后重试', 5000, true);
    return false;
  }
  const prev = _cmdLibCache;
  _cmdLibCache = lib;          // 乐观更新（界面立即反映）
  try {
    const r = await fetch('/api/cmd_lib', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lib })
    });
    const j = await r.json().catch(() => ({}));
    // 后端对「清空/大幅删减」会 409 拒绝。必须如实报出来并把本地
    // 缓存回滚——否则界面显示删干净了、磁盘上其实没动，下次刷新又冒回来。
    if (!r.ok || j.ok === false) {
      _cmdLibCache = prev;
      showBanner(j.err || '命令库保存失败', 5000, true);
      return false;
    }
    if (Array.isArray(j.lib)) _cmdLibCache = j.lib;
    return true;
  } catch (e) {
    _cmdLibCache = prev;
    showBanner('命令库保存失败（网络）', 4000, true);
    return false;
  }
}
// 最近命令：按连接拉一次历史并写仓库。回来时活动连接已切走 → 丢掉旧结果、按当前连接
// 重拉一次（不重拉的话 recent 停在 null，最近命令区空着直到下一次触发）
function _cmdLoadRecent(port) {
  cmdLibApi.flush(() => cmdStore.set({ recent: null }));
  fetch('/api/history?port_id=' + encodeURIComponent(port))
    .then(r => r.json()).then(j => {
      if (activePortId !== port) {
        if (activePortId) _cmdLoadRecent(activePortId);
        else cmdLibApi.flush(() => cmdStore.set({ recent: false }));
        return;
      }
      const hist = j.history || [];
      const recent = hist.slice(-15).reverse();
      cmdLibApi.flush(() => cmdStore.set({ recent: recent.map(c => String(c)) }));
    }).catch(() => {
      if (activePortId !== port) {
        // 已切走：按当前连接重拉一次（与成功分支同构；切到空连接落「无活动连接」）
        if (activePortId) _cmdLoadRecent(activePortId);
        else cmdLibApi.flush(() => cmdStore.set({ recent: false }));
        return;
      }
      // 仍停在这一条连接：收敛为「暂无历史」，不留在 null 加载态
      cmdLibApi.flush(() => cmdStore.set({ recent: false }));
    });
}
async function renderCmdPane() {
  // 命令库（条目由 cmd-lib-view.jsx 渲染；这里只管数据与拖拽重排）
  const lib = await loadCmdLib();
  cmdLibApi.flush(() => cmdStore.set({ lib: lib.slice() }));
  // 最近命令
  if (activePortId) _cmdLoadRecent(activePortId);
  else cmdLibApi.flush(() => cmdStore.set({ recent: false }));
}
async function runCmdFromLib(i) {
  const lib = await loadCmdLib();
  if (lib[i]) sendCmd(lib[i].cmd);
}
// 渲染层按钮回调（cmd-lib-view.jsx 的 CmdLibrary / CmdRecent）
cmdLibApi.run = (i) => { runCmdFromLib(i); };
cmdLibApi.edit = async (i) => {
  const lib2 = await loadCmdLib();
  if (!lib2[i]) return;
  openCmdEditModal(i, lib2[i].name || '', lib2[i].cmd);
};
cmdLibApi.remove = async (i) => {
  const lib2 = await loadCmdLib(); lib2.splice(i, 1); await saveCmdLib(lib2); renderCmdPane();
};
cmdLibApi.resend = (cmd) => { sendCmd(cmd); };
// 拖拽排序（提交时按鼠标位置重排数组并保存）。渲染会重建条目，容器监听只绑一套。
cmdLibApi.dragStart = (i) => { _cmdDragFrom = i; cmdLibApi.flush(() => cmdStore.set({ dragFrom: i })); };
cmdLibApi.dragEnd = () => { _cmdDragFrom = -1; cmdLibApi.flush(() => cmdStore.set({ dragFrom: -1, dropIdx: -1, dropAfter: false })); };
cmdLibApi.drop = async (dragFrom, toIdx, before) => {
  const old = await loadCmdLib();
  if (dragFrom < 0 || dragFrom >= old.length || toIdx < 0) { _cmdDragFrom = -1; return; }
  if (dragFrom === toIdx) { _cmdDragFrom = -1; renderCmdPane(); return; }
  const [moved] = old.splice(dragFrom, 1);
  if (!moved) { _cmdDragFrom = -1; renderCmdPane(); return; }
  // 目标前半 → 插它前；后半 → 插它后。dragFrom < toIdx 时目标条目移除后前移一位，需修正
  let insertAt = toIdx + (before ? 0 : 1);
  if (dragFrom < toIdx) insertAt -= 1;
  old.splice(insertAt, 0, moved);
  await saveCmdLib(old);
  _cmdDragFrom = -1;
  renderCmdPane();
};
// 命令库列表的拖拽监听（绑在 #cmdLibrary 上，只绑一套）：dragover 只标落点，drop 才重排
(function _cmdBindLibDrag() {
  const libEl = $('cmdLibrary');
  if (!libEl || libEl._cmdDragBound) return;
  libEl._cmdDragBound = true;
  libEl.addEventListener('dragstart', e => {
    const item = e.target && e.target.closest ? e.target.closest('.cmd-item') : null;
    if (!item || !libEl.contains(item)) return;
    const i = parseInt(item.dataset.i, 10);
    if (!(i >= 0)) return;
    if (e.dataTransfer) { e.dataTransfer.effectAllowed = 'move'; try { e.dataTransfer.setData('text/plain', String(i)); } catch (_) {} }
    cmdLibApi.dragStart(i);
  });
  libEl.addEventListener('dragend', () => { cmdLibApi.dragEnd(); });
  libEl.addEventListener('dragover', e => {
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
    const items = Array.from(libEl.querySelectorAll('.cmd-item'));
    let idx = -1, after = false;
    for (let i = 0; i < items.length; i++) {
      if (i === _cmdDragFrom) continue;        // 悬停自身不算落点
      const r = items[i].getBoundingClientRect();
      if (e.clientY >= r.top && e.clientY <= r.bottom) { idx = i; after = e.clientY >= r.top + r.height / 2; break; }
    }
    cmdLibApi.flush(() => cmdStore.set({ dropIdx: idx, dropAfter: after }));
  });
  libEl.addEventListener('dragleave', e => {
    if (!libEl.contains(e.relatedTarget)) cmdLibApi.flush(() => cmdStore.set({ dropIdx: -1, dropAfter: false }));
  });
  libEl.addEventListener('drop', e => {
    e.preventDefault();
    const from = _cmdDragFrom;
    const items = Array.from(libEl.querySelectorAll('.cmd-item'));
    let toIdx = -1, before = false;
    for (let i = 0; i < items.length; i++) {
      if (i === from) continue;
      const r = items[i].getBoundingClientRect();
      if (e.clientY >= r.top && e.clientY <= r.bottom) { toIdx = i; before = e.clientY < r.top + r.height / 2; break; }
    }
    cmdLibApi.flush(() => cmdStore.set({ dragFrom: -1, dropIdx: -1, dropAfter: false }));
    if (from < 0 || toIdx < 0) { _cmdDragFrom = -1; return; }
    cmdLibApi.drop(from, toIdx, before);
  });
})();
// 命令编辑模态框：名称+命令都可改
let _cmdEditIndex = -1;
function openCmdEditModal(i, name, cmd) {
  _cmdEditIndex = i;
  $('cmdEditName').value = name || '';
  $('cmdEditCmd').value = cmd || '';
  $('cmdEditModal').classList.add('show');
  setTimeout(() => $('cmdEditName').focus(), 50);
}
function closeCmdEditModal() { $('cmdEditModal').classList.remove('show'); _cmdEditIndex = -1; }
$('cmdEditClose').onclick = closeCmdEditModal;
$('cmdEditCancel').onclick = closeCmdEditModal;
$('cmdEditModal').onclick = (e) => { if (e.target === $('cmdEditModal')) closeCmdEditModal(); };
$('cmdEditSave').onclick = async () => {
  const name = $('cmdEditName').value.trim();
  const cmd = $('cmdEditCmd').value.trim();
  if (!cmd) { closeCmdEditModal(); return; }  // 命令不能为空
  const lib = await loadCmdLib();
  if (_cmdEditIndex < 0 || !lib[_cmdEditIndex]) { closeCmdEditModal(); return; }
  lib[_cmdEditIndex].name = name;
  lib[_cmdEditIndex].cmd = cmd;
  if (!(await saveCmdLib(lib))) return;   // 没存上：编辑框留着，改过的还在里面
  closeCmdEditModal();
  renderCmdPane();
};
$('cmdEditCmd').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('cmdEditSave').click(); });
$('cmdEditName').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('cmdEditCmd').focus(); });
function sendCmd(cmd) {
  if (!activePortId) { showBanner('无活动连接', 3000, true); return; }
  fetch('/api/send', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ port_id: activePortId, cmd }) });
  showBanner('已发送：' + cmd);
  // （用户实锤「点命令库发送后焦点被右侧面板占据，必须手点回
  // 终端才能输入」）：发送完把焦点还给活动终端的 xterm——继续敲命令不用
  // 再点一次窗口。非终端 tab（harness 等）无 term，静默跳过
  const conn = connections[activePortId];
  if (conn && conn.term) { try { conn.term.focus(); } catch (_) {} }
}
// 往库里加一条（命令内容已经有了就只改名）。存没存上由调用方看返回值
async function addCmdToLib(name, cmd) {
  const lib = await loadCmdLib();
  const exist = lib.findIndex(c => c.cmd === cmd);
  if (exist >= 0) { lib[exist].name = name || lib[exist].name; }
  else { lib.push({ name, cmd }); }
  return saveCmdLib(lib);
}
$('cmdAddBtn').onclick = async () => {
  const name = $('cmdAddName').value.trim();
  const cmd = $('cmdAddInput').value.trim();
  if (!cmd) return;
  if (!(await addCmdToLib(name, cmd))) return;   // 没存上：输入留着，不用重打
  $('cmdAddName').value = '';
  $('cmdAddInput').value = '';
  renderCmdPane();
};
$('cmdAddInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('cmdAddBtn').click(); });
$('cmdAddName').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('cmdAddInput').focus(); });

// 命令库 sheet 切换
document.querySelectorAll('.cmd-sheet-tab').forEach(tab => {
  tab.onclick = () => {
    const sheet = tab.dataset.sheet;
    document.querySelectorAll('.cmd-sheet-tab').forEach(t => t.classList.toggle('active', t === tab));
    document.querySelectorAll('.cmd-sheet-pane').forEach(p => p.classList.toggle('active', p.dataset.sheet === sheet));
    if (sheet === 'recent') renderCmdPane();  // 切到最近命令时刷新
  };
});

// ============================================================
// 日志查看 tab（G 级虚拟列表 + 底部查找分栏）
// ============================================================
// 复用 connections[port_id] 模型，kind='log'。每个日志 tab 独立 logState。
// 虚拟列表算法不变：inner 钳制 MAX_SCROLL_H 突破 Chrome 33.5M 上限，viewport 跟随 scrollTop 平移。
export { renderCmdPane, sendCmd };
