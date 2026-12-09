// ============================================================
// 文档渲染引擎（2026-11-26）——pptx / xlsx 的新渲染实现
//
// 用户令（D01/D02/D04）：pptx 用 @aiden0z/pptx-renderer、xlsx 用
// @extend-ai/react-xlsx 的 wasm 引擎，默认打开一律只读；主界面标签页里
// 现有的 office 预览一并换新引擎（一套引擎两处用）；xlsx 自研编辑网格退役。
//
// **两个库都按 Step 0 实测的形态接**（V02/V03 的结论）：
//  · pptx-renderer 1.4.0 是自包含单文件（2.26MB，零外部 import），直接 import。
//  · xlsx-engine 的 dist 里有 5 个裸模块引用、还残留 process.env.NODE_ENV，
//    靠 index.html 的 importmap + window.process 替身解决。**不要**再把 dist
//    原样拷进来指望能用——实测必炸（见文档 10.2 的 V02 结论）。
//
// 与旧引擎的关系：本模块只做「渲染」，不碰 OnlyOffice 编辑链（D03 要求原样
// 不动）、不碰 PDF（A01 保持现有 pdf.js 链）。
// ============================================================

// 两个库都是几 MB 的 ES module：并发打开两个文档时只 import 一次。
//
// **路径必须是相对本模块文件的**（`../..` 回到站点根），不能写
// `vendor/...`——`import()` 的说明符按**模块文件位置**解析，不是按页面 URL。
// 实测踩过：写成 `vendor/pptx-renderer/...` 会被解析成
// `/web/js/vendor/pptx-renderer/...` → 404，报「缺少依赖」。
const _PPTX_URL = new URL('../../../vendor/pptx-renderer/aiden0z-pptx-renderer.browser.es.js',
                          import.meta.url).href;
const _XLSX_URL = new URL('../../../vendor/xlsx-engine/vanilla.js', import.meta.url).href;

// 两个库都是几 MB 的 ES module：并发打开两个文档时只 import 一次
let _pptxMod = null, _xlsxMod = null;
// 开着的 PPT 宿主：拖分屏时要把它们的宽度冻住（<pptx-freeze>）
const _pptxHosts = new Set();

function _loadPptx() {
  if (!_pptxMod) _pptxMod = import(/* @vite-ignore */ _PPTX_URL);
  return _pptxMod;
}

function _loadXlsx() {
  if (!_xlsxMod) _xlsxMod = import(/* @vite-ignore */ _XLSX_URL);
  return _xlsxMod;
}

// 统一错误文案：库的异常多是英文栈，直接给用户看没意义
function _errText(e) {
  const m = (e && (e.message || e.reason && e.reason.message)) || String(e || '');
  if (/process is not defined/.test(m)) {
    return 'xlsx 引擎初始化失败：缺少运行环境替身（index.html 的 window.process）';
  }
  if (/Failed to resolve module specifier/.test(m)) {
    return 'xlsx 引擎缺少依赖：' + m.replace(/.*module specifier\s*/i, '');
  }
  if (/Failed to fetch dynamically imported module/.test(m)) {
    return '渲染库文件加载失败——vendor 目录可能不完整（' + m.slice(-80) + '）';
  }
  return m.slice(0, 300);
}

