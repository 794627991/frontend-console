// ============================================================
// 文件对比查看器：Monaco DiffEditor（VSCode 同款双栏 diff 内核）
// 引擎零新增——vendor/monaco 的 editor.main 本就内置 createDiffEditor
// （对比 react-diff-viewer 等 GitHub 方案：那些要么底层也是 Monaco，
// 要么要引 React，重且离线打包麻烦；直接用现成内核最优）。
// tab 体系与编辑器/hex 同构：connections + switchTab + closeEditorTab。
// 入口：顶栏「🔀 对比」→ 左右两栏选择弹窗（点击/拖拽放文件）；
//       MCP 工具 compare_files（后端 /api/ai/compare_files → SSE open_diff）。
// 差异导航：IStandaloneDiffEditor.goToDiff('next'/'previous')——d.ts 公开 API
// （DiffEditorWidget 原型方法；别用 accessibleDiffViewer action——那是
// 无障碍朗读视图，不跳转视觉光标，按钮会无效）。
// 用户拍板「A->B 把A的改动同步到B上，然后保存不了！必须修复」：B（modified）
// 侧可改、可把 A 的改动同步过来（工具条「A→B 同步」），改完「保存 B」/ Ctrl+S
// 写回 B 原文件（编码 / BOM / 换行按读入时原样，expect_mtime 做磁盘 CAS）。
// ============================================================

// ---- 读取单份文件文本（复用编辑器后端 /api/ed/open，任意绝对路径）----
// 二进制判定：任一文件含 NUL 或解码替换符>5% 即视为二进制（hex-viewer 的
// 后缀白名单方案不适用——对比入口拿到的可能是任意路径）。
import { _monacoThemeName, monacoInit, monacoLangFor } from './monaco-bridge.js';
import { $, activePortId, connections, esc, notifyTask, notifyTaskDone, portList, showBanner, tabs,
  termArea } from '../core/util.js';
import { _edConfirm } from '../core/dialog.js';
import { _initTabDrag, addTabMenuItems, extendTabKind, switchTab, tabClose,
  tabDispose, tabKindApi } from '../core/tabs.js';
import { _recentAdd, refreshSidebar } from '../term/sidebar.js';
import { onUiAction } from '../core/sense.js';
import { hideCtxMenu } from '../core/ctx-menu.js';
import { ICO16 } from '../core/icons.js';
import { diffShellApi, newDiffStore, diffModeApi, diffPickStore } from './diff-viewer-state.js';
import './diff-viewer-view.js';
const _binCheckCache = new Map();
// 缓存封顶 512（路径→bool）——无上限时长跑每对比一个新文件永久 +1 条
function _binCheckRemember(p, v) {
  if (_binCheckCache.size >= 512) _binCheckCache.delete(_binCheckCache.keys().next().value);
  _binCheckCache.set(p, v);
}
async function _diffIsBinary(aPath, bPath) {
  const check = async (p) => {
    if (_binCheckCache.has(p)) return _binCheckCache.get(p);
    let bin = false;
    try {
      const r = await fetch('/api/read_text?q=' + encodeURIComponent(p));
      const j = await r.json();
      if (!j.ok) bin = true;          // 读失败（超限等）→ 交 hex diff 试
      else if (j.bin) bin = true;     // 服务端 NUL 探测权威标志
      // 旧后端兼容兜底：无 bin 标志时文本含 NUL 判二进制（新后端探测更准）
      else if (typeof j.text === 'string' && j.text.indexOf('\x00') >= 0) bin = true;
      // 别在客户端做"替换符>5%"启发式——GBK 等非 UTF-8 文本会被误判二进制
      // （用户实锤 run.bat GBK 中文）；编码探测在服务端（utf-8→gb18030→replace）
    } catch (_) { bin = true; }
    _binCheckRemember(p, bin);
    return bin;
  };
  return (await check(aPath)) || (await check(bPath));
}

