// 把工程的前端模块（web/js 下的真 ES 模块）直接加载进测试：不剪源码、不改源码。
//
// web/js 的 .js 旁边没有 package.json，Node 默认按 CommonJS 解析它们；这里用模块钩子把
// 这一个目录按 ES 模块加载，模块之间的相对 import 照常解析。能这样加载的模块不许在
// 顶层碰 document / window（它们在函数里取全局）——还碰不了的，先把要测的那段逻辑搬出
// 来成独立的小函数再测（AGENTS.md「函数长度」第三条的做法）。
//
// 钩子是进程级的：node --test 每个测试文件一个进程，互不影响。
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { BARE, isBare } from '../../../tools/web-build/bare-names.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const WEB = pathToFileURL(path.join(ROOT, 'web', 'js')).href + '/';
const STUBS = new Map();   // web/js 下的绝对路径 → 替身源码

registerHooks({
  resolve(spec, context, nextResolve) {
    // 登记过的裸名（React 等）：页面上由 importmap 指到 vendor，这里指到同一份文件
    if (isBare(spec)) return { url: pathToFileURL(path.join(ROOT, BARE[spec].slice(1))).href, shortCircuit: true };
    return nextResolve(spec, context);
  },
  load(url, context, nextLoad) {
    if (url.startsWith(WEB) && url.endsWith('.js') && !url.includes('/vendor/')) {
      const stub = STUBS.get(fileURLToPath(url));
      return {
        format: 'module',
        source: stub !== undefined ? stub : fs.readFileSync(fileURLToPath(url), 'utf8'),
        shortCircuit: true,
      };
    }
    return nextLoad(url, context);
  },
});

/** 加载 web/js 下的模块：`await web('core/drag.js')`。 */
export const web = (rel) => import(pathToFileURL(path.join(ROOT, 'web', 'js', rel)).href);

/** 把 web/js 下的某个模块换成替身（只影响本测试进程、不落盘）：被测模块照常 import 它。
 *  给被测模块依赖的、顶层碰界面的模块用（如 core/util.js）——替身只写被用到的那几个导出。
 *  要在加载被测模块之前调；同一个模块加载过一次之后换不掉了（拿到的是缓存）。 */
export const stubWeb = (rel, source) => { STUBS.set(path.join(ROOT, 'web', 'js', rel), source); };

/** 把一段源码当模块加载（变异对照用：改坏的那一份不能落盘，也不能改真实文件）。
 *  rel 是这段源码在 web/js 下的位置（如 'harness/hgpoll.js'）：给了就把源码里的相对
 *  import 按那里的真文件解析（静态 import、副作用 import、动态 import 的字面量、from 再导出），
 *  带依赖的模块也能原样变异；不给则只适用于没有相对 import 的模块。
 *  同样的源码落在同一个地址上：第二次加载拿到的是缓存，import 即执行的那种模块不会
 *  重新执行——要在多个用例里各跑一遍，给每份源码缀一个不同的尾注。 */
export const loadSource = (src, rel) => {
  let code = src;
  if (rel) {
    const base = pathToFileURL(path.join(ROOT, 'web', 'js', rel)).href;
    code = src.replace(/(\bfrom\s*|\bimport\s*\(?\s*)(['"])(\.{1,2}\/[^'"]+)\2/g,
                       (_m, head, q, spec) => head + q + new URL(spec, base).href + q);
  }
  return import('data:text/javascript;base64,' + Buffer.from(code, 'utf8').toString('base64'));
};

export const projectRoot = ROOT;
