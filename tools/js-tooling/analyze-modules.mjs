// 前端模块图分析器（全盘模块化阶段 3.4）：对 web/js 的 ES module 图做一次 AST 级体检，
// 输出 JSON 给守卫消费（tests/test_module_exports.py、tests/regression 的 L0、
// tools/js_dep_graph.py、tools/check_graph.py）。人读入口：
//   node tools/js-tooling/run.mjs analyze           摘要 + 结论
//   node tools/js-tooling/run.mjs analyze --json    机器可读
//
// 只读，不写任何文件。依赖 espree / eslint-scope / globals（tools/js-tooling 的依赖）。
//
// 查什么（每一项都对应一次真事故或一条硬规矩）：
//   parse / indexEntry / orphan / dangling / missingExport / undefinedExport / duplicateExport
//     —— 模块图自身的完整性：index.html 只引一个入口；磁盘上的模块都从入口可达；
//        每个 import 的名字在目标文件真的导出了
//   topLevelAwait    —— 顶层 await 曾让整张图互相等待、入口永不求值且无异常
//                      （docview/index.js 懒加载 harness-pane 的那次）
//   windowWrites     —— 模块导出不再上 window；仍在 window 上的只有页面级全局、
//                      MonacoEnvironment、openSettingsPanel（壳托盘入口）、regress.js。
//                      写入的全部形态都认：直接赋值 / 自增、globalThis / 别名
//                      （const root = window）、Object.assign / defineProperties、
//                      Reflect.set、变量键 window[k] = v
//   windowExportRef  —— 读 window.<模块导出名>：导出不上 window，读到的是 undefined
//                      （classic 时代的写法回潮）
//   fcShellRefs      —— 壳桥的唯一入口是 core/shell.js，业务代码不再裸摸 window.fcShell
//   dynRefs          —— classic 时代的动态取用（_g('x') / window['x']）不回潮：模块
//                      导出不上 window，这两种取法取不到东西
//   importWrites     —— import 绑定只读，对它赋值运行期抛 TypeError（no-import-assign 同义）；
//                      全部作用域都查（函数体内 / 解构 / 复合赋值 / for…of 也算）
//   freeRefs / implicitWrites —— 白名单外的自由引用 / 对未声明名字的写入
//   coreLeaks        —— core/ 不得依赖业务域（与后端 src/core 同一条硬约束）
//   externalShadow   —— 外部全局名单（eslint.config.mjs 的 EXTERNAL）里混进了工程
//                      自己的导出名：那会把「漏写 import」从 no-undef 眼皮下放过去
//   tabKindExt        —— tab 类型扩展点的配对：extendTabKind('x', …) 的 x 必须有
//                      registerTabKind('x', …)（循环变量登记的清单会展开）。宿主
//                      没登记时扩展永远滞留、tabKindApi 取到 null、打开那类文件
//                      时抛 TypeError——而且没有任何测试会报
//   domainEdges / domainCycles —— 域级依赖矩阵与域间环（基线只许缩小）
//   topLevelDecls  —— 各模块的顶层声明名（含没导出的），不是检查项：给
//                     gen-regress.mjs 判断「回归脚本裸名取用了没导出的函数」
//
// 两个环境变量只给守卫的变异自检用（tests/test_module_exports.py 把 web/ 拷进工程内
// 沙箱、改坏一处，确认这里会报）：FC_FE_ROOT 指向另一个工程根（其下有 web/）；
// FC_FE_EXTRA_GLOBALS 往外部名单里追加逗号分隔的名字。正常运行都不设。
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createRequire } from 'module';
import globals from 'globals';
import eslintConfig, { EXTERNAL as EXTERNAL_LIST } from './eslint.config.mjs';
import { isBare } from '../web-build/bare-names.mjs';

const require = createRequire(import.meta.url);
const espree = require('espree');
const eslintScope = require('eslint-scope');
const ROOT = process.env.FC_FE_ROOT
  ? path.resolve(process.env.FC_FE_ROOT)
  : path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const WEB = path.join(ROOT, 'web');

// ---- 外部全局名单：与 ESLint 配置同一份（具名导出 EXTERNAL，不另抄一遍）。
// 只取 web/js 模块块的那份——CLASSIC 块另有 module / exports（v4proto 的 Node 侧），
// 对 ES module 来说裸引用它们就该报；测试/工具块的 node 全局同理 ----
const BUILTIN = new Set([...Object.keys(globals.browser), ...Object.keys(globals.es2021)]);
const EXTERNAL = new Set(Object.keys(EXTERNAL_LIST));
for (const n of (process.env.FC_FE_EXTRA_GLOBALS || '').split(',')) if (n.trim()) EXTERNAL.add(n.trim());
// （module / exports 保留：v4proto.js 是双环境模块，浏览器侧靠 typeof 探测、Node 侧真用）

