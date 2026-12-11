# -*- coding: utf-8 -*-
"""doc_api / doc_store 的单测：路径校验、等待回传、索引缓存、文本格式。

不打真前端——用 monkeypatch 把 `doc_store.wait_for` 换成立即返回的桩，
证明后端这条链路（校验 → 等回传 → 建索引 → 出文本）本身是对的。
"""
import os
import sys
import threading
import time
import urllib.parse

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.doc import doc_store as st          # noqa: E402
import src.doc.doc_api as api                # noqa: E402
from src.doc.doc_anchor import format_locator, parse_locator   # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    st.reset_all()
    yield
    st.reset_all()


@pytest.fixture
def client():
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(api.bp)
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture
def docx_file(tmp_path):
    p = tmp_path / "报告.docx"
    p.write_bytes(b"PK\x03\x04" + b"x" * 200)
    return str(p)


# ---------------- 路径校验（6.4.2 五步） ----------------

def test_validate_rejects_empty():
    with pytest.raises(st.DocError) as e:
        st.validate_path("")
    assert e.value.code == "invalid_path"


def test_validate_rejects_reserved_device(tmp_path):
    # CON 等设备名会让 open/getsize 永久阻塞，必须挡在第一步
    with pytest.raises(st.DocError) as e:
        st.validate_path("CON")
    assert e.value.code == "invalid_path"


def test_validate_not_found(tmp_path):
    with pytest.raises(st.DocError) as e:
        st.validate_path(str(tmp_path / "没有这个.docx"))
    assert e.value.code == "not_found"


def test_validate_unsupported_type(tmp_path):
    # 2026-12-04 起 txt / md / json 是文档面板认的类型（AI 产出最多的就是 md），
    # 「不支持」的样本换成真正不在名单里的
    p = tmp_path / "a.py"
    p.write_text("x")
    with pytest.raises(st.DocError) as e:
        st.validate_path(str(p))
    assert e.value.code == "unsupported_type"
    assert ".py" in e.value.msg


def test_validate_relative_to_base(tmp_path, docx_file):
    # 相对路径按 base_dir 补全
    npath, kind = st.validate_path("报告.docx", str(tmp_path))
    assert os.path.isabs(npath) and kind == "docx"
    assert os.path.normcase(npath) == os.path.normcase(docx_file)


# ---------------- /api/file_info 拒绝网络路径（评审 B6 + 设计 6.3.4） ----------------

@pytest.mark.parametrize("unc", [
    "\\\\server\\share\\报告.docx",
    "//server/share/报告.docx",
    "\\\\?\\UNC\\server\\share\\a.docx",
])
def test_file_info_rejects_unc_path(unc):
    """链接入口拒绝 UNC——isdir/isfile 本身就会建 SMB 连接（带凭据试探），
    必须在调用它们之前挡掉。聊天流里 AI 输出的链接被点击时走的就是这里。"""
    import src.server as S
    rv = S.app.test_client().post("/api/file_info", json={"path": unc})
    assert rv.status_code == 400
    j = rv.get_json()
    assert j["ok"] is False and "网络路径" in j["err"]


def test_validate_accepts_all_kinds(tmp_path):
    for name, kind in [("a.docx", "docx"), ("a.pdf", "pdf"), ("a.xlsx", "xlsx"),
                       ("a.pptx", "pptx"), ("a.png", "image"), ("a.SVG", "image"),
                       ("a.docm", "docx"), ("a.dotx", "docx"), ("a.DOTM", "docx"),
                       ("a.XLSM", "xlsx"), ("a.xltx", "xlsx"), ("a.xltm", "xlsx"),
                       ("a.pptm", "pptx"), ("a.potx", "pptx"), ("a.ppsm", "pptx")]:
        p = tmp_path / name
        p.write_bytes(b"x")
        _, k = st.validate_path(str(p))
        assert k == kind, name


# ---------------- 等待回传（6.4.3） ----------------

def test_wait_for_delivers_and_clears(monkeypatch):
    """成功路径：deliver 唤醒等待方，_pending 里不留条目。"""
    monkeypatch.setattr("src.app_state._broadcast_to_ai",
                        lambda d: _deliver_later(d["req_id"], {"ok": True, "v": 7}))

    def _deliver_later(rid, res):
        threading.Timer(0.02, lambda: st.deliver(rid, res)).start()

    r = st.wait_for("doc_open", {"path": "x"}, 2.0)
    assert r.get("ok") is True and r.get("v") == 7
    assert st.pending_count() == 0


def test_wait_for_timeout_clears(monkeypatch):
    """超时：返回 timeout 码，且 _pending 不留条目（不泄漏）。"""
    monkeypatch.setattr("src.app_state._broadcast_to_ai", lambda d: None)
    t0 = time.time()
    r = st.wait_for("doc_open", {}, 0.1)
    assert r["code"] == "timeout"
    assert "文档面板没有响应" in r["err"]
    assert st.pending_count() == 0
    assert time.time() - t0 < 2.0


def test_deliver_unknown_req_id_returns_false():
    assert st.deliver("不存在的req", {"ok": True}) is False


def test_wait_for_envelope_kind_not_overridden_by_payload(monkeypatch):
    """回归：payload 里有 kind（文档类型 docx/pdf/…）时不能覆盖信封的 kind。

    实测事故：`d = {"kind": "ui_action", ...}; d.update(payload)` —— payload
    带 kind="docx"，信封变成 {"kind": "docx"}，前端 sense.js 按 kind 分发时
    整帧被丢弃。后端广播成功、AI 那边等满 15 秒超时，日志里毫无线索。
    """
    got = {}

    def fake_bcast(d):
        got.update(d)
        threading.Timer(0.01, lambda: st.deliver(d["req_id"], {"ok": True})).start()

    monkeypatch.setattr("src.app_state._broadcast_to_ai", fake_bcast)
    st.wait_for("doc_show", {"path": "a.docx", "kind": "docx", "targets": []}, 2.0)
    assert got["kind"] == "ui_action", "信封 kind 被子载荷覆盖了"
    assert got["action"] == "doc_show"
    assert got["req_id"]
    # 载荷自己的字段仍要在（后端要拿 path/targets）
    assert got["path"] == "a.docx"
    assert got["targets"] == []


def test_report_after_timeout_returns_404(client):
    """前端迟到回传：req_id 已清，返回 404（前端忽略）。"""
    r = client.post("/api/doc/report_open",
                    json={"req_id": "gone", "ok": True, "document": {"path": "x.docx"}})
    assert r.status_code == 404
    assert r.get_json()["code"] == "gone"


