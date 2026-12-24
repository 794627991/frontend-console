// 分屏侧边按会话记忆（2026-12-07 用户令：「某 A 会话开着的侧边，比如打开的文件，或者
// AI 浏览器，从 B 会话切回 A，打开的侧边不消失，除非是用户之前手动关闭的」）。
//
// 做法同 model-menu.test.mjs：按标记从真实的 subpane.js 里切出纯函数段放进 vm 直接测
// 行为；接线（清场前记下、切回后恢复）把那两个函数体也切出来、配上假的分屏状态真的
// 跑。每条带变异对照：把源码改回「修好之前的写法」，断言必须红。
//
// 为什么要钉：切会话会把分屏整个清场，切回来是重建的。原先「要不要恢复」只认「用户
// 亲手打开过」——AI 浏览器是 AI 自动展开的、文档面板是 AI 在标签里打开过的，切走
// 再切回就没了（用户实锤「切回 A 会话，AI 浏览器没了，侧边框整个没有了」）。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const SUB = read('web/js/harness/subpane.js');
const SESS = read('web/js/harness/sessions.js');
const AIBR = read('web/js/harness/ai-browser.js');

function cutTag(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `源码里找不到标记段 <${tag}>`);
  return src.slice(a, b);
}

/** subpane.js 的函数体整体缩进两格：从函数头到第一个「换行 + 两格右花括号」。
 *  切出来的片段首尾都带换行——对片段再切一次（变异对照）也找得到头尾。 */
function cutFn(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, 'subpane.js 里找不到 ' + head);
  const b = src.indexOf('\n  }\n', a);
  assert.ok(b > a, 'subpane.js 里 ' + head + ' 的结尾找不到');
  return src.slice(a, b + '\n  }\n'.length);
}

/** vm 那边造出来的对象原型跟这边不一样：化成本 realm 的普通值再比。 */
const plain = (v) => JSON.parse(JSON.stringify(v));

// 伪 tab 的判据与 subpane._subIsPseudo 同款结果：伪 tab 都以 __ 开头
const isP = (t) => String(t).indexOf('__') === 0;

// ---------------------------------------------------------------- 纯函数
const M = (() => {
  const ctx = {};
  vm.runInNewContext(cutTag(SUB, 'side-memo') +
                     '\nthis.M = { _subMemoTake, _subMemoWants, _subMemoPlan };', ctx);
  return ctx.M;
})();
// 取出来的对象是 vm 那边造的：化成本 realm 的普通值再比
const take = (...a) => plain(M._subMemoTake(...a));
const plan = (...a) => plain(M._subMemoPlan(...a));

test('记下切走那一刻的样子：开着没、激活的是谁、哪些是伪 tab、回合终结收不收', () => {
  const m = take('__aibr__', ['__team__', '__aibr__', 't1'], true, true, isP);
  assert.deepEqual(m, { open: true, active: '__aibr__', manual: true, pseudo: ['__team__', '__aibr__'] });
  // 窗格关着（用户亲手收起 / 关到最后一个不剩）就是关着；没有激活 tab 记成空串
  assert.equal(take('__aibr__', ['__aibr__'], false, false, isP).open, false);
  assert.equal(take(null, [], false, true, isP).active, '');
  assert.deepEqual(take(null, null, false, true, isP).pseudo, []);
  assert.equal(M._subMemoWants({ open: true }), true);
  assert.equal(M._subMemoWants({ open: false }), false);
  assert.equal(M._subMemoWants(null), false);
  assert.equal(M._subMemoWants(undefined), false);
  // 对照（变异）：切走时窗格关着也记成开着 → 用户关掉的侧边切回来会自己弹
  const bad = cutTag(SUB, 'side-memo').replace('open: !!paneVisible', 'open: true');
  assert.notEqual(bad, cutTag(SUB, 'side-memo'));
  const bc = {};
  vm.runInNewContext(bad + '\nthis.T = _subMemoTake;', bc);
  assert.equal(bc.T(null, [], false, false, isP).open, true);
});