// （用户需求：文本/二进制对比可选）检测为二进制时弹方式选择器。
// 返回 'text' | 'hex' | 'cancel'。弹窗壳由 diff-viewer-view.jsx 的 DiffModeBox 画，状态走 diffModeApi。
function _diffModeChoose(aPath, bPath) {
  return new Promise(resolve => {
    const aName = String(aPath).split(/[\\/]/).pop(), bName = String(bPath).split(/[\\/]/).pop();
    diffModeApi.open(`${aName} ↔ ${bName}`, resolve);
  });
}
async function _diffReadFile(path) {
  // files/<名>：编辑器内建目录文件，走 name 分支（files/ 目录随数据目录迁移，绝对路径会失效）
  if (path.startsWith('files/')) {
    const r = await fetch('/api/ed/open?name=' + encodeURIComponent(path.slice(6)));
    const j = await r.json();
    if (!j.ok) return { err: j.err || '读取失败' };
    return { name: j.name || path.slice(6), text: j.text, enc: j.used_enc || null,
             bom: !!j.has_bom, mtime: j.mtime == null ? null : j.mtime, realPath: null };
  }
  // 绝对路径先走编辑器同源端点：带回原编码 / BOM / mtime——保存回 B 要按原编码与 BOM 写回
  try {
    const r0 = await fetch('/api/ed/open?force=1&path=' + encodeURIComponent(path));
    const j0 = await r0.json();
    if (j0.ok && typeof j0.text === 'string') {
      return { name: j0.name || path.split(/[\\/]/).pop(), text: j0.text,
               enc: j0.used_enc || null, bom: !!j0.has_bom,
               mtime: j0.mtime == null ? null : j0.mtime, realPath: j0.path || path };
    }
  } catch (_) {}
  // 回退 read_text（日志库裸名 / 编辑器端点拒收的路径）：_resolve_log_path 两种路径都认
  const url = '/api/read_text?q=' + encodeURIComponent(path);
  let r = await fetch(url);
  let j = await r.json();
  if (!j.ok) return { err: j.err || '读取失败' };
  // （用户实锤：对比中文乱码、单独打开正常）read_text 按 UTF-8
  // replace 强解 GBK 文件→乱码。检测到替换符即换「单独打开」的同源端点
  // ed/open?force=1（编码探测链：utf-8 严格→GB 系无 FFFD 才采纳）；
  // read_text 自带探测时此分支不触发
  const bad = (j.text.match(/\uFFFD/g) || []).length;
  if (bad > 0) {
    try {
      const r2 = await fetch('/api/ed/open?force=1&path=' + encodeURIComponent(path));
      const j2 = await r2.json();
      if (j2.ok && typeof j2.text === 'string' &&
          (j2.text.match(/\uFFFD/g) || []).length < bad) {
        return { name: j2.name || j.name || path.split(/[\\/]/).pop(), text: j2.text,
                 enc: j2.used_enc || null, bom: !!j2.has_bom,
                 mtime: j2.mtime == null ? null : j2.mtime, realPath: j2.path || j.path || path };
      }
    } catch (_) {}
  }
  return { name: j.name || path.split(/[\\/]/).pop(), text: j.text, enc: j.enc || null,
           bom: false, mtime: null, realPath: j.path || path };
}

function _diffNormEol(s) { return String(s).replace(/\r\n/g, '\n'); }

// 读入时记录 B 侧原样信息：编码 / BOM / 换行由后端探测给出（read_text 回退
// 分支的 enc 同样来自后端；缺失时按 utf-8，写回编码由后端白名单把关）。
// utf-8(replace) 表示原字节无法无损解码（有替换符）：保存会被 _diffSave 拒绝，
// 不拿 FFFD 文本覆盖原文件
function _diffMetaOf(f) {
  const t = String(f.text || '');
  let eol = 'lf';
  if (t.indexOf('\r\n') >= 0) eol = 'crlf';
  else if (t.indexOf('\r') >= 0) eol = 'cr';
  return {
    norm: _diffNormEol(t), enc: f.enc || 'utf-8', bom: !!f.bom, eol,
    mtime: f.mtime == null ? null : f.mtime, realPath: f.realPath || null,
  };
}

// ---- A→B：把 A 的改动全部同步到 B 侧 ----
// 「A→B 同步」= 把 A 相对 B 的全部差异应用到 B：整段用 A 的原文替换 B 的 model
// （未改动处两边本就相同，等价于逐块应用）；走 executeEdits 保留撤销栈。
// 只改 model、不写盘——成脏态后由用户按「保存 B」/ Ctrl+S 走 _diffSave 写回磁盘。
// （逐处应用也可用 Monaco 自带的行号槽回退箭头，点哪处改哪处。）
function _diffSyncToB(conn) {
  if (!conn.diffEd) return;
  const m = conn.diffEd.getModel();
  const modEl = conn.diffEd.getModifiedEditor();
  const mod = modEl && modEl.getModel && modEl.getModel();
  if (!m || !m.original || !mod) return;
  let changes = null;
  try { changes = conn.diffEd.getLineChanges(); } catch (_) {}
  if (changes === null || changes === undefined) { showBanner('差异还在计算中，稍后再试', 2000); return; }
  if (!changes.length) { showBanner('两侧内容一致，没有可同步的改动', 2000); return; }
  const aText = m.original.getValue();
  try {
    const lc = Math.max(1, mod.getLineCount());
    modEl.executeEdits('diff-sync', [{
      range: { startLineNumber: 1, startColumn: 1, endLineNumber: lc, endColumn: mod.getLineMaxColumn(lc) },
      text: aText, forceMoveMarkers: true,
    }]);
  } catch (_) {
    // 兜底：编辑器不支持 executeEdits 时直接整套设值（结果等价）
    try { mod.setValue(aText); } catch (_) {}
  }
  _diffMarkDirty(conn);
  _diffUpdateInfo(conn);
  showBanner('已把 A 的改动同步到 B（尚未保存，点「保存 B」或 Ctrl+S 写回磁盘）', 3000);
}

async function _diffSyncOrSave(conn, act) {
  if (act === 'sync') {
    if (conn.dirty && !(await _edConfirm('B 已有未保存的修改，用 A 的内容全部覆盖？'))) return;
    if (connections[conn.portId] !== conn) return;
    _diffSyncToB(conn);
  } else {
    await _diffSave(conn);
  }
}

