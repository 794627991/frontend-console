# -*- coding: utf-8 -*-
"""`/api/doc/*` 蓝图（设计文档 6.4.1）。

路由分组：

    给 MCP 工具用的（内部）：open / show / search / read / view
    给前端回传用的：        report_open / report_show / report_view
    给前端轮询用的：        stat

**返回文本的格式照抄 4.2.7**（ZCode 的 describeSnapshot / describeDocument /
read_document / search_document）——缩进两位乘 level-1、锚点与 label 之间
两个空格、`[more: …]` 续读提示。模型对格式敏感，别自己发明写法。
"""

import os
import re

from flask import Blueprint, jsonify, request

from src import doc_store as st
from src.doc_anchor import (KIND_DOCX, KIND_PPTX, KIND_PDF, KIND_XLSX, KIND_IMAGE,
                            HINTS, format_locator, parse_locator, parse_anchor,
                            kind_of_path, format_cell)

bp = Blueprint("doc_api", __name__)

# 24KiB 的读取预算（4.2.7 的 cursor 说明）
READ_BUDGET = 24 * 1024
MAX_OUTLINE_LINES = 60
SNIPPET_RADIUS = 60


def _err(code, msg, status=400):
    return jsonify({"ok": False, "code": code, "err": msg}), status


# ================================================================
# 给模型看的文本（4.2.7）
# ================================================================

_KIND_NAME = {
    KIND_DOCX: "Word document",
    KIND_PDF: "PDF document",
    KIND_XLSX: "Excel workbook",
    KIND_PPTX: "PowerPoint deck",
    KIND_IMAGE: "Image",
}

_LIST_TITLE = {
    KIND_XLSX: "Sheets",
    KIND_PPTX: "Slides",
    KIND_PDF: "Outline",
    KIND_DOCX: "Outline",
}

_LOC_HINT = {
    KIND_DOCX: "Locations: p:N (paragraph), p:N-M, t:N (table), t:N/rRcC (table cell).",
    KIND_PDF: "Locations: page:N, page:N-M.",
    KIND_PPTX: "Locations: slide:N, slide:N-M, slide:N/shape:M.",
    KIND_XLSX: "Locations: Sheet, Sheet!A1, Sheet!A1:D20 (quote names with spaces: 'Q3 data'!A1).",
    KIND_IMAGE: "No locations.",
}


def describe_document(path, doc):
    """文档摘要（4.2.7 的 describeDocument）。"""
    kind = doc.get("kind") or kind_of_path(path) or ""
    units = doc.get("units") or []
    blocks = len(units)
    kb = max(1, int(round((doc.get("bytes") or 0) / 1024.0)))
    rev = doc.get("revision") or ""
    name = _KIND_NAME.get(kind, "Document")
    lines = ["%s: %s, %d blocks, %d KiB, revision %s."
             % (path, name, blocks, kb, rev)]
    title = (doc.get("title") or "").strip()
    if title and title != os.path.basename(path):
        lines.append("Title: %s" % title)

    outline = doc.get("outline") or []
    if outline:
        lines.append("%s:" % _LIST_TITLE.get(kind, "Outline"))
        shown = outline[:MAX_OUTLINE_LINES]
        for item in shown:
            label = item.get("label") or ""
            at = item.get("at") or ""
            level = max(1, int(item.get("level") or 1))
            anchor = ("%s#%s" % (path, at)) if at else path
            lines.append("%s- %s  %s" % ("  " * (level - 1), anchor, label))
        if len(outline) > len(shown):
            lines.append("  … %d more" % (len(outline) - len(shown)))
    hint = _LOC_HINT.get(kind)
    if hint:
        lines.append(hint)
    return "\n".join(lines)


def describe_snapshot(path, at=None):
    """打开 / 定位后的头两行（4.2.7 的 describeSnapshot）。"""
    lines = ["Opened %s in the Documents panel." % path]
    if at:
        lines.append("Showing: %s#%s." % (path, at))
    return "\n".join(lines)


def _unit_prefix(u):
    at = u.get("at") or ""
    if at.startswith("p:"):
        return "[%s] " % at
    if at.startswith("t:"):
        return "[%s]\n" % at
    return "## %s\n" % at if at else ""


