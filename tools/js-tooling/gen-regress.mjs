// 生成 web/js/regress.js —— 回归测试的受控入口（全盘模块化阶段 3）。
//
//   node tools/js-tooling/run.mjs regress            写入 web/js/regress.js
//   node tools/js-tooling/run.mjs regress --check    只比对，不一致退出 1（守卫用）
//
// 为什么要有它：全盘模块化后模块导出不再上 window，而 tests/regression 的
// L1/L2/L3 与冷启动探针经 CDP 取界面里的函数（`window.switchTab(...)` 这类）。
// 这里把回归取用的名字显式挂回 window，且只在回归页加载（页面带 ?regression=1
// 时 main.js 动态 import 它）。正常使用的页面不加载——这是模块导出回到 window 的
// 唯一出口（analyze-modules.mjs 的 windowWrites 白名单里只有它）。
//
// 名单不手抄：扫 tests/regression/*.py 对界面函数的**两种取用**——
//   · 字面：`window.X`；
//   · 裸名：classic 时代全局函数就是裸名调的，回归脚本里还留着这种写法
//     （`if(typeof _vcsHistOpen==='function')_vcsHistOpen()`），也有经 Python
//     变量拼接进去的（`"...typeof %s==='function'..." % (fn, fn)`，fn 取自
//     字符串 "_vcsBranchDialog"）。全盘模块化后它们是模块作用域里的名字，回归
//     页上就是 undefined——守卫恒假，用例空转还报 PASS（
//     VCS-7 的「快速开关历史弹窗 ×3 无残留」从来没打开过弹窗）。
// 取「是某个模块的导出名」的那些进名单；裸名取用了**没导出**的模块内函数则
// 直接报错点名（上面那 6 个 VCS 函数第一版就漏在这里）。回归脚本改了取用的
// 名字、或源码改了导出名，重新跑一次生成即可；tests/test_js_tooling.py 用
// --check 钉着「磁盘上的 regress.js 与名单一致」，并拿沙箱副本验证裸名扫描不空转。
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import analyze from './analyze-modules.mjs';

// 工程根：默认按本文件位置推算；守卫的变异自检把它指到沙箱副本（与分析器同一个变量）
const ROOT = process.env.FC_FE_ROOT
  ? path.resolve(process.env.FC_FE_ROOT)
  : path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const OUT = path.join(ROOT, 'web', 'js', 'regress.js');
const CHECK = process.argv.includes('--check');

// 回归脚本取的 window 名里有两个原先是 state.js 的 DOM 引用变量，现在由 domrefs.js 的 nodes 表持有：
// 名单照旧收这两个名字（脚本不改），取值 / 写值落到 nodes 的属性上
const NODE_ALIAS = { _hgFlow: 'flow', _hgInput: 'input' };
const NODE_FILE = 'js/harness/domrefs.js';
const srcOf = (n) => defs.get(n) || (NODE_ALIAS[n] ? NODE_FILE : undefined);

// 导出名 → 定义它的模块（web/js 相对）
const defs = new Map();
for (const [file, info] of Object.entries(analyze.graph)) {
  for (const name of info.exports) if (name !== 'default' && !defs.has(name)) defs.set(name, file);
}
// 顶层声明但没导出的名字 → 所在模块：裸名取用到它 = 取不到
const unexported = new Map();
for (const [file, names] of Object.entries(analyze.topLevelDecls)) {
  if (file === 'js/regress.js') continue;       // 回归入口自己的 LIVE / WRITABLE / REG 不是界面函数
  for (const name of names) if (!defs.has(name)) unexported.set(name, file);
}

