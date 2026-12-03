// ============================================================
// docview / pdf —— PDF 渲染器
//
// 设计文档 6.1.4：**不重写**，把 office-viewer.js 的 PDF Pro 逻辑迁过来，
// 只做两类改动——状态从 conn 搬到实例；补上定位与高亮（data-at / goTo /
// quote 文字层）。A01：pdf.js 链保持现有库不动，不升级、不搬沙箱。
//
// 关键行为照 4.2.2：
//   · 每页一个占位 .dv-page[data-at="page:N"]
//   · 懒渲染 IntersectionObserver，rootMargin 600px
//   · 缩放时清空所有页重画，旧结果丢弃
//   · quote：等目标页文字层就绪，最多重试 5 次，再 findTextRange
//   · **文字层用 normalizeCjkCompat**（pdf.js 的 CJK 兼容字符还原），否则
//     中文引文匹配不上
// 本文件不依赖入口 index.js（渲染器被入口 import；回依赖入口会成环）。
// ============================================================

import { esc } from './esc.js';
import { pdfOutline, pdfUnits } from './outline.js';
import { findTextRange } from './hl.js';

const LAZY_MARGIN = '600px 0px';

/** 最近的「能滚」祖先（overflow 非 visible 且有溢出）。 */
function scrollParent(el) {
  let p = el;
  while (p && p !== document.body) {
    let oy = '';
    try { oy = getComputedStyle(p).overflowY; } catch (_) { oy = ''; }
    if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight) return p;
    p = p.parentElement;
  }
  return null;
}

