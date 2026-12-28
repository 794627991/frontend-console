// 设置页的纯逻辑与常量（不碰 DOM）：格式化、外部依赖勾选规则、分区表、终端右键选项、
// 数据目录清理策略与提示。渲染在 settings-panes.jsx / settings-api.jsx，控制器在
// settings-ctl.js / settings-api-ctl.js / settings-res-ctl.js。
import { ICO16 } from '../core/icons.js';

export function _ddFmtSize(n) {
  if (n >= 1024 * 1024 * 1024) return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
  if (n >= 1024) return (n / 1024).toFixed(1) + ' KB';
  return n + ' B';
}

// <res-pick-rules>
// 外部依赖页的勾选规则（纯函数，不碰 DOM；tests/js/res-pick-rules.test.mjs 按标记
// 切出这一段直接测行为——读源码字符串的断言抓不到勾错项这类行为问题）。
// 每一项有两条安装通道——离线资源包、在线——后端逐项给出 offline / online。
// 文档运行时与 qpdf 随安装包自带，两条通道都没有，缺失时不能默认勾上——
// 两个安装按钮一点就报「未知资源」；Pandoc 等三项在不含它们的
// 资源包里复选框被禁用，连在线安装也用不了。
const RES_PICK_RULES = (() => {
  // inPkg(kind)：当前选的资源包里有没有这一项（没选包时视为有）
  function canOffline(it, inPkg) { return !!it.offline && !!inPkg(it.kind); }
  function canOnline(it) { return !!it.online; }
  // 能不能勾：至少有一条通道走得到。已就绪的项同理（勾上再点「强制重装」才会动它）
  function pickable(it, inPkg) { return canOffline(it, inPkg) || canOnline(it); }
  // 打开页面、「全选缺项」时的默认勾选：缺失、没被忽略、有通道能装
  function defaultPicks(items, ignored, inPkg) {
    const ign = ignored || [];
    return (items || []).filter(function (it) {
      return !it.ok && ign.indexOf(it.kind) < 0 && pickable(it, inPkg);
    }).map(function (it) { return it.kind; });
  }
  // 点安装按钮时真正发出去的 kind：按模式剔掉这条通道装不了的。
  // 返回 { kinds, dropped }——dropped 是被剔掉的，界面要如实告诉用户
  function kindsFor(picked, items, mode, inPkg) {
    const online = mode === 'online';
    const byKind = {};
    (items || []).forEach(function (it) { byKind[it.kind] = it; });
    const kinds = [], dropped = [];
    (picked || []).forEach(function (k) {
      const it = byKind[k] || {};
      const ok = online ? canOnline(it) : canOffline(it, inPkg);
      (ok ? kinds : dropped).push(k);
    });
    return { kinds, dropped };
  }
  return { canOffline, canOnline, pickable, defaultPicks, kindsFor };
})();
// </res-pick-rules>
export { RES_PICK_RULES };

// ---- 设置弹窗左导航分区表 ----
export const SET_SECTIONS = [
  { id: 'term',  icon: ICO16.keyboard, name: '终端设置', desc: '字号 / 快捷键映射 / 自动复制' },
  { id: 'appearance', icon: ICO16.palette, name: '外观', desc: '换肤 / 界面缩放' },
  { id: 'api',   icon: ICO16.key, name: 'API 配置', desc: 'Claude API Token / settings.json' },
  { id: 'update', icon: ICO16.upload, name: '关于与升级', desc: '版本 / 检查更新 / 升级分发服务' },
  { id: 'resources', icon: ICO16.puzzle, name: '外部依赖安装', desc: '检测 / 用离线资源包重装运行时依赖' },
  { id: 'data',  icon: ICO16.folder, name: '数据目录', desc: '日志 / 笔记 / 缓存的位置与迁移' },
  { id: 'assoc', icon: ICO16.link, name: '文件关联', desc: '接管/还原 txt 等文本文件的双击打开方式' },
  { id: 'help',  icon: ICO16.help, name: '帮助', desc: 'README 使用手册 / 常见问题' },
];

