// ============================================================
// docview / plaintext —— 纯文本渲染器（txt / json）
//
// 2026-12-04 用户令：AI 在工具内产出最多的就是 md，面板却整类不认（「特别不应该」）；
// 范围用户拍板 = md + txt + json。这一份管 txt / json：按行显示、带行号。
//
// 块与锚点：p:N = 第 N 块，切法在 outline.js 的 splitTextBlocks（空行分隔，超长的块
// 按行均分）。每块一个 [data-at] 容器，定位 / 高亮 / 查找都落在它上面。
//
// **全部用 textContent 组装，不拼 HTML**：文本原样显示，AI 写进文件里的 <script>
// 不会被执行。
//
// **行号不进 DOM**：画在每行的 ::before 上（CSS 计数器；每块的第一行把计数器设回原文
// 行号，见 docview.css）。行号做成文本节点的话它就是「正文」的一部分——面板查找会命中
// 行号数字，跨行的引文也对不上（行与行之间隔着行号）。
//
// 行数或字符数太多时不逐行建节点（几万个行节点足够把面板卡住；一行几 MB 的文本光排版
// 就要卡很久），整份放进一个 <pre>（createTextPre）：没有行号、不能按块高亮——锚点照旧
// 解析，定位按行号折算滚动位置。Markdown 渲染器遇到超大文件时也退到它。
// ============================================================

import { splitTextBlocks, textUnits, blockAtLine } from './outline.js';
import { decodeBytes } from './text.js';
import { findAllRanges, findTextRange } from './hl.js';

/** 超过这么多行就不逐行建节点，见文件头。 */
export const LINE_MODE_MAX_LINES = 20000;
/** 超过这么多字符也不逐行建节点——单行的 minified JSON 行数是 1，行数阈值拦不住它。
 *  与 markdown.js 的 RENDER_MAX_CHARS 同值。 */
export const TEXT_PRE_MAX_CHARS = 2 * 1024 * 1024;
const ZOOM_MIN = 50, ZOOM_MAX = 200;
const BASE_FONT = 13;      // px，100%

/** 宿主里放一行说明（空文件、降级显示）。只有 textContent，不带 data-at，不参与定位。 */
export function hostNote(doc, host, msg) {
  const el = doc.createElement('div');
  el.className = 'dv-text-note';
  el.textContent = msg;
  host.appendChild(el);
}

/** 段落 / 块锚点 → 块序号数组（从 1 起）。表格锚点不是文本类的写法，不认。 */
export function textTargetsOf(loc) {
  if (!loc) return [];
  if (loc.paragraph) return [loc.paragraph];
  if (loc.paragraphs) {
    const out = [];
    for (let n = loc.paragraphs.from; n <= loc.paragraphs.to; n += 1) out.push(n);
    return out;
  }
  return [];
}

/**
 * 整份放进一个 <pre> 的降级形态。方法与完整渲染器同名同义，差别只在精度：goTo 按
 * 块的起始行折算滚动位置，reveal 在整份里找引文，viewAt / position 按滚动比例
 * 折算行号。createPlaintextInstance 与 markdown.js 共用。
 */
export function createTextPre(text, blocks, lineCount) {
  let scroller = null, pre = null;

  const topLine = () => {
    if (!scroller || !pre || !lineCount || pre.scrollHeight <= 0) return 1;
    const t = Math.max(0, Math.min(1, scroller.scrollTop / pre.scrollHeight));
    return Math.max(1, Math.min(lineCount, Math.round(t * lineCount) + 1));
  };

  return {
    mount(scrollerEl, hostEl) {
      scroller = scrollerEl;
      pre = hostEl.ownerDocument.createElement('pre');
      pre.className = 'dv-text-pre';
      pre.textContent = text;
      hostEl.appendChild(pre);
    },
    goTo(targets) {
      const b = blocks[Math.min(targets[0], blocks.length) - 1];
      if (!scroller || !pre || !b) return false;
      if (pre.scrollHeight > 0) scroller.scrollTop = (b.line - 1) / lineCount * pre.scrollHeight;
      return true;
    },
    revealTarget(targets, quote) {
      if (!pre) return null;
      if (quote) {
        const r = findTextRange(pre, quote, false) || findTextRange(pre, quote, true);
        if (r) return { el: pre, range: r };
      }
      return { el: pre };
    },
    probe(targets) { return targets[0] <= blocks.length; },
    viewAt() {
      const b = blockAtLine(blocks, topLine());
      return b ? b.at : '';
    },
    position() { return lineCount ? '约第 ' + topLine() + ' 行，共 ' + lineCount + ' 行' : ''; },
  };
}