// ---- B 侧未保存标记：tab 标题前的 *、tab / 左栏列表的脏点 ----
function _diffMarkTab(conn) {
  const lbl = conn.tab.querySelector('.label');
  if (lbl) lbl.textContent = (conn.dirty ? '*' : '') + conn.meta.label;
  conn.tab.classList.toggle('dirty', !!conn.dirty);
  let item = null;
  try {
    item = portList.querySelector(`.port-item[data-port-id="${CSS.escape(conn.portId)}"]`);
  } catch (_) {
    const all = portList.querySelectorAll ? Array.from(portList.querySelectorAll('.port-item')) : [];
    item = all.find((x) => x.dataset && x.dataset.portId === conn.portId) || null;
  }
  if (!item) return;
  item.classList.toggle('dirty', !!conn.dirty);
  const name = item.querySelector('.name');
  if (name) name.textContent = (conn.dirty ? '*' : '') + conn.meta.label;
}

// 取 B 侧（modified）当前文本、统一 LF——保存写回与脏判定都按 LF 口径比。
// 取不到（编辑器已销毁 / 没有 model）返回 null：调用方不许拿空串当内容存盘
function _diffModifiedText(conn) {
  try {
    const m = conn.diffEd && conn.diffEd.getModel();
    if (!m || !m.modified || typeof m.modified.getValue !== 'function') return null;
    const eol = conn._monaco && conn._monaco.editor && conn._monaco.editor.EndOfLinePreference;
    return m.modified.getValue(eol ? eol.LF : 1);
  } catch (_) { return null; }
}

function _diffMarkDirty(conn) {
  if (!conn._bMeta) return;
  const cur = _diffModifiedText(conn);
  if (cur === null) return;
  const dirty = _diffNormEol(cur) !== conn._bMeta.norm;
  if (dirty === !!conn.dirty) return;
  conn.dirty = dirty;
  _diffMarkTab(conn);
  if (conn._diffStore) conn._diffStore.set({ dirty });
}

// ---- 保存 B：把 B 侧的修改（含 A→B 同步过去的改动）写回 B 原文件 ----
// 编码 / BOM / 换行按打开 B 时记录的写回；expect_mtime 做磁盘外部改动的 CAS。
// 保存失败不吞：清掉错误提示、保持脏态，内容还在内存里不会丢
// （用户拍板「A->B 把A的改动同步到B上，然后保存不了！必须修复」）
function _diffSaveBody(conn, curLF, force) {
  const b = conn._bMeta;
  const text = b.eol === 'crlf' ? curLF.replace(/\n/g, '\r\n')
    : b.eol === 'cr' ? curLF.replace(/\n/g, '\r') : curLF;
  if (conn.bPath.startsWith('files/')) {
    return { name: conn.bPath.slice(6), text, enc: b.enc || undefined, bom: !!b.bom,
             expect_mtime: (force || b.mtime == null) ? undefined : b.mtime };
  }
  return { path: b.realPath || conn.bPath, text, enc: b.enc || undefined, bom: !!b.bom,
           expect_mtime: (force || b.mtime == null) ? undefined : b.mtime };
}

function _diffSaveDone(conn, savedLF, mtime) {
  const b = conn._bMeta;
  b.norm = _diffNormEol(savedLF);
  if (mtime != null) b.mtime = mtime;
  // 保存往返期间又改了：基线追到已保存的内容，脏态按当前内容重新比（别硬清）
  const nowLF = _diffModifiedText(conn);
  conn.dirty = nowLF === null || _diffNormEol(nowLF) !== b.norm;
  _diffMarkTab(conn);
  if (conn._diffStore) conn._diffStore.set({ dirty: conn.dirty });
  _diffUpdateInfo(conn);
  showBanner('已保存 B：' + conn.bName, 1800);
}

