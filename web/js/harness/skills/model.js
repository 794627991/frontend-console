// 技能仓库的视图模型（纯函数）：仓库里的数怎么变成看到的样子。组件只管画，可直接单测。
// 不 import 任何碰界面 / 发请求的模块——skills.js 才是把这些数据落进仓库的一方。

export const SK_TABS = [['top', '全部时间'], ['trending', '趋势 24h'], ['hot', '热门']];
export const SK_TOPICS = ['全部', '开发工具', '内容创作', '数据分析', '效率提升', '其他'];

/** 卡片与详情头的彩色首字母色块（色相由名字 hash 决定，稳定不闪）。size 是像素边长。 */
export function skIconView(name, size) {
  const s = size || 34;
  let h = 0;
  for (const ch of String(name || '?')) h = (h * 31 + ch.charCodeAt(0)) % 360;
  return {
    ch: (String(name || '?').trim()[0] || '?').toUpperCase(),
    hsl: h,
    size: s,
    fs: Math.round(s * 0.5),
  };
}

/** 顶栏状态条：三源可达性（官方 raw / jsDelivr 镜像 / GitHub API）——下载至少一源可用即可装；
 *  skills.sh 只影响发现/榜单（挂了自动切官方精选）。r 拉不到就报「状态未知」。 */
export function statusView(r) {
  if (!r || !r.ok) return { dot: 'bad', text: '状态未知' };
  const dl = [r.official, r.jsdelivr, r.gh_api].filter(Boolean).length;
  const dot = r.skills_sh ? (dl ? 'ok' : 'mid') : (dl ? 'mid' : 'bad');
  return {
    dot,
    text: ['skills.sh:' + (r.skills_sh ? '通' : '挂'), '下载源:' + dl + '/3'].join(' · ')
      + ' · 汉化:' + (r.light_model || '未配置'),
  };
}

/** 发现页一张卡。标题恒显原名（用户拍板「技能名不翻译」，中文名只在描述行）；desc 的展示口径：
 *  中文补译优先（渐进汉化回来的），没有才是英文原文、再没有是来源。installing = 仓库里正在
 *  安装的哪个 key 是否就是它：按钮禁用并写「安装中…」。 */
export function rowCardView(r, instKeys) {
  return {
    key: r.key,
    title: r.desc || r.skill,
    ico: skIconView(r.name),
    name: r.name,
    desc: r.zh_desc || r.desc || r.source,
    source: r.source,
    installs: r.installs || '-',
    installing: (instKeys || []).includes(r.key),
  };
}

/** 已安装一张卡。tag 是名字行的一串角标（禁用 / 可更新 / 验证级别 / 来源），ops 是右侧操作区。
 *  user 源的卡可点开本地详情（勾选框/按钮之外的区域），非 user 源是只读的。 */
export function instCardView(s, sel, updates) {
  const upd = updates ? updates[s.name] : undefined;
  const tags = [];
  if (s.disabled) tags.push({ cls: 'sk-offtag', text: '已禁用' });
  if (upd === true) tags.push({ cls: 'sk-updtag', text: '可更新' });
  // 验证级别如实展示——单源不可当「已验安全」
  if (s.integrity === 'single-source')
    tags.push({ cls: 'sk-srctag', text: '单源未验证', title: '只有一个下载源可达，源间一致性未经验证' });
  if (s.integrity === 'user-override')
    tags.push({ cls: 'sk-srctag', text: '强制覆盖', title: '源间内容不一致，由用户确认后强制安装' });
  if (s.source !== 'user') tags.push({ cls: 'sk-srctag', text: s.source });
  const local = s.source === 'user';
  return {
    name: s.name,
    off: !!s.disabled,
    local,
    checked: sel.includes(s.name),
    ico: skIconView(s.name),
    desc: s.zh_desc || s.desc || '',
    tags,
    updDone: upd === false && !!s.origin,
    ops: local
      ? [
          { act: 'disable', name: s.name, off: s.disabled ? '0' : '1', label: s.disabled ? '启用' : '禁用' },
          { act: 'uninstall', name: s.name, danger: true, label: '卸载' },
        ]
      : null,
    ro: local ? '' : s.source + ' 级只读',
  };
}

