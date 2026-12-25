// ============================================================
// docview / markdown —— Markdown 渲染器（md）
//
// 用户令：AI 在工具内产出最多的就是 md（设计文档、审计报告、README），
// 面板却整类不认（「特别不应该」）。md 从此在面板认的类型名单里。
//
// 渲染：vendor/markdown-it（index.html 同步引入，与 editor.js / harness/base.js
// 同一种取法）。**html 必须是 false**——文档里写的原始 HTML 一律按文字显示。这一层
// 是安全边界：面板显示的是 AI 写出来的文件，AI 可能被它读到的内容带偏，文件里就
// 可能出现 <script> / <img onerror=…>。markdown-it 在 html:false 时不产生 HTML
// token、文本全部转义，并拒绝 javascript: / vbscript: / file: 这类链接——下面那句
// innerHTML 装的是它拼的 HTML，不是文档里的原文。别把它改成 true。
//
// 块与锚点：p:N = 第 N 块，切法在 outline.js 的 splitTextBlocks。markdown-it 的
// 顶层块级 token 带源文件行区间（map），渲染时**一个顶层块组包进一个容器**，再按
// 它的起始行落在哪一块写 data-at——定位不靠数元素，靠行号。
//
// 链接——面板里的链接分三类，**谁处理点击各不相同，别在这里重复全局那套**：
//   本地文档 / 图片   linkify.js（linkifyNode）渲染后把 <a href> 改写成没有 href 的
//                     [data-doc-open]（聊天流同款）。点击由这里的 onClick 处理：相对这份
//                     文件所在目录补全，发 open-path 事件；宿主接了就在面板里打开那一份，
//                     没接（主界面的文档标签）就提示一句
//   #标题             全局拦截器放行，onClick 收得到：滚到那个标题
//   其余带 href 的     **归 web/js/init.js 的全局链接拦截器**（document 捕获阶段，对一切
//     http(s)://       a[href] 一律 preventDefault + stopPropagation）：http(s) 在壳形态开
//     mailto: ftp: …   工具里的网页标签、无壳时走 /api/open_url；其它协议与本地路径只吞掉。
//     那一步 stopPropagation 之后事件到不了本容器的监听——在这里给这些链接写点击处理
//     是死代码（浏览器实测：点 mailto: 链接，本容器的监听一次都没被调）。
//     被吞掉的那几种悬浮时给一句提示（title），做法与聊天流（harness/ask-md.js）相同
//   javascript: 等    markdown-it（html:false）直接拒掉，渲染成纯文字，没有 <a>
// 不让面板离开应用页面是硬的：WebView 一旦导航走，整个工具就被替换，没有返回入口
// （/api/open_url 的注释里有事故经过）。
// 图片只主动加载两种：内联的 data:image、本机绝对路径（经 /api/office/read，图片
// 在它的白名单里；相对路径按这份文件所在目录补全）。**外链不自动加载**：面板一
// 打开就向第三方发请求，等于把「用户正在看这份文档」播出去——先占位，用户点了
// 才加载。显示不了的（路径不是图片、文件不存在）换成一行文字说明。
//
// 超过 RENDER_MAX_CHARS 的不渲染（markdown-it 渲染大文本会把主线程卡住），整份按
// 纯文本显示（plaintext.js 的 createTextPre）。
// ============================================================

import { splitTextBlocks, textUnits, markdownOutline, blockAtLine } from './outline.js';
import { decodeBytes } from './text.js';
import { findAllRanges, findTextRange } from './hl.js';
import { linkifyNode } from './linkify.js';
import { textTargetsOf, createTextPre, hostNote } from './plaintext.js';
import { KIND_IMAGE, kindOfPath } from './anchor.js';

/** 超过这么多字符就不渲染，见文件头。 */
export const RENDER_MAX_CHARS = 2 * 1024 * 1024;
const ZOOM_MIN = 50, ZOOM_MAX = 200;
const BASE_FONT = 14;      // px，100%

let _md = null;
function engine() {
  if (_md) return _md;
  const ctor = typeof window !== 'undefined' ? window.markdownit : null;
  if (typeof ctor !== 'function') return null;
  _md = ctor({ html: false, linkify: false, typographer: false, breaks: false });
  return _md;
}

/** token 流按顶层块分组：一组 = 一个 level 0 的成对标记（列表 / 引用 / 表格 / 段落）
 *  连同它里面的全部，或一个自带内容的叶子（围栏代码块、分隔线）。逐组渲染，每组
 *  才能各包一个容器。返回 [{ tokens, line }]，line 是源文件行号（从 1 起）。 */