// ---- 终端设置子页 ----
export const TK_OPTIONS = [
  { v: 'ctrl_menu',  s: 'Ctrl+右键弹菜单', n: 'Ctrl + 右键 → 弹菜单', d: '默认。普通右键为 xterm 原生行为' },
  { v: 'right_menu', s: '右键弹菜单', n: '右键 → 直接弹菜单', d: '不需按 Ctrl，单右键即出菜单' },
  { v: 'right_paste', s: '右键粘贴', n: '右键 → 直接粘贴', d: '单右键立即粘贴剪贴板（PuTTY 默认风格）' },
];
export const BOOST_OPTS = [['normal', '关（Normal）'], ['above_normal', '标准（推荐）'], ['high', '高（激进）']];
export const MD_PV_OPTS = [
  { id: 'auto',  name: '跟随全局' },
  { id: 'dark',  name: '暗色' },
  { id: 'light', name: '亮色' },
  { id: 'paper', name: '护眼纸色' },
];

// ---- 数据目录：可清理目标文案 ----
export const POLICY = {
  uploads: '超半年删 · 超量缩至 80%',
  // 串口日志后台永不删除——只有用户在这里手动选挡位（超过 7/30/90 天）或点「全部清空」才会删
  logs: '手动删除（按天数 / 全部清空）',
  idx: '3 天未用自动删',
  ask: '',
  nav: '可重建',
  downloads: '手动删除（按天数 / 全部清空）',
  dlcache: '仅支持全部清空',
};
export const DANGER = {
  uploads: '全部清空后，历史会话里引用的图片将失效',
  logs: '全部清空：该目录下所有串口日志都会被删除，无法恢复',
  idx: '', ask: '',
  dlcache: '清空后重装、强制重装要重新下载（LibreOffice 一个就约 350 MB）',
};
// 没有「按策略」动作的目标（串口日志、AI 浏览器下载、安装包缓存、提问状态）：确认条上不显示「按策略清理」
export const NO_POLICY = { logs: true, downloads: true, dlcache: true, ask: true };
// AI 浏览器下载的警告按实际位置如实说（后端 targets.downloads.trash）：本地硬盘上删的文件进回收站、
// 能找回；网络位置 / U 盘上没有回收站，删了就是删了（在线安装缓存同理）
export function dangerFor(k, target) {
  if (k === 'downloads' || k === 'dlcache') {
    if (target && target.trash) {
      return k === 'dlcache'
        ? '安装包会移入回收站，可以找回；清空回收站后才真正腾出空间。' + (DANGER.dlcache || '')
        : '删除的文件会移入回收站，可以找回；清空回收站后才真正腾出空间';
    }
    return k === 'dlcache'
      ? '这个位置不在本地硬盘上，删除后无法恢复。' + (DANGER.dlcache || '')
      : '这个位置不在本地硬盘上，删除的文件不进回收站，删除后无法恢复';
  }
  return DANGER[k];
}

// 在线源连通性判定：npm/pip 成独立键（claude/codegraph/pydeps 的真实网络面），旧键保留兜底
export function netOk(net, k) {
  if (k === 'claude' || k === 'codegraph') {
    const npm = net && (net.npm || net.node);
    return !!(npm && npm.ok);
  }
  if (k === 'pydeps') {
    // pip 键存在但 false（pip 面两源全断）时如实回 false；只有旧后端无 pip 键才退回 node 面
    if (net && net.pip !== undefined) return !!(net.pip && net.pip.ok);
    const n = net && net.node;
    return !!(n && n.ok);
  }
  return !!(net && net[k] && net[k].ok);
}