/** 首页装配。grid 的空态分四种：在途、筛完没货、榜单没拉到过、有卡片。 */
export function homeView(st) {
  const rows = (st.rows || []).filter(r => st.topic === '全部' || (r.topic || '其他') === st.topic);
  const instCards = (st.inst || []).map(s => instCardView(s, st.sel || [], st.updates));
  let grid;
  if (st.loading) grid = { kind: 'empty', text: '加载中…' };
  else if (rows.length) grid = { kind: 'cards', cards: rows.map(r => rowCardView(r, st.instKeys)) };
  else grid = { kind: 'empty', text: st.rows ? '没有匹配的技能' : '暂时拉不到技能列表（检查外网连通）' };
  return {
    instN: (st.inst || []).length,
    exportN: (st.sel || []).length,
    instCards,
    grid,
  };
}

/** 详情正文用哪一份 markdown 源：切了中文且有译文就译文，否则原文。 */
export function detailBody(d, detZh) {
  return (detZh && d.body_zh) ? d.body_zh : (d.md || '');
}

/** 详情页装配。本地技能没有 installs；周安装趋势是 8 周迷你条形图；ops 是头部右侧的两颗钮。
 *  installed：这台机器装没装同名技能——装了，主钮写「重装」。 */
export function detailView(d, detZh, zhBusy, instKeys, installed) {
  const local = !!d.local;
  const wk = Array.isArray(d.weekly) ? d.weekly : [];
  const mx = wk.length ? (Math.max.apply(null, wk) || 1) : 1;
  const glossRows = d.glossary && Object.keys(d.glossary).length
    ? Object.entries(d.glossary).slice(0, 12).map(kv => ({ k: kv[0], v: kv[1] }))
    : [];
  const zhBtn = {
    act: 'zh', attrs: { 'data-sk-zh': '' },
    label: detZh ? '看英文' : (d.body_zh ? '看中文' : '翻译正文'),
    busy: !!zhBusy && !detZh && !d.body_zh,
  };
  if (zhBtn.busy) zhBtn.label = '翻译中…';
  const ops = local
    ? [zhBtn, { act: 'uninstall', name: d.name, attrs: { 'data-sk-uninstall': d.name }, danger: true, label: '卸载' }]
    : [zhBtn, {
        act: 'doInstall', attrs: { 'data-sk-do-install': '' }, pri: true,
        label: installed ? '重装' : '安装',
        busy: (instKeys || []).includes(d.key),
      }];
  if (ops[1].busy) ops[1].label = '安装中…';
  return {
    ico: skIconView(d.name, 40),
    name: d.name,
    off: !!d.disabled,
    desc: d.zh_desc || d.desc || '',
    foot: local ? '本地 · ' + String(d.dir || '').split('\\').slice(-1)[0] : (d.owner + '/' + d.repo),
    installs: local ? null : (d.installs || '-'),
    trend: wk.length ? {
      bars: wk.map(v => ({ h: Math.max(8, Math.round(v / mx * 40)), title: v.toLocaleString() })),
      num: '近周 ' + wk[wk.length - 1].toLocaleString() + ' · 峰值 ' + Math.max.apply(null, wk).toLocaleString(),
    } : null,
    glossRows,
    review: glossRows.length > 0 || (detZh && d.body_zh),
    reviewTitle: '安装前校阅（' + (detZh ? '中文译文' : '') + '）',
    ops,
  };
}

/** 离线包导入预览：一行一个技能、标出哪些与已装的同名（覆盖确认只在这些名字上起作用）。 */
export function packView(p) {
  const rows = ((p && p.skills) || []).map(s => ({ name: s.name, conflict: !!s.conflict }));
  return { rows, anyConflict: rows.some(r => r.conflict) };
}
