// 版本面板纯逻辑：状态类名 / 文案、装饰徽标、日期格式、工程候选取值、头部改动计数、
// 改动分组、历史行 / 分页文案、提交弹窗清单、展开清单 HTML 片段。不碰 DOM，全部经参数传入。
// React 渲染层在 vcs-view.jsx。
import { esc } from '../core/util.js';

export const VCS_ST_CLS = { M: 'm', A: 'a', D: 'd', R: 'r', '?': 'u', C: 'c', '!': 'd' };
export const VCS_ST_TXT = { M: '改', A: '增', D: '删', R: '移', '?': '未纳管', C: '冲突', '!': '丢失' };

// （用户实锤「前缀太长把内容挤走」）：deco 原文在窄行里挤掉日期/标题，所有装饰符号化、悬停看全名。
export function vcsDecoBadge(deco) {
  let d = String(deco || '').trim();
  if (d.charAt(0) === '(' && d.charAt(d.length - 1) === ')') d = d.slice(1, -1);
  if (!d) return '';
  // （用户实锤「还有啊」）：HEAD=分支（accent）/ 远端=云 / tag=标签；HEAD 用 indexOf，不用词边界正则
  const parts = d.split(', ').filter(Boolean);
  const hasHead = d.indexOf('HEAD') !== -1;
  const isRemote = parts.some(function (x) { return x.indexOf('origin/') === 0; });
  const isTag = parts.some(function (x) { return x.indexOf('tag:') === 0; });
  const cls = hasHead ? 'hg-vcs-decoic on' : 'hg-vcs-decoic';
  let body;
  if (hasHead) {
    body = '<circle cx="4" cy="3.5" r="1.6"/><circle cx="4" cy="12.5" r="1.6"/>' +
      '<circle cx="12" cy="5" r="1.6"/><path d="M4 5.1v5.8"/>' +
      '<path d="M12 6.6c0 2.2-1.7 3.2-3.4 3.6"/>';
  } else if (isRemote) {
    body = '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>';
  } else if (isTag) {
    body = '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172' +
      'a2 2 0 0 0 .586 1.414l5.704 5.704a2 2 0 0 0 2.828 0l7.586-7.586' +
      'a2 2 0 0 0 .586-1.414V4a2 2 0 0 0-2-2h-7.172z"/>' +
      '<circle cx="7.5" cy="7.5" r=".5"/>';
  } else {
    return '<span class="hg-vcs-deco" title="' + esc(d) + '">' +
      esc(d.length > 14 ? d.slice(0, 13) + '…' : d) + '</span>';
  }
  let tip = esc(d);
  if (hasHead) tip = 'HEAD: ' + tip;
  return '<span class="' + cls + '" title="' + tip + '">' +
    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" ' +
    'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" ' +
    'stroke-linejoin="round" aria-hidden="true">' + body + '</svg></span>';
}