def render_read(path, kind, units, cursor, quote_at=None, revision=""):
    """read_document 的输出（4.2.7 的 read_document 段）。

    cursor 以**单元下标**计数、从 0 起；按 UTF-8 字节 24KiB 预算累加，
    单元之间两个换行连接。单个单元超预算时截断并加提示。
    """
    head = "%s%s" % (path, ("#" + quote_at) if quote_at else "")
    head_type = _KIND_NAME.get(kind, "Document")
    head_full = ("%s (%s, revision %s)" % (head, head_type, revision)) if revision \
        else ("%s (%s)" % (head, head_type))
    all_units = units or []
    if not all_units:
        return "%s\n\n(no text)\n\n[end]" % head_full, None

    start = max(0, min(int(cursor or 0), len(all_units)))
    parts, used, i = [], 0, start
    while i < len(all_units):
        u = all_units[i]
        text = u.get("text") or ""
        body = _unit_prefix(u) + text
        b = body.encode("utf-8", "replace")
        if used + len(b) > READ_BUDGET:
            if not parts:
                # 单个单元超预算：截断后交付，并提示读更窄的位置
                cut = b[:READ_BUDGET].decode("utf-8", "ignore")
                parts.append(cut + "\n[… truncated; read a narrower location to see the rest]")
                i += 1
            break
        parts.append(body)
        used += len(b) + 2
        i += 1

    # next = 下一个没读的下标。**已消费的单元不能再指回去**：末尾那个
    # 单元被截断时它的 i 已经 +1，i >= len 就是读完了——此时给 [end]，
    # 截断提示本身就写了「读更窄的位置」（否则 AI 会拿同一个 cursor 反复读
    # 同一屏，实测就是这么死循环的）。
    nxt = None if i >= len(all_units) else i
    lines = [head_full,
             "", "\n\n".join(parts) if parts else "(no text)", ""]
    if nxt is None:
        lines.append("[end]")
    else:
        # 4.2.7：cursor 是下一个没读的下标
        lines.append('[more: call read_document with anchor "%s" and cursor %d]'
                     % (_base_path(path), nxt))
    return "\n".join(lines), nxt


def _base_path(path):
    """把锚点里的 # 部分去掉，给 `[more: …]` 的 anchor 参数用。"""
    i = str(path).find("#")
    return str(path) if i < 0 else str(path)[:i]


def _snippet(text, pos, qlen):
    a = max(0, pos - SNIPPET_RADIUS)
    b = min(len(text), pos + qlen + SNIPPET_RADIUS)
    s = re.sub(r"\s+", " ", text[a:b]).strip()
    if a > 0:
        s = "…" + s
    if b < len(text):
        s = s + "…"
    return s


def search_units(path, units, query, limit=20):
    """search_document 的输出（4.2.7）。大小写不敏感，返回锚点加片段。"""
    q = (query or "").strip()
    if not q:
        return "No matches for \"\" in %s." % path
    ql = q.lower()
    hits = []
    for u in units or []:
        text = u.get("text") or ""
        low = text.lower()
        pos = low.find(ql)
        while pos >= 0 and len(hits) < limit:
            hits.append((u.get("at") or "", _snippet(text, pos, len(q))))
            pos = low.find(ql, pos + len(q))
            if len(hits) >= limit:
                break
        if len(hits) >= limit:
            break
    if not hits:
        return "No matches for \"%s\" in %s." % (q, path)
    lines = ["%d matches for \"%s\" in %s:" % (len(hits), q, path)]
    for at, snip in hits:
        anchor = ("%s#%s" % (path, at)) if at else path
        lines.append("- %s  %s" % (anchor, snip))
    return "\n".join(lines)


# ================================================================
# 内部：打开 / 定位
# ================================================================

