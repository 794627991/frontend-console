// 设置页「终端设置」分区控制器：字号、右键行为、自动复制、截图/搜索快捷键录制 /
// CPU 优先（boost）/ 无GPU加速 / 代码跳转快捷键（NavJump）。React 只画静态骨架，
// 本模块绑定事件、读写接口、刷新动态区。
import { ICO16 } from '../core/icons.js';
import { _HK, connections, showBanner } from '../core/util.js';
import { applyFontSettings, termFontSize, uiZoom } from '../core/theme.js';
import { toggleNoGpuMode } from '../core/skin.js';
import { NavJump } from '../editor/nav.js';
import { BOOST_OPTS, NAV_KEYS_DEF, NAV_KEYS_ORDER, NAV_KEYS_NAMES, hkFromEvent } from './settings-pure.js';
import { timeout } from '../core/timers.js';

const THEME_POST = { method: 'POST', headers: { 'Content-Type': 'application/json' } };
const NAMES = NAV_KEYS_NAMES;

export function bindTermPane(pane) {
  let tk = { right_action: 'ctrl_menu', auto_copy: false, term_font_size: 13, ui_zoom: 100 };
  let closeToTray = true, snipHk = 'ctrl+alt+a', docHk = 'ctrl+f', notesHk = 'ctrl+alt+f';
  const fontVal = pane.querySelector('#tkFontVal');
  const syncFont = () => { if (fontVal) fontVal.textContent = (termFontSize || 13) + ' px'; };
  const doFont = (d) => {
    const fs = Math.max(10, Math.min(24, (termFontSize || 13) + d));
    if (fs === termFontSize) return;
    applyFontSettings(fs, uiZoom, false);   // 先热调预览（保存时才持久化）
    syncFont();
  };
  const q = (id) => pane.querySelector('#' + id);
  if (q('tkFontOut')) q('tkFontOut').onclick = () => doFont(-1);
  if (q('tkFontIn')) q('tkFontIn').onclick = () => doFont(1);
  if (q('tkFontReset')) q('tkFontReset').onclick = () => { applyFontSettings(13, uiZoom, false); syncFont(); };
  syncFont();

  const saveBtn = q('tkSave');
  // 回填完成前不许保存：否则接口慢/失败时会把默认值（右键行为、自动复制、托盘）写回覆盖真实配置
  let loaded = false;
  if (saveBtn) saveBtn.disabled = true;
  if (saveBtn) saveBtn.onclick = async () => {
    if (!loaded) return;
    const ra = pane.querySelector('input[name="tkRight"]:checked');
    const ac = q('tkAutoCopy').checked;
    const ct = q('tkCloseToTray').checked;
    try {
      const body = { term_keys: { right_action: ra ? ra.value : 'ctrl_menu', auto_copy: ac,
        term_font_size: termFontSize, ui_zoom: uiZoom }, close_to_tray: ct };
      await fetch('/api/theme', Object.assign({}, THEME_POST, { body: JSON.stringify(body) }));
      // 已开终端连接的配置热更新（下次 contextmenu 读 conn.termKeys）
      Object.values(connections).forEach(c => {
        if (c.termKeys) { c.termKeys.right_action = ra ? ra.value : 'ctrl_menu'; c.termKeys.auto_copy = ac; }
      });
      showBanner('终端设置已保存');
    } catch (e) { showBanner('保存失败：' + e, 3000, true); }
  };

  // 录制式输入框通用：点输入框 → 按组合键 → 校验 → 调 onCombo(combo)；Esc / 失焦还原
  function bindRecord(inp, kind, getCur, setCur, onCombo) {
    if (!inp) return;
    let rec = false;
    const setRec = (on) => {
      rec = on;
      inp.placeholder = on ? '按下组合键…（Esc 取消）' : '点击录制按键…';
      inp.style.borderColor = on ? 'var(--accent, #4a9eff)' : 'var(--border)';
    };
    inp.value = getCur();
    inp.addEventListener('click', () => { if (rec) return; inp.value = ''; setRec(true); inp.focus(); });
    inp.addEventListener('keydown', (e) => {
      e.preventDefault(); e.stopPropagation();
      const r = hkFromEvent(e, kind);
      if (r.cancel) { inp.value = getCur(); setRec(false); return; }
      if (r.ignore) return;
      if (r.hint) { inp.value = ''; inp.placeholder = r.hint; return; }
      if (r.banner) { showBanner(r.banner, 2600, true); return; }
      inp.value = r.combo;
      setRec(false);
      onCombo(r.combo);
    });
    inp.addEventListener('blur', () => { if (rec) { inp.value = getCur(); setRec(false); } });
  }

  // 截图快捷键：成功才落盘
  const _hkApply = async (val) => {
    const inp = q('snipHk');
    try {
      const r = await fetch('/api/theme', Object.assign({}, THEME_POST, { body: JSON.stringify({ snip_hotkey: val }) }));
      const j = await r.json();
      if (j.ok) { snipHk = val; showBanner(val ? `截图快捷键已应用：${val}` : '截图快捷键已禁用'); }
      else { showBanner(j.err || '快捷键无效', 3000, true); if (inp) inp.value = snipHk; }
    } catch (e) { showBanner('应用失败：' + e, 3000, true); if (inp) inp.value = snipHk; }
  };
  bindRecord(q('snipHk'), 'snip', () => snipHk, (v) => { snipHk = v; }, _hkApply);
  const hkClear = q('snipHkClear');
  if (hkClear) hkClear.onclick = () => { snipHk = ''; const i = q('snipHk'); if (i) i.value = ''; _hkApply(''); };

  // 可配置搜索快捷键：POST /api/theme，热更新 _HK（消费端 hkMatch 即时生效）
  const bindSearchHk = (inputId, curRef, field) => {
    const inp = pane.querySelector('#' + inputId);
    if (!inp) return;
    bindRecord(inp, 'search', () => curRef.get(), (v) => curRef.set(v), (combo) => {
      inp.value = combo;
      (async () => {
        try {
          const r = await fetch('/api/theme', Object.assign({}, THEME_POST, { body: JSON.stringify({ [field]: combo }) }));
          const j = await r.json();
          if (j.ok) {
            curRef.set(combo);
            if (_HK) _HK[field === 'doc_search_hotkey' ? 'docSearch' : 'notesSearch'] = combo;
            showBanner('搜索快捷键已应用：' + combo + '（立即生效）');
          } else { showBanner(j.err || '保存失败', 3000, true); inp.value = curRef.get(); }
        } catch (e) { showBanner('保存失败: ' + e, 3000, true); inp.value = curRef.get(); }
      })();
    });
  };
  bindSearchHk('docHkInput', { get: () => docHk, set: v => { docHk = v; } }, 'doc_search_hotkey');
  bindSearchHk('notesHkInput', { get: () => notesHk, set: v => { notesHk = v; } }, 'notes_search_hotkey');

  _bindBoost(pane);
  _bindNoGpu(pane);
  _bindNavKeys(pane);

  // 探活 / 取当前值：await 期间分区被换掉时元件已脱离，直接不写
  fetch('/api/theme').then(r => r.json()).then(j => {
    if (!pane.isConnected) return;
    if (j.ok && j.term_keys) tk = j.term_keys;
    if (j.ok) closeToTray = j.close_to_tray !== false;
    if (j.ok && typeof j.snip_hotkey === 'string') { snipHk = j.snip_hotkey || ''; if (q('snipHk')) q('snipHk').value = snipHk; }
    if (j.ok && typeof j.doc_search_hotkey === 'string') docHk = j.doc_search_hotkey || 'ctrl+f';
    if (j.ok && typeof j.notes_search_hotkey === 'string') notesHk = j.notes_search_hotkey || 'ctrl+alt+f';
    const ra = pane.querySelector(`input[name="tkRight"][value="${tk.right_action}"]`);
    if (ra) ra.checked = true;
    if (q('tkAutoCopy')) q('tkAutoCopy').checked = !!tk.auto_copy;
    if (q('tkCloseToTray')) q('tkCloseToTray').checked = closeToTray;
    if (q('snipHk')) q('snipHk').value = snipHk;
    if (q('docHkInput')) q('docHkInput').value = docHk;
    if (q('notesHkInput')) q('notesHkInput').value = notesHk;
    const dl = q('docHkLabel'), nl = q('notesHkLabel');
    if (dl) dl.textContent = '文档内搜索（' + docHk + '）';
    if (nl) nl.textContent = '全库笔记搜索（' + notesHk + '）';
    // 只有成功回填才允许保存：失败时表单是默认值，保存会把真实配置覆盖成默认
    if (j && j.ok) {
      loaded = true;
      if (saveBtn && pane.isConnected) saveBtn.disabled = false;
    } else {
      showBanner('读取当前终端设置失败，请稍后重进本页再保存', 3500, true);
    }
  }).catch(() => {
    showBanner('读取当前终端设置失败，请稍后重进本页再保存', 3500, true);
  });
}