export function vcsFmtDt(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return String(iso || '');
  const p = n => String(n).padStart(2, '0');
  return (d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

// 工程候选合并：文件树根 + Claude 当前会话 cwd + 所有会话 cwd（去重；后端 _project_roots 同口径放行）
export function vcsMergeRoots(roots, hgCwd, sessions) {
  const out = (roots || []).slice();
  if (hgCwd && !out.includes(hgCwd)) out.push(hgCwd);
  // （用户拍板「已打开的工程，不用必须在文件树打开就能看 git」）：所有会话的工程目录都进候选
  for (const s of (sessions || [])) {
    if (s && s.cwd && !out.includes(s.cwd)) out.push(s.cwd);
  }
  return out;
}

// 当前工程取哪一个：已存且仍在候选里 → 用它；否则 Claude 当前工程（在候选里）；再否则第一个
export function vcsPickRoot(roots, hgCwd, saved) {
  return (saved && roots.includes(saved)) ? saved : (roots.includes(hgCwd) ? hgCwd : (roots[0] || ''));
}

// 头部改动计数文案（超时 / 扫描中 / 实质改动数 + 未版本控制 + 符号链接过滤）
export function vcsChgText(D, chgBusy) {
  const _svnU = D.vcs === 'svn' ? (D.files || []).filter(f => f.st === '?') : [];
  return (D.changes_pending && (chgBusy || D.changes_shallow)) ? '全树扫描中…'
    : D.changes_timeout ? '改动数未获取（扫描超时）'
    : `${(D.files || []).length - _svnU.length} 个改动` +
      (_svnU.length || D.truncated_unv ? `（另有 ${_svnU.length}${D.truncated_unv && _svnU.length ? '+' : ''} 个未版本控制）` : '') +
      (D.symlink_hidden ? `（已隐藏 ${D.symlink_hidden} 项网络盘符号链接误报）` : '');
}

// 头部右侧的「执行方式」芯片：ssh（已配置在用）/ smb 带回退原因 / smb 未配置 / 本地盘不显示
export function vcsRemoteChipInfo(D) {
  const mode = (D && D.remote_used) || '';
  const hint = (D && D.remote_hint) || '';
  if (mode === 'ssh') {
    return { label: 'SSH 加速', cls: 'on', title: '正在用构建机执行版本命令（SSH 加速）' };
  }
  if (mode === 'smb') {
    if (hint) return { label: '已配置·已回退', cls: 'warn', title: 'SSH 已配置但本次回退到本地：' + hint };
    return { label: '本地·建议 SSH', cls: 'warn', title: '当前走网络盘本地 svn，扫描很慢——建议启用 SSH 加速' };
  }
  return null;
}

// svn 改动分组：? 未版本控制单独折叠，保留原数组索引（data-i 取行不串位）
export function vcsGroupFiles(D, showUnv) {
  const files = D.files || [];
  const svn = D.vcs === 'svn';
  const core = [], unv = [];
  if (svn) files.forEach((f, i) => { (f.st === '?' ? unv : core).push([f, i]); });
  else files.forEach((f, i) => core.push([f, i]));
  return { svn, core, unv, coreN: svn ? core.length : files.length, showUnv: svn && !!showUnv };
}

// 历史弹窗分页：总页数（总数已知按总数，否则按已载）、是否到底
export function histPagerModel(H, arr, total) {
  const n = (arr || []).length;
  const loadedPages = Math.max(1, Math.ceil(n / H.size));
  // 图形视图带 --all，后端 total 仍是 HEAD 口径——当未知处理
  const atEnd = total != null ? n >= total : (H.exhausted || (H.lastBatch != null && H.lastBatch < (H.lastLimit || 100)));
  const vpages = total != null ? Math.max(1, Math.ceil(total / H.size)) : loadedPages;
  return { n, loadedPages, atEnd, vpages };
}

// 提交历史弹窗左列一行（含 deco 徽标 / 行数 / 日期 / 作者 / 复制按钮）
export function vcsHistRowHtml(c, sel) {
  return `<div class="hg-vcs-hlrow${c.rev === sel ? ' on' : ''}" data-hrev="${esc(c.rev || '')}">` +
    (c.graph ? `<span class="hg-vcs-graph">${esc(c.graph)}</span>` : '') +
    `<span class="hg-vcs-logrev">${esc(c.short || c.rev || '')}${vcsDecoBadge(c.deco)}</span>` +
    `<span class="hg-vcs-logmsg">${esc((c.msg || '').slice(0, 44))}</span>` +
    (c.ins != null ? `<span class="hg-vcs-stat" title="${esc(c.ins || 0)} 增 / ${esc(c.del || 0)} 删">` +
      `<b class="up">+${esc(c.ins || 0)}</b> <b class="del">-${esc(c.del || 0)}</b></span>` : '') +
    `<span class="hg-vcs-logdt">${esc(vcsFmtDt(c.date))}</span>` +
    `<span class="hg-vcs-logau">${esc(c.author || '')}</span>` +
    `<span class="hg-vcs-copybtn" data-copy="${esc(c.rev || '')}" title="复制完整修订号">⧉</span>` +
  `</div>`;
}

export function vcsHistRowsHtml(pg, sel) {
  return (pg || []).map(c => vcsHistRowHtml(c, sel)).join('');
}

// 历史弹窗页码输入框的 HTML（页码可编辑跳转；重绘重建 input，值随当前页）
export function vcsHistPagerInfoHtml(n, page, vpages) {
  return n ? `第 <input autocomplete="off" name="hg_vcs_hpgin" class="hg-vcs-hpgin" value="${page}" ` +
    `title="输入页码回车跳转（共 ${vpages} 页）"> / ${vpages} 页` : '—';
}

// 历史弹窗右下角计数（总数已知显示总数；svn 无 total 显示已载条数）
export function vcsHistCountText(n, total, atEnd) {
  if (!n) return '';
  if (total != null) return `共 ${total} 条`;
  return `已载 ${n} 条` + (atEnd ? '（已到最早）' : '');
}

// 面板最近提交展开行里的改动清单（ins/del 都为 null 时不画，绝不画成 0/0）
export function vcsCommitFilesHtml(files, rev) {
  return (files || []).map(f =>
    `<div class="hg-vcs-cfrow" data-rev="${esc(rev)}" data-path="${esc(f.path)}" data-st="${esc(f.st)}" title="查看该提交中此文件的改动">` +
    `<span class="hg-vcs-cfpath">${esc(f.st)} ${esc(f.path)}</span>` +
    (f.ins == null && f.del == null ? '' :
      `<span class="hg-vcs-cfstat"><b class="up">+${esc(f.ins || 0)}</b> ` +
      `<b class="del">-${esc(f.del || 0)}</b></span>`) +
    `</div>`).join('') || '<div class="hg-vcs-empty">该提交无文件级改动记录</div>';
}

// 提交确认弹窗里的待提交文件清单
export function vcsCommitListHtml(selPaths) {
  return (selPaths || []).map(f =>
    `<div class="hg-vcs-cfile"><span class="hg-vcs-st ${VCS_ST_CLS[f.st] || 'm'}">${esc(f.st)}</span>${esc(f.rel)}</div>`
  ).join('');
}

// 提交确认弹窗的新文件提示（含 warn 图标 HTML）
export function vcsCommitNewHtml(nNew, vcs, warnIcon) {
  if (!nNew) return '';
  return `<div class="hg-vcs-cnew"><span style="vertical-align:-2.5px">${warnIcon || ''}</span> 其中 ${nNew} 个新文件将自动 ` +
    `${vcs === 'svn' ? 'svn add' : 'git add'} 纳入</div>`;
}

// ===== 操作层对话框（分支 / Stash / 标签）的正文与动作条片段 =====

// 分支对话框正文：分支列表 + 远程分支区（warn / 游离 HEAD 提示）
export function vcsBranchBodyHtml(j) {
  if (!j.ok) return `<div class="hg-vcs-rdlg-msg err">${esc(j.err || '读取失败')}</div>`;
  const local = j.local || [];
  const remote = j.remote || [];
  return (j.warn ? `<div class="hg-vcs-rdlg-msg warn">${esc(j.warn)}</div>` : '') +
    (j.detached
      ? `<div class="hg-vcs-rdlg-msg warn">当前处于游离 HEAD（未在任何分支上）——切换分支可回到正常状态。</div>`
      : '') +
    `<div class="hg-vcs-brlist">` +
    (local.length ? local.map(b => {
      const cur0 = b.current ? ' cur' : '';
      const ab = (b.ahead || b.behind)
        ? `<span class="hg-vcs-brab">${b.ahead ? '↑' + b.ahead : ''}${b.behind ? ' ↓' + b.behind : ''}</span>` : '';
      return `<div class="hg-vcs-brrow${cur0}" data-br="${esc(b.name)}">` +
        `<span class="hg-vcs-brname">${b.current ? '● ' : '○ '}${esc(b.name)}</span>` +
        `<span class="hg-vcs-brrev">${esc(b.rev || '')}</span>${ab}` +
        `<span class="hg-vcs-brsub" title="${esc(b.subject || '')}">${esc((b.subject || '').slice(0, 40))}</span>` +
        `<button class="btn ghost hg-vcs-brgo" data-go="${esc(b.name)}"` +
        `${b.current ? ' disabled' : ''}>切换</button>` +
        `<button class="btn ghost hg-vcs-brdel" data-del="${esc(b.name)}"` +
        `${b.current ? ' disabled' : ''} title="删除分支">✕</button></div>`;
    }).join('') : '<div class="hg-vcs-rdlg-msg">暂无本地分支</div>') +
    `</div>` +
    (remote.length
      ? `<div class="hg-vcs-brsec">远程分支（${remote.length}）</div>` +
        `<div class="hg-vcs-brlist">` + remote.map(b =>
          `<div class="hg-vcs-brrow"><span class="hg-vcs-brname">${esc(b.name)}</span>` +
          `<span class="hg-vcs-brrev">${esc(b.rev || '')}</span>` +
          `<span class="hg-vcs-brsub" title="${esc(b.subject || '')}">${esc((b.subject || '').slice(0, 40))}</span></div>`
        ).join('') + `</div>`
      : '');
}

export const VCS_BRANCH_ACTS_HTML =
  `<input class="hg-vcs-rdlg-input" name="newbr" placeholder="新分支名（从当前 HEAD 创建）" spellcheck="false">` +
  `<button class="btn ghost" name="mkbr">新建</button>` +
  `<button class="btn ghost" name="refresh">刷新</button>`;

// Stash 对话框正文
export function vcsStashBodyHtml(j) {
  if (!j.ok) return `<div class="hg-vcs-rdlg-msg err">${esc(j.err || '读取失败')}</div>`;
  const list = j.stashes || [];
  return list.length
    ? `<div class="hg-vcs-brlist">` + list.map((s, i) =>
        `<div class="hg-vcs-strow">` +
        `<span class="hg-vcs-brrev">${esc(s.ref)}</span>` +
        `<span class="hg-vcs-brsub">${esc((s.msg || '').slice(0, 60))}</span>` +
        `<button class="btn ghost" data-pop="${i}">取出</button>` +
        `<button class="btn ghost" data-drop="${i}">删除</button></div>`).join('') + `</div>`
    : '<div class="hg-vcs-rdlg-msg">暂无 stash</div>';
}

export const VCS_STASH_ACTS_HTML =
  `<input class="hg-vcs-rdlg-input" name="stmsg" placeholder="说明（可选）" spellcheck="false">` +
  `<button class="btn ghost" name="push">存入当前改动</button>` +
  `<button class="btn ghost" name="refresh">刷新</button>`;

// 标签对话框正文
export function vcsTagsBodyHtml(j) {
  if (!j.ok) return `<div class="hg-vcs-rdlg-msg err">${esc(j.err || '读取失败')}</div>`;
  const tags = j.tags || [];
  return tags.length
    ? `<div class="hg-vcs-brlist">` + tags.map(t =>
        `<div class="hg-vcs-strow"><span class="hg-vcs-brname">${esc(t.name)}</span>` +
        `<span class="hg-vcs-brrev">${esc(t.rev || '')}</span>` +
        `<span class="hg-vcs-brsub">${esc((t.msg || '').slice(0, 50))}</span>` +
        `<button class="btn ghost" data-deltag="${esc(t.name)}">✕</button></div>`).join('') + `</div>`
    : '<div class="hg-vcs-rdlg-msg">暂无标签</div>';
}

export const VCS_TAGS_ACTS_HTML =
  `<input class="hg-vcs-rdlg-input" name="tname" placeholder="标签名（如 v1.0.0）" spellcheck="false">` +
  `<input class="hg-vcs-rdlg-input" name="tmsg" placeholder="附注（可选，填了就是含注释的标签）" spellcheck="false">` +
  `<button class="btn ghost" name="mktag">创建</button>` +
  `<button class="btn ghost" name="refresh">刷新</button>`;
