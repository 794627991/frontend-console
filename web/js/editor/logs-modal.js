// 转译产物：源是同目录的 logs-modal.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ICO16 } from "../core/icons.js";
import { $, showBanner } from "../core/util.js";
import { openReplay } from "../term/replay.js";
import { buildLogViewer } from "./log-viewer.js";
import { guard } from "../core/guard.js";
import { createStore } from "../core/store.js";
const _logsReq = guard();
let logsDirPath = "";
const _logsStore = createStore({ status: "list", logs: [] });
function openLogFile(name) {
  fetch("/api/open_log_file", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) }).then((r) => r.json()).then((j) => {
    if (j.ok) showBanner("已在资源管理器定位：" + name);
    else showBanner("打开失败：" + (j.err || ""), 6e3, true);
  }).catch((e) => showBanner("打开失败：" + e, 6e3, true));
}
function LogRow({ l }) {
  const dt = new Date(l.mtime * 1e3);
  return /* @__PURE__ */ jsxs("div", { className: "item", children: [
    /* @__PURE__ */ jsxs("span", { children: [
      l.name,
      /* @__PURE__ */ jsx("br", {}),
      /* @__PURE__ */ jsxs("span", { className: "sz", children: [
        dt.toLocaleString("zh-CN"),
        " · ",
        (l.size / 1024).toFixed(1),
        " KB"
      ] })
    ] }),
    /* @__PURE__ */ jsxs("span", { className: "item-actions", children: [
      /* @__PURE__ */ jsxs(
        "span",
        {
          className: "act-btn open",
          "data-view": l.name,
          title: "在工具内打开此日志",
          onClick: (e) => {
            e.stopPropagation();
            $("logsModal").classList.remove("show");
            buildLogViewer(l.name);
          },
          children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.log } }),
            " 打开"
          ]
        }
      ),
      /* @__PURE__ */ jsxs(
        "span",
        {
          className: "act-btn open",
          "data-open": l.name,
          title: "在资源管理器中定位此文件",
          onClick: (e) => {
            e.stopPropagation();
            openLogFile(l.name);
          },
          children: [
            /* @__PURE__ */ jsx("span", { dangerouslySetInnerHTML: { __html: ICO16.folder } }),
            " 定位"
          ]
        }
      ),
      /* @__PURE__ */ jsx(
        "span",
        {
          className: "act-btn",
          "data-replay": l.name,
          title: "回放此日志",
          onClick: (e) => {
            e.stopPropagation();
            $("logsModal").classList.remove("show");
            openReplay(l.name);
          },
          children: "▶ 回放"
        }
      )
    ] })
  ] });
}
function LogsList() {
  const s = useSyncExternalStore(_logsStore.subscribe, _logsStore.get, _logsStore.get);
  if (s.status === "loading") return "加载中…";
  if (s.status === "fail") return "加载失败";
  if (s.status === "empty") return /* @__PURE__ */ jsx("div", { style: { padding: 20, color: "var(--muted)" }, children: "暂无日志" });
  return s.logs.map((l) => /* @__PURE__ */ jsx(LogRow, { l }, l.name));
}
const _listEl = document.getElementById("logsList");
if (_listEl) createRoot(_listEl).render(/* @__PURE__ */ jsx(LogsList, {}));
function loadLogDir() {
  return fetch("/api/log_dir").then((r) => r.json()).then((j) => {
    if (j.ok) {
      $("logDirInput").value = j.dir || "";
      logsDirPath = j.dir || "";
    }
  }).catch(() => {
  });
}
function openLogDir() {
  fetch("/api/log_dir/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((r) => r.json()).then((j) => {
    if (j.ok) showBanner("已在资源管理器打开日志目录");
    else showBanner("打开失败：" + (j.err || ""), 6e3, true);
  }).catch((e) => showBanner("打开失败：" + e, 6e3, true));
}
async function loadLogsList() {
  _logsStore.set({ status: "loading" });
  let my = 0;
  try {
    const sortSel = $("logsSort");
    const sort = sortSel ? sortSel.value : "time_desc";
    my = _logsReq.claim();
    const r = await fetch("/api/logs?sort=" + encodeURIComponent(sort));
    const j = await r.json();
    if (!_logsReq.live(my)) return;
    logsDirPath = j.dir || "";
    if (!j.logs.length) _logsStore.set({ status: "empty", logs: [] });
    else _logsStore.set({ status: "list", logs: j.logs });
  } catch (e) {
    if (_logsReq.live(my)) _logsStore.set({ status: "fail", logs: [] });
  }
}
$("btnLogs").onclick = async () => {
  $("logsModal").classList.add("show");
  try {
    const saved = localStorage.getItem("logsSort");
    if (saved && $("logsSort")) $("logsSort").value = saved;
  } catch (e) {
  }
  await loadLogDir();
  await loadLogsList();
};
if ($("logsSort")) $("logsSort").onchange = () => {
  try {
    localStorage.setItem("logsSort", $("logsSort").value);
  } catch (e) {
  }
  loadLogsList();
};
$("logsClose").onclick = () => $("logsModal").classList.remove("show");
$("btnLogDirApply").onclick = async () => {
  const dir = $("logDirInput").value.trim();
  if (!dir) {
    showBanner("目录不能为空", 2e3);
    return;
  }
  try {
    const r = await fetch("/api/log_dir", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dir })
    });
    const j = await r.json();
    if (j.ok) {
      showBanner("日志目录已切换：" + j.dir, 3e3);
      await loadLogsList();
    } else {
      showBanner("设置失败：" + (j.err || "未知错误"), 3e3, true);
    }
  } catch (e) {
    showBanner("设置失败：" + e, 3e3, true);
  }
};
$("btnLogDirReset").onclick = async () => {
  try {
    const r = await fetch("/api/log_dir", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dir: "" })
    });
    const j = await r.json();
    if (j.ok) {
      $("logDirInput").value = j.dir;
      showBanner("已恢复默认日志目录", 2e3);
      await loadLogsList();
    }
  } catch (e) {
  }
};
$("btnLogDirOpen").onclick = openLogDir;
