// 外部依赖页的勾选规则、红条文案（settings.js 的 <res-pick-rules> 段、
// resources.js 的 <res-bar-rules> 段）
//
// 做法同 html2pdf-shell.test.mjs：从**真实的**源码里按标记切出纯函数段，放进
// vm 上下文真的执行。只依赖 Node 内置模块，不写盘。
//
// 为什么要这么测（2026-11-30 自审第 8 节）：这两个文件原先的前端断言全是读源码
// 字符串，勾错项这类行为问题一个都抓不到——D-1（装不了的两项被默认勾上，两个
// 安装按钮一点就报「未知资源」）、D-11（选了不含三项的资源包后连在线安装也用
// 不了）就是这样漏过去的。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

function cut(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}

const ctx = {};
vm.runInNewContext(cut(read('web/js/sys/settings.js'), 'res-pick-rules') +
                   '\nthis.R = RES_PICK_RULES;', ctx);
const R = ctx.R;
const barCtx = {};
vm.runInNewContext(cut(read('web/js/res/resources.js'), 'res-bar-rules') +
                   '\nthis.bar = _resBarModel;', barCtx);
const bar = barCtx.bar;
// vm 上下文里造出来的对象，原型与本上下文的不同，严格 deepEqual 会因此失败：
// 比较前做一次 JSON 往返（同 html2pdf-shell.test.mjs 的 same()）
const same = (x) => JSON.parse(JSON.stringify(x));

// ---- 假的清单：通道结论照后端 res_boot.install_channels 的真实取值 ----
const it = (kind, name, extra) => Object.assign({
  kind, name, hard: false, ok: false, state: 'missing', offline: true, online: false,
}, extra);
const ITEMS = [
  it('node', 'Node.js / npm', { offline: true, online: true }),
  it('docenv', '文档运行时', { group: 'doc', offline: false, online: false }),
  it('qpdf', 'qpdf', { group: 'doc', offline: false, online: false }),
  it('pandoc', 'Pandoc', { group: 'doc', offline: true, online: true }),
  it('poppler', 'Poppler', { group: 'doc', offline: true, online: true }),
  it('libreoffice', 'LibreOffice', { group: 'doc', offline: true, online: true }),
  it('onlyoffice', 'OnlyOffice', { offline: true, online: false }),
  it('git', 'Git', { ok: true, offline: true, online: true }),
];
const noPkg = () => true;                    // 没选资源包：包里「都有」
const fullPkg = noPkg;
const smallPkg = (k) => ['node', 'git'].includes(k);   // 不含三项的小包

test('每条规则的入参形状没变', () => {
  assert.equal(typeof R.pickable, 'function');
  assert.equal(typeof R.defaultPicks, 'function');
  assert.equal(typeof R.kindsFor, 'function');
  assert.equal(typeof bar, 'function');
});

test('D-1：随安装包自带的缺失项不被默认勾上——装不了的东西不该进安装请求', () => {
  const picks = R.defaultPicks(ITEMS, [], noPkg);
  assert.ok(!picks.includes('docenv') && !picks.includes('qpdf'));
  assert.deepEqual(same(picks.sort()), ['libreoffice', 'node', 'onlyoffice', 'pandoc', 'poppler']);
  assert.ok(!picks.includes('git'));                 // 已就绪的不勾
  assert.equal(R.pickable(ITEMS[1], noPkg), false);  // 文档运行时：勾不了
  assert.equal(R.pickable(ITEMS[2], noPkg), false);  // qpdf：勾不了
});

test('用户点过「忽略」的项不默认勾上（a336R）', () => {
  const picks = R.defaultPicks(ITEMS, ['onlyoffice', 'pandoc'], noPkg);
  assert.ok(!picks.includes('onlyoffice') && !picks.includes('pandoc'));
  assert.ok(picks.includes('poppler'));
});

