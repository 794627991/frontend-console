// 设置页「数据目录」分区控制器：当前数据目录、存储占用（用户数据空间 / 可清理项）、
// 下载目录、目录校验防抖、迁移（确认 → 进度面板 → 结果）。React 只画静态骨架，
// 本模块填充动态区并绑事件。
import { ICO16 } from '../core/icons.js';
import { $, esc, showBanner } from '../core/util.js';
import { shell } from '../core/shell.js';
import { _ddConfirm } from '../core/dialog.js';
import { DL } from '../net/downloads.js';
import { interval } from '../core/timers.js';
import { _ddFmtSize, POLICY, NO_POLICY, dangerFor } from './settings-pure.js';
import { closeSettingsPanel } from './settings-ctl.js';

// 迁移过程进度面板：环形动画 + 阶段文案（复制→校验→切换），请求返回即终态
export function _ddProgress() {
  let m = $('ddProgressModal');
  if (!m) {
    m = document.createElement('div');
    m.className = 'modal dd-prog';
    m.id = 'ddProgressModal';
    m.innerHTML = `
      <div class="box" style="max-width:380px;">
        <div class="dd-prog-body">
          <div class="dd-prog-ring"><div class="dd-prog-dot"></div></div>
          <div class="dd-prog-title" id="ddProgTitle">正在迁移</div>
          <div class="dd-prog-stage" id="ddProgStage">复制文件中</div>
          <div class="dd-prog-sub">复制并校验通过后自动切换，旧目录保留。请勿关闭窗口。</div>
        </div>
      </div>`;
    document.body.appendChild(m);
  }
  const stages = ['复制文件中', '逐文件校验中', '切换数据目录'];
  let si = 0, sig = null;
  const stop = () => { if (sig) { sig.abort(); sig = null; } };
  return {
    show(title) {
      m.querySelector('#ddProgTitle').textContent = title || '正在迁移';
      m.querySelector('#ddProgStage').textContent = stages[0];
      si = 0;
      m.classList.add('show');
      // 阶段文案按典型节奏推进（复制最久、校验次之、切换瞬时）；请求返回后 hide() 终止计时器
      stop();
      sig = new AbortController();
      interval(() => {
        si = Math.min(si + 1, stages.length - 1);
        m.querySelector('#ddProgStage').textContent = stages[si];
      }, 4000, sig.signal);
    },
    hide() {
      stop();
      m.classList.remove('show');
    },
  };
}