def _open(path, at="", notify=True):
    """打开文档，返回 (normalized_path, kind, index_entry, err_response)。

    有缓存且 revision 未变 → 直接返回缓存（AC-3.9 的反面：没变就不折腾前端）。
    没有或已变 → 走前端打开流程让页面重新解析。

    **`notify` 只给 open 用**（2026-11-27 评审 P1-1）：`read` / `search` 也调
    本函数，如果它们也推 `doc_open`，前端 `ensureTab` 会把这个标签整个销毁
    重建（它不比较 path），用户正看的文档被顶回第 1 页。实测：用户在第 79 页，
    AI 读一页之后面板回到第 1 页。
    """
    try:
        npath, kind = st.validate_path(path, request_base_dir())
    except st.DocError as e:
        return None, None, None, _err(e.code, e.msg)
    rev = st.revision_of(npath)
    entry = st.index_get(npath, rev)
    if entry:
        # 命中缓存也要让**面板真的打开**（a706 评审 B5）：原来直接返回缓存，
        # 工具结果说「Opened … in the Documents panel」，面板却纹丝不动、
        # `at` 也丢了。这里推一条不等回传的 doc_open 给前端（索引已有，
        # 前端只需建标签 + 定位，不必重新解析）。
        #
        # **只对 open 接口推**：read / search 的语义是「读缓存内容」，不是
        # 「打开面板」。它们推这一条会让前端销毁重建当前标签（评审 P1-1）。
        if notify:
            try:
                st.push_ui("doc_open", {"path": npath, "kind": kind, "at": at,
                                        "cached": True})
            except Exception:
                pass
        return npath, kind, entry, None

    # 让前端打开并解析
    r = st.wait_for("doc_open", {"path": npath, "kind": kind, "at": at}, st.WAIT_OPEN)
    if not r.get("ok"):
        return None, None, None, _err(r.get("code") or "timeout",
                                      r.get("err") or "文档面板没有响应", 504)
    doc = r.get("document") or {}
    units = doc.get("units") or []
    entry = st.index_store(npath, doc.get("revision") or rev, doc, units)
    return npath, kind, entry, None


def request_base_dir():
    """相对路径的基准目录（后端兜底用）。

    评审 B5：设计 6.4.2 的前提是「校验发生在每会话一个的 MCP 进程里」——那个
    进程的 cwd 就是会话项目目录。后端的 cwd 是**工具安装目录**，拿它解析相对
    路径几乎必错（安装形态下尤其明显）。

    所以现在是**两条路**：
      1. MCP 侧先按自己的 cwd 把相对路径补全成绝对路径再发过来（主路，
         见 `src/mcp_server.py` 的 `_abs_path`）；
      2. 后端只在收到相对路径时兜底（调用方直接打 HTTP 的场景），并且**优先
         用请求体里显式给的 `base_dir`**，没有再退回 cwd。
    """
    try:
        from flask import request
        d = request.get_json(silent=True) or {}
        b = (d.get("base_dir") or "").strip()
        if b and os.path.isdir(b):
            return b
    except Exception:
        pass
    return os.getcwd()


# ================================================================
# 路由
# ================================================================

@bp.route("/api/doc/open", methods=["POST"])
def api_doc_open():
    """打开文档并返回大纲。body: {path, at?}"""
    data = request.get_json(force=True, silent=True) or {}
    path = (data.get("path") or "").strip()
    at = (data.get("at") or "").strip()

    # 锚点先校验（写错要明确报错，AC-3.5）
    if at:
        _, _, _, loc = parse_anchor(path + "#" + at)
        if loc is None:
            k = kind_of_path(path)
            return _err("invalid_anchor",
                        "无法识别位置“%s”。%s" % (at, HINTS.get(k, "")))

    npath, kind, entry, err = _open(path, at)
    if err:
        return err
    doc = entry.get("info") or {}
    doc["units"] = entry.get("units") or []
    doc.setdefault("revision", entry.get("revision"))
    text = describe_document(npath, doc)
    at2 = ""
    if at:
        loc = parse_locator(kind, at)
        at2 = format_locator(loc) if loc else ""
    text = describe_snapshot(npath, at2) + "\n\n" + text
    return jsonify({"ok": True, "path": npath, "kind": kind, "at": at2, "text": text})


