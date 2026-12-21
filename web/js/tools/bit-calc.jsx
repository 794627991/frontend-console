// 程序员计算器（React 渲染层）：位格、四进制框、运算条、表达式框、点按键盘、时间戳/历史双 sheet、文件哈希面板。
// 状态与行为在 bitcalc-ctl.js（createBitCalc）与 bitcalc-pure.js；这里只负责把状态画出来、把事件交给控制器。
// 对外入口是 buildBitCalcTab（单例 tab 骨架 + connections 表照旧，编辑器 tab 框架与拖放分发认这层）；
// 另导出 BitCalcApp 与 groupsPerRow 供测试/复用。内容区挂在 wrap 里的一个根上，关 tab 时经
// addTabDisposed 卸载这个根（ResizeObserver 等随组件卸载清掉）。
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { ICO16 } from '../core/icons.js';
import { connections, showBanner, tabs, termArea } from '../core/util.js';
import { _initTabDrag, addTabDisposed, switchTab, tabClose, tabSignal } from '../core/tabs.js';
import { refreshSidebar } from '../term/sidebar.js';
import { EXPR_PH, KEYPADS, KP_SPAN, createBitCalc, fmtValue, tsConvert, tsReverse } from './bitcalc-ctl.js';
import { createHashPanel, dragHandlers } from './bit-calc-hash.js';

// 关 tab 时卸载 React 根：组件卸载会断开位格的 ResizeObserver、摘掉挂在 DOM 上的监听
addTabDisposed((conn) => {
  if (conn && conn._bcRoot) {
    try { conn._bcRoot.unmount(); } catch (_) {}
    conn._bcRoot = null;
  }
});

const BIT_RADIX = [16, 10, 8, 2];
const BIT_LABEL = { 16: 'HEX', 10: 'DEC', 8: 'OCT', 2: 'BIN' };
const BIT_MIN = 26;           // 与 base.css .bc-bit 的 min-width 一致
// 与 base.css .bc-bits / .bc-bit-group / .bc-bit-row 的 padding、gap 一致；实测时改从 computed style 读
const BIT_GEO = { padX: 0, grpW: 8 * BIT_MIN + 7 * 2 + 8, rowGap: 10 };

/** 一组位格最窄宽度下能放几组（4 / 2 / 1）：按容器可用宽度与几何算，不靠渲染后反推。 */
export function groupsPerRow(avail, geo) {
  if (!avail) return 4;
  const pick = (k) => (geo && Number.isFinite(geo[k]) ? geo[k] : BIT_GEO[k]);
  const usable = avail - pick('padX');
  for (const n of [4, 2, 1]) {
    if (usable >= n * pick('grpW') + (n - 1) * pick('rowGap')) return n;
  }
  return 1;
}

/** 读一次容器与位格组的 computed style：CSS 改了尺寸/间隙，换行阈值跟着走。 */
function measureGeo(grid) {
  if (typeof getComputedStyle !== 'function') return null;
  const cs = getComputedStyle(grid);
  const padX = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
  const grp = grid.querySelector('.bc-bit-group');
  const row = grid.querySelector('.bc-bit-row');
  const gcs = grp ? getComputedStyle(grp) : null;
  const gpad = gcs ? (parseFloat(gcs.paddingLeft) || 0) * 2 : 8;
  const ggap = gcs ? (parseFloat(gcs.columnGap) || 0) : 2;
  const rowGap = row ? (parseFloat(getComputedStyle(row).columnGap) || 0) : 10;
  return { padX, grpW: 8 * BIT_MIN + 7 * ggap + gpad, rowGap };
}

