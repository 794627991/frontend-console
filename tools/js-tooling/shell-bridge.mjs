// 壳桥两侧对照：electron/preload.js 的 exposeInMainWorld('fcShell', {...}) 与
// web/js/core/shell.js 的 `export const shell = {...}`，外加**调用点**。
//
//   node tools/js-tooling/shell-bridge.mjs            # 人读
//   node tools/js-tooling/shell-bridge.mjs --json     # 机器可读（tests/test_shell_bridge.py）
//   FC_FE_ROOT=<工程根> node …                          # 对沙箱副本跑（变异自检；其下要有
//                                                       //   web/js 与 electron/preload.js）
//
// 为什么要有它：window.fcShell 由 preload 经 contextBridge 注入，业务代码只能经
// core/shell.js 转调。两边的方法清单没有编译器帮忙对齐——preload 加了方法而壳桥
// 没加，调用方 `shell.has('newThing')` 永远 false，功能静默缺席；壳桥多出的成员
// 转调一个不存在的 preload 方法，同样是无声空转。这里用 AST 把两侧都读出来。
//
// 调用点（2026-12-03 对抗审计 D）：两侧对齐了，业务代码里 `shell.pwSiteListX()` 这种
// 拼错的成员照样全绿——`shell.xxx` 无壳 / 无该方法时安全空转，拼错的名字在浏览器
// 形态下返回 undefined、在壳里也一样，没有任何报错。所以把 web/js 下**从
// core/shell.js import 了壳桥**的模块都过一遍 AST：`shell.X` 的 X 必须是壳桥成员，
// `shell.has('X')` 的 X 必须是 preload 的方法。按作用域解析：形参 / 局部变量恰好也叫
// shell 的（term/sidebar.js 的 connectShell(shell, …)）不算。
// 约定的访问形态只有 `shell.xxx`——把壳桥整体当值传出去、解构、起别名，静态检查就
// 跟丢了，所以这些形态本身报出来。`shell.raw` 读到的是桥对象本身（getter），之后
// 在它上面的成员访问不在检查之列。例外是「一层别名」：`const sh = shell.raw;` /
// `var fcShell = shell.raw || null;` 之后 `fcShell.winCtl(…)`——窗控 / 截图握手 /
// html2pdf 都是这么调的，直接调桥对象没有安全空转，所以别名变量上的成员名也要
// 是 preload 的方法。
// 另一处直接摸桥的地方是 web/screenshot.html（截图覆盖窗是独立页面，内联脚本不经
// 主界面的模块图）：它里面的 fcShell.X 同样要求 X 是 preload 的方法。
// 只读，不写任何文件。
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const espree = require('espree');
const eslintScope = require('eslint-scope');
const ROOT = process.env.FC_FE_ROOT ? path.resolve(process.env.FC_FE_ROOT)
  : path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const cut = (src, node) => src.slice(node.start, node.end);

// ---- preload.js：exposeInMainWorld('fcShell', { ... }) ----
const pre = read('electron/preload.js');
const preAst = espree.parse(pre, { ecmaVersion: 2024, sourceType: 'script', range: true });
let preObj = null;
(function walk(n) {
  if (!n || typeof n !== 'object' || preObj) return;
  if (n.type === 'CallExpression' && cut(pre, n.callee).endsWith('exposeInMainWorld')
      && n.arguments[0] && n.arguments[0].value === 'fcShell') preObj = n.arguments[1];
  for (const k of Object.keys(n)) {
    if (k === 'range') continue;
    const v = n[k];
    if (Array.isArray(v)) v.forEach((c) => walk(c)); else if (v && v.type) walk(v);
  }
})(preAst);
if (!preObj) {
  console.error('electron/preload.js 里找不到 exposeInMainWorld(\'fcShell\', {…})');
  process.exit(2);
}
const preload = {};
const marks = [];
for (const p of preObj.properties) {
  const name = p.key.name || p.key.value;
  if (!/Function/.test(p.value.type)) { marks.push(name); continue; }      // isShell: true
  const body = cut(pre, p.value.body);
  preload[name] = body.includes('ipcRenderer.invoke(') ? 'invoke'
    : body.includes('ipcRenderer.on(') ? 'on'
    : body.includes('ipcRenderer.send(') ? 'send' : 'sync';
}