// ---------------------------------------------------------------
// pptx：PptxViewer 列表模式（按需挂载，大 PPT 不会一次渲染全部）
// 返回 { dispose() }，供关闭标签时清理（AC-1.12 要求无残留定时器/监听）
// ---------------------------------------------------------------
export async function openPptx(container, buf, opts) {
  opts = opts || {};
  const mod = await _loadPptx();
  const Viewer = mod.PptxViewer;
  if (!Viewer) throw new Error('pptx-renderer 里没有 PptxViewer 导出');

  const viewer = new Viewer(container, {
    fitMode: opts.fitMode || 'contain',
    // pdfjs 只在 PPT 内嵌 EMF 里含 PDF 时才用到（回退路径）。指向本地 vendor，
    // 不联网；关掉 cmap/standardFont 是它们不是必需，且能省一次 404。
    pdfjs: { workerSrc: '/vendor/pdfjs/pdf.worker.min.js',
             cMapUrl: false, standardFontDataUrl: false },
    onSlideError: (i, e) => {
      // 单页失败不该让整份文档白屏：把失败页号记到容器上，界面层统一提示
      (container.__slideErrors || (container.__slideErrors = [])).push(i + 1);
      if (window.console) console.warn('[pptx] 第 ' + (i + 1) + ' 页渲染失败:', e);
    },
    onRenderComplete: () => { if (opts.onDone) opts.onDone(); },
  });

  await viewer.open(new Uint8Array(buf));
  container.__pptxViewer = viewer;
  _pptxHosts.add(container);

  return {
    kind: 'pptx',
    // **总页数**取 presentation.slides.length（PptxViewer 的 slideCount
    // getter）。旧码用「已挂载的张数」——列表模式只有视口附近几张，页数恒偏小
    // （2026-11-26 评审 B3）。
    slideCount: viewer.slideCount || 0,
    mountedCount: (viewer.getMountedSlides && viewer.getMountedSlides().length) || 0,
    errors: container.__slideErrors || [],
    // **文本索引走 library 的 getTextIndex**（a706 评审 B3）：列表模式下只有
    // 视口附近的幻灯片挂载了内容，读 DOM 的 innerText 拿不到首屏之外的文本。
    // 索引基于整个 presentation，与渲染状态无关。返回项形如
    //   {slideIndex, nodeId, nodePath, nodeType, textKind, text, bounds, rowIndex?, cellIndex?}
    // slideIndex 从 0 起；nodePath 形如 `slides/2/nodes/<id>` / `.../rows/0/cells/1`。
    getTextIndex: (o) => {
      try { return (viewer.getTextIndex ? viewer.getTextIndex(o || {}) : []) || []; }
      catch (_) { return []; }
    },
    // 库自带的全量搜索（同样不依赖 DOM）。返回项在上述字段上再加
    // matchStart / matchEnd / snippet。传字符串默认转义、大小写不敏感。
    searchText: (q, o) => {
      try { return (viewer.searchText ? viewer.searchText(q, o || {}) : []) || []; }
      catch (_) { return []; }
    },
    goToSlide: (i) => viewer.goToSlide(i),
    setFitMode: (m) => viewer.setFitMode(m),
    setZoom: (p) => viewer.setZoom(p),
    // 用户令 D01「默认打开一律只读」：这个库本身就是只读渲染器，无编辑入口
    dispose() {
      // **库有公开的 destroy()**（评审 B3 更正了我的旧注释）。不调它会把
      // ResizeObserver 与若干 window resize 监听留在原地（Viewer.d.ts 的
      // resizeObserver / windowResizeHandler），反复开标签会累积。
      try { if (typeof viewer.destroy === 'function') viewer.destroy(); } catch (_) {}
      try { container.innerHTML = ''; } catch (_) {}
      try { delete container.__pptxViewer; } catch (_) {}
      _pptxHosts.delete(container);
    },
  };
}

// <pptx-freeze>
/** 拖分屏分隔条期间把开着的 PPT 宿主的宽度冻住（on 为假时放开）。渲染库一见宿主宽度变了
 *  就把整份文档从头重建（清空、再按新宽度重排每一页）——它不是 CSS 缩放。拖动的每一帧
 *  宽度都在变，就是每一帧都在重建整个 PPT。宿主宽度不变，库就不会动；松手后放开，它才
 *  按新宽度重建一次。冻住的时候宿主可能比面板宽，那一段由样式裁掉（docview.css）。 */
function freezePptxHosts(hosts, on) {
  for (const host of hosts) {
    if (!host || !host.style) continue;
    if (on) {
      if (host.dataset.fcFrozen) continue;       // 已经冻着：别拿现在的宽度再冻一次
      host.dataset.fcFrozen = '1';
      host.dataset.fcFrozenWas = host.style.width;   // 冻结前的内联宽度：放开时原样还回去
      host.style.width = host.getBoundingClientRect().width + 'px';
    } else if (host.dataset.fcFrozen) {          // 只放开自己冻的
      host.style.width = host.dataset.fcFrozenWas || '';
      delete host.dataset.fcFrozen;
      delete host.dataset.fcFrozenWas;
    }
  }
}
// </pptx-freeze>

