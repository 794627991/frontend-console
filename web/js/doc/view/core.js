// ============================================================
// docview / core —— DocInstance：生命周期、顶栏、横幅、错误态、变更轮询
//
// 设计原则 P1（文档 5.2）：引擎不依赖任何一个宿主的状态对象。主界面标签页
// 与 harness 分屏都只是「一个容器」，本文件不认识 connections / conn / _sub，
// 宿主把容器交进来，实例自己管自己。
//
// 生命周期（6.2.9）：
//   建立 → parse+render（只有首屏被看见时才真的渲染）
//   切走 → display:none，实例保留，**变更轮询暂停**
//   切回 → 恢复轮询，容器尺寸变了就重新适宽
//   关闭 → destroy()：停轮询、断开 ResizeObserver、销毁渲染器、移除监听
//
// 文件变更（6.1.8）：revision = `大小:修改时间毫秒`；活动实例每 4 秒查一次，
// 页面不可见时跳过。变了出横幅，**不自动重载**（A09）。
// ============================================================

import { openOfficeFile } from '../office-viewer.js';
import { smartOpen } from '../../core/file-open.js';
import { kindOfPath, parseLocator, formatLocator, KIND_IMAGE } from './anchor.js';
import { docxOutline, docxUnits, pdfOutline, pdfUnits, pptxOutline, pptxUnits,
         xlsxOutline, xlsxUnits, imageOutline } from './outline.js';
import { findTextRange, paintRanges, clearHighlight, scrollRangeIntoView } from './hl.js';
import { httpErrorText } from './text.js';
import { esc } from './esc.js';

const POLL_MS = 4000;
const MAX_BYTES = 100 * 1024 * 1024;   // 统一 100MiB（6.1.9）

/** 各渲染器注册表。加载顺序：docview/index.js 先 import 各渲染器再 import core。 */
const RENDERERS = {};

export function registerRenderer(kind, factory) {
  RENDERERS[kind] = factory;
}

/** 渲染器接口（6.1.1）：parse / render / goTo / highlight / find / viewState / destroy。
 *  opts.session：() => 当前会话号，宿主交进来的（harness 分屏给的是当前会话），视图状态
 *  上报时带着它——引擎不认识宿主的会话状态。 */
export async function mount(container, opts) {
  const path = String(opts.path || '');
  const kind = opts.kind || kindOfPath(path);
  if (!kind) throw new Error('不支持的文档类型：' + path);
  if (!RENDERERS[kind]) throw new Error('没有 ' + kind + ' 的渲染器');
  return new DocInstance(container, { ...opts, path, kind });
}

/**
 * **后台解析一份文档**：装进一个不在页面上的容器，解析完交出去，调用方读完
 * `info` 必须自己 `destroy()`。
 *
 * 用途（2026-11-30 第三轮评审 P1-4）：`read_document` / `search_document`
 * 未命中索引时后端要一份解析结果，而这件事**不该动用户正在看的面板**——
 * 既不切标签、不展开分屏，也不顶掉 AI 标签里已经打开的文档。
 *
 * 容器**故意不挂进 document**：`display:none` 的离屏容器会被 canvas 类渲染
 * 器判成不可见（xlsx 的 wasm 初始化对尺寸敏感），挂在文档外则只是不布局。
 */
export function mountDetached(path) {
  const host = document.createElement('div');
  host.className = 'dv-pane-host';
  host.setAttribute('data-dv-detached', '1');
  return mount(host, { path: String(path || ''), kind: kindOfPath(path), host: 'detached' });
}

class DocInstance {
  constructor(container, opts) {
    this.container = container;
    this.path = opts.path;
    this.kind = opts.kind;
    this.host = opts.host || 'main';
    /** 「这一份记在哪个会话名下」的读取函数，宿主交进来的（见 mount）；没交就不属于任何会话 */
    this._session = typeof opts.session === 'function' ? opts.session : null;
    this.title = this.path.split(/[\\/]/).pop();
    this.info = { path: this.path, kind: this.kind, title: this.title,
                  bytes: 0, revision: '', units: [], outline: [] };
    this._listeners = {};
    this._destroyed = false;
    this._pollTimer = 0;
    this._pollWarm = 0;
    this._reloadingNow = false;
    this._ro = null;
    /** 是否当前激活的标签。非激活时不做变更轮询（评审 B4）。 */
    this._active = true;
    this._viewTimer = 0;
    this._lateTimer = 0;
    this._renderer = null;
    this._at = '';
    this._buildShell();
    this.ready = this._load(opts);
  }

  // ---------- 事件 ----------

  on(ev, cb) {
    (this._listeners[ev] || (this._listeners[ev] = [])).push(cb);
    return this;
  }

  /** 有没有谁接了这个事件。渲染器据此决定走宿主（如 open-path）还是给出降级提示——
   *  事件怎么存是这一层的私事，渲染器别去摸 _listeners。 */
  hasListeners(ev) {
    return (this._listeners[ev] || []).length > 0;
  }

  _emit(ev, arg) {
    for (const cb of this._listeners[ev] || []) {
      try { cb(arg); } catch (e) { console.warn('[docview] 监听器抛错', ev, e); }
    }
  }

  // ---------- 骨架（6.2.7） ----------

