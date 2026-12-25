// 批 10（版本管理 vcs/vcs-panel.js + vcs-git-ops.js React 迁移）的测试：纯逻辑片段（状态类 / deco 徽标 /
// 日期 / 根合并 / 改动计数 / 远端芯片 / svn 改动分组 / 分页模型 / 历史行与分页文案 / 提交清单 /
// 分支·Stash·标签正文）、面板 / 历史壳 / 对话框壳的 SSR 骨架、渲染层约束（不写 innerHTML 拼静态壳）。
// 只依赖 Node 内置模块与工程 vendor 的 React，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot, stubWeb, web } from './helpers/load-web.mjs';
import { serverRenderer } from './helpers/react-server.mjs';

const read = (rel) => fs.readFileSync(path.join(projectRoot, 'web/js', rel), 'utf8');
const T = (extra = {}) => ({ addEventListener() {}, removeEventListener() {}, appendChild() {}, remove() {}, style: {},
  dataset: {}, classList: { contains: () => false, add() {}, remove() {}, toggle() {} }, innerHTML: '', ...extra });
globalThis.window = globalThis.window || T();
globalThis.document = globalThis.document || { body: T(), createElement: () => T(), getElementById: () => null,
  querySelector: () => null, addEventListener() {}, removeEventListener() {} };
globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem() {} };

stubWeb('core/util.js', `
export const esc = (s) => String(s == null ? '' : s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
export const showBanner = () => {};
export const connections = {}; export const tabs = {}; export const termArea = {}; export const activePortId = null;
`);
stubWeb('core/tabs.js', `
export function _initTabDrag() {} export function addTabDisposed() {} export function registerTabKind() {}
export function switchTab() {} export function tabClose() {} export function tabSignal() { return new AbortController().signal; }
`);
stubWeb('term/sidebar.js', `export function refreshSidebar() {}`);
stubWeb('editor/diff-viewer.js', `export function buildDiffViewerTab() {}`);
stubWeb('harness/base.js', `export const _HG = { cwd: null, sessions: [] };`);
stubWeb('harness/modal.js', `export const _hgModalReg = null; export function hgModal() { return Promise.resolve(false); } export function hgModalTrack(ov, close) { return close; }`);
stubWeb('core/timers.js', `export function interval() { return 0; } export function timeout() { return 0; }`);

const pure = await web('vcs/vcs-pure.js');
const state = await web('vcs/vcs-state.js');
const { createElement } = await import('react');
const render = await serverRenderer();

// ---- 纯逻辑 ----

test('vcs-pure：状态类名与文案（符号 -> 类 / 中文）', () => {
  assert.deepEqual(pure.VCS_ST_CLS, { M: 'm', A: 'a', D: 'd', R: 'r', '?': 'u', C: 'c', '!': 'd' });
  assert.equal(pure.VCS_ST_TXT['?'], '未纳管');
  assert.equal(pure.VCS_ST_TXT.C, '冲突');
  assert.equal(pure.VCS_ST_TXT['!'], '丢失');
});

test('vcs-pure：deco 徽标（HEAD=分支图标 / 远端=云 / tag=标签 / 其余缩略文本 / 空串）', () => {
  const head = pure.vcsDecoBadge('(HEAD -> master, origin/main)');
  assert.match(head, /hg-vcs-decoic on/);
  assert.match(head, /title="HEAD: HEAD -&gt; master, origin\/main"/);
  assert.match(head, /<svg /);
  const remote = pure.vcsDecoBadge('(origin/main)');
  assert.match(remote, /class="hg-vcs-decoic"/);
  assert.match(remote, /M17\.5 19H9/);
  const tag = pure.vcsDecoBadge('(tag: v1.0)');
  assert.match(tag, /12\.586 2\.586/);
  const plain = pure.vcsDecoBadge('(backup-branch-very-long-name)');
  assert.match(plain, /class="hg-vcs-deco"/);
  assert.match(plain, /…<\/span>/);
  assert.equal(pure.vcsDecoBadge(''), '');
});