// ---- core/shell.js：export const shell = { ... } ----
const sh = read('web/js/core/shell.js');
const shAst = espree.parse(sh, { ecmaVersion: 2024, sourceType: 'module', range: true });
const decl = shAst.body.find((s) => s.type === 'ExportNamedDeclaration' && s.declaration
  && s.declaration.type === 'VariableDeclaration'
  && s.declaration.declarations.some((d) => d.id.name === 'shell'));
if (!decl) {
  console.error('web/js/core/shell.js 里找不到 export const shell = {…}');
  process.exit(2);
}
const obj = decl.declaration.declarations.find((d) => d.id.name === 'shell').init;
const bridge = {};
const base = [];
for (const p of obj.properties) {
  const name = p.key.name;
  if (p.value.type !== 'ArrowFunctionExpression' && p.value.type !== 'FunctionExpression') {
    base.push(name);                                                     // get available() / get raw()
    continue;
  }
  const body = cut(sh, p.value.body);
  const m = body.match(/\b(invoke|call)\(\s*'([^']+)'/);
  if (m) bridge[name] = { kind: m[1], target: m[2] }; else base.push(name);   // has()
}
const rawDecl = /const raw = \(\) => window\.fcShell \|\| null;/.test(sh);

// ---- 调用点：业务代码经壳桥访问的成员必须真的存在 ----
const names = (o) => Object.keys(o).sort();
const members = Object.fromEntries([...Object.keys(bridge), ...base].map((n) => [n, 1]));   // 壳桥成员（转调 + 基础）
const SHELL_FILE = path.join(ROOT, 'web', 'js', 'core', 'shell.js');
const calls = {};            // 成员名 → ["相对 web/js 的路径:行", …]
const unknownUses = [];      // [[文件, 行, 名字]]：shell.X 的 X 不是壳桥成员
const unknownHas = [];       // [[文件, 行, 名字]]：shell.has('X') 的 X 不是 preload 的方法
const oddUses = [];          // [[文件, 行]]：把壳桥整体当值（解构 / 传参 / 起别名）
const dynamicHas = [];       // [[文件, 行]]：shell.has(变量)——静态判不了，给人看
const callSites = [];        // 过了作用域分析的文件（空转自检用）
(function scan(dir) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) { scan(p); continue; }
    if (!e.name.endsWith('.js') || path.resolve(p) === path.resolve(SHELL_FILE)) continue;
    let ast;
    try {
      ast = espree.parse(fs.readFileSync(p, 'utf8'), { ecmaVersion: 2024, sourceType: 'module', range: true, loc: true });
    } catch { continue; }                        // classic（workerbase.js）：不是模块，没有 import
    // 从 core/shell.js import 进来的「壳桥」的本地名（`import { shell }` / `import { shell as sh }`）
    const locals = new Set();
    for (const s of ast.body) {
      if (s.type !== 'ImportDeclaration' || typeof s.source.value !== 'string') continue;
      const t = path.posix.normalize(path.posix.join(path.posix.dirname(p.split(path.sep).join('/')), s.source.value));
      if (path.resolve(ROOT, t) !== path.resolve(SHELL_FILE)) continue;
      for (const sp of s.specifiers) if (sp.type === 'ImportSpecifier' && sp.imported.name === 'shell') locals.add(sp.local.name);
    }
    if (!locals.size) continue;
    const sm = eslintScope.analyze(ast, { ecmaVersion: 2024, sourceType: 'module', ignoreEval: true });
    const refOf = new Map();
    for (const sc of sm.scopes) for (const r of sc.references) refOf.set(r.identifier, r);
    const bridgeOf = (id) => {
      const r = refOf.get(id);
      const v = r && r.resolved;
      return v && v.defs.some((d) => d.type === 'ImportBinding') && locals.has(v.name) ? v : null;
    };
    // 桥对象的一层别名：`const sh = shell.raw;` / `var fcShell = shell.raw || null;`——
    // 之后 `fcShell.winCtl(…)` 是直接调桥对象，拼错的名字既没有壳桥的安全空转、也没有
    // 任何检查（窗控 / 截图握手 / html2pdf 都是这么调的）
    const readsRaw = (e) => !!e && (e.type === 'MemberExpression' && !e.computed && e.property.name === 'raw'
      && e.object.type === 'Identifier' && bridgeOf(e.object)
      || e.type === 'LogicalExpression' && (readsRaw(e.left) || readsRaw(e.right)));
    const rawAlias = new Set();
    for (const sc of sm.scopes) for (const v of sc.variables) {
      const d = (v.defs || []).find((x) => x.type === 'Variable');
      if (d && d.node && d.node.init && readsRaw(d.node.init)) rawAlias.add(v);
    }
    const rawOf = (id) => {
      const r = refOf.get(id);
      const v = r && r.resolved;
      return !!v && rawAlias.has(v);
    };
    const rel = path.relative(path.join(ROOT, 'web'), p).split(path.sep).join('/');
    callSites.push(rel);
    const parentOf = new Map();
    (function w(n, parent) {
      if (!n || typeof n !== 'object') return;
      parentOf.set(n, parent);
      if (n.type === 'MemberExpression' && !n.computed && n.object.type === 'Identifier') {
        const name = n.property.name;
        const via = bridgeOf(n.object) ? members : rawOf(n.object) ? preload : null;
        if (via) {
          (calls[name] = calls[name] || []).push(rel + ':' + n.loc.start.line);
          if (!(name in via)) unknownUses.push([rel, n.loc.start.line, name]);
        }
      }
      if (n.type === 'CallExpression' && n.callee.type === 'MemberExpression' && !n.callee.computed
          && n.callee.property.name === 'has' && n.callee.object.type === 'Identifier' && bridgeOf(n.callee.object)) {
        const a = n.arguments[0];
        if (a && a.type === 'Literal' && typeof a.value === 'string') {
          if (!(a.value in preload)) unknownHas.push([rel, a.loc.start.line, a.value]);
        } else dynamicHas.push([rel, n.loc.start.line]);
      }
      for (const k of Object.keys(n)) {
        if (k === 'range' || k === 'loc') continue;
        const v = n[k];
        if (Array.isArray(v)) v.forEach((c) => w(c, n)); else if (v && v.type) w(v, n);
      }
    })(ast, null);
    // 壳桥标识符的每一次引用都必须是成员访问的宿主（`shell.X`）
    for (const id of refOf.keys()) {
      if (!bridgeOf(id)) continue;
      const par = parentOf.get(id);
      if (par && /^(Optional)?MemberExpression$/.test(par.type) && par.object === id && !par.computed) continue;
      oddUses.push([rel, id.loc.start.line]);
    }
  }
})(path.join(ROOT, 'web', 'js'));

