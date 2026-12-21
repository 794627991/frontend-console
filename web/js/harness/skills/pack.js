// 转译产物：源是同目录的 pack.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useState } from "react";
import { useUi } from "../useui.js";
import { packView } from "./model.js";
function SkPackModal({ store, on }) {
  const pack = useUi(store, "pack");
  const busy = useUi(store, "packBusy");
  const v = packView(pack);
  const [picked, setPicked] = useState(() => v.rows.map((r) => r.name));
  const [ow, setOw] = useState(false);
  const toggle = (name, onOff) => setPicked((p) => onOff ? [...p, name] : p.filter((x) => x !== name));
  return /* @__PURE__ */ jsx("div", { className: "hg-modal-ov", onClick: (e) => {
    if (e.target === e.currentTarget) on.packCancel();
  }, children: /* @__PURE__ */ jsxs("div", { className: "hg-modal sk-pack-box", children: [
    /* @__PURE__ */ jsx("div", { className: "hg-modal-title", children: "离线包导入预览" }),
    /* @__PURE__ */ jsx("div", { className: "sk-pack-list", children: v.rows.map((r) => /* @__PURE__ */ jsxs("label", { children: [
      /* @__PURE__ */ jsx(
        "input",
        {
          type: "checkbox",
          value: r.name,
          checked: picked.includes(r.name),
          onChange: (e) => toggle(r.name, e.target.checked)
        }
      ),
      " ",
      r.name,
      r.conflict ? /* @__PURE__ */ jsx("u", { className: "sk-updtag", children: "已装·将覆盖" }) : null
    ] }, r.name)) }),
    v.anyConflict ? /* @__PURE__ */ jsx("div", { className: "sk-pack-tip", children: "勾选「覆盖已装」才会替换同名技能，否则跳过" }) : null,
    /* @__PURE__ */ jsxs("label", { className: "sk-pack-ow", children: [
      /* @__PURE__ */ jsx(
        "input",
        {
          type: "checkbox",
          "data-sk-ow": true,
          checked: ow,
          disabled: !v.anyConflict,
          onChange: (e) => setOw(e.target.checked)
        }
      ),
      " ",
      "覆盖已装技能"
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-acts", children: [
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "sk-btn",
          "data-sk-pack-cancel": true,
          onClick: () => on.packCancel(),
          children: "取消"
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "sk-btn pri",
          "data-sk-pack-go": true,
          disabled: busy,
          onClick: () => on.packGo(v.rows.filter((r) => picked.includes(r.name)).map((r) => r.name), ow),
          children: "安装所选"
        }
      )
    ] })
  ] }) });
}
export {
  SkPackModal
};
