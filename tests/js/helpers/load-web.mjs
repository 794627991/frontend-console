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

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const WEB = pathToFileURL(path.join(ROOT, 'web', 'js')).href + '/';

registerHooks({
  load(url, context, nextLoad) {
    if (url.startsWith(WEB) && url.endsWith('.js') && !url.includes('/vendor/')) {
      return {
        format: 'module',
        source: fs.readFileSync(fileURLToPath(url), 'utf8'),
        shortCircuit: true,
      };
    }
    return nextLoad(url, context);
  },
});

/** 加载 web/js 下的模块：`await web('core/drag.js')`。 */
export const web = (rel) => import(pathToFileURL(path.join(ROOT, 'web', 'js', rel)).href);

/** 把一段源码当模块加载（变异对照用：改坏的那一份不能落盘，也不能改真实文件）。
 *  只适用于没有相对 import 的模块——有依赖的模块，变异时把 import 行换成从
 *  globalThis 取（见各测试文件里的做法）。 */
export const loadSource = (src) => import('data:text/javascript;base64,' + Buffer.from(src, 'utf8').toString('base64'));

export const projectRoot = ROOT;
