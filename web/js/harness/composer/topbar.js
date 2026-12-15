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
function TeamTabs({ store, on }) {
  const tabs = useUi(store, "teamTabs");
  if (!tabs || !tabs.length) return null;
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    tabs.map((x) => /* @__PURE__ */ jsxs(
      "button",
      {
        className: "hg-mtab" + (x.lead ? " lead" : "") + (x.on ? " on" : ""),
        "data-hg-mtab": x.sid,
        title: x.lead ? "负责人的会话：" + (x.tip || "") : "团队成员的会话：" + x.label,
        onClick: () => {
          if (!x.on) on.teamPick(x.sid);
        },
        children: [
          /* @__PURE__ */ jsx("span", { className: "hg-mtab-dot" + (x.dot ? " " + x.dot : "") }),
          /* @__PURE__ */ jsx("span", { className: "hg-mtab-lbl", children: x.label })
        ]
      },
      x.sid
    )),
    /* @__PURE__ */ jsxs(
      "button",
      {
        className: "hg-mtab hg-mtab-panel",
        "data-hg-team-panel": true,
        title: "任务管理：成员、共享任务板、后台任务（任务板只读，成员可中断）",
        onClick: on.teamPanel,
        children: [
          /* @__PURE__ */ jsx("span", { className: "hg-mtab-ico", dangerouslySetInnerHTML: { __html: ICO16.users } }),
          /* @__PURE__ */ jsx("span", { className: "hg-mtab-lbl", children: "任务管理" })
        ]
      }
    )
  ] });
}
function TopState({ store }) {
  const busy = useUi(store, "busy");
  const alive = useUi(store, "alive");
  return /* @__PURE__ */ jsx("span", { className: "hg-top-state", "data-hg-state": true, children: !busy && alive ? "就绪" : "" });
}
export {
  TeamTabs,
  TopHead,
  TopState
};