@bp.route("/api/doc/show", methods=["POST"])
def api_doc_show():
    """定位并高亮。body: {targets: [{anchor, quote?}], note?, seq?, path?}

    `path` 是**整组定位的默认文档**——评审 B5：原来只读 targets/note/seq，
    顶层 path 被完全忽略。纯位置锚点（p:3）加 path 时，面板开着别的文档就会
    静默定位到错的文档。"""
    data = request.get_json(force=True, silent=True) or {}
    targets = data.get("targets") or []
    note = (data.get("note") or "").strip()
    seq = data.get("seq")
    req_path = (data.get("path") or "").strip()

    if not targets:
        return _err("invalid_anchor", "至少要给一个定位目标")
    if len(targets) > 20:
        return _err("invalid_anchor", "定位目标最多 20 个（本次 %d 个）" % len(targets))

    parsed = []
    for t in targets:
        anchor = (t.get("anchor") or "").strip() if isinstance(t, dict) else ""
        quote = (t.get("quote") or "").strip() if isinstance(t, dict) else ""
        if not anchor:
            return _err("invalid_anchor", "定位目标里有空锚点")
        # 锚点可以只写位置（p:3），也可以带路径（a.docx#p:3）
        if "#" in anchor:
            k, p, at, loc = parse_anchor(anchor)
        else:
            p, at = "", anchor
            k, loc = None, None
        if not p:
            # 位置形态：文档取 target 自带的 path、请求顶层的 path 或视图里的
            p = (targets[0].get("path") if isinstance(targets[0], dict) else "") or \
                req_path or st.view_get().get("path") or ""
            k = kind_of_path(p)
            at = anchor
            loc = parse_locator(k, at) if k else None
        if loc is None:
            return _err("invalid_anchor",
                        "无法识别位置“%s”。%s" % (anchor, HINTS.get(k, "")))
        parsed.append({"path": p, "kind": k, "at": format_locator(loc),
                       "quote": quote[:500]})

    # 所有锚点必须在同一文档（4.1）
    paths = {os.path.normcase(x["path"]) for x in parsed if x["path"]}
    if len(paths) > 1:
        return _err("invalid_anchor", "所有定位目标必须在同一份文档里")

    path = parsed[0]["path"] or req_path or st.view_get().get("path") or ""
    try:
        npath, kind = st.validate_path(path, request_base_dir())
    except st.DocError as e:
        return _err(e.code, e.msg)

    r = st.wait_for("doc_show", {
        "path": npath, "kind": kind,
        "targets": [{"anchor": x["at"], "quote": x["quote"]} for x in parsed],
        "note": note, "seq": seq,
    }, st.WAIT_SHOW)
    if not r.get("ok"):
        return _err(r.get("code") or "timeout",
                    r.get("err") or "文档面板没有响应", 504)

    located = r.get("located") or []
    first = parsed[0]["at"]
    head = describe_snapshot(npath, first)
    if note:
        head += "\n\nNote shown in the panel: " + note
    miss = [x for x in located if not x.get("found")]
    if miss:
        head += "\n\nNot found: " + ", ".join(x.get("at") or "?" for x in miss)
    return jsonify({"ok": True, "path": npath, "kind": kind, "at": first,
                    "located": located, "text": head})