/** 位格区：MSB 在左，按字节 8 组分色；64 位按容器宽度分 4/2/1 组每行。 */
function Bits({ value, bits, gpr, onToggle, gridRef }) {
  const totalGroups = Math.ceil(bits / 8);
  const rows = [];
  for (let rowStart = totalGroups - 1; rowStart >= 0; rowStart -= gpr) {
    const groups = [];
    for (let g = rowStart; g > rowStart - gpr && g >= 0; g--) {
      const cells = [];
      for (let b = 7; b >= 0; b--) {
        const idx = g * 8 + b;
        if (idx >= bits) { cells.push(<div className="bc-bit bc-bit-pad" key={idx} />); continue; }
        const on = (value >> BigInt(idx)) & 1n;
        cells.push(
          <div className={'bc-bit' + (on ? ' on' : '')} data-bc-bit={idx} title={'bit ' + idx} key={idx}
               onClick={() => onToggle(idx)}>
            <span className="bc-bit-n">{idx}</span><span className="bc-bit-v">{on}</span>
          </div>,
        );
      }
      groups.push(<div className="bc-bit-group" key={g}>{cells}</div>);
    }
    rows.push(<div className="bc-bit-row" key={rowStart}>{groups}</div>);
  }
  return <div className="bc-bits" data-bc-bits-grid ref={gridRef}>{rows}</div>;
}

/** 四进制框：输入时解析并联动，失焦全量格式化；正在敲的框跳过覆盖（光标位置保不住）。 */
function RadixInputs({ ctl, state }) {
  const refs = useRef({});
  const show = (radix) => fmtValue(state.value, state.bits, radix);
  // 每次提交后把没在编辑的框同步成当前值（正在敲的框跳过：光标位置保不住）
  useLayoutEffect(() => {
    for (const radix of BIT_RADIX) {
      const el = refs.current[radix];
      if (el && document.activeElement !== el) el.value = show(radix);
    }
  });
  return (
    <div className="bc-values">
      {BIT_RADIX.map((radix) => (
        <label className="bc-vrow" key={radix}>{BIT_LABEL[radix]}
          <input autoComplete="off" data-bc-v={radix} spellCheck={false} name="hg_bc_v" ref={(el) => { refs.current[radix] = el; }}
                 defaultValue={show(radix)}
                 onInput={(e) => ctl.onRadixInput(radix, e.target.value)}
                 onBlur={() => ctl.onRadixBlur()} />
        </label>
      ))}
    </div>
  );
}

/** 点按键盘：按键交给控制器（与物理键盘同一套规则）；键帽与跨格照 KEYPADS / KP_SPAN。 */
function Keypad({ mode, onTap }) {
  const cells = [];
  KEYPADS[mode].forEach((row, r) => row.forEach((k, c) => {
    if (!k) return;
    const disp = (k.length > 1 && k.endsWith('(')) ? k.slice(0, -1) : k;
    const [cs, rs] = KP_SPAN[mode][k] || [1, 1];
    const style = { gridColumn: c + 1 + ' / span ' + cs, gridRow: r + 1 + ' / span ' + rs };
    cells.push(
      <div className="bc-key" data-bc-key={k} title={'插入 ' + k} style={style} key={r + ':' + c}
           onClick={() => onTap(k)}>{disp}</div>,
    );
  }));
  return <div className="bc-keypad" data-bc-keypad>{cells}</div>;
}

