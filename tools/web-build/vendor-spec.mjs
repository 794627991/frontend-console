// 会话流用到的第三方库进 vendor 的规格：下载表、产物表、留成裸名的依赖、镜像源、npm 的命令行、产物首行，
// 以及「三张表互相咬合」的检查。
//
// 这一层只有数据与纯函数：读它不产生任何副作用、不联网。执行（下载、核对校验值、打包、写 vendor）在 vendor.mjs；
// 守卫（tests/helpers/web_build_probe.mjs）与测试只读这一份，不跑下载。
//
// 裸名表（bare-names.mjs：页面的 importmap 与测试的模块加载器按它解析）、留成裸名的依赖表（EXTERNAL）、产物里实际
// 留下的裸 import，三处得咬合，按这三条规则比对（specProblems）：
//   1. 裸名表里的每一条，要么被留成裸名（EXTERNAL 的精确项，或带星号那项之下的子路径），要么它自己正好是一个出口的包名；
//   2. EXTERNAL 每一项的包名在裸名表里有登记——留成一个没人解析的裸名，产物在页面上就加载不了；
//   3. 每个 vendor 产物里实际留下的裸 import，既在裸名表里、也被留成裸名。
// 源码里 import 了没登记的裸名由模块分析器报（悬空导入），不归这里。

export const MIRROR = 'https://registry.npmmirror.com';

/** 下载表：包名 → 版本、npm 登记的 sha512。版本跟 ZCode 桌面端现用的一致（它的 package.json 里查得到）。 */
export const PKGS = Object.freeze({
  'react': ['19.2.7', 'sha512-HNe9WslTbXmFK8o8cmwgAeJFSBvt1bPdHCVKtaaV+WlAN36mpT4hcRpwbf3fY56ar2oIXzsBpOAiIRHAdY0OlQ=='],
  'react-dom': ['19.2.7', 'sha512-t0BRVXvbiE/o20Hfw669rLbMCDWtYZLvmJigy2f0MxsXF+71pxhR3xOkspmsO8h3ZlNzyibAmtCa3l4lYKk6gQ=='],
  'scheduler': ['0.27.0', 'sha512-eNv+WrVbKu1f3vbYJT/xtiF5syA5HPIMtf9IgY/nKg0sWqzAUEvqY/xm7OcZc/qafLx/iO9FgOmeSAp4v5ti/Q=='],
  '@tanstack/react-virtual': ['3.13.23', 'sha512-XnMRnHQ23piOVj2bzJqHrRrLg4r+F86fuBcwteKfbIjJrtGxb4z7tIvPVAe4B+4UVwo9G4Giuz5fmapcrnZ0OQ=='],
  '@tanstack/virtual-core': ['3.13.23', 'sha512-zSz2Z2HNyLjCplANTDyl3BcdQJc2k1+yyFoKhNRmCr7V7dY8o8q5m8uFTI1/Pg1kL+Hgrz6u3Xo6eFUB7l66cg=='],
});

/**
 * 产物表：出口文件、取哪个包的哪个文件、一句话说明。src 是包内相对路径（可以是几个文件：同一个出口把它们
 * 的导出合在一起）；esm 为真是这个包自己的 ES module、直接打，否则是 CommonJS、走显式具名转出的入口。
 */
export const OUTS = Object.freeze([
  { out: 'vendor/react/react.js', pkg: 'react', src: 'cjs/react.production.js', what: 'React 19' },
  { out: 'vendor/react/jsx-runtime.js', pkg: 'react', src: 'cjs/react-jsx-runtime.production.js', what: 'React 19 的 JSX 运行时' },
  { out: 'vendor/react-dom/index.js', pkg: 'react-dom', src: 'cjs/react-dom.production.js', what: 'React DOM 19 主入口（flushSync、createPortal 等）' },
  { out: 'vendor/react-dom/client.js', pkg: 'react-dom', src: 'cjs/react-dom-client.production.js', what: 'React DOM 19：在页面上挂载' },
  // 服务端渲染在 React 19 里分两个文件：一次出整串 HTML 的（renderToString / renderToStaticMarkup）与流式的
  { out: 'vendor/react-dom/server.js', pkg: 'react-dom',
    src: ['cjs/react-dom-server-legacy.browser.production.js', 'cjs/react-dom-server.browser.production.js'], what: 'React DOM 19：渲染成 HTML 字符串' },
  { out: 'vendor/tanstack-virtual/react-virtual.js', pkg: '@tanstack/react-virtual', src: 'dist/esm/index.js', esm: true, what: '@tanstack/react-virtual：虚拟列表' },
]);