test('恢复方案：切走时激活的 tab 切回来还在 → 展开窗格、激活它', () => {
  const has = (t) => t === '__aibr__' || t === 't1';
  assert.deepEqual(plan({ open: true, active: '__aibr__' }, has, isP, null, ''),
                   { show: true, activate: '__aibr__', pending: '' });
  // 真实代理 tab 这一刻已经在了（自愈链手快）：同样直接认
  assert.deepEqual(plan({ open: true, active: 't1' }, has, isP, null, ''),
                   { show: true, activate: 't1', pending: '' });
});

test('恢复方案：切走时关着的 → 什么都不做（用户手动关的，切回来不许弹）', () => {
  const has = () => true;
  assert.deepEqual(plan({ open: false, active: '__aibr__' }, has, isP, '__aibr__', '__aibr__'),
                   { show: false, activate: '', pending: '' });
  // 这个会话从没记过侧边（第一次进）：不弹
  assert.deepEqual(plan(null, has, isP, null, ''), { show: false, activate: '', pending: '' });
});

test('恢复方案：激活的伪 tab 重建不出来（非壳形态 / 分屏 DOM 不在）→ 窗格照开，显示在场的那个', () => {
  const has = (t) => t === '__docu1__';
  // 文档标签的恢复可能已经激活了一个：不动它
  assert.deepEqual(plan({ open: true, active: '__aibr__' }, has, isP, '__docu1__', '__docu1__'),
                   { show: true, activate: '__docu1__', pending: '' });
  // 当前没有激活的：用 order 里第一个在场的
  assert.deepEqual(plan({ open: true, active: '__aibr__' }, has, isP, null, '__docu1__'),
                   { show: true, activate: '__docu1__', pending: '' });
  // 一个在场的都没有：不展开空窗格
  assert.deepEqual(plan({ open: true, active: '__aibr__' }, () => false, isP, null, ''),
                   { show: false, activate: '', pending: '' });
});

test('恢复方案：切走时看的是真实代理 tab、这一刻自愈链还没建出来 → 记下待认领，稍后认领一次', () => {
  const has = (t) => t === '__aibr__';
  // 还有别的 tab 在场：窗格先开着（显示它），真实 tab 建出来后由自愈链认领
  assert.deepEqual(plan({ open: true, active: 't1' }, has, isP, null, '__aibr__'),
                   { show: true, activate: '__aibr__', pending: 't1' });
  // 一个在场的都没有：不展开空窗格，但待认领照记——建出来那一刻连窗格一起展开
  assert.deepEqual(plan({ open: true, active: 't1' }, () => false, isP, null, ''),
                   { show: false, activate: '', pending: 't1' });
});

// ---------------------------------------------------------------- 接线：清场前记下
/** 配一份假的分屏状态，把真实的 _subReset 函数体放进去跑。 */
function runReset(src, paneOpen) {
  const calls = [];
  const c = {
    _HG: { sid: 'A', subOpen: paneOpen },
    _sub: { tabs: { __aibr__: {}, t1: {} }, order: ['__aibr__', 't1'], active: '__aibr__', manual: true },
    nodes: { subPane: { style: { display: 'flex' } }, subBody: { innerHTML: '' } },
    DocView: { beforeReset: (s) => calls.push(['beforeReset', s]) },
    V4Main: { subCloseAll: () => calls.push(['v4close']) },
    _subUserOpenMark: (s, v) => calls.push(['mark', s, v]),
    _subIsPseudo: isP,
    _subTabsPaint: () => calls.push(['tabsPaint']),
  };
  Object.assign(c, M);
    vm.runInNewContext('let _subRestorePending = "t9"; let _subActiveBySid = { B: "t8" }; let _subMemoBySid = { B: { open: false } };\n' +
                     cutFn(src, 'function _subReset() {') +
                     '\nthis.snapshot = () => ({ tabs: _sub.tabs, order: _sub.order, active: _sub.active, manual: _sub.manual, ' +
                     'pane: nodes.subPane.style.display, bodyHtml: nodes.subBody.innerHTML, ' +
                     'activeBySid: _subActiveBySid, memoBySid: _subMemoBySid, pending: _subRestorePending });\n' +
                     'this.go = () => { _subReset(); return this.snapshot(); };', c);
  return { calls, out: plain(c.go()) };
}

