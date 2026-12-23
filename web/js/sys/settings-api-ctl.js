// 设置页「API 配置」分区控制器：连接向导挂载、手动表单（Token / BASE_URL / 模型映射 /
// 上下文窗口）、模型探测与下拉浮层、配置方案卡（设为默认 / 模型表 / 删除 / 改名 / 新建）、
// 打开 settings.json、恢复默认配置。React 渲染层在 settings-api.jsx。
import { showBanner } from '../core/util.js';
import { _ddConfirm } from '../core/dialog.js';
import { openFileSmart } from '../editor/editor.js';
import { mountConnectWizard } from './api-connect.js';
import { createStore } from '../core/store.js';
import { bindProfiles, apiProfState } from './settings-profiles-ctl.js';

// 新建配置模式（状态单一来源 apiProfState.newMode，方案卡控制器也会置它）：
// 表单全空白，保存=写 settings.json + 存为新方案一步完成。
let _stApiModels = null;      // 探测到的模型 id 列表（下拉浮层源）
// 整页重渲信号：v 自增让渲染层换 key 重挂（等价旧实现的整块 innerHTML 重建）
export const apiStore = createStore({ v: 0, newMode: false });
function bump() { apiStore.set({ v: apiStore.get().v + 1, newMode: !!apiProfState.newMode }); }
export { bump as bumpApiPane };

const EYE_OPEN_SVG = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"></path>
      <circle cx="12" cy="12" r="3"></circle>
    </svg>`;
const EYE_OFF_SVG = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"></path>
      <line x1="1" y1="1" x2="23" y2="23"></line>
    </svg>`;
export { EYE_OPEN_SVG };

// 模型映射框：下拉浮层 + [1M] 开关。hooks = { sync1mState 由内部管；onPick 无 }
function bindModelMap(pane) {
  // ---- 模型下拉浮层：自绘浮层，点击输入框即弹列表 ----
  let mdlPop = null;
  const closeMdlPop = () => { if (mdlPop) { mdlPop.remove(); mdlPop = null; } };
  // 列表有效性只归「获取模型」按钮管：成功才有列表，失败/改地址即作废
  const invalidateModels = () => {
    if (!_stApiModels) return;
    _stApiModels = null;
    closeMdlPop();
    const out = pane.querySelector('#apiProbeOut');
    if (out) out.textContent = '获取模型后，模型映射框可直接下拉选择';
  };
  const openMdlPop = (inp) => {
    closeMdlPop();
    if (!_stApiModels || !_stApiModels.length) return;
    mdlPop = document.createElement('div');
    mdlPop.className = 'mdl-pop';
    const r = inp.getBoundingClientRect();
    mdlPop.style.left = r.left + 'px';
    mdlPop.style.top = (r.bottom + 4) + 'px';
    mdlPop.style.minWidth = Math.max(r.width, 230) + 'px';
    const escHtml = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    mdlPop.innerHTML = _stApiModels.map(m =>
      `<div class="mdl-pop-item" data-v="${escHtml(m)}">${escHtml(m)}</div>`).join('');
    document.body.appendChild(mdlPop);
    mdlPop.querySelectorAll('.mdl-pop-item').forEach(it => {
      it.onclick = () => {
        inp.value = it.dataset.v;
        sync1mState();
        closeMdlPop();
      };
    });
  };
  pane.querySelectorAll('[data-mk]').forEach(inp => {
    inp.addEventListener('focus', () => openMdlPop(inp));
    inp.addEventListener('input', sync1mState);
  });
  // 改了 BASE_URL 或 Token，上次拉到的列表就是别的网关的了——立即作废
  pane.querySelector('#apiBaseUrl').addEventListener('input', invalidateModels);
  pane.querySelector('#apiTokenInput').addEventListener('input', invalidateModels);
  // 关闭监听单例化：每次渲染都往 document 加一枚监听会累积——重绑前先移除
  if (pane._mdlPopCloser) document.removeEventListener('click', pane._mdlPopCloser);
  pane._mdlPopCloser = (e) => {
    if (!mdlPop) return;
    if (mdlPop.contains(e.target)) return;                              // 点列表项：选择逻辑自己处理
    if (e.target.closest && e.target.closest('[data-mk]')) return;      // 点另一个框：focus 已重开浮层
    closeMdlPop();
  };
  document.addEventListener('click', pane._mdlPopCloser);
  pane.__cleanup = () => {
    document.removeEventListener('click', pane._mdlPopCloser);
    closeMdlPop();
  };
  // ---- [1M] 开关：给该档模型名加/去 [1M] 后缀（网关按此后缀给百万级上下文）----
  function sync1mState() {
    pane.querySelectorAll('[data-mk1m]').forEach(btn => {
      const inp = pane.querySelector(`[data-mk="${btn.dataset.mk1m}"]`);
      const on = /\[1M\]\s*$/i.test(inp.value || '');
      btn.style.color = on ? 'var(--accent)' : '';
      btn.style.borderColor = on ? 'var(--accent)' : '';
    });
  }
  pane.querySelectorAll('[data-mk1m]').forEach(btn => {
    btn.onclick = (e) => {
      e.preventDefault();
      const inp = pane.querySelector(`[data-mk="${btn.dataset.mk1m}"]`);
      const has = /\[1M\]\s*$/i.test(inp.value || '');
      const base = (inp.value || '').replace(/\s*\[1M\]\s*$/i, '');
      inp.value = has ? base : base + '[1M]';
      sync1mState();
    };
  });
  sync1mState();
  return { closeMdlPop, sync1mState, invalidateModels };
}

