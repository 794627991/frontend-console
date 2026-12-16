// 转译产物：源是同目录的 bit-calc.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ICO16 } from "../core/icons.js";
import { connections, showBanner, tabs, termArea } from "../core/util.js";
import { _initTabDrag, addTabDisposed, switchTab, tabClose, tabSignal } from "../core/tabs.js";
import { refreshSidebar } from "../term/sidebar.js";
import { EXPR_PH, KEYPADS, KP_SPAN, createBitCalc, fmtValue, tsConvert, tsReverse } from "./bitcalc-ctl.js";
import { createHashPanel, dragHandlers } from "./bit-calc-hash.js";
addTabDisposed((conn) => {
  if (conn && conn._bcRoot) {
    try {
      conn._bcRoot.unmount();
    } catch (_) {
    }
    conn._bcRoot = null;
  }
});
const BIT_RADIX = [16, 10, 8, 2];
const BIT_LABEL = { 16: "HEX", 10: "DEC", 8: "OCT", 2: "BIN" };
const BIT_MIN = 26;
const BIT_GEO = { padX: 0, grpW: 8 * BIT_MIN + 7 * 2 + 8, rowGap: 10 };
function groupsPerRow(avail, geo) {
  if (!avail) return 4;
  const pick = (k) => geo && Number.isFinite(geo[k]) ? geo[k] : BIT_GEO[k];
  const usable = avail - pick("padX");
  for (const n of [4, 2, 1]) {
    if (usable >= n * pick("grpW") + (n - 1) * pick("rowGap")) return n;
  }
  return 1;
}
function measureGeo(grid) {
  if (typeof getComputedStyle !== "function") return null;
  const cs = getComputedStyle(grid);
  const padX = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
  const grp = grid.querySelector(".bc-bit-group");
  const row = grid.querySelector(".bc-bit-row");
  const gcs = grp ? getComputedStyle(grp) : null;
  const gpad = gcs ? (parseFloat(gcs.paddingLeft) || 0) * 2 : 8;
  const ggap = gcs ? parseFloat(gcs.columnGap) || 0 : 2;
  const rowGap = row ? parseFloat(getComputedStyle(row).columnGap) || 0 : 10;
  return { padX, grpW: 8 * BIT_MIN + 7 * ggap + gpad, rowGap };
}
function Bits({ value, bits, gpr, onToggle, gridRef }) {
  const totalGroups = Math.ceil(bits / 8);
  const rows = [];
  for (let rowStart = totalGroups - 1; rowStart >= 0; rowStart -= gpr) {
    const groups = [];
    for (let g = rowStart; g > rowStart - gpr && g >= 0; g--) {
      const cells = [];
      for (let b = 7; b >= 0; b--) {
        const idx = g * 8 + b;
        if (idx >= bits) {
          cells.push(/* @__PURE__ */ jsx("div", { className: "bc-bit bc-bit-pad" }, idx));
          continue;
        }
        const on = value >> BigInt(idx) & 1n;
        cells.push(
          /* @__PURE__ */ jsxs(
            "div",
            {
              className: "bc-bit" + (on ? " on" : ""),
              "data-bc-bit": idx,
              title: "bit " + idx,
              onClick: () => onToggle(idx),
              children: [
                /* @__PURE__ */ jsx("span", { className: "bc-bit-n", children: idx }),
                /* @__PURE__ */ jsx("span", { className: "bc-bit-v", children: on })
              ]
            },
            idx
          )
        );
      }
      groups.push(/* @__PURE__ */ jsx("div", { className: "bc-bit-group", children: cells }, g));
    }
    rows.push(/* @__PURE__ */ jsx("div", { className: "bc-bit-row", children: groups }, rowStart));
  }
  return /* @__PURE__ */ jsx("div", { className: "bc-bits", "data-bc-bits-grid": true, ref: gridRef, children: rows });
}
function RadixInputs({ ctl, state }) {
  const refs = useRef({});
  const show = (radix) => fmtValue(state.value, state.bits, radix);
  useLayoutEffect(() => {
    for (const radix of BIT_RADIX) {
      const el = refs.current[radix];
      if (el && document.activeElement !== el) el.value = show(radix);
    }
  });
  return /* @__PURE__ */ jsx("div", { className: "bc-values", children: BIT_RADIX.map((radix) => /* @__PURE__ */ jsxs("label", { className: "bc-vrow", children: [
    BIT_LABEL[radix],
    /* @__PURE__ */ jsx(
      "input",
      {
        autoComplete: "off",
        "data-bc-v": radix,
        spellCheck: false,
        name: "hg_bc_v",
        ref: (el) => {
          refs.current[radix] = el;
        },
        defaultValue: show(radix),
        onInput: (e) => ctl.onRadixInput(radix, e.target.value),
        onBlur: () => ctl.onRadixBlur()
      }
    )
  ] }, radix)) });
}
function Keypad({ mode, onTap }) {
  const cells = [];
  KEYPADS[mode].forEach((row, r) => row.forEach((k, c) => {
    if (!k) return;
    const disp = k.length > 1 && k.endsWith("(") ? k.slice(0, -1) : k;
    const [cs, rs] = KP_SPAN[mode][k] || [1, 1];
    const style = { gridColumn: c + 1 + " / span " + cs, gridRow: r + 1 + " / span " + rs };
    cells.push(
      /* @__PURE__ */ jsx(
        "div",
        {
          className: "bc-key",
          "data-bc-key": k,
          title: "插入 " + k,
          style,
          onClick: () => onTap(k),
          children: disp
        },
        r + ":" + c
      )
    );
  }));
  return /* @__PURE__ */ jsx("div", { className: "bc-keypad", "data-bc-keypad": true, children: cells });
}
function SideBox({ ctl, state }) {
  const [tsIn, setTsIn] = useState("");
  const [dt, setDt] = useState("");
  const ts = tsConvert(tsIn, Date.now());
  const rev = tsReverse(dt);
  const rows = (list) => list.map(([lbl, val]) => /* @__PURE__ */ jsxs("div", { style: { display: "flex", gap: "8px", alignItems: "baseline" }, children: [
    /* @__PURE__ */ jsx("span", { style: { color: "var(--muted)", width: "44px", flexShrink: 0, fontSize: "11px" }, children: lbl }),
    /* @__PURE__ */ jsx(
      "span",
      {
        "data-bc-ts-v": val,
        style: { wordBreak: "break-all", cursor: "pointer", fontSize: "12px" },
        title: "点击复制",
        onClick: () => copyText(val),
        children: val
      }
    )
  ] }, lbl));
  const copyText = (val) => {
    try {
      navigator.clipboard.writeText(val);
      showBanner("已复制 " + val.slice(0, 20));
    } catch (_) {
    }
  };
  return /* @__PURE__ */ jsxs("div", { className: "bc-box", children: [
    /* @__PURE__ */ jsxs("div", { className: "bc-sheets", children: [
      /* @__PURE__ */ jsxs(
        "div",
        {
          className: "bc-sheet-tab" + (state.sheet === "ts" ? " active" : ""),
          "data-bcsheet": "ts",
          onClick: () => ctl.setSheet("ts"),
          children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.clock } }),
            " 时间戳"
          ]
        }
      ),
      /* @__PURE__ */ jsxs(
        "div",
        {
          className: "bc-sheet-tab" + (state.sheet === "hist" ? " active" : ""),
          "data-bcsheet": "hist",
          onClick: () => ctl.setSheet("hist"),
          children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.restore } }),
            " 历史"
          ]
        }
      ),
      /* @__PURE__ */ jsx("span", { style: { flex: 1 } }),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "lv-btn",
          "data-bc-hist-clear": true,
          title: "清空全部历史",
          style: { display: state.sheet === "hist" ? "" : "none" },
          onClick: () => ctl.clearHist(),
          children: "清空"
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "bc-sheet-pane" + (state.sheet === "ts" ? " active" : ""), "data-bcsheet-pane": "ts", children: [
      /* @__PURE__ */ jsxs("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }, children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            autoComplete: "off",
            className: "bc-expr",
            "data-bc-ts-in": true,
            placeholder: "Unix 秒 / 毫秒 / 0x 时间戳",
            spellCheck: false,
            style: { flex: 1, minWidth: "150px" },
            name: "hg_bc_ts_in",
            value: tsIn,
            onChange: (e) => setTsIn(e.target.value),
            onKeyDown: (e) => {
              if (e.key === "Enter") e.preventDefault();
            }
          }
        ),
        /* @__PURE__ */ jsx(
          "button",
          {
            className: "lv-btn",
            "data-bc-ts-now": true,
            title: "取当前时间戳（秒）",
            onClick: () => setTsIn(String(Math.floor(Date.now() / 1e3))),
            children: "现在"
          }
        )
      ] }),
      /* @__PURE__ */ jsx("div", { className: "bc-ts-out", "data-bc-ts-out": true, children: ts.err ? /* @__PURE__ */ jsx("span", { style: { color: "var(--neon-red)", fontSize: "11px" }, children: ts.err }) : rows(ts.rows) }),
      /* @__PURE__ */ jsxs("div", { style: { display: "flex", alignItems: "center", gap: "8px", marginTop: "8px", flexWrap: "wrap" }, children: [
        /* @__PURE__ */ jsx("span", { style: { color: "var(--muted)", fontSize: "11px" }, children: "反向" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "datetime-local",
            className: "bc-dt",
            "data-bc-ts-dt": true,
            step: "1",
            name: "hg_bc_ts_dt",
            value: dt,
            onChange: (e) => setDt(e.target.value)
          }
        )
      ] }),
      /* @__PURE__ */ jsx("div", { className: "bc-ts-out", "data-bc-ts-rev": true, children: rows(rev) })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "bc-sheet-pane" + (state.sheet === "hist" ? " active" : ""), "data-bcsheet-pane": "hist", children: /* @__PURE__ */ jsx("div", { className: "bc-hlist", "data-bc-hist-list": true, children: state.hist.length ? state.hist.map((h, i) => /* @__PURE__ */ jsxs("div", { className: "bc-hitem", "data-bc-hi": i, title: "点击回填到表达式框", onClick: () => ctl.onHistPick(h), children: [
      /* @__PURE__ */ jsx("span", { className: "bc-hitem-e", children: h.expr }),
      /* @__PURE__ */ jsx("span", { className: "bc-hitem-r", children: h.res })
    ] }, i)) : /* @__PURE__ */ jsx("div", { style: { color: "var(--muted)", fontSize: "11px", padding: "4px 0" }, children: "尚无历史记录" }) }) })
  ] });
}
function HashPanel({ ctl }) {
  const st = useSyncExternalStore(ctl.subscribe, ctl.get, ctl.get);
  const dh = dragHandlers(ctl);
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: "bc-hash",
      "data-bc-hash": true,
      ...dh,
      style: { border: "1px dashed " + (st.drag ? "var(--accent)" : "var(--border)"), borderRadius: "8px", padding: "10px 12px" },
      children: [
        /* @__PURE__ */ jsxs("div", { style: { display: "flex", alignItems: "center", gap: "8px" }, children: [
          /* @__PURE__ */ jsxs("span", { style: { fontWeight: 600, fontSize: "12px" }, children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.lock } }),
            " 文件哈希"
          ] }),
          /* @__PURE__ */ jsxs("button", { className: "lv-btn", "data-bc-hash-pick": true, title: "选择文件计算哈希", onClick: () => ctl.pickFile(), children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folderOpen } }),
            " 打开文件"
          ] }),
          /* @__PURE__ */ jsx("span", { "data-bc-hash-file": true, style: {
            color: "var(--muted)",
            fontSize: "12px",
            fontFamily: "var(--font-mono)",
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
            flex: 1
          }, children: st.file })
        ] }),
        /* @__PURE__ */ jsx("div", { "data-bc-hash-result": true, style: {
          display: st.rows ? "" : "none",
          marginTop: "8px",
          fontFamily: "var(--font-mono)",
          fontSize: "12px",
          lineHeight: "1.9"
        }, children: /* @__PURE__ */ jsx("div", { "data-bc-hash-rows": true, children: (st.rows || []).map((r) => /* @__PURE__ */ jsxs("div", { style: { display: "flex", gap: "8px", alignItems: "baseline" }, children: [
          /* @__PURE__ */ jsx("span", { style: { color: "var(--muted)", width: "56px", flexShrink: 0 }, children: r.name }),
          /* @__PURE__ */ jsx(
            "span",
            {
              "data-bc-hash-v": r.value,
              style: { wordBreak: "break-all", cursor: "pointer" },
              title: "点击复制",
              onClick: () => ctl.copyValue(r.value),
              children: r.value
            }
          )
        ] }, r.name)) }) })
      ]
    }
  );
}
function BitCalcApp({ ctl, hashCtl }) {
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
  useLayoutEffect(() => {
    const grid = gridRef.current;
    if (!grid || typeof ResizeObserver === "undefined") return void 0;
    const measure = () => {
      const avail = grid.clientWidth;
      const next = groupsPerRow(avail, measureGeo(grid));
      setGpr((old) => old === next ? old : next);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(grid);
    return () => ro.disconnect();
  }, []);
  const bits = state.bits;
  const info = `${bits} 位 · 0x${fmtValue(state.value, bits, 16)} · ${state.value}(dec)`;
  const exprPlaceholder = EXPR_PH[state.kpMode];
  return /* @__PURE__ */ jsxs("div", { className: "editor", children: [
    /* @__PURE__ */ jsxs("div", { className: "log-viewer-toolbar", children: [
      /* @__PURE__ */ jsxs(
        "select",
        {
          name: "bc_bits",
          className: "lv-btn",
          "data-bc-bits": true,
          title: "寄存器位宽",
          value: bits,
          onChange: (e) => ctl.setBits(e.target.value),
          children: [
            /* @__PURE__ */ jsx("option", { value: "8", children: "8 位" }),
            /* @__PURE__ */ jsx("option", { value: "16", children: "16 位" }),
            /* @__PURE__ */ jsx("option", { value: "32", children: "32 位" }),
            /* @__PURE__ */ jsx("option", { value: "64", children: "64 位" })
          ]
        }
      ),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-bc-act": "swap", title: "字节序交换（大小端互换，仿 Marvell Swap）", onClick: () => ctl.swap(), children: "⇄ Swap" }),
      /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-bc-act": "clear", title: "清零（仿 Marvell Clear）", onClick: () => ctl.clear(), children: "Clear" }),
      /* @__PURE__ */ jsx("span", { className: "lv-info", "data-bc-info": true, children: info })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "bc-body", children: [
      /* @__PURE__ */ jsx(Bits, { value: state.value, bits, gpr, onToggle: (i) => ctl.toggleBit(i), gridRef }),
      /* @__PURE__ */ jsx(RadixInputs, { ctl, state }),
      /* @__PURE__ */ jsxs("div", { className: "bc-opbar", children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            autoComplete: "off",
            className: "bc-op2",
            "data-bc-op2": true,
            ref: op2Ref,
            placeholder: "操作数（按当前模式的主进制：HEX 模式 88 = 0x88）",
            spellCheck: false,
            name: "hg_bc_op2"
          }
        ),
        [["and", "AND"], ["or", "OR"], ["xor", "XOR"], ["not", "NOT"], ["shl", "<<"], ["shr", ">>"]].map(([op, lab]) => /* @__PURE__ */ jsx(
          "button",
          {
            className: "lv-btn",
            "data-bc-op": op,
            title: op === "shl" ? "左移（右侧「位数」框的位数）" : op === "shr" ? "右移（右侧「位数」框的位数）" : void 0,
            onClick: () => ctl.runOp(op, op2Ref.current && op2Ref.current.value, shiftRef.current && shiftRef.current.value),
            children: lab
          },
          op
        )),
        /* @__PURE__ */ jsxs("span", { className: "bc-shift-n", children: [
          /* @__PURE__ */ jsx(
            "input",
            {
              autoComplete: "off",
              "data-bc-shiftn": true,
              ref: shiftRef,
              defaultValue: "1",
              style: { width: "34px" },
              name: "hg_bc_shiftn"
            }
          ),
          " 位"
        ] })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "bc-calc", children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            autoComplete: "off",
            className: "bc-expr",
            "data-bc-expr": true,
            ref: exprRef,
            spellCheck: false,
            name: "hg_bc_expr",
            placeholder: exprPlaceholder,
            onKeyDown: (e) => ctl.onKeydown(e),
            onInput: (e) => ctl.onInput(e),
            onBlur: () => ctl.onBlur()
          }
        ),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-bc-act": "eval", onClick: () => ctl.doEval(), children: "=" }),
        /* @__PURE__ */ jsx("span", { className: "bc-expr-res" + (state.resErr ? " err" : ""), "data-bc-expr-res": true, children: state.res })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "bc-extra", children: [
        /* @__PURE__ */ jsxs("div", { className: "bc-keypad-wrap", children: [
          /* @__PURE__ */ jsxs("div", { className: "bc-kp-modes", children: [
            /* @__PURE__ */ jsx(
              "button",
              {
                className: "bc-kp-mode" + (state.kpMode === "hex" ? " active" : ""),
                "data-bc-kmode": "hex",
                onClick: () => ctl.setMode("hex"),
                children: "HEX 程序员"
              }
            ),
            /* @__PURE__ */ jsx(
              "button",
              {
                className: "bc-kp-mode" + (state.kpMode === "dec" ? " active" : ""),
                "data-bc-kmode": "dec",
                onClick: () => ctl.setMode("dec"),
                children: "DEC 科学"
              }
            )
          ] }),
          /* @__PURE__ */ jsx(Keypad, { mode: state.kpMode, onTap: (k) => ctl.tap(k) })
        ] }),
        /* @__PURE__ */ jsx("div", { className: "bc-side", children: /* @__PURE__ */ jsx(SideBox, { ctl, state }) })
      ] }),
      /* @__PURE__ */ jsx(HashPanel, { ctl: hashCtl })
    ] })
  ] });
}
function buildBitCalcTab() {
  for (const pid in connections) {
    const c = connections[pid];
    if (c && c.meta && c.meta.kind === "bitcalc") {
      switchTab(pid);
      return c;
    }
  }
  const portId = "bitcalc:" + Date.now();
  const tab = document.createElement("div");
  tab.className = "tab";
  tab.dataset.portId = portId;
  tab.innerHTML = `<span class="led"></span><span class="tab-ico">${ICO16.calc}</span><span class="label">程序员计算器</span><span class="baud"></span><span class="close" title="关闭">✕</span>`;
  tab.onclick = (e) => {
    if (e.target.classList.contains("close")) {
      e.stopPropagation();
      tabClose(portId);
      return;
    }
    switchTab(portId);
  };
  const wrap = document.createElement("div");
  wrap.className = "term-area";
  wrap.dataset.portId = portId;
  wrap.style.display = "none";
  const es = termArea.querySelector(".empty-state");
  if (es) es.remove();
  tabs.insertBefore(tab, tabs.querySelector(".tab-bar-actions"));
  _initTabDrag(tab);
  termArea.appendChild(wrap);
  const conn = {
    portId,
    meta: { kind: "bitcalc", label: "程序员计算器" },
    tab,
    wrap
  };
  connections[portId] = conn;
  const sig = tabSignal(conn);
  const ctl = createBitCalc({ signal: sig });
  const hashCtl = createHashPanel(sig);
  conn.hashFile = hashCtl.hashFile;
  const root = createRoot(wrap);
  conn._bcRoot = root;
  root.render(/* @__PURE__ */ jsx(BitCalcApp, { ctl, hashCtl }));
  switchTab(portId);
  refreshSidebar();
  return conn;
}
export {
  BitCalcApp,
  buildBitCalcTab,
  groupsPerRow
};
