// 网页转 PDF：壳的隐藏窗口代码段（electron/main.js 的 <fc-html2pdf> 段）
//
// 做法同 test_ai_browser.py 对壳代码的处理：从**真实的** main.js 里切出代码段，
// 放进 vm 上下文真的执行，注入假的 BrowserWindow / ipcMain。
// 只依赖 Node 内置模块，不需要 node_modules。
//
// 钉住的行为（设计 6.7、AC-4.3、AC-4.4、11.C 安全项）：
//   · 隐藏窗：不显示、沙箱、无 Node、无 preload、独立内存 session、拒绝权限、
//     只放行 file:// 导航、window.open 一律拒绝
//   · 同一时刻只有一个会话：再开会先销毁旧窗
//   · input / output 的路径校验，函数源码与返回值的长度上限
//   · pdf 选项的换算（px / pt / cm / mm → 英寸），先写 .tmp 再改名
//   · IPC 只开一个通道，且只认主窗口
//   · 前端中继（sense.js）与页面对象（skills/_shared/fc-page.js）
//
// 落盘：只在工程内的 .temp 下建临时文件（AGENTS.md：测试不落 C 盘），退出时删掉。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import http from 'node:http';
import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';

const require = createRequire(import.meta.url);
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const TEMP = path.join(ROOT, '.temp');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
// 壳代码在 vm 上下文里返回的对象，原型来自另一个上下文，严格比较会因原型不同而失败：
// 比较前先做一次 JSON 往返
const same = (actual, expected) => assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected);

const TMP_DIRS = [];
process.on('exit', () => {
  for (const d of TMP_DIRS) { try { fs.rmSync(d, { recursive: true, force: true }); } catch (_) {} }
});

// 往磁盘写之前先确认临时目录在工程内（不去系统临时目录）。两处会写盘的地方都走它
function insideTemp() {
  fs.mkdirSync(TEMP, { recursive: true });
  assert.equal(fs.realpathSync(TEMP).startsWith(ROOT), true, TEMP);
  return TEMP;
}

function tmpdir() {
  const d = fs.mkdtempSync(path.join(insideTemp(), 'h2p-'));
  TMP_DIRS.push(d);
  return d;
}

function cut(src, tag) {
  const a = src.indexOf(`// <${tag}>`);
  const b = src.indexOf(`// </${tag}>`);
  assert.ok(a >= 0 && b > a, `main.js 里找不到成对的 <${tag}> 标记`);
  assert.equal(src.indexOf(`// <${tag}>`, a + 1), -1, `<${tag}> 标记出现了不止一次`);
  return src.slice(a, b);
}

// ---------------------------------------------------------------------
// 假的运行环境
// ---------------------------------------------------------------------

class FakeWC {
  constructor() {
    this.h = {};
    this.openHandler = null;
    this.permHandler = null;
    this.permCheckHandler = null;
    this.sessionHandlers = {};
    this.program = {};          // { loadFile, exec, print }
    this.seen = { loadFile: [], exec: [], print: [] };
  }
  setWindowOpenHandler(fn) { this.openHandler = fn; }
  on(ev, fn) { (this.h[ev] = this.h[ev] || []).push(fn); }
  emit(ev, ...args) { for (const fn of this.h[ev] || []) fn(...args); }
  emitSession(ev, ...args) { for (const fn of this.sessionHandlers[ev] || []) fn(...args); }
  // 真实的 webContents.session 是个稳定对象；权限分「请求」与「检查」两种处理器
  get session() {
    return {
      setPermissionRequestHandler: (fn) => { this.permHandler = fn; },
      setPermissionCheckHandler: (fn) => { this.permCheckHandler = fn; },
      on: (ev, fn) => { (this.sessionHandlers[ev] = this.sessionHandlers[ev] || []).push(fn); },
    };
  }
  async loadFile(f) {
    this.seen.loadFile.push(f);
    if (this.program.loadFile) return this.program.loadFile(f);
    return null;
  }
  async executeJavaScript(js) {
    this.seen.exec.push(js);
    if (this.program.exec) return this.program.exec(js);
    return null;
  }
  async printToPDF(o) {
    this.seen.print.push(o);
    if (this.program.print) return this.program.print(o);
    return Buffer.from('%PDF-1.4 fake');
  }
}

class FakeWin {
  constructor(opts) {
    this.opts = opts;
    this.destroyed = false;
    this.h = {};
    this.sizes = [];
    this.webContents = new FakeWC();
    this.menus = 0;
  }
  setMenu() { this.menus += 1; }
  // 真实的 BrowserWindow 的 loadFile 就是转发给自己的 webContents
  loadFile(f) { return this.webContents.loadFile(f); }
  on(ev, fn) { (this.h[ev] = this.h[ev] || []).push(fn); }
  setContentSize(w, hh) { this.sizes.push([w, hh]); }
  destroy() { this.destroyed = true; for (const fn of this.h.closed || []) fn(); }
  isDestroyed() { return this.destroyed; }
}

