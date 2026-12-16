// 转译产物：源是同目录的 card.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { jsx, jsxs } from "react/jsx-runtime";
import { useLayoutEffect, useRef, useState } from "react";
import { useUi } from "../useui.js";
import { EMPTY_DRAFT, askReady, doneView, hintText, optionTexts } from "./model.js";
const NO_DRAFTS = {};
function AskOption({ qi, oi, o, multi, picked, locked, onPick }) {
  const { label, desc } = optionTexts(o);
  return /* @__PURE__ */ jsxs(
    "button",
    {
      type: "button",
      className: "h-ask-opt" + (picked ? " on" : ""),
      "data-hg-ask-opt": qi,
      "data-hg-ask-label": label,
      "data-hg-ask-multi": multi ? "1" : "",
      disabled: locked,
      onClick: () => onPick(qi, label),
      children: [
        /* @__PURE__ */ jsx("span", { className: "h-ask-num", children: oi + 1 }),
        /* @__PURE__ */ jsxs("span", { className: "h-ask-opt-txt", children: [
          /* @__PURE__ */ jsx("b", { children: label }),
          desc ? /* @__PURE__ */ jsx("span", { className: "h-ask-desc", children: desc }) : null
        ] })
      ]
    }
  );
}
function Xopt({ withNum, text }) {
  return /* @__PURE__ */ jsxs("div", { className: "h-ask-opt hg-ask-xopt on", title: "用户的补充说明（已随作答提交）", children: [
    withNum ? /* @__PURE__ */ jsx("span", { className: "h-ask-num", children: "✎" }) : /* @__PURE__ */ jsx("span", { className: "h-ask-radio" }),
    /* @__PURE__ */ jsx("span", { className: "h-ask-opt-txt", children: /* @__PURE__ */ jsxs("b", { children: [
      /* @__PURE__ */ jsx("span", { className: "hg-ask-xbadge", children: "补充说明" }),
      text
    ] }) })
  ] });
}
function AskQuestion({ q, qi, page, pages, draft, picked, extraShown, finished, act }) {
  const paged = pages > 1;
  const multi = !!q.multiSelect;
  const opts = q.options || [];
  const sel = (draft.sel || {})[qi] || [];
  const isOn = (o) => (finished ? picked : sel).indexOf(optionTexts(o).label) >= 0;
  return /* @__PURE__ */ jsxs("div", { className: "h-ask-q" + (paged ? " h-ask-page" : "") + (paged && qi === page ? " cur" : ""), children: [
    /* @__PURE__ */ jsxs("div", { className: "h-ask-head", children: [
      /* @__PURE__ */ jsx("span", { className: "h-ask-badge", children: q.header || "请选择" }),
      /* @__PURE__ */ jsx("span", { className: "h-ask-title", children: q.question || "" }),
      multi ? /* @__PURE__ */ jsx("span", { className: "h-ask-multi", children: "可多选" }) : null,
      paged ? /* @__PURE__ */ jsxs("span", { className: "h-ask-pgr", children: [
        /* @__PURE__ */ jsx(
          "button",
          {
            type: "button",
            className: "h-ask-pgv",
            "data-hg-pg": "-1",
            title: "上一题",
            disabled: page === 0,
            onClick: () => act.askPage(-1),
            children: "‹"
          }
        ),
        /* @__PURE__ */ jsxs("span", { className: "h-ask-pgn", children: [
          page + 1,
          "/",
          pages
        ] }),
        /* @__PURE__ */ jsx(
          "button",
          {
            type: "button",
            className: "h-ask-pgv",
            "data-hg-pg": "1",
            title: "下一题",
            disabled: page === pages - 1,
            onClick: () => act.askPage(1),
            children: "›"
          }
        )
      ] }) : null
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "h-ask-opts", children: [
      opts.map((o, oi) => /* @__PURE__ */ jsx(
        AskOption,
        {
          qi,
          oi,
          o,
          multi,
          picked: isOn(o),
          locked: finished,
          onPick: act.askPick
        },
        oi
      )),
      finished && extraShown ? /* @__PURE__ */ jsx(Xopt, { withNum: opts.length > 0, text: extraShown }) : null
    ] }),
    finished ? null : /* @__PURE__ */ jsx("div", { className: "h-ask-extra", children: /* @__PURE__ */ jsx(
      "input",
      {
        className: "h-ask-x",
        type: "search",
        "data-hg-askx": qi,
        spellcheck: "false",
        autoComplete: "off",
        "aria-autocomplete": "none",
        placeholder: "输入你的回答…",
        title: "回车提交",
        value: (draft.extra || {})[qi] || "",
        onChange: (e) => act.askExtra(qi, e.target.value),
        onKeyDown: (e) => {
          if (e.key !== "Enter" || e.nativeEvent.isComposing || !act.ready) return;
          e.preventDefault();
          act.askSubmit(false);
        }
      }
    ) })
  ] });
}
function AskCard({ card, draft, on }) {
  const { questions } = card;
  const finished = card.done;
  const going = card.done || card.leaving;
  const page = draft.page || 0;
  const ready = askReady(questions, draft);
  const view = finished ? doneView(questions, card) : null;
  const root = useRef(null);
  const [closing, setClosing] = useState(false);
  useLayoutEffect(() => {
    if (!going || closing) return;
    const el = root.current;
    if (el) {
      el.style.maxHeight = el.offsetHeight + "px";
      void el.offsetWidth;
    }
    setClosing(true);
  }, [going, closing]);
  const act = {
    askPick: (qi, label) => on.askPick(card.reqId, qi, label),
    askPage: (delta) => on.askPage(card.reqId, delta),
    askExtra: (qi, text) => on.askExtra(card.reqId, qi, text),
    askSubmit: (ignore) => on.askSubmit(card.reqId, ignore),
    ready
  };
  return /* @__PURE__ */ jsxs("div", { className: "h-ask h-ask-dock" + (closing ? " done hg-out" : ""), "data-hg-ask": card.reqId, "data-hg-page": page, ref: root, children: [
    questions.map((q, qi) => /* @__PURE__ */ jsx(
      AskQuestion,
      {
        q,
        qi,
        page,
        pages: questions.length,
        draft,
        finished,
        picked: view ? view[qi].chosen : null,
        extraShown: view ? view[qi].extra : "",
        act
      },
      qi
    )),
    finished ? /* @__PURE__ */ jsx("div", { className: "h-ask-foot", children: /* @__PURE__ */ jsx("span", { className: "h-ask-done", children: "✓ 已提交" }) }) : /* @__PURE__ */ jsxs("div", { className: "h-ask-foot", children: [
      /* @__PURE__ */ jsx("span", { className: "h-ask-hint", children: hintText(questions, draft) }),
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "h-ask-ignore",
          "data-hg-ask-send": card.reqId,
          disabled: card.submitting,
          onClick: () => act.askSubmit(true),
          children: "忽略"
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "h-ask-submit",
          "data-hg-ask-send": card.reqId,
          disabled: !ready || card.submitting,
          onClick: () => act.askSubmit(false),
          children: card.submitting ? "提交中…" : "提交"
        }
      )
    ] })
  ] });
}
function AskDock({ store, on }) {
  const cards = useUi(store, "askCards");
  const sid = useUi(store, "sid");
  const drafts = useUi(store, "askDrafts");
  if (!cards.length) return null;
  const mine = drafts[sid] || NO_DRAFTS;
  return /* @__PURE__ */ jsx("div", { className: "hg-ask-dock", "data-hg-askdock": true, children: cards.map((card) => /* @__PURE__ */ jsx(AskCard, { card, draft: mine[card.reqId] || EMPTY_DRAFT, on }, card.reqId + ":" + card.seq)) });
}
export {
  AskDock
};
