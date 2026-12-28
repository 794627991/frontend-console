// 设置页「API 配置」分区的配置方案卡控制器：方案列表渲染、设为默认 / 展开配置 /
// 点方案名改名 / 删除。apiProfState.newMode 与 API 控制器共享；apiProfState.openNext
// 是新建方案后要自动展开的那一张。
import { showBanner } from '../core/util.js';
import { _ddConfirm } from '../core/dialog.js';
import { mountProfileModels } from './profile-models.js';

// 模块级共享：API 控制器（新建模式下退出 / 新建后展开哪张）引用
export const apiProfState = { newMode: false, openNext: '' };
let _stApiModelsOpen = null;  // 多方案并存：方案卡里正展开着配置区的那个方案名（重渲后恢复展开）

const escHtml = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

// 方案列表 HTML（一张卡：方案名按钮 / 网关 · 掩码 / 旧格式 / 默认或设为默认 / 配置 / 删除 / 展开盒）
export function profListHtml(j) {
  return (j.profiles || []).map(p => `
        <div data-profcard="${escHtml(p.name)}" style="border:1px solid ${p.legacy ? 'var(--neon-yellow, orange);' : 'var(--border);'}border-radius:8px;${p.name === j.active ? 'border-color:var(--neon-green);' : ''}">
        <div title="${escHtml((p.token_masked || '未设 Token') + ' · ' + (p.base_url || '默认网关'))}" style="display:flex;align-items:center;gap:12px;padding:9px 12px;">
          <button type="button" data-profrename="${escHtml(p.name)}" title="点击改名（只改名字，不动密钥、端点与模型表；用着它的会话跟着改）" style="flex-shrink:0;max-width:40%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:text;font:inherit;font-weight:700;color:inherit;background:none;border:0;border-bottom:1px dashed transparent;border-radius:0;padding:0;margin:0;text-align:left;">${escHtml(p.name)}</button>
          <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted);font-size:11px;">${escHtml(p.base_url || '默认网关')}${p.token_masked ? ' · ' + escHtml(p.token_masked) : ''}</span>
          ${p.legacy ? '<span style="color:orange;font-size:11px;flex-shrink:0;" title="只存了 Token/网关——切换不会带模型映射，展开配好后保存即可升级">旧格式</span>' : ''}
          ${p.name === j.active
            ? '<span style="color:var(--neon-green);font-size:11px;flex-shrink:0;" title="终端里的 claude、机器人与没选过模型的新会话用它">● 默认</span>'
            : `<button class="btn ghost" data-prof="${escHtml(p.name)}" title="设为默认：终端里的 claude、机器人与没选过模型的新会话改用它；已有会话不变" style="flex-shrink:0;${j.switching ? 'opacity:.5;cursor:not-allowed;' : ''}"${j.switching ? ' disabled' : ''}>${j.switching ? '切换中…' : '设为默认'}</button>`}
          <button class="btn ghost" data-profmodels="${escHtml(p.name)}" title="展开：网关、密钥与这一家的模型表（窗口、视觉、默认模型）" style="flex-shrink:0;">模型 ${(p.models || []).length} 个 ▾</button>
          <button class="btn ghost" data-profdel="${escHtml(p.name)}" title="删除方案（不影响当前 settings.json；正用着它的会话会回落到默认方案）" style="flex-shrink:0;color:var(--neon-red);border-color:var(--neon-red);">✕</button>
        </div>
        <div class="prof-models" data-profbox="${escHtml(p.name)}" hidden style="border-top:1px solid var(--border);"></div>
        </div>`).join('')
        || '<div class="dd-sub">暂无方案——点「＋ 新建配置」建一套，或用上方「连接 AI」向导一键连接。</div>';
}

// 绑定「设为默认」按钮
function bindApply(profListEl, deps, renderProfiles) {
  profListEl.querySelectorAll('[data-prof]').forEach(b => {
    b.onclick = async () => {
      if (b.disabled) return;
      try {
        const r = await fetch('/api/claude/profiles/apply', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: b.dataset.prof})});
        const j2 = await r.json();
        if (!j2.ok) { showBanner('设为默认失败: ' + (j2.err || ''), 4000, true); renderProfiles(); return; }
        if (j2.warning) { showBanner(j2.warning, 9000, true); }
        else showBanner('已把「' + b.dataset.prof + '」设为默认——终端里的 claude、机器人和没选过模型的新会话用它；已有会话不变', 5000);
        // 设为默认 = 退出新建模式：原本在新建模式才整页重挂（重挂会丢弃展开中的配置未保存修改）；
        // 非新建模式下只刷新表单值 + 重渲列表，展开的配置区留着
        const wasNew = apiProfState.newMode;
        apiProfState.newMode = false;
        deps.refresh();
        if (wasNew) deps.bump(); else renderProfiles();
      } catch(e) { showBanner('设为默认失败: ' + e, 4000, true); }
    };
  });
}