@bp.route("/api/doc/read", methods=["POST"])
def api_doc_read():
    """读一段文本。body: {anchor, cursor?}"""
    data = request.get_json(force=True, silent=True) or {}
    anchor = (data.get("anchor") or "").strip()
    cursor = data.get("cursor")
    if not anchor:
        return _err("invalid_path", "缺少 anchor 参数")

    k, path, at, loc = parse_anchor(anchor)
    # **纯位置锚点（p:14 / page:2 / slide:5 / Sheet!A1）**
    # `split_anchor("p:14")` 返回的是 ("p:14", "")——它没有扩展名也没有 `#`，
    # 于是整串被当成路径，`if not path` 永远进不去，最后报「文件不存在：p:14」。
    # 工具描述明确承诺「anchor 可以只写位置」（2026-11-27 评审 P1-2 实测：
    # read_document("p:14") 返回 invalid_path）。
    # 判据：整串能被**任一文档类型**的 parse_locator 认出来 → 它就是纯位置。
    # 拿当前视图的文档优先；没有视图时按位置形态反推类型。
    if not at and path and os.sep not in path and "/" not in path \
            and not os.path.splitext(path)[1]:
        cur = st.view_get()
        cand_k = kind_of_path(cur.get("path") or "")
        if cand_k and parse_locator(cand_k, anchor) is not None:
            k, path, at = cand_k, cur.get("path") or "", anchor
            loc = parse_locator(cand_k, anchor)
        else:
            for _k in (KIND_DOCX, KIND_PDF, KIND_PPTX, KIND_XLSX):
                if parse_locator(_k, anchor) is not None:
                    k, path, at = _k, cur.get("path") or "", anchor
                    loc = parse_locator(_k, anchor)
                    break
    if not path:
        # 只给位置时按当前视图的文档
        path = st.view_get().get("path") or ""
        at = anchor
        k = kind_of_path(path)
        loc = parse_locator(k, at) if k else None
    if not path:
        return _err("invalid_path", "无法确定要读哪份文档，请给出完整路径")
    if at and loc is None:
        return _err("invalid_anchor", "无法识别位置“%s”。%s" % (at, HINTS.get(k, "")))
    if cursor is not None:
        try:
            cursor = int(cursor)
        except (TypeError, ValueError):
            return _err("invalid_anchor", "cursor 必须是整数")

    npath, kind, entry, err = _open(path, at, notify=False)
    if err:
        return err
    if not entry.get("text_ok", True):
        return _err("too_large", "文档过大，无法建立文本索引")

    units = entry.get("units") or []
    # **定位到某处时，正文从那里读起**（a706 评审 B5）：原来 `loc` 只进了首行
    # 标题，正文恒从 units[0] 开始——AI 说「读 #p:14」，返回的首行写 #p:14、
    # 正文却是 [p:1]，等于没定位。这里把锚点换算成起始单元下标。
    if cursor is None and loc is not None and units:
        cursor = _unit_index_of(units, format_locator(loc))
    text, nxt = render_read(npath, kind, units, cursor or 0,
                            format_locator(loc) if loc else None,
                            revision=entry.get("revision") or "")
    # 截断如实告知（a706 评审 B5）：索引只收了前 N 条，AI 必须知道
    if entry.get("units_truncated"):
        text += ("\n\n[note: this document has %d text blocks; only the first %d "
                 "were indexed. Use search_document to locate content beyond that.]"
                 % (entry.get("units_raw_count") or 0, len(units)))
    # **不要在这里写视图状态**（a706 评审 B5 / F30）：`view_set` 的语义是
    # 「**用户**正在看哪里」，由前端的 `report_view` 上报。AI 读一段就把
    # 视图改成 AI 读到的位置，会直接抵消 get_view 链路——AI 读完 #p:40 后
    # 用户没动，get_view 一直返回 p:40。原来这里有一句 `st.view_set(...)`，
    # 已删。
    return jsonify({"ok": True, "path": npath, "kind": kind,
                    "at": format_locator(loc) if loc else "", "next": nxt, "text": text})


def _unit_index_of(units, at):
    """锚点 → 起始单元下标。找不到返回 0（从头读，不比原来差）。

    匹配规则按「单元 at 与目标锚点的包含关系」：
      · 完全相等 → 命中；
      · 目标是范围/单页（page:3），单元是 page:3 → 命中；
      · 目标是块级（p:14），单元是 p:14 → 命中。
    文档的 units 是逐页/逐块的，所以有 at 就能定位。
    """
    if not at:
        return 0
    for i, u in enumerate(units):
        if str(u.get("at") or "") == at:
            return i
    # 退一步：单元 at 以目标为前缀（范围锚点 page:2-4 落在 page:2 起的单元）
    base = at.split("-")[0] if "-" in at else at
    for i, u in enumerate(units):
        if str(u.get("at") or "") == base:
            return i
    return 0


@bp.route("/api/doc/search", methods=["POST"])
def api_doc_search():
    """在已解析的文档里搜。body: {path, query, limit?}"""
    data = request.get_json(force=True, silent=True) or {}
    path = (data.get("path") or "").strip()
    query = (data.get("query") or "").strip()
    try:
        limit = int(data.get("limit") or 20)
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(100, limit))

    if not query:
        return _err("invalid_path", "缺少 query 参数")
    if len(query) > 200:
        return _err("invalid_path", "查询词最多 200 字符")

    npath, kind, entry, err = _open(path, notify=False)
    if err:
        return err
    if not entry.get("text_ok", True):
        return _err("too_large", "文档过大，无法建立文本索引")
    text = search_units(npath, entry.get("units") or [], query, limit)
    return jsonify({"ok": True, "path": npath, "kind": kind, "text": text})


