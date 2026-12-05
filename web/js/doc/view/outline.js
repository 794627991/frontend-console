// ============================================================
// docview / outline —— 各格式的块文本、大纲、分页文本产出规则
//
// 译自 ZCode 的 OR/src/adapters/parse/*.ts。这里只放**不依赖 DOM 渲染**的
// 纯逻辑：从解析出来的结构算大纲条目和 units（分页文本单元）。
// 渲染器各自负责 DOM，本文件负责「给 AI 读的那份文本」和「给面板的大纲」。
//
// units 的格式见 4.2.7：每个单元一组「带锚点前缀的行」。read_document 逐块
// 回传，块与块之间的边界就是 unit。
// ============================================================

import { normalize, normalizeKeepLines, truncate } from './text.js';

const BLOCK_TEXT_CAP = 400;   // docx.ts:231-234：对齐用的块文本截到这个长度

/**
 * 从段落/表格的原始文本产出 blocks：[{ at, text }]。
 * text 归一化后截到 400 字符——**只给对齐用**，不给人看。
 */
export function blocksOf(entries) {
  return entries.map(e => ({
    at: e.at,
    text: truncate(normalize(e.text), BLOCK_TEXT_CAP),
    // 保留未截断版本给 units（read_document 输出全量）
    full: normalizeKeepLines(e.text),
  }));
}

/** 大纲条目：{ label, at }；label 为空时用 fallback。 */
function outlineItem(label, at, fallback) {
  const l = String(label == null ? '' : label).trim();
  return { label: l || fallback, at };
}

// ---------- docx ----------

/**
 * docx 大纲。**用 styles.xml 的 outlineLvl**——与面板大纲（office-viewer 的
 * _ovDocxStyleLevels）同一判据，两处必须一致，否则同文档在主页签和分屏里
 * 给出不同的大纲。level 1~6。
 * @param {{at, text, level}[]} headEntries 已按文档序排好的标题块
 */
export function docxOutline(headEntries) {
  return headEntries
    .filter(h => h && h.level >= 1 && h.level <= 6)
    .map(h => ({ label: String(h.text || '').trim().slice(0, 80), at: h.at, level: h.level }));
}

/** docx units：每块一个单元，前缀是它的锚点（4.2.7）。 */
export function docxUnits(blocks) {
  return blocks.map(b => ({
    at: b.at,
    text: b.full != null ? b.full : b.text,
  }));
}

// ---------- pdf ----------

/** pdf 大纲：{ label, at }，label 来自 PDF 的目录（拿不到就用页码）。 */
export function pdfOutline(tocItems, pageCount) {
  const out = [];
  const walk = (items, depth) => {
    for (const it of items || []) {
      const label = String((it && it.title) || '').trim();
      const page = Number(it && it.pageNumber) || 0;
      if (page >= 1 && page <= pageCount) {
        out.push({ label: label || ('第 ' + page + ' 页'), at: 'page:' + page, level: Math.min(6, depth + 1) });
      }
      if (it && it.items && it.items.length) walk(it.items, depth + 1);
    }
  };
  walk(tocItems, 0);
  return out;
}

/** pdf units：每页一个。pages 是 [{ page, text }]。 */
export function pdfUnits(pages) {
  return (pages || []).map(p => ({ at: 'page:' + p.page, text: p.text || '' }));
}

// ---------- pptx ----------

/** pptx 大纲：每张一条，标题取自该页文本的首行。 */
export function pptxOutline(slides) {
  return (slides || []).map((s, i) => {
    const first = normalize(s && s.text).split('\n')[0].trim();
    return { label: first.slice(0, 60) || ('第 ' + (i + 1) + ' 张'), at: 'slide:' + (i + 1), level: 1 };
  });
}

export function pptxUnits(slides) {
  return (slides || []).map((s, i) => ({ at: 'slide:' + (i + 1), text: s.text || '' }));
}

// ---------- xlsx ----------

/**
 * xlsx 大纲：每个工作表一条。label 是 `名称 (A1:F30)`，空表是 `名称 (empty)`，
 * 隐藏表另加标注。
 * @param {{name, usedRange?: {from:{row,col}, to:{row,col}}, hidden?: boolean, empty?: boolean}[]} sheets
 */