def test_report_with_empty_req_id_just_indexes(client, docx_file):
    """胶囊手动打开：req_id 为空，只登记索引，不找等待方。"""
    r = client.post("/api/doc/report_open", json={
        "req_id": "", "ok": True,
        "document": {"path": docx_file, "kind": "docx", "revision": "1:1",
                     "outline": [{"at": "p:1", "label": "标题", "level": 1}],
                     "units": [{"at": "p:1", "text": "标题"}]},
    })
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert st.index_count() == 1
    e = st.index_get(docx_file)
    assert e["units"][0]["at"] == "p:1"


# ---------------- 索引缓存（6.4.4） ----------------

def test_index_invalidated_by_revision(docx_file):
    st.index_store(docx_file, "100:1", {"kind": "docx"}, [{"at": "p:1", "text": "旧"}])
    assert st.index_get(docx_file, "100:1") is not None
    # revision 变了（文件被改）→ 缓存作废
    assert st.index_get(docx_file, "100:2") is None
    assert st.index_get(docx_file) is None     # 顺手已清掉


def test_index_evicts_oldest(tmp_path):
    paths = []
    for i in range(st.MAX_INDEX_DOCS + 4):
        p = tmp_path / ("f%d.docx" % i)
        p.write_bytes(b"x")
        paths.append(str(p))
        st.index_store(str(p), "1:1", {"kind": "docx"}, [])
        time.sleep(0.001)
    assert st.index_count() == st.MAX_INDEX_DOCS
    # 最早那批被淘汰
    assert st.index_get(paths[0]) is None
    assert st.index_get(paths[-1]) is not None


def test_index_drops_units_over_budget(tmp_path):
    p = tmp_path / "big.docx"
    p.write_bytes(b"x")
    huge = [{"at": "p:%d" % i, "text": "字" * 1000} for i in range(3000)]  # ≈9MB UTF-8
    e = st.index_store(str(p), "1:1", {"kind": "docx"}, huge)
    assert e["text_ok"] is False
    assert e["units"] == []


# ---------------- 文本格式（4.2.7） ----------------

def test_describe_document_shape():
    text = api.describe_document("D:\\a\\报告.docx", {
        "kind": "docx", "bytes": 36864, "revision": "36864:1732500000000",
        "outline": [{"at": "p:1", "label": "季度报告", "level": 1},
                    {"at": "p:3", "label": "收入", "level": 2}],
        "units": [{}, {}, {}],
    })
    lines = text.split("\n")
    assert lines[0] == ("D:\\a\\报告.docx: Word document, 3 blocks, 36 KiB, "
                        "revision 36864:1732500000000.")
    assert "Outline:" in lines
    # 缩进两位乘 level-1，锚点与 label 之间两个空格
    assert "- D:\\a\\报告.docx#p:1  季度报告" in lines
    assert "  - D:\\a\\报告.docx#p:3  收入" in lines
    assert lines[-1].startswith("Locations: p:N (paragraph)")


def test_describe_document_truncates_outline():
    outline = [{"at": "p:%d" % i, "label": "L%d" % i, "level": 1} for i in range(100)]
    text = api.describe_document("a.docx", {"kind": "docx", "outline": outline, "units": []})
    assert "… 40 more" in text


def test_describe_snapshot():
    assert api.describe_snapshot("a.docx") == "Opened a.docx in the Documents panel."
    assert api.describe_snapshot("a.docx", "p:4") == (
        "Opened a.docx in the Documents panel.\nShowing: a.docx#p:4.")


def test_render_read_pagination():
    units = [{"at": "p:%d" % i, "text": "段落%d " % i + "字" * 50} for i in range(1, 400)]
    text, nxt = api.render_read("a.docx", "docx", units, 0)
    assert text.startswith("a.docx (Word document)")   # 没有 revision 时不输出空字段
    assert "[p:1] 段落1" in text
    # 超预算 → 有续读提示，next 是下一个没读的下标
    assert nxt is not None and 0 < nxt < len(units)
    assert '[more: call read_document with anchor "a.docx" and cursor %d]' % nxt in text
    # 从 next 续读接着往下，最终能读到底（399 个单元约三次）
    seen = 0
    cur = nxt
    while cur is not None:
        t2, cur2 = api.render_read("a.docx", "docx", units, cur)
        if cur2 is None:
            assert t2.rstrip().endswith("[end]"), "读完那一屏必须有 [end]"
        cur = cur2
        seen += 1
        assert seen < 10, "续读陷入死循环"
    assert seen >= 1


def test_render_read_single_unit_over_budget():
    units = [{"at": "p:1", "text": "字" * 40000}]
    text, nxt = api.render_read("a.docx", "docx", units, 0)
    assert "[… truncated; read a narrower location to see the rest]" in text
    # 唯一一个单元被截断后已消费掉 → 没有下一个
    assert nxt is None


def test_render_read_empty():
    text, nxt = api.render_read("a.docx", "docx", [], 0)
    assert "(no text)" in text and text.rstrip().endswith("[end]")
    assert nxt is None


def test_render_read_utf16_safe_truncation():
    """代理对被切在预算边界时，输出仍是合法 UTF-8（Python 侧按 utf-8 切，天然安全）。"""
    units = [{"at": "p:1", "text": "😀" * 20000}]
    text, _ = api.render_read("a.docx", "docx", units, 0)
    text.encode("utf-8")   # 不抛 = 没有落单的代理项


def test_search_units():
    units = [{"at": "p:1", "text": "收入增长了百分之十二"},
             {"at": "p:2", "text": "其他内容"},
             {"at": "p:3", "text": "收入与利润"}]
    text = api.search_units("a.docx", units, "收入")
    assert text.startswith('2 matches for "收入" in a.docx:')
    assert "a.docx#p:1" in text and "a.docx#p:3" in text
    # 大小写不敏感
    units2 = [{"at": "p:1", "text": "Revenue GREW"}]
    assert '1 matches' in api.search_units("a.docx", units2, "revenue")
    # 没命中
    assert api.search_units("a.docx", units, "不存在") == 'No matches for "不存在" in a.docx.'


def test_search_snippet_truncation():
    units = [{"at": "p:1", "text": "前" * 200 + "命中" + "后" * 200}]
    text = api.search_units("a.docx", units, "命中")
    line = [l for l in text.split("\n") if l.startswith("- ")][0]
    assert line.startswith("- a.docx#p:1  …")
    assert line.endswith("…")