// 页面级全局：index.html 内联脚本**顶层**声明的名字与它挂到 window 上的属性。
// 模块**读**它们合法（_HG_VER、__HG_WORKER__ …）；**写**不在这里放行——写只认下面
// WINDOW_WRITE_OK 点名的几处。用正则会把内联脚本里全部
// var / let / const / function 都收进来，连 IIFE 的局部变量（now、el、wkOk）都成了
// 可写白名单；所以用 AST 只取顶层声明。经典内联脚本顶层的 let / const 是全局词法
// 绑定（不是 window 属性，但跨脚本可读），照样算页面级全局
const P = {};      // problems
const prob = (kind, ...args) => (P[kind] = P[kind] || []).push(args);
const html = fs.readFileSync(path.join(WEB, 'index.html'), 'utf8');
const PAGE = new Set();
for (const m of html.matchAll(/<script(?![^>]*\bsrc=)([^>]*)>([\s\S]*?)<\/script>/g)) {
  // 只看经典内联脚本：importmap / JSON 数据块不是 JS，内联 module 的顶层声明也不是全局
  const type = ((/\btype\s*=\s*["']?([^"'\s>]+)/.exec(m[1]) || [])[1] || '').toLowerCase();
  if (type === 'module' || (type && !/^(?:text|application)\/(?:java|ecma)script$/.test(type))) continue;
  const code = m[2];
  for (const d of code.matchAll(/\bwindow\.([A-Za-z_$][\w$]*)\s*=[^=]/g)) PAGE.add(d[1]);
  if (!code.trim()) continue;
  try {
    const ast = espree.parse(code, { ecmaVersion: 2024, sourceType: 'script', loc: true });
    for (const s of ast.body) {
      if ((s.type === 'FunctionDeclaration' || s.type === 'ClassDeclaration') && s.id) PAGE.add(s.id.name);
      else if (s.type === 'VariableDeclaration') for (const x of s.declarations) {
        if (x.id.type === 'Identifier') PAGE.add(x.id.name);
        else prob('parse', 'index.html', '内联脚本顶层有解构声明，页面级全局取不到名字');
      }
    }
  } catch (e) { prob('parse', 'index.html', '内联脚本：' + e.message); }
}
// 允许写 window 的少数几处。键 = 相对 web/js 的路径；
// define = 允许经 Object.defineProperty / defineProperties 挂任意名字；
// assign = 允许直接赋值 / 自增 / Object.assign / Reflect.set 的名字
const WINDOW_WRITE_OK = {
  // 回归入口：经 defineProperty 把回归取用的导出名挂回 window；就绪标志直接赋值
  'regress.js': { define: true, assign: ['__FC_REGRESS_READY__'] },
  // 壳托盘菜单经 executeJavaScript('window.openSettingsPanel && …') 调的入口
  'sys/settings.js': { assign: ['openSettingsPanel'] },
  // 启动标志：index.html 的自检自愈脚本据此判断是否整页重载
  'main.js': { assign: ['__FC_BOOTED__'] },
  // Monaco 库按这个名字找全局钩子（loader.js 的动态 import 垫片）
  'editor/editor.js': { assign: ['MonacoEnvironment'] },
  'editor/monaco-bridge.js': { assign: ['MonacoEnvironment'] },
  // harness 跑起来后更新版本号（index.html 内联脚本先置占位值，页面级全局）
  'harness/main.js': { assign: ['_HG_VER'] },
  // 浏览器 / Node 双环境模块，不转 import / export：接口就是 window.V4P
  // （const root = typeof window !== 'undefined' ? window : globalThis）
  'harness/v4proto.js': { assign: ['V4P'] },
};
// 全局对象的别名：window / globalThis / self，以及模块里 `const root = window`
// （或 `… ? window : globalThis`）这样一层的直接别名。按作用域解析——局部变量 / 形参
// 叫 self、root 的（markdown-it 的 renderer 回调、v4store 的 var self = this）不算
const GLOBAL_NAMES = new Set(['window', 'globalThis', 'self']);
const SHELL_FILE = 'core/shell.js';
const inJs = (f) => f.slice(3);                    // 'js/core/shell.js' -> 'core/shell.js'（白名单键的口径）
const FC_SHELL_WRITE_OK = new Set([SHELL_FILE]);
const DELAY_CB = new Set(['setTimeout', 'setInterval', 'setImmediate', 'requestAnimationFrame', 'requestIdleCallback',
  'queueMicrotask', 'addEventListener', 'removeEventListener', 'then', 'catch', 'finally', 'observe', 'once', 'debounce', 'throttle']);

const rel = (p) => path.relative(WEB, p).split(path.sep).join('/');
function walk(d, out = []) {
  for (const e of fs.readdirSync(d, { withFileTypes: true })) {
    const p = path.join(d, e.name);
    if (e.isDirectory()) walk(p, out); else if (e.name.endsWith('.js')) out.push(p);
  }
  return out.sort();
}

// ---- index.html：module 标签恰好一个入口；web/js 下的同步 classic 标签 ----
const entry = [], classicTags = [];
for (const t of html.matchAll(/<script\b[^>]*\bsrc="(web\/js\/[^"?]+)[^"]*"[^>]*>/g)) {
  const r = t[1].slice(4);                        // 与模块键同一口径：相对 web/（去掉 'web/'）
  if (t[0].includes('type="module"')) entry.push(r); else classicTags.push(r);
}
if (entry.length !== 1) prob('indexEntry', `index.html 的 type="module" web/js 标签应恰好 1 个，实际 ${entry.length}：${entry.join(', ')}`);

// ---- 逐文件解析 ----
const disk = walk(path.join(WEB, 'js')).map(rel);
const mods = new Map();      // rel -> { ast, deps, imports: Map(local->{file,name}), exports: Map(name->{kind,local}), src }
const SKIP = new Set(classicTags);          // head 里的同步 classic 不按 ESM 解析
const usedNames = new Set();                // 全部模块里引用到的标识符名（查外部名单的死条目用）
for (const f of disk) {
  if (SKIP.has(f)) continue;
  const src = fs.readFileSync(path.join(WEB, f), 'utf8');
  let ast;
  try { ast = espree.parse(src, { ecmaVersion: 2024, sourceType: 'module', range: true, loc: true }); }
  catch (e) { prob('parse', f, e.message); continue; }
  mods.set(f, { src, ast, deps: [], imports: new Map(), exports: new Map(), refs: [], topLevel: new Map(), externals: [] });
}

// ---- import / export 采集 ----
const resolveSpec = (from, spec) => {
  if (!/^\.\.?\//.test(spec)) return null;                  // 裸模块名（importmap）或绝对路径：不是本工程的相对模块
  const t = path.posix.normalize(path.posix.join(path.posix.dirname(from), spec));
  return fs.existsSync(path.join(WEB, t)) ? t : null;
};
const declKind = (d) => !d ? null : d.type === 'FunctionDeclaration' ? 'function' : d.type === 'ClassDeclaration' ? 'class'
  : d.type === 'VariableDeclaration' ? (d.kind === 'var' ? 'var' : d.kind) : 'expr';
for (const [f, m] of mods) {
  const topLevel = m.topLevel;    // 顶层绑定名 -> 种类（导出的与没导出的都在）
  for (const s of m.ast.body) {
    const d = s.type === 'ExportNamedDeclaration' || s.type === 'ExportDefaultDeclaration' ? s.declaration : s;
    if (!d) continue;
    if ((d.type === 'FunctionDeclaration' || d.type === 'ClassDeclaration') && d.id) topLevel.set(d.id.name, declKind(d));
    else if (d.type === 'VariableDeclaration') for (const x of d.declarations) if (x.id.type === 'Identifier') topLevel.set(x.id.name, declKind(d));
  }
  for (const s of m.ast.body) {
    if (s.type === 'ImportDeclaration') {
      if (isBare(s.source.value)) {
        // 登记过的裸名（React 等）：页面上由 importmap 指到 vendor。是外部模块——不进模块图，导出名也不校验
        for (const sp of s.specifiers) {
          if (sp.type !== 'ImportSpecifier') { prob('importForm', f, sp.type, s.loc.start.line); continue; }
          m.imports.set(sp.local.name, { file: '@' + s.source.value, name: sp.imported.name, external: true, line: s.loc.start.line });
        }
        if (!m.externals.includes(s.source.value)) m.externals.push(s.source.value);
        continue;
      }
      const t = resolveSpec(f, s.source.value);
      if (!t) { prob('dangling', f, s.source.value); continue; }
      if (!m.deps.includes(t)) m.deps.push(t);
      for (const sp of s.specifiers) {
        if (sp.type !== 'ImportSpecifier') { prob('importForm', f, sp.type, s.loc.start.line); continue; }
        m.imports.set(sp.local.name, { file: t, name: sp.imported.name, line: sp.loc.start.line });
      }
      continue;
    }
    if (s.type === 'ExportNamedDeclaration') {
      if (s.source) {                                    // 再导出：本文件没有这些绑定，转给目标
        if (isBare(s.source.value)) {
          for (const sp of s.specifiers) m.exports.set(sp.exported.name, { kind: 'reexport', local: null, from: '@' + s.source.value, orig: sp.local.name, external: true });
          continue;
        }
        const t = resolveSpec(f, s.source.value);
        if (!t) { prob('dangling', f, s.source.value); continue; }
        if (!m.deps.includes(t)) m.deps.push(t);
        for (const sp of s.specifiers) m.exports.set(sp.exported.name, { kind: 'reexport', local: null, from: t, orig: sp.local.name });
        continue;
      }
      const d = s.declaration;
      if (d) {
        const k = declKind(d);
        if ((d.type === 'FunctionDeclaration' || d.type === 'ClassDeclaration') && d.id) m.exports.set(d.id.name, { kind: k, local: d.id.name });
        else if (d.type === 'VariableDeclaration') for (const x of d.declarations) if (x.id.type === 'Identifier') m.exports.set(x.id.name, { kind: k, local: x.id.name });
      }
      for (const sp of s.specifiers || []) {
        if (m.exports.has(sp.exported.name)) prob('duplicateExport', f, sp.exported.name);
        const kind = m.imports.has(sp.local.name) ? 'reexport' : (topLevel.get(sp.local.name) || null);
        if (!kind) prob('undefinedExport', f, sp.exported.name, sp.local.name, s.loc.start.line);
        const im = m.imports.get(sp.local.name);
        m.exports.set(sp.exported.name, im ? { kind: 'reexport', local: null, from: im.file, orig: im.name, external: !!im.external } : { kind, local: sp.local.name });
      }
      continue;
    }
    if (s.type === 'ExportDefaultDeclaration') {
      const d = s.declaration;
      const named = d && (d.type === 'FunctionDeclaration' || d.type === 'ClassDeclaration') && d.id;
      m.exports.set('default', { kind: named ? declKind(d) : 'expr', local: named ? d.id.name : null });
    }
  }
}

// ---- 可达性（静态 + 字面量动态 import）----
const reach = new Set();
(function visit(f) {
  if (reach.has(f) || !mods.has(f)) return;
  reach.add(f);
  for (const d of mods.get(f).deps) visit(d);
  // 字面量动态 import('./x.js')：harness-pane 懒加载、regress.js 受控入口
  const src = mods.get(f).src;
  for (const mm of src.matchAll(/\bimport\(\s*['"](\.\.?\/[^'"]+)['"]\s*\)/g)) {
    const t = resolveSpec(f, mm[1]);
    if (t) visit(t);
  }
})(entry[0] || '');
for (const f of [...mods.keys()].sort()) if (!reach.has(f)) prob('orphan', f);

// ---- import 名在目标导出里（跟着再导出找到最终定义）----
const finalDef = (file, name, seen = new Set()) => {
  const m = mods.get(file);
  if (!m) return { file, name, kind: 'missing' };
  const e = m.exports.get(name);
  if (!e) return { file, name, kind: 'missing' };
  if (e.kind === 'reexport') { const k = e.from + '::' + e.orig; if (seen.has(k)) return { file, name, kind: 'missing' }; seen.add(k); return finalDef(e.from, e.orig, seen); }
  return { file, name, kind: e.kind };
};
for (const [f, m] of mods) {
  for (const [local, im] of m.imports) {
    if (im.external) continue;                           // 外部模块的导出不在模块图里，无从校验
    const d = finalDef(im.file, im.name);
    if (d.kind === 'missing') prob('missingExport', f, im.name, im.file, im.line);
  }
  for (const [name, e] of m.exports) if (e.kind === 'reexport' && !e.external && finalDef(e.from, e.orig).kind === 'missing') prob('missingExport', f, e.orig + ' (再导出 ' + name + ')', e.from);
}

// ---- 求值期 / 作用域类问题 ----
const exportNames = new Set();  // 全部导出名（读 window.<导出名> 回潮的检查用）
for (const [, m] of mods) for (const n of m.exports.keys()) exportNames.add(n);
const allowedWrites = {};       // 被白名单放行的 window 写入：file → Set(名字)（js_collect_globals 用）
const tabExt = new Map();       // extendTabKind 的字面 kind → [file, line]
const tabHost = new Set();      // registerTabKind 登记过的 kind（循环清单已展开）
// 指令总线登记：onUiAction / onUiRequest / onStreamKind 的名字，与前端自己经 dispatchUi
// 发出的 action（跨语言契约守卫 tests/test_ui_action_contract.py 用）。每项 [名字, 文件, 行]
const uiBus = { action: [], request: [], kind: [], internal: [] };
for (const [f, m] of mods) {
  let sm;
  try { sm = eslintScope.analyze(m.ast, { ecmaVersion: 2024, sourceType: 'module', ignoreEval: true }); }
  catch (e) { prob('parse', f, 'scope: ' + e.message); continue; }
  const refOf = new Map();
  for (const sc of sm.scopes) for (const r of sc.references) { refOf.set(r.identifier, r); usedNames.add(r.identifier.name); }
  m.refs = refOf;                 // 后面「形状已知的导出对象」那一节还要按引用解析
  m.scopes = sm.scopes;
  // 全局对象的别名（按作用域解析）：`const root = window`（或 `… ? window : globalThis`）
  // 这样一层的直接别名算全局对象；局部变量 / 形参恰好叫 self、root 的不算。
  // 只认 window 标识符会把别名写入漏成全绿
  const aliasVars = new Set();
  for (const sc of sm.scopes) for (const v of sc.variables) {
    for (const d of v.defs || []) {
      if (d.type !== 'Variable' || !d.node || !d.node.init) continue;
      const init = d.node.init;
      const both = init.type === 'ConditionalExpression' && init.consequent.type === 'Identifier'
        && init.alternate.type === 'Identifier'
        && GLOBAL_NAMES.has(init.consequent.name) && GLOBAL_NAMES.has(init.alternate.name);
      if ((init.type === 'Identifier' && GLOBAL_NAMES.has(init.name)) || both) aliasVars.add(v);
    }
  }
  const isWin = (n) => {
    if (!n || n.type !== 'Identifier' || !GLOBAL_NAMES.has(n.name) && !aliasVars.size) return false;
    const r = refOf.get(n);
    if (!r || !r.resolved) return GLOBAL_NAMES.has(n.name);   // 没有引用记录 / 未解析 = 全局
    return aliasVars.has(r.resolved);
  };
  const parentOf = new WeakMap();
  const inFn = new WeakSet();       // 在函数/类体内部（体延迟执行）的节点
  (function w(n, parent, fnDepth) {
    if (!n || typeof n !== 'object') return;
    parentOf.set(n, parent);
    if (fnDepth > 0) inFn.add(n);
    const next = fnDepth + (/^(FunctionDeclaration|FunctionExpression|ArrowFunctionExpression|ClassBody|ClassDeclaration|ClassExpression|MethodDefinition|PropertyDefinition)$/.test(n.type) ? 1 : 0);
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'range') continue;
      const v = n[k];
      if (Array.isArray(v)) { for (const c of v) { if (c && c.type) w(c, n, next); } }
      else if (v && v.type) w(v, n, next);
    }
  })(m.ast, null, 0);

  // 顶层 await：await 表达式，以及 `for await`（只认前者会漏后者）
  (function w(n) {
    if (!n || typeof n !== 'object') return;
    if (!inFn.has(n) && (n.type === 'AwaitExpression' || (n.type === 'ForOfStatement' && n.await === true)))
      prob('topLevelAwait', f, n.loc.start.line);
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'range') continue;
      const v = n[k];
      if (Array.isArray(v)) { for (const c of v) { if (c && c.type) w(c); } } else if (v && v.type) w(v);
    }
  })(m.ast);

  // 循环变量取自字符串字面量数组：`for (const X of ['a', 'b']) { Object.defineProperty(window, X, …) }`
  // 与 `const L = ['a', 'b']; for (const X of L) { … }` → ['a', 'b']。按作用域解析（中间有
  // 同名遮蔽不会找错循环）；不是这种形态返回 null。AST 节点上没有 parent（espree 不设），
  // 上溯走上面建好的 parentOf
  const resolvedVar = (id) => {
    const v = (refOf.get(id) || {}).resolved;
    const d = v && (v.defs || []).find((x) => x.type === 'Variable');
    return d ? d.node : null;
  };
  const loopList = (id) => {
    const decl = resolvedVar(id);
    const declStmt = decl && !decl.init && parentOf.get(decl);
    const loop = declStmt && parentOf.get(declStmt);
    if (!loop || loop.type !== 'ForOfStatement') return null;
    const list = resolvedVar(loop.right);
    const arr = loop.right.type === 'ArrayExpression' ? loop.right : list && list.init;
    return arr && arr.type === 'ArrayExpression' && arr.elements.length
      && arr.elements.every((e) => e && e.type === 'Literal' && typeof e.value === 'string')
      ? arr.elements.map((e) => e.value) : null;
  };
  const write = (name, line, define) => {
    const ok = WINDOW_WRITE_OK[inJs(f)];            // 键相对 web/js
    const allowed = define ? !!(ok && ok.define) : !!(ok && ok.assign && ok.assign.includes(name));
    if (allowed) { (allowedWrites[f] = allowedWrites[f] || new Set()).add(name); return; }
    prob('windowWrites', f, line, name);
  };
  // 键的真实名字：`window.x` / `window['x']` 取得到；变量键、模板字符串记不出 → 占位符
  // （照样过白名单——白名单没点名的文件写动态键一律报）
  const dynKey = (me) => (me.computed ? (me.property.type === 'Literal' ? String(me.property.value) : '<动态键>')
    : me.property.name);
  const keyName = (p) => (p.type === 'SpreadElement' ? '<展开>' : p.computed
    ? (p.key.type === 'Literal' ? String(p.key.value) : '<动态键>')
    : String(p.key.name !== undefined ? p.key.name : p.key.value));
  // 赋值目标（含解构）里落在全局对象属性上的写入：[window.a, window.b] = arr、
  // ({ x: window.c } = o)、[window.d = 1] = arr、for (window.e of it)。只看目标位置——
  // `window.a.b = v` 是在读 window.a，不算写 a
  const patWrites = (x, line) => {
    if (!x) return;
    if (x.type === 'MemberExpression') {
      if (isWin(x.object)) write(dynKey(x), line, false);
    } else if (x.type === 'ArrayPattern') x.elements.forEach((e) => patWrites(e, line));
    else if (x.type === 'ObjectPattern') x.properties.forEach((p) => patWrites(p.type === 'RestElement' ? p.argument : p.value, line));
    else if (x.type === 'AssignmentPattern') patWrites(x.left, line);
  };

  // window 写入 / 读 window.<导出名> / fcShell 裸引用
  (function w(n) {
    if (!n || typeof n !== 'object') return;
    const libMethod = (lib, name) => n.type === 'CallExpression' && n.callee.type === 'MemberExpression'
      && n.callee.object.type === 'Identifier' && n.callee.object.name === lib && n.callee.property.name === name;
    const isDefine = (libMethod('Object', 'defineProperty') || libMethod('Reflect', 'defineProperty')) && isWin(n.arguments[0]);
    const isDefineMany = libMethod('Object', 'defineProperties') && isWin(n.arguments[0]);
    const isAssign = libMethod('Object', 'assign') && isWin(n.arguments[0]);
    const isReflectSet = libMethod('Reflect', 'set') && isWin(n.arguments[0]);
    // 写入的全部形态：只认 `window.X =` 与自增的话，
    // globalThis.X / 别名 / Object.assign / Reflect.set / 变量键 / 解构全绿。
    // 字面量键的 `window['x'] = v` 在这里按写入白名单查（regress.js 也不豁免）；
    // 下面的 dynRefs 对读和写另外再报一次（regress.js 豁免）
    if (isDefine) {
      const key = n.arguments[1];
      const names = key && key.type === 'Identifier' ? loopList(key) : null;
      if (names) for (const x of names) write(x, n.loc.start.line, true);
      else write(key && key.type === 'Literal' ? String(key.value) : '<动态键>', n.loc.start.line, true);
    } else if (isDefineMany && n.arguments[1] && n.arguments[1].type === 'ObjectExpression') {
      for (const p of n.arguments[1].properties) write(keyName(p), n.loc.start.line, true);
    } else if (isAssign) {
      for (const src of n.arguments.slice(1)) {
        if (src && src.type === 'ObjectExpression') for (const p of src.properties) write(keyName(p), n.loc.start.line, false);
        else write('<动态键>', n.loc.start.line, false);
      }
    } else if (isReflectSet) {
      const key = n.arguments[1];
      write(key && key.type === 'Literal' ? String(key.value) : '<动态键>', n.loc.start.line, false);
    } else if (n.type === 'AssignmentExpression' || n.type === 'ForOfStatement' || n.type === 'ForInStatement') {
      patWrites(n.left, n.loc.start.line);
    } else if (n.type === 'UpdateExpression' && n.argument.type === 'MemberExpression' && isWin(n.argument.object)) {
      write(dynKey(n.argument), n.loc.start.line, false);
    }
    // 读 window.<导出名>：模块导出不再上 window，这样读到的是 undefined（classic 时代的
    // 写法回潮）。同上审计：B25 只有快照附带红，没有守卫。例外：页面级全局、本文件
    // 白名单点名的名字
    else if (n.type === 'MemberExpression' && isWin(n.object) && !n.computed
             && exportNames.has(n.property.name) && !PAGE.has(n.property.name)) {
      const ok = WINDOW_WRITE_OK[inJs(f)];
      if (!(ok && ((ok.assign || []).includes(n.property.name) || ok.define)))
        prob('windowExportRef', f, n.loc.start.line, n.property.name);
    }
    if (n.type === 'MemberExpression' && isWin(n.object) && !n.computed && n.property.name === 'fcShell'
        && !(FC_SHELL_WRITE_OK.has(inJs(f)))) prob('fcShellRefs', f, n.loc.start.line);
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'range') continue;
      const v = n[k];
      if (Array.isArray(v)) { for (const c of v) { if (c && c.type) w(c, n); } } else if (v && v.type) w(v, n);
    }
  })(m.ast, null);

  // classic 时代的动态取用不回潮：`_g('x')`（全局取用器）与
  // `window['x']`（按名字取挂载）。模块导出不上 window 之后这两种取法取不到任何
  // 东西——名字在模块作用域里，必须 import。回归受控入口 regress.js 是唯一例外
  // （它本来就按名字挂回 window）
  if (f !== 'js/regress.js') (function w(n) {
    if (!n || typeof n !== 'object') return;
    if (n.type === 'CallExpression' && n.callee.type === 'Identifier' && n.callee.name === '_g') {
      prob('dynRefs', f, n.loc.start.line, "_g(...)");
    } else if (n.type === 'MemberExpression' && n.computed && isWin(n.object)
        && n.property.type === 'Literal' && typeof n.property.value === 'string') {
      prob('dynRefs', f, n.loc.start.line, "window['" + n.property.value + "']");
    }
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'range') continue;
      const v = n[k];
      if (Array.isArray(v)) { for (const c of v) { if (c && c.type) w(c); } } else if (v && v.type) w(v);
    }
  })(m.ast);

  // 自由引用（白名单外）与对未声明名字的写入；顺手收齐全部引用到的名字
  const free = new Set();
  for (const r of sm.scopes[0].through) {
    const n = r.identifier.name;
    usedNames.add(n);
    if (r.isWrite()) prob('implicitWrites', f, n, r.identifier.loc.start.line);
    else if (!BUILTIN.has(n) && !EXTERNAL.has(n) && !PAGE.has(n)) free.add(n);
  }
  if (free.size) prob('freeRefs', f, [...free].sort());

  // import 绑定只读：对它赋值 / 自增 / 复合赋值在运行期抛 TypeError（ESLint 的
  // no-import-assign 同义）。eslint-scope 的 isWrite() 对「读且写」也算写。
  // 遍历**全部**作用域：第一版只看模块顶层，函数体内赋值 / 解构 / 复合赋值 /
  // 只看模块顶层的话 for…of 全绿，只剩 ESLint 兜着
  for (const sc of sm.scopes) for (const r of sc.references) {
    if (r.isWrite() && r.resolved && r.resolved.defs.some((d) => d.type === 'ImportBinding'))
      prob('importWrites', f, r.identifier.name, r.identifier.loc.start.line);
  }

  // 字面量动态 import 的命名空间：import('./x.js').then((m) => m.foo) 里的 foo 必须是
  // ./x.js 真导出的名字——没有编译器，拼错了运行期才 undefined（同上审计 B11）
  (function w(n) {
    if (!n || typeof n !== 'object') return;
    if (n.type === 'CallExpression' && n.callee.type === 'MemberExpression' && !n.callee.computed
        && n.callee.property.name === 'then') {
      const dyn = n.callee.object;
      // espree 把 import('x') 解析成 ImportExpression——节点本身就是那次调用（带 source），
      // 没有 callee。写成 callee.type === 'Import' 会恒不命中、这条检查一直空转
      const spec = dyn.type === 'ImportExpression' ? dyn.source
        : dyn.type === 'CallExpression' && dyn.callee.type === 'Import' ? dyn.arguments[0] : null;
      const cb = n.arguments[0];
      const t = spec && spec.type === 'Literal' ? resolveSpec(f, spec.value) : null;
      const p = cb && /Function/.test(cb.type) && cb.params[0];
      if (t && p && p.type === 'Identifier') {
        // 回调体里的 `m.foo`：m 要解析到回调的形参。形参是定义不是引用（refOf 里没有它），
        // 所以拿成员表达式的引用去解析，看它落的变量是不是由「这个回调」的形参定义的
        // （eslint-scope 的 Parameter 定义：node 是函数、name 是形参；AST 里同一标识符的
        // 两处出现是两个节点，不能用节点对象直接比——第一版就是这么写的，恒不命中）
        (function w2(x) {
          if (!x || typeof x !== 'object') return;
          if (x.type === 'MemberExpression' && !x.computed && x.object.type === 'Identifier'
              && x.object.name === p.name) {
            const rx = refOf.get(x.object);
            const same = rx && rx.resolved && rx.resolved.defs.some((d) => d.type === 'Parameter' && d.node === cb && d.name === p);
            if (same && !mods.get(t).exports.has(x.property.name))
              prob('missingExport', f, x.property.name, t, x.loc.start.line);
          }
          for (const k of Object.keys(x)) {
            if (k === 'loc' || k === 'range') continue;
            const v = x[k];
            if (Array.isArray(v)) { for (const c of v) { if (c && c.type) w2(c); } } else if (v && v.type) w2(v);
          }
        })(cb.body);
      }
    }
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'range') continue;
      const v = n[k];
      if (Array.isArray(v)) { for (const c of v) { if (c && c.type) w(c); } } else if (v && v.type) w(v);
    }
  })(m.ast);

  // core 纯净：core/ 的 import 不得指向 core/ 之外
  if (f.startsWith('js/core/')) for (const d of m.deps) if (!d.startsWith('js/core/')) prob('coreLeaks', f, d);

  // tab 类型扩展点的配对（数据收集；判定在循环之后）。宿主登记有一处是
  // 循环变量（editor.js 的 8 个编辑器族 kind），只看字面量的工具
  // 看不到——因此得出过一次「查看器入口恒抛」的误报
  (function w(n, anc) {
    if (!n || typeof n !== 'object') return;
    if (n.type === 'CallExpression' && n.callee.type === 'Identifier') {
      const im = m.imports.get(n.callee.name);
      const fn = im && im.file === 'js/core/tabs.js' ? im.name : null;
      // 指令总线的登记函数：别的模块是 import 进来的；sense.js 自己（html2pdf 中继）是本地函数
      const bus = im ? (im.file === 'js/core/sense.js' ? im.name : null) : f === 'js/core/sense.js' ? n.callee.name : null;
      const a0 = n.arguments[0];
      const lit = a0 && a0.type === 'Literal' && typeof a0.value === 'string' ? a0.value : null;
      if (fn === 'extendTabKind') {
        if (lit !== null) (tabExt.get(lit) || tabExt.set(lit, []).get(lit)).push([f, n.loc.start.line]);
        else prob('tabKindExt', f, n.loc.start.line, 'extendTabKind 的 kind 不是字符串字面量');
      } else if (fn === 'registerTabKind') {
        if (lit !== null) tabHost.add(lit);
        else if (a0 && a0.type === 'Identifier') {
          // 循环变量登记：`for (const X of ['a', 'b']) { registerTabKind(X, …) }`——
          // 取最近的、循环变量同名的 for…of，展开那个字符串数组
          const loop = [...anc].reverse().find((p) => p.type === 'ForOfStatement' && p.left.type === 'VariableDeclaration'
            && p.left.declarations[0].id.name === a0.name);
          const arr = loop && loop.right;
          if (arr && arr.type === 'ArrayExpression' && arr.elements.length
              && arr.elements.every((e) => e && e.type === 'Literal' && typeof e.value === 'string'))
            for (const e of arr.elements) tabHost.add(e.value);
          else prob('tabKindExt', f, n.loc.start.line, "registerTabKind('" + a0.name + "', …) 的 kind 无法静态判定（循环清单要写成字符串字面量数组）");
        } else prob('tabKindExt', f, n.loc.start.line, 'registerTabKind 的 kind 无法静态判定');
      } else if (bus === 'onUiAction' || bus === 'onUiRequest' || bus === 'onStreamKind') {
        // 指令总线登记的名字：跨语言契约守卫要拿它对照后端推送的 action / kind
        // （tests/test_ui_action_contract.py）。名字不是字面量就静态判不了，直接报
        const bucket = bus === 'onUiAction' ? uiBus.action : bus === 'onUiRequest' ? uiBus.request : uiBus.kind;
        if (lit !== null) bucket.push([lit, f, n.loc.start.line]);
        else prob('parse', f, n.loc.start.line, bus + ' 登记的名字不是字符串字面量——跨语言契约守卫静态判不了');
      } else if (bus === 'dispatchUi' && a0 && a0.type === 'ObjectExpression') {
        // 前端自己发的指令：dispatchUi({ action: 'open_settings', … })
        const k = a0.properties.find((p) => p.type === 'Property' && !p.computed && p.key.name === 'action');
        if (k && k.value.type === 'Literal' && typeof k.value.value === 'string') uiBus.internal.push([k.value.value, f, n.loc.start.line]);
      }
    }
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'range') continue;
      const v = n[k];
      const up = anc.concat(n);
      if (Array.isArray(v)) { for (const c of v) { if (c && c.type) w(c, up); } } else if (v && v.type) w(v, up);
    }
  })(m.ast, []);
}

