// 转译产物：源是同目录的 detail.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { ICO16 } from "../../core/icons.js";
import { useMemo } from "react";
import { useUi } from "../useui.js";
import { detailView, detailBody } from "./model.js";
import { SkIco } from "./ico.js";
function SkDetail({ store, on }) {
  const det = useUi(store, "det");
  const detWait = useUi(store, "detWait");
  const detErr = useUi(store, "detErr");
  const detZh = useUi(store, "detZh");
  const zhBusy = useUi(store, "zhBusy");
  const instKeys = useUi(store, "instKeys");
  const inst = useUi(store, "inst");
  const body = det ? detailBody(det, detZh) : "";
  const html = useMemo(() => body ? on.md(body) : "", [body, on]);
  if (detErr) return /* @__PURE__ */ jsx("div", { className: "sk-empty", children: detErr });
  if (!det) return /* @__PURE__ */ jsx("div", { className: "sk-empty", children: detWait || "" });
  const v = detailView(det, detZh, zhBusy, instKeys, (inst || []).some((s) => s.name === det.name));
  const gloss = v.glossRows.length ? /* @__PURE__ */ jsxs("div", { className: "sk-gloss", children: [
    /* @__PURE__ */ jsx("b", { children: "术语对照" }),
    v.glossRows.map((g, i) => /* @__PURE__ */ jsxs("span", { children: [
      g.k,
      " → ",
      g.v
    ] }, i))
  ] }) : null;
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsxs("div", { className: "sk-sec sk-det-h", children: [
      /* @__PURE__ */ jsx(SkIco, { v: v.ico }),
      /* @__PURE__ */ jsxs("div", { className: "sk-card-m", children: [
        /* @__PURE__ */ jsxs("div", { className: "sk-card-n", children: [
          /* @__PURE__ */ jsx("b", { children: v.name }),
          v.off ? /* @__PURE__ */ jsx("u", { className: "sk-offtag", children: "已禁用" }) : null
        ] }),
        /* @__PURE__ */ jsx("div", { className: "sk-card-d", children: v.desc }),
        /* @__PURE__ */ jsxs("div", { className: "sk-card-f", children: [
          /* @__PURE__ */ jsx("span", { children: v.foot }),
          v.installs !== null ? /* @__PURE__ */ jsxs("span", { children: [
            /* @__PURE__ */ jsx(
              "span",
              {
                style: { verticalAlign: "-2.5px" },
                dangerouslySetInnerHTML: { __html: ICO16.download }
              }
            ),
            " ",
            v.installs
          ] }) : null
        ] })
      ] }),
      v.trend ? /* @__PURE__ */ jsxs("div", { className: "sk-trend", children: [
        /* @__PURE__ */ jsx("b", { children: "周安装趋势" }),
        /* @__PURE__ */ jsx("span", { className: "sk-trend-bars", children: v.trend.bars.map((b, i) => /* @__PURE__ */ jsx("i", { style: { height: b.h + "px" }, title: b.title }, i)) }),
        /* @__PURE__ */ jsx("span", { className: "sk-trend-num", children: v.trend.num })
      ] }) : null,
      /* @__PURE__ */ jsx("span", { className: "sk-ops", children: v.ops.map((o, i) => /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "sk-btn sm" + (o.pri ? " pri" : "") + (o.danger ? " danger" : ""),
          ...o.attrs || {},
          disabled: o.busy || void 0,
          onClick: () => o.act === "zh" ? on.detailZh() : o.act === "uninstall" ? on.uninstall(o.name) : on.doInstall(),
          children: o.label
        },
        i
      )) })
    ] }),
    v.review ? /* @__PURE__ */ jsxs("div", { className: "sk-review", children: [
      /* @__PURE__ */ jsx("b", { children: v.reviewTitle }),
      gloss
    ] }) : null,
    /* @__PURE__ */ jsx("div", { className: "sk-md", dangerouslySetInnerHTML: { __html: html } })
  ] });
}
export {
  SkDetail
};
