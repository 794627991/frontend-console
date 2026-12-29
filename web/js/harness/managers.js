// harness managers.js：子代理模型弹窗（hgSubagentManager / openSubagentCfg）。弹窗的外壳是模态机制的（pop/modalroot.js），
// 里面的内容是 React 画的（pop/subagent.jsx）；这里管问后端、保存与提示。
import { showBanner } from '../core/util.js';
import { nodes } from './domrefs.js';
import { _HG } from './base.js';
import { openModal } from './pop/modalroot.js';
import { SubagentCfg } from './pop/subagent.js';
import { subagentView } from './composer/model.js';
import { _hgAgentModelsFetch } from './panel.js';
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
    // 「改成跟随当前模型」：把定义文件里表外模型名的那个子代理改成 inherit（后端写前备份、写后回读）；
    // 改完重开面板刷新名单
    if (saved && typeof saved.__fix === 'string') return _agentModelFix(saved.__fix, vendor);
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
  async function _agentModelFix(type, vendor) {
    // 与面板打开时同一套方案来源（vendor 面板选的 > _HG.sid 会话 > _HG.vendor 新会话预选）
    const body = { type };
    if (vendor) body.name = vendor;
    else if (_HG.sid) body.sid = _HG.sid;
    else if (_HG.vendor) body.name = _HG.vendor;
    try {
      const r = await fetch('/api/harness/agent_model_fix', { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const jr = await r.json();
      if (!jr || !jr.ok) { showBanner((jr && jr.err) || '改成跟随当前模型失败', 4000, true); return; }
      showBanner('子代理「' + jr.type + '」的模型已从 ' + jr.from + ' 改成跟随当前模型（inherit）', 4600);
      try { _hgAgentModelsFetch(true); } catch (_) {}
    } catch (e) { showBanner('改成跟随当前模型失败：' + e, 3000, true); return; }
    return openSubagentCfg(vendor);
  }
  function hgSubagentManager(init, picked, dfltName, vendors) {
    const view = subagentView(init, picked, dfltName, vendors);
    // 定义文件里写了 model、基座却不认这个写法、当没写（跟随主会话）的子代理（后端单列）。只说一声，
    // 没有可改的：要指定模型得按基座认的写法写。名字照显示，看得出定义里写的是什么
    view.followingDefs = (init.following_defs || []).map((d) => ({ type: d.type, model: d.model }));
    return openModal(nodes.wrap, SubagentCfg, { view }, '[data-hg-sa-model]');
  }

export { openSubagentCfg };