@bp.route("/api/doc/view", methods=["GET", "POST"])
def api_doc_view():
    """取最近一次上报的视图状态。

    **GET 与 POST 都收**：MCP 侧 `_doc()` 一律发 POST（评审 B5：原来只挂 GET，
    每次 405，`get_view` 恒失败）。加 POST 比给 `_doc()` 加方法参数省事，也
    不给别的端点开先例——这个端点本来就无副作用，两种方法等价。"""
    v = st.view_get()
    if not v.get("path"):
        return jsonify({"ok": True, "text": "No document is open in the Documents panel.",
                        "path": "", "kind": "", "at": "", "selection": {"text": ""}})
    text = "Viewer is showing %s" % v["path"]
    if v.get("at"):
        text += "#" + v["at"]
    text += "."
    sel = (v.get("selection") or {}).get("text") or ""
    if sel:
        text += "\n\nSelected text:\n" + sel
    return jsonify({"ok": True, "text": text, **v})


# ---------------- 前端回传 ----------------

@bp.route("/api/doc/report_open", methods=["POST"])
def api_doc_report_open():
    """前端解析完成后的回传（6.6）。

    两种调用形态：
      · 带 req_id —— 应答后端的 doc_open 等待（deliver 唤醒等待方）
      · req_id 为空串 —— **用户从胶囊「打开文件」手动开的文档**：没有人在等，
        只是把解析结果登记进索引，好让 AI 之后能直接 search / read 这份文档。
    """
    data = request.get_json(force=True, silent=True) or {}
    req_id = data.get("req_id") or ""
    doc = data.get("document") or {}
    path = doc.get("path") or ""
    if data.get("ok") and path:
        st.index_store(path, doc.get("revision") or st.revision_of(path), doc,
                       doc.get("units") or [])
        st.view_set(path, doc.get("kind") or "", "", {"text": ""})
    if not req_id:
        # 手动打开的登记：没有等待方，到此为止
        return jsonify({"ok": True})
    if not st.deliver(req_id, data):
        # 已超时被清理：前端忽略即可（6.4.3）
        return jsonify({"ok": False, "code": "gone", "err": "请求已超时"}), 404
    return jsonify({"ok": True})


@bp.route("/api/doc/report_show", methods=["POST"])
def api_doc_report_show():
    data = request.get_json(force=True, silent=True) or {}
    req_id = data.get("req_id") or ""
    if not req_id:
        return _err("invalid_path", "缺少 req_id")
    if not st.deliver(req_id, data):
        return jsonify({"ok": False, "code": "gone", "err": "请求已超时"}), 404
    return jsonify({"ok": True})


@bp.route("/api/doc/report_view", methods=["POST"])
def api_doc_report_view():
    """前端防抖上报（6.1.8 / 6.4.5）。"""
    data = request.get_json(force=True, silent=True) or {}
    st.view_set((data.get("path") or ""), (data.get("kind") or ""),
                (data.get("at") or ""), data.get("selection") or {})
    return jsonify({"ok": True})


@bp.route("/api/doc/stat", methods=["GET"])
def api_doc_stat():
    """给变更轮询用：{path}。返回 {ok, size, mtime, revision}。

    **这个端点每 4 秒被激活标签打一次**（core._pollOnce），路径来自前端
    的上报值。a706 评审 B6 残留：原来零校验——网络路径会让 `os.stat` 去建
    SMB 连接，设备名会卡死线程（同 /api/file_info 的老问题）。现在与
    `/api/file_info` 同一套前置检查。
    """
    path = (request.args.get("path") or "").strip()
    if not path:
        return _err("invalid_path", "缺少 path 参数")
    from src.app_state import reject_win_devpath
    if reject_win_devpath(path):
        return _err("invalid_path", "路径包含 Windows 保留设备名")
    # UNC：放在 os.stat 之前（stat 本身就会触发网络访问）
    if path.startswith(("\\\\", "//")) or path.lower().startswith("\\\\?\\unc\\"):
        return _err("invalid_path", "不支持网络路径（UNC）")
    try:
        s = os.stat(path)
    except OSError:
        return jsonify({"ok": False, "err": "文件不存在"}), 400
    return jsonify({"ok": True, "size": s.st_size, "mtime": s.st_mtime,
                    "revision": "%d:%d" % (s.st_size, int(round(s.st_mtime * 1000)))})
