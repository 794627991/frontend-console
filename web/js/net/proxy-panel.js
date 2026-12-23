// 转译产物：源是同目录的 proxy-panel.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { createPortal } from "react-dom";
import { pxApi, buildProxyTab } from "./proxy-panel-ctl.js";
import { uStore, pxUsageSetRange } from "./proxy-usage.js";
import { fnum, HR_CARDS, HR_NOTE } from "./proxy-pure.js";
function UsageSection() {
  const u = useSyncExternalStore(uStore.subscribe, uStore.get, uStore.get);
  const v = u.view;
  const ranges = [["hour", "当日按小时"], ["7d", "近 7 日"], ["30d", "近 30 日"]];
  return /* @__PURE__ */ jsxs("div", { className: "px-sec", children: [
    /* @__PURE__ */ jsxs("div", { className: "px-sec-title", children: [
      "用量统计",
      /* @__PURE__ */ jsxs("span", { className: "px-rank-ago", children: [
        "按模型堆叠 · 保留最近 ",
        /* @__PURE__ */ jsx("span", { "data-px-u-keep": true, children: v ? v.keep : 180 }),
        " 天"
      ] })
    ] }),
    /* @__PURE__ */ jsx("div", { style: { display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 8 }, children: /* @__PURE__ */ jsx("div", { className: "px-tabs", style: { margin: 0 }, children: ranges.map(([k, label]) => /* @__PURE__ */ jsx(
      "button",
      {
        className: "px-tab" + (u.range === k ? " px-tab-act" : ""),
        "data-px-u-range": k,
        onClick: () => pxUsageSetRange(k),
        children: label
      },
      k
    )) }) }),
    /* @__PURE__ */ jsx("div", { className: "px-stats", "data-px-u-total": true, children: v ? v.totals.map(([k, val]) => /* @__PURE__ */ jsxs("div", { className: "px-card", children: [
      /* @__PURE__ */ jsx("div", { className: "px-card-k", children: k }),
      /* @__PURE__ */ jsx("div", { className: "px-card-v", children: val })
    ] }, k)) : null }),
    /* @__PURE__ */ jsxs("div", { className: "px-sec", style: { margin: "10px 0 0" }, children: [
      /* @__PURE__ */ jsx("div", { className: "px-sec-title", "data-px-u-title": true, children: v ? v.title : "Token 用量（输入+输出）" }),
      /* @__PURE__ */ jsx("div", { className: "px-usage-chart", "data-px-u-chart": true, children: u.error ? /* @__PURE__ */ jsx("div", { className: "px-hint", children: u.error }) : v ? v.hasCols ? v.cols.map((c, i) => /* @__PURE__ */ jsx("div", { className: "px-u-col", title: c.title || void 0, children: c.empty ? /* @__PURE__ */ jsx("div", { className: "px-u-empty" }) : c.segs.map((s, j) => /* @__PURE__ */ jsx("div", { className: "px-u-seg", style: { height: s.h + "%", background: s.bg } }, j)) }, i)) : /* @__PURE__ */ jsx("div", { className: "px-hint", children: "暂无数据——代理转发请求后这里开始累积" }) : null }),
      /* @__PURE__ */ jsx("div", { className: "px-usage-x", "data-px-u-x": true, style: v && v.hasCols ? void 0 : { display: "none" }, children: v && v.hasCols ? v.xs.map((x, i) => /* @__PURE__ */ jsx("div", { className: "px-u-lb", children: x.label }, i)) : null }),
      /* @__PURE__ */ jsx("div", { className: "px-legend", "data-px-u-legend": true, children: v ? v.legend.hasData ? /* @__PURE__ */ jsxs(Fragment, { children: [
        /* @__PURE__ */ jsx("span", { className: "px-lg-item", children: "低" }),
        /* @__PURE__ */ jsx("i", { className: "px-lg-heat", style: { background: v.legend.gradient } }),
        /* @__PURE__ */ jsx("span", { className: "px-lg-item", children: "高 · 按用量着色" })
      ] }) : /* @__PURE__ */ jsx("span", { className: "px-hint", children: "暂无数据" }) : null })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "px-sec", style: { margin: "10px 0 0" }, children: [
      /* @__PURE__ */ jsx("div", { className: "px-sec-title", children: "模型明细" }),
      /* @__PURE__ */ jsx("div", { "data-px-u-table": true, children: v ? v.table.hasRows ? /* @__PURE__ */ jsx("table", { className: "px-u-table", children: /* @__PURE__ */ jsxs("tbody", { children: [
        /* @__PURE__ */ jsxs("tr", { children: [
          /* @__PURE__ */ jsx("th", { children: "模型" }),
          /* @__PURE__ */ jsx("th", { children: "请求" }),
          /* @__PURE__ */ jsx("th", { children: "输入" }),
          /* @__PURE__ */ jsx("th", { children: "输出" }),
          /* @__PURE__ */ jsx("th", { children: "合计" })
        ] }),
        v.table.rows.map((r) => /* @__PURE__ */ jsxs("tr", { children: [
          /* @__PURE__ */ jsxs("td", { children: [
            /* @__PURE__ */ jsx("i", { className: "px-lg-dot", style: { background: r.color } }),
            r.m
          ] }),
          /* @__PURE__ */ jsx("td", { children: r.req }),
          /* @__PURE__ */ jsx("td", { children: r.inT }),
          /* @__PURE__ */ jsx("td", { children: r.outT }),
          /* @__PURE__ */ jsx("td", { children: r.tot })
        ] }, r.m))
      ] }) }) : /* @__PURE__ */ jsx("div", { className: "px-hint", children: "暂无数据" }) : null })
    ] })
  ] });
}
function BiliInstallRow({ bili, busy, onInstall }) {
  const logRef = useRef(null);
  const txt = bili ? bili.log : "";
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [txt]);
  if (!bili) return null;
  return /* @__PURE__ */ jsxs("div", { id: "px-bili-inst", style: { marginTop: 6, padding: "8px 10px", border: "1px dashed var(--border)", borderRadius: 8, fontSize: 12 }, children: [
    /* @__PURE__ */ jsxs("div", { children: [
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn primary",
          style: { padding: "2px 10px", fontSize: 11, marginRight: 8 },
          disabled: !!busy,
          title: "npm install -g billion-context（机器需 Node ≥22 + 可达外网；离线时装不上属预期）",
          onClick: onInstall,
          children: "联网下载安装压缩引擎"
        }
      ),
      /* @__PURE__ */ jsx("span", { style: { color: "var(--muted)" }, children: "billion-context 未安装（压缩不可用；重试代理不受影响）" })
    ] }),
    /* @__PURE__ */ jsx(
      "div",
      {
        id: "px-bili-inst-log",
        ref: logRef,
        style: { marginTop: 4, maxHeight: 90, overflow: "auto", fontSize: 11, fontFamily: "var(--font-mono)", whiteSpace: "pre-wrap", color: "var(--muted)" },
        children: txt
      }
    )
  ] });
}
function RetryModal({ form, busy, ctl }) {
  const f = form || { attempts: "", seconds: "", backoff: false, cap: "" };
  return /* @__PURE__ */ jsx("div", { className: "modal show", id: "pxRetryModal", children: /* @__PURE__ */ jsxs("div", { className: "box", style: { maxWidth: 480 }, children: [
    /* @__PURE__ */ jsxs("div", { className: "head", children: [
      /* @__PURE__ */ jsx("strong", { children: "重试策略配置" }),
      /* @__PURE__ */ jsx("div", { className: "head-actions", children: /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", "data-rt-x": true, onClick: () => ctl.closeModal(), children: "✕" }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { style: { padding: "14px 18px 4px", display: "flex", flexDirection: "column", gap: 10, fontSize: 13 }, children: [
      /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 10 }, children: [
        /* @__PURE__ */ jsx("span", { style: { width: 110, flexShrink: 0 }, children: "重试上限次数" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "number",
            name: "px_rt_attempts",
            min: "0",
            step: "1",
            "data-rt-attempts": true,
            style: { width: 90 },
            value: f.attempts == null ? "" : f.attempts,
            onChange: (e) => ctl.setRetryField("attempts", e.target.value)
          }
        ),
        /* @__PURE__ */ jsx("span", { className: "px-hint", children: "0 = 无限重试（默认）" })
      ] }),
      /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 10 }, children: [
        /* @__PURE__ */ jsx("span", { style: { width: 110, flexShrink: 0 }, children: "最大重试时长（秒）" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "number",
            name: "px_rt_seconds",
            min: "0",
            step: "1",
            "data-rt-seconds": true,
            style: { width: 90 },
            value: f.seconds == null ? "" : f.seconds,
            onChange: (e) => ctl.setRetryField("seconds", e.target.value)
          }
        ),
        /* @__PURE__ */ jsx("span", { className: "px-hint", children: "0 = 不限时；超时即放弃并返回错误" })
      ] }),
      /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 10 }, children: [
        /* @__PURE__ */ jsx("span", { style: { width: 110, flexShrink: 0 }, children: "阶梯退避" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "checkbox",
            name: "px_rt_backoff",
            "data-rt-backoff": true,
            checked: !!f.backoff,
            onChange: (e) => ctl.setRetryField("backoff", e.target.checked)
          }
        ),
        /* @__PURE__ */ jsx("span", { className: "px-hint", children: "关 = 不逐次加长等待（固定最短间隔）" })
      ] }),
      /* @__PURE__ */ jsxs("label", { style: { display: "flex", alignItems: "center", gap: 10 }, children: [
        /* @__PURE__ */ jsx("span", { style: { width: 110, flexShrink: 0 }, children: "退避封顶（秒）" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "number",
            name: "px_rt_cap",
            min: "0.1",
            step: "0.5",
            "data-rt-cap": true,
            style: { width: 90 },
            value: f.cap == null ? "" : f.cap,
            onChange: (e) => ctl.setRetryField("cap", e.target.value)
          }
        ),
        /* @__PURE__ */ jsx("span", { className: "px-hint", children: "单次等待上限，实际带随机抖动" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "px-hint", style: { marginTop: 4 }, children: "保存即写 retry_config.json 并热更正在运行的代理，无需重启。命中上限后该请求以最后一次错误返回给客户端。" })
    ] }),
    /* @__PURE__ */ jsxs("div", { style: { display: "flex", gap: 10, justifyContent: "flex-end", padding: "12px 18px 16px" }, children: [
      /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-rt-cancel": true, onClick: () => ctl.closeModal(), children: "取消" }),
      /* @__PURE__ */ jsx("button", { className: "btn primary", "data-rt-save": true, disabled: !!busy, onClick: () => ctl.saveRetry(form || f), children: "保存" })
    ] })
  ] }) });
}
function HrModal({ form, busy, ctl }) {
  return /* @__PURE__ */ jsx("div", { className: "modal show", id: "pxHrModal", children: /* @__PURE__ */ jsxs("div", { className: "box", style: { maxWidth: 600 }, children: [
    /* @__PURE__ */ jsxs("div", { className: "head", children: [
      /* @__PURE__ */ jsx("strong", { children: "billion-context 压缩配置" }),
      /* @__PURE__ */ jsx("div", { className: "head-actions", children: /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", "data-hr-x": true, onClick: () => ctl.closeModal(), children: "✕" }) })
    ] }),
    /* @__PURE__ */ jsxs("div", { style: { padding: "14px 18px 4px" }, children: [
      /* @__PURE__ */ jsx("div", { "data-hr-warn": true, children: form.hasHr ? null : /* @__PURE__ */ jsx("div", { style: { color: "var(--neon-orange)", fontSize: 12, marginBottom: 8 }, children: " 未检测到 billion-context（需 Node ≥22 + npm install -g billion-context），压缩不可用；重启工具可再试" }) }),
      /* @__PURE__ */ jsx("div", { style: { display: "flex", flexDirection: "column", gap: 6 }, children: HR_CARDS.map(([k, t, sub, d]) => {
        const dis = (form.cards || []).some((c) => c.k === k && c.dis);
        return /* @__PURE__ */ jsxs("label", { className: "px-hr-card" + (dis ? " px-dis" : ""), "data-hr-card": k, children: [
          /* @__PURE__ */ jsx(
            "input",
            {
              type: "radio",
              name: "pxhrmode",
              value: k,
              checked: form.mode === k,
              disabled: !!dis,
              onChange: () => ctl.pickHr(k)
            }
          ),
          /* @__PURE__ */ jsx("span", { className: "px-hr-card-t", children: t }),
          /* @__PURE__ */ jsx("span", { className: "px-hr-card-sub", children: sub }),
          /* @__PURE__ */ jsx("span", { className: "px-hr-card-d", children: d })
        ] }, k);
      }) }),
      /* @__PURE__ */ jsx("div", { className: "px-hint", style: { margin: "10px 0 0" }, children: HR_NOTE })
    ] }),
    /* @__PURE__ */ jsxs("div", { style: { display: "flex", gap: 10, justifyContent: "flex-end", padding: "12px 18px 16px" }, children: [
      /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-hr-cancel": true, onClick: () => ctl.closeModal(), children: "取消" }),
      /* @__PURE__ */ jsx("button", { className: "btn primary", "data-hr-apply": true, disabled: !!busy, onClick: () => ctl.applyHr(form.mode), children: "应用" })
    ] })
  ] }) });
}
function ProxyPane({ conn }) {
  const store = conn._pxStore;
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const ctl = conn._pxCtl;
  const rv = st.routes;
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "editor", children: [
      /* @__PURE__ */ jsxs("div", { className: "log-viewer-toolbar", children: [
        /* @__PURE__ */ jsx("span", { className: st.badgeCls, "data-px-status-badge": true, children: st.status }),
        /* @__PURE__ */ jsx("span", { style: { flex: 1 } }),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-px-toggle": true, disabled: !!st.busy, onClick: () => ctl.toggle(), children: st.running ? "■ 停止代理" : "▶ 启动代理" }),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-px-mode": "proxy", title: "终端里的 claude 经重试代理转发到上游（界面显示的始终是上游地址）", onClick: () => ctl.setMode("proxy"), children: "切换为代理模式" }),
        /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-px-mode": "direct", title: "终端里的 claude 不经重试代理，直连上游", onClick: () => ctl.setMode("direct"), children: "切换为直连模式" })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "px-body", "data-px-page": "main", children: [
        /* @__PURE__ */ jsx(
          "div",
          {
            className: "px-msg",
            "data-px-msg": true,
            "data-keep": st.msgKeep ? "1" : void 0,
            "data-keep-until": st.msgKeep ? String(st.msgKeepUntil) : void 0,
            style: { color: st.msg.bad ? "var(--danger,#ff5468)" : "var(--muted)", display: st.msg.text ? "" : "none" },
            children: st.msg.text
          }
        ),
        /* @__PURE__ */ jsx("div", { className: "px-stats", "data-px-stats": true, children: st.stats === null ? /* @__PURE__ */ jsx("div", { className: "px-hint", style: { gridColumn: "1/-1", padding: "10px 0" }, children: "代理未运行，无统计数据" }) : st.stats.map(([k, v]) => /* @__PURE__ */ jsxs("div", { className: "px-card", children: [
          /* @__PURE__ */ jsx("div", { className: "px-card-k", children: k }),
          /* @__PURE__ */ jsx("div", { className: "px-card-v", children: v })
        ] }, k)) }),
        /* @__PURE__ */ jsxs("div", { className: "px-sec", "data-px-routes-sec": true, hidden: !rv || rv.secHidden, children: [
          /* @__PURE__ */ jsxs("div", { className: "px-sec-title", children: [
            /* @__PURE__ */ jsx("span", { "data-px-routes-title": true, children: rv ? rv.title : "上游地址" }),
            /* @__PURE__ */ jsx("span", { className: "px-rank-ago", "data-px-routes-state": true, style: { marginLeft: 8 }, title: rv ? rv.state.title : "", children: rv ? rv.state.text : "" })
          ] }),
          /* @__PURE__ */ jsx("div", { className: "px-hint", "data-px-routes": true, children: rv && !rv.secHidden ? /* @__PURE__ */ jsxs(Fragment, { children: [
            /* @__PURE__ */ jsx("table", { className: "px-up-table", children: /* @__PURE__ */ jsx("tbody", { children: rv.rows.map((r, i) => /* @__PURE__ */ jsxs("tr", { children: [
              rv.named ? /* @__PURE__ */ jsxs("td", { className: "px-up-name", children: [
                r.name,
                r.active ? /* @__PURE__ */ jsx("i", { children: "默认" }) : null
              ] }) : null,
              /* @__PURE__ */ jsx("td", { className: "px-up-url", children: r.url || "地址读不到" }),
              rv.counted ? /* @__PURE__ */ jsx("td", { className: "px-up-n", children: r.n === null ? "" : fnum(r.n) + " 次" }) : null
            ] }, i)) }) }),
            /* @__PURE__ */ jsx("div", { className: "px-hint px-up-note", children: rv.note })
          ] }) : null })
        ] }),
        /* @__PURE__ */ jsxs("div", { className: "px-sec", children: [
          /* @__PURE__ */ jsx("div", { className: "px-sec-title", children: "最近请求" }),
          /* @__PURE__ */ jsx("div", { className: "px-hist", "data-px-hist": true, children: st.hist.length ? st.hist.map((r, i) => /* @__PURE__ */ jsxs("div", { className: "px-hrow" + (r.bad ? " px-hrow-bad" : ""), title: r.brief, children: [
            /* @__PURE__ */ jsx("span", { className: "px-h-t", children: r.t }),
            /* @__PURE__ */ jsx("span", { className: "px-h-m", children: r.model }),
            /* @__PURE__ */ jsx("span", { className: "px-h-b", children: r.brief }),
            /* @__PURE__ */ jsx("span", { className: "px-h-i", children: r.inTxt }),
            /* @__PURE__ */ jsx("span", { className: "px-h-o", children: r.outTxt }),
            /* @__PURE__ */ jsx("span", { className: "px-h-e", children: r.elapsedTxt })
          ] }, i)) : /* @__PURE__ */ jsx("div", { className: "px-hint", children: st.histSnap === -1 ? "代理未运行" : st.histSnap ? "暂无请求" : "代理启动后这里显示每个请求的模型/tokens/耗时（429 重试过的标红）" }) })
        ] }),
        /* @__PURE__ */ jsxs("div", { className: "px-sec", children: [
          /* @__PURE__ */ jsx("div", { className: "px-sec-title", children: "billion-context 压缩" }),
          /* @__PURE__ */ jsxs("div", { style: { display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: 8 }, children: [
            /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-px-hr-cfg": true, style: { minWidth: 170 }, title: st.hrCfg.title, onClick: () => ctl.openHr(), children: st.hrCfg.text }),
            /* @__PURE__ */ jsx("span", { className: "px-hr-stats", "data-px-hr-stats": true, style: { fontFamily: "var(--font-mono)", fontSize: 12, color: st.hrStats.color }, children: st.hrStats.text }),
            /* @__PURE__ */ jsx(BiliInstallRow, { bili: st.bili, busy: st.biliBusy, onInstall: () => ctl.installBili() })
          ] }),
          /* @__PURE__ */ jsx("div", { className: "px-hint", children: "点「压缩模式」选择策略并立即生效：停旧实例 → 拉起 billion-context → 就绪自动切 base_url（期间走重试代理不断会话）。失败自动回退关闭压缩。模型驱动分层压缩（可逆，decompress 可恢复原文）；签名 thinking 块逐字节透传不可压缩，收益主要来自子代理与工具输出。需 Node ≥22 + npm install -g billion-context。压缩引擎 github.com/ranxianglei/billion-context（MIT，按条款署名）。" })
        ] }),
        /* @__PURE__ */ jsxs("div", { className: "px-sec", children: [
          /* @__PURE__ */ jsx("div", { className: "px-sec-title", children: "重试策略" }),
          /* @__PURE__ */ jsx("div", { style: { display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: 8 }, children: /* @__PURE__ */ jsx("button", { className: "lv-btn", "data-px-retry-cfg": true, style: { minWidth: 170 }, title: st.retryCfg.title, onClick: () => ctl.openRetry(), children: st.retryCfg.text }) }),
          /* @__PURE__ */ jsx("div", { className: "px-hint", children: "429/5xx/网络异常自动重试（阶梯退避 1s→封顶，带抖动）。点「重试配置」编辑上限次数/最大时长/退避开关/退避封顶，保存即热生效——正在运行的代理立即应用，无需重启。默认无限重试（0=无限）。" })
        ] }),
        /* @__PURE__ */ jsx(UsageSection, {})
      ] })
    ] }),
    st.modal === "retry" ? createPortal(/* @__PURE__ */ jsx(RetryModal, { form: st.retryForm, busy: st.retryBusy, ctl }), document.body) : null,
    st.modal === "hr" && st.hrForm ? createPortal(/* @__PURE__ */ jsx(HrModal, { form: st.hrForm, busy: st.hrBusy, ctl }), document.body) : null
  ] });
}
function mountProxyPane(conn) {
  const root = createRoot(conn.wrap);
  flushSync(() => root.render(/* @__PURE__ */ jsx(ProxyPane, { conn })));
  return root;
}
pxApi.mountPane = mountProxyPane;
export {
  HrModal,
  ProxyPane,
  RetryModal,
  buildProxyTab,
  mountProxyPane
};
