// 转译产物：源是同目录的 vcs-view.jsx，别手改；改了源跑 node tools/web-build/build.mjs
import { Fragment, jsx, jsxs } from "react/jsx-runtime";
import { useMemo, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { ICO16 } from "../core/icons.js";
import { dlgStore, cfmStore, vcsApi } from "./vcs-state.js";
import { VCS_ST_CLS, VCS_ST_TXT, vcsChgText, vcsGroupFiles, vcsRemoteChipInfo } from "./vcs-pure.js";
vcsApi.flush = (fn) => flushSync(fn);
function useHtml(html) {
  return useMemo(() => ({ __html: html || "" }), [html]);
}
function Icon({ h }) {
  const d = useHtml(h);
  return /* @__PURE__ */ jsx("span", { style: { display: "inline-flex", verticalAlign: "-2.5px" }, dangerouslySetInnerHTML: d });
}
function RootRow({ st, ctl }) {
  const roots = st.roots;
  const has = !!(roots && roots.length);
  return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rootrow", children: [
    /* @__PURE__ */ jsx("span", { className: "hg-vcs-roott", children: "工程" }),
    /* @__PURE__ */ jsx(
      "select",
      {
        name: "hg_vcs_root",
        className: "hg-vcs-root",
        value: st.root,
        onChange: (e) => ctl.switchRoot(e.target.value),
        children: has ? roots.map((r) => /* @__PURE__ */ jsx("option", { value: r, children: r }, r)) : /* @__PURE__ */ jsx("option", { value: "", children: roots ? "（文件树为空）" : "加载中…" })
      }
    ),
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "btn ghost icon-btn",
        name: "hg_vcs_refresh",
        title: "刷新状态",
        style: { flexShrink: 0 },
        onClick: () => ctl.refresh(),
        children: "⟳"
      }
    )
  ] });
}
function Head({ D, chgBusy, ctl }) {
  if (D.err && D.vcs) {
    return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-head", children: [
      /* @__PURE__ */ jsx("span", { className: "hg-vcs-badge", children: D.vcs }),
      /* @__PURE__ */ jsx("span", { className: "hg-vcs-warn", children: D.err })
    ] });
  }
  if (!D.vcs) {
    return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-head", children: [
      /* @__PURE__ */ jsx("span", { className: "hg-vcs-badge none", children: "非版本控制目录" }),
      /* @__PURE__ */ jsx("span", { className: "hg-vcs-warn", children: "当前工程目录没有 .git / .svn 标记。" })
    ] });
  }
  if (!D.tool) {
    return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-head", children: [
      /* @__PURE__ */ jsx("span", { className: "hg-vcs-badge", children: D.vcs }),
      /* @__PURE__ */ jsxs("span", { className: "hg-vcs-warn", children: [
        D.vcs,
        " 客户端未安装——安装 ",
        D.vcs,
        " 命令行并重启工具后可用（查看不受影响的数据以缓存为准）。"
      ] })
    ] });
  }
  const rev = D.rev ? " · " + D.rev : "";
  const ab = D.vcs === "git" && (D.ahead || D.behind) ? ` · ↑${D.ahead || 0} ↓${D.behind || 0}` : "";
  const chip = vcsRemoteChipInfo(D);
  return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-head", children: [
    /* @__PURE__ */ jsx("span", { className: "hg-vcs-badge " + (D.vcs || ""), children: D.vcs }),
    /* @__PURE__ */ jsxs(
      "button",
      {
        className: "hg-vcs-branch hg-vcs-branchbtn",
        name: "hg_vcs_branch",
        title: D.vcs === "git" ? "点击切换 / 管理分支" : "svn 无分支概念",
        onClick: (e) => {
          e.stopPropagation();
          ctl.branch();
        },
        children: [
          "⎇ ",
          D.branch || "(游离 HEAD)",
          rev,
          ab
        ]
      }
    ),
    /* @__PURE__ */ jsx("span", { className: "hg-vcs-count", children: vcsChgText(D, chgBusy) }),
    chip ? /* @__PURE__ */ jsx(
      "button",
      {
        className: "hg-vcs-rmchip" + (chip.cls ? " " + chip.cls : ""),
        name: "hg_vcs_remote",
        title: chip.title,
        onClick: (e) => {
          e.stopPropagation();
          ctl.remote();
        },
        children: chip.label
      }
    ) : null
  ] });
}
function Acts({ D, busy, nSel, ctl }) {
  const canOp = !!(D.tool && !busy);
  const git = D.vcs === "git";
  return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-acts", children: [
    /* @__PURE__ */ jsxs("button", { className: "btn ghost", name: "hg_vcs_commit", disabled: !(canOp && nSel), onClick: () => ctl.commit(), children: [
      "☑ 提交（",
      nSel,
      "）"
    ] }),
    /* @__PURE__ */ jsxs("button", { className: "btn ghost", name: "hg_vcs_update", disabled: !canOp, onClick: () => ctl.update(), children: [
      "⇩ ",
      git ? "Pull" : "Update"
    ] }),
    git ? /* @__PURE__ */ jsx("button", { className: "btn ghost", name: "hg_vcs_push", disabled: !canOp, title: "推送到远端（不自动执行）", onClick: () => ctl.push(), children: "⇧ Push" }) : null,
    git ? /* @__PURE__ */ jsx("button", { className: "btn ghost", name: "hg_vcs_unstage", disabled: !(canOp && nSel), title: "把勾选文件移出暂存区（相当于 git restore --staged）", onClick: () => ctl.unstage(), children: "撤销暂存" }) : null,
    /* @__PURE__ */ jsx(
      "button",
      {
        className: "btn ghost hg-vcs-danger",
        name: "hg_vcs_discard",
        disabled: !(canOp && nSel),
        title: git ? "丢弃勾选文件的工作区改动（不可逆，会先自动快照）" : "revert 勾选文件（不可逆，会先自动快照）",
        onClick: () => ctl.discard(),
        children: "丢弃改动"
      }
    ),
    git ? /* @__PURE__ */ jsx("button", { className: "btn ghost", name: "hg_vcs_stash", disabled: !canOp, title: "暂存管理（stash 列表 / 存入 / 取出）", onClick: () => ctl.stash(), children: "Stash" }) : null,
    git ? /* @__PURE__ */ jsx("button", { className: "btn ghost", name: "hg_vcs_fetch", disabled: !canOp, title: "只取远端更新不合并，先看清再决定", onClick: () => ctl.fetch(), children: "Fetch" }) : null,
    git ? /* @__PURE__ */ jsx("button", { className: "btn ghost", name: "hg_vcs_tags", disabled: !canOp, title: "标签管理（创建 / 删除）", onClick: () => ctl.tags(), children: "标签" }) : null,
    /* @__PURE__ */ jsx("span", { className: "hg-vcs-hint", children: "勾选后提交；点行看改动" })
  ] });
}
function FileRow({ f, i, selected, ctl }) {
  const cls = VCS_ST_CLS[f.st] || "m";
  return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-frow", "data-i": i, onClick: (e) => {
    if (e.target.closest("input") || e.target.closest("button")) return;
    ctl.fileClick(f);
  }, children: [
    /* @__PURE__ */ jsx("span", { className: "hg-vcs-st " + cls, title: VCS_ST_TXT[f.st] || f.st, children: f.st }),
    /* @__PURE__ */ jsx(
      "input",
      {
        type: "checkbox",
        name: "hg_vcs_f",
        className: "hg-vcs-ck",
        "data-rel": f.rel,
        checked: selected,
        title: "勾选纳入提交",
        onChange: (e) => ctl.toggleFile(f.rel, e.target.checked)
      }
    ),
    /* @__PURE__ */ jsxs("span", { className: "hg-vcs-fpath", title: f.path, children: [
      f.st === "R" && f.old_rel ? /* @__PURE__ */ jsxs("span", { className: "hg-vcs-ren", children: [
        f.old_rel,
        " →"
      ] }) : null,
      f.rel
    ] }),
    f.st === "?" ? /* @__PURE__ */ jsx(
      "button",
      {
        className: "btn ghost icon-btn",
        name: "hg_vcs_addone",
        "data-rel": f.rel,
        title: "svn add / git add 纳入版本控制",
        style: { flexShrink: 0 },
        onClick: (e) => {
          e.stopPropagation();
          ctl.addOne(f.rel);
        },
        children: "＋"
      }
    ) : null
  ] });
}
function FilesBlock({ st, ctl }) {
  const D = st.data;
  const g = vcsGroupFiles(D, st.showUnv);
  const sel = st.selSet;
  const row = ([f, i]) => /* @__PURE__ */ jsx(FileRow, { f, i, selected: !!(sel && sel.has(f.rel)), ctl }, i);
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    g.coreN ? /* @__PURE__ */ jsx("div", { className: "hg-vcs-files", children: g.core.map(row) }) : null,
    g.coreN && D.truncated ? /* @__PURE__ */ jsxs("div", { className: "hg-vcs-more", children: [
      "还有 ",
      D.truncated,
      " 个实质改动未显示（用命令行查看）"
    ] }) : null,
    g.coreN && D.changes_timeout && D.changes_shallow ? /* @__PURE__ */ jsx("div", { className: "hg-vcs-more", children: "以上为顶层扫描结果（全树扫描未完成，完整改动请用命令行 svn status 查看或点 ⟳ 重试）" }) : null,
    !g.coreN ? D.changes_timeout ? /* @__PURE__ */ jsx("div", { className: "hg-vcs-empty", children: "全树改动扫描超时（网络盘大仓库）——版本信息已就绪；改动列表请用命令行 svn status 查看。" }) : D.changes_pending && (st.chgBusy || D.changes_shallow) ? /* @__PURE__ */ jsx("div", { className: "hg-vcs-empty", children: "改动列表扫描中…（网络盘大仓库可能需要数十秒）" }) : g.svn && (g.unv.length || D.truncated_unv) ? /* @__PURE__ */ jsxs("div", { className: "hg-vcs-empty", children: [
      "没有实质改动（",
      g.unv.length ? "另有 " + g.unv.length + " 个未版本控制文件已折叠，点下方展开可 svn add" : D.truncated_unv + " 个未版本控制文件因 500 条额度截断未显示",
      "）。"
    ] }) : /* @__PURE__ */ jsx("div", { className: "hg-vcs-empty", children: "工作区干净，没有未提交的改动。" }) : null,
    g.svn && (g.unv.length || D.truncated_unv) ? /* @__PURE__ */ jsx(
      "div",
      {
        className: "hg-vcs-unv",
        "data-vcs-unv": "1",
        onClick: (e) => {
          if (e.target.closest("input") || e.target.closest("button") || e.target.closest(".hg-vcs-frow")) return;
          ctl.toggleUnv();
        },
        children: g.showUnv ? /* @__PURE__ */ jsxs(Fragment, { children: [
          /* @__PURE__ */ jsxs("div", { className: "hg-vcs-unv-t", children: [
            "▾ 未版本控制 ",
            g.unv.length,
            D.truncated_unv ? "+" : "",
            " 个（点收起）——勾选后提交时先 svn add 再提交",
            D.truncated_unv ? "；另有 " + D.truncated_unv + " 个未列出" : ""
          ] }),
          /* @__PURE__ */ jsx("div", { className: "hg-vcs-files", children: g.unv.map(row) })
        ] }) : /* @__PURE__ */ jsxs("div", { className: "hg-vcs-unv-t", children: [
          "▸ 未版本控制 ",
          g.unv.length || D.truncated_unv,
          D.truncated_unv && g.unv.length ? "+" : "",
          " 个（",
          g.unv.length ? "编译产物/临时文件为主——点展开" + (D.truncated_unv ? "，仅列出前 " + g.unv.length + " 个" : "") : "全部因 500 条额度截断未列出——实质改动占满了额度",
          "）"
        ] })
      }
    ) : null
  ] });
}
function CfBlock({ on, html, rev }) {
  const d = useHtml(on ? html : "");
  return /* @__PURE__ */ jsx(
    "div",
    {
      className: "hg-vcs-cfiles",
      "data-vcsfiles": rev,
      style: on ? void 0 : { display: "none" },
      dangerouslySetInnerHTML: d
    }
  );
}
function Recent({ st, ctl }) {
  const log = st.log;
  if (!log) return null;
  const exp = st.expSet || /* @__PURE__ */ new Set();
  const cfHtml = st.cfHtml || {};
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    /* @__PURE__ */ jsx("div", { className: "hg-vcs-sec", children: "最近提交（点行看该提交改了什么）" }),
    log.slice(0, 20).map((c) => {
      const rev = c.rev || "";
      const on = exp.has(rev);
      return /* @__PURE__ */ jsxs("div", { children: [
        /* @__PURE__ */ jsxs(
          "div",
          {
            className: "hg-vcs-logrow",
            "data-vcsrev": rev,
            title: c.msg || "",
            style: { cursor: "pointer" },
            onClick: () => ctl.toggleExp(rev),
            children: [
              /* @__PURE__ */ jsx("span", { className: "hg-vcs-logrev", children: c.short || c.rev || "" }),
              /* @__PURE__ */ jsx("span", { className: "hg-vcs-logmsg", children: (c.msg || "").slice(0, 60) }),
              c.ins != null ? /* @__PURE__ */ jsxs("span", { className: "hg-vcs-stat", children: [
                /* @__PURE__ */ jsxs("b", { className: "up", children: [
                  "+",
                  c.ins || 0
                ] }),
                " ",
                /* @__PURE__ */ jsxs("b", { className: "del", children: [
                  "-",
                  c.del || 0
                ] })
              ] }) : null,
              /* @__PURE__ */ jsx("span", { className: "hg-vcs-logau", children: c.author || "" })
            ]
          }
        ),
        /* @__PURE__ */ jsx(CfBlock, { rev, on, html: cfHtml[rev] || "" })
      ] }, rev);
    }),
    log.length > 20 ? /* @__PURE__ */ jsxs("div", { className: "hg-vcs-hlfoot", children: [
      "已显示最近 20 / 共 ",
      st.total || log.length,
      " 条——点上方历史按钮看全部"
    ] }) : null
  ] });
}
function VcsPanel({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const D = st.data;
  return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-pane", "data-vcs-root": true, children: [
    /* @__PURE__ */ jsx(RootRow, { st, ctl }),
    D == null ? st.roots && !st.roots.length ? /* @__PURE__ */ jsx("div", { className: "hg-vcs-empty", children: "先在左侧文件树「＋」打开一个工程目录，这里会显示它的 git / svn 状态。" }) : /* @__PURE__ */ jsx("div", { className: "hg-vcs-loading", children: "加载中…" }) : null,
    D != null && D.err && D.code !== "not_wc" ? /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsx("div", { className: "hg-vcs-empty", children: D.err }),
      /* @__PURE__ */ jsx("div", { className: "hg-vcs-acts", children: /* @__PURE__ */ jsx("button", { className: "btn ghost", name: "hg_vcs_refresh", onClick: () => ctl.refresh(), children: "⟳ 重试" }) })
    ] }) : null,
    D != null && !(D.err && D.code !== "not_wc") ? /* @__PURE__ */ jsx(Head, { D, chgBusy: st.chgBusy, ctl }) : null,
    D != null && D.vcs ? /* @__PURE__ */ jsxs(Fragment, { children: [
      /* @__PURE__ */ jsx(Acts, { D, busy: st.busy, nSel: st.selSize, ctl }),
      /* @__PURE__ */ jsx(FilesBlock, { st, ctl }),
      st.out ? /* @__PURE__ */ jsxs("div", { className: "hg-vcs-out", children: [
        /* @__PURE__ */ jsx("div", { className: "hg-vcs-out-t", children: "上次命令输出" }),
        /* @__PURE__ */ jsx("pre", { children: st.out.slice(0, 4e3) })
      ] }) : null,
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-acts", children: [
        /* @__PURE__ */ jsxs(
          "button",
          {
            className: "btn ghost",
            name: "hg_vcs_logbtn",
            disabled: !(D.tool && !st.busy),
            title: st.busy ? "状态扫描中，稍候再点" : "",
            onClick: () => ctl.histOpen(),
            children: [
              /* @__PURE__ */ jsx(Icon, { h: ICO16.log }),
              " 提交历史",
              st.busy ? "（扫描中…）" : ""
            ]
          }
        ),
        /* @__PURE__ */ jsx("button", { className: "btn ghost", name: "hg_vcs_refresh", disabled: !!st.busy, onClick: () => ctl.refresh(), children: "⟳ 刷新" })
      ] }),
      /* @__PURE__ */ jsx(Recent, { st, ctl })
    ] }) : null
  ] });
}
function VcsHistOverlay({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  if (!st.open) return null;
  return /* @__PURE__ */ jsxs("div", { className: "hg-modal hg-modal-vcslog", children: [
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-title", children: [
      /* @__PURE__ */ jsx(Icon, { h: ICO16.log }),
      " 提交历史 · ",
      st.vcs,
      st.branch ? " · ⎇ " + st.branch : ""
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-vcs-htool", children: [
      /* @__PURE__ */ jsx(
        "input",
        {
          autoComplete: "off",
          name: "hg_vcs_hsearch",
          className: "hg-vcs-hsearch",
          "data-vcs-hq": "text",
          placeholder: st.searchPh,
          spellCheck: false
        }
      ),
      st.isSvn ? null : /* @__PURE__ */ jsxs(Fragment, { children: [
        /* @__PURE__ */ jsx(
          "input",
          {
            autoComplete: "off",
            name: "hg_vcs_hauthor",
            className: "hg-vcs-hauthor",
            "data-vcs-hq": "author",
            list: "hg-vcs-authors",
            placeholder: "作者",
            spellCheck: false
          }
        ),
        /* @__PURE__ */ jsx("datalist", { id: "hg-vcs-authors" })
      ] }),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost hg-vcs-chip" + (st.chipOn === "today" ? " on" : ""),
          "data-vcs-chip": "today",
          type: "button",
          onClick: () => ctl.chip("today"),
          children: "今天"
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost hg-vcs-chip" + (st.chipOn === "7d" ? " on" : ""),
          "data-vcs-chip": "7d",
          type: "button",
          onClick: () => ctl.chip("7d"),
          children: "近7天"
        }
      ),
      /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost hg-vcs-chip" + (st.chipOn === "30d" ? " on" : ""),
          "data-vcs-chip": "30d",
          type: "button",
          onClick: () => ctl.chip("30d"),
          children: "近30天"
        }
      ),
      /* @__PURE__ */ jsx("input", { type: "date", name: "hg_vcs_hdate_since", className: "hg-vcs-hdate", "data-vcs-hq": "since", title: "起始日期" }),
      /* @__PURE__ */ jsx("span", { className: "hg-vcs-hsep", children: "~" }),
      /* @__PURE__ */ jsx("input", { type: "date", name: "hg_vcs_hdate_until", className: "hg-vcs-hdate", "data-vcs-hq": "until", title: "结束日期" }),
      st.isSvn ? null : /* @__PURE__ */ jsx(
        "button",
        {
          className: "btn ghost hg-vcs-chip" + (st.graph ? " on" : ""),
          "data-vcs-graph": true,
          type: "button",
          title: st.graph ? "图形视图已开（--graph --all）——点击关闭" : "显示分叉 / 合并连线（--graph --all）",
          onClick: () => ctl.graph(),
          children: "图形"
        }
      ),
      /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-vcs-hclear": true, type: "button", style: { display: st.clearShow ? void 0 : "none" }, children: "✕ 清除筛选" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-vcs-hbody", children: [
      /* @__PURE__ */ jsx("div", { className: "hg-vcs-hlist", "data-vcs-hlist": true }),
      /* @__PURE__ */ jsx("div", { className: "hg-vcs-hdetail", "data-vcs-hdetail": true })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-vcs-hpager", children: [
      /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", "data-vcs-hprev": true, type: "button", title: "上一页", onClick: () => ctl.prev(), children: "‹" }),
      /* @__PURE__ */ jsx("span", { "data-vcs-hpginfo": true, className: "hg-vcs-hpginfo" }),
      /* @__PURE__ */ jsx("button", { className: "btn ghost icon-btn", "data-vcs-hnext": true, type: "button", title: "下一页（末页自动加载更早）", onClick: () => ctl.next(), children: "›" }),
      /* @__PURE__ */ jsx("span", { className: "hg-vcs-hsep", children: "每页" }),
      /* @__PURE__ */ jsx(
        "select",
        {
          name: "hg_vcs_hsize",
          className: "hg-vcs-hsize",
          "data-vcs-hsize": true,
          value: String(st.size),
          onChange: (e) => ctl.size(e.target.value),
          children: [20, 50, 100].map((n) => /* @__PURE__ */ jsx("option", { value: String(n), children: n }, n))
        }
      ),
      /* @__PURE__ */ jsx("span", { style: { flex: 1 } }),
      /* @__PURE__ */ jsx("span", { "data-vcs-hcount": true, className: "hg-vcs-hpginfo" })
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-acts", children: [
      /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-vcs-hrefresh": true, type: "button", onClick: () => ctl.refresh(), children: "⟳ 刷新" }),
      /* @__PURE__ */ jsx("span", { style: { flex: 1 } }),
      /* @__PURE__ */ jsx("button", { className: "btn ghost", "data-vcs-hclose": true, type: "button", onClick: () => ctl.close(), children: "关闭" })
    ] })
  ] });
}
function VcsCommitModal({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const listD = useHtml(st.open ? st.listHtml : "");
  const newD = useHtml(st.open && st.newHtml ? st.newHtml : "");
  if (!st.open) return null;
  return /* @__PURE__ */ jsxs("div", { className: "hg-modal", children: [
    /* @__PURE__ */ jsx("div", { className: "hg-modal-title", children: st.title }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-body", children: [
      /* @__PURE__ */ jsx("div", { dangerouslySetInnerHTML: listD }),
      st.newHtml ? /* @__PURE__ */ jsx("div", { dangerouslySetInnerHTML: newD }) : null,
      /* @__PURE__ */ jsx(
        "textarea",
        {
          name: "hg_vcs_msg",
          className: "hg-vcs-msg",
          rows: 3,
          placeholder: "提交说明（必填，Ctrl+Enter 提交）",
          spellCheck: false,
          defaultValue: "",
          onChange: (e) => {
            ctl.setMsg(e.target.value);
          },
          onKeyDown: (e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              ctl.doCommit();
            }
          }
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { className: "hg-modal-acts", children: [
      /* @__PURE__ */ jsx("button", { className: "btn", type: "button", onClick: () => ctl.cancel(), children: "取消" }),
      /* @__PURE__ */ jsx("button", { className: "btn primary", type: "button", onClick: () => ctl.doCommit(), children: "提交" })
    ] })
  ] });
}
function VcsRemoteDlg({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  if (!st.open) return null;
  if (st.loading) {
    return /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-card", children: /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-sub", children: "读取配置…" }) });
  }
  if (st.err) {
    return /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-card", children: /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-msg err", children: [
      "配置读取失败：",
      st.err
    ] }) });
  }
  const p = st.probe || {};
  const entry = p.entry || {};
  const isNet = !!p.is_network;
  const profiles = p.profiles || [];
  const hasProf = profiles.length > 0;
  const selPid = st.profileId != null ? st.profileId : entry.profile_id || (hasProf ? profiles[0].id : "");
  const curProf = profiles.find((x) => String(x.id) === String(selPid)) || {};
  const f = st.fields || {};
  const pick = (k, d) => f[k] != null ? f[k] : d != null ? d : curProf[k] != null ? curProf[k] : "";
  const auth = f.auth != null ? f.auth : curProf.auth || "password";
  const showNew = st.newConn != null ? st.newConn : !hasProf;
  const sub = isNet ? p.configured ? /* @__PURE__ */ jsxs(Fragment, { children: [
    "当前工程在",
    /* @__PURE__ */ jsxs("b", { children: [
      "网络盘 ",
      p.drive || ""
    ] }),
    " 上，已接入 SSH 加速——版本命令在构建机上执行，全树扫描从数十秒降到 2 秒级。"
  ] }) : /* @__PURE__ */ jsxs(Fragment, { children: [
    "检测到工程位于",
    /* @__PURE__ */ jsxs("b", { children: [
      "网络盘 ",
      p.drive || ""
    ] }),
    "——本地 svn 需逐个文件走网络，全树扫描通常要数十秒。",
    /* @__PURE__ */ jsx("br", {}),
    "接入构建机后改为远端执行，一次扫描约 2 秒。"
  ] }) : /* @__PURE__ */ jsxs(Fragment, { children: [
    "当前工程在",
    /* @__PURE__ */ jsxs("b", { children: [
      "本地盘 ",
      p.drive || ""
    ] }),
    " 上，本地 svn 已是毫秒级，无需 SSH 加速。",
    /* @__PURE__ */ jsx("br", {}),
    "若该目录其实是映射盘但没被识别出来，可在此手动配置。"
  ] });
  return /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-card", children: [
    /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-title", children: p.configured ? "SSH 加速（已配置）" : "启用 SSH 加速" }),
    /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-sub", children: sub }),
    /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", children: [
      /* @__PURE__ */ jsx("label", { children: "工程（本地）" }),
      /* @__PURE__ */ jsx("input", { "data-rm-f": "local_root", value: st.root || "", readOnly: true })
    ] }),
    hasProf ? /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", children: [
      /* @__PURE__ */ jsx("label", { children: "连接" }),
      /* @__PURE__ */ jsxs("select", { "data-rm-f": "profile_id", value: String(selPid), onChange: (e) => ctl.pickProfile(e.target.value), children: [
        profiles.map((x) => /* @__PURE__ */ jsx("option", { value: String(x.id), children: (x.name || x.host) + "  ·  " + x.user + "@" + x.host + ":" + x.port }, x.id)),
        /* @__PURE__ */ jsx("option", { value: "__new", children: "＋ 新建连接…" })
      ] })
    ] }) : null,
    /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", children: [
      /* @__PURE__ */ jsx("label", { children: "远端位置" }),
      /* @__PURE__ */ jsx(
        "input",
        {
          "data-rm-f": "remote_root_readonly",
          readOnly: true,
          value: st.remoteRoot != null ? st.remoteRoot : entry.remote_root || "",
          placeholder: "保存时自动定位（无需填写）"
        }
      )
    ] }),
    /* @__PURE__ */ jsxs("div", { "data-rm-newconn": true, style: { display: showNew ? void 0 : "none" }, children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", children: [
        /* @__PURE__ */ jsx("label", { children: "名称" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            "data-rm-f": "name",
            placeholder: "构建机（可留空）",
            value: pick("name", ""),
            onChange: (e) => ctl.setField("name", e.target.value)
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", children: [
        /* @__PURE__ */ jsx("label", { children: "主机" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            "data-rm-f": "host",
            placeholder: "192.0.2.10",
            value: pick("host", ""),
            onChange: (e) => ctl.setField("host", e.target.value)
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", children: [
        /* @__PURE__ */ jsx("label", { children: "端口" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            "data-rm-f": "port",
            value: pick("port", String(curProf.port || 22)),
            onChange: (e) => ctl.setField("port", e.target.value)
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", children: [
        /* @__PURE__ */ jsx("label", { children: "用户名" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            "data-rm-f": "user",
            placeholder: "用户名",
            value: pick("user", ""),
            onChange: (e) => ctl.setField("user", e.target.value)
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", children: [
        /* @__PURE__ */ jsx("label", { children: "认证方式" }),
        /* @__PURE__ */ jsxs("select", { "data-rm-f": "auth", value: auth, onChange: (e) => ctl.setAuth(e.target.value), children: [
          /* @__PURE__ */ jsx("option", { value: "password", children: "密码登录" }),
          /* @__PURE__ */ jsx("option", { value: "key", children: "私钥文件" }),
          /* @__PURE__ */ jsx("option", { value: "agent", children: "SSH Agent" })
        ] })
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", "data-rm-pwd": true, style: { display: auth === "password" ? void 0 : "none" }, children: [
        /* @__PURE__ */ jsx("label", { children: "密码" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            type: "password",
            "data-rm-f": "password",
            placeholder: "填写登录密码",
            value: f.password || "",
            onChange: (e) => ctl.setField("password", e.target.value)
          }
        )
      ] }),
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-row", "data-rm-key": true, style: { display: auth === "key" ? void 0 : "none" }, children: [
        /* @__PURE__ */ jsx("label", { children: "私钥文件" }),
        /* @__PURE__ */ jsx(
          "input",
          {
            "data-rm-f": "key_path",
            placeholder: "留空 = 自动生成 ~/.ssh/id_ed25519",
            value: pick("key_path", ""),
            onChange: (e) => ctl.setField("key_path", e.target.value)
          }
        )
      ] })
    ] }),
    /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-msg " + (st.msgKind || "info"), "data-rmr-msg": true, style: { display: st.msg ? void 0 : "none" }, children: st.msg || "" }),
    /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-acts", children: [
      p.configured ? /* @__PURE__ */ jsx("button", { className: "btn ghost", type: "button", "data-rm": "del", disabled: st.busy, onClick: () => ctl.act("del"), children: "断开此工程" }) : null,
      hasProf && p.configured ? /* @__PURE__ */ jsx("button", { className: "btn ghost", type: "button", "data-rm": "deploy", disabled: st.busy, onClick: () => ctl.act("deploy"), children: "一键部署公钥（免密）" }) : null,
      /* @__PURE__ */ jsx("button", { className: "btn ghost", type: "button", "data-rm": "test", disabled: st.busy, onClick: () => ctl.act("test"), children: "测试连接" }),
      /* @__PURE__ */ jsx("button", { className: "btn ghost", type: "button", "data-rm": "cancel", onClick: () => ctl.act("cancel"), children: "取消" }),
      /* @__PURE__ */ jsx("button", { className: "btn primary", type: "button", "data-rm": "save", disabled: st.busy, onClick: () => ctl.act("save"), children: "保存" })
    ] })
  ] });
}
function VcsDialogs({ store, cfm, ctl }) {
  const d = useSyncExternalStore(store.subscribe, store.get, store.get);
  const c = useSyncExternalStore(cfm.subscribe, cfm.get, cfm.get);
  const bodyD = useHtml(d.open ? d.bodyHtml : "");
  const actsD = useHtml(d.open ? d.actsHtml : "");
  const cfmD = useHtml(c.open ? c.bodyHtml : "");
  return /* @__PURE__ */ jsxs(Fragment, { children: [
    d.open ? /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg", onClick: (e) => {
      if (e.target === e.currentTarget) ctl.closeDlg();
    }, children: /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-card", children: [
      /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-title", children: [
        d.title,
        d.sub ? /* @__PURE__ */ jsx("span", { className: "hg-vcs-rdlg-sub2", children: d.sub }) : null,
        /* @__PURE__ */ jsx("button", { className: "btn ghost hg-vcs-rdlg-x", type: "button", name: "dlg_close", onClick: () => ctl.closeDlg(), children: "✕" })
      ] }),
      /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-body", dangerouslySetInnerHTML: bodyD }),
      /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-acts", dangerouslySetInnerHTML: actsD })
    ] }) }) : null,
    c.open ? /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg hg-vcs-cfm", onClick: (e) => {
      if (e.target === e.currentTarget) ctl.cfmDismiss();
    }, children: /* @__PURE__ */ jsxs("div", { className: "hg-vcs-rdlg-card", children: [
      /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-title", children: c.title }),
      /* @__PURE__ */ jsx("div", { className: "hg-modal-body hg-pre", dangerouslySetInnerHTML: cfmD }),
      /* @__PURE__ */ jsx("div", { className: "hg-vcs-rdlg-acts", children: (c.buttons || []).map((b, i) => /* @__PURE__ */ jsx(
        "button",
        {
          type: "button",
          className: "btn" + (b.primary ? " primary" : ""),
          "data-vcs-cfm-btn": i,
          autoFocus: !!b.primary,
          onClick: () => ctl.cfmPick(i),
          children: b.label
        },
        i
      )) })
    ] }) }) : null
  ] });
}
function mkRoot(host, render) {
  const root = createRoot(host);
  flushSync(() => root.render(render));
  return root;
}
function mountPanel(host, store, ctl) {
  const r = mkRoot(host, /* @__PURE__ */ jsx(VcsPanel, { store, ctl }));
  return { root: r, unmount() {
    try {
      r.unmount();
    } catch (_) {
    }
  } };
}
function mountHist(ov, store, ctl) {
  const root = mkRoot(ov, /* @__PURE__ */ jsx(VcsHistOverlay, { store, ctl }));
  return { root, unmount() {
    try {
      flushSync(() => root.unmount());
    } catch (_) {
    }
  } };
}
function mountCommit(ov, store, ctl) {
  return mkRoot(ov, /* @__PURE__ */ jsx(VcsCommitModal, { store, ctl }));
}
function mountRemote(host, store, ctl) {
  const ov = document.createElement("div");
  ov.id = "hgVcsRemoteDlg";
  ov.className = "hg-vcs-rdlg";
  ov.addEventListener("click", (e) => {
    if (e.target === ov) ctl.act("cancel");
  });
  host.appendChild(ov);
  const r = mkRoot(ov, /* @__PURE__ */ jsx(VcsRemoteDlg, { store, ctl }));
  return { ov, root: r, unmount() {
    try {
      r.unmount();
    } catch (_) {
    }
    try {
      ov.remove();
    } catch (_) {
    }
  } };
}
function mountDialogs(ctl) {
  const host = document.createElement("div");
  host.id = "vcsDlgRoots";
  document.body.appendChild(host);
  const r = mkRoot(host, /* @__PURE__ */ jsx(VcsDialogs, { store: dlgStore, cfm: cfmStore, ctl }));
  return { host, root: r };
}
vcsApi.mountPanel = mountPanel;
vcsApi.mountHist = mountHist;
vcsApi.mountCommit = mountCommit;
vcsApi.mountRemote = mountRemote;
vcsApi.mountDialogs = mountDialogs;
export {
  VcsCommitModal,
  VcsDialogs,
  VcsHistOverlay,
  VcsPanel,
  VcsRemoteDlg,
  mountCommit,
  mountDialogs,
  mountHist,
  mountPanel,
  mountRemote
};