function make(program = {}) {
  const handles = {};
  const windows = [];                 // 只记这一次 make 里建的窗
  // 壳是 new BrowserWindow() 建窗的，拿不到 make 的参数：从子类的构造函数里装进去
  class Win extends FakeWin {
    constructor(opts) { super(opts); this.webContents.program = program; windows.push(this); }
  }
  // 可手动推进的定时器，按时长分两桶：
  //   短的（睡眠等待：加载后静默 500ms、等字体 5 秒、轮询间隔 200ms）由 flush() 推进
  //   长的（10 秒执行守卫、60 秒导出守卫、180 秒空闲关窗）留在桶里，只有 flushLong() 才触发
  // 不分开的话守卫会抢在睡眠前面触发，什么都立刻超时。
  const timers = { short: [], long: [] };
  // 句柄要能真的取消：_withTimeout 的守卫在竞速结束后会清掉自己，空闲关窗的定时器在
  // 下一次调用时会被换掉。不取消的话它们留在桶里，flushLong() 会把不相干的守卫一起触发。
  let seq = 0;
  // 记下壳对磁盘的写法（写的是哪个文件、有没有改名），其余照常走真的 fs
  const fsLog = [];
  const fakeFs = Object.create(fs);
  fakeFs.writeFileSync = (...a) => { fsLog.push(['writeFileSync', a[0]]); return fs.writeFileSync(...a); };
  fakeFs.renameSync = (...a) => { fsLog.push(['renameSync', a[0], a[1]]); return fs.renameSync(...a); };
  const setT = (fn, ms) => {
    const h = { id: ++seq, fn, ms, cancelled: false };
    (ms >= 10000 ? timers.long : timers.short).push(h);
    return h;
  };
  const clearT = (h) => { if (h) h.cancelled = true; };
  // 假时钟：壳的超时判断用 Date.now()，定时器触发一次就按它的时长往前拨
  const clock = { t: 1700000000000 };
  class FakeDate extends Date {
    constructor(...a) { if (a.length === 0) super(clock.t); else super(...a); }
    static now() { return clock.t; }
  }
  const sandbox = {
    BrowserWindow: Win, path, fs: fakeFs, require, Buffer, URL,
    log: () => {}, Date: FakeDate,
    setTimeout: setT, clearTimeout: clearT,
    ipcMain: { handle: (name, fn) => { handles[name] = fn; } },
  };
  sandbox.win = { webContents: new FakeWC(), isDestroyed: () => false };   // 假的主窗口
  vm.createContext(sandbox);
  vm.runInContext(cut(read('electron/main.js'), 'fc-html2pdf'), sandbox);
  const call = (req, fromMain = true) =>
    handles['fc:html2pdf-call']({ sender: fromMain ? sandbox.win.webContents : {} }, req || {});
  const tick = () => new Promise((r) => setImmediate(r));
  // maxMs：只触发时长不超过它的定时器。长桶里执行守卫（10 秒 / 60 秒）和空闲关窗
  // （180 秒）混在一起，推进 10 秒守卫的时候不该把空闲关窗也一起触发掉
  const drain = async (bucket, maxMs = Infinity) => {
    for (let guard = 0; guard < 2000; guard++) {
      await tick();                    // 先让微任务结算：被测代码让出之后才排进来的定时器这时候才在桶里
      const h = timers[bucket].find((x) => !x.cancelled && x.ms <= maxMs);
      if (!h) return;                  // 没有要触发的了；没到时间的留在桶里
      timers[bucket].splice(timers[bucket].indexOf(h), 1);
      clock.t += h.ms;
      h.fn();
    }
    assert.fail('定时器没有收敛');
  };
  const flush = () => drain('short');
  const flushLong = (maxMs) => drain('long', maxMs);
  const run = async (req) => { const p = call(req); await flush(); return p; };
  const win = () => windows[windows.length - 1];
  const live = () => windows.filter((w) => !w.destroyed).slice(-1)[0].webContents;   // 未销毁的隐藏窗
  const alive = () => windows.filter((w) => !w.destroyed).length;
  return { call, run, flush, flushLong, handles, sandbox, win, live, alive, clock, fsLog };
}

async function opened(program) {
  const h = make(program);
  const html = path.join(tmpdir(), 'a.html');
  fs.writeFileSync(html, '<html></html>');
  same(await h.run({ method: 'init', args: [{ input: html }] }), { ok: true });
  return Object.assign(h, { html, dir: path.dirname(html) });
}

// ---------------------------------------------------------------------
// 三端契约
// ---------------------------------------------------------------------