/** 时间戳/历史双 sheet：同时只显示一个（两块都拉满会把文件哈希挤走）。 */
function SideBox({ ctl, state }) {
  const [tsIn, setTsIn] = useState('');
  const [dt, setDt] = useState('');
  const ts = tsConvert(tsIn, Date.now());
  const rev = tsReverse(dt);
  const rows = (list) => list.map(([lbl, val]) => (
    <div style={{ display: 'flex', gap: '8px', alignItems: 'baseline' }} key={lbl}>
      <span style={{ color: 'var(--muted)', width: '44px', flexShrink: 0, fontSize: '11px' }}>{lbl}</span>
      <span data-bc-ts-v={val} style={{ wordBreak: 'break-all', cursor: 'pointer', fontSize: '12px' }} title="点击复制"
            onClick={() => copyText(val)}>{val}</span>
    </div>
  ));
  const copyText = (val) => {
    try { navigator.clipboard.writeText(val); showBanner('已复制 ' + val.slice(0, 20)); } catch (_) {}
  };
  return (
    <div className="bc-box">
      <div className="bc-sheets">
        <div className={'bc-sheet-tab' + (state.sheet === 'ts' ? ' active' : '')} data-bcsheet="ts"
             onClick={() => ctl.setSheet('ts')}><span dangerouslySetInnerHTML={{ __html: ICO16.clock }} /> 时间戳</div>
        <div className={'bc-sheet-tab' + (state.sheet === 'hist' ? ' active' : '')} data-bcsheet="hist"
             onClick={() => ctl.setSheet('hist')}><span dangerouslySetInnerHTML={{ __html: ICO16.restore }} /> 历史</div>
        <span style={{ flex: 1 }} />
        <button className="lv-btn" data-bc-hist-clear title="清空全部历史" style={{ display: state.sheet === 'hist' ? '' : 'none' }}
                onClick={() => ctl.clearHist()}>清空</button>
      </div>
      <div className={'bc-sheet-pane' + (state.sheet === 'ts' ? ' active' : '')} data-bcsheet-pane="ts">
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
          <input autoComplete="off" className="bc-expr" data-bc-ts-in placeholder="Unix 秒 / 毫秒 / 0x 时间戳" spellCheck={false}
                 style={{ flex: 1, minWidth: '150px' }} name="hg_bc_ts_in" value={tsIn}
                 onChange={(e) => setTsIn(e.target.value)}
                 onKeyDown={(e) => { if (e.key === 'Enter') e.preventDefault(); }} />
          <button className="lv-btn" data-bc-ts-now title="取当前时间戳（秒）"
                  onClick={() => setTsIn(String(Math.floor(Date.now() / 1000)))}>现在</button>
        </div>
        <div className="bc-ts-out" data-bc-ts-out>
          {ts.err ? <span style={{ color: 'var(--neon-red)', fontSize: '11px' }}>{ts.err}</span> : rows(ts.rows)}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '8px', flexWrap: 'wrap' }}>
          <span style={{ color: 'var(--muted)', fontSize: '11px' }}>反向</span>
          <input type="datetime-local" className="bc-dt" data-bc-ts-dt step="1" name="hg_bc_ts_dt" value={dt}
                 onChange={(e) => setDt(e.target.value)} />
        </div>
        <div className="bc-ts-out" data-bc-ts-rev>{rows(rev)}</div>
      </div>
      <div className={'bc-sheet-pane' + (state.sheet === 'hist' ? ' active' : '')} data-bcsheet-pane="hist">
        <div className="bc-hlist" data-bc-hist-list>
          {state.hist.length
            ? state.hist.map((h, i) => (
              <div className="bc-hitem" data-bc-hi={i} title="点击回填到表达式框" key={i} onClick={() => ctl.onHistPick(h)}>
                <span className="bc-hitem-e">{h.expr}</span>
                <span className="bc-hitem-r">{h.res}</span>
              </div>
            ))
            : <div style={{ color: 'var(--muted)', fontSize: '11px', padding: '4px 0' }}>尚无历史记录</div>}
        </div>
      </div>
    </div>
  );
}