// ---- Python 源码里的字符串字面量（回归脚本的 JS 片段都在这里面）----
// 逐字符扫：代码里的 # 到行尾是注释、跳过；引号里的内容原样收集（反斜杠转义
// 按 Python 的读法还原）。只扫字符串，是为了不让 Python 自己的变量名、函数调用
// 撞上工程的顶层声明名。
//
// **docstring 不扫**：文件开头、或 `:` 之后的第一个三引号字符串是模块 / 函数 /
// 类的说明文字——里面写到某个函数名（「extendTabKind('x', …) 的 x 都有…」）
// 不是取用。实锤：给 L0 的一条门禁写了这么句说明，两个注册表函数就
// 混进了回归名单
function pyStrings(src) {
  const out = [];
  const ESC = { n: '\n', t: '\t', r: '\r' };
  let i = 0;
  let last = '';          // 上一个代码字符（不含空白 / 注释 / 字符串前缀）：判断 docstring
  while (i < src.length) {
    const c = src[i];
    if (c === '#') { while (i < src.length && src[i] !== '\n') i++; continue; }
    // 字符串前缀（r / f / b / u 及组合）并进字符串 token，不算代码字符
    if (/[rRbBuUfF]/.test(c) && (src[i + 1] === '"' || src[i + 1] === "'")) { i++; continue; }
    if (c !== '"' && c !== "'") { if (!/\s/.test(c)) last = c; i++; continue; }
    const q3 = src.slice(i, i + 3);
    if (q3 === '"""' || q3 === "'''") {
      const end = src.indexOf(q3, i + 3);
      const isDoc = last === '' || last === ':';
      if (!isDoc) out.push(end < 0 ? src.slice(i + 3) : src.slice(i + 3, end));
      i = end < 0 ? src.length : end + 3;
      last = ')';
      continue;
    }
    let j = i + 1, s = '';
    while (j < src.length && src[j] !== c && src[j] !== '\n') {
      if (src[j] === '\\' && j + 1 < src.length) { s += ESC[src[j + 1]] || src[j + 1]; j += 2; continue; }
      s += src[j]; j++;
    }
    out.push(s);
    i = j + 1;
    last = ')';
  }
  return out;
}