// extendTabKind 的 kind 必须有宿主登记（registerTabKind）：宿主没登记时扩展永远
// 滞留在 tabs.js 的 _pendingExt 里，tabKindApi 取到 null，打开那类文件时抛 TypeError
for (const [kind, uses] of tabExt) if (!tabHost.has(kind))
  prob('tabKindExt', uses[0][0], uses[0][1], "extendTabKind('" + kind + "', …) 没有宿主登记：缺 registerTabKind('" + kind + "', …)");

// ---- 形状已知的导出对象：别处 `X.foo` 的 foo 必须真的存在（只报不拦：memberRefs）----
// `ResPanel.installX(…)`、`FC_UPDATE.mountX(…)` 这类对象字面量的方法名拼错
// 与 import 名拼错同病（运行期才 TypeError），而 import 名
// 有 missingExport 兜着、对象成员什么都没有。
// 「形状已知」的门槛很严：导出的是对象**字面量**、键全是静态的、全工程只有这一处整体
// 赋值、没有任何地方往它上面挂 / 删成员。本工程「定义后再补成员」的写法很常见
// （DocView 的分屏方法是分屏模块加载后补的），这类对象静态看不出最终形状，一律不查。
// 经别名 / 变量动态挂成员的查不到，所以这一类只报不拦（tests/test_module_exports.py 钉着
// 当前为空；出现时逐个确认是不是拼错）
const PROTO_METHODS = new Set(['hasOwnProperty', 'toString', 'valueOf', 'toLocaleString', 'isPrototypeOf',
  'propertyIsEnumerable', '__proto__', 'constructor', 'then']);