async function _diffSave(conn, force) {
  if (!conn.diffEd || !conn._bMeta || conn._saving) return;
  if (connections[conn.portId] !== conn) return;   // tab 已关：不写盘
  if (String(conn._bMeta.enc || '').indexOf('(replace)') >= 0) {
    showBanner('B 文件含无法无损解码的字节（' + conn._bMeta.enc + '），保存会损坏原内容，已拒绝', 4500, true);
    return;
  }
  const curLF = _diffModifiedText(conn);
  if (curLF === null) { showBanner('读取 B 内容失败，未保存', 4000, true); return; }
  if (!force && _diffNormEol(curLF) === conn._bMeta.norm) {
    showBanner('B 没有修改', 1500);
    return;
  }
  const body = _diffSaveBody(conn, curLF, force);
  const metaAtSend = conn._bMeta;
  conn._saving = true;
  try {
    const r = await fetch('/api/ed/save', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json();
    if (connections[conn.portId] !== conn) return;
    if (conn._bMeta !== metaAtSend) return;   // 保存在途被互换/切侧：结果不落到新侧的元信息上
    if (r.status === 409 && j.conflict) {
      conn._saving = false;
      // force 之后再 409：不是「被改了」了（已按强制覆盖发），是文件没了/写不动——直接报错，别再弹确认
      if (force) { showBanner('保存失败：' + (j.err || '文件已不存在或被占用'), 4000, true); return; }
      const ok = await _edConfirm('B 文件「' + conn.bName + '」已被其他程序修改。仍要用当前内容覆盖？');
      if (ok && connections[conn.portId] === conn) await _diffSave(conn, true);
      return;
    }
    if (!j.ok) { showBanner('保存失败：' + (j.err || '未知错误'), 4000, true); return; }
    _diffSaveDone(conn, curLF, j.mtime);
  } catch (e) {
    showBanner('保存失败：' + (e && e.message ? e.message : e), 4000, true);
  } finally {
    conn._saving = false;
  }
}

// ---- 信息栏：A/B 文件名 + 差异行数（onDidUpdateDiff 后刷新）----
function _diffUpdateInfo(conn) {
  const s = conn._diffStat || { added: 0, removed: 0 };
  const total = conn._diffCount || 0;
  const txt = `A: ${conn.aName} ↔ B: ${conn.bName} · 共 ${total} 处差异 · +${s.added} 行 -${s.removed} 行`
    + (conn.dirty ? ' · B 已修改未保存' : '');
  if (conn._diffStore) { conn._diffStore.set({ info: txt }); return; }
  if (conn.infoEl) conn.infoEl.textContent = txt;
}

// ---- diff 计算完成 → 统计差异处数/行数，首次自动滚到第一处差异 ----
// 行数口径：行号区间长度（end-start+1；start=0 表示纯增/删，区间长 0）。
// 别按 originalContentDidChange 之类的"字段"判增删——ILineChange 没有这
// 字段（undefined 恒 false），统计会恒 +0 -0。
function _diffCountLines(conn, first) {
  try {
    const changes = conn.diffEd.getLineChanges() || [];
    let added = 0, removed = 0;
    for (const ch of changes) {
      const oCnt = ch.originalEndLineNumber > 0
        ? (ch.originalEndLineNumber - ch.originalStartLineNumber + 1) : 0;
      const mCnt = ch.modifiedEndLineNumber > 0
        ? (ch.modifiedEndLineNumber - ch.modifiedStartLineNumber + 1) : 0;
      added += mCnt;
      removed += oCnt;
    }
    conn._diffStat = { added, removed };
    conn._diffCount = changes.length;
    // 无差异明确告知（「对比中…」永不消失的教训：完成态必须可见）
    if (conn._diffStore) conn._diffStore.set({ same: changes.length === 0 });
    else if (conn.infoEl) conn.infoEl.classList.toggle('diff-same', changes.length === 0);
  } catch (_) {}
  _diffUpdateInfo(conn);
}

// ---- 切二进制对比 / 互换 A/B：B 有未保存修改时先确认（切换会关 tab 丢掉或换到 A 侧）----
// conn._saving 在途时不动（保存回来要按发送时的侧落元信息）
async function _diffToHex(conn) {
  if (conn._saving) { showBanner('B 正在保存，稍后再试', 2000); return; }
  if (conn.dirty && !(await _edConfirm('B 有未保存的修改，切换为二进制对比将丢弃这些修改。继续？'))) return;
  if (conn._saving) return;
  // 确认过了：清脏态再 tabClose——避免关闭链（closeEditorTab 的 conn.dirty 检查）再弹一次确认
  conn.dirty = false;
  // 切换二进制对比——同两文件重开 hex 对比（本 tab 关闭防重复）
  const a = conn.aPath, b = conn.bPath;
  tabClose(conn.portId);
  const _hx = tabKindApi('bindiff', 'viewer');   // 经类型扩展点
  if (_hx) _hx.build(a, b).catch((e) => showBanner('二进制对比打开失败：' + e, 4000, true));
}

async function _diffSwap(conn) {
  if (conn._saving) { showBanner('B 正在保存，稍后再试', 2000); return; }
  if (conn.dirty && !(await _edConfirm('B 有未保存的修改，互换后这些修改会变成 A 侧（基准、不可保存）。继续？'))) return;
  if (conn._saving) return;
  // 交换 A/B：互换 model + 路径/文件名/标题（BSP 常用：反转"正常 vs 异常"基准方向）
  const { original, modified } = conn.diffEd.getModel();
  conn.diffEd.setModel({ original: modified, modified: original });
  [conn.aPath, conn.bPath] = [conn.bPath, conn.aPath];
  [conn.aName, conn.bName] = [conn.bName, conn.aName];
  // 元信息随 model 一起换：B 侧的编码 / BOM / 换行 / mtime 基线跟着新 B 走
  [conn._aMeta, conn._bMeta] = [conn._bMeta, conn._aMeta];
  conn.meta.label = conn.aName === conn.bName ? `${conn.aName}（对比）` : `${conn.aName} ↔ ${conn.bName}`;
  _diffMarkTab(conn);
  _diffMarkDirty(conn);
  _diffUpdateInfo(conn);
}

// ---- 工具条动作分派（diff-viewer-view.jsx 的按钮都经这里）----
function _diffAction(conn, act) {
  if (act === 'tohex') {
    return _diffToHex(conn);
  }
  else if (act === 'swap') {
    return _diffSwap(conn);
  }
  else if (act === 'sync' || act === 'save') {
    return _diffSyncOrSave(conn, act);
  }
  else if (act === 'inline') {
    conn._inline = !conn._inline;
    conn.diffEd.updateOptions({ renderSideBySide: !conn._inline });
    conn._diffStore.set({ inline: conn._inline });
  }
  else if (act === 'wrap') {
    // 折行（全通道）：顶层 wordWrap+diffWordWrap + 两侧内嵌编辑器直接
    // updateOptions（内联视图时 vendor 强制 override=off，顶层选项够不着，
    // 只能直改内嵌）。两路都设，任何视图模式下都生效。
    conn._wrap = !conn._wrap;
    const w = conn._wrap ? 'on' : 'off';
    conn.diffEd.updateOptions({ wordWrap: w, diffWordWrap: w });
    conn.diffEd.getOriginalEditor().updateOptions({ wordWrap: w });
    conn.diffEd.getModifiedEditor().updateOptions({ wordWrap: w });
    conn._diffStore.set({ wrap: conn._wrap });
  }
  else if (act === 'collapse') {
    // 折叠未变化区域：hideUnchangedRegions 开关（VSCode 同款；diff 已计算才有意义）。
    // minimumLineCount 开时降为 1：默认 4 行连续未变才折，4~5 行的小文件
    // （BSP 单配置段对比）永远够不着阈值 → 按钮点了没反应的观感；降为 1
    // 单行未变也折，小文件立见效，大文件行为不变（默认关着，开了就要折）
    conn._collapse = !conn._collapse;
    conn.diffEd.updateOptions({
      hideUnchangedRegions: conn._collapse
        ? { enabled: true, minimumLineCount: 1, contextLineCount: 1, revealLineCount: 20 }
        : { enabled: false, minimumLineCount: 4, contextLineCount: 3, revealLineCount: 20 },
    });
    conn._diffStore.set({ collapse: conn._collapse });
  }
  else if (act === 'nav-prev' || act === 'nav-next') {
    // 差异导航：goToDiff 公开 API（d.ts 声明、DiffEditorWidget 原型实现）
    try {
      conn.diffEd.getModifiedEditor().focus();
      conn.diffEd.goToDiff(act === 'nav-next' ? 'next' : 'previous');
    } catch (_) {}
  }
}

// ---- 构建对比 tab：aPath/bPath 绝对路径 ----
// 复用打开：同 A/B 组合已开 → 直接切过去
async function buildDiffViewerTab(aPath, bPath, _forceText) {
  // 二进制分流（检测到二进制时用户可选——文本强制/二进制/取消）。
  // 二进制对比的入口经 tab 注册表的类型扩展点取用（hex-diff.js 挂在
  // bindiff 类型上）——两个查看器互为对方的切换目标，不直接互相 import。
  // 未登记就跳过分流（与 typeof 守卫同义）
  const _hx = tabKindApi('bindiff', 'viewer');
  if (!_forceText && _hx && await _diffIsBinary(aPath, bPath)) {
    const pick = await _diffModeChoose(aPath, bPath);
    if (pick === 'cancel') return null;
    if (pick === 'hex') return _hx.build(aPath, bPath);
    // 'text'：落穿到文本对比（强制）
  }
  for (const pid in connections) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === 'diff' &&
        ((c.aPath === aPath && c.bPath === bPath) || (c.aPath === bPath && c.bPath === aPath))) {
      switchTab(pid); return;
    }
  }
  // 任务型通知：文本对比读文件（两份并行），多任务并发各自一条冒泡
  const aName0 = aPath.split(/[\\/]/).pop(), bName0 = bPath.split(/[\\/]/).pop();
  const nid = notifyTask({type:'diff', title:'正在对比', detail:`${aName0} ↔ ${bName0}`});
  // 读取两份（并行）
  const [a, b] = await Promise.all([_diffReadFile(aPath), _diffReadFile(bPath)]);
  if (a.err) { notifyTaskDone(nid, {ok:false, title:'对比失败', detail:'A 文件读取：' + a.err, ms:6000}); return; }
  if (b.err) { notifyTaskDone(nid, {ok:false, title:'对比失败', detail:'B 文件读取：' + b.err, ms:6000}); return; }
  const aName = a.name, bName = b.name;
  const label = aName === bName ? `${aName}（对比）` : `${aName} ↔ ${bName}`;
  const portId = 'diff:' + aPath + '|' + bPath + ':' + Date.now();

  const tab = document.createElement('div');
  tab.className = 'tab';
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico"><svg width="14" height="14" viewBox="0 0 22 22" aria-hidden="true"><rect x="3" y="2" width="9" height="13" rx="2" fill="var(--accent)" opacity="0.35"/><rect x="10" y="7" width="9" height="13" rx="2" fill="var(--accent)" opacity="0.6"/></svg></span><span class="label">${esc(label)}</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => {
    if (e.target.classList.contains('close')) { e.stopPropagation(); tabClose(portId); return; }
    switchTab(portId);
  };

  const wrap = document.createElement('div');
  wrap.className = 'term-area';
  wrap.dataset.portId = portId;
  wrap.style.display = 'none';
  const es = termArea.querySelector('.empty-state');
  if (es) es.remove();
  tabs.insertBefore(tab, tabs.querySelector('.tab-bar-actions'));
  _initTabDrag(tab);
  termArea.appendChild(wrap);

  const conn = {
    portId,
    meta: { kind: 'diff', label },
    tab, wrap,
    aPath, bPath, aName, bName,
    holder: null,
    infoEl: null,
    diffEd: null,
    dirty: false,   // B 侧未保存修改（closeEditorTab 走 dirty 检查）
    _diffStat: { added: 0, removed: 0 }, _diffCount: 0, _firstDiffShown: false,
    _inline: false, _wrap: false, _collapse: false,
    // 两侧读入时的原样信息（编码 / BOM / 换行）：B 侧换名或交换后保存回写要按原样
    _aMeta: _diffMetaOf(a), _bMeta: _diffMetaOf(b), _monaco: null,
  };
  // 壳（工具条 / diff-holder）由 diff-viewer-view.jsx 渲染；命令式区 diff-holder 挂 Monaco DiffEditor
  conn._diffStore = newDiffStore();
  {
    const ctl = { action: (act) => _diffAction(conn, act) };
    try {
      const sh = diffShellApi.mount ? diffShellApi.mount(wrap, conn._diffStore, ctl) : null;
      if (!sh) throw new Error('[diff] 对比壳渲染层未挂载');
      conn._diffShell = sh;
    } catch (e) {
      // 挂壳失败：tab / wrap 已进 DOM，回滚掉，不留一个关不掉的空标签
      try { tab.remove(); } catch (_) {}
      try { wrap.remove(); } catch (_) {}
      if (es) { try { termArea.appendChild(es); } catch (_) {} }
      notifyTaskDone(nid, {ok:false, title:'对比失败', detail:String(e || '对比壳渲染层未挂载'), ms:6000});
      throw e;
    }
  }
  conn._shellUnmount = () => { const sh = conn._diffShell; if (sh) { try { sh.unmount(); } catch (_) {} } conn._diffShell = null; };
  conn.holder = wrap.querySelector('.diff-holder');
  connections[portId] = conn;

  // Monaco DiffEditor 实例化（vendor 引擎按需加载，首次有加载等待）
  let monaco;
  try {
    monaco = await monacoInit();
  } catch (e) {
    notifyTaskDone(nid, {ok:false, title:'对比失败', detail:'Monaco 加载失败：' + e, ms:6000});
    // 回收刚建的空 tab 走 tab 注册表（diff 类型的关闭链由 editor.js 登记）
    tabDispose(portId, conn);
    return;
  }
  conn._monaco = monaco;
  conn.diffEd = monaco.editor.createDiffEditor(conn.holder, {
    theme: _monacoThemeName(),
    automaticLayout: true,
    fontSize: 13,
    renderSideBySide: true,        // 默认并排双栏（内联可切）
    originalEditable: false,       // A 侧（基准）只读
    ignoreTrimWhitespace: false,   // 空白差异也标（排缩进错位有用）
    renderIndicators: true,
    scrollBeyondLastLine: false,
    wordWrap: 'off',
    diffWordWrap: 'off',
    unicodeHighlight: { ambiguousCharacters: false },   // 中文标点不标黄
    scrollbar: { verticalScrollbarSize: 10, horizontalScrollbarSize: 10 },
    padding: { top: 8 },
    // 未变化区域折叠：默认关（开着首屏只见小窗，小文件反别扭）；「折叠未变」按钮开
    hideUnchangedRegions: { enabled: false, minimumLineCount: 4, contextLineCount: 3, revealLineCount: 20 },
  });
  conn.diffEd.setModel({
    original: monaco.editor.createModel(a.text, monacoLangFor(aName)),
    modified: monaco.editor.createModel(b.text, monacoLangFor(bName)),
  });
  // B 侧改动（手改或 A→B 同步）→ 脏态随内容与读入基线比对（不按事件硬置脏，
  // 撤销回去自动变干净）
  try {
    conn.diffEd.getModifiedEditor().onDidChangeModelContent(() => {
      _diffMarkDirty(conn);
      _diffUpdateInfo(conn);
    });
  } catch (_) {}
  // diff 异步计算完成 → 统计 + 首次自动跳到第一处差异（用户开对比就是要看差异，
  // 落在最顶上还得自己翻——revealFirstDiff 官方 API，等 diff 算完直接落点）
  conn.diffEd.onDidUpdateDiff(() => {
    _diffCountLines(conn);
    if (!conn._firstDiffShown) {
      conn._firstDiffShown = true;
      try { conn.diffEd.revealFirstDiff(); } catch (_) {}
    }
  });

  // 键盘兜底：F7/Shift+F7 跳差异（焦点在工具栏时 Monaco 自带 keybinding 不触发）
  // 存 conn 由 _edCloseNow 统一摘除（匿名挂载钉死 conn + 脱离 wrap）
  conn._dvKey = e => {
    if (activePortId !== portId) return;
    if ((e.ctrlKey || e.metaKey) && e.key && e.key.toLowerCase() === 's') {
      e.preventDefault();
      _diffSave(conn);
      return;
    }
    if (e.key === 'F7') {
      e.preventDefault();
      try {
        conn.diffEd.getModifiedEditor().focus();
        conn.diffEd.goToDiff(e.shiftKey ? 'previous' : 'next');
      } catch (_) {}
    }
  };
  document.addEventListener('keydown', conn._dvKey);

  notifyTaskDone(nid, {ok:true, title:'对比已打开', detail:label});
  switchTab(portId);
  refreshSidebar();
  // 记入最近打开
  _recentAdd({
    type: 'file', key: 'diff:' + aPath + '|' + bPath, label,
    data: { kind: 'diff', a: aPath, b: bPath },
  });
  return conn;
}

