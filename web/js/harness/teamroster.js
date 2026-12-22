// harness teamroster.js —— 团队编队：岗位表的配置弹窗
//
// 编队是用户配的岗位表（岗位名 + 原型 + 触发方式 + 可选的方案 / 模型 + 可选的常设交代），
// 全局一份，存在后端的 config.json：GET / POST /api/harness/team/roster。团队成员按岗位
// 就位——团队一开工全编队就位，岗位配了方案 / 模型的成员用那一家，没配的跟负责人。
//
// 入口是任务管理面板头上的「编队」按钮（teampanel.js 调 openTeamRoster）。本模块不 import
// teampanel：域内模块互相 import 成网会撞上模块求值顺序，需要的东西由调用方传进来。
// 规则与视图模型（纯函数）在同目录的 roster-model.js；编辑器是 React 画的（pop/roster.jsx），
// 模态的外壳在 pop/modalroot.js。本模块顶层只声明、不调用。
import { showBanner } from '../core/util.js';
import { nodes } from './domrefs.js';
import { rosterForget } from './teamdirect.js';
import { ROSTER_MAX, rosterInit, rosterProblems, rosterLabel } from './roster-model.js';
import { openModal } from './pop/modalroot.js';
import { RosterEditor } from './pop/roster.js';

/** 编队编辑器。落定成岗位列表：保存；落定成 null：取消。 */
function rosterEditor(j, groups) {
  const archetypes = j.archetypes || [];
  return openModal(nodes.wrap, RosterEditor, {
    posts: rosterInit(j.posts, archetypes), defaults: rosterInit(j.defaults, archetypes), groups, archetypes,
    // 保存前在前端先查一遍：有问题当场提示第一条，弹窗不关（交回 false）
    onSave: (posts) => {
      const problems = rosterProblems(posts);
      if (!problems.length) return true;
      showBanner(problems[0] + (problems.length > 1 ? '（一共 ' + problems.length + ' 处）' : ''), 4200, true);
      return false;
    },
    onLimit: () => showBanner('岗位最多 ' + ROSTER_MAX + ' 个', 2500, true),
  }, '[data-r="name"]');
}

/** 打开编队配置：读编队与方案表 → 编辑器 → 保存。 */
async function openTeamRoster() {
  let j = null, models = null;
  try { j = await (await fetch('/api/harness/team/roster')).json(); } catch (_) {}
  try { models = await (await fetch('/api/harness/models')).json(); } catch (_) {}
  if (!j || !j.ok) { showBanner((j && j.err) || '读取编队失败', 3000, true); return; }
  const groups = (models && models.groups) || [];
  const saved = await rosterEditor(j, groups);
  if (!saved) return;                  // 取消不动
  try {
    const r = await fetch('/api/harness/team/roster', { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ posts: saved }) });
    const jr = await r.json();
    if (!jr.ok) { showBanner(jr.err || '编队没有保存上', 6000, true); return; }
    rosterForget();                     // @ 候选缓存的还是旧岗位表
    showBanner('编队已保存：下一次拉起成员按新编队来；开团队的会话从下一条消息起知道新岗位', 4600);
  } catch (e) { showBanner('保存失败：' + e, 3000, true); }
}

export { openTeamRoster, rosterLabel };