// 拖分屏的开始 / 结束由 subpane.js 发在 document 上（fc-split-drag）：开始冻住、结束放开
document.addEventListener('fc-split-drag', (e) => {
  freezePptxHosts(_pptxHosts, !!(e.detail && e.detail.on));
});

// ---------------------------------------------------------------
// xlsx：createXlsxViewer（vanilla 入口，不依赖 React）
//
// **接口形态是照 vendor 源码核过的**（2026-11-26 评审 B2，此前 V04 的结论是错的）：
//   · `createXlsxViewer` 返回的是 `XlsxViewer` 类实例，暴露
//     `element / getController() / setOptions() / reload() / subscribe() / destroy()`。
//     **没有 `controller` 属性**——旧码读 `viewer.controller` 恒 undefined，
//     于是定位恒失败、缩放无效、大纲全空。
//   · 控制器是 React 那层 useMemo 出来的对象，字段名：`sheets / tabs /
//     activeSheetIndex / setActiveSheetIndex / getCellSnapshotAsync /
//     getRowsBatchAsync / zoomScale / setZoomScale`。**没有 activeSheet /
//     setActiveSheet / activateSheet**（旧码用的这几个都不存在）。
//   · `readOnly` 默认 false 且带工具栏——D01 要求默认全只读，必须显式传 true。
//   · 控制器**有批量读**：`getRowsBatchAsync(工作表索引, 起始行, 行数)`
//     （V04 说「只有单格接口」是误判，那才是 units 文本全空的原因）。
//     **但它由 `isWorkerBacked` 门控**（a706 评审 B2-2）：未启用时这些字段是
//     undefined，真正逐格读的是 `getCellDisplayValue`（同步 wasm）。所以
//     `docview/xlsx.js` 的 buildUnits 走的是同步逐格路径——这里别再把
//     「有批量接口」当成「一定走批量」。
// ---------------------------------------------------------------
export async function openXlsx(container, buf, opts) {
  opts = opts || {};
  const mod = await _loadXlsx();
  if (!mod.createXlsxViewer) throw new Error('xlsx-engine 里没有 createXlsxViewer 导出');

  const el = document.createElement('div');
  el.className = 'ov-xlsx-host';
  el.style.cssText = 'position:absolute;inset:0;';
  container.appendChild(el);

  const viewer = mod.createXlsxViewer(el, {
    file: new Uint8Array(buf),
    // 只读（D01 用户令：默认打开一律只读，唯一编辑途径是 OnlyOffice）
    readOnly: true,
    // **工具栏必须保留**（2026-11-27 用户实测事故：多表 Excel 没法切表了）。
    // vendor 的 `DefaultToolbar` 里装着 **sheet 选项卡**（`tabs.length > 1`
    // 时渲染 SegmentedControl）以及缩放/下载按钮，`showDefaultToolbar: false`
    // 会把它们整条一起拿掉。我上一轮为了对齐 6.1.2「关掉工具栏」加了这一行，
    // 直接导致多页工作簿无法切页——主界面和 AI 面板都是。
    // 现在保持 true（即默认值，这里显式写出来提醒别再关）。
    // 只读模式下工具栏的编辑按钮本来就是禁用的，不影响 D01。
    showDefaultToolbar: true,
    // 右键菜单仍是纯编辑入口，留着只是干扰（读不到内容的菜单项），关掉。
    enableContextMenu: false,
    ...(opts.extra || {}),
  });
  if (viewer && viewer.ready && typeof viewer.ready.then === 'function') {
    await viewer.ready;
  }
  container.__xlsxViewer = viewer;

  // 控制器是**异步**交出来的（createViewer 内部 root.render 之后才 publish）。
  // 这里等到它出现再返回；超时也不锁死——`controller` 用 getter 每次现取
  // （2026-11-27 实测：28KB / 7 表能拖到 6 秒以上，快照 null 会让
  //  units / outline / 查找**全空且不报错**）。
  // 控制器是**异步**交出来的（createViewer 内部 root.render 之后才 publish）。
  //
  // **不要缓存快照**（2026-11-27 真机实测，D:\doc 的 7 表 xlsx）：库的
  // `getController()` 在 publish 早期会先返回一个 `sheets: []` 的空壳，
  // 之后换成真控制器——**两次返回的不是同一个对象**。旧实现把第一次拿到
  // 的快照存进 handle，于是 `sheets` 恒为 0、units / outline / 查找全空
  // （且不报错）。
  // 现在先等它出现（尽早返回、让调用方能开始渲染），但 handle 上的
  // `controller` 是 getter，每次现问库。
  await _waitController(viewer, opts.controllerWaitMs || 8000);
  const C = () => {
    try { return (viewer && viewer.getController) ? viewer.getController() : null; }
    catch (_) { return null; }
  };
  const sheetOf = (idx) => {
    try {
      const list = (C() && C().sheets) || [];
      return list[idx] || null;
    } catch (_) { return null; }
  };
  const idxNow = () => { const c2 = C(); return (c2 && Number.isInteger(c2.activeSheetIndex)) ? c2.activeSheetIndex : 0; };

  return {
    kind: 'xlsx',
    get controller() { return C(); },
    // **getter，不是快照**（2026-11-30 评审 P3）：原来这里是 `sheetName: ...` 的
    // 普通属性，打开时求值一次，用户切表后永远显示第一张表的名字。
    get sheetName() { return (sheetOf(idxNow()) || {}).name || ''; },
    // 2026-11-27 a706 评审 P3：`readCell` / `readRows` 已删——全仓无调用方，
    // 且它们的 `getCellDisplayValue(表索引, 行, 列)` 签名是错的（vendor 真实
    // 签名是 `({row, col})` 且只读活动表）。真正要读内容的地方在
    // `docview/xlsx.js` 的 buildUnits，它自己切表 + 用正确签名。
    // 切表：真实接口是 setActiveSheetIndex（旧码的 setActiveSheet 不存在）
    setSheetIndex: (i) => {
      const c2 = C();
      if (!c2 || typeof c2.setActiveSheetIndex !== 'function') return null;
      try { return c2.setActiveSheetIndex(i); } catch (_) { return null; }
    },
    sheets: () => { const c2 = C(); return (c2 && c2.sheets) || []; },
    dispose() {
      // 必须调库的 destroy()——只清 innerHTML 会把 wasm 堆和 worker 留在原地，
      // 每次自动重载遗弃一份（评审 B2 末条）。
      try { if (viewer && typeof viewer.destroy === 'function') viewer.destroy(); } catch (_) {}
      try { container.innerHTML = ''; } catch (_) {}
      try { delete container.__xlsxViewer; } catch (_) {}
    },
  };
}