test('三端契约：IPC 通道名、SSE 动作名、中继函数在各端的代码里一致', () => {
  const preload = read('electron/preload.js');
  const main = read('electron/main.js');
  assert.ok(preload.includes("ipcRenderer.invoke('fc:html2pdf-call'"));
  assert.equal((main.match(/ipcMain\.handle\('fc:html2pdf-/g) || []).length, 1);   // 只开一个通道
  assert.equal((preload.match(/htmlToPdf\w+/g) || []).join(','), 'htmlToPdfCall');
  const sense = read('web/js/core/sense.js');
  // 请求类指令（判据 req_id）：登记在 onUiRequest，不在 ui_action 的 action 表里
  assert.ok(sense.includes("onUiRequest('html2pdf', relayHtml2Pdf)") && sense.includes('function relayHtml2Pdf('));
  assert.ok(sense.includes("fetch('/api/doc/page/report'"));
  // 中继取壳对象只经壳桥（core/shell.js）：raw() 读的就是 preload 注入的 window.fcShell。
  // 下面 relay() 的桩按这一条写，这里钉住真实实现，免得桩与实现各说各话
  const shellJs = read('web/js/core/shell.js');
  assert.ok(shellJs.includes('const raw = () => window.fcShell || null;'));
  assert.ok(shellJs.includes('get raw() { return raw(); }'));
  assert.ok(sense.includes('const sh = shell.raw;'));
  const api = read('src/doc/doc_api.py');
  for (const m of ['init', 'goto', 'evaluate', 'waitForFunction', 'pdf', 'addScriptTag',
                   'addStyleTag', 'setViewportSize', 'close']) {
    assert.ok(api.includes(`"${m}"`), '后端认识 method ' + m);
  }
  assert.ok(api.includes('/api/doc/page/report') && api.includes('/api/doc/page/open'));
});

test('主窗口关闭时隐藏窗跟着销毁', () => {
  const main = read('electron/main.js');
  const closed = /win\.on\('closed', \(\) => \{\s*win = null;\s*try \{ html2pdf\.close\(\); \} catch \(_\) \{\}\s*\}\);/;
  assert.ok(closed.test(main), '主窗口的 closed 回调里要销毁网页转 PDF 的隐藏窗');
});

// ---------------------------------------------------------------------
// init
// ---------------------------------------------------------------------

test('只认主窗口发来的调用', async () => {
  const h = make();
  same(await h.call({ method: 'close' }, false), { ok: false, err: '只允许主界面调用' });
  assert.equal(h.alive(), 0);
});

test('init：input 的校验（相对路径、非网页、不存在、网络路径）', async () => {
  const h = make();
  const bad = async (input, what) => {
    const r = await h.run({ method: 'init', args: [{ input }] });
    assert.equal(r.ok, false, input);
    assert.ok(String(r.err).includes(what), JSON.stringify(r));
  };
  await bad('relative/a.html', '绝对路径');
  await bad(fileURLToPath(import.meta.url), '.html');            // 存在但不是 .html/.htm
  await bad(path.join(ROOT, 'no-such-file.html'), '不存在');
  await bad('\\\\server\\share\\a.html', '本地的绝对路径');
  await bad('', '本地的绝对路径');
  assert.equal(h.alive(), 0);                                      // 校验不过不建窗
});

test('init：viewport 的校验', async () => {
  const h = make();
  const html = path.join(tmpdir(), 'a.html');
  fs.writeFileSync(html, '<html></html>');
  for (const viewport of [{ width: 720 }, { width: 720, height: 'x' }, { width: 10, height: 100 },
                          { width: 720, height: 99999 }]) {
    const r = await h.run({ method: 'init', args: [{ input: html, viewport }] });
    assert.equal(r.ok, false, JSON.stringify(viewport));
    assert.ok(String(r.err).includes('viewport'), JSON.stringify(viewport));
  }
  // 没给视口（或空对象）用默认尺寸；宽高合法时多带的字段不管
  for (const [viewport, ew, eh] of [[undefined, 794, 1123], [{}, 794, 1123],
                                    [{ width: 720, height: 1000, zoom: 2 }, 720, 1000]]) {
    same(await h.run({ method: 'init', args: [{ input: html, viewport }] }), { ok: true }, JSON.stringify(viewport));
    assert.equal(h.win().opts.width, ew, JSON.stringify(viewport));
    assert.equal(h.win().opts.height, eh, JSON.stringify(viewport));
  }
  const ok = await h.run({ method: 'init', args: [{ input: html, viewport: { width: 720, height: 1200 } }] });
  same(ok, { ok: true });
  const w = h.win();
  assert.equal(w.opts.width, 720);
  assert.equal(w.opts.height, 1200);
  assert.equal(w.opts.useContentSize, true);                        // 视口是内容尺寸
});

test('init：隐藏窗是沙箱、不显示、不带 preload，导航与权限都受控', async () => {
  const h = await opened();
  const w = h.win();
  assert.equal(w.opts.show, false);
  assert.equal(w.opts.focusable, false);                           // 不抢焦点
  const wp = w.opts.webPreferences;
  assert.equal(wp.sandbox, true);
  assert.equal(wp.contextIsolation, true);
  assert.equal(wp.nodeIntegration, false);
  assert.equal(wp.backgroundThrottling, false);                    // 隐藏窗里页面不能被节流
  assert.equal(wp.preload, undefined);                             // 页面拿不到任何桥
  assert.ok(wp.partition && !/^persist:/.test(wp.partition), '用独立的内存 session');  // 不以 persist: 开头
  assert.equal(w.menus, 1);
  same(h.live().seen.loadFile, [h.html]);              // 用 loadFile 加载本地文件
  same(h.live().openHandler({ url: 'https://x' }), { action: 'deny' });
  const nav = [];
  h.live().emit('will-navigate', { preventDefault: () => nav.push('blocked') }, 'https://x');
  h.live().emit('will-navigate', { preventDefault: () => nav.push('blocked') }, 'file:///D:/b.html');
  assert.deepEqual(nav, ['blocked']);                              // 只拦非 file:// 的导航
  // 带主机名的 file:// 在 Windows 上会去连 SMB：也拦（自审 S-14）
  h.live().emit('will-navigate', { preventDefault: () => nav.push('blocked') }, 'file://host/share/b.html');
  assert.deepEqual(nav, ['blocked', 'blocked']);
  let granted = null;
  h.live().permHandler({}, 'geolocation', (ok) => { granted = ok; });
  assert.equal(granted, false);
  // 权限的「检查」也要拦（自审 S-5）：只拦请求的话，走只检查路径的权限按默认放行
  assert.equal(typeof h.live().permCheckHandler, 'function');
  assert.equal(h.live().permCheckHandler({}, 'geolocation', null, null), false);
  // 页面里的 alert() 一类原生对话框自动关掉，不弹到用户面前（自审 S-4）
  let dialogPrevented = false, dialogAnswer = null;
  h.live().emit('dialog', { preventDefault: () => { dialogPrevented = true; } }, 'alert', (ans) => { dialogAnswer = ans; });
  assert.equal(dialogPrevented, true);
  assert.equal(dialogAnswer, false);
  // 页面触发的下载一律取消
  let cancelled = null;
  h.live().emitSession('will-download', {}, { cancel: () => { cancelled = true; } });
  assert.equal(cancelled, true);  assert.ok(h.live().seen.exec.some((js) => js.includes('document.fonts.ready')));   // 等字体
  assert.ok(h.live().seen.exec.every((js) => !/\brequire\(|process\./.test(js)));
});

test('再开会先销毁上一个窗口，同一时刻只有一个隐藏窗', async () => {
  const h = await opened();
  const first = h.win();
  same(await h.run({ method: 'init', args: [{ input: h.html }] }), { ok: true });
  assert.equal(first.destroyed, true);
  assert.equal(h.alive(), 1);
});

test('页面加载失败：报错并关窗', async () => {
  const h = await opened();
  const h2 = make({ loadFile: async () => { throw new Error('ERR_FILE_NOT_FOUND'); } });
  const r = await h2.run({ method: 'init', args: [{ input: h.html }] });
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('页面加载失败') && String(r.err).includes('ERR_FILE_NOT_FOUND'));
  assert.equal(h2.alive(), 0);
});

// ---------------------------------------------------------------------
// call
// ---------------------------------------------------------------------

test('没有打开的页面时 call 报错；close 永远是 ok', async () => {
  const h = make();
  const r = await h.run({ method: 'evaluate', args: ['() => 1'] });
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('没有打开的页面'));
  same(await h.run({ method: 'close' }), { ok: true });        // 没开过也能关
  const h2 = await opened();
  const u = await h2.run({ method: 'nosuch' });
  assert.equal(u.ok, false);
  assert.ok(String(u.err).includes('不认识的 method'));
  // args 不是数组时按空数组处理；evaluate 没给函数就拒绝
  const e = await h2.run({ method: 'evaluate', args: '() => 1' });
  assert.equal(e.ok, false);
  assert.ok(String(e.err).includes('函数源码为空'), JSON.stringify(e));
});

test('goto：只接受本地 file:// 的 .html / .htm', async () => {
  const h = await opened();
  const cases = [['https://x/a.html', 'file://'],
                 [pathToFileURL(path.join(ROOT, 'no-such.html')).href, '不存在'],
                 [pathToFileURL(path.join(ROOT, 'package.json')).href, '.html']];
  for (const [u, what] of cases) {
    const r = await h.run({ method: 'goto', args: [u] });
    assert.equal(r.ok, false, u);
    assert.ok(String(r.err).includes(what), JSON.stringify(r));
  }
  const ok = await h.run({ method: 'goto', args: [pathToFileURL(h.html).href] });
  same(ok, { ok: true, value: null });
});

// 真的在隔离的上下文里执行壳生成的包装代码。壳生成的就是
// `(async () => { … return JSON.stringify(…); })()`——原样执行，把它返回的 JSON 字符串交回去
const realExec = (js) => vm.runInNewContext(js, { document: { title: 'T' } });

test('evaluate：函数原样序列化执行，返回值 JSON 化', async () => {
  const h = await opened({ exec: realExec });
  same(await h.run({ method: 'evaluate', args: ['() => document.title'] }), { ok: true, value: 'T' });
  same(await h.run({ method: 'evaluate', args: ['(a) => a * 2', 2] }), { ok: true, value: 4 });
  same(await h.run({ method: 'evaluate', args: ['async () => ({ n: 1, s: "x" })'] }),
               { ok: true, value: { n: 1, s: 'x' } });
  same(await h.run({ method: 'evaluate', args: ['() => undefined'] }), { ok: true, value: null });
  // 页面里抛错：ok:false，带页面里的原始原因（Electron 的 executeJavaScript 会这样 reject）
  const h2 = await opened({ exec: async (js) => {
    try { return await vm.runInNewContext(js, {}); } catch (e) { throw new Error('Error: ' + e.message); }
  } });
  const boom = await h2.run({ method: 'evaluate', args: ['() => { throw new Error("inside page") }'] });
  assert.equal(boom.ok, false);
  assert.ok(String(boom.err).includes('inside page'));
});

test('evaluate：源码长度与返回值大小的上限', async () => {
  const big = '() => "' + 'x'.repeat(256 * 1024) + '"';
  const h = await opened();
  let r = await h.run({ method: 'evaluate', args: [big] });
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('256KB'));
  r = await h.run({ method: 'evaluate', args: [''] });
  assert.equal(r.ok, false);
  r = await h.run({ method: 'evaluate', args: [42] });
  assert.equal(r.ok, false);
  const h2 = await opened({ exec: async () => JSON.stringify('y'.repeat(1024 * 1024 + 10)) });
  r = await h2.run({ method: 'evaluate', args: ['() => 1'] });
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('1MiB'));
  // 全中文的返回值按 UTF-8 字节算（自审 S-10）：40 万个汉字是 1.2MB，照样拒
  const h3 = await opened({ exec: async () => JSON.stringify('字'.repeat(400000)) });
  r = await h3.run({ method: 'evaluate', args: ['() => 1'] });
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('1MiB'));});