const shapeOf = new Map();        // 'file::局部名' → { file, local, export, keys, line, sources }
const openWrites = new Set();     // 有成员写入 / 被扩展的对象（最终形状不封闭）
const memberAccess = [];          // [对象键, 成员名, 文件, 行]
const staticKeys = (obj) => {
  if (!obj || obj.type !== 'ObjectExpression') return null;
  const keys = new Set();
  for (const p of obj.properties) {
    if (p.type !== 'Property' || p.computed) return null;
    if (p.key.type !== 'Identifier' && !(p.key.type === 'Literal' && typeof p.key.value === 'string')) return null;
    keys.add(p.key.name !== undefined ? p.key.name : p.key.value);
  }
  return keys;
};
const walkAst = (ast, visit) => {
  (function w(n) {
    if (!n || typeof n !== 'object') return;
    visit(n);
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'range') continue;
      const v = n[k];
      if (Array.isArray(v)) { for (const c of v) { if (c && c.type) w(c); } } else if (v && v.type) w(v);
    }
  })(ast);
};
// 本模块里的标识符 →「形状已知」的导出对象。按引用解析：局部同名变量、形参不算
const resolverOf = (m, f) => {
  const exportLocal = new Map();                       // 局部名 → 导出名
  for (const [name, e] of m.exports) if (e.local) exportLocal.set(e.local, name);
  const topVarOf = (id) => {                           // 引用解析到模块作用域的变量 → 该变量
    const r = m.refs.get(id);
    const v = r && r.resolved;
    return v && v.scope && v.scope.type === 'module' ? v : null;
  };
  const targetOf = (id) => {                           // 标识符指向的「形状已知」对象（本模块或 import）
    const r = m.refs.get(id);
    const v = r && r.resolved;
    if (!v) return null;
    if (v.defs.some((d) => d.type === 'ImportBinding')) {
      const im = m.imports.get(id.name);
      const k = im && im.file + '::' + im.name;
      return k && shapeOf.has(k) ? k : null;
    }
    const top = topVarOf(id);
    return top && exportLocal.has(top.name) && shapeOf.has(f + '::' + top.name) ? f + '::' + top.name : null;
  };
  return { exportLocal, topVarOf, targetOf };
};
// 第一遍：形状来源——`export const X = {…}` / 顶层 let X 之后 `X = {…}`（模块任意深度，通常在 IIFE 里）。
// 必须先扫完全部模块再收集访问：使用方排在定义方之前（settings.js ↔ updater-ui.js）时，
// 边扫边查会漏掉
for (const [f, m] of mods) {
  const { exportLocal, topVarOf } = resolverOf(m, f);
  walkAst(m.ast, (n) => {
    const isDecl = n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.init;
    const isAssign = n.type === 'AssignmentExpression' && n.operator === '=' && n.left.type === 'Identifier';
    if (!isDecl && !isAssign) return;
    const v = topVarOf(isDecl ? n.id : n.left);
    const keys = v && exportLocal.has(v.name) ? staticKeys(isDecl ? n.init : n.right) : null;
    if (!keys) return;
    const k = f + '::' + v.name;
    const s = shapeOf.get(k);
    if (s) s.sources += 1;
    else shapeOf.set(k, { file: f, local: v.name, export: exportLocal.get(v.name), keys, line: n.loc.start.line, sources: 1 });
  });
}
// 第二遍：成员写入 / 扩展，与成员访问
for (const [f, m] of mods) {
  const { targetOf } = resolverOf(m, f);
  walkAst(m.ast, (n) => {
    const obj = (n.type === 'AssignmentExpression' && n.left.type === 'MemberExpression') ? n.left
      : (n.type === 'UpdateExpression' && n.argument.type === 'MemberExpression') ? n.argument
        : (n.type === 'UnaryExpression' && n.operator === 'delete' && n.argument.type === 'MemberExpression') ? n.argument : null;
    if (obj && obj.object.type === 'Identifier') {
      const k = targetOf(obj.object);
      if (k) openWrites.add(k);
    }
    if (n.type === 'CallExpression' && n.callee.type === 'MemberExpression' && !n.callee.computed
        && n.callee.object.type === 'Identifier' && /^(Object|Reflect)$/.test(n.callee.object.name)
        && /^(assign|defineProperty|defineProperties|setPrototypeOf|preventExtensions|freeze|seal)$/.test(n.callee.property.name)
        && n.arguments[0] && n.arguments[0].type === 'Identifier') {
      const k = targetOf(n.arguments[0]);
      if (k) openWrites.add(k);
    }
    // X.foo（含 typeof X.foo === 'function' 这种探测）与解构 const { foo } = X
    if (n.type === 'MemberExpression' && !n.computed && n.object.type === 'Identifier' && n.property.type === 'Identifier') {
      const k = targetOf(n.object);
      if (k) memberAccess.push([k, n.property.name, f, n.loc.start.line]);
    }
    if (n.type === 'VariableDeclarator' && n.init && n.init.type === 'Identifier' && n.id.type === 'ObjectPattern') {
      const k = targetOf(n.init);
      if (k) for (const p of n.id.properties) if (p.type === 'Property' && !p.computed && p.key.type === 'Identifier')
        memberAccess.push([k, p.key.name, f, p.loc.start.line]);
    }
  });
}
for (const [k, name, f, line] of memberAccess) {
  const s = shapeOf.get(k);
  if (s && s.sources === 1 && !openWrites.has(k) && !s.keys.has(name) && !PROTO_METHODS.has(name))
    prob('memberRefs', f, line, s.export + '.' + name, k, s.line);
}