// ============================================================
// 对比文件选择弹窗：左右两栏（A 基准 / B 对比），点击选文件或拖拽放入
// 两栏齐了 →「开始对比」可点。也支持只换一栏（从最近/日志库场景）。
// ============================================================
function _diffPickModal() {
  let m = $('diffPickModal');
  if (m) return m;
  m = document.createElement('div');
  m.className = 'modal';
  m.id = 'diffPickModal';
  document.body.appendChild(m);
  const st = { a: '', b: '' };   // 两栏的绝对路径
  m._st = st;                   // 拖拽落点填充走全局函数（openDroppedFile 转发）
  const sync = () => {
    diffPickStore.set({ a: st.a ? String(st.a).split(/[\\/]/).pop() : '', b: st.b ? String(st.b).split(/[\\/]/).pop() : '', hover: '' });
  };
  const pick = async side => {
    try {
      const path = await pywebview.api.pick_any();
      if (path && typeof path === 'string') { st[side] = path; sync(); }
    } catch (_) {
      showBanner('文件选择器暂不可用', 3000, true);
    }
  };
  let _hoverSide = null;
  // 拖放落点挂到本类型的扩展点，编辑器查表取用（编辑器不依赖对比查看器）。
  extendTabKind('diff', 'viewer', {
    pickDrop(path) {
      const side = _hoverSide || (st.a ? 'b' : 'a');
      st[side] = path;
      sync();
      return true;   // 已消费：openDroppedFile 不再打开文件
    },
  });
  const ctl = {
    pick: (side) => pick(side),
    rm: (side) => { st[side] = ''; sync(); },
    hover: (side) => { _hoverSide = side; diffPickStore.set({ hover: side }); },
    leave: (side) => { if (_hoverSide === side) _hoverSide = null; diffPickStore.set({ hover: '' }); },
    clear: () => { st.a = ''; st.b = ''; sync(); },
    close: () => m.classList.remove('show'),
    go: () => { m.classList.remove('show'); buildDiffViewerTab(st.a, st.b); },
  };
  const sh = diffShellApi.mountPick ? diffShellApi.mountPick(m, diffPickStore, ctl) : null;
  if (!sh) throw new Error('[diff] 对比选择弹窗渲染层未挂载');
  sync();
  return m;
}