export function createPdfInstance(inst) {
  let doc = null, pagesEl = null;
  let zoomScale = 1.0;
  /** 单页在 scale=1 下的高度（render 里量的第 1 页）。改缩放时按它重算占位高。 */
  let baseH = 800;
  let pageEls = [], rendered = new Set(), textLayers = new Map();
  const rendering = new Map();       // 页号 → 在途渲染 promise（见 renderPage）
  /** 每页纯文本（parse 时一次取好）。查找靠它定位命中页——
   *  文字层是懒建的，没渲染的页根本没有 DOM 可搜（2026-11-26 用户实测：
   *  「点查找也不能跳转」）。 */
  let pageTexts = [];
  let io = null, destroyed = false;
  /** 缩放后重涂回调（core._repaintAfterZoom 注册）。zoom 清掉了页面与文字层，
   *  要等首屏重画完再回填高亮，否则拿到的 Range 指向已移除的节点。
   *  记在实例上（不是方法）——zoom() 是同步返回百分比的，没法 await。 */
  let zoomCbs = [];

  const gotoPage = (n) => {
    const el = pageEls[n - 1];
    if (!el) return false;
    const pr = pagesEl.getBoundingClientRect();
    const er = el.getBoundingClientRect();
    pagesEl.scrollTop += er.top - pr.top - 6;
    return true;
  };

  const renderPage = async (n) => {
    if (destroyed || !doc) return;
    // **渲染中的页要能被等**（2026-11-30 评审 P2）：原来用 `rendered.has(n)`
    // 直接 return，调用方 `renderPage(n).then(...)` 会在这一页还在画的时候
    // 就继续往下走——那时文字层还没建，同页第 2 个查找目标就丢了高亮。
    // 现在把在途的渲染挂成 promise，后到的调用 await 同一份。
    if (rendered.has(n)) {
      const p = rendering.get(n);
      if (p) { try { await p; } catch (_) {} }
      return;
    }
    const task = _renderPageOnce(n);
    rendering.set(n, task);
    try { await task; } finally { rendering.delete(n); }
  };

  const _renderPageOnce = async (n) => {
    rendered.add(n);
    const el = pageEls[n - 1];
    if (!el) return;
    try {
      const page = await doc.getPage(n);
      const vp = page.getViewport({ scale: zoomScale });
      const canvas = document.createElement('canvas');
      canvas.className = 'dv-pdf-canvas';
      canvas.width = Math.floor(vp.width);
      canvas.height = Math.floor(vp.height);
      canvas.style.maxWidth = '100%';
      // 先挂 DOM 再 render（VMware 虚拟桌面上 detached canvas 的 2D context 会挂起）
      el.innerHTML = '';
      el.appendChild(canvas);
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('无法获取 canvas 2D 上下文');
      await page.render({ canvasContext: ctx, viewport: vp }).promise;
      if (!canvas.isConnected) return;   // 期间缩放过，本任务已过期
      // 文字层（给 quote 与搜索用，透明覆盖）
      await buildTextLayer(page, vp, el, n);
      const label = document.createElement('div');
      label.className = 'dv-pdf-label';
      label.textContent = n + ' / ' + doc.numPages;
      el.appendChild(label);
      el.style.minHeight = Math.round(vp.height) + 'px';
    } catch (e) {
      if (!el.querySelector('canvas')) {
        el.innerHTML = '<div class="office-err">第 ' + n + ' 页渲染失败</div>';
        rendered.delete(n);
      }
    }
  };

  const buildTextLayer = async (page, vp, el, n) => {
    try {
      const tc = await page.getTextContent();
      const layer = document.createElement('div');
      layer.className = 'dv-pdf-text';
      const spans = [];
      for (const item of tc.items) {
        const str = normalizeCompat(String(item.str || ''));
        if (!str.trim()) continue;
        const m = pdfjsLib.Util.transform(vp.transform, item.transform);
        const left = m[4], top = m[5] - (item.height || 0) * zoomScale * 0.8;
        const sp = document.createElement('span');
        sp.textContent = str + ' ';
        sp.style.left = left + 'px';
        sp.style.top = top + 'px';
        sp.style.fontSize = ((item.height || 10) * zoomScale) + 'px';
        layer.appendChild(sp);
        spans.push(str);
      }
      layer.style.width = Math.round(vp.width) + 'px';
      layer.style.height = Math.round(vp.height) + 'px';
      el.appendChild(layer);
      textLayers.set(n, { el: layer, text: spans.join('') });
    } catch (_) { /* 文字层失败不挡渲染 */ }
  };

  return {
    async parse(bytes) {
      if (typeof pdfjsLib === 'undefined') throw new Error('pdf.js 未加载');
      doc = await pdfjsLib.getDocument({ data: bytes }).promise;
      const total = doc.numPages;
      let toc = null;
      try { toc = await doc.getOutline(); } catch (_) {}
      const outline = pdfOutline(toc, total);

      // units：全文（按页）——read_document 用。逐页懒取，这里全取一次并缓存
      const pages = [];
      for (let n = 1; n <= total; n += 1) {
        try {
          const p = await doc.getPage(n);
          const tc = await p.getTextContent();
          const txt = tc.items.map(it => normalizeCompat(String(it.str || ''))).join(' ')
            .replace(/\s+/g, ' ').trim();
          pages.push({ page: n, text: txt });
        } catch (_) { pages.push({ page: n, text: '' }); }
      }
      pageTexts = pages;
      return { outline, units: pdfUnits(pages), total };
    },

    async render(root, i) {
      pagesEl = document.createElement('div');
      pagesEl.className = 'dv-pdf-pages';
      root.appendChild(pagesEl);
      const total = doc.numPages;
      // 预估页高防滚动跳动
      let h = 800, w = 600;
      try {
        const vp = (await doc.getPage(1)).getViewport({ scale: 1 });
        h = vp.height; w = vp.width;
      } catch (_) {}
      for (let n = 1; n <= total; n += 1) {
        const div = document.createElement('div');
        div.className = 'dv-page';
        div.setAttribute('data-at', 'page:' + n);
        div.style.minHeight = Math.round(h * zoomScale) + 'px';
        pagesEl.appendChild(div);
        pageEls.push(div);
      }
      if (typeof IntersectionObserver !== 'undefined') {
        io = new IntersectionObserver((entries) => {
          for (const e of entries) if (e.isIntersecting) renderPage(+e.target.dataset.at.split(':')[1]);
        }, { root: pagesEl, rootMargin: LAZY_MARGIN });
        pageEls.forEach(el => io.observe(el));
      }
      await renderPage(1);
      this._w = w; this._h = h;
      baseH = h;
    },

    goTo(loc) {
      if (loc.page) return gotoPage(loc.page);
      if (loc.pages) { this._clearRange(); for (let n = loc.pages.from; n <= loc.pages.to; n += 1) {
        const el = pageEls[n - 1]; if (el) el.classList.add('dv-range'); } return gotoPage(loc.pages.from); }
      return false;
    },

    revealTarget(loc, quote, ctx) {
      const n = loc.page || (loc.pages && loc.pages.from);
      if (!n) return null;
      const el = pageEls[n - 1];
      if (!el) return null;
      const q = String(quote || '').trim();
      if (!q) return { el };

      // **目标页未渲染时高亮会丢**（评审 B7，闲时审计 F14）：旧码的
      // tryFind 在文字层还没建时用 setTimeout 重试，但**返回的 {el} 是同步
      // 的第一次调用值**——之后重试找到的 Range 没有任何人消费，外层
      // core.reveal 早已 paintRanges 完，高亮永远不出现。
      //
      // 修法：先把目标页渲染出来（renderPage 会建文字层，且它内部已做并发
      // 去重），拿到 Range 后再调 ctx.paintLate 补涂。
      //
      // 原来这里另有一条兜底：ctx 没有 paintLate 时改调 `window.DocView
      // .paintRanges`。那个方法从来没被定义过（index.js 的 DocView 对象上
      // 没有它，全工程也没有谁往上挂），分支从诞生起就执行不到；转 ES module
      // 时它变成 pdf.js 静态依赖入口 index.js，与 index.js → pdf.js 构成环
      // （全盘模块化阶段 3 的模块图分析器报出来的）。死分支删除，pdf.js 不再
      // 回依赖入口。
      const paint = (range) => {
        if (!range) return;
        try {
          if (ctx && typeof ctx.paintLate === 'function') ctx.paintLate(range, 'dv-reveal');
        } catch (_) {}
      };

      const tl = textLayers.get(n);
      if (tl) {
        const r = findTextRange(tl.el, q, false);
        return r ? { el, range: r } : { el };
      }
      // 文字层没有：渲染这一页（懒渲染时目标页往往还没画）
      renderPage(n).then(() => {
        const t2 = textLayers.get(n);
        if (!t2) return;
        const r = findTextRange(t2.el, q, false);
        paint(r);
      }).catch(() => {});
      return { el };
    },

    /** 只判定锚点有没有对应页（不滚动、不高亮）。 */
    probe(loc) {
      const n = loc.page || (loc.pages && loc.pages.from);
      if (!n) return false;
      return n >= 1 && n <= pageEls.length;
    },

    /** 查找（异步）：靠每页纯文本找命中页 → 渲染该页 → 从文字层取 Range。
     *  同步的 findAll 在懒渲染的 PDF 上几乎必然空手而归（页面还没画，
     *  没有文字层可搜），core 优先调本方法。 */
    async findAsync(quote) {
      const q = String(quote || '').trim();
      if (!q || !doc) return [];
      const low = q.toLowerCase();
      const hitPages = [];
      for (const p of pageTexts) {
        if (p.text && p.text.toLowerCase().includes(low)) hitPages.push(p.page);
      }
      if (!hitPages.length) return [];
      // 只保证第一处命中的页渲染出来（其余页按需，用户按「下」时再依次拉）
      for (const n of hitPages) {
        if (!rendered.has(n)) await renderPage(n);
      }
      const out = [];
      for (const n of hitPages) {
        const tl = textLayers.get(n);
        if (!tl) continue;
        const r = findTextRange(tl.el, quote, true);
        if (r) out.push(r);
      }
      return out;
    },

    /** 查找：先查文字层（精确），再退到整页文本。 */
    findAll(quote) {
      const q = String(quote || '').trim();
      if (!q) return [];
      const out = [];
      // 文字层可能还没建（懒渲染）——先按页扫整页文本，命中的页取文字层 Range；
      // 没有文字层就退到至少把用户送到那一页
      for (const [n, tl] of textLayers) {
        const r = findTextRange(tl.el, quote, true);
        if (r) out.push(r);
      }
      if (!out.length) {
        for (let n = 1; n <= pageEls.length; n += 1) {
          // 触发该页渲染，下次查找就能命中
          renderPage(n);
        }
      }
      return out;
    },

    /** 当前页。**以真正滚动的容器为准**（2026-11-27 用户实测：翻页时「第 N 页」
     *  恒不变）。
     *
     *  `.dv-pdf-pages` 自己不滚动（没有 overflow），滚的是外层 `.dv-body`；
     *  旧码读 `pagesEl.scrollTop` 恒 0，于是永远停在第 1 页。这里往上找最近的
     *  可滚动祖先，拿它的视口中线去比各页的屏幕矩形。 */
    position() {
      if (!pagesEl || !pageEls.length) return '';
      const sc = scrollParent(pagesEl) || pagesEl;
      const scRect = sc.getBoundingClientRect();
      const midY = scRect.top + sc.clientHeight / 2;
      for (let i = 0; i < pageEls.length; i += 1) {
        const r = pageEls[i].getBoundingClientRect();
        if (midY >= r.top && midY < r.bottom) {
          return '第 ' + (i + 1) + ' 页，共 ' + pageEls.length + ' 页';
        }
      }
      // 中线落在页间空隙 / 内容还没铺满：取离中线最近的一页，别返回空
      // （空会让位置提示冻结在上一次的值）。
      let best = 1, bestD = Infinity;
      for (let i = 0; i < pageEls.length; i += 1) {
        const r = pageEls[i].getBoundingClientRect();
        const d = Math.min(Math.abs(midY - r.top), Math.abs(midY - r.bottom));
        if (d < bestD) { bestD = d; best = i + 1; }
      }
      return '第 ' + best + ' 页，共 ' + pageEls.length + ' 页';
    },

    /** 缩放。delta=0 查询。返回百分比。 */
    zoom(delta) {
      if (!delta) return zoomScale * 100;
      const next = Math.min(3, Math.max(0.25, zoomScale + delta * 0.15));
      if (Math.abs(next - zoomScale) < 0.001) return zoomScale * 100;
      zoomScale = next;
      // 重画所有页，旧结果丢弃（4.2.2）。
      // **占位高度必须按比例改，不能清空**（评审 B7）：清掉 minHeight 后
      // 未渲染的页高度归零，滚动条与「第 N 页」位置全被压扁，用户滚到一半
      // 会被弹回顶部。
      rendered.clear();
      textLayers.clear();
      for (const el of pageEls) { el.innerHTML = ''; el.style.minHeight = ''; }
      for (const el of pageEls) el.style.minHeight = Math.round(baseH * zoomScale) + 'px';
      const firstPainting = [];
      for (let n = 1; n <= pageEls.length; n += 1) {
        const visible = n <= 2;   // 立刻重画前两页，其余交给观察器
        if (visible) firstPainting.push(renderPage(n));
        else if (io) { io.unobserve(pageEls[n - 1]); io.observe(pageEls[n - 1]); }
      }
      // **重画完再回调**（a706 评审 P2/P3）：文字层要等 renderPage 完成才建好。
      // 多次缩放追加时只保留最后一批回调，避免叠着执行。
      const cbs = zoomCbs; zoomCbs = [];
      if (cbs.length) {
        Promise.allSettled(firstPainting).then(() => {
          if (destroyed) return;
          for (const cb of cbs) { try { cb(); } catch (_) {} }
        });
      }
      return zoomScale * 100;
    },

    /** 注册「缩放重画完成后」回调（core._repaintAfterZoom 用）。 */
    afterZoom(cb) {
      if (typeof cb === 'function') zoomCbs.push(cb);
    },

    resize() { },

    _clearRange() { for (const el of pageEls) el.classList.remove('dv-range'); },

    destroy() {
      destroyed = true;
      try { if (io) io.disconnect(); } catch (_) {}
      io = null;
      try { if (doc && doc.destroy) doc.destroy(); } catch (_) {}
      doc = null; pagesEl = null; pageEls = []; rendered.clear(); textLayers.clear();
      rendering.clear();
    },
  };
}

// ------------------------------------------------------------------
// pdf.js 的 CJK 兼容字符还原（ZCode 的 normalizeCjkCompat，domain/cjk.ts:30-32）
//
// 为什么必须做：pdf.js 从某些 PDF 里取出的字符是「CJK 兼容形式」（U+F900–U+FAFF）
// 或全角字符，视觉上与常规汉字/ASCII 一样，但码点不同——直接拿去和 AI 写的
// 引文比对永远匹配不上。NFKC 正是干这个的标准归一化，浏览器原生支持，
// 比手工映射表可靠（手工表永远漏字）。
// ------------------------------------------------------------------

export function normalizeCompat(s) {
  if (!s) return '';
  try {
    return String.prototype.normalize ? s.normalize('NFKC') : s;
  } catch (_) {
    return s;
  }
}