test('清场前把这个会话的侧边记下来；清场后「切回来恢复不恢复」以那一刻窗格开没开为准', () => {
  const a = runReset(SUB, true);
  // 窗格开着切走：记成开着；伪 tab 也会被记成「上次激活的那个」
  assert.deepEqual(a.out.memoBySid.A, { open: true, active: '__aibr__', manual: true, pseudo: ['__aibr__'] });
  assert.equal(a.out.activeBySid.A, '__aibr__');
  assert.equal(a.out.activeBySid.B, 't8', '别的会话的记录不许动');
  assert.deepEqual(a.calls.find((x) => x[0] === 'mark'), ['mark', 'A', true]);
  assert.equal(a.out.pending, '', '上一次切回留下的待认领随清场作废');
  // 清场本身照旧
  assert.deepEqual(a.out.tabs, {});
  assert.deepEqual(a.out.order, []);
  assert.equal(a.out.active, null);
  assert.equal(a.out.manual, false);
  assert.equal(a.out.pane, 'none');
  assert.equal(a.out.bodyHtml, '');
  assert.ok(a.calls.some((x) => x[0] === 'beforeReset'));
  // 清场要停的只有子窗格的订阅连接（tab 上没有秒表——窗格里的内容由会话流画，随订阅一起停；目录的秒表随组件卸载）
  assert.ok(a.calls.some((x) => x[0] === 'v4close'));
  // 清场把 tab 条清掉（不是去挖 React 管的节点：仓库里的快照换成空数组）
  assert.ok(a.calls.some((x) => x[0] === 'tabsPaint'));

  // 窗格关着切走（用户亲手收的）：记成关着 → 切回来不弹（a638 仍然成立）
  const b = runReset(SUB, false);
  assert.equal(b.out.memoBySid.A.open, false);
  assert.deepEqual(b.calls.find((x) => x[0] === 'mark'), ['mark', 'A', false]);

  // 对照（变异）①：清场后不再按窗格实际开合写 → 这一条记录留在旧值上（比如用户上次
  // 关掉时记的 false），AI 自动展开过的侧边切回来照样不恢复
  const noMark = SUB.replace('    if (_sid) _subUserOpenMark(_sid, _memo.open);\n', '');
  assert.notEqual(noMark, SUB);
  assert.equal(runReset(noMark, true).calls.some((x) => x[0] === 'mark'), false);
  // 对照（变异）②：快照不看窗格（恒当关着）
  const blind = SUB.replace('                                      _HG.subOpen,\n',
                            '                                      false,\n');
  assert.notEqual(blind, SUB);
  assert.equal(runReset(blind, true).out.memoBySid.A.open, false);
});

