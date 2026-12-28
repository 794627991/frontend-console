// 设置页「终端设置」分区控制器（三段：终端 / 性能与窗口 / 快捷键）。
// 所有开关即时生效并持久化（不再有整页「保存」按钮）：字号热调并落盘、右键行为 / 选中复制
// 写 /api/theme 的 term_keys、无GPU 与关闭到托盘各自写自己的字段；快捷键是一张统一表，
// 点键位框进入录制 → 按新组合键 → 校验冲突后写盘并热应用。
import { _HK, connections, showBanner } from '../core/util.js';
import { applyFontSettings, termFontSize, uiZoom, rememberTermKeys } from '../core/theme.js';
import { toggleNoGpuMode } from '../core/skin.js';
import { NavJump } from '../editor/nav.js';
import { BOOST_OPTS, NAV_KEYS_DEF, HK_ROWS, HK_DEFS, hkFromEvent, fmtHk } from './settings-pure.js';
import { timeout } from '../core/timers.js';

const THEME_POST = { method: 'POST', headers: { 'Content-Type': 'application/json' } };

export function bindTermPane(pane) {
  const q = (id) => pane.querySelector('#' + id);
  const sig = new AbortController();
  const prevCleanup = pane.__cleanup;
  pane.__cleanup = () => { sig.abort(); if (typeof prevCleanup === 'function') prevCleanup(); };

  // ---- 字号：热调预览 + 落盘（写 term_keys 时带当前右键行为 / 选中复制，免得旧值盖回去）----
  let tk = { right_action: 'ctrl_menu', auto_copy: false, term_font_size: 13, ui_zoom: 100 };
  const fontVal = q('tkFontVal');
  const syncFont = () => { if (fontVal) fontVal.textContent = (termFontSize || 13) + ' px'; };
  const saveTermKeys = async (extra) => {
    try {
      const r = await fetch('/api/theme', Object.assign({}, THEME_POST, { body: JSON.stringify(extra) }));
      const j = await r.json();
      if (!j.ok) showBanner(j.err || '保存失败', 3000, true);
      return !!j.ok;
    } catch (e) { showBanner('保存失败：' + e, 3000, true); return false; }
  };
  const doFont = async (d) => {
    const fs = Math.max(10, Math.min(24, (termFontSize || 13) + d));
    if (fs === termFontSize) return;
    applyFontSettings(fs, uiZoom, false);
    syncFont();
    await saveTermKeys({ term_keys: Object.assign({}, tk, { term_font_size: fs, ui_zoom: uiZoom }) });
  };
  if (q('tkFontOut')) q('tkFontOut').onclick = () => doFont(-1);
  if (q('tkFontIn')) q('tkFontIn').onclick = () => doFont(1);
  if (q('tkFontReset')) q('tkFontReset').onclick = async () => {
    applyFontSettings(13, uiZoom, false); syncFont();
    await saveTermKeys({ term_keys: Object.assign({}, tk, { term_font_size: 13, ui_zoom: uiZoom }) });
  };
  syncFont();

  // ---- 右键行为：三选一分段，点即生效 + 落盘 + 已开终端热更新 ----
  const seg = q('tkRight');
  const syncSeg = () => {
    if (!seg) return;
    seg.querySelectorAll('button[data-v]').forEach((b) => b.classList.toggle('tk-seg-on', b.dataset.v === tk.right_action));
  };
  if (seg) {
    seg.querySelectorAll('button[data-v]').forEach((b) => {
      b.onclick = async () => {
        const v = b.dataset.v;
        if (v === tk.right_action) return;
        const next = Object.assign({}, tk, { right_action: v });
        if (!(await saveTermKeys({ term_keys: next }))) return;
        tk = next;
        rememberTermKeys({ right_action: v });
        Object.values(connections).forEach((c) => { if (c && c.termKeys) c.termKeys.right_action = v; });
        syncSeg();
      };
    });
  }

  // ---- 选中自动复制：开关即生效 + 落盘 ----
  const acBox = q('tkAutoCopy');
  if (acBox) acBox.onchange = async () => {
    const v = !!acBox.checked;
    const next = Object.assign({}, tk, { auto_copy: v });
    if (!(await saveTermKeys({ term_keys: next }))) { acBox.checked = !!tk.auto_copy; return; }
    tk = next;
    rememberTermKeys({ auto_copy: v });
    Object.values(connections).forEach((c) => { if (c && c.termKeys) c.termKeys.auto_copy = v; });
  };

  // ---- 关闭到托盘：POST close_to_tray ----
  const trayBox = q('tkCloseToTray');
  if (trayBox) trayBox.onchange = async () => {
    const v = !!trayBox.checked;
    if (!(await saveTermKeys({ close_to_tray: v }))) trayBox.checked = !v;
  };

  bindBoost(pane, sig);
  bindNoGpu(q('tkNoGpuToggle'));
  bindHotkeys(pane, q, sig);

  // 现值回填：分区已换掉（脱离）就不写
  fetch('/api/theme').then((r) => r.json()).then((j) => {
    if (!pane.isConnected || !j || !j.ok) return;
    if (j.term_keys) tk = j.term_keys;
    rememberTermKeys(tk);
    if (q('tkAutoCopy')) q('tkAutoCopy').checked = !!tk.auto_copy;
    if (trayBox) trayBox.checked = j.close_to_tray !== false;
    syncSeg();
    // 关掉托盘开关以外的回填在各自 bind 里做：这里只补全局跨段用的「当前值」
    pane.__themeReady = true;
  }).catch(() => {});
}

