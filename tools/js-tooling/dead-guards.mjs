// 检测「对恒有定义的 import 绑定做的守卫」——classic 时代脚本加载顺序不保证时的
// 防御，转 ES module 后恒真，是过时的死代码（run.mjs guards [--all|--check|--json]）。
//
// 2026-12-03（用户令「删，分批」）：全仓 235 处恒真守卫已分三批清零，并新增
// `--check` 阻断模式接入测试守卫，防止 classic 时代写法回潮。
//
// 判据（保守，宁漏勿错）：只看本模块 import 进来的名字，且定义方的导出是
//   · 函数声明 / class 声明（提升，恒有定义）
//   · const 变量声明（初始化后恒有定义；求值期 TDZ 时 typeof 是抛错、不是返回
//     undefined——所以这类守卫从来不可能「返回 false 救场」，删掉是语义透明的）
// let / var 导出不列（它们可能真的还没赋值，如 DL、_hgFlow）。
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createRequire } from 'module';
import analyze from './analyze-modules.mjs';

const require = createRequire(import.meta.url);
const espree = require('espree');
const ROOT = process.env.FC_FE_ROOT
  ? path.resolve(process.env.FC_FE_ROOT)
  : path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const WEB = path.join(ROOT, 'web');

// 导出名 -> 定义种类（跟再导出链找到最终声明）
const kindOf = new Map();      // 'file::exported' -> kind
const reexport = new Map();    // 'file::exported' -> local（该 local 是 import 进来的）
for (const file of Object.keys(analyze.graph)) {
  const src = fs.readFileSync(path.join(WEB, file), 'utf8');
  const ast = espree.parse(src, { ecmaVersion: 2024, sourceType: 'module' });
  const imports = new Set();
  for (const s of ast.body) if (s.type === 'ImportDeclaration') for (const sp of s.specifiers) imports.add(sp.local.name);
  for (const s of ast.body) {
    for (const sp of s.type === 'ExportNamedDeclaration' ? (s.specifiers || []) : []) {
      if (imports.has(sp.local.name)) { reexport.set(file + '::' + sp.exported.name, sp.local.name); continue; }
      // 本地声明（多数是「文件里普通声明 + 文件尾 export { X }」的形态）
      const d = ast.body.map((x) => x.declaration || x).find((x) =>
        ((x.type === 'FunctionDeclaration' || x.type === 'ClassDeclaration') && x.id && x.id.name === sp.local.name)
        || (x.type === 'VariableDeclaration' && x.declarations.some((v) => v.id.type === 'Identifier' && v.id.name === sp.local.name)));
      const k = !d ? null : d.type === 'FunctionDeclaration' ? 'function' : d.type === 'ClassDeclaration' ? 'class' : d.kind;
      if (k) kindOf.set(file + '::' + sp.exported.name, k);
    }
    const d = s.type === 'ExportNamedDeclaration' ? s.declaration : null;
    if (!d) continue;
    if ((d.type === 'FunctionDeclaration' || d.type === 'ClassDeclaration') && d.id) kindOf.set(file + '::' + d.id.name, d.type === 'FunctionDeclaration' ? 'function' : 'class');
    else if (d.type === 'VariableDeclaration') for (const v of d.declarations) if (v.id.type === 'Identifier') kindOf.set(file + '::' + v.id.name, d.kind);
  }
}
const resolve = (file, name, seen = new Set()) => {
  const k = file + '::' + name;
  if (seen.has(k)) return null;
  seen.add(k);
  if (kindOf.has(k)) return kindOf.get(k);
  const local = reexport.get(k);
  if (!local) return null;
  const g = analyze.graph[file];
  for (const [tf, names] of Object.entries(g.imports)) {
    if (!names.includes(local)) continue;
    for (const n of names) if (n === local) return resolve(tf, n, seen);
  }
  return null;
};

