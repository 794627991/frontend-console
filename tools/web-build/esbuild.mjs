// 转译器（esbuild）从哪里取：先用进仓库的那一份，再用 npm 装的。
//
// .jsx 的转译与 vendor 的生成都要 esbuild。它原先只在 tools/js-tooling/node_modules 里——那是 npm install 装出来的、不入库，
// 拉下代码没跑 npm install 的开发机上转译就做不了（.jsx 一改，入库的产物就对不上）。所以把 Windows 64 位这一个平台的包与
// 可执行文件原样放进仓库（登记在 vendor-spec.mjs 的 ESBUILD）；别的平台不带，照旧用 npm 装的。
//
// esbuild 找可执行文件只认两处：环境变量 ESBUILD_BINARY_PATH 指的文件，或者它自己那一套 node_modules 里的平台包（进仓库的
// 目录不是那一套）。所以用进仓库的那份时，在加载它的主模块之前把这个环境变量指到入库的可执行文件上。
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { ESBUILD } from './vendor-spec.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

/** 转译器在哪：{ main, binary, vendored }——main 是主模块，binary 是它用的可执行文件（npm 装的那份自己找，给 null），
 *  vendored 是不是进仓库的那一份。两处都没有返回 null。 */
export function findEsbuild(root = ROOT) {
  const vendored = path.join(root, ...ESBUILD.dir.split('/'));
  const main = path.join(vendored, 'lib', 'main.js');
  const binary = path.join(vendored, ESBUILD.binary);
  if (process.platform === ESBUILD.platform[0] && process.arch === ESBUILD.platform[1] && fs.existsSync(main) && fs.existsSync(binary)) {
    return { main, binary, vendored: true };
  }
  const installed = path.join(root, 'tools', 'js-tooling', 'node_modules', 'esbuild', 'lib', 'main.js');
  if (fs.existsSync(installed)) return { main: installed, binary: null, vendored: false };
  return null;
}

export async function loadEsbuild(root = ROOT) {
  const found = findEsbuild(root);
  if (!found) {
    throw new Error('找不到转译器 esbuild：仓库里带的那份（' + ESBUILD.dir + '，只带 ' + ESBUILD.platform.join('-')
      + '）不齐全，tools/js-tooling/node_modules 里也没有——在 tools/js-tooling 下跑一次 npm install');
  }
  if (found.binary) process.env.ESBUILD_BINARY_PATH = found.binary;
  return (await import(pathToFileURL(found.main).href)).default;
}