test('vcs-pure：日期格式化 / 工程候选合并与选取', () => {
  assert.equal(pure.vcsFmtDt('2026-01-02T03:04:05'), '1-02 03:04');
  assert.equal(pure.vcsFmtDt('not-a-date'), 'not-a-date');
  const roots = pure.vcsMergeRoots(['A', 'B'], 'B', [{ cwd: 'C' }, { cwd: 'A' }, null, {}]);
  assert.deepEqual(roots, ['A', 'B', 'C']);
  assert.equal(pure.vcsPickRoot(['A', 'B'], 'B', 'A'), 'A', '已存且在候选里→用它');
  assert.equal(pure.vcsPickRoot(['A', 'B'], 'B', 'Z'), 'B', '已存不在候选→Claude 当前工程');
  assert.equal(pure.vcsPickRoot(['A', 'B'], 'Z', null), 'A', '都不在→第一个');
  assert.equal(pure.vcsPickRoot([], 'Z', null), '');
});

test('vcs-pure：头部改动计数（扫描中 / 超时 / 实质改动数排除 svn 未纳管 / 符号链接过滤）', () => {
  assert.equal(pure.vcsChgText({ vcs: 'svn', changes_pending: true, changes_shallow: true, files: [] }, false), '全树扫描中…');
  assert.equal(pure.vcsChgText({ vcs: 'git', changes_timeout: true }, false), '改动数未获取（扫描超时）');
  const D = { vcs: 'svn', files: [{ st: 'M' }, { st: '?' }, { st: '?' }], symlink_hidden: 3 };
  assert.equal(pure.vcsChgText(D, false), '1 个改动（另有 2 个未版本控制）（已隐藏 3 项网络盘符号链接误报）');
  const T2 = { vcs: 'git', files: [{ st: 'M' }], truncated_unv: 5 };
  assert.equal(pure.vcsChgText(T2, false), '1 个改动（另有 0 个未版本控制）', '截断计数也进括注（与原实现一致）');
  assert.equal(pure.vcsChgText({ vcs: 'svn', files: [], truncated_unv: 4 }, false), '0 个改动（另有 0 个未版本控制）', '截断计数也进括注（与原实现一致）');
});

test('vcs-pure：远端执行方式芯片（ssh / smb 已回退 / smb 未配 / 本地不显示）', () => {
  assert.deepEqual(pure.vcsRemoteChipInfo({ remote_used: 'ssh' }), { label: 'SSH 加速', cls: 'on', title: '正在用构建机执行版本命令（SSH 加速）' });
  const fb = pure.vcsRemoteChipInfo({ remote_used: 'smb', remote_hint: 'timeout' });
  assert.equal(fb.label, '已配置·已回退');
  assert.match(fb.title, /timeout/);
  assert.equal(pure.vcsRemoteChipInfo({ remote_used: 'smb' }).label, '本地·建议 SSH');
  assert.equal(pure.vcsRemoteChipInfo({ remote_used: 'local' }), null);
  assert.equal(pure.vcsRemoteChipInfo(null), null);
});

test('vcs-pure：svn 改动分组（? 折叠、保留原数组索引；git 不折叠）', () => {
  const D = { vcs: 'svn', files: [{ rel: 'a', st: 'M' }, { rel: 'b', st: '?' }, { rel: 'c', st: 'A' }] };
  const g = pure.vcsGroupFiles(D, false);
  assert.equal(g.svn, true);
  assert.equal(g.coreN, 2);
  assert.deepEqual(g.core.map(([f]) => f.rel), ['a', 'c']);
  assert.deepEqual(g.core.map(([, i]) => i), [0, 2], '索引保留，data-i 取行不串位');
  assert.deepEqual(g.unv.map(([, i]) => i), [1]);
  assert.equal(g.showUnv, false);
  assert.equal(pure.vcsGroupFiles(D, true).showUnv, true);
  const gg = pure.vcsGroupFiles({ vcs: 'git', files: [{ rel: 'x', st: '?' }] }, true);
  assert.equal(gg.svn, false); assert.equal(gg.coreN, 1); assert.equal(gg.unv.length, 0); assert.equal(gg.showUnv, false);
});

test('vcs-pure：历史弹窗分页模型（总数已知按总数，否则按已载；到底判据）', () => {
  const H = { size: 20, exhausted: false };
  const m = pure.histPagerModel(H, new Array(45).fill({}), 100);
  assert.equal(m.vpages, 5); assert.equal(m.atEnd, false); assert.equal(m.loadedPages, 3);
  assert.equal(pure.histPagerModel({ size: 20, exhausted: false }, new Array(45).fill({}), 45).atEnd, true);
  assert.equal(pure.histPagerModel({ size: 20, exhausted: false }, new Array(45).fill({}), undefined).vpages, 3);
  assert.equal(pure.histPagerModel({ size: 20, exhausted: false, lastBatch: 30, lastLimit: 100 }, new Array(30).fill({}), undefined).atEnd, true);
  assert.equal(pure.histPagerModel({ size: 20, exhausted: true }, new Array(30).fill({}), undefined).atEnd, true);
});