// CPU 优先卡片（perf_boost）：三档 + 电源计划复选，POST 即时应用
function _bindBoost(pane) {
  const row = pane.querySelector('#stBoostRow');
  const chk = pane.querySelector('#stBoostPower');
  if (!row || !chk) return;
  let cur = 'normal';
  const btns = {};
  const sync = () => Object.entries(btns).forEach(([lv, b]) => b.classList.toggle('active', lv === cur));
  BOOST_OPTS.forEach(([lv, label]) => {
    const b = document.createElement('button');
    b.className = 'btn ghost style-chip';
    b.textContent = label;
    b.onclick = async () => {
      cur = lv; sync();
      try {
        const r = await fetch('/api/theme', { method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ boost: { level: cur, power_plan: chk.checked } }) });
        // 响应不是 JSON 时先报 HTTP 状态——旧版 exe 接口缺失（404/405）或安全软件 / 代理拦截（200+HTML）
        const ct = (r.headers.get('content-type') || '');
        if (!ct.includes('json')) {
          const t = await r.text();
          throw new Error('HTTP ' + r.status + (r.ok
            ? '，返回的是网页而非接口数据（代理 / 安全软件拦截？）'
            : '，接口不可用（exe 版本过旧？升级后再试）')
            + '：' + t.slice(0, 60));
        }
        const j = await r.json();
        showBanner(j.ok ? 'CPU 优先已应用：' + label : ('应用失败：' + (j.err || '')), 3000, !j.ok);
      } catch (e) { showBanner('应用失败: ' + e, 3000, true); }
    };
    btns[lv] = b;
    row.appendChild(b);
  });
  chk.onchange = () => btns[cur] && btns[cur].click();
  // 现值
  fetch('/api/theme').then(r => r.json()).then(j => {
    if (j.boost && j.boost.level) { cur = j.boost.level; sync(); }
    if (j.boost) chk.checked = !!j.boost.power_plan;
  }).catch(() => {});
  sync();
}