export function createPlaintextInstance(_inst) {
  let scrollerEl = null, containerEl = null;
  let text = '', blocks = [], lineCount = 0;
  let blockEls = [], rows = [];      // 块元素（与 blocks 同序）；行元素（按文档顺序，只含块内的行）
  let preImpl = null;                // 降级形态；非空时它接管定位
  let zoomPct = 100;

  const applyFont = () => {
    if (containerEl) containerEl.style.fontSize = (BASE_FONT * zoomPct / 100).toFixed(1) + 'px';
  };
  const clearRange = () => {
    if (containerEl) containerEl.querySelectorAll('.dv-range').forEach(el => el.classList.remove('dv-range'));
  };
  /** 视口顶部所在的那一行。行元素按文档顺序排、offsetTop 相对 containerEl（position:
   *  relative）单调不减，所以能二分。顶部落在两块的间隙里算**下一块的第一行**：goTo
   *  滚过去时留了 8px 空白，视口顶部正好在间隙里——算给上一块的话，AI 定位到 p:3 之后
   *  get_view 报的是 p:2（2026-12-04 浏览器实测，markdown.js 的 elAtTop 同款）。 */
  const rowAtTop = () => {
    if (!scrollerEl || !rows.length) return null;
    const t = scrollerEl.scrollTop + 1;
    let lo = 0, hi = rows.length - 1, idx = 0;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (rows[mid].offsetTop <= t) { idx = mid; lo = mid + 1; } else hi = mid - 1;
    }
    const cur = rows[idx];
    const next = rows[idx + 1];
    if (next && t > cur.offsetTop + cur.offsetHeight) return next;
    return cur;
  };

  return {
    async parse(bytes) {
      text = decodeBytes(bytes);
      blocks = splitTextBlocks(text);
      lineCount = blocks.length ? blocks[blocks.length - 1].end : 0;
      return { outline: [], units: textUnits(blocks) };
    },

    async render(root) {
      scrollerEl = root;
      const doc = root.ownerDocument;
      containerEl = doc.createElement('div');
      containerEl.className = 'dv-text-host';
      root.appendChild(containerEl);
      applyFont();
      // 空文件、只有空白的文件：说一句，别让用户对着一片空白猜是不是没加载出来
      if (!lineCount) { hostNote(doc, containerEl, '（空文件）'); return; }
      if (lineCount > LINE_MODE_MAX_LINES || text.length > TEXT_PRE_MAX_CHARS) {
        containerEl.classList.add('dv-text-host-pre');
        hostNote(doc, containerEl, '文件较大，整份按纯文本显示：没有行号，也不能按块高亮');
        preImpl = createTextPre(text, blocks, lineCount);
        preImpl.mount(root, containerEl);
        return;
      }
      containerEl.style.setProperty('--dv-ln-ch', String(String(lineCount).length));
      blockEls = [];
      rows = [];
      for (const b of blocks) {
        const blk = doc.createElement('div');
        blk.className = 'dv-text-block';
        blk.setAttribute('data-at', b.at);
        blk.setAttribute('data-line', String(b.line));
        const ls = b.text.split('\n');
        for (let k = 0; k < ls.length; k += 1) {
          const row = doc.createElement('div');
          row.className = 'dv-text-line';
          row.setAttribute('data-line', String(b.line + k));
          // 行号接回原文：每块的第一行把计数器设到「上一行」，再由 CSS 的自增走一格
          if (k === 0) row.style.counterReset = 'dv-ln ' + (b.line - 1);
          const tx = doc.createElement('span');
          tx.className = 'dv-text-tx';
          tx.textContent = ls[k];
          row.appendChild(tx);
          blk.appendChild(row);
          rows.push(row);
        }
        containerEl.appendChild(blk);
        blockEls.push(blk);
      }
    },

    goTo(loc) {
      const targets = textTargetsOf(loc);
      if (!targets.length) return false;
      clearRange();
      if (preImpl) return preImpl.goTo(targets);
      const els = targets.map(n => blockEls[n - 1]).filter(Boolean);
      if (!els.length) return false;
      if (els.length > 1) els.forEach(el => el.classList.add('dv-range'));
      scrollerEl.scrollTop = els[0].offsetTop - 8;
      return true;
    },

    revealTarget(loc, quote) {
      const targets = textTargetsOf(loc);
      if (!targets.length) return null;
      if (preImpl) return preImpl.revealTarget(targets, quote);
      const el = blockEls[targets[0] - 1];
      if (!el) return null;
      if (quote) {
        const r = findTextRange(el, quote, false) || findTextRange(el, quote, true);
        if (r) return { el, range: r };
      }
      return { el };
    },

    /** 只判定块序号有没有对应的块（不滚动、不高亮）。 */
    probe(loc) {
      const targets = textTargetsOf(loc);
      if (!targets.length) return false;
      return targets.every(n => n >= 1 && n <= blocks.length);
    },

    /** 当前视口顶部所在行的块锚点（给 get_view / report_view 用）。 */
    viewAt() {
      if (preImpl) return preImpl.viewAt();
      const row = rowAtTop();
      if (!row) return '';
      const b = blockAtLine(blocks, Number(row.getAttribute('data-line')) || 0);
      return b ? b.at : '';
    },

    position() {
      if (preImpl) return preImpl.position();
      const row = rowAtTop();
      return row ? '第 ' + row.getAttribute('data-line') + ' 行，共 ' + lineCount + ' 行' : '';
    },

    findAll(q) { return containerEl ? findAllRanges(containerEl, q, true) : []; },

    resize() { },

    /** Ctrl+滚轮：改字号。返回百分比。 */
    zoom(delta) {
      if (delta) {
        zoomPct = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, zoomPct + delta * 10));
        applyFont();
      }
      return zoomPct;
    },

    destroy() {
      try { if (containerEl) containerEl.innerHTML = ''; } catch (_) {}
      containerEl = null;
      scrollerEl = null;
      blockEls = [];
      rows = [];
      preImpl = null;
    },
  };
}
