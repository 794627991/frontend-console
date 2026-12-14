// harness chips.js：输入卡顶部项目目录 chip 的取值持久化（上次用的目录、最近用过的几个）、模型表的拉取。
// chip 怎么画归 composer/upper.jsx（它看着界面状态里的 cwd）；权限 / 思考 / 模型三个 chip 的文案表从这里转出去。
import { showBanner } from '../core/util.js';
import { _HG } from './base.js';
import { PERMS, THINKS, THINK_TOK } from './composer/model.js';
import { dropFreshSession } from './sessions.js';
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
  function setProj(dir) {
    _HG.cwd = dir; _hgSaveCwd(dir); _hgCwdPush(dir);
    if (!_HG.dirty) {
      dropFreshSession();
      showBanner('新会话将打开在 ' + dir, 2600);
    } else {
      showBanner('当前会话已有对话，新会话将打开在 ' + dir, 3200);
    }
  }
  const _HG_PERMS = PERMS, _HG_THINKS = THINKS, _HG_THINK_TOK = THINK_TOK;

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { _HG_PERMS, _HG_THINKS, _HG_THINK_TOK, _hgCwdHist, _hgSaveCwd, fetchModels };
export { setProj };
