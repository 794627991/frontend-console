// 会话流用到的第三方库怎么进 vendor：React、react-dom、@tanstack/react-virtual。
//
// 工程没有前端构建链，页面直接 import vendor 下的 ES module。前两个库的 npm 包是 CommonJS，浏览器不能直接用，
// 所以在这里下载、核对校验值、用 esbuild 打成 ESM 文件写进 vendor。包名、版本、sha512、镜像源、留成裸名的依赖
// 都登记在 vendor-spec.mjs（那一层只有数据与纯函数，守卫也读它）。同一个 esbuild 版本下重新生成的结果逐字节一致。
//
// esbuild 从 esbuild.mjs 取（先用进仓库的那份，再用 npm 装的）；下载与解包那一段进仓库的转译器也用，在 esbuild-vendor.mjs。
//
// 打包方式（动之前先读）：
//  - 入口一律是 ES module：CommonJS 入口会被转译器包成惰性执行的函数，里面的 require 出不来。
//  - 具名导出是从包的生产版文件里抓 exports.xxx 抓出来的，入口显式转出。
//  - React 必须单实例：react-dom 内部 require("react") 这一段，经一个 ES module 写的垫片落到顶层的
//    `import * as R from "react"` 上，react 留成裸名，由页面的 importmap 指到 vendor/react/react.js（表在 bare-names.mjs）。
//
// 下载物是外来数据：每个包解在自己的目录里（工程内 .temp，不入库），本脚本不放进去，只把路径当参数交给 esbuild。
//
// 用法：node tools/web-build/vendor.mjs            生成 vendor
//       node tools/web-build/vendor.mjs --check    只比对，不一致就非零退出
//
// 生成那一段是导出的（buildVendor）：产物与许可证写不写由 write 定，下载与打包可换成不联网的替身——守卫靠它在
// 沙箱副本上证明「只比对」确实不写盘，不真下载。
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { EXTERNAL, OUTS, PKGS, actions, banner, packArgs, packFile } from './vendor-spec.mjs';
import { loadEsbuild } from './esbuild.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
export const WORK = path.join(ROOT, '.temp', 'web-vendor-work');

/** 解了包的库在 work/node_modules/<包名>（带作用域的占两级）。 */
export function pkgDir(work, name) {
  return path.join(work, 'node_modules', ...name.split('/'));
}

/** 下载（下过且校验过的不再下）、核对校验值、解包。table 是下载表（默认是会话流那几个库的）；进仓库的转译器传它自己的那一张。 */
export function fetchPkg(name, work, table = PKGS) {
  const [ver, want] = table[name];
  const dir = pkgDir(work, name);
  const stamp = path.join(dir, '.fc-sha512');
  if (fs.existsSync(stamp) && fs.readFileSync(stamp, 'utf8') === want) return;      // 下过、校验过
  const tgzDir = path.join(work, 'tgz');
  fs.mkdirSync(tgzDir, { recursive: true });
  const tgz = path.join(tgzDir, packFile(name, ver));
  if (!fs.existsSync(tgz)) {
    // 经 npm 下载，不另开网络栈；源钉在镜像上（见 vendor-spec 的 packArgs）
    const npmCli = path.join(path.dirname(process.execPath), 'node_modules', 'npm', 'bin', 'npm-cli.js');
    execFileSync(process.execPath, packArgs(npmCli, name, ver, tgzDir), { cwd: ROOT, stdio: ['ignore', 'ignore', 'inherit'] });
  }
  const got = 'sha512-' + createHash('sha512').update(fs.readFileSync(tgz)).digest('base64');
  if (got !== want) throw new Error(`${name}@${ver} 的校验值不对：npm 登记 ${want}，下载到的是 ${got}`);
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(dir, { recursive: true });
  // 在工作目录里用相对路径解包：带盘符的路径里的冒号会被 tar 当成「远程主机」
  const rel = (p) => path.relative(work, p).split(path.sep).join('/');
  execFileSync('tar', ['-xzf', rel(tgz), '-C', rel(dir), '--strip-components=1'], { cwd: work, stdio: 'inherit' });
  fs.writeFileSync(stamp, want);
}

/** CommonJS 文件对外导出的名字：exports.xxx = … */
function exportedNames(file) {
  const s = fs.readFileSync(file, 'utf8');
  return [...new Set([...s.matchAll(/\bexports\.([A-Za-z0-9_$]+)\s*=/g)].map((m) => m[1]))].sort();
}

/** 包内对这两个裸名的 require 都经垫片落到顶层 import 上；垫片自己那条 import 留成裸名。
 *  react-dom 的挂载与渲染两个文件内部还会 require 主入口 react-dom，所以它也要一份垫片。 */