export function xlsxOutline(sheets, cellText) {
  const fmt = r => (r ? cellText.from(r.from) + ':' + cellText.to(r.to) : '');
  return (sheets || []).map(s => {
    const parts = [s.name];
    if (s.empty) parts.push('(empty)');
    else if (s.usedRange) parts.push('(' + fmt(s.usedRange) + ')');
    if (s.hidden) parts.push('(隐藏)');
    return { label: parts.join(' '), at: s.name, level: 1 };
  });
}

export function xlsxUnits(sheets) {
  return (sheets || []).map(s => ({ at: s.name, text: s.text || '' }));
}

// ---------- image ----------

export function imageOutline(path) {
  const name = String(path || '').split(/[\\/]/).pop();
  return [{ label: name || '图片', at: '', level: 1 }];
}

// ---------- 文本类（md / txt / json）----------
//
// 2026-12-04 用户令：AI 在工具内产出最多的就是 md，面板却整类不认（「特别不应该」）；
// 范围用户拍板 = md + txt + json。三种的锚点同形：p:N = 第 N 块。

/** 一块最多多少行：超过就按行再切。AI 的 read_document 单次 24KiB，一行几十字符，
 *  40 行一块读起来正好；不切的话一份没有空行的 json 整个是一块，定位与搜索都无从下手。 */
const TEXT_BLOCK_LINES = 40;
/** 块数上限：超过就把每块的行数翻倍重切（见 splitTextBlocks）。后端索引只收前
 *  MAX_OUTLINE_ITEMS * 40 条（doc_store.index_store），前端切得再多也送不到位；
 *  8MB 的文本按 40 行一切能切出几十万块，回传的那份 JSON 本身就够卡住页面。 */
export const TEXT_MAX_BLOCKS = 8000;