// 无GPU加速开关卡（虚机/远程桌面的动画降帧档）
function _bindNoGpu(pane) {
  const btn = pane.querySelector('#tkNoGpuToggle');
  if (!btn) return;
  const sync = () => {
    const on = document.documentElement.hasAttribute('data-nogpu');
    btn.innerHTML = (ICO16 ? (on ? ICO16.zap : ICO16.monitor) + ' ' : '')
      + (on ? '<b style="color:var(--accent)">已开启</b><small style="color:var(--muted);font-weight:400;">　动画降帧</small>'
            : '已关闭<small style="color:var(--muted);font-weight:400;">　动画降帧，虚机/远程桌面建议开</small>');
  };
  btn.onclick = () => { toggleNoGpuMode(); sync(); };
  sync();
}

// 代码跳转快捷键卡片：六个录制框：点击→按下组合键→显示；保存 POST /api/theme {nav_keys} → NavJump.applyKeys 热应用
function _bindNavKeys(pane) {
  const row = pane.querySelector('#stNavKeysRow');
  if (!row) return;
  const DEF = NAV_KEYS_DEF;
  const NJ = NavJump || null;
  // NavJump 缺失（nav.js 加载失败）时也要能看能存——文案兜底
  const lbl = s => NJ && NJ.keyLabel ? NJ.keyLabel(s) : s;
  const keys = { ...DEF, ...(NJ && NJ.getKeys ? NJ.getKeys() : {}) };
  const fields = {};
  const _ORDER = NAV_KEYS_ORDER;
  let curOnKey = null, curInp = null;
  const stopRec = () => {
    if (curOnKey) { document.removeEventListener('keydown', curOnKey, true); curOnKey = null; }
    if (curInp) curInp.textContent = lbl(keys[curInp.__k]);
  };
  // 录制超时：15s 自动取消（一次性定时器，随分区销毁信号停）
  const sig = new AbortController();
  pane.__cleanup = () => { if (curOnKey) document.removeEventListener('keydown', curOnKey, true); curOnKey = null; sig.abort(); };
  _ORDER.forEach(k => {
    const wrap = document.createElement('div');
    wrap.style.cssText = 'display:flex;flex-direction:column;gap:4px;align-items:center;';
    const lab = document.createElement('span');
    lab.textContent = NAMES[k];
    lab.style.cssText = 'font-size:12px;color:var(--muted);';
    const inp = document.createElement('button');
    inp.className = 'btn ghost';
    inp.style.cssText = 'min-width:120px;font-family:var(--font-mono);';
    inp.textContent = lbl(keys[k]);
    inp.__k = k;
    inp.onclick = () => {
      if (curOnKey) { stopRec(); return; }   // 录制中再点=取消
      inp.textContent = '按下组合键…';
      curInp = inp;
      curOnKey = e => {
        // 切分区（pane 重渲染 inp 脱离）或点 ✕ 关设置弹窗时监听仍在——首次按键即自检自摘
        if (!inp.isConnected || !inp.closest('.modal.show')) { stopRec(); return; }
        e.preventDefault(); e.stopPropagation();
        const r = hkFromEvent(e, 'nav', k);
        if (r.cancel) { stopRec(); return; }
        if (r.ignore) return;
        if (r.banner) { showBanner(r.banner, 2600, true); return; }
        keys[k] = r.combo;
        stopRec();
        syncSave();
      };
      document.addEventListener('keydown', curOnKey, true);
      timeout(() => { if (curOnKey) { stopRec(); showBanner('录制超时已取消', 2000); } }, 15000, sig.signal);
    };
    fields[k] = inp;
    wrap.appendChild(lab); wrap.appendChild(inp);
    row.appendChild(wrap);
  });
  const save = document.createElement('button');
  save.className = 'btn primary';
  save.textContent = '保存';
  save.style.display = 'none';
  const reset = document.createElement('button');
  reset.className = 'btn ghost';
  reset.textContent = '↺ 恢复默认';
  reset.onclick = async () => {
    _ORDER.forEach(k => keys[k] = DEF[k]);
    await saveNow();
  };
  function syncSave() {
    const vals = Object.values(keys);
    const clash = new Set(vals).size !== vals.length;   // 每次现算：键位数变了旧判定跟不上
    _showSave(true);
    save.disabled = clash;
    save.textContent = clash ? '快捷键冲突' : '保存';
  }
  // save 隐藏时只藏按钮，占位标签列仍占位把恢复默认推偏——整列联动显隐
  function _showSave(show) {
    save.style.display = show ? '' : 'none';
    if (save.parentElement) save.parentElement.style.display = show ? 'flex' : 'none';
  }
  async function saveNow() {
    try {
      const r = await fetch('/api/theme', Object.assign({}, THEME_POST, { body: JSON.stringify({ nav_keys: keys }) }));
      const j = await r.json();
      if (!j.ok) { showBanner('保存失败：' + (j.err || ''), 4000, true); return; }
      if (NJ && NJ.applyKeys) NJ.applyKeys(keys);
      showBanner('跳转快捷键已生效：' + _ORDER.map(k => lbl(keys[k])).join(' / '), 4000);
      _showSave(false);
      _ORDER.forEach(k => fields[k].textContent = lbl(keys[k]));
    } catch (e) { showBanner('保存失败: ' + e, 4000, true); }
  }
  save.onclick = saveNow;
  // save/reset 包成与键位同款「标签+按钮」列放进同一 wrap 流——换行后与相邻键位自然同行对齐
  const _actCol = (btn, hidden) => {
    const w = document.createElement('div');
    w.style.cssText = 'display:' + (hidden ? 'none' : 'flex') + ';flex-direction:column;gap:4px;align-items:center;';
    const ph = document.createElement('span');
    ph.textContent = ' ';
    ph.style.cssText = 'font-size:12px;color:var(--muted);';
    w.appendChild(ph); w.appendChild(btn);
    btn.style.minWidth = '120px';
    const keyBtn0 = row.querySelector('button.btn');
    if (keyBtn0) btn.style.height = keyBtn0.offsetHeight + 'px';
    row.appendChild(w);
  };
  _actCol(save, true);
  _actCol(reset);
}
