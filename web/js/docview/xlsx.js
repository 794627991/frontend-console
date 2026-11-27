// ============================================================
// docview / xlsx —— 表格渲染器（包装 @extend-ai/react-xlsx）
//
// 引擎本身在 office-engine.js 里已经接好了（Step 1）。这里只做 docview 需要
// 的那几件：大纲（每表一条）、表名/范围的定位、单元格锚点、位置提示。
//
// 重要（6.1.5、4.2.4）：**网格是 canvas，做不了 quote 高亮**，ZCode 也做不了。
// search_document 在 xlsx 上返回 Sheet!A1，定位到那个单元格就算完成。
//
// **接口按 vendor 源码核过**（2026-11-26 评审 B2）：
//   控制器字段：sheets / activeSheetIndex / setActiveSheetIndex /
//              getCellSnapshotAsync / getRowsBatchAsync / zoomScale / setZoomScale
//   不存在：viewer.controller（要用 getController()）、activeSheet、
//          setActiveSheet、activateSheet、usedRange
// ============================================================

import { esc } from './esc.js';
import { xlsxOutline, xlsxUnits } from './outline.js';
import { formatCell, columnName } from './anchor.js';

/** 每个表最多读多少行（AI 读全表没有意义，也读不完）。 */
const MAX_ROWS = 200;
/** 单表最多读多少列。`getCellDisplayValue` 是**同步 wasm 调用**，逐格读
 *  7 表 × 数百行 × 数十列 = 数万次调用会把主线程卡死（2026-11-27 实测：
 *  页面的 Runtime.evaluate 直接 10 秒超时）。这两个上限合起来把单次
 *  units 构建压在几千次调用以内。 */
const MAX_COLS = 20;

