// harness managers.js (v3.0 自 buildClaudeHarnessTab 拆出,定义体零改动,缩进保持原样)
import { ICO, ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';
import { _hgWrap, visBtnEl } from './state.js';
import { _HG, _HG_EYE } from './base.js';
import { hgModalTrack } from './modal.js';
  async function paintVisionBtn() {
    let j = null;
    try { j = await (await fetch('/api/harness/vision_status' +
      (_HG.sid ? '?sid=' + encodeURIComponent(_HG.sid) : ''))).json(); } catch(_) {}
    if (!visBtnEl) return;
    // v3.5.37（用户实锤「识图 MCP 还显示开着」误导）：后端按当前会话模型
    // 形态回 mode——多模态（inline）会话没有 MCP 识图工具，徽章显示
    // 「多模态直读」；非多模态会话才显示「已启用（MCP）」
    const _inline = j && j.mode === 'inline';
    const stTxt = !(j && j.ok && j.enabled) ? '未启用'
      : (_inline ? '多模态直读' : '已启用（MCP）');
    visBtnEl.innerHTML = _HG_EYE + ' 识图配置 <span class="hg-vstat ' +
      ((j && j.ok && j.enabled) ? 'ok' : 'off') + '">· ' + stTxt + '</span>';
  }
  function hgVisionManager(init) {
    return new Promise((resolve) => {
      const ov = document.createElement('div');
      ov.className = 'hg-modal-ov';
      const cfg = { ...(init.vision || {}) };
      const def = init.defaults || {};
      const models = init.models || [];
      const curModel = cfg.model || '';
      const opts = ['<option value=""' + (curModel ? '' : ' selected') + '>默认（' + 'glm-5.3-flash）</option>']
        .concat(models.map(m => `<option value="${esc(m)}"${m === curModel ? ' selected' : ''}>${esc(m)}</option>`))
        .join('');
      // v3.5.39（用户拍板「改成下拉选择」）→ v3.5.44（实锤「多点几次直接溢出
      // 屏幕了；要的是和上面同款下拉选择」）→ v3.5.46（草图重构定稿）：
      // 人工判定整块删除，并入模型行——模型下拉 + 🔍自动检测 + 强制指定
      // 三控件一行（强制指定=写 mm_user[name]=true 压过一切自动判定）
      ov.innerHTML = `<div class="hg-modal hg-modal-vision"><div class="hg-modal-title">识图配置</div>
        <div class="hg-modal-body hg-vision-hint">识图走 MCP 通道（analyze_image 工具，随会话常备，无后台进程）。此处配置 MCP 调用的识图模型与提示词，<b>保存即生效</b>。主会话模型是真多模态则直读，不经过这里。</div>
        <div class="hg-vision-row">
          <label class="hg-vision-switch"><input type="checkbox" data-hg-v-on${cfg.enabled ? ' checked' : ''} name="hg_v_on"> 启用识图</label>
          <span class="hg-vision-state" style="font-size:11px;color:var(--muted);">MCP 通道 · 无后台进程</span>
        </div>
        <label class="hg-vision-prompt-lab">识图模型（MCP 后端，需多模态；换 API 方案后在此重选）
          <div class="hg-vision-grid" style="align-items:center;margin-bottom:0;">
            <select name="hg_v_model" data-hg-v-model style="flex:1;min-width:0;">${opts}</select>
            <button class="btn ghost" data-hg-v-probe style="flex:none;font-size:11px;" title="自动检测：发张测试图让该模型读——答对颜色即多模态（结果缓存，二次点秒回）">自动检测</button>
            <button class="btn ghost" data-hg-v-force style="flex:none;font-size:11px;" title="强制指定：以你的判断为准——强制认为当前选中的模型是多模态（压过一切自动检测与缓存，探测抽风时用）；再点一次取消强制">强制指定</button>
          </div>
          <div data-hg-v-probe-out style="font-size:11px;color:var(--muted);margin-top:3px;min-height:14px;"></div>
        </label>
        <label class="hg-vision-prompt-lab">多模态模型名单（逗号分隔，模型下拉的识图标记以此为准；名单外的模型一律走 MCP 识图通道）
          <input autocomplete="off" name="hg_v_mm" class="hg-vision-mm" data-hg-v-mm spellcheck="false"
                 value="${esc((cfg.mm_extra || []).join(', '))}"
                 placeholder="如：glm-4.6, claude-sonnet-4-5（前缀匹配，填一个即可覆盖其 [1M] 变体）" name="hg_v_mm"></label>
        <label class="hg-vision-prompt-lab">识图提示词（作为识图请求的 system）
          <textarea name="hg_v_prompt" class="hg-vision-prompt" data-hg-v-prompt spellcheck="false"></textarea></label>
        <div class="hg-modal-acts"></div></div>`;
      const acts = ov.querySelector('.hg-modal-acts');
      // a455（第三轮审计 P2）：必须登记收口表。挂 _hgWrap 的弹窗随 wrap
      // 移除，但 Promise 永不 resolve——`await hgVisionManager()` /
      // `openSubagentCfg()` 之后的保存链永久挂起，闭包持整棵 DOM 泄漏。
      let close = (v) => { ov.remove(); resolve(v); };
      try {
        close = hgModalTrack(ov, close);
      } catch (_) {}
      const ta = ov.querySelector('[data-hg-v-prompt]');
      const modelEl = ov.querySelector('[data-hg-v-model]');
      const onEl = ov.querySelector('[data-hg-v-on]');
      const mmEl = ov.querySelector('[data-hg-v-mm]');
      // v3.5.46（用户拍板草图重构定稿）：模型行三控件——下拉 + 🔍自动检测 +
      // 「强制指定」按键。点击强制=写 mm_user[当前模型]=true（压过一切自动
      // 判定与缓存，探测抽风时用）；再点一次取消强制。原人工判定区块
      // （多行手写/行式下拉）随本重构删除
      const forceEl = ov.querySelector('[data-hg-v-force]');
      const _mmUser = cfg.mm_user || {};
      ta.value = cfg.mcp_prompt || def.mcp_prompt || '';   // v3.5.49 补回：v3.5.46 重构时漏搬——textarea 恒空, 保存空值会覆盖用户提示词
      const _normEq = (a, b) => {
        const n = x => String(x || '').split('[')[0].trim().toLowerCase();
        return n(a) && n(a) === n(b);
      };
      const _forcedKey = () => Object.keys(_mmUser).find(k => _mmUser[k] === true && _normEq(k, modelEl.value));
      const _forcePaint = () => {
        const on = !!_forcedKey();
        forceEl.textContent = on ? '已强制 ✓' : '强制指定';
        forceEl.classList.toggle('primary', on);
      };
      forceEl.onclick = () => {
        const m = modelEl.value.trim();
        if (!m) { forceEl.title = '请先在左侧下拉选择模型'; return; }
        const k = _forcedKey();
        if (k) { delete _mmUser[k]; }          // 已强制 → 取消
        else { Object.keys(_mmUser).forEach(x => { if (_normEq(x, m)) delete _mmUser[x]; });
               _mmUser[m.toLowerCase()] = true; }
        _forcePaint();
        forceEl.title = on_text();
        function on_text() {
          return _forcedKey() ? '已强制为多模态（压过一切自动判定）——再点一次取消'
                              : '未强制——点击强制认为该模型是多模态';
        }
      };
      _forcePaint();
      // v2.25：运行时探测——发张纯红测试图让该模型 Read，答对即多模态并
      // 自动并入名单（后端缓存，二次点秒回）。拿不准网关模型名是什么能力
      // 时点一下就行，不用猜也不用记。
      const probeBtn = ov.querySelector('[data-hg-v-probe]');
      const probeOut = ov.querySelector('[data-hg-v-probe-out]');
      probeBtn.onclick = async () => {
        const m = modelEl.value.trim() || init.default_model || '';
        if (!m) { probeOut.textContent = '请先在上方选择识图模型'; return; }
        probeBtn.disabled = true;
        probeOut.textContent = '探测中——直读测试（真多模态检测），约 5~60s…';
        try {
          const r = await fetch('/api/harness/mm_probe', {method:'POST',
            headers:{'Content-Type':'application/json'}, body: JSON.stringify({model: m})});
          const j = await r.json();
          if (j && j.ok) {
            // v2.28.1 两态：inline ✅ 真多模态 / mcp 🔧 走 MCP 通道（默认）
            const icon = j.mode === 'inline'
              ? '<span style="vertical-align:-2.5px">' + ICO16.check + '</span>'
              : '<span style="vertical-align:-2.5px">' + ICO16.gear + '</span>';   // a261：状态图标位（动态 msg 走 esc 防 注入）
            probeOut.innerHTML = icon + ' ' + esc(j.msg || '') + (j.cached ? '（缓存）' : '');
            if (j.mode === 'inline') {
              const cur = (mmEl.value || '').split(/[,，;；\n]/).map(s => s.trim()).filter(Boolean);
              if (!cur.some(x => m === x || m.startsWith(x) || x.startsWith(m)))
                mmEl.value = ((mmEl.value || '').replace(/\s+$/, '') ? mmEl.value.replace(/\s+$/, '') + ', ' : '') + m;
            }
          } else probeOut.textContent = '探测失败：' + ((j && j.err) || '未知');
        } catch(e) { probeOut.textContent = '探测失败：' + e; }
        probeBtn.disabled = false;
      };
      const mkBtn = (label, primary, fn) => {
        const b = document.createElement('button');
        b.className = 'btn' + (primary ? ' primary' : '');
        b.textContent = label; b.onclick = fn;
        acts.appendChild(b);
        return b;
      };
      mkBtn('取消', false, () => close(null));
      mkBtn('恢复默认提示词', false, () => { ta.value = def.mcp_prompt || ''; ta.focus(); });
      mkBtn('保存', true, () => close({
        enabled: onEl.checked,
        model: modelEl.value.trim(),
        mcp_prompt: ta.value.trim(),
        // v2.25：多模态手补名单随保存落盘（后端按前缀匹配，覆盖 [1M] 变体）
        mm_extra: (ov.querySelector('[data-hg-v-mm]').value || '')
          .split(/[,，;；\n]/).map(s => s.trim()).filter(Boolean),
        // v3.5.46：人工判定表——「强制指定」按键点击时已实时写 _mmUser
        // （toggle 强制/取消），保存时原样落盘
        mm_user: _mmUser,
        // v3.5.19：model_map 端点映射退役——识图模型就是上面的主选择框
      }));
      ov.addEventListener('click', (e) => { if (e.target === ov) close(null); });
      ov.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(null); });
      _hgWrap.appendChild(ov);
      modelEl.focus();
    });
  }
  /** 子代理模型面板问后端「按哪一家算」：面板顶部选了方案就按它；否则当前会话所属的
   *  方案；还没发消息的新会话没有会话号，按它在模型菜单里预选的方案（第一条消息发出去
   *  时会话就建在它上面）。都不带的话后端给的是默认方案——面板显示的与保存写进去的就
   *  都是用户没给这个会话选的那一家。 */
  function _subagentQuery(vendor, sid, picked) {
    if (vendor) return '?name=' + encodeURIComponent(vendor);
    if (sid) return '?sid=' + encodeURIComponent(sid);
    return picked ? ('?name=' + encodeURIComponent(picked)) : '';
  }
  async function openSubagentCfg(vendor) {
    // vendor：面板顶部「方案」下拉选中的方案名；不给 = 当前会话所属方案那一份（带 sid 时
    // 后端按会话算）。多方案并存（用户令 2026-12-06）：每个方案有自己的子代理
    // 模型，不用先把会话切过去再配——面板里换方案即换一份。
    // 只认字符串：被当成点击处理函数调用时进来的是事件对象，不能拿去拼查询串
    vendor = typeof vendor === 'string' ? vendor.trim() : '';
    let groups = [];
    try { groups = ((await (await fetch('/api/harness/models')).json()).groups) || []; } catch(_) {}
    const q = _subagentQuery(vendor, _HG.sid, _HG.vendor);
    let j = null;
    try { j = await (await fetch('/api/harness/subagent_model' + q)).json(); } catch(_) {}
    if (!j || !j.ok) { showBanner((j && j.err) || '读取子代理模型配置失败', 3000, true); return; }
    // 当前会话用了别的方案（或下拉选了它）时，后端按那一家解析并带回 name 与
    // is_default=false——保存只改它自己的子代理模型。默认方案也有名字，是不是默认
    // 方案只认 is_default（2026-12-07 浏览器实测抓到：按「有没有名字」判，默认方案
    // 也被当成别的方案，弹窗错显「这是方案「…」自己的」）
    const scoped = j.is_default === false;
    const dflt = groups.find(g => g.active);
    const saved = await hgSubagentManager(j, vendor, dflt ? dflt.name : '', groups.map(g => g.name));
    if (saved === null) return;                 // 取消不动
    // 面板里换了方案就重开一份。按「有没有这个键」判，不按值的真假——切回默认方案时
    // 值是空串，按真假判会当成没换方案，接着把上一家方案的值原样保存一遍
    if (saved && typeof saved.__switch === 'string') return openSubagentCfg(saved.__switch);
    const body = scoped ? {name: j.name, subagent_model: saved.subagent_model} : saved;
    try {
      const r = await fetch('/api/harness/subagent_model', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
      const jr = await r.json();
      if (!jr.ok) { showBanner(jr.err || '保存失败', 3000, true); return; }
      // 后端已同步激活方案快照的子代理模型（来回切方案不再还原）；同步失败显式告警
      if (jr.sync_err) showBanner(jr.sync_err, 7000, true);
      // 模型是随会话进程下发的：活着的会话要到下一条消息（换进程）才按新值派发
      const who = scoped ? '方案「' + j.name + '」的子代理模型' : '子代理模型';
      showBanner(who + (saved.subagent_model
        ? '已保存为 ' + saved.subagent_model + '——活着的会话从下条消息起按新模型派发'
        : '已改为不指定——用方案自带的子代理档位，没有就跟随主会话模型；活着的会话从下条消息起生效')
        + (jr.synced ? '；方案「' + jr.synced + '」快照已同步' : ''), 4600);
    } catch(e) { showBanner('保存失败：' + e, 3000, true); }
  }
  function hgSubagentManager(init, picked, dfltName, vendors) {
    return new Promise((resolve) => {
      const ov = document.createElement('div');
      ov.className = 'hg-modal-ov';
      // 多方案并存：当前会话在别的方案上（或下拉选了它）——面板只管它自己的子代理模型
      const scoped = init.is_default === false;
      const models = init.models || [];
      const cur = init.chosen || '';
      const ms = models.slice();
      if (cur && !ms.includes(cur)) ms.push(cur);   // 配置值不在当前方案表也保留可选项
      // 留空时会用的（后端 fallback）：方案快照自带的子代理档位；空 = 跟随主会话模型。
      // 指定了的时候 subagent 就是指定值，不能拿它当「留空后的值」
      const fb = String(init.fallback || '').trim();
      const emptyTxt = fb ? fb : '跟随主会话模型';
      // 「当前」一行：指定了就说指定的是什么（不在这一家表里的，如实说实际按哪个派发）
      const resolved = String(init.subagent || '').trim();
      const _bare = m => String(m || '').split('[')[0].trim();
      const curTxt = cur
        ? '指定 ' + cur + (resolved && _bare(resolved) !== _bare(cur) ? '，实际按 ' + resolved + ' 派发' : '')
        : (fb ? '没指定，用方案自带的 ' + fb : '没指定，跟随主会话模型');
      const opts = ['<option value=""' + (cur ? '' : ' selected') + '>默认（' + esc(emptyTxt) + '）</option>']
        .concat(ms.map(m => `<option value="${esc(m)}"${m === cur ? ' selected' : ''}>${esc(m)}</option>`))
        .join('');
      // 面板顶部的「方案」下拉——每个方案一份子代理模型。第一项是默认方案，其余是
      // 别的方案。第一项的值用默认方案的名字而不是空串：入口那里的空串表示「按当前
      // 会话判」，在别的方案的会话里选它等于没选
      const _vlist = [[dfltName || '', dfltName ? '默认方案 · ' + dfltName : '默认方案']]
        .concat((vendors || []).filter(n => n !== dfltName).map(n => [n, n]));
      // 下拉选中的就是正在看的那一份：入口没给方案名（后端按会话号判出来的方案）时用带回的 name
      const viewing = picked || init.name || dfltName || '';
      const vendorSel = _vlist.length > 1
        ? `<select class="hg-subagent-vendor" data-hg-sa-vendor title="每个方案有自己的子代理模型——换一个方案就换一份">${_vlist.map(([v, t]) =>
            `<option value="${esc(v)}"${viewing === v ? ' selected' : ''}>${esc(t)}</option>`).join('')}</select>`
        : '';
      ov.innerHTML = `<div class="hg-modal hg-modal-vision hg-subagent"><div class="hg-modal-title"><span style="vertical-align:-2.5px">${ICO16.robot}</span> 子代理模型${vendorSel}</div>
        <div class="hg-modal-body">
          ${scoped ? `<div class="hg-subagent-note" data-hg-sa-scope>这是方案「${esc(init.name)}」自己的子代理模型——用着它的会话按这里派的模型走。</div>` : ''}
          <div class="hg-vision-hint">通用子代理 = 会话用 Task 派出去、定义里没写 model 的那一类（探查 / 搜索 / 并行小任务）。这里指定它用的模型，<b>保存后活着的会话从下条消息起生效</b>。团队里派出的成员会话不在这里配——按「任务管理 → 编队」里岗位配的方案与模型走，没配的跟负责人。</div>
          <label class="hg-vision-prompt-lab">通用子代理的模型
            <select name="hg_sa_model" data-hg-sa-model class="hg-subagent-model" title="Task 派出去的通用子代理（探查 / 搜索 / 并行任务，定义里没写 model 的那一类）用的模型。留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型">${opts}</select>
          </label>
          <div class="hg-subagent-note">留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型。当前：<b>${esc(curTxt)}</b>；方案的默认模型：${esc(init.default_model || '未设置')}</div>
        </div>
        <div class="hg-modal-acts"></div></div>`;
      const acts = ov.querySelector('.hg-modal-acts');
      // a455（第三轮审计 P2）：必须登记收口表。挂 _hgWrap 的弹窗随 wrap
      // 移除，但 Promise 永不 resolve——`await hgVisionManager()` /
      // `openSubagentCfg()` 之后的保存链永久挂起，闭包持整棵 DOM 泄漏。
      let close = (v) => { ov.remove(); resolve(v); };
      try {
        close = hgModalTrack(ov, close);
      } catch (_) {}
      const mkBtn = (label, primary, fn) => {
        const b = document.createElement('button');
        b.className = 'btn' + (primary ? ' primary' : '');
        b.textContent = label; b.onclick = fn;
        acts.appendChild(b);
        return b;
      };
      mkBtn('取消', false, () => close(null));
      const _vs = ov.querySelector('[data-hg-sa-vendor]');
      if (_vs) _vs.onchange = () => close({ __switch: _vs.value });
      mkBtn('保存', true, () => close({
        // 空串 = 不指定（跟随方案的子代理档位 / 主会话模型）
        subagent_model: ov.querySelector('[data-hg-sa-model]').value.trim(),
      }));
      ov.addEventListener('click', (e) => { if (e.target === ov) close(null); });
      ov.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(null); });
      _hgWrap.appendChild(ov);
      ov.querySelector('[data-hg-sa-model]').focus();
    });
  }

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { hgVisionManager, openSubagentCfg, paintVisionBtn };