// 外部名单里不许有工程自己的导出名（见文件头 externalShadow）；从未被引用的名单项
// 是死条目，只报不拦（留给人判断）。exportNames 在求值期检查之前已经算好
for (const n of EXTERNAL) if (exportNames.has(n)) prob('externalShadow', n);
const externalUnused = [...EXTERNAL].filter((n) => !usedNames.has(n)).sort();

// ---- 域级依赖矩阵 ----
const domainOf = (f) => { const seg = f.split('/'); return seg.length === 2 ? 'root' : seg[1]; };
const domainEdges = {};
for (const [f, m] of mods) {
  const a = domainOf(f);
  for (const d of m.deps) {
    const b = domainOf(d);
    if (a === b) continue;
    (domainEdges[a] = domainEdges[a] || {});
    domainEdges[a][b] = (domainEdges[a][b] || 0) + 1;
  }
}
// 域间环：在「域」这张图上找 SCC（域内环——harness 的稠密环——是合法的，另计）
const domNames = [...new Set([...Object.keys(domainEdges), ...Object.values(domainEdges).flatMap((x) => Object.keys(x))])].sort();
const domainCycles = (() => {
  const idx = {}, low = {}, on = {}, st = [], out = [];
  let c = 0;
  const dfs = (v) => {
    idx[v] = low[v] = c++; st.push(v); on[v] = true;
    for (const w of Object.keys(domainEdges[v] || {})) {
      if (!(w in idx)) { dfs(w); low[v] = Math.min(low[v], low[w]); }
      else if (on[w]) low[v] = Math.min(low[v], idx[w]);
    }
    if (low[v] === idx[v]) { const comp = []; let x; do { x = st.pop(); on[x] = false; comp.push(x); } while (x !== v); if (comp.length > 1) out.push(comp.sort()); }
  };
  for (const v of domNames) if (!(v in idx)) dfs(v);
  return out.sort();
})();
// 文件级环（ SCC > 1 或自环）
const sccs = (() => {
  const g = Object.fromEntries([...mods].map(([f, m]) => [f, m.deps]));
  const idx = {}, low = {}, on = {}, st = [], out = [];
  let c = 0;
  const dfs = (v) => {
    idx[v] = low[v] = c++; st.push(v); on[v] = true;
    for (const w of g[v] || []) {
      if (!(w in idx)) { dfs(w); low[v] = Math.min(low[v], low[w]); }
      else if (on[w]) low[v] = Math.min(low[v], idx[w]);
    }
    if (low[v] === idx[v]) { const comp = []; let x; do { x = st.pop(); on[x] = false; comp.push(x); } while (x !== v); if (comp.length > 1 || (g[v] || []).includes(v)) out.push(comp.sort()); }
  };
  for (const v of Object.keys(g)) if (!(v in idx)) dfs(v);
  return out;
})();