def test_search_limit():
    units = [{"at": "p:%d" % i, "text": "x hit"} for i in range(10)]
    text = api.search_units("a.docx", units, "hit", limit=3)
    assert text.startswith("3 matches")


# ---------------- 路由层 ----------------

def test_api_open_rejects_bad_anchor(client, docx_file):
    r = client.post("/api/doc/open", json={"path": docx_file, "at": "p:0"})
    assert r.status_code == 400
    j = r.get_json()
    assert j["code"] == "invalid_anchor"
    assert "Word 文档的锚点写法" in j["err"]


def test_api_open_rejects_unsupported(client, tmp_path):
    p = tmp_path / "a.py"        # txt / md / json 自 2026-12-04 起是支持的类型
    p.write_text("x")
    r = client.post("/api/doc/open", json={"path": str(p)})
    assert r.status_code == 400
    assert r.get_json()["code"] == "unsupported_type"


# ---------------- 文本类（md / txt / json，2026-12-04 用户令）----------------
# 用户原话：「AI文件无法打开，md 这个是不是特别不应该？」面板读文件走 /api/office/read，
# 它有一份**独立手写**的扩展名白名单——底表加了类型、这里没跟上的话，面板的自动打开
# 与手动打开都会停在 400 上。

@pytest.fixture
def text_client():
    from flask import Flask
    from src.doc.office_routes import office_bp
    app = Flask(__name__)
    app.register_blueprint(office_bp)
    app.config["TESTING"] = True
    return app.test_client()


def _read(client, path):
    return client.get("/api/office/read?path=" + urllib.parse.quote(str(path)))


def test_panel_reads_text_types(text_client, tmp_path):
    for name, body in (("报告.md", "# 标题\n\n正文".encode("utf-8")),
                       ("notes.txt", "a\r\nb".encode("utf-8")),
                       ("data.json", b'{"k": [1, 2]}')):
        p = tmp_path / name
        p.write_bytes(body)
        r = _read(text_client, p)
        assert r.status_code == 200, name
        assert r.data == body, "原样返回字节（文本怎么解是渲染器的事）"


def test_panel_read_still_rejects_unknown_types(text_client, tmp_path):
    p = tmp_path / "secret.py"
    p.write_text("x = 1")
    r = _read(text_client, p)
    assert r.status_code == 400
    assert "不支持的文件类型" in r.get_json()["err"]


# ---------------- Office 的宏启用 / 模板 / 放映变体 ----------------
# 用户原话：「允许打开xlsm 以及其他类似的拓展文件」。它们与基础格式同构，面板按基础格式的 kind
# 只读显示。读文件的接口有一份独立手写的白名单——漏了的话，AI 让面板打开一份 .xlsm 就停在 400 上。

OFFICE_VARIANTS = ("docm", "dotx", "dotm", "xlsm", "xltx", "xltm",
                   "pptm", "potx", "potm", "ppsx", "ppsm")


def test_panel_reads_office_variants(text_client, tmp_path):
    for ext in OFFICE_VARIANTS:
        body = b"PK\x03\x04" + ext.encode("ascii")
        p = tmp_path / ("a." + ext)
        p.write_bytes(body)
        r = _read(text_client, p)
        assert r.status_code == 200, ext
        assert r.data == body, ext      # 原样返回字节，怎么渲染是引擎的事
    # 对照：二进制的旧格式、二进制工作簿与无关类型照样拒
    for name in ("a.xlsb", "a.xlt", "a.dot", "a.pot", "a.pps", "a.py"):
        p = tmp_path / name
        p.write_bytes(b"x")
        r = _read(text_client, p)
        assert r.status_code == 400 and "不支持的文件类型" in r.get_json()["err"], name


def test_the_editor_its_save_callback_and_the_pdf_conversion_do_not_take_the_variants(
        text_client, tmp_path, monkeypatch):
    """变体只开查看：OnlyOffice 编辑器的配置、保存写回、Word / PowerPoint 转 PDF 这三条不认
    它们。写回那个端点无鉴权、会覆写文件，白名单不跟着查看的那份扩大；带宏的文件也不交给
    Office 的自动化去打开。这里的三条都打桩——不探测、不连文档服务、不拉起外部命令。"""
    from src.doc import office_routes as OR
    monkeypatch.setattr(OR, "_ds_probe", lambda: "http://127.0.0.1:1/")
    monkeypatch.setattr(OR, "_ds_jwt_secret", lambda: "")
    booms = []

    def _boom(path):
        booms.append(path)
        raise AssertionError("不许走到转 PDF：那会拉起 PowerShell 和 Office")
    monkeypatch.setattr(OR, "_office_topdf", _boom)
    monkeypatch.setattr("urllib.request.urlretrieve", lambda *a, **k: booms.append("urlretrieve"))
    for ext in OFFICE_VARIANTS:
        p = tmp_path / ("a." + ext)
        p.write_bytes(b"PK\x03\x04")
        q = urllib.parse.quote(str(p))
        r = text_client.get("/api/office/ds/config?path=" + q)
        assert r.status_code == 400 and "不支持" in r.get_json()["err"], ext
        r = text_client.post("/api/office/ds/callback?path=" + q,
                             json={"status": 2, "url": "http://127.0.0.1:1/x"})
        assert r.status_code == 400, "写回的白名单把它挡在外面"
        r = text_client.get("/api/office/read?path=" + q + "&aspdf=1")
        assert r.status_code == 200 and r.data == b"PK\x03\x04", "带上转 PDF 的参数也只是原样读"
        assert p.read_bytes() == b"PK\x03\x04", "文件没被动"
    assert booms == [], "转 PDF、取文件都没被调到"
    # 对照：基础格式照旧——配置认得出类型，写回过了白名单那一关
    for ext, kind in (("docx", "word"), ("xlsx", "cell"), ("pptx", "slide")):
        p = tmp_path / ("a." + ext)
        p.write_bytes(b"PK\x03\x04")
        q = urllib.parse.quote(str(p))
        r = text_client.get("/api/office/ds/config?path=" + q)
        assert r.status_code == 200 and r.get_json()["ok"] is True, ext
        cfg = r.get_json()["config"]
        assert (cfg["documentType"], cfg["document"]["fileType"]) == (kind, ext)
        r = text_client.post("/api/office/ds/callback?path=" + q, json={"status": 2})
        assert r.status_code == 200 and r.get_json() == {"error": 0}, ext
    assert booms == [], "对照这几下也没碰转 PDF、没取文件"