export function bindDataPane(pane) {
  const q = (sel) => pane.querySelector(sel);
  q('#ddOpenCur').onclick = async () => {
    try {
      const r = await fetch('/api/log_dir/open', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ dir: pane.dataset.cur }) });
      const j = await r.json();
      if (!j.ok) showBanner('打开失败: ' + (j.err || ''), 3000, true);
    } catch (e) { showBanner('打开失败: ' + e, 3000, true); }
  };
  q('#ddPick').onclick = async () => {
    try {
      const dir = await pywebview.api.pick_dir();
      if (dir) { q('#ddNewPath').value = dir; q('#ddNewPath').dispatchEvent(new Event('input')); }
    } catch (_) { showBanner('目录选择器暂不可用，可直接输入路径', 3000, true); }
  };
  // 下载目录（留空 / 恢复默认 = 跟随数据目录；否则由后端校验后保存）
  q('#ddDlPick').onclick = async () => {
    try {
      const dir = await pywebview.api.pick_dir();
      if (dir) q('#ddDlNew').value = dir;
    } catch (_) { showBanner('目录选择器暂不可用，可直接输入路径', 3000, true); }
  };
  q('#ddDlApply').onclick = async () => {
    const msgEl = q('#ddDlMsg');
    const btn = q('#ddDlApply');
    btn.disabled = true;
    try {
      const r = await fetch('/api/downloads/config', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dir: q('#ddDlNew').value.trim() }) });
      const j = await r.json();
      if (!j.ok) { msgEl.innerHTML = `<span class="dd-err">✕ ${esc(j.err || '')}</span>`; return; }
      msgEl.innerHTML = `<span class="dd-ok">✓ ${j.custom ? '已改为手动指定' : '已恢复为跟随数据目录'}</span>`;
      // 让壳立刻重新取下载目录（否则最长要等 30 秒的兜底轮询才生效）
      if (shell.available && shell.has('dlRefresh')) shell.dlRefresh();
      if (DL) DL.refresh();          // 顶栏的下载面板若开着，头部的目录文字跟着换
      _ddRefreshUsage(pane);
    } catch (e) { msgEl.innerHTML = `<span class="dd-err">✕ ${esc(String(e))}</span>`; }
    finally { btn.disabled = false; }
  };
  // 输入即校验（check API：有效性+预览+告警）
  const inp = q('#ddNewPath');
  let _ckT = null;
  const prevCleanup = pane.__cleanup;
  pane.__cleanup = () => { clearTimeout(_ckT); if (prevCleanup) prevCleanup(); };
  inp.addEventListener('input', () => {
    clearTimeout(_ckT);
    const btn = q('#ddMigrate');
    btn.disabled = true;
    _ckT = setTimeout(async () => {
      const v = inp.value.trim();
      const msgEl = q('#ddCheckMsg');
      if (!v || v === (pane.dataset.cur || '')) { msgEl.innerHTML = ''; return; }
      try {
        const r = await fetch('/api/data_dir/check', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ dir: v }) });
        const j = await r.json();
        if (!j.ok) { msgEl.innerHTML = `<span class="dd-err">✕ ${esc(j.err)}</span>`; return; }
        const prev = (j.preview || []).map(p => `${p.name} ${p.count} 项`).join(' · ');
        const warn = (j.warnings || []).length ? `<div class="dd-warn">${esc(j.warnings[0])}</div>` : '';
        msgEl.innerHTML = `<span class="dd-ok">✓ 目录可用</span> 将迁移：${esc(prev)}${warn}`;
        btn.disabled = false;
      } catch (e) { msgEl.innerHTML = `<span class="dd-err">✕ 校验失败: ${esc(String(e))}</span>`; }
    }, 400);
  });
  // 迁移：确认弹窗 → 进度面板（阶段动画）→ 结果
  q('#ddMigrate').onclick = async () => {
    const target = inp.value.trim();
    if (!target) return;
    const ok = await _ddConfirm('迁移数据目录',
      `把命令库、笔记、日志复制到：\n${target}\n\n命令库与笔记严格校验（必须完整），日志尽力复制；完成后自动切换并删除旧目录。\nAI 数据服务会随之重启（约数秒），进行中的 AI 对话会中断。继续？`);
    if (!ok) return;
    const prog = _ddProgress();
    prog.show(`正在复制到 ${target}`);
    const btn = q('#ddMigrate');
    btn.disabled = true;
    try {
      const r = await fetch('/api/data_dir/migrate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ dir: target }) });
      const j = await r.json();
      prog.hide();
      if (j.ok) {
        closeSettingsPanel();
        const parts = (j.copied || []).map(c => `${c.name}×${c.files}${c.skipped ? `（跳过${c.skipped}）` : ''}`).join('、');
        // worker_restart：AI/可选域/代理的数据面在 worker 进程，要重启才认新目录
        const wr = j.worker_restart;
        const tail = wr === 'restarted' ? '；AI 数据服务将在数秒内自动重启'
          : wr === 'inline' ? ''
          : '；请重启工具，让 AI 数据服务切到新目录';
        // 旧目录按规则可能没删（有没拷成的文件 / 不是本工程的条目 / 工具目录或盘符根）——
        // 后端 note 说的是实际结果，不能一律写「已自动删除」
        const oldNote = j.note || (j.deleted ? '旧目录已删除' : '旧目录未删除');
        showBanner(`迁移完成（${parts}），${oldNote}${tail}`, wr === 'restarted' ? 6000 : 9000);
        _ddRefreshDataPane(pane);
      } else if (j.deleted) {
        showBanner('迁移未完成：' + (j.err || '未知'), 9000, true);
      } else {
        showBanner('迁移失败（未切换，数据仍在原处）：' + (j.err || '未知'), 6000, true);
      }
    } catch (e) {
      prog.hide();
      showBanner('迁移请求失败: ' + e, 5000, true);
    }
  };
  _ddRefreshDataPane(pane);
}

