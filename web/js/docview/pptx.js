// ============================================================
// docview / pptx —— 演示文稿渲染器（包装 @aiden0z/pptx-renderer）
//
// 引擎在 office-engine.js 里已接好（Step 1，用 PptxViewer 的列表模式）。
// 这里补 docview 需要的东西：每张幻灯片 data-at、幻灯片/形状定位、大纲。
//
// 6.1.6 说的是用底层接口（parseZipLazyMedia + renderSlide）以便在每张上挂
// 覆盖层、做形状高亮。Step 1 已经用 PptxViewer 跑通了列表渲染，先把能用的
// 那条留住；形状级高亮属于增强项，用「幻灯片级定位 + 形状文本定位」近似。
// ============================================================

// ============================================================
// docview / pptx —— 演示文稿渲染器（包装 @aiden0z/pptx-renderer）
//
// 引擎在 office-engine.js 里已接好（Step 1，用 PptxViewer 的列表模式）。
// 这里补 docview 需要的东西：每张幻灯片 data-at、幻灯片/形状定位、大纲。
//
// **文本一律取 library 的文本索引，不读 DOM**（a706 评审 B3）：列表模式下
// 幻灯片是「占位壳全量常驻、内容进视口才挂载、离开即卸载」，`innerText`
// 只能拿到首屏那几张，滚动出去的页在 units 里是空字符串、大纲标题也是空。
// PptxViewer 的 `getTextIndex()` / `searchText()` 基于整个 presentation，
// 与渲染状态无关，这两条才是正确来源。
// ============================================================

import { pptxOutline, pptxUnits } from './outline.js';
import { findTextRange } from './hl.js';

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

