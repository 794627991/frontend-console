'use strict';
/*
 * AI 浏览器脚本工具的隔离端到端用的最小壳（由 tests/test_ai_browser_script.py 起，跑完即退）。
 *
 * 一个从不显示的窗口里放一个 AI 浏览器分区的网页视图——被测的是后端驱动 + 运行器 + Playwright 注入脚本
 * 对真实 Chromium 网页视图的行为，产品壳本身不在这里（它的接线由别的测试钉）。
 *
 * 隔离，每一样都写进报告文件让起它的那一侧核对：
 *   · 用户数据目录、会话目录：调用方给的沙箱路径（app.setPath，在 ready 之前）；
 *   · 调试口：让 Chromium 自选空闲端口（remote-debugging-port=0），实际端口从 <用户数据目录>\DevToolsActivePort 读——
 *     不可能是 9222（那个端口被占着时 Chromium 会换一个；这里根本没往 9222 上指）；
 *   · 窗口 show: false，从不显示、不置顶、不改别人的窗口。
 * 与产品壳同一个口径的后台配置（AI 浏览器视图在窗口不可见时也要能操作）：关掉两个 backgrounding 开关、
 * 关 CalculateNativeWinOcclusion、只给这一个 guest 关 backgroundThrottling、给 guest 挂常驻帧订阅。
 * 帧订阅不能省：实测不挂时这个窗口里点击与键盘照常到达，但鼠标移动不产生悬停、滚轮不滚动（页面收不到
 * wheel 事件）；挂上就都正常。产品壳本来就挂着。
 *
 * 参数：electron.exe <本文件> '<JSON：{ userData, url, report }>'
 */
const { app, BrowserWindow } = require('electron');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');

const cfg = JSON.parse(process.argv[process.argv.length - 1]);
app.setPath('userData', cfg.userData);
app.setPath('sessionData', cfg.userData);
app.commandLine.appendSwitch('remote-debugging-port', '0');
app.commandLine.appendSwitch('remote-debugging-address', '127.0.0.1');
app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion');
app.commandLine.appendSwitch('disable-renderer-backgrounding');
app.commandLine.appendSwitch('disable-background-timer-throttling');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function readPort(deadline) {
  // Chromium 选好端口后写这个文件：第一行端口号，第二行浏览器 target 的路径
  const p = path.join(cfg.userData, 'DevToolsActivePort');
  while (Date.now() < deadline) {
    try {
      const n = parseInt(fs.readFileSync(p, 'utf8').split('\n')[0], 10);
      if (n > 0) return n;
    } catch (e) { /* 还没写出来 */ }
    sleep(50)
  }
  throw new Error('调试口一直没就绪（DevToolsActivePort 没出现）');
}

function listTargets(port) {
  return new Promise((resolve, reject) => {
    http.get({ host: '127.0.0.1', port, path: '/json/list', timeout: 2000 }, (res) => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (c) => { body += c; });
      res.on('end', () => {
        try { resolve(JSON.parse(body)); } catch (e) { reject(e); }
      });
    }).on('error', reject).on('timeout', function () { this.destroy(new Error('超时')); });
  });
}

function hostPage(url) {
  const webview = '<webview partition="persist:fc-ai-browser" src="' + url + '" style="width:1200px;height:800px;border:0"></webview>';
  return '<!doctype html><meta charset="utf-8"><title>e2e</title><body style="margin:0">' + webview + '</body>';
}

app.whenReady().then(async () => {
  // 宿主页的选项与 guest 的加固项照产品壳 openWindow 的同一组（webviewTag、guest 无 preload、sandbox、
  // contextIsolation、不开 nodeIntegration），只多一个「从不显示」
  const win = new BrowserWindow({ show: false, width: 1200, height: 800,
    webPreferences: { contextIsolation: true, webviewTag: true } });
  let wcId = null;
  const framed = new Set();
  win.webContents.on('will-attach-webview', (e, prefs) => {
    delete prefs.preload;
    prefs.nodeIntegration = false;
    prefs.nodeIntegrationInSubFrames = false;
    prefs.contextIsolation = true;
    prefs.sandbox = true;
    prefs.webSecurity = true;
    prefs.allowRunningInsecureContent = false;
    prefs.backgroundThrottling = false;
  });
  win.webContents.on('did-attach-webview', (e, wc) => {
    wcId = wc.id;
    // 常驻帧订阅，与产品壳同一个做法：窗口不可见时网页视图照样出帧（同一个 guest 这个事件会来不止一次，只挂一次）
    if (!framed.has(wc.id)) {
      framed.add(wc.id);
      wc.beginFrameSubscription(false, () => {});
    }
  });
  await win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(hostPage(cfg.url)));
  const deadline = Date.now() + 30000;
  const port = readPort(deadline);
  let guest = null;
  let seen = [];
  while (Date.now() < deadline && !guest) {
    try {
      const all = await listTargets(port);
      seen = all.map((t) => ({ type: t.type, url: t.url }));
      guest = all.find((t) => t.type === 'webview' && String(t.url || '').startsWith(cfg.url));
    } catch (e) { /* 还没起来 */ }
    if (!guest) await sleep(100);
  }
  if (!guest) throw new Error('网页视图的 target 一直没出现；调试口上看到的是 ' + JSON.stringify(seen));
  fs.writeFileSync(cfg.report, JSON.stringify({
    userData: app.getPath('userData'), port, targetId: guest.id, wcId, guestUrl: guest.url,
    pid: process.pid, visible: win.isVisible(), focused: win.isFocused(), title: guest.title || '',
    // 这个进程自己看到的用户目录与临时目录：调用方拿它们核对都在沙箱里
    seen: { homedir: os.homedir(), tmpdir: os.tmpdir(), APPDATA: process.env.APPDATA,
            LOCALAPPDATA: process.env.LOCALAPPDATA, USERPROFILE: process.env.USERPROFILE,
            TEMP: process.env.TEMP, TMP: process.env.TMP, HOME: process.env.HOME },
  }));
}).catch((e) => {
  try { fs.writeFileSync(cfg.report, JSON.stringify({ error: String(e && e.message || e) })); } catch (e2) { /* 写不出报告：调用方等超时 */ }
  app.exit(3);
});
// 所有窗口都关了也不退：由调用方决定什么时候结束（它还要用网页视图）
app.on('window-all-closed', () => {});