/** 留成裸名、不打进包的依赖：由 importmap 指到 vendor（裸名表在 bare-names.mjs）。 */
export const EXTERNAL = Object.freeze(['react', 'react/*', 'react-dom', 'react-dom/*']);

/** npm pack 给下载包起的文件名：带作用域的包去掉 @、把 / 换成 -（tanstack-react-virtual-3.13.23.tgz）。 */
export function packFile(name, ver) {
  return (name.startsWith('@') ? name.slice(1).replace('/', '-') : name) + '-' + ver + '.tgz';
}

/**
 * npm pack 的参数。下载源钉在 MIRROR 上，不看本机 npm 配了什么源——产物首行写的就是它；两处各说各的话的话，
 * 换一台机器生成的产物就带着不实的来源。校验值另核（sha512 对不上就不用这个包）。
 */
export function packArgs(npmCli, name, ver, dest) {
  return [npmCli, 'pack', `${name}@${ver}`, `--registry=${MIRROR}`, '--pack-destination', dest, '--silent'];
}

/** 产物首行：从哪个包的哪个版本、经哪个源生成。 */
export function banner(o, text) {
  return `/* ${o.what} — tools/web-build/vendor.mjs 从 ${o.pkg}@${PKGS[o.pkg][0]}（${MIRROR}）生成，别手改 */\n` + text;
}

/**
 * 一个出口这一轮要做什么。只比对（write 为假）时产物与许可证都不写：缺的、内容不同的只报，由调用方数进处数；
 * 写模式把它们补齐。
 */
export function actions({ write, same, licMissing }) {
  return { write: write && !same, copyLic: write && !!licMissing, unequal: !same, licMissing: !!licMissing };
}

/** 一个导入说明符是不是裸名：不是相对路径、绝对路径，也不带协议。 */
export function isBareSpecifier(spec) {
  return !!spec && !/^(\.|\/|[a-z][a-z0-9+.-]*:)/i.test(spec);
}

/** 裸名属于哪个包：带作用域的要到第二个斜杠才是一个包（@tanstack/react-virtual/core → @tanstack/react-virtual），其余取第一段。 */
export function pkgOf(name) {
  const i = name.startsWith('@') ? name.indexOf('/', name.indexOf('/') + 1) : name.indexOf('/');
  return i < 0 ? name : name.slice(0, i);
}

/** 这个裸名是否被留成裸名：精确等于 EXTERNAL 的一项，或者是带星号那项之下的子路径。 */
export function staysBare(name) {
  return EXTERNAL.some((x) => x === name || (x.endsWith('/*') && name.startsWith(x.slice(0, -1))));
}

// 产物是压缩过的：静态的 import / 再导出与动态的 import() 两种写法，说明符两边没有空格
const SPEC_IN_PRODUCT = /\b(?:import|export)\s*(?:[\w$*{},\s]+?\s*from\s*)?["']([^"']+)["']|\bimport\(\s*["']([^"']+)["']\s*\)/g;

/**
 * 三张表互相咬合的检查（规则见文件头）。bare 是裸名表（裸名 → 页面根相对的路径）；readProduct 读一个产物文件的
 * 文本，读不到给 null。返回 { problems, imports }：问题每条说得出是哪条规则、哪个名字；imports 是产物里扫到的裸 import。
 */
export function specProblems(bare, readProduct) {
  const names = Object.keys(bare);
  const outs = new Set(OUTS.map((o) => o.pkg));
  const problems = [];
  for (const n of names) {
    if (!staysBare(n) && !outs.has(n)) problems.push({ rule: 1, kind: 'bareNotExternal', name: n });
  }
  for (const x of EXTERNAL) {
    const pkg = pkgOf(x);
    if (!names.some((n) => pkgOf(n) === pkg)) problems.push({ rule: 2, kind: 'externalNotBare', name: x });
  }
  const imports = [];
  const seenImport = new Set();
  for (const o of OUTS) {
    const text = readProduct(o.out);
    if (text === null) { problems.push({ rule: 3, kind: 'productMissing', file: o.out }); continue; }
    for (const m of text.matchAll(SPEC_IN_PRODUCT)) {
      const spec = m[1] || m[2];
      if (!isBareSpecifier(spec)) continue;
      if (!seenImport.has(o.out + '\n' + spec)) { seenImport.add(o.out + '\n' + spec); imports.push({ file: o.out, name: spec }); }
      if (!Object.prototype.hasOwnProperty.call(bare, spec)) problems.push({ rule: 3, kind: 'importNotInTable', file: o.out, name: spec });
      else if (!staysBare(spec)) problems.push({ rule: 3, kind: 'importNotExternal', file: o.out, name: spec });
    }
  }
  return { problems, imports };
}