def test_panel_read_caps_text_files(text_client, tmp_path):
    """文本类单独一道 8MB 上限：AI 的读取索引只收 8MiB 以内的分页文本，再大显示了也读不全。"""
    p = tmp_path / "big.txt"
    p.write_bytes(b"x" * (8 * 1024 * 1024 + 1))
    r = _read(text_client, p)
    assert r.status_code == 400 and "8MB" in r.get_json()["err"]


def _sparse(path, size):
    """指定大小的稀疏文件：只设文件尾，不真写那么多字节（上限用例不用真写 8MB / 100MB）。"""
    with open(path, "wb") as f:
        f.truncate(size)
    return path


def test_text_limit_is_one_number_on_both_sides(tmp_path):
    """文本类的上限只有一个来源（doc_store.MAX_TEXT_BYTES）：打开链路的路径校验与面板读
    文件的接口引的是同一个常量。原来读取接口自己写了个 8MB、路径校验只认通用的 100MB——
    8~100MB 的 txt / md / json 校验通过、触发自动打开，面板再报「读取失败（HTTP 400）」，
    后端那句「请用编辑器打开」也没能带到用户眼前。"""
    from src.doc import doc_tools as dt
    for name in ("a.txt", "a.json", "a.md"):
        p = _sparse(tmp_path / name, st.MAX_TEXT_BYTES + 1)
        with pytest.raises(st.DocError) as e:
            st.validate_path(str(p))
        assert e.value.code == "too_large" and "编辑器" in e.value.msg
        # 自动打开的入口（文档监视调的就是它）：在 doc 域就被拦下，带着说明返回，不动面板
        ok, why = dt.open_in_panel(str(p), sid="sid-t")
        assert ok is False and "编辑器" in why, name
    # 恰好到上限的放行；别的类型不受这道小上限影响（走通用的 MAX_FILE_BYTES）
    assert st.validate_path(str(_sparse(tmp_path / "edge.txt", st.MAX_TEXT_BYTES)))[1] == "text"
    assert st.validate_path(str(_sparse(tmp_path / "big.docx", st.MAX_TEXT_BYTES + 1)))[1] == "docx"
    with pytest.raises(st.DocError) as e:
        st.validate_path(str(_sparse(tmp_path / "huge.docx", st.MAX_FILE_BYTES + 1)))
    assert e.value.code == "too_large" and "8MB" not in e.value.msg
    assert st.max_file_bytes("md") == st.max_file_bytes("text") == st.MAX_TEXT_BYTES
    assert st.max_file_bytes("docx") == st.max_file_bytes("image") == st.MAX_FILE_BYTES


def test_panel_read_text_limit_matches_validate(text_client, tmp_path):
    """面板读文件的接口与路径校验在同一个字节上分界：校验放行的一定读得到，校验拒的一定
    读不到——两边任何一边另写一个数字，这里就红。"""
    edge = _read(text_client, _sparse(tmp_path / "edge.md", st.MAX_TEXT_BYTES))
    assert edge.status_code == 200
    over = _read(text_client, _sparse(tmp_path / "over.md", st.MAX_TEXT_BYTES + 1))
    assert over.status_code == 400 and "编辑器" in over.get_json()["err"]


def test_doc_read_text_renders_blocks_with_p_prefix(client, tmp_path, monkeypatch):
    """文本类的 read_document：单元前缀是 [p:N]，与 docx 的段落同形；类型名与位置提示跟得上。"""
    p = tmp_path / "报告.md"
    p.write_text("# 一\n\n正文甲\n\n正文乙\n")
    units = [{"at": "p:1", "text": "# 一"}, {"at": "p:2", "text": "正文甲"}, {"at": "p:3", "text": "正文乙"}]
    monkeypatch.setattr(api, "_open", lambda path, at="", notify=True, locate=False, wait=None, sid=None:
                        (str(p), "md", {"units": units, "revision": "1:1", "text_ok": True}, None))
    r = client.post("/api/doc/read", json={"anchor": str(p) + "#p:2"})
    j = r.get_json()
    assert j["ok"] and j["kind"] == "md" and j["at"] == "p:2"
    assert "[p:2] 正文甲" in j["text"] and "Markdown document" in j["text"]
    assert "[p:1]" not in j["text"]            # 定位到了就从那一块读起
    # 写成 docx 的表格锚点：按类型提示，不静默从头读
    r = client.post("/api/doc/read", json={"anchor": str(p) + "#t:2"})
    j = r.get_json()
    assert j["code"] == "invalid_anchor" and "Markdown 的锚点写法" in j["err"]
    # 摘要：大纲标题是 Outline（txt / json 没有结构，不出大纲那一行）
    text = api.describe_document(str(p), {"kind": "md", "units": units, "bytes": 30,
                                          "revision": "1:1", "outline": [{"label": "一", "at": "p:1", "level": 1}]})
    assert "Markdown document, 3 blocks" in text and "Outline:" in text
    assert text.rstrip().endswith("Locations: p:N (block), p:N-M (blocks of blank-line separated text).")
    plain = api.describe_document(str(p) + ".txt", {"kind": "text", "units": units, "bytes": 30, "revision": "1:1"})
    assert "Plain text" in plain and "Outline:" not in plain


def test_api_open_uses_cache_without_waiting(client, docx_file, monkeypatch):
    """索引已在且 revision 未变 → 不打前端、不等待（AC-3.9 的反面）。"""
    rev = st.revision_of(docx_file)
    st.index_store(docx_file, rev, {
        "path": docx_file, "kind": "docx", "bytes": 200, "revision": rev,
        "outline": [{"at": "p:1", "label": "标题", "level": 1}],
    }, [{"at": "p:1", "text": "标题"}])

    called = []
    monkeypatch.setattr(st, "wait_for", lambda *a, **k: called.append(1) or {"ok": False})
    r = client.post("/api/doc/open", json={"path": docx_file})
    assert r.status_code == 200
    j = r.get_json()
    assert j["ok"] is True
    assert not called, "缓存命中不该再等前端"
    assert "标题" in j["text"]


