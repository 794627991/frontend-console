// harness managers.js：子代理模型弹窗（hgSubagentManager / openSubagentCfg）。
import { ICO, ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';
import { _hgWrap } from './state.js';
import { _HG } from './base.js';
import { hgModalTrack } from './modal.js';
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
    // 后端按会话算）。多方案并存（用户令）：每个方案有自己的子代理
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
    // 方案只认 is_default（浏览器实测抓到：按「有没有名字」判，默认方案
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
      ov.innerHTML = `<div class="hg-modal hg-modal-cfg hg-subagent"><div class="hg-modal-title"><span style="vertical-align:-2.5px">${ICO16.robot}</span> 子代理模型${vendorSel}</div>
        <div class="hg-modal-body">
          ${scoped ? `<div class="hg-subagent-note" data-hg-sa-scope>这是方案「${esc(init.name)}」自己的子代理模型——用着它的会话按这里派的模型走。</div>` : ''}
          <div class="hg-cfg-hint">通用子代理 = 会话用 Task 派出去、定义里没写 model 的那一类（探查 / 搜索 / 并行小任务）。这里指定它用的模型，<b>保存后活着的会话从下条消息起生效</b>。团队里派出的成员会话不在这里配——按「任务管理 → 编队」里岗位配的方案与模型走，没配的跟负责人。</div>
          <label class="hg-cfg-label">通用子代理的模型
            <select name="hg_sa_model" data-hg-sa-model class="hg-subagent-model" title="Task 派出去的通用子代理（探查 / 搜索 / 并行任务，定义里没写 model 的那一类）用的模型。留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型">${opts}</select>
          </label>
          <div class="hg-subagent-note">留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型。当前：<b>${esc(curTxt)}</b>；方案的默认模型：${esc(init.default_model || '未设置')}</div>
        </div>
        <div class="hg-modal-acts"></div></div>`;
      const acts = ov.querySelector('.hg-modal-acts');
      // 必须登记收口表：挂 _hgWrap 的弹窗随 wrap
      // 移除，但 Promise 永不 resolve——`openSubagentCfg()` 之后的
      // 保存链永久挂起，闭包持整棵 DOM 泄漏。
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

export { openSubagentCfg };