/** 等控制器就绪。vendor 的 createViewer 在 root.render 之后 queueMicrotask
 *  才 publish 控制器，所以刚构造完取到 null 是正常的。
 *
 *  **超时不要返回 null 就完事**（2026-11-27 真机实测）：4 秒对 28KB / 7 个
 *  工作表的表够用，但同一份表在 wasm 冷启动时能拖到 6 秒以上——`openXlsx`
 *  的 handle 里 `controller: null` 一旦定死，后续 `_syncOutline` 全空
 *  （units / outline / 查找全废，而且不报错）。现在先等满 ms，拿不到就返回
 *  null，由调用方的 getter 每次现取、等库自己 publish。 */
async function _waitController(viewer, ms) {
  const t0 = Date.now();
  const get = () => { try { return (viewer && viewer.getController) ? viewer.getController() : null; } catch (_) { return null; } };
  for (;;) {
    const c = get();
    if (c) return c;
    if (Date.now() - t0 >= ms) return null;
    await new Promise(r => setTimeout(r, 60));
  }
}

// ---------------------------------------------------------------
// 统一入口：按类型挑引擎。返回 null 表示「本模块不管这种类型」
//（pdf / docx / 图片仍走 office-viewer.js 的既有链路）
// ---------------------------------------------------------------
export async function openDocument(container, kind, buf, opts) {
  try {
    if (kind === 'ppt') return await openPptx(container, buf, opts);
    if (kind === 'excel') return await openXlsx(container, buf, opts);
    return null;
  } catch (e) {
    throw new Error(_errText(e));
  }
}

const OfficeEngine = { openDocument, openPptx, openXlsx, errText: _errText };

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { OfficeEngine };