// ---- 裸名取用的四种形态 ----
// 强形态一定出现在 JS 里：调用与 typeof。
// 弱形态对全小写的名字只提示不进名单——回归脚本把页面求值结果按键名取值
// （`x.get("open")`、`x["kind"] == "shell"`）、注释里写文件路径（core/shell.js），
// 这些 Python 字符串撞上工程的全小写短名（open / shell / state）不是取用；而
// 工程的界面函数名基本都带下划线或大写字母（_vcsHistOpen / renderHistLine），对它们
// 弱形态一样算数；个别全小写的短名（el / ico）撞上了就登记。新增的弱命中会在 stderr 提示，
// 确认是误撞后登记进 BARE_IGNORE。
const BARE_CALL = /(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(/g;      // foo(          前面不是 . ：不是属性访问
const BARE_TYPE = /\btypeof\s+([A-Za-z_$][\w$]*)/g;             // typeof foo
const BARE_PROP = /(?<![\w$.])([A-Za-z_$][\w$]*)\s*\./g;        // foo.bar       对象型导出（_HG.flowEl）
const FILE_EXT = /^\s*(?:js|mjs|cjs|css|py|html?|json|md|txt|exe|bat|nsh|png|jpe?g|svg|docx|xlsx|pptx|pdf|log|ini|cfg|spec|map|ts)\b/i;   // foo.js：文件路径，不是取用
const PURE_NAME = /^\s*([A-Za-z_$][\w$]*)\s*$/;                 // 整个字符串就是一个名字（拼接进 JS 的）
const BARE_IGNORE = new Map([
  ['shell', 'test_l2_files.py 的连接种类 "shell"；注释里的 core/shell.js 路径'],
  ['state', 'style_snapshot.py 的字典键 "state"'],
  ['open', 'test_l2_extra.py / test_l2_vcs.py 的字典键 "open"'],
  ['root', 'test_l2_vcs.py 的字典键 "root"'],
  ['sid', 'test_l3_harness.py 的字典键 "sid"'],
  ['el', 'test_l3_harness.py 内嵌脚本里自己声明的局部变量 el（输入框）；与 flow/kit.js 导出的同名建元素函数无关'],
]);

const regDir = path.join(ROOT, 'tests', 'regression');
const used = new Set();            // 进名单的名字
const missing = new Map();         // 裸名取用了没导出的函数 → [取用位置]
const weakHits = new Map();        // 全小写名字的弱形态命中（没登记进 BARE_IGNORE 的）
const note = (m, k, where) => { if (!m.has(k)) m.set(k, new Set()); m.get(k).add(where); };
const take = (name, file, strong) => {
  if (!defs.has(name) && !unexported.has(name) && !NODE_ALIAS[name]) return;
  if (!strong && !/[A-Z_]/.test(name)) {
    if (!BARE_IGNORE.has(name)) note(weakHits, name, file);
    return;
  }
  if (defs.has(name) || NODE_ALIAS[name]) used.add(name);
  else note(missing, name, file);
};
const scan = (s, re, file, strong, skip) => {
  re.lastIndex = 0;
  for (let m; (m = re.exec(s));) {
    if (skip && skip(m, s)) continue;
    take(m[1], file, strong);
  }
};

for (const file of fs.readdirSync(regDir).sort()) {
  if (!file.endsWith('.py')) continue;
  const src = fs.readFileSync(path.join(regDir, file), 'utf8');
  // 模块 docstring 里声明「已失效」的脚本不再取用任何名字（如 render_audit.py：
  // 它的 window.renderAsst 赋值包装对 ES module 不起作用，运行即退出）
  const docEnd = src.indexOf('"""', src.indexOf('"""') + 3);
  if (docEnd > 0 && /已失效/.test(src.slice(0, docEnd))) continue;
  // `window.X` 字面同样只在字符串字面量里找（实锤：给冷启动探针的函数
  // docstring 写了一句「`window.tabs` 就是带 id 的元素」，tabs 混进了回归名单——
  // 原来这一形态是对整份源码做正则，docstring 与 # 注释都算）
  for (const s of pyStrings(src)) {
    for (const m of s.matchAll(/\bwindow\.([A-Za-z_$][\w$]*)/g)) if (defs.has(m[1]) || NODE_ALIAS[m[1]]) used.add(m[1]);
    scan(s, BARE_CALL, file, true);
    scan(s, BARE_TYPE, file, true);
    scan(s, BARE_PROP, file, false, (m, t) => FILE_EXT.test(t.slice(m.index + m[0].length)));
    const pure = PURE_NAME.exec(s);
    if (pure) take(pure[1], file, false);
  }
}
const names = [...used].sort();
if (names.length < 20) {
  console.error(`回归名单只有 ${names.length} 个名字——tests/regression 的取用扫描或模块导出表可能坏了`);
  process.exit(1);
}
if (missing.size) {
  console.error('回归脚本裸名取用了没导出的模块内函数——回归页上它们是 undefined，用例会空转：');
  for (const [name, where] of missing) console.error(`  ${name}   （${unexported.get(name)} 的模块内函数；取用于 ${[...where].join(' ')}）`);
  console.error('修法：在该模块把它 export（名单会自动带上），或把回归脚本改成经 window.<名单里的名字> 取用，然后重新生成。');
  process.exit(1);
}
if (weakHits.size) {
  console.error('[regress] 回归脚本的字符串里有全小写名字撞上工程的顶层声明（多半是 Python 字典键 / 文件路径，'
    + '没进名单；若真是界面函数的取用，把它 export 后在 BARE_IGNORE 之外另行处理；若是误撞，登记进 gen-regress.mjs 的 BARE_IGNORE）：');
  for (const [name, where] of weakHits) console.error(`  ${name}   （${(defs.get(name) || unexported.get(name))}；${[...where].join(' ')}）`);
}

const rel = (f) => './' + path.relative(path.join(ROOT, 'web', 'js'), path.join(ROOT, 'web', f)).split(path.sep).join('/');
const byFile = new Map();
for (const n of names) (byFile.get(srcOf(n)) || byFile.set(srcOf(n), []).get(srcOf(n))).push(n);
const setters = names.filter((n) => defs.has(`set_${n}`));

const L = [];
L.push('// web/js/regress.js —— 回归测试的受控入口（全盘模块化阶段 3）');
L.push('//');
L.push('// **生成物**：node tools/js-tooling/run.mjs regress（名单 = tests/regression/*.py 里');
L.push('// 对界面函数的取用——`window.X` 字面与裸名——∩ 模块导出名）。不要手改；改了回归');
L.push('// 脚本的取用或源码的导出名，重新生成。tests/test_js_tooling.py 用 --check 钉着它与');
L.push('// 名单一致。');
L.push('//');
L.push('// 全盘模块化后模块导出不再上 window，这里把回归取用的名字显式挂回去。');
L.push('// 只在回归页加载：页面带 ?regression=1 时 index.html 内联脚本置');
L.push('// window.__FC_REGRESSION，main.js 据此动态 import 本文件。正常使用的页面');
L.push('// 不加载——这是模块导出回到 window 的唯一出口。');
L.push('//');
L.push('// 取值一律走 getter：import 进来的是 live binding，{ X } 这种对象字面量会在');
L.push('// 本文件求值时把值凝固住（随后会被 set_xxx 改写的状态就取不到');
L.push('// 当前值）。原来是存取器 / 全局 let 的名字再配 setter，写入经定义方的 set_xxx。');
for (const [f, ns] of [...byFile].sort()) {
  const imp = [...new Set(ns.map((n) => (NODE_ALIAS[n] ? 'nodes' : n)))];
  L.push(`import { ${imp.join(', ')} } from '${rel(f)}';`);
  const st = ns.filter((n) => setters.includes(n)).map((n) => `set_${n}`);
  if (st.length) L.push(`import { ${st.join(', ')} } from '${rel(defs.get(st[0]))}';`);
}
L.push('');
L.push('const LIVE = [');
for (const n of names) L.push(`  '${n}',`);
L.push('];');
L.push('// 原来可写（存取器 / 全局 let）的名字：setter 转给定义方的写入口。这些名字是');
L.push('// **惰性状态**（面板构建后才有值）——冷启动探针对它们只核属性存在，不核取值');
L.push('const WRITABLE = {');
for (const n of setters) L.push(`  ${n}: set_${n},`);
L.push('};');
L.push('');
L.push('// REG 对象：必须能按名字取到各 import 绑定的当前值——用 getter 映射');
L.push('const REG = {');
for (const n of names) L.push(NODE_ALIAS[n] ? `  ${n}: () => nodes.${NODE_ALIAS[n]},` : `  ${n}: () => ${n},`);
L.push('};');
L.push('');
L.push('for (const name of LIVE) {');
L.push('  const w = WRITABLE[name];');
L.push('  Object.defineProperty(window, name, {');
L.push('    configurable: true,');
L.push('    get: () => REG[name](),');
L.push('    set: w ? (v) => w(v) : undefined,');
L.push('  });');
L.push('}');
L.push('// 就绪标志：探针与回归脚本等它，不再靠轮询某个 window.X 是否出现');
L.push('window.__FC_REGRESS_READY__ = true;');
const body = L.join('\n') + '\n';

if (CHECK) {
  const cur = fs.existsSync(OUT) ? fs.readFileSync(OUT, 'utf8') : '';
  if (cur.replace(/\r\n/g, '\n') !== body) {
    console.error('web/js/regress.js 与回归名单不一致（回归脚本改了取用 / 源码改了导出名）。'
      + `运行 node tools/js-tooling/run.mjs regress 重新生成。名单 ${names.length} 个：${names.join(' ')}`);
    process.exit(1);
  }
  console.log(`regress.js 与名单一致：${names.length} 个名字，可写 ${setters.length} 个`);
} else {
  fs.writeFileSync(OUT, body);
  console.log(`regress.js：${names.length} 个名字，${byFile.size} 个来源模块，可写 ${setters.length} 个`);
}