export async function _ddRefreshDataPane(pane) {
  try {
    const r = await fetch('/api/data_dir');
    const j = await r.json();
    if (!j.ok) return;
    const prev = pane.dataset.cur || '';
    pane.dataset.cur = j.dir;
    const pathInp = pane.querySelector('#ddNewPath');
    if (!pathInp) return;  // 期间已切到别的分区
    // 输入框直接显示当前数据目录（可改）；用户正在改别的路径时不覆盖
    if (!pathInp.value || pathInp.value === prev) pathInp.value = j.dir;
  } catch (_) {}
  _ddRefreshUsage(pane);
}

export async function _ddRefreshUsage(pane) {
  const el = pane.querySelector('#ddUsageBody');
  if (!el) return;
  try {
    const r = await fetch('/api/data_dir/usage');
    const j = await r.json();
    if (!j.ok) { el.textContent = '统计不可用'; return; }
    if (!pane.querySelector('#ddUsageBody')) return;
    const _dlInp = pane.querySelector('#ddDlNew');
    const _dlEl = pane.querySelector('#ddDlStat');
    if (j.download_dir) {
      const d = j.download_dir;
      // 输入框直接显示当前下载目录；用户正在输入时不覆盖
      if (_dlInp && document.activeElement !== _dlInp) _dlInp.value = d.path || '';
      if (_dlEl) {
        _dlEl.textContent = `占用 ${_ddFmtSize(d.bytes || 0)} · `
          + (d.custom ? '手动指定（不清理，要删请自己去文件夹）'
                      : '跟随数据目录（可在下方「可清理项」清理）');
      }
    }
    const row = (t, u, extra) =>
      `<div style="padding:8px 0;border-bottom:1px solid var(--border);">` +
      `<div style="display:flex;gap:8px;align-items:center;">` +
      `<b style="font-weight:600;flex-shrink:0;">${t}</b>` +
      (extra ? `<span style="font-size:11px;color:var(--muted);flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${extra}</span>` : '<span style="flex:1"></span>') +
      `<span style="font-variant-numeric:tabular-nums;color:var(--accent);font-weight:600;flex-shrink:0;">${_ddFmtSize(u.bytes)}</span>` +
      `</div>` +
      `<div style="font-family:var(--font-mono);font-size:11px;color:var(--muted);margin-top:3px;word-break:break-all;">${esc(u.path)}</div>` +
      `</div>`;
    // 每条：左边两行（名称 + 说明 / 路径），右边大小 + 删除按钮在整条高度里垂直居中
    const trows = Object.entries(j.targets || {}).map(([k, u]) =>
      `<div style="padding:8px 0;border-bottom:1px solid var(--border);display:flex;gap:10px;align-items:center;">` +
      `<div style="flex:1;min-width:0;">` +
      `<div style="display:flex;gap:8px;align-items:center;">` +
      `<b style="font-weight:500;flex-shrink:0;">${esc(u.name || k)}</b>` +
      `<span style="font-size:11px;color:var(--muted);flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(POLICY[k] || '')}">${esc(POLICY[k] || '')}</span>` +
      `</div>` +
      // 一个目标可能有两个目录（在线安装缓存：工具目录下与回退的 %TEMP%），后端用换行分开
      `<div style="font-family:var(--font-mono);font-size:11px;color:var(--muted);margin-top:3px;word-break:break-all;white-space:pre-line;">${esc(u.path)}</div>` +
      `</div>` +
      `<div style="display:flex;gap:8px;align-items:center;flex-shrink:0;">` +
      `<span style="font-variant-numeric:tabular-nums;color:var(--fg);flex-shrink:0;min-width:64px;text-align:right;">${_ddFmtSize(u.bytes)}</span>` +
      `<button class="btn ghost icon-btn" data-ddclean="${k}" title="手动清理 ${esc(u.name || k)}" style="font-size:12px;flex-shrink:0;">${ICO16.trash}</button>` +
      `</div>` +
      `</div>`).join('');
    el.innerHTML =
      row('用户数据空间（可迁移）', j.user || {}, '随数据目录迁移') +
      `<div class="dd-label" style="margin-top:14px;">可清理项</div>` +
      `<div class="dd-sub" style="margin:0 0 6px;">衍生数据、下载文件与安装包缓存 · 笔记 / 命令库 / 配置不可触达</div>` +
      trows +
      `<div id="ddCleanBar" style="display:none;gap:8px;align-items:center;flex-wrap:wrap;` +
        `margin-top:8px;padding:8px 10px;border:1px dashed var(--border);border-radius:8px;">` +
        `<span id="ddCleanTip" style="font-size:11px;color:var(--muted);flex:1;min-width:200px;"></span>` +
        `<span id="ddCleanOlder" style="display:none;gap:6px;align-items:center;flex-shrink:0;">` +
          `<span style="font-size:11px;color:var(--muted);">删除超过</span>` +
          `<select id="ddCleanDays" class="dd-input" autocomplete="off" style="width:auto;flex:none;padding:2px 24px 2px 6px;font-size:12px;"></select>` +
          `<button class="btn ghost" id="ddCleanOlderGo">删除旧文件</button></span>` +
        `<button class="btn ghost" id="ddCleanPolicy">按策略清理</button>` +
        `<button class="btn ghost" id="ddCleanAll" style="color:#e5484d;">全部清空</button>` +
        `<button class="btn ghost" id="ddCleanCancel">取消</button></div>`;
    const bar = el.querySelector('#ddCleanBar');
    let pending = '';
    let pendingDays = 0;
    const olderWrap = bar.querySelector('#ddCleanOlder');
    const daysSel = bar.querySelector('#ddCleanDays');
    daysSel.onchange = () => { pendingDays = +daysSel.value || 0; };
    const _fillDays = (u) => {
      const opts = Array.isArray(u && u.age_options) ? u.age_options : [];
      olderWrap.style.display = opts.length ? 'inline-flex' : 'none';
      olderWrap.querySelector('#ddCleanOlderGo').textContent = pending === 'logs' ? '删除旧日志' : '删除旧文件';
      if (!opts.length) return;
      daysSel.innerHTML = opts.map(d =>
        `<option value="${esc(String(d))}">${esc(String(d))} 天前（可释放 ${_ddFmtSize((u.by_age || {})[String(d)] || 0)}）</option>`
      ).join('');
      pendingDays = +opts[0] || 0;
    };
    el.querySelectorAll('[data-ddclean]').forEach(b => {
      b.onclick = () => {
        pending = b.dataset.ddclean;
        bar.style.display = 'flex';
        bar.querySelector('#ddCleanPolicy').style.display = NO_POLICY[pending] ? 'none' : '';
        _fillDays(j.targets[pending]);
        bar.querySelector('#ddCleanTip').innerHTML =
          `清理「${esc((j.targets[pending] || {}).name || pending)}」：` + (POLICY[pending] ? esc(POLICY[pending]) : '') +
          (dangerFor(pending, j.targets[pending]) ? `<br>${dangerFor(pending, j.targets[pending])}` : '');
      };
    });
    bar.querySelector('#ddCleanCancel').onclick = () => { pending = ''; bar.style.display = 'none'; };
    const _do = async (mode, days) => {
      if (!pending) return;
      const tip = bar.querySelector('#ddCleanTip');
      tip.textContent = '清理中…';
      const btns = el.querySelectorAll('[data-ddclean], #ddCleanPolicy, #ddCleanAll, #ddCleanOlderGo, #ddCleanDays');
      btns.forEach(b => b.disabled = true);
      try {
        const body = days ? { target: pending, mode, days } : { target: pending, mode };
        const r = await fetch('/api/data_dir/clean', { method: 'POST',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        const j2 = await r.json();
        if (!j2.ok) { showBanner('清理失败: ' + (j2.err || ''), 3000, true); }
        // 下载进的是回收站：没腾出空间，但能找回——不说成「释放」
        else if ((pending === 'downloads' || pending === 'dlcache') && (j.targets[pending] || {}).trash) {
          showBanner(`已把 ${j2.removed} 项移入回收站（${_ddFmtSize(j2.freed || 0)}），可以找回`, 3600);
        } else showBanner(`已清理 ${j2.removed} 项，释放 ${_ddFmtSize(j2.freed || 0)}`, 3200);
      } catch (e) { showBanner('清理失败: ' + e, 3000, true); }
      pending = '';
      bar.style.display = 'none';
      _ddRefreshUsage(pane);
    };
    bar.querySelector('#ddCleanPolicy').onclick = () => _do('policy');
    bar.querySelector('#ddCleanOlderGo').onclick = () => { if (pendingDays) _do('older', pendingDays); };
    bar.querySelector('#ddCleanAll').onclick = () => _do('all');
  } catch (_) { el.textContent = '统计不可用'; }
}
