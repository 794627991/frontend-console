// 转译产物：源是同目录的 file-tree.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { $, connections, esc, showBanner } from "../core/util.js";
import { smartOpen } from "../core/file-open.js";
import { guard } from "../core/guard.js";
import { createStore } from "../core/store.js";
import { rafSlot } from "../core/raf.js";
import { dirIconHtml, fileIconHtml } from "./file-icons.js";
async function addTreeRoot(path) {
  if (!path) return;
  try {
    const r = await fetch("/api/tree/add_root", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path })
    });
    const j = await r.json();
    if (j.ok) {
      refreshTree();
      return true;
    }
    showBanner("添加文件夹失败：" + (j.err || "未知错误"), 4e3, true);
  } catch (e) {
    showBanner("添加文件夹失败: " + e, 4e3, true);
  }
  return false;
}
async function pickTreeDir() {
  try {
    if (window.pywebview && pywebview.api && pywebview.api.pick_dir) {
      let dir = await pywebview.api.pick_dir();
      if (Array.isArray(dir)) dir = dir[0] || "";
      if (dir) return addTreeRoot(dir);
      return;
    }
  } catch (e) {
  }
  _treeInlineDirInput();
}
function _treeInlineDirInput() {
  const host = $("treeRoots");
  if (host.dataset.editing) return;
  host.dataset.editing = "1";
  const input = document.createElement("input");
  input.type = "text";
  input.placeholder = "输入文件夹绝对路径，回车确认";
  input.style.cssText = "width:100%;font-family:var(--font-mono);font-size:10px;background:var(--bg-input,#111);border:1px solid var(--accent);border-radius:5px;padding:4px 6px;color:var(--fg);outline:none;margin:4px 0";
  host.insertBefore(input, host.firstChild);
  input.focus();
  let done = false;
  const finish = (apply) => {
    if (done) return;
    done = true;
    delete host.dataset.editing;
    input.remove();
    if (apply) {
      const v = input.value.trim().replace(/^["']|["']$/g, "");
      if (v) addTreeRoot(v);
    }
    _tvPaint();
  };
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter" && !e.isComposing) finish(true);
    else if (e.key === "Escape" && !e.isComposing) finish(false);
  });
  input.addEventListener("blur", () => finish(true));
}
const _TV = {
  roots: [],
  // [{path, name}]
  open: /* @__PURE__ */ new Set(),
  // 展开的目录 path
  cache: /* @__PURE__ */ new Map(),
  // path -> {entries, truncated} | {err}
  rows: [],
  // 扁平行 [{t, path, name, dir, depth, open, n, msg}]
  idx: /* @__PURE__ */ new Map(),
  // path -> 行号（对焦 O(1)）
  idxLower: /* @__PURE__ */ new Map(),
  // path.toLowerCase() -> 真实 path（大小写兜底 O(1)）
  seq: /* @__PURE__ */ new Map(),
  // path -> fetch 序号（防乱序，v2 的 children 级同款）
  active: "",
  // 当前选中文件行（虚拟化后 class 态必须进数据）
  decos: /* @__PURE__ */ new Map(),
  // path -> {open, dirty}（编辑器联动装饰，paint 前现算）
  focus: "",
  // 预留：键盘导航焦点行
  wMax: 0,
  // 全树最宽行估算（rebuild 算一次；别改回 paint 每帧
  // 全扫 rows：6301 行树滚动即每帧 O(n) 白耗）
  crumbsKey: "",
  // 面包屑当前渲染的祖先链签名（变化才碰 DOM）
  ROW_H: 22,
  BUF: 12
};
function _tvPad(depth) {
  return 6 + depth * 14;
}
function _tvRebuild() {
  const rows = [];
  for (const root of _TV.roots) {
    rows.push({
      t: "root",
      path: root.path,
      name: root.name,
      dir: true,
      depth: 0,
      open: _TV.open.has(root.path)
    });
    _tvPush(rows, root.path, 1);
  }
  _TV.rows = rows;
  _TV.idx = new Map(rows.map((r, i) => [r.path, i]));
  _TV.idxLower = /* @__PURE__ */ new Map();
  for (const r of rows) {
    const _l = String(r.path).toLowerCase();
    if (!_TV.idxLower.has(_l)) _TV.idxLower.set(_l, r.path);
  }
  _TV.wMax = 0;
  for (const r of rows) {
    if (!r.name) continue;
    const w = _tvPad(r.depth) + Math.min(r.name.length, 4096) * 7.2 + 60;
    if (w > _TV.wMax) _TV.wMax = w;
  }
  _tvTops();
  _tvPaint();
}
const _treeRebuiltHooks = [];
function onTreeRebuilt(fn) {
  _treeRebuiltHooks.push(fn);
}
function _tvRebuildAll() {
  const r = _tvRebuild.apply(this, arguments);
  for (let i = 0; i < _treeRebuiltHooks.length; i++) _treeRebuiltHooks[i]();
  return r;
}
function _tvTops() {
  const n = _TV.rows.length;
  const tops = new Array(n);
  let y = 0;
  for (let i = 0; i < n; i++) {
    tops[i] = y;
    y += _TV.ROW_H + (_TV.rows[i].t === "root" ? 14 : 0);
  }
  _TV.tops = tops;
  _TV.totalH = y;
}
function _tvPush(rows, path, depth) {
  if (!_TV.open.has(path)) return;
  const c = _TV.cache.get(path);
  if (!c) {
    rows.push({ t: "loading", path, depth });
    return;
  }
  if (c.err) {
    rows.push({ t: "err", depth, msg: c.err });
    return;
  }
  if (!c.entries.length) {
    rows.push({ t: "empty", depth });
    return;
  }
  const seen = /* @__PURE__ */ new Set();
  const entries = [];
  for (const raw of c.entries) {
    if (!raw || raw.path === void 0 || seen.has(raw.path)) continue;
    seen.add(raw.path);
    let _nm = raw.name;
    if (typeof _nm !== "string") {
      try {
        _nm = String(_nm == null ? "" : _nm);
      } catch (_) {
        _nm = "";
      }
    }
    entries.push({
      dir: !!raw.dir,
      name: _nm,
      path: String(raw.path)
    });
  }
  for (const e of entries) {
    rows.push({
      t: e.dir ? "dir" : "file",
      path: e.path,
      name: e.name,
      dir: !!e.dir,
      depth,
      open: _TV.open.has(e.path)
    });
    if (e.dir) _tvPush(rows, e.path, depth + 1);
  }
  if (c.truncated) rows.push({ t: "more", depth, n: c.truncated });
}
function _tvWindow(scrollTop, viewH, total, tops) {
  if (!total) return { from: 0, to: 0 };
  let lo = 0, hi = total - 1, from = 0;
  while (lo <= hi) {
    const mid = lo + hi >> 1;
    if ((tops[mid] || 0) <= scrollTop) {
      from = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  from = Math.max(0, from - _TV.BUF);
  let to = from;
  const visBottom = scrollTop + viewH + _TV.BUF * _TV.ROW_H;
  while (to < total && (tops[to] || 0) < visBottom) to++;
  return { from, to };
}
function _tvRowView(r, i) {
  const top = _TV.tops ? _TV.tops[i] : i * _TV.ROW_H;
  const pad = _tvPad(r.depth);
  if (r.t === "loading") return { kind: "more", top, pad, text: "加载中…" };
  if (r.t === "err") return { kind: "more", top, pad, text: r.msg || "读取失败" };
  if (r.t === "more") return { kind: "more", top, pad, text: `…还有 ${Number(r.n).toLocaleString()} 项未显示` };
  if (r.t === "empty") return { kind: "more", top, pad, text: "（空目录）" };
  const icon = r.t === "root" ? dirIconHtml(r.open, 14) : r.dir ? dirIconHtml(r.open, 13) : fileIconHtml(r.name, 13);
  const active = r.path === _TV.active;
  const deco = r.t === "file" && _TV.decos.get(r.path) || {};
  return {
    kind: r.t === "root" ? "root" : "row",
    top,
    pad,
    r,
    open: r.dir && r.open,
    active,
    opened: !!deco.open,
    dirty: !!deco.dirty,
    iconHtml: icon
  };
}
function _tvDecosCalc() {
  const m = /* @__PURE__ */ new Map();
  try {
    for (const pid in connections) {
      const c = connections[pid];
      if (!c || !c.meta || c.meta.kind !== "editor" || !c.extPath) continue;
      const d = m.get(c.extPath) || {};
      d.open = true;
      if (c.dirty) d.dirty = true;
      m.set(c.extPath, d);
    }
  } catch (_) {
  }
  _TV.decos = m;
}
const _treeStore = createStore({ v: 0 });
let _treeV = 0;
function _tvBump() {
  _treeV++;
  _treeStore.set({ v: _treeV });
}
function treeDecoRefresh() {
  _tvDecosCalc();
  _tvPaint();
}
function treeInvalidate(dirPath) {
  const p = String(dirPath || "");
  if (!p) return;
  _TV.cache.delete(p);
  if (_TV.open.has(p)) {
    _tvExpand(p);
  } else {
    const i = Math.max(p.lastIndexOf("/"), p.lastIndexOf(String.fromCharCode(92)));
    const parent = i > 0 ? p.slice(0, i) : "";
    if (parent && _TV.cache.has(parent)) _TV.cache.delete(parent);
    if (parent && _TV.open.has(parent)) _tvExpand(parent);
    else _tvRebuildAll();
  }
}
async function _treeRevealRaw(path, opts) {
  const o = opts || {};
  if (!path) return false;
  const _np = _tvNormPath(path);
  const inRoot = (_TV.roots || []).some(function(r) {
    const rp = _tvNormPath(r.path).replace(/\\+$/, "");
    return _np.toLowerCase() === rp.toLowerCase() || _np.toLowerCase().startsWith(rp.toLowerCase() + "\\");
  });
  if (!inRoot) return false;
  const _root = (_TV.roots || []).filter(function(r) {
    const rp = _tvNormPath(r.path).replace(/\\+$/, "");
    return _np.toLowerCase() === rp.toLowerCase() || _np.toLowerCase().startsWith(rp.toLowerCase() + "\\");
  }).sort(function(a, b) {
    return _tvNormPath(b.path).length - _tvNormPath(a.path).length;
  })[0];
  const rootReal = _tvNormPath(_root.path);
  const segs = _np.slice(rootReal.length).split("\\").filter(Boolean);
  let parent = rootReal;
  for (let si = 0; si < segs.length; si++) {
    if (!_TV.open.has(parent)) {
      _tvExpand(parent);
      const t0 = Date.now();
      while (!_TV.cache.has(parent) && Date.now() - t0 < 2e3) {
        await new Promise((r) => setTimeout(r, 80));
        if (o._mine !== void 0 && !_tvRevealReq.live(o._mine)) return false;
      }
    }
    const seg = segs[si];
    const c = _TV.cache.get(parent);
    const ent = c && c.entries && !c.err ? c.entries.filter(function(e) {
      return e && String(e.name).toLowerCase() === seg.toLowerCase();
    })[0] : null;
    if (!ent) {
      parent = null;
      break;
    }
    parent = ent.path;
  }
  const _npReal = parent || _np;
  if (o._mine !== void 0 && !_tvRevealReq.live(o._mine)) return false;
  let _key = _npReal;
  if (!_TV.idx.has(_key)) {
    _key = _TV.idxLower && _TV.idxLower.get(_npReal.toLowerCase()) || _npReal;
  }
  _TV.active = _key;
  _tvPaint();
  if (o.scroll) _tvScrollToPath(_key);
  if (!_TV.idx.has(_key)) {
    showBanner("该文件不在当前文件树视图中（可能被截断、隐藏或未在已打开的根下）", 3200);
  }
  return true;
}
function _tvNormPath(p) {
  let s = String(p || "").replace(/\//g, "\\");
  const unc = /^\\\\/.test(s);
  if (unc) s = s.slice(2);
  s = s.replace(/\\{2,}/g, "\\");
  if (s.length > 1 && !/^[A-Za-z]:\\$/.test(s)) s = s.replace(/\\+$/, "");
  return unc ? "\\\\" + s : s;
}
const _tvRevealReq = guard();
function treeReveal(path, opts) {
  const _o = Object.assign({}, opts || {});
  _o._mine = _tvRevealReq.claim();
  try {
    const r = _treeRevealRaw(path, _o);
    if (r && typeof r.catch === "function") {
      r.catch(function(e) {
        if (window.console) console.warn("treeReveal:", e);
      });
    }
    return r;
  } catch (e) {
    if (window.console) console.warn("treeReveal:", e);
    return Promise.resolve(false);
  }
}
function _tvScrollToPath(path) {
  const host = $("treeRoots");
  if (!host) return;
  const i = _TV.idx.get(path);
  if (i === void 0 || !_TV.tops) return;
  const apply = function() {
    const viewH = host.clientHeight || 0;
    if (!viewH) return false;
    const rowTop = _TV.tops[i];
    const rowH = _TV.ROW_H + (_TV.rows[i] && _TV.rows[i].t === "root" ? 14 : 0);
    host.scrollTop = Math.max(0, rowTop - viewH / 2 + rowH / 2);
    _tvPaint();
    return true;
  };
  if (apply()) return;
  const t0 = Date.now();
  const tick = function() {
    if (apply()) return;
    if (Date.now() - t0 < 2e3) setTimeout(tick, 120);
  };
  setTimeout(tick, 120);
}
function _tvPaint() {
  const host = $("treeRoots");
  if (!host) return;
  if (host.dataset.editing) return;
  _tvBump();
}
let _tvLastWin = { from: -1, to: -1, sig: "", total: 0 };
function TreeRows({ total }) {
  const host = $("treeRoots");
  useLayoutEffect(() => {
    if (!host) return;
    let ro = null;
    try {
      ro = new ResizeObserver(_tvPaint);
      ro.observe(host);
    } catch (_) {
    }
    return () => {
      if (ro) ro.disconnect();
    };
  }, [host]);
  const ref = useRef(null);
  const ready = !!(host && total);
  const { from, to } = ready ? _tvWindow(host.scrollTop, host.clientHeight, total, _TV.tops || []) : { from: 0, to: 0 };
  if (!ready) {
    _tvLastWin = { from: -1, to: -1, sig: "", total: 0 };
    return null;
  }
  let sig = from + ":" + to + "|" + _TV.active + "|" + (_TV.decos.size || 0);
  for (let i = from; i < to; i++) {
    const r = _TV.rows[i];
    sig += "|" + r.t + r.path + (r.open ? "1" : "0") + (r.n || "");
    const d = _TV.decos.get(r.path);
    if (d) sig += (d.open ? "o" : "") + (d.dirty ? "d" : "");
  }
  if (ref.current && _tvLastWin.from === from && _tvLastWin.to === to && _tvLastWin.total === total && _tvLastWin.sig === sig) {
    return ref.current;
  }
  const out = [];
  for (let i = from; i < to; i++) out.push(/* @__PURE__ */ jsx(TreeRow, { v: _tvRowView(_TV.rows[i], i) }, i));
  ref.current = out;
  _tvLastWin = { from, to, sig, total };
  return out;
}
function TreeRow({ v }) {
  if (v.kind === "more") {
    return /* @__PURE__ */ jsx("div", { className: "tree-more", style: { top: v.top, left: 0, paddingLeft: v.pad }, children: v.text });
  }
  const r = v.r;
  const arrow = r.dir ? /* @__PURE__ */ jsx("span", { className: "arrow", style: v.open ? { transform: "rotate(90deg)" } : void 0, children: "▶" }) : /* @__PURE__ */ jsx("span", { className: "arrow" });
  const icon = /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: v.iconHtml } });
  const dot = v.dirty ? /* @__PURE__ */ jsx("span", { className: "tree-dot-dirty", title: "未保存修改", children: "●" }) : null;
  if (v.kind === "root") {
    return /* @__PURE__ */ jsxs(
      "div",
      {
        className: "tree-root-wrap tree-root-head",
        "data-path": r.path,
        "data-dir": "1",
        style: { top: v.top, left: 0, width: "max-content", minWidth: "100%" },
        children: [
          /* @__PURE__ */ jsxs(
            "div",
            {
              className: "tree-row tree-root-head" + (v.active ? " active" : ""),
              "data-dir": "1",
              "data-depth": "0",
              "data-notrunc": "1",
              style: { position: "relative", left: 0, top: 0, paddingLeft: 6 },
              children: [
                arrow,
                icon,
                /* @__PURE__ */ jsx("span", { className: "t-name", title: r.path, children: r.name }),
                dot
              ]
            }
          ),
          /* @__PURE__ */ jsx("div", { className: "tree-root-path", children: r.path }),
          /* @__PURE__ */ jsx("span", { className: "root-x", title: "从文件树移除该文件夹（不删除磁盘文件）", children: "✕" })
        ]
      }
    );
  }
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: "tree-row" + (v.active ? " active" : "") + (v.opened ? " tree-open" : ""),
      "data-path": r.path,
      "data-dir": r.dir ? "1" : void 0,
      "data-depth": r.depth,
      style: { top: v.top, left: 0, paddingLeft: v.pad },
      children: [
        arrow,
        icon,
        /* @__PURE__ */ jsx("span", { className: "t-name", title: r.path, children: r.name }),
        dot
      ]
    }
  );
}
const _inlineStore = createStore({ spec: null });
let _inlineSeq = 0;
function InlineInput({ spec }) {
  if (!spec) return null;
  return /* @__PURE__ */ jsx(InlineInputBox, { spec }, spec.id);
}
function InlineInputBox({ spec }) {
  const [v, setV] = useState(spec.initial || "");
  const ref = useRef(null);
  useLayoutEffect(() => {
    if (!ref.current) return;
    ref.current.focus();
    try {
      ref.current.select();
    } catch (_) {
    }
  }, []);
  const finish = (ok) => {
    const val = String(v || "").trim();
    if (_inlineStore.get().spec !== spec) return;
    _inlineStore.set({ spec: null });
    spec.onDone(ok ? val : null);
  };
  return /* @__PURE__ */ jsx(
    "input",
    {
      ref,
      value: v,
      placeholder: spec.placeholder || "",
      onChange: (e) => setV(e.target.value),
      onKeyDown: (e) => {
        e.stopPropagation();
        if (e.key === "Enter" && !(e.nativeEvent && e.nativeEvent.isComposing)) {
          e.preventDefault();
          finish(true);
        } else if (e.key === "Escape" && !(e.nativeEvent && e.nativeEvent.isComposing)) {
          e.preventDefault();
          finish(false);
        }
      },
      onBlur: () => finish(false),
      style: spec.flow ? {
        position: "relative",
        display: "block",
        width: "62%",
        font: "11px var(--font-mono)",
        background: "var(--bg-input)",
        color: "var(--fg)",
        border: "1px solid var(--accent)",
        borderRadius: "4px",
        padding: "2px 6px",
        outline: "none",
        zIndex: 5,
        margin: "2px 0 2px 20px"
      } : {
        position: "absolute",
        top: spec.top + "px",
        left: spec.pad + 4 + "px",
        right: "12px",
        height: spec.height + "px",
        font: "11px var(--font-mono)",
        background: "var(--bg-input)",
        color: "var(--fg)",
        border: "1px solid var(--accent)",
        borderRadius: "4px",
        padding: "0 6px",
        outline: "none",
        zIndex: 6
      }
    }
  );
}
function treeInlineInput(spec) {
  const host = $("treeRoots");
  if (host && spec) {
    const vh = host.clientHeight || 300;
    if (spec.top < host.scrollTop + 4) host.scrollTop = Math.max(0, spec.top - 6);
    else if (spec.top + spec.height + 6 > host.scrollTop + vh) host.scrollTop = spec.top + spec.height + 6 - vh;
  }
  _inlineStore.set({ spec: spec ? Object.assign({ id: ++_inlineSeq }, spec) : null });
}
function TreePanel({ v }) {
  const total = _TV.rows.length;
  const host = $("treeRoots");
  const { spec } = useSyncExternalStore(_inlineStore.subscribe, _inlineStore.get, _inlineStore.get);
  useLayoutEffect(() => {
    _tvCrumbsPaint();
  }, [v]);
  if (!total) {
    return /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsx("div", { className: "tree-empty", dangerouslySetInnerHTML: {
        __html: "点击上方「打开文件夹」选择目录，<br>或直接把文件夹拖进窗口"
      } }),
      /* @__PURE__ */ jsx(InlineInput, { spec })
    ] });
  }
  const baseH = _TV.totalH || (host ? total * _TV.ROW_H : 22 * total);
  const minH = spec ? spec.top + spec.height + 6 : 0;
  if (spec && spec.flow) {
    return /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsx(InlineInput, { spec }),
      /* @__PURE__ */ jsx("div", { className: "tree-sizer", style: {
        height: baseH + "px",
        minWidth: Math.max(100, Math.round(_TV.wMax)) + "px"
      }, children: /* @__PURE__ */ jsx(TreeRows, { total }) })
    ] });
  }
  return /* @__PURE__ */ jsxs("div", { className: "tree-sizer", style: {
    height: Math.max(baseH, minH) + "px",
    minWidth: Math.max(100, Math.round(_TV.wMax)) + "px"
  }, children: [
    /* @__PURE__ */ jsx(TreeRows, { total }),
    /* @__PURE__ */ jsx(InlineInput, { spec })
  ] });
}
function _tvCrumbsPaint() {
  const el = $("treeCrumbs");
  if (!el) return;
  const host = $("treeRoots");
  const rows = _TV.rows || [];
  const tops = _TV.tops || [];
  const wrap = el.closest(".tree-scroll-wrap");
  const show = () => {
    const wasHidden = el.hidden || !wrap || !wrap.classList.contains("has-crumbs");
    const atBottom = !!(wasHidden && host && host.scrollTop + host.clientHeight >= host.scrollHeight - 1);
    el.hidden = false;
    if (wrap) wrap.classList.add("has-crumbs");
    if (atBottom) host.scrollTop = host.scrollHeight;
  };
  const hide = () => {
    if (wrap) wrap.classList.remove("has-crumbs");
    if (!el.hidden) {
      el.hidden = true;
      el.innerHTML = "";
      _TV.crumbsKey = "";
    }
  };
  if (!host || !rows.length || !tops.length) {
    hide();
    return;
  }
  let lo = 0, hi = rows.length - 1, cur = 0;
  while (lo <= hi) {
    const mid = lo + hi >> 1;
    if ((tops[mid] || 0) <= host.scrollTop) {
      cur = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  if (rows[cur].t === "root") {
    hide();
    return;
  }
  const chain = [];
  let want = rows[cur].depth;
  for (let i = cur; i >= 0 && want > 0; i--) {
    const r = rows[i];
    if (r.t === "root") {
      chain.unshift({ path: r.path, name: r.name });
      break;
    }
    if (r.dir && r.depth < want) {
      chain.unshift({ path: r.path, name: r.name });
      want = r.depth;
    }
  }
  if (!chain.length) {
    hide();
    return;
  }
  const key = chain.map((c) => c.path).join("\0");
  if (key === _TV.crumbsKey && !el.hidden && wrap && wrap.classList.contains("has-crumbs")) return;
  _TV.crumbsKey = key;
  el.innerHTML = chain.map(
    (c) => `<div class="tree-crumb" data-crumb-path="${esc(c.path)}" title="${esc(c.path)}">` + dirIconHtml(true, 12) + `<span>${esc(c.name || c.path)}</span></div>`
  ).join('<span class="tree-crumb-sep">›</span>');
  show();
}
async function _tvExpand(path) {
  _TV.open.add(path);
  const seq = (_TV.seq.get(path) || 0) + 1;
  _TV.seq.set(path, seq);
  _tvRebuildAll();
  let j;
  try {
    const r = await fetch("/api/tree/list", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path, hidden: _treeShowHidden })
    });
    j = await r.json();
  } catch (e) {
    if (_TV.seq.get(path) === seq) {
      _TV.cache.set(path, { err: "读取失败" });
      _tvRebuildAll();
    }
    return;
  }
  if (_TV.seq.get(path) !== seq) return;
  if (!j.ok) {
    _TV.cache.set(path, { err: j.err || "读取失败" });
    _tvRebuildAll();
    return;
  }
  _TV.cache.set(path, { entries: j.entries || [], truncated: j.truncated || 0 });
  _tvRebuildAll();
}
function _tvCollapse(path) {
  const _BS = String.fromCharCode(92);
  const _nk = (x) => String(x).split(_BS).join("/");
  const _self = _nk(path);
  const _pre = _self + "/";
  for (const k of [..._TV.open]) if (_nk(k) === _self || _nk(k).startsWith(_pre)) _TV.open.delete(k);
  for (const k of [..._TV.cache.keys()]) if (_nk(k) === _self || _nk(k).startsWith(_pre)) _TV.cache.delete(k);
  for (const k of [..._TV.seq.keys()]) if (_nk(k) === _self || _nk(k).startsWith(_pre)) _TV.seq.delete(k);
  _tvRebuildAll();
}
async function refreshTree() {
  const host = $("treeRoots");
  if (!host) return;
  if (host.dataset.editing) return;
  let roots = [];
  try {
    const r = await fetch("/api/tree/roots");
    const j = await r.json();
    if (j.ok) roots = j.roots || [];
  } catch (e) {
    return;
  }
  if (!roots.length) {
    _TV.roots = [];
    _TV.open.clear();
    _TV.cache.clear();
    _tvRebuildAll();
    return;
  }
  _TV.roots = roots.map((p) => ({ path: p, name: p.split(/[\\/]/).pop() || p }));
  _TV.open.clear();
  _TV.cache.clear();
  _tvRebuildAll();
  host.scrollTop = 0;
}
let _treeShowHidden = false;
const _EYE_SVG = (on) => '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">' + (on ? '<path d="M1.8 8s2.4-4.2 6.2-4.2S14.2 8 14.2 8s-2.4 4.2-6.2 4.2S1.8 8 1.8 8z"/><circle cx="8" cy="8" r="2.1"/>' : '<path d="M1.8 8s2.4-4.2 6.2-4.2c1.5 0 2.8.5 3.9 1.2"/><path d="M14.2 8s-2.4 4.2-6.2 4.2c-1.5 0-2.8-.5-3.9-1.2"/><path d="M2.5 13.5l11-11"/>') + "</svg>";
function _treeSyncHiddenBtn() {
  const btn = $("treeHidden");
  if (!btn) return;
  btn.innerHTML = _EYE_SVG(_treeShowHidden);
  btn.classList.toggle("on", _treeShowHidden);
  btn.title = _treeShowHidden ? "隐藏文件显示中（. 开头条目）——点击隐藏" : "显示 . 开头的隐藏文件";
}
async function _treeToggleHidden() {
  _treeShowHidden = !_treeShowHidden;
  _treeSyncHiddenBtn();
  const paths = [..._TV.open];
  await Promise.all(paths.map(async (p) => {
    const seq = (_TV.seq.get(p) || 0) + 1;
    _TV.seq.set(p, seq);
    try {
      const r = await fetch("/api/tree/list", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: p, hidden: _treeShowHidden })
      });
      const j = await r.json();
      if (_TV.seq.get(p) !== seq) return;
      if (j.ok) _TV.cache.set(p, { entries: j.entries || [], truncated: j.truncated || 0 });
    } catch (_) {
    }
  }));
  _tvRebuildAll();
}
const _tvPaintSlot = rafSlot(() => _tvPaint());
$("treeRoots").addEventListener("scroll", () => {
  _tvPaintSlot.ask();
}, { passive: true });
$("treePane").addEventListener("click", async (e) => {
  const x = e.target.closest(".root-x");
  if (x) {
    e.stopPropagation();
    const path2 = x.closest("[data-path]").dataset.path;
    try {
      const r = await fetch("/api/tree/remove_root", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: path2 })
      });
      const j = await r.json();
      if (j.ok) refreshTree();
      else showBanner(j.err || "移除失败", 4e3, true);
    } catch (err) {
      showBanner("移除失败: " + err, 4e3, true);
    }
    return;
  }
  const row = e.target.closest("[data-path]");
  if (!row) return;
  const path = row.dataset.path;
  if (row.dataset.dir === "1") {
    if (_TV.open.has(path)) _tvCollapse(path);
    else _tvExpand(path);
    return;
  }
  if (smartOpen) {
    _TV.active = path;
    _tvPaint();
    smartOpen(path, "auto");
  }
});
$("treeCrumbs").addEventListener("click", (e) => {
  const c = e.target.closest("[data-crumb-path]");
  if (!c) return;
  const path = c.dataset.crumbPath;
  const i = _TV.idx.get(path);
  const host = $("treeRoots");
  if (i === void 0 || !_TV.tops || !host) return;
  host.scrollTop = Math.max(0, _TV.tops[i] - 2);
  _tvPaint();
});
$("treeAddRoot").onclick = () => pickTreeDir();
$("treeHidden").onclick = () => _treeToggleHidden();
$("treeRefresh").onclick = () => {
  refreshTree();
  showBanner("目录已刷新", 1600);
};
_treeSyncHiddenBtn();
_tvDecosCalc();
function TreeHost() {
  const { v } = useSyncExternalStore(_treeStore.subscribe, _treeStore.get, _treeStore.get);
  return /* @__PURE__ */ jsx(TreePanel, { v });
}
const _treeHostEl = $("treeRoots");
if (_treeHostEl) createRoot(_treeHostEl).render(/* @__PURE__ */ jsx(TreeHost, {}));
refreshTree();
export {
  _TV,
  _tvExpand,
  _tvPad,
  _tvPaint,
  _tvRebuildAll as _tvRebuild,
  addTreeRoot,
  onTreeRebuilt,
  refreshTree,
  treeDecoRefresh,
  treeInlineInput,
  treeInvalidate,
  treeReveal
};