def test_api_open_waits_for_frontend(client, docx_file, monkeypatch):
    """索引未命中 → 等前端，回传后建索引并返回文本。"""
    rev = st.revision_of(docx_file)

    def fake_wait(action, payload, timeout):
        assert action == "doc_open"
        assert payload["path"].endswith("报告.docx")
        return {"ok": True, "document": {
            "path": docx_file, "kind": "docx", "bytes": 200, "revision": rev,
            "outline": [{"at": "p:1", "label": "季度报告", "level": 1}],
            "units": [{"at": "p:1", "text": "季度报告"}],
        }}
    monkeypatch.setattr(st, "wait_for", fake_wait)
    r = client.post("/api/doc/open", json={"path": docx_file})
    j = r.get_json()
    assert j["ok"] is True and j["kind"] == "docx"
    assert "季度报告" in j["text"]
    assert st.index_get(docx_file, rev) is not None


def test_api_open_timeout_returns_504(client, docx_file, monkeypatch):
    monkeypatch.setattr(st, "wait_for", lambda *a, **k: {
        "ok": False, "code": "timeout", "err": "文档面板没有响应。请确认 AI 会话页处于打开状态"})
    r = client.post("/api/doc/open", json={"path": docx_file})
    assert r.status_code == 504
    assert "文档面板没有响应" in r.get_json()["err"]


# ---- 回传里一个文本单元都没有：再取一次（2026-11-30 工具内 AI 实测）----

def _report(docx_file, rev, units):
    return {"ok": True, "document": {
        "path": docx_file, "kind": "docx", "bytes": 200, "revision": rev,
        "outline": [{"at": "p:1", "label": "季度报告", "level": 1}] if units else [],
        "units": units,
    }}


def test_api_open_refetches_when_first_report_has_no_units(client, docx_file, monkeypatch):
    """第一次回传是空的、再取一次有了：摘要按新的算，索引里也是完整的。"""
    rev = st.revision_of(docx_file)
    full = [{"at": "p:1", "text": "季度报告"}]
    calls = []

    def fake_wait(action, payload, timeout):
        calls.append(timeout)
        assert action == "doc_open"
        return _report(docx_file, rev, [] if len(calls) == 1 else full)
    monkeypatch.setattr(st, "wait_for", fake_wait)
    r = client.post("/api/doc/open", json={"path": docx_file})
    j = r.get_json()
    assert j["ok"] is True
    assert "1 blocks" in j["text"] and "季度报告" in j["text"]
    assert "No text units" not in j["text"]
    assert len(calls) == 2
    assert calls[1] == api._REFETCH_WAIT and calls[1] < st.WAIT_OPEN   # 重取用短超时
    assert st.index_get(docx_file, rev)["units"] == full


def test_api_open_keeps_first_result_when_refetch_is_still_empty(client, docx_file, monkeypatch):
    """再取还是空的：仍返回成功、摘要如实说明，并且不把空条目留在索引里
    （之后的 read 会重新向面板要）。"""
    rev = st.revision_of(docx_file)
    calls = []

    def fake_wait(action, payload, timeout):
        calls.append(timeout)
        return _report(docx_file, rev, [])
    monkeypatch.setattr(st, "wait_for", fake_wait)
    r = client.post("/api/doc/open", json={"path": docx_file})
    j = r.get_json()
    assert r.status_code == 200 and j["ok"] is True
    assert "0 blocks" in j["text"] and "No text units" in j["text"]
    assert len(calls) == 2
    assert st.index_get(docx_file) is None


def test_api_open_refetch_timeout_is_not_an_error(client, docx_file, monkeypatch):
    """再取超时：沿用第一次的结果，不能把本来能返回的打开变成 504。"""
    rev = st.revision_of(docx_file)
    n = []

    def fake_wait(action, payload, timeout):
        n.append(timeout)
        if len(n) == 1:
            return _report(docx_file, rev, [])
        return {"ok": False, "code": "timeout", "err": "文档面板没有响应"}
    monkeypatch.setattr(st, "wait_for", fake_wait)
    r = client.post("/api/doc/open", json={"path": docx_file})
    assert r.status_code == 200
    assert "No text units" in r.get_json()["text"]
    assert st.index_get(docx_file) is None


def test_api_open_refetches_an_empty_cached_entry(client, docx_file, monkeypatch):
    """空条目是之前（比如 read 的静默解析）存进缓存的：open 命中它也要重取，
    不能直接回一句 0 blocks。"""
    rev = st.revision_of(docx_file)
    st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx"}, [])
    full = [{"at": "p:1", "text": "季度报告"}]
    monkeypatch.setattr(st, "wait_for", lambda *a, **k: _report(docx_file, rev, full))
    r = client.post("/api/doc/open", json={"path": docx_file})
    assert "1 blocks" in r.get_json()["text"]
    assert st.index_get(docx_file, rev)["units"] == full


def test_api_open_does_not_refetch_an_oversized_document(client, docx_file, monkeypatch):
    """超预算的文档单元被丢弃是正常的（too large），不是没取到——不再折腾面板。"""
    rev = st.revision_of(docx_file)
    st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx"},
                   [{"at": "p:1", "text": "x" * (st.MAX_UNITS_BYTES + 1)}])
    called = []
    monkeypatch.setattr(st, "wait_for", lambda *a, **k: called.append(1) or {"ok": False})
    r = client.post("/api/doc/open", json={"path": docx_file})
    assert r.status_code == 200 and not called


def test_describe_document_explains_when_no_units(tmp_path):
    text = api.describe_document(str(tmp_path / "a.docx"), {"kind": "docx", "units": []})
    assert "0 blocks" in text
    assert "No text units are indexed" in text and "read_document" in text
    # 有单元时不出现这句
    text2 = api.describe_document(str(tmp_path / "a.docx"),
                                  {"kind": "docx", "units": [{"at": "p:1", "text": "x"}]})
    assert "No text units" not in text2


def test_api_show_rejects_too_many_targets(client, docx_file):
    r = client.post("/api/doc/show", json={"targets": [{"anchor": "p:1"}] * 21})
    assert r.status_code == 400
    assert "最多 20 个" in r.get_json()["err"]


def test_api_show_requires_targets(client):
    r = client.post("/api/doc/show", json={})
    assert r.status_code == 400


def test_api_read_requires_anchor(client):
    r = client.post("/api/doc/read", json={})
    assert r.status_code == 400
    assert "anchor" in r.get_json()["err"]


def test_api_view_empty(client):
    r = client.get("/api/doc/view")
    j = r.get_json()
    assert j["ok"] is True
    assert "No document is open" in j["text"]


