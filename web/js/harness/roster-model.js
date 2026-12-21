// 团队编队（岗位表）的视图模型与规则（纯函数）：不碰界面、不碰模块状态。编辑器组件（pop/roster.jsx）与入口
//（teamroster.js 的 openTeamRoster）都从这里取；teamroster.js 把 rosterLabel 按这个名字转给别处用。
//
// 编队是用户配的岗位表（岗位名 + 原型 + 触发方式 + 可选的方案 / 模型 + 可选的常设交代），全局一份，存在后端的
// config.json：GET / POST /api/harness/team/roster。团队成员按岗位就位——团队一开工全编队就位，岗位配了方案 / 模型的
// 成员用那一家，没配的跟负责人。

export const FOLLOW = '';                     // 方案下拉的「跟负责人」
export const ROSTER_MAX = 16;
export const TRIGGERS = [['task', '自动接任务'], ['named', '点名才动']];
export const TRIGGER_TIP = '自动接任务：板上出现标了这个岗位原型的就绪任务时，它自己接走。' +
  '点名才动：不自己接任务，只在任务指派给它、负责人点名它、用户 @ 它的时候才动手';
// 新岗位的触发方式按原型给初值（后端归一时缺省也是这么补的）：会改代码的岗位不自动接
const TRIGGER_BY_ARCH = { reviewer: 'task', designer: 'task', explorer: 'task', worker: 'named' };

/** 方案下拉的选项 [值, 显示]。第一项「跟负责人」，其余按 /api/harness/models 的方案顺序。 */
export function schemeOptions(groups) {
  return [[FOLLOW, '跟负责人']].concat((groups || []).map(g => {
    const name = String((g && g.name) || '');
    return [name, name + (g && g.active ? '（默认）' : '')];
  }));
}

/** 某个方案此刻的模型清单 [值, 显示]（方案的默认模型带标注）。跟负责人（空串）时是空的。 */
export function modelsOf(groups, scheme) {
  const g = (groups || []).find(x => x && String(x.name) === String(scheme || ''));
  return ((g && g.models) || []).map(m => {
    const id = String(m && typeof m === 'object' ? (m.id || '') : (m || ''));
    return [id, id + (m && m.default ? '（默认）' : '')];
  }).filter(x => x[0]);
}

/** 岗位 → 表格一行的视图模型。渲染与收集都认它。 */
export function rosterRow(post, groups, archetypes) {
  const p = post || {};
  const scheme = String(p.scheme || '');
  const model = String(p.model || '');
  const models = modelsOf(groups, scheme);
  return {
    id: String(p.id || ''), name: String(p.name || ''), archetype: String(p.archetype || ''),
    trigger: String(p.trigger || ''), scheme, model, brief: String(p.brief || ''),
    // 后端说这个岗位此刻配的方案 / 模型用不了（方案被删、模型被移出表）：行标红并写明原因
    why: p.resolved && p.resolved.ok === false ? String(p.resolved.why || '') : '',
    // 配的模型不在方案表里也留作选项：如实显示它配的是什么，不悄悄换成别的
    modelOptions: (model && !models.some(x => x[0] === model) ? [[model, model]] : []).concat(models),
    schemeOpts: schemeOptions(groups),
    archOptions: (archetypes || []).map(a => [String(a.id), String(a.title || a.id)]),
  };
}

/** 新增一行的初值：原型取清单里第一个，触发方式按原型。 */
export function newPost(archetypes) {
  const arch = String(((archetypes || [])[0] || {}).id || '');
  return { id: '', name: '', archetype: arch, trigger: TRIGGER_BY_ARCH[arch] || 'named',
           scheme: '', model: '', brief: '' };
}

/** 保存前在前端先查一遍（后端还会再查一遍）。返回问题清单，空 = 没问题。 */
export function rosterProblems(posts) {
  const out = [], seen = {};
  (posts || []).forEach((p, i) => {
    const n = String((p && p.name) || '').trim(), where = '第 ' + (i + 1) + ' 个岗位';
    const low = n.toLowerCase();
    if (!n) out.push(where + '还没起名字');
    else if (/[\s#]/.test(n) || n.length > 40)
      out.push(where + '的名字「' + n + '」不合法：1~40 个字符，不能带空格和 #');
    else if (low === 'lead' || low === 'user') out.push(where + '的名字「' + n + '」是保留名');
    else if (seen[low]) out.push(where + '的名字「' + n + '」与别的岗位重名');
    seen[low] = true;
    if (!(p && p.archetype)) out.push(where + '没有选原型');
    if (p && p.model && !p.scheme) out.push(where + '选了模型却没选方案');
  });
  return out;
}

/** 后端的编队 → 编辑器里的岗位列表。每行带一个本地键（_k）：编辑器按它认行，删一行、加一行之后输入框的焦点与光标不串。
 *  原型与触发方式缺着的补上（原型清单的第一个、那个原型对应的触发方式）——表格里的下拉第一项显示的就是它们，保存下来的
 *  要与看到的一致。resolved 是后端对「配的方案 / 模型用不用得了」的判词，原样带着。 */
export function rosterInit(posts, archetypes) {
  const first = String(((archetypes || [])[0] || {}).id || '');
  return (posts || []).map((p, i) => {
    const q = p || {};
    const archetype = String(q.archetype || first);
    return { id: String(q.id || ''), name: String(q.name || ''), archetype,
      trigger: String(q.trigger || TRIGGER_BY_ARCH[archetype] || 'named'),
      scheme: String(q.scheme || ''), model: String(q.model || ''), brief: String(q.brief || ''),
      resolved: q.resolved || null, _k: i };
  });
}

/** 改表格里的一格，返回新的岗位列表（不改原数组）。换了方案：之前选的模型属于别家，清掉；动了方案或模型，后端那句
 *  「配的用不了」就不作数了，去掉——保存之后由后端重新判。 */
export function rosterSet(posts, i, k, v) {
  return posts.map((p, at) => {
    if (at !== i) return p;
    if (k === 'scheme') return Object.assign({}, p, { scheme: v, model: '', resolved: null });
    if (k === 'model') return Object.assign({}, p, { model: v, resolved: null });
    return Object.assign({}, p, { [k]: v });
  });
}

/** 把表格里的当前值收成岗位列表（发给后端的形状）：首尾空白去掉；跟负责人（方案为空）的岗位不带模型；新行没有 id 就不带。 */
export function rosterCollect(posts) {
  return (posts || []).map((p) => {
    const one = (k) => String((p && p[k]) || '').trim();
    const scheme = one('scheme');
    const out = { name: one('name'), archetype: one('archetype'), trigger: one('trigger'),
                  scheme, model: scheme ? one('model') : '', brief: one('brief') };
    const id = String((p && p.id) || '').trim();
    if (id) out.id = id;
    return out;
  });
}

/** 面板头上「编队」按钮的字：几个岗位、几个已经在这个团队里就位。 */
export function rosterLabel(posts) {
  // 这个函数在面板每次轮询的渲染里跑：overview 的形状不对也不能让它把整块面板带倒
  const list = (Array.isArray(posts) ? posts : []).filter(Boolean);
  if (!list.length) return '编队';
  const seated = list.filter(p => p.member).length;
  return seated ? '编队 ' + seated + '/' + list.length : '编队 · ' + list.length + ' 个岗位';
}