// 依赖清单一行要显示的 Model（UI 按它画，单测直接测它）：
// 已就绪的项不标「从哪儿装」（包内不含 / 随安装包自带）——那句只对缺了的项有意义
const RES_MISSING_RULES = (it, inPkg, picked) => {
  const ok = inPkg(it.kind);
  const may = RES_PICK_RULES.pickable(it, inPkg);
  const unk = !it.ok && it.state === 'unknown';
  const badge = it.ok ? '✓ 已就绪'
    : unk ? '? 探测没有结论（稍后点「重新检测」）'
    : '✗ ' + (it.state === 'outdated' ? '版本过低' : '缺失');
  // unknown 的 detail 对文档工具照常显示（起不来、超时——要看得见）
  const detail = (it.ok || (unk && it.group !== 'doc')) ? '' : (it.detail || it.fix || '');
  const nosrc = (ok || it.ok) ? '' : (it.online ? '包内不含（可在线安装）' : '包内不含');
  const bundled = (it.offline || it.online || it.ok) ? '' : '随安装包自带，不在这里安装';
  return {
    kind: it.kind, name: it.name || '', hard: !!it.hard, checked: !!picked,
    may, ok: !!it.ok, unk, outdated: it.state === 'outdated',
    badge, ver: it.ver || '', detail, nosrc, bundled,
  };
};
export function resRowModel(it, inPkg, picked) { return RES_MISSING_RULES(it || {}, inPkg, picked); }

// 文档工具分组的同步状态提示行（冲突 / 被改 / 被禁用 / 迁移），只列非空的
export function docSkillNotes(ds) {
  const d = ds || {};
  // 状态里是源名（docx）；给用户看落点名（fc-docx）
  const nm = d.names || {};
  const shown = arr => (arr || []).map(x => nm[x] || x);
  const note = (label, arr, color) => (!arr || !arr.length) ? null
    : { text: label + arr.join('、'), color: color || 'var(--warn,#c90)' };
  return [
    note('技能被本地修改，未更新：', shown(d.local_modified)),
    note('与自己安装的同名技能冲突，未覆盖：', shown(d.conflicts)),
    note('技能已禁用，未更新：', shown(d.disabled)),
    note('旧版的内置技能还在、被改过所以没动（新版是带 fc- 前缀的那个）：', d.orphans),
    note('旧版的内置技能已迁到带 fc- 前缀的落点：', shown(d.adopted), 'var(--muted)'),
  ].filter(Boolean);
}

// 资源包预检信息一行文案（选包后显示名字 / 大小 / 时间 / 含哪些 kind / 解压后大小）
export function pkgInfoText(j) {
  const kb = Object.keys((j && j.kinds) || {});
  return (j.name || '') + ' · ' + _ddFmtSize(j.size) +
    (j.created ? ' · ' + j.created : '') +
    ' · 含 ' + (kb.length ? kb.join('/') : '无') +
    (j.plain_len ? ' · 解压后 ' + _ddFmtSize(j.plain_len) : '');
}

// 代码跳转快捷键（编辑器的 NavJump 卡片）：六键与默认值
export const NAV_KEYS_DEF = { def: 'f12', ref: 'shift+f12', sym: 'ctrl+t', fsym: 'ctrl+shift+o',
  back: 'alt+arrowleft', fwd: 'alt+arrowright' };
export const NAV_KEYS_ORDER = ['def', 'ref', 'sym', 'fsym', 'back', 'fwd'];
export const NAV_KEYS_NAMES = { def: '转到定义', ref: '查找引用', sym: '工作区符号', fsym: '文件内符号',
  back: '后退', fwd: '前进' };