/** 文件哈希面板：拖入 / 打开文件 → 全套哈希（点值复制）。状态在 createHashPanel。 */
function HashPanel({ ctl }) {
  const st = useSyncExternalStore(ctl.subscribe, ctl.get, ctl.get);
  const dh = dragHandlers(ctl);
  return (
    <div className="bc-hash" data-bc-hash {...dh}
         style={{ border: '1px dashed ' + (st.drag ? 'var(--accent)' : 'var(--border)'), borderRadius: '8px', padding: '10px 12px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
        <span style={{ fontWeight: 600, fontSize: '12px' }}><span dangerouslySetInnerHTML={{ __html: ICO16.lock }} /> 文件哈希</span>
        <button className="lv-btn" data-bc-hash-pick title="选择文件计算哈希" onClick={() => ctl.pickFile()}>
          <span dangerouslySetInnerHTML={{ __html: ICO16.folderOpen }} /> 打开文件</button>
        <span data-bc-hash-file style={{ color: 'var(--muted)', fontSize: '12px', fontFamily: 'var(--font-mono)',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1 }}>{st.file}</span>
      </div>
      <div data-bc-hash-result style={{ display: st.rows ? '' : 'none', marginTop: '8px', fontFamily: 'var(--font-mono)',
        fontSize: '12px', lineHeight: '1.9' }}>
        <div data-bc-hash-rows>
          {(st.rows || []).map((r) => (
            <div style={{ display: 'flex', gap: '8px', alignItems: 'baseline' }} key={r.name}>
              <span style={{ color: 'var(--muted)', width: '56px', flexShrink: 0 }}>{r.name}</span>
              <span data-bc-hash-v={r.value} style={{ wordBreak: 'break-all', cursor: 'pointer' }} title="点击复制"
                    onClick={() => ctl.copyValue(r.value)}>{r.value}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/** 计算器主体。 */
export function BitCalcApp({ ctl, hashCtl }) {
  const state = useSyncExternalStore(ctl.subscribe, ctl.get, ctl.get);
  const exprRef = useRef(null);
  const gridRef = useRef(null);
  const op2Ref = useRef(null);
  const shiftRef = useRef(null);
  const [gpr, setGpr] = useState(4);

  useEffect(() => {
    ctl.attachExpr(exprRef.current);
    ctl.syncExprFromValue(true);
    ctl.loadHist();
  }, [ctl]);

  // 位格每行组数按容器可用宽度自适应（窗口缩放 / 侧栏开合 / 分屏）：只在组数变了才重排
  useLayoutEffect(() => {
    const grid = gridRef.current;
    if (!grid || typeof ResizeObserver === 'undefined') return undefined;
    const measure = () => {
      const avail = grid.clientWidth;
      const next = groupsPerRow(avail, measureGeo(grid));
      setGpr((old) => (old === next ? old : next));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(grid);
    return () => ro.disconnect();
  }, []);

  const bits = state.bits;
  const info = `${bits} 位 · 0x${fmtValue(state.value, bits, 16)} · ${state.value}(dec)`;
  const exprPlaceholder = EXPR_PH[state.kpMode];

  return (
    <div className="editor">
      <div className="log-viewer-toolbar">
        <select name="bc_bits" className="lv-btn" data-bc-bits title="寄存器位宽" value={bits}
                onChange={(e) => ctl.setBits(e.target.value)}>
          <option value="8">8 位</option>
          <option value="16">16 位</option>
          <option value="32">32 位</option>
          <option value="64">64 位</option>
        </select>
        <button className="lv-btn" data-bc-act="swap" title="字节序交换（大小端互换，仿 Marvell Swap）" onClick={() => ctl.swap()}>⇄ Swap</button>
        <button className="lv-btn" data-bc-act="clear" title="清零（仿 Marvell Clear）" onClick={() => ctl.clear()}>Clear</button>
        <span className="lv-info" data-bc-info>{info}</span>
      </div>
      <div className="bc-body">
        <Bits value={state.value} bits={bits} gpr={gpr} onToggle={(i) => ctl.toggleBit(i)} gridRef={gridRef} />
        <RadixInputs ctl={ctl} state={state} />
        <div className="bc-opbar">
          <input autoComplete="off" className="bc-op2" data-bc-op2 ref={op2Ref}
                 placeholder="操作数（按当前模式的主进制：HEX 模式 88 = 0x88）" spellCheck={false} name="hg_bc_op2" />
          {[['and', 'AND'], ['or', 'OR'], ['xor', 'XOR'], ['not', 'NOT'], ['shl', '<<'], ['shr', '>>']].map(([op, lab]) => (
            <button className="lv-btn" data-bc-op={op} key={op}
                    title={op === 'shl' ? '左移（右侧「位数」框的位数）' : op === 'shr' ? '右移（右侧「位数」框的位数）' : undefined}
                    onClick={() => ctl.runOp(op, op2Ref.current && op2Ref.current.value, shiftRef.current && shiftRef.current.value)}>{lab}</button>
          ))}
          <span className="bc-shift-n"><input autoComplete="off" data-bc-shiftn ref={shiftRef} defaultValue="1"
            style={{ width: '34px' }} name="hg_bc_shiftn" /> 位</span>
        </div>
        <div className="bc-calc">
          <input autoComplete="off" className="bc-expr" data-bc-expr ref={exprRef} spellCheck={false} name="hg_bc_expr"
                 placeholder={exprPlaceholder} onKeyDown={(e) => ctl.onKeydown(e)} onInput={(e) => ctl.onInput(e)}
                 onBlur={() => ctl.onBlur()} />
          <button className="lv-btn" data-bc-act="eval" onClick={() => ctl.doEval()}>=</button>
          <span className={'bc-expr-res' + (state.resErr ? ' err' : '')} data-bc-expr-res>{state.res}</span>
        </div>
        <div className="bc-extra">
          <div className="bc-keypad-wrap">
            <div className="bc-kp-modes">
              <button className={'bc-kp-mode' + (state.kpMode === 'hex' ? ' active' : '')} data-bc-kmode="hex"
                      onClick={() => ctl.setMode('hex')}>HEX 程序员</button>
              <button className={'bc-kp-mode' + (state.kpMode === 'dec' ? ' active' : '')} data-bc-kmode="dec"
                      onClick={() => ctl.setMode('dec')}>DEC 科学</button>
            </div>
            <Keypad mode={state.kpMode} onTap={(k) => ctl.tap(k)} />
          </div>
          <div className="bc-side">
            <SideBox ctl={ctl} state={state} />
          </div>
        </div>
        <HashPanel ctl={hashCtl} />
      </div>
    </div>
  );
}

/** 打开（或切到）程序员计算器标签页。返回 conn。 */
function buildBitCalcTab() {
  // 单例：已开就激活（计算器一个就够，不堆 tab）
  for (const pid in connections) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === 'bitcalc') { switchTab(pid); return c; }
  }
  const portId = 'bitcalc:' + Date.now();
  const tab = document.createElement('div');
  tab.className = 'tab';
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico">${ICO16.calc}</span><span class="label">程序员计算器</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => { if (e.target.classList.contains('close')) { e.stopPropagation(); tabClose(portId); return; } switchTab(portId); };

  const wrap = document.createElement('div');
  wrap.className = 'term-area';
  wrap.dataset.portId = portId;
  wrap.style.display = 'none';
  const es = termArea.querySelector('.empty-state');
  if (es) es.remove();
  tabs.insertBefore(tab, tabs.querySelector('.tab-bar-actions'));
  _initTabDrag(tab);
  termArea.appendChild(wrap);

  const conn = {
    portId,
    meta: { kind: 'bitcalc', label: '程序员计算器' },
    tab, wrap,
  };
  connections[portId] = conn;

  const sig = tabSignal(conn);
  const ctl = createBitCalc({ signal: sig });
  const hashCtl = createHashPanel(sig);
  conn.hashFile = hashCtl.hashFile;       // editor.js 的拖放分发头用
  const root = createRoot(wrap);
  conn._bcRoot = root;
  root.render(<BitCalcApp ctl={ctl} hashCtl={hashCtl} />);

  switchTab(portId);
  refreshSidebar();
  return conn;
}

export { buildBitCalcTab };