// ---- CPU 优先：三档分段 + 电源计划开关，POST 即时应用 ----
function bindBoost(pane, sig) {
  const row = pane.querySelector('#stBoostRow');
  const chk = pane.querySelector('#stBoostPower');
  if (!row || !chk) return;
  let cur = 'normal';
  const btns = {};
  const sync = () => Object.entries(btns).forEach(([lv, b]) => b.classList.toggle('tk-seg-on', lv === cur));
  const apply = async (level) => {
    cur = level; sync();
    try {
      const r = await fetch('/api/theme', Object.assign({}, THEME_POST, {
        body: JSON.stringify({ boost: { level: cur, power_plan: chk.checked } }) }));
      const ct = (r.headers.get('content-type') || '');
      if (!ct.includes('json')) {
        const t = await r.text();
        throw new Error('HTTP ' + r.status + (r.ok ? '，返回的是网页而非接口数据（代理 / 安全软件拦截？）'
          : '，接口不可用（exe 版本过旧？升级后再试）') + '：' + t.slice(0, 60));
      }
      const j = await r.json();
      const label = (BOOST_OPTS.find((x) => x[0] === cur) || [cur, cur])[1];
      showBanner(j.ok ? 'CPU 优先已应用：' + label : ('应用失败：' + (j.err || '')), 3000, !j.ok);
    } catch (e) { showBanner('应用失败: ' + e, 3000, true); }
  };
  BOOST_OPTS.forEach(([lv, label]) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'tk-seg-b';
    b.textContent = label;
    b.onclick = () => apply(lv);
    btns[lv] = b;
    row.appendChild(b);
  });
  chk.onchange = () => apply(cur);
  fetch('/api/theme').then((r) => r.json()).then((j) => {
    if (!pane.isConnected) return;
    if (j.boost && j.boost.level) cur = j.boost.level;
    if (j.boost) chk.checked = !!j.boost.power_plan;
    sync();
  }).catch(() => {});
  sync();
}

// ---- 无GPU 加速：开关即生效（toggleNoGpuMode 自己落盘）----
function bindNoGpu(box) {
  if (!box) return;
  const sync = () => { box.checked = document.documentElement.hasAttribute('data-nogpu'); };
  box.onchange = () => { toggleNoGpuMode(box.checked); sync(); };
  sync();
}

