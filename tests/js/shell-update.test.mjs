// 壳的在线升级代码段（electron/main.js）：识别后端起的第二实例带来的升级请求、
// 「先优雅收尾、再拉起安装器、最后退出」的顺序、失败时不退出。
//
// 做法同 res-follow.test.mjs：从**真实的** main.js 里按锚点切出纯逻辑段，放进 vm
// 上下文真的执行；app / spawn / 后端收尾都换成受控的替身。只依赖 Node 内置模块。
//
// 为什么要测这个（2026-12-01，参照 ZCode 的做法）：安装器启动后约 1.3 秒就会结束
// 还在跑的实例——安装器要是先于后端的清理链被拉起，串口/SSH 的落盘收口会被截在
// 半路；而「把一个可执行文件跑起来」的入口如果范围没卡死，谁起一下第二实例都能
// 让壳去运行任意路径上的程序。这两件事都是字符串断言抓不住的。
//
// 写盘：只在工程内的 .temp（AGENTS.md：测试产生的一切不得落在 C 盘）。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = fs.readFileSync(path.join(ROOT, 'electron', 'main.js'), 'utf8');
const a = src.indexOf("const UPDATE_FLAG = '--fc-install-update';");
const b = src.indexOf('function backendQuitGraceful() {', a);
assert.ok(a >= 0 && b > a, 'main.js 里找不到升级代码段');
const SEG = src.slice(a, b);

const TEMP_ROOT = path.join(ROOT, '.temp');
fs.mkdirSync(TEMP_ROOT, { recursive: true });