// ---------------------------------------------------------------- 接线：切回后恢复
/** 配一份假的分屏状态，把真实的 _subRestoreForSession 函数体放进去跑。 */
function runRestore(src, memo, opt = {}) {
  const calls = [];
  const c = {
    _HG: { sid: 'A' },
    nodes: { subPane: opt.noPane ? null : {} },
    _sub: { tabs: Object.assign({}, opt.tabs), order: (opt.order || []).slice(), active: opt.active || null, manual: false },
    _subMemoBySid: { A: memo },
    _subPseudoRebuild: {
      __aibr__: () => { if (opt.rebuildAibr === false) return false; c._sub.tabs.__aibr__ = { sc: {} }; c._sub.order.push('__aibr__'); return true; },
      __team__: () => { calls.push(['rebuild', '__team__']); if (opt.rebuildTeam === false) throw new Error('boom'); c._sub.tabs.__team__ = { sc: {} }; c._sub.order.push('__team__'); return true; },
    },
    _subShow: (t, u) => calls.push(['show', t, u]),
    _subActivate: (t) => calls.push(['activate', t]),
    console: { warn: (m) => calls.push(['warn', String(m).slice(0, 12)]) },
    _subIsPseudo: isP,
  };
  Object.assign(c, M);
  vm.runInNewContext('let _subRestorePending = "";\n' + cutFn(src, 'function _subRestoreForSession(sid) {') +
                     '\nthis.go = () => { _subRestoreForSession("A"); return { pending: _subRestorePending, ' +
                     'manual: _sub.manual, order: _sub.order, tabs: Object.keys(_sub.tabs) }; };', c);
  return { calls, out: plain(c.go()) };
}

test('切回会话：切走时 AI 浏览器开着 → 重建它的面板、展开窗格、激活它；回合终结不自动收', () => {
  const r = runRestore(SUB, { open: true, active: '__aibr__', manual: true, pseudo: ['__aibr__', '__team__'] });
  assert.deepEqual(r.calls.filter((x) => x[0] !== 'rebuild'),
                   [['show', '__aibr__', true], ['activate', '__aibr__']]);
  assert.equal(r.out.manual, true);
  assert.equal(r.out.pending, '');
  assert.deepEqual(r.out.order, ['__aibr__', '__team__'], '切走时在场的伪 tab 全部重建（不激活的先藏着）');
});

test('切回会话：切走时关着 → 不重建、不展开', () => {
  const closed = { open: false, active: '', manual: false, pseudo: ['__aibr__'] };
  const r = runRestore(SUB, closed);
  assert.deepEqual(r.calls, []);
  assert.deepEqual(r.out.tabs, [], '关着的侧边不许凭空重建出标签');
  assert.equal(r.out.manual, false);
  const none = runRestore(SUB, undefined);
  assert.deepEqual(none.calls, []);
  assert.deepEqual(none.out.tabs, []);
  // 对照（变异）：不先看「切走时开着吗」就往下走 → 关着的会话凭空多出一个 AI 浏览器标签
  const whole = cutFn(SUB, 'function _subRestoreForSession(sid) {');
  const skip = whole.replace('    if (!_subMemoWants(memo)) return;', '');
  assert.notEqual(skip, whole);
  assert.deepEqual(runRestore(skip, closed).out.tabs, ['__aibr__']);
});

test('切回会话：切走时看着真实代理 tab（还没建出来）→ 重建伪 tab、窗格先开着，并记下待认领', () => {
  const r = runRestore(SUB, { open: true, active: 't1', manual: false, pseudo: ['__aibr__'] });
  assert.deepEqual(r.calls, [['show', '__aibr__', true], ['activate', '__aibr__']]);
  assert.equal(r.out.pending, 't1');
  assert.equal(r.out.manual, false, '自动派发的照旧：回合终结时自动收');
  // 一个在场的都没有：不展开空窗格，待认领照记
  const e = runRestore(SUB, { open: true, active: 't1', manual: false, pseudo: [] });
  assert.deepEqual(e.calls, []);
  assert.equal(e.out.pending, 't1');
});