def test_api_view_after_report(client):
    st.view_set("D:\\a\\报告.docx", "docx", "p:3", {"text": "选中的话"})
    j = client.get("/api/doc/view").get_json()
    assert "D:\\a\\报告.docx#p:3" in j["text"]
    assert "选中的话" in j["text"]


def test_api_report_view_updates(client):
    client.post("/api/doc/report_view", json={
        "path": "a.docx", "kind": "docx", "at": "p:9", "selection": {"text": "sel"}, "sid": "S-1"})
    v = st.view_get()
    assert v["path"] == "a.docx" and v["at"] == "p:9"
    assert v["selection"]["text"] == "sel"
    assert v["sid"] == "S-1"                        # 面板属于哪个会话：与 path 同一次上报写入
    client.post("/api/doc/report_view", json={"path": "a.docx", "sid": "x" * 900})   # 来自前端的东西，长度有界
    assert len(st.view_get()["sid"]) == st.MAX_SID_LEN


def test_the_view_session_travels_with_the_path_and_stays_out_of_get_view(client):
    """视图状态的会话号是「面板里这一份记在哪个会话名下」，与 path 同生同灭：自动打开判
    「面板里已经是这一份、不动」只对发起打开的那个会话成立，靠的就是它（doc_api 的
    bridge op=open）。后一次上报不带它就是空串——不许留着上一个会话的号挂在新路径上，
    那会把别的会话的打开误判成「已经在」。它只给这句判定用，不进 AI 的 get_view。"""
    client.post("/api/doc/report_view", json={"path": "a.docx", "kind": "docx", "sid": "S-1"})
    assert st.view_get()["sid"] == "S-1"
    j = client.get("/api/doc/view").get_json()
    assert j["path"] == "a.docx" and "sid" not in j
    client.post("/api/doc/report_view", json={"path": "b.docx", "kind": "docx"})
    assert st.view_get()["path"] == "b.docx" and st.view_get()["sid"] == ""
    # 成功的打开回传（非静默）也写视图状态：会话号同样跟着 path 走
    client.post("/api/doc/report_open", json={"req_id": "", "ok": True, "sid": "S-2",
                                              "document": {"path": "c.docx", "kind": "docx", "revision": "r1"}})
    assert st.view_get()["path"] == "c.docx" and st.view_get()["sid"] == "S-2"
    # 静默回传不写视图状态（别的会话的打开走的就是它）：上一步的 path 与会话号原样留着
    client.post("/api/doc/report_open", json={"req_id": "", "ok": True, "silent": True, "sid": "S-9",
                                              "document": {"path": "d.docx", "kind": "docx", "revision": "r1"}})
    assert st.view_get()["path"] == "c.docx" and st.view_get()["sid"] == "S-2"


def test_api_stat(client, docx_file):
    j = client.get("/api/doc/stat?path=" + docx_file).get_json()
    assert j["ok"] is True
    assert j["size"] == 204
    assert j["revision"].startswith("204:")


# ================================================================
# a706 评审第八节：B5 / B6 的回归用例
# ================================================================

def test_validate_rejects_unc():
    from src.doc.doc_store import validate_path, DocError
    for p in (r"\\server\share\a.docx", "//server/share/a.docx"):
        with pytest.raises(DocError) as ei:
            validate_path(p)
        assert ei.value.code == "invalid_path"
        assert "UNC" in ei.value.msg


def test_api_doc_open_rejects_unc(client):
    r = client.post("/api/doc/open", json={"path": r"\\server\share\a.docx"})
    assert r.status_code == 400
    assert "UNC" in r.get_json()["err"]


def test_api_stat_rejects_unc(client):
    r = client.get("/api/doc/stat?path=%5C%5Cserver%5Cshare%5Ca.docx")
    assert r.status_code == 400
    assert "UNC" in r.get_json()["err"]


def test_read_from_anchor_starts_at_that_block(client, docx_file, monkeypatch):
    """`read_document("#p:14")` 的首个单元必须是 [p:14]（评审 B5）。

    原来的现象：首行写 `#p:14`，正文却从 units[0] 起——等于没定位。"""
    rev = st.revision_of(docx_file)
    units = [{"at": "p:%d" % i, "text": "块%d" % i} for i in range(1, 21)]
    st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx",
                                    "bytes": 200, "revision": rev}, units)
    monkeypatch.setattr(st, "wait_for", lambda *a, **k: {"ok": True, "document": {}})
    j = client.post("/api/doc/read",
                    json={"anchor": docx_file + "#p:14"}).get_json()
    assert j["ok"] is True and j["at"] == "p:14"
    body = j["text"].split("\n\n", 1)[1]
    assert body.startswith("[p:14] 块14"), body[:80]
    assert "[p:1] 块1" not in j["text"]


def test_read_does_not_touch_view_state(client, docx_file, monkeypatch):
    """读文档不能改写「用户在看哪」（评审 B5：get_view 被 AI 读数带跑）。"""
    rev = st.revision_of(docx_file)
    st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx",
                                    "bytes": 200, "revision": rev},
                   [{"at": "p:1", "text": "x"}])
    st.view_set("user.docx", "docx", "p:1", {"text": "用户选的"})
    monkeypatch.setattr(st, "wait_for", lambda *a, **k: {"ok": True, "document": {}})
    client.post("/api/doc/read", json={"anchor": docx_file + "#p:1"})
    assert st.view_get()["path"] == "user.docx"


def test_open_cache_hit_notifies_panel(client, docx_file, monkeypatch):
    """缓存命中也要推 doc_open（评审 B5：只回文本，面板不动）。"""
    rev = st.revision_of(docx_file)
    st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx",
                                    "bytes": 200, "revision": rev},
                   [{"at": "p:1", "text": "x"}])
    pushed = []
    monkeypatch.setattr(st, "push_ui", lambda a, p: pushed.append((a, p)))
    client.post("/api/doc/open", json={"path": docx_file, "at": "p:1"})
    assert pushed and pushed[0][0] == "doc_open"
    assert pushed[0][1]["path"].endswith("报告.docx")


def test_read_reports_truncated_units(client, docx_file, monkeypatch):
    """索引截断要告诉 AI（评审 B5：静默切掉 8000 条）。"""
    rev = st.revision_of(docx_file)
    e = st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx",
                                        "bytes": 200, "revision": rev},
                       [{"at": "p:1", "text": "x"}])
    e["units_truncated"] = True
    e["units_raw_count"] = 9999
    with st._INDEX_LOCK:
        st._INDEX[st._key(docx_file)] = e
    monkeypatch.setattr(st, "wait_for", lambda *a, **k: {"ok": True, "document": {}})
    j = client.post("/api/doc/read",
                    json={"anchor": docx_file + "#p:1"}).get_json()
    assert "9999" in j["text"] and "only the first" in j["text"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))


