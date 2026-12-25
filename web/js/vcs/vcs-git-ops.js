// ============================================================
// 版本面板的分支 / stash / 标签 / 智能操作对话框（控制器）。
// 渲染层是 React（vcs-view.jsx 里的 VcsDialogs）：本文件只写 dlgStore / cfmStore，
// 壳与正文由 React 画；正文与动作条里的按钮内容按纯逻辑片段（vcs-pure.js）写进容器。
//
// 设计原则（与 vcs-panel.js 既有风格一致）：
//   · 一律自建弹窗（不改 hgModal，避免影响其它模块），点击遮罩关闭
//   · 所有写操作二次确认；丢弃改动额外要求输入确认（不可逆）
//   · 后端 409（工作区脏、需 allow_* 标志）要如实呈现，绝不静默
// ============================================================

import { esc, showBanner } from '../core/util.js';
import { guard } from '../core/guard.js';
import { VCS, VCS_OPS, vcsApi, dlgStore, cfmStore } from './vcs-state.js';
import {
  vcsBranchBodyHtml, VCS_BRANCH_ACTS_HTML, vcsStashBodyHtml, VCS_STASH_ACTS_HTML,
  vcsTagsBodyHtml, VCS_TAGS_ACTS_HTML,
} from './vcs-pure.js';

let _vcsDlgRoot = null;           // 对话框的 React 根（{host, root}）：首次打开时挂，之后常驻
let _vcsDlgOpen = false;          // 对话框是否开着（正文 / 动作条事件绑定的存活判据）
// 对话框的代次凭据：每次开对话框取一张，关掉 / 换对话框只作废——在途的列表结果按它认过期
const _vcsDlgReq = guard();

function _vcsDlgClose() {
  _vcsCfmClose();                  // 确认框盖在上面，一起收，避免孤儿浮层
  _vcsDlgReq.revoke();
  _vcsDlgOpen = false;
  if (dlgStore.get().open) dlgStore.set({ open: false });
}

function _vcsEnsureDialogs() {
  const r = vcsApi.mountDialogs ? vcsApi.mountDialogs(DLG_CTL) : null;
  if (!r) throw new Error('[vcs] 对话框渲染层未挂载');   // 渲染层随面板一起加载，缺了是装配错误，不静默空转
  return r;
}

/** 建/打开通用对话框：React 根（首次）画壳，这里写标题、正文占位与动作条（随后由调用方绑定） */
function _vcsDlgShell(title, sub, bodyHtml, actsHtml) {
  _vcsDlgClose();
  _vcsDlgOpen = true;
  const mine = _vcsDlgReq.claim();
  if (!_vcsDlgRoot) _vcsDlgRoot = _vcsEnsureDialogs();
  const push = () => {
    try { vcsApi.flush(() => dlgStore.set({ open: true, title, sub: sub || '', bodyHtml, actsHtml })); }
    catch (_) { dlgStore.set({ open: true, title, sub: sub || '', bodyHtml, actsHtml }); }
  };
  push();
  const host = _vcsDlgRoot && _vcsDlgRoot.host;
  const ov = host ? host.querySelector('.hg-vcs-rdlg') : null;
  return {
    ov, mine,
    body: ov ? ov.querySelector('.hg-vcs-rdlg-body') : null,
    acts: ov ? ov.querySelector('.hg-vcs-rdlg-acts') : null,
    setBody(html) { if (_vcsDlgOpen) { bodyHtml = html; push(); } },
  };
}

// 面板的重载入口：vcs-panel.js 在求值时登记进 VCS_OPS（两文件不直接互相 import）
function _vcsReload(...a) { return VCS_OPS.reload(...a); }
function _vcsReloadLog(...a) { return VCS_OPS.reloadLog(...a); }

function _vcsPost(path, body) {
  return fetch(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(Object.assign({ root: VCS.root }, body || {})),
  }).then(r => r.json().then(j => Object.assign({ _status: r.status }, j)))
    .catch(e => ({ ok: false, err: String(e) }));
}