const shimsIn = (entryDir) => ({
  'react': path.join(entryDir, 'react-shim.mjs'),
  'react-dom': path.join(entryDir, 'react-dom-shim.mjs'),
});
const shimPluginFor = (shims) => ({
  name: 'bare-via-shim',
  setup(build) {
    for (const [bare, shim] of Object.entries(shims)) {
      build.onResolve({ filter: bare === 'react' ? /^react$/ : /^react-dom$/ }, (args) => (args.importer === shim
        ? { path: bare, external: true }
        : { path: shim }));
    }
  },
});

/** 把一个出口的源文件打成一份 ESM 文本（中间文件都写在 work 里）。 */
async function emit(o, work) {
  const esbuild = await loadEsbuild();
  const pkg = pkgDir(work, o.pkg);
  const entryDir = path.join(work, 'entry');
  const shims = shimsIn(entryDir);
  for (const [bare, shim] of Object.entries(shims)) {
    fs.writeFileSync(shim, `import * as M from ${JSON.stringify(bare)};\nexport default M;\nexport * from ${JSON.stringify(bare)};\n`);
  }
  const srcs = [].concat(o.src).map((s) => path.join(pkg, s));
  let entry = srcs[0];
  if (!o.esm) {
    const seen = new Set();
    const lines = [];
    for (const f of srcs) {                     // 几个文件里重名的导出只认第一个
      const ns = exportedNames(f).filter((n) => !seen.has(n) && seen.add(n));
      if (!ns.length) throw new Error(`${o.pkg}/${path.relative(pkg, f)} 里没抓到 exports.xxx，入口写不出来`);
      lines.push(`export { ${ns.join(', ')} } from "${path.relative(entryDir, f).split(path.sep).join('/')}";\n`);
    }
    entry = path.join(entryDir, path.basename(o.out, '.js') + '.mjs');
    fs.writeFileSync(entry, lines.join(''));
  }
  const { outputFiles } = await esbuild.build({
    absWorkingDir: work,
    entryPoints: [entry],
    bundle: true, format: 'esm', platform: 'browser', target: 'es2024', minify: true, legalComments: 'none',
    external: EXTERNAL, plugins: [shimPluginFor(shims)],
    define: { 'process.env.NODE_ENV': '"production"' },
    write: false, logLevel: 'silent',
  });
  return outputFiles[0].text;
}

/**
 * 生成或比对 vendor，返回 { bad, fixed, rows }。write 为假是只比对：产物与许可证都不写，缺的、内容不同的报出来
 * （bad 是处数）；写模式把它们补齐（fixed 是补的处数，补齐不算失败）。fetch 与 make 可换——守卫在沙箱副本上
 * 给不联网、不打包的替身。
 * rows 每个出口一项：out、what、kb、same（产物在且与重新生成的结果一致）、licMissing。 */
export async function buildVendor({ root = ROOT, work = WORK, write = false, fetch = fetchPkg, make = emit } = {}) {
  fs.mkdirSync(path.join(work, 'entry'), { recursive: true });
  for (const name of Object.keys(PKGS)) fetch(name, work);
  const rows = [];
  let bad = 0, fixed = 0;
  for (const o of OUTS) {
    const want = banner(o, await make(o, work));
    const file = path.join(root, o.out);
    const same = fs.existsSync(file) && fs.readFileSync(file, 'utf8') === want;
    const lic = path.join(path.dirname(file), 'LICENSE');
    const src = path.join(pkgDir(work, o.pkg), 'LICENSE');
    const a = actions({ write, same, licMissing: fs.existsSync(src) && !fs.existsSync(lic) });
    if (a.write) {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.writeFileSync(file, want);
    }
    if (a.copyLic) {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.copyFileSync(src, lic);
    }
    const found = (a.unequal ? 1 : 0) + (a.licMissing ? 1 : 0);
    if (write) fixed += found;
    else bad += found;
    rows.push({ out: o.out, what: o.what, kb: Math.round(Buffer.byteLength(want) / 1024), same, licMissing: a.licMissing });
  }
  return { bad, fixed, rows };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const check = process.argv.includes('--check');
  const { bad, fixed, rows } = await buildVendor({ write: !check });
  for (const r of rows) {
    console.log(`${r.same ? '一致' : check ? '缺失或不一致' : '写出'}  ${r.out}  (${r.kb} KB)  ${r.what}`);
    if (r.licMissing) console.error(`许可证缺失：${path.join(path.dirname(r.out), 'LICENSE')}`);
  }
  if (bad) {
    console.error(`${bad} 处与重新生成的结果不一致（产物或许可证缺失、内容不同）：跑 node tools/web-build/vendor.mjs`);
    process.exit(1);
  }
  console.log(check ? 'vendor 与重新生成的结果一致' : `vendor 已生成（补齐 ${fixed} 处）`);
}