const out = [];
for (const [file, info] of Object.entries(analyze.graph)) {
  const src = fs.readFileSync(path.join(WEB, file), 'utf8');
  const ast = espree.parse(src, { ecmaVersion: 2024, sourceType: 'module', loc: true });
  const kind = new Map();
  for (const [tf, names] of Object.entries(info.imports)) {
    for (const n of names) {
      // 本地的别名可能与导出名不同：从 import 语句取 local
      for (const s of ast.body) {
        if (s.type !== 'ImportDeclaration') continue;
        const target = path.posix.normalize(path.posix.join(path.posix.dirname(file), s.source.value));
        if (target !== tf) continue;
        for (const sp of s.specifiers) if (sp.type === 'ImportSpecifier' && names.includes(sp.imported.name)) {
          const k = resolve(tf, sp.imported.name);
          if (k) kind.set(sp.local.name, k);
        }
      }
    }
  }
  (function w(n, parent) {
    if (!n || typeof n !== 'object') return;
    let name = null, form = null, dead = false;
    if (n.type === 'UnaryExpression' && n.operator === 'typeof' && n.argument.type === 'Identifier' && kind.has(n.argument.name)
        && parent && parent.type === 'BinaryExpression' && ['===', '!=='].includes(parent.operator)) {
      const lit = parent.right.type === 'Literal' ? parent.right : parent.left.type === 'Literal' ? parent.left : null;
      if (lit && ['undefined', 'function'].includes(lit.value)) {
        name = n.argument.name; form = 'typeof ' + parent.operator + ' ' + lit.value;
        const k = kind.get(name);
        dead = lit.value === 'function' ? (k === 'function' || k === 'class') : (k !== 'let' && k !== 'var');
      }
    } else if (n.type === 'BinaryExpression' && ['===', '!==', '==', '!='].includes(n.operator)) {
      const a = n.left.type === 'Identifier' && kind.has(n.left.name) && n.right.type === 'Identifier' && n.right.name === 'undefined';
      const b = n.right.type === 'Identifier' && kind.has(n.right.name) && n.left.type === 'Identifier' && n.left.name === 'undefined';
      if (a || b) { name = (a ? n.left : n.right).name; form = n.operator + ' undefined'; dead = kind.get(name) !== 'let' && kind.get(name) !== 'var'; }
    } else if (n.type === 'UnaryExpression' && n.operator === '!' && n.argument.type === 'Identifier' && kind.has(n.argument.name)) {
      // 2026-12-03 修正：原注释写「能进 kind 的都不是 let / var」——不成立。state.js 的
      // 可变状态槽是 `let _hgFlow;` + 文件尾 `export { _hgFlow }` + `set__hgFlow()` 写入口，
      // 经尾部导出列表进 kind 时 kind 就是 'let'。这类 `!_hgFlow` 是真判空（初始化前
      // 确实是 undefined），删了会从「静默跳过」变成 TypeError。只有 const 才是恒有定义。
      name = n.argument.name; form = '!X'; dead = kind.get(name) === 'const';
    }
    if (dead) out.push({ file, line: n.loc.start.line, form, name, kind: kind.get(name) });
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'range') continue;
      const v = n[k];
      if (Array.isArray(v)) v.forEach((c) => w(c, n)); else if (v && v.type) w(v, n);
    }
  })(ast, null);
}
out.sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line);
const byFile = {};
for (const o of out) byFile[o.file] = (byFile[o.file] || 0) + 1;
const check = process.argv.includes('--check');
const showAll = process.argv.includes('--all') || (check && out.length > 0);
if (process.argv.includes('--json')) {
  process.stdout.write(JSON.stringify(out));
} else {
  const mode = check ? (out.length ? 'FAIL' : 'PASS') : '列出模式';
  console.log(`恒真的 import 守卫 ${out.length} 处，${Object.keys(byFile).length} 个文件（${mode}）`);
  for (const [f, n] of Object.entries(byFile).sort((a, b) => b[1] - a[1])) console.log(`  ${String(n).padStart(3)}  ${f}`);
  if (showAll) for (const o of out) console.log(`    ${o.file}:${o.line}  ${o.form}  ${o.name}  (${o.kind})`);
}
if (check && out.length > 0) process.exit(1);