test('evaluate：页面里的代码跑超过 10 秒算超时', async () => {
  const h = await opened({ exec: () => new Promise(() => {}) });     // 永不返回
  const p = h.call({ method: 'evaluate', args: ['() => 1'] });
  await h.flush();
  await h.flushLong(10000);                                         // 只推进 10 秒的执行守卫，不动 180 秒的空闲关窗
  // 守卫要是没了，p 永远不结算：明说原因，不靠外层超时
  let guard = null;
  const r = await Promise.race([
    p, new Promise((_res, rej) => { guard = setTimeout(() => rej(new Error('10 秒的执行守卫没有生效：evaluate 永远不返回')), 3000); }),
  ]).finally(() => clearTimeout(guard));
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('10 秒'), JSON.stringify(r));
  // 超时之后页面还活着，下一次调用照常（守卫只结束这一回的等待）
  h.live().program.exec = async () => JSON.stringify('back');
  same(await h.run({ method: 'evaluate', args: ['() => 1'] }), { ok: true, value: 'back' });
});

test('pdf：导出超过 60 秒算超时，不留下任何文件', async () => {
  const h = await opened({ print: () => new Promise(() => {}) });
  const out = path.join(h.dir, 'slow.pdf');
  const p = h.call({ method: 'pdf', args: [{ path: out }] });
  await h.flush();
  await h.flushLong(60000);
  const r = await p;
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('60 秒'), JSON.stringify(r));
  assert.equal(fs.existsSync(out), false);
  assert.equal(fs.existsSync(out + '.tmp'), false);
  assert.equal(h.alive(), 1);                                      // 页面还在
});

test('waitForFunction：壳内轮询，条件函数抛错算未满足，直到为真', async () => {
  let n = 0;
  const h = await opened({ exec: async (js) => {
    n += 1;
    if (n < 3) throw new Error('not ready');                       // 元素还没出现，页面里的函数抛错
    return vm.runInNewContext(js, { document: { querySelector: () => ({}) } });
  } });
  const r = await h.run({ method: 'waitForFunction',
                          args: ['() => !!document.querySelector(".ok")', { timeout: 5000 }] });
  same(r, { ok: true, value: true });
  assert.ok(n >= 3);                                                // 前两次失败后继续轮询
});

test('waitForFunction：超时', async () => {
  const h = await opened({ exec: async () => false });
  const r = await h.run({ method: 'waitForFunction', args: ['() => false', { timeout: 1000 }] });
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('等待条件超时（1000 毫秒）'), JSON.stringify(r));
  const r2 = await h.run({ method: 'waitForFunction', args: ['() => false', { timeout: 999999 }] });
  assert.ok(String(r2.err).includes('120000'), '上限 120 秒');       // 再大也夹到 120 秒
});

test('pdf：输出路径的校验', async () => {
  const h = await opened();
  for (const [o, what] of [[{ path: 'rel/a.pdf' }, '绝对路径'], [{ path: path.join(h.dir, 'a.txt') }, '.pdf'],
                           [{ path: path.join(h.dir, 'no', 'dir', 'a.pdf') }, '父目录不存在']]) {
    const r = await h.run({ method: 'pdf', args: [o] });
    assert.equal(r.ok, false, JSON.stringify(o));
    assert.ok(String(r.err).includes(what), JSON.stringify(r));
  }
  assert.equal(h.live().seen.print.length, 0);
});

test('pdf：选项换算成打印选项，单位换算成英寸；先写 .tmp 再改名', async () => {
  const h = await opened();
  const out = path.join(h.dir, 'out.pdf');
  const r = await h.run({ method: 'pdf', args: [{
    path: out, printBackground: true, preferCSSPageSize: true, tagged: true,
    margin: { top: '0', right: 0, bottom: '0px', left: '0mm' },
    width: '720px', height: '960px' }] });
  same(r, { ok: true, value: out });
  assert.deepEqual(JSON.parse(JSON.stringify(h.live().seen.print[0])), {
    printBackground: true, preferCSSPageSize: true, generateTaggedPDF: true,
    pageSize: { width: 7.5, height: 10 },
    margins: { top: 0, right: 0, bottom: 0, left: 0 } });
  assert.ok(fs.readFileSync(out, 'utf8').startsWith('%PDF'));
  assert.equal(fs.existsSync(out + '.tmp'), false);                 // 不留半截的临时文件
  // 确实是「先写 .tmp 再改名」，不是直接写目标文件（直接写的话中途失败会留下打不开的半截 PDF）
  const writes = h.fsLog.filter((x) => x[0] !== 'renameSync' || x[1].endsWith('.pdf.tmp'));
  assert.deepEqual(writes.map((x) => x[0]), ['writeFileSync', 'renameSync']);
  assert.equal(writes[0][1], out + '.tmp');
  assert.deepEqual(writes[1].slice(1), [out + '.tmp', out]);

  // format 走 pageSize 字符串；页边距的纯数字按英寸；pt / cm / mm 各自换算
  const out2 = path.join(h.dir, 'out2.pdf');
  await h.run({ method: 'pdf', args: [{ path: out2, format: 'A4',
                                         margin: { top: 1, right: '72pt', bottom: '2.54cm', left: '25.4mm' } }] });
  const o2 = h.live().seen.print[1];
  assert.equal(o2.pageSize, 'A4');
  assert.deepEqual(Object.values(o2.margins).map((v) => Math.round(v * 1e6)), [1000000, 1000000, 1000000, 1000000]);
  assert.equal(fs.existsSync(out2), true);
  // 认不出的尺寸、负的页边距 → 报错，不导出
  for (const o of [{ width: 'wide' }, { height: '-5px' }, { margin: { top: -1 } }]) {
    const bad = await h.run({ method: 'pdf', args: [Object.assign({ path: path.join(h.dir, 'x.pdf') }, o)] });
    assert.equal(bad.ok, false, JSON.stringify(o));
    assert.ok(String(bad.err).includes('尺寸'), JSON.stringify(bad));
  }
  assert.equal(fs.existsSync(path.join(h.dir, 'x.pdf')), false);
  // 只给一边：另一边用 Chromium 的默认纸型（自审 S-2）
  await h.run({ method: 'pdf', args: [{ path: path.join(h.dir, 'w.pdf'), width: '720px' }] });
  same(h.live().seen.print[2].pageSize, { width: 7.5, height: 11 });
  await h.run({ method: 'pdf', args: [{ path: path.join(h.dir, 'h.pdf'), height: '300mm' }] });
  same(h.live().seen.print[3].pageSize, { width: 8.5, height: 300 / 25.4 });
  // 壳没映射的选项报回去，不静默丢弃（自审 B-24）
  const r3 = await h.run({ method: 'pdf', args: [{ path: path.join(h.dir, 'i.pdf'), scale: 0.5, pageRanges: '1' }] });
  same(r3, { ok: true, value: path.join(h.dir, 'i.pdf'), ignored: ['scale', 'pageRanges'] });
  // 目标被占用、改名失败：.tmp 收走，说的是人话（自审 S-6）
  const busy = path.join(h.dir, 'busy.pdf');
  const realRename = h.sandbox.fs.renameSync;
  h.sandbox.fs.renameSync = () => { throw Object.assign(new Error('EPERM: locked'), { code: 'EPERM' }); };
  try {
    const bad = await h.run({ method: 'pdf', args: [{ path: busy }] });
    assert.equal(bad.ok, false);
    assert.ok(String(bad.err).includes('正被别的程序占用'), JSON.stringify(bad));
    assert.equal(fs.existsSync(busy + '.tmp'), false);
    assert.equal(fs.existsSync(busy), false);
  } finally { h.sandbox.fs.renameSync = realRename; }});