// ---- 顶栏「🔀 对比」：弹左右两栏选择弹窗 ----
function openDiffPicker() {
  _diffPickModal().classList.add('show');
}

// 最近列表快捷打开分发（sidebar.js openRecentItem 调）
function openDiffFromRecent(data) {
  if (data && data.a && data.b) buildDiffViewerTab(data.a, data.b);
}

// ============================================================
// 打开文件 tab 右键快捷对比：「选择以进行对比」（记为 A）→
// 到另一文件 tab 右键「与选进行对比」（作 B）→ 直接开对比。
// 复用 search.js 的 #ctxMenu 元素与 .ctx-item/.ctx-sep 样式（UI 风格统一）。
// ============================================================
let _diffCtxA = null;   // 已「选择以进行对比」的文件（A）

// 各类文件 tab → 可对比的路径标识（files/<名> 或绝对路径）；非文件 tab 返回 null
function _diffCtxPathOf(pid) {
  const c = connections[pid];
  if (!c || !c.meta) return null;
  const k = c.meta.kind;
  if (k === 'editor' || k === 'note') {
    if (c.extPath) return c.extPath;
    if (c.onDisk && c.meta.label) return 'files/' + c.meta.label;
    return null;   // 未命名新建文件没有磁盘内容，无从对比
  }
  if (k === 'log' && c.meta.path) return c.meta.path;
  if (k === 'hex' && c.hexPath) return c.hexPath;
  return null;   // 终端/对比 tab 不参与
}

