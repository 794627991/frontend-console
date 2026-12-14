// JSX 转译与 vendor 的守卫探针（tests/test_web_build.py 起它）：对一份工程根只读地查五样，结果打成 JSON 给守卫——
//   1. .jsx 的转译产物与源一致（tools/web-build/build.mjs 的 compileJsx，不写盘）；
//   2. 页面的 importmap（web/index.html）里，裸名清单（tools/web-build/bare-names.mjs）登记的每一条都在、路径相同
//      （importmap 里表外的条目不算：xlsx-engine 那条不走模块加载器）；
//   3. 清单指到的 vendor 文件都在、首行是生成标记；
//   4. vendor 的三张表互相咬合（tools/web-build/vendor-spec.mjs 的 specProblems）：裸名表、留成裸名的依赖表、
//      产物里实际留下的裸 import。另把 npm 下载的参数与生成脚本的源码带出去（下载源钉在镜像上、脚本调的就是这组参数）；
//   5. 进仓库的转译器（vendor-spec.mjs 的 esbuildProblems）：登记的每个文件都在、校验值与登记一致；登记表一并带出去。
// 裸名清单、vendor 的规格与生成脚本从被查的那一份里取（变异自检在沙箱副本里改它们）；转译器从这个脚本所在的工程里取
// （取法在 tools/web-build/esbuild.mjs：先用进仓库的那份，沙箱副本里既没有它也没有 node_modules）。被查的是传进来的那一份，
// 结果里自报它的根。
//
// 另一个模式做「只比对不写盘」的沙箱实验：node tests/helpers/web_build_probe.mjs --write-check <空目录> [工程根]
//   在那个目录里搭一个假的工程根与工作目录，下载与打包换成替身（不联网、不起 esbuild），对被查那一份的生成脚本
//   先按只比对跑两遍、再按写模式跑两遍，报告每一遍前后假工程根里的目录树变没变、最后写出了哪些文件。
// 用法：node tests/helpers/web_build_probe.mjs <工程根>
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HOME = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const WRITE_CHECK = process.argv[2] === '--write-check';
// 实验模式：--write-check <空目录> [工程根]；被查的工程根不给就是这个脚本所在的工程
const root = path.resolve(WRITE_CHECK ? (process.argv[4] || HOME) : (process.argv[2] || HOME));
const fromRoot = (rel) => import(pathToFileURL(path.join(root, ...rel.split('/'))).href);