test('切回会话：某个伪 tab 重建失败不连累别的；文档标签已由文档那边重建的不重复建', () => {
  // __aibr__ 建不出来（非壳形态）；__team__ 建的时候抛了（分屏 DOM 不在）；文档标签的壳已在场
  const r = runRestore(SUB, { open: true, active: '__aibr__', manual: true, pseudo: ['__aibr__', '__team__', '__docu1__'] },
                       { rebuildAibr: false, rebuildTeam: false, tabs: { __docu1__: { sc: {} } }, order: ['__docu1__'], active: '__docu1__' });
  assert.deepEqual(r.calls.filter((x) => x[0] !== 'rebuild' && x[0] !== 'warn'),
                   [['show', '__docu1__', true], ['activate', '__docu1__']]);
  assert.ok(r.calls.some((x) => x[0] === 'warn'), '重建失败要留一条告警，不许静默');
  // 分屏 DOM 都不在（会话页没建起来）：什么都不做
  const n = runRestore(SUB, { open: true, active: '__aibr__', manual: true, pseudo: ['__aibr__'] }, { noPane: true });
  assert.deepEqual(n.calls, []);
});

test('恢复入口的接线：每处都在，改掉任何一处上面跑的就不是真实代码的行为了', () => {
  const fn = cutFn(SUB, 'function _subRestoreForSession(sid) {');
  // 切回会话那一刻（switchTo 末尾）调它，排在文档标签的恢复之后
  const sessCall = /DocView\.restoreForSession\(sid\);\n    \} catch \(_\) \{\}\n[\s\S]*?\n    try \{ _subRestoreForSession\(sid\); \} catch \(_\) \{\}\n/;
  assert.match(SESS, sessCall);
  assert.match(SESS, /import \{ _subActiveBySidForget, _subReset, _subRestoreForSession \} from '\.\/subpane\.js';/);
  const noCall = SESS.replace('    try { _subRestoreForSession(sid); } catch (_) {}\n', '');
  assert.notEqual(noCall, SESS);
  assert.doesNotMatch(noCall, sessCall);
  // 恢复出来的「回合终结收不收」照切走时那样
  assert.match(fn, /_sub\.manual = memo\.manual;/);
  const keepManual = SUB.replace('    _sub.manual = memo.manual;\n', '    _sub.manual = true;\n');
  assert.notEqual(keepManual, SUB);
  assert.equal(runRestore(keepManual, { open: true, active: 't1', manual: false, pseudo: ['__aibr__'] }).out.manual, true);
  // 待认领必须真的记下（稍后由自愈链认领）
  const noPending = fn.replace('    _subRestorePending = plan.pending;\n', '');
  assert.notEqual(noPending, fn);
  assert.equal(runRestore(noPending, { open: true, active: 't1', manual: false, pseudo: ['__aibr__'] }).out.pending, '');
  // 不重建伪 tab：AI 浏览器切回来照样没有。只删那个循环（循环体的右花括号缩进四格，
  // 函数结尾的两格——按缩进找，别把函数后半截一起删了）
  const killLoop = (src) => {
    const a = src.indexOf('  for (const t of memo.pseudo) {');
    assert.ok(a >= 0, '源码里找不到重建伪 tab 的循环');
    const b = src.indexOf('\n    }\n', a);
    assert.ok(b > a, '重建伪 tab 的循环的结尾找不到');
    return src.slice(0, a) + src.slice(b + '\n    }\n'.length);
  };
  const noRebuild = killLoop(fn);
  assert.notEqual(noRebuild, fn);
  assert.deepEqual(runRestore(noRebuild, { open: true, active: '__aibr__', manual: true, pseudo: ['__aibr__'] }).calls, []);
});

test('自愈链的认领点：待认领的真实代理 tab 建出来后认领一次，位置在「清历史残留」之后', () => {
  const body = cutFn(SUB, 'function _subRestoreActive() {');
  const claim = /    if \(_subRestorePending && _sub\.tabs\[_subRestorePending\]\) \{\n      const _p = _subRestorePending;\n      _subRestorePending = '';\n      _subShow\(_p, true\);\n      _subActivate\(_p\);\n      return;\n    \}\n/;
  assert.match(body, claim);
  const at = body.search(claim);
  const sweep = body.indexOf('for (const t of _dead) _subDrop(t);');
  const normal = body.indexOf("if (!_sub.active || !_sub.tabs[_sub.active]) {");
  assert.ok(sweep >= 0 && sweep < at && at < normal, '认领要在清历史残留之后、常规认领之前');
  const noClaim = body.replace(claim, '');
  assert.notEqual(noClaim, body);
  assert.doesNotMatch(noClaim, /_subRestorePending/);
  // 删除会话时三份记录一起回收（a612：只写不删会随会话数单调增长）
  const forget = cutFn(SUB, 'function _subActiveBySidForget(sid) {');
  assert.match(forget, /delete \(_subMemoBySid \|\| \{\}\)\[sid\]/);
});

