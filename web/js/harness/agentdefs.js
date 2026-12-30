// harness agentdefs.js —— 子代理设置（管理页）的宿主：取清单、发动作、开模态。
// 清单与画法分离：画在 pop/agentdefs.jsx（React），这里只管问后端（GET/POST /api/harness/agent_defs、
// /api/harness/subagent_model）与把结果交给组件。入口 openAgentDefs(mode)：不给 mode 是清单（任务管理
// 面板的「子代理设置」），'create' 直接落到新增表单（「新增子代理」）。会话号带给后端：项目级定义跟着
// 会话工作目录走。
import { showBanner } from '../core/util.js';
import { nodes } from './domrefs.js';
import { _HG } from './base.js';
import { openModal } from './pop/modalroot.js';
import { AgentDefs } from './pop/agentdefs.js';
import { subagentView } from './composer/model.js';

async function _fetchDefs(sid) {
  const q = sid ? ('?sid=' + encodeURIComponent(sid)) : '';
  try {
    const j = await (await fetch('/api/harness/agent_defs' + q)).json();
    if (!(j && j.ok)) return { ok: false, err: (j && j.err) || '读取失败', warn: (j && j.warn) || '' };
    // 通用子代理模型（每个方案一份）并入这一页：跟子代理定义清单一起拉，视图模型复用 subagentView
    const sm = await _fetchSubModel(sid);
    if (sm) j.sub_model = sm;
    return j;
  } catch (e) {
    return { ok: false, err: '读取子代理定义失败：' + e, warn: '' };
  }
}

/** 拉通用子代理模型：不给 vendor 按会话算（sid），给了 vendor 就按那个方案算。 */
async function _fetchSubModel(sid, vendor) {
  try {
    let groups = [];
    try { groups = ((await (await fetch('/api/harness/models')).json()).groups) || []; } catch (_) {}
    const q = vendor ? ('?name=' + encodeURIComponent(vendor))
      : sid ? ('?sid=' + encodeURIComponent(sid))
        : (_HG.vendor ? ('?name=' + encodeURIComponent(_HG.vendor)) : '');
    const j = await (await fetch('/api/harness/subagent_model' + q)).json();
    if (!j || !j.ok) return null;
    const dflt = groups.find((g) => g.active);
    return Object.assign({ raw: j, vendors: groups.map((g) => g.name) },
      subagentView(j, '', dflt ? dflt.name : '', groups.map((g) => g.name)));
  } catch (_) {
    return null;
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

async function _saveSubModel(vendor, model) {
  const body = vendor ? { name: vendor, subagent_model: model } : { subagent_model: model };
  try {
    return await (await fetch('/api/harness/subagent_model', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })).json();
  } catch (e) {
    return { ok: false, err: '保存失败：' + e };
  }
}

/** 打开管理页。mode='create' 直接落到新增表单（任务面板的「新增子代理」入口）。 */
async function openAgentDefs(mode) {
  if (!nodes.wrap) return;
  const sid = _HG.sid || '';
  const defs = await _fetchDefs(sid);
  if (!defs.ok) { showBanner(defs.err || '读取子代理定义失败', 3000, true); return; }
  let curDefs = defs;
  const saved = await openModal(nodes.wrap, AgentDefs, {
    view: { defs, sid, mode: mode || 'list', edit: null },
    on: {
      // 会话号统一带上：项目级定义（删、启停、编辑）要它才找得到定义目录
      post: (action, body) => _postDef({ ...body, action, sid }),
      refetch: async () => {
        const j = await _fetchDefs(sid);
        if (j && j.ok) curDefs = j;
        return j;
      },
      // 通用子代理模型：换方案重拉一份、保存；成功横幅走 notice（组件自己提示）
      subModel: (vendor) => _fetchSubModel('', vendor),
      saveSubModel: (vendor, model) => _saveSubModel(vendor, model),
      notice: (t) => { if (t) showBanner(t, 3600); },
    },
  }, '[data-hg-adf]');
  void saved; void curDefs;
}

export { openAgentDefs };
