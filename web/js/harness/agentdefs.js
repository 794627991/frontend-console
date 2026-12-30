// harness agentdefs.js —— 子代理设置（管理页）的宿主：取清单、发动作、开模态。
// 清单与画法分离：画在 pop/agentdefs.jsx（React），这里只管问后端（GET/POST /api/harness/agent_defs）与把结果
// 交给组件。模型表（GET /api/harness/models）也一起带进去：定义里的思考档位下拉只画所选模型真有的档位，
// 档位从模型表查。入口 openAgentDefs(mode)：不给 mode 是清单（任务管理面板的「子代理设置」），'create'
// 直接落到新增表单（「新增子代理」）。会话号带给后端：项目级定义跟着会话工作目录走。
import { showBanner } from '../core/util.js';
import { nodes } from './domrefs.js';
import { _HG } from './base.js';
import { openModal } from './pop/modalroot.js';
import { AgentDefs } from './pop/agentdefs.js';

/** 模型表：取不到给 null——档位下拉退回全集（agentThinkOptions 的兜底），不影响清单本身。 */
async function _fetchModels() {
  try {
    const j = await (await fetch('/api/harness/models')).json();
    return j && j.ok ? j : null;
  } catch (_) {
    return null;
  }
}

async function _fetchDefs(sid) {
  const q = sid ? ('?sid=' + encodeURIComponent(sid)) : '';
  try {
    const j = await (await fetch('/api/harness/agent_defs' + q)).json();
    if (!(j && j.ok)) return { ok: false, err: (j && j.err) || '读取失败', warn: (j && j.warn) || '' };
    return j;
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
  const [defs, models] = await Promise.all([_fetchDefs(sid), _fetchModels()]);
  if (!defs.ok) { showBanner(defs.err || '读取子代理定义失败', 3000, true); return; }
  let curDefs = defs;
  const saved = await openModal(nodes.wrap, AgentDefs, {
    // 模型表打开时取一次就够：清单换掉（动作成功后重拉）不换它
    view: { defs, models, sid, mode: mode || 'list', edit: null },
    on: {
      // 会话号统一带上：项目级定义（删、启停、编辑）要它才找得到定义目录
      post: (action, body) => _postDef({ ...body, action, sid }),
      refetch: async () => {
        const j = await _fetchDefs(sid);
        if (j && j.ok) curDefs = j;
        return j;
      },
    },
  }, '[data-hg-adf]');
  void saved; void curDefs;
}

export { openAgentDefs };
