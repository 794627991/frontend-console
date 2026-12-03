// core/shell.js —— 壳桥的唯一入口（全盘模块化阶段 3.1）
//
// window.fcShell 由 electron/preload.js 的 contextBridge.exposeInMainWorld 注入。
// 它存在的条件有两个：跑在 Electron 壳里，且 preload 版本匹配。浏览器直接开
// http://127.0.0.1:<端口>/ 时根本没有它——所以形态判定必须是**运行时**探测：
// 不能固化成模块求值期的常量，也不能靠 __HG_HEADLESS__ 之类的后端旗标
// （壳连到非 headless 后端时二者不一致，win-controls.js 有过「三钮全死」的教训）。
//
// 调用方约定（业务代码不再直接摸 window.fcShell）：
//   shell.available        是否跑在壳里——形态分支用（有浏览器形态的回退路径时判它）
//   shell.raw              桥对象本身，无壳时 null（需要把桥当对象传给别的代码时用）
//   shell.has(name)        壳里且有这个方法——preload 版本不匹配的防御。
//                          返回值被使用、或者守卫后面还挂着别的前置动作
//                          （如 listening = true）的调用点，必须先判它
//   shell.xxx(...args)     转调 window.fcShell.xxx；无壳 / 无该方法时安全空转：
//                          同步方法返回 undefined，Promise 类返回已解决的 undefined
//
// 下面的方法清单与 preload.js 的 exposeInMainWorld('fcShell', {...}) 逐一对齐。
// 那边加减方法时这里同步改（tests/test_shell_bridge.py 钉着两侧一致）。
const raw = () => window.fcShell || null;
const fn = (name) => { const s = raw(); return s && typeof s[name] === 'function' ? s[name] : null; };
// 同步 / fire-and-forget（ipcRenderer.send）：无壳返回 undefined
const call = (name, ...args) => { const f = fn(name); return f ? f(...args) : undefined; };
// ipcRenderer.invoke：无壳返回已解决的 undefined——调用方的 .then / await 不必判空
const invoke = (name, ...args) => { const f = fn(name); return f ? Promise.resolve(f(...args)) : Promise.resolve(undefined); };

export const shell = {
  get available() { return !!raw(); },
  get raw() { return raw(); },
  has: (name) => !!fn(name),

  // ---- 窗口控制 ----
  // 'min' | 'max'（toggle 语义，终态经 onState 推回）| 'close'（托盘语义）
  winCtl: (act) => call('winCtl', act),
  // 立即取一次窗态 {max:boolean}
  getState: () => invoke('getState'),
  // 订阅窗态推送（maximize/unmaximize 事件 → {max:boolean}）
  onState: (cb) => call('onState', cb),

  // ---- 通用能力 ----
  // 打开 DevTools（后端日志窗「原 F12」按钮的壳形态通道，独立窗）
  openDevtools: () => call('openDevtools'),
  // 通用「另存为」：返回 '' = 用户取消；对话框出错则 reject
  saveAs: (opts) => invoke('saveAs', opts),
  // 拖放文件的绝对路径（Electron 32 起 File.path 移除，webUtils 是唯一正道）
  pathForFile: (f) => call('pathForFile', f),
  // 文件关联双击（--open-file）：壳解析 argv 后推给前端智能分发
  onOpenFile: (cb) => call('onOpenFile', cb),
  // 在线升级：后端下载好安装包后请壳去装，壳校验不过时把原因推给前端
  onUpdateFailed: (cb) => call('onUpdateFailed', cb),

  // ---- 截图覆盖窗 ----
  openSnip: () => invoke('openSnip'),
  // 截图页 ↔ 壳握手：hello = listener 就绪；ready = 底图画完（壳此刻才 show）；fail = 通知壳隐藏
  snipHello: () => call('snipHello'),
  snipReady: () => call('snipReady'),
  snipFail: (reason) => call('snipFail', reason),
  onSnipArm: (cb) => call('onSnipArm', cb),
  snipHwnds: () => invoke('snipHwnds'),

  // ---- 网页标签页 / AI 浏览器 ----
  // guest（webview）里 window.open / target=_blank 的路由落点
  onWebTabOpen: (cb) => call('onWebTabOpen', cb),
  // AI 浏览器分屏的 <webview> dom-ready 后交出 webContentsId → 壳报后端登记；返回 {ok, err?}
  aiBrowserAttach: (wcId) => invoke('aiBrowserAttach', wcId),
  onAiBrowserOpenUrl: (cb) => call('onAiBrowserOpenUrl', cb),
  // 网页转 PDF（D14）：后端经 SSE 推来的一条调用，主界面原样转给壳；
  // req 形如 { method, args }，返回 { ok, value? } 或 { ok:false, err }
  htmlToPdfCall: (req) => invoke('htmlToPdfCall', req),

  // ---- 下载中心 ----
  // 取消一个进行中的下载（返回是否已发出取消）；设置里改了下载目录后让壳立刻重取
  dlCancel: (id) => invoke('dlCancel', id),
  dlRefresh: () => call('dlRefresh'),

  // ---- 密码保存 / 填充（存储在主进程 safeStorage；提示里只带 origin / user）----
  onPwSavePrompt: (cb) => call('onPwSavePrompt', cb),
  pwSave: (id) => invoke('pwSave', id),
  pwDiscard: (id) => invoke('pwDiscard', id),
  // 选择式填充：点登录框 → 主进程推候选（无密码）→ 用户选中后 pwFill 才下发密码
  onPwSuggest: (cb) => call('onPwSuggest', cb),
  onPwSuggestHide: (cb) => call('onPwSuggestHide', cb),
  pwFill: (id, index) => invoke('pwFill', id, index),
  pwSuggestClose: (id) => invoke('pwSuggestClose', id),
  // 站点菜单：当前页已存密码的列表 / 显示 / 删除 / 填充
  pwSiteList: (origin) => invoke('pwSiteList', origin),
  pwSiteReveal: (origin, user) => invoke('pwSiteReveal', origin, user),
  pwSiteDelete: (origin, user) => invoke('pwSiteDelete', origin, user),
  pwSiteFill: (body) => invoke('pwSiteFill', body),
};
