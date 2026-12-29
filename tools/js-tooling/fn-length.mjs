// 量每个函数有多少行。守卫 tests/test_function_length.py 调它，不接进 run.mjs。
//
// 用法：node tools/js-tooling/fn-length.mjs [--root <工程根>] [--json]
//   扫 <工程根>/web/js（不含 vendor）与 <工程根>/electron 下的 .js、.jsx、.cjs、.mjs，以及 <工程根>/src 下的
//   .js / .cjs / .mjs（随包的 node 脚本，如 AI 浏览器的脚本运行器）。工程根默认是本工程，也认
//   FC_FE_ROOT（守卫的变异自检拿它指沙箱副本）。
//   写 JSX 的模块源在 .jsx，同名 .js 是转译产物——产物里的注释被剥掉，同一个函数量出来比源短几十行。
//   量的是 .jsx 源；首行带转译产物标记的 .js 不量（同一个函数不计两遍，量的也不能是剥了注释的那一份）。
//   src 下的脚本按 CommonJS 解析：那底下没有 package.json，.js 就是 CommonJS。
//   .cjs 一律按脚本、.mjs 一律按模块，放在哪个目录都一样；扩展名的口径三个目录一致，谁往 web/js 或 electron 里
//   放一个 node 脚本，也逃不出扫描面。
//   输出 { files, fileCounts: {目录: 文件数}, functions, result }；result 是 {文件: {函数: 行数}}：
//   函数名带父链（外层/内层），同一个外层里同名的加序号。fileCounts 按根目录分着数、不在的
//   目录记 0：守卫的空转对照据此认出「目录整个搬走了」。src 那一项记作 src(js)——守卫把两边的文件数
//   并在一张表里做空转对照，重名会把 Python 那边 src 的数盖掉。
// 行数 = 函数首行到末行（含注释与空行，与语法检查类工具的默认口径一致）。
// 解析不了的文件直接报错退出：静默跳过等于那个文件不设防。
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const espree = require('espree');
const HERE = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const arg = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : null;
};
const ROOT = path.resolve(arg('--root') || process.env.FC_FE_ROOT
  || path.join(HERE, '..', '..'));
// [目录, fileCounts 里的名字, 收的扩展名, 是不是按 ESM 解析]；.cjs 一律按脚本、.mjs 一律按 ESM
const EXT = ['.js', '.jsx', '.cjs', '.mjs'];
const DIRS = [
  ['web/js', 'web/js', EXT, true],
  ['electron', 'electron', EXT, true],
  ['src', 'src(js)', ['.js', '.cjs', '.mjs'], false],
];
const SKIP = new Set(['vendor', 'node_modules', '__pycache__']);
// 转译产物首行的标记，与 tools/web-build/build.mjs 写进产物的是同一串：那边改了这边要跟着改
const BUILD_MARK = '// 转译产物：源是同目录的 ';

function walk(dir, exts, out) {
  if (!fs.existsSync(dir)) return out;
  for (const n of fs.readdirSync(dir, { withFileTypes: true })) {
    if (n.isDirectory()) {
      if (!SKIP.has(n.name) && !n.name.startsWith('.')) walk(path.join(dir, n.name), exts, out);
    } else if (exts.some((e) => n.name.endsWith(e))) out.push(path.join(dir, n.name));
  }
  return out;
}

const FN = new Set(['FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression']);
const isFn = (n) => FN.has(n.type);

// 挂载链拼全：X.prototype.y、obj['k-z']。拼不出来（动态下标、调用结果）返回 null
function chainOf(e) {
  if (!e) return null;
  if (e.type === 'Identifier') return e.name;
  if (e.type === 'ThisExpression') return 'this';
  if (e.type === 'MemberExpression') {
    const base = chainOf(e.object);
    const prop = e.property.type === 'Identifier' ? e.property.name
      : (e.property.type === 'Literal' ? String(e.property.value) : null);
    return base && prop ? base + '.' + prop : null;
  }
  return null;
}

// 没有名字的函数看它挂在谁身上：const f = …、{ onX() {} }、X.prototype.y = …
function nameOf(node, parent) {
  if (node.id && node.id.name) return node.id.name;
  if (!parent) return '(匿名)';
  if (parent.type === 'VariableDeclarator' && parent.id.type === 'Identifier') return parent.id.name;
  if (parent.type === 'Property' || parent.type === 'MethodDefinition') {
    const k = parent.key;
    if (k && (k.type === 'Identifier' || k.type === 'Literal')) return String(k.name ?? k.value);
  }
  if (parent.type === 'AssignmentExpression') return chainOf(parent.left) || '(匿名)';
  if (parent.type === 'ExportDefaultDeclaration') return '(default)';
  return '(匿名)';
}
const isClass = (n) => n.type === 'ClassDeclaration' || n.type === 'ClassExpression';
const classNameOf = (n) => (n.id && n.id.name) || '(匿名类)';

function measure(file, esm) {
  const src = fs.readFileSync(file, 'utf8');
  if (file.endsWith('.js') && src.startsWith(BUILD_MARK)) return {};   // 转译产物：量的是它的 .jsx 源
  const isJsx = file.endsWith('.jsx');
  let ast;
  try {
    ast = espree.parse(src, { ecmaVersion: 2024,
      sourceType: file.endsWith('.cjs') ? 'script' : (esm || file.endsWith('.mjs')) ? 'module' : 'script',
      loc: true, allowHashBang: true, ...(isJsx ? { ecmaFeatures: { jsx: true } } : {}) });
  } catch (e) {
    process.stderr.write('fn-length 读不懂这个文件，不能跳过：' + file + '\n  ' + e.message + '\n');
    process.exit(2);
  }
  const out = {};
  const seen = new Map();      // 同一个父链下的同名函数：第二次起加序号
  const stack = [];            // 父链：外层函数与类的名字（匿名的不带序号，免得前面插一个后面全错位）
  (function visit(node, parent) {
    if (!node || typeof node.type !== 'string') return;
    let pushed = null;
    if (isFn(node)) {
      const name = nameOf(node, parent);
      const trail = stack.concat(name).join('/');
      const k = seen.get(trail) || 0;
      seen.set(trail, k + 1);
      out[k ? trail + '#' + (k + 1) : trail] = node.loc.end.line - node.loc.start.line + 1;
      pushed = name;
    } else if (isClass(node)) {
      pushed = classNameOf(node);
    }
    if (pushed !== null) stack.push(pushed);
    for (const p in node) {
      if (p === 'loc') continue;
      const v = node[p];
      if (Array.isArray(v)) v.forEach((c) => visit(c, node));
      else if (v && typeof v.type === 'string') visit(v, node);
    }
    if (pushed !== null) stack.pop();
  })(ast, null);
  return out;
}

const result = {};
const fileCounts = {};
let files = 0;
for (const [d, label, exts, esm] of DIRS) {
  const list = walk(path.join(ROOT, d), exts, []);
  fileCounts[label] = list.length;
  for (const f of list) {
    files++;
    const rel = path.relative(ROOT, f).split(path.sep).join('/');
    const m = measure(f, esm);
    if (Object.keys(m).length) result[rel] = m;
  }
}
const summary = {
  files,
  fileCounts,
  functions: Object.values(result).reduce((n, m) => n + Object.keys(m).length, 0),
  result,
};
process.stdout.write(JSON.stringify(summary));