function mk(t) {
  // 一个假的安装目录：<工程>/.temp/shell-update-xxx/Programs/前端控制台/前端控制台.exe
  const base = fs.mkdtempSync(path.join(TEMP_ROOT, 'shell-update-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const inst = path.join(base, 'Programs', '前端控制台');
  fs.mkdirSync(inst, { recursive: true });
  const shell = path.join(inst, '前端控制台.exe');
  fs.writeFileSync(shell, 'MZ');
  const staging = path.join(base, 'Programs', '前端控制台.update');
  fs.mkdirSync(staging, { recursive: true });
  const pkg = path.join(staging, '前端控制台-Setup-2.4.5.exe');
  fs.writeFileSync(pkg, 'setup');
  const rec = { spawn: [], quit: 0, relaunch: 0, exit: 0, ipc: [], logs: [], destroyed: 0,
                snip: 0, quitChain: 0 };
  let release = null;
  const ctx = {
    app: {
      isPackaged: true,
      getPath: () => shell,
      quit: () => { rec.quit += 1; },
      relaunch: () => { rec.relaunch += 1; },
      exit: (c) => { rec.exit = c; },
      getVersion: () => '2.4.4',          // 版本单调性校验（审计 P2）依赖它
    },
    path, fs,
    // 后端的优雅收尾：由测试决定它什么时候完成（受控的 Promise）
    backendQuitGraceful: () => { rec.quitChain += 1; return new Promise((r) => { release = r; }); },
    _snipDestroy: () => { rec.snip += 1; },
    win: { isDestroyed: () => false, destroy: () => { rec.destroyed += 1; },
           webContents: { send: (ch, msg) => rec.ipc.push([ch, msg]) } },
    // spawn 的失败在真实 Electron 里是**异步 'error' 事件**（try/catch 抓不到）：
    // 桩必须带 on/emit，成功路径默认异步发 'spawn'（2026-12-01 审计修复配套）
    spawn: (exe, args, opts) => {
      rec.spawn.push([exe, args, opts]);
      const ls = {};
      const child = {
        on(ev, fn) { (ls[ev] = ls[ev] || []).push(fn); return child; },
        unref() {},
        emit(ev, arg) { for (const fn of (ls[ev] || [])) fn(arg); },
      };
      queueMicrotask(() => child.emit('spawn'));
      return child;
    },
    // 主进程的 5 秒 spawn 兜底计时器：unref 掉，别拖住测试进程
    setTimeout: (fn, ms) => { const h = setTimeout(fn, ms); if (h.unref) h.unref(); return h; },
    log: (m) => rec.logs.push(String(m)),
    reallyQuitting: false,
  };
  vm.runInNewContext(SEG + '\nthis.parse = parseInstallUpdateArg; this.run = runInstallerAndQuit;',
                     ctx);
  return { ctx, rec, inst, shell, staging, pkg, release: () => release() };
}

const flag = '--fc-install-update';
// vm 上下文里造出来的数组，原型与本上下文的不同，严格 deepEqual 会因此失败：
// 比较前做一次 JSON 往返（同 res-pick-rules.test.mjs 的 same()）
const same = (x) => JSON.parse(JSON.stringify(x));

test('识别升级请求：只认暂存目录里、名字像安装包的已存在文件', (t) => {
  const { ctx, pkg, inst, staging } = mk(t);
  const p = ctx.parse;
  assert.equal(p([ctx.shell, flag, pkg]), pkg);                              // 最简形态
  // Chromium 重排第二实例的参数：开关全在前、位置参数在后，中间还夹着别的开关
  assert.equal(p(['C:\\x\\前端控制台.exe', flag, '--allow-file-access-from-files',
                  '--remote-debugging-port=9222', 'D:\\y', pkg]), pkg);
  assert.equal(p(['C:\\x\\前端控制台.exe', '--allow-file-access-from-files', flag, pkg]), pkg);
  assert.equal(p([ctx.shell]), null);                                         // 没带开关
  assert.equal(p([ctx.shell, flag]), null);                                   // 带了开关没有路径
  // 范围：不是暂存目录里的、名字不像的、不存在的——一律不认
  assert.equal(p([ctx.shell, flag, path.join(inst, '前端控制台-Setup-2.4.5.exe')]), null);
  assert.equal(p([ctx.shell, flag, path.join(staging, '随便.exe')]), null);
  assert.equal(p([ctx.shell, flag, path.join(staging, '前端控制台-Setup-2.4.5.exe.bat')]), null);
  assert.equal(p([ctx.shell, flag, path.join(staging, '前端控制台-Setup-x.exe')]), null);
  assert.equal(p([ctx.shell, flag, path.join(staging, '前端控制台-Setup-2.4.6.exe')]), null);
  // 以 -- 开头的「路径」不认（资源管理器给的是绝对路径）
  assert.equal(p([ctx.shell, flag, '--' + pkg]), null);
  // 暂存目录的兄弟目录（名字就差一点）也不行
  const twin = path.join(path.dirname(staging), '前端控制台.update2');
  fs.mkdirSync(twin, { recursive: true });
  const evil = path.join(twin, '前端控制台-Setup-2.4.5.exe');
  fs.writeFileSync(evil, 'evil');
  assert.equal(p([ctx.shell, flag, evil]), null);
});

test('合法的升级请求：先等后端收尾，收尾完成后才拉起安装器，然后壳退出', async (t) => {
  const { ctx, rec, pkg, release } = mk(t);
  const r = ctx.run(pkg);
  assert.equal(r, undefined);
  assert.equal(rec.quitChain, 1, '走了后端的优雅收尾链');
  assert.equal(rec.spawn.length, 0, '后端还没收尾：安装器不能先拉起');
  assert.equal(rec.quit, 0);
  assert.equal(ctx.reallyQuitting, true);
  release();                                           // 后端清理完、自灭
  await new Promise((r2) => setImmediate(r2));        // .finally 的回调
  assert.equal(rec.destroyed, 1, '窗口关掉');
  assert.equal(rec.snip, 1, '常驻截图窗一并收掉');
  assert.equal(rec.spawn.length, 1);
  const [exe, args, opts] = rec.spawn[0];
  assert.equal(exe, pkg);
  // electron-builder 的 --updated：升级——沿用注册表原目录、跳过许可/目录页、
  // 保留用户数据。**不传 /S**：安装向导必须用户可见（2026-12-01 用户令：不要
  // 静默安装）；不传 /allusers（会触发提权）
  assert.deepEqual(same(args), ['--updated']);
  assert.equal(opts.detached, true);
  assert.equal(opts.stdio, 'ignore');
  assert.equal(rec.quit, 1, '安装器拉起之后壳才退出');
});

test('校验不过：壳不退出，把原因告诉前端', (t) => {
  const { ctx, rec } = mk(t);
  const twin = path.join(path.dirname(ctx.app.getPath('exe')), '..', '前端控制台.update2');
  fs.mkdirSync(twin, { recursive: true });
  const evil = path.join(twin, '前端控制台-Setup-2.4.5.exe');   // 暂存目录的兄弟目录里
  fs.writeFileSync(evil, 'evil');                               // 「长得像」的包
  const lookAlike = path.join(path.dirname(evil), '..', '前端控制台.update',
                              '随便.exe');
  fs.writeFileSync(lookAlike, 'x');
  for (const bad of [null, '', evil, lookAlike, '--not-a-path',
                     path.join(path.dirname(evil), '..', '前端控制台.update', '没有这个.exe')]) {
    const n = rec.ipc.length;
    ctx.run(bad);                        // 直接把可疑路径塞给 run：最后一道关必须自己拦
    assert.equal(rec.quitChain, 0, '没走退出链');
    assert.equal(rec.quit, 0);
    assert.equal(ctx.reallyQuitting, false);
    assert.equal(rec.ipc.length, n + 1);
    assert.equal(rec.ipc[n][0], 'fc:update-failed');
    assert.match(rec.ipc[n][1], /不合法/);
  }
});

test('降级包被拒：文件名版本不高于当前版本时拒绝执行、壳不退出', (t) => {
  // 对抗审计 P2：第二实例入口谁都能调，只校验位置+文件名形状时，旧版/被替换的
  // 同名包可以绕过后端「只升不降」让运行中的应用退出并执行它
  const { ctx, rec, staging, inst } = mk(t);
  const oldPkg = path.join(staging, '前端控制台-Setup-2.4.3.exe');
  fs.writeFileSync(oldPkg, 'setup-old');
  const n = rec.ipc.length;
  ctx.run(oldPkg);
  assert.equal(rec.quitChain, 0, '不进入退出链');
  assert.equal(rec.quit, 0);
  assert.equal(rec.relaunch, 0);
  assert.equal(rec.ipc.length, n + 1);
  assert.match(rec.ipc[n][1], /版本不高于当前版本/);
  // 同版本重装也拒（只认更高的）
  const same = path.join(staging, '前端控制台-Setup-2.4.4.exe');
  fs.writeFileSync(same, 'setup-same');
  ctx.run(same);
  assert.equal(rec.quitChain, 0);
  assert.match(rec.ipc[n + 1][1], /版本不高于当前版本/);
});

test('开发形态（没打包）不装；已在退出中不重复走', (t) => {
  const { ctx, rec, pkg } = mk(t);
  ctx.app.isPackaged = false;
  ctx.run(pkg);
  assert.equal(rec.quit, 0);
  assert.match(rec.ipc[0][1], /开发形态/);
  ctx.app.isPackaged = true;
  ctx.reallyQuitting = true;                            // 已经在退出中：再来的请求直接忽略
  ctx.run(pkg);
  assert.equal(rec.quitChain, 0);
});

test('安装器拉起失败（异步 error 事件）：壳已经收尾了，把应用重新拉起来而不是死掉', async (t) => {
  const { ctx, rec, pkg, release } = mk(t);
  // 真实失败形态：spawn 不抛同步异常，而是在 ChildProcess 上异步发 'error'
  // （EACCES/ENOENT/被安全软件锁住）。旧的同步 try/catch 抓不到这一种——
  // 2026-12-01 对抗审计实锤：那种实现下壳会直接退出、安装器没起来。
  let child = null;
  ctx.spawn = (exe, args, opts) => {
    rec.spawn.push([exe, args, opts]);
    const ls = {};
    child = {
      on(ev, fn) { (ls[ev] = ls[ev] || []).push(fn); return child; },
      unref() {},
      emit(ev, arg) { for (const fn of (ls[ev] || [])) fn(arg); },
    };
    return child;
  };
  ctx.run(pkg);
  release();
  await new Promise((r2) => setImmediate(r2));
  assert.ok(child, '安装器没被 spawn');
  child.emit('error', new Error('EACCES'));      // 异步失败事件
  await new Promise((r2) => setImmediate(r2));
  assert.equal(rec.relaunch, 1, '失败后把应用拉回来');
  assert.equal(rec.exit, 1);
  assert.equal(rec.quit, 0, '安装器没起来时壳不能正常退出');
  assert.ok(rec.logs.some((l) => /拉起失败/.test(l)));
});

test('安装器拉起抛同步异常（参数非法等）：同样走「重新拉起应用」兜底', async (t) => {
  const { ctx, rec, pkg, release } = mk(t);
  ctx.spawn = () => { throw new Error('EINVAL'); };
  ctx.run(pkg);
  release();
  await new Promise((r2) => setImmediate(r2));
  assert.equal(rec.relaunch, 1);
  assert.equal(rec.exit, 1);
  assert.equal(rec.quit, 0);
  assert.ok(rec.logs.some((l) => /拉起失败/.test(l)));
});
