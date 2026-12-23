// 顶栏 Claude 入口固定开 harness：内嵌终端那种打开方式已退役（2026-12-01 用户令）
//
// 做法同 doc-dispatch.test.mjs：从**真实的** shell.js 里切出 claudeButtonAction，
// 放进 vm 上下文真的执行，把它依赖的两个入口换成记录桩。只依赖 Node 内置模块，
// 不落盘。后端那一半与静态守卫在 tests/test_claude_entry_mode.py。
//
// 钉住的行为：
//   · 点顶栏 Claude → 开 harness 对话（buildClaudeHarnessTab），不碰 connectClaude
//   · 就算 /api/theme 还说「用内嵌终端」（老配置、缓存没刷新的页面），也不分派
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

/** 切出 claudeButtonAction 并点一下，返回它调过什么。themeResponse 是 /api/theme 的应答桩。 */
function clickClaudeButton(themeResponse) {
  const src = read('web/js/harness/shell.js');
  const a = src.indexOf('function claudeButtonAction() {');
  assert.ok(a >= 0, 'shell.js 里找不到 claudeButtonAction');
  const body = src.slice(a, src.indexOf('\n}\n', a) + 3);
  const calls = [];
  const ctx = {
    buildClaudeHarnessTab: (o) => { calls.push(['harness', o]); return Promise.resolve(); },
    connectClaude: (o) => { calls.push(['cli', o === undefined ? null : o]); },
    fetch: async (url) => { calls.push(['fetch', url]); return { json: async () => themeResponse }; },
  };
  vm.createContext(ctx);
  vm.runInContext(body, ctx);
  vm.runInContext('claudeButtonAction()', ctx);
  return calls;
}

// vm 上下文里创建的对象原型来自另一个上下文，assert.deepEqual（严格版）会因此
// 失败——按内容比
const JSON_OUT = JSON.stringify;

test('点顶栏 Claude：开 harness 对话，不开内嵌终端', () => {
  assert.equal(JSON_OUT(clickClaudeButton({ ok: true, claude_ui_mode: 'harness' })),
    JSON_OUT([['harness', {}]]));
});

test('就算配置里还留着「内嵌终端」，顶栏按钮也不分派过去', () => {
  // 用过旧版的用户 config 里有 claude_ui_mode=cli；缓存没刷新的页面也可能读到它
  assert.equal(JSON_OUT(clickClaudeButton({ ok: true, claude_ui_mode: 'cli' })),
    JSON_OUT([['harness', {}]]));
});

// ---- 启动默认自动打开 AI 会话（用户令）；回归页不自动开 ----
//
// 从真实的 init.js 里切出那一段装进 vm：回归页（window.__FC_REGRESSION 为真）不能调
// claudeButtonAction，正常页要调一次；变异对照把条件去掉/写反都必须被这条钉住。

function autoOpenOnStart(regression, patch) {
  const src = read('web/js/init.js');
  const note = src.indexOf('// 工具打开默认直接进 AI 会话界面');
  const a = src.indexOf('if (!window.__FC_REGRESSION) {', note);
  assert.ok(note >= 0 && a > note, 'init.js 里找不到启动自动打开 AI 会话的那一段');
  const end = src.indexOf('\n}\n', a) + 3;
  let body = src.slice(a, end);
  if (patch) body = body.replace(patch[0], patch[1]);
  const calls = [];
  const ctx = { window: { __FC_REGRESSION: regression }, claudeButtonAction: () => { calls.push(1); } };
  vm.createContext(ctx);
  vm.runInContext(body, ctx);
  return calls.length;
}

test('启动默认自动打开 AI 会话；回归页不自动开', () => {
  assert.equal(autoOpenOnStart(false), 1, '正常页启动自动开一次');
  assert.equal(autoOpenOnStart(true), 0, '回归页不自动开（回归脚本自己点入口/建 tab）');
  // 对照（变异）：把条件写反 / 删掉守卫，回归页也会被自动打开——断言必须能区分出来
  assert.equal(autoOpenOnStart(true, ['if (!window.__FC_REGRESSION) {', 'if (window.__FC_REGRESSION) {']), 1);
  assert.equal(autoOpenOnStart(true, ['if (!window.__FC_REGRESSION) {', 'if (true) {']), 1);
});

// ---- 「最近」里的遗留 claude 条目（2026-12-01 第二轮用户令：去掉）----
//
// 用户 config 的 recent 存量里可能还留着旧的 claude 条目（更早就没有产生点了）。
// 读到就丢，点到一个漏网的也不该有任何动作。

const SIDEBAR = read('web/js/term/sidebar.jsx');

function cutFrom(src, sig) {
  const a = src.indexOf(sig);
  assert.ok(a >= 0, '找不到 ' + sig);
  return src.slice(a, src.indexOf('\n}\n', a) + 3);
}

test('「最近」：读到的列表把旧的 claude 条目丢掉，别的类型原样保留', () => {
  const ctx = vm.createContext({});
  vm.runInContext(cutFrom(SIDEBAR, 'function _recentDropClaude(list)'), ctx);
  ctx.__list = [{ type: 'claude', label: '旧会话' }, { type: 'ssh', label: 'me@h' },
                { type: 'file', label: 'a.c' }, null];
  const out = vm.runInContext('_recentDropClaude(__list)', ctx);
  assert.equal(JSON.stringify(out.map(x => x.type)), JSON.stringify(['ssh', 'file']));
  assert.equal(vm.runInContext('JSON.stringify(_recentDropClaude(undefined))', ctx), '[]');
});

test('「最近」：点到一个漏网的 claude 条目什么都不会发生', () => {
  const calls = [];
  const stubs = ['connectPort', 'connectSSH', 'connectTelnet', 'connectShell', 'connectClaude',
    'buildDiffViewerTab', 'openOfficeFile', 'buildHexViewerTab', 'openDroppedFile',
    'buildLogViewerTab', 'buildLogViewer', 'openEditorFile'];
  const ctx = {};
  stubs.forEach((n) => { ctx[n] = (...a) => { calls.push([n, ...a]); }; });
  vm.createContext(ctx);
  vm.runInContext(cutFrom(SIDEBAR, 'function openRecentItem(it)'), ctx);
  ctx.__it = { type: 'claude', label: '旧会话', data: { cwd: 'D:/x', resume: 'abc12345' } };
  vm.runInContext('openRecentItem(__it)', ctx);
  assert.equal(JSON.stringify(calls), '[]');
  // 对照：别的类型照常分发，证明上面的桩接得到调用
  ctx.__it = { type: 'shell', label: 'cmd', data: { shell: 'cmd', cwd: 'D:/x' } };
  vm.runInContext('openRecentItem(__it)', ctx);
  assert.equal(JSON.stringify(calls.map(c => c[0])), JSON.stringify(['connectShell']));
});