export function createPptxInstance(inst) {
  let viewer = null, host = null, slides = [];
  // 节点索引：slideIndex(0 基) -> [{nodeId, nodeType, textKind, text, nodePath}]
  let index = [];
  let _zoomPct = 100, _zoomTimer = 0;

  /** 找到第 n 张幻灯片的 DOM 容器。
   *  **真实标识是 `[data-slide-index]`**（vendor 源码里 `this.container.querySelector(
   *  `[data-slide-index="${this.currentSlide}"]`)` 是库自己用的选择器）。
   *  旧码写的 `.pptx-slide / .slide-frame` 在 vendor 里出现 **0 次**——一个都
   *  标不上，于是锚点、大纲、文本全挂（2026-11-26 评审 B3）。
   *  data-slide-index 从 0 开始，锚点从 1 开始。 */
  const slideEl = (n) => {
    if (!host) return null;
    return host.querySelector('[data-slide-index="' + (n - 1) + '"]');
  };

  return {
    async parse() {
      // PPT 的文本要解析后才拿得到；引擎渲染完在 render 里补
      slides = [];
      return { outline: [], units: [] };
    },

    async render(root, i) {
      const eng = window.OfficeEngine;
      if (!eng || typeof eng.openPptx !== 'function') throw new Error('渲染引擎未加载（office-engine.js）');
      host = document.createElement('div');
      host.className = 'dv-pptx-host';
      root.appendChild(host);
      viewer = await eng.openPptx(host, i.buf, {
        onDone: () => this._tagSlides(i),
      });
      this._tagSlides(i);
    },

    /** 给每张幻灯片挂 data-at，并从**文本索引**提取大纲/units。
     *  幂等：可以反复调（不依赖 DOM 是否已挂载）。 */
    _tagSlides(i) {
      // ① 索引：与渲染无关，全量
      index = (viewer && typeof viewer.getTextIndex === 'function')
        ? (viewer.getTextIndex() || []) : [];
      const bySlide = new Map();
      for (const e of index) {
        const k = e.slideIndex | 0;
        if (!bySlide.has(k)) bySlide.set(k, []);
        bySlide.get(k).push(e);
      }
      // ② 总页数以 presentation 为准（不是已挂载的张数）
      let total = (viewer && viewer.slideCount) || 0;
      for (const k of bySlide.keys()) total = Math.max(total, k + 1);

      const list = [];
      for (let k = 0; k < total; k += 1) {
        const nodes = bySlide.get(k) || [];
        const text = nodes.map(e => e.text || '').join('\n')
          .replace(/\n{2,}/g, '\n').trim();
        list.push({ text });
      }
      slides = list;
      // ③ 给**已挂载**的幻灯片壳挂 data-at（未挂载的等滚动到再说，不影响 units）
      if (host) {
        host.querySelectorAll('[data-slide-index]').forEach((el) => {
          const n = (+el.getAttribute('data-slide-index') || 0) + 1;
          el.setAttribute('data-at', 'slide:' + n);
        });
      }
      i.info.outline = pptxOutline(list);
      i.info.units = pptxUnits(list);
      if (i._emit) i._emit('outline', i.info.outline);
    },

    goTo(loc) {
      const n = loc.slide || (loc.slides && loc.slides.from);
      if (!n) return false;
      this._clearRange();
      if (loc.slides) {
        for (let k = loc.slides.from; k <= loc.slides.to; k += 1) {
          const el = slideEl(k);
          if (el) el.classList.add('dv-range');
        }
      }
      // **形状级锚点没有独立 DOM 标识**：只能落到整页。不再假装成功——
      // 返回值由 revealTarget / probe 决定，这里照常滚到该页即可。
      const el = slideEl(n);
      if (!el) {
        // 没挂载：用库的接口滚过去（列表模式的壳其实全量常驻，正常都能查到）
        try { if (viewer && viewer.goToSlide) viewer.goToSlide(n - 1); } catch (_) {}
        return true;
      }
      // **不用 scrollIntoView**（设计 4.2.12 / 2：它会连带滚动所有祖先，
      // 把整个页面一起推走）。自己找最近的滚动容器算 scrollTop。
      const sc = scrollParent(el) || host;
      const hr = sc.getBoundingClientRect();
      const er = el.getBoundingClientRect();
      const top = sc.scrollTop + (er.top - hr.top) - 6;
      try { sc.scrollTo({ top: Math.max(0, top), behavior: 'smooth' }); }
      catch (_) { sc.scrollTop = Math.max(0, top); }
      return true;
    },

    revealTarget(loc, quote) {
      const n = loc.slide || (loc.slides && loc.slides.from);
      // **形状级锚点（slide:3/shape:7）如实降级**（a706 评审 B3）：库没有
      // 形状级 DOM 标识，只能定位到页。返回 degraded 让上层/日志知道，
      // 不再假装精确。
      const el = slideEl(n);
      if (!el) return null;
      if (quote) {
        const r = findTextRange(el, quote, false);
        if (r) return { el, range: r, degraded: !!loc.shape };
      }
      return { el, degraded: !!loc.shape };
    },

    /** 只判定锚点是否**真的**能定位（不滚动、不高亮）。
     *  形状级锚点没有对应实现 → 返回 false（旧码返回 true，AI 拿到假的
     *  found=true，a706 评审 B3）。 */
    probe(loc) {
      const n = loc.slide || (loc.slides && loc.slides.from);
      if (!n) return false;
      if (loc.shape) return false;         // 形状级：不支持，别假报
      const total = (viewer && viewer.slideCount) || slides.length;
      return n >= 1 && n <= total;
    },

    /** 锚点式查找（core.find 的 findAnchors 分支用）：全量文本搜索，
     *  返回去重后的 `slide:N` 列表。不依赖 DOM 是否挂载。 */
    findAnchors(quote) {
      const q = String(quote || '').trim();
      if (!q || !viewer || typeof viewer.searchText !== 'function') return [];
      let hits = [];
      try { hits = viewer.searchText(q, { snippetRadius: 0 }) || []; } catch (_) { return []; }
      const seen = new Set(), out = [];
      for (const h of hits) {
        const n = (h.slideIndex | 0) + 1;
        if (seen.has(n)) continue;
        seen.add(n);
        out.push('slide:' + n);
      }
      return out;
    },

    findAll(quote) {
      // 保留给只吃 DOM Range 的调用方（core 优先走 findAnchors）
      const q = String(quote || '').trim();
      if (!q) return [];
      const out = [];
      for (const el of host ? host.querySelectorAll('[data-at^="slide:"]') : []) {
        const r = findTextRange(el, q, true);
        if (r) out.push(r);
      }
      return out;
    },

    /** 当前张。**用滚动视口的中线，不是宿主的中线**（2026-11-27 用户实测：
     *  「怎么翻页都不变，第 12 张共 23 张」——宿主的 getBoundingClientRect
     *  是整个内容的高度，中线恒落在全部幻灯片的正中间，23 张就是第 12 张）。 */
    position() {
      if (!host) return '';
      const total = (viewer && viewer.slideCount) || slides.length;
      const els = [...host.querySelectorAll('[data-slide-index]')];
      if (!els.length || !total) return '';
      const sc = scrollParent(host);
      const box = sc ? sc.getBoundingClientRect() : host.getBoundingClientRect();
      const h = sc && sc.clientHeight ? sc.clientHeight : box.height;
      const mid = box.top + h / 2;
      let best = 0, bestD = Infinity;
      for (const el of els) {
        const r = el.getBoundingClientRect();
        // **页号取 data-slide-index，不是元素序号**——列表模式 DOM 里的
        // 元素顺序不保证等于页序（a706 评审 B3）。
        if (mid >= r.top && mid < r.bottom) {
          const n = (+el.getAttribute('data-slide-index') || 0) + 1;
          return '第 ' + n + ' 张，共 ' + total + ' 张';
        }
        // 中线落在页间距上：取最近的一张，别返回空让提示冻结
        const d = Math.min(Math.abs(mid - r.top), Math.abs(mid - r.bottom));
        if (d < bestD) {
          bestD = d;
          best = (+el.getAttribute('data-slide-index') || 0) + 1;
        }
      }
      return best ? ('第 ' + best + ' 张，共 ' + total + ' 张') : '';
    },

    resize() { },

    /** Ctrl+滚轮缩放（2026-11-26 用户令：「正常 word、pdf 都应该有 ctrl+滚轮放大」）。
     *  库的 setZoom 接受百分比，且是叠在 fitMode='contain' 的适宽比例之上
     *  （源码：`(containerWidth / presentation.width) * zoomFactor`），所以语义
     *  与 docx 的「相对适宽倍率」一致。
     *  **必须节流**：setZoom 内部走 queueRender，每格滚轮都触发一次整份重渲染，
     *  连续滚动会排成长队。 */
    zoom(delta) {
      if (!delta) return _zoomPct;
      _zoomPct = Math.min(300, Math.max(50, _zoomPct + delta * 10));
      clearTimeout(_zoomTimer);
      _zoomTimer = setTimeout(() => {
        if (viewer && typeof viewer.setZoom === 'function') {
          try { viewer.setZoom(_zoomPct); } catch (_) {}
        }
      }, 120);
      return _zoomPct;
    },

    _clearRange() {
      if (host) host.querySelectorAll('.dv-range').forEach(el => el.classList.remove('dv-range'));
    },

    destroy() {
      clearTimeout(_zoomTimer);
      try { if (viewer && viewer.dispose) viewer.dispose(); } catch (_) {}
      try { if (host) host.innerHTML = ''; } catch (_) {}
      viewer = null; host = null; slides = []; _zoomPct = 100; _zoomTimer = 0;
    },
  };
}