function _diffCtxNameOf(p) {
  return (p.startsWith('files/') ? p.slice(6) : p.split(/[\\/]/).pop());
}

// ---- 树右键对比入口（与 tab 右键共享 _diffCtxA 状态，两侧互通——
// 树上选 A、tab 上比，或反过来，都行）----
function diffPickSetA(path) {
  _diffCtxA = path;
  showBanner(`已选为对比 A（基准）：${_diffCtxNameOf(path)}。到另一文件上右键「与选进行对比」`, 4000);
}
function diffPickCompare(path) {
  if (!_diffCtxA || _diffCtxA === path) return false;
  const a = _diffCtxA;
  _diffCtxA = null;   // 用完即清（避免残留指向已删/已改文件）
  buildDiffViewerTab(a, path);
  return true;
}
function diffPickA() { return _diffCtxA; }

// 右键菜单主体（样式与终端右键菜单同源）
function _showDiffCtxMenu(x, y, pid) {
  const m = $('ctxMenu');
  const path = _diffCtxPathOf(pid);
  const name = path ? _diffCtxNameOf(path) : '';
  const isA = path && path === _diffCtxA;
  const noA = !_diffCtxA;
  const sameAsA = path && _diffCtxA && path === _diffCtxA;
  m.innerHTML = [
    `<div class="ctx-item${isA ? ' disabled' : ''}" data-act="pickA"><span class="ctx-ico">${ICO16.compare}</span>选择以进行对比${isA ? '（当前 A）' : ''}</div>`,
    `<div class="ctx-item${(noA || sameAsA) ? ' disabled' : ''}" data-act="pickB" title="${noA ? '先在另一文件上「选择以进行对比」' : ''}"><span class="ctx-ico">${ICO16.compare}</span>与选进行对比${noA ? '（未选 A）' : ''}</div>`,
  ].join('');
  m.style.display = 'block';
  const mw = m.offsetWidth, mh = m.offsetHeight;
  m.style.left = Math.min(x, window.innerWidth - mw - 4) + 'px';
  m.style.top = Math.min(y, window.innerHeight - mh - 4) + 'px';
  m.querySelectorAll('.ctx-item').forEach(it => {
    it.onclick = () => {
      hideCtxMenu();
      if (it.classList.contains('disabled')) return;
      if (it.dataset.act === 'pickA') {
        _diffCtxA = path;
        showBanner(`已选为对比 A（基准）：${name}。在另一文件上右键「与选进行对比」`, 4000);
      } else {
        const a = _diffCtxA;
        buildDiffViewerTab(a, path);
        _diffCtxA = null;   // 用完即清，下次重新选（避免残留指向已关文件）
      }
    };
  });
}