// ---- web/screenshot.html：独立页面的内联脚本直接摸桥（fcShell.X / window.fcShell.X）----
const screenshotCalls = [];       // [成员名, …]
const screenshotUnknown = [];     // [行, 名字]：行相对该内联脚本
{
  const html = fs.readFileSync(path.join(ROOT, 'web', 'screenshot.html'), 'utf8');
  for (const m of html.matchAll(/<script(?![^>]*\bsrc=)([^>]*)>([\s\S]*?)<\/script>/g)) {
    const type = ((/\btype\s*=\s*["']?([^"'\s>]+)/.exec(m[1]) || [])[1] || '').toLowerCase();
    if (type === 'module' || (type && !/^(?:text|application)\/(?:java|ecma)script$/.test(type)) || !m[2].trim()) continue;
    let ast;
    try { ast = espree.parse(m[2], { ecmaVersion: 2024, sourceType: 'script', range: true, loc: true }); }
    catch { continue; }
    (function w(n) {
      if (!n || typeof n !== 'object') return;
      const isBridge = n.type === 'MemberExpression' && !n.computed
        && (n.object.type === 'Identifier' && n.object.name === 'fcShell'
          || n.object.type === 'MemberExpression' && !n.object.computed && n.object.object.name === 'window'
            && n.object.property.name === 'fcShell');
      if (isBridge) {
        screenshotCalls.push(n.property.name);
        if (!(n.property.name in preload)) screenshotUnknown.push([n.loc.start.line, n.property.name]);
      }
      for (const k of Object.keys(n)) {
        if (k === 'range' || k === 'loc') continue;
        const v = n[k];
        if (Array.isArray(v)) v.forEach((c) => w(c)); else if (v && v.type) w(v);
      }
    })(ast);
  }
}
const unused = names(bridge).filter((n) => !calls[n] && !screenshotCalls.includes(n));

const onlyPre = names(preload).filter((n) => !bridge[n]);
const onlyBridge = names(bridge).filter((n) => !(n in preload));
const kindMismatch = names(bridge).filter((n) => n in preload
  && ((preload[n] === 'invoke') !== (bridge[n].kind === 'invoke')));
const targetMismatch = names(bridge).filter((n) => bridge[n].target !== n);
const out = {
  ok: !!rawDecl && !onlyPre.length && !onlyBridge.length && !kindMismatch.length && !targetMismatch.length
    && ['available', 'has', 'raw'].every((b) => base.includes(b))
    // 调用点：至少要真的分析到了调用它的模块（一个都没有 = 扫描空转），且没有拼错的成员
    && callSites.length >= 8 && !unknownUses.length && !unknownHas.length && !oddUses.length && !screenshotUnknown.length,
  preload, marks, bridge, base, rawDecl,
  onlyPre, onlyBridge, kindMismatch, targetMismatch,
  callSites, calls, unknownUses, unknownHas, oddUses, dynamicHas, unused,
  screenshotCalls, screenshotUnknown,
};

if (process.argv.includes('--json')) {
  process.stdout.write(JSON.stringify(out));
} else {
  console.log(`preload fcShell：${names(preload).length} 个方法（标记位 ${marks.join(', ') || '无'}）；`
    + `壳桥：${names(bridge).length} 个转调成员 + 基础成员 ${base.join(', ')}`);
  for (const [k, msg] of [['onlyPre', '只在 preload 有、壳桥没转调'], ['onlyBridge', '壳桥转调、preload 没有'],
    ['kindMismatch', '同步 / 异步形态不一致（preload invoke ↔ 壳桥 invoke）'],
    ['targetMismatch', '壳桥成员名与它转调的名字不一致']]) {
    if (out[k].length) console.log(`  ${msg}：${out[k].join(' ')}`);
  }
  console.log(`调用点：${callSites.length} 个模块经壳桥调用，成员访问 ${Object.values(calls).reduce((a, b) => a + b.length, 0)} 处`);
  for (const [k, msg] of [['unknownUses', '调用了壳桥 / 桥对象没有的成员'],
    ['unknownHas', 'shell.has(…) 的名字 preload 里没有'],
    ['oddUses', '把壳桥整体当值用了（约定只写 shell.xxx）'], ['dynamicHas', 'shell.has(变量)：静态判不了，请人工确认'],
    ['screenshotUnknown', 'screenshot.html 里调了 preload 没有的成员'],
    ['unused', '壳桥成员没有任何调用点（web/js 与 screenshot.html 都没找到）']]) {
    if (out[k].length) console.log(`  ${msg}：${JSON.stringify(out[k])}`);
  }
  if (!rawDecl) console.log('  壳桥读 window.fcShell 的写法变了（应为 const raw = () => window.fcShell || null;）');
  console.log('结论:', out.ok ? 'PASS' : 'FAIL');
  process.exit(out.ok ? 0 : 1);
}
