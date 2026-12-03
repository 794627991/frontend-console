// ESLint 配置（a644 / a647 迁入 tools/js-tooling/）
//
// 目标：**只开低争议的「真缺陷」规则**，不碰格式类规则（引号/缩进/分号），
// 那会把 4 万行代码淹没成几万条噪音，真问题反而看不见。
//
// 全盘模块化阶段 3 之后（2026-12-03）：web/js/** 全部是真 ES module（单入口
// web/js/main.js，index.html 只引它），跨文件引用一律静态 import / export，
// window 挂载名已不存在——所以不再读 app-globals.json（那份清单的职责已被
// import 取代），`no-undef` 对全部模块真实生效：漏写 import、名字拼错、
// 引用了不存在的导出，在这里直接是 error。
//
// 留守传统 script 的只有两个，单列在下面：workerbase（fetch 重写基座，必须在
// head 里最先同步执行）、v4proto（浏览器 / Node 双环境，tests/test_v4proto.py
// 以 CJS 直接运行）。
//
// 用法（在项目根执行）：
//   node tools/js-tooling/run.mjs lint           # 扫前端
//   node tools/js-tooling/run.mjs lint:baseline  # 落 JSON 基线
//   node tools/js-tooling/run.mjs test           # node 单元测试
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import globals from 'globals';

const HERE = path.dirname(fileURLToPath(import.meta.url));

// 工程代码会裸引用、但不由任何模块定义的全局。`no-undef` 生效后它们必须在这里
// 点名——**只许放页面级 / 宿主注入 / vendor 的全局**，不许放工程自己的名字：
// 工程名一律走 import。分析器（analyze-modules.mjs）经具名导出读同一份名单：
// 与模块导出名撞车的条目会被拦（externalShadow），没被任何模块引用的条目会列出来
// 提醒清理（externalUnused）——所以这份名单要与实际引用保持一致。
const EXTERNAL = {
  // process 是 xlsx-engine 的 dist 残留 process.env.NODE_ENV 而放的替身
  // （内联 window.process）；v4proto.js 在 Node 侧直接运行时则是内建
  process: 'readonly',
  // v4proto.js 是浏览器 / Node 双环境模块：浏览器侧按 ESM 解析，靠 typeof 探测
  // Node 的 module（它写的是 module.exports，没有裸引用 exports）；Node 侧
  // （tests/test_v4proto.py 以 CJS 运行）真用
  module: 'writable',
  // 壳注入：electron/preload.js 的 pywebview 兼容层。fcShell 同样是壳注入，
  // 但已收口到 web/js/core/shell.js——业务代码不再裸引用它
  pywebview: 'readonly',
  // AMD loader（monaco-bridge.js 经 loader.js 懒加载 monaco）
  require: 'readonly',
  // vendor UMD 包挂在 window 上的全局（index.html 里的同步 classic 标签）
  EditorJS: 'readonly', Header: 'readonly', EditorjsList: 'readonly', Checklist: 'readonly', Table: 'readonly',
  ImageTool: 'readonly', Quote: 'readonly', CodeTool: 'readonly', Delimiter: 'readonly',
  Terminal: 'readonly', FitAddon: 'readonly', SearchAddon: 'readonly', WebLinksAddon: 'readonly', WebglAddon: 'readonly',
  hljs: 'readonly', monaco: 'readonly', JSZip: 'readonly', docx: 'readonly', pdfjsLib: 'readonly',
  DocsAPI: 'readonly', intelHexParse: 'readonly',
};

const RULES = {
  // ---- 真缺陷类（默认 error）----
  'no-undef': 'error',            // 引用了不存在的名字（拼错 / 漏写 import / 导出名不对）
  'no-dupe-keys': 'error',        // 对象字面量重复键（后者静默覆盖前者）
  'no-dupe-args': 'error',        // 函数重复形参
  'no-dupe-class-members': 'error',
  'no-duplicate-case': 'error',
  'no-unreachable': 'error',      // return/throw 之后永远执行不到的代码
  'no-cond-assign': ['error', 'except-parens'],  // if (x = y) 手误
  'no-self-compare': 'error',     // x === x
  'no-constant-condition': ['error', { checkLoops: false }],
  'no-func-assign': 'error',      // 有意 monkey-patch 用行内注释豁免
  'no-obj-calls': 'error',        // Math() / JSON() 当函数调
  'no-sparse-arrays': 'error',
  'no-unsafe-negation': 'error',  // !key in obj
  'valid-typeof': 'error',
  'use-isnan': 'error',
  // import 绑定只读：对它赋值 / 自增在运行期抛 TypeError（全盘模块化阶段 3 起
  // 跨文件共享的可变状态一律经定义方的 set_xxx 写入口；分析器的 importWrites
  // 是同一条检查的守卫形态）
  'no-import-assign': 'error',

  // ---- 未用变量（默认 warn：存量必然多，先观察）----
  'no-unused-vars': ['warn', {
    args: 'after-used',           // 只报最后一个使用之后的未用形参
    varsIgnorePattern: '^_',
    argsIgnorePattern: '^_',
    caughtErrors: 'none',         // catch(e) 不用很常见，不报
  }],
};

// 留守传统 script 的文件：不转 module
const CLASSIC = ['web/js/workerbase.js', 'web/js/harness/v4proto.js'];

export { EXTERNAL };

export default [
  {
    files: ['web/js/**/*.js'],
    ignores: CLASSIC,
    languageOptions: {
      ecmaVersion: 2023,
      sourceType: 'module',
      globals: { ...globals.browser, ...globals.es2021, ...EXTERNAL },
    },
    rules: RULES,
  },
  {
    files: CLASSIC,
    languageOptions: {
      ecmaVersion: 2023,
      sourceType: 'script',
      // v4proto 是双环境模块：Node 侧有 module / exports
      globals: { ...globals.browser, ...globals.es2021, ...EXTERNAL, module: 'writable', exports: 'writable' },
    },
    rules: RULES,
  },
  {
    // node 侧脚本与测试
    files: ['tests/js/**/*.{js,mjs}', 'tools/**/*.mjs'],
    languageOptions: {
      ecmaVersion: 2023,
      sourceType: 'module',
      globals: { ...globals.node },
    },
  },
];
