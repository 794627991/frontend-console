// harness teamroster.js —— 团队编队：岗位表的配置弹窗
//
// 编队是用户配的岗位表（岗位名 + 原型 + 触发方式 + 可选的方案 / 模型 + 可选的常设交代），
// 全局一份，存在后端的 config.json：GET / POST /api/harness/team/roster。团队成员按岗位
// 就位——团队一开工全编队就位，岗位配了方案 / 模型的成员用那一家，没配的跟负责人。
//
// 入口是任务管理面板头上的「编队」按钮（teampanel.js 调 openTeamRoster）。本模块不 import
// teampanel：域内模块互相 import 成网会撞上模块求值顺序，需要的东西由调用方传进来。
// 本模块顶层只声明、不调用。
import { ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';
import { _hgWrap } from './state.js';
import { hgModalTrack } from './modal.js';
import { rosterForget } from './teamdirect.js';

// <team-roster>
// 纯函数：行视图、收集、保存前的检查。不碰 DOM、不碰模块状态——tests/js/team-roster.test.mjs
// 按标记切出这一段直接测。

const FOLLOW = '';                     // 方案下拉的「跟负责人」
const ROSTER_MAX = 16;
const TRIGGERS = [['task', '自动接任务'], ['named', '点名才动']];
const TRIGGER_TIP = '自动接任务：板上出现标了这个岗位原型的就绪任务时，它自己接走。' +
  '点名才动：不自己接任务，只在任务指派给它、负责人点名它、用户 @ 它的时候才动手';
// 新岗位的触发方式按原型给初值（后端归一时缺省也是这么补的）：会改代码的岗位不自动接
const TRIGGER_BY_ARCH = { reviewer: 'task', designer: 'task', explorer: 'task', worker: 'named' };

/** 方案下拉的选项 [值, 显示]。第一项「跟负责人」，其余按 /api/harness/models 的方案顺序。 */
function schemeOptions(groups) {
  return [[FOLLOW, '跟负责人']].concat((groups || []).map(g => {
    const name = String((g && g.name) || '');
    return [name, name + (g && g.active ? '（默认）' : '')];
  }));
}

/** 某个方案此刻的模型清单 [值, 显示]（方案的默认模型带标注）。跟负责人（空串）时是空的。 */
function modelsOf(groups, scheme) {
  const g = (groups || []).find(x => x && String(x.name) === String(scheme || ''));
  return ((g && g.models) || []).map(m => {
    const id = String(m && typeof m === 'object' ? (m.id || '') : (m || ''));
    return [id, id + (m && m.default ? '（默认）' : '')];
  }).filter(x => x[0]);
}

/** 岗位 → 表格一行的视图模型。渲染与收集都认它。 */
function rosterRow(post, groups, archetypes) {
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
function newPost(archetypes) {
  const arch = String(((archetypes || [])[0] || {}).id || '');
  return { id: '', name: '', archetype: arch, trigger: TRIGGER_BY_ARCH[arch] || 'named',
           scheme: '', model: '', brief: '' };
}

/** 保存前在前端先查一遍（后端还会再查一遍）。返回问题清单，空 = 没问题。 */
function rosterProblems(posts) {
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

/** 把表格里的当前值收成岗位列表（发给后端的形状）。root 是行容器。 */
function rosterCollect(root) {
  const rows = root.querySelectorAll('[data-roster-row]');
  const out = [];
  for (let i = 0; i < rows.length; i++) {
    const one = (k) => {
      const el = rows[i].querySelector('[data-r="' + k + '"]');
      return el ? String(el.value || '').trim() : '';
    };
    const scheme = one('scheme');
    const p = { name: one('name'), archetype: one('archetype'), trigger: one('trigger'),
                scheme, model: scheme ? one('model') : '', brief: one('brief') };
    const id = rows[i].getAttribute('data-id');
    if (id) p.id = id;
    out.push(p);
  }
  return out;
}

/** 面板头上「编队」按钮的字：几个岗位、几个已经在这个团队里就位。 */
function rosterLabel(posts) {
  // 这个函数在面板每次轮询的渲染里跑：overview 的形状不对也不能让它把整块面板带倒
  const list = (Array.isArray(posts) ? posts : []).filter(Boolean);
  if (!list.length) return '编队';
  const seated = list.filter(p => p.member).length;
  return seated ? '编队 ' + seated + '/' + list.length : '编队 · ' + list.length + ' 个岗位';
}
// </team-roster>

// <team-roster-render>
// 行的 HTML。拼进来的值（岗位名、方案名、模型名、后端给的原因）源头是用户输入与配置
// 文件，一律过 esc；不过 esc 的只有枚举与标记段算出来的开关。

function _opts(list, cur) {
  return list.map(x => '<option value="' + esc(x[0]) + '"' + (x[0] === cur ? ' selected' : '') +
    '>' + esc(x[1]) + '</option>').join('');
}

function rosterRowHtml(r) {
  const follow = !r.scheme;
  const model = follow
    ? '<span class="hg-roster-follow" title="没配方案：成员跟负责人用同一个方案与模型">跟负责人</span>'
    : '<select data-r="model" title="岗位成员用的模型；留「默认」= 这个方案的默认模型">' +
      '<option value=""' + (r.model ? '' : ' selected') + '>方案的默认模型</option>' +
      _opts(r.modelOptions, r.model) + '</select>';
  return '<div class="hg-roster-row' + (r.why ? ' bad' : '') + (r.brief ? ' has-brief' : '') +
      '" data-roster-row data-id="' + esc(r.id) + '">' +
    '<input data-r="name" value="' + esc(r.name) + '" maxlength="40" placeholder="岗位名" ' +
      'title="岗位名也是成员名：@ 它、把任务指派给它都用这个名字" spellcheck="false">' +
    '<select data-r="archetype" title="原型：成员的身份说明与工具限制">' + _opts(r.archOptions, r.archetype) + '</select>' +
    '<select data-r="trigger" title="' + esc(TRIGGER_TIP) + '">' + _opts(TRIGGERS, r.trigger) + '</select>' +
    '<select data-r="scheme" title="成员用的方案。跟负责人 = 用负责人当前那一家">' + _opts(r.schemeOpts, r.scheme) + '</select>' +
    model +
    '<span class="hg-roster-ops">' +
      '<button class="hg-roster-op" data-roster-brief title="常设交代：写给这个岗位的固定要求，每次就位都带上">' +
        (r.brief ? '交代 ✓' : '交代') + '</button>' +
      '<button class="hg-roster-op" data-roster-del title="删掉这个岗位（点保存才生效）">删</button>' +
    '</span>' +
    (r.why ? '<div class="hg-roster-why">' + esc(r.why) + '——改成别的，或选回「跟负责人」</div>' : '') +
    '<textarea class="hg-roster-brief" data-r="brief" rows="2"' + (r.brief ? '' : ' hidden') +
      ' placeholder="常设交代（可选）：写给这个岗位的固定要求，每次就位都带上">' +
      esc(r.brief) + '</textarea>' +
  '</div>';
}

function rosterTableHtml(rows) {
  return rows.map(rosterRowHtml).join('') ||
    '<div class="hg-roster-empty">编队是空的：团队里没有常设岗位，成员都要负责人现拉。' +
    '点「添加岗位」或「恢复默认」。</div>';
}
// </team-roster-render>

/** 编队编辑器。resolve(posts)：保存；resolve(null)：取消。 */
function rosterEditor(j, groups) {
  return new Promise((resolve) => {
    const archetypes = j.archetypes || [];
    let rows = (j.posts || []).map(p => rosterRow(p, groups, archetypes));
    const defaults = j.defaults || [];
    const ov = document.createElement('div');
    ov.className = 'hg-modal-ov';
    ov.innerHTML = '<div class="hg-modal hg-modal-vision hg-roster">' +
        '<div class="hg-modal-title"><span class="hg-roster-tico">' + ICO16.users +
          '</span>编队 · 团队岗位</div>' +
        '<div class="hg-modal-body">' +
          '<div class="hg-vision-hint">岗位是团队的常设角色。团队一开工，这里的岗位全部就位；' +
            '岗位配了方案 / 模型的，成员用那一家，没配的跟负责人。<b>保存后，下一次拉起成员按新编队来</b>；' +
            '已经在跑的成员不变。</div>' +
          '<div class="hg-roster-table">' +
            '<div class="hg-roster-head"><span>岗位</span><span>原型</span><span>触发</span><span>方案</span>' +
              '<span>模型</span><span></span></div>' +
            '<div class="hg-roster-rows" data-roster-rows></div>' +
          '</div>' +
          '<div class="hg-roster-note">' + esc(TRIGGER_TIP) + '。岗位成员各自用配的方案，' +
            '所以把它们指派出去的代码会交给那一家。</div>' +
        '</div>' +
        '<div class="hg-roster-foot">' +
          '<button class="btn" data-roster-add>添加岗位</button>' +
          '<button class="btn" data-roster-reset title="把内置的四个岗位填回表格（点保存才生效）">恢复默认</button>' +
        '</div>' +
        '<div class="hg-modal-acts"></div>' +
      '</div>';
    const rowsEl = ov.querySelector('[data-roster-rows]');
    let close = (v) => { ov.remove(); resolve(v); };
    try {
      close = hgModalTrack(ov, close);
    } catch (_) {}
    const paint = () => { rowsEl.innerHTML = rosterTableHtml(rows); };
    const rowOf = (el) => {
      const node = el.closest('[data-roster-row]');
      const all = Array.prototype.slice.call(rowsEl.querySelectorAll('[data-roster-row]'));
      return { node, i: all.indexOf(node) };
    };
    // 把表格里的当前值落回 rows 再重画。方案与模型没动过的行留着后端给的那句「用不了」的原因
    const refresh = () => {
      const kept = rows;
      rows = rosterCollect(rowsEl).map((p, i) => {
        const old = kept[i];
        if (!old || p.scheme !== old.scheme || p.model !== old.model) return rosterRow(p, groups, archetypes);
        return rosterRow(Object.assign({}, p, { resolved: { ok: !old.why, why: old.why } }), groups, archetypes);
      });
      paint();
    };
    rowsEl.addEventListener('change', (e) => {
      const t = e.target;
      if (t.getAttribute('data-r') === 'scheme') {
        // 换了方案：原先选的模型属于别家，清掉，由这一家的表里重选
        const m = t.closest('[data-roster-row]').querySelector('[data-r="model"]');
        if (m) m.value = '';
      }
      refresh();
    });
    // 正在打字的那一格不重画（重画会打断输入、丢光标），只把值记进行数据
    rowsEl.addEventListener('input', (e) => {
      const t = e.target, k = t.getAttribute('data-r');
      if (k !== 'name' && k !== 'brief') return;
      const { i } = rowOf(t);
      if (rows[i]) rows[i][k] = t.value;
    });
    rowsEl.addEventListener('click', (e) => {
      const brief = e.target.closest('[data-roster-brief]'), del = e.target.closest('[data-roster-del]');
      if (brief) {
        const { node } = rowOf(brief);
        const box = node.querySelector('[data-r="brief"]');
        box.hidden = !box.hidden;
        if (!box.hidden) box.focus();
        return;
      }
      if (del) { rows.splice(rowOf(del).i, 1); paint(); }
    });
    const acts = ov.querySelector('.hg-modal-acts');
    const mkBtn = (label, primary, fn) => {
      const b = document.createElement('button');
      b.className = 'btn' + (primary ? ' primary' : '');
      b.textContent = label;
      b.onclick = fn;
      acts.appendChild(b);
      return b;
    };
    mkBtn('取消', false, () => close(null));
    mkBtn('保存', true, () => {
      const posts = rosterCollect(rowsEl);
      const problems = rosterProblems(posts);
      if (problems.length) {
        showBanner(problems[0] + (problems.length > 1 ? '（一共 ' + problems.length + ' 处）' : ''),
                   4200, true);
        return;
      }
      close(posts);
    });
    ov.querySelector('[data-roster-add]').onclick = () => {
      if (rows.length >= ROSTER_MAX) { showBanner('岗位最多 ' + ROSTER_MAX + ' 个', 2500, true); return; }
      rows.push(rosterRow(newPost(archetypes), groups, archetypes));
      paint();
      const last = rowsEl.querySelectorAll('[data-roster-row]');
      if (last.length) last[last.length - 1].querySelector('[data-r="name"]').focus();
    };
    ov.querySelector('[data-roster-reset]').onclick = () => {
      rows = defaults.map(p => rosterRow(p, groups, archetypes));
      paint();
    };
    ov.addEventListener('click', (e) => { if (e.target === ov) close(null); });
    ov.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(null); });
    paint();
    _hgWrap.appendChild(ov);
    // 焦点放进弹窗：Esc 的监听挂在遮罩上，焦点在外面时按键到不了它
    const first = rowsEl.querySelector('[data-r="name"]');
    if (first) first.focus();
  });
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