const fanout = {}, fanin = {};
for (const [f, m] of mods) { fanout[f] = m.deps.length; for (const d of m.deps) fanin[d] = (fanin[d] || 0) + 1; }
const graph = {};
for (const [f, m] of mods) {
  const im = {};
  for (const [, x] of m.imports) { if (x.external) continue; (im[x.file] = im[x.file] || []).push(x.name); }
  graph[f] = { imports: Object.fromEntries(Object.entries(im).map(([k, v]) => [k, [...new Set(v)].sort()])), exports: [...m.exports.keys()].sort() };
}
// 各模块的顶层声明名（**含没导出的**）。不进 graph——那是 import 图的快照；给
// gen-regress.mjs 用：回归脚本裸名取用了一个顶层函数却没导出时，要能指名道姓地
// 报出来（vcs-panel 的三个函数就是这么漏在回归名单外的）
const topLevelDecls = {};
for (const [f, m] of mods) topLevelDecls[f] = [...m.topLevel.keys()].sort();
const hard = ['parse', 'indexEntry', 'orphan', 'dangling', 'missingExport', 'undefinedExport', 'duplicateExport', 'importForm',
  'topLevelAwait', 'windowWrites', 'fcShellRefs', 'dynRefs', 'importWrites', 'freeRefs', 'implicitWrites', 'coreLeaks', 'externalShadow',
  'tabKindExt', 'windowExportRef'];