// 点方案名改名：就地换成输入框，回车提交、Esc 取消、失焦提交一次
function bindRename(profListEl, deps, renderProfiles, _pmOpenBox) {
  profListEl.querySelectorAll('[data-profrename]').forEach(b => {
    b.onmouseenter = () => { b.style.borderBottomColor = 'var(--muted)'; };
    b.onmouseleave = () => { b.style.borderBottomColor = 'transparent'; };
    b.onclick = () => {
      const old = b.dataset.profrename;
      if (b._editing) return;                  // 双击别把输入框重建掉
      b._editing = true;
      const inp = document.createElement('input');
      inp.type = 'text';
      inp.value = old;
      inp.maxLength = 60;
      inp.className = 'dd-input';
      inp.dataset.profrenameEdit = '1';        // 自动重渲看到它就让路（见下方切换轮询）
      inp.style.cssText = 'flex-shrink:0;width:150px;font-size:12px;padding:2px 6px;';
      b.replaceWith(inp);
      inp.focus();
      inp.select();
      let done = false;
      const finish = async (commit) => {
        if (done) return;
        done = true;
        const newName = inp.value.trim();
        if (!commit || !newName || newName === old) { renderProfiles(); return; }
        // 这个方案的配置正展开着：改名后它会按新名字重新载入（那张表记着挂载时的
        // 方案名，保存要用），没保存的修改跟着没了——先问。收起那张表时也是这个规矩
        if (_stApiModelsOpen === old) {
          const box0 = _pmOpenBox();
          if (box0 && box0.dataset.dirty
              && !(await _ddConfirm('模型表有未保存的修改', '改名后这张表会按新名字重新载入，刚改的内容会丢掉。确定改名？', '改名'))) {
            renderProfiles(); return;
          }
        }
        try {
          const r = await fetch('/api/claude/profiles/rename', {method:'POST',
            headers:{'Content-Type':'application/json'},
            body: JSON.stringify({name: old, new_name: newName})});
          const j2 = await r.json();
          if (!j2.ok) { showBanner('改名失败: ' + (j2.err || ''), 6000, true); renderProfiles(); return; }
          if (j2.warning) showBanner(j2.warning, 9000, true);
          else if (j2.sessions) showBanner('已改名为「' + j2.name + '」——' + j2.sessions + ' 个会话跟着改名', 5000);
          else showBanner('已改名为「' + j2.name + '」', 4000);
          // 展开着的配置区跟着新名字走，否则重渲后它会被当成「方案已不在了」丢掉
          if (_stApiModelsOpen === old) _stApiModelsOpen = newName;
          deps.refresh(); renderProfiles();
        } catch (e) { showBanner('改名失败: ' + e, 6000, true); renderProfiles(); }
      };
      inp.onkeydown = (e) => {
        if (e.key === 'Enter') { e.preventDefault(); finish(true); }
        else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
      };
      inp.onblur = () => finish(true);
    };
  });
}

// 删除按钮
function bindDel(profListEl, j, renderProfiles) {
  profListEl.querySelectorAll('[data-profdel]').forEach(b => {
    b.onclick = async () => {
      const name = b.dataset.profdel;
      const ok = await _ddConfirm('删除配置方案', '删除方案「' + name + '」？（不影响当前 settings.json；'
        + (name === j.active ? '它现在是默认方案，删掉后请给别的一家点「设为默认」' : '正用着它的会话会回落到默认方案') + '）');
      if (!ok) return;
      // 后端拒绝（方案正被用着等）要说出原因，不能让卡片原样留着、用户以为删了没反应
      try {
        const r = await fetch('/api/claude/profiles/del', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify({name})});
        const j2 = await r.json();
        if (!j2.ok) { showBanner('删除方案失败: ' + (j2.err || ''), 4000, true); return; }
        // 删掉的正展开着配置区：卡片都没了，它没保存的修改随之作废
        if (_stApiModelsOpen === name) _stApiModelsOpen = null;
        renderProfiles();
      } catch(e) { showBanner('删除方案失败: ' + e, 4000, true); }
    };
  });
}


