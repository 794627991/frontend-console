// 转译产物：源是同目录的 topbar.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { ICO16 } from "../../core/icons.js";
import { useUi } from "../useui.js";
function TopHead({ store }) {
  const title = useUi(store, "title");
  const cwd = useUi(store, "hdrCwd");
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("span", { className: "hg-cwd lv-btn", "data-hg-cwd": true, title: "会话项目目录", children: cwd }),
    /* @__PURE__ */ jsx("span", { className: "hg-title", "data-hg-title": true, children: title })
  ] });
}
function TaskPanelBtn({ on }) {
  return /* @__PURE__ */ jsxs(
    "button",
    {
      type: "button",
      className: "hg-taskentry",
      "data-hg-team-panel": true,
      title: "任务管理：子智能体、待办任务、后台任务",
      onClick: on.teamPanel,
      children: [
        /* @__PURE__ */ jsx("span", { className: "hg-taskentry-ico", dangerouslySetInnerHTML: { __html: ICO16.users } }),
        /* @__PURE__ */ jsx("span", { className: "hg-taskentry-lbl", children: "任务管理" })
      ]
    }
  );
}
function TopState({ store }) {
  const busy = useUi(store, "busy");
  const alive = useUi(store, "alive");
  return /* @__PURE__ */ jsx("span", { className: "hg-top-state", "data-hg-state": true, children: !busy && alive ? "就绪" : "" });
}
export {
  TaskPanelBtn,
  TopHead,
  TopState
};