test('vcs-pure：历史列表行 / 分页文案 / 计数 / 提交清单 / 展开清单 HTML', () => {
  const row = pure.vcsHistRowHtml({ rev: 'abc123', short: 'abc', msg: '<hi>', deco: '(HEAD -> m)', ins: 3, del: 1, date: '2026-01-02T03:04:05', author: 'u1' }, 'abc123');
  assert.match(row, /hg-vcs-hlrow on/);
  assert.match(row, /data-hrev="abc123"/);
  assert.match(row, /&lt;hi&gt;/);
  assert.match(row, /hg-vcs-decoic on/);
  assert.match(row, /\+3/);
  assert.match(row, /data-copy="abc123"/);
  const g = pure.vcsHistRowHtml({ rev: 'r2', graph: '* | ', msg: 'm' }, null);
  assert.doesNotMatch(g, /hg-vcs-hlrow on/);
  assert.match(g, /hg-vcs-graph">\* \| /);
  assert.doesNotMatch(g, /hg-vcs-stat/, '无行数统计时不画');
  assert.equal(pure.vcsHistPagerInfoHtml(0, 1, 1), '—');
  assert.match(pure.vcsHistPagerInfoHtml(20, 2, 9), /value="2"/);
  assert.match(pure.vcsHistPagerInfoHtml(20, 2, 9), /共 9 页/);
  assert.equal(pure.vcsHistCountText(0, 5, false), '');
  assert.equal(pure.vcsHistCountText(20, 523, false), '共 523 条');
  assert.equal(pure.vcsHistCountText(40, undefined, false), '已载 40 条');
  assert.equal(pure.vcsHistCountText(40, undefined, true), '已载 40 条（已到最早）');
  const cf = pure.vcsCommitFilesHtml([{ path: 'a.js', st: 'M', ins: 2, del: 1 }, { path: 'b.bin', st: 'A', ins: null, del: null }], 'r1');
  assert.match(cf, /data-rev="r1" data-path="a\.js"/);
  assert.equal((cf.match(/hg-vcs-cfstat/g) || []).length, 1, '二进制不画 0/0');
  assert.match(pure.vcsCommitFilesHtml([], 'r1'), /该提交无文件级改动记录/);
  const cl = pure.vcsCommitListHtml([{ rel: 'x<y', st: '?' }]);
  assert.match(cl, /hg-vcs-st u/);
  assert.match(cl, /x&lt;y/);
  assert.equal(pure.vcsCommitNewHtml(0, 'git', 'W'), '');
  assert.match(pure.vcsCommitNewHtml(2, 'svn', 'W'), /其中 2 个新文件将自动 svn add 纳入/);
});

test('vcs-pure：分支 / Stash / 标签对话框正文片段（含错误态与空态）', () => {
  const b = pure.vcsBranchBodyHtml({ ok: true, local: [{ name: 'main', current: true, rev: 'abc', subject: 's' }, { name: 'dev', ahead: 2, behind: 1, rev: 'd1' }], remote: [{ name: 'origin/x', rev: 'xx' }] });
  assert.match(b, /hg-vcs-brrow cur/);
  assert.match(b, /data-go="dev"/);
  assert.match(b, /data-del="main" disabled/);
  assert.match(b, /↑2 ↓1/);
  assert.match(b, /远程分支（1）/);
  assert.match(pure.vcsBranchBodyHtml({ ok: false, err: '坏' }), /hg-vcs-rdlg-msg err">坏/);
  assert.match(pure.vcsBranchBodyHtml({ ok: true, local: [], remote: [], detached: true }), /游离 HEAD/);
  assert.match(pure.vcsBranchBodyHtml({ ok: true, local: [], remote: [] }), /暂无本地分支/);
  const s = pure.vcsStashBodyHtml({ ok: true, stashes: [{ ref: 'stash@{0}', msg: 'm' }] });
  assert.match(s, /data-pop="0"/);
  assert.match(s, /data-drop="0"/);
  assert.match(pure.vcsStashBodyHtml({ ok: true, stashes: [] }), /暂无 stash/);
  const t = pure.vcsTagsBodyHtml({ ok: true, tags: [{ name: 'v1', rev: 'r', msg: 'x' }] });
  assert.match(t, /data-deltag="v1"/);
  assert.match(pure.vcsTagsBodyHtml({ ok: true, tags: [] }), /暂无标签/);
  assert.match(pure.VCS_BRANCH_ACTS_HTML, /name="mkbr"/);
  assert.match(pure.VCS_STASH_ACTS_HTML, /name="push"/);
  assert.match(pure.VCS_TAGS_ACTS_HTML, /name="mktag"/);
});

// ---- 仓库与渲染层登记 ----

test('vcs-state：六个仓库初值齐全；VCS_OPS 未登记时查表报错', () => {
  for (const k of ['panelStore', 'histStore', 'commitStore', 'remoteStore', 'dlgStore', 'cfmStore']) {
    assert.equal(typeof state[k].get, 'function', k);
    assert.equal(typeof state[k].set, 'function', k);
    assert.equal(typeof state[k].subscribe, 'function', k);
  }
  assert.equal(typeof state.vcsApi.flush, 'function');
  assert.throws(() => state._vcsOp('没有这个'), /操作层未登记：没有这个/);
});

test('vcs-view SSR：面板空态 / 加载态 / 非版本控制目录 / 只读头 / 操作条与最近提交', async () => {
  const view = await web('vcs/vcs-view.js');
  const mk = (snap) => ({ get: () => snap, subscribe: () => () => {} });
  const ctl = {};
  const base = { roots: null, root: '', busy: false, data: null, log: null, total: undefined, out: '',
    selSet: new Set(), selSize: 0, expSet: new Set(), cfHtml: {}, showUnv: false, chgBusy: false };
  let html = render(createElement(view.VcsPanel, { store: mk(base), ctl }));
  assert.match(html, /hg-vcs-pane/);
  assert.match(html, /data-vcs-root/);
  assert.match(html, /加载中…/);
  html = render(createElement(view.VcsPanel, { store: mk(Object.assign({}, base, { roots: [] })), ctl }));
  assert.match(html, /先在左侧文件树「＋」打开一个工程目录/);
  html = render(createElement(view.VcsPanel, { store: mk(Object.assign({}, base, { data: { vcs: null }, roots: ['A'] })), ctl }));
  assert.match(html, /非版本控制目录/);
  // 后端真返回的形状：非工作副本（code=not_wc）走中性的「非版本控制目录」，不是错误块 + 重试
  html = render(createElement(view.VcsPanel, { store: mk(Object.assign({}, base, { data: { err: '该目录不是 git / svn 工作副本', code: 'not_wc', vcs: null }, roots: ['A'] })), ctl }));
  assert.match(html, /非版本控制目录/);
  assert.doesNotMatch(html, /重试/);
  const D = { vcs: 'git', tool: true, branch: 'main', rev: 'abc', files: [{ rel: 'a.js', path: 'a.js', st: 'M' }, { rel: 'b.js', path: 'b.js', st: '?' }], remote_used: 'ssh' };
  const snap = Object.assign({}, base, { roots: ['A'], root: 'A', data: D, selSize: 1, selSet: new Set(['a.js']), log: Array.from({ length: 25 }, (_, i) => ({ rev: 'r' + i, short: 'r' + i, msg: 'hello', ins: 1, del: 2, author: 'me' })), total: 30 });
  html = render(createElement(view.VcsPanel, { store: mk(snap), ctl }));
  assert.match(html, /hg-vcs-branchbtn/);
  assert.match(html, /SSH 加速/);
  assert.match(html, /name="hg_vcs_commit"[^>]*>☑ 提交（1）/);
  assert.match(html, /name="hg_vcs_push"/);
  assert.match(html, /hg-vcs-frow/);
  assert.match(html, /hg-vcs-ck/);
  assert.match(html, /name="hg_vcs_addone"/, '? 行带 ＋ 纳入按钮');
  assert.match(html, /最近提交/);
  assert.match(html, /data-vcsrev="r0"/);
  assert.equal((html.match(/class="hg-vcs-logrow"/g) || []).length, 20, '内嵌列表 20 封顶');
  assert.match(html, /已显示最近 20 \/ 共 30 条/);
  const svnSnap = Object.assign({}, snap, { data: { vcs: 'svn', tool: true, files: [{ rel: 'u', st: '?' }], changes_pending: false }, showUnv: false });
  html = render(createElement(view.VcsPanel, { store: mk(svnSnap), ctl }));
  assert.doesNotMatch(html, /name="hg_vcs_push"/, 'svn 不渲染 git 专属操作');
  assert.match(html, /data-vcs-unv="1"/);
  assert.match(html, /▸ 未版本控制 1 个/);
});

test('vcs-view SSR：历史弹窗壳（git 带作者与图形按钮，svn 不带；关闭时不渲染）', async () => {
  const view = await web('vcs/vcs-view.js');
  const mk = (snap) => ({ get: () => snap, subscribe: () => () => {} });
  assert.equal(render(createElement(view.VcsHistOverlay, { store: mk({ open: false }) })), '');
  const st = { open: true, vcs: 'git', branch: 'main', isSvn: false, searchPh: '关键字（多词 AND，含正文）', size: 50, graph: true };
  let html = render(createElement(view.VcsHistOverlay, { store: mk(st) }));
  assert.match(html, /提交历史 · git · ⎇ main/);
  assert.match(html, /data-vcs-hq="author"/);
  assert.match(html, /data-vcs-graph[^>]*on/);
  assert.match(html, /data-vcs-hlist/);
  assert.match(html, /data-vcs-hdetail/);
  assert.match(html, /<option value="50" selected="">50<\/option>/);
  html = render(createElement(view.VcsHistOverlay, { store: mk(Object.assign({}, st, { isSvn: true, graph: false, searchPh: 'k' })) }));
  assert.doesNotMatch(html, /data-vcs-hq="author"/);
  assert.doesNotMatch(html, /data-vcs-graph/);
});

test('vcs-view SSR：状态获取失败只出错误块与重试，不出「非版本控制目录」', async () => {
  const view = await web('vcs/vcs-view.js');
  const mk = (snap) => ({ get: () => snap, subscribe: () => () => {} });
  const ctl = {};
  const base = { roots: ['A'], root: 'A', busy: false, log: null, total: undefined, out: '',
    selSet: new Set(), selSize: 0, expSet: new Set(), cfHtml: {}, showUnv: false, chgBusy: false };
  const html = render(createElement(view.VcsPanel, { store: mk(Object.assign({}, base, { data: { err: 'network down', vcs: null } })), ctl }));
  assert.match(html, /network down/);
  assert.match(html, /重试/);
  assert.doesNotMatch(html, /非版本控制目录/, '请求失败不误报为不是版本库');
  assert.doesNotMatch(html, /hg-vcs-head/, '失败态不渲染头部');
});

test('vcs-view：历史弹窗壳受控项（页大小 / 图形 / 清除筛选 / 快捷档）由 store 与 ctl 驱动，不靠 DOM 手改', async () => {
  const view = await web('vcs/vcs-view.js');
  const mk = (snap) => ({ get: () => snap, subscribe: () => () => {} });
  const hits = [];
  const ctl = { close: () => hits.push('close'), refresh: () => hits.push('refresh'), prev: () => hits.push('prev'), next: () => hits.push('next'),
    size: (v) => hits.push('size:' + v), graph: () => hits.push('graph'), chip: (k) => hits.push('chip:' + k) };
  const store = mk({ open: true, vcs: 'git', branch: 'main', isSvn: false, searchPh: 'k', size: 50, graph: true, chipOn: '7d', clearShow: true });
  const html = render(createElement(view.VcsHistOverlay, { store, ctl }));
  assert.match(html, /data-vcs-graph=""[^>]*class="btn ghost hg-vcs-chip on"|class="btn ghost hg-vcs-chip on"[^>]*data-vcs-graph/);
  assert.match(html, /data-vcs-chip="7d"[^>]*class="btn ghost hg-vcs-chip on"|class="btn ghost hg-vcs-chip on"[^>]*data-vcs-chip="7d"/);
  assert.equal(/data-vcs-hclear[^>]*style="display:none"/.test(html), false, '有筛选时清除按钮可见');
  assert.match(html, /<option value="50" selected="">50<\/option>/, '页大小选项随 store');
  const html2 = render(createElement(view.VcsHistOverlay, { store: mk({ open: true, vcs: 'git', isSvn: false, searchPh: 'k', size: 20, graph: false, chipOn: '', clearShow: false }), ctl }));
  assert.match(html2, /data-vcs-hclear="true"[^>]*style="display:none"/);
  assert.doesNotMatch(html2, /hg-vcs-chip on/);
  // 受控项在 store 变化时跟着变（两次渲染的差异只来自快照）
  assert.notEqual(html, html2);
  // 控制器不拥有页大小 / 图形开关的 DOM 事件（行为面在 vcs-ctl.test.mjs 的 ctl 回调用例里验）
  const panelSrc = read('vcs/vcs-panel.js');
  assert.equal(/\[data-vcs-hsize\]'\)\.onchange/.test(panelSrc), false, '页大小不再手改 DOM onchange');
  assert.equal(/data-vcs-graph\]'\)/.test(panelSrc), false, '图形开关不靠 DOM onclick 与 classList');
});

test('vcs-view SSR：提交弹窗 / 远端弹窗 / 对话框与确认框壳', async () => {
  const view = await web('vcs/vcs-view.js');
  const mk = (snap) => ({ get: () => snap, subscribe: () => () => {} });
  const ctl = {};
  assert.equal(render(createElement(view.VcsCommitModal, { store: mk({ open: false }), ctl })), '');
  let html = render(createElement(view.VcsCommitModal, { store: mk({ open: true, title: '提交 2 个文件（git）', listHtml: '<div class="hg-vcs-cfile">a</div>', newHtml: '<div class="hg-vcs-cnew">n</div>' }), ctl }));
  assert.match(html, /提交 2 个文件（git）/);
  assert.match(html, /hg-vcs-cfile/);
  assert.match(html, /textarea name="hg_vcs_msg"/);
  html = render(createElement(view.VcsRemoteDlg, { store: mk({ open: true, loading: true }), ctl }));
  assert.match(html, /读取配置…/);
  html = render(createElement(view.VcsRemoteDlg, { store: mk({ open: true, err: 'x' }), ctl }));
  assert.match(html, /配置读取失败：x/);
  html = render(createElement(view.VcsRemoteDlg, { store: mk({ open: true, loading: false, err: '', root: 'R', probe: { is_network: true, configured: false, drive: 'Z:', profiles: [{ id: 1, host: 'h', user: 'u', port: 22, auth: 'password' }] }, fields: {}, profileId: null, newConn: null, remoteRoot: null, msg: 'm', msgKind: 'info', busy: false }), ctl }));
  assert.match(html, /hg-vcs-rdlg-card/);
  assert.match(html, /启用 SSH 加速/);
  assert.match(html, /data-rm-f="profile_id"/);
  assert.match(html, /data-rm-newconn="true" style="display:none"/);
  assert.match(html, /data-rm="test"/);
  html = render(createElement(view.VcsDialogs, { store: mk({ open: true, title: '分支', sub: 'R', bodyHtml: '<b>B</b>', actsHtml: '<i>A</i>' }), cfm: mk({ open: false }) }));
  assert.match(html, /hg-vcs-rdlg-title">分支<span class="hg-vcs-rdlg-sub2">R<\/span>/);
  assert.match(html, /name="dlg_close"/);
  html = render(createElement(view.VcsDialogs, { store: mk({ open: false }), cfm: mk({ open: true, title: '确认', bodyHtml: 'B', buttons: [{ label: '取消', value: false }, { label: '执行', primary: true, value: true }] }) }));
  assert.match(html, /hg-vcs-cfm/);
  assert.match(html, /class="btn primary" data-vcs-cfm-btn="1" autofocus="">执行/, '主按钮自动拿焦点（Enter 确认）');
  assert.equal(render(createElement(view.VcsDialogs, { store: mk({ open: false }), cfm: mk({ open: false }) })), '');
});

test('渲染层：导出表面动态可见（挂载入口齐全，操作层导出齐全）', async () => {
  const panel = await web('vcs/vcs-panel.js');
  const ops = await web('vcs/vcs-git-ops.js');
  const view = await web('vcs/vcs-view.js');
  // 导出表面：动态断言
  for (const name of ['VCS', 'buildVcsPanelTab', '_vcsReload', '_vcsReloadLog', 'VCS_OPS', '_vcsActivate', '_vcsHistOpen', '_vcsHistClose']) {
    assert.ok(name in panel, '缺导出 ' + name);
  }
  assert.equal(typeof panel.buildVcsPanelTab, 'function');
  assert.equal(typeof panel._vcsReload, 'function');
  assert.equal(typeof panel._vcsReloadLog, 'function');
  assert.equal(typeof panel._vcsHistOpen, 'function');
  assert.equal(typeof panel._vcsHistClose, 'function');
  assert.equal(typeof view.mountPanel, 'function');
  assert.equal(typeof view.mountHist, 'function');
  assert.equal(typeof view.mountCommit, 'function');
  assert.equal(typeof view.mountRemote, 'function');
  assert.equal(typeof view.mountDialogs, 'function');
  for (const name of ['_vcsBranchDialog', '_vcsStashDialog', '_vcsTagsDialog']) {
    assert.equal(typeof ops[name], 'function', '操作层导出 ' + name);
  }
});