// 委托绑定：#tabs 上右键文件类 tab → 快捷对比菜单（终端 tab 右键不动——
// 终端是 Ctrl+右键菜单，普通右键留给 xterm 自身行为）
// 对比项已并入 util.js 的 tab 右键统一菜单（那边先注册先执行并打
// _tabMenuHandled 标记）——这里让位，防止两边都渲染 #ctxMenu 互相覆盖
document.getElementById('tabs').addEventListener('contextmenu', e => {
  if (e._tabMenuHandled) return;
  const tabEl = e.target.closest('.tab');
  if (!tabEl) return;
  const pid = tabEl.dataset.portId;
  if (!pid || !_diffCtxPathOf(pid)) return;
  e.preventDefault();
  _showDiffCtxMenu(e.clientX, e.clientY, pid);
});

// 左栏「打开」列表项右键 → 同一菜单（port-item 与 tab 是同一 conn 的两处入口）
document.getElementById('portList').addEventListener('contextmenu', e => {
  const item = e.target.closest('.port-item');
  if (!item) return;
  const pid = item.dataset.portId;
  if (!pid || !_diffCtxPathOf(pid)) return;
  e.preventDefault();
  _showDiffCtxMenu(e.clientX, e.clientY, pid);
});

// tab 右键菜单的对比项：在这里登记贡献项，由注册表统一收集
// （util.js 的统一菜单不反向依赖本文件）
addTabMenuItems(function (pid) {
  const diffPath = _diffCtxPathOf(pid);
  if (!diffPath) return [];
  const a = diffPickA();
  const isA = diffPath === a;
  return [
    { icon: ICO16.compare, label: '选择以进行对比' + (isA ? '（当前 A）' : ''),
      disabled: isA,
      action: () => diffPickSetA(diffPath) },
    { icon: ICO16.compare, label: '与选进行对比' + (!a ? '（未选 A）' : ''),
      disabled: !a || isA,
      action: () => diffPickCompare(diffPath) },
    { sep: true },
  ];
});

// 后端指令「开对比」的处理者登记到指令总线（core/sense.js）
onUiAction('open_diff', (it) => buildDiffViewerTab(it.a, it.b));

// 构建入口挂到本类型的扩展点（editor.js 经查表取用，不直接依赖本文件）。
// 必须在模块顶层登记（不能放进 _diffPickModal 之类延迟执行的函数）
extendTabKind('diff', 'viewer', {
  build(a, b, forceText) { return buildDiffViewerTab(a, b, forceText); },
});

// 对外表面改为 ES module 导出
export { _diffCtxNameOf, _diffCtxPathOf, buildDiffViewerTab, diffPickA, diffPickCompare, diffPickSetA, openDiffPicker };