  _buildShell() {
    const root = document.createElement('div');
    root.className = 'dv-root';
    root.innerHTML = `
      <div class="dv-bar">
        <span class="dv-name" title="${esc(this.path)}">${esc(this.title)}</span>
        <span class="dv-pos"></span>
        <span class="dv-spacer"></span>
        <span class="dv-find-wrap" hidden>
          <input class="dv-find" type="search" placeholder="查找" spellcheck="false">
          <span class="dv-find-n"></span>
          <button class="btn ghost dv-find-prev" title="上一个（Shift+Enter）">上</button>
          <button class="btn ghost dv-find-next" title="下一个（Enter）">下</button>
        </span>
        <button class="btn ghost dv-find-btn" title="面板内查找">查找</button>
        <button class="btn ghost dv-open-tab" title="在主界面标签页打开（唯一的编辑入口在那里）">在主界面打开</button>
      </div>
      <div class="dv-note" hidden><span class="dv-note-t"></span><span class="dv-note-x" title="关闭说明">✕</span></div>
      <div class="dv-body"><div class="dv-status">正在加载…</div></div>
    `;
    this.container.appendChild(root);
    this.root = root;
    this.bodyEl = root.querySelector('.dv-body');
    this.posEl = root.querySelector('.dv-pos');
    this.noteEl = root.querySelector('.dv-note');

    // 文件名点击复制路径（6.2.7）
    root.querySelector('.dv-name').onclick = () => {
      const t = this.path;
      try {
        navigator.clipboard.writeText(t).then(
          () => this._flashName('已复制路径'), () => {});
      } catch (_) {}
    };
    root.querySelector('.dv-open-tab').onclick = async () => {
      // 文档查看器不认的类型（md / txt / json：主界面里它们归编辑器，不归 Office 标签）
      // 走文件分发中心——否则这个按钮对它们静默失效。openOfficeFile 是 async，
      // 「不认」是一个值为 false 的 Promise，必须等出来再判。
      if ((await openOfficeFile(this.path)) === false) smartOpen(this.path);
    };
    root.querySelector('.dv-note-x').onclick = () => { this.noteEl.hidden = true; };

    // 查找框（200ms 防抖，回车循环，对照 4.2.11）
    const findBtn = root.querySelector('.dv-find-btn');
    const findWrap = root.querySelector('.dv-find-wrap');
    const findInput = root.querySelector('.dv-find');
    findBtn.onclick = () => {
      findWrap.hidden = !findWrap.hidden;
      if (!findWrap.hidden) { findInput.focus(); findInput.select(); }
    };
    let ft = 0;
    findInput.oninput = () => {
      clearTimeout(ft);
      ft = setTimeout(() => this.find(findInput.value, false), 200);
    };
    // 2026-11-26 用户实测：「查找作用？点了关键字，点查找，也不能跳转啊！
    // 没有跳转的相关 UI 啊」。原实现有滚动，但（a）没有上/下一次的按钮，
    // 用户不知道还能再点，（b）首次输入时 _findIdx 就自增到第 2 个，
    // 看起来像「没跳到第一个」。现在：输入 = 从第 1 处开始；Enter = 下一处；
    // Shift+Enter / 「上」= 上一处。
    findInput.onkeydown = (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        this.find(findInput.value, true, e.shiftKey ? -1 : +1);
      }
      if (e.key === 'Escape') { findWrap.hidden = true; this._findIdx = null; clearHighlight('dv-hit'); }
    };
    root.querySelector('.dv-find-next').onclick = () => this.find(findInput.value, true, +1);
    root.querySelector('.dv-find-prev').onclick = () => this.find(findInput.value, true, -1);
    this._findInput = findInput;
    this._findN = root.querySelector('.dv-find-n');

    // 内容区滚动 → 更新位置提示（6.2.7；2026-11-27 起 docx 也显示页码）
    this._onScroll = () => { if (!this._scrollRaf) this._scrollRaf = requestAnimationFrame(() => {
      this._scrollRaf = 0;
      this._updatePos();
    }); };
    this.bodyEl.addEventListener('scroll', this._onScroll, { passive: true });

    // Ctrl + 滚轮缩放（2026-11-26 用户令：「正常 word、pdf 都应该有 ctrl+
    // 鼠标滚轮放大才对啊！」）。之前没有任何滚轮处理，浏览器默认的
    // ctrl+滚轮会缩放**整个应用界面**——而 Electron 里那个默认行为被禁用，
    // 所以表现成「完全没反应」。这里自己接：按文档区缩放，不动应用界面。
    this._onWheel = (e) => {
      if (!e.ctrlKey) return;              // 普通滚轮保持滚动
      // **xlsx 不接 Ctrl+滚轮**（2026-11-27 用户令：「excel 的 ctrl+鼠标滚轮，
      // 导致直接显示异常，excel 可以不用加这个功能，本身就是平铺，显示很正常了，
      // 调整大小之后反而异常了，excel 的 ctrl+鼠标滚轮去掉！」）。
      // 它的引擎缩放会重排整张网格，缩放后行列错位。直接放行，交给引擎自己。
      if (this.kind === 'xlsx') return;
      if (!this._renderer || typeof this._renderer.zoom !== 'function') return;
      e.preventDefault();                  // 阻止浏览器整页缩放
      // deltaY < 0 = 向上滚 = 放大
      const step = e.deltaY < 0 ? +1 : -1;
      // **先注册重涂回调再缩放**：PDF 的 zoom() 会同步取走已注册的回调，
      // 缩完再注册就只能等下一次（a706 评审 P2/P3）。
      this._repaintAfterZoom();
      try {
        this._zoomPct = this._renderer.zoom(step);
      } catch (_) { return; }
      this._showZoomToast();
    };
    // passive: false —— 要 preventDefault 必须显式声明，否则浏览器忽略它
    this.bodyEl.addEventListener('wheel', this._onWheel, { passive: false });