# ================================================================
# 2026-11-27 评审 P1-1 / P1-2
# ================================================================

def test_read_and_search_do_not_push_doc_open(client, docx_file, monkeypatch):
    """read / search 命中缓存时**不能**推 doc_open（评审 P1-1）。

    前端 `ensureTab` 只要标签存在就销毁重建（不比较 path），这会把用户正在
    看的文档顶回第 1 页。实测：用户在第 79 页，AI 读一页后回到第 1 页。
    """
    rev = st.revision_of(docx_file)
    st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx",
                                    "bytes": 200, "revision": rev},
                   [{"at": "p:1", "text": "x"}])
    pushed = []
    monkeypatch.setattr(st, "push_ui", lambda a, p: pushed.append(a))
    client.post("/api/doc/read", json={"anchor": docx_file + "#p:1"})
    client.post("/api/doc/search", json={"path": docx_file, "query": "x"})
    assert pushed == [], "read / search 推了 %r，会把用户的面板顶走" % pushed


def test_open_still_pushes_doc_open(client, docx_file, monkeypatch):
    """open 仍然要推（a706 B5 的修法不能回退）。"""
    rev = st.revision_of(docx_file)
    st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx",
                                    "bytes": 200, "revision": rev},
                   [{"at": "p:1", "text": "x"}])
    pushed = []
    monkeypatch.setattr(st, "push_ui", lambda a, p: pushed.append(a))
    client.post("/api/doc/open", json={"path": docx_file})
    assert pushed == ["doc_open"]


def test_read_accepts_bare_locator_when_view_has_doc(client, docx_file, monkeypatch):
    """`read_document("p:14")` 要按当前视图的文档解析（评审 P1-2）。

    原实现：`split_anchor("p:14")` 返回 ("p:14", "")，整串被当路径 →
    「路径不是绝对路径：p:14」。工具描述承诺过「只写位置时读当前面板那份」。
    """
    rev = st.revision_of(docx_file)
    units = [{"at": "p:%d" % i, "text": "块%d" % i} for i in range(1, 21)]
    st.index_store(docx_file, rev, {"path": docx_file, "kind": "docx",
                                    "bytes": 200, "revision": rev}, units)
    st.view_set(docx_file, "docx", "p:1", {"text": ""})
    j = client.post("/api/doc/read", json={"anchor": "p:14"}).get_json()
    assert j["ok"] is True, j
    assert j["at"] == "p:14"
    assert "[p:14] 块14" in j["text"]


def test_read_bare_locator_without_view_gives_clear_error(client):
    """没有打开任何文档时，纯位置锚点要给「无法确定读哪份」而不是路径错。"""
    r = client.post("/api/doc/read", json={"anchor": "p:14"})
    assert r.status_code == 400
    err = r.get_json()["err"]
    assert "无法确定" in err, "报错仍是路径问题：%s" % err


# ================================================================
# 2026-11-30 第二轮评审：P1-2 / P1-3 / P1-4 / P1-5 的修复点
# 上一轮只修了代码，没补用例（对面复核指出）
# ================================================================

def _index(path, units, kind="docx"):
    st.view_set(path, kind, "", "")
    st.index_store(path, "rev1", {"path": path, "kind": kind, "revision": "rev1",
                                  "outline": [], "units": units}, units)


def test_read_bare_locator_wrong_kind_reports_type_mismatch(client, docx_file):
    """视图是 docx 却给 pdf 的 `page:2` → 明确报类型不符，不是静默读错。

    （2026-11-30 评审 P1-2：xlsx 的 parse_locator 认任何非空串，旧回退
    让「任一类型认得出」恒成立，然后用错误类型的解析器读。）
    """
    _index(docx_file, [{"at": "p:1", "text": "第一段"}])
    r = client.post("/api/doc/read", json={"anchor": "page:2"})
    assert r.status_code == 400
    err = r.get_json()["err"]
    assert "pdf" in err and "docx" in err, err


def test_read_bare_locator_with_slash_is_not_treated_as_path(client):
    """`slide:3/shape:7` 含斜杠但是锚点，不能报「文件不存在」。

    （2026-11-30 第二轮 P1-2 后半：旧守卫要求「不含斜杠」。）
    """
    r = client.post("/api/doc/read", json={"anchor": "slide:3/shape:7"})
    assert r.status_code == 400
    assert "文件不存在" not in r.get_json()["err"], r.get_json()["err"]


def test_read_xlsx_sheet_by_row_lands_in_right_block():
    """`Sheet2!B30` 要落到含第 30 行的那一块，不是该表第一块。

    （2026-11-30 第二轮 P1-3 后半：单元是 25 行一包。）
    """
    units = [{"at": "Sheet1!A1"}, {"at": "Sheet1!A26"},
             {"at": "Sheet2!A1"}, {"at": "Sheet2!A26"}, {"at": "Sheet2!A51"}]
    assert api._unit_index_of(units, "Sheet2!B30") == 3      # 26~50 行那块
    assert api._unit_index_of(units, "Sheet2!B5") == 2       # 第 1 块
    assert api._unit_index_of(units, "Sheet2!B60") == 4
    assert api._unit_index_of(units, "Sheet2") == 2          # 裸表名 → 首块
    assert api._unit_index_of(units, "'Sheet2'") == 2


def test_read_locates_block_and_says_so(monkeypatch):
    """从块首读起时要如实说明实际起点，不能只写目标锚点。"""
    units = [{"at": "Sheet2!A1", "text": "1-25"},
             {"at": "Sheet2!A26", "text": "26-50"}]
    captured = {}

    def fake_open(path, at="", notify=True, locate=False):
        captured["locate"] = locate
        return path, "xlsx", {"units": units, "revision": "r1", "info": {}}, None

    monkeypatch.setattr(api, "_open", fake_open)
    monkeypatch.setattr(api.st, "view_get", lambda: {"path": "a.xlsx"})
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(api.bp)
    c = app.test_client()
    r = c.post("/api/doc/read", json={"anchor": "a.xlsx#Sheet2!B30"})
    j = r.get_json()
    assert j["ok"], j
    assert "从块首" in j["text"], j["text"][:200]
    assert captured["locate"] is False, "read 不该让前端定位"