// ---- 快捷键：统一一张表。每行一个键位框，点一下进录制态 → 按新键 → 校验冲突 → 写盘 + 热应用 ----
function bindHotkeys(pane, q, sig) {
  const list = q('tkKeyList');
  if (!list) return;
  const NJ = NavJump || null;
  // 当前值：截图/搜索从 /api/theme 读，代码跳转从 NavJump（没有就默认）
  const keys = Object.assign({}, HK_DEFS, (NJ && NJ.getKeys ? NJ.getKeys() : {}));
  let recKey = null, recOnKey = null, recTimer = 0;
  const rowOf = (k) => list.querySelector('.tk-krow[data-hk="' + k + '"]');
  const lbl = (k) => (keys[k] ? fmtHk(keys[k]) : '未设置');
  const stopRec = () => {
    if (recOnKey) { document.removeEventListener('keydown', recOnKey, true); recOnKey = null; }
    if (recKey) { const r = rowOf(recKey); if (r) { r.classList.remove('tk-rec'); r.querySelector('[data-hkbtn]').textContent = lbl(recKey); } }
    if (recTimer) { clearTimeout(recTimer); recTimer = 0; }
    recKey = null;
  };
  const rowMap = {};
  HK_ROWS.forEach((r) => { const el = rowOf(r.k); if (el) rowMap[r.k] = el; });
  const conflicts = () => {
    const used = {};
    Object.keys(rowMap).forEach((k) => { const c = keys[k]; if (!c) return; (used[c] = used[c] || []).push(k); });
    const bad = {};
    Object.keys(used).forEach((c) => { if (used[c].length > 1) used[c].forEach((k) => { bad[k] = used[c].filter((x) => x !== k); }); });
    return bad;
  };
  const paint = () => {
    const bad = conflicts();
    Object.keys(rowMap).forEach((k) => {
      const row = rowMap[k];
      const btn = row.querySelector('[data-hkbtn]');
      if (btn) { btn.textContent = lbl(k); btn.classList.toggle('tk-rec', recKey === k); btn.title = keys[k] ? '点击后按新组合键' : '未设置'; }
      row.classList.toggle('tk-conflict', !!bad[k]);
      const c = row.querySelector('[data-hkconf]');
      if (c) c.textContent = bad[k] ? ('与「' + bad[k].map((x) => (HK_ROWS.find((h) => h.k === x) || {}).name || x).join('」「') + '」冲突') : '';
      const def = row.querySelector('[data-hkdef]');
      if (def) { def.disabled = keys[k] === HK_DEFS[k]; def.title = def.disabled ? '已是默认键位' : '恢复默认'; }
    });
    const filter = q('tkFilter');
    if (filter && filter.value.trim()) {
      const kw = filter.value.trim().toLowerCase();
      list.querySelectorAll('.tk-krow').forEach((el) => {
        const r = HK_ROWS.find((h) => h.k === el.dataset.hk) || {};
        const hit = (r.name || '').toLowerCase().includes(kw) || (r.desc || '').toLowerCase().includes(kw)
          || lbl(el.dataset.hk).toLowerCase().includes(kw);
        el.style.display = hit ? '' : 'none';
      });
      list.querySelectorAll('.tk-grp').forEach((g) => { g.style.display = ''; });
    } else {
      list.querySelectorAll('.tk-krow').forEach((el) => { el.style.display = ''; });
      list.querySelectorAll('.tk-grp').forEach((g) => { g.style.display = ''; });
    }
  };
  // 写盘 + 热应用：截图/搜索写各自字段；六个代码跳转键整组发 nav_keys（后端校验互不冲突）
  const commit = async (k, combo) => {
    const r = HK_ROWS.find((h) => h.k === k);
    if (!r) return false;
    try {
      if (k === 'snip' || k === 'docHk' || k === 'notesHk') {
        const field = k === 'snip' ? 'snip_hotkey' : r.field;
        const res = await fetch('/api/theme', Object.assign({}, THEME_POST, { body: JSON.stringify({ [field]: combo }) }));
        const j = await res.json();
        if (!j.ok) { showBanner(j.err || '快捷键无效', 3000, true); return false; }
        if (k === 'docHk' && _HK) _HK.docSearch = combo;
        if (k === 'notesHk' && _HK) _HK.notesSearch = combo;
        if (k === 'snip') showBanner(combo ? ('截图快捷键已应用：' + combo) : '截图快捷键已禁用');
        else showBanner('搜索快捷键已应用：' + combo + '（立即生效）');
        return true;
      }
      const nk = {};
      HK_ROWS.filter((h) => h.kind === 'nav').forEach((h) => { nk[h.k] = h.k === k ? combo : keys[h.k]; });
      const res = await fetch('/api/theme', Object.assign({}, THEME_POST, { body: JSON.stringify({ nav_keys: nk }) }));
      const j = await res.json();
      if (!j.ok) { showBanner(j.err || '快捷键无效', 3000, true); return false; }
      if (NJ && NJ.applyKeys) NJ.applyKeys(nk);
      showBanner('跳转快捷键已生效：' + fmtHk(combo), 3000);
      return true;
    } catch (e) { showBanner('保存失败：' + e, 3000, true); return false; }
  };
  const startRec = (k) => {
    if (recKey) stopRec();
    const r = rowOf(k);
    if (!r) return;
    recKey = k;
    r.classList.add('tk-rec');
    const btn = r.querySelector('[data-hkbtn]');
    if (btn) btn.textContent = '按下组合键…';
    recOnKey = async (e) => {
      if (!r.isConnected) { stopRec(); return; }
      e.preventDefault(); e.stopPropagation();
      const hr = HK_ROWS.find((h) => h.k === k);
      const res = hkFromEvent(e, hr.kind, k);
      if (res.cancel) { stopRec(); paint(); return; }
      if (res.ignore) return;
      if (res.hint) { if (btn) btn.textContent = res.hint; return; }
      if (res.banner) { showBanner(res.banner, 2600, true); paint(); return; }
      if (recOnKey) { document.removeEventListener('keydown', recOnKey, true); recOnKey = null; }
      const prev = keys[k];
      keys[k] = res.combo;
      if (recTimer) { clearTimeout(recTimer); recTimer = 0; }
      recKey = null;
      r.classList.remove('tk-rec');
      if (!(await commit(k, res.combo))) { keys[k] = prev; }
      paint();
    };
    document.addEventListener('keydown', recOnKey, true);
    // 录制 15 秒没按键自动取消（随分区销毁信号停）
    recTimer = timeout(() => { if (recKey === k) { stopRec(); paint(); showBanner('录制超时已取消', 2000); } }, 15000, sig.signal);
  };
  // 事件绑定：键位框点击进录制；✕ 清空（截图）；↺ 恢复默认
  list.querySelectorAll('[data-hkbtn]').forEach((b) => { b.onclick = () => startRec(b.dataset.hkbtn); });
  list.querySelectorAll('[data-hkclr]').forEach((b) => {
    b.onclick = async () => { const k = b.dataset.hkclr; const prev = keys[k]; keys[k] = ''; if (!(await commit(k, ''))) keys[k] = prev; paint(); };
  });
  list.querySelectorAll('[data-hkdef]').forEach((b) => {
    b.onclick = async () => {
      const k = b.dataset.hkdef;
      const def = HK_DEFS[k];
      if (keys[k] === def) return;
      const prev = keys[k]; keys[k] = def;
      if (!(await commit(k, def))) keys[k] = prev;
      paint();
    };
  });
  const filter = q('tkFilter');
  if (filter) filter.oninput = paint;
  // 现值：/api/theme 的 snip_hotkey、两条搜索热键与 nav_keys（NavJump 没加载出来时用 nav_keys）
  fetch('/api/theme').then((r) => r.json()).then((j) => {
    if (!pane.isConnected || !j || !j.ok) return;
    if (typeof j.snip_hotkey === 'string') keys.snip = j.snip_hotkey;
    if (typeof j.doc_search_hotkey === 'string' && j.doc_search_hotkey) keys.docHk = j.doc_search_hotkey;
    if (typeof j.notes_search_hotkey === 'string' && j.notes_search_hotkey) keys.notesHk = j.notes_search_hotkey;
    if (j.nav_keys && typeof j.nav_keys === 'object') {
      Object.keys(NAV_KEYS_DEF).forEach((k) => { if (j.nav_keys[k]) keys[k] = j.nav_keys[k]; });
    }
    paint();
  }).catch(() => { paint(); });
  paint();
}