test('addScriptTag / addStyleTag：只接受 http(s) 地址，加载不上返回 false', async () => {
  const h = await opened({ exec: async () => true });
  same(await h.run({ method: 'addScriptTag', args: [{ url: 'https://cdn.example/katex.min.js' }] }),
               { ok: true, value: true });
  assert.ok(h.live().seen.exec.some((js) => js.includes('katex.min.js') && js.includes('createElement("script")')));
  same(await h.run({ method: 'addStyleTag', args: [{ url: 'https://cdn.example/k.css' }] }),
               { ok: true, value: true });
  same(await h.run({ method: 'addScriptTag', args: [{ url: 'file:///D:/x.js' }] }),
               { ok: true, value: false });
  const h2 = await opened({ exec: async () => { throw new Error('offline'); } });
  same(await h2.run({ method: 'addStyleTag', args: [{ url: 'https://cdn.example/k.css' }] }),
               { ok: true, value: false });                         // 内网不通只是告警，不抛错
});

test('setViewportSize 与 close', async () => {
  const h = await opened();
  assert.equal((await h.run({ method: 'setViewportSize', args: [{ width: 720 }] })).ok, false);
  assert.equal((await h.run({ method: 'setViewportSize', args: [{ width: 720, height: 5 }] })).ok, false);
  same(await h.run({ method: 'setViewportSize', args: [{ width: 720, height: 1200 }] }), { ok: true, value: null });
  same(h.win().sizes, [[720, 1200]]);
  // 改完视口等一帧再返回（自审 S-17）
  assert.ok(h.live().seen.exec.some((js) => js.includes('requestAnimationFrame')));  same(await h.run({ method: 'close' }), { ok: true });
  assert.equal(h.win().destroyed, true);
  same(await h.run({ method: 'close' }), { ok: true });      // 重复关也是 ok
});

test('空闲太久自动关窗（壳侧的保险）', async () => {
  const h = await opened();
  assert.equal(h.win().destroyed, false);
  await h.flushLong();                                              // 推进 180 秒的空闲定时器
  assert.equal(h.win().destroyed, true);
});

// ---------------------------------------------------------------------
// 前端中继（core/sense.js；全盘模块化阶段 3 M2 自 sense.js 迁入）
// ---------------------------------------------------------------------

function relay(fcShell) {
  const src = read('web/js/core/sense.js');
  const a = src.indexOf('function relayHtml2Pdf(item) {');
  const body = src.slice(a, src.indexOf('\n}\n', a) + 3);
  const log = [];
  let wake = null;
  // 中继函数自己不返回 promise：等它把结果回传给后端（也就是 fetch 被调用）才算完。
  // 壳桥桩与 core/shell.js 同义：`get raw()` 返回 window.fcShell || null（三端契约
  // 那条用例钉着真实实现就是这个写法，桩不另立口径）
  const ctx = { Promise, String,
                shell: { get raw() { return fcShell || null; } },
                fetch: async (url, opt) => {
                  log.push([url, JSON.parse(opt.body)]);
                  if (wake) wake();
                  return {};
                } };
  vm.createContext(ctx);
  vm.runInContext(body, ctx);
  const send = (item) => {
    // 实现被改坏、不回传的话，这里会永远等下去：加一道短守卫，让它明说原因，
    // 而不是靠外层的测试超时（Node 24 里超时的用例不计入 fail，容易被当成通过）
    let timer = null;
    const done = new Promise((res, rej) => {
      wake = res;
      timer = setTimeout(() => rej(new Error('中继没有把结果回传给后端（fetch 没被调用）')), 3000);
    });
    ctx.__item = item;
    vm.runInContext('relayHtml2Pdf(__item)', ctx);
    return done.finally(() => clearTimeout(timer));
  };
  const fire = (item) => { ctx.__item = item; vm.runInContext('relayHtml2Pdf(__item)', ctx); };
  return { log, send, fire, ctx };
}

test('前端中继：把 method 与 args 转给壳，结果回传给后端', async () => {
  const shell = [];
  const r = relay({ htmlToPdfCall: async (req) => { shell.push(req); return { ok: true, value: 42 }; } });
  await r.send({ req_id: 'r1', action: 'html2pdf', method: 'evaluate', args: ['() => 1'], extra: '忽略' });
  same(shell[0], { method: 'evaluate', args: ['() => 1'] });       // 只转 method 与 args
  same(r.log, [['/api/doc/page/report', { req_id: 'r1', ok: true, value: 42 }]]);
  const cases = [
    [async () => ({ ok: false, err: '页面加载失败：x' }), { req_id: 'r2', ok: false, err: '页面加载失败：x' }],
    [() => Promise.reject(new Error('ipc broke')), { req_id: 'r3', ok: false, err: 'ipc broke' }],
    [() => { throw new Error('sync broke'); }, { req_id: 'r4', ok: false, err: 'sync broke' }],
    [async () => undefined, { req_id: 'r5', ok: false, err: '壳没有返回结果' }],
    [() => ({ ok: true, value: { nested: [1, 'a', null] } }),
     { req_id: 'r6', ok: true, value: { nested: [1, 'a', null] } }],
  ];
  for (const [impl, want] of cases) {
    const c = relay({ htmlToPdfCall: impl });
    await c.send({ req_id: want.req_id, action: 'html2pdf', method: 'init', args: [] });
    same(c.log, [['/api/doc/page/report', want]]);
  }
});