test('已就绪的项仍可勾：配合「强制重装」才会动它', () => {
  const git = ITEMS.find((x) => x.kind === 'git');
  assert.equal(R.pickable(git, noPkg), true);
});

test('D-11：选了不含三项的资源包——三项仍可勾，离线安装时剔掉，在线安装时保留', () => {
  for (const k of ['pandoc', 'poppler', 'libreoffice']) {
    assert.equal(R.pickable(ITEMS.find((x) => x.kind === k), smallPkg), true, k);
  }
  const picked = ['node', 'pandoc', 'libreoffice'];
  const off = R.kindsFor(picked, ITEMS, 'offline', smallPkg);
  assert.deepEqual(same(off.kinds), ['node']);
  assert.deepEqual(same(off.dropped), ['pandoc', 'libreoffice']);      // 界面据此如实告知
  const on = R.kindsFor(picked, ITEMS, 'online', smallPkg);
  assert.deepEqual(same(on.kinds), picked);
  assert.deepEqual(same(on.dropped), []);
  // 包里有的项两种模式都在
  const both = R.kindsFor(['pandoc'], ITEMS, 'offline', fullPkg);
  assert.deepEqual(same(both), { kinds: ['pandoc'], dropped: [] });
});

test('残留的勾选（文档运行时）两种模式都发不出去', () => {
  // 它本来勾不了；这里模拟的是旧状态、或界面重绘之间残留的 _picked
  assert.deepEqual(same(R.kindsFor(['docenv', 'qpdf'], ITEMS, 'offline', noPkg)),
                   { kinds: [], dropped: ['docenv', 'qpdf'] });
  assert.deepEqual(same(R.kindsFor(['docenv'], ITEMS, 'online', noPkg)),
                   { kinds: [], dropped: ['docenv'] });
});

test('只能离线包的项（OnlyOffice）不进在线安装请求', () => {
  const r = R.kindsFor(['onlyoffice', 'pandoc'], ITEMS, 'online', noPkg);
  assert.deepEqual(same(r.kinds), ['pandoc']);
  assert.deepEqual(same(r.dropped), ['onlyoffice']);
});

test('清单里没有的 kind、空清单：不崩，按发不出去处理', () => {
  assert.deepEqual(same(R.kindsFor(['nosuch'], ITEMS, 'offline', noPkg)),
                   { kinds: [], dropped: ['nosuch'] });
  assert.deepEqual(same(R.kindsFor(['pandoc'], [], 'offline', noPkg)),
                   { kinds: [], dropped: ['pandoc'] });
  assert.deepEqual(same(R.kindsFor([], ITEMS, 'online', noPkg)), { kinds: [], dropped: [] });
  assert.deepEqual(same(R.defaultPicks([], [], noPkg)), []);
  assert.deepEqual(same(R.defaultPicks(undefined, undefined, noPkg)), []);
});

test('红条：缺 Pandoc（可装）——给「去安装」', () => {
  const m = bar([ITEMS.find((x) => x.kind === 'pandoc')]);
  assert.equal(m.showInstall, true);
  assert.equal(m.text, '缺少文档工具：Pandoc —— 只影响 AI 的文档技能，其它功能照常');
});

test('红条 D-1/F-17：只缺文档运行时与 qpdf——不给「去安装」，说清是安装包不完整', () => {
  const m = bar(ITEMS.filter((x) => ['docenv', 'qpdf'].includes(x.kind)));
  assert.equal(m.showInstall, false);            // 那个页面装不了它们
  assert.equal(m.text, '文档运行时 / qpdf 随安装包自带却缺失：安装包不完整，请重新安装前端控制台');
});

test('红条：两类都缺——两句并存，按钮在（有能装的）', () => {
  const m = bar(ITEMS.filter((x) => ['node', 'docenv', 'pandoc'].includes(x.kind)));
  assert.equal(m.showInstall, true);
  assert.equal(m.text,
    '缺少 Node.js / npm —— 相关功能不可用　' +
    '缺少文档工具：Pandoc —— 只影响 AI 的文档技能，其它功能照常　' +
    '文档运行时 随安装包自带却缺失：安装包不完整，请重新安装前端控制台');
});