test('伪 tab 的重建入口：「打开文件」这一类内置的在分屏里登记；任务管理与 AI 浏览器的内容在各自的模块，由它们自己登记', () => {
  assert.match(SUB, /_subPseudoOnRebuild\(_SUB_DOCOPEN, _subRebuildBuiltin\(_SUB_DOCOPEN, \(\) => \{\n    if \(_subDocOpenEnsure\) _subDocOpenEnsure\(\);\n  \}\)\);/);
  // 分屏里只剩函数定义与这一处登记：动态页、目录页退役；任务管理的内容在 taskpanel.js（它静态依赖本模块，这里不能反向 import）
  assert.equal((SUB.match(/_subPseudoOnRebuild\(/g) || []).length, 2, 'subpane.js 里：函数定义一处、内置登记一处');
  for (const gone of ['_SUB_DYN', '_SUB_DIR', '_subDynEnsure', '_subDirEnsure']) assert.equal(SUB.includes(gone), false, '分屏里还留着 ' + gone);
  const TASK = read('web/js/harness/taskpanel.js');
  assert.match(TASK, /_subPseudoOnRebuild\(_SUB_TEAM, _restore\);/, '任务管理：面板挂上时登记自己的重建');
  assert.match(TASK, /import \{ _SUB_TEAM, _sub, _subActivate, _subAgentOpen, _subPseudoOnRebuild, _subShow, _subTabsPaint \} from '\.\/subpane\.js';/);
  // 对照：任务管理那一头没登记——切回会话时侧边恢复不出来
  assert.doesNotMatch(TASK.replace('_subPseudoOnRebuild(_SUB_TEAM, _restore);', ''), /_subPseudoOnRebuild\(_SUB_TEAM/);
  assert.match(SUB, /_subPseudoOnRebuild\(_SUB_DOCOPEN, _subRebuildBuiltin\(_SUB_DOCOPEN, \(\) => \{\n    if \(_subDocOpenEnsure\) _subDocOpenEnsure\(\);\n  \}\)\);/);
  // 文档标签不在这里登记：它们的壳与装载归 DocView.restoreForSession
  const reg = cutFn(SUB, 'function _subPseudoOnRebuild(tid, fn) {');
  assert.match(reg, /if \(!tid \|\| typeof fn !== 'function'\) return;/);
  assert.match(AIBR, /_subPseudoOnRebuild\(AIBR_TID, restore\);/);
  assert.match(AIBR, /import \{ _sub, _subActivate, _subShow, _subTabsPaint, _subPseudoOnRebuild \} from '\.\/subpane\.js';/);
  const noReg = AIBR.replace('_subPseudoOnRebuild(AIBR_TID, restore);', '');
  assert.notEqual(noReg, AIBR);
  assert.doesNotMatch(noReg, /_subPseudoOnRebuild\(AIBR_TID/);
});

// ---------------------------------------------------------------- AI 浏览器的重建入口
/** ai-browser.js 顶格书写：从函数头到第一个「换行 + 顶格右花括号」。 */
function cutTop(src, head) {
  const a = src.indexOf(head);
  assert.ok(a >= 0, 'ai-browser.js 里找不到 ' + head);
  const b = src.indexOf('\n}\n', a);
  assert.ok(b > a, 'ai-browser.js 里 ' + head + ' 的结尾找不到');
  return src.slice(a, b + '\n}\n'.length);
}

/** 配假的壳 / 舞台 / 面板，把真实的 restore 函数体放进去跑。 */
function runBrowserRestore(src, opt = {}) {
  const calls = [];
  const c = {
    AIBR_TID: '__aibr__',
    shell: { available: !opt.noShell, has: (k) => k === 'aiBrowserAttach' },
    _S: { stage: opt.reaped ? null : {} },
    _ensurePane: () => { if (opt.paneThrows) throw new Error('分屏 DOM 没了'); return !opt.paneMissing; },
    _attach: (f) => calls.push(['attach', f]),
    _queueSync: () => calls.push(['queueSync']),
    _status: (t, b) => calls.push(['status', t, b]),
    _subShow: (t, u) => calls.push(['show', t, u]),
    _subActivate: (t) => calls.push(['activate', t]),
    console: { warn: (m) => calls.push(['warn', String(m).slice(0, 8)]) },
  };
  vm.runInNewContext(cutTop(src, 'function restore() {') + '\nthis.go = restore;', c);
  return { calls, ok: c.go() };
}

test('AI 浏览器的重建入口：只重建标签、报「在不在」，不替分屏决定展开不展开、激活谁', () => {
  // 舞台还在（切走不到十分钟）：重新登记一次、立刻对齐，网页里的状态原样
  const live = runBrowserRestore(AIBR);
  assert.equal(live.ok, true);
  assert.deepEqual(live.calls, [['attach', true], ['queueSync']]);
  // 舞台已被空闲回收：面板照样重建，状态条说明等 AI 下一步操作再开
  const reaped = runBrowserRestore(AIBR, { reaped: true });
  assert.equal(reaped.ok, true);
  assert.equal(reaped.calls.length, 1);
  assert.equal(reaped.calls[0][0], 'status');
  assert.match(reaped.calls[0][1], /已被回收/);
  // 建不出来就如实报 false：非壳形态（没有桌面壳的能力）、会话页不在、建的时候出错
  const noShell = runBrowserRestore(AIBR, { noShell: true });
  assert.equal(noShell.ok, false);
  assert.deepEqual(noShell.calls, []);
  assert.deepEqual(runBrowserRestore(AIBR, { paneMissing: true }), { calls: [], ok: false });
  const boom = runBrowserRestore(AIBR, { paneThrows: true });
  assert.equal(boom.ok, false);
  assert.deepEqual(boom.calls.map((x) => x[0]), ['warn']);
  for (const r of [live, reaped]) {
    assert.ok(!r.calls.some((x) => x[0] === 'show' || x[0] === 'activate'), '展开与激活归分屏的恢复入口统一决定');
  }

  // 对照（变异）①：舞台回收后不留说明——用户看到一个空面板不知道为什么
  const mute = AIBR.replace("  else _status('网页视图已被回收，AI 下次操作时重新打开', false);\n", '');
  assert.notEqual(mute, AIBR);
  assert.deepEqual(runBrowserRestore(mute, { reaped: true }).calls, []);
  // 对照（变异）②：重建入口自己把窗格展开、把标签激活（绕过分屏的统一决定）
  const tail = '  return true;\n}\n_subPseudoOnRebuild(AIBR_TID, restore);';
  assert.ok(AIBR.includes(tail));
  const bossy = AIBR.replace(tail, "  _subShow(AIBR_TID, true); _subActivate(AIBR_TID);\n" + tail);
  assert.notEqual(bossy, AIBR);
  assert.ok(runBrowserRestore(bossy).calls.some((x) => x[0] === 'show'));
  // 对照（变异）③：非壳形态也硬报「在」
  const liar = AIBR.replace("  if (!(shell.available && shell.has('aiBrowserAttach'))) return false;",
                            "  if (!(shell.available && shell.has('aiBrowserAttach'))) return true;");
  assert.notEqual(liar, AIBR);
  assert.equal(runBrowserRestore(liar, { noShell: true }).ok, true);
});