test('前端中继：没有壳的界面什么都不做（自审 B-4）', async () => {
  // AI 浏览器、网页标签里打开的工具界面也连着这条 SSE，但没有 fcShell。
  // 它们要是也回传一句「不支持」，会抢在壳的前面把等待方叫醒，open 必败
  for (const sh of [undefined, {}, { htmlToPdfCall: 'not a function' }]) {
    const r = relay(sh);
    r.fire({ req_id: 'r', action: 'html2pdf', method: 'init', args: [] });
    await new Promise((res) => setTimeout(res, 30));
    assert.equal(r.log.length, 0);
  }
});

test('前端中继：壳没映射的导出选项原样带回；回传失败留一条痕迹', async () => {
  const r = relay({ htmlToPdfCall: async () => ({ ok: true, value: 'D:/x.pdf', ignored: ['scale'] }) });
  await r.send({ req_id: 'r1', action: 'html2pdf', method: 'pdf', args: [] });
  same(r.log, [['/api/doc/page/report', { req_id: 'r1', ok: true, value: 'D:/x.pdf', ignored: ['scale'] }]]);
  const warned = [];
  r.ctx.console = { warn: (...a) => warned.push(a.map(String).join(' ')) };
  r.ctx.fetch = async () => Promise.reject(new Error('backend gone'));
  r.fire({ req_id: 'r2', action: 'html2pdf', method: 'init', args: [] });
  await new Promise((res) => setTimeout(res, 30));
  assert.equal(warned.length, 1);
  assert.ok(warned[0].includes('backend gone'));
});

// ---------------------------------------------------------------------
// 页面对象（skills/_shared/fc-page.js）
// ---------------------------------------------------------------------

function pageModule(env) {
  // 模块在加载时读环境变量：复制一份到工程内的 .temp，带着想要的环境再 require。
  // 写之前同样过一遍「临时目录在工程内」的自检（自审 S-18：原先只有 tmpdir() 做）
  const file = path.join(insideTemp(), `fc-page.${process.pid}.${Math.random()}.cjs`);
  fs.copyFileSync(path.join(ROOT, 'skills', '_shared', 'fc-page.js'), file);
  const saved = { BASE: process.env.FC_BACKEND_URL, TOKEN: process.env.FC_DOC_TOKEN };
  for (const k of ['FC_BACKEND_URL', 'FC_DOC_TOKEN']) delete process.env[k];
  Object.assign(process.env, env);
  try { return createRequire(import.meta.url)(file); } finally {
    for (const k of ['FC_BACKEND_URL', 'FC_DOC_TOKEN']) delete process.env[k];
    fs.rmSync(file, { force: true });
    if (saved.BASE) process.env.FC_BACKEND_URL = saved.BASE;
    if (saved.TOKEN) process.env.FC_DOC_TOKEN = saved.TOKEN;
  }
}

async function fakeBackend(handler) {
  const log = [];
  const srv = http.createServer((req, res) => {
    let body = '';
    req.on('data', (c) => { body += c; });
    req.on('end', () => {
      const j = JSON.parse(body || '{}');
      log.push({ url: req.url, token: req.headers['x-fc-token'], ua: req.headers['user-agent'], body: j });
      res.setHeader('Content-Type', 'application/json');
      handler(req.url, j, res);
    });
  });
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));          // 本机回环的随机端口，不联网
  return { srv, log, url: `http://127.0.0.1:${srv.address().port}` };
}

test('页面对象：不在 AI 会话里（没有令牌）给出明确的中文原因', async () => {
  const { launchPage } = pageModule({});
  // 视口不合法：还没联网就拒绝
  for (const viewport of [{ width: 720 }, { width: 'a', height: 100 }, { width: NaN, height: 100 }, 5]) {
    await assert.rejects(launchPage({ viewport }), (e) => e.code === 'bad_args' && e.message.includes('viewport'),
                         JSON.stringify(viewport));
  }
  const page = await launchPage({ viewport: { width: 720, height: 1200 } });
  await assert.rejects(page.goto('file:///D:/nope.html'),
                      (e) => e.code === 'no_env' && /AI 会话/.test(e.message) && /FC_DOC_TOKEN/.test(e.message));
  await page.close();                                               // 没建过会话：不抛
});

