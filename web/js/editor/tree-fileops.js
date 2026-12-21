// 转译产物：源是同目录的 tree-fileops.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { $, connections, showBanner } from "../core/util.js";
import { setPathTail, tabClose } from "../core/tabs.js";
import { smartOpen } from "../core/file-open.js";
import { _diffCtxNameOf, diffPickA, diffPickCompare, diffPickSetA } from "./diff-viewer.js";
import { buildCtxMenu } from "../core/ctx-menu.js";
import {
  _TV,
  _tvExpand,
  _tvPad,
  _tvPaint,
  _tvRebuild,
  onTreeRebuilt,
  treeDecoRefresh,
  treeInvalidate,
  treeInlineInput
} from "./file-tree.js";
import { NavJump } from "./nav.js";
import { tsSearchIn } from "./tree-search.js";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
const SEP = String.fromCharCode(92);
const baseName = (p) => String(p).split("/").pop().split(SEP).pop();
const dirName = (p) => {
  const i = Math.max(String(p).lastIndexOf("/"), String(p).lastIndexOf(SEP));
  return i > 0 ? String(p).slice(0, i) : "";
};
const normKey = (x) => String(x).split(SEP).join("/").toLowerCase();
const isUnder = (child, dir) => {
  const c = normKey(child), d = normKey(dir).replace(/\/$/, "");
  return c === d || c.startsWith(d + "/");
};
function rootOf(path) {
  let best = "";
  for (const r of _TV ? _TV.roots : []) {
    if (normKey(path) === normKey(r.path) || isUnder(path, r.path)) {
      if (!best || r.path.length > best.length) best = r.path;
    }
  }
  return best;
}
setPathTail(rootOf);
function relPath(path) {
  const root = rootOf(path);
  return root && path !== root ? String(path).slice(root.length + 1).split(SEP).join("/") : path;
}
async function fileops(body, okMsg) {
  try {
    const r = await fetch("/api/tree/fileops", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    });
    const j = await r.json();
    if (!j.ok) {
      showBanner(j.err || "操作失败", 4e3, true);
      return null;
    }
    if (j.parent) treeInvalidate(j.parent);
    if (okMsg) showBanner(okMsg, 2400);
    return j;
  } catch (e) {
    showBanner("操作失败: " + e, 4e3, true);
    return null;
  }
}
function tabsAfterRename(oldP, newP) {
  for (const pid in connections) {
    const c = connections[pid];
    if (!c || !c.extPath) continue;
    if (normKey(c.extPath) === normKey(oldP)) {
      c.extPath = newP;
      const nm = baseName(newP);
      if (c.meta) c.meta.label = nm;
      const lb = c.tab && c.tab.querySelector(".label");
      if (lb) lb.textContent = (c.dirty ? "*" : "") + nm;
      if (c.tab) c.tab.title = newP;
    } else if (isUnder(c.extPath, oldP) && c.extPath !== oldP) {
      const cutLen = String(oldP).length;
      const tail = String(c.extPath).slice(cutLen).replace(/^[/\\]/, "");
      c.extPath = String(newP) + String(c.extPath).charAt(cutLen) + tail;
      if (c.tab) c.tab.title = c.extPath;
    }
  }
  treeDecoRefresh();
}
function tabsAfterDelete(delP) {
  for (const pid of Object.keys(connections)) {
    const c = connections[pid];
    if (!c || !c.extPath) continue;
    if (c.extPath === delP || isUnder(c.extPath, delP)) {
      try {
        tabClose(pid);
      } catch (_) {
      }
    }
  }
  treeDecoRefresh();
}
let _delResolve = null;
const _delHost = document.createElement("div");
_delHost.className = "modal";
_delHost.id = "treeDelModal";
document.body.appendChild(_delHost);
const _delRoot = createRoot(_delHost);
function _delSettle(v) {
  _delHost.classList.remove("show");
  const r = _delResolve;
  _delResolve = null;
  if (r) r(v);
}
function DeleteModal({ path }) {
  return /* @__PURE__ */ jsxs(
    "div",
    {
      className: "box",
      style: { maxWidth: 420 },
      children: [
        /* @__PURE__ */ jsxs("div", { className: "head", children: [
          /* @__PURE__ */ jsxs("strong", { style: { display: "inline-flex", alignItems: "center", gap: 8 }, children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="var(--neon-red)" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 4.5h10"/><path d="M6.5 4.5v-1a1 1 0 0 1 1-1h1a1 1 0 0 1 1 1v1"/><path d="M4.5 4.5l.7 8a1 1 0 0 0 1 .9h3.6a1 1 0 0 0 1-.9l.7-8"/><path d="M6.7 7.5v3.2M9.3 7.5v3.2"/></svg>' } }),
            "删除确认"
          ] }),
          /* @__PURE__ */ jsx("div", { className: "head-actions", children: /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", id: "treeDelClose", onClick: () => _delSettle(false), children: "✕" }) })
        ] }),
        /* @__PURE__ */ jsxs("div", { style: { padding: "16px 20px" }, children: [
          /* @__PURE__ */ jsx("div", { style: { fontSize: 12, color: "var(--muted)", marginBottom: 6 }, children: "将删除：" }),
          /* @__PURE__ */ jsx("div", { id: "treeDelName", style: { fontSize: 13, color: "var(--fg-bright)", fontFamily: "var(--font-mono)", fontWeight: 600, wordBreak: "break-all", marginBottom: 6 }, children: baseName(path) }),
          /* @__PURE__ */ jsx("div", { id: "treeDelPath", style: { fontSize: 10, color: "var(--muted)", fontFamily: "var(--font-mono)", wordBreak: "break-all", marginBottom: 14 }, children: path }),
          /* @__PURE__ */ jsx("div", { style: { fontSize: 11, lineHeight: 1.7, color: "var(--neon-orange,var(--muted))", borderLeft: "2px solid var(--border)", paddingLeft: 10 }, children: "本地盘移入回收站可恢复；网络/映射盘为永久删除" }),
          /* @__PURE__ */ jsxs("div", { style: { display: "flex", gap: 10, justifyContent: "flex-end", marginTop: 18 }, children: [
            /* @__PURE__ */ jsx("button", { className: "btn ghost", id: "treeDelNo", onClick: () => _delSettle(false), children: "取消" }),
            /* @__PURE__ */ jsx("button", { className: "btn danger", id: "treeDelYes", autoFocus: true, style: { fontWeight: 600 }, onClick: () => _delSettle(true), children: "删 除" })
          ] })
        ] })
      ]
    }
  );
}
_delHost.addEventListener("mousedown", (e) => {
  if (e.target === _delHost) _delSettle(false);
});
document.addEventListener("keydown", (e) => {
  if (!_delHost.classList.contains("show") || !_delResolve) return;
  if (e.key === "Escape") {
    e.preventDefault();
    _delSettle(false);
  } else if (e.key === "Enter") {
    e.preventDefault();
    _delSettle(true);
  }
});
function confirmDeleteUI(path) {
  if (_delResolve) _delSettle(false);
  return new Promise((resolve) => {
    _delResolve = resolve;
    flushSync(() => {
      _delRoot.render(/* @__PURE__ */ jsx(DeleteModal, { path }));
    });
    _delHost.classList.add("show");
    setTimeout(() => {
      const yes = _delHost.querySelector("#treeDelYes");
      if (yes) yes.focus();
    }, 50);
  });
}
async function doDelete(path) {
  if (!await confirmDeleteUI(path)) return;
  const j = await fileops({ op: "delete", path });
  if (j) tabsAfterDelete(path);
}
function doRename(rowEl, path) {
  inlineInputEdit(path, true, baseName(path), (v) => {
    if (v === baseName(path)) return;
    fileops({ op: "rename", path, name: v }).then((j) => {
      if (j) tabsAfterRename(path, j.new);
    });
  });
}
function rowIndexOf(path) {
  return _TV && _TV.idx ? _TV.idx.get(path) : void 0;
}
function inlineInputEdit(path, overlay, initial, onOk) {
  const host = $("treeRoots");
  if (!host || host.dataset.editing) return;
  const T = _TV;
  const idx = rowIndexOf(path);
  if (idx === void 0 || !T.rows[idx]) {
    inlineInputTop(initial, onOk);
    return;
  }
  host.dataset.editing = "1";
  const r = T.rows[idx];
  const tops = T.tops || [];
  const rowTop = tops[idx] !== void 0 ? tops[idx] : idx * T.ROW_H;
  const rowH = r.t === "root" ? 36 : T.ROW_H;
  const IH = 20;
  const top = overlay ? rowTop + Math.max(1, Math.round((rowH - IH) / 2)) : rowTop + rowH + 1;
  const pad = _tvPad(overlay ? r.depth : r.depth + 1);
  treeInlineInput({
    top,
    pad,
    height: IH,
    placeholder: overlay ? "" : "输入名称，Enter 确认",
    initial,
    onDone: (v) => {
      delete host.dataset.editing;
      if (v) onOk(v);
      _tvPaint();
    }
  });
}
function inlineInputTop(initial, onOk) {
  const host = $("treeRoots");
  if (!host || host.dataset.editing) return;
  host.dataset.editing = "1";
  treeInlineInput({
    flow: true,
    top: 0,
    pad: 14,
    height: 20,
    placeholder: "输入名称，Enter 确认",
    initial,
    onDone: (v) => {
      delete host.dataset.editing;
      if (v) onOk(v);
      _tvPaint();
    }
  });
}
async function prepDirForCreate(dir) {
  const T = _TV;
  if (!T) return;
  if (!T.open.has(dir)) _tvExpand(dir);
  for (let i = 0; i < 25 && !T.cache.has(dir); i++)
    await new Promise((r) => setTimeout(r, 100));
  await new Promise((r) => setTimeout(r, 60));
}
const _ico = (d) => '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">' + d + "</svg>";
const CI = {
  newFile: _ico('<path d="M4 2.5h4.5L12 6v6.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1z"/><path d="M8.5 2.5V6H12"/><path d="M11.5 9v5M9 11.5h5"/>'),
  newFolder: _ico('<path d="M2.5 11.5v-7a1 1 0 0 1 1-1h2.6l1.4 1.8h4a1 1 0 0 1 1 1v1.2"/><path d="M2.5 11.5l1.2-3.7h9.6l1 3.7z"/><path d="M12.5 10v4M10.5 12h4"/>'),
  openFile: _ico('<path d="M4 2.5h4.5L12 6v7.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"/><path d="M8.5 2.5V6H12"/><path d="M6.4 12l3.2-3.2M9.6 11.7V9.1H7"/>'),
  reveal: _ico('<path d="M1.8 12.5l1.4-4.4h9.9l1.1 4.4z"/><path d="M2.5 12.5V4.5a1 1 0 0 1 1-1h2.6l1.4 1.8h4a1 1 0 0 1 1 1v1.8"/>'),
  rename: _ico('<path d="M9.7 3.3l3 3L6.5 12.5l-3.5.9.9-3.5z"/><path d="M8.5 4.5l3 3"/>'),
  del: _ico('<path d="M3 4.5h10"/><path d="M6.5 4.5v-1a1 1 0 0 1 1-1h1a1 1 0 0 1 1 1v1"/><path d="M4.5 4.5l.7 8a1 1 0 0 0 1 .9h3.6a1 1 0 0 0 1-.9l.7-8"/><path d="M6.7 7.5v3.2M9.3 7.5v3.2"/>'),
  copy: _ico('<rect x="5.5" y="5.5" width="8" height="8" rx="1"/><path d="M10.5 5.5v-2a1 1 0 0 0-1-1h-6a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2"/>'),
  search: _ico('<circle cx="7" cy="7" r="4.2"/><path d="M10.2 10.2L14 14"/>'),
  compare: _ico('<rect x="1.5" y="4" width="5.5" height="8.5" rx="1"/><rect x="9" y="3.5" width="5.5" height="8.5" rx="1"/><path d="M7.6 8h1.6M8.2 6.8L9.4 8l-1.2 1.2"/>'),
  removeRoot: _ico('<path d="M2.5 11.5v-7a1 1 0 0 1 1-1h2.6l1.4 1.8h4a1 1 0 0 1 1 1v1.2"/><path d="M2.5 11.5l1.2-3.7h9.6l1 3.7z"/><path d="M6.2 12.3h3.6"/>')
};
$("treePane").addEventListener("contextmenu", (e) => {
  const row = e.target.closest("[data-path]");
  if (!row) return;
  e.preventDefault();
  const path = row.dataset.path;
  const isDir = row.dataset.dir === "1";
  const isRoot = row.classList.contains("tree-root-head");
  const items = [];
  if (isDir) {
    items.push(
      { icon: CI.newFile, label: "新建文件", action: async () => {
        await prepDirForCreate(path);
        inlineInputEdit(path, false, "", (v) => fileops({ op: "touch", dir: path, name: v }, "已新建 " + v));
      } },
      { icon: CI.newFolder, label: "新建文件夹", action: async () => {
        await prepDirForCreate(path);
        inlineInputEdit(path, false, "", (v) => fileops({ op: "mkdir", dir: path + "/" + v }, "已新建 " + v));
      } },
      { sep: true }
    );
  } else {
    items.push({ icon: CI.openFile, label: "打开", action: () => smartOpen && smartOpen(path, "auto") });
    const a = diffPickA();
    const isA = a === path;
    const aName = a ? _diffCtxNameOf(a) : "";
    items.push(
      { sep: true },
      {
        icon: CI.compare,
        label: "选择以进行对比" + (isA ? "（当前 A）" : ""),
        disabled: isA,
        action: () => diffPickSetA(path)
      },
      {
        icon: CI.compare,
        label: a && !isA ? "与选对比（A：" + aName + "）" : "与选进行对比" + (!a ? "（未选 A）" : ""),
        disabled: !a || isA,
        action: () => diffPickCompare(path)
      }
    );
  }
  items.push({ icon: CI.reveal, label: "在资源管理器中" + (isDir ? "打开" : "显示"), action: async () => {
    try {
      const r = await fetch("/api/tree/reveal", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path })
      });
      const j = await r.json();
      if (!j.ok) showBanner(j.err || "打开失败", 4e3, true);
    } catch (err) {
      showBanner("打开失败: " + err, 4e3, true);
    }
  } });
  if (!isRoot) {
    items.push(
      { sep: true },
      { icon: CI.rename, label: "重命名", shortcut: "F2", action: () => doRename(row, path) },
      { icon: CI.del, label: "删除（入回收站）", shortcut: "Del", action: () => doDelete(path) }
    );
  }
  items.push(
    { sep: true },
    { icon: CI.copy, label: "复制路径", action: () => {
      try {
        navigator.clipboard.writeText(path);
        showBanner("已复制路径", 1600);
      } catch (_) {
      }
    } }
  );
  if (!isRoot) {
    items.push({ icon: CI.copy, label: "复制相对路径", action: () => {
      try {
        navigator.clipboard.writeText(relPath(path));
        showBanner("已复制相对路径", 1600);
      } catch (_) {
      }
    } });
  }
  if (isDir && typeof tsSearchIn === "function") {
    items.push({ icon: CI.search, label: "在此文件夹中搜索", action: () => tsSearchIn(path) });
  }
  if (isDir && typeof NavJump === "object" && NavJump.ui) {
    items.push({ icon: CI.search, label: "代码索引…", action: () => NavJump.ui(path) });
  }
  buildCtxMenu(e.clientX, e.clientY, items);
});
function navKey(e) {
  const T = _TV;
  if (!T || !T.rows.length) return false;
  let i = T.idx.get(T.active);
  if (i === void 0) i = -1;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    i = Math.min(T.rows.length - 1, i + 1);
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    i = Math.max(0, i <= 0 ? 0 : i - 1);
  } else if (e.key === "ArrowRight") {
    const r2 = T.rows[i];
    if (r2 && r2.dir && !T.open.has(r2.path)) {
      e.preventDefault();
      const el = document.querySelector('#treeRoots [data-path="' + CSS.escape(r2.path) + '"]');
      if (el) el.click();
    } else if (r2) {
      e.preventDefault();
      navKey({ key: "ArrowDown", preventDefault() {
      } });
    }
    return true;
  } else if (e.key === "ArrowLeft") {
    const r2 = T.rows[i];
    if (r2 && r2.dir && T.open.has(r2.path)) {
      e.preventDefault();
      const el = document.querySelector('#treeRoots [data-path="' + CSS.escape(r2.path) + '"]');
      if (el) el.click();
    } else if (r2 && r2.depth > 0) {
      for (let j2 = i - 1; j2 >= 0; j2--) {
        if (T.rows[j2].depth < r2.depth && T.rows[j2].dir) {
          e.preventDefault();
          const p = T.rows[j2].path;
          T.active = p;
          _tvPaint();
          break;
        }
      }
    }
    return true;
  } else return false;
  const down = e.key === "ArrowDown";
  let j = i, r = null;
  for (let k = 0; k < T.rows.length; k++) {
    if (j < 0 || j >= T.rows.length) break;
    const cand = T.rows[j];
    if (cand && cand.path && cand.t !== "loading" && cand.t !== "err") {
      r = cand;
      break;
    }
    j += down ? 1 : -1;
  }
  if (r) {
    T.active = r.path;
    _tvPaint();
  }
  return true;
}
$("treePane").addEventListener("keydown", (e) => {
  if (e.target.closest("button, input")) return;
  if (e.ctrlKey && !e.altKey && (e.key === "n" || e.key === "N")) {
    e.preventDefault();
    if (e.shiftKey) doNewFolder();
    else doNewFile();
    return;
  }
  if (navKey(e)) return;
  const path = _TV && _TV.active;
  if (!path) return;
  const el = document.querySelector('#treeRoots [data-path="' + CSS.escape(path) + '"]');
  if (!el) return;
  const isRoot = el.classList.contains("tree-root-head");
  if (e.key === "F2" && !isRoot) {
    e.preventDefault();
    doRename(el, path);
  } else if (e.key === "Delete" && !isRoot) {
    e.preventDefault();
    doDelete(path);
  } else if (e.key === "Enter") {
    e.preventDefault();
    if (el.dataset.dir === "1") el.click();
    else if (smartOpen) smartOpen(path, "auto");
  }
});
function targetDir() {
  const T = _TV;
  if (!T || !T.roots.length) {
    showBanner("请先「打开文件夹」添加一个根目录", 3200, true);
    const b = $("treeAddRoot");
    if (b) b.focus();
    return null;
  }
  const p = T.active && T.idx && T.idx.has(T.active) ? T.active : null;
  const row = p ? T.rows[T.idx.get(p)] : null;
  if (row && row.dir) return row.path;
  if (p) return dirName(p) || T.roots[0].path;
  return T.roots[0].path;
}
function ensureOpen(dir) {
  const T = _TV;
  if (!T || T.open.has(dir)) return;
  const row = T.idx && T.idx.get(dir) !== void 0 ? T.rows[T.idx.get(dir)] : null;
  if (row && row.dir) _tvExpand(dir);
}
const joinPath = (d, n) => d.replace(/[\\/]+$/, "") + "/" + n;
function doNewFile() {
  const d = targetDir();
  if (!d) return;
  prepDirForCreate(d).then(() => {
    inlineInputEdit(d, false, "", async (v) => {
      const j = await fileops({ op: "touch", dir: d, name: v }, "已新建 " + v);
      if (j && smartOpen)
        smartOpen(joinPath(d, v), "auto");
    });
  });
}
function doNewFolder() {
  const d = targetDir();
  if (!d) return;
  prepDirForCreate(d).then(() => {
    inlineInputEdit(d, false, "", async (v) => {
      const j = await fileops({ op: "mkdir", dir: joinPath(d, v) }, "已新建 " + v);
      if (j) ensureOpen(joinPath(d, v));
    });
  });
}
function doToggleExpand() {
  const T = _TV;
  if (!T || !T.roots.length) {
    showBanner("请先「打开文件夹」添加一个根目录", 3200, true);
    return;
  }
  if (T.open.size) {
    T._lastOpen = new Set(T.open);
    T.open.clear();
    T.cache.clear();
    _tvRebuild();
    const host = $("treeRoots");
    if (host) host.scrollTop = 0;
    return;
  }
  if (T._lastOpen && T._lastOpen.size) {
    T.open = new Set(T._lastOpen);
    _tvRebuild();
    for (const p of T.open) {
      if (!T.cache.has(p)) _tvExpand(p);
    }
    return;
  }
  for (const r of T.roots) {
    _tvExpand(r.path);
  }
}
const _ICO_COLLECT = '<path d="M3 5.5h6M3 10.5h6"/><path d="M10.3 9.2l2.4-2.4 2.4 2.4"/>';
const _ICO_EXPAND = '<path d="M3 5.5h6M3 10.5h6"/><path d="M10.3 5.6l2.4 2.4 2.4-2.4"/>';
const _ICO_EXPAND_ROOTS = '<path d="M3 4h7M3 7.5h7M3 11h7"/><path d="M11.2 8.6l2-2 2 2M13.2 6.6v4.8"/>';
function syncToggleIcon() {
  const b = $("treeCollapse");
  if (!b) return;
  const T = _TV || {};
  const svg = b.querySelector("svg");
  if (!svg) return;
  if (T.open && T.open.size) {
    svg.innerHTML = _ICO_COLLECT;
    b.classList.add("on");
    b.title = "全部收起（当前 " + T.open.size + " 项展开）\n再次点击：恢复收起前状态";
  } else if (T._lastOpen && T._lastOpen.size) {
    svg.innerHTML = _ICO_EXPAND;
    b.classList.remove("on");
    b.title = "展开（恢复上次展开的 " + T._lastOpen.size + " 项）";
  } else {
    svg.innerHTML = _ICO_EXPAND_ROOTS;
    b.classList.remove("on");
    b.title = "展开各根目录第一层";
  }
}
onTreeRebuilt(syncToggleIcon);
const bNF = $("treeNewFile"), bNFd = $("treeNewFolder"), bCol = $("treeCollapse");
if (bNF) bNF.onclick = doNewFile;
if (bNFd) bNFd.onclick = doNewFolder;
if (bCol) bCol.onclick = doToggleExpand;
const tr = $("treeRoots");
if (tr) {
  tr.tabIndex = 0;
  tr.style.outline = "none";
}
export {
  confirmDeleteUI as _treeConfirmDelete,
  doToggleExpand as _treeToggleExpand
};