function topGroups(tokens) {
  const groups = [];
  let cur = null;
  const lineOf = (t) => (t.map ? t.map[0] + 1 : 0);
  for (const t of tokens) {
    if (t.level === 0 && t.nesting === 1) {
      cur = { tokens: [t], line: lineOf(t) };
      groups.push(cur);
      continue;
    }
    if (cur) {
      cur.tokens.push(t);
      if (!cur.line) cur.line = lineOf(t);
      if (t.level === 0 && t.nesting === -1) cur = null;
      continue;
    }
    groups.push({ tokens: [t], line: lineOf(t) });
  }
  return groups;
}

/** 标题 / 锚点的规范化名（GitHub 式）：小写、去掉字母数字与空白以外的符号、空白变连字符。 */
function slug(s) {
  return String(s == null ? '' : s).toLowerCase()
    .replace(/[^\p{L}\p{N}\s_-]/gu, '').trim().replace(/\s+/g, '-');
}

export function createMarkdownInstance(inst) {
  let scrollerEl = null, containerEl = null;
  let text = '', blocks = [], lineCount = 0;
  let rowEls = [];                   // 顶层容器元素，按文档顺序（起始行单调不减）
  let preImpl = null;                // 降级形态；非空时它接管定位
  let zoomPct = 100;
  let toastT = 0;

  const applyFont = () => {
    if (containerEl) containerEl.style.fontSize = (BASE_FONT * zoomPct / 100).toFixed(1) + 'px';
  };
  const clearRange = () => {
    if (containerEl) containerEl.querySelectorAll('.dv-range').forEach(el => el.classList.remove('dv-range'));
  };

  /** 面板说明条上说一句，三秒后收起——收的时候文字还是这一句才收（期间 AI 的
   *  show_in_viewer 可能换了说明，那是它自己的，不该被这里带掉）。走实例的 setNote
   *  （说明条归面板壳的 React 仓库；自动收起随实例销毁信号取消）。 */
  const say = (msg) => {
    if (inst && typeof inst.setNote === 'function') { inst.setNote(msg, 3000); return; }
    const el = inst && inst.noteEl;
    if (!el) return;
    const t = el.querySelector('.dv-note-t');
    if (!t) return;
    t.textContent = msg; el.hidden = false;
    clearTimeout(toastT);
    toastT = setTimeout(() => {
      if (el.isConnected && t.textContent === msg) el.hidden = true;
    }, 3000);
  };

  // ---- 路径 ----

  /** 这份文件所在目录（两种分隔符都认）。 */
  const docDir = () => {
    const p = String(inst.path || '');
    const i = Math.max(p.lastIndexOf('\\'), p.lastIndexOf('/'));
    return i > 0 ? p.slice(0, i) : '';
  };

  /** markdown-it 输出的 href 是百分号编码过的；解码失败（文件名里真有裸 %）就用原文。 */
  const decodeHref = (raw) => {
    try { return decodeURIComponent(String(raw)); } catch (_) { return String(raw); }
  };

  /** 文档里写的地址 → 本机绝对路径；不是本地路径（带协议、UNC、空的）返回空串。 */
  const resolveLocal = (raw) => {
    let s = (raw == null ? '' : decodeHref(raw)).trim();
    s = s.replace(/#.*$/, '').replace(/:\d+(?::\d+)?$/, '');   // 锚点与行号后缀
    if (!s) return '';
    if (/^[a-z][a-z0-9+.-]*:/i.test(s) && !/^[a-z]:[\\/]/i.test(s)) return '';   // 带协议（盘符除外）
    if (/[\\/]{2}/.test(s.slice(0, 2))) return '';                                  // UNC / 协议相对：不走网络路径
    if (/^[a-z]:[\\/]/i.test(s)) return s.replace(/\//g, '\\');
    const d = docDir();
    if (!d) return '';
    const out = [];
    for (const part of (d + '\\' + s.replace(/\//g, '\\')).split('\\')) {
      if (!part || part === '.') continue;
      if (part === '..') { if (out.length > 1) out.pop(); continue; }              // 不越过盘符
      out.push(part);
    }
    return out.join('\\');
  };

  /** 把一份本地文档交给宿主（面板里打开那一份）；宿主没接就提示。只被 [data-doc-open]
   *  调用——那种链接是 linkify.js 认过的文档路径，没有 href。 */
  const openDoc = (path, at) => {
    const abs = resolveLocal(String(path == null ? '' : path).trim());
    if (abs && kindOfPath(abs)) {
      if (inst.hasListeners && inst.hasListeners('open-path')) {
        inst._emit('open-path', { path: abs, at: at || '' });
        return;
      }
      say('请在主界面打开：' + abs);
      return;
    }
    say('面板里只打开文档与图片；其它文件请点右上角「在主界面打开」');
  };

  /** 点击只收得到两类：没有 href 的 [data-doc-open]，与全局拦截器放行的 #锚点。带 href
   *  的其它链接在 document 捕获阶段就被拦下并 stopPropagation 了（见文件头「链接」）。 */
  const onClick = (e) => {
    if (!containerEl) return;
    const opened = e.target.closest('[data-doc-open]');
    if (opened && containerEl.contains(opened)) {
      e.preventDefault();
      openDoc(decodeHref(opened.getAttribute('data-doc-open') || ''),
              decodeHref(opened.getAttribute('data-doc-at') || ''));
      return;
    }
    const a = e.target.closest('a[href]');
    if (!a || !containerEl.contains(a)) return;
    const href = a.getAttribute('href') || '';
    if (href.charAt(0) !== '#') return;
    e.preventDefault();
    const want = slug(decodeHref(href.slice(1)));
    if (!want) return;
    for (const h of containerEl.querySelectorAll('h1, h2, h3, h4, h5, h6')) {
      if (slug(h.textContent) === want) {
        scrollerEl.scrollTop = h.offsetTop - 8;
        return;
      }
    }
    say('文档里没有找到这个标题：' + want);
  };

  // ---- 图片 ----

  /** 见文件头「图片」。 */
  const placeImages = (root) => {
    const doc = root.ownerDocument;
    const miss = (img, why) => {
      const ph = doc.createElement('span');
      ph.className = 'dv-md-img-miss';
      ph.textContent = '[图片' + (img.alt ? '：' + img.alt : '') + '（' + why + '）]';
      if (img.parentNode) img.replaceWith(ph);
    };
    for (const img of [...root.querySelectorAll('img')]) {
      const src = img.getAttribute('src') || '';
      if (/^data:image\//i.test(src)) continue;                 // 内联图片：照常显示
      if (/^https?:/i.test(src)) {
        // 外链：占位，用户点了才加载
        const btn = doc.createElement('button');
        btn.type = 'button';
        btn.className = 'dv-md-img-btn';
        let host = src;
        try { host = new URL(src).host || src; } catch (_) {}
        btn.textContent = '加载外链图片：' + host;
        btn.addEventListener('click', (e) => {
          e.preventDefault();
          e.stopPropagation();
          img.addEventListener('error', () => miss(img, '加载失败'), { once: true });
          btn.replaceWith(img);
          img.src = src;
        });
        if (img.alt) btn.title = img.alt;
        img.replaceWith(btn);
        continue;
      }
      const abs = resolveLocal(src);
      if (abs && kindOfPath(abs) === KIND_IMAGE) {
        img.addEventListener('error', () => miss(img, '文件读不到'), { once: true });
        img.src = '/api/office/read?path=' + encodeURIComponent(abs);
      } else {
        miss(img, src ? '面板里显示不了' : '没有地址');
      }
    }
  };

  /** 视口顶部所在的容器元素（行号单调不减，二分）。顶部落在两块的间隙里算**下一块**：
   *  goTo 滚过去时留了 8px 空白，视口顶部正好在间隙里——算给上一块的话，AI 定位到
   *  p:3 之后 get_view 报的是 p:2，「从当前位置往下读」就错了一块（浏览器实测）。 */
  const elAtTop = () => {
    if (!scrollerEl || !rowEls.length) return null;
    const t = scrollerEl.scrollTop + 1;
    let lo = 0, hi = rowEls.length - 1, idx = 0;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (rowEls[mid].offsetTop <= t) { idx = mid; lo = mid + 1; } else hi = mid - 1;
    }
    const cur = rowEls[idx];
    const next = rowEls[idx + 1];
    if (next && t > cur.offsetTop + cur.offsetHeight) return next;
    return cur;
  };

  /** 起始行落在 [fromLine, toLine] 里的容器。范围高亮要盖住其中**每一个**——一个源块
   *  可以有几个容器（段落后面不空行直接接列表），一个容器也可以跨几个源块（列表项之间
   *  空一行的列表、中间有空行的引用：markdown-it 把它当成一个列表 / 一段引用，第二块起
   *  没有自己的容器）。后一种情况这个范围里一个容器起始都没有，就退回覆盖 fromLine 的
   *  那一个——否则这些块定位不到，AI 说 p:5 面板报「定位失败」。 */
  const elsBetween = (fromLine, toLine) => {
    const out = [];
    let cover = null;
    for (const el of rowEls) {
      const l = Number(el.getAttribute('data-line')) || 0;
      if (l < fromLine) { cover = el; continue; }
      if (l > toLine) break;
      out.push(el);
    }
    return out.length ? out : (cover ? [cover] : []);
  };

  return {
    async parse(bytes) {
      text = decodeBytes(bytes);
      blocks = splitTextBlocks(text);
      lineCount = blocks.length ? blocks[blocks.length - 1].end : 0;
      return { outline: markdownOutline(blocks), units: textUnits(blocks) };
    },

    async render(root) {
      scrollerEl = root;
      const doc = root.ownerDocument;
      const md = engine();
      containerEl = doc.createElement('div');
      containerEl.className = 'dv-md-host';
      root.appendChild(containerEl);
      applyFont();
      containerEl.addEventListener('click', onClick);
      // 空文件、只有空白的文件：说一句，别让用户对着一片空白猜是不是没加载出来
      if (!lineCount) { hostNote(doc, containerEl, '（空文件）'); return; }
      if (!md || text.length > RENDER_MAX_CHARS) {
        containerEl.classList.add('dv-md-host-pre');
        if (md) say('文件较大，按纯文本显示');
        preImpl = createTextPre(text, blocks, lineCount);
        preImpl.mount(root, containerEl);
        return;
      }
      rowEls = [];
      const tokens = md.parse(text, {});
      let lastLine = 1;
      for (const g of topGroups(tokens)) {
        const line = g.line || lastLine;
        lastLine = line;
        const blk = doc.createElement('div');
        blk.className = 'dv-md-block';
        blk.innerHTML = md.renderer.render(g.tokens, md.options, {});
        blk.setAttribute('data-line', String(line));
        const b = blockAtLine(blocks, line);
        if (b) blk.setAttribute('data-at', b.at);
        containerEl.appendChild(blk);
        rowEls.push(blk);
      }
      // 后处理：正文里的文档路径可点（linkify 改写成没有 href 的 [data-doc-open]，点击在 onClick 里处理）
      try { linkifyNode(containerEl); } catch (_) {}
      containerEl.querySelectorAll('a[href]').forEach(a => {
        const href = a.getAttribute('href') || '';
        a.classList.add('dv-md-link');
        // 全局拦截器会吞掉、又不给任何反馈的那几种（mailto: / ftp: / 指向非文档文件的本地
        // 路径）：悬浮时说一句。#锚点与 http(s) 各有去处，不标
        if (href.charAt(0) === '#' || /^https?:/i.test(href)) return;
        const proto = /^[a-z][a-z0-9+.-]*:/i.exec(href);
        a.title = (proto && !/^[a-z]:[\\/]/i.test(href))
          ? '面板里不打开 ' + proto[0].toLowerCase() + ' 链接'
          : '面板里只打开文档与图片；其它文件请点右上角「在主界面打开」';
      });
      placeImages(containerEl);
    },

    goTo(loc) {
      const targets = textTargetsOf(loc);
      if (!targets.length) return false;
      clearRange();
      if (preImpl) return preImpl.goTo(targets);
      const a = blocks[targets[0] - 1], z = blocks[targets[targets.length - 1] - 1];
      if (!a || !z) return false;
      const els = elsBetween(a.line, z.end);
      if (!els.length) return false;
      if (targets.length > 1) els.forEach(el => el.classList.add('dv-range'));
      scrollerEl.scrollTop = els[0].offsetTop - 8;
      return true;
    },

    revealTarget(loc, quote) {
      const targets = textTargetsOf(loc);
      if (!targets.length) return null;
      if (preImpl) return preImpl.revealTarget(targets, quote);
      const b = blocks[targets[0] - 1];
      const el = b ? elsBetween(b.line, b.end)[0] : null;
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
      const el = elAtTop();
      if (!el) return '';
      const b = blockAtLine(blocks, Number(el.getAttribute('data-line')) || 0);
      return b ? b.at : '';
    },

    position() {
      if (preImpl) return preImpl.position();
      const el = elAtTop();
      return el ? '第 ' + el.getAttribute('data-line') + ' 行，共 ' + lineCount + ' 行' : '';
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
      clearTimeout(toastT);
      try { if (containerEl) containerEl.removeEventListener('click', onClick); } catch (_) {}
      try { if (containerEl) containerEl.innerHTML = ''; } catch (_) {}
      containerEl = null;
      scrollerEl = null;
      rowEls = [];
      preImpl = null;
    },
  };
}
