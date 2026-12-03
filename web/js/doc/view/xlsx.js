// ============================================================
// docview / xlsx —— 表格渲染器（包装 @extend-ai/react-xlsx）
//
// 引擎本身在 office-engine.js 里已经接好了（Step 1）。这里只做 docview 需要
// 的那几件：大纲（每表一条）、表名/范围的定位、单元格锚点、位置提示。
//
// 重要（6.1.5、4.2.4）：**网格是 canvas，做不了 quote 高亮**，ZCode 也做不了。
// search_document 在 xlsx 上返回 Sheet!A1，定位到那个单元格就算完成。
//
// **接口按 vendor 源码核过**（2026-11-26 评审 B2 / a706 评审文档 12.2）：
//   控制器字段：sheets / activeSheetIndex / setActiveSheetIndex /
//              getCellSnapshotAsync / getRowsBatchAsync / getCellDisplayValue /
//              selectionRanges / zoomScale / setZoomScale
//   不存在：activeSheet、setActiveSheet、activateSheet、usedRange
//   **viewer.controller 也不存在**——要用 getController()（office-engine 的
//   handle 上包了一个 `controller` getter 每次现取，本研究里 `ctrl()` 用它）。
// ============================================================

import { OfficeEngine } from '../office-engine.js';
import { esc } from './esc.js';
import { xlsxOutline } from './outline.js';
import { formatCell, columnName } from './anchor.js';

/** 每个表最多读多少行（AI 读全表没有意义，也读不完）。 */
const MAX_ROWS = 200;
/** 单表最多读多少列（4.2.8：每个单元 25 行、最多 60 列）。`getCellDisplayValue`
 *  是**同步 wasm 调用**，逐格读数万次会把主线程卡死（2026-11-27 实测：
 *  页面的 Runtime.evaluate 直接 10 秒超时）。 */
