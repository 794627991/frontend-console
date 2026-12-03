// harness chips.js (v3.0 自 buildClaudeHarnessTab 拆出,定义体零改动,缩进保持原样)
import { ICO } from '../core/icons.js';
import { showBanner } from '../core/util.js';
import { _hgQ, _hgWrap } from './state.js';
import { _HG } from './base.js';
import { switchTo } from './sessions.js';
import { renderList } from './chatctl.js';
  function fetchModels() {
    return fetch('/api/harness/models').then(r => r.json())
      .then(j => { if (j && j.ok) { _HG.models = j; renderList(); } return _HG.models; })
      .catch(() => _HG.models || {models: [], default: null});
  }
  function _hgSaveCwd(dir) {
    try { dir ? localStorage.setItem('hg-last-cwd', dir)
             : localStorage.removeItem('hg-last-cwd'); } catch(_) {}
  }
  function _hgCwdHist() {
    try { return JSON.parse(localStorage.getItem('hg-cwd-hist') || '[]') || []; } catch(_) { return []; }
  }
  function _hgCwdPush(dir) {
    const h = _hgCwdHist().filter(x => x !== dir);
    h.unshift(dir);
    try { localStorage.setItem('hg-cwd-hist', JSON.stringify(h.slice(0, 6))); } catch(_) {}
  }
  function projChipLabel() {
    const el = _hgWrap.querySelector('[data-hg-projname]');
    if (el) el.textContent = _HG.cwd ? (_HG.cwd.split(/[\\/]/).pop() || _HG.cwd) : '选择项目';
  }
  function setProj(dir) {
    _HG.cwd = dir; _hgSaveCwd(dir); _hgCwdPush(dir); projChipLabel();
    if (!_HG.dirty) {
      if (_HG.sid) {
        fetch('/api/harness/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({sid: _HG.sid})}).catch(() => {});
        switchTo(null);
      }
      showBanner('新会话将打开在 ' + dir, 2600);
    } else {
      showBanner('当前会话已有对话，新会话将打开在 ' + dir, 3200);
    }
  }
  const _HG_PERMS = {auto: '自动执行', confirm: '变更前确认'};
  const _HG_THINKS = {low: '低', medium: '中', high: '高', max: '最高'};
  const _HG_THINK_TOK = {low: '4K', medium: '10K', high: '20K', max: '32K'};
  function permChipLabel() {
    const b = _hgQ('[data-hg-perm]');
        if (b) {
      // a261：SVG 图标（ICO.shield）；确认态显字提醒（v3.4.27 语义不变）
      b.innerHTML = _HG.perm === 'confirm'
        ? (ICO ? ICO.shield : '') + ' 变更前确认 ▾'
        : (ICO ? ICO.shield : '');
      b.classList.toggle('perm-confirm', _HG.perm === 'confirm');   // v3.4.31：确认态橙色醒目
    }   // v3.4.27（用户定调）：权限 chip 图标模式——默认态不显字，非默认显字提醒
    // 窄屏 chip 被收进「⋯」菜单，橙色提醒转由卡片/菜单承载（2026-11-30 评审 P2）
    const card = _hgQ('.hg-input-card');
    if (card) card.classList.toggle('hg-perm-confirm', _HG.perm === 'confirm');
    const pv = _hgQ('[data-hg-more-permval]');
    if (pv) pv.textContent = _HG_PERMS[_HG.perm] || _HG_PERMS.auto;
  }
  function thinkChipLabel() {
    const b = _hgQ('[data-hg-think]'); if (b) b.textContent = (_HG.thinkLv ? _HG_THINKS[_HG.thinkLv] : '默认') + ' ▾';   // v3.4.33：只显档位值（ZCode 同款）
  }

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { _HG_PERMS, _HG_THINKS, _HG_THINK_TOK, _hgCwdHist, _hgSaveCwd, fetchModels, permChipLabel, projChipLabel };
export { setProj, thinkChipLabel };