// 自建对话框里的二次确认**不能**用 hgModal——它的遮罩 z-index 是 40，
// 而 .hg-vcs-rdlg 是 10060，确认框会被开着的分支/标签弹窗整块盖住，
// 用户看到的是「点了没反应」。这里给一份同层级（更高）的实现：同一个 React 根里的
// 第二张卡（cfmStore）。
let _vcsCfmResolve = null;
function _vcsAsk(title, bodyHtml, buttons) {
  return new Promise((resolve) => {
    _vcsCfmClose();                 // 上一张还挂着：按「取消」收尾
    _vcsCfmResolve = resolve;
    if (!_vcsDlgRoot) _vcsDlgRoot = _vcsEnsureDialogs();
    let done = false;
    _vcsCfmDone = (v) => {
      if (done) return;
      done = true;
      try { document.removeEventListener('keydown', _vcsCfmKey, true); } catch (_) {}
      _vcsCfmResolve = null;
      _vcsCfmDone = null;
      try { cfmStore.set({ open: false }); } catch (_) {}
      resolve(v);
    };
    document.addEventListener('keydown', _vcsCfmKey, true);
    const push = () => cfmStore.set({ open: true, title, bodyHtml, buttons: buttons || [] });
    try { vcsApi.flush(push); } catch (_) { push(); }
    // 主按钮拿焦点（Enter 即确认，与原实现一致）
    const host = _vcsDlgRoot && _vcsDlgRoot.host;
    const card = host ? host.querySelector('.hg-vcs-cfm') : null;
    const first = card ? (card.querySelector('.btn.primary') || card.querySelector('.btn')) : null;
    if (first) { try { first.focus(); } catch (_) {} }
  });
}
let _vcsCfmDone = null;
function _vcsCfmKey(e) {
  if (e.key === 'Escape' && _vcsCfmDone) { e.stopPropagation(); _vcsCfmDone(null); }
}
function _vcsCfmClose() {
  if (_vcsCfmDone) { const f = _vcsCfmDone; f(null); return; }
  if (cfmStore.get().open) cfmStore.set({ open: false });
}
function _vcsConfirm(title, bodyHtml, okLabel, cancelLabel) {
  return _vcsAsk(title, bodyHtml, [
    { label: cancelLabel || '取消', value: false },
    { label: okLabel || '确认', value: true, primary: true },
  ]);
}
// React 壳的回调：关闭按钮 / 遮罩 / 确认框按钮
const DLG_CTL = {
  closeDlg() { _vcsDlgClose(); },
  cfmPick(i) { const b = cfmStore.get().buttons || []; if (_vcsCfmDone) _vcsCfmDone(i >= 0 && i < b.length ? b[i].value : null); },
  cfmDismiss() { if (_vcsCfmDone) _vcsCfmDone(null); },
};

// ==================== 分支对话框 ====================
function _vcsBranchDialog() {
  const D = VCS.data || {};
  if (D.vcs !== 'git') {
    showBanner('svn 没有分支概念（可查看历史 / 修订号）', 3500, true);
    return;
  }
  const ui = _vcsDlgShell('分支', VCS.root || '', '<div class="hg-vcs-rdlg-msg">读取分支列表…</div>', VCS_BRANCH_ACTS_HTML);

  function paint() {
    _vcsPost('/api/vcs/branches').then(j => {
      if (!_vcsDlgReq.live(ui.mine)) return;   // 对话框已关 / 已换成别的
      ui.setBody(vcsBranchBodyHtml(j));
      if (!j.ok) return;
      const body = ui.body;
      body.querySelectorAll('[data-go]').forEach(b => b.onclick = () => {
        const name = b.dataset.go;
        _vcsBranchSwitch(name, paint);
      });
      body.querySelectorAll('[data-del]').forEach(b => b.onclick = () => {
        const name = b.dataset.del;
        _vcsConfirm('删除分支',
          `将执行 <code>git branch -d ${esc(name)}</code>\n` +
          `未合并的分支会被拒绝——确需强删请用命令行 -D。`, '删除')
          .then(ok => {
            if (!ok) return;
            _vcsPost('/api/vcs/branch/delete', { name }).then(r => {
              if (!r.ok) { showBanner(r.err || '删除失败', 5000, true); return; }
              showBanner('已删除分支 ' + name, 2500);
              paint(); _vcsReload();
            });
          });
      });
    });
  }

  const acts = ui.acts;
  const nb = acts ? acts.querySelector('[name="newbr"]') : null;
  const mk = () => {
    const name = ((nb && nb.value) || '').trim();
    if (!name) { showBanner('请填分支名', 2500, true); return; }
    _vcsPost('/api/vcs/branch/create', { name }).then(r => {
      if (!r.ok) { showBanner(r.err || '创建失败', 5000, true); return; }
      showBanner('已创建分支 ' + name, 2500);
      if (nb) nb.value = ''; paint();
    });
  };
  if (nb) nb.onkeydown = (e) => { if (e.key === 'Enter') mk(); };
  const mkb = acts ? acts.querySelector('[name="mkbr"]') : null;
  if (mkb) mkb.onclick = mk;
  const rb = acts ? acts.querySelector('[name="refresh"]') : null;
  if (rb) rb.onclick = paint;
  paint();
}