test('页面对象：launchPage 不联网，第一次 goto 才建会话；参数原样送达后端', async () => {
  const be = await fakeBackend((url, j, res) => {
    if (url === '/api/doc/page/open') res.end(JSON.stringify({ ok: true, session_id: 'S1' }));
    else if (url === '/api/doc/page/close') res.end(JSON.stringify({ ok: true }));
    else res.end(JSON.stringify({ ok: true, value: 'V' }));
  });
  try {
    const { launchPage } = pageModule({ FC_BACKEND_URL: be.url, FC_DOC_TOKEN: 'tok-1' });
    const page = await launchPage({ viewport: { width: 720, height: 1200 } });
    await page.close();
    assert.equal(be.log.length, 0);                                 // launchPage 本身不联网
    // 带空格和中文的本地路径：必须是规范的 file URL
    const html = path.join(tmpdir(), '报 表.html');
    fs.writeFileSync(html, '<html></html>');
    await page.goto(pathToFileURL(html).href);
    assert.equal(be.log.length, 1);
    assert.equal(be.log[0].url, '/api/doc/page/open');
    assert.equal(be.log[0].token, 'tok-1');
    assert.equal(be.log[0].ua, 'SerialConsoleProWebView/1');         // 与 MCP 进程同一个自家标记
    assert.deepEqual(be.log[0].body, { input: html, viewport: { width: 720, height: 1200 } });
    assert.equal(await page.evaluate(() => 1), 'V');
    assert.deepEqual(be.log[1].body, { session_id: 'S1', method: 'evaluate', args: ['() => 1'] });
    await page.evaluate((a) => a, undefined);                        // 显式传 undefined 也带上这个参数
    assert.deepEqual(be.log[2].body.args, ['(a) => a', null]);
    await page.evaluate(() => 1, 7);
    assert.deepEqual(be.log[3].body.args, ['() => 1', 7]);
    await page.pdf({ path: 'D:/x.pdf', printBackground: true });
    assert.deepEqual(be.log[4].body, { session_id: 'S1', method: 'pdf',
                                      args: [{ path: 'D:/x.pdf', printBackground: true }] });
    assert.equal(await page.pdf({ path: 'D:/x.pdf' }), undefined);   // 与带路径的 Puppeteer 一样返回 undefined
    // addScriptTag / addStyleTag：加载成功返回 undefined，加载不上返回 false（不抛）
    let i = be.log.length;
    assert.equal(await page.addScriptTag({ url: 'https://cdn.example/k.js' }), false);   // 假后端回的不是 true
    assert.deepEqual(be.log[i].body, { session_id: 'S1', method: 'addScriptTag',
                                       args: [{ url: 'https://cdn.example/k.js' }] });
    assert.equal(await page.addStyleTag({ url: 'https://cdn.example/k.css' }), false);
    assert.equal(be.log[i + 1].body.method, 'addStyleTag');
    i = be.log.length;
    // 表达式字符串（cover_validate.js 的用法）被包成函数；不是函数、拼错的表达式不发请求就拒绝
    await page.evaluate('1 + 1');
    assert.equal(be.log[i].body.args[0], '(() => (1 + 1))');
    const before = be.log.length;
    for (const [what, p] of [['evaluate', page.evaluate('not a function')],
                             ['waitForFunction', page.waitForFunction('also not a function')],
                             ['evaluate', page.evaluate(42)],
                             ['waitForFunction', page.waitForFunction({})]]) {
      await assert.rejects(p, (e) => e.code === 'bad_args' && e.message.includes(what), what);
    }
    // 空的表达式与拼错的表达式是两个原因，都要说清楚
    await assert.rejects(page.evaluate('  '), (e) => e.code === 'bad_args' && e.message.includes('不能为空'));
    await assert.rejects(page.waitForFunction('x = = 1'),
                        (e) => e.code === 'bad_args' && e.message.includes('不是合法') && e.message.includes('x = = 1'));
    // 非本地地址、不是网页的本地文件，都不发请求
    await assert.rejects(page.goto('https://x/a.html'), (e) => e.code === 'bad_url');
    await assert.rejects(page.goto(pathToFileURL(path.join(ROOT, 'package.json')).href),
                        (e) => e.code === 'bad_url' && e.message.includes('.html'));
    await assert.rejects(page.goto(''), (e) => e.code === 'bad_url');
    assert.equal(be.log.length, before);
    await page.waitForFunction(() => true, { timeout: 1000 });
    assert.deepEqual(be.log[before].body, { session_id: 'S1', method: 'waitForFunction',
                                           args: ['() => true', { timeout: 1000 }] });
    await page.setViewportSize({ width: 720, height: 900 });
    assert.deepEqual(be.log[before + 1].body.args, [{ width: 720, height: 900 }]);
    await page.close();
    assert.deepEqual(be.log[before + 2].body, { session_id: 'S1' });
    await page.close();                                             // 已关：不再发
    await assert.rejects(page.evaluate(() => 1), (e) => e.code === 'no_session');   // 关了之后不能接着用
    assert.equal(be.log.length, before + 3);
  } finally { be.srv.close(); }
});

test('页面对象：后端报错时抛出后端写的中文原因；关窗失败不抛', async () => {
  const be = await fakeBackend((url, j, res) => {
    if (url === '/api/doc/page/close') { res.statusCode = 404; res.end(JSON.stringify({ ok: false })); return; }
    res.statusCode = 401;
    res.end(JSON.stringify({ ok: false, err: '令牌无效：网页转 PDF 只给 AI 会话里的技能脚本用' }));
  });
  try {
    const { launchPage, PageError } = pageModule({ FC_BACKEND_URL: be.url + '/', FC_DOC_TOKEN: 'bad' });
    const page = await launchPage({});
    await assert.rejects(page.goto(pathToFileURL(path.join(ROOT, 'web', 'index.html')).href),
                        (e) => e instanceof PageError && e.code === 'http_401' && /令牌无效/.test(e.message));
    // 建会话失败后补发一条不带 session_id 的 close：后端可能已经把窗口建起来了
  assert.deepEqual(be.log.map((x) => x.url), ['/api/doc/page/open', '/api/doc/page/close']);
  assert.deepEqual(be.log[1].body, {});
    const page2 = await launchPage({});
    // 让建会话成功一次，再让 close 失败
    be.log.length = 0;
    const srv2 = await fakeBackend((url, j, res) => {
      if (url === '/api/doc/page/open') res.end(JSON.stringify({ ok: true, session_id: 'S9' }));
      else { res.statusCode = 500; res.end(JSON.stringify({ ok: false, err: 'boom' })); }
    });
    try {
      const { launchPage: launch2 } = pageModule({ FC_BACKEND_URL: srv2.url, FC_DOC_TOKEN: 't' });
      const p = await launch2({});
      await p.goto(pathToFileURL(path.join(ROOT, 'web', 'index.html')).href);
      await assert.rejects(p.evaluate(() => 1), (e) => /boom/.test(e.message));
      await p.close();                                              // 后端 500：close 仍然安静
      assert.equal(srv2.log.filter((x) => x.url === '/api/doc/page/close').length, 1);
    } finally { srv2.srv.close(); }
  } finally { be.srv.close(); }
});


// ---------------------------------------------------------------------
// 2026-11-30 自审补的用例（S-1 / S-7 / S-8 / S-9 / S-12 / S-16）
// ---------------------------------------------------------------------

test('init：加载超过 20 秒算失败，窗口被销毁，不留孤儿（自审 S-1）', async () => {
  const h = make({ loadFile: () => new Promise(() => {}) });        // loadFile 永不返回
  const html = path.join(tmpdir(), 'slow.html');
  fs.writeFileSync(html, '<html></html>');
  const p = h.call({ method: 'init', args: [{ input: html }] });
  await h.flush();
  await h.flushLong(20000);                                        // 只推进 20 秒的加载守卫
  const r = await p;
  assert.equal(r.ok, false);
  assert.ok(String(r.err).includes('页面加载失败') && String(r.err).includes('20 秒'), JSON.stringify(r));
  assert.equal(h.alive(), 0);                                      // 窗口销毁了
  same(await h.run({ method: 'evaluate', args: ['() => 1'] }),
        { ok: false, err: '没有打开的页面（会话已关闭或已超时）' });
});

test('init：空闲关窗的计时从建窗就开始——加载挂住时也有人收（自审 S-1）', async () => {
  const h = make({ loadFile: () => new Promise(() => {}) });
  const html = path.join(tmpdir(), 'hang.html');
  fs.writeFileSync(html, '<html></html>');
  const p = h.call({ method: 'init', args: [{ input: html }] });
  await h.flush();
  await h.flushLong(180000);                                       // 推进 180 秒的空闲定时器
  assert.equal(h.alive(), 0);
  assert.equal((await p).ok, false);                               // 窗口没了，加载也以失败告终
});