    // 容器尺寸变化重新适宽（6.2.8，防抖 150ms）
    if (typeof ResizeObserver !== 'undefined') {
      let rt = 0;
      this._ro = new ResizeObserver(() => {
        clearTimeout(rt);
        rt = setTimeout(() => {
          if (this._destroyed) return;
          if (this._renderer && typeof this._renderer.resize === 'function') this._renderer.resize();
        }, 150);
      });
      this._ro.observe(this.container);
    }
    this._resizeTimer = 0;
  }

  _flashName(text) {
    const el = this.root.querySelector('.dv-name');
    if (!el) return;
    const old = this.title;
    el.textContent = text;
    setTimeout(() => { if (el.isConnected) el.textContent = old; }, 1200);
  }

  _status(html) {
    const el = this.bodyEl.querySelector('.dv-status');
    if (el) { if (html) { el.innerHTML = html; } else el.remove(); return el; }
    if (!html) return null;
    const d = document.createElement('div');
    d.className = 'dv-status';
    d.innerHTML = html;
    this.bodyEl.insertBefore(d, this.bodyEl.firstChild);
    return d;
  }

  // ---------- 加载 ----------

  async _load(opts) {
    try {
      const bytes = await this._fetchBytes();
      if (this._destroyed) return this;
      this.info.bytes = bytes.byteLength;
      this.buf = bytes;   // 渲染器按 inst.buf 取原始字节（docx/xlsx/pptx/image）
      this.info.revision = await this._revisionOf();

      const factory = RENDERERS[this.kind];
      const renderer = await factory(this, { bytes, opts: opts || {} });
      if (this._destroyed) { try { renderer.destroy(); } catch (_) {} return this; }
      this._renderer = renderer;

      // parse 产出大纲与 units
      if (typeof renderer.parse === 'function') {
        const parsed = await renderer.parse(bytes, this);
        if (parsed) {
          this.info.outline = parsed.outline || [];
          this.info.units = parsed.units || [];
          this.info.blocks = parsed.blocks || [];
        }
      }

      this._status('');
      if (typeof renderer.render === 'function') await renderer.render(this.bodyEl, this);
      // **渲染途中被销毁要二次释放**（2026-11-30 评审 P1-8）：`destroy()` 在
      // 等待渲染期间已经跑过一次，那时 `render` 还没建好资源（pptx 的
      // ResizeObserver、xlsx 的 worker），事后再建出来的那份没人释放。
      if (this._destroyed) { try { renderer.destroy(); } catch (_) {} return this; }

      // **装载完成后重放建实例期间记下的锚点**（2026-11-30 评审 P1-6）。
      // 调用方（ensureTab / _loadInto / openInHarness）在 `mount()` 返回时就
      // 调 `locate(at)`，那一刻 `_renderer` 还是 null，`locate` 只记下 `_at`
      // 不定位；不在这里重放，`open_document(path, at)` / 点锚点链接 /
      // 恢复会话带 at 全都「记了但没去」。`_autoReload`（:340）一直有重放，
      // 首装路径漏了。
      if (this._at && typeof renderer.goTo === 'function') {
        const loc0 = parseLocator(this.kind, this._at);
        if (loc0) {
          try { renderer.goTo(loc0, this); } catch (e) {
            console.warn('[docview] 装载后重放锚点失败', e);
          }
        }
      }
      this._startPoll();
      this._emit('ready', this);
      this._updatePos();
      return this;
    } catch (e) {
      if (this._destroyed) return this;
      const msg = (e && e.message) || String(e);
      this._status('<div class="office-err">' + esc(msg) + '</div>');
      this._emit('error', msg);
      throw e;
    }
  }

  async _fetchBytes() {
    const r = await fetch('/api/office/read?path=' + encodeURIComponent(this.path));
    if (!r.ok) {
      // 后端拒绝时把原因写在响应体里（「文本文件超过 8MB 上限，请用编辑器打开」「转换失败
      // （需要安装 Word…）」）。只报状态码的话，用户看到的是「读取失败（HTTP 400）」，
      // 该怎么办那句被丢在路上。读不出说明再退回状态码
      throw new Error((await httpErrorText(r)) || '文件读取失败（HTTP ' + r.status + '）');
    }
    const buf = await r.arrayBuffer();
    if (buf.byteLength > MAX_BYTES) {
      throw new Error('文件超过 100MB（' + (buf.byteLength / 1048576).toFixed(0) + 'MB），请用资源管理器打开');
    }
    return buf;
  }

  /** revision = `大小:修改时间毫秒`（6.1.8）。
   *  **必须与后端 src/doc_store.revision_of 完全一致**——历史的坑：原来读
   *  /api/file_info 的 mtime（秒，浮点），前端算 `x*1000` 四舍五入得
   *  1748916100，后端 `int(round(x*1000))` 得 1748916099852，两串不等 →
   *  每次 search/read 都判缓存失效、重新等前端解析，工具侧 504 超时。
   *  现在统一走 /api/doc/stat，它给的就是后端算好的字符串。 */
  async _revisionOf() {
    try {
      const r = await fetch('/api/doc/stat?path=' + encodeURIComponent(this.path));
      const j = await r.json();
      if (j && j.ok && j.revision) return String(j.revision);
    } catch (_) {}
    return '';
  }

  // ---------- 文件变更：自动同步 ----------
  //
  // 2026-11-26 用户令（针对「文件已在磁盘上更改」横幅）：
  //   「如果必须要有，首先要正确，其次关闭能不能放在和忽略通行？或者直接
  //    去掉？反正 AI 改的，只要能同步就行了？不用让我知道吧？自动重新加载
  //    不就行了？」
  //
  // 结论：**去掉横幅，改成自动重载**。理由：
  //   · 这层预览是只读的，用户没有未保存的编辑会被这次重载破坏；
  //   · 变更只可能来自外部（AI 或别的程序），用户要的是「看到最新的」，
  //     不是「被问一句要不要看」；
  //   · 横幅本身还占掉一大块纵向空间，窄分屏里代价更大。
  //
  // 保留最小心的部分：**重载保留用户位置**（锚点）与滚动比例，否则正在
  // 读的文档被刷回顶端，比不刷新还糟。

  _startPoll() {
    this._stopPoll();
    // 两轮预热：刚加载完的那一次比对没有意义（基线还没稳住）
    this._pollWarm = 2;
    this._pollTimer = setInterval(() => this._pollOnce(), POLL_MS);
  }

  _stopPoll() {
    if (this._pollTimer) { clearInterval(this._pollTimer); this._pollTimer = 0; }
  }

  async _pollOnce() {
    if (this._destroyed || !this._pollTimer) return;
    if (this._reloadingNow) return;
    // 非激活标签不轮询（评审 B4 / 闲时审计 F12）：开 8 个标签时旧码每 4 秒
    // 打 8 次 /api/doc/stat。激活状态由 harness-pane 通过 setActive 维护；
    // 未接的地方保持默认 true（主界面形态照旧）。
    if (!this._active) return;
    // 页面不可见时跳过（6.1.8）
    if (document.visibilityState === 'hidden') return;
    const rev = await this._revisionOf();
    if (this._destroyed || !rev) return;
    if (this._pollWarm > 0) {
      this._pollWarm -= 1;
      this.info.revision = rev;
      return;
    }
    if (rev === this.info.revision) return;
    // 图片变了也没什么可重载的
    if (this.kind === KIND_IMAGE) return;
    await this._autoReload(rev);
  }

  /** 文件在磁盘上变了：静默重载并尽量回到原来的位置。 */
  async _autoReload(newRev) {
    if (this._reloadingNow || this._destroyed) return;
    this._reloadingNow = true;
    // 记下当前位置：有锚点用锚点，否则用滚动比例（模态里都够用）
    const keepAt = this._at || '';
    const body = this.bodyEl;
    const ratio = body && body.scrollHeight > body.clientHeight
      ? body.scrollTop / (body.scrollHeight - body.clientHeight) : 0;
    try {
      await this.reload();
      if (this._destroyed) return;
      // 传进来的版本可能已经过期：装载的是磁盘上「当时」的字节，装载途中文件又被
      // 改过的话，内容比这个版本新。_matchesRevision 会拿实际装载到的字节数对出来
      // （对不上就判「不是这一版」；新旧大小恰好相同的除外），下一次轮询或推送会
      // 再重载一次把它对齐——这里是已知的自愈窗口，不是标记错了就算完
      this.info.revision = newRev || await this._revisionOf();
      // 还原位置：优先锚点（精确），退回滚动比例（近似）
      let restored = false;
      if (keepAt) {
        try { restored = !!(this.locate(keepAt) || {}).found; } catch (_) {}
      }
      if (!restored && ratio > 0.001 && this.bodyEl) {
        const b = this.bodyEl;
        b.scrollTop = Math.round((b.scrollHeight - b.clientHeight) * ratio);
      }
    } catch (e) {
      // 重载失败不能把原来的文档弄没——错误态已由 _load 铺好
      if (window.console) console.warn('[docview] 自动重载失败', e);
    } finally {
      this._reloadingNow = false;
    }
  }

  /** 面板里这一份是不是 rev 那一版：版本号要对上，取到的字节数也要对上版本号里
   *  的那个（装载途中文件又被改过时，版本号是改完之后的、内容是改完之前的——
   *  只比版本号看不出来）。 */
  _matchesRevision(rev) {
    if (String(this.info.revision || '') !== String(rev || '')) return false;
    // 取到 0 个字节（空文件）也是实数：`bytes || ''` 把它变成空串，对不上版本号里的
    // 「0」，空文件的同一版就恒判「不是这一版」、每次推送都白重载一遍。只有没取到才算空
    return String(this.info.bytes == null ? '' : this.info.bytes) === String(rev).split(':')[0];
  }

  /**
   * 把面板里这一份带到后端认定的那一版（rev = `大小:修改时间毫秒`），返回是否重载了。
   *
   * 「边做边看」的必经之路：文档监视在 AI 每次落盘后都推一次 doc_open，而
   * harness-pane 的 `ensureTab` 对同一路径**只复用实例**（那是为了让 AI 反复
   * open_document 同一份时不把用户顶回第 1 页）。没有这一步，改了版的文档在面板里
   * 还是第一次打开的那一版，onOpenRequest 回传给后端的也是旧内容——后端再拿它
   * 当这一版的索引存起来，AI 的 read_document 读到的就是旧的。
   * 轮询（_pollOnce）指望不上：有两轮预热会吞掉刚打开那几秒的新版，图片压根不重载，
   * 标签不在前台时也不跑。
   */
  async syncTo(rev) {
    rev = String(rev || '');
    if (!rev || this._destroyed) return false;
    if (this._matchesRevision(rev)) return false;
    // 轮询触发的重载可能正在路上：等它落地再判断，别两路同时重载
    for (let i = 0; i < 400 && this._reloadingNow && !this._destroyed; i++) {
      await new Promise((r) => setTimeout(r, 50));
    }
    if (this._destroyed || this._matchesRevision(rev)) return false;
    await this._autoReload(rev);
    return true;
  }

  // ---------- 对外接口 ----------

  /** 滚到锚点。锚点文本或 Locator 都接受。返回 { found, at }。 */
  locate(anchor) {
    if (!anchor) return { found: false, at: '' };
    const loc = typeof anchor === 'string' ? parseLocator(this.kind, anchor) : anchor;
    if (!loc) return { found: false, at: '' };
    const at = formatLocator(loc);
    this._at = at;
    let ok = false;
    if (this._renderer && typeof this._renderer.goTo === 'function') {
      try { ok = this._renderer.goTo(loc, this) !== false; } catch (e) {
        console.warn('[docview] goTo 失败', e); ok = false;
      }
    }
    this._updatePos();
    this._emit('location', { at, found: ok });
    return { found: ok, at };
  }

  /** 只判定锚点是否有对应元素，**不滚动、不高亮**。
   *  show_in_viewer 要逐个回报 found，不能拿 reveal 去试——那会互相覆盖高亮。 */
  probe(anchor) {
    const loc = typeof anchor === 'string' ? parseLocator(this.kind, anchor) : anchor;
    if (!loc) return false;
    if (this._renderer && typeof this._renderer.probe === 'function') {
      try { return !!this._renderer.probe(loc, this); } catch (_) { return false; }
    }
    // 没有 probe 实现的渲染器：用 revealTarget 拿元素但不涂
    if (this._renderer && typeof this._renderer.revealTarget === 'function') {
      try { return !!this._renderer.revealTarget(loc, '', this); } catch (_) { return false; }
    }
    return false;
  }

  /** show_in_viewer：滚到第一个目标，高亮全部，显示说明条。 */
  reveal(targets, note, seq) {
    const list = (targets || []).filter(t => t && t.anchor);
    if (!list.length) return { found: false, at: '' };
    // 同一 seq 用户关掉后不再弹（6.2.7）
    if (seq != null && this._dismissedSeq === seq) return { found: false, at: '' };

    const ranges = [];
    // 迟到的高亮（PDF 目标页懒渲染，文字层要等页面画完才有）：
    // 本轮的 paintLate 都往这里塞，flush 时一次性涂，避免后到的覆盖先到的。
    this._lateRanges = ranges;
    let firstAt = '', any = false;
    for (const t of list) {
      const loc = parseLocator(this.kind, t.anchor);
      if (!loc) continue;
      const at = formatLocator(loc);
      if (!firstAt) firstAt = at;
      if (this._renderer && typeof this._renderer.revealTarget === 'function') {
        const r = this._renderer.revealTarget(loc, t.quote, this);
        if (r) {
          if (r.range) ranges.push(r.range);
          if (r.el) { r.el.classList.add('dv-revealed'); any = true; }
          if (r.range) any = true;
        }
      }
    }
    if (ranges.length) {
      clearHighlight('dv-reveal');
      paintRanges(ranges, 'dv-reveal');
    }
    // 记下本轮的目标，供缩放重画后重涂（a706 评审 P2/P3：PDF 缩放会清掉
    // 文字层，已有的 quote 高亮随之失效，既不重绘也不重涂）
    this._revealReq = { targets: list.map(t => ({ anchor: t.anchor, quote: t.quote })) };
    if (firstAt) this.locate(firstAt);
    if (note) {
      const t = this.noteEl.querySelector('.dv-note-t');
      t.textContent = String(note).slice(0, 500);
      this.noteEl.hidden = false;
      this._noteSeq = seq;
      this.noteEl.querySelector('.dv-note-x').onclick = () => {
        this.noteEl.hidden = true;
        if (seq != null) this._dismissedSeq = seq;
      };
    }
    this._updatePos();
    // **_lateRanges 不能在同步返回时清掉**（a706 评审 B7）：PDF 的补涂挂在
    // `renderPage(n).then(...)` 上，必然晚于这里。而 `show_in_viewer` 的
    // schema 根本没有 `seq`，AI 按 schema 调用时它是 null——原来 `seq == null`
    // 就清空，等于把**正常路径**的迟到高亮全部丢弃，只有手动传 seq 的
    // 非标准调用才生效（我上一轮的信测试就是这么误判通过的）。
    // 现在只在一段时间后清（下一轮 reveal 也会重建它），且不依赖 seq。
    clearTimeout(this._lateTimer);
    this._lateTimer = setTimeout(() => { this._lateRanges = null; }, 15000);
    return { found: any, at: firstAt };
  }

  /** 渲染器在**本轮 reveal 之后**才拿到 Range 时调这个（PDF 懒渲染）。
   *  往本轮的 _lateRanges 里追加并重涂——不能各自 paintRanges，后者会整体
   *  替换 CSS.highlights 里那把 key，后到的会把先到的冲掉。 */
  paintLate(range, name) {
    const key = name || 'dv-reveal';
    if (key !== 'dv-reveal') { paintRanges([range], key); return; }
    const arr = this._lateRanges;
    if (!arr) return;              // 本轮已结束（用户切走了）
    arr.push(range);
    paintRanges(arr, 'dv-reveal');
  }

  /** 面板内查找。返回 { found, count }（异步时是 Promise）。
   *  @param {boolean} step  是否在已有结果里前后移动（Enter / 上 / 下）
   *  @param {number}  dir   +1 下一处、-1 上一处（step 时生效）
   *  渲染器可以提供 `findAsync(quote)`——PDF 的文字层是懒建的，同步 findAll
   *  在页面还没渲染时必然返回空（用户实测：「点查找也不能跳转」），
   *  所以 PDF 用异步版：先按已缓存的页文本找出命中页、渲染该页、再取 Range。 */
  async find(quote, step, dir) {
    const q = String(quote || '').trim();
    if (!q) { clearHighlight('dv-hit'); if (this._findN) this._findN.textContent = ''; return { found: false, count: 0 }; }
    // 查询词变了 → 结果作废，必须重算（否则挪位置是在老结果上转圈）
    if (this._findQ !== q) { this._findIdx = null; }
    this._findQ = q;
    const token = (this._findToken = (this._findToken || 0) + 1);
    clearHighlight('dv-hit');
    // **锚点式查找**（xlsx）：网格是 canvas，没有 DOM Range 可信手涂。
    // 渲染器提供 `findAnchors(q)` 时走这条：结果是一串锚点字符串，
    // 「跳转」= 逐个 goTo，**不涂高亮**。原来把字符串塞进 paintRanges，
    // `new Highlight('Sheet1!A1')` 直接抛 TypeError（2026-11-27 实测），
    // 整个查找功能崩掉（a706 评审 B2-4）。
    const R0 = this._renderer;
    if (R0 && typeof R0.findAnchors === 'function') {
      let ats = [];
      try { ats = R0.findAnchors(q, this) || []; } catch (_) { ats = []; }
      if (this._destroyed || token !== this._findToken) return { found: false, count: 0 };
      if (!ats.length) {
        if (this._findN) this._findN.textContent = '无匹配';
        this._findIdx = null;
        return { found: false, count: 0 };
      }
      this._findAt = ats;
      if (step && this._findIdx != null) {
        this._findIdx = ((this._findIdx + (dir || 1)) % ats.length + ats.length) % ats.length;
      } else {
        this._findIdx = 0;
      }
      try { this.locate(ats[this._findIdx]); } catch (_) {}
      if (this._findN) this._findN.textContent = (this._findIdx + 1) + '/' + ats.length;
      return { found: true, count: ats.length };
    }
    let hits = [];
    const R = this._renderer;
    if (R && typeof R.findAsync === 'function') {
      try { hits = (await R.findAsync(q, this)) || []; } catch (_) { hits = []; }
      // 期间用户又改了关键字 → 这次结果作废
      if (this._destroyed || token !== this._findToken) return { found: false, count: 0 };
    } else if (R && typeof R.findAll === 'function') {
      try {
        const rs = R.findAll(q, this) || [];
        // 只收 Range（AbstractRange 判定）——渲染器若返回字符串锚点，说明
        // 它该改用 findAnchors，这里静默丢弃而不是让 paintRanges 抛错。
        for (const r of rs) if (r && typeof r === 'object' && r.startContainer) hits.push(r);
      } catch (_) {}
    }
    if (!hits.length) {
      // DOM 全量：按块逐个找（一次 findTextRange 只给第一处）
      const blocks = this.bodyEl.querySelectorAll('p, li, td, th, h1, h2, h3, h4, h5, h6, article, section');
      for (const b of blocks) {
        const r = findTextRange(b, q, true);
        if (r) hits.push(r);
      }
    }
    if (!hits.length) {
      if (this._findN) this._findN.textContent = '无匹配';
      this._findIdx = null;
      return { found: false, count: 0 };
    }
    paintRanges(hits, 'dv-hit');
    if (step && this._findIdx != null) {
      const n = hits.length;
      this._findIdx = ((this._findIdx + (dir || 1)) % n + n) % n;
    } else {
      this._findIdx = 0;
    }
    // **必须等一帧再滚**：高亮刚涂上、布局可能还没结算，直接量 rect 会拿到
    // 旧位置（尤其 docx 的 transform 缩放）。聚焦那一条用 dv-hit-cur 标出来，
    // 让用户一眼看出「当前跳到的是这一处」。
    const cur = hits[this._findIdx];
    this.bodyEl.querySelectorAll('.dv-hit-cur').forEach(el => el.classList.remove('dv-hit-cur'));
    requestAnimationFrame(() => {
      scrollRangeIntoView(cur, this.bodyEl);
      try {
        // 标记「当前这一处」：落点常是行内 span，描边套在它上面会碎成一条条。
        // 往上找到最近的块级容器再标，视觉上才是「这一整段被选中了」。
        let el = cur && cur.startContainer;
        if (el && el.nodeType !== 1) el = el.parentElement;
        while (el && el !== this.bodyEl &&
               !/^(P|LI|TD|TH|H[1-6]|ARTICLE|SECTION|DIV|TR)$/.test(el.tagName)) {
          el = el.parentElement;
        }
        if (el && el !== this.bodyEl) el.classList.add('dv-hit-cur');
      } catch (_) {}
    });
    if (this._findN) this._findN.textContent = (this._findIdx + 1) + '/' + hits.length;
    return { found: true, count: hits.length };
  }

  /** 当前视图状态（get_view / report_view 用）。 */
  viewState() {
    // 选区来源按优先级：渲染器自己报（xlsx 网格是 canvas，没有 DOM Range
    // 可选，只能从控制器读活动选区）→ 浏览器选中 → 空。
    // 4.2.4 要求 xlsx 报「活动表 + 活动单元格」与 TSV 选区，这里统一收口。
    let sel = '';
    if (this._renderer && typeof this._renderer.selectionText === 'function') {
      try { sel = this._renderer.selectionText() || ''; } catch (_) {}
    }
    if (!sel) {
      try { sel = String(window.getSelection ? window.getSelection().toString() : ''); } catch (_) {}
    }
    // 位置同理：`_at` 是**最后一次定位命令**的目标，不是用户当前所在。
    // 用户自己滚动到别处时 _at 会过期——渲染器能算就让它算（docx 的 viewAt、
    // pdf/xlsx 的 position 都反映视口实况）。
    let at = this._at;
    if (this._renderer) {
      let live = '';
      try {
        if (typeof this._renderer.viewAt === 'function') live = this._renderer.viewAt() || '';
        else if (typeof this._renderer.position === 'function') live = this._liveLocator() || '';
      } catch (_) {}
      if (live) at = live;
    }
    return { path: this.path, kind: this.kind, at,
             selection: { text: sel.slice(0, 4000) } };
  }

  /** 从 `position()` 的人类可读文案里抠出锚点（"第 3 页，共 10 页" → "page:3"）。
   *  渲染器有更强的 `viewAt` 时优先用它；这条只是兜底。 */
  _liveLocator() {
    let txt = '';
    try { txt = this._renderer.position(this.bodyEl, this) || ''; } catch (_) { return ''; }
    if (this.kind === 'pdf') {
      const m = /第\s*(\d+)\s*页/.exec(txt);
      if (m) return 'page:' + m[1];
    }
    if (this.kind === 'pptx') {
      const m = /第\s*(\d+)\s*张/.exec(txt);
      if (m) return 'slide:' + m[1];
    }
    // xlsx：渲染器给出的 `position()` 文案里没有工作表名（网格是 canvas，
    // 当前表由控制器掌握）。渲染器提供 `viewAt()` 时已在 viewState 里优先
    // 走它；这里再兜一次「名称!单元格」形态的文案。
    if (this.kind === 'xlsx') {
      const m = /(?:^|\s)([^\s!]+!([A-Z]+[0-9]+))/.exec(txt);
      if (m) return m[1];
    }
    return '';
  }

  /** 激活状态。转成激活时立即补一次变更检查（切过去的标签可能已过期）。 */
  setActive(v) {
    const on = v !== false;
    if (on === this._active) return;
    this._active = on;
    if (on && !this._destroyed) {
      this._pollWarm = 0;          // 后台待久了，基线可能过期，跳过预热直接比
      this._pollOnce().catch(() => {});
      // 转成激活后补一次上报：后台期间视图状态归属别的标签，切回来要
      // 立刻把「用户正在看的是我」写回后端（a706 评审 P2）。
      this._updatePos();
    }
  }

  async reload() {
    this._status('正在重新加载…');
    try {
      if (this._renderer && typeof this._renderer.destroy === 'function') {
        try { this._renderer.destroy(); } catch (_) {}
      }
      this._renderer = null;
      this.bodyEl.innerHTML = '';
      await this._load({});
    } catch (_) { /* 错误态已由 _load 铺好 */ }
  }

  destroy() {
    if (this._destroyed) return;
    // 分屏面板里正激活的那一份被销毁 = 用户把它从面板里关掉了。后端那份「面板正
    // 显示什么」全靠前端上报（_reportView / report_open），关标签没有别的上报——
    // 不说一声，它就一直以为这份文档还在面板里，文档监视据此判「已经是这一份、
    // 不推」，之后要把它切回面板时被这句过期的「已经在」挡掉（2026-12-04 对抗
    // 审计）。只认分屏面板里的实例：主界面文档标签与后台解析用的离屏实例不是
    // 自动打开的对象，它们被销毁不代表面板空了
    const wasShown = this.host === 'harness' && this._active !== false;
    this._destroyed = true;
    clearTimeout(this._viewTimer);
    clearTimeout(this._lateTimer);
    clearTimeout(this._zoomRepaintT);
    this._stopPoll();
    try { if (this._ro) this._ro.disconnect(); } catch (_) {}
    this._ro = null;
    try { this.bodyEl.removeEventListener('scroll', this._onScroll); } catch (_) {}
    try { if (this._renderer && typeof this._renderer.destroy === 'function') this._renderer.destroy(); } catch (_) {}
    this._renderer = null;
    clearHighlight('dv-reveal');
    clearHighlight('dv-hit');
    if (this.root && this.root.parentNode) this.root.parentNode.removeChild(this.root);
    this.root = null;
    if (wasShown) this._reportViewClosed();
  }

  /** 面板里不再显示这一份：把后端的视图状态清掉（空 path）。不走 _reportView 的
   *  防抖——那个定时器刚被 destroy 清掉，而且它见 _destroyed 就不发。 */
  _reportViewClosed() {
    try {
      fetch('/api/doc/report_view', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: '', kind: '', at: '', selection: { text: '' } }),
      }).catch(() => {});
    } catch (_) {}
  }

  // ---------- 内部 ----------

  /** Ctrl+滚轮时短暂显示当前缩放百分比（没有按钮了，需要这一下反馈）。 */
  _showZoomToast() {
    if (!this.root) return;
    let t = this._zoomToast;
    if (!t) {
      t = document.createElement('div');
      t.className = 'dv-zoom-toast';
      // 挂到 root（position: relative 的 .dv-root）而不是 bodyEl——
      // bodyEl 是滚动容器，浮层会跟着内容滚走
      this.root.appendChild(t);
      this._zoomToast = t;
    }
    t.textContent = Math.round(this._zoomPct || 100) + '%';
    t.classList.add('on');
    clearTimeout(this._zoomToastT);
    this._zoomToastT = setTimeout(() => { if (t.isConnected) t.classList.remove('on'); }, 700);
  }

  // 2026-11-26 用户令：缩放按钮删掉（「- 100% + 完全没效果 不行直接删了」）。
  // 那个控件从来没接上——`_applyZoomUi` 靠 `renderer.zoom()` 判断是否显示，
  // 而 docx 渲染器没有 zoom 方法，于是按钮隐藏；加上 `[hidden]` 被
  // `display:flex` 盖掉（见 docview.css 的兜底），按钮一直显示但点了没反应。
  // 缩放的替代方案是 Ctrl+滚轮（见 _onWheel），对文档阅读更自然。

  /** 缩放后重涂 dv-reveal。渲染器的 zoom 会重画页面（PDF 连文字层一起清），
   *  上一轮 reveal 涂的 Range 指向已被移除的 DOM 节点，CSS Highlight 随之
   *  失效。等重画完成再按保存的目标重跑一轮。
   *  渲染器可提供 `afterZoom(cb)`（PDF）：它在重画后回调，比定时器可靠。 */
  _repaintAfterZoom() {
    const req = this._revealReq;
    if (!req || !req.targets || !req.targets.length) return;
    if (!this._renderer || typeof this._renderer.revealTarget !== 'function') return;
    const run = () => {
      if (this._destroyed) return;
      const ranges = [];
      for (const t of req.targets) {
        const loc = parseLocator(this.kind, t.anchor);
        if (!loc) continue;
        try {
          const r = this._renderer.revealTarget(loc, t.quote, this);
          if (r && r.range) ranges.push(r.range);
        } catch (_) {}
      }
      if (ranges.length) { clearHighlight('dv-reveal'); paintRanges(ranges, 'dv-reveal'); }
    };
    if (typeof this._renderer.afterZoom === 'function') {
      try { this._renderer.afterZoom(run); return; } catch (_) {}
    }
    // 兜底：等重画（首屏 2 页）跑完再试一次
    clearTimeout(this._zoomRepaintT);
    this._zoomRepaintT = setTimeout(run, 600);
  }

  _updatePos() {
    // 上报「用户在哪」必须**无条件**走（评审 B5 / F30）。旧实现把 _reportView()
    // 挂在下面那行早退**之后**，docx 与图片根本走不到——`get_view` 对这两类
    // 永远拿不到用户的真实位置。
    this._reportView();
    if (!this.posEl) return;
    // **docx 也显示页码**（2026-11-27 用户令，6.2.7 的「docx 不显示位置」作废：
    // 「word 则是 AI 浏览器和主界面都没有总计多少页，已经到第多少页的显示，
    // 是个问题需要修」）。只有图片没有位置可报。
    if (this.kind === KIND_IMAGE) { this.posEl.textContent = ''; return; }
    let txt = '';
    if (this._renderer && typeof this._renderer.position === 'function') {
      try { txt = this._renderer.position(this.bodyEl, this) || ''; } catch (_) {}
    }
    this.posEl.textContent = txt;
    this._emit('location', { at: this._at, text: txt });
  }

  /** 这一份记在哪个会话名下：宿主创建实例时交进来的读取函数（harness 分屏给的是当前
   *  会话）。没交（主界面文档标签）、或读不出来 → 空串。后端据此只对「面板就属于发起
   *  打开的那个会话」判「已经是这一份、不动」，见 doc_api 的 bridge op=open。 */
  _sessionId() {
    try { return this._session ? String(this._session() || '') : ''; } catch (_) { return ''; }
  }

  /** 向后端上报「面板正显示哪份文档、在哪」。
   *  评审 B5 / 闲时审计 F30：`get_view` 原来返回的只是 `api_doc_read` 顺手写的
   *  view_set——即「AI 最后读到哪」，而不是用户看到的。前端从未调过
   *  `/api/doc/report_view`（`viewState()` 全仓无调用点）。
   *  防抖 800ms：滚动时 _updatePos 会被高频调用，不能每帧打一次网。
   *
   *  **只由激活标签上报**（a706 评审 P2）：多标签时非激活的那个也会跑
   *  _updatePos（重建、大小时机），原来谁最后防抖到期谁就覆盖全局视图状态，
   *  get_view 会随机返回用户没在看的文档。 */
  _reportView() {
    // 后台解析用的离屏实例（mountDetached）不是「用户在哪」：它不在页面上，却会在
    // 装载流程里走到这里。让它上报，后端那份全局视图状态就被标成一份面板里根本没
    // 打开的文档——之后要自动打开它时，后端判「面板里已经是这一份、不推」，这份
    // 文档就真的开不了（2026-12-04 对抗审计）
    if (this.host === 'detached') return;
    if (this._destroyed || this._active === false) return;
    clearTimeout(this._viewTimer);
    this._viewTimer = setTimeout(() => {
      if (this._destroyed || this._active === false) return;
      let st;
      try { st = this.viewState(); } catch (_) { return; }
      if (!st || !st.path) return;
      try {
        // sid：面板当前属于哪个会话。上报的是「现在是谁的面板」，所以每次上报时现读
        fetch('/api/doc/report_view', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: st.path, kind: st.kind, at: st.at, selection: st.selection,
            sid: this._sessionId() }),
        }).catch(() => {});
      } catch (_) {}
    }, 800);
  }
}
