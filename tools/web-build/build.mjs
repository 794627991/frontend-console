// JSX 转译：web/js 下的 .jsx 转成同目录同名的 .js。
//
// 工程没有前端构建链，页面只认 ES module：会话流的组件用 JSX 写在 .jsx 里，这里把它转成浏览器能直接 import 的 .js，
// 产物入库，运行时不再有任何编译。.jsx 是源、.js 是产物，不许手改产物。
//
// 只转译不打包：import 原样保留（相对路径照旧；react 这类登记过的裸名由页面的 importmap 解析，表在 bare-names.mjs）。
// 同一个 esbuild 版本下同一份源每次转出来逐字节一致——守卫（tests/test_web_build.py）拿 --check 比对，
// 「改了源没重新转译」「手改了产物」「源删了产物还在」三种情况都拦得住。产物路径上已经有一份手写的文件时
// 不写、报错：同名的源文件要换个名字。
//
// 比对那一段是导出的（compileJsx）：守卫在沙箱副本上也调它——副本里没有 node_modules，转译器从这个脚本所在的工程里取。
//
// 用法：node tools/web-build/build.mjs            转译全部 .jsx（只写内容变了的）
//       node tools/web-build/build.mjs --check    只比对，不一致就非零退出
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const esbuild = (await import(pathToFileURL(path.join(ROOT, 'tools', 'js-tooling', 'node_modules', 'esbuild', 'lib', 'main.js')).href)).default;
const MARK = '// 转译产物：源是同目录的 ';
const RUN = '，别手改；改了源跑 node tools/web-build/build.mjs\n';

function walk(dir, ext, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, ext, out);
    else if (e.name.endsWith(ext)) out.push(p);
  }
  return out.sort();
}

/** 把一份工程（root）里的 .jsx 都转一遍、同目录的产物比。write 为真时把不一致的产物重写，否则只报。
 *  返回 { files, wrote, problems }：problems 每条 { kind, file }，file 相对 root——
 *    handwritten  产物路径上是一份手写的文件（不许盖）
 *    missing      缺产物
 *    stale        改了源没重新转译，或者产物被手改了
 *    orphan       源删了产物还在 */
export async function compileJsx({ root = ROOT, write = false } = {}) {
  const src = path.join(root, 'web', 'js');
  const rel = (p) => path.relative(root, p).split(path.sep).join('/');
  const files = walk(src, '.jsx');
  const problems = [];
  let wrote = 0;
  for (const file of files) {
    const out = file.slice(0, -4) + '.js';
    const { code } = await esbuild.transform(fs.readFileSync(file, 'utf8'), {
      loader: 'jsx', jsx: 'automatic', format: 'esm', target: 'es2024', charset: 'utf8', sourcefile: path.basename(file),
    });
    const want = MARK + path.basename(file) + RUN + code;
    const have = fs.existsSync(out) ? fs.readFileSync(out, 'utf8') : null;
    // 产物路径上已经有一份手写的文件：不许盖——同名的源文件换个名字，别让转译把别人的代码冲掉
    if (have !== null && !have.startsWith(MARK)) { problems.push({ kind: 'handwritten', file: rel(out) }); continue; }
    if (have === want) continue;
    if (!write) { problems.push({ kind: have === null ? 'missing' : 'stale', file: rel(out) }); continue; }
    fs.writeFileSync(out, want);
    wrote++;
  }
  for (const js of walk(src, '.js')) {
    if (!fs.readFileSync(js, 'utf8').startsWith(MARK)) continue;
    if (fs.existsSync(js.slice(0, -3) + '.jsx')) continue;
    problems.push({ kind: 'orphan', file: rel(js) });
  }
  return { files: files.length, wrote, problems };
}

const SAY = {
  handwritten: '产物路径上已经有一份不是转译产物的文件，给这个源换个名字：',
  missing: '缺产物：',
  stale: '产物与源不一致：',
  orphan: '多余的产物（源已经不在，删掉它）：',
};

// 直接运行时才是命令；被 import 的时候只拿出导出的那一段
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const check = process.argv.includes('--check');
  const { files, wrote, problems } = await compileJsx({ write: !check });
  for (const p of problems) console.error(SAY[p.kind] + p.file);
  if (problems.length) {
    console.error(`${problems.length} 个转译产物有问题${check ? '，跑 node tools/web-build/build.mjs' : '，见上'}`);
    process.exit(1);
  }
  console.log(check ? `转译产物与源一致（${files} 个 .jsx）` : `转译完成：${files} 个源，${wrote} 个重写`);
}
