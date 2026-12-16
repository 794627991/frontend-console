// 转译产物：源是同目录的 queue.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ICO } from "../../core/icons.js";
import { dragable } from "../../core/drag.js";
import { useUi } from "../useui.js";
import { dropTarget, queueKey, queueSig, queueText } from "./model.js";
const EMPTY = [];
const PENCIL = { __html: ICO.pencil }, TRASH = { __html: ICO.trash };
function useQueueDrag(on, barRef, sigRef) {
  const [drag, setDragState] = useState(null);
  const cur = useRef(null);
  const setDrag = useCallback((d) => {
    cur.current = d;
    setDragState(d);
  }, []);
  const bind = useCallback((grip) => dragable(grip, {
    axis: "y",
    cursor: "grabbing",
    start() {
      const bar = barRef.current;
      setDrag({ i: +grip.dataset.i, target: null, after: false, sig: sigRef.current });
    },
    move(e) {
      const bar = barRef.current, d = cur.current;
      if (!bar || !d) return;
      const hit = dropTarget(Array.from(bar.querySelectorAll(".hg-q-item"), (el) => el.getBoundingClientRect()), e.clientY);
      if (hit.target === d.target && hit.after === d.after) return;
      setDrag(Object.assign({}, d, hit));
    },
    end(e, moved, reason) {
      const d = cur.current;
      setDrag(null);
      if (d && moved && reason === "up" && d.target != null && d.sig === sigRef.current) on.queueReorder(d.i, d.target);
    }
  }), [on, barRef, sigRef]);
  return { drag, bind };
}
function QueueItem({ it, i, bind, onAct, dragging, drop }) {
  const grip = useRef(null);
  useEffect(() => bind(grip.current), [bind]);
  const t = queueText(it);
  return /* @__PURE__ */ jsxs("div", { className: "hg-q-item" + (dragging ? " dragging" : "") + (drop ? " " + drop : ""), "data-i": i, title: it.text || "", children: [
    /* @__PURE__ */ jsx("span", { className: "hg-q-grip", "data-i": i, ref: grip, title: "拖动排序（按住抓手上下拖）", children: "⠿" }),
    /* @__PURE__ */ jsx("span", { className: "hg-q-text", children: t || "（空）" }),
    /* @__PURE__ */ jsx("button", { className: "hg-q-act", "data-qact": "now", "data-i": i, title: "中断当前回复，立即发送这条", onClick: () => onAct("now", i), children: "↑ 立即" }),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-q-act",
        "data-qact": "edit",
        "data-i": i,
        title: "放回输入框编辑",
        onClick: () => onAct("edit", i),
        dangerouslySetInnerHTML: PENCIL
      }
    ),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-q-act",
        "data-qact": "del",
        "data-i": i,
        title: "丢弃",
        onClick: () => onAct("del", i),
        dangerouslySetInnerHTML: TRASH
      }
    )
  ] });
}
function QueueBar({ store, on }) {
  const queues = useUi(store, "queues");
  const sid = useUi(store, "sid");
  const list = queues[queueKey(sid)] || EMPTY;
  const barRef = useRef(null);
  const seen = useRef(list.length);
  const sig = useRef(queueSig(list));
  const { drag, bind } = useQueueDrag(on, barRef, sig);
  useLayoutEffect(() => {
    const changed = seen.current !== list.length;
    seen.current = list.length;
    sig.current = queueSig(list);
    on.queuePad(barRef.current, changed);
  }, [list, on]);
  if (!list.length) return null;
  return /* @__PURE__ */ jsx("div", { className: "hg-queue", "data-hg-queue": true, ref: barRef, children: list.map((it, i) => /* @__PURE__ */ jsx(
    QueueItem,
    {
      it,
      i,
      bind,
      onAct: on.queueAct,
      dragging: !!(drag && drag.i === i),
      drop: drag && drag.target === i ? drag.after ? "drop-after" : "drop-before" : ""
    },
    it.id || "#" + i
  )) });
}
export {
  QueueBar
};