/** 切换分支；工作区脏时（409）给三条出路 */
function _vcsBranchSwitch(name, after) {
  _vcsPost('/api/vcs/branch/switch', { name }).then(j => {
    if (j.ok) {
      showBanner('已切换到 ' + (j.branch || name), 2500);
      if (after) after();
      _vcsReload(); _vcsReloadLog();
      return;
    }
    if (j._status === 409 && j.dirty) {
      const n = (j.files || []).length;
      _vcsAsk('工作区有未提交改动',
        `切换到 <code>${esc(name)}</code> 前需要处理 ` +
        `<b>${n}</b> 个改动：\n\n` +
        (j.files || []).slice(0, 12).map(f => '· ' + esc(f)).join('\n') +
        (n > 12 ? `\n…另有 ${n - 12} 个` : '') +
        `\n\n选择处理方式：`,
        [
          { label: '取消', value: false },
          { label: '先 Stash', value: 'stash' },
          { label: '强制交给 git', value: 'ignore' },
        ]).then(act => {
          if (!act) return;
          if (act === 'stash') {
            _vcsPost('/api/vcs/stash', { action: 'push', message: '切换分支前自动暂存' })
              .then(r => {
                if (!r.ok) { showBanner(r.err || 'stash 失败', 5000, true); return; }
                showBanner('已暂存改动，正在切换…', 2000);
                _vcsPost('/api/vcs/branch/switch', { name }).then(j2 => {
                  if (!j2.ok) { showBanner(j2.err || '切换失败', 6000, true); return; }
                  showBanner('已切换到 ' + name + '（改动在 Stash 里，记得取回）', 5000);
                  if (after) after();
                  _vcsReload(); _vcsReloadLog();
                });
              });
          } else if (act === 'ignore') {
            _vcsPost('/api/vcs/branch/switch', { name, dirty: 'ignore' }).then(j2 => {
              if (!j2.ok) { showBanner(j2.err || '切换失败', 8000, true); return; }
              showBanner('已切换到 ' + name, 2500);
              if (after) after();
              _vcsReload(); _vcsReloadLog();
            });
          }
        });
      return;
    }
    showBanner(j.err || '切换失败', 6000, true);
  });
}

// ==================== Stash 对话框 ====================
function _vcsStashDialog() {
  const D = VCS.data || {};
  if (D.vcs !== 'git') { showBanner('svn 无 stash', 3000, true); return; }
  const ui = _vcsDlgShell('Stash 暂存', VCS.root || '', '<div class="hg-vcs-rdlg-msg">读取…</div>', VCS_STASH_ACTS_HTML);

  function paint() {
    _vcsPost('/api/vcs/stash', { action: 'list' }).then(j => {
      if (!_vcsDlgReq.live(ui.mine)) return;
      ui.setBody(vcsStashBodyHtml(j));
      if (!j.ok) return;
      const body = ui.body;
      body.querySelectorAll('[data-pop]').forEach(b => b.onclick = () => {
        const i = +b.dataset.pop;
        _vcsPost('/api/vcs/stash', { action: 'pop', index: i }).then(r => {
          if (!r.ok) { showBanner(r.err || '取出失败（可能有冲突）', 6000, true); return; }
          showBanner('已取出 stash', 2500); paint(); _vcsReload();
        });
      });
      body.querySelectorAll('[data-drop]').forEach(b => b.onclick = () => {
        const i = +b.dataset.drop;
        _vcsConfirm('删除 stash', '删除后这些改动将无法找回，确认？', '删除')
          .then(ok => {
            if (!ok) return;
            _vcsPost('/api/vcs/stash', { action: 'drop', index: i }).then(r => {
              if (!r.ok) { showBanner(r.err || '删除失败', 5000, true); return; }
              paint();
            });
          });
      });
    });
  }

  const acts = ui.acts;
  const pb = acts ? acts.querySelector('[name="push"]') : null;
  if (pb) pb.onclick = () => {
    const inp = acts.querySelector('[name="stmsg"]');
    const msg = inp ? inp.value : '';
    _vcsPost('/api/vcs/stash', { action: 'push', message: msg }).then(r => {
      if (!r.ok) { showBanner(r.err || 'stash 失败', 5000, true); return; }
      showBanner('已暂存', 2000);
      if (inp) inp.value = '';
      paint(); _vcsReload();
    });
  };
  const rb = acts ? acts.querySelector('[name="refresh"]') : null;
  if (rb) rb.onclick = paint;
  paint();
}