const FENCE_RE = /^ {0,3}(`{3,}|~{3,})/;
const HEADING_RE = /^(#{1,6})(?:\s|$)/;

/** 围栏行 → [围栏串, 围栏串之后的内容（已去空白）]；不是围栏行 → null。 */
function fenceOf(line) {
  const m = FENCE_RE.exec(line);
  return m ? [m[1], line.slice(m[0].length).trim()] : null;
}

/** 这一行能不能结束 fence 这个围栏：同种字符、不短于开头，**后面不能再带内容**。
 *  CommonMark 的闭合行没有 info string——```md 围栏里出现等长的 ```js，那不是闭合行
 *  （2026-12-05 评审发现提前闭合：块从那一行断开，与 markdown-it 的分块对不上）。 */
function closesFence(f, fence) {
  return !!f && !f[1] && f[0].charAt(0) === fence.charAt(0) && f[0].length >= fence.length;
}

/** 按固定的每块行数切一遍（不做上限收敛）。返回 [{ at, line, end, text }]，行号从 1 起、两端都含。 */
function cutText(lines, end, maxLines) {
  const chunks = [];          // [起始行下标, 结束行下标)，0 起、不含端点
  let start = -1, fence = '';
  for (let i = 0; i < end; i += 1) {
    const l = lines[i];
    const m = fenceOf(l);
    if (fence) {
      // 围栏内是一个整体：中间的空行不切，遇到闭合行（见 closesFence）才结束
      if (closesFence(m, fence)) fence = '';
      continue;
    }
    if (!l.trim()) {
      if (start >= 0) { chunks.push([start, i]); start = -1; }
      continue;
    }
    if (start < 0) start = i;
    if (m) fence = m[0];
  }
  if (start >= 0) chunks.push([start, end]);
  const out = [];
  const push = (a, b) => out.push({ at: '', line: a + 1, end: b, text: lines.slice(a, b).join('\n') });
  for (const [a, b] of chunks) {
    const whole = b - a;
    if (whole <= maxLines) { push(a, b); continue; }   // 自然块再短也独立成块
    // 超长的块（没有空行的 json、长代码块）：均分成几段，每段行数相近，不剩一两行的尾巴
    const parts = Math.ceil(whole / maxLines);
    const size = Math.ceil(whole / parts);
    for (let s = a; s < b; s += size) push(s, Math.min(b, s + size));
  }
  out.forEach((blk, i) => { blk.at = 'p:' + (i + 1); });
  return out;
}

/** 块数还是超上限（满是短块的文件：翻倍重切对它无效）：把相邻的块按组并起来，凑到上限以内。
 *  并进去的空行留在块的 text 里。 */
function capBlocks(out, lines) {
  if (out.length <= TEXT_MAX_BLOCKS) return out;
  const per = Math.ceil(out.length / TEXT_MAX_BLOCKS);
  const merged = [];
  for (let i = 0; i < out.length; i += per) {
    const first = out[i];
    const last = out[Math.min(i + per, out.length) - 1];
    merged.push({ at: '', line: first.line, end: last.end,
                  text: lines.slice(first.line - 1, last.end).join('\n') });
  }
  merged.forEach((blk, i) => { blk.at = 'p:' + (i + 1); });
  return merged;
}

/**
 * 把文本切成块：空行分隔；围栏代码块（``` / ~~~）内部是一个整体，哪怕中间有空行；
 * 单块超过 maxLines 行的按行再切；块数超过 TEXT_MAX_BLOCKS 的把行数翻倍重切。
 *
 * **p:N 的 N 是这里切出来的序号**——面板定位、后端 read_document / search_document、
 * AI 给出的锚点三方共用，而规则只此一处：后端不切，它用的 units 是前端解析后回传的
 * （doc_store.index_store）。改这里的切法，同一份文件在旧索引里的锚点就全部错位——
 * revision 没变时后端不会重新要一份，所以别在运行中的版本上改。
 *
 * @param {string} text
 * @param {number} [maxLines]
 * @returns {{ at: string, line: number, end: number, text: string }[]}
 */
export function splitTextBlocks(text, maxLines = TEXT_BLOCK_LINES) {
  const src = String(text == null ? '' : text);
  if (!src.trim()) return [];
  const lines = src.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n').split('\n');
  let end = lines.length;
  while (end > 0 && !lines[end - 1].trim()) end -= 1;   // 文件末尾的空行不算
  let n = Math.max(1, maxLines | 0);
  let out = cutText(lines, end, n);
  let prev = out.length;
  while (out.length > TEXT_MAX_BLOCKS && n < 10240) {
    n *= 2;
    out = cutText(lines, end, n);
    if (out.length === prev) break;       // 块数没少：全是自然块，再翻倍也没用
    prev = out.length;
  }
  return capBlocks(out, lines);
}

/** 行号（从 1 起）落在哪一块；落在块间的空行上返回 null。 */
export function blockAtLine(blocks, line) {
  let lo = 0, hi = blocks.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const b = blocks[mid];
    if (line < b.line) hi = mid - 1;
    else if (line > b.end) lo = mid + 1;
    else return b;
  }
  return null;
}

/** 文本类 units：每块一个单元，锚点前缀 [p:N] 由后端拼（4.2.7）。 */
export function textUnits(blocks) {
  return blocks.map(b => ({ at: b.at, text: b.text }));
}

/**
 * Markdown 大纲：ATX 标题（# ~ ######），围栏代码块里的 # 行不算。条目的 at 是标题
 * 所在的那一块（紧凑写法下一个块里有几个标题，它们指向同一块）。Setext 标题
 * （下一行画 === / ---）不认——AI 写的 md 都是 ATX，而 --- 更多是分隔线。
 *
 * **围栏状态跨块连续**。块可能从围栏中间开始：超过 TEXT_BLOCK_LINES 行的代码块被按行
 * 均分成几段，第二段起开头不在围栏的起始行上。每块各从头判的话，段里的 `# 安装依赖`
 * 就成了标题——大纲是 open_document 返给 AI 的内容，而 AI 写的技术文档里几十行带 #
 * 注释的代码块很常见。块按顺序覆盖全文，状态连着走等价于对全文逐行扫。
 */
export function markdownOutline(blocks) {
  const out = [];
  let fence = '';
  for (const b of blocks || []) {
    for (const l of b.text.split('\n')) {
      const m = fenceOf(l);
      if (fence) {
        if (closesFence(m, fence)) fence = '';
        continue;
      }
      const h = HEADING_RE.exec(l);
      if (h) {
        const label = l.slice(h[1].length).replace(/\s+#+\s*$/, '').trim().slice(0, 80);
        if (label) out.push({ label, at: b.at, level: h[1].length });
        continue;
      }
      if (m) fence = m[0];
    }
  }
  return out;
}