const out = {
  ok: hard.every((k) => !P[k] || !P[k].length),
  files: mods.size, entry, classicTags, reachable: reach.size, skipped: [...SKIP],
  problems: P, hard,
  domainEdges, domainCycles,
  // 文件级环：成员**完整列出**（不截断），另给整个环的域集合与「不在主域里的成员」。
  // 守卫只看排序后首文件的域的话——harness 之后的域的文件
  // （net/proxy-panel.js）并进 harness 大环就看不见；成员截断到 12 个也会把混进来
  // 的文件挤出去
  fileCycles: sccs.map((c) => {
    const domains = [...new Set(c.map(domainOf))].sort();
    return { size: c.length, domain: domainOf(c[0]), domains, files: c,
      foreign: c.filter((x) => domainOf(x) !== domainOf(c[0])) };
  }),
  fanout, fanin, graph, externalUnused, topLevelDecls,
  // 谁依赖了哪些外部库（登记过的裸名）：依赖图不画它们，这里如实列出来
  externals: Object.fromEntries([...mods].filter(([, m]) => m.externals.length).map(([f, m]) => [f, m.externals])),
  // 页面级全局（index.html 经典内联脚本的顶层声明 + 它挂到 window 的属性）与被白名单
  // 放行的 window 写入：tools/js_collect_globals.py 据此出清单，不再各抄一份
  pageGlobals: [...PAGE].sort(),
  allowedWindowWrites: Object.fromEntries(Object.entries(allowedWrites).map(([k, v]) => [k, [...v].sort()])),
  // tab 类型扩展点的两侧清单（给人和 L0 看「查了几个」，免得配对检查空转）
  tabKinds: { extended: [...tabExt.keys()].sort(), hosted: [...tabHost].sort() },
  // 指令总线登记的名字（去重排序）+ 原始位置
  uiHandlers: {
    action: [...new Set(uiBus.action.map((x) => x[0]))].sort(),
    request: [...new Set(uiBus.request.map((x) => x[0]))].sort(),
    kind: [...new Set(uiBus.kind.map((x) => x[0]))].sort(),
    internal: [...new Set(uiBus.internal.map((x) => x[0]))].sort(),
    sites: uiBus,
  },
  // 形状已知的导出对象（memberRefs 的检查范围；空转自检看这几个数）
  memberShapes: {
    known: [...shapeOf.keys()].filter((k) => shapeOf.get(k).sources === 1 && !openWrites.has(k)).sort(),
    open: [...openWrites].sort(),
    multiSource: [...shapeOf.keys()].filter((k) => shapeOf.get(k).sources > 1).sort(),
    accessChecked: memberAccess.filter(([k]) => shapeOf.get(k) && shapeOf.get(k).sources === 1 && !openWrites.has(k)).length,
  },
};
export default out;
