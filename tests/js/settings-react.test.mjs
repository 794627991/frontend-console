// 批 09（设置页 sys/settings.js React 迁移）的测试：纯逻辑（按键录制 / 清理提示 / 在线源判定 /
// 清单行模型 / 文档技能提示）、外壳控制器（弹窗开合 / 分区切换 / FAQ 扩展）、组件 SSR 骨架。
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
export const esc = (s) => String(s == null ? '' : s);
export const showBanner = () => {};
export const notifyPop = () => ({});
export const _ddConfirm = async () => true;
export const connections = {}; export const tabs = {}; export const termArea = {};
export const $ = () => null; export const _HK = {};
`);
stubWeb('core/theme.js', `
export const THEMES = [{ id: 'deepblue', name: '深空蓝', desc: 'd', group: 'dark' }, { id: 'paper', name: '午夜纸', desc: 'p', group: 'light' }];
export const _isLight = () => false;
export const _openCustomPanel = () => {};
export const applyFontSettings = () => {};
export const applyTheme = () => {};
export const termFontSize = 13; export const uiZoom = 100; export const rememberTermKeys = () => {};
`);
stubWeb('core/skin.js', `
export const STYLES = [{ id: 'default', name: '默认', desc: 'd' }];
export const applyStyle = () => {}; export const toggleNoGpuMode = () => {}; export const togglePerfMode = () => {};
`);
stubWeb('core/tabs.js', `
export const _tabGetMode = () => 'flat'; export const _tabSetMode = () => {};
export function tabSignal() { return new AbortController().signal; }
`);
stubWeb('editor/nav.js', `export const NavJump = { getKeys: () => ({}), applyKeys() {}, keyLabel: (s) => s };`);
stubWeb('editor/editor.js', `
export const _mdPvSetTheme = () => {}; export const _mdPvTheme = 'auto'; export const openFileSmart = () => {};
`);
stubWeb('core/dialog.js', `export async function _ddConfirm() { return true; } export async function _edConfirm() { return true; }`);
stubWeb('core/shell.js', `export const shell = { available: false, has: () => false, onUpdateFailed: () => {}, dlRefresh() {} };`);
stubWeb('core/sense.js', `export function onUiAction() {} export function dispatchUi() {} export function hasUiAction() { return true; }`);
stubWeb('net/downloads.js', `export const DL = { refresh() {} };`);
stubWeb('sys/updater-ui.js', `export const FC_UPDATE = { mount() {} };`);
stubWeb('sys/api-connect.js', `export async function mountConnectWizard() {} export function nudgeIfNotConnected() {} export async function fetchProviders() { return { providers: [] }; }`);
stubWeb('sys/profile-models.js', `export function mountProfileModels() {} export function pmCollect() {} export function pmFmtWin() {} export function pmParseWin() {}`);
stubWeb('core/timers.js', `export function interval() { return 0; } export function timeout() { return 0; }`);
stubWeb('res/resources.js', `export const ResPanel = { open() {}, refresh() {}, install() {}, cancel() {}, follow() {}, onPoll() {}, autoStart() {}, prepareAct() {} };`);
stubWeb('res/auto-prepare.js', `export function mountAutoPrepare() { return () => {}; }`);

const pure = await web('sys/settings-pure.js');
const ctl = await web('sys/settings-ctl.js');
const profCtl = await web('sys/settings-profiles-ctl.js');
const panes = await web('sys/settings-panes.js');
const { createElement } = await import('react');
const render = await serverRenderer();
const mkStore = (init) => { let st = init; const subs = new Set(); return {
  get: () => st,
  subscribe: (fn) => { subs.add(fn); return () => subs.delete(fn); },
  set: (p) => { st = Object.assign({}, st, p); for (const f of Array.from(subs)) f(st); return st; } }; };

test('settings-pure：按键录制规则（截图 / 搜索 / 代码跳转）', () => {
  const { hkFromEvent } = pure;
  assert.deepEqual(hkFromEvent({ key: 'Escape' }, 'snip'), { cancel: true });
  assert.deepEqual(hkFromEvent({ key: 'a', ctrlKey: true }, 'snip'), { combo: 'ctrl+a' });
  assert.ok(hkFromEvent({ key: 'a' }, 'snip').hint, '字母裸按给提示不录制');
  assert.deepEqual(hkFromEvent({ key: 'F5' }, 'snip'), { combo: 'f5' });
  assert.ok(hkFromEvent({ key: 'a', metaKey: true }, 'search').hint, '搜索不认 Win 键（与原实现一致：字母需 Ctrl/Alt/Shift）');
  assert.deepEqual(hkFromEvent({ key: 'a', ctrlKey: true }, 'search'), { combo: 'ctrl+a' });
  assert.deepEqual(hkFromEvent({ key: 'Control', ctrlKey: true }, 'nav', 'def'), { ignore: true });
  assert.deepEqual(hkFromEvent({ key: 'ArrowLeft' }, 'nav', 'back').banner !== undefined, true, '裸方向键被拦');
  assert.deepEqual(hkFromEvent({ key: 'ArrowLeft', altKey: true }, 'nav', 'back'), { combo: 'alt+arrowleft' });
  assert.ok(hkFromEvent({ key: 'ArrowRight', altKey: true }, 'nav', 'def').banner, '方向键只给后退/前进');
  assert.ok(hkFromEvent({ key: 'Enter', ctrlKey: true }, 'nav', 'def').banner, '主键白名单');
});

test('settings-pure：在线源判定（npm / pip 独立键与旧键兜底）', () => {
  const { netOk } = pure;
  assert.equal(netOk({ npm: { ok: true } }, 'claude'), true);
  assert.equal(netOk({ node: { ok: true } }, 'codegraph'), true);
  assert.equal(netOk({ node: { ok: true }, pip: { ok: false } }, 'pydeps'), false, 'pip 键存在且 false 如实回 false');
  assert.equal(netOk({ node: { ok: true } }, 'pydeps'), true, '旧后端无 pip 键退回 node 面');
  assert.equal(netOk({ pandoc: { ok: true } }, 'pandoc'), true);
  assert.equal(netOk(null, 'pandoc'), false);
});

test('settings-pure：清理提示按回收站 / 本地位置切换；NO_POLICY 与 POLICY 覆盖目标', () => {
  const { dangerFor, POLICY, NO_POLICY } = pure;
  assert.ok(dangerFor('downloads', { trash: true }).includes('移入回收站'));
  assert.ok(dangerFor('downloads', { trash: false }).includes('不进回收站'));
  assert.ok(dangerFor('dlcache', { trash: true }).includes('安装包会移入回收站'));
  assert.ok(dangerFor('dlcache', { trash: false }).includes('无法恢复'));
  assert.equal(dangerFor('logs', {}), '全部清空：该目录下所有串口日志都会被删除，无法恢复');
  assert.ok(POLICY.downloads.includes('手动删除'));
  assert.equal(NO_POLICY.logs && NO_POLICY.downloads && NO_POLICY.dlcache && NO_POLICY.ask, true);
  assert.equal(!!NO_POLICY.uploads, false);
});

test('settings-pure：清单行模型与文档技能提示', () => {
  const { resRowModel, docSkillNotes, pkgInfoText, _ddFmtSize } = pure;
  const okIt = { kind: 'docenv', name: '文档运行时', ok: true, state: 'ok', ver: '3.12', offline: false, online: false };
  const r = resRowModel(okIt, () => false, false);
  assert.equal(r.ok, true);
  assert.equal(r.nosrc, ''); assert.equal(r.bundled, '');
  assert.equal(r.badge, '✓ 已就绪');
  const miss = resRowModel({ kind: 'pandoc', name: 'Pandoc', ok: false, state: 'missing', offline: true, online: true, detail: '缺' }, () => false, false);
  assert.equal(miss.nosrc, '包内不含（可在线安装）');
  assert.equal(miss.detail, '缺');
  const unk = resRowModel({ kind: 'x', name: 'X', ok: false, state: 'unknown', group: 'doc', detail: '超时', offline: true, online: true }, () => true, false);
  assert.equal(unk.unk, true); assert.equal(unk.detail, '超时', '文档工具的 unknown 照常显示 detail');
  const unk2 = resRowModel({ kind: 'y', name: 'Y', ok: false, state: 'unknown', group: '', detail: '超时', offline: true, online: true }, () => true, false);
  assert.equal(unk2.detail, '', '非文档工具的 unknown 不显示 detail');
  const notes = docSkillNotes({ names: { docx: 'fc-docx' }, conflicts: ['docx'], local_modified: [] });
  assert.equal(notes.length, 1);
  assert.ok(notes[0].text.includes('fc-docx'));
  assert.ok(pkgInfoText({ name: '包A', size: 2048, kinds: { node: 1 }, plain_len: 14680064 }).includes('14.0 MB'));
  assert.equal(_ddFmtSize(2048), '2.0 KB');
});

test('settings-ctl：打开弹窗 / 切换分区 / addFaqItem 校验空串 / 分区表 8 项', () => {
  const hostEl = T({ id: '' });
  const body = globalThis.document.body;
  body.appendChild = (el) => { body.last = el; return el; };
  globalThis.document.createElement = () => hostEl;
  globalThis.document.querySelector = () => null;
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  ctl.setApi.mountModal = null;   // 外壳控制器单测：不真建 React 根（SSR 用例另测组件本身）
  const showLog = [];
  hostEl.classList.toggle = (cls, on) => { if (cls === 'show') showLog.push(!!on); };
  ctl.openSettingsPanel('api');
  assert.equal(hostEl.id, 'settingsModal');
  assert.equal(ctl.modalStore.get().section, 'api');
  assert.equal(ctl.modalStore.get().open, true);
  assert.ok(showLog.length >= 1 && showLog.every(Boolean), '打开时给 #settingsModal 加 show 类：' + JSON.stringify(showLog));
  ctl.showSection('resources');
  assert.equal(ctl.modalStore.get().section, 'resources');
  assert.equal(showLog[showLog.length - 1], true);
  ctl.closeSettingsPanel();
  assert.equal(ctl.modalStore.get().open, false);
  assert.equal(showLog[showLog.length - 1], false, '关闭时移除 show 类');
  assert.throws(() => ctl.pushFaq('   '), /非空的文本/);
  ctl.pushFaq('• 自定义条目');
  assert.deepEqual(ctl.modalStore.get().faq, ['• 自定义条目']);
  assert.equal(pure.SET_SECTIONS.length, 8);
});

test('settings-profiles-ctl：方案卡 HTML 带 data 锚点与按钮语义', () => {
  const html = profCtl.profListHtml({ active: 'A', switching: false, profiles: [
    { name: 'A', base_url: 'http://a', token_masked: 'sk-…1234', legacy: false, models: [{}, {}] },
    { name: 'B', legacy: true, models: [] }] });
  assert.ok(html.includes('data-profcard="A"') && html.includes('data-profcard="B"'));
  assert.ok(html.includes('data-profrename="A"') && html.includes('data-profmodels="A"') && html.includes('data-profdel="A"'));
  assert.ok(html.includes('● 默认') && html.includes('data-prof="B"'));
  assert.ok(html.includes('模型 2 个 ▾'));
  assert.ok(html.includes('旧格式'));
  assert.ok(profCtl.profListHtml({ active: '', profiles: [] }).includes('暂无方案'));
});

test('SettingsModal SSR：左导航 8 项与默认分区骨架；切到外部依赖 / 帮助', () => {
  const st0 = mkStore({ open: true, section: 'term', faq: ['• 扩展条目'] });
  const html = render(createElement(panes.SettingsModal, { store: st0, onSection() {}, onClose() {} }));
  assert.ok(html.includes('id="stClose"') && html.includes('id="stNav"') && html.includes('id="stPane"'));
  assert.equal((html.match(/class="set-nav-item/g) || []).length, 8);
  // 终端设置已改三段（终端 / 性能与窗口 / 快捷键统一表），旧的整页「保存」按钮退役
  assert.ok(html.includes('data-sec="term"') && html.includes('id="tkCardTerm"') && html.includes('id="tkCardKeys"'));
  assert.ok(html.includes('id="tkFilter"') && html.includes('data-hkbtn="snip"') && !html.includes('id="tkSave"'));
  const htmlRes = render(createElement(panes.SettingsModal, { store: mkStore({ open: true, section: 'reinstall', faq: [] }), onSection() {}, onClose() {} }));
  assert.ok(htmlRes.includes('id="rsAuto"') && htmlRes.includes('id="rsGo"'), '旧分区名 reinstall 别名到外部依赖');
  const htmlHelp = render(createElement(panes.SettingsModal, { store: mkStore({ open: true, section: 'help', faq: ['• 扩展条目'] }), onSection() {}, onClose() {} }));
  assert.ok(htmlHelp.includes('hpOpenReadme') && htmlHelp.includes('• 扩展条目'));
  const htmlApi = render(createElement(panes.SettingsModal, { store: mkStore({ open: true, section: 'api', faq: [] }), onSection() {}, onClose() {} }));
  assert.ok(htmlApi.includes('id="aiWizard"') && htmlApi.includes('id="profList"') && htmlApi.includes('id="profSaveCur"'));
  // 「Claude API 配置」独立区块已整合进方案卡：六档模型映射、上下文窗口、整卡保存一律不再出现在渲染层
  for (const gone of ['apiSaveAll', 'data-mk=', 'data-mk1m', 'apiCtxWindow', 'apiMaxCtx', 'apiCompactPct', 'apiTokenInput', 'apiBaseUrl', '模型映射', '上下文窗口与自动压缩']) {
    assert.ok(!htmlApi.includes(gone), '应已删除：' + gone);
  }
});

test('新建配置模式：状态单一来源 apiProfState.newMode，＋新建置 true、bump 写入 apiStore', async () => {
  const apiCtl = await web('sys/settings-api-ctl.js');
  const { apiProfState } = profCtl;
  const src = read('sys/settings-api-ctl.js');
  assert.ok(!src.includes('_stApiNewMode'), '不再存在与 apiProfState 双写的私有变量');
  const v0 = apiCtl.apiStore.get().v;
  apiProfState.newMode = true;
  apiCtl.bumpApiPane();
  assert.equal(apiCtl.apiStore.get().newMode, true, 'bump 把新建模式写进渲染层仓库');
  assert.equal(apiCtl.apiStore.get().v, v0 + 1, 'v 自增触发 ApiPane 换 key 重挂');
  apiProfState.newMode = false;
  apiCtl.bumpApiPane();
  assert.equal(apiCtl.apiStore.get().newMode, false);
  assert.equal(apiCtl.apiStore.get().v, v0 + 2);
  // 常态（非新建）点「设为默认」不 bump（保留展开的模型表），新建模式点则 bump 退出
  assert.ok(read('sys/settings-profiles-ctl.js').includes('if (wasNew) deps.bump(); else renderProfiles();'));
});

test('渲染层约束：dangerouslySetInnerHTML 只放图标常量 / 无内联 on* 事件属性', () => {
  const src = read('sys/settings-panes.jsx') + read('sys/settings-api.jsx') + read('sys/settings-res.jsx') + read('sys/profile-models-panel.jsx');
  const re = /dangerouslySetInnerHTML=\{\{\s*__html:\s*([^}]+?)\}\}/g;
  let m, n = 0;
  while ((m = re.exec(src))) {
    n++;
    const v = m[1].trim();
    assert.ok(/^(ICO16\.|[a-zA-Z_]+\.[a-zA-Z_]+$|[a-zA-Z_]+$)/.test(v), '图标 via 常量/变量：' + v);
  }
  assert.ok(n >= 10, '检查范围非空');
  assert.ok(src.includes('ICO16.eye') && src.includes('ICO16.eyeOff'), '眼睛图标用 ICO16 图标库');
  assert.doesNotMatch(src, /\son[A-Z][a-zA-Z]*="/);
  for (const f of ['settings-ctl.js', 'settings-misc-ctl.js', 'settings-term-ctl.js', 'settings-appearance-ctl.js',
    'settings-data-ctl.js', 'settings-api-ctl.js', 'settings-profiles-ctl.js', 'settings-res-ctl.js']) {
    const s = read('sys/' + f);
    assert.ok(!/\bsetInterval\s*\(/.test(s), f + ' 不许原生 setInterval');
  }
});