if (WRITE_CHECK) {
  const { buildVendor } = await fromRoot('tools/web-build/vendor.mjs');
  const home = path.resolve(process.argv[3]);
  const fakeRoot = path.join(home, 'fake-project');
  const work = path.join(home, 'work');
  const tree = (dir) => {
    const out = {};
    const walk = (d, rel) => {
      if (!fs.existsSync(d)) return;
      for (const e of fs.readdirSync(d, { withFileTypes: true })) {
        const r = rel ? rel + '/' + e.name : e.name;
        if (e.isDirectory()) walk(path.join(d, e.name), r);
        else out[r] = createHash('sha1').update(fs.readFileSync(path.join(d, e.name))).digest('hex');
      }
    };
    walk(dir, '');
    return out;
  };
  const sameTree = (a, b) => Object.keys(a).length === Object.keys(b).length && Object.keys(a).every((k) => a[k] === b[k]);
  const fetch = (name, w) => {               // 替身：不下载，只放一份「解了包的许可证」
    const d = path.join(w, 'node_modules', ...name.split('/'));
    fs.mkdirSync(d, { recursive: true });
    fs.writeFileSync(path.join(d, 'LICENSE'), 'license of ' + name + '\n');
  };
  const make = async (o) => 'export const made = ' + JSON.stringify(o.out) + ';\n';
  // 假工程根里先只有一个空目录：产物、许可证都没有
  fs.mkdirSync(path.join(fakeRoot, 'vendor', 'react'), { recursive: true });
  const s0 = tree(fakeRoot);
  const checked = await buildVendor({ root: fakeRoot, work, write: false, fetch, make });
  const s1 = tree(fakeRoot);
  const checked2 = await buildVendor({ root: fakeRoot, work, write: false, fetch, make });
  const s2 = tree(fakeRoot);
  const written = await buildVendor({ root: fakeRoot, work, write: true, fetch, make });
  const s3 = tree(fakeRoot);
  const written2 = await buildVendor({ root: fakeRoot, work, write: true, fetch, make });
  const s4 = tree(fakeRoot);
  process.stdout.write(JSON.stringify({
    home, badCheck: checked.bad, fixedCheck: checked.fixed, badWrite: written.bad, fixedWrite: written.fixed, badWrite2: written2.bad,
    rowsCheck: checked.rows, rowsWrite: written.rows,
    filesBefore: Object.keys(s0).sort(), unchangedAfterCheck: sameTree(s0, s1) && sameTree(s1, s2),
    filesWritten: Object.keys(s3).sort(), stableAfterWrite: sameTree(s3, s4),
    written: Object.fromEntries(Object.keys(s3).map((k) => [k, fs.readFileSync(path.join(fakeRoot, k), 'utf8')])),
    // 比对函数自证（拿写完之后有文件的那棵树）：多一个文件、内容变一个字节，都得报「变了」
    selfTest: !sameTree(s3, { ...s3, 'vendor/react/x': 'y' }) && !sameTree(s3, { ...s3, [Object.keys(s3)[0]]: 'y' }),
  }));
} else {
  const { compileJsx } = await import(pathToFileURL(path.join(HOME, 'tools', 'web-build', 'build.mjs')).href);
  const { findEsbuild } = await import(pathToFileURL(path.join(HOME, 'tools', 'web-build', 'esbuild.mjs')).href);
  const { BARE } = await fromRoot('tools/web-build/bare-names.mjs');
  const SPEC = await fromRoot('tools/web-build/vendor-spec.mjs');
  const script = fs.readFileSync(path.join(root, 'tools', 'web-build', 'vendor.mjs'), 'utf8');

  const read = (rel) => {
    const f = path.join(root, rel);
    return fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : null;
  };

  // 页面的 importmap
  const html = read('web/index.html');
  const tag = html ? /<script\s+type="importmap"[^>]*>([\s\S]*?)<\/script>/.exec(html) : null;
  let imports = null;
  let importmapError = null;
  try { imports = tag ? JSON.parse(tag[1]).imports : null; }
  catch (e) { importmapError = String((e && e.message) || e); }
  // 清单里有、页面里没有或者路径不同的
  const importmap = Object.keys(BARE).sort()
    .filter((n) => !imports || imports[n] !== BARE[n])
    .map((n) => ({ name: n, page: imports ? imports[n] : null, table: BARE[n] }));
  // 页面里有、清单里没有的（不算问题，列出来给人看）
  const outside = imports ? Object.keys(imports).filter((n) => !Object.prototype.hasOwnProperty.call(BARE, n)).sort() : [];

  // 清单指到的 vendor 文件
  const vendor = Object.keys(BARE).sort().map((n) => {
    const rel = BARE[n].slice(1);
    const text = read(rel);
    return { name: n, file: rel, exists: text !== null, marked: !!text && /^\/\* [^\n]*tools\/web-build\/vendor\.mjs/.test(text) };
  });

  // 三张表互相咬合
  const spec = SPEC.specProblems(BARE, read);

  const jsx = await compileJsx({ root, write: false });
  process.stdout.write(JSON.stringify({
    root, jsx, importmap, importmapError, outside, vendor,
    specProblems: spec.problems, bareImports: spec.imports,
    pack: SPEC.packArgs('<npm>', '@tanstack/react-virtual', '3.13.23', '<dest>'),
    mirror: SPEC.MIRROR, firstLine: SPEC.banner(SPEC.OUTS[0], '').split('\n')[0],
    esbuild: (() => {
      const found = findEsbuild(HOME);
      return found ? { main: path.relative(HOME, found.main).split(path.sep).join('/'), vendored: found.vendored } : null;
    })(),
    esbuildProblems: SPEC.esbuildProblems((rel) => {
      const f = path.join(root, ...rel.split('/'));
      return fs.existsSync(f) ? fs.readFileSync(f) : null;
    }),
    esbuildRegistry: SPEC.ESBUILD,
    actions: {
      check: SPEC.actions({ write: false, same: false, licMissing: true }),
      write: SPEC.actions({ write: true, same: false, licMissing: true }),
      have: SPEC.actions({ write: true, same: true, licMissing: false }),
    },
    script,
  }));
}
