// 进仓库的转译器（tools/js-tooling/vendor/esbuild）怎么来、怎么核：从镜像下载 npm 包、核对 npm 登记的校验值，把登记的文件
// 原样写进仓库，并把每个入库文件的校验值回填到登记表（vendor-spec.mjs 的 ESBUILD）——登记值只由这个脚本写，不手抄。
// 登记在 vendor-spec.mjs（那一层只有数据与纯函数，守卫也读它）；取法在 esbuild.mjs。
//
// 下载物是外来数据：每个包解在自己的目录里（工程内 .temp，不入库），本脚本不放进去；下载与解包跟 vendor.mjs 是同一段代码。
//
// 用法：node tools/web-build/esbuild-vendor.mjs            下载、写出（只写内容变了的）、回填登记的校验值
//       node tools/web-build/esbuild-vendor.mjs --check    只比对：入库的文件与重新下载解出的一致、登记的校验值与入库文件一致；不一致非零退出
// 要联网，是换版本与发布前的检查；平时的守卫只查入库文件与登记一致，不联网。
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ESBUILD } from './vendor-spec.mjs';
import { WORK, fetchPkg, pkgDir } from './vendor.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const SPEC = path.join(HERE, 'vendor-spec.mjs');
const under = (base, rel) => path.join(base, ...rel.split('/'));
const sha512 = (data) => 'sha512-' + createHash('sha512').update(data).digest('base64');

/** 把入库文件的校验值回填进登记表。text 是登记表全文；stamp 每项 [out, 登记的旧值, 该写的新值]——登记里每个文件占一行、
 *  sha512 是最后一个字段，按 out 认那一行。有一行认不出来就抛，一行都不写。 */
function stampRegistry(text, stamp) {
  let out = text;
  for (const [name, was, now] of stamp) {
    const at = out.indexOf("{ out: '" + name + "', pkg: '");
    const from = at < 0 ? -1 : out.indexOf("sha512: '", at);
    const to = from < 0 ? -1 : out.indexOf("'", from + "sha512: '".length);
    if (to < 0 || out.slice(from + "sha512: '".length, to) !== was) {
      throw new Error('登记表里认不出 ' + name + ' 那一行（或者它登记的校验值不是 ' + was + '），回填不了');
    }
    out = out.slice(0, from) + "sha512: '" + now + out.slice(to);
  }
  return out;
}

/**
 * 生成或比对进仓库的转译器，返回 { bad, fixed, rows }。write 为假只比对：入库的文件缺失、与重新下载解出的不同、登记的校验值
 * 与文件不一致，合起来算处数（bad）；写模式把它们补齐、把登记的校验值改成文件现在的（fixed，补齐不算失败）。
 * rows 每个登记的文件一项：out、same（在且与重新下载的一致）、registered（登记的校验值就是这个文件的）、sha512（该登记的值）。
 * fetch 可换成不联网的替身（守卫在沙箱副本上用）。
 */
export function buildEsbuild({ root = ROOT, work = WORK, write = false, fetch = fetchPkg } = {}) {
  for (const name of Object.keys(ESBUILD.pkgs)) fetch(name, work, ESBUILD.pkgs);
  const rows = [];
  const stamp = [];
  for (const f of ESBUILD.files) {
    const src = under(pkgDir(work, f.pkg), f.src);
    const file = under(root, ESBUILD.dir + '/' + f.out);
    const want = sha512(fs.readFileSync(src));
    const same = fs.existsSync(file) && sha512(fs.readFileSync(file)) === want;
    if (write && !same) {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.copyFileSync(src, file);
    }
    if (f.sha512 !== want) stamp.push([f.out, f.sha512, want]);
    rows.push({ out: f.out, same, registered: f.sha512 === want, sha512: want });
  }
  if (write && stamp.length) fs.writeFileSync(SPEC, stampRegistry(fs.readFileSync(SPEC, 'utf8'), stamp));
  const bad = rows.filter((r) => !r.same || !r.registered).length;
  return { bad: write ? 0 : bad, fixed: write ? bad : 0, rows };
}

// 直接运行时才是命令；被 import 的时候只拿出导出的那一段
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const check = process.argv.includes('--check');
  const { bad, fixed, rows } = buildEsbuild({ write: !check });
  for (const r of rows) {
    const note = r.registered ? '' : check ? '（登记的校验值不对）' : '（已回填登记）';
    console.log(`${r.same ? '一致' : check ? '缺失或被改过' : '写出'}  ${ESBUILD.dir}/${r.out}${note}`);
  }
  if (bad) {
    console.error(`${bad} 处不一致（入库的文件缺失、被改过，或者登记的校验值不对）：跑 node tools/web-build/esbuild-vendor.mjs`);
    process.exit(1);
  }
  console.log(check ? '进仓库的转译器与重新下载的一致' : `进仓库的转译器已就绪（补齐 ${fixed} 处）`);
}