const MAX_COLS = 60;
/** 一个单元多少行（4.2.7 的 cursor 口径：xlsx 一个单元 25 行）。 */
const UNIT_ROWS = 25;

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

  /** 读一格。**vendor 的签名是 `getCellDisplayValue({row, col})`**。
   *
   *  a706 评审 B2（2026-11-27 真机复现）：原来写成 `(表索引, 行, 列)` 是错的。
   *  vendor 实现（`index.js:2779`）：
   *    `const getCellDisplayValue2 = React.useCallback((cell) => {`
   *      `if (cell && activeSheet) { ... workerCellSnapshotCache ... }`
   *      `const worksheet = getActiveWorksheet(); if (!worksheet || !cell) return "";`
   *  ——只收一个对象，且**只读活动表**。传 `(0,0,0)` 时 `cell` 就是 `0`，命中
   *  `!cell` 直接返回空串；传 `(0,1,0)` 时 `cell` 是数字，`cell.row` 是
   *  undefined。实测 `(0,0,0)` → `""`、`({row:0,col:0})` → 「设备OS与MMZ内存
   *  划分方式」，判据明确。
   *
   *  **必须切到目标表再读**：这函数没有表索引参数，读的永远是活动表。 */
  const cellVal = (c, row, col) => {
    try {
      if (typeof c.getCellDisplayValue === 'function') {
        const v = c.getCellDisplayValue({ row: row, col: col });
        return v == null ? '' : String(v);
      }
    } catch (_) {}
    return '';
  };

  /** 读所有表的已用区域，攒 units。**每张表先切过去**（见 cellVal 的说明）。
   *
   *  **单元格式照 4.2.7**（a706 评审 P2）：原来自创「表名 第N行: A=值」，
   *  既不是 ZCode 的 `Revenue rows 1–25` + markdown 表，也没标截断。现在
   *  每个单元 25 行，表头是列字母、首列是行号；超出上限如实标注。
   *  返回 { [表名]: [{at, text, sheet, rowFrom, rowTo}] }。
   *
   *  **每次读之前必须重新 getController()**（2026-11-27 真机实测）：控制器
   *  是 React 那层 useMemo 出来的新对象，`getController()` **每次返回的不是
   *  同一个实例**——切表后旧对象上的 `activeSheetIndex` 恒为旧值、
   *  `getCellDisplayValue` 也永远读旧表。实测 7 张表全读到同一张的内容
   *  （「B2=19736」在每张表里都能读到）。原来 `const c = ctrl()` 只取一次，
   *  就是这个 bug。现在每张表现取。 */
  const buildUnits = async () => {
    const c0v = ctrl();
    const out = {};
    const rawList = (c0v && Array.isArray(c0v.sheets)) ? c0v.sheets : [];
    if (!c0v || !rawList.length) return out;
    const originIdx = Number.isInteger(c0v.activeSheetIndex) ? c0v.activeSheetIndex : 0;
    for (let i = 0; i < rawList.length; i += 1) {
      const s = rawList[i] || {};
      const name = s.name || '';
      if (!name) continue;
      // 切到这张表（getCellDisplayValue 只读活动表）
      try {
        const cNow = ctrl();
        if (typeof cNow.setActiveSheetIndex === 'function' && cNow.activeSheetIndex !== i) {
          cNow.setActiveSheetIndex(i);
        }
        // React state 生效需要时间；轮询到 activeSheetIndex 真的变了再读，
        // 最多等 1.2 秒（慢机器）。**不能只等一个 setTimeout(0)**——实测
        // 一次 0ms 不足时读到的是上一张表。
        const t0 = Date.now();
        while (Date.now() - t0 < 1200) {
          const chk = ctrl();
          if (chk && chk.activeSheetIndex === i) break;
          await new Promise(r => setTimeout(r, 30));
        }
      } catch (_) { /* 切不过去就按当前表读，至少不阻断其它表 */ }
      // **读取也现取控制器**（异步过程中对象可能又换了）
      const c = ctrl();
      if (!c) { out[name] = []; continue; }
      const r0 = Number.isInteger(s.minUsedRow) ? s.minUsedRow : 0;
      const r1 = Number.isInteger(s.maxUsedRow) ? s.maxUsedRow : -1;
      const c0 = Number.isInteger(s.minUsedCol) ? s.minUsedCol : 0;
      const c1 = Number.isInteger(s.maxUsedCol) ? s.maxUsedCol : -1;
      const rows = [];
      if (r1 < r0 || c1 < c0) { out[name] = rows; continue; }

      const stopR = Math.min(r1, r0 + MAX_ROWS - 1);
      const stopC = Math.min(c1, c0 + MAX_COLS - 1);
      const colOmitted = stopC < c1;

      // 逐 25 行一单元
      for (let uStart = r0; uStart <= stopR; uStart += UNIT_ROWS) {
        const uEnd = Math.min(stopR, uStart + UNIT_ROWS - 1);
        const header = ['', ...Array.from({ length: stopC - c0 + 1 },
          (_, k) => columnName(c0 + k + 1))];
        const body = [header.join(' | '),
                      '|' + header.map(() => '---').join('|') + '|'];
        let anyText = false;
        for (let r = uStart; r <= uEnd; r += 1) {
          const cells = [];
          // **逐行现取控制器**：读一单元最多 25×60=1500 格，期间若 React
          // 重渲染换了对象，旧对象上的 getCellDisplayValue 读的还是老表。
          const cr = ctrl() || c;
          for (let k = c0; k <= stopC; k += 1) {
            const t = cellVal(cr, r, k).trim();
            if (t) anyText = true;
            // 竖线会破坏 markdown 表：换成全角
            cells.push(t.replace(/\|/g, '｜'));
          }
          body.push('| ' + (r + 1) + ' | ' + cells.join(' | ') + ' |');
          // 每 8 行让出一次主线程——大表也不会把界面冻住
          if ((r - uStart) % 8 === 7) await new Promise(res => setTimeout(res, 0));
        }
        if (!anyText) continue;           // 全空区段不产生单元
        let text = '## Sheet ' + name + ' rows ' + (uStart + 1) + '–' + (uEnd + 1) + '\n'
                 + body.join('\n');
        if (colOmitted) {
          text += '\n(columns ' + columnName(stopC + 2) + '–' + columnName(c1 + 1)
                + ' are NOT indexed; this index covers columns A–'
                + columnName(stopC + 1) + '.)';
        }
        if (stopR < r1) {
          // **提示必须诚实**（2026-11-27 评审 P1-3）：原来写的是
          // `read {name} for all`，但 read_document 走的还是这个 buildUnits，
          // 第 201 行永远拿不到——AI 照提示去读，会从头再读一遍同样的内容。
          text += '\n(' + (r1 - stopR) + ' more rows are NOT indexed; '
                + 'this index covers rows 1–' + (stopR + 1)
                + '. Search this sheet by name to check whether the value you '
                + 'need is in the covered range.)';
        }
        rows.push({ at: name + '!' + columnName(c0 + 1) + (uStart + 1),
                    text, sheet: name, rowFrom: uStart + 1, rowTo: uEnd + 1 });
      }
      out[name] = rows;
    }
    // 读完后切回原来的表（用户看到的位置不该被采集流程改掉）
    try {
      const cEnd = ctrl();
      if (cEnd && typeof cEnd.setActiveSheetIndex === 'function'
          && cEnd.activeSheetIndex !== originIdx) {
        cEnd.setActiveSheetIndex(originIdx);
      }
    } catch (_) {}
    return out;
  };

  return {
    async parse() {
      // 引擎解析要等 viewer 起来；大纲与 units 在 render 之后补
      sheets = [];
      return { outline: [], units: [] };
    },

    async render(root, i) {
      const eng = OfficeEngine;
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
      // units：每表若干「25 行」单元，AI 才能读到内容（4.2.7 的口径）
      const flat = [];
      for (const s of list) {
        for (const u of (unitsBySheet[s.name] || [])) flat.push(u);
      }
      i.info.units = flat;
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
      } else {
        // **上一轮的范围高亮要清掉**（a706 评审 P3）：只加不清的话，定位到
        // Sheet!B2 之后，上一次的高亮范围还挂着。
        try {
          if (viewer.setOptions) viewer.setOptions({ highlightedRanges: [] });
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

    /** 查找（锚点式）。网格是 canvas，没有 DOM Range 可涂——返回锚点字符串
     *  数组，`core.find` 走 findAnchors 分支逐个 `locate` 跳转，不涂高亮。
     *
     *  a706 评审 B2-4：旧的 `findAll` 返回字符串锚点却被 `paintRanges` 当
     *  Range 用，`new Highlight('Sheet1!A1')` 抛 TypeError（实测），
     *  整个查找功能崩掉。 */
    findAnchors(quote) {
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

    /** 保底实现（`core.find` 在没 findAnchors 时才用）：返回空数组，
     *  绝不返回字符串让 paintRanges 崩。 */
    findAll() { return []; },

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
     *
     *  **字段名按 vendor 实测更正**（a706 评审 B2-3）：控制器上没有
     *  `selections`（全 chunk 出现 0 次），真实字段是
     *  `selectionRanges: readonly XlsxCellRange[]`（每项 `{start:{row,col},
     *  end:{row,col}}`，零基）与 `selectedValue: string`。旧实现读
     *  `c.selections` 恒 undefined，整个方法恒返回空串。
     *  另外旧实现在循环里推的是 `formatCell(...)` 的**单元格地址**而不是内容
     *  ——就算字段名对了，输出也不是 TSV 内容。 */
    selectionText() {
      const c = ctrl();
      if (!c) return '';
      try {
        const ranges = Array.isArray(c.selectionRanges) ? c.selectionRanges : [];
        const last = ranges.length ? ranges[ranges.length - 1] : (c.selection || null);
        if (!last || !last.start) return '';
        const r0 = Math.max(0, (last.start.row | 0));
        const c0 = Math.max(0, (last.start.col | 0));
        const rEnd = last.end && Number.isInteger(last.end.row) ? last.end.row : r0;
        const cEnd = last.end && Number.isInteger(last.end.col) ? last.end.col : c0;
        const r1 = Math.min(rEnd + 1, r0 + 50);
        const c1 = Math.min(cEnd + 1, c0 + 20);
        const lines = [];
        for (let r = r0; r < r1; r += 1) {
          const row = [];
          for (let k = c0; k < c1; k += 1) row.push(cellVal(ctrl() || c, r, k));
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