export function createXlsxInstance(inst) {
  let viewer = null, host = null, sheets = [];
  let activeSheet = '';
  let unitsBySheet = {};      // 表名 → [{at, text}]

  /** 控制器（引擎 handle 暴露 getter 语义的 controller 字段；见 office-engine）。 */
  const ctrl = () => (viewer && viewer.controller) || null;

  const sheetList = () => {
    const c = ctrl();
    if (!c) return sheets;
    try {
      const list = c.sheets || [];
      if (list.length) {
        return list.map((s) => ({
          name: s.name || s.sheetName || '',
          hidden: !!s.hidden,
          index: typeof s.index === 'number' ? s.index : undefined,
        }));
      }
    } catch (_) {}
    return sheets;
  };

  const idxOf = (name) => {
    const list = sheetList();
    const want = String(name || '');
    let i = list.findIndex((s) => s.name === want);
    if (i < 0) {
      const low = want.toLowerCase();
      i = list.findIndex((s) => String(s.name).toLowerCase() === low);
    }
    return i;
  };

  /** 把一行的单元格拼成可读文本（用作 units / 查找语料）。 */
  const rowText = (cells) => {
    if (!Array.isArray(cells)) return '';
    const parts = [];
    for (let c = 0; c < cells.length; c += 1) {
      const cell = cells[c];
      const v = cell == null ? ''
        : (typeof cell === 'object'
            ? (cell.displayValue != null ? cell.displayValue
               : (cell.value != null ? cell.value : ''))
            : cell);
      const t = String(v == null ? '' : v).trim();
      if (t) parts.push(columnName(c + 1) + '=' + t);
    }
    return parts.join(' ');
  };

  /** 读某表的一行（用 `getCellDisplayValue` 逐格拼）。
   *
   *  **为什么不用 `getRowsBatchAsync`**：2026-11-27 真机实测（D:\doc 的
   *  H11平台BSP部分内存统计.xlsx），控制器上这个名字**属性存在但值是
   *  `undefined`**（`Object.getOwnPropertyDescriptor` 的 value 就是
   *  undefined）——B2 那次「vendor 源码核过」核的是 .d.ts 的声明，
   *  声明里有的方法在运行时不一定挂上（惰性/条件挂载）。同批失效的还有
   *  `getCellSnapshotAsync`。真正可用的是 `getCellDisplayValue(表索引, 行, 列)`
   *  与 `getCellFormula(表索引, 行, 列)`，实测都能取到值。 */
  const cellVal = (c, sheetIdx, row, col) => {
    try {
      if (typeof c.getCellDisplayValue === 'function') {
        const v = c.getCellDisplayValue(sheetIdx, row, col);
        return v == null ? '' : String(v);
      }
    } catch (_) {}
    return '';
  };

  /** 读所有表的已用区域，攒 units。 */
  const buildUnits = async () => {
    const c = ctrl();
    const out = {};
    const rawList = (c && Array.isArray(c.sheets)) ? c.sheets : [];
    if (!c || !rawList.length) return out;
    for (let i = 0; i < rawList.length; i += 1) {
      const s = rawList[i] || {};
      const name = s.name || '';
      if (!name) continue;
      const r0 = Number.isInteger(s.minUsedRow) ? s.minUsedRow : 0;
      const r1 = Number.isInteger(s.maxUsedRow) ? s.maxUsedRow : -1;
      const c0 = Number.isInteger(s.minUsedCol) ? s.minUsedCol : 0;
      const c1 = Number.isInteger(s.maxUsedCol) ? s.maxUsedCol : -1;
      const rows = [];
      if (r1 >= r0 && c1 >= c0) {
        const stopR = Math.min(r1, r0 + MAX_ROWS - 1);
        const stopC = Math.min(c1, c0 + MAX_COLS - 1);
        for (let r = r0; r <= stopR; r += 1) {
          const parts = [];
          for (let k = c0; k <= stopC; k += 1) {
            const t = cellVal(c, i, r, k).trim();
            if (t) parts.push(columnName(k + 1) + '=' + t);
          }
          if (parts.length) {
            rows.push({ at: name + '!' + columnName(c0 + 1) + (r + 1),
                        text: name + ' 第' + (r + 1) + '行: ' + parts.join(' ') });
          }
          // 每 40 行让出一次主线程——25 万格的表也不会把界面冻住
          if ((r - r0) % 40 === 39) await new Promise(res => setTimeout(res, 0));
        }
      }
      out[name] = rows;
    }
    return out;
  };

  return {
    async parse() {
      // 引擎解析要等 viewer 起来；大纲与 units 在 render 之后补
      sheets = [];
      return { outline: [], units: [] };
    },

    async render(root, i) {
      const eng = window.OfficeEngine;
      if (!eng || typeof eng.openXlsx !== 'function') {
        throw new Error('渲染引擎未加载（office-engine.js）');
      }
      host = document.createElement('div');
      host.className = 'dv-xlsx-host';
      root.appendChild(host);
      viewer = await eng.openXlsx(host, i.buf, {});
      if (document.body.classList.contains('light')) {
        try { viewer.setOptions && viewer.setOptions({ isDark: false }); } catch (_) {}
      }
      await this._syncOutline(i);
    },

    /** 大纲与 units（评审 B2：旧的 units 文本全空、usedRange 从未赋值）。
     *
     *  **必须等 sheets 真正就绪**（2026-11-27 真机实测）：库的
     *  `getController()` 会先吐一个 `sheets: []` 的空壳，几百毫秒后才换成
     *  真数据。旧码拿到空壳就当「这表没有内容」，units / outline 恒空且
     *  不报错。这里轮询到 list 非空（最多 8 秒），再产出。 */
    async _syncOutline(i) {
      let list = sheetList();
      const t0 = Date.now();
      while (!list.length && Date.now() - t0 < 8000) {
        await new Promise(r => setTimeout(r, 150));
        list = sheetList();
      }
      if (!list.length) return;
      unitsBySheet = await buildUnits();
      const outline = xlsxOutline(list, { from: formatCell, to: formatCell });
      i.info.outline = outline;
      // units：每表若干「第 N 行」单元，AI 才能读到内容
      const flat = [];
      for (const s of list) {
        for (const u of (unitsBySheet[s.name] || [])) flat.push(u);
      }
      i.info.units = flat.length ? xlsxUnits(flat.map(u => ({ name: u.at, text: u.text }))) : [];
      i._emit && i._emit('outline', outline);
    },

    goTo(loc) {
      const c = ctrl();
      if (!c || !loc.sheet) return false;
      const idx = idxOf(loc.sheet);
      if (idx < 0) return false;
      activeSheet = sheetList()[idx].name;
      try {
        // 真实接口是 setActiveSheetIndex（旧码的 setActiveSheet 不存在）
        if (typeof c.setActiveSheetIndex === 'function') c.setActiveSheetIndex(idx);
        else if (typeof viewer.setSheetIndex === 'function') viewer.setSheetIndex(idx);
        else return false;
      } catch (_) { return false; }
      if (loc.range) {
        const rng = formatCell(loc.range.from) + ':' + formatCell(loc.range.to);
        try {
          if (viewer.setOptions) {
            viewer.setOptions({ highlightedRanges: [rng], autoScrollToHighlightedRanges: true });
          }
        } catch (_) {}
      }
      return true;
    },

    revealTarget(loc) {
      // 网格无 quote 高亮；单元格级定位到那一格
      if (!this.goTo(loc)) return null;
      return { el: host };
    },

    /** 只判定表名是否存在（不切表、不高亮）。 */
    probe(loc) {
      if (!loc.sheet) return false;
      return idxOf(loc.sheet) >= 0;
    },

    findByCell(ref) {
      const c = ctrl();
      if (!c || !c.getCellSnapshotAsync) return null;
      return c.getCellSnapshotAsync(0, ref.row, ref.col);
    },

    /** 查找：网格是 canvas，没有 DOM 可搜——在 units 文本里找，返回命中的
     *  第一个表的定位（编号对应单元格名，用户能看到那一行）。
     *  评审 B2：旧实现恒返回空数组，导致 xlsx 上「查找」完全无效。 */
    findAll(quote) {
      const q = String(quote || '').trim().toLowerCase();
      if (!q) return [];
      const out = [];
      for (const name of Object.keys(unitsBySheet)) {
        for (const u of unitsBySheet[name]) {
          if (String(u.text).toLowerCase().includes(q)) out.push(u.at);
        }
      }
      return out;
    },

    position() {
      const c = ctrl();
      if (!c) return '';
      try {
        const list = sheetList();
        const idx = Number.isInteger(c.activeSheetIndex) ? c.activeSheetIndex : 0;
        const s = list[idx];
        const name = (s && s.name) || activeSheet;
        if (!name) return '';
        // 4.2.4「上报位置 = 活动表 + 活动单元格」：网格是 canvas，没有 DOM 位置
        // 可算，活动单元格只能从控制器读。`activeCellAddress` 已经是 "B3" 这种
        // 现成字符串（A1 记法），`activeCell` 是 {row, col} 零基坐标。
        const addr = c.activeCellAddress
          || (c.activeCell ? formatCell({ row: (c.activeCell.row | 0) + 1,
                                          col: (c.activeCell.col | 0) + 1 }) : '');
        return addr ? ('表：' + name + ' ' + addr) : ('表：' + name);
      } catch (_) { return ''; }
    },

    /** 当前选区文本（4.2.4：上限 50 行 × 20 列，TSV）。
     *  只报活动单元格所在的那一块，不遍历整表——这是「用户选中了什么」。 */
    selectionText() {
      const c = ctrl();
      const sel = c && c.selections;
      if (!sel) return '';
      try {
        // vendor 的 selections 形态未在 .d.ts 里定型，取「最后一块」即活动选区
        const last = Array.isArray(sel) ? sel[sel.length - 1] : (sel.active || null);
        if (!last) return '';
        const top = last.top != null ? last.top : (last.start && last.start.row);
        const left = last.left != null ? last.left : (last.start && last.start.col);
        const bottom = last.bottom != null ? last.bottom : (last.end && last.end.row);
        const right = last.right != null ? last.right : (last.end && last.end.col);
        if (top == null || left == null) return '';
        const r0 = Math.max(0, top | 0), c0 = Math.max(0, left | 0);
        const r1 = Math.min(r0 + 50, (bottom == null ? r0 : bottom | 0) + 1);
        const c1 = Math.min(c0 + 20, (right == null ? c0 : right | 0) + 1);
        const lines = [];
        for (let r = r0; r < r1; r += 1) {
          const row = [];
          for (let k = c0; k < c1; k += 1) row.push(formatCell({ row: r + 1, col: k + 1 }));
          lines.push(row.join('\t'));
        }
        return lines.length > 1 ? lines.join('\n') : lines[0];
      } catch (_) { return ''; }
    },

    resize() { /* 宽度自适应由库自己观察 */ },

    /** Ctrl+滚轮缩放。delta=0 查询当前百分比。
     *  真实接口是 `controller.setZoomScale(倍率)`（不是 setZoom）。 */
    zoom(delta) {
      const c = ctrl();
      if (!c) return this._z || 100;
      if (!delta) return this._z || (c.zoomScale ? c.zoomScale * 100 : 100);
      this._z = Math.min(300, Math.max(50, (this._z || 100) + delta * 10));
      try {
        if (typeof c.setZoomScale === 'function') c.setZoomScale(this._z / 100);
        else if (typeof c.zoomIn === 'function') (delta > 0 ? c.zoomIn() : c.zoomOut());
      } catch (_) {}
      return this._z;
    },

    destroy() {
      try { if (viewer && viewer.dispose) viewer.dispose(); } catch (_) {}
      try { if (if_has(viewer, 'destroy')) viewer.destroy(); } catch (_) {}
      try { if (host) host.innerHTML = ''; } catch (_) {}
      viewer = null; host = null; sheets = []; unitsBySheet = {};
    },
  };
}

function if_has(obj, k) { return obj && typeof obj[k] === 'function'; }