test('init 失败只关自己建的那个窗口，不碰后来的新窗口（自审 S-8）', async () => {
  let rejectFirst = null, calls = 0;
  const h = make({ loadFile: () => {
    calls += 1;
    return calls === 1 ? new Promise((_res, rej) => { rejectFirst = rej; }) : null;
  } });
  const a = path.join(tmpdir(), 'a.html');
  const b = path.join(tmpdir(), 'b.html');
  fs.writeFileSync(a, '<html></html>');
  fs.writeFileSync(b, '<html></html>');
  const first = h.call({ method: 'init', args: [{ input: a }] });  // 旧 init，加载悬着
  await h.flush();
  const w1 = h.win();
  same(await h.run({ method: 'init', args: [{ input: b }] }), { ok: true });   // 新 init 换了窗
  const w2 = h.win();
  assert.notEqual(w2, w1);
  assert.equal(w1.destroyed, true);
  rejectFirst(new Error('Object has been destroyed'));              // 旧 init 的加载这时才失败
  assert.equal((await first).ok, false);
  assert.equal(w2.destroyed, false);                               // 新窗口没被牵连
  assert.equal(h.alive(), 1);
  h.live().program.exec = async () => JSON.stringify('new');
  same(await h.run({ method: 'evaluate', args: ['() => 1'] }), { ok: true, value: 'new' });
});

test('窗口被外部销毁后忘了它；再 init 后调用落在新窗口上（自审 S-7a）', async () => {
  const h = await opened();
  const w1 = h.win();
  w1.destroy();                                                    // 不是经 close()，是窗口自己没了
  same(await h.run({ method: 'evaluate', args: ['() => 1'] }),
        { ok: false, err: '没有打开的页面（会话已关闭或已超时）' });
  await h.run({ method: 'init', args: [{ input: h.html }] });     // 再开一个
  const w2 = h.win();
  assert.notEqual(w2, w1);
  h.live().program.exec = async () => JSON.stringify(w2 === w1 ? 'old' : 'new');
  same(await h.run({ method: 'evaluate', args: ['() => 1'] }), { ok: true, value: 'new' });
});

test('多次调用之后空闲计时从最后一次算起，不会被最早的定时器提前关窗（自审 S-7b）', async () => {
  const h = await opened();
  // 每隔 100 秒调用一次，共 5 次：总时长 500 秒，远超 180 秒的空闲上限
  for (let i = 0; i < 5; i++) {
    await h.flushLong(100000);
    assert.equal(h.alive(), 1, '第 ' + i + ' 次调用前窗口还在');
    await h.run({ method: 'evaluate', args: ['() => 1'] });
  }
  await h.flushLong();                                             // 之后真的闲置了：180 秒后关窗
  assert.equal(h.alive(), 0);
});

test('页面对象：函数源码的判定靠编译，不靠正则认开头（自审 S-9）', async () => {
  const be = await fakeBackend((url, j, res) => {
    if (url === '/api/doc/page/open') res.end(JSON.stringify({ ok: true, session_id: 'S1' }));
    else res.end(JSON.stringify({ ok: true, value: 1 }));
  });
  try {
    const { launchPage, PageError } = pageModule({ FC_BACKEND_URL: be.url, FC_DOC_TOKEN: 't' });
    const page = await launchPage({});
    await page.goto(pathToFileURL(path.join(ROOT, 'web', 'index.html')).href);
    const obj = { m(a) { return a; } };
    for (const fn of [(a = f()) => a, ({ a } = {}) => a, function* gen() { yield 1; },
                      async (x) => x]) {
      await page.evaluate(fn);                                      // 都能发出去
    }
    assert.equal(be.log.filter((x) => x.url === '/api/doc/page/call').length, 4);
    // 对象方法简写、.bind() 过的函数：字符串形式本身不能当函数源码用（发到壳那边
    // 也执行不了），拒绝是对的
    for (const bad of [({ a: 1 }), 42, null, undefined, obj.m, (function () {}).bind(null)]) {
      await assert.rejects(page.evaluate(bad), (e) => e instanceof PageError && e.code === 'bad_args');
    }
  } finally { be.srv.close(); }
});

test('页面对象：另一个会话正占着时排一会儿队，不立刻失败（自审 S-16）', async () => {
  let opens = 0;
  const be = await fakeBackend((url, j, res) => {
    if (url === '/api/doc/page/open') {
      opens += 1;
      if (opens <= 2) { res.statusCode = 409; res.end(JSON.stringify({ ok: false, code: 'busy', err: '已有一个会话' })); return; }
      res.end(JSON.stringify({ ok: true, session_id: 'S1' }));
    } else res.end(JSON.stringify({ ok: true, value: null }));
  });
  try {
    // 把排队上限缩到 600 毫秒、重试间隔 50 毫秒（正常运行是 30 秒 / 2 秒）
    const { launchPage } = pageModule({ FC_BACKEND_URL: be.url, FC_DOC_TOKEN: 't',
                                       FC_PAGE_QUEUE_MS: '600', FC_PAGE_RETRY_MS: '50' });
    const page = await launchPage({});
    await page.goto(pathToFileURL(path.join(ROOT, 'web', 'index.html')).href);   // 第三次成功
    assert.equal(opens, 3);
    assert.equal(be.log.filter((x) => x.url === '/api/doc/page/close').length, 0);   // 排队期间不补关窗
  } finally { be.srv.close(); }
});

test('页面对象：一直 busy 就排到上限为止，不补关窗（自审 S-16 / S-12）', async () => {
  let opens = 0;
  const be = await fakeBackend((url, j, res) => {
    if (url === '/api/doc/page/open') {
      opens += 1;
      res.statusCode = 409; res.end(JSON.stringify({ ok: false, code: 'busy', err: '占着' })); return;
    }
    res.end(JSON.stringify({ ok: true, value: null }));
  });
  try {
    const { launchPage } = pageModule({ FC_BACKEND_URL: be.url, FC_DOC_TOKEN: 't',
                                       FC_PAGE_QUEUE_MS: '300', FC_PAGE_RETRY_MS: '50' });
    const page = await launchPage({});
    await assert.rejects(page.goto(pathToFileURL(path.join(ROOT, 'web', 'index.html')).href),
                        (e) => e.code === 'busy' && e.message === '占着');
    assert.ok(opens >= 3 && opens <= 8, opens);
    assert.equal(be.log.filter((x) => x.url === '/api/doc/page/close').length, 0);
  } finally { be.srv.close(); }
});

test('页面对象：第二次 goto 走 call，地址原样送达（自审 S-7c）', async () => {
  const be = await fakeBackend((url, j, res) => {
    if (url === '/api/doc/page/open') res.end(JSON.stringify({ ok: true, session_id: 'S1' }));
    else res.end(JSON.stringify({ ok: true, value: null }));
  });
  try {
    const { launchPage } = pageModule({ FC_BACKEND_URL: be.url, FC_DOC_TOKEN: 't' });
    const page = await launchPage({});
    const first = pathToFileURL(path.join(ROOT, 'web', 'index.html')).href;
    const second = pathToFileURL(path.join(ROOT, 'web', 'screenshot.html')).href;
    await page.goto(first);
    await page.goto(second);
    assert.equal(be.log.filter((x) => x.url === '/api/doc/page/open').length, 1);   // 只建一次会话
    assert.deepEqual(be.log[1].body, { session_id: 'S1', method: 'goto', args: [second] });
  } finally { be.srv.close(); }
});