// ==================== 丢弃改动（不可逆，双重确认）====================
function _vcsDiscardSelected() {
  const files = (VCS.data && VCS.data.files) || [];
  const sel = files.filter(f => VCS.sel.has(f.rel));
  if (!sel.length) { showBanner('先勾选要丢弃的文件', 2500, true); return; }
  _vcsConfirm('丢弃工作区改动（不可逆）',
    `以下 <b>${sel.length}</b> 个文件的未提交改动将被丢弃：\n\n` +
    sel.slice(0, 15).map(f => '· ' + esc(f.rel)).join('\n') +
    (sel.length > 15 ? `\n…另有 ${sel.length - 15} 个` : '') +
    `\n\n执行前会自动快照到数据目录，但仍建议先确认。\n继续？`, '确认丢弃')
    .then(ok => {
      if (!ok) return;
      _vcsPost('/api/vcs/discard', {
        paths: sel.map(f => f.rel), confirm: true,
      }).then(j => {
        if (!j.ok) {
          // 部分失败时 removed 可能有内容——如实说清做了什么、没做什么
          const done = (j.removed || []).length;
          showBanner('丢弃失败' + (done ? '（已处理 ' + done + ' 项）' : '') +
            '：' + (j.err || ''), 9000, true);
          VCS.sel = new Set();
          _vcsReload();
          return;
        }
        let msg = '已丢弃 ' + sel.length + ' 个改动';
        if (j.snapshot) msg += '（快照：' + j.snapshot + '）';
        else if (j.snapshot_err) msg += '（本次没有快照）';
        showBanner(msg + (j.snapshot_err ? '　注意：' + j.snapshot_err : ''),
          j.snapshot_err ? 9000 : 6000, !!j.snapshot_err);
        VCS.sel = new Set();
        _vcsReload();
      });
    });
}

// ==================== 标签对话框 ====================
function _vcsTagsDialog() {
  const D = VCS.data || {};
  if (D.vcs !== 'git') { showBanner('svn 用 tags 目录约定，无标签命令', 4000, true); return; }
  const ui = _vcsDlgShell('标签', VCS.root || '', '<div class="hg-vcs-rdlg-msg">读取…</div>', VCS_TAGS_ACTS_HTML);

  function paint() {
    _vcsPost('/api/vcs/tags', { action: 'list' }).then(j => {
      if (!_vcsDlgReq.live(ui.mine)) return;
      ui.setBody(vcsTagsBodyHtml(j));
      if (!j.ok) return;
      const body = ui.body;
      body.querySelectorAll('[data-deltag]').forEach(b => b.onclick = () => {
        const name = b.dataset.deltag;
        _vcsConfirm('删除标签', `删除标签 <code>${esc(name)}</code>？（不删提交）`, '删除')
          .then(ok => {
            if (!ok) return;
            _vcsPost('/api/vcs/tags', { action: 'delete', name }).then(r => {
              if (!r.ok) { showBanner(r.err || '删除失败', 5000, true); return; }
              paint();
            });
          });
      });
    });
  }

  const acts = ui.acts;
  const mtb = acts ? acts.querySelector('[name="mktag"]') : null;
  if (mtb) mtb.onclick = () => {
    const tin = acts.querySelector('[name="tname"]');
    const min = acts.querySelector('[name="tmsg"]');
    const name = ((tin && tin.value) || '').trim();
    const message = ((min && min.value) || '').trim();
    if (!name) { showBanner('请填标签名', 2500, true); return; }
    _vcsPost('/api/vcs/tags', { action: 'create', name, message }).then(r => {
      if (!r.ok) { showBanner(r.err || '创建失败', 5000, true); return; }
      showBanner('已创建标签 ' + name, 2500);
      if (tin) tin.value = '';
      if (min) min.value = '';
      paint();
    });
  };
  const rb = acts ? acts.querySelector('[name="refresh"]') : null;
  if (rb) rb.onclick = paint;
  paint();
}

// 把面板要用到的入口登记进 vcs-panel.js 的 VCS_OPS。
// 本文件依赖面板的 VCS 状态与 _vcsReload / _vcsReloadLog，面板的按钮又要开
// 本文件的对话框——直接互调依赖图会成环，面板只查这张表
Object.assign(VCS_OPS, {
  dlgClose: _vcsDlgClose,
  confirm: _vcsConfirm,
  branchDialog: _vcsBranchDialog,
  stashDialog: _vcsStashDialog,
  tagsDialog: _vcsTagsDialog,
  discardSelected: _vcsDiscardSelected,
});

// 面板经上面的 VCS_OPS 取用本文件的函数。三个对话框另外导出，
// 只为回归——tests/regression/test_l2_vcs.py 的 VCS-4/5/6 把函数名拼进
// `typeof %s==='function'` 经 CDP 裸名调用，受控入口
// web/js/regress.js 按名单挂回 window（不导出这三条用例开不了对话框，
// gen-regress.mjs 会报）
export { _vcsBranchDialog, _vcsStashDialog, _vcsTagsDialog };
