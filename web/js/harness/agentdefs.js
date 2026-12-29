// harness agentdefs.js —— 子代理设置（管理页）的宿主：取清单、发动作、开模态。
// 清单与画法分离：画在 pop/agentdefs.jsx（React），这里只管问后端（GET/POST /api/harness/agent_defs）
// 与把结果交给组件。入口 openAgentDefs(mode)：不给 mode 是清单（任务管理面板的「子代理设置」），
// 'create' 直接落到新增表单（「新增子代理」）。会话号带给后端：项目级定义跟着会话工作目录走。
import { showBanner } from '../core/util.js';
import { nodes } from './domrefs.js';
import { _HG } from './base.js';
import { openModal } from './pop/modalroot.js';
import { AgentDefs } from './pop/agentdefs.js';

async function _fetchDefs(sid) {
  const q = sid ? ('?sid=' + encodeURIComponent(sid)) : '';
  try {
    const j = await (await fetch('/api/harness/agent_defs' + q)).json();
    return (j && j.ok) ? j : { ok: false, err: (j && j.err) || '读取失败', warn: (j && j.warn) || '' };
  } catch (e) {
    return { ok: false, err: '读取子代理定义失败：' + e, warn: '' };
  }
}

async function _postDef(body) {
  try {
    return await (await fetch('/api/harness/agent_defs', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })).json();
  } catch (e) {
    return { ok: false, err: '请求失败：' + e };
  }
}

/** 打开管理页。mode='create' 直接落到新增表单（任务面板的「新增子代理」入口）。 */
async function openAgentDefs(mode) {
  if (!nodes.wrap) return;
  const sid = _HG.sid || '';
  const defs = await _fetchDefs(sid);
  if (!defs.ok) { showBanner(defs.err || '读取子代理定义失败', 3000, true); return; }
  const saved = await openModal(nodes.wrap, AgentDefs, {
    view: { defs, sid, mode: mode || 'list' },
    on: {
      // 会话号统一带上：项目级定义（删、启停）要它才找得到定义目录
      post: (action, body) => _postDef({ ...body, action, sid }),
      refetch: () => _fetchDefs(sid),
    },
  }, '[data-hg-adf]');
  void saved;
}

export { openAgentDefs };
