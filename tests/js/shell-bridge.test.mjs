// 壳桥（web/js/core/shell.js）的行为：在 vm 里执行**真实的**壳桥源码，注入假的 window。
//
// 做法同 html2pdf-shell.test.mjs：只依赖 Node 内置模块，不落盘。壳桥本体只依赖
// window，把 `export` 去掉就能在 script 模式下跑。
//
// 钉住的是 shell.js 文件头的调用方约定（全盘模块化阶段 3 起，业务代码取壳能力
// 只经它）：
//   · 无壳（浏览器直接开页面）：available 为 false、has 为 false、同步方法返回
//     undefined、Promise 类返回**已解决的** undefined——调用方的 .then / await 不必判空
//   · 有壳：参数原样转调、返回值原样带回
//   · preload 版本不匹配（桥在、方法缺）：has 为 false，调用安全空转而不是抛
//   · 不吞错：壳方法同步抛 / 返回 rejected Promise，壳桥原样冒出
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'web', 'js', 'core', 'shell.js'), 'utf8');

/** 在带给定 window 的上下文里执行真实的壳桥，返回 shell 对象。 */
function load(win) {
  assert.equal(SRC.split('export const shell = {').length, 2, 'shell.js 应只有一个 export const shell');
  const ctx = { window: win, Promise, console: { log() {}, warn() {}, error() {} } };
  vm.createContext(ctx);
  vm.runInContext(SRC.replace('export const shell = {', 'const shell = {') + '\nthis.shell = shell;', ctx);
  return ctx.shell;
}

test('无壳：形态判定为 false，同步 / 异步调用都安全空转', async () => {
  for (const win of [{}, { fcShell: undefined }, { fcShell: null }]) {
    const sh = load(win);
    assert.equal(sh.available, false);
    assert.equal(sh.raw, null);
    assert.equal(sh.has('winCtl'), false);
    assert.equal(sh.winCtl('min'), undefined);
    assert.equal(sh.onState(() => 1), undefined);
    assert.equal(await sh.saveAs({}), undefined);
    assert.equal(await sh.getState(), undefined);
  }
});

test('有壳：参数原样转调、返回值原样带回', async () => {
  const seen = [];
  const sh = load({ fcShell: {
    isShell: true,
    winCtl: (...a) => { seen.push(['winCtl', ...a]); return 'w'; },
    saveAs: async (o) => { seen.push(['saveAs', o]); return 'D:/x.txt'; },
    onState: (cb) => { seen.push(['onState', typeof cb]); return 'sub'; },
    pathForFile: (f) => 'P:' + f.name,
  } });
  assert.equal(sh.available, true);
  assert.equal(sh.raw.isShell, true);
  assert.equal(sh.has('winCtl'), true);
  assert.equal(sh.has('nosuch'), false);
  assert.equal(sh.winCtl('min'), 'w');
  assert.equal(sh.onState(() => 1), 'sub');
  assert.equal(await sh.saveAs({ title: 't' }), 'D:/x.txt');
  assert.equal(sh.pathForFile({ name: 'a.txt' }), 'P:a.txt');
  assert.deepEqual(seen, [['winCtl', 'min'], ['onState', 'function'], ['saveAs', { title: 't' }]]);
});

test('preload 版本不匹配：桥在、方法缺——has 为 false，调用空转不抛', async () => {
  const sh = load({ fcShell: { isShell: true } });
  assert.equal(sh.available, true, '桥本身在，形态仍是壳');
  assert.equal(sh.has('winCtl'), false);
  assert.equal(sh.winCtl('min'), undefined);
  assert.equal(await sh.saveAs({}), undefined);
  // 方法在但不是函数：同样按缺处理
  const sh2 = load({ fcShell: { isShell: true, winCtl: 'not a function' } });
  assert.equal(sh2.has('winCtl'), false);
  assert.equal(sh2.winCtl('min'), undefined);
});

test('不吞错：壳方法同步抛 / 返回 rejected Promise，壳桥原样冒出', async () => {
  // 用清单里的真实成员：壳桥只转调它认识的方法（上面版本的 boom / rej 不是成员）
  const sh = load({ fcShell: {
    winCtl: () => { throw new Error('sync boom'); },
    saveAs: () => Promise.reject(new Error('async boom')),
  } });
  assert.throws(() => sh.winCtl('min'), /sync boom/);
  await assert.rejects(sh.saveAs({}), /async boom/);
});

test('壳桥是 window.fcShell 的唯一入口（AST 守卫的文本锚点）', () => {
  assert.ok(SRC.includes('const raw = () => window.fcShell || null;'));
  // 读桥对象只经 raw()：**代码行里** window.fcShell 字样只应出现这一次
  // （文件头注释里提到的不算）
  const code = SRC.split('\n').filter((l) => !l.trim().startsWith('//')).join('\n');
  assert.equal((code.match(/window\.fcShell\b/g) || []).length, 1);
});