test('红条：必需项缺失时说「工具无法正常运行」', () => {
  const node = it('node', 'Node.js / npm', { hard: true, online: true });
  assert.equal(bar([node]).text, '缺少 Node.js / npm —— 工具无法正常运行');
});

test('红条：空列表不出文案、不出按钮', () => {
  assert.deepEqual(same(bar([])), { text: '', showInstall: false });
  assert.deepEqual(same(bar(undefined)), { text: '', showInstall: false });
});

test('设置页确实在用这份规则（不是另写一套）', () => {
  const s = read('web/js/sys/settings.js');
  assert.ok(s.indexOf('RES_PICK_RULES.defaultPicks(j.items, j.ignored, inPkg)') >= 0);   // 默认勾选
  assert.ok(s.indexOf('RES_PICK_RULES.kindsFor(picked, (_st && _st.items) || [], mode, inPkg)') >= 0);
  assert.ok(s.indexOf('RES_PICK_RULES.pickable(it, inPkg)') >= 0);
  assert.ok(s.indexOf("/api/resources/status' + (fresh ? '?fresh=1' : ''") >= 0);        // 重新检测
  const r = read('web/js/res/resources.js');
  assert.ok(r.indexOf('var model = _resBarModel(miss, _resAutoBusy);') >= 0);
  assert.ok(r.indexOf('model.showInstall ?') >= 0);
});

// ---- 红条：首启自动准备期间（用户令 2026-12-05：所有资源首启自动装）。busy 为真时
// 能在线装的项不说成「缺少」——它们在装的路上；不在这一轮里的照旧说
const PREPARING = '正在自动准备运行环境…（设置 → 外部依赖安装可查看进度或暂停）';

test('红条：自动准备期间，能在线装的都不说「缺少」，不给「去安装」', () => {
  // node、pandoc、libreoffice 都能在线装 → 在路上；没有任何别的缺失项
  const m = bar(ITEMS.filter((x) => ['node', 'pandoc', 'libreoffice'].includes(x.kind)), true);
  assert.equal(m.showInstall, false);
  assert.equal(m.text, PREPARING);
});

test('红条：准备期间另有不自动装的（OnlyOffice）——那句照常说，按钮在', () => {
  const m = bar(ITEMS.filter((x) => ['node', 'onlyoffice'].includes(x.kind)), true);
  assert.equal(m.showInstall, true);
  assert.equal(m.text, PREPARING + '　' + '另外缺少 OnlyOffice —— 相关功能不可用');
});

test('红条：准备期间随包自带的缺了——仍然是「安装包不完整」，不给按钮', () => {
  const m = bar(ITEMS.filter((x) => ['docenv', 'qpdf', 'pandoc'].includes(x.kind)), true);
  assert.equal(m.showInstall, false);
  assert.equal(m.text, PREPARING + '　' +
    '文档运行时 / qpdf 随安装包自带却缺失：安装包不完整，请重新安装前端控制台');
});

test('红条：busy 为假时与原来一模一样（第三参不传也一样）', () => {
  const list = ITEMS.filter((x) => ['node', 'docenv', 'pandoc'].includes(x.kind));
  const was = bar(list);
  assert.deepEqual(same(bar(list, false)), same(was));
  assert.deepEqual(same(bar(list, undefined)), same(was));
  assert.equal(was.showInstall, true);                 // 对照：同一个列表不 busy 时按钮在
  assert.equal(bar(list, true).text.startsWith(PREPARING), true);
});

test('红条：busy 但没有别的缺失项（空列表）——只说正在准备', () => {
  assert.deepEqual(same(bar([], true)), { text: PREPARING, showInstall: false });
});