// 绑定配置方案卡：deps = { refresh(), bump() }（API 控制器传入）
export function bindProfiles(pane, deps) {
  const profListEl = pane.querySelector('#profList');
  const prevCleanup = pane.__cleanup;
  pane.__cleanup = () => { clearTimeout(profListEl._swT); if (prevCleanup) prevCleanup(); };
  // 收起正展开着的配置区：有未保存的修改先问，用户选了不收就返回 false（什么都不动）。
  // 只认 _stApiModelsOpen 指着的那一个方案的盒——同一时刻只展开一张（见「模型」按钮）
  const _pmOpenBox = () => _stApiModelsOpen
    ? [...profListEl.querySelectorAll('[data-profbox]')]
        .find(x => x.dataset.profbox === _stApiModelsOpen && !x.hidden) || null
    : null;
  // 卸掉盒子里的 React 根再清 DOM：直接 innerHTML='' 会把 React 管理的节点从它的树下摘走，
  // 之后卸载根时 removeChild 找不到节点抛 NotFoundError（vendor react-dom 的 Uncaught）
  const _pmUnmount = (box) => {
    const r = box.__pmRoot;
    box.__pmRoot = null;
    if (r) { try { r.unmount(); } catch (_) {} }
  };
  const _pmCollapse = async () => {
    const box = _pmOpenBox();
    if (box) {
      if (box.dataset.dirty
          && !(await _ddConfirm('模型表有未保存的修改', '收起会丢掉刚改的内容。确定收起？', '收起'))) return false;
      _pmUnmount(box);
      box.hidden = true; box.innerHTML = ''; delete box.dataset.dirty;
    }
    _stApiModelsOpen = null;
    return true;
  };
  const renderProfiles = async () => {
    try {
      const j = await (await fetch('/api/claude/profiles')).json();
      if (!j.ok) throw new Error(j.err || '');
      if (apiProfState.openNext) {
        // 新建的方案自动展开（要展开的那张先收起正开着的）
        const box0 = _pmOpenBox();
        if (box0) { _pmUnmount(box0); box0.hidden = true; box0.innerHTML = ''; delete box0.dataset.dirty; }
        _stApiModelsOpen = apiProfState.openNext;
        apiProfState.openNext = '';
      }
      // 展开着的配置区不重建（用户可能正在编辑）：重渲前把它从卡片里摘下来，重渲后插回
      // 它的方案卡下——节点还是原来那个，输入的内容与事件都在。只摘正展开着的那一张
      const keepBox = _pmOpenBox();
      if (keepBox) keepBox.remove();
      profListEl.innerHTML = profListHtml(j);
      if (keepBox) {
        const card = [...profListEl.querySelectorAll('[data-profcard]')]
          .find(c => c.dataset.profcard === keepBox.dataset.profbox);
        // 顶替模板刚渲染出来的那个空盒，卡片里只留这一个
        if (card) card.querySelector('[data-profbox]').replaceWith(keepBox);
        else _stApiModelsOpen = null;      // 方案已不在了：这份没保存的编辑随之丢弃
      }
      bindApply(profListEl, deps, renderProfiles);
      profListEl.querySelectorAll('[data-profmodels]').forEach(b => {
        b.onclick = async () => {
          const name = b.dataset.profmodels;
          // 同一时刻只展开一张：点哪张都先把正展开的收起
          const wasOpen = _stApiModelsOpen;
          if (wasOpen && !(await _pmCollapse())) return;
          if (name === wasOpen) return;            // 点的是正展开的这张：收完就是了，不用重渲
          _stApiModelsOpen = name;
          await renderProfiles();
        };
      });
      await mountOpenModels(j, profListEl, renderProfiles);
      bindRename(profListEl, deps, renderProfiles, _pmOpenBox);
      // 切换未稳定：按钮全禁用，1s 后自动重查——稳定即自动恢复可点
      if (j.switching) {
        clearTimeout(profListEl._swT);
        // 正在改名时这一轮不重渲：重渲会把输入框整个冲掉——敲到一半的名字没了
        profListEl._swT = setTimeout(() => {
          if (!profListEl.querySelector('[data-profrename-edit]')) renderProfiles();
        }, 1000);
      }
      bindDel(profListEl, j, renderProfiles);
    } catch(e) { profListEl.textContent = '方案读取失败: ' + e; }
  };
  renderProfiles();
  pane.querySelector('#profNew').onclick = () => {
    apiProfState.newMode = true;
    deps.bump();   // 重渲：出现新建方案名的那一行
    const nav = document.getElementById('stPane');
    if (nav) nav.scrollTop = 0;
    showBanner('新建配置：填好方案名点「创建方案」，再在新卡片里填网关、密钥与模型表', 4200);
  };
}

// 展开着的方案：取完整密钥（?reveal=1，只在展开这一张时取）后挂上配置区
// （重渲后节点是新的；上面摘下来又插回去的那个已有内容，不重挂）
async function mountOpenModels(j, profListEl, renderProfiles) {
  if (!_stApiModelsOpen) return;
  const p = (j.profiles || []).find(x => x.name === _stApiModelsOpen);
  const card = [...profListEl.querySelectorAll('[data-profcard]')]
    .find(c => c.dataset.profcard === _stApiModelsOpen);
  const box = card && card.querySelector('[data-profbox]');
  if (!p || !box) { _stApiModelsOpen = null; return; }
  if (box.firstElementChild) return;
  box.hidden = false;
  let tok = '';
  try {
    const r = await fetch('/api/claude/profiles?reveal=1');
    const jr = await r.json();
    const hit = (jr.profiles || []).find(x => x.name === _stApiModelsOpen);
    tok = (hit && hit.token) || '';
  } catch (_) { tok = ''; }
  // 取密钥期间用户可能已点了收起或换了方案：那就不挂了
  if (_stApiModelsOpen !== p.name || !box.isConnected || box.hidden) return;
  mountProfileModels(box, Object.assign({}, p, { token: tok }),
                     () => { delete box.dataset.dirty; renderProfiles(); },
                     () => { box.dataset.dirty = '1'; });
}