def test_open_payload_not_silent_and_carries_at(monkeypatch):
    """`open` 要带 at、不带 silent；`read` 反过来（2026-11-30 P1-4）。"""
    seen = {}

    def fake_wait(action, payload, timeout, timeout_err=None):
        seen.update(payload)
        return {"ok": True, "document": {"units": [], "revision": "r"}}

    monkeypatch.setattr(api.st, "wait_for", fake_wait)
    monkeypatch.setattr(api.st, "revision_of", lambda p: "r")
    monkeypatch.setattr(api.st, "index_get", lambda p, r: None)
    monkeypatch.setattr(api.st, "validate_path", lambda p, b=None: (p, "docx"))
    monkeypatch.setattr(api.st, "index_store", lambda *a, **k: {"units": []})
    monkeypatch.setattr(api, "request_base_dir", lambda: "D:/x")

    api._open("a.docx", "p:3", locate=True)
    assert seen.get("at") == "p:3" and not seen.get("silent")

    seen.clear()
    api._open("a.docx", "p:3", notify=False, locate=False)
    assert "at" not in seen and seen.get("silent") is True


def test_net_path_normalizes_mixed_separators():
    r"""混用分隔符的网络路径也要认出来（两处口径统一）。"""
    assert api._net_path("/" + "\\" + "server\\share\\a.docx")
    assert api._net_path("\\" + "\\" + "server\\share")
    assert api._net_path("//server/share")
    assert not api._net_path("D:/docs/a.docx")


def test_request_base_dir_rejects_unc_without_isdir(monkeypatch, client):
    r"""`base_dir` 是 UNC 时不能 `isdir`（会建 SMB 连接）。"""
    calls = []
    real_isdir = os.path.isdir
    monkeypatch.setattr(api.os.path, "isdir",
                        lambda p: calls.append(p) or real_isdir(p))
    r = client.post("/api/doc/open", json={"path": "a.docx",
                                           "base_dir": "\\" + "\\" + "host\\share"})
    assert r.status_code == 400
    assert not any("host" in str(c) for c in calls), "isdir 被网络路径调用了"


def test_looks_like_locator():
    for s in ("p:14", "slide:3/shape:7", "t:2/r3c1", "page:2-4", "Sheet2!B30"):
        assert api._looks_like_locator(s), s
    for s in ("docs/a.docx", "report.pdf", "foo", ""):
        assert not api._looks_like_locator(s), s


# ================================================================
# 2026-11-30 第三轮评审
# ================================================================

def test_api_stat_rejects_mixed_separator_unc(client):
    r"""混用分隔符的 UNC 也必须拦住（上一版只管两个前缀，漏了 `/\\`）。"""
    p = "/" + "\\" + "host\\share\\a.docx"
    r = client.get("/api/doc/stat", query_string={"path": p})
    assert r.status_code == 400, r.get_json()
    assert "UNC" in r.get_json()["err"]


def test_read_bare_sheet_name_in_xlsx_view(client, monkeypatch):
    """表格视图下 `read_document("汇总")` 要能读——裸表名是大纲给出的形态。

    2026-11-30 第三轮评审：上一版要求锚点必须含 `:`/`!`，把 a709 修好的
    裸表名读取挡了回去（实测报「文件不存在」）。
    """
    path = "D:/x/book.xlsx"
    units = [{"at": "Sheet1!A1", "text": "表1"},
             {"at": "汇总!A1", "text": "汇总表"}]
    monkeypatch.setattr(api.st, "view_get",
                        lambda: {"path": path, "kind": "xlsx", "at": "", "selection": ""})
    monkeypatch.setattr(api, "_open", lambda *a, **k: (
        path, "xlsx", {"units": units, "revision": "r", "info": {}}, None))
    r = client.post("/api/doc/read", json={"anchor": "汇总"})
    j = r.get_json()
    assert j["ok"], j
    assert j["at"] in ("汇总", "'汇总'"), j["at"]
    assert "汇总表" in j["text"], j["text"][:200]


def test_read_unknown_sheet_name_reports_sheet_not_file(client, monkeypatch):
    """表格视图下给了不存在的表名 → 说「索引里没有这个位置」，不是「文件不存在」。

    判定点在 `_open` 拿到 units 之后（那时才知道表存不存在），所以这里放行
    `_open`、让 units 里没有那张表。
    """
    path = "D:/x/book.xlsx"
    units = [{"at": "Sheet1!A1", "text": "表1"}]
    monkeypatch.setattr(api.st, "view_get",
                        lambda: {"path": path, "kind": "xlsx", "at": "", "selection": ""})
    monkeypatch.setattr(api, "_open", lambda *a, **k: (
        path, "xlsx", {"units": units, "revision": "r", "info": {}}, None))
    r = client.post("/api/doc/read", json={"anchor": "不存在的表"})
    j = r.get_json()
    # 表不存在 → 读到了内容但必须**明确说明这个位置没找到**，绝不能装作定位成功
    assert j["ok"], j
    assert "索引里没有" in j["text"], j["text"][:200]
    assert "Sheet1" in j["text"], j["text"][:200]


def test_report_open_silent_does_not_touch_view():
    """静默回传只登记索引，不改视图状态（2026-11-30 第三轮 P1-4）。"""
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(api.bp)
    c = app.test_client()
    st.reset_all()
    try:
        doc = {"path": "D:/x/a.docx", "kind": "docx", "revision": "r1", "units": []}
        c.post("/api/doc/report_open", json={"req_id": "", "ok": True,
                                             "silent": True, "document": doc})
        assert st.view_get().get("path") in ("", None), st.view_get()
        # 非静默（用户手动打开）照旧登记视图
        c.post("/api/doc/report_open", json={"req_id": "", "ok": True, "document": doc})
        assert st.view_get().get("path") == "D:/x/a.docx", st.view_get()
    finally:
        st.reset_all()


def test_unit_index_block_tail_stays_in_own_block():
    """块尾行不能落到下一块（`B25` 是第 1 块最后一行）。"""
    units = [{"at": "Sheet2!A1"}, {"at": "Sheet2!A26"}, {"at": "Sheet2!A51"}]
    assert api._unit_index_of(units, "Sheet2!B25") == 0
    assert api._unit_index_of(units, "Sheet2!B50") == 1
    assert api._unit_index_of(units, "Sheet2!B26") == 1