export function bindApiPane(pane, opts) {
  const rerender = () => bump();
  const NEW = !!(opts && opts.newMode);
  const tokEl = pane.querySelector('#apiTokenInput');
  const eyeEl = pane.querySelector('#apiTokenEye');
  // 眼睛图标随状态切换（SSH 密码框同款语义：明文可见=开眼，掩码/隐藏=划线眼）
  const syncEye = () => {
    const showing = tokEl.dataset.mode === 'full' || tokEl.dataset.mode === 'edit';
    eyeEl.innerHTML = showing ? EYE_OPEN_SVG : EYE_OFF_SVG;
    eyeEl.title = showing ? 'Token 可见中，点击隐藏' : 'Token 已隐藏，点击显示';
  };
  let tokenFull = '';        // 完整 token（GET 拿到；眼睛显示 / 获取模型用）
  const setTokMasked = () => {
    if (!tokenFull) { tokEl.value = ''; tokEl.dataset.mode = 'empty'; syncEye(); return; }
    const masked = tokenFull.length > 16 ? tokenFull.slice(0, 8) + '…' + tokenFull.slice(-4) : '已设置';
    tokEl.value = masked; tokEl.dataset.mode = 'masked'; tokEl.style.color = 'var(--muted)';
    syncEye();
  };
  const setTokFull = () => {
    tokEl.value = tokenFull; tokEl.dataset.mode = 'full'; tokEl.style.color = '';
    syncEye();
  };
  const refresh = async () => {
    try {
      const j = await (await fetch('/api/claude/api_config')).json();
      tokenFull = j.token || '';
      if (!NEW) {
        if (j.has_token) setTokMasked();
        else { tokEl.value = ''; tokEl.dataset.mode = 'empty'; tokEl.style.color = ''; }
      } else { tokEl.dataset.mode = 'edit'; }
      pane.querySelector('#apiBaseUrl').value = NEW ? '' : (j.base_url || '');
      pane.querySelector('#apiBaseUrl').placeholder = NEW ? 'http://…（新方案的网关地址）'
        : ((j.base_url || j.default_base_url) + '（当前）');
      const models = NEW ? {} : (j.models || {});
      pane.querySelectorAll('[data-mk]').forEach(i => {
        i.value = models[i.dataset.mk] || '';
        i.placeholder = NEW ? '新方案的模型' : (models[i.dataset.mk] ? '当前 ' + models[i.dataset.mk] : '未设置');
      });
      const fill = (sel, v) => {
        const el = pane.querySelector(sel);
        el.value = NEW ? '' : (v || '');
        el.placeholder = NEW ? '新方案的值' : (v ? '当前 ' + v : '未设置');
      };
      fill('#apiCtxWindow', j.ctx_window); fill('#apiMaxCtx', j.max_ctx); fill('#apiCompactPct', j.compact_pct);
      pane.querySelector('#apiNote').textContent = 'settings.json 路径：' + j.settings_path;
    } catch(e) { tokEl.placeholder = '读取失败: ' + e; }
    invalidateModels();   // 重渲/切方案后 base_url 已换人，旧列表一律作废，须重新获取
  };
  const modelCtl = bindModelMap(pane);
  const { invalidateModels } = modelCtl;
  // Token 眼睛：掩码 ↔ 完整值切换（用户手输新 token 时不动值，只提示）
  eyeEl.onclick = () => {
    const m = tokEl.dataset.mode;
    if (m === 'masked') setTokFull();
    else if (m === 'full') setTokMasked();
    else showBanner(m === 'edit' ? '正在输入新 Token——保存时以此为准' : '当前没有已配置的 Token', 2600);
  };
  tokEl.addEventListener('input', () => { tokEl.dataset.mode = 'edit'; tokEl.style.color = ''; syncEye(); });
  syncEye();   // 初始态图标（掩码=划线眼）
  // 获取模型：base_url + token 拉网关模型列表 → datalist 下拉
  pane.querySelector('#apiProbe').onclick = async () => {
    const probeBtn = pane.querySelector('#apiProbe');
    const out = pane.querySelector('#apiProbeOut');
    const base = pane.querySelector('#apiBaseUrl').value.trim();
    const tok = tokEl.dataset.mode === 'edit' ? tokEl.value.trim() : tokenFull;
    if (!base || !tok) { showBanner('获取模型需要 BASE_URL 和 Token 都已填写', 3500, true); return; }
    probeBtn.disabled = true;
    out.textContent = '探测中——正在向网关拉取模型列表…';
    try {
      const r = await fetch('/api/claude/models_probe', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({base_url: base, token: tok})});
      const j = await r.json();
      if (j.ok && (j.models || []).length) {
        _stApiModels = j.models;
        // template 非空 = 这家不提供模型清单接口，后端给的是它固有的那几档——这一步没验证
        // 密钥，别写成「获取到」让人以为密钥是通的
        out.textContent = j.template
          ? '✓ 这家不提供模型清单接口——已给出它固有的 ' + j.models.length + ' 个模型，模型映射框可下拉选择；密钥是否有效以连接结果为准'
          : '✓ 获取到 ' + j.models.length + ' 个模型——模型映射框已可下拉选择';
      } else {
        invalidateModels();
        out.textContent = '✗ 获取失败：' + (j.err || '网关未返回模型列表') + '——模型映射框不可下拉';
      }
    } catch(e) { invalidateModels(); out.textContent = '✗ 获取失败：' + e + '——模型映射框不可下拉'; }
    probeBtn.disabled = false;
  };
  refresh();
  // 向导连上之后整页重渲：下面的手动表单、方案列表跟着换成新配好的值。
  // 连接是异步的（最长约半分钟）：期间用户可能已切到别的分区、或关了设置页——那就别把
  // 人家顶回来，下次进本分区时自然渲染新状态（向导卡的容器已不在页面上 = 本分区已经不是当前内容）
  mountConnectWizard(pane.querySelector('#aiWizard'), {
    onDone: (host) => {
      apiProfState.newMode = false;
      // 连着向导的这段时间用户可能已切到别的分区：不把人家顶回来，但仓库里的 newMode 也要同步，
      // 否则切回 API 分区时仍按「新建中」渲染
      if (host && host.isConnected === false) { apiStore.set({ newMode: false }); return; }
      rerender();
    },
  });
  // 整卡保存——token/base_url/模型映射/上下文窗口一次提交（空串=不改）
  // 新建模式：保存=写 settings.json + 按方案名存为新方案，一步完成
  pane.querySelector('#apiSaveAll').onclick = async () => {
    const models = {};
    pane.querySelectorAll('[data-mk]').forEach(i => { models[i.dataset.mk] = i.value.trim(); });
    const body = {
      token: tokEl.dataset.mode === 'edit' ? tokEl.value.trim() : '',
      base_url: pane.querySelector('#apiBaseUrl').value.trim(),
      models,
      ctx_window: pane.querySelector('#apiCtxWindow').value.trim(),
      max_ctx: pane.querySelector('#apiMaxCtx').value.trim(),
      compact_pct: pane.querySelector('#apiCompactPct').value.trim(),
    };
    if (NEW) {
      const name = pane.querySelector('#profName').value.trim();
      if (!name) { showBanner('请先填写方案名——新配置将保存为该方案', 4000, true); return; }
      if (!body.token && !tokenFull) { showBanner('新方案需要填写 Token', 4000, true); return; }
      if (!body.base_url) { showBanner('新方案需要填写 BASE_URL', 4000, true); return; }
      try {
        const r = await fetch('/api/claude/api_config', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
        const j = await r.json();
        if (!j.ok) { showBanner('保存失败: ' + (j.err || ''), 4000, true); return; }
        const r2 = await fetch('/api/claude/profiles/save', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify({name})});
        const j2 = await r2.json();
        if (!j2.ok) { showBanner('配置已写入 settings.json，但存方案失败: ' + (j2.err || ''), 6000, true); return; }
        // 保存新方案后立即把它设为默认：不切的话 active 仍指旧方案而 settings 已是新方案内容，
        // 用户接着点普通「保存配置」会把新方案内容同步进旧方案快照（污染）。
        const r3 = await fetch('/api/claude/profiles/apply', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify({name})});
        let j3 = null;
        try { j3 = await r3.json(); } catch(_) {}
        apiProfState.newMode = false;
        if (!j3 || !j3.ok) {
          showBanner('新方案「' + name + '」已保存，但没能自动设为默认（' + ((j3 && j3.err) || '网络错误') + '）——请到方案列表手动点「设为默认」后再做其它修改', 8000, true);
        } else {
          if (j3.warning) showBanner(j3.warning, 9000, true);
          showBanner('新方案「' + name + '」已保存并设为默认——之后在这里点「保存配置」都会同步到它', 5000);
        }
        rerender();
      } catch(e) { showBanner('保存失败: ' + e, 4000, true); }
      return;
    }
    try {
      // sync_active 只在普通保存分支传（新建分支共用 body——那边 active 还指着旧方案）
      const r = await fetch('/api/claude/api_config', {method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({...body, sync_active: true})});
      const j = await r.json();
      if (!j.ok) { showBanner('保存失败: ' + (j.err || ''), 4000, true); return; }
      showBanner(j.synced ? ('API 配置已保存，方案「' + j.synced + '」快照已同步——来回切方案不再还原')
        : 'API 配置已保存——新开的 Claude 会话生效', j.synced ? 4500 : 4000);
      if (j.sync_err) showBanner(j.sync_err, 7000, true);
      setTokMasked();
      refresh();
    } catch(e) { showBanner('保存失败: ' + e, 4000, true); }
  };
  if (NEW) pane.querySelector('#apiNewCancel').onclick = () => {
    apiProfState.newMode = false; bump();
  };
  // ---- 配置方案卡（profiles）——独立控制器，共享模块状态 ----
  bindProfiles(pane, { refresh, bump });
  pane.querySelector('#apiOpenSettings').onclick = async () => {
    // 工具内打开（Monaco 编辑器），不是资源管理器——用户要直接改
    try {
      const j = await (await fetch('/api/claude/api_config')).json();
      if (j.settings_path) openFileSmart(j.settings_path, 'auto');
      else showBanner('未获取到 settings.json 路径', 3000, true);
    } catch(_) { showBanner('打开失败', 3000, true); }
  };
  pane.querySelector('#apiProvision').onclick = async () => {
    const ok = await _ddConfirm('恢复 Claude 默认配置',
      '补全 settings.json 缺省项（已有配置不动）+ statusline.py 缺了就铺上 + 把工具自带的 MCP（serial-console-pro）注册进 ~/.claude.json 并授权？\n\n同事机器装完工具后 Claude Code 里用不了自带 MCP，点这个即可修好。');
    if (!ok) return;
    try {
      const r = await fetch('/api/claude/provision', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({})});
      const j = await r.json();
      showBanner(j.ok ? ('已完成：' + (j.notes || []).join('、')) : '恢复失败', 5000, !j.ok);
    } catch(e) { showBanner('恢复失败: ' + e, 4000, true); }
  };
}