// 终端设置页「快捷键」统一表：每行的键位名、分组、说明、录制规则（kind 给 hkFromEvent）
// 与默认值（snip/docHk/notesHk 是搜索结果键，其余六个是代码跳转键）
export const HK_ROWS = [
  { k: 'snip',    g: '搜索与截图', name: '截图',         desc: '全局截图（清空 = 禁用）', kind: 'snip' },
  { k: 'docHk',   g: '搜索与截图', name: '文档内搜索',   desc: '当前日志 / 编辑器 / 终端 / 十六进制查看的查找', kind: 'search', field: 'doc_search_hotkey' },
  { k: 'notesHk', g: '搜索与截图', name: '全库笔记搜索', desc: '跨全部笔记与文本文件检索', kind: 'search', field: 'notes_search_hotkey' },
  { k: 'def',     g: '代码跳转',   name: '转到定义',     desc: '', kind: 'nav' },
  { k: 'ref',     g: '代码跳转',   name: '查找引用',     desc: '', kind: 'nav' },
  { k: 'sym',     g: '代码跳转',   name: '工作区符号',   desc: '', kind: 'nav' },
  { k: 'fsym',    g: '代码跳转',   name: '文件内符号',   desc: '', kind: 'nav' },
  { k: 'back',    g: '代码跳转',   name: '后退',         desc: '', kind: 'nav' },
  { k: 'fwd',     g: '代码跳转',   name: '前进',         desc: '', kind: 'nav' },
];
export const HK_DEFS = { snip: 'ctrl+alt+a', docHk: 'ctrl+f', notesHk: 'ctrl+alt+f',
  def: NAV_KEYS_DEF.def, ref: NAV_KEYS_DEF.ref, sym: NAV_KEYS_DEF.sym, fsym: NAV_KEYS_DEF.fsym,
  back: NAV_KEYS_DEF.back, fwd: NAV_KEYS_DEF.fwd };

// 键位串 → 界面显示（ctrl+alt+a → Ctrl+Alt+A；方向键画箭头）
export function fmtHk(combo) {
  if (!combo) return '';
  const M = { ctrl: 'Ctrl', alt: 'Alt', shift: 'Shift', win: 'Win', meta: 'Meta',
    arrowleft: '←', arrowright: '→', arrowup: '↑', arrowdown: '↓' };
  return String(combo).split('+').map((p) => M[p] || p.toUpperCase()).join('+');
}

// 按键录制结果：返回 { combo } 或 { ignore: true } 或 { banner: 文案 }
// kind：'snip'（截图：字母/数字需带修饰，F1-F12 可单键，含 Win 键）
//       'search'（搜索：同上，但只认 Ctrl/Alt/Shift）
//       'nav'（代码跳转：方向键仅限后退/前进，且必须带修饰）
export function hkFromEvent(e, kind, navField) {
  if (e.key === 'Escape') return { cancel: true };
  if (kind === 'nav' && ['Control', 'Shift', 'Alt', 'Meta'].includes(e.key)) return { ignore: true };
  const mod = [];
  if (e.ctrlKey) mod.push('ctrl');
  if (e.altKey) mod.push('alt');
  if (e.shiftKey) mod.push('shift');
  if (kind === 'snip' && e.metaKey) mod.push('win');
  const main = (e.key || '').toLowerCase();
  const isFn = /^f([1-9]|1[0-2])$/.test(main);
  const isAlnum = /^[a-z0-9]$/.test(main);
  if (kind === 'nav') {
    const isArrow = /^arrow(left|right|up|down)$/.test(main);
    const mods = mod.length > 0;
    if (!isFn && !isAlnum && !isArrow) {
      return { banner: '只支持 字母/数字/F1-F12/方向键 作主键（' + main + ' 不适用）' };
    }
    if (isArrow && !mods) return { banner: '方向键需搭配 Ctrl/Alt/Shift（裸方向键会被编辑器占用）' };
    if (isArrow && navField !== 'back' && navField !== 'fwd') return { banner: '方向键只可用于「后退 / 前进」' };
    return { combo: mod.concat([main]).join('+') };
  }
  if (!isFn && !isAlnum) return { ignore: true };
  if (isAlnum && !mod.length) {
    return { hint: kind === 'search' ? '字母/数字需搭配 Ctrl/Alt/Shift（功能键可单键）…' : '字母/数字需搭配 Ctrl/Alt/Shift/Win…' };
  }
  return { combo: mod.concat([main]).join('+') };
}
